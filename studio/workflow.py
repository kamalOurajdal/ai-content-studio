"""The workflow history contains only IDs and stage indexes."""

from datetime import timedelta
from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

STAGES = ("research", "script", "script", "script", "script", "image", "audio", "audio", "render", "quality")


@workflow.defn
class Production:
    @workflow.run
    async def run(self, run_id: str):
        try:
            for index, queue in enumerate(STAGES):
                await workflow.execute_activity(
                    "production_step",
                    args=[run_id, index],
                    task_queue="studio-" + queue,
                    start_to_close_timeout=timedelta(minutes=75 if queue == "render" else 20),
                    heartbeat_timeout=timedelta(seconds=60),
                    retry_policy=RetryPolicy(
                        initial_interval=timedelta(seconds=2),
                        maximum_interval=timedelta(minutes=2),
                        maximum_attempts=3,
                        non_retryable_error_types=["Stopped", "ValueError", "Problem"],
                    ),
                )
        except ActivityError:
            await workflow.execute_activity(
                "record_failure",
                run_id,
                task_queue="studio-control",
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=5),
            )
            raise
