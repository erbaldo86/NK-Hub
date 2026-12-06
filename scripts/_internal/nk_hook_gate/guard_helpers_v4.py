# -*- coding: utf-8 -*-
"""Helper compatti v4 (pure stdlib -S) per hardening HookGate, ownership 2PC e tensor_rsi."""

from __future__ import annotations

import json, os, re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .ast_alias_guard import (
    _GOV_ENV_HINT_EXACT, _GOV_ENV_HINT_PREFIXES, _OS_DIRECT_MUT_NAMES, _PATH_CLS_NAMES, _PATH_LIKE_CALL_NAMES,
    _bound_expr_has_path_like, _call_fn_lower, _collect_string_hints, _expr_references_alias, _get_call_name,
    _is_direct_mut_call, _is_mod_receiver, _is_path_like_receiver, _is_readonly_mode_str, _lower_set,
    _symtab_has_path_like, check_inline_env_tamper, collect_ast_extra_aliases,
    collect_ast_import_aliases, is_benign_str_replace_call, resolve_call_mutation_targets_v4,
    symtab_binds_mut_fn, symtab_binds_open_fn,
)

_PY_CM_FLAG_RE = re.compile(r"^-[bdeiopqrsuvx]*(?:c.*|m)$", re.IGNORECASE)
_PROMPT_FLAG_EQ_SCAN_RE = re.compile(r"(--(?:prompt-text|prompt|text|content|message|reason))(\s+|=)([\"'])", re.IGNORECASE)
_SAFE_PS_ENV_ALLOWLIST = frozenset(("PYTHONUTF8", "NK_MODEL_PROFILE", "PYTHONDONTWRITEBYTECODE"))
_SAFE_PS_ENV_ASSIGN_RE = re.compile(r"^\s*\$(?:env:([A-Za-z0-9_]+)|\{env:([A-Za-z0-9_]+)\})\s*=\s*(.+?)\s*$", re.IGNORECASE)
_PS_SIMPLE_LIT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_SKIP_2PC_FLAGS = frozenset(("--milestone", "--override-reason", "--governance-token", "--sandbox-report", "--root", "--repo-root", "--base-seq"))
_ACTION_2PC_FLAGS = frozenset(("--promote-staging", "--commit-train", "--consolidate-sublanes", "--quarantine-staging"))
_ACTION_2PC_EQ = tuple(f + "=" for f in _ACTION_2PC_FLAGS)
_OTHER_PROMOTE_FLAGS = frozenset(("--promote-staging", "--commit-train", "--broker-promote-stdin"))
_OTHER_PROMOTE_EQ = tuple(f + "=" for f in _OTHER_PROMOTE_FLAGS)
_IGNORED_CLI_VERBS = frozenset(("rg", "ripgrep", "grep", "egrep", "fgrep", "select-string", "echo", "write-output", "printf"))
_TENSOR_RSI_CMD_RE = re.compile(r"(?:^|[/\\.])tensor_rsi(?:\.py)?$", re.IGNORECASE)
_TENSOR_LANE_STEPS = frozenset(("lane-register", "lane-claim", "lane-authorize-child", "lane-release"))
_CLI_QUOTE_GUARD_MARKERS = ("win32_2pc_engine", "tensor_rsi", "nk_session_handoff", "nk_session_bootstrap")

def is_safe_ps_env_assignment_seg(seg: str) -> bool:
    """True solo se seg e un singolo assegnamento PowerShell $env:<ALLOWLIST> = <letterale>."""
    from _internal.nk_hook_gate.shell_tokenize import _tokenize_shell_tokens
    m = _SAFE_PS_ENV_ASSIGN_RE.match(seg or "")
    if not m or (m.group(1) or m.group(2) or "").upper() not in _SAFE_PS_ENV_ALLOWLIST:
        return False
    rhs = m.group(3).strip()
    if not rhs or any(ch in rhs for ch in ("`", ";", "|", "&", "<", ">", "\n", "\r")) or "$(" in rhs or "${" in rhs:
        return False
    if _PS_SIMPLE_LIT_RE.fullmatch(rhs):
        return True
    toks = _tokenize_shell_tokens(rhs)
    return toks is not None and len(toks) == 1 and toks[0][2] and toks[0][0] == rhs

def _malformed_quotes_denial() -> Dict[str, Any]:
    return {"decision": "deny", "reason_code": "MALFORMED_SHELL_QUOTES", "reason": "Malformed/unbalanced shell quotes are blocked fail-closed."}

def check_unbalanced_quotes_fail_closed(cmd_deobf: str) -> Optional[Dict[str, Any]]:
    """Blocca fail-closed quote shell non bilanciate sui segmenti top-level di cmd_deobf."""
    from _internal.nk_hook_gate.shell_tokenize import _split_shell_segments, _tokenize_shell_tokens
    segs = (_split_shell_segments(cmd_deobf) or [cmd_deobf]) if (cmd_deobf and cmd_deobf.strip()) else ()
    return next((_malformed_quotes_denial() for s in segs if s.strip() and _tokenize_shell_tokens(s) is None), None)

