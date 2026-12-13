import asyncio
import json
from io import BytesIO
from unittest.mock import AsyncMock

import feedparser
import pytest

from app import bloomberg_once as single

ENTRY = """<item><title>Example update</title><description>Public teaser</description>
<pubDate>Wed, 02 Dec 2020 13:00:00 GMT</pubDate>
<link>https://www.bloomberg.com/news/articles/2020-12-02/example?private=excluded</link>
<content:encoded>Private body</content:encoded></item>"""


def rss(items=ENTRY):
    return (
        '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
        f"<channel>{items}</channel></rss>"
    ).encode()


@pytest.fixture
def enabled(monkeypatch):
    for key in ("collection", "mcp", "ai", "wechat"):
        monkeypatch.setattr(single.settings, f"feed_{key}_sources", "bloomberg")
    monkeypatch.setattr(single.settings, "rss_bloomberg", single.MARKETS)
    monkeypatch.setattr(single.settings, "demo_mode", False)
    monkeypatch.setattr(single.settings, "mcp_bearer_token", "test-only")
    monkeypatch.setattr(single.settings, "wechat_webhook", "https://bot.test")
    monkeypatch.setattr(single, "read_feed", AsyncMock(return_value=feedparser.parse(BytesIO(rss()))))
    monkeypatch.setattr(single, "send_wechat", AsyncMock(return_value=""))
    monkeypatch.setattr(single, "enrich", AsyncMock(return_value={"title_zh": "测试", "summary_zh": "中文说明"}))


def test_newest_by_time_only_and_no_body_or_query_string():
    older = ENTRY.replace("Example update", "Earlier").replace("13:00", "11:00")
    result = single.latest(feedparser.parse(BytesIO(rss(older + ENTRY))))
    assert result["title"] == "Example update"
    assert result["public_summary"] == "Public teaser"
    assert "Private body" not in str(result) and "private=" not in str(result)


@pytest.mark.parametrize("entry", [
    ENTRY.replace("<description>Public teaser</description>", ""),
    ENTRY.replace("www.bloomberg.com", "www.bloomberg.com.example.com"),
    ENTRY.replace("Public teaser", "https://example.com"),
    ENTRY.replace("13:00:00 GMT", "invalid"),
])
def test_invalid_data_fails_closed(entry):
    with pytest.raises(ValueError):
        single.latest(feedparser.parse(BytesIO(rss(entry))))


@pytest.mark.parametrize("scope", ["collection", "mcp", "ai"])
def test_disallowed_operations_do_not_request_feed(monkeypatch, enabled, scope):
    monkeypatch.setattr(single.settings, f"feed_{scope}_sources", "")
    with pytest.raises(PermissionError):
        asyncio.run(single.prepare())
    single.read_feed.assert_not_called()
    single.enrich.assert_not_called()


async def query(directory, source=None):
    app = single.build_server(directory, source)
    assert [tool.name for tool in await app.list_tools()] == ["get_news_by_publisher"]
    name = "get_news_by_publisher"
    assert not await app.call_tool(name, {"publisher": "Reuters"})
    first = await app.call_tool(name, {"publisher": "Bloomberg"})
    second = await app.call_tool(name, {"publisher": "Bloomberg"})
    assert first == second
    return json.loads(first[0].text)


def test_read_only_query_and_separate_exact_delivery(enabled, tmp_path):
    record = asyncio.run(query(tmp_path))
    single.read_feed.assert_awaited_once_with("bloomberg")
    single.enrich.assert_awaited_once_with(
        {"title": "Example update", "entitlement": "metadata_only"}, public_summary="Public teaser"
    )
    single.send_wechat.assert_not_called()
    assert record["summary_zh"] == "中文说明"
    asyncio.run(single.send_once(tmp_path, record["reference"]))
    single.send_wechat.assert_awaited_once()
    message = single.send_wechat.await_args.args[0]
    assert "中文说明" in message and record["url"] in message
    assert "Private body" not in message and "private=" not in message
    assert not list(tmp_path.glob("*.json"))
    same = asyncio.run(query(tmp_path))
    with pytest.raises(FileExistsError):
        asyncio.run(single.send_once(tmp_path, same["reference"]))
    single.send_wechat.assert_awaited_once()


def test_local_export_and_tamper_protection(monkeypatch, enabled, tmp_path):
    path = tmp_path / "example.xml"
    path.write_bytes(rss())
    ref = asyncio.run(query(tmp_path, path))["reference"]
    single.read_feed.assert_not_called()
    monkeypatch.setattr(single.settings, "feed_wechat_sources", "")
    with pytest.raises(PermissionError):
        asyncio.run(single.send_once(tmp_path, ref))
    monkeypatch.setattr(single.settings, "feed_wechat_sources", "bloomberg")
    ticket = tmp_path / f"{ref}.json"
    saved = json.loads(ticket.read_text(encoding="utf-8"))
    saved["data"]["item"]["title_zh"] = "篡改"
    ticket.write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(ValueError):
        asyncio.run(single.send_once(tmp_path, ref))
    single.send_wechat.assert_not_called()


def test_expired_and_failed_sends_do_not_repeat(monkeypatch, enabled, tmp_path):
    ref = asyncio.run(query(tmp_path))["reference"]
    monkeypatch.setattr(single, "TTL", 0)
    with pytest.raises(ValueError):
        asyncio.run(single.send_once(tmp_path, ref))
    single.send_wechat.assert_not_called()
    monkeypatch.setattr(single, "TTL", 900)
    single.send_wechat.return_value = "no confirmation"
    with pytest.raises(RuntimeError):
        asyncio.run(single.send_once(tmp_path, ref))
    with pytest.raises(FileExistsError):
        asyncio.run(single.send_once(tmp_path, ref))
    single.send_wechat.assert_awaited_once()
