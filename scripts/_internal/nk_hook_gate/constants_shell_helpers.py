# [ROLE]: Pure-stdlib shell/PowerShell flag predicates, here-string scanners, and payload helpers.
"""Pure shell/PS flag predicates, here-string scanning, and payload helpers (pure stdlib)."""

from __future__ import annotations

import re
from typing import Any, Optional

_PS_VALUE_FLAGS = frozenset(
    (
        "-executionpolicy -ep -ex /executionpolicy /ep -windowstyle -w -win /windowstyle /w "
        "-inputformat -if -inp -outputformat -of -out -workingdirectory -wd "
        "-configurationname -config -settingsfile -custompipename -psconsolefile -version -v"
    ).split()
)
_PS_FLAGS_WITH_ARG = _PS_VALUE_FLAGS
_PS_VALUE_FLAG_PREFIXES: tuple[tuple[str, int], ...] = (
    ("executionpolicy", 2),
    ("windowstyle", 1),
    ("workingdirectory", 2),
    ("inputformat", 3),
    ("outputformat", 1),
    ("configurationname", 4),
    ("configurationfile", 4),
    ("settingsfile", 2),
    ("custompipename", 2),
    ("psconsolefile", 2),
    ("version", 1),
    ("encodedarguments", 8),
)
_PS_VALUE_FLAG_ALIASES = frozenset(("ep", "wd", "if", "of", "ea"))
_PS_PATH_VALUE_FLAGS = frozenset(
    ("wd", "workingdirectory", "settingsfile", "configurationfile", "psconsolefile")
)

_PS_CMD_FLAG_RE = re.compile(r"^[-/]c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?$", re.IGNORECASE)
_PS_CMD_STDIN_RE = re.compile(
    r"^[-/](?:c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?|f(?:i(?:l(?:e)?)?)?)[:=]-$", re.IGNORECASE
)
_PS_FILE_FLAG_RE = re.compile(r"^[-/]f(?:i(?:l(?:e)?)?)?$", re.IGNORECASE)
_PS_COLON_CMD_RE = re.compile(r"^[-/]c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?:", re.IGNORECASE)
_PY_STDIN_VERBS = frozenset(("python", "python3", "py", "pythonw", "pyw", "python3w"))
_PY_STDIN_VALUE_FLAGS = frozenset(("-w", "-x", "--check-hash-based-pycs"))
_PY_STDIN_CM_FLAG_RE = re.compile(r"^-[bdeiopqrsuvx]*(?:c|m)", re.IGNORECASE)
_STDIN_SHELL_VERBS = _PY_STDIN_VERBS | frozenset(
    ("powershell", "pwsh", "cmd", "%comspec%", "node", "bash", "sh", "zsh", "wsl")
)
_HERE_STRING_START_RE = re.compile(r"@(['\"])[ \t]*(?:\r\n|\r|\n)")
_CD_SHELL_VERBS = frozenset(("cd", "chdir", "pushd", "push-location", "set-location", "sl"))
_SHELL_SEP_TOKENS = frozenset(("&&", "||", "|", ";", "&"))
_PS_HS_COMMENT_PREV = " \t;|({)}]'\"@\r\n"

_HELPER_ENV_VAL_LONG_FLAGS = ("--unset", "--chdir", "--argv0", "--split-string")
_HELPER_ENV_VAL_SHORT_CHARS = frozenset(("u", "c", "a", "s"))
_HELPER_ENV_KV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=", re.DOTALL)


def _local_is_shell_meta_tok(tok: str) -> bool:
    return bool(tok) and all(ch in "&({$@" for ch in tok)


def _local_is_env_assign_tok(tok: str) -> bool:
    return bool(_HELPER_ENV_KV_RE.match(tok.lstrip("&({$@")))


def _local_env_flag_takes_value(wl: str) -> bool:
    if wl.startswith("--"):
        return (
            len(wl) >= 3
            and "=" not in wl
            and any(f.startswith(wl) for f in _HELPER_ENV_VAL_LONG_FLAGS)
        )
    if wl.startswith("-") and len(wl) >= 2:
        for pos, ch in enumerate(wl[1:], 1):
            if ch in _HELPER_ENV_VAL_SHORT_CHARS:
                return pos == len(wl) - 1
    return False


