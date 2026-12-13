from datetime import UTC

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.analyzer import enrich
from app.config import settings
from app.db import SessionLocal
from app.models import NewsItem, ReaderStatus, WeChatDelivery
from app.notifications import alert_content, process_deliveries
from app.providers import collect_all, enabled_publishers, provider_status


def serialize(row):
    data = {column.name: getattr(row, column.name) for column in NewsItem.__table__.columns}
    for key in ("published_at", "received_at"):
        data[key] = (
            data[key].astimezone(UTC).isoformat()
            if data[key].tzinfo
            else data[key].replace(tzinfo=UTC).isoformat()
        )
    return data


def active_news(*, mcp_only=False):
    if settings.demo_mode:
        return NewsItem.entitlement == "simulated"
    allowed = enabled_publishers("mcp" if mcp_only else "collection")
    return (NewsItem.entitlement == "metadata_only") & NewsItem.publisher.in_(allowed)


async def seed_demo():
    if settings.demo_mode:
        await collect_once()


async def collect_once():
    candidates = await collect_all()
    inserted = 0
    ai = enabled_publishers("ai")
    wechat = enabled_publishers("wechat")
    for item in candidates:
        with SessionLocal() as db:
            exists = db.scalar(
                select(NewsItem.id).where(
                    NewsItem.publisher == item["publisher"], NewsItem.source_id == item["source_id"]
                )
            )
        if exists:
            continue
        row = NewsItem(**await enrich(item, allow_ai=item["publisher"] in ai))
        with SessionLocal() as db:
            db.add(row)
            try:
                db.flush()
                if row.impact_score >= 80 and row.entitlement == "metadata_only" and row.publisher in wechat:
                    db.add(WeChatDelivery(kind="alert", news_id=row.id, content=alert_content(row)))
                db.commit()
                inserted += 1
            except IntegrityError:
                db.rollback()
                if not db.scalar(
                    select(NewsItem.id).where(
                        NewsItem.publisher == item["publisher"], NewsItem.source_id == item["source_id"]
                    )
                ):
                    raise
    if not settings.demo_mode:
        await process_deliveries()
    return {"discovered": len(candidates), "inserted": inserted}


def list_news(limit=50, publisher=None, q=None, min_impact=None, *, mcp_only=False):
    stmt = (
        select(NewsItem)
        .where(active_news(mcp_only=mcp_only))
        .order_by(NewsItem.published_at.desc(), NewsItem.id.desc())
    )
    if min_impact is not None:
        stmt = stmt.where(NewsItem.impact_score >= min_impact)
    if publisher:
        stmt = stmt.where(NewsItem.publisher.icontains(publisher, autoescape=True))
    if q:
        stmt = stmt.where(
            or_(
                *(
                    column.icontains(q, autoescape=True)
                    for column in (
                        NewsItem.title,
                        NewsItem.title_zh,
                        NewsItem.summary_zh,
                    )
                )
            )
        )
    with SessionLocal() as db:
        return [serialize(row) for row in db.scalars(stmt.limit(max(1, min(limit, 200))))]


def status(*, mcp_only=False):
    sources = provider_status()
    with SessionLocal() as db:
        count = db.scalar(select(func.count()).select_from(NewsItem).where(active_news(mcp_only=mcp_only)))
        for source in sources:
            if source["reader_refresh"]:
                row = db.get(ReaderStatus, source["key"])
                source.update(
                    last_checked_at=row.checked_at.replace(tzinfo=UTC).isoformat() if row else None,
                    item_count=row.item_count if row else None,
                    reader_state=row.state if row else "pending",
                )
    return {
        "providers": sources,
        "database": "connected",
        "news_count": count,
        "demo_mode": settings.demo_mode,
        "wechat_configured": bool(settings.wechat_webhook),
    }
