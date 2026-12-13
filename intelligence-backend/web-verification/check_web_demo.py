"""Exercise the demo OAuth exchange and actual Freedium MCP tool locally."""

import asyncio
import base64
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import parse_qs, urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

origin = "http://127.0.0.1:18521"
resource = origin + "/mcp"
run = uuid.uuid4().hex
approval = Path(f"approve-{run}.txt")
redirect = "https://chatgpt.com/connector_platform_oauth_redirect"
config = {**os.environ, "FREEDIUM_WEB_DEMO_ORIGIN": origin, "FREEDIUM_WEB_DEMO_RUN": run, "FREEDIUM_WEB_DEMO_PORT": "18521"}
server = subprocess.Popen([sys.executable, "serve_web_demo.py"], env=config)
try:
    with httpx.Client(trust_env=False, timeout=3) as http:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if server.poll() is not None:
                raise SystemExit(f"Server exited: {server.returncode}")
            try:
                unauthorized = http.get(resource)
                break
            except (httpx.ConnectError, httpx.ConnectTimeout):
                time.sleep(0.2)
        else:
            raise SystemExit("Local OAuth service did not start.")
        assert unauthorized.status_code == 401
        protected = http.get(origin + "/.well-known/oauth-protected-resource/mcp").raise_for_status().json()
        assert protected["resource"] == resource
        issuer = http.get(origin + "/.well-known/oauth-authorization-server").raise_for_status().json()
        assert "S256" in issuer["code_challenge_methods_supported"]
        client_metadata = {
            "redirect_uris": [redirect], "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "scope": "news:read",
        }
        rejected = http.post(issuer["registration_endpoint"], json={**client_metadata, "redirect_uris": ["https://example.org/callback"]})
        assert rejected.status_code == 400
        registration = http.post(issuer["registration_endpoint"], json=client_metadata)
        if registration.is_error:
            raise RuntimeError(registration.json().get("error_description"))
        client = registration.json()
        verifier = token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = token_urlsafe(24)
        response = http.get(issuer["authorization_endpoint"], params={
            "client_id": client["client_id"], "response_type": "code", "redirect_uri": redirect,
            "code_challenge": challenge, "code_challenge_method": "S256", "scope": "news:read",
            "resource": resource, "state": state,
        })
        assert response.status_code in (302, 303)
        consent = response.headers["location"]
        assert consent.startswith(origin + "/approve/")
        page = http.get(consent)
        assert page.status_code == 200 and page.headers["referrer-policy"] == "strict-origin"
        assert "form-action 'self' https://chatgpt.com;" in page.headers["content-security-policy"]
        assert http.post(consent, headers={"Origin": origin}).status_code == 403
        approval.write_text(consent.rsplit("/", 1)[-1])
        assert http.post(consent, headers={"Origin": "https://example.org"}).status_code == 403
        assert http.post(consent, headers={"Origin": "null", "Sec-Fetch-Site": "cross-site"}).status_code == 403
        response = http.post(consent, headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"})
        assert response.status_code == 303
        assert http.post(consent, headers={"Origin": origin}).status_code == 410
        data = parse_qs(urlsplit(response.headers["location"]).query)
        assert data["state"] == [state]
        token_payload = {
            "client_id": client["client_id"], "grant_type": "authorization_code", "code": data["code"][0],
            "redirect_uri": redirect, "resource": resource,
        }
        assert http.post(issuer["token_endpoint"], data={**token_payload, "code_verifier": token_urlsafe(48)}).status_code == 400
        data = {**token_payload, "code_verifier": verifier}
        token = http.post(issuer["token_endpoint"], data=data).raise_for_status().json()["access_token"]
        assert http.post(issuer["token_endpoint"], data=data).status_code == 400

    async def query():
        async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, trust_env=False) as http:
            async with streamable_http_client(resource, http_client=http) as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    assert len(tools.tools) == 5
                    result = await session.call_tool("get_news_by_publisher", {"publisher": "Bloomberg"})
                    assert not result.isError and len(result.content) == 1
                    item = json.loads(result.content[0].text)
                    assert item["publisher"] == "Bloomberg" and item["entitlement"] == "simulated"
                    print("PASS: unauthenticated access denied, OAuth metadata and consent, callback and PKCE validation, code replay denied, authenticated Bloomberg MCP lookup.")

    asyncio.run(query())
finally:
    server.terminate()
    server.wait(timeout=10)
    approval.unlink(missing_ok=True)
