"""Streamable HTTP transport wrapper for the MCP server, with optional bearer auth."""

from __future__ import annotations

import hmac
from typing import Any

from ..config import Config


def _auth_middleware(app: Any, token: str) -> Any:
    """ASGI middleware requiring ``Authorization: Bearer <token>`` except on /health."""

    async def middleware(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path == "/health":
            await app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        authorization = headers.get(b"authorization", b"").decode("latin-1")
        if not hmac.compare_digest(authorization, f"Bearer {token}"):
            body = b'{"error":"unauthorized","detail":"Bearer token required"}'
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"www-authenticate", b"Bearer"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await app(scope, receive, send)

    return middleware


def build_http_app(server: Any, config: Config) -> Any:
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        host=config.server.host,
        stateless_http=False,
        json_response=False,
        max_request_body_size=4 * 1024 * 1024,
    )
    token = config.server.bearer_token
    if token:
        app = _auth_middleware(app, token)
    return app


def run_http_server(server: Any, config: Config, *, host: str, port: int) -> None:
    import uvicorn

    app = build_http_app(server, config)
    uvicorn.run(app, host=host, port=port, log_level="info")