def _is_ps_value_flag(low_tok: str) -> bool:
    if not low_tok or low_tok[0] not in ("-", "/"):
        return False
    name = low_tok[1:]
    if not name:
        return False
    if name in _PS_VALUE_FLAG_ALIASES:
        return True
    return any(
        len(name) >= min_len and full.startswith(name) for full, min_len in _PS_VALUE_FLAG_PREFIXES
    )


def _match_here_string_open(text: str, idx: int) -> Optional[tuple[int, str]]:
    """Se idx apre una here-string PowerShell @' o @\", restituisce (body_start, quote_char)."""
    if idx + 2 >= len(text) or text[idx] != "@" or text[idx + 1] not in ("'", '"'):
        return None
    m = _HERE_STRING_START_RE.match(text, idx)
    return (m.end(), m.group(1)) if m else None


def _find_sq_here_string_close(text: str, body_start: int) -> int:
    n, pos = len(text), body_start
    while pos < n:
        hit = text.find("'@", pos)
        if hit == -1:
            return -1
        if hit > 0 and text[hit - 1] in ("\n", "\r"):
            return hit + 2
        pos = hit + 1
    return -1


def _skip_ps_hs_comment(
    text: str, idx: int, n: int, aggressive_hash: bool = False
) -> Optional[int]:
    if not (aggressive_hash or idx == 0 or text[idx - 1] in _PS_HS_COMMENT_PREV):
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


def _advance_hs_single_q(text: str, open_idx: int, n: int) -> int:
    j = open_idx + 1
    while j < n:
        if text[j] == "'":
            if j + 1 < n and text[j + 1] == "'":
                j += 2
                continue
            return j + 1
        j += 1
    return n


def _is_dq_hs_close(text: str, j: int, n: int, top: str) -> bool:
    return (
        top == '@"'
        and text[j] == '"'
        and j + 1 < n
        and text[j + 1] == "@"
        and j > 0
        and text[j - 1] in ("\n", "\r")
    )


def _is_dq_hs_escape_pair(text: str, j: int, n: int, top: str) -> bool:
    ch = text[j]
    if j + 1 >= n:
        return False
    if ch == "`" and (top != '@"' or text[j + 1] not in ("\n", "\r")):
        return True
    return top == '"' and ch == '"' and text[j + 1] == '"'


def _step_dq_hs_str(text: str, j: int, n: int, stack: list[str]) -> int:
    ch, top = text[j], stack[-1]
    if _is_dq_hs_close(text, j, n, top):
        stack.pop()
        return j + 2
    if _is_dq_hs_escape_pair(text, j, n, top):
        return j + 2
    if ch == "$" and j + 1 < n and text[j + 1] == "(":
        stack.append("(")
        return j + 2
    if top == '"' and ch == '"':
        stack.pop()
    return j + 1


def _step_dq_hs_nested_open(text: str, j: int, stack: list[str]) -> Optional[int]:
    if (hs := _match_here_string_open(text, j)) is None:
        return None
    if hs[1] == '"':
        stack.append('@"')
        return hs[0]
    return _find_sq_here_string_close(text, hs[0])


def _step_dq_hs_paren(text: str, j: int, n: int, stack: list[str], aggressive_hash: bool) -> int:
    if (cmt_end := _skip_ps_hs_comment(text, j, n, aggressive_hash)) is not None:
        return cmt_end
    ch = text[j]
    if ch == "`" and j + 1 < n:
        return j + 2
    if ch == "@" and (hs_nxt := _step_dq_hs_nested_open(text, j, stack)) is not None:
        return hs_nxt
    if ch == "'":
        return _advance_hs_single_q(text, j, n)
    if ch in ('"', "("):
        stack.append(ch)
    elif ch == ")":
        stack.pop()
    return j + 1


def _find_dq_here_string_close(text: str, body_start: int, aggressive_hash: bool = False) -> int:
    stack, j, n = ['@"'], body_start, len(text)
    while j < n and stack:
        in_str = stack[-1] in ('@"', '"')
        nxt = (
            _step_dq_hs_str(text, j, n, stack)
            if in_str
            else _step_dq_hs_paren(text, j, n, stack, aggressive_hash)
        )
        if nxt < 0:
            return -1
        j = nxt
    return j if not stack else -1


def _find_here_string_close(
    text: str, body_start: int, q_char: str, aggressive_hash: bool = False
) -> int:
    """Restituisce l'indice dopo '@ o \"@ di chiusura here-string, oppure -1."""
    if q_char == '"':
        return _find_dq_here_string_close(text, body_start, aggressive_hash)
    return _find_sq_here_string_close(text, body_start)


