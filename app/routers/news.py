# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
News desk router: the n8n poll entrypoint and what the news desk in both clients
reads and writes. The collector (app/news/collector.py) owns fetching and the
desk (app/news/desk.py) owns the front page and followed topics. POST /news/poll
is the ONLY place the news system is driven by a clock, and that clock is n8n.
"""

import json
import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.news_desk import NewsEdition
from app.models.news_item import NewsItem
from app.models.news_watch import NewsWatch
from app.news import collector, desk
from app.news.feeds import GENERAL
from app.services.n8n import validate_n8n_secret

logger = logging.getLogger(__name__)
router = APIRouter(tags=["news"])


class PollRequest(BaseModel):
    prune: bool = True


class TopicCreate(BaseModel):
    """Follow or mute a topic, either by name or straight from a front-page story."""
    name: str = Field("", max_length=120)
    muted: bool = False
    edition_id: int | None = None
    story_id: int | None = None


@router.post("/news/poll")
async def news_poll(request: Request, body: PollRequest | None = None):
    """Run one Tier-1 collection cycle. Called by n8n on a schedule; requires both
    X-API-Key (middleware) and X-N8N-Secret (this handler), exactly like /trigger.
    Returns poll stats: feeds hit, items fetched, new stored, matches to followed
    topics. Also starts the morning's front page when it is due."""
    validate_n8n_secret(request)
    prune = body.prune if body is not None else True
    stats = await collector.poll_all(request.app, prune=prune)
    if stats["enabled"]:
        stats["edition_started"] = await desk.ensure_edition(request.app)
    return stats


@router.get("/news/desk")
async def news_desk(db: AsyncSession = Depends(get_db)):
    """The latest front page, the followed topics with their unread counts, and the muted ones."""
    return await desk.desk_view(db)


@router.post("/news/edition")
async def write_edition(request: Request):
    """Write today's front page now, at the owner's request."""
    if desk.edition_desk.writing:
        return {"writing": True}
    if not desk.edition_desk.start(getattr(request.app.state, "llm_client", None)):
        raise HTTPException(503, "No model is configured")
    return {"writing": True}


@router.get("/news/items")
async def news_items(
    since_hours: int = 24,
    flagged: bool = False,
    category: str | None = None,
    limit: int = 50,
    before_id: int | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Recent stored headlines (newest first) — for the UI and debugging. The
    news_headlines skill is the model-facing equivalent."""
    cutoff = datetime.utcnow() - timedelta(hours=max(1, since_hours))
    stmt = (
        select(NewsItem)
        .where(NewsItem.fetched_at >= cutoff)
        .order_by(NewsItem.id.desc())
        .limit(min(max(limit, 1), 200))
    )
    if before_id is not None:
        stmt = stmt.where(NewsItem.id < before_id)
    if flagged:
        stmt = stmt.where(NewsItem.flagged.is_(True))
    if category:
        stmt = stmt.where(NewsItem.category.in_(GENERAL if category == "gundem" else (category,)))
    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": r.id, "title": r.title, "url": r.url, "outlet": r.outlet,
            "category": r.category, "summary": r.summary,
            "flagged": r.flagged, "flagged_keyword": r.flagged_keyword,
            "also_in": r.also_in, "fetched_at": r.fetched_at.isoformat(),
            "at": desk._iso(desk._when(r)),
        }
        for r in rows
    ]


async def _topic(topic_id: int, db: AsyncSession) -> NewsWatch:
    watch = await db.get(NewsWatch, topic_id)
    if watch is None or not watch.active:
        raise HTTPException(404, "Topic not found")
    return watch


@router.post("/news/topics")
async def add_topic(body: TopicCreate, db: AsyncSession = Depends(get_db)):
    """Follow or mute a topic. Repeating it, or switching between the two, is safe."""
    name, story = body.name.strip(), None
    if body.edition_id is not None and body.story_id is not None:
        edition = await db.get(NewsEdition, body.edition_id)
        stories = json.loads(edition.stories) if edition else []
        if not 0 <= body.story_id < len(stories):
            raise HTTPException(404, "Story not found")
        story = stories[body.story_id]
        name = story["subject"]
    if not name:
        raise HTTPException(422, "A topic name is required")
    watch = await desk.set_topic(db, name, muted=body.muted, context=story["headline"] if story else "", story=story)
    return {"id": watch.id, "name": watch.keyword, "muted": watch.muted}


@router.get("/news/topics/{topic_id}")
async def read_topic(topic_id: int, db: AsyncSession = Depends(get_db)):
    """A followed topic's reports, newest first."""
    return await desk.topic_view(db, await _topic(topic_id, db))


@router.post("/news/topics/{topic_id}/seen")
async def topic_seen(topic_id: int, db: AsyncSession = Depends(get_db)):
    watch = await _topic(topic_id, db)
    watch.seen_at = datetime.utcnow()
    await db.commit()
    return {"ok": True}


@router.delete("/news/topics/{topic_id}")
async def remove_topic(topic_id: int, db: AsyncSession = Depends(get_db)):
    """Stop following, or stop muting, a topic."""
    watch = await _topic(topic_id, db)
    watch.active = False
    await db.commit()
    return {"ok": True}
