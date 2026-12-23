"""Verifica fail-closed dei holdout dell'oracolo e asset in Shadow Sandbox (profilo evaluator)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from _internal.nk_common import NK_LOCK_FILENAMES, NK_MANDATORY_HUB_LOCKS
from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.project_layout import resolve_project_layout
from _internal.nk_common.oracle_lock import (
    compute_combined_sha256, compute_lf_sha256, is_valid_sha256_hex,
    scan_directory_lf_hashes, sha256_eol_matches, verify_oracle_lock_manifest,  # noqa: F401
)
from .holdout_ast_guard import compare_test_file_anti_weakening

_LOCK_FILENAMES: Tuple[str, ...] = NK_LOCK_FILENAMES
_PROTECTED_EXACT = frozenset(
    {*(f"nk_tracking/{name.lower()}" for name in NK_LOCK_FILENAMES)}
    | {"nk_tracking/oracle_holdout", "nk_tracking/benchmark_suite", "tests/evals", "tests/evals/skill_golden_eval_set.json", "tests/conftest.py"}
)
_PROTECTED_PREFIXES = ("nk_tracking/benchmark_suite/", "nk_tracking/oracle_holdout/", "tests/holdout/")
_HUB_MARKER_DIRS = ((".agents", "skills"), ("tests", "evals"), ("nk_tracking", "benchmark_suite"), ("nk_tracking", "oracle_holdout"))


def _is_external_app_repo(sb_dir: Path, root: Optional[Path] = None) -> bool:
    """True per repo app esterne prive di asset holdout Hub-only."""
    roots = (sb_dir, root) if root is not None else (sb_dir,)
    return any(resolve_project_layout(r)["is_external_app"] for r in roots) and not any(
        r.joinpath(*p).is_dir() for r in roots for p in _HUB_MARKER_DIRS
    )


def _has_nonempty_holdout_dir(oh_dir: Path) -> bool:
    """True se la directory oracle_holdout esiste e contiene almeno un file."""
    return oh_dir.is_dir() and any(p.is_file() for p in oh_dir.rglob("*"))


def _validate_suite_dir(suite_dir: Path, has_oh: bool) -> List[str]:
    """Verifica i file JSON in benchmark_suite senza richiedere tasks_v1.json se ci sono altri JSON o oracle_holdout."""
    errors: List[str] = []
    if not suite_dir.is_dir():
        if not has_oh:
            errors.append("Directory mancante: nk_tracking/benchmark_suite o nk_tracking/oracle_holdout")
        return errors
    json_suites = sorted(suite_dir.glob("*.json"))
    if not json_suites:
        if not has_oh:
            errors.append("Nessun benchmark JSON presente in nk_tracking/benchmark_suite")
        return errors
    for js_file in json_suites:
        try:
            json.loads(js_file.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            errors.append(f"Benchmark JSON corrotto ({js_file.name}): {exc}")
    return errors


def _check_required_holdout_assets(sb_dir: Path) -> List[str]:
    """Verifica esistenza e leggibilita JSON degli asset holdout in sandbox."""
    errors: List[str] = []
    lock_file = sb_dir / "nk_tracking" / "oracle_lock.json"
    eval_file = sb_dir / "tests" / "evals" / "skill_golden_eval_set.json"
    suite_dir = sb_dir / "nk_tracking" / "benchmark_suite"
    oh_dir = sb_dir / "nk_tracking" / "oracle_holdout"

    if not lock_file.is_file():
        errors.append("Asset holdout mancante: nk_tracking/oracle_lock.json")
    else:
        try:
            data = json.loads(lock_file.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
                errors.append("Schema non valido per nk_tracking/oracle_lock.json")
        except Exception as exc:
            errors.append(f"JSON corrotto in nk_tracking/oracle_lock.json: {exc}")
    if _is_external_app_repo(sb_dir):
        return errors

    if not eval_file.is_file():
        errors.append("Asset holdout mancante: tests/evals/skill_golden_eval_set.json")
    else:
        try:
            json.loads(eval_file.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            errors.append(f"JSON corrotto in tests/evals/skill_golden_eval_set.json: {exc}")

    errors.extend(_validate_suite_dir(suite_dir, _has_nonempty_holdout_dir(oh_dir)))
    return errors


def _is_protected_holdout_path(raw_path: str, include_all_tests: bool) -> bool:
    """Verifica se raw_path ricade in asset holdout protetti o benchmark_suite."""
    norm = raw_path.replace("\\", "/").lstrip("/").lower()
    if norm in _PROTECTED_EXACT or norm.startswith(_PROTECTED_PREFIXES):
        return True
    return norm.startswith("tests/" if include_all_tests else "tests/evals/")


def _validate_holdout_json_file(sf: Path, rel: str) -> Optional[str]:
    """Verifica il parsing JSON UTF-8-SIG di un file oracle_holdout."""
    try:
        json.loads(sf.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return f"JSON corrotto in nk_tracking/oracle_holdout/{rel}: {exc}"
    return None


def _compare_prod_holdout_file(pf: Path, prod_oh: Path, sb_oh: Path) -> Tuple[str, Optional[str]]:
    """Confronta un singolo asset oracle_holdout di produzione con la sandbox."""
    rel = pf.relative_to(prod_oh).as_posix()
    sf = sb_oh / rel
    if not sf.is_file():
        return rel, f"Asset oracle_holdout mancante in sandbox: nk_tracking/oracle_holdout/{rel}"
    if not sha256_eol_matches(sf, compute_lf_sha256(pf)):
        return rel, f"Asset oracle_holdout alterato in sandbox: nk_tracking/oracle_holdout/{rel}"
    if sf.suffix.lower() == ".json":
        return rel, _validate_holdout_json_file(sf, rel)
    return rel, None


def _check_extra_sb_holdout_files(
    sb_files: List[Path], sb_oh: Path, prod_rels: Set[str], prod_exists: bool
) -> List[str]:
    """Segnala asset oracle_holdout inattesi o corrotti presenti solo in sandbox."""
    errors: List[str] = []
    for sf in sb_files:
        rel = sf.relative_to(sb_oh).as_posix()
        if rel in prod_rels:
            continue
        if prod_exists:
            errors.append(f"Asset oracle_holdout non autorizzato in sandbox: nk_tracking/oracle_holdout/{rel}")
        elif sf.suffix.lower() == ".json":
            err = _validate_holdout_json_file(sf, rel)
            if err:
                errors.append(err)
    return errors


def _collect_holdout_pair_errors(prod_oh: Path, sb_oh: Path, prod_exists: bool) -> List[str]:
    """Confronta file di produzione e sandbox in oracle_holdout mantenendo CC ridotto."""
    prod_files = [pf for pf in sorted(prod_oh.rglob("*")) if pf.is_file()] if prod_exists else []
    sb_files = [sf for sf in sorted(sb_oh.rglob("*")) if sf.is_file()]
    errors: List[str] = []
    if prod_exists and not prod_files:
        errors.append("Directory holdout vuota in produzione: nk_tracking/oracle_holdout")
    if not sb_files:
        errors.append("Directory holdout vuota in sandbox: nk_tracking/oracle_holdout")
    prod_rels: Set[str] = set()
    for pf in prod_files:
        rel, err = _compare_prod_holdout_file(pf, prod_oh, sb_oh)
        prod_rels.add(rel)
        if err:
            errors.append(err)
    errors.extend(_check_extra_sb_holdout_files(sb_files, sb_oh, prod_rels, prod_exists))
    return errors


def _check_oracle_holdout_assets(root: Path, sb_dir: Path) -> List[str]:
    """Verifica nk_tracking/oracle_holdout quando presente o quando benchmark_suite e assente."""
    prod_oh, sb_oh = root / "nk_tracking" / "oracle_holdout", sb_dir / "nk_tracking" / "oracle_holdout"
    suite_dir = sb_dir / "nk_tracking" / "benchmark_suite"
    has_suite = suite_dir.is_dir() and any(suite_dir.glob("*.json"))
    prod_exists = prod_oh.is_dir()
    if not prod_exists and not sb_oh.is_dir():
        return [] if (has_suite or _is_external_app_repo(sb_dir, root)) else ["Directory holdout mancante in produzione: nk_tracking/oracle_holdout"]
    errors: List[str] = []
    if not prod_exists and not has_suite:
        errors.append("Directory holdout mancante in produzione: nk_tracking/oracle_holdout")
    if not sb_oh.is_dir():
        return errors + ["Directory holdout mancante in sandbox: nk_tracking/oracle_holdout"]
    return errors + _collect_holdout_pair_errors(prod_oh, sb_oh, prod_exists)


def _check_overlay_and_tombstones(overlay_set: Set[str], deleted_applied: List[str]) -> List[str]:
    """Blocca sovrascritture e cancellazioni tombstone sugli asset holdout protetti."""
    errors: List[str] = []
    for ov_p in sorted(overlay_set):
        if _is_protected_holdout_path(ov_p, include_all_tests=False):
            errors.append(f"Staging non puo sovrascrivere asset holdout protetto: {ov_p}")
    for del_p in deleted_applied:
        norm_d = del_p.replace("\\", "/").lstrip("/")
        if _is_protected_holdout_path(del_p, include_all_tests=False):
            errors.append(f"Cancellazione tombstone vietata su asset holdout: {norm_d}")
    return errors


def _norm_low_set(items: Set[str]) -> Set[str]:
    return {s.replace("\\", "/").lstrip("/").lower() for s in items}


def _has_reparse_under(base_dir: Path, rel_sub: Path, *, reparse_check: Optional[Callable[[Path], bool]] = None) -> bool:
    is_rep = reparse_check or is_reparse_entry
    if is_rep(base_dir):
        return True
    cur = base_dir
    for part in rel_sub.parts:
        if part in ("", "."):
            continue
        cur = cur.parent if part == ".." else (cur / part)
        if is_rep(cur):
            return True
    return False


_LOCK_DEFAULT_TARGETS: Dict[str, Path] = {
    "oracle_lock.json": Path("tests"), "oracle_lock_holdout.json": Path("nk_tracking/oracle_holdout"), "governance_lock.json": Path("scripts"),
}
_LOCK_TARGET_SUFFIXES = (
    "nk_tracking/oracle_holdout", "nk_genome/configs/tensor_rsi", "scripts/_internal/tensor_rsi",
    "tests/holdout", "tests", ".agents", "scripts",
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
    cand_rel: str, *, include_all_tests: bool = True, overlay_policy_fn: Optional[Callable[[str], List[str]]] = None,
) -> Tuple[int, List[str], List[str]]:
    """Valuta un file bloccato sovrascritto da staging permettendo i soli file conformi alla policy."""
    if overlay_policy_fn is not None:
        return 0, [cand_rel], overlay_policy_fn(cand_rel)
    if _is_protected_holdout_path(cand_rel, include_all_tests=include_all_tests):
        return 0, [cand_rel], [f"overlaid_locked_holdout:{cand_rel}"]
    return 0, [cand_rel], []


def _resolve_safe_sb_cand(
    sb_dir: Path, sb_resolved: Path, rel_target: Path, rel_key: str,
    *, reparse_check: Optional[Callable[[Path], bool]] = None,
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
    sb_dir: Path, sb_resolved: Path, rel_key: str, expected_sha: str,
    overlay_set: Set[str], deleted_set: Set[str], rel_target: Path = Path("tests"),
    *, ov_low: Optional[Set[str]] = None, del_low: Optional[Set[str]] = None,
    include_all_tests_on_overlay: bool = True, overlay_policy_fn: Optional[Callable[[str], List[str]]] = None,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[int, List[str], List[str]]:
    """Valuta un singolo file protetto nel manifest lock rispetto alla sandbox senza blind spot."""
    cand, path_err = _resolve_safe_sb_cand(sb_dir, sb_resolved, rel_target, rel_key, reparse_check=reparse_check)
    if cand is None or path_err is not None:
        return 0, [], [path_err or f"reparse_locked:{rel_key}"]
    cand_rel = cand.relative_to(sb_resolved).as_posix()
    cand_rel_low = cand_rel.lower()
    if cand_rel_low in (del_low if del_low is not None else _norm_low_set(deleted_set)):
        return 0, [], [f"deleted_locked:{cand_rel}"]
    if cand_rel_low in (ov_low if ov_low is not None else _norm_low_set(overlay_set)):
        return _overlaid_lock_result(cand_rel, include_all_tests=include_all_tests_on_overlay, overlay_policy_fn=overlay_policy_fn)
    if not cand.is_file():
        return 0, [], [f"missing_locked:{cand_rel}"]
    return (1, [], []) if sha256_eol_matches(cand, expected_sha) else (0, [], [f"modified_locked:{cand_rel}"])


def _check_prod_extra_entries(
    lock_name: str, root_res: Path, rel_target: Path, saved_files: Dict[str, Any], saved_comb: str,
    *, reparse_check: Optional[Callable[[Path], bool]] = None,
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
        if is_rep(cand) or not cand.is_relative_to(root_res) or not cand.is_file() or not sha256_eol_matches(cand, str(exp_sha)):
            return f"Mismatch produzione in {lock_name}: {raw_k}"
        eff_map[str(raw_k)] = compute_lf_sha256(cand)
    return f"Mismatch combined_sha256 produzione in {lock_name}" if compute_combined_sha256(eff_map) != str(saved_comb).lower() else None


def _verify_prod_extra_lock(
    lock_name: str, prod_lock: Path, root: Path, lock_data: Dict[str, Any], rel_target: Path,
    *, reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Optional[str]:
    """Verifica l'integrita di un manifest lock aggiuntivo in produzione."""
    is_rep = reparse_check or is_reparse_entry
    if is_rep(prod_lock.parent) or is_rep(prod_lock):
        return f"Reparse point vietato su {lock_name} produzione"
    if lock_name == "governance_lock.json":
        eff_target = (root / "scripts") if rel_target == Path(".") else (root / rel_target)
        res = verify_oracle_lock_manifest(prod_lock, eff_target, current_map=None, require_hmac=True)
        return _format_prod_extra_err(lock_name, res)
    if rel_target != Path(".") and (root / rel_target).exists():
        res = verify_oracle_lock_manifest(prod_lock, root / rel_target, current_map=None, require_hmac=False)
        return _format_prod_extra_err(lock_name, res)
    saved_files, saved_comb = lock_data.get("files"), lock_data.get("combined_sha256")
    if not isinstance(saved_files, dict) or not saved_files or not is_valid_sha256_hex(saved_comb):
        return f"Schema non valido in {lock_name} produzione"
    return _check_prod_extra_entries(lock_name, root.resolve(), rel_target, saved_files, str(saved_comb), reparse_check=is_rep)


