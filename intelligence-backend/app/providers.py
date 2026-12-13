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
    return getattr(settings, PUBLISHERS[key][1])


async def fetch_feed(key):
    url = feed_url(key)
    if not url:
        return []
    async with outbound_client(timeout=15) as client:
        response = await client.get(url, headers={"User-Agent": "FreediumIntelligence/0.1"})
        response.raise_for_status()
    # A byte stream is always data; raw bytes can be treated as a local file name.
    parsed = feedparser.parse(BytesIO(response.content))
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
    return [
        {
            "key": key,
            "publisher": publisher,
            "enabled": not settings.demo_mode and bool(feed_url(key)),
            "mode": "simulated"
            if settings.demo_mode
            else "configured_feed"
            if feed_url(key)
            else "manual_or_authorized_feed_required",
        }
        for key, (publisher, _) in PUBLISHERS.items()
    ]
