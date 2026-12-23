# -*- coding: utf-8 -*-
"""Tokenizzazione lessicale shell/PowerShell (here-string @'/@\", backtick, bilanciamento), unwrap e quote guard per HookGateV2."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common import split_shell_segments
from _internal.nk_hook_gate import _is_env_assign_tok
from _internal.nk_hook_gate.constants import (
    _CMD_C_WRAPPER_RE,
    _HERE_STRING_START_RE,  # noqa: F401
    _PS_COMMAND_WRAPPER_RE,
    _PS_SIMPLE_LIT_RE,
    _SAFE_PS_ENV_ALLOWLIST,
    _SAFE_PS_ENV_ASSIGN_RE,
    _consume_here_string_raw,
    _env_flag_takes_value,
    _find_here_string_close,
    _is_cmd_switch_tok,
    _match_here_string_open,
    _strip_wrapping_quotes,  # noqa: F401
    extract_ps_command_payload,
    extract_ps_positional_payload,  # noqa: F401
)
from _internal.nk_hook_gate.shell_ps_posix import (  # noqa: F401
    _ANSIC_ESC_MAP, _HEX_CHARS, _OCT_CHARS, _POSIX_SH_C_VERBS, _POSIX_SH_LONG_VAL_FLAGS, _PS_COMMENT_PREV,
    _advance_ps_nested_span, _advance_ps_single_q, _append_ps_scriptblocks, _consume_posix_ansic,
    _consume_posix_quoted_seg, _consume_ps_fd_dup, _consume_ps_redir_leading_atom, _consume_ps_redir_target,
    _decode_ansic_escape, _extract_posix_sh_c_payloads, _extract_posix_sh_c_wrapper, _flush_ps_pipe,
    _flush_ps_stmt_sep, _here_string_end_idx, _is_ascii_digit, _is_dq_herestring_close, _is_posix_optname,
    _norm_cmd_verb, _pop_sb_closer, _posix_opt_transitions, _posix_short_opt_c_mode,
    _posix_short_opt_o_before_c, _posix_short_opt_transitions, _posix_tok_unq_payload,
    _ps_backtick_line_cont_end, _ps_redir_op_end, _read_radix_digits, _record_maximal_span,
    _scan_ps_scriptblock_pass, _skip_leading_meta_tokens, _skip_ps_code_atom, _skip_ps_comment,
    _skip_ps_pipe_comment, _split_ps_statements_and_pipes, _step_posix_bfs_state, _step_ps_nested_dquote,
    _step_ps_nested_paren, _step_ps_redir_bareword, _step_sb_code, _step_sb_delim, _step_sb_dquote,
    _step_sb_herestring_iter, _step_single_q, _stmt_sep_len, _strip_ps_redirections, _unquote_posix_word,
)

_DEPTH_DELTAS = {"(": (1, 0, 0), ")": (-1, 0, 0), "[": (0, 1, 0), "]": (0, -1, 0), "{": (0, 0, 1), "}": (0, 0, -1)}
_CMD_C_FLAGS = frozenset(("/c", "/k", "/r"))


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


def _is_backtick_obf_char(text: str, idx: int, n: int) -> bool:
    return text[idx] == "`" and idx + 1 < n and bool(re.match(r"[a-zA-Z0-9_./\\:-]", text[idx + 1]))


def _has_unquoted_ps_backtick_pass(cmd_str: str, aggressive_hash: bool = False, *, skip_ps_comments: bool = False) -> bool:
    """Esegue una singola passata di rilevamento backtick PS fuori da quote/here-string/commenti."""
    in_single, in_double, idx, n = False, False, 0, len(cmd_str)
    while idx < n:
        ch = cmd_str[idx]
        if in_single:
            idx, in_single = _step_single_q(cmd_str, idx, n)
        elif in_double:
            idx, in_double = _skip_double_quoted_span(cmd_str, idx, n)
        elif skip_ps_comments and (cmt_end := _skip_ps_comment(cmd_str, idx, n, aggressive_hash=aggressive_hash)) is not None:
            idx = cmt_end
        elif ch == "@" and (hs_end := _here_string_end_idx(cmd_str, idx, n, aggressive_hash=aggressive_hash)) is not None:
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
    return "#" in cmd_str and any(_has_unquoted_ps_backtick_pass(cmd_str, agg, skip_ps_comments=True) for agg in (False, True))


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


def _deobfuscate_ps_backticks_pass(cmd_str: str, *, skip_ps_comments: bool = True, aggressive_hash: bool = False) -> str:
    """Rimuove i backtick di offuscamento PowerShell fuori da single-quote, here-string @' e commenti PS."""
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
        if skip_ps_comments and (cmt_end := _skip_ps_pipe_comment(cmd_str, idx, n, aggressive_hash=aggressive_hash)) is not None:
            out.append(cmd_str[idx:cmt_end])
            idx = cmt_end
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
        idx = _step_ps_backtick_plain(cmd_str, idx, n, out)
    return "".join(out)


