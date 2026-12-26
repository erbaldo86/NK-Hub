# [ROLE]: Canonical ASTGuardValidator orchestrator, cached AST parsing, and signature checks.
"""Classe canonica ASTGuardValidator e helper per classi, firme, cache AST e JSON atomico."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.ast_guard_validator import (
    PROTECTED_SECURITY_ANCHORS,
    FunctionSignatureSnapshot,
    GuardViolation,
    ValidationReport,
    ViolationType,
    _normalize_type_annotation,
    _resolve_local_import_roots,
    _resolve_prod_import_roots,
    _resolve_target_path,
)
from _internal.ast_guard_validator.sast_checker import SASTConstructChecker
from _internal.ast_guard_validator.scope_checker import ScopeIntegrityChecker
from _internal.ast_guard_validator.signature_collector import (
    SignatureCollector,
    _resolve_local_import_exports,
    validate_pydantic_catalog_records,
)
from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.paths import strip_staging_rel_parts

try:
    from _internal.nk_common.nvme_base_cache import get_repo_snapshot_cache
except ImportError:  # pragma: no cover
    import _internal.nk_common as _nk_common_pkg

    _stg_common_dir = str(Path(__file__).resolve().parent.parent / "nk_common")
    if hasattr(_nk_common_pkg, "__path__") and _stg_common_dir not in _nk_common_pkg.__path__:
        _nk_common_pkg.__path__.insert(0, _stg_common_dir)
    from _internal.nk_common.nvme_base_cache import get_repo_snapshot_cache


def parse_ast_cached(
    code: str, filename: str = "<string>"
) -> Tuple[Optional[ast.AST], Optional[SyntaxError]]:
    """Esegue il parsing AST tramite RepoSnapshotCache condiviso evitando parse duplicati."""
    cache = get_repo_snapshot_cache()
    return cache.parse_source_cached(code, filename=filename)


def load_file_ast_cached(
    file_path: Path,
) -> Tuple[Optional[ast.AST], Optional[SyntaxError]]:
    """Legge e parsa un file .py tramite RepoSnapshotCache condiviso."""
    cache = get_repo_snapshot_cache()
    try:
        _, tree, syn_err = cache.get_text_and_ast(file_path)
        return tree, syn_err
    except OSError as exc:
        return None, SyntaxError(str(exc))


def _is_public_or_protected(short_name: str, full_key: str) -> bool:
    """True per simboli pubblici, dunder o ancore di sicurezza protette."""
    if not short_name.startswith("_"):
        return True
    is_dunder = short_name.startswith("__") and short_name.endswith("__")
    is_protected = (
        short_name in PROTECTED_SECURITY_ANCHORS or full_key in PROTECTED_SECURITY_ANCHORS
    )
    return is_dunder or is_protected


def _is_pytest_test_module(target_file: str) -> bool:
    """True per moduli test_*.py o *_test.py collocati sotto tests/."""
    parts = [p for p in str(target_file or "").replace("\\", "/").lower().split("/") if p]
    base = parts[-1] if parts else ""
    return (
        "tests" in parts[:-1]
        and base.endswith(".py")
        and (base.startswith("test_") or base.endswith("_test.py"))
    )


def _should_skip_signature_check(
    name: str,
    short_name: str,
    allowed_mutations: Set[str],
    target_file: str,
) -> bool:
    """Esenta simboli autorizzati, privati non protetti e funzioni/classi test_* in tests/."""
    if name in allowed_mutations or short_name in allowed_mutations:
        return True
    if not _is_public_or_protected(short_name, name):
        return True
    return _is_pytest_test_module(target_file) and (
        short_name.startswith("test_") or name.split(".", 1)[0].startswith("Test")
    )


def _check_single_class_bases(
    cls_key: str,
    pre_bases: List[str],
    post_class_bases: Dict[str, List[str]],
    violations: List[GuardViolation],
) -> None:
    if cls_key not in post_class_bases:
        violations.append(
            GuardViolation(
                violation_type=ViolationType.UNAUTHORIZED_DELETION,
                symbol_name=cls_key,
                message=(
                    f"Public class '{cls_key}' was deleted without explicit "
                    "authorization in allowed_mutations."
                ),
            )
        )
        return
    short_name = cls_key.split(".")[-1]
    post_bases = post_class_bases[cls_key]
    pre_effective = [b for b in pre_bases if b != "object" and b != f"_Core{short_name}"]
    post_effective = [b for b in post_bases if b != "object"]
    missing_bases = [b for b in pre_effective if b not in post_effective]
    if missing_bases:
        violations.append(
            GuardViolation(
                violation_type=ViolationType.SIGNATURE_MUTATION,
                symbol_name=cls_key,
                message=(
                    f"Base class(es) {missing_bases} removed or altered for class "
                    f"'{cls_key}'. Expected {pre_bases}, got {post_bases}"
                ),
            )
        )


def verify_classes_impl(
    pre_class_bases: Dict[str, List[str]],
    post_class_bases: Dict[str, List[str]],
    allowed_mutations: Set[str],
    violations: List[GuardViolation],
    target_file: str = "<target>",
) -> None:
    """Verifica che classi pubbliche e relative basi non subiscano rimozioni non autorizzate."""
    is_test_mod = _is_pytest_test_module(target_file)
    for cls_key, pre_bases in pre_class_bases.items():
        short_name = cls_key.split(".")[-1]
        if cls_key in allowed_mutations or short_name in allowed_mutations:
            continue
        if not _is_public_or_protected(short_name, cls_key):
            continue
        if is_test_mod and short_name.startswith("Test"):
            continue
        _check_single_class_bases(cls_key, pre_bases, post_class_bases, violations)


def _check_sig_pos_args(
    name: str,
    pre_sig: FunctionSignatureSnapshot,
    post_sig: FunctionSignatureSnapshot,
    violations: List[GuardViolation],
) -> None:
    pre_n = len(pre_sig.pos_args)
    post_n = len(post_sig.pos_args)
    pre_req = pre_n - pre_sig.defaults_count
    post_req = post_n - post_sig.defaults_count
    is_compat = (
        post_n >= pre_n
        and post_sig.pos_args[:pre_n] == pre_sig.pos_args
        and post_req <= pre_req
        and post_sig.defaults_count >= pre_sig.defaults_count
    )
    if is_compat:
        return
    if pre_sig.pos_args != post_sig.pos_args:
        violations.append(
            GuardViolation(
                violation_type=ViolationType.SIGNATURE_MUTATION,
                symbol_name=name,
                message=(
                    f"Positional arguments changed for '{name}'. "
                    f"Expected {pre_sig.pos_args}, got {post_sig.pos_args}"
                ),
            )
        )
    elif pre_sig.defaults_count != post_sig.defaults_count:
        violations.append(
            GuardViolation(
                violation_type=ViolationType.SIGNATURE_MUTATION,
                symbol_name=name,
                message=(
                    f"Default parameter count changed for '{name}'. "
                    f"Expected {pre_sig.defaults_count}, got {post_sig.defaults_count}"
                ),
            )
        )


def _check_sig_kw_args(
    name: str,
    pre_sig: FunctionSignatureSnapshot,
    post_sig: FunctionSignatureSnapshot,
    violations: List[GuardViolation],
) -> None:
    pre_kw_set = set(pre_sig.kwonly_args)
    post_kw_set = set(post_sig.kwonly_args)
    new_kw = post_kw_set - pre_kw_set
    post_kw_def_set = set(post_sig.kwonly_with_defaults)
    pre_kw_def_set = set(pre_sig.kwonly_with_defaults)
    is_kwonly_compatible = (
        pre_kw_set.issubset(post_kw_set)
        and pre_kw_def_set.issubset(post_kw_def_set)
        and new_kw.issubset(post_kw_def_set)
        and post_sig.kw_defaults_count >= pre_sig.kw_defaults_count
    )
    if not is_kwonly_compatible:
        violations.append(
            GuardViolation(
                violation_type=ViolationType.SIGNATURE_MUTATION,
                symbol_name=name,
                message=(
                    f"Keyword-only arguments changed for '{name}'. "
                    f"Expected {pre_sig.kwonly_args}, got {post_sig.kwonly_args}"
                ),
            )
        )
    if pre_sig.kwarg != post_sig.kwarg:
        violations.append(
            GuardViolation(
                violation_type=ViolationType.SIGNATURE_MUTATION,
                symbol_name=name,
                message=(
                    f"Variadic keyword (**kwargs) changed for '{name}'. "
                    f"Expected {pre_sig.kwarg!r}, got {post_sig.kwarg!r}"
                ),
            )
        )


def _check_sig_annotations(
    name: str,
    pre_sig: FunctionSignatureSnapshot,
    post_sig: FunctionSignatureSnapshot,
    violations: List[GuardViolation],
) -> None:
    for arg_name, pre_ann in pre_sig.annotations.items():
        post_ann = post_sig.annotations.get(arg_name)
        if _normalize_type_annotation(post_ann) != _normalize_type_annotation(pre_ann):
            violations.append(
                GuardViolation(
                    violation_type=ViolationType.TYPE_MISMATCH,
                    symbol_name=f"{name}:{arg_name}",
                    message=(
                        f"Type annotation for parameter '{arg_name}' altered in '{name}'. "
                        f"Expected '{pre_ann}', got '{post_ann}'"
                    ),
                )
            )
    if pre_sig.return_annotation is not None and _normalize_type_annotation(
        pre_sig.return_annotation
    ) != _normalize_type_annotation(post_sig.return_annotation):
        violations.append(
            GuardViolation(
                violation_type=ViolationType.TYPE_MISMATCH,
                symbol_name=f"{name}:return",
                message=(
                    f"Return type annotation altered for '{name}'. "
                    f"Expected '{pre_sig.return_annotation}', got '{post_sig.return_annotation}'"
                ),
            )
        )


def verify_signatures_impl(
    pre_sigs: Dict[str, FunctionSignatureSnapshot],
    post_sigs: Dict[str, FunctionSignatureSnapshot],
    allowed_mutations: Set[str],
    violations: List[GuardViolation],
    target_file: str = "<target>",
) -> None:
    """Verifica conservazione firme, default, variadici e annotazioni di tipo."""
    for name, pre_sig in pre_sigs.items():
        if _should_skip_signature_check(name, pre_sig.name, allowed_mutations, target_file):
            continue
        if name not in post_sigs:
            violations.append(
                GuardViolation(
                    violation_type=ViolationType.UNAUTHORIZED_DELETION,
                    symbol_name=name,
                    message=(
                        f"Function/Method '{name}' was deleted without explicit "
                        "authorization in allowed_mutations."
                    ),
                )
            )
            continue

        post_sig = post_sigs[name]
        if pre_sig.is_async != post_sig.is_async:
            violations.append(
                GuardViolation(
                    violation_type=ViolationType.SIGNATURE_MUTATION,
                    symbol_name=name,
                    message=(
                        f"Async modifier altered for '{name}'. "
                        f"Pre: is_async={pre_sig.is_async}, Post: is_async={post_sig.is_async}"
                    ),
                )
            )
        if pre_sig.posonly_args != post_sig.posonly_args:
            violations.append(
                GuardViolation(
                    violation_type=ViolationType.SIGNATURE_MUTATION,
                    symbol_name=name,
                    message=(
                        f"Positional-only arguments changed for '{name}'. "
                        f"Expected {pre_sig.posonly_args}, got {post_sig.posonly_args}"
                    ),
                )
            )
        _check_sig_pos_args(name, pre_sig, post_sig, violations)
        if pre_sig.vararg != post_sig.vararg:
            violations.append(
                GuardViolation(
                    violation_type=ViolationType.SIGNATURE_MUTATION,
                    symbol_name=name,
                    message=(
                        f"Variadic positional (*args) changed for '{name}'. "
                        f"Expected {pre_sig.vararg!r}, got {post_sig.vararg!r}"
                    ),
                )
            )
        _check_sig_kw_args(name, pre_sig, post_sig, violations)
        _check_sig_annotations(name, pre_sig, post_sig, violations)


def _resolve_production_counterpart(py_file: Path, workspace_root: Path) -> Optional[Path]:
    """Individua il file di produzione corrispondente se py_file risiede in .staging/."""
    resolved = py_file.resolve()
    idx, rel_parts, _lane = strip_staging_rel_parts(resolved.parts)
    if idx >= 0 and rel_parts:
        effective_root = Path(*resolved.parts[:idx]) if idx > 0 else workspace_root
        prod_cand = effective_root.joinpath(*rel_parts)
        if prod_cand.exists() and prod_cand.is_file() and prod_cand != resolved:
            return prod_cand
        fallback_cand = workspace_root.joinpath(*rel_parts)
        if fallback_cand.exists() and fallback_cand.is_file() and fallback_cand != resolved:
            return fallback_cand
    return None


def _write_json_atomic(out_path: Path, payload: Dict[str, Any]) -> None:
    """Persiste atomicamente il report JSON delegando a nk_common.io.atomic_write_json."""
    ok, err = atomic_write_json(
        out_path,
        payload,
        indent=2,
        ensure_ascii=False,
        ensure_parent=True,
    )
    if not ok:
        raise OSError(err or f"Atomic JSON write failed for {out_path}")


def _compute_visited_set(target_file: str, prod_only: bool = False) -> Set[Path]:
    """Costruisce il set visited iniziale per evitare cicli di auto-importazione."""
    if not target_file or target_file.startswith("<"):
        return set()
    res_t = _resolve_target_path(target_file)
    if prod_only:
        idx, rel, _lane = strip_staging_rel_parts(res_t.parts)
        if idx >= 0 and rel:
            prod_t = Path(*res_t.parts[:idx]).joinpath(*rel) if idx > 0 else Path(*rel)
            return {prod_t}
    return {res_t}


def _resolve_pre_exports(
    pre_tree: Optional[ast.AST],
    pre_collector: SignatureCollector,
    target_file: str,
) -> None:
    """Risolve i re-export di pre_collector in isolamento stretto sui soli path di produzione."""
    if pre_tree is None:
        return
    pre_roots, pre_cur_dir = _resolve_prod_import_roots(target_file)
    if not pre_roots:
        return
    _resolve_local_import_exports(
        pre_tree,
        pre_collector,
        pre_roots,
        pre_cur_dir,
        skip_unparse=False,
        visited=_compute_visited_set(target_file, prod_only=True),
        cache={},
    )


class ASTGuardValidator:
    """Validatore principale che coordina purezza sintattica, firme, classi e integrita scope."""

    PROTECTED_SECURITY_ANCHORS = PROTECTED_SECURITY_ANCHORS

    def __init__(self, allowed_mutations: Optional[Set[str]] = None) -> None:
        if isinstance(allowed_mutations, str):
            self.allowed_mutations: Set[str] = {
                s.strip() for s in allowed_mutations.split(",") if s.strip()
            }
        elif allowed_mutations is not None:
            self.allowed_mutations = {str(s).strip() for s in allowed_mutations if str(s).strip()}
        else:
            self.allowed_mutations = set()

    @classmethod
    def validate_pydantic_catalog_records(
        cls, records: List[Dict[str, Any]], model_cls: Any
    ) -> Dict[str, Any]:
        """Delega il Pre-Flight Schema Grounding in RAM su una collezione di record."""
        return validate_pydantic_catalog_records(records, model_cls)

    @classmethod
    def _syntax_error_violation(cls, se: Optional[Exception], stage_label: str) -> GuardViolation:
        err = se if se is not None else SyntaxError("parse failure")
        return GuardViolation(
            violation_type=ViolationType.SYNTAX_ERROR,
            symbol_name=None,
            line_number=getattr(err, "lineno", None),
            column=getattr(err, "offset", None),
            message=f"SyntaxError in {stage_label}: {getattr(err, 'msg', str(err))}",
            diff_context=getattr(err, "text", None),
            severity="CRITICAL",
        )

    @classmethod
    def _parse_sast_tree_or_error(
        cls, code: str, target_file: str, tree: Optional[ast.AST]
    ) -> Tuple[Optional[ast.AST], List[GuardViolation]]:
        if tree is not None:
            return tree, []
        parsed, err = parse_ast_cached(code, target_file)
        if parsed is None:
            return None, [cls._syntax_error_violation(err, target_file)]
        return parsed, []

    @classmethod
    def check_sast_constructs(
        cls,
        code: str,
        target_file: str = "<target>",
        tree: Optional[ast.AST] = None,
    ) -> List[GuardViolation]:
        """Scansiona l'AST in modalita fail-closed riusando un eventuale AST gia parsato."""
        parsed_tree, syntax_errs = cls._parse_sast_tree_or_error(code, target_file, tree)
        if parsed_tree is None:
            return syntax_errs
        sast_checker = SASTConstructChecker(target_file=target_file)
        sast_checker.visit(parsed_tree)
        return sast_checker.violations

    @classmethod
    def validate_code_edit(
        cls,
        pre_code: str,
        post_code: str,
        allowed_mutations: Optional[Set[str]] = None,
        target_file: str = "<target>",
    ) -> ValidationReport:
        """Esegue la suite completa di guardie AST sulla trasformazione del codice."""
        violations: List[GuardViolation] = []
        allowed = allowed_mutations or set()

        if pre_code == post_code:
            post_tree = cls._parse_or_report(post_code, "post_edit", violations)
            pre_tree = post_tree
        else:
            pre_tree = cls._parse_or_report(pre_code, "pre_edit", violations)
            post_tree = cls._parse_or_report(post_code, "post_edit", violations)

        if post_tree is None:
            return ValidationReport(
                is_valid=False,
                pre_symbol_count=0,
                post_symbol_count=0,
                violations=violations,
                metrics={
                    "fatal_syntax_error": True,
                    "syntax_clean": False,
                    "total_violations": len(violations),
                    "sast_violations_count": len(violations),
                },
            )

        post_collector = SignatureCollector()
        if pre_code == post_code:
            post_collector.skip_unparse = True  # type: ignore[attr-defined]
        post_collector.visit(post_tree)

        if pre_code != post_code:
            _search_roots, _cur_dir = _resolve_local_import_roots(target_file)
            if _search_roots:
                _resolve_local_import_exports(
                    post_tree,
                    post_collector,
                    _search_roots,
                    _cur_dir,
                    skip_unparse=False,
                    visited=_compute_visited_set(target_file, prod_only=False),
                    cache={},
                )

        if pre_code == post_code:
            pre_collector = post_collector
        else:
            pre_collector = SignatureCollector()
            if pre_tree:
                pre_collector.visit(pre_tree)
                _resolve_pre_exports(pre_tree, pre_collector, target_file)
            cls._verify_classes(
                pre_collector.class_bases,
                post_collector.class_bases,
                allowed,
                violations,
                target_file=target_file,
            )
            cls._verify_signatures(
                pre_collector.signatures,
                post_collector.signatures,
                allowed,
                violations,
                target_file=target_file,
            )

        checker = ScopeIntegrityChecker(global_names=post_collector.defined_globals)
        checker.visit(post_tree)
        violations.extend(checker.violations)

        sast_checker = SASTConstructChecker(target_file=target_file)
        sast_checker.visit(post_tree)
        sast_violations = sast_checker.sast_violations
        violations.extend(sast_violations)

        diff_line_count = cls._compute_diff_line_count(pre_code, post_code)

        is_valid = len(violations) == 0
        syntax_err_count = sum(
            1 for v in violations if v.violation_type == ViolationType.SYNTAX_ERROR
        )

        return ValidationReport(
            is_valid=is_valid,
            pre_symbol_count=len(pre_collector.signatures) + len(pre_collector.classes),
            post_symbol_count=len(post_collector.signatures) + len(post_collector.classes),
            violations=violations,
            metrics={
                "diff_line_count": diff_line_count,
                "total_violations": len(violations),
                "sast_violations_count": len(sast_violations) + syntax_err_count,
                "sast_violations": [v.message for v in sast_violations],
                "syntax_clean": syntax_err_count == 0,
                "pre_functions": len(pre_collector.signatures),
                "post_functions": len(post_collector.signatures),
                "pre_classes": len(pre_collector.classes),
                "post_classes": len(post_collector.classes),
            },
        )

    @classmethod
    def _compute_diff_line_count(cls, pre_code: str, post_code: str) -> int:
        if pre_code == post_code:
            return 0
        pre_lines = pre_code.splitlines()
        post_lines = post_code.splitlines()
        return sum(1 for a, b in zip(pre_lines, post_lines) if a != b) + abs(
            len(post_lines) - len(pre_lines)
        )

    @classmethod
    def _parse_or_report(
        cls, code: str, stage: str, violations: List[GuardViolation]
    ) -> Optional[ast.AST]:
        parsed, err = parse_ast_cached(code, f"<{stage}>")
        if parsed is None:
            violations.append(cls._syntax_error_violation(err, stage))
            return None
        return parsed

    @classmethod
    def _verify_classes(
        cls,
        pre_class_bases: Dict[str, List[str]],
        post_class_bases: Dict[str, List[str]],
        allowed_mutations: Set[str],
        violations: List[GuardViolation],
        target_file: str = "<target>",
    ) -> None:
        verify_classes_impl(
            pre_class_bases,
            post_class_bases,
            allowed_mutations,
            violations,
            target_file=target_file,
        )

    @classmethod
    def _verify_signatures(
        cls,
        pre_sigs: Dict[str, FunctionSignatureSnapshot],
        post_sigs: Dict[str, FunctionSignatureSnapshot],
        allowed_mutations: Set[str],
        violations: List[GuardViolation],
        target_file: str = "<target>",
    ) -> None:
        verify_signatures_impl(
            pre_sigs, post_sigs, allowed_mutations, violations, target_file=target_file
        )


__all__ = [
    "ASTGuardValidator",
    "load_file_ast_cached",
    "parse_ast_cached",
    "verify_classes_impl",
    "verify_signatures_impl",
]
