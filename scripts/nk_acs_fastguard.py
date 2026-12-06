#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Facciata pure-stdlib ACS FastGuard 1.0.0-Generation (PreInvocation / PostInvocation)."""

from __future__ import annotations

import os
import sys

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Dict, List, Optional, Tuple

_SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
_SCRIPT_PARENT = os.path.dirname(_SCRIPT_DIR)
_SCRIPT_GRAND = os.path.dirname(_SCRIPT_PARENT)
_SCRIPT_GREAT = os.path.dirname(_SCRIPT_GRAND)
if os.path.basename(_SCRIPT_PARENT) == ".staging":
    _PROD_SCRIPTS = os.path.join(_SCRIPT_GRAND, "scripts")
elif os.path.basename(_SCRIPT_GRAND) == "lanes" and os.path.basename(_SCRIPT_GREAT) == ".staging":
    _PROD_SCRIPTS = os.path.join(os.path.dirname(_SCRIPT_GREAT), "scripts")
else:
    _PROD_SCRIPTS = _SCRIPT_DIR
_WORKSPACE_ROOT = os.path.dirname(_PROD_SCRIPTS)
for _p in (_PROD_SCRIPTS, _SCRIPT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_FACADE_INITIALIZED = False


def _ensure_facade_init() -> None:
    """Inizializza overlay _internal, facade_boot e registro facciata solo su percorso completo."""
    global _FACADE_INITIALIZED
    if _FACADE_INITIALIZED:
        return
    import importlib

    if _SCRIPT_DIR != _PROD_SCRIPTS and os.path.isdir(os.path.join(_SCRIPT_DIR, "_internal", "nk_common")):
        import pkgutil
        import _internal as _stg_int, _internal.nk_common as _stg_nkc

        _stg_int.__path__ = pkgutil.extend_path(_stg_int.__path__, "_internal")
        _stg_nkc.__path__ = pkgutil.extend_path(_stg_nkc.__path__, "_internal.nk_common")
        _stg_nkc_dir = os.path.join(_SCRIPT_DIR, "_internal", "nk_common")
        if isinstance(_stg_nkc.__path__, list):
            if _stg_nkc_dir in _stg_nkc.__path__:
                _stg_nkc.__path__.remove(_stg_nkc_dir)
            _stg_nkc.__path__.insert(0, _stg_nkc_dir)
    from _internal.nk_common.facade_boot import init_nk_facade

    init_nk_facade(__file__, pkg="nk_acs_fastguard")
    importlib.import_module("_internal.nk_acs_fastguard.constants").register_facade_module(__name__)
    _FACADE_INITIALIZED = True


if __name__ != "__main__":
    _ensure_facade_init()

_CLI_FLAGS = ("--conversation-id", "--event", "--help", "--native-contract", "--project-root", "--transcript")
_C = "_internal.nk_acs_fastguard.constants"
_S = "_internal.nk_acs_fastguard.state_rmw"
_M = "_internal.nk_acs_fastguard.compaction"
_Z = "_internal.nk_acs_fastguard.z2_and_l0"
_E = "_internal.nk_acs_fastguard.evaluator"
_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "init_nk_facade": ("_internal.nk_common.facade_boot", "init_nk_facade"),
    "_ACS_PARSED_JSON_CACHE": (_C, "_ACS_PARSED_JSON_CACHE"), "_CHUNK_SIZE": (_C, "_CHUNK_SIZE"),
    "_CONV_ID_CHARS": (_C, "_CONV_ID_CHARS"), "_CTYPES_MOD": (_C, "_CTYPES_MOD"),
    "_DEFAULT_EPOCH_BASELINE_TOKENS": (_C, "_DEFAULT_EPOCH_BASELINE_TOKENS"), "_DEFAULT_FALLBACK_STEPS": (_C, "_DEFAULT_FALLBACK_STEPS"),
    "_ERROR_ACCESS_DENIED": (_C, "_ERROR_ACCESS_DENIED"), "_FILE_ATTRIBUTE_REPARSE_POINT": (_C, "_FILE_ATTRIBUTE_REPARSE_POINT"),
    "_FILE_TYPE_PIPE": (_C, "_FILE_TYPE_PIPE"), "_INVALID_FILE_ATTRIBUTES": (_C, "_INVALID_FILE_ATTRIBUTES"),
    "_K32_CACHE": (_C, "_K32_CACHE"), "_MAX_BACKSCAN_BYTES": (_C, "_MAX_BACKSCAN_BYTES"),
    "_RETRY_WINERRORS": (_C, "_RETRY_WINERRORS"), "_SMALL_FILE_THRESHOLD": (_C, "_SMALL_FILE_THRESHOLD"),
    "_SPOOF_ROLES": (_C, "_SPOOF_ROLES"), "_SPOOF_SOURCES": (_C, "_SPOOF_SOURCES"), "_SPOOF_TYPES": (_C, "_SPOOF_TYPES"),
    "_SUBPROCESS_DETACHED": (_C, "_SUBPROCESS_DETACHED"), "_SYNCHRONIZE": (_C, "_SYNCHRONIZE"),
    "_WAL_ACTIVE_AGE_SEC": (_C, "_WAL_ACTIVE_AGE_SEC"), "_Z1_STEPS": (_C, "_Z1_STEPS"), "_Z1_TOKENS": (_C, "_Z1_TOKENS"),
    "_Z2_COOLDOWN_SEC": (_C, "_Z2_COOLDOWN_SEC"), "_Z2_STEPS": (_C, "_Z2_STEPS"), "_Z2_TOKENS": (_C, "_Z2_TOKENS"),
    "_Z3_STEPS": (_C, "_Z3_STEPS"), "_Z3_TOKENS": (_C, "_Z3_TOKENS"), "_get_k32": (_C, "_get_k32"),
    "_is_reparse_or_symlink": (_C, "_is_reparse_or_symlink"), "_is_safe_dir": (_C, "_is_safe_dir"), "_is_safe_file": (_C, "_is_safe_file"),
    "_load_acs_thresholds": (_C, "_load_acs_thresholds"), "_read_stdin_safe": (_C, "_read_stdin_safe"),
    "_reconfigure_streams": (_C, "_reconfigure_streams"), "_stat_safe_file": (_C, "_stat_safe_file"),
    "_warn_stderr": (_C, "_warn_stderr"), "_win32_stdin_ready": (_C, "_win32_stdin_ready"),
    "_acquire_fastguard_mutex": (_S, "_acquire_fastguard_mutex"), "_candidate_roots": (_S, "_candidate_roots"),
    "_default_state": (_S, "_default_state"), "_get_hooks_temp_dir": (_S, "_get_hooks_temp_dir"),
    "_is_valid_conv_id": (_S, "_is_valid_conv_id"), "_load_state": (_S, "_load_state"),
    "_load_state_with_exists": (_S, "_load_state_with_exists"), "_persist_state_or_warn": (_S, "_persist_state_or_warn"),
    "_release_fastguard_mutex": (_S, "_release_fastguard_mutex"), "_reset_state_on_compaction": (_S, "_reset_state_on_compaction"),
    "_resolve_conv_id": (_S, "_resolve_conv_id"), "_resolve_eff_root": (_S, "_resolve_eff_root"),
    "_resolve_explicit_conv_id": (_S, "_resolve_explicit_conv_id"), "_resolve_transcript_path": (_S, "_resolve_transcript_path"),
    "_save_state_atomic": (_S, "_save_state_atomic"), "_advance_cursor": (_M, "_advance_cursor"),
    "_cold_backscan_64kb": (_M, "_cold_backscan_64kb"), "_extract_tokens": (_M, "_extract_tokens"),
    "_is_subagent_transcript": (_M, "_is_subagent_transcript"),
    "_is_verified_compaction": (_M, "_is_verified_compaction"), "_parse_json_bytes": (_M, "_parse_json_bytes"),
    "_safe_int_val": (_C, "_safe_int_val"),
    "_check_l0_gate_one_shot": (_Z, "_check_l0_gate_one_shot"), "_has_active_wal": (_Z, "_has_active_wal"),
    "_is_batch_mutex_busy": (_Z, "_is_batch_mutex_busy"), "_is_l0_exempt_fast": (_Z, "_is_l0_exempt_fast"),
    "_maybe_spawn_z2": (_Z, "_maybe_spawn_z2"), "_read_anchor_meta": (_Z, "_read_anchor_meta"),
    "_strip_xml_wrapper_fast": (_Z, "_strip_xml_wrapper_fast"),
    "_format_hook_output": (_E, "_format_hook_output"), "_parse_fastguard_args": (_E, "_parse_fastguard_args"),
}


