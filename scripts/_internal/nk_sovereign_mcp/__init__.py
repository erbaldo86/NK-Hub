# -*- coding: utf-8 -*-
"""Pacchetto internal nk-sovereign-mcp: batch_verify single-pass, git_push protetto, prove RSI/slot e Token Broker (pure stdlib -S)."""

from __future__ import annotations

import hashlib, hmac, json, math, os, pkgutil, re, sys, tempfile, time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

__path__ = pkgutil.extend_path(__path__, __name__)

from _internal.nk_common.command_ledger import _read_report_key_bytes
from _internal.nk_common.io import (
    atomic_write_json, canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook, win_long_path,
)
from _internal.nk_common.lane_registry import verify_lane_access
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12, resolve_local_appdata_dir
from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest
from _internal.nk_common.paths import get_hooks_temp_dir_common, is_nk_proget_online_path, resolve_staging_dir, validate_lane_id
from _internal.nk_common.session_grant_store import ensure_session_grant_hmac_key, verify_l0_gate_hmac, verify_session_grant
from _internal.nk_sovereign_mcp.handlers_exec import (
    _load_and_verify_signed_report, build_signed_mcp_receipt, exec_in_win32_job, run_sandboxed_cmd,
)
from _internal.nk_sovereign_mcp.rpc_transport import (
    _cmd_ast_guard, _cmd_dast_sandbox, _cmd_rsi_convergence, _py_cmd,
)
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError, get_repo_batch_mutex_name
from _internal.win32_2pc_engine.guards_ratchet import _verify_quality_baseline_ratchet
from _internal.win32_2pc_engine.mutex import Win32NamedMutex
from _internal.win32_2pc_engine.tensor_session_guard import (
    _assert_slot_lane_match, _assert_slot_repo_hash_match, _read_active_regular_text,
    _strict_loads_active_json, _verify_active_hmac_and_ttl, resolve_slot_mutex_for_2pc, resolve_slot_path_for_2pc,
)

__all__ = ["token_broker", "run_batch_verify", "execute_nk_git_push"]

