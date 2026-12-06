# -*- coding: utf-8 -*-
"""Selettore deterministico pure-stdlib del regime di orchestrazione (R0..R4)."""

from __future__ import annotations

import re
from typing import Dict, Optional, Sequence

_R4_CUE_RE = re.compile(
    r"\b(?:teamwork|verticale|end[- ]to[- ]end)\b",
    re.IGNORECASE,
)
_R3_CUE_RE = re.compile(
    r"\b(?:swarm|sciame|multi[- ]agente|parallelo)\b",
    re.IGNORECASE,
)
_DISJOINT_CUE_RE = re.compile(
    r"\b(?:swarm|sciame|multi[- ]agente|parallelo|multi[- ]dominio|disjoint|disgiunt[iae]?)\b",
    re.IGNORECASE,
)


def _regime_result(regime: str, rationale: str, quota_impact: str) -> Dict[str, str]:
    return {
        "recommended_regime": regime,
        "regime_rationale": rationale,
        "quota_impact": quota_impact,
    }


def _is_r0_regime(rec_mode: str, read_only: bool, file_count: int, phase_count: int) -> bool:
    return (read_only or rec_mode == "mode_d") and file_count <= 3 and phase_count < 2


def _is_r4_regime(text: str, file_count: int) -> bool:
    if file_count < 0 or file_count > 8:
        return False
    return bool(_R4_CUE_RE.search(text)) and not _DISJOINT_CUE_RE.search(text)


def _is_r3_regime(text: str, phase_count: int, file_count: int, skill_count: int) -> bool:
    return phase_count >= 2 or file_count >= 4 or skill_count >= 3 or bool(_R3_CUE_RE.search(text))


def _is_r2_regime(rec_mode: str, file_count: int, loc: int) -> bool:
    return rec_mode in ("mode_a", "mode_b") or (2 <= file_count <= 3) or loc > 150


def select_execution_regime(
    prompt_text: str,
    *,
    rec_mode: str = "mode_c",
    read_only: bool = False,
    domain_id: str = "DOM-03",
    matched_skills: Sequence[str] = (),
    files: Optional[Sequence[str]] = None,
    changed_lines: Optional[int] = None,
    phase_count: int = 0,
) -> Dict[str, str]:
    """Seleziona il regime operativo R0..R4 e l'impatto quota senza dipendenze esterne."""
    text = prompt_text or ""
    file_count = len(files or ())
    skill_count = len(matched_skills or ())
    loc = max(0, int(changed_lines or 0))
    if _is_r0_regime(rec_mode, read_only, file_count, phase_count):
        return _regime_result("R0", f"Read-only/Mode D ({domain_id}, files={file_count})", "LOW")
    if _is_r4_regime(text, file_count):
        return _regime_result("R4", f"Vertical/Teamwork pod ({domain_id}, files={file_count})", "HIGH")
    if _is_r3_regime(text, phase_count, file_count, skill_count):
        return _regime_result(
            "R3", f"Multi-wave/Swarm ({domain_id}, phases={phase_count}, files={file_count})", "HIGH"
        )
    if _is_r2_regime(rec_mode, file_count, loc):
        return _regime_result(
            "R2", f"Structured sprint ({domain_id}, mode={rec_mode}, files={file_count}, loc={loc})", "MEDIUM"
        )
    return _regime_result("R1", f"Single-leaf Mode C ({domain_id}, loc={loc})", "LOW")
