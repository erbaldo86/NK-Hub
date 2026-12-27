# [ROLE]: Static-gate, pytest/SBFL, and BlindVerifierPanel helpers for scripts/rsi_loop.py.
"""Cohesive leaf CLI helpers for scripts/rsi_loop.py (public exports for cross-pkg hygiene)."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import pickle
import re
import stat
import subprocess
import sys
import tempfile
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from xml.parsers import expat

from _internal.nk_common.paths import resolve_staging_dir

PYTEST_PASSED_LINE_RE = re.compile(r"^\s*([^\s]+::[^\s]+)\s+PASSED\b", re.MULTILINE)
PYTEST_FAILED_LINE_RE = re.compile(r"^\s*FAILED\s+([^\s]+::[^\s]+)\b", re.MULTILINE)


def _discover_static_ast_targets(root: Path, lane_id: Optional[str]) -> List[Path]:
    targets: List[Path] = []
    skip_dirs = {"__pycache__", ".staging", ".pytest_cache"}
    if lane_id:
        stg_dir, _ = resolve_staging_dir(root, lane_id=lane_id)
        if stg_dir.is_dir():
            for p in sorted(stg_dir.rglob("*.py")):
                rel_parts = p.relative_to(stg_dir).parts
                if "__pycache__" not in p.parts and (
                    not rel_parts or rel_parts[0].lower() != "tests"
                ):
                    targets.append(p)
        return targets
    for base in (root / "scripts", root / ".agents" / "workflows"):
        if base.is_dir():
            rels = ((p, p.relative_to(base).parts) for p in base.rglob("*.py"))
            targets.extend(sorted(p for p, rp in rels if skip_dirs.isdisjoint(rp)))
    return targets


def _discover_code_shape_targets(root: Path, lane_id: Optional[str]) -> Tuple[List[Path], Path]:
    skip_dirs = {"__pycache__", ".staging", ".pytest_cache"}
    targets: List[Path] = []
    if lane_id:
        stg_dir, _ = resolve_staging_dir(root, lane_id=lane_id)
        if stg_dir.is_dir():
            for p in sorted(stg_dir.rglob("*.py")):
                rel_parts = p.relative_to(stg_dir).parts
                if (
                    "__pycache__" not in rel_parts
                    and rel_parts
                    and rel_parts[0].lower() in ("scripts", "tests")
                ):
                    targets.append(p)
        return targets, stg_dir
    for base in (root / "scripts", root / "tests"):
        if base.is_dir():
            rels = ((p, p.relative_to(base).parts) for p in base.rglob("*.py"))
            targets.extend(sorted(p for p, rp in rels if skip_dirs.isdisjoint(rp)))
    return targets, root


def _eval_code_shape_chunk(
    payload: Tuple[str, Dict[str, Any], List[Tuple[str, bytes]]],
) -> List[Dict[str, Any]]:
    scripts_dir, pol, batch = payload
    if scripts_dir and scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from _internal.nk_common import code_shape as cs

    reports: List[Dict[str, Any]] = []
    for rel, raw_b in batch:
        try:
            raw_src = raw_b.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            reports.append({"error_rel": rel, "error_msg": str(exc)})
            continue
        rep = cs.evaluate_file_shape(rel, raw_src, policy=pol, profile="control-plane")
        rep["bytes"] = len(raw_b)
        reports.append(rep)
    return reports


_POOL_FALLBACK_ERRORS = (
    OSError,
    PermissionError,
    RuntimeError,
    ValueError,
    EOFError,
    ImportError,
    ModuleNotFoundError,
    AttributeError,
    pickle.PickleError,
)


def _run_code_shape_reports(
    root: Path, payloads: List[Tuple[str, bytes]], pol: Dict[str, Any]
) -> List[Dict[str, Any]]:
    _ = root
    scripts_dir = str(Path(__file__).resolve().parents[2])
    if len(payloads) >= 64:
        workers = min(6, max(2, os.cpu_count() or 2))
        chunks = [payloads[idx::workers] for idx in range(workers)]
        tasks = [(scripts_dir, pol, chunk) for chunk in chunks if chunk]
        try:
            with ProcessPoolExecutor(max_workers=len(tasks)) as pool:
                return [item for part in pool.map(_eval_code_shape_chunk, tasks) for item in part]
        except _POOL_FALLBACK_ERRORS:
            pass
    return _eval_code_shape_chunk((scripts_dir, pol, payloads))


def _partition_code_shape_reports(
    raw_reports: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[Tuple[str, str, str], int], List[Dict[str, Any]]]:
    reports: List[Dict[str, Any]] = []
    lmap: Dict[Tuple[str, str, str], int] = {}
    issues: List[Dict[str, Any]] = []
    for rep in raw_reports:
        if "error_rel" in rep:
            issues.append(
                {
                    "rule_id": "CS-UTF8-DECODE",
                    "file_path": str(rep["error_rel"]),
                    "line_number": 1,
                    "severity": "HIGH",
                    "message": str(rep["error_msg"]),
                }
            )
            continue
        rel = str(rep["file_path"])
        reports.append(rep)
        for v in rep["violations"]:
            rid, ln = str(v["rule_id"]), int(v.get("line_number") or 1)
            sym = str(v.get("symbol_name") or "")
            lmap.setdefault((rel, rid, sym), ln)
            lmap.setdefault((rel, rid, ""), ln)
    return reports, lmap, issues


def _is_safe_cs_target(pyf: Path, rel_base: Path, reparse_fn: Any) -> bool:
    try:
        base_res = rel_base.resolve()
        rel_parts = pyf.relative_to(rel_base).parts
    except (OSError, ValueError):
        return False
    cur = rel_base
    for part in rel_parts:
        cur = cur / part
        if reparse_fn(cur):
            return False
    try:
        return pyf.resolve().is_relative_to(base_res)
    except (OSError, ValueError):
        return False


def _collect_code_shape_issues(
    root: Path, cs_targets: Sequence[Path], rel_base: Path
) -> List[Dict[str, Any]]:
    if not cs_targets:
        return []
    from _internal.nk_common import code_shape as cs
    from _internal.nk_common.io import is_reparse_entry, read_json_safe

    bp = root / "nk_tracking" / "arch_baseline.json"
    base = read_json_safe(bp, require_dict=True, reparse_check=is_reparse_entry) or {}
    pol = cs.load_code_shape_policy(workspace_root=root)
    payloads: List[Tuple[str, bytes]] = []
    for pyf in cs_targets:
        if not _is_safe_cs_target(pyf, rel_base, is_reparse_entry):
            continue
        try:
            payloads.append((pyf.relative_to(rel_base).as_posix(), pyf.read_bytes()))
        except (OSError, ValueError):
            continue
    reports, lmap, issues = _partition_code_shape_reports(
        _run_code_shape_reports(root, payloads, pol)
    )
    for r in cs.evaluate_baseline_ratchet(reports, base, policy=pol)["regressions"]:
        fp, rid = str(r["file_path"]), str(r["rule_id"])
        sym = str(r.get("symbol_name") or "")
        ln = int(r.get("line_number") or 0) or lmap.get((fp, rid, sym), lmap.get((fp, rid, ""), 1))
        issues.append(
            {
                "rule_id": rid,
                "file_path": fp,
                "line_number": ln,
                "severity": "HIGH",
                "message": str(r["message"]),
            }
        )
    return issues


def _scan_single_ast_target(
    pyf: Path,
    root: Path,
    checkers: Tuple[Any, Any, Any, Any],
    *,
    skip_loc_and_golf: bool = False,
) -> List[Dict[str, Any]]:
    check_max_loc, check_golf, check_dup, validator_cls = checkers
    try:
        code = pyf.read_text(encoding="utf-8-sig")
        rel = pyf.relative_to(root).as_posix()
    except (OSError, UnicodeDecodeError, ValueError):
        return []
    issues: List[Dict[str, Any]] = []
    viols = [] if skip_loc_and_golf else [*check_max_loc(code, rel), *check_golf(code, rel)]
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
    cs_targets, rel_base = _discover_code_shape_targets(root, lane_id)
    cs_set = set(cs_targets)
    checkers = (check_script_max_loc, check_indent_golfing, check_duplicate_defs, ASTGuardValidator)
    raw_issues: List[Dict[str, Any]] = []
    for pyf in targets:
        raw_issues.extend(
            _scan_single_ast_target(pyf, root, checkers, skip_loc_and_golf=(pyf in cs_set))
        )
    raw_issues.extend(_collect_code_shape_issues(root, cs_targets, rel_base))
    seen: set[Tuple[str, str, int]] = set()
    issues: List[Dict[str, Any]] = []
    for item in raw_issues:
        key = (str(item["rule_id"]), str(item["file_path"]), int(item["line_number"] or 0))
        if key not in seen:
            seen.add(key)
            issues.append(item)
    return len({*targets, *cs_targets}), issues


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


_MAX_JUNIT_XML_BYTES = 10 * 1024 * 1024


def _strip_cdata(raw_xml: bytes) -> bytes:
    out: List[bytes] = []
    pos = 0
    while (st := raw_xml.find(b"<![CDATA[", pos)) != -1:
        if (en := raw_xml.find(b"]]>", st + 9)) == -1:
            break
        out.append(raw_xml[pos:st])
        pos = en + 3
    out.append(raw_xml[pos:])
    return b"".join(out)


def _reject_xml_declaration(*_args: Any, **_kwargs: Any) -> int:
    raise ValueError("unsafe_xml_declaration")


def _has_unsafe_xml_decl(raw_xml: bytes) -> bool:
    upper = _strip_cdata(raw_xml).upper()
    return b"<!DOCTYPE" in upper or b"<!ENTITY" in upper


class _JUnitNodeCollector:
    def __init__(self) -> None:
        self.passed: List[str] = []
        self.failed: List[str] = []
        self._active: Optional[List[Any]] = None

    def _record_child(self, name: str) -> None:
        if self._active is None:
            return
        if name in ("failure", "error"):
            self._active[1] = "failed"
        elif name == "skipped" and self._active[1] is None:
            self._active[1] = "skipped"

    def start(self, name: str, attrs: Dict[str, str]) -> None:
        if self._active is not None:
            if self._active[2] == 0:
                self._record_child(name)
            self._active[2] += 1
            return
        if name == "testcase":
            cls, nm = attrs.get("classname", ""), attrs.get("name", "")
            nid = f"{cls.replace('.', '/')}::{nm}" if cls else nm
            self._active = [nid, None, 0]

    def end(self, name: str) -> None:
        if self._active is None:
            return
        if self._active[2] > 0:
            self._active[2] -= 1
            return
        if name == "testcase":
            nid, status, _ = self._active
            self._active = None
            if status == "failed":
                self.failed.append(nid)
            elif status is None:
                self.passed.append(nid)


def _parse_junit_bytes(raw_xml: bytes) -> Tuple[List[str], List[str]]:
    if _has_unsafe_xml_decl(raw_xml):
        return [], []
    collector = _JUnitNodeCollector()
    parser = expat.ParserCreate()
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartDoctypeDeclHandler = _reject_xml_declaration
    parser.EntityDeclHandler = _reject_xml_declaration
    parser.ExternalEntityRefHandler = _reject_xml_declaration
    parser.UnparsedEntityDeclHandler = _reject_xml_declaration
    parser.NotationDeclHandler = _reject_xml_declaration
    parser.StartElementHandler = collector.start
    parser.EndElementHandler = collector.end
    parser.Parse(raw_xml, True)
    return collector.passed, collector.failed


def parse_junit_nodeids(xml_path: Path) -> Tuple[List[str], List[str]]:
    try:
        if not xml_path.is_file():
            return [], []
        st = os.lstat(xml_path)
        if (
            not stat.S_ISREG(st.st_mode)
            or (getattr(st, "st_file_attributes", 0) & 0x400)
            or st.st_size > _MAX_JUNIT_XML_BYTES
        ):
            return [], []
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(xml_path, flags), "rb") as fh:
            fst = os.fstat(fh.fileno())
            raw_xml = (
                b""
                if not stat.S_ISREG(fst.st_mode) or fst.st_size > _MAX_JUNIT_XML_BYTES
                else fh.read(_MAX_JUNIT_XML_BYTES + 1)
            )
        if not raw_xml or len(raw_xml) > _MAX_JUNIT_XML_BYTES:
            return [], []
        return _parse_junit_bytes(raw_xml)
    except (expat.ExpatError, ValueError, OSError):
        return [], []


def run_pytest_step(
    root: Path, targets: Sequence[str], timeout_s: float
) -> Tuple[bool, str, List[str], List[str]]:
    if not targets:
        return True, "", [], []
    fd, tmp_xml_str = tempfile.mkstemp(prefix="nk_rsi_junit_", suffix=".xml")
    os.close(fd)
    tmp_xml = Path(tmp_xml_str)
    cmd = [sys.executable, "-B", "-u", "-m", "pytest", *targets, "-q", "--tb=short"]
    cmd.append(f"--junitxml={tmp_xml}")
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
