"""Opt-in paid media activities. A persisted plan pins parameters and operator quotes."""

import asyncio
import json
import os
import shutil
import time
from decimal import Decimal, ROUND_CEILING
import httpx
from sqlalchemy import select
from . import schema_v1 as t
from .config import ROOT, settings
from .db import digest, engine, tx
from .integrations.fal import MODELS, FalQueue, SceneRequest, hosted_asset
from .integrations.journal import OperationJournal
from .integrations.transport import Access, Rejected, RateLimited
from .integrations.voice import ElevenLabsVoice, VoiceProfile
from .media import ff
from .service import Problem, check, get_project, reserve
from .storage import put_json, sha


def positive(name):
    v = Decimal(os.environ[name])
    if not v.is_finite() or v <= 0:
        raise ValueError(f"Set a positive {name}")
    return v


def plan(directory, p, r):
    out = directory / "media-plan.json"
    if out.exists():
        return json.loads(out.read_text())
    family = os.getenv("STUDIO_VISUAL_PROVIDER", "procedural")
    voice = os.getenv("STUDIO_VOICE_PROVIDER", "flite")
    profile = json.loads((ROOT / "config/quality-profiles.json").read_text())[
        p["profile"]
    ]
    result = {"visual": family, "voice": voice, "scenes": {}, "profile": profile}
    access = Access.from_env()
    if family != "procedural":
        access.check("fal", paid=True)
        if family not in {"veo", "seedance", "wan", "flux"}:
            raise ValueError("Choose a documented text-conditioned fal route")
        quote = positive("STUDIO_FAL_USD_PER_SCENE")
        licensed = os.getenv("STUDIO_FAL_LICENSE_NOTE", "").strip()
        if not licensed:
            raise ValueError("Record the selected model's commercial-use grant")
        result.update(model=MODELS[family], license=licensed)
    if voice != "flite":
        if voice != "elevenlabs":
            raise ValueError("Unknown narration provider")
        access.check("elevenlabs", paid=True)
        result["voice_profile"] = VoiceProfile(
            voice_id=os.environ["STUDIO_LICENSED_VOICE_ID"],
            model_id=os.environ["STUDIO_VOICE_MODEL"],
        ).model_dump()
        rate = positive("STUDIO_VOICE_USD_PER_1K_CHARACTERS")
    for index, scene in enumerate(r["scenes"]):
        row = {}
        if family != "procedural" and index % profile["generated_scene_stride"] == 0:
            request = SceneRequest(
                family=family,
                prompt=f"Original vertical cinematic scene, {scene['variant']} composition. {scene['title']}. Editorial context: {scene['narration']}",
                seconds=None if family == "flux" else 4,
                seed=scene["seed"],
            )
            row["visual"] = {"request": request.model_dump(), "quote": str(quote)}
        if voice != "flite":
            price = (rate * len(scene["narration"]) / 1000).quantize(
                Decimal(".0001"), rounding=ROUND_CEILING
            )
            row["voice"] = {
                "quote": str(price),
                "text": scene["narration"],
                "profile": result["voice_profile"],
            }
        result["scenes"][scene["id"]] = row
    # Pre-authorize the whole media plan before any scene can submit a paid request.
    with tx(True) as c:
        current = get_project(c, p["workspace_id"], p["id"], True)
        check(current, r["version"], {"ESTIMATING_COST"})
        for sid, row in result["scenes"].items():
            if not row:
                continue
            if sum(Decimal(job["quote"]) for job in row.values()) > positive(
                "STUDIO_MAX_SCENE_USD"
            ):
                raise Problem(409, "Scene budget exhausted")
            for kind, job in row.items():
                job["fingerprint"] = digest(
                    [kind, {k: v for k, v in job.items() if k != "quote"}]
                )
                job["key"] = f"media/{p['id']}/{kind}/{job['fingerprint']}"
                cached = settings().data / "paid-cache" / p["id"] / job["fingerprint"]
                job["cost_id"] = reserve(
                    c,
                    p,
                    r,
                    (
                        Decimal(0)
                        if (cached / "done.json").is_file()
                        else Decimal(job["quote"])
                    ),
                    f"{kind}/{sid}",
                )
    temp = out.with_suffix(".tmp")
    put_json(temp, result)
    temp.replace(out)
    return result


