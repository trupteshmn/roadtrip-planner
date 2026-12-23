"""Persistent ADK SessionService factory supporting SQLite, Cloud SQL, and Vertex AI."""

from __future__ import annotations

from google.adk.sessions import (
    BaseSessionService,
    DatabaseSessionService,
    InMemorySessionService,
    VertexAiSessionService,
)

from roadtrip_planner.config import get_settings
from roadtrip_planner.observability.logging import get_logger

logger = get_logger("memory.session_factory")


def build_session_service() -> BaseSessionService:
    """Instantiate the configured ADK `BaseSessionService`.

    - `sqlite` / `database`: `DatabaseSessionService(db_url=...)` persisting full
      conversational history and session state across restarts and Cloud Run replicas.
    - `vertex_agent_engine`: Managed `VertexAiSessionService` backed by Vertex AI.
    - `in_memory`: Fast volatile session store reserved for isolated unit tests.
    """
    settings = get_settings()
    if settings.session_backend == "vertex_agent_engine" and settings.google_cloud_project:
        logger.info("session_service_initialized", backend="vertex_agent_engine")
        return VertexAiSessionService(
            project=settings.google_cloud_project,
            location=settings.google_cloud_location,
        )

    if settings.session_backend in {"sqlite", "database"}:
        logger.info("session_service_initialized", backend=settings.session_backend)
        return DatabaseSessionService(db_url=settings.session_db_url)

    logger.info("session_service_initialized", backend="in_memory")
    return InMemorySessionService()
