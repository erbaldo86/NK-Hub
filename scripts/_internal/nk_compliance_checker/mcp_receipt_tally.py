# -*- coding: utf-8 -*-
"""Tally crittografico fail-closed delle ricevute HMAC nk-sovereign-mcp per transcript_scan."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from _internal.nk_common.report_signing import verify_report_payload
from _internal.nk_common.staging_manifest import no_dup_pairs_hook

_SOVEREIGN_MCP_SERVERS = frozenset(("nk-sovereign-mcp", "nk-gate_nk-sovereign-mcp"))
_SOVEREIGN_MCP_PREFIXES = ("mcp_nk-sovereign-mcp", "mcp_nk-gate_nk-sovereign-mcp")
_2PC_TOOLS = frozenset(("nk_promote_and_refreeze", "sovereign_promote_2pc"))
_HEALING_NVME_ACTIONS = frozenset(("rsi_convergence", "auto_heal_diagnose", "dast_sandbox", "mutation_gate"))


def is_sovereign_mcp_tool(tool_name: str, args: Optional[Mapping[str, Any]] = None) -> bool:
    """True esclusivamente per chiamate dirette o call_mcp_tool verso nk-sovereign-mcp."""
    t_low = str(tool_name or "").strip().lower()
    if t_low.startswith(_SOVEREIGN_MCP_PREFIXES):
        return True
    if t_low == "call_mcp_tool" and isinstance(args, Mapping):
        srv = str(args.get("ServerName") or args.get("server_name") or args.get("serverName") or args.get("server") or "").strip().lower()
        return srv in _SOVEREIGN_MCP_SERVERS
    return False


def _unwrap_mcp_receipt_dict(obj: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(obj, dict):
        return None
    if "report_signature" in obj or ("tool_name" in obj and "status" in obj):
        return obj
    content = obj.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                inner = extract_mcp_receipt_json(item["text"])
                if inner is not None:
                    return inner
    return obj


def extract_mcp_receipt_json(output_text: str) -> Optional[Dict[str, Any]]:
    """Estrae la ricevuta JSON dal testo di risposta del tool MCP senza chiavi duplicate."""
    raw = (output_text or "").strip()
    if not raw:
        return None
    if raw.startswith("{"):
        try:
            if (unwrapped := _unwrap_mcp_receipt_dict(json.loads(raw, object_pairs_hook=no_dup_pairs_hook))) is not None:
                return unwrapped
        except (ValueError, TypeError):
            pass
    dec = json.JSONDecoder(object_pairs_hook=no_dup_pairs_hook)
    idx, fallback = 0, None
    for _ in range(10):
        pos = raw.find("{", idx)
        if pos == -1:
            break
        try:
            parsed, _ = dec.raw_decode(raw, pos)
            if (cand := _unwrap_mcp_receipt_dict(parsed)) is not None:
                if "report_signature" in cand:
                    return cand
                fallback = fallback or cand
        except (ValueError, TypeError):
            pass
        idx = pos + 1
    return fallback


def _extract_invoked_mcp_tool_name(corr_tool: str, corr_args: Mapping[str, Any]) -> str:
    t_low = str(corr_tool or "").strip().lower()
    if t_low == "call_mcp_tool":
        for k in ("ToolName", "tool_name", "mcp_tool_name", "mcpToolName"):
            if val := str(corr_args.get(k) or "").strip().lower():
                return val
        return ""
    for pfx in ("mcp_nk-gate_nk-sovereign-mcp_", "mcp_nk-sovereign-mcp_"):
        if t_low.startswith(pfx):
            return t_low[len(pfx) :]
    return t_low


def _resolve_sovereign_mcp_tool_name(corr_tool: str, corr_args: Mapping[str, Any], receipt: Mapping[str, Any]) -> str:
    _ = corr_tool, corr_args
    return str(receipt.get("tool_name") or "").strip().lower()


def _has_converged_optimal_marker(receipt: Mapping[str, Any], mcp_tool: Optional[str] = None) -> bool:
    """Rileva CONVERGED_OPTIMAL solo da details['result']['status'] su nk_verify_nvme/rsi_convergence."""
    t_nm = str(mcp_tool or receipt.get("tool_name") or "").strip().lower()
    if t_nm != "nk_verify_nvme":
        return False
    details = receipt.get("details")
    if not isinstance(details, Mapping):
        return False
    if str(details.get("action") or "").strip().lower() != "rsi_convergence":
        return False
    res = details.get("result")
    return isinstance(res, Mapping) and str(res.get("status") or "").strip().upper() == "CONVERGED_OPTIMAL"


def _apply_nvme_flags(counters: Dict[str, Any], receipt: Mapping[str, Any], mcp_tool: str) -> None:
    details = receipt.get("details")
    action = str(details.get("action") or "").strip().lower() if isinstance(details, Mapping) else ""
    if action == "ast_guard":
        counters["ast_guard_executed"] = True
    elif action in _HEALING_NVME_ACTIONS:
        counters["healing_loop_executed"] = True
        if action == "rsi_convergence" and _has_converged_optimal_marker(receipt, mcp_tool):
            counters["saw_converged_optimal"] = True


def _apply_verified_mcp_flags(
    counters: Dict[str, Any], mcp_tool: str, receipt: Mapping[str, Any], corr_args: Optional[Mapping[str, Any]] = None,
) -> None:
    """Mappa i flag compliance dai soli campi firmati della ricevuta (mai corr_args o substring)."""
    _ = corr_args
    if mcp_tool == "nk_preflight_status":
        counters["bootstrap_executed"] = True
    elif mcp_tool in _2PC_TOOLS:
        counters["win32_2pc_executed"] = True
    elif mcp_tool == "nk_verify_nvme":
        _apply_nvme_flags(counters, receipt, mcp_tool)


def _validate_receipt_envelope(
    receipt: Mapping[str, Any], corr_tool: str, args_map: Mapping[str, Any], repo_root: Path, expected_stg_sha: Optional[str],
) -> Optional[str]:
    ok_sig, _ = verify_report_payload("mcp", receipt, repo_root, expected_stg_sha)
    raw_ec = receipt.get("exit_code")
    if not ok_sig or isinstance(raw_ec, bool) or raw_ec != 0:
        return None
    if str(receipt.get("status") or "").strip().upper() != "OK" or receipt.get("passed") is False:
        return None
    mcp_tool = _resolve_sovereign_mcp_tool_name(corr_tool, args_map, receipt)
    invoked_tool = _extract_invoked_mcp_tool_name(corr_tool, args_map)
    return mcp_tool if (mcp_tool and (not invoked_tool or mcp_tool == invoked_tool)) else None


def _tally_sovereign_mcp_call(
    counters: Dict[str, Any],
    corr_tool: str,
    corr_args: Optional[Mapping[str, Any]],
    output_text: str,
    *,
    repo_root: Path,
    expected_stg_sha: Optional[str] = None,
) -> bool:
    """Aggiorna i flag compliance SOLO se la ricevuta HMAC 'mcp' verifica OK con exit_code==0 e tool_name coerente."""
    if not is_sovereign_mcp_tool(corr_tool, corr_args):
        return False
    receipt = extract_mcp_receipt_json(output_text)
    if receipt is None:
        return False
    args_map = corr_args if isinstance(corr_args, Mapping) else {}
    mcp_tool = _validate_receipt_envelope(receipt, corr_tool, args_map, repo_root, expected_stg_sha)
    if mcp_tool is None:
        return False
    _apply_verified_mcp_flags(counters, mcp_tool, receipt, args_map)
    return True
