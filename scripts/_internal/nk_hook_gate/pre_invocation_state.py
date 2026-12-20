"""Stato RMW atomico, costanti soglie ACS, I/O Win32, Named Mutex e marker compaction/token per PreInvocation (pure stdlib)."""

from __future__ import annotations

import contextvars
import json
import os
import stat
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common import register_facade_ref, resolve_registered_facade_attr
from _internal.nk_common.host_adapter import resolve_host_transcript_path
from _internal.nk_common.io import no_dup_pairs_hook
from _internal.nk_common.paths import get_hooks_temp_dir_common
from _internal.nk_common.transcript_guards import (
    extract_actual_tokens_from_record,
    has_compaction_candidate_bytes,
    is_subagent_transcript_head,
    is_verified_compaction,
)

_HERE = os.path.dirname(os.path.abspath(__file__))
_INTERNAL_DIR = os.path.dirname(_HERE)
_SCRIPTS_DIR_PHYS = os.path.dirname(_INTERNAL_DIR)
_PARENT_DIR = os.path.dirname(_SCRIPTS_DIR_PHYS)
_GREAT_DIR = os.path.dirname(_PARENT_DIR)
_GREAT_GREAT_DIR = os.path.dirname(_GREAT_DIR)
if os.path.basename(_PARENT_DIR) == ".staging":
    _WORKSPACE_ROOT = _GREAT_DIR
elif os.path.basename(_GREAT_DIR) == "lanes" and os.path.basename(_GREAT_GREAT_DIR) == ".staging":
    _WORKSPACE_ROOT = os.path.dirname(_GREAT_GREAT_DIR)
else:
    _WORKSPACE_ROOT = _PARENT_DIR
_SCRIPT_DIR = _SCRIPTS_DIR_PHYS

_FACADE_MOD_NAMES: List[str] = ["nk_hook_gate", "scripts.nk_hook_gate"]
_FACADE_MOD_REFS: List[Any] = []

_CONV_ID_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
_RETRY_WINERRORS = frozenset((5, 32, 33))
_CHUNK_SIZE, _MAX_BACKSCAN_BYTES, _Z2_COOLDOWN_SEC, _SMALL_FILE_THRESHOLD, _WAL_ACTIVE_AGE_SEC = 65536, 50 * 1024 * 1024, 60.0, 524288, 120.0
_Z1_TOKENS, _Z1_STEPS = 250_000, 150
_Z2_TOKENS, _Z2_STEPS = 375_000, 200
_Z3_TOKENS, _Z3_STEPS = 480_000, 250
_VEL_DELTA, _VEL_CUR, _VEL_STEPS = 60_000, 375_000, 185
_DEFAULT_EPOCH_BASELINE_TOKENS, _DEFAULT_FALLBACK_STEPS = 0, {"z1": 150, "z2": 200, "z3": 250}

_SPOOF_SOURCES = frozenset(("USER", "USER_EXPLICIT", "MODEL", "ASSISTANT", "TOOL", "GENERIC"))
_SPOOF_TYPES = frozenset(("USER_INPUT", "PLANNER_RESPONSE", "TOOL_RESULT", "TOOL_OUTPUT", "GENERIC"))
_SPOOF_ROLES = frozenset(("user", "model", "assistant", "tool"))
_TOK_GUARD_KEYS = ("input_tokens", "prompt_tokens", "promptTokenCount", "cache_read_tokens", "cache_read_input_tokens", "cachedContentTokenCount")
_NESTED_TOK_BLOCKS = ("usage", "token_usage", "usageMetadata", "usagemetadata", "usage_metadata", "message", "metadata", "context_window")
_TRUNCATION_PRESERVE_KEYS = (
    "l0_pending_confirm_sha", "last_granted_prompt_sha", "verified_l0_prompt_sha", "grant_issued_prompt_sha",
    "last_granted_brief_id", "active_execution_lane", "active_effective_tier",
    "active_mission_kind", "active_ux_mode", "active_intake_spec_sha256", "last_granted_extra_scopes",
    "enforced_prompt_sha256", "enforced_epoch", "session_start_ns",
    "cabina_l0_nudge_epoch", "validator_cleanroom_nudge_epoch",
)

