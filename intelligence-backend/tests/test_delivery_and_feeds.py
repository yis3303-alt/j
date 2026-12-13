import asyncio
import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import main, notifications, providers, reader_monitor, service
from app.config import settings
from app.db import Base
from app.models import NewsItem, ReaderStatus, WeChatDelivery


@pytest.fixture
def sessions(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    for module in (main, notifications, service, reader_monitor):
        monkeypatch.setattr(module, "SessionLocal", factory)
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(settings, "wechat_webhook", "https://bot.test/send?key=mock-secret")
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "ai_provider", "openai")
    monkeypatch.setattr(settings, "rss_bloomberg", "https://example.org/feed")
    monkeypatch.setattr(settings, "feed_collection_sources", "bloomberg")
    monkeypatch.setattr(settings, "feed_reader_sources", "")
    monkeypatch.setattr(settings, "feed_ai_sources", "")
    monkeypatch.setattr(settings, "feed_mcp_sources", "")
    monkeypatch.setattr(settings, "feed_wechat_sources", "bloomberg")
    try:
        yield factory
    finally:
        engine.dispose()


def news(key, entitlement="metadata_only", **values):
    return NewsItem(
        publisher="Bloomberg", source_id=key, title=key, url="", entitlement=entitlement, **values
    )


def test_demo_preserves_live_alerts_and_live_worker_ignores_simulated_alerts(sessions, monkeypatch):
    send = AsyncMock(return_value="")
    monkeypatch.setattr(notifications, "send_wechat", send)
    with sessions.begin() as db:
        live, demo = news("live"), news("demo", "simulated")
        db.add_all([live, demo])
        db.flush()
        failed = WeChatDelivery(
            kind="alert", news_id=live.id, content="live", state="failed", attempts=notifications.MAX_ATTEMPTS
        )
        simulated = WeChatDelivery(kind="alert", news_id=demo.id, content="demo")
        db.add_all([failed, simulated])
        db.flush()
        live_id, demo_id = failed.id, simulated.id

    with pytest.raises(HTTPException) as status:
        main.wechat_status(live_id)
    assert status.value.status_code == 404
    with pytest.raises(HTTPException) as retry:
        asyncio.run(main.wechat_retry(live_id))
    assert retry.value.status_code == 404
    asyncio.run(notifications.process_deliveries())
    send.assert_not_awaited()
    monkeypatch.setattr(settings, "demo_mode", False)
    assert main.wechat_status(live_id)["state"] == "failed"
    assert asyncio.run(main.wechat_retry(live_id))["state"] == "sent"
    asyncio.run(notifications.process_deliveries())
    send.assert_awaited_once_with("live")
    with sessions() as db:
        assert db.get(WeChatDelivery, demo_id).attempts == 0


def test_invalid_webhook_is_redacted_and_does_not_stall_queue(sessions, monkeypatch):
    monkeypatch.setattr(settings, "wechat_webhook", "https://bot.test:invalid/send?key=mock-secret")
    with sessions.begin() as db:
        db.add_all(WeChatDelivery(kind="test", content="test") for _ in range(2))
    asyncio.run(notifications.process_deliveries())
    with sessions() as db:
        rows = db.scalars(select(WeChatDelivery)).all()
        assert len(rows) == 2
        for row in rows:
            assert (row.state, row.attempts) == ("pending", 1)
            assert row.error and "mock-secret" not in row.error


def test_parallel_workers_claim_each_delivery_once(sessions, monkeypatch):
    async def send(content):
        await asyncio.sleep(0)
        return ""

    mock = AsyncMock(side_effect=send)
    monkeypatch.setattr(notifications, "send_wechat", mock)
    with sessions.begin() as db:
        db.add(WeChatDelivery(kind="test", content="test"))

    async def run():
        await asyncio.gather(notifications.process_deliveries(), notifications.process_deliveries())

    asyncio.run(run())
    mock.assert_awaited_once_with("test")


