"""Discovery adapters. Only fixed publisher hosts can be contacted by this worker."""

from .discovery_sources import youtube_chart, embeddings, near
import html
import os
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
import httpx
from defusedxml import ElementTree
from sqlalchemy import select
from . import content, schema_v1 as t
from .contracts import Create
from .db import digest, now, tx, uid
from .service import Problem, create_project

FEED = "https://www.nasa.gov/feed/"
SYNONYMS = {
    "lunar": "moon",
    "rotation": "spin",
    "rotates": "spin",
    "rotating": "spin",
    "earths": "earth",
    "observations": "observe",
}


def tokens(title):
    return {
        SYNONYMS.get(w, w)
        for w in re.findall("[a-z]+", title.lower())
        if len(w) > 2 and w not in {"the", "for", "and", "with", "from", "why"}
    }


def score(published, novelty):
    fresh = 0.35
    if published:
        days = max(0, (datetime.now(UTC) - published).total_seconds() / 86400)
        fresh = 1 / (1 + days / 7)
    return round(100 * (0.45 * novelty + 0.30 * fresh + 0.25 * 0.8), 1)


def feed_items(raw):
    root = ElementTree.fromstring(raw)
    for item in root.findall("./channel/item")[:35]:
        title = html.unescape(item.findtext("title") or "").strip()[:250]
        url = item.findtext("link") or ""
        parsed = urlsplit(url)
        if (
            not title
            or parsed.scheme != "https"
            or parsed.hostname not in {"www.nasa.gov", "science.nasa.gov", "nasa.gov"}
        ):
            continue
        try:
            published = parsedate_to_datetime(item.findtext("pubDate", "")).astimezone(UTC)
        except (ValueError, TypeError):
            published = None
        yield title, url, "NASA RSS", published


async def discover(workspace):
    source_mode = os.getenv("TREND_SOURCE", "fixture")
    country = os.getenv("TREND_COUNTRY", "US").upper()
    if not re.fullmatch(r"[A-Z]{2}", country):
        raise Problem(422, "Invalid trend country")
    engagement = {}
    if source_mode == "nasa":
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            async with client.stream("GET", FEED) as response:
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 2_000_000:
                        raise Problem(502, "Trend feed exceeded size limit")
            items = list(feed_items(bytes(data)))
    elif source_mode == "youtube":
        items, engagement = await youtube_chart(country)
    elif source_mode == "fixture":
        items = [
            (content.MOON_IDEA, content.NASA, "Curated NASA example", None),
            ("A letter arrives from tomorrow", None, "Original fiction example", None),
        ]
    else:
        raise Problem(422, "Unknown trend source")
    model = os.getenv("STUDIO_EMBED_MODEL", "")
    vectors = await embeddings([row[0] for row in items], model)
    with tx(True) as c:
        c.execute(select(t.workspaces.c.id).where(t.workspaces.c.id == workspace).with_for_update())
        prior = list(
            c.execute(select(t.topics.c.title).where(t.topics.c.workspace_id == workspace)).scalars()
        )
        saved_vectors = [
            d["embedding"]
            for d in c.scalars(select(t.topics.c.details).where(t.topics.c.workspace_id == workspace))
            if model and d.get("embedding_model") == model and d.get("embedding")
        ]
        for idx, (title, url, source, published) in enumerate(items):
            vector = vectors[idx] if vectors else []
            if vector and any(near(vector, other) for other in saved_vectors):
                continue
            term = tokens(title)
            similarities = [len(term & tokens(other)) / max(1, len(term | tokens(other))) for other in prior]
            nearest = max(similarities, default=0)
            if not term or nearest >= 0.75:
                continue
            c.execute(
                t.topics.insert().values(
                    id=uid(),
                    workspace_id=workspace,
                    title=title,
                    source=source,
                    url=url or "",
                    score=score(published, 1 - nearest),
                    discovered_at=now(),
                    country=country,
                    fingerprint=digest(sorted(term)),
                    details={
                        "published_at": published.isoformat() if published else None,
                        "language": "en-US",
                        "novelty": round(1 - nearest, 3),
                        "engagement": engagement.get(url),
                        "embedding": vector,
                        "embedding_model": model or None,
                        "competition": None,
                        "estimated_cost_usd": 0,
                        "region_basis": "regional chart" if source_mode == "youtube" else "editorial target",
                        "kind": "fiction" if not url else "educational",
                        "reason": "Source suitability, freshness, novelty",
                    },
                )
            )
            prior.append(title)
            if vector:
                saved_vectors.append(vector)
        all_topics = (
            c.execute(
                select(t.topics)
                .where(t.topics.c.workspace_id == workspace)
                .order_by(t.topics.c.score.desc())
                .limit(100)
            )
            .mappings()
            .all()
        )
        automatic = (
            c.execute(select(t.channels).where(t.channels.c.workspace_id == workspace)).mappings().all()
        )
    for chan in automatic:
        if chan["config"].get("mode") != "automatic":
            continue
        from zoneinfo import ZoneInfo

        day = datetime.now(ZoneInfo(chan["timezone"])).date().isoformat()
        key = f"auto-{chan['id']}-{day}"
        with tx() as c:
            exists = c.scalar(
                select(t.projects.c.id).where(
                    t.projects.c.workspace_id == workspace, t.projects.c.request_key == key
                )
            )
            consumed = set(
                c.execute(
                    select(t.projects.c.topic_id).where(t.projects.c.channel_id == chan["id"])
                ).scalars()
            )
        candidate = next(
            (
                row
                for row in all_topics
                if row["id"] not in consumed
                and (
                    row["details"]["kind"] == "fiction"
                    or content.lunar_subject(row["title"])
                    or os.getenv("STUDIO_RESEARCH_PROVIDER") == "brave"
                )
            ),
            None,
        )
        if candidate and not exists:
            create_project(
                workspace,
                Create(
                    idea=candidate["title"],
                    channel_id=chan["id"],
                    topic_id=candidate["id"],
                    content_type=candidate["details"]["kind"],
                ),
                key,
            )
    return all_topics
