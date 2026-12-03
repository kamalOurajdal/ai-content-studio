import asyncio
import base64
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import BaseModel, ConfigDict
from sqlalchemy import create_engine

from studio.integrations.buffer import Binding, BufferAdapter, ManualReview, Publication
from studio.integrations.fal import FalQueue, SceneRequest
from studio.integrations.journal import OperationJournal, metadata
from studio.integrations.language import LanguageAdapter
from studio.integrations.transport import (
    Access,
    InvalidResponse,
    OutcomeUnknown,
    ProviderDisabled,
    RateLimited,
)
from studio.integrations.voice import ElevenLabsVoice, VoiceProfile, aligned_words


@pytest.fixture
def journal(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'journal.db'}")
    metadata.create_all(engine)
    try:
        yield OperationJournal(engine)
    finally:
        engine.dispose()


class Script(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hook: str


@pytest.mark.parametrize(
    "vendor, response",
    [
        (
            "openai",
            {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": '{"hook":"Gravity"}'}],
                    }
                ],
                "usage": {"input_tokens": 10, "output_tokens": 3},
            },
        ),
        (
            "anthropic",
            {
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": '{"hook":"Gravity"}'}],
                "usage": {"input_tokens": 10, "output_tokens": 3},
            },
        ),
        (
            "gemini",
            {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"text": '{"hook":"Gravity"}'}]},
                    }
                ],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 3},
            },
        ),
        (
            "ollama",
            {
                "done": True,
                "done_reason": "stop",
                "message": {"content": '{"hook":"Gravity"}'},
                "prompt_eval_count": 10,
                "eval_count": 3,
            },
        ),
    ],
)
def test_structured_languages(journal, vendor, response):
    async def run():
        calls = []

        def reply(req):
            calls.append(json.loads(req.content))
            return httpx.Response(200, json=response)

        secrets = {k: "test-key" for k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY")}
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            adapter = LanguageAdapter(
                client,
                journal,
                Access(frozenset({vendor}), paid=True),
                vendor,
                "fixture",
                secrets,
            )
            for _ in range(2):
                output = await adapter.generate(
                    "w/p/1/script",
                    system="Return a script",
                    prompt="Gravity",
                    output=Script,
                )
                assert (
                    output.document.hook,
                    output.input_tokens,
                    output.output_tokens,
                ) == ("Gravity", 10, 3)
            with pytest.raises(ValueError):
                await adapter.generate(
                    "w/p/1/script",
                    system="Return a script",
                    prompt="Ocean",
                    output=Script,
                )
            assert len(calls) == 1
            assert '"hook"' in json.dumps(calls[0])

    asyncio.run(run())


def test_queue_resume_and_fixed_status_origin(journal):
    rid = "9fba7208-a0af-4e17-9b83-911b65275468"

    async def run():
        urls = []

        def reply(req):
            urls.append(str(req.url))
            assert req.headers["Authorization"] == "Key secret"
            if req.method == "POST":
                assert json.loads(req.content)["duration"] == "6s"
                return httpx.Response(
                    200,
                    json={
                        "request_id": rid,
                        "status_url": "https://untrusted.invalid/read",
                    },
                )
            return httpx.Response(200, json={"status": "COMPLETED"})

        args = {"family": "veo", "prompt": "A storm overhead", "seconds": 6}
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            adapter = FalQueue(
                client,
                journal,
                Access(frozenset({"fal"}), paid=True),
                secrets={"FAL_KEY": "secret"},
            )
            first = await adapter.submit("work/proj/1/sceneA", SceneRequest(**args))
            recovered = await adapter.submit("work/proj/1/sceneA", SceneRequest(**args))
            assert recovered == first
            assert await adapter.status(recovered) == "COMPLETED"
            assert urls == [
                "https://queue.fal.run/fal-ai/veo3.1/fast",
                f"https://queue.fal.run/fal-ai/veo3.1/requests/{rid}/status",
            ]

    asyncio.run(run())


def test_timeout_never_replays_uncertain_mutation(journal):
    async def run():
        count = 0

        def timeout(req):
            nonlocal count
            count += 1
            raise httpx.ReadTimeout("response lost", request=req)

        async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
            adapter = FalQueue(
                client,
                journal,
                Access(frozenset({"fal"}), paid=True),
                secrets={"FAL_KEY": "secret"},
            )
            for _ in range(2):
                with pytest.raises(OutcomeUnknown):
                    await adapter.submit("w/p/1/flux", SceneRequest(family="flux", prompt="A wave"))
        assert count == 1

    asyncio.run(run())


def test_rate_limited_retry_and_crash(journal):
    async def run():
        async def limited():
            raise RateLimited(45)

        async def accepted():
            return {"id": "generated"}

        with pytest.raises(RateLimited) as exc:
            await journal.execute("retriable", {}, limited)
        assert exc.value.retry_after_seconds == 45
        assert await journal.execute("retriable", {}, accepted) == {"id": "generated"}

        async def crash():
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await journal.execute("crash", {}, crash)
        with pytest.raises(OutcomeUnknown):
            await journal.execute("crash", {}, accepted)

    asyncio.run(run())


def test_single_submit_during_concurrent_calls(journal):
    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def send():
            entered.set()
            await release.wait()
            return {"id": "created"}

        first = asyncio.create_task(journal.execute("same", {}, send))
        await entered.wait()
        with pytest.raises(OutcomeUnknown):
            await journal.execute("same", {}, send)
        release.set()
        assert await first == {"id": "created"}

    asyncio.run(run())


def test_disabled_and_invalid_inputs_never_reach_provider(journal):
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: pytest.fail("unexpected HTTP"))
        ) as client:
            queue = FalQueue(client, journal, Access())
            with pytest.raises(ProviderDisabled):
                await queue.submit("x", SceneRequest(family="flux", prompt="A wave"))
            with pytest.raises(ValueError):
                SceneRequest(
                    family="kling",
                    prompt="a",
                    seconds=5,
                    first_frame="https://untrusted.invalid/a",
                ).payload(frozenset())

    asyncio.run(run())


