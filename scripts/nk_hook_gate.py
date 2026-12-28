#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib HookGateV2 runtime gate CLI with inline fast-path and lazy facade loading.
"""Gate runtime leggero HookGateV2 pure-stdlib con lazy loading e zero crash cp1252. (@domain_id:
DOM-01)
"""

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
    _PROD_SCRIPTS_DIR = (
        os.path.join(_G, "scripts")
        if os.path.basename(_P) == ".staging"
        else (
            os.path.join(os.path.dirname(_GG), "scripts")
            if os.path.basename(_G) == "lanes" and os.path.basename(_GG) == ".staging"
            else _SCRIPT_DIR
        )
    )
for _cand_dir in (
    (_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)
):
    if _cand_dir and (os.path.isdir(_cand_dir) or ".pyz" in _cand_dir.lower()):
        if _cand_dir in sys.path:
            if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and _cand_dir == _SCRIPT_DIR:
                sys.path.remove(_cand_dir)
                sys.path.insert(0, _cand_dir)
        else:
            sys.path.insert(0, _cand_dir)

_FACADE_INITIALIZED = False


def _evict_prod_nkc_mod(stg_nkc_dir: str) -> None:
    if not os.path.isfile(os.path.join(stg_nkc_dir, "__init__.py")):
        return
    cached = sys.modules.get("_internal.nk_common")
    c_file = (
        os.path.normcase(os.path.realpath(getattr(cached, "__file__", "") or ""))
        if cached is not None
        else ""
    )
    if cached is not None and not c_file.startswith(
        os.path.normcase(os.path.realpath(stg_nkc_dir)) + os.sep
    ):
        for mod_k in [
            k
            for k in list(sys.modules)
            if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")
        ]:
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
    from _internal.nk_common import init_nk_facade  # noqa: F401
    from _internal.nk_hook_gate import CommandContext, build_command_context  # noqa: F401
    from _internal.nk_hook_gate.ast_inline_guard import (  # noqa: F401
        extract_python_inline_c_payloads,
        inspect_python_source_mutations,
        inspect_script_file_ast,
    )
    from _internal.nk_hook_gate.cli_dispatch import dispatch_hook_cli  # noqa: F401
    from _internal.nk_hook_gate.constants import pre_command_gate  # noqa: F401
    from _internal.nk_hook_gate.shell_redaction import build_ast_symtab  # noqa: F401
    from _internal.nk_hook_gate.write_gate import (  # noqa: F401
        _handle_write_gate,
        evaluate_pre_tool_use,
    )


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
    _inline_has_stop_queue_or_night,
    _inline_stg_target as _helper_stg_target,
    _inline_stop_cid as _helper_stop_cid,
    _inline_verify_lane_hmac as _helper_verify_lane_hmac,
)
from _internal.nk_hook_gate.inline_fast_ro import (  # noqa: E402,F401
    _FAST_D4_MARKERS,
    _FAST_EX06_ENV,
    _FAST_RO_FILTER_KEYS,
    _FAST_RO_PATH_KEYS,
    _FAST_RO_TOOLS,
    _FAST_RO_UNSAFE_KEYS,
    _INLINE_NKT_EXACT,
    _INLINE_NKT_TOOLS,
    _INLINE_STG_SENSITIVE,
    _INLINE_STG_TARGET_KEYS,
    _INLINE_STG_TOOLS,
    _extract_inline_ro_args,
    _has_unsafe_inline_ro_fields,
    _inline_allowed_nk_tracking_ro,
    _inline_env_prefixes,
    _inline_extract_args_dict,
    _inline_has_ancestor_reparse,
    _inline_has_hyphen_key,
    _inline_hits_d4,
    _inline_payload_ws_root,
    _inline_post_eligible_tokens,
    _inline_post_is_orch_tool,
    _inline_post_parse_args,
    _inline_raw_nkt_ok,
    _inline_ro_payload_valid,
    _inline_ro_target_ok,
    _inline_ro_tool_name,
    _inline_safe_ro_path,
    _inline_safe_ws,
    _is_appdata_nk_hub_scope,
    _normalize_inline_candidate,
    _parse_flag_value,
    _parse_slim_hook_args,
    _scan_cli_flags,
    _strip_verified_hub_repo_rel,
    _try_inline_post_tool_use,
    _try_inline_ro_only,
)
from _internal.nk_hook_gate.inline_io_primitives import (  # noqa: E402,F401
    inline_abort as _inline_abort,
    inline_env_cid as _inline_env_cid,
    inline_extract_checked_paths as _inline_extract_checked_paths,
    inline_is_reparse as _inline_is_reparse,
    inline_read_stdin_raw as _inline_read_stdin_raw,
    is_valid_inline_cid as _is_valid_inline_cid,
    parse_inline_json_dict as _parse_inline_json_dict,
)


