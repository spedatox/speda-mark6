"""Original source intake and disposable, revision-fenced serving projections."""
from datetime import datetime, timezone

from sqlalchemy import ForeignKey, Index, JSON, LargeBinary, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.database import Base


class MemoryText(TypeDecorator):
    """Reversibly store legacy zero bytes in PostgreSQL text."""

    impl = Text
    cache_ok = True
    escape = "\ufdd0"

    def process_bind_param(self, value, dialect):
        if value is None or dialect.name != "postgresql":
            return value
        return value.replace(self.escape, self.escape + "e").replace("\0", self.escape + "0")

    def process_result_value(self, value, dialect):
        if value is None or dialect.name != "postgresql":
            return value
        return value.replace(self.escape + "0", "\0").replace(self.escape + "e", self.escape)


class MemoryChange(Base):
    __tablename__ = "memory_changes"
    __table_args__ = (
        UniqueConstraint("user_id", "source_key", name="uq_memory_change_source"),
        Index("ix_memory_changes_pending", "user_id", "outcome", "id"),
        # Recall maps messages to sources and leaves out withdrawn ones on every turn.
        Index("ix_memory_changes_message", "user_id", "message_id"),
        Index("ix_memory_changes_revoked", "user_id", postgresql_where=text("revoked IS TRUE"),
              sqlite_where=text("revoked IS 1")),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    source_key: Mapped[str] = mapped_column(String(512))
    source_role: Mapped[str] = mapped_column(String(32))
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), nullable=True)
    message_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"), nullable=True)
    content: Mapped[str] = mapped_column(MemoryText)
    content_hash: Mapped[str] = mapped_column(String(64))
    routing_text: Mapped[str] = mapped_column(MemoryText)
    provenance: Mapped[dict] = mapped_column(JSON, default=dict)
    outcome: Mapped[str] = mapped_column(String(32), default="pending")
    capture_offset: Mapped[int] = mapped_column(default=0)
    attempts: Mapped[int] = mapped_column(default=0)
    claim_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    candidate_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    revoked: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(timezone.utc))


class MemoryServingUnit(Base):
    __tablename__ = "memory_serving_units"
    __table_args__ = (
        UniqueConstraint("user_id", "stable_key", name="uq_memory_serving_key"),
        Index("ix_memory_serving_owner_kind", "user_id", "kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    stable_key: Mapped[str] = mapped_column(String(256))
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(256))
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    sections: Mapped[list] = mapped_column(JSON)
    dependencies: Mapped[list] = mapped_column(JSON)
    routing_text: Mapped[str] = mapped_column(MemoryText)
    revision: Mapped[int] = mapped_column(default=1)
    compiler_version: Mapped[int] = mapped_column(default=1)
    published_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(timezone.utc))


class MemoryServingState(Base):
    __tablename__ = "memory_serving_state"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    epoch: Mapped[int] = mapped_column(default=0)
    schema_version: Mapped[int] = mapped_column(default=1)


class MemoryEmbedding(Base):
    """Persistent vector index for serving units, sources, and message passages."""
    __tablename__ = "memory_embeddings"
    __table_args__ = (
        UniqueConstraint("user_id", "target_kind", "target_id", "section_idx", name="uq_memory_embedding_target"),
        Index("ix_memory_embeddings_owner_kind_model", "user_id", "target_kind", "model_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    target_kind: Mapped[str] = mapped_column(String(16))  # "unit" | "source" | "archive"
    target_id: Mapped[int] = mapped_column()
    section_idx: Mapped[int] = mapped_column(default=0)
    content_hash: Mapped[str] = mapped_column(String(64))
    model_id: Mapped[str] = mapped_column(String(128))
    dims: Mapped[int] = mapped_column()
    vector: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(timezone.utc))