def _consume_here_string_raw(
    cmd_str: str, idx: int, n: int, aggressive_hash: bool = False
) -> Optional[int]:
    if cmd_str[idx] != "@":
        return None
    hs = _match_here_string_open(cmd_str, idx)
    if hs is None:
        return None
    close_i = _find_here_string_close(cmd_str, hs[0], hs[1], aggressive_hash)
    return close_i if close_i != -1 else n


def _strip_wrapping_quotes(raw_str: str) -> str:
    """Rimuove un'eventuale coppia simmetrica di virgolette esterne attorno al percorso."""
    s = raw_str.strip()
    return s[1:-1].strip() if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"') else s


def _skip_env_tok_prefix(tokens: list[tuple[str, str, bool]], idx: int) -> int:
    n = len(tokens)
    while idx < n:
        u = tokens[idx][1]
        ul = u.lower()
        if ul == "--":
            return idx + 1
        if _local_env_flag_takes_value(ul):
            idx += 2
        elif ul.startswith("-") or _local_is_env_assign_tok(u):
            idx += 1
        else:
            return idx
    return idx


def _skip_shell_verb_prefixes(tokens: list[tuple[str, str, bool]], norm_verb_fn: Any) -> int:
    idx, n = 0, len(tokens)
    while idx < n:
        u = tokens[idx][1]
        if _local_is_shell_meta_tok(u) or _local_is_env_assign_tok(u):
            idx += 1
            continue
        v = norm_verb_fn(u.lstrip("&({$@").rstrip(")}").strip("\"'"))
        base_v = v[:-4] if v.endswith((".cmd", ".bat")) else v
        if base_v == "env":
            idx = _skip_env_tok_prefix(tokens, idx + 1)
        else:
            break
    return idx


def _shell_verb_from_tokens(
    tokens: list[tuple[str, str, bool]], norm_verb_fn: Any
) -> tuple[int, str]:
    """Restituisce indice e nome normalizzato del comando (gestendo &, env e %comspec%)."""
    idx = _skip_shell_verb_prefixes(tokens, norm_verb_fn)
    if idx >= len(tokens):
        return -1, ""
    raw_verb = tokens[idx][1].lstrip("&({$@").rstrip(")}").strip("\"'")
    return (idx, "%comspec%") if raw_verb.lower() == "%comspec%" else (idx, norm_verb_fn(raw_verb))


def _is_explicit_ps_cmd_or_file(low_t: str) -> bool:
    """Riconosce flag espliciti powershell/pwsh -Command/-File o separatore stdin '-'."""
    if (
        low_t == "-"
        or _PS_CMD_FLAG_RE.match(low_t)
        or _PS_CMD_STDIN_RE.match(low_t)
        or _PS_FILE_FLAG_RE.match(low_t)
    ):
        return True
    pfxs = ("-f:", "-file:", "-f=", "-file=", "-c:", "-command:", "/c:", "/command:")
    return any(low_t.startswith(p) for p in pfxs)


def _collect_ps_arg_tokens(
    tokens: list[tuple[str, str, bool]], start_idx: int
) -> list[tuple[str, str, bool]]:
    """Raccoglie i token argomento fino al primo separatore shell non quotato."""
    collected: list[tuple[str, str, bool]] = []
    for tok in tokens[start_idx:]:
        if not tok[2] and tok[1] in _SHELL_SEP_TOKENS:
            break
        collected.append(tok)
    return collected


def _format_ps_payload_tokens(
    arg_toks: list[tuple[str, str, bool]], prefix_arg: str = ""
) -> tuple[str, bool]:
    """Unisce gli argomenti multipli PowerShell o preserva il singolo token quotato."""
    if prefix_arg:
        parts = [prefix_arg, *(t[1] for t in arg_toks)]
        return (parts[0], False) if len(parts) == 1 else (" ".join(parts).strip(), True)
    if not arg_toks:
        return "", False
    if len(arg_toks) == 1:
        return arg_toks[0][0], False
    joined = " ".join(t[1] for t in arg_toks).strip()
    is_block = joined.startswith("{") and joined.endswith("}")
    return (joined[1:-1].strip() if is_block else joined), True


