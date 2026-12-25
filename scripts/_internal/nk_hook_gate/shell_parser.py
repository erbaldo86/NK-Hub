"""Estrazione target redirezione, flag output, archivi e analisi script Temp/scratch/python -m (EX-03)."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any, List, Optional, Tuple

from _internal.nk_hook_gate import _env_flag_takes_value, _is_env_assign_tok, _is_shell_meta_tok, expand_temp_env_vars
from _internal.nk_hook_gate.constants import (
    _ARCHIVE_EXTRACT_RE, _CMD_WORD_WRITE_RE, _CMD_WRITE_INDICATORS, _DYNAMIC_PS_EXEC_RE,
    _ENCODED_CMD_RE, _HUB_ROOT, _OUTPUT_FLAG_NAMES, _PROD_DIR_PREFIXES, _PROTECTED_DIR_CMD_RE,
    _PROTECTED_FILE_EXTS, _PROTECTED_ROOT_FILENAMES,
    _PS_FLAGS_WITH_ARG, _PY_CM_FLAG_RE, _UNSTAGE_CODE_DIR_CMD_RE, _WORKSPACE_ROOT,
    _consume_here_string_raw, _is_cmd_switch_tok, _is_ps_flag_tok, _is_ps_value_flag, _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.path_safety import (
    _canonical_path, _cmd_mentions_nk_proget_online, _cmd_mentions_protected_local_appdata,
    _is_cabina_workspace_root, _is_nk_proget_locale_target, _is_nk_proget_online_target,
    _is_protected_local_appdata_nk_path, _is_safe_redirection_target, _is_safe_temp_marker_path,
    _is_valid_staging_path, _resolve_target_path,
)
from _internal.nk_hook_gate.ro_security_rules import extract_sort_output_targets, is_allowed_py_m_args_unsafe
from _internal.nk_hook_gate.shell_tokenize import (
    _advance_ps_nested_span, _deobfuscate_ps_backticks, _extract_balanced_parens, _has_unquoted_ps_backtick_obfuscation,
    _norm_cmd_verb, _skip_ps_code_atom, _split_shell_segments, _split_top_level_args, _tokenize_shell_tokens,
    _unwrap_shell_subcommands, _unwrap_shell_subcommands_ex,
)

_ONLY_MATCHING_O_VERBS = frozenset(("rg", "ripgrep", "grep", "egrep", "fgrep", "select-string", "sls"))
_RO_SEARCH_ARCHIVE_EXEMPT = frozenset(("select-string", "sls", "rg", "ripgrep", "grep", "egrep", "fgrep", "findstr"))
_SKIP_VAL_FLAGS_OUTPUT = frozenset(("-pattern", "-path", "-literalpath", "-filter", "-include", "-exclude", "-e", "--regexp", "-g", "--glob"))
_SKIP_PFX_FLAGS_OUTPUT = ("-pattern:", "-pattern=", "-path:", "-path=", "-literalpath:", "-literalpath=", "--regexp=", "-e=")
_GIT_LOCAL_VAL_FLAGS = frozenset(("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source"))
_ARCHIVE_VERBS = frozenset(("tar", "expand-archive", "unzip", "7z", "7za", "unpack_archive"))
_PY_VERBS_SET = frozenset(("python", "python3", "py", "pythonw", "pyw", "python3w"))
_PY_VER_VERB_RE = re.compile(r"^python(?:w)?[23](?:\.\d+t?)?w?$")
_INTERPRETER_VERBS = _PY_VERBS_SET | frozenset(("powershell", "pwsh", "cmd"))
_PYTHON_VERBS = _PY_VERBS_SET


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


_SCRIPT_EXTS = frozenset((".py", ".ps1", ".bat", ".cmd", ".vbs", ".js"))
_PY_FLAGS_WITH_ARG = frozenset(("-w", "-x", "--check-hash-based-pycs"))
_CORE_SCRIPT_BASENAMES = frozenset(("win32_2pc_engine.py", "nk_hook_gate.py", "nk_session_bootstrap.py", "ast_guard_validator.py", "nk_session_handoff.py"))
_CABINA_SAFE_CORE_SCRIPTS = frozenset(("cabina.py", "cabina_sweep.py", "cabina_l0.py", "cabina_l0_lint.py"))
_PY_ALLOWED_M_MODULES = frozenset(("pytest", "ruff", "mypy", "json.tool", "py_compile", "venv"))
_PY_M_SPLIT_RE = re.compile(r"^-[bdeiopqrsuvx]*m(.*)$", re.IGNORECASE)
_PS_SCRIPT_PROTECTED_RE = re.compile(r"(?:scripts|\.agents|nk_genome|schemas|tests|src_app|oracle_lock|quality_baseline|patch_notes|commit_train|tensor_sessions|nk\s+proget|appdata[/\\]+local[/\\]+nk_(?:hub|holdout)|%localappdata%|env:localappdata)", re.IGNORECASE)
_REDIR_DUP_RE = re.compile(r"&(?:\d+|-)(?=$|[\s;|&)}])")


def _maybe_advance_ps_subexpr(cmd_str: str, idx: int, n: int, aggressive_hash: bool = False) -> Optional[int]:
    if cmd_str[idx] == "$" and idx + 1 < n and cmd_str[idx + 1] == "(":
        return _advance_ps_nested_span(cmd_str, idx + 1, n, "(", aggressive_hash)
    return None


def _step_redir_in_double(cmd_str: str, idx: int, n: int, aggressive_hash: bool = False) -> tuple[bool, int, bool, bool]:
    ch = cmd_str[idx]
    if (ch == "\\" and idx + 1 < n and cmd_str[idx + 1] in ('"', "\\")) or (ch == "`" and idx + 1 < n):
        return True, idx + 2, False, True
    if (sub_end := _maybe_advance_ps_subexpr(cmd_str, idx, n, aggressive_hash)) is not None:
        return True, sub_end, False, True
    return True, idx + 1, False, ch != '"'


def _step_redir_quote_or_hs(cmd_str: str, idx: int, n: int, in_single: bool, in_double: bool, aggressive_hash: bool = False) -> tuple[bool, int, bool, bool]:
    ch = cmd_str[idx]
    if in_single:
        if ch == "'" and idx + 1 < n and cmd_str[idx + 1] == "'":
            return True, idx + 2, True, False
        return True, idx + 1, ch != "'", False
    if in_double:
        return _step_redir_in_double(cmd_str, idx, n, aggressive_hash)
    if ch == "\\" and idx + 1 < n and cmd_str[idx + 1] in ("'", '"', "\\"):
        return True, idx + 2, False, False
    if ch == "@" and (hs_end := _consume_here_string_raw(cmd_str, idx, n, aggressive_hash)) is not None:
        return True, hs_end, False, False
    if ch in ("'", '"'):
        return True, idx + 1, ch == "'", ch == '"'
    return False, idx, False, False


def _step_redir_dquote_tok(cmd_str: str, j: int, n: int, tok_chars: List[str], ps_mode: bool, aggressive_hash: bool) -> Tuple[int, str]:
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


def _step_redir_quoted_tok(cmd_str: str, j: int, n: int, q_char: str, tok_chars: List[str], ps_mode: bool = False, aggressive_hash: bool = False) -> Tuple[int, str]:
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


def _step_redir_plain_tok(cmd_str: str, j: int, n: int, tok_chars: List[str], aggressive_hash: bool = False) -> Tuple[bool, int, str]:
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


def _read_ps_leading_redir_tok(cmd_str: str, j: int, n: int, aggressive_hash: bool) -> Optional[Tuple[str, int]]:
    ch = cmd_str[j]
    if ch in ("'", '"'):
        tok_chars: List[str] = []
        q_char, k = ch, j + 1
        while k < n and q_char:
            k, q_char = _step_redir_quoted_tok(cmd_str, k, n, q_char, tok_chars, True, aggressive_hash)
        return ("".join(tok_chars).strip() or "__empty_redirect__"), k
    if (sub_end := _maybe_advance_ps_subexpr(cmd_str, j, n, aggressive_hash)) is not None:
        return cmd_str[j:sub_end], sub_end
    if ch == "(":
        return "__empty_redirect__", _advance_ps_nested_span(cmd_str, j, n, "(", aggressive_hash)
    if ch == "@" and j + 1 < n and cmd_str[j + 1] == "(":
        return "__empty_redirect__", _advance_ps_nested_span(cmd_str, j + 1, n, "(", aggressive_hash)
    return None


def _read_redir_target_token(cmd_str: str, j: int, n: int, *, ps_mode: bool = False, aggressive_hash: bool = False) -> Tuple[str, int]:
    if ps_mode and j < n and (lead := _read_ps_leading_redir_tok(cmd_str, j, n, aggressive_hash)) is not None:
        return lead
    tok_chars: List[str] = []
    q_char = ""
    while j < n:
        if q_char:
            j, q_char = _step_redir_quoted_tok(cmd_str, j, n, q_char, tok_chars, ps_mode, aggressive_hash)
            continue
        stop, j, q_char = _step_redir_plain_tok(cmd_str, j, n, tok_chars, aggressive_hash)
        if stop:
            break
    return ("".join(tok_chars).strip() or "__empty_redirect__"), j


def _match_redir_op_and_target_start(cmd_str: str, idx: int, n: int) -> Tuple[Optional[int], int]:
    if (cmd_str[idx - 1] if idx > 0 else "") in ("-", "="):
        return None, idx + 1
    op_end = idx + 2 if (idx + 1 < n and cmd_str[idx + 1] == ">") else idx + 1
    if op_end < n and cmd_str[op_end] == "=":
        return None, op_end + 1
    if op_end == idx + 1 and op_end < n and cmd_str[op_end] == "&":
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
        handled, idx, in_single, in_double = _step_redir_quote_or_hs(cmd_str, idx, n, in_single, in_double, aggressive_hash)
        if handled:
            continue
        if cmd_str[idx] == ">":
            t_start, nxt = _match_redir_op_and_target_start(cmd_str, idx, n)
            if t_start is None:
                idx = nxt
                continue
            if t_start == -1:
                targets.append("__empty_redirect__")
                idx = nxt
                continue
            tok, idx = _read_redir_target_token(cmd_str, t_start, n, aggressive_hash=aggressive_hash)
            targets.append(tok)
            continue
        idx += 1
    return targets


def _extract_ps_redirection_targets_single(cmd_str: str, aggressive_hash: bool = False) -> List[str]:
    """Estrae i target di redirezione con semantica PowerShell (commenti #/<#, `\", \"\", \\ letterale)."""
    if ">" not in cmd_str:
        return []
    targets: List[str] = []
    idx, n = 0, len(cmd_str)
    while idx < n:
        if (atom_end := _skip_ps_code_atom(cmd_str, idx, n, aggressive_hash)) is not None:
            idx = atom_end
            continue
        if cmd_str[idx] == ">":
            t_start, nxt = _match_redir_op_and_target_start(cmd_str, idx, n)
            if t_start is None:
                idx = nxt
                continue
            if t_start == -1:
                targets.append("__empty_redirect__")
                idx = nxt
                continue
            tok, idx = _read_redir_target_token(cmd_str, t_start, n, ps_mode=True, aggressive_hash=aggressive_hash)
            targets.append(tok)
            continue
        idx += 1
    return targets


def _collect_redir_targets_all_modes(text: str, out: List[str], seen: set[str]) -> None:
    aggs = (False, True) if "#" in text else (False,)
    batches = [_extract_ps_redirection_targets_single(text, a) for a in aggs] + [_extract_redirection_targets_single(text, a) for a in aggs]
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
    """Riconosce invocazioni pytest dirette, python -m pytest o platform_runner.py --pytest-isolated."""
    if v0 == "pytest":
        return True
    if v0 in _PY_VERBS_SET:
        if "-m" in words[first_idx + 1 : first_idx + 4] and "pytest" in [os.path.basename(w).lower() for w in words[first_idx + 1 : first_idx + 5]]:
            return True
        if any(os.path.basename(w.replace("\\", "/")).lower() == "platform_runner.py" for w in words[first_idx + 1 : first_idx + 5]) and "--pytest-isolated" in words:
            return True
    return False


def _search_flag_skip_step(v0: str, low: str, idx: int, n: int) -> int:
    if low in ("-pattern", "-path", "-literalpath") or (v0 in _ONLY_MATCHING_O_VERBS and low in _SKIP_VAL_FLAGS_OUTPUT):
        return 2 if idx + 1 < n else 1
    return 1 if low.startswith(_SKIP_PFX_FLAGS_OUTPUT) else 0


def _parse_flag_eq_or_colon(tok: str, low: str) -> tuple[str, str]:
    for sep in ("=", ":"):
        if sep in low and not (len(low) >= 2 and low[1] == ":" and sep == ":"):
            return low.split(sep, 1)[0], tok.split(sep, 1)[1]
    return low, ""


def _find_git_subcmd_idx(words: List[str], first_idx: int) -> Tuple[str, int]:
    """Individua (subcommand_lower, subcmd_idx) saltando i flag globali git incluso -C e --attr-source."""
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


def _is_git_ls_files_o_exempt(words: List[str], first_idx: int, idx: int, tok: str, v0: str) -> bool:
    """Esenta esattamente -o minuscolo solo dopo il sottocomando git ls-files."""
    if tok != "-o" or v0 != "git":
        return False
    git_sub, git_sub_idx = _find_git_subcmd_idx(words, first_idx)
    return git_sub == "ls-files" and git_sub_idx >= 0 and idx > git_sub_idx


def _handle_lower_o_flag(tok: str, low: str, words: List[str], i: int, n: int, v0: str, is_pytest: bool, is_python: bool, out: List[str]) -> Optional[int]:
    if not ((tok == "-o") if is_python else (low == "-o")):
        return None
    if v0 in _ONLY_MATCHING_O_VERBS:
        return i + 1
    if is_pytest:
        if i + 1 < n:
            nxt = _strip_wrapping_quotes(words[i + 1])
            rhs = nxt.split("=", 1)[1] if "=" in nxt else nxt
            if _looks_like_path_token(rhs):
                out.append(rhs)
            return i + 2
        return i + 1
    out.append(_strip_wrapping_quotes(words[i + 1]) if (i + 1 < n and words[i + 1].strip()) else "__empty_redirect__")
    return i + (2 if (i + 1 < n and words[i + 1].strip()) else 1)


def _handle_lower_o_or_git_ls(
    tok: str, low: str, words: List[str], i: int, n: int, v0: str,
    is_pytest: bool, is_python: bool, out: List[str], first_idx: int,
) -> Optional[int]:
    if _is_git_ls_files_o_exempt(words, first_idx, i, tok, v0):
        return i + 1
    if v0 == "sort" and (low == "/o" or low.startswith(("/o:", "/o="))):
        if low == "/o":
            out.append(_strip_wrapping_quotes(words[i + 1]) if (i + 1 < n and words[i + 1].strip()) else "__empty_redirect__")
            return i + (2 if (i + 1 < n and words[i + 1].strip()) else 1)
        out.append(_strip_wrapping_quotes(tok[3:]) or "__empty_redirect__")
        return i + 1
    return _handle_lower_o_flag(tok, low, words, i, n, v0, is_pytest, is_python, out)


def _extract_output_flag_targets_segment(seg: str) -> List[str]:
    """Estrae i target passati ai flag output preservando python -O, git ls-files -o e sort /o/-o/--out*."""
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
    is_python, is_pytest = _is_python_verb(v0), _seg_is_pytest_invocation(words, first_idx, v0)
    out: List[str] = []
    i, n = first_idx + 1, len(words)
    while 0 <= i < n:
        tok, low = words[i], words[i].lower()
        if (skip_n := _search_flag_skip_step(v0, low, i, n)) > 0:
            i += skip_n
            continue
        flag_key, eq_val = _parse_flag_eq_or_colon(tok, low)
        if eq_val and flag_key in _OUTPUT_FLAG_NAMES:
            out.append(_strip_wrapping_quotes(eq_val) or "__empty_redirect__")
            i += 1
            continue
        if low in _OUTPUT_FLAG_NAMES:
            has_nxt = i + 1 < n and bool(words[i + 1].strip())
            out.append(_strip_wrapping_quotes(words[i + 1]) if has_nxt else "__empty_redirect__")
            i += 2 if has_nxt else 1
            continue
        if (nxt_i := _handle_lower_o_or_git_ls(tok, low, words, i, n, v0, is_pytest, is_python, out, first_idx)) is not None:
            i = nxt_i
            continue
        if low.startswith("-o") and len(low) > 2 and v0 not in _ONLY_MATCHING_O_VERBS and not is_pytest and not is_python and (v0 in ("7z", "7za") or "/" in tok[2:] or "\\" in tok[2:]):
            out.append(_strip_wrapping_quotes(tok[2:]))
        i += 1
    return out


def _extract_output_flag_targets(cmd_str: str) -> List[str]:
    """Raccoglie i target dei flag di output da tutti i segmenti e subcomandi wrapper."""
    targets: List[str] = []
    for raw_sub in (cmd_str, _deobfuscate_ps_backticks(cmd_str), *_unwrap_shell_subcommands(cmd_str)):
        for seg in _split_shell_segments(raw_sub):
            targets.extend(_extract_output_flag_targets_segment(seg))
    return targets


def _extract_unpack_archive_calls(seg: str) -> List[str]:
    targets: List[str] = []
    for m in re.finditer(r"\bunpack_archive\s*\(", seg, re.IGNORECASE):
        bal = _extract_balanced_parens(seg, m.end() - 1)
        if bal is not None:
            p_args = _split_top_level_args(bal[0].strip())
            dest = ""
            for idx_a, a in enumerate(p_args):
                if re.match(r"^extract_dir\s*=", a, re.IGNORECASE):
                    dest = _strip_wrapping_quotes(a.split("=", 1)[1])
                    break
                if idx_a == 1 and "=" not in a:
                    dest = _strip_wrapping_quotes(a)
            targets.append(dest or ".")
    return targets


def _extract_archive_targets_segment(seg: str) -> List[str]:
    """Estrae la directory destinazione per comandi di estrazione archivio (escludendo RO search)."""
    if not _ARCHIVE_EXTRACT_RE.search(seg):
        return []
    tokens = _tokenize_shell_tokens(seg)
    if tokens is None:
        return ["."]
    if not tokens:
        return []
    words = [u for _, u, _ in tokens]
    first_idx = _advance_shell_wrapper_idx(words, 0)
    if first_idx >= len(words):
        return []
    v0 = _norm_exec_verb(words[first_idx])
    if v0 in _RO_SEARCH_ARCHIVE_EXEMPT:
        return []
    if "unpack_archive(" in seg.lower():
        if unpack_targets := _extract_unpack_archive_calls(seg):
            return unpack_targets
    if v0 not in _ARCHIVE_VERBS:
        return []
    targets: List[str] = []
    i, n, pos_args = first_idx + 1, len(words), []
    while i < n:
        w, wl = words[i], words[i].lower()
        if wl in ("-c", "--directory", "-d", "-destinationpath", "-destination"):
            if i + 1 < n:
                targets.append(_strip_wrapping_quotes(words[i + 1]) or ".")
                i += 2
                continue
        if wl.startswith(("--directory=", "-destinationpath:", "-destinationpath=", "-destination:", "-destination=")):
            val = w.split("=", 1)[1] if "=" in w else w.split(":", 1)[1]
            targets.append(_strip_wrapping_quotes(val) or ".")
            i += 1
            continue
        if len(wl) > 2 and (wl.startswith("-c") or wl.startswith("-d") or wl.startswith("-o")):
            if (v0 in ("7z", "7za") and wl.startswith("-o")) or (v0 == "tar" and wl.startswith("-c") and not wl.startswith("--")) or (v0 == "unzip" and wl.startswith("-d")):
                targets.append(_strip_wrapping_quotes(w[2:]) or ".")
                i += 1
                continue
        if v0 in ("7z", "7za") and wl == "-o" and i + 1 < n:
            targets.append(_strip_wrapping_quotes(words[i + 1]) or ".")
            i += 2
            continue
        if not wl.startswith("-"):
            pos_args.append(_strip_wrapping_quotes(w))
        i += 1
    if v0 == "expand-archive" and not targets and len(pos_args) >= 2:
        targets.append(pos_args[1] or ".")
    if not targets:
        targets.append(".")
    return targets


def _extract_archive_targets(cmd_str: str) -> List[str]:
    """Raccoglie tutti i target di estrazione archivio nel comando e nei wrapper."""
    targets: List[str] = []
    for raw_sub in (cmd_str, _deobfuscate_ps_backticks(cmd_str), *_unwrap_shell_subcommands(cmd_str)):
        for seg in _split_shell_segments(raw_sub):
            targets.extend(_extract_archive_targets_segment(seg))
    return targets


def _is_abs_temp_dir_path(expanded: str) -> bool:
    """True se expanded e un path assoluto sotto TEMP/TMP/TMPDIR di sistema."""
    try:
        cand = Path(expanded)
        if not cand.is_absolute():
            return False
        temp_roots = [tempfile.gettempdir()] + [ev for k in ("TEMP", "TMP", "TMPDIR") if (ev := os.environ.get(k, "").strip())]
        cand_c = _canonical_path(cand)
        return any((tc := _canonical_path(tr)) == cand_c or tc in cand_c.parents for tr in temp_roots)
    except Exception:
        return False


def _is_safe_rel_script_dir(low: str) -> bool:
    for safe_dir in ("scratch/", "nk_diagnostics/"):
        if low.startswith((safe_dir, f"./{safe_dir}")) or f"/{safe_dir}" in low:
            if not any(bad in low.split(safe_dir, 1)[0] for bad in _PROD_DIR_PREFIXES):
                return True
    return False


def _is_temp_or_scratch_script_token(tok: str) -> bool:
    """Verifica se un argomento punta a uno script in Temp/scratch/nk_diagnostics fuori da .staging/."""
    if not (cleaned := _strip_wrapping_quotes(tok).strip()):
        return False
    expanded = expand_temp_env_vars(cleaned)
    low, raw_low = expanded.replace("\\", "/").lower(), cleaned.replace("\\", "/").lower()
    if ".staging/" in low and not any(bad in low.split(".staging/", 1)[0] for bad in _PROD_DIR_PREFIXES):
        return False
    return _is_safe_temp_marker_path(raw_low) or _is_safe_temp_marker_path(low) or _is_safe_rel_script_dir(low) or _is_abs_temp_dir_path(expanded)


def _is_online_or_unstaged_external_arg(val: str, low: str, project_root: Path) -> Optional[bool]:
    """Valuta un argomento verso NK Proget/Online, EX-06 o Locale; True=blocca, False=consenti."""
    cand = _resolve_target_path(val, project_root)
    if _cmd_mentions_nk_proget_online(low) or _is_nk_proget_online_target(cand) or _cmd_mentions_protected_local_appdata(low) or _is_protected_local_appdata_nk_path(cand):
        return True
    if ".staging/" in low and _is_valid_staging_path(cand, project_root):
        return False
    return True if _is_nk_proget_locale_target(cand) else None


def _arg_targets_protected_outside_staging(raw_arg: str, project_root: Path) -> bool:
    """Verifica se un argomento di script Temp punta a dir o file protetti fuori da .staging/."""
    if not (val := _strip_wrapping_quotes(raw_arg)):
        return False
    if "=" in val and not (len(val) > 2 and val[1] == ":"):
        val = _strip_wrapping_quotes(val.split("=", 1)[1])
    low = val.replace("\\", "/").lower()
    if not low or low.startswith("-"):
        return False
    if (ext_dec := _is_online_or_unstaged_external_arg(val, low, project_root)) is not None:
        return ext_dec
    if _is_safe_temp_marker_path(low):
        return False
    if _PROTECTED_DIR_CMD_RE.search(f" {low} ") or _UNSTAGE_CODE_DIR_CMD_RE.search(f" {low} ") or "nk_tracking" in low or "oracle_lock.json" in low:
        return True
    base = os.path.basename(low.rstrip("/"))
    return True if base in _PROTECTED_ROOT_FILENAMES else (os.path.splitext(base)[1] in _PROTECTED_FILE_EXTS and not _is_safe_redirection_target(val, project_root))


def _find_py_script_idx(words: List[str], i: int, n: int) -> Optional[int]:
    while i < n:
        wl = words[i].lower()
        if _PY_CM_FLAG_RE.match(wl):
            return None
        if wl in _PY_FLAGS_WITH_ARG:
            i += 2
        elif wl.startswith("-"):
            i += 1
        else:
            return i
    return None


def _is_ps_file_flag_name(flag_low: str) -> bool:
    return len(flag_low) >= 2 and flag_low[0] in ("-", "/") and "-file".startswith("-" + flag_low[1:])


def _extract_ps_inline_file_tok(word: str) -> Optional[str]:
    wl = word.lower()
    for sep in (":", "="):
        if sep in wl:
            head = wl.split(sep, 1)[0]
            if _is_ps_file_flag_name(head):
                return word.split(sep, 1)[1]
    return None


def _script_tok_at(words: List[str], s_idx: int, v0: str) -> str:
    tok = words[s_idx]
    if v0 in ("powershell", "pwsh") and (inline_f := _extract_ps_inline_file_tok(tok)) is not None:
        return inline_f
    return tok


def _is_ps_cmd_or_enc_flag(wl: str) -> bool:
    return wl in ("-c", "-command", "-encodedcommand", "-enc", "-ec") or wl.startswith(("-c:", "-command:", "/c:", "/command:"))


def _find_ps_script_idx(words: List[str], i: int, n: int) -> Optional[int]:
    while i < n:
        wl = words[i].lower()
        if wl == "-" or _is_ps_cmd_or_enc_flag(wl):
            return None
        if _extract_ps_inline_file_tok(words[i]) is not None:
            return i
        if _is_ps_file_flag_name(wl):
            return i + 1 if i + 1 < n else None
        if _is_ps_value_flag(wl):
            i += 2
        elif _is_ps_flag_tok(wl):
            i += 1
        else:
            return i
    return None


def _find_cmd_script_idx(words: List[str], i: int, n: int) -> Optional[int]:
    while i < n:
        if _is_cmd_switch_tok(words[i].lower()):
            i += 1
        else:
            return i
    return None


def _find_invoked_script_index(words: List[str], first_idx: int, v0: str) -> Optional[int]:
    """Individua l'indice dello script invocato dall'interprete ignorando i soli flag dell'interprete."""
    i, n = first_idx + 1, len(words)
    if _is_python_verb(v0):
        return _find_py_script_idx(words, i, n)
    if v0 in ("powershell", "pwsh"):
        return _find_ps_script_idx(words, i, n)
    return _find_cmd_script_idx(words, i, n) if v0 == "cmd" else None


def _extract_python_m_target(words: List[str], first_idx: int) -> Optional[tuple[str, int]]:
    """Estrae (module_name, next_arg_idx) per invocazioni `python -m <mod>` (incluso -Bm)."""
    i, n = first_idx + 1, len(words)
    while i < n:
        wl = words[i].lower()
        if m_m := _PY_M_SPLIT_RE.match(wl):
            tail = m_m.group(1)
            if tail:
                return tail.lower(), i + 1
            return (words[i + 1].lower(), i + 2) if i + 1 < n else ("", n)
        if wl in _PY_FLAGS_WITH_ARG:
            i += 2
        elif wl.startswith("-"):
            i += 1
        else:
            return None
    return None


def _is_python_m_targeting_protected(words: List[str], first_idx: int, project_root: Path) -> bool:
    """Consente `python -m` solo per _PY_ALLOWED_M_MODULES senza flag/output protetti (D11)."""
    if (m_hit := _extract_python_m_target(words, first_idx)) is None:
        return False
    mod_name, arg_start = m_hit
    return mod_name not in _PY_ALLOWED_M_MODULES or is_allowed_py_m_args_unsafe(mod_name, words[arg_start:], lambda w: _arg_targets_protected_outside_staging(w, project_root))


def _is_cabina_core_script_tok(tok: str, project_root: Path) -> bool:
    cand = _resolve_target_path(expand_temp_env_vars(_strip_wrapping_quotes(tok).strip()), project_root)
    return cand.parent == _canonical_path(project_root) and cand.name.lower() in _CABINA_SAFE_CORE_SCRIPTS


def _is_cabina_unsafe_interpreter_seg(words: List[str], first_idx: int, v0: str, project_root: Path) -> bool:
    if not _is_cabina_workspace_root(project_root):
        return False
    if _is_python_verb(v0) and _extract_python_m_target(words, first_idx) is not None:
        return True
    s_idx = _find_invoked_script_index(words, first_idx, v0)
    if s_idx is None or s_idx >= len(words):
        return False
    return not (_is_python_verb(v0) and _is_cabina_core_script_tok(words[s_idx], project_root))


def _inspect_temp_shell_script_content(cleaned_tok: str, project_root: Path) -> bool:
    """Ispeziona il contenuto di script .ps1/.bat/.cmd in Temp/scratch in fail-closed se protetti (EX-03)."""
    from _internal.nk_hook_gate.shell_write_detector import _has_inline_governance_env_tampering
    try:
        cand = _resolve_target_path(expand_temp_env_vars(_strip_wrapping_quotes(cleaned_tok)), project_root)
        if _is_valid_staging_path(cand, project_root) or (not cand.exists() and not cand.is_symlink()):
            return False
        if not cand.is_file() or cand.stat().st_size > 524_288:
            return True
        text = cand.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    low = text.replace("\\", "/").lower()
    if _ENCODED_CMD_RE.search(text) or _DYNAMIC_PS_EXEC_RE.search(text) or _has_inline_governance_env_tampering(text):
        return True
    has_mut = any(ind in low for ind in _CMD_WRITE_INDICATORS) or bool(_CMD_WORD_WRITE_RE.search(low)) or ">" in text
    return bool(has_mut and _PS_SCRIPT_PROTECTED_RE.search(low))


def _is_temp_script_body_unsafe(v0: str, cleaned_tok: str, tok_low: str, project_root: Path, inspect_py_fn: Any, conv_id: str = "", *, is_leaf: bool = False) -> bool:
    if "/nk_sandbox_" not in tok_low and ("/scripts/" in tok_low or os.path.basename(tok_low) in _CORE_SCRIPT_BASENAMES or (_HUB_ROOT / "scripts" / os.path.basename(tok_low)).is_file()):
        return True
    if _is_python_verb(v0):
        return (inspect_py_fn(cleaned_tok, project_root, conv_id=conv_id, is_leaf=is_leaf) if conv_id else inspect_py_fn(cleaned_tok, project_root, is_leaf=is_leaf)) is not None
    return os.path.splitext(tok_low)[1] in (".ps1", ".bat", ".cmd") and _inspect_temp_shell_script_content(cleaned_tok, project_root)


def _resolve_interpreter_seg(seg: str) -> Optional[Tuple[List[str], int, str]]:
    tokens = _tokenize_shell_tokens(seg)
    if not tokens or len(tokens) < 2:
        return None
    words = [u for _, u, _ in tokens]
    first_idx = _advance_shell_wrapper_idx(words, 0)
    if first_idx >= len(words):
        return None
    v0 = _norm_exec_verb(words[first_idx])
    if v0 == ".":
        return (words, first_idx, "powershell")
    return (words, first_idx, v0) if (v0 in _INTERPRETER_VERBS or _is_python_verb(v0)) else None


def _is_seg_unsafe_script_or_m(words: List[str], first_idx: int, v0: str, project_root: Path) -> bool:
    if _is_cabina_unsafe_interpreter_seg(words, first_idx, v0, project_root):
        return True
    return _is_python_verb(v0) and _is_python_m_targeting_protected(words, first_idx, project_root)


def _resolve_temp_script_tok(words: List[str], script_idx: Optional[int], v0: str) -> Optional[str]:
    if script_idx is None or script_idx >= len(words):
        return None
    raw_tok = _script_tok_at(words, script_idx, v0)
    return raw_tok if _is_temp_or_scratch_script_token(raw_tok) else None


def _seg_has_unstaged_temp_script(seg: str, project_root: Path, inspect_py_fn: Any, conv_id: str = "", *, is_leaf: bool = False) -> bool:
    if (resolved := _resolve_interpreter_seg(seg)) is None:
        return False
    words, first_idx, v0 = resolved
    if _is_seg_unsafe_script_or_m(words, first_idx, v0, project_root):
        return True
    script_idx = _find_invoked_script_index(words, first_idx, v0)
    if (raw_script_tok := _resolve_temp_script_tok(words, script_idx, v0)) is None:
        return False
    cleaned_tok = expand_temp_env_vars(_strip_wrapping_quotes(raw_script_tok).strip())
    tok_low = cleaned_tok.replace("\\", "/").lower()
    if _is_temp_script_body_unsafe(v0, cleaned_tok, tok_low, project_root, inspect_py_fn, conv_id=conv_id, is_leaf=is_leaf):
        return True
    ext = os.path.splitext(tok_low)[1]
    if not _is_python_verb(v0) and ext and ext not in _SCRIPT_EXTS:
        return False
    return any(_arg_targets_protected_outside_staging(words[idx_w], project_root) for idx_w in range(first_idx + 1, len(words)) if idx_w != script_idx)


def _has_unstaged_temp_script_targeting_protected(cmd_str: str, project_root: Path = _WORKSPACE_ROOT, *, conv_id: str = "", is_leaf: bool = False) -> bool:
    """Rileva script Temp/scratch (Python, PS1, python -m) che mutano percorsi protetti (EX-03)."""
    if not cmd_str:
        return False
    from _internal.nk_hook_gate.ast_inline_guard import inspect_script_file_ast

    seen_segs: set[str] = set()
    for raw_sub in dict.fromkeys((cmd_str, _deobfuscate_ps_backticks(cmd_str), *_unwrap_shell_subcommands(cmd_str))):
        for seg in _split_shell_segments(raw_sub):
            if seg not in seen_segs:
                seen_segs.add(seg)
                if _seg_has_unstaged_temp_script(seg, project_root, inspect_script_file_ast, conv_id=conv_id, is_leaf=is_leaf):
                    return True
    return False


__all__ = [
    "_ARCHIVE_VERBS",
    "_ONLY_MATCHING_O_VERBS", "_PS_FLAGS_WITH_ARG",
    "_arg_targets_protected_outside_staging", "_deobfuscate_ps_backticks", "_extract_archive_targets",
    "_extract_archive_targets_segment", "_extract_balanced_parens", "_extract_output_flag_targets",
    "_extract_output_flag_targets_segment", "_extract_redirection_targets", "_extract_redirection_targets_single",
    "_find_invoked_script_index", "_has_unquoted_ps_backtick_obfuscation",
    "_has_unstaged_temp_script_targeting_protected", "_is_temp_or_scratch_script_token",
    "_looks_like_path_token", "_norm_cmd_verb", "_split_shell_segments", "_split_top_level_args",
    "_tokenize_shell_tokens", "_unwrap_shell_subcommands", "_unwrap_shell_subcommands_ex",
]
