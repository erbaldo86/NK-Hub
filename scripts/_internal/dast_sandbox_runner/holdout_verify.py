# [ROLE]: Fail-closed evaluator-profile oracle holdout and asset verifier for Shadow Sandbox.
"""Verifica fail-closed dei holdout dell'oracolo e asset in Shadow Sandbox (profilo evaluator)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from _internal.nk_common import NK_MANDATORY_HUB_LOCKS
from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.oracle_lock import (
    compute_combined_sha256,
    compute_lf_sha256,
    is_valid_sha256_hex,
    scan_directory_lf_hashes,  # noqa: F401
    sha256_eol_matches,
    verify_oracle_lock_manifest,
)
from .holdout_assets import (
    _HUB_MARKER_DIRS,  # noqa: F401
    _LOCK_FILENAMES,
    _PROTECTED_EXACT,  # noqa: F401
    _PROTECTED_PREFIXES,  # noqa: F401
    _check_extra_sb_holdout_files,  # noqa: F401
    _check_oracle_holdout_assets,
    _check_overlay_and_tombstones,
    _check_required_holdout_assets,
    _collect_holdout_pair_errors,  # noqa: F401
    _compare_prod_holdout_file,  # noqa: F401
    _has_nonempty_holdout_dir,  # noqa: F401
    _has_reparse_under,
    _is_external_app_repo,
    _is_full_hub_repo,
    _is_governance_code_path,
    _is_protected_holdout_path,
    _is_regular_test_path,
    _norm_low_set,
    _validate_holdout_json_file,  # noqa: F401
    _validate_suite_dir,  # noqa: F401
)
from .holdout_ast_guard import compare_test_file_anti_weakening


_LOCK_DEFAULT_TARGETS: Dict[str, Path] = {
    "oracle_lock.json": Path("tests"),
    "oracle_lock_holdout.json": Path("nk_tracking/oracle_holdout"),
    "governance_lock.json": Path("scripts"),
}
_LOCK_TARGET_SUFFIXES = (
    "nk_tracking/oracle_holdout",
    "nk_genome/configs/tensor_rsi",
    "scripts/_internal/tensor_rsi",
    "tests/holdout",
    "tests",
    ".agents",
    "scripts",
)


def _resolve_lock_rel_target(lock_name: str, raw_target: Any, root: Path, sb_dir: Path) -> Path:
    """Risolve il percorso relativo base del manifest lock rispetto alla root del workspace."""
    if isinstance(raw_target, str) and raw_target.strip():
        t_path = Path(raw_target.strip())
        for anchor in (root.resolve(), sb_dir.resolve()):
            try:
                if t_path == anchor or t_path.is_relative_to(anchor):
                    return t_path.relative_to(anchor)
            except (OSError, ValueError):
                pass
        t_low = raw_target.replace("\\", "/").rstrip("/").lower()
        if t_low == "oracle_holdout" or t_low.endswith("/oracle_holdout"):
            return Path("nk_tracking/oracle_holdout")
        for suffix in _LOCK_TARGET_SUFFIXES:
            if t_low.endswith(f"/{suffix}") or t_low == suffix:
                return Path(suffix)
        if t_low.endswith(f"/{root.name.lower()}") or t_low.endswith(f"/{sb_dir.name.lower()}"):
            return Path(".")
    return _LOCK_DEFAULT_TARGETS.get(lock_name, Path("."))


def _overlaid_lock_result(
    cand_rel: str,
    *,
    include_all_tests: bool = True,
    overlay_policy_fn: Optional[Callable[[str], List[str]]] = None,
) -> Tuple[int, List[str], List[str]]:
    """Valuta un file bloccato sovrascritto da staging permettendo
    i soli file conformi alla policy."""
    if overlay_policy_fn is not None:
        return 0, [cand_rel], overlay_policy_fn(cand_rel)
    if _is_protected_holdout_path(cand_rel, include_all_tests=include_all_tests):
        return 0, [cand_rel], [f"overlaid_locked_holdout:{cand_rel}"]
    return 0, [cand_rel], []


def _resolve_safe_sb_cand(
    sb_dir: Path,
    sb_resolved: Path,
    rel_target: Path,
    rel_key: str,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[Optional[Path], Optional[str]]:
    is_rep = reparse_check or is_reparse_entry
    raw_rel_sub = rel_target / rel_key
    if _has_reparse_under(sb_dir, raw_rel_sub, reparse_check=is_rep):
        return None, f"reparse_locked:{rel_key}"
    cand = (sb_dir / raw_rel_sub).resolve()
    if cand == sb_resolved or not cand.is_relative_to(sb_resolved):
        return None, f"escaped_lock_path:{rel_key}"
    return (None, f"reparse_locked:{rel_key}") if is_rep(cand) else (cand, None)


def _check_single_locked_entry(
    sb_dir: Path,
    sb_resolved: Path,
    rel_key: str,
    expected_sha: str,
    overlay_set: Set[str],
    deleted_set: Set[str],
    rel_target: Path = Path("tests"),
    *,
    ov_low: Optional[Set[str]] = None,
    del_low: Optional[Set[str]] = None,
    include_all_tests_on_overlay: bool = True,
    overlay_policy_fn: Optional[Callable[[str], List[str]]] = None,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[int, List[str], List[str]]:
    """Valuta un singolo file protetto nel manifest lock rispetto alla sandbox senza blind spot."""
    cand, path_err = _resolve_safe_sb_cand(
        sb_dir, sb_resolved, rel_target, rel_key, reparse_check=reparse_check
    )
    if cand is None or path_err is not None:
        return 0, [], [path_err or f"reparse_locked:{rel_key}"]
    cand_rel = cand.relative_to(sb_resolved).as_posix()
    cand_rel_low = cand_rel.lower()
    if cand_rel_low in (del_low if del_low is not None else _norm_low_set(deleted_set)):
        return 0, [], [f"deleted_locked:{cand_rel}"]
    if cand_rel_low in (ov_low if ov_low is not None else _norm_low_set(overlay_set)):
        return _overlaid_lock_result(
            cand_rel,
            include_all_tests=include_all_tests_on_overlay,
            overlay_policy_fn=overlay_policy_fn,
        )
    if not cand.is_file():
        return 0, [], [f"missing_locked:{cand_rel}"]
    return (
        (1, [], [])
        if sha256_eol_matches(cand, expected_sha)
        else (0, [], [f"modified_locked:{cand_rel}"])
    )


def _check_prod_extra_entries(
    lock_name: str,
    root_res: Path,
    rel_target: Path,
    saved_files: Dict[str, Any],
    saved_comb: str,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Optional[str]:
    """Verifica digest e file su disco per _verify_prod_extra_lock."""
    is_rep = reparse_check or is_reparse_entry
    eff_map: Dict[str, str] = {}
    for raw_k, exp_sha in saved_files.items():
        if not is_valid_sha256_hex(exp_sha):
            return f"Digest non valido in {lock_name} per {raw_k}"
        raw_sub = rel_target / str(raw_k)
        if _has_reparse_under(root_res, raw_sub, reparse_check=is_rep):
            return f"Reparse point vietato in {lock_name}: {raw_k}"
        cand = (root_res / raw_sub).resolve()
        if (
            is_rep(cand)
            or not cand.is_relative_to(root_res)
            or not cand.is_file()
            or not sha256_eol_matches(cand, str(exp_sha))
        ):
            return f"Mismatch produzione in {lock_name}: {raw_k}"
        eff_map[str(raw_k)] = compute_lf_sha256(cand)
    return (
        f"Mismatch combined_sha256 produzione in {lock_name}"
        if compute_combined_sha256(eff_map) != str(saved_comb).lower()
        else None
    )


def _verify_prod_extra_lock(
    lock_name: str,
    prod_lock: Path,
    root: Path,
    lock_data: Dict[str, Any],
    rel_target: Path,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Optional[str]:
    """Verifica l'integrita di un manifest lock aggiuntivo in produzione."""
    is_rep = reparse_check or is_reparse_entry
    if is_rep(prod_lock.parent) or is_rep(prod_lock):
        return f"Reparse point vietato su {lock_name} produzione"
    if lock_name == "governance_lock.json":
        eff_target = (root / "scripts") if rel_target == Path(".") else (root / rel_target)
        res = verify_oracle_lock_manifest(
            prod_lock, eff_target, current_map=None, require_hmac=True
        )
        return _format_prod_extra_err(lock_name, res)
    if rel_target != Path(".") and (root / rel_target).exists():
        res = verify_oracle_lock_manifest(
            prod_lock, root / rel_target, current_map=None, require_hmac=False
        )
        return _format_prod_extra_err(lock_name, res)
    saved_files, saved_comb = lock_data.get("files"), lock_data.get("combined_sha256")
    if not isinstance(saved_files, dict) or not saved_files or not is_valid_sha256_hex(saved_comb):
        return f"Schema non valido in {lock_name} produzione"
    return _check_prod_extra_entries(
        lock_name, root.resolve(), rel_target, saved_files, str(saved_comb), reparse_check=is_rep
    )


