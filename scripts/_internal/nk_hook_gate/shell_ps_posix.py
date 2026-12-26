# -*- coding: utf-8 -*-
# [ROLE]: POSIX -c/--command/-o primitives and PowerShell comment/scriptblock/pipe scanners.
"""
Primitive POSIX -c/--command/-o e scanner PowerShell (commenti, scriptblock, redirezioni, pipe) per
HookGateV2.
"""

from __future__ import annotations

import os
from typing import List, Optional, Tuple

from _internal.nk_hook_gate import _is_env_assign_tok, _is_shell_meta_tok
from _internal.nk_hook_gate.constants import (
    _find_here_string_close,
    _match_here_string_open,
    _strip_wrapping_quotes,
)

_POSIX_SH_C_VERBS = frozenset(("bash", "sh", "zsh", "dash", "ksh", "ash"))
_POSIX_SH_LONG_VAL_FLAGS = frozenset(("--rcfile", "--init-file", "--startup-file", "--login-file"))
_ANSIC_ESC_MAP = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "e": "\x1b",
    "E": "\x1b",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
}
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
_OCT_CHARS = frozenset("01234567")
_PS_COMMENT_PREV = " \t;|({)}]'\"@\r\n"


def _norm_cmd_verb(tok: str) -> str:
    """Normalizza il nome di un eseguibile shell eliminando &, parentesi, percorso e .exe."""
    cleaned = (
        _strip_wrapping_quotes(tok).lstrip("&({$@").rstrip(")}").strip("\"'").replace("\\", "/")
    )
    base = os.path.basename(cleaned).lower()
    return base[:-4] if base.endswith(".exe") else base


def _step_single_q(text: str, idx: int, n: int) -> Tuple[int, bool]:
    """Gestisce il carattere ' dentro una stringa single-quote supportando '' PowerShell."""
    if text[idx] != "'":
        return idx + 1, True
    if idx + 1 < n and text[idx + 1] == "'":
        return idx + 2, True
    return idx + 1, False


def _here_string_end_idx(
    text: str, idx: int, n: int, single_only: bool = False, aggressive_hash: bool = False
) -> Optional[int]:
    hs = _match_here_string_open(text, idx)
    if hs is None or (single_only and hs[1] != "'"):
        return None
    close_i = _find_here_string_close(text, hs[0], hs[1], aggressive_hash)
    return close_i if close_i != -1 else n


def _ps_backtick_line_cont_end(text: str, idx: int, n: int) -> Optional[int]:
    if text[idx] != "`":
        return None
    j = idx + 1
    while j < n and text[j] in (" ", "\t"):
        j += 1
    if j < n and text[j] in ("\r", "\n"):
        return j + 2 if (text[j] == "\r" and j + 1 < n and text[j + 1] == "\n") else j + 1
    return None


def _skip_leading_meta_tokens(toks: List[Tuple[str, str, bool]]) -> int:
    """Salta i prefissi sintattici iniziali di shell e assegnamenti VAR=val prima del verbo."""
    idx = 0
    while idx < len(toks) and (
        _is_shell_meta_tok(toks[idx][1]) or _is_env_assign_tok(toks[idx][1])
    ):
        idx += 1
    return idx


def _read_radix_digits(
    raw: str, start: int, n: int, max_len: int, allowed: frozenset[str]
) -> Tuple[str, int]:
    end = min(n, start + max_len)
    k = start
    while k < end and raw[k] in allowed:
        k += 1
    return raw[start:k], k


