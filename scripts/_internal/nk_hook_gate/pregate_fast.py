"""Pre-gate veloce, parser CLI e JSON pure-stdlib (PreToolUse RO e Stop pulito) per nk_hook_gate."""

from __future__ import annotations

import os
import sys

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Dict, Optional, Sequence

_VALID_SUBCOMMANDS = frozenset(("probe", "session-start", "write-gate", "fasttrack", "integrity", "stop-evidence", "pre-invocation"))
_BOOL_FLAGS = {
    "--shadow": "shadow", "--enforce-stop": "enforce_stop", "--native-contract": "native_contract",
    "--strict-external": "strict_external", "--init": "init", "--check": "check", "--ro-only": "ro_only",
}
_VAL_FLAGS = {
    "--event": "event", "--conversation-id": "conversation_id", "--project-root": "project_root",
    "--target": "target", "--command": "command", "--content": "content", "--transcript": "transcript",
}
_JSON_WS = " \t\r\n"
_FAST_JSON_LITS = {"t": ("true", True), "f": ("false", False), "n": ("null", None)}
_FAST_JSON_ERR = object()

_PREGATE_RO_TOOLS = frozenset(("read_file", "view_file", "view_file_outline", "view_code_item", "list_dir", "find_by_name", "grep_search"))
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
    "NK_HOLDOUT_DIR", "NK_COMMIT_TRAIN_DIR", "NK_GOVERNANCE_HMAC_KEY_PATH",
    "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH",
    "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_COMMAND_LEDGER_PATH",
)
_STOP_CERT_HINTS = ("converged_optimal", "pass", "verified", "fail", "exit")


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


