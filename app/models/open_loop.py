"""Open loops: what the owner is waiting on from the outside world, and inbox triage receipts."""
from datetime import datetime
from sqlalchemy import ForeignKey, Index, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


class OpenLoop(Base):
    """One expectation that future mail may answer: a reply, delivery, decision or renewal.

    Loops come from owner conversations (extracted in the background) and from the
    owner's own sent mail. They carry the session and agent where they were discussed,
    so a matching email can be answered inside that conversation.
    """
    __tablename__ = "native_open_loops"
    __table_args__ = (UniqueConstraint("user_id", "source_key"), Index("ix_open_loops_owner_state", "user_id", "state"))
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(24))            # conversation | sent_mail
    source_key: Mapped[str] = mapped_column(String(160))
    agent_id: Mapped[str] = mapped_column(String(64))
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    waiting_on: Mapped[str] = mapped_column(String(200), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    cues: Mapped[list] = mapped_column(JSON, default=list)      # names, addresses, domains, order numbers
    thread_id: Mapped[str | None] = mapped_column(String(512), nullable=True, index=True)
    state: Mapped[str] = mapped_column(String(16), default="open")  # open | resolved | expired
    last_mail_at: Mapped[datetime | None] = mapped_column(nullable=True)
    expires_at: Mapped[datetime] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)


class MailFollowUp(Base):
    """A check-back the agent asked for on important mail. Fired by the inbox watch's own n8n poll
    (no internal scheduler): when due, it returns to the agent with the thread's current history."""
    __tablename__ = "native_mail_followups"
    __table_args__ = (UniqueConstraint("user_id", "source_key"), Index("ix_mail_followups_due", "user_id", "state", "due_at"))
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    automation_id: Mapped[int] = mapped_column(ForeignKey("native_automations.id"))
    source_key: Mapped[str] = mapped_column(String(160))         # thread:<hash> or message:<hash>
    thread_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), nullable=True)
    subject: Mapped[str] = mapped_column(String(300), default="")
    about: Mapped[str] = mapped_column(Text, default="")
    due_at: Mapped[datetime] = mapped_column()
    state: Mapped[str] = mapped_column(String(16), default="pending")  # pending | fired
    fired_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)


class MailTriage(Base):
    """Why an inbox message was escalated or dropped. Kept for measuring recall and noise."""
    __tablename__ = "native_mail_triage"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    automation_id: Mapped[int] = mapped_column(ForeignKey("native_automations.id"), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(512), primary_key=True)
    relevant: Mapped[bool] = mapped_column()
    loop_id: Mapped[int | None] = mapped_column(nullable=True)
    basis: Mapped[str] = mapped_column(String(16))              # thread | model | fallback
    reason: Mapped[str] = mapped_column(String(300), default="")
    subject: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
