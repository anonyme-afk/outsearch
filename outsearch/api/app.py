"""Small REST API exposing health, search, extract and research.

The MCP server is the primary interface; this REST surface is useful for demos,
health probes and non-MCP integrations.
"""

from __future__ import annotations

import hmac
from contextlib import asynccontextmanager
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..config import Config
from ..engine import OutsearchEngine
from ..errors import OutsearchError


def build_api(config: Config | None = None) -> Starlette:
    cfg = config or Config.load()
    state: dict[str, Any] = {"engine": None}

    def engine() -> OutsearchEngine:
        if state["engine"] is None:
            state["engine"] = OutsearchEngine(cfg)
        return state["engine"]

    def _error(exc: Exception) -> JSONResponse:
        if isinstance(exc, OutsearchError):
            return JSONResponse(exc.to_dict(), status_code=400 if exc.code in {"validation_error", "security_error", "unsafe_url"} else 502)
        return JSONResponse({"code": "internal_error", "message": str(exc)}, status_code=500)

    def _authorized(request: Request) -> bool:
        token = cfg.server.bearer_token
        if not token:
            return True
        header = request.headers.get("authorization", "")
        return hmac.compare_digest(header, f"Bearer {token}")

    def _unauthorized() -> JSONResponse:
        return JSONResponse({"code": "unauthorized", "message": "Bearer token required"}, status_code=401)

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": "outsearch", "version": "0.1.0"})

    async def demo_page(_: Request):
        from pathlib import Path

        from starlette.responses import FileResponse, HTMLResponse

        demo = Path(__file__).resolve().parents[2] / "docs" / "demo.html"
        if demo.is_file():
            return FileResponse(demo, media_type="text/html")
        return HTMLResponse("<h1>outsearch</h1><p>docs/demo.html not found in this installation.</p>", status_code=404)

    async def search(request: Request) -> JSONResponse:
        if not _authorized(request):
            return _unauthorized()
        try:
            body = await request.json()
            result = await engine().web_search(
                str(body.get("query", "")),
                limit=int(body.get("limit", 10)),
                freshness=str(body.get("freshness", "any")),
                domains=body.get("domains"),
                providers=body.get("providers"),
                include_content=bool(body.get("include_content", False)),
                format=str(body.get("format", "json")),
                max_tokens=int(body.get("max_tokens", 4000)),
            )
            return JSONResponse(result)
        except Exception as exc:
            return _error(exc)

    async def extract(request: Request) -> JSONResponse:
        if not _authorized(request):
            return _unauthorized()
        try:
            body = await request.json()
            result = await engine().web_extract(
                str(body.get("url", "")),
                render_js=bool(body.get("render_js", False)),
                include_links=bool(body.get("include_links", True)),
                max_chars=int(body.get("max_chars", 20000)),
            )
            return JSONResponse(result)
        except Exception as exc:
            return _error(exc)

    async def research(request: Request) -> JSONResponse:
        if not _authorized(request):
            return _unauthorized()
        try:
            body = await request.json()
            result = await engine().research(
                str(body.get("question", "")),
                max_subqueries=int(body.get("max_subqueries", 5)),
                max_sources=int(body.get("max_sources", 8)),
                time_budget_s=float(body.get("time_budget_s", 60)),
            )
            return JSONResponse(result)
        except Exception as exc:
            return _error(exc)

    @asynccontextmanager
    async def lifespan(_: Starlette):
        try:
            yield
        finally:
            current = state.get("engine")
            if current is not None:
                try:
                    await current.close()
                except Exception:
                    pass

    app = Starlette(
        lifespan=lifespan,
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/demo", demo_page, methods=["GET"]),
            Route("/v1/search", search, methods=["POST"]),
            Route("/v1/extract", extract, methods=["POST"]),
            Route("/v1/research", research, methods=["POST"]),
        ]
    )
    origins = list(cfg.server.allow_origins) if cfg.server.allow_origins else ["http://localhost:8000", "http://127.0.0.1:8000", "null"]
    from starlette.middleware.cors import CORSMiddleware

    return CORSMiddleware(
        app,
        allow_origins=origins,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )
