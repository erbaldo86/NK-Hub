#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Validatore statico AST deterministico per NK Hub Generation 1.0.0-Generation.
Modulo: ast_guard_validator.py.
@domain_id: DOM-04
Verifica purezza sintattica fail-closed, conservazione completa delle firme e controlli TAS/SAST.

Funzionalita principali:
1. Verifica purezza sintattica bloccante e conservazione di firme, *args, **kwargs, classi e basi ereditarie.
2. Verifica integrita dello scope, incluso uso post-'del var' senza re-binding e rami if.
3. Traccia alias di importazione, scope lessicale, taint SQL 1-hop e test-gaming.
4. Scansiona scripts, src_app e tests con --target all, --overlay-staging e --output-json atomico.
5. Supporta --quality-diff (ratchet CC/nesting/except/test/frontend) e --allowed-files scope guard.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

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
_PATH_CANDS = (_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)
for _cand_dir in _PATH_CANDS:
    if _cand_dir and _cand_dir not in sys.path and os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)
_STG_INT_DIR = os.path.join(_SCRIPT_DIR, "_internal")
_STG_NKC_DIR = os.path.join(_STG_INT_DIR, "nk_common")
if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and os.path.isdir(_STG_NKC_DIR):
    import _internal as _stg_int, _internal.nk_common as _stg_nkc

    for _pkg_obj, _stg_dir in ((_stg_int, _STG_INT_DIR), (_stg_nkc, _STG_NKC_DIR)):
        _cur_p = list(getattr(_pkg_obj, "__path__", ()))
        _pkg_obj.__path__ = [_stg_dir] + [p for p in _cur_p if os.path.normcase(p) != os.path.normcase(_stg_dir)]

from _internal.nk_common.facade_boot import (  # noqa: E402
    init_nk_facade,
    make_lazy_getattr,
    resolve_facade_workspace_root,
)

init_nk_facade(__file__, pkg="ast_guard_validator")

from _internal.ast_guard_validator.cli_helpers import (  # noqa: E402
    _append_quality_payload,
    _build_cli_parser,
    _resolve_pre_codes,
    _run_quality_and_scope_checks,
    collect_cli_raw_targets_with_lane,
    expand_py_files_from_targets,
    format_compact_violation,
)
from _internal.nk_common.lane_paths import resolve_staging_dir  # noqa: E402, F401

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "PROTECTED_SECURITY_ANCHORS": ("_internal.ast_guard_validator.models", "PROTECTED_SECURITY_ANCHORS"),
    "FunctionSignatureSnapshot": ("_internal.ast_guard_validator.models", "FunctionSignatureSnapshot"),
    "GuardViolation": ("_internal.ast_guard_validator.models", "GuardViolation"),
    "ValidationReport": ("_internal.ast_guard_validator.models", "ValidationReport"),
    "ViolationType": ("_internal.ast_guard_validator.models", "ViolationType"),
    "QualityDiffViolation": ("_internal.ast_guard_validator.quality_diff_rules", "QualityDiffViolation"),
    "QualityDiffReport": ("_internal.ast_guard_validator.quality_diff_checker", "QualityDiffReport"),
    "_PEP585_TYPE_ALIASES": ("_internal.ast_guard_validator.models", "_PEP585_TYPE_ALIASES"),
    "_collect_union_parts": ("_internal.ast_guard_validator.models", "_collect_union_parts"),
    "_format_canonical_union": ("_internal.ast_guard_validator.models", "_format_canonical_union"),
    "_normalize_type_annotation": ("_internal.ast_guard_validator.models", "_normalize_type_annotation"),
    "_normalize_type_ast_node": ("_internal.ast_guard_validator.models", "_normalize_type_ast_node"),
    "_collect_resolved_module": ("_internal.ast_guard_validator.reexports", "_collect_resolved_module"),
    "_iter_top_level_import_from": ("_internal.ast_guard_validator.reexports", "_iter_top_level_import_from"),
    "_merge_symbol_from_collector": ("_internal.ast_guard_validator.reexports", "_merge_symbol_from_collector"),
    "_resolve_import_from_module_file": ("_internal.ast_guard_validator.reexports", "_resolve_import_from_module_file"),
    "_resolve_local_import_exports": ("_internal.ast_guard_validator.reexports", "_resolve_local_import_exports"),
    "_resolve_local_import_roots": ("_internal.ast_guard_validator.reexports", "_resolve_local_import_roots"),
    "_resolve_prod_import_roots": ("_internal.ast_guard_validator.reexports", "_resolve_prod_import_roots"),
    "validate_pydantic_catalog_records": ("_internal.ast_guard_validator.reexports", "validate_pydantic_catalog_records"),
    "check_python_quality_diff": ("_internal.ast_guard_validator.quality_diff_checker", "check_python_quality_diff"),
    "compute_file_delta_cc": ("_internal.ast_guard_validator.quality_diff_checker", "compute_file_delta_cc"),
    "check_allowed_files": ("_internal.ast_guard_validator.quality_diff_checker", "check_allowed_files"),
    "scan_frontend_code": ("_internal.ast_guard_validator.frontend_static_checker", "scan_frontend_code"),
    "scan_frontend_directory": ("_internal.ast_guard_validator.frontend_static_checker", "scan_frontend_directory"),
    "SASTConstructChecker": ("_internal.ast_guard_validator.sast_checker", "SASTConstructChecker"),
    "MODULE_DUNDERS": ("_internal.ast_guard_validator.scope_checker", "MODULE_DUNDERS"),
    "ScopeIntegrityChecker": ("_internal.ast_guard_validator.scope_checker", "ScopeIntegrityChecker"),
    "SignatureCollector": ("_internal.ast_guard_validator.signature_collector", "SignatureCollector"),
    "ASTGuardValidator": ("_internal.ast_guard_validator.validator", "ASTGuardValidator"),
    "_resolve_production_counterpart": ("_internal.ast_guard_validator.validator_helpers", "_resolve_production_counterpart"),
    "_write_json_atomic": ("_internal.ast_guard_validator.validator_helpers", "_write_json_atomic"),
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


