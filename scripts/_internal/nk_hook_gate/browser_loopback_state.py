# -*- coding: utf-8 -*-
"""Stato HMAC fail-closed per sessioni browser loopback sandbox e validazione URL/porte (-S safe)."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple, Union
from urllib.parse import urlsplit

from _internal.nk_common.command_ledger import _read_report_key_bytes
from _internal.nk_common.governance_seal import resolve_temp_only_env_override
from _internal.nk_common.io import (
    atomic_write_json,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    win_long_path,
)
from _internal.nk_common.lane_leases import list_active_leases
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_common.paths import get_hooks_temp_dir_common
from _internal.nk_common.session_grant_store import (
    ensure_session_grant_hmac_key,
    resolve_session_grant_hmac_key_path,
    verify_session_grant,
)
from _internal.nk_hook_gate import _is_safe_conv_id, is_leaf_subagent_payload

BROWSER_LOOPBACK_TTL_SEC = 600.0
FORBIDDEN_LOOPBACK_PORTS = frozenset({
    5387, 9222, 9223, 9229, 9230, 5432, 3306, 33060, 6379, 27017,
    1433, 1521, 5984, 9200, 9300, 2375, 2376, 6443, 11211, 5672,
})

_LOOPBACK_DOMAIN = b"nk-browser-loopback-v1:"
_SCHEMA_VERSION = "v1"
_MUTEX_WAIT_MS = 5000
_MAX_FUTURE_SKEW_SEC = 30.0
_ALLOWED_HOSTS = frozenset(("127.0.0.1", "localhost"))

_DENIED_BROWSER_MCP_TOOLS = frozenset((
    "upload_file", "evaluate_script", "puppeteer_evaluate", "set_logpoints", "take_heapsnapshot",
))
_NAV_BROWSER_MCP_TOOLS = frozenset(("navigate_page", "puppeteer_navigate", "new_page"))
_INTERACTIVE_BROWSER_MCP_TOOLS = frozenset((
    "click", "fill", "fill_form", "drag", "type_text", "press_key", "handle_dialog",
    "puppeteer_click", "puppeteer_fill", "puppeteer_select",
))
_RO_BROWSER_MCP_TOOLS = frozenset((
    "take_snapshot", "take_screenshot", "puppeteer_screenshot", "screenshot",
    "list_console_messages", "get_console_message", "list_network_requests", "get_network_request",
    "list_pages", "hover", "wait_for", "resize_page", "emulate", "select_page", "close_page",
    "get_css_styles", "lighthouse_audit",
))
_RO_BROWSER_MCP_PREFIXES = ("performance_", "screencast_")

_URL_KEY_NORM_NAMES = frozenset((
    "url", "uri", "targeturl", "href", "origin", "baseurl", "pageurl",
    "navigateurl", "starturl", "endpoint", "src", "address",
))
_TASK_TEXT_KEY_NORM_NAMES = frozenset(("task", "prompt"))
_EMBEDDED_SCHEME_URL_RE = re.compile(
    r"\b(?:[a-zA-Z][a-zA-Z0-9+.-]{1,20})://[^\s\"'<>`)\]]+"
    r"|\b(?:javascript|data|blob|about|vbscript|mailto|view-source):[^\s\"'<>`)\]]*",
    re.IGNORECASE,
)
_BARE_EXT_EXCLUSIONS = r"py|tsx?|jsx?|json|md|ya?ml|toml|css|html?|txt|log|ini|cfg|lock|map|svg|png|jpg|webp|ico|woff2?"
_EMBEDDED_BARE_HOST_RE = re.compile(
    rf"(?<![A-Za-z0-9_.@:-])(?:"
    rf"localhost|\[::1\]|\d{{1,3}}(?:\.\d{{1,3}}){{3}}|"
    rf"(?:[A-Za-z0-9-]+\.)+(?!{_BARE_EXT_EXCLUSIONS}\b)[A-Za-z]{{2,24}}"
    rf")(?::\d{{1,5}})?(?=[/\s\"'<>`,;)\]]|$)",
    re.IGNORECASE,
)


def _deny(reason_code: str, reason: str) -> Dict[str, Any]:
    return {"decision": "deny", "reason_code": reason_code, "reason": reason}


def _norm_key(key: Any) -> str:
    return str(key or "").replace("_", "").replace("-", "").strip().lower()


def _validate_clean_cid(conv_id: Any) -> str:
    if not isinstance(conv_id, str) or conv_id != conv_id.strip():
        raise ValueError(f"conv_id non valido: {conv_id!r}")
    if not _is_safe_conv_id(conv_id) or conv_id.lower().startswith("default_"):
        raise ValueError(f"conv_id non valido o default_*: {conv_id!r}")
    return conv_id


def _resolve_eff_conv_id(conv_id: str, payload: Optional[Mapping[str, Any]]) -> str:
    if isinstance(conv_id, str) and conv_id.strip():
        return conv_id.strip()
    if isinstance(payload, Mapping):
        for k in ("conversationId", "conversation_id", "conv_id"):
            val = payload.get(k)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _validate_ports(ports: Iterable[Any]) -> List[int]:
    if isinstance(ports, (str, bytes, Mapping)):
        raise ValueError("allowed_ports deve essere un iterabile di porte intere.")
    out: set[int] = set()
    for raw in ports:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError(f"Porta non valida: {raw!r}")
        if raw < 1024 or raw > 65535 or raw in FORBIDDEN_LOOPBACK_PORTS:
            raise ValueError(f"Porta fuori range o proibita: {raw}")
        out.add(int(raw))
    if not out:
        raise ValueError("allowed_ports non puo essere vuoto.")
    return sorted(out)


def _validate_grant_ttl(ttl_sec: Any) -> float:
    if isinstance(ttl_sec, bool) or not isinstance(ttl_sec, (int, float)):
        raise ValueError(f"ttl_sec non valido: {ttl_sec!r}")
    val = float(ttl_sec)
    if not math.isfinite(val) or val <= 0.0:
        raise ValueError(f"ttl_sec deve essere finito e > 0: {ttl_sec!r}")
    return min(val, BROWSER_LOOPBACK_TTL_SEC)


def _resolve_key_override(repo_root: Optional[Union[str, Path]] = None) -> Optional[Path]:
    if resolve_temp_only_env_override("NK_SESSION_GRANT_HMAC_KEY_PATH", repo_root=repo_root) is not None:
        return None
    return resolve_temp_only_env_override("NK_REPORT_SIGNING_HMAC_KEY_PATH", repo_root=repo_root)


def _try_read_hmac_key(repo_root: Optional[Union[str, Path]] = None) -> Optional[bytes]:
    try:
        return _read_report_key_bytes(resolve_session_grant_hmac_key_path(_resolve_key_override(repo_root), repo_root=repo_root))
    except (OSError, ValueError):
        return None


def _try_ensure_hmac_key(repo_root: Optional[Union[str, Path]] = None) -> Optional[bytes]:
    try:
        return _read_report_key_bytes(ensure_session_grant_hmac_key(_resolve_key_override(repo_root), repo_root=repo_root))
    except (OSError, ValueError, TimeoutError):
        return None


def _session_paths(project_root: Union[str, Path], conv_id: str, *, create: bool) -> Tuple[Path, Path, str, str]:
    clean_cid = _validate_clean_cid(conv_id)
    hooks_dir = get_hooks_temp_dir_common(create=create)
    repo_h12 = repo_path_hash12(Path(project_root).resolve())
    return hooks_dir, hooks_dir / f"browser_loopback_{repo_h12}_{clean_cid}.json", repo_h12, clean_cid


def _compute_session_hmac(body: Mapping[str, Any], key_bytes: bytes) -> str:
    clean = {k: v for k, v in body.items() if k != "hmac_sha256"}
    return hmac.new(key_bytes, _LOOPBACK_DOMAIN + canonical_json_bytes(clean), hashlib.sha256).hexdigest()


def _is_finite_pos_num(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val)) and float(val) > 0.0


def _validate_loaded_session(raw: Any, clean_cid: str, repo_h12: str, key_bytes: bytes, now_ts: float) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    if raw.get("schema_version") != _SCHEMA_VERSION or raw.get("conv_id") != clean_cid or raw.get("repo_hash12") != repo_h12:
        return None
    if not isinstance(raw.get("lease_id"), str):
        return None
    sig_hex = raw.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex) or not hmac.compare_digest(_compute_session_hmac(raw, key_bytes), str(sig_hex).lower()):
        return None
    issued, ttl_v, expires = raw.get("issued_at"), raw.get("ttl_sec"), raw.get("expires_at")
    if not (_is_finite_pos_num(issued) and _is_finite_pos_num(ttl_v) and _is_finite_pos_num(expires)):
        return None
    issued_f, ttl_f, expires_f = float(issued), float(ttl_v), float(expires)
    if ttl_f > BROWSER_LOOPBACK_TTL_SEC or expires_f <= issued_f or (expires_f - issued_f) > (BROWSER_LOOPBACK_TTL_SEC + 1e-6):
        return None
    if issued_f > now_ts + _MAX_FUTURE_SKEW_SEC or now_ts >= expires_f:
        return None
    raw_ports = raw.get("allowed_ports")
    if not isinstance(raw_ports, list):
        return None
    try:
        valid_ports = _validate_ports(raw_ports)
    except ValueError:
        return None
    return {**raw, "allowed_ports": valid_ports}


def grant_browser_loopback_session(
    project_root: Union[str, Path],
    conv_id: str,
    ports: Iterable[int],
    *,
    ttl_sec: float = BROWSER_LOOPBACK_TTL_SEC,
    lease_id: str = "",
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Crea e firma HMAC-SHA256 una sessione browser loopback efimera sotto Named Mutex."""
    hooks_dir, state_path, repo_h12, clean_cid = _session_paths(project_root, conv_id, create=True)
    valid_ports = _validate_ports(ports)
    eff_ttl = _validate_grant_ttl(ttl_sec)
    issued_at = float(time.time() if now is None else now)
    if not math.isfinite(issued_at) or issued_at <= 0.0:
        raise ValueError(f"Timestamp now non valido: {now!r}")
    eff_lid = str(lease_id or f"bl_{secrets.token_hex(8)}").strip()
    with FailClosedNamedMutex(f"Local\\NK_BrowserLoopback_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        if is_reparse_entry(hooks_dir) or is_reparse_entry(state_path):
            raise OSError(f"Reparse point vietato su browser loopback state: {state_path}")
        if (key_bytes := _try_ensure_hmac_key(project_root)) is None:
            raise OSError("Chiave HMAC browser loopback non disponibile (fail-closed).")
        payload: Dict[str, Any] = {
            "schema_version": _SCHEMA_VERSION,
            "conv_id": clean_cid,
            "repo_hash12": repo_h12,
            "allowed_ports": valid_ports,
            "issued_at": issued_at,
            "ttl_sec": eff_ttl,
            "expires_at": issued_at + eff_ttl,
            "lease_id": eff_lid,
        }
        payload["hmac_sha256"] = _compute_session_hmac(payload, key_bytes)
        ok, err = atomic_write_json(state_path, payload, sort_keys=True, reparse_check=is_reparse_entry)
        if not ok:
            raise OSError(f"Scrittura browser loopback session fallita: {err}")
        return payload


def load_browser_loopback_session(
    project_root: Union[str, Path],
    conv_id: str,
    *,
    now: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Carica e verifica HMAC, repo/conv binding, porte e TTL fail-closed della sessione browser."""
    try:
        hooks_dir, state_path, repo_h12, clean_cid = _session_paths(project_root, conv_id, create=False)
    except ValueError:
        return None
    now_ts = float(time.time() if now is None else now)
    if not math.isfinite(now_ts) or now_ts <= 0.0:
        return None
    with FailClosedNamedMutex(f"Local\\NK_BrowserLoopback_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        if is_reparse_entry(hooks_dir) or is_reparse_entry(state_path) or not state_path.is_file():
            return None
        try:
            raw = json.loads(win_long_path(state_path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        except (OSError, UnicodeDecodeError, ValueError):
            return None
        if (key_bytes := _try_read_hmac_key(project_root)) is None:
            return None
        return _validate_loaded_session(raw, clean_cid, repo_h12, key_bytes, now_ts)


def revoke_browser_loopback_session(project_root: Union[str, Path], conv_id: str) -> bool:
    """Rimuove atomicamente il file di sessione browser loopback se presente e non reparse."""
    try:
        hooks_dir, state_path, repo_h12, _ = _session_paths(project_root, conv_id, create=False)
    except ValueError:
        return False
    with FailClosedNamedMutex(f"Local\\NK_BrowserLoopback_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        if is_reparse_entry(hooks_dir) or is_reparse_entry(state_path):
            raise OSError(f"Reparse point vietato durante revoca browser loopback: {state_path}")
        if not state_path.is_file():
            return False
        state_path.unlink(missing_ok=True)
        return True


def _check_port_against_allowed(port: int, allowed_ports: Optional[Iterable[int]]) -> Tuple[bool, str]:
    if allowed_ports is None:
        return True, "ok"
    try:
        allowed_set = set(_validate_ports(allowed_ports))
    except ValueError:
        return False, "invalid_allowed_ports"
    return (True, "ok") if port in allowed_set else (False, "port_not_allowed")


def validate_loopback_url(raw_url: str, allowed_ports: Optional[Iterable[int]] = None) -> Tuple[bool, str]:
    """Valida strettamente che raw_url sia http://(127.0.0.1|localhost):<port> sicuro e ammesso."""
    if not isinstance(raw_url, str):
        return False, "invalid_url_type"
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw_url):
        return False, "control_char_forbidden"
    if "\\" in raw_url:
        return False, "backslash_forbidden"
    s = raw_url.strip()
    if not s:
        return False, "empty_url"
    try:
        parsed = urlsplit(s)
    except ValueError:
        return False, "invalid_url"
    if parsed.scheme.lower() != "http":
        return False, "scheme_not_http"
    if not parsed.netloc:
        return False, "missing_netloc"
    if "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        return False, "userinfo_forbidden"
    if "[" in parsed.netloc or "]" in parsed.netloc:
        return False, "ipv6_forbidden"
    host_part, sep, port_part = parsed.netloc.partition(":")
    if not sep or not port_part or not port_part.isdigit() or port_part.startswith("0"):
        return False, "explicit_port_required"
    host_low = host_part.lower()
    if host_low not in _ALLOWED_HOSTS:
        return False, "host_not_loopback"
    try:
        p_host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return False, "invalid_port"
    if p_host != host_low or port is None or isinstance(port, bool) or not (1024 <= port <= 65535):
        return False, "port_out_of_range"
    if port in FORBIDDEN_LOOPBACK_PORTS:
        return False, "port_forbidden"
    return _check_port_against_allowed(port, allowed_ports)


def is_allowed_loopback_url(raw_url: str, allowed_ports: Optional[Iterable[int]] = None) -> bool:
    """True solo se raw_url supera la validazione strict loopback http://(127.0.0.1|localhost):port."""
    return validate_loopback_url(raw_url, allowed_ports=allowed_ports)[0]


def _extract_embedded_urls_from_text(text: str) -> List[str]:
    found: List[str] = []
    for m in _EMBEDDED_SCHEME_URL_RE.finditer(text):
        found.append(m.group(0).rstrip(".,;"))
    stripped = _EMBEDDED_SCHEME_URL_RE.sub(" ", text)
    for m in _EMBEDDED_BARE_HOST_RE.finditer(stripped):
        found.append(m.group(0))
    return found


_SUSPICIOUS_SCHEME_PREFIXES = ("javascript:", "data:", "blob:", "about:", "vbscript:", "mailto:", "view-source:")


def _collect_url_from_str(
    text: str, explicit_urls: List[str], embedded_urls: List[str], key_hint: str, include_task_text: bool,
) -> None:
    """Classifica una stringa foglia in URL espliciti o embedded per la validazione loopback."""
    if key_hint in _URL_KEY_NORM_NAMES:
        explicit_urls.append(text)
    elif include_task_text and key_hint in _TASK_TEXT_KEY_NORM_NAMES:
        embedded_urls.extend(_extract_embedded_urls_from_text(text))
    elif "://" in text or text.strip().lower().startswith(_SUSPICIOUS_SCHEME_PREFIXES) or _EMBEDDED_BARE_HOST_RE.search(text):
        embedded_urls.extend(_extract_embedded_urls_from_text(text) or [text])


def _collect_urls_recursive(
    obj: Any, explicit_urls: List[str], embedded_urls: List[str], *, key_hint: str = "", include_task_text: bool = False, depth: int = 0,
) -> None:
    if depth > 8 or obj is None:
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            _collect_urls_recursive(v, explicit_urls, embedded_urls, key_hint=_norm_key(k), include_task_text=include_task_text, depth=depth + 1)
        return
    if isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_urls_recursive(item, explicit_urls, embedded_urls, key_hint=key_hint, include_task_text=include_task_text, depth=depth + 1)
        return
    if isinstance(obj, str):
        _collect_url_from_str(obj, explicit_urls, embedded_urls, key_hint, include_task_text)


def _extract_all_urls(raw_args: Any, *, include_task_text: bool = False) -> Tuple[List[str], List[str]]:
    explicit_urls: List[str] = []
    embedded_urls: List[str] = []
    _collect_urls_recursive(raw_args, explicit_urls, embedded_urls, include_task_text=include_task_text)
    return explicit_urls, embedded_urls


def _validate_url_list(urls: Iterable[str], allowed_ports: Optional[Iterable[int]], tool_label: str) -> Optional[Dict[str, Any]]:
    for raw_u in urls:
        ok, code = validate_loopback_url(raw_u, allowed_ports=allowed_ports)
        if not ok:
            return _deny("BROWSER_URL_DENIED", f"Blocked '{tool_label}' URL ({code}): {raw_u!r}")
    return None


def _is_ro_browser_mcp(tool_low: str) -> bool:
    return tool_low in _RO_BROWSER_MCP_TOOLS or tool_low.startswith(_RO_BROWSER_MCP_PREFIXES)


def _check_ro_browser_mcp(tool_low: str, raw_mcp_args: Any, project_root: Union[str, Path], eff_cid: str) -> Dict[str, Any]:
    explicit_urls, embedded_urls = _extract_all_urls(raw_mcp_args, include_task_text=False)
    all_urls = explicit_urls + embedded_urls
    if not all_urls:
        return {}
    if (url_den := _validate_url_list(all_urls, None, tool_low)) is not None:
        return url_den
    sess = load_browser_loopback_session(project_root, eff_cid) if eff_cid else None
    if sess is None:
        return _deny("BROWSER_LOOPBACK_SESSION_REQUIRED", f"Read-only browser MCP '{tool_low}' with explicit URL/target requires an active HMAC browser loopback session.")
    if (url_den := _validate_url_list(all_urls, sess["allowed_ports"], tool_low)) is not None:
        return url_den
    return {}


def check_browser_mcp_gate(
    srv_low: str,
    tool_low: str,
    raw_mcp_args: Any,
    project_root: Union[str, Path],
    conv_id: str,
    *,
    payload: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Applica il gate Browser Loopback Sandbox sui tool MCP chrome-devtools-mcp e puppeteer (fail-closed)."""
    if srv_low not in ("chrome-devtools-mcp", "puppeteer"):
        return None
    if is_leaf_subagent_payload(payload):
        return _deny("BROWSER_LEAF_SUBAGENT_DENIED", f"Leaf subagent cannot invoke browser MCP '{tool_low}'.")
    if tool_low in _DENIED_BROWSER_MCP_TOOLS:
        return _deny("BROWSER_MCP_TOOL_DENIED", f"Blocked forbidden browser MCP tool: {tool_low}")
    eff_cid = _resolve_eff_conv_id(conv_id, payload)
    if _is_ro_browser_mcp(tool_low):
        return _check_ro_browser_mcp(tool_low, raw_mcp_args, project_root, eff_cid)
    sess = load_browser_loopback_session(project_root, eff_cid) if eff_cid else None
    if sess is None:
        return _deny("BROWSER_LOOPBACK_SESSION_REQUIRED", f"Browser MCP '{tool_low}' requires an active HMAC browser loopback session.")
    explicit_urls, embedded_urls = _extract_all_urls(raw_mcp_args, include_task_text=False)
    all_urls = explicit_urls + embedded_urls
    if tool_low in _NAV_BROWSER_MCP_TOOLS and not explicit_urls and not all_urls:
        return _deny("BROWSER_URL_MISSING", f"Navigation MCP '{tool_low}' requires an explicit pinned loopback URL.")
    if (url_den := _validate_url_list(all_urls, sess["allowed_ports"], tool_low)) is not None:
        return url_den
    return {}


def check_browser_tool_gate(
    tool_name: str,
    args: Mapping[str, Any],
    project_root: Union[str, Path],
    conv_id: str,
    *,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Applica il gate Browser Loopback Sandbox ai tool nativi browser_subagent e open_browser_url."""
    if is_leaf_subagent_payload(payload):
        return _deny("BROWSER_LEAF_SUBAGENT_DENIED", f"Leaf subagent cannot invoke browser tool '{tool_name}'.")
    eff_cid = _resolve_eff_conv_id(conv_id, payload)
    sess = load_browser_loopback_session(project_root, eff_cid) if eff_cid else None
    if sess is None:
        return _deny("BROWSER_LOOPBACK_SESSION_REQUIRED", f"Tool '{tool_name}' requires an active HMAC browser loopback session.")
    tool_low = str(tool_name or "").strip().lower()
    explicit_urls, embedded_urls = _extract_all_urls(args, include_task_text=(tool_low == "browser_subagent"))
    if tool_low == "open_browser_url" and not explicit_urls:
        return _deny("BROWSER_URL_MISSING", "open_browser_url requires an explicit pinned loopback URL.")
    if (url_den := _validate_url_list(explicit_urls + embedded_urls, sess["allowed_ports"], tool_name)) is not None:
        return url_den
    return {}


def _parse_cli_ports(raw_ports: str) -> List[int]:
    tokens = [tok.strip() for tok in re.split(r"[\s,;]+", str(raw_ports or "")) if tok.strip()]
    if not tokens:
        raise ValueError("--ports obbligatorio per action=grant.")
    parsed: List[int] = []
    for tok in tokens:
        if not tok.isdigit():
            raise ValueError(f"Porta CLI non valida: {tok!r}")
        parsed.append(int(tok))
    return _validate_ports(parsed)


def _parse_cli_ttl(raw_ttl: str) -> float:
    clean = str(raw_ttl or "").strip()
    if not clean:
        return BROWSER_LOOPBACK_TTL_SEC
    return _validate_grant_ttl(float(clean))


def _has_verified_human_grant(project_root: Union[str, Path], conv_id: str) -> Tuple[bool, str]:
    res = verify_session_grant(project_root, conv_id)
    if res.get("valid") is not True:
        return False, str(res.get("reason") or "invalid_session_grant")
    if res.get("allowed_tier") in ("TIER_B_AUTO_EXT", "TIER_B_OVERNIGHT"):
        return False, "auto_ext_grant_not_allowed"
    grant_obj = res.get("grant")
    if isinstance(grant_obj, Mapping) and grant_obj.get("auto_granted") is True:
        return False, "auto_granted_not_allowed"
    return True, "ok"


def _find_matching_port_lease(
    project_root: Union[str, Path], conv_id: str, ports: List[int], requested_lease_id: str,
) -> Optional[str]:
    needed = set(ports)
    for rec in list_active_leases(project_root, prune_dead=True):
        if str(rec.get("conversation_id") or "").strip() != conv_id:
            continue
        lid = str(rec.get("lease_id") or "").strip()
        if requested_lease_id and lid != requested_lease_id:
            continue
        rec_ports = {int(p) for p in rec.get("ports", ()) if isinstance(p, int) and not isinstance(p, bool)}
        if needed.issubset(rec_ports):
            return lid
    return None


def _emit_cli_json(obj: Dict[str, Any]) -> None:
    print(json.dumps(obj, ensure_ascii=True))


def _handle_cli_grant(args: Any, project_root: Union[str, Path], conv_id: str) -> int:
    try:
        ports = _parse_cli_ports(str(getattr(args, "ports", "") or ""))
        ttl_sec = _parse_cli_ttl(str(getattr(args, "ttl_sec", "") or ""))
    except ValueError as exc:
        _emit_cli_json({"status": "ERROR", "passed": False, "reason_code": "INVALID_ARGUMENTS", "error": str(exc)})
        return 2
    grant_ok, grant_err = _has_verified_human_grant(project_root, conv_id)
    if not grant_ok:
        _emit_cli_json({"status": "DENIED", "passed": False, "reason_code": "HUMAN_SESSION_GRANT_REQUIRED", "error": grant_err})
        return 2
    req_lid = str(getattr(args, "lease_id", "") or "").strip()
    matched_lid = _find_matching_port_lease(project_root, conv_id, ports, req_lid)
    if not matched_lid:
        _emit_cli_json({"status": "DENIED", "passed": False, "reason_code": "PORT_LEASE_OWNERSHIP_DENIED", "error": "Nessun lease porta attivo per conv_id e porte richieste."})
        return 2
    sess = grant_browser_loopback_session(project_root, conv_id, ports, ttl_sec=ttl_sec, lease_id=matched_lid)
    _emit_cli_json({"status": "GRANTED", "passed": True, "conv_id": conv_id, "session": sess})
    return 0


def handle_browser_loopback_cli(
    args: Any, project_root: Union[str, Path], *, env: Optional[Mapping[str, str]] = None,
) -> int:
    """Gestisce il sottocomando CLI browser-loopback (status, revoke, grant)."""
    eff_env = os.environ if env is None else env
    raw_cid = getattr(args, "conversation_id", None) or eff_env.get("NK_CONVERSATION_ID") or eff_env.get("ANTIGRAVITY_CONVERSATION_ID") or ""
    try:
        conv_id = _validate_clean_cid(str(raw_cid).strip())
    except ValueError as exc:
        _emit_cli_json({"status": "ERROR", "passed": False, "reason_code": "INVALID_CONV_ID", "error": str(exc)})
        return 2
    action = str(getattr(args, "action", "status") or "status").strip().lower()
    if action == "status":
        sess = load_browser_loopback_session(project_root, conv_id)
        _emit_cli_json({"status": "ACTIVE" if sess else "INACTIVE", "active": bool(sess), "conv_id": conv_id, "session": sess})
        return 0
    if action == "revoke":
        revoked = revoke_browser_loopback_session(project_root, conv_id)
        _emit_cli_json({"status": "REVOKED", "revoked": revoked, "conv_id": conv_id})
        return 0
    if action == "grant":
        return _handle_cli_grant(args, project_root, conv_id)
    _emit_cli_json({"status": "ERROR", "passed": False, "reason_code": "INVALID_ACTION", "error": f"Azione non valida: {action!r}"})
    return 2
