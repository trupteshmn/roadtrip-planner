"""Active PII redaction pipeline for structured logs and persistent memory.

Supports Google Cloud Data Loss Prevention (Sensitive Data Protection / DLP API)
when `ENABLE_CLOUD_DLP=true` on GCP, paired with a deterministic local scrubber
(regex + Luhn credit-card check) so sensitive fields are ALWAYS scrubbed even
in offline/local environments or if Cloud DLP is temporarily unreachable.
"""

from __future__ import annotations

import re
from typing import Any

from roadtrip_planner.config import get_settings

# Deterministic local PII patterns
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]?\d{3}[-.\s]?\d{4}(?!\d)"
)
_CARD_CANDIDATE_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_LICENSE_PLATE_RE = re.compile(
    r"(?i)\b(?:license\s*plate|plate\s*(?:no|number|#)?)\s*[:=#-]?\s*([A-Z0-9]{5,8})\b"
)
_API_KEY_RE = re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{20,}|sk-[0-9A-Za-z]{16,}|ghp_[0-9A-Za-z]{20,})\b")

_SENSITIVE_KEY_NAMES = frozenset(
    {
        "email",
        "phone",
        "phone_number",
        "ssn",
        "credit_card",
        "card_number",
        "cvv",
        "password",
        "api_key",
        "token",
        "secret",
        "authorization",
        "drivers_license",
        "license_plate",
        "passport",
    }
)


def _passes_luhn(digits: str) -> bool:
    """Validate candidate payment card numbers with the Luhn checksum."""
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _redact_credit_cards(text: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if _passes_luhn(digits):
            return "[REDACTED_CREDIT_CARD]"
        return raw

    return _CARD_CANDIDATE_RE.sub(_replace, text)


class PiiRedactor:
    """Scrubs sensitive PII/credentials from strings and nested JSON payloads."""

    def __init__(
        self,
        *,
        enable_cloud_dlp: bool | None = None,
        project_id: str | None = None,
    ) -> None:
        settings = get_settings()
        self.enable_cloud_dlp = (
            settings.enable_cloud_dlp if enable_cloud_dlp is None else enable_cloud_dlp
        )
        self.project_id = project_id if project_id is not None else settings.google_cloud_project
        self._dlp_client: Any = None

    def _get_dlp_client(self) -> Any:
        if self._dlp_client is None:
            from google.cloud import dlp_v2  # lazy import

            self._dlp_client = dlp_v2.DlpServiceClient()
        return self._dlp_client

    def _scrub_with_cloud_dlp(self, text: str) -> str:
        """Invoke Google Cloud DLP deidentify_content for enterprise-grade PII scrubbing."""
        if not self.enable_cloud_dlp or not self.project_id or not text.strip():
            return text
        try:
            client = self._get_dlp_client()
            parent = f"projects/{self.project_id}/locations/global"
            inspect_config = {
                "info_types": [
                    {"name": "EMAIL_ADDRESS"},
                    {"name": "PHONE_NUMBER"},
                    {"name": "US_SOCIAL_SECURITY_NUMBER"},
                    {"name": "CREDIT_CARD_NUMBER"},
                    {"name": "US_DRIVERS_LICENSE_NUMBER"},
                    {"name": "STREET_ADDRESS"},
                ]
            }
            deidentify_config = {
                "info_type_transformations": {
                    "transformations": [
                        {
                            "primitive_transformation": {
                                "replace_with_info_type_config": {}
                            }
                        }
                    ]
                }
            }
            response = client.deidentify_content(
                request={
                    "parent": parent,
                    "deidentify_config": deidentify_config,
                    "inspect_config": inspect_config,
                    "item": {"value": text},
                }
            )
            return response.item.value
        except Exception:
            # Fail safe: local deterministic scrubber still executes unconditionally.
            return text

    def redact_text(self, text: str) -> str:
        """Redact PII and credential patterns from a free-text string."""
        if not text:
            return text
        scrubbed = self._scrub_with_cloud_dlp(text)
        scrubbed = _API_KEY_RE.sub("[REDACTED_SECRET]", scrubbed)
        scrubbed = _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
        scrubbed = _SSN_RE.sub("[REDACTED_SSN]", scrubbed)
        scrubbed = _redact_credit_cards(scrubbed)
        scrubbed = _PHONE_RE.sub("[REDACTED_PHONE]", scrubbed)
        scrubbed = _LICENSE_PLATE_RE.sub(
            lambda m: m.group(0).replace(m.group(1), "[REDACTED_LICENSE_PLATE]"),
            scrubbed,
        )
        return scrubbed

    def redact_object(self, value: Any) -> Any:
        """Recursively scrub strings and sensitive keys inside dicts, lists, and tuples."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            sanitized: dict[Any, Any] = {}
            for k, v in value.items():
                key_lower = str(k).lower()
                if key_lower in _SENSITIVE_KEY_NAMES:
                    sanitized[k] = "[REDACTED_SENSITIVE_FIELD]"
                else:
                    sanitized[k] = self.redact_object(v)
            return sanitized
        if isinstance(value, list):
            return [self.redact_object(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_object(item) for item in value)
        return value


_default_redactor: PiiRedactor | None = None


def get_pii_redactor() -> PiiRedactor:
    """Return a shared singleton `PiiRedactor` configured from runtime settings."""
    global _default_redactor
    if _default_redactor is None:
        _default_redactor = PiiRedactor()
    return _default_redactor