def _collect_direct_targets_and_files(
    raw_targets: List[Tuple[str, bool]],
    scan_root: Path,
    exclude_lanes: bool = False,
) -> Tuple[List[Path], List[Path], Optional[str]]:
    targets_to_scan: List[Path] = []
    for raw_target, require_dir in raw_targets:
        if not require_dir and raw_target.lower() == "all":
            for candidate in ("scripts", "src_app", "tests"):
                cand_path = scan_root / candidate
                if cand_path.exists() and cand_path.is_dir():
                    targets_to_scan.append(cand_path)
            continue
        if not raw_target.strip():
            return [], [], "Empty target/stage-dir path provided."
        p = Path(raw_target)
        if not p.exists():
            return [], [], f"Path does not exist: {p}"
        if require_dir and not p.is_dir():
            return [], [], f"Stage directory is not a directory: {p}"
        targets_to_scan.append(p)
    return _expand_py_files_from_targets(targets_to_scan, exclude_lanes=exclude_lanes), targets_to_scan, None


def _attach_sast_signature(
    json_payload: Dict[str, Any],
    effective_ws: Path,
    lane_id_arg: Optional[str],
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]],
) -> None:
    from _internal.nk_common.report_signing import sign_report_payload
    from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256

    try:
        stg_dir = overlay_ctx[1] if overlay_ctx is not None else (resolve_staging_dir(effective_ws, lane_id=lane_id_arg)[0] if lane_id_arg else None)
        stg_sha = compute_staging_manifest_sha256(stg_dir, exclude_lanes=(lane_id_arg is None and stg_dir.name == ".staging")) if stg_dir is not None else ""
        json_payload["report_signature"] = sign_report_payload("sast", json_payload, effective_ws, stg_sha)["report_signature"]
    except (OSError, ValueError):
        pass


