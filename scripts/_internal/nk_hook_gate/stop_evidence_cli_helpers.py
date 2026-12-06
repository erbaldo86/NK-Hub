"""Helper per soglie Z3, coda autonoma S-OMEGA e parsing flag Stop hook."""

from __future__ import annotations

import json
import os
import sys
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from _internal.nk_hook_gate.core_env import _WORKSPACE_ROOT

if TYPE_CHECKING:
    from pathlib import Path
else:
    Path = Any

_MAX_QUEUE_STALLS = 2
_Z3_FALLBACK_TOKENS = 480_000
_Z3_FALLBACK_STEPS = 250
_VEL_FALLBACK_DELTA = 35_000
_VEL_FALLBACK_CUR = 220_000
_VEL_FALLBACK_STEPS = 120


def _sec_attr(name: str, default: Any) -> Any:
    """Risolve dinamicamente un attributo sul modulo stop_evidence_cli senza import circolare."""
    mod = sys.modules.get(f"{__package__}.stop_evidence_cli")
    return getattr(mod, name, default) if mod is not None else default


def _unlink_retry_file_safe(retry_file: Path, reparse_fn: Any) -> bool:
    if retry_file.exists() and not reparse_fn(retry_file.parent) and not reparse_fn(retry_file):
        try:
            retry_file.unlink(missing_ok=True)
            return True
        except OSError:
            return False
    return False


