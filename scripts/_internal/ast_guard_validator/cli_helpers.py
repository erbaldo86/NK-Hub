# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib CLI target collection, golfing audit, and frontend overlay re-exports.
"""
Helper CLI pure-stdlib, overlay FE/quality e scanner statico frontend (.ts/.tsx/.js/.jsx/.mjs/.css).
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.ast_guard_validator.frontend_diff_scanner import (  # noqa: F401
    FRONTEND_EXTENSIONS,
    _CSS_CUSTOM_PROP_RE,
    _CSS_RULES,
    _INLINE_HEX_RE,
    _JS_TS_RULES,
    _REGEX_PREFIX_KEYWORDS,
    _SKIP_DIRS,
    _TS_BYPASS_COMMENT_RE,
    _collect_frontend_candidates,
    _collect_frontend_diff_violations,
    _consume_block_comment,
    _consume_ident_or_num,
    _consume_quoted_span,
    _filter_equal_hunk,
    _filter_replace_hunk,
    _group_violations_by_line,
    _iter_fe_entries,
    _iter_fe_subroots,
    _merge_fe_entry,
    _resolve_frontend_pre_code,
    _scan_css_lines,
    _scan_frontend_differential,
    _scan_frontend_single,
    _scan_js_ts_lines,
    _scan_overlay_frontend,
    _step_lexer_token,
    _step_slash_token,
    _strip_comments_preserve_lines,
    _try_consume_regex_literal,
    _walk_fe_files,
    collect_overlay_frontend_files,
    scan_frontend_code,
    scan_frontend_directory,
)
from _internal.ast_guard_validator.overlay_scan_resolver import (  # noqa: F401
    _iter_py_entries,
    is_deleted_rel_path,
    load_deleted_manifest_set,
    resolve_overlay_roots,
    resolve_overlay_scan_files,
)
from _internal.ast_guard_validator.quality_diff_rules import QualityDiffViolation
from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry
from _internal.nk_common.paths import resolve_staging_dir, strip_staging_rel_parts


def _collect_quality_diff_violations(
    args: Any,
    py_items: List[Tuple[Path, str, str]],
    targets_to_scan: List[Path],
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]] = None,
) -> List[Any]:
    _ = targets_to_scan, overlay_ctx
    if not getattr(args, "quality_diff", False):
        return []
    from _internal.ast_guard_validator import check_python_quality_diff

    ext_app = bool(getattr(args, "external_app", False))
    return [
        v
        for py_file, qd_pre, code in py_items
        for v in check_python_quality_diff(qd_pre, code, py_file.as_posix(), external_app=ext_app)
    ]


def _is_active_staged_file(f: Path, stage_base: Path, excl_lanes: bool) -> bool:
    return f.is_file() and not (
        excl_lanes and is_lane_container_entry(f.relative_to(stage_base).parts)
    )


def _iter_dir_py_files(target_dir: Path, exclude_lanes: bool) -> List[Path]:
    excl = exclude_lanes and target_dir.name == ".staging"
    return [
        f
        for f in _iter_py_entries(target_dir)
        if not (excl and is_lane_container_entry(f.relative_to(target_dir).parts))
    ]


def expand_py_files_from_targets(
    targets_to_scan: List[Path], exclude_lanes: bool = False
) -> List[Path]:
    """Espande la lista dei file .py dai target rispettando l'esclusione di lanes/ legacy."""
    py_files: List[Path] = []
    for t in targets_to_scan:
        if t.is_file() and t.suffix == ".py":
            py_files.append(t)
        elif t.is_dir():
            py_files.extend(_iter_dir_py_files(t, exclude_lanes))
    return sorted(list(dict.fromkeys(py_files)))


def collect_cli_raw_targets_with_lane(
    args: Any, scan_root: Path, lane_id_arg: Optional[str]
) -> Tuple[List[Tuple[str, bool]], bool]:
    """Risolve i target CLI e il flag exclude_lanes tramite resolve_staging_dir."""
    raw_targets: List[Tuple[str, bool]] = []
    norm_lane: Optional[str] = None
    if args.stage_dir is not None or (
        lane_id_arg is not None and not getattr(args, "overlay_staging", False)
    ):
        if args.stage_dir is not None and not str(args.stage_dir).strip():
            raw_targets.append((str(args.stage_dir), True))
        else:
            resolved_stg, norm_lane = resolve_staging_dir(
                scan_root, staging_dir=args.stage_dir, lane_id=lane_id_arg
            )
            raw_targets.append((str(resolved_stg), True))
    elif lane_id_arg is not None:
        _, norm_lane = resolve_staging_dir(
            scan_root, staging_dir=args.stage_dir, lane_id=lane_id_arg
        )
    if args.target is not None:
        raw_targets.append((str(args.target), False))
    if args.target_path:
        raw_targets.extend(
            (str(x), False)
            for x in (
                args.target_path if isinstance(args.target_path, list) else [args.target_path]
            )
            if str(x).strip()
        )
    return raw_targets or [("all", False)], (norm_lane is None)


