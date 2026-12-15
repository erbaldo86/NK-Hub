"""Guardia multi-lane, ownership CLI (2PC/tensor_rsi) e promozione --lane-id pure-stdlib per write_gate."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.lane_registry import verify_lane_access
from _internal.nk_common.paths import (
    extract_lane_id_from_path, extract_lane_plan_id_from_rel_parts, resolve_external_project_root,
    resolve_staging_dir, strip_staging_rel_parts, validate_lane_id,
)
from _internal.nk_hook_gate.constants import (
    _ACTION_2PC_EQ, _ACTION_2PC_FLAGS, _CLI_QUOTE_GUARD_MARKERS, _IGNORED_CLI_VERBS, _OTHER_PROMOTE_EQ,
    _OTHER_PROMOTE_FLAGS, _SKIP_2PC_FLAGS, _TENSOR_LANE_STEPS, _TENSOR_RSI_CMD_RE, _WIN32_2PC_CMD_RE,
    _WORKSPACE_ROOT, _strip_wrapping_quotes, has_win32_2pc_promote_tokens,
)
from _internal.nk_hook_gate.path_safety import _canonical_path, _has_ancestor_reparse_escape, _resolve_effective_hub_root, _resolve_target_path

_LANE_PATH_TOKEN_RE = re.compile(
    r'"[^"\n\r;|&]*?\.staging[/\\]lanes[/\\][^"\n\r;|&]+"'
    r"|'[^'\n\r;|&]*?\.staging[/\\]lanes[/\\][^'\n\r;|&]+'"
    r"|[^\s\"';|&()\[\]=<>]*?\.staging[/\\]lanes[/\\][^\s\"';|&()\[\],<>]+",
    re.IGNORECASE,
)


def _parse_flag_step(words: List[str], idx: int, low: str, tok: str, names: Tuple[str, ...]) -> Tuple[Optional[str], int]:
    """Estrae (valore, next_idx) se tok corrisponde a uno dei flag in names."""
    if low in names:
        val = _strip_wrapping_quotes(words[idx + 1]).strip() if idx + 1 < len(words) else ""
        return val, idx + (2 if idx + 1 < len(words) else 1)
    for nm in names:
        if low.startswith(nm + "="):
            return _strip_wrapping_quotes(tok.split("=", 1)[1]).strip(), idx + 1
    return None, idx


def _scan_promote_flags(words: List[str]) -> Tuple[List[str], List[str]]:
    """Scansiona token CLI win32_2pc_engine saltando i valori di altri flag."""
    lanes, stagings, idx = [], [], 0
    while idx < len(words):
        tok, low = words[idx], words[idx].lower()
        if low in _SKIP_2PC_FLAGS:
            idx += 2
            continue
        lane_v, nxt = _parse_flag_step(words, idx, low, tok, ("--lane-id", "--parent-lane"))
        if nxt != idx:
            if lane_v:
                lanes.append(lane_v)
            idx = nxt
            continue
        stg_v, nxt = _parse_flag_step(words, idx, low, tok, ("--staging-dir", "--stage-dir"))
        if nxt != idx:
            if stg_v:
                stagings.append(stg_v)
            idx = nxt
            continue
        idx += 1
    return lanes, stagings


def extract_promote_lane_id(words: List[str]) -> Optional[str]:
    """Estrae l'eventuale valore --lane-id o --parent-lane (last-wins) dai token CLI di win32_2pc_engine."""
    lanes, _ = _scan_promote_flags(words)
    return lanes[-1] if lanes else None


def extract_promote_lane_and_staging(words: List[str]) -> Tuple[Optional[str], Optional[str]]:
    """Estrae (lane_id, staging_dir) bloccando flag duplicati in conflitto."""
    lanes, stagings = _scan_promote_flags(words)
    if len({validate_lane_id(x) for x in lanes}) > 1:
        raise ValueError(f"Flag --lane-id/--parent-lane duplicato in conflitto: {lanes}")
    if len(set(stagings)) > 1:
        raise ValueError(f"Flag --staging-dir duplicato in conflitto: {stagings}")
    return (lanes[-1] if lanes else None), (stagings[-1] if stagings else None)


def _advance_promote_skip_flag(low: str, idx: int) -> Optional[int]:
    if low in _SKIP_2PC_FLAGS or low in ("--lane-id", "--parent-lane", "--staging-dir", "--stage-dir"):
        return idx + 2
    if low.startswith(("--lane-id=", "--parent-lane=", "--staging-dir=", "--stage-dir=")) or any(low.startswith(f + "=") for f in _SKIP_2PC_FLAGS):
        return idx + 1
    return None


