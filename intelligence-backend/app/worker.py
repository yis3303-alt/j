import asyncio

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import settings
from app.db import Base, engine
from app.notifications import process_deliveries
from app.service import collect_once


async def main():
    Base.metadata.create_all(bind=engine)
    scheduler = AsyncIOScheduler()
    scheduler.add_job(collect_once, "interval", seconds=max(60, settings.poll_interval_seconds), id="collect")
    scheduler.add_job(process_deliveries, "interval", seconds=5, id="wechat")
    scheduler.start()
    await collect_once()
    while True:
        await asyncio.sleep(3600)


if __name__ == "__main__":
    asyncio.run(main())