def charge_state(p, r, job, state, **usage):
    with tx(True) as c:
        current = get_project(c, p["workspace_id"], p["id"], True)
        if state == "submitted":
            check(current, r["version"], {"GENERATING_ASSETS", "GENERATING_AUDIO"})
        row = (
            c.execute(
                select(t.costs).where(t.costs.c.id == job["cost_id"]).with_for_update()
            )
            .mappings()
            .one()
        )
        recorded = row["usage"]
        if recorded.get("state") == "reconciled":
            return
        if state == "awaiting_invoice" and row["estimated_usd"] == 0:
            state = "reused"
        if state == "submitted":
            c.execute(
                select(t.workspaces.c.id)
                .where(t.workspaces.c.id == p["workspace_id"])
                .with_for_update()
            )
            active = c.scalars(
                select(t.costs.c.usage).where(
                    t.costs.c.workspace_id == p["workspace_id"],
                    t.costs.c.id != row["id"],
                )
            ).all()
            if sum(x.get("state") == "submitted" for x in active) >= int(
                os.getenv("STUDIO_PAID_CONCURRENCY", "2")
            ):
                raise Problem(429, "Paid provider concurrency exhausted")
        fields = {
            "usage": {**recorded, **usage, "state": state, "operation": job["key"]}
        }
        if state in {"rejected", "reused"}:
            fields["reserved_usd"] = 0
        c.execute(
            t.costs.update().where(t.costs.c.id == job["cost_id"]).values(**fields)
        )


async def asset_bytes(client, url, target, hosts):
    hosted_asset(url, hosts)
    async with client.stream(
        "GET", url, follow_redirects=False, timeout=60
    ) as response:
        if response.status_code != 200:
            raise ValueError("Authorized media asset unavailable")
        with target.open("wb") as f:
            async for block in response.aiter_bytes():
                if f.tell() + len(block) > 100_000_000:
                    raise ValueError("Provider media exceeds 100 MB")
                f.write(block)


