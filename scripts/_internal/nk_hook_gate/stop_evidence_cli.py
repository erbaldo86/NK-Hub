"""Handler CLI stop-evidence fail-closed con retry cap (EX-14) e gate coda autonoma."""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from _internal.nk_hook_gate.cli_dispatch import _match_candidate_hub_root, _resolve_proj_root_path  # noqa: F401
from _internal.nk_hook_gate.core_env import _WORKSPACE_ROOT  # noqa: F401
from _internal.nk_hook_gate.stop_evidence_cli_helpers import (  # noqa: F401
    _MAX_QUEUE_STALLS,
    _VEL_FALLBACK_CUR,
    _VEL_FALLBACK_DELTA,
    _VEL_FALLBACK_STEPS,
    _Z3_FALLBACK_STEPS,
    _Z3_FALLBACK_TOKENS,
    _emit_queue_continuation_or_allow,
    _eval_autonomous_queue_continuation,
    _extract_stop_flags,
    _fg_metrics_hit_z3,
    _flush_deferred_z2_idle,
    _has_valid_session_grant,
    _is_compact_pause_active,
    _is_fastguard_z3_active,
    _is_terminal_stop,
    _nonneg_int,
    _parse_stop_bool,
    _pick_acs_profile_block,
    _pos_int,
    _queue_progress_signature,
    _read_queue_via_module,
    _resolve_z3_profile_thresholds,
    _unlink_retry_file_safe,
)

if TYPE_CHECKING:
    import argparse
    from pathlib import Path
else:
    from types import SimpleNamespace

    argparse = SimpleNamespace(Namespace=Any)
    Path = Any

_MAX_STOP_RETRIES = 3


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


def _unlink_stop_latches(retry_file: Path, q_cont_file: Path, reparse_fn: Any) -> bool:
    unlinked_retry = _unlink_retry_file_safe(retry_file, reparse_fn)
    unlinked_queue = _unlink_retry_file_safe(q_cont_file, reparse_fn)
    return unlinked_retry or unlinked_queue


def _allow_terminal_stop(args: Any, retry_file: Path, q_cont_file: Path, reparse_fn: Any) -> int:
    _unlink_stop_latches(retry_file, q_cont_file, reparse_fn)
    print(json.dumps({"decision": "allow"}, ensure_ascii=True) if args.native_contract else "{}")
    return 0


def _allow_stop_on_compact_pause(args: Any, retry_file: Path, q_cont_file: Path, reparse_fn: Any) -> int:
    _unlink_stop_latches(retry_file, q_cont_file, reparse_fn)
    msg = "[S-OMEGA-COMPACT-PAUSE] Stop consentito in saturazione Z3 / PAUSED_COMPACT per /compact."
    out_obj = {"decision": "allow", "reason": msg} if args.native_contract else {"ephemeralMessage": msg}
    print(json.dumps(out_obj, ensure_ascii=True))
    return 0


def _handle_cert_stop_gate(
    args: Any, tp_path: Optional[Path], msg: str, conv_id: str, payload: Dict[str, Any],
    proj_root: Path, hooks_dir: Path, retry_file: Path, q_cont_file: Path,
    read_fn: Any, write_fn: Any, reparse_fn: Any, shadow_fn: Any, extract_msg_fn: Any,
) -> Optional[Tuple[int, Optional[Path]]]:
    import hashlib

    verified_ok, tp_path, msg = _verify_stop_evidence(tp_path, msg, conv_id, payload, proj_root, reparse_fn, extract_msg_fn)
    if verified_ok:
        return None
    if _is_compact_pause_active(proj_root, conv_id, hooks_dir, read_fn):
        return _allow_stop_on_compact_pause(args, retry_file, q_cont_file, reparse_fn), tp_path
    msg_hash = hashlib.sha256(msg.encode("utf-8")).hexdigest()
    rc = _emit_stop_warn_or_retry(args, retry_file, msg_hash, "[RULE-EVIDENCE] Unverified PASS/CONVERGED_OPTIMAL claim detected.", read_fn, write_fn, reparse_fn, shadow_fn, conv_id)
    return rc, tp_path


def _prepare_stop_tp_msg(
    payload: Dict[str, Any], conv_id: str, ws_path: Path, script_dir: Path, reparse_fn: Any, extract_msg_fn: Any,
) -> Tuple[Optional[Path], str]:
    from pathlib import Path

    msg = str(payload.get("content") or payload.get("message") or payload.get("response") or payload.get("last_assistant_message") or payload.get("lastAssistantMessage") or "")
    tp_raw = payload.get("transcriptPath") or payload.get("transcript_path")
    tp_path: Optional[Path] = Path(str(tp_raw)) if tp_raw and Path(str(tp_raw)).is_file() and not reparse_fn(Path(str(tp_raw))) else None
    for p_cand in (ws_path / "scripts", script_dir):
        if p_cand.exists() and str(p_cand) not in sys.path:
            sys.path.insert(0, str(p_cand))
    return _resolve_stop_msg_and_tp(tp_path, msg, conv_id, reparse_fn, extract_msg_fn)


def _handle_stop_evidence_cli(args: argparse.Namespace, conv_id: str, payload: Dict[str, Any], stdin_parse_error: bool) -> int:
    """Gestisce il sottocomando stop-evidence fail-closed valutando _CERT_RE prima di check_evidence."""
    from _internal.nk_hook_gate.constants import _CERT_RE, _SCRIPT_DIR, _WORKSPACE_ROOT as _WS_PATH, _strip_markdown_code_spans
    from _internal.nk_hook_gate.integrity_and_fasttrack import _extract_last_planner_message
    from _internal.nk_hook_gate.json_io import _get_hooks_temp_dir, _is_path_reparse_point, _log_shadow_decision, _read_json_safe, _write_json_atomic_safe
    from _internal.nk_hook_gate.stop_evidence import _maybe_spawn_stop_idle_checkpoint

    proj_root, hooks_dir = _resolve_proj_root_path(args.project_root, payload), _get_hooks_temp_dir()
    retry_file, q_cont_file = hooks_dir / f"stop_retry_{conv_id}.json", hooks_dir / f"queue_cont_{conv_id}.json"
    if stdin_parse_error:
        return _emit_stop_warn_or_retry(args, retry_file, "malformed", "[RULE-EVIDENCE] Malformed JSON payload on Stop hook (fail-closed).", _read_json_safe, _write_json_atomic_safe, _is_path_reparse_point, _log_shadow_decision, conv_id)
    term_reason, cont_active, fully_idle = _extract_stop_flags(payload)
    if _is_terminal_stop(term_reason, cont_active):
        return _allow_terminal_stop(args, retry_file, q_cont_file, _is_path_reparse_point)
    tp_path, msg = _prepare_stop_tp_msg(payload, conv_id, _WS_PATH, _SCRIPT_DIR, _is_path_reparse_point, _extract_last_planner_message)
    if _CERT_RE.search(_strip_markdown_code_spans(msg)):
        if (cert_out := _handle_cert_stop_gate(args, tp_path, msg, conv_id, payload, proj_root, hooks_dir, retry_file, q_cont_file, _read_json_safe, _write_json_atomic_safe, _is_path_reparse_point, _log_shadow_decision, _extract_last_planner_message)) is not None:
            return cert_out[0]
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
