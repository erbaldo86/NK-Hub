# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib char, quote, path, UNC, and reparse primitives for worker-fence RO allowlist.
"""Pure-stdlib path, Unicode, quote, UNC, and reparse primitives for worker-fence (-I -S safe)."""

from __future__ import annotations

import functools
import os
import re
import shlex
import stat
import unicodedata
from pathlib import Path
from typing import Callable, FrozenSet, List, Optional, Sequence, Tuple

SHELL_META_CHARS: Tuple[str, ...] = tuple(";|&><`$()\n\r^%'#{}")
UNICODE_BAD_CATS: FrozenSet[str] = frozenset(("Cc", "Cf", "Cs", "Pd", "Pi", "Pf", "Zl", "Zp", "Zs"))
UNICODE_SHELL_META: FrozenSet[str] = frozenset(
    "\u2212\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f"
    "\u2032\u2033\u2035\u2036\uff02\uff07\u200b\u200c\u200d\ufeff",
)
DRIVE_RE = re.compile(r"^[A-Za-z]:\Z")
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
DIGITS_RE = re.compile(r"^\d{1,9}\Z")
_POSIX_BS_UNESC_RE = re.compile(r"\\(.)")
_AT_EMBEDDED_RE = re.compile(r"(?:^|[=:])@")
_HTTP_LITERAL_RE = re.compile(r"^https?://[^/]", re.IGNORECASE)
_GLOB_META_CHARS: FrozenSet[str] = frozenset("*?[]")
_UNQUOTED_BAD_CHARS: FrozenSet[str] = frozenset("\"',*?[]")
_UNPROMOTED_WRITABLE_DIRS: FrozenSet[str] = frozenset(
    (".staging", "scratch", "nk_diagnostics", "nk_tracking")
)
_CABINA_WRITABLE_DIRS: FrozenSet[str] = frozenset(("state", "lab", "triage"))
_WIN_83_SHORT_RE = re.compile(r"~\d+(?:\.|\Z)")

ValCheck = Callable[[str, Optional[Path]], bool]


def is_bad_char(ch: str) -> bool:
    """Reject C0/C1 control chars, Unicode smart quotes/dashes, zero-width & non-ASCII spaces."""
    o = ord(ch)
    if o < 0x20 or 0x7F <= o <= 0x9F:
        return True
    if o < 0x80:
        return False
    return ch.isspace() or ch in UNICODE_SHELL_META or unicodedata.category(ch) in UNICODE_BAD_CATS


def has_ctrl_char(text: str) -> bool:
    """Return True if text contains any control or disallowed Unicode shell character."""
    return any(is_bad_char(ch) for ch in text)


def has_ctrl_or_meta(text: str) -> bool:
    """Return True if text contains any control, Unicode meta, or ASCII shell metacharacter."""
    return any(is_bad_char(ch) or ch in SHELL_META_CHARS for ch in text)


def unwrap_dquote(val: str) -> Optional[str]:
    """Unwrap outer double quotes; reject embedded/escaped quotes and unquoted commas/globs."""
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        inner = val[1:-1]
        return None if ('"' in inner or "'" in inner or inner.endswith("\\")) else inner
    return None if not _UNQUOTED_BAD_CHARS.isdisjoint(val) else val


def unquote_strict(tok: str) -> Optional[str]:
    """Strictly unquote a shell token or --flag=\"val\" pair."""
    if tok.startswith("--") and "=" in tok:
        head, _, rhs = tok.partition("=")
        if not _UNQUOTED_BAD_CHARS.isdisjoint(head):
            return None
        rhs_clean = unwrap_dquote(rhs)
        return None if rhs_clean is None else f"{head}={rhs_clean}"
    return unwrap_dquote(tok)


def _is_valid_open_dquote(raw: str, idx: int) -> bool:
    if idx == 0 or raw[idx - 1].isspace():
        return True
    if raw[idx - 1] != "=":
        return False
    start = idx - 1
    while start > 0 and not raw[start - 1].isspace():
        start -= 1
    head = raw[start : idx - 1]
    return head.startswith("--") and len(head) > 2 and '"' not in head


