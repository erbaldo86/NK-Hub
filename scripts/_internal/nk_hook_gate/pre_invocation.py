"""Valutatore Z1/Z2/Z3, backscan O(1) e loop principale PreInvocation/PostInvocation per nk_hook_gate (pure stdlib)."""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.io import no_dup_pairs_hook
from _internal.nk_common.transcript_guards import is_logical_step_record  # noqa: F401
from _internal.nk_hook_gate.cabina_l0_nudge import is_cabina_root
from _internal.nk_hook_gate.pre_invocation_anchors import _load_acs_thresholds
from _internal.nk_hook_gate.pre_invocation_l0 import _check_l0_gate_one_shot, _read_last_user_prompt
from _internal.nk_hook_gate.pre_invocation_state import (  # noqa: F401
    _ACS_PARSED_JSON_CACHE, _CHUNK_SIZE, _MAX_BACKSCAN_BYTES, _SMALL_FILE_THRESHOLD, _WORKSPACE_ROOT,
    _Z1_STEPS, _Z2_STEPS, _Z3_STEPS, _acquire_fastguard_mutex, _candidate_roots, _default_state,
    _dict_has_bool_tok, _extract_tokens, _fg_attr, _get_hooks_temp_dir, _has_compaction_marker,
    _is_subagent_transcript, _is_verified_compaction, _load_state, _load_state_with_exists, _parse_json_bytes,
    _persist_state_or_warn, _prepare_token_record, _read_stdin_safe, _reconfigure_streams,
    _release_fastguard_mutex, _reset_state_on_compaction, _reset_state_on_truncation, _resolve_conv_id,
    _resolve_eff_root, _resolve_explicit_conv_id, _resolve_transcript_path, _save_state_atomic,
    _stat_safe_file, _warn_stderr, is_fastguard_mutex_acquired, is_subagent_transcript_head,
)

_THRESH_REL_CANDS = (("nk_genome", "configs", "saturation_thresholds.json"),)
_EXTRA_L0_STR_KEYS = (
    "l0_pending_confirm_sha", "last_granted_prompt_sha", "verified_l0_prompt_sha", "grant_issued_prompt_sha",
    "last_granted_brief_id", "active_execution_lane", "active_effective_tier",
    "active_mission_kind", "active_ux_mode", "active_intake_spec_sha256",
    "cabina_l0_nudge_epoch", "validator_cleanroom_nudge_epoch",
)
_ARG_OPT_MAP = {"--event": "event", "--conversation-id": "conv_id", "--transcript": "transcript", "--project-root": "project_root"}
_Z2_EXPORTS = frozenset(("_check_l0_gate_one_shot", "_has_active_wal", "_is_batch_mutex_busy", "_is_l0_exempt_fast", "_maybe_spawn_z2", "_read_anchor_meta", "_strip_xml_wrapper_fast", "maybe_pause_queue_for_compact", "maybe_resume_queue_and_lanes_on_compact"))
_Z2_MOD: Any = None


def _z2_fn(name: str) -> Any:
    global _Z2_MOD
    if _Z2_MOD is None:
        from _internal.nk_hook_gate import pre_invocation_anchors as _z2
        _Z2_MOD = _z2
    return getattr(_Z2_MOD, name)