def _collect_allowed_file_violations(args: Any, workspace_root: Path) -> List[Any]:
    allowed_patterns = [
        p.strip() for p in (getattr(args, "allowed_files", "") or "").split(",") if p.strip()
    ]
    if not allowed_patterns:
        return []
    from _internal.ast_guard_validator import check_allowed_files

    stage_base, norm_lane = resolve_staging_dir(
        workspace_root,
        lane_id=getattr(args, "lane_id", None),
        staging_dir=getattr(args, "stage_dir", None),
    )
    if not stage_base.is_dir():
        return []
    excl_lanes = norm_lane is None and stage_base.name == ".staging"
    return check_allowed_files(
        sorted(
            f for f in stage_base.rglob("*") if _is_active_staged_file(f, stage_base, excl_lanes)
        ),
        stage_base,
        allowed_patterns,
    )


def _dedupe_quality_violations(violations: List[Any]) -> List[Any]:
    seen, out = set(), []
    for v in violations:
        if (key := (v.file_path, v.rule_id, v.line_number)) not in seen:
            seen.add(key)
            out.append(v)
    return out


def _is_trusted_scripts_layout(cand_dir: Path) -> bool:
    adr_pkg = cand_dir / "_internal" / "adr_engine"
    check_paths = (
        cand_dir,
        cand_dir / "adr_engine.py",
        cand_dir / "_internal",
        adr_pkg,
        adr_pkg / "chain_and_prompt.py",
        adr_pkg / "invariants.py",
    )
    if any(is_reparse_entry(p) for p in check_paths):
        return False
    return (
        (cand_dir / "adr_engine.py").is_file()
        and (adr_pkg / "chain_and_prompt.py").is_file()
        and (adr_pkg / "invariants.py").is_file()
    )


def _resolve_prod_scripts_root() -> Optional[Path]:
    raw = Path(os.path.abspath(__file__))
    low = [p.lower() for p in raw.parts]
    if ".staging" in low:
        idx = low.index(".staging")
        cand_dir = (Path(*raw.parts[:idx]) if idx else raw.parent) / "scripts"
    else:
        cand_dir = raw.parents[2]
    return cand_dir.resolve() if _is_trusted_scripts_layout(cand_dir) else None


def _resolve_adr_engine_dir(
    workspace_root: Path,
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]] = None,
) -> Optional[Path]:
    """Risolve esclusivamente la directory scripts/ fidata di produzione (mai .staging/--root)."""
    _ = workspace_root, overlay_ctx
    return _resolve_prod_scripts_root()


def _load_mod_from_exact_path(mod_name: str, expected: Path) -> Any:
    mod = sys.modules.get(mod_name)
    if (
        mod is not None
        and Path(getattr(mod, "__file__", "") or "").resolve(strict=False) == expected
    ):
        return mod
    spec = importlib.util.spec_from_file_location(mod_name, expected)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load trusted module {mod_name} from {expected}")
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = loaded
    spec.loader.exec_module(loaded)
    return loaded


def _restore_sys_module(name: str, prev: Any) -> None:
    if prev is not None:
        sys.modules[name] = prev
    else:
        sys.modules.pop(name, None)


def _load_trusted_adr_engine(scripts_dir: Path) -> Any:
    adr_pkg = (scripts_dir / "_internal" / "adr_engine").resolve()
    chain_p = (adr_pkg / "chain_and_prompt.py").resolve()
    inv_p = (adr_pkg / "invariants.py").resolve()
    prev_chain = sys.modules.get("_internal.adr_engine.chain_and_prompt")
    try:
        chain_mod = _load_mod_from_exact_path("_nk_trusted_adr_chain", chain_p)
        sys.modules["_internal.adr_engine.chain_and_prompt"] = chain_mod
        return _load_mod_from_exact_path("_nk_trusted_adr_invariants", inv_p)
    finally:
        _restore_sys_module("_internal.adr_engine.chain_and_prompt", prev_chain)


