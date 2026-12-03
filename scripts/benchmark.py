"""Compare identical model prompts. Quotes and a paid execution flag are mandatory for submission."""

import argparse
import asyncio
from datetime import UTC, datetime
from decimal import Decimal
import json
import time
import httpx
from sqlalchemy import select
from studio import schema_v1 as t
from studio.config import settings
from studio.db import digest, engine, tx
from studio.integrations.fal import FalQueue, SceneRequest, MODELS
from studio.integrations.journal import OperationJournal
from studio.integrations.transport import Access
from studio.service import reserve, revision
from studio.storage import put_json


def arguments():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--prompt",
        default="A tracking shot over an original lunar atlas. A paper Moon circles a brass globe on a dark observatory desk.",
    )
    parser.add_argument(
        "--models", nargs="+", choices=["veo", "seedance", "wan"], default=["veo", "seedance"]
    )
    parser.add_argument("--quote", action="append", default=[], metavar="MODEL=USD")
    parser.add_argument("--budget-usd", type=Decimal, default=Decimal(0))
    parser.add_argument("--run", help="Operator-chosen stable run ID, required for paid execution")
    parser.add_argument("--authorize-paid", action="store_true")
    parser.add_argument(
        "--grade", metavar="MODEL=SCORE", help="Record a reviewer's score in [0,1] for an existing run"
    )
    return parser.parse_args()


async def main(args):
    if args.run and not __import__("re").fullmatch(r"[a-zA-Z0-9_-]{1,64}", args.run):
        raise ValueError("Invalid run ID")
    run_path = settings().data / "benchmarks" / (args.run or "preview")
    if args.grade:
        model, value = args.grade.split("=", 1)
        if model not in MODELS or not args.run or not 0 <= float(value) <= 1:
            raise ValueError("Choose a run, reviewed model and score from zero to one")
        path = run_path / (model + ".json")
        record = json.loads(path.read_text())
        record["reviewer_score"] = float(value)
        put_json(path, record)
        return
    requests = {
        model: SceneRequest(family=model, prompt=args.prompt, seconds=4, seed=42) for model in args.models
    }
    if not args.authorize_paid:
        print(json.dumps({MODELS[k]: r.payload(frozenset()) for k, r in requests.items()}, indent=2))
        return
    policy = Access.from_env()
    policy.check("fal", paid=True)
    quotes = {k: Decimal(v) for k, v in (s.split("=", 1) for s in args.quote)}
    if (
        not args.run
        or set(quotes) != set(requests)
        or any(not q.is_finite() or q <= 0 for q in quotes.values())
        or sum(quotes.values()) > args.budget_usd
    ):
        raise ValueError(
            "Provide a stable run, one positive ceiling quote per model, and a sufficient total budget"
        )
    # The benchmark uses the normal workspace ledger, with its own cancelled production run.
    # Create and cancel the placeholder transactionally before it can reach a production worker.
    key = "bench-" + args.run
    from studio.db import now, uid
    from studio.service import event

    with tx(True) as c:
        c.execute(select(t.workspaces.c.id).where(t.workspaces.c.id == "studio").with_for_update())
        p = (
            c.execute(
                select(t.projects).where(
                    t.projects.c.workspace_id == "studio", t.projects.c.request_key == key
                )
            )
            .mappings()
            .first()
        )
        fingerprint = digest(
            [args.prompt, args.models, str(args.budget_usd), {k: str(v) for k, v in quotes.items()}]
        )
        if p is None:
            p = dict(
                id=uid(),
                workspace_id="studio",
                channel_id="observatory",
                idea=args.prompt,
                title=f"Model benchmark {args.run}",
                profile="custom",
                content_type="fiction",
                duration_seconds=65,
                budget_usd=args.budget_usd,
                version=1,
                status="CANCELLED",
                created_at=now(),
                updated_at=now(),
                request_key=key,
                request_hash=fingerprint,
            )
            c.execute(t.projects.insert().values(**p))
            rid = p["id"] + "-1"
            c.execute(
                t.revisions.insert().values(
                    id=rid,
                    project_id=p["id"],
                    version=1,
                    scenes=[],
                    research={"type": "benchmark"},
                    quality={},
                    assets={},
                    checkpoint=0,
                    regenerations=0,
                    created_at=now(),
                )
            )
            event(c, p, "CANCELLED", "Benchmark ledger; standalone scene generation only")
        elif p["request_hash"] != fingerprint:
            raise ValueError("Changed parameters need a new authorized benchmark run")
        rev = revision(c, p)
        ledger = {m: reserve(c, p, rev, q, "visual/benchmark-" + m) for m, q in quotes.items()}
    run_path.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(trust_env=False) as client:
        queue = FalQueue(client, OperationJournal(engine()), policy)
        for model, request in requests.items():
            path = run_path / (model + ".json")
            if path.is_file() and json.loads(path.read_text()).get("completed_at"):
                continue
            handle = await queue.submit("benchmark/" + args.run + "/" + model, request)
            started = (
                datetime.now(UTC).isoformat()
                if not path.exists()
                else json.loads(path.read_text())["started_at"]
            )
            record = {
                "model": MODELS[model],
                "request_id": str(handle.request_id),
                "started_at": started,
                "quoted_usd": str(quotes[model]),
                "actual_usd": None,
                "cost_id": ledger[model],
                "reviewer_score": None,
            }
            put_json(path, record)
            deadline = time.monotonic() + 1200
            while await queue.status(handle) != "COMPLETED":
                if time.monotonic() > deadline:
                    raise TimeoutError("Resume with the identical run ID")
                await asyncio.sleep(5)
            result = await queue.result(handle)
            completed = datetime.now(UTC)
            record.update(
                completed_at=completed.isoformat(),
                elapsed_seconds=(completed - datetime.fromisoformat(started)).total_seconds(),
                asset=result.get("video", {}).get("url"),
            )
            with tx(True) as c:
                c.execute(
                    t.costs.update()
                    .where(t.costs.c.id == ledger[model])
                    .values(usage={"state": "awaiting_invoice", "request_id": record["request_id"]})
                )
            put_json(path, record)
            print(path)


if __name__ == "__main__":
    asyncio.run(main(arguments()))
