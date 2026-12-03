"""Single-operator delivery service. Use server-owned account and artifact records."""

import hashlib
import os
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Boolean, Column, MetaData, String, Table, select

from studio import schema_v1 as t
from studio.config import settings
from studio.db import tx, uid
from studio.service import Problem, check, get_project, revision, status
from studio.storage import folder, s3

from .buffer import Binding, BufferAdapter, Publication
from .journal import operations
from .transport import OutcomeUnknown, RateLimited, Rejected

accounts = Table(
    "channel_accounts",
    MetaData(),
    Column("channel_id", String(80), primary_key=True),
    Column("service", String(20), primary_key=True),
    Column("organization", String(128), nullable=False),
    Column("remote_channel", String(128), nullable=False),
    Column("enabled", Boolean, nullable=False),
)
REMOTE_STATES = {
    "draft": "MANUAL_REVIEW",
    "needs_approval": "MANUAL_REVIEW",
    "scheduled": "REMOTE_SCHEDULED",
    "sending": "PUBLISHING",
    "sent": "PUBLISHED",
    "error": "FAILED",
}


class ReleaseMetadata(BaseModel):
    """Publishing settings selected by the operator. Asset and disclosure come from the revision."""

    model_config = ConfigDict(extra="forbid")
    caption: str
    requires_platform_review: bool = False
    youtube_title: str | None = None
    youtube_category: str | None = None
    made_for_kids: bool | None = None
    youtube_privacy: str | None = None


async def bind(adapter: BufferAdapter, workspace: str, channel_id: str, binding: Binding) -> None:
    remote = await adapter.channels(binding.organization)
    if not any(row["id"] == binding.channel and row["service"] == binding.service for row in remote):
        raise Problem(422, "This account does not own the selected Buffer channel")
    with tx(True) as c:
        if not c.scalar(
            select(t.channels.c.id)
            .where(t.channels.c.id == channel_id, t.channels.c.workspace_id == workspace)
            .with_for_update()
        ):
            raise Problem(404, "Local channel not found")
        match = (accounts.c.channel_id == channel_id) & (accounts.c.service == binding.service)
        values = {
            "organization": binding.organization,
            "remote_channel": binding.channel,
            "enabled": binding.auto_publish,
        }
        if c.scalar(select(accounts.c.channel_id).where(match)):
            c.execute(accounts.update().where(match).values(**values))
        else:
            c.execute(accounts.insert().values(channel_id=channel_id, service=binding.service, **values))


def delivery_settings() -> tuple[str, str, str]:
    origin = os.environ.get("STUDIO_DELIVERY_ORIGIN", "").rstrip("/")
    bucket = os.environ.get("STUDIO_DELIVERY_BUCKET", "")
    parts = urlsplit(origin)
    if (
        not bucket
        or bucket == settings().bucket
        or parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.port not in (None, 443)
        or parts.query
        or parts.fragment
    ):
        raise ValueError("Configure a separate delivery bucket and its stable HTTPS origin")
    return bucket, origin, parts.hostname


def stage_media(asset: dict, project_id: str, version: int) -> None:
    """Upload only the exact approved bytes to the operator's dedicated distribution bucket."""
    bucket, _, _ = delivery_settings()
    local = folder(project_id, version) / "final.mp4"
    with tempfile.TemporaryFile() as buffer:
        if local.is_file():
            source = local.open("rb")
        elif settings().bucket:
            source = s3().get_object(Bucket=settings().bucket, Key=asset["storage_key"])["Body"]
        else:
            raise Problem(409, "Approved final media is missing")
        digest, size = hashlib.sha256(), 0
        try:
            while chunk := source.read(1024 * 1024):
                size += len(chunk)
                if size > asset["size_bytes"]:
                    raise Problem(409, "Media exceeds its recorded length")
                digest.update(chunk)
                buffer.write(chunk)
        finally:
            source.close()
        if size != asset["size_bytes"] or digest.hexdigest() != asset["sha256"]:
            raise Problem(409, "Media checksum differs from the approved version")
        buffer.seek(0)
        s3().upload_fileobj(
            buffer,
            bucket,
            f"approved/{asset['sha256']}.mp4",
            ExtraArgs={
                "ContentType": "video/mp4",
                "Metadata": {"sha256": asset["sha256"]},
            },
        )