def _deobfuscate_ps_backticks(cmd_str: str) -> str:
    """Rimuove i backtick di offuscamento PowerShell fuori dalle stringhe a singolo apice e here-string @'."""
    return _deobfuscate_ps_backticks_pass(cmd_str, skip_ps_comments=True, aggressive_hash=False)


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


def _split_shell_segments_single(cmd_str: str, aggressive_hash: bool = False) -> List[str]:
    consumer = (lambda t, i, n: _consume_here_string_raw(t, i, n, True)) if aggressive_hash else _consume_here_string_raw
    return split_shell_segments(cmd_str, here_string_consumer=consumer, split_single_ampersand=True, ps_backtick_in_double=True)


def _strip_ps_comments_pass(text: str, aggressive_hash: bool = False) -> str:
    """Rimuove i commenti PowerShell (# fino a newline e <# ... #>) fuori da quote/here-string in O(n)."""
    out: List[str] = []
    idx, n = 0, len(text)
    while idx < n:
        if (cmt_end := _skip_ps_pipe_comment(text, idx, n, aggressive_hash=aggressive_hash)) is not None:
            out.append(" ")
            idx = cmt_end
        elif (atom_end := _skip_ps_code_atom(text, idx, n, aggressive_hash)) is not None:
            out.append(text[idx:atom_end])
            idx = atom_end
        else:
            out.append(text[idx])
            idx += 1
    return "".join(out)


def _append_extra_segs(segs: List[str], seen: set[str], extra: List[str], *, require_balanced: bool = False) -> None:
    for s in extra:
        if s not in seen and (not require_balanced or _tokenize_shell_tokens(s) is not None):
            seen.add(s)
            segs.append(s)


def _split_shell_segments_dual(cmd_str: str) -> List[str]:
    segs = _split_shell_segments_single(cmd_str, False)
    if "#" not in cmd_str:
        return segs
    seen = set(segs)
    if "@" in cmd_str:
        _append_extra_segs(segs, seen, _split_shell_segments_single(cmd_str, True))
    no_cmt = _strip_ps_comments_pass(cmd_str, False)
    if no_cmt != cmd_str:
        _append_extra_segs(segs, seen, _split_shell_segments_single(no_cmt, False), require_balanced=True)
    no_cmt_agg = _strip_ps_comments_pass(cmd_str, True)
    if no_cmt_agg not in (cmd_str, no_cmt):
        _append_extra_segs(segs, seen, _split_shell_segments_single(no_cmt_agg, False), require_balanced=True)
    return segs


def _split_shell_segments(cmd_str: str) -> List[str]:
    """Divide il comando su separatori shell non quotati (| || && ; newline &) preservando here-string e 2>&1."""
    return _split_shell_segments_dual(cmd_str)


def _hs_tok_close_idx(seg: str, hs: Tuple[int, str]) -> int:
    close_i = _find_here_string_close(seg, hs[0], hs[1])
    if close_i == -1 or ("#" in seg and _find_here_string_close(seg, hs[0], hs[1], True) != close_i):
        return -1
    return close_i


def _consume_ansic_tok_span(seg: str, idx: int, n: int, unq: List[str]) -> int:
    j = idx + 2
    while j < n:
        ch = seg[j]
        if ch == "\\" and j + 1 < n:
            j += 3 if (seg[j + 1] == "c" and j + 2 < n) else 2
            continue
        if ch == "'":
            unq.append(seg[idx : j + 1])
            return j + 1
        j += 1
    return -1


def _consume_special_tok_atom(seg: str, idx: int, n: int, unq: List[str]) -> Tuple[bool, int]:
    ch = seg[idx]
    if ch == "@" and (hs := _match_here_string_open(seg, idx)) is not None:
        close_i = _hs_tok_close_idx(seg, hs)
        if close_i == -1:
            return True, -1
        unq.append(seg[hs[0] : close_i - 2])
        return True, close_i
    if ch == "$" and idx + 1 < n and seg[idx + 1] == "'":
        return True, _consume_ansic_tok_span(seg, idx, n, unq)
    return False, idx


