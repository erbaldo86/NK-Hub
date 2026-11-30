"""Valutatore Z1/Z2/Z3 e loop principale nk_acs_fastguard (pure stdlib)."""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_acs_fastguard.compaction import _advance_cursor, _is_subagent_transcript
from _internal.nk_acs_fastguard.constants import (
    _ACS_PARSED_JSON_CACHE, _WORKSPACE_ROOT, _Z1_STEPS, _Z2_STEPS, _Z3_STEPS, _fg_attr,
    _load_acs_thresholds, _read_stdin_safe, _reconfigure_streams, _stat_safe_file, _warn_stderr,
)
from _internal.nk_acs_fastguard.state_rmw import (
    _acquire_fastguard_mutex, _candidate_roots, _get_hooks_temp_dir, _load_state,
    _load_state_with_exists, _persist_state_or_warn, _release_fastguard_mutex, _resolve_conv_id,
    _resolve_eff_root, _resolve_explicit_conv_id, _resolve_transcript_path, _save_state_atomic,
    is_fastguard_mutex_acquired,
)

_Z2_EXPORTS = frozenset(("_check_l0_gate_one_shot", "_has_active_wal", "_is_batch_mutex_busy", "_is_l0_exempt_fast", "_maybe_spawn_z2", "_read_anchor_meta", "_strip_xml_wrapper_fast"))
_THRESH_REL_CANDS = ((".staging", "nk_genome", "configs", "saturation_thresholds.json"), ("nk_genome", "configs", "saturation_thresholds.json"))
_EXTRA_L0_STR_KEYS = ("l0_pending_confirm_sha", "last_granted_prompt_sha", "verified_l0_prompt_sha", "grant_issued_prompt_sha")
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


def _parse_fastguard_args(argv: Optional[List[str]]) -> Tuple[Optional[str], bool, Optional[str], Optional[str], Optional[str]]:
    """Parsing leggero da argv senza importare argparse/dataclasses/inspect/shutil."""
    args_list = list(sys.argv[1:] if argv is None else argv)
    event: Optional[str] = None
    native_contract, conv_id, transcript, project_root, i, n = False, None, None, None, 0, len(args_list)
    while i < n:
        tok = args_list[i]
        if tok in ("-h", "--help"):
            print("usage: nk_acs_fastguard.py [-h] [--event {PreInvocation,PostInvocation}] [--native-contract] [--conversation-id ID] [--transcript PATH] [--project-root ROOT]")
            raise SystemExit(0)
        if tok == "--native-contract":
            native_contract = True
        elif tok.startswith("--event="):
            event = tok.split("=", 1)[1]
        elif tok == "--event" and i + 1 < n:
            i += 1
            event = args_list[i]
        elif tok.startswith("--conversation-id="):
            conv_id = tok.split("=", 1)[1]
        elif tok == "--conversation-id" and i + 1 < n:
            i += 1
            conv_id = args_list[i]
        elif tok.startswith("--transcript="):
            transcript = tok.split("=", 1)[1]
        elif tok == "--transcript" and i + 1 < n:
            i += 1
            transcript = args_list[i]
        elif tok.startswith("--project-root="):
            project_root = tok.split("=", 1)[1]
        elif tok == "--project-root" and i + 1 < n:
            i += 1
            project_root = args_list[i]
        i += 1
    if event is not None and event not in ("PreInvocation", "PostInvocation"):
        raise SystemExit(2)
    return event, native_contract, conv_id, transcript, project_root


def _format_hook_output(sys_msg: str, user_markdown: Optional[str], native_contract: bool) -> Dict[str, Any]:
    meta = {"user_markdown": user_markdown} if user_markdown is not None else None
    msg_obj: Dict[str, Any] = {"systemMessage": sys_msg}
    if meta is not None:
        msg_obj["metadata"] = meta
    return {"injectSteps": [{"systemMessage": msg_obj}]} if native_contract else msg_obj


def _safe_persist_state(state_path: Optional[str], state: Dict[str, Any], fg_mutex: Optional[int]) -> None:
    if sys.platform == "win32" and fg_mutex is None and not is_fastguard_mutex_acquired():
        _warn_stderr("fastguard_mutex_skip_persist", f"path={state_path}")
        return
    _persist_state_or_warn(state_path, state)


