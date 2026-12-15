# -*- coding: utf-8 -*-
"""SSOT pure-stdlib (-I -S) per classificazione query Q&A read-only vs verbi di scrittura."""

from __future__ import annotations

import re
from typing import Tuple

_ZW_TRANS = str.maketrans("", "", "\u200b\u200c\u200d\u2060\ufeff")

QA_SHELL_META_TOKENS: Tuple[str, ...] = (";", "&&", "||", "|", "`", "$(", ">")

QA_READONLY_QUERY_RE = re.compile(
    r"(?:\b(?:che\s+cos['’]?[eè]|cos['’]?[eè]|cosa\s+(?:[eè]|significa|fa|sono|succede)|"
    r"spiega(?:mi|re)?|descrivi(?:mi)?|illustra(?:mi)?|riassumi(?:mi)?|"
    r"analizz(?:a|ami|are)|confront(?:a|ami|are)|valut(?:a|ami|are)|"
    r"esamin(?:a|ami|are)|ispezion(?:a|ami|are)|elenc(?:a|ami|are)|"
    r"report\s+(?:finale|evolutivo|tecnico|di\s+stato)|"
    r"come\s+(?:funziona|funzionano|lavora|[eè]\s+fatto)|perch[eé]|"
    r"quali\s+sono|qual\s+[eè]|what\s+(?:is|are|does|do)|explain|"
    r"how\s+(?:does|do|is|are|to)|why(?:\s+(?:does|do|is|are))?|"
    r"describe|summarize|tell\s+me\s+(?:about|how|what)|status)\b)",
    re.IGNORECASE,
)

QA_WRITE_BLOCK_RE = re.compile(
    r"\b(?:"
    r"add|append|build|change|clean|cleanup|commit|create|delete|deploy|edit|fix|generate|"
    r"implement|install|migrate|modify|patch|push|refactor|refactoring|remove|rename|"
    r"replace|run|scaffold|setup|update|upgrade|write|"
    r"aggiung(?:i|ere)|aggiorn(?:a|are)|applic(?:a|are)|cancell(?:a|are)|"
    r"corregg(?:i|ere)|cre(?:a|are)|edit(?:a|are)|elimin(?:a|are)|esegu(?:i|ire)|esporta(?:re)?|"
    r"fixa|gener(?:a|are)|implement(?:a|are)|install(?:a|are)|migr(?:a|are)|"
    r"modific(?:a|are)|patcha|pulisc(?:i|re)|pulire|refattorizza|rifattorizza|"
    r"rimuov(?:i|ere)|rinomin(?:a|are)|riscriv(?:i|ere)|salva(?:re)?|scriv(?:i|ere)|"
    r"(?<!\bil\s)(?<!\bun\s)(?<!\bal\s)(?<!\bdel\s)(?<!\bnel\s)(?<!\bsul\s)(?<!\buno\s)(?<!\bquel\s)"
    r"(?<!\bdi\s)(?<!\bdal\s)(?<!\bcol\s)(?<!\btale\s)(?<!\bogni\s)(?<!\bmio\s)(?<!\btuo\s)(?<!\bsuo\s)"
    r"(?<!\bquesto\s)(?<!\bnostro\s)(?<!\bintero\s)(?<!\bdello\s)sistema\b|sistemare|"
    r"smont(?:a|are)|sostituisc(?:i|re)|sostituire|spost(?:a|are)"
    r")\b",
    re.IGNORECASE,
)

_QA_OPERATIONAL_BLOCK_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_-])--promote-staging\b|"
    r"\b(?:write_file|edit_file|write_to_file|set-content|out-file|remove-item|"
    r"rm\s+-[rf]{1,2}|rmdir\s+/s|drop\s+(?:table|database)|delete\s+from)\b)",
    re.IGNORECASE,
)

_HANDOFF_BLOCK_MARKERS: Tuple[str, ...] = (
    "[nk-anchor:",
    "handoff_v2:",
    "passive_session_state_handoff",
)


def is_pure_qa_readonly_prompt(prompt: str) -> bool:
    """True solo per domande/query Q&A pure prive di verbi di scrittura, meta-token shell o target mutanti."""
    clean = (prompt or "").translate(_ZW_TRANS).strip()
    if not clean or len(clean) > 1500:
        return False
    low = clean.lower()
    if any(marker in low for marker in _HANDOFF_BLOCK_MARKERS):
        return False
    if any(tok in clean for tok in QA_SHELL_META_TOKENS):
        return False
    if not (clean.endswith("?") or QA_READONLY_QUERY_RE.search(low)):
        return False
    if QA_WRITE_BLOCK_RE.search(low):
        return False
    return not _QA_OPERATIONAL_BLOCK_RE.search(low)


__all__ = [
    "QA_READONLY_QUERY_RE",
    "QA_SHELL_META_TOKENS",
    "QA_WRITE_BLOCK_RE",
    "is_pure_qa_readonly_prompt",
]
