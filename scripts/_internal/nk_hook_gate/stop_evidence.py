"""Stop-evidence anchor tracking, metriche token/compaction, spawn Z2 checkpoint e handler CLI fail-closed (EX-14)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common import DEFAULT_MILESTONE_ID, PLACEHOLDER_MILESTONES
from _internal.nk_common.nvme_storage_guards import has_scoped_active_wal
from _internal.nk_common.transcript_guards import (  # noqa: F401
    extract_actual_tokens_from_record,
    is_logical_step_record,
    is_verified_compaction,
    wal_bucket_hash,
)
from _internal.nk_hook_gate.cli_dispatch import _match_candidate_hub_root, _resolve_proj_root_path  # noqa: F401
from _internal.nk_hook_gate.constants import _SAFE_CONV_ID_RE, _SCRIPT_DIR, _WORKSPACE_ROOT
from _internal.nk_hook_gate.json_io import (  # noqa: F401
    _MAX_QUEUE_STALLS, _MAX_STOP_RETRIES, _VEL_FALLBACK_CUR, _VEL_FALLBACK_DELTA, _VEL_FALLBACK_STEPS,
    _Z3_FALLBACK_STEPS, _Z3_FALLBACK_TOKENS, _allow_stop_on_compact_pause, _allow_terminal_stop,
    _eval_autonomous_queue_continuation, _extract_stop_flags, _fg_metrics_hit_z3, _flush_deferred_z2_idle,
    _get_hooks_temp_dir, _has_valid_session_grant, _is_compact_pause_active, _is_fastguard_z3_active,
    _is_path_reparse_point, _is_terminal_stop, _locate_tp_if_missing, _log_shadow_decision, _parse_stop_bool,
    _pick_acs_profile_block, _pos_int, _prepare_stop_tp_msg, _queue_progress_signature, _read_json_safe,
    _read_queue_via_module, _resolve_stop_msg_and_tp, _resolve_z3_profile_thresholds, _sec_attr,
    _unlink_retry_file_safe, _unlink_stop_latches, _verify_stop_evidence, _write_json_atomic_safe,
)

_DEFAULT_ANCHOR_MILESTONES = PLACEHOLDER_MILESTONES


def _stop_is_verified_compaction(rec: Dict[str, Any]) -> bool:
    """Verifica TV-08 anti-spoof prima di resettare i token su compaction/CHECKPOINT."""
    return is_verified_compaction(rec)


def _stop_vint(v: Any) -> Optional[int]:
    return None if isinstance(v, bool) or not isinstance(v, int) or v < 0 else v


def _stop_extract_pair(mapping: Dict[str, Any], k_in: str, k_cr: str) -> Optional[int]:
    has_in, has_cr = k_in in mapping, k_cr in mapping
    raw_in, raw_cr = mapping.get(k_in), mapping.get(k_cr)
    if (has_in and isinstance(raw_in, bool)) or (has_cr and isinstance(raw_cr, bool)):
        return None
    in_t = _stop_vint(raw_in) if has_in else None
    cr_t = _stop_vint(raw_cr) if has_cr else None
    return (in_t or 0) + (cr_t or 0) if (in_t is not None or cr_t is not None) else None


def _stop_extract_tokens(rec: Dict[str, Any]) -> Optional[int]:
    """Delega l'estrazione token transcript al parser canonico nk_common.transcript_guards (1x)."""
    return extract_actual_tokens_from_record(rec)


