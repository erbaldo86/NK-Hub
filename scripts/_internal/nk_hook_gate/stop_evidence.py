"""Stop-evidence anchor tracking, compaction verification e spawn Z2 checkpoint."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.transcript_guards import is_verified_compaction  # noqa: F401
from _internal.nk_common.transcript_io import wal_bucket_hash  # noqa: F401
from _internal.nk_common.wal_scope import has_scoped_active_wal
from _internal.nk_hook_gate.constants import _SCRIPT_DIR, _WORKSPACE_ROOT
from _internal.nk_hook_gate.json_io import _get_hooks_temp_dir, _is_path_reparse_point, _read_json_safe, _write_json_atomic_safe
from _internal.nk_hook_gate.stop_evidence_helpers import (  # noqa: F401
    _DEFAULT_ANCHOR_MILESTONES,
    _pick_fallback_mid,
    _stop_extract_pair,
    _stop_extract_tokens,
    _stop_is_verified_compaction,
    _stop_parse_iso_ns,
    _stop_pick_acs,
    _stop_read_anchor_meta,
    _stop_read_tail_dicts,
    _stop_scan_lines_for_metrics,
    _stop_vint,
)


def _stop_read_tokens_and_epoch(tp_path: Path, conv_id: str) -> Tuple[int, int, int]:
    """Restituisce (tokens, steps, epoch) dal fastguard cacheato o dal transcript."""
    try:
        file_size = tp_path.stat().st_size
    except OSError:
        return 0, 0, 0
    if file_size == 0:
        return 0, 0, 0
    hooks_dir = _get_hooks_temp_dir()
    fg_state = _read_json_safe(hooks_dir / f"fastguard_{conv_id}.json")
    fg_offset = int(fg_state.get("byte_offset", -1)) if fg_state is not None else -1
    if fg_state is not None and fg_offset == file_size:
        return (
            int(fg_state.get("last_actual_tokens", 0)),
            int(fg_state.get("steps", 0)),
            int(fg_state.get("compaction_epoch", 0)),
        )
    resumed = fg_state is not None and 0 < fg_offset < file_size
    truncated = fg_state is not None and fg_offset > file_size
    tokens = int(fg_state.get("last_actual_tokens", 0)) if resumed else 0
    steps = int(fg_state.get("steps", 0)) if resumed else 0
    if resumed:
        epoch = int(fg_state.get("compaction_epoch", 0))
    elif truncated:
        epoch = int(fg_state.get("compaction_epoch", 0)) + 1
    else:
        epoch = 0
    read_start = fg_offset if resumed else max(0, file_size - 524288)
    try:
        with open(tp_path, "rb") as f:
            if read_start > 0:
                f.seek(read_start)
            data = f.read()
        if read_start > 0 and not resumed:
            first_nl = data.find(b"\n")
            data = data[first_nl + 1 :] if first_nl != -1 else b""
        return _stop_scan_lines_for_metrics(data, tokens, steps, epoch, bool(truncated and read_start == 0))
    except Exception:
        return 0, 0, 0


def _stop_is_batch_mutex_or_wal_busy(roots: Sequence[Path]) -> bool:
    """Verifica OpenMutexW Global\\ / Local\\ NK_RepoBatchLock e file .wal scoped."""
    import hashlib

    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
        k32.OpenMutexW.restype = ctypes.c_void_p
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_int
        seen: set[str] = set()
        for root in roots:
            norm = os.path.realpath(str(root)).lower().replace("/", "\\").rstrip("\\")
            h16 = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
            if h16 in seen:
                continue
            seen.add(h16)
            for prefix in ("Global", "Local"):
                ctypes.set_last_error(0)
                handle = k32.OpenMutexW(0x00100000, False, f"{prefix}\\NK_RepoBatchLock_{h16}")
                err = ctypes.get_last_error()
                if handle:
                    k32.CloseHandle(handle)
                    return True
                if err == 5:
                    return True
    return has_scoped_active_wal(roots, max_age_sec=120.0)


def _pos_idle_val(raw: Any, default: int) -> int:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1 else default


def _stop_load_idle_thresholds(proj_root: Path) -> Tuple[int, int]:
    """Carica z1_tokens e z2_steps da saturation_thresholds.json con fallback 250000/150."""
    prof = os.environ.get("NK_MODEL_PROFILE", "generation").strip().lower() or "generation"
    roots = [proj_root] if proj_root == _WORKSPACE_ROOT else [proj_root, _WORKSPACE_ROOT]
    rels = (Path(".staging/nk_genome/configs/saturation_thresholds.json"), Path("nk_genome/configs/saturation_thresholds.json"))
    for root in roots:
        for rel in rels:
            acs = _stop_pick_acs(_read_json_safe(root / rel), prof)
            if acs is None:
                continue
            return _pos_idle_val(acs.get("z1_tokens"), 250_000), _pos_idle_val(acs.get("z2_steps"), 150)
    return 250_000, 150


def _lookup_stop_tp_path(conv_id: str) -> Optional[Path]:
    """Risolve il percorso transcript dal conversation_id gestendo errori attesi."""
    if conv_id.startswith("default_"):
        return None
    try:
        import nk_transcript_tools as _ntt

        loc_res, loc_code = _ntt.locate_transcript(None, conv_id)
        if loc_code == 0 and loc_res.get("transcript_path"):
            cand = Path(str(loc_res["transcript_path"]))
            return cand if cand.is_file() else None
    except (OSError, ValueError, TypeError):
        return None
    return None


def _resolve_stop_tp_path(conv_id: str, tp_path: Optional[Path]) -> Optional[Path]:
    """Risolve il transcript principale verificando che non sia di un subagente."""
    resolved = _lookup_stop_tp_path(conv_id) if tp_path is None else tp_path
    if resolved is None or not resolved.is_file() or _is_path_reparse_point(resolved):
        return None
    try:
        import nk_transcript_tools as _ntt

        if _ntt.is_subagent_transcript_file(resolved):
            return None
    except (OSError, ValueError, TypeError):
        return None
    return resolved


def _resolve_stop_handoff_script() -> Optional[Path]:
    cand = _SCRIPT_DIR / "nk_session_handoff.py"
    if not cand.is_file():
        cand = _WORKSPACE_ROOT / "scripts" / "nk_session_handoff.py"
    return cand if (cand.is_file() and not _is_path_reparse_point(cand)) else None


def _spawn_idle_checkpoint_proc(cmd: List[str], proj_root: Path) -> None:
    import subprocess

    if sys.platform == "win32":
        subprocess.Popen(
            cmd,
            cwd=str(proj_root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=0x00000008 | 0x08000000 | 0x00000200,
        )
    else:
        subprocess.Popen(
            cmd,
            cwd=str(proj_root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )


def _maybe_spawn_stop_idle_checkpoint(
    conv_id: str, proj_root: Path, tp_path: Optional[Path], payload: Dict[str, Any]
) -> None:
    """Su idle sicuro >=z1_tokens/z2_steps con latch e mutex liberi spawna --auto-checkpoint."""
    try:
        if (tp_path := _resolve_stop_tp_path(conv_id, tp_path)) is None:
            return
        cur_tokens, cur_steps, cur_epoch = _stop_read_tokens_and_epoch(tp_path, conv_id)
        min_tok, min_steps = _stop_load_idle_thresholds(proj_root)
        if cur_tokens < min_tok and cur_steps < min_steps:
            return
        hooks_dir = _get_hooks_temp_dir()
        if _is_path_reparse_point(hooks_dir):
            return
        latch_file = hooks_dir / f"stop_ckpt_{conv_id}.json"
        latch = _read_json_safe(latch_file)
        if latch is not None and int(latch.get("epoch", -1)) == cur_epoch:
            return
        fg_state = _read_json_safe(hooks_dir / f"fastguard_{conv_id}.json")
        now = time.time()
        if fg_state is not None and int(fg_state.get("z2_last_spawn_epoch", -1)) == cur_epoch:
            if (now - float(fg_state.get("z2_last_spawn_ts", 0.0))) < 60.0:
                return
        if _stop_is_batch_mutex_or_wal_busy([proj_root]) or (handoff_script := _resolve_stop_handoff_script()) is None:
            return
        roots = [proj_root] if proj_root == _WORKSPACE_ROOT else [proj_root, _WORKSPACE_ROOT]
        milestone_id, turn_val = _stop_read_anchor_meta(roots, payload, conv_id=conv_id, default_turn=0)
        cmd = [sys.executable, "-B", "-u", str(handoff_script), "--auto-checkpoint", "--project-root", str(proj_root), "--transcript", str(tp_path), "--conversation-id", conv_id, "--milestone-id", milestone_id]
        if turn_val > 0:
            cmd.extend(["--turn", str(turn_val)])
        _spawn_idle_checkpoint_proc(cmd, proj_root)
        _write_json_atomic_safe(latch_file, {"epoch": cur_epoch, "ts": now, "tokens": cur_tokens})
    except Exception:
        pass