def __dir__() -> List[str]:
    _ensure_facade_init()
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def __getattr__(name: str) -> Any:
    spec = _LAZY_EXPORT_MAP.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    _ensure_facade_init()
    import importlib

    return getattr(importlib.import_module(spec[0]), spec[1])


def _fast_parse_cli(argv: Optional[List[str]]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    args_list = sys.argv[1:] if argv is None else list(argv)
    event: Optional[str] = None
    conv_id: Optional[str] = None
    transcript: Optional[str] = None
    i, n = 0, len(args_list)
    while 0 <= i < n:
        tok = args_list[i]
        if tok in ("-h", "--help"):
            flags_txt = ", ".join(_CLI_FLAGS)
            print(f"usage: nk_acs_fastguard.py [-h] [{flags_txt}]\n\nACS FastGuard 1.0.0-Generation (PreInvocation / PostInvocation)")
            raise SystemExit(0)
        if tok.startswith("--event="):
            event = tok.split("=", 1)[1]
        elif tok == "--event" and i + 1 < n:
            event = args_list[i + 1]
            i += 2
            continue
        elif tok.startswith("--conversation-id="):
            conv_id = tok.split("=", 1)[1]
        elif tok == "--conversation-id" and i + 1 < n:
            conv_id = args_list[i + 1]
            i += 2
            continue
        elif tok.startswith("--transcript="):
            transcript = tok.split("=", 1)[1]
        elif tok == "--transcript" and i + 1 < n:
            transcript = args_list[i + 1]
            i += 2
            continue
        i += 1
    if event is not None and event not in ("PreInvocation", "PostInvocation"):
        raise SystemExit(2)
    return event, conv_id, transcript


def _fast_win32_pipe_ready(fd: int) -> bool:
    import _winapi
    import msvcrt

    handle = msvcrt.get_osfhandle(fd)
    if handle in (-1, -2):
        return False
    avail, _ = _winapi.PeekNamedPipe(handle, 0)
    return avail > 0


def _fast_stdin_isatty() -> bool:
    try:
        return bool(sys.stdin.isatty())
    except (OSError, ValueError, AttributeError):
        return False


def _fast_win32_pipe_empty() -> bool:
    if sys.platform != "win32" or not hasattr(sys.stdin, "fileno"):
        return False
    try:
        fd = sys.stdin.fileno()
        return (os.fstat(fd).st_mode & 0xF000) == 0x1000 and not _fast_win32_pipe_ready(fd)
    except (OSError, ValueError, AttributeError):
        return False


def _fast_read_stdin_raw() -> str:
    if sys.stdin is None or _fast_stdin_isatty() or _fast_win32_pipe_empty():
        return ""
    try:
        buf = getattr(sys.stdin, "buffer", None)
        if buf is not None:
            raw_b = buf.read()
            return raw_b.decode("utf-8", errors="replace") if isinstance(raw_b, (bytes, bytearray)) else str(raw_b or "")
        return sys.stdin.read()
    except OSError:
        return ""


def _fast_valid_cid(raw: Any) -> bool:
    return isinstance(raw, str) and 1 <= len(raw) <= 64 and all(("a" <= c <= "z") or ("A" <= c <= "Z") or ("0" <= c <= "9") or c in ("_", "-") for c in raw)


def _fast_parse_payload_dict(cleaned: str) -> Optional[Dict[str, Any]]:
    if not cleaned or cleaned == "{}":
        return {}
    import json

    try:
        loaded = json.loads(cleaned)
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return None


def _try_zero_import_fastguard(argv: Optional[List[str]]) -> Optional[int]:
    """Zero-import fast-path per PreInvocation/PostInvocation senza transcript ne conv_id attivo."""
    arg_event, arg_conv_id, arg_transcript = _fast_parse_cli(argv)
    raw_stdin = _fast_read_stdin_raw()
    payload = _fast_parse_payload_dict(raw_stdin.lstrip("\ufeff").strip())
    if payload is None:
        print("{}")
        return 0
    event = arg_event or str(payload.get("hookEventName") or payload.get("hook_event_name") or "PreInvocation")
    if event not in ("PreInvocation", "PostInvocation"):
        print("{}")
        return 0
    explicit_cid: Optional[str] = None
    for cand in (arg_conv_id, payload.get("conversationId"), payload.get("conversation_id"), os.environ.get("NK_CONVERSATION_ID")):
        if _fast_valid_cid(cand):
            explicit_cid = str(cand)
            break
    raw_tp = arg_transcript or payload.get("transcriptPath") or payload.get("transcript_path")
    has_tp = isinstance(raw_tp, str) and bool(raw_tp.strip())
    if not has_tp and (explicit_cid is None or explicit_cid.startswith("default_")):
        print("{}")
        return 0
    import io

    sys.stdin = io.StringIO(raw_stdin)
    return None


def _resolve_fastguard_rc(argv: Optional[List[str]]) -> Optional[int]:
    if _FACADE_INITIALIZED:
        return None
    if (fast_rc := _try_zero_import_fastguard(argv)) is not None:
        return fast_rc
    _ensure_facade_init()
    return None


def _fast_cli_dispatch(mod_name: str, argv: Optional[List[str]]) -> int:
    """Gestisce fast-path zero-import ed esegue evaluator solo quando serve realmente."""
    if (fast_rc := _resolve_fastguard_rc(argv)) is not None:
        return fast_rc
    import importlib

    return importlib.import_module(mod_name).main(argv=argv)


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point rapido della guardia ACS PreInvocation e PostInvocation."""
    return _fast_cli_dispatch(_E, argv)


if __name__ == "__main__":
    raise SystemExit(main())
