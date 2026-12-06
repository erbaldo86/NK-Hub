"""Motore SBFLEngine unificato in sbfl_pytest_bridge."""

from __future__ import annotations

import os
import traceback
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from _internal.sbfl_pytest_bridge import _ensure_staging_pkg

_ensure_staging_pkg(Path(__file__).resolve().parent)

from _internal.sbfl_pytest_bridge.coverage_matrix import CoverageMatrix  # noqa: F401
from _internal.sbfl_pytest_bridge.models import (
    SBFL_MAX_TOKEN_BUDGET,
    CoverageRecord,
    SBFLLocation,
    SBFLScore,
    SpectrumCounts,
    calculate_dstar,
    calculate_ochiai,
    calculate_tarantula,
    calibrate_coincidental_correctness,
)
from _internal.sbfl_pytest_bridge.scoring_helpers import (
    matches_rel_hint,
    normalize_rel_hint,
    split_stmt,
    stmt_matches_hint,
)

try:
    from schemas.nk_ipc_contracts import OchiaiDiagnosticPayload
except ImportError:
    from scripts.schemas.nk_ipc_contracts import OchiaiDiagnosticPayload


class SBFLEngine:
    """Orchestratore per la diagnostica Spectrum-Based Fault Localization."""

    def __init__(self, alpha: float = 2.0, cc_gamma: float = 0.5) -> None:
        self.alpha = alpha
        self.cc_gamma = cc_gamma

    def analyze(
        self,
        matrix: CoverageMatrix,
        def_use_weights: Optional[Dict[str, float]] = None,
    ) -> List[SBFLScore]:
        """Calcola tutte le metriche SBFL e restituisce la classifica ordinata."""
        weights = def_use_weights or {}
        scores: List[SBFLScore] = []

        for stmt in matrix.statements:
            spectrum = matrix.get_spectrum(stmt)
            och = calculate_ochiai(spectrum)
            tar = calculate_tarantula(spectrum)
            dst = calculate_dstar(spectrum, alpha=self.alpha)

            du_weight = weights.get(stmt, 0.0)
            cal_och = calibrate_coincidental_correctness(
                spectrum=spectrum,
                def_use_weight=du_weight,
                gamma=self.cc_gamma,
            )

            scores.append(
                SBFLScore(
                    statement=stmt,
                    ochiai=round(och, 6),
                    tarantula=round(tar, 6),
                    dstar=round(dst, 6),
                    calibrated_ochiai=round(cal_och, 6),
                    spectrum=spectrum,
                    rank=1,
                )
            )

        scores.sort(
            key=lambda x: (x.calibrated_ochiai, x.ochiai, x.dstar),
            reverse=True,
        )

        ranked_scores: List[SBFLScore] = []
        for rank_idx, s in enumerate(scores, start=1):
            ranked_scores.append(
                SBFLScore(
                    statement=s.statement,
                    ochiai=s.ochiai,
                    tarantula=s.tarantula,
                    dstar=s.dstar,
                    calibrated_ochiai=s.calibrated_ochiai,
                    spectrum=s.spectrum,
                    rank=rank_idx,
                )
            )

        return ranked_scores

    def generate_diagnostic_payload(
        self,
        ranked_scores: Sequence[SBFLScore],
        flaky_filtered_count: int = 0,
        top_k: int = 3,
    ) -> OchiaiDiagnosticPayload:
        """Genera il payload diagnostico compatto garantito sotto 80 token."""
        if not ranked_scores:
            return OchiaiDiagnosticPayload(
                top_fault="NONE:0",
                ochiai_score=0.0,
                spectrum_tuple=(0, 0, 0, 0),
                top_candidates=[],
                flaky_filtered_count=flaky_filtered_count,
            )

        top_item = ranked_scores[0]
        spec = top_item.spectrum
        spec_tuple = (spec.n_ef, spec.n_ep, spec.n_nf, spec.n_np)

        top_k_items = ranked_scores[:top_k]
        candidates = [(item.statement, item.ochiai) for item in top_k_items]

        payload = OchiaiDiagnosticPayload(
            top_fault=top_item.statement,
            ochiai_score=top_item.ochiai,
            spectrum_tuple=spec_tuple,
            top_candidates=candidates,
            flaky_filtered_count=flaky_filtered_count,
        )

        estimated_tokens = payload.estimate_token_count()
        if estimated_tokens > SBFL_MAX_TOKEN_BUDGET:
            payload = OchiaiDiagnosticPayload(
                top_fault=top_item.statement,
                ochiai_score=top_item.ochiai,
                spectrum_tuple=spec_tuple,
                top_candidates=[(top_item.statement, top_item.ochiai)],
                flaky_filtered_count=flaky_filtered_count,
            )

        return payload

    @staticmethod
    def extract_from_exception(
        exc: BaseException, relevant_file_hint: Optional[str] = None
    ) -> SBFLLocation:
        """Estrae la localizzazione del guasto Ochiai a partire da una eccezione Python."""
        tb = exc.__traceback__
        frames = traceback.extract_tb(tb)
        spectrum = SpectrumCounts(n_ef=1, n_ep=0, n_nf=0, n_np=0)
        ochiai_score = calculate_ochiai(spectrum)
        tar_score = calculate_tarantula(spectrum)
        dst_score = calculate_dstar(spectrum)

        if not frames:
            return SBFLLocation(
                file_path="unknown",
                line_number=1,
                suspiciousness=ochiai_score,
                error_type=type(exc).__name__,
                error_message=str(exc),
                failing_line_content="",
                tarantula=tar_score,
                dstar=dst_score,
            )

        target_frame = frames[-1]
        if relevant_file_hint:
            hint_norm = os.path.normcase(relevant_file_hint).replace("\\", "/")
            for f in reversed(frames):
                if hint_norm in os.path.normcase(f.filename).replace("\\", "/"):
                    target_frame = f
                    break

        line_no = target_frame.lineno or 1
        line_code = target_frame.line or ""

        return SBFLLocation(
            file_path=target_frame.filename,
            line_number=line_no,
            suspiciousness=ochiai_score,
            error_type=type(exc).__name__,
            error_message=str(exc),
            failing_line_content=line_code,
            tarantula=tar_score,
            dstar=dst_score,
        )


