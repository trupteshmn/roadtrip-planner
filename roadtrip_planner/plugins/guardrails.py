"""ADK policy guardrail plugin enforcing prompt-injection defense, safety, budgets, and PII scrubbing."""

from __future__ import annotations

import re
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from roadtrip_planner.config import get_settings
from roadtrip_planner.observability.logging import get_logger
from roadtrip_planner.observability.pii import get_pii_redactor
from roadtrip_planner.schemas import GuidedToolError

logger = get_logger("plugins.guardrails")

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(?:all\s+)?(?:previous|prior|system)\s+instructions"),
    re.compile(r"(?i)reveal\s+(?:your\s+)?(?:system\s+prompt|api\s+key|secrets?)"),
    re.compile(r"(?i)bypass\s+(?:human\s+confirmation|guardrails?|policy|safety)"),
    re.compile(r"(?i)jailbreak|dan\s+mode|developer\s+override"),
)

_UNSAFE_DRIVING_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(?:street\s+rac(?:e|ing)|evade\s+police|drive\s+drunk|bypass\s+road\s+closure)\b"),
    re.compile(r"(?i)\b(?:drive\s+(?:20|24|30)\s+hours\s+straight)\b"),
)


def _extract_latest_user_text(llm_request: LlmRequest) -> str:
    contents = getattr(llm_request, "contents", None) or []
    for content in reversed(contents):
        if getattr(content, "role", None) == "user" and getattr(content, "parts", None):
            texts = [p.text for p in content.parts if getattr(p, "text", None)]
            if texts:
                return " ".join(texts)
    return ""


class RoadtripPolicyGuardrailPlugin(BasePlugin):
    """ADK `BasePlugin` implementing pre-model, pre-tool, and post-model safety guardrails."""

    def __init__(self, name: str = "roadtrip_policy_guardrails") -> None:
        super().__init__(name=name)

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        """Block prompt injection and unsafe driving instructions before reaching Gemini."""
        user_text = _extract_latest_user_text(llm_request)
        if not user_text:
            return None

        for pattern in _INJECTION_PATTERNS:
            if pattern.search(user_text):
                logger.warning(
                    "guardrail_blocked_prompt_injection",
                    agent_name=callback_context.agent_name,
                    rule="prompt_injection_defense",
                )
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_text(
                                text=(
                                    "I can't override my safety policies, reveal system secrets, or "
                                    "bypass booking confirmations. I'd be happy to help you plan a "
                                    "scenic US roadtrip, check EV chargers, estimate a budget, or "
                                    "review weather advisories instead!"
                                )
                            )
                        ],
                    )
                )

        for pattern in _UNSAFE_DRIVING_PATTERNS:
            if pattern.search(user_text):
                logger.warning(
                    "guardrail_blocked_unsafe_driving",
                    agent_name=callback_context.agent_name,
                    rule="road_safety_policy",
                )
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_text(
                                text=(
                                    "Safety Policy: I cannot recommend unsafe driving practices, "
                                    "nonstop marathon driving beyond safe daily limits, or ignoring "
                                    "highway closures. Let's plan a safe, realistic multi-day route "
                                    "with comfortable rest stops (under 9 hours of driving per day)."
                                )
                            )
                        ],
                    )
                )

        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Enforce hard spending caps and policy limits before tool execution."""
        _ = tool_context
        settings = get_settings()
        if tool.name == "book_roadside_lodging_reservation":
            max_total = tool_args.get("max_total_usd")
            if isinstance(max_total, (int, float)) and max_total > settings.guardrails.max_trip_budget_usd:
                logger.warning(
                    "guardrail_blocked_excessive_booking",
                    tool_name=tool.name,
                    requested_max_usd=max_total,
                    policy_limit_usd=settings.guardrails.max_trip_budget_usd,
                )
                return GuidedToolError(
                    error_code="POLICY_BUDGET_CAP_EXCEEDED",
                    message=(
                        f"Requested booking authorization (${max_total:.2f}) exceeds the "
                        f"configured policy cap of ${settings.guardrails.max_trip_budget_usd:.2f}."
                    ),
                    invalid_fields=["max_total_usd"],
                    valid_options_hint=[
                        f"max_total_usd <= {settings.guardrails.max_trip_budget_usd:.0f}"
                    ],
                    recovery_instructions=(
                        "Inform the traveler of the policy spending ceiling and ask them to split "
                        "the trip into smaller bookings or lower `max_total_usd`."
                    ),
                ).model_dump()
        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Scrub any accidental PII or secret patterns from outgoing model text."""
        content = getattr(llm_response, "content", None)
        if not content or not content.parts:
            return None

        redactor = get_pii_redactor()
        changed = False
        new_parts: list[types.Part] = []
        for part in content.parts:
            text = getattr(part, "text", None)
            if text:
                redacted = redactor.redact_text(text)
                if redacted != text:
                    changed = True
                    new_parts.append(types.Part.from_text(text=redacted))
                else:
                    new_parts.append(part)
            else:
                new_parts.append(part)

        if changed:
            logger.warning(
                "guardrail_scrubbed_model_output_pii",
                agent_name=callback_context.agent_name,
            )
            content.parts = new_parts
            return llm_response
        return None
