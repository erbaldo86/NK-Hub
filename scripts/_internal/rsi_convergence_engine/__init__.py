# -*- coding: utf-8 -*-
"""Package core RSI Convergence Engine: costanti, overlay, lazy bridge, conflict AST e benchmark gate."""

from __future__ import annotations

import ast
import importlib
import importlib.util
import inspect
import json
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry
from _internal.nk_common.nvme_base_cache import get_repo_snapshot_cache
from _internal.nk_common.paths import (
    reconfigure_streams as _nk_reconfigure_streams,
    resolve_scripts_dir,
    resolve_staging_dir,
    resolve_workspace_root,
    strip_staging_rel_parts,
)
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

_scripts_dir = Path(resolve_scripts_dir(__file__))
_workspace_root = Path(resolve_workspace_root(__file__))

for _p in (_workspace_root, _workspace_root / "scripts", _workspace_root / ".staging" / "scripts", _scripts_dir):
    if _p.exists() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
if str(_scripts_dir) in sys.path:
    sys.path.remove(str(_scripts_dir))
sys.path.insert(0, str(_scripts_dir))

_IPC_LOCK = threading.Lock()
_IPC_CACHE: Dict[str, Any] = {}
_HOOKS: Dict[str, Callable[..., Any]] = {}
_FALLBACK_STATE: Dict[str, Any] = {
    "reconfigured": False, "hsm_loaded": False, "hsm_cls": None,
    "agv_loaded": False, "agv_cls": None, "ste100_fn": None, "grounding_fn": None,
}
MODE_ITERATION_CAPS: Dict[str, int] = {
    "mode_d": 0, "d": 0, "discovery": 0, "mode_c": 2, "c": 2, "vibe": 2,
    "mode_b": 3, "b": 3, "fast": 3, "mode_a": 4, "a": 4, "sovereign": 4,
}
VIBE_SCAN_SUFFIXES: Tuple[str, ...] = (".py", ".md", ".json", ".ts", ".tsx", ".js", ".jsx", ".css")
EXCLUDED_SCAN_DIRS: Set[str] = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".staging",
    ".pytest_cache", "NK_External_Projects", "NK_Hub", "01_Agenti_Skill_e_Regole", "nk_docs_and_setup",
}
_TELEMETRY_LOCK = threading.Lock()
_FILE_AST_CACHE: Dict[Tuple[str, int, int], Tuple[str, Optional[ast.AST]]] = {}
_OP_MAP: Dict[type, str] = {
    ast.Eq: "EQ", ast.Is: "EQ", ast.NotEq: "NEQ", ast.IsNot: "NEQ",
    ast.Gt: "GT", ast.GtE: "GTE", ast.Lt: "LT", ast.LtE: "LTE",
}
_FLIP_OP_MAP: Dict[str, str] = {"EQ": "EQ", "NEQ": "NEQ", "GT": "LT", "GTE": "LTE", "LT": "GT", "LTE": "GTE"}


def _load_ipc_contract_tuple() -> Tuple[Any, Any, Any]:
    try:
        from schemas.nk_ipc_contracts import RSIDefectVector as _vec, RSIIterationRecord as _rec, RSISessionReport as _rep
    except ImportError:
        from scripts.schemas.nk_ipc_contracts import RSIDefectVector as _vec, RSIIterationRecord as _rec, RSISessionReport as _rep
    return _vec, _rec, _rep


def _get_ipc_contracts() -> Tuple[Any, Any, Any]:
    """Carica pigramente i contratti Pydantic RSI."""
    if "RSIDefectVector" in _IPC_CACHE:
        return _IPC_CACHE["RSIDefectVector"], _IPC_CACHE["RSIIterationRecord"], _IPC_CACHE["RSISessionReport"]
    with _IPC_LOCK:
        if "RSIDefectVector" not in _IPC_CACHE:
            _vec, _rec, _rep = _load_ipc_contract_tuple()
            _IPC_CACHE.update({"RSIDefectVector": _vec, "RSIIterationRecord": _rec, "RSISessionReport": _rep})
        return _IPC_CACHE["RSIDefectVector"], _IPC_CACHE["RSIIterationRecord"], _IPC_CACHE["RSISessionReport"]


