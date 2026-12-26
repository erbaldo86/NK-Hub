# -*- coding: utf-8 -*-
# [ROLE]: Layer-2 Clean-Room Blind Verifier Panel and AST monkeypatch_density analyzer.
"""
Layer-2 Clean-Room Blind Verifier Panel e analizzatore AST monkeypatch_density ([RULE-HYBRID-CERT]).
"""

from __future__ import annotations

import ast
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.command_ledger import (
    resolve_report_signing_hmac_key_path,
    sign_report_payload,
)
from _internal.nk_common.io import (  # noqa: F401
    atomic_write_json,
    compute_staging_manifest_sha256,
    is_lane_container_entry,
    is_reparse_entry,
)
from _internal.nk_common.paths import resolve_staging_dir  # noqa: F401
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest  # noqa: F401
from _internal.rsi_convergence_engine.profiles import verify_external_report_hmac

from _internal.rsi_convergence_engine.blind_panel_diff import (  # noqa: F401
    _CLOSING_PASSIVE_RE,
    _GIT_REF_RE,
    _INJECTION_TAG_RE,
    _OPEN_PASSIVE_RE,
    _cap_diff_with_hash,
    _collect_staging_diff_targets,
    _escape_passive_match,
    _git_diff_snapshot,
    _parse_changed_files_arg,
    _resolve_panel_staging_sha,
    _resolve_prepare_diff_and_files,
    _resolve_prepare_intake_spec,
    _run_git_diff,
    _staging_diff_snapshot,
    _strip_untrusted_tags,
    _unified_diff_single_rel,
    build_blind_verifier_prompt,
    build_diff_snapshot_for_panel,
    sanitize_intake_promises,
    sanitize_passive_diff_data,
)

_READ_CALLS = frozenset({"read_text", "read_bytes"})
_SOURCE_EXT_TOKENS = (".py", ".md", ".json", ".yml", ".yaml")
_MUTATOR_ATTRS = frozenset(
    {"setattr", "delattr", "setenv", "delenv", "setitem", "delitem", "chdir", "syspath_prepend"}
)
_MOCK_CALL_NAMES = frozenset({"MagicMock", "Mock", "AsyncMock", "patch", "MonkeyPatch"})


def _is_valid_confidence(raw: Mapping[str, Any]) -> bool:
    if "confidence" not in raw:
        return True
    conf = raw.get("confidence")
    if isinstance(conf, bool) or not isinstance(conf, (int, float)):
        return False
    fval = float(conf)
    return math.isfinite(fval) and 0.0 <= fval <= 1.0


def _validate_single_reviewer_verdict(
    idx: int, raw: Any
) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    if not isinstance(raw, Mapping):
        return f"Reviewer #{idx}: payload non dict.", []
    verdict = str(raw.get("verdict", "")).strip().upper()
    if verdict not in ("PASS", "FAIL"):
        return f"Reviewer #{idx}: verdict non valido ({verdict!r}).", []
    b_cnt = raw.get("blocking_count")
    if not isinstance(b_cnt, int) or isinstance(b_cnt, bool) or b_cnt < 0:
        return f"Reviewer #{idx}: blocking_count non valido ({b_cnt!r}).", []
    if not _is_valid_confidence(raw):
        return f"Reviewer #{idx}: confidence non valida ({raw.get('confidence')!r}).", []
    findings = raw.get("findings")
    if not isinstance(findings, list):
        return f"Reviewer #{idx}: findings deve essere una lista.", []
    for f in findings:
        if not isinstance(f, Mapping):
            return f"Reviewer #{idx}: finding non valido (atteso dict).", []
    blocking: List[Dict[str, Any]] = [
        dict(f) for f in findings if str(f.get("severity", "")).strip().upper() == "BLOCKING"
    ]
    if verdict == "FAIL" or b_cnt > 0 or blocking:
        detail_msg = f"Reviewer #{idx} ha emesso {verdict} (blocking_count={b_cnt})."
        return detail_msg, blocking
    return None, []