def _argparse_fallback_help(argv: Optional[Sequence[str]]) -> Any:
    """Carica argparse solo per -h/--help o errori CLI preservando l'output standard."""
    import argparse

    parser = argparse.ArgumentParser(description="NK Hub Fast Stdlib Hook Gate V2")
    parser.add_argument("subcommand", nargs="?", default="probe", choices=("probe", "session-start", "write-gate", "fasttrack", "stop-evidence", "integrity", "pre-invocation"))
    parser.add_argument("--event", type=str, default="Unknown")
    parser.add_argument("--conversation-id", type=str, default=None)
    parser.add_argument("--project-root", type=str, default=None)
    parser.add_argument("--transcript", type=str, default=None)
    parser.add_argument("--target", type=str, default="")
    parser.add_argument("--command", type=str, default="")
    parser.add_argument("--content", type=str, default="")
    parser.add_argument("--init", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--strict-external", action="store_true")
    parser.add_argument("--ro-only", action="store_true")
    parser.add_argument("--native-contract", action="store_true")
    parser.add_argument("--shadow", action="store_true")
    parser.add_argument("--enforce-stop", action="store_true")
    return parser.parse_args(argv)


def _parse_hook_cli_args(argv: Optional[Sequence[str]]) -> Any:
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


def _fast_json_parse_obj(s: str, i: int, n: int, scan_fn: Any) -> tuple[dict[str, Any], int]:
    obj: dict[str, Any] = {}
    i = _fast_json_skip_ws(s, i + 1, n)
    if i < n and s[i] == "}":
        return obj, i + 1
    while 0 <= i < n:
        if s[i] != '"':
            raise ValueError("expected key")
        key, i = scan_fn(s, i + 1, True)
        i = _fast_json_skip_ws(s, i, n)
        if i >= n or s[i] != ":":
            raise ValueError("expected :")
        val, i = _fast_json_parse_val(s, _fast_json_skip_ws(s, i + 1, n), n, scan_fn)
        obj[key] = val
        i = _fast_json_skip_ws(s, i, n)
        if i < n and s[i] == ",":
            i = _fast_json_skip_ws(s, i + 1, n)
            continue
        if i < n and s[i] == "}":
            return obj, i + 1
        raise ValueError("expected , or }")
    raise ValueError("unterminated object")


def _fast_json_parse_arr(s: str, i: int, n: int, scan_fn: Any) -> tuple[list[Any], int]:
    arr: list[Any] = []
    i = _fast_json_skip_ws(s, i + 1, n)
    if i < n and s[i] == "]":
        return arr, i + 1
    while 0 <= i < n:
        val, i = _fast_json_parse_val(s, i, n, scan_fn)
        arr.append(val)
        i = _fast_json_skip_ws(s, i, n)
        if i < n and s[i] == ",":
            i = _fast_json_skip_ws(s, i + 1, n)
            continue
        if i < n and s[i] == "]":
            return arr, i + 1
        raise ValueError("expected , or ]")
    raise ValueError("unterminated array")


def _fast_json_parse_num(s: str, i: int, n: int) -> tuple[Any, int]:
    j = i + 1
    while 0 <= j < n and s[j] in "0123456789.eE+-":
        j += 1
    num_s = s[i:j]
    return (float(num_s) if ("." in num_s or "e" in num_s or "E" in num_s) else int(num_s)), j


def _fast_json_parse_val(s: str, i: int, n: int, scan_fn: Any) -> tuple[Any, int]:
    if i >= n:
        raise ValueError("unexpected eof")
    ch = s[i]
    if ch == '"':
        return scan_fn(s, i + 1, True)
    if ch == "{":
        return _fast_json_parse_obj(s, i, n, scan_fn)
    if ch == "[":
        return _fast_json_parse_arr(s, i, n, scan_fn)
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

        val, end_i = _fast_json_parse_val(cleaned, 0, len(cleaned), _json.scanstring)
        if end_i == len(cleaned):
            return val if isinstance(val, dict) else None
    except (ValueError, IndexError, TypeError):
        return _FAST_JSON_ERR
    return _FAST_JSON_ERR


def _pregate_parse_payload(raw_stdin: str) -> Optional[Dict[str, Any]]:
    """Decodifica il payload JSON su dict evitando il caricamento di json sul percorso veloce."""
    cleaned = raw_stdin.lstrip("\ufeff").strip()
    if not cleaned:
        return None
    if cleaned == "{}":
        return {}
    fast_res = _try_fast_json_dict(cleaned)
    if fast_res is not _FAST_JSON_ERR:
        return fast_res
    try:
        import json

        payload = json.loads(cleaned)
        return payload if isinstance(payload, dict) else None
    except (ValueError, TypeError):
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
        if os.path.islink(path_str):
            return True
        st = os.lstat(path_str)
        return (getattr(st, "st_file_attributes", 0) & 0x0400) != 0
    except OSError:
        return False


def _pregate_hits_env_prefix(low: str) -> bool:
    for env_k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "TEMP", "TMP"):
        ev = os.environ.get(env_k, "").strip()
        if not ev:
            continue
        ev_low = os.path.realpath(ev).replace("\\", "/").lower().rstrip("/")
        if ev_low and (low == ev_low or low.startswith(ev_low + "/")):
            return True
    return False


def _pregate_has_sensitive_text(text: str, *, check_nk_hub: bool = False) -> bool:
    low = text.replace("\\", "/").lower()
    if any(mk in low for mk in _active_sensitive_markers()):
        return True
    if "appdata/local/nk_hub" in low or "local/nk_hub" in low:
        return True
    if check_nk_hub and "nk_hub" in low:
        return True
    return _pregate_hits_env_prefix(low)


def _pregate_normalize_raw_path(raw_val: Any) -> Optional[str]:
    if not isinstance(raw_val, str) or "\x00" in raw_val:
        return None
    p = raw_val.strip().strip("\"'")
    if not p or _pregate_has_sensitive_text(p):
        return None
    tail = p[2:] if (len(p) >= 2 and p[1] == ":" and p[0].isalpha()) else p
    return None if ":" in tail else p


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


