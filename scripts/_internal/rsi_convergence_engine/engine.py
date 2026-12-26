# -*- coding: utf-8 -*-
# [ROLE]: Canonical RSIConvergenceEngine, Canary Holdout evaluator, GT-14 bundle, and CLI facade.
"""
Classe canonica RSIConvergenceEngine, Canary Holdout evaluator, emit_gt14_bundle e dispatcher CLI.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.rsi_convergence_engine import (
    MODE_ITERATION_CAPS,
    RSIDefectVector,
    RSIIterationRecord,
    RSISessionReport,
    VIBE_SCAN_SUFFIXES,  # noqa: F401
    _TELEMETRY_LOCK,
    _collect_overlay_md_files,
    _detect_assertion_epistemic_conflict,  # noqa: F401
    _extract_lhs_op_rhs,  # noqa: F401
    _literals_strictly_distinct,  # noqa: F401
    _numeric_bounds_disjoint,  # noqa: F401
    _parse_single_assertion_ast,  # noqa: F401
    _workspace_root,
    get_healing_snapshot_manager_cls,
    get_reconfigure_streams,
    load_staging_deleted_set_impl,
    resolve_candidate_impl,
)
from _internal.rsi_convergence_engine.ecosystem_verify import verify_ecosystem_impl
from _internal.rsi_convergence_engine.gt14_probes import emit_gt14_bundle_impl
from _internal.rsi_convergence_engine.loop_and_cove import (
    append_telemetry_record_impl,
    check_hard_gate_regression_impl,
    compute_files_state_hash_impl,
    compute_record_hash_impl,
    extract_script_supported_flags_impl,
    get_last_telemetry_hash_impl,
    run_benchmark_suite_impl,
    run_convergence_loop_impl,
    run_vibe_check_impl,
    verify_cli_flags_cove_impl,  # noqa: F401
)
from _internal.rsi_convergence_engine.profiles import (
    compute_delta,
    compute_fitness,
    compute_fitness_v2,
    verify_telemetry_chain_locked,
)
from _internal.rsi_convergence_engine.sast_scanner import scan_sast_and_mojibake_impl

from _internal.rsi_convergence_engine.canary_holdout import (  # noqa: F401
    _CANARY_SPECS,
    _build_canary_tasks_payload,
    _build_single_canary_task,
    _default_holdout_dir,
    _fallback_holdout_dir,
    _is_task_sha256_valid,
    _read_canary_tasks_readonly,
    _read_key_bytes_safe,
    _resolve_canary_read_target,
    _resolve_offrepo_hmac_key,
    _score_single_canary_task,
    _task_digest,
    _task_digest_v2,
    _task_hmac,
    _task_hmac_match,
    _task_hmac_v2,
    _task_sha_match,
    ensure_canary_holdout_file,
    evaluate_canary_holdout,
)
from _internal.rsi_convergence_engine.rsi_cli import (  # noqa: F401
    _CLI_BOOL_FLAGS,
    _CLI_STR_FLAGS,
    _build_rsi_parser,
    _build_verify_opt_kwargs,
    _collect_opt_kwargs,
    _dispatch_rsi_cli_action,
    _dispatch_with_opt,
    _handle_blind_panel_cli,
    _handle_verify_canary_cli,
    _is_blind_panel_cli_cmd,
    _load_cli_test_report,
    _print_verify_result,
    _print_vibe_result,
    _resolve_vibe_target,
    _run_cli_bundle_cmd,
    _run_cli_verify_cmd,
    _run_sbfl_cli,
    run_rsi_cli_impl,
)


class RSIConvergenceEngine:
    """Motore deterministico di convergenza RSI con guardie G1..G6 e Q_v2(S_k)."""

    _TELEMETRY_LOCK = _TELEMETRY_LOCK

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        telemetry_path: Optional[Path] = None,
        root: Optional[Path] = None,
    ) -> None:
        get_reconfigure_streams()
        effective_root = root if root is not None else workspace_root
        self.workspace_root = Path(effective_root).resolve() if effective_root else _workspace_root
        self.root = self.workspace_root
        self.telemetry_path = (
            Path(telemetry_path).resolve()
            if telemetry_path
            else self.workspace_root / "nk_tracking" / "rsi_telemetry.jsonl"
        )
        self._snapshot_mgr_loaded, self._snapshot_mgr = False, None

    @property
    def snapshot_mgr(self) -> Any:
        """Istanzia in modo lazy HealingSnapshotManager."""
        if not self._snapshot_mgr_loaded:
            self._snapshot_mgr_loaded = True
            cls_mgr = get_healing_snapshot_manager_cls()
            self._snapshot_mgr = cls_mgr() if cls_mgr is not None else None
        return self._snapshot_mgr

    @snapshot_mgr.setter
    def snapshot_mgr(self, value: Any) -> None:
        self._snapshot_mgr_loaded, self._snapshot_mgr = True, value

    @staticmethod
    def get_max_iterations(mode: str = "mode_a") -> int:
        return MODE_ITERATION_CAPS.get(mode.lower().strip(), 4)

    @staticmethod
    def evaluate_canary_holdout(
        holdout_path: Optional[Path] = None,
        simulated_outcomes: Optional[Dict[str, str]] = None,
        require_sha256: bool = False,
        require_hmac: bool = False,
    ) -> Dict[str, Any]:
        return evaluate_canary_holdout(
            holdout_path=holdout_path,
            simulated_outcomes=simulated_outcomes,
            require_sha256=require_sha256,
            require_hmac=require_hmac,
        )

    @staticmethod
    def compute_delta(defects: RSIDefectVector, profile: str = "code_rsi") -> int:
        return compute_delta(defects, profile=profile)

    @staticmethod
    def compute_fitness(
        defects: RSIDefectVector, delta_k: Optional[int] = None, profile: str = "code_rsi"
    ) -> float:
        return compute_fitness(defects, delta_k=delta_k, profile=profile)

    @staticmethod
    def compute_fitness_v2(defects: RSIDefectVector, **kwargs: Any) -> Dict[str, Any]:
        return compute_fitness_v2(defects, **kwargs)

    @staticmethod
    def is_converged(defects: RSIDefectVector, profile: str = "code_rsi") -> bool:
        d_k = compute_delta(defects, profile=profile)
        return d_k == 0 and compute_fitness(defects, delta_k=d_k, profile=profile) >= 100.0

    @staticmethod
    def check_hard_gate_regression(
        prev_defects: RSIDefectVector,
        curr_defects: RSIDefectVector,
        strict_monotonic: bool = False,
        *,
        allow_compaction: bool = False,
    ) -> Tuple[bool, str]:
        return check_hard_gate_regression_impl(
            prev_defects,
            curr_defects,
            strict_monotonic=strict_monotonic,
            allow_compaction=allow_compaction,
        )

    @staticmethod
    def compute_files_state_hash(target_files: Sequence[Path | str]) -> str:
        return compute_files_state_hash_impl(target_files)

    @staticmethod
    def _compute_record_hash(record_dict: Dict[str, Any]) -> str:
        return compute_record_hash_impl(record_dict)

    def _get_last_telemetry_hash(self) -> str:
        return get_last_telemetry_hash_impl(self)

    def append_telemetry_record(self, record: RSIIterationRecord) -> RSIIterationRecord:
        return append_telemetry_record_impl(self, record)

    def verify_telemetry_chain(
        self, telemetry_path: Optional[Path] = None
    ) -> Tuple[bool, int, str]:
        return verify_telemetry_chain_locked(
            Path(telemetry_path) if telemetry_path else self.telemetry_path,
            self.workspace_root,
            self._compute_record_hash,
        )

    def run_convergence_loop(
        self,
        evaluate_fn: Callable[[int], RSIDefectVector],
        refine_fn: Optional[Callable[[int, RSIDefectVector], bool]] = None,
        target_files: Optional[Sequence[Path | str]] = None,
        mode: str = "mode_a",
        session_id: Optional[str] = None,
        profile: str = "code_rsi",
        *,
        allow_compaction: bool = False,
    ) -> RSISessionReport:
        return run_convergence_loop_impl(
            self,
            evaluate_fn,
            refine_fn=refine_fn,
            target_files=target_files,
            mode=mode,
            session_id=session_id,
            profile=profile,
            allow_compaction=allow_compaction,
        )

    def _resolve_candidate(
        self,
        root: Path,
        rel_path: str,
        *,
        lane_id: Optional[str] = None,
        staging_dir: Optional[Path] = None,
    ) -> Path:
        return resolve_candidate_impl(root, rel_path, lane_id=lane_id, staging_dir=staging_dir)

    @staticmethod
    def _collect_overlay_md_files(
        root: Path,
        rel_subdir: str,
        recursive: bool = True,
        *,
        lane_id: Optional[str] = None,
        staging_dir: Optional[Path] = None,
    ) -> List[Path]:
        return _collect_overlay_md_files(
            root=root,
            rel_subdir=rel_subdir,
            recursive=recursive,
            lane_id=lane_id,
            staging_dir=staging_dir,
        )

    def _extract_script_supported_flags(
        self, script_path: Path, *, staging_dir: Optional[Path] = None
    ) -> Set[str]:
        return extract_script_supported_flags_impl(script_path, staging_dir=staging_dir)

    def verify_cli_flags_cove(
        self,
        root_dir: Optional[Path] = None,
        *,
        lane_id: Optional[str] = None,
        staging_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        return verify_cli_flags_cove_impl(
            self, root_dir=root_dir, lane_id=lane_id, staging_dir=staging_dir
        )

    def run_vibe_check(
        self,
        target_path: Path | str,
        profile: str = "vibe_sprint_micro_rsi",
        sast_report: Optional[Path | str] = None,
        strict_verify: bool = False,
        strict_profile: bool = False,
    ) -> Dict[str, Any]:
        return run_vibe_check_impl(
            self,
            target_path,
            profile=profile,
            sast_report=sast_report,
            strict_verify=strict_verify,
            strict_profile=strict_profile,
        )

    def run_benchmark_suite(
        self,
        benchmark_suite: Path | str,
        root_dir: Optional[Path] = None,
        lane_id: Optional[str] = None,
        staging_dir: Optional[Path] = None,
        with_coverage: bool = False,
    ) -> Dict[str, Any]:
        return run_benchmark_suite_impl(
            self,
            benchmark_suite,
            root_dir=root_dir,
            lane_id=lane_id,
            staging_dir=staging_dir,
            with_coverage=with_coverage,
        )

    @staticmethod
    def _load_staging_deleted_set(
        root: Path, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None
    ) -> Set[str]:
        return load_staging_deleted_set_impl(root, lane_id=lane_id, staging_dir=staging_dir)

    def _scan_sast_and_mojibake(
        self,
        root: Path,
        sast_report: Optional[Path | str] = None,
        lane_id: Optional[str] = None,
        staging_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        return scan_sast_and_mojibake_impl(
            self, root, sast_report=sast_report, lane_id=lane_id, staging_dir=staging_dir
        )

    def verify_convergence(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        return self.verify_ecosystem(*args, **kwargs)

    def verify_ecosystem(
        self,
        root_dir: Optional[Path] = None,
        run_pytest: bool = False,
        profile: str = "code_rsi",
        benchmark_suite: Optional[str] = None,
        sast_report: Optional[Path | str] = None,
        strict_verify: bool = False,
        persist_telemetry: bool = False,
        test_report: Optional[Dict[str, Any]] = None,
        dast_report: Optional[Path | str] = None,
        mutation_report: Optional[Any] = None,
        allowed_files: Optional[Union[str, Sequence[str]]] = None,
        scan_prod_frontend: bool = False,
        coverage_report: Optional[Path | str] = None,
        strict_profile: bool = False,
        diff_aware: bool = False,
        allow_injected_test_report: bool = True,
        strict_unmeasured_gate: bool = False,
        lane_id: Optional[str] = None,
        staging_dir: Optional[Path] = None,
        with_coverage: bool = False,
        blind_panel_report: Optional[Any] = None,
        intake_trace: bool = False,
        intake_spec: Optional[Union[str, Path]] = None,
    ) -> Dict[str, Any]:
        return verify_ecosystem_impl(
            self,
            root_dir=root_dir,
            run_pytest=run_pytest,
            profile=profile,
            benchmark_suite=benchmark_suite,
            sast_report=sast_report,
            strict_verify=strict_verify,
            persist_telemetry=persist_telemetry,
            test_report=test_report,
            dast_report=dast_report,
            mutation_report=mutation_report,
            allowed_files=allowed_files,
            scan_prod_frontend=scan_prod_frontend,
            coverage_report=coverage_report,
            strict_profile=strict_profile,
            diff_aware=diff_aware,
            allow_injected_test_report=allow_injected_test_report,
            strict_unmeasured_gate=strict_unmeasured_gate,
            lane_id=lane_id,
            staging_dir=staging_dir,
            with_coverage=with_coverage,
            blind_panel_report=blind_panel_report,
            intake_trace=intake_trace,
            intake_spec=intake_spec,
        )

    def emit_gt14_bundle(
        self,
        workspace_root: Optional[Union[str, Path]] = None,
        with_dast: bool = False,
        strict_verify: bool = False,
        output_path: Optional[Union[str, Path]] = None,
        mutation_report: Optional[Any] = None,
        dast_report: Optional[Union[str, Path]] = None,
        allowed_files: Optional[Union[str, Sequence[str]]] = None,
        scan_prod_frontend: bool = False,
        diff_aware: bool = False,
        profile: Optional[str] = None,
        lane_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        return emit_gt14_bundle_impl(
            self,
            workspace_root=workspace_root,
            with_dast=with_dast,
            strict_verify=strict_verify,
            output_path=output_path,
            mutation_report=mutation_report,
            dast_report=dast_report,
            allowed_files=allowed_files,
            scan_prod_frontend=scan_prod_frontend,
            diff_aware=diff_aware,
            profile=profile,
            lane_id=lane_id,
        )


def emit_gt14_bundle(
    workspace_root: Optional[Union[str, Path]] = None,
    with_dast: bool = False,
    strict_verify: bool = False,
    output_path: Optional[Union[str, Path]] = None,
    mutation_report: Optional[Any] = None,
    dast_report: Optional[Union[str, Path]] = None,
    allowed_files: Optional[Union[str, Sequence[str]]] = None,
    scan_prod_frontend: bool = False,
    diff_aware: bool = False,
    profile: Optional[str] = None,
    lane_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Funzione di modulo per eseguire emit_gt14_bundle in-process."""
    root = Path(workspace_root).resolve() if workspace_root else _workspace_root
    return RSIConvergenceEngine(workspace_root=root, root=root).emit_gt14_bundle(
        workspace_root=root,
        with_dast=with_dast,
        strict_verify=strict_verify,
        output_path=output_path,
        mutation_report=mutation_report,
        dast_report=dast_report,
        allowed_files=allowed_files,
        scan_prod_frontend=scan_prod_frontend,
        diff_aware=diff_aware,
        profile=profile,
        lane_id=lane_id,
    )


def run_rsi_cli(
    argv: Optional[Sequence[str]] = None,
    default_root: Optional[Path] = None,
    ensure_exports_fn: Optional[Callable[[], Any]] = None,
) -> int:
    """Esegue il parser CLI consolidato del motore di convergenza RSI."""
    return run_rsi_cli_impl(
        RSIConvergenceEngine,
        argv=argv,
        default_root=default_root,
        ensure_exports_fn=ensure_exports_fn,
    )


__all__ = [
    "RSIConvergenceEngine",
    "VIBE_SCAN_SUFFIXES",
    "emit_gt14_bundle",
    "ensure_canary_holdout_file",
    "run_rsi_cli",
    "run_rsi_cli_impl",
]
