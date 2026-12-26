#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Deterministic AST static guard, quality-diff, SAST, and anti-Goodhart CLI facade.
"""
Validatore statico AST deterministico per NK Hub Generation 1.0.0-Generation.
Modulo: ast_guard_validator.py.
@domain_id: DOM-04
Verifica purezza sintattica fail-closed, conservazione completa delle firme e controlli TAS/SAST.

Funzionalita principali:
1. Verifica purezza sintattica bloccante e conservazione di firme, *args, **kwargs, classi e basi.
2. Verifica integrita dello scope, incluso uso post-'del var' senza re-binding e rami if.
3. Traccia alias di importazione, scope lessicale, taint SQL 1-hop e test-gaming.
4. Scansiona scripts, src_app e tests con --target all, --overlay-staging e --output-json atomico.
5. Supporta --quality-diff (ratchet CC/nesting/except/test/frontend), --audit-golfing e
   --allowed-files scope guard.
"""

from __future__ import annotations

import inspect
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

_SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
_PARENT_DIR = os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = os.path.dirname(_PARENT_DIR)
_GREAT_DIR = os.path.dirname(_GRAND_DIR)
if os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(_GRAND_DIR, "scripts")
elif os.path.basename(_GRAND_DIR) == "lanes" and os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
if _PROD_SCRIPTS_DIR and _PROD_SCRIPTS_DIR not in sys.path and os.path.isdir(_PROD_SCRIPTS_DIR):
    sys.path.insert(0, _PROD_SCRIPTS_DIR)

from _boot import boot_facade  # noqa: E402

boot_facade(__file__, pkg="ast_guard_validator")

from _internal.nk_common import make_lazy_getattr, resolve_facade_workspace_root  # noqa: E402

from _internal.ast_guard_validator.cli_helpers import (  # noqa: E402
    _append_quality_payload,
    _build_cli_parser,
    _resolve_pre_codes,
    _run_quality_and_scope_checks,
    collect_cli_raw_targets_with_lane,
    expand_py_files_from_targets,
    format_compact_violation,
    resolve_overlay_scan_files,
)
from _internal.ast_guard_validator.signature_collector import _SCAN_ROOT_DIRS  # noqa: E402
from _internal.nk_common.paths import resolve_staging_dir  # noqa: E402, F401