def _is_merge_only_consolidate_words(words: Sequence[str]) -> bool:
    """True solo quando --consolidate-sublanes --merge-only e presente senza --promote-staging/--commit-train/--broker-promote-stdin."""
    saw_eng, saw_cons, saw_merge, saw_other, idx, n = False, False, False, False, 0, len(words)
    while idx < n:
        low = words[idx].replace("\\", "/").lower()
        if (nxt := _advance_promote_skip_flag(low, idx)) is not None:
            idx = nxt
            continue
        saw_eng = saw_eng or bool(_WIN32_2PC_CMD_RE.search(low))
        saw_cons = saw_cons or low == "--consolidate-sublanes" or low.startswith("--consolidate-sublanes=")
        saw_merge = saw_merge or low == "--merge-only"
        saw_other = saw_other or low in _OTHER_PROMOTE_FLAGS or low.startswith(_OTHER_PROMOTE_EQ)
        idx += 1
    return saw_eng and saw_cons and saw_merge and not saw_other


_advance_2pc_skip_flag = _advance_promote_skip_flag
_is_pure_consolidate_merge_only = _is_merge_only_consolidate_words


def _append_promote_segment_targets(seg: str, project_root: Path, extract_roots_fn: Any, has_promote_tokens_fn: Any, tokenize_fn: Any, seen: Dict[Tuple[Path, Optional[str], Optional[str]], None]) -> None:
    if (toks := tokenize_fn(seg)) is None:
        raise ValueError("Quote non bilanciate nel segmento shell.")
    words = [u for _, u, _ in toks]
    if not has_promote_tokens_fn(words):
        return
    lane_id, raw_stg = extract_promote_lane_and_staging(words)
    if _is_merge_only_consolidate_words(words):
        return
    for rc in extract_roots_fn(words, project_root):
        seen[(rc, lane_id, raw_stg)] = None


def _collect_promote_target_pairs(cmd_deobf: str, project_root: Path, has_inline: bool, extract_roots_fn: Any) -> List[Tuple[Path, Optional[str], Optional[str]]]:
    """Raccoglie triple uniche (repo_root, lane_id, staging_dir) per ogni segmento promote."""
    from _internal.nk_hook_gate.shell_tokenize import _split_shell_segments, _tokenize_shell_tokens, _unwrap_shell_subcommands

    seen: Dict[Tuple[Path, Optional[str], Optional[str]], None] = {}
    for cand in (cmd_deobf, *_unwrap_shell_subcommands(cmd_deobf)):
        for seg in _split_shell_segments(cand) or [cand]:
            _append_promote_segment_targets(seg, project_root, extract_roots_fn, has_win32_2pc_promote_tokens, _tokenize_shell_tokens, seen)
    if has_inline:
        for rc in extract_roots_fn([], project_root):
            seen[(rc, None, None)] = None
    return list(seen.keys())


def _resolve_and_verify_pair(root_cand: Path, raw_lane: Optional[str], raw_stg: Optional[str]) -> None:
    """Normalizza --staging-dir .staging con --lane-id e verifica lo slot Tensor-RSI."""
    from _internal.win32_2pc_engine.tensor_session_guard import verify_active_tensor_session

    eff_stg = None if (raw_lane is not None and raw_stg == ".staging") else raw_stg
    stg_dir, norm_lane = resolve_staging_dir(root_cand, lane_id=raw_lane, staging_dir=eff_stg)
    verify_active_tensor_session(root_cand, stg_dir, lane_id=norm_lane)


def _verify_promote_pairs_guarded(cmd_deobf: str, project_root: Path, has_inline: bool, extract_roots_fn: Any) -> Dict[str, Any]:
    """Valida ogni tripla (root, lane_id, staging_dir) estratta convertendo errori in deny."""
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError

    try:
        for root_cand, raw_lane, raw_stg in _collect_promote_target_pairs(cmd_deobf, project_root, has_inline, extract_roots_fn):
            _resolve_and_verify_pair(root_cand, raw_lane, raw_stg)
    except (TwoPhaseCommitError, ValueError, OSError) as exc:
        return {"decision": "deny", "reason_code": "ACTIVE_TENSOR_SESSION_UNAPPROVED", "reason": f"Promozione staging bloccata: {exc}"}
    return {}


