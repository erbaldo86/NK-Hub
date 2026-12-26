# [ROLE]: Leaf primitives for PS backtick deobfuscation, balanced parens, and comment stripping.
"""Primitive foglia per backtick PowerShell, commenti PS, quote e parentesi bilanciate."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from _internal.nk_hook_gate.constants import _strip_wrapping_quotes
from _internal.nk_hook_gate.shell_ps_posix import (
    _here_string_end_idx,
    _ps_backtick_line_cont_end,
    _skip_ps_code_atom,
    _skip_ps_comment,
    _skip_ps_pipe_comment,
    _step_single_q,
)

_DEPTH_DELTAS = {
    "(": (1, 0, 0),
    ")": (-1, 0, 0),
    "[": (0, 1, 0),
    "]": (0, -1, 0),
    "{": (0, 0, 1),
    "}": (0, 0, -1),
}


def _step_quoted_tok_char(seg: str, idx: int, n: int, in_q: str, unq: List[str]) -> Tuple[int, str]:
    """Avanza di un passo dentro una stringa quotata durante la tokenizzazione shell."""
    ch = seg[idx]
    if in_q == '"' and ch == "\\" and idx + 1 < n and seg[idx + 1] in ('"', "\\"):
        unq.append(seg[idx + 1])
        return idx + 2, in_q
    if in_q == '"' and ch == "`" and idx + 1 < n:
        unq.append(seg[idx + 1])
        return idx + 2, in_q
    if in_q == "'" and ch == "'":
        nxt, still = _step_single_q(seg, idx, n)
        if still:
            unq.append("'")
        return nxt, ("'" if still else "")
    if ch == in_q:
        return idx + 1, ""
    unq.append(ch)
    return idx + 1, in_q


def _skip_double_quoted_span(text: str, idx: int, n: int) -> Tuple[int, bool]:
    """
    Avanza di un passo dentro una stringa double-quote restituendo (next_idx, still_in_double).
    """
    ch = text[idx]
    if ch == "\\" and idx + 1 < n and text[idx + 1] in ('"', "\\"):
        return idx + 2, True
    if ch == "`" and idx + 1 < n:
        return idx + 2, True
    return idx + 1, (ch != '"')


def _is_backtick_obf_char(text: str, idx: int, n: int) -> bool:
    return text[idx] == "`" and idx + 1 < n and bool(re.match(r"[a-zA-Z0-9_./\\:-]", text[idx + 1]))


def _has_unquoted_ps_backtick_pass(
    cmd_str: str, aggressive_hash: bool = False, *, skip_ps_comments: bool = False
) -> bool:
    """Esegue una singola passata di rilevamento backtick PS fuori da quote/here-string/commenti."""
    in_single, in_double, idx, n = False, False, 0, len(cmd_str)
    while idx < n:
        ch = cmd_str[idx]
        if in_single:
            idx, in_single = _step_single_q(cmd_str, idx, n)
        elif in_double:
            idx, in_double = _skip_double_quoted_span(cmd_str, idx, n)
        elif (
            skip_ps_comments
            and (cmt_end := _skip_ps_comment(cmd_str, idx, n, aggressive_hash=aggressive_hash))
            is not None
        ):
            idx = cmt_end
        elif (
            ch == "@"
            and (hs_end := _here_string_end_idx(cmd_str, idx, n, aggressive_hash=aggressive_hash))
            is not None
        ):
            idx = hs_end
        elif ch in ("'", '"'):
            in_single, in_double, idx = (ch == "'"), (ch == '"'), idx + 1
        elif _is_backtick_obf_char(cmd_str, idx, n):
            return True
        else:
            idx += 1
    return False


def _has_unquoted_ps_backtick_dual(cmd_str: str) -> bool:
    if "`" not in cmd_str:
        return False
    if _has_unquoted_ps_backtick_pass(cmd_str, False, skip_ps_comments=False):
        return True
    return "#" in cmd_str and any(
        _has_unquoted_ps_backtick_pass(cmd_str, agg, skip_ps_comments=True) for agg in (False, True)
    )


def _has_unquoted_ps_backtick_obfuscation(cmd_str: str) -> bool:
    """Rileva backtick di offuscamento PowerShell fuori dalle stringhe quotate e commenti PS."""
    return _has_unquoted_ps_backtick_dual(cmd_str)


def _step_ps_backtick_plain(cmd_str: str, idx: int, n: int, out: List[str]) -> int:
    if (lc_end := _ps_backtick_line_cont_end(cmd_str, idx, n)) is not None:
        out.append(" ")
        return lc_end
    if _is_backtick_obf_char(cmd_str, idx, n):
        return idx + 1
    out.append(cmd_str[idx])
    return idx + 1


def _deobfuscate_ps_backticks_pass(
    cmd_str: str, *, skip_ps_comments: bool = True, aggressive_hash: bool = False
) -> str:
    """
    Rimuove i backtick di offuscamento PowerShell fuori da single-quote, here-string @' e commenti
    PS.
    """
    if "`" not in cmd_str:
        return cmd_str
    out, in_single, idx, n = [], False, 0, len(cmd_str)
    while idx < n:
        ch = cmd_str[idx]
        if in_single:
            nxt, in_single = _step_single_q(cmd_str, idx, n)
            out.append(cmd_str[idx:nxt])
            idx = nxt
            continue
        if (
            skip_ps_comments
            and (cmt_end := _skip_ps_pipe_comment(cmd_str, idx, n, aggressive_hash=aggressive_hash))
            is not None
        ):
            out.append(cmd_str[idx:cmt_end])
            idx = cmt_end
            continue
        if (
            ch == "@"
            and (hs_end := _here_string_end_idx(cmd_str, idx, n, single_only=True)) is not None
        ):
            out.append(cmd_str[idx:hs_end])
            idx = hs_end
            continue
        if ch == "'":
            in_single = True
            out.append(ch)
            idx += 1
            continue
        idx = _step_ps_backtick_plain(cmd_str, idx, n, out)
    return "".join(out)


def _deobfuscate_ps_backticks(cmd_str: str) -> str:
    """
    Rimuove i backtick di offuscamento PowerShell fuori dalle stringhe a singolo apice e here-string
    @'.
    """
    return _deobfuscate_ps_backticks_pass(cmd_str, skip_ps_comments=True, aggressive_hash=False)


def _step_leading_quote_char(text: str, idx: int, n: int, q: str) -> Tuple[int, bool]:
    """Avanza di un passo in _extract_leading_quoted restituendo (next_idx, closed_here)."""
    ch = text[idx]
    if q == '"' and (
        (ch == "\\" and idx + 1 < n and text[idx + 1] in ('"', "\\")) or (ch == "`" and idx + 1 < n)
    ):
        return idx + 2, False
    if q == "'" and ch == "'":
        nxt, still = _step_single_q(text, idx, n)
        return nxt, not still
    return idx + 1, (ch == q)


def _extract_leading_quoted(text: str) -> str:
    """Estrae il payload dalla prima stringa quotata se seguita da fine o operatore shell."""
    if len(text) < 2 or text[0] not in ('"', "'"):
        return ""
    q, idx, n = text[0], 1, len(text)
    while idx < n:
        nxt, closed = _step_leading_quote_char(text, idx, n, q)
        if closed:
            return text[1:idx].strip() if (nxt == n or text[nxt] in " \t&|;\n\r)") else ""
        idx = nxt
    return ""


def _clean_wrapped_inner(raw: str) -> str:
    """Normalizza il payload estratto da wrapper shell rimuovendo quote esterne, escape o graffe."""
    inner = raw.strip()
    if inner.startswith(('\\"', '`"')):
        inner = inner.replace('\\"', '"').replace('`"', '"')
    inner = _extract_leading_quoted(inner) or _strip_wrapping_quotes(inner)
    if '\\"' in inner or '`"' in inner:
        inner = inner.replace('\\"', '"').replace('`"', '"')
    if inner.startswith("{") and inner.endswith("}"):
        inner = inner[1:-1].strip()
    return inner


def _step_paren_quote(text: str, idx: int, n: int, quote_ch: str) -> Tuple[int, str]:
    """Avanza di un passo dentro apici per _extract_balanced_parens."""
    ch = text[idx]
    if ch == "\\" and idx + 1 < n:
        return idx + 2, quote_ch
    return idx + 1, ("" if ch == quote_ch else quote_ch)


def _extract_balanced_parens(text: str, open_paren_idx: int) -> Optional[Tuple[str, int]]:
    """Estrae il contenuto tra parentesi bilanciate rispettando apici e sequenze di escape."""
    if open_paren_idx >= len(text) or text[open_paren_idx] != "(":
        return None
    depth, in_q, idx, n = 1, "", open_paren_idx + 1, len(text)
    while idx < n:
        ch = text[idx]
        if in_q:
            idx, in_q = _step_paren_quote(text, idx, n, in_q)
            continue
        if ch in ("'", '"'):
            in_q = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_paren_idx + 1 : idx], idx + 1
        idx += 1
    return None


def _step_top_arg_quote(
    inner: str, idx: int, n: int, in_q: str, curr: List[str]
) -> Tuple[int, str]:
    """Avanza di un passo dentro stringa quotata per _split_top_level_args."""
    ch = inner[idx]
    curr.append(ch)
    if ch == "\\" and idx + 1 < n:
        curr.append(inner[idx + 1])
        return idx + 2, in_q
    return idx + 1, ("" if ch == in_q else in_q)


def _apply_arg_depth(ch: str, p_d: int, b_d: int, c_d: int) -> Tuple[int, int, int]:
    """Aggiorna le profondita (), [], {} per un carattere non quotato."""
    dp, db, dc = _DEPTH_DELTAS.get(ch, (0, 0, 0))
    return max(0, p_d + dp), max(0, b_d + db), max(0, c_d + dc)


def _split_top_level_args(inner: str) -> List[str]:
    """Divide gli argomenti separati da virgola solo al livello zero di annidamento."""
    args, curr = [], []
    p_d = b_d = c_d = 0
    in_q, idx, n = "", 0, len(inner)
    while idx < n:
        ch = inner[idx]
        if in_q:
            idx, in_q = _step_top_arg_quote(inner, idx, n, in_q, curr)
            continue
        if ch in ("'", '"'):
            in_q = ch
        elif ch == "," and p_d == 0 and b_d == 0 and c_d == 0:
            args.append("".join(curr).strip())
            curr, idx = [], idx + 1
            continue
        else:
            p_d, b_d, c_d = _apply_arg_depth(ch, p_d, b_d, c_d)
        curr.append(ch)
        idx += 1
    tail_arg = "".join(curr).strip()
    if tail_arg or args:
        args.append(tail_arg)
    return args


def _strip_ps_comments_pass(text: str, aggressive_hash: bool = False) -> str:
    """
    Rimuove i commenti PowerShell (# fino a newline e <# ... #>) fuori da quote/here-string in O(n).
    """
    out: List[str] = []
    idx, n = 0, len(text)
    while idx < n:
        if (
            cmt_end := _skip_ps_pipe_comment(text, idx, n, aggressive_hash=aggressive_hash)
        ) is not None:
            out.append(" ")
            idx = cmt_end
        elif (atom_end := _skip_ps_code_atom(text, idx, n, aggressive_hash)) is not None:
            out.append(text[idx:atom_end])
            idx = atom_end
        else:
            out.append(text[idx])
            idx += 1
    return "".join(out)


__all__ = [
    "_DEPTH_DELTAS",
    "_apply_arg_depth",
    "_clean_wrapped_inner",
    "_deobfuscate_ps_backticks",
    "_deobfuscate_ps_backticks_pass",
    "_extract_balanced_parens",
    "_extract_leading_quoted",
    "_has_unquoted_ps_backtick_dual",
    "_has_unquoted_ps_backtick_obfuscation",
    "_has_unquoted_ps_backtick_pass",
    "_is_backtick_obf_char",
    "_skip_double_quoted_span",
    "_split_top_level_args",
    "_step_leading_quote_char",
    "_step_paren_quote",
    "_step_ps_backtick_plain",
    "_step_quoted_tok_char",
    "_step_top_arg_quote",
    "_strip_ps_comments_pass",
]
