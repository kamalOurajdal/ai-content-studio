"""Transactional project and publication operations used by every entry point."""

from datetime import UTC, datetime
from decimal import Decimal
from sqlalchemy import func, select
from . import schema_v1 as t
from .config import settings
from .contracts import Create
from .db import digest, now, tx, uid
from .storage import asset_url


class Problem(Exception):
    def __init__(self, status, detail):
        self.status, self.detail = status, detail
        super().__init__(detail)


def event(c, p, status, message):
    c.execute(
        t.events.insert().values(
            project_id=p["id"], version=p["version"], status=status, message=message, created_at=now()
        )
    )


def status(c, p, new, message, error=None):
    c.execute(
        t.projects.update()
        .where(t.projects.c.id == p["id"])
        .values(status=new, updated_at=now(), error=error)
    )
    event(c, p, new, message)


def get_project(c, workspace, pid, lock=False):
    query = select(t.projects).where(t.projects.c.workspace_id == workspace, t.projects.c.id == pid)
    row = c.execute(query.with_for_update() if lock else query).mappings().first()
    if not row:
        raise Problem(404, "Project not found")
    return dict(row)


def revision(c, p):
    return dict(
        c.execute(
            select(t.revisions).where(
                t.revisions.c.project_id == p["id"], t.revisions.c.version == p["version"]
            )
        )
        .mappings()
        .one()
    )


def check(p, version, allowed=None):
    if p["version"] != version:
        raise Problem(409, "This revision has changed. Reload the project.")
    if allowed and p["status"] not in allowed:
        raise Problem(409, f"Action unavailable while {p['status']}")


def enqueue(c, p, rev_id):
    attempt = 1 + (c.scalar(select(func.max(t.runs.c.attempt)).where(t.runs.c.revision_id == rev_id)) or 0)
    c.execute(
        t.runs.insert().values(
            id=f"{rev_id}-{attempt}", revision_id=rev_id, attempt=attempt, status="PENDING", created_at=now()
        )
    )


def add_revision(c, p, scenes=None, research=None, regenerations=0):
    rid = f"{p['id']}-{p['version']}"
    c.execute(
        t.revisions.insert().values(
            id=rid,
            project_id=p["id"],
            version=p["version"],
            scenes=scenes or [],
            research=research or {},
            quality={},
            assets={},
            checkpoint=0,
            regenerations=regenerations,
            created_at=now(),
        )
    )
    enqueue(c, p, rid)


def create_project(workspace, body: Create, key):
    data = body.model_dump()
    with tx(True) as c:
        channel = (
            c.execute(
                select(t.channels)
                .where(t.channels.c.id == body.channel_id, t.channels.c.workspace_id == workspace)
                .with_for_update()
            )
            .mappings()
            .first()
        )
        if not channel:
            raise Problem(404, "Channel not found")
        # Serialize workspace-wide idempotency keys even for submissions to different channels.
        c.execute(select(t.workspaces.c.id).where(t.workspaces.c.id == workspace).with_for_update())
        existing = (
            c.execute(
                select(t.projects).where(
                    t.projects.c.workspace_id == workspace, t.projects.c.request_key == key
                )
            )
            .mappings()
            .first()
        )
        signature = digest(data)
        if existing:
            if existing["request_hash"] != signature:
                raise Problem(409, "Idempotency key already used for a different idea")
            return public_project(existing)
        if body.topic_id and not c.scalar(
            select(t.topics.c.id).where(t.topics.c.id == body.topic_id, t.topics.c.workspace_id == workspace)
        ):
            raise Problem(404, "Topic not found")
        for term in channel["config"].get("prohibited_topics", []):
            if term.casefold() in body.idea.casefold():
                raise Problem(422, "Idea conflicts with channel settings")
        p = dict(
            data,
            id=uid(),
            workspace_id=workspace,
            title=body.idea[:120],
            status="CREATED",
            version=1,
            created_at=now(),
            updated_at=now(),
            request_key=key,
            request_hash=signature,
            error=None,
        )
        c.execute(t.projects.insert().values(**p))
        add_revision(c, p)
        event(c, p, "CREATED", "Idea submitted")
        return public_project(p)


def public_project(p):
    return {k: v for k, v in p.items() if k not in {"request_key", "request_hash", "workspace_id"}}


def detail(workspace, pid):
    with tx() as c:
        p = get_project(c, workspace, pid)
        r = revision(c, p)
        history = (
            c.execute(
                select(t.events.c.status, t.events.c.message, t.events.c.created_at, t.events.c.version)
                .where(t.events.c.project_id == pid)
                .order_by(t.events.c.id)
            )
            .mappings()
            .all()
        )
        return {
            **public_project(p),
            "scenes": r["scenes"],
            "quality": r["quality"] or None,
            "research": r["research"],
            "events": history,
            "assets": {k: asset_url(pid, p["version"], k) for k in r["assets"]},
        }