def aggregate_panel_verdicts(
    verdicts: Sequence[Mapping[str, Any]], *, min_quorum: int = 2
) -> Dict[str, Any]:
    """Aggrega i verdetti dei revisori in fail-closed:
    richiede quorum >= min_quorum e zero blocchi.
    """
    if min_quorum < 1:
        raise ValueError(f"min_quorum deve essere >= 1, ricevuto {min_quorum!r}.")
    reasons: List[str] = []
    blocking_findings: List[Dict[str, Any]] = []
    reviewers_count = len(verdicts)
    quorum_met = reviewers_count >= min_quorum
    if not quorum_met:
        reasons.append(f"Quorum insufficiente: {reviewers_count} < {min_quorum}.")
    for idx, item in enumerate(verdicts, start=1):
        reason, item_blocks = _validate_single_reviewer_verdict(idx, item)
        if reason is not None:
            reasons.append(reason)
        blocking_findings.extend(item_blocks)
    panel_passed = quorum_met and not reasons and not blocking_findings
    return {
        "panel_verdict": "PASS" if panel_passed else "FAIL",
        "quorum_met": quorum_met,
        "reviewers_count": reviewers_count,
        "min_quorum": min_quorum,
        "blocking_findings": blocking_findings,
        "reasons": reasons,
    }


def _func_reads_source_literal(fn_node: ast.AST) -> bool:
    has_source_read = False
    has_in_assert = False
    for node in ast.walk(fn_node):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _READ_CALLS
        ):
            call_src = ast.unparse(node.func.value)
            if any(ext in call_src for ext in _SOURCE_EXT_TOKENS):
                has_source_read = True
        elif isinstance(node, ast.Assert):
            for sub in ast.walk(node.test):
                if isinstance(sub, ast.Compare) and any(
                    isinstance(op, (ast.In, ast.NotIn)) for op in sub.ops
                ):
                    has_in_assert = True
    return has_source_read and has_in_assert


def _fallback_direct_patch_ops(fn_node: ast.AST) -> int:
    total = 0
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and (
                fn.id in _MOCK_CALL_NAMES or fn.id in ("setattr", "delattr")
            ):
                total += 1
            elif isinstance(fn, ast.Attribute) and (
                fn.attr in _MUTATOR_ATTRS or fn.attr in _MOCK_CALL_NAMES
            ):
                total += 1
            elif (
                isinstance(fn, ast.Attribute)
                and fn.attr == "context"
                and (
                    (isinstance(fn.value, ast.Name) and fn.value.id == "MonkeyPatch")
                    or (isinstance(fn.value, ast.Attribute) and fn.value.attr == "MonkeyPatch")
                )
            ):
                total += 1
            elif (
                isinstance(fn, ast.Attribute)
                and fn.attr in ("object", "dict", "multiple", "stopall")
                and (
                    (isinstance(fn.value, ast.Name) and fn.value.id == "patch")
                    or (isinstance(fn.value, ast.Attribute) and fn.value.attr == "patch")
                )
            ):
                total += 1
        elif isinstance(node, (ast.Assign, ast.Delete)):
            for tgt in node.targets:
                if (
                    isinstance(tgt, ast.Subscript)
                    and isinstance(tgt.value, ast.Attribute)
                    and isinstance(tgt.value.value, ast.Name)
                    and (
                        (tgt.value.value.id == "os" and tgt.value.attr == "environ")
                        or (tgt.value.value.id == "sys" and tgt.value.attr == "modules")
                    )
                ):
                    total += 1
    return total


def _fallback_count_tree_patch_ops(tree: ast.AST) -> Tuple[int, int]:
    helpers = {
        n.name: _fallback_direct_patch_ops(n)
        for n in getattr(tree, "body", ())
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("_")
    }
    tests_cnt, mock_refs = 0, 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
            "test_"
        ):
            tests_cnt += 1
            mock_refs += _fallback_direct_patch_ops(node)
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Name)
                    and sub.func.id in helpers
                ):
                    mock_refs += helpers[sub.func.id]
    return tests_cnt, mock_refs


def _count_tree_patch_ops(tree: ast.AST) -> Tuple[int, int]:
    try:
        from _internal.ast_guard_validator.anti_goodhart_rules import count_transitive_patch_ops

        res = count_transitive_patch_ops(tree)
        return int(res["test_count"]), int(res["total_mock_refs"])
    except ImportError:
        return _fallback_count_tree_patch_ops(tree)


def _inspect_test_file_ast(py_file: Path) -> Tuple[int, int, int]:
    tree = ast.parse(py_file.read_text(encoding="utf-8-sig"), filename=str(py_file))
    tests_cnt, mock_refs = _count_tree_patch_ops(tree)
    grep_tests = sum(
        1
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
        and _func_reads_source_literal(node)
    )
    return tests_cnt, mock_refs, grep_tests