def _record(c, job_id: str, workspace: str):
    job = (
        c.execute(
            select(t.publications).where(
                t.publications.c.id == job_id,
                t.publications.c.workspace_id == workspace,
            )
        )
        .mappings()
        .first()
    )
    if not job or job["metadata"].get("mode") != "buffer":
        raise Problem(404, "Live publication not found")
    return job


def _update(workspace, job_id, new, remote_id=None, external_link=None):
    with tx(True) as c:
        job = _record(c, job_id, workspace)
        p = get_project(c, workspace, job["project_id"], True)
        # The project lock serializes concurrent reconciliations. Keep delivery evidence monotonic.
        job = _record(c, job_id, workspace)
        if job["status"] == "PUBLISHED" or (job["external_id"] and remote_id is None):
            return dict(job)
        meta = {
            **job["metadata"],
            "external_link": external_link or job["metadata"].get("external_link"),
        }
        c.execute(
            t.publications.update()
            .where(t.publications.c.id == job_id)
            .values(status=new, external_id=remote_id or job["external_id"], metadata=meta)
        )
        statuses = (
            c.execute(
                select(t.publications.c.status).where(
                    t.publications.c.project_id == p["id"],
                    t.publications.c.version == job["version"],
                )
            )
            .scalars()
            .all()
        )
        if any(s in {"PUBLISHING", "UNKNOWN", "REMOTE_SCHEDULED", "MANUAL_REVIEW"} for s in statuses):
            overall = "PUBLISHING"
        else:
            overall = "PUBLISHED" if "PUBLISHED" in statuses else "APPROVED"
        if p["version"] == job["version"]:
            status(c, p, overall, f"{job['platform']} delivery {new.lower()}")
        return dict(_record(c, job_id, workspace))


async def deliver(
    adapter: BufferAdapter,
    workspace: str,
    project_id: str,
    version: int,
    platform: str,
    at: datetime,
    release: ReleaseMetadata,
    stage: Callable = stage_media,
) -> dict:
    if at.tzinfo is None:
        raise Problem(422, "A UTC offset is required")
    _, origin, _ = delivery_settings()
    with tx(True) as c:
        p = get_project(c, workspace, project_id, True)
        check(p, version, {"APPROVED", "PUBLISHING", "PUBLISHED"})
        r = revision(c, p)
        if not r["quality"].get("passed") or not c.scalar(
            select(t.approvals.c.id).where(
                t.approvals.c.revision_id == r["id"],
                t.approvals.c.decision == "APPROVED",
            )
        ):
            raise Problem(409, "The exact passing revision requires recorded approval")
        account = (
            c.execute(
                select(accounts).where(
                    accounts.c.channel_id == p["channel_id"],
                    accounts.c.service == platform,
                )
            )
            .mappings()
            .first()
        )
        if not account:
            raise Problem(409, "Bind the destination before scheduling")
        binding = Binding(
            organization=account["organization"],
            channel=account["remote_channel"],
            service=platform,
            auto_publish=account["enabled"],
        )
        media = (
            c.execute(select(t.media).where(t.media.c.revision_id == r["id"], t.media.c.name == "final.mp4"))
            .mappings()
            .first()
        )
        if not media:
            raise Problem(409, "Approved final media is missing")
        asset = dict(media)
        draft = Publication(
            media_url=f"{origin}/approved/{asset['sha256']}.mp4",
            publish_at=at.astimezone(UTC),
            ai_disclosure=True,
            **release.model_dump(),
        )
        adapter.payload(binding, draft)
        meta = {
            "mode": "buffer",
            "binding": binding.model_dump(),
            "draft": draft.model_dump(mode="json"),
            "asset_sha256": asset["sha256"],
            "title": draft.youtube_title or p["title"],
        }
        existing = (
            c.execute(
                select(t.publications).where(
                    t.publications.c.project_id == project_id,
                    t.publications.c.version == version,
                    t.publications.c.platform == platform,
                )
            )
            .mappings()
            .first()
        )
        if existing:
            if any(existing["metadata"].get(k) != v for k, v in meta.items()):
                raise Problem(
                    409,
                    "An existing delivery has different metadata, account, or simulation mode",
                )
            if existing["external_id"]:
                return dict(existing)
            job_id = existing["id"]
        else:
            if at <= datetime.now(UTC):
                raise Problem(422, "Choose a future publication time")
            job_id = uid()
            c.execute(
                t.publications.insert().values(
                    id=job_id,
                    workspace_id=workspace,
                    project_id=project_id,
                    version=version,
                    platform=platform,
                    status="PUBLISHING",
                    scheduled_at=at.astimezone(UTC).isoformat(),
                    metadata=meta,
                )
            )
            status(c, p, "PUBLISHING", f"Preparing approved {platform} delivery")
    # Remote side effects are outside SQL transaction. An immutable key guards every retry.
    stage(asset, project_id, version)
    try:
        receipt = await adapter.schedule("buffer/" + job_id, binding, draft)
    except RateLimited:
        raise
    except Rejected:
        _update(workspace, job_id, "FAILED")
        raise
    except Exception:
        _update(workspace, job_id, "UNKNOWN")
        raise
    return _update(
        workspace,
        job_id,
        REMOTE_STATES.get(receipt["status"], "UNKNOWN"),
        receipt["id"],
        receipt.get("externalLink"),
    )


