# [ROLE]: Pure-stdlib PS/POSIX quote-hazard scanner and inline Python -c extractor.
"""PS/POSIX quote-hazard scanning and inline Python -c extraction (pure stdlib, leaf DAG)."""

from __future__ import annotations

import os
import re
from typing import List, Optional, Sequence, Set, Tuple

_SHELL_HAZARD_CHARS = (";", "|", "&", "<", ">", "`", "$", "(", ")", "{", "}", "\n", "\r")
_QUOTE_HAZARD_TRIGGERS = (";", "|", "&", ">", "<", "$(", "(", ")", "`", "\n", "\r", "{", "}")
_TRAILING_BS_INTERPRETER_VERBS = frozenset(
    (
        "python python3 py pythonw pyw python3w powershell pwsh cmd %comspec% bash sh zsh "
        "dash ksh ash env node bun deno perl ruby php lua awk gawk sed wsl cscript wscript "
        "mshta iex icm invoke-expression invoke-command start-process saps ."
    ).split()
)
_WIN32_TRAILING_BS_PATH_RE = re.compile(
    r"^(?:[A-Za-z]:\\(?:[A-Za-z0-9_.\- /\\]*\\)?|[A-Za-z0-9_.][A-Za-z0-9_.\- /\\]*\\)$"
)

_PY_VERBS = frozenset(("python", "python3", "py", "pythonw", "pyw", "python3w"))
_PY_ARG_FLAGS = frozenset(("-w", "-x", "--check-hash-based-pycs"))
_PY_C_FLAG_RE = re.compile(r"^-[bdeiopqrsuvx]*c(.*)$", re.IGNORECASE)
_PY_VER_VERB_RE = re.compile(r"^python(?:w)?[23](?:\.\d+t?)?w?$")
_ENV_VAL_LONG_FLAGS = ("--unset", "--chdir", "--argv0", "--split-string")
_ENV_VAL_SHORT_CHARS = frozenset(("u", "c", "a", "s"))
_ENV_KV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=", re.DOTALL)


def _strip_quotes(raw_s: str) -> str:
    s = raw_s.strip()
    return s[1:-1].strip() if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"') else s


def _norm_py_verb(tok: str) -> str:
    """Normalizza il nome dell'eseguibile Python rimuovendo &, parentesi, percorso e .exe."""
    s = _strip_quotes(str(tok or ""))
    base = os.path.basename(s.lstrip("&({$@").rstrip(")}").strip("\"'").replace("\\", "/")).lower()
    return base[:-4] if base.endswith(".exe") else base


def _consume_py_c_flag(
    words: List[str], idx: int, payloads: List[str], skip_indices: Set[int]
) -> bool:
    """Riconosce flag inline Python -c o combinati (-Bc, -Pc, -Rc, -c'code') estraendo il codice."""
    if not (m := _PY_C_FLAG_RE.match(words[idx])):
        return False
    skip_indices.add(idx)
    if inline_tail := m.group(1):
        payloads.append(inline_tail)
    elif idx + 1 < len(words):
        payloads.append(words[idx + 1])
        skip_indices.add(idx + 1)
    return True


def _is_env_assign_tok(tok: str) -> bool:
    return bool(_ENV_KV_RE.match(tok.lstrip("&({$@")))


def _is_shell_meta_tok(tok: str) -> bool:
    return bool(tok) and all(ch in "&({$@" for ch in tok)


def _norm_wrap_verb(tok: str) -> str:
    v = _norm_py_verb(tok)
    return v[:-4] if v.endswith((".cmd", ".bat")) else v


def _is_py_inline_verb(tok: str) -> bool:
    v = _norm_wrap_verb(tok)
    return v in _PY_VERBS or bool(_PY_VER_VERB_RE.match(v))


def _env_flag_takes_value(wl: str) -> bool:
    if wl.startswith("--"):
        return len(wl) >= 3 and "=" not in wl and any(f.startswith(wl) for f in _ENV_VAL_LONG_FLAGS)
    if wl.startswith("-") and len(wl) >= 2:
        for pos, ch in enumerate(wl[1:], 1):
            if ch in _ENV_VAL_SHORT_CHARS:
                return pos == len(wl) - 1
    return False