def _stop_scan_lines_for_metrics(
    data: bytes, tokens: int, steps: int, epoch: int, absorb_trunc: bool
) -> Tuple[int, int, int]:
    """Scansiona le righe JSONL complete aggiornando token, step ed epoca senza doppio incremento su troncamento."""
    last_nl = data.rfind(b"\n")
    if last_nl == -1:
        return tokens, steps, epoch
    for raw_line in data[:last_nl].split(b"\n"):
        s = raw_line.strip()
        if not s:
            continue
        try:
            rec = json.loads(s.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        if _stop_is_verified_compaction(rec):
            if absorb_trunc:
                absorb_trunc = False
            else:
                epoch += 1
            steps = 0
            tokens = 0
            continue
        if is_logical_step_record(rec):
            steps += 1
        tok = _stop_extract_tokens(rec)
        if tok is not None:
            tokens = tok
    return tokens, steps, epoch


def _stop_parse_iso_ns(rec: Dict[str, Any]) -> int:
    """Converte timestamp/timestamp_ns/ts del record ancora in nanosecondi UTC."""
    raw = rec.get("timestamp_ns") or rec.get("timestamp") or rec.get("ts")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        return int(raw) if raw >= 1e15 else int(float(raw) * 1_000_000_000)
    if isinstance(raw, str) and (s := raw.strip()):
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return max(0, int((dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp() * 1_000_000_000))
        except Exception:
            return 0
    return 0


def _stop_read_tail_dicts(anchor: Path, max_bytes: int = 32768) -> List[Dict[str, Any]]:
    """Legge in O(1) RAM i record JSON validi dalla coda di session_anchor.jsonl."""
    if not anchor.is_file() or _is_path_reparse_point(anchor):
        return []
    try:
        sz = anchor.stat().st_size
        if sz <= 0:
            return []
        with open(anchor, "rb") as f:
            if sz > max_bytes:
                f.seek(sz - max_bytes)
                raw = f.read(max_bytes)
                raw = raw[nl + 1 :] if (nl := raw.find(b"\n")) != -1 else raw
            else:
                raw = f.read()
        lines = [ln.strip() for ln in raw.decode("utf-8", errors="replace").splitlines() if ln.strip()]
        if not lines or not isinstance(json.loads(lines[-1]), dict):
            return []
        out: List[Dict[str, Any]] = []
        for ln in lines:
            try:
                if isinstance(rec := json.loads(ln), dict):
                    out.append(rec)
            except Exception:
                continue
        return out
    except Exception:
        return []


def _pick_fallback_mid(glob_latest: str, local_mid: str) -> str:
    if glob_latest and glob_latest not in _DEFAULT_ANCHOR_MILESTONES:
        return glob_latest
    if local_mid and local_mid not in _DEFAULT_ANCHOR_MILESTONES:
        return local_mid
    return DEFAULT_MILESTONE_ID if (glob_latest or local_mid) else ""


def _scan_session_anchor_meta(
    root: Path, valid_cid: str, max_active_turn: int, found_turn: bool, turn_val: int
) -> Tuple[str, int, str, int, bool, int]:
    local_mid, local_ts, local_non_def, local_non_def_ts = "", 0, "", 0
    if not valid_cid:
        return local_mid, local_ts, local_non_def, local_non_def_ts, found_turn, turn_val
    sess_recs = _stop_read_tail_dicts(root / "nk_tracking" / "sessions" / valid_cid / "session_anchor.jsonl", 32768)
    if not sess_recs:
        return local_mid, local_ts, local_non_def, local_non_def_ts, found_turn, turn_val
    rt = sess_recs[-1].get("turn")
    if not found_turn and isinstance(rt, int) and not isinstance(rt, bool) and 1 <= rt <= max_active_turn:
        turn_val, found_turn = rt, True
    for r in reversed(sess_recs):
        cand = str(r.get("milestone_id") or r.get("milestone") or "").strip()
        if not cand:
            continue
        ts_ns = _stop_parse_iso_ns(r)
        if not local_mid:
            local_mid, local_ts = cand, ts_ns
        if cand not in _DEFAULT_ANCHOR_MILESTONES:
            local_non_def, local_non_def_ts = cand, ts_ns
            break
    return local_mid, local_ts, local_non_def, local_non_def_ts, found_turn, turn_val


def _extract_global_turn(
    last_g: Dict[str, Any], valid_cid: str, default_turn: int, max_active_turn: int, found_turn: bool, turn_val: int
) -> Tuple[bool, int]:
    if found_turn:
        return True, turn_val
    rec_cid = str(last_g.get("conversation_id") or "").strip()
    allow_turn = True if default_turn != 0 else ((rec_cid == valid_cid) if valid_cid else (not rec_cid))
    rt = last_g.get("turn")
    if allow_turn and isinstance(rt, int) and not isinstance(rt, bool) and 1 <= rt <= max_active_turn:
        return True, rt
    return False, turn_val


def _find_latest_promo_mid(glob_recs: List[Dict[str, Any]]) -> Tuple[str, int]:
    promo_mid, promo_ts = "", 0
    for r in reversed(glob_recs):
        if str(r.get("event") or r.get("event_type") or "").strip() != "2PC_ATOMIC_PROMOTION":
            continue
        cand = str(r.get("milestone_id") or r.get("milestone") or "").strip()
        if cand and cand not in _DEFAULT_ANCHOR_MILESTONES:
            ts_ns = _stop_parse_iso_ns(r)
            if ts_ns > promo_ts or (ts_ns == 0 and not promo_mid):
                promo_mid, promo_ts = cand, ts_ns
    return promo_mid, promo_ts


def _scan_global_anchor_meta(
    root: Path, valid_cid: str, default_turn: int, max_active_turn: int, found_turn: bool, turn_val: int
) -> Tuple[str, int, str, bool, int]:
    glob_recs = _stop_read_tail_dicts(root / "nk_tracking" / "anchor" / "session_anchor.jsonl", 65536)
    if not glob_recs:
        return "", 0, "", found_turn, turn_val
    last_g = glob_recs[-1]
    found_turn, turn_val = _extract_global_turn(last_g, valid_cid, default_turn, max_active_turn, found_turn, turn_val)
    glob_latest_mid = str(last_g.get("milestone_id") or last_g.get("milestone") or "").strip()
    promo_mid, promo_ts = _find_latest_promo_mid(glob_recs)
    return promo_mid, promo_ts, glob_latest_mid, found_turn, turn_val


def _select_anchor_mid(
    local_non_def: str, local_non_def_ts: int, local_mid: str, local_ts: int,
    promo_mid: str, promo_ts: int, glob_latest_mid: str,
) -> str:
    if local_non_def:
        prefer_promo = promo_mid and promo_ts > 0 and (local_non_def_ts <= 0 or promo_ts > local_non_def_ts)
        return promo_mid if prefer_promo else local_non_def
    if promo_mid and (local_ts <= 0 or promo_ts >= local_ts or local_mid in _DEFAULT_ANCHOR_MILESTONES):
        return promo_mid
    return _pick_fallback_mid(glob_latest_mid, local_mid)


def _sanitize_anchor_conv_id(conv_id: Optional[str]) -> str:
    cid_raw = conv_id.strip() if isinstance(conv_id, str) else ""
    if not cid_raw or cid_raw.lower() == "auto" or cid_raw.startswith("default_"):
        return ""
    return cid_raw if _SAFE_CONV_ID_RE.fullmatch(cid_raw) else ""


def _read_patch_notes_milestone(root: Path) -> str:
    pn = root / "nk_genome" / "PATCH_NOTES.md"
    if not pn.is_file() or _is_path_reparse_point(pn):
        return ""
    try:
        with open(pn, "r", encoding="utf-8", errors="replace") as fh:
            for _ in range(25):
                line = fh.readline()
                if not line:
                    break
                if line.lstrip().startswith("milestone_anchor_id:"):
                    cand = line.split(":", 1)[1].strip().strip("\"'")
                    return "" if not cand or cand in _DEFAULT_ANCHOR_MILESTONES else cand
    except OSError:
        return ""
    return ""


def _extract_nondefault_anchor_mid(root: Path, valid_cid: Optional[str], default_turn: int, max_active_turn: int, found_turn: bool, turn_val: int, mid: str, fallback_mid: str) -> Tuple[str, str, bool, int]:
    local_mid, local_ts, local_non_def, local_non_def_ts, found_turn, turn_val = _scan_session_anchor_meta(root, valid_cid, max_active_turn, found_turn, turn_val)
    promo_mid, promo_ts, glob_latest_mid, found_turn, turn_val = _scan_global_anchor_meta(root, valid_cid, default_turn, max_active_turn, found_turn, turn_val)
    if not mid and (cand := _select_anchor_mid(local_non_def, local_non_def_ts, local_mid, local_ts, promo_mid, promo_ts, glob_latest_mid)):
        if cand not in _DEFAULT_ANCHOR_MILESTONES:
            mid = cand
        elif not fallback_mid:
            fallback_mid = cand
    return mid, fallback_mid, found_turn, turn_val


def _find_patch_notes_mid(roots: Sequence[Path]) -> str:
    for root in roots:
        if pm := _read_patch_notes_milestone(root):
            return pm
    return ""


def _init_anchor_mid_state(payload: Dict[str, Any], default_turn: int) -> Tuple[str, str, int, int]:
    raw_mid = str(payload.get("milestoneId") or payload.get("milestone_id") or os.environ.get("NK_MILESTONE_ID") or "").strip()
    is_def = raw_mid in _DEFAULT_ANCHOR_MILESTONES
    return ("" if is_def else raw_mid), (raw_mid if is_def else ""), (0 if default_turn == 0 else 1), (4 if default_turn == 0 else 5)


def _stop_read_anchor_meta(
    roots: Sequence[Path], payload: Dict[str, Any], conv_id: Optional[str] = None, default_turn: int = 1
) -> Tuple[str, int]:
    """Estrae milestone_id (con fallback 2PC_ATOMIC_PROMOTION/PATCH_NOTES) e turn dall'ancora."""
    mid, fallback_mid, turn_val, max_active_turn = _init_anchor_mid_state(payload, default_turn)
    found_turn, valid_cid = False, _sanitize_anchor_conv_id(conv_id)
    for root in roots:
        mid, fallback_mid, found_turn, turn_val = _extract_nondefault_anchor_mid(root, valid_cid, default_turn, max_active_turn, found_turn, turn_val, mid, fallback_mid)
        if mid and (found_turn or not valid_cid):
            break
    return (mid or _find_patch_notes_mid(roots) or fallback_mid or "NK-ACS-AUTO"), turn_val


def _stop_pick_acs(data: Any, prof: str) -> Optional[Dict[str, Any]]:
    """Estrae autonomous_context_shield per profilo con fallback sicuro."""
    if not isinstance(data, dict):
        return None
    profiles = data.get("profiles")
    if isinstance(profiles, dict):
        for key in dict.fromkeys((prof, "generation", "carbon", "neon")):
            cand = profiles.get(key)
            if isinstance(cand, dict) and isinstance(cand.get("autonomous_context_shield"), dict):
                return cand["autonomous_context_shield"]
    acs = data.get("autonomous_context_shield")
    return acs if isinstance(acs, dict) else None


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


def _stop_is_batch_mutex_or_wal_busy(
    roots: Sequence[Path], *, platform_name: Optional[str] = None, posix_busy_fn: Any = None,
) -> bool:
    """Verifica OpenMutexW Global\\ / Local\\ NK_RepoBatchLock e file .wal scoped."""
    import hashlib

    if (sys.platform if platform_name is None else platform_name) == "win32":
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
    else:
        if posix_busy_fn is None:
            from _internal.nk_hook_gate.pre_invocation_anchors import is_posix_batch_mutex_busy as _pbm

            busy = _pbm(roots)
        else:
            busy = bool(posix_busy_fn(roots))
        if busy:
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

    _ = proj_root
    safe_cwd = tempfile.gettempdir()
    if sys.platform == "win32":
        subprocess.Popen(
            cmd, cwd=safe_cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, creationflags=0x00000008 | 0x08000000 | 0x00000200,
        )
    else:
        subprocess.Popen(
            cmd, cwd=safe_cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, start_new_session=True,
        )


def _should_throttle_idle_ckpt(latch_file: Path, fg_file: Path, cur_epoch: int, now: float) -> bool:
    """True se il checkpoint idle e gia stato emesso o throttled nell'epoca corrente."""
    latch = _read_json_safe(latch_file)
    if latch is not None and int(latch.get("epoch", -1)) == cur_epoch and latch.get("spawned", True) is True:
        return True
    fg_state = _read_json_safe(fg_file)
    if fg_state is not None and int(fg_state.get("z2_last_spawn_epoch", -1)) == cur_epoch:
        return (now - float(fg_state.get("z2_last_spawn_ts", 0.0))) < 60.0
    return False


def _maybe_spawn_stop_idle_checkpoint(
    conv_id: str, proj_root: Path, tp_path: Optional[Path], payload: Dict[str, Any]
) -> None:
    """Su idle sicuro scrive/aggiorna latch stop_ckpt_{conv_id}.json e spawna --auto-checkpoint in Z1/Z2."""
    try:
        if (tp_path := _resolve_stop_tp_path(conv_id, tp_path)) is None:
            return
        st = tp_path.stat()
        cur_tokens, cur_steps, cur_epoch = _stop_read_tokens_and_epoch(tp_path, conv_id)
        min_tok, min_steps = _stop_load_idle_thresholds(proj_root)
        hooks_dir = _get_hooks_temp_dir()
        if _is_path_reparse_point(hooks_dir):
            return
        latch_file = hooks_dir / f"stop_ckpt_{conv_id}.json"
        now = time.time()
        if cur_tokens < min_tok and cur_steps < min_steps:
            _write_json_atomic_safe(latch_file, {
                "epoch": cur_epoch, "ts": now, "tokens": cur_tokens,
                "size": int(st.st_size), "mtime_ns": int(st.st_mtime_ns), "z0_idle": True, "spawned": False,
            })
            return
        if _should_throttle_idle_ckpt(latch_file, hooks_dir / f"fastguard_{conv_id}.json", cur_epoch, now):
            return
        if _stop_is_batch_mutex_or_wal_busy([proj_root]) or (handoff_script := _resolve_stop_handoff_script()) is None:
            return
        roots = [proj_root] if proj_root == _WORKSPACE_ROOT else [proj_root, _WORKSPACE_ROOT]
        milestone_id, turn_val = _stop_read_anchor_meta(roots, payload, conv_id=conv_id, default_turn=0)
        cmd = [sys.executable, "-I", "-B", "-u", str(handoff_script), "--auto-checkpoint", "--project-root", str(proj_root), "--transcript", str(tp_path), "--conversation-id", conv_id, "--milestone-id", milestone_id]
        if turn_val > 0:
            cmd.extend(["--turn", str(turn_val)])
        _spawn_idle_checkpoint_proc(cmd, proj_root)
        _write_json_atomic_safe(latch_file, {
            "epoch": cur_epoch, "ts": now, "tokens": cur_tokens,
            "size": int(st.st_size), "mtime_ns": int(st.st_mtime_ns), "z0_idle": False, "spawned": True,
        })
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        sys.stderr.write(f"[STOP-CKPT-WARN] {exc}\n")


def _emit_queue_continuation_or_allow(args: Any, q_cont_file: Path, q_reason: str, q_state: Dict[str, Any], read_fn: Any, write_fn: Any, reparse_fn: Any) -> int:
    """Gestisce continuazioni coda autonoma separate da _MAX_STOP_RETRIES (wave <= max_promotions, stall <= 2)."""
    try:
        max_waves = max(1, int(q_state.get("max_promotions", 100)))
    except (TypeError, ValueError):
        max_waves = 100
    qdata = read_fn(q_cont_file)
    try:
        prev_waves = int(qdata.get("waves", 0)) if isinstance(qdata, dict) else 0
        prev_stalls = int(qdata.get("stalls", 0)) if isinstance(qdata, dict) else 0
    except (TypeError, ValueError):
        prev_waves, prev_stalls = 0, 0
    prog_sig = _queue_progress_signature(q_state)
    last_sig = str(qdata.get("progress_sig") or "") if isinstance(qdata, dict) else ""
    next_stalls = (prev_stalls + 1) if last_sig == prog_sig else 0
    max_stalls = int(_sec_attr("_MAX_QUEUE_STALLS", _MAX_QUEUE_STALLS))
    if prev_waves >= max_waves or next_stalls > max_stalls:
        _unlink_retry_file_safe(q_cont_file, reparse_fn)
        cap_tag = f"queue_stall cap={max_stalls} reached" if next_stalls > max_stalls else f"queue_wave cap={max_waves} reached"
        capped = f"{q_reason} [{cap_tag}]"
        print(json.dumps({"decision": "allow", "reason": capped} if args.native_contract else {"ephemeralMessage": capped}, ensure_ascii=True))
        return 0
    write_fn(q_cont_file, {"waves": prev_waves + 1, "stalls": next_stalls, "progress_sig": prog_sig})
    out_stop: Dict[str, Any] = {"decision": "continue", "reason": q_reason}
    if not args.native_contract:
        out_stop["ephemeralMessage"] = q_reason
    print(json.dumps(out_stop, ensure_ascii=True))
    return 0


def _emit_stop_warn_or_retry(args: Any, retry_file: Path, msg_hash: str, warn_msg: str, read_fn: Any, write_fn: Any, reparse_fn: Any, shadow_fn: Any, conv_id: str) -> int:
    """Gestisce l'output enforce_stop applicando il tetto _MAX_STOP_RETRIES contro loop infiniti (EX-14)."""
    if args.shadow:
        shadow_fn(conv_id, "stop-evidence", args.event, {"ephemeralMessage": warn_msg})
    if args.enforce_stop and not args.shadow:
        rdata = read_fn(retry_file)
        try:
            prev_count = int(rdata.get("count", 0)) if isinstance(rdata, dict) else 0
        except (TypeError, ValueError):
            prev_count = 0
        if prev_count >= _MAX_STOP_RETRIES:
            _unlink_retry_file_safe(retry_file, reparse_fn)
            capped = f"{warn_msg} [UNVERIFIED_CLAIM_STOP_CAP_REACHED] [stop_retry cap={_MAX_STOP_RETRIES} reached]"
            print(json.dumps({"decision": "allow", "reason": capped} if args.native_contract else {"ephemeralMessage": capped}, ensure_ascii=True))
            return 0
        write_fn(retry_file, {"last_msg_sha256": msg_hash, "msg_sha256": msg_hash, "count": prev_count + 1})
        out_stop: Dict[str, Any] = {"decision": "continue", "reason": warn_msg}
        if not args.native_contract:
            out_stop["ephemeralMessage"] = warn_msg
        print(json.dumps(out_stop, ensure_ascii=True))
        return 0
    print(json.dumps({"decision": "allow", "reason": warn_msg} if args.native_contract else {"ephemeralMessage": warn_msg}, ensure_ascii=True))
    return 0


def _handle_cert_stop_gate(args: Any, tp_path: Optional[Path], msg: str, conv_id: str, payload: Dict[str, Any], proj_root: Path, hooks_dir: Path, retry_file: Path, q_cont_file: Path, read_fn: Any, write_fn: Any, reparse_fn: Any, shadow_fn: Any, extract_msg_fn: Any, *, is_cabina: bool = False) -> Optional[Tuple[int, Optional[Path]]]:
    import hashlib

    verified_ok, tp_path, msg = _verify_stop_evidence(tp_path, msg, conv_id, payload, proj_root, reparse_fn, extract_msg_fn)
    if verified_ok:
        return None
    if not is_cabina and _is_compact_pause_active(proj_root, conv_id, hooks_dir, read_fn):
        return _allow_stop_on_compact_pause(args, retry_file, q_cont_file, reparse_fn), tp_path
    msg_hash = hashlib.sha256(msg.encode("utf-8")).hexdigest()
    rc = _emit_stop_warn_or_retry(args, retry_file, msg_hash, "[RULE-EVIDENCE] Unverified PASS/CONVERGED_OPTIMAL claim detected.", read_fn, write_fn, reparse_fn, shadow_fn, conv_id)
    return rc, tp_path


def _can_continue_stop_queue(is_cab: bool, args: Any, term_reason: str) -> bool:
    return (not is_cab) and bool(args.enforce_stop) and (not args.shadow) and term_reason == "NO_TOOL_CALL"


def _can_spawn_stop_idle(is_cab: bool, args: Any, term_reason: str, fully_idle: bool, cont_active: bool) -> bool:
    return (not is_cab) and term_reason == "NO_TOOL_CALL" and fully_idle and (not cont_active) and (not args.shadow)


def _is_cabina_stop_context(proj_root: Path, payload: Dict[str, Any]) -> bool:
    from _internal.nk_hook_gate.cli_dispatch import _collect_proj_root_candidates, _resolve_cabina_cand_dir
    from _internal.nk_hook_gate.path_safety import _is_cabina_workspace_root

    if _is_cabina_workspace_root(proj_root):
        return True
    env_root = os.environ.get("NK_PROJECT_ROOT", "").strip()
    if env_root and _resolve_cabina_cand_dir(env_root) is not None:
        return True
    return isinstance(payload, dict) and any(_resolve_cabina_cand_dir(c) is not None for c in _collect_proj_root_candidates(payload))


def _handle_stop_evidence_cli(args: Any, conv_id: str, payload: Dict[str, Any], stdin_parse_error: bool) -> int:
    """Gestisce il sottocomando stop-evidence fail-closed valutando _CERT_RE prima di check_evidence."""
    from _internal.nk_hook_gate.constants import _CERT_RE, _strip_markdown_code_spans
    from _internal.nk_hook_gate.integrity_and_fasttrack import _extract_last_planner_message

    proj_root, hooks_dir = _resolve_proj_root_path(args.project_root, payload), _get_hooks_temp_dir()
    is_cab = _is_cabina_stop_context(proj_root, payload)
    retry_file, q_cont_file = hooks_dir / f"stop_retry_{conv_id}.json", hooks_dir / f"queue_cont_{conv_id}.json"
    if stdin_parse_error:
        return _emit_stop_warn_or_retry(args, retry_file, "malformed", "[RULE-EVIDENCE] Malformed JSON payload on Stop hook (fail-closed).", _read_json_safe, _write_json_atomic_safe, _is_path_reparse_point, _log_shadow_decision, conv_id)
    term_reason, cont_active, fully_idle = _extract_stop_flags(payload)
    if _is_terminal_stop(term_reason, cont_active):
        return _allow_terminal_stop(args, retry_file, q_cont_file, _is_path_reparse_point)
    tp_path, msg = _prepare_stop_tp_msg(payload, conv_id, _WORKSPACE_ROOT, _SCRIPT_DIR, _is_path_reparse_point, _extract_last_planner_message)
    if _CERT_RE.search(_strip_markdown_code_spans(msg)):
        if (cert_out := _handle_cert_stop_gate(args, tp_path, msg, conv_id, payload, proj_root, hooks_dir, retry_file, q_cont_file, _read_json_safe, _write_json_atomic_safe, _is_path_reparse_point, _log_shadow_decision, _extract_last_planner_message, is_cabina=is_cab)) is not None:
            return cert_out[0]
    _unlink_retry_file_safe(retry_file, _is_path_reparse_point)
    if _can_continue_stop_queue(is_cab, args, term_reason):
        if (q_res := _eval_autonomous_queue_continuation(proj_root, conv_id, hooks_dir, _read_json_safe)) is not None:
            return _emit_queue_continuation_or_allow(args, q_cont_file, q_res[0], q_res[1], _read_json_safe, _write_json_atomic_safe, _is_path_reparse_point)
    _unlink_retry_file_safe(q_cont_file, _is_path_reparse_point)
    if _can_spawn_stop_idle(is_cab, args, term_reason, fully_idle, cont_active):
        _flush_deferred_z2_idle(proj_root, conv_id)
        _maybe_spawn_stop_idle_checkpoint(conv_id, proj_root, tp_path, payload)
    print(json.dumps({"decision": "allow"}, ensure_ascii=True) if args.native_contract else "{}")
    return 0
