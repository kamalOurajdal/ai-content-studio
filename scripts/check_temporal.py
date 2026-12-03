"""Production workflow acceptance check against a dedicated Temporal test namespace."""

import os
import signal
import subprocess
import sys
import tempfile
import time


def main():
    address = os.environ["TEMPORAL_TEST_ADDRESS"]
    with tempfile.TemporaryDirectory(prefix="studio-temporal-") as scratch:
        os.environ.update(
            STUDIO_DATA=scratch,
            DATABASE_URL="sqlite:///" + scratch + "/studio.db",
            WORKFLOW_MODE="temporal",
            TEMPORAL_ADDRESS=address,
            VIDEO_RENDERER="ffmpeg",
            RENDER_HEIGHT="640",
            STUDIO_ALLOW_PAID="0",
            STUDIO_ALLOW_PUBLISH="0",
            STUDIO_LIVE_ADAPTERS="",
            STUDIO_VOICE_PROVIDER="flite",
            STUDIO_VISUAL_PROVIDER="procedural",
            STUDIO_SCRIPT_PROVIDER="mock",
            STUDIO_TOKEN="t" * 40,
            STUDIO_SIGNING_KEY="s" * 40,
            STORAGE_BUCKET="",
        )
        from alembic import command
        from alembic.config import Config
        from studio.config import ROOT
        from studio.contracts import Create
        from studio.content import MOON_IDEA
        from studio.db import seed
        from studio.service import create_project, detail

        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        seed()

        def launch():
            return subprocess.Popen([sys.executable, "-m", "studio.worker"], start_new_session=True)

        def stop(p):
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=20)

        worker = launch()
        restarted = False
        try:
            p = create_project("studio", Create(idea=MOON_IDEA, content_type="educational"), "temporal-test")
            deadline = time.monotonic() + 360
            while time.monotonic() < deadline:
                if worker.poll() is not None:
                    raise RuntimeError("Worker exited before completing workflow")
                state = detail("studio", p["id"])
                if state["status"] == "RENDERING" and not restarted:
                    stop(worker)
                    worker = launch()
                    restarted = True
                if state["status"] == "FAILED":
                    raise RuntimeError(state["error"])
                if state["status"] == "AWAITING_APPROVAL":
                    assert restarted and state["quality"]["passed"]
                    assert sum(e["status"] == "GENERATING_SCRIPT" for e in state["events"]) == 1
                    print("Temporal completed all stages after a worker restart; script execution count 1")
                    return
                time.sleep(0.25)
            raise TimeoutError("Temporal acceptance workflow exceeded its deadline")
        finally:
            stop(worker)


if __name__ == "__main__":
    main()