def _format_prod_extra_err(lock_name: str, res: Dict[str, Any]) -> Optional[str]:
    """Normalizza il prefisso lock_name nell'errore restituito da verify_oracle_lock_manifest."""
    if res.get("passed"):
        return None
    status_msg = str(res.get("status") or "").replace(
        "oracle_lock", lock_name.removesuffix(".json")
    )
    return f"Integrita {lock_name} produzione fallita: {status_msg}"


def _read_lock_dict_safe(
    lock_p: Path,
    err_prefix: str,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    is_rep = reparse_check or is_reparse_entry
    if is_rep(lock_p.parent) or is_rep(lock_p):
        return None, f"Reparse point vietato su {err_prefix}"
    try:
        data = json.loads(
            lock_p.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook
        )
    except Exception as exc:
        return None, f"JSON corrotto in {err_prefix}: {exc}"
    return (data, None) if isinstance(data, dict) else (None, f"Schema non valido in {err_prefix}")


def _load_and_compare_lock_pair(
    lock_name: str,
    prod_lock: Path,
    sb_lock: Path,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """Carica i manifest lock di produzione e sandbox verificandone l'equivalenza."""
    prod_data, prod_err = _read_lock_dict_safe(
        prod_lock, f"{lock_name} produzione", reparse_check=reparse_check
    )
    if prod_data is None or prod_err:
        return None, [prod_err or f"Schema non valido in {lock_name}"]
    if not isinstance(prod_data.get("files"), dict):
        return None, [f"Schema non valido in {lock_name}"]
    sb_data, sb_err = _read_lock_dict_safe(
        sb_lock, f"{lock_name} sandbox", reparse_check=reparse_check
    )
    if sb_data is None or sb_err:
        return None, [sb_err or f"JSON corrotto in {lock_name} sandbox"]
    errors: List[str] = []
    if (
        sb_data.get("files") != prod_data.get("files")
        or sb_data.get("combined_sha256") != prod_data.get("combined_sha256")
        or sb_data.get("mode") != prod_data.get("mode")
    ):
        errors.append(f"Manifest lock alterato in sandbox: nk_tracking/{lock_name}")
    return prod_data, errors


def _missing_both_locks_result(
    lock_name: str, is_mandatory: bool
) -> Tuple[int, List[str], List[str], List[str], bool]:
    """Restituisce l'esito fail-closed o skip quando il file lock manca in prod e sandbox."""
    if is_mandatory:
        return 0, [], [], [f"Manifest lock obbligatorio mancante: nk_tracking/{lock_name}"], False
    return 0, [], [], [], True


def _verify_prod_lock_integrity(
    lock_name: str,
    prod_lock: Path,
    root: Path,
    lock_data: Dict[str, Any],
    rel_target: Path,
    errors: List[str],
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> bool:
    """Verifica l'integrita del lock lato produzione aggiornando la lista errori."""
    if lock_name != "oracle_lock.json":
        extra_err = _verify_prod_extra_lock(
            lock_name, prod_lock, root, lock_data, rel_target, reparse_check=reparse_check
        )
        if extra_err:
            errors.append(extra_err)
        return extra_err is None
    prod_res = verify_oracle_lock_manifest(prod_lock, root / rel_target, current_map=None)
    if not prod_res.get("passed"):
        errors.append(f"Integrita oracle_lock produzione fallita: {prod_res.get('status')}")
        return False
    return True


def _check_lock_pair_presence(
    lock_name: str,
    prod_lock: Path,
    sb_lock: Path,
    is_mandatory: bool,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Optional[Tuple[int, List[str], List[str], List[str], bool]]:
    is_rep = reparse_check or is_reparse_entry
    if is_rep(prod_lock) or is_rep(sb_lock):
        return 0, [], [], [f"Reparse point vietato su lock: nk_tracking/{lock_name}"], False
    if not prod_lock.is_file() and not sb_lock.is_file():
        return _missing_both_locks_result(lock_name, is_mandatory)
    if not prod_lock.is_file():
        return (
            0,
            [],
            [],
            [f"Manifest lock non autorizzato solo in sandbox: nk_tracking/{lock_name}"],
            False,
        )
    return (
        None
        if sb_lock.is_file()
        else (0, [], [], [f"Manifest lock mancante in sandbox: nk_tracking/{lock_name}"], False)
    )


def _verify_single_lock_manifest(
    lock_name: str,
    root: Path,
    sb_dir: Path,
    overlay_set: Set[str],
    deleted_set: Set[str],
    *,
    is_mandatory: bool = False,
    ov_low: Optional[Set[str]] = None,
    del_low: Optional[Set[str]] = None,
    include_all_tests_on_overlay: bool = True,
    overlay_policy_fn: Optional[Callable[[str], List[str]]] = None,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[int, List[str], List[str], List[str], bool]:
    """Verifica produzione + sandbox di un manifest lock su tutte le voci bloccate."""
    prod_lock, sb_lock = root / "nk_tracking" / lock_name, sb_dir / "nk_tracking" / lock_name
    if (
        early := _check_lock_pair_presence(
            lock_name, prod_lock, sb_lock, is_mandatory, reparse_check=reparse_check
        )
    ) is not None:
        return early

    lock_data, errors = _load_and_compare_lock_pair(
        lock_name, prod_lock, sb_lock, reparse_check=reparse_check
    )
    if lock_data is None:
        return 0, [], [], errors, False

    rel_target = _resolve_lock_rel_target(lock_name, lock_data.get("target"), root, sb_dir)
    prod_ok = _verify_prod_lock_integrity(
        lock_name, prod_lock, root, lock_data, rel_target, errors, reparse_check=reparse_check
    )
    sb_resolved, saved_files = sb_dir.resolve(), lock_data["files"]
    if not saved_files:
        errors.append(f"Mappa files vuota in {lock_name}")
    eff_ov = ov_low if ov_low is not None else _norm_low_set(overlay_set)
    eff_del = del_low if del_low is not None else _norm_low_set(deleted_set)
    verified_count, overlaid, mismatches = 0, [], []
    for rel_key, expected_sha in saved_files.items():
        v, ov, mm = _check_single_locked_entry(
            sb_dir,
            sb_resolved,
            str(rel_key),
            str(expected_sha),
            overlay_set,
            deleted_set,
            rel_target=rel_target,
            ov_low=eff_ov,
            del_low=eff_del,
            include_all_tests_on_overlay=include_all_tests_on_overlay,
            overlay_policy_fn=overlay_policy_fn,
            reparse_check=reparse_check,
        )
        verified_count += v
        overlaid.extend(ov)
        mismatches.extend(mm)
    return verified_count, overlaid, mismatches, errors, prod_ok


def _build_lock_policy_factory(
    root: Path,
    sb_dir: Path,
    allow_governance_overlay: bool,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Callable[[str], Callable[[str], List[str]]]:
    is_rep = reparse_check or is_reparse_entry
    dec_p = root / "DECISIONS.md"
    dec_txt = (
        dec_p.read_text(encoding="utf-8-sig", errors="replace")
        if (not is_rep(dec_p) and dec_p.is_file())
        else ""
    )

    def _oracle_test_policy(cand_rel: str) -> List[str]:
        if _is_protected_holdout_path(cand_rel, include_all_tests=False):
            return [f"overlaid_locked_holdout:{cand_rel}"]
        if not _is_regular_test_path(cand_rel):
            if allow_governance_overlay and _is_governance_code_path(cand_rel):
                return []
            return [f"overlaid_locked_governance:{cand_rel}"]
        prod_f, sb_f = root / cand_rel, sb_dir / cand_rel
        if is_rep(prod_f) or is_rep(sb_f):
            return [f"reparse_locked:{cand_rel}"]
        if not prod_f.is_file() or not sb_f.is_file():
            return [f"holdout_ast_missing_file:{cand_rel}"]
        return compare_test_file_anti_weakening(
            prod_f.read_text(encoding="utf-8-sig", errors="replace"),
            sb_f.read_text(encoding="utf-8-sig", errors="replace"),
            cand_rel,
            decisions_text=dec_txt,
        )

    def _for_lock(lock_name: str) -> Callable[[str], List[str]]:
        if lock_name in (
            "oracle_lock_holdout.json",
            "tests_holdout_lock.json",
            "tensor_rsi_lock.json",
        ):
            return lambda cand_rel: [f"overlaid_locked_holdout:{cand_rel}"]
        if lock_name == "governance_lock.json":
            if not allow_governance_overlay:
                return lambda cand_rel: [f"overlaid_locked_governance:{cand_rel}"]
            return lambda cand_rel: (
                [f"overlaid_locked_holdout:{cand_rel}"]
                if _is_protected_holdout_path(cand_rel, include_all_tests=False)
                else []
            )
        return _oracle_test_policy

    return _for_lock


def _run_all_lock_verifications(
    root: Path,
    sb_dir: Path,
    overlay_set: Set[str],
    deleted_set: Set[str],
    *,
    include_all_tests_on_overlay: bool = True,
    lock_policy_factory: Optional[Callable[[str], Optional[Callable[[str], List[str]]]]] = None,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[int, List[str], List[str], List[str], bool, List[str]]:
    """Esegue la verifica completa su tutti i manifest lock Hub obbligatori e opzionali presenti."""
    verified_count, overlaid_locked, mismatches, errors, checked_locks = 0, [], [], [], []
    prod_oracle_ok = True
    ov_low, del_low = _norm_low_set(overlay_set), _norm_low_set(deleted_set)
    mandatory_set = (
        frozenset(NK_MANDATORY_HUB_LOCKS)
        if _is_full_hub_repo(root)
        else frozenset({"oracle_lock.json"})
    )
    for lock_name in _LOCK_FILENAMES:
        is_mandatory = lock_name in mandatory_set
        if not is_mandatory and not (
            (root / "nk_tracking" / lock_name).is_file()
            or (sb_dir / "nk_tracking" / lock_name).is_file()
        ):
            continue
        checked_locks.append(lock_name)
        pol_fn = lock_policy_factory(lock_name) if lock_policy_factory is not None else None
        vc, ov, mm, lk_errs, p_ok = _verify_single_lock_manifest(
            lock_name,
            root,
            sb_dir,
            overlay_set,
            deleted_set,
            is_mandatory=is_mandatory,
            ov_low=ov_low,
            del_low=del_low,
            include_all_tests_on_overlay=include_all_tests_on_overlay,
            overlay_policy_fn=pol_fn,
            reparse_check=reparse_check,
        )
        verified_count += vc
        overlaid_locked.extend(ov)
        mismatches.extend(mm)
        errors.extend(lk_errs)
        if not p_ok:
            prod_oracle_ok = False
    return (
        verified_count,
        list(dict.fromkeys(overlaid_locked)),
        list(dict.fromkeys(mismatches)),
        errors,
        prod_oracle_ok,
        checked_locks,
    )


def verify_sandbox_holdouts(
    root: Path,
    sb_dir: Path,
    norm_prof: str,
    overlay_files: List[str],
    deleted_applied: List[str],
    *,
    allow_governance_overlay: bool = False,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Dict[str, Any]:
    """Valida holdout protetti, manifest di lock e integrita in profilo evaluator."""
    if norm_prof != "evaluator":
        return {
            "executed": True,
            "passed": False,
            "profile": norm_prof,
            "error": f"--verify-holdout richiede il profilo 'evaluator' (ricevuto: {norm_prof!r})",
            "mismatches": [],
            "overlaid_locked_files": [],
        }
    if (
        _is_external_app_repo(sb_dir, root)
        and not _is_full_hub_repo(root)
        and not (root / "nk_tracking" / "oracle_lock.json").is_file()
    ):
        return {
            "executed": True,
            "passed": True,
            "status": "NOT_APPLICABLE_EXTERNAL_APP",
            "verified_locked_count": 0,
            "overlaid_locked_files": [],
            "mismatches": [],
            "errors": [],
        }

    overlay_set = {p.replace("\\", "/").lstrip("/").lower() for p in overlay_files}
    deleted_set = {p.replace("\\", "/").lstrip("/").lower() for p in deleted_applied}
    errors = (
        _check_required_holdout_assets(sb_dir)
        + _check_overlay_and_tombstones(overlay_set, deleted_applied)
        + _check_oracle_holdout_assets(root, sb_dir)
    )
    pol_factory = _build_lock_policy_factory(
        root, sb_dir, allow_governance_overlay, reparse_check=reparse_check
    )
    vc, overlaid_locked, mismatches, lk_errs, prod_oracle_ok, checked_locks = (
        _run_all_lock_verifications(
            root,
            sb_dir,
            overlay_set,
            deleted_set,
            include_all_tests_on_overlay=False,
            lock_policy_factory=pol_factory,
            reparse_check=reparse_check,
        )
    )
    errors.extend(lk_errs)
    passed = (len(errors) == 0) and (len(mismatches) == 0)
    return {
        "executed": True,
        "passed": passed,
        "profile": norm_prof,
        "prod_oracle_lock_passed": prod_oracle_ok,
        "checked_locks": checked_locks,
        "verified_locked_count": vc,
        "overlaid_locked_count": len(overlaid_locked),
        "overlaid_locked_files": overlaid_locked,
        "mismatches": mismatches,
        "errors": errors,
    }


__all__ = [
    "scan_directory_lf_hashes",
    "verify_sandbox_holdouts",
]
