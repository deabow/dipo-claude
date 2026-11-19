"""Phase 1 unit tests: Security Hardening, Provider Fixes, Python 3.12+ & Rebrand."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock


def _run_coro(coro):
    try:
        coro.send(None)
    except StopIteration as stop:
        return stop.value
    raise RuntimeError("Coroutine yielded unexpectedly")

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from free_claude_code.api.admin_cache import AdminNoStoreMiddleware
from free_claude_code.api.admin_security import (
    ADMIN_CSRF_COOKIE_NAME,
    ADMIN_CSRF_HEADER_NAME,
    get_admin_csrf_token,
    require_loopback_admin,
)
from free_claude_code.config.env_files import verified_checkout_env_path
from free_claude_code.config.env_migrations import consolidate_managed_config
from free_claude_code.config.settings import Settings
from free_claude_code.core.anthropic.models import MessagesRequest
from free_claude_code.messaging.platforms.discord_inbound import (
    is_discord_event_authorized,
    parse_allowed_channels,
    parse_allowed_user_ids,
)
from free_claude_code.messaging.platforms.telegram import TelegramRuntime
from free_claude_code.messaging.platforms.telegram_inbound import (
    is_authorized_telegram_user,
    telegram_text_message_from_update,
    telegram_voice_request_from_update,
)
from free_claude_code.providers.deepseek.client import DeepSeekChatBehavior, _PROFILE as DEEPSEEK_PROFILE
from free_claude_code.providers.nvidia_nim.client import NvidiaNimChatBehavior


def _make_request(
    *,
    method: str = "POST",
    path: str = "/admin/api/memories",
    host: str = "127.0.0.1:8082",
    client_host: str = "127.0.0.1",
    origin: str | None = None,
    referer: str | None = None,
    csrf_cookie: str | None = None,
    csrf_header: str | None = None,
) -> Request:
    headers: list[tuple[bytes, bytes]] = [(b"host", host.encode("utf-8"))]
    if origin is not None:
        headers.append((b"origin", origin.encode("utf-8")))
    if referer is not None:
        headers.append((b"referer", referer.encode("utf-8")))
    if csrf_header is not None:
        headers.append((ADMIN_CSRF_HEADER_NAME.encode("utf-8"), csrf_header.encode("utf-8")))
    if csrf_cookie is not None:
        headers.append(
            (b"cookie", f"{ADMIN_CSRF_COOKIE_NAME}={csrf_cookie}".encode("utf-8"))
        )
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": headers,
            "client": (client_host, 51234),
            "scheme": "http",
            "server": ("127.0.0.1", 8082),
            "query_string": b"",
        }
    )


def test_deepseek_and_nvidia_nim_accept_request_headers() -> None:
    req = MessagesRequest.model_validate(
        {
            "model": "deepseek-chat",
            "messages": [{"role": "user", "content": "Write a hello world function."}],
        }
    )
    headers = {"claude-session-id": "sess-123"}

    ds_body = DeepSeekChatBehavior(DEEPSEEK_PROFILE).build_messages_body(
        req,
        request_headers=headers,
    )
    assert ds_body["model"] == "deepseek-chat"
    assert ds_body["messages"][0]["role"] == "user"

    nim_req = MessagesRequest.model_validate(
        {
            "model": "meta/llama-3.3-70b-instruct",
            "messages": [{"role": "user", "content": "Hello NIM"}],
        }
    )
    nim_body = NvidiaNimChatBehavior().build_messages_body(
        nim_req,
        request_headers=headers,
    )
    assert nim_body["model"] == "meta/llama-3.3-70b-instruct"
    assert nim_body["messages"][0]["role"] == "user"


def test_settings_safe_host_and_auto_enforced_non_loopback_auth(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    s = Settings()
    assert s.host == "127.0.0.1"
    assert s.proxy_auth_enabled is False
    assert s.proxy_auth_token != "freecc"
    assert len(s.proxy_auth_token) == 64

    # Binding to 0.0.0.0 or external IP forces proxy_auth_enabled=True
    s_lan = Settings(HOST="0.0.0.0", PROXY_AUTH_ENABLED=False)
    assert s_lan.proxy_auth_enabled is True

    s_ext = Settings(HOST="192.168.1.50", PROXY_AUTH_ENABLED=False)
    assert s_ext.proxy_auth_enabled is True

    # First-boot consolidation generates and persists a random 64-hex token
    env_file = tmp_path / ".fcc" / ".env"
    monkeypatch.setattr(
        "free_claude_code.config.env_migrations.managed_env_path",
        lambda: env_file,
    )
    monkeypatch.setattr(
        "free_claude_code.config.env_migrations._legacy_base_path",
        lambda: None,
    )
    result = consolidate_managed_config({})
    assert result.changed is True
    assert env_file.is_file()
    text = env_file.read_text(encoding="utf-8")
    assert "ANTHROPIC_AUTH_TOKEN=" in text
    assert "freecc" not in text


def test_admin_cross_port_origin_referer_and_csrf_protection() -> None:
    token = get_admin_csrf_token()

    # Cross-port localhost origin (e.g., localhost:3000 -> 127.0.0.1:8082) must be rejected
    cross_port_req = _make_request(
        method="POST",
        origin="http://localhost:3000",
        csrf_cookie=token,
        csrf_header=token,
    )
    with pytest.raises(HTTPException) as exc:
        require_loopback_admin(cross_port_req)
    assert exc.value.status_code == 403

    # Cross-port Referer on mutating request must be rejected
    cross_referer_req = _make_request(
        method="POST",
        referer="http://127.0.0.1:5173/evil",
        csrf_cookie=token,
        csrf_header=token,
    )
    with pytest.raises(HTTPException) as exc:
        require_loopback_admin(cross_referer_req)
    assert exc.value.status_code == 403

    # Missing CSRF header or cookie on mutation must be rejected
    no_csrf_req = _make_request(method="POST", origin="http://127.0.0.1:8082")
    with pytest.raises(HTTPException) as exc:
        require_loopback_admin(no_csrf_req)
    assert exc.value.status_code == 403

    bad_csrf_req = _make_request(
        method="DELETE",
        origin="http://127.0.0.1:8082",
        csrf_cookie=token,
        csrf_header="wrong-token",
    )
    with pytest.raises(HTTPException) as exc:
        require_loopback_admin(bad_csrf_req)
    assert exc.value.status_code == 403

    # Valid same-port origin + matching CSRF cookie & header passes
    valid_req = _make_request(
        method="POST",
        origin="http://127.0.0.1:8082",
        referer="http://127.0.0.1:8082/admin/memory",
        csrf_cookie=token,
        csrf_header=token,
    )
    require_loopback_admin(valid_req)


def test_admin_security_headers_middleware() -> None:
    captured_headers: dict[str, str] = {}

    async def dummy_app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/html")],
            }
        )
        await send({"type": "http.response.body", "body": b"ok"})

    async def capture_send(message):
        if message["type"] == "http.response.start":
            for k, v in message["headers"]:
                captured_headers[k.decode("latin-1").lower()] = v.decode("latin-1")

    middleware = AdminNoStoreMiddleware(dummy_app)
    _run_coro(
        middleware(
            {"type": "http", "path": "/admin/memory"},
            AsyncMock(),
            capture_send,
        )
    )
    assert captured_headers["x-frame-options"] == "DENY"
    assert captured_headers["x-content-type-options"] == "nosniff"
    assert captured_headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in captured_headers["content-security-policy"]
    assert captured_headers["cache-control"] == "no-store"


def test_telegram_fail_closed_and_start_command_isolation() -> None:
    assert is_authorized_telegram_user("12345", None) is False
    assert is_authorized_telegram_user("12345", "") is False
    assert is_authorized_telegram_user("99999", "12345") is False
    assert is_authorized_telegram_user("12345", "12345") is True
    assert is_authorized_telegram_user("67890", "12345, 67890") is True

    fake_update = SimpleNamespace(
        message=SimpleNamespace(
            text="run rm -rf /",
            message_id=10,
            reply_to_message=None,
            message_thread_id=None,
            voice=SimpleNamespace(file_id="v1", mime_type="audio/ogg"),
            reply_text=AsyncMock(),
        ),
        effective_user=SimpleNamespace(id=55555),
        effective_chat=SimpleNamespace(id=55555),
    )

    # Unset allowed_user_id must reject BOTH text and voice (fail-closed)
    assert (
        telegram_text_message_from_update(
            fake_update,  # type: ignore[arg-type]
            allowed_user_id=None,
            log_raw_messaging_content=False,
        )
        is None
    )
    assert (
        telegram_voice_request_from_update(
            fake_update,  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            allowed_user_id=None,
        )
        is None
    )

    # /start must reject unauthorized users and NEVER forward /start as a CLI prompt
    runtime = object.__new__(TelegramRuntime)
    runtime.allowed_user_id = None
    runtime._on_telegram_message = AsyncMock()  # type: ignore[method-assign]
    _run_coro(runtime._on_start_command(fake_update, SimpleNamespace()))  # type: ignore[arg-type]
    fake_update.message.reply_text.assert_not_awaited()
    runtime._on_telegram_message.assert_not_awaited()

    # Authorized /start replies once and still NEVER forwards /start to Claude CLI
    runtime.allowed_user_id = "55555"
    _run_coro(runtime._on_start_command(fake_update, SimpleNamespace()))  # type: ignore[arg-type]
    fake_update.message.reply_text.assert_awaited_once()
    runtime._on_telegram_message.assert_not_awaited()


def test_discord_fail_closed_and_user_allowlist() -> None:
    # Fail-closed when neither channels nor users are configured
    assert (
        is_discord_event_authorized(
            "chan-1",
            "user-1",
            allowed_channel_ids=set(),
            allowed_user_ids=set(),
        )
        is False
    )

    channels = parse_allowed_channels("chan-1, chan-2")
    users = parse_allowed_user_ids("user-1")

    assert (
        is_discord_event_authorized(
            "chan-1",
            "user-1",
            allowed_channel_ids=channels,
            allowed_user_ids=users,
        )
        is True
    )
    assert (
        is_discord_event_authorized(
            "chan-1",
            "user-2",
            allowed_channel_ids=channels,
            allowed_user_ids=users,
        )
        is False
    )
    assert (
        is_discord_event_authorized(
            "chan-9",
            "user-1",
            allowed_channel_ids=channels,
            allowed_user_ids=users,
        )
        is False
    )


def test_python_312_ast_compatibility_and_clean_rebrand() -> None:
    repo_root = Path(__file__).resolve().parents[2]

    # Zero YOUR_GITHUB_USERNAME placeholders in production/docs files
    for rel in (
        "pyproject.toml",
        "README.md",
        "src/free_claude_code/api/admin_static/index.html",
    ):
        content = (repo_root / rel).read_text(encoding="utf-8")
        assert "YOUR_GITHUB_USERNAME" not in content, f"Leftover placeholder in {rel}"

    # Every file in src/free_claude_code parses cleanly under Python 3.12 grammar
    for py_file in (repo_root / "src" / "free_claude_code").rglob("*.py"):
        ast.parse(
            py_file.read_text(encoding="utf-8"),
            filename=str(py_file),
            feature_version=(3, 12),
        )

    # Checkout env discovery accepts dipo-claude-code pyproject metadata
    _ = verified_checkout_env_path()
