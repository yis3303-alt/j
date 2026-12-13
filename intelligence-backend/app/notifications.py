import asyncio
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlsplit

import httpx
from sqlalchemy import select, update

from app.config import settings
from app.db import SessionLocal
from app.models import NewsItem, WeChatDelivery
from app.outbound import outbound_client
from app.providers import enabled_publishers

RETRY_DELAYS = (5, 30)
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
TEST_CONTENT = "### Freedium Intelligence 微信推送测试\n这是一条测试消息。"


def utc_now():
    return datetime.now(UTC).replace(tzinfo=None)


def alert_content(item):
    # RSS titles and model output are untrusted strings inside WeCom Markdown.
    def plain(value):
        return " ".join(value.split()).translate(str.maketrans("@<>[]()#*_`\\", "＠＜＞［］（）＃＊＿｀＼"))

    link = ""
    try:
        url = urlsplit(item.url)
        if url.scheme in ("http", "https") and url.hostname and url.username is None:
            target = quote(item.url, safe=":/?&=.%+#~_-")
            link = f"\n\n[查看原文]({target})"
    except ValueError:
        pass
    return (
        f"### {plain(item.title_zh or item.title)}\n> 来源：{plain(item.publisher)}\n"
        f"> 预警：{item.alert_level}（{item.impact_score}分）\n\n"
        f"{plain(item.summary_zh)}{link}"
    )


async def send_wechat(content):
    if not settings.wechat_webhook:
        return "微信 Webhook 未配置"
    try:
        async with asyncio.timeout(15):
            async with outbound_client(timeout=10) as client:
                response = await client.post(
                    settings.wechat_webhook,
                    json={"msgtype": "markdown", "markdown": {"content": content}},
                )
                response.raise_for_status()
                result = response.json()
        if isinstance(result, dict) and type(result.get("errcode")) is int and result["errcode"] == 0:
            return ""
        return "微信端拒绝或未确认发送"
    except httpx.HTTPStatusError as exc:
        return f"微信端 HTTP {exc.response.status_code}"
    except httpx.InvalidURL:
        return "微信 Webhook 地址无效"
    except (httpx.RequestError, ValueError, TimeoutError):
        return "微信端连接超时或响应无效"


def delivery_status(row):
    return {"id": row.id, "state": row.state, "attempts": row.attempts, "error": row.error}


def active_deliveries():
    test = (WeChatDelivery.kind == "test") & WeChatDelivery.news_id.is_(None)
    if settings.demo_mode:
        return test
    live_news = (
        select(NewsItem.id)
        .where(
            NewsItem.id == WeChatDelivery.news_id,
            NewsItem.entitlement == "metadata_only",
            NewsItem.publisher.in_(enabled_publishers("wechat")),
        )
        .exists()
    )
    return test | ((WeChatDelivery.kind == "alert") & live_news)


async def process_deliveries(delivery_id=None):
    if not settings.wechat_webhook:
        return
    now = utc_now()
    with SessionLocal.begin() as db:
        db.execute(
            update(WeChatDelivery)
            .where(
                active_deliveries(),
                WeChatDelivery.state == "sending",
                WeChatDelivery.next_attempt_at <= now,
                WeChatDelivery.attempts >= MAX_ATTEMPTS,
            )
            .values(state="failed", error="最后一次发送未收到确认")
        )
        due = (
            active_deliveries()
            & WeChatDelivery.state.in_(("pending", "sending"))
            & (WeChatDelivery.next_attempt_at <= now)
            & (WeChatDelivery.attempts < MAX_ATTEMPTS)
        )
        query = select(WeChatDelivery.id).where(due).order_by(WeChatDelivery.next_attempt_at)
        if delivery_id is not None:
            query = query.where(WeChatDelivery.id == delivery_id)
        ids = db.scalars(query.limit(50)).all()

    for row_id in ids:
        with SessionLocal.begin() as db:
            claim = db.execute(
                update(WeChatDelivery)
                .where(WeChatDelivery.id == row_id, due)
                .values(
                    state="sending",
                    attempts=WeChatDelivery.attempts + 1,
                    next_attempt_at=utc_now() + timedelta(seconds=60),
                )
                .returning(WeChatDelivery.attempts, WeChatDelivery.content)
            ).first()
        if not claim:
            continue
        attempts, content = claim
        error = await send_wechat(content)
        state = "sent"
        next_attempt = utc_now()
        if error:
            state = "failed"
            if attempts < MAX_ATTEMPTS:
                state = "pending"
                next_attempt += timedelta(seconds=RETRY_DELAYS[attempts - 1])
        with SessionLocal.begin() as db:
            db.execute(
                update(WeChatDelivery)
                .where(
                    WeChatDelivery.id == row_id,
                    WeChatDelivery.state == "sending",
                    WeChatDelivery.attempts == attempts,
                )
                .values(state=state, error=error, next_attempt_at=next_attempt)
            )