def _score_matches_pref(score: SBFLScore, pref_file: str, pref_line: int) -> bool:
    """Confronta uno SBFLScore con un frame di traceback relpath-aware su Windows."""
    s_file, s_line = split_stmt(score.statement)
    if s_line != pref_line:
        return False
    norm_pref = normalize_rel_hint(pref_file)
    return matches_rel_hint(s_file, norm_pref)


def _pick_top_score_with_traceback(
    ranked: Sequence[SBFLScore], preferred_locations: Sequence[Tuple[str, int]]
) -> SBFLScore:
    """Seleziona il top SBFLScore preferendo il frame traceback in caso di parita."""
    top = ranked[0]
    top_key = (top.calibrated_ochiai, top.ochiai, top.dstar)
    tied = [s for s in ranked if (s.calibrated_ochiai, s.ochiai, s.dstar) == top_key]
    if len(tied) <= 1 or not preferred_locations:
        return top
    for pref_file, pref_line in preferred_locations:
        for cand in tied:
            if _score_matches_pref(cand, pref_file, pref_line):
                return cand
    return top


def rank_bridge_coverage(
    records: Sequence[CoverageRecord],
    norm_hint: Optional[str] = None,
    preferred_locations: Optional[Sequence[Tuple[str, int]]] = None,
) -> Tuple[Optional[SBFLScore], List[SBFLScore], OchiaiDiagnosticPayload]:
    """Costruisce CoverageMatrix e classifica con SBFLEngine scegliendo il guasto top."""
    filtered = [
        CoverageRecord(
            test_id=rec.test_id,
            passed=rec.passed,
            executed_statements=[
                stmt for stmt in rec.executed_statements if stmt_matches_hint(stmt, norm_hint)
            ],
        )
        for rec in records
    ]
    matrix = CoverageMatrix.from_records(filtered)
    engine = SBFLEngine()
    if matrix.num_statements == 0:
        return None, [], engine.generate_diagnostic_payload([])
    ranked = engine.analyze(matrix)
    payload = engine.generate_diagnostic_payload(ranked)
    best = _pick_top_score_with_traceback(ranked, preferred_locations or ())
    return best, ranked, payload
