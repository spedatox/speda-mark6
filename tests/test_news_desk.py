import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.models.news_desk import NewsEdition, NewsTopicItem
from app.models.news_item import NewsItem
from app.models.news_watch import NewsWatch
from app.news import desk
from app.routers.news import router


@pytest.fixture
async def news(tmp_path, monkeypatch):
    """A database, a scripted model and the API over both."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'desk.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(desk, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(desk, "edition_desk", desk.EditionDesk())
    monkeypatch.setattr(desk.settings, "agent_language", "tr")
    asked, answers, told = [], [], []

    async def ask(client, **kwargs):
        asked.append(kwargs)
        return answers.pop(0)

    async def flash(app, *, keyword, item):
        told.append((keyword, item.title))
    monkeypatch.setattr(desk, "ask_json", ask)
    monkeypatch.setattr(desk.escalate, "fire_news_flash", flash)
    app = FastAPI()
    app.state.llm_client = object()
    app.include_router(router)

    async def db():
        async with sessions() as session:
            yield session
    app.dependency_overrides[get_db] = db
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        yield SimpleNamespace(app=app, db=sessions, http=client, asked=asked, answers=answers, told=told)
    await engine.dispose()


async def store(news, title, *, outlet="NTV", also=(), hours=1, summary="", category="gundem"):
    async with news.db() as db:
        at = datetime.utcnow() - timedelta(hours=hours)
        item = NewsItem(url=f"https://{outlet}.test/{abs(hash((title, outlet)))}", title=title, title_hash=title[:60],
                        outlet=outlet, category=category, summary=summary, published_at=at, fetched_at=at,
                        also_in=json.dumps(list(also)))
        db.add(item)
        await db.commit()
        return item.id


def words(n, ids, **extra):
    return {"n": n, "take": f"Take {n}", "sub": "", "headline": f"Headline {n}", "subject": f"Subject {n}",
            "section": "Siber", "say": "Say", "facts": [{"text": "A fact", "ids": ids}],
            "developments": [{"id": i, "text": f"Step {i}"} for i in ids], **extra}


async def write(news):
    return await desk.write_edition(object(), "2026-12-27", "tr")


async def test_a_front_page_only_cites_outlets_that_ran_the_story(news):
    first = await store(news, "Raid", outlet="NTV", also=["Star"], hours=5, summary='<img src="x"/><p>Two &amp; more</p>')
    second = await store(news, "Raid, records seized", outlet="Hürriyet", hours=2)
    other = await store(news, "Unrelated", outlet="Sabah")
    await store(news, "Last week", hours=24 * 7)
    news.answers += [
        {"stories": [{"ids": [second, first, 999]}, {"ids": [first]}, {"ids": [other]}]},
        {"stories": [words(0, [first, second], facts=[{"text": "Known", "ids": [second]}, {"text": "Borrowed", "ids": [other]}]),
                     {"n": 1, "take": "No commentary"}]}]
    assert await write(news)
    assert "Last week" not in news.asked[0]["payload"]
    assert news.asked[1]["payload"]["stories"][0]["reports"][1]["text"] == "Two & more"
    view = (await news.http.get("/news/desk")).json()
    assert view["edition"]["headline_count"] == 3
    [story] = view["edition"]["stories"]                       # the half-written second story is dropped
    assert [s["outlet"] for s in story["sources"]] == ["Hürriyet", "NTV", "Star"]
    assert [bool(s["url"]) for s in story["sources"]] == [True, True, False]
    assert story["facts"] == [{"text": "Known", "outlets": ["Hürriyet"]}]
    assert [s["text"] for s in story["developments"]] == [f"Step {first}", f"Step {second}"]


async def test_following_and_muting_a_story(news):
    item = await store(news, "Quake")
    news.answers += [{"stories": [{"ids": [item]}]}, {"stories": [words(0, [item])]}]
    edition = await write(news)
    story = {"edition_id": edition.id, "story_id": 0}
    topic = (await news.http.post("/news/topics", json=story)).json()
    view = (await news.http.get("/news/desk")).json()
    assert view["topics"] == [{"id": topic["id"], "name": "Subject 0", "new": 0}]
    assert view["edition"]["stories"][0]["topic_id"] == topic["id"] and not view["edition"]["stories"][0]["muted"]
    assert [i["note"] for i in (await news.http.get(f"/news/topics/{topic['id']}")).json()["items"]] == [f"Step {item}"]

    await news.http.post("/news/topics", json={**story, "muted": True})
    view = (await news.http.get("/news/desk")).json()
    assert view["topics"] == [] and view["muted"][0]["name"] == "Subject 0" and view["edition"]["stories"][0]["muted"]
    news.answers += [{"stories": []}]
    assert await write(news) is None                            # nothing chosen leaves the old page in place
    assert "Subject 0" in news.asked[-1]["payload"]
    await news.http.delete(f"/news/topics/{topic['id']}")
    assert (await news.http.get("/news/desk")).json()["muted"] == []
    assert (await news.http.get(f"/news/topics/{topic['id']}")).status_code == 404
    assert (await news.http.post("/news/topics", json={"edition_id": edition.id, "story_id": 9})).status_code == 404


async def test_followed_topics_match_by_meaning_and_survive_an_outage(news):
    await store(news, "Before following")
    topic = (await news.http.post("/news/topics", json={"name": "Van depremi"})).json()["id"]
    assert await desk.follow_topics(news.app) == 0 and news.asked == []     # nothing new, nothing asked
    declared = await store(news, "Muradiye afet bölgesi")
    comment = await store(news, "Uzman yorumu")
    news.answers += [None]
    assert await desk.follow_topics(news.app) == 0
    news.answers += [{"matches": [{"headline": declared, "topic": topic, "note": "Afet bölgesi", "changed": True},
                                  {"headline": comment, "topic": topic, "note": "Yorum", "changed": False},
                                  {"headline": 999, "topic": topic}]}]
    assert await desk.follow_topics(news.app) == 2
    assert {h["title"] for h in news.asked[-1]["payload"]["headlines"]} == {"Muradiye afet bölgesi", "Uzman yorumu"}
    assert news.told == [("Van depremi", "Muradiye afet bölgesi")]
    assert (await news.http.get("/news/desk")).json()["topics"][0]["new"] == 1
    await news.http.post(f"/news/topics/{topic}/seen")
    assert (await news.http.get("/news/desk")).json()["topics"][0]["new"] == 0

    again = await store(news, "Yeni karar")                     # inside the cooldown: on the desk, no second push
    news.answers += [{"matches": [{"headline": again, "topic": topic, "note": "Karar", "changed": True}]}]
    assert await desk.follow_topics(news.app) == 1
    assert len(news.told) == 1 and (await news.http.get("/news/desk")).json()["topics"][0]["new"] == 1


async def test_the_page_is_written_once_each_morning(news, monkeypatch):
    item = await store(news, "Quake")
    clock = [datetime(2026, 12, 27, 6, 0)]
    monkeypatch.setattr(desk, "_local_now", lambda: clock[0])
    assert not await desk.ensure_edition(news.app)
    clock[0] = datetime(2026, 12, 27, 6, 40)
    news.answers += [None]
    assert await desk.ensure_edition(news.app)
    await desk.edition_desk.task
    assert (await news.http.get("/news/desk")).json()["failed"]
    assert not await desk.ensure_edition(news.app)              # waits before trying again
    desk.edition_desk.failed_at -= timedelta(hours=1)
    news.answers += [{"stories": [{"ids": [item]}]}, {"stories": [words(0, [item])]}]
    assert await desk.ensure_edition(news.app)
    await desk.edition_desk.task
    assert not await desk.ensure_edition(news.app)
    monkeypatch.setattr(desk.settings, "agent_language", "en")  # another language is another page
    news.answers += [{"stories": [{"ids": [item]}]}, {"stories": [words(0, [item])]}]
    assert await desk.ensure_edition(news.app)
    await desk.edition_desk.task
    async with news.db() as db:
        assert len((await db.execute(select(NewsEdition))).scalars().all()) == 2


async def test_older_headlines_come_in_pages(news):
    ids = [await store(news, f"Story {n}") for n in range(5)]
    page = (await news.http.get("/news/items", params={"limit": 2, "since_hours": 48})).json()
    assert [r["id"] for r in page] == ids[:2:-1]
    page = (await news.http.get("/news/items", params={"limit": 9, "before_id": page[-1]["id"], "since_hours": 48})).json()
    assert [r["id"] for r in page] == ids[2::-1]


async def test_headlines_filter_by_topic_and_front_pages_count_as_general(news):
    kinds = ["security", "anasayfa", "gundem", "", "ekonomi"]
    ids = [await store(news, f"Story {k}", category=k) for k in kinds]

    async def only(category):
        rows = (await news.http.get("/news/items", params={"category": category})).json()
        return {r["id"] for r in rows}
    assert await only("security") == {ids[0]}
    assert await only("gundem") == set(ids[1:4])


async def test_chat_can_follow_and_mute(news, monkeypatch):
    from app.skills import news as skills
    monkeypatch.setattr(skills, "AsyncSessionLocal", news.db)
    skill, context = skills.NewsWatchSkill(), SimpleNamespace(agent_id="friday")
    await skill.execute({"action": "add", "keyword": "Bursa hızlı treni"}, context)
    await skill.execute({"action": "mute", "keyword": "Futbol"}, context)
    listed = await skill.execute({"action": "list"}, context)
    assert "'Bursa hızlı treni' (followed" in listed and "'Futbol' (muted)" in listed
    await skill.execute({"action": "remove", "keyword": "bursa hizli treni"}, context)
    async with news.db() as db:
        assert [w.keyword for w in (await db.execute(select(NewsWatch).where(NewsWatch.active.is_(True)))).scalars()] == ["Futbol"]
        assert (await db.execute(select(NewsTopicItem))).scalars().all() == []