def _decode_ansic_escape(raw: str, idx: int, n: int) -> Tuple[str, int]:
    if idx + 1 >= n:
        return "\\", n
    esc = raw[idx + 1]
    if esc in _ANSIC_ESC_MAP:
        return _ANSIC_ESC_MAP[esc], idx + 2
    if esc == "c" and idx + 2 < n:
        ctrl = raw[idx + 2]
        return ("\x7f" if ctrl == "?" else chr(ord(ctrl) & 0x1F)), idx + 3
    if esc in ("x", "u", "U"):
        digits, nxt = _read_radix_digits(raw, idx + 2, n, {"x": 2, "u": 4, "U": 8}[esc], _HEX_CHARS)
        if digits and (cp := int(digits, 16)) <= 0x10FFFF:
            return chr(cp), nxt
    if esc in _OCT_CHARS:
        digits, nxt = _read_radix_digits(raw, idx + 1, n, 3, _OCT_CHARS)
        return chr(int(digits, 8) & 0xFF), nxt
    return esc, idx + 2


def _consume_posix_ansic(
    raw: str, start: int, n: int, seg_id: int, chars: List[str], segs: List[int]
) -> int:
    idx = start
    while idx < n:
        ch = raw[idx]
        if ch == "'":
            return idx + 1
        if ch == "\\":
            dec, idx = _decode_ansic_escape(raw, idx, n)
            chars.append(dec)
            segs.append(seg_id)
            continue
        chars.append(ch)
        segs.append(seg_id)
        idx += 1
    return n


def _consume_posix_quoted_seg(
    raw: str, q: str, start: int, n: int, seg_id: int, chars: List[str], segs: List[int]
) -> int:
    idx = start
    while idx < n:
        ch = raw[idx]
        if q == '"' and ch == "\\" and idx + 1 < n and raw[idx + 1] in ('"', "\\", "$", "`"):
            chars.append(raw[idx + 1])
            segs.append(seg_id)
            idx += 2
            continue
        if ch == q:
            return idx + 1
        chars.append(ch)
        segs.append(seg_id)
        idx += 1
    return n


def _unquote_posix_word(raw: str) -> Tuple[str, List[int]]:
    """Decodifica un token POSIX (quote miste concatenate, $'...' ANSI-C, $\"...\", \\x) con ID
    segmento per char.
    """
    chars: List[str] = []
    segs: List[int] = []
    idx, n, seg_id = 0, len(raw), 0
    while idx < n:
        ch = raw[idx]
        if ch == "$" and idx + 1 < n and raw[idx + 1] in ("'", '"'):
            seg_id += 1
            idx = (
                _consume_posix_ansic(raw, idx + 2, n, seg_id, chars, segs)
                if raw[idx + 1] == "'"
                else _consume_posix_quoted_seg(raw, '"', idx + 2, n, seg_id, chars, segs)
            )
            seg_id += 1
        elif ch in ("'", '"'):
            seg_id += 1
            idx = _consume_posix_quoted_seg(raw, ch, idx + 1, n, seg_id, chars, segs)
            seg_id += 1
        elif ch == "\\" and idx + 1 < n:
            chars.append(raw[idx + 1])
            segs.append(seg_id)
            idx += 2
        else:
            chars.append(ch)
            segs.append(seg_id)
            idx += 1
    return "".join(chars), segs


def _posix_tok_unq_payload(tok: Tuple[str, str, bool]) -> str:
    return _unquote_posix_word(tok[0])[0].strip()


def _is_posix_optname(s: str) -> bool:
    return bool(s) and all(ch.isalnum() or ch in "_-" for ch in s)


def _posix_short_opt_o_before_c(low_w: str, o_idx: int, c_idx: int) -> List[Tuple[int, bool]]:
    if o_idx == len(low_w) - 1:
        return [(2, False)]
    trans: List[Tuple[int, bool]] = [(1, False)]
    if low_w[o_idx + 1 :].isalnum():
        trans.append((2, bool(c_idx != -1)))
    return trans


