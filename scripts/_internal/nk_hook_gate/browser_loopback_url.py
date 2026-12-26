# [ROLE]: Pure-stdlib loopback URL/port validator and embedded URL extractor for browser sandbox.
"""Validazione strict URL/porte browser loopback e estrazione ricorsiva URL/MCP (-S safe)."""

from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import SplitResult, urlsplit

BROWSER_LOOPBACK_TTL_SEC = 600.0
FORBIDDEN_LOOPBACK_PORTS = frozenset(
    {
        5387,
        9222,
        9223,
        9229,
        9230,
        5432,
        3306,
        33060,
        6379,
        27017,
        1433,
        1521,
        5984,
        9200,
        9300,
        2375,
        2376,
        6443,
        11211,
        5672,
    }
)

_ALLOWED_HOSTS = frozenset(("127.0.0.1", "localhost"))

_DENIED_BROWSER_MCP_TOOLS = frozenset(
    (
        "upload_file",
        "evaluate_script",
        "puppeteer_evaluate",
        "set_logpoints",
        "take_heapsnapshot",
    )
)
_NAV_BROWSER_MCP_TOOLS = frozenset(("navigate_page", "puppeteer_navigate", "new_page"))
_INTERACTIVE_BROWSER_MCP_TOOLS = frozenset(
    (
        "click",
        "fill",
        "fill_form",
        "drag",
        "type_text",
        "press_key",
        "handle_dialog",
        "puppeteer_click",
        "puppeteer_fill",
        "puppeteer_select",
    )
)
_RO_BROWSER_MCP_TOOLS = frozenset(
    (
        "take_snapshot",
        "take_screenshot",
        "puppeteer_screenshot",
        "screenshot",
        "list_console_messages",
        "get_console_message",
        "list_network_requests",
        "get_network_request",
        "list_pages",
        "hover",
        "wait_for",
        "resize_page",
        "emulate",
        "select_page",
        "close_page",
        "get_css_styles",
        "lighthouse_audit",
    )
)
_RO_BROWSER_MCP_PREFIXES = ("performance_", "screencast_")

_URL_KEY_NORM_NAMES = frozenset(
    (
        "url",
        "uri",
        "targeturl",
        "href",
        "origin",
        "baseurl",
        "pageurl",
        "navigateurl",
        "starturl",
        "endpoint",
        "src",
        "address",
    )
)
_TASK_TEXT_KEY_NORM_NAMES = frozenset(("task", "prompt"))
_EMBEDDED_SCHEME_URL_RE = re.compile(
    r"\b(?:[a-zA-Z][a-zA-Z0-9+.-]{1,20})://[^\s\"'<>`)\]]+"
    r"|\b(?:javascript|data|blob|about|vbscript|mailto|view-source):[^\s\"'<>`)\]]*",
    re.IGNORECASE,
)
_BARE_EXT_EXCLUSIONS = (
    r"py|tsx?|jsx?|json|md|ya?ml|toml|css|html?|txt|log|ini|cfg|lock|map|"
    r"svg|png|jpg|webp|ico|woff2?"
)
_EMBEDDED_BARE_HOST_RE = re.compile(
    rf"(?<![A-Za-z0-9_.@:-])(?:"
    rf"localhost|\[::1\]|\d{{1,3}}(?:\.\d{{1,3}}){{3}}|"
    rf"(?:[A-Za-z0-9-]+\.)+(?!{_BARE_EXT_EXCLUSIONS}\b)[A-Za-z]{{2,24}}"
    rf")(?::\d{{1,5}})?(?=[/\s\"'<>`,;)\]]|$)",
    re.IGNORECASE,
)
_SUSPICIOUS_SCHEME_PREFIXES = (
    "javascript:",
    "data:",
    "blob:",
    "about:",
    "vbscript:",
    "mailto:",
    "view-source:",
)


def _deny(reason_code: str, reason: str) -> Dict[str, Any]:
    return {"decision": "deny", "reason_code": reason_code, "reason": reason}


def _norm_key(key: Any) -> str:
    return str(key or "").replace("_", "").replace("-", "").strip().lower()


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


def _check_port_against_allowed(
    port: int, allowed_ports: Optional[Iterable[int]]
) -> Tuple[bool, str]:
    if allowed_ports is None:
        return True, "ok"
    try:
        allowed_set = set(_validate_ports(allowed_ports))
    except ValueError:
        return False, "invalid_allowed_ports"
    return (True, "ok") if port in allowed_set else (False, "port_not_allowed")


def _parse_loopback_url_raw(raw_url: str) -> Tuple[Optional[SplitResult], str]:
    if not isinstance(raw_url, str):
        return None, "invalid_url_type"
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw_url):
        return None, "control_char_forbidden"
    if "\\" in raw_url:
        return None, "backslash_forbidden"
    s = raw_url.strip()
    if not s:
        return None, "empty_url"
    try:
        return urlsplit(s), ""
    except ValueError:
        return None, "invalid_url"


def _extract_loopback_host(parsed: SplitResult) -> Tuple[str, str]:
    if parsed.scheme.lower() != "http":
        return "", "scheme_not_http"
    if not parsed.netloc:
        return "", "missing_netloc"
    if "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        return "", "userinfo_forbidden"
    if "[" in parsed.netloc or "]" in parsed.netloc:
        return "", "ipv6_forbidden"
    host_part, sep, port_part = parsed.netloc.partition(":")
    if not sep or not port_part or not port_part.isdigit() or port_part.startswith("0"):
        return "", "explicit_port_required"
    host_low = host_part.lower()
    return (host_low, "") if host_low in _ALLOWED_HOSTS else ("", "host_not_loopback")


