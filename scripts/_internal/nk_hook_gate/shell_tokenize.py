"""Tokenizzazione lessicale shell/PowerShell e bilanciamento parentesi per HookGateV2."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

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
    _has_unquoted_ps_backtick_obfuscation,
    _norm_cmd_verb,
    _split_top_level_args,
    _step_leading_quote_char,
    _step_quoted_tok_char,
    _step_single_q,
)


def _split_shell_segments(cmd_str: str) -> List[str]:
    """Divide il comando su separatori shell non quotati (| || && ; newline &) preservando 2>&1."""
    if not cmd_str:
        return []
    segments: List[str] = []
    curr: List[str] = []
    in_single = False
    in_double = False
    idx = 0
    n = len(cmd_str)
    while idx < n:
        ch = cmd_str[idx]
        if in_single:
            nxt, in_single = _step_single_q(cmd_str, idx, n)
            curr.append(cmd_str[idx:nxt])
            idx = nxt
            continue
        if in_double:
            curr.append(ch)
            if ch == "\\" and idx + 1 < n and cmd_str[idx + 1] in ('"', "\\"):
                curr.append(cmd_str[idx + 1])
                idx += 2
                continue
            if ch == "`" and idx + 1 < n:
                curr.append(cmd_str[idx + 1])
                idx += 2
                continue
            if ch == '"':
                in_double = False
            idx += 1
            continue
        if ch == "'":
            in_single = True
            curr.append(ch)
            idx += 1
            continue
        if ch == '"':
            in_double = True
            curr.append(ch)
            idx += 1
            continue
        if ch in (";", "\n", "\r"):
            seg = "".join(curr).strip()
            if seg:
                segments.append(seg)
            curr = []
            idx += 1
            continue
        if ch == "|":
            seg = "".join(curr).strip()
            if seg:
                segments.append(seg)
            curr = []
            idx += 2 if (idx + 1 < n and cmd_str[idx + 1] == "|") else 1
            continue
        if ch == "&":
            prev_ch = cmd_str[idx - 1] if idx > 0 else ""
            if prev_ch in (">", "<"):
                curr.append(ch)
                idx += 1
                continue
            if idx + 1 < n and cmd_str[idx + 1] == "&":
                seg = "".join(curr).strip()
                if seg:
                    segments.append(seg)
                curr = []
                idx += 2
                continue
            seg = "".join(curr).strip()
            if seg:
                segments.append(seg)
            curr = ["&"]
            idx += 1
            continue
        curr.append(ch)
        idx += 1
    tail = "".join(curr).strip()
    if tail:
        segments.append(tail)
    return segments


def _tokenize_shell_tokens(seg: str) -> Optional[List[Tuple[str, str, bool]]]:
    """Tokenizza una riga shell rispettando le quote e restituendo (raw, unquoted, was_quoted) o None."""
    tokens, n, idx = [], len(seg), 0
    while idx < n:
        while idx < n and seg[idx].isspace():
            idx += 1
        if idx >= n:
            break
        start, unq, was_quoted, in_q = idx, [], False, ""
        while idx < n:
            ch = seg[idx]
            if in_q:
                idx, in_q = _step_quoted_tok_char(seg, idx, n, in_q, unq)
                continue
            if ch.isspace():
                break
            if ch in ("'", '"'):
                in_q, was_quoted = ch, True
                idx += 1
                continue
            unq.append(ch)
            idx += 1
        if in_q:
            return None
        tokens.append((seg[start:idx], "".join(unq), was_quoted))
    return tokens


def _append_ps_positional(chunk: str, text: str, found: List[str]) -> None:
    """Aggiunge il payload posizionale o multi-argomento PowerShell se non duplicato."""
    toks = _tokenize_shell_tokens(chunk)
    pos_raw, is_multi = extract_ps_command_payload(toks, _norm_cmd_verb) if toks else ("", False)
    pos_inner = pos_raw if is_multi else _clean_wrapped_inner(pos_raw)
    if pos_inner and pos_inner != text and pos_inner not in found:
        found.append(pos_inner)


def _unwrap_shell_once(text: str) -> List[str]:
    """Estrae un livello di comandi annidati da powershell -c, cmd /c o scriptblock & {...}."""
    found: List[str] = []
    deobf = _deobfuscate_ps_backticks(text)
    targets = [deobf, *(s for s in _split_shell_segments(deobf) if s != deobf)]
    for chunk in targets:
        for rx in (_PS_COMMAND_WRAPPER_RE, _CMD_C_WRAPPER_RE):
            m = rx.search(chunk)
            inner = _clean_wrapped_inner(m.group(1)) if m else ""
            if inner and inner != text and inner not in found:
                found.append(inner)
        _append_ps_positional(chunk, text, found)
    for m_sb in re.finditer(r"(?<![>&])&(?!&)\s*\{([^{}]*)\}", deobf):
        sb_body = m_sb.group(1).strip()
        if sb_body and sb_body not in found:
            found.append(sb_body)
    return found


def _unwrap_shell_subcommands(cmd_str: str) -> List[str]:
    """Estrae ricorsivamente (fino a 4 livelli) comandi annidati powershell -c, cmd /c e & {...}."""
    subcommands: List[str] = []
    seen = {cmd_str}
    frontier = [cmd_str]
    for _ in range(4):
        candidates = [i for cur in frontier for i in _unwrap_shell_once(cur)]
        next_frontier = [i for i in dict.fromkeys(candidates) if i not in seen]
        if not next_frontier:
            break
        seen.update(next_frontier)
        subcommands.extend(next_frontier)
        frontier = next_frontier
    return subcommands
