# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib IntentTrack and IntentCategory classifier for Tensor-RSI (DOM-01).
"""Classificatore compatto pure-stdlib di IntentTrack e IntentCategory per Tensor RSI (decoupled da
vibe_sprint_router).
"""

from __future__ import annotations

import re
from typing import Dict, Literal

IntentTrack = Literal["IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC"]
IntentCategory = Literal["CODE_BUILD", "AUDIT_RO", "SPEC_DOC", "MICRO_VIBE"]

_CONTROL_RE = re.compile(
    r"\b(?:audit|verifica|controlla|check|status|report|spiega|explain|review|inspect|"
    r"read[- ]?only|solo\s+lettura|non\s+modificare|senza\s+modificare)\b",
    re.IGNORECASE,
)
_WRITE_RE = re.compile(
    r"\b(?:scrivi|crea|modifica|implementa|sviluppa|aggiungi|rimuovi|elimina|correggi|fix|patch|refactor|ottimizza|snellisci|write|edit|create|update|delete|build|add|remove)\b",
    re.IGNORECASE,
)
_NEG_WRITE_RE = re.compile(
    r"\b(?:non|senza|vietato|mai|not|don't|do\s+not|without|never)\s+(?:modificare|scrivere|toccare|cancellare|eliminare|edit|write|modify|delete|change)\b",
    re.IGNORECASE,
)
_DOC_RE = re.compile(
    r"\b(?:readme|doc|docs|documentazione|spec|prd|adr|decisions\.md|markdown|glossario|changelog)\b",
    re.IGNORECASE,
)
_OPT_RE = re.compile(
    r"\b(?:ottimizza|optimiz|refactor|snellisci|velocizza|latency|latenza|token|perf|performance|cleanup|pulizia|compact|compress|dedup|riduci)\b",
    re.IGNORECASE,
)
_TRACK_TO_CATEGORY: Dict[str, IntentCategory] = {
    "IMPROVEMENT": "CODE_BUILD",
    "OPTIMIZATION": "CODE_BUILD",
    "CONTROL": "AUDIT_RO",
    "DOC_SPEC": "SPEC_DOC",
}


def classify_intent_track(prompt: str) -> IntentTrack:
    """Classifica il prompt in IMPROVEMENT, OPTIMIZATION, CONTROL o DOC_SPEC."""
    raw = str(prompt or "").strip()
    if not raw:
        return "CONTROL"
    low = raw.lower()
    has_neg = bool(_NEG_WRITE_RE.search(low))
    has_write = (not has_neg) and bool(_WRITE_RE.search(low))
    if not has_write and (has_neg or _CONTROL_RE.search(low)):
        return "CONTROL"
    if (
        _DOC_RE.search(low)
        and not _OPT_RE.search(low)
        and not re.search(r"\b(?:codice|script|test|py|js|ts|api|bug)\b", low)
    ):
        return "DOC_SPEC"
    if _OPT_RE.search(low):
        return "OPTIMIZATION"
    return "IMPROVEMENT" if has_write else "CONTROL"


def resolve_intent_category(track: IntentTrack, *, is_micro: bool = False) -> IntentCategory:
    """Risolve la categoria operativa del tensore di politica."""
    if track == "CONTROL":
        return "AUDIT_RO"
    if track == "DOC_SPEC":
        return "SPEC_DOC"
    return "MICRO_VIBE" if is_micro else _TRACK_TO_CATEGORY.get(track, "CODE_BUILD")


__all__ = [
    "IntentCategory",
    "IntentTrack",
    "classify_intent_track",
    "resolve_intent_category",
]
