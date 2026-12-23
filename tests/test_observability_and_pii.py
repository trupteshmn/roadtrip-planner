"""Tests for Structured JSON Logging, Intent vs. Outcome Capture, OpenTelemetry Tracing, and PII Redaction."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from roadtrip_planner.observability.logging import configure_structured_logging, get_logger
from roadtrip_planner.observability.pii import PiiRedactor
from roadtrip_planner.observability.tracing import configure_tracing
from roadtrip_planner.plugins.observability_plugin import IntentOutcomeObservabilityPlugin


def test_pii_redactor_scrubs_all_sensitive_patterns() -> None:
    redactor = PiiRedactor(enable_cloud_dlp=False)
    sample = (
        "Contact jane.doe@example.com or 415-555-0142. "
        "SSN: 123-45-6789, license plate: 7ABC123, "
        "card 4532 0151 1283 0366, token ghp_1234567890abcdefghij123456."
    )
    scrubbed = redactor.redact_text(sample)
    assert "jane.doe@example.com" not in scrubbed
    assert "415-555-0142" not in scrubbed
    assert "123-45-6789" not in scrubbed
    assert "7ABC123" not in scrubbed
    assert "4532 0151 1283 0366" not in scrubbed
    assert "ghp_1234567890" not in scrubbed
    assert "[REDACTED_EMAIL]" in scrubbed
    assert "[REDACTED_PHONE]" in scrubbed
    assert "[REDACTED_SSN]" in scrubbed
    assert "[REDACTED_CREDIT_CARD]" in scrubbed
    assert "[REDACTED_SECRET]" in scrubbed


def test_pii_redactor_invokes_cloud_dlp_when_enabled() -> None:
    redactor = PiiRedactor(enable_cloud_dlp=True, project_id="demo-project")
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.item.value = "Contact [EMAIL_ADDRESS]"
    mock_client.deidentify_content.return_value = mock_response
    redactor._dlp_client = mock_client

    out = redactor.redact_text("Contact test@example.com")
    assert out == "Contact [EMAIL_ADDRESS]"
    mock_client.deidentify_content.assert_called_once()


def test_structured_json_logging_emits_valid_json_and_scrubs_pii(capsys: pytest.CaptureFixture[str]) -> None:
    configure_structured_logging(force=True)
    log = get_logger("test.structured")
    log.info("booking_audit", email="secret@example.com", note="Call 650-555-0100")

    captured = capsys.readouterr().out.strip().splitlines()
    assert captured
    payload = json.loads(captured[-1])
    assert payload["event"] == "booking_audit"
    assert payload["severity"] == "INFO"
    assert payload["email"] == "[REDACTED_SENSITIVE_FIELD]"
    assert "650-555-0100" not in payload["note"]


@pytest.mark.asyncio
async def test_intent_vs_outcome_plugin_logs_and_emits_otel_spans(capsys: pytest.CaptureFixture[str]) -> None:
    exporter = InMemorySpanExporter()
    provider = configure_tracing(exporter=exporter, force=True)
    configure_structured_logging(force=True)

    plugin = IntentOutcomeObservabilityPlugin()
    fake_tool = SimpleNamespace(name="calculate_scenic_route_segments")
    fake_ctx = SimpleNamespace(invocation_id="inv-trace-01", agent_name="route_scout_agent")

    await plugin.before_tool_callback(
        tool=fake_tool,
        tool_args={"origin_city": "San Francisco", "destination_city": "Los Angeles"},
        tool_context=fake_ctx,
    )
    await plugin.after_tool_callback(
        tool=fake_tool,
        tool_args={"origin_city": "San Francisco", "destination_city": "Los Angeles"},
        tool_context=fake_ctx,
        result={"status": "ok", "corridor_id": "pacific_coast_highway"},
    )
    provider.force_flush()

    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines() if line.startswith("{")]
    intent_logs = [entry for entry in lines if entry.get("event") == "tool_intent"]
    outcome_logs = [entry for entry in lines if entry.get("event") == "tool_outcome"]

    assert len(intent_logs) >= 1
    assert len(outcome_logs) >= 1
    assert intent_logs[-1]["phase"] == "intent"
    assert outcome_logs[-1]["phase"] == "outcome"
    assert outcome_logs[-1]["intent_matched"] is True
    assert outcome_logs[-1]["outcome_status"] == "ok"

    spans = exporter.get_finished_spans()
    assert any(s.name == "tool.calculate_scenic_route_segments" for s in spans)