def _inline_stop_cid(
    cid_arg: Optional[str], pay: Dict[str, Any], prod_scripts_dir: Optional[str] = None
) -> Tuple[str, bool]:
    return _helper_stop_cid(
        cid_arg, pay, _PROD_SCRIPTS_DIR if prod_scripts_dir is None else prod_scripts_dir
    )


_INLINE_NESTED_WRITE_KEYS = frozenset(
    ("edits", "files", "targets", "changes", "operations", "patches", "replacementchunks")
)


def _inline_has_nested_write_key(args: Dict[str, Any]) -> bool:
    return any(
        isinstance(k, str)
        and k.strip().lower().replace("_", "").replace("-", "") in _INLINE_NESTED_WRITE_KEYS
        for k in args
    )


def _inline_stg_target(args: Dict[str, Any]) -> Optional[str]:
    return (
        _helper_stg_target(args, _INLINE_STG_TARGET_KEYS, _INLINE_STG_SENSITIVE)
        if not (_inline_has_nested_write_key(args) or _inline_has_hyphen_key(args))
        else None
    )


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
    temp_bases = [
        os.environ.get(k, "").strip()
        for k in ("TEMP", "TMP", "TMPDIR")
        if os.environ.get(k, "").strip()
    ]
    try:
        if sys_tmp := tempfile.gettempdir():
            temp_bases.append(sys_tmp)
    except (OSError, FileNotFoundError):
        if not temp_bases:
            return None
    if not temp_bases and os.name != "nt":
        temp_bases.append("/tmp")
    base_dirs = [
        os.path.join(os.path.expanduser(os.path.expandvars(b)), "nk_hooks") for b in temp_bases
    ]
    return ([exp_hdir] if exp_hdir else []) + base_dirs


def _inline_appdata_hook_dir() -> Tuple[bool, str]:
    try:
        from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir

        return True, os.path.join(str(resolve_local_appdata_dir()), "nk_hub", "hooks")
    except (ImportError, OSError):
        pass
    la = os.environ.get("LOCALAPPDATA", "").strip()
    if la:
        return True, os.path.join(la, "nk_hub", "hooks")
    if os.name == "nt":
        up = os.environ.get("USERPROFILE", "").strip()
        return (
            (True, os.path.join(up, "AppData", "Local", "nk_hub", "hooks")) if up else (False, "")
        )
    xdg = os.environ.get("XDG_DATA_HOME", "").strip() or os.path.expanduser("~/.local/share")
    return True, (os.path.join(xdg, "nk_hub", "hooks") if xdg else "")


def _inline_hdir_has_fence(hdir: str) -> bool:
    if _inline_is_reparse(hdir):
        return True
    if not os.path.isdir(hdir):
        return False
    try:
        return any(
            e.name.lower().startswith("wf_") and e.name.lower().endswith(".json")
            for e in os.scandir(hdir)
        )
    except OSError:
        return True


def _inline_has_active_worker_fence() -> bool:
    """Zero-import fail-closed check: forza bail da fast-path staging se esiste wf_*.json o env
    incompleta.
    """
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
        return os.path.lexists(
            os.path.join(os.path.realpath(raw_p.strip()), ".cabina_control_plane")
        )
    except (OSError, ValueError):
        return True


def _inline_has_cabina_ws(pay: Dict[str, Any], ws_abs: str) -> bool:
    if _inline_path_is_cabina(ws_abs) or _inline_path_is_cabina(os.environ.get("NK_PROJECT_ROOT")):
        return True
    if any(
        _inline_path_is_cabina(pay.get(k))
        for k in (
            "projectRoot",
            "project_root",
            "workspacePath",
            "workspace_path",
            "workspace_root",
            "cwd",
        )
    ):
        return True
    for list_k in ("workspacePaths", "workspace_paths"):
        ws_list = pay.get(list_k)
        if isinstance(ws_list, list) and any(_inline_path_is_cabina(p) for p in ws_list):
            return True
    return False


