import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from playwright.sync_api import expect, sync_playwright

BACKEND = Path(__file__).resolve().parents[1]
BUILD = Path(os.environ.get("INTELLIGENCE_TEST_BUILD", BACKEND.parent / "website" / "build")).resolve()
ADMIN = {"Authorization": "Bearer browser-test-admin"}


@contextmanager
def run_service(tmp_path, module, port=None, **env):
    log_path = tmp_path / f"{module}-{port}.log"
    args = [sys.executable, "-m", module]
    if module == "uvicorn":
        args.extend([env.pop("APP"), "--host", "127.0.0.1", "--port", str(port)])
    # Run from the test directory so Settings never picks up the operator's .env file.
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), str(BACKEND)])
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            args,
            cwd=tmp_path,
            env={**os.environ, **env},
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            if port:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                            break
                    except OSError:
                        time.sleep(0.1)
                else:
                    pytest.fail(log_path.read_text(encoding="utf-8", errors="replace"))
            yield process
        finally:
            process.terminate()
            process.wait(timeout=10)


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@pytest.fixture
def services(tmp_path):
    class Upstream(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.feed_reads.append(self.path)
            body = b"""<rss version="2.0"><channel><title>Local test feed</title>
                <item><guid>test-1</guid><title>Emergency oil supply test</title>
                <link>https://example.com/test</link></item></channel></rss>"""
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.server.messages.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"errcode":0}' if self.server.accept else b'{"errcode":93000}')

        def log_message(self, *args):
            pass

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    upstream.messages = []
    upstream.feed_reads = []
    upstream.accept = False
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    upstream_url = f"http://127.0.0.1:{upstream.server_port}"
    env = {
        **{
            f"RSS_{key}": ""
            for key in ("MEDIUM", "NYT", "WASHINGTON_POST", "BLOOMBERG", "REUTERS", "ECONOMIST", "FT")
        },
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        "OPENAI_API_KEY": "",
        "GEMINI_API_KEY": "",
        "AI_PROVIDER": "openai",
        "FEED_READER_SOURCES": "",
        "FEED_COLLECTION_SOURCES": "",
        "FEED_MCP_SOURCES": "bloomberg",
        "FEED_WECHAT_SOURCES": "bloomberg",
        "FEED_AI_SOURCES": "",
        "WECHAT_WEBHOOK": f"{upstream_url}/wechat",
        "MCP_BEARER_TOKEN": "test-mcp-token",
        "INTELLIGENCE_ADMIN_TOKEN": "browser-test-admin",
        "DEMO_MODE": "true",
    }
    try:
        yield upstream, upstream_url, env
    finally:
        upstream.shutdown()
        upstream.server_close()
        thread.join()


@pytest.mark.e2e
def test_browser_demo_and_wechat_retry(tmp_path, services):
    upstream, _, env = services
    assert (BUILD / "index.html").is_file(), "Build the React website before running browser tests"
    (tmp_path / "e2e_site.py").write_text(
        "from fastapi.staticfiles import StaticFiles\n"
        "from app.main import app\n"
        f"app.mount('/', StaticFiles(directory={str(BUILD)!r}, html=True))\n",
        encoding="utf-8",
    )
    port = free_port()
    with (
        run_service(tmp_path, "uvicorn", port, APP="e2e_site:app", **env),
        run_service(tmp_path, "app.worker", **env),
        sync_playwright() as playwright,
    ):
        options = {"channel": os.environ["BROWSER_CHANNEL"]} if "BROWSER_CHANNEL" in os.environ else {}
        browser = playwright.chromium.launch(**options)
        page = browser.new_page()
        base = f"http://127.0.0.1:{port}"
        page.route(
            "**/*",
            lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort(),
        )
        page.goto(base + "/?view=intelligence")
        expect(page.locator("article")).to_have_count(7)
        expect(page.locator("article").get_by_role("heading", name="模拟数据")).to_have_count(7)
        expect(page.get_by_role("link", name="查看原文")).to_have_count(0)
        assert not upstream.messages
        page.get_by_label("出版商").select_option("Bloomberg")
        expect(page.locator("article")).to_have_count(1)
        expect(page.get_by_role("heading", name="原油供应紧急事件情景")).to_be_visible()
        page.set_viewport_size({"width": 375, "height": 812})
        assert page.locator("body").evaluate("body => body.scrollWidth <= window.innerWidth")
        page.get_by_label("新闻关键词").fill("没有匹配的关键词")
        page.get_by_role("button", name="搜索 / 刷新").click()
        expect(page.get_by_text("暂无匹配新闻。")).to_be_visible()
        page.get_by_label("新闻关键词").fill("原油")
        page.get_by_label("新闻关键词").press("Enter")
        expect(page.locator("article")).to_have_count(1)
        page.get_by_role("button", name="清空筛选").click()
        expect(page.locator("article")).to_have_count(7)
        assert httpx.post(base + "/api/intelligence/wechat/test").status_code == 401
        assert (
            httpx.post(
                base + "/api/intelligence/wechat/test", headers={"Authorization": "Bearer wrong"}
            ).status_code
            == 401
        )
        page.get_by_label("管理令牌").fill("browser-test-admin")
        page.get_by_role("button", name="发送微信测试").click()
        expect(page.get_by_role("status")).to_contain_text("等待自动重试")
        expect(page.get_by_role("status")).to_contain_text("发送失败", timeout=55_000)
        assert len(upstream.messages) == 3
        upstream.accept = True
        page.get_by_role("button", name="重试失败推送").click()
        expect(page.get_by_role("status")).to_contain_text("已发送")
        assert len(upstream.messages) == 4
        assert "微信推送测试".encode() in upstream.messages[-1]
        browser.close()