def _posix_short_opt_c_mode(
    unq_w: str,
    segs: List[int],
    low_w: str,
    c_idx: int,
    o_idx: int,
) -> Tuple[List[str], List[Tuple[int, bool]], Optional[Tuple[str, bool]]]:
    tail_s = unq_w[c_idx + 1 :].strip()
    same_seg = c_idx + 1 < len(segs) and segs[c_idx + 1] == segs[c_idx]
    if o_idx == -1:
        if tail_s and not tail_s.isalnum():
            return [tail_s], [], None
        return [], [(1, True)], ((tail_s, same_seg) if tail_s else None)
    if tail_s.isalnum():
        steps = (2, 1) if low_w[-1] == "o" else (1, 2)
        return [], [(st, True) for st in steps], (tail_s, same_seg)
    if low_w[1:o_idx].isalnum() and _is_posix_optname(low_w[o_idx + 1 :]):
        return ([tail_s] if tail_s else []), [(1, True)], None
    return ([tail_s] if tail_s else []), [], None


def _posix_short_opt_transitions(
    unq_w: str,
    segs: List[int],
    low_w: str,
) -> Tuple[List[str], List[Tuple[int, bool]], Optional[Tuple[str, bool]]]:
    o_idx = low_w.find("o", 1)
    c_idx = low_w.find("c", 1) if low_w.startswith("-") else -1
    if o_idx != -1 and (c_idx == -1 or o_idx < c_idx):
        return [], _posix_short_opt_o_before_c(low_w, o_idx, c_idx), None
    if c_idx != -1:
        return _posix_short_opt_c_mode(unq_w, segs, low_w, c_idx, o_idx)
    return [], [(1, False)], None


def _posix_opt_transitions(
    unq_w: str,
    segs: List[int],
    low_w: str,
) -> Tuple[List[str], List[Tuple[int, bool]], Optional[Tuple[str, bool]], bool]:
    if low_w.startswith("--command="):
        val = unq_w.split("=", 1)[1].strip()
        return ([val] if val else []), [], None, False
    if low_w == "--command":
        return [], [(1, True)], None, False
    if low_w.startswith("--"):
        return [], [(2 if low_w in _POSIX_SH_LONG_VAL_FLAGS else 1, False)], None, False
    if low_w.startswith(("-", "+")) and len(low_w) >= 2:
        hits, trans, alpha = _posix_short_opt_transitions(unq_w, segs, low_w)
        return hits, trans, alpha, False
    return [], [], None, True


def _step_posix_bfs_state(
    toks: List[Tuple[str, str, bool]],
    n: int,
    pos: int,
    saw_c: bool,
    states: List[Tuple[int, bool]],
    buckets: Tuple[List[str], List[str], List[str], List[str]],
) -> None:
    alpha_pre, operands, inline_hits, alpha_post = buckets
    if pos >= n:
        return
    unq_w, segs = _unquote_posix_word(toks[pos][0])
    low_w = unq_w.lower()
    if low_w in ("--", "-"):
        if saw_c and pos + 1 < n and (op := _posix_tok_unq_payload(toks[pos + 1])):
            operands.append(op)
        return
    hits, trans, alpha, is_stop = _posix_opt_transitions(unq_w, segs, low_w)
    inline_hits.extend(hits)
    if alpha is not None:
        (alpha_post if alpha[1] else alpha_pre).append(alpha[0])
    if is_stop:
        if saw_c and (op := unq_w.strip()):
            operands.append(op)
        return
    for step, hit_c in trans:
        states.append((pos + step, saw_c or hit_c))


def _extract_posix_sh_c_payloads(toks: Optional[List[Tuple[str, str, bool]]]) -> List[str]:
    """
    Estrae i payload candidati di bash/sh/zsh/dash/ksh -c|-lc|--command via BFS O(n); ordine bucket:
    (alpha_pre, operands, inline_hits, alpha_post).
    """
    if not toks:
        return []
    start_j, n = _skip_leading_meta_tokens(toks), len(toks)
    if (
        start_j >= n
        or _norm_cmd_verb(_unquote_posix_word(toks[start_j][0])[0]) not in _POSIX_SH_C_VERBS
    ):
        return []
    states: List[Tuple[int, bool]] = [(start_j + 1, False)]
    visited: set[Tuple[int, bool]] = set()
    buckets: Tuple[List[str], List[str], List[str], List[str]] = ([], [], [], [])
    q_i = 0
    while q_i < len(states):
        pos, saw_c = states[q_i]
        q_i += 1
        if (pos, saw_c) in visited:
            continue
        visited.add((pos, saw_c))
        _step_posix_bfs_state(toks, n, pos, saw_c, states, buckets)
    alpha_pre, operands, inline_hits, alpha_post = buckets
    return list(dict.fromkeys(r for r in (*alpha_pre, *operands, *inline_hits, *alpha_post) if r))