def measure_monkeypatch_density_for_files(files: Sequence[Path]) -> Dict[str, Any]:
    """Misura monkeypatch_density e source_grep_tests su una sequenza overlay di file test_*.py
    (error-safe).
    """
    unique_files: List[Path] = []
    seen: Set[str] = set()
    for raw_f in sorted((Path(f) for f in files), key=lambda p: p.as_posix()):
        if "__pycache__" in raw_f.parts or not raw_f.is_file():
            continue
        key = raw_f.as_posix()
        if key not in seen:
            seen.add(key)
            unique_files.append(raw_f)
    total_tests, mock_refs, source_grep_tests, files_scanned = 0, 0, 0, 0
    for py_file in unique_files:
        try:
            t_cnt, m_cnt, g_cnt = _inspect_test_file_ast(py_file)
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        files_scanned += 1
        total_tests += t_cnt
        mock_refs += m_cnt
        source_grep_tests += g_cnt
    density = round(mock_refs / total_tests, 4) if total_tests > 0 else 0.0
    return {
        "total_tests": total_tests,
        "mock_refs": mock_refs,
        "monkeypatch_density": density,
        "source_grep_tests": source_grep_tests,
        "files_scanned": files_scanned,
    }


def measure_monkeypatch_density(test_root: Path) -> Dict[str, Any]:
    """Misura densita di mocking per test e anti-pattern source-grep via AST sui file test_*.py."""
    root_p = Path(test_root)
    if not root_p.is_dir():
        return {
            "total_tests": 0,
            "mock_refs": 0,
            "monkeypatch_density": 0.0,
            "source_grep_tests": 0,
            "files_scanned": 0,
        }
    return measure_monkeypatch_density_for_files(sorted(root_p.rglob("test_*.py")))