def main() -> int:
    parser = _build_cli_parser()
    args = parser.parse_args()
    from _internal.ast_guard_validator.validator import ASTGuardValidator
    from _internal.ast_guard_validator.validator_helpers import _resolve_production_counterpart, _write_json_atomic

    workspace_root = Path(resolve_facade_workspace_root(__file__)).resolve()
    lane_id_arg = getattr(args, "lane_id", None)

    def _fail_closed_missing(msg: str) -> int:
        err_payload = {
            "passed": False,
            "files_scanned": 0,
            "total_violations": 1,
            "sast_critical": 1,
            "violations": [format_compact_violation("", None, "CLI_ERROR", None, "CRITICAL", msg)],
            "error": msg,
        }
        if args.output_json:
            _write_json_atomic(Path(args.output_json), err_payload)
        if args.json:
            print(json.dumps(err_payload))
        else:
            print(f"[ERROR] {msg}")
        return 2

    cwd_resolved = Path.cwd().resolve()
    scan_root = workspace_root
    if (
        cwd_resolved != workspace_root
        and cwd_resolved != workspace_root.parent
        and any((cwd_resolved / d).is_dir() for d in ("scripts", "src_app", "tests"))
    ):
        scan_root = cwd_resolved

    try:
        raw_targets, exclude_lanes = collect_cli_raw_targets_with_lane(args, scan_root, lane_id_arg)
    except (ValueError, OSError) as exc:
        return _fail_closed_missing(str(exc))

    allowed_set = {s.strip() for s in args.allowed_mutations.split(",") if s.strip()}
    validator = ASTGuardValidator(allowed_mutations=allowed_set)

    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]] = None
    effective_ws = workspace_root
    if getattr(args, "overlay_staging", False):
        from _internal.ast_guard_validator.overlay_helpers import resolve_overlay_scan_files

        py_files, targets_to_scan, prod_root, stage_root, deleted_norm, err_msg = resolve_overlay_scan_files(
            raw_targets, args, scan_root
        )
        if err_msg:
            return _fail_closed_missing(err_msg)
        overlay_ctx = (prod_root, stage_root, deleted_norm)
        effective_ws = prod_root
    else:
        py_files, targets_to_scan, err_msg = _collect_direct_targets_and_files(
            raw_targets, scan_root, exclude_lanes=exclude_lanes
        )
        if err_msg:
            return _fail_closed_missing(err_msg)

    total_violations = 0
    total_sast_violations = 0
    compact_violations: List[Dict[str, Any]] = []
    qd_py_items: List[Tuple[Path, str, str]] = []
    if not args.json:
        print("=" * 80)
        print(f"AST GUARD VALIDATOR: Scanning {len(py_files)} files across targets")
        print("=" * 80)

    for py_file in py_files:
        rel_path = py_file.as_posix()
        try:
            code = py_file.read_text(encoding="utf-8-sig")
        except Exception as e:
            if not args.json:
                print(f"[FAIL] {py_file}: Could not read file: {e}")
            total_violations += 1
            total_sast_violations += 1
            compact_violations.append(
                format_compact_violation(rel_path, None, "IO_ERROR", None, "CRITICAL", f"Could not read file: {e}")
            )
            continue

        pre_code, qd_pre = _resolve_pre_codes(py_file, code, effective_ws, _resolve_production_counterpart)
        qd_py_items.append((py_file, qd_pre, code))

        report = validator.validate_code_edit(
            pre_code, code, allowed_mutations=validator.allowed_mutations, target_file=rel_path
        )
        total_sast_violations += int(report.metrics.get("sast_violations_count", 0))
        if not report.is_valid:
            if not args.json:
                print(f"[FAIL] {rel_path}: {len(report.violations)} AST violation(s):")
                for v in report.violations:
                    loc = f"L{v.line_number}:{v.column}" if v.line_number is not None else "GLOBAL"
                    print(f"       - [{v.violation_type.value}] {loc}: {v.message}")
            for v in report.violations:
                compact_violations.append(
                    format_compact_violation(
                        rel_path, v.line_number, v.violation_type.value, v.symbol_name, v.severity, v.message
                    )
                )
            total_violations += len(report.violations)
        else:
            if not args.json:
                print(f"[PASS] {rel_path} (Symbols: {report.post_symbol_count})")

    qd_violations, qd_blocking = _run_quality_and_scope_checks(
        args, qd_py_items, targets_to_scan, effective_ws, overlay_ctx=overlay_ctx
    )
    for qv in qd_violations:
        if qv.severity in ("HIGH", "MEDIUM", "CRITICAL"):
            compact_violations.append(
                format_compact_violation(
                    qv.file_path, qv.line_number, qv.rule_id, qv.symbol_name, qv.severity, qv.message
                )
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
    _attach_sast_signature(json_payload, effective_ws, lane_id_arg, overlay_ctx)

    if args.output_json:
        _write_json_atomic(Path(args.output_json), json_payload)

    if args.json:
        print(json.dumps(json_payload))
        return 0 if total_violations == 0 else 1

    print("=" * 80)
    if total_violations == 0:
        print(f"[RESULT] ALL {len(py_files)} FILES PASSED DETERMINISTIC AST GUARD VALIDATION.")
        return 0
    print(f"[RESULT] FAILED: {total_violations} total violations detected across {len(py_files)} files.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
