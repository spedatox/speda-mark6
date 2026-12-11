"""Optimus's office: one persistent folder per repository, and the background rounds that work in it."""
from datetime import datetime
from sqlalchemy import ForeignKey, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


class OfficeProject(Base):
    """A repository's desk in the office: its folder, what it is, and which commit the folder holds."""
    __tablename__ = "office_projects"
    __table_args__ = (UniqueConstraint("user_id", "repository"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    repository: Mapped[str] = mapped_column(String(201))
    project_id: Mapped[str] = mapped_column(ForeignKey("coord_projects.id"))
    # Optimus's own repository: he publishes straight to its default branch.
    mine: Mapped[bool] = mapped_column(default=False)
    default_branch: Mapped[str] = mapped_column(String(255), default="main")
    summary: Mapped[str] = mapped_column(Text, default="")
    # Free-form notes Optimus keeps: stack, setup, check, conventions, next ideas.
    notes: Mapped[dict] = mapped_column(JSON, default=dict)
    # The job whose line the folder follows, and the commit its tracked files started from.
    folder_job: Mapped[str | None] = mapped_column(String(32))
    folder_commit: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=datetime.utcnow, onupdate=datetime.utcnow)


class OfficeRound(Base):
    """One background worker round: its own run, so it outlives the chat that asked for it."""
    __tablename__ = "office_rounds"
    task_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(32), index=True)
    run_id: Mapped[str] = mapped_column(String(32))
    room_id: Mapped[str] = mapped_column(String(32))
    number: Mapped[int] = mapped_column(default=1)
    # running · finished · interrupted
    status: Mapped[str] = mapped_column(String(16), default="running")
    # True once Optimus has been told how the round ended.
    reported: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    finished_at: Mapped[datetime | None] = mapped_column()
