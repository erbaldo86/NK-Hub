# -*- coding: utf-8 -*-
"""Pacchetto interno per gli strumenti transcript, FSM evidenze, CLI, AP/EARS e STE100 NK Hub Generation."""

from __future__ import annotations

import argparse
import json
import os
import pkgutil
import re
import sys
import types
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

__path__ = pkgutil.extend_path(__path__, __name__)

from _internal.nk_common import HALLUCINATED_SCRIPT_DENYLIST  # noqa: F401
from _internal.nk_common.command_ledger import verify_report_payload
from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.paths import resolve_workspace_root
from _internal.nk_common.prompt_linter_core import evaluate_ap_rules
from _internal.nk_transcript_tools.locate_and_compliance import (
    DELEGATION_TOOLS, DIRECT_TOOLS, READ_FILE_TOOLS, WRITE_BURST_TOOLS,
    _DELEGATION_TOOLS, _DIRECT_TOOLS, _READ_FILE_TOOLS, _WRITE_BURST_TOOLS,
    _get_runtime_temp_markers, _has_missing_path_error, _inspect_record_blind_reads_and_bursts,
    analyze_compliance, locate_transcript, parse_transcript_events,
)
from _internal.nk_transcript_tools.oracle_and_grounding import (
    INTENT_BRIEF_ID_RE, _collect_grounding_valid_scripts, _extract_call_id, _hash_target_files,
    _is_explicitly_negated_script_mention, _pop_correlated_tool_call, _strip_ste100_html_comments,
    classify_transcript_record, clean_tool_path, clean_tool_str, extract_tool_args, extract_tool_name,
    handle_oracle_lock, handle_report_conflict, is_user_turn_record, sha256_eol_matches,
    validate_intent_brief_id, verify_report_grounding, verify_ste100_compliance,
)