def _consume_single_shell_tok(seg: str, idx: int, n: int) -> Optional[Tuple[int, Tuple[str, str, bool]]]:
    """Legge un singolo token shell rispettando quote e here-string, restituendo None su chiusura mancante."""
    start, unq, was_quoted, in_q = idx, [], False, ""
    while idx < n:
        ch = seg[idx]
        if in_q:
            idx, in_q = _step_quoted_tok_char(seg, idx, n, in_q, unq)
            continue
        if ch.isspace():
            break
        handled, nxt = _consume_special_tok_atom(seg, idx, n, unq)
        if handled:
            if nxt == -1:
                return None
            was_quoted, idx = True, nxt
            continue
        if ch in ("'", '"'):
            in_q, was_quoted, idx = ch, True, idx + 1
            continue
        unq.append(ch)
        idx += 1
    return None if in_q else (idx, (seg[start:idx], "".join(unq), was_quoted))


def _step_ps_mode_quoted(seg: str, idx: int, n: int, in_q: str, unq: List[str]) -> Tuple[int, str]:
    ch = seg[idx]
    if ch == in_q and idx + 1 < n and seg[idx + 1] == in_q:
        unq.append(in_q)
        return idx + 2, in_q
    if ch == in_q:
        return idx + 1, ""
    unq.append(ch)
    return idx + 1, in_q


def _consume_ps_mode_tok(seg: str, idx: int, n: int) -> Optional[Tuple[int, Tuple[str, str, bool]]]:
    start, unq, was_q, in_q = idx, [], False, ""
    while idx < n:
        ch = seg[idx]
        if in_q:
            idx, in_q = _step_ps_mode_quoted(seg, idx, n, in_q, unq)
            continue
        if ch.isspace():
            break
        if ch in ("'", '"'):
            in_q, was_q, idx = ch, True, idx + 1
            continue
        unq.append(ch)
        idx += 1
    return None if in_q else (idx, (seg[start:idx], "".join(unq), was_q))


def _tokenize_shell_tokens_ps_mode(seg: str) -> Optional[List[Tuple[str, str, bool]]]:
    """Tokenizza in semantica PowerShell (backslash letterale dentro doppi apici, escape '')."""
    tokens: List[Tuple[str, str, bool]] = []
    idx, n = 0, len(seg)
    while idx < n:
        while idx < n and seg[idx].isspace():
            idx += 1
        if idx >= n:
            break
        res = _consume_ps_mode_tok(seg, idx, n)
        if res is None:
            return None
        idx, tok = res
        tokens.append(tok)
    return tokens


def _try_trailing_bs_ps_tokens(seg: str) -> Optional[List[Tuple[str, str, bool]]]:
    from _internal.nk_hook_gate import _ps_scan_trailing_bs_tokens

    ps_scan = _ps_scan_trailing_bs_tokens(seg)
    if ps_scan is None:
        return None
    ps_mode = _tokenize_shell_tokens_ps_mode(seg)
    return ps_mode if ps_mode == ps_scan else None


def _tokenize_shell_tokens(seg: str) -> Optional[List[Tuple[str, str, bool]]]:
    """Tokenizza una riga shell rispettando quote/here-string e parita backslash finale Win32."""
    tokens, n, idx = [], len(seg), 0
    while idx < n:
        while idx < n and seg[idx].isspace():
            idx += 1
        if idx >= n:
            break
        tok_res = _consume_single_shell_tok(seg, idx, n)
        if tok_res is None:
            return _try_trailing_bs_ps_tokens(seg)
        idx, tok = tok_res
        tokens.append(tok)
    if '\\"' in seg and tokens != _tokenize_shell_tokens_ps_mode(seg):
        return _try_trailing_bs_ps_tokens(seg)
    return tokens


def _extract_cmd_c_quote_aware(chunk: str) -> str:
    """Estrae in modo quote-aware il payload dopo cmd /c|/k|/r evitando match falsi dentro argomenti quotati."""
    toks = _tokenize_shell_tokens(chunk)
    if not toks:
        return ""
    idx = _skip_leading_meta_tokens(toks)
    if idx >= len(toks):
        return ""
    raw_v = toks[idx][1].lstrip("&({$@").rstrip(")}").strip("\"'")
    if raw_v.lower() != "%comspec%" and _norm_cmd_verb(raw_v) != "cmd":
        return ""
    j = idx + 1
    while j < len(toks):
        _, unq_t, was_q = toks[j]
        if was_q:
            return ""
        low_t = unq_t.lower()
        if low_t in _CMD_C_FLAGS:
            tail = toks[j + 1 :]
            if not tail:
                return ""
            if len(tail) == 1:
                return _clean_wrapped_inner(tail[0][0])
            return " ".join(t[1] for t in tail).strip()
        if _is_cmd_switch_tok(low_t):
            j += 1
            continue
        return ""
    return ""


