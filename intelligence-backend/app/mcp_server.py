import hmac

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse

from app.config import settings
from app.db import Base, engine
from app.service import list_news, status

mcp = FastMCP(
    "Freedium Intelligence",
    instructions="Read-only news metadata. Label items with entitlement=simulated as fictional test data.",
)
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


@mcp.tool(annotations=READ_ONLY)
def get_latest_news(limit: int = 20):
    """获取最新新闻元数据和中文摘要，标明模拟数据。"""
    return list_news(limit)


@mcp.tool(annotations=READ_ONLY)
def search_news(keyword: str, limit: int = 50):
    """按标题或摘要中的关键词搜索新闻。"""
    return list_news(limit, q=keyword.strip())


@mcp.tool(annotations=READ_ONLY)
def get_news_by_publisher(publisher: str, limit: int = 50):
    """按出版商名称筛选新闻，例如 Bloomberg。"""
    return list_news(limit, publisher=publisher.strip())


@mcp.tool(annotations=READ_ONLY)
def get_breaking_news():
    """获取最近 200 条重要和突发新闻。"""
    return list_news(200, min_impact=60)


@mcp.tool(annotations=READ_ONLY)
def get_monitor_status():
    """查询七家新闻源配置状态和当前数据模式。"""
    return status()


_mcp_app = mcp.streamable_http_app()


async def app(scope, receive, send):
    if scope["type"] == "http":
        headers = [value for name, value in scope["headers"] if name == b"authorization"]
        token = settings.mcp_bearer_token.encode()
        scheme, _, offered = headers[0].partition(b" ") if len(headers) == 1 else (b"", b"", b"")
        if not token or scheme.lower() != b"bearer" or not hmac.compare_digest(offered, token):
            response = JSONResponse(
                {"detail": "MCP authentication required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
    await _mcp_app(scope, receive, send)


if __name__ == "__main__":
    if not settings.mcp_bearer_token:
        raise SystemExit("Set MCP_BEARER_TOKEN before starting the MCP server")
    Base.metadata.create_all(bind=engine)
    uvicorn.run(app, host="0.0.0.0", port=8001)
