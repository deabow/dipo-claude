"""Admin response cache and browser security headers policy."""

from __future__ import annotations

from fastapi import Response
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_ADMIN_CACHE_CONTROL = "no-store"
_ADMIN_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https:; "
    "connect-src 'self'; "
    "font-src 'self' data:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)


class AdminNoStoreMiddleware:
    """Prevent browsers from caching admin responses and enforce hardening headers."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        path = scope.get("path", "")
        is_admin = _is_admin_path(path)

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = dict(message)
                raw_headers = list(message.get("headers", ()))
                headers = MutableHeaders(raw=raw_headers)
                _set_common_security_headers(headers)
                if is_admin:
                    _set_no_store(headers)
                    _set_admin_security_headers(headers)
                message["headers"] = raw_headers
            await send(message)

        await self._app(scope, receive, send_with_security_headers)


def attach_admin_no_store(response: Response, *, path: str) -> None:
    """Attach the policy when an outer server-error boundary bypasses middleware."""
    _set_common_security_headers(response.headers)
    if _is_admin_path(path):
        _set_no_store(response.headers)
        _set_admin_security_headers(response.headers)


def _is_admin_path(path: str) -> bool:
    return path == "/admin" or path.startswith("/admin/")


def _set_no_store(headers: MutableHeaders) -> None:
    headers["Cache-Control"] = _ADMIN_CACHE_CONTROL


def _set_common_security_headers(headers: MutableHeaders) -> None:
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("Referrer-Policy", "no-referrer")
    headers.setdefault("X-Frame-Options", "DENY")


def _set_admin_security_headers(headers: MutableHeaders) -> None:
    headers["X-Frame-Options"] = "DENY"
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Referrer-Policy"] = "no-referrer"
    headers["Content-Security-Policy"] = _ADMIN_CSP
