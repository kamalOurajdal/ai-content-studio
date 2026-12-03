import asyncio
import hmac
import json
import logging
import os
import time
from pathlib import Path
from typing import Annotated, Literal
import httpx
from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
    PlainTextResponse,
)
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from . import schema_v1 as t, service, storage, trends
from .evidence import Evidence, verify
from .auth import Actor, actor, admin, editor
from .config import ROOT, settings
from .contracts import (
    Channel,
    Create,
    Edit,
    Key,
    ProjectDetail,
    ProjectOut,
    Schedule,
    Version,
)
from .db import tx, uid
from .service import Problem

app = FastAPI(title="AI Content Automation Studio", version="1.0.0")
api = APIRouter(prefix="/api/v1")
Viewer = Annotated[Actor, Depends(actor)]
Editor = Annotated[Actor, Depends(editor)]
Admin = Annotated[Actor, Depends(admin)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100000)]
buckets = {}
logger = logging.getLogger("studio.http")


@app.exception_handler(Problem)
async def problem(_, exc):
    return JSONResponse(
        {"detail": exc.detail},
        status_code=exc.status,
        headers={"WWW-Authenticate": "Bearer"} if exc.status == 401 else None,
    )


@app.middleware("http")
async def logs(request, call_next):
    correlation = uid()
    start = time.monotonic()
    key = request.client.host if request.client else "local"
    current = int(start / 60)
    if len(buckets) > 4096:
        buckets.clear()
    minute, count = buckets.get(key, (current, 0))
    count = (count if minute == current else 0) + 1
    buckets[key] = (current, count)
    if count > int(os.getenv("REQUESTS_PER_MINUTE", "600")):
        return JSONResponse(
            {"detail": "Request rate exceeded"}, 429, headers={"Retry-After": "60"}
        )
    response = await call_next(request)
    response.headers["X-Request-ID"] = correlation
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "private, no-store"
    logger.info(
        json.dumps(
            {
                "request_id": correlation,
                "method": request.method,
                "route": getattr(request.scope.get("route"), "path", "unknown"),
                "status": response.status_code,
                "duration_ms": round(1000 * (time.monotonic() - start)),
            }
        )
    )
    return response


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/readyz")
def ready():
    try:
        with tx() as c:
            c.execute(select(t.workspaces.c.id).limit(1))
        if len(settings().signing) < 32 or not (
            settings().token or os.getenv("STUDIO_OPERATORS")
        ):
            raise ValueError()
    except Exception:
        raise Problem(503, "Database migrations or operator configuration required")
    return {"status": "ready", "workflow_mode": settings().mode}


@api.get("/me")
def me(a: Viewer):
    return {"workspace_id": a.workspace_id, "role": a.role, "name": a.name}


@api.get("/channels")
def channels(a: Viewer, limit: Limit = 50, offset: Offset = 0):
    with tx() as c:
        return (
            c.execute(
                select(t.channels)
                .where(t.channels.c.workspace_id == a.workspace_id)
                .order_by(t.channels.c.name)
                .limit(limit)
                .offset(offset)
            )
            .mappings()
            .all()
        )


@api.post("/channels", status_code=201)
def channel_create(body: Channel, a: Admin):
    record = body.model_dump(exclude={"mode", "automatic_publishing"})
    record.update(
        id=uid(),
        workspace_id=a.workspace_id,
        config={
            "mode": body.mode,
            "automatic_publishing": False,
            "max_regenerations": 3,
        },
    )
    with tx(True) as c:
        c.execute(t.channels.insert().values(**record))
    return record


@api.patch("/channels/{cid}")
def channel_update(cid: Key, body: Channel, a: Admin):
    with tx(True) as c:
        existing = (
            c.execute(
                select(t.channels)
                .where(
                    t.channels.c.workspace_id == a.workspace_id, t.channels.c.id == cid
                )
                .with_for_update()
            )
            .mappings()
            .first()
        )
        if not existing:
            raise Problem(404, "Channel not found")
        cfg = {**existing["config"], "mode": body.mode, "automatic_publishing": False}
        values = body.model_dump(exclude={"mode", "automatic_publishing"})
        c.execute(
            t.channels.update()
            .where(t.channels.c.id == cid)
            .values(**values, config=cfg)
        )
        return {**existing, **values, "config": cfg}


@api.get("/projects", response_model=list[ProjectOut])
def projects(
    a: Viewer, limit: Limit = 50, offset: Offset = 0, status: str | None = None
):
    q = select(t.projects).where(t.projects.c.workspace_id == a.workspace_id)
    if status:
        q = q.where(t.projects.c.status == status)
    with tx() as c:
        return (
            c.execute(
                q.order_by(t.projects.c.created_at.desc()).limit(limit).offset(offset)
            )
            .mappings()
            .all()
        )


