"""Handler CLI stop-evidence fail-closed con retry cap (EX-14) e gate coda autonoma."""

from __future__ import annotations

import json
import os
import sys
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from _internal.nk_hook_gate.cli_dispatch import _match_candidate_hub_root, _resolve_proj_root_path  # noqa: F401
from _internal.nk_hook_gate.core_env import _WORKSPACE_ROOT

if TYPE_CHECKING:
    import argparse
    from pathlib import Path
else:
    from types import SimpleNamespace

    argparse = SimpleNamespace(Namespace=Any)
    Path = Any

_MAX_STOP_RETRIES = 3
_MAX_QUEUE_STALLS = 2
_Z3_FALLBACK_TOKENS = 480_000
_Z3_FALLBACK_STEPS = 250
_VEL_FALLBACK_DELTA = 35_000
_VEL_FALLBACK_CUR = 220_000
_VEL_FALLBACK_STEPS = 120


def _unlink_retry_file_safe(retry_file: Path, reparse_fn: Any) -> bool:
    if retry_file.exists() and not reparse_fn(retry_file.parent) and not reparse_fn(retry_file):
        try:
            retry_file.unlink(missing_ok=True)
            return True
        except OSError:
            return False
    return False


def _emit_stop_warn_or_retry(
    args: Any, retry_file: Path, msg_hash: str, warn_msg: str, read_fn: Any, write_fn: Any, reparse_fn: Any, shadow_fn: Any, conv_id: str,
) -> int:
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
            capped = f"{warn_msg} [stop_retry cap={_MAX_STOP_RETRIES} reached]"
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


def _locate_tp_if_missing(ntt_mod: Any, tp_path: Optional[Path], conv_id: str, is_reparse_fn: Any) -> Optional[Path]:
    from pathlib import Path

    if tp_path is not None or conv_id.startswith("default_"):
        return tp_path
    loc_res, loc_code = ntt_mod.locate_transcript(None, conv_id)
    if loc_code != 0 or not loc_res.get("transcript_path"):
        return None
    cand_tp = Path(str(loc_res["transcript_path"]))
    return cand_tp if (cand_tp.is_file() and not is_reparse_fn(cand_tp)) else None


def _verify_stop_evidence(
    tp_path: Optional[Path], msg: str, conv_id: str, payload: Dict[str, Any], proj_root: Path, is_reparse_fn: Any, extract_msg_fn: Any,
) -> Tuple[bool, Optional[Path], str]:
    """Verifica evidenze CLI o MCP HMAC in fail-closed (nessun bypass su tp_path None)."""
    has_vez_key = "verifiedExitZero" in payload or "verified_exit_zero" in payload
    raw_vez = payload.get("verifiedExitZero") if "verifiedExitZero" in payload else payload.get("verified_exit_zero")
    if has_vez_key and raw_vez is not True:
        return False, tp_path, msg
    try:
        import nk_transcript_tools as _ntt

        tp_path = _locate_tp_if_missing(_ntt, tp_path, conv_id, is_reparse_fn)
        if tp_path is None or not tp_path.is_file():
            return False, tp_path, msg
        eff_msg = msg or extract_msg_fn(tp_path)
        try:
            ev_res, _ = _ntt.check_evidence(tp_path, eff_msg, repo_root=proj_root)
        except TypeError:
            ev_res, _ = _ntt.check_evidence(tp_path, eff_msg)
        return bool(ev_res.get("passed")) and bool(ev_res.get("verified_exit_zero")), tp_path, eff_msg
    except (ImportError, OSError, ValueError, RuntimeError):
        return False, tp_path, msg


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

        cfg = load_saturation_thresholds(workspace_root=proj_root or _WORKSPACE_ROOT)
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


def _resolve_z3_thresholds(proj_root: Optional[Path] = None) -> Tuple[int, int]:
    """Carica le soglie Z3 reali da saturation_thresholds.json con fallback sicuro."""
    z3_tok, z3_st, _, _, _ = _resolve_z3_profile_thresholds(proj_root)
    return z3_tok, z3_st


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


def _should_continue_autonomous_queue(
    proj_root: Path, conv_id: str, hooks_dir: Path, read_fn: Any, reparse_fn: Any,
) -> Optional[str]:
    """Restituisce motivo continue solo se coda RUNNING con pending_lanes, grant valido e Z3 inattivo."""
    _ = reparse_fn
    res = _eval_autonomous_queue_continuation(proj_root, conv_id, hooks_dir, read_fn)
    return res[0] if res is not None else None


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
        max_waves = max(1, int(q_state.get("max_promotions", 20)))
    except (TypeError, ValueError):
        max_waves = 20
    qdata = read_fn(q_cont_file)
    try:
        prev_waves = int(qdata.get("waves", 0)) if isinstance(qdata, dict) else 0
        prev_stalls = int(qdata.get("stalls", 0)) if isinstance(qdata, dict) else 0
    except (TypeError, ValueError):
        prev_waves, prev_stalls = 0, 0
    prog_sig = _queue_progress_signature(q_state)
    last_sig = str(qdata.get("progress_sig") or "") if isinstance(qdata, dict) else ""
    next_stalls = (prev_stalls + 1) if last_sig == prog_sig else 0
    if prev_waves >= max_waves or next_stalls > _MAX_QUEUE_STALLS:
        _unlink_retry_file_safe(q_cont_file, reparse_fn)
        cap_tag = f"queue_stall cap={_MAX_QUEUE_STALLS} reached" if next_stalls > _MAX_QUEUE_STALLS else f"queue_wave cap={max_waves} reached"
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