async def reconcile(
    adapter: BufferAdapter,
    workspace: str,
    job_id: str,
    *,
    remote_id: str | None = None,
    metrics: bool = False,
) -> dict:
    with tx() as c:
        job = _record(c, job_id, workspace)
        saved = c.scalar(select(operations.c.receipt).where(operations.c.operation_key == "buffer/" + job_id))
    known = job["external_id"] or (saved or {}).get("id")
    if remote_id and known and remote_id != known:
        raise Problem(409, "Remote ID differs from the persisted receipt")
    remote_id = known or remote_id
    if not remote_id:
        raise OutcomeUnknown("Look up the submission in Buffer and supply its ID for reconciliation")
    binding = Binding.model_validate(job["metadata"]["binding"])
    remote = await adapter.post(binding, remote_id)
    if not known:
        draft = Publication.model_validate(job["metadata"]["draft"])
        # Buffer may transcode an asset. If it cannot be matched, leave the operation unresolved.
        if (
            remote.get("text") != draft.caption
            or not remote.get("dueAt")
            or datetime.fromisoformat(remote["dueAt"]) != draft.publish_at
            or draft.media_url not in {a.get("source") for a in remote.get("assets", [])}
        ):
            raise Problem(
                409,
                "Remote post does not independently match caption, time, and approved source URL",
            )
    result = _update(
        workspace,
        job_id,
        REMOTE_STATES.get(remote["status"], "UNKNOWN"),
        remote_id,
        remote.get("externalLink"),
    )
    if metrics and result["status"] == "PUBLISHED":
        data = await adapter.post(binding, remote_id, metrics=True)
        observed = data.get("metricsUpdatedAt")
        if observed and data.get("metrics") is not None:
            with tx(True) as c:
                c.execute(select(t.publications.c.id).where(t.publications.c.id == job_id).with_for_update())
                if not c.scalar(
                    select(t.snapshots.c.id).where(
                        t.snapshots.c.publication_id == job_id,
                        t.snapshots.c.observed_at == observed,
                    )
                ):
                    c.execute(
                        t.snapshots.insert().values(
                            id=uid(),
                            publication_id=job_id,
                            observed_at=observed,
                            metrics={
                                x["type"]: {"value": x["value"], "unit": x["unit"]} for x in data["metrics"]
                            },
                        )
                    )
    return result
