"""Durable at-most-once submission guard shared by provider workers."""

import hashlib
import json
from collections.abc import Awaitable, Callable
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    MetaData,
    String,
    Table,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from .transport import OutcomeUnknown, RateLimited, Rejected

metadata = MetaData()
operations = Table(
    "integration_operations",
    metadata,
    Column("operation_key", String(240), primary_key=True),
    Column("fingerprint", String(64), nullable=False),
    Column("attempt", String(36), nullable=False),
    Column("state", String(20), nullable=False),
    Column("receipt", JSON),
    Column(
        "updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()
    ),
)


class OperationJournal:
    def __init__(self, engine: Engine):
        self.engine = engine

    def _claim(self, key: str, fingerprint: str, attempt: str) -> dict | None:
        values = {
            "operation_key": key,
            "fingerprint": fingerprint,
            "attempt": attempt,
            "state": "submitting",
        }
        try:
            with self.engine.begin() as connection:
                connection.execute(insert(operations).values(**values))
            return None
        except IntegrityError:
            pass
        with self.engine.begin() as connection:
            table = operations.c
            row = (
                connection.execute(select(operations).where(table.operation_key == key))
                .mappings()
                .one()
            )
            if row["fingerprint"] != fingerprint:
                raise ValueError(
                    "Operation key is already bound to different content or settings"
                )
            if row["state"] == "accepted":
                return row["receipt"]
            if row["state"] == "rejected":
                raise Rejected("Previous submission was declined")
            if row["state"] == "rate_limited":
                won = connection.execute(
                    update(operations)
                    .where(
                        table.operation_key == key,
                        table.state == "rate_limited",
                        table.attempt == row["attempt"],
                    )
                    .values(attempt=attempt, state="submitting", updated_at=func.now())
                ).rowcount
                if won == 1:
                    return None
            raise OutcomeUnknown("Existing submission requires reconciliation")

    def _finish(
        self, key: str, attempt: str, state: str, receipt: dict | None = None
    ) -> None:
        with self.engine.begin() as connection:
            changed = connection.execute(
                update(operations)
                .where(
                    operations.c.operation_key == key,
                    operations.c.attempt == attempt,
                    operations.c.state == "submitting",
                )
                .values(state=state, receipt=receipt, updated_at=func.now())
            ).rowcount
            if changed != 1:
                raise OutcomeUnknown("Submission ownership changed during persistence")

    async def execute(
        self, key: str, intent: dict, submit: Callable[[], Awaitable[dict]]
    ) -> dict:
        """Use a stable workspace/project/version/scene/action key across Temporal retries."""
        if not 1 <= len(key) <= 240:
            raise ValueError("Operation key length must be 1–240 characters")
        fingerprint = hashlib.sha256(
            json.dumps(
                intent, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()
        ).hexdigest()
        attempt = str(uuid4())
        receipt = self._claim(key, fingerprint, attempt)
        if receipt is not None:
            return receipt
        try:
            result = await submit()
        except RateLimited:
            self._finish(key, attempt, "rate_limited")
            raise
        except Rejected:
            self._finish(key, attempt, "rejected")
            raise
        except Exception:
            # A process kill (including cancellation) leaves "submitting", which is also non-retryable.
            self._finish(key, attempt, "unknown")
            raise
        self._finish(key, attempt, "accepted", result)
        return result