def _resolve_stop_msg_and_tp(
    tp_path: Optional[Path], msg: str, conv_id: str, is_reparse_fn: Any, extract_msg_fn: Any,
) -> Tuple[Optional[Path], str]:
    if msg:
        return tp_path, msg
    if tp_path is None and not conv_id.startswith("default_"):
        try:
            import nk_transcript_tools as _ntt

            tp_path = _locate_tp_if_missing(_ntt, tp_path, conv_id, is_reparse_fn)
        except (ImportError, OSError, ValueError, RuntimeError):
            tp_path = None
    if tp_path is not None and tp_path.is_file():
        msg = extract_msg_fn(tp_path)
    return tp_path, msg


def _handle_stop_evidence_cli(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any], stdin_parse_error: bool) -> int:
    """Gestisce il sottocomando stop-evidence fail-closed valutando _CERT_RE prima di check_evidence."""
    import hashlib
    from pathlib import Path

    from _internal.nk_hook_gate.constants import _CERT_RE, _SCRIPT_DIR, _WORKSPACE_ROOT as _WS_PATH, _strip_markdown_code_spans
    from _internal.nk_hook_gate.integrity_and_fasttrack import _extract_last_planner_message
    from _internal.nk_hook_gate.json_io import _get_hooks_temp_dir, _is_path_reparse_point, _log_shadow_decision, _read_json_safe, _write_json_atomic_safe
    from _internal.nk_hook_gate.stop_evidence import _maybe_spawn_stop_idle_checkpoint

    proj_root, hooks_dir = _resolve_proj_root_path(args.project_root, payload), _get_hooks_temp_dir()
    retry_file, q_cont_file = hooks_dir / f"stop_retry_{conv_id}.json", hooks_dir / f"queue_cont_{conv_id}.json"
    if stdin_parse_error:
        return _emit_stop_warn_or_retry(args, retry_file, "malformed", "[RULE-EVIDENCE] Malformed JSON payload on Stop hook (fail-closed).", _read_json_safe, _write_json_atomic_safe, _is_path_reparse_point, _log_shadow_decision, conv_id)

    raw_term = payload.get("terminationReason") if "terminationReason" in payload else payload.get("termination_reason", "NO_TOOL_CALL")
    term_reason = str(raw_term or "NO_TOOL_CALL").strip().upper() or "NO_TOOL_CALL"
    cont_active = bool(payload.get("continuationActive") if "continuationActive" in payload else payload.get("continuation_active", False))
    fully_idle = bool(payload.get("fullyIdle") if "fullyIdle" in payload else payload.get("fully_idle", True))
    if cont_active or term_reason in ("ERROR", "USER_CANCELED", "INJECTED_RESPONSE") or term_reason.startswith(("MAX_", "TERMINAL_")):
        _unlink_retry_file_safe(retry_file, _is_path_reparse_point)
        _unlink_retry_file_safe(q_cont_file, _is_path_reparse_point)
        print(json.dumps({"decision": "allow"}, ensure_ascii=True) if args.native_contract else "{}")
        return 0

    msg = str(payload.get("content") or payload.get("message") or payload.get("response") or payload.get("last_assistant_message") or payload.get("lastAssistantMessage") or "")
    tp_raw = payload.get("transcriptPath") or payload.get("transcript_path")
    tp_path: Optional[Path] = Path(str(tp_raw)) if tp_raw and Path(str(tp_raw)).is_file() and not _is_path_reparse_point(Path(str(tp_raw))) else None
    for p_cand in (_WS_PATH / "scripts", _SCRIPT_DIR):
        if p_cand.exists() and str(p_cand) not in sys.path:
            sys.path.insert(0, str(p_cand))

    tp_path, msg = _resolve_stop_msg_and_tp(tp_path, msg, conv_id, _is_path_reparse_point, _extract_last_planner_message)
    if _CERT_RE.search(_strip_markdown_code_spans(msg)):
        verified_ok, tp_path, msg = _verify_stop_evidence(tp_path, msg, conv_id, payload, proj_root, _is_path_reparse_point, _extract_last_planner_message)
        if not verified_ok:
            msg_hash = hashlib.sha256(msg.encode("utf-8")).hexdigest()
            return _emit_stop_warn_or_retry(args, retry_file, msg_hash, "[RULE-EVIDENCE] Unverified PASS/CONVERGED_OPTIMAL claim detected.", _read_json_safe, _write_json_atomic_safe, _is_path_reparse_point, _log_shadow_decision, conv_id)

    _unlink_retry_file_safe(retry_file, _is_path_reparse_point)
    if args.enforce_stop and not args.shadow and term_reason == "NO_TOOL_CALL":
        if (q_res := _eval_autonomous_queue_continuation(proj_root, conv_id, hooks_dir, _read_json_safe)) is not None:
            return _emit_queue_continuation_or_allow(args, q_cont_file, q_res[0], q_res[1], _read_json_safe, _write_json_atomic_safe, _is_path_reparse_point)

    _unlink_retry_file_safe(q_cont_file, _is_path_reparse_point)
    if term_reason == "NO_TOOL_CALL" and fully_idle and not cont_active and not args.shadow:
        _flush_deferred_z2_idle(proj_root, conv_id)
        _maybe_spawn_stop_idle_checkpoint(conv_id, proj_root, tp_path, payload)
    print(json.dumps({"decision": "allow"}, ensure_ascii=True) if args.native_contract else "{}")
    return 0