_DIRECT_ALL_ROOTS: Tuple[str, ...] = _SCAN_ROOT_DIRS

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "PROTECTED_SECURITY_ANCHORS": ("_internal.ast_guard_validator", "PROTECTED_SECURITY_ANCHORS"),
    "FunctionSignatureSnapshot": ("_internal.ast_guard_validator", "FunctionSignatureSnapshot"),
    "GuardViolation": ("_internal.ast_guard_validator", "GuardViolation"),
    "ValidationReport": ("_internal.ast_guard_validator", "ValidationReport"),
    "ViolationType": ("_internal.ast_guard_validator", "ViolationType"),
    "QualityDiffViolation": (
        "_internal.ast_guard_validator.quality_diff_rules",
        "QualityDiffViolation",
    ),
    "QualityDiffReport": ("_internal.ast_guard_validator", "QualityDiffReport"),
    "_collect_union_parts": ("_internal.ast_guard_validator", "_collect_union_parts"),
    "_format_canonical_union": ("_internal.ast_guard_validator", "_format_canonical_union"),
    "_normalize_type_annotation": ("_internal.ast_guard_validator", "_normalize_type_annotation"),
    "_normalize_type_ast_node": ("_internal.ast_guard_validator", "_normalize_type_ast_node"),
    "_collect_resolved_module": (
        "_internal.ast_guard_validator.signature_collector",
        "_collect_resolved_module",
    ),
    "_iter_top_level_import_from": ("_internal.ast_guard_validator", "_iter_top_level_import_from"),
    "_merge_symbol_from_collector": (
        "_internal.ast_guard_validator.signature_collector",
        "_merge_symbol_from_collector",
    ),
    "_resolve_import_from_module_file": (
        "_internal.ast_guard_validator.signature_collector",
        "_resolve_import_from_module_file",
    ),
    "_resolve_local_import_exports": (
        "_internal.ast_guard_validator.signature_collector",
        "_resolve_local_import_exports",
    ),
    "_resolve_local_import_roots": ("_internal.ast_guard_validator", "_resolve_local_import_roots"),
    "_resolve_prod_import_roots": ("_internal.ast_guard_validator", "_resolve_prod_import_roots"),
    "validate_pydantic_catalog_records": (
        "_internal.ast_guard_validator.signature_collector",
        "validate_pydantic_catalog_records",
    ),
    "check_python_quality_diff": ("_internal.ast_guard_validator", "check_python_quality_diff"),
    "check_duplicate_defs": ("_internal.ast_guard_validator", "check_duplicate_defs"),
    "check_indent_golfing": ("_internal.ast_guard_validator", "check_indent_golfing"),
    "collect_test_audit_violations": (
        "_internal.ast_guard_validator",
        "collect_test_audit_violations",
    ),
    "collect_golfing_audit_violations": (
        "_internal.ast_guard_validator.cli_helpers",
        "collect_golfing_audit_violations",
    ),
    "collect_anti_goodhart_violations": (
        "_internal.ast_guard_validator.anti_goodhart_rules",
        "collect_anti_goodhart_violations",
    ),
    "count_transitive_patch_ops": (
        "_internal.ast_guard_validator.anti_goodhart_rules",
        "count_transitive_patch_ops",
    ),
    "compute_file_delta_cc": ("_internal.ast_guard_validator", "compute_file_delta_cc"),
    "check_allowed_files": ("_internal.ast_guard_validator", "check_allowed_files"),
    "scan_frontend_code": ("_internal.ast_guard_validator.cli_helpers", "scan_frontend_code"),
    "scan_frontend_directory": (
        "_internal.ast_guard_validator.cli_helpers",
        "scan_frontend_directory",
    ),
    "SASTConstructChecker": ("_internal.ast_guard_validator.sast_checker", "SASTConstructChecker"),
    "MODULE_DUNDERS": ("_internal.ast_guard_validator.scope_checker", "MODULE_DUNDERS"),
    "ScopeIntegrityChecker": (
        "_internal.ast_guard_validator.scope_checker",
        "ScopeIntegrityChecker",
    ),
    "SignatureCollector": (
        "_internal.ast_guard_validator.signature_collector",
        "SignatureCollector",
    ),
    "ASTGuardValidator": ("_internal.ast_guard_validator.validator", "ASTGuardValidator"),
    "_resolve_production_counterpart": (
        "_internal.ast_guard_validator.validator",
        "_resolve_production_counterpart",
    ),
    "_write_json_atomic": ("_internal.ast_guard_validator.validator", "_write_json_atomic"),
}
_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    """Espone in modo trasparente la facciata AST Guard al primo accesso."""
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def _expand_py_files_from_targets(
    targets_to_scan: List[Path], exclude_lanes: bool = False
) -> List[Path]:
    return expand_py_files_from_targets(targets_to_scan, exclude_lanes=exclude_lanes)


def _append_direct_all_roots(scan_root: Path, targets_to_scan: List[Path]) -> Optional[str]:
    added = 0
    for candidate in _DIRECT_ALL_ROOTS:
        cand_path = scan_root / candidate
        if cand_path.is_dir():
            targets_to_scan.append(cand_path)
            added += 1
    return (
        "NO_SCAN_ROOTS: no scannable Python or Frontend root directories found."
        if added == 0
        else None
    )


def _collect_direct_targets_and_files(
    raw_targets: List[Tuple[str, bool]],
    scan_root: Path,
    exclude_lanes: bool = False,
) -> Tuple[List[Path], List[Path], Optional[str]]:
    targets_to_scan: List[Path] = []
    for raw_target, require_dir in raw_targets:
        if not require_dir and raw_target.lower() == "all":
            if (err := _append_direct_all_roots(scan_root, targets_to_scan)) is not None:
                return [], [], err
            continue
        if not raw_target.strip():
            return [], [], "Empty target/stage-dir path provided."
        p = Path(raw_target)
        if not p.exists():
            return [], [], f"Path does not exist: {p}"
        if require_dir and not p.is_dir():
            return [], [], f"Stage directory is not a directory: {p}"
        targets_to_scan.append(p)
    return (
        _expand_py_files_from_targets(targets_to_scan, exclude_lanes=exclude_lanes),
        targets_to_scan,
        None,
    )


