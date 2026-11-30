# -*- coding: utf-8 -*-
"""Helper stdlib SSOT per segmentazione comandi shell/PowerShell."""

from __future__ import annotations

from typing import Callable, List, Optional, Tuple


def _step_double_q(cmd_str: str, idx: int, n: int, curr: List[str], ps_backtick: bool) -> Tuple[int, bool]:
    ch = cmd_str[idx]
    curr.append(ch)
    if ch == "\\" and idx + 1 < n and cmd_str[idx + 1] in ('"', "\\"):
        curr.append(cmd_str[idx + 1])
        return idx + 2, True
    if ps_backtick and ch == "`" and idx + 1 < n:
        curr.append(cmd_str[idx + 1])
        return idx + 2, True
    return idx + 1, (ch != '"')


def _step_single_q_raw(cmd_str: str, idx: int, n: int) -> Tuple[int, bool]:
    if cmd_str[idx] == "'":
        if idx + 1 < n and cmd_str[idx + 1] == "'":
            return idx + 2, True
        return idx + 1, False
    return idx + 1, True


def _flush_seg(curr: List[str], segments: List[str]) -> List[str]:
    if seg := "".join(curr).strip():
        segments.append(seg)
    return []


def _consume_separator(
    cmd_str: str, idx: int, n: int, curr: List[str], segments: List[str], split_single_ampersand: bool
) -> Optional[Tuple[int, List[str]]]:
    ch = cmd_str[idx]
    if ch in (";", "\n", "\r", "|"):
        step = 2 if (ch == "|" and idx + 1 < n and cmd_str[idx + 1] == "|") else 1
        return idx + step, _flush_seg(curr, segments)
    if ch == "&" and idx + 1 < n and cmd_str[idx + 1] == "&":
        return idx + 2, _flush_seg(curr, segments)
    if split_single_ampersand and ch == "&" and (idx == 0 or cmd_str[idx - 1] not in (">", "<")):
        return idx + 1, (_flush_seg(curr, segments) or ["&"])
    return None


def split_shell_segments(
    cmd_str: str,
    *,
    here_string_consumer: Optional[Callable[[str, int, int], Optional[int]]] = None,
    split_single_ampersand: bool = False,
    ps_backtick_in_double: bool = False,
) -> List[str]:
    """Divide il comando su separatori shell non quotati (; | || && newline e opzionale &)."""
    if not cmd_str:
        return []
    segments: List[str] = []
    curr: List[str] = []
    in_single, in_double, idx, n = False, False, 0, len(cmd_str)
    while idx < n:
        ch = cmd_str[idx]
        if in_single:
            nxt, in_single = _step_single_q_raw(cmd_str, idx, n)
            curr.append(cmd_str[idx:nxt])
            idx = nxt
            continue
        if in_double:
            idx, in_double = _step_double_q(cmd_str, idx, n, curr, ps_backtick_in_double)
            continue
        if here_string_consumer is not None and (hs_end := here_string_consumer(cmd_str, idx, n)) is not None:
            curr.append(cmd_str[idx:hs_end])
            idx = hs_end
            continue
        if ch in ("'", '"'):
            in_single, in_double = (ch == "'"), (ch == '"')
            curr.append(ch)
            idx += 1
            continue
        if (sep_res := _consume_separator(cmd_str, idx, n, curr, segments, split_single_ampersand)) is not None:
            idx, curr = sep_res
            continue
        curr.append(ch)
        idx += 1
    _flush_seg(curr, segments)
    return segments
