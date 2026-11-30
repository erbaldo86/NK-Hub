# -*- coding: utf-8 -*-
"""FSM evidenze per-target per nk_transcript_tools con parita ricevute HMAC MCP."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.paths import resolve_workspace_root
from _internal.nk_common.report_signing import verify_report_payload
from _internal.nk_common.staging_manifest import no_dup_pairs_hook
from _internal.nk_transcript_tools.constants import (
    _CLAIM_RE, _EXIT_ZERO_RE, _PASS_FALSE_RE, _PASS_TRUE_RE, _VERIFICATION_TARGETS,
    _strip_claim_code_spans, classify_transcript_record, clean_tool_str,  # noqa: F401
    extract_command_exit_code, extract_tool_args, extract_tool_name, is_read_file_output,  # noqa: F401
)
from _internal.nk_transcript_tools.locate_and_compliance import load_transcript_records, parse_transcript_events  # noqa: F401

_SOVEREIGN_MCP_SERVERS = frozenset(("nk-sovereign-mcp", "nk-gate_nk-sovereign-mcp"))
_SOVEREIGN_MCP_PREFIXES = ("mcp_nk-sovereign-mcp", "mcp_nk-gate_nk-sovereign-mcp")
_VERIFICATION_MCP_TOOLS = frozenset(("nk_verify_nvme", "nk_promote_and_refreeze", "nk_tensor_rsi_step"))
_MCP_TARGET_ALIASES = {
    "nk_promote_and_refreeze": "win32_2pc_engine",
    "sovereign_promote_2pc": "win32_2pc_engine",
    "nk_preflight_status": "preflight_health_check",
    "nk_tensor_rsi_step": "tensor_rsi",
}
_NVME_ACTION_TARGETS = {
    "ast_guard": "ast_guard_validator",
    "pytest_isolated": "pytest",
    "dast_sandbox": "dast_sandbox_runner",
    "rsi_convergence": "rsi_convergence_engine",
    "auto_heal_diagnose": "auto_heal_pipeline",
    "mutation_gate": "builder_mutation_gate",
}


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
        if (val := corr_args.get(key)):
            return str(val).strip().lower() in _SOVEREIGN_MCP_SERVERS
    return False


def _unwrap_mcp_payload(obj: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(obj, dict):
        return None
    if "report_signature" in obj or ("tool_name" in obj and "status" in obj):
        return obj
    content = obj.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                if (inner := _extract_mcp_receipt_json(item["text"])) is not None:
                    return inner
    return obj


def _extract_mcp_receipt_json(txt: str) -> Optional[Dict[str, Any]]:
    """Estrae un dizionario ricevuta JSON dall'output testuale di un tool MCP."""
    raw = (txt or "").strip()
    if not raw:
        return None
    if raw.startswith("{"):
        try:
            if (unwrapped := _unwrap_mcp_payload(json.loads(raw, object_pairs_hook=no_dup_pairs_hook))) is not None:
                return unwrapped
        except (ValueError, TypeError):
            pass
    dec = json.JSONDecoder(object_pairs_hook=no_dup_pairs_hook)
    idx, fallback = 0, None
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
        prev_runs = int(target_states.get(tgt, {}).get("runs", 0))
        target_states[tgt] = {
            "passed": not failed,
            "last_exit_code": exit_code if failed else 0,
            "unresolved_failure": failed,
            "unresolved_pass_false": pass_false if failed else False,
            "runs": prev_runs + 1,
        }


def _is_sovereign_receipt_valid(
    receipt: Mapping[str, Any], ev: Dict[str, Any], eff_root: Path, expected_stg_sha: Optional[str],
) -> bool:
    ok_sig, _ = verify_report_payload("mcp", receipt, eff_root, expected_stg_sha)
    rec_tool = str(receipt.get("tool_name") or "").strip().lower()
    invoked_tool = _extract_invoked_mcp_tool(ev["corr_tool"], ev.get("corr_args"))
    raw_ec = receipt.get("exit_code")
    ec_ok = not isinstance(raw_ec, bool) and raw_ec == 0
    status_ok = str(receipt.get("status") or "").strip().upper() == "OK"
    return bool(ok_sig and rec_tool and (not invoked_tool or rec_tool == invoked_tool) and ec_ok and status_ok and receipt.get("passed") is not False)