def verify_promote_targets_with_lanes(cmd_deobf: str, project_root: Path, has_inline: bool, extract_roots_fn: Any, conv_id: str = "") -> Dict[str, Any]:
    """Verifica ownership, quote e verify_active_tensor_session per ogni tripla (root, lane_id, staging_dir)."""
    return check_cli_conv_id_and_lane_ownership(cmd_deobf, project_root, conv_id, extract_roots_fn) or _verify_promote_pairs_guarded(cmd_deobf, project_root, has_inline, extract_roots_fn)


def check_lane_plan_write_authorization(cand: Path, project_root: Path, conv_id: str) -> Dict[str, Any]:
    """Consente nk_genome/plans/<lane_id>.md solo all'owner/child autorizzato della lane."""
    cand_res = _canonical_path(cand)
    eff_root, proj_canon, ws_root = _resolve_effective_hub_root(_canonical_path(project_root)), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT)
    ext_root = resolve_external_project_root(cand_res) or resolve_external_project_root(cand_res, anchor_root=project_root)
    base_roots = (eff_root, proj_canon, ws_root) + ((_canonical_path(ext_root),) if ext_root is not None else ())
    for base_r in dict.fromkeys(base_roots):
        if cand_res == base_r or base_r in cand_res.parents:
            try:
                rel_parts = cand_res.relative_to(base_r).parts
            except ValueError:
                continue
            if (plan_lane := extract_lane_plan_id_from_rel_parts(rel_parts)) is not None:
                ok, code = _safe_verify_lane(base_r, plan_lane, conv_id)
                if not ok:
                    return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato al piano 'nk_genome/plans/{plan_lane}.md' per conversation_id={conv_id!r} ({code})."}
    return {}


def _check_staged_lane_plan_subpath(rel: Tuple[str, ...], lane_id: str) -> Dict[str, Any]:
    """Blocca piani non validi o cross-lane sotto .staging/lanes/<id>/nk_genome/plans/."""
    if len(rel) >= 2 and str(rel[0]).lower() == "nk_genome" and str(rel[1]).lower() == "plans":
        inner_plan = extract_lane_plan_id_from_rel_parts(rel)
        if inner_plan is None or inner_plan != validate_lane_id(lane_id):
            return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Piano non valido o cross-lane in '.staging/lanes/{lane_id}/nk_genome/plans/'."}
    return {}


def check_lane_write_authorization(cand: Path, project_root: Path, conv_id: str, *, transcript_path: Optional[str] = None) -> Dict[str, Any]:
    """Verifica ownership della lane in .staging/lanes/<id>/ in modalita fail-closed."""
    if (lane_id := extract_lane_id_from_path(cand)) is None:
        return {}
    idx, rel, _raw = strip_staging_rel_parts(cand.parts)
    repo_root = Path(*cand.parts[:idx]) if idx > 0 else _resolve_effective_hub_root(_canonical_path(project_root))
    try:
        ok, code = verify_lane_access(repo_root, lane_id, conv_id) if transcript_path is None else verify_lane_access(repo_root, lane_id, conv_id, transcript_path=transcript_path)
    except (OSError, ValueError, TimeoutError) as exc:
        ok, code = False, str(exc)
    if not ok:
        return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato alla lane '.staging/lanes/{lane_id}/' per conversation_id={conv_id!r} ({code})."}
    return _check_staged_lane_plan_subpath(rel, lane_id)


def _collect_shell_lane_write_candidates(seg: str, project_root: Path) -> List[Path]:
    """Estrae i target .staging/lanes/<id>/ interessati da redirezioni o indicatori write."""
    from _internal.nk_hook_gate.shell_parser import _extract_archive_targets, _extract_output_flag_targets, _extract_redirection_targets, _tokenize_shell_tokens
    from _internal.nk_hook_gate.shell_write_detector import _has_non_redirection_write_indicator

    raw_targets: List[str] = _extract_redirection_targets(seg) + _extract_output_flag_targets(seg) + _extract_archive_targets(seg)
    if _has_non_redirection_write_indicator(seg):
        raw_targets.extend(m.group(0) for m in _LANE_PATH_TOKEN_RE.finditer(seg))
        if (toks := _tokenize_shell_tokens(seg)) is None:
            raise ValueError("Quote shell non bilanciate nel segmento lane.")
        raw_targets.extend(unq for _, unq, _ in toks if ".staging/lanes/" in unq.replace("\\", "/").lower())
    cands, seen = [], set()
    for raw_t in raw_targets:
        cleaned = _strip_wrapping_quotes(raw_t).strip()
        if "lanes" not in cleaned.lower():
            continue
        if _has_ancestor_reparse_escape(cleaned, project_root):
            raise ValueError(f"Reparse/symlink escape rilevato verso lane: {cleaned}")
        if (cand := _resolve_target_path(cleaned, project_root)) not in seen:
            seen.add(cand)
            cands.append(cand)
    return cands


