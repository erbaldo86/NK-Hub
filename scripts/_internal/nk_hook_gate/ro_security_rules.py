# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib bottom-of-DAG read-only shell/git/sort/CSRF/env bypass detection rules.
"""Regole pure-stdlib bottom-of-DAG per bypass RO shell/git/sort/CSRF/env (Round 2 /validate)."""

from __future__ import annotations

import re
from typing import Any, List, Optional, Sequence, Tuple

_EXEC_ENV_NAMES = (
    r"GIT_CONFIG_PARAMETERS|GIT_CONFIG_COUNT|GIT_CONFIG_KEY_\d+|GIT_CONFIG_VALUE_\d+"
    r"|GIT_CONFIG_GLOBAL|GIT_CONFIG_SYSTEM|GIT_CONFIG|GIT_EXTERNAL_DIFF|GIT_PAGER"
    r"|GIT_SSH|GIT_SSH_COMMAND|GIT_ASKPASS|SSH_ASKPASS|GIT_EXEC_PATH|GIT_TEMPLATE_DIR"
    r"|GIT_EDITOR|GIT_SEQUENCE_EDITOR|RIPGREP_CONFIG_PATH"
)
_EXEC_ENV_ASSIGN_RE = re.compile(
    rf"(?:^|[\s;|&({{\"'])(?:\$\{{?env:)?(?:{_EXEC_ENV_NAMES})\}}?\s*=",
    re.IGNORECASE,
)
_EXEC_ENV_CMD_RE = re.compile(
    rf"(?:\b(?:export|set(?![-])(?:\s+/[ap])?|setx(?:\.exe)?|(?:Set|New)-Item(?:Property)?|si|ni|sp)\b[^\n\r;|&]*\b(?:{_EXEC_ENV_NAMES})\b"
    rf"|\bSetEnvironmentVariable(?:\s*\.\s*Invoke)?\s*\([^\n\r;]*(?:{_EXEC_ENV_NAMES}))",
    re.IGNORECASE,
)
_REDIR_OP_RE = re.compile(r"^(?:\d+|&|\*)?>>?$")
_REDIR_PREFIX_RE = re.compile(r"^(?:\d+|&|\*)?>>?(.+)$")
_GET_ENV_VAR_CALL_RE = re.compile(
    r"\bGetEnvironmentVariable(?:\s*\.\s*Invoke)?\s*\(", re.IGNORECASE
)
_EXPAND_ENV_VAR_CALL_RE = re.compile(
    r"\bExpandEnvironmentVariables(?:\s*\.\s*Invoke)?\s*\(", re.IGNORECASE
)
_SET_ENV_VAR_CALL_RE = re.compile(
    r"\bSetEnvironmentVariable(?:\s*\.\s*Invoke)?\s*\(", re.IGNORECASE
)
_STATIC_QUOTED_ARG_RE = re.compile(r"^\s*(?:'([^']*)'|\"([^\"$`]*)\")\s*$")
_STATIC_FIRST_ARG_RE = re.compile(r"^\s*(?:'([^']*)'|\"([^\"$`]*)\")\s*(?:,|\))")
_ENV_WILDCARD_RE = re.compile(r"\benv:[^\s;|&\"']*[*?\[]", re.IGNORECASE)
_ENV_ANTIGRAVITY_ITEM_RE = re.compile(
    r"\b(?:get-item|gi|get-content|gc|cat|type|dir|ls|gci|get-childitem)\b[^\n\r;|&]*\benv:(?:antigravity|\*|[^\s;|&\"']*[*?\[])",
    re.IGNORECASE,
)
_ENV_ANTIGRAVITY_READ_RE = re.compile(
    r"\benv:antigravity_(?!ls_address\b)[a-z0-9_*?\[]+", re.IGNORECASE
)
_LS_ADDR_PAT = r"ANTIGRAVITY_LS_ADDRESS"
_LS_ADDR_WILD_PAT = r"(?:ANTIGRAVITY_LS[A-Z0-9_]*[*?\[]|ANTIGRAVITY_[*?\[]|[*?\[]LS_ADDRESS|\*LS\*)"
_LS_ADDR_ENV_PROV = r"(?:(?<!\$)(?<!\$\{)\bEnv:|(?:Microsoft\.PowerShell\.Core[\\/])?Environment::)"
_LS_ADDR_PS_MUT = (
    r"(?:(?:Set|New|Clear|Remove|Copy|Move|Rename)-Item(?:Property)?|(?:Set|Add|Clear)-Content|Out-File"
    r"|si|ni|ri|cli|cpi|mi|sc|ac|clc|rni|sp|rp|clp|cpp|mp|rnp|cp|copy|mv|move|ren|rename|del|rm|erase|rd)"
)
_LS_ADDR_TAMPER_EXT_RE = re.compile(
    rf"(?:\$\{{?env:{_LS_ADDR_PAT}\}}?\s*=|(?:^|[\s;|&({{\"']){_LS_ADDR_PAT}=\S*"
    rf"|\b(?:set(?![-])(?:\s+/[ap])?|export)\b[^\n\r;|&]*?(?:^|[\s\"']){_LS_ADDR_PAT}\s*="
    rf"|\b{_LS_ADDR_PS_MUT}\b(?=[^\n\r;|&}}]*\b(?:{_LS_ADDR_PAT}|{_LS_ADDR_WILD_PAT})\b)(?=[^\n\r;|&}}]*{_LS_ADDR_ENV_PROV})"
    rf"|\b{_LS_ADDR_PS_MUT}\b[^\n\r;|&}}]*\benv:(?:{_LS_ADDR_PAT}|{_LS_ADDR_WILD_PAT}|\*)"
    rf"|\bsetx(?:\.exe)?\b[^\n\r;|&]*\b{_LS_ADDR_PAT}\b"
    rf"|\bunset\b[^\n\r;|&]*\b{_LS_ADDR_PAT}\b"
    rf"|\benv(?:\.exe)?\b[^\n\r;|&]*(?:-u|--unset)(?:\s+|=)[^\n\r;|&]*\b{_LS_ADDR_PAT}\b)",
    re.IGNORECASE,
)
_RO_EXT_GIT_TAG_ALLOWED_FLAGS = frozenset(
    (
        "-l",
        "--list",
        "-n",
        "--sort",
        "--format",
        "--merged",
        "--no-merged",
        "--contains",
        "--no-contains",
        "--points-at",
        "--color",
        "--no-color",
        "--ignore-case",
        "-i",
        "--column",
        "--no-column",
        "-q",
        "--quiet",
    )
)
_SORT_SHORT_O_RE = re.compile(r"^-[a-zA-Z]*o(.*)$")


