# -*- coding: utf-8 -*-
"""Helper di scansione quote, split pipeline e token stepping per shell_search_mask."""

from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

from _internal.nk_hook_gate.shell_ast_paths import _PS_FLAGS_WITH_ARG

_READONLY_SEARCH_VAL_FLAGS = frozenset((
    "-f", "--file", "-path", "-literalpath", "-filter", "-inputobject", "-culture", "-g", "--glob",
    "-t", "--type", "--type-not", "--after-context", "--before-context", "--context", "-m", "--max-count",
    "--max-depth", "-j", "--threads", "--encoding", "-e-file", "--color", "-exclude", "-include",
    "-context", "-encoding", "--sort", "--sortr", "--max-columns", "--iglob",
))
_READONLY_SEARCH_CASE_VAL_FLAGS = frozenset(("-A", "-B", "-C"))
_GIT_SAFE_INSPECT_SUBS = frozenset(("grep", "log", "show", "diff", "status", "ls-files"))
_GIT_SAFE_GLOBAL_VAL_FLAGS = frozenset(("--git-dir", "--work-tree", "--attr-source"))
_GIT_BLOCKED_INSPECT_FLAGS = frozenset(("--config-env", "--exec-path", "--upload-pack"))
_GIT_BLOCKED_INSPECT_PREFIXES = ("--config-env=", "--exec-path=", "--upload-pack=")


def _is_readonly_search_val_flag(unq_t: str, tl: str) -> bool:
    return unq_t in _READONLY_SEARCH_CASE_VAL_FLAGS or tl in _READONLY_SEARCH_VAL_FLAGS


def _append_opt(out: Optional[List[str]], val: str) -> None:
    if out is not None:
        out.append(val)


def _is_dq_unsafe_sub(text: str, idx: int, ch: str) -> bool:
    if idx + 1 >= len(text):
        return False
    nxt = text[idx + 1]
    return (ch == "$" and nxt in ("(", "{")) or (ch in ("<", ">") and nxt == "(")


def _step_sq_quote(text: str, idx: int, out: Optional[List[str]]) -> Tuple[int, str]:
    ch = text[idx]
    _append_opt(out, ch)
    if ch != "'":
        return idx + 1, "'"
    if idx + 1 < len(text) and text[idx + 1] == "'":
        _append_opt(out, "'")
        return idx + 2, "'"
    return idx + 1, ""


def _step_dq_quote(text: str, idx: int, allow_bt: bool, check_sub: bool, out: Optional[List[str]]) -> Tuple[int, str, bool]:
    ch, n = text[idx], len(text)
    _append_opt(out, ch)
    if ch == "\\" and idx + 1 < n and text[idx + 1] in ('"', "\\"):
        _append_opt(out, text[idx + 1])
        return idx + 2, '"', True
    if ch == "`":
        if not allow_bt:
            return idx, '"', False
        if idx + 1 < n:
            _append_opt(out, text[idx + 1])
            return idx + 2, '"', True
        return idx + 1, '"', True
    if check_sub and _is_dq_unsafe_sub(text, idx, ch):
        return idx, '"', False
    return idx + 1, ("" if ch == '"' else '"'), True


def _is_safe_unquoted_ro_ch(text: str, idx: int, ch: str, allow_pipe: bool) -> bool:
    if ch in (";", "&", "<", ">", "`", "(", ")", "{", "}"):
        return False
    if ch == "|" and (not allow_pipe or (idx + 1 < len(text) and text[idx + 1] == "|")):
        return False
    return not (ch == "$" and idx + 1 < len(text) and text[idx + 1] in ("(", "{"))