def has_bad_quote_boundaries(raw: str) -> bool:
    """Reject glued quotes ("..."suffix, prefix"...") or unbalanced quotes."""
    in_dq = False
    n = len(raw)
    for idx, ch in enumerate(raw):
        if ch != '"':
            continue
        if not in_dq:
            if not _is_valid_open_dquote(raw, idx):
                return True
            in_dq = True
        else:
            if idx + 1 < n and not raw[idx + 1].isspace():
                return True
            in_dq = False
    return in_dq


def tokenize_strict_shell(raw: str) -> Optional[List[str]]:
    """Fail-closed tokenizer enforcing strict quote boundaries, meta guards, and unquoting."""
    if not raw.strip() or '\\"' in raw or has_ctrl_or_meta(raw) or has_bad_quote_boundaries(raw):
        return None
    try:
        toks = shlex.split(raw, posix=False)
    except ValueError:
        return None
    clean = [u for t in toks if (u := unquote_strict(t)) is not None]
    return clean if (clean and len(clean) == len(toks)) else None


def strip_dot_slash(raw: str) -> str:
    """Normalize backslashes to forward slashes and strip leading ./ prefixes."""
    val = str(raw or "").replace("\\", "/")
    while val.startswith("./"):
        val = val[2:]
    return val


def is_within(child: Path, parent: Path) -> bool:
    """Return True if resolved child path stays within resolved parent path."""
    try:
        child.resolve(strict=False).relative_to(parent.resolve(strict=False))
        return True
    except (OSError, ValueError):
        return False


def _stat_is_reparse(path: Path) -> bool:
    st = os.lstat(path)
    is_j = getattr(os.path, "isjunction", None)
    return (
        stat.S_ISLNK(st.st_mode)
        or bool(getattr(st, "st_file_attributes", 0) & 0x400)
        or bool(callable(is_j) and is_j(str(path)))
    )


def has_symlink_or_reparse_chain(path: Path) -> bool:
    """Fail-closed symlink/reparse walk requiring every path component to exist."""
    try:
        cur = Path(os.path.abspath(str(path)))
        while True:
            if _stat_is_reparse(cur):
                return True
            if cur.parent == cur:
                return False
            cur = cur.parent
    except OSError:
        return True


def _lexists_is_reparse(path: Path) -> bool:
    if not os.path.lexists(path):
        return False
    try:
        return _stat_is_reparse(path)
    except OSError:
        return True


def has_raw_prefix_reparse(path: Path) -> bool:
    """Walk unnormalized path.parts checking for symlinks/junctions before '..' collapses them."""
    parts = path.parts
    if not parts or ".." not in parts:
        return False
    cur = Path(parts[0])
    if _lexists_is_reparse(cur):
        return True
    for seg in parts[1:]:
        if seg == ".." and _lexists_is_reparse(cur):
            return True
        cur = cur / seg
        if seg != ".." and _lexists_is_reparse(cur):
            return True
    return False


_has_raw_prefix_reparse = has_raw_prefix_reparse


def has_existing_reparse_in_scope(path: Path, stop_at: Optional[Path] = None) -> bool:
    """Fail-closed symlink/reparse walk checking existing entries up to stop_at or fs root."""
    if _has_raw_prefix_reparse(path):
        return True
    cur = Path(os.path.abspath(str(path)))
    stop_res = os.path.normcase(os.path.abspath(str(stop_at))) if stop_at is not None else None
    while True:
        if _lexists_is_reparse(cur):
            return True
        at_stop = stop_res is not None and os.path.normcase(os.path.abspath(str(cur))) == stop_res
        if at_stop or cur.parent == cur:
            return False
        cur = cur.parent


def has_existing_reparse_chain(path: Path) -> bool:
    """Fail-closed symlink/reparse walk checking every existing ancestor or symlink entry."""
    return has_existing_reparse_in_scope(path, None)