def _attach_sast_signature(
    json_payload: Dict[str, Any],
    effective_ws: Path,
    lane_id_arg: Optional[str],
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]],
) -> None:
    from _internal.nk_common.command_ledger import sign_report_payload
    from _internal.nk_common.io import compute_staging_manifest_sha256

    try:
        stg_dir = (
            overlay_ctx[1]
            if overlay_ctx is not None
            else (
                resolve_staging_dir(effective_ws, lane_id=lane_id_arg)[0] if lane_id_arg else None
            )
        )
        stg_sha = (
            compute_staging_manifest_sha256(
                stg_dir, exclude_lanes=(lane_id_arg is None and stg_dir.name == ".staging")
            )
            if stg_dir is not None
            else ""
        )
        json_payload["report_signature"] = sign_report_payload(
            "sast", json_payload, effective_ws, stg_sha
        )["report_signature"]
    except (OSError, ValueError):
        pass


def _resolve_repo_map_root(raw_root: str) -> Path:
    root_path = Path(raw_root).resolve()
    if (
        raw_root == "."
        and not (root_path / "scripts").is_dir()
        and (root_path / "NK_Hub" / "scripts").is_dir()
    ):
        return (root_path / "NK_Hub").resolve()
    return root_path


def _resolve_repo_map_tokens(args: Any, mode_val: str, snap_out: Any) -> int:
    from _internal.ast_repo_mapper import GraduatedSkillAdapter

    max_tok = getattr(args, "max_tokens", None)
    if max_tok is not None:
        return int(max_tok)
    if snap_out and mode_val == "auto":
        return 2400
    if getattr(args, "repo_map", False) and mode_val == "auto":
        return 1100
    return GraduatedSkillAdapter.get_token_budget("NK-Orchestrator", mode_val)


def _emit_repo_map_output(args: Any, result: Any, snap_out: Any) -> None:
    if snap_out:
        out_p = Path(snap_out).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(result.content, encoding="utf-8", newline="\n")
        print(
            f"[+] Snapshot saved to: {out_p} ({result.token_count} tokens, {result.elapsed_ms}ms)"
        )
    if args.json:
        print(json.dumps(result.model_dump(), indent=2))
    elif getattr(args, "repo_map", False) or not snap_out:
        enc = sys.stdout.encoding or "utf-8"
        print(result.content.encode(enc, errors="replace").decode(enc))


def _run_repo_map_cli(args: Any) -> int:
    """Esegue la modalita consolidata --repo-map / --symbol / --snapshot-out delegando a
    _internal.ast_repo_mapper.
    """
    from _internal.ast_repo_mapper import RepoMapConfig, query_symbol_subgraph
    from _internal.ast_repo_mapper.generator import RepoMapGenerator
    from _internal.nk_common.paths import reconfigure_streams

    reconfigure_streams()
    root_path = _resolve_repo_map_root(getattr(args, "root", None) or ".")
    lane_val = getattr(args, "lane_id", None)
    if getattr(args, "symbol", None):
        qs_kw: Dict[str, Any] = {"symbol_name": args.symbol, "root": root_path}
        if "lane_id" in inspect.signature(query_symbol_subgraph).parameters:
            qs_kw["lane_id"] = lane_val
        print(json.dumps(query_symbol_subgraph(**qs_kw), indent=2, ensure_ascii=False))
        return 0
    focals = [f.strip() for f in (getattr(args, "focus_files", None) or "").split(",") if f.strip()]
    mode_val = getattr(args, "mode", None) or "auto"
    snap_out = getattr(args, "snapshot_out", None)
    eff_tokens = _resolve_repo_map_tokens(args, mode_val, snap_out)
    rm_kw: Dict[str, Any] = {
        "max_tokens": eff_tokens,
        "mode": mode_val,
        "focal_files": focals,
        "polyglot": True,
    }
    if "lane_id" in getattr(RepoMapConfig, "model_fields", {}):
        rm_kw["lane_id"] = lane_val
    result = RepoMapGenerator.generate(
        root_dir=root_path,
        config=RepoMapConfig(**rm_kw),
    )
    _emit_repo_map_output(args, result, snap_out)
    return 0