_CLAIM_RE = re.compile(r"(\bCONVERGED_OPTIMAL\b|\b\d+\s*/\s*\d+\s+PASS(?:ED)?\b|\b100(?:\.0+)?%\s*(?:PASS(?:ED)?|VERIFIED)\b|\ball\s+tests?\s+pass(?:ed|ing)?\b|\b0\s+fail(?:ed|ures?)\b|\bEXIT[_\s]+(?:CODE\s+)?0\b)", re.IGNORECASE)
_CLAIM_FENCE_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_CLAIM_INLINE_CODE_RE = re.compile(r"(`{1,3})([^`\n]+?)\1")
EXIT_CODE_RE = re.compile(r"(?:The\s+)?[Cc]ommand exited with code\s+(-?\d+)\b")
_JSON_EXIT_CODE_RE = re.compile(r'"(?:exit_code|returncode)"\s*:\s*(-?\d+)\b', re.IGNORECASE)
_EXITED_WITH_CODE_RE = re.compile(r"\bexited with code\s+(-?\d+)\b", re.IGNORECASE)
_EXIT_ZERO_RE = re.compile(r"((?:The\s+)?[Cc]ommand exited with code\s+0\b|\bexited with code\s+0\b|\"exit_code\"\s*:\s*0\b|\"returncode\"\s*:\s*0\b)", re.IGNORECASE)
_READ_FILE_OUTPUT_HEADER_RE = re.compile(r"(?:^|\n)(?:Showing lines \d+-\d+ of \d+\b|Partial read \(lines \d+-\d+ of \d+\)\.)")
_PASS_FALSE_RE = re.compile(r'("(?:pass|passed)"\s*:\s*false\b|\b(?:pass|passed)\s*:\s*false\b)', re.IGNORECASE)
_PASS_TRUE_RE = re.compile(r'("(?:pass|passed)"\s*:\s*true\b|\b(?:pass|passed)\s*:\s*true\b)', re.IGNORECASE)
_VERIFICATION_TARGETS = ("pytest", "rsi_convergence_engine", "ast_guard_validator", "dast_sandbox_runner", "nk_session_handoff")
_EARS_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("EVENT_DRIVEN", re.compile(r"\bQUANDO\b.+\bIL\s+SISTEMA\s+DEVE\b", re.IGNORECASE)),
    ("UNWANTED_BEHAVIOR", re.compile(r"\bSE\b.+(?:\bALLORA\s+)?\bIL\s+SISTEMA\s+DEVE\b", re.IGNORECASE)),
    ("STATE_DRIVEN", re.compile(r"\bMENTRE\b.+\bIL\s+SISTEMA\s+DEVE\b", re.IGNORECASE)),
    ("OPTIONAL_FEATURE", re.compile(r"\bDOVE\b.+\bIL\s+SISTEMA\s+DEVE\b", re.IGNORECASE)),
    ("UBIQUITOUS", re.compile(r"\bIL\s+SISTEMA\s+DEVE\b", re.IGNORECASE)),
)
_REQ_LINE_RE = re.compile(r"^(?:[-*+]\s+|\d+\.\s+)?(?:\*\*)?(R\d+)\b[:\s]*(.+)$")
CANONICAL_AP_TABLE: Dict[str, Dict[str, str]] = {
    "AP-1": {"code": "AP-1", "rule": "DIRETTO_OVERLOAD_FORBIDDEN", "severity": "CRITICAL", "description": "!diretto forbidden on prompts >1500 chars or >=2 phases."},
    "AP-2": {"code": "AP-2", "rule": "ROLE_FUSION_OR_MISSING_DELEGATION", "severity": "CRITICAL", "description": "Incompatible role fusion or missing subagent delegation on large prompt."},
    "AP-2b": {"code": "AP-2b", "rule": "BUILDER_WRITE_TOOLS_REGISTRATION", "severity": "HIGH", "description": "Missing define_subagent(..., EnableWriteTools=True) or self for Builder (G3-01)."},
    "AP-3": {"code": "AP-3", "rule": "STAGING_2PC_BYPASS", "severity": "CRITICAL", "description": "Writes to src_app/ or tests/ without .staging/ and win32_2pc_engine.py."},
    "AP-4": {"code": "AP-4", "rule": "GOODHART_LOOP_WITHOUT_ORACLE_LOCK", "severity": "CRITICAL", "description": "Goodhart loop ('until 100% PASS') in same turn without oracle-lock."},
    "AP-5": {"code": "AP-5", "rule": "EXTERNAL_RSI_MISSING_ROOT", "severity": "HIGH", "description": "rsi_convergence_engine.py --verify missing --root on external project."},
    "AP-6": {"code": "AP-6", "rule": "MULTI_PHASE_WITHOUT_STOP_GATE", "severity": "HIGH", "description": ">=3 macro-phases in single turn without STOP_GATE or oracle-lock."},
    "AP-7": {"code": "AP-7", "rule": "UNSHARDED_WEB_RESEARCH_BURST", "severity": "MEDIUM", "description": "Simultaneous search_web + tavily >10 queries without research subagent sharding."},
    "AP-8": {"code": "AP-8", "rule": "HOLDOUT_SET_B_LEAK_TO_BUILDER", "severity": "CRITICAL", "description": "Holdout Set B secret test cases leaked to Builder prompt."},
    "AP-9": {"code": "AP-9", "rule": "IMPROPER_ENV_CAPSULE_IN_USER_PROMPT", "severity": "HIGH", "description": "Improper <env_capsule> in initial user prompt without !diretto or invoke_subagent."},
    "AP-10": {"code": "AP-10", "rule": "PASSIVE_SLASH_COMMAND_SUGGESTION", "severity": "HIGH", "description": "Passive suggestion to manually type /goal, /boost, /plan or /implementation instead of autonomous activation."},
    "AP-11": {"code": "AP-11", "rule": "CANARY_HOLDOUT_LEAK", "severity": "CRITICAL", "description": "Holdout canary leak detected in outbound prompt ([RULE-ORACLE-LOCK])."},
    "AP-12": {"code": "AP-12", "rule": "STATE_HANDOFF_IMPERATIVE_LEAK", "severity": "CRITICAL", "description": "STATE_HANDOFF_IMPERATIVE_LEAK: Imperative directive or intrinsic protocol leak inside Passive Session State Handoff."},
    "AP-13": {"code": "AP-13", "rule": "STATE_HANDOFF_COGNITIVE_TUNNELING", "severity": "CRITICAL", "description": "STATE_HANDOFF_COGNITIVE_TUNNELING: Prescriptive track or option menu detected inside Passive Session State Handoff."},
    "AP-14": {"code": "AP-14", "rule": "TRANSIENT_TASK_AND_TRANSCRIPT_CONTAMINATION", "severity": "CRITICAL", "description": "TRANSIENT_TASK_AND_TRANSCRIPT_CONTAMINATION: Raw transcript JSONL, tool-call dumps, or transient task chatter leaked inside handoff."},
    "AP-15": {"code": "AP-15", "rule": "UNGUARDED_PII_AND_LIVE_ENDPOINT_EXPOSURE", "severity": "CRITICAL", "description": "UNGUARDED_PII_AND_LIVE_ENDPOINT_EXPOSURE: Unredacted PII, secrets, DSN credentials, or live external endpoints inside handoff or brief scope."},
    "AP-16": {"code": "AP-16", "rule": "UNCLOSED_FENCE_SPOOF", "severity": "CRITICAL", "description": "UNCLOSED_FENCE_SPOOF: Unclosed code fence or non-conforming HANDOFF_V2 wire envelope."},
}
_SOVEREIGN_MCP_SERVERS = frozenset(("nk-sovereign-mcp", "nk-gate_nk-sovereign-mcp"))
_SOVEREIGN_MCP_PREFIXES = ("mcp_nk-sovereign-mcp", "mcp_nk-gate_nk-sovereign-mcp")
_VERIFICATION_MCP_TOOLS = frozenset(("nk_verify_nvme", "nk_promote_and_refreeze", "nk_tensor_rsi_step"))
_MCP_TARGET_ALIASES = {"nk_promote_and_refreeze": "win32_2pc_engine", "sovereign_promote_2pc": "win32_2pc_engine", "nk_preflight_status": "nk_session_bootstrap", "nk_tensor_rsi_step": "tensor_rsi"}
_NVME_ACTION_TARGETS = {"ast_guard": "ast_guard_validator", "pytest_isolated": "pytest", "dast_sandbox": "dast_sandbox_runner", "rsi_convergence": "rsi_convergence_engine", "mutation_gate": "builder_mutation_gate"}
_DEFAULT_LOCK_TARGETS = {"oracle_lock_holdout.json": ("nk_tracking", "oracle_holdout"), "governance_lock.json": ("scripts",)}