_SYNCHRONIZE, _ERROR_ACCESS_DENIED, _INVALID_FILE_ATTRIBUTES, _FILE_ATTRIBUTE_REPARSE_POINT, _FILE_TYPE_PIPE = 0x00100000, 5, 0xFFFFFFFF, 0x400, 3
_SUBPROCESS_DETACHED = 0x00000008 | 0x08000000 | 0x00000200

_K32_CACHE: Any = None
_CTYPES_MOD: Any = None
_ACS_PARSED_JSON_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
_FASTGUARD_MUTEX_ACQUIRED: contextvars.ContextVar[bool] = contextvars.ContextVar("nk_fg_mutex_acq", default=True)


def register_facade_module(mod_name: str) -> None:
    """Registra il nome modulo della facciata delegando a nk_common.facade_boot.register_facade_ref."""
    if not mod_name:
        return
    if mod_name not in _FACADE_MOD_NAMES:
        _FACADE_MOD_NAMES.insert(0, mod_name)
    if (mod_obj := sys.modules.get(mod_name)) is not None:
        register_facade_ref(_FACADE_MOD_REFS, mod_obj)


def _fg_attr(name: str, default: Any) -> Any:
    """Risolve eventuali override monkeypatch applicati sulla facciata nk_hook_gate."""
    return resolve_registered_facade_attr(_FACADE_MOD_NAMES, name, default, registry=_FACADE_MOD_REFS)


def is_fastguard_mutex_acquired() -> bool:
    """Restituisce False se l'ultimo tentativo di mutex fastguard su Win32 e fallito."""
    return bool(_FASTGUARD_MUTEX_ACQUIRED.get())


def _get_k32() -> Tuple[Any, Any]:
    """Carica kernel32 via ctypes.WinDLL su domanda evitando import a freddo."""
    global _K32_CACHE, _CTYPES_MOD
    if sys.platform != "win32":
        return None, None
    if _K32_CACHE is not None and _CTYPES_MOD is not None:
        return _CTYPES_MOD, _K32_CACHE
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    k32.OpenMutexW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    k32.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
    k32.GetFileAttributesW.restype = ctypes.c_uint32
    k32.GetFileType.argtypes = [ctypes.c_void_p]
    k32.GetFileType.restype = ctypes.c_uint32
    k32.PeekNamedPipe.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
    ]
    k32.PeekNamedPipe.restype = ctypes.c_int
    _CTYPES_MOD = ctypes
    _K32_CACHE = k32
    return ctypes, k32


