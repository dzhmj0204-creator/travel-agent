from __future__ import annotations

from urllib.parse import quote

from fastapi.responses import JSONResponse, RedirectResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


PUBLIC_PATHS = {
    "/login",
    "/auth/login",
    "/health",
    "/favicon.ico",
    "/manifest.webmanifest",
    "/sw.js",
}
PUBLIC_PREFIXES = ("/static/",)
JSON_PATH_PREFIXES = ("/trips", "/docs", "/redoc", "/openapi.json")


CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "img-src 'self' data:; "
    "manifest-src 'self'; "
    "object-src 'none'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "worker-src 'self'"
)


class SecurityHeadersMiddleware:
    """Attach conservative browser hardening headers to every response."""

    def __init__(self, app: ASGIApp, *, https_enabled: bool) -> None:
        self.app = app
        self.https_enabled = https_enabled

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "no-referrer")
                headers.setdefault(
                    "Permissions-Policy",
                    "geolocation=(), microphone=(), camera=()",
                )
                headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
                if self.https_enabled:
                    headers.setdefault(
                        "Strict-Transport-Security",
                        "max-age=15552000; includeSubDomains",
                    )
                if path == "/" or path.startswith(("/trips", "/auth", "/login")):
                    headers.setdefault("Cache-Control", "no-store")
                elif path == "/health":
                    headers.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_wrapper)


class AuthGateMiddleware:
    """Require a signed session for HTML, API, OpenAPI and SSE routes."""

    def __init__(self, app: ASGIApp, *, username: str) -> None:
        self.app = app
        self.username = username

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
            await self.app(scope, receive, send)
            return

        session = scope.get("session") or {}
        if session.get("user") == self.username:
            await self.app(scope, receive, send)
            return

        if path.startswith(JSON_PATH_PREFIXES):
            response = JSONResponse(
                status_code=401,
                content={"code": "UNAUTHORIZED", "message": "请先登录"},
                headers={"WWW-Authenticate": "Session"},
            )
        else:
            next_path = scope.get("raw_path", path.encode("utf-8")).decode(
                "utf-8", "ignore"
            )
            response = RedirectResponse(
                url=f"/login?next={quote(next_path, safe='/')}",
                status_code=303,
            )
        await response(scope, receive, send)
