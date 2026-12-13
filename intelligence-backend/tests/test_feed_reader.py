import asyncio
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import httpx
import pytest
from dotenv import dotenv_values

from app import feed_reader, providers
from app.config import settings


@pytest.fixture
def reader(monkeypatch):
    monkeypatch.setattr(settings, "feed_collection_sources", "")
    monkeypatch.setattr(settings, "demo_mode", False)
    for _, field in providers.PUBLISHERS.values():
        monkeypatch.setattr(settings, field, "")
    monkeypatch.setattr(settings, "rss_bloomberg", "https://example.org/rss?key=test-only")


def test_example_has_six_public_feeds_and_no_private_reuters_url():
    example = dotenv_values(Path(__file__).parents[1] / ".env.example", interpolate=False)
    assert example["FEED_COLLECTION_SOURCES"] == ""
    assert example["DEMO_MODE"] == "true"
    assert example["RSS_REUTERS"] == ""
    expected = {
        "MEDIUM": "medium.com",
        "NYT": "rss.nytimes.com",
        "WASHINGTON_POST": "www.washingtonpost.com",
        "BLOOMBERG": "www.bloomberg.com",
        "ECONOMIST": "www.economist.com",
        "FT": "www.ft.com",
    }
    for key, host in expected.items():
        parsed = urlsplit(example[f"RSS_{key}"])
        assert parsed.scheme == "https" and parsed.netloc == host
        assert parsed.query == ("format=rss" if key == "FT" else "")


def test_manual_feeds_are_excluded_from_both_collection_paths(reader, monkeypatch):
    read = AsyncMock()
    monkeypatch.setattr(providers, "read_feed", read)
    status = {p["key"]: p for p in providers.provider_status()}
    assert status["bloomberg"]["configured"] and not status["bloomberg"]["enabled"]
    assert status["bloomberg"]["mode"] == "reader_only"
    assert not status["reuters"]["configured"]
    assert "test-only" not in str(status)
    assert asyncio.run(providers.collect_all()) == []
    assert asyncio.run(providers.fetch_feed("bloomberg")) == []
    read.assert_not_awaited()


def test_allowlist_selects_only_the_named_source_and_demo_still_wins(reader, monkeypatch):
    monkeypatch.setattr(settings, "rss_ft", "https://example.org/second")
    monkeypatch.setattr(settings, "feed_collection_sources", " Bloomberg, reuters ")
    assert [p["key"] for p in providers.provider_status() if p["enabled"]] == ["bloomberg"]
    monkeypatch.setattr(settings, "demo_mode", True)
    assert not any(p["enabled"] for p in providers.provider_status())
    assert all(r["entitlement"] == "simulated" for r in asyncio.run(providers.collect_all()))


def test_single_read_never_requests_article_or_prints_body_or_feed_credentials(reader, monkeypatch, capsys):
    calls = []

    def handle(request):
        calls.append(request.url.path)
        return httpx.Response(
            200,
            content=b"""<rss version="2.0"><channel>
          <item><title>Sample</title><link>https://example.org/article</link>
          <description>private body</description></item></channel></rss>""",
        )

    monkeypatch.setattr(
        providers,
        "outbound_client",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handle), **kw),
    )
    assert asyncio.run(feed_reader.read_once("bloomberg", 1)) == 0
    output = capsys.readouterr().out
    assert "Sample" in output and "https://example.org/article" in output
    assert "private body" not in output and "test-only" not in output
    assert calls == ["/rss"]
    assert asyncio.run(feed_reader.read_once("bloomberg", 1, check=True)) == 0
    assert "Sample" not in capsys.readouterr().out
    assert asyncio.run(feed_reader.read_once("reuters", 1)) == 1
    assert calls == ["/rss", "/rss"]


@pytest.mark.parametrize("code", [200, 302, 401])
def test_login_page_redirect_and_denial_fail_without_disclosing_url(reader, monkeypatch, capsys, code):
    calls = []

    def handle(request):
        calls.append(request.url.path)
        return httpx.Response(code, text="<html>Login</html>", headers={"Location": "https://other.test/"})

    monkeypatch.setattr(
        providers,
        "outbound_client",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handle), **kw),
    )
    assert asyncio.run(feed_reader.read_once("bloomberg", 1, check=True)) == 1
    assert calls == ["/rss"]
    assert "test-only" not in capsys.readouterr().out
