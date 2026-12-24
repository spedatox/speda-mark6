"""Optimus coding jobs: one repository change, its working branch and its pull request."""
from datetime import datetime
from sqlalchemy import ForeignKey, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


class CodingJob(Base):
    __tablename__ = "coding_jobs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    agent_id: Mapped[str] = mapped_column(String(64))
    repository: Mapped[str] = mapped_column(String(201), index=True)
    default_branch: Mapped[str] = mapped_column(String(255))
    base_commit: Mapped[str] = mapped_column(String(40))
    branch: Mapped[str] = mapped_column(String(255), unique=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("coord_projects.id"))
    goal: Mapped[str] = mapped_column(Text)
    acceptance: Mapped[list] = mapped_column(JSON)
    # queued · working (an Autobot has the folder) · open (Optimus has it, unpublished) · reviewing · publishing
    # · published · no_changes · failed · blocked
    status: Mapped[str] = mapped_column(String(24), default="queued")
    task_ids: Mapped[list] = mapped_column(JSON, default=list)
    published_task: Mapped[str | None] = mapped_column(String(32))
    head_commit: Mapped[str | None] = mapped_column(String(40))
    pending_commit: Mapped[str | None] = mapped_column(String(40))
    pr_number: Mapped[int | None] = mapped_column()
    pr_url: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[str] = mapped_column(Text, default="")
    room_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=datetime.utcnow, onupdate=datetime.utcnow)


class CodingGate(Base):
    """What one commit of a job has to pass: a second opinion Optimus asked for, or CI."""
    __tablename__ = "coding_gates"
    __table_args__ = (UniqueConstraint("job_id", "kind", "commit"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("coding_jobs.id"), index=True)
    # review · ci
    kind: Mapped[str] = mapped_column(String(16))
    commit: Mapped[str] = mapped_column(String(40))
    # review: running, passed, failed, inconclusive
    # ci: pending, passed, failed, none, conflict, expired, superseded
    status: Mapped[str] = mapped_column(String(16))
    task_id: Mapped[str | None] = mapped_column(String(32))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    # True once Optimus was told, or when there is nothing to tell.
    reported: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    finished_at: Mapped[datetime | None] = mapped_column()