def _step_paren_in_quote(text: str, idx: int, in_q: str) -> Tuple[int, str]:
    """Avanza di un passo dentro una stringa quotata gestendo escape PowerShell '' e backtick."""
    ch, n = text[idx], len(text)
    if in_q == "'" and ch == "'" and idx + 1 < n and text[idx + 1] == "'":
        return idx + 2, in_q
    if in_q == '"' and ch == "`" and idx + 1 < n:
        return idx + 2, in_q
    return idx + 1, ("" if ch == in_q else in_q)


def _extract_paren_body(text: str, open_idx: int) -> str:
    depth, in_q, idx, n = 1, "", open_idx + 1, len(text)
    while idx < n:
        ch = text[idx]
        if in_q:
            idx, in_q = _step_paren_in_quote(text, idx, in_q)
            continue
        if ch in ("'", '"'):
            in_q = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1 : idx]
        idx += 1
    return text[open_idx + 1 :]


def _is_safe_static_env_call_arg(body: str, *, allow_comma_target: bool = False) -> bool:
    if allow_comma_target:
        first = body.split(",", 1)[0]
    else:
        first = body
    m = _STATIC_QUOTED_ARG_RE.match(first)
    if not m:
        return False
    val = (m.group(1) if m.group(1) is not None else m.group(2) or "").lower()
    return "csrf" not in val and "antigravity_csrf" not in val


def _is_safe_static_set_env_first_arg(body: str) -> bool:
    m = _STATIC_FIRST_ARG_RE.match(body + ")")
    if not m:
        return False
    val = (m.group(1) if m.group(1) is not None else m.group(2) or "").upper()
    return val not in ("ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN")


