import argparse
import os
import json
import shutil
from pathlib import Path
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from . import content, schema_v1 as t
from .config import ROOT, settings
from .contracts import Create, Version
from .db import seed, tx
from .pipeline import execute
from .service import create_project, action
from .storage import folder


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["migrate", "seed", "demo", "openapi", "cleanup"])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.action == "migrate":
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    elif args.action == "seed":
        seed()
    elif args.action == "demo":
        if any(
            os.getenv(key, default) != default
            for key, default in [
                ("STUDIO_SCRIPT_PROVIDER", "mock"),
                ("STUDIO_VOICE_PROVIDER", "flite"),
                ("STUDIO_VISUAL_PROVIDER", "procedural"),
            ]
        ):
            parser.error("The offline demo requires mock/local providers")
        if settings().mode != "local":
            parser.error("Run demo with the local runner")
        seed()
        p = create_project(
            "studio",
            Create(idea=content.MOON_IDEA, content_type="educational"),
            "offline-sample-" + os.getenv("VIDEO_RENDERER", "remotion") + "-r2",
        )
        if p["status"] in {"FAILED", "CANCELLED"}:
            action("studio", "demo", p["id"], "retry", Version(version=p["version"]))
        with tx() as c:
            rid = c.scalar(
                select(t.runs.c.id)
                .join(t.revisions)
                .where(t.revisions.c.project_id == p["id"], t.revisions.c.version == p["version"])
                .order_by(t.runs.c.attempt.desc())
                .limit(1)
            )
        execute(rid)
        src = folder(p["id"], p["version"])
        report = json.loads((src / "quality.json").read_text())
        if not report["passed"]:
            raise SystemExit(f"Sample requires quality review: {report['issues']}")
        out = args.output or ROOT / "examples/lunar-rotation"
        out.mkdir(parents=True, exist_ok=True)
        for name in [
            "final.mp4",
            "thumbnail.jpg",
            "quality.json",
            "manifest.json",
            "composition.json",
            "captions.vtt",
            "captions.srt",
            "words.json",
            "narration.wav",
        ]:
            shutil.copy2(src / name, out / name)
        print(f"{out / 'final.mp4'}  ({report['duration_seconds']}s, {report['width']}×{report['height']})")
    elif args.action == "openapi":
        from .api import app

        (args.output or ROOT / "apps/dashboard/openapi.json").write_text(
            json.dumps(app.openapi(), indent=2) + "\n"
        )
    else:
        # Remove rebuildable intermediate video tracks only after verified archive registration.
        with tx() as c:
            rows = (
                c.execute(select(t.revisions.c.project_id, t.revisions.c.version, t.revisions.c.assets))
                .mappings()
                .all()
            )
        for r in rows:
            if "final.mp4" in r["assets"]:
                (folder(r["project_id"], r["version"]) / "visual.mp4").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