async def prepare(directory, p, r, kind, plan, client=None):
    """Return normalized scene media. Each network call is outside the API request path."""
    if client is None:
        async with httpx.AsyncClient(trust_env=False) as http:
            return await prepare(directory, p, r, kind, plan, http)
    journal = OperationJournal(engine())
    access = Access.from_env()
    hosts = frozenset(
        filter(None, os.getenv("STUDIO_PROVIDER_MEDIA_HOSTS", "").split(","))
    )
    outputs = []
    for scene in r["scenes"]:
        job = plan["scenes"].get(scene["id"], {}).get(kind)
        if not job:
            continue
        cache = settings().data / "paid-cache" / p["id"] / job["fingerprint"]
        cache.mkdir(exist_ok=True, parents=True)
        receipt = cache / "done.json"
        if not receipt.exists():
            charge_state(p, r, job, "submitted")
            try:
                if kind == "visual":
                    queue = FalQueue(client, journal, access, hosts)
                    req = SceneRequest.model_validate(job["request"])
                    handle = await queue.submit(job["key"], req)
                    charge_state(
                        p,
                        r,
                        job,
                        "submitted",
                        request_id=str(handle.request_id),
                        model=MODELS[req.family],
                    )
                    deadline = time.monotonic() + 900
                    while await queue.status(handle) != "COMPLETED":
                        with tx() as c:
                            current = get_project(c, p["workspace_id"], p["id"])
                        if (
                            current["version"] != r["version"]
                            or current["status"] == "CANCELLED"
                        ):
                            await queue.cancel(handle)
                            raise Problem(
                                409,
                                "Generation cancelled; reconcile any provider usage",
                            )
                        if time.monotonic() > deadline:
                            raise TimeoutError(
                                "Generation polling deadline; retry with the stored handle"
                            )
                        await asyncio.sleep(4)
                    result = await queue.result(handle)
                    image = req.family == "flux"
                    url = (
                        result["images"][0]["url"] if image else result["video"]["url"]
                    )
                    source = cache / ("source.jpg" if image else "source.mp4")
                    await asset_bytes(client, url, source, hosts)
                    # Decode only a known file format from local storage, discard embedded audio and metadata.
                    opts = ["-loop", "1", "-framerate", "30"] if image else []
                    ff(
                        "-loglevel",
                        "error",
                        "-protocol_whitelist",
                        "file",
                        "-f",
                        "image2" if image else "mov",
                        *opts,
                        "-i",
                        source,
                        "-map_metadata",
                        "-1",
                        "-an",
                        "-vf",
                        "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,setsar=1,fps=30",
                        "-t",
                        "4" if image else str(req.seconds),
                        "-threads",
                        "2",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        cache / "clip.mp4",
                    )
                    info = {
                        "file": "clip.mp4",
                        "source_sha256": sha(source),
                        "license": plan["license"],
                        "model": MODELS[req.family],
                    }
                else:

                    def store_audio(data):
                        dest = cache / "source.mp3"
                        dest.write_bytes(data)
                        return dest.name

                    voice = ElevenLabsVoice(
                        client,
                        journal,
                        access,
                        VoiceProfile.model_validate(plan["voice_profile"]),
                        store_audio,
                    )
                    narration = await voice.narrate(job["key"], scene["narration"])
                    ff(
                        "-loglevel",
                        "error",
                        "-protocol_whitelist",
                        "file",
                        "-f",
                        "mp3",
                        "-i",
                        cache / "source.mp3",
                        "-ar",
                        "48000",
                        "-ac",
                        "1",
                        cache / "clip.wav",
                    )
                    put_json(
                        cache / "words.json",
                        [word.model_dump() for word in narration.words],
                    )
                    info = {
                        "file": "clip.wav",
                        "characters": narration.characters,
                        "voice": plan["voice_profile"],
                    }
                put_json(cache / "done.tmp", info)
                (cache / "done.tmp").replace(receipt)
            except RateLimited:
                raise
            except Rejected:
                charge_state(p, r, job, "rejected")
                raise
        record = json.loads(receipt.read_text())
        # The quote remains reserved until the operator reconciles the provider's actual bill.
        charge_state(p, r, job, "awaiting_invoice", **record)
        if kind == "visual":
            shots = directory / "shots"
            shots.mkdir(exist_ok=True)
            shutil.copyfile(cache / "clip.mp4", shots / (scene["id"] + ".mp4"))
        outputs.append(cache)
    return outputs


def reconcile_cost(cost_id, actual, reference):
    if not actual.is_finite() or actual < 0 or not reference.strip():
        raise ValueError("Supply an actual amount and invoice reference")
    with tx(True) as c:
        row = (
            c.execute(select(t.costs).where(t.costs.c.id == cost_id).with_for_update())
            .mappings()
            .one()
        )
        usage = row["usage"]
        if usage.get("state") == "reconciled":
            if row["actual_usd"] == actual and usage.get("invoice") == reference:
                return
            raise Problem(409, "Cost already reconciled to a different invoice entry")
        if not row["provider"].startswith(
            ("visual/", "voice/", "research/")
        ) or usage.get("state") not in {
            "submitted",
            "awaiting_invoice",
        }:
            raise Problem(409, "No external media charge is awaiting reconciliation")
        c.execute(
            t.costs.update()
            .where(t.costs.c.id == cost_id)
            .values(
                actual_usd=actual,
                reserved_usd=0,
                usage={**usage, "state": "reconciled", "invoice": reference},
            )
        )
