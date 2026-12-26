# -*- coding: utf-8 -*-
# [ROLE]: Evidence FSM, CLI/MCP receipt verification, and claim-checking engine.
"""Motore FSM evidenze per-target (CLI e ricevute HMAC MCP) per nk_transcript_tools."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.command_ledger import verify_report_payload
from _internal.nk_common.io import no_dup_pairs_hook
from _internal.nk_common.paths import resolve_workspace_root
from _internal.nk_transcript_tools.locate_and_compliance import (
    _READ_FILE_TOOLS,
    parse_transcript_events,
)

_CLAIM_RE = re.compile(
    r"(\bCONVERGED_OPTIMAL\b|\b\d+\s*/\s*\d+\s+PASS(?:ED)?\b"
    r"|\b100(?:\.0+)?%\s*(?:PASS(?:ED)?|VERIFIED)\b|\ball\s+tests?\s+pass(?:ed|ing)?\b"
    r"|\b0\s+fail(?:ed|ures?)\b|\bEXIT[_\s]+(?:CODE\s+)?0\b"
    r"|(?:✅\s*)?\bfatto\s+e\s+verificato\b|(?<!\bnon\s)\btutto\s+(?:[eè]\s+)?verificato\b"
    r"|\btutti\s+i\s+(?:test|controlli)\s+(?:passano|superati)\b"
    r"|\bpront[ao]\s+per\s+(?:andare\s+online|il\s+deploy)\b"
    r"|\b100(?:\.0+)?%\s*(?:verificat[oi]|superat[oi])\b)",
    re.IGNORECASE,
)
_UNVERIFIED_STATUS_RE = re.compile(
    r'(?:"status"\s*:\s*"(?:PASS_WITH_UNVERIFIED|UNVERIFIED|TOOL_MISSING)"'
    r"|\bstatus\s*:\s*(?:PASS_WITH_UNVERIFIED|UNVERIFIED|TOOL_MISSING)\b"
    r'|"(?:pass|passed)"\s*:\s*null\b|"has_unverified_evidence"\s*:\s*true\b)',
    re.IGNORECASE,
)
_UNVERIFIED_MCP_STATUSES = frozenset(("PASS_WITH_UNVERIFIED", "UNVERIFIED", "TOOL_MISSING"))
_CLAIM_FENCE_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_CLAIM_INLINE_CODE_RE = re.compile(r"(`{1,3})([^`\n]+?)\1")
EXIT_CODE_RE = re.compile(r"(?:The\s+)?[Cc]ommand exited with code\s+(-?\d+)\b")
_JSON_EXIT_CODE_RE = re.compile(r'"(?:exit_code|returncode)"\s*:\s*(-?\d+)\b', re.IGNORECASE)
_EXITED_WITH_CODE_RE = re.compile(r"\bexited with code\s+(-?\d+)\b", re.IGNORECASE)
_EXIT_ZERO_RE = re.compile(
    r"((?:The\s+)?[Cc]ommand exited with code\s+0\b|\bexited with code\s+0\b"
    r"|\"exit_code\"\s*:\s*0\b|\"returncode\"\s*:\s*0\b)",
    re.IGNORECASE,
)
_READ_FILE_OUTPUT_HEADER_RE = re.compile(
    r"(?:^|\n)(?:Showing lines \d+-\d+ of \d+\b|Partial read \(lines \d+-\d+ of \d+\)\.)"
)
_PASS_FALSE_RE = re.compile(
    r'("(?:pass|passed)"\s*:\s*false\b|\b(?:pass|passed)\s*:\s*false\b)', re.IGNORECASE
)
_PASS_TRUE_RE = re.compile(
    r'("(?:pass|passed)"\s*:\s*true\b|\b(?:pass|passed)\s*:\s*true\b)', re.IGNORECASE
)
_VERIFICATION_TARGETS = (
    "pytest",
    "rsi_convergence_engine",
    "ast_guard_validator",
    "dast_sandbox_runner",
    "nk_session_handoff",
)
_SOVEREIGN_MCP_SERVERS = frozenset(("nk-sovereign-mcp", "nk-gate_nk-sovereign-mcp"))
_SOVEREIGN_MCP_PREFIXES = ("mcp_nk-sovereign-mcp", "mcp_nk-gate_nk-sovereign-mcp")
_VERIFICATION_MCP_TOOLS = frozenset(
    ("nk_verify_nvme", "nk_promote_and_refreeze", "nk_tensor_rsi_step")
)
_MCP_TARGET_ALIASES = {
    "nk_promote_and_refreeze": "win32_2pc_engine",
    "sovereign_promote_2pc": "win32_2pc_engine",
    "nk_preflight_status": "nk_session_bootstrap",
    "nk_tensor_rsi_step": "tensor_rsi",
}
_NVME_ACTION_TARGETS = {
    "ast_guard": "ast_guard_validator",
    "pytest_isolated": "pytest",
    "dast_sandbox": "dast_sandbox_runner",
    "rsi_convergence": "rsi_convergence_engine",
    "mutation_gate": "builder_mutation_gate",
}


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
    if (
        not text
        or is_read_file_output(text, correlated_tool=correlated_tool)
        or (correlated_tool and correlated_tool != "run_command")
    ):
        return None
    for pat in (EXIT_CODE_RE, _JSON_EXIT_CODE_RE, _EXITED_WITH_CODE_RE):
        if m := pat.search(text):
            return int(m.group(1))
    return None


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


def _try_decode_receipt_at(dec: json.JSONDecoder, raw: str, pos: int) -> Optional[Dict[str, Any]]:
    try:
        parsed, _ = dec.raw_decode(raw, pos)
    except (ValueError, TypeError):
        return None
    return _unwrap_mcp_payload(parsed)


def _scan_embedded_mcp_receipt(raw: str) -> Optional[Dict[str, Any]]:
    dec, idx, fallback = json.JSONDecoder(object_pairs_hook=no_dup_pairs_hook), 0, None
    for _ in range(10):
        if (pos := raw.find("{", idx)) == -1:
            break
        if (cand := _try_decode_receipt_at(dec, raw, pos)) is not None:
            if "report_signature" in cand:
                return cand
            fallback = fallback or cand
        idx = pos + 1
    return fallback


def _extract_mcp_receipt_json(txt: str) -> Optional[Dict[str, Any]]:
    """Estrae un dizionario ricevuta JSON dall'output testuale di un tool MCP."""
    if not (raw := (txt or "").strip()):
        return None
    if raw.startswith("{"):
        try:
            parsed = json.loads(raw, object_pairs_hook=no_dup_pairs_hook)
        except (ValueError, TypeError):
            parsed = None
        if (unwrapped := _unwrap_mcp_payload(parsed)) is not None:
            return unwrapped
    return _scan_embedded_mcp_receipt(raw)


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