def release_unsubmitted(c, r):
    # Only media slots known to be unsubmitted can release money immediately.
    rows = (
        c.execute(select(t.costs).where(t.costs.c.revision_id == r["id"], t.costs.c.reserved_usd > 0))
        .mappings()
        .all()
    )
    for row in rows:
        if not row["usage"] and row["provider"].startswith(("visual/", "voice/")):
            c.execute(
                t.costs.update()
                .where(t.costs.c.id == row["id"])
                .values(reserved_usd=0, usage={"state": "released"})
            )


def action(workspace, actor, pid, verb, body):
    with tx(True) as c:
        p = get_project(c, workspace, pid, True)
        r = revision(c, p)
        check(p, body.version)
        if verb in ("approve", "reject"):
            new = "APPROVED" if verb == "approve" else "REJECTED"
            if p["status"] == new:
                return public_project(p)
            check(p, body.version, {"AWAITING_APPROVAL"})
            if verb == "approve" and not r["quality"].get("passed"):
                raise Problem(409, "Resolve quality failures before approval")
            c.execute(
                t.approvals.insert().values(
                    id=uid(),
                    revision_id=r["id"],
                    actor=actor,
                    decision=new,
                    reason=body.reason,
                    created_at=now(),
                )
            )
        elif verb == "retry":
            check(p, body.version, {"FAILED", "CANCELLED"})
            released = c.execute(select(t.costs).where(t.costs.c.revision_id == r["id"])).mappings().all()
            for row in released:
                if row["usage"].get("state") == "released":
                    reserve(c, p, r, row["estimated_usd"], row["provider"])

            if r["checkpoint"] >= len(PIPELINE_STATES):
                c.execute(
                    t.revisions.update()
                    .where(t.revisions.c.id == r["id"])
                    .values(checkpoint=PIPELINE_STATES.index("RENDERING"))
                )
            enqueue(c, p, r["id"])
            new = "CREATED"
        elif verb == "cancel":
            if c.scalar(
                select(t.publications.c.id).where(
                    t.publications.c.project_id == pid,
                    t.publications.c.version == p["version"],
                    t.publications.c.status.in_(
                        ["PUBLISHING", "UNKNOWN", "REMOTE_SCHEDULED", "MANUAL_REVIEW", "PUBLISHED"]
                    ),
                )
            ):
                raise Problem(409, "Reconcile existing live delivery before cancellation")
            if p["status"] == "CANCELLED":
                return public_project(p)
            check(
                p, body.version, {"CREATED", *PIPELINE_STATES, "AWAITING_APPROVAL", "APPROVED", "SCHEDULED"}
            )
            new = "CANCELLED"
            release_unsubmitted(c, r)
            c.execute(
                t.runs.update()
                .where(
                    t.runs.c.revision_id == r["id"], t.runs.c.status.in_(["PENDING", "DISPATCHED", "RUNNING"])
                )
                .values(status="CANCELLED")
            )
            c.execute(
                t.publications.update()
                .where(
                    t.publications.c.project_id == pid,
                    t.publications.c.version == p["version"],
                    t.publications.c.status == "SCHEDULED",
                )
                .values(status="CANCELLED")
            )
        else:
            raise Problem(404, "Unknown action")
        status(c, p, new, body.reason or verb.capitalize())
    return detail(workspace, pid)


PIPELINE_STATES = (
    "RESEARCHING",
    "GENERATING_SCRIPT",
    "SCRIPT_REVIEW",
    "GENERATING_STORYBOARD",
    "ESTIMATING_COST",
    "GENERATING_ASSETS",
    "GENERATING_AUDIO",
    "GENERATING_SUBTITLES",
    "RENDERING",
    "QUALITY_CHECK",
)


def revise(workspace, pid, body, scene_id=None):
    with tx(True) as c:
        p = get_project(c, workspace, pid, True)
        check(
            p, body.version, {"AWAITING_APPROVAL", "APPROVED", "REJECTED", "FAILED", "CANCELLED", "SCHEDULED"}
        )
        r = revision(c, p)
        scenes = r["scenes"]
        if scene_id:
            if not any(s["id"] == scene_id for s in scenes):
                raise Problem(404, "Scene not found")
            channel = c.execute(
                select(t.channels.c.config).where(t.channels.c.id == p["channel_id"])
            ).scalar_one()
            if r["regenerations"] >= channel.get("max_regenerations", 3):
                raise Problem(409, "Regeneration limit reached")
            scenes = [
                {**s, "seed": (s["seed"] + 104729) % 2147483647} if s["id"] == scene_id else s for s in scenes
            ]
        else:
            scenes = [s.model_dump() for s in body.scenes]
        if c.scalar(
            select(t.publications.c.id).where(
                t.publications.c.project_id == pid,
                t.publications.c.version == p["version"],
                t.publications.c.status.in_(
                    ["PUBLISHED", "SIMULATED", "PUBLISHING", "UNKNOWN", "REMOTE_SCHEDULED", "MANUAL_REVIEW"]
                ),
            )
        ):
            raise Problem(409, "A destination has already started delivery")
        c.execute(
            t.publications.update()
            .where(
                t.publications.c.project_id == pid,
                t.publications.c.version == p["version"],
                t.publications.c.status == "SCHEDULED",
            )
            .values(status="CANCELLED")
        )
        release_unsubmitted(c, r)
        p["version"] += 1
        c.execute(t.projects.update().where(t.projects.c.id == pid).values(version=p["version"]))
        status(c, p, "CREATED", "New revision queued for review")
        add_revision(c, p, scenes, r["research"], r["regenerations"] + int(bool(scene_id)))
    return detail(workspace, pid)