def has_dangerous_exec_env_override(text: str) -> bool:
    """True se il comando imposta env var git/ripgrep pericolose (es. GIT_EXTERNAL_DIFF,
    RIPGREP_CONFIG_PATH).
    """
    if not text:
        return False
    return bool(_EXEC_ENV_ASSIGN_RE.search(text) or _EXEC_ENV_CMD_RE.search(text))


def strip_shell_redir_tokens(words: List[str]) -> List[str]:
    """
    Rimuove operatori di redirezione (>, >>, 1>, 2>, &>, *> e target) prima del check env-dump.
    """
    out: List[str] = []
    i, n = 0, len(words)
    while i < n:
        tok = words[i]
        if _REDIR_OP_RE.fullmatch(tok):
            i += 2
            continue
        if _REDIR_PREFIX_RE.fullmatch(tok) and ">" in tok and not tok.startswith(("http", "ftp")):
            i += 1
            continue
        out.append(tok)
        i += 1
    return out


def _is_short_flag_with_char(word: str, chars: str) -> bool:
    """True se word e un flag corto (-x) contenente almeno uno dei caratteri in chars."""
    return (
        word.startswith("-") and not word.startswith("--") and any(ch in word[1:] for ch in chars)
    )


def _is_declare_env_dump(rest: List[str]) -> bool:
    """
    Rileva dump env tramite declare/typeset senza argomenti, con -p, o con -x senza assegnazioni.
    """
    if not rest:
        return True
    if any(_is_short_flag_with_char(w, "p") for w in rest):
        return True
    has_x = any(_is_short_flag_with_char(w, "x") for w in rest)
    has_eq = any("=" in w for w in rest if not w.startswith("-"))
    return has_x and not has_eq


def _is_compgen_env_dump(rest: List[str]) -> bool:
    """Rileva dump env tramite compgen -e, -v oppure -A export/variable."""
    for idx, word in enumerate(rest):
        if _is_short_flag_with_char(word, "ev"):
            return True
        if word == "-A" and idx + 1 < len(rest) and rest[idx + 1].lower() in ("export", "variable"):
            return True
    return False


def is_extended_env_dump_words(verb: str, rest: List[str], seg_clean: str) -> bool:
    """Rileva dump env tramite declare/typeset, compgen -e/-v e awk ENVIRON."""
    if verb in ("declare", "typeset"):
        return _is_declare_env_dump(rest)
    if verb == "compgen":
        return _is_compgen_env_dump(rest)
    if verb in ("awk", "gawk", "nawk", "mawk"):
        return bool(re.search(r"\bENVIRON\b", seg_clean))
    return False


def has_shell_csrf_bypass(seg: str) -> bool:
    """Blocca bypass PowerShell CSRF preservando 'Get-ChildItem Env:' nudo."""
    if not seg:
        return False
    for m in _GET_ENV_VAR_CALL_RE.finditer(seg):
        body = _extract_paren_body(seg, m.end() - 1)
        if not _is_safe_static_env_call_arg(body, allow_comma_target=True):
            return True
    for m in _EXPAND_ENV_VAR_CALL_RE.finditer(seg):
        body = _extract_paren_body(seg, m.end() - 1)
        if not _is_safe_static_env_call_arg(body, allow_comma_target=False):
            return True
    if (
        _ENV_WILDCARD_RE.search(seg)
        or _ENV_ANTIGRAVITY_ITEM_RE.search(seg)
        or _ENV_ANTIGRAVITY_READ_RE.search(seg)
    ):
        return True
    return False


def has_shell_ls_addr_tamper(seg: str) -> bool:
    """Blocca manomissioni ANTIGRAVITY_LS_ADDRESS tramite alias PS, wildcard Env:,
    SetEnvironmentVariable e unset.
    """
    if not seg:
        return False
    if _LS_ADDR_TAMPER_EXT_RE.search(seg):
        return True
    for m in _SET_ENV_VAR_CALL_RE.finditer(seg):
        body = _extract_paren_body(seg, m.end() - 1)
        if not _is_safe_static_set_env_first_arg(body):
            return True
    return False


def _consume_next_sort_target(words: List[str], idx: int, strip_q_fn: Any) -> Tuple[str, int]:
    """Consuma il token successivo come target output di sort o emette segnaposto vuoto."""
    if idx + 1 < len(words) and words[idx + 1].strip():
        return strip_q_fn(words[idx + 1]), 2
    return "__empty_redirect__", 1


