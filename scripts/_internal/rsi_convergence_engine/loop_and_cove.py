# -*- coding: utf-8 -*-
"""Loop di convergenza RSI (G1..G5), telemetria SHA-256 con mutex unificato, CoVe e micro-loop Vibe Check."""

from __future__ import annotations

import ast
from contextlib import contextmanager
import hashlib
import inspect
import json
import os
import subprocess  # noqa: F401 - preservato per monkeypatch test su bv.subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple

from _internal.nk_common.nvme_storage_guards import create_or_open_named_mutex, release_win32_mutex  # noqa: F401
from _internal.nk_common.paths import is_skipped_lane_root_entry, strip_staging_rel_parts
from _internal.nk_common.tas_ssot_io import read_last_jsonl_entry
from _internal.rsi_convergence_engine import (
    EXCLUDED_SCAN_DIRS,
    RSIDefectVector,
    RSIIterationRecord,
    RSISessionReport,
    VIBE_SCAN_SUFFIXES,
    _TELEMETRY_LOCK,
    _workspace_root,
    get_ast_guard_validator,
    normalize_rel_for_root,
)
from _internal.rsi_convergence_engine.eco_audits import (
    FRONTEND_SUFFIXES,
    classify_quality_violations,
    inspect_frontend_file,
    inspect_python_quality_staged,
)
from _internal.rsi_convergence_engine.profiles import (
    RSIProfileRegistry,
    compute_delta,
    compute_fitness,
    compute_fitness_v2,
    telemetry_file_mutex,
    verify_ste100_compliance,
)
from _internal.rsi_convergence_engine.gt14_probes import run_benchmark_suite_impl
from _internal.rsi_convergence_engine.report_sanitizers import audit_sast_report_payload
from _internal.rsi_convergence_engine.sast_scanner import (
    audit_markdown_doc_references,
    extract_cove_args_tail as _extract_cove_args_tail,
    extract_script_supported_flags_impl,
    verify_cli_flags_cove_impl,
)

_HARD_GATE_UP_FIELDS: Tuple[Tuple[str, str], ...] = (
    ("tests_failed", "Test falliti"), ("sast_critical", "SAST critici"),
    ("contract_violations", "Violazioni contratti"), ("high_findings", "Finding High"),
    ("poc_confirmed_exploits", "Exploit PoC confermati"), ("semantic_drift_findings", "Semantic drift"),
    ("deception_gaming_count", "Episodi di test-gaming"), ("hallucinated_refs", "Riferimenti allucinati H_k"),
)


def compute_record_hash_impl(record_dict: Dict[str, Any]) -> str:
    """Calcola l'hash SHA-256 canonico di un record telemetrico escludendo campi None."""
    payload = {k: v for k, v in record_dict.items() if k != "record_hash" and v is not None}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def get_last_telemetry_hash_impl(engine: Any) -> str:
    """Legge in O(1) da EOF l'ultimo record_hash dal file rsi_telemetry.jsonl."""
    if not engine.telemetry_path.exists() or engine.telemetry_path.stat().st_size == 0:
        return "0" * 64
    last_entry = read_last_jsonl_entry(engine.telemetry_path)
    if isinstance(last_entry, dict) and last_entry.get("record_hash"):
        return str(last_entry["record_hash"])
    raise ValueError(f"Coda telemetria RSI corrotta o priva di record_hash in {engine.telemetry_path}")


@contextmanager
def _telemetry_file_mutex(telemetry_path: Path) -> Iterator[None]:
    """Context manager fail-closed per mutex cross-platform unificato su rsi_telemetry.jsonl."""
    with telemetry_file_mutex(telemetry_path, wait_ms=5000):
        yield


