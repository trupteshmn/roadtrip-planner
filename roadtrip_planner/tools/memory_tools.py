"""ADK tools for recalling and asynchronously persisting long-term traveler preferences."""

from __future__ import annotations

from typing import Any

from google.adk.tools import ToolContext

from roadtrip_planner.config import get_settings
from roadtrip_planner.memory.async_consolidator import get_memory_consolidator
from roadtrip_planner.memory.store import build_memory_service
from roadtrip_planner.observability.tracing import traced_span
from roadtrip_planner.schemas import GuidedToolError

_VALID_MEMORY_CATEGORIES = frozenset(
    {"vehicle", "dietary", "pacing", "budget", "interests", "past_trip"}
)


async def recall_traveler_preferences(
    query: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Retrieve previously saved traveler preferences from the persistent vector memory store.

    Queries the active memory backend (local SQLite vector store, Google Cloud
    Firestore, or Vertex AI Memory Bank) using cosine similarity over redacted
    preference memories for the current traveler.

    Args:
        query: Natural-language search query describing what to recall
            (e.g., "vehicle type and budget preferences" or "dietary needs").
        tool_context: ADK runtime `ToolContext` providing app_name and user_id.

    Returns:
        Dictionary containing `status="ok"`, `matches_found`, and a list of
        redacted preference snippets with similarity scores, or a
        `GuidedToolError` if the query is empty.
    """
    cleaned_query = query.strip()
    if len(cleaned_query) < 2:
        return GuidedToolError(
            error_code="EMPTY_MEMORY_QUERY",
            message="Memory recall query must be at least 2 characters long.",
            invalid_fields=["query"],
            valid_options_hint=["vehicle type", "dietary preferences", "budget tier", "past trips"],
            recovery_instructions=(
                "Provide a concise search phrase describing the preference category to recall "
                "and call `recall_traveler_preferences` again."
            ),
        ).model_dump()

    settings = get_settings()
    app_name = settings.app_name
    user_id = "default_traveler"
    if tool_context is not None and getattr(tool_context, "_invocation_context", None) is not None:
        inv_ctx = tool_context._invocation_context
        app_name = getattr(inv_ctx.session, "app_name", app_name)
        user_id = getattr(inv_ctx.session, "user_id", user_id)

    with traced_span("tool.recall_traveler_preferences", {"memory.user_id": user_id}):
        memory_service = build_memory_service()
        response = await memory_service.search_memory(
            app_name=app_name,
            user_id=user_id,
            query=cleaned_query,
        )
        matches: list[dict[str, Any]] = []
        for entry in response.memories:
            parts = entry.content.parts if entry.content and entry.content.parts else []
            text = " ".join(p.text for p in parts if getattr(p, "text", None)).strip()
            matches.append(
                {
                    "memory_id": entry.id,
                    "summary": text,
                    "metadata": entry.custom_metadata or {},
                }
            )
        return {
            "status": "ok",
            "user_id": user_id,
            "matches_found": len(matches),
            "preferences": matches,
        }


async def schedule_traveler_preference_save(
    category: str,
    preference_summary: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Queue a traveler preference for non-blocking asynchronous PII-redacted persistence.

    Schedules a background `asyncio.Task` via `AsyncMemoryConsolidator` so the
    conversation response returns immediately without waiting for database or
    DLP/embedding latency.

    Args:
        category: Preference bucket — one of "vehicle", "dietary", "pacing",
            "budget", "interests", or "past_trip".
        preference_summary: Short natural-language description of the traveler's
            preference (automatically PII-scrubbed before persistence).
        tool_context: ADK runtime `ToolContext` providing app_name and user_id.

    Returns:
        Dictionary confirming the background task was scheduled, or
        `GuidedToolError` if the category or summary is invalid.
    """
    norm_cat = category.lower().strip()
    if norm_cat not in _VALID_MEMORY_CATEGORIES:
        return GuidedToolError(
            error_code="INVALID_MEMORY_CATEGORY",
            message=f"Unsupported memory category '{category}'.",
            invalid_fields=["category"],
            valid_options_hint=sorted(_VALID_MEMORY_CATEGORIES),
            recovery_instructions=(
                "Select one of the supported categories in `valid_options_hint` and retry "
                "`schedule_traveler_preference_save`."
            ),
        ).model_dump()

    cleaned_summary = preference_summary.strip()
    if len(cleaned_summary) < 4:
        return GuidedToolError(
            error_code="INVALID_PREFERENCE_SUMMARY",
            message="Preference summary must contain at least 4 characters.",
            invalid_fields=["preference_summary"],
            valid_options_hint=["Prefers EV roadtrips with 250kW fast chargers"],
            recovery_instructions="Summarize the traveler's preference concisely and retry.",
        ).model_dump()

    settings = get_settings()
    app_name = settings.app_name
    user_id = "default_traveler"
    if tool_context is not None and getattr(tool_context, "_invocation_context", None) is not None:
        inv_ctx = tool_context._invocation_context
        app_name = getattr(inv_ctx.session, "app_name", app_name)
        user_id = getattr(inv_ctx.session, "user_id", user_id)

    consolidator = get_memory_consolidator()
    mode = consolidator.schedule_preference_save(
        app_name=app_name,
        user_id=user_id,
        category=norm_cat,
        summary=cleaned_summary,
    )
    return {
        "status": "ok",
        "dispatch_mode": mode,
        "category": norm_cat,
        "message": "Traveler preference queued for background PII-redacted consolidation.",
    }
