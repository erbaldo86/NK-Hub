# [ROLE]: Static-gate, pytest/SBFL, and BlindVerifierPanel helpers for scripts/rsi_loop.py.
"""Cohesive leaf CLI helpers for scripts/rsi_loop.py (public exports for cross-pkg hygiene)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import xml.etree.ElementTree as ET

from _internal.nk_common.paths import resolve_staging_dir

PYTEST_PASSED_LINE_RE = re.compile(r"^\s*([^\s]+::[^\s]+)\s+PASSED\b", re.MULTILINE)
PYTEST_FAILED_LINE_RE = re.compile(r"^\s*FAILED\s+([^\s]+::[^\s]+)\b", re.MULTILINE)


def _discover_static_ast_targets(root: Path, lane_id: Optional[str]) -> List[Path]:
    targets: List[Path] = []
    skip_dirs = {"__pycache__", ".staging", ".pytest_cache"}
    if lane_id:
        stg_dir, _ = resolve_staging_dir(root, lane_id=lane_id)
        if stg_dir.is_dir():
            targets.extend(sorted(p for p in stg_dir.rglob("*.py") if "__pycache__" not in p.parts))
        return targets
    for base in (root / "scripts", root / ".agents" / "workflows"):
        if base.is_dir():
            targets.extend(
                sorted(p for p in base.rglob("*.py") if not any(sd in p.parts for sd in skip_dirs))
            )
    return targets


def _scan_single_ast_target(
    pyf: Path, root: Path, checkers: Tuple[Any, Any, Any, Any]
) -> List[Dict[str, Any]]:
    check_max_loc, check_golf, check_dup, validator_cls = checkers
    try:
        code = pyf.read_text(encoding="utf-8-sig")
        rel = pyf.relative_to(root).as_posix()
    except (OSError, UnicodeDecodeError, ValueError):
        return []
    issues: List[Dict[str, Any]] = []
    viols = list(check_max_loc(code, rel))
    viols.extend(check_golf(code, rel))
    viols.extend(check_dup(code, rel))
    for v in viols:
        if v.severity in ("HIGH", "MEDIUM", "CRITICAL"):
            issues.append(
                {
                    "rule_id": v.rule_id,
                    "file_path": v.file_path,
                    "line_number": v.line_number,
                    "severity": v.severity,
                    "message": v.message,
                }
            )
    for sv in validator_cls.check_sast_constructs(code, target_file=rel):
        if sv.severity in ("HIGH", "MEDIUM", "CRITICAL"):
            issues.append(
                {
                    "rule_id": sv.violation_type.value,
                    "file_path": rel,
                    "line_number": sv.line_number,
                    "severity": sv.severity,
                    "message": sv.message,
                }
            )
    return issues


def collect_static_ast_issues(
    root: Path, lane_id: Optional[str]
) -> Tuple[int, List[Dict[str, Any]]]:
    from _internal.ast_guard_validator import (
        check_duplicate_defs,
        check_indent_golfing,
        check_script_max_loc,
    )
    from _internal.ast_guard_validator.validator import ASTGuardValidator

    targets = _discover_static_ast_targets(root, lane_id)
    checkers = (check_script_max_loc, check_indent_golfing, check_duplicate_defs, ASTGuardValidator)
    issues: List[Dict[str, Any]] = []
    for pyf in targets:
        issues.extend(_scan_single_ast_target(pyf, root, checkers))
    return len(targets), issues


def check_locks_component(root: Path, *, strict: bool = False) -> Tuple[bool, List[str]]:
    from _internal.nk_common import oracle_lock as ol

    lock_specs = (
        ("oracle_lock.json", root / "tests", False),
        ("governance_lock.json", root / "scripts", True),
        ("oracle_lock_holdout.json", root / "nk_tracking" / "oracle_holdout", False),
    )
    present = [
        (root / "nk_tracking" / nm, tgt, req_hm)
        for nm, tgt, req_hm in lock_specs
        if (root / "nk_tracking" / nm).is_file()
    ]
    if not present:
        return False, []
    errs: List[str] = []
    if strict and len(present) < len(lock_specs):
        missing = [nm for nm, _t, _h in lock_specs if not (root / "nk_tracking" / nm).is_file()]
        errs.extend(f"lock_missing:{m}" for m in missing)
    for lp, tgt, req_hm in present:
        try:
            res = ol.verify_oracle_lock_manifest(lp, tgt, require_hmac=req_hm)
            if not res.get("passed", False):
                errs.extend(res.get("mismatches", []) or [f"{lp.name}: lock mismatch"])
        except Exception as exc:
            errs.append(f"{lp.name}: {exc}")
    return True, errs


def check_ecosystem_registry(root: Path) -> Tuple[bool, Dict[str, Any]]:
    handoff = root / "scripts" / "nk_session_handoff.py"
    if not handoff.is_file():
        return False, {"error": "nk_session_handoff.py_missing"}
    try:
        proc = subprocess.run(
            [sys.executable, "-B", "-u", str(handoff), "--verify-registry"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=30,
        )
        raw_out = (proc.stdout or "").strip()
        data = json.loads(raw_out) if raw_out.startswith("{") else {}
        ok = proc.returncode == 0 and bool(data.get("passed", False))
        return ok, {
            "status": data.get("status"),
            "issues": data.get("issues", []),
            "rc": proc.returncode,
        }
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return False, {"error": str(exc)}


def _record_adr_and_root_gate(
    root: Path,
    lane_id: Optional[str],
    strict: bool,
    measured: List[str],
    failed: List[str],
    details: Dict[str, Any],
) -> None:
    import adr_engine

    if strict and (not (root / "DECISIONS.md").is_file() or not (root / "scripts").is_dir()):
        measured.append("workspace_root")
        failed.append("workspace_root")
        details["workspace_root"] = {"error": f"invalid_workspace_root: {root}"}
    overlay_ctx = None
    if lane_id:
        stg_dir, clean_lane = resolve_staging_dir(root, lane_id=lane_id)
        if clean_lane:
            overlay_ctx = (root, stg_dir, ())
    adr_viols = adr_engine.evaluate_adr_invariants(root, overlay_ctx=overlay_ctx)
    measured.append("adr_invariants")
    details["adr_invariants"] = {"violations": len(adr_viols), "items": adr_viols[:10]}
    if adr_viols:
        failed.append("adr_invariants")


def evaluate_default_gate_components(
    root: Path,
    *,
    lane_id: Optional[str],
    strict: bool,
    with_ecosystem: bool,
    ast_collector: Callable[[Path, Optional[str]], Tuple[int, List[Dict[str, Any]]]],
    locks_checker: Callable[..., Tuple[bool, List[str]]],
    eco_checker: Callable[[Path], Tuple[bool, Dict[str, Any]]],
) -> Tuple[List[str], List[str], List[str], Dict[str, Any]]:
    measured: List[str] = []
    unmeasured: List[str] = []
    failed: List[str] = []
    details: Dict[str, Any] = {}

    _record_adr_and_root_gate(root, lane_id, strict, measured, failed, details)

    py_cnt, ast_issues = ast_collector(root, lane_id)
    if py_cnt > 0:
        measured.append("ast_guard")
        details["ast_guard"] = {
            "files_checked": py_cnt,
            "violations": len(ast_issues),
            "items": ast_issues[:10],
        }
        if ast_issues:
            failed.append("ast_guard")
    elif strict:
        unmeasured.append("ast_guard")

    locks_present, lock_errs = locks_checker(root, strict=strict)
    if locks_present:
        measured.append("oracle_governance_locks")
        details["oracle_governance_locks"] = {"errors": lock_errs[:10]}
        if lock_errs:
            failed.append("oracle_governance_locks")
    elif strict:
        unmeasured.append("oracle_governance_locks")

    if with_ecosystem:
        eco_ok, eco_det = eco_checker(root)
        measured.append("ecosystem_registry")
        details["ecosystem_registry"] = eco_det
        if not eco_ok:
            failed.append("ecosystem_registry")

    return measured, unmeasured, failed, details


def parse_junit_nodeids(xml_path: Path) -> Tuple[List[str], List[str]]:
    passed: List[str] = []
    failed: List[str] = []
    if not xml_path.is_file():
        return passed, failed
    try:
        root_el = ET.parse(xml_path).getroot()
        for tc in root_el.iter("testcase"):
            cls, nm = tc.get("classname", ""), tc.get("name", "")
            nid = f"{cls.replace('.', '/')}::{nm}" if cls else nm
            if tc.find("failure") is not None or tc.find("error") is not None:
                failed.append(nid)
            elif tc.find("skipped") is None:
                passed.append(nid)
    except ET.ParseError:
        pass
    return passed, failed


def run_pytest_step(
    root: Path, targets: Sequence[str], timeout_s: float
) -> Tuple[bool, str, List[str], List[str]]:
    if not targets:
        return True, "", [], []
    fd, tmp_xml_str = tempfile.mkstemp(prefix="nk_rsi_junit_", suffix=".xml")
    os.close(fd)
    tmp_xml = Path(tmp_xml_str)
    cmd = [
        sys.executable,
        "-B",
        "-u",
        "-m",
        "pytest",
        *targets,
        "-q",
        "--tb=short",
        f"--junitxml={tmp_xml}",
    ]
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=max(5.0, min(timeout_s, 180.0)),
        )
        out = f"{proc.stdout}\n{proc.stderr}".strip()
        xml_passed, xml_failed = parse_junit_nodeids(tmp_xml)
    except subprocess.TimeoutExpired:
        return False, "pytest_timeout", list(targets), []
    finally:
        try:
            tmp_xml.unlink(missing_ok=True)
        except OSError:
            pass
    passed_names = xml_passed or PYTEST_PASSED_LINE_RE.findall(out)
    if proc.returncode == 0:
        return True, "", [], passed_names
    fail_nodeids = xml_failed or PYTEST_FAILED_LINE_RE.findall(out) or list(targets)
    fail_lines = [
        ln.strip()
        for ln in out.splitlines()
        if ln.lstrip().startswith(("FAILED ", "ERROR ", "E   "))
    ]
    raw_sig = "\n".join(fail_lines[:12]) if fail_lines else "\n".join(out.splitlines()[-12:])
    norm_sig = re.sub(r"\bin\s+\d+(?:\.\d+)?s\b", "in <T>s", raw_sig)
    return False, (norm_sig or f"pytest_rc_{proc.returncode}"), fail_nodeids, passed_names


def import_sbfl_runtime() -> Tuple[Any, Any, Any]:
    try:
        from platform_runner import safe_subprocess_run
    except ImportError:
        from scripts.platform_runner import safe_subprocess_run
    from _internal.sbfl_pytest_bridge import PytestRunSummary
    from _internal.sbfl_pytest_bridge.bridge_core import SBFLPytestBridge

    return safe_subprocess_run, SBFLPytestBridge, PytestRunSummary


def normalize_sbfl_nodeid(root: Path, raw_id: str) -> str:
    clean = str(raw_id or "").strip()
    if "::" not in clean:
        return clean
    head, tail = clean.split("::", 1)
    if head.endswith(".py"):
        return clean
    parts = [p for p in head.replace("\\", "/").split("/") if p]
    for idx in range(len(parts), 0, -1):
        mod_rel = "/".join(parts[:idx]) + ".py"
        if (root / mod_rel).is_file():
            cls_segs = "::".join([*parts[idx:], tail])
            return f"{mod_rel}::{cls_segs}"
    return clean


def build_sbfl_run_summary(
    targets: Sequence[str],
    passed_names: Sequence[str],
    summary_cls: Any,
    *,
    failed_names: Sequence[str] = (),
    root: Optional[Path] = None,
) -> Any:
    norm = (
        (lambda s: normalize_sbfl_nodeid(root, s))
        if root is not None
        else (lambda s: str(s or "").strip())
    )
    passed_list = list(dict.fromkeys(norm(n) for n in passed_names if str(n or "").strip()))
    passed_set = set(passed_list)
    fail_src = failed_names if failed_names else targets
    failed_list = list(
        dict.fromkeys(
            nid for t in fail_src if str(t or "").strip() and (nid := norm(t)) not in passed_set
        )
    )
    return summary_cls(
        total_tests=len(passed_list) + len(failed_list),
        passed_count=len(passed_list),
        failed_count=len(failed_list),
        error_count=0,
        exit_code=1,
        duration_sec=0.0,
        failed_test_names=failed_list,
        passed_test_names=passed_list,
    )


def collect_sbfl_coverage_records(
    root: Path,
    targets: Sequence[str],
    lane_id: Optional[str],
    passed_names: Sequence[str],
    timeout_s: float,
    failed_names: Sequence[str] = (),
) -> List[Any]:
    if not targets:
        return []
    safe_subprocess_run, bridge_cls, summary_cls = import_sbfl_runtime()
    try:
        bridge = bridge_cls(cwd=root, lane_id=lane_id)
        summary = build_sbfl_run_summary(
            targets, passed_names, summary_cls, failed_names=failed_names, root=root
        )
        _counts, recs = bridge._collect_run_coverage(
            root, safe_subprocess_run, summary, None, min(30.0, timeout_s)
        )
        return list(recs or ())
    except (OSError, RuntimeError, ValueError, TimeoutError):
        return []


def _check_single_receipt(
    p: Path,
    root: Path,
    state: Dict[str, Any],
    *,
    require_hmac: bool,
    verify_hmac_fn: Callable[..., Optional[str]],
) -> Optional[Dict[str, Any]]:
    hmac_errors: List[str] = state["hmac_errors"]
    try:
        payload = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        hmac_errors.append(f"{p.name}: JSON non valido ({exc})")
        return None
    if not isinstance(payload, dict):
        hmac_errors.append(f"{p.name}: payload JSON non dict")
        return None
    if "reviewer_slot" in payload:
        slot = payload.get("reviewer_slot")
        if slot in state["seen_slots"]:
            hmac_errors.append(f"{p.name}: reviewer_slot duplicato ({slot!r})")
        state["seen_slots"].add(slot)
    if rid := str(payload.get("reviewer_id") or "").strip():
        if rid in state["seen_ids"]:
            hmac_errors.append(f"{p.name}: reviewer_id duplicato ({rid!r})")
        state["seen_ids"].add(rid)
    if rsha := str(payload.get("staging_manifest_sha256") or "").strip().lower():
        state["seen_shas"].add(rsha)
    else:
        state["missing_sha_cnt"] += 1
    if (
        err := verify_hmac_fn(
            "blind_panel", payload, root, from_file=True, require_hmac=require_hmac
        )
    ) is not None:
        hmac_errors.append(f"{p.name}: {err}")
    return payload


def _validate_receipt_manifest_shas(
    exp_sha: str, seen_shas: set[str], missing_sha_cnt: int, hmac_errors: List[str]
) -> None:
    if exp_sha and (not seen_shas or seen_shas != {exp_sha} or missing_sha_cnt > 0):
        found_shas = sorted(seen_shas)
        hmac_errors.append(
            f"staging_manifest_sha256 mismatch (atteso {exp_sha}, "
            f"trovati {found_shas}, assenti={missing_sha_cnt})"
        )
    elif seen_shas and missing_sha_cnt > 0:
        hmac_errors.append(f"staging_manifest_sha256 assente in {missing_sha_cnt} ricevute")
    elif len(seen_shas) > 1:
        hmac_errors.append(f"staging_manifest_sha256 incoerente tra ricevute: {sorted(seen_shas)}")


def validate_panel_receipts(
    root: Path,
    receipt_paths: Sequence[str],
    *,
    require_hmac: bool,
    expected_staging_manifest_sha256: Optional[str],
) -> Tuple[List[Dict[str, Any]], List[str]]:
    from _internal.rsi_convergence_engine.profiles import verify_external_report_hmac

    verdicts: List[Dict[str, Any]] = []
    state: Dict[str, Any] = {
        "hmac_errors": [],
        "seen_slots": set(),
        "seen_ids": set(),
        "seen_shas": set(),
        "missing_sha_cnt": 0,
    }
    seen_paths: set[str] = set()
    for rp in receipt_paths:
        p = Path(rp).resolve()
        pk = os.path.normcase(str(p))
        if pk in seen_paths:
            state["hmac_errors"].append(f"{p.name}: ricevuta duplicata nel panel")
            continue
        seen_paths.add(pk)
        payload = _check_single_receipt(
            p,
            root,
            state,
            require_hmac=require_hmac,
            verify_hmac_fn=verify_external_report_hmac,
        )
        if payload is not None:
            verdicts.append(payload)
    exp_sha = str(expected_staging_manifest_sha256 or "").strip().lower()
    _validate_receipt_manifest_shas(
        exp_sha, state["seen_shas"], state["missing_sha_cnt"], state["hmac_errors"]
    )
    return verdicts, state["hmac_errors"]


__all__ = [
    "PYTEST_FAILED_LINE_RE",
    "PYTEST_PASSED_LINE_RE",
    "build_sbfl_run_summary",
    "check_ecosystem_registry",
    "check_locks_component",
    "collect_sbfl_coverage_records",
    "collect_static_ast_issues",
    "evaluate_default_gate_components",
    "import_sbfl_runtime",
    "normalize_sbfl_nodeid",
    "parse_junit_nodeids",
    "run_pytest_step",
    "validate_panel_receipts",
]
