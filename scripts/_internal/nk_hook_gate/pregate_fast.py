"""Pre-gate veloce pure-stdlib (PreToolUse RO e Stop pulito) per nk_hook_gate."""

from __future__ import annotations

import os
import sys

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Dict, Optional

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
_PREGATE_SENSITIVE = (".gemini", "gemini", "holdout", "oracle_lock", "nk_tracking", "nk proget/online", "appdata", "nk_holdout", "%temp%", "~", "%", "$", "..", ".key", ".pem", ".env")
_PREGATE_EX06_ENV = (
    "NK_HOLDOUT_DIR", "NK_COMMIT_TRAIN_DIR", "NK_GOVERNANCE_HMAC_KEY_PATH",
    "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH",
    "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_COMMAND_LEDGER_PATH",
)
_STOP_CERT_HINTS = ("converged_optimal", "pass", "verified", "fail", "exit")


def _active_sensitive_markers() -> tuple[str, ...]:
    mod = sys.modules.get("nk_hook_gate")
    if mod is not None:
        mod_markers = mod._PREGATE_SENSITIVE
        if mod_markers != _PREGATE_SENSITIVE:
            return mod_markers
    return _PREGATE_SENSITIVE


def _prod_scripts_dir_fallback() -> str:
    from _internal.nk_hook_gate.pregate_json_cli import _resolve_prod_scripts_dir

    return _resolve_prod_scripts_dir()


def _pregate_is_reparse(path_str: str) -> bool:
    try:
        if os.path.islink(path_str):
            return True
        st = os.lstat(path_str)
        return (getattr(st, "st_file_attributes", 0) & 0x0400) != 0
    except OSError:
        return False


def _pregate_has_sensitive_text(text: str) -> bool:
    low = text.replace("\\", "/").lower()
    if any(mk in low for mk in _active_sensitive_markers()):
        return True
    for env_k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "TEMP", "TMP"):
        if ev := os.environ.get(env_k, "").strip():
            ev_low = os.path.realpath(ev).replace("\\", "/").lower().rstrip("/")
            if ev_low and (low == ev_low or low.startswith(ev_low + "/")):
                return True
    return False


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
    if os.path.normcase(real_p) != os.path.normcase(abs_p) or _pregate_has_sensitive_text(real_p):
        return False
    real_nc = os.path.normcase(real_p)
    ws_pfx = ws_real_nc.rstrip(os.sep) + os.sep
    if real_nc != ws_real_nc and not real_nc.startswith(ws_pfx):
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
    from _internal.nk_hook_gate import pregate_json_cli as _pjc

    if (raw_stdin := _pjc._pregate_read_stdin_raw()) is None:
        return None
    if (payload := _pjc._pregate_parse_payload(raw_stdin)) is not None and _pregate_allow_payload(args, payload):
        print('{"decision": "allow"}' if args.native_contract else "{}")
        return 0
    _pjc._pregate_restore_stdin(raw_stdin)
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
    from _internal.nk_hook_gate import pregate_json_cli as _pjc

    if (raw_stdin := _pjc._pregate_read_stdin_raw()) is None:
        return None
    if (payload := _pjc._pregate_parse_payload(raw_stdin)) is None or (hdir := _pregate_resolve_hooks_dir()) is None:
        _pjc._pregate_restore_stdin(raw_stdin)
        return None
    conv_id, is_def = _pregate_stop_cid(args, payload)
    if os.path.exists(os.path.join(hdir, f"stop_retry_{conv_id}.json")) or os.path.exists(os.path.join(hdir, f"queue_cont_{conv_id}.json")):
        _pjc._pregate_restore_stdin(raw_stdin)
        return None
    term_reason, cont_active, fully_idle = _stop_extract_meta(payload)
    if _stop_is_early_allow(term_reason, cont_active):
        return _emit_stop_allow(args.native_contract)
    if _stop_needs_slow_path(conv_id, is_def, term_reason, cont_active, fully_idle, payload):
        _pjc._pregate_restore_stdin(raw_stdin)
        return None
    return _emit_stop_allow(args.native_contract)
