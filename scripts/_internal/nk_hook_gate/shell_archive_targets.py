# [ROLE]: Shell archive extraction target parser for tar, unzip, 7z, Expand-Archive, unpack_archive.
"""Estrazione directory destinazione da comandi di estrazione archivio (pure stdlib)."""

from __future__ import annotations

import re
from typing import List, Optional

from _internal.nk_hook_gate.constants import _ARCHIVE_EXTRACT_RE, _strip_wrapping_quotes
from _internal.nk_hook_gate.shell_output_flags import _advance_shell_wrapper_idx, _norm_exec_verb
from _internal.nk_hook_gate.shell_tokenize import (
    _deobfuscate_ps_backticks,
    _extract_balanced_parens,
    _split_shell_segments,
    _split_top_level_args,
    _tokenize_shell_tokens,
    _unwrap_shell_subcommands,
)

_RO_SEARCH_ARCHIVE_EXEMPT = frozenset(
    ("select-string", "sls", "rg", "ripgrep", "grep", "egrep", "fgrep", "findstr")
)
_ARCHIVE_VERBS = frozenset(("tar", "expand-archive", "unzip", "7z", "7za", "unpack_archive"))
_TAR_NOARG_SHORT_FLAGS = frozenset("xvtzkjJphmOopSUW")
_TAR_VAL_SHORT_CHARS = frozenset("fFTXbLVI")
_TAR_LONG_VALUE_FLAGS = frozenset(
    (
        "--file",
        "--exclude",
        "--exclude-from",
        "--files-from",
        "--use-compress-program",
        "--strip-components",
        "--transform",
    )
)
_UNZIP_VAL_SHORT_CHARS = frozenset("POI")
_EXPAND_DEST_VAL_FLAGS = frozenset(("-destinationpath", "-destination"))
_EXPAND_DEST_EQ_PREFIXES = (
    "-destinationpath:",
    "-destinationpath=",
    "-destination:",
    "-destination=",
)


def _extract_unpack_dest_arg(args_str: str) -> str:
    for idx_a, arg in enumerate(_split_top_level_args(args_str)):
        if re.match(r"^extract_dir\s*=", arg, re.IGNORECASE):
            return _strip_wrapping_quotes(arg.split("=", 1)[1])
        if idx_a == 1 and "=" not in arg:
            return _strip_wrapping_quotes(arg)
    return ""


def _extract_unpack_archive_calls(seg: str) -> List[str]:
    """Estrae gli argomenti destinazione da chiamate Python shutil.unpack_archive(...)."""
    targets: List[str] = []
    for m in re.finditer(r"\bunpack_archive\s*\(", seg, re.IGNORECASE):
        bal = _extract_balanced_parens(seg, m.end() - 1)
        if bal is not None:
            targets.append(_extract_unpack_dest_arg(bal[0].strip()) or ".")
    return targets


def _is_tar_long_dir_flag(wl: str) -> bool:
    return len(wl) >= 5 and "--directory".startswith(wl)


def _consume_attached_or_next_dir(
    w: str, idx: int, words: List[str], i: int, targets: List[str]
) -> int:
    if idx < len(w) - 1:
        targets.append(_strip_wrapping_quotes(w[idx + 1 :]) or ".")
        return i + 1
    has_next = i + 1 < len(words)
    targets.append(_strip_wrapping_quotes(words[i + 1]) if has_next else ".")
    return i + 2 if has_next else i + 1


def _step_tar_short_char(
    ch: str, w: str, idx: int, words: List[str], i: int, targets: List[str]
) -> Optional[int]:
    if ch == "C":
        return _consume_attached_or_next_dir(w, idx, words, i, targets)
    if ch == "s":
        targets.append(".")
        return min(i + 2, len(words)) if idx == len(w) - 1 else i + 1
    if ch in _TAR_VAL_SHORT_CHARS:
        return min(i + 2, len(words)) if idx == len(w) - 1 else i + 1
    if ch not in _TAR_NOARG_SHORT_FLAGS:
        targets.append(".")
        return i + 1
    return None


def _step_tar_short_bundle(w: str, words: List[str], i: int, targets: List[str]) -> Optional[int]:
    if not w.startswith("-") or w.startswith("--") or len(w) <= 1:
        return None
    for idx in range(1, len(w)):
        if (nxt := _step_tar_short_char(w[idx], w, idx, words, i, targets)) is not None:
            return nxt
    return i + 1


def _step_tar_flag_target(
    w: str, wl: str, words: List[str], i: int, targets: List[str]
) -> Optional[int]:
    if "=" in wl and _is_tar_long_dir_flag(wl.split("=", 1)[0]):
        targets.append(_strip_wrapping_quotes(w.split("=", 1)[1]) or ".")
        return i + 1
    if _is_tar_long_dir_flag(wl):
        has_next = i + 1 < len(words)
        targets.append(_strip_wrapping_quotes(words[i + 1]) if has_next else ".")
        return i + 2 if has_next else i + 1
    if wl in _TAR_LONG_VALUE_FLAGS:
        return min(i + 2, len(words))
    return _step_tar_short_bundle(w, words, i, targets)


def _step_prefixed_short_flag(
    w: str, cmp_w: str, flag: str, words: List[str], i: int, targets: List[str]
) -> Optional[int]:
    if cmp_w == flag and i + 1 < len(words):
        targets.append(_strip_wrapping_quotes(words[i + 1]) or ".")
        return i + 2
    if len(cmp_w) > 2 and cmp_w.startswith(flag):
        targets.append(_strip_wrapping_quotes(w[2:]) or ".")
        return i + 1
    return None