def __getattr__(name: str) -> Any:
    if name in _Z2_EXPORTS:
        return _z2_fn(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _ev_attr(name: str, fallback: Any) -> Any:
    ev_mod = sys.modules.get("_internal.nk_hook_gate.pre_invocation")
    return getattr(ev_mod, name, fallback) if ev_mod is not None else fallback


def _apply_backscan_compaction(state: Dict[str, Any], comp_offset: int, committed_end: int, earliest_post_tokens: int, from_truncation: bool) -> None:
    """Aggiorna lo stato di compattazione al termine del backscan evitando doppio incremento epoca su troncamento."""
    prev_cp = int(state.get("checkpoint_byte_offset", 0))
    if comp_offset > prev_cp or prev_cp > committed_end:
        new_epoch = max(1, int(state.get("compaction_epoch", 1))) if from_truncation else max(1, int(state.get("compaction_epoch", 0)) + 1)
        _reset_state_on_compaction(state, comp_offset, new_epoch=new_epoch)
        state["epoch_baseline_tokens"] = earliest_post_tokens
    else:
        state["compaction_epoch"] = max(1, int(state.get("compaction_epoch", 0)))
        if earliest_post_tokens > 0 and int(state.get("epoch_baseline_tokens", 0)) == 0:
            state["epoch_baseline_tokens"] = earliest_post_tokens


def _inspect_backscan_line(stripped: bytes) -> Tuple[bool, Optional[int], bool]:
    rec: Optional[Dict[str, Any]] = None
    if _has_compaction_marker(stripped):
        rec = _parse_json_bytes(stripped)
        if rec is not None and _is_verified_compaction(rec):
            return True, None, False
    if rec is None:
        rec = _parse_json_bytes(stripped)
    if rec is None:
        return False, None, False
    return False, _extract_tokens(rec), is_logical_step_record(rec)


def _split_backscan_buf(buf: bytes, buf_base: int, read_start: int, min_pos: int, committed_end: int) -> Tuple[int, bytes, Optional[bytes], int]:
    """Separa linee complete dal residuo carry per un chunk di backscan."""
    if committed_end == 0:
        last_nl = buf.rfind(b"\n")
        if last_nl == -1:
            return 0, buf, None, 0
        committed_end, work, work_base = buf_base + last_nl + 1, buf[:last_nl], buf_base
    else:
        work, work_base = buf, buf_base
    first_nl = work.find(b"\n")
    if first_nl == -1 and read_start > min_pos:
        return committed_end, work, None, 0
    if read_start > min_pos and first_nl != -1:
        return committed_end, work[:first_nl], work[first_nl + 1 :], work_base + first_nl + 1
    return committed_end, b"", work, work_base


def _scan_backscan_slice(complete_slice: bytes, slice_base: int, acc: Dict[str, Any]) -> None:
    """Scansiona a ritroso uno slice di righe complete aggiornando l'accumulatore."""
    cur_end = slice_base + len(complete_slice) + 1
    for raw_line in reversed(complete_slice.split(b"\n")):
        line_end = cur_end
        cur_end -= len(raw_line) + 1
        stripped = raw_line.strip()
        if not stripped or not stripped.startswith(b"{"):
            continue
        is_comp, tok, is_step = _inspect_backscan_line(stripped)
        if is_comp:
            acc["found_compaction"], acc["comp_offset"] = True, line_end
            return
        if is_step:
            acc["steps_post"] += 1
        if tok is None:
            continue
        if not acc["found_tokens"]:
            acc["latest_tokens"], acc["found_tokens"] = tok, True
        if tok > 0:
            acc["earliest_post_tokens"] = tok


def _cold_backscan_64kb(tp_path: str, file_size: int, state: Dict[str, Any], *, from_truncation: bool = False) -> None:
    """Backscan iterativo a blocchi da 64 KB fino a 50 MB su cold start per file grandi."""
    min_pos, pos, carry, committed_end = max(0, file_size - _MAX_BACKSCAN_BYTES), file_size, b"", 0
    acc: Dict[str, Any] = {"found_tokens": False, "found_compaction": False, "steps_post": 0, "latest_tokens": 0, "earliest_post_tokens": 0, "comp_offset": 0}
    with open(tp_path, "rb") as f:
        while pos > min_pos and not acc["found_compaction"]:
            read_start = max(min_pos, pos - _CHUNK_SIZE)
            f.seek(read_start)
            buf = f.read(pos - read_start) + carry
            committed_end, carry, complete_slice, slice_base = _split_backscan_buf(buf, read_start, read_start, min_pos, committed_end)
            if complete_slice is not None:
                _scan_backscan_slice(complete_slice, slice_base, acc)
            pos = read_start
    if acc["found_compaction"]:
        _apply_backscan_compaction(state, acc["comp_offset"], committed_end, acc["earliest_post_tokens"], from_truncation)
    state["byte_offset"], state["steps"], state["last_actual_tokens"] = committed_end, acc["steps_post"], acc["latest_tokens"]


def _process_delta_lines(delta: bytes, byte_offset: int, last_nl: int, state: Dict[str, Any], *, consume_truncation_epoch: bool = False) -> None:
    """Elabora le righe JSONL complete dal delta incrementale aggiornando metriche ed epoca."""
    cur_off = byte_offset
    for raw_line in delta[:last_nl].split(b"\n"):
        cur_off += len(raw_line) + 1
        rec = _parse_json_bytes(raw_line)
        if rec is None:
            continue
        if _is_verified_compaction(rec):
            if consume_truncation_epoch:
                new_epoch, consume_truncation_epoch = max(1, int(state.get("compaction_epoch", 1))), False
            else:
                new_epoch = int(state.get("compaction_epoch", 0)) + 1
            _reset_state_on_compaction(state, cur_off, new_epoch=new_epoch)
            continue
        if is_logical_step_record(rec):
            state["steps"] = int(state.get("steps", 0)) + 1
        if (tok := _extract_tokens(rec)) is not None:
            state["last_actual_tokens"] = tok
            if int(state.get("compaction_epoch", 0)) > 0 and int(state.get("epoch_baseline_tokens", 0)) == 0 and tok > 0:
                state["epoch_baseline_tokens"] = tok
    state["byte_offset"] = byte_offset + last_nl + 1


def _advance_cursor(tp_path: str, state: Dict[str, Any]) -> None:
    """Aggiorna lo stato leggendo O(1) solo righe complete terminate da b'\\n'."""
    try:
        file_size = os.stat(tp_path).st_size
    except OSError:
        return
    byte_offset = int(state.get("byte_offset", 0))
    from_truncation = file_size < byte_offset
    if from_truncation:
        byte_offset = _reset_state_on_truncation(state)
    if file_size == 0 or file_size == byte_offset:
        return
    if byte_offset == 0 and file_size > _SMALL_FILE_THRESHOLD:
        _cold_backscan_64kb(tp_path, file_size, state, from_truncation=from_truncation)
        return
    with open(tp_path, "rb") as f:
        f.seek(byte_offset)
        delta = f.read(file_size - byte_offset)
    if (last_nl := delta.rfind(b"\n")) != -1:
        _process_delta_lines(delta, byte_offset, last_nl, state, consume_truncation_epoch=from_truncation)


def _parse_fastguard_args(argv: Optional[List[str]]) -> Tuple[Optional[str], bool, Optional[str], Optional[str], Optional[str]]:
    """Parsing leggero da argv senza importare argparse/dataclasses/inspect/shutil."""
    args_list = list(sys.argv[1:] if argv is None else argv)
    vals: Dict[str, Optional[str]] = {"event": None, "conv_id": None, "transcript": None, "project_root": None}
    native_contract = False
    it = iter(args_list)
    for tok in it:
        if tok in ("-h", "--help"):
            print("usage: nk_hook_gate.py pre-invocation [-h] [--event {PreInvocation,PostInvocation}] [--native-contract] [--conversation-id ID] [--transcript PATH] [--project-root ROOT]")
            raise SystemExit(0)
        if tok == "--native-contract":
            native_contract = True
        elif "=" in tok and (key := _ARG_OPT_MAP.get(tok.split("=", 1)[0])):
            vals[key] = tok.split("=", 1)[1]
        elif key := _ARG_OPT_MAP.get(tok):
            vals[key] = next(it, vals[key])
    event = vals["event"]
    if event is not None and event not in ("PreInvocation", "PostInvocation"):
        raise SystemExit(2)
    return event, native_contract, vals["conv_id"], vals["transcript"], vals["project_root"]


def _format_hook_output(sys_msg: str, user_markdown: Optional[str], native_contract: bool) -> Dict[str, Any]:
    msg_obj: Dict[str, Any] = {"systemMessage": sys_msg}
    if user_markdown is not None:
        msg_obj["metadata"] = {"user_markdown": user_markdown}
    return {"injectSteps": [{"systemMessage": msg_obj}]} if native_contract else msg_obj


def _safe_persist_state(state_path: Optional[str], state: Dict[str, Any], fg_mutex: Optional[int]) -> None:
    if sys.platform == "win32" and fg_mutex is None and not is_fastguard_mutex_acquired():
        _warn_stderr("fastguard_mutex_skip_persist", f"path={state_path}")
        return
    _persist_state_or_warn(state_path, state)


def _eval_fallback_preinvocation(state: Dict[str, Any], fb_steps: int, fb_cfg: Dict[str, Any], epoch: int, native_contract: bool, *, is_cabina: bool = False) -> Dict[str, Any]:
    if fb_steps >= int(fb_cfg.get("z3", _Z3_STEPS)):
        if int(state.get("z3_pre_epoch", -1)) != epoch:
            state["z3_pre_epoch"], state["z1_epoch"] = epoch, epoch
            return _format_hook_output(f"[ACS-Z3 CRITICO] Soglia fallback raggiunta ({fb_steps} step senza transcript). Concludi il turno senza avviare task multi-file.", None, native_contract)
    elif fb_steps >= int(fb_cfg.get("z2", _Z2_STEPS)):
        if int(state.get("z2_pre_epoch", -1)) != epoch:
            state["z2_pre_epoch"], state["z1_epoch"] = epoch, epoch
            z2_tail = "Esegui /compact in NK_Cabina." if is_cabina else "Esegui nk_session_handoff.py --auto-checkpoint o /compact."
            return _format_hook_output(f"[ACS-Z2 PRE-SATURAZIONE] Fallback a {fb_steps} step senza transcript. {z2_tail}", None, native_contract)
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
            entry = json.load(cf, object_pairs_hook=no_dup_pairs_hook)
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
    prof_hint = str(payload.get("model_profile") or payload.get("profile") or "").strip() or None
    return _load_thresholds_with_disk_cache(roots, prof_hint)


def _hydrate_extra_grants(raw: Dict[str, Any], state: Dict[str, Any]) -> None:
    for key in _EXTRA_L0_STR_KEYS:
        if isinstance(val := raw.get(key), str):
            state[key] = val
    if isinstance(raw.get("is_z3"), bool):
        state["is_z3"] = raw["is_z3"]
    if isinstance(raw_ex := raw.get("last_granted_extra_scopes"), list):
        state["last_granted_extra_scopes"] = [str(x) for x in raw_ex if isinstance(x, str) and x.strip()]
    if isinstance(raw_exp := raw.get("last_granted_expires_at"), (int, float)) and not isinstance(raw_exp, bool):
        state["last_granted_expires_at"] = float(raw_exp)


def _hydrate_extra_state(state_path: Optional[str], state: Dict[str, Any], state_exists: bool = True, state_recovered: bool = False) -> None:
    if not state_exists or state_recovered or state_path is None or _stat_safe_file(state_path) is None:
        return
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            raw = json.load(f, object_pairs_hook=no_dup_pairs_hook)
    except Exception:
        return
    if isinstance(raw, dict):
        _hydrate_extra_grants(raw, state)


def _call_eval_fallback(eval_fb: Any, roots: List[str], state: Dict[str, Any], fb_steps: int, fb_cfg: Dict[str, Any], epoch: int, native_contract: bool) -> Dict[str, Any]:
    if _is_cabina_roots(roots):
        return eval_fb(state, fb_steps, fb_cfg, epoch, native_contract, is_cabina=True)
    return eval_fb(state, fb_steps, fb_cfg, epoch, native_contract)


def _reject_nonfinite_const(tok: str) -> Any:
    raise ValueError(f"Non-finite JSON constant rejected: {tok}")


def _evaluate_fallback_no_transcript(roots: List[str], explicit_conv_id: Optional[str], event: str, native_contract: bool, payload: Optional[Dict[str, Any]] = None) -> int:
    if explicit_conv_id is None or explicit_conv_id.startswith("default_"):
        print("{}")
        return 0
    fg_mutex: Optional[int] = None
    try:
        hooks_dir = _get_hooks_temp_dir()
        state_path = os.path.join(hooks_dir, f"fastguard_{explicit_conv_id}.json") if hooks_dir is not None else None
        fg_mutex = _acquire_fastguard_mutex(explicit_conv_id)
        state = _load_state(state_path)
        _ev_attr("_hydrate_extra_state", _hydrate_extra_state)(state_path, state)
        cfg = _ev_attr("_load_cfg_for_payload", _load_cfg_for_payload)(roots, payload or {})
        if int(state.get("epoch_baseline_tokens", 0)) == 0 and cfg["epoch_baseline_tokens"] > 0:
            state["epoch_baseline_tokens"] = cfg["epoch_baseline_tokens"]
        fb_steps = int(state.get("fallback_steps", 0)) + 1
        state["fallback_steps"] = fb_steps
        eval_fb = _ev_attr("_eval_fallback_preinvocation", _eval_fallback_preinvocation)
        out_fb = _call_eval_fallback(eval_fb, roots, state, fb_steps, cfg["fallback_steps"], int(state.get("compaction_epoch", 0)), native_contract) if event == "PreInvocation" else {}
        _ev_attr("_safe_persist_state", _safe_persist_state)(state_path, state, fg_mutex)
        print(json.dumps(out_fb, ensure_ascii=True))
    except Exception as exc:
        _warn_stderr("fallback_unexpected_error", f"event={event} reason={exc}")
        if event == "PreInvocation":
            _emit_fail_closed_preinv("L0-FAIL-CLOSED", native_contract)
        else:
            print("{}")
    finally:
        _release_fastguard_mutex(fg_mutex)
    return 0


def _update_velocity_delta(state: Dict[str, Any], cur_tokens: int, prev_actual: int) -> None:
    if cur_tokens > 0:
        state["last_velocity_delta"] = max(0, cur_tokens - prev_actual) if prev_actual > 0 else 0
        state["prev_actual_tokens"] = cur_tokens
    elif prev_actual == 0 and int(state.get("last_velocity_delta", 0)) != 0:
        state["last_velocity_delta"] = 0


def _is_cabina_roots(roots: List[str]) -> bool:
    return any(is_cabina_root(r) for r in roots)


def _build_z3_user_md(cur_tokens: int, steps: int, *, is_cabina: bool = False) -> str:
    if is_cabina:
        return (
            f"### [ACS-Z3] Saturazione Critica Contesto ({cur_tokens:,} token / {steps} step)\n\n"
            "Esegui `/compact` e rileggi `CHARTER.md`, `GLOSSARY_L0.md` e "
            "`state/ECOSYSTEM_STATE.md` prima di continuare."
        )
    return (
        f"### [ACS-Z3] Saturazione Critica Contesto ({cur_tokens:,} token / {steps} step)\n\n"
        "Auto-checkpoint avviato in background. Esegui `/compact` seguito da `procedi` "
        "(oppure `/compact procedi`) per riprendere la coda autonoma da `active_context.md`."
    )


def _has_same_epoch_z3_latch(state: Dict[str, Any], epoch: int, old_epoch: int) -> bool:
    if epoch != old_epoch:
        return False
    return state.get("is_z3") is True or int(state.get("z3_pre_epoch", -1)) == epoch or int(state.get("z3_post_epoch", -1)) == epoch


def _compute_zone_flags(cfg: Dict[str, Any], state: Dict[str, Any], prev_actual: int, old_epoch: int) -> Tuple[Tuple[bool, bool, bool], Tuple[int, int, int, int], int]:
    cur_tokens, steps, epoch = int(state.get("last_actual_tokens", 0)), int(state.get("steps", 0)), int(state.get("compaction_epoch", 0))
    eff_prev = 0 if (epoch != old_epoch or int(state.get("prev_actual_tokens", 0)) == 0) else prev_actual
    vel_trig = eff_prev > 0 and (cur_tokens - eff_prev) >= int(cfg["vel_delta"]) and (cur_tokens >= int(cfg["vel_cur"]) or steps >= int(cfg["vel_steps"]))
    is_z3 = any((cur_tokens >= int(cfg["z3_tokens"]), steps >= int(cfg["z3_steps"]), _has_same_epoch_z3_latch(state, epoch, old_epoch)))
    is_z2 = is_z3 or vel_trig or cur_tokens >= int(cfg["z2_tokens"]) or steps >= int(cfg["z2_steps"])
    is_z1 = cur_tokens >= int(cfg["z1_tokens"]) or steps >= int(cfg["z1_steps"])
    state["is_z3"] = bool(is_z3)
    return (is_z3, is_z2, is_z1), (cur_tokens, steps, old_epoch, epoch), eff_prev


def _init_fg_state_for_eval(state_path: Optional[str], cfg: Dict[str, Any]) -> Tuple[Dict[str, Any], bool, bool, Dict[str, Any]]:
    state, state_exists, state_recovered = _load_state_with_exists(state_path)
    _ev_attr("_hydrate_extra_state", _hydrate_extra_state)(state_path, state, state_exists, state_recovered)
    if not state_exists and int(cfg["epoch_baseline_tokens"]) > 0:
        state["epoch_baseline_tokens"] = int(cfg["epoch_baseline_tokens"])
    return state, state_exists, state_recovered, dict(state)


def _invoke_l0_gate(tp_path: str, conv_id: str, hooks_dir: Optional[str], state: Dict[str, Any], epoch: int, roots: List[str], *, last_prompt: Optional[str] = None) -> Optional[str]:
    l0_fn = _ev_attr("_check_l0_gate_one_shot", _check_l0_gate_one_shot)
    code = getattr(l0_fn, "__code__", None)
    total = getattr(code, "co_argcount", 0) + getattr(code, "co_kwonlyargcount", 0)
    varnames = getattr(code, "co_varnames", ())[:total]
    has_kw = code is None or bool(getattr(code, "co_flags", 0) & 0x08)
    kw: Dict[str, Any] = {}
    if has_kw or "root" in varnames:
        kw["root"] = next((r for r in roots if is_cabina_root(r)), roots[0] if roots else None)
    if last_prompt is not None and (has_kw or "last_prompt" in varnames):
        kw["last_prompt"] = last_prompt
    return l0_fn(tp_path, conv_id, hooks_dir, state, epoch, **kw)


def _read_last_prompt_safe(tp_path: str) -> str:
    try:
        return str(_read_last_user_prompt(tp_path) or "")
    except (AttributeError, ImportError, OSError, ValueError, TypeError):
        return ""


def _maybe_pause_compact_z3(roots: List[str], conv_id: str, state: Dict[str, Any], epoch: int) -> None:
    try:
        if _z2_fn("maybe_pause_queue_for_compact")(roots, conv_id, reason="z3_context_saturation"):
            state["compact_pause_epoch"] = epoch
    except (AttributeError, ImportError, OSError, ValueError, TypeError, TimeoutError):
        return


def _maybe_spawn_hub_z2(is_cab: bool, spawn_fn: Any, roots: List[str], tp_path: str, conv_id: str, payload: Dict[str, Any], state: Dict[str, Any], cfg: Dict[str, Any]) -> None:
    if not is_cab:
        spawn_fn(roots, tp_path, conv_id, payload, state, cooldown_s=float(cfg["cooldown_s"]))


def _maybe_pause_hub_z3(is_cab: bool, roots: List[str], conv_id: str, state: Dict[str, Any], epoch: int) -> None:
    if not is_cab:
        _maybe_pause_compact_z3(roots, conv_id, state, epoch)


def _append_reanchor_and_resume(msgs: List[str], roots: List[str], conv_id: str, state: Dict[str, Any], tp_path: str, cached_prompt: Optional[str], is_z3: bool, old_epoch: int, epoch: int) -> None:
    is_cab = _is_cabina_roots(roots)
    cp_off = int(state.get("checkpoint_byte_offset", 0))
    if (cp_off > 0 and cp_off != int(state.get("reanchor_emitted_offset", -1))) or (epoch > int(state.get("reanchor_emitted_epoch", 0))):
        state["reanchor_emitted_offset"], state["reanchor_emitted_epoch"] = cp_off, epoch
        if is_cab:
            msgs.append("[RULE-REHYDRATE] Compaction rilevata in NK_Cabina: leggi CHARTER.md, GLOSSARY_L0.md e state/ECOSYSTEM_STATE.md prima di continuare.")
        else:
            msgs.append("[RULE-REHYDRATE] Compaction rilevata: leggi nk_tracking/active_context.md prima di continuare.")
    if is_z3 or is_cab:
        return
    eff_prompt = _read_last_prompt_safe(tp_path) if cached_prompt is None else cached_prompt
    try:
        if bool(_z2_fn("maybe_resume_queue_and_lanes_on_compact")(roots, conv_id, eff_prompt, epoch_advanced=(epoch > old_epoch))):
            msgs.append("[S-OMEGA-COMPACT-RESUMED] Coda autonoma ripresa da PAUSED_COMPACT dopo /compact -> procedi.")
    except (AttributeError, ImportError, OSError, ValueError, TypeError, TimeoutError):
        return


def _apply_zone_eval_action(msgs: List[str], roots: List[str], tp_path: str, conv_id: str, payload: Dict[str, Any], state: Dict[str, Any], cfg: Dict[str, Any], flags: Tuple[bool, bool, bool], cur_tokens: int, steps: int, epoch: int) -> Optional[str]:
    is_z3, is_z2, is_z1 = flags
    is_cab = _is_cabina_roots(roots)
    spawn_fn = _fg_attr("_maybe_spawn_z2", None) or _z2_fn("_maybe_spawn_z2")
    if is_z3:
        _maybe_spawn_hub_z2(is_cab, spawn_fn, roots, tp_path, conv_id, payload, state, cfg)
        _maybe_pause_hub_z3(is_cab, roots, conv_id, state, epoch)
        if int(state.get("z3_pre_epoch", -1)) != epoch:
            state["z3_pre_epoch"], state["z1_epoch"] = epoch, epoch
            msgs.append(f"[ACS-Z3 CRITICO] Contesto critico ({cur_tokens} token, {steps} step). Concludi il turno senza avviare task multi-file.")
            return _build_z3_user_md(cur_tokens, steps, is_cabina=is_cab)
        return None
    if is_z2:
        state["z2_pre_epoch"] = epoch
        _maybe_spawn_hub_z2(is_cab, spawn_fn, roots, tp_path, conv_id, payload, state, cfg)
    elif is_z1 and int(state.get("z1_epoch", -1)) != epoch:
        state["z1_epoch"] = epoch
        msgs.append(f"[ACS-Z1 SOFT-FOLDING] Contesto a {cur_tokens} token ({steps} step). Usa letture mirate, invoke_subagent e risposte compatte.")
    return None


def _handle_preinvocation_eval(roots: List[str], tp_path: str, conv_id: str, hooks_dir: Optional[str], payload: Dict[str, Any], state: Dict[str, Any], cfg: Dict[str, Any], flags: Tuple[bool, bool, bool], metrics: Tuple[int, int, int, int], native_contract: bool) -> Dict[str, Any]:
    is_z3 = flags[0]
    cur_tokens, steps, old_epoch, epoch = metrics
    msgs: List[str] = []
    cached_prompt = _read_last_prompt_safe(tp_path) if (tp_path and not is_z3) else None
    if l0_msg := _invoke_l0_gate(tp_path, conv_id, hooks_dir, state, epoch, roots, last_prompt=cached_prompt):
        msgs.append(l0_msg)
    _append_reanchor_and_resume(msgs, roots, conv_id, state, tp_path, cached_prompt, is_z3, old_epoch, epoch)
    user_md = _apply_zone_eval_action(msgs, roots, tp_path, conv_id, payload, state, cfg, flags, cur_tokens, steps, epoch)
    return _format_hook_output("\n".join(msgs), user_md, native_contract) if (msgs or user_md is not None) else {}


def _handle_postinvocation_eval(roots: List[str], tp_path: str, conv_id: str, payload: Dict[str, Any], state: Dict[str, Any], cfg: Dict[str, Any], flags: Tuple[bool, bool], cur_tokens: int, steps: int, epoch: int, native_contract: bool) -> Dict[str, Any]:
    is_z3, is_z2 = flags
    is_cab = _is_cabina_roots(roots)
    out: Dict[str, Any] = {}
    spawn_fn = _fg_attr("_maybe_spawn_z2", None) or _z2_fn("_maybe_spawn_z2")
    if is_z3:
        if int(state.get("z3_post_epoch", -1)) != epoch:
            state["z3_post_epoch"] = epoch
            _maybe_pause_hub_z3(is_cab, roots, conv_id, state, epoch)
            out = _format_hook_output("", _build_z3_user_md(cur_tokens, steps, is_cabina=is_cab), native_contract)
        _maybe_spawn_hub_z2(is_cab, spawn_fn, roots, tp_path, conv_id, payload, state, cfg)
    elif is_z2:
        state["z2_pre_epoch"] = epoch
        _maybe_spawn_hub_z2(is_cab, spawn_fn, roots, tp_path, conv_id, payload, state, cfg)
    return out


def _emit_fail_closed_preinv(tag: str, native_contract: bool) -> None:
    msg = (
        f"[RULE-00.6-ENFORCE][{tag}] Verifica L0 PreInvocation interrotta da errore o payload non valido: "
        "esegui vibe_sprint_router.py --meta-prompt-gate prima di agire."
    )
    print(json.dumps(_format_hook_output(msg, None, native_contract), ensure_ascii=True))


def _evaluate_transcript_event(roots: List[str], tp_path: str, explicit_conv_id: Optional[str], arg_conv_id: Optional[str], eff_root: str, event: str, native_contract: bool, payload: Dict[str, Any]) -> int:
    fg_mutex: Optional[int] = None
    try:
        cfg = _load_cfg_for_payload(roots, payload)
        conv_id = explicit_conv_id if explicit_conv_id is not None else _resolve_conv_id(arg_conv_id, payload, eff_root)
        hooks_dir = _get_hooks_temp_dir()
        state_path = os.path.join(hooks_dir, f"fastguard_{conv_id}.json") if hooks_dir is not None else None
        fg_mutex = _acquire_fastguard_mutex(conv_id)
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
        if event == "PreInvocation":
            _emit_fail_closed_preinv("L0-FAIL-CLOSED", native_contract)
        else:
            print("{}")
    finally:
        _release_fastguard_mutex(fg_mutex)
    return 0


def _read_stdin_payload(*, native_contract: bool = False, fail_closed_event: str = "PreInvocation") -> Tuple[Dict[str, Any], bool]:
    payload: Dict[str, Any] = {}
    try:
        if cleaned_stdin := _read_stdin_safe().lstrip("\ufeff").strip():
            loaded = json.loads(cleaned_stdin, object_pairs_hook=no_dup_pairs_hook, parse_constant=_reject_nonfinite_const)
            if not isinstance(loaded, dict):
                raise ValueError("stdin payload must be a JSON object")
            payload = loaded
        return payload, True
    except Exception as exc:
        _warn_stderr("stdin_parse_failed", f"reason={exc}")
        if fail_closed_event == "PostInvocation":
            print("{}")
        else:
            _emit_fail_closed_preinv("STDIN-FAIL-CLOSED", native_contract)
        return payload, False


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point rapido per PreInvocation e PostInvocation in nk_hook_gate (pure stdlib)."""
    _reconfigure_streams()
    arg_event, native_contract, arg_conv_id, arg_transcript, arg_project_root = _parse_fastguard_args(argv)
    payload, ok_stdin = _read_stdin_payload(native_contract=native_contract, fail_closed_event=arg_event or "PreInvocation")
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


def pre_invocation_main(argv: Optional[List[str]] = None) -> int:
    """Entry point canonico esposto da nk_hook_gate per pre-invocation."""
    return main(argv)
