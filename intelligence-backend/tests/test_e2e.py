import asyncio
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
BUILD = BACKEND.parent / "website" / "build"
ADMIN = {"Authorization": "Bearer browser-test-admin"}


@contextmanager
def run_service(tmp_path, module, port=None, **env):
    log_path = tmp_path / f"{module}-{port}.log"
    args = [sys.executable, "-m", module]
    if module == "uvicorn":
        args.extend([env.pop("APP"), "--host", "127.0.0.1", "--port", str(port)])
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            args, cwd=BACKEND, env={**os.environ, **env},
            stdout=log, stderr=subprocess.STDOUT,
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
    upstream.accept = False
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    upstream_url = f"http://127.0.0.1:{upstream.server_port}"
    env = {
        **{f"RSS_{key}": "" for key in ("MEDIUM", "NYT", "WASHINGTON_POST", "BLOOMBERG", "REUTERS", "ECONOMIST", "FT")},
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        "OPENAI_API_KEY": "",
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
        run_service(tmp_path, "uvicorn", port, APP="e2e_site:app", PYTHONPATH=str(tmp_path), **env),
        run_service(tmp_path, "app.worker", **env),
        sync_playwright() as playwright,
    ):
        options = {"channel": os.environ["BROWSER_CHANNEL"]} if "BROWSER_CHANNEL" in os.environ else {}
        browser = playwright.chromium.launch(**options)
        page = browser.new_page()
        base = f"http://127.0.0.1:{port}"
        page.goto(base + "/?view=intelligence")
        expect(page.locator("article")).to_have_count(7)
        expect(page.locator("article").get_by_role("heading", name="模拟数据")).to_have_count(7)
        expect(page.get_by_role("link", name="查看原文")).to_have_count(0)
        assert not upstream.messages
        page.get_by_label("出版商").select_option("Bloomberg")
        expect(page.locator("article")).to_have_count(1)
        expect(page.get_by_role("heading", name="原油供应紧急事件情景")).to_be_visible()
        page.get_by_label("新闻关键词").fill("没有匹配的关键词")
        page.get_by_role("button", name="搜索 / 刷新").click()
        expect(page.get_by_text("暂无匹配新闻。")).to_be_visible()
        page.get_by_label("新闻关键词").fill("原油")
        page.get_by_label("新闻关键词").press("Enter")
        expect(page.locator("article")).to_have_count(1)
        assert httpx.post(base + "/api/intelligence/wechat/test").status_code == 401
        assert httpx.post(base + "/api/intelligence/wechat/test", headers={"Authorization": "Bearer wrong"}).status_code == 401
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
def test_configured_feed_to_alert_and_authenticated_mcp(tmp_path, services):
    upstream, upstream_url, env = services
    upstream.accept = True
    env.update(DEMO_MODE="false", RSS_BLOOMBERG=f"{upstream_url}/feed")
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
        assert b"Emergency oil supply test" in upstream.messages[0]
        for method in ("GET", "POST", "DELETE"):
            assert httpx.request(method, mcp_url).status_code == 401
            assert httpx.request(method, mcp_url, headers={"Authorization": "Bearer wrong"}).status_code == 401

        async def query_mcp():
            async with httpx.AsyncClient(headers={"Authorization": "Bearer test-mcp-token"}) as client:
                async with streamable_http_client(mcp_url, http_client=client) as (read, write, _):
                    async with ClientSession(read, write) as session:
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
        [sys.executable, "-m", "app.mcp_server"], cwd=BACKEND,
        env={**os.environ, **env, "MCP_BEARER_TOKEN": ""},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode != 0
    assert "Set MCP_BEARER_TOKEN before starting" in result.stderr
