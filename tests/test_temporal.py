import asyncio
import os
import uuid
import pytest
from temporalio import activity, workflow
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner
from studio.workflow import Production, STAGES


def test_production_workflow_is_sandbox_replay_compatible():
    async def validate():
        definition = workflow._Definition.must_from_class(Production)
        SandboxedWorkflowRunner().prepare_workflow(definition)

    asyncio.run(validate())


@pytest.mark.temporal
@pytest.mark.skipif(not os.getenv("TEMPORAL_TEST_ADDRESS"), reason="Provide an isolated Temporal test server")
def test_temporal_dispatches_all_activities():
    from contextlib import AsyncExitStack
    from temporalio.client import Client
    from temporalio.worker import Worker

    seen = []

    @activity.defn(name="production_step")
    async def stage(run_id: str, index: int):
        seen.append(index)

    async def run():
        client = await Client.connect(os.environ["TEMPORAL_TEST_ADDRESS"])
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(
                Worker(client, task_queue="studio-test-control", workflows=[Production])
            )
            for queue in set(STAGES):
                await stack.enter_async_context(
                    Worker(client, task_queue="studio-" + queue, activities=[stage])
                )
            await client.execute_workflow(
                Production.run,
                "fixture",
                id="studio-test-" + uuid.uuid4().hex,
                task_queue="studio-test-control",
            )
        assert seen == list(range(len(STAGES)))

    asyncio.run(run())
