"""Tests for Context Compaction, Persistent Vector Memory, and Async Memory Consolidation."""

from __future__ import annotations

from pathlib import Path

import pytest

from roadtrip_planner.agent import app
from roadtrip_planner.memory.async_consolidator import AsyncMemoryConsolidator
from roadtrip_planner.memory.compaction import compact_history_sliding_window
from roadtrip_planner.memory.store import (
    PersistentTravelerMemoryService,
    compute_text_embedding,
    cosine_similarity,
)


def test_adk_app_has_compaction_and_context_cache_configured() -> None:
    assert app.events_compaction_config is not None
    assert app.events_compaction_config.compaction_interval >= 2
    assert app.events_compaction_config.token_threshold >= 500
    assert app.context_cache_config is not None
    assert app.context_cache_config.min_tokens >= 2048


def test_sliding_window_compaction_reduces_bloated_history() -> None:
    messages = [
        {"role": "user" if i % 2 == 0 else "model", "content": f"Turn {i}: " + ("scenic road " * 40)}
        for i in range(14)
    ]
    compacted = compact_history_sliding_window(messages, max_tokens=500, keep_recent=4)
    assert len(compacted) == 5  # 1 summary + 4 recent turns
    assert compacted[0]["role"] == "system"
    assert "Compacted 10 earlier turns" in compacted[0]["content"]
    assert compacted[-1] == messages[-1]


def test_vector_embedding_similarity_ranks_related_text_higher() -> None:
    q = compute_text_embedding("electric vehicle charging stations")
    related = compute_text_embedding("Prefers EV roadtrips with 250kW fast charging hubs")
    unrelated = compute_text_embedding("Gluten free Italian pasta dinner in Rome")
    assert cosine_similarity(q, related) > cosine_similarity(q, unrelated)


@pytest.mark.asyncio
async def test_persistent_vector_memory_survives_restart_and_redacts_pii(tmp_path: Path) -> None:
    db_file = str(tmp_path / "traveler_mem.db")

    # Writer instance
    writer = PersistentTravelerMemoryService(backend="local_vector", db_path=db_file)
    await writer.store_preference(
        app_name="roadtrip_planner",
        user_id="traveler_42",
        category="vehicle",
        summary="I drive an EV and my email is driver@example.com, phone 415-555-0199",
    )

    # Fresh reader instance simulating process restart
    reader = PersistentTravelerMemoryService(backend="local_vector", db_path=db_file)
    result = await reader.search_memory(
        app_name="roadtrip_planner",
        user_id="traveler_42",
        query="EV electric vehicle",
    )
    assert len(result.memories) == 1
    stored_text = result.memories[0].content.parts[0].text
    assert "driver@example.com" not in stored_text
    assert "415-555-0199" not in stored_text
    assert "[REDACTED_EMAIL]" in stored_text
    assert "[REDACTED_PHONE]" in stored_text


@pytest.mark.asyncio
async def test_async_memory_consolidator_runs_in_background_task(tmp_path: Path) -> None:
    db_file = str(tmp_path / "async_mem.db")
    store = PersistentTravelerMemoryService(backend="local_vector", db_path=db_file)
    consolidator = AsyncMemoryConsolidator(memory_service=store)

    queued = consolidator.schedule_turn_consolidation(
        app_name="roadtrip_planner",
        user_id="traveler_async",
        user_text="We drive an electric vehicle and love vegetarian food and national parks!",
        session_id="sess-01",
    )
    assert queued >= 2
    assert consolidator.pending_tasks >= 1

    await consolidator.flush(timeout_seconds=5.0)
    assert consolidator.pending_tasks == 0

    found = await store.search_memory(
        app_name="roadtrip_planner",
        user_id="traveler_async",
        query="vegetarian national parks EV",
    )
    assert len(found.memories) >= 1
