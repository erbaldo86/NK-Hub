# [ROLE]: Quality-diff AST and frontend code scanner helpers for RSI ecosystem audits.
"""Staged Python quality-diff AST inspection and frontend static audit helpers."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.io import is_lane_container_entry
from _internal.nk_common.paths import strip_staging_rel_parts
from _internal.rsi_convergence_engine import (
    load_staging_deleted_set_impl,
    resolve_effective_staging,
)
from _internal.rsi_convergence_engine.profiles import resolve_audit_staging_dir

FRONTEND_SUFFIXES: Tuple[str, ...] = (".ts", ".tsx", ".js", ".jsx", ".css")
_SKIP_STG_PARTS: Set[str] = {
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    ".git",
    ".venv",
    "venv",
}
_SKIP_PROD_FE_PARTS: Set[str] = _SKIP_STG_PARTS | {".staging", ".mypy_cache", ".wal", "htmlcov"}


def _prepend_agv_staging_path(stg_scripts: Path) -> None:
    if not stg_scripts.is_dir():
        return
    stg_str = str(stg_scripts)
    if stg_str not in sys.path:
        sys.path.insert(0, stg_str)
    internal_pkg = sys.modules.get("_internal")
    if internal_pkg is not None and hasattr(internal_pkg, "__path__"):
        internal_pkg.__path__ = pkgutil.extend_path(internal_pkg.__path__, "_internal")
    agv_pkg = sys.modules.get("_internal.ast_guard_validator")
    cand_dir = str(stg_scripts / "_internal" / "ast_guard_validator")
    if agv_pkg is not None and hasattr(agv_pkg, "__path__") and Path(cand_dir).is_dir():
        cur = list(agv_pkg.__path__)
        if cand_dir not in cur:
            agv_pkg.__path__ = [cand_dir, *cur]


def _load_agv_symbol(
    ws_root: Path,
    mod_name: str,
    attr_name: str,
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Optional[Any]:
    """Carica pigramente un simbolo da _internal.ast_guard_validator."""
    stg_root, _ = resolve_audit_staging_dir(ws_root, lane_id=lane_id, staging_dir=staging_dir)
    _prepend_agv_staging_path(stg_root / "scripts")
    pkg_mod = (
        "_internal.ast_guard_validator"
        if mod_name in ("", "__init__")
        else f"_internal.ast_guard_validator.{mod_name}"
    )
    try:
        return getattr(importlib.import_module(pkg_mod), attr_name, None)
    except ImportError:
        return None


def _make_import_fail_violation(rule_id: str, rel_label: str, symbol_name: str) -> Any:
    return SimpleNamespace(
        rule_id=rule_id,
        severity="HIGH",
        file_path=rel_label,
        line_number=0,
        message=f"Impossibile caricare '{symbol_name}' (fail-closed HIGH).",
    )


def classify_quality_violations(violations: Sequence[Any]) -> Dict[str, Any]:
    """Classifica le violazioni Quality-Diff e Frontend senza doppio conteggio."""
    semantic_drift, high_cnt, med_cnt, low_cnt, messages = 0, 0, 0, 0, []
    for item in violations:
        rid, sev = (
            str(getattr(item, "rule_id", "QD-UNKNOWN")),
            str(getattr(item, "severity", "MEDIUM")).upper(),
        )
        fpath, lineno = (
            str(getattr(item, "file_path", "<target>")),
            int(getattr(item, "line_number", 0) or 0),
        )
        if rid == "QD-SCOPE-CREEP":
            semantic_drift += 1
        elif sev in ("CRITICAL", "HIGH"):
            high_cnt += 1
        elif sev == "MEDIUM":
            med_cnt += 1
        else:
            low_cnt += 1
        loc = f"{fpath}:{lineno}" if lineno > 0 else fpath
        messages.append(f"[{rid}] {loc}: {getattr(item, 'message', '')}")
    return {
        "semantic_drift_findings": semantic_drift,
        "high_findings": high_cnt,
        "medium_findings": med_cnt,
        "low_findings": low_cnt,
        "messages": messages,
    }


def _is_in_staging_root(fpath: Path, staging_dir: Optional[Path]) -> bool:
    if strip_staging_rel_parts(fpath.parts)[0] >= 0:
        return True
    return bool(
        staging_dir is not None and fpath.resolve().is_relative_to(Path(staging_dir).resolve())
    )


def inspect_python_quality_staged(
    fpath: Path,
    baseline_text: str,
    current_text: str,
    rel_label: str,
    ws_root: Path,
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> List[Any]:
    """Applica check_python_quality_diff ai file in staging evitando falsi positivi legacy."""
    if not _is_in_staging_root(fpath, staging_dir):
        return []
    fn = _load_agv_symbol(
        ws_root, "__init__", "check_python_quality_diff", lane_id=lane_id, staging_dir=staging_dir
    )
    return (
        list(fn(baseline_text, current_text, target_file=rel_label))
        if fn
        else [
            _make_import_fail_violation(
                "QD-IMPORT-FAIL", rel_label, "ast_guard_validator.check_python_quality_diff"
            )
        ]
    )


def inspect_frontend_file(
    fpath: Path,
    content: str,
    rel_label: str,
    ws_root: Path,
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> List[Any]:
    """Applica scan_frontend_code stdlib ai file frontend (.ts, .tsx, .js, .jsx, .css)."""
    if fpath.suffix.lower() not in FRONTEND_SUFFIXES:
        return []
    fn = _load_agv_symbol(
        ws_root, "cli_helpers", "scan_frontend_code", lane_id=lane_id, staging_dir=staging_dir
    )
    return (
        list(fn(content, rel_label))
        if fn
        else [
            _make_import_fail_violation(
                "FE-IMPORT-FAIL", rel_label, "ast_guard_validator.cli_helpers.scan_frontend_code"
            )
        ]
    )


def _scan_staged_entry(
    root: Path,
    stg_root: Path,
    fpath: Path,
    viols: List[Any],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> int:
    rel_p = fpath.relative_to(stg_root)
    rel_posix, ext = rel_p.as_posix(), fpath.suffix.lower()
    if ext == ".py":
        post, prod_c = fpath.read_text(encoding="utf-8-sig", errors="replace"), root / rel_p
        pre = prod_c.read_text(encoding="utf-8-sig", errors="replace") if prod_c.is_file() else ""
        viols.extend(
            inspect_python_quality_staged(
                fpath,
                pre,
                post,
                rel_posix,
                root,
                lane_id=lane_id,
                staging_dir=staging_dir or stg_root,
            )
        )
        return 1
    if ext in FRONTEND_SUFFIXES:
        viols.extend(
            inspect_frontend_file(
                fpath,
                fpath.read_text(encoding="utf-8-sig", errors="replace"),
                rel_posix,
                root,
                lane_id=lane_id,
                staging_dir=staging_dir or stg_root,
            )
        )
        return 1
    return 0


def _collect_staged_entry_if_active(
    fpath: Path,
    stg_root: Path,
    root: Path,
    viols: List[Any],
    exclude_lanes: Optional[bool] = None,
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Optional[Tuple[int, str, Optional[Path]]]:
    """Restituisce (files_checked_delta, rel_posix, scope_file) se il file staging e attivo."""
    if not fpath.is_file():
        return None
    rel_parts = fpath.relative_to(stg_root).parts
    is_base_stg = (stg_root.name == ".staging") if exclude_lanes is None else bool(exclude_lanes)
    if (is_base_stg and rel_parts and is_lane_container_entry(rel_parts)) or any(
        part in _SKIP_STG_PARTS for part in rel_parts
    ):
        return None
    rel_posix, scope_fp = (
        fpath.relative_to(stg_root).as_posix(),
        (fpath if fpath.name != ".gitkeep" else None),
    )
    return (
        _scan_staged_entry(root, stg_root, fpath, viols, lane_id=lane_id, staging_dir=staging_dir),
        rel_posix,
        scope_fp,
    )


def _collect_staged_quality_violations(
    root: Path,
    stg_root: Path,
    exclude_lanes: Optional[bool] = None,
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Tuple[int, Set[str], List[Path], List[Any]]:
    viols, files_checked, staged_rels, scope_files = [], 0, set(), []
    if not stg_root.is_dir():
        return files_checked, staged_rels, scope_files, viols
    for fpath in sorted(stg_root.rglob("*")):
        if (
            res := _collect_staged_entry_if_active(
                fpath,
                stg_root,
                root,
                viols,
                exclude_lanes=exclude_lanes,
                lane_id=lane_id,
                staging_dir=staging_dir,
            )
        ) is None:
            continue
        checked_d, rel_posix, scope_fp = res
        files_checked += checked_d
        staged_rels.add(rel_posix)
        if scope_fp is not None:
            scope_files.append(scope_fp)
    return files_checked, staged_rels, scope_files, viols


def _scan_prod_frontend(
    root: Path,
    staged_rels: Set[str],
    deleted_rels: Set[str],
    viols: List[Any],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> int:
    checked = 0
    if not root.is_dir():
        return 0
    for fpath in sorted(root.rglob("*")):
        if not fpath.is_file() or fpath.suffix.lower() not in FRONTEND_SUFFIXES:
            continue
        rel_p = fpath.relative_to(root)
        if any(
            part in _SKIP_PROD_FE_PARTS or part.startswith("tmp_pytest") for part in rel_p.parts
        ):
            continue
        rel_posix = rel_p.as_posix()
        if rel_posix not in staged_rels and rel_posix not in deleted_rels:
            checked += 1
            viols.extend(
                inspect_frontend_file(
                    fpath,
                    fpath.read_text(encoding="utf-8-sig", errors="replace"),
                    rel_posix,
                    root,
                    lane_id=lane_id,
                    staging_dir=staging_dir,
                )
            )
    return checked


def _normalize_allowed_patterns(allowed_files: Optional[Union[str, Sequence[str]]]) -> List[str]:
    if isinstance(allowed_files, str):
        return [p.strip() for p in allowed_files.split(",") if p.strip()]
    return [str(p).strip() for p in (allowed_files or []) if str(p).strip()]


def _resolve_stg_and_deleted(
    root: Path, lane_id: Optional[str], staging_dir: Optional[Path]
) -> Tuple[Path, bool, Set[str]]:
    stg_root = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    excl_lanes = lane_id is None and staging_dir is None and stg_root.name == ".staging"
    deleted_rels = (
        load_staging_deleted_set_impl(root, lane_id=lane_id, staging_dir=staging_dir)
        if stg_root.is_dir()
        else set()
    )
    return stg_root, excl_lanes, deleted_rels


def audit_quality_and_frontend_impl(
    root: Path,
    allowed_files: Optional[Union[str, Sequence[str]]] = None,
    scan_prod_frontend: bool = False,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Scansiona .staging/ (e prod frontend se richiesto) con Quality-Diff AST e --allowed-files."""
    stg_root, excl_lanes, deleted_rels = _resolve_stg_and_deleted(root, lane_id, staging_dir)
    patterns = _normalize_allowed_patterns(allowed_files)
    if not stg_root.is_dir() and not scan_prod_frontend and not patterns:
        return {
            "passed": True,
            "skipped": True,
            "files_checked": 0,
            "semantic_drift_findings": 0,
            "high_findings": 0,
            "medium_findings": 0,
            "low_findings": 0,
            "violations": [],
        }
    files_checked, staged_rels, scope_files, viols = _collect_staged_quality_violations(
        root, stg_root, exclude_lanes=excl_lanes, lane_id=lane_id, staging_dir=staging_dir
    )
    if scan_prod_frontend:
        files_checked += _scan_prod_frontend(
            root, staged_rels, deleted_rels, viols, lane_id=lane_id, staging_dir=staging_dir
        )
    if patterns:
        allowed_fn = _load_agv_symbol(
            root, "__init__", "check_allowed_files", lane_id=lane_id, staging_dir=staging_dir
        )
        if allowed_fn is None:
            viols.append(
                _make_import_fail_violation(
                    "QD-IMPORT-FAIL", ".staging", "ast_guard_validator.check_allowed_files"
                )
            )
        elif stg_root.is_dir():
            viols.extend(list(allowed_fn(scope_files, stg_root, patterns)))
    b = classify_quality_violations(viols)
    return {
        "passed": not b["messages"],
        "skipped": False,
        "files_checked": files_checked,
        "semantic_drift_findings": b["semantic_drift_findings"],
        "high_findings": b["high_findings"],
        "medium_findings": b["medium_findings"],
        "low_findings": b["low_findings"],
        "violations": b["messages"],
    }


