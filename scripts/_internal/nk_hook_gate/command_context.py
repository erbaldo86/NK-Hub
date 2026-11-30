"""Contesto lessicale unificato CommandContext pure-stdlib (-S, zero cicli) per HookGateV2."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple

from _internal.nk_hook_gate.shell_tokenize import (
    _deobfuscate_ps_backticks,
    _split_shell_segments,
    _tokenize_shell_tokens,
    _unwrap_shell_subcommands_ex,
)

_SHELL_HAZARD_CHARS = (";", "|", "&", "<", ">", "`", "$", "(", ")", "{", "}", "\n", "\r")


def _is_escaped_dquote_at(text: str, i: int, n: int) -> bool:
    return text[i] == "\\" and i + 1 < n and text[i + 1] == '"'


def _step_single_q_dquote(text: str, i: int, n: int) -> Tuple[int, bool]:
    step = 2 if (text[i] == "'" and i + 1 < n and text[i + 1] == "'") else 1
    return i + step, not (text[i] == "'" and step == 1)


def _advance_dquote_hazard_step(
    text: str, i: int, n: int, in_s: bool, ps_in_d: bool, px_in_d: bool,
) -> Tuple[int, bool, bool, bool, bool]:
    """Avanza di un passo lo stato quote duale PowerShell/POSIX restituendo eventuale divergenza."""
    ch = text[i]
    if in_s:
        nxt_i, nxt_s = _step_single_q_dquote(text, i, n)
        return nxt_i, nxt_s, ps_in_d, px_in_d, False
    if ch == "'" and not ps_in_d and not px_in_d:
        return i + 1, True, ps_in_d, px_in_d, False
    if _is_escaped_dquote_at(text, i, n):
        next_ps = not ps_in_d
        return i + 2, in_s, next_ps, px_in_d, bool(px_in_d and (next_ps != px_in_d))
    if ch == '"':
        return i + 1, in_s, (not ps_in_d), (not px_in_d), False
    return i + 1, in_s, ps_in_d, px_in_d, bool((ps_in_d != px_in_d) and ch in _SHELL_HAZARD_CHARS)


def _has_ps_posix_dquote_hazard(text: str) -> bool:
    """Rileva ambiguità di quote \\\" dove la lettura POSIX e PowerShell divergono su operatori shell."""
    if '\\"' not in text:
        return False
    in_s, ps_in_d, px_in_d = False, False, False
    i, n, diverged = 0, len(text), False
    while i < n:
        i, in_s, ps_in_d, px_in_d, step_div = _advance_dquote_hazard_step(text, i, n, in_s, ps_in_d, px_in_d)
        diverged = diverged or step_div
    if ps_in_d != px_in_d:
        return True
    return diverged and any(h in text for h in (";", "|", "&", ">", "<", "$(", "`"))


def _view_has_unbalanced_quotes(view: str) -> bool:
    """Verifica il bilanciamento quote per ogni segmento di una singola view."""
    if not view or not view.strip():
        return False
    segs = _split_shell_segments(view)
    if not segs:
        return True
    for seg in segs:
        if seg.strip() and _tokenize_shell_tokens(seg) is None:
            return True
    return _has_ps_posix_dquote_hazard(view)


@dataclass(frozen=True, slots=True)
class CommandContext:
    """Vista immutabile multi-stadio (raw, deobf, unwrapped, segments) di un comando shell."""

    raw: str
    deobf: str
    unwrapped: Tuple[str, ...]
    all_views: Tuple[str, ...]
    top_segments: Tuple[str, ...]
    all_segments: Tuple[str, ...]
    any_unbalanced_quotes: bool
    unwrap_depth_exceeded: bool


def _collect_views_and_segments(
    raw: str, deobf: str, unwrapped: Tuple[str, ...],
) -> Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]:
    """Costruisce tuple deduplicate di viste e segmenti shell per CommandContext."""
    views_list: List[str] = [raw]
    for cand in (deobf, *unwrapped):
        if cand not in views_list:
            views_list.append(cand)
    all_views = tuple(views_list)
    top_segs = tuple(s for s in (_split_shell_segments(deobf) or ([deobf] if deobf.strip() else [])) if s.strip())
    all_segs_list: List[str] = []
    seen_segs: set[str] = set()
    for view in all_views:
        for seg in _split_shell_segments(view) or ([view] if view.strip() else []):
            if seg.strip() and seg not in seen_segs:
                seen_segs.add(seg)
                all_segs_list.append(seg)
    return all_views, top_segs, tuple(all_segs_list)


def build_command_context(raw_cmd: str, max_depth: int = 4) -> CommandContext:
    """Costruisce CommandContext dopo eventuale promozione target->cmd tracciando quote e depth."""
    raw = str(raw_cmd or "")
    deobf = _deobfuscate_ps_backticks(raw)
    unwrapped_list, depth_exceeded = _unwrap_shell_subcommands_ex(raw, max_depth=max_depth)
    unwrapped = tuple(unwrapped_list)
    all_views, top_segs, all_segments = _collect_views_and_segments(raw, deobf, unwrapped)
    any_unbal = any(_view_has_unbalanced_quotes(v) for v in all_views) or any(
        _tokenize_shell_tokens(seg) is None for seg in all_segments
    )
    return CommandContext(
        raw=raw,
        deobf=deobf,
        unwrapped=unwrapped,
        all_views=all_views,
        top_segments=top_segs,
        all_segments=all_segments,
        any_unbalanced_quotes=any_unbal,
        unwrap_depth_exceeded=depth_exceeded,
    )