def _evaluate_sovereign_mcp_event(
    ev: Dict[str, Any], eff_root: Path, expected_stg_sha: Optional[str],
) -> Tuple[bool, List[str], int]:
    """Verifica fail-closed ricevuta HMAC 'mcp', coerenza tool_name e stato OK/exit_code==0."""
    receipt = _extract_mcp_receipt_json(ev["output_text"])
    targets = _classify_mcp_targets(receipt, ev["corr_tool"], ev.get("corr_args"))
    if receipt is None:
        return True, targets, 1
    if _is_sovereign_receipt_valid(receipt, ev, eff_root, expected_stg_sha):
        return False, targets, 0
    raw_ec = receipt.get("exit_code")
    err_ec = raw_ec if (isinstance(raw_ec, int) and not isinstance(raw_ec, bool) and raw_ec != 0) else 1
    return True, targets, err_ec


def _evaluate_run_command_event(ev: Dict[str, Any], target_states: Dict[str, Dict[str, Any]]) -> Optional[bool]:
    corr_tool, corr_cmd, txt = ev["corr_tool"], ev["corr_cmd"], ev["output_text"]
    exit_code = extract_command_exit_code(txt, correlated_tool=corr_tool)
    has_ez = (exit_code == 0) or bool(_EXIT_ZERO_RE.search(txt))
    has_nz = exit_code is not None and exit_code != 0
    has_pf = bool(_PASS_FALSE_RE.search(txt))
    has_pt = bool(_PASS_TRUE_RE.search(txt)) and not has_pf
    if not (has_ez or has_nz or has_pf or has_pt):
        return None
    cmd_failed = has_nz or has_pf
    err_ec = exit_code if exit_code is not None else 1
    _record_target_outcome(target_states, _classify_command_targets(corr_cmd), failed=cmd_failed, exit_code=err_ec, pass_false=has_pf)
    return False if cmd_failed else (True if has_ez else None)


def _eval_sovereign_tool_outcome(
    ev: Dict[str, Any], target_states: Dict[str, Dict[str, Any]], eff_root: Path, expected_stg_sha: Optional[str],
) -> Optional[bool]:
    cmd_failed, targets, err_ec = _evaluate_sovereign_mcp_event(ev, eff_root, expected_stg_sha)
    _record_target_outcome(target_states, targets, failed=cmd_failed, exit_code=err_ec, pass_false=False)
    if cmd_failed:
        return False
    rec = _extract_mcp_receipt_json(ev["output_text"])
    rec_tool = str(rec.get("tool_name") or "").strip().lower() if isinstance(rec, Mapping) else ""
    return True if rec_tool in _VERIFICATION_MCP_TOOLS else None


def _evaluate_tool_event(
    ev: Dict[str, Any], target_states: Dict[str, Dict[str, Any]], eff_root: Path, expected_stg_sha: Optional[str],
) -> Optional[bool]:
    """Valuta un singolo evento tool (MCP HMAC o run_command); None se irrilevante o non di verifica."""
    corr_tool = ev["corr_tool"]
    if is_read_file_output(ev["output_text"], correlated_tool=corr_tool):
        return None
    if _is_sovereign_mcp_event(corr_tool, ev.get("corr_args")):
        return _eval_sovereign_tool_outcome(ev, target_states, eff_root, expected_stg_sha)
    return _evaluate_run_command_event(ev, target_states) if (not corr_tool or corr_tool == "run_command") else None


def check_evidence(
    transcript_path: Optional[Path] = None,
    message: str = "",
    *,
    repo_root: Optional[Path] = None,
    expected_staging_manifest_sha256: Optional[str] = None,
) -> Tuple[Dict[str, Any], int]:
    """Verifica con FSM per-target che i claim abbiano evidenze reali (CLI o MCP HMAC)."""
    events = parse_transcript_events(transcript_path, only_after_last_turn=True, hydrate_truncated=True) if (transcript_path and transcript_path.is_file()) else []
    eff_root = Path(repo_root).resolve() if repo_root is not None else Path(resolve_workspace_root(__file__)).resolve()
    target_states: Dict[str, Dict[str, Any]] = {}
    verified_exit_zero, last_command_failed, final_msg = False, False, message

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

    unresolved_targets = [tgt for tgt, st in target_states.items() if st.get("unresolved_failure")]
    unresolved_pass_false = any(bool(st.get("unresolved_pass_false")) for st in target_states.values()) or len(unresolved_targets) > 0
    claims = [m.group(0) for m in _CLAIM_RE.finditer(_strip_claim_code_spans(final_msg or ""))]
    passed = False if (last_command_failed or unresolved_targets) else ((verified_exit_zero and not unresolved_pass_false) if claims else True)
    return {
        "passed": passed, "claims_detected": claims, "verified_exit_zero": verified_exit_zero and not last_command_failed,
        "unresolved_pass_false": unresolved_pass_false, "unresolved_targets": unresolved_targets,
        "last_command_failed": last_command_failed, "target_states": target_states,
    }, (0 if passed else 1)

