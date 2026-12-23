"""ADK Multi-Agent Roadtrip Planner topology and App configuration.

Architecture:
- `roadtrip_coordinator` (Coordinator — gemini-3-flash-preview)
  ├── `full_trip_planning_workflow` (SequentialAgent)
  │   ├── `trip_research_parallel` (ParallelAgent — gemini-3-flash-preview)
  │   │   ├── `route_scout_agent` (route segments + EV/fuel stations)
  │   │   ├── `weather_and_safety_agent` (seasonal weather & road hazards)
  │   │   └── `poi_and_food_agent` (overlooks, hikes, local dining)
  │   ├── `itinerary_architect_agent` (deep planning — gemini-3.1-pro-preview)
  │   ├── `budget_optimizer_agent` (itemized budget — gemini-3.1-pro-preview)
  │   ├── `quality_self_eval_agent` (structured self-eval — gemini-3.1-pro-preview)
  │   └── `trip_presenter_agent` (final synthesis — gemini-3-flash-preview)
  └── `booking_concierge_agent` (HITL-protected reservations — gemini-3-flash-preview)

Wrapped in an ADK `App` with:
- `EventsCompactionConfig` + `ContextCacheConfig` (history compaction & caching)
- `ResumabilityConfig(is_resumable=True)` (Human-in-the-Loop confirmation pause/resume)
- `RoadtripPolicyGuardrailPlugin` (prompt injection, safety, spending caps, PII scrubbing)
- `IntentOutcomeObservabilityPlugin` (Intent vs. Outcome logs, OpenTelemetry, async memory)
"""

from __future__ import annotations

from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent
from google.adk.apps.app import App, ResumabilityConfig
from google.genai import types

from roadtrip_planner.config import get_settings
from roadtrip_planner.memory.compaction import (
    build_context_cache_config,
    build_events_compaction_config,
)
from roadtrip_planner.model_router import select_model_for_role
from roadtrip_planner.observability.logging import configure_structured_logging
from roadtrip_planner.observability.tracing import configure_tracing
from roadtrip_planner.plugins.guardrails import RoadtripPolicyGuardrailPlugin
from roadtrip_planner.plugins.observability_plugin import IntentOutcomeObservabilityPlugin
from roadtrip_planner.prompts import (
    BOOKING_CONCIERGE_INSTRUCTION,
    BUDGET_OPTIMIZER_INSTRUCTION,
    COORDINATOR_INSTRUCTION,
    ITINERARY_ARCHITECT_INSTRUCTION,
    POI_FOOD_INSTRUCTION,
    QUALITY_SELF_EVAL_INSTRUCTION,
    ROUTE_SCOUT_INSTRUCTION,
    TRIP_PRESENTER_INSTRUCTION,
    WEATHER_SAFETY_INSTRUCTION,
)
from roadtrip_planner.schemas import ItinerarySelfEvalReport
from roadtrip_planner.tools.budget_and_booking_tools import (
    book_roadside_lodging_tool,
    estimate_trip_budget_breakdown,
)
from roadtrip_planner.tools.memory_tools import (
    recall_traveler_preferences,
    schedule_traveler_preference_save,
)
from roadtrip_planner.tools.route_tools import (
    calculate_scenic_route_segments,
    find_ev_and_fuel_stops,
)
from roadtrip_planner.tools.weather_and_poi_tools import (
    check_highway_weather_advisories,
    search_roadside_attractions,
)

# Initialize structured JSON logging and OpenTelemetry tracing at module load
configure_structured_logging()
configure_tracing()

_LOW_TEMP_CONFIG = types.GenerateContentConfig(temperature=0.2)
_BALANCED_TEMP_CONFIG = types.GenerateContentConfig(temperature=0.4)


