from contextlib import asynccontextmanager
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from app.db import Base,engine
from app.service import collect_once,list_news,status

@asynccontextmanager
async def lifespan(app):
    Base.metadata.create_all(bind=engine)
    yield
app=FastAPI(title="Freedium Intelligence API",version="0.1.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=["*"],allow_methods=["GET","POST"],allow_headers=["*"])
@app.get("/health")
def health(): return {"ok":True,"service":"freedium-intelligence"}
@app.get("/api/intelligence/news")
def news(limit:int=Query(50,ge=1,le=200),publisher:str|None=None,q:str|None=None): return {"items":list_news(limit,publisher,q)}
@app.get("/api/intelligence/status")
def monitor_status(): return status()
@app.post("/api/intelligence/collect")
async def collect(): return await collect_once()
