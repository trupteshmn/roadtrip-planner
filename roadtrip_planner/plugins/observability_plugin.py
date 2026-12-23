"""ADK observability plugin capturing Intent vs. Outcome logs, OpenTelemetry spans, and async memory."""

from __future__ import annotations

import time
from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types
from opentelemetry import trace

from roadtrip_planner.memory.async_consolidator import get_memory_consolidator
from roadtrip_planner.observability.logging import get_logger
from roadtrip_planner.observability.pii import get_pii_redactor
from roadtrip_planner.observability.tracing import get_tracer

logger = get_logger("plugins.observability")


class IntentOutcomeObservabilityPlugin(BasePlugin):
    """Logs explicit Intent vs. Outcome records, links OpenTelemetry spans, and triggers async memory."""

    def __init__(self, name: str = "intent_outcome_observability") -> None:
        super().__init__(name=name)
        self._tool_starts: dict[str, tuple[float, trace.Span, dict[str, Any]]] = {}
        self._agent_spans: dict[str, tuple[float, trace.Span]] = {}
        self._run_spans: dict[str, tuple[float, trace.Span, str]] = {}
        self._last_user_text: dict[str, str] = {}

    async def on_user_message_callback(
        self,
        *,
        invocation_context: InvocationContext,
        user_message: types.Content,
    ) -> types.Content | None:
        """Capture scrubbed user intent text for async background memory consolidation."""
        parts = user_message.parts or []
        raw_text = " ".join(p.text for p in parts if getattr(p, "text", None)).strip()
        inv_id = invocation_context.invocation_id
        self._last_user_text[inv_id] = get_pii_redactor().redact_text(raw_text)
        return None

    async def before_run_callback(
        self,
        *,
        invocation_context: InvocationContext,
    ) -> types.Content | None:
        """Start root distributed trace span and log invocation intent."""
        tracer = get_tracer("roadtrip_planner.runner")
        inv_id = invocation_context.invocation_id
        session = invocation_context.session
        span = tracer.start_span(
            "roadtrip.invocation",
            attributes={
                "adk.invocation_id": inv_id,
                "adk.session_id": session.id,
                "adk.user_id": session.user_id,
                "adk.app_name": session.app_name,
            },
        )
        self._run_spans[inv_id] = (time.perf_counter(), span, session.user_id)
        logger.info(
            "invocation_intent",
            phase="intent",
            invocation_id=inv_id,
            session_id=session.id,
            user_id=session.user_id,
            user_query_preview=self._last_user_text.get(inv_id, "")[:200],
        )
        return None

    async def after_run_callback(
        self,
        *,
        invocation_context: InvocationContext,
    ) -> None:
        """Close root span, log invocation outcome, and trigger non-blocking memory consolidation."""
        inv_id = invocation_context.invocation_id
        session = invocation_context.session
        user_text = self._last_user_text.pop(inv_id, "")

        # Schedule background async memory consolidation (never blocks UI response)
        if user_text:
            get_memory_consolidator().schedule_turn_consolidation(
                app_name=session.app_name,
                user_id=session.user_id,
                user_text=user_text,
                session_id=session.id,
            )

        entry = self._run_spans.pop(inv_id, None)
        if entry is not None:
            started_at, span, _ = entry
            elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)
            span.set_attribute("adk.latency_ms", elapsed_ms)
            span.end()
            logger.info(
                "invocation_outcome",
                phase="outcome",
                outcome_status="completed",
                invocation_id=inv_id,
                session_id=session.id,
                latency_ms=elapsed_ms,
            )

    async def before_agent_callback(
        self,
        *,
        agent: BaseAgent,
        callback_context: CallbackContext,
    ) -> types.Content | None:
        """Start per-agent span and log agent execution intent."""
        tracer = get_tracer("roadtrip_planner.agents")
        key = f"{callback_context.invocation_id}:{agent.name}"
        span = tracer.start_span(
            f"agent.{agent.name}",
            attributes={
                "adk.agent_name": agent.name,
                "adk.invocation_id": callback_context.invocation_id,
            },
        )
        self._agent_spans[key] = (time.perf_counter(), span)
        logger.info(
            "agent_intent",
            phase="intent",
            agent_name=agent.name,
            invocation_id=callback_context.invocation_id,
        )
        return None

    async def after_agent_callback(
        self,
        *,
        agent: BaseAgent,
        callback_context: CallbackContext,
    ) -> types.Content | None:
        """End per-agent span and log agent execution outcome."""
        key = f"{callback_context.invocation_id}:{agent.name}"
        entry = self._agent_spans.pop(key, None)
        elapsed_ms = 0.0
        if entry is not None:
            started_at, span = entry
            elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)
            span.set_attribute("adk.latency_ms", elapsed_ms)
            span.end()
        logger.info(
            "agent_outcome",
            phase="outcome",
            outcome_status="completed",
            agent_name=agent.name,
            invocation_id=callback_context.invocation_id,
            latency_ms=elapsed_ms,
        )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Explicitly log the agent's INTENDED tool action BEFORE execution."""
        tracer = get_tracer("roadtrip_planner.tools")
        redacted_args = get_pii_redactor().redact_object(tool_args)
        call_key = f"{tool_context.invocation_id}:{tool_context.agent_name}:{tool.name}"
        span = tracer.start_span(
            f"tool.{tool.name}",
            attributes={
                "adk.agent_name": tool_context.agent_name,
                "adk.tool_name": tool.name,
                "adk.invocation_id": tool_context.invocation_id,
            },
        )
        intent_record = {
            "agent_name": tool_context.agent_name,
            "tool_name": tool.name,
            "intended_args": redacted_args,
        }
        self._tool_starts[call_key] = (time.perf_counter(), span, intent_record)
        logger.info(
            "tool_intent",
            phase="intent",
            invocation_id=tool_context.invocation_id,
            agent_name=tool_context.agent_name,
            tool_name=tool.name,
            intended_args=redacted_args,
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Explicitly log the ACTUAL tool outcome AFTER execution and compare against intent."""
        _ = tool_args
        call_key = f"{tool_context.invocation_id}:{tool_context.agent_name}:{tool.name}"
        entry = self._tool_starts.pop(call_key, None)
        elapsed_ms = 0.0
        intended_args: dict[str, Any] = {}
        if entry is not None:
            started_at, span, intent_record = entry
            elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)
            intended_args = intent_record.get("intended_args", {})
        else:
            span = None

        result_status = result.get("status", "ok") if isinstance(result, dict) else "ok"
        is_error = result_status == "error"
        outcome_status = "guided_error" if is_error else str(result_status)
        intent_matched = not is_error
        error_code = result.get("error_code") if isinstance(result, dict) and is_error else None

        if span is not None:
            span.set_attribute("adk.tool_outcome_status", outcome_status)
            span.set_attribute("adk.tool_intent_matched", intent_matched)
            span.set_attribute("adk.latency_ms", elapsed_ms)
            if error_code:
                span.set_attribute("adk.tool_error_code", str(error_code))
            span.end()

        logger.info(
            "tool_outcome",
            phase="outcome",
            invocation_id=tool_context.invocation_id,
            agent_name=tool_context.agent_name,
            tool_name=tool.name,
            intended_args=intended_args,
            outcome_status=outcome_status,
            intent_matched=intent_matched,
            error_code=error_code,
            latency_ms=elapsed_ms,
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Capture unexpected tool exceptions as structured outcomes and return guided recovery."""
        _ = tool_args
        call_key = f"{tool_context.invocation_id}:{tool_context.agent_name}:{tool.name}"
        entry = self._tool_starts.pop(call_key, None)
        elapsed_ms = 0.0
        if entry is not None:
            started_at, span, _ = entry
            elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)
            span.record_exception(error)
            span.set_attribute("adk.tool_outcome_status", "exception")
            span.set_attribute("adk.tool_intent_matched", False)
            span.end()

        logger.error(
            "tool_outcome",
            phase="outcome",
            invocation_id=tool_context.invocation_id,
            agent_name=tool_context.agent_name,
            tool_name=tool.name,
            outcome_status="exception",
            intent_matched=False,
            error_type=type(error).__name__,
            latency_ms=elapsed_ms,
        )
        return {
            "status": "error",
            "error_code": "UNEXPECTED_TOOL_EXCEPTION",
            "message": f"Tool '{tool.name}' encountered an unexpected error ({type(error).__name__}).",
            "recovery_instructions": (
                "Apologize briefly, avoid exposing internal stack traces, and retry with simpler "
                "parameters or offer an alternative roadtrip step."
            ),
        }

    async def close(self) -> None:
        """Flush background async memory tasks gracefully on shutdown."""
        await get_memory_consolidator().flush()
