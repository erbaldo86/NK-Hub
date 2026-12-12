#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gate runtime leggero HookGateV2 per gli hook del ciclo di vita di NK Hub (Core ABI: 1.0.0-Generation).
Modulo: scripts/nk_hook_gate.py.
@domain_id: DOM-01
Usa solo la libreria standard Python con lazy loading per avvio veloce e zero crash cp1252.
"""

from __future__ import annotations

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
    _PARENT_DIR = os.path.dirname(_SCRIPT_DIR)
    _GRAND_DIR = os.path.dirname(_PARENT_DIR)
    _GREAT_DIR = os.path.dirname(_GRAND_DIR)
    if os.path.basename(_PARENT_DIR) == ".staging":
        _PROD_SCRIPTS_DIR = os.path.join(_GRAND_DIR, "scripts")
    elif os.path.basename(_GRAND_DIR) == "lanes" and os.path.basename(_GREAT_DIR) == ".staging":
        _PROD_SCRIPTS_DIR = os.path.join(os.path.dirname(_GREAT_DIR), "scripts")
    else:
        _PROD_SCRIPTS_DIR = _SCRIPT_DIR
for _cand_dir in ((_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)):
    if _cand_dir and _cand_dir not in sys.path and os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)

_FACADE_INITIALIZED = False
_FAST_RO_TOOLS = ("read_file", "view_file", "view_file_outline", "view_code_item", "list_dir", "find_by_name", "grep_search")
_FAST_RO_PATH_KEYS = (
    "TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path", "file_path", "filePath",
    "SearchPath", "search_path", "searchPath", "SearchDirectory", "search_directory", "searchDirectory",
    "DirectoryPath", "directory_path", "directoryPath", "file", "target",
)
_FAST_RO_UNSAFE_KEYS = (
    "CommandLine", "command_line", "command", "cmd", "Content", "content", "CodeContent", "code_content",
    "Replacement", "replacement", "ReplacementContent", "replacement_content", "ReplacementChunks", "replacement_chunks",
    "new_string", "new_str", "ServerName", "server_name", "serverName", "ToolName", "mcp_tool_name", "mcpToolName",
)
_FAST_RO_FILTER_KEYS = ("Includes", "includes", "Pattern", "pattern", "Glob", "glob", "Query", "query")
_FAST_D4_MARKERS = (
    ".gemini", "gemini", "holdout", "oracle_lock", "governance_lock", "tensor_rsi_lock",
    "nk_tracking", "commit_train", "tensor_sessions", "appdata",
    "nk_holdout", "%temp%", "%tmp%", "%userprofile%", "%localappdata%", "%appdata%",
    "%home%", "%homedrive%", "%homepath%", "%systemroot%", "%windir%", "%comspec%",
    "~", "$env:", "${env:", "$home", "$(", "../", "..\\", "/..", "\\..",
    ".ssh", ".aws", ".gnupg", "id_rsa", "id_ed25519", "credentials", "nk_secret", ".key", ".pem", ".env",
)
_FAST_EX06_ENV = (
    "NK_HOLDOUT_DIR", "NK_COMMIT_TRAIN_DIR", "NK_GOVERNANCE_HMAC_KEY_PATH",
    "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH",
    "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_COMMAND_LEDGER_PATH",
)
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
    from _internal.nk_hook_gate.ast_inline_guard import (
        extract_python_inline_c_payloads, inspect_python_source_mutations, inspect_script_file_ast,
    )
    from _internal.nk_hook_gate.cli_dispatch import dispatch_hook_cli
    from _internal.nk_hook_gate.constants import pre_command_gate
    from _internal.nk_hook_gate.pre_invocation import main as pre_invocation_main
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
    mod_name = resolve_lazy_export(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    _ensure_facade_init()
    import importlib

    mod = importlib.import_module(mod_name)
    val = getattr(mod, name)
    if name != "_PREGATE_SENSITIVE":
        globals()[name] = val
    return val


def _inline_read_stdin_raw() -> Optional[str]:
    try:
        buf = getattr(sys.stdin, "buffer", None)
        if buf is not None:
            raw_b = buf.read()
            return raw_b.decode("utf-8", errors="replace") if isinstance(raw_b, (bytes, bytearray)) else str(raw_b or "")
        return sys.stdin.read()
    except OSError:
        return None


def _inline_restore_stdin(raw_stdin: str) -> None:
    import io

    sys.stdin = io.StringIO(raw_stdin)


def _inline_is_reparse(path_str: str) -> bool:
    try:
        st = os.lstat(path_str)
        return stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x0400) != 0
    except OSError:
        return False


def _inline_hits_d4(text: str, *, check_nk_hub: bool = False) -> bool:
    low = text.replace("\\", "/").lower()
    if any(mk in low for mk in _FAST_D4_MARKERS) or "appdata/local/nk_hub" in low or "local/nk_hub" in low:
        return True
    if check_nk_hub and "nk_hub" in low:
        return True
    for env_k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "TEMP", "TMP"):
        if ev := os.environ.get(env_k, "").strip():
            ev_low = os.path.realpath(ev).replace("\\", "/").lower().rstrip("/")
            if ev_low and (low == ev_low or low.startswith(ev_low + "/")):
                return True
    return False


def _inline_safe_ws(cli_root: Optional[str], payload: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    raw_ws = cli_root.strip() if (isinstance(cli_root, str) and cli_root.strip()) else None
    if raw_ws is None:
        raw_ws = next((v.strip() for k in ("projectRoot", "project_root", "workspacePath", "workspace_path", "workspace_root", "cwd") if isinstance(v := payload.get(k), str) and v.strip()), None)
    if raw_ws is None:
        raw_ws = os.path.dirname(_PROD_SCRIPTS_DIR)
    ws_abs = os.path.normpath(os.path.abspath(raw_ws))
    ws_real = os.path.realpath(ws_abs)
    if os.path.normcase(ws_real) != os.path.normcase(ws_abs) or _inline_is_reparse(ws_abs) or not os.path.isdir(ws_real) or _inline_hits_d4(ws_real):
        return None
    return ws_abs, os.path.normcase(ws_real)


def _inline_has_ancestor_reparse(abs_p: str, ws_real_nc: str) -> bool:
    cur = abs_p
    while len(cur) >= len(ws_real_nc):
        if _inline_is_reparse(cur):
            return True
        if os.path.normcase(cur) == ws_real_nc:
            return False
        nxt = os.path.dirname(cur)
        if nxt == cur:
            return True
        cur = nxt
    return False


def _normalize_inline_candidate(raw_val: Any) -> Optional[str]:
    if not isinstance(raw_val, str) or "\x00" in raw_val:
        return None
    p = raw_val.strip().strip("\"'")
    tail = p[2:] if (len(p) >= 2 and p[1] == ":" and p[0].isalpha()) else p
    if not p or ":" in tail or _inline_hits_d4(p):
        return None
    return p


def _inline_safe_ro_path(raw_val: Any, ws_norm: str, ws_real_nc: str) -> bool:
    p = _normalize_inline_candidate(raw_val)
    if p is None:
        return False
    abs_p = os.path.normpath(os.path.abspath(p if os.path.isabs(p) else os.path.join(ws_norm, p)))
    real_nc = os.path.normcase(os.path.realpath(abs_p))
    ws_pfx = ws_real_nc.rstrip(os.sep) + os.sep
    if (real_nc != ws_real_nc and not real_nc.startswith(ws_pfx)) or real_nc != os.path.normcase(abs_p):
        return False
    rel_sub = real_nc[len(ws_pfx):] if real_nc.startswith(ws_pfx) else ""
    if _inline_hits_d4(rel_sub or real_nc, check_nk_hub=bool(rel_sub)):
        return False
    return not _inline_has_ancestor_reparse(abs_p, ws_real_nc)


def _parse_flag_value(tokens: list[str], opt_names: Dict[str, str]) -> Optional[Tuple[bool, str, Optional[str]]]:
    native, event, proj_root, i, n = False, "Unknown", None, 0, len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == "--native-contract":
            native = True
        elif tok in ("--shadow", "--target", "--command", "--content"):
            return None
        elif tok.split("=", 1)[0] in opt_names:
            val = tok.split("=", 1)[1] if "=" in tok else (tokens[i + 1] if i + 1 < n else "")
            i += 0 if "=" in tok else 1
            if opt_names[tok.split("=", 1)[0]] == "event":
                event = val
            else:
                proj_root = val
        i += 1
    return (native, event, proj_root) if event == "PreToolUse" else None


def _has_unsafe_inline_ro_fields(ro_args: Dict[str, Any]) -> bool:
    for k in _FAST_RO_UNSAFE_KEYS:
        if ro_args.get(k) not in (None, "", []):
            return True
    for v in ro_args.values():
        if isinstance(v, str) and "\x00" in v:
            return True
    return any(_inline_hits_d4(str(ro_args.get(k, ""))) for k in _FAST_RO_FILTER_KEYS)


def _extract_inline_ro_args(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tc = payload.get("tool_call") or payload.get("toolCall")
    tc_d = tc if isinstance(tc, dict) else {}
    t_raw = payload.get("tool_name") or payload.get("toolName") or tc_d.get("name")
    if not isinstance(t_raw, str) or t_raw.strip().lower() not in _FAST_RO_TOOLS:
        return None
    cands = (payload.get("tool_input"), payload.get("toolInput"), payload.get("arguments"), payload.get("args"), tc_d.get("arguments"), tc_d.get("input"))
    ro_args = next((c for c in cands if isinstance(c, dict)), None)
    if ro_args is None or _has_unsafe_inline_ro_fields(ro_args):
        return None
    return ro_args


def _inline_ro_payload_valid(raw_stdin: str, cli_root: Optional[str]) -> bool:
    import json

    try:
        payload = json.loads(raw_stdin.lstrip("\ufeff").strip() or "")
    except (ValueError, TypeError):
        return False
    if not isinstance(payload, dict):
        return False
    ro_args = _extract_inline_ro_args(payload)
    ws = _inline_safe_ws(cli_root, payload) if ro_args is not None else None
    if ro_args is None or ws is None:
        return False
    paths = [ro_args[k] for k in _FAST_RO_PATH_KEYS if ro_args.get(k) not in (None, "")]
    return bool(paths) and all(_inline_safe_ro_path(p, ws[0], ws[1]) for p in paths)


def _try_inline_ro_only(tokens: list[str]) -> Optional[int]:
    """Zero-import fast-allow inline per hook --ro-only (nessun import _internal)."""
    if "--ro-only" not in tokens or "-h" in tokens or "--help" in tokens:
        return None
    if os.environ.get("NK_HOOK_DEBUG", "").strip() or any(os.environ.get(k, "").strip() for k in _FAST_EX06_ENV):
        return None
    cli_meta = _parse_flag_value(tokens, {"--event": "event", "--project-root": "project_root"})
    raw_stdin = _inline_read_stdin_raw() if cli_meta is not None else None
    if cli_meta is None or raw_stdin is None:
        return None
    if not _inline_ro_payload_valid(raw_stdin, cli_meta[2]):
        _inline_restore_stdin(raw_stdin)
        return None
    print('{"decision": "allow"}' if cli_meta[0] else '{"allowed": true}')
    return 0


def _parse_preinv_idle_flags(tokens: list[str]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    vals: Dict[str, Optional[str]] = {"--conversation-id": None, "--transcript": None, "--event": None}
    i, n = 1, len(tokens)
    while i < n:
        key = tokens[i].split("=", 1)[0]
        if key in vals:
            vals[key] = tokens[i].split("=", 1)[1] if "=" in tokens[i] else (tokens[i + 1] if i + 1 < n else None)
            i += 1 if "=" in tokens[i] else 2
            continue
        i += 1
    return vals["--conversation-id"], vals["--transcript"], vals["--event"]


def _is_valid_inline_cid(raw: Any) -> bool:
    return isinstance(raw, str) and 1 <= len(raw) <= 64 and all(ch in _CID_CHARS for ch in raw)


def _parse_inline_json_dict(raw_stdin: str) -> Optional[Dict[str, Any]]:
    import json

    try:
        cleaned = raw_stdin.lstrip("\ufeff").strip()
        payload = {} if (not cleaned or cleaned == "{}") else json.loads(cleaned)
    except (ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) else {}


def _should_idle_exit_preinv(raw_stdin: str, conv_id: Optional[str], transcript: Optional[str], event: Optional[str]) -> bool:
    p_dict = _parse_inline_json_dict(raw_stdin)
    if p_dict is None:
        return True
    eff_ev = event or str(p_dict.get("hookEventName") or p_dict.get("hook_event_name") or "PreInvocation")
    cands = (conv_id, p_dict.get("conversationId"), p_dict.get("conversation_id"), os.environ.get("NK_CONVERSATION_ID"))
    exp_cid = next((str(c) for c in cands if _is_valid_inline_cid(c)), None)
    raw_tp = transcript or p_dict.get("transcriptPath") or p_dict.get("transcript_path")
    has_tp = isinstance(raw_tp, str) and bool(raw_tp.strip())
    return eff_ev not in ("PreInvocation", "PostInvocation") or (not has_tp and (exp_cid is None or exp_cid.startswith("default_")))


def _try_inline_preinvocation_idle(tokens: list[str]) -> Optional[int]:
    """Zero-import fast-exit idle per pre-invocation senza transcript ne conv_id attivo."""
    if not tokens or tokens[0] != "pre-invocation" or "-h" in tokens or "--help" in tokens:
        return None
    conv_id, transcript, event = _parse_preinv_idle_flags(tokens)
    raw_stdin = _inline_read_stdin_raw()
    if raw_stdin is None:
        return None
    if _should_idle_exit_preinv(raw_stdin, conv_id, transcript, event):
        print("{}")
        return 0
    _inline_restore_stdin(raw_stdin)
    return None


def _try_inline_entrypoint(tokens: list[str]) -> Optional[int]:
    ro_rc = _try_inline_ro_only(tokens)
    return ro_rc if ro_rc is not None else _try_inline_preinvocation_idle(tokens)


def _run_post_inline_cli(tokens: list[str]) -> int:
    _ensure_facade_init()
    from _internal.nk_hook_gate.pregate_fast import _parse_hook_cli_args, _try_pregate_ro_allow, _try_pregate_stop_fast

    args = _parse_hook_cli_args(tokens)
    if (pre_rc := _try_pregate_ro_allow(args)) is not None:
        return pre_rc
    if (stop_rc := _try_pregate_stop_fast(args)) is not None:
        return stop_rc
    from _internal.nk_hook_gate.cli_dispatch import dispatch_hook_cli

    return dispatch_hook_cli(args)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point CLI fast-path lazy senza argparse né pydantic."""
    tokens = list(sys.argv[1:] if argv is None else argv)
    if (inline_rc := _try_inline_entrypoint(tokens)) is not None:
        return inline_rc
    return _run_post_inline_cli(tokens)


if __name__ == "__main__":
    raise SystemExit(main())
