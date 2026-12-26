#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gate runtime leggero HookGateV2 pure-stdlib con lazy loading e zero crash cp1252. (@domain_id: DOM-01)"""

from __future__ import annotations

import os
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
_INLINE_STG_SENSITIVE = ("nk_genome/plans", "patch_notes.md", "lock.json", "active.json", "oracle_holdout", "holdout", "nk proget/online", ".deleted_files.json", "nk_hooks", "nk_parallel", "nk_mission_hub", ".env", ".key", ".pem", ".ssh", ".aws", ".gnupg", "id_rsa", "id_ed25519", "credentials", "nk_secret")
_INLINE_NKT_TOOLS = ("read_file", "view_file")
_INLINE_NKT_EXACT = ("nk_tracking/active_context.md", "nk_tracking/quality_baseline.json")
_FAST_RO_PATH_KEYS = ("TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path", "file_path", "filePath", "SearchPath", "search_path", "searchPath", "SearchDirectory", "search_directory", "searchDirectory", "DirectoryPath", "directory_path", "directoryPath", "file", "target")
_FAST_RO_UNSAFE_KEYS = ("CommandLine", "command_line", "command", "cmd", "Content", "content", "CodeContent", "code_content", "Replacement", "replacement", "ReplacementContent", "replacement_content", "ReplacementChunks", "replacement_chunks", "new_string", "new_str", "ServerName", "server_name", "serverName", "ToolName", "mcp_tool_name", "mcpToolName")
_FAST_RO_FILTER_KEYS = ("Includes", "includes", "Pattern", "pattern", "Glob", "glob", "Query", "query")
_FAST_D4_MARKERS = (".gemini", "gemini", "holdout", "oracle_lock", "governance_lock", "tensor_rsi_lock", "nk_tracking", "commit_train", "tensor_sessions", "appdata", "nk_holdout", "nk proget/online", "%temp%", "%tmp%", "%userprofile%", "%localappdata%", "%appdata%", "%home%", "%homedrive%", "%homepath%", "%systemroot%", "%windir%", "%comspec%", "~", "$env:", "${env:", "$home", "$(", "../", "..\\", "/..", "\\..", ".ssh", ".aws", ".gnupg", "id_rsa", "id_ed25519", "credentials", "nk_secret", ".key", ".pem", ".env")
_FAST_EX06_ENV = ("NK_HOLDOUT_DIR", "NK_COMMIT_TRAIN_DIR", "NK_TEST_EX06_ROOT", "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_COMMAND_LEDGER_PATH", "NK_NIGHT_MODE", "NK_NIGHT_WORKER_ROLE")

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

from _hook_inline_helpers import (  # noqa: E402
    _inline_abort,
    _inline_env_cid,
    _inline_extract_checked_paths,
    _inline_has_stop_queue_or_night,
    _inline_is_reparse,
    _inline_json_fast,
    _inline_json_stdlib,
    _inline_no_dup,
    _inline_qdir_busy,
    _inline_read_dict_file,
    _inline_read_stdin_raw,
    _inline_restore_stdin,
    _inline_stg_target as _helper_stg_target,
    _inline_stop_can_allow,
    _inline_stop_cid as _helper_stop_cid,
    _inline_stop_eligible,
    _inline_stop_has_queues,
    _inline_stop_hdir,
    _inline_stop_idle_ok,
    _inline_stop_is_clean_idle,
    _inline_stop_is_early,
    _inline_stop_term_reason,
    _inline_stop_thresholds,
    _inline_stop_tp,
    _inline_stop_z0_ok,
    _inline_verify_lane_hmac as _helper_verify_lane_hmac,
    _is_valid_inline_cid,
    _json_depth_ok,
    _parse_inline_json_dict,
)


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

def _inline_payload_ws_root(payload: Dict[str, Any]) -> Optional[str]:
    for key in ("projectRoot", "project_root", "workspacePath", "workspace_path", "workspace_root", "cwd"):
        if isinstance(val := payload.get(key), str) and val.strip():
            return val.strip()
    for list_key in ("workspacePaths", "workspace_paths"):
        ws_list = payload.get(list_key)
        if isinstance(ws_list, (list, tuple)):
            for item in ws_list:
                if isinstance(item, str) and item.strip():
                    return item.strip()
    return None

