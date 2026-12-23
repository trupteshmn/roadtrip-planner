"""Persistent cross-session traveler memory with vector similarity retrieval and PII redaction.

Implements ADK's `BaseMemoryService` interface with three backend modes:
- `local_vector`: Persistent SQLite database storing redacted memory text + normalized
  embedding vectors (survives restarts; zero external infra needed for local dev/CI).
- `firestore`: Google Cloud Firestore collection persisting redacted memories and
  vector representations for stateless Cloud Run deployments.
- `vertex_memory_bank`: Managed Google Cloud Vertex AI Agent Engine Memory Bank
  (`VertexAiMemoryBankService`).

All memory content is actively scrubbed via `PiiRedactor` (Cloud DLP + deterministic
regex/Luhn rules) BEFORE being written to persistent storage.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import sqlite3
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from google.adk.events.event import Event
from google.adk.memory.base_memory_service import BaseMemoryService, SearchMemoryResponse
from google.adk.memory.memory_entry import MemoryEntry
from google.adk.sessions.session import Session
from google.genai import types

from roadtrip_planner.config import get_settings
from roadtrip_planner.observability.logging import get_logger
from roadtrip_planner.observability.pii import PiiRedactor, get_pii_redactor
from roadtrip_planner.observability.tracing import traced_span

logger = get_logger("memory.store")

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_EMBED_DIM = 128


def compute_text_embedding(text: str, dim: int = _EMBED_DIM) -> list[float]:
    """Compute a deterministic L2-normalized feature-hashing vector for semantic similarity.

    Uses unigrams and character trigrams projected into a fixed-dimension vector
    space so cosine similarity works cleanly across paraphrases and keywords
    without external embedding API latency during unit tests or offline runs.
    """
    vec = [0.0] * dim
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        return vec

    features: list[str] = list(tokens)
    for tok in tokens:
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                features.append(f"3g:{tok[i : i + 3]}")
    for i in range(len(tokens) - 1):
        features.append(f"2w:{tokens[i]}_{tokens[i + 1]}")

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[bucket] += sign

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [round(v / norm, 6) for v in vec]
    return vec


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute cosine similarity between two equal-length normalized vectors."""
    if not vec_a or len(vec_a) != len(vec_b):
        return 0.0
    return sum(a * b for a, b in zip(vec_a, vec_b, strict=True))


