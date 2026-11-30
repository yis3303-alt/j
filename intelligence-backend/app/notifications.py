import httpx
from app.config import settings
async def send_wechat(item):
    if not settings.wechat_webhook: return {"sent":False,"reason":"WECHAT_WEBHOOK not configured"}
    content=f"### {item.get('title_zh') or item['title']}\n> 来源：{item['publisher']}\n> 预警：{item['alert_level']}（{item['impact_score']}分）\n\n{item.get('summary_zh','')}\n\n[查看原文]({item['url']})"
    async with httpx.AsyncClient(timeout=10) as c:
        r=await c.post(settings.wechat_webhook,json={"msgtype":"markdown","markdown":{"content":content}}); r.raise_for_status(); data=r.json()
    return {"sent":data.get("errcode",0)==0,"response":data}