def _skip_inline_env_flags(words: List[str], idx: int) -> int:
    n = len(words)
    while idx < n:
        wl = words[idx].lower()
        if wl == "--":
            return idx + 1
        if _env_flag_takes_value(wl):
            idx += 2
        elif wl.startswith("-") or _is_env_assign_tok(words[idx]):
            idx += 1
        else:
            return idx
    return idx


def _advance_inline_py_idx(words: List[str]) -> int:
    idx, n = 0, len(words)
    while idx < n:
        w = words[idx]
        if _norm_wrap_verb(w) == "env":
            idx = _skip_inline_env_flags(words, idx + 1)
        elif _is_shell_meta_tok(w) or _is_env_assign_tok(w):
            idx += 1
        else:
            break
    return idx


def extract_python_inline_c_payloads(
    tokens: Sequence[Tuple[str, str, bool]],
) -> Tuple[List[str], Set[int]]:
    """Isola argomenti inline python/python3.x/py -c/-Bc/-Pc anche dietro wrapper env/VAR=val."""
    if not tokens:
        return [], set()
    words = [u for _, u, _ in tokens]
    first_idx = _advance_inline_py_idx(words)
    if first_idx >= len(words) or not _is_py_inline_verb(words[first_idx]):
        return [], set()
    payloads: List[str] = []
    skip_indices: Set[int] = set()
    i, n = first_idx + 1, len(words)
    while i < n:
        wl = words[i].lower()
        if _consume_py_c_flag(words, i, payloads, skip_indices):
            break
        if wl in _PY_ARG_FLAGS:
            i += 2
            continue
        if not wl.startswith("-"):
            break
        i += 1
    return payloads, skip_indices


def _step_tbs_dquote(
    text: str, i: int, n: int, start: int, unq: List[str], saw_tbs: bool
) -> Tuple[int, str, bool, bool]:
    ch = text[i]
    if ch == '"' and i + 1 < n and text[i + 1] == '"':
        if i > start and text[i - 1] == "\\":
            return i + 2, '"', True, False
        unq.append('"')
        return i + 2, '"', saw_tbs, True
    if ch == '"':
        is_tbs = saw_tbs or (i > start and text[i - 1] == "\\")
        nxt_i = i + 1
        glued = is_tbs and nxt_i < n and not text[nxt_i].isspace()
        return nxt_i, "", is_tbs, (not glued)
    unq.append(ch)
    return i + 1, '"', saw_tbs, True


def _step_tbs_squote(text: str, i: int, n: int, unq: List[str]) -> Tuple[int, str]:
    ch = text[i]
    if ch == "'" and i + 1 < n and text[i + 1] == "'":
        unq.append("'")
        return i + 2, "'"
    if ch == "'":
        return i + 1, ""
    unq.append(ch)
    return i + 1, "'"


def _step_tbs_unquoted(
    text: str, i: int, start: int, unq: List[str], was_q: bool
) -> Tuple[int, str, bool, int]:
    ch = text[i]
    if ch.isspace():
        return i, "", was_q, 1
    if ch in ('"', "'"):
        if ch == '"' and i > start and text[i - 1] == "\\":
            return i, "", was_q, -1
        return i + 1, ch, True, 0
    unq.append(ch)
    return i + 1, "", was_q, 0


def _step_tbs_char(
    text: str,
    i: int,
    n: int,
    start: int,
    in_q: str,
    was_q: bool,
    unq: List[str],
    saw_tbs: bool,
) -> Tuple[int, str, bool, bool, int]:
    if in_q == '"':
        nxt_i, nxt_q, nxt_tbs, ok = _step_tbs_dquote(text, i, n, start, unq, saw_tbs)
        return nxt_i, nxt_q, was_q, nxt_tbs, (0 if ok else -1)
    if in_q == "'":
        nxt_i, nxt_q = _step_tbs_squote(text, i, n, unq)
        return nxt_i, nxt_q, was_q, saw_tbs, 0
    nxt_i, nxt_q, nxt_wq, status = _step_tbs_unquoted(text, i, start, unq, was_q)
    return nxt_i, nxt_q, nxt_wq, saw_tbs, status


