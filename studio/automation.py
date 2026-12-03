"""Narrow integration endpoints for n8n schedules."""

from datetime import UTC, datetime
import httpx
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from .auth import Actor, admin
from . import schema_v1 as t
from .db import engine, tx
from .integrations.buffer import BufferAdapter
from .integrations.delivery import reconcile
from .integrations.journal import OperationJournal
from .integrations.transport import Access, ProviderError
from .service import Problem

router = APIRouter(prefix="/api/v1/automation")


@router.get("/budget/{period}")
def report(period: str, a: Actor = Depends(admin)):
    prefix = datetime.now(UTC).strftime("%Y-%m-%d" if period == "daily" else "%Y-%m")
    if period not in {"daily", "monthly"}:
        raise Problem(422, "Choose daily or monthly")
    with tx() as c:
        rows = (
            c.execute(
                select(
                    t.costs.c.provider,
                    func.sum(t.costs.c.actual_usd).label("actual_usd"),
                    func.sum(t.costs.c.reserved_usd).label("reserved_usd"),
                )
                .where(t.costs.c.workspace_id == a.workspace_id, t.costs.c.created_at.startswith(prefix))
                .group_by(t.costs.c.provider)
            )
            .mappings()
            .all()
        )
    return {"period": prefix, "currency": "USD", "providers": rows}


@router.post("/analytics")
async def collect(a: Actor = Depends(admin)):
    with tx() as c:
        rows = (
            c.execute(
                select(t.publications.c.id, t.publications.c.metadata)
                .where(
                    t.publications.c.workspace_id == a.workspace_id,
                    t.publications.c.external_id.is_not(None),
                    t.publications.c.status.in_(["PUBLISHED", "REMOTE_SCHEDULED", "MANUAL_REVIEW"]),
                )
                .order_by(t.publications.c.scheduled_at.desc())
                .limit(100)
            )
            .mappings()
            .all()
        )
    updated, errors = 0, []
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = BufferAdapter(client, OperationJournal(engine()), Access.from_env(), frozenset())
        for row in rows:
            try:
                await reconcile(adapter, a.workspace_id, row["id"], metrics=True)
                updated += 1
            except (ProviderError, Problem) as exc:
                errors.append({"id": row["id"], "reason": str(exc)})
    return {"updated": updated, "issues": errors}
