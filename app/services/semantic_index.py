"""Local multilingual neural embeddings, persistent vector store, RRF fusion, and MMR diversity.

Runs in-process on CPU via quantized ONNX (`intfloat/multilingual-e5-small`, 384d)
with zero foreground provider calls and zero external vector database dependency.
Stores normalized float16 vectors in the additive `memory_embeddings` table (both
SQLite and PostgreSQL) and searches contiguous float32 NumPy matrices in <2ms.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
import hashlib
import logging
import os
import threading
from typing import Iterable

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models.memory_serving import MemoryChange, MemoryEmbedding, MemoryServingUnit

logger = logging.getLogger(__name__)

DEFAULT_MODEL_ID = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DEFAULT_DIMS = 384


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def pack_vector(vec: np.ndarray) -> bytes:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm > 0.0:
        arr = arr / norm
    return arr.astype(np.float16).tobytes()


def unpack_vector(raw: bytes, dims: int = DEFAULT_DIMS) -> np.ndarray:
    arr = np.frombuffer(raw, dtype=np.float16).astype(np.float32)
    if arr.size != dims:
        raise ValueError(f"Expected {dims} dims, got {arr.size}")
    return arr


def _unit_passage_text(title: str, aliases: Iterable[str], section_text: str) -> str:
    alias_str = ", ".join(str(a).strip() for a in (aliases or ()) if str(a).strip())
    header = f"{title} ({alias_str})" if alias_str else str(title or "")
    body = str(section_text or "").strip()
    if header:
        return f"{header}: {body}"[:1500]
    return body[:1500]


def _source_passage_text(source: MemoryChange) -> str:
    prior = ((source.provenance or {}).get("prior_context") or {}).get("text", "")
    body = str(source.content or "").strip()
    if prior:
        return f"{prior[:300]}\n{body}"[:1500]
    return body[:1500]


# Measured on the four-core production host: with every core the threads wait on each other, a
# message takes 102 ms instead of 38 and bulk work starves the rest of SPEDA. Same vectors.
EMBED_THREADS = 2
EMBED_BATCH = 16


class NeuralEmbedder:
    """Process-wide lazy-loaded multilingual ONNX embedder (`multilingual-e5-small`)."""

    _lock = threading.Lock()
    _instances: dict[str, "NeuralEmbedder"] = {}

    def __init__(self, model_name: str = DEFAULT_MODEL_ID, *, cache_dir: str | None = None):
        self.model_name = model_name
        self.cache_dir = cache_dir or os.getenv("FASTEMBED_CACHE_PATH") or None
        self.dims = DEFAULT_DIMS
        self._model = None
        self._model_lock = threading.Lock()

    @classmethod
    def shared(cls, model_name: str = DEFAULT_MODEL_ID) -> "NeuralEmbedder":
        with cls._lock:
            inst = cls._instances.get(model_name)
            if inst is None:
                inst = cls(model_name=model_name)
                cls._instances[model_name] = inst
            return inst

    def _ensure_model(self):
        if self._model is not None:
            return self._model
        with self._model_lock:
            if self._model is not None:
                return self._model
            from fastembed import TextEmbedding
            kwargs = {"model_name": self.model_name, "threads": min(EMBED_THREADS, os.cpu_count() or 1)}
            if self.cache_dir:
                kwargs["cache_dir"] = self.cache_dir
            self._model = TextEmbedding(**kwargs)
            return self._model

    def warm_sync(self) -> None:
        self._ensure_model()

    def embed_passages_sync(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dims), dtype=np.float32)
        model = self._ensure_model()
        clipped = [t[:1500] for t in texts]
        # Texts of similar length share a batch, so short ones are not padded to the longest.
        order = sorted(range(len(clipped)), key=lambda index: len(clipped[index]))
        vectors = [None] * len(clipped)
        for index, vector in zip(order, model.embed([clipped[index] for index in order], batch_size=EMBED_BATCH), strict=True):
            vectors[index] = vector
        mat = np.asarray(vectors, dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms = np.where(norms > 0.0, norms, 1.0)
        return mat / norms

    def embed_query_sync(self, text: str) -> np.ndarray:
        model = self._ensure_model()
        vec = next(iter(model.embed([text[:1500]])))
        arr = np.asarray(vec, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(arr))
        return (arr / norm) if norm > 0.0 else arr

    async def embed_passages(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dims), dtype=np.float32)
        return await asyncio.to_thread(self.embed_passages_sync, texts)

    async def embed_query(self, text: str) -> np.ndarray:
        return await asyncio.to_thread(self.embed_query_sync, text)


def rrf_fuse(
    semantic_ranked: list[tuple[object, float]],
    lexical_ranked: list[tuple[object, float]],
    *,
    k: float = 40.0,
    w_sem: float = 1.0,
    w_lex: float = 0.75,
) -> dict[object, float]:
    """Reciprocal Rank Fusion over semantic and lexical candidate rankings."""
    fused: dict[object, float] = {}
    for rank, (key, _) in enumerate(semantic_ranked, start=1):
        fused[key] = fused.get(key, 0.0) + w_sem / (k + rank)
    for rank, (key, _) in enumerate(lexical_ranked, start=1):
        fused[key] = fused.get(key, 0.0) + w_lex / (k + rank)
    return fused


def mmr_order(
    candidates: list[tuple[object, float, np.ndarray | None]],
    *,
    limit: int = 32,
    lambda_mult: float = 0.75,
) -> list[object]:
    """Maximal Marginal Relevance ordering to avoid near-duplicate saturation.

    `candidates` is a list of `(key, relevance_score, normalized_vector_or_None)`.
    Scores are min-max normalized to [0, 1] so `lambda_mult` balances relevance
    against cosine redundancy consistently regardless of score scale.
    """
    if len(candidates) <= 1:
        return [c[0] for c in candidates[:limit]]
    scores = [max(0.0, float(c[1])) for c in candidates]
    hi = max(scores)
    relevance = lambda_mult * np.array([(s / hi) if hi > 0.0 else 0.0 for s in scores])
    embedded = [i for i, c in enumerate(candidates) if c[2] is not None]
    vectors = np.stack([candidates[i][2] for i in embedded]) if embedded else None
    row_of = {i: row for row, i in enumerate(embedded)}
    # Closest similarity to anything already selected; candidates without a vector stay at 0.
    closest = None
    redundancy = np.zeros(len(candidates))
    available = np.ones(len(candidates), dtype=bool)
    selected: list[int] = []
    for _ in range(min(limit, len(candidates))):
        chosen = int(np.argmax(np.where(available, relevance - (1.0 - lambda_mult) * redundancy, -np.inf)))
        available[chosen] = False
        selected.append(chosen)
        if chosen in row_of:
            similarity = vectors @ vectors[row_of[chosen]]
            closest = similarity if closest is None else np.maximum(closest, similarity)
            redundancy[embedded] = closest
    return [candidates[i][0] for i in selected]


class _MatrixBucket:
    """In-memory normalized float32 matrix for one `(user_id, target_kind)`."""

    __slots__ = ("keys", "key_to_idx", "hashes", "matrix", "loaded", "ephemeral_marker")

    def __init__(self, dims: int = DEFAULT_DIMS):
        self.keys: list[tuple[int, int]] = []
        self.key_to_idx: dict[tuple[int, int], int] = {}
        self.hashes: dict[tuple[int, int], str] = {}
        self.matrix: np.ndarray = np.zeros((0, dims), dtype=np.float32)
        self.loaded: bool = False
        self.ephemeral_marker: tuple[int, int] | None = None

    def rebuild(self, rows: list[tuple[tuple[int, int], str, np.ndarray]], dims: int = DEFAULT_DIMS) -> None:
        self.keys = [k for k, _, _ in rows]
        self.key_to_idx = {k: i for i, k in enumerate(self.keys)}
        self.hashes = {k: h for k, h, _ in rows}
        self.matrix = (
            np.vstack([v for _, _, v in rows]).astype(np.float32)
            if rows
            else np.zeros((0, dims), dtype=np.float32)
        )
        self.loaded = True

    def upsert(self, key: tuple[int, int], content_hash: str, vec: np.ndarray) -> None:
        vec = np.asarray(vec, dtype=np.float32).reshape(1, -1)
        idx = self.key_to_idx.get(key)
        if idx is not None:
            self.matrix[idx] = vec[0]
            self.hashes[key] = content_hash
            return
        self.key_to_idx[key] = len(self.keys)
        self.keys.append(key)
        self.hashes[key] = content_hash
        self.matrix = np.vstack([self.matrix, vec]) if self.matrix.shape[0] else vec

    def remove_target(self, target_id: int, *, min_section: int = 0) -> None:
        keep = [
            i for i, (tid, sidx) in enumerate(self.keys)
            if not (tid == target_id and sidx >= min_section)
        ]
        if len(keep) == len(self.keys):
            return
        self.keys = [self.keys[i] for i in keep]
        self.key_to_idx = {k: i for i, k in enumerate(self.keys)}
        self.hashes = {k: self.hashes[k] for k in self.keys}
        dims = self.matrix.shape[1] if self.matrix.ndim == 2 else DEFAULT_DIMS
        self.matrix = self.matrix[keep] if keep else np.zeros((0, dims), dtype=np.float32)

    def get_vector(self, key: tuple[int, int]) -> np.ndarray | None:
        idx = self.key_to_idx.get(key)
        if idx is None or idx >= self.matrix.shape[0]:
            return None
        return self.matrix[idx]

    def search(self, query_vec: np.ndarray, *, limit: int = 40, min_score: float = 0.25) -> list[tuple[tuple[int, int], float]]:
        if not self.keys or self.matrix.shape[0] == 0:
            return []
        scores = self.matrix @ query_vec
        if scores.size <= limit:
            order = np.argsort(-scores)
        else:
            part = np.argpartition(-scores, limit)[:limit]
            order = part[np.argsort(-scores[part])]
        out = []
        for idx in order:
            sc = float(scores[idx])
            if sc < min_score:
                break
            out.append((self.keys[int(idx)], sc))
        return out


class SemanticIndex:
    """Persistent incremental multilingual vector index for Mark VI memory."""

    def __init__(
        self,
        session_factory,
        *,
        embedder: NeuralEmbedder | None = None,
        enabled: bool | None = None,
    ):
        self.sessions = session_factory
        self.embedder = embedder or NeuralEmbedder.shared()
        self.model_id = self.embedder.model_name
        self.dims = self.embedder.dims
        if enabled is None:
            enabled = os.getenv("SPEDA_SEMANTIC_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}
        self.enabled = enabled
        self._buckets: dict[tuple[int, str], _MatrixBucket] = {}
        self._lock = asyncio.Lock()
        self._query_vectors = OrderedDict()

    def _bucket(self, user_id: int, target_kind: str) -> _MatrixBucket:
        key = (user_id, target_kind)
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = _MatrixBucket(self.dims)
            self._buckets[key] = bucket
        return bucket

    def evict_user(self, user_id: int) -> None:
        """Immediately evict all in-memory vector buckets for user_id."""
        for key in [k for k in self._buckets if k[0] == user_id]:
            self._buckets.pop(key, None)

    async def warm(self) -> None:
        if not self.enabled:
            return
        try:
            from app.services.episodic_cortex import warm_episodic_cortex_sync

            def _warm_all():
                self.embedder.warm_sync()
                warm_episodic_cortex_sync()

            await asyncio.to_thread(_warm_all)
        except Exception:
            logger.exception("semantic_embedder_warm_failed")

    async def warm_local_index(self, db, owner):
        """Prime the disposable matrices without publishing any vectors."""
        async with self._lock:
            units = await self._ensure_loaded(db, owner, "unit")
            sources = await self._ensure_loaded(db, owner, "source")
            await self._ephemeral_sync_units(db, owner, units)
            await self._ephemeral_sync_sources(db, owner, sources)

    async def _ensure_loaded(self, db, user_id: int, target_kind: str) -> _MatrixBucket:
        bucket = self._bucket(user_id, target_kind)
        if bucket.loaded:
            return bucket
        # Plain rows: building thousands of mapped objects blocks the event loop.
        rows = (await db.execute(select(
            MemoryEmbedding.target_id, MemoryEmbedding.section_idx,
            MemoryEmbedding.content_hash, MemoryEmbedding.vector,
        ).where(
            MemoryEmbedding.user_id == user_id,
            MemoryEmbedding.target_kind == target_kind,
            MemoryEmbedding.model_id == self.model_id,
            MemoryEmbedding.dims == self.dims,
        ))).all()
        def assemble():
            parsed = []
            for row in rows:
                try:
                    parsed.append(((row.target_id, row.section_idx), row.content_hash, unpack_vector(row.vector, self.dims)))
                except ValueError:
                    continue
            ready = _MatrixBucket(self.dims)
            ready.rebuild(parsed, self.dims)
            return ready

        bucket = await asyncio.to_thread(assemble)
        self._buckets[(user_id, target_kind)] = bucket
        return bucket

    @staticmethod
    async def _upsert_rows(db, values: list[dict]) -> None:
        if not values:
            return
        factory = sqlite_insert if db.bind.dialect.name == "sqlite" else pg_insert
        for batch_start in range(0, len(values), 128):
            chunk = values[batch_start:batch_start + 128]
            stmt = factory(MemoryEmbedding).values(chunk)
            stmt = stmt.on_conflict_do_update(
                index_elements=["user_id", "target_kind", "target_id", "section_idx"],
                set_={
                    "content_hash": stmt.excluded.content_hash,
                    "model_id": stmt.excluded.model_id,
                    "dims": stmt.excluded.dims,
                    "vector": stmt.excluded.vector,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            await db.execute(stmt)

    async def sync_unit_sections(self, db, user_id: int, unit: MemoryServingUnit) -> int:
        """Synchronize embeddings for one serving unit (handles create, update, section shrink)."""
        if not self.enabled:
            return 0
        bucket = await self._ensure_loaded(db, user_id, "unit")
        sections = unit.sections or []
        to_embed: list[tuple[int, str, str]] = []
        for sidx, sec in enumerate(sections):
            passage = _unit_passage_text(unit.title, unit.aliases, sec.get("text", ""))
            if not passage.strip():
                continue
            chash = _digest(f"{self.model_id}:{passage}")
            if bucket.hashes.get((unit.id, sidx)) != chash:
                to_embed.append((sidx, chash, passage))
        # Remove embeddings for deleted tail sections when a unit shrinks
        await db.execute(delete(MemoryEmbedding).where(
            MemoryEmbedding.user_id == user_id,
            MemoryEmbedding.target_kind == "unit",
            MemoryEmbedding.target_id == unit.id,
            MemoryEmbedding.section_idx >= len(sections),
        ))
        bucket.remove_target(unit.id, min_section=len(sections))
        if not to_embed:
            return 0
        vecs = await self.embedder.embed_passages([p for _, _, p in to_embed])
        now = datetime.now(timezone.utc)
        rows = []
        for (sidx, chash, _), vec in zip(to_embed, vecs):
            rows.append({
                "user_id": user_id,
                "target_kind": "unit",
                "target_id": unit.id,
                "section_idx": sidx,
                "content_hash": chash,
                "model_id": self.model_id,
                "dims": self.dims,
                "vector": pack_vector(vec),
                "updated_at": now,
            })
            bucket.upsert((unit.id, sidx), chash, vec)
        await self._upsert_rows(db, rows)
        return len(rows)

    async def delete_unit(self, db, user_id: int, unit_id: int) -> None:
        if not self.enabled:
            return
        await db.execute(delete(MemoryEmbedding).where(
            MemoryEmbedding.user_id == user_id,
            MemoryEmbedding.target_kind == "unit",
            MemoryEmbedding.target_id == unit_id,
        ))
        self._bucket(user_id, "unit").remove_target(unit_id)

    async def delete_source(self, db, user_id: int, source_id: int) -> None:
        if not self.enabled:
            return
        await db.execute(delete(MemoryEmbedding).where(
            MemoryEmbedding.user_id == user_id,
            MemoryEmbedding.target_kind == "source",
            MemoryEmbedding.target_id == source_id,
        ))
        self._bucket(user_id, "source").remove_target(source_id)

    async def sync_units_for_user(self, db, user_id: int, *, max_new: int = 256) -> int:
        """Lazily sync any unindexed, updated, deleted, or model-version-changed serving units."""
        if not self.enabled:
            return 0
        bucket = await self._ensure_loaded(db, user_id, "unit")
        units = (await db.execute(select(MemoryServingUnit).where(
            MemoryServingUnit.user_id == user_id
        ))).scalars().all()
        live_ids = {u.id for u in units}
        stale_ids = {tid for tid, _ in bucket.keys if tid not in live_ids}
        if stale_ids:
            await db.execute(delete(MemoryEmbedding).where(
                MemoryEmbedding.user_id == user_id,
                MemoryEmbedding.target_kind == "unit",
                MemoryEmbedding.target_id.in_(stale_ids),
            ))
            for tid in stale_ids:
                bucket.remove_target(tid)
        # Drop any stale model-version rows for this user
        await db.execute(delete(MemoryEmbedding).where(
            MemoryEmbedding.user_id == user_id,
            MemoryEmbedding.target_kind == "unit",
            MemoryEmbedding.model_id != self.model_id,
        ))
        pending: list[tuple[int, int, str, str]] = []
        for u in units:
            sections = u.sections or []
            bucket.remove_target(u.id, min_section=len(sections))
            for sidx, sec in enumerate(sections):
                passage = _unit_passage_text(u.title, u.aliases, sec.get("text", ""))
                if not passage.strip():
                    continue
                chash = _digest(f"{self.model_id}:{passage}")
                if bucket.hashes.get((u.id, sidx)) != chash:
                    pending.append((u.id, sidx, chash, passage))
                    if len(pending) >= max_new:
                        break
            if len(pending) >= max_new:
                break
        if not pending:
            return 0
        vecs = await self.embedder.embed_passages([p for _, _, _, p in pending])
        now = datetime.now(timezone.utc)
        rows = []
        for (uid, sidx, chash, _), vec in zip(pending, vecs):
            rows.append({
                "user_id": user_id,
                "target_kind": "unit",
                "target_id": uid,
                "section_idx": sidx,
                "content_hash": chash,
                "model_id": self.model_id,
                "dims": self.dims,
                "vector": pack_vector(vec),
                "updated_at": now,
            })
            bucket.upsert((uid, sidx), chash, vec)
        await self._upsert_rows(db, rows)
        return len(rows)

    async def sync_recent_sources(self, db, user_id: int, *, scan_limit: int = 2000, max_new: int = 256) -> int:
        """Incrementally embed active owner sources across the full archive and purge revoked/retired ones."""
        if not self.enabled:
            return 0
        from sqlalchemy import and_, or_
        from app.models.iacon import IaconSourceRetirement

        bucket = await self._ensure_loaded(db, user_id, "source")
        # Purge stale model-version, revoked, or retired source embeddings
        retired_subq = select(IaconSourceRetirement.source_id).where(IaconSourceRetirement.user_id == user_id)
        revoked_subq = select(MemoryChange.id).where(MemoryChange.user_id == user_id, MemoryChange.revoked.is_(True))
        stale_sids = list((await db.scalars(select(MemoryEmbedding.target_id).where(
            MemoryEmbedding.user_id == user_id,
            MemoryEmbedding.target_kind == "source",
            or_(
                MemoryEmbedding.model_id != self.model_id,
                MemoryEmbedding.target_id.in_(retired_subq),
                MemoryEmbedding.target_id.in_(revoked_subq),
            ),
        ))).all())
        if stale_sids:
            await db.execute(delete(MemoryEmbedding).where(
                MemoryEmbedding.user_id == user_id,
                MemoryEmbedding.target_kind == "source",
                or_(
                    MemoryEmbedding.model_id != self.model_id,
                    MemoryEmbedding.target_id.in_(stale_sids),
                ),
            ))
            for sid in set(stale_sids):
                bucket.remove_target(sid)

        recent_sources = (await db.execute(select(MemoryChange).where(
            MemoryChange.user_id == user_id,
            MemoryChange.source_role == "owner",
            MemoryChange.revoked.is_(False),
            MemoryChange.id.notin_(retired_subq),
        ).order_by(MemoryChange.id.desc()).limit(min(256, scan_limit)))).scalars().all()

        seen_ids = {s.id for s in recent_sources}
        candidates = list(recent_sources)
        if len(candidates) < scan_limit:
            unembedded_stmt = (
                select(MemoryChange)
                .outerjoin(
                    MemoryEmbedding,
                    and_(
                        MemoryEmbedding.user_id == MemoryChange.user_id,
                        MemoryEmbedding.target_kind == "source",
                        MemoryEmbedding.target_id == MemoryChange.id,
                        MemoryEmbedding.model_id == self.model_id,
                    ),
                )
                .where(
                    MemoryChange.user_id == user_id,
                    MemoryChange.source_role == "owner",
                    MemoryChange.revoked.is_(False),
                    MemoryChange.id.notin_(retired_subq),
                    MemoryEmbedding.id.is_(None),
                )
                .order_by(MemoryChange.id.desc())
                .limit(scan_limit)
            )
            for src in (await db.execute(unembedded_stmt)).scalars().all():
                if src.id not in seen_ids:
                    seen_ids.add(src.id)
                    candidates.append(src)

        pending: list[tuple[int, str, str]] = []
        for src in candidates:
            if not (src.content or "").strip() or (src.provenance or {}).get("iacon_record"):
                continue
            passage = _source_passage_text(src)
            chash = _digest(f"{self.model_id}:{passage}")
            if bucket.hashes.get((src.id, 0)) != chash:
                pending.append((src.id, chash, passage))
                if len(pending) >= max_new:
                    break
        if not pending:
            return 0
        vecs = await self.embedder.embed_passages([p for _, _, p in pending])
        now = datetime.now(timezone.utc)
        rows = []
        for (sid, chash, _), vec in zip(pending, vecs):
            rows.append({
                "user_id": user_id,
                "target_kind": "source",
                "target_id": sid,
                "section_idx": 0,
                "content_hash": chash,
                "model_id": self.model_id,
                "dims": self.dims,
                "vector": pack_vector(vec),
                "updated_at": now,
            })
            bucket.upsert((sid, 0), chash, vec)
        await self._upsert_rows(db, rows)
        return len(rows)

    async def backfill_user(
        self,
        user_id: int,
        *,
        unit_batch: int = 128,
        source_batch: int = 128,
        max_rounds: int = 20,
    ) -> dict:
        """Incrementally persist missing unit and source embeddings without holding write locks during ONNX."""
        if not self.enabled:
            return {"units_embedded": 0, "sources_embedded": 0}
        from sqlalchemy import and_, or_
        from app.database import write_session
        from app.models.iacon import IaconSourceRetirement

        total_units = 0
        total_sources = 0
        for _ in range(max_rounds):
            # 1. Read-only discovery of missing/stale unit & source passages
            async with self.sessions() as rdb:
                async with self._lock:
                    u_bucket = await self._ensure_loaded(rdb, user_id, "unit")
                    s_bucket = await self._ensure_loaded(rdb, user_id, "source")

                units = (await rdb.execute(select(MemoryServingUnit).where(
                    MemoryServingUnit.user_id == user_id
                ))).scalars().all()
                live_uids = {u.id for u in units}
                stale_uids = {tid for tid, _ in u_bucket.keys if tid not in live_uids}
                shrink_units: list[tuple[int, int]] = []
                u_pending: list[tuple[int, int, str, str]] = []
                for u in units:
                    secs = u.sections or []
                    if any(tid == u.id and sidx >= len(secs) for tid, sidx in u_bucket.keys):
                        shrink_units.append((u.id, len(secs)))
                    for sidx, sec in enumerate(secs):
                        passage = _unit_passage_text(u.title, u.aliases, sec.get("text", ""))
                        if not passage.strip():
                            continue
                        chash = _digest(f"{self.model_id}:{passage}")
                        if u_bucket.hashes.get((u.id, sidx)) != chash:
                            u_pending.append((u.id, sidx, chash, passage))
                            if len(u_pending) >= unit_batch:
                                break
                    if len(u_pending) >= unit_batch:
                        break

                retired_subq = select(IaconSourceRetirement.source_id).where(IaconSourceRetirement.user_id == user_id)
                revoked_subq = select(MemoryChange.id).where(MemoryChange.user_id == user_id, MemoryChange.revoked.is_(True))
                stale_sids = list((await rdb.scalars(select(MemoryEmbedding.target_id).where(
                    MemoryEmbedding.user_id == user_id,
                    MemoryEmbedding.target_kind == "source",
                    or_(
                        MemoryEmbedding.model_id != self.model_id,
                        MemoryEmbedding.target_id.in_(retired_subq),
                        MemoryEmbedding.target_id.in_(revoked_subq),
                    ),
                ))).all())

                unemb_sources = (await rdb.execute(
                    select(MemoryChange)
                    .outerjoin(
                        MemoryEmbedding,
                        and_(
                            MemoryEmbedding.user_id == MemoryChange.user_id,
                            MemoryEmbedding.target_kind == "source",
                            MemoryEmbedding.target_id == MemoryChange.id,
                            MemoryEmbedding.model_id == self.model_id,
                        ),
                    )
                    .where(
                        MemoryChange.user_id == user_id,
                        MemoryChange.source_role == "owner",
                        MemoryChange.revoked.is_(False),
                        MemoryChange.id.notin_(retired_subq),
                        MemoryEmbedding.id.is_(None),
                    )
                    .order_by(MemoryChange.id.desc())
                    .limit(max(256, source_batch * 4))
                )).scalars().all()

                s_pending: list[tuple[int, str, str]] = []
                for src in unemb_sources:
                    if not (src.content or "").strip() or (src.provenance or {}).get("iacon_record"):
                        continue
                    passage = _source_passage_text(src)
                    chash = _digest(f"{self.model_id}:{passage}")
                    s_pending.append((src.id, chash, passage))
                    if len(s_pending) >= source_batch:
                        break

            if not u_pending and not s_pending and not stale_uids and not shrink_units and not stale_sids:
                break

            # 2. Compute ONNX embeddings in worker thread with ZERO database locks held
            u_vecs = await self.embedder.embed_passages([p for _, _, _, p in u_pending]) if u_pending else np.zeros((0, self.dims), dtype=np.float32)
            s_vecs = await self.embedder.embed_passages([p for _, _, p in s_pending]) if s_pending else np.zeros((0, self.dims), dtype=np.float32)
            now = datetime.now(timezone.utc)

            # 3. Short bounded write transaction for persistence + bucket update
            async with write_session(self.sessions) as wdb:
                async with self._lock:
                    u_bucket = await self._ensure_loaded(wdb, user_id, "unit")
                    s_bucket = await self._ensure_loaded(wdb, user_id, "source")
                    if stale_uids:
                        await wdb.execute(delete(MemoryEmbedding).where(
                            MemoryEmbedding.user_id == user_id,
                            MemoryEmbedding.target_kind == "unit",
                            MemoryEmbedding.target_id.in_(stale_uids),
                        ))
                        for tid in stale_uids:
                            u_bucket.remove_target(tid)
                    for uid, min_sec in shrink_units:
                        await wdb.execute(delete(MemoryEmbedding).where(
                            MemoryEmbedding.user_id == user_id,
                            MemoryEmbedding.target_kind == "unit",
                            MemoryEmbedding.target_id == uid,
                            MemoryEmbedding.section_idx >= min_sec,
                        ))
                        u_bucket.remove_target(uid, min_section=min_sec)
                    await wdb.execute(delete(MemoryEmbedding).where(
                        MemoryEmbedding.user_id == user_id,
                        MemoryEmbedding.target_kind == "unit",
                        MemoryEmbedding.model_id != self.model_id,
                    ))
                    if stale_sids:
                        await wdb.execute(delete(MemoryEmbedding).where(
                            MemoryEmbedding.user_id == user_id,
                            MemoryEmbedding.target_kind == "source",
                            or_(
                                MemoryEmbedding.model_id != self.model_id,
                                MemoryEmbedding.target_id.in_(stale_sids),
                            ),
                        ))
                        for sid in set(stale_sids):
                            s_bucket.remove_target(sid)

                    if u_pending:
                        u_rows = []
                        for (uid, sidx, chash, _), vec in zip(u_pending, u_vecs):
                            u_rows.append({
                                "user_id": user_id,
                                "target_kind": "unit",
                                "target_id": uid,
                                "section_idx": sidx,
                                "content_hash": chash,
                                "model_id": self.model_id,
                                "dims": self.dims,
                                "vector": pack_vector(vec),
                                "updated_at": now,
                            })
                            u_bucket.upsert((uid, sidx), chash, vec)
                        await self._upsert_rows(wdb, u_rows)
                        total_units += len(u_rows)

                    if s_pending:
                        s_rows = []
                        for (sid, chash, _), vec in zip(s_pending, s_vecs):
                            s_rows.append({
                                "user_id": user_id,
                                "target_kind": "source",
                                "target_id": sid,
                                "section_idx": 0,
                                "content_hash": chash,
                                "model_id": self.model_id,
                                "dims": self.dims,
                                "vector": pack_vector(vec),
                                "updated_at": now,
                            })
                            s_bucket.upsert((sid, 0), chash, vec)
                        await self._upsert_rows(wdb, s_rows)
                        total_sources += len(s_rows)

            if not u_pending and not s_pending:
                break
            await asyncio.sleep(0)
        return {"units_embedded": total_units, "sources_embedded": total_sources}

    async def embed_query(self, query: str) -> np.ndarray | None:
        if not self.enabled or not (query or "").strip():
            return None
        key = query[:1500]
        try:
            vector = self._query_vectors.get(key)
            if vector is None:
                vector = await self.embedder.embed_query(key)
                self._query_vectors[key] = vector
            self._query_vectors.move_to_end(key)
            while len(self._query_vectors) > 256:
                self._query_vectors.popitem(last=False)
            return vector
        except Exception:
            logger.exception("semantic_query_embed_failed")
            return None

    async def embed_passages_cached(self, texts: list[str], *, timeout=None) -> np.ndarray:
        """Embed passages off-loop using the shared LRU vector cache."""
        if not self.enabled or not texts:
            return np.zeros((0, self.dims), dtype=np.float32)
        from app.services.episodic_cortex import _cached_passage_vec, prewarm_vectors

        await prewarm_vectors(passages=texts, timeout=timeout)
        rows = []
        for t in texts:
            vec = _cached_passage_vec(t, cache_only=True)
            rows.append(vec if vec is not None else np.zeros(self.dims, dtype=np.float32))
        return np.vstack(rows).astype(np.float32) if rows else np.zeros((0, self.dims), dtype=np.float32)

    async def _ephemeral_sync_units(self, db, user_id: int, bucket: _MatrixBucket, *, max_new: int = 64, deadline=None) -> None:
        """Embed any unindexed serving units into RAM only (strictly zero DB writes)."""
        from sqlalchemy import func

        count, max_id = (await db.execute(select(
            func.count(MemoryServingUnit.id),
            func.coalesce(func.max(MemoryServingUnit.id), 0),
        ).where(MemoryServingUnit.user_id == user_id))).one()
        marker = (int(count or 0), int(max_id or 0))
        if bucket.ephemeral_marker == marker:
            return
        units = (await db.execute(select(MemoryServingUnit).where(
            MemoryServingUnit.user_id == user_id
        ).order_by(MemoryServingUnit.id.desc()).limit(128))).scalars().all()
        pending: list[tuple[int, int, str, str]] = []
        for u in units:
            for sidx, sec in enumerate(u.sections or []):
                if (u.id, sidx) in bucket.hashes:
                    continue
                passage = _unit_passage_text(u.title, u.aliases, sec.get("text", ""))
                if not passage.strip():
                    continue
                chash = _digest(f"{self.model_id}:{passage}")
                pending.append((u.id, sidx, chash, passage))
                if len(pending) >= max_new:
                    break
            if len(pending) >= max_new:
                break
        if pending:
            try:
                async with asyncio.timeout(deadline.remaining() / 3 if deadline else None):
                    vecs = await self.embedder.embed_passages([p for _, _, _, p in pending])
            except TimeoutError:
                return
            for (uid, sidx, chash, _), vec in zip(pending, vecs):
                bucket.upsert((uid, sidx), chash, vec)
        if len(pending) < max_new:
            bucket.ephemeral_marker = marker

    async def _ephemeral_sync_sources(self, db, user_id: int, bucket: _MatrixBucket, *, max_new: int = 32, deadline=None) -> None:
        """Embed newly captured owner sources into RAM only (strictly zero DB writes)."""
        from sqlalchemy import func

        count, max_id = (await db.execute(select(
            func.count(MemoryChange.id),
            func.coalesce(func.max(MemoryChange.id), 0),
        ).where(
            MemoryChange.user_id == user_id,
            MemoryChange.source_role == "owner",
            MemoryChange.revoked.is_(False),
        ))).one()
        marker = (int(count or 0), int(max_id or 0))
        if bucket.ephemeral_marker == marker:
            return
        sources = (await db.execute(select(MemoryChange).where(
            MemoryChange.user_id == user_id,
            MemoryChange.source_role == "owner",
            MemoryChange.revoked.is_(False),
        ).order_by(MemoryChange.id.desc()).limit(64))).scalars().all()
        pending: list[tuple[int, str, str]] = []
        for src in sources:
            if (src.id, 0) in bucket.hashes:
                continue
            if not (src.content or "").strip() or (src.provenance or {}).get("iacon_record"):
                continue
            passage = _source_passage_text(src)
            chash = _digest(f"{self.model_id}:{passage}")
            pending.append((src.id, chash, passage))
            if len(pending) >= max_new:
                break
        if pending:
            try:
                async with asyncio.timeout(deadline.remaining() / 3 if deadline else None):
                    vecs = await self.embedder.embed_passages([p for _, _, p in pending])
            except TimeoutError:
                return
            for (sid, chash, _), vec in zip(pending, vecs):
                bucket.upsert((sid, 0), chash, vec)
        if len(pending) < max_new:
            bucket.ephemeral_marker = marker

    async def search_units(
        self,
        db,
        user_id: int,
        query_vec: np.ndarray,
        *,
        limit: int = 32,
        min_score: float = 0.25,
        deadline=None,
    ) -> list[tuple[int, int, float]]:
        if not self.enabled or query_vec is None:
            return []
        async with self._lock:
            bucket = await self._ensure_loaded(db, user_id, "unit")
            await self._ephemeral_sync_units(db, user_id, bucket, max_new=64, deadline=deadline)
            hits = bucket.search(query_vec, limit=limit, min_score=min_score)
        return [(tid, sidx, sc) for (tid, sidx), sc in hits]

    async def search_sources(
        self,
        db,
        user_id: int,
        query_vec: np.ndarray,
        *,
        limit: int = 32,
        min_score: float = 0.25,
        deadline=None,
    ) -> list[tuple[int, float]]:
        if not self.enabled or query_vec is None:
            return []
        async with self._lock:
            bucket = await self._ensure_loaded(db, user_id, "source")
            await self._ephemeral_sync_sources(db, user_id, bucket, max_new=32, deadline=deadline)
            hits = bucket.search(query_vec, limit=limit, min_score=min_score)
        return [(tid, sc) for (tid, _), sc in hits]

    def get_unit_vector(self, user_id: int, unit_id: int, section_idx: int) -> np.ndarray | None:
        return self._bucket(user_id, "unit").get_vector((unit_id, section_idx))

    def get_source_vector(self, user_id: int, source_id: int) -> np.ndarray | None:
        return self._bucket(user_id, "source").get_vector((source_id, 0))
