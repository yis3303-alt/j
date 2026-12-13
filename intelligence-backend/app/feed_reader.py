"""Read one configured RSS source on demand without invoking the news pipeline."""

import argparse
import asyncio
from urllib.parse import urlsplit

import httpx

from app.providers import PUBLISHERS, feed_url, provider_status, read_feed


def printable(value):
    return "".join(c for c in value if c.isprintable()).strip()


async def read_once(key, limit, check=False):
    publisher = PUBLISHERS[key][0]
    if not feed_url(key):
        print(f"{publisher}: no RSS URL configured")
        return 1
    try:
        parsed = await read_feed(key)
        links = []
        for entry in parsed.entries:
            link = entry.get("link", "")
            parts = urlsplit(link)
            if parts.scheme not in ("https", "http") or not parts.hostname or parts.username is not None:
                continue
            if link != printable(link) or link == feed_url(key) or not entry.get("title"):
                continue
            links.append((printable(entry.title), link))
        print(f"{publisher}: {parsed.version}, {len(links)} items with titles and links")
        if not check:
            for title, link in links[:limit]:
                print(f"{title}\n{link}\n")
        return 0 if links else 1
    except httpx.HTTPStatusError as exc:
        print(f"{publisher}: HTTP {exc.response.status_code}")
    except (httpx.RequestError, httpx.InvalidURL, ValueError) as exc:
        print(f"{publisher}: {type(exc).__name__}")
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", choices=PUBLISHERS, help="Omit to show local settings only")
    parser.add_argument("--check", action="store_true", help="Report format and count only")
    parser.add_argument("--limit", type=int, choices=range(1, 31), default=5, metavar="1-30")
    args = parser.parse_args()
    if args.source:
        return asyncio.run(read_once(args.source, args.limit, args.check))
    for row in provider_status():
        label = "configured" if row["configured"] else "missing"
        collection = "on" if row["enabled"] else "off"
        print(f"{row['key']:16} RSS {label:10} collection {collection}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