@api.post("/projects", status_code=202, response_model=ProjectOut)
def new_project(
    body: Create,
    a: Editor,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    return service.create_project(a.workspace_id, body, idempotency_key)


@api.get("/projects/{pid}", response_model=ProjectDetail)
def project(pid: Key, a: Viewer):
    return service.detail(a.workspace_id, pid)


@api.put("/projects/{pid}/research", response_model=ProjectDetail)
async def supply_research(pid: Key, body: Evidence, a: Editor):
    with tx() as c:
        p = service.get_project(c, a.workspace_id, pid)
        service.check(p, body.version, {"FAILED", "REJECTED", "CANCELLED"})
    try:
        async with httpx.AsyncClient(trust_env=False) as client:
            doc = await verify(body, client)
    except httpx.HTTPError as exc:
        raise Problem(502, "Evidence source unavailable") from exc
    with tx(True) as c:
        p = service.get_project(c, a.workspace_id, pid, True)
        service.check(p, body.version, {"FAILED", "REJECTED", "CANCELLED"})
        p["version"] += 1
        c.execute(
            t.projects.update()
            .where(t.projects.c.id == pid)
            .values(version=p["version"])
        )
        service.status(
            c, p, "CREATED", "Source-checked evidence submitted for a new revision"
        )
        service.add_revision(c, p, research=doc)
    return service.detail(a.workspace_id, pid)


@api.get("/projects/{pid}/quality")
def quality(pid: Key, a: Viewer):
    return project(pid, a)["quality"]


@api.get("/projects/{pid}/events")
async def stream(
    pid: Key, a: Viewer, request: Request, after: Annotated[int, Query(ge=0)] = 0
):
    with tx() as c:
        service.get_project(c, a.workspace_id, pid)

    async def events():
        cursor = after
        while not await request.is_disconnected():
            with tx() as c:
                rows = (
                    c.execute(
                        select(t.events)
                        .where(t.events.c.project_id == pid, t.events.c.id > cursor)
                        .order_by(t.events.c.id)
                        .limit(100)
                    )
                    .mappings()
                    .all()
                )
            for row in rows:
                cursor = row["id"]
                yield f"id: {cursor}\ndata: {json.dumps(dict(row))}\n\n"
            if not rows:
                yield ": heartbeat\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


@api.patch("/projects/{pid}/storyboard", response_model=ProjectDetail)
def edit_storyboard(pid: Key, body: Edit, a: Editor):
    return service.revise(a.workspace_id, pid, body)


@api.patch("/projects/{pid}/script", response_model=ProjectDetail)
def edit_script(pid: Key, body: Edit, a: Editor):
    return service.revise(a.workspace_id, pid, body)


@api.post("/projects/{pid}/scenes/{scene_id}/regenerate", response_model=ProjectDetail)
def regenerate(pid: Key, scene_id: Key, body: Version, a: Editor):
    return service.revise(a.workspace_id, pid, body, scene_id)


@api.post("/projects/{pid}/schedule", status_code=201)
def schedule(pid: Key, body: Schedule, a: Admin):
    return service.schedule(a.workspace_id, pid, body)


@api.post("/projects/{pid}/{action}")
def action(
    pid: Key,
    action: Literal["approve", "reject", "cancel", "retry"],
    body: Version,
    a: Editor,
):
    if action in ("approve", "reject") and a.role != "admin":
        raise Problem(403, "Administrator review required")
    return service.action(a.workspace_id, a.name, pid, action, body)


@api.get("/assets/{pid}/{version}/{name:path}", include_in_schema=False)
def asset(pid: Key, version: int, name: str, expires: int, sig: str):
    if (
        not storage.valid_asset(name)
        or expires < int(time.time())
        or not hmac.compare_digest(
            storage.token(f"{pid}/v{version}/{name}", expires), sig
        )
    ):
        raise Problem(403, "Invalid or expired asset link")
    if settings().bucket:
        target = storage.s3_downloads().generate_presigned_url(
            "get_object",
            Params={"Bucket": settings().bucket, "Key": f"{pid}/v{version}/{name}"},
            ExpiresIn=120,
        )
        return RedirectResponse(target, 307)
    path = storage.folder(pid, version) / name
    if not path.is_file():
        raise Problem(404, "Asset unavailable")
    return FileResponse(path)


@api.get("/trends")
def topics(a: Viewer, limit: Limit = 50, offset: Offset = 0):
    with tx() as c:
        return (
            c.execute(
                select(t.topics)
                .where(t.topics.c.workspace_id == a.workspace_id)
                .order_by(t.topics.c.score.desc())
                .limit(limit)
                .offset(offset)
            )
            .mappings()
            .all()
        )


@api.post("/trends/discover")
async def discover(a: Editor):
    try:
        return await trends.discover(a.workspace_id)
    except httpx.HTTPError as exc:
        raise Problem(502, "Trend feed unavailable") from exc


@api.get("/publications")
def publications(a: Viewer, limit: Limit = 50, offset: Offset = 0):
    with tx() as c:
        return (
            c.execute(
                select(t.publications)
                .where(t.publications.c.workspace_id == a.workspace_id)
                .order_by(t.publications.c.scheduled_at.desc())
                .limit(limit)
                .offset(offset)
            )
            .mappings()
            .all()
        )


@api.post("/publications/dispatch")
def dispatch(a: Admin):
    return {"simulated": service.publish_due(a.workspace_id)}


@api.get("/budget")
def budget(a: Viewer):
    with tx() as c:
        totals = (
            c.execute(
                select(
                    *(
                        func.coalesce(func.sum(t.costs.c[k]), 0).label(k)
                        for k in ("estimated_usd", "reserved_usd", "actual_usd")
                    )
                ).where(t.costs.c.workspace_id == a.workspace_id)
            )
            .mappings()
            .one()
        )
        return {
            "currency": "USD",
            **{k: float(v) for k, v in totals.items()},
            "paid_enabled": os.getenv("STUDIO_ALLOW_PAID") == "1",
            "daily_limit_usd": settings().daily,
            "monthly_limit_usd": settings().monthly,
        }


@api.get("/usage")
def usage(a: Viewer, limit: Limit = 50, offset: Offset = 0):
    with tx() as c:
        return (
            c.execute(
                select(t.costs)
                .where(t.costs.c.workspace_id == a.workspace_id)
                .order_by(t.costs.c.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
            .mappings()
            .all()
        )


@api.get("/providers")
def providers(a: Viewer):
    enabled = set(os.getenv("STUDIO_LIVE_ADAPTERS", "").split(","))
    return [
        {
            "id": id,
            "name": name,
            "capabilities": caps,
            "mode": "local" if id == "mock" else "external",
            "enabled": id == "mock" or id in enabled,
        }
        for id, name, caps in [
            (
                "mock",
                "Local studio",
                ["script", "procedural motion", "narration", "mock delivery"],
            ),
            ("openai", "OpenAI", ["language"]),
            ("gemini", "Google Gemini", ["language"]),
            ("anthropic", "Anthropic", ["language"]),
            ("ollama", "Ollama", ["language"]),
            ("fal", "fal.ai", ["image", "video"]),
            ("elevenlabs", "ElevenLabs", ["aligned narration"]),
            ("buffer", "Buffer", ["publishing", "analytics"]),
        ]
    ]


@api.get("/settings")
def configuration(a: Viewer):
    return {
        "mode": settings().mode,
        "live_publishing": os.getenv("STUDIO_ALLOW_PUBLISH") == "1",
        "timezone": "America/New_York",
        "trend_source": os.getenv("TREND_SOURCE", "fixture"),
    }


@api.get("/analytics")
def analytics(a: Viewer):
    with tx() as c:
        count = c.scalar(
            select(func.count())
            .select_from(t.publications)
            .where(
                t.publications.c.workspace_id == a.workspace_id,
                t.publications.c.status == "PUBLISHED",
            )
        )
        rows = (
            c.execute(
                select(
                    t.snapshots,
                    t.publications.c.platform,
                    t.publications.c.project_id,
                    t.publications.c.scheduled_at,
                    t.projects.c.profile,
                )
                .join(
                    t.publications, t.publications.c.id == t.snapshots.c.publication_id
                )
                .join(t.projects, t.projects.c.id == t.publications.c.project_id)
                .where(t.publications.c.workspace_id == a.workspace_id)
                .order_by(t.snapshots.c.observed_at.desc())
                .limit(100)
            )
            .mappings()
            .all()
        )
        from .analysis import summarize

        aggregate, recommendations = summarize(rows)
        return {
            "published_count": count,
            "snapshots": rows,
            "metrics": aggregate,
            "recommendations": recommendations,
            "availability": (
                "Recorded provider metrics"
                if rows
                else "Awaiting authorized platform observations"
            ),
        }


@api.get("/metrics", response_class=PlainTextResponse)
def metrics(a: Admin):
    with tx() as c:
        grouped = c.execute(
            select(t.projects.c.status, func.count())
            .where(t.projects.c.workspace_id == a.workspace_id)
            .group_by(t.projects.c.status)
        ).all()
    return "# TYPE studio_projects gauge\n" + "".join(
        f'studio_projects{{status="{s}"}} {count}\n' for s, count in grouped
    )


from .telegram import router as telegram_router
from .automation import router as automation_router

app.include_router(automation_router)
app.include_router(telegram_router)
app.include_router(api)


class Dashboard(StaticFiles):
    async def get_response(self, path, scope):
        from starlette.exceptions import HTTPException

        try:
            return await super().get_response(path, scope)
        except HTTPException as exc:
            if (
                exc.status_code == 404
                and "." not in Path(path).name
                and not path.startswith("api/")
            ):
                return await super().get_response("index.html", scope)
            raise


frontend = Path(os.getenv("DASHBOARD_DIR", ROOT / "apps/dashboard/dist/browser"))
if frontend.is_dir():
    app.mount("/", Dashboard(directory=frontend, html=True), name="dashboard")