def _extract_cli_flag_vals(words: Sequence[str], names: Tuple[str, ...]) -> List[str]:
    from _internal.nk_hook_gate.constants import _strip_wrapping_quotes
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
    from _internal.nk_common.lane_registry import verify_lane_access
    try:
        return verify_lane_access(repo_root, lane_id, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        return False, str(exc)

def _lane_denied(lane_id: str, conv_id: str, code: str) -> Dict[str, Any]:
    return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato alla lane '{lane_id}' per conversation_id={conv_id!r} ({code})."}

def _handle_flag_pair(words: Sequence[str], idx: int, low: str, tok: str, lanes: List[str], parents: List[str], stagings: List[str]) -> Optional[int]:
    from _internal.nk_hook_gate.constants import _strip_wrapping_quotes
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
    from _internal.nk_hook_gate.constants_patterns import _WIN32_2PC_CMD_RE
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

def _advance_2pc_skip_flag(low: str, idx: int) -> Optional[int]:
    if low in _SKIP_2PC_FLAGS or low in ("--lane-id", "--parent-lane", "--staging-dir", "--stage-dir"):
        return idx + 2
    if low.startswith(("--lane-id=", "--parent-lane=", "--staging-dir=", "--stage-dir=")) or any(low.startswith(f + "=") for f in _SKIP_2PC_FLAGS):
        return idx + 1
    return None

def _is_pure_consolidate_merge_only(words: Sequence[str]) -> bool:
    """True solo quando --consolidate-sublanes --merge-only e presente senza --promote-staging/--commit-train/--broker-promote-stdin."""
    from _internal.nk_hook_gate.constants_patterns import _WIN32_2PC_CMD_RE
    saw_eng, saw_cons, saw_merge, saw_other, idx, n = False, False, False, False, 0, len(words)
    while idx < n:
        low = words[idx].replace("\\", "/").lower()
        if (nxt := _advance_2pc_skip_flag(low, idx)) is not None:
            idx = nxt
            continue
        saw_eng = saw_eng or bool(_WIN32_2PC_CMD_RE.search(low))
        saw_cons = saw_cons or low == "--consolidate-sublanes" or low.startswith("--consolidate-sublanes=")
        saw_merge = saw_merge or low == "--merge-only"
        saw_other = saw_other or low in _OTHER_PROMOTE_FLAGS or low.startswith(_OTHER_PROMOTE_EQ)
        idx += 1
    return saw_eng and saw_cons and saw_merge and not saw_other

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

def _verify_single_sublane_entry(
    rc: Path, entry: Path, norm_p: str, conv_id: str, *, skip_active_tensor: bool = False,
) -> Dict[str, Any]:
    from _internal.nk_common.lane_paths import validate_lane_id
    from _internal.nk_common.staging_manifest import is_reparse_entry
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

def _check_consolidate_sublanes_gate(
    rc: Path, parent_lane: str, conv_id: str, *, merge_only: bool = False,
) -> Dict[str, Any]:
    from _internal.nk_common.lane_paths import validate_lane_id
    from _internal.nk_common.staging_manifest import LANE_CONTAINER_DIRNAME, is_reparse_entry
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
    from _internal.nk_common.lane_paths import extract_lane_id_from_path
    from _internal.nk_common.staging_manifest import is_reparse_entry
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
    from _internal.nk_common.staging_manifest import is_reparse_entry, no_dup_pairs_hook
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

def _verify_2pc_root(
    rc: Path, base_lanes: Sequence[str], lanes: Sequence[str], parents: Sequence[str],
    stagings: Sequence[str], is_cons: bool, conv_id: str, *, merge_only: bool = False,
) -> Dict[str, Any]:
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
    merge_only = is_cons and _is_pure_consolidate_merge_only(tail)
    base_lanes = [x for x in dict.fromkeys(lanes + parents) if x]
    return next((den for rc in extract_roots_fn(list(tail), project_root) if (den := _verify_2pc_root(rc, base_lanes, lanes, parents, stagings, is_cons, conv_id, merge_only=merge_only))), {})

def _check_conv_id_flag(tail: Sequence[str], conv_id: str) -> Dict[str, Any]:
    return next(({"decision": "deny", "reason_code": "CONVERSATION_ID_MISMATCH", "reason": f"CLI --conversation-id {cv!r} != {conv_id!r}."} for cv in (_extract_cli_flag_vals(tail, ("--conversation-id",)) if conv_id else ()) if cv and cv != conv_id), {})

def _check_segment_cli_ownership(seg: str, project_root: Path, conv_id: str, extract_roots_fn: Any) -> Dict[str, Any]:
    from _internal.nk_hook_gate.shell_tokenize import _norm_cmd_verb, _tokenize_shell_tokens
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
