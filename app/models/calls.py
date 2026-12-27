"""When agents may phone the owner: the owner's own rules, and every call with how it was received."""
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class CallRule(Base):
    """Something the owner asked to be called about, in their words. Only they add or end one."""

    __tablename__ = 'call_rules'
    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    agent_id: Mapped[str] = mapped_column(String(64))
    words: Mapped[str] = mapped_column(Text)
    once: Mapped[bool] = mapped_column(Boolean, default=False)
    at_night: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    source_run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(nullable=True)


class AgentCall(Base):
    """One call, one call being held back behind a message, or the owner saying a call was missing."""

    __tablename__ = 'agent_calls'
    __table_args__ = (Index('ix_agent_calls_owner_created', 'user_id', 'created_at'),)
    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    agent_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    reason: Mapped[str] = mapped_column(String(16))      # asked | rule | emergency | deadline | feedback
    rule_id: Mapped[str | None] = mapped_column(String(12), nullable=True)
    earlier_call: Mapped[str | None] = mapped_column(String(12), nullable=True)
    matter: Mapped[str] = mapped_column(String(300))
    loss: Mapped[str] = mapped_column(String(500), default='')
    message: Mapped[str] = mapped_column(Text, default='')
    # waiting → seen | dropped | checking → ringing → answered | declined | missed | busy | not_reached | unknown | failed
    status: Mapped[str] = mapped_column(String(16))
    call_at: Mapped[datetime | None] = mapped_column(nullable=True)
    deadline: Mapped[datetime | None] = mapped_column(nullable=True)
    reaction: Mapped[str] = mapped_column(String(16), default='')      # wanted | unwanted | missing
    comment: Mapped[str] = mapped_column(String(500), default='')
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