def _classify_mcp_targets(
    receipt: Optional[Mapping[str, Any]], corr_tool: str, corr_args: Any
) -> List[str]:
    """Mappa i soli campi firmati della ricevuta nk-sovereign-mcp sui target canonici FSM."""
    _ = corr_args
    rec_tool = (
        str(receipt.get("tool_name", "")).strip().lower() if isinstance(receipt, Mapping) else ""
    )
    rec_det = receipt.get("details") if isinstance(receipt, Mapping) else None
    action = str(rec_det.get("action", "")).strip().lower() if isinstance(rec_det, Mapping) else ""
    if matched := _resolve_mcp_matched_targets(rec_tool, action):
        return matched
    fallback = (rec_tool or str(corr_tool or "") or "sovereign_mcp").strip().lower()
    return [fallback] if fallback else ["sovereign_mcp"]


def _mapping_has_unverified(obj: Any) -> bool:
    if not isinstance(obj, Mapping):
        return False
    raw_unv, st = (
        obj.get("unverified_probes"),
        str(obj.get("verdict") or obj.get("status") or "").strip().upper(),
    )
    if obj.get("has_unverified_evidence") is True or st in _UNVERIFIED_MCP_STATUSES:
        return True
    if isinstance(raw_unv, (list, tuple)) and any(str(x or "").strip() for x in raw_unv):
        return True
    return (
        "passed" in obj
        and obj.get("passed") is None
        and st not in ("FAIL", "FAILED", "ERROR", "DENIED")
    )


def _receipt_has_unverified(receipt: Optional[Mapping[str, Any]]) -> bool:
    if not isinstance(receipt, Mapping):
        return False
    if _mapping_has_unverified(receipt):
        return True
    det = receipt.get("details")
    if not isinstance(det, Mapping):
        return False
    if _mapping_has_unverified(det) or _mapping_has_unverified(det.get("result")):
        return True
    return isinstance(probes := det.get("probes"), Mapping) and any(
        _mapping_has_unverified(pv) for pv in probes.values()
    )


def _record_target_outcome(
    target_states: Dict[str, Dict[str, Any]],
    targets: List[str],
    *,
    failed: bool,
    exit_code: int,
    pass_false: bool,
    has_unverified: bool = False,
) -> None:
    """Aggiorna in modo uniforme la FSM per-target su successo o fallimento."""
    for tgt in targets:
        target_states[tgt] = {
            "passed": not failed,
            "last_exit_code": exit_code if failed else 0,
            "unresolved_failure": failed,
            "unresolved_pass_false": pass_false if failed else False,
            "has_unverified_evidence": bool(has_unverified) if not failed else False,
            "runs": int(target_states.get(tgt, {}).get("runs", 0)) + 1,
        }


