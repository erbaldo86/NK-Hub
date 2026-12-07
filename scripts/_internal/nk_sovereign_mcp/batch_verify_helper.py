# -*- coding: utf-8 -*-
"""Orchestratore batch_verify MCP in sonde isolate Win32 Job (pure stdlib -S)."""

from __future__ import annotations

import json
import math
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.lane_paths import resolve_staging_dir, validate_lane_id
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.win32_mutex import repo_path_hash12
from _internal.nk_sovereign_mcp.handlers_exec import build_signed_mcp_receipt, run_sandboxed_cmd
from _internal.nk_sovereign_mcp.handlers_schema import _cmd_ast_guard, _cmd_dast_sandbox, _cmd_rsi_convergence, _py_cmd


def _resolve_batch_diag_dir(lane: str, repo_root: Optional[Path] = None) -> Path:
    base = Path(tempfile.gettempdir()).resolve() / "nk_diagnostics"
    slug = validate_lane_id(lane) if lane else "global"
    leaf = f"{repo_path_hash12(repo_root)}_{slug}" if repo_root is not None else slug
    target = base / leaf
    if is_reparse_entry(base) or is_reparse_entry(target):
        raise OSError(f"Reparse point vietato in nk_diagnostics: {target}")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _unlink_stale_report(out_path: Path) -> None:
    if out_path.exists() and not is_reparse_entry(out_path):
        out_path.unlink()


def _persist_probe_if_needed(
    out_path: Path, parsed: Any, payload: Dict[str, Any], preserve_out_file: bool,
) -> None:
    if preserve_out_file:
        return
    if parsed is not None or not out_path.is_file():
        ok_w, err_w = atomic_write_json(out_path, payload, sort_keys=False, indent=2, reparse_check=is_reparse_entry)
        if not ok_w:
            raise OSError(f"Scrittura report {out_path.name} fallita: {err_w}")


def _eval_probe_ok(
    rc: int, res: Mapping[str, Any], payload: Mapping[str, Any], out_path: Path, preserve_out_file: bool,
) -> bool:
    if bool(res.get("timed_out")) or rc != 0:
        return False
    if preserve_out_file:
        return out_path.is_file() and str(payload.get("verdict") or "").strip().upper() == "PASS"
    return payload.get("passed") is True


def _run_probe(
    cmd: List[str], repo_root: Path, out_path: Path, *,
    timeout_sec: float, cwd: Optional[Path] = None, preserve_out_file: bool = False,
) -> Tuple[bool, Dict[str, Any]]:
    _unlink_stale_report(out_path)
    res = run_sandboxed_cmd(cmd, repo_root, cwd=cwd, timeout_sec=timeout_sec)
    rc = int(res["exit_code"])
    parsed = res.get("parsed_json")
    payload: Dict[str, Any] = parsed if isinstance(parsed, dict) else {"passed": rc == 0, "exit_code": rc, "stdout": res["stdout"], "stderr": res["stderr"]}
    _persist_probe_if_needed(out_path, parsed, payload, preserve_out_file)
    probe_ok = _eval_probe_ok(rc, res, payload, out_path, preserve_out_file)
    return probe_ok, {"exit_code": rc, "passed": probe_ok, "timed_out": bool(res.get("timed_out")), "status": str(payload.get("verdict") or payload.get("status") or ("OK" if probe_ok else "FAIL"))}


def _build_qbm_cov_cmd(repo_root: Path, lane: str, cov_path: Path) -> List[str]:
    cmd = _py_cmd(repo_root, "quality_baseline_manager.py", "check", "--check-only", "--live", "--with-coverage", "--overlay-staging", "--out-report", str(cov_path), "--json")
    if lane:
        cmd.extend(["--lane-id", lane])
    return cmd


def _build_mut_gate_cmd(repo_root: Path, lane: str) -> List[str]:
    cmd = _py_cmd(repo_root, "builder_mutation_gate.py", "--workspace-root", str(repo_root), "--overlay-staging", "--diff-aware", "--json")
    if lane:
        cmd.extend(["--lane-id", lane])
    return cmd


def _staging_has_python_files(repo_root: Path, lane: str) -> bool:
    if not lane:
        return False
    stg_dir, _ = resolve_staging_dir(repo_root, lane_id=lane)
    if not stg_dir.is_dir():
        return False
    return any(p.is_file() and p.suffix.lower() == ".py" and "__pycache__" not in p.parts for p in stg_dir.rglob("*"))


