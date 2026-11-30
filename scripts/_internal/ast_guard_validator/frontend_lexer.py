# -*- coding: utf-8 -*-
"""Lexer pure-stdlib per rimozione commenti JS/TS/CSS preservando regex e stringhe."""

from __future__ import annotations

from typing import List, Optional, Tuple

from _internal.ast_guard_validator.frontend_static_rules import _REGEX_PREFIX_KEYWORDS


def _consume_quoted_span(code: str, start: int, quote: str) -> Tuple[str, int]:
    """Legge una stringa quotata preservando escape e lunghezza righe."""
    chars = [code[start]]
    i = start + 1
    n = len(code)
    while i < n:
        ch = code[i]
        chars.append(ch)
        if ch == "\\" and i + 1 < n:
            chars.append(code[i + 1])
            i += 2
            continue
        i += 1
        if ch == quote:
            break
    return "".join(chars), i


def _consume_block_comment(code: str, start: int) -> Tuple[str, int]:
    """Salta un commento /* ... */ emettendo solo eventuali newline."""
    newlines: List[str] = []
    i = start + 2
    n = len(code)
    while i < n and not (code[i] == "*" and i + 1 < n and code[i + 1] == "/"):
        if code[i] == "\n":
            newlines.append("\n")
        i += 1
    return "".join(newlines), min(n, i + 2)


def _try_consume_regex_literal(code: str, start: int) -> Optional[Tuple[str, int]]:
    """Legge un literal regex /.../flags su singola riga rispettando escape e classi [...]."""
    n = len(code)
    j = start + 1
    in_class = False
    while j < n:
        ch = code[j]
        if ch in ("\n", "\r"):
            return None
        if ch == "\\":
            if j + 1 < n and code[j + 1] not in ("\n", "\r"):
                j += 2
                continue
            return None
        if ch == "[":
            in_class = True
        elif ch == "]" and in_class:
            in_class = False
        elif ch == "/" and not in_class:
            j += 1
            while j < n and code[j].isalpha():
                j += 1
            return code[start:j], j
        j += 1
    return None


def _consume_ident_or_num(code: str, start: int) -> Tuple[str, int, bool]:
    """Consuma identificatore o numero e indica se puo precedere un regex literal."""
    n = len(code)
    ch = code[start]
    j = start + 1
    if ch.isdigit():
        while j < n and (code[j].isalnum() or code[j] in (".", "_")):
            j += 1
        return code[start:j], j, False
    while j < n and (code[j].isalnum() or code[j] in ("_", "$")):
        j += 1
    word = code[start:j]
    return word, j, (word in _REGEX_PREFIX_KEYWORDS)


def _step_slash_token(
    code: str, i: int, is_css: bool, can_start_regex: bool
) -> Tuple[str, int, bool]:
    """Gestisce commenti /*...*/, // e literal regex /.../ a partire dall'indice i."""
    n = len(code)
    nxt = code[i + 1] if i + 1 < n else ""
    if nxt == "*":
        span, next_i = _consume_block_comment(code, i)
        return span, next_i, can_start_regex
    if not is_css and nxt == "/":
        nl = code.find("\n", i + 2)
        return "", (n if nl < 0 else nl), can_start_regex
    if not is_css and can_start_regex:
        matched = _try_consume_regex_literal(code, i)
        if matched is not None:
            return matched[0], matched[1], False
    return "/", i + 1, True


def _step_lexer_token(
    code: str, i: int, is_css: bool, can_start_regex: bool
) -> Tuple[str, int, bool]:
    """Avanza di un token lessicale restituendo (testo_emesso, nuovo_indice, can_start_regex)."""
    ch = code[i]
    if ch in ("'", '"', "`"):
        span, next_i = _consume_quoted_span(code, i, ch)
        return span, next_i, False
    if ch == "/":
        return _step_slash_token(code, i, is_css, can_start_regex)
    if ch.isalpha() or ch in ("_", "$") or ch.isdigit():
        return _consume_ident_or_num(code, i)
    next_ctx = can_start_regex if ch.isspace() else (ch not in (")", "]", "."))
    return ch, i + 1, next_ctx


def _strip_comments_preserve_lines(code: str, is_css: bool = False) -> str:
    """Rimuove commenti /* ... */ e // preservando stringhe, regex literal JS/TS e numeri di riga."""
    out: List[str] = []
    i = 0
    n = len(code)
    can_start_regex = True
    while i < n:
        piece, i, can_start_regex = _step_lexer_token(code, i, is_css, can_start_regex)
        if piece:
            out.append(piece)
    return "".join(out)
