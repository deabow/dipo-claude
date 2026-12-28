"""Local admin UI routes and APIs."""

import ipaddress
import socket
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from time import perf_counter
from typing import cast
from urllib.parse import urlparse

import anyio
import httpx
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
)
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from loguru import logger
from pydantic import BaseModel, Field

from free_claude_code.application.connected_accounts import (
    ConnectedAccountLoginMode,
)
from free_claude_code.application.errors import ApplicationError
from free_claude_code.application.model_catalog import read_model_catalog
from free_claude_code.application.model_metadata import ProviderModelRefreshResult
from free_claude_code.checkpoints import (
    CheckpointError,
    create_checkpoint,
    diff_checkpoint,
    list_checkpoints,
    restore_checkpoint,
)
from free_claude_code.config.admin.custom_providers import CustomProviderMutation
from free_claude_code.config.admin.manifest import FIELD_BY_KEY
from free_claude_code.config.errors import ConfigConflictError
from free_claude_code.config.provider_catalog import (
    PROVIDER_CATALOG,
    ProviderAuthKind,
)
from free_claude_code.core.json_types import JsonObject, JsonValue
from free_claude_code.core.version import package_version
from free_claude_code.memory import (
    VALID_MEMORY_KINDS,
    DuplicateMemoryError,
    MemoryKind,
    get_default_memory_store,
    get_default_session_memory_cache,
)
from free_claude_code.telemetry import get_default_telemetry_store

from .admin_security import (
    attach_admin_csrf_cookie,
    get_admin_csrf_token,
    require_loopback_admin,
)
from .dependencies import get_services
from .ports import ApiServices

router = APIRouter()

STATIC_DIR = Path(__file__).resolve().parent / "admin_static"
PACKAGE_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_ADMIN_ASSET_VERSION_PLACEHOLDER = "__FCC_VERSION__"
_ADMIN_CSRF_TOKEN_PLACEHOLDER = "__DIPO_CSRF_TOKEN__"
_ADMIN_ASSET_MEDIA_TYPES = {
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}
_ADMIN_ASSET_FILENAMES = frozenset(
    {
        "admin.css",
        "admin.js",
        "form_controls.js",
        "app-icon.svg",
        "code_sessions.css",
        "code_sessions.js",
        "session_layout.css",
        "session_ui.js",
        "model_combobox.js",
        "api_key_editor.js",
        *(
            f"providers/{provider.logo_filename}"
            for provider in PROVIDER_CATALOG.values()
        ),
    }
)
LOCAL_PROVIDER_PATHS = {
    "lmstudio": "/models",
    "llamacpp": "/models",
    "ollama": "/api/tags",
}
_LOCAL_PROVIDER_CHECK_FAILURE_MESSAGE = (
    "Could not connect. Verify the URL and that the local provider is running."
)


class AdminConfigPayload(BaseModel):
    """Partial config update submitted by the admin UI."""

    values: JsonObject = Field(default_factory=dict, repr=False)
    custom_provider: CustomProviderMutation | None = None


class ConnectedAccountLoginPayload(BaseModel):
    """Interactive connected-account login selection."""

    mode: ConnectedAccountLoginMode | None = None


class AdminMemoryPayload(BaseModel):
    """Create or update a persistent memory entry from the Admin UI."""

    content: str = Field(min_length=1, max_length=16384)
    kind: str = "global"
    project_scope: str = ""
    category: str = "general"
    tags: str = ""


def _asset_path(filename: str) -> Path:
    asset_dir = PACKAGE_ASSETS_DIR if filename == "app-icon.svg" else STATIC_DIR
    path = asset_dir / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Admin asset not found")
    return path


def _asset_response(filename: str) -> FileResponse:
    path = _asset_path(filename)
    return FileResponse(path, media_type=_ADMIN_ASSET_MEDIA_TYPES[path.suffix])


def admin_page_response() -> HTMLResponse:
    template = _asset_path("index.html").read_text(encoding="utf-8")
    rendered = template.replace(
        _ADMIN_ASSET_VERSION_PLACEHOLDER, package_version()
    ).replace(_ADMIN_CSRF_TOKEN_PLACEHOLDER, get_admin_csrf_token())
    response = HTMLResponse(rendered)
    attach_admin_csrf_cookie(response)
    return response


@router.get("/admin", include_in_schema=False)
@router.get("/admin/model_config", include_in_schema=False)
@router.get("/admin/messaging", include_in_schema=False)
@router.get("/admin/integrations", include_in_schema=False)
@router.get("/admin/memory", include_in_schema=False)
def admin_page(request: Request):
    require_loopback_admin(request)
    return admin_page_response()


