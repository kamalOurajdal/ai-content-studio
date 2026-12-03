import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from studio import content, media, pipeline, schema_v1 as t, service
from studio.api import app, buckets
from studio.config import ROOT, settings
from studio.db import engine, seed, tx
from studio.worker import pending
from studio.workflow import STAGES


@pytest.fixture
def db(tmp_path, monkeypatch):
    for k in (
        "DATABASE_URL",
        "STUDIO_SCRIPT_PROVIDER",
        "STUDIO_LIVE_ADAPTERS",
        "STUDIO_ALLOW_PUBLISH",
        "STUDIO_ALLOW_PAID",
        "STORAGE_BUCKET",
        "TREND_SOURCE",
        "TELEGRAM_BOT_TOKEN",
        "WHISPER_MODEL_DIR",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("STUDIO_DATA", str(tmp_path))
    monkeypatch.setenv("STUDIO_TOKEN", "a" * 40)
    monkeypatch.setenv("STUDIO_SIGNING_KEY", "b" * 40)
    monkeypatch.setenv(
        "STUDIO_OPERATORS",
        json.dumps(
            [
                {
                    "name": "outside",
                    "role": "viewer",
                    "workspace_id": "elsewhere",
                    "sha256": hashlib.sha256(b"outside").hexdigest(),
                }
            ]
        ),
    )
    settings.cache_clear()
    engine.cache_clear()
    buckets.clear()
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    seed()
    yield
    engine().dispose()
    engine.cache_clear()
    settings.cache_clear()


@pytest.fixture
def api(db):
    with TestClient(app, headers={"Authorization": "Bearer " + "a" * 40}) as client:
        yield client


def new(api, key="first", **extra):
    body = {"idea": content.MOON_IDEA, "content_type": "educational", **extra}
    return api.post("/api/v1/projects", json=body, headers={"Idempotency-Key": key})


def staged(api):
    p = new(api).json()
    run = pending(True)[0]
    for i in range(6):
        pipeline.step(run, i)
    return p, run


def reviewed(api, passed=True):
    p, run = staged(api)
    with tx(True) as c:
        r = service.revision(c, p)
        c.execute(
            t.revisions.update()
            .where(t.revisions.c.id == r["id"])
            .values(quality={"passed": passed}, assets={"final.mp4": "fixture"}, checkpoint=10)
        )
        c.execute(t.runs.update().where(t.runs.c.id == run).values(status="SUCCEEDED"))
        service.status(c, p, "AWAITING_APPROVAL", "fixture inspection")
    return p


def test_migrations_round_trip(db):
    expected = {
        "channel_accounts",
        "integration_operations",
        "video_projects",
        "approvals",
        "workflow_executions",
    }
    assert expected <= set(inspect(engine()).get_table_names())
    cfg = Config(str(ROOT / "alembic.ini"))
    command.downgrade(cfg, "base")
    assert not expected & set(inspect(engine()).get_table_names())
    command.upgrade(cfg, "head")
    assert expected <= set(inspect(engine()).get_table_names())


def test_requests_isolation_and_validation(api):
    assert api.get("/healthz").status_code == 200
    assert api.get("/readyz").status_code == 200
    assert api.get("/api/v1/me", headers={"Authorization": ""}).status_code == 401
    assert new(api, idea="a").status_code == 422
    assert new(api, budget_usd=-2).status_code == 422
    p = new(api)
    assert p.status_code == 202
    assert new(api).json()["id"] == p.json()["id"]
    assert new(api, idea="A different story").status_code == 409
    assert api.get("/api/v1/projects", headers={"Authorization": "Bearer outside"}).json() == []
    assert (
        api.get("/api/v1/projects/" + p.json()["id"], headers={"Authorization": "Bearer outside"}).status_code
        == 404
    )
    assert (
        api.post(
            "/api/v1/projects",
            headers={"Authorization": "Bearer outside", "Idempotency-Key": "b"},
            json={"idea": "Idea"},
        ).status_code
        == 403
    )
    assert api.get("/api/v1/projects?limit=999").status_code == 422
    assert api.post("/api/v1/projects/" + p.json()["id"] + "/approve", json={"version": 1}).status_code == 409


def test_budget_across_projects_and_quote_idempotency(api, monkeypatch):
    monkeypatch.setenv("DAILY_LIMIT_USD", "0.5")
    settings.cache_clear()
    p = new(api, budget_usd=0.5).json()
    q = new(api, "second", budget_usd=1).json()
    with tx(True) as c:
        p = service.get_project(c, "studio", p["id"])
        r = service.revision(c, p)
        first = service.reserve(c, p, r, Decimal(".4"), "fal")
        assert service.reserve(c, p, r, Decimal(".4"), "fal") == first
        q = service.get_project(c, "studio", q["id"])
        with pytest.raises(service.Problem, match="Workspace budget"):
            service.reserve(c, q, service.revision(c, q), Decimal(".2"), "fal")
        with pytest.raises(service.Problem, match="Project budget"):
            service.reserve(c, p, r, Decimal(".2"), "voice")


def test_crash_resumption_and_unsupported_facts(api, monkeypatch):
    p, run = staged(api)
    with tx() as c:
        assert service.revision(c, p)["checkpoint"] == 6
    monkeypatch.setattr(content, "storyboard", lambda _: pytest.fail("Repeated completed script stage"))
    pipeline.step(run, 1)
    assert pending(True) == [run]
    url = "/api/v1/projects/" + p["id"]
    assert api.post(url + "/cancel", json={"version": 1}).json()["status"] == "CANCELLED"
    with pytest.raises(pipeline.Stopped):
        pipeline.step(run, 6)
    assert api.post(url + "/retry", json={"version": 1}).json()["status"] == "CREATED"
    with tx() as c:
        assert service.revision(c, p)["checkpoint"] == 6
    q = new(api, "unknown", idea="How a volcano forms").json()
    with pytest.raises(ValueError, match="no verified evidence"):
        pipeline.execute(q["id"] + "-1-1")
    assert api.get("/api/v1/projects/" + q["id"]).json()["status"] == "FAILED"


def test_stale_approval_regen_and_schedule_idempotency(api):
    p = reviewed(api)
    url = "/api/v1/projects/" + p["id"]
    data = api.get(url).json()
    assert api.post(url + "/approve", json={"version": 1}).json()["status"] == "APPROVED"
    when = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    body = {"version": 1, "scheduled_at": when, "platform": "youtube"}
    first = api.post(url + "/schedule", json=body)
    assert first.status_code == 201
    assert api.post(url + "/schedule", json=body).json()["id"] == first.json()["id"]
    assert api.post(url + "/schedule", json={**body, "platform": "instagram"}).status_code == 201
    scene = data["scenes"][1]
    version2 = api.post(url + "/scenes/" + scene["id"] + "/regenerate", json={"version": 1}).json()
    assert version2["version"] == 2 and version2["quality"] is None
    assert version2["scenes"][0] == data["scenes"][0]
    assert version2["scenes"][1]["seed"] != scene["seed"]
    assert api.post(url + "/approve", json={"version": 1}).status_code == 409
    assert {j["status"] for j in api.get("/api/v1/publications").json()} == {"CANCELLED"}


def test_quality_gate_and_signed_assets(api):
    p = reviewed(api, False)
    url = "/api/v1/projects/" + p["id"]
    assert api.post(url + "/approve", json={"version": 1}).status_code == 409
    signed = api.get(url).json()["assets"]["final.mp4"]
    directory = settings().data / "media" / p["id"] / "v1"
    (directory / "final.mp4").write_bytes(b"fixture")
    assert api.get(signed).content == b"fixture"
    assert api.get(signed.replace("final.mp4", "narration.wav")).status_code == 403
    assert api.get(signed.replace("expires=", "expires=1&x=")).status_code == 403


def test_discovery_auto_mode_telegram_dedupe(api, monkeypatch):
    path = "/api/v1/trends/discover"
    assert len(api.post(path).json()) == 2
    assert len(api.post(path).json()) == 2
    cfg = {"name": "The Observatory", "niche": "space", "mode": "automatic"}
    api.patch("/api/v1/channels/observatory", json=cfg).raise_for_status()
    api.post(path).raise_for_status()
    api.post(path).raise_for_status()
    assert len(api.get("/api/v1/projects").json()) == 1
    monkeypatch.setenv("TELEGRAM_USER_IDS", "22")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "22")
    event = {
        "update_id": 51,
        "message": {
            "from": {"id": 22},
            "chat": {"type": "private", "id": 22},
            "text": "/idea A hidden library in the desert",
        },
    }

    def send():
        return api.post("/api/v1/automation/telegram", json=event)

    assert send().json() == send().json()
    assert len(api.get("/api/v1/projects").json()) == 2
    event["message"]["from"]["id"] = 33
    assert send().status_code == 403