def __getattr__(name: str) -> Any:
    """Risolve pigramente i contratti RSI Pydantic al primo accesso."""
    if name in ("RSIDefectVector", "DefectVector"):
        return _get_ipc_contracts()[0]
    if name == "RSIIterationRecord":
        return _get_ipc_contracts()[1]
    if name == "RSISessionReport":
        return _get_ipc_contracts()[2]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _get_cached_file_and_ast(file_path: Path) -> Tuple[str, Optional[ast.AST]]:
    """Restituisce (source_text, ast_tree) delegando a RepoSnapshotCache condivisa."""
    resolved = file_path.resolve()
    st = resolved.stat()
    key = (str(resolved), int(st.st_mtime_ns), int(st.st_size))
    if key in _FILE_AST_CACHE:
        return _FILE_AST_CACHE[key]
    source_text, ast_tree, _ = get_repo_snapshot_cache().get_text_and_ast(resolved)
    _FILE_AST_CACHE[key] = (source_text, ast_tree)
    return source_text, ast_tree


def _strip_leading_prefix(clean: str, prefix: str, allow_strip: bool) -> Tuple[str, bool]:
    if allow_strip and clean.startswith(prefix):
        return clean[len(prefix) :].lstrip("/"), True
    return clean, False


def _strip_root_and_staging_prefix(clean: str, prefix: str, can_strip_prod: bool, is_stg: bool) -> Tuple[str, bool]:
    """Rimuove un ciclo di prefisso root o .staging/ da clean restituendo (clean, stripped)."""
    clean, stripped = _strip_leading_prefix(clean, prefix, can_strip_prod)
    if not stripped and is_stg:
        c_idx, c_rel, _c_lane = strip_staging_rel_parts(tuple(clean.split("/")))
        if c_idx == 0:
            return "/".join(c_rel).lstrip("/"), True
    return clean, stripped


def normalize_rel_for_root(root: Path, rel_path: str) -> str:
    """Normalizza un path relativo rimuovendo prefissi duplicati NK_Hub/ (fix P0-02)."""
    clean = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    while clean.startswith("./"):
        clean = clean[2:].lstrip("/")
    resolved_root = Path(root).resolve()
    stg_idx, _rel, _lane = strip_staging_rel_parts(resolved_root.parts)
    is_stg = resolved_root.name == ".staging" or stg_idx >= 0
    prod_root = Path(*resolved_root.parts[:stg_idx]) if stg_idx >= 0 else resolved_root
    prefix = f"{prod_root.name}/" if prod_root.name else ""
    can_strip_prod = bool(prefix) and (prod_root.name == "NK_Hub" or not (prod_root / prod_root.name).is_dir())
    while clean:
        clean, stripped = _strip_root_and_staging_prefix(clean, prefix, can_strip_prod, is_stg)
        if not stripped:
            break
    return clean


def _parse_deleted_manifest_rels(deleted_manifest: Path) -> Set[str]:
    """Legge .deleted_files.json tramite parser SSOT tas_ssot_io in modo fail-safe."""
    if not deleted_manifest.is_file():
        return set()
    try:
        items = parse_deleted_files_manifest(deleted_manifest)
    except (OSError, ValueError):
        return set()
    return {str(item).strip().replace("\\", "/").lstrip("/") for item in items if item is not None and str(item).strip()}


def _should_include_md_entry(
    md_p: Path, base_dir: Path, excluded_dirs: Set[str], deleted_rels: Set[str], clean_sub: str
) -> Optional[str]:
    """Restituisce rel_inside se md_p e attivo ed escluso da deleted_rels/lanes."""
    if not md_p.is_file():
        return None
    rel_inside = md_p.relative_to(base_dir).as_posix()
    rel_parts = Path(rel_inside).parts
    if base_dir.name == ".staging" and rel_parts and is_lane_container_entry(rel_parts):
        return None
    full_rel = f"{clean_sub}/{rel_inside}" if clean_sub else rel_inside
    if any(part in excluded_dirs for part in rel_parts) or full_rel in deleted_rels:
        return None
    return rel_inside


def _scan_md_tree(base_dir: Path, recursive: bool, excluded_dirs: Set[str], deleted_rels: Set[str], clean_sub: str) -> Dict[str, Path]:
    """Raccoglie file Markdown da una directory escludendo cartelle ignorate e rimossi."""
    out: Dict[str, Path] = {}
    if not base_dir.is_dir():
        return out
    iterator = base_dir.rglob("*.md") if recursive else base_dir.glob("*.md")
    for md_p in sorted(iterator):
        rel_inside = _should_include_md_entry(md_p, base_dir, excluded_dirs, deleted_rels, clean_sub)
        if rel_inside is not None:
            out[rel_inside] = md_p
    return out


