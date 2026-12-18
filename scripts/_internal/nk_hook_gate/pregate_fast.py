"""Pre-gate veloce, parser CLI e JSON pure-stdlib (PreToolUse RO e Stop pulito) per nk_hook_gate."""

from __future__ import annotations

import errno
import os
import stat
import sys

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Dict, Mapping, Optional, Sequence

_VALID_SUBCOMMANDS = frozenset(("probe", "session-start", "write-gate", "post-tool-use", "fasttrack", "integrity", "stop-evidence", "pre-invocation", "browser-loopback"))
_BOOL_FLAGS = {
    "--shadow": "shadow", "--enforce-stop": "enforce_stop", "--native-contract": "native_contract",
    "--strict-external": "strict_external", "--init": "init", "--check": "check", "--ro-only": "ro_only",
}
_VAL_FLAGS = {
    "--event": "event", "--conversation-id": "conversation_id", "--project-root": "project_root",
    "--target": "target", "--command": "command", "--content": "content", "--transcript": "transcript",
    "--action": "action", "--ports": "ports", "--ttl-sec": "ttl_sec", "--lease-id": "lease_id",
}
_JSON_WS = " \t\r\n"
_FAST_JSON_LITS = {"t": ("true", True), "f": ("false", False), "n": ("null", None)}
_FAST_JSON_ERR = object()
_MAX_FAST_JSON_DEPTH = 32

_PREGATE_RO_TOOLS = frozenset(("read_file", "view_file", "view_file_outline", "view_code_item", "list_dir", "find_by_name", "grep_search"))
_PREGATE_NK_TRACKING_TOOLS = frozenset(("read_file", "view_file"))
_PREGATE_NK_TRACKING_EXACT = frozenset(("nk_tracking/active_context.md", "nk_tracking/quality_baseline.json"))
_PREGATE_NK_TRACKING_PREFIX = "nk_tracking/reports_and_briefs/"
_PREGATE_PATH_KEYS = (
    "TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path", "file_path", "filePath",
    "SearchPath", "search_path", "searchPath", "SearchDirectory", "search_directory", "searchDirectory",
    "DirectoryPath", "directory_path", "directoryPath", "file", "target",
)
_PREGATE_UNSAFE_KEYS = frozenset((
    "CommandLine", "command_line", "command", "cmd",
    "Content", "content", "CodeContent", "code_content",
    "Replacement", "replacement", "ReplacementContent", "replacement_content",
    "ReplacementChunks", "replacement_chunks", "new_string", "new_str",
    "ServerName", "server_name", "serverName",
    "ToolName", "mcp_tool_name", "mcpToolName",
))
_PREGATE_FILTER_KEYS = ("Includes", "includes", "Pattern", "pattern", "Glob", "glob", "Query", "query")
_PREGATE_SENSITIVE = (
    ".gemini", "gemini", "holdout", "oracle_lock", "governance_lock", "tensor_rsi_lock",
    "nk_tracking", "commit_train", "tensor_sessions", "nk proget/online", "appdata",
    "nk_holdout", "%temp%", "%tmp%", "%userprofile%", "%localappdata%", "%appdata%",
    "%home%", "%homedrive%", "%homepath%", "%systemroot%", "%windir%", "%comspec%",
    "~", "$env:", "${env:", "$home", "$(", "../", "..\\", "/..", "\\..",
    ".ssh", ".aws", ".gnupg", "id_rsa", "id_ed25519", "credentials", "nk_secret", ".key", ".pem", ".env",
)
_PREGATE_EX06_ENV = (
    "NK_HOLDOUT_DIR", "NK_COMMIT_TRAIN_DIR", "NK_TEST_EX06_ROOT",
    "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH",
    "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_COMMAND_LEDGER_PATH",
    "NK_NIGHT_MODE", "NK_NIGHT_WORKER_ROLE",
)


class _FastJsonReject(ValueError):
    """Rifiuto fail-closed per chiavi JSON duplicate o profondita > 32."""


