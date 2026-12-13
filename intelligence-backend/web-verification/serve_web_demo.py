"""One-time web verification of the real Freedium tools against isolated demo data."""

import asyncio
import json
import os
import re
import sys
from pathlib import Path
from secrets import token_urlsafe
from time import time
from urllib.parse import urlsplit

import uvicorn
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import OAuthToken
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

SCOPE = "news:read"
TOKEN_SECONDS = 900
CALLBACK = re.compile(r"https://chatgpt\.com/(?:connector_platform_oauth_redirect|connector/oauth/[A-Za-z0-9_-]+)\Z")
HTML_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; form-action 'self' https://chatgpt.com; frame-ancestors 'none'; base-uri 'none'",
    "Referrer-Policy": "strict-origin",
}


class DemoAuthorization:
    def __init__(self, origin, approval_file):
        self.origin = origin
        self.resource = origin + "/mcp"
        self.approval_file = approval_file
        self.clients = {}
        self.pending = {}
        self.codes = {}
        self.tokens = {}
        self.approved = False

    async def get_client(self, client_id):
        return self.clients.get(client_id)

    async def register_client(self, client):
        if not all(CALLBACK.fullmatch(str(uri)) for uri in client.redirect_uris or ()):
            raise RegistrationError("invalid_redirect_uri", "Use a registered ChatGPT callback.")
        if not client.redirect_uris:
            raise RegistrationError("invalid_redirect_uri", "A ChatGPT callback is required.")
        if len(self.clients) >= 20:
            raise RegistrationError("invalid_client_metadata", "Demo registration limit reached.")
        self.clients[client.client_id] = client

    async def authorize(self, client, params: AuthorizationParams):
        if self.approved:
            raise AuthorizeError("access_denied", "The one-time demo approval was already used.")
        if params.resource not in (None, self.resource):
            raise AuthorizeError("invalid_request", "The OAuth resource must be the Freedium MCP endpoint.")
        if params.scopes and set(params.scopes) != {SCOPE}:
            raise AuthorizeError("invalid_scope", "Only read access to simulated news is available.")
        if len(self.pending) >= 20:
            self.pending = {k: v for k, v in self.pending.items() if v[2] > time()}
        if len(self.pending) >= 20:
            raise AuthorizeError("temporarily_unavailable", "Too many pending demo requests.")
        handle = token_urlsafe(24)
        self.pending[handle] = client.client_id, params, time() + 300
        return f"{self.origin}/approve/{handle}"

    async def load_authorization_code(self, client, authorization_code):
        code = self.codes.get(authorization_code)
        return code if code and code.client_id == client.client_id else None

    async def exchange_authorization_code(self, client, authorization_code):
        code = self.codes.pop(authorization_code.code, None)
        if code is None or code.client_id != client.client_id or code.expires_at <= time():
            raise TokenError("invalid_grant", "Invalid or expired demo authorization.")
        token = token_urlsafe(32)
        self.tokens[token] = AccessToken(
            token=token, client_id=client.client_id, scopes=code.scopes,
            expires_at=int(time()) + TOKEN_SECONDS, resource=self.resource, subject="freedium-demo",
        )
        return OAuthToken(access_token=token, scope=SCOPE, expires_in=TOKEN_SECONDS)

    async def load_access_token(self, token):
        entry = self.tokens.get(token)
        return entry if entry and entry.expires_at > time() else None

    async def load_refresh_token(self, client, refresh_token):
        return None

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        raise TokenError("invalid_grant", "The demo does not issue refresh tokens.")

    async def revoke_token(self, token):
        self.tokens.pop(token.token, None)

    async def consent(self, request: Request):
        handle = request.path_params["handle"]
        pending = self.pending.get(handle)
        if self.approved or pending is None or pending[2] <= time():
            return Response("This demo authorization has expired.", status_code=410)
        if request.method == "GET":
            return HTMLResponse(
                '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                '<title>Freedium 模拟新闻授权</title><h1>Freedium 模拟新闻授权</h1>'
                '<p>此授权允许 ChatGPT 查询七家出版商的模拟新闻，15 分钟后失效。</p>'
                '<form method="post"><button type="submit">授权读取模拟新闻</button></form></html>',
                headers=HTML_HEADERS,
            )
        offered_origin = request.headers.get("origin")
        same_origin_navigation = (
            offered_origin in (None, "null") and request.headers.get("sec-fetch-site") == "same-origin"
        )
        if offered_origin != self.origin and not same_origin_navigation:
            return Response("Invalid approval origin.", status_code=403)
        if not self.approval_file.exists() or self.approval_file.read_text().strip() != handle:
            return Response("The local owner has not approved this request.", status_code=403)
        self.approval_file.unlink()
        self.approved = True
        client_id, params, _ = self.pending.pop(handle)
        code = token_urlsafe(32)
        self.codes[code] = AuthorizationCode(
            code=code, scopes=[SCOPE], expires_at=time() + 120, client_id=client_id,
            code_challenge=params.code_challenge, redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=self.resource, subject="freedium-demo",
        )
        return RedirectResponse(
            construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state),
            status_code=303, headers={**HTML_HEADERS, "Referrer-Policy": "no-referrer"},
        )