def test_narration_validates_text_and_stores_audio_once(journal):
    async def run():
        audio = []
        data = {
            "characters": list("One two."),
            "character_start_times_seconds": [i / 10 for i in range(8)],
            "character_end_times_seconds": [(i + 1) / 10 for i in range(8)],
        }

        def reply(req):
            assert req.headers["xi-api-key"] == "secret"
            return httpx.Response(
                200,
                json={
                    "audio_base64": base64.b64encode(b"sample").decode(),
                    "alignment": data,
                },
            )

        def write(binary):
            audio.append(binary)
            return "media/voice.mp3"

        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            voice = ElevenLabsVoice(
                client,
                journal,
                Access(frozenset({"elevenlabs"}), paid=True),
                VoiceProfile(voice_id="voice", model_id="model"),
                write,
                {"ELEVENLABS_API_KEY": "secret"},
            )
            for _ in range(2):
                result = await voice.narrate("once", "One two.")
                assert result.words[-1].model_dump() == {
                    "text": "two.",
                    "start": 0.4,
                    "end": 0.8,
                }
            assert audio == [b"sample"]
            with pytest.raises(InvalidResponse):
                aligned_words("Different script", data)

    asyncio.run(run())


def test_buffer_checks_channel_and_reconciles_accepted_post(journal):
    async def run():
        mutations = []

        def reply(req):
            body = json.loads(req.content)
            if "StudioChannels" in body["query"]:
                data = {"channels": [{"id": "ch", "name": "studio", "service": "instagram"}]}
            elif "createPost" in body["query"]:
                mutations.append(body["variables"]["input"])
                data = {
                    "createPost": {
                        "__typename": "PostActionSuccess",
                        "post": {
                            "id": "remote",
                            "channelId": "ch",
                            "status": "scheduled",
                        },
                    }
                }
            else:
                data = {"post": {"id": "remote", "channelId": "ch", "status": "sent"}}
            return httpx.Response(200, json={"data": data})

        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            adapter = BufferAdapter(
                client,
                journal,
                Access(frozenset({"buffer"}), publishing=True),
                frozenset({"assets.example.org"}),
                {"BUFFER_API_KEY": "secret"},
            )
            binding = Binding(organization="org", channel="ch", service="instagram", auto_publish=True)
            draft = Publication(
                caption="Short film",
                media_url="https://assets.example.org/v1.mp4",
                publish_at=datetime.now(UTC) + timedelta(days=1),
                ai_disclosure=True,
            )
            for _ in range(2):
                assert (await adapter.schedule("post1", binding, draft))["id"] == "remote"
            assert len(mutations) == 1
            assert mutations[0]["metadata"]["instagram"]["isAiGenerated"] is True
            assert (await adapter.post(binding, "remote"))["status"] == "sent"
            with pytest.raises(ManualReview):
                await adapter.schedule("blocked", binding.model_copy(update={"service": "tiktok"}), draft)

    asyncio.run(run())


