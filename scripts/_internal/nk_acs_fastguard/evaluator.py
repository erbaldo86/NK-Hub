"""Valutatore Z1/Z2/Z3 e loop principale nk_acs_fastguard (pure stdlib)."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_acs_fastguard.compaction import _advance_cursor, _is_subagent_transcript
from _internal.nk_acs_fastguard.constants import _fg_attr, _read_stdin_safe, _reconfigure_streams, _warn_stderr
from _internal.nk_acs_fastguard.evaluator_helpers import (  # noqa: F401
    _EXTRA_L0_STR_KEYS, _THRESH_REL_CANDS, _build_z3_user_md, _compute_zone_flags,
    _eval_fallback_preinvocation, _evaluate_fallback_no_transcript, _find_first_threshold_stat,
    _format_hook_output, _has_same_epoch_z3_latch, _hydrate_extra_state, _init_fg_state_for_eval,
    _load_cfg_for_payload, _load_thresholds_with_disk_cache, _parse_fastguard_args,
    _safe_persist_state, _save_thresholds_disk_cache, _update_velocity_delta,
    _warm_thresholds_disk_cache,
)
from _internal.nk_acs_fastguard.state_rmw import (
    _acquire_fastguard_mutex, _candidate_roots, _get_hooks_temp_dir, _release_fastguard_mutex,
    _resolve_conv_id, _resolve_eff_root, _resolve_explicit_conv_id, _resolve_transcript_path,
    is_fastguard_mutex_acquired,  # noqa: F401
)

_Z2_EXPORTS = frozenset(("_check_l0_gate_one_shot", "_has_active_wal", "_is_batch_mutex_busy", "_is_l0_exempt_fast", "_maybe_spawn_z2", "_read_anchor_meta", "_strip_xml_wrapper_fast", "maybe_pause_queue_for_compact", "maybe_resume_queue_and_lanes_on_compact"))
_Z2_MOD: Any = None


def _z2_fn(name: str) -> Any:
    global _Z2_MOD
    if _Z2_MOD is None:
        from _internal.nk_acs_fastguard import z2_and_l0 as _z2
        _Z2_MOD = _z2
    return getattr(_Z2_MOD, name)


def __getattr__(name: str) -> Any:
    if name in _Z2_EXPORTS:
        return _z2_fn(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _build_l0_gate_kwargs(l0_fn: Any, roots: List[str], last_prompt: Optional[str]) -> Dict[str, Any]:
    code = getattr(l0_fn, "__code__", None)
    total = getattr(code, "co_argcount", 0) + getattr(code, "co_kwonlyargcount", 0)
    varnames = getattr(code, "co_varnames", ())[:total]
    has_kw = code is None or bool(getattr(code, "co_flags", 0) & 0x08)
    kw: Dict[str, Any] = {}
    if has_kw or "root" in varnames:
        kw["root"] = roots[0] if roots else None
    if last_prompt is not None and (has_kw or "last_prompt" in varnames):
        kw["last_prompt"] = last_prompt
    return kw


def _invoke_l0_gate(
    tp_path: str, conv_id: str, hooks_dir: Optional[str], state: Dict[str, Any],
    epoch: int, roots: List[str], *, last_prompt: Optional[str] = None,
) -> Optional[str]:
    """Invoca _check_l0_gate_one_shot passando root e last_prompt con compatibilita stub."""
    l0_fn = _z2_fn("_check_l0_gate_one_shot")
    return l0_fn(tp_path, conv_id, hooks_dir, state, epoch, **_build_l0_gate_kwargs(l0_fn, roots, last_prompt))


def _get_spawn_z2_fn() -> Any:
    return _fg_attr("_maybe_spawn_z2", None) or _z2_fn("_maybe_spawn_z2")


def _spawn_z2_cfg(roots: List[str], tp_path: str, conv_id: str, payload: Dict[str, Any], state: Dict[str, Any], cfg: Dict[str, Any]) -> None:
    _get_spawn_z2_fn()(roots, tp_path, conv_id, payload, state, cooldown_s=float(cfg["cooldown_s"]))


def _read_last_prompt_safe(tp_path: str) -> str:
    try:
        return str(_z2_fn("_l0_mod")()._read_last_user_prompt(tp_path) or "")
    except (AttributeError, ImportError, OSError, ValueError, TypeError):
        return ""


def _maybe_pause_compact_z3(roots: List[str], conv_id: str, state: Dict[str, Any], epoch: int) -> None:
    try:
        if _z2_fn("maybe_pause_queue_for_compact")(roots, conv_id, reason="z3_context_saturation"):
            state["compact_pause_epoch"] = epoch
    except (AttributeError, ImportError, OSError, ValueError, TypeError, TimeoutError):
        return


def _maybe_resume_compact_pre(
    roots: List[str], conv_id: str, tp_path: str, old_epoch: int, epoch: int,
    msgs: List[str], *, last_prompt: Optional[str] = None,
) -> None:
    eff_prompt = _read_last_prompt_safe(tp_path) if last_prompt is None else last_prompt
    try:
        resumed = bool(_z2_fn("maybe_resume_queue_and_lanes_on_compact")(roots, conv_id, eff_prompt, epoch_advanced=(epoch > old_epoch)))
    except (AttributeError, ImportError, OSError, ValueError, TypeError, TimeoutError):
        return
    if resumed:
        msgs.append("[S-OMEGA-COMPACT-RESUMED] Coda autonoma ripresa da PAUSED_COMPACT dopo /compact -> procedi.")


def _maybe_resume_if_safe(
    roots: List[str], conv_id: str, tp_path: str, old_epoch: int, epoch: int,
    msgs: List[str], is_z3: bool, *, last_prompt: Optional[str] = None,
) -> None:
    if not is_z3:
        _maybe_resume_compact_pre(roots, conv_id, tp_path, old_epoch, epoch, msgs, last_prompt=last_prompt)


def _read_cached_prompt(tp_path: str, is_z3: bool) -> Optional[str]:
    return _read_last_prompt_safe(tp_path) if (tp_path and not is_z3) else None


def _handle_preinvocation_eval(
    roots: List[str], tp_path: str, conv_id: str, hooks_dir: Optional[str],
    payload: Dict[str, Any], state: Dict[str, Any], cfg: Dict[str, Any],
    flags: Tuple[bool, bool, bool], metrics: Tuple[int, int, int, int], native_contract: bool,
) -> Dict[str, Any]:
    is_z3, is_z2, is_z1 = flags
    cur_tokens, steps, old_epoch, epoch = metrics
    msgs: List[str] = []
    cached_prompt = _read_cached_prompt(tp_path, is_z3)
    if l0_msg := _invoke_l0_gate(tp_path, conv_id, hooks_dir, state, epoch, roots, last_prompt=cached_prompt):
        msgs.append(l0_msg)
    cp_off = int(state.get("checkpoint_byte_offset", 0))
    if (cp_off > 0 and cp_off != int(state.get("reanchor_emitted_offset", -1))) or (epoch > int(state.get("reanchor_emitted_epoch", 0))):
        state["reanchor_emitted_offset"], state["reanchor_emitted_epoch"] = cp_off, epoch
        msgs.append("[RULE-REHYDRATE] Compaction rilevata: leggi nk_tracking/active_context.md prima di continuare.")
    _maybe_resume_if_safe(roots, conv_id, tp_path, old_epoch, epoch, msgs, is_z3, last_prompt=cached_prompt)
    user_md: Optional[str] = None
    if is_z3:
        _spawn_z2_cfg(roots, tp_path, conv_id, payload, state, cfg)
        _maybe_pause_compact_z3(roots, conv_id, state, epoch)
        if int(state.get("z3_pre_epoch", -1)) != epoch:
            state["z3_pre_epoch"], state["z1_epoch"] = epoch, epoch
            msgs.append(f"[ACS-Z3 CRITICO] Contesto critico ({cur_tokens} token, {steps} step). Concludi il turno senza avviare task multi-file.")
            user_md = _build_z3_user_md(cur_tokens, steps)
    elif is_z2:
        state["z2_pre_epoch"] = epoch
        _spawn_z2_cfg(roots, tp_path, conv_id, payload, state, cfg)
    elif is_z1 and int(state.get("z1_epoch", -1)) != epoch:
        state["z1_epoch"] = epoch
        msgs.append(f"[ACS-Z1 SOFT-FOLDING] Contesto a {cur_tokens} token ({steps} step). Usa letture mirate, invoke_subagent e risposte compatte.")
    return _format_hook_output("\n".join(msgs), user_md, native_contract) if (msgs or user_md is not None) else {}


def _handle_postinvocation_eval(
    roots: List[str], tp_path: str, conv_id: str, payload: Dict[str, Any],
    state: Dict[str, Any], cfg: Dict[str, Any], flags: Tuple[bool, bool],
    cur_tokens: int, steps: int, epoch: int, native_contract: bool,
) -> Dict[str, Any]:
    is_z3, is_z2 = flags
    out: Dict[str, Any] = {}
    if is_z3:
        if int(state.get("z3_post_epoch", -1)) != epoch:
            state["z3_post_epoch"] = epoch
            _maybe_pause_compact_z3(roots, conv_id, state, epoch)
            out = _format_hook_output("", _build_z3_user_md(cur_tokens, steps), native_contract)
        _spawn_z2_cfg(roots, tp_path, conv_id, payload, state, cfg)
    elif is_z2:
        state["z2_pre_epoch"] = epoch
        _spawn_z2_cfg(roots, tp_path, conv_id, payload, state, cfg)
    return out


def _evaluate_transcript_event(
    roots: List[str], tp_path: str, explicit_conv_id: Optional[str], arg_conv_id: Optional[str],
    eff_root: str, event: str, native_contract: bool, payload: Dict[str, Any],
) -> int:
    cfg = _load_cfg_for_payload(roots, payload)
    conv_id = explicit_conv_id if explicit_conv_id is not None else _resolve_conv_id(arg_conv_id, payload, eff_root)
    hooks_dir = _get_hooks_temp_dir()
    state_path = os.path.join(hooks_dir, f"fastguard_{conv_id}.json") if hooks_dir is not None else None
    fg_mutex: Optional[int] = _acquire_fastguard_mutex(conv_id)
    try:
        state, state_exists, state_recovered, state_before = _init_fg_state_for_eval(state_path, cfg)
        prev_actual, old_epoch = int(state.get("prev_actual_tokens", 0)), int(state.get("compaction_epoch", 0))
        _advance_cursor(tp_path, state)
        flags, metrics, eff_prev = _compute_zone_flags(cfg, state, prev_actual, old_epoch)
        out = (
            _handle_preinvocation_eval(roots, tp_path, conv_id, hooks_dir, payload, state, cfg, flags, metrics, native_contract)
            if event == "PreInvocation"
            else _handle_postinvocation_eval(roots, tp_path, conv_id, payload, state, cfg, flags[:2], metrics[0], metrics[1], metrics[3], native_contract)
        )
        _update_velocity_delta(state, metrics[0], eff_prev)
        if not state_exists or state_recovered or state != state_before:
            _safe_persist_state(state_path, state, fg_mutex)
        print(json.dumps(out, ensure_ascii=True))
    except Exception as exc:
        _warn_stderr("main_unexpected_error", f"event={event} reason={exc}")
        print("{}")
    finally:
        _release_fastguard_mutex(fg_mutex)
    return 0


def _read_stdin_payload() -> Tuple[Dict[str, Any], bool]:
    payload: Dict[str, Any] = {}
    try:
        if cleaned_stdin := _read_stdin_safe().lstrip("\ufeff").strip():
            loaded = json.loads(cleaned_stdin)
            if isinstance(loaded, dict):
                payload = loaded
        return payload, True
    except Exception as exc:
        _warn_stderr("stdin_parse_failed", f"reason={exc}")
        print("{}")
        return payload, False


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point rapido della guardia ACS PreInvocation e PostInvocation."""
    _reconfigure_streams()
    arg_event, native_contract, arg_conv_id, arg_transcript, arg_project_root = _parse_fastguard_args(argv)
    payload, ok_stdin = _read_stdin_payload()
    if not ok_stdin:
        return 0
    event = arg_event or str(payload.get("hookEventName") or payload.get("hook_event_name") or "PreInvocation")
    if event not in ("PreInvocation", "PostInvocation"):
        print("{}")
        return 0
    explicit_conv_id = _fg_attr("_resolve_explicit_conv_id", _resolve_explicit_conv_id)(arg_conv_id, payload)
    tp_path = _resolve_transcript_path(arg_transcript, payload, explicit_conv_id)
    eff_root = _resolve_eff_root(payload, arg_project_root)
    roots = _candidate_roots(eff_root)
    if tp_path is None:
        return _evaluate_fallback_no_transcript(roots, explicit_conv_id, event, native_contract, payload=payload)
    if _is_subagent_transcript(tp_path):
        print("{}")
        return 0
    return _evaluate_transcript_event(roots, tp_path, explicit_conv_id, arg_conv_id, eff_root, event, native_contract, payload)