def _pregate_is_safe_path(raw_val: Any, ws_norm: str, ws_real_nc: str) -> bool:
    if (p := _pregate_normalize_raw_path(raw_val)) is None:
        return False
    abs_p = os.path.normpath(os.path.abspath(p if os.path.isabs(p) else os.path.join(ws_norm, p)))
    real_p = os.path.realpath(abs_p)
    real_nc = os.path.normcase(real_p)
    ws_pfx = ws_real_nc.rstrip(os.sep) + os.sep
    if real_nc != ws_real_nc and not real_nc.startswith(ws_pfx):
        return False
    rel_sub = real_nc[len(ws_pfx):] if real_nc.startswith(ws_pfx) else ""
    if os.path.normcase(real_p) != os.path.normcase(abs_p) or _pregate_has_sensitive_text(rel_sub or real_p, check_nk_hub=bool(rel_sub)):
        return False
    return not _pregate_has_ancestor_reparse(abs_p, ws_real_nc)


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


def _pregate_resolve_ws(args: Any, payload: Dict[str, Any]) -> Optional[tuple[str, str]]:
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
    if os.path.normcase(ws_real) != os.path.normcase(ws_abs) or _pregate_is_reparse(ws_abs) or not os.path.isdir(ws_real) or _pregate_has_sensitive_text(ws_real):
        return None
    return ws_abs, os.path.normcase(ws_real)


def _pregate_cli_eligible(args: Any) -> bool:
    if args.subcommand != "write-gate" or args.event != "PreToolUse" or args.shadow or args.target or args.command or args.content:
        return False
    return not (os.environ.get("NK_HOOK_DEBUG", "").strip() or any(os.environ.get(k, "").strip() for k in _PREGATE_EX06_ENV))


def _pregate_filter_or_null_unsafe(ro_args: Dict[str, Any]) -> bool:
    if any(isinstance(v, str) and "\x00" in v for v in ro_args.values()):
        return True
    return any(_pregate_has_sensitive_text(str(ro_args.get(k, ""))) for k in _PREGATE_FILTER_KEYS)


def _pregate_ro_args_clean(ro_args: Dict[str, Any]) -> bool:
    if any(ro_args.get(k) not in (None, "", []) for k in _PREGATE_UNSAFE_KEYS):
        return False
    return not _pregate_filter_or_null_unsafe(ro_args)


def _pregate_allow_payload(args: Any, payload: Dict[str, Any]) -> bool:
    if (ro := _pregate_extract_ro_args(payload)) is None:
        return False
    ro_args = ro[1]
    if not _pregate_ro_args_clean(ro_args):
        return False
    if (ws := _pregate_resolve_ws(args, payload)) is None:
        return False
    paths = [v for k in _PREGATE_PATH_KEYS if (v := ro_args.get(k)) not in (None, "")]
    return bool(paths) and all(_pregate_is_safe_path(p, ws[0], ws[1]) for p in paths)


def _try_pregate_ro_allow(args: Any) -> Optional[int]:
    """Zero-import fast pre-gate per read-only PreToolUse su path sicuri nel workspace."""
    if not _pregate_cli_eligible(args):
        return None
    if (raw_stdin := _pregate_read_stdin_raw()) is None:
        return None
    if (payload := _pregate_parse_payload(raw_stdin)) is not None and _pregate_allow_payload(args, payload):
        print('{"decision": "allow"}' if args.native_contract else '{"allowed": true}')
        return 0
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


def _pregate_stop_cid(args: Any, payload: Dict[str, Any]) -> tuple[str, bool]:
    for raw in (args.conversation_id, payload.get("conversationId"), payload.get("conversation_id"), os.environ.get("NK_CONVERSATION_ID")):
        if _pregate_safe_cid(raw):
            return str(raw), str(raw).startswith("default_")
    import hashlib

    ws = os.path.dirname(_prod_scripts_dir_fallback())
    return f"default_{hashlib.sha256(os.path.realpath(ws).lower().encode('utf-8')).hexdigest()[:10]}", True


def _dir_has_any_entry(qdir: str) -> bool:
    if not os.path.isdir(qdir):
        return False
    try:
        with os.scandir(qdir) as it:
            return next(it, None) is not None
    except OSError:
        return True


