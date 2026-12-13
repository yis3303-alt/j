import hashlib
from datetime import UTC, datetime
from io import BytesIO

import feedparser
import httpx

from app.config import settings
from app.outbound import outbound_client

PUBLISHERS = {
    "medium": ("Medium", "rss_medium"),
    "nyt": ("The New York Times", "rss_nyt"),
    "washington_post": ("The Washington Post", "rss_washington_post"),
    "bloomberg": ("Bloomberg", "rss_bloomberg"),
    "reuters": ("Reuters", "rss_reuters"),
    "economist": ("The Economist", "rss_economist"),
    "ft": ("Financial Times", "rss_ft"),
}

DEMO_HEADLINES = {
    "medium": ("A sample guide to reading market data", "市场数据阅读示例"),
    "nyt": ("Fed rate decision scenario", "美联储利率决议情景"),
    "washington_post": ("Sample national energy policy debate", "能源政策辩论示例"),
    "bloomberg": ("Emergency oil supply scenario", "原油供应紧急事件情景"),
    "reuters": ("OPEC supply scenario", "欧佩克供应情景"),
    "economist": ("Sample global trade outlook", "全球贸易展望示例"),
    "ft": ("Sample bond market outlook", "债券市场展望示例"),
}


def feed_url(key):
    return getattr(settings, PUBLISHERS[key][1]).strip()


def permitted(key, action):
    """Link each live operation to an exact, explicitly configured source key."""
    if settings.demo_mode or not feed_url(key):
        return False
    allowed = getattr(settings, f"feed_{action}_sources")
    return key in {name.strip().lower() for name in allowed.split(",")}


def collection_enabled(key):
    return permitted(key, "collection")


def enabled_publishers(action):
    return {
        name for key, (name, _) in PUBLISHERS.items() if collection_enabled(key) and permitted(key, action)
    }


def reader_enabled(key):
    return permitted(key, "reader") and not collection_enabled(key)


async def read_feed(key, *, validators=None):
    """Read one operator-configured XML feed. Never follow article links or redirects."""
    url = feed_url(key)
    if not url:
        raise ValueError("No feed configured")
    headers = {"User-Agent": "FreediumIntelligence/0.1"}
    if validators is not None:
        headers.update(validators)
    async with (
        outbound_client(timeout=15) as client,
        client.stream("GET", url, headers=headers) as response,
    ):
        if response.status_code == 304 and validators:
            return None
        response.raise_for_status()
        data = BytesIO()
        async for block in response.aiter_bytes(32768):
            if data.tell() + len(block) > 8 * 1024 * 1024:
                raise ValueError("Feed too large")
            data.write(block)
    # A byte stream is always data; raw bytes can be treated as a local file name.
    data.seek(0)
    parsed = feedparser.parse(data)
    if not parsed.version.startswith(("rss", "atom")):
        raise ValueError("Expected an RSS or Atom document")
    if validators is not None:
        validators.clear()
        for header, request_header in (("etag", "If-None-Match"), ("last-modified", "If-Modified-Since")):
            val = response.headers.get(header, "")
            if val and val.isascii() and val.isprintable() and len(val) < 512:
                validators[request_header] = val
    return parsed


async def fetch_feed(key):
    if not collection_enabled(key):
        return []
    parsed = await read_feed(key)
    items = []
    for entry in parsed.entries[:30]:
        link = entry.get("link", "")
        if not link.startswith(("https://", "http://")):
            continue
        source_id = hashlib.sha256((entry.get("id") or link).encode()).hexdigest()
        published = entry.get("published_parsed") or entry.get("updated_parsed")
        items.append(
            {
                "publisher": PUBLISHERS[key][0],
                "source_id": source_id,
                "title": entry.get("title", "Untitled")[:1000],
                "url": link,
                "published_at": datetime(*published[:6], tzinfo=UTC) if published else datetime.now(UTC),
                "topics": [key],
                "entitlement": "metadata_only",
            }
        )
    return items


async def collect_all():
    if settings.demo_mode:
        return [
            {
                "publisher": PUBLISHERS[key][0],
                "source_id": f"demo:{key}:v1",
                "title": f"[SIMULATED] {title}",
                "title_zh": f"【模拟数据】{title_zh}",
                "summary_zh": "虚构测试情景。出版商名称仅用于验证来源筛选。",
                "url": "",
                "published_at": datetime.now(UTC),
                "topics": [key],
                "entitlement": "simulated",
            }
            for key, (title, title_zh) in DEMO_HEADLINES.items()
        ]
    items = []
    for key in PUBLISHERS:
        try:
            items.extend(await fetch_feed(key))
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            print(f"{key} feed unavailable: {type(exc).__name__}")
    return items


def provider_status():
    sources = []
    for key, (publisher, _) in PUBLISHERS.items():
        configured = bool(feed_url(key))
        if not configured and not settings.demo_mode:
            continue
        enabled = collection_enabled(key)
        if settings.demo_mode:
            mode = "simulated"
        elif enabled:
            mode = "configured_feed"
        elif configured:
            mode = "reader_only"
        else:
            mode = "manual_or_authorized_feed_required"
        sources.append(
            {
                "key": key,
                "publisher": publisher,
                "configured": configured,
                "enabled": enabled,
                "mode": mode,
                "reader_refresh": reader_enabled(key),
                "mcp_enabled": enabled and permitted(key, "mcp"),
                "ai_enabled": enabled
                and permitted(key, "ai")
                and bool(
                    settings.gemini_api_key if settings.ai_provider == "gemini" else settings.openai_api_key
                ),
                "wechat_enabled": enabled and permitted(key, "wechat") and bool(settings.wechat_webhook),
            }
        )
    return sources