def _maybe_run_repo_map_cli(args: Any) -> Optional[int]:
    if (
        getattr(args, "repo_map", False)
        or getattr(args, "symbol", None)
        or getattr(args, "snapshot_out", None)
    ):
        return _run_repo_map_cli(args)
    return None


def _resolve_external_targets_root(
    workspace_root: Path, targets_to_scan: List[Path]
) -> Optional[Path]:
    ext_dirs: List[Path] = []
    for raw_t in targets_to_scan:
        t = raw_t.resolve()
        if not t.is_relative_to(workspace_root):
            ext_dirs.append(t.parent if (t.is_file() or t.name in _DIRECT_ALL_ROOTS) else t)
    if not ext_dirs:
        return None
    try:
        common = Path(os.path.commonpath([str(p) for p in ext_dirs])).resolve()
    except ValueError:
        return None
    return common if common != Path(common.anchor) else ext_dirs[0]


def _resolve_probe_root(
    args: Any,
    workspace_root: Path,
    scan_root: Path,
    effective_ws: Path,
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]],
    targets_to_scan: List[Path],
) -> Path:
    if overlay_ctx is not None:
        return effective_ws
    if getattr(args, "root", None):
        return Path(args.root).resolve()
    if scan_root != workspace_root:
        return scan_root
    return _resolve_external_targets_root(workspace_root, targets_to_scan) or workspace_root


def _attach_appsec_and_polyglot(
    args: Any,
    json_payload: Dict[str, Any],
    probe_root: Path,
    total_violations: int,
) -> int:
    run_appsec = bool(getattr(args, "appsec", False))
    run_poly = bool(getattr(args, "polyglot_lint", False))
    strict_mode = bool(getattr(args, "strict_appsec", False))
    if not (run_appsec or run_poly):
        return 0 if total_violations == 0 else 1
    subs: List[Dict[str, Any]] = []
    if run_appsec:
        from _internal.ast_guard_validator.appsec_engine import run_appsec_scan

        appsec_res = run_appsec_scan(probe_root, strict=strict_mode)
        json_payload["appsec"] = appsec_res
        subs.append(appsec_res)
    if run_poly:
        from _internal.ast_guard_validator.polyglot_adapters import run_polyglot_lint_suite

        poly_res = run_polyglot_lint_suite(probe_root, strict=strict_mode)
        json_payload["polyglot_lint"] = poly_res
        subs.append(poly_res)
    any_fail = (total_violations > 0) or any(s.get("passed") is False for s in subs)
    any_unverified = any(
        s.get("status") in ("UNVERIFIED", "TOOL_MISSING") or s.get("passed") is None for s in subs
    )
    if any_fail:
        json_payload["status"], json_payload["passed"] = "FAIL", False
        return 1
    if any_unverified:
        if strict_mode:
            json_payload["status"], json_payload["passed"] = "FAIL", False
            return 1
        json_payload["status"], json_payload["passed"] = "UNVERIFIED", None
        return 0
    json_payload["status"], json_payload["passed"] = "PASS", True
    return 0


def _emit_ast_guard_cli_output(
    args: Any,
    json_payload: Dict[str, Any],
    total_violations: int,
    num_files: int,
    write_json_fn: Any,
    *,
    exit_rc: Optional[int] = None,
) -> int:
    rc = (0 if total_violations == 0 else 1) if exit_rc is None else exit_rc
    if args.output_json:
        write_json_fn(Path(args.output_json), json_payload)
    if args.json:
        print(json.dumps(json_payload))
        return rc
    print("=" * 80)
    if rc == 0 and json_payload.get("status") == "UNVERIFIED":
        print(f"[RESULT] UNVERIFIED across {num_files} files (non-strict mode).")
        return 0
    if rc == 0:
        print(f"[RESULT] ALL {num_files} FILES PASSED DETERMINISTIC AST GUARD VALIDATION.")
        return 0
    print(
        f"[RESULT] FAILED: {total_violations} total violations detected across {num_files} files."
    )
    return 1


