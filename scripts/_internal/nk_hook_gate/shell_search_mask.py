# -*- coding: utf-8 -*-
"""Mascheramento pattern read-only (rg/grep/findstr/Select-String/git) e pipeline RO senza sink."""

from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

from _internal.nk_hook_gate.constants import _ARCHIVE_EXTRACT_RE, _CMD_WORD_WRITE_RE, _DESTRUCTIVE_GIT_RE, _DYNAMIC_PS_EXEC_RE, _PS_CALL_WRITE_RE
from _internal.nk_hook_gate.shell_ast_paths import _PS_FLAGS_WITH_ARG  # noqa: F401
from _internal.nk_hook_gate.shell_parser import (
    _extract_archive_targets_segment,
    _extract_output_flag_targets_segment,
    _extract_redirection_targets_single,
    _norm_cmd_verb,
    _split_shell_segments,
    _tokenize_shell_tokens,
)
from _internal.nk_hook_gate.shell_search_helpers import (  # noqa: F401
    _GIT_SAFE_GLOBAL_VAL_FLAGS,
    _GIT_SAFE_INSPECT_SUBS,
    _READONLY_SEARCH_CASE_VAL_FLAGS,
    _READONLY_SEARCH_VAL_FLAGS,
    _append_opt,
    _find_git_inspect_sub,
    _find_shell_payload_idx,
    _is_dq_unsafe_sub,
    _is_readonly_search_val_flag,
    _is_safe_unquoted_ro_ch,
    _render_masked_tokens,
    _scan_safe_ro_meta,
    _split_unquoted_single_pipes,
    _step_dq_quote,
    _step_git_grep,
    _step_git_log_diff_show,
    _step_ro_search_flag,
    _step_sq_quote,
)

_READONLY_SEARCH_VERBS = frozenset(("rg", "ripgrep", "grep", "egrep", "fgrep", "ag", "findstr", "select-string", "sls"))
_PS_RO_SEARCH_VERBS = frozenset(("select-string", "sls"))
_PIPE_WRITE_OR_EXEC_VERBS = frozenset((
    "out-file", "set-content", "add-content", "tee-object", "tee", "set-item", "remove-item", "copy-item", "move-item", "new-item", "clear-content", "rename-item",
    "export-csv", "export-clixml", "start-process", "start-transcript", "saps", "si", "ri", "ni", "cli", "cpi", "mi", "rni", "sc", "ac", "rm", "del", "erase", "rd", "rmdir",
    "cp", "mv", "copy", "move", "ren", "rename", "mkdir", "md", "robocopy", "xcopy", "mklink", "powershell", "pwsh", "cmd", "%comspec%", "bash", "sh", "zsh", "dash", "ksh",
    "python", "python3", "py", "pythonw", "pyw", "env", "iex", "icm", "invoke-expression", "invoke-command", "foreach-object", "foreach", "%", "curl", "wget", "iwr", "irm",
    "tar", "unzip", "7z", "7za", "expand-archive",
))


def _mask_shell_wrapped_search(tokens: list[tuple[str, str, bool]], v0: str, subcmd: str) -> str:
    n = len(tokens)
    payload_idx = _find_shell_payload_idx(tokens, v0)
    if payload_idx is None or payload_idx >= n:
        return subcmd
    inner_cmd = tokens[payload_idx][1] if payload_idx == n - 1 else " ".join(raw for raw, _, _ in tokens[payload_idx:])
    inner_segs = _split_shell_segments(inner_cmd)
    if len(inner_segs) != 1:
        return subcmd
    masked_inner = _strip_readonly_search_patterns(inner_segs[0])
    if masked_inner == inner_segs[0]:
        return subcmd
    prefix = " ".join(raw for raw, _, _ in tokens[:payload_idx])
    return f"{prefix} {masked_inner}".strip()


def _mask_ro_search_tokens(tokens: list[tuple[str, str, bool]], v0: str, subcmd: str) -> str:
    if any(u.lower() in ("--pre", "--hostname-bin") or u.lower().startswith(("--pre=", "--hostname-bin=")) for _, u, _ in tokens[1:]):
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
        if not after_dd and (step_res := _step_ro_search_flag(i, n, v0, unq_t, tl, mask_indices, pref_masks)) is not None:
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


def _strip_single_readonly_search(subcmd: str) -> str:
    if not subcmd or not subcmd.strip() or _DESTRUCTIVE_GIT_RE.search(subcmd) or _extract_redirection_targets_single(subcmd):
        return subcmd
    tokens = _tokenize_shell_tokens(subcmd)
    if not tokens:
        return subcmd
    _, unq0, _ = tokens[0]
    if unq0.startswith(("$", "&", ".")):
        return subcmd
    v0 = _norm_cmd_verb(unq0)
    if not _scan_safe_ro_meta(subcmd, allow_pipe=False, allow_quoted_backtick=(v0 in _PS_RO_SEARCH_VERBS)):
        return subcmd
    if v0 in _READONLY_SEARCH_VERBS:
        return _mask_ro_search_tokens(tokens, v0, subcmd)
    if v0 == "git":
        return _mask_git_inspect_tokens(tokens, subcmd)
    if v0 in ("powershell", "pwsh", "cmd"):
        return _mask_shell_wrapped_search(tokens, v0, subcmd)
    return subcmd


def _stage_has_write_sink(stage: str, v0: str) -> bool:
    if v0 in _PIPE_WRITE_OR_EXEC_VERBS or _extract_redirection_targets_single(stage) or _DESTRUCTIVE_GIT_RE.search(stage):
        return True
    if _extract_output_flag_targets_segment(stage) or _extract_archive_targets_segment(stage):
        return True
    low = stage.replace("\\", "/").lower()
    return bool(_CMD_WORD_WRITE_RE.search(low) or _PS_CALL_WRITE_RE.search(low) or _DYNAMIC_PS_EXEC_RE.search(stage) or _ARCHIVE_EXTRACT_RE.search(stage))


def _is_pure_ro_search_segment(seg: str) -> bool:
    """True se seg e un singolo cmdlet/tool di ricerca RO privo di redirezioni, output flag o sink."""
    if not seg or not seg.strip() or _DESTRUCTIVE_GIT_RE.search(seg) or _extract_redirection_targets_single(seg):
        return False
    tokens = _tokenize_shell_tokens(seg)
    if not tokens:
        return False
    first_idx = 1 if len(tokens) > 1 and tokens[0][1] == "&" else 0
    _, unq0, _ = tokens[first_idx]
    if unq0.startswith(("$", ".")):
        return False
    v0 = _norm_cmd_verb(unq0)
    if v0 not in _READONLY_SEARCH_VERBS:
        return False
    if any(u.lower() in ("--pre", "--hostname-bin") or u.lower().startswith(("--pre=", "--hostname-bin=")) for _, u, _ in tokens[first_idx + 1 :]):
        return False
    if not _scan_safe_ro_meta(seg, allow_pipe=False, allow_quoted_backtick=(v0 in _PS_RO_SEARCH_VERBS)):
        return False
    return not _extract_output_flag_targets_segment(seg) and not _extract_archive_targets_segment(seg)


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
    if _stage_has_write_sink(st, v0) or not _scan_safe_ro_meta(st, allow_pipe=False, allow_quoted_backtick=False):
        return None, False
    return st, False


def _strip_readonly_search_patterns(subcmd: str) -> str:
    """Maschera i pattern read-only in un segmento singolo o in ogni segmento di pipeline RO attorno a '|'."""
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
