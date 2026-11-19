"""Shared local-only security boundary for Admin product surfaces."""

from __future__ import annotations

import hmac
import ipaddress
import secrets
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response

ADMIN_CSRF_COOKIE_NAME = "dipo_admin_csrf"
ADMIN_CSRF_HEADER_NAME = "x-dipo-csrf"
_MUTATING_METHODS = frozenset({"POST", "PUT", "DELETE", "PATCH"})
_ADMIN_CSRF_TOKEN: str = secrets.token_urlsafe(32)


def get_admin_csrf_token() -> str:
    """Return the per-boot Admin CSRF token."""
    return _ADMIN_CSRF_TOKEN


def attach_admin_csrf_cookie(response: Response) -> Response:
    """Attach the per-boot HttpOnly SameSite=Strict Admin CSRF cookie."""
    response.set_cookie(
        key=ADMIN_CSRF_COOKIE_NAME,
        value=_ADMIN_CSRF_TOKEN,
        httponly=True,
        samesite="strict",
        path="/admin",
    )
    return response


def _is_loopback_host(host: str | None) -> bool:
    if host is None:
        return False
    normalized = host.strip().strip("[]").lower()
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _default_port_for_scheme(scheme: str | None) -> int:
    return 443 if (scheme or "").lower() == "https" else 80


def _parse_authority(authority: str | None, *, default_scheme: str = "http") -> tuple[str, int] | None:
    if not authority:
        return None
    try:
        parsed = urlsplit(f"//{authority}")
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or not _is_loopback_host(parsed.hostname)
    ):
        return None
    assert parsed.hostname is not None
    effective_port = port if port is not None else _default_port_for_scheme(default_scheme)
    return parsed.hostname.lower(), effective_port


def _parse_origin_like(value: str, *, allow_path: bool = False) -> tuple[str, str, int] | None:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
        or not _is_loopback_host(parsed.hostname)
    ):
        return None
    if not allow_path and (parsed.path or parsed.query or parsed.fragment):
        return None
    assert parsed.hostname is not None
    effective_port = port if port is not None else _default_port_for_scheme(parsed.scheme)
    return parsed.scheme.lower(), parsed.hostname.lower(), effective_port


def _origin_is_local(
    origin: str | None,
    *,
    expected_scheme: str | None = None,
    expected_port: int | None = None,
    require_exact_port: bool = True,
) -> bool:
    if not origin:
        return True
    parsed = _parse_origin_like(origin, allow_path=False)
    if parsed is None:
        return False
    scheme, _host, port = parsed
    if expected_scheme and scheme != expected_scheme.lower():
        return False
    if require_exact_port and expected_port is not None and port != expected_port:
        return False
    return True


def _referer_is_local(
    referer: str | None,
    *,
    expected_scheme: str | None = None,
    expected_port: int | None = None,
) -> bool:
    if not referer:
        return True
    parsed = _parse_origin_like(referer, allow_path=True)
    if parsed is None:
        return False
    scheme, _host, port = parsed
    if expected_scheme and scheme != expected_scheme.lower():
        return False
    if expected_port is not None and port != expected_port:
        return False
    return True


def _authority_is_local(authority: str | None) -> bool:
    return _parse_authority(authority) is not None


def _verify_admin_csrf(request: Request) -> None:
    cookie_token = request.cookies.get(ADMIN_CSRF_COOKIE_NAME, "")
    header_token = request.headers.get(ADMIN_CSRF_HEADER_NAME, "")
    expected = _ADMIN_CSRF_TOKEN
    if (
        not cookie_token
        or not header_token
        or not hmac.compare_digest(cookie_token, expected)
        or not hmac.compare_digest(header_token, expected)
    ):
        raise HTTPException(
            status_code=403,
            detail="Missing or invalid Admin CSRF token",
        )


def require_loopback_admin(
    request: Request,
    *,
    allow_cross_port_origin: bool = False,
) -> None:
    """Allow Admin access only from the local machine with strict origin & CSRF protection."""

    client_host = request.client.host if request.client else None
    if not _is_loopback_host(client_host):
        raise HTTPException(status_code=403, detail="Admin UI is local-only")

    request_scheme = (request.url.scheme or "http").lower()
    authority = _parse_authority(
        request.headers.get("host"),
        default_scheme=request_scheme,
    )
    if authority is None:
        raise HTTPException(status_code=403, detail="Admin UI is local-only")

    _expected_host, expected_port = authority
    is_mutating = request.method.upper() in _MUTATING_METHODS
    require_exact_port = is_mutating or not allow_cross_port_origin

    origin = request.headers.get("origin")
    if not _origin_is_local(
        origin,
        expected_scheme=request_scheme if require_exact_port else None,
        expected_port=expected_port,
        require_exact_port=require_exact_port,
    ):
        raise HTTPException(
            status_code=403,
            detail="Cross-origin Admin request denied",
        )

    referer = request.headers.get("referer")
    if is_mutating and not _referer_is_local(
        referer,
        expected_scheme=request_scheme,
        expected_port=expected_port,
    ):
        raise HTTPException(
            status_code=403,
            detail="Cross-origin Admin referer denied",
        )

    if is_mutating:
        _verify_admin_csrf(request)
