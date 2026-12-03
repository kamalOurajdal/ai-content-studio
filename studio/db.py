import hashlib
import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import lru_cache
from sqlalchemy import create_engine, event, select
from .config import ROOT, settings
from .schema_v1 import channels, workspaces


def uid():
    return uuid.uuid4().hex


def now():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


@lru_cache
def engine():
    db = create_engine(settings().database, pool_pre_ping=True)
    if db.dialect.name == "sqlite":

        @event.listens_for(db, "connect")
        def setup(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=15000")
            connection.execute("PRAGMA journal_mode=WAL")

    return db


@contextmanager
def tx(write=False):
    with engine().connect() as conn:
        if write and conn.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        with conn.begin_nested() if conn.in_transaction() else conn.begin():
            yield conn
        if conn.in_transaction():
            conn.commit()


def seed():
    default = json.loads((ROOT / "config/channels/default.json").read_text())
    with tx(True) as c:
        if not c.scalar(select(workspaces.c.id).where(workspaces.c.id == "studio")):
            c.execute(workspaces.insert().values(id="studio", name="Studio"))
        if not c.scalar(select(channels.c.id).where(channels.c.id == "observatory")):
            c.execute(channels.insert().values(id="observatory", workspace_id="studio", **default))
