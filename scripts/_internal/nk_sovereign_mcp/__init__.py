# -*- coding: utf-8 -*-
"""Pacchetto internal nk-sovereign-mcp: batch_verify single-pass, git_push protetto, prove RSI/slot e Token Broker (pure stdlib -S)."""

from __future__ import annotations

import hmac, importlib, json, math, os, pkgutil, tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

__path__ = pkgutil.extend_path(__path__, __name__)

__all__ = ["token_broker", "run_batch_verify", "execute_nk_git_push"]

_LAZY_EXPORT_MAP: Dict[str, str] = {
    "_read_report_key_bytes": "_internal.nk_common.command_ledger",
    "atomic_write_json": "_internal.nk_common.io", "canonical_json_bytes": "_internal.nk_common.io",
    "is_reparse_entry": "_internal.nk_common.io", "is_valid_sha256_hex": "_internal.nk_common.io",
    "no_dup_pairs_hook": "_internal.nk_common.io", "win_long_path": "_internal.nk_common.io",
    "verify_lane_access": "_internal.nk_common.lane_registry",
    "FailClosedNamedMutex": "_internal.nk_common.nvme_storage_guards", "repo_path_hash12": "_internal.nk_common.nvme_storage_guards",
    "resolve_local_appdata_dir": "_internal.nk_common.nvme_storage_guards",
    "verify_oracle_lock_manifest": "_internal.nk_common.oracle_lock",
    "get_hooks_temp_dir_common": "_internal.nk_common.paths", "is_nk_proget_online_path": "_internal.nk_common.paths",
    "resolve_staging_dir": "_internal.nk_common.paths", "validate_lane_id": "_internal.nk_common.paths",
    "ensure_session_grant_hmac_key": "_internal.nk_common.session_grant_store",
    "verify_l0_gate_hmac": "_internal.nk_common.session_grant_store", "verify_session_grant": "_internal.nk_common.session_grant_store",
    "_BRANCH_RE": "_internal.nk_sovereign_mcp.git_push_ops", "_CONV_ID_RE": "_internal.nk_sovereign_mcp.git_push_ops",
    "_GIT_ENV_EXACT": "_internal.nk_sovereign_mcp.git_push_ops", "_MAX_PUSH_PER_HOUR": "_internal.nk_sovereign_mcp.git_push_ops",
    "_MAX_PUSH_PER_MIN": "_internal.nk_sovereign_mcp.git_push_ops", "_PROTECTED_FORCE_BRANCHES": "_internal.nk_sovereign_mcp.git_push_ops",
    "_PUSH_BOOL_FLAGS": "_internal.nk_sovereign_mcp.git_push_ops", "_PUSH_LEDGER_DOMAIN": "_internal.nk_sovereign_mcp.git_push_ops",
    "_PUSH_MANDATORY_LOCKS": "_internal.nk_sovereign_mcp.git_push_ops", "_REF_NAMESPACE_PREFIXES": "_internal.nk_sovereign_mcp.git_push_ops",
    "_REMOTE_RE": "_internal.nk_sovereign_mcp.git_push_ops", "_WIN32_NO_WINDOW": "_internal.nk_sovereign_mcp.git_push_ops",
    "_acquire_push_slot_or_check": "_internal.nk_sovereign_mcp.git_push_ops", "_build_git_env": "_internal.nk_sovereign_mcp.git_push_ops",
    "_build_git_push_flags": "_internal.nk_sovereign_mcp.git_push_ops", "_check_push_circuit_breaker": "_internal.nk_sovereign_mcp.git_push_ops",
    "_compute_push_ledger_hmac": "_internal.nk_sovereign_mcp.git_push_ops", "_deny_push": "_internal.nk_sovereign_mcp.git_push_ops",
    "_has_forbidden_ref_chars": "_internal.nk_sovereign_mcp.git_push_ops", "_is_breaker_tripped": "_internal.nk_sovereign_mcp.git_push_ops",
    "_is_forbidden_secret_rel": "_internal.nk_sovereign_mcp.git_push_ops", "_is_force_protected_branch": "_internal.nk_sovereign_mcp.git_push_ops",
    "_is_invalid_branch_name": "_internal.nk_sovereign_mcp.git_push_ops", "_is_invalid_remote_name": "_internal.nk_sovereign_mcp.git_push_ops",
    "_load_push_ledger_unlocked": "_internal.nk_sovereign_mcp.git_push_ops", "_normalize_force_branch": "_internal.nk_sovereign_mcp.git_push_ops",
    "_parse_bool_flag": "_internal.nk_sovereign_mcp.git_push_ops", "_reserve_push_ledger_slot": "_internal.nk_sovereign_mcp.git_push_ops",
    "_resolve_current_branch": "_internal.nk_sovereign_mcp.git_push_ops", "_resolve_push_ledger_path": "_internal.nk_sovereign_mcp.git_push_ops",
    "_run_locked_git_push": "_internal.nk_sovereign_mcp.git_push_ops", "_validate_push_auth": "_internal.nk_sovereign_mcp.git_push_ops",
    "_validate_remote_and_branch": "_internal.nk_sovereign_mcp.git_push_ops", "_verify_external_push_hygiene": "_internal.nk_sovereign_mcp.git_push_ops",
    "_verify_push_locks": "_internal.nk_sovereign_mcp.git_push_ops", "_write_push_ledger_unlocked": "_internal.nk_sovereign_mcp.git_push_ops",
    "execute_nk_git_push": "_internal.nk_sovereign_mcp.git_push_ops",
    "_load_and_verify_signed_report": "_internal.nk_sovereign_mcp.handlers_exec", "build_signed_mcp_receipt": "_internal.nk_sovereign_mcp.handlers_exec",
    "exec_in_win32_job": "_internal.nk_sovereign_mcp.handlers_exec", "run_sandboxed_cmd": "_internal.nk_sovereign_mcp.handlers_exec",
    "_cmd_ast_guard": "_internal.nk_sovereign_mcp.rpc_transport", "_cmd_dast_sandbox": "_internal.nk_sovereign_mcp.rpc_transport",
    "_cmd_rsi_convergence": "_internal.nk_sovereign_mcp.rpc_transport", "_py_cmd": "_internal.nk_sovereign_mcp.rpc_transport",
    "TwoPhaseCommitError": "_internal.win32_2pc_engine.constants", "get_repo_batch_mutex_name": "_internal.win32_2pc_engine.constants",
    "_verify_quality_baseline_ratchet": "_internal.win32_2pc_engine.guards_ratchet",
    "Win32NamedMutex": "_internal.win32_2pc_engine.mutex",
    "_assert_slot_lane_match": "_internal.win32_2pc_engine.tensor_session_guard", "_assert_slot_repo_hash_match": "_internal.win32_2pc_engine.tensor_session_guard",
    "_read_active_regular_text": "_internal.win32_2pc_engine.tensor_session_guard", "_strict_loads_active_json": "_internal.win32_2pc_engine.tensor_session_guard",
    "_verify_active_hmac_and_ttl": "_internal.win32_2pc_engine.tensor_session_guard", "resolve_slot_mutex_for_2pc": "_internal.win32_2pc_engine.tensor_session_guard",
    "resolve_slot_path_for_2pc": "_internal.win32_2pc_engine.tensor_session_guard",
}


