#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gate runtime leggero HookGateV2 pure-stdlib con lazy loading e zero crash cp1252. (@domain_id: DOM-01)"""

from __future__ import annotations

import errno
import os
import stat
import sys

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Dict, Optional, Sequence, Tuple

try:
    from _boot import resolve_prod_scripts_dir as _boot_resolve_prod_dir

    _SCRIPT_DIR, _PROD_SCRIPTS_DIR, _ = _boot_resolve_prod_dir(__file__)
except ImportError:
    _SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
    _P, _G = os.path.dirname(_SCRIPT_DIR), os.path.dirname(os.path.dirname(_SCRIPT_DIR))
    _GG = os.path.dirname(_G)
    _PROD_SCRIPTS_DIR = os.path.join(_G, "scripts") if os.path.basename(_P) == ".staging" else (os.path.join(os.path.dirname(_GG), "scripts") if os.path.basename(_G) == "lanes" and os.path.basename(_GG) == ".staging" else _SCRIPT_DIR)
for _cand_dir in ((_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)):
    if _cand_dir and _cand_dir not in sys.path and os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)

_FACADE_INITIALIZED = False
_FAST_RO_TOOLS = ("read_file", "view_file", "view_file_outline", "view_code_item", "list_dir", "find_by_name", "grep_search")
_INLINE_STG_TOOLS = ("write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content")
_INLINE_STG_TARGET_KEYS = ("TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path", "file_path", "filePath", "NotebookPath", "notebook_path", "file", "target")
_INLINE_STG_SENSITIVE = ("nk_genome/plans", "patch_notes.md", "lock.json", "active.json", "oracle_holdout", "holdout", "nk proget/online", ".deleted_files.json", "nk_hooks", "nk_parallel", "nk_mission_hub")
_INLINE_NKT_TOOLS = ("read_file", "view_file")
_INLINE_NKT_EXACT = ("nk_tracking/active_context.md", "nk_tracking/quality_baseline.json")
_FAST_RO_PATH_KEYS = ("TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path", "file_path", "filePath", "SearchPath", "search_path", "searchPath", "SearchDirectory", "search_directory", "searchDirectory", "DirectoryPath", "directory_path", "directoryPath", "file", "target")
_FAST_RO_UNSAFE_KEYS = ("CommandLine", "command_line", "command", "cmd", "Content", "content", "CodeContent", "code_content", "Replacement", "replacement", "ReplacementContent", "replacement_content", "ReplacementChunks", "replacement_chunks", "new_string", "new_str", "ServerName", "server_name", "serverName", "ToolName", "mcp_tool_name", "mcpToolName")
_FAST_RO_FILTER_KEYS = ("Includes", "includes", "Pattern", "pattern", "Glob", "glob", "Query", "query")
_FAST_D4_MARKERS = (".gemini", "gemini", "holdout", "oracle_lock", "governance_lock", "tensor_rsi_lock", "nk_tracking", "commit_train", "tensor_sessions", "appdata", "nk_holdout", "nk proget/online", "%temp%", "%tmp%", "%userprofile%", "%localappdata%", "%appdata%", "%home%", "%homedrive%", "%homepath%", "%systemroot%", "%windir%", "%comspec%", "~", "$env:", "${env:", "$home", "$(", "../", "..\\", "/..", "\\..", ".ssh", ".aws", ".gnupg", "id_rsa", "id_ed25519", "credentials", "nk_secret", ".key", ".pem", ".env")
_FAST_EX06_ENV = ("NK_HOLDOUT_DIR", "NK_COMMIT_TRAIN_DIR", "NK_TEST_EX06_ROOT", "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_COMMAND_LEDGER_PATH", "NK_NIGHT_MODE", "NK_NIGHT_WORKER_ROLE")
_CID_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"