def _inline_safe_ws(cli_root: Optional[str], payload: Dict[str, Any], env_prefixes: Optional[Tuple[str, ...]] = None) -> Optional[Tuple[str, str]]:
    raw_ws = cli_root.strip() if (isinstance(cli_root, str) and cli_root.strip()) else None
    if raw_ws is None:
        raw_ws = _inline_payload_ws_root(payload) or os.path.dirname(_PROD_SCRIPTS_DIR)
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
    return True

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
        flag_name = tok.split("=", 1)[0]
        if tok == "--native-contract":
            native = True
        elif flag_name in ("--shadow", "--target", "--command", "--content"):
            return None
        elif flag_name in vals:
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

def _inline_has_hyphen_key(args: Dict[str, Any]) -> bool:
    return any(isinstance(k, str) and "-" in k for k in args)

def _extract_inline_ro_args(payload: Dict[str, Any], env_prefixes: Optional[Tuple[str, ...]] = None) -> Optional[Dict[str, Any]]:
    if _inline_ro_tool_name(payload) not in _FAST_RO_TOOLS:
        return None
    ro_args = _inline_extract_args_dict(payload)
    return None if (ro_args is None or _inline_has_hyphen_key(ro_args) or _has_unsafe_inline_ro_fields(ro_args, env_prefixes=env_prefixes)) else ro_args

def _inline_ro_payload_valid(raw_stdin: str, cli_root: Optional[str]) -> bool:
    if not raw_stdin.lstrip("\ufeff").strip() or (payload := _parse_inline_json_dict(raw_stdin)) is None or not payload:
        return False
    env_pfx = _inline_env_prefixes()
    ro_args = _extract_inline_ro_args(payload, env_prefixes=env_pfx)
    ws = _inline_safe_ws(cli_root, payload, env_prefixes=env_pfx) if ro_args is not None else None
    if ro_args is None or ws is None:
        return False
    tool_low = _inline_ro_tool_name(payload)
    paths = _inline_extract_checked_paths(ro_args, _FAST_RO_PATH_KEYS, staging_mode=False)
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

def _inline_stop_cid(cid_arg: Optional[str], pay: Dict[str, Any], prod_scripts_dir: Optional[str] = None) -> Tuple[str, bool]:
    return _helper_stop_cid(cid_arg, pay, _PROD_SCRIPTS_DIR if prod_scripts_dir is None else prod_scripts_dir)

_INLINE_NESTED_WRITE_KEYS = frozenset(("edits", "files", "targets", "changes", "operations", "patches", "replacementchunks"))

def _inline_has_nested_write_key(args: Dict[str, Any]) -> bool:
    return any(isinstance(k, str) and k.strip().lower().replace("_", "").replace("-", "") in _INLINE_NESTED_WRITE_KEYS for k in args)

def _inline_stg_target(args: Dict[str, Any]) -> Optional[str]:
    return _helper_stg_target(args, _INLINE_STG_TARGET_KEYS, _INLINE_STG_SENSITIVE) if not (_inline_has_nested_write_key(args) or _inline_has_hyphen_key(args)) else None

def _inline_verify_lane_hmac(ws_abs: str, lane_id: str, cid: str) -> bool:
    return _helper_verify_lane_hmac(ws_abs, lane_id, cid)

def _inline_collect_temp_hook_dirs() -> Optional[list[str]]:
    import tempfile

    raw_hdir = os.environ.get("NK_HOOKS_TEMP_DIR", "").strip()
    exp_hdir = ""
    if raw_hdir:
        exp_hdir = os.path.expanduser(os.path.expandvars(raw_hdir))
        if "%" in exp_hdir or "$" in exp_hdir:
            return None
    temp_bases = [os.environ.get(k, "").strip() for k in ("TEMP", "TMP", "TMPDIR") if os.environ.get(k, "").strip()]
    try:
        if sys_tmp := tempfile.gettempdir():
            temp_bases.append(sys_tmp)
    except (OSError, FileNotFoundError):
        if not temp_bases:
            return None
    if not temp_bases and os.name != "nt":
        temp_bases.append("/tmp")
    base_dirs = [os.path.join(os.path.expanduser(os.path.expandvars(b)), "nk_hooks") for b in temp_bases]
    return ([exp_hdir] if exp_hdir else []) + base_dirs