def is_safe_pinned_target(cand: Path, expected: Path, root: Optional[Path]) -> bool:
    """Verify a pinned script target has no symlink/reparse chain and matches expected location."""
    if has_existing_reparse_chain(cand):
        return False
    cand_res = cand.resolve(strict=False)
    if cand_res != expected.resolve(strict=False):
        return False
    return True if root is None else is_within(cand_res, root)


def _is_bad_single_segment(seg: str, idx: int, relative_only: bool) -> bool:
    if seg == ".." or _WIN_83_SHORT_RE.search(seg):
        return True
    if ":" in seg and not (idx == 0 and not relative_only and DRIVE_RE.fullmatch(seg)):
        return True
    return seg.endswith((".", " "))


def has_bad_path_segment(segs: Sequence[str], relative_only: bool) -> bool:
    """Reject .., non-drive NTFS ADS ':', NTFS 8.3 short names, and trailing-dot/space segments."""
    for idx, seg in enumerate(segs):
        if seg and seg != "." and _is_bad_single_segment(seg, idx, relative_only):
            return True
    return False


def is_within_root(clean: str, root: Path) -> bool:
    """Return True if clean path stays inside root without reparse escape."""
    try:
        tp = Path(clean)
        cand = tp if tp.is_absolute() else (root / tp)
        return not has_existing_reparse_in_scope(cand, root) and is_within(cand, root)
    except (OSError, ValueError):
        return False


def is_abs_or_drive_path(norm: str, clean: str) -> bool:
    """Return True if path is absolute or carries a Windows drive prefix."""
    return norm.startswith("/") or (len(clean) >= 2 and clean[1] == ":")


def is_half_abs_win_path(norm: str, clean: str, root: Optional[Path]) -> bool:
    """Reject Windows drive-relative (C:, C:foo) and drive-less root-relative (/foo) paths."""
    if len(norm) >= 2 and norm[1] == ":" and (len(norm) == 2 or norm[2] != "/"):
        return True
    if norm.startswith("/") and (os.name == "nt" or (root is not None and bool(root.drive))):
        return True
    if os.name != "nt":
        return False
    tp = Path(clean)
    return bool(tp.drive) != bool(tp.root)


def _is_bad_unesc_seg(seg: str) -> bool:
    return seg.endswith((".", " ")) or bool(_WIN_83_SHORT_RE.search(seg))


def has_posix_backslash_traversal(clean: str) -> bool:
    """Reject POSIX backslash-escape traversal, mixed /+\\, or trailing-\\ shifts."""
    if "\\" not in clean:
        return False
    if clean.endswith("\\") or "/" in clean:
        return True
    unesc = _POSIX_BS_UNESC_RE.sub(r"\1", clean)
    if ".." in unesc or unesc.startswith(("/", "~", "@", "-")):
        return True
    return any(_is_bad_unesc_seg(seg) for seg in unesc.split("/") if seg and seg != ".")


def _has_bad_path_chars(clean: str) -> bool:
    if not _GLOB_META_CHARS.isdisjoint(clean):
        return True
    return '"' in clean or "'" in clean or "," in clean or clean.startswith(("@", "-", "~", "\\"))


def has_bad_path_syntax(clean: str) -> bool:
    """Reject empty/padded paths, ctrl chars, globs, quotes, commas, @/-/~, and bad backslashes."""
    if not clean or clean != clean.strip() or has_ctrl_char(clean):
        return True
    if clean.endswith("\\") or (os.name != "nt" and "\\" in clean):
        return True
    return _has_bad_path_chars(clean)


def _has_win_ads_or_trailing_seg(norm: str) -> bool:
    for idx, seg in enumerate(norm.split("/")):
        if not seg or seg in (".", ".."):
            continue
        if ":" in seg and not (idx == 0 and DRIVE_RE.fullmatch(seg)):
            return True
        if seg.endswith((".", " ")):
            return True
    return False


