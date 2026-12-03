import asyncio
import fcntl
import logging
import os
from contextlib import AsyncExitStack
from sqlalchemy import select
from temporalio import activity
from temporalio.client import Client
from temporalio.exceptions import ApplicationError, WorkflowAlreadyStartedError
from temporalio.worker import Worker
from . import pipeline, schema_v1 as t
from .config import settings
from .db import tx
from .service import Problem, publish_due
from .observability import stage_event, setup_tracing
from .workflow import Production, STAGES

log = logging.getLogger("studio.worker")


def observed_step(run_id, index, attempt):
    with stage_event(run_id, index, pipeline.PIPELINE_STATES[index], attempt):
        pipeline.step(run_id, index)


@activity.defn
async def production_step(run_id: str, index: int):
    work = asyncio.create_task(asyncio.to_thread(observed_step, run_id, index, activity.info().attempt))
    while not work.done():
        activity.heartbeat(run_id, index)
        await asyncio.wait([work], timeout=10)
    try:
        work.result()
    except (pipeline.Stopped, ValueError, Problem) as exc:
        if isinstance(exc, Problem) and exc.status in (429, 502, 503):
            if activity.info().attempt >= 3:
                await asyncio.to_thread(pipeline.mark_failed, run_id, str(exc))
            raise ApplicationError(str(exc), type="TransientActivityError") from exc
        await asyncio.to_thread(pipeline.mark_failed, run_id, str(exc))
        raise ApplicationError(str(exc), type=type(exc).__name__, non_retryable=True) from exc
    except Exception as exc:
        if activity.info().attempt >= 3:
            await asyncio.to_thread(pipeline.mark_failed, run_id, str(exc))
        raise


@activity.defn
async def record_failure(run_id: str):
    await asyncio.to_thread(
        pipeline.mark_failed, run_id, "Activity retries exhausted. Inspect the worker log."
    )


def pending(local=False):
    with tx() as c:
        states = ["PENDING", "RUNNING"] if local else ["PENDING"]
        return (
            c.execute(
                select(t.runs.c.id).where(t.runs.c.status.in_(states)).order_by(t.runs.c.created_at).limit(25)
            )
            .scalars()
            .all()
        )


async def dispatcher(client):
    while True:
        for rid in await asyncio.to_thread(pending):
            try:
                await client.start_workflow(
                    Production.run, rid, id="production-" + rid, task_queue="studio-control"
                )
            except WorkflowAlreadyStartedError:
                pass
            with tx(True) as c:
                c.execute(
                    t.runs.update()
                    .where(t.runs.c.id == rid, t.runs.c.status == "PENDING")
                    .values(status="DISPATCHED")
                )
        await asyncio.to_thread(publish_due)
        await asyncio.sleep(2)


async def temporal():
    client = await Client.connect(
        os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233"), namespace=os.getenv("TEMPORAL_NAMESPACE", "default")
    )
    queues = set(os.getenv("WORKER_QUEUES", ",".join(sorted(set(STAGES) | {"control"}))).split(","))
    concurrency = int(os.getenv("WORKER_CONCURRENCY", "2"))
    async with AsyncExitStack() as stack:
        for queue in queues:
            worker = Worker(
                client,
                task_queue="studio-" + queue,
                workflows=[Production] if queue == "control" else [],
                activities=[record_failure] if queue == "control" else [production_step],
                max_concurrent_activities=1 if queue == "render" else concurrency,
            )
            await stack.enter_async_context(worker)
        if "control" in queues:
            await dispatcher(client)
        else:
            await asyncio.Event().wait()


def local_tick():
    # A single host local runner resumes committed checkpoints after a process exit.
    with (settings().data / ".local-worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        for rid in pending(True):
            try:
                pipeline.execute(rid)
            except Exception:
                log.exception("Production failed", extra={"run_id": rid})
        publish_due()


async def main():
    setup_tracing()
    if settings().mode == "temporal":
        await temporal()
    elif settings().mode == "local":
        while True:
            await asyncio.to_thread(local_tick)
            await asyncio.sleep(1)
    else:
        raise ValueError("WORKFLOW_MODE must be local or temporal")


if __name__ == "__main__":
    asyncio.run(main())
