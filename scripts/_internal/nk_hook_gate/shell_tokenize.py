"""Tokenizzazione lessicale shell/PowerShell (inclusi here-string @'/@\") e unwrap depth-checked per HookGateV2."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from _internal.nk_common.shell_utils import split_shell_segments
from _internal.nk_hook_gate.constants import (
    _CMD_C_WRAPPER_RE,
    _PS_COMMAND_WRAPPER_RE,
    _strip_wrapping_quotes,  # noqa: F401
)
from _internal.nk_hook_gate.constants_patterns import (
    extract_ps_command_payload,
    extract_ps_positional_payload,  # noqa: F401
)
from _internal.nk_hook_gate.shell_tokenize_helpers import (  # noqa: F401
    _clean_wrapped_inner,
    _deobfuscate_ps_backticks,
    _extract_balanced_parens,
    _extract_leading_quoted,
    _find_here_string_close,
    _has_unquoted_ps_backtick_obfuscation,
    _match_here_string_open,
    _norm_cmd_verb,
    _split_top_level_args,
    _step_leading_quote_char,
    _step_quoted_tok_char,
    _step_single_q,
)

_CMD_C_FLAGS = frozenset(("/c", "/k", "/r"))
_POSIX_SH_C_VERBS = frozenset(("bash", "sh", "zsh", "dash", "ksh", "ash"))
_ENV_VAL_FLAGS = frozenset(("-u", "--unset", "-c", "--chdir", "-a", "--argv0"))
_ENV_ASSIGN_TOK_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _consume_here_string_raw(cmd_str: str, idx: int, n: int) -> Optional[int]:
    if cmd_str[idx] != "@":
        return None
    hs = _match_here_string_open(cmd_str, idx)
    if hs is None:
        return None
    close_i = _find_here_string_close(cmd_str, hs[0], hs[1])
    return close_i if close_i != -1 else n


def _split_shell_segments(cmd_str: str) -> List[str]:
    """Divide il comando su separatori shell non quotati (| || && ; newline &) preservando here-string e 2>&1."""
    return split_shell_segments(
        cmd_str,
        here_string_consumer=_consume_here_string_raw,
        split_single_ampersand=True,
        ps_backtick_in_double=True,
    )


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
        if ch == "@" and (hs := _match_here_string_open(seg, idx)) is not None:
            close_i = _find_here_string_close(seg, hs[0], hs[1])
            if close_i == -1:
                return None
            unq.append(seg[hs[0] : close_i - 2])
            was_quoted, idx = True, close_i
            continue
        if ch in ("'", '"'):
            in_q, was_quoted, idx = ch, True, idx + 1
            continue
        unq.append(ch)
        idx += 1
    return None if in_q else (idx, (seg[start:idx], "".join(unq), was_quoted))


def _tokenize_shell_tokens(seg: str) -> Optional[List[Tuple[str, str, bool]]]:
    """Tokenizza una riga shell rispettando quote/here-string, restituendo (raw, unquoted, was_quoted) o None."""
    tokens, n, idx = [], len(seg), 0
    while idx < n:
        while idx < n and seg[idx].isspace():
            idx += 1
        if idx >= n:
            break
        tok_res = _consume_single_shell_tok(seg, idx, n)
        if tok_res is None:
            return None
        idx, tok = tok_res
        tokens.append(tok)
    return tokens


def _extract_cmd_c_quote_aware(chunk: str) -> str:
    """Estrae in modo quote-aware il payload dopo cmd /c|/k|/r evitando match falsi dentro argomenti quotati."""
    toks = _tokenize_shell_tokens(chunk)
    if not toks:
        return ""
    idx = 0
    while idx < len(toks) and toks[idx][1] in ("&", "(", "{", "$(", "@("):
        idx += 1
    if idx >= len(toks):
        return ""
    raw_v = toks[idx][1].lstrip("&({").rstrip(")}").strip("\"'")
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
        if low_t.startswith("/"):
            j += 1
            continue
        return ""
    return ""


def _skip_leading_meta_tokens(toks: List[Tuple[str, str, bool]]) -> int:
    """Salta i prefissi sintattici iniziali di shell prima del verbo di comando."""
    idx = 0
    while idx < len(toks) and toks[idx][1] in ("&", "(", "{", "$(", "@("):
        idx += 1
    return idx


def _extract_env_split_string(toks: List[Tuple[str, str, bool]], j: int, low_t: str, unq_t: str) -> Optional[str]:
    """Estrae il payload interno di env -S/--split-string mantenendo eventuali argomenti residui."""
    if low_t in ("-s", "--split-string"):
        if j + 1 >= len(toks):
            return ""
        inner = _clean_wrapped_inner(toks[j + 1][0])
        rest = " ".join(t[0] for t in toks[j + 2 :]).strip()
        return f"{inner} {rest}".strip() if rest else inner
    if low_t.startswith(("-s=", "--split-string=")):
        inner = _clean_wrapped_inner(unq_t.split("=", 1)[1])
        rest = " ".join(t[0] for t in toks[j + 1 :]).strip()
        return f"{inner} {rest}".strip() if rest else inner
    return None


def _env_flag_step(low_t: str, after_dd: bool) -> Tuple[int, bool]:
    """Calcola l'avanzamento dei token per i flag di env prima del comando target."""
    if low_t == "--":
        return 1, True
    if low_t in _ENV_VAL_FLAGS:
        return 2, after_dd
    if low_t.startswith("-"):
        return 1, after_dd
    return 0, after_dd


