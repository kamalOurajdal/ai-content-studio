"""Trusted n8n Telegram Trigger relay. Bot credentials and operator IDs stay on the server."""

import asyncio
import json
import os
import re
import tempfile
from pathlib import Path
import httpx
from sqlalchemy import select
from fastapi import APIRouter, Depends
from . import schema_v1 as t, service
from .auth import Actor, admin
from .contracts import Create, Version
from .db import now, tx
from .service import Problem

router = APIRouter(prefix="/api/v1/automation")


def allow(update):
    callback = update.get("callback_query", {})
    msg = callback.get("message") or update.get("message") or {}
    sender = str((callback.get("from") or msg.get("from") or {}).get("id", ""))
    chat = str(msg.get("chat", {}).get("id", ""))
    allowed = set(os.getenv("TELEGRAM_USER_IDS", "").split(","))
    if (
        not sender
        or sender not in allowed
        or not chat
        or chat != os.getenv("TELEGRAM_CHAT_ID")
        or msg.get("chat", {}).get("type") != "private"
    ):
        raise Problem(403, "Telegram user or chat is unauthorized")
    return sender, chat, msg, callback


def bot_base():
    key = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", key):
        raise Problem(503, "Configure Telegram bot credentials")
    return "https://api.telegram.org/bot" + key


async def voice_text(voice):
    if voice.get("duration", 0) > 90 or voice.get("file_size", 0) > 4_000_000:
        raise Problem(422, "Voice idea is too large")
    model = os.getenv("WHISPER_MODEL_DIR", "")
    if not model or not Path(model).is_dir():
        raise Problem(503, "Configure a local Whisper model for voice intake")
    async with httpx.AsyncClient(timeout=25, trust_env=False) as client:
        res = await client.post(bot_base() + "/getFile", json={"file_id": voice.get("file_id")})
        if res.status_code != 200:
            raise Problem(502, "Telegram voice download unavailable")
        path = res.json().get("result", {}).get("file_path", "")
        if not re.fullmatch(r"voice/[a-zA-Z0-9_-]+\.(oga|ogg)", path):
            raise Problem(422, "Unexpected voice attachment format")
        url = bot_base().replace("org/bot", "org/file/bot") + "/" + path
        with tempfile.NamedTemporaryFile(suffix=".ogg") as f:
            async with client.stream("GET", url) as stream:
                if stream.status_code != 200:
                    raise Problem(502, "Telegram file unavailable")
                async for chunk in stream.aiter_bytes():
                    if f.tell() + len(chunk) > 4_000_000:
                        raise Problem(422, "Voice idea is too large")
                    f.write(chunk)
            f.flush()

            def transcribe():
                from faster_whisper import WhisperModel

                segments, _ = WhisperModel(
                    model, device="cpu", compute_type="int8", local_files_only=True
                ).transcribe(f.name, language="en")
                return " ".join(s.text for s in segments)[:1200]

            return await asyncio.to_thread(transcribe)


