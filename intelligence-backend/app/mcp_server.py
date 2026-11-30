from fastmcp import FastMCP
from app.service import list_news,status
mcp=FastMCP("Freedium Intelligence")
@mcp.tool()
def get_latest_news(limit:int=20): """获取最新新闻元数据和中文摘要。"""; return list_news(limit)
@mcp.tool()
def search_news(keyword:str,limit:int=50): """按关键词搜索新闻。"""; return list_news(limit,q=keyword)
@mcp.tool()
def get_news_by_publisher(publisher:str,limit:int=50): """按出版商筛选新闻。"""; return list_news(limit,publisher=publisher)
@mcp.tool()
def get_breaking_news(): """获取重要和突发新闻。"""; return [x for x in list_news(200) if x["impact_score"]>=60]
@mcp.tool()
def get_monitor_status(): """查询七家新闻源配置状态。"""; return status()
if __name__=="__main__": mcp.run(transport="http",host="0.0.0.0",port=8001)
