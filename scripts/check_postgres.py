"""Run the same migration and transaction smoke check against an isolated PostgreSQL database."""

import os
import secrets
import subprocess
import time
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from studio.config import ROOT
from studio.contracts import Create
from studio.db import seed, tx
from studio import schema_v1 as t
from studio.service import create_project


def check():
    cfg = Config(str(ROOT / "alembic.ini"))
    command.upgrade(cfg, "head")
    seed()
    p = create_project("studio", Create(idea="An observatory at midnight"), "postgres-smoke")
    assert (
        create_project("studio", Create(idea="An observatory at midnight"), "postgres-smoke")["id"] == p["id"]
    )
    with tx() as c:
        assert c.scalar(select(t.projects.c.status).where(t.projects.c.id == p["id"])) == "CREATED"
    print("PostgreSQL migration, foreign keys, submission and idempotency passed")


if __name__ == "__main__":
    if os.getenv("TEST_DATABASE_URL"):
        os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
        check()
    else:
        password = secrets.token_hex(24)
        env = {**os.environ, "POSTGRES_PASSWORD": password}
        container = subprocess.check_output(
            [
                "docker",
                "run",
                "--rm",
                "-d",
                "--pull=never",
                "-e",
                "POSTGRES_PASSWORD",
                "-p",
                "127.0.0.1::5432",
                "postgres:16",
            ],
            env=env,
            text=True,
        ).strip()
        try:
            port = (
                subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True)
                .strip()
                .rsplit(":", 1)[1]
            )
            os.environ["DATABASE_URL"] = f"postgresql+psycopg://postgres:{password}@127.0.0.1:{port}/postgres"
            for _ in range(40):
                ready = subprocess.run(
                    ["docker", "exec", container, "pg_isready", "-h", "127.0.0.1"], capture_output=True
                )
                if ready.returncode == 0:
                    break
                time.sleep(0.5)
            check()
        finally:
            subprocess.run(["docker", "stop", container], check=True, stdout=subprocess.DEVNULL)