def _check_inline_python_lane_seg(seg: str, project_root: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    """Verifica eventuali payload inline python -c in seg rispetto a lane_id ownership."""
    from _internal.nk_hook_gate.ast_inline_guard import extract_python_inline_c_payloads, inspect_python_source_mutations
    from _internal.nk_hook_gate.shell_tokenize import _tokenize_shell_tokens

    if (toks := _tokenize_shell_tokens(seg)) is None:
        return {"decision": "deny", "reason_code": "MALFORMED_SHELL_QUOTES", "reason": "Malformed/unbalanced shell quotes are blocked fail-closed."}
    payloads, _ = extract_python_inline_c_payloads(toks)
    for code_str in payloads:
        if (denial := inspect_python_source_mutations(code_str, project_root, conv_id=conv_id)) is not None:
            return denial
    return None


def check_shell_lane_write_authorization(cmd: str, project_root: Path, conv_id: str) -> Dict[str, Any]:
    """Blocca scritture shell e python -c cross-lane verso .staging/lanes/<id>/ di altre conversazioni."""
    from _internal.nk_hook_gate.shell_tokenize import _deobfuscate_ps_backticks, _split_shell_segments, _unwrap_shell_subcommands

    cmd_deobf = _deobfuscate_ps_backticks(cmd)
    has_lanes = ".staging/lanes/" in cmd_deobf.replace("\\", "/").lower()
    for cand_cmd in (cmd_deobf, *_unwrap_shell_subcommands(cmd_deobf)):
        for seg in _split_shell_segments(cand_cmd) or [cand_cmd]:
            if (py_denial := _check_inline_python_lane_seg(seg, project_root, conv_id)) is not None:
                return py_denial
            if not has_lanes:
                continue
            try:
                cands = _collect_shell_lane_write_candidates(seg, project_root)
            except ValueError as exc:
                return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": str(exc)}
            for cand_path in cands:
                if denied := check_lane_write_authorization(cand_path, project_root, conv_id):
                    return denied
    return {}


def _extract_cli_flag_vals(words: Sequence[str], names: Tuple[str, ...]) -> List[str]:
    vals, idx, n = [], 0, len(words)
    while idx < n:
        tok, low = words[idx], words[idx].lower()
        if low in names:
            if idx + 1 < n:
                vals.append(_strip_wrapping_quotes(words[idx + 1]).strip())
            idx += 2
        else:
            if any(low.startswith(nm + "=") for nm in names):
                vals.append(_strip_wrapping_quotes(tok.split("=", 1)[1]).strip())
            idx += 1
    return vals


def _safe_verify_lane(repo_root: Path, lane_id: str, conv_id: str) -> Tuple[bool, str]:
    try:
        return verify_lane_access(repo_root, lane_id, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        return False, str(exc)


def _lane_denied(lane_id: str, conv_id: str, code: str) -> Dict[str, Any]:
    return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato alla lane '{lane_id}' per conversation_id={conv_id!r} ({code})."}


def _handle_flag_pair(words: Sequence[str], idx: int, low: str, tok: str, lanes: List[str], parents: List[str], stagings: List[str]) -> Optional[int]:
    if low in _SKIP_2PC_FLAGS:
        return idx + 2
    if low in ("--lane-id", "--parent-lane", "--staging-dir", "--stage-dir") and idx + 1 < len(words):
        (lanes if low == "--lane-id" else (parents if low == "--parent-lane" else stagings)).append(_strip_wrapping_quotes(words[idx + 1]).strip())
        return idx + 2
    if low.startswith(("--lane-id=", "--parent-lane=", "--staging-dir=", "--stage-dir=")):
        (lanes if low.startswith("--lane-id=") else (parents if low.startswith("--parent-lane=") else stagings)).append(_strip_wrapping_quotes(tok.split("=", 1)[1]).strip())
        return idx + 1
    return None


def _scan_2pc_cli_flags(words: Sequence[str]) -> Tuple[bool, bool, List[str], List[str], List[str]]:
    saw_eng, has_act, is_cons, lanes, parents, stagings, idx, n = False, False, False, [], [], [], 0, len(words)
    while idx < n:
        tok, low = words[idx], words[idx].replace("\\", "/").lower()
        if (nxt := _handle_flag_pair(words, idx, low, tok, lanes, parents, stagings)) is not None:
            idx = nxt
            continue
        saw_eng = saw_eng or bool(_WIN32_2PC_CMD_RE.search(low))
        if low in _ACTION_2PC_FLAGS or low.startswith(_ACTION_2PC_EQ):
            has_act, is_cons = True, is_cons or low == "--consolidate-sublanes" or low.startswith("--consolidate-sublanes=")
        idx += 1
    return (saw_eng and has_act), is_cons, lanes, parents, stagings


def _verify_sublane_tensor_if_needed(rc: Path, entry: Path, sub_id: str, skip_active_tensor: bool) -> Dict[str, Any]:
    if skip_active_tensor:
        return {}
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
    from _internal.win32_2pc_engine.tensor_session_guard import verify_active_tensor_session
    try:
        verify_active_tensor_session(rc, entry.resolve(), lane_id=sub_id)
        return {}
    except (TwoPhaseCommitError, ValueError, OSError) as exc:
        return {"decision": "deny", "reason_code": "ACTIVE_TENSOR_SESSION_UNAPPROVED", "reason": f"Sub-lane '{sub_id}' bloccata: {exc}"}


def _verify_single_sublane_entry(rc: Path, entry: Path, norm_p: str, conv_id: str, *, skip_active_tensor: bool = False) -> Dict[str, Any]:
    from _internal.nk_common.io import is_reparse_entry
    if not entry.is_dir():
        return {}
    if is_reparse_entry(entry):
        return _lane_denied(entry.name, conv_id, f"reparse_sublane:{entry}")
    try:
        sub_id = validate_lane_id(entry.name)
    except ValueError:
        return {}
    if sub_id == norm_p or not (sub_id.startswith(f"{norm_p}_") or sub_id.startswith(f"{norm_p}-")):
        return {}
    if conv_id and not (res := _safe_verify_lane(rc, sub_id, conv_id))[0]:
        return _lane_denied(sub_id, conv_id, res[1])
    return _verify_sublane_tensor_if_needed(rc, entry, sub_id, skip_active_tensor)


def _check_consolidate_sublanes_gate(rc: Path, parent_lane: str, conv_id: str, *, merge_only: bool = False) -> Dict[str, Any]:
    from _internal.nk_common.io import LANE_CONTAINER_DIRNAME, is_reparse_entry
    try:
        norm_p = validate_lane_id(parent_lane)
    except ValueError as exc:
        return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": str(exc)}
    raw_stg, lanes_dir = rc / ".staging", rc / ".staging" / LANE_CONTAINER_DIRNAME
    if is_reparse_entry(raw_stg) or is_reparse_entry(lanes_dir):
        return _lane_denied(parent_lane, conv_id, f"reparse_lanes:{lanes_dir}")
    if not lanes_dir.is_dir():
        return {}
    return next((den for e in sorted(lanes_dir.iterdir(), key=lambda p: p.name.lower()) if (den := _verify_single_sublane_entry(rc, e, norm_p, conv_id, skip_active_tensor=merge_only))), {})


def _validate_2pc_staging_arg(rc: Path, raw_stg: str, conv_id: str) -> Tuple[Optional[str], Dict[str, Any]]:
    from _internal.nk_common.io import is_reparse_entry
    if not raw_stg.strip():
        return None, {}
    if "\x00" in raw_stg or ".." in raw_stg.replace("\\", "/").split("/"):
        return None, _lane_denied(raw_stg, conv_id, "staging_path_traversal")
    p_raw = Path(raw_stg)
    cand_lex = Path(os.path.normpath(str(p_raw if p_raw.is_absolute() else (rc / p_raw))))
    cur = cand_lex
    while True:
        if is_reparse_entry(cur):
            return None, _lane_denied(raw_stg, conv_id, f"reparse_point:{cur}")
        if cur == rc or cur.parent == cur:
            break
        cur = cur.parent
    if is_reparse_entry(rc / ".staging"):
        return None, _lane_denied(raw_stg, conv_id, "reparse_point:.staging")
    return extract_lane_id_from_path(cand_lex) or extract_lane_id_from_path(raw_stg), {}


def _parse_tensor_input_json(raw_inp: str, roots: Sequence[Path]) -> Tuple[Optional[Dict[str, Any]], str]:
    """Parsa --input JSON (inline o file path) con verifica is_reparse_entry prima della lettura."""
    from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
    if not (s := (raw_inp or "").strip()):
        return None, "empty_tensor_input"
    try:
        if s.startswith("{"):
            raw_txt = s
        else:
            cands = [Path(s)] if Path(s).is_absolute() else [r / s for r in roots]
            if (bad := next((c for c in cands if is_reparse_entry(c) or is_reparse_entry(c.parent)), None)) is not None:
                return None, f"reparse_point_input:{bad}"
            if (picked := next((c for c in cands if c.is_file()), None)) is None:
                return None, f"unreadable_input_file:{s}"
            raw_txt = picked.read_text(encoding="utf-8-sig")
        parsed = json.loads(raw_txt, object_pairs_hook=lambda p: no_dup_pairs_hook(p, exc_cls=ValueError))
    except (OSError, ValueError) as exc:
        return None, f"invalid_input_json:{exc}"
    return (parsed, "") if isinstance(parsed, dict) else (None, "input_json_not_object")


def _parse_tensor_cli_inputs(words: Sequence[str], roots: Sequence[Path], step: str, conv_id: str) -> Tuple[Dict[str, Any], bool, Dict[str, Any]]:
    inp_data, has_inp = {}, False
    for raw_iv in _extract_cli_flag_vals(words, ("--input",)):
        parsed, err = _parse_tensor_input_json(raw_iv, roots)
        if parsed is None:
            return {}, False, _lane_denied(step, conv_id, err)
        inp_data, has_inp = parsed, True
    return inp_data, has_inp, {}


def _check_tensor_register_owner(words: Sequence[str], inp_data: Dict[str, Any], conv_id: str) -> Dict[str, Any]:
    if (bad_ov := next((ov for ov in _extract_cli_flag_vals(words, ("--owner-cid",)) if ov != conv_id), None)) is not None:
        return _lane_denied("lane-register", conv_id, f"owner_cid_mismatch:{bad_ov}")
    return next((_lane_denied("lane-register", conv_id, f"input_{k}_mismatch:{iv}") for k in ("owner_cid", "conversation_id", "parent_cid") if (iv := inp_data.get(k)) and str(iv).strip() != conv_id), {})


def _is_non_owner_claim_ok(step: str, lanes: Sequence[str], has_inp: bool, inp_data: Dict[str, Any], conv_id: str) -> bool:
    cid = inp_data.get("child_cid") or inp_data.get("conv_id") or inp_data.get("conversation_id")
    return step == "lane-claim" and bool(lanes) and has_inp and not bool(inp_data.get("refresh")) and isinstance(cid, str) and cid.strip() == conv_id


def _verify_tensor_non_register_lanes(words: Sequence[str], roots: Sequence[Path], step: str, inp_data: Dict[str, Any], has_inp: bool, conv_id: str) -> Dict[str, Any]:
    inp_ln = str(inp_data.get("lane_id") or "").strip() if has_inp else ""
    lanes = list(dict.fromkeys(_extract_cli_flag_vals(words, ("--lane-id",)) + ([inp_ln] if inp_ln else [])))
    if _is_non_owner_claim_ok(step, lanes, has_inp, inp_data, conv_id):
        return {}
    return next((_lane_denied(ln, conv_id, res[1]) for rc in roots for ln in (lanes or [""]) if not (res := _safe_verify_lane(rc, ln, conv_id))[0]), {})


def _check_tensor_lane_segment_ownership(words: Sequence[str], project_root: Path, conv_id: str, extract_roots_fn: Any) -> Dict[str, Any]:
    if not conv_id or not any(_TENSOR_RSI_CMD_RE.search(w.replace("\\", "/").lower()) for w in words):
        return {}
    steps = _extract_cli_flag_vals(words, ("--step",))
    if (step := steps[-1].lower() if steps else "") not in _TENSOR_LANE_STEPS:
        return {}
    roots = list(extract_roots_fn(list(words), project_root)) or [project_root]
    inp_data, has_inp, den = _parse_tensor_cli_inputs(words, roots, step, conv_id)
    if den or step == "lane-register":
        return den or _check_tensor_register_owner(words, inp_data, conv_id)
    return _verify_tensor_non_register_lanes(words, roots, step, inp_data, has_inp, conv_id)


_check_tensor_rsi_lane_cli = _check_tensor_lane_segment_ownership


def _collect_2pc_staging_lanes(rc: Path, stagings: Sequence[str], conv_id: str) -> Tuple[List[str], Dict[str, Any]]:
    stg_lanes: List[str] = []
    for raw_stg in stagings:
        st_ln, den = _validate_2pc_staging_arg(rc, raw_stg, conv_id)
        if den:
            return [], den
        if st_ln and st_ln not in stg_lanes:
            stg_lanes.append(st_ln)
    return stg_lanes, {}


def _verify_2pc_root(rc: Path, base_lanes: Sequence[str], lanes: Sequence[str], parents: Sequence[str], stagings: Sequence[str], is_cons: bool, conv_id: str, *, merge_only: bool = False) -> Dict[str, Any]:
    stg_lanes, den = _collect_2pc_staging_lanes(rc, stagings, conv_id)
    if den:
        return den
    if conv_id and (den := next((_lane_denied(ln, conv_id, res[1]) for ln in dict.fromkeys(list(base_lanes) + stg_lanes) if not (res := _safe_verify_lane(rc, ln, conv_id))[0]), {})):
        return den
    p_ln = (parents or lanes or stg_lanes)[-1] if (is_cons and (parents or lanes or stg_lanes)) else ""
    return _check_consolidate_sublanes_gate(rc, p_ln, conv_id, merge_only=merge_only) if p_ln else {}


def _check_2pc_segment_ownership(tail: Sequence[str], project_root: Path, conv_id: str, extract_roots_fn: Any) -> Dict[str, Any]:
    is_2pc, is_cons, lanes, parents, stagings = _scan_2pc_cli_flags(tail)
    if not is_2pc:
        return {}
    merge_only = is_cons and _is_merge_only_consolidate_words(tail)
    base_lanes = [x for x in dict.fromkeys(lanes + parents) if x]
    return next((den for rc in extract_roots_fn(list(tail), project_root) if (den := _verify_2pc_root(rc, base_lanes, lanes, parents, stagings, is_cons, conv_id, merge_only=merge_only))), {})


def _check_conv_id_flag(tail: Sequence[str], conv_id: str) -> Dict[str, Any]:
    return next(({"decision": "deny", "reason_code": "CONVERSATION_ID_MISMATCH", "reason": f"CLI --conversation-id {cv!r} != {conv_id!r}."} for cv in (_extract_cli_flag_vals(tail, ("--conversation-id",)) if conv_id else ()) if cv and cv != conv_id), {})


def _check_segment_cli_ownership(seg: str, project_root: Path, conv_id: str, extract_roots_fn: Any) -> Dict[str, Any]:
    from _internal.nk_hook_gate.shell_tokenize import _malformed_quotes_denial, _norm_cmd_verb, _tokenize_shell_tokens
    if not seg.strip():
        return {}
    if (toks := _tokenize_shell_tokens(seg)) is None:
        return _malformed_quotes_denial() if any(m in seg.replace("\\", "/").lower() for m in _CLI_QUOTE_GUARD_MARKERS) else {}
    words = [u for _, u, _ in toks]
    first_idx = 1 if len(words) > 1 and words[0] == "&" else 0
    if first_idx >= len(words) or _norm_cmd_verb(words[first_idx]) in _IGNORED_CLI_VERBS:
        return {}
    tail = words[first_idx:]
    return _check_conv_id_flag(tail, conv_id) or _check_2pc_segment_ownership(tail, project_root, conv_id, extract_roots_fn) or _check_tensor_lane_segment_ownership(tail, project_root, conv_id, extract_roots_fn)


def check_cli_conv_id_and_lane_ownership(cmd_deobf: str, project_root: Path, conv_id: str, extract_roots_fn: Any) -> Dict[str, Any]:
    """Verifica quote CLI, --conversation-id, ownership lane 2PC/consolidate e tensor_rsi lane."""
    from _internal.nk_hook_gate.shell_tokenize import _split_shell_segments, _unwrap_shell_subcommands
    return next((den for cand in (cmd_deobf, *_unwrap_shell_subcommands(cmd_deobf)) for seg in (_split_shell_segments(cand) or [cand]) if (den := _check_segment_cli_ownership(seg, project_root, conv_id, extract_roots_fn))), {})


def _verify_mcp_lane_ownership(root_cand: Path, raw_lane: Optional[str], conv_id: str) -> Dict[str, Any]:
    if not raw_lane:
        return {}
    if not conv_id:
        return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato alla lane '{raw_lane}' (conversation_id mancante)."}
    ok, code = _safe_verify_lane(root_cand, raw_lane, conv_id)
    return {} if ok else {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato alla lane '{raw_lane}' ({code})."}


def _list_staged_rel_paths(stg_dir: Path, excl_lanes: bool) -> List[str]:
    """Elenca i percorsi relativi attivi in staging senza importare broker_proofs."""
    from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry
    from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest
    from _internal.win32_2pc_engine.constants import IGNORED_STAGING_SUFFIXES

    rels: List[str] = []
    for fp in sorted(stg_dir.rglob("*")):
        if not fp.is_file() or "__pycache__" in fp.parts:
            continue
        rel = fp.relative_to(stg_dir)
        if (excl_lanes and is_lane_container_entry(rel.parts)) or rel.as_posix() in (".gitkeep", ".deleted_files.json") or fp.suffix.lower() in IGNORED_STAGING_SUFFIXES:
            continue
        rels.append(rel.as_posix())
    del_man = stg_dir / ".deleted_files.json"
    if is_reparse_entry(del_man):
        raise ValueError(f"Reparse point vietato su .deleted_files.json: {del_man}")
    if del_man.is_file():
        rels.extend(parse_deleted_files_manifest(del_man))
    return rels


def _is_mcp_promote_tier_a(root_cand: Path, raw_lane: Optional[str], raw_stg: Optional[str]) -> bool:
    from _internal.win32_2pc_engine.tier_classifier import _classify_single_path, _is_hub_repository_root, _normalize_clean_rel, classify_staging_tier

    stg_dir, eff_lane = resolve_staging_dir(root_cand, lane_id=raw_lane, staging_dir=raw_stg)
    rels = _list_staged_rel_paths(stg_dir, excl_lanes=(eff_lane is None and stg_dir.name == ".staging")) if stg_dir.is_dir() else []
    if not rels:
        return False
    is_hub = _is_hub_repository_root(root_cand)
    if any(_classify_single_path(*_normalize_clean_rel(r), set(), is_hub=is_hub)[0] != "TIER_A" for r in rels):
        return False
    return (not any(r.lower().endswith(".py") for r in rels)) if is_hub else (str(classify_staging_tier(root_cand, rels, staging_dir=stg_dir).get("effective_tier")) == "TIER_A")


def _verify_mcp_slot_if_needed(root_cand: Path, raw_lane: Optional[str], raw_stg: Optional[str]) -> None:
    if not _is_mcp_promote_tier_a(root_cand, raw_lane, raw_stg):
        _resolve_and_verify_pair(root_cand, raw_lane, raw_stg)


def _verify_mcp_sovereign_promote(mcp_args: Dict[str, Any], project_root: Path, conv_id: str) -> Dict[str, Any]:
    """Verifica Tensor-RSI slot (solo TIER_B+) e lane ownership per nk_promote_and_refreeze."""
    if mcp_args.get("dry_run") is True:
        return {}
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError

    raw_root = str(mcp_args.get("repo_root") or mcp_args.get("root") or "").strip()
    raw_lane = str(mcp_args.get("lane_id") or mcp_args.get("parent_lane") or "").strip() or None
    raw_stg = str(mcp_args.get("staging_dir") or mcp_args.get("stage_dir") or "").strip() or None
    root_cand = _canonical_path(_resolve_target_path(raw_root, project_root)) if raw_root else _resolve_effective_hub_root(project_root)
    if lane_den := _verify_mcp_lane_ownership(root_cand, raw_lane, conv_id):
        return lane_den
    try:
        _verify_mcp_slot_if_needed(root_cand, raw_lane, raw_stg)
    except (TwoPhaseCommitError, ValueError, OSError) as exc:
        return {"decision": "deny", "reason_code": "ACTIVE_TENSOR_SESSION_UNAPPROVED", "reason": f"Promozione staging MCP bloccata: {exc}"}
    return {}