def _load_blind_panel_payload(
    blind_panel_report: Any,
    *,
    repo_root: Optional[Union[str, Path]] = None,
    require_hmac: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    from_file = isinstance(blind_panel_report, (str, Path))
    raw_obj: Any = blind_panel_report
    if from_file:
        rep_p = Path(blind_panel_report)
        if is_reparse_entry(rep_p) or not rep_p.is_file():
            return None, {
                "passed": False,
                "skipped": False,
                "panel_verdict": "FAIL",
                "high_findings": 1,
                "violations": [f"Blind panel report non trovato o reparse: {rep_p}"],
            }
        try:
            raw_obj = json.loads(rep_p.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return None, {
                "passed": False,
                "skipped": False,
                "panel_verdict": "FAIL",
                "high_findings": 1,
                "violations": [f"Blind panel report JSON invalido: {exc}"],
            }
    if not isinstance(raw_obj, Mapping):
        return None, {
            "passed": False,
            "skipped": False,
            "panel_verdict": "FAIL",
            "high_findings": 1,
            "violations": ["Blind panel report non valido: atteso dizionario JSON."],
        }
    payload = dict(raw_obj)
    if hmac_err := verify_external_report_hmac(
        "blind_panel", payload, repo_root, from_file=from_file, require_hmac=require_hmac
    ):
        return None, {
            "passed": False,
            "skipped": False,
            "panel_verdict": "FAIL",
            "high_findings": 1,
            "violations": [hmac_err],
        }
    return payload, None


def _check_blind_panel_sha(
    payload: Dict[str, Any],
    expected_sha: Optional[str],
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Verifica lo SHA-256 del manifest staging nel report Blind Panel."""
    exp_sha = str(expected_sha or "").strip().lower()
    sig_obj = (
        payload.get("report_signature")
        if isinstance(payload.get("report_signature"), Mapping)
        else {}
    )
    got_sha = (
        str(payload.get("staging_manifest_sha256") or sig_obj.get("staging_manifest_sha256") or "")
        .strip()
        .lower()
    )
    if exp_sha and got_sha != exp_sha:
        return got_sha, {
            "passed": False,
            "skipped": False,
            "panel_verdict": "FAIL",
            "blind_panel_status": "FAIL",
            "blind_panel_verified": False,
            "high_findings": 1,
            "violations": [
                f"Blind panel staging_manifest_sha256 mismatch "
                f"(atteso {exp_sha}, trovato {got_sha or 'MISSING'})."
            ],
        }
    return got_sha, None


def _eval_blind_panel_quorum(payload: Dict[str, Any]) -> Tuple[bool, str, Any, Any]:
    """Valuta verdict, status e quorum minimo del Blind Verifier Panel."""
    p_verdict = str(payload.get("panel_verdict", "")).strip().upper()
    status_up = str(payload.get("status", "PASS")).strip().upper()
    r_cnt, min_q = payload.get("reviewers_count"), payload.get("min_quorum")
    counts_ok = (
        isinstance(r_cnt, int)
        and not isinstance(r_cnt, bool)
        and isinstance(min_q, int)
        and not isinstance(min_q, bool)
        and min_q >= 1
        and r_cnt >= min_q
    )
    ok = (
        status_up == "PASS"
        and payload.get("passed") is True
        and p_verdict == "PASS"
        and payload.get("quorum_met") is True
        and counts_ok
        and not payload.get("blocking_findings")
        and not payload.get("reasons")
    )
    return ok, p_verdict, r_cnt, min_q


def audit_blind_panel_report_payload(
    blind_panel_report: Optional[Any],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    require_hmac: bool = False,
    expected_staging_manifest_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """Audita in modo fail-closed un report Blind Verifier Panel firmato 'blind_panel'."""
    if blind_panel_report is None:
        return {
            "passed": True,
            "skipped": True,
            "blind_panel_status": "UNVERIFIED",
            "blind_panel_verified": False,
            "high_findings": 0,
            "violations": [],
        }
    payload, early = _load_blind_panel_payload(
        blind_panel_report, repo_root=repo_root, require_hmac=require_hmac
    )
    if early is not None or payload is None:
        res = early or {
            "passed": False,
            "skipped": False,
            "panel_verdict": "FAIL",
            "high_findings": 1,
            "violations": ["Blind panel report assente."],
        }
        return {**res, "blind_panel_status": "FAIL", "blind_panel_verified": False}
    if payload.get("dry_run") is True or payload.get("is_dry_run") is True:
        return {
            "passed": False,
            "skipped": False,
            "panel_verdict": "FAIL",
            "blind_panel_status": "FAIL",
            "blind_panel_verified": False,
            "high_findings": 1,
            "violations": ["Blind panel report dry-run rifiutato."],
        }
    got_sha, sha_err = _check_blind_panel_sha(payload, expected_staging_manifest_sha256)
    if sha_err is not None:
        return sha_err
    ok, p_verdict, r_cnt, min_q = _eval_blind_panel_quorum(payload)
    if ok:
        return {
            "passed": True,
            "skipped": False,
            "panel_verdict": "PASS",
            "blind_panel_status": "VERIFIED",
            "blind_panel_verified": True,
            "staging_manifest_sha256": got_sha,
            "reviewers_count": r_cnt,
            "min_quorum": min_q,
            "high_findings": 0,
            "violations": [],
        }
    reasons = [str(r) for r in (payload.get("reasons") or [])] or [
        f"Blind panel gate fallito: panel_verdict={p_verdict or 'MISSING'}."
    ]
    return {
        "passed": False,
        "skipped": False,
        "panel_verdict": "FAIL",
        "blind_panel_status": "FAIL",
        "blind_panel_verified": False,
        "high_findings": 1,
        "violations": reasons,
    }


def run_blind_panel_prepare_cli(
    *,
    diff_file: Optional[Union[str, Path]] = None,
    spec_summary: str = "",
    changed_files: Union[str, Sequence[str]] = (),
    reviewers: int = 2,
    min_quorum: int = 2,
    workspace_root: Optional[Union[str, Path]] = None,
    lane_id: Optional[str] = None,
    staging_manifest_sha256: Optional[str] = None,
    intake_spec: Optional[Any] = None,
    auto_diff: bool = False,
    git_base_ref: Optional[str] = None,
    max_diff_bytes: int = 512_000,
) -> Dict[str, Any]:
    """
    Prepara i prompt isolati Clean-Room per il Blind Verifier Panel legando staging_manifest_sha256
    e diff.
    """
    if min_quorum < 1 or reviewers < min_quorum:
        raise ValueError(
            f"Parametri panel non validi: reviewers={reviewers}, min_quorum={min_quorum}."
        )
    diff_text, files_list, diff_meta = _resolve_prepare_diff_and_files(
        diff_file,
        changed_files,
        workspace_root,
        lane_id,
        auto_diff,
        git_base_ref,
        max_diff_bytes,
    )
    resolved_spec = _resolve_prepare_intake_spec(intake_spec)
    stg_sha = _resolve_panel_staging_sha(workspace_root, lane_id, staging_manifest_sha256)
    prompts = [
        {
            "reviewer_slot": slot,
            "prompt": build_blind_verifier_prompt(
                diff_text, spec_summary, files_list, reviewer_slot=slot, intake_spec=resolved_spec
            ),
        }
        for slot in range(1, reviewers + 1)
    ]
    return {
        "status": "PREPARED",
        "passed": True,
        "reviewers": reviewers,
        "min_quorum": min_quorum,
        "changed_files": files_list,
        "staging_manifest_sha256": stg_sha,
        "diff_sha256": diff_meta["diff_sha256"],
        "diff_bytes": diff_meta["total_bytes"],
        "diff_truncated": diff_meta["truncated"],
        "diff_source": diff_meta["source"],
        "prompts": prompts,
    }


def _load_verdicts_input(
    verdicts_source: Union[str, Path, Sequence[Mapping[str, Any]]],
) -> Sequence[Mapping[str, Any]]:
    raw_data: Any = verdicts_source
    if isinstance(verdicts_source, Path):
        if is_reparse_entry(verdicts_source) or not verdicts_source.is_file():
            raise ValueError(f"File verdicts non trovato o reparse: {verdicts_source}")
        raw_data = json.loads(verdicts_source.read_text(encoding="utf-8-sig"))
    elif isinstance(verdicts_source, str):
        clean = verdicts_source.strip()
        if clean.startswith("[") or clean.startswith("{"):
            raw_data = json.loads(clean)
        else:
            vp = Path(clean)
            if is_reparse_entry(vp) or not vp.is_file():
                raise ValueError(f"File verdicts non trovato o reparse: {vp}")
            raw_data = json.loads(vp.read_text(encoding="utf-8-sig"))
    if isinstance(raw_data, Mapping) and "verdicts" in raw_data:
        raw_data = raw_data["verdicts"]
    if not isinstance(raw_data, list):
        raise ValueError("Verdicts Blind Verifier Panel attesi come lista JSON.")
    return raw_data


def _resolve_panel_out_path(out_report: Optional[Union[str, Path]]) -> Optional[Path]:
    if out_report is None or not str(out_report).strip():
        return None
    out_p = Path(str(out_report).strip())
    if (
        ".." in out_p.as_posix().split("/")
        or is_reparse_entry(out_p)
        or any(is_reparse_entry(a) for a in out_p.parents)
    ):
        raise ValueError(f"Percorso --out-panel-report non sicuro: {out_p}")
    return out_p.resolve()


def _sign_and_write_panel_report(
    report: Dict[str, Any],
    *,
    out_report: Optional[Union[str, Path]],
    workspace_root: Optional[Union[str, Path]],
    lane_id: Optional[str],
    require_hmac: bool,
    staging_manifest_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    ws_root = Path(workspace_root).resolve() if workspace_root is not None else Path.cwd().resolve()
    stg_sha = _resolve_panel_staging_sha(ws_root, lane_id, staging_manifest_sha256)
    report["staging_manifest_sha256"] = stg_sha
    out_p = _resolve_panel_out_path(out_report)
    if out_p is not None:
        report["report_file"] = str(out_p)
    try:
        key_exists = resolve_report_signing_hmac_key_path().is_file()
    except (OSError, ValueError):
        key_exists = False
    if key_exists or require_hmac:
        report = sign_report_payload("blind_panel", report, ws_root, stg_sha)
    if out_p is not None:
        out_p.parent.mkdir(parents=True, exist_ok=True)
        ok, err = atomic_write_json(
            out_p, report, sort_keys=False, indent=2, reparse_check=is_reparse_entry
        )
        if not ok:
            raise OSError(err or f"Impossibile scrivere {out_p}")
    return report


def run_blind_panel_aggregate_cli(
    verdicts_source: Union[str, Path, Sequence[Mapping[str, Any]]],
    *,
    min_quorum: int = 2,
    out_report: Optional[Union[str, Path]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    lane_id: Optional[str] = None,
    require_hmac: bool = False,
    staging_manifest_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Aggrega i verdetti dei revisori, lega staging_manifest_sha256 e firma il report 'blind_panel'.
    """
    verdicts = _load_verdicts_input(verdicts_source)
    agg = aggregate_panel_verdicts(verdicts, min_quorum=min_quorum)
    passed = agg["panel_verdict"] == "PASS"
    report: Dict[str, Any] = {
        "status": "PASS" if passed else "FAIL",
        "passed": passed,
        "dry_run": False,
        **agg,
    }
    return _sign_and_write_panel_report(
        report,
        out_report=out_report,
        workspace_root=workspace_root,
        lane_id=lane_id,
        require_hmac=require_hmac,
        staging_manifest_sha256=staging_manifest_sha256,
    )


__all__ = [
    "aggregate_panel_verdicts",
    "audit_blind_panel_report_payload",
    "build_blind_verifier_prompt",
    "build_diff_snapshot_for_panel",
    "compute_staging_manifest_sha256",
    "is_lane_container_entry",
    "measure_monkeypatch_density",
    "measure_monkeypatch_density_for_files",
    "parse_deleted_files_manifest",
    "resolve_staging_dir",
    "run_blind_panel_aggregate_cli",
    "run_blind_panel_prepare_cli",
    "sanitize_intake_promises",
    "sanitize_passive_diff_data",
]