def _strip_claim_code_spans(text: str) -> str:
    """Rimuove blocchi fenced e span inline prima di cercare claim."""
    return _CLAIM_INLINE_CODE_RE.sub(" ", _CLAIM_FENCE_RE.sub(" ", text or ""))


def is_read_file_output(text: str, correlated_tool: str = "") -> bool:
    """Determina se un testo proviene da read_file per esentarlo dal check exit code."""
    if correlated_tool in _READ_FILE_TOOLS:
        return True
    if not text:
        return False
    return "File Path: `file:///" in text or bool(_READ_FILE_OUTPUT_HEADER_RE.search(text))


def extract_command_exit_code(text: str, correlated_tool: str = "") -> Optional[int]:
    """Estrae l'exit code di un comando shell ignorando letture file."""
    if not text or is_read_file_output(text, correlated_tool=correlated_tool) or (correlated_tool and correlated_tool != "run_command"):
        return None
    for pat in (EXIT_CODE_RE, _JSON_EXIT_CODE_RE, _EXITED_WITH_CODE_RE):
        if m := pat.search(text):
            return int(m.group(1))
    return None


def lint_prompt_text(prompt_text: str, mode: str = "auto") -> Tuple[Dict[str, Any], int]:
    """Verifica gli anti-pattern canonici AP-1..AP-13 e AP-2b."""
    res = evaluate_ap_rules(prompt_text, mode=mode)
    return res, (0 if res["passed"] else 1)


def _collect_ears_candidates(text: str) -> List[Tuple[str, str]]:
    """Estrae i candidati requisito numerati o per riga dal testo Markdown."""
    raw_lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    prose_lines = [ln for ln in raw_lines if not ln.startswith("#") and not ln.startswith("```")]
    candidates = [(m.group(1), m.group(2).strip()) for ln in prose_lines if (m := _REQ_LINE_RE.match(ln))]
    return candidates if candidates else [(f"L{idx}", ln) for idx, ln in enumerate(prose_lines, start=1)]


