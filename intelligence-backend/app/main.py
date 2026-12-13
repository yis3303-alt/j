import hmac
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, update

from app.config import settings
from app.db import Base, SessionLocal, engine
from app.models import WeChatDelivery
from app.notifications import (
    TEST_CONTENT,
    active_deliveries,
    delivery_status,
    process_deliveries,
    utc_now,
)
from app.service import collect_once, list_news, seed_demo, status

bearer = HTTPBearer(auto_error=False)


def require_admin(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    configured = settings.intelligence_admin_token
    if not configured:
        raise HTTPException(503, "Intelligence admin access is not configured")
    if credentials is None or not hmac.compare_digest(credentials.credentials.encode(), configured.encode()):
        raise HTTPException(401, "Invalid admin credentials", headers={"WWW-Authenticate": "Bearer"})


@asynccontextmanager
async def lifespan(app):
    Base.metadata.create_all(bind=engine)
    await seed_demo()
    yield


app = FastAPI(title="Freedium Intelligence API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()],
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization"],
)


@app.get("/health")
def health():
    return {"ok": True, "service": "freedium-intelligence"}


@app.get("/api/intelligence/news")
def news(limit: int = Query(50, ge=1, le=200), publisher: str | None = None, q: str | None = None):
    return {"items": list_news(limit, publisher, q)}


@app.get("/api/intelligence/status")
def monitor_status():
    return status()


@app.post("/api/intelligence/collect", dependencies=[Depends(require_admin)])
async def collect():
    return await collect_once()


@app.post("/api/intelligence/wechat/test", dependencies=[Depends(require_admin)])
async def wechat_test():
    if not settings.wechat_webhook:
        raise HTTPException(503, "WeChat webhook is not configured")
    with SessionLocal.begin() as db:
        row = WeChatDelivery(kind="test", content=TEST_CONTENT)
        db.add(row)
        db.flush()
        delivery_id = row.id
    await process_deliveries(delivery_id)
    return wechat_status(delivery_id)


@app.get("/api/intelligence/wechat/{delivery_id}", dependencies=[Depends(require_admin)])
def wechat_status(delivery_id: int):
    with SessionLocal() as db:
        row = db.scalar(select(WeChatDelivery).where(WeChatDelivery.id == delivery_id, active_deliveries()))
        if not row:
            raise HTTPException(404, "Delivery not found")
        return delivery_status(row)


@app.post("/api/intelligence/wechat/{delivery_id}/retry", dependencies=[Depends(require_admin)])
async def wechat_retry(delivery_id: int):
    if not settings.wechat_webhook:
        raise HTTPException(503, "WeChat webhook is not configured")
    with SessionLocal.begin() as db:
        target = (WeChatDelivery.id == delivery_id) & active_deliveries()
        changed = db.execute(
            update(WeChatDelivery)
            .where(
                target,
                WeChatDelivery.state == "failed",
            )
            .values(state="pending", attempts=0, error="", next_attempt_at=utc_now())
        )
        if not changed.rowcount:
            if db.scalar(select(WeChatDelivery.id).where(target)) is None:
                raise HTTPException(404, "Delivery not found")
            raise HTTPException(409, "Only failed deliveries can be retried")
    await process_deliveries(delivery_id)
    return wechat_status(delivery_id)
