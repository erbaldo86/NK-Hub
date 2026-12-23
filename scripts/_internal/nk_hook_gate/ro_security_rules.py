# -*- coding: utf-8 -*-
"""Regole pure-stdlib bottom-of-DAG per bypass RO shell/git/sort/CSRF/env (Round 2 /validate)."""

from __future__ import annotations

import re
from typing import Any, List, Sequence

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
_GET_ENV_VAR_CALL_RE = re.compile(r"\bGetEnvironmentVariable(?:\s*\.\s*Invoke)?\s*\(", re.IGNORECASE)
_EXPAND_ENV_VAR_CALL_RE = re.compile(r"\bExpandEnvironmentVariables(?:\s*\.\s*Invoke)?\s*\(", re.IGNORECASE)
_SET_ENV_VAR_CALL_RE = re.compile(r"\bSetEnvironmentVariable(?:\s*\.\s*Invoke)?\s*\(", re.IGNORECASE)
_STATIC_QUOTED_ARG_RE = re.compile(r"^\s*(?:'([^']*)'|\"([^\"$`]*)\")\s*$")
_STATIC_FIRST_ARG_RE = re.compile(r"^\s*(?:'([^']*)'|\"([^\"$`]*)\")\s*(?:,|\))")
_ENV_WILDCARD_RE = re.compile(r"\benv:[^\s;|&\"']*[*?\[]", re.IGNORECASE)
_ENV_ANTIGRAVITY_ITEM_RE = re.compile(
    r"\b(?:get-item|gi|get-content|gc|cat|type|dir|ls|gci|get-childitem)\b[^\n\r;|&]*\benv:(?:antigravity|\*|[^\s;|&\"']*[*?\[])",
    re.IGNORECASE,
)
_ENV_ANTIGRAVITY_READ_RE = re.compile(r"\benv:antigravity_(?!ls_address\b)[a-z0-9_*?\[]+", re.IGNORECASE)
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
_RO_EXT_GIT_TAG_ALLOWED_FLAGS = frozenset((
    "-l", "--list", "-n", "--sort", "--format", "--merged", "--no-merged",
    "--contains", "--no-contains", "--points-at", "--color", "--no-color",
    "--ignore-case", "-i", "--column", "--no-column", "-q", "--quiet",
))
_SORT_SHORT_O_RE = re.compile(r"^-[a-zA-Z]*o(.*)$")


def _extract_paren_body(text: str, open_idx: int) -> str:
    depth, in_q, i, n = 1, "", open_idx + 1, len(text)
    while i < n:
        ch = text[i]
        if in_q:
            if in_q == "'" and ch == "'" and i + 1 < n and text[i + 1] == "'":
                i += 2
                continue
            if in_q == '"' and ch == "`" and i + 1 < n:
                i += 2
                continue
            if ch == in_q:
                in_q = ""
        elif ch in ("'", '"'):
            in_q = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1 : i]
        i += 1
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
    """True se il comando imposta env var git/ripgrep pericolose (es. GIT_EXTERNAL_DIFF, RIPGREP_CONFIG_PATH)."""
    if not text:
        return False
    return bool(_EXEC_ENV_ASSIGN_RE.search(text) or _EXEC_ENV_CMD_RE.search(text))


def strip_shell_redir_tokens(words: List[str]) -> List[str]:
    """Rimuove operatori di redirezione (>, >>, 1>, 2>, &>, *> e target) prima del check env-dump."""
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


def is_extended_env_dump_words(verb: str, rest: List[str], seg_clean: str) -> bool:
    """Rileva dump env tramite declare/typeset, compgen -e/-v e awk ENVIRON."""
    if verb in ("declare", "typeset"):
        if not rest:
            return True
        if any(w.startswith("-") and not w.startswith("--") and "p" in w[1:] for w in rest):
            return True
        has_x = any(w.startswith("-") and not w.startswith("--") and "x" in w[1:] for w in rest)
        has_eq = any("=" in w for w in rest if not w.startswith("-"))
        return has_x and not has_eq
    if verb == "compgen":
        for i, w in enumerate(rest):
            if w.startswith("-") and not w.startswith("--") and ("e" in w[1:] or "v" in w[1:]):
                return True
            if w == "-A" and i + 1 < len(rest) and rest[i + 1].lower() in ("export", "variable"):
                return True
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
    if _ENV_WILDCARD_RE.search(seg) or _ENV_ANTIGRAVITY_ITEM_RE.search(seg) or _ENV_ANTIGRAVITY_READ_RE.search(seg):
        return True
    return False


def has_shell_ls_addr_tamper(seg: str) -> bool:
    """Blocca manomissioni ANTIGRAVITY_LS_ADDRESS tramite alias PS, wildcard Env:, SetEnvironmentVariable e unset."""
    if not seg:
        return False
    if _LS_ADDR_TAMPER_EXT_RE.search(seg):
        return True
    for m in _SET_ENV_VAR_CALL_RE.finditer(seg):
        body = _extract_paren_body(seg, m.end() - 1)
        if not _is_safe_static_set_env_first_arg(body):
            return True
    return False


def extract_sort_output_targets(words: List[str], strip_q_fn: Any) -> List[str]:
    """Estrae i target output per GNU/Windows sort (/o, /o:, -o, -o<val>, -uo, --out*)."""
    out: List[str] = []
    i, n = 1, len(words)
    while i < n:
        tok, low = words[i], words[i].lower()
        if low == "--":
            break
        if low == "/o":
            nxt = strip_q_fn(words[i + 1]) if (i + 1 < n and words[i + 1].strip()) else "__empty_redirect__"
            out.append(nxt)
            i += 2 if (i + 1 < n and words[i + 1].strip()) else 1
            continue
        if low.startswith(("/o:", "/o=")):
            out.append(strip_q_fn(tok[3:]) or "__empty_redirect__")
            i += 1
            continue
        if low.startswith("--out") and "--output".startswith(low.split("=", 1)[0]):
            if "=" in tok:
                out.append(strip_q_fn(tok.split("=", 1)[1]) or "__empty_redirect__")
                i += 1
            else:
                nxt = strip_q_fn(words[i + 1]) if (i + 1 < n and words[i + 1].strip()) else "__empty_redirect__"
                out.append(nxt)
                i += 2 if (i + 1 < n and words[i + 1].strip()) else 1
            continue
        if (m := _SORT_SHORT_O_RE.match(tok)) is not None:
            tail = m.group(1)
            if tail:
                out.append(strip_q_fn(tail) or "__empty_redirect__")
                i += 1
            else:
                nxt = strip_q_fn(words[i + 1]) if (i + 1 < n and words[i + 1].strip()) else "__empty_redirect__"
                out.append(nxt)
                i += 2 if (i + 1 < n and words[i + 1].strip()) else 1
            continue
        i += 1
    return out


def matches_long_flag_prefix(head: str, canonical_flags: Sequence[str], min_len: int = 4) -> bool:
    """True se head e prefisso lungo univoco (--xxxx) di un flag canonico."""
    low = head.lower().split("=", 1)[0]
    return low.startswith("--") and len(low) >= min_len and any(f.startswith(low) for f in canonical_flags)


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