def build_server():
    origin = os.environ["FREEDIUM_WEB_DEMO_ORIGIN"].rstrip("/")
    host = urlsplit(origin).netloc
    folder = Path(__file__).resolve().parent
    supervisor_id = os.environ["FREEDIUM_WEB_DEMO_RUN"]
    if not re.fullmatch(r"[a-f0-9]{32}", supervisor_id):
        raise ValueError("Invalid demo run identifier")

    backend = folder.parent
    if not (backend / "app" / "mcp_server.py").is_file():
        backend = folder.parent / "freedium" / "intelligence-backend"
    os.chdir(folder)
    sys.path.insert(0, str(backend))
    os.environ.update(
        DEMO_MODE="true", OPENAI_API_KEY="", WECHAT_WEBHOOK="", INTELLIGENCE_ADMIN_TOKEN="", MCP_BEARER_TOKEN="",
        DATABASE_URL=f"sqlite:///{(folder / 'web-demo.db').as_posix()}",
        **{f"RSS_{key}": "" for key in ("MEDIUM", "NYT", "WASHINGTON_POST", "BLOOMBERG", "REUTERS", "ECONOMIST", "FT")},
    )
    from app.db import Base, engine
    from app.mcp_server import (
        get_breaking_news, get_latest_news, get_monitor_status, get_news_by_publisher, search_news,
    )
    from app.service import seed_demo

    Base.metadata.create_all(bind=engine)
    asyncio.run(seed_demo())

    authorization = DemoAuthorization(origin, folder / f"approve-{supervisor_id}.txt")
    app = FastMCP(
        "Freedium Intelligence Demo",
        instructions="Use these read-only tools only to query labeled simulated news.",
        json_response=True, stateless_http=True,
        auth_server_provider=authorization,
        auth=AuthSettings(
            issuer_url=origin, resource_server_url=authorization.resource,
            validate_token_resource=True, required_scopes=[SCOPE],
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE],
            ),
        ),
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=[host], allowed_origins=[origin],
        ),
    )
    app.custom_route("/approve/{handle}", methods=["GET", "POST"])(authorization.consent)
    public_key = os.environ.get("FREEDIUM_WEB_DEMO_CONTROL_PUBKEY")
    if public_key:
        verifier = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key))

        @app.custom_route("/validation-control", methods=["POST"])
        async def control(request: Request):
            length = request.headers.get("content-length", "")
            if not length.isdigit() or not 0 < int(length) <= 512:
                return Response(status_code=400)
            body = await request.body()
            try:
                signature = bytes.fromhex(request.headers.get("x-freedium-signature", ""))
                verifier.verify(signature, body)
                command = json.loads(body)
            except (InvalidSignature, ValueError):
                return Response(status_code=403)
            if not isinstance(command, dict):
                return Response(status_code=400)
            if command.get("origin") != origin or command.get("run_id") != supervisor_id:
                return Response(status_code=403)
            if command.get("action") == "stop":
                (folder / f"stop-{supervisor_id}").touch()
                return Response(status_code=204)
            if command.get("action") != "approve" or authorization.approved:
                return Response(status_code=409)
            handle = command.get("handle")
            if not isinstance(handle, str) or handle not in authorization.pending:
                return Response(status_code=404)
            if authorization.pending[handle][2] <= time():
                return Response(status_code=410)
            authorization.approval_file.write_text(handle)
            return Response(status_code=204)

    annotations = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    app.add_tool(get_latest_news, annotations=annotations)
    app.add_tool(get_monitor_status, annotations=annotations)
    app.add_tool(get_breaking_news, annotations=annotations)
    app.add_tool(search_news, annotations=annotations)

    @app.tool(name="get_news_by_publisher", annotations=annotations)
    def lookup_publisher(publisher: str, limit: int = 20):
        """Query Freedium simulated news by publication, including Bloomberg."""
        result = get_news_by_publisher(publisher, limit)
        if publisher.strip().casefold() == "bloomberg" and len(result) == 1:
            item = result[0]
            if (item.get("publisher") == "Bloomberg" and item.get("entitlement") == "simulated"
                    and "原油供应紧急事件情景" in item.get("title_zh", "")):
                print("Authenticated Bloomberg lookup: 1 result(s)", flush=True)
        return result

    return app.streamable_http_app()


if __name__ == "__main__":
    uvicorn.run(
        build_server(), host="127.0.0.1", port=int(os.environ.get("FREEDIUM_WEB_DEMO_PORT", "8521")),
        access_log=False, log_level="warning",
    )