def __getattr__(name: str) -> Any:
    if name in ("hashlib", "re", "sys", "time"):
        return importlib.import_module(name)
    if (mod_name := _LAZY_EXPORT_MAP.get(name)) is not None:
        return getattr(importlib.import_module(mod_name), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _lazy(name: str) -> Any:
    return getattr(importlib.import_module(__name__), name)


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP) | set(__all__))


_CODE_FILE_SUFFIXES = frozenset((".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".ps1", ".sh"))


def _resolve_batch_diag_dir(lane: str, repo_root: Optional[Path] = None) -> Path:
    is_reparse_entry, repo_path_hash12, validate_lane_id = _lazy("is_reparse_entry"), _lazy("repo_path_hash12"), _lazy("validate_lane_id")

    base = Path(tempfile.gettempdir()).resolve() / "nk_diagnostics"
    slug = validate_lane_id(lane) if lane else "global"
    target = base / (f"{repo_path_hash12(repo_root)}_{slug}" if repo_root is not None else slug)
    if is_reparse_entry(base) or is_reparse_entry(target):
        raise OSError(f"Reparse point vietato in nk_diagnostics: {target}")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _unlink_stale_report(out_path: Path) -> None:
    is_reparse_entry = _lazy("is_reparse_entry")

    if out_path.exists() and not is_reparse_entry(out_path):
        out_path.unlink()


def _persist_probe_if_needed(out_path: Path, parsed: Any, payload: Dict[str, Any], preserve_out_file: bool) -> None:
    if preserve_out_file or (parsed is None and out_path.is_file()):
        return
    atomic_write_json, is_reparse_entry = _lazy("atomic_write_json"), _lazy("is_reparse_entry")

    ok_w, err_w = atomic_write_json(out_path, payload, sort_keys=False, indent=2, reparse_check=is_reparse_entry)
    if not ok_w:
        raise OSError(f"Scrittura report {out_path.name} fallita: {err_w}")


def _is_unverified_probe_pass(payload: Mapping[str, Any]) -> bool:
    if payload.get("passed") is not None or str(payload.get("status") or "").strip().upper() != "UNVERIFIED":
        return False
    tot = payload.get("total_violations")
    return isinstance(tot, int) and not isinstance(tot, bool) and tot == 0


def _eval_probe_ok(rc: int, res: Mapping[str, Any], payload: Mapping[str, Any], out_path: Path, preserve_out_file: bool, *, allow_unverified: bool = False) -> bool:
    if bool(res.get("timed_out")) or rc != 0:
        return False
    if preserve_out_file:
        return out_path.is_file() and str(payload.get("verdict") or "").strip().upper() == "PASS"
    if payload.get("passed") is True:
        return True
    return bool(allow_unverified and _is_unverified_probe_pass(payload))


_UNVERIFIED_PROBE_STATUSES = frozenset(("PASS_WITH_UNVERIFIED", "UNVERIFIED", "TOOL_MISSING"))
_UNVERIFIED_PROBE_SUBKEYS = ("appsec", "frontend", "browser_e2e", "polyglot_lint")


def _extract_direct_unverified_probes(payload: Mapping[str, Any], default_label: str) -> List[str]:
    raw_unv = payload.get("unverified_probes")
    if isinstance(raw_unv, (list, tuple)):
        explicit = [str(x).strip() for x in raw_unv if str(x or "").strip()]
        if explicit:
            return explicit
    st = str(payload.get("verdict") or payload.get("status") or "").strip().upper()
    null_pass = "passed" in payload and payload.get("passed") is None and st not in ("FAIL", "FAILED", "ERROR", "DENIED")
    return [default_label] if (payload.get("has_unverified_evidence") is True or st in _UNVERIFIED_PROBE_STATUSES or null_pass) else []


def _collect_probe_unverified(payload: Mapping[str, Any], default_label: str = "probe") -> Tuple[bool, List[str]]:
    found = _extract_direct_unverified_probes(payload, default_label)
    for sk in _UNVERIFIED_PROBE_SUBKEYS:
        if isinstance(sub := payload.get(sk), Mapping):
            found.extend(_collect_probe_unverified(sub, sk)[1])
    if isinstance(sub_rep := payload.get("sub_reports"), Mapping):
        for sk, sv in sub_rep.items():
            if isinstance(sv, Mapping):
                found.extend(_collect_probe_unverified(sv, str(sk))[1])
    dedup = list(dict.fromkeys(found))
    return bool(dedup), dedup


def _aggregate_batch_unverified(probes: Mapping[str, Any]) -> Tuple[bool, List[str]]:
    found: List[str] = []
    for pname, pinfo in probes.items():
        if not isinstance(pinfo, Mapping):
            continue
        sub_raw = pinfo.get("unverified_probes")
        if isinstance(sub_raw, (list, tuple)) and any(str(x or "").strip() for x in sub_raw):
            for x in sub_raw:
                if label := str(x or "").strip():
                    found.append(pname if label == "probe" else label)
        elif pinfo.get("has_unverified_evidence") is True:
            found.append(str(pname))
    dedup = list(dict.fromkeys(found))
    return bool(dedup), dedup


def _run_probe(cmd: List[str], repo_root: Path, out_path: Path, *, timeout_sec: float, cwd: Optional[Path] = None, preserve_out_file: bool = False, allow_unverified: bool = False) -> Tuple[bool, Dict[str, Any]]:
    run_sandboxed_cmd = _lazy("run_sandboxed_cmd")

    _unlink_stale_report(out_path)
    res = run_sandboxed_cmd(cmd, repo_root, cwd=cwd, timeout_sec=timeout_sec)
    rc, parsed = int(res["exit_code"]), res.get("parsed_json")
    payload: Dict[str, Any] = parsed if isinstance(parsed, dict) else {"passed": rc == 0, "exit_code": rc, "stdout": res["stdout"], "stderr": res["stderr"]}
    _persist_probe_if_needed(out_path, parsed, payload, preserve_out_file)
    probe_ok = _eval_probe_ok(rc, res, payload, out_path, preserve_out_file, allow_unverified=allow_unverified)
    has_unv, unv_probes = _collect_probe_unverified(payload)
    return probe_ok, {
        "exit_code": rc, "passed": probe_ok, "timed_out": bool(res.get("timed_out")),
        "status": str(payload.get("verdict") or payload.get("status") or ("OK" if probe_ok else "FAIL")),
        "has_unverified_evidence": has_unv, "unverified_probes": unv_probes,
    }


def _append_opt_flag(cmd: List[str], flag: str, path: Optional[Path], *, require_hmac: bool = False) -> None:
    if path is not None and (_has_hmac_sig(path) if require_hmac else path.is_file()):
        cmd.extend([flag, str(path)])


def _build_qbm_cov_cmd(repo_root: Path, lane: str, cov_path: Path, *, dast_path: Optional[Path] = None, cov_raw_path: Optional[Path] = None, ast_path: Optional[Path] = None) -> List[str]:
    _py_cmd = _lazy("_py_cmd")

    cmd = _py_cmd(repo_root, "quality_baseline_manager.py", "check", "--check-only", "--live", "--with-coverage", "--overlay-staging", "--out-report", str(cov_path), "--json")
    if lane:
        cmd.extend(["--lane-id", lane])
    _append_opt_flag(cmd, "--from-dast-report", dast_path)
    _append_opt_flag(cmd, "--cov-json", cov_raw_path)
    _append_opt_flag(cmd, "--sast-report", ast_path, require_hmac=True)
    return cmd


def _build_mut_gate_cmd(repo_root: Path, lane: str) -> List[str]:
    _py_cmd = _lazy("_py_cmd")

    cmd = _py_cmd(repo_root, "builder_mutation_gate.py", "--workspace-root", str(repo_root), "--overlay-staging", "--diff-aware", "--json")
    if lane:
        cmd.extend(["--lane-id", lane])
    return cmd


def _staging_has_python_files(repo_root: Path, lane: str) -> bool:
    if not lane:
        return False
    resolve_staging_dir = _lazy("resolve_staging_dir")

    stg_dir, _ = resolve_staging_dir(repo_root, lane_id=lane)
    return stg_dir.is_dir() and any(p.is_file() and p.suffix.lower() == ".py" and "__pycache__" not in p.parts for p in stg_dir.rglob("*"))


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
    return False if (eff and mut_path is not None and mut_path.is_file() and _is_vacuous_mut_pass(mut_path)) else eff


def _effective_sast_ok(ast_ok: bool, ast_path: Optional[Path], strict_verify: bool) -> bool:
    return bool(ast_ok) and (True if not strict_verify else _has_hmac_sig(ast_path))


def _attach_rsi_passthrough_flags(rsi_args: Dict[str, Any], args: Mapping[str, Any]) -> None:
    rsi_args.update({k: args[k] for k in ("blind_panel_report", "strict_ci", "intake_trace", "intake_spec") if args.get(k) is not None})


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
    _attach_rsi_passthrough_flags(rsi_args, args)
    return rsi_args


def _opt_cov_sources(dast_ok: bool, dast_path: Optional[Path], cov_raw_path: Optional[Path], ast_ok: bool, ast_path: Optional[Path]) -> Dict[str, Optional[Path]]:
    return {"dast_path": dast_path if dast_ok else None, "cov_raw_path": cov_raw_path if dast_ok else None, "ast_path": ast_path if ast_ok else None}


def _run_optional_cov_gate(
    args: Mapping[str, Any], repo_root: Path, lane: str, cov_path: Path, eff_to: float, probes: Dict[str, Any], reports: Dict[str, str],
    *, dast_ok: bool = False, dast_path: Optional[Path] = None, cov_raw_path: Optional[Path] = None, ast_ok: bool = False, ast_path: Optional[Path] = None,
) -> Tuple[bool, bool]:
    if not bool(args.get("with_coverage", bool(args.get("strict_verify", True)))):
        return False, True
    cmd = _build_qbm_cov_cmd(repo_root, lane, cov_path, **_opt_cov_sources(dast_ok, dast_path, cov_raw_path, ast_ok, ast_path))
    cov_ok, cov_info = _run_probe(cmd, repo_root, cov_path, timeout_sec=eff_to, preserve_out_file=True)
    probes["coverage"], reports["cov"] = cov_info, str(cov_path)
    return True, cov_ok


def _run_optional_mut_gate(args: Mapping[str, Any], repo_root: Path, lane: str, mut_path: Path, eff_to: float, probes: Dict[str, Any], reports: Dict[str, str]) -> Tuple[bool, bool]:
    if not bool(args.get("with_mutation", False)):
        return False, True
    mut_ok, mut_info = _run_probe(_build_mut_gate_cmd(repo_root, lane), repo_root, mut_path, timeout_sec=eff_to)
    probes["mutation_gate"], reports["mut"] = mut_info, str(mut_path)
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


def _build_single_pass_dast_args(args: Mapping[str, Any], ast_ok: bool, ast_path: Path, cov_raw_path: Path) -> Dict[str, Any]:
    dast_args: Dict[str, Any] = dict(args)
    if ast_ok and _has_hmac_sig(ast_path) and not dast_args.get("sast_report"):
        dast_args["sast_report"] = str(ast_path)
    if bool(args.get("with_coverage", bool(args.get("strict_verify", True)))):
        dast_args["with_coverage"], dast_args["cov_json"] = True, str(cov_raw_path)
    return dast_args


def run_batch_verify(args: Mapping[str, Any], repo_root: Path, lane: str, cid: str) -> Dict[str, Any]:
    """Esegue single-pass 1x AST, DAST (+cov), QBM check/ratchet, Mutation opz. e RSI strict."""
    build_signed_mcp_receipt = _lazy("build_signed_mcp_receipt")
    _cmd_ast_guard, _cmd_dast_sandbox, _cmd_rsi_convergence = _lazy("_cmd_ast_guard"), _lazy("_cmd_dast_sandbox"), _lazy("_cmd_rsi_convergence")

    diag_dir, eff_to = _resolve_batch_diag_dir(lane, repo_root=repo_root), _parse_batch_timeout(args)
    ast_path, dast_path, cov_path, cov_raw_path, mut_path, rsi_path = (
        diag_dir / "ast_guard.json", diag_dir / "dast.json", diag_dir / "cov.json",
        diag_dir / "cov_raw.json", diag_dir / "mut.json", diag_dir / "rsi.json",
    )
    _unlink_stale_report(cov_raw_path)
    allow_unv = not bool(args.get("strict_appsec") or args.get("strict_ci"))
    ast_ok, ast_info = _run_probe(_cmd_ast_guard(args, repo_root, lane), repo_root, ast_path, timeout_sec=eff_to, cwd=repo_root, allow_unverified=allow_unv)
    dast_args = _build_single_pass_dast_args(args, ast_ok, ast_path, cov_raw_path)
    dast_ok, dast_info = _run_probe(_cmd_dast_sandbox(dast_args, repo_root, lane), repo_root, dast_path, timeout_sec=eff_to)
    probes: Dict[str, Any] = {"ast_guard": ast_info, "dast_sandbox": dast_info}
    reports: Dict[str, str] = {"ast": str(ast_path), "dast": str(dast_path)}
    run_cov, cov_ok = _run_optional_cov_gate(args, repo_root, lane, cov_path, eff_to, probes, reports, dast_ok=dast_ok, dast_path=dast_path, cov_raw_path=cov_raw_path, ast_ok=ast_ok, ast_path=ast_path)
    run_mut, mut_ok = _run_optional_mut_gate(args, repo_root, lane, mut_path, eff_to, probes, reports)
    rsi_args = _build_rsi_batch_args(args, repo_root=repo_root, lane=lane, ast_ok=ast_ok, ast_path=ast_path, dast_ok=dast_ok, dast_path=dast_path, run_cov=run_cov, cov_ok=cov_ok, cov_path=cov_path, run_mut=run_mut, mut_ok=mut_ok, mut_path=mut_path)
    rsi_ok, rsi_info = _run_probe(_cmd_rsi_convergence(rsi_args, repo_root, lane), repo_root, rsi_path, timeout_sec=eff_to)
    probes["rsi_convergence"], reports["rsi"] = rsi_info, str(rsi_path)
    all_ok = bool(ast_ok and dast_ok and cov_ok and mut_ok and rsi_ok)
    batch_has_unv, batch_unv_probes = _aggregate_batch_unverified(probes)
    return build_signed_mcp_receipt(
        repo_root, tool_name="nk_verify_nvme", status="OK" if all_ok else "ERROR", conv_id=cid, lane_id=lane,
        exit_code=0 if all_ok else 1, reason="ok" if all_ok else "batch_verify_failed",
        details={
            "action": "batch_verify", "passed": all_ok, "report_files": reports, "probes": probes,
            "has_unverified_evidence": batch_has_unv, "unverified_probes": batch_unv_probes,
        },
    )


def _has_code_files(rel_paths: Sequence[str]) -> bool:
    return any(Path(str(rp)).suffix.lower() in _CODE_FILE_SUFFIXES for rp in rel_paths)


def _check_rsi_conflict_and_penalty(rsi_d: Dict[str, Any]) -> Optional[str]:
    if rsi_d.get("epistemic_conflict") is True:
        return "rsi epistemic_conflict attivo"
    unm_comp = rsi_d.get("unmeasured_components")
    if unm_comp is not None and (not isinstance(unm_comp, (list, tuple)) or len(unm_comp) > 0):
        return "rsi unmeasured_components non vuoto"
    gp = rsi_d.get("gaming_penalty", 0)
    if isinstance(gp, bool) or not isinstance(gp, (int, float)) or not math.isfinite(float(gp)) or float(gp) != 0.0:
        return f"rsi gaming_penalty != 0 ({gp!r})"
    return None


def _check_cert_tier_value(cert_tier: str, has_code_files: bool) -> Optional[str]:
    if has_code_files and cert_tier == "STATIC_PASS":
        return "rsi STATIC_PASS vietato su file di codice"
    allowed = ("CERTIFIED_PASS",) if has_code_files else ("CERTIFIED_PASS", "STATIC_PASS")
    return None if cert_tier in allowed else f"rsi certification_tier != CERTIFIED_PASS ({cert_tier or 'MISSING'})"


def _check_rsi_certification_fields(rsi_d: Dict[str, Any], has_code_files: bool) -> Optional[str]:
    cert_tier = str(rsi_d.get("certification_tier") or "").strip().upper()
    if (tier_err := _check_cert_tier_value(cert_tier, has_code_files)) is not None:
        return tier_err
    rsi_status = str(rsi_d.get("status") or rsi_d.get("final_status") or "").strip().upper()
    return f"rsi status != CONVERGED_OPTIMAL ({rsi_status or 'MISSING'})" if rsi_status != "CONVERGED_OPTIMAL" else _check_rsi_conflict_and_penalty(rsi_d)


def _check_rsi_scores(rsi_d: Dict[str, Any]) -> Optional[str]:
    g_hard, q_v2 = rsi_d.get("g_hard"), rsi_d.get("q_v2")
    if isinstance(g_hard, bool) or g_hard != 1:
        return f"rsi g_hard != 1 ({g_hard!r})"
    if isinstance(q_v2, bool) or not isinstance(q_v2, (int, float)) or not math.isfinite(float(q_v2)) or float(q_v2) < 100.0 - 1e-9:
        return f"rsi q_v2 < 100.0 ({q_v2!r})"
    return None


def _verify_rsi_proof(root: Path, stg_sha: str, rsi_report: Optional[Union[str, Path, Mapping[str, Any]]], report_key_path: Optional[Union[str, Path]], *, has_code_files: bool = True) -> Optional[str]:
    _load_and_verify_signed_report = _lazy("_load_and_verify_signed_report")

    rsi_d, err = _load_and_verify_signed_report(root, stg_sha, rsi_report, "rsi", report_key_path)
    if err or rsi_d is None:
        return err or "rsi report mancante"
    if rsi_d.get("dry_run") or rsi_d.get("passed") is not True:
        return "rsi report dry-run o non passed"
    unm = rsi_d.get("unmeasured_reasons")
    if unm is not None and (not isinstance(unm, (list, tuple)) or len(unm) > 0):
        return f"rsi unmeasured_reasons non vuoto: {unm!r}"
    return _check_rsi_certification_fields(rsi_d, has_code_files) or _check_rsi_scores(rsi_d)


def _verify_slot_cid_binding(payload: Mapping[str, Any], norm_lane: Optional[str], conv_id: Optional[str]) -> Optional[str]:
    _ = norm_lane
    slot_cid = str(payload.get("conv_id") or payload.get("conversation_id") or payload.get("owner_cid") or "").strip()
    if slot_cid and conv_id and not hmac.compare_digest(slot_cid, str(conv_id).strip()):
        return f"slot Tensor-RSI conv_id mismatch: {slot_cid!r}"
    return None if slot_cid else "slot Tensor-RSI conv_id mancante"


def _verify_slot_proof(root: Path, norm_lane: Optional[str], stg_sha: str, conv_id: Optional[str] = None) -> Optional[str]:
    TwoPhaseCommitError, Win32NamedMutex = _lazy("TwoPhaseCommitError"), _lazy("Win32NamedMutex")
    _assert_slot_lane_match, _assert_slot_repo_hash_match = _lazy("_assert_slot_lane_match"), _lazy("_assert_slot_repo_hash_match")
    _read_active_regular_text, _strict_loads_active_json = _lazy("_read_active_regular_text"), _lazy("_strict_loads_active_json")
    _verify_active_hmac_and_ttl, resolve_slot_mutex_for_2pc, resolve_slot_path_for_2pc = _lazy("_verify_active_hmac_and_ttl"), _lazy("resolve_slot_mutex_for_2pc"), _lazy("resolve_slot_path_for_2pc")

    slot_p = resolve_slot_path_for_2pc(root, lane_id=norm_lane)
    with Win32NamedMutex(resolve_slot_mutex_for_2pc(root, lane_id=norm_lane), timeout_ms=5000, is_path=False):
        try:
            if (raw_txt := _read_active_regular_text(slot_p)) is None:
                return f"slot Tensor-RSI assente: {slot_p.name}"
            payload = _strict_loads_active_json(raw_txt, slot_p)
            _verify_active_hmac_and_ttl(payload)
            _assert_slot_lane_match(payload, norm_lane)
            _assert_slot_repo_hash_match(payload, root)
        except TwoPhaseCommitError as exc:
            return str(exc)
        if (cid_err := _verify_slot_cid_binding(payload, norm_lane, conv_id)) is not None:
            return cid_err
        if payload.get("accepted") is not True or payload.get("strict_verified") is not True:
            return "slot Tensor-RSI non approvato o privo di strict_verified=True"
        if not hmac.compare_digest(str(payload.get("staging_manifest_sha256") or "").strip().lower(), stg_sha.lower()):
            return "slot Tensor-RSI staging_manifest_sha256 mismatch"
    return None


def _verify_lane_ownership_if_needed(root: Path, norm_lane: Optional[str], conv_id: str) -> Optional[str]:
    if norm_lane is None:
        return None
    verify_lane_access = _lazy("verify_lane_access")

    try:
        ok, code = verify_lane_access(root, norm_lane, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        return f"lane_access_denied:{exc}"
    return None if ok else f"lane_access_denied:{code}"


def _verify_l0_brief_binding(root: Path, conv_id: str, grant_obj: Mapping[str, Any], grant_key_path: Any) -> Optional[str]:
    if not (exp_bid := str(grant_obj.get("l0_brief_id") or "").strip()):
        return "l0_brief_id_missing_in_grant"
    is_reparse_entry, no_dup_pairs_hook = _lazy("is_reparse_entry"), _lazy("no_dup_pairs_hook")
    get_hooks_temp_dir_common, verify_l0_gate_hmac = _lazy("get_hooks_temp_dir_common"), _lazy("verify_l0_gate_hmac")

    gate_p = get_hooks_temp_dir_common(create=False) / f"l0_gate_{conv_id}.json"
    if is_reparse_entry(gate_p.parent) or is_reparse_entry(gate_p) or not gate_p.is_file():
        return f"l0_gate_missing_for_brief:{exp_bid}"
    try:
        gdata = json.loads(gate_p.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return f"l0_gate_invalid:{exc}"
    if not isinstance(gdata, dict) or not verify_l0_gate_hmac(gdata, conv_id=conv_id, repo_root=root, key_path=grant_key_path):
        return "l0_gate_hmac_invalid"
    got_bid = str(gdata.get("brief_id") or "").strip()
    return None if (got_bid and hmac.compare_digest(got_bid, exp_bid)) else f"l0_brief_id_mismatch:{got_bid or 'MISSING'}!={exp_bid}"


def _verify_baseline_and_gov_lock(root: Path, stg_dir: Path) -> Optional[str]:
    is_reparse_entry, verify_oracle_lock_manifest = _lazy("is_reparse_entry"), _lazy("verify_oracle_lock_manifest")
    TwoPhaseCommitError, _verify_quality_baseline_ratchet = _lazy("TwoPhaseCommitError"), _lazy("_verify_quality_baseline_ratchet")

    gov_lock = root / "nk_tracking" / "governance_lock.json"
    if is_reparse_entry(gov_lock.parent) or is_reparse_entry(gov_lock) or is_reparse_entry(root / "scripts"):
        return "reparse point vietato su governance_lock.json"
    if gov_lock.is_file():
        res = verify_oracle_lock_manifest(gov_lock, root / "scripts", require_hmac=True)
        if not res.get("passed"):
            return f"governance_lock.json corrotto o non allineato: {res.get('mismatches', ())[:3]}"
    elif (root / ".agents" / "skills").is_dir() and (root / "nk_tracking" / "oracle_lock.json").is_file():
        return "governance_lock.json obbligatorio mancante su HUB_SOVEREIGN"
    dst_bl, stg_bl = root / "nk_tracking" / "quality_baseline.json", stg_dir / "nk_tracking" / "quality_baseline.json"
    if is_reparse_entry(dst_bl) or is_reparse_entry(stg_bl):
        return "reparse point vietato su quality_baseline.json"
    if dst_bl.exists() or stg_bl.exists():
        try:
            _verify_quality_baseline_ratchet(dst_bl, stg_bl, allow_ratchet_down=False)
        except TwoPhaseCommitError as exc:
            return f"baseline ratchet fallito: {exc}"
    return None
