"""Verify bounded source excerpts against independently hosted primary documents."""

from datetime import date
from html.parser import HTMLParser
from urllib.parse import urlsplit
from pydantic import Field
from .contracts import Model, Version
from .db import now
from .service import Problem

TRUSTED = (
    "nasa.gov",
    "esa.int",
    "noaa.gov",
    "usgs.gov",
    "nist.gov",
    "si.edu",
    "nationalarchives.gov.uk",
    "loc.gov",
    "energy.gov",
)


class Source(Model):
    url: str = Field(min_length=12, max_length=1100)
    excerpt: str = Field(min_length=24, max_length=700)
    published: date | None = None


class Claim(Model):
    statement: str = Field(min_length=12, max_length=400)
    sources: list[Source] = Field(min_length=2, max_length=4)


class Evidence(Version):
    claims: list[Claim] = Field(min_length=1, max_length=8)


class Visible(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.ignore = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "noscript"):
            self.ignore += 1

    def handle_endtag(self, tag):
        if tag in ("style", "script", "noscript"):
            self.ignore = max(0, self.ignore - 1)

    def handle_data(self, data):
        if not self.ignore:
            self.parts.append(data)


def publisher(url):
    u = urlsplit(url)
    try:
        port = u.port
    except ValueError:
        raise Problem(422, "Invalid source port")
    if u.scheme != "https" or u.username or u.password or port not in (None, 443) or not u.hostname:
        raise Problem(422, "Source must be an authorized HTTPS publisher")
    for domain in TRUSTED:
        if u.hostname == domain or u.hostname.endswith("." + domain):
            return domain
    raise Problem(422, "Unsupported evidence publisher")


def normalize(text):
    return " ".join(text.split()).casefold()


async def fetch_page(url, client):
    publisher(url)
    async with client.stream("GET", url, timeout=10, follow_redirects=False) as resp:
        if resp.status_code != 200 or "text/html" not in resp.headers.get("content-type", ""):
            raise Problem(422, "Source must resolve directly to an HTML publication")
        data = bytearray()
        async for chunk in resp.aiter_bytes():
            data.extend(chunk)
            if len(data) > 3_500_000:
                raise Problem(422, "Evidence page exceeds the size limit")
    doc = Visible()
    doc.feed(data.decode("utf-8", "replace"))
    return " ".join(doc.parts)


async def verify(body, client, pages=None):
    pages = {} if pages is None else pages
    sources = {}
    claims = []
    for claim in body.claims:
        authorities = {publisher(s.url) for s in claim.sources}
        if len(authorities) < 2:
            raise Problem(422, "Cross-check each claim with two independent publishers")
        ids = []
        for source in claim.sources:
            if source.url not in pages:
                pages[source.url] = normalize(await fetch_page(source.url, client))
            if normalize(source.excerpt) not in pages[source.url]:
                raise Problem(422, "Quoted passage is absent from the retrieved page")
            sid = "src-" + str(len(sources) + 1)
            entry = sources.setdefault(
                source.url,
                {
                    "id": sid,
                    "publisher": publisher(source.url),
                    "url": source.url,
                    "publication_date": str(source.published) if source.published else None,
                    "retrieved_at": now(),
                },
            )
            ids.append({"source_id": entry["id"], "excerpt": source.excerpt})
        claims.append({"claim": claim.statement, "sources": [v["source_id"] for v in ids], "evidence": ids})
    return {
        "kind": "factual",
        "method": "operator-selected passages verified against primary sources",
        "sources": list(sources.values()),
        "claims": claims,
        "requires_editor": True,
    }


def offline_beats(project, rev):
    from .db import digest

    claims = rev["research"]["claims"]
    rows = [("The question", project["idea"])]
    rows.extend((f"Finding {i}", c["claim"]) for i, c in enumerate(claims, 1))
    rows.append(
        (
            "Check the evidence",
            "The source notes identify the original publications and the passages behind each finding.",
        )
    )
    return [
        {
            "id": f"scene-{i}",
            "title": title,
            "narration": line,
            "variant": "orbit",
            "seed": int(digest([project["idea"], i])[:7], 16),
        }
        for i, (title, line) in enumerate(rows, 1)
    ]
