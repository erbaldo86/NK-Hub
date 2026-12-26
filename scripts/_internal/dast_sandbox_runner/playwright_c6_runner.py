# -*- coding: utf-8 -*-
# [ROLE]: Fail-closed headless Playwright C6 probe with loopback pinning and 3-state verdict.
"""Runner Browser C6 Playwright headless fail-closed con loopback pinning
e verdetto onesto 3-stati."""

from __future__ import annotations

import inspect
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

from _internal.nk_common.lane_leases import release_runtime_lease

from .sandbox_fs import (
    build_playwright_c6_launch_config,
    configure_playwright_c6_context,
    is_loopback_pinned_url,
)
from .staging_overlay import allocate_dast_port

_EXECUTABLE_MISSING_MARKERS: Tuple[str, ...] = (
    "executable doesn't exist",
    "download new browsers",
    "browsertype.launch",
    "failed to launch",
    "cannot find chromium",
)
_UNREACHABLE_MARKERS: Tuple[str, ...] = (
    "err_connection_refused",
    "err_connection_reset",
    "err_name_not_resolved",
    "err_address_unreachable",
    "connection refused",
    "econnrefused",
)


def _is_chromium_missing_error(exc: BaseException) -> bool:
    if isinstance(exc, FileNotFoundError):
        return True
    msg = str(exc).lower()
    return any(marker in msg for marker in _EXECUTABLE_MISSING_MARKERS)


def _is_unreachable_target_error(exc: BaseException) -> bool:
    if isinstance(exc, (ConnectionRefusedError, TimeoutError)):
        return True
    msg = str(exc).lower()
    return any(marker in msg for marker in _UNREACHABLE_MARKERS)


def _infer_loopback_port(target_url: str) -> Optional[int]:
    if not target_url:
        return None
    try:
        parsed = urlsplit(target_url)
        port = parsed.port if (parsed.hostname or "") == "127.0.0.1" else None
    except ValueError:
        return None
    return port or None


def _resolve_c6_port(
    leased_port: Optional[int],
    target_url: str,
    repo_root: Optional[Path | str],
    port_allocator: Optional[Callable[..., int]],
) -> Tuple[int, Optional[str]]:
    if leased_port is not None:
        return leased_port, None
    inferred = _infer_loopback_port(target_url) if port_allocator is None else None
    if inferred is not None:
        return inferred, None
    lease_id = f"c6_port_{uuid.uuid4().hex[:8]}"
    alloc = port_allocator or allocate_dast_port
    params = inspect.signature(alloc).parameters
    if "lease_id" in params:
        return int(alloc(None, repo_root=repo_root, lease_id=lease_id)), lease_id
    if len(params) == 0:
        return int(alloc()), lease_id
    return int(alloc(None, repo_root=repo_root)), lease_id


def _load_playwright_factory(
    playwright_factory: Optional[Callable[[], Any]],
) -> Tuple[Optional[Callable[[], Any]], Optional[Dict[str, Any]]]:
    if playwright_factory is not None:
        return playwright_factory, None
    try:
        from playwright.sync_api import sync_playwright
    except (ImportError, ModuleNotFoundError):
        return None, {
            "status": "TOOL_MISSING",
            "executed": False,
            "passed": None,
            "runner": "playwright_c6",
            "reason": "playwright_not_installed",
        }
    return sync_playwright, None