def _consume_tbs_tok(
    text: str, i: int, n: int
) -> Optional[Tuple[int, Tuple[str, str, bool], bool]]:
    start, in_q, was_q, unq, saw_tbs = i, "", False, [], False
    while i < n:
        i, in_q, was_q, saw_tbs, status = _step_tbs_char(
            text, i, n, start, in_q, was_q, unq, saw_tbs
        )
        if status < 0:
            return None
        if status > 0:
            break
    unq_s = "".join(unq)
    bad_tbs = saw_tbs and (unq_s.startswith("-") or not _WIN32_TRAILING_BS_PATH_RE.fullmatch(unq_s))
    if in_q or bad_tbs:
        return None
    return i, (text[start:i], unq_s, was_q), saw_tbs


def _skip_ws(text: str, i: int, n: int) -> int:
    while i < n and text[i].isspace():
        i += 1
    return i


def _collect_tbs_tokens(text: str) -> Optional[List[Tuple[str, str, bool]]]:
    tokens: List[Tuple[str, str, bool]] = []
    any_tbs, seen_tbs, i, n = False, False, 0, len(text)
    while (i := _skip_ws(text, i, n)) < n:
        tok_res = _consume_tbs_tok(text, i, n)
        if tok_res is None:
            return None
        i, tok, saw_tbs = tok_res
        if seen_tbs and (tok[2] or '"' in tok[0] or "'" in tok[0]):
            return None
        seen_tbs = seen_tbs or saw_tbs
        any_tbs = any_tbs or saw_tbs
        tokens.append(tok)
    return tokens if (tokens and any_tbs) else None


def _is_allowed_tbs_verb(tokens: List[Tuple[str, str, bool]]) -> bool:
    v_idx = _advance_inline_py_idx([u for _, u, _ in tokens])
    if v_idx >= len(tokens):
        return False
    verb = _norm_wrap_verb(tokens[v_idx][1])
    return (
        bool(verb) and verb not in _TRAILING_BS_INTERPRETER_VERBS and not _is_py_inline_verb(verb)
    )


def _ps_scan_trailing_bs_tokens(text: str) -> Optional[List[Tuple[str, str, bool]]]:
    """Valida e tokenizza in PS-mode path Win32 con backslash finale tra doppi apici."""
    if '\\"' not in text or "$" in text or any(h in text for h in _QUOTE_HAZARD_TRIGGERS):
        return None
    tokens = _collect_tbs_tokens(text)
    if tokens is None or not _is_allowed_tbs_verb(tokens):
        return None
    return tokens


def _is_escaped_dquote_at(text: str, i: int, n: int) -> bool:
    return text[i] == "\\" and i + 1 < n and text[i + 1] == '"'


def _step_single_q_dquote(text: str, i: int, n: int) -> Tuple[int, bool]:
    step = 2 if (text[i] == "'" and i + 1 < n and text[i + 1] == "'") else 1
    return i + step, not (text[i] == "'" and step == 1)


def _advance_dquote_hazard_step(
    text: str, i: int, n: int, in_s: bool, ps_in_d: bool, px_in_d: bool
) -> Tuple[int, bool, bool, bool, bool]:
    """Avanza di un passo lo stato quote duale PowerShell/POSIX restituendo divergenza."""
    ch = text[i]
    if in_s:
        nxt_i, nxt_s = _step_single_q_dquote(text, i, n)
        return nxt_i, nxt_s, ps_in_d, px_in_d, False
    if ch == "'" and not ps_in_d and not px_in_d:
        return i + 1, True, ps_in_d, px_in_d, False
    if _is_escaped_dquote_at(text, i, n):
        next_ps = not ps_in_d
        return i + 2, in_s, next_ps, px_in_d, bool(next_ps != px_in_d)
    if ch == '"':
        return i + 1, in_s, (not ps_in_d), (not px_in_d), False
    is_div = bool((ps_in_d != px_in_d) and ch in _SHELL_HAZARD_CHARS)
    return i + 1, in_s, ps_in_d, px_in_d, is_div