def _eval_fallback_preinvocation(state: Dict[str, Any], fb_steps: int, fb_cfg: Dict[str, Any], epoch: int, native_contract: bool) -> Dict[str, Any]:
    """Valuta le soglie fallback z3/z2/z1 in PreInvocation senza transcript."""
    if fb_steps >= int(fb_cfg.get("z3", _Z3_STEPS)):
        if int(state.get("z3_pre_epoch", -1)) != epoch:
            state["z3_pre_epoch"], state["z1_epoch"] = epoch, epoch
            return _format_hook_output(f"[ACS-Z3 CRITICO] Soglia fallback raggiunta ({fb_steps} step senza transcript). Concludi il turno senza avviare task multi-file.", None, native_contract)
    elif fb_steps >= int(fb_cfg.get("z2", _Z2_STEPS)):
        if int(state.get("z2_pre_epoch", -1)) != epoch:
            state["z2_pre_epoch"], state["z1_epoch"] = epoch, epoch
            return _format_hook_output(f"[ACS-Z2 PRE-SATURAZIONE] Fallback a {fb_steps} step senza transcript. Esegui nk_session_handoff.py --auto-checkpoint o /compact.", None, native_contract)
    elif fb_steps >= int(fb_cfg.get("z1", _Z1_STEPS)) and int(state.get("z1_epoch", -1)) != epoch:
        state["z1_epoch"] = epoch
        return _format_hook_output(f"[ACS-Z1 SOFT-FOLDING] Fallback a {fb_steps} step senza transcript. Usa letture mirate, invoke_subagent e risposte compatte.", None, native_contract)
    return {}


def _find_first_threshold_stat(roots: List[str]) -> Tuple[Optional[str], Optional[Tuple[int, int]]]:
    ws_root = str(_fg_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT))
    for root in dict.fromkeys(r for r in (*roots, ws_root) if r):
        for rel_parts in _THRESH_REL_CANDS:
            cand = os.path.join(root, *rel_parts)
            if (st_meta := _stat_safe_file(cand)) is not None:
                return cand, st_meta
    return None, None


def _warm_thresholds_disk_cache(cache_path: Optional[str], cand: str, st_meta: Tuple[int, int]) -> bool:
    cached = _ACS_PARSED_JSON_CACHE.get(cand)
    if cached is not None and cached[0] == st_meta[0] and cached[1] == st_meta[1]:
        return True
    if cache_path is None or _stat_safe_file(cache_path) is None:
        return False
    try:
        with open(cache_path, "r", encoding="utf-8") as cf:
            entry = json.load(cf)
        if isinstance(entry, dict) and entry.get("path") == cand and entry.get("mtime_ns") == st_meta[0] and entry.get("size") == st_meta[1] and isinstance(doc := entry.get("doc"), dict):
            _ACS_PARSED_JSON_CACHE[cand] = (st_meta[0], st_meta[1], doc)
            return True
    except Exception:
        return False
    return False


def _save_thresholds_disk_cache(cache_path: Optional[str], cand: Optional[str], st_meta: Optional[Tuple[int, int]]) -> None:
    if not (cache_path and cand and st_meta):
        return
    mem = _ACS_PARSED_JSON_CACHE.get(cand)
    if mem is not None and mem[:2] == st_meta:
        _save_state_atomic(cache_path, {"path": cand, "mtime_ns": mem[0], "size": mem[1], "doc": mem[2]})


def _load_thresholds_with_disk_cache(roots: List[str], prof_hint: Optional[str]) -> Dict[str, Any]:
    hooks_dir = _get_hooks_temp_dir()
    cache_path = os.path.join(hooks_dir, "acs_thresholds_cache.json") if hooks_dir else None
    cand, st_meta = _find_first_threshold_stat(roots)
    hit = _warm_thresholds_disk_cache(cache_path, cand, st_meta) if (cand and st_meta) else False
    cfg = _load_acs_thresholds(roots, profile=prof_hint) if prof_hint is not None else _load_acs_thresholds(roots)
    if not hit:
        _save_thresholds_disk_cache(cache_path, cand, st_meta)
    return cfg


def _load_cfg_for_payload(roots: List[str], payload: Dict[str, Any]) -> Dict[str, Any]:
    """Carica le soglie ACS usando cache NVMe in %TEMP%/nk_hooks su (path, mtime_ns, size)."""
    prof_hint = str(payload.get("model_profile") or payload.get("profile") or "").strip() or None
    return _load_thresholds_with_disk_cache(roots, prof_hint)


def _hydrate_extra_state(state_path: Optional[str], state: Dict[str, Any], state_exists: bool = True, state_recovered: bool = False) -> None:
    if not state_exists or state_recovered or state_path is None or _stat_safe_file(state_path) is None:
        return
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return
    if not isinstance(raw, dict):
        return
    for key in _EXTRA_L0_STR_KEYS:
        if isinstance(val := raw.get(key), str):
            state[key] = val
    if isinstance(raw.get("is_z3"), bool):
        state["is_z3"] = raw["is_z3"]