def _inline_appdata_hook_dir() -> Tuple[bool, str]:
    la = os.environ.get("LOCALAPPDATA", "").strip()
    if la:
        return True, os.path.join(la, "nk_hub", "hooks")
    if os.name == "nt":
        up = os.environ.get("USERPROFILE", "").strip()
        return (True, os.path.join(up, "AppData", "Local", "nk_hub", "hooks")) if up else (False, "")
    xdg = os.environ.get("XDG_DATA_HOME", "").strip() or os.path.expanduser("~/.local/share")
    return True, (os.path.join(xdg, "nk_hub", "hooks") if xdg else "")

def _inline_hdir_has_fence(hdir: str) -> bool:
    if _inline_is_reparse(hdir):
        return True
    if not os.path.isdir(hdir):
        return False
    try:
        return any(e.name.lower().startswith("wf_") and e.name.lower().endswith(".json") for e in os.scandir(hdir))
    except OSError:
        return True

def _inline_has_active_worker_fence() -> bool:
    """Zero-import fail-closed check: forza bail da fast-path staging se esiste wf_*.json o env incompleta."""
    dirs = _inline_collect_temp_hook_dirs()
    ok_app, app_dir = _inline_appdata_hook_dir()
    if dirs is None or not ok_app:
        return True
    if app_dir:
        dirs.append(app_dir)
    return any(_inline_hdir_has_fence(hdir) for hdir in dict.fromkeys(d for d in dirs if d))

def _inline_path_is_cabina(raw_p: Any) -> bool:
    if not isinstance(raw_p, str) or not raw_p.strip():
        return False
    if "\x00" in raw_p:
        return True
    try:
        return os.path.lexists(os.path.join(os.path.realpath(raw_p.strip()), ".cabina_control_plane"))
    except (OSError, ValueError):
        return True

def _inline_has_cabina_ws(pay: Dict[str, Any], ws_abs: str) -> bool:
    if _inline_path_is_cabina(ws_abs) or _inline_path_is_cabina(os.environ.get("NK_PROJECT_ROOT")):
        return True
    if any(_inline_path_is_cabina(pay.get(k)) for k in ("projectRoot", "project_root", "workspacePath", "workspace_path", "workspace_root", "cwd")):
        return True
    for list_k in ("workspacePaths", "workspace_paths"):
        ws_list = pay.get(list_k)
        if isinstance(ws_list, list) and any(_inline_path_is_cabina(p) for p in ws_list):
            return True
    return False

