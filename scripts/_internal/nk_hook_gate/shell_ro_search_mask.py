# [ROLE]: Leaf module for read-only shell search pattern masking and RO pipeline sink checks.
"""Mascheramento pattern di ricerca RO (rg/grep/findstr/git/Select-String) e sink pipeline."""

from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

from _internal.nk_hook_gate.constants import (
    _ARCHIVE_EXTRACT_RE,
    _CMD_WORD_WRITE_RE,
    _DESTRUCTIVE_GIT_RE,
    _DYNAMIC_PS_EXEC_RE,
    _GIT_BLOCKED_INSPECT_FLAGS,
    _GIT_BLOCKED_INSPECT_PREFIXES,
    _GIT_SAFE_GLOBAL_VAL_FLAGS,
    _GIT_SAFE_INSPECT_SUBS,
    _PIPE_WRITE_OR_EXEC_VERBS,
    _PS_CALL_WRITE_RE,
    _PS_FLAGS_WITH_ARG,
    _PS_RO_SEARCH_VERBS,
    _READONLY_SEARCH_CASE_VAL_FLAGS,
    _READONLY_SEARCH_VAL_FLAGS,
    _READONLY_SEARCH_VERBS,
    _is_cmd_switch_tok,
)
from _internal.nk_hook_gate.shell_parser import (
    _extract_archive_targets_segment,
    _extract_output_flag_targets_segment,
    _extract_redirection_targets_single,
    _norm_cmd_verb,
    _split_shell_segments,
    _tokenize_shell_tokens,
)
from _internal.nk_hook_gate.shell_redaction import (
    _scan_safe_ro_meta,
    _split_unquoted_single_pipes,
)


def _is_readonly_search_val_flag(unq_t: str, tl: str) -> bool:
    return unq_t in _READONLY_SEARCH_CASE_VAL_FLAGS or tl in _READONLY_SEARCH_VAL_FLAGS


def _find_shell_payload_idx(tokens: list[tuple[str, str, bool]], v0: str) -> int | None:
    i, n = 1, len(tokens)
    while 0 <= i < n:
        tl = tokens[i][1].lower()
        if (v0 == "cmd" and tl == "/c") or (
            v0 in ("powershell", "pwsh") and tl in ("-c", "-command")
        ):
            return i + 1
        if v0 in ("powershell", "pwsh") and tl in _PS_FLAGS_WITH_ARG:
            i += 2
            continue
        if tl.startswith("-") or (v0 == "cmd" and _is_cmd_switch_tok(tl)):
            i += 1
            continue
        return None
    return None


def _render_masked_tokens(
    tokens: list[tuple[str, str, bool]],
    mask_indices: Set[int],
    pref_masks: Dict[int, str],
    subcmd: str,
) -> str:
    if not mask_indices and not pref_masks:
        return subcmd
    return " ".join(
        pref_masks[i]
        if i in pref_masks
        else ("__SAFE_SEARCH_PAT__" if i in mask_indices else raw_t)
        for i, (raw_t, _, _) in enumerate(tokens)
    )


def _step_findstr_flag(
    i: int,
    n: int,
    v0: str,
    tl: str,
    mask_indices: Set[int],
    pref_masks: Dict[int, str],
) -> Optional[Tuple[int, bool]]:
    if v0 != "findstr":
        return None
    if tl.startswith("/c:"):
        pref_masks[i] = '/c:"__SAFE_SEARCH_PAT__"'
        return 1, True
    if tl == "/c" and i + 1 < n:
        mask_indices.add(i + 1)
        return 2, True
    if tl.startswith(("/g:", "/f:", "/d:")):
        return 1, False
    if tl in ("/g", "/f", "/d") and i + 1 < n:
        return 2, False
    return None


def _is_blocked_git_inspect_flag(i: int, n: int, tl: str) -> bool:
    return (
        (tl == "-c" and i + 1 < n)
        or tl in _GIT_BLOCKED_INSPECT_FLAGS
        or tl.startswith(_GIT_BLOCKED_INSPECT_PREFIXES)
    )