def test_per_platform_result_isolation(api):
    p = reviewed(api)
    url = "/api/v1/projects/" + p["id"]
    api.post(url + "/approve", json={"version": 1}).raise_for_status()
    for k in ("youtube", "tiktok"):
        api.post(
            url + "/schedule",
            json={
                "version": 1,
                "platform": k,
                "scheduled_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            },
        ).raise_for_status()
    with tx(True) as c:
        c.execute(t.publications.update().values(scheduled_at="2020-01-01T00:00:00.000000+00:00"))
        c.execute(
            t.publications.update().where(t.publications.c.platform == "tiktok").values(status="FAILED")
        )
    assert service.publish_due() == 1 and service.publish_due() == 0
    outcomes = {j["platform"]: j["status"] for j in api.get("/api/v1/publications").json()}
    assert outcomes == {"tiktok": "FAILED", "youtube": "SIMULATED"}
    assert api.get("/api/v1/analytics").json()["published_count"] == 0


def test_workflows_have_connected_nodes_and_known_backend_routes():
    assert len(STAGES) == len(service.PIPELINE_STATES)
    files = list((ROOT / "workflows/n8n").glob("*.json"))
    assert len(files) == 11
    for f in files:
        w = json.loads(f.read_text())
        names = {n["name"] for n in w["nodes"]}
        assert not w["active"] and "Call Studio API" in names
        assert all(x in names for x in w["connections"])
        assert any(n["type"].endswith("stickyNote") for n in w["nodes"])
        assert not any("credentials" in n for n in w["nodes"])


@pytest.mark.media
def test_shipped_movie_meets_recorded_contract():
    from studio.storage import sha

    folder = ROOT / "examples/lunar-rotation"
    spec = json.loads((folder / "composition.json").read_text())
    report = json.loads((folder / "quality.json").read_text())
    assert sha(folder / "final.mp4") == report["sha256"] and report["passed"]
    info = media.probe(folder / "final.mp4")
    assert {s["codec_name"] for s in info["streams"]} == {"h264", "aac"}
    assert (spec["width"], spec["height"], spec["fps"]) == (1080, 1920, 30)
    assert (
        abs(sum(s["durationFrames"] for s in spec["scenes"]) / 30 - float(info["format"]["duration"])) < 0.15
    )


@pytest.mark.media
@pytest.mark.skipif(
    os.getenv("RUN_MEDIA_TESTS") != "1", reason="Set RUN_MEDIA_TESTS=1 to perform a full encode"
)
def test_render_from_idea_through_approval(api, monkeypatch):
    monkeypatch.setenv("VIDEO_RENDERER", "ffmpeg")
    monkeypatch.setenv("RENDER_HEIGHT", "640")
    p = new(api).json()
    pipeline.execute(pending(True)[0])
    url = "/api/v1/projects/" + p["id"]
    result = api.get(url).json()
    assert result["status"] == "AWAITING_APPROVAL", result.get("error")
    assert result["quality"]["passed"]
    assert api.get(result["assets"]["captions.vtt"]).text.startswith("WEBVTT")
    assert api.post(url + "/approve", json={"version": 1}).json()["status"] == "APPROVED"


def test_media_plan_reserves_before_spend_and_reuses_assets(api, monkeypatch):
    from studio import production_media as live
    from studio.storage import folder, put_json

    p = new(api, budget_usd=1, profile="premium").json()
    rid = pending(True)[0]
    for i in range(4):
        pipeline.step(rid, i)
    monkeypatch.setenv("STUDIO_ALLOW_PAID", "1")
    monkeypatch.setenv("STUDIO_LIVE_ADAPTERS", "fal")
    monkeypatch.setenv("STUDIO_VISUAL_PROVIDER", "veo")
    monkeypatch.setenv("STUDIO_FAL_LICENSE_NOTE", "Synthetic test grant")
    monkeypatch.setenv("STUDIO_FAL_USD_PER_SCENE", "0.5")
    monkeypatch.setenv("STUDIO_MAX_SCENE_USD", "0.75")
    with pytest.raises(service.Problem, match="budget"):
        pipeline.step(rid, 4)
    with tx() as c:
        assert not c.scalar(select(t.costs.c.id).where(t.costs.c.provider.startswith("visual/")))
    monkeypatch.setenv("STUDIO_FAL_USD_PER_SCENE", "0.1")
    pipeline.step(rid, 4)
    with tx() as c:
        pr = service.get_project(c, "studio", p["id"])
        rev = service.revision(c, pr)
    d = folder(pr["id"], 1)
    plan = json.loads((d / "media-plan.json").read_text())
    for job in plan["scenes"].values():
        cached = settings().data / "paid-cache" / pr["id"] / job["visual"]["fingerprint"]
        cached.mkdir(parents=True, exist_ok=True)
        (cached / "clip.mp4").write_bytes(b"mock clip")
        put_json(cached / "done.json", {"file": "clip.mp4", "model": "test"})
    import asyncio, httpx

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: pytest.fail("Unexpected network submission"))
        ) as client:
            out = await live.prepare(d, pr, rev, "visual", plan, client)
            assert len(out) == 6 and len(list((d / "shots").glob("*.mp4"))) == 6

    asyncio.run(run())
    bill = next(iter(plan["scenes"].values()))["visual"]["cost_id"]
    live.reconcile_cost(bill, Decimal(".085"), "invoice-fixture")
    live.reconcile_cost(bill, Decimal(".085"), "invoice-fixture")
    assert api.get("/api/v1/budget").json()["actual_usd"] == 0.085
