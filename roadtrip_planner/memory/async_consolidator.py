"""Non-blocking asynchronous memory consolidation worker.

Expensive preference extraction, PII redaction, vector embedding, and persistent
storage run in background `asyncio.Task` workers so conversational responses
never block on memory I/O.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from google.adk.memory.base_memory_service import BaseMemoryService
from google.adk.memory.memory_entry import MemoryEntry
from google.genai import types

from roadtrip_planner.memory.store import PersistentTravelerMemoryService, build_memory_service
from roadtrip_planner.observability.logging import get_logger
from roadtrip_planner.observability.pii import get_pii_redactor
from roadtrip_planner.observability.tracing import traced_span

logger = get_logger("memory.async_consolidator")

_PREFERENCE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("vehicle", re.compile(r"(?i)\b(ev|electric vehicle|tesla|rivian|hybrid|gas car|suv)\b")),
    ("dietary", re.compile(r"(?i)\b(vegetarian|vegan|gluten[- ]free|halal|kosher|seafood|coffee)\b")),
    ("budget", re.compile(r"(?i)\b(budget|boutique|midrange|luxury|\$\d{3,5})\b")),
    ("pacing", re.compile(r"(?i)\b(relaxed pace|slow pace|no long drives|max \d+ hours|family[- ]friendly)\b")),
    ("interests", re.compile(r"(?i)\b(hiking|national parks?|coastal|mountains?|photography|historic)\b")),
]


class AsyncMemoryConsolidator:
    """Schedules background memory extraction and persistence without blocking UI turns."""

    def __init__(self, memory_service: BaseMemoryService | None = None) -> None:
        self._memory_service = memory_service
        self._background_tasks: set[asyncio.Task[Any]] = set()

    @property
    def memory_service(self) -> BaseMemoryService:
        if self._memory_service is None:
            self._memory_service = build_memory_service()
        return self._memory_service

    @property
    def pending_tasks(self) -> int:
        return len(self._background_tasks)

    def _track_task(self, task: asyncio.Task[Any]) -> None:
        self._background_tasks.add(task)

        def _done_callback(completed: asyncio.Task[Any]) -> None:
            self._background_tasks.discard(completed)
            if completed.cancelled():
                return
            exc = completed.exception()
            if exc is not None:
                logger.error(
                    "async_memory_task_failed",
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                )

        task.add_done_callback(_done_callback)

    def schedule_preference_save(
        self,
        *,
        app_name: str,
        user_id: str,
        category: str,
        summary: str,
    ) -> str:
        """Queue a single preference write asynchronously and return immediately."""
        redacted_summary = get_pii_redactor().redact_text(summary)

        async def _worker() -> None:
            with traced_span(
                "memory.async_save_preference",
                {"memory.category": category, "memory.user_id": user_id},
            ):
                if isinstance(self.memory_service, PersistentTravelerMemoryService):
                    await self.memory_service.store_preference(
                        app_name=app_name,
                        user_id=user_id,
                        category=category,
                        summary=redacted_summary,
                    )
                else:
                    await self.memory_service.add_memory(
                        app_name=app_name,
                        user_id=user_id,
                        memories=[
                            MemoryEntry(
                                author="traveler",
                                custom_metadata={"category": category},
                                content=types.Content(
                                    role="user",
                                    parts=[types.Part.from_text(text=f"[{category}] {redacted_summary}")],
                                ),
                            )
                        ],
                    )
                logger.info(
                    "async_memory_consolidated",
                    user_id=user_id,
                    category=category,
                )

        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(_worker())
            self._track_task(task)
            return "scheduled_async"
        except RuntimeError:
            # Synchronous test fallback when no event loop is running
            asyncio.run(_worker())
            return "completed_sync_fallback"

    def schedule_turn_consolidation(
        self,
        *,
        app_name: str,
        user_id: str,
        user_text: str,
        session_id: str | None = None,
    ) -> int:
        """Detect durable traveler preferences in a user turn and persist them in the background."""
        scrubbed_text = get_pii_redactor().redact_text(user_text).strip()
        if len(scrubbed_text) < 10:
            return 0

        matched_categories = [
            cat for cat, pattern in _PREFERENCE_PATTERNS if pattern.search(scrubbed_text)
        ]
        if not matched_categories:
            return 0

        for category in matched_categories:
            self.schedule_preference_save(
                app_name=app_name,
                user_id=user_id,
                category=category,
                summary=scrubbed_text[:300],
            )
        logger.info(
            "async_turn_consolidation_queued",
            user_id=user_id,
            session_id=session_id,
            categories=matched_categories,
        )
        return len(matched_categories)

    async def flush(self, timeout_seconds: float = 5.0) -> None:
        """Wait for all in-flight background memory consolidation tasks to complete."""
        if not self._background_tasks:
            return
        tasks = list(self._background_tasks)
        await asyncio.wait(tasks, timeout=timeout_seconds)


_default_consolidator: AsyncMemoryConsolidator | None = None


def get_memory_consolidator() -> AsyncMemoryConsolidator:
    """Return the shared singleton `AsyncMemoryConsolidator`."""
    global _default_consolidator
    if _default_consolidator is None:
        _default_consolidator = AsyncMemoryConsolidator()
    return _default_consolidator