def _is_ps_flag_tok(low_tok: str) -> bool:
    if len(low_tok) < 2:
        return False
    if low_tok[0] == "-":
        return True
    if low_tok[0] != "/":
        return False
    head = low_tok[1:].split(":", 1)[0].split("=", 1)[0]
    if "/" in low_tok[1:] or "\\" in low_tok[1:]:
        return head in _PS_PATH_VALUE_FLAGS
    return bool(head) and ((head.isascii() and head.isalpha()) or head == "?")


def _is_cmd_switch_tok(low_tok: str) -> bool:
    tail = low_tok[1:]
    if len(low_tok) < 2 or low_tok[0] != "/" or "/" in tail or "\\" in tail or "." in tail:
        return False
    head = tail.split(":", 1)[0]
    return len(head) == 1 and (head.isalpha() or head == "?")


def _classify_ps_flag_step(
    raw_t: str, unq_t: str, was_q: bool, low_t: str, idx: int
) -> Optional[tuple[int, str, bool]]:
    """Classifica un singolo token flag PowerShell restituendo la tupla terminale o None."""
    if not raw_t.startswith(('"', "'")) and _PS_COLON_CMD_RE.match(low_t):
        val = unq_t.split(":", 1)[1].strip()
        return (0, "", False) if val == "-" else (idx + 1, val.strip("\"'"), True)
    if was_q or (low_t != "-" and not _is_ps_flag_tok(low_t)):
        return idx, "", True
    if low_t == "--" or _PS_CMD_FLAG_RE.match(low_t):
        return idx + 1, "", True
    if _is_explicit_ps_cmd_or_file(low_t):
        return 0, "", False
    return None


def _advance_ps_payload_start(
    tokens: list[tuple[str, str, bool]], start_idx: int
) -> tuple[int, str, bool]:
    """Avanza oltre i flag powershell/pwsh e restituisce (indice_arg, prefix_col, ok)."""
    i = start_idx
    while i < len(tokens):
        raw_t, unq_t, was_q = tokens[i]
        low_t = unq_t.rstrip(")}").lower()
        if (done := _classify_ps_flag_step(raw_t, unq_t, was_q, low_t, i)) is not None:
            return done
        i += 2 if _is_ps_value_flag(low_t) else 1
    return i, "", True


def extract_ps_command_payload(
    tokens: list[tuple[str, str, bool]], norm_verb_fn: Any
) -> tuple[str, bool]:
    """Estrae il payload posizionale o multi-argomento da powershell/pwsh."""
    idx, verb = _shell_verb_from_tokens(tokens, norm_verb_fn)
    if verb not in ("powershell", "pwsh"):
        return "", False
    start_i, prefix_arg, ok = _advance_ps_payload_start(tokens, idx + 1)
    if not ok:
        return "", False
    arg_toks = _collect_ps_arg_tokens(tokens, start_i)
    if not prefix_arg and arg_toks and not arg_toks[0][2] and arg_toks[0][1] == "-":
        return "", False
    return _format_ps_payload_tokens(arg_toks, prefix_arg=prefix_arg)


def extract_ps_positional_payload(tokens: list[tuple[str, str, bool]], norm_verb_fn: Any) -> str:
    """Estrae il comando posizionale o -Command da powershell/pwsh (compatibilita)."""
    return extract_ps_command_payload(tokens, norm_verb_fn)[0]


def has_ps_stdin_flag_tokens(tokens: list[tuple[str, str, bool]], norm_verb_fn: Any) -> bool:
    """Rileva esecuzione stdin PowerShell via -Command -, -File - o - finale."""
    idx, verb = _shell_verb_from_tokens(tokens, norm_verb_fn)
    if verb not in ("powershell", "pwsh"):
        return False
    i = idx + 1
    while i < len(tokens):
        _, unq_t, was_q = tokens[i]
        low_t = unq_t.rstrip(")}").lower()
        if (not was_q and low_t == "-") or _PS_CMD_STDIN_RE.match(low_t):
            return True
        if _PS_CMD_FLAG_RE.match(low_t) or _PS_FILE_FLAG_RE.match(low_t):
            return i + 1 < len(tokens) and tokens[i + 1][1].rstrip(")}") == "-"
        if was_q or not _is_ps_flag_tok(low_t) or low_t == "--":
            return False
        i += 2 if _is_ps_value_flag(low_t) else 1
    return False