def _has_ps_posix_dquote_hazard(text: str) -> bool:
    """Rileva ambiguita di quote \\\" salvo path Win32 con backslash finale verificati."""
    if '\\"' not in text:
        return False
    in_s, ps_in_d, px_in_d, i, n, diverged = False, False, False, 0, len(text), False
    while i < n:
        i, in_s, ps_in_d, px_in_d, step_div = _advance_dquote_hazard_step(
            text, i, n, in_s, ps_in_d, px_in_d
        )
        diverged = diverged or step_div
    if ps_in_d != px_in_d or diverged:
        return _ps_scan_trailing_bs_tokens(text) is None
    return False


def _scan_ansic_esc_squote(text: str, start: int, n: int) -> Tuple[int, bool]:
    j, saw_esc_sq = start, False
    while j < n:
        ch = text[j]
        if ch == "\\" and j + 1 < n:
            is_ctrl = text[j + 1] == "c" and j + 2 < n
            saw_esc_sq |= text[j + (2 if is_ctrl else 1)] == "'"
            j += 3 if is_ctrl else 2
            continue
        if ch == "'":
            return j + 1, saw_esc_sq
        j += 1
    return n, True


def _step_quoted_haz_char(text: str, i: int, n: int, ch: str, in_q: str) -> Tuple[int, str]:
    if in_q == '"':
        bs_esc = ch == "\\" and i + 1 < n and text[i + 1] in ('"', "\\")
        if bs_esc or (ch == "`" and i + 1 < n):
            return i + 2, in_q
    if in_q == "'" and ch == "'" and i + 1 < n and text[i + 1] == "'":
        return i + 2, in_q
    return i + 1, ("" if ch == in_q else in_q)


def _step_ansic_unquoted(text: str, i: int, n: int) -> Tuple[int, str, bool]:
    ch = text[i]
    if ch == "\\" and i + 1 < n and text[i + 1] in ("\\", "'", '"'):
        return i + 2, "", False
    if ch == "$" and i + 1 < n and text[i + 1] == "'":
        nxt_i, hit = _scan_ansic_esc_squote(text, i + 2, n)
        return nxt_i, "", hit
    if ch in ("'", '"'):
        return i + 1, ch, False
    return i + 1, "", False


def _has_ps_posix_ansic_squote_hazard(text: str) -> bool:
    """Rileva $'...' contenente \\' o \\c' (divergenza POSIX ANSI-C vs single-quote PS)."""
    if "$'" not in text or ("\\'" not in text and "\\c'" not in text):
        return False
    in_q, i, n = "", 0, len(text)
    while i < n:
        if in_q:
            i, in_q = _step_quoted_haz_char(text, i, n, text[i], in_q)
            continue
        i, in_q, hit = _step_ansic_unquoted(text, i, n)
        if hit:
            return True
    return False


def _step_squote_hazard_diverged(
    text: str, i: int, n: int, ps_in_s: bool, px_in_s: bool
) -> Tuple[int, bool, bool, bool]:
    ch = text[i]
    if ch == "'" and i + 1 < n and text[i + 1] == "'" and ps_in_s:
        return i + 2, ps_in_s, px_in_s, False
    if ch == "\\" and i + 1 < n and text[i + 1] in ("\\", "'"):
        if text[i + 1] == "'":
            return i + 2, (not ps_in_s), False, (not ps_in_s or px_in_s)
        return i + 2, ps_in_s, px_in_s, False
    if ch == "'":
        return i + 1, (not ps_in_s), (not px_in_s), False
    return i + 1, ps_in_s, px_in_s, (ch in _SHELL_HAZARD_CHARS)