def lint_ears_requirements(text: str) -> Dict[str, Any]:
    """Valida i requisiti in sintassi EARS italiana."""
    req_candidates, violations, valid_reqs, matched_patterns = _collect_ears_candidates(text), [], [], []
    if not req_candidates:
        violations.append({"id": "EARS-EMPTY", "requirement_id": "NONE", "message": "Nessun requisito trovato nel testo fornito."})
    else:
        for req_id, req_text in req_candidates:
            matched_type = next((p_name for p_name, p_regex in _EARS_PATTERNS if p_regex.search(req_text)), "")
            if matched_type:
                valid_reqs.append({"requirement_id": req_id, "pattern": matched_type, "text": req_text})
                matched_patterns.append(matched_type)
            else:
                violations.append({"id": "EARS-01", "requirement_id": req_id, "message": f"Requisito {req_id} non conforme ai pattern EARS italiani ('IL SISTEMA DEVE'): {req_text}"})
    passed = not violations and len(valid_reqs) > 0
    return {"status": "PASS" if passed else "ADVISORY", "passed": passed, "valid": passed, "total_requirements": len(req_candidates), "ears_compliant_count": len(valid_reqs), "valid_count": len(valid_reqs), "violations_count": len(violations), "violations": violations, "advisories": violations, "matched_patterns": matched_patterns, "requirements": valid_reqs}


def _classify_command_targets(command_line: str) -> List[str]:
    """Associa una riga di comando invocata ai target canonici della FSM evidenze."""
    low = (command_line or "").lower()
    matched = [tgt for tgt in _VERIFICATION_TARGETS if tgt in low]
    return matched if matched else ["general_cmd"]


def _is_sovereign_mcp_event(corr_tool: str, corr_args: Any) -> bool:
    """Riconosce esclusivamente chiamate/output del server nk-sovereign-mcp."""
    t_low = str(corr_tool or "").strip().lower()
    if t_low.startswith(_SOVEREIGN_MCP_PREFIXES):
        return True
    if t_low != "call_mcp_tool" or not isinstance(corr_args, Mapping):
        return False
    for key in ("ServerName", "server_name", "serverName", "server"):
        if val := corr_args.get(key):
            return str(val).strip().lower() in _SOVEREIGN_MCP_SERVERS
    return False