def build_roadtrip_agents() -> LlmAgent:
    """Construct the multi-agent hierarchy using strategic Flash/Pro model routing."""
    # --- Parallel Research Fan-Out (Fast Model: gemini-2.5-flash) ---
    route_scout_agent = LlmAgent(
        name="route_scout_agent",
        model=select_model_for_role("parallel_research"),
        description="Resolves scenic roadtrip corridors, driving segments, and EV/fuel charging stops.",
        instruction=ROUTE_SCOUT_INSTRUCTION,
        tools=[calculate_scenic_route_segments, find_ev_and_fuel_stops],
        generate_content_config=_LOW_TEMP_CONFIG,
        output_key="route_research",
    )

    weather_and_safety_agent = LlmAgent(
        name="weather_and_safety_agent",
        model=select_model_for_role("parallel_research"),
        description="Evaluates seasonal highway weather conditions, hazards, and packing guidance.",
        instruction=WEATHER_SAFETY_INSTRUCTION,
        tools=[check_highway_weather_advisories, calculate_scenic_route_segments],
        generate_content_config=_LOW_TEMP_CONFIG,
        output_key="weather_research",
    )

    poi_and_food_agent = LlmAgent(
        name="poi_and_food_agent",
        model=select_model_for_role("parallel_research"),
        description="Curates scenic overlooks, hikes, family stops, and local dining along the corridor.",
        instruction=POI_FOOD_INSTRUCTION,
        tools=[search_roadside_attractions],
        generate_content_config=_LOW_TEMP_CONFIG,
        output_key="poi_research",
    )

    trip_research_parallel = ParallelAgent(
        name="trip_research_parallel",
        description="Runs route/energy scouting, weather safety checks, and POI discovery concurrently.",
        sub_agents=[
            route_scout_agent,
            weather_and_safety_agent,
            poi_and_food_agent,
        ],
    )

    # --- Sequential Planning, Budget & Self-Eval Pipeline (Reasoning Model: gemini-2.5-pro) ---
    itinerary_architect_agent = LlmAgent(
        name="itinerary_architect_agent",
        model=select_model_for_role("itinerary_architecture"),
        description="Synthesizes parallel research into a safe, well-paced day-by-day roadtrip plan.",
        instruction=ITINERARY_ARCHITECT_INSTRUCTION,
        generate_content_config=_BALANCED_TEMP_CONFIG,
        output_key="draft_itinerary",
    )

    budget_optimizer_agent = LlmAgent(
        name="budget_optimizer_agent",
        model=select_model_for_role("budget_optimization"),
        description="Calculates itemized roadtrip budgets and recommends cost-optimization tradeoffs.",
        instruction=BUDGET_OPTIMIZER_INSTRUCTION,
        tools=[estimate_trip_budget_breakdown],
        generate_content_config=_LOW_TEMP_CONFIG,
        output_key="budget_report",
    )

    quality_self_eval_agent = LlmAgent(
        name="quality_self_eval_agent",
        model=select_model_for_role("quality_self_eval"),
        description="Performs automated self-evaluation of safety, budget consistency, and groundedness.",
        instruction=QUALITY_SELF_EVAL_INSTRUCTION,
        output_schema=ItinerarySelfEvalReport,
        generate_content_config=_LOW_TEMP_CONFIG,
        output_key="self_eval_report",
    )

    trip_presenter_agent = LlmAgent(
        name="trip_presenter_agent",
        model=select_model_for_role("presenter"),
        description="Formats the verified itinerary, budget, and self-eval quality gate for the traveler.",
        instruction=TRIP_PRESENTER_INSTRUCTION,
        generate_content_config=_BALANCED_TEMP_CONFIG,
    )

    full_trip_planning_workflow = SequentialAgent(
        name="full_trip_planning_workflow",
        description=(
            "End-to-end roadtrip planning workflow: parallel research -> itinerary architecture -> "
            "budget optimization -> automated quality self-eval -> final presentation."
        ),
        sub_agents=[
            trip_research_parallel,
            itinerary_architect_agent,
            budget_optimizer_agent,
            quality_self_eval_agent,
            trip_presenter_agent,
        ],
    )

    # --- High-Stakes Human-in-the-Loop Booking Specialist ---
    booking_concierge_agent = LlmAgent(
        name="booking_concierge_agent",
        model=select_model_for_role("booking_concierge"),
        description=(
            "Handles synthetic roadside lodging reservations protected by Human-in-the-Loop "
            "confirmation hooks before any charge is committed."
        ),
        instruction=BOOKING_CONCIERGE_INSTRUCTION,
        tools=[book_roadside_lodging_tool],
        generate_content_config=_LOW_TEMP_CONFIG,
    )

    # --- Root Coordinator Agent (Fast Model: gemini-2.5-flash) ---
    return LlmAgent(
        name="roadtrip_coordinator",
        model=select_model_for_role("coordinator"),
        description=(
            "Atlas Chief Roadtrip Concierge coordinating trip planning workflows, quick lookups, "
            "long-term traveler preference memory, and Human-in-the-Loop lodging bookings."
        ),
        instruction=COORDINATOR_INSTRUCTION,
        tools=[
            recall_traveler_preferences,
            schedule_traveler_preference_save,
            calculate_scenic_route_segments,
            find_ev_and_fuel_stops,
            check_highway_weather_advisories,
            search_roadside_attractions,
            estimate_trip_budget_breakdown,
        ],
        sub_agents=[
            full_trip_planning_workflow,
            booking_concierge_agent,
        ],
        generate_content_config=_BALANCED_TEMP_CONFIG,
    )


def build_app() -> App:
    """Build the full ADK `App` with compaction, caching, resumability, guardrails, and telemetry."""
    settings = get_settings()
    coordinator = build_roadtrip_agents()
    return App(
        name=settings.app_name,
        root_agent=coordinator,
        plugins=[
            RoadtripPolicyGuardrailPlugin(),
            IntentOutcomeObservabilityPlugin(),
        ],
        events_compaction_config=build_events_compaction_config(),
        context_cache_config=build_context_cache_config(),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )


# Standard ADK exports discovered by `adk web`, `adk run`, `adk eval`, and `get_fast_api_app`
app = build_app()
root_agent = app.root_agent
