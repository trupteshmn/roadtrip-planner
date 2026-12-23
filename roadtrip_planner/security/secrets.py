"""Secure runtime secret retrieval backed by Google Cloud Secret Manager.

Never hardcodes API keys or tokens in source code and never logs secret payloads.
When `ENABLE_SECRET_MANAGER=true`, secrets are fetched via ADC/IAM from Secret
Manager and cached in memory; for local unit tests, explicit environment variable
fallbacks or synthetic stubs are used safely.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from roadtrip_planner.config import get_settings
from roadtrip_planner.observability.logging import get_logger

logger = get_logger("security.secrets")


class SecretRetrievalError(RuntimeError):
    """Raised when a required runtime secret cannot be retrieved."""


class SecretProvider:
    """Fetches secrets from Google Cloud Secret Manager with safe local fallback."""

    def __init__(
        self,
        *,
        project_id: str | None = None,
        enable_secret_manager: bool | None = None,
        client: Any = None,
    ) -> None:
        settings = get_settings()
        self.project_id = project_id if project_id is not None else settings.google_cloud_project
        self.enable_secret_manager = (
            settings.enable_secret_manager
            if enable_secret_manager is None
            else enable_secret_manager
        )
        self._client = client
        self._cache: dict[str, str] = {}

    def _get_client(self) -> Any:
        if self._client is None:
            from google.cloud import secretmanager

            self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def get_secret(
        self,
        secret_id: str,
        *,
        version: str = "latest",
        env_fallback: str | None = None,
        default: str | None = None,
        required: bool = False,
    ) -> str:
        """Retrieve a secret by Secret Manager ID without exposing its value in logs."""
        cache_key = f"{secret_id}:{version}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        # 1. Check Secret Manager when enabled on GCP
        if self.enable_secret_manager and self.project_id:
            resource_name = f"projects/{self.project_id}/secrets/{secret_id}/versions/{version}"
            try:
                client = self._get_client()
                response = client.access_secret_version(request={"name": resource_name})
                secret_value = response.payload.data.decode("utf-8").strip()
                self._cache[cache_key] = secret_value
                logger.info(
                    "secret_loaded",
                    source="gcp_secret_manager",
                    secret_id=secret_id,
                    version=version,
                )
                return secret_value
            except Exception as exc:
                logger.warning(
                    "secret_manager_access_failed",
                    secret_id=secret_id,
                    error_type=type(exc).__name__,
                )

        # 2. Check environment variable injected by Cloud Run Secret Manager volume/env
        if env_fallback:
            env_value = os.getenv(env_fallback)
            if env_value:
                self._cache[cache_key] = env_value
                logger.info(
                    "secret_loaded",
                    source="environment_injection",
                    secret_id=secret_id,
                )
                return env_value

        # 3. Safe synthetic default for non-production local runs
        if default is not None:
            logger.info(
                "secret_loaded",
                source="synthetic_default",
                secret_id=secret_id,
            )
            return default

        if required:
            raise SecretRetrievalError(
                f"Required secret '{secret_id}' could not be retrieved from Secret Manager "
                f"or environment variable '{env_fallback}'."
            )
        return ""

    def clear_cache(self) -> None:
        """Clear in-memory secret cache."""
        self._cache.clear()


@lru_cache(maxsize=1)
def get_secret_provider() -> SecretProvider:
    """Return a shared `SecretProvider` instance."""
    return SecretProvider()