def is_unsafe_raw_path_input(
    raw_v: str,
    root: Optional[Path] = None,
    *,
    allow_dotdot: bool = False,
    check_untrimmed: bool = True,
) -> bool:
    """Reject untrimmed/NUL/ctrl, UNC/NT, ADS, trailing dot/space, half-abs Win, optional '..'."""
    if not raw_v or not raw_v.strip():
        return True
    if (check_untrimmed and raw_v != raw_v.strip()) or "\x00" in raw_v or has_ctrl_char(raw_v):
        return True
    if raw_v.startswith("\\"):
        return True
    norm = raw_v.replace("\\", "/")
    if norm.lower().startswith(("//", "/??/")) or (not allow_dotdot and ".." in norm.split("/")):
        return True
    return _has_win_ads_or_trailing_seg(norm) or is_half_abs_win_path(norm, raw_v, root)


def is_safe_path_token(tok: str, root: Optional[Path], *, relative_only: bool = False) -> bool:
    """Fail-closed validation of a single path argument confined to root."""
    clean = str(tok or "")
    if has_bad_path_syntax(clean) or has_posix_backslash_traversal(clean):
        return False
    norm = clean.replace("\\", "/")
    if norm.startswith("//") or is_half_abs_win_path(norm, clean, root):
        return False
    if relative_only and is_abs_or_drive_path(norm, clean):
        return False
    if has_bad_path_segment(norm.split("/"), relative_only):
        return False
    return True if root is None else is_within_root(clean, root)


def _is_unpromoted_seg(seg: str) -> bool:
    low = seg.lower()
    return low in _UNPROMOTED_WRITABLE_DIRS or low.startswith("nk_sandbox_")


def has_unpromoted_segment(text: str) -> bool:
    """Return True if any segment is .staging, scratch, nk_diagnostics, nk_tracking, nk_sandbox."""
    return any(_is_unpromoted_seg(seg) for seg in str(text or "").replace("\\", "/").split("/"))


def _segs_have_staging(text: str) -> bool:
    return any(seg.lower() == ".staging" for seg in text.replace("\\", "/").split("/"))


def has_staging_segment(clean: str) -> bool:
    """Return True if raw or POSIX-unescaped path contains a .staging segment."""
    raw = str(clean or "")
    if _segs_have_staging(raw):
        return True
    return "\\" in raw and _segs_have_staging(_POSIX_BS_UNESC_RE.sub(r"\1", raw))


def _has_unpromoted_raw_path(clean: str) -> bool:
    raw = str(clean or "")
    norm = raw.replace("\\", "/")
    if is_abs_or_drive_path(norm, raw):
        return has_staging_segment(raw)
    if has_unpromoted_segment(raw):
        return True
    return "\\" in raw and has_unpromoted_segment(_POSIX_BS_UNESC_RE.sub(r"\1", raw))


def _resolved_rel_has_unpromoted(raw: str, root: Path) -> bool:
    tp = Path(raw)
    cand = tp if tp.is_absolute() else (root / tp)
    rel = cand.resolve(strict=False).relative_to(root.resolve(strict=False)).as_posix()
    return has_unpromoted_segment(rel)


def _resolved_has_staging(tok: str, root: Path) -> bool:
    try:
        return _resolved_rel_has_unpromoted(tok, root) or (
            "\\" in tok and _resolved_rel_has_unpromoted(_POSIX_BS_UNESC_RE.sub(r"\1", tok), root)
        )
    except (OSError, ValueError):
        return True


def is_safe_non_staging_path(
    tok: str, root: Optional[Path], *, relative_only: bool = False
) -> bool:
    """Validate root-confined path token forbidding .staging and unpromoted writable dirs."""
    if _has_unpromoted_raw_path(tok) or not is_safe_path_token(
        tok, root, relative_only=relative_only
    ):
        return False
    return True if root is None else not _resolved_has_staging(tok, root)


def is_cabina_workspace(root: Optional[Path]) -> bool:
    """Return True if root is a Cabina Control Plane workspace."""
    return root is not None and (root / ".cabina_control_plane").is_file()