def _short_env_split_pos(low_t: str) -> int:
    if low_t.startswith("--") or not low_t.startswith("-"):
        return -1
    for pos, ch in enumerate(low_t[1:], 1):
        if ch == "s":
            return pos
        if ch in ("u", "c", "a"):
            return -1
    return -1


def _join_env_split_payload(raw_inner: str, toks: List[Tuple[str, str, bool]], rest_idx: int) -> str:
    inner = _clean_wrapped_inner(raw_inner.rstrip(")}"))
    rest = " ".join(t[0] for t in toks[rest_idx:]).strip()
    return f"{inner} {rest}".strip() if rest else inner


def _resolve_split_kind(low_t: str) -> Tuple[bool, int]:
    head = low_t.split("=", 1)[0]
    is_long = head.startswith("--s") and "--split-string".startswith(head)
    return is_long, (-1 if is_long else _short_env_split_pos(low_t))


def _resolve_split_inline_raw(is_long: bool, s_pos: int, low_t: str, unq_t: str) -> Optional[str]:
    head = low_t.split("=", 1)[0]
    if "=" in unq_t and (is_long or s_pos == len(head) - 1):
        return unq_t.split("=", 1)[1]
    if not is_long and s_pos < len(low_t) - 1:
        return unq_t[s_pos + 1 :]
    return None


def _extract_env_split_string(toks: List[Tuple[str, str, bool]], j: int, low_t: str, unq_t: str) -> Optional[str]:
    """Estrae il payload interno di env -S/-iS/--s/--split/--split-string mantenendo argomenti residui."""
    is_long, s_pos = _resolve_split_kind(low_t)
    if not is_long and s_pos == -1:
        return None
    inline_raw = _resolve_split_inline_raw(is_long, s_pos, low_t, unq_t)
    if inline_raw is not None:
        return _join_env_split_payload(inline_raw, toks, j + 1)
    return _join_env_split_payload(toks[j + 1][0], toks, j + 2) if j + 1 < len(toks) else ""


def _env_flag_step(low_t: str, after_dd: bool) -> Tuple[int, bool]:
    """Calcola l'avanzamento dei token per i flag di env prima del comando target."""
    if low_t == "--":
        return 1, True
    if _env_flag_takes_value(low_t):
        return 2, after_dd
    if low_t.startswith("-"):
        return 1, after_dd
    return 0, after_dd


def _extract_env_wrapper(toks: Optional[List[Tuple[str, str, bool]]]) -> str:
    """Estrae il comando interno dopo env [-i|-u VAR|VAR=VAL|...] in modo quote-aware."""
    if not toks:
        return ""
    idx = _skip_leading_meta_tokens(toks)
    if idx >= len(toks):
        return ""
    verb = _norm_cmd_verb(toks[idx][1])
    if (verb[:-4] if verb.endswith((".cmd", ".bat")) else verb) != "env":
        return ""
    j, n, after_dd = idx + 1, len(toks), False
    while j < n:
        _, unq_t, _ = toks[j]
        low_t = unq_t.lower()
        if not after_dd:
            if (split_res := _extract_env_split_string(toks, j, low_t, unq_t)) is not None:
                return split_res
            step, after_dd = _env_flag_step(low_t, after_dd)
            if step > 0:
                j += step
                continue
        if _is_env_assign_tok(unq_t):
            j += 1
            continue
        break
    return " ".join(t[0] for t in toks[j:]).strip() if j < n else ""


def _append_ps_positional(toks: Optional[List[Tuple[str, str, bool]]], text: str, found: List[str]) -> None:
    """Aggiunge il payload posizionale o multi-argomento PowerShell se non duplicato."""
    pos_raw, is_multi = extract_ps_command_payload(toks, _norm_cmd_verb) if toks else ("", False)
    pos_inner = pos_raw if is_multi else _clean_wrapped_inner(pos_raw)
    if pos_inner and pos_inner != text and pos_inner not in found:
        found.append(pos_inner)


def _add_unique_inner(cand: str, orig_text: str, found: List[str]) -> None:
    if cand and cand != orig_text and cand not in found:
        found.append(cand)