class _HookCliArgs:
    """Contenitore leggero per argomenti CLI senza importare types o argparse."""

    def __init__(self) -> None:
        self.subcommand = "probe"
        self.event = "Unknown"
        self.conversation_id: Optional[str] = None
        self.project_root: Optional[str] = None
        self.transcript: Optional[str] = None
        self.shadow = False
        self.enforce_stop = False
        self.native_contract = False
        self.strict_external = False
        self.ro_only = False
        self.target = ""
        self.command = ""
        self.content = ""
        self.init = False
        self.check = False
        self.action = "status"
        self.ports = ""
        self.ttl_sec = ""
        self.lease_id = ""


def _argparse_fallback_help(argv: Optional[Sequence[str]]) -> Any:
    """Carica argparse solo per -h/--help o errori CLI preservando l'output standard."""
    import argparse

    parser = argparse.ArgumentParser(description="NK Hub Fast Stdlib Hook Gate V2")
    parser.add_argument("subcommand", nargs="?", default="probe", choices=("probe", "session-start", "write-gate", "post-tool-use", "fasttrack", "stop-evidence", "integrity", "pre-invocation", "browser-loopback"))
    parser.add_argument("--event", type=str, default="Unknown")
    parser.add_argument("--conversation-id", type=str, default=None)
    parser.add_argument("--project-root", type=str, default=None)
    parser.add_argument("--transcript", type=str, default=None)
    parser.add_argument("--target", type=str, default="")
    parser.add_argument("--command", type=str, default="")
    parser.add_argument("--content", type=str, default="")
    parser.add_argument("--action", type=str, default="status")
    parser.add_argument("--ports", type=str, default="")
    parser.add_argument("--ttl-sec", type=str, default="")
    parser.add_argument("--lease-id", type=str, default="")
    parser.add_argument("--init", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--strict-external", action="store_true")
    parser.add_argument("--ro-only", action="store_true")
    parser.add_argument("--native-contract", action="store_true")
    parser.add_argument("--shadow", action="store_true")
    parser.add_argument("--enforce-stop", action="store_true")
    return parser.parse_args(argv)


def _parse_hook_cli_args(argv: Optional[Sequence[str]] = None) -> Any:
    """Analizza gli argomenti CLI senza importare argparse nei percorsi caldi su Python 3.14."""
    tokens = list(sys.argv[1:] if argv is None else argv)
    if "-h" in tokens or "--help" in tokens:
        return _argparse_fallback_help(tokens)
    parsed = _HookCliArgs()
    seen_pos, i, n = False, 0, len(tokens)
    while 0 <= i < n:
        tok = tokens[i]
        if tok in _BOOL_FLAGS:
            setattr(parsed, _BOOL_FLAGS[tok], True)
            i += 1
            continue
        key, eq, val = tok.partition("=")
        if (attr := _VAL_FLAGS.get(key)) is not None:
            if eq:
                setattr(parsed, attr, val)
                i += 1
            elif i + 1 < n:
                setattr(parsed, attr, tokens[i + 1])
                i += 2
            else:
                return _argparse_fallback_help(tokens)
            continue
        if not seen_pos and tok in _VALID_SUBCOMMANDS:
            parsed.subcommand, seen_pos = tok, True
            i += 1
            continue
        return _argparse_fallback_help(tokens)
    return parsed


def _pregate_restore_stdin(raw_stdin: str) -> None:
    """Ripristina sys.stdin per il fallback sul percorso lento."""
    import io

    sys.stdin = io.StringIO(raw_stdin)


def _pregate_read_stdin_raw() -> Optional[str]:
    """Legge stdin grezzo una sola volta senza fallire su pipe Windows."""
    try:
        buf = getattr(sys.stdin, "buffer", None)
        if buf is not None:
            raw_b = buf.read()
            return raw_b.decode("utf-8", errors="replace") if isinstance(raw_b, (bytes, bytearray)) else str(raw_b or "")
        return sys.stdin.read()
    except OSError:
        return None


def _fast_json_skip_ws(s: str, i: int, n: int) -> int:
    while 0 <= i < n and s[i] in _JSON_WS:
        i += 1
    return i


def _fast_json_assert_depth(depth: int) -> None:
    if depth > _MAX_FAST_JSON_DEPTH:
        raise _FastJsonReject("max depth")


def _fast_json_assert_new_key(obj: dict[str, Any], key: str) -> None:
    if key in obj:
        raise _FastJsonReject("duplicate key")


def _fast_json_parse_obj(s: str, i: int, n: int, scan_fn: Any, depth: int = 0) -> tuple[dict[str, Any], int]:
    _fast_json_assert_depth(depth)
    obj: dict[str, Any] = {}
    i = _fast_json_skip_ws(s, i + 1, n)
    if i < n and s[i] == "}":
        return obj, i + 1
    while 0 <= i < n:
        if s[i] != '"':
            raise ValueError("expected key")
        key, i = scan_fn(s, i + 1, True)
        _fast_json_assert_new_key(obj, key)
        i = _fast_json_skip_ws(s, i, n)
        if i >= n or s[i] != ":":
            raise ValueError("expected :")
        val, i = _fast_json_parse_val(s, _fast_json_skip_ws(s, i + 1, n), n, scan_fn, depth + 1)
        obj[key] = val
        i = _fast_json_skip_ws(s, i, n)
        if i < n and s[i] == ",":
            i = _fast_json_skip_ws(s, i + 1, n)
            continue
        if i < n and s[i] == "}":
            return obj, i + 1
        raise ValueError("expected , or }")
    raise ValueError("unterminated object")


def _fast_json_parse_arr(s: str, i: int, n: int, scan_fn: Any, depth: int = 0) -> tuple[list[Any], int]:
    if depth > _MAX_FAST_JSON_DEPTH:
        raise _FastJsonReject("max depth")
    arr: list[Any] = []
    i = _fast_json_skip_ws(s, i + 1, n)
    if i < n and s[i] == "]":
        return arr, i + 1
    while 0 <= i < n:
        val, i = _fast_json_parse_val(s, i, n, scan_fn, depth + 1)
        arr.append(val)
        i = _fast_json_skip_ws(s, i, n)
        if i < n and s[i] == ",":
            i = _fast_json_skip_ws(s, i + 1, n)
            continue
        if i < n and s[i] == "]":
            return arr, i + 1
        raise ValueError("expected , or ]")
    raise ValueError("unterminated array")


def _fast_json_scan_digits(s: str, i: int, n: int) -> int:
    while 0 <= i < n and "0" <= s[i] <= "9":
        i += 1
    return i


def _fast_json_scan_int(s: str, i: int, n: int) -> int:
    j = i + 1 if (i < n and s[i] == "-") else i
    if j >= n:
        raise ValueError("invalid json number")
    if s[j] == "0":
        j += 1
        if j < n and "0" <= s[j] <= "9":
            raise ValueError("leading zero in json number")
        return j
    if "1" <= s[j] <= "9":
        return _fast_json_scan_digits(s, j + 1, n)
    raise ValueError("invalid json integer part")


def _fast_json_scan_frac_exp(s: str, j: int, n: int) -> tuple[bool, int]:
    is_float = False
    if j < n and s[j] == ".":
        is_float, k = True, _fast_json_scan_digits(s, j + 1, n)
        if k == j + 1:
            raise ValueError("missing fraction digits")
        j = k
    if j < n and s[j] in ("e", "E"):
        is_float, j = True, j + (2 if j + 1 < n and s[j + 1] in ("+", "-") else 1)
        k = _fast_json_scan_digits(s, j, n)
        if k == j:
            raise ValueError("missing exponent digits")
        j = k
    return is_float, j


def _fast_json_parse_num(s: str, i: int, n: int) -> tuple[Any, int]:
    j = _fast_json_scan_int(s, i, n)
    is_float, j = _fast_json_scan_frac_exp(s, j, n)
    num_s = s[i:j]
    val: Any = float(num_s) if is_float else int(num_s)
    if is_float and (val != val or abs(val) == float("inf")):
        raise ValueError("non-finite json number")
    return val, j


def _fast_json_parse_val(s: str, i: int, n: int, scan_fn: Any, depth: int = 0) -> tuple[Any, int]:
    if depth > _MAX_FAST_JSON_DEPTH:
        raise _FastJsonReject("max depth")
    if i >= n:
        raise ValueError("unexpected eof")
    ch = s[i]
    if ch == '"':
        return scan_fn(s, i + 1, True)
    if ch == "{":
        return _fast_json_parse_obj(s, i, n, scan_fn, depth)
    if ch == "[":
        return _fast_json_parse_arr(s, i, n, scan_fn, depth)
    if ch in _FAST_JSON_LITS:
        lit, val = _FAST_JSON_LITS[ch]
        if s.startswith(lit, i):
            return val, i + len(lit)
    if ch == "-" or ("0" <= ch <= "9"):
        return _fast_json_parse_num(s, i, n)
    raise ValueError("invalid json")


def _try_fast_json_dict(cleaned: str) -> Any:
    try:
        import _json

        val, end_i = _fast_json_parse_val(cleaned, 0, len(cleaned), _json.scanstring, 0)
        if end_i == len(cleaned):
            return val if isinstance(val, dict) else None
    except (_FastJsonReject, RecursionError):
        return None
    except (ImportError, ValueError, IndexError, TypeError):
        return _FAST_JSON_ERR
    return _FAST_JSON_ERR


def _no_dup_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate key")
        out[k] = v
    return out


def _reject_json_const(tok: str) -> Any:
    raise ValueError(f"invalid json constant: {tok}")


def _pregate_parse_payload(raw_stdin: str) -> Optional[Dict[str, Any]]:
    """Decodifica il payload JSON su dict evitando il caricamento di json sul percorso veloce."""
    cleaned = raw_stdin.lstrip("\ufeff").strip(_JSON_WS)
    if not cleaned:
        return None
    if cleaned == "{}":
        return {}
    fast_res = _try_fast_json_dict(cleaned)
    if fast_res is not _FAST_JSON_ERR:
        return fast_res
    try:
        import json

        payload = json.loads(cleaned, object_pairs_hook=_no_dup_pairs, parse_constant=_reject_json_const)
        return payload if isinstance(payload, dict) else None
    except (ValueError, TypeError, RecursionError):
        return None


def _resolve_prod_scripts_dir() -> str:
    """Risolve la directory scripts di produzione partendo dal percorso reale del modulo."""
    script_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    parent_dir = os.path.dirname(script_dir)
    grand_dir = os.path.dirname(parent_dir)
    great_dir = os.path.dirname(grand_dir)
    if os.path.basename(parent_dir) == ".staging":
        return os.path.join(grand_dir, "scripts")
    if os.path.basename(grand_dir) == "lanes" and os.path.basename(great_dir) == ".staging":
        return os.path.join(os.path.dirname(great_dir), "scripts")
    return script_dir


def _active_sensitive_markers() -> tuple[str, ...]:
    mod = sys.modules.get("nk_hook_gate")
    if mod is not None:
        mod_markers = mod._PREGATE_SENSITIVE
        if mod_markers != _PREGATE_SENSITIVE:
            return mod_markers
    return _PREGATE_SENSITIVE


def _prod_scripts_dir_fallback() -> str:
    return _resolve_prod_scripts_dir()


def _pregate_is_reparse(path_str: str) -> bool:
    try:
        st = os.lstat(path_str)
        return stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x0400) != 0
    except OSError as exc:
        return getattr(exc, "errno", None) != errno.ENOENT


