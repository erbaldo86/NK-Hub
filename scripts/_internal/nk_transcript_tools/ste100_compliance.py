# -*- coding: utf-8 -*-
# [ROLE]: Code-safe ASD-STE100 Markdown compliance validator for nk_transcript_tools.
"""Validatore ASD-STE100 code-safe su Markdown per il pacchetto nk_transcript_tools."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

_STE100_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_STE100_INLINE_SPAN_RE = re.compile(r"(`+)(?:(?!\1).)+?\1")
_STE100_EMPTY_BACKTICKS_RE = re.compile(r"`+")
_STE100_MD_LINK_URL_RE = re.compile(r"\[([^\]]+)\]\((?:[^()\s]|\([^()\s]*\))+\)")
_STE100_URL_RE = re.compile(r"(?:https?://|file:///|conversation://)\S+", re.IGNORECASE)
_STE100_TABLE_SEP_RE = re.compile(
    r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$|^\s*\|[\s:\-\|]+\|\s*$"
)
_STE100_HR_RE = re.compile(r"^\s*(?:-\s*-\s*-[-\s]*|\*\s*\*\s*\*[\*\s]*|_\s*_\s*_[_\s]*)$")
_STE100_LIST_PREFIX_RE = re.compile(r"^\s*(?:>+\s*)*(?:[-*+]\s+|\d+\.\s+|#{1,6}\s+)*")
_STE100_STRUCT_LINE_RE = re.compile(r"^\s*(?:[#>|]|[-*+]\s|\d+[.)]\s)")
_STE100_SPACED_DASH_ALL_RE = re.compile(r" [\u2014\u2013-] ")
_STE100_ABBREV_RE = re.compile(
    r"\b(es|fig|art|dott|prof|cap|sez|pag|ecc|vs|v|n|cfr)\.", re.IGNORECASE
)
_STE100_IDENTIFIER_DOT_RE = re.compile(r"(?<=\w)\.(?=\w)")
_STE100_SENTENCE_SPLIT_RE = re.compile(r"[.!?]+")
_STE100_ALPHA_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]+")


def _strip_ste100_html_comments(raw_line: str, in_html_comment: bool) -> Tuple[str, bool]:
    """Rimuove commenti HTML inline o multilinea tracciando lo stato del blocco."""
    work_line = raw_line
    if in_html_comment:
        if (end_idx := work_line.find("-->")) == -1:
            return "", True
        work_line, in_html_comment = work_line[end_idx + 3 :], False
    work_line = re.sub(r"<!--.*?-->", " ", work_line)
    if (start_comment := work_line.find("<!--")) != -1:
        return work_line[:start_comment], True
    return work_line, in_html_comment


def _check_ste100_segment(
    seg: str,
    line_idx: int,
    max_sentence_words: int,
    dash_violation_on_line: bool,
) -> Tuple[List[str], int, bool]:
    """Valida un segmento di riga Markdown rispetto a trattini spaziati e lunghezza frasi."""
    seg_violations, checked = [], 0
    seg_body = _STE100_LIST_PREFIX_RE.sub("", seg)
    if not dash_violation_on_line and _STE100_SPACED_DASH_ALL_RE.search(seg_body):
        seg_violations.append(
            f"Riga {line_idx}: Rilevato inciso con trattino spaziato vietato da [RULE-STE100]."
        )
        dash_violation_on_line = True
    clean_seg = _STE100_IDENTIFIER_DOT_RE.sub("", _STE100_ABBREV_RE.sub(r"\1", seg_body))
    for raw_sent in _STE100_SENTENCE_SPLIT_RE.split(clean_seg):
        sent_norm = raw_sent.replace("\u2014", " ").replace("\u2013", " ").replace("/", " ").strip()
        words = _STE100_ALPHA_WORD_RE.findall(sent_norm) if sent_norm else []
        if not words:
            continue
        checked += 1
        if len(words) > max_sentence_words:
            seg_violations.append(
                f"Riga {line_idx}: Frase troppo lunga ({len(words)} parole > {max_sentence_words})."
            )
    return seg_violations, checked, dash_violation_on_line


def _is_ste100_skippable_line(stripped_work: str) -> bool:
    """Restituisce True per righe non prosastiche escluse dal controllo STE100."""
    return (
        not stripped_work
        or stripped_work.startswith(("http://", "https://", "file:///", "conversation://"))
        or bool(_STE100_HR_RE.match(stripped_work))
        or ("--" in stripped_work and bool(_STE100_TABLE_SEP_RE.match(stripped_work)))
    )


def _advance_ste100_block_state(
    raw_line: str,
    stripped: str,
    state: Tuple[bool, bool, bool, str, int],
) -> Tuple[bool, Tuple[bool, bool, bool, str, int]]:
    """Aggiorna lo stato di blocchi frontmatter, code fence e yaml_metadata_card."""
    seen_first, in_fm, in_card, fence_ch, fence_len = state
    if not seen_first:
        if not stripped:
            return True, state
        seen_first = True
        if stripped == "---":
            return True, (seen_first, True, in_card, fence_ch, fence_len)
    elif in_fm:
        return True, (seen_first, stripped not in ("---", "..."), in_card, fence_ch, fence_len)
    if fence_ch:
        closed = bool(re.match(rf"^\s*({re.escape(fence_ch)}{{{fence_len},}})\s*$", raw_line))
        next_ch, next_len = ("", 0) if closed else (fence_ch, fence_len)
        return True, (seen_first, in_fm, in_card, next_ch, next_len)
    if m_open := _STE100_FENCE_OPEN_RE.match(raw_line):
        return True, (seen_first, in_fm, in_card, m_open.group(1)[0], len(m_open.group(1)))
    is_card = in_card or "<yaml_metadata_card>" in stripped
    next_card = ("</yaml_metadata_card>" not in stripped) if is_card else False
    return is_card, (seen_first, in_fm, next_card, fence_ch, fence_len)


def _mask_ste100_text(raw_text: str) -> str:
    no_bt = _STE100_EMPTY_BACKTICKS_RE.sub("", _STE100_INLINE_SPAN_RE.sub("CODETOKEN", raw_text))
    return _STE100_URL_RE.sub("URLTOKEN", _STE100_MD_LINK_URL_RE.sub(r"\1", no_bt))


def _flush_ste100_paragraph(
    para_lines: List[str],
    para_start_line: int,
    max_sentence_words: int,
    violations: List[str],
) -> int:
    if not para_lines:
        return 0
    masked = _mask_ste100_text(" ".join(para_lines))
    seg_v, seg_chk, _ = _check_ste100_segment(masked, para_start_line, max_sentence_words, False)
    violations.extend(seg_v)
    para_lines.clear()
    return seg_chk


def _check_ste100_struct_line(
    masked: str,
    is_table: bool,
    line_idx: int,
    max_sentence_words: int,
    violations: List[str],
) -> int:
    checked = 0
    dash_seen = False
    for seg in masked.split("|") if is_table else [masked]:
        if not seg.strip():
            continue
        seg_v, seg_chk, dash_seen = _check_ste100_segment(
            seg, line_idx, max_sentence_words, dash_seen
        )
        violations.extend(seg_v)
        checked += seg_chk
    return checked


def _process_ste100_work_line(
    work_line: str,
    line_idx: int,
    max_sentence_words: int,
    para_lines: List[str],
    para_start_line: int,
    violations: List[str],
) -> Tuple[int, int]:
    stripped_work = work_line.strip()
    if _is_ste100_skippable_line(stripped_work):
        return _flush_ste100_paragraph(
            para_lines, para_start_line, max_sentence_words, violations
        ), para_start_line
    masked = _mask_ste100_text(work_line)
    is_table = "|" in masked and (stripped_work.startswith("|") or stripped_work.endswith("|"))
    if is_table or _STE100_STRUCT_LINE_RE.match(stripped_work):
        checked = _flush_ste100_paragraph(
            para_lines, para_start_line, max_sentence_words, violations
        )
        checked += _check_ste100_struct_line(
            masked, is_table, line_idx, max_sentence_words, violations
        )
        return checked, para_start_line
    next_start = line_idx if not para_lines else para_start_line
    para_lines.append(stripped_work)
    return 0, next_start


def verify_ste100_compliance(text: str, max_sentence_words: int = 25) -> Dict[str, Any]:
    """Valida in modo Code-Safe la conformita ASD-STE100 su Markdown (anche multi-riga)."""
    violations: List[str] = []
    checked_sentences, in_html_comment, block_state = 0, False, (False, False, False, "", 0)
    para_lines: List[str] = []
    para_start_line = 0
    for line_idx, raw_line in enumerate((text or "").splitlines(), start=1):
        skip_line, block_state = _advance_ste100_block_state(
            raw_line, raw_line.strip(), block_state
        )
        if skip_line:
            checked_sentences += _flush_ste100_paragraph(
                para_lines, para_start_line, max_sentence_words, violations
            )
            continue
        work_line, in_html_comment = _strip_ste100_html_comments(raw_line, in_html_comment)
        delta_checked, para_start_line = _process_ste100_work_line(
            work_line, line_idx, max_sentence_words, para_lines, para_start_line, violations
        )
        checked_sentences += delta_checked
    checked_sentences += _flush_ste100_paragraph(
        para_lines, para_start_line, max_sentence_words, violations
    )
    return {
        "passed": not violations,
        "violations_count": len(violations),
        "violations": violations,
        "checked_sentences": checked_sentences,
    }


__all__ = [
    "_advance_ste100_block_state",
    "_check_ste100_segment",
    "_check_ste100_struct_line",
    "_flush_ste100_paragraph",
    "_is_ste100_skippable_line",
    "_mask_ste100_text",
    "_process_ste100_work_line",
    "_strip_ste100_html_comments",
    "verify_ste100_compliance",
]
