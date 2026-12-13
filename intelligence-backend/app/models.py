from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class ReaderStatus(Base):
    """One current operational reading per subscription. No article data or feed URL."""

    __tablename__ = "reader_status"
    source: Mapped[str] = mapped_column(String(32), primary_key=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime)
    item_count: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16))


class NewsItem(Base):
    __tablename__ = "news_items"
    __table_args__ = (UniqueConstraint("publisher", "source_id", name="uq_publisher_source"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    publisher: Mapped[str] = mapped_column(String(40), index=True)
    source_id: Mapped[str] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(1000))
    title_zh: Mapped[str] = mapped_column(String(1000), default="")
    summary_zh: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(String(2000))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    topics: Mapped[list] = mapped_column(JSON, default=list)
    impact_score: Mapped[int] = mapped_column(Integer, default=0)
    alert_level: Mapped[str] = mapped_column(String(20), default="digest")
    entitlement: Mapped[str] = mapped_column(String(30), default="metadata_only")


class WeChatDelivery(Base):
    __tablename__ = "wechat_deliveries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    news_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    content: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(12), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    error: Mapped[str] = mapped_column(String(100), default="")