def _pregate_hits_env_prefix(
    low: str, env: Optional[Mapping[str, str]] = None, *, os_name: Optional[str] = None,
) -> bool:
    eff_env = os.environ if env is None else env
    eff_os = os.name if os_name is None else os_name
    cands = [eff_env.get(k, "").strip() for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_DATA_HOME", "TEMP", "TMP", "TMPDIR")]
    if eff_os != "nt":
        cands.extend(("/tmp", "/var/tmp"))
    for ev in cands:
        if not ev:
            continue
        ev_low = os.path.realpath(ev).replace("\\", "/").lower().rstrip("/")
        if ev_low and (low == ev_low or low.startswith(ev_low + "/")):
            return True
    return False


def _pregate_has_sensitive_text(
    text: str, *, check_nk_hub: bool = False, env: Optional[Mapping[str, str]] = None, allow_nk_tracking: bool = False,
) -> bool:
    low = text.replace("\\", "/").lower()
    markers = _active_sensitive_markers()
    if any(mk in low for mk in markers if not (allow_nk_tracking and mk == "nk_tracking")):
        return True
    if "appdata/local/nk_hub" in low or "local/nk_hub" in low:
        return True
    if check_nk_hub and "nk_hub" in low:
        return True
    return _pregate_hits_env_prefix(low, env=env)


def _pregate_normalize_raw_path(
    raw_val: Any, env: Optional[Mapping[str, str]] = None, *, allow_nk_tracking: bool = False,
) -> Optional[str]:
    if not isinstance(raw_val, str) or "\x00" in raw_val:
        return None
    p = raw_val.strip().strip("\"'")
    if not p or _pregate_has_sensitive_text(p, env=env, allow_nk_tracking=allow_nk_tracking):
        return None
    tail = p[2:] if (len(p) >= 2 and p[1] == ":" and p[0].isalpha()) else p
    return None if ":" in tail else p


def _pregate_raw_nkt_safe(raw_p: str) -> bool:
    raw_s = raw_p.replace("\\", "/")
    if raw_p != raw_p.rstrip(". "):
        return False
    tail = raw_s[2:] if (len(raw_s) >= 2 and raw_s[1] == ":" and raw_s[0].isalpha()) else raw_s
    if ":" in tail or any(ch in raw_s for ch in ("~", "$", "%")):
        return False
    return not any(s in (".", "..") or s != s.rstrip(". ") for s in raw_s.split("/") if s)


def _pregate_is_allowed_nk_tracking_ro(raw_p: str, chk_rel: str, tool_name: str) -> bool:
    if tool_name.strip().lower() not in _PREGATE_NK_TRACKING_TOOLS or not _pregate_raw_nkt_safe(raw_p):
        return False
    chk_low = chk_rel.replace("\\", "/").lower()
    if any(not s or s in (".", "..") or s != s.rstrip(". ") or "lock" in s or s.startswith(("secret", "holdout")) for s in chk_low.split("/")):
        return False
    return chk_low in _PREGATE_NK_TRACKING_EXACT or (
        chk_low.startswith(_PREGATE_NK_TRACKING_PREFIX) and len(chk_low) > len(_PREGATE_NK_TRACKING_PREFIX)
    )


def _pregate_has_ancestor_reparse(abs_p: str, ws_real_nc: str) -> bool:
    """Verifica che nessun antenato di abs_p fino a ws_real_nc sia un reparse point."""
    cur = abs_p
    while len(cur) >= len(ws_real_nc):
        if _pregate_is_reparse(cur):
            return True
        if os.path.normcase(cur) == ws_real_nc:
            break
        nxt = os.path.dirname(cur)
        if nxt == cur:
            return True
        cur = nxt
    return False


def _strip_verified_hub_repo_rel(rel_sub: str, ws_norm: str) -> str:
    """Rimuove prefisso iniziale nk_hub/ solo se NK_Hub/scripts e dir reale non-reparse sotto ws_norm."""
    norm_rel = str(rel_sub or "").replace("\\", "/")
    if not norm_rel.lower().startswith("nk_hub/"):
        return rel_sub
    ws_low = str(ws_norm or "").replace("\\", "/").rstrip("/").lower()
    env_dirs = {os.path.realpath(v).replace("\\", "/").lower().rstrip("/") for k in ("LOCALAPPDATA", "XDG_DATA_HOME") if (v := os.environ.get(k, "").strip())}
    if ws_low.endswith(("/appdata/local", "/.local/share")) or ws_low in env_dirs or "local/nk_hub" in norm_rel.lower():
        return rel_sub
    hub_dir = os.path.join(ws_norm, "NK_Hub")
    if not os.path.isdir(hub_dir):
        hub_dir = os.path.join(ws_norm, norm_rel.split("/", 1)[0])
    scripts_dir = os.path.join(hub_dir, "scripts")
    if not os.path.isdir(scripts_dir) or _pregate_is_reparse(hub_dir) or _pregate_is_reparse(scripts_dir):
        return rel_sub
    return norm_rel[7:]


def _pregate_target_allowed(
    p: str, target_chk: Any, chk_rel: str, rel_sub: str, tool_name: str, allow_nkt: bool, env: Optional[Mapping[str, str]],
) -> bool:
    if target_chk and _pregate_has_sensitive_text(target_chk, check_nk_hub=bool(rel_sub), env=env, allow_nk_tracking=allow_nkt):
        return False
    if "nk_tracking" in str(target_chk or "").replace("\\", "/").lower():
        return _pregate_is_allowed_nk_tracking_ro(p, chk_rel, tool_name)
    return True


def _pregate_is_safe_path(
    raw_val: Any, ws_norm: str, ws_real_nc: str, env: Optional[Mapping[str, str]] = None, *, tool_name: str = "",
) -> bool:
    allow_nkt = tool_name.strip().lower() in _PREGATE_NK_TRACKING_TOOLS
    if (p := _pregate_normalize_raw_path(raw_val, env=env, allow_nk_tracking=allow_nkt)) is None:
        return False
    abs_p = os.path.normpath(os.path.abspath(p if os.path.isabs(p) else os.path.join(ws_norm, p)))
    real_p = os.path.realpath(abs_p)
    real_nc = os.path.normcase(real_p)
    ws_pfx = ws_real_nc.rstrip(os.sep) + os.sep
    if real_nc != ws_real_nc and not real_nc.startswith(ws_pfx):
        return False
    rel_sub = real_nc[len(ws_pfx):] if real_nc.startswith(ws_pfx) else ""
    chk_rel = _strip_verified_hub_repo_rel(rel_sub, ws_norm) if rel_sub else ""
    target_chk = chk_rel if rel_sub else real_p
    if os.path.normcase(real_p) != os.path.normcase(abs_p) or _pregate_has_ancestor_reparse(abs_p, ws_real_nc):
        return False
    return _pregate_target_allowed(p, target_chk, chk_rel, rel_sub, tool_name, allow_nkt, env)


def _pregate_extract_ro_args(payload: Dict[str, Any]) -> Optional[tuple[str, Dict[str, Any]]]:
    tc = payload.get("tool_call") or payload.get("toolCall")
    tc_d = tc if isinstance(tc, dict) else {}
    t_raw = payload.get("tool_name") or payload.get("toolName") or tc_d.get("name")
    if not isinstance(t_raw, str) or t_raw.strip().lower() not in _PREGATE_RO_TOOLS:
        return None
    for cand in (payload.get("tool_input"), payload.get("toolInput"), payload.get("arguments"), payload.get("args"), tc_d.get("arguments"), tc_d.get("input")):
        if isinstance(cand, dict):
            return t_raw.strip().lower(), cand
    return None


def _pregate_resolve_ws(args: Any, payload: Dict[str, Any], env: Optional[Mapping[str, str]] = None) -> Optional[tuple[str, str]]:
    raw_ws = args.project_root if (isinstance(args.project_root, str) and args.project_root.strip()) else None
    if raw_ws is None:
        for k in ("projectRoot", "project_root", "workspacePath", "workspace_path", "workspace_root", "cwd"):
            if isinstance(v := payload.get(k), str) and v.strip():
                raw_ws = v.strip()
                break
    if raw_ws is None:
        raw_ws = os.path.dirname(_prod_scripts_dir_fallback())
    ws_abs = os.path.normpath(os.path.abspath(raw_ws))
    ws_real = os.path.realpath(ws_abs)
    if os.path.normcase(ws_real) != os.path.normcase(ws_abs) or _pregate_is_reparse(ws_abs) or not os.path.isdir(ws_real) or _pregate_has_sensitive_text(ws_real, env=env):
        return None
    return ws_abs, os.path.normcase(ws_real)


def _pregate_cli_eligible(args: Any, *, env: Optional[Mapping[str, str]] = None) -> bool:
    if args.subcommand != "write-gate" or args.event != "PreToolUse" or args.shadow or args.target or args.command or args.content:
        return False
    eff_env = os.environ if env is None else env
    return not (eff_env.get("NK_HOOK_DEBUG", "").strip() or any(eff_env.get(k, "").strip() for k in _PREGATE_EX06_ENV))


def _pregate_filter_or_null_unsafe(ro_args: Dict[str, Any], env: Optional[Mapping[str, str]] = None) -> bool:
    if any(isinstance(v, str) and "\x00" in v for v in ro_args.values()):
        return True
    return any(_pregate_has_sensitive_text(str(ro_args.get(k, "")), env=env) for k in _PREGATE_FILTER_KEYS)


def _pregate_ro_args_clean(ro_args: Dict[str, Any], env: Optional[Mapping[str, str]] = None) -> bool:
    if any(ro_args.get(k) not in (None, "", []) for k in _PREGATE_UNSAFE_KEYS):
        return False
    return not _pregate_filter_or_null_unsafe(ro_args, env=env)


def _pregate_allow_payload(args: Any, payload: Dict[str, Any], *, env: Optional[Mapping[str, str]] = None) -> bool:
    if (ro := _pregate_extract_ro_args(payload)) is None:
        return False
    tool_low, ro_args = ro
    if not _pregate_ro_args_clean(ro_args, env=env):
        return False
    if (ws := _pregate_resolve_ws(args, payload, env=env)) is None:
        return False
    paths = [v for k in _PREGATE_PATH_KEYS if (v := ro_args.get(k)) not in (None, "")]
    return bool(paths) and all(_pregate_is_safe_path(p, ws[0], ws[1], env=env, tool_name=tool_low) for p in paths)


def _try_pregate_ro_allow(
    args: Any, *, stdin_text: Optional[str] = None, env: Optional[Mapping[str, str]] = None,
) -> Optional[int]:
    """Zero-import fast pre-gate per read-only PreToolUse su path sicuri nel workspace."""
    if not _pregate_cli_eligible(args, env=env):
        return None
    raw_stdin = _pregate_read_stdin_raw() if stdin_text is None else stdin_text
    if raw_stdin is None:
        return None
    if (payload := _pregate_parse_payload(raw_stdin)) is not None and _pregate_allow_payload(args, payload, env=env):
        print('{"decision": "allow"}' if args.native_contract else '{"allowed": true}')
        return 0
    if stdin_text is None:
        _pregate_restore_stdin(raw_stdin)
    return None


def _pregate_safe_cid(cid: Any) -> bool:
    return isinstance(cid, str) and 1 <= len(cid) <= 64 and all(("a" <= c <= "z") or ("A" <= c <= "Z") or ("0" <= c <= "9") or c in ("_", "-") for c in cid)


def _pregate_resolve_hooks_dir() -> Optional[str]:
    env_h = os.environ.get("NK_HOOKS_TEMP_DIR", "").strip()
    if "%" in env_h:
        return None
    base = env_h or os.environ.get("TEMP", "").strip() or os.environ.get("TMP", "").strip() or os.environ.get("TMPDIR", "").strip()
    if not base or _pregate_is_reparse(base):
        return None
    norm = os.path.normpath(base)
    hdir = norm if os.path.basename(norm).lower() == "nk_hooks" else os.path.join(norm, "nk_hooks")
    return None if _pregate_is_reparse(hdir) else hdir


from _internal.nk_hook_gate.pregate_stop import (  # noqa: F401
    _STOP_CERT_FAST_RE, _STOP_CERT_HINTS, _dir_has_any_entry, _emit_stop_allow,
    _has_pending_queue_or_deferred, _iter_queue_dirs, _parse_stop_bool, _pregate_stop_cid,
    _resolve_repo_h12, _stop_extract_meta, _stop_extract_msg,
    _stop_has_pending_queue_or_tp, _stop_is_early_allow, _stop_needs_slow_path, _try_pregate_stop_fast,
)


def has_stop_queue_sentinel(
    project_root: Optional[str] = None, env: Optional[Mapping[str, str]] = None,
) -> bool:
    """True se esiste il file sentinella STOP_QUEUE nel workspace o nelle directory coda."""
    eff_env = os.environ if env is None else env
    if project_root and os.path.lexists(os.path.join(project_root, "STOP_QUEUE")):
        return True
    if env_q := str(eff_env.get("NK_AUTONOMOUS_QUEUE_PATH", "")).strip():
        q_parent = env_q if os.path.isdir(env_q) else os.path.dirname(env_q)
        if q_parent and os.path.lexists(os.path.join(q_parent, "STOP_QUEUE")):
            return True
    repo_h12 = _resolve_repo_h12(project_root)
    for qdir in _iter_queue_dirs(eff_env):
        if os.path.lexists(os.path.join(qdir, repo_h12, "STOP_QUEUE") if repo_h12 else os.path.join(qdir, "STOP_QUEUE")):
            return True
    return False