def _inline_safe_ws_non_cabina(cli_root: Optional[str], pay: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    ws = _inline_safe_ws(cli_root, pay)
    if ws is None or _inline_has_cabina_ws(pay, ws[0]):
        return None
    return ws

def _extract_lane_id_segs(cand_norm: str, lanes_tok: str) -> str:
    segs = [s for s in cand_norm.split("/") if s]
    tok_segs = [s.lower() for s in lanes_tok.split("/") if s]
    segs_low, n_tok = [s.lower() for s in segs], len(tok_segs)
    end = next((idx + n_tok for idx in range(len(segs_low) - n_tok) if segs_low[idx : idx + n_tok] == tok_segs), -1)
    tail = segs[end:] if end >= 0 else []
    return tail[0] if len(tail) >= 2 else ""

def _inline_extract_lane_id(cand_norm: str, lanes_tok: str = "/.staging/lanes/") -> str:
    return _extract_lane_id_segs(cand_norm, lanes_tok)

def _inline_stg_eligible_tokens(tokens: list[str]) -> Optional[Tuple[Dict[str, Optional[str]], bool]]:
    if not tokens or tokens[0] != "write-gate" or os.environ.get("NK_HOOK_DEBUG", "").strip():
        return None
    if any(f.split("=", 1)[0] in ("--ro-only", "-h", "--help") for f in tokens):
        return None
    if any(os.environ.get(k, "").strip() for k in _FAST_EX06_ENV):
        return None
    res = _scan_cli_flags(tokens, ("--event", "--project-root", "--conversation-id"), start=1)
    if res is None or res[0].get("--event") not in (None, "Unknown", "PreToolUse"):
        return None
    return res

def _inline_stg_parse_context(raw_stdin: str, cli_root: Optional[str]) -> Optional[Tuple[Dict[str, Any], str, Tuple[str, str]]]:
    pay = _parse_inline_json_dict(raw_stdin)
    if not isinstance(pay, dict) or not pay or _inline_ro_tool_name(pay) not in _INLINE_STG_TOOLS:
        return None
    args = _inline_extract_args_dict(pay)
    if args is None or (raw_p := _inline_stg_target(args)) is None:
        return None
    ws = _inline_safe_ws_non_cabina(cli_root, pay)
    return (pay, raw_p, ws) if ws is not None else None

def _inline_cand_in_lane(ws_abs: str, lane_id: str, cand: str) -> bool:
    if not lane_id:
        return False
    lane_real = os.path.realpath(os.path.join(ws_abs, ".staging", "lanes", lane_id))
    cand_real = os.path.realpath(cand)
    if os.path.normcase(cand_real) == os.path.normcase(lane_real):
        return False
    try:
        return os.path.normcase(os.path.commonpath([lane_real, cand_real])) == os.path.normcase(lane_real)
    except ValueError:
        return False

def _inline_stg_lane_authorized(ws: Tuple[str, str], raw_p: str, vals: Dict[str, Optional[str]], pay: Dict[str, Any]) -> bool:
    cand = os.path.normpath(raw_p if os.path.isabs(raw_p) else os.path.join(ws[0], raw_p))
    cand_norm, lanes_tok = cand.replace("\\", "/"), "/.staging/lanes/"
    if lanes_tok not in cand_norm.lower() or _inline_has_ancestor_reparse(cand, ws[1]):
        return False
    lane_id = _inline_extract_lane_id(cand_norm, lanes_tok)
    cid = next((str(c) for c in (vals.get("--conversation-id"), pay.get("conversationId"), pay.get("conversation_id"), _inline_env_cid()) if _is_valid_inline_cid(c)), "")
    if _inline_has_stop_queue_or_night(ws[0], cid) or _inline_has_active_worker_fence():
        return False
    return _inline_cand_in_lane(ws[0], lane_id, cand) and _inline_verify_lane_hmac(ws[0], lane_id, cid)

def _try_inline_staging_write(tokens: list[str]) -> Optional[int]:
    """Zero-import fast-allow inline per mutazioni in .staging/lanes/<cid>/ previa verifica HMAC."""
    res = _inline_stg_eligible_tokens(tokens)
    if res is None or (raw_stdin := _inline_read_stdin_raw()) is None:
        return None
    vals, native = res
    ctx = _inline_stg_parse_context(raw_stdin, vals.get("--project-root"))
    if ctx is None:
        return _inline_abort(raw_stdin)
    pay, raw_p, ws = ctx
    if not _inline_stg_lane_authorized(ws, raw_p, vals, pay):
        return _inline_abort(raw_stdin)
    print('{"decision": "allow"}' if native else '{"allowed": true}')
    return 0

def _inline_post_eligible_tokens(tokens: list[str]) -> bool:
    if not tokens or tokens[0] != "post-tool-use" or os.environ.get("NK_HOOK_DEBUG", "").strip():
        return False
    if "-h" in tokens or "--help" in tokens:
        return False
    res = _scan_cli_flags(tokens, ("--event", "--project-root", "--conversation-id"), start=1)
    return res is not None and res[0].get("--event") == "PostToolUse"

def _inline_post_parse_args(pay: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    if (args_d := _inline_extract_args_dict(pay)) is not None:
        return True, args_d
    tc = pay.get("tool_call") or pay.get("toolCall")
    tc_d = tc if isinstance(tc, dict) else {}
    for cand_raw in (pay.get("tool_input"), pay.get("toolInput"), pay.get("arguments"), pay.get("args"), tc_d.get("arguments"), tc_d.get("input")):
        if isinstance(cand_raw, str):
            parsed = _parse_inline_json_dict(cand_raw)
            return (False, {}) if parsed is None else (True, parsed)
    return True, {}

def _inline_post_is_orch_tool(tool_low: str, args: Dict[str, Any]) -> bool:
    t_type = str(args.get("TypeName") or args.get("type_name") or args.get("typename") or "").strip().lower()
    act = str(args.get("action") or args.get("Action") or "").strip().lower()
    return (tool_low == "invoke_subagent" and t_type == "teamwork") or (tool_low == "swarm" and act in ("kill", "add", "status"))

def _try_inline_post_tool_use(tokens: list[str]) -> Optional[int]:
    """Zero-import fast-exit per PostToolUse non-orchestrativo (< 40 ms)."""
    if not _inline_post_eligible_tokens(tokens) or (raw_stdin := _inline_read_stdin_raw()) is None:
        return None
    if (pay := _parse_inline_json_dict(raw_stdin)) is None:
        return _inline_abort(raw_stdin)
    ok_args, args = _inline_post_parse_args(pay)
    if not ok_args or _inline_post_is_orch_tool(_inline_ro_tool_name(pay), args):
        return _inline_abort(raw_stdin)
    print("{}")
    return 0

def _try_inline_entrypoint(tokens: list[str]) -> Optional[int]:
    return next((rc for fn in (_try_inline_ro_only, _try_inline_staging_write) if (rc := fn(tokens)) is not None), None)

def _parse_slim_hook_args(tokens: list[str]) -> Any:
    import types
    sub = "write-gate"
    if tokens and not tokens[0].startswith("-"):
        sub, tokens = tokens[0], tokens[1:]
    ns = types.SimpleNamespace(
        subcommand=sub, event="PreToolUse", native_contract=False, strict_external=False,
        ro_only=False, shadow=False, enforce_stop=False, init=False, check=False,
        target="", command="", content="", conversation_id=None, project_root=None, transcript=None,
        action="status", ports=None, ttl_sec=None, lease_id=None,
    )
    i = 0
    val_map = {"--event": "event", "--target": "target", "--command": "command", "--content": "content", "--conversation-id": "conversation_id", "--project-root": "project_root", "--transcript": "transcript", "--action": "action", "--ports": "ports", "--ttl-sec": "ttl_sec", "--lease-id": "lease_id"}
    flag_map = {"--native-contract": "native_contract", "--strict-external": "strict_external", "--ro-only": "ro_only", "--shadow": "shadow", "--enforce-stop": "enforce_stop", "--init": "init", "--check": "check"}
    while i < len(tokens):
        t = tokens[i]
        if t in flag_map:
            setattr(ns, flag_map[t], True)
        elif t in val_map and i + 1 < len(tokens):
            setattr(ns, val_map[t], tokens[i + 1])
            i += 1
        elif "=" in t:
            k, v = t.split("=", 1)
            if k in val_map:
                setattr(ns, val_map[k], v)
        i += 1
    return ns

def _run_post_inline_cli(tokens: list[str]) -> int:
    _ensure_facade_init()
    from _internal.nk_hook_gate.cli_dispatch import dispatch_hook_cli
    args = _parse_slim_hook_args(tokens)
    return dispatch_hook_cli(args)

_NON_PRETOOL_SUBCMDS = frozenset((
    "post-tool-use", "session-start", "fasttrack", "integrity",
    "stop-evidence", "probe", "pre-invocation",
))

def _is_browser_loopback_tokens(tokens: Sequence[str]) -> bool:
    return bool(tokens and tokens[0] == "browser-loopback")

def _is_post_tool_use_tokens(tokens: Sequence[str]) -> bool:
    """True se i token CLI invocano post-tool-use o l'evento PostToolUse."""
    if not tokens:
        return False
    if tokens[0] == "post-tool-use" or any(tok.lower() == "--event=posttooluse" for tok in tokens):
        return True
    return any(
        tok == "--event" and idx + 1 < len(tokens) and tokens[idx + 1].lower() == "posttooluse"
        for idx, tok in enumerate(tokens)
    )

def _is_non_pretool_noop_tokens(tokens: Sequence[str]) -> bool:
    return _is_post_tool_use_tokens(tokens) or bool(tokens and tokens[0] in _NON_PRETOOL_SUBCMDS)

def _emit_internal_hook_error(tokens: Sequence[str], exc: Exception) -> int:
    """Emette fallback protojson fail-closed (PreToolUse) o no-op (PostToolUse/non-PreTool) con RC=0."""
    if _is_non_pretool_noop_tokens(tokens):
        print("{}")
        return 0
    import json

    payload = {
        "decision": "deny",
        "reason": f"Hook internal error (fail-closed): {type(exc).__name__}",
    }
    print(json.dumps(payload, ensure_ascii=True))
    return 0

def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point CLI fast-path lazy senza argparse né pydantic."""
    tokens = list(sys.argv[1:] if argv is None else argv)
    try:
        inline_rc = _try_inline_entrypoint(tokens)
        return inline_rc if inline_rc is not None else _run_post_inline_cli(tokens)
    except Exception as exc:
        if _is_browser_loopback_tokens(tokens):
            raise
        return _emit_internal_hook_error(tokens, exc)

if __name__ == "__main__":
    raise SystemExit(main())