def _read_queue_via_module(proj_root: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    try:
        from _internal.nk_common.autonomous_queue import read_queue_state
    except ImportError:
        return None
    try:
        q_res = read_queue_state(proj_root, conv_id)
        return q_res if isinstance(q_res, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _pick_acs_profile_block(cfg: Dict[str, Any]) -> Dict[str, Any]:
    prof = os.environ.get("NK_MODEL_PROFILE", "generation").strip().lower() or "generation"
    merged: Dict[str, Any] = dict(cfg["autonomous_context_shield"]) if isinstance(cfg.get("autonomous_context_shield"), dict) else {}
    profiles = cfg.get("profiles")
    if isinstance(profiles, dict):
        prof_entry = profiles.get(prof)
        if not isinstance(prof_entry, dict) and prof in ("generation", "carbon"):
            prof_entry = profiles.get("carbon" if prof == "generation" else "generation")
        if isinstance(prof_entry, dict) and isinstance(prof_entry.get("autonomous_context_shield"), dict):
            merged.update(prof_entry["autonomous_context_shield"])
    return merged


def _pos_int(val: Any, default: int) -> int:
    return val if isinstance(val, int) and not isinstance(val, bool) and val >= 1 else default


def _resolve_z3_profile_thresholds(proj_root: Optional[Path] = None) -> Tuple[int, int, int, int, int]:
    """Carica le soglie Z3 + velocity reali per profilo da saturation_thresholds.json."""
    try:
        from _internal.nk_common.thresholds import load_saturation_thresholds

        ws_root = _sec_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT)
        cfg = load_saturation_thresholds(workspace_root=proj_root or ws_root)
        acs = _pick_acs_profile_block(cfg) if isinstance(cfg, dict) else {}
        if acs:
            return (
                _pos_int(acs.get("z3_tokens"), _Z3_FALLBACK_TOKENS),
                _pos_int(acs.get("z3_steps"), _Z3_FALLBACK_STEPS),
                _pos_int(acs.get("velocity_jump"), _VEL_FALLBACK_DELTA),
                _pos_int(acs.get("velocity_floor"), _VEL_FALLBACK_CUR),
                _pos_int(acs.get("velocity_step_floor"), _VEL_FALLBACK_STEPS),
            )
    except (ImportError, OSError, ValueError, TypeError):
        pass
    return _Z3_FALLBACK_TOKENS, _Z3_FALLBACK_STEPS, _VEL_FALLBACK_DELTA, _VEL_FALLBACK_CUR, _VEL_FALLBACK_STEPS


def _nonneg_int(val: Any) -> int:
    return val if isinstance(val, int) and not isinstance(val, bool) and val > 0 else 0


def _fg_metrics_hit_z3(fg: Dict[str, Any], proj_root: Optional[Path]) -> bool:
    z3_tokens, z3_steps, vel_delta, vel_cur, vel_steps = _resolve_z3_profile_thresholds(proj_root)
    tok_i, st_i, vel_i = _nonneg_int(fg.get("last_actual_tokens")), _nonneg_int(fg.get("steps")), _nonneg_int(fg.get("last_velocity_delta"))
    return tok_i >= z3_tokens or st_i >= z3_steps or (vel_i >= vel_delta and (tok_i >= vel_cur or st_i >= vel_steps))


def _is_fastguard_z3_active(hooks_dir: Path, conv_id: str, read_fn: Any, proj_root: Optional[Path] = None) -> bool:
    """Verifica da fastguard_<cid>.json se la sessione e in saturazione Z3 (allineata a evaluator.py)."""
    fg = read_fn(hooks_dir / f"fastguard_{conv_id}.json")
    if not isinstance(fg, dict):
        return False
    if fg.get("is_z3") is True:
        return True
    ep = fg.get("compaction_epoch", 0)
    if isinstance(ep, int) and not isinstance(ep, bool) and ep >= 0 and ep in (fg.get("z3_pre_epoch", -1), fg.get("z3_post_epoch", -1)):
        return True
    return _fg_metrics_hit_z3(fg, proj_root)


def _is_compact_pause_active(proj_root: Path, conv_id: str, hooks_dir: Path, read_fn: Any) -> bool:
    """Restituisce True se la sessione e in Z3 o se la coda autonoma e in PAUSED_COMPACT."""
    if _is_fastguard_z3_active(hooks_dir, conv_id, read_fn, proj_root):
        return True
    if conv_id.startswith("default_"):
        return False
    q_state = _read_queue_via_module(proj_root, conv_id)
    return isinstance(q_state, dict) and str(q_state.get("status") or "").strip().upper() == "PAUSED_COMPACT"


def _has_valid_session_grant(proj_root: Path, conv_id: str) -> bool:
    try:
        from _internal.nk_common.session_grant_store import verify_session_grant

        res = verify_session_grant(proj_root, conv_id)
    except (ImportError, OSError, ValueError, TimeoutError):
        return False
    return isinstance(res, dict) and bool(res.get("valid")) and int(res.get("remaining_promotions", 0)) > 0


def _eval_autonomous_queue_continuation(
    proj_root: Path, conv_id: str, hooks_dir: Path, read_fn: Any,
) -> Optional[Tuple[str, Dict[str, Any]]]:
    if conv_id.startswith("default_"):
        return None
    q_state = _read_queue_via_module(proj_root, conv_id)
    if not isinstance(q_state, dict):
        return None
    q_status = str(q_state.get("status") or "").strip().upper()
    pending = q_state.get("pending_lanes")
    has_pending = isinstance(pending, list) and len(pending) > 0
    if q_status != "RUNNING" or not has_pending:
        return None
    if not _has_valid_session_grant(proj_root, conv_id) or _is_fastguard_z3_active(hooks_dir, conv_id, read_fn, proj_root):
        return None
    wave = str(q_state.get("active_wave") or "S-OMEGA").strip() or "S-OMEGA"
    msg = f"[S-OMEGA-QUEUE] Wave {wave} active (status={q_status}, pending_lanes={len(pending)}); continue."
    return msg, q_state


def _queue_progress_signature(q_state: Dict[str, Any]) -> str:
    payload = {
        "pending": q_state.get("pending_lanes") or [],
        "completed": q_state.get("completed_lanes") or [],
        "failed": q_state.get("failed_lanes") or [],
        "used": int(q_state.get("used_promotions", 0)),
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=True)


def _emit_queue_continuation_or_allow(
    args: Any, q_cont_file: Path, q_reason: str, q_state: Dict[str, Any],
    read_fn: Any, write_fn: Any, reparse_fn: Any,
) -> int:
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


def _flush_deferred_z2_idle(proj_root: Path, conv_id: str) -> None:
    try:
        from _internal.nk_common.autonomous_queue import flush_deferred_z2

        flush_deferred_z2(proj_root, conv_id=conv_id)
    except (ImportError, OSError, ValueError, TypeError) as exc:
        sys.stderr.write(f"[STOP-DEFERRED-Z2-WARN] {exc}\n")


def _parse_stop_bool(raw: Any, *, default: bool) -> bool:
    """Converte un flag booleano Stop hook gestendo stringhe false/0/no/vuote senza falsi positivi."""
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no", ""):
            return False
        return default
    if isinstance(raw, int):
        return raw != 0
    return default


def _extract_stop_flags(payload: Dict[str, Any]) -> Tuple[str, bool, bool]:
    raw_term = payload.get("terminationReason") if "terminationReason" in payload else payload.get("termination_reason", "NO_TOOL_CALL")
    term_reason = str(raw_term or "NO_TOOL_CALL").strip().upper() or "NO_TOOL_CALL"
    raw_cont = payload.get("continuationActive") if "continuationActive" in payload else payload.get("continuation_active", False)
    cont_active = raw_cont is True
    raw_idle = payload.get("fullyIdle") if "fullyIdle" in payload else payload.get("fully_idle", True)
    fully_idle = _parse_stop_bool(raw_idle, default=True)
    return term_reason, cont_active, fully_idle


def _is_terminal_stop(term_reason: str, cont_active: bool) -> bool:
    return cont_active or term_reason in ("ERROR", "USER_CANCELED", "INJECTED_RESPONSE") or term_reason.startswith(("MAX_", "TERMINAL_"))