def _extract_posix_sh_c_wrapper(toks: Optional[List[Tuple[str, str, bool]]]) -> str:
    """Estrae il payload principale di bash/sh/zsh/dash/ksh -c|-lc|--command."""
    return payloads[0] if (payloads := _extract_posix_sh_c_payloads(toks)) else ""


def _skip_ps_comment(
    text: str, idx: int, n: int, *, aggressive_hash: bool = False
) -> Optional[int]:
    if not (aggressive_hash or idx == 0 or text[idx - 1] in _PS_COMMENT_PREV):
        return None
    if text.startswith("<#", idx):
        end = text.find("#>", idx + 2)
        return (end + 2) if end != -1 else n
    if text[idx] == "#":
        j = idx + 1
        while j < n and text[j] not in ("\n", "\r"):
            j += 1
        return (j + 1) if j < n else n
    return None


def _skip_ps_code_atom(text: str, idx: int, n: int, aggressive_hash: bool = False) -> Optional[int]:
    if (cmt_end := _skip_ps_comment(text, idx, n, aggressive_hash=aggressive_hash)) is not None:
        return cmt_end
    ch = text[idx]
    if ch == "`" and idx + 1 < n:
        return _ps_backtick_line_cont_end(text, idx, n) or (idx + 2)
    if (
        ch == "@"
        and (hs_end := _here_string_end_idx(text, idx, n, aggressive_hash=aggressive_hash))
        is not None
    ):
        return hs_end
    if ch == "'":
        return _advance_ps_single_q(text, idx, n)
    return (
        _advance_ps_nested_span(text, idx, n, '"', aggressive_hash=aggressive_hash)
        if ch == '"'
        else None
    )


def _advance_ps_single_q(text: str, open_idx: int, n: int) -> int:
    idx, still = open_idx + 1, True
    while idx < n and still:
        idx, still = _step_single_q(text, idx, n)
    return idx


def _record_maximal_span(candidates: List[Tuple[int, int]], start: int, end: int) -> None:
    while candidates and candidates[-1][0] >= start:
        candidates.pop()
    candidates.append((start, end))


def _pop_sb_closer(
    ch: str, idx: int, stack: List[Tuple[str, int]], candidates: List[Tuple[int, int]]
) -> None:
    if not stack:
        return
    top_k = stack[-1][0]
    if ch == ")" and top_k in ("(", "$("):
        kind, s_idx = stack.pop()
        if kind == "$(":
            _record_maximal_span(candidates, s_idx + 1, idx)
    elif ch == "}" and top_k in ("{", "${"):
        kind, s_idx = stack.pop()
        if kind == "{":
            _record_maximal_span(candidates, s_idx + 1, idx)


def _is_dq_herestring_close(text: str, idx: int, n: int, top_k: str) -> bool:
    return (
        top_k == '@"'
        and text[idx] == '"'
        and idx + 1 < n
        and text[idx + 1] == "@"
        and idx > 0
        and text[idx - 1] in ("\n", "\r")
    )


def _step_sb_dquote(text: str, idx: int, n: int, stack: List[Tuple[str, int]]) -> int:
    ch, top_k = text[idx], stack[-1][0]
    if _is_dq_herestring_close(text, idx, n, top_k):
        stack.pop()
        return idx + 2
    if ch == "`" and idx + 1 < n and (top_k != '@"' or text[idx + 1] not in ("\n", "\r")):
        return idx + 2
    if top_k == '"' and ch == '"' and idx + 1 < n and text[idx + 1] == '"':
        return idx + 2
    if ch == "$" and idx + 1 < n and text[idx + 1] == "(":
        stack.append(("$(", idx + 1))
        return idx + 2
    if top_k == '"' and ch == '"':
        stack.pop()
    return idx + 1