def rel_segments_in_root(tok: str, root: Optional[Path]) -> Tuple[str, ...]:
    """Return lowercase POSIX relative segments of tok inside root."""
    if root is None:
        return tuple(p.lower() for p in strip_dot_slash(tok).split("/") if p)
    tp = Path(tok)
    cand = tp if tp.is_absolute() else (root / tp)
    try:
        rel = cand.resolve(strict=False).relative_to(root.resolve(strict=False)).as_posix()
    except (OSError, ValueError):
        return ()
    return tuple(p.lower() for p in rel.split("/") if p)


def is_cabina_writable_target(tok: str, root: Optional[Path]) -> bool:
    """Return True if tok targets Cabina writable data subdirs (state/lab/triage)."""
    return is_cabina_workspace(root) and any(
        s in _CABINA_WRITABLE_DIRS for s in rel_segments_in_root(tok, root)
    )


def is_existing_non_ext_file(tok: str, root: Optional[Path], allowed_exts: FrozenSet[str]) -> bool:
    """Return True if tok resolves to an existing file whose extension is outside allowed_exts."""
    if root is None:
        return False
    tp = Path(tok)
    cand = tp if tp.is_absolute() else (root / tp)
    return cand.is_file() and cand.suffix.lower() not in allowed_exts


def is_safe_non_root_exec_path(
    tok: str, root: Optional[Path], *, relative_only: bool = False
) -> bool:
    """Validate execution target confined to root, forbidding .staging, unpromoted dirs, and '.'."""
    if not is_safe_non_staging_path(tok, root, relative_only=relative_only):
        return False
    if strip_dot_slash(tok).rstrip("/") in ("", "."):
        return False
    if root is None:
        return True
    try:
        tp = Path(tok)
        cand = tp if tp.is_absolute() else (root / tp)
        return cand.resolve(strict=False) != root.resolve(strict=False)
    except (OSError, ValueError):
        return False


def has_backslash_flag_escape(tok: str) -> bool:
    """Reject POSIX backslash-escaped flags, trailing-backslash shifts, and POSIX backslashes."""
    if tok.endswith("\\") or (os.name != "nt" and "\\" in tok):
        return True
    return tok.startswith("-") and "\\" in tok.partition("=")[0]


def _is_pure_http_url(norm: str) -> bool:
    return bool(_HTTP_LITERAL_RE.match(norm)) and "//" not in norm[norm.index("://") + 3 :]


def has_unc_arg_value(tok: str) -> bool:
    """Reject UNC paths (any // except pure http(s):// literals) and @argfiles."""
    norm = tok.replace("\\", "/")
    if "//" in norm and not _is_pure_http_url(norm):
        return True
    return bool(_AT_EMBEDDED_RE.search(norm))


def rx_val(
    pattern: str,
    *,
    no_dotdot: bool = False,
    no_lead_dash: bool = False,
    no_trail_dot: bool = False,
) -> ValCheck:
    """Build a strict fullmatch value validator anchored with \\Z."""
    anchored = pattern[:-1] + r"\Z" if pattern.endswith("$") else pattern
    rx = re.compile(anchored)

    def _check(val: str, _root: Optional[Path]) -> bool:
        if has_ctrl_char(val) or not rx.fullmatch(val) or (no_dotdot and ".." in val):
            return False
        if no_lead_dash and val.startswith("-"):
            return False
        return not (no_trail_dot and val.endswith("."))

    return _check


