import hashlib
from datetime import datetime, timezone
import feedparser, httpx
from app.config import settings

PUBLISHERS={"medium":("Medium","rss_medium"),"nyt":("The New York Times","rss_nyt"),"washington_post":("The Washington Post","rss_washington_post"),"bloomberg":("Bloomberg","rss_bloomberg"),"reuters":("Reuters","rss_reuters"),"economist":("The Economist","rss_economist"),"ft":("Financial Times","rss_ft")}
def feed_url(key): return getattr(settings,PUBLISHERS[key][1])
async def fetch_feed(key):
    url=feed_url(key)
    if not url: return []
    async with httpx.AsyncClient(timeout=15,follow_redirects=True) as client:
        response=await client.get(url,headers={"User-Agent":"FreediumIntelligence/0.1"}); response.raise_for_status()
    parsed=feedparser.parse(response.text); out=[]
    for e in parsed.entries[:30]:
        link=e.get("link","")
        if not link: continue
        sid=hashlib.sha256((e.get("id") or link).encode()).hexdigest()
        p=e.get("published_parsed") or e.get("updated_parsed")
        dt=datetime(*p[:6],tzinfo=timezone.utc) if p else datetime.now(timezone.utc)
        out.append({"publisher":PUBLISHERS[key][0],"source_id":sid,"title":e.get("title","Untitled")[:1000],"url":link,"published_at":dt,"topics":[key],"entitlement":"metadata_only"})
    return out
async def collect_all():
    out=[]
    for key in PUBLISHERS:
        try: out.extend(await fetch_feed(key))
        except Exception as exc: print(f"{key} feed unavailable: {exc}")
    return out
def provider_status():
    return [{"key":k,"publisher":v[0],"enabled":bool(feed_url(k)),"mode":"configured_feed" if feed_url(k) else "manual_or_authorized_feed_required"} for k,v in PUBLISHERS.items()]