def _evaluate_fallback_no_transcript(roots: List[str], explicit_conv_id: Optional[str], event: str, native_contract: bool, payload: Optional[Dict[str, Any]] = None) -> int:
    if explicit_conv_id is None or explicit_conv_id.startswith("default_"):
        print("{}")
        return 0
    hooks_dir = _get_hooks_temp_dir()
    state_path = os.path.join(hooks_dir, f"fastguard_{explicit_conv_id}.json") if hooks_dir is not None else None
    fg_mutex: Optional[int] = _acquire_fastguard_mutex(explicit_conv_id)
    try:
        state = _load_state(state_path)
        _hydrate_extra_state(state_path, state)
        cfg = _load_cfg_for_payload(roots, payload or {})
        if int(state.get("epoch_baseline_tokens", 0)) == 0 and cfg["epoch_baseline_tokens"] > 0:
            state["epoch_baseline_tokens"] = cfg["epoch_baseline_tokens"]
        fb_steps = int(state.get("fallback_steps", 0)) + 1
        state["fallback_steps"] = fb_steps
        out_fb = _eval_fallback_preinvocation(state, fb_steps, cfg["fallback_steps"], int(state.get("compaction_epoch", 0)), native_contract) if event == "PreInvocation" else {}
        _safe_persist_state(state_path, state, fg_mutex)
        print(json.dumps(out_fb, ensure_ascii=True))
    finally:
        _release_fastguard_mutex(fg_mutex)
    return 0


def _update_velocity_delta(state: Dict[str, Any], cur_tokens: int, prev_actual: int) -> None:
    if cur_tokens > 0:
        state["last_velocity_delta"] = max(0, cur_tokens - prev_actual) if prev_actual > 0 else 0
        state["prev_actual_tokens"] = cur_tokens
    elif prev_actual == 0 and int(state.get("last_velocity_delta", 0)) != 0:
        state["last_velocity_delta"] = 0


def _invoke_l0_gate(tp_path: str, conv_id: str, hooks_dir: Optional[str], state: Dict[str, Any], epoch: int, roots: List[str]) -> Optional[str]:
    """Invoca _check_l0_gate_one_shot passando root con compatibilita per stub a 5 argomenti."""
    l0_fn = _z2_fn("_check_l0_gate_one_shot")
    code = getattr(l0_fn, "__code__", None)
    total = getattr(code, "co_argcount", 0) + getattr(code, "co_kwonlyargcount", 0)
    if code is None or "root" in getattr(code, "co_varnames", ())[:total] or bool(getattr(code, "co_flags", 0) & 0x08):
        return l0_fn(tp_path, conv_id, hooks_dir, state, epoch, root=roots[0] if roots else None)
    return l0_fn(tp_path, conv_id, hooks_dir, state, epoch)


