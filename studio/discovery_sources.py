import math
import os
import re
from datetime import datetime
import httpx
from .service import Problem


async def youtube_chart(country):
    key = os.getenv("YOUTUBE_DATA_API_KEY", "")
    if not key:
        raise Problem(503, "Configure the YouTube Data API key for chart discovery")
    async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
        response = await client.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={
                "part": "snippet,statistics",
                "chart": "mostPopular",
                "regionCode": country,
                "hl": "en",
                "maxResults": 25,
            },
            headers={"X-Goog-Api-Key": key},
        )
    if not response.is_success:
        raise Problem(502, f"YouTube chart returned HTTP {response.status_code}")
    items = []
    engagement = {}
    for item in response.json().get("items", []):
        identifier = item.get("id", "")
        snippet = item.get("snippet", {})
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", identifier) or not snippet.get(
            "title"
        ):
            continue
        url = "https://www.youtube.com/watch?v=" + identifier
        items.append(
            (
                snippet["title"][:250],
                url,
                "YouTube regional chart",
                datetime.fromisoformat(snippet["publishedAt"]),
            )
        )
        engagement[url] = {
            k: int(v)
            for k, v in item.get("statistics", {}).items()
            if k in {"viewCount", "likeCount", "commentCount"} and str(v).isdigit()
        }
    return items, engagement


async def embeddings(titles, model):
    if not model or not titles:
        return []
    vectors = []
    async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
        for offset in range(0, len(titles), 32):
            group = titles[offset : offset + 32]
            response = await client.post(
                "http://127.0.0.1:11434/api/embed",
                json={"model": model, "input": group, "truncate": False},
            )
            response.raise_for_status()
            chunk = response.json().get("embeddings")
            if not isinstance(chunk, list) or len(chunk) != len(group):
                raise Problem(502, "Embedding provider returned an incomplete batch")
            for v in chunk:
                if (
                    not isinstance(v, list)
                    or not 1 <= len(v) <= 8192
                    or any(
                        not isinstance(x, (int, float)) or not math.isfinite(x)
                        for x in v
                    )
                ):
                    raise Problem(502, "Invalid semantic embedding")
                norm = math.sqrt(sum(x * x for x in v))
                if not norm:
                    raise Problem(502, "Empty semantic embedding")
                vectors.append([round(x / norm, 7) for x in v])
    return vectors


def near(vector, reference):
    return (
        len(vector) == len(reference)
        and sum(x * y for x, y in zip(vector, reference)) >= 0.88
    )