def _step_ro_search_flag(
    i: int,
    n: int,
    v0: str,
    unq_t: str,
    tl: str,
    mask_indices: Set[int],
    pref_masks: Dict[int, str],
) -> Optional[Tuple[int, bool]]:
    if tl in ("-e", "--regexp", "-pattern") and i + 1 < n:
        mask_indices.add(i + 1)
        return 2, True
    if tl.startswith(("--regexp=", "-pattern=", "-pattern:", "-e=")):
        sep = "=" if "=" in unq_t else ":"
        pref_masks[i] = unq_t.split(sep, 1)[0] + sep + "__SAFE_SEARCH_PAT__"
        return 1, True
    if (fs_res := _step_findstr_flag(i, n, v0, tl, mask_indices, pref_masks)) is not None:
        return fs_res
    if _is_readonly_search_val_flag(unq_t, tl):
        return 2, False
    if tl.startswith("-") or (v0 == "findstr" and len(tl) == 2 and tl.startswith("/")):
        return 1, False
    return None


def _find_git_inspect_sub(tokens: list[tuple[str, str, bool]]) -> Tuple[Optional[str], int]:
    i, n = 1, len(tokens)
    while 0 <= i < n:
        _, unq_t, _ = tokens[i]
        tl = unq_t.lower()
        if _is_blocked_git_inspect_flag(i, n, tl):
            return None, n
        if tl in _GIT_SAFE_GLOBAL_VAL_FLAGS or unq_t == "-C":
            i += 2
        elif tl.startswith(("-c=", "-C", "--git-dir=", "--work-tree=", "--attr-source=", "-")):
            i += 1
        else:
            return (tl if tl in _GIT_SAFE_INSPECT_SUBS else None), i + 1
    return None, n


def _step_git_log_diff_show(
    i: int,
    n: int,
    tl: str,
    unq_t: str,
    mask_indices: Set[int],
    pref_masks: Dict[int, str],
) -> int:
    if (unq_t in ("-S", "-G") or tl == "--grep") and i + 1 < n:
        mask_indices.add(i + 1)
        return 2
    if tl.startswith("--grep=") or (len(unq_t) > 2 and unq_t[:2] in ("-S", "-G")):
        pref_masks[i] = (
            "--grep=__SAFE_SEARCH_PAT__"
            if tl.startswith("--grep=")
            else unq_t[:2] + "__SAFE_SEARCH_PAT__"
        )
    return 1


def _step_git_grep(
    i: int,
    n: int,
    tl: str,
    unq_t: str,
    flags: List[bool],
    mask_indices: Set[int],
    pref_masks: Dict[int, str],
) -> int:
    if tl in ("-e", "--regexp") and i + 1 < n:
        mask_indices.add(i + 1)
        flags[0] = True
        return 2
    if tl.startswith(("--regexp=", "-e=")) or (len(unq_t) > 2 and tl.startswith("-e")):
        pref_masks[i] = "-e__SAFE_SEARCH_PAT__"
        flags[0] = True
    elif not tl.startswith("-") and not flags[0] and not flags[1]:
        mask_indices.add(i)
        flags[1] = True
    return 1


def _mask_shell_wrapped_search(tokens: list[tuple[str, str, bool]], v0: str, subcmd: str) -> str:
    n = len(tokens)
    payload_idx = _find_shell_payload_idx(tokens, v0)
    if payload_idx is None or payload_idx >= n:
        return subcmd
    inner_cmd = (
        tokens[payload_idx][1]
        if payload_idx == n - 1
        else " ".join(raw for raw, _, _ in tokens[payload_idx:])
    )
    inner_segs = _split_shell_segments(inner_cmd)
    if len(inner_segs) != 1:
        return subcmd
    masked_inner = _strip_readonly_search_patterns(inner_segs[0])
    if masked_inner == inner_segs[0]:
        return subcmd
    prefix = " ".join(raw for raw, _, _ in tokens[:payload_idx])
    return f"{prefix} {masked_inner}".strip()


