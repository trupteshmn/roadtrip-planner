"""Production FastAPI & ADK Web UI entrypoint for Google Cloud Run deployment.

Wraps ADK's `get_fast_api_app` with:
- Interactive ADK Web UI (`web=True`) for live demo walkthroughs & HITL approval dialogs
- Persistent session storage (`DatabaseSessionService` URI via `SESSION_DB_URL`)
- Native Cloud Trace / OpenTelemetry export (`trace_to_cloud`, `otel_to_cloud`)
- Structured JSON logging with automatic PII redaction
- `/healthz` readiness probe and `/agentops/status` non-sensitive config summary
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI
from google.adk.cli.fast_api import get_fast_api_app

from roadtrip_planner.config import get_settings
from roadtrip_planner.observability.logging import configure_structured_logging, get_logger
from roadtrip_planner.observability.tracing import configure_tracing

load_dotenv()
configure_structured_logging()
configure_tracing()

logger = get_logger("server")


def create_server() -> FastAPI:
    """Create the configured FastAPI application serving ADK Web UI and API routes."""
    settings = get_settings()
    agents_dir = str(Path(__file__).resolve().parent)

    session_uri: str | None = None
    if settings.session_backend in {"sqlite", "database"} and settings.session_db_url:
        session_uri = settings.session_db_url

    fast_api_app = get_fast_api_app(
        agents_dir=agents_dir,
        session_service_uri=session_uri,
        web=True,
        trace_to_cloud=settings.enable_cloud_trace,
        otel_to_cloud=settings.enable_cloud_trace,
        allow_origins=["*"],
    )

    @fast_api_app.get("/health", tags=["ops"])
    @fast_api_app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": settings.otel_service_name}

    @fast_api_app.get("/agentops/status", tags=["ops"])
    async def agentops_status() -> dict[str, Any]:
        """Expose non-sensitive AgentOps configuration for verification & demo inspection."""
        return {
            "app_name": settings.app_name,
            "fast_model": settings.models.fast_model,
            "reasoning_model": settings.models.reasoning_model,
            "session_backend": settings.session_backend,
            "memory_backend": settings.memory_backend,
            "compaction_interval": settings.compaction.compaction_interval,
            "compaction_token_threshold": settings.compaction.token_threshold,
            "hitl_booking_threshold_usd": settings.guardrails.hitl_booking_threshold_usd,
            "cloud_trace_enabled": settings.enable_cloud_trace,
            "cloud_dlp_enabled": settings.enable_cloud_dlp,
            "secret_manager_enabled": settings.enable_secret_manager,
        }

    logger.info(
        "server_initialized",
        app_name=settings.app_name,
        session_backend=settings.session_backend,
        memory_backend=settings.memory_backend,
        cloud_trace_enabled=settings.enable_cloud_trace,
        cloud_dlp_enabled=settings.enable_cloud_dlp,
    )
    return fast_api_app


app = create_server()


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)