def _step_unzip_pre_archive_flag(
    w: str, words: List[str], i: int, targets: List[str]
) -> Optional[int]:
    for idx in range(1, len(w)):
        ch = w[idx]
        if ch in _UNZIP_VAL_SHORT_CHARS:
            return min(i + 2, len(words)) if idx == len(w) - 1 else i + 1
        if ch == "d":
            if idx == 1:
                return _consume_attached_or_next_dir(w, 1, words, i, targets)
            targets.append(".")
            return i + 1
    return None


def _step_unzip_post_archive_flag(
    w: str, words: List[str], i: int, targets: List[str], *, saw_x: bool
) -> Optional[int]:
    if w.startswith("-d"):
        return _consume_attached_or_next_dir(w, 1, words, i, targets)
    if saw_x:
        return i + 1
    if "d" in w[1:]:
        targets.append(".")
        return i + 1
    return None


def _step_unzip_flag(
    w: str, words: List[str], i: int, targets: List[str], *, has_pos: bool, saw_x: bool
) -> Optional[int]:
    if not w.startswith("-") or w.startswith("--"):
        return None
    if w == "-x":
        skip_d = i + 1 < len(words) and words[i + 1].startswith("-d")
        if skip_d:
            targets.append(".")
        return i + 2 if skip_d else i + 1
    if saw_x or has_pos:
        return _step_unzip_post_archive_flag(w, words, i, targets, saw_x=saw_x)
    return _step_unzip_pre_archive_flag(w, words, i, targets)


def _step_unzip_or_7z_flag(
    v0: str,
    w: str,
    wl: str,
    words: List[str],
    i: int,
    targets: List[str],
    *,
    has_pos: bool,
    saw_x: bool,
) -> Optional[int]:
    if v0 == "unzip":
        return _step_unzip_flag(w, words, i, targets, has_pos=has_pos, saw_x=saw_x)
    if v0 in ("7z", "7za"):
        return _step_prefixed_short_flag(w, wl, "-o", words, i, targets)
    return None


def _step_archive_flag_target(
    v0: str, words: List[str], i: int, targets: List[str], *, has_pos: bool, saw_x: bool
) -> Optional[int]:
    w, wl, n = words[i], words[i].lower(), len(words)
    if v0 == "tar":
        return _step_tar_flag_target(w, wl, words, i, targets)
    if v0 == "expand-archive":
        if wl in _EXPAND_DEST_VAL_FLAGS and i + 1 < n:
            targets.append(_strip_wrapping_quotes(words[i + 1]) or ".")
            return i + 2
        if wl.startswith(_EXPAND_DEST_EQ_PREFIXES):
            val = w.split("=", 1)[1] if "=" in w else w.split(":", 1)[1]
            targets.append(_strip_wrapping_quotes(val) or ".")
            return i + 1
        return None
    return _step_unzip_or_7z_flag(v0, w, wl, words, i, targets, has_pos=has_pos, saw_x=saw_x)


def _is_tar_oldstyle_c_mode(v0: str, words: List[str], first_idx: int) -> bool:
    if v0 != "tar" or first_idx + 1 >= len(words):
        return False
    tok = words[first_idx + 1]
    return bool(tok) and not tok.startswith("-") and "C" in tok and tok.isalpha()


def _scan_archive_verb_targets(v0: str, words: List[str], first_idx: int) -> List[str]:
    targets: List[str] = ["."] if _is_tar_oldstyle_c_mode(v0, words, first_idx) else []
    pos_args: List[str] = []
    saw_x = False
    i, n = first_idx + 1, len(words)
    while i < n:
        w = words[i]
        if w == "--":
            break
        if v0 == "unzip" and w == "-x":
            saw_x = True
        if (
            nxt := _step_archive_flag_target(
                v0, words, i, targets, has_pos=bool(pos_args), saw_x=saw_x
            )
        ) is not None:
            i = nxt
            continue
        if not w.lower().startswith("-"):
            pos_args.append(_strip_wrapping_quotes(w))
        i += 1
    if v0 == "expand-archive" and not targets and len(pos_args) >= 2:
        targets.append(pos_args[1] or ".")
    return targets or ["."]


def _extract_archive_targets_segment(seg: str) -> List[str]:
    """Estrae la directory destinazione per comandi di estrazione archivio (no RO search)."""
    if not _ARCHIVE_EXTRACT_RE.search(seg):
        return []
    tokens = _tokenize_shell_tokens(seg)
    if tokens is None:
        return ["."]
    words = [u for _, u, _ in tokens]
    first_idx = _advance_shell_wrapper_idx(words, 0)
    if first_idx >= len(words):
        return []
    v0 = _norm_exec_verb(words[first_idx])
    if v0 in _RO_SEARCH_ARCHIVE_EXEMPT:
        return []
    out: List[str] = []
    if "unpack_archive" in seg.lower():
        out.extend(_extract_unpack_archive_calls(seg))
    if v0 in _ARCHIVE_VERBS:
        out.extend(_scan_archive_verb_targets(v0, words, first_idx))
    return out


def _extract_archive_targets(cmd_str: str) -> List[str]:
    """Raccoglie tutti i target di estrazione archivio nel comando e nei wrapper."""
    targets: List[str] = []
    for raw_sub in (
        cmd_str,
        _deobfuscate_ps_backticks(cmd_str),
        *_unwrap_shell_subcommands(cmd_str),
    ):
        for seg in _split_shell_segments(raw_sub):
            targets.extend(_extract_archive_targets_segment(seg))
    return targets


__all__ = [
    "_ARCHIVE_VERBS",
    "_RO_SEARCH_ARCHIVE_EXEMPT",
    "_extract_archive_targets",
    "_extract_archive_targets_segment",
    "_extract_unpack_archive_calls",
]
