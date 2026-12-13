import asyncio
from datetime import UTC, datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import settings
from app.db import Base, engine
from app.notifications import process_deliveries
from app.reader_monitor import READER_RECHECK_SECONDS, refresh_readers
from app.service import collect_once


async def main():
    Base.metadata.create_all(bind=engine)
    scheduler = AsyncIOScheduler()
    scheduler.add_job(collect_once, "interval", seconds=max(60, settings.poll_interval_seconds), id="collect")
    scheduler.add_job(process_deliveries, "interval", seconds=5, id="wechat")
    scheduler.add_job(
        refresh_readers,
        "interval",
        seconds=READER_RECHECK_SECONDS,
        args=[{}],
        next_run_time=datetime.now(UTC),
        id="reader",
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    await collect_once()
    while True:
        await asyncio.sleep(3600)


if __name__ == "__main__":
    asyncio.run(main())
