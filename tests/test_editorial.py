import asyncio
from datetime import UTC, datetime, timedelta
import httpx
import pytest
from studio.analysis import summarize
from studio.discovery_sources import near
from studio.evidence import Evidence, publisher, verify
from studio.service import Problem


def test_independent_sources_must_contain_supplied_passages():
    excerpt = "Rotation about the axis takes one orbital period."
    urls = ["https://science.nasa.gov/fixture", "https://www.esa.int/fixture"]
    doc = Evidence(
        version=1,
        claims=[
            {
                "statement": "Orbital and rotational periods match.",
                "sources": [{"url": x, "excerpt": excerpt} for x in urls],
            }
        ],
    )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200, headers={"content-type": "text/html"}, text="<p>" + excerpt + "</p>"
                )
            )
        ) as client:
            result = await verify(doc, client)
            assert len(result["claims"][0]["sources"]) == 2
            doc.claims[0].sources[1].excerpt = "A fabricated passage that did not appear in this page."
            with pytest.raises(Problem, match="absent"):
                await verify(doc, client)

    asyncio.run(run())
    for url in [
        "https://nasa.gov.evil.test/",
        "https://nasa.gov@127.0.0.1/",
        "http://nasa.gov/",
        "file:///x",
    ]:
        with pytest.raises(Problem):
            publisher(url)


def test_analysis_uses_latest_snapshot_and_comparable_cohorts():
    at = datetime.now(UTC)
    rows = [
        {
            "publication_id": str(i),
            "platform": "youtube",
            "profile": "premium" if i < 3 else "balanced",
            "scheduled_at": (at - timedelta(days=3)).isoformat(),
            "observed_at": at.isoformat(),
            "metrics": {"views": {"value": 1000 if i < 3 else 100, "unit": "count"}},
        }
        for i in range(6)
    ]
    metrics, recs = summarize(rows + [rows[0]])
    assert metrics[0]["observed_posts"] == 6 and len(recs) == 1
    assert not summarize(rows[:3])[1] and near([1.0, 0.0], [0.99, 0.1])