@pytest.mark.e2e
def test_demo_mcp_matches_api_for_all_publishers(tmp_path, services):
    upstream, upstream_url, env = services
    env["RSS_BLOOMBERG"] = f"{upstream_url}/feed"
    api_port, mcp_port = free_port(), free_port()
    with (
        run_service(tmp_path, "uvicorn", api_port, APP="app.main:app", **env),
        run_service(tmp_path, "uvicorn", mcp_port, APP="app.mcp_server:app", **env),
    ):
        base = f"http://127.0.0.1:{api_port}/api/intelligence"
        url = f"http://127.0.0.1:{mcp_port}/mcp"
        items = httpx.get(base + "/news").raise_for_status().json()["items"]
        assert len(items) == 7
        assert {x["publisher"] for x in items} == {
            "Medium",
            "The New York Times",
            "The Washington Post",
            "Bloomberg",
            "Reuters",
            "The Economist",
            "Financial Times",
        }
        assert all(
            x["entitlement"] == "simulated" and not x["url"] and x["title_zh"].startswith("【模拟数据】")
            for x in items
        )
        assert httpx.post(base + "/collect").status_code == 401
        assert httpx.post(base + "/collect", headers=ADMIN).json() == {"discovered": 7, "inserted": 0}
        api_status = httpx.get(base + "/status").raise_for_status().json()
        auth = ("Authorization", "Bearer test-mcp-token")
        assert httpx.post(url, headers=[auth, auth]).status_code == 401

        async def compare():
            async with (
                httpx.AsyncClient(headers=[auth]) as client,
                streamable_http_client(url, http_client=client) as (read, write, _),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                tools = (await session.list_tools()).tools
                assert {t.name for t in tools} == {
                    "get_latest_news",
                    "search_news",
                    "get_news_by_publisher",
                    "get_breaking_news",
                    "get_monitor_status",
                }
                assert all(t.annotations.readOnlyHint and not t.annotations.destructiveHint for t in tools)

                async def call(name, **kwargs):
                    result = await session.call_tool(name, kwargs)
                    assert not result.isError
                    return [json.loads(block.text) for block in result.content]

                assert await call("get_latest_news") == items
                assert await call("get_monitor_status") == [api_status]
                assert await call("get_breaking_news") == [x for x in items if x["impact_score"] >= 60]
                for item in items:
                    assert await call("get_news_by_publisher", publisher=item["publisher"], limit=1) == [item]
                bloomberg = await call("search_news", keyword="原油供应紧急事件情景")
                assert len(bloomberg) == 1 and bloomberg[0]["publisher"] == "Bloomberg"
                assert await call("search_news", keyword="%") == []

        asyncio.run(compare())
        assert not upstream.messages
        assert not upstream.feed_reads


@pytest.mark.e2e
def test_configured_feed_to_alert_and_authenticated_mcp(tmp_path, services):
    upstream, upstream_url, env = services
    upstream.accept = True
    env.update(DEMO_MODE="false", RSS_BLOOMBERG=f"{upstream_url}/feed", FEED_COLLECTION_SOURCES="bloomberg")
    api_port, mcp_port = free_port(), free_port()
    with (
        run_service(tmp_path, "uvicorn", api_port, APP="app.main:app", **env),
        run_service(tmp_path, "uvicorn", mcp_port, APP="app.mcp_server:app", **env),
    ):
        base = f"http://127.0.0.1:{api_port}/api/intelligence"
        mcp_url = f"http://127.0.0.1:{mcp_port}/mcp"
        assert httpx.get(base + "/news").json()["items"] == []
        assert httpx.post(base + "/collect", headers=ADMIN).json() == {"discovered": 1, "inserted": 1}
        assert httpx.post(base + "/collect", headers=ADMIN).json() == {"discovered": 1, "inserted": 0}
        news = httpx.get(base + "/news", params={"q": "supply", "limit": 1}).json()["items"]
        assert news[0]["publisher"] == "Bloomberg"
        assert news[0]["entitlement"] == "metadata_only"
        assert news[0]["alert_level"] == "breaking"
        assert news[0]["summary_zh"]
        assert len(upstream.messages) == 1
        assert upstream.feed_reads == ["/feed", "/feed"]
        assert b"Emergency oil supply test" in upstream.messages[0]
        for method in ("GET", "POST", "DELETE"):
            assert httpx.request(method, mcp_url).status_code == 401
            assert (
                httpx.request(method, mcp_url, headers={"Authorization": "Bearer wrong"}).status_code == 401
            )

        async def query_mcp():
            async with (
                httpx.AsyncClient(headers={"Authorization": "Bearer test-mcp-token"}) as client,
                streamable_http_client(mcp_url, http_client=client) as (read, write, _),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                tools = await session.list_tools()
                assert any(tool.name == "get_breaking_news" for tool in tools.tools)
                result = await session.call_tool("get_breaking_news")
                assert not result.isError
                assert "Emergency oil supply test" in result.model_dump_json()

        asyncio.run(query_mcp())


@pytest.mark.e2e
def test_mcp_requires_configured_token(tmp_path, services):
    _, _, env = services
    result = subprocess.run(
        [sys.executable, "-m", "app.mcp_server"],
        cwd=tmp_path,
        env={**os.environ, **env, "PYTHONPATH": str(BACKEND), "MCP_BEARER_TOKEN": ""},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0
    assert "Set MCP_BEARER_TOKEN before starting" in result.stderr