def _needs_adr_invariant_check(
    workspace_root: Path,
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]] = None,
) -> bool:
    if os.path.lexists(workspace_root / "DECISIONS.md"):
        return True
    if overlay_ctx is not None:
        if os.path.lexists(overlay_ctx[1] / "DECISIONS.md"):
            return True
        if any(p.replace("\\", "/").strip("/").lower() == "decisions.md" for p in overlay_ctx[2]):
            return True
    return (workspace_root / ".agents" / "skills").is_dir() and (
        workspace_root / "scripts" / "adr_engine.py"
    ).is_file()


def _collect_adr_invariant_violations(
    workspace_root: Path,
    py_items: List[Tuple[Path, str, str]],
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]] = None,
) -> List[QualityDiffViolation]:
    if not _needs_adr_invariant_check(workspace_root, overlay_ctx):
        return []
    if (scripts_dir := _resolve_adr_engine_dir(workspace_root, overlay_ctx)) is None:
        return [
            QualityDiffViolation(
                rule_id="ADR-ENGINE-UNTRUSTED",
                file_path="DECISIONS.md",
                line_number=1,
                severity="HIGH",
                message="Trusted production adr_engine layout missing or contains reparse point.",
            )
        ]
    mod = _load_trusted_adr_engine(scripts_dir)
    raw_viols = mod.evaluate_adr_invariants(
        workspace_root, py_items=py_items, overlay_ctx=overlay_ctx
    )
    return [
        QualityDiffViolation(
            rule_id=str(v["rule_id"]),
            file_path=str(v["file_path"]),
            line_number=int(v.get("line_number", 1)),
            severity=str(v.get("severity", "HIGH")),
            message=str(v["message"]),
        )
        for v in raw_viols
    ]


def _has_staged_or_audit_flag(args: Any) -> bool:
    return any(
        getattr(args, k, None) not in (None, False)
        for k in ("quality_diff", "overlay_staging", "stage_dir", "lane_id", "audit_tests")
    )


def _should_run_dead_and_failopen(args: Any) -> bool:
    raw_tp = getattr(args, "target_path", None) or []
    tp_list = raw_tp if isinstance(raw_tp, list) else [raw_tp]
    tgt = str(getattr(args, "target", "") or "").lower()
    return (
        _has_staged_or_audit_flag(args)
        or tgt == "all"
        or any(str(x).lower() == "all" for x in tp_list)
        or (
            not tgt
            and not tp_list
            and getattr(args, "stage_dir", None) is None
            and getattr(args, "lane_id", None) is None
        )
    )


def _collect_staged_sibling_prod_items(
    args: Any,
    workspace_root: Path,
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]] = None,
) -> List[Tuple[Path, str, str]]:
    lane_id_arg, stage_dir_arg = getattr(args, "lane_id", None), getattr(args, "stage_dir", None)
    if overlay_ctx is not None:
        stage_base, norm_lane = overlay_ctx[1], None
    elif lane_id_arg is not None or stage_dir_arg is not None:
        stage_base, norm_lane = resolve_staging_dir(
            workspace_root, lane_id=lane_id_arg, staging_dir=stage_dir_arg
        )
    else:
        return []
    if not stage_base.is_dir():
        return []
    excl_lanes = norm_lane is None and stage_base.name == ".staging"
    out: List[Tuple[Path, str, str]] = []
    for py_f in sorted(_iter_dir_py_files(stage_base, excl_lanes)):
        try:
            out.append((py_f, "", py_f.read_text(encoding="utf-8-sig")))
        except (OSError, UnicodeDecodeError):
            pass
    return out


_EXPANSION_DOWNGRADE_RULES = frozenset(
    {"QD-CC-REGRESSION", "QD-NESTING-REGRESSION", "QD-CC-LIMIT", "QD-NESTING-LIMIT"}
)


def collect_golfing_audit_violations(
    py_items: Sequence[Tuple[Any, str, str]],
) -> List[QualityDiffViolation]:
    """Esegue audit QD-INDENT-GOLFING incondizionato su tutti i file Python scansionati."""
    from _internal.ast_guard_validator import check_indent_golfing

    out: List[QualityDiffViolation] = []
    for py_file, _pre, code in py_items:
        rel = py_file.as_posix() if hasattr(py_file, "as_posix") else str(py_file)
        out.extend(check_indent_golfing(code, rel))
    return out