def _extract_env_wrapper(toks: Optional[List[Tuple[str, str, bool]]]) -> str:
    """Estrae il comando interno dopo env [-i|-u VAR|VAR=VAL|...] in modo quote-aware."""
    if not toks:
        return ""
    idx = _skip_leading_meta_tokens(toks)
    if idx >= len(toks) or _norm_cmd_verb(toks[idx][1]) != "env":
        return ""
    j, n, after_dd = idx + 1, len(toks), False
    while j < n:
        _, unq_t, was_q = toks[j]
        low_t = unq_t.lower()
        if not after_dd and not was_q:
            if (split_res := _extract_env_split_string(toks, j, low_t, unq_t)) is not None:
                return split_res
            step, after_dd = _env_flag_step(low_t, after_dd)
            if step > 0:
                j += step
                continue
        if not was_q and _ENV_ASSIGN_TOK_RE.match(unq_t):
            j += 1
            continue
        break
    return " ".join(t[0] for t in toks[j:]).strip() if j < n else ""


def _match_posix_sh_c_payload(toks: List[Tuple[str, str, bool]], j: int, unq_t: str, low_t: str) -> Optional[str]:
    """Estrae il payload di -c o --command per shell POSIX se presente al token corrente."""
    if low_t.startswith("--command="):
        return _clean_wrapped_inner(unq_t.split("=", 1)[1])
    if low_t == "--command" or (low_t.startswith("-") and not low_t.startswith("--") and "c" in low_t[1:]):
        return _clean_wrapped_inner(toks[j + 1][0]) if j + 1 < len(toks) else ""
    return None


def _extract_posix_sh_c_wrapper(toks: Optional[List[Tuple[str, str, bool]]]) -> str:
    """Estrae il payload di bash/sh/zsh/dash/ksh -c|-lc|--command."""
    if not toks:
        return ""
    idx = _skip_leading_meta_tokens(toks)
    if idx >= len(toks) or _norm_cmd_verb(toks[idx][1]) not in _POSIX_SH_C_VERBS:
        return ""
    j, n = idx + 1, len(toks)
    while j < n:
        _, unq_t, was_q = toks[j]
        low_t = unq_t.lower()
        if was_q or low_t == "--":
            break
        if (payload := _match_posix_sh_c_payload(toks, j, unq_t, low_t)) is not None:
            return payload
        if low_t in ("-o", "+o"):
            j += 2
            continue
        if low_t.startswith(("-", "+")):
            j += 1
            continue
        break
    return ""


def _append_ps_positional(chunk: str, text: str, found: List[str]) -> None:
    """Aggiunge il payload posizionale o multi-argomento PowerShell se non duplicato."""
    toks = _tokenize_shell_tokens(chunk)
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
    for cand in (cmd_inner, _extract_env_wrapper(toks_c), _extract_posix_sh_c_wrapper(toks_c)):
        _add_unique_inner(cand, orig_text, found)
    for rx in (_PS_COMMAND_WRAPPER_RE, _CMD_C_WRAPPER_RE):
        if rx is _CMD_C_WRAPPER_RE and (cmd_inner or toks_c is not None):
            continue
        m = rx.search(chunk)
        _add_unique_inner(_clean_wrapped_inner(m.group(1)) if m else "", orig_text, found)
    _append_ps_positional(chunk, orig_text, found)


def _unwrap_shell_once(text: str) -> List[str]:
    """Estrae un livello di comandi annidati da powershell -c, cmd /c, env, bash/sh -c o & {...}."""
    found: List[str] = []
    deobf = _deobfuscate_ps_backticks(text)
    for chunk in [deobf, *(s for s in _split_shell_segments(deobf) if s != deobf)]:
        _unwrap_single_chunk(chunk, text, found)
    for m_sb in re.finditer(r"(?<![>&])&(?!&)\s*\{([^{}]*)\}", deobf):
        if (sb_body := m_sb.group(1).strip()) and sb_body not in found:
            found.append(sb_body)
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