def _evict_prod_nkc_mod(stg_nkc_dir: str) -> None:
    if not os.path.isfile(os.path.join(stg_nkc_dir, "__init__.py")):
        return
    cached = sys.modules.get("_internal.nk_common")
    c_file = os.path.normcase(os.path.realpath(getattr(cached, "__file__", "") or "")) if cached is not None else ""
    if cached is not None and not c_file.startswith(os.path.normcase(os.path.realpath(stg_nkc_dir)) + os.sep):
        for mod_k in [k for k in list(sys.modules) if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")]:
            sys.modules.pop(mod_k, None)

def _legacy_facade_boot() -> None:
    """Fallback overlay legacy quando _boot non e importabile."""
    from _internal.nk_common import _prepend_pkg_overlay, init_nk_facade
    _stg_int_dir = os.path.join(_SCRIPT_DIR, "_internal")
    _stg_nkc_dir = os.path.join(_stg_int_dir, "nk_common")
    if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and os.path.isdir(_stg_nkc_dir):
        _prepend_pkg_overlay("_internal", _stg_int_dir)
        _evict_prod_nkc_mod(_stg_nkc_dir)
        _prepend_pkg_overlay("_internal.nk_common", _stg_nkc_dir)
    init_nk_facade(__file__, pkg="nk_hook_gate")

def _ensure_facade_init() -> None:
    """Inizializza sys.path, overlay _internal e facade_boot solo quando necessario."""
    global _FACADE_INITIALIZED
    if _FACADE_INITIALIZED:
        return
    try:
        from _boot import boot_facade
        boot_facade(__file__, pkg="nk_hook_gate")
    except ImportError:
        _legacy_facade_boot()
    _FACADE_INITIALIZED = True

if __name__ != "__main__":
    _ensure_facade_init()

if False:  # pragma: no cover: specchio statico export lazy per ast_guard_validator
    from _internal.nk_common import init_nk_facade
    from _internal.nk_hook_gate import CommandContext, build_command_context
    from _internal.nk_hook_gate.ast_inline_guard import extract_python_inline_c_payloads, inspect_python_source_mutations, inspect_script_file_ast
    from _internal.nk_hook_gate.cli_dispatch import dispatch_hook_cli
    from _internal.nk_hook_gate.constants import pre_command_gate
    from _internal.nk_hook_gate.pre_invocation import pre_invocation_main
    from _internal.nk_hook_gate.pregate_fast import _HookCliArgs
    from _internal.nk_hook_gate.shell_redaction import build_ast_symtab
    from _internal.nk_hook_gate.write_gate import _handle_write_gate, evaluate_pre_tool_use

def __dir__() -> list[str]:
    """Espone i simboli pubblici lazy della facciata HookGateV2."""
    _ensure_facade_init()
    from _internal.nk_hook_gate import get_lazy_export_map
    return sorted(set(globals()) | set(get_lazy_export_map()) | {"_LAZY_EXPORT_MAP"})

def __getattr__(name: str) -> Any:
    from _internal.nk_hook_gate import get_lazy_export_map, resolve_lazy_export
    if name == "_LAZY_EXPORT_MAP":
        val = get_lazy_export_map()
        globals()[name] = val
        return val
    if (mod_name := resolve_lazy_export(name)) is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    _ensure_facade_init()
    import importlib
    val = getattr(importlib.import_module(mod_name), name)
    if name != "_PREGATE_SENSITIVE":
        globals()[name] = val
    return val

def _inline_read_stdin_raw() -> Optional[str]:
    try:
        if (buf := getattr(sys.stdin, "buffer", None)) is not None:
            raw_b = buf.read()
            return raw_b.decode("utf-8", errors="replace") if isinstance(raw_b, (bytes, bytearray)) else str(raw_b or "")
        return sys.stdin.read()
    except OSError:
        return None

def _inline_restore_stdin(raw_stdin: str) -> None:
    import io
    sys.stdin = io.StringIO(raw_stdin)

def _inline_abort(raw_stdin: str) -> None:
    _inline_restore_stdin(raw_stdin)
    return None
def _json_depth_ok(val: Any, limit: int = 32) -> bool:
    stack: list[tuple[Any, int]] = [(val, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > limit:
            return False
        if isinstance(cur, dict):
            stack.extend((v, depth + 1) for v in cur.values())
        elif isinstance(cur, list):
            stack.extend((v, depth + 1) for v in cur)
    return True
def _inline_no_dup(pairs: list[tuple[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("dup")
        out[k] = v
    return out
def _inline_json_stdlib(cleaned: str) -> Optional[Dict[str, Any]]:
    import json
    def _bad_const(tok: str) -> Any:
        raise ValueError(tok)
    try:
        payload = json.loads(cleaned, object_pairs_hook=_inline_no_dup, parse_constant=_bad_const)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None
    return (payload if isinstance(payload, dict) else {}) if _json_depth_ok(payload, 32) else None
def _inline_json_fast(cleaned: str) -> Optional[Dict[str, Any]]:
    try:
        import _json
    except ImportError:
        return _inline_json_stdlib(cleaned)
    def _bad_const(tok: str) -> Any:
        raise ValueError(tok)
    ctx = type("_JCtx", (), {"object_hook": None, "parse_float": float, "parse_int": int, "parse_constant": staticmethod(_bad_const), "strict": True, "object_pairs_hook": staticmethod(_inline_no_dup)})()
    try:
        payload, end_i = _json.make_scanner(ctx)(cleaned, 0)
    except Exception:
        return None
    if end_i != len(cleaned) or not _json_depth_ok(payload, 32):
        return None
    return payload if isinstance(payload, dict) else {}
def _parse_inline_json_dict(raw_stdin: str) -> Optional[Dict[str, Any]]:
    cleaned = raw_stdin.lstrip("\ufeff").strip()
    return {} if (not cleaned or cleaned == "{}") else _inline_json_fast(cleaned)

def _inline_is_reparse(path_str: str) -> bool:
    try:
        st = os.lstat(path_str)
        return stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x0400) != 0
    except OSError as exc:
        return getattr(exc, "errno", None) != errno.ENOENT

def _inline_env_prefixes(*, os_name: Optional[str] = None, env: Optional[Dict[str, str]] = None) -> Tuple[str, ...]:
    eff_env, eff_os = (os.environ if env is None else env), (os.name if os_name is None else os_name)
    evs = [(eff_env.get(k) or "").strip() for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_DATA_HOME", "TEMP", "TMP", "TMPDIR")] + (["/tmp", "/var/tmp"] if eff_os != "nt" else [])
    return tuple(dict.fromkeys(p for ev in evs if ev and (p := os.path.realpath(ev).replace("\\", "/").lower().rstrip("/"))))

def _inline_hits_d4(text: str, *, check_nk_hub: bool = False, allow_nk_tracking: bool = False, env_prefixes: Optional[Tuple[str, ...]] = None) -> bool:
    low = text.replace("\\", "/").lower()
    if any(mk in low for mk in _FAST_D4_MARKERS if not (allow_nk_tracking and mk == "nk_tracking")) or "appdata/local/nk_hub" in low or "local/nk_hub" in low:
        return True
    if check_nk_hub and "nk_hub" in low:
        return True
    prefixes = _inline_env_prefixes() if env_prefixes is None else env_prefixes
    return any(low == p or low.startswith(p + "/") for p in prefixes)

def _inline_safe_ws(cli_root: Optional[str], payload: Dict[str, Any], env_prefixes: Optional[Tuple[str, ...]] = None) -> Optional[Tuple[str, str]]:
    raw_ws = cli_root.strip() if (isinstance(cli_root, str) and cli_root.strip()) else None
    if raw_ws is None:
        raw_ws = next((v.strip() for k in ("projectRoot", "project_root", "workspacePath", "workspace_path", "workspace_root", "cwd") if isinstance(v := payload.get(k), str) and v.strip()), None) or os.path.dirname(_PROD_SCRIPTS_DIR)
    ws_abs, ws_real = os.path.normpath(os.path.abspath(raw_ws)), os.path.realpath(os.path.abspath(raw_ws))
    if os.path.normcase(ws_real) != os.path.normcase(ws_abs) or _inline_is_reparse(ws_abs) or not os.path.isdir(ws_real) or _inline_hits_d4(ws_real, env_prefixes=env_prefixes):
        return None
    return ws_abs, os.path.normcase(ws_real)

def _inline_has_ancestor_reparse(abs_p: str, ws_real_nc: str) -> bool:
    cur = abs_p
    while len(cur) >= len(ws_real_nc):
        if _inline_is_reparse(cur):
            return True
        if os.path.normcase(cur) == ws_real_nc:
            return False
        if (nxt := os.path.dirname(cur)) == cur:
            return True
        cur = nxt
    return False

def _normalize_inline_candidate(raw_val: Any, *, allow_nk_tracking: bool = False, env_prefixes: Optional[Tuple[str, ...]] = None) -> Optional[str]:
    if not isinstance(raw_val, str) or "\x00" in raw_val:
        return None
    p = raw_val.strip().strip("\"'")
    tail = p[2:] if (len(p) >= 2 and p[1] == ":" and p[0].isalpha()) else p
    return None if (not p or ":" in tail or _inline_hits_d4(p, allow_nk_tracking=allow_nk_tracking, env_prefixes=env_prefixes)) else p

def _is_appdata_nk_hub_scope(ws_norm: str, norm_low: str, *, env: Optional[Dict[str, str]] = None) -> bool:
    """True se il path ricade sotto AppData/Local o sotto cache local/nk_hub."""
    ws_low, eff_env = str(ws_norm or "").replace("\\", "/").rstrip("/").lower(), (os.environ if env is None else env)
    env_dirs = {os.path.realpath(v).replace("\\", "/").lower().rstrip("/") for k in ("LOCALAPPDATA", "XDG_DATA_HOME") if (v := (eff_env.get(k) or "").strip())}
    return ws_low.endswith(("/appdata/local", "/.local/share")) or ws_low in env_dirs or "local/nk_hub" in norm_low

def _strip_verified_hub_repo_rel(rel_sub: str, ws_norm: str) -> str:
    """Rimuove prefisso nk_hub/ o nk_hub bare solo se NK_Hub/scripts e dir reale non-reparse sotto ws_norm."""
    norm_rel = str(rel_sub or "").replace("\\", "/")
    norm_low = norm_rel.lower()
    is_bare = norm_low.rstrip("/") == "nk_hub"
    if (not is_bare and not norm_low.startswith("nk_hub/")) or _is_appdata_nk_hub_scope(ws_norm, norm_low):
        return rel_sub
    hub_dir = os.path.join(ws_norm, "NK_Hub")
    if not os.path.isdir(hub_dir):
        hub_dir = os.path.join(ws_norm, norm_rel.split("/", 1)[0])
    scripts_dir = os.path.join(hub_dir, "scripts")
    if not os.path.isdir(scripts_dir) or _inline_is_reparse(hub_dir) or _inline_is_reparse(scripts_dir):
        return rel_sub
    return "" if is_bare else norm_rel[7:]

def _inline_raw_nkt_ok(raw_p: str) -> bool:
    raw_s = raw_p.replace("\\", "/")
    if raw_p != raw_p.rstrip(". "):
        return False
    tail = raw_s[2:] if (len(raw_s) >= 2 and raw_s[1] == ":" and raw_s[0].isalpha()) else raw_s
    if ":" in tail or any(ch in raw_s for ch in ("~", "$", "%")):
        return False
    return not any(s in (".", "..") or s != s.rstrip(". ") for s in raw_s.split("/") if s)

def _inline_allowed_nk_tracking_ro(raw_p: str, chk_rel: str, tool_low: str) -> bool:
    if tool_low not in _INLINE_NKT_TOOLS or not _inline_raw_nkt_ok(raw_p):
        return False
    chk_low = chk_rel.replace("\\", "/").lower()
    if any(not s or s in (".", "..") or s != s.rstrip(". ") or "lock" in s or s.startswith(("secret", "holdout")) for s in chk_low.split("/")):
        return False
    return chk_low in _INLINE_NKT_EXACT or (chk_low.startswith("nk_tracking/reports_and_briefs/") and len(chk_low) > len("nk_tracking/reports_and_briefs/"))

def _inline_ro_target_ok(p: str, target_chk: str, chk_rel: str, rel_sub: str, tool_low: str, allow_nkt: bool, env_prefixes: Optional[Tuple[str, ...]]) -> bool:
    if target_chk and _inline_hits_d4(target_chk, check_nk_hub=bool(rel_sub), allow_nk_tracking=allow_nkt, env_prefixes=env_prefixes):
        return False
    if "nk_tracking" in str(target_chk or "").replace("\\", "/").lower():
        return _inline_allowed_nk_tracking_ro(p, chk_rel, tool_low)
    return True

def _inline_safe_ro_path(raw_val: Any, ws_norm: str, ws_real_nc: str, *, tool_name: str = "", env_prefixes: Optional[Tuple[str, ...]] = None) -> bool:
    tool_low = tool_name.strip().lower()
    allow_nkt = tool_low in _INLINE_NKT_TOOLS
    if (p := _normalize_inline_candidate(raw_val, allow_nk_tracking=allow_nkt, env_prefixes=env_prefixes)) is None:
        return False
    abs_p = os.path.normpath(os.path.abspath(p if os.path.isabs(p) else os.path.join(ws_norm, p)))
    real_nc, ws_pfx = os.path.normcase(os.path.realpath(abs_p)), ws_real_nc.rstrip(os.sep) + os.sep
    if (real_nc != ws_real_nc and not real_nc.startswith(ws_pfx)) or real_nc != os.path.normcase(abs_p):
        return False
    rel_sub = real_nc[len(ws_pfx):] if real_nc.startswith(ws_pfx) else ""
    chk_rel = _strip_verified_hub_repo_rel(rel_sub, ws_norm) if rel_sub else ""
    target_chk = chk_rel if rel_sub else real_nc
    if _inline_has_ancestor_reparse(abs_p, ws_real_nc):
        return False
    return _inline_ro_target_ok(p, target_chk, chk_rel, rel_sub, tool_low, allow_nkt, env_prefixes)

def _scan_cli_flags(tokens: list[str], opt_keys: Tuple[str, ...], start: int = 0) -> Optional[Tuple[Dict[str, Optional[str]], bool]]:
    vals: Dict[str, Optional[str]] = {k: None for k in opt_keys}
    native, i, n = False, start, len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == "--native-contract":
            native = True
        elif tok in ("--shadow", "--target", "--command", "--content"):
            return None
        elif (k := tok.split("=", 1)[0]) in vals:
            k, eq, v = tok.partition("=")
            vals[k] = v if eq else (tokens[i + 1] if i + 1 < n else None)
            i += 1 if eq else 2
            continue
        i += 1
    return vals, native

def _parse_flag_value(tokens: list[str], opt_names: Dict[str, str]) -> Optional[Tuple[bool, str, Optional[str]]]:
    if (res := _scan_cli_flags(tokens, tuple(opt_names))) is None:
        return None
    vals, native = res
    ev = next((vals[k] for k, role in opt_names.items() if role == "event"), None) or "Unknown"
    pr = next((vals[k] for k, role in opt_names.items() if role != "event"), None)
    return (native, ev, pr) if ev == "PreToolUse" else None

def _has_unsafe_inline_ro_fields(ro_args: Dict[str, Any], env_prefixes: Optional[Tuple[str, ...]] = None) -> bool:
    if any(ro_args.get(k) not in (None, "", []) for k in _FAST_RO_UNSAFE_KEYS) or any(isinstance(v, str) and "\x00" in v for v in ro_args.values()):
        return True
    return any(_inline_hits_d4(str(ro_args.get(k, "")), env_prefixes=env_prefixes) for k in _FAST_RO_FILTER_KEYS)

def _inline_ro_tool_name(payload: Dict[str, Any]) -> str:
    tc = payload.get("tool_call") or payload.get("toolCall")
    t_raw = payload.get("tool_name") or payload.get("toolName") or (tc.get("name") if isinstance(tc, dict) else None)
    return t_raw.strip().lower() if isinstance(t_raw, str) else ""

def _inline_extract_args_dict(pay: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tc = pay.get("tool_call") or pay.get("toolCall")
    tc_d = tc if isinstance(tc, dict) else {}
    return next((c for c in (pay.get("tool_input"), pay.get("toolInput"), pay.get("arguments"), pay.get("args"), tc_d.get("arguments"), tc_d.get("input")) if isinstance(c, dict)), None)

def _extract_inline_ro_args(payload: Dict[str, Any], env_prefixes: Optional[Tuple[str, ...]] = None) -> Optional[Dict[str, Any]]:
    if _inline_ro_tool_name(payload) not in _FAST_RO_TOOLS:
        return None
    ro_args = _inline_extract_args_dict(payload)
    return None if (ro_args is None or _has_unsafe_inline_ro_fields(ro_args, env_prefixes=env_prefixes)) else ro_args

def _inline_ro_payload_valid(raw_stdin: str, cli_root: Optional[str]) -> bool:
    if not raw_stdin.lstrip("\ufeff").strip() or (payload := _parse_inline_json_dict(raw_stdin)) is None or not payload:
        return False
    env_pfx = _inline_env_prefixes()
    ro_args = _extract_inline_ro_args(payload, env_prefixes=env_pfx)
    ws = _inline_safe_ws(cli_root, payload, env_prefixes=env_pfx) if ro_args is not None else None
    if ro_args is None or ws is None:
        return False
    tool_low = _inline_ro_tool_name(payload)
    paths = [ro_args[k] for k in _FAST_RO_PATH_KEYS if ro_args.get(k) not in (None, "")]
    return bool(paths) and all(_inline_safe_ro_path(p, ws[0], ws[1], tool_name=tool_low, env_prefixes=env_pfx) for p in paths)

def _try_inline_ro_only(tokens: list[str]) -> Optional[int]:
    """Zero-import fast-allow inline per hook --ro-only (nessun import _internal)."""
    if "--ro-only" not in tokens or "-h" in tokens or "--help" in tokens or os.environ.get("NK_HOOK_DEBUG", "").strip() or any(os.environ.get(k, "").strip() for k in _FAST_EX06_ENV):
        return None
    cli_meta = _parse_flag_value(tokens, {"--event": "event", "--project-root": "project_root"})
    if cli_meta is None or (raw_stdin := _inline_read_stdin_raw()) is None:
        return None
    if not _inline_ro_payload_valid(raw_stdin, cli_meta[2]):
        return _inline_abort(raw_stdin)
    print('{"decision": "allow"}' if cli_meta[0] else '{"allowed": true}')
    return 0

def _parse_preinv_idle_flags(tokens: list[str]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    res = _scan_cli_flags(tokens, ("--conversation-id", "--transcript", "--event"), start=1)
    vals = res[0] if res is not None else {}
    return vals.get("--conversation-id"), vals.get("--transcript"), vals.get("--event")

def _is_valid_inline_cid(raw: Any) -> bool:
    return isinstance(raw, str) and 1 <= len(raw) <= 64 and all(ch in _CID_CHARS for ch in raw)

def _inline_env_cid() -> Optional[str]:
    return os.environ.get("NK_CONVERSATION_ID") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID")

def _should_idle_exit_preinv(raw_stdin: str, conv_id: Optional[str], transcript: Optional[str], event: Optional[str]) -> bool:
    if (p_dict := _parse_inline_json_dict(raw_stdin)) is None:
        return True
    eff_ev = event or str(p_dict.get("hookEventName") or p_dict.get("hook_event_name") or "PreInvocation")
    exp_cid = next((str(c) for c in (conv_id, p_dict.get("conversationId"), p_dict.get("conversation_id"), _inline_env_cid()) if _is_valid_inline_cid(c)), None)
    raw_tp = transcript or p_dict.get("transcriptPath") or p_dict.get("transcript_path")
    has_tp = isinstance(raw_tp, str) and bool(raw_tp.strip())
    return eff_ev not in ("PreInvocation", "PostInvocation") or (not has_tp and (exp_cid is None or exp_cid.startswith("default_")))

def _try_inline_preinvocation_idle(tokens: list[str]) -> Optional[int]:
    """Zero-import fast-exit idle per pre-invocation senza transcript ne conv_id attivo."""
    if not tokens or tokens[0] != "pre-invocation" or "-h" in tokens or "--help" in tokens or (raw_stdin := _inline_read_stdin_raw()) is None:
        return None
    conv_id, transcript, event = _parse_preinv_idle_flags(tokens)
    if _should_idle_exit_preinv(raw_stdin, conv_id, transcript, event):
        print("{}")
        return 0
    return _inline_abort(raw_stdin)
def _inline_stop_hdir() -> Optional[str]:
    env_h = os.environ.get("NK_HOOKS_TEMP_DIR", "").strip()
    base = "" if "%" in env_h else (env_h or os.environ.get("TEMP", "").strip() or os.environ.get("TMP", "").strip() or os.environ.get("TMPDIR", "").strip())
    if not base or _inline_is_reparse(base):
        return None
    hdir = os.path.normpath(base)
    hdir = hdir if os.path.basename(hdir).lower() == "nk_hooks" else os.path.join(hdir, "nk_hooks")
    return None if _inline_is_reparse(hdir) else hdir
def _inline_qdir_busy(qd: str, cid: str) -> bool:
    if os.path.islink(qd) or not os.path.isdir(qd) or os.path.lexists(os.path.join(qd, f"deferred_z2_{cid}.json")):
        return True
    try:
        with os.scandir(qd) as it:
            return next(it, None) is not None
    except OSError:
        return True
def _inline_stop_has_queues(hdir: str, cid: str) -> bool:
    if any(os.path.lexists(os.path.join(hdir, f"{p}_{cid}.json")) for p in ("stop_retry", "queue_cont", "deferred_z2")):
        return True
    la = os.environ.get("LOCALAPPDATA", "").strip() or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    qdirs = [os.path.join(la, "nk_hub", "queues"), os.path.expanduser("~/.local/share/nk_hub/queues")]
    qdirs.extend(os.path.join(ev, *sub) for ek, sub in (("NK_TEST_EX06_ROOT", ("queues",)), ("XDG_DATA_HOME", ("nk_hub", "queues"))) if (ev := os.environ.get(ek, "").strip()))
    return any(_inline_qdir_busy(qd, cid) for qd in qdirs if os.path.lexists(qd))

def _inline_read_dict_file(path_str: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    if not os.path.lexists(path_str):
        return False, None
    if _inline_is_reparse(path_str) or not os.path.isfile(path_str):
        return True, None
    try:
        with open(path_str, "r", encoding="utf-8") as fh:
            return True, _parse_inline_json_dict(fh.read())
    except OSError:
        return True, None
def _inline_pos_int(raw: Any, default: int) -> int:
    return raw if (isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1) else default
def _inline_acs_from_doc(doc: Any, prof: str, is_std: bool) -> Any:
    if not isinstance(doc, dict):
        return None
    if isinstance(profs := doc.get("profiles"), dict):
        blk = profs.get("standard" if is_std else prof) or (None if is_std else profs.get("generation"))
        return blk.get("autonomous_context_shield") if isinstance(blk, dict) else None
    return doc.get("autonomous_context_shield")
def _inline_stop_thresholds(hdir: Optional[str]) -> Tuple[int, int]:
    prof = os.environ.get("NK_MODEL_PROFILE", "generation").strip().lower() or "generation"
    is_std = prof in ("standard", "flash")
    def_tok, def_steps = (80_000, 85) if is_std else (250_000, 150)
    c_res = _inline_read_dict_file(os.path.join(hdir, "acs_thresholds_cache.json")) if hdir else (False, None)
    doc = c_res[1].get("doc") if isinstance(c_res[1], dict) else None
    acs = _inline_acs_from_doc(doc, prof, is_std)
    return (_inline_pos_int(acs.get("z1_tokens"), def_tok), _inline_pos_int(acs.get("z2_steps"), def_steps)) if isinstance(acs, dict) else (def_tok, def_steps)
def _inline_stop_z0_ok(fg: Optional[Dict[str, Any]], hdir: Optional[str] = None) -> Tuple[bool, int]:
    if fg is None or fg.get("is_z3") is True:
        return False, -1
    ep = fg.get("compaction_epoch")
    if isinstance(ep, bool) or not isinstance(ep, int) or ep < 0 or any(fg.get(k) == ep for k in ("z2_pre_epoch", "z3_pre_epoch", "z3_post_epoch")):
        return False, -1
    max_tok, max_steps = _inline_stop_thresholds(hdir)
    toks, steps = fg.get("last_actual_tokens", 0), fg.get("steps", 0)
    ok_num = isinstance(toks, int) and not isinstance(toks, bool) and toks < max_tok and isinstance(steps, int) and not isinstance(steps, bool) and steps < max_steps
    return (True, ep) if ok_num else (False, -1)
def _inline_stop_tp(pay: Dict[str, Any], cid: str, is_def: bool) -> str:
    if isinstance(raw_tp := pay.get("transcriptPath") or pay.get("transcript_path"), str) and raw_tp.strip():
        return raw_tp.strip()
    if is_def:
        return ""
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or os.path.expanduser("~")
    cand = os.path.join(os.path.realpath(os.path.expanduser(home)), ".gemini", "antigravity", "brain", cid, ".system_generated", "logs", "transcript.jsonl")
    return cand if os.path.lexists(cand) else ""
def _inline_stop_idle_ok(hdir: str, cid: str, is_def: bool, pay: Dict[str, Any]) -> bool:
    fg_ex, fg_d = _inline_read_dict_file(os.path.join(hdir, f"fastguard_{cid}.json"))
    if fg_ex and not _inline_stop_z0_ok(fg_d, hdir)[0]:
        return False
    if not (tp := _inline_stop_tp(pay, cid, is_def)):
        return True
    try:
        st = os.lstat(tp)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400) != 0 or not stat.S_ISREG(st.st_mode):
        return False
    ck_ex, ck = _inline_read_dict_file(os.path.join(hdir, f"stop_ckpt_{cid}.json"))
    z0_ok, ep = _inline_stop_z0_ok(fg_d, hdir)
    if not z0_ok or not ck_ex or ck is None or ck.get("epoch") != ep or ck.get("size") != st.st_size or ck.get("mtime_ns") != st.st_mtime_ns:
        return False
    return ck.get("spawned") is not False or ck.get("z0_idle") is True

def _inline_stop_cid(cid_arg: Optional[str], pay: Dict[str, Any]) -> Tuple[str, bool]:
    cid = next((str(c) for c in (cid_arg, pay.get("conversationId"), pay.get("conversation_id"), _inline_env_cid()) if _is_valid_inline_cid(c)), None)
    if cid is not None:
        return cid, cid.startswith("default_")
    import hashlib
    return f"default_{hashlib.sha256(os.path.realpath(os.path.dirname(_PROD_SCRIPTS_DIR)).lower().encode('utf-8')).hexdigest()[:10]}", True
def _inline_stop_term_reason(pay: Dict[str, Any]) -> str:
    raw = pay.get("terminationReason") if "terminationReason" in pay else pay.get("termination_reason", "NO_TOOL_CALL")
    return str(raw or "NO_TOOL_CALL").strip().upper() or "NO_TOOL_CALL"
def _inline_stop_is_early(pay: Dict[str, Any]) -> bool:
    cont = (pay.get("continuationActive") if "continuationActive" in pay else pay.get("continuation_active", False)) is True
    tr = _inline_stop_term_reason(pay)
    return cont or tr in ("ERROR", "USER_CANCELED", "INJECTED_RESPONSE") or tr.startswith(("MAX_", "TERMINAL_"))
def _inline_stop_is_clean_idle(pay: Dict[str, Any]) -> bool:
    if _inline_stop_term_reason(pay) != "NO_TOOL_CALL" or any(pay.get(k) for k in ("content", "message", "response", "last_assistant_message", "lastAssistantMessage")):
        return False
    raw_idle = pay.get("fullyIdle") if "fullyIdle" in pay else pay.get("fully_idle", True)
    return (raw_idle.strip().lower() in ("true", "1", "yes", "on")) if isinstance(raw_idle, str) else (bool(raw_idle) if isinstance(raw_idle, (bool, int)) else True)
def _inline_stop_can_allow(pay: Dict[str, Any], hdir: str, cid: str, is_def: bool) -> bool:
    return True if _inline_stop_is_early(pay) else (_inline_stop_is_clean_idle(pay) and _inline_stop_idle_ok(hdir, cid, is_def, pay))
def _inline_stop_eligible(tokens: list[str]) -> bool:
    return bool(tokens) and tokens[0] == "stop-evidence" and not any(f in tokens for f in ("-h", "--help", "--shadow")) and not os.environ.get("NK_HOOK_DEBUG", "").strip() and not os.environ.get("NK_AUTONOMOUS_QUEUE_PATH", "").strip()
def _try_inline_stop_idle(tokens: list[str]) -> Optional[int]:
    """Zero-import fast-allow inline per Stop pulito (early-allow o {} idle Z0)."""
    if not _inline_stop_eligible(tokens) or (res := _scan_cli_flags(tokens, ("--event", "--conversation-id"), start=1)) is None:
        return None
    vals, native = res
    if vals.get("--event") != "Stop" or (raw_stdin := _inline_read_stdin_raw()) is None:
        return None
    if (pay := _parse_inline_json_dict(raw_stdin)) is None or (hdir := _inline_stop_hdir()) is None:
        return _inline_abort(raw_stdin)
    cid, is_def = _inline_stop_cid(vals.get("--conversation-id"), pay)
    if _inline_stop_has_queues(hdir, cid) or not _inline_stop_can_allow(pay, hdir, cid, is_def):
        return _inline_abort(raw_stdin)
    print('{"decision": "allow"}' if native else "{}")
    return 0
def _inline_stg_target(args: Dict[str, Any]) -> Optional[str]:
    if any(isinstance(args.get(k), str) and args.get(k, "").strip() for k in ("CommandLine", "command_line", "command", "cmd")):
        return None
    found = [v for k in _INLINE_STG_TARGET_KEYS if isinstance(v := args.get(k), str) and v and v == v.strip()]
    raw_p = found[0] if len(set(found)) == 1 else ""
    norm = raw_p.replace("\\", "/").lower()
    tail = norm[2:] if (len(norm) >= 2 and norm[0].isalpha() and norm[1] == ":") else norm
    if "/.staging/lanes/" not in norm or "\x00" in raw_p or raw_p[0] in ("'", '"') or raw_p[-1] in ("'", '"') or raw_p.startswith(("~", "%", "$")) or ":" in tail:
        return None
    return None if (".." in norm.split("/") or ".wal" in norm.split("/") or any(tok in norm for tok in _INLINE_STG_SENSITIVE)) else raw_p
def _inline_verify_lane_hmac(ws_abs: str, lane_id: str, cid: str) -> bool:
    import hashlib, hmac, json, tempfile, time
    if not (_is_valid_inline_cid(cid) and not cid.lower().startswith("default_") and _is_valid_inline_cid(lane_id)):
        return False
    par_base = os.environ.get("NK_PARALLEL_DIR", "").strip() or os.path.join(tempfile.gettempdir(), "nk_parallel")
    la_base = os.environ.get("LOCALAPPDATA", "").strip() or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    h12 = hashlib.sha256(os.path.realpath(ws_abs).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:12]
    reg_p, key_p = os.path.join(par_base, h12, "lane_registry.json"), os.path.join(la_base, "nk_hub", "report_signing_hmac.key")
    if any(_inline_is_reparse(p) for p in (par_base, os.path.dirname(reg_p), os.path.dirname(key_p), key_p)) or not os.path.isfile(key_p):
        return False
    reg_ex, data = _inline_read_dict_file(reg_p)
    lanes = data.get("lanes") if (reg_ex and isinstance(data, dict)) else None
    sig = str(data.get("registry_hmac") or "").lower() if isinstance(data, dict) else ""
    try:
        with open(key_p, "rb") as kfh:
            kb = kfh.read().strip()
        if not kb or not isinstance(lanes, dict) or len(sig) != 64:
            return False
        msg = b"nk-lane-registry-v1:" + json.dumps({"version": int(data.get("version") or 1), "lanes": lanes}, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
        rec = lanes.get(lane_id) if hmac.compare_digest(hmac.new(kb, msg, hashlib.sha256).hexdigest(), sig) else None
        exp = rec.get("expires_at") if (isinstance(rec, dict) and rec.get("active") is True) else None
        return exp is not None and not isinstance(exp, bool) and isinstance(exp, (int, float)) and float(exp) > time.time() and (cid == rec.get("owner_cid") or cid in (rec.get("authorized_cids") or ()))
    except (OSError, ValueError, TypeError):
        return False
def _try_inline_staging_write(tokens: list[str]) -> Optional[int]:
    """Zero-import fast-allow inline per mutazioni in .staging/lanes/<cid>/ previa verifica HMAC."""
    if not tokens or tokens[0] != "write-gate" or any(f in tokens for f in ("--ro-only", "-h", "--help")) or os.environ.get("NK_HOOK_DEBUG", "").strip() or any(os.environ.get(k, "").strip() for k in _FAST_EX06_ENV):
        return None
    if (res := _scan_cli_flags(tokens, ("--event", "--project-root", "--conversation-id"), start=1)) is None or res[0].get("--event") not in (None, "Unknown", "PreToolUse") or (raw_stdin := _inline_read_stdin_raw()) is None:
        return None
    vals, native = res
    if not isinstance(pay := _parse_inline_json_dict(raw_stdin), dict) or not pay or _inline_ro_tool_name(pay) not in _INLINE_STG_TOOLS or (args := _inline_extract_args_dict(pay)) is None or (raw_p := _inline_stg_target(args)) is None or (ws := _inline_safe_ws(vals.get("--project-root"), pay)) is None:
        return _inline_abort(raw_stdin)
    cand = os.path.normpath(raw_p if os.path.isabs(raw_p) else os.path.join(ws[0], raw_p))
    cand_norm, lanes_tok = cand.replace("\\", "/"), "/.staging/lanes/"
    if lanes_tok not in cand_norm.lower() or _inline_has_ancestor_reparse(cand, ws[1]):
        return _inline_abort(raw_stdin)
    tail_segs = [s for s in cand_norm[cand_norm.lower().index(lanes_tok) + len(lanes_tok):].split("/") if s]
    lane_id = tail_segs[0] if len(tail_segs) >= 2 else ""
    cid = next((str(c) for c in (vals.get("--conversation-id"), pay.get("conversationId"), pay.get("conversation_id"), _inline_env_cid()) if _is_valid_inline_cid(c)), "")
    lane_real, cand_real = (os.path.realpath(os.path.join(ws[0], ".staging", "lanes", lane_id)) if lane_id else ""), os.path.realpath(cand)
    try:
        in_lane = bool(lane_real) and os.path.normcase(cand_real) != os.path.normcase(lane_real) and os.path.normcase(os.path.commonpath([lane_real, cand_real])) == os.path.normcase(lane_real)
    except ValueError:
        in_lane = False
    if not in_lane or not _inline_verify_lane_hmac(ws[0], lane_id, cid):
        return _inline_abort(raw_stdin)
    print('{"decision": "allow"}' if native else '{"allowed": true}')
    return 0
def _try_inline_post_tool_use(tokens: list[str]) -> Optional[int]:
    """Zero-import fast-exit per PostToolUse non-orchestrativo (< 40 ms)."""
    if not tokens or tokens[0] != "post-tool-use" or "-h" in tokens or "--help" in tokens or os.environ.get("NK_HOOK_DEBUG", "").strip():
        return None
    if (res := _scan_cli_flags(tokens, ("--event", "--project-root", "--conversation-id"), start=1)) is None or res[0].get("--event") != "PostToolUse" or (raw_stdin := _inline_read_stdin_raw()) is None:
        return None
    if (pay := _parse_inline_json_dict(raw_stdin)) is None:
        return _inline_abort(raw_stdin)
    tool_low, args = _inline_ro_tool_name(pay), _inline_extract_args_dict(pay) or {}
    t_type = str(args.get("TypeName") or args.get("type_name") or args.get("typename") or "").strip().lower()
    act = str(args.get("action") or args.get("Action") or "").strip().lower()
    if (tool_low == "invoke_subagent" and t_type == "teamwork") or (tool_low == "swarm" and act in ("kill", "add", "status")):
        return _inline_abort(raw_stdin)
    print("{}")
    return 0

def _try_inline_entrypoint(tokens: list[str]) -> Optional[int]:
    return next((rc for fn in (_try_inline_ro_only, _try_inline_staging_write, _try_inline_post_tool_use, _try_inline_preinvocation_idle, _try_inline_stop_idle) if (rc := fn(tokens)) is not None), None)
def _run_post_inline_cli(tokens: list[str]) -> int:
    _ensure_facade_init()
    from _internal.nk_hook_gate.pregate_fast import _parse_hook_cli_args, _try_pregate_ro_allow, _try_pregate_stop_fast
    from _internal.nk_hook_gate.cli_dispatch import dispatch_hook_cli
    args = _parse_hook_cli_args(tokens)
    if (pre_rc := _try_pregate_ro_allow(args)) is not None:
        return pre_rc
    if (stop_rc := _try_pregate_stop_fast(args)) is not None:
        return stop_rc
    return dispatch_hook_cli(args)

def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point CLI fast-path lazy senza argparse né pydantic."""
    tokens = list(sys.argv[1:] if argv is None else argv)
    return inline_rc if (inline_rc := _try_inline_entrypoint(tokens)) is not None else _run_post_inline_cli(tokens)

if __name__ == "__main__":
    raise SystemExit(main())