class PersistentTravelerMemoryService(BaseMemoryService):
    """Persistent vector-indexed ADK memory service supporting SQLite and Cloud Firestore."""

    def __init__(
        self,
        *,
        backend: str | None = None,
        db_path: str | None = None,
        firestore_database: str | None = None,
        firestore_collection: str | None = None,
        project_id: str | None = None,
        redactor: PiiRedactor | None = None,
    ) -> None:
        settings = get_settings()
        self.backend = backend or settings.memory_backend
        self.db_path = db_path or settings.memory_db_path
        self.firestore_database = firestore_database or settings.firestore_database
        self.firestore_collection = firestore_collection or settings.firestore_collection
        self.project_id = project_id if project_id is not None else settings.google_cloud_project
        self.redactor = redactor or get_pii_redactor()
        self._firestore_client: Any = None

        if self.backend == "local_vector":
            self._init_sqlite()

    def _init_sqlite(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS traveler_memories (
                    memory_id TEXT PRIMARY KEY,
                    app_name TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    author TEXT NOT NULL,
                    content_text TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_traveler_memories_app_user
                ON traveler_memories (app_name, user_id)
                """
            )
            conn.commit()

    def _get_firestore_client(self) -> Any:
        if self._firestore_client is None:
            from google.cloud import firestore

            self._firestore_client = firestore.Client(
                project=self.project_id or None,
                database=self.firestore_database,
            )
        return self._firestore_client

    def _upsert_record_sync(
        self,
        *,
        memory_id: str,
        app_name: str,
        user_id: str,
        author: str,
        text: str,
        metadata: dict[str, Any],
    ) -> str:
        """Scrub PII, embed, and persist a single memory record synchronously."""
        redacted_text = self.redactor.redact_text(text).strip()
        if not redacted_text:
            return memory_id
        redacted_meta = self.redactor.redact_object(metadata)
        embedding = compute_text_embedding(redacted_text)
        now_iso = datetime.now(UTC).isoformat()

        if self.backend == "firestore":
            try:
                client = self._get_firestore_client()
                doc_ref = client.collection(self.firestore_collection).document(memory_id)
                doc_ref.set(
                    {
                        "memory_id": memory_id,
                        "app_name": app_name,
                        "user_id": user_id,
                        "author": author,
                        "content_text": redacted_text,
                        "embedding": embedding,
                        "metadata": redacted_meta,
                        "created_at": now_iso,
                    }
                )
                return memory_id
            except Exception as exc:
                logger.warning(
                    "firestore_memory_write_fallback",
                    error_type=type(exc).__name__,
                    message="Falling back to local SQLite vector store.",
                )
                self._init_sqlite()

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO traveler_memories (
                    memory_id, app_name, user_id, author, content_text,
                    embedding_json, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    memory_id,
                    app_name,
                    user_id,
                    author,
                    redacted_text,
                    json.dumps(embedding),
                    json.dumps(redacted_meta),
                    now_iso,
                ),
            )
            conn.commit()
        return memory_id

    def _fetch_records_sync(self, app_name: str, user_id: str) -> list[dict[str, Any]]:
        if self.backend == "firestore":
            try:
                client = self._get_firestore_client()
                query = (
                    client.collection(self.firestore_collection)
                    .where("app_name", "==", app_name)
                    .where("user_id", "==", user_id)
                )
                return [doc.to_dict() for doc in query.stream() if doc.exists]
            except Exception as exc:
                logger.warning(
                    "firestore_memory_read_fallback",
                    error_type=type(exc).__name__,
                )
                self._init_sqlite()

        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT memory_id, author, content_text, embedding_json, metadata_json, created_at
                FROM traveler_memories
                WHERE app_name = ? AND user_id = ?
                """,
                (app_name, user_id),
            ).fetchall()
        records: list[dict[str, Any]] = []
        for row in rows:
            records.append(
                {
                    "memory_id": row[0],
                    "author": row[1],
                    "content_text": row[2],
                    "embedding": json.loads(row[3]),
                    "metadata": json.loads(row[4]),
                    "created_at": row[5],
                }
            )
        return records

    async def store_preference(
        self,
        *,
        app_name: str,
        user_id: str,
        category: str,
        summary: str,
        author: str = "traveler",
    ) -> str:
        """Persist a single PII-redacted preference record with deterministic deduplication."""
        scrubbed = self.redactor.redact_text(summary).strip()
        dedup_hash = hashlib.sha256(
            f"{app_name}:{user_id}:{category}:{scrubbed.lower()}".encode()
        ).hexdigest()[:16]
        memory_id = f"mem-{dedup_hash}"

        with traced_span(
            "memory.store_preference",
            {"memory.backend": self.backend, "memory.category": category, "memory.id": memory_id},
        ):
            await asyncio.to_thread(
                self._upsert_record_sync,
                memory_id=memory_id,
                app_name=app_name,
                user_id=user_id,
                author=author,
                text=f"[{category}] {scrubbed}",
                metadata={"category": category},
            )
            logger.info(
                "memory_persisted",
                memory_id=memory_id,
                backend=self.backend,
                category=category,
                user_id=user_id,
            )
            return memory_id

    async def add_session_to_memory(self, session: Session) -> None:
        """Extract and persist redacted text turns from a completed ADK Session."""
        await self.add_events_to_memory(
            app_name=session.app_name,
            user_id=session.user_id,
            events=list(session.events),
            session_id=session.id,
        )

    async def add_events_to_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        events: Sequence[Event],
        session_id: str | None = None,
        custom_metadata: Mapping[str, object] | None = None,
    ) -> None:
        """Persist scrubbed event snippets into the vector memory store."""
        for event in events:
            if not event.content or not event.content.parts:
                continue
            text_parts = [p.text for p in event.content.parts if getattr(p, "text", None)]
            joined = " ".join(text_parts).strip()
            if len(joined) < 12:
                continue
            memory_id = f"evt-{hashlib.sha256(f'{app_name}:{user_id}:{joined[:200]}'.encode()).hexdigest()[:16]}"
            meta = dict(custom_metadata or {})
            if session_id:
                meta["session_id"] = session_id
            await asyncio.to_thread(
                self._upsert_record_sync,
                memory_id=memory_id,
                app_name=app_name,
                user_id=user_id,
                author=event.author or "user",
                text=joined[:1000],
                metadata=meta,
            )

    async def add_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        memories: Sequence[MemoryEntry],
        custom_metadata: Mapping[str, object] | None = None,
    ) -> None:
        """Persist explicit ADK `MemoryEntry` items with PII redaction."""
        for idx, entry in enumerate(memories):
            parts = entry.content.parts if entry.content and entry.content.parts else []
            text = " ".join(p.text for p in parts if getattr(p, "text", None)).strip()
            if not text:
                continue
            memory_id = entry.id or f"mem-{int(time.time() * 1000)}-{idx}"
            meta = dict(entry.custom_metadata or {})
            meta.update(dict(custom_metadata or {}))
            await asyncio.to_thread(
                self._upsert_record_sync,
                memory_id=memory_id,
                app_name=app_name,
                user_id=user_id,
                author=entry.author or "user",
                text=text,
                metadata=meta,
            )

    async def search_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        query: str,
    ) -> SearchMemoryResponse:
        """Retrieve top-matching traveler memories using cosine vector similarity."""
        with traced_span(
            "memory.search_memory",
            {"memory.backend": self.backend, "memory.user_id": user_id},
        ):
            records = await asyncio.to_thread(self._fetch_records_sync, app_name, user_id)
            if not records:
                return SearchMemoryResponse(memories=[])

            query_vec = compute_text_embedding(query)
            scored: list[tuple[float, dict[str, Any]]] = []
            for rec in records:
                score = cosine_similarity(query_vec, rec.get("embedding", []))
                # Slight boost for exact keyword overlap in addition to cosine similarity
                query_words = set(_TOKEN_RE.findall(query.lower()))
                rec_words = set(_TOKEN_RE.findall(rec.get("content_text", "").lower()))
                overlap = (
                    len(query_words & rec_words) / max(len(query_words), 1)
                    if query_words
                    else 0.0
                )
                combined_score = round(0.75 * score + 0.25 * overlap, 4)
                scored.append((combined_score, rec))

            scored.sort(key=lambda item: item[0], reverse=True)
            top_entries: list[MemoryEntry] = []
            for sim_score, rec in scored[:5]:
                if sim_score <= 0.0 and query.strip():
                    continue
                meta = dict(rec.get("metadata") or {})
                meta["similarity_score"] = sim_score
                top_entries.append(
                    MemoryEntry(
                        id=rec.get("memory_id"),
                        author=rec.get("author", "traveler"),
                        timestamp=rec.get("created_at"),
                        custom_metadata=meta,
                        content=types.Content(
                            role="user",
                            parts=[types.Part.from_text(text=rec["content_text"])],
                        ),
                    )
                )

            return SearchMemoryResponse(memories=top_entries)

    async def delete_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        memory_id: str | None = None,
    ) -> None:
        """Delete one or all persisted memories for a user."""

        def _delete_sync() -> None:
            if self.backend == "firestore":
                client = self._get_firestore_client()
                if memory_id:
                    client.collection(self.firestore_collection).document(memory_id).delete()
                else:
                    docs = (
                        client.collection(self.firestore_collection)
                        .where("app_name", "==", app_name)
                        .where("user_id", "==", user_id)
                        .stream()
                    )
                    for doc in docs:
                        doc.reference.delete()
                return

            with sqlite3.connect(self.db_path) as conn:
                if memory_id:
                    conn.execute(
                        "DELETE FROM traveler_memories WHERE app_name = ? AND user_id = ? AND memory_id = ?",
                        (app_name, user_id, memory_id),
                    )
                else:
                    conn.execute(
                        "DELETE FROM traveler_memories WHERE app_name = ? AND user_id = ?",
                        (app_name, user_id),
                    )
                conn.commit()

        await asyncio.to_thread(_delete_sync)


_shared_memory_service: BaseMemoryService | None = None


def build_memory_service(*, force_new: bool = False) -> BaseMemoryService:
    """Create or return the configured ADK `BaseMemoryService` backend."""
    global _shared_memory_service
    if _shared_memory_service is not None and not force_new:
        return _shared_memory_service

    settings = get_settings()
    if settings.memory_backend == "vertex_memory_bank" and settings.vertex_agent_engine_id:
        from google.adk.memory import VertexAiMemoryBankService

        service: BaseMemoryService = VertexAiMemoryBankService(
            project=settings.google_cloud_project,
            location=settings.google_cloud_location,
            agent_engine_id=settings.vertex_agent_engine_id,
        )
        logger.info("memory_service_initialized", backend="vertex_memory_bank")
    else:
        service = PersistentTravelerMemoryService(
            backend=settings.memory_backend,
            db_path=settings.memory_db_path,
            firestore_database=settings.firestore_database,
            firestore_collection=settings.firestore_collection,
            project_id=settings.google_cloud_project,
        )
        logger.info("memory_service_initialized", backend=settings.memory_backend)

    _shared_memory_service = service
    return service
