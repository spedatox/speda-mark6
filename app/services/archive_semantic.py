"""Local semantic passage index for original conversation messages."""

import asyncio
from collections import OrderedDict
from datetime import datetime, timezone

import numpy as np
from sqlalchemy import and_, select

from app.models.memory_serving import MemoryEmbedding
from app.models.message import Message
from app.models.session import Session
from app.services.semantic_index import _digest, pack_vector, unpack_vector


PASSAGE_SIZE = 640
PASSAGE_STEP = 480
ARCHIVE_KIND = "archive"
# Must hold every passage of the 24 newest messages for several agents. When it did not, long
# replies pushed each other out and were embedded again on every turn. About 1.5 KB each.
RECENT_VECTORS = 4096


def message_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(block["text"] for block in content if isinstance(block, dict)
                         and block.get("type") == "text" and isinstance(block.get("text"), str))
    return ""


def passages(content):
    text = message_text(content)
    offset = 0
    for paragraph in text.split("\n\n"):
        for start in range(0, len(paragraph), PASSAGE_STEP):
            part = paragraph[start:start + PASSAGE_SIZE]
            if part.strip():
                yield offset + start, part
            if start + PASSAGE_SIZE >= len(paragraph):
                break
        offset += len(paragraph) + 2


class SemanticArchive:
    def __init__(self, sessions, index):
        self.sessions = sessions
        self.index = index
        self.lock = asyncio.Lock()
        self.snapshots = OrderedDict()
        self.loading = asyncio.Lock()
        self.recent_vectors = OrderedDict()
        self.backfill_complete = set()

    @property
    def model_id(self):
        # Passage segmentation participates in the stored embedding generation.
        return f"{self.index.model_id}:paragraph-{PASSAGE_SIZE}/{PASSAGE_STEP}"

    def _generation(self, owner):
        return (MemoryEmbedding.user_id == owner, MemoryEmbedding.target_kind == ARCHIVE_KIND,
                MemoryEmbedding.model_id == self.model_id, MemoryEmbedding.dims == self.index.dims)

    async def backfill(self, owner, *, batch_size=64):
        if not self.index.enabled or self.lock.locked():
            return 0
        async with self.lock:
            async with self.sessions() as db:
                rows = (await db.execute(select(Message.id, Message.content)
                    .join(Session, Session.id == Message.session_id)
                    .outerjoin(MemoryEmbedding, and_(*self._generation(owner),
                        MemoryEmbedding.target_id == Message.id, MemoryEmbedding.section_idx == 0))
                    .where(Session.user_id == owner, Message.role.in_(("user", "assistant")),
                           MemoryEmbedding.id.is_(None))
                    .order_by(Message.id.desc()).limit(batch_size))).all()
            if not rows:
                self.backfill_complete.add(owner)
                return 0

            text_rows = [(message_id, start, text) for message_id, content in rows
                         for start, text in passages(content)]
            vectors = await self.index.embedder.embed_passages([text for _, _, text in text_rows])
            items = {(message_id, start): (text, vector)
                     for (message_id, start, text), vector in zip(text_rows, vectors, strict=True)}
            for message_id, _ in rows:
                items.setdefault((message_id, 0), ("", np.zeros(self.index.dims, dtype=np.float32)))
            now = datetime.now(timezone.utc)
            records = [dict(user_id=owner, target_kind=ARCHIVE_KIND, target_id=message_id,
                            section_idx=start, model_id=self.model_id, dims=self.index.dims,
                            content_hash=_digest(text), vector=pack_vector(vector), updated_at=now)
                       for (message_id, start), (text, vector) in items.items()]
            async with self.sessions() as db, db.begin():
                await self.index._upsert_rows(db, records)
            async with self.loading:
                cached = self.snapshots.get(owner)
                if cached is not None:
                    keys, matrix = cached
                    if set(keys).isdisjoint(items):
                        added = [unpack_vector(record["vector"], self.index.dims) for record in records]
                        combined = await asyncio.to_thread(np.vstack, (matrix, *added))
                        self.snapshots[owner] = ([*keys, *items], combined)
                    else:
                        self.snapshots.pop(owner, None)
            if len(rows) < batch_size:
                self.backfill_complete.add(owner)
            return len(rows)

    async def snapshot(self, owner):
        async with self.loading:
            snapshot = self.snapshots.get(owner)
            if snapshot is None:
                stmt = select(MemoryEmbedding.target_id, MemoryEmbedding.section_idx, MemoryEmbedding.vector).where(
                    *self._generation(owner))
                async with self.sessions() as db:
                    rows = (await db.execute(stmt)).all()
                snapshot = await asyncio.to_thread(self._matrix, rows)
                self.snapshots[owner] = snapshot
            self.snapshots.move_to_end(owner)
            while len(self.snapshots) > 4:
                self.snapshots.popitem(last=False)
            return snapshot

    def _matrix(self, rows):
        keys = [(row.target_id, row.section_idx) for row in rows]
        vectors = [unpack_vector(row.vector, self.index.dims) for row in rows]
        matrix = np.vstack(vectors) if vectors else np.zeros((0, self.index.dims), dtype=np.float32)
        return keys, matrix

    async def rank(self, db, owner, scoped_messages, query, *, limit, deadline=None, min_similarity=0.25):
        """Rank with the local model and apply the current scope before selecting results."""
        if not self.index.enabled:
            return None
        vector = await self.index.embed_query(query)
        if vector is None:
            return None
        keys, matrix = await self.snapshot(owner)
        indexed_order, scores = await asyncio.to_thread(self._rank, matrix, vector, min_similarity)
        eligible_scores = {}
        examined = set()
        for offset in range(0, len(indexed_order), 128):
            batch = []
            for row in indexed_order[offset:offset + 128]:
                identity, start = keys[row]
                if identity not in examined:
                    examined.add(identity)
                    batch.append((identity, start, float(scores[row])))
            if not batch:
                continue
            visible = set(await db.scalars(scoped_messages.with_only_columns(Message.id).where(
                Message.id.in_([identity for identity, _, _ in batch]))))
            for identity, start, score in batch:
                if identity in visible:
                    eligible_scores[identity] = (start, score)
            if len(eligible_scores) >= limit:
                break

        # Recent messages can precede the next scheduled indexing pass.
        tail = list(await db.scalars(scoped_messages.with_only_columns(Message.id).order_by(Message.id.desc()).limit(25)))
        indexed = set(await db.scalars(select(MemoryEmbedding.target_id).where(*self._generation(owner),
            MemoryEmbedding.section_idx == 0, MemoryEmbedding.target_id.in_(tail)))) if tail else set()
        unindexed = [identity for identity in tail[:24] if identity not in indexed]
        contents = dict((await db.execute(select(Message.id, Message.content).where(
            Message.id.in_(unindexed)))).all()) if unindexed else {}
        fresh = [(identity, start, text) for identity in unindexed if identity in contents
                 for start, text in passages(contents[identity])]
        missing = {(owner, identity, start): text for identity, start, text in fresh
                   if (owner, identity, start) not in self.recent_vectors}
        incomplete = len(tail) == 25 and (owner not in self.backfill_complete or tail[-1] not in indexed)
        if missing:
            try:
                async with asyncio.timeout(deadline.remaining() / 2 if deadline else None):
                    vectors = await self.index.embedder.embed_passages(list(missing.values()))
                self.recent_vectors.update(zip(missing, vectors, strict=True))
            except TimeoutError:
                incomplete = True
        for identity, start, _ in fresh:
            passage_vector = self.recent_vectors.get((owner, identity, start))
            if passage_vector is None:
                continue
            score = float(passage_vector @ vector)
            if score >= min_similarity and (identity not in eligible_scores or score > eligible_scores[identity][1]):
                eligible_scores[identity] = (start, score)
        while len(self.recent_vectors) > RECENT_VECTORS:
            self.recent_vectors.popitem(last=False)
        ordered = sorted(eligible_scores, key=lambda identity: (eligible_scores[identity][1], identity), reverse=True)
        return {identity: eligible_scores[identity][0] for identity in ordered[:limit]}, incomplete

    @staticmethod
    def _rank(matrix, query, min_similarity):
        scores = matrix @ query
        qualifying = np.flatnonzero(scores >= min_similarity)
        return qualifying[np.argsort(-scores[qualifying], kind="stable")], scores