def _format_prod_extra_err(lock_name: str, res: Dict[str, Any]) -> Optional[str]:
    """Normalizza il prefisso lock_name nell'errore restituito da verify_oracle_lock_manifest."""
    if res.get("passed"):
        return None
    status_msg = str(res.get("status") or "").replace("oracle_lock", lock_name.removesuffix(".json"))
    return f"Integrita {lock_name} produzione fallita: {status_msg}"


def _read_lock_dict_safe(
    lock_p: Path, err_prefix: str, *, reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    is_rep = reparse_check or is_reparse_entry
    if is_rep(lock_p.parent) or is_rep(lock_p):
        return None, f"Reparse point vietato su {err_prefix}"
    try:
        data = json.loads(lock_p.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except Exception as exc:
        return None, f"JSON corrotto in {err_prefix}: {exc}"
    return (data, None) if isinstance(data, dict) else (None, f"Schema non valido in {err_prefix}")


def _load_and_compare_lock_pair(
    lock_name: str, prod_lock: Path, sb_lock: Path, *, reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """Carica i manifest lock di produzione e sandbox verificandone l'equivalenza."""
    prod_data, prod_err = _read_lock_dict_safe(prod_lock, f"{lock_name} produzione", reparse_check=reparse_check)
    if prod_data is None or prod_err:
        return None, [prod_err or f"Schema non valido in {lock_name}"]
    if not isinstance(prod_data.get("files"), dict):
        return None, [f"Schema non valido in {lock_name}"]
    sb_data, sb_err = _read_lock_dict_safe(sb_lock, f"{lock_name} sandbox", reparse_check=reparse_check)
    if sb_data is None or sb_err:
        return None, [sb_err or f"JSON corrotto in {lock_name} sandbox"]
    errors: List[str] = []
    if sb_data.get("files") != prod_data.get("files") or sb_data.get("combined_sha256") != prod_data.get("combined_sha256") or sb_data.get("mode") != prod_data.get("mode"):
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
    lock_name: str, prod_lock: Path, root: Path, lock_data: Dict[str, Any], rel_target: Path, errors: List[str],
    *, reparse_check: Optional[Callable[[Path], bool]] = None,
) -> bool:
    """Verifica l'integrita del lock lato produzione aggiornando la lista errori."""
    if lock_name != "oracle_lock.json":
        extra_err = _verify_prod_extra_lock(lock_name, prod_lock, root, lock_data, rel_target, reparse_check=reparse_check)
        if extra_err:
            errors.append(extra_err)
        return extra_err is None
    prod_res = verify_oracle_lock_manifest(prod_lock, root / rel_target, current_map=None)
    if not prod_res.get("passed"):
        errors.append(f"Integrita oracle_lock produzione fallita: {prod_res.get('status')}")
        return False
    return True


def _check_lock_pair_presence(
    lock_name: str, prod_lock: Path, sb_lock: Path, is_mandatory: bool,
    *, reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Optional[Tuple[int, List[str], List[str], List[str], bool]]:
    is_rep = reparse_check or is_reparse_entry
    if is_rep(prod_lock) or is_rep(sb_lock):
        return 0, [], [], [f"Reparse point vietato su lock: nk_tracking/{lock_name}"], False
    if not prod_lock.is_file() and not sb_lock.is_file():
        return _missing_both_locks_result(lock_name, is_mandatory)
    if not prod_lock.is_file():
        return 0, [], [], [f"Manifest lock non autorizzato solo in sandbox: nk_tracking/{lock_name}"], False
    return None if sb_lock.is_file() else (0, [], [], [f"Manifest lock mancante in sandbox: nk_tracking/{lock_name}"], False)


def _verify_single_lock_manifest(
    lock_name: str, root: Path, sb_dir: Path, overlay_set: Set[str], deleted_set: Set[str],
    *, is_mandatory: bool = False, ov_low: Optional[Set[str]] = None, del_low: Optional[Set[str]] = None,
    include_all_tests_on_overlay: bool = True, overlay_policy_fn: Optional[Callable[[str], List[str]]] = None,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[int, List[str], List[str], List[str], bool]:
    """Verifica produzione + sandbox di un manifest lock su tutte le voci bloccate."""
    prod_lock, sb_lock = root / "nk_tracking" / lock_name, sb_dir / "nk_tracking" / lock_name
    if (early := _check_lock_pair_presence(lock_name, prod_lock, sb_lock, is_mandatory, reparse_check=reparse_check)) is not None:
        return early

    lock_data, errors = _load_and_compare_lock_pair(lock_name, prod_lock, sb_lock, reparse_check=reparse_check)
    if lock_data is None:
        return 0, [], [], errors, False

    rel_target = _resolve_lock_rel_target(lock_name, lock_data.get("target"), root, sb_dir)
    prod_ok = _verify_prod_lock_integrity(lock_name, prod_lock, root, lock_data, rel_target, errors, reparse_check=reparse_check)
    sb_resolved, saved_files = sb_dir.resolve(), lock_data["files"]
    if not saved_files:
        errors.append(f"Mappa files vuota in {lock_name}")
    eff_ov = ov_low if ov_low is not None else _norm_low_set(overlay_set)
    eff_del = del_low if del_low is not None else _norm_low_set(deleted_set)
    verified_count, overlaid, mismatches = 0, [], []
    for rel_key, expected_sha in saved_files.items():
        v, ov, mm = _check_single_locked_entry(
            sb_dir, sb_resolved, str(rel_key), str(expected_sha),
            overlay_set, deleted_set, rel_target=rel_target, ov_low=eff_ov, del_low=eff_del,
            include_all_tests_on_overlay=include_all_tests_on_overlay, overlay_policy_fn=overlay_policy_fn,
            reparse_check=reparse_check,
        )
        verified_count += v
        overlaid.extend(ov)
        mismatches.extend(mm)
    return verified_count, overlaid, mismatches, errors, prod_ok


def _verify_sandbox_lock_entries(
    sb_dir: Path, overlay_set: Set[str], deleted_set: Set[str]
) -> Tuple[int, List[str], List[str], List[str]]:
    """Verifica gli SHA-256 dei file protetti in oracle_lock.json nella sandbox."""
    sb_lock_file = sb_dir / "nk_tracking" / "oracle_lock.json"
    if is_reparse_entry(sb_lock_file.parent) or is_reparse_entry(sb_lock_file):
        return 0, [], [], ["Reparse point vietato su oracle_lock.json sandbox"]
    if not sb_lock_file.is_file():
        return 0, [], [], []
    verified_count, overlaid, mismatches, errors = 0, [], [], []
    sb_resolved = sb_dir.resolve()
    ov_low, del_low = _norm_low_set(overlay_set), _norm_low_set(deleted_set)
    try:
        lock_data = json.loads(sb_lock_file.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        saved_files = lock_data.get("files", {}) if isinstance(lock_data, dict) else {}
        rel_target = _resolve_lock_rel_target("oracle_lock.json", lock_data.get("target"), sb_dir, sb_dir)
        for rel_key, expected_sha in (saved_files.items() if isinstance(saved_files, dict) else ()):
            v, ov, mm = _check_single_locked_entry(
                sb_dir, sb_resolved, str(rel_key), str(expected_sha),
                overlay_set, deleted_set, rel_target=rel_target, ov_low=ov_low, del_low=del_low,
            )
            verified_count, overlaid, mismatches = verified_count + v, overlaid + ov, mismatches + mm
    except Exception as exc:
        errors.append(f"Errore verifica manifest sandbox: {exc}")
    return verified_count, overlaid, mismatches, errors


def _is_full_hub_repo(root: Path) -> bool:
    """Riconosce la struttura reale di NK_Hub per rendere obbligatori tutti i lock Hub."""
    return (
        (root / ".agents" / "skills").is_dir()
        and (root / "nk_genome").is_dir()
        and (root / "scripts" / "tensor_rsi.py").is_file()
    )


def _is_regular_test_path(cand_rel: str) -> bool:
    norm = cand_rel.replace("\\", "/").lstrip("/").lower()
    name = Path(norm).name
    if not norm.startswith("tests/") or norm.startswith(("tests/holdout/", "tests/evals/")) or norm == "tests/conftest.py":
        return False
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def _is_governance_code_path(cand_rel: str) -> bool:
    norm = cand_rel.replace("\\", "/").lstrip("/").lower()
    return norm.startswith(("scripts/", ".agents/", "nk_genome/", ".github/")) or norm == "pytest.ini"


def _build_lock_policy_factory(
    root: Path, sb_dir: Path, allow_governance_overlay: bool,
    *, reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Callable[[str], Callable[[str], List[str]]]:
    is_rep = reparse_check or is_reparse_entry
    dec_p = root / "DECISIONS.md"
    dec_txt = dec_p.read_text(encoding="utf-8-sig", errors="replace") if (not is_rep(dec_p) and dec_p.is_file()) else ""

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
        if lock_name in ("oracle_lock_holdout.json", "tests_holdout_lock.json", "tensor_rsi_lock.json"):
            return lambda cand_rel: [f"overlaid_locked_holdout:{cand_rel}"]
        if lock_name == "governance_lock.json":
            if not allow_governance_overlay:
                return lambda cand_rel: [f"overlaid_locked_governance:{cand_rel}"]
            return lambda cand_rel: [f"overlaid_locked_holdout:{cand_rel}"] if _is_protected_holdout_path(cand_rel, include_all_tests=False) else []
        return _oracle_test_policy

    return _for_lock


def _run_all_lock_verifications(
    root: Path, sb_dir: Path, overlay_set: Set[str], deleted_set: Set[str],
    *, include_all_tests_on_overlay: bool = True,
    lock_policy_factory: Optional[Callable[[str], Optional[Callable[[str], List[str]]]]] = None,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[int, List[str], List[str], List[str], bool, List[str]]:
    """Esegue la verifica completa su tutti i manifest lock Hub obbligatori e opzionali presenti."""
    verified_count, overlaid_locked, mismatches, errors, checked_locks = 0, [], [], [], []
    prod_oracle_ok = True
    ov_low, del_low = _norm_low_set(overlay_set), _norm_low_set(deleted_set)
    mandatory_set = frozenset(NK_MANDATORY_HUB_LOCKS) if _is_full_hub_repo(root) else frozenset({"oracle_lock.json"})
    for lock_name in _LOCK_FILENAMES:
        is_mandatory = lock_name in mandatory_set
        if not is_mandatory and not ((root / "nk_tracking" / lock_name).is_file() or (sb_dir / "nk_tracking" / lock_name).is_file()):
            continue
        checked_locks.append(lock_name)
        pol_fn = lock_policy_factory(lock_name) if lock_policy_factory is not None else None
        vc, ov, mm, lk_errs, p_ok = _verify_single_lock_manifest(
            lock_name, root, sb_dir, overlay_set, deleted_set,
            is_mandatory=is_mandatory, ov_low=ov_low, del_low=del_low,
            include_all_tests_on_overlay=include_all_tests_on_overlay, overlay_policy_fn=pol_fn,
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
    root: Path, sb_dir: Path, norm_prof: str, overlay_files: List[str], deleted_applied: List[str],
    *, allow_governance_overlay: bool = False, reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Dict[str, Any]:
    """Valida holdout protetti, manifest di lock e integrita in profilo evaluator."""
    if norm_prof != "evaluator":
        return {"executed": True, "passed": False, "profile": norm_prof, "error": f"--verify-holdout richiede il profilo 'evaluator' (ricevuto: {norm_prof!r})", "mismatches": [], "overlaid_locked_files": []}
    if _is_external_app_repo(sb_dir, root) and not _is_full_hub_repo(root) and not (root / "nk_tracking" / "oracle_lock.json").is_file():
        return {"executed": True, "passed": True, "status": "NOT_APPLICABLE_EXTERNAL_APP", "verified_locked_count": 0, "overlaid_locked_files": [], "mismatches": [], "errors": []}

    overlay_set = {p.replace("\\", "/").lstrip("/").lower() for p in overlay_files}
    deleted_set = {p.replace("\\", "/").lstrip("/").lower() for p in deleted_applied}
    errors = _check_required_holdout_assets(sb_dir) + _check_overlay_and_tombstones(overlay_set, deleted_applied) + _check_oracle_holdout_assets(root, sb_dir)
    pol_factory = _build_lock_policy_factory(root, sb_dir, allow_governance_overlay, reparse_check=reparse_check)
    vc, overlaid_locked, mismatches, lk_errs, prod_oracle_ok, checked_locks = _run_all_lock_verifications(
        root, sb_dir, overlay_set, deleted_set, include_all_tests_on_overlay=False, lock_policy_factory=pol_factory, reparse_check=reparse_check,
    )
    errors.extend(lk_errs)
    passed = (len(errors) == 0) and (len(mismatches) == 0)
    return {
        "executed": True, "passed": passed, "profile": norm_prof, "prod_oracle_lock_passed": prod_oracle_ok,
        "checked_locks": checked_locks, "verified_locked_count": vc, "overlaid_locked_count": len(overlaid_locked),
        "overlaid_locked_files": overlaid_locked, "mismatches": mismatches, "errors": errors,
    }