def _reconfigure_streams() -> None:
    """Imposta UTF-8 su stdin, stdout e stderr in modo sicuro."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError, AttributeError):
                continue


def _warn_stderr(tag: str, detail: str) -> None:
    """Emette un avviso diagnostico su una riga in stderr senza alterare stdout JSON."""
    clean_detail = str(detail).replace("\r", " ").replace("\n", " ")
    try:
        sys.stderr.write(f"[ACS-FASTGUARD WARN] {tag} {clean_detail}\n")
    except (OSError, ValueError):
        return


def _poll_win32_pipe_ready(eff_k32: Any, ctypes_mod: Any, handle: int) -> bool:
    avail = ctypes_mod.c_uint32(0)
    h_ptr = ctypes_mod.c_void_p(handle)
    for attempt in range(6):
        if not eff_k32.PeekNamedPipe(h_ptr, None, 0, None, ctypes_mod.byref(avail), None):
            return False
        if avail.value > 0:
            return True
        if attempt < 5:
            time.sleep(0.003)
    return False


def _win32_stdin_ready(fd: int, *, k32: Any = None) -> bool:
    """Verifica con PeekNamedPipe che fd Win32 abbia dati senza attese su EOF o errori."""
    if sys.platform != "win32" and k32 is None:
        return True
    import msvcrt

    handle = msvcrt.get_osfhandle(fd)
    if handle in (-1, -2):
        return False
    ctypes_mod, eff_k32 = _fg_attr("_get_k32", _get_k32)()
    eff_k32 = k32 if k32 is not None else eff_k32
    if ctypes_mod is None or eff_k32 is None:
        return True
    ctypes_mod.set_last_error(0)
    file_type = eff_k32.GetFileType(ctypes_mod.c_void_p(handle))
    if file_type == 0 and ctypes_mod.get_last_error() != 0:
        return False
    if file_type != _FILE_TYPE_PIPE:
        return True
    return _poll_win32_pipe_ready(eff_k32, ctypes_mod, handle)


def _posix_fifo_ready(fd: int) -> bool:
    import select

    if stat.S_ISFIFO(os.fstat(fd).st_mode):
        readable, _, _ = select.select([fd], [], [], 0.018)
        return bool(readable)
    return True


def _can_read_stdin_stream(*, stdin_stream: Any = None, k32: Any = None) -> bool:
    """True se stdin ha dati leggibili; False su tty o pipe vuota (consente fallback su StringIO)."""
    stream = stdin_stream if stdin_stream is not None else sys.stdin
    if stream is None:
        return False
    try:
        if stream.isatty():
            return False
    except (OSError, ValueError, AttributeError):
        return True
    if not hasattr(stream, "fileno"):
        return True
    try:
        fd = stream.fileno()
        if sys.platform == "win32":
            ready_fn = _fg_attr("_win32_stdin_ready", _win32_stdin_ready)
            return ready_fn(fd) if k32 is None else ready_fn(fd, k32=k32)
        return _posix_fifo_ready(fd)
    except (OSError, ValueError, ImportError, AttributeError):
        return True


def _read_stdin_safe(*, stdin_text: Optional[str] = None, stdin_stream: Any = None, k32: Any = None) -> str:
    """Legge stdin evitando blocchi su tty, handle chiusi o pipe vuote."""
    if stdin_text is not None:
        return stdin_text
    stream = stdin_stream if stdin_stream is not None else sys.stdin
    if not _can_read_stdin_stream(stdin_stream=stream, k32=k32):
        return ""
    try:
        return stream.read()
    except OSError:
        return ""


def _is_reparse_or_symlink(
    path_obj: Any, *, k32: Any = None, platform_name: Optional[str] = None, lstat_fn: Any = None,
) -> bool:
    """Rileva symlink o Win32 junction/reparse point in una singola syscall os.lstat."""
    p = os.fspath(path_obj)
    reparse_mask = int(_fg_attr("_FILE_ATTRIBUTE_REPARSE_POINT", _FILE_ATTRIBUTE_REPARSE_POINT))
    try:
        st = (lstat_fn or os.lstat)(p)
        return stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & reparse_mask) != 0
    except FileNotFoundError:
        return False
    except OSError:
        if (sys.platform if platform_name is None else platform_name) != "win32":
            return False
        eff_k32 = k32 if k32 is not None else _fg_attr("_get_k32", _get_k32)()[1]
        if eff_k32 is not None:
            try:
                attrs = eff_k32.GetFileAttributesW(p)
                if attrs != _INVALID_FILE_ATTRIBUTES and (attrs & reparse_mask) != 0:
                    return True
            except (OSError, TypeError, ValueError, AttributeError):
                return False
        return False


def _has_ancestor_reparse(path_str: str) -> bool:
    cur = os.path.normpath(os.path.abspath(path_str))
    while True:
        if _is_reparse_or_symlink(cur):
            return True
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


def _is_safe_dir(path_str: str) -> bool:
    """Verifica directory esistente priva di symlink/reparse con una singola os.lstat."""
    try:
        st = os.lstat(path_str)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT) != 0:
        return False
    return stat.S_ISDIR(st.st_mode)


def _stat_safe_file(path_str: str) -> Optional[Tuple[int, int]]:
    """Restituisce (mtime_ns, size) se file regolare sicuro, altrimenti None in una os.lstat."""
    try:
        st = os.lstat(path_str)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT) != 0:
        return None
    return (st.st_mtime_ns, st.st_size) if stat.S_ISREG(st.st_mode) else None


def _is_safe_file(path_str: str) -> Optional[int]:
    """Restituisce size in byte se file regolare sicuro, altrimenti None in una os.lstat."""
    st_meta = _stat_safe_file(path_str)
    return st_meta[1] if st_meta is not None else None


def _safe_int_val(val: Any, default: int, min_val: int = 1) -> int:
    """Restituisce val se intero valido >= min_val escludendo bool, altrimenti default."""
    return val if isinstance(val, int) and not isinstance(val, bool) and val >= min_val else default


def _collect_ws_list(payload: Dict[str, Any]) -> Tuple[str, ...]:
    out: List[str] = []
    for k in ("workspacePaths", "workspace_paths"):
        val = payload.get(k)
        if isinstance(val, (list, tuple)):
            out.extend(x for x in val if isinstance(x, str) and x.strip())
    return tuple(out)


def _iter_eff_root_candidates(payload: Dict[str, Any], cli_root: Optional[str]) -> Tuple[Any, ...]:
    ws_all = _collect_ws_list(payload)
    first_ws = ws_all[0] if ws_all else None
    return (
        cli_root, payload.get("projectRoot"), payload.get("workspacePath"), payload.get("workspace_root"),
        first_ws, os.environ.get("NK_PROJECT_ROOT"), payload.get("cwd"),
        payload.get("project_root"), payload.get("workspace_path"), *ws_all[1:],
    )


def _is_safe_nonreparse_dir(cand: str) -> bool:
    return _is_safe_dir(cand) and not _has_ancestor_reparse(cand)


def _find_safe_cabina_root(cands: Tuple[Any, ...]) -> Optional[str]:
    for raw in cands:
        if isinstance(raw, str) and (cand := raw.strip()) and _is_safe_nonreparse_dir(cand):
            if _stat_safe_file(os.path.join(cand, ".cabina_control_plane")) is not None:
                return os.path.realpath(cand)
    return None


def _resolve_safe_root_cand(cand: str) -> str:
    if not _is_safe_dir(os.path.join(cand, "scripts")):
        nk_sub = os.path.join(cand, "NK_Hub")
        if _is_safe_dir(nk_sub) and _is_safe_dir(os.path.join(nk_sub, "scripts")):
            return os.path.realpath(nk_sub)
    return os.path.realpath(cand)


def _resolve_eff_root(payload: Dict[str, Any], cli_root: Optional[str]) -> str:
    """Risolve la root effettiva del workspace evitando symlink/reparse su tutta la catena."""
    cands = _iter_eff_root_candidates(payload, cli_root)
    if (cab_root := _find_safe_cabina_root(cands)) is not None:
        return cab_root
    for raw in cands:
        if isinstance(raw, str) and (cand := raw.strip()) and _is_safe_nonreparse_dir(cand):
            return _resolve_safe_root_cand(cand)
    return str(_fg_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT))


def _resolve_hub_and_project_roots(payload: Dict[str, Any], cli_root: Optional[str] = None) -> Tuple[str, str]:
    project_root = _resolve_eff_root(payload, cli_root)
    base_ws = os.path.realpath(str(_fg_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT)))
    if os.path.basename(project_root).lower() == "nk_hub" and _is_safe_dir(os.path.join(project_root, "scripts")):
        return project_root, project_root
    sib_hub = os.path.join(os.path.dirname(os.path.dirname(project_root)), "NK_Hub")
    if _is_safe_dir(sib_hub) and _is_safe_dir(os.path.join(sib_hub, "scripts")):
        return os.path.realpath(sib_hub), project_root
    return base_ws, project_root


def _is_valid_conv_id(raw: str) -> bool:
    return 1 <= len(raw) <= 64 and all(ch in _CONV_ID_CHARS for ch in raw)


def _resolve_explicit_conv_id(cli_id: Optional[str], payload: Dict[str, Any]) -> Optional[str]:
    for raw in (cli_id, payload.get("conversationId"), payload.get("conversation_id"), os.environ.get("NK_CONVERSATION_ID")):
        if isinstance(raw, str) and _is_valid_conv_id(raw):
            return raw
    return None


def _resolve_conv_id(cli_id: Optional[str], payload: Dict[str, Any], eff_root: str) -> str:
    valid = _fg_attr("_resolve_explicit_conv_id", _resolve_explicit_conv_id)(cli_id, payload)
    if valid is not None:
        return valid
    import hashlib

    return f"default_{hashlib.sha256(os.path.realpath(eff_root).lower().encode('utf-8')).hexdigest()[:10]}"


def _candidate_roots(eff_root: str) -> List[str]:
    roots = [eff_root]
    if os.path.basename(eff_root) == ".staging" and _is_safe_dir(parent := os.path.dirname(eff_root)):
        roots.append(parent)
    return roots


def _resolve_transcript_path(cli_tp: Optional[str], payload: Dict[str, Any], conv_id: Optional[str]) -> Optional[str]:
    raw = cli_tp or payload.get("transcriptPath") or payload.get("transcript_path")
    if isinstance(raw, str) and raw.strip():
        return raw.strip() if _is_safe_file(raw.strip()) is not None else None
    if conv_id and not conv_id.startswith("default_") and _is_valid_conv_id(conv_id):
        cand = str(resolve_host_transcript_path(conv_id))
        if _is_safe_file(cand) is not None:
            return cand
    return None


def _get_hooks_temp_dir() -> Optional[str]:
    """Unifica risoluzione NK_HOOKS_TEMP_DIR con get_hooks_temp_dir_common e guardia reparse."""
    reparse_fn = _fg_attr("_is_reparse_or_symlink", _is_reparse_or_symlink)
    try:
        base_root = str(get_hooks_temp_dir_common(create=False))
    except ValueError:
        return None
    if not base_root:
        base_root = os.environ.get("TEMP") or os.environ.get("TMP") or os.environ.get("TMPDIR") or ""
    if not base_root:
        import tempfile

        base_root = tempfile.gettempdir()
    if reparse_fn(base_root):
        return None
    norm_base = os.path.normpath(base_root)
    hooks_dir = norm_base if os.path.basename(norm_base).lower() == "nk_hooks" else os.path.join(norm_base, "nk_hooks")
    if not _is_safe_dir(hooks_dir):
        if reparse_fn(hooks_dir):
            return None
        os.makedirs(hooks_dir, exist_ok=True)
        if reparse_fn(hooks_dir):
            return None
    return hooks_dir


def _default_state() -> Dict[str, Any]:
    return {
        "version": 1, "byte_offset": 0, "steps": 0, "fallback_steps": 0,
        "last_actual_tokens": 0, "prev_actual_tokens": 0, "epoch_baseline_tokens": 0,
        "compaction_epoch": 0, "checkpoint_byte_offset": 0,
        "reanchor_emitted_offset": -1, "reanchor_emitted_epoch": 0, "compact_pause_epoch": -1,
        "z1_epoch": -1, "z2_pre_epoch": -1, "z3_pre_epoch": -1, "z3_post_epoch": -1,
        "z2_last_spawn_ts": 0.0, "z2_last_spawn_epoch": -1,
        "enforced_prompt_sha256": "", "enforced_epoch": -1, "session_start_ns": 0,
        "validator_cleanroom_nudge_epoch": "",
    }


def _reset_state_on_compaction(state: Dict[str, Any], comp_offset: int, *, new_epoch: int) -> None:
    state["compaction_epoch"], state["checkpoint_byte_offset"] = new_epoch, comp_offset
    state["steps"], state["fallback_steps"] = 0, 0
    state["last_actual_tokens"], state["prev_actual_tokens"], state["epoch_baseline_tokens"] = 0, 0, 0
    state["z1_epoch"], state["z2_pre_epoch"], state["z3_pre_epoch"], state["z3_post_epoch"] = -1, -1, -1, -1
    state["z2_last_spawn_epoch"], state["z2_last_spawn_ts"] = -1, 0.0
    state["is_z3"], state["compact_pause_epoch"] = False, -1


def _load_state_with_exists(state_path: Optional[str]) -> Tuple[Dict[str, Any], bool, bool]:
    state = _default_state()
    if state_path is None or _stat_safe_file(state_path) is None:
        state["session_start_ns"] = time.time_ns()
        return state, False, False
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            data = json.load(f, object_pairs_hook=no_dup_pairs_hook)
        if isinstance(data, dict):
            for k, default_v in state.items():
                v = data.get(k, default_v)
                if type(v) is type(default_v) or (isinstance(default_v, float) and isinstance(v, (int, float)) and not isinstance(v, bool)):
                    state[k] = float(v) if isinstance(default_v, float) else v
            cur_ns = state.get("session_start_ns")
            if not isinstance(cur_ns, int) or isinstance(cur_ns, bool) or cur_ns <= 0:
                state["session_start_ns"] = time.time_ns()
            return state, True, False
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        _warn_stderr("state_load_fallback", str(exc))
    state = _default_state()
    state["session_start_ns"] = time.time_ns()
    return state, True, True


def _load_state(state_path: Optional[str]) -> Dict[str, Any]:
    return _load_state_with_exists(state_path)[0]


def _save_state_atomic(state_path: Optional[str], state: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
    """Salva atomicamente state JSON via tempfile esclusivo e os.replace con retry Win32."""
    if state_path is None:
        return False, "missing_state_path"
    reparse_fn = _fg_attr("_is_reparse_or_symlink", _is_reparse_or_symlink)
    parent_dir = os.path.dirname(state_path)
    if (parent_dir and reparse_fn(parent_dir)) or reparse_fn(state_path):
        return False, "reparse_guard"
    tmp_path = f"{state_path}.{os.getpid()}.{time.time_ns()}.tmp"
    if reparse_fn(tmp_path):
        return False, "reparse_guard"
    try:
        payload_bytes = json.dumps(state, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, payload_bytes)
        finally:
            os.close(fd)
        delays = (0.01, 0.02, 0.04, 0.08, 0.16)
        last_exc: Optional[OSError] = None
        for attempt, delay in enumerate(delays):
            try:
                if reparse_fn(state_path):
                    return False, "reparse_guard"
                os.replace(tmp_path, state_path)
                return True, None
            except OSError as exc:
                last_exc = exc
                if getattr(exc, "winerror", None) in _RETRY_WINERRORS and attempt < len(delays) - 1:
                    time.sleep(delay)
                    continue
                return (False, f"winerror_exhausted:{exc}") if getattr(exc, "winerror", None) in _RETRY_WINERRORS else (False, f"io_error:{exc}")
        return False, f"winerror_exhausted:{last_exc}"
    except Exception as exc:
        return False, f"io_error:{exc}"
    finally:
        try:
            if not reparse_fn(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass


def _persist_state_or_warn(state_path: Optional[str], state: Dict[str, Any]) -> None:
    ok, err = _save_state_atomic(state_path, state)
    if not ok:
        _warn_stderr("state_save_failed", f"path={state_path} reason={err}")


def _open_mutex_with_fallback(create_fn: Any, conv_id: str) -> Tuple[Optional[int], str]:
    err = ""
    for ns in ("Global", "Local"):
        handle, acquired, err = create_fn(f"{ns}\\NK_FastguardState_{conv_id}", wait_ms=2000)
        if acquired and handle is not None:
            return handle, ""
        if ns == "Global" and err and "5" not in str(err) and "access" not in str(err).lower():
            break
    h2, acq2, err2 = create_fn(f"Local\\NK_FastguardState_{conv_id}", wait_ms=500)
    if acq2 and h2 is not None:
        return h2, ""
    return None, str(err2 or err)


def _acquire_fastguard_mutex(conv_id: str) -> Optional[int]:
    """Acquisisce Named Mutex Win32 per fastguard_<conv_id>.json tracciando stato acquisizione."""
    if sys.platform != "win32":
        _FASTGUARD_MUTEX_ACQUIRED.set(True)
        return None
    try:
        from _internal.nk_common.nvme_storage_guards import create_or_open_named_mutex

        scr_dir, ws_root = str(_fg_attr("_SCRIPT_DIR", _SCRIPT_DIR)), str(_fg_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT))
        for base_d in (scr_dir, os.path.join(ws_root, "scripts")):
            if base_d and base_d not in sys.path:
                sys.path.insert(0, base_d)
        handle, err_msg = _open_mutex_with_fallback(create_or_open_named_mutex, conv_id)
        if handle is not None:
            _FASTGUARD_MUTEX_ACQUIRED.set(True)
            return handle
        _FASTGUARD_MUTEX_ACQUIRED.set(False)
        _warn_stderr("fastguard_mutex_busy", f"conv_id={conv_id} reason={err_msg}")
        return None
    except (ImportError, OSError, ValueError, RuntimeError, TimeoutError) as exc:
        _FASTGUARD_MUTEX_ACQUIRED.set(False)
        _warn_stderr("fastguard_mutex_error", f"conv_id={conv_id} reason={exc}")
        return None


def _release_fastguard_mutex(handle: Optional[int]) -> None:
    _FASTGUARD_MUTEX_ACQUIRED.set(True)
    if handle is None:
        return
    try:
        from _internal.nk_common.nvme_storage_guards import release_win32_mutex

        release_win32_mutex(handle)
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        _warn_stderr("fastguard_mutex_release", str(exc))


def _has_compaction_marker(raw: bytes) -> bool:
    """Verifica la presenza di marker di compattazione nel buffer grezzo delegando a transcript_guards."""
    return has_compaction_candidate_bytes(raw)


def _is_subagent_transcript(tp_path: str) -> bool:
    """Delega TV-03 (incluso _SPOOF_ROLES) a nk_common.transcript_guards.is_subagent_transcript_head."""
    return is_subagent_transcript_head(tp_path, max_non_empty=5)


def _is_verified_compaction(rec: Dict[str, Any]) -> bool:
    """Delega TV-08 a nk_common.transcript_guards.is_verified_compaction."""
    return is_verified_compaction(rec)


def _dict_has_bool_tok(mapping: Any) -> bool:
    return isinstance(mapping, dict) and any(isinstance(mapping.get(k), bool) for k in _TOK_GUARD_KEYS)


def _prepare_token_record(rec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Respinge dizionari avvelenati da bool e normalizza usagemetadata lowercase per transcript_guards."""
    if not isinstance(rec, dict) or _dict_has_bool_tok(rec):
        return None
    if any(_dict_has_bool_tok(rec.get(k)) for k in _NESTED_TOK_BLOCKS):
        return None
    if "usagemetadata" not in rec or "usageMetadata" in rec:
        return rec
    norm_rec = dict(rec)
    norm_rec["usageMetadata"] = norm_rec.pop("usagemetadata")
    return norm_rec