@pytest.mark.parametrize("vendor", ["gemini", "openai"])
def test_image_routes(journal, vendor):
    from studio.integrations.images import ImageAdapter

    blob = b"\x89PNG\r\n\x1a\nfixture"
    encoded = base64.b64encode(blob).decode()

    async def run():
        calls = []

        def reply(req):
            calls.append(json.loads(req.content))
            if vendor == "openai":
                return httpx.Response(200, json={"data": [{"b64_json": encoded}]})
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "inlineData": {
                                            "data": encoded,
                                            "mimeType": "image/png",
                                        }
                                    }
                                ]
                            }
                        }
                    ]
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            adapter = ImageAdapter(
                client,
                journal,
                Access(frozenset({vendor}), paid=True),
                vendor,
                "eligible-model",
                lambda _blob, _mime: "stored.png",
                {"GEMINI_API_KEY": "key", "OPENAI_API_KEY": "key"},
            )
            for _ in range(2):
                asset = await adapter.generate(
                    "image", "A moonlit pier", blob if vendor == "gemini" else None
                )
                assert (asset.asset, asset.mime) == ("stored.png", "image/png")
        assert len(calls) == 1

    asyncio.run(run())


def test_routing_enforces_budget_method_and_quality():
    from decimal import Decimal

    from studio.integrations.routing import ModelQuote, select_route

    baseline = ModelQuote("low", "text-to-video", Decimal("1.50"), 0.8, 15)
    premium = ModelQuote("premium", "text-to-video", Decimal(4), 0.95, 10, True)
    assert (
        select_route(
            [baseline, premium],
            method="text-to-video",
            budget_usd=Decimal(2),
            min_quality=0.7,
        )
        == baseline
    )
    with pytest.raises(ValueError):
        select_route(
            [baseline, premium],
            method="text-to-video",
            budget_usd=Decimal(2),
            min_quality=0.7,
            native_audio=True,
        )