def test_retries_respect_deadlines_and_require_manual_restart_after_exhaustion(sessions, monkeypatch):
    now = datetime(2026, 1, 1)
    monkeypatch.setattr(notifications, "utc_now", lambda: now)
    monkeypatch.setattr(main, "utc_now", lambda: now)
    send = AsyncMock(side_effect=["timeout", "timeout", "timeout", ""])
    monkeypatch.setattr(notifications, "send_wechat", send)
    with sessions.begin() as db:
        row = WeChatDelivery(kind="test", content="test", next_attempt_at=now)
        db.add(row)
        db.flush()
        delivery_id = row.id

    for seconds, attempts in [(0, 1), (4, 1), (1, 2), (29, 2), (1, 3), (60, 3)]:
        now += timedelta(seconds=seconds)
        asyncio.run(notifications.process_deliveries())
        assert send.await_count == attempts
        assert main.wechat_status(delivery_id)["state"] == ("failed" if attempts == 3 else "pending")

    assert asyncio.run(main.wechat_retry(delivery_id))["state"] == "sent"
    with pytest.raises(HTTPException) as retry:
        asyncio.run(main.wechat_retry(delivery_id))
    assert retry.value.status_code == 409
    assert send.await_count == 4


def test_expired_final_attempt_is_recovered_only_in_the_correct_mode(sessions, monkeypatch):
    send = AsyncMock(return_value="")
    monkeypatch.setattr(notifications, "send_wechat", send)
    with sessions.begin() as db:
        live = news("live")
        db.add(live)
        db.flush()
        alert = WeChatDelivery(
            kind="alert",
            news_id=live.id,
            content="alert",
            state="sending",
            attempts=notifications.MAX_ATTEMPTS,
            next_attempt_at=datetime(2020, 1, 1),
        )
        db.add(alert)
        db.flush()
        delivery_id = alert.id

    asyncio.run(notifications.process_deliveries())
    with sessions() as db:
        assert db.get(WeChatDelivery, delivery_id).state == "sending"
    monkeypatch.setattr(settings, "demo_mode", False)
    asyncio.run(notifications.process_deliveries())
    assert main.wechat_status(delivery_id)["state"] == "failed"
    send.assert_not_awaited()


def test_collect_uses_only_configured_urls_and_keeps_secrets_out_of_logs(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "feed_collection_sources", "medium,nyt,bloomberg")
    for _, field in providers.PUBLISHERS.values():
        monkeypatch.setattr(settings, field, "")
    monkeypatch.setattr(settings, "rss_medium", "https://feed.test:bad/feed")
    monkeypatch.setattr(settings, "rss_nyt", "https://feed.test/redirect")
    monkeypatch.setattr(settings, "rss_bloomberg", "https://feed.test/feed?token=mock-secret")
    monkeypatch.setattr(settings, "wechat_webhook", "https://bot.test/send?key=mock-secret")
    requests = []

    def handle(request):
        requests.append(request.url.path)
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"Location": "https://unconfigured.test/other"})
        if request.url.path == "/send":
            return httpx.Response(200, json={"errcode": 0})
        return httpx.Response(
            200,
            content=b"""<rss version="2.0"><channel>
            <item><title>Test</title><link>https://news.test/story</link></item>
            </channel></rss>""",
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw)
    )
    items = asyncio.run(providers.collect_all())
    assert [(item["publisher"], item["entitlement"]) for item in items] == [("Bloomberg", "metadata_only")]
    assert asyncio.run(notifications.send_wechat("test")) == ""
    assert requests == ["/redirect", "/feed", "/send"]
    assert "mock-secret" not in caplog.text


def test_min_impact_is_applied_before_limiting_the_results(sessions):
    now = datetime.now(UTC)
    with sessions.begin() as db:
        db.add_all(
            [
                news("live", impact_score=90, published_at=now),
                news("digest", "simulated", impact_score=35, published_at=now),
                news("important", "simulated", impact_score=60, published_at=now - timedelta(days=1)),
            ]
        )
    assert service.list_news(limit=1)[0]["title"] == "digest"
    assert service.list_news(limit=1, min_impact=60)[0]["title"] == "important"


def test_alert_content_cannot_inject_mentions_or_markdown():
    row = news("Emergency\n# @all [click](https://x.invalid)", summary_zh="<@all>", impact_score=90)
    row.url = "https://example.org/a)b"
    text = notifications.alert_content(row)
    assert "@all" not in text and "[click]" not in text
    assert text.count("](") == 1 and text.endswith("(https://example.org/a%29b)")
    row.url = "javascript:alert(1)"
    assert "javascript" not in notifications.alert_content(row)