def _step_sb_delim(
    text: str, idx: int, end: int, stack: List[Tuple[str, int]], candidates: List[Tuple[int, int]]
) -> int:
    ch = text[idx]
    if ch == "$" and idx + 1 < end and text[idx + 1] == "(":
        stack.append(("$(", idx + 1))
        return idx + 2
    if ch in ("(", "{"):
        kind = "${" if (ch == "{" and idx > 0 and text[idx - 1] == "$") else ch
        stack.append((kind, idx))
        return idx + 1
    if ch in (")", "}"):
        _pop_sb_closer(ch, idx, stack, candidates)
    return idx + 1


def _step_sb_herestring_iter(
    text: str, idx: int, n: int, stack: List[Tuple[str, int]]
) -> Optional[int]:
    if (hs_open := _match_here_string_open(text, idx)) is None:
        return None
    if hs_open[1] == '"':
        stack.append(('@"', idx))
        return hs_open[0]
    close_i = _find_here_string_close(text, hs_open[0], "'")
    return close_i if close_i != -1 else n


def _step_sb_code(
    text: str,
    idx: int,
    n: int,
    stack: List[Tuple[str, int]],
    candidates: List[Tuple[int, int]],
    aggressive_hash: bool,
) -> int:
    if (cmt_end := _skip_ps_comment(text, idx, n, aggressive_hash=aggressive_hash)) is not None:
        return cmt_end
    ch = text[idx]
    if ch == "`" and idx + 1 < n:
        return _ps_backtick_line_cont_end(text, idx, n) or (idx + 2)
    if ch == "'":
        return _advance_ps_single_q(text, idx, n)
    if ch == "@" and (hs_end := _step_sb_herestring_iter(text, idx, n, stack)) is not None:
        return hs_end
    if ch == '"':
        stack.append(('"', idx))
        return idx + 1
    return _step_sb_delim(text, idx, n, stack, candidates)


def _scan_ps_scriptblock_pass(
    text: str, candidates: List[Tuple[int, int]], aggressive_hash: bool
) -> None:
    stack: List[Tuple[str, int]] = []
    idx, n = 0, len(text)
    while idx < n:
        if stack and stack[-1][0] in ('"', '@"'):
            idx = _step_sb_dquote(text, idx, n, stack)
        else:
            idx = _step_sb_code(text, idx, n, stack, candidates, aggressive_hash)


def _append_ps_scriptblocks(deobf: str, found: List[str]) -> None:
    seen = set(found)
    for agg in (False, True) if "#" in deobf else (False,):
        candidates: List[Tuple[int, int]] = []
        _scan_ps_scriptblock_pass(deobf, candidates, aggressive_hash=agg)
        for s_i, e_i in candidates:
            if (sb := deobf[s_i:e_i].strip()) and sb not in seen:
                seen.add(sb)
                found.append(sb)


def _stmt_sep_len(text: str, i: int) -> int:
    if text[i : i + 2] in ("&&", "||"):
        return 2
    return 1 if text[i] in (";", "\n", "\r") else 0


def _flush_ps_pipe(
    buf: List[str], cur_pipe: List[str], stmts: List[List[str]], reset: bool
) -> Tuple[List[str], List[str], bool]:
    cur_pipe.append("".join(buf).strip())
    if reset:
        if len(cur_pipe) >= 2:
            stmts.append(cur_pipe)
        return [], [], False
    return cur_pipe, [], False


def _flush_ps_stmt_sep(
    text: str,
    i: int,
    buf: List[str],
    buf_has_nonws: bool,
    cur_pipe: List[str],
    stmts: List[List[str]],
) -> Tuple[List[str], List[str], bool]:
    if text[i] in ("\n", "\r") and cur_pipe and not buf_has_nonws:
        return cur_pipe, buf, False
    return _flush_ps_pipe(buf, cur_pipe, stmts, True)