@pytest.fixture
def app_db(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config

    from studio.config import settings
    from studio.db import engine, seed

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'studio.db'}")
    monkeypatch.setenv("STUDIO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("STUDIO_SIGNING_KEY", "s" * 32)
    monkeypatch.setenv("STUDIO_DELIVERY_BUCKET", "delivery")
    monkeypatch.setenv("STUDIO_DELIVERY_ORIGIN", "https://cdn.example.org")
    settings.cache_clear()
    engine.cache_clear()
    command.upgrade(Config("alembic.ini"), "head")
    seed()
    try:
        yield engine()
    finally:
        engine().dispose()
        engine.cache_clear()
        settings.cache_clear()


def test_authorized_delivery_is_version_locked_and_reconciles_metrics(app_db):
    from sqlalchemy import func, select

    from studio import schema_v1 as t
    from studio.contracts import Create
    from studio.db import tx
    from studio.integrations.delivery import ReleaseMetadata, bind, deliver, reconcile
    from studio.service import Problem, create_project, publish_due

    project = create_project("studio", Create(idea="A fictional boat"), "one")
    pid = project["id"]
    with tx(True) as c:
        c.execute(t.projects.update().where(t.projects.c.id == pid).values(status="APPROVED"))
        c.execute(
            t.revisions.update().where(t.revisions.c.project_id == pid).values(quality={"passed": True})
        )
        c.execute(
            t.approvals.insert().values(
                id="ok",
                revision_id=pid + "-1",
                actor="editor",
                decision="APPROVED",
                reason="",
                created_at=datetime.now(UTC).isoformat(),
            )
        )
        c.execute(
            t.media.insert().values(
                id="final",
                revision_id=pid + "-1",
                name="final.mp4",
                storage_key="private/final.mp4",
                sha256="a" * 64,
                size_bytes=7,
                license="studio original",
            )
        )

    async def run():
        calls = []

        def reply(req):
            body = json.loads(req.content)
            if "StudioChannels" in body["query"]:
                result = {"channels": [{"id": "ch", "service": "instagram"}]}
            elif "createPost" in body["query"]:
                calls.append(body["variables"])
                result = {
                    "createPost": {
                        "__typename": "PostActionSuccess",
                        "post": {"id": "p1", "channelId": "ch", "status": "scheduled"},
                    }
                }
            elif "StudioMetrics" in body["query"]:
                result = {
                    "post": {
                        "id": "p1",
                        "channelId": "ch",
                        "metricsUpdatedAt": "2026-12-01T00:00:00Z",
                        "metrics": [{"type": "impressions", "unit": "count", "value": 24}],
                    }
                }
            else:
                result = {
                    "post": {
                        "id": "p1",
                        "channelId": "ch",
                        "status": "sent",
                        "externalLink": "https://example.org/post",
                    }
                }
            return httpx.Response(200, json={"data": result})

        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
            adapter = BufferAdapter(
                http,
                OperationJournal(app_db),
                Access(frozenset({"buffer"}), publishing=True),
                frozenset({"cdn.example.org"}),
                {"BUFFER_API_KEY": "test"},
            )
            target = Binding(organization="org", channel="ch", service="instagram", auto_publish=True)
            await bind(adapter, "studio", "observatory", target)
            meta = ReleaseMetadata(caption="Film about a boat")
            future = datetime.now(UTC) + timedelta(days=2)
            staged = []

            def stage(asset, _pid, _version):
                staged.append(asset["sha256"])

            with pytest.raises(Problem):
                await deliver(adapter, "studio", pid, 2, "instagram", future, meta, stage)
            with pytest.raises(Problem):
                await deliver(adapter, "other", pid, 1, "instagram", future, meta, stage)
            job = await deliver(adapter, "studio", pid, 1, "instagram", future, meta, stage)
            assert job["status"] == "REMOTE_SCHEDULED"
            assert publish_due() == 0
            again = await deliver(adapter, "studio", pid, 1, "instagram", future, meta, stage)
            assert again["id"] == job["id"] and len(calls) == 1 and staged == ["a" * 64]
            with pytest.raises(Problem):
                await deliver(
                    adapter,
                    "studio",
                    pid,
                    1,
                    "instagram",
                    future,
                    ReleaseMetadata(caption="Edited"),
                    stage,
                )
            for _ in range(2):
                assert (await reconcile(adapter, "studio", job["id"], metrics=True))["status"] == "PUBLISHED"
            with tx() as c:
                assert c.scalar(select(func.count()).select_from(t.snapshots)) == 1
                assert c.scalar(select(t.snapshots.c.metrics))["impressions"]["value"] == 24

    asyncio.run(run())


def test_live_script_reserves_budget_and_reuses_result(app_db, monkeypatch):
    from sqlalchemy import select

    from studio import schema_v1 as t
    from studio.contracts import Create
    from studio.db import tx
    from studio.integrations.script import ScriptRoute, generate_script
    from studio.service import Problem, create_project, revision

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    project = create_project("studio", Create(idea="A fictional archive", budget_usd=0.1), "two")
    with tx(True) as c:
        c.execute(
            t.projects.update().where(t.projects.c.id == project["id"]).values(status="GENERATING_SCRIPT")
        )
        p = dict(c.execute(select(t.projects)).mappings().one())
        rev = revision(c, p)
    route = ScriptRoute(
        vendor="openai",
        model="fixture",
        max_input=3000,
        max_output=1200,
        input_per_million=2,
        output_per_million=5,
    )
    scene = {
        "title": "Archive",
        "variant": "orbit",
        "narration": "An original story.",
        "sources": [],
    }
    calls = []

    def reply(req):
        calls.append(req)
        body = {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps({"scenes": [scene] * 5}),
                        }
                    ],
                }
            ],
            "usage": {"input_tokens": 100, "output_tokens": 200},
        }
        return httpx.Response(200, json=body)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
            policy = Access(frozenset({"openai"}), paid=True)
            with pytest.raises(Problem):
                await generate_script(
                    http,
                    p,
                    rev,
                    route.model_copy(update={"max_input": 100_000}),
                    policy,
                )
            assert not calls
            for _ in range(2):
                result = await generate_script(http, p, rev, route, policy)
                assert len(result) == 5 and result[0]["id"] == "scene-1"
            with tx() as c:
                ledger = c.execute(select(t.costs)).mappings().one()
                assert float(ledger["actual_usd"]) == 0.0012 and ledger["reserved_usd"] == 0
                assert ledger["usage"]["output_tokens"] == 200 and len(calls) == 1

    asyncio.run(run())
