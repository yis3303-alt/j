import asyncio
import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import main, notifications, providers, service
from app.config import settings
from app.db import Base
from app.models import NewsItem, WeChatDelivery


@pytest.fixture
def sessions(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    for module in (main, notifications, service):
        monkeypatch.setattr(module, "SessionLocal", factory)
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(settings, "wechat_webhook", "https://bot.test/send?key=mock-secret")
    monkeypatch.setattr(settings, "openai_api_key", "")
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
