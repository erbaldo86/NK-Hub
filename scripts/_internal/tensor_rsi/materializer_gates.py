# -*- coding: utf-8 -*-
# [ROLE]: Deterministic GATE_1..6 evaluation and snapshot truth/measurement helpers for Tensor-RSI.
"""Valutazione deterministica dei 6 gate canonici GATE_1..6 per il materializer Tensor-RSI."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional, Tuple, Union

from _internal.tensor_rsi.schemas import (
    GateNameLiteral,
    GateStatusSummary,
    MetricSnapshot,
    ParetoDecisionResult,
    RSIReasoningFrame,
    load_tensor_v3_config,
)

_DEFAULT_GATE_ORDER: Tuple[GateNameLiteral, ...] = (
    "GATE_1_SCOPE",
    "GATE_2_CODE_GROUNDING",
    "GATE_3_BRIEF_GROUNDING",
    "GATE_4_PRESERVATION",
    "GATE_5_TRUTH_DAST",
    "GATE_6_RSI_CONVERGENCE",
)


def _is_g5_truth_ok(snapshot: MetricSnapshot) -> bool:
    return all(
        (
            snapshot.sast_critical == 0,
            snapshot.dast_passed == 1,
            snapshot.mock_count == 0,
            snapshot.deception_gaming_count == 0,
            snapshot.s_taint == 0,
            snapshot.poc_confirmed_exploits == 0,
            snapshot.f_holdout == 0,
            snapshot.dry_run == 0,
        )
    )


def _is_snapshot_measured(snapshot: MetricSnapshot) -> bool:
    return (
        snapshot.certification_tier != "UNMEASURED"
        and not snapshot.unmeasured_reasons
        and snapshot.dry_run == 0
    )


def _ordered_gate_names(
    workspace_root: Optional[Union[str, Path]] = None,
) -> Tuple[GateNameLiteral, ...]:
    rules = load_tensor_v3_config(workspace_root).get("gate_rules", {})
    valid = set(_DEFAULT_GATE_ORDER)
    items = [
        (int(v.get("order", 99)), k) for k, v in rules.items() if k in valid and isinstance(v, dict)
    ]
    if len(items) == len(_DEFAULT_GATE_ORDER):
        return tuple(k for _, k in sorted(items))  # type: ignore[return-value]
    return _DEFAULT_GATE_ORDER


def map_gates(
    snapshot: MetricSnapshot,
    *,
    reasoning_frame: Optional[RSIReasoningFrame] = None,
    pareto: Optional[ParetoDecisionResult] = None,
    conservation_ok: bool = True,
    tier1_ok: bool = True,
    ast_ok: Optional[bool] = None,
    staging_confined: bool = True,
    workspace_root: Optional[Union[str, Path]] = None,
) -> GateStatusSummary:
    """Valuta in ordine deterministico i 6 gate canonici restituendo GateStatusSummary."""
    has_hyp = reasoning_frame is None or len(reasoning_frame.hypotheses) >= 2
    g2_ast = snapshot.contract_violations == 0 if ast_ok is None else bool(ast_ok)
    g6_ok = (
        snapshot.g_hard == 1
        and _is_snapshot_measured(snapshot)
        and (pareto is None or pareto.accepted)
    )
    details: Dict[str, bool] = {
        "GATE_1_SCOPE": snapshot.scope_creep == 0 and bool(staging_confined),
        "GATE_2_CODE_GROUNDING": g2_ast and snapshot.hallucinated_refs == 0,
        "GATE_3_BRIEF_GROUNDING": snapshot.contract_violations == 0 and has_hyp,
        "GATE_4_PRESERVATION": bool(conservation_ok and tier1_ok),
        "GATE_5_TRUTH_DAST": _is_g5_truth_ok(snapshot),
        "GATE_6_RSI_CONVERGENCE": g6_ok,
    }
    order = _ordered_gate_names(workspace_root)
    passed_gates = [g for g in order if details[g]]
    failed_gates = [g for g in order if not details[g]]
    last_gate: GateNameLiteral = failed_gates[0] if failed_gates else "ALL_PASSED"  # type: ignore[assignment]
    return GateStatusSummary(
        last_cold_review_gate=last_gate,
        passed_gates=tuple(passed_gates),
        failed_gates=tuple(failed_gates),
        gate_details=details,
    )


__all__ = [
    "map_gates",
]