def _is_sovereign_receipt_valid(
    receipt: Mapping[str, Any], ev: Dict[str, Any], eff_root: Path, expected_stg_sha: Optional[str]
) -> bool:
    ok_sig, _ = verify_report_payload("mcp", receipt, eff_root, expected_stg_sha)
    rec_tool, invoked_tool, raw_ec = (
        str(receipt.get("tool_name") or "").strip().lower(),
        _extract_invoked_mcp_tool(ev["corr_tool"], ev.get("corr_args")),
        receipt.get("exit_code"),
    )
    return bool(
        ok_sig
        and rec_tool
        and (not invoked_tool or rec_tool == invoked_tool)
        and (not isinstance(raw_ec, bool) and raw_ec == 0)
        and str(receipt.get("status") or "").strip().upper() == "OK"
        and receipt.get("passed") is not False
    )


def _evaluate_sovereign_mcp_event(
    ev: Dict[str, Any], eff_root: Path, expected_stg_sha: Optional[str]
) -> Tuple[bool, List[str], int]:
    """Verifica fail-closed ricevuta HMAC 'mcp', coerenza tool_name e stato OK/exit_code==0."""
    receipt = _extract_mcp_receipt_json(ev["output_text"])
    targets = _classify_mcp_targets(receipt, ev["corr_tool"], ev.get("corr_args"))
    if receipt is None:
        return True, targets, 1
    if _is_sovereign_receipt_valid(receipt, ev, eff_root, expected_stg_sha):
        return False, targets, 0
    raw_ec = receipt.get("exit_code")
    return (
        True,
        targets,
        (
            raw_ec
            if (isinstance(raw_ec, int) and not isinstance(raw_ec, bool) and raw_ec != 0)
            else 1
        ),
    )


def _resolve_run_command_flags(
    txt: str, exit_code: Optional[int]
) -> Optional[Tuple[bool, bool, bool, bool]]:
    has_ez, has_nz, has_pf = (
        (exit_code == 0) or bool(_EXIT_ZERO_RE.search(txt)),
        exit_code is not None and exit_code != 0,
        bool(_PASS_FALSE_RE.search(txt)),
    )
    has_pt, has_unv = (
        bool(_PASS_TRUE_RE.search(txt)) and not has_pf,
        bool(_UNVERIFIED_STATUS_RE.search(txt)),
    )
    if not (has_ez or has_nz or has_pf or has_pt or has_unv):
        return None
    return (has_nz or has_pf), has_ez, has_pf, (has_unv and not (has_nz or has_pf))


def _evaluate_run_command_event(
    ev: Dict[str, Any], target_states: Dict[str, Dict[str, Any]]
) -> Optional[bool]:
    exit_code = extract_command_exit_code(ev["output_text"], correlated_tool=ev["corr_tool"])
    flags = _resolve_run_command_flags(ev["output_text"], exit_code)
    if flags is None:
        return None
    cmd_failed, has_ez, has_pf, has_unv = flags
    _record_target_outcome(
        target_states,
        _classify_command_targets(ev["corr_cmd"]),
        failed=cmd_failed,
        exit_code=(exit_code if exit_code is not None else 1),
        pass_false=has_pf,
        has_unverified=has_unv,
    )
    return False if cmd_failed else (True if has_ez else None)


def _eval_sovereign_tool_outcome(
    ev: Dict[str, Any],
    target_states: Dict[str, Dict[str, Any]],
    eff_root: Path,
    expected_stg_sha: Optional[str],
) -> Optional[bool]:
    cmd_failed, targets, err_ec = _evaluate_sovereign_mcp_event(ev, eff_root, expected_stg_sha)
    rec = None if cmd_failed else _extract_mcp_receipt_json(ev["output_text"])
    has_unv = False if cmd_failed else _receipt_has_unverified(rec)
    _record_target_outcome(
        target_states,
        targets,
        failed=cmd_failed,
        exit_code=err_ec,
        pass_false=False,
        has_unverified=has_unv,
    )
    if cmd_failed:
        return False
    return (
        True
        if (
            isinstance(rec, Mapping)
            and str(rec.get("tool_name") or "").strip().lower() in _VERIFICATION_MCP_TOOLS
        )
        else None
    )


