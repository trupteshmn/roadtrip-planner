"""Centralized runtime configuration for the Roadtrip Planner multi-agent system.

All environment-specific identifiers (GCP project ID, region, database URLs,
and secret names) are injected via environment variables or Google Cloud
Secret Manager — never hardcoded in source control.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field


class ModelRoutingConfig(BaseModel):
    """Strategic model routing configuration separating fast vs. deep-reasoning tasks."""

    fast_model: str = Field(
        default="gemini-3-flash-preview",
        description="Low-latency model used for routing, scouting, weather, POI search, and booking intake.",
    )
    reasoning_model: str = Field(
        default="gemini-3.1-pro-preview",
        description="High-reasoning model used for multi-day itinerary synthesis, budget optimization, and quality self-evaluation.",
    )


class CompactionSettings(BaseModel):
    """Configuration for ADK event history compaction to prevent context bloat."""

    compaction_interval: int = Field(
        default=6,
        ge=2,
        description="Compact older conversation turns every N user invocations.",
    )
    overlap_size: int = Field(
        default=2,
        ge=0,
        description="Number of recent invocations retained verbatim for conversational continuity.",
    )
    token_threshold: int = Field(
        default=4000,
        ge=500,
        description="Approximate token threshold at which sliding-window compaction triggers.",
    )


class GuardrailSettings(BaseModel):
    """Policy limits enforced by ADK guardrail plugins and Human-in-the-Loop hooks."""

    max_trip_budget_usd: float = Field(
        default=15000.0,
        gt=0,
        description="Maximum allowed roadtrip budget before policy guardrail blocks and asks for review.",
    )
    hitl_booking_threshold_usd: float = Field(
        default=150.0,
        ge=0,
        description="Dollar threshold above which lodging or activity bookings require explicit human confirmation.",
    )
    max_daily_driving_hours: float = Field(
        default=9.0,
        gt=0,
        le=14.0,
        description="Safety cap on recommended driving hours per day.",
    )


class AppSettings(BaseModel):
    """Top-level application configuration loaded from environment variables."""

    app_name: str = Field(default="roadtrip_planner")
    google_cloud_project: str = Field(default="")
    google_cloud_location: str = Field(default="global")
    use_vertexai: bool = Field(default=True)

    # Strategic model routing
    models: ModelRoutingConfig = Field(default_factory=ModelRoutingConfig)

    # Session & Memory backends
    session_backend: Literal["sqlite", "database", "vertex_agent_engine", "in_memory"] = Field(
        default="sqlite"
    )
    session_db_url: str = Field(default="sqlite+aiosqlite:///./roadtrip_sessions.db")
    memory_backend: Literal["local_vector", "firestore", "vertex_memory_bank"] = Field(
        default="local_vector"
    )
    memory_db_path: str = Field(default="./roadtrip_memory.db")
    firestore_database: str = Field(default="roadtrip-memory")
    firestore_collection: str = Field(default="roadtrip_traveler_memories")
    vertex_agent_engine_id: str = Field(default="")

    # Compaction & Guardrails
    compaction: CompactionSettings = Field(default_factory=CompactionSettings)
    guardrails: GuardrailSettings = Field(default_factory=GuardrailSettings)

    # Observability, Privacy & Secrets
    log_level: str = Field(default="INFO")
    otel_service_name: str = Field(default="roadtrip-planner-agent")
    enable_cloud_trace: bool = Field(default=False)
    enable_cloud_dlp: bool = Field(default=False)
    enable_secret_manager: bool = Field(default=False)
    secret_name_weather_api_key: str = Field(default="roadtrip-weather-api-key")
    secret_name_booking_webhook_token: str = Field(default="roadtrip-booking-webhook-token")


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Load and cache application settings from environment variables."""
    return AppSettings(
        app_name=os.getenv("ADK_APP_NAME", "roadtrip_planner"),
        google_cloud_project=os.getenv("GOOGLE_CLOUD_PROJECT", ""),
        google_cloud_location=os.getenv("GOOGLE_CLOUD_LOCATION", "global"),
        use_vertexai=_parse_bool(os.getenv("GOOGLE_GENAI_USE_VERTEXAI"), default=True),
        models=ModelRoutingConfig(
            fast_model=os.getenv("ROADTRIP_FAST_MODEL", "gemini-3-flash-preview"),
            reasoning_model=os.getenv("ROADTRIP_REASONING_MODEL", "gemini-3.1-pro-preview"),
        ),
        session_backend=os.getenv("SESSION_BACKEND", "sqlite"),  # type: ignore[arg-type]
        session_db_url=os.getenv("SESSION_DB_URL", "sqlite+aiosqlite:///./roadtrip_sessions.db"),
        memory_backend=os.getenv("MEMORY_BACKEND", "local_vector"),  # type: ignore[arg-type]
        memory_db_path=os.getenv("MEMORY_DB_PATH", "./roadtrip_memory.db"),
        firestore_database=os.getenv("FIRESTORE_DATABASE", "roadtrip-memory"),
        firestore_collection=os.getenv("FIRESTORE_COLLECTION", "roadtrip_traveler_memories"),
        vertex_agent_engine_id=os.getenv("VERTEX_AGENT_ENGINE_ID", ""),
        compaction=CompactionSettings(
            compaction_interval=int(os.getenv("COMPACTION_INTERVAL", "6")),
            overlap_size=int(os.getenv("COMPACTION_OVERLAP_SIZE", "2")),
            token_threshold=int(os.getenv("COMPACTION_TOKEN_THRESHOLD", "4000")),
        ),
        guardrails=GuardrailSettings(
            max_trip_budget_usd=float(os.getenv("MAX_TRIP_BUDGET_USD", "15000")),
            hitl_booking_threshold_usd=float(os.getenv("HITL_BOOKING_THRESHOLD_USD", "150")),
            max_daily_driving_hours=float(os.getenv("MAX_DAILY_DRIVING_HOURS", "9.0")),
        ),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        otel_service_name=os.getenv("OTEL_SERVICE_NAME", "roadtrip-planner-agent"),
        enable_cloud_trace=_parse_bool(os.getenv("ENABLE_CLOUD_TRACE"), default=False),
        enable_cloud_dlp=_parse_bool(os.getenv("ENABLE_CLOUD_DLP"), default=False),
        enable_secret_manager=_parse_bool(os.getenv("ENABLE_SECRET_MANAGER"), default=False),
        secret_name_weather_api_key=os.getenv(
            "SECRET_NAME_WEATHER_API_KEY", "roadtrip-weather-api-key"
        ),
        secret_name_booking_webhook_token=os.getenv(
            "SECRET_NAME_BOOKING_WEBHOOK_TOKEN", "roadtrip-booking-webhook-token"
        ),
    )


def reset_settings_cache() -> None:
    """Clear the cached settings object (useful in unit tests)."""
    get_settings.cache_clear()
