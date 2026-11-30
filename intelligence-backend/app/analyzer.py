from app.config import settings

def score_news(title):
    text=title.casefold()
    if any(x in text for x in ["emergency","war","invasion","default","sanction","attack","紧急","战争","制裁"]): return 90,"breaking"
    if any(x in text for x in ["fed","federal reserve","interest rate","oil supply","opec","pboc","央行","美联储","原油","供应中断"]): return 70,"important"
    return 35,"digest"
async def enrich(item):
    score,level=score_news(item["title"]); item.update(impact_score=score,alert_level=level)
    item.setdefault("title_zh",item["title"]); item.setdefault("summary_zh","尚未配置 AI 摘要；当前仅显示新闻元数据。")
    if settings.openai_api_key and item.get("entitlement") != "simulated":
        try:
            from openai import AsyncOpenAI
            import json
            client=AsyncOpenAI(api_key=settings.openai_api_key)
            r=await client.chat.completions.create(model=settings.openai_model,response_format={"type":"json_object"},messages=[{"role":"system","content":"将新闻标题翻译成中文，并给出简洁中性摘要。不得编造事实。返回 title_zh 和 summary_zh JSON。"},{"role":"user","content":item["title"]}])
            analysis = json.loads(r.choices[0].message.content)
            for field in ("title_zh", "summary_zh"):
                if isinstance(analysis.get(field), str) and analysis[field].strip():
                    item[field] = analysis[field][:1000]
        except Exception as exc: print(f"AI analysis unavailable: {type(exc).__name__}")
    return item
