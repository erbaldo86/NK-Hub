"""Helper di quoting, here-string PowerShell, backtick e bilanciamento parentesi per shell_tokenize."""

from __future__ import annotations

import os
import re
from typing import List, Optional, Tuple

from _internal.nk_hook_gate.constants import _strip_wrapping_quotes

_HERE_STRING_START_RE = re.compile(r"^@(['\"])[ \t]*\r?\n")


def _norm_cmd_verb(tok: str) -> str:
    """Normalizza il nome di un eseguibile shell eliminando &, parentesi, percorso e .exe."""
    cleaned = _strip_wrapping_quotes(tok).lstrip("&({").rstrip(")}").strip("\"'").replace("\\", "/")
    base = os.path.basename(cleaned).lower()
    return base[:-4] if base.endswith(".exe") else base


def _match_here_string_open(text: str, idx: int) -> Optional[Tuple[int, str]]:
    """Se idx apre una here-string PowerShell @' o @\", restituisce (body_start, quote_char)."""
    if idx + 2 >= len(text) or text[idx] != "@" or text[idx + 1] not in ("'", '"'):
        return None
    m = _HERE_STRING_START_RE.match(text[idx:])
    if not m:
        return None
    return idx + len(m.group(0)), m.group(1)


def _find_here_string_close(text: str, body_start: int, q_char: str) -> int:
    """Restituisce l'indice dopo '@ o \"@ di chiusura here-string, oppure -1 se non chiusa."""
    marker = f"{q_char}@"
    n = len(text)
    pos = body_start
    while pos < n:
        hit = text.find(marker, pos)
        if hit == -1:
            return -1
        if hit > 0 and text[hit - 1] == "\n":
            after = hit + 2
            if after >= n or text[after] in (" ", "\t", "\r", "\n", ";", "|", "&", ")", "}"):
                return after
        pos = hit + 1
    return -1


def _step_single_q(text: str, idx: int, n: int) -> Tuple[int, bool]:
    """Gestisce il carattere ' dentro una stringa single-quote supportando '' PowerShell."""
    if text[idx] != "'":
        return idx + 1, True
    if idx + 1 < n and text[idx + 1] == "'":
        return idx + 2, True
    return idx + 1, False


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
    """Avanza di un passo dentro una stringa double-quote restituendo (next_idx, still_in_double)."""
    ch = text[idx]
    if ch == "\\" and idx + 1 < n and text[idx + 1] in ('"', "\\"):
        return idx + 2, True
    if ch == "`" and idx + 1 < n:
        return idx + 2, True
    return idx + 1, (ch != '"')


def _here_string_end_idx(text: str, idx: int, n: int, single_only: bool = False) -> Optional[int]:
    hs = _match_here_string_open(text, idx)
    if hs is None or (single_only and hs[1] != "'"):
        return None
    close_i = _find_here_string_close(text, hs[0], hs[1])
    return close_i if close_i != -1 else n


def _is_backtick_obf_char(text: str, idx: int, n: int) -> bool:
    return text[idx] == "`" and idx + 1 < n and bool(re.match(r"[a-zA-Z0-9_./\\:-]", text[idx + 1]))


def _has_unquoted_ps_backtick_obfuscation(cmd_str: str) -> bool:
    """Rileva backtick di offuscamento PowerShell fuori dalle stringhe quotate."""
    if "`" not in cmd_str:
        return False
    in_single, in_double, idx, n = False, False, 0, len(cmd_str)
    while idx < n:
        ch = cmd_str[idx]
        if in_single:
            idx, in_single = _step_single_q(cmd_str, idx, n)
        elif in_double:
            idx, in_double = _skip_double_quoted_span(cmd_str, idx, n)
        elif ch == "@" and (hs_end := _here_string_end_idx(cmd_str, idx, n)) is not None:
            idx = hs_end
        elif ch in ("'", '"'):
            in_single, in_double, idx = (ch == "'"), (ch == '"'), idx + 1
        elif _is_backtick_obf_char(cmd_str, idx, n):
            return True
        else:
            idx += 1
    return False


def _deobfuscate_ps_backticks(cmd_str: str) -> str:
    """Rimuove i backtick di offuscamento PowerShell fuori dalle stringhe a singolo apice e here-string @'."""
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
        if ch == "@" and (hs_end := _here_string_end_idx(cmd_str, idx, n, single_only=True)) is not None:
            out.append(cmd_str[idx:hs_end])
            idx = hs_end
            continue
        if ch == "'":
            in_single = True
            out.append(ch)
            idx += 1
            continue
        if _is_backtick_obf_char(cmd_str, idx, n):
            idx += 1
            continue
        out.append(ch)
        idx += 1
    return "".join(out)


def _step_leading_quote_char(text: str, idx: int, n: int, q: str) -> Tuple[int, bool]:
    """Avanza di un passo in _extract_leading_quoted restituendo (next_idx, closed_here)."""
    ch = text[idx]
    if q == '"' and ((ch == "\\" and idx + 1 < n and text[idx + 1] in ('"', "\\")) or (ch == "`" and idx + 1 < n)):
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


_DEPTH_DELTAS = {"(": (1, 0, 0), ")": (-1, 0, 0), "[": (0, 1, 0), "]": (0, -1, 0), "{": (0, 0, 1), "}": (0, 0, -1)}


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


def _step_top_arg_quote(inner: str, idx: int, n: int, in_q: str, curr: List[str]) -> Tuple[int, str]:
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
