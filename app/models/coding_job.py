"""Optimus coding jobs: one repository change, its working branch and its pull request."""
from datetime import datetime
from sqlalchemy import ForeignKey, JSON, String, Text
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
    # queued · working · publishing · published · no_changes · failed · blocked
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
