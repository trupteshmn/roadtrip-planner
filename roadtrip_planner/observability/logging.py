"""Structured JSON logging with Cloud Logging compatibility and automatic PII scrubbing.

All logs emit single-line JSON via `structlog`, include OpenTelemetry trace/span
correlation fields when an active span exists, and pass every field through the
`PiiRedactor` processor before serialization.
"""

from __future__ import annotations

import logging
from typing import Any

import structlog

from roadtrip_planner.config import get_settings
from roadtrip_planner.observability.pii import get_pii_redactor

_CONFIGURED = False


def _inject_cloud_logging_fields(
    _logger: Any, method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Add Google Cloud Logging `severity` and OpenTelemetry trace correlation IDs."""
    event_dict["severity"] = method_name.upper()
    if "event" in event_dict and "message" not in event_dict:
        event_dict["message"] = event_dict["event"]

    try:
        from opentelemetry import trace

        span = trace.get_current_span()
        ctx = span.get_span_context() if span is not None else None
        if ctx is not None and ctx.is_valid:
            trace_hex = format(ctx.trace_id, "032x")
            span_hex = format(ctx.span_id, "016x")
            event_dict["trace_id"] = trace_hex
            event_dict["span_id"] = span_hex
            project_id = get_settings().google_cloud_project
            if project_id:
                event_dict["logging.googleapis.com/trace"] = (
                    f"projects/{project_id}/traces/{trace_hex}"
                )
                event_dict["logging.googleapis.com/spanId"] = span_hex
    except Exception:
        pass
    return event_dict


def _redact_pii_processor(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Scrub PII from every structured log key/value before JSON emission."""
    redactor = get_pii_redactor()
    return redactor.redact_object(event_dict)


def configure_structured_logging(force: bool = False) -> None:
    """Initialize process-wide structured JSON logging."""
    global _CONFIGURED
    if _CONFIGURED and not force:
        return

    settings = get_settings()
    level = getattr(logging, settings.log_level.upper(), logging.INFO)

    logging.basicConfig(
        format="%(message)s",
        level=level,
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _inject_cloud_logging_fields,
            _redact_pii_processor,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(sort_keys=True),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )
    _CONFIGURED = True


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a bound structured JSON logger for the given component."""
    configure_structured_logging()
    return structlog.get_logger(component=name)
