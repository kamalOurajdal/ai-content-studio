"""Record worker outcome, identifiers, attempt and stage latency without logging inputs."""

from contextlib import contextmanager
from datetime import UTC, datetime
import json
import logging
import os
import time
from opentelemetry import trace

logger = logging.getLogger("studio")
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())
logger.setLevel(logging.INFO)
logger.propagate = False


def setup_tracing():
    if not os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(
        resource=Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME", "studio")})
    )
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)


@contextmanager
def stage_event(run, index, state, attempt):
    fields = {
        "run_id": run,
        "project_id": run.split("-")[0],
        "stage": state,
        "attempt": attempt,
        "stage_index": index,
    }
    started = time.monotonic()
    with trace.get_tracer("studio.worker").start_as_current_span(state, attributes=fields):
        try:
            yield
        except BaseException as exc:
            fields["error_category"] = type(exc).__name__
            raise
        finally:
            logger.info(
                json.dumps(
                    {
                        **fields,
                        "timestamp": datetime.now(UTC).isoformat(),
                        "duration_ms": round(1000 * (time.monotonic() - started)),
                    }
                )
            )