def _extract_tokens(rec: Dict[str, Any]) -> Optional[int]:
    """Estrae i token di contesto delegando a nk_common.transcript_guards con guardia bool/lowercase."""
    prepared = _prepare_token_record(rec)
    return None if prepared is None else extract_actual_tokens_from_record(prepared)


def _parse_json_bytes(raw_line: bytes) -> Optional[Dict[str, Any]]:
    """Decodifica una riga JSONL restituendo un dict valido oppure None."""
    s = raw_line.strip()
    if not s:
        return None
    try:
        obj = json.loads(s.decode("utf-8", errors="replace"))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _reset_state_on_truncation(state: Dict[str, Any]) -> int:
    """Resetta lo stato su troncamento transcript preservando grant L0 e avanzando epoca."""
    prev_epoch = int(state.get("compaction_epoch", 0))
    prev_reanchor_ep = int(state.get("reanchor_emitted_epoch", prev_epoch))
    preserved = {k: state[k] for k in _TRUNCATION_PRESERVE_KEYS if k in state}
    fresh = _default_state()
    state.clear()
    state.update(fresh)
    state.update(preserved)
    _reset_state_on_compaction(state, 0, new_epoch=prev_epoch + 1)
    state["byte_offset"], state["reanchor_emitted_offset"], state["reanchor_emitted_epoch"] = 0, -1, prev_reanchor_ep
    return 0