def _mask_ro_search_tokens(tokens: list[tuple[str, str, bool]], v0: str, subcmd: str) -> str:
    if any(
        u.lower() in ("--pre", "--hostname-bin")
        or u.lower().startswith(("--pre=", "--hostname-bin="))
        for _, u, _ in tokens[1:]
    ):
        return subcmd
    mask_indices: Set[int] = set()
    pref_masks: Dict[int, str] = {}
    i, n, has_explicit_pat, pos_masked, after_dd = 1, len(tokens), False, False, False
    while 0 <= i < n:
        _, unq_t, _ = tokens[i]
        tl = unq_t.lower()
        if not after_dd and unq_t == "--":
            after_dd, i = True, i + 1
            continue
        if (
            not after_dd
            and (step_res := _step_ro_search_flag(i, n, v0, unq_t, tl, mask_indices, pref_masks))
            is not None
        ):
            step, is_exp = step_res
            has_explicit_pat = has_explicit_pat or is_exp
            i += step
            continue
        if not has_explicit_pat and not pos_masked:
            mask_indices.add(i)
            pos_masked = True
        i += 1
    return _render_masked_tokens(tokens, mask_indices, pref_masks, subcmd)


def _mask_git_inspect_tokens(tokens: list[tuple[str, str, bool]], subcmd: str) -> str:
    git_sub, i = _find_git_inspect_sub(tokens)
    if git_sub is None:
        return subcmd
    mask_indices: Set[int] = set()
    pref_masks: Dict[int, str] = {}
    n, after_dd, flags = len(tokens), False, [False, False]
    while 0 <= i < n:
        _, unq_t, _ = tokens[i]
        tl = unq_t.lower()
        if not after_dd and unq_t == "--":
            after_dd, i = True, i + 1
            continue
        if not after_dd and git_sub in ("log", "diff", "show"):
            i += _step_git_log_diff_show(i, n, tl, unq_t, mask_indices, pref_masks)
        elif not after_dd and git_sub == "grep":
            i += _step_git_grep(i, n, tl, unq_t, flags, mask_indices, pref_masks)
        else:
            i += 1
    return _render_masked_tokens(tokens, mask_indices, pref_masks, subcmd)


def _dispatch_ro_search_mask(tokens: list[tuple[str, str, bool]], v0: str, subcmd: str) -> str:
    if v0 in _READONLY_SEARCH_VERBS:
        return _mask_ro_search_tokens(tokens, v0, subcmd)
    if v0 == "git":
        return _mask_git_inspect_tokens(tokens, subcmd)
    if v0 in ("powershell", "pwsh", "cmd"):
        return _mask_shell_wrapped_search(tokens, v0, subcmd)
    return subcmd


def _strip_single_readonly_search(subcmd: str) -> str:
    if (
        not subcmd
        or not subcmd.strip()
        or _DESTRUCTIVE_GIT_RE.search(subcmd)
        or _extract_redirection_targets_single(subcmd)
    ):
        return subcmd
    tokens = _tokenize_shell_tokens(subcmd)
    if not tokens or tokens[0][1].startswith(("$", "&", ".")):
        return subcmd
    v0 = _norm_cmd_verb(tokens[0][1])
    if not _scan_safe_ro_meta(
        subcmd, allow_pipe=False, allow_quoted_backtick=(v0 in _PS_RO_SEARCH_VERBS)
    ):
        return subcmd
    return _dispatch_ro_search_mask(tokens, v0, subcmd)


def _stage_has_write_sink(stage: str, v0: str) -> bool:
    if (
        v0 in _PIPE_WRITE_OR_EXEC_VERBS
        or _extract_redirection_targets_single(stage)
        or _DESTRUCTIVE_GIT_RE.search(stage)
    ):
        return True
    if _extract_output_flag_targets_segment(stage) or _extract_archive_targets_segment(stage):
        return True
    low = stage.replace("\\", "/").lower()
    return bool(
        _CMD_WORD_WRITE_RE.search(low)
        or _PS_CALL_WRITE_RE.search(low)
        or _DYNAMIC_PS_EXEC_RE.search(stage)
        or _ARCHIVE_EXTRACT_RE.search(stage)
    )