def _step_squote_unquoted(text: str, i: int, n: int) -> Tuple[int, bool, bool, bool, bool]:
    ch = text[i]
    if ch == "\\" and i + 1 < n and text[i + 1] in ("\\", "'"):
        return i + 2, False, (text[i + 1] == "'"), False, False
    if ch == "'":
        return i + 1, False, True, True, False
    if ch == '"':
        return i + 1, True, False, False, False
    return i + 1, False, False, False, False


def _step_squote_hazard(
    text: str, i: int, n: int, in_d: bool, ps_in_s: bool, px_in_s: bool
) -> Tuple[int, bool, bool, bool, bool]:
    if in_d:
        ch = text[i]
        bs_esc = ch == "\\" and i + 1 < n and text[i + 1] in ('"', "\\")
        if bs_esc or (ch == "`" and i + 1 < n):
            return i + 2, True, ps_in_s, px_in_s, False
        return i + 1, (ch != '"'), ps_in_s, px_in_s, False
    if ps_in_s and px_in_s:
        nxt_i, nxt_s = _step_single_q_dquote(text, i, n)
        return nxt_i, False, nxt_s, nxt_s, False
    if ps_in_s != px_in_s:
        nxt_i, nxt_ps, nxt_px, div = _step_squote_hazard_diverged(text, i, n, ps_in_s, px_in_s)
        return nxt_i, False, nxt_ps, nxt_px, div
    return _step_squote_unquoted(text, i, n)


def _has_ps_posix_squote_hazard(text: str) -> bool:
    """Rileva \\' non quotato dove la lettura POSIX e PowerShell divergono su operatori shell."""
    if "\\'" not in text:
        return False
    in_d, ps_in_s, px_in_s, i, n, diverged = False, False, False, 0, len(text), False
    while i < n:
        i, in_d, ps_in_s, px_in_s, step_div = _step_squote_hazard(
            text, i, n, in_d, ps_in_s, px_in_s
        )
        diverged = diverged or step_div
    if ps_in_s != px_in_s:
        return True
    return diverged and any(h in text for h in _QUOTE_HAZARD_TRIGGERS)


def _has_any_ps_posix_quote_hazard(text: str) -> bool:
    return (
        _has_ps_posix_dquote_hazard(text)
        or _has_ps_posix_ansic_squote_hazard(text)
        or _has_ps_posix_squote_hazard(text)
    )


__all__ = [
    "_ENV_KV_RE",
    "_ENV_VAL_LONG_FLAGS",
    "_ENV_VAL_SHORT_CHARS",
    "_PY_ARG_FLAGS",
    "_PY_C_FLAG_RE",
    "_PY_VERBS",
    "_PY_VER_VERB_RE",
    "_QUOTE_HAZARD_TRIGGERS",
    "_SHELL_HAZARD_CHARS",
    "_TRAILING_BS_INTERPRETER_VERBS",
    "_WIN32_TRAILING_BS_PATH_RE",
    "_advance_dquote_hazard_step",
    "_advance_inline_py_idx",
    "_collect_tbs_tokens",
    "_consume_py_c_flag",
    "_consume_tbs_tok",
    "_env_flag_takes_value",
    "_has_any_ps_posix_quote_hazard",
    "_has_ps_posix_ansic_squote_hazard",
    "_has_ps_posix_dquote_hazard",
    "_has_ps_posix_squote_hazard",
    "_is_allowed_tbs_verb",
    "_is_env_assign_tok",
    "_is_escaped_dquote_at",
    "_is_py_inline_verb",
    "_is_shell_meta_tok",
    "_norm_py_verb",
    "_norm_wrap_verb",
    "_ps_scan_trailing_bs_tokens",
    "_scan_ansic_esc_squote",
    "_skip_inline_env_flags",
    "_step_ansic_unquoted",
    "_step_quoted_haz_char",
    "_step_single_q_dquote",
    "_step_squote_hazard",
    "_step_squote_hazard_diverged",
    "_step_squote_unquoted",
    "_step_tbs_char",
    "_step_tbs_dquote",
    "_step_tbs_squote",
    "_step_tbs_unquoted",
    "_strip_quotes",
    "extract_python_inline_c_payloads",
]