def _skip_ps_pipe_comment(
    text: str, i: int, n: int, *, aggressive_hash: bool = False
) -> Optional[int]:
    cmt_end = _skip_ps_comment(text, i, n, aggressive_hash=aggressive_hash)
    if cmt_end is None:
        return None
    return (
        (cmt_end - 1)
        if (text[i] == "#" and cmt_end > i and text[cmt_end - 1] in ("\n", "\r"))
        else cmt_end
    )


def _step_ps_nested_dquote(text: str, j: int, n: int, ch: str, stack: List[str]) -> int:
    if (ch == "`" or (ch == '"' and j + 1 < n and text[j + 1] == '"')) and j + 1 < n:
        return j + 2
    if ch == "$" and j + 1 < n and text[j + 1] == "(":
        stack.append("(")
        return j + 2
    if ch == '"':
        stack.pop()
    return j + 1


def _step_ps_nested_paren(
    text: str, j: int, n: int, ch: str, stack: List[str], aggressive_hash: bool = False
) -> int:
    if (cmt_end := _skip_ps_comment(text, j, n, aggressive_hash=aggressive_hash)) is not None:
        return cmt_end
    if ch == "`" and j + 1 < n:
        return _ps_backtick_line_cont_end(text, j, n) or (j + 2)
    if (
        ch == "@"
        and (hs_end := _here_string_end_idx(text, j, n, aggressive_hash=aggressive_hash))
        is not None
    ):
        return hs_end
    if ch == "'":
        return _advance_ps_single_q(text, j, n)
    if ch in ('"', "("):
        stack.append(ch)
        return j + 1
    if ch == ")":
        stack.pop()
    return j + 1


def _advance_ps_nested_span(
    text: str, open_idx: int, n: int, init_tok: str, aggressive_hash: bool = False
) -> int:
    """Avanza oltre \"...\" o (...) PowerShell (con \"\", `x, commenti e $(...) annidati) in O(n)
    stretto.
    """
    stack, j = [init_tok], open_idx + 1
    while j < n and stack:
        ch = text[j]
        j = (
            _step_ps_nested_dquote(text, j, n, ch, stack)
            if stack[-1] == '"'
            else _step_ps_nested_paren(text, j, n, ch, stack, aggressive_hash)
        )
    return j


def _ps_redir_op_end(text: str, idx: int, n: int) -> Optional[int]:
    ch = text[idx]
    if (
        ch in "123456*"
        and idx + 1 < n
        and text[idx + 1] == ">"
        and (idx == 0 or text[idx - 1] in " \t;|&({=?\n\r'\")>")
    ):
        op_i = idx + 1
    elif ch == ">" and not (idx > 0 and text[idx - 1] in ("-", "=")):
        op_i = idx
    else:
        return None
    end = op_i + 2 if (op_i + 1 < n and text[op_i + 1] == ">") else op_i + 1
    return None if (end < n and text[end] == "=") else end


def _is_ascii_digit(ch: str) -> bool:
    return "0" <= ch <= "9"


def _consume_ps_fd_dup(text: str, j: int, n: int) -> Optional[int]:
    if (
        j >= n
        or text[j] != "&"
        or j + 1 >= n
        or not (_is_ascii_digit(text[j + 1]) or text[j + 1] == "-")
    ):
        return None
    k = j + 2
    while _is_ascii_digit(text[j + 1]) and k < n and _is_ascii_digit(text[k]):
        k += 1
    return k


def _consume_ps_redir_leading_atom(
    text: str, j: int, n: int, aggressive_hash: bool = False
) -> Optional[int]:
    if j >= n:
        return None
    ch = text[j]
    if ch == "'":
        return _advance_ps_single_q(text, j, n)
    if ch in ('"', "("):
        return _advance_ps_nested_span(text, j, n, ch, aggressive_hash)
    if ch in ("$", "@") and j + 1 < n and text[j + 1] == "(":
        return _advance_ps_nested_span(text, j + 1, n, "(", aggressive_hash)
    return None