def _unwrap_single_chunk(chunk: str, orig_text: str, found: List[str]) -> None:
    toks_c = _tokenize_shell_tokens(chunk)
    cmd_inner = _extract_cmd_c_quote_aware(chunk)
    for cand in (cmd_inner, _extract_env_wrapper(toks_c), *_extract_posix_sh_c_payloads(toks_c)):
        _add_unique_inner(cand, orig_text, found)
    for rx in (_PS_COMMAND_WRAPPER_RE, _CMD_C_WRAPPER_RE):
        if rx is _CMD_C_WRAPPER_RE and (cmd_inner or toks_c is not None):
            continue
        m = rx.search(chunk)
        _add_unique_inner(_clean_wrapped_inner(m.group(1)) if m else "", orig_text, found)
    _append_ps_positional(toks_c, orig_text, found)


def _unwrap_single_view(view: str, orig_text: str, found: List[str]) -> None:
    for chunk in [view, *(s for s in _split_shell_segments(view) if s != view)]:
        _unwrap_single_chunk(chunk, orig_text, found)
    _append_ps_scriptblocks(view, found)


def _unwrap_shell_once(text: str) -> List[str]:
    """Estrae un livello di comandi annidati da powershell -c, cmd /c, env, bash/sh -c o &/%/. {...}."""
    found: List[str] = []
    deobf = _deobfuscate_ps_backticks(text)
    _unwrap_single_view(deobf, text, found)
    if "#" in text:
        agg_deobf = _deobfuscate_ps_backticks(_strip_ps_comments_pass(text, True))
        if agg_deobf != deobf and agg_deobf != text:
            _unwrap_single_view(agg_deobf, text, found)
    if not found and deobf != text:
        _add_unique_inner(deobf, text, found)
    return found


def _unwrap_shell_subcommands_ex(cmd_str: str, max_depth: int = 4) -> Tuple[List[str], bool]:
    """Estrae comandi annidati fino a max_depth segnalando depth_exceeded se l'espansione continua."""
    subcommands: List[str] = []
    seen = {cmd_str}
    frontier = [cmd_str]
    depth_exceeded = False
    for step in range(max_depth + 1):
        candidates = [i for cur in frontier for i in _unwrap_shell_once(cur)]
        next_frontier = [i for i in dict.fromkeys(candidates) if i not in seen]
        if not next_frontier:
            break
        if step >= max_depth:
            depth_exceeded = True
            break
        seen.update(next_frontier)
        subcommands.extend(next_frontier)
        frontier = next_frontier
    return subcommands, depth_exceeded


def _unwrap_shell_subcommands(cmd_str: str) -> List[str]:
    """Estrae ricorsivamente (fino a 4 livelli) comandi annidati powershell -c, cmd /c, env, bash/sh e & {...}."""
    subcommands, _ = _unwrap_shell_subcommands_ex(cmd_str, max_depth=4)
    return subcommands


def is_safe_ps_env_assignment_seg(seg: str) -> bool:
    """True solo se seg e un singolo assegnamento PowerShell $env:<ALLOWLIST> = <letterale>."""
    m = _SAFE_PS_ENV_ASSIGN_RE.match(seg or "")
    if not m or (m.group(1) or m.group(2) or "").upper() not in _SAFE_PS_ENV_ALLOWLIST:
        return False
    rhs = m.group(3).strip()
    if not rhs or any(ch in rhs for ch in ("`", ";", "|", "&", "<", ">", "\n", "\r")) or "$(" in rhs or "${" in rhs:
        return False
    if _PS_SIMPLE_LIT_RE.fullmatch(rhs):
        return True
    toks = _tokenize_shell_tokens(rhs)
    return toks is not None and len(toks) == 1 and toks[0][2] and toks[0][0] == rhs


def _malformed_quotes_denial() -> Dict[str, Any]:
    return {"decision": "deny", "reason_code": "MALFORMED_SHELL_QUOTES", "reason": "Malformed/unbalanced shell quotes are blocked fail-closed."}


def check_unbalanced_quotes_fail_closed(cmd_deobf: str) -> Optional[Dict[str, Any]]:
    """Blocca fail-closed quote shell non bilanciate sui segmenti top-level di cmd_deobf."""
    segs = (_split_shell_segments(cmd_deobf) or [cmd_deobf]) if (cmd_deobf and cmd_deobf.strip()) else ()
    return next((_malformed_quotes_denial() for s in segs if s.strip() and _tokenize_shell_tokens(s) is None), None)