def _build_qd_dispatch_kwargs(
    qd_params: Any,
    allowed_files: Optional[Union[str, Sequence[str]]],
    eff_prod: bool,
    lane_id: Optional[str],
    staging_dir: Optional[Path],
) -> Dict[str, Any]:
    has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in qd_params.values())
    kw: Dict[str, Any] = (
        {"allowed_files": allowed_files, "scan_prod_frontend": eff_prod}
        if (has_var or "allowed_files" in qd_params)
        else {}
    )
    for k, v in (("lane_id", lane_id), ("staging_dir", staging_dir)):
        if v is not None and (has_var or k in qd_params):
            kw[k] = v
    return kw


def dispatch_quality_frontend_audit_ext(
    root: Path,
    allowed_files: Optional[Union[str, Sequence[str]]],
    scan_prod_frontend: bool,
    profile: str,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Invoca audit_quality_and_frontend propagando allowed_files, frontend e lane/staging."""
    eff_prod = bool(scan_prod_frontend or profile == "ui_ux_rsi")
    try:
        qd_params = inspect.signature(audit_quality_and_frontend_impl).parameters
    except (TypeError, ValueError):
        qd_params = {}
    kw = _build_qd_dispatch_kwargs(qd_params, allowed_files, eff_prod, lane_id, staging_dir)
    return (
        audit_quality_and_frontend_impl(root, **kw) if kw else audit_quality_and_frontend_impl(root)
    )


__all__ = [
    "FRONTEND_SUFFIXES",
    "_SKIP_PROD_FE_PARTS",
    "_SKIP_STG_PARTS",
    "_build_qd_dispatch_kwargs",
    "_collect_staged_entry_if_active",
    "_collect_staged_quality_violations",
    "_is_in_staging_root",
    "_load_agv_symbol",
    "_make_import_fail_violation",
    "_normalize_allowed_patterns",
    "_prepend_agv_staging_path",
    "_resolve_stg_and_deleted",
    "_scan_prod_frontend",
    "_scan_staged_entry",
    "audit_quality_and_frontend_impl",
    "classify_quality_violations",
    "dispatch_quality_frontend_audit_ext",
    "inspect_frontend_file",
    "inspect_python_quality_staged",
]