def _step_ps_redir_bareword(text: str, j: int, n: int, aggressive_hash: bool) -> Optional[int]:
    ch = text[j]
    if ch == "`" and j + 1 < n and text[j + 1] in (" ", "\t"):
        return j + 2
    if ch == "'":
        return _advance_ps_single_q(text, j, n)
    if ch == '"':
        return _advance_ps_nested_span(text, j, n, '"', aggressive_hash)
    if ch == "$" and j + 1 < n and text[j + 1] == "(":
        return _advance_ps_nested_span(text, j + 1, n, "(", aggressive_hash)
    return (
        None if ch in (" ", "\t", ";", "|", "&", "\n", "\r", "(", ")", "}", "<", ">") else (j + 1)
    )


def _consume_ps_redir_target(
    text: str, j: int, n: int, aggressive_hash: bool = False, *, allow_fd_dup: bool = False
) -> int:
    if allow_fd_dup and (dup_end := _consume_ps_fd_dup(text, j, n)) is not None:
        return dup_end
    while j < n and text[j] in (" ", "\t"):
        j += 1
    if (lead_end := _consume_ps_redir_leading_atom(text, j, n, aggressive_hash)) is not None:
        return lead_end
    while j < n:
        if (nxt := _step_ps_redir_bareword(text, j, n, aggressive_hash)) is None:
            break
        j = nxt
    return j


def _strip_ps_redirections(text: str, aggressive_hash: bool = False) -> str:
    """
    Rimuove le redirezioni PowerShell non quotate (inclusi target quotati/escaped/$(...)) in O(n).
    """
    if ">" not in text:
        return text
    out: List[str] = []
    idx, n = 0, len(text)
    while idx < n:
        if (atom_end := _skip_ps_code_atom(text, idx, n, aggressive_hash)) is not None:
            out.append(text[idx:atom_end])
            idx = atom_end
        elif (op_end := _ps_redir_op_end(text, idx, n)) is not None:
            out.append(" ")
            is_single_gt = not (op_end >= 2 and text[op_end - 2] == ">")
            idx = _consume_ps_redir_target(
                text, op_end, n, aggressive_hash, allow_fd_dup=is_single_gt
            )
        else:
            out.append(text[idx])
            idx += 1
    return "".join(out)


def _split_ps_statements_and_pipes(text: str, aggressive_hash: bool = False) -> List[List[str]]:
    """Divide comandi PS per statement (; && || newline) preservando pipeline '|', commenti, quote e
    here-string.
    """
    stmts, cur_pipe, buf, buf_has_nonws, brace_d, i, n = [], [], [], False, 0, 0, len(text)
    while i < n:
        if (
            cmt_end := _skip_ps_pipe_comment(text, i, n, aggressive_hash=aggressive_hash)
        ) is not None:
            buf.append(" ")
            i = cmt_end
        elif (atom_end := _skip_ps_code_atom(text, i, n, aggressive_hash)) is not None:
            chunk = text[i:atom_end]
            buf.append(chunk)
            buf_has_nonws |= bool(chunk.strip())
            i = atom_end
        elif text[i] in ("{", "}"):
            brace_d, i = (brace_d + 1 if text[i] == "{" else max(0, brace_d - 1)), i + 1
            buf.append(text[i - 1])
            buf_has_nonws = True
        elif brace_d == 0 and (sep_l := _stmt_sep_len(text, i)):
            cur_pipe, buf, buf_has_nonws = _flush_ps_stmt_sep(
                text, i, buf, buf_has_nonws, cur_pipe, stmts
            )
            i += sep_l
        elif brace_d == 0 and text[i] == "|":
            cur_pipe, buf, buf_has_nonws = _flush_ps_pipe(buf, cur_pipe, stmts, False)
            i += 1
        else:
            buf.append(text[i])
            buf_has_nonws |= not text[i].isspace()
            i += 1
    _flush_ps_pipe(buf, cur_pipe, stmts, True)
    return stmts


__all__: list[str] = []