def _stop_has_pending_queue_or_tp(conv_id: str, is_def: bool, term_reason: str, cont_active: bool, fully_idle: bool, payload: Dict[str, Any]) -> bool:
    if not is_def:
        if os.environ.get("NK_AUTONOMOUS_QUEUE_PATH", "").strip():
            return True
        la = os.environ.get("LOCALAPPDATA", "").strip() or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        if _dir_has_any_entry(os.path.join(la, "nk_hub", "queues")):
            return True
    if term_reason == "NO_TOOL_CALL" and fully_idle and not cont_active:
        if payload.get("transcriptPath") or payload.get("transcript_path"):
            return True
        if not is_def:
            home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
            if os.path.exists(os.path.join(home, ".gemini", "antigravity", "brain", conv_id, ".system_generated", "logs", "transcript.jsonl")):
                return True
    return False


def _emit_stop_allow(native_contract: bool) -> int:
    print('{"decision": "allow"}' if native_contract else "{}")
    return 0


def _parse_stop_bool(raw: Any, default: bool = True) -> bool:
    """Converte un flag booleano Stop evitando falsi positivi su stringhe false/0/no/off."""
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off", ""):
            return False
        return default
    if isinstance(raw, int):
        return raw != 0
    return default


def _stop_extract_meta(payload: Dict[str, Any]) -> tuple[str, bool, bool]:
    raw_term = payload.get("terminationReason") if "terminationReason" in payload else payload.get("termination_reason", "NO_TOOL_CALL")
    term_reason = str(raw_term or "NO_TOOL_CALL").strip().upper() or "NO_TOOL_CALL"
    raw_cont = payload.get("continuationActive") if "continuationActive" in payload else payload.get("continuation_active", False)
    raw_idle = payload.get("fullyIdle") if "fullyIdle" in payload else payload.get("fully_idle", True)
    return term_reason, (raw_cont is True), _parse_stop_bool(raw_idle, default=True)


def _stop_is_early_allow(term_reason: str, cont_active: bool) -> bool:
    return cont_active or term_reason in ("ERROR", "USER_CANCELED", "INJECTED_RESPONSE") or term_reason.startswith(("MAX_", "TERMINAL_"))


def _stop_extract_msg(payload: Dict[str, Any]) -> str:
    return str(payload.get("content") or payload.get("message") or payload.get("response") or payload.get("last_assistant_message") or payload.get("lastAssistantMessage") or "")


def _stop_needs_slow_path(
    conv_id: str, is_def: bool, term_reason: str, cont_active: bool, fully_idle: bool, payload: Dict[str, Any]
) -> bool:
    msg = _stop_extract_msg(payload)
    if not msg or any(kw in msg.lower() for kw in _STOP_CERT_HINTS):
        return True
    return _stop_has_pending_queue_or_tp(conv_id, is_def, term_reason, cont_active, fully_idle, payload)


def _try_pregate_stop_fast(args: Any) -> Optional[int]:
    """Zero-import fast pre-gate per Stop pulito privo di claim certificativi, retry o code attive."""
    if args.subcommand != "stop-evidence" or args.event != "Stop" or args.shadow or os.environ.get("NK_HOOK_DEBUG", "").strip():
        return None
    if (raw_stdin := _pregate_read_stdin_raw()) is None:
        return None
    if (payload := _pregate_parse_payload(raw_stdin)) is None or (hdir := _pregate_resolve_hooks_dir()) is None:
        _pregate_restore_stdin(raw_stdin)
        return None
    conv_id, is_def = _pregate_stop_cid(args, payload)
    if os.path.exists(os.path.join(hdir, f"stop_retry_{conv_id}.json")) or os.path.exists(os.path.join(hdir, f"queue_cont_{conv_id}.json")):
        _pregate_restore_stdin(raw_stdin)
        return None
    term_reason, cont_active, fully_idle = _stop_extract_meta(payload)
    if _stop_is_early_allow(term_reason, cont_active):
        return _emit_stop_allow(args.native_contract)
    if _stop_needs_slow_path(conv_id, is_def, term_reason, cont_active, fully_idle, payload):
        _pregate_restore_stdin(raw_stdin)
        return None
    return _emit_stop_allow(args.native_contract)
