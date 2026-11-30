from sqlalchemy import select, desc
from sqlalchemy.exc import IntegrityError
from app.db import SessionLocal
from app.models import NewsItem
from app.providers import collect_all,provider_status
from app.analyzer import enrich
from app.notifications import send_wechat

def serialize(x): return {"id":x.id,"publisher":x.publisher,"source_id":x.source_id,"title":x.title,"title_zh":x.title_zh,"summary_zh":x.summary_zh,"url":x.url,"published_at":x.published_at.isoformat(),"received_at":x.received_at.isoformat(),"topics":x.topics or [],"impact_score":x.impact_score,"alert_level":x.alert_level,"entitlement":x.entitlement}
async def collect_once():
    candidates=await collect_all(); added=[]
    with SessionLocal() as db:
        for item in candidates:
            if db.scalar(select(NewsItem.id).where(NewsItem.publisher==item["publisher"],NewsItem.source_id==item["source_id"])): continue
            item=await enrich(item); row=NewsItem(**item); db.add(row)
            try: db.commit(); db.refresh(row); added.append(serialize(row))
            except IntegrityError: db.rollback()
    for item in added:
        if item["impact_score"]>=80:
            try: await send_wechat(item)
            except Exception as exc: print(f"WeChat alert failed: {exc}")
    return {"discovered":len(candidates),"inserted":len(added)}
def list_news(limit=50,publisher=None,q=None):
    with SessionLocal() as db:
        stmt=select(NewsItem).order_by(desc(NewsItem.published_at)).limit(min(limit,200))
        if publisher: stmt=stmt.where(NewsItem.publisher.ilike(f"%{publisher}%"))
        rows=[serialize(x) for x in db.scalars(stmt).all()]
        return [x for x in rows if not q or q.casefold() in (x["title"]+x["title_zh"]+x["summary_zh"]).casefold()]
def status(): return {"providers":provider_status(),"database":"connected","news_count":len(list_news(200))}
