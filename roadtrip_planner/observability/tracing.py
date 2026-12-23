"""OpenTelemetry distributed tracing setup with Google Cloud Trace export.

Links spans across user query intake, coordinator routing, parallel/sequential
sub-agents, tool execution (intent & outcome), and async memory consolidation.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter

from roadtrip_planner.config import get_settings
from roadtrip_planner.observability.logging import get_logger
from roadtrip_planner.observability.pii import get_pii_redactor

_TRACING_INITIALIZED = False
logger = get_logger("observability.tracing")


def configure_tracing(
    *,
    exporter: SpanExporter | None = None,
    force: bool = False,
) -> TracerProvider:
    """Configure OpenTelemetry `TracerProvider` and attach Cloud Trace when enabled."""
    global _TRACING_INITIALIZED
    settings = get_settings()

    current = trace.get_tracer_provider()
    if isinstance(current, TracerProvider):
        if exporter is not None:
            current.add_span_processor(SimpleSpanProcessor(exporter))
        _TRACING_INITIALIZED = True
        if not force:
            return current
        return current

    if _TRACING_INITIALIZED and not force:
        if isinstance(current, TracerProvider):
            return current

    resource = Resource.create(
        {
            "service.name": settings.otel_service_name,
            "service.version": "0.1.0",
            "cloud.region": settings.google_cloud_location,
        }
    )
    provider = TracerProvider(resource=resource)

    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    elif settings.enable_cloud_trace and settings.google_cloud_project:
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

            cloud_exporter = CloudTraceSpanExporter(project_id=settings.google_cloud_project)
            provider.add_span_processor(BatchSpanProcessor(cloud_exporter))
            logger.info(
                "otel_cloud_trace_enabled",
                service_name=settings.otel_service_name,
                project_configured=True,
            )
        except Exception as exc:
            logger.warning(
                "otel_cloud_trace_fallback",
                reason=str(exc),
                message="Falling back to in-process OpenTelemetry spans.",
            )

    trace.set_tracer_provider(provider)
    _TRACING_INITIALIZED = True
    return provider


def get_tracer(name: str = "roadtrip_planner") -> trace.Tracer:
    """Return an OpenTelemetry tracer for the given subsystem."""
    configure_tracing()
    return trace.get_tracer(name)


@contextmanager
def traced_span(
    span_name: str,
    attributes: dict[str, Any] | None = None,
) -> Iterator[trace.Span]:
    """Context manager creating a scrubbed OpenTelemetry span."""
    tracer = get_tracer()
    redactor = get_pii_redactor()
    with tracer.start_as_current_span(span_name) as span:
        if attributes:
            for key, raw_val in attributes.items():
                val = redactor.redact_object(raw_val)
                if isinstance(val, (str, bool, int, float)):
                    span.set_attribute(key, val)
                else:
                    span.set_attribute(key, str(val)[:512])
        yield span