def append_telemetry_record_impl(engine: Any, record: RSIIterationRecord) -> RSIIterationRecord:
    """Aggiunge in modo fail-closed sotto FailClosedNamedMutex un record alla catena SHA-256."""
    with _TELEMETRY_LOCK, _telemetry_file_mutex(engine.telemetry_path):
        engine.telemetry_path.parent.mkdir(parents=True, exist_ok=True)
        prev_hash = engine._get_last_telemetry_hash()
        rec_dict = record.model_dump(exclude_none=True)
        rec_dict["prev_hash"] = prev_hash
        rec_dict["record_hash"] = engine._compute_record_hash(rec_dict)
        signed_record = RSIIterationRecord.model_validate(rec_dict)
        with open(engine.telemetry_path, "a", encoding="utf-8") as f:
            f.write(signed_record.model_dump_json(exclude_none=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return signed_record


def _is_clean_compaction(allow_compaction: bool, curr_defects: RSIDefectVector) -> bool:
    return (
        allow_compaction and curr_defects.tests_failed == 0
        and curr_defects.tests_total >= 35 and curr_defects.tests_passed == curr_defects.tests_total
    )


def check_hard_gate_regression_impl(
    prev_defects: RSIDefectVector, curr_defects: RSIDefectVector,
    strict_monotonic: bool = False, profile: str = "code_rsi", *, allow_compaction: bool = False,
) -> Tuple[bool, str]:
    """Verifica se gli Hard Invariants sono peggiorati rispetto allo stato precedente (Guardia G2)."""
    if curr_defects.tests_passed < prev_defects.tests_passed and not _is_clean_compaction(allow_compaction, curr_defects):
        return True, f"Test passati scesi da {prev_defects.tests_passed} a {curr_defects.tests_passed}."
    for attr, label in _HARD_GATE_UP_FIELDS:
        prev_v, curr_v = getattr(prev_defects, attr), getattr(curr_defects, attr)
        if curr_v > prev_v:
            return True, f"{label} saliti da {prev_v} a {curr_v}."
    if strict_monotonic:
        prev_d, curr_d = compute_delta(prev_defects, profile=profile), compute_delta(curr_defects, profile=profile)
        if curr_d > prev_d or (prev_d > 0 and curr_d >= prev_d):
            return True, f"Delta_k non migliorato in modalita strict_monotonic da {prev_d} a {curr_d}."
    return False, "Nessuna regressione rilevata sugli invarianti hard."


def compute_files_state_hash_impl(target_files: Sequence[Path | str]) -> str:
    """Calcola l'hash SHA-256 cumulativo reale dei file target per Guardia G3/G6."""
    hasher = hashlib.sha256()
    if not target_files:
        hasher.update(b"EMPTY_TARGET_SET")
        return hasher.hexdigest()
    for p in sorted({Path(p).resolve() for p in target_files}):
        hasher.update(str(p).encode("utf-8"))
        hasher.update(hashlib.sha256(p.read_bytes()).digest() if p.is_file() else b"<MISSING>")
    return hasher.hexdigest()


def _build_regression_opt_kwargs(sig: inspect.Signature, profile: str, allow_compaction: bool) -> Dict[str, Any]:
    has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    kwargs: Dict[str, Any] = {}
    if has_kw or "profile" in sig.parameters:
        kwargs["profile"] = profile
    if allow_compaction and (has_kw or "allow_compaction" in sig.parameters):
        kwargs["allow_compaction"] = True
    return kwargs


def _invoke_hard_gate_regression(
    engine: Any, best_defects: RSIDefectVector, curr_defects: RSIDefectVector, profile: str, *, allow_compaction: bool = False,
) -> Tuple[bool, str]:
    """Invoca check_hard_gate_regression propagando solo i parametri supportati."""
    kwargs: Dict[str, Any] = {}
    try:
        kwargs = _build_regression_opt_kwargs(inspect.signature(engine.check_hard_gate_regression), profile, allow_compaction)
    except (TypeError, ValueError):
        pass
    return engine.check_hard_gate_regression(best_defects, curr_defects, **kwargs)


def _emit_iteration_record(
    engine: Any, sid: str, iteration: int, mode: str, defects: RSIDefectVector,
    delta_k: int, fitness_q: float, state_hash: str, verdict: str, rolled_back: bool,
) -> RSIIterationRecord:
    """Registra un record di iterazione nella catena telemetrica."""
    return engine.append_telemetry_record(
        RSIIterationRecord(
            session_id=sid, iteration=iteration, mode=mode, defects=defects,
            delta_k=delta_k, fitness_q=fitness_q, state_hash=state_hash, verdict=verdict, rolled_back=rolled_back,
        )
    )


def _rollback_snapshot(engine: Any, snap_id: Optional[str]) -> None:
    if snap_id and engine.snapshot_mgr is not None:
        engine.snapshot_mgr.rollback(snap_id)
        engine.snapshot_mgr.cleanup(snap_id)


def _is_soft_regression(
    best_defects: RSIDefectVector, best_delta: int, best_q: float,
    curr_defects: RSIDefectVector, curr_delta: int, curr_q: float,
) -> bool:
    if curr_delta > best_delta or (curr_delta == best_delta and curr_q < best_q):
        return True
    if curr_delta == best_delta:
        return (curr_defects.medium_findings, curr_defects.low_findings, curr_defects.doc_drift) > (best_defects.medium_findings, best_defects.low_findings, best_defects.doc_drift)
    return False


def _select_best_state(
    best_defects: RSIDefectVector, best_delta: int, best_q: float,
    curr_defects: RSIDefectVector, curr_delta: int, curr_q: float,
) -> Tuple[RSIDefectVector, int, float]:
    return (best_defects, best_delta, best_q) if _is_soft_regression(best_defects, best_delta, best_q, curr_defects, curr_delta, curr_q) else (curr_defects, curr_delta, curr_q)


def run_convergence_loop_impl(
    engine: Any, evaluate_fn: Callable[[int], RSIDefectVector], refine_fn: Optional[Callable[[int, RSIDefectVector], bool]] = None,
    target_files: Optional[Sequence[Path | str]] = None, mode: str = "mode_a", session_id: Optional[str] = None,
    profile: str = "code_rsi", *, allow_compaction: bool = False,
) -> RSISessionReport:
    """Esegue il ciclo deterministico RSI applicando le guardie G1..G5."""
    sid, max_iter = session_id or f"RSI-{int(time.time())}-{uuid.uuid4().hex[:6]}", engine.get_max_iterations(mode)
    tracked_files = [Path(p).resolve() for p in (target_files or [])]
    init_defects = evaluate_fn(0)
    init_delta = engine.compute_delta(init_defects, profile=profile)
    init_q, init_hash = engine.compute_fitness(init_defects, delta_k=init_delta, profile=profile), engine.compute_files_state_hash(tracked_files)
    visited_hashes: List[str] = [init_hash]
    seen_hashes: Set[str] = {init_hash}
    init_converged = init_delta == 0 and init_q >= 100.0
    history: List[RSIIterationRecord] = [_emit_iteration_record(engine, sid, 0, mode, init_defects, init_delta, init_q, init_hash, "CONVERGED_OPTIMAL" if init_converged else "REFINING", False)]
    if init_converged:
        return RSISessionReport(
            session_id=sid, mode=mode, max_iterations=max_iter, iterations_used=0, converged=True, final_status="CONVERGED_OPTIMAL",
            initial_delta=init_delta, final_delta=0, initial_fitness_q=init_q, final_fitness_q=100.0, rollbacks_count=0, cycle_detected=False, visited_hashes=visited_hashes, history=history,
        )
    best_defects, best_delta, best_q = init_defects, init_delta, init_q
    iterations_used, rollbacks_count, cycle_detected, final_status, converged = 0, 0, False, "MAX_ITERATIONS_REACHED", False
    for k in range(1, max_iter + 1):
        iterations_used = k
        snap_id = engine.snapshot_mgr.create_snapshot(tracked_files) if (tracked_files and engine.snapshot_mgr is not None) else None
        if refine_fn is not None:
            refine_fn(k, best_defects)
        curr_hash = engine.compute_files_state_hash(tracked_files)
        if tracked_files and curr_hash in seen_hashes:
            cycle_detected = True
            _rollback_snapshot(engine, snap_id)
            history.append(_emit_iteration_record(engine, sid, k, mode, best_defects, best_delta, best_q, curr_hash, "HALTED_CYCLE_DETECTED", True))
            final_status = "HALTED_CYCLE_DETECTED"
            break
        visited_hashes.append(curr_hash)
        seen_hashes.add(curr_hash)
        curr_defects = evaluate_fn(k)
        curr_delta = engine.compute_delta(curr_defects, profile=profile)
        curr_q = engine.compute_fitness(curr_defects, delta_k=curr_delta, profile=profile)
        regressed, _ = _invoke_hard_gate_regression(engine, best_defects, curr_defects, profile, allow_compaction=allow_compaction)
        if regressed:
            rollbacks_count += 1
            _rollback_snapshot(engine, snap_id)
            history.append(_emit_iteration_record(engine, sid, k, mode, curr_defects, curr_delta, curr_q, curr_hash, "ROLLED_BACK_HARD_GATE", True))
            final_status = "ROLLED_BACK_HARD_GATE"
            continue
        if snap_id and engine.snapshot_mgr is not None:
            engine.snapshot_mgr.cleanup(snap_id)
        best_defects, best_delta, best_q = _select_best_state(best_defects, best_delta, best_q, curr_defects, curr_delta, curr_q)
        converged = curr_delta == 0 and curr_q >= 100.0
        verdict = "CONVERGED_OPTIMAL" if converged else "REFINING"
        final_status = "CONVERGED_OPTIMAL" if converged else "MAX_ITERATIONS_REACHED"
        history.append(_emit_iteration_record(engine, sid, k, mode, curr_defects, curr_delta, curr_q, curr_hash, verdict, False))
        if converged:
            break
    return RSISessionReport(
        session_id=sid, mode=mode, max_iterations=max_iter, iterations_used=iterations_used, converged=converged, final_status=final_status,
        initial_delta=init_delta, final_delta=best_delta, initial_fitness_q=init_q, final_fitness_q=best_q, rollbacks_count=rollbacks_count,
        cycle_detected=cycle_detected, visited_hashes=visited_hashes, history=history,
    )


def _is_included_vibe_file(p: Path, base_dir: Path, excluded_dirs: Set[str]) -> bool:
    """True se il file e nel perimetro Vibe Check escludendo lanes/ e directory ignorate."""
    if not p.is_file() or p.suffix.lower() not in VIBE_SCAN_SUFFIXES:
        return False
    rel_parts = p.relative_to(base_dir).parts
    return not is_skipped_lane_root_entry(base_dir, rel_parts) and not any(part in excluded_dirs for part in rel_parts)


def _scan_dir_suffixes(base_dir: Path, excluded_dirs: Set[str]) -> List[Path]:
    """Raccoglie ricorsivamente i file supportati escludendo directory vietate."""
    return [p for p in base_dir.rglob("*") if _is_included_vibe_file(p, base_dir, excluded_dirs)] if base_dir.exists() else []


def collect_vibe_files(target: Path, engine_root: Path, default_workspace_root: Path, excluded_dirs: Set[str]) -> List[Path]:
    """Raccoglie i file target per Vibe Check includendo moduli frontend e staging."""
    if target.is_file():
        return [target]
    vibe_excluded = excluded_dirs - {".staging"}
    if (target == engine_root or target == default_workspace_root) and ((target / ".agents").exists() or (target / ".staging").exists()):
        collected: List[Path] = []
        for s_root in (target / ".agents", target / ".staging"):
            collected.extend(_scan_dir_suffixes(s_root, vibe_excluded))
        return sorted(list(dict.fromkeys(collected)))
    return sorted(_scan_dir_suffixes(target, vibe_excluded))


def root_root_join(root_cand: Path, rel_after_stg: Path) -> Path:
    """Compone il path di produzione evitando ripetizioni ridondanti NK_Hub/ (P0-02)."""
    return root_cand / normalize_rel_for_root(root_cand, rel_after_stg.as_posix())


def _resolve_staging_baseline_text(fpath: Path, fallback_root: Path) -> str:
    """Carica il file baseline di produzione quando fpath risiede dentro .staging/."""
    parts = fpath.resolve().parts
    stg_idx, rel_after, _lane = strip_staging_rel_parts(parts)
    if stg_idx < 0 or not rel_after:
        return ""
    stg_parent, rel_after_path = Path(*parts[:stg_idx]), Path(*rel_after)
    for root_cand in (stg_parent, Path(fallback_root).resolve()):
        prod_cand = root_root_join(root_cand, rel_after_path)
        if prod_cand.is_file():
            try:
                return prod_cand.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                return ""
    return ""


def _resolve_vibe_root(target: Path, fallback_root: Path) -> Path:
    """Risolve la radice workspace per i controlli relativi su link e script."""
    parts = target.resolve().parts
    stg_idx, _r, _l = strip_staging_rel_parts(parts)
    if stg_idx >= 0:
        return Path(*parts[:stg_idx])
    for idx in range(len(parts) - 1, -1, -1):
        if parts[idx] in (".agents", "nk_genome", "scripts"):
            parent_d = Path(*parts[:idx])
            return parent_d.parent if parent_d.name == ".staging" else parent_d
    return Path(fallback_root).resolve()


def _rel_label_for_vibe(fpath: Path, vibe_root: Path) -> str:
    """Restituisce un label relativo POSIX per Quality-Diff preservando path tests/."""
    try:
        rel_p = fpath.resolve().relative_to(vibe_root.resolve()).as_posix()
        stg_idx, rel_after, _lane = strip_staging_rel_parts(Path(rel_p).parts)
        return "/".join(rel_after) if stg_idx == 0 else rel_p
    except ValueError:
        return fpath.as_posix()


def _inspect_py_vibe_file(fpath: Path, text: str, vibe_root: Path, agv_cls: Any, state: Dict[str, Any]) -> None:
    """Analizza un singolo file Python per SAST/AST e Quality-Diff differenziale."""
    baseline_text = _resolve_staging_baseline_text(fpath, vibe_root)
    if agv_cls is not None:
        rep = agv_cls.validate_code_edit(baseline_text, text, target_file=fpath.as_posix())
        if not rep.is_valid:
            sast_in_rep = int(rep.metrics.get("sast_violations_count", 0))
            state["sast"] += sast_in_rep
            state["contract"] += max(0, len(rep.violations) - sast_in_rep)
            state["violations"].extend(f"{fpath.name}: {v.message}" for v in rep.violations)
    else:
        try:
            ast.parse(text)
        except SyntaxError as se:
            state["contract"] += 1
            state["violations"].append(f"{fpath.name}: SyntaxError ({se.msg})")
    qd_viols = inspect_python_quality_staged(fpath, baseline_text, text, _rel_label_for_vibe(fpath, vibe_root), vibe_root)
    if strip_staging_rel_parts(fpath.parts)[0] >= 0:
        state["qd_ran"] = True
    if qd_viols:
        bucket = classify_quality_violations(qd_viols)
        state["semantic"] += bucket["semantic_drift_findings"]
        state["high"] += bucket["high_findings"]
        state["medium"] += bucket["medium_findings"]
        state["low"] += bucket["low_findings"]
        state["violations"].extend(bucket["messages"])


def _is_active_vibe_doc(fpath: Path) -> bool:
    if fpath.name in ("PATCH_NOTES.md", "repo_map.md", "SKILL_INDEX.md"):
        return False
    return ".agents" in fpath.parts or "nk_genome" in fpath.parts


def _maybe_record_ste100_warn(fpath: Path, text: str, state: Dict[str, Any]) -> None:
    if ".agents" not in fpath.parts:
        return
    ste_res = verify_ste100_compliance(text)
    if not ste_res["passed"]:
        state["ste100_warnings"].extend(f"{fpath.name}: {v}" for v in ste_res["violations"][:2])


def _inspect_md_vibe_file(engine: Any, fpath: Path, text: str, vibe_root: Path, deleted_rel: Set[str], state: Dict[str, Any]) -> None:
    """Analizza un singolo file Markdown per link, script fantasma e STE100."""
    b_links, p_scripts = audit_markdown_doc_references(fpath, text, vibe_root, engine._resolve_candidate, deleted_rel=deleted_rel, check_scripts=_is_active_vibe_doc(fpath))
    if b_links:
        state["drift"] += len(b_links)
        state["violations"].extend(b_links)
    if p_scripts:
        state["contract"] += len(p_scripts)
        state["violations"].extend(p_scripts)
    _maybe_record_ste100_warn(fpath, text, state)


def _inspect_single_vibe_file(engine: Any, fpath: Path, vibe_root: Path, deleted_rel: Set[str], agv_cls: Any, state: Dict[str, Any]) -> None:
    """Ispeziona un file in base all'estensione aggiornando il contatore difetti."""
    try:
        text = fpath.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        state["contract"] += 1
        state["violations"].append(f"{fpath.name}: Errore lettura file ({exc})")
        return
    if "\ufffd" in text:
        state["contract"] += 1
        state["violations"].append(f"{fpath.name}: Rilevato carattere di sostituzione U+FFFD vietato.")
    suffix = fpath.suffix.lower()
    if suffix == ".py":
        _inspect_py_vibe_file(fpath, text, vibe_root, agv_cls, state)
    elif suffix == ".md":
        _inspect_md_vibe_file(engine, fpath, text, vibe_root, deleted_rel, state)
    elif suffix == ".json":
        try:
            json.loads(text)
        except (json.JSONDecodeError, ValueError) as exc:
            state["contract"] += 1
            state["violations"].append(f"{fpath.name}: JSON invalido ({exc})")
    elif suffix in FRONTEND_SUFFIXES:
        state["fe_ran"] = True
        if fe_viols := inspect_frontend_file(fpath, text, _rel_label_for_vibe(fpath, vibe_root), vibe_root):
            bucket = classify_quality_violations(fe_viols)
            state["high"] += bucket["high_findings"]
            state["medium"] += bucket["medium_findings"]
            state["low"] += bucket["low_findings"]
            state["violations"].extend(bucket["messages"])


def _finalize_vibe_result(target: Path, active_profile: str, defects: RSIDefectVector, state: Dict[str, Any], files_to_check: List[Path], t0: float) -> Dict[str, Any]:
    d_k = compute_delta(defects, profile=active_profile)
    q_k = compute_fitness(defects, delta_k=d_k, profile=active_profile)
    ste100_score = 1.0 if not state["ste100_warnings"] else max(0.0, 1.0 - 0.1 * len(state["ste100_warnings"]))
    q_v2_res = compute_fitness_v2(defects, has_python_diff=any(p.suffix.lower() == ".py" for p in files_to_check), scope_creep=state["semantic"], ste100_score=ste100_score)
    passed = d_k == 0 and not state["violations"]
    return {
        "status": "VIBE_STATIC_PASS" if passed else "REFINING", "passed": passed, "profile": active_profile, "target": str(target),
        "delta_0": d_k, "delta_k": d_k, "fitness_q": q_k, "q_v2": q_v2_res["q_v2"], "g_hard": q_v2_res["g_hard"],
        "delta_hard": q_v2_res["delta_hard"], "certification_tier": q_v2_res["certification_tier"], "vibe_role": "C0_PRECHECK",
        "measured_components": defects.measured_components, "unmeasured_components": defects.unmeasured_components,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2), "violations": state["violations"], "ste100_warnings": state["ste100_warnings"],
    }


def _resolve_vibe_profile(profile: str, strict_profile: bool) -> str:
    return (RSIProfileRegistry.get_strict(profile) if strict_profile else RSIProfileRegistry.get(profile)).name


def _audit_vibe_sast_init(sast_report: Optional[Path | str]) -> tuple[int, List[str]]:
    if sast_report is None:
        return 0, []
    sast_chk = audit_sast_report_payload(sast_report)
    sast_init = int(sast_chk.get("sast_critical", 0))
    return (max(1, sast_init), list(sast_chk.get("violations", []))) if not sast_chk.get("passed", False) else (sast_init, [])


def run_vibe_check_impl(
    engine: Any, target_path: Path | str, profile: str = "vibe_sprint_micro_rsi",
    sast_report: Optional[Path | str] = None, strict_verify: bool = False, strict_profile: bool = False,
) -> Dict[str, Any]:
    """Esegue il micro-loop Vibe Check statico (C0_PRECHECK) in-memory (<500ms)."""
    t0, target = time.perf_counter(), Path(target_path).resolve()
    active_profile, vibe_root = _resolve_vibe_profile(profile, strict_profile), _resolve_vibe_root(target, engine.workspace_root)
    deleted_rel = engine._load_staging_deleted_set(vibe_root)
    if not target.exists():
        return {
            "status": "REFINING", "passed": False, "profile": active_profile, "target": str(target), "delta_k": 10,
            "fitness_q": 28.5714, "q_v2": 0.0, "g_hard": 0, "delta_hard": 1, "certification_tier": "FAIL",
            "vibe_role": "C0_PRECHECK", "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "violations": [f"Target non trovato: {target}"], "ste100_warnings": [],
        }
    files_to_check = collect_vibe_files(target, engine.root, _workspace_root, EXCLUDED_SCAN_DIRS)
    agv_cls = get_ast_guard_validator() if any(p.suffix == ".py" for p in files_to_check) else None
    sast_init, sast_viols = _audit_vibe_sast_init(sast_report)
    state: Dict[str, Any] = {"violations": sast_viols, "ste100_warnings": [], "sast": sast_init, "contract": 0, "drift": 0, "semantic": 0, "high": 0, "medium": 0, "low": 0, "qd_ran": False, "fe_ran": False}
    for fpath in files_to_check:
        _inspect_single_vibe_file(engine, fpath, vibe_root, deleted_rel, agv_cls, state)
    if strict_verify and state["ste100_warnings"]:
        state["drift"] += len(state["ste100_warnings"])
        state["violations"].extend(state["ste100_warnings"])
    measured = ["sast_ast_guard", "mojibake_utf8", "ste100_markdown"]
    if state["qd_ran"]:
        measured.append("quality_diff_ast")
    if state["fe_ran"]:
        measured.append("frontend_static_gate")
    defects = RSIDefectVector(sast_critical=state["sast"], contract_violations=state["contract"], high_findings=state["high"], medium_findings=state["medium"], low_findings=state["low"], doc_drift=state["drift"], semantic_drift_findings=state["semantic"], measured_components=measured, unmeasured_components=["benchmark_suite"])
    return _finalize_vibe_result(target, active_profile, defects, state, files_to_check, t0)


__all__ = [
    "_extract_cove_args_tail", "append_telemetry_record_impl", "check_hard_gate_regression_impl",
    "compute_files_state_hash_impl", "compute_record_hash_impl", "extract_script_supported_flags_impl",
    "get_last_telemetry_hash_impl", "run_benchmark_suite_impl", "run_convergence_loop_impl",
    "run_vibe_check_impl", "verify_cli_flags_cove_impl",
]