def _get_spawn_z2_fn() -> Any:
    return _fg_attr("_maybe_spawn_z2", None) or _z2_fn("_maybe_spawn_z2")


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point rapido della guardia ACS PreInvocation e PostInvocation."""
    _reconfigure_streams()
    arg_event, native_contract, arg_conv_id, arg_transcript, arg_project_root = _parse_fastguard_args(argv)
    payload: Dict[str, Any] = {}
    try:
        if cleaned_stdin := _read_stdin_safe().lstrip("\ufeff").strip():
            loaded = json.loads(cleaned_stdin)
            if isinstance(loaded, dict):
                payload = loaded
    except Exception as exc:
        _warn_stderr("stdin_parse_failed", f"reason={exc}")
        print("{}")
        return 0

    event = arg_event or str(payload.get("hookEventName") or payload.get("hook_event_name") or "PreInvocation")
    if event not in ("PreInvocation", "PostInvocation"):
        print("{}")
        return 0

    fg_mutex: Optional[int] = None
    try:
        explicit_conv_id = _fg_attr("_resolve_explicit_conv_id", _resolve_explicit_conv_id)(arg_conv_id, payload)
        tp_path = _resolve_transcript_path(arg_transcript, payload, explicit_conv_id)
        eff_root = _resolve_eff_root(payload, arg_project_root)
        roots = _candidate_roots(eff_root)

        if tp_path is None:
            return _evaluate_fallback_no_transcript(roots, explicit_conv_id, event, native_contract, payload=payload)
        if _is_subagent_transcript(tp_path):
            print("{}")
            return 0

        cfg = _load_cfg_for_payload(roots, payload)
        conv_id = explicit_conv_id if explicit_conv_id is not None else _resolve_conv_id(arg_conv_id, payload, eff_root)
        hooks_dir = _get_hooks_temp_dir()
        state_path = os.path.join(hooks_dir, f"fastguard_{conv_id}.json") if hooks_dir is not None else None
        fg_mutex = _acquire_fastguard_mutex(conv_id)
        state, state_exists, state_recovered = _load_state_with_exists(state_path)
        _hydrate_extra_state(state_path, state, state_exists, state_recovered)
        if not state_exists and int(cfg["epoch_baseline_tokens"]) > 0:
            state["epoch_baseline_tokens"] = int(cfg["epoch_baseline_tokens"])
        state_before = dict(state)

        prev_actual, old_epoch = int(state.get("prev_actual_tokens", 0)), int(state.get("compaction_epoch", 0))
        _advance_cursor(tp_path, state)
        cur_tokens, steps, epoch = int(state.get("last_actual_tokens", 0)), int(state.get("steps", 0)), int(state.get("compaction_epoch", 0))
        if epoch != old_epoch or int(state.get("prev_actual_tokens", 0)) == 0:
            prev_actual = 0

        velocity_trigger = prev_actual > 0 and (cur_tokens - prev_actual) >= int(cfg["vel_delta"]) and (cur_tokens >= int(cfg["vel_cur"]) or steps >= int(cfg["vel_steps"]))
        is_z3 = cur_tokens >= int(cfg["z3_tokens"]) or steps >= int(cfg["z3_steps"]) or velocity_trigger
        is_z2 = is_z3 or cur_tokens >= int(cfg["z2_tokens"]) or steps >= int(cfg["z2_steps"])
        is_z1 = cur_tokens >= int(cfg["z1_tokens"]) or steps >= int(cfg["z1_steps"])
        state["is_z3"] = bool(is_z3)

        out: Dict[str, Any] = {}
        if event == "PreInvocation":
            msgs: List[str] = []
            if l0_msg := _invoke_l0_gate(tp_path, conv_id, hooks_dir, state, epoch, roots):
                msgs.append(l0_msg)
            cp_off = int(state.get("checkpoint_byte_offset", 0))
            if cp_off > 0 and cp_off != int(state.get("reanchor_emitted_offset", -1)):
                state["reanchor_emitted_offset"] = cp_off
                msgs.append("[RULE-REHYDRATE] Compaction rilevata: leggi nk_tracking/active_context.md prima di continuare.")
            if is_z3:
                _get_spawn_z2_fn()(roots, tp_path, conv_id, payload, state, cooldown_s=float(cfg["cooldown_s"]))
                if int(state.get("z3_pre_epoch", -1)) != epoch:
                    state["z3_pre_epoch"], state["z1_epoch"] = epoch, epoch
                    msgs.append(f"[ACS-Z3 CRITICO] Contesto critico ({cur_tokens} token, {steps} step). Concludi il turno senza avviare task multi-file.")
            elif is_z2:
                _get_spawn_z2_fn()(roots, tp_path, conv_id, payload, state, cooldown_s=float(cfg["cooldown_s"]))
            elif is_z1 and int(state.get("z1_epoch", -1)) != epoch:
                state["z1_epoch"] = epoch
                msgs.append(f"[ACS-Z1 SOFT-FOLDING] Contesto a {cur_tokens} token ({steps} step). Usa letture mirate, invoke_subagent e risposte compatte.")
            if msgs:
                out = _format_hook_output("\n".join(msgs), None, native_contract)
        else:
            if is_z3:
                if int(state.get("z3_post_epoch", -1)) != epoch:
                    state["z3_post_epoch"] = epoch
                    user_md = f"### [ACS-Z3] Saturazione Critica Contesto ({cur_tokens:,} token / {steps} step)\n\nAuto-checkpoint avviato in background. Concludi la fase corrente e riparti da `active_context.md`."
                    out = _format_hook_output("", user_md, native_contract)
                _get_spawn_z2_fn()(roots, tp_path, conv_id, payload, state, cooldown_s=float(cfg["cooldown_s"]))
            elif is_z2:
                _get_spawn_z2_fn()(roots, tp_path, conv_id, payload, state, cooldown_s=float(cfg["cooldown_s"]))

        _update_velocity_delta(state, cur_tokens, prev_actual)
        if not state_exists or state_recovered or state != state_before:
            _safe_persist_state(state_path, state, fg_mutex)
        print(json.dumps(out, ensure_ascii=True))
    except Exception as exc:
        _warn_stderr("main_unexpected_error", f"event={event} reason={exc}")
        print("{}")
    finally:
        _release_fastguard_mutex(fg_mutex)
    return 0