def _match_sort_output_token(
    words: List[str], idx: int, strip_q_fn: Any
) -> Tuple[Optional[str], int]:
    """Riconosce flag output di sort (/o, /o:, --out*, -o, -uo) restituendo (target|None, step)."""
    tok, low = words[idx], words[idx].lower()
    if low == "/o":
        return _consume_next_sort_target(words, idx, strip_q_fn)
    if low.startswith(("/o:", "/o=")):
        return strip_q_fn(tok[3:]) or "__empty_redirect__", 1
    if low.startswith("--out") and "--output".startswith(low.split("=", 1)[0]):
        if "=" in tok:
            return strip_q_fn(tok.split("=", 1)[1]) or "__empty_redirect__", 1
        return _consume_next_sort_target(words, idx, strip_q_fn)
    if (match := _SORT_SHORT_O_RE.match(tok)) is not None:
        if tail := match.group(1):
            return strip_q_fn(tail) or "__empty_redirect__", 1
        return _consume_next_sort_target(words, idx, strip_q_fn)
    return None, 1


def extract_sort_output_targets(words: List[str], strip_q_fn: Any) -> List[str]:
    """Estrae i target output per GNU/Windows sort (/o, /o:, -o, -o<val>, -uo, --out*)."""
    out: List[str] = []
    idx, n = 1, len(words)
    while idx < n:
        if words[idx].lower() == "--":
            break
        target, step = _match_sort_output_token(words, idx, strip_q_fn)
        if target is not None:
            out.append(target)
        idx += step
    return out


def matches_long_flag_prefix(head: str, canonical_flags: Sequence[str], min_len: int = 4) -> bool:
    """True se head e prefisso lungo univoco (--xxxx) di un flag canonico."""
    low = head.lower().split("=", 1)[0]
    return (
        low.startswith("--")
        and len(low) >= min_len
        and any(f.startswith(low) for f in canonical_flags)
    )


def is_safe_ro_git_tag_args(sub_rest: List[str]) -> bool:
    """Allowlist stretta per 'git tag' read-only (vuoto oppure -l/--list come primo token)."""
    if not sub_rest:
        return True
    if sub_rest[0].lower() not in ("-l", "--list"):
        return False
    for tok in sub_rest[1:]:
        if tok == "--":
            break
        if tok.startswith("-"):
            head = tok.lower().split("=", 1)[0]
            if head not in _RO_EXT_GIT_TAG_ALLOWED_FLAGS:
                return False
    return True


_PY_M_EX06_MARKERS = (
    "nk proget/online",
    "appdata/local/nk_hub",
    "localappdata",
    "oracle_lock",
    "tests/holdout",
    "commit_train",
)
_PYTEST_OUT_FLAGS = ("--log-file", "--junitxml", "--junit-xml", "--html", "--basetemp")
_MYPY_OUT_FLAGS = (
    "--html-report",
    "--txt-report",
    "--xml-report",
    "--junit-xml",
    "--cache-dir",
    "--cobertura-xml-report",
)
_RUFF_BAD_FLAGS = frozenset(("--fix", "--unsafe-fixes", "--fix-only", "-o", "--output-file"))


def _flag_value_at(
    arg_words: Sequence[str], idx: int, names: Sequence[str]
) -> tuple[str | None, int]:
    tok = arg_words[idx]
    low = tok.lower()
    if "=" in low:
        head, val = tok.split("=", 1)
        return (val, 1) if head.lower() in names else (None, 0)
    if low in names:
        nxt = arg_words[idx + 1] if idx + 1 < len(arg_words) else ""
        return nxt, (2 if idx + 1 < len(arg_words) else 1)
    return None, 0


def _is_ruff_m_args_unsafe(arg_words: Sequence[str]) -> bool:
    has_format = False
    has_check_or_diff = False
    for w in arg_words:
        low = w.strip("\"'").lower()
        if low in _RUFF_BAD_FLAGS or low.startswith(("--output-file=", "-o")):
            return True
        if low == "format":
            has_format = True
        elif low in ("--check", "--diff"):
            has_check_or_diff = True
    return has_format and not has_check_or_diff