def has_py_stdin_flag_tokens(tokens: list[tuple[str, str, bool]], norm_verb_fn: Any) -> bool:
    """True se python/py viene invocato leggendo script da stdin (- standalone)."""
    idx, verb = _shell_verb_from_tokens(tokens, norm_verb_fn)
    if verb not in _PY_STDIN_VERBS:
        return False
    i = idx + 1
    while i < len(tokens):
        _, unq_t, was_q = tokens[i]
        low_t = unq_t.rstrip(")}").lower()
        if not was_q and low_t == "-":
            return True
        if was_q or not low_t.startswith("-") or low_t == "--" or _PY_STDIN_CM_FLAG_RE.match(low_t):
            return False
        i += 2 if low_t in _PY_STDIN_VALUE_FLAGS else 1
    return False


def _step_quoted_scan(text: str, idx: int, n: int, in_q: str) -> tuple[int, str]:
    ch = text[idx]
    if in_q == '"':
        bs_esc = ch == "\\" and idx + 1 < n and text[idx + 1] in ('"', "\\")
        if bs_esc or (ch == "`" and idx + 1 < n):
            return idx + 2, in_q
    if in_q == "'" and ch == "'" and idx + 1 < n and text[idx + 1] == "'":
        return idx + 2, in_q
    return idx + 1, "" if ch == in_q else in_q


def _step_unquoted_scan(
    text: str,
    idx: int,
    n: int,
    in_q: str,
    target_ch: str,
    positions: list[int],
    aggressive_hash: bool = False,
    *,
    skip_ps_comments: bool = False,
) -> tuple[int, str]:
    if in_q:
        return _step_quoted_scan(text, idx, n, in_q)
    if (
        skip_ps_comments
        and (cmt_end := _skip_ps_hs_comment(text, idx, n, aggressive_hash)) is not None
    ):
        return cmt_end, in_q
    ch = text[idx]
    if (
        ch == "@"
        and (hs_end := _consume_here_string_raw(text, idx, n, aggressive_hash)) is not None
    ):
        return hs_end, in_q
    if ch in ('"', "'"):
        return idx + 1, ch
    if ch == target_ch:
        positions.append(idx)
    return idx + 1, in_q


def _iter_unquoted_char_positions_single(
    text: str,
    target_ch: str,
    aggressive_hash: bool = False,
    *,
    skip_ps_comments: bool = False,
) -> list[int]:
    positions, in_q, idx, n = [], "", 0, len(text)
    while idx < n:
        idx, in_q = _step_unquoted_scan(
            text,
            idx,
            n,
            in_q,
            target_ch,
            positions,
            aggressive_hash,
            skip_ps_comments=skip_ps_comments,
        )
    return positions


def _iter_unquoted_char_positions(text: str, target_ch: str) -> list[int]:
    """Trova posizioni non quotate di un operatore rispettando quote, here-string e commenti."""
    pos = _iter_unquoted_char_positions_single(text, target_ch, False, skip_ps_comments=False)
    if "#" not in text:
        return pos
    merged = set(pos)
    for agg in (False, True):
        merged.update(
            _iter_unquoted_char_positions_single(text, target_ch, agg, skip_ps_comments=True)
        )
    return sorted(merged)


def _strip_ps_comments_raw(text: str, aggressive_hash: bool = False) -> str:
    out, in_q, idx, n = [], "", 0, len(text)
    while idx < n:
        if in_q:
            nxt, in_q = _step_quoted_scan(text, idx, n, in_q)
            out.append(text[idx:nxt])
            idx = nxt
            continue
        if (cmt_end := _skip_ps_hs_comment(text, idx, n, aggressive_hash)) is not None:
            is_line_nl = text[idx] == "#" and cmt_end > idx and text[cmt_end - 1] in ("\n", "\r")
            out.append(text[cmt_end - 1] if is_line_nl else " ")
            idx = cmt_end
            continue
        if (
            text[idx] == "@"
            and (hs_end := _consume_here_string_raw(text, idx, n, aggressive_hash)) is not None
        ):
            out.append(text[idx:hs_end])
            idx = hs_end
            continue
        if text[idx] in ('"', "'"):
            in_q = text[idx]
        out.append(text[idx])
        idx += 1
    return "".join(out)


def _rhs_triggers_stdin_verb(rhs: str, split_fn: Any, tokenize_fn: Any, norm_verb_fn: Any) -> bool:
    cands = [rhs]
    if "#" in rhs:
        for agg in (False, True):
            s = _strip_ps_comments_raw(rhs, agg)
            if s not in cands:
                cands.append(s)
    for cand in cands:
        toks = tokenize_fn((split_fn(cand) or [cand])[0])
        if toks and _shell_verb_from_tokens(toks, norm_verb_fn)[1] in _STDIN_SHELL_VERBS:
            return True
    return False


