# [ROLE]: Shell output-flag, redirection-target, and wrapper-index extractors (pure stdlib).
"""Estrazione target redirezione (>/>>) e flag output (-o/--output/sort/git ls-files)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from _internal.nk_hook_gate import _env_flag_takes_value, _is_env_assign_tok, _is_shell_meta_tok
from _internal.nk_hook_gate.constants import (
    _OUTPUT_FLAG_NAMES,
    _PROTECTED_FILE_EXTS,
    _PROTECTED_ROOT_FILENAMES,
    _consume_here_string_raw,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.ro_security_rules import extract_sort_output_targets
from _internal.nk_hook_gate.shell_tokenize import (
    _advance_ps_nested_span,
    _deobfuscate_ps_backticks,
    _norm_cmd_verb,
    _skip_ps_code_atom,
    _split_shell_segments,
    _tokenize_shell_tokens,
    _unwrap_shell_subcommands,
)

_ONLY_MATCHING_O_VERBS = frozenset(
    ("rg", "ripgrep", "grep", "egrep", "fgrep", "select-string", "sls")
)
_SKIP_VAL_FLAGS_OUTPUT = frozenset(
    (
        "-pattern",
        "-path",
        "-literalpath",
        "-filter",
        "-include",
        "-exclude",
        "-e",
        "--regexp",
        "-g",
        "--glob",
    )
)
_SKIP_PFX_FLAGS_OUTPUT = (
    "-pattern:",
    "-pattern=",
    "-path:",
    "-path=",
    "-literalpath:",
    "-literalpath=",
    "--regexp=",
    "-e=",
)
_GIT_LOCAL_VAL_FLAGS = frozenset(
    (
        "-C",
        "-c",
        "--git-dir",
        "--work-tree",
        "--namespace",
        "--super-prefix",
        "--config-env",
        "--attr-source",
    )
)
_PY_VERBS_SET = frozenset(("python", "python3", "py", "pythonw", "pyw", "python3w"))
_PY_VER_VERB_RE = re.compile(r"^python(?:w)?[23](?:\.\d+t?)?w?$")
_PYTHON_VERBS = _PY_VERBS_SET
_REDIR_DUP_RE = re.compile(r"&(?:\d+|-)(?=$|[\s;|&)}])")


@dataclass(frozen=True, slots=True)
class _OutputScanCtx:
    """Contesto immutabile per la scansione dei flag output di un singolo segmento shell."""

    words: List[str]
    n: int
    first_idx: int
    v0: str
    is_pytest: bool
    is_python: bool


def _is_python_verb(v: str) -> bool:
    return v in _PY_VERBS_SET or bool(_PY_VER_VERB_RE.match(v))


def _norm_exec_verb(tok: str) -> str:
    v = _norm_cmd_verb(tok)
    return v[:-4] if v.endswith((".cmd", ".bat")) else v


def _skip_env_flags(words: List[str], idx: int) -> int:
    n = len(words)
    while 0 <= idx < n:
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


def _advance_shell_wrapper_idx(words: List[str], idx: int = 0) -> int:
    n = len(words)
    while 0 <= idx < n:
        w = words[idx]
        if _norm_exec_verb(w) == "env":
            idx = _skip_env_flags(words, idx + 1)
        elif _is_shell_meta_tok(w) or _is_env_assign_tok(w):
            idx += 1
        else:
            break
    return idx


def _maybe_advance_ps_subexpr(
    cmd_str: str, idx: int, n: int, aggressive_hash: bool = False
) -> Optional[int]:
    if cmd_str[idx] == "$" and idx + 1 < n and cmd_str[idx + 1] == "(":
        return _advance_ps_nested_span(cmd_str, idx + 1, n, "(", aggressive_hash)
    return None


def _step_redir_in_single(cmd_str: str, idx: int, n: int) -> tuple[bool, int, bool, bool]:
    ch = cmd_str[idx]
    if ch == "'" and idx + 1 < n and cmd_str[idx + 1] == "'":
        return True, idx + 2, True, False
    return True, idx + 1, ch != "'", False


def _step_redir_in_double(
    cmd_str: str, idx: int, n: int, aggressive_hash: bool = False
) -> tuple[bool, int, bool, bool]:
    ch = cmd_str[idx]
    if (ch == "\\" and idx + 1 < n and cmd_str[idx + 1] in ('"', "\\")) or (
        ch == "`" and idx + 1 < n
    ):
        return True, idx + 2, False, True
    if (sub_end := _maybe_advance_ps_subexpr(cmd_str, idx, n, aggressive_hash)) is not None:
        return True, sub_end, False, True
    return True, idx + 1, False, ch != '"'


def _step_redir_quote_or_hs(
    cmd_str: str,
    idx: int,
    n: int,
    in_single: bool,
    in_double: bool,
    aggressive_hash: bool = False,
) -> tuple[bool, int, bool, bool]:
    ch = cmd_str[idx]
    if in_single:
        return _step_redir_in_single(cmd_str, idx, n)
    if in_double:
        return _step_redir_in_double(cmd_str, idx, n, aggressive_hash)
    if ch == "\\" and idx + 1 < n and cmd_str[idx + 1] in ("'", '"', "\\"):
        return True, idx + 2, False, False
    if (
        ch == "@"
        and (hs_end := _consume_here_string_raw(cmd_str, idx, n, aggressive_hash)) is not None
    ):
        return True, hs_end, False, False
    if ch in ("'", '"'):
        return True, idx + 1, ch == "'", ch == '"'
    return False, idx, False, False


def _step_redir_dquote_tok(
    cmd_str: str,
    j: int,
    n: int,
    tok_chars: List[str],
    ps_mode: bool,
    aggressive_hash: bool,
) -> Tuple[int, str]:
    c = cmd_str[j]
    if ps_mode:
        if c == "`" and j + 1 < n:
            tok_chars.append(cmd_str[j : j + 2])
            return j + 2, '"'
        if c == '"' and j + 1 < n and cmd_str[j + 1] == '"':
            tok_chars.append('"')
            return j + 2, '"'
    elif c == "\\" and j + 1 < n and cmd_str[j + 1] in ('"', "\\"):
        tok_chars.append(cmd_str[j + 1])
        return j + 2, '"'
    if (sub_end := _maybe_advance_ps_subexpr(cmd_str, j, n, aggressive_hash)) is not None:
        tok_chars.append(cmd_str[j:sub_end])
        return sub_end, '"'
    if c == '"':
        return j + 1, ""
    tok_chars.append(c)
    return j + 1, '"'


def _step_redir_quoted_tok(
    cmd_str: str,
    j: int,
    n: int,
    q_char: str,
    tok_chars: List[str],
    ps_mode: bool = False,
    aggressive_hash: bool = False,
) -> Tuple[int, str]:
    if q_char == '"':
        return _step_redir_dquote_tok(cmd_str, j, n, tok_chars, ps_mode, aggressive_hash)
    c = cmd_str[j]
    if ps_mode and c == "'" and j + 1 < n and cmd_str[j + 1] == "'":
        tok_chars.append("'")
        return j + 2, "'"
    if c == "'":
        return j + 1, ""
    tok_chars.append(c)
    return j + 1, q_char


def _step_redir_plain_tok(
    cmd_str: str, j: int, n: int, tok_chars: List[str], aggressive_hash: bool = False
) -> Tuple[bool, int, str]:
    c = cmd_str[j]
    if (sub_end := _maybe_advance_ps_subexpr(cmd_str, j, n, aggressive_hash)) is not None:
        tok_chars.append(cmd_str[j:sub_end])
        return False, sub_end, ""
    if c in ("'", '"'):
        return False, j + 1, c
    if c in (" ", "\t", ";", "|", "&", "\n", "\r", "(", ")", "}", "<", ">"):
        return True, j, ""
    tok_chars.append(c)
    return False, j + 1, ""


def _read_ps_leading_redir_tok(
    cmd_str: str, j: int, n: int, aggressive_hash: bool
) -> Optional[Tuple[str, int]]:
    ch = cmd_str[j]
    if ch in ("'", '"'):
        tok_chars: List[str] = []
        q_char, k = ch, j + 1
        while k < n and q_char:
            k, q_char = _step_redir_quoted_tok(
                cmd_str, k, n, q_char, tok_chars, True, aggressive_hash
            )
        return ("".join(tok_chars).strip() or "__empty_redirect__"), k
    if (sub_end := _maybe_advance_ps_subexpr(cmd_str, j, n, aggressive_hash)) is not None:
        return cmd_str[j:sub_end], sub_end
    if ch == "(":
        return "__empty_redirect__", _advance_ps_nested_span(cmd_str, j, n, "(", aggressive_hash)
    if ch == "@" and j + 1 < n and cmd_str[j + 1] == "(":
        return "__empty_redirect__", _advance_ps_nested_span(
            cmd_str, j + 1, n, "(", aggressive_hash
        )
    return None


def _read_redir_target_token(
    cmd_str: str, j: int, n: int, *, ps_mode: bool = False, aggressive_hash: bool = False
) -> Tuple[str, int]:
    if (
        ps_mode
        and j < n
        and (lead := _read_ps_leading_redir_tok(cmd_str, j, n, aggressive_hash)) is not None
    ):
        return lead
    tok_chars: List[str] = []
    q_char = ""
    while j < n:
        if q_char:
            j, q_char = _step_redir_quoted_tok(
                cmd_str, j, n, q_char, tok_chars, ps_mode, aggressive_hash
            )
            continue
        stop, j, q_char = _step_redir_plain_tok(cmd_str, j, n, tok_chars, aggressive_hash)
        if stop:
            break
    return ("".join(tok_chars).strip() or "__empty_redirect__"), j


def _match_redir_op_and_target_start(cmd_str: str, idx: int, n: int) -> Tuple[Optional[int], int]:
    if idx > 0 and cmd_str[idx - 1] in ("-", "="):
        return None, idx + 1
    is_append = idx + 1 < n and cmd_str[idx + 1] == ">"
    op_end = idx + (2 if is_append else 1)
    if op_end < n and cmd_str[op_end] == "=":
        return None, op_end + 1
    if not is_append and op_end < n and cmd_str[op_end] == "&":
        if (m_dup := _REDIR_DUP_RE.match(cmd_str, op_end)) is not None:
            return None, op_end + len(m_dup.group(0))
    j = op_end
    while j < n and cmd_str[j] in (" ", "\t"):
        j += 1
    if j >= n or cmd_str[j] in (";", "|", "&", "\n", "\r", ")", "}", "<", ">"):
        return -1, j
    return j, j


def _extract_redirection_targets_single(cmd_str: str, aggressive_hash: bool = False) -> List[str]:
    """Estrae i target effettivi dopo > o >> ignorando 2>&1, 1>&2, >&2 e operatori >=, =>, ->."""
    if ">" not in cmd_str:
        return []
    targets: List[str] = []
    in_single, in_double, idx, n = False, False, 0, len(cmd_str)
    while idx < n:
        handled, idx, in_single, in_double = _step_redir_quote_or_hs(
            cmd_str, idx, n, in_single, in_double, aggressive_hash
        )
        if handled:
            continue
        if cmd_str[idx] != ">":
            idx += 1
            continue
        t_start, nxt = _match_redir_op_and_target_start(cmd_str, idx, n)
        if t_start is None:
            idx = nxt
        elif t_start == -1:
            targets.append("__empty_redirect__")
            idx = nxt
        else:
            tok, idx = _read_redir_target_token(
                cmd_str, t_start, n, aggressive_hash=aggressive_hash
            )
            targets.append(tok)
    return targets


def _extract_ps_redirection_targets_single(
    cmd_str: str, aggressive_hash: bool = False
) -> List[str]:
    """Estrae i target di redirezione in modalita PowerShell (#/<#, `\", \"\", \\ letterale)."""
    if ">" not in cmd_str:
        return []
    targets: List[str] = []
    idx, n = 0, len(cmd_str)
    while idx < n:
        if (atom_end := _skip_ps_code_atom(cmd_str, idx, n, aggressive_hash)) is not None:
            idx = atom_end
            continue
        if cmd_str[idx] != ">":
            idx += 1
            continue
        t_start, nxt = _match_redir_op_and_target_start(cmd_str, idx, n)
        if t_start is None:
            idx = nxt
        elif t_start == -1:
            targets.append("__empty_redirect__")
            idx = nxt
        else:
            tok, idx = _read_redir_target_token(
                cmd_str, t_start, n, ps_mode=True, aggressive_hash=aggressive_hash
            )
            targets.append(tok)
    return targets


def _collect_redir_targets_all_modes(text: str, out: List[str], seen: set[str]) -> None:
    aggs = (False, True) if "#" in text else (False,)
    batches = [_extract_ps_redirection_targets_single(text, a) for a in aggs] + [
        _extract_redirection_targets_single(text, a) for a in aggs
    ]
    for batch in batches:
        for tok in batch:
            if tok not in seen:
                seen.add(tok)
                out.append(tok)


def _extract_redirection_targets(cmd_str: str) -> List[str]:
    """Raccoglie i target di redirezione dal comando principale e dai wrapper shell annidati."""
    targets: List[str] = []
    seen: set[str] = set()
    _collect_redir_targets_all_modes(cmd_str, targets, seen)
    for sub in _unwrap_shell_subcommands(cmd_str):
        _collect_redir_targets_all_modes(sub, targets, seen)
    return targets


def _looks_like_path_token(val: str) -> bool:
    """Verifica rapidamente se una stringa ricorda un percorso o nome file di progetto."""
    low = val.replace("\\", "/").strip().lower()
    if not low or (" " in low and not (len(low) > 2 and low[1:3] == ":/")):
        if "/" not in low and "\\" not in val:
            return False
    if "/" in low or "\\" in val:
        return True
    if low.startswith(".staging") or low in _PROTECTED_ROOT_FILENAMES:
        return True
    _, ext = os.path.splitext(low)
    return ext in _PROTECTED_FILE_EXTS


def _seg_is_pytest_invocation(words: List[str], first_idx: int, v0: str) -> bool:
    """Riconosce invocazioni pytest dirette, python -m pytest o --pytest-isolated."""
    if v0 == "pytest":
        return True
    if v0 not in _PY_VERBS_SET:
        return False
    window = words[first_idx + 1 : first_idx + 5]
    if "-m" in words[first_idx + 1 : first_idx + 4] and "pytest" in [
        os.path.basename(w).lower() for w in window
    ]:
        return True
    has_runner = any(
        os.path.basename(w.replace("\\", "/")).lower() == "platform_runner.py" for w in window
    )
    return has_runner and "--pytest-isolated" in words


def _search_flag_skip_step(v0: str, low: str, idx: int, n: int) -> int:
    if low in ("-pattern", "-path", "-literalpath") or (
        v0 in _ONLY_MATCHING_O_VERBS and low in _SKIP_VAL_FLAGS_OUTPUT
    ):
        return 2 if idx + 1 < n else 1
    return 1 if low.startswith(_SKIP_PFX_FLAGS_OUTPUT) else 0


def _parse_flag_eq_or_colon(tok: str, low: str) -> tuple[str, str]:
    for sep in ("=", ":"):
        if sep in low and not (len(low) >= 2 and low[1] == ":" and sep == ":"):
            return low.split(sep, 1)[0], tok.split(sep, 1)[1]
    return low, ""


def _find_git_subcmd_idx(words: List[str], first_idx: int) -> Tuple[str, int]:
    """Individua (subcommand_lower, subcmd_idx) saltando flag globali git (-C/--attr-source)."""
    idx, n = first_idx + 1, len(words)
    while idx < n:
        tok = words[idx]
        if tok in _GIT_LOCAL_VAL_FLAGS:
            idx += 2
        elif tok.startswith("-"):
            idx += 1
        else:
            return tok.lower().rstrip(")}"), idx
    return "", -1


def _is_git_ls_files_o_exempt(
    words: List[str], first_idx: int, idx: int, tok: str, v0: str
) -> bool:
    """Esenta esattamente -o minuscolo solo dopo il sottocomando git ls-files."""
    if tok != "-o" or v0 != "git":
        return False
    git_sub, git_sub_idx = _find_git_subcmd_idx(words, first_idx)
    return git_sub == "ls-files" and git_sub_idx >= 0 and idx > git_sub_idx


def _append_next_output_arg(words: List[str], i: int, n: int, out: List[str]) -> int:
    has_nxt = i + 1 < n and bool(words[i + 1].strip())
    out.append(_strip_wrapping_quotes(words[i + 1]) if has_nxt else "__empty_redirect__")
    return i + (2 if has_nxt else 1)


def _handle_pytest_lower_o(words: List[str], i: int, n: int, out: List[str]) -> int:
    if i + 1 >= n:
        return i + 1
    nxt = _strip_wrapping_quotes(words[i + 1])
    rhs = nxt.split("=", 1)[1] if "=" in nxt else nxt
    if _looks_like_path_token(rhs):
        out.append(rhs)
    return i + 2


def _handle_lower_o_flag(
    tok: str, low: str, i: int, ctx: _OutputScanCtx, out: List[str]
) -> Optional[int]:
    if not ((tok == "-o") if ctx.is_python else (low == "-o")):
        return None
    if ctx.v0 in _ONLY_MATCHING_O_VERBS:
        return i + 1
    if ctx.is_pytest:
        return _handle_pytest_lower_o(ctx.words, i, ctx.n, out)
    return _append_next_output_arg(ctx.words, i, ctx.n, out)


def _handle_lower_o_or_git_ls(
    tok: str, low: str, i: int, ctx: _OutputScanCtx, out: List[str]
) -> Optional[int]:
    if _is_git_ls_files_o_exempt(ctx.words, ctx.first_idx, i, tok, ctx.v0):
        return i + 1
    if ctx.v0 == "sort" and (low == "/o" or low.startswith(("/o:", "/o="))):
        if low == "/o":
            return _append_next_output_arg(ctx.words, i, ctx.n, out)
        out.append(_strip_wrapping_quotes(tok[3:]) or "__empty_redirect__")
        return i + 1
    return _handle_lower_o_flag(tok, low, i, ctx, out)


def _handle_named_output_flag(
    tok: str, low: str, i: int, ctx: _OutputScanCtx, out: List[str]
) -> Optional[int]:
    flag_key, eq_val = _parse_flag_eq_or_colon(tok, low)
    if eq_val and flag_key in _OUTPUT_FLAG_NAMES:
        out.append(_strip_wrapping_quotes(eq_val) or "__empty_redirect__")
        return i + 1
    if low in _OUTPUT_FLAG_NAMES:
        return _append_next_output_arg(ctx.words, i, ctx.n, out)
    return None


def _maybe_append_attached_o(tok: str, low: str, ctx: _OutputScanCtx, out: List[str]) -> None:
    if not (low.startswith("-o") and len(low) > 2):
        return
    if ctx.v0 in _ONLY_MATCHING_O_VERBS or ctx.is_pytest or ctx.is_python:
        return
    if ctx.v0 in ("7z", "7za") or "/" in tok[2:] or "\\" in tok[2:]:
        out.append(_strip_wrapping_quotes(tok[2:]))


def _scan_output_flag_tokens(ctx: _OutputScanCtx) -> List[str]:
    out: List[str] = []
    i = ctx.first_idx + 1
    while 0 <= i < ctx.n:
        tok, low = ctx.words[i], ctx.words[i].lower()
        if (skip_n := _search_flag_skip_step(ctx.v0, low, i, ctx.n)) > 0:
            i += skip_n
            continue
        if (nxt := _handle_named_output_flag(tok, low, i, ctx, out)) is not None:
            i = nxt
            continue
        if (nxt := _handle_lower_o_or_git_ls(tok, low, i, ctx, out)) is not None:
            i = nxt
            continue
        _maybe_append_attached_o(tok, low, ctx, out)
        i += 1
    return out


def _extract_output_flag_targets_segment(seg: str) -> List[str]:
    """Estrae i target dei flag output preservando python -O, git ls-files -o e sort /o/-o."""
    tokens = _tokenize_shell_tokens(seg)
    if not tokens:
        return []
    words = [u for _, u, _ in tokens]
    first_idx = _advance_shell_wrapper_idx(words, 0)
    if first_idx >= len(words):
        return []
    v0 = _norm_exec_verb(words[first_idx])
    if v0 in ("select-string", "sls"):
        return []
    if v0 == "sort":
        return extract_sort_output_targets(words[first_idx:], _strip_wrapping_quotes)
    ctx = _OutputScanCtx(
        words=words,
        n=len(words),
        first_idx=first_idx,
        v0=v0,
        is_pytest=_seg_is_pytest_invocation(words, first_idx, v0),
        is_python=_is_python_verb(v0),
    )
    return _scan_output_flag_tokens(ctx)


def _extract_output_flag_targets(cmd_str: str) -> List[str]:
    """Raccoglie i target dei flag di output da tutti i segmenti e subcomandi wrapper."""
    targets: List[str] = []
    for raw_sub in (
        cmd_str,
        _deobfuscate_ps_backticks(cmd_str),
        *_unwrap_shell_subcommands(cmd_str),
    ):
        for seg in _split_shell_segments(raw_sub):
            targets.extend(_extract_output_flag_targets_segment(seg))
    return targets


__all__ = [
    "_GIT_LOCAL_VAL_FLAGS",
    "_ONLY_MATCHING_O_VERBS",
    "_PYTHON_VERBS",
    "_PY_VERBS_SET",
    "_PY_VER_VERB_RE",
    "_REDIR_DUP_RE",
    "_SKIP_PFX_FLAGS_OUTPUT",
    "_SKIP_VAL_FLAGS_OUTPUT",
    "_OutputScanCtx",
    "_advance_shell_wrapper_idx",
    "_collect_redir_targets_all_modes",
    "_extract_output_flag_targets",
    "_extract_output_flag_targets_segment",
    "_extract_ps_redirection_targets_single",
    "_extract_redirection_targets",
    "_extract_redirection_targets_single",
    "_find_git_subcmd_idx",
    "_handle_lower_o_flag",
    "_handle_lower_o_or_git_ls",
    "_is_git_ls_files_o_exempt",
    "_is_python_verb",
    "_looks_like_path_token",
    "_match_redir_op_and_target_start",
    "_maybe_advance_ps_subexpr",
    "_norm_exec_verb",
    "_parse_flag_eq_or_colon",
    "_read_ps_leading_redir_tok",
    "_read_redir_target_token",
    "_search_flag_skip_step",
    "_seg_is_pytest_invocation",
    "_skip_env_flags",
    "_step_redir_dquote_tok",
    "_step_redir_in_double",
    "_step_redir_in_single",
    "_step_redir_plain_tok",
    "_step_redir_quote_or_hs",
    "_step_redir_quoted_tok",
]
