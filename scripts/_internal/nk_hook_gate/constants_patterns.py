"""Pattern regex compilati per il gate shell/PowerShell/MCP di HookGateV2."""

from __future__ import annotations

from _internal.nk_hook_gate.constants_shell_patterns import (  # noqa: F401
    _ARCHIVE_EXTRACT_RE,
    _AUTH_PY_TOK_RE,
    _AUTH_SCRIPT_NAMES,
    _AUTH_SCRIPT_RE,
    _AUTH_SCRIPT_TOK_RE,
    _CD_SHELL_VERBS,
    _CERT_RE,
    _CHAINED_FILE_WRITE_RE,
    _CMD_C_WRAPPER_RE,
    _CMD_WORD_WRITE_RE,
    _DESTRUCTIVE_GIT_RE,
    _DYN_IMPORT_REFLECT_RE,
    _DYNAMIC_PS_EXEC_RE,
    _ENCODED_CMD_RE,
    _FENCED_CODE_BLOCK_RE,
    _FS_PATH_PREFIX_RE,
    _INLINE_CODE_SPAN_RE,
    _MCP_MUTATING_TOOL_RE,
    _OPEN_TOKEN_RE,
    _PATH_CTOR_TOKEN_RE,
    _PATH_MUTATION_METHOD_RE,
    _PROMOTE_ACTION_EQ,
    _PROMOTE_ACTION_FLAGS,
    _PROMOTE_IGNORED_VERBS,
    _PROMOTE_VALUE_EQ,
    _PROMOTE_VALUE_FLAGS,
    _PROMPT_FLAG_SCAN_RE,
    _PROMPT_SHELL_HAZARD_RE,
    _PROTECTED_DIR_CMD_RE,
    _PS_CALL_WRITE_RE,
    _PS_CMD_FLAG_RE,
    _PS_CMD_STDIN_RE,
    _PS_COLON_CMD_RE,
    _PS_COMMAND_WRAPPER_RE,
    _PS_FILE_FLAG_RE,
    _PS_VALUE_FLAGS,
    _PY_EXE_TOK_RE,
    _READONLY_OPEN_TAIL_RE,
    _SAFE_CONV_ID_RE,
    _SAFE_SI_CMD_START_RE,
    _SAFE_SI_FORBIDDEN_RE,
    _SAFE_SI_QUOTED_ARG_RE,
    _SCRIPTS_PY_TOK_RE,
    _SHELL_CMD_START_RE,
    _SHELL_SEP_TOKENS,
    _STDIN_SHELL_VERBS,
    _UNSTAGE_CODE_DIR_CMD_RE,
    _WIN32_2PC_CMD_RE,
)


def has_win32_2pc_promote_tokens(words: list[str]) -> bool:
    """Riconosce invocazioni reali di win32_2pc_engine con --promote-staging, --commit-train o --consolidate-sublanes."""
    idx = 1 if len(words) > 1 and words[0] == "&" else 0
    if idx >= len(words) or words[idx].replace("\\", "/").rsplit("/", 1)[-1].lower() in _PROMOTE_IGNORED_VERBS:
        return False
    saw_eng, saw_prom, skip_next = False, False, False
    for tok in words[idx:]:
        if skip_next:
            skip_next = False
            continue
        low = tok.replace("\\", "/").lower()
        if low in _PROMOTE_VALUE_FLAGS:
            skip_next = True
            continue
        if not low.startswith(_PROMOTE_VALUE_EQ):
            saw_eng = saw_eng or bool(_WIN32_2PC_CMD_RE.search(low))
            saw_prom = saw_prom or low in _PROMOTE_ACTION_FLAGS or low.startswith(_PROMOTE_ACTION_EQ)
    return saw_eng and saw_prom


def _shell_verb_from_tokens(tokens: list[tuple[str, str, bool]], norm_verb_fn) -> tuple[int, str]:
    """Restituisce indice e nome normalizzato del comando (gestendo &, (, {, &"cmd" e %comspec%)."""
    idx = 0
    while idx < len(tokens) and tokens[idx][1] in ("&", "(", "{", "$(", "@("):
        idx += 1
    if idx >= len(tokens):
        return -1, ""
    raw_verb = tokens[idx][1].lstrip("&({").rstrip(")}").strip("\"'")
    if raw_verb.lower() == "%comspec%":
        return idx, "%comspec%"
    return idx, norm_verb_fn(raw_verb)


def _is_explicit_ps_cmd_or_file(low_t: str) -> bool:
    """Riconosce flag espliciti powershell/pwsh -Command/-File o separatore stdin '-'."""
    if low_t == "-" or _PS_CMD_FLAG_RE.match(low_t) or _PS_CMD_STDIN_RE.match(low_t) or _PS_FILE_FLAG_RE.match(low_t):
        return True
    return any(low_t.startswith(p) for p in ("-f:", "-file:", "-f=", "-file=", "-c:", "-command:", "/c:", "/command:"))


