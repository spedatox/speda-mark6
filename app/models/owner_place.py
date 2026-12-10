# SPDX-License-Identifier: AGPL-3.0-or-later
"""
The owner's own places: home, dorm, university, a gym, a parent's house.

A device geocoder can only name the district a fix falls in ("Çalışkanlar,
Bursa"). That is true and useless: the owner does not live in a district, they
live in a dorm that happens to sit there. These rows are what turn a coordinate
into "you're at the dorm" — and what let "take me home" route to the right door
instead of to whatever Places thinks the word "home" means.

Single-owner deployment, so rows are keyed by user for correctness, not tenancy.
"""

from datetime import datetime

from sqlalchemy import DateTime, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class OwnerPlace(Base):
    __tablename__ = "owner_places"
    __table_args__ = (UniqueConstraint("user_id", "name_key", name="uq_owner_places_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    # As the owner says it ("Yurt", "Uludağ Üniversitesi", "Ev — Bursa").
    name: Mapped[str] = mapped_column(String(80))
    # Folded form of name; the identity a tool argument is matched against.
    name_key: Mapped[str] = mapped_column(String(80))
    # What the place IS to the owner, in their words ("home", "dorm room",
    # "university campus", "family home in Bursa"). Free text, read by the model.
    kind: Mapped[str] = mapped_column(String(80), default="")
    note: Mapped[str] = mapped_column(String(300), default="")
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    # How far from the point still counts as "at" the place. A dorm is a
    # building; a campus is a square kilometre.
    radius_m: Mapped[int] = mapped_column(Integer, default=150)
    address: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