def _scan_safe_ro_meta(text: str, *, allow_pipe: bool = False, allow_quoted_backtick: bool = False) -> bool:
    """Verifica quote bilanciate e assenza di meta-operatori/esecuzioni pericolose (consentendo pipe se richiesto)."""
    in_q, idx, n = "", 0, len(text)
    while 0 <= idx < n:
        ch = text[idx]
        if ch in ("\n", "\r"):
            return False
        if in_q == "'":
            idx, in_q = _step_sq_quote(text, idx, None)
            continue
        if in_q == '"':
            idx, in_q, ok = _step_dq_quote(text, idx, allow_quoted_backtick, True, None)
            if not ok:
                return False
            continue
        if ch in ("'", '"'):
            in_q = ch
        elif not _is_safe_unquoted_ro_ch(text, idx, ch, allow_pipe):
            return False
        idx += 1
    return in_q == ""


def _split_unquoted_single_pipes(cmd: str) -> Optional[List[str]]:
    """Divide una pipeline solo su '|' singolo non quotato; None se presenti '||', ';', '&&', '&' o newline."""
    stages: List[str] = []
    curr: List[str] = []
    in_q, idx, n = "", 0, len(cmd)
    while 0 <= idx < n:
        ch = cmd[idx]
        if ch in ("\n", "\r") or (not in_q and ch in (";", "&")):
            return None
        if in_q == "'":
            idx, in_q = _step_sq_quote(cmd, idx, curr)
            continue
        if in_q == '"':
            idx, in_q, _ = _step_dq_quote(cmd, idx, True, False, curr)
            continue
        if ch == "|":
            if (idx + 1 < n and cmd[idx + 1] == "|") or not (seg := "".join(curr).strip()):
                return None
            stages.append(seg)
            curr, idx = [], idx + 1
            continue
        if ch in ("'", '"'):
            in_q = ch
        curr.append(ch)
        idx += 1
    if in_q or not (tail := "".join(curr).strip()):
        return None
    stages.append(tail)
    return stages


def _find_shell_payload_idx(tokens: list[tuple[str, str, bool]], v0: str) -> int | None:
    i, n = 1, len(tokens)
    while 0 <= i < n:
        tl = tokens[i][1].lower()
        if (v0 == "cmd" and tl == "/c") or (v0 in ("powershell", "pwsh") and tl in ("-c", "-command")):
            return i + 1
        if v0 in ("powershell", "pwsh") and tl in _PS_FLAGS_WITH_ARG:
            i += 2
            continue
        if tl.startswith("-") or (v0 == "cmd" and tl.startswith("/")):
            i += 1
            continue
        return None
    return None


def _render_masked_tokens(tokens: list[tuple[str, str, bool]], mask_indices: Set[int], pref_masks: Dict[int, str], subcmd: str) -> str:
    if not mask_indices and not pref_masks:
        return subcmd
    return " ".join(pref_masks[i] if i in pref_masks else ("__SAFE_SEARCH_PAT__" if i in mask_indices else raw_t) for i, (raw_t, _, _) in enumerate(tokens))


def _step_findstr_flag(i: int, n: int, v0: str, tl: str, mask_indices: Set[int], pref_masks: Dict[int, str]) -> Optional[Tuple[int, bool]]:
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
    return (tl == "-c" and i + 1 < n) or tl in _GIT_BLOCKED_INSPECT_FLAGS or tl.startswith(_GIT_BLOCKED_INSPECT_PREFIXES)


def _step_ro_search_flag(i: int, n: int, v0: str, unq_t: str, tl: str, mask_indices: Set[int], pref_masks: Dict[int, str]) -> Optional[Tuple[int, bool]]:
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


def _step_git_log_diff_show(i: int, n: int, tl: str, unq_t: str, mask_indices: Set[int], pref_masks: Dict[int, str]) -> int:
    if (unq_t in ("-S", "-G") or tl == "--grep") and i + 1 < n:
        mask_indices.add(i + 1)
        return 2
    if tl.startswith("--grep=") or (len(unq_t) > 2 and unq_t[:2] in ("-S", "-G")):
        pref_masks[i] = "--grep=__SAFE_SEARCH_PAT__" if tl.startswith("--grep=") else unq_t[:2] + "__SAFE_SEARCH_PAT__"
    return 1


def _step_git_grep(i: int, n: int, tl: str, unq_t: str, flags: List[bool], mask_indices: Set[int], pref_masks: Dict[int, str]) -> int:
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