def resolve_effective_staging(root: Path, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Path:
    """Risolve staging_dir esplicito (es. NVMe eval) oppure .staging/[lanes/<id>/]."""
    if staging_dir is not None:
        raw_p = Path(staging_dir)
        if is_reparse_entry(raw_p):
            raise OSError(f"Reparse point vietato su staging_dir: {raw_p}")
        return raw_p.resolve()
    return resolve_staging_dir(root, lane_id=lane_id)[0]


def _collect_overlay_md_files(
    root: Path, rel_subdir: str, recursive: bool = True, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> List[Path]:
    """Unisce i file Markdown di produzione con gli override presenti in .staging/."""
    resolved_root = Path(root).resolve()
    clean_sub = normalize_rel_for_root(resolved_root, rel_subdir).strip("/")
    stg_idx, _r, _l = strip_staging_rel_parts(resolved_root.parts)
    is_stg = resolved_root.name == ".staging" or stg_idx >= 0
    prod_root = Path(*resolved_root.parts[:stg_idx]) if stg_idx >= 0 else resolved_root
    stg_root = resolved_root if is_stg else resolve_effective_staging(prod_root, lane_id=lane_id, staging_dir=staging_dir)
    prod_base, stg_base = (prod_root / clean_sub if clean_sub else prod_root), (stg_root / clean_sub if clean_sub else stg_root)
    deleted_rels = _parse_deleted_manifest_rels(stg_root / ".deleted_files.json")
    overlay_map = _scan_md_tree(prod_base, recursive, EXCLUDED_SCAN_DIRS, deleted_rels, clean_sub)
    if stg_base.resolve() != prod_base.resolve():
        overlay_map.update(_scan_md_tree(stg_base, recursive, EXCLUDED_SCAN_DIRS - {".staging"}, set(), clean_sub))
    return [overlay_map[k] for k in sorted(overlay_map.keys())]


def _is_excluded_rel_path(path: Path, base_root: Path) -> bool:
    """Verifica se il percorso relativo a base_root attraversa directory escluse."""
    try:
        rel_parts = path.relative_to(base_root).parts
    except ValueError:
        rel_parts = path.parts
    return any(part in EXCLUDED_SCAN_DIRS for part in rel_parts)


def resolve_candidate_impl(root: Path, rel_path: str, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Path:
    """Risolve un file privilegiando .staging/ senza duplicare il prefisso NK_Hub/ (P0-02)."""
    norm_rel = normalize_rel_for_root(root, rel_path)
    stg_dir = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    for cand in (stg_dir / norm_rel, root / norm_rel):
        if cand.exists():
            return cand
    if root.name == ".staging" and (root.parent / norm_rel).exists():
        return root.parent / norm_rel
    return root / norm_rel


def load_staging_deleted_set_impl(root: Path, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Set[str]:
    """Carica i percorsi relativi destinati a cancellazione da .staging/.deleted_files.json."""
    base = Path(root)
    stg_dir = resolve_effective_staging(base, lane_id=lane_id, staging_dir=staging_dir) if (staging_dir is not None or lane_id is not None or base.name != ".staging") else base
    return _parse_deleted_manifest_rels(stg_dir / ".deleted_files.json")


def register_lazy_hooks(
    *, reconfigure_fn: Callable[[], None], hsm_fn: Callable[[], Any], agv_fn: Callable[[], Any],
    ste100_fn: Callable[[], Callable[..., Dict[str, Any]]], grounding_fn: Callable[[], Optional[Callable[..., Dict[str, Any]]]],
) -> None:
    """Registra i callback lazy della facciata RSI."""
    _HOOKS.update({"reconfigure": reconfigure_fn, "hsm": hsm_fn, "agv": agv_fn, "ste100": ste100_fn, "grounding": grounding_fn})


def _import_first_attr(candidates: Tuple[Tuple[str, str], ...]) -> Any:
    for mod_name, attr_name in candidates:
        try:
            mod = importlib.import_module(mod_name)
            if hasattr(mod, attr_name):
                return getattr(mod, attr_name)
        except ImportError:
            continue
    return None


def fallback_load_ntt_module(scripts_dir: Optional[Path] = None, workspace_root: Optional[Path] = None) -> Any:
    """Carica esplicitamente scripts/nk_transcript_tools.py in assenza della facciata."""
    s_dir, ws_root = Path(scripts_dir or _scripts_dir), Path(workspace_root or _workspace_root)
    for cand in (s_dir / "nk_transcript_tools.py", ws_root / ".staging" / "scripts" / "nk_transcript_tools.py", ws_root / "scripts" / "nk_transcript_tools.py"):
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("_rsi_nk_transcript_tools_fallback", cand)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
    return None


def get_reconfigure_streams() -> None:
    if callable(fn := _HOOKS.get("reconfigure")):
        fn()
    elif not _FALLBACK_STATE["reconfigured"]:
        _nk_reconfigure_streams()
        _FALLBACK_STATE["reconfigured"] = True


def _direct_load_hsm_cls() -> Any:
    if not _FALLBACK_STATE["hsm_loaded"]:
        _FALLBACK_STATE["hsm_loaded"] = True
        _FALLBACK_STATE["hsm_cls"] = _import_first_attr((
            ("_internal.healing_snapshot_rollback", "HealingSnapshotManager"),
            ("healing_snapshot_rollback", "HealingSnapshotManager"),
            ("scripts.healing_snapshot_rollback", "HealingSnapshotManager"),
        ))
    return _FALLBACK_STATE["hsm_cls"]


def get_healing_snapshot_manager_cls() -> Any:
    return fn() if callable(fn := _HOOKS.get("hsm")) else _direct_load_hsm_cls()


def _direct_load_agv_cls() -> Any:
    if not _FALLBACK_STATE["agv_loaded"]:
        _FALLBACK_STATE["agv_loaded"] = True
        _FALLBACK_STATE["agv_cls"] = _import_first_attr((("ast_guard_validator", "ASTGuardValidator"), ("scripts.ast_guard_validator", "ASTGuardValidator")))
    return _FALLBACK_STATE["agv_cls"]


def get_ast_guard_validator() -> Any:
    return fn() if callable(fn := _HOOKS.get("agv")) else _direct_load_agv_cls()


def _direct_load_ste100_fn() -> Callable[..., Dict[str, Any]]:
    if _FALLBACK_STATE["ste100_fn"] is None:
        res = _import_first_attr((("nk_transcript_tools", "verify_ste100_compliance"), ("scripts.nk_transcript_tools", "verify_ste100_compliance")))
        if res is None and (mod := fallback_load_ntt_module()):
            res = getattr(mod, "verify_ste100_compliance", None)
        if res is None:
            raise RuntimeError("SSOT nk_transcript_tools.verify_ste100_compliance non disponibile.")
        _FALLBACK_STATE["ste100_fn"] = res
    return _FALLBACK_STATE["ste100_fn"]


def get_ste100_validator() -> Callable[..., Dict[str, Any]]:
    return fn() if callable(fn := _HOOKS.get("ste100")) else _direct_load_ste100_fn()


def _direct_load_grounding_fn() -> Optional[Callable[..., Dict[str, Any]]]:
    if _FALLBACK_STATE["grounding_fn"] is None:
        res = _import_first_attr((("nk_transcript_tools", "verify_report_grounding"), ("scripts.nk_transcript_tools", "verify_report_grounding")))
        if res is None and (mod := fallback_load_ntt_module()):
            res = getattr(mod, "verify_report_grounding", None)
        _FALLBACK_STATE["grounding_fn"] = res
    return _FALLBACK_STATE["grounding_fn"]


def get_report_grounding_validator() -> Optional[Callable[..., Dict[str, Any]]]:
    return fn() if callable(fn := _HOOKS.get("grounding")) else _direct_load_grounding_fn()


def facade_get_cached_attr(facade_ns: Dict[str, Any], flag_key: str, val_key: str, getter: Callable[[], Any]) -> Any:
    """Helper stateless per mantenere CC=1 e nesting=0 nelle funzioni della facciata."""
    if flag_key and facade_ns.get(flag_key):
        return facade_ns.get(val_key)
    if not flag_key and facade_ns.get(val_key) is not None:
        return facade_ns[val_key]
    val = getter()
    facade_ns[val_key] = val
    if flag_key:
        facade_ns[flag_key] = True
    return val


def facade_ensure_exports_loaded(facade_ns: Dict[str, Any], export_map: Dict[str, Tuple[str, str]], **hook_fns: Any) -> Dict[str, Any]:
    """Registra hook e popola gli export della facciata preservando CC=1 lato facciata."""
    if not facade_ns.get("_HOOKS_REGISTERED"):
        register_lazy_hooks(**hook_fns)
        facade_ns["_HOOKS_REGISTERED"] = True
    if not facade_ns.get("_EXPORTS_LOADED"):
        for exp_name, (mod_path, attr_name) in export_map.items():
            facade_ns[exp_name] = getattr(importlib.import_module(mod_path), attr_name)
        facade_ns["_EXPORTS_LOADED"] = True
    return facade_ns


def _parse_single_assertion_ast(raw_stmt: str) -> Optional[ast.expr]:
    """Estrae l'espressione booleana da una stringa 'assert ...' o espressione Python."""
    cleaned = (raw_stmt or "").strip()
    if not cleaned:
        return None
    try:
        mod = ast.parse(cleaned)
    except SyntaxError:
        return None
    if not mod.body:
        return None
    stmt = mod.body[0]
    return stmt.test if isinstance(stmt, ast.Assert) else (stmt.value if isinstance(stmt, ast.Expr) else None)


def _extract_lhs_op_rhs(expr_node: ast.expr) -> Optional[Tuple[str, str, bool, Any]]:
    """Normalizza un confronto o espressione booleana in (lhs, op, is_lit_rhs, rhs)."""
    if isinstance(expr_node, ast.UnaryOp) and isinstance(expr_node.op, ast.Not):
        return (ast.unparse(expr_node.operand).strip(), "EQ", True, False)
    if isinstance(expr_node, ast.Compare) and len(expr_node.ops) == 1 and len(expr_node.comparators) == 1:
        op_kind = _OP_MAP.get(type(expr_node.ops[0]))
        if op_kind is None:
            return None
        left_n, right_n = expr_node.left, expr_node.comparators[0]
        try:
            return (ast.unparse(left_n).strip(), op_kind, True, ast.literal_eval(right_n))
        except (ValueError, SyntaxError):
            pass
        try:
            return (ast.unparse(right_n).strip(), _FLIP_OP_MAP[op_kind], True, ast.literal_eval(left_n))
        except (ValueError, SyntaxError):
            return (ast.unparse(left_n).strip(), op_kind, False, ast.unparse(right_n).strip())
    return (ast.unparse(expr_node).strip(), "EQ", True, True)


def _literals_strictly_distinct(val_a: Any, val_b: Any) -> bool:
    if isinstance(val_a, bool) or isinstance(val_b, bool):
        return True if type(val_a) is not type(val_b) else (val_a is not val_b)
    if val_a is None or val_b is None:
        return val_a is not val_b
    return bool(val_a != val_b)


def _numeric_bounds_disjoint(op_a: str, val_a: float, op_b: str, val_b: float) -> bool:
    if op_a == "EQ":
        cmp_map = {"GT": val_a > val_b, "GTE": val_a >= val_b, "LT": val_a < val_b, "LTE": val_a <= val_b}
        return (not cmp_map[op_b]) if op_b in cmp_map else False
    if op_b == "EQ":
        return _numeric_bounds_disjoint(op_b, val_b, op_a, val_a)
    if op_a in ("GT", "GTE") and op_b in ("LT", "LTE"):
        return val_a > val_b or (val_a == val_b and not (op_a == "GTE" and op_b == "LTE"))
    if op_b in ("GT", "GTE") and op_a in ("LT", "LTE"):
        return _numeric_bounds_disjoint(op_b, val_b, op_a, val_a)
    return False


def _safe_numeric_disjoint(op_a: str, rhs_a: Any, op_b: str, rhs_b: Any) -> bool:
    try:
        return _numeric_bounds_disjoint(op_a, float(rhs_a), op_b, float(rhs_b))
    except OverflowError:
        return False


def _is_literal_conflict(op_a: str, rhs_a: Any, op_b: str, rhs_b: Any) -> bool:
    if op_a == "EQ" and op_b == "EQ":
        return _literals_strictly_distinct(rhs_a, rhs_b)
    if (op_a, op_b) in (("EQ", "NEQ"), ("NEQ", "EQ")):
        return not _literals_strictly_distinct(rhs_a, rhs_b)
    is_num = isinstance(rhs_a, (int, float)) and not isinstance(rhs_a, bool) and isinstance(rhs_b, (int, float)) and not isinstance(rhs_b, bool)
    return is_num and _safe_numeric_disjoint(op_a, rhs_a, op_b, rhs_b)


def _detect_assertion_epistemic_conflict(assertion_a: str, assertion_b: str) -> str:
    """Analizza deterministicamente via AST se due asserzioni congelate sono incompatibili."""
    expr_a, expr_b = _parse_single_assertion_ast(assertion_a), _parse_single_assertion_ast(assertion_b)
    norm_a = _extract_lhs_op_rhs(expr_a) if expr_a is not None else None
    norm_b = _extract_lhs_op_rhs(expr_b) if expr_b is not None else None
    if norm_a is None or norm_b is None:
        return "UNRESOLVED_CONFLICT"
    lhs_a, op_a, is_lit_a, rhs_a = norm_a
    lhs_b, op_b, is_lit_b, rhs_b = norm_b
    if lhs_a != lhs_b:
        return "CONSISTENT_NO_CONFLICT"
    if not (is_lit_a and is_lit_b):
        has_sym_diff = (op_a, op_b) in (("EQ", "NEQ"), ("NEQ", "EQ")) and rhs_a == rhs_b
        return "HALT_EPISTEMIC_CONFLICT" if has_sym_diff else "CONSISTENT_NO_CONFLICT"
    return "HALT_EPISTEMIC_CONFLICT" if _is_literal_conflict(op_a, rhs_a, op_b, rhs_b) else "CONSISTENT_NO_CONFLICT"


def _has_auto_test_files(root: Path, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> bool:
    stg_root = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    return any(cand.is_dir() and any(cand.rglob("test_*.py")) for cand in (root / "tests", stg_root / "tests"))


def _build_injected_check(test_report: Dict[str, Any], counts: Tuple[int, int, int, int, int]) -> Dict[str, Any]:
    from _internal.rsi_convergence_engine.report_sanitizers import _BENCH_COV_KEYS, injected_check_passed_ext

    b_passed, b_failed, b_skipped, b_xfailed, b_desel = counts
    raw_tot = test_report.get("tests_total", max(0, b_passed + b_failed + b_skipped))
    rep_ok, b_total_i = injected_check_passed_ext(counts, raw_tot)
    bench_cov = {k: test_report[k] for k in _BENCH_COV_KEYS if k in test_report and test_report[k] is not None}
    return {
        "executed": True, "injected": True, "passed": rep_ok, "tests_passed": b_passed, "tests_failed": b_failed,
        "tests_skipped": b_skipped, "xfailed_count": b_xfailed, "deselected_count": b_desel, "tests_total": b_total_i,
        **bench_cov, "details": f"Injected test report: {b_passed}/{b_total_i} passed, {b_skipped} skipped, {b_xfailed} xfailed, {b_desel} deselected.",
    }


def _evaluate_injected_test_report(test_report: Dict[str, Any], measured_components: List[str], checks: Dict[str, Any], violations: List[str]) -> Tuple[int, int, int]:
    """Valuta un test_report iniettato rifiutando status='', campi None o non finiti."""
    from _internal.rsi_convergence_engine.report_sanitizers import parse_injected_counts_ext

    valid, bad_label, counts = parse_injected_counts_ext(test_report)
    if not valid or counts is None:
        violations.append(f"Injected test_report incompleto o status invalido ({bad_label}).")
        checks["benchmark_suite"] = {"executed": False, "injected": True, "passed": False, "tests_passed": 0, "tests_failed": 1, "tests_skipped": 0, "xfailed_count": 0, "deselected_count": 0, "tests_total": 0}
        return 1, 0, 0
    measured_components.append("benchmark_suite")
    chk = _build_injected_check(test_report, counts)
    checks["benchmark_suite"] = chk
    if not chk["passed"]:
        violations.append(chk["details"])
    return int(counts[1]), int(counts[0]), int(chk["tests_total"])


def _eval_injected_or_block_strict(
    test_report: Dict[str, Any], strict_verify: bool, allow_injected_in_strict: bool,
    measured_components: List[str], unmeasured_components: List[str], checks: Dict[str, Any], violations: List[str],
) -> Tuple[int, int, int]:
    if strict_verify and not allow_injected_in_strict:
        violations.append("test_report iniettato non consentito con verifica strict CLI.")
        checks["benchmark_suite"] = {"executed": False, "injected": True, "passed": False, "tests_passed": 0, "tests_failed": 1, "tests_skipped": 0, "tests_total": 0}
        unmeasured_components.append("benchmark_suite")
        return 1, 0, 0
    return _evaluate_injected_test_report(test_report, measured_components, checks, violations)


def _build_bench_opt_kw(params: Any, lane_id: Optional[str], staging_dir: Optional[Path], with_coverage: bool) -> Dict[str, Any]:
    has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    opts: Dict[str, Any] = {}
    for k, v in (("lane_id", lane_id), ("staging_dir", staging_dir), ("with_coverage", True if with_coverage else None)):
        if v is not None and (has_kw or k in params):
            opts[k] = v
    return opts


def _call_bench_suite(engine: Any, target: str, root: Path, lane_id: Optional[str], staging_dir: Optional[Path], with_coverage: bool = False) -> Dict[str, Any]:
    kw: Dict[str, Any] = {"root_dir": root}
    try:
        params = inspect.signature(engine.run_benchmark_suite).parameters
    except (TypeError, ValueError):
        params = {}
    kw.update(_build_bench_opt_kw(params, lane_id, staging_dir, with_coverage))
    return engine.run_benchmark_suite(target, **kw)


def _run_suite_with_strict_fallback(engine: Any, root: Path, benchmark_suite: Optional[str], strict_verify: bool, has_tests: bool, violations: List[str], lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, with_coverage: bool = False) -> Dict[str, Any]:
    stg_root = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    prod_tests = root / "tests"
    default_dir = prod_tests if prod_tests.is_dir() else (stg_root / "tests")
    bench_res = _call_bench_suite(engine, benchmark_suite or str(default_dir), root, lane_id, staging_dir, with_coverage=with_coverage)
    if strict_verify and benchmark_suite and not bench_res.get("executed_pytest", False) and has_tests:
        violations.append(bench_res.get("details", "Benchmark suite priva di pytest reale."))
        bench_res = _call_bench_suite(engine, str(default_dir), root, lane_id, staging_dir, with_coverage=with_coverage)
        bench_res["strict_fallback_pytest"] = True
    return bench_res


def evaluate_benchmark_suite_gate(
    engine: Any, root: Path, test_report: Optional[Dict[str, Any]], benchmark_suite: Optional[str],
    should_run_pytest: bool, strict_verify: bool, measured_components: List[str], unmeasured_components: List[str],
    checks: Dict[str, Any], violations: List[str], allow_injected_in_strict: bool = True,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, with_coverage: bool = False,
) -> Tuple[int, int, int]:
    """Valuta test_report o suite pytest (CLI strict blocca test_report iniettato)."""
    if isinstance(test_report, dict):
        return _eval_injected_or_block_strict(test_report, strict_verify, allow_injected_in_strict, measured_components, unmeasured_components, checks, violations)
    has_tests = _has_auto_test_files(root, lane_id=lane_id, staging_dir=staging_dir)
    if not (benchmark_suite or should_run_pytest or (strict_verify and has_tests)):
        unmeasured_components.append("benchmark_suite")
        if strict_verify:
            violations.append(f"Nessuna suite di test misurata in modalita --strict-verify per '{root}'.")
        return 0, 0, 0
    bench_res = _run_suite_with_strict_fallback(engine, root, benchmark_suite, strict_verify, has_tests, violations, lane_id=lane_id, staging_dir=staging_dir, with_coverage=with_coverage)
    checks["benchmark_suite"] = bench_res
    target_bucket = measured_components if (bench_res.get("executed_pytest", False) or bench_res.get("executed", False)) else unmeasured_components
    target_bucket.append("benchmark_suite")
    if not bench_res["passed"]:
        violations.append(bench_res["details"])
    return int(bench_res.get("tests_failed", 0)), int(bench_res.get("tests_passed", 0)), int(bench_res.get("tests_total", 0))


constants = sys.modules[__name__]
sys.modules.setdefault("_internal.rsi_convergence_engine.constants", sys.modules[__name__])