def _fail_closed_missing_cli(args: Any, msg: str, write_json_fn: Any) -> int:
    err_payload = {
        "passed": False,
        "files_scanned": 0,
        "total_violations": 1,
        "sast_critical": 1,
        "violations": [format_compact_violation("", None, "CLI_ERROR", None, "CRITICAL", msg)],
        "error": msg,
    }
    if args.output_json:
        write_json_fn(Path(args.output_json), err_payload)
    if args.json:
        print(json.dumps(err_payload))
    else:
        print(f"[ERROR] {msg}")
    return 2


def _resolve_cli_scan_root(workspace_root: Path) -> Path:
    cwd_resolved = Path.cwd().resolve()
    if (
        cwd_resolved != workspace_root
        and cwd_resolved != workspace_root.parent
        and any((cwd_resolved / d).is_dir() for d in _DIRECT_ALL_ROOTS)
    ):
        return cwd_resolved
    return workspace_root


def _resolve_cli_scan_inputs(
    args: Any,
    raw_targets: List[str],
    scan_root: Path,
    workspace_root: Path,
    *,
    exclude_lanes: bool,
) -> Tuple[
    List[Path],
    List[Path],
    Optional[Tuple[Path, Path, Set[str]]],
    Path,
    Optional[str],
]:
    if getattr(args, "overlay_staging", False):
        py_files, targets_to_scan, prod_root, stage_root, deleted_norm, err_msg = (
            resolve_overlay_scan_files(raw_targets, args, scan_root)
        )
        overlay_ctx = (prod_root, stage_root, deleted_norm) if not err_msg else None
        return py_files, targets_to_scan, overlay_ctx, prod_root, err_msg
    py_files, targets_to_scan, err_msg = _collect_direct_targets_and_files(
        raw_targets, scan_root, exclude_lanes=exclude_lanes
    )
    return py_files, targets_to_scan, None, workspace_root, err_msg


def _scan_single_python_file(
    py_file: Path,
    args: Any,
    validator: Any,
    effective_ws: Path,
    resolve_counterpart_fn: Any,
) -> Tuple[int, int, List[Dict[str, Any]], Optional[Tuple[Path, str, str]]]:
    rel_path = py_file.as_posix()
    try:
        code = py_file.read_text(encoding="utf-8-sig")
    except Exception as e:
        if not args.json:
            print(f"[FAIL] {py_file}: Could not read file: {e}")
        err_item = format_compact_violation(
            rel_path, None, "IO_ERROR", None, "CRITICAL", f"Could not read file: {e}"
        )
        return 1, 1, [err_item], None

    pre_code, qd_pre = _resolve_pre_codes(py_file, code, effective_ws, resolve_counterpart_fn)
    report = validator.validate_code_edit(
        pre_code, code, allowed_mutations=validator.allowed_mutations, target_file=rel_path
    )
    sast_cnt = int(report.metrics.get("sast_violations_count", 0))
    if report.is_valid:
        if not args.json:
            print(f"[PASS] {rel_path} (Symbols: {report.post_symbol_count})")
        return 0, sast_cnt, [], (py_file, qd_pre, code)

    if not args.json:
        print(f"[FAIL] {rel_path}: {len(report.violations)} AST violation(s):")
        for v in report.violations:
            loc = f"L{v.line_number}:{v.column}" if v.line_number is not None else "GLOBAL"
            print(f"       - [{v.violation_type.value}] {loc}: {v.message}")
    items = [
        format_compact_violation(
            rel_path,
            v.line_number,
            v.violation_type.value,
            v.symbol_name,
            v.severity,
            v.message,
        )
        for v in report.violations
    ]
    return len(report.violations), sast_cnt, items, (py_file, qd_pre, code)


