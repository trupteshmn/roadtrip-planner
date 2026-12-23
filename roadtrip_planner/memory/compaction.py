"""Context bloat management via ADK EventsCompactionConfig, ContextCacheConfig, and sliding windows."""

from __future__ import annotations

from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps.app import EventsCompactionConfig

from roadtrip_planner.config import get_settings


def build_events_compaction_config() -> EventsCompactionConfig:
    """Construct ADK `EventsCompactionConfig` combining sliding-window and token-threshold compaction."""
    cfg = get_settings().compaction
    return EventsCompactionConfig(
        compaction_interval=cfg.compaction_interval,
        overlap_size=cfg.overlap_size,
        token_threshold=cfg.token_threshold,
        event_retention_size=max(cfg.overlap_size, 2),
    )


def build_context_cache_config() -> ContextCacheConfig:
    """Construct ADK `ContextCacheConfig` to cache repeated multi-agent system context on Gemini."""
    return ContextCacheConfig(
        min_tokens=4096,
        ttl_seconds=1800,
        cache_intervals=10,
    )


def estimate_token_count(text: str) -> int:
    """Fast heuristic token estimator (~4 chars/token) for context-budget monitoring."""
    return max(1, (len(text) + 3) // 4) if text else 0


def compact_history_sliding_window(
    messages: list[dict[str, str]],
    *,
    max_tokens: int = 4000,
    keep_recent: int = 4,
) -> list[dict[str, str]]:
    """Deterministically compact older turns into a condensed summary when token budget is exceeded.

    Complements ADK's built-in `EventsCompactionConfig` for standalone utilities and
    unit-tested regression verification of history compaction.
    """
    if not messages:
        return []

    total_tokens = sum(estimate_token_count(m.get("content", "")) for m in messages)
    if total_tokens <= max_tokens or len(messages) <= keep_recent:
        return list(messages)

    older = messages[:-keep_recent]
    recent = messages[-keep_recent:]
    bullet_lines: list[str] = []
    for msg in older:
        role = msg.get("role", "user")
        snippet = " ".join(msg.get("content", "").split())[:120]
        bullet_lines.append(f"- {role}: {snippet}")

    summary_message = {
        "role": "system",
        "content": (
            f"[Compacted {len(older)} earlier turns to stay within {max_tokens}-token budget]\n"
            + "\n".join(bullet_lines[:10])
        ),
    }
    return [summary_message, *recent]