@router.get("/admin/assets/{version}/{filename:path}", include_in_schema=False)
async def admin_asset(version: str, filename: str, request: Request):
    require_loopback_admin(request)
    if version != package_version() or filename not in _ADMIN_ASSET_FILENAMES:
        raise HTTPException(status_code=404, detail="Admin asset not found")
    return _asset_response(filename)


@router.get("/admin/api/config")
async def get_admin_config(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await services.admin.admin_config()


@router.post("/admin/api/config/apply")
async def apply_admin_config(
    payload: AdminConfigPayload,
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    try:
        if payload.custom_provider is not None:
            return await services.admin.apply_admin_config(
                _filtered_values(payload.values), payload.custom_provider
            )
        return await services.admin.apply_admin_config(_filtered_values(payload.values))
    except ConfigConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get("/admin/api/status")
async def admin_status(
    request: Request,
    response: Response,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request, allow_cross_port_origin=True)
    # A local Admin page may reconnect after Apply changes the listening port.
    # The existing security check admits only loopback callers and origins.
    if origin := request.headers.get("origin"):
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
    return await services.admin.admin_status()


@router.get("/admin/api/providers/{provider_id}/local-status")
async def local_provider_status(
    provider_id: str, request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    if provider_id not in LOCAL_PROVIDER_PATHS:
        raise HTTPException(status_code=404, detail="Local provider not found")
    values = {
        key: entry.value or ""
        for key, entry in (await services.admin.admin_values()).items()
    }
    return await _check_local_provider(
        provider_id,
        _local_provider_url(provider_id, values),
        LOCAL_PROVIDER_PATHS[provider_id],
    )


@router.post("/admin/api/providers/{provider_id}/test")
async def test_provider(
    provider_id: str,
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await services.admin.test_provider(provider_id)


@router.get("/admin/api/providers/{provider_id}/auth")
async def connected_account_status(
    provider_id: str,
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    _require_connected_account_provider(provider_id)
    status = await services.admin.connected_account_status(provider_id)
    return _no_store(status.as_dict())


@router.post("/admin/api/providers/{provider_id}/auth/login")
async def start_connected_account_login(
    provider_id: str,
    payload: ConnectedAccountLoginPayload,
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    _require_connected_account_provider(provider_id)
    account = await services.admin.connected_account_status(provider_id)
    mode = payload.mode or account.default_login_mode
    if mode not in account.supported_login_modes:
        raise HTTPException(
            status_code=422,
            detail="Login mode is not supported by this provider.",
        )
    try:
        status = await services.admin.start_connected_account_login(provider_id, mode)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=(f"Could not start connected-account login ({type(exc).__name__})."),
        ) from exc
    return _no_store(status.as_dict())


@router.post("/admin/api/providers/{provider_id}/auth/cancel")
async def cancel_connected_account_login(
    provider_id: str,
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    _require_connected_account_provider(provider_id)
    status = await services.admin.cancel_connected_account_login(provider_id)
    return _no_store(status.as_dict())


@router.delete("/admin/api/providers/{provider_id}/auth")
async def disconnect_connected_account(
    provider_id: str,
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    _require_connected_account_provider(provider_id)
    status = await services.admin.disconnect_connected_account(provider_id)
    return _no_store(status.as_dict())


@router.get("/admin/api/models")
async def models(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return _model_options(services)


@router.get("/admin/api/integrations/claude-onboarding")
async def claude_onboarding_status(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.claude_onboarding_status)


@router.post("/admin/api/integrations/claude-onboarding/complete")
async def complete_claude_onboarding(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.complete_claude_onboarding)


@router.get("/admin/api/integrations/claude-vscode")
async def claude_vscode_status(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.claude_vscode_status)


@router.get("/admin/api/integrations/vscode-chat")
async def vscode_chat_status(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.vscode_chat_status)


@router.post("/admin/api/integrations/vscode-chat/connect")
async def connect_vscode_chat(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.connect_vscode_chat)


@router.post("/admin/api/integrations/vscode-chat/disconnect")
async def disconnect_vscode_chat(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.disconnect_vscode_chat)


@router.post("/admin/api/integrations/vscode-chat/refresh")
async def refresh_vscode_chat(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.refresh_vscode_chat)


@router.post("/admin/api/integrations/claude-vscode/connect")
async def connect_claude_vscode(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.connect_claude_vscode)


@router.post("/admin/api/integrations/claude-vscode/refresh")
async def refresh_claude_vscode(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.refresh_claude_vscode)


@router.post("/admin/api/integrations/claude-vscode/disconnect")
async def disconnect_claude_vscode(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.disconnect_claude_vscode)


@router.get("/admin/api/integrations/dsh-desktop")
async def dsh_desktop_status(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.dsh_desktop_status)


@router.post("/admin/api/integrations/dsh-desktop/connect")
async def connect_dsh_desktop(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.connect_dsh_desktop)


@router.post("/admin/api/integrations/dsh-desktop/disconnect")
async def disconnect_dsh_desktop(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.disconnect_dsh_desktop)


@router.post("/admin/api/integrations/dsh-desktop/refresh")
async def refresh_dsh_desktop(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.refresh_dsh_desktop)


@router.get("/admin/api/integrations/claude-desktop")
async def claude_desktop_status(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.claude_desktop_status)


@router.post("/admin/api/integrations/claude-desktop/connect")
async def connect_claude_desktop(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.connect_claude_desktop)


@router.post("/admin/api/integrations/claude-desktop/disconnect")
async def disconnect_claude_desktop(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.disconnect_claude_desktop)


@router.post("/admin/api/integrations/claude-desktop/refresh")
async def refresh_claude_desktop(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.refresh_claude_desktop)


@router.get("/admin/api/integrations/jetbrains-acp")
async def jetbrains_acp_status(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.jetbrains_acp_status)


@router.post("/admin/api/integrations/jetbrains-acp/connect")
async def connect_jetbrains_acp(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.connect_jetbrains_acp)


@router.post("/admin/api/integrations/jetbrains-acp/disconnect")
async def disconnect_jetbrains_acp(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.disconnect_jetbrains_acp)


@router.post("/admin/api/integrations/jetbrains-acp/refresh")
async def refresh_jetbrains_acp(
    request: Request, services: ApiServices = Depends(get_services)
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.refresh_jetbrains_acp)


@router.get("/admin/api/integrations/codex")
async def codex_integration_status(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.codex_integration_status)


@router.post("/admin/api/integrations/codex/connect")
async def connect_codex(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.connect_codex)


@router.post("/admin/api/integrations/codex/refresh")
async def refresh_codex_integration(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.refresh_codex_integration)


@router.post("/admin/api/integrations/codex/disconnect")
async def disconnect_codex(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    return await _integration_response(services.admin.disconnect_codex)


async def _integration_response(
    operation: Callable[[], Awaitable[JsonObject]],
) -> JSONResponse:
    try:
        return _no_store(await operation())
    except ApplicationError as exc:
        return JSONResponse(
            {"detail": exc.message},
            status_code=exc.status_code,
            headers={"Cache-Control": "no-store"},
        )


@router.post("/admin/api/models/refresh")
async def refresh_models(
    request: Request,
    services: ApiServices = Depends(get_services),
):
    require_loopback_admin(request)
    result = await services.admin.refresh_models()
    return _model_options(services, refresh_result=result)


@router.get("/admin/api/memories")
async def list_admin_memories(
    request: Request,
    kind: str | None = None,
    project_scope: str | None = None,
    q: str | None = None,
    limit: int = 100,
):
    require_loopback_admin(request)
    store = get_default_memory_store()
    clamped_limit = max(1, min(limit, 500))

    def _run() -> tuple[list[dict[str, object]], dict[str, object]]:
        records = store.list_memories(
            kind=kind,
            project_scope=project_scope,
            query=q,
            limit=clamped_limit,
        )
        return [record.as_dict() for record in records], dict(store.stats())

    memories, stats = await anyio.to_thread.run_sync(_run)
    return _no_store({"memories": memories, "stats": stats})


@router.post("/admin/api/memories")
async def create_admin_memory(
    payload: AdminMemoryPayload,
    request: Request,
):
    require_loopback_admin(request)
    if payload.kind not in VALID_MEMORY_KINDS:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid memory kind: {payload.kind!r}",
        )
    store = get_default_memory_store()

    def _run() -> tuple[dict[str, object], dict[str, object]]:
        record = store.upsert_memory(
            content=payload.content,
            kind=cast(MemoryKind, payload.kind),
            project_scope=payload.project_scope,
            category=payload.category,
            tags=payload.tags,
        )
        return record.as_dict(), dict(store.stats())

    try:
        memory, stats = await anyio.to_thread.run_sync(_run)
    except DuplicateMemoryError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    get_default_session_memory_cache().invalidate()
    return _no_store({"memory": memory, "stats": stats})


@router.put("/admin/api/memories/{memory_id}")
async def update_admin_memory(
    memory_id: str,
    payload: AdminMemoryPayload,
    request: Request,
):
    require_loopback_admin(request)
    if payload.kind not in VALID_MEMORY_KINDS:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid memory kind: {payload.kind!r}",
        )
    store = get_default_memory_store()

    def _run() -> tuple[dict[str, object] | None, dict[str, object]]:
        record = store.update_memory(
            memory_id,
            content=payload.content,
            kind=cast(MemoryKind, payload.kind),
            project_scope=payload.project_scope,
            category=payload.category,
            tags=payload.tags,
        )
        if record is None:
            return None, {}
        return record.as_dict(), dict(store.stats())

    try:
        memory, stats = await anyio.to_thread.run_sync(_run)
    except DuplicateMemoryError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if memory is None:
        raise HTTPException(status_code=404, detail="Memory entry not found")
    get_default_session_memory_cache().invalidate()
    return _no_store({"memory": memory, "stats": stats})


@router.delete("/admin/api/memories/{memory_id}")
async def delete_admin_memory(
    memory_id: str,
    request: Request,
):
    require_loopback_admin(request)
    store = get_default_memory_store()

    def _run() -> tuple[bool, dict[str, object]]:
        deleted = store.delete_memory(memory_id)
        if not deleted:
            return False, {}
        return True, dict(store.stats())

    deleted, stats = await anyio.to_thread.run_sync(_run)
    if not deleted:
        raise HTTPException(status_code=404, detail="Memory entry not found")
    get_default_session_memory_cache().invalidate()
    return _no_store({"deleted": True, "id": memory_id, "stats": stats})


@router.delete("/admin/api/memories")
async def clear_admin_memories(
    request: Request,
    kind: str | None = None,
    project_scope: str | None = None,
):
    require_loopback_admin(request)
    store = get_default_memory_store()

    def _run() -> tuple[int, dict[str, object]]:
        removed = store.clear_memories(kind=kind, project_scope=project_scope)
        return removed, dict(store.stats())

    removed, stats = await anyio.to_thread.run_sync(_run)
    get_default_session_memory_cache().invalidate()
    return _no_store({"cleared": removed, "stats": stats})


def _model_options(
    services: ApiServices,
    *,
    refresh_result: ProviderModelRefreshResult | None = None,
) -> JsonObject:
    catalog = read_model_catalog(services.requests)
    failed_provider_ids = (
        refresh_result.failed_provider_ids if refresh_result is not None else ()
    )
    return {
        "models": [model.provider_model_ref for model in catalog.models],
        "model_labels": {
            model.provider_model_ref: model.display_name for model in catalog.models
        },
        "failed_providers": list(failed_provider_ids),
    }


def _filtered_values(values: Mapping[str, JsonValue]) -> JsonObject:
    return {key: value for key, value in values.items() if key in FIELD_BY_KEY}


def _local_provider_url(provider_id: str, values: dict[str, str]) -> str:
    if provider_id == "lmstudio":
        return values.get("LM_STUDIO_BASE_URL", "")
    if provider_id == "llamacpp":
        return values.get("LLAMACPP_BASE_URL", "")
    if provider_id == "ollama":
        return values.get("OLLAMA_BASE_URL", "")
    return ""


def _validate_local_probe_url(clean_url: str) -> str | None:
    """Reject non-HTTP(S) schemes and link-local / cloud metadata addresses (SSRF)."""
    parsed = urlparse(clean_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return "Local provider URL must use http or https with a valid hostname."
    hostname = parsed.hostname.strip().lower()
    if hostname in {"metadata.google.internal", "metadata.goog"}:
        return "Cloud metadata hostnames are blocked for local provider probes."
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        try:
            infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
        except socket.gaierror:
            return None
        for info in infos:
            resolved_host = info[4][0].split("%", 1)[0]
            try:
                resolved_ip = ipaddress.ip_address(resolved_host)
            except ValueError:
                continue
            if resolved_ip.is_link_local or resolved_ip.is_multicast:
                return "Link-local and multicast addresses are blocked for local provider probes."
        return None
    if ip.is_link_local or ip.is_multicast:
        return "Link-local and multicast IP addresses are blocked for local provider probes."
    return None


async def _check_local_provider(
    provider_id: str, base_url: str, path: str
) -> JsonObject:
    clean_url = base_url.strip().rstrip("/")
    if not clean_url:
        return {
            "provider_id": provider_id,
            "status": "missing_url",
            "label": "Missing URL",
            "base_url": base_url,
            "probe_path": path,
            "latency_ms": None,
            "error_type": None,
        }

    blocked_reason = _validate_local_probe_url(clean_url)
    if blocked_reason is not None:
        return {
            "provider_id": provider_id,
            "status": "blocked_url",
            "label": "Blocked URL",
            "base_url": base_url,
            "message": blocked_reason,
            "probe_path": path,
            "latency_ms": None,
            "error_type": "ssrf_blocked",
        }

    url = f"{clean_url}{path}"
    started = perf_counter()
    try:
        async with httpx.AsyncClient(timeout=1.5, follow_redirects=False) as client:
            response = await client.get(url)
        ok = 200 <= response.status_code < 300
        return {
            "provider_id": provider_id,
            "status": "reachable" if ok else "offline",
            "label": "Reachable" if ok else "Offline",
            "base_url": base_url,
            "status_code": response.status_code,
            "probe_path": path,
            "latency_ms": round((perf_counter() - started) * 1000, 2),
            "error_type": None if ok else "http_error",
        }
    except Exception as exc:
        logger.debug(
            "Admin local provider check failed: provider={} exc_type={}",
            provider_id,
            type(exc).__name__,
        )
        error_type, message = _local_provider_failure(exc)
        return {
            "provider_id": provider_id,
            "status": "offline",
            "label": "Offline",
            "base_url": base_url,
            "message": message,
            "probe_path": path,
            "latency_ms": round((perf_counter() - started) * 1000, 2),
            "error_type": error_type,
        }


def _local_provider_failure(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, httpx.TimeoutException):
        return (
            "timeout",
            "The local provider availability check timed out. Check that its server is responsive and retry.",
        )
    if isinstance(exc, (httpx.ConnectError, httpx.ProxyError)):
        return "connection_error", _LOCAL_PROVIDER_CHECK_FAILURE_MESSAGE
    if isinstance(exc, (httpx.InvalidURL, httpx.UnsupportedProtocol)):
        return (
            "invalid_url",
            "Check the local provider's HTTP or HTTPS base URL and port.",
        )
    if isinstance(exc, httpx.RequestError):
        return (
            "transport_error",
            "The connection ended before the availability check completed. Retry and check the local server logs.",
        )
    return "unexpected_error", _LOCAL_PROVIDER_CHECK_FAILURE_MESSAGE


def _require_connected_account_provider(provider_id: str) -> None:
    descriptor = PROVIDER_CATALOG.get(provider_id)
    if (
        descriptor is None
        or descriptor.auth_kind is not ProviderAuthKind.CONNECTED_ACCOUNT
    ):
        raise HTTPException(
            status_code=404,
            detail="Provider does not support connected-account login.",
        )


def _no_store(payload: JsonValue) -> JSONResponse:
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


# ==================== Dipo Code v3.0: Analytics, X-Ray, Memory Export/Import & Checkpoints ====================


class AdminMemoryImportPayload(BaseModel):
    memories: list[dict[str, object]] = Field(default_factory=list)


class AdminCheckpointCreatePayload(BaseModel):
    repo_path: str
    label: str = "admin"


class AdminCheckpointRestorePayload(BaseModel):
    repo_path: str
    checkpoint_id: str


@router.get("/admin/analytics", response_class=HTMLResponse)
async def admin_analytics_page(request: Request) -> HTMLResponse:
    require_loopback_admin(request)
    html_path = STATIC_DIR / "analytics.html"
    if not html_path.is_file():
        raise HTTPException(status_code=404, detail="Analytics UI not found")
    token = get_admin_csrf_token(request)
    content = (
        html_path.read_text(encoding="utf-8")
        .replace(_ADMIN_ASSET_VERSION_PLACEHOLDER, package_version())
        .replace(_ADMIN_CSRF_TOKEN_PLACEHOLDER, token)
    )
    response = HTMLResponse(content, headers={"Cache-Control": "no-store"})
    attach_admin_csrf_cookie(response, token)
    return response


@router.get("/admin/api/analytics/summary")
async def admin_analytics_summary(
    request: Request,
    hours: int = 24,
    services: ApiServices = Depends(get_services),
) -> JSONResponse:
    require_loopback_admin(request)
    clamped_hours = max(1, min(int(hours), 24 * 365))
    store = get_default_telemetry_store()
    settings = services.requests.current_settings()

    def _run() -> dict[str, object]:
        summary = store.summary(hours=clamped_hours)
        budget = store.check_budget(
            daily_budget_usd=settings.daily_budget_usd,
            monthly_budget_usd=settings.monthly_budget_usd,
        )
        return {"summary": summary, "budget": budget}

    payload = await anyio.to_thread.run_sync(_run)
    return _no_store(cast(JsonValue, payload))


@router.get("/admin/api/analytics/providers")
async def admin_analytics_providers(
    request: Request,
    hours: int = 24,
) -> JSONResponse:
    require_loopback_admin(request)
    clamped_hours = max(1, min(int(hours), 24 * 365))
    store = get_default_telemetry_store()
    rows = await anyio.to_thread.run_sync(
        lambda: store.provider_breakdown(hours=clamped_hours)
    )
    return _no_store(cast(JsonValue, {"providers": rows, "window_hours": clamped_hours}))


@router.get("/admin/api/inspector/recent")
async def admin_inspector_recent(
    request: Request,
    limit: int = 50,
) -> JSONResponse:
    require_loopback_admin(request)
    clamped = max(1, min(int(limit), 200))
    store = get_default_telemetry_store()
    events = await anyio.to_thread.run_sync(lambda: store.recent_events(limit=clamped))
    return _no_store(cast(JsonValue, {"events": events, "count": len(events)}))


@router.post("/admin/api/analytics/clear")
async def admin_analytics_clear(request: Request) -> JSONResponse:
    require_loopback_admin(request)
    store = get_default_telemetry_store()
    deleted = await anyio.to_thread.run_sync(store.clear)
    return _no_store({"cleared": deleted})


@router.get("/admin/api/memories/export")
async def admin_export_memories(
    request: Request,
    kind: str | None = None,
    project_scope: str | None = None,
) -> JSONResponse:
    require_loopback_admin(request)
    store = get_default_memory_store()
    items = await anyio.to_thread.run_sync(
        lambda: store.export_memories(kind=kind, project_scope=project_scope)
    )
    return _no_store(cast(JsonValue, {"count": len(items), "memories": items}))


@router.post("/admin/api/memories/import")
async def admin_import_memories(
    payload: AdminMemoryImportPayload,
    request: Request,
) -> JSONResponse:
    require_loopback_admin(request)
    store = get_default_memory_store()
    result = await anyio.to_thread.run_sync(
        lambda: store.import_memories(payload.memories)
    )
    get_default_session_memory_cache().invalidate()
    return _no_store(cast(JsonValue, {**result, "stats": store.stats()}))


@router.get("/admin/api/checkpoints")
async def admin_list_checkpoints(
    request: Request,
    repo_path: str,
    limit: int = 20,
) -> JSONResponse:
    require_loopback_admin(request)
    try:
        items = await anyio.to_thread.run_sync(
            lambda: list_checkpoints(repo_path, limit=limit)
        )
    except CheckpointError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _no_store(cast(JsonValue, {"count": len(items), "checkpoints": items}))


@router.post("/admin/api/checkpoints")
async def admin_create_checkpoint(
    payload: AdminCheckpointCreatePayload,
    request: Request,
) -> JSONResponse:
    require_loopback_admin(request)
    try:
        cp = await anyio.to_thread.run_sync(
            lambda: create_checkpoint(payload.repo_path, label=payload.label)
        )
    except CheckpointError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _no_store(cast(JsonValue, {"checkpoint": cp.to_dict()}))


@router.get("/admin/api/checkpoints/diff")
async def admin_diff_checkpoint(
    request: Request,
    repo_path: str,
    checkpoint_id: str,
) -> JSONResponse:
    require_loopback_admin(request)
    try:
        result = await anyio.to_thread.run_sync(
            lambda: diff_checkpoint(repo_path, checkpoint_id)
        )
    except CheckpointError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _no_store(cast(JsonValue, result))


@router.post("/admin/api/checkpoints/restore")
async def admin_restore_checkpoint(
    payload: AdminCheckpointRestorePayload,
    request: Request,
) -> JSONResponse:
    require_loopback_admin(request)
    try:
        result = await anyio.to_thread.run_sync(
            lambda: restore_checkpoint(payload.repo_path, payload.checkpoint_id)
        )
    except CheckpointError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _no_store(cast(JsonValue, result))