def reserve(c, p, r, estimate=Decimal("0"), provider="mock"):
    c.execute(select(t.workspaces.c.id).where(t.workspaces.c.id == p["workspace_id"]).with_for_update())
    row = (
        c.execute(select(t.costs).where(t.costs.c.revision_id == r["id"], t.costs.c.provider == provider))
        .mappings()
        .first()
    )
    if row and row["usage"].get("state") != "released":
        if row["estimated_usd"] != estimate:
            raise Problem(409, "Reservation quote changed for this revision")
        return row["id"]
    ledger = t.costs
    total = ledger.c.reserved_usd + ledger.c.actual_usd

    def used(*where):
        return c.scalar(
            select(func.sum(total)).where(ledger.c.workspace_id == p["workspace_id"], *where)
        ) or Decimal(0)

    project_revisions = select(t.revisions.c.id).where(t.revisions.c.project_id == p["id"])
    if estimate < 0 or used(ledger.c.revision_id.in_(project_revisions)) + estimate > Decimal(
        str(p["budget_usd"])
    ):
        raise Problem(409, "Project budget exhausted")
    for period, limit in [(now()[:10], settings().daily), (now()[:7], settings().monthly)]:
        if used(ledger.c.created_at.startswith(period)) + estimate > limit:
            raise Problem(409, "Workspace budget exhausted")
    if row:
        c.execute(ledger.update().where(ledger.c.id == row["id"]).values(reserved_usd=estimate, usage={}))
        return row["id"]
    cid = uid()
    c.execute(
        ledger.insert().values(
            id=cid,
            workspace_id=p["workspace_id"],
            revision_id=r["id"],
            provider=provider,
            estimated_usd=estimate,
            reserved_usd=estimate,
            actual_usd=0,
            usage={},
            created_at=now(),
        )
    )
    return cid


def schedule(workspace, pid, body):
    with tx(True) as c:
        p = get_project(c, workspace, pid, True)
        check(p, body.version, {"APPROVED", "SCHEDULED", "PUBLISHED"})
        at = body.scheduled_at.astimezone(UTC).isoformat(timespec="microseconds")
        old = (
            c.execute(
                select(t.publications).where(
                    t.publications.c.project_id == pid,
                    t.publications.c.version == body.version,
                    t.publications.c.platform == body.platform,
                )
            )
            .mappings()
            .first()
        )
        if old and old["status"] != "CANCELLED":
            if old["scheduled_at"] != at:
                raise Problem(409, "This destination already has a scheduled revision")
            return dict(old)
        if body.scheduled_at <= datetime.now(UTC):
            raise Problem(422, "Choose a future publication time")
        r = revision(c, p)
        if not r["quality"].get("passed"):
            raise Problem(409, "Quality checks must pass")
        fields = dict(
            workspace_id=workspace,
            project_id=pid,
            version=body.version,
            platform=body.platform,
            status="SCHEDULED",
            scheduled_at=at,
            external_id=None,
            metadata={
                "mode": "simulation",
                "title": p["title"],
                "description": f"{p['content_type'].capitalize()} short. Includes synthetic narration and original animation.",
                "synthetic_media": True,
            },
        )
        if old:
            job = {**fields, "id": old["id"]}
            c.execute(t.publications.update().where(t.publications.c.id == old["id"]).values(**fields))
        else:
            job = dict(fields, id=uid())
            c.execute(t.publications.insert().values(**job))
        status(c, p, "SCHEDULED", f"{body.platform} simulation scheduled")
        return job


def publish_due(workspace=None):
    count = 0
    with tx(True) as c:
        q = select(t.publications).where(
            t.publications.c.status == "SCHEDULED", t.publications.c.scheduled_at <= now()
        )
        if workspace:
            q = q.where(t.publications.c.workspace_id == workspace)
        # Lock the project before its jobs, matching schedule/cancel lock order.
        for job in c.execute(q.order_by(t.publications.c.project_id).limit(100)).mappings().all():
            p = get_project(c, job["workspace_id"], job["project_id"], True)
            if p["version"] != job["version"] or p["status"] != "SCHEDULED":
                continue
            changed = c.execute(
                t.publications.update()
                .where(t.publications.c.id == job["id"], t.publications.c.status == "SCHEDULED")
                .values(status="SIMULATED", external_id=f"mock-{job['id']}")
            )
            if not changed.rowcount:
                continue
            remaining = c.scalar(
                select(t.publications.c.id).where(
                    t.publications.c.project_id == p["id"],
                    t.publications.c.version == p["version"],
                    t.publications.c.status == "SCHEDULED",
                )
            )
            status(c, p, "SCHEDULED" if remaining else "APPROVED", f"{job['platform']} delivery simulated")
            count += 1
    return count