def _unwrap_mcp_payload(obj: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(obj, dict):
        return None
    if "report_signature" in obj or ("tool_name" in obj and "status" in obj):
        return obj
    if isinstance(content := obj.get("content"), list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                if (inner := _extract_mcp_receipt_json(item["text"])) is not None:
                    return inner
    return obj


def _extract_mcp_receipt_json(txt: str) -> Optional[Dict[str, Any]]:
    """Estrae un dizionario ricevuta JSON dall'output testuale di un tool MCP."""
    if not (raw := (txt or "").strip()):
        return None
    if raw.startswith("{"):
        try:
            if (unwrapped := _unwrap_mcp_payload(json.loads(raw, object_pairs_hook=no_dup_pairs_hook))) is not None:
                return unwrapped
        except (ValueError, TypeError):
            pass
    dec, idx, fallback = json.JSONDecoder(object_pairs_hook=no_dup_pairs_hook), 0, None
    for _ in range(10):
        if (pos := raw.find("{", idx)) == -1:
            break
        try:
            parsed, _ = dec.raw_decode(raw, pos)
            if (cand := _unwrap_mcp_payload(parsed)) is not None:
                if "report_signature" in cand:
                    return cand
                fallback = fallback or cand
        except (ValueError, TypeError):
            pass
        idx = pos + 1
    return fallback


def _extract_invoked_mcp_tool(corr_tool: str, corr_args: Any) -> str:
    t_low = str(corr_tool or "").strip().lower()
    if t_low == "call_mcp_tool" and isinstance(corr_args, Mapping):
        for k in ("ToolName", "tool_name", "mcp_tool_name", "mcpToolName"):
            if val := str(corr_args.get(k) or "").strip().lower():
                return val
        return ""
    for pfx in ("mcp_nk-gate_nk-sovereign-mcp_", "mcp_nk-sovereign-mcp_"):
        if t_low.startswith(pfx):
            return t_low[len(pfx) :]
    return "" if t_low == "call_mcp_tool" else t_low


def _resolve_mcp_matched_targets(rec_tool: str, action: str) -> List[str]:
    matched: List[str] = []
    if rec_tool == "nk_verify_nvme" and action in _NVME_ACTION_TARGETS:
        matched.append(_NVME_ACTION_TARGETS[action])
    elif rec_tool in _MCP_TARGET_ALIASES:
        matched.append(_MCP_TARGET_ALIASES[rec_tool])
    if rec_tool in _VERIFICATION_TARGETS and rec_tool not in matched:
        matched.append(rec_tool)
    return matched


def _classify_mcp_targets(receipt: Optional[Mapping[str, Any]], corr_tool: str, corr_args: Any) -> List[str]:
    """Mappa i soli campi firmati della ricevuta nk-sovereign-mcp sui target canonici FSM."""
    _ = corr_args
    rec_tool = str(receipt.get("tool_name", "")).strip().lower() if isinstance(receipt, Mapping) else ""
    rec_det = receipt.get("details") if isinstance(receipt, Mapping) else None
    action = str(rec_det.get("action", "")).strip().lower() if isinstance(rec_det, Mapping) else ""
    if matched := _resolve_mcp_matched_targets(rec_tool, action):
        return matched
    fallback = (rec_tool or str(corr_tool or "") or "sovereign_mcp").strip().lower()
    return [fallback] if fallback else ["sovereign_mcp"]


def _record_target_outcome(
    target_states: Dict[str, Dict[str, Any]], targets: List[str], *, failed: bool, exit_code: int, pass_false: bool,
) -> None:
    """Aggiorna in modo uniforme la FSM per-target su successo o fallimento."""
    for tgt in targets:
        target_states[tgt] = {"passed": not failed, "last_exit_code": exit_code if failed else 0, "unresolved_failure": failed, "unresolved_pass_false": pass_false if failed else False, "runs": int(target_states.get(tgt, {}).get("runs", 0)) + 1}


def _is_sovereign_receipt_valid(receipt: Mapping[str, Any], ev: Dict[str, Any], eff_root: Path, expected_stg_sha: Optional[str]) -> bool:
    ok_sig, _ = verify_report_payload("mcp", receipt, eff_root, expected_stg_sha)
    rec_tool, invoked_tool, raw_ec = str(receipt.get("tool_name") or "").strip().lower(), _extract_invoked_mcp_tool(ev["corr_tool"], ev.get("corr_args")), receipt.get("exit_code")
    return bool(ok_sig and rec_tool and (not invoked_tool or rec_tool == invoked_tool) and (not isinstance(raw_ec, bool) and raw_ec == 0) and str(receipt.get("status") or "").strip().upper() == "OK" and receipt.get("passed") is not False)


def _evaluate_sovereign_mcp_event(ev: Dict[str, Any], eff_root: Path, expected_stg_sha: Optional[str]) -> Tuple[bool, List[str], int]:
    """Verifica fail-closed ricevuta HMAC 'mcp', coerenza tool_name e stato OK/exit_code==0."""
    receipt = _extract_mcp_receipt_json(ev["output_text"])
    targets = _classify_mcp_targets(receipt, ev["corr_tool"], ev.get("corr_args"))
    if receipt is None:
        return True, targets, 1
    if _is_sovereign_receipt_valid(receipt, ev, eff_root, expected_stg_sha):
        return False, targets, 0
    raw_ec = receipt.get("exit_code")
    return True, targets, (raw_ec if (isinstance(raw_ec, int) and not isinstance(raw_ec, bool) and raw_ec != 0) else 1)


def _evaluate_run_command_event(ev: Dict[str, Any], target_states: Dict[str, Dict[str, Any]]) -> Optional[bool]:
    corr_tool, corr_cmd, txt = ev["corr_tool"], ev["corr_cmd"], ev["output_text"]
    exit_code = extract_command_exit_code(txt, correlated_tool=corr_tool)
    has_ez, has_nz, has_pf = (exit_code == 0) or bool(_EXIT_ZERO_RE.search(txt)), exit_code is not None and exit_code != 0, bool(_PASS_FALSE_RE.search(txt))
    has_pt = bool(_PASS_TRUE_RE.search(txt)) and not has_pf
    if not (has_ez or has_nz or has_pf or has_pt):
        return None
    cmd_failed = has_nz or has_pf
    _record_target_outcome(target_states, _classify_command_targets(corr_cmd), failed=cmd_failed, exit_code=(exit_code if exit_code is not None else 1), pass_false=has_pf)
    return False if cmd_failed else (True if has_ez else None)


def _eval_sovereign_tool_outcome(ev: Dict[str, Any], target_states: Dict[str, Dict[str, Any]], eff_root: Path, expected_stg_sha: Optional[str]) -> Optional[bool]:
    cmd_failed, targets, err_ec = _evaluate_sovereign_mcp_event(ev, eff_root, expected_stg_sha)
    _record_target_outcome(target_states, targets, failed=cmd_failed, exit_code=err_ec, pass_false=False)
    if cmd_failed:
        return False
    rec = _extract_mcp_receipt_json(ev["output_text"])
    return True if (isinstance(rec, Mapping) and str(rec.get("tool_name") or "").strip().lower() in _VERIFICATION_MCP_TOOLS) else None


def _evaluate_tool_event(ev: Dict[str, Any], target_states: Dict[str, Dict[str, Any]], eff_root: Path, expected_stg_sha: Optional[str]) -> Optional[bool]:
    """Valuta un singolo evento tool (MCP HMAC o run_command); None se irrilevante o non di verifica."""
    corr_tool = ev["corr_tool"]
    if is_read_file_output(ev["output_text"], correlated_tool=corr_tool):
        return None
    if _is_sovereign_mcp_event(corr_tool, ev.get("corr_args")):
        return _eval_sovereign_tool_outcome(ev, target_states, eff_root, expected_stg_sha)
    return _evaluate_run_command_event(ev, target_states) if (not corr_tool or corr_tool == "run_command") else None


def _build_evidence_summary(target_states: Dict[str, Dict[str, Any]], final_msg: str, verified_exit_zero: bool, last_command_failed: bool) -> Tuple[Dict[str, Any], int]:
    unresolved_targets = [tgt for tgt, st in target_states.items() if st.get("unresolved_failure")]
    unresolved_pass_false = any(bool(st.get("unresolved_pass_false")) for st in target_states.values()) or bool(unresolved_targets)
    claims = [m.group(0) for m in _CLAIM_RE.finditer(_strip_claim_code_spans(final_msg or ""))]
    passed = False if (last_command_failed or unresolved_targets) else ((verified_exit_zero and not unresolved_pass_false) if claims else True)
    return {"passed": passed, "claims_detected": claims, "verified_exit_zero": verified_exit_zero and not last_command_failed, "unresolved_pass_false": unresolved_pass_false, "unresolved_targets": unresolved_targets, "last_command_failed": last_command_failed, "target_states": target_states}, (0 if passed else 1)


def check_evidence(
    transcript_path: Optional[Path] = None, message: str = "", *, repo_root: Optional[Path] = None, expected_staging_manifest_sha256: Optional[str] = None,
) -> Tuple[Dict[str, Any], int]:
    """Verifica con FSM per-target che i claim abbiano evidenze reali (CLI o MCP HMAC)."""
    events = parse_transcript_events(transcript_path, only_after_last_turn=True, hydrate_truncated=True) if (transcript_path and transcript_path.is_file()) else []
    eff_root = Path(repo_root).resolve() if repo_root is not None else Path(resolve_workspace_root(__file__)).resolve()
    target_states, verified_exit_zero, last_command_failed, final_msg = {}, False, False, message
    for ev in events:
        if ev["category"] == "MODEL":
            if not message and ev["content"]:
                final_msg = ev["content"]
            if not ev["has_inline_tool_out"]:
                continue
        outcome = _evaluate_tool_event(ev, target_states, eff_root, expected_staging_manifest_sha256)
        if outcome is True:
            verified_exit_zero, last_command_failed = True, False
        elif outcome is False:
            last_command_failed = True
    return _build_evidence_summary(target_states, final_msg, verified_exit_zero, last_command_failed)


def _try_resolve_lock_rel(cand: Path, lock_dir: Optional[Path], has_explicit_root: bool, require_exists: bool) -> Optional[Path]:
    if lock_dir is None or has_explicit_root:
        return None
    lock_cand = lock_dir / cand
    if not is_reparse_entry(lock_cand) and (lock_cand.exists() or (not require_exists and lock_cand.parent.exists())):
        return lock_cand.resolve()
    return None


def _resolve_explicit_root_rel(root_dir: Path, cand: Path) -> Path:
    target_res = (root_dir / cand).resolve()
    if is_reparse_entry(target_res):
        raise ValueError(f"Refusing symlink/reparse path: {target_res}")
    return target_res


def _resolve_cli_path(raw_val: str, root_dir: Path, require_exists: bool, has_explicit_root: bool, lock_dir: Optional[Path] = None) -> Path:
    cand = Path(os.path.expandvars(raw_val))
    if is_reparse_entry(cand):
        raise ValueError(f"Refusing symlink/reparse CLI path: {cand}")
    if cand.is_absolute():
        return cand.resolve()
    if (lock_res := _try_resolve_lock_rel(cand, lock_dir, has_explicit_root, require_exists)) is not None:
        return lock_res
    if has_explicit_root:
        return _resolve_explicit_root_rel(root_dir, cand)
    if cand.exists() or (not require_exists and cand.parent.exists()):
        return cand.resolve()
    return (root_dir / cand).resolve()


def _extract_raw_lock_target(lock_p: Path) -> Optional[str]:
    try:
        saved = json.loads(lock_p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    raw_t = saved.get("target") if isinstance(saved, dict) else None
    return raw_t.strip() if isinstance(raw_t, str) and raw_t.strip() else None


def _read_saved_lock_target(lock_p: Path, default_root: Path) -> Optional[Path]:
    if not lock_p.is_file() or is_reparse_entry(lock_p) or (raw_t := _extract_raw_lock_target(lock_p)) is None:
        return None
    raw_cand = Path(os.path.expandvars(raw_t))
    eff_cand = raw_cand if raw_cand.is_absolute() else (lock_p.parent / raw_cand)
    if is_reparse_entry(eff_cand):
        return None
    cand = eff_cand.resolve()
    return cand if ((cand == default_root or default_root in cand.parents) and cand.exists()) else None


def _infer_default_lock_target(act: str, lock_p: Path, default_root: Path) -> Path:
    if act == "verify" and (saved_t := _read_saved_lock_target(lock_p, default_root)) is not None:
        return saved_t
    if (sub_parts := _DEFAULT_LOCK_TARGETS.get(lock_p.name.lower())) is not None and (cand := default_root.joinpath(*sub_parts).resolve()).exists():
        return cand
    return (default_root / "tests").resolve()


def _resolve_oracle_lock_args(args: argparse.Namespace) -> Tuple[str, Path, Path]:
    act, has_root = (args.action if args.action in ("create", "freeze", "verify") else "verify"), bool(args.root)
    default_root = Path(os.path.expandvars(args.root)).resolve() if has_root else Path(resolve_workspace_root(__file__)).resolve()
    lock_p = _resolve_cli_path(args.lock_file, default_root, False, has_root) if args.lock_file else (default_root / "nk_tracking" / "oracle_lock.json").resolve()
    target_p = _resolve_cli_path(args.target, default_root, True, has_root, lock_dir=lock_p.parent) if args.target else _infer_default_lock_target(act, lock_p, default_root)
    return act, target_p, lock_p


def _resolve_transcript_arg_path(args: argparse.Namespace, brain_p: Optional[Path], *, allow_missing_with_message: bool) -> Tuple[Optional[str], Optional[Tuple[Dict[str, Any], int]]]:
    if args.transcript or not args.conversation_id:
        return args.transcript, None
    loc_res, loc_code = locate_transcript(None, args.conversation_id, brain_p)
    if loc_code != 0 and not (allow_missing_with_message and args.message):
        return None, (loc_res, loc_code)
    return (str(loc_res.get("transcript_path", "")) if loc_code == 0 else None), None


def _run_transcript_subcommand(args: argparse.Namespace) -> Tuple[Dict[str, Any], int]:
    brain_p = Path(args.brain_dir) if args.brain_dir else None
    if args.subcommand == "locate":
        return locate_transcript(args.transcript, args.conversation_id, brain_p)
    if args.subcommand == "compliance":
        tr_path_str, err_out = _resolve_transcript_arg_path(args, brain_p, allow_missing_with_message=False)
        if err_out is not None:
            return err_out
        res = analyze_compliance(Path(tr_path_str or ""))
        return res, (0 if res.get("passed") else 1)
    tr_path_str, err_out = _resolve_transcript_arg_path(args, brain_p, allow_missing_with_message=True)
    if err_out is not None:
        return err_out
    return check_evidence(Path(tr_path_str) if tr_path_str else None, args.message)


def _read_cli_text_arg(args: argparse.Namespace) -> str:
    return args.text if args.text else (Path(args.file).read_text(encoding="utf-8", errors="replace") if args.file else "")


def _run_tools_subcommand(args: argparse.Namespace) -> Tuple[Dict[str, Any], int]:
    if args.subcommand == "oracle-lock":
        act, target_p, lock_p = _resolve_oracle_lock_args(args)
        return handle_oracle_lock(act, target_p, lock_p)
    if args.subcommand == "report-conflict":
        return handle_report_conflict(root=Path(args.root) if args.root else None, test_a=args.test_a, test_b=args.test_b, reason=args.reason, output=Path(args.output) if args.output else None, lane_id=args.lane_id)
    if args.subcommand == "lint-ears":
        return lint_ears_requirements(_read_cli_text_arg(args)), 0
    if args.subcommand == "verify-grounding":
        res = verify_report_grounding(Path(args.report or args.file or args.target or args.action), manifest_path=Path(args.manifest) if args.manifest else None, lane_id=args.lane_id)
        return res, int(res.get("exit_code", 0))
    if args.subcommand == "lint-ste100":
        res = verify_ste100_compliance(_read_cli_text_arg(args), max_sentence_words=args.max_words)
        advisory = not args.strict
        return {**res, "advisory": advisory}, (0 if (advisory or res.get("passed")) else 1)
    return lint_prompt_text(_read_cli_text_arg(args), mode=args.mode)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Punto di ingresso CLI per gli strumenti transcript, STE100 e prompt linter."""
    parser = argparse.ArgumentParser(description="NK Hub Generation 1.0.0-Generation Transcript & Prompt Tools")
    parser.add_argument("subcommand", choices=("locate", "compliance", "evidence", "oracle-lock", "lint-prompt", "report-conflict", "lint-ears", "verify-grounding", "lint-ste100"))
    parser.add_argument("action", nargs="?", default="")
    for opt in ("--transcript", "--conversation-id", "--brain-dir", "--lane-id", "--file", "--text"):
        parser.add_argument(opt, type=str, default=None)
    for opt in ("--message", "--root", "--target", "--lock-file", "--test-a", "--test-b", "--reason", "--report", "--manifest", "--output"):
        parser.add_argument(opt, type=str, default="")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--max-words", type=int, default=20)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--mode", type=str, choices=("auto", "task", "state-handoff"), default="auto")
    args = parser.parse_args(argv)
    res, code = _run_transcript_subcommand(args) if args.subcommand in ("locate", "compliance", "evidence") else _run_tools_subcommand(args)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return code


_const_mod = types.ModuleType(f"{__name__}.constants")
for _cn, _cv in (
    ("CANONICAL_AP_TABLE", CANONICAL_AP_TABLE), ("DELEGATION_TOOLS", DELEGATION_TOOLS), ("DIRECT_TOOLS", DIRECT_TOOLS),
    ("EXIT_CODE_RE", EXIT_CODE_RE), ("HALLUCINATED_SCRIPT_DENYLIST", HALLUCINATED_SCRIPT_DENYLIST),
    ("INTENT_BRIEF_ID_RE", INTENT_BRIEF_ID_RE), ("READ_FILE_TOOLS", READ_FILE_TOOLS), ("WRITE_BURST_TOOLS", WRITE_BURST_TOOLS),
    ("_CLAIM_RE", _CLAIM_RE), ("_DELEGATION_TOOLS", _DELEGATION_TOOLS), ("_DIRECT_TOOLS", _DIRECT_TOOLS),
    ("_EXIT_ZERO_RE", _EXIT_ZERO_RE), ("_PASS_FALSE_RE", _PASS_FALSE_RE), ("_PASS_TRUE_RE", _PASS_TRUE_RE),
    ("_READ_FILE_TOOLS", _READ_FILE_TOOLS), ("_VERIFICATION_TARGETS", _VERIFICATION_TARGETS),
    ("_WRITE_BURST_TOOLS", _WRITE_BURST_TOOLS), ("_extract_call_id", _extract_call_id),
    ("_get_runtime_temp_markers", _get_runtime_temp_markers), ("_has_missing_path_error", _has_missing_path_error),
    ("_pop_correlated_tool_call", _pop_correlated_tool_call), ("_strip_claim_code_spans", _strip_claim_code_spans),
    ("_strip_ste100_html_comments", _strip_ste100_html_comments), ("classify_transcript_record", classify_transcript_record),
    ("clean_tool_path", clean_tool_path), ("clean_tool_str", clean_tool_str), ("extract_command_exit_code", extract_command_exit_code),
    ("extract_tool_args", extract_tool_args), ("extract_tool_name", extract_tool_name),
    ("is_read_file_output", is_read_file_output), ("is_user_turn_record", is_user_turn_record),
    ("lint_ears_requirements", lint_ears_requirements), ("lint_prompt_text", lint_prompt_text),
    ("validate_intent_brief_id", validate_intent_brief_id), ("verify_ste100_compliance", verify_ste100_compliance),
):
    setattr(_const_mod, _cn, _cv)
constants = _const_mod
sys.modules.setdefault(f"{__name__}.constants", _const_mod)