_CONV_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_REMOTE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,128}$")
_PROTECTED_FORCE_BRANCHES = frozenset(("main", "master", "production"))
_REF_NAMESPACE_PREFIXES = ("refs/", "heads/", "tags/", "remotes/")
_PUSH_BOOL_FLAGS = ("dry_run", "set_upstream", "force", "push_tags")
_PUSH_LEDGER_DOMAIN = b"nk-push-ledger-v1:"
_GIT_ENV_EXACT = frozenset({
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE",
    "HOME", "HOMEDRIVE", "HOMEPATH", "APPDATA", "SYSTEMDRIVE", "PROGRAMDATA", "SSH_AUTH_SOCK",
})
_PUSH_MANDATORY_LOCKS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("oracle_lock.json", ("tests",)), ("oracle_lock_holdout.json", ("nk_tracking", "oracle_holdout")), ("governance_lock.json", ("scripts",)),
)
_CODE_FILE_SUFFIXES = frozenset((".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".ps1", ".sh"))
_WIN32_NO_WINDOW, _MAX_PUSH_PER_HOUR, _MAX_PUSH_PER_MIN = 0x08000200, 10, 3


def _resolve_batch_diag_dir(lane: str, repo_root: Optional[Path] = None) -> Path:
    base = Path(tempfile.gettempdir()).resolve() / "nk_diagnostics"
    slug = validate_lane_id(lane) if lane else "global"
    target = base / (f"{repo_path_hash12(repo_root)}_{slug}" if repo_root is not None else slug)
    if is_reparse_entry(base) or is_reparse_entry(target):
        raise OSError(f"Reparse point vietato in nk_diagnostics: {target}")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _unlink_stale_report(out_path: Path) -> None:
    if out_path.exists() and not is_reparse_entry(out_path):
        out_path.unlink()


def _persist_probe_if_needed(out_path: Path, parsed: Any, payload: Dict[str, Any], preserve_out_file: bool) -> None:
    if preserve_out_file or (parsed is None and out_path.is_file()):
        return
    ok_w, err_w = atomic_write_json(out_path, payload, sort_keys=False, indent=2, reparse_check=is_reparse_entry)
    if not ok_w:
        raise OSError(f"Scrittura report {out_path.name} fallita: {err_w}")


def _eval_probe_ok(rc: int, res: Mapping[str, Any], payload: Mapping[str, Any], out_path: Path, preserve_out_file: bool) -> bool:
    if bool(res.get("timed_out")) or rc != 0:
        return False
    return (out_path.is_file() and str(payload.get("verdict") or "").strip().upper() == "PASS") if preserve_out_file else (payload.get("passed") is True)


def _run_probe(cmd: List[str], repo_root: Path, out_path: Path, *, timeout_sec: float, cwd: Optional[Path] = None, preserve_out_file: bool = False) -> Tuple[bool, Dict[str, Any]]:
    _unlink_stale_report(out_path)
    res = run_sandboxed_cmd(cmd, repo_root, cwd=cwd, timeout_sec=timeout_sec)
    rc, parsed = int(res["exit_code"]), res.get("parsed_json")
    payload: Dict[str, Any] = parsed if isinstance(parsed, dict) else {"passed": rc == 0, "exit_code": rc, "stdout": res["stdout"], "stderr": res["stderr"]}
    _persist_probe_if_needed(out_path, parsed, payload, preserve_out_file)
    probe_ok = _eval_probe_ok(rc, res, payload, out_path, preserve_out_file)
    return probe_ok, {"exit_code": rc, "passed": probe_ok, "timed_out": bool(res.get("timed_out")), "status": str(payload.get("verdict") or payload.get("status") or ("OK" if probe_ok else "FAIL"))}


def _append_opt_flag(cmd: List[str], flag: str, path: Optional[Path], *, require_hmac: bool = False) -> None:
    if path is not None and (_has_hmac_sig(path) if require_hmac else path.is_file()):
        cmd.extend([flag, str(path)])


def _build_qbm_cov_cmd(repo_root: Path, lane: str, cov_path: Path, *, dast_path: Optional[Path] = None, cov_raw_path: Optional[Path] = None, ast_path: Optional[Path] = None) -> List[str]:
    cmd = _py_cmd(repo_root, "quality_baseline_manager.py", "check", "--check-only", "--live", "--with-coverage", "--overlay-staging", "--out-report", str(cov_path), "--json")
    if lane:
        cmd.extend(["--lane-id", lane])
    _append_opt_flag(cmd, "--from-dast-report", dast_path)
    _append_opt_flag(cmd, "--cov-json", cov_raw_path)
    _append_opt_flag(cmd, "--sast-report", ast_path, require_hmac=True)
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
    diag_dir, eff_to = _resolve_batch_diag_dir(lane, repo_root=repo_root), _parse_batch_timeout(args)
    ast_path, dast_path, cov_path, cov_raw_path, mut_path, rsi_path = (
        diag_dir / "ast_guard.json", diag_dir / "dast.json", diag_dir / "cov.json",
        diag_dir / "cov_raw.json", diag_dir / "mut.json", diag_dir / "rsi.json",
    )
    _unlink_stale_report(cov_raw_path)
    ast_ok, ast_info = _run_probe(_cmd_ast_guard(args, repo_root, lane), repo_root, ast_path, timeout_sec=eff_to, cwd=repo_root)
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
    return build_signed_mcp_receipt(
        repo_root, tool_name="nk_verify_nvme", status="OK" if all_ok else "ERROR", conv_id=cid, lane_id=lane,
        exit_code=0 if all_ok else 1, reason="ok" if all_ok else "batch_verify_failed",
        details={"action": "batch_verify", "passed": all_ok, "report_files": reports, "probes": probes},
    )


def _build_git_env() -> Dict[str, str]:
    return {k: v for k, v in os.environ.items() if k in _GIT_ENV_EXACT}


def _parse_bool_flag(args: Mapping[str, Any], key: str) -> bool:
    val = args.get(key)
    if val is None or isinstance(val, bool):
        return bool(val) if val is not None else False
    raise ValueError(f"Invalid boolean flag '{key}'")


def _deny_push(repo_root: Path, cid: str, reason: str, *, details: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    return build_signed_mcp_receipt(repo_root, tool_name="nk_git_push", status="DENIED", conv_id=cid or "mcp_anonymous", tier="TIER_B", exit_code=1, reason=reason, details=details)


def _validate_push_auth(repo_root: Path, cid: str) -> Optional[Dict[str, Any]]:
    if not cid or cid.lower().startswith("default_") or not _CONV_ID_RE.fullmatch(cid):
        return _deny_push(repo_root, cid, "missing_or_invalid_conv_id")
    if is_nk_proget_online_path(repo_root):
        return _deny_push(repo_root, cid, "GIT_PUSH_ONLINE_READONLY_DENIED")
    gr = verify_session_grant(repo_root, cid)
    if not gr.get("valid"):
        return _deny_push(repo_root, cid, f"grant_invalid:{gr.get('reason')}")
    return _deny_push(repo_root, cid, "GIT_PUSH_TIER_B_AUTO_EXT_DENIED") if str(gr.get("allowed_tier") or "") == "TIER_B_AUTO_EXT" else None


def _resolve_current_branch(repo_root: Path, git_env: Dict[str, str]) -> Optional[str]:
    rc, timed_out, out_txt, _ = exec_in_win32_job(["git", "rev-parse", "--abbrev-ref", "HEAD"], str(repo_root), git_env, _WIN32_NO_WINDOW if sys.platform == "win32" else 0, 30.0)
    if timed_out or rc != 0:
        return None
    br = out_txt.strip()
    return None if (not br or br == "HEAD") else br


def _has_forbidden_ref_chars(val: str, extra: Tuple[str, ...]) -> bool:
    return any(ch in val for ch in extra) or any(ch.isspace() or ord(ch) < 32 for ch in val)


def _is_invalid_remote_name(remote: str) -> bool:
    return not remote or remote.startswith("-") or remote in (".", "..") or _has_forbidden_ref_chars(remote, ("/", "\\", ":", "@")) or not _REMOTE_RE.fullmatch(remote)


def _is_invalid_branch_name(branch: str) -> bool:
    low = branch.lower()
    if _has_forbidden_ref_chars(branch, (":", "+", "@", "\\")):
        return True
    return not branch or branch == "HEAD" or branch.startswith(("-", "/")) or branch.endswith("/") or ".." in branch or "//" in branch or low.endswith(".lock") or low.startswith(_REF_NAMESPACE_PREFIXES) or not _BRANCH_RE.fullmatch(branch)


def _validate_remote_and_branch(args: Mapping[str, Any], repo_root: Path, git_env: Dict[str, str]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    remote = str(args.get("remote") or "origin").strip() or "origin"
    if _is_invalid_remote_name(remote):
        return None, None, "GIT_PUSH_INVALID_REMOTE"
    raw_branch = str(args.get("branch") or "").strip()
    branch = raw_branch if raw_branch else (_resolve_current_branch(repo_root, git_env) or "")
    return (None, None, "GIT_PUSH_INVALID_OR_DETACHED_BRANCH") if _is_invalid_branch_name(branch) else (remote, branch, None)


def _normalize_force_branch(low: str) -> Optional[str]:
    for pfx in ("refs/heads/", "heads/"):
        if low.startswith(pfx):
            return low[len(pfx):]
    return None if low.startswith(("refs/tags/", "tags/", "refs/remotes/", "remotes/", "refs/")) else low


def _is_force_protected_branch(branch: str) -> bool:
    norm = _normalize_force_branch(branch.strip().lower())
    return norm is None or norm in _PROTECTED_FORCE_BRANCHES or norm.startswith("release/")


def _verify_push_locks(repo_root: Path) -> Optional[str]:
    for lk_name, target_parts in _PUSH_MANDATORY_LOCKS:
        lk_path, target_sub = repo_root / "nk_tracking" / lk_name, repo_root.joinpath(*target_parts)
        if is_reparse_entry(lk_path.parent) or is_reparse_entry(lk_path) or is_reparse_entry(target_sub):
            return "GIT_PUSH_LOCK_DRIFT_DENIED"
        if lk_path.is_file():
            if not verify_oracle_lock_manifest(lk_path, target_sub).get("passed"):
                return "GIT_PUSH_LOCK_DRIFT_DENIED"
        elif target_sub.is_dir() and any(target_sub.iterdir()):
            return "GIT_PUSH_LOCK_DRIFT_DENIED"
    return None


def _resolve_push_ledger_path(repo_h12: str) -> Path:
    env_p = os.environ.get("NK_GIT_PUSH_LEDGER_PATH", "").strip()
    cand = Path(env_p).expanduser() if env_p else (resolve_local_appdata_dir() / "nk_hub" / "push_ledger" / f"{repo_h12}.json")
    for p in (cand.parent.parent, cand.parent, cand):
        if p.is_symlink() or is_reparse_entry(p):
            raise OSError(f"Reparse point vietato su push_ledger: {p}")
    return cand.resolve()


def _compute_push_ledger_hmac(body: Mapping[str, Any], key_bytes: bytes) -> str:
    return hmac.new(key_bytes, _PUSH_LEDGER_DOMAIN + canonical_json_bytes({k: v for k, v in body.items() if k != "hmac_sha256"}), hashlib.sha256).hexdigest()


def _load_push_ledger_unlocked(ledger_path: Path, repo_h12: str, key_bytes: bytes) -> List[Dict[str, Any]]:
    if is_reparse_entry(ledger_path):
        raise OSError(f"Reparse point vietato su push_ledger: {ledger_path}")
    if not ledger_path.is_file():
        return []
    data = json.loads(win_long_path(ledger_path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    if not isinstance(data, dict) or data.get("repo_hash12") != repo_h12 or not is_valid_sha256_hex(data.get("hmac_sha256")):
        raise ValueError("push_ledger.json non valido o binding mismatch")
    if not hmac.compare_digest(_compute_push_ledger_hmac(data, key_bytes), str(data["hmac_sha256"]).lower()):
        raise ValueError("push_ledger.json HMAC non valido")
    if not isinstance(pushes := data.get("pushes"), list):
        raise ValueError("push_ledger.json campo pushes non valido")
    return [dict(p) for p in pushes if isinstance(p, dict)]


def _is_breaker_tripped(pushes: List[Dict[str, Any]], now_ts: float) -> bool:
    recent_hr = sum(1 for p in pushes if isinstance(p.get("ts"), (int, float)) and (now_ts - float(p["ts"])) <= 3600.0)
    recent_min = sum(1 for p in pushes if isinstance(p.get("ts"), (int, float)) and (now_ts - float(p["ts"])) <= 60.0)
    return recent_hr >= _MAX_PUSH_PER_HOUR or recent_min >= _MAX_PUSH_PER_MIN


def _check_push_circuit_breaker(repo_h12: str, ledger_path: Path, key_bytes: bytes) -> Optional[str]:
    with FailClosedNamedMutex(f"Local\\NK_PushLedger_{repo_h12}", wait_ms=5000):
        pushes = _load_push_ledger_unlocked(ledger_path, repo_h12, key_bytes)
    return "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED" if _is_breaker_tripped(pushes, time.time()) else None


def _write_push_ledger_unlocked(repo_h12: str, ledger_path: Path, key_bytes: bytes, pushes: List[Dict[str, Any]], entry: Dict[str, Any]) -> None:
    cutoff = time.time() - 86400.0
    body: Dict[str, Any] = {"version": "v1", "repo_hash12": repo_h12, "pushes": [p for p in pushes if isinstance(p.get("ts"), (int, float)) and float(p["ts"]) >= cutoff] + [entry]}
    body["hmac_sha256"] = _compute_push_ledger_hmac(body, key_bytes)
    ok, err = atomic_write_json(ledger_path, body, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura push_ledger fallita: {err}")


def _reserve_push_ledger_slot(repo_h12: str, ledger_path: Path, key_bytes: bytes, entry: Dict[str, Any]) -> Optional[str]:
    with FailClosedNamedMutex(f"Local\\NK_PushLedger_{repo_h12}", wait_ms=5000):
        pushes = _load_push_ledger_unlocked(ledger_path, repo_h12, key_bytes)
        if _is_breaker_tripped(pushes, time.time()):
            return "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED"
        _write_push_ledger_unlocked(repo_h12, ledger_path, key_bytes, pushes, entry)
    return None


def _build_git_push_flags(args: Mapping[str, Any], force: bool) -> List[str]:
    flags = [fl for k, fl in (("dry_run", "--dry-run"), ("set_upstream", "--set-upstream")) if _parse_bool_flag(args, k)]
    if force:
        flags.append("--force-with-lease")
    if _parse_bool_flag(args, "push_tags"):
        flags.append("--tags")
    return flags


def _acquire_push_slot_or_check(dry_run: bool, repo_h12: str, ledger_path: Path, key_bytes: bytes, cid: str, remote: str, branch: str, force: bool) -> Optional[str]:
    if dry_run:
        return _check_push_circuit_breaker(repo_h12, ledger_path, key_bytes)
    return _reserve_push_ledger_slot(repo_h12, ledger_path, key_bytes, {"ts": time.time(), "conv_id": cid, "remote": remote, "branch": branch, "force": force, "pre_registered": True})


def _run_locked_git_push(args: Mapping[str, Any], repo_root: Path, cid: str, remote: str, branch: str, force: bool, git_env: Dict[str, str]) -> Dict[str, Any]:
    if force and _parse_bool_flag(args, "push_tags"):
        return _deny_push(repo_root, cid, "GIT_PUSH_FORCE_WITH_TAGS_DENIED", details={"branch": branch})
    dry_run, repo_h12 = _parse_bool_flag(args, "dry_run"), repo_path_hash12(repo_root.resolve())
    with Win32NamedMutex(get_repo_batch_mutex_name(repo_root), timeout_ms=15000, is_path=False):
        if lock_err := _verify_push_locks(repo_root):
            return _deny_push(repo_root, cid, lock_err)
        ledger_path, key_bytes = _resolve_push_ledger_path(repo_h12), _read_report_key_bytes(ensure_session_grant_hmac_key())
        if cb_err := _acquire_push_slot_or_check(dry_run, repo_h12, ledger_path, key_bytes, cid, remote, branch, force):
            return _deny_push(repo_root, cid, cb_err)
        cmd = ["git", "push", *_build_git_push_flags(args, force), "--", remote, branch]
        rc, timed_out, out_txt, err_txt = exec_in_win32_job(cmd, str(repo_root), git_env, _WIN32_NO_WINDOW if sys.platform == "win32" else 0, 120.0)
        ok = rc == 0 and not timed_out
    det = {"remote": remote, "branch": branch, "dry_run": dry_run, "force": force, "stdout": out_txt[:4000], "stderr": err_txt[:4000], "timed_out": timed_out}
    reason = "ok" if ok else ("git_push_timeout" if timed_out else (err_txt.strip()[:240] or f"git_push_failed:{rc}"))
    return build_signed_mcp_receipt(repo_root, tool_name="nk_git_push", status=("OK" if ok else "ERROR"), conv_id=cid, tier="TIER_B", exit_code=(124 if timed_out else rc), reason=reason, details=det)


def execute_nk_git_push(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    """Valida grant, branch, lock, circuit breaker ed esegue git push confinato sotto mutex."""
    if auth_den := _validate_push_auth(repo_root, cid):
        return auth_den
    for k in _PUSH_BOOL_FLAGS:
        try:
            _parse_bool_flag(args, k)
        except ValueError:
            return _deny_push(repo_root, cid, "GIT_PUSH_INVALID_FLAG", details={"flag": k})
    git_env = _build_git_env()
    remote, branch, rb_err = _validate_remote_and_branch(args, repo_root, git_env)
    if rb_err or not remote or not branch:
        return _deny_push(repo_root, cid, rb_err or "GIT_PUSH_INVALID_OR_DETACHED_BRANCH")
    force = _parse_bool_flag(args, "force")
    if force and _parse_bool_flag(args, "push_tags"):
        return _deny_push(repo_root, cid, "GIT_PUSH_FORCE_WITH_TAGS_DENIED", details={"branch": branch})
    if force and _is_force_protected_branch(branch):
        return _deny_push(repo_root, cid, "GIT_PUSH_FORCE_PROTECTED_BRANCH_DENIED", details={"branch": branch})
    try:
        return _run_locked_git_push(args, repo_root, cid, remote, branch, force, git_env)
    except (OSError, ValueError, TimeoutError) as exc:
        return build_signed_mcp_receipt(repo_root, tool_name="nk_git_push", status="ERROR", conv_id=cid, tier="TIER_B", exit_code=1, reason=f"git_push_error:{exc}")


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
    try:
        ok, code = verify_lane_access(root, norm_lane, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        return f"lane_access_denied:{exc}"
    return None if ok else f"lane_access_denied:{code}"


def _verify_l0_brief_binding(root: Path, conv_id: str, grant_obj: Mapping[str, Any], grant_key_path: Any) -> Optional[str]:
    if not (exp_bid := str(grant_obj.get("l0_brief_id") or "").strip()):
        return "l0_brief_id_missing_in_grant"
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
    gov_lock = root / "nk_tracking" / "governance_lock.json"
    if is_reparse_entry(gov_lock.parent) or is_reparse_entry(gov_lock) or is_reparse_entry(root / "scripts"):
        return "reparse point vietato su governance_lock.json"
    if gov_lock.is_file():
        res = verify_oracle_lock_manifest(gov_lock, root / "scripts")
        if not res.get("passed"):
            return f"governance_lock.json corrotto o non allineato: {res.get('mismatches', ())[:3]}"
    dst_bl, stg_bl = root / "nk_tracking" / "quality_baseline.json", stg_dir / "nk_tracking" / "quality_baseline.json"
    if is_reparse_entry(dst_bl) or is_reparse_entry(stg_bl):
        return "reparse point vietato su quality_baseline.json"
    if dst_bl.exists() or stg_bl.exists():
        try:
            _verify_quality_baseline_ratchet(dst_bl, stg_bl, allow_ratchet_down=False)
        except TwoPhaseCommitError as exc:
            return f"baseline ratchet fallito: {exc}"
    return None