@router.post("/telegram")
async def intake(update: dict, a: Actor = Depends(admin)):
    sender, chat, msg, callback = allow(update)
    if not isinstance(update.get("update_id"), int):
        raise Problem(422, "Missing Telegram update ID")
    key = f"tg-{a.workspace_id}-{update['update_id']}"
    with tx() as c:
        old = c.scalar(select(t.webhooks.c.result).where(t.webhooks.c.id == key))
    if old:
        return old
    if callback:
        fields = callback.get("data", "").split("|")
        if len(fields) != 3 or fields[0] not in ("approve", "reject") or not fields[2].isdigit():
            raise Problem(422, "Invalid Telegram action")
        result = service.action(
            a.workspace_id, "telegram-" + sender, fields[1], fields[0], Version(version=int(fields[2]))
        )
        reply = f"{result['title']} · {result['status']}"
    else:
        text = (msg.get("text") or "").strip()
        command, _, arg = text.partition(" ")
        if msg.get("voice"):
            command, arg = "/idea", await voice_text(msg["voice"])
        if command in ("/idea", "/generate"):
            p = service.create_project(a.workspace_id, Create(idea=arg), key)
            reply = f"Queued {p['title']} · {p['id']}"
        elif command in ("/queue", "/status"):
            with tx() as c:
                query = select(t.projects.c.title, t.projects.c.status).where(
                    t.projects.c.workspace_id == a.workspace_id
                )
                if arg:
                    query = query.where(t.projects.c.id == arg)
                rows = c.execute(query.order_by(t.projects.c.updated_at.desc()).limit(8))
                reply = "\n".join(f"{title} · {status}" for title, status in rows) or "No projects."
        elif command == "/trends":
            with tx() as c:
                reply = (
                    "\n".join(
                        c.scalars(
                            select(t.topics.c.title)
                            .where(t.topics.c.workspace_id == a.workspace_id)
                            .order_by(t.topics.c.score.desc())
                            .limit(6)
                        )
                    )
                    or "Discovery has no topics yet."
                )
        elif command in ("/budget", "/analytics"):
            from .api import budget, analytics

            reply = json.dumps(
                budget(a) if command == "/budget" else {"published": analytics(a)["published_count"]},
                default=str,
            )
        elif command in ("/pause", "/resume"):
            with tx(True) as c:
                row = (
                    c.execute(
                        select(t.channels)
                        .where(t.channels.c.workspace_id == a.workspace_id, t.channels.c.id == arg)
                        .with_for_update()
                    )
                    .mappings()
                    .first()
                )
                if not row:
                    raise Problem(404, "Include a channel ID")
                cfg = dict(row["config"])
                if command == "/pause":
                    if cfg["mode"] != "manual":
                        cfg["paused_mode"] = cfg["mode"]
                    cfg["mode"] = "manual"
                else:
                    cfg["mode"] = cfg.pop("paused_mode", cfg["mode"])
                c.execute(t.channels.update().where(t.channels.c.id == row["id"]).values(config=cfg))
                reply = f"{row['name']} · {cfg['mode']}"
        else:
            reply = "Use /idea followed by your concept, /queue, /status, /trends, /budget or /analytics."
    result = {"chat_id": chat, "text": reply}
    with tx(True) as c:
        c.execute(select(t.workspaces.c.id).where(t.workspaces.c.id == a.workspace_id).with_for_update())
        if not c.scalar(select(t.webhooks.c.id).where(t.webhooks.c.id == key)):
            c.execute(t.webhooks.insert().values(id=key, received_at=now(), result=result))
    return result


@router.post("/notifications/{kind}")
async def notify(kind: str, a: Actor = Depends(admin)):
    if kind not in {"completed", "failed"}:
        raise Problem(404, "Unknown notification group")
    chat = os.getenv("TELEGRAM_CHAT_ID")
    if not chat:
        raise Problem(503, "Configure Telegram notification chat")
    states = ["AWAITING_APPROVAL", "SCHEDULED", "PUBLISHED"] if kind == "completed" else ["FAILED"]
    with tx() as c:
        q = (
            select(t.events, t.projects.c.title)
            .join(t.projects)
            .where(t.projects.c.workspace_id == a.workspace_id, t.events.c.status.in_(states))
        )
        rows = c.execute(q.order_by(t.events.c.id.desc()).limit(100)).mappings().all()
    delivered = 0
    async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
        for row in reversed(rows):
            key = f"notify-{row['id']}"
            with tx(True) as c:
                c.execute(
                    select(t.workspaces.c.id).where(t.workspaces.c.id == a.workspace_id).with_for_update()
                )
                if c.scalar(select(t.webhooks.c.id).where(t.webhooks.c.id == key)):
                    continue
                c.execute(t.webhooks.insert().values(id=key, received_at=now(), result={"status": "sending"}))
            payload = {"chat_id": chat, "text": f"{row['title']} · v{row['version']}\n{row['message']}"}
            if row["status"] == "AWAITING_APPROVAL":
                payload["reply_markup"] = {
                    "inline_keyboard": [
                        [
                            {
                                "text": v.capitalize(),
                                "callback_data": f"{v}|{row['project_id']}|{row['version']}",
                            }
                            for v in ["approve", "reject"]
                        ]
                    ]
                }
                base = os.getenv("STUDIO_PUBLIC_ORIGIN", "")
                if base.startswith("https://"):
                    from .storage import asset_url

                    payload["text"] += (
                        "\n" + base.rstrip("/") + asset_url(row["project_id"], row["version"], "preview.mp4")
                    )
            try:
                response = await client.post(bot_base() + "/sendMessage", json=payload)
            except httpx.HTTPError:
                raise Problem(502, "Notification outcome uncertain. Reconcile before resending.")
            outcome = "sent" if response.is_success else "failed"
            with tx(True) as c:
                c.execute(
                    t.webhooks.update().where(t.webhooks.c.id == key).values(result={"status": outcome})
                )
            delivered += int(response.is_success)
    return {"sent": delivered}