def _close_quietly(obj: Any) -> None:
    close_fn = getattr(obj, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except Exception:
            pass


def _extract_response_status(resp: Any) -> Optional[int]:
    if resp is None:
        return None
    raw_status = getattr(resp, "status", None)
    status_val = raw_status() if callable(raw_status) else raw_status
    return (
        status_val if (isinstance(status_val, int) and not isinstance(status_val, bool)) else None
    )


def _evaluate_c6_page_result(
    resp: Any, page_errors: List[str], clean_url: str, eff_port: int
) -> Optional[Dict[str, Any]]:
    status_code = _extract_response_status(resp)
    bad_http = status_code is not None and status_code >= 400
    if not (bad_http or page_errors):
        return None
    err_parts = ([f"HTTP {status_code}"] if bad_http else []) + (
        [f"pageerror: {page_errors[0]}"] if page_errors else []
    )
    return {
        "status": "FAIL",
        "executed": True,
        "passed": False,
        "runner": "playwright_c6",
        "target_url": clean_url,
        "leased_port": eff_port,
        "http_status": status_code,
        "page_errors": page_errors,
        "error": "; ".join(err_parts),
    }


def _navigate_and_eval_c6(
    ctx: Any, clean_url: str, eff_port: int, launch_cfg: Dict[str, Any], timeout_ms: int
) -> Dict[str, Any]:
    page, page_errors = ctx.new_page(), []
    if callable(on_fn := getattr(page, "on", None)):
        on_fn("pageerror", lambda err: page_errors.append(str(err)))
    resp = page.goto(clean_url, timeout=max(1, int(timeout_ms)), wait_until="domcontentloaded")
    if fail_res := _evaluate_c6_page_result(resp, page_errors, clean_url, eff_port):
        return fail_res
    return {
        "status": "PASS",
        "executed": True,
        "passed": True,
        "runner": "playwright_c6",
        "target_url": clean_url,
        "leased_port": eff_port,
        "service_workers": launch_cfg["service_workers"],
        "chromium_args": list(launch_cfg["chromium_args"]),
        "allowed_origin": launch_cfg["allowed_origin"],
        "allowed_ws_origin": launch_cfg["allowed_ws_origin"],
    }


def _open_c6_session_and_navigate(
    pw: Any,
    clean_url: str,
    eff_port: int,
    launch_cfg: Dict[str, Any],
    timeout_ms: int,
    *,
    conv_id: str,
    grant: Optional[Mapping[str, Any]],
    port_lease_ok: bool,
) -> Dict[str, Any]:
    browser = pw.chromium.launch(headless=True, args=list(launch_cfg["chromium_args"]))
    ctx = None
    try:
        ctx = browser.new_context(service_workers=launch_cfg["service_workers"])
        configure_playwright_c6_context(
            ctx,
            eff_port,
            conv_id=conv_id,
            grant=grant,
            port_lease_ok=port_lease_ok,
        )
        return _navigate_and_eval_c6(ctx, clean_url, eff_port, launch_cfg, timeout_ms)
    finally:
        _close_quietly(ctx)
        _close_quietly(browser)


def _execute_with_factory(
    factory: Callable[[], Any],
    clean_url: str,
    eff_port: int,
    launch_cfg: Dict[str, Any],
    timeout_ms: int,
    *,
    conv_id: str,
    grant: Optional[Mapping[str, Any]],
    port_lease_ok: bool,
) -> Dict[str, Any]:
    handle = factory()
    is_cm = callable(getattr(handle, "__enter__", None)) and callable(
        getattr(handle, "__exit__", None)
    )
    if not is_cm:
        return _open_c6_session_and_navigate(
            handle,
            clean_url,
            eff_port,
            launch_cfg,
            timeout_ms,
            conv_id=conv_id,
            grant=grant,
            port_lease_ok=port_lease_ok,
        )
    with handle as pw:
        return _open_c6_session_and_navigate(
            pw,
            clean_url,
            eff_port,
            launch_cfg,
            timeout_ms,
            conv_id=conv_id,
            grant=grant,
            port_lease_ok=port_lease_ok,
        )


def _classify_c6_exception(exc: BaseException, eff_port: int, clean_url: str) -> Dict[str, Any]:
    if isinstance(exc, PermissionError):
        return {
            "status": "FAIL",
            "executed": True,
            "passed": False,
            "runner": "playwright_c6",
            "error": str(exc),
            "leased_port": eff_port,
        }
    if _is_chromium_missing_error(exc):
        return {
            "status": "TOOL_MISSING",
            "executed": False,
            "passed": None,
            "runner": "playwright_c6",
            "reason": "chromium_executable_missing",
            "error": str(exc),
            "leased_port": eff_port,
        }
    if _is_unreachable_target_error(exc):
        return {
            "status": "UNVERIFIED",
            "executed": False,
            "passed": None,
            "runner": "playwright_c6",
            "reason": "target_url_unreachable",
            "target_url": clean_url,
            "error": str(exc),
            "leased_port": eff_port,
        }
    return {
        "status": "FAIL",
        "executed": True,
        "passed": False,
        "runner": "playwright_c6",
        "target_url": clean_url,
        "error": str(exc),
        "leased_port": eff_port,
    }


def run_playwright_c6_probe(
    target_url: str = "",
    *,
    leased_port: Optional[int] = None,
    conv_id: str = "",
    grant: Optional[Mapping[str, Any]] = None,
    port_lease_ok: bool = False,
    repo_root: Optional[Path | str] = None,
    timeout_ms: int = 5000,
    playwright_factory: Optional[Callable[[], Any]] = None,
    port_allocator: Optional[Callable[..., int]] = None,
    release_lease_fn: Optional[Callable[[str], Any]] = None,
) -> Dict[str, Any]:
    """
    Esegue il probe Playwright Browser C6 con ServiceWorker block, loopback pinning e triple-lock.
    """
    clean_url = str(target_url or "").strip()
    allocated_lease_id: Optional[str] = None
    eff_port: int = 0
    try:
        eff_port, allocated_lease_id = _resolve_c6_port(
            leased_port, clean_url, repo_root, port_allocator
        )
        launch_cfg = build_playwright_c6_launch_config(
            eff_port,
            conv_id=conv_id,
            grant=grant,
            port_lease_ok=port_lease_ok,
        )
        if not clean_url:
            return {
                "status": "UNVERIFIED",
                "executed": False,
                "passed": None,
                "runner": "playwright_c6",
                "reason": "no_target_url",
                "leased_port": eff_port,
                "launch_config": launch_cfg,
            }
        if not is_loopback_pinned_url(clean_url, eff_port):
            return {
                "status": "FAIL",
                "executed": True,
                "passed": False,
                "runner": "playwright_c6",
                "error": f"target_url non confinato su 127.0.0.1:{eff_port}: {clean_url}",
                "leased_port": eff_port,
            }
        factory, missing_res = _load_playwright_factory(playwright_factory)
        if missing_res is not None or factory is None:
            return {**(missing_res or {}), "leased_port": eff_port}
        return _execute_with_factory(
            factory,
            clean_url,
            eff_port,
            launch_cfg,
            timeout_ms,
            conv_id=conv_id,
            grant=grant,
            port_lease_ok=port_lease_ok,
        )
    except Exception as exc:
        return _classify_c6_exception(exc, eff_port, clean_url)
    finally:
        if allocated_lease_id:
            (release_lease_fn or release_runtime_lease)(allocated_lease_id)


__all__ = [
    "run_playwright_c6_probe",
]