def test_reader_refresh_keeps_counts_only_and_respects_interval(sessions, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "feed_collection_sources", "")
    monkeypatch.setattr(settings, "feed_reader_sources", "bloomberg")
    calls = []

    def handle(request):
        calls.append(request)
        if len(calls) == 2:
            assert request.headers["If-None-Match"] == '"reader"'
            return httpx.Response(304)
        return httpx.Response(
            200,
            headers={"ETag": '"reader"'},
            content=b"""<rss version="2.0">
            <channel><item><title>Private headline</title><link>https://example.org/story</link>
            </item></channel></rss>""",
        )

    monkeypatch.setattr(
        providers,
        "outbound_client",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handle), **kw),
    )
    validators = {}
    for _ in range(2):
        asyncio.run(reader_monitor.refresh_readers(validators))
    assert len(calls) == 1
    with sessions.begin() as db:
        row = db.get(ReaderStatus, "bloomberg")
        assert (row.item_count, row.state) == (1, "ok")
        row.checked_at -= timedelta(minutes=20)
    asyncio.run(reader_monitor.refresh_readers(validators))
    assert len(calls) == 2
    report = service.status(mcp_only=True)
    source = next(p for p in report["providers"] if p["key"] == "bloomberg")
    assert source["item_count"] == 1 and source["reader_refresh"] and not source["enabled"]
    assert "Private headline" not in str(report) and "example.org" not in str(report)
    assert not service.list_news() and not service.list_news(mcp_only=True)
    with sessions() as db:
        assert db.scalar(select(NewsItem)) is None and db.scalar(select(WeChatDelivery)) is None


def test_reader_restart_just_before_due_waits_one_local_tick(sessions, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "feed_collection_sources", "")
    monkeypatch.setattr(settings, "feed_reader_sources", "bloomberg")
    read = AsyncMock(return_value=None)
    monkeypatch.setattr(reader_monitor, "read_feed", read)
    tick = reader_monitor.READER_RECHECK_SECONDS
    assert 0 < tick <= 30
    with sessions.begin() as db:
        last = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=900 - tick // 2)
        db.add(ReaderStatus(source="bloomberg", checked_at=last, state="ok", item_count=4))
    asyncio.run(reader_monitor.refresh_readers({}))
    read.assert_not_awaited()
    with sessions.begin() as db:
        db.get(ReaderStatus, "bloomberg").checked_at -= timedelta(seconds=tick)
    asyncio.run(reader_monitor.refresh_readers({}))
    asyncio.run(reader_monitor.refresh_readers({}))
    read.assert_awaited_once()


def test_mcp_and_wechat_recheck_rights_on_preexisting_records(sessions, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "feed_wechat_sources", "")
    with sessions.begin() as db:
        item = news("old")
        db.add(item)
        db.flush()
        db.add(WeChatDelivery(kind="alert", news_id=item.id, content="old queued alert"))
    send = AsyncMock(return_value="")
    monkeypatch.setattr(notifications, "send_wechat", send)
    assert service.list_news() and not service.list_news(mcp_only=True)
    assert service.status(mcp_only=True)["news_count"] == 0
    monkeypatch.setattr(settings, "feed_mcp_sources", "bloomberg")
    assert service.list_news(mcp_only=True)
    asyncio.run(notifications.process_deliveries())
    send.assert_not_awaited()
    monkeypatch.setattr(settings, "feed_collection_sources", "")
    monkeypatch.setattr(settings, "feed_wechat_sources", "bloomberg")
    assert not service.list_news() and not service.list_news(mcp_only=True)
    asyncio.run(notifications.process_deliveries())
    send.assert_not_awaited()


def test_collection_alone_never_grants_ai_or_alerts(sessions, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "feed_wechat_sources", "")
    monkeypatch.setattr(settings, "gemini_api_key", "mock")
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(
        service,
        "collect_all",
        AsyncMock(
            return_value=[
                {
                    "publisher": "Bloomberg",
                    "source_id": "id1",
                    "title": "Emergency test",
                    "entitlement": "metadata_only",
                    "url": "https://example.org/sample",
                }
            ]
        ),
    )
    enrich = AsyncMock(wraps=service.enrich)
    monkeypatch.setattr(service, "enrich", enrich)
    monkeypatch.setattr(notifications, "send_wechat", AsyncMock(return_value=""))
    assert asyncio.run(service.collect_once())["inserted"] == 1
    assert enrich.await_args.kwargs == {"allow_ai": False}
    assert service.list_news()[0]["alert_level"] == "breaking"
    assert not service.list_news(mcp_only=True)
    with sessions() as db:
        assert db.scalar(select(WeChatDelivery)) is None
