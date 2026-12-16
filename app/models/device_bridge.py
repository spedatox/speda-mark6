"""SPEDA Go device bridge: enrolled phone executors and the commands sent to them.

The suspension state itself (receipts, bindings, waiters, completion inbox)
stays in `operation_wait`. These rows only record which phone may execute, what
it declared it can do, and each command's delivery and claim.
"""
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class DeviceEnrollment(Base):
    """One phone key. Re-enrolling makes a new row and a new executor identity."""

    __tablename__ = 'device_enrollments'
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    # The push registration's device_id (`devices.device_id`), which carries the FCM identity.
    device_id: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(120), default='')
    # Base64 DER SubjectPublicKeyInfo of a non-exportable Android Keystore P-256 key.
    public_key: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    manifest: Mapped[dict] = mapped_column(JSON, default=dict)
    manifest_version: Mapped[int] = mapped_column(default=0)
    app_version: Mapped[str] = mapped_column(String(64), default='')
    enrolled_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    last_seen: Mapped[datetime] = mapped_column(default=datetime.utcnow)


class DeviceCommand(Base):
    """A tool call addressed to one enrollment. Claiming is the only path to execution."""

    __tablename__ = 'device_commands'
    __table_args__ = (UniqueConstraint('executor', 'operation_id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    executor: Mapped[str] = mapped_column(String(64))
    operation_id: Mapped[str] = mapped_column(String(32))
    enrollment_id: Mapped[str] = mapped_column(ForeignKey('device_enrollments.id'))
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    tool: Mapped[str] = mapped_column(String(64))
    arguments: Mapped[dict] = mapped_column(JSON)
    fingerprint: Mapped[str] = mapped_column(String(64))
    # queued → claimed → finished; queued → expired | withdrawn (definitely not executed)
    status: Mapped[str] = mapped_column(String(16), default='queued')
    deadline: Mapped[float] = mapped_column()
    lease_until: Mapped[float] = mapped_column(default=0)
    wake: Mapped[str] = mapped_column(String(160), default='')
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    claimed_at: Mapped[datetime | None] = mapped_column(nullable=True)
