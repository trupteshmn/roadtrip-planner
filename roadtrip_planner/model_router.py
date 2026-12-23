"""Strategic model routing helper separating fast vs. deep-reasoning ADK agents."""

from __future__ import annotations

from typing import Literal

from roadtrip_planner.config import get_settings

AgentRole = Literal[
    "coordinator",
    "parallel_research",
    "itinerary_architecture",
    "budget_optimization",
    "quality_self_eval",
    "booking_concierge",
    "presenter",
]

_REASONING_ROLES: frozenset[AgentRole] = frozenset(
    {
        "itinerary_architecture",
        "budget_optimization",
        "quality_self_eval",
    }
)


def select_model_for_role(role: AgentRole) -> str:
    """Route each agent role to the cost/latency-optimal Gemini model.

    - Fast tasks (intent routing, parallel scouting, weather, POI lookup,
      booking intake, final formatting) route to `gemini-3-flash-preview`.
    - Complex synthesis, multi-constraint optimization, and self-evaluation
      audits route to `gemini-3.1-pro-preview`.
    """
    settings = get_settings()
    if role in _REASONING_ROLES:
        return settings.models.reasoning_model
    return settings.models.fast_model
