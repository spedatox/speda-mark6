# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One row per provider call: who made it, why, what it cost and what the cache did."""
from datetime import datetime

from sqlalchemy import DateTime, JSON, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class LLMUsage(Base):
    __tablename__ = "llm_usage"
    __table_args__ = (Index("ix_llm_usage_user_created", "user_id", "created_at"),
                      Index("ix_llm_usage_request", "request_id"))
    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    user_id: Mapped[int] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    day: Mapped[str] = mapped_column(String(10))  # the owner's local date
    source: Mapped[str] = mapped_column(String(12), default="live")  # live | import
    model: Mapped[str] = mapped_column(String(255))
    agent_id: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(32))
    purpose: Mapped[str] = mapped_column(String(64))
    detail: Mapped[str | None] = mapped_column(String(200))
    session_id: Mapped[int | None] = mapped_column()
    run_id: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(64))
    step: Mapped[int | None] = mapped_column()
    attempt: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(24))  # complete | rejected | unknown
    error_code: Mapped[str | None] = mapped_column(String(64))
    reported: Mapped[bool] = mapped_column(default=False)  # the provider told us the real counts
    # input_tokens is everything sent, cached part included, on every provider.
    input_tokens: Mapped[int] = mapped_column(default=0)
    cached_tokens: Mapped[int] = mapped_column(default=0)
    cache_write_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    reasoning_tokens: Mapped[int] = mapped_column(default=0)  # part of output_tokens
    cost_microdollars: Mapped[int | None] = mapped_column()  # None: no price is set for the model
    duration_ms: Mapped[int | None] = mapped_column()
    request_bytes: Mapped[int] = mapped_column(default=0)
    parts: Mapped[dict | None] = mapped_column(JSON)  # bytes sent per kind of content
    cache_reason: Mapped[str | None] = mapped_column(String(40))
    cache_changed: Mapped[str | None] = mapped_column(String(200))
    reusable_tokens: Mapped[int | None] = mapped_column()  # estimate: same opening as an earlier call
    idle_seconds: Mapped[int | None] = mapped_column()