def _is_pure_ro_search_segment(seg: str) -> bool:
    """
    True se seg e un singolo cmdlet/tool di ricerca RO privo di redirezioni, output flag o sink.
    """
    if (
        not seg
        or not seg.strip()
        or _DESTRUCTIVE_GIT_RE.search(seg)
        or _extract_redirection_targets_single(seg)
    ):
        return False
    tokens = _tokenize_shell_tokens(seg)
    if not tokens:
        return False
    first_idx = 1 if len(tokens) > 1 and tokens[0][1] == "&" else 0
    _, unq0, _ = tokens[first_idx]
    v0 = _norm_cmd_verb(unq0)
    if unq0.startswith(("$", ".")) or v0 not in _READONLY_SEARCH_VERBS:
        return False
    if any(
        u.lower() in ("--pre", "--hostname-bin")
        or u.lower().startswith(("--pre=", "--hostname-bin="))
        for _, u, _ in tokens[first_idx + 1 :]
    ):
        return False
    return (
        _scan_safe_ro_meta(seg, allow_pipe=False, allow_quoted_backtick=(v0 in _PS_RO_SEARCH_VERBS))
        and not _extract_output_flag_targets_segment(seg)
        and not _extract_archive_targets_segment(seg)
    )


def _mask_pipeline_stage(st: str) -> Tuple[Optional[str], bool]:
    if _extract_redirection_targets_single(st) or _DESTRUCTIVE_GIT_RE.search(st):
        return None, False
    toks = _tokenize_shell_tokens(st)
    if not toks:
        return None, False
    v0 = _norm_cmd_verb(toks[0][1])
    if v0 in _READONLY_SEARCH_VERBS or v0 == "git":
        masked_st = _strip_single_readonly_search(st)
        is_ro = v0 in _READONLY_SEARCH_VERBS and (masked_st != st or _is_pure_ro_search_segment(st))
        return masked_st, is_ro
    if _stage_has_write_sink(st, v0) or not _scan_safe_ro_meta(
        st, allow_pipe=False, allow_quoted_backtick=False
    ):
        return None, False
    return st, False


def _strip_readonly_search_patterns(subcmd: str) -> str:
    """
    Maschera i pattern read-only in un segmento singolo o in ogni segmento di pipeline RO attorno a
    '|'.
    """
    if not subcmd or not subcmd.strip() or _DESTRUCTIVE_GIT_RE.search(subcmd):
        return subcmd
    stages = _split_unquoted_single_pipes(subcmd)
    if stages is None:
        return subcmd
    if len(stages) == 1:
        return _strip_single_readonly_search(subcmd)
    masked_stages: List[str] = []
    saw_search = False
    for st in stages:
        masked_st, is_ro = _mask_pipeline_stage(st)
        if masked_st is None:
            return subcmd
        saw_search = saw_search or is_ro
        masked_stages.append(masked_st)
    return " | ".join(masked_stages) if saw_search else subcmd


__all__ = [
    "_find_git_inspect_sub",
    "_find_shell_payload_idx",
    "_is_blocked_git_inspect_flag",
    "_is_pure_ro_search_segment",
    "_is_readonly_search_val_flag",
    "_mask_git_inspect_tokens",
    "_mask_pipeline_stage",
    "_mask_ro_search_tokens",
    "_mask_shell_wrapped_search",
    "_render_masked_tokens",
    "_stage_has_write_sink",
    "_step_findstr_flag",
    "_step_git_grep",
    "_step_git_log_diff_show",
    "_step_ro_search_flag",
    "_strip_readonly_search_patterns",
    "_strip_single_readonly_search",
]