def _downgrade_expansion_violations(violations: List[Any]) -> List[Any]:
    return [
        v.model_copy(update={"severity": "LOW"})
        if (
            v.rule_id in _EXPANSION_DOWNGRADE_RULES
            or (v.rule_id == "QD-INTERNAL-MAX-LOC" and v.severity != "HIGH")
        )
        else v
        for v in violations
    ]


def _emit_quality_diff_text(violations: Sequence[Any]) -> None:
    for v in violations:
        loc = f"L{v.line_number}" if v.line_number is not None else "GLOBAL"
        print(f"[QUALITY-DIFF:{v.severity}] {v.file_path}:{loc} [{v.rule_id}] {v.message}")


def _run_quality_and_scope_checks(
    args: Any,
    py_items: List[Tuple[Path, str, str]],
    targets_to_scan: List[Path],
    workspace_root: Path,
    overlay_ctx: Optional[Tuple[Path, Path, Set[str]]] = None,
) -> Tuple[List[Any], int]:
    from _internal.ast_guard_validator import (
        _collect_structural_loc_violations,
        check_duplicate_defs,
        collect_test_audit_violations,
        find_dead_new_code_violations,
        find_silent_fail_open_violations,
    )

    qd_violations = _collect_quality_diff_violations(
        args, py_items, targets_to_scan, overlay_ctx=overlay_ctx
    )
    qd_violations.extend(_collect_frontend_diff_violations(targets_to_scan, overlay_ctx))
    qd_violations.extend(_collect_allowed_file_violations(args, workspace_root))
    qd_violations.extend(_collect_structural_loc_violations(py_items))
    for py_f, _pre, code in py_items:
        qd_violations.extend(check_duplicate_defs(code, py_f.as_posix()))
    if getattr(args, "audit_tests", False):
        qd_violations.extend(
            collect_test_audit_violations(
                py_items, external_app=bool(getattr(args, "external_app", False))
            )
        )
    if getattr(args, "audit_golfing", False):
        qd_violations.extend(collect_golfing_audit_violations(py_items))
    if _should_run_dead_and_failopen(args):
        sibling_items = _collect_staged_sibling_prod_items(
            args, workspace_root, overlay_ctx=overlay_ctx
        )
        qd_violations.extend(
            find_dead_new_code_violations(
                py_items,
                prod_items=sibling_items,
                workspace_root=workspace_root,
                overlay_ctx=overlay_ctx,
            )
        )
        qd_violations.extend(find_silent_fail_open_violations(py_items))
    qd_violations.extend(_collect_adr_invariant_violations(workspace_root, py_items, overlay_ctx))
    qd_violations = _dedupe_quality_violations(qd_violations)
    if getattr(args, "allow_expansion", False):
        qd_violations = _downgrade_expansion_violations(qd_violations)
    blocking_count = sum(1 for v in qd_violations if v.severity in ("HIGH", "MEDIUM", "CRITICAL"))
    if not args.json:
        _emit_quality_diff_text(qd_violations)
    return qd_violations, blocking_count


def _resolve_pre_codes(
    py_file: Path, code: str, workspace_root: Path, resolve_prod_fn: Any
) -> Tuple[str, str]:
    prod_file, pre_code = resolve_prod_fn(py_file, workspace_root), code
    if prod_file is not None:
        try:
            pre_code = prod_file.read_text(encoding="utf-8-sig")
        except OSError:
            pre_code = code
    in_staging = strip_staging_rel_parts(py_file.resolve().parts)[0] >= 0
    return pre_code, (pre_code if (prod_file is not None or not in_staging) else "")


def _append_quality_payload(
    json_payload: Dict[str, Any], args: Any, qd_blocking: int, qd_violations: List[Any]
) -> None:
    flags = (
        args.quality_diff,
        args.allowed_files,
        getattr(args, "audit_tests", False),
        getattr(args, "audit_golfing", False),
        qd_violations,
    )
    if any(flags):
        json_payload["quality_diff_violations"] = qd_blocking
        json_payload["quality_diff_details"] = [v.model_dump() for v in qd_violations]