def _inline_safe_ws_non_cabina(
    cli_root: Optional[str], pay: Dict[str, Any]
) -> Optional[Tuple[str, str]]:
    ws = _inline_safe_ws(cli_root, pay)
    if ws is None or _inline_has_cabina_ws(pay, ws[0]):
        return None
    return ws


def _extract_lane_id_segs(cand_norm: str, lanes_tok: str) -> str:
    segs = [s for s in cand_norm.split("/") if s]
    tok_segs = [s.lower() for s in lanes_tok.split("/") if s]
    segs_low, n_tok = [s.lower() for s in segs], len(tok_segs)
    end = next(
        (
            idx + n_tok
            for idx in range(len(segs_low) - n_tok)
            if segs_low[idx : idx + n_tok] == tok_segs
        ),
        -1,
    )
    tail = segs[end:] if end >= 0 else []
    return tail[0] if len(tail) >= 2 else ""


def _inline_extract_lane_id(cand_norm: str, lanes_tok: str = "/.staging/lanes/") -> str:
    return _extract_lane_id_segs(cand_norm, lanes_tok)


def _inline_stg_eligible_tokens(
    tokens: list[str],
) -> Optional[Tuple[Dict[str, Optional[str]], bool]]:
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


def _inline_stg_parse_context(
    raw_stdin: str, cli_root: Optional[str]
) -> Optional[Tuple[Dict[str, Any], str, Tuple[str, str]]]:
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
        return os.path.normcase(os.path.commonpath([lane_real, cand_real])) == os.path.normcase(
            lane_real
        )
    except ValueError:
        return False


def _inline_stg_lane_authorized(
    ws: Tuple[str, str], raw_p: str, vals: Dict[str, Optional[str]], pay: Dict[str, Any]
) -> bool:
    cand = os.path.normpath(raw_p if os.path.isabs(raw_p) else os.path.join(ws[0], raw_p))
    cand_norm, lanes_tok = cand.replace("\\", "/"), "/.staging/lanes/"
    if lanes_tok not in cand_norm.lower() or _inline_has_ancestor_reparse(cand, ws[1]):
        return False
    lane_id = _inline_extract_lane_id(cand_norm, lanes_tok)
    cid = next(
        (
            str(c)
            for c in (
                vals.get("--conversation-id"),
                pay.get("conversationId"),
                pay.get("conversation_id"),
                _inline_env_cid(),
            )
            if _is_valid_inline_cid(c)
        ),
        "",
    )
    if _inline_has_stop_queue_or_night(ws[0], cid) or _inline_has_active_worker_fence():
        return False
    return _inline_cand_in_lane(ws[0], lane_id, cand) and _inline_verify_lane_hmac(
        ws[0], lane_id, cid
    )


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


def _try_inline_entrypoint(tokens: list[str]) -> Optional[int]:
    return next(
        (
            rc
            for fn in (_try_inline_ro_only, _try_inline_staging_write)
            if (rc := fn(tokens)) is not None
        ),
        None,
    )


def _run_post_inline_cli(tokens: list[str]) -> int:
    _ensure_facade_init()
    from _internal.nk_hook_gate.cli_dispatch import dispatch_hook_cli

    args = _parse_slim_hook_args(tokens)
    return dispatch_hook_cli(args)


_NON_PRETOOL_SUBCMDS = frozenset(
    (
        "post-tool-use",
        "session-start",
        "fasttrack",
        "integrity",
        "stop-evidence",
        "probe",
        "pre-invocation",
    )
)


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
    """
    Emette fallback protojson fail-closed (PreToolUse) o no-op (PostToolUse/non-PreTool) con RC=0.
    """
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


__all__ = [
    "CommandContext",
    "HALLUCINATED_SCRIPT_DENYLIST",
    "build_ast_symtab",
    "build_command_context",
    "dispatch_hook_cli",
    "evaluate_pre_tool_use",
    "extract_python_inline_c_payloads",
    "init_nk_facade",
    "inspect_python_source_mutations",
    "inspect_script_file_ast",
    "main",
    "pre_command_gate",
]


if __name__ == "__main__":
    raise SystemExit(main())
