"""Idempotent revision-scoped activities shared by local and Temporal workers."""

import asyncio
import fcntl
from . import production_media, web_research
import json
from sqlalchemy import select
from . import media, schema_v1 as t
from .db import tx, uid
from .service import add_revision, PIPELINE_STATES, reserve, status
from .integrations.script import storyboard as generate_storyboard
from .storage import PUBLIC, archive, folder, put_json

QUEUES = ("research", "script", "script", "script", "script", "image", "audio", "audio", "render", "quality")


class Stopped(Exception):
    pass


def context(c, run_id, lock=False):
    row = (
        c.execute(
            select(t.runs, t.revisions.c.project_id, t.revisions.c.version)
            .join(t.revisions, t.runs.c.revision_id == t.revisions.c.id)
            .where(t.runs.c.id == run_id)
        )
        .mappings()
        .one()
    )
    q = select(t.projects).where(t.projects.c.id == row["project_id"])
    p = dict(c.execute(q.with_for_update() if lock else q).mappings().one())
    if (
        p["version"] != row["version"]
        or row["status"] in ("CANCELLED", "FAILED")
        or p["status"] == "CANCELLED"
    ):
        raise Stopped("Revision or execution is no longer active")
    r = dict(c.execute(select(t.revisions).where(t.revisions.c.id == row["revision_id"])).mappings().one())
    return p, r


def mark_failed(run_id, reason):
    try:
        with tx(True) as c:
            p, r = context(c, run_id, True)
            if r["checkpoint"] >= len(PIPELINE_STATES):
                return
            c.execute(t.runs.update().where(t.runs.c.id == run_id).values(status="FAILED"))
            status(c, p, "FAILED", reason[:650], reason[:650])
    except Stopped:
        pass


def saved_plan(directory):
    file = directory / "media-plan.json"
    if file.is_file():
        return json.loads(file.read_text())
    return {"visual": "procedural", "voice": "flite", "scenes": {}}