def format_compact_violation(
    file_path: str, line: Optional[int], rule: str, symbol: Optional[str], severity: str, msg: str
) -> Dict[str, Any]:
    """Formatta una violazione compatta {file, line, rule, symbol, severity, msg[:180]}."""
    return {
        "file": file_path,
        "line": line,
        "rule": rule,
        "symbol": symbol,
        "severity": severity,
        "msg": (msg or "")[:180],
    }


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deterministic AST Guard Validator & Repo-Map CLI")
    parser.add_argument(
        "target_path",
        nargs="*",
        default=None,
        help="Percorso/i del file o directory Python da scansionare, oppure 'all'",
    )
    parser.add_argument(
        "--target",
        dest="target",
        default=None,
        help="File o directory target da scansionare, oppure 'all'",
    )
    parser.add_argument(
        "--stage-dir",
        dest="stage_dir",
        default=None,
        help="Directory di staging da scansionare (fail-closed rc=2 se inesistente)",
    )
    parser.add_argument(
        "--lane-id",
        dest="lane_id",
        default=None,
        help="Lane ID opzionale per staging isolato (.staging/lanes/<id>)",
    )
    parser.add_argument(
        "--overlay-staging",
        action="store_true",
        help=(
            "Sovrappone i file in .staging/ sulla produzione escludendo i path in "
            ".deleted_files.json"
        ),
    )
    parser.add_argument(
        "--allowed-mutations",
        type=str,
        default="",
        help="Simboli separati da virgola autorizzati a mutare firma",
    )
    parser.add_argument(
        "--quality-diff",
        action="store_true",
        help="Abilita controlli differenziali di complessita, nesting, except, test e frontend",
    )
    parser.add_argument(
        "--allow-expansion",
        action="store_true",
        help="Rende non bloccanti gli avvisi di espansione CC/nesting/LOC in --quality-diff",
    )
    parser.add_argument(
        "--audit-tests",
        action="store_true",
        help="Esegue audit incondizionato Anti-Goodhart/Anti-Megatest su tests/**/test_*.py",
    )
    parser.add_argument(
        "--audit-golfing",
        action="store_true",
        help="Esegue audit incondizionato QD-INDENT-GOLFING su tutti i file Python scansionati",
    )
    parser.add_argument(
        "--external-app",
        action="store_true",
        help="Modalita app esterna per --audit-tests (salta regole Grid-7 Hub)",
    )
    parser.add_argument(
        "--allowed-files",
        type=str,
        default="",
        help="Elenco separato da virgola di pattern consentiti in .staging/",
    )
    parser.add_argument("--json", action="store_true", help="Stampa il report in JSON")
    parser.add_argument(
        "--output-json",
        type=str,
        default=None,
        help="Salva atomicamente il report JSON sul percorso specificato",
    )
    parser.add_argument("--repo-map", action="store_true", help="Genera e stampa la repo map AST")
    parser.add_argument(
        "--root", type=str, default=None, help="Directory radice da analizzare per --repo-map"
    )
    parser.add_argument(
        "--max-tokens", type=int, default=None, help="Budget massimo di token per --repo-map"
    )
    parser.add_argument(
        "--mode",
        type=str,
        default="auto",
        help="Modalita repo-map: auto, mode_c, mode_b, mode_a, *_mode_*",
    )
    parser.add_argument(
        "--snapshot-out",
        "--export",
        dest="snapshot_out",
        type=str,
        default=None,
        help="Esporta snapshot repo-map su file",
    )
    parser.add_argument(
        "--focus-files",
        type=str,
        default="",
        help="Lista di file focali separati da virgola per --repo-map",
    )
    parser.add_argument(
        "--symbol",
        type=str,
        default=None,
        help="Interroga il sottografo AST per un singolo simbolo",
    )
    parser.add_argument(
        "--appsec",
        action="store_true",
        help="Esegue AppSec scan statico, dipendenze FE e scanner esterni",
    )
    parser.add_argument(
        "--polyglot-lint",
        action="store_true",
        help="Esegue suite lint/typecheck polyglot (ruff, mypy, tsc, eslint)",
    )
    parser.add_argument(
        "--strict-appsec",
        action="store_true",
        help="Fail-closed su TOOL_MISSING/UNVERIFIED per AppSec e polyglot-lint",
    )
    return parser


__all__ = [
    "FRONTEND_EXTENSIONS",
    "collect_cli_raw_targets_with_lane",
    "collect_golfing_audit_violations",
    "collect_overlay_frontend_files",
    "expand_py_files_from_targets",
    "format_compact_violation",
    "is_deleted_rel_path",
    "load_deleted_manifest_set",
    "resolve_overlay_roots",
    "resolve_overlay_scan_files",
    "scan_frontend_code",
    "scan_frontend_directory",
]
