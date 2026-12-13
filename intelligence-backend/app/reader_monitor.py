"""Single-user subscription health, separate from licensed news ingestion."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx

from app.db import SessionLocal
from app.models import ReaderStatus
from app.providers import PUBLISHERS, read_feed, reader_enabled

READER_INTERVAL = 900
# Recheck local timestamps frequently so a restart or a slightly early tick
# doesn't delay a due subscription by another full network interval.
READER_RECHECK_SECONDS = 30


async def refresh_readers(validators):
    async def refresh(key):
        now = datetime.now(UTC).replace(tzinfo=None)
        with SessionLocal() as db:
            last = db.get(ReaderStatus, key)
            if last and now - last.checked_at < timedelta(seconds=READER_INTERVAL):
                return
            previous = last.item_count if last else None

        try:
            async with asyncio.timeout(30):
                feed = await read_feed(key, validators=validators.setdefault(key, {}))
            count = len(feed.entries) if feed is not None else previous
            state = "ok" if count is not None else "unavailable"
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, TimeoutError):
            validators.pop(key, None)
            count, state = None, "unavailable"

        with SessionLocal.begin() as db:
            db.merge(ReaderStatus(source=key, checked_at=now, item_count=count, state=state))

    await asyncio.gather(*(refresh(key) for key in PUBLISHERS if reader_enabled(key)))