def _collect_ps_arg_tokens(tokens: list[tuple[str, str, bool]], start_idx: int) -> list[tuple[str, str, bool]]:
    """Raccoglie i token argomento fino al primo separatore shell non quotato."""
    collected: list[tuple[str, str, bool]] = []
    for tok in tokens[start_idx:]:
        if not tok[2] and tok[1] in _SHELL_SEP_TOKENS:
            break
        collected.append(tok)
    return collected


def _format_ps_payload_tokens(arg_toks: list[tuple[str, str, bool]], prefix_arg: str = "") -> tuple[str, bool]:
    """Unisce gli argomenti multipli PowerShell o preserva il singolo token quotato."""
    if prefix_arg:
        parts = [prefix_arg, *(t[1] for t in arg_toks)]
        return (parts[0], False) if len(parts) == 1 else (" ".join(parts).strip(), True)
    if not arg_toks:
        return "", False
    if len(arg_toks) == 1:
        return arg_toks[0][0], False
    joined = " ".join(t[1] for t in arg_toks).strip()
    if joined.startswith("{") and joined.endswith("}"):
        joined = joined[1:-1].strip()
    return joined, True


def _advance_ps_payload_start(tokens: list[tuple[str, str, bool]], start_idx: int) -> tuple[int, str, bool]:
    """Avanza oltre i flag powershell/pwsh e restituisce (indice_arg, prefix_col, ok)."""
    i = start_idx
    while i < len(tokens):
        raw_t, unq_t, was_q = tokens[i]
        low_t = unq_t.rstrip(")}").lower()
        if not raw_t.startswith(('"', "'")) and _PS_COLON_CMD_RE.match(low_t):
            val = unq_t.split(":", 1)[1].strip()
            return (0, "", False) if val == "-" else (i + 1, val.strip("\"'"), True)
        if was_q or not low_t.startswith(("-", "/")):
            return i, "", True
        if low_t == "--" or _PS_CMD_FLAG_RE.match(low_t):
            return i + 1, "", True
        if _is_explicit_ps_cmd_or_file(low_t):
            return 0, "", False
        i += 2 if low_t in _PS_VALUE_FLAGS else 1
    return i, "", True


def extract_ps_command_payload(tokens: list[tuple[str, str, bool]], norm_verb_fn) -> tuple[str, bool]:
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


def extract_ps_positional_payload(tokens: list[tuple[str, str, bool]], norm_verb_fn) -> str:
    """Estrae il comando posizionale o -Command da powershell/pwsh (compatibilita)."""
    return extract_ps_command_payload(tokens, norm_verb_fn)[0]


def has_ps_stdin_flag_tokens(tokens: list[tuple[str, str, bool]], norm_verb_fn) -> bool:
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
        if was_q or not low_t.startswith(("-", "/")) or low_t == "--":
            return False
        i += 2 if low_t in _PS_VALUE_FLAGS else 1
    return False


def _iter_unquoted_char_positions(text: str, target_ch: str) -> list[int]:
    """Trova le posizioni non quotate di un carattere operatore (| o <) nella riga shell."""
    positions: list[int] = []
    in_q, idx, n = "", 0, len(text)
    while idx < n:
        ch = text[idx]
        if in_q == '"' and ((ch == "\\" and idx + 1 < n and text[idx + 1] in ('"', "\\")) or (ch == "`" and idx + 1 < n)):
            idx += 2
            continue
        if in_q:
            if ch == in_q:
                in_q = ""
        elif ch in ('"', "'"):
            in_q = ch
        elif ch == target_ch:
            positions.append(idx)
        idx += 1
    return positions


def _iter_unquoted_pipe_rhs(text: str) -> list[str]:
    """Estrae i lati destri delle pipe singole non quotate (ignorando ||)."""
    out: list[str] = []
    for pos in _iter_unquoted_char_positions(text, "|"):
        is_or = (pos > 0 and text[pos - 1] == "|") or (pos + 1 < len(text) and text[pos + 1] == "|")
        if not is_or:
            out.append(text[pos + 1 :].strip())
    return out


def has_stdin_shell_exec(cmd_text: str, split_fn, tokenize_fn, norm_verb_fn) -> bool:
    """Rileva pipe verso shell interattiva, redirezione stdin < o powershell -Command -."""
    for rhs in _iter_unquoted_pipe_rhs(cmd_text):
        first_seg = (split_fn(rhs) or [rhs])[0]
        toks = tokenize_fn(first_seg)
        if toks and _shell_verb_from_tokens(toks, norm_verb_fn)[1] in _STDIN_SHELL_VERBS:
            return True
    for seg in split_fn(cmd_text) or [cmd_text]:
        toks = tokenize_fn(seg)
        if not toks:
            continue
        _, verb = _shell_verb_from_tokens(toks, norm_verb_fn)
        if verb in ("powershell", "pwsh") and has_ps_stdin_flag_tokens(toks, norm_verb_fn):
            return True
        if verb in _STDIN_SHELL_VERBS and _iter_unquoted_char_positions(seg, "<"):
            return True
    return False