def _scan_python_files_batch(
    py_files: Sequence[Path],
    args: Any,
    validator: Any,
    effective_ws: Path,
    resolve_counterpart_fn: Any,
) -> Tuple[int, int, List[Dict[str, Any]], List[Tuple[Path, str, str]]]:
    total_violations = 0
    total_sast = 0
    compact_violations: List[Dict[str, Any]] = []
    qd_py_items: List[Tuple[Path, str, str]] = []
    if not args.json:
        print("=" * 80)
        print(f"AST GUARD VALIDATOR: Scanning {len(py_files)} files across targets")
        print("=" * 80)
    for py_file in py_files:
        v_cnt, s_cnt, items, qd_item = _scan_single_python_file(
            py_file, args, validator, effective_ws, resolve_counterpart_fn
        )
        total_violations += v_cnt
        total_sast += s_cnt
        compact_violations.extend(items)
        if qd_item is not None:
            qd_py_items.append(qd_item)
    return total_violations, total_sast, compact_violations, qd_py_items


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_cli_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if (rm_rc := _maybe_run_repo_map_cli(args)) is not None:
        return rm_rc
    from _internal.ast_guard_validator.validator import (
        ASTGuardValidator,
        _resolve_production_counterpart,
        _write_json_atomic,
    )

    workspace_root = Path(resolve_facade_workspace_root(__file__)).resolve()
    lane_id_arg = getattr(args, "lane_id", None)
    scan_root = _resolve_cli_scan_root(workspace_root)
    try:
        raw_targets, exclude_lanes = collect_cli_raw_targets_with_lane(args, scan_root, lane_id_arg)
    except (ValueError, OSError) as exc:
        return _fail_closed_missing_cli(args, str(exc), _write_json_atomic)

    allowed_set = {s.strip() for s in args.allowed_mutations.split(",") if s.strip()}
    validator = ASTGuardValidator(allowed_mutations=allowed_set)
    py_files, targets_to_scan, overlay_ctx, effective_ws, err_msg = _resolve_cli_scan_inputs(
        args, raw_targets, scan_root, workspace_root, exclude_lanes=exclude_lanes
    )
    if err_msg:
        return _fail_closed_missing_cli(args, err_msg, _write_json_atomic)

    probe_root = effective_ws = _resolve_probe_root(
        args, workspace_root, scan_root, effective_ws, overlay_ctx, targets_to_scan
    )
    total_violations, total_sast_violations, compact_violations, qd_py_items = (
        _scan_python_files_batch(
            py_files, args, validator, effective_ws, _resolve_production_counterpart
        )
    )
    qd_violations, qd_blocking = _run_quality_and_scope_checks(
        args, qd_py_items, targets_to_scan, probe_root, overlay_ctx=overlay_ctx
    )
    compact_violations.extend(
        format_compact_violation(
            qv.file_path, qv.line_number, qv.rule_id, qv.symbol_name, qv.severity, qv.message
        )
        for qv in qd_violations
        if qv.severity in ("HIGH", "MEDIUM", "CRITICAL")
    )
    total_violations += qd_blocking

    json_payload: Dict[str, Any] = {
        "passed": total_violations == 0,
        "files_scanned": len(py_files),
        "total_violations": total_violations,
        "sast_critical": total_sast_violations,
        "violations": compact_violations,
    }
    _append_quality_payload(json_payload, args, qd_blocking, qd_violations)
    exit_rc = _attach_appsec_and_polyglot(args, json_payload, probe_root, total_violations)
    _attach_sast_signature(json_payload, effective_ws, lane_id_arg, overlay_ctx)
    return _emit_ast_guard_cli_output(
        args, json_payload, total_violations, len(py_files), _write_json_atomic, exit_rc=exit_rc
    )


__all__ = [
    "ASTGuardValidator",
    "FunctionSignatureSnapshot",
    "GuardViolation",
    "MODULE_DUNDERS",
    "PROTECTED_SECURITY_ANCHORS",
    "QualityDiffReport",
    "QualityDiffViolation",
    "SASTConstructChecker",
    "ScopeIntegrityChecker",
    "SignatureCollector",
    "ValidationReport",
    "ViolationType",
    "check_allowed_files",
    "check_duplicate_defs",
    "check_indent_golfing",
    "check_python_quality_diff",
    "collect_anti_goodhart_violations",
    "collect_golfing_audit_violations",
    "collect_test_audit_violations",
    "compute_file_delta_cc",
    "count_transitive_patch_ops",
    "main",
    "resolve_staging_dir",
    "scan_frontend_code",
    "scan_frontend_directory",
    "validate_pydantic_catalog_records",
]


if __name__ == "__main__":
    sys.exit(main())