def step(run_id, index):
    with tx() as c:
        p, r = context(c, run_id)
    directory = folder(p["id"], p["version"])
    directory.mkdir(exist_ok=True, parents=True)
    # Temporal can time out an activity while its former worker is winding down.
    with (directory / ".activity.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with tx(True) as c:
            p, r = context(c, run_id, True)
            if r["checkpoint"] > index:
                return
            if r["checkpoint"] != index:
                raise RuntimeError("Earlier activity has yet to commit")
            state = PIPELINE_STATES[index]
            c.execute(t.runs.update().where(t.runs.c.id == run_id).values(status="RUNNING"))
            status(c, p, state, state.replace("_", " ").capitalize())
            if state == "ESTIMATING_COST":
                reserve(c, p, r)
        changes = {}
        records = []
        if state == "RESEARCHING" and not r["research"]:
            changes["research"] = web_research.research(p, r)
        elif state == "GENERATING_SCRIPT" and not r["scenes"]:
            changes["scenes"] = generate_storyboard(p, r)
        elif state == "SCRIPT_REVIEW":
            scenes = r["scenes"]
            with tx() as c:
                usage = (
                    c.scalar(
                        select(t.costs.c.usage).where(
                            t.costs.c.revision_id == r["id"], t.costs.c.provider == "script"
                        )
                    )
                    or {}
                )
            prompt = usage.get("configuration", {}).get("prompt_version", "offline-editor-1")
            if not scenes or any(not s["narration"].strip() for s in scenes):
                raise ValueError("Missing narration")
            put_json(
                directory / "script-review.json",
                {
                    "prompt_version": prompt,
                    "review": "operator required",
                    "word_count": sum(len(s["narration"].split()) for s in scenes),
                    "kind": p["content_type"],
                },
            )
        elif state == "GENERATING_STORYBOARD":
            put_json(directory / "storyboard.json", r["scenes"])
        elif state == "ESTIMATING_COST":
            production_media.plan(directory, p, r)
        elif state == "GENERATING_ASSETS":
            plan = saved_plan(directory)
            asyncio.run(production_media.prepare(directory, p, r, "visual", plan))
            put_json(
                directory / "art-direction.json",
                {
                    "template": "orbital-atlas-v1",
                    "profile": p["profile"],
                    "source": plan["visual"],
                    "scenes": [{"id": s["id"], "seed": s["seed"], "shot": s["variant"]} for s in r["scenes"]],
                },
            )
        elif state == "GENERATING_AUDIO":
            plan = saved_plan(directory)
            clips = asyncio.run(production_media.prepare(directory, p, r, "voice", plan))
            media.audio(directory, r["scenes"], p["duration_seconds"], clips)
        elif state == "GENERATING_SUBTITLES":
            media.captions(directory, p)
        elif state == "RENDERING":
            media.render(directory)
        elif state == "QUALITY_CHECK":
            report = media.quality(directory, p)
            put_json(directory / "quality.json", report)
            put_json(
                directory / "manifest.json",
                {
                    "version": p["version"],
                    "title": p["title"],
                    "project_id": p["id"],
                    "script_review": json.loads((directory / "script-review.json").read_text()),
                    "media_provider": json.loads((directory / "art-direction.json").read_text())["source"],
                    "voice": saved_plan(directory).get("voice_profile", "CMU Flite SLT"),
                    "audio_bed": "original synthesized tones",
                    "composition": "composition.json",
                    "captions": "captions.vtt",
                    "audio": "narration.wav",
                    "source_evidence": r["research"],
                    "render_settings": {
                        **json.loads((directory / "renderer.json").read_text()),
                        "audio": "FFmpeg two-pass loudness normalization",
                        "frame_rate": 30,
                    },
                    "signed_off": False,
                    "approval_record": "database",
                    "revision": p["version"],
                    "sha256": report["sha256"],
                },
            )
            plan_path = directory / "media-plan.json"
            plan = json.loads(plan_path.read_text()) if plan_path.exists() else {}
            license_note = (
                plan.get("license", "Studio original procedural visual")
                + "; narration: "
                + plan.get("voice", "flite")
            )
            files = [directory / name for name in sorted(PUBLIC)] + sorted(
                (directory / "shots").glob("*.mp4")
            )
            records = [archive(path, p["id"], p["version"], license_note) for path in files]
            changes.update(quality=report, assets={item["name"]: item["storage_key"] for item in records})
        with tx(True) as c:
            p, r = context(c, run_id, True)
            if records:
                c.execute(t.media.delete().where(t.media.c.revision_id == r["id"]))
            for item in records:
                c.execute(t.media.insert().values(id=uid(), revision_id=r["id"], **item))
            c.execute(
                t.revisions.update()
                .where(t.revisions.c.id == r["id"])
                .values(**changes, checkpoint=index + 1)
            )
            if state == "QUALITY_CHECK":
                passed = changes["quality"]["passed"]
                issues = ", ".join(x["code"] for x in changes["quality"]["issues"])
                msg = "Ready for editorial review" if passed else f"Quality checks require revision: {issues}"
                status(c, p, "AWAITING_APPROVAL" if passed else "FAILED", msg, None if passed else msg)
                c.execute(
                    t.runs.update()
                    .where(t.runs.c.id == run_id)
                    .values(status="SUCCEEDED" if passed else "FAILED")
                )
                c.execute(
                    t.costs.update()
                    .where(t.costs.c.revision_id == r["id"], t.costs.c.provider == "mock")
                    .values(
                        reserved_usd=0,
                        usage={
                            "narration_seconds": changes["quality"]["duration_seconds"],
                            "scenes": len(r["scenes"]),
                            "stored_bytes": sum(item["size_bytes"] for item in records),
                        },
                    )
                )

                if not passed:
                    issues = changes["quality"]["issues"]
                    affected = {sid for issue in issues for sid in issue.get("scene_ids", [])}
                    channel = c.scalar(select(t.channels.c.config).where(t.channels.c.id == p["channel_id"]))
                    limit = min(
                        channel.get("automatic_regenerations", 1), channel.get("max_regenerations", 3)
                    )
                    if affected and all(i.get("scene_ids") for i in issues) and r["regenerations"] < limit:
                        new_scenes = [
                            {**s, "seed": (s["seed"] + 104729) % 2147483647} if s["id"] in affected else s
                            for s in r["scenes"]
                        ]
                        status(c, p, "REGENERATING", "Replacing scenes flagged by technical QC")
                        p["version"] += 1
                        c.execute(
                            t.projects.update().where(t.projects.c.id == p["id"]).values(version=p["version"])
                        )
                        status(c, p, "CREATED", "Bounded scene regeneration queued")
                        add_revision(c, p, new_scenes, r["research"], r["regenerations"] + 1)


def execute(run_id):
    try:
        for index in range(len(PIPELINE_STATES)):
            step(run_id, index)
    except Stopped:
        return
    except Exception as exc:
        mark_failed(run_id, str(exc))
        raise
