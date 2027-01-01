import httpx
import pytest

from app.news.collector import _collect


@pytest.mark.parametrize("failure", [httpx.ConnectTimeout, httpx.ReadError, httpx.ReadTimeout, httpx.RemoteProtocolError])
async def test_feed_retries_transient_transport_failures_but_rejects_html(failure):
    attempts = []

    def publisher(request):
        attempts.append(request.url.path)
        if request.url.path == "/directory":
            return httpx.Response(200, text="<html>RSS directory</html>")
        if attempts.count("/feed") == 1:
            raise failure("temporary transport failure", request=request)
        return httpx.Response(200, text="""<rss version="2.0"><channel><title>News</title>
            <item><title>Verified headline</title><link>https://example.test/story</link>
            <pubDate>Fri, 01 Jan 2027 12:00:00 GMT</pubDate></item>
            </channel></rss>""")

    async with httpx.AsyncClient(transport=httpx.MockTransport(publisher)) as client:
        items = await _collect(client, [("Publisher", "world", "https://example.test/feed")])
        assert [row["title"] for row in items] == ["Verified headline"]
        assert items[0]["published_at"].year in (2026, 2027)
        assert await _collect(client, [("Publisher", "world", "https://example.test/directory")]) == []
    assert attempts == ["/feed", "/feed", "/directory"]


async def test_a_folded_headline_is_not_judged_again(tmp_path, monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.models.news_watch import NewsWatch
    from app.news import collector, desk

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'news.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: [t.create(c) for t in (collector.NewsItem.__table__, NewsWatch.__table__)])
    for module in (collector, desk):
        monkeypatch.setattr(module, "AsyncSessionLocal", async_sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(collector, "enabled_feeds", lambda: [("A", "world", "a"), ("B", "world", "b")])
    monkeypatch.setattr(collector, "_folded", {})

    async def collect(client, feeds):
        return [{"outlet": outlet, "category": category, "url": f"https://{url}.test/1", "title": f"Story by {outlet}",
                 "summary": "", "published_at": None} for outlet, category, url in feeds]
    judged = []

    async def same(app, db, candidates):
        judged.append([c["outlet"] for c in candidates])
        return {1: ("candidate", 0)} if len(candidates) == 2 else {}
    monkeypatch.setattr(collector, "_collect", collect)
    monkeypatch.setattr(collector, "_same_stories", same)
    assert [(await collector.poll_all())["new"] for _ in range(2)] == [1, 0]
    assert judged == [["A", "B"], []]
    await engine.dispose()


async def test_a_retried_poll_joins_the_running_one(monkeypatch):
    import asyncio
    from app.news import collector
    runs, release = [], asyncio.Event()

    async def poll(app, *, prune):
        runs.append(prune)
        await release.wait()
        return {"enabled": True, "run": len(runs)}
    monkeypatch.setattr(collector, "_poll", poll)
    monkeypatch.setattr(collector, "_polling", None)
    first = asyncio.create_task(collector.poll_all())
    await asyncio.sleep(0)
    retry = asyncio.create_task(collector.poll_all())
    await asyncio.sleep(0)
    first.cancel()   # the caller gave up; its poll carries on
    await asyncio.sleep(0)
    release.set()
    assert (await retry)["run"] == 1 and first.cancelled()
    assert (await collector.poll_all())["run"] == 2   # the next cycle polls again