def _evaluate_tool_event(
    ev: Dict[str, Any],
    target_states: Dict[str, Dict[str, Any]],
    eff_root: Path,
    expected_stg_sha: Optional[str],
) -> Optional[bool]:
    """
    Valuta un singolo evento tool (MCP HMAC o run_command); None se irrilevante o non di verifica.
    """
    corr_tool = ev["corr_tool"]
    if is_read_file_output(ev["output_text"], correlated_tool=corr_tool):
        return None
    if _is_sovereign_mcp_event(corr_tool, ev.get("corr_args")):
        return _eval_sovereign_tool_outcome(ev, target_states, eff_root, expected_stg_sha)
    return (
        _evaluate_run_command_event(ev, target_states)
        if (not corr_tool or corr_tool == "run_command")
        else None
    )


def _collect_target_summary_flags(
    target_states: Dict[str, Dict[str, Any]],
) -> Tuple[List[str], List[str], bool]:
    unres = [tgt for tgt, st in target_states.items() if st.get("unresolved_failure")]
    unv = [tgt for tgt, st in target_states.items() if st.get("has_unverified_evidence")]
    return (
        unres,
        unv,
        any(bool(st.get("unresolved_pass_false")) for st in target_states.values()) or bool(unres),
    )


def _build_evidence_summary(
    target_states: Dict[str, Dict[str, Any]],
    final_msg: str,
    verified_exit_zero: bool,
    last_command_failed: bool,
) -> Tuple[Dict[str, Any], int]:
    unresolved_targets, unverified_targets, unresolved_pass_false = _collect_target_summary_flags(
        target_states
    )
    has_unv = bool(unverified_targets)
    claims = [m.group(0) for m in _CLAIM_RE.finditer(_strip_claim_code_spans(final_msg or ""))]
    passed = (
        False
        if (last_command_failed or unresolved_targets)
        else (
            (verified_exit_zero and not unresolved_pass_false and not has_unv) if claims else True
        )
    )
    return {
        "passed": passed,
        "claims_detected": claims,
        "verified_exit_zero": verified_exit_zero and not last_command_failed,
        "unresolved_pass_false": unresolved_pass_false,
        "unresolved_targets": unresolved_targets,
        "has_unverified_evidence": has_unv,
        "unverified_targets": unverified_targets,
        "last_command_failed": last_command_failed,
        "target_states": target_states,
    }, (0 if passed else 1)


def _accumulate_evidence_events(
    events: List[Dict[str, Any]],
    message: str,
    eff_root: Path,
    expected_stg_sha: Optional[str],
) -> Tuple[Dict[str, Dict[str, Any]], str, bool, bool]:
    target_states: Dict[str, Dict[str, Any]] = {}
    verified_exit_zero, last_command_failed, final_msg = False, False, message
    for ev in events:
        if ev["category"] == "MODEL":
            if not message and ev["content"]:
                final_msg = ev["content"]
            if not ev["has_inline_tool_out"]:
                continue
        outcome = _evaluate_tool_event(ev, target_states, eff_root, expected_stg_sha)
        if outcome is True:
            verified_exit_zero, last_command_failed = True, False
        elif outcome is False:
            last_command_failed = True
    return target_states, final_msg, verified_exit_zero, last_command_failed


def check_evidence(
    transcript_path: Optional[Path] = None,
    message: str = "",
    *,
    repo_root: Optional[Path] = None,
    expected_staging_manifest_sha256: Optional[str] = None,
) -> Tuple[Dict[str, Any], int]:
    """Verifica con FSM per-target che i claim abbiano evidenze reali (CLI o MCP HMAC)."""
    events = (
        parse_transcript_events(transcript_path, only_after_last_turn=True, hydrate_truncated=True)
        if (transcript_path and transcript_path.is_file())
        else []
    )
    eff_root = (
        Path(repo_root).resolve()
        if repo_root is not None
        else Path(resolve_workspace_root(__file__)).resolve()
    )
    target_states, final_msg, verified_exit_zero, last_command_failed = _accumulate_evidence_events(
        events, message, eff_root, expected_staging_manifest_sha256
    )
    return _build_evidence_summary(
        target_states, final_msg, verified_exit_zero, last_command_failed
    )


__all__ = [
    "EXIT_CODE_RE",
    "_build_evidence_summary",
    "_classify_command_targets",
    "_classify_mcp_targets",
    "_collect_target_summary_flags",
    "_eval_sovereign_tool_outcome",
    "_evaluate_run_command_event",
    "_evaluate_sovereign_mcp_event",
    "_evaluate_tool_event",
    "_extract_invoked_mcp_tool",
    "_extract_mcp_receipt_json",
    "_is_sovereign_mcp_event",
    "_is_sovereign_receipt_valid",
    "_mapping_has_unverified",
    "_receipt_has_unverified",
    "_record_target_outcome",
    "_resolve_mcp_matched_targets",
    "_resolve_run_command_flags",
    "_strip_claim_code_spans",
    "_unwrap_mcp_payload",
    "check_evidence",
    "extract_command_exit_code",
    "is_read_file_output",
]