val_digits = rx_val(r"^\d{1,9}\Z")
val_shard = rx_val(r"^\d{1,6}/\d{1,6}\Z")
val_no_at = rx_val(r"^[A-Za-z0-9_./:*?+-]{1,128}\Z", no_dotdot=True, no_lead_dash=True)
val_word_fmt = rx_val(r"^[A-Za-z0-9_-]{1,32}\Z", no_lead_dash=True)
val_ruff_rules = rx_val(r"^[A-Za-z0-9_,.-]{1,256}\Z", no_dotdot=True, no_lead_dash=True)
val_alnum_ver = rx_val(r"^[A-Za-z0-9]{1,16}\Z")
val_follow_imports = rx_val(r"^(?:normal|silent|skip|error)\Z")
val_py_ver = rx_val(r"^3\.\d{1,2}\Z")
val_mod_name = rx_val(r"^[A-Za-z_][A-Za-z0-9_.]*\Z", no_dotdot=True, no_trail_dot=True)
val_csv_str = rx_val(r"^[A-Za-z0-9_./,*?-]{1,512}\Z", no_dotdot=True, no_lead_dash=True)
val_safe_path = functools.partial(is_safe_path_token, relative_only=False)
val_safe_path_no_staging = functools.partial(is_safe_non_staging_path, relative_only=False)
val_rel_path = functools.partial(is_safe_path_token, relative_only=True)
val_rel_path_no_staging = functools.partial(is_safe_non_staging_path, relative_only=True)


def val_target_or_all(val: str, root: Optional[Path]) -> bool:
    """Validate --target value ('all' or root-confined safe path)."""
    return val.lower() == "all" or is_safe_path_token(val, root, relative_only=False)


def extract_explicit_dest_tokens(raw_cmd: str) -> Optional[List[str]]:
    """Extract explicit -Destination / -Destination:<val> targets from a strict mutator cmd."""
    toks = tokenize_strict_shell(raw_cmd)
    if not toks:
        return []
    dests: List[str] = []
    idx, args = 0, toks[1:]
    while idx < len(args):
        low = args[idx].lower()
        if low == "-destination":
            if idx + 1 >= len(args):
                return None
            dests.append(args[idx + 1])
            idx += 2
            continue
        if low.startswith("-destination:"):
            dests.append(args[idx].split(":", 1)[1])
        idx += 1
    return dests


def val_slug(val: str, _root: Optional[Path]) -> bool:
    """Validate strict lane/identifier slug without '..' or trailing dot."""
    return bool(SLUG_RE.fullmatch(val)) and ".." not in val and not val.endswith(".")


__all__ = [
    "DIGITS_RE",
    "DRIVE_RE",
    "SHELL_META_CHARS",
    "SLUG_RE",
    "UNICODE_BAD_CATS",
    "UNICODE_SHELL_META",
    "ValCheck",
    "extract_explicit_dest_tokens",
    "has_backslash_flag_escape",
    "has_bad_path_segment",
    "has_bad_path_syntax",
    "has_bad_quote_boundaries",
    "has_ctrl_char",
    "has_ctrl_or_meta",
    "has_existing_reparse_chain",
    "has_existing_reparse_in_scope",
    "has_posix_backslash_traversal",
    "has_raw_prefix_reparse",
    "has_staging_segment",
    "has_symlink_or_reparse_chain",
    "has_unc_arg_value",
    "has_unpromoted_segment",
    "is_abs_or_drive_path",
    "is_bad_char",
    "is_cabina_workspace",
    "is_cabina_writable_target",
    "is_existing_non_ext_file",
    "is_half_abs_win_path",
    "is_safe_non_root_exec_path",
    "is_safe_non_staging_path",
    "is_safe_path_token",
    "is_safe_pinned_target",
    "is_unsafe_raw_path_input",
    "is_within",
    "is_within_root",
    "rel_segments_in_root",
    "rx_val",
    "strip_dot_slash",
    "tokenize_strict_shell",
    "unquote_strict",
    "unwrap_dquote",
    "val_alnum_ver",
    "val_csv_str",
    "val_digits",
    "val_follow_imports",
    "val_mod_name",
    "val_no_at",
    "val_py_ver",
    "val_rel_path",
    "val_rel_path_no_staging",
    "val_ruff_rules",
    "val_safe_path",
    "val_safe_path_no_staging",
    "val_shard",
    "val_slug",
    "val_target_or_all",
    "val_word_fmt",
]
