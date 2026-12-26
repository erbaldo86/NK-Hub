# [ROLE]: Unified diff atomic slicing and deterministic SHA-256 hunk shuffling for NK-Verify lenses.
"""Slicing atomico dei diff unificati e permutazione deterministica degli hunk (NK-Verify v7)."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_HUNK_HDR_RE = re.compile(r"^@@\s+-\d+(?:,(\d+))?\s+\+\d+(?:,(\d+))?\s+@@")


def _unquote_label(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        s = s[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return s[2:] if s.startswith(("a/", "b/")) else s


def _extract_file_label(header_lines: Sequence[str]) -> str:
    fb = ""
    for ln in header_lines:
        if ln.startswith(("+++ ", "--- ")):
            c = ln[4:].strip().split("\t", 1)[0]
            if c != "/dev/null":
                path = _unquote_label(c)
                if ln.startswith("+++ "):
                    return path
                fb = path
        elif ln.startswith("diff --git "):
            m = re.match(
                r'^diff --git\s+(?:"(?:\\.|[^"\\])+"|\S+)\s+("(?:\\.|[^"\\])+"|\S+)\s*$', ln
            )
            if m:
                fb = _unquote_label(m.group(1))
    return fb or "<unknown>"


def _parse_hunk_counts(ln: str) -> Optional[Tuple[int, int]]:
    if not ln.startswith("@@ "):
        return None
    mh = _HUNK_HDR_RE.match(ln)
    if not mh:
        return None
    old_c = int(mh.group(1)) if mh.group(1) is not None else 1
    new_c = int(mh.group(2)) if mh.group(2) is not None else 1
    return old_c, new_c


def _advance_hunk_rem(ln: str, old_rem: int, new_rem: int) -> Tuple[int, int]:
    if ln.startswith("+"):
        return old_rem, max(0, new_rem - 1)
    if ln.startswith("-"):
        return max(0, old_rem - 1), new_rem
    if ln.startswith(" ") or ln == "":
        return max(0, old_rem - 1), max(0, new_rem - 1)
    return old_rem, new_rem


def _is_file_block_separator(lines: Sequence[str], idx: int, has_git: bool) -> bool:
    ln = lines[idx]
    if has_git:
        return ln.startswith("diff --git ")
    return ln.startswith("--- ") and idx + 1 < len(lines) and lines[idx + 1].startswith("+++ ")


def _split_file_blocks(diff_text: str) -> List[List[str]]:
    lines = str(diff_text or "").splitlines()
    if not lines:
        return []
    has_git = any(ln.startswith("diff --git ") for ln in lines)
    blocks: List[List[str]] = []
    cur: List[str] = []
    old_rem = new_rem = 0
    for i, ln in enumerate(lines):
        if old_rem > 0 or new_rem > 0:
            cur.append(ln)
            old_rem, new_rem = _advance_hunk_rem(ln, old_rem, new_rem)
            continue
        if cur and _is_file_block_separator(lines, i, has_git):
            blocks.append(cur)
            cur = []
        cur.append(ln)
        if (counts := _parse_hunk_counts(ln)) is not None:
            old_rem, new_rem = counts
    return blocks + ([cur] if cur else [])


def _split_header_and_hunks(
    block_lines: Sequence[str],
) -> Tuple[List[str], List[Tuple[str, List[str]]]]:
    header: List[str] = []
    hunks: List[Tuple[str, List[str]]] = []
    cur_hdr = ""
    cur_lines: List[str] = []
    old_rem = new_rem = 0
    for ln in block_lines:
        in_hunk = old_rem > 0 or new_rem > 0
        if not in_hunk and ln.startswith("@@ "):
            if cur_lines:
                hunks.append((cur_hdr, cur_lines))
            cur_hdr, cur_lines = ln, [ln]
            old_rem, new_rem = _parse_hunk_counts(ln) or (old_rem, new_rem)
        elif cur_lines:
            cur_lines.append(ln)
            if in_hunk:
                old_rem, new_rem = _advance_hunk_rem(ln, old_rem, new_rem)
        else:
            header.append(ln)
    return header, hunks + ([(cur_hdr, cur_lines)] if cur_lines else [])


def _emit_oversized_hunk(
    emit_fn: Callable[[str, str, Sequence[str]], None],
    fname: str,
    hdr: Sequence[str],
    hhdr: str,
    hlines: Sequence[str],
    limit: int,
) -> None:
    pfx = list(hdr) if len(hdr) < limit - 1 else []
    emit_fn(fname, hhdr, (pfx + list(hlines))[:limit])
    rest = list(hlines)[max(1, limit - len(pfx)) :]
    step = max(1, limit - len(pfx) - 1)
    for pos in range(0, len(rest), step):
        emit_fn(fname, hhdr, (pfx + [hhdr] + rest[pos : pos + step])[:limit])


def _slice_file_hunks(
    emit_fn: Callable[[str, str, Sequence[str]], None],
    fname: str,
    hdr: Sequence[str],
    hunks: Sequence[Tuple[str, List[str]]],
    limit: int,
) -> None:
    buf: List[str] = []
    buf_hdr = ""
    for hhdr, hlines in hunks:
        cand = (list(hdr) + hlines) if not buf else (buf + hlines)
        if len(cand) <= limit:
            buf, buf_hdr = cand, (buf_hdr or hhdr)
            continue
        if buf:
            emit_fn(fname, buf_hdr, buf)
            buf, buf_hdr = [], ""
        if len(hdr) + len(hlines) <= limit:
            buf, buf_hdr = list(hdr) + hlines, hhdr
        else:
            _emit_oversized_hunk(emit_fn, fname, hdr, hhdr, hlines, limit)
    if buf:
        emit_fn(fname, buf_hdr, buf)


def slice_unified_diff(diff_text: str, *, max_lines: int = 400) -> List[Dict[str, Any]]:
    """
    Atomic Diff Slicing: divide il diff per file/hunk in chunk <= max_lines preservando gli header.
    """
    limit = max(1, int(max_lines))
    chunks: List[Dict[str, Any]] = []

    def _emit(fn: str, hh: str, body: Sequence[str]) -> None:
        chunks.append(
            {
                "index": len(chunks),
                "file": fn,
                "hunk_header": hh,
                "content": "\n".join(body),
                "line_count": len(body),
            }
        )

    for block in _split_file_blocks(diff_text):
        hdr, hunks = _split_header_and_hunks(block)
        fname = _extract_file_label(hdr)
        if not hunks:
            for pos in range(0, len(block), limit):
                _emit(fname, "", block[pos : pos + limit])
            continue
        _slice_file_hunks(_emit, fname, hdr, hunks, limit)
    return chunks


def shuffle_diff_hunks(diff_text: str, seed_key: str) -> str:
    """Permuta in modo deterministico file/hunk via SHA-256 senza usare RNG globale."""
    units: List[str] = []
    for block in _split_file_blocks(diff_text):
        hdr, hunks = _split_header_and_hunks(block)
        units.extend(
            ["\n".join(list(hdr) + hl) for _, hl in hunks] if hunks else ["\n".join(block)]
        )
    if len(units) <= 1:
        return "\n".join(units)
    keyed = [
        (hashlib.sha256(f"{seed_key}\x00{i}\x00{u}".encode("utf-8")).digest(), u)
        for i, u in enumerate(units)
    ]
    return "\n".join(u for _, u in sorted(keyed, key=lambda x: x[0]))


__all__ = (
    "_HUNK_HDR_RE",
    "_advance_hunk_rem",
    "_emit_oversized_hunk",
    "_extract_file_label",
    "_is_file_block_separator",
    "_parse_hunk_counts",
    "_slice_file_hunks",
    "_split_file_blocks",
    "_split_header_and_hunks",
    "_unquote_label",
    "shuffle_diff_hunks",
    "slice_unified_diff",
)