def _is_vacuous_mut_pass(mut_path: Path) -> bool:
    try:
        data = json.loads(mut_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("status") == "PASS" and data.get("mutants_total") == 0


def _has_hmac_sig(path: Optional[Path]) -> bool:
    if path is None or not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    sig = data.get("report_signature") if isinstance(data, dict) else None
    return isinstance(sig, dict) and bool(str(sig.get("hmac_sha256") or "").strip())


def _attach_rsi_report_arg(rsi_args: Dict[str, Any], key: str, ok: bool, path: Optional[Path]) -> None:
    if not rsi_args.get(key) and ok and path is not None and path.is_file():
        rsi_args[key] = str(path)


def _resolve_eff_mut_ok(run_mut: Optional[bool], mut_ok: bool, mut_path: Optional[Path]) -> bool:
    eff = mut_ok if run_mut is None else (run_mut and mut_ok)
    if eff and mut_path is not None and mut_path.is_file() and _is_vacuous_mut_pass(mut_path):
        return False
    return eff


def _effective_sast_ok(ast_ok: bool, ast_path: Optional[Path], strict_verify: bool) -> bool:
    if not ast_ok:
        return False
    return True if not strict_verify else _has_hmac_sig(ast_path)


def _build_rsi_batch_args(
    args: Mapping[str, Any], *, repo_root: Optional[Path] = None, lane: str = "",
    ast_ok: bool = False, ast_path: Optional[Path] = None, dast_ok: bool = False, dast_path: Optional[Path] = None,
    run_cov: bool = False, cov_ok: bool = False, cov_path: Optional[Path] = None,
    run_mut: Optional[bool] = None, mut_ok: bool = False, mut_path: Optional[Path] = None,
) -> Dict[str, Any]:
    rsi_args: Dict[str, Any] = {k: v for k, v in args.items() if k != "profile"}
    rsi_args["strict_verify"] = bool(args.get("strict_verify", True))
    if "diff_aware" not in rsi_args and repo_root is not None and lane and not _staging_has_python_files(repo_root, lane):
        rsi_args["diff_aware"] = True
    eff_mut_ok = _resolve_eff_mut_ok(run_mut, mut_ok, mut_path)
    sast_ok = _effective_sast_ok(ast_ok, ast_path, rsi_args["strict_verify"])
    for k, ok, p in (("sast_report", sast_ok, ast_path), ("dast_report", dast_ok, dast_path), ("coverage_report", run_cov and cov_ok, cov_path), ("mutation_report", eff_mut_ok, mut_path)):
        _attach_rsi_report_arg(rsi_args, k, ok, p)
    return rsi_args


def _run_optional_cov_gate(
    args: Mapping[str, Any], repo_root: Path, lane: str, cov_path: Path, eff_to: float,
    probes: Dict[str, Any], reports: Dict[str, str],
) -> Tuple[bool, bool]:
    run_cov = bool(args.get("with_coverage", bool(args.get("strict_verify", True))))
    if not run_cov:
        return False, True
    cov_ok, cov_info = _run_probe(_build_qbm_cov_cmd(repo_root, lane, cov_path), repo_root, cov_path, timeout_sec=eff_to, preserve_out_file=True)
    probes["coverage"] = cov_info
    reports["cov"] = str(cov_path)
    return True, cov_ok


def _run_optional_mut_gate(
    args: Mapping[str, Any], repo_root: Path, lane: str, mut_path: Path, eff_to: float,
    probes: Dict[str, Any], reports: Dict[str, str],
) -> Tuple[bool, bool]:
    run_mut = bool(args.get("with_mutation", False))
    if not run_mut:
        return False, True
    mut_ok, mut_info = _run_probe(_build_mut_gate_cmd(repo_root, lane), repo_root, mut_path, timeout_sec=eff_to)
    probes["mutation_gate"] = mut_info
    reports["mut"] = str(mut_path)
    return True, mut_ok


def _parse_batch_timeout(args: Mapping[str, Any]) -> float:
    raw_to = args.get("timeout_sec") if args.get("timeout_sec") is not None else args.get("timeout")
    if raw_to is None:
        return 240.0
    if isinstance(raw_to, bool):
        raise ValueError("invalid_timeout")
    try:
        val = float(raw_to)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid_timeout") from exc
    if not math.isfinite(val) or val <= 0.0:
        raise ValueError("invalid_timeout")
    return val


def run_batch_verify(args: Mapping[str, Any], repo_root: Path, lane: str, cid: str) -> Dict[str, Any]:
    """Esegue in sequenza 1-Job-per-sonda AST, DAST, Coverage QBM, Mutation opz. e RSI strict."""
    diag_dir = _resolve_batch_diag_dir(lane, repo_root=repo_root)
    eff_to = _parse_batch_timeout(args)
    ast_path, dast_path = diag_dir / "ast_guard.json", diag_dir / "dast.json"
    cov_path, mut_path, rsi_path = diag_dir / "cov.json", diag_dir / "mut.json", diag_dir / "rsi.json"

    ast_ok, ast_info = _run_probe(_cmd_ast_guard(args, repo_root, lane), repo_root, ast_path, timeout_sec=eff_to, cwd=repo_root)
    dast_ok, dast_info = _run_probe(_cmd_dast_sandbox(args, repo_root, lane), repo_root, dast_path, timeout_sec=eff_to)
    probes: Dict[str, Any] = {"ast_guard": ast_info, "dast_sandbox": dast_info}
    reports: Dict[str, str] = {"ast": str(ast_path), "dast": str(dast_path)}

    run_cov, cov_ok = _run_optional_cov_gate(args, repo_root, lane, cov_path, eff_to, probes, reports)
    run_mut, mut_ok = _run_optional_mut_gate(args, repo_root, lane, mut_path, eff_to, probes, reports)
    rsi_args = _build_rsi_batch_args(
        args, repo_root=repo_root, lane=lane, ast_ok=ast_ok, ast_path=ast_path,
        dast_ok=dast_ok, dast_path=dast_path, run_cov=run_cov, cov_ok=cov_ok, cov_path=cov_path,
        run_mut=run_mut, mut_ok=mut_ok, mut_path=mut_path,
    )
    rsi_ok, rsi_info = _run_probe(_cmd_rsi_convergence(rsi_args, repo_root, lane), repo_root, rsi_path, timeout_sec=eff_to)
    probes["rsi_convergence"] = rsi_info
    reports["rsi"] = str(rsi_path)

    all_ok = bool(ast_ok and dast_ok and cov_ok and mut_ok and rsi_ok)
    return build_signed_mcp_receipt(
        repo_root, tool_name="nk_verify_nvme", status="OK" if all_ok else "ERROR", conv_id=cid, lane_id=lane,
        exit_code=0 if all_ok else 1, reason="ok" if all_ok else "batch_verify_failed",
        details={"action": "batch_verify", "passed": all_ok, "report_files": reports, "probes": probes},
    )
