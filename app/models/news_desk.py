# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

from datetime import datetime

from sqlalchemy import Boolean, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class NewsEdition(Base):
    """One day's front page, written by Friday. `stories` is a complete JSON
    snapshot: the headlines behind it are pruned after the retention window."""

    __tablename__ = "news_editions"
    __table_args__ = (UniqueConstraint("day", "language", name="uq_news_edition_day_language"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[str] = mapped_column(String(10))            # owner-local YYYY-MM-DD
    language: Mapped[str] = mapped_column(String(8))
    headline_count: Mapped[int] = mapped_column(default=0)  # how many headlines it was picked from
    stories: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)


class NewsTopicItem(Base):
    """One report on a topic the owner follows (a NewsWatch row)."""

    __tablename__ = "news_topic_items"
    __table_args__ = (UniqueConstraint("watch_id", "item_id", name="uq_news_topic_item"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    watch_id: Mapped[int] = mapped_column(index=True)
    item_id: Mapped[int] = mapped_column()
    title: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, default="")     # what this report added, in a few words
    outlet: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(String(1024))
    changed: Mapped[bool] = mapped_column(Boolean, default=False)  # moved the story on, not a repeat
    published_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