def _validate_loopback_port(
    parsed: SplitResult, host_low: str, allowed_ports: Optional[Iterable[int]]
) -> Tuple[bool, str]:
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


def validate_loopback_url(
    raw_url: str, allowed_ports: Optional[Iterable[int]] = None
) -> Tuple[bool, str]:
    """Valida strettamente che raw_url sia http://(127.0.0.1|localhost):<port> sicuro e ammesso."""
    parsed, raw_err = _parse_loopback_url_raw(raw_url)
    if parsed is None:
        return False, raw_err
    host_low, host_err = _extract_loopback_host(parsed)
    if host_err:
        return False, host_err
    return _validate_loopback_port(parsed, host_low, allowed_ports)


def is_allowed_loopback_url(raw_url: str, allowed_ports: Optional[Iterable[int]] = None) -> bool:
    """
    True solo se raw_url supera la validazione strict loopback http://(127.0.0.1|localhost):port.
    """
    return validate_loopback_url(raw_url, allowed_ports=allowed_ports)[0]


def _extract_embedded_urls_from_text(text: str) -> List[str]:
    found: List[str] = []
    for m in _EMBEDDED_SCHEME_URL_RE.finditer(text):
        found.append(m.group(0).rstrip(".,;"))
    stripped = _EMBEDDED_SCHEME_URL_RE.sub(" ", text)
    for m in _EMBEDDED_BARE_HOST_RE.finditer(stripped):
        found.append(m.group(0))
    return found


def _collect_url_from_str(
    text: str,
    explicit_urls: List[str],
    embedded_urls: List[str],
    key_hint: str,
    include_task_text: bool,
) -> None:
    """Classifica una stringa foglia in URL espliciti o embedded per la validazione loopback."""
    if key_hint in _URL_KEY_NORM_NAMES:
        explicit_urls.append(text)
    elif include_task_text and key_hint in _TASK_TEXT_KEY_NORM_NAMES:
        embedded_urls.extend(_extract_embedded_urls_from_text(text))
    elif (
        "://" in text
        or text.strip().lower().startswith(_SUSPICIOUS_SCHEME_PREFIXES)
        or _EMBEDDED_BARE_HOST_RE.search(text)
    ):
        embedded_urls.extend(_extract_embedded_urls_from_text(text) or [text])


def _collect_urls_recursive(
    obj: Any,
    explicit_urls: List[str],
    embedded_urls: List[str],
    *,
    key_hint: str = "",
    include_task_text: bool = False,
    depth: int = 0,
) -> None:
    if depth > 8 or obj is None:
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            _collect_urls_recursive(
                v,
                explicit_urls,
                embedded_urls,
                key_hint=_norm_key(k),
                include_task_text=include_task_text,
                depth=depth + 1,
            )
        return
    if isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_urls_recursive(
                item,
                explicit_urls,
                embedded_urls,
                key_hint=key_hint,
                include_task_text=include_task_text,
                depth=depth + 1,
            )
        return
    if isinstance(obj, str):
        _collect_url_from_str(obj, explicit_urls, embedded_urls, key_hint, include_task_text)


def _extract_all_urls(
    raw_args: Any, *, include_task_text: bool = False
) -> Tuple[List[str], List[str]]:
    explicit_urls: List[str] = []
    embedded_urls: List[str] = []
    _collect_urls_recursive(
        raw_args, explicit_urls, embedded_urls, include_task_text=include_task_text
    )
    return explicit_urls, embedded_urls


def _validate_url_list(
    urls: Iterable[str], allowed_ports: Optional[Iterable[int]], tool_label: str
) -> Optional[Dict[str, Any]]:
    for raw_u in urls:
        ok, code = validate_loopback_url(raw_u, allowed_ports=allowed_ports)
        if not ok:
            return _deny("BROWSER_URL_DENIED", f"Blocked '{tool_label}' URL ({code}): {raw_u!r}")
    return None


def _is_ro_browser_mcp(tool_low: str) -> bool:
    return tool_low in _RO_BROWSER_MCP_TOOLS or tool_low.startswith(_RO_BROWSER_MCP_PREFIXES)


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


__all__ = [
    "BROWSER_LOOPBACK_TTL_SEC",
    "FORBIDDEN_LOOPBACK_PORTS",
    "_ALLOWED_HOSTS",
    "_BARE_EXT_EXCLUSIONS",
    "_DENIED_BROWSER_MCP_TOOLS",
    "_EMBEDDED_BARE_HOST_RE",
    "_EMBEDDED_SCHEME_URL_RE",
    "_INTERACTIVE_BROWSER_MCP_TOOLS",
    "_NAV_BROWSER_MCP_TOOLS",
    "_RO_BROWSER_MCP_PREFIXES",
    "_RO_BROWSER_MCP_TOOLS",
    "_SUSPICIOUS_SCHEME_PREFIXES",
    "_TASK_TEXT_KEY_NORM_NAMES",
    "_URL_KEY_NORM_NAMES",
    "_check_port_against_allowed",
    "_collect_url_from_str",
    "_collect_urls_recursive",
    "_deny",
    "_extract_all_urls",
    "_extract_embedded_urls_from_text",
    "_extract_loopback_host",
    "_is_ro_browser_mcp",
    "_norm_key",
    "_parse_cli_ports",
    "_parse_cli_ttl",
    "_parse_loopback_url_raw",
    "_validate_grant_ttl",
    "_validate_loopback_port",
    "_validate_ports",
    "_validate_url_list",
    "is_allowed_loopback_url",
    "validate_loopback_url",
]