def _iter_unquoted_pipe_rhs(text: str) -> list[str]:
    """Estrae i lati destri delle pipe singole non quotate (ignorando ||)."""
    return [
        text[pos + 1 :].strip()
        for pos in _iter_unquoted_char_positions(text, "|")
        if not (
            (pos > 0 and text[pos - 1] == "|") or (pos + 1 < len(text) and text[pos + 1] == "|")
        )
    ]


def _seg_has_stdin_exec(seg: str, tokenize_fn: Any, norm_verb_fn: Any) -> bool:
    if not (toks := tokenize_fn(seg)):
        return False
    _, verb = _shell_verb_from_tokens(toks, norm_verb_fn)
    ps_stdin = verb in ("powershell", "pwsh") and has_ps_stdin_flag_tokens(toks, norm_verb_fn)
    py_stdin = verb in _PY_STDIN_VERBS and has_py_stdin_flag_tokens(toks, norm_verb_fn)
    redir_stdin = verb in _STDIN_SHELL_VERBS and bool(_iter_unquoted_char_positions(seg, "<"))
    return ps_stdin or py_stdin or redir_stdin


def has_stdin_shell_exec(cmd_text: str, split_fn: Any, tokenize_fn: Any, norm_verb_fn: Any) -> bool:
    """Rileva pipe verso shell/interprete interattiva, redirezione < o flag stdin (-)."""
    pipe_rhs = _iter_unquoted_pipe_rhs(cmd_text)
    if any(_rhs_triggers_stdin_verb(rhs, split_fn, tokenize_fn, norm_verb_fn) for rhs in pipe_rhs):
        return True
    segs = split_fn(cmd_text) or [cmd_text]
    return any(_seg_has_stdin_exec(seg, tokenize_fn, norm_verb_fn) for seg in segs)


__all__ = [
    "_CD_SHELL_VERBS",
    "_HERE_STRING_START_RE",
    "_PS_CMD_FLAG_RE",
    "_PS_CMD_STDIN_RE",
    "_PS_COLON_CMD_RE",
    "_PS_FILE_FLAG_RE",
    "_PS_FLAGS_WITH_ARG",
    "_PS_HS_COMMENT_PREV",
    "_PS_PATH_VALUE_FLAGS",
    "_PS_VALUE_FLAGS",
    "_PS_VALUE_FLAG_ALIASES",
    "_PS_VALUE_FLAG_PREFIXES",
    "_PY_STDIN_CM_FLAG_RE",
    "_PY_STDIN_VALUE_FLAGS",
    "_PY_STDIN_VERBS",
    "_SHELL_SEP_TOKENS",
    "_STDIN_SHELL_VERBS",
    "_advance_hs_single_q",
    "_advance_ps_payload_start",
    "_classify_ps_flag_step",
    "_collect_ps_arg_tokens",
    "_consume_here_string_raw",
    "_find_dq_here_string_close",
    "_find_here_string_close",
    "_find_sq_here_string_close",
    "_format_ps_payload_tokens",
    "_is_cmd_switch_tok",
    "_is_dq_hs_close",
    "_is_dq_hs_escape_pair",
    "_is_explicit_ps_cmd_or_file",
    "_is_ps_flag_tok",
    "_is_ps_value_flag",
    "_iter_unquoted_char_positions",
    "_iter_unquoted_char_positions_single",
    "_iter_unquoted_pipe_rhs",
    "_match_here_string_open",
    "_rhs_triggers_stdin_verb",
    "_seg_has_stdin_exec",
    "_shell_verb_from_tokens",
    "_skip_env_tok_prefix",
    "_skip_ps_hs_comment",
    "_skip_shell_verb_prefixes",
    "_step_dq_hs_nested_open",
    "_step_dq_hs_paren",
    "_step_dq_hs_str",
    "_step_quoted_scan",
    "_step_unquoted_scan",
    "_strip_ps_comments_raw",
    "_strip_wrapping_quotes",
    "extract_ps_command_payload",
    "extract_ps_positional_payload",
    "has_ps_stdin_flag_tokens",
    "has_py_stdin_flag_tokens",
    "has_stdin_shell_exec",
]