def _is_pytest_plugin_unsafe(val: str) -> bool:
    clean = val.strip("\"'").replace("\\", "/")
    if not clean or clean.lower().startswith("no:"):
        return False
    return "/" in clean or ".." in clean or clean.lower().startswith("scratch.")


def _is_pytest_override_unsafe(val: str, is_protected_fn: Any) -> bool:
    clean = val.strip("\"'")
    if "=" not in clean:
        return False
    key, rhs = clean.split("=", 1)
    return key.strip().lower() in ("log_file", "cache_dir") and bool(is_protected_fn(rhs.strip()))


def _is_pytest_flag_unsafe(
    arg_words: Sequence[str], i: int, is_protected_fn: Any
) -> tuple[bool, int]:
    tok = arg_words[i]
    low = tok.lower()
    val, step = _flag_value_at(arg_words, i, _PYTEST_OUT_FLAGS)
    if step:
        return bool(val and is_protected_fn(val)), step
    val, step = _flag_value_at(arg_words, i, ("--cov-report",))
    if step:
        rhs = (val or "").strip("\"'")
        return bool(":" in rhs and is_protected_fn(rhs.split(":", 1)[1])), step
    val, step = _flag_value_at(arg_words, i, ("-o", "--override-ini"))
    if step:
        return _is_pytest_override_unsafe(val or "", is_protected_fn), step
    val, step = _flag_value_at(arg_words, i, ("-p",))
    if step:
        return _is_pytest_plugin_unsafe(val or ""), step
    if low.startswith("-p") and len(tok) > 2:
        return _is_pytest_plugin_unsafe(tok[2:]), 1
    return False, 1


def _is_pytest_m_args_unsafe(arg_words: Sequence[str], is_protected_fn: Any) -> bool:
    i = 0
    while i < len(arg_words):
        bad, step = _is_pytest_flag_unsafe(arg_words, i, is_protected_fn)
        if bad:
            return True
        i += step
    return False


_MYPY_BAD_EXACT = frozenset(("--install-types", "--python-executable", "--config-file"))
_MYPY_BAD_PFX = ("--python-executable=", "--config-file=")


def _is_mypy_flag_always_unsafe(low: str) -> bool:
    return (
        low in _MYPY_BAD_EXACT
        or low.startswith(_MYPY_BAD_PFX)
        or low.endswith("-report")
        or "-report=" in low
    )


def _is_mypy_m_args_unsafe(arg_words: Sequence[str], is_protected_fn: Any) -> bool:
    i = 0
    while i < len(arg_words):
        if _is_mypy_flag_always_unsafe(arg_words[i].strip("\"'").lower()):
            return True
        val, step = _flag_value_at(arg_words, i, _MYPY_OUT_FLAGS)
        if step:
            if val and is_protected_fn(val):
                return True
            i += step
            continue
        i += 1
    return False


def is_allowed_py_m_args_unsafe(
    mod_name: str,
    arg_words: Sequence[str],
    is_protected_fn: Any,
) -> bool:
    """True se gli argomenti di `python -m <mod_name>` toccano output/flag/segreti vietati."""
    for w in arg_words:
        low = w.strip("\"'").replace("\\", "/").lower()
        if any(m in low for m in _PY_M_EX06_MARKERS):
            return True
    if mod_name == "venv":
        return any(is_protected_fn(w) for w in arg_words)
    if mod_name == "ruff":
        return _is_ruff_m_args_unsafe(arg_words)
    if mod_name == "pytest":
        return _is_pytest_m_args_unsafe(arg_words, is_protected_fn)
    if mod_name == "mypy":
        return _is_mypy_m_args_unsafe(arg_words, is_protected_fn)
    if mod_name == "json.tool":
        pos = [w for w in arg_words if w == "-" or not w.startswith("-")]
        return len(pos) >= 2 and bool(is_protected_fn(pos[1]))
    return False


__all__ = [
    "extract_sort_output_targets",
    "has_dangerous_exec_env_override",
    "has_shell_csrf_bypass",
    "has_shell_ls_addr_tamper",
    "is_allowed_py_m_args_unsafe",
    "is_extended_env_dump_words",
    "is_safe_ro_git_tag_args",
    "matches_long_flag_prefix",
    "strip_shell_redir_tokens",
]
