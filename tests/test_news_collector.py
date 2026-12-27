import httpx
import pytest

from app.news.collector import _fetch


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
            <item><title>Verified headline</title><link>https://example.test/story</link></item>
            </channel></rss>""")

    async with httpx.AsyncClient(transport=httpx.MockTransport(publisher)) as client:
        items = await _fetch(client, "Publisher", "world", "https://example.test/feed")
        assert [row["title"] for row in items] == ["Verified headline"]
        assert await _fetch(client, "Publisher", "world", "https://example.test/directory") == []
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

    async def fetch(client, outlet, category, url):
        return [{"outlet": outlet, "category": category, "url": f"https://{url}.test/1", "title": f"Story by {outlet}",
                 "summary": "", "published_at": None}]
    judged = []

    async def same(app, db, candidates):
        judged.append([c["outlet"] for c in candidates])
        return {1: ("candidate", 0)} if len(candidates) == 2 else {}
    monkeypatch.setattr(collector, "_fetch", fetch)
    monkeypatch.setattr(collector, "_same_stories", same)
    assert [(await collector.poll_all())["new"] for _ in range(2)] == [1, 0]
    assert judged == [["A", "B"], []]
    await engine.dispose()
