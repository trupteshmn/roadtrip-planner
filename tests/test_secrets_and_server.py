"""Tests for Secure Secret Management, Zero Hardcoded Secrets, and Cloud Run Server Endpoints."""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from roadtrip_planner.security.secrets import SecretProvider

_SECRET_LEAK_REGEX = re.compile(r"(AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z]{20,}|ghp_[0-9A-Za-z]{20,})")


def test_secret_provider_uses_gcp_secret_manager_when_enabled() -> None:
    mock_client = MagicMock()
    mock_resp = MagicMock()
    mock_resp.payload.data = b"injected-secret-value-from-gsm"
    mock_client.access_secret_version.return_value = mock_resp

    provider = SecretProvider(
        project_id="synthetic-project",
        enable_secret_manager=True,
        client=mock_client,
    )
    val = provider.get_secret("roadtrip-weather-api-key")
    assert val == "injected-secret-value-from-gsm"
    mock_client.access_secret_version.assert_called_once()

    # Subsequent lookup hits cache without redundant RPC
    assert provider.get_secret("roadtrip-weather-api-key") == "injected-secret-value-from-gsm"
    assert mock_client.access_secret_version.call_count == 1


def test_secret_provider_falls_back_to_env_injection(monkeypatch) -> None:
    monkeypatch.setenv("TEST_INJECTED_KEY", "env-secret-token")
    provider = SecretProvider(project_id="", enable_secret_manager=False)
    assert provider.get_secret("missing", env_fallback="TEST_INJECTED_KEY") == "env-secret-token"


def test_repo_contains_no_hardcoded_api_keys_or_internal_links() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    scan_dirs = ["roadtrip_planner", "terraform", "evals", "scripts"]
    for rel_dir in scan_dirs:
        for path in (repo_root / rel_dir).rglob("*"):
            if path.is_file() and path.suffix in {".py", ".tf", ".json", ".yml", ".yaml", ".md"}:
                content = path.read_text(encoding="utf-8")
                assert not _SECRET_LEAK_REGEX.search(content), f"Hardcoded secret found in {path}"
                assert "corp.google.com" not in content, f"Internal corp URL found in {path}"
                assert "googleplex.com" not in content, f"Internal domain leaked in {path}"


def test_fastapi_server_health_and_agentops_status(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SESSION_BACKEND", "sqlite")
    monkeypatch.setenv("SESSION_DB_URL", f"sqlite+aiosqlite:///{tmp_path / 'test_sessions.db'}")
    from roadtrip_planner.config import reset_settings_cache

    reset_settings_cache()
    from server import create_server

    test_app = create_server()
    with TestClient(test_app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        status = client.get("/agentops/status")
        assert status.status_code == 200
        body = status.json()
        assert body["fast_model"] == "gemini-3-flash-preview"
        assert body["reasoning_model"] == "gemini-3.1-pro-preview"
        assert body["hitl_booking_threshold_usd"] == 150.0
