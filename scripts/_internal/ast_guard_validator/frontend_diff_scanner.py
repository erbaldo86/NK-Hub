# [ROLE]: Static JS/TS/CSS frontend lexer, differential scanner, and overlay collector.
"""Scanner statico e differenziale frontend (.ts/.tsx/.js/.jsx/.mjs/.css) con overlay staging."""

from __future__ import annotations

import difflib
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.ast_guard_validator.overlay_scan_resolver import _norm_rel, is_deleted_rel_path
from _internal.ast_guard_validator.polyglot_adapters import run_fe_max_loc_check
from _internal.ast_guard_validator.quality_diff_rules import QualityDiffViolation
from _internal.nk_common.io import is_lane_container_entry
from _internal.nk_common.paths import strip_staging_rel_parts

FRONTEND_EXTENSIONS: Set[str] = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".css"}
_SKIP_DIRS: Set[str] = {"node_modules", ".next", "dist", "build", "__pycache__", ".git"}
_TS_BYPASS_COMMENT_RE = re.compile(r"@ts-(?:ignore|nocheck)\b")
_CSS_CUSTOM_PROP_RE = re.compile(r"--[a-zA-Z0-9_-]+\s*:")
_INLINE_HEX_RE = re.compile(r"(?:[:'\"\s])#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b")
_REGEX_PREFIX_KEYWORDS: Set[str] = {
    "return",
    "throw",
    "case",
    "else",
    "do",
    "typeof",
    "void",
    "delete",
    "in",
    "instanceof",
    "new",
    "await",
    "yield",
    "of",
}
_JS_TS_RULES: Tuple[Tuple[str, str, re.Pattern[str], str], ...] = (
    (
        "FE-XSS-SINK",
        "HIGH",
        re.compile(r"\bdangerouslySetInnerHTML\b|document\.write\s*\(|\.innerHTML\s*="),
        "Unsafe DOM XSS sink detected in frontend code.",
    ),
    (
        "FE-DYNAMIC-EXEC",
        "HIGH",
        re.compile(r"\beval\s*\(|\bnew\s+Function\s*\("),
        "Unsafe dynamic code execution sink detected in frontend code.",
    ),
    (
        "FE-TS-BYPASS",
        "MEDIUM",
        re.compile(r"\bas\s+any\b"),
        "TypeScript type-safety bypass ('as any') detected.",
    ),
)
_CSS_RULES: Tuple[Tuple[str, str, re.Pattern[str], str], ...] = (
    (
        "FE-CSS-UNSAFE-URL",
        "HIGH",
        re.compile(r"url\(\s*['\"]?\s*javascript:|expression\s*\(", re.IGNORECASE),
        "Unsafe active script construct in CSS detected.",
    ),
)


def _consume_quoted_span(code: str, start: int, quote: str) -> Tuple[str, int]:
    chars, i, n = [code[start]], start + 1, len(code)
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
    newlines, i, n = [], start + 2, len(code)
    while i < n and not (code[i] == "*" and i + 1 < n and code[i + 1] == "/"):
        if code[i] == "\n":
            newlines.append("\n")
        i += 1
    return "".join(newlines), min(n, i + 2)


def _skip_regex_flags(code: str, start: int) -> int:
    j, n = start, len(code)
    while j < n and code[j].isalpha():
        j += 1
    return j


def _advance_regex_char(code: str, j: int, in_class: bool) -> Tuple[int, bool, bool]:
    ch, n = code[j], len(code)
    if ch in ("\n", "\r") or (ch == "\\" and (j + 1 >= n or code[j + 1] in ("\n", "\r"))):
        return -1, in_class, False
    if ch == "\\":
        return j + 2, in_class, False
    if ch == "[":
        return j + 1, True, False
    if ch == "]" and in_class:
        return j + 1, False, False
    if ch == "/" and not in_class:
        return _skip_regex_flags(code, j + 1), in_class, True
    return j + 1, in_class, False


def _try_consume_regex_literal(code: str, start: int) -> Optional[Tuple[str, int]]:
    n, j, in_class = len(code), start + 1, False
    while j < n:
        j, in_class, done = _advance_regex_char(code, j, in_class)
        if j < 0:
            return None
        if done:
            return code[start:j], j
    return None


def _consume_ident_or_num(code: str, start: int) -> Tuple[str, int, bool]:
    n, ch, j = len(code), code[start], start + 1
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
    n, nxt = len(code), (code[i + 1] if i + 1 < len(code) else "")
    if nxt == "*":
        span, next_i = _consume_block_comment(code, i)
        return span, next_i, can_start_regex
    if not is_css and nxt == "/":
        nl = code.find("\n", i + 2)
        return "", (n if nl < 0 else nl), can_start_regex
    if (
        not is_css
        and can_start_regex
        and (matched := _try_consume_regex_literal(code, i)) is not None
    ):
        return matched[0], matched[1], False
    return "/", i + 1, True


def _step_lexer_token(
    code: str, i: int, is_css: bool, can_start_regex: bool
) -> Tuple[str, int, bool]:
    ch = code[i]
    if ch in ("'", '"', "`"):
        span, next_i = _consume_quoted_span(code, i, ch)
        return span, next_i, False
    if ch == "/":
        return _step_slash_token(code, i, is_css, can_start_regex)
    if ch.isalpha() or ch in ("_", "$") or ch.isdigit():
        return _consume_ident_or_num(code, i)
    return ch, i + 1, (can_start_regex if ch.isspace() else (ch not in (")", "]", ".")))


def _strip_comments_preserve_lines(code: str, is_css: bool = False) -> str:
    """Rimuove commenti /* ... */ e // preservando stringhe, regex JS/TS e numeri di riga."""
    out, i, n, can_start_regex = [], 0, len(code), True
    while i < n:
        piece, i, can_start_regex = _step_lexer_token(code, i, is_css, can_start_regex)
        if piece:
            out.append(piece)
    return "".join(out)


def _scan_js_ts_lines(
    raw_lines: List[str], clean_lines: List[str], file_path: str
) -> List[QualityDiffViolation]:
    violations: List[QualityDiffViolation] = []
    for idx, (raw_ln, clean_ln) in enumerate(zip(raw_lines, clean_lines), start=1):
        if _TS_BYPASS_COMMENT_RE.search(raw_ln):
            violations.append(
                QualityDiffViolation(
                    rule_id="FE-TS-BYPASS",
                    file_path=file_path,
                    line_number=idx,
                    severity="MEDIUM",
                    message="TypeScript suppression directive (@ts-ignore/@ts-nocheck) detected.",
                )
            )
        violations.extend(
            QualityDiffViolation(
                rule_id=rid, file_path=file_path, line_number=idx, severity=sev, message=msg
            )
            for rid, sev, pat, msg in _JS_TS_RULES
            if pat.search(clean_ln)
        )
        if _INLINE_HEX_RE.search(clean_ln) and not _CSS_CUSTOM_PROP_RE.search(clean_ln):
            violations.append(
                QualityDiffViolation(
                    rule_id="FE-INLINE-HEX",
                    file_path=file_path,
                    line_number=idx,
                    severity="LOW",
                    message="Hardcoded inline hex color detected outside CSS custom properties.",
                )
            )
    return violations


def _scan_css_lines(clean_lines: List[str], file_path: str) -> List[QualityDiffViolation]:
    violations: List[QualityDiffViolation] = []
    for idx, clean_ln in enumerate(clean_lines, start=1):
        violations.extend(
            QualityDiffViolation(
                rule_id=rid, file_path=file_path, line_number=idx, severity=sev, message=msg
            )
            for rid, sev, pat, msg in _CSS_RULES
            if pat.search(clean_ln)
        )
        if _INLINE_HEX_RE.search(clean_ln) and not _CSS_CUSTOM_PROP_RE.search(clean_ln):
            violations.append(
                QualityDiffViolation(
                    rule_id="FE-INLINE-HEX",
                    file_path=file_path,
                    line_number=idx,
                    severity="LOW",
                    message="Hardcoded inline hex color detected outside CSS custom properties.",
                )
            )
    return violations


def _scan_frontend_single(code: str, file_path: str, ext: str) -> List[QualityDiffViolation]:
    raw_lines = code.splitlines()
    clean_lines = _strip_comments_preserve_lines(code, is_css=(ext == ".css")).splitlines()
    if len(clean_lines) < len(raw_lines):
        clean_lines.extend([""] * (len(raw_lines) - len(clean_lines)))
    return (
        _scan_css_lines(clean_lines, file_path)
        if ext == ".css"
        else _scan_js_ts_lines(raw_lines, clean_lines, file_path)
    )


def _group_violations_by_line(
    violations: List[QualityDiffViolation],
) -> Dict[int, List[QualityDiffViolation]]:
    grouped: Dict[int, List[QualityDiffViolation]] = {}
    for viol in violations:
        grouped.setdefault(int(viol.line_number or 0), []).append(viol)
    return grouped


def _filter_equal_hunk(
    i1: int,
    i2: int,
    j1: int,
    pre_by_ln: Dict[int, List[QualityDiffViolation]],
    post_by_ln: Dict[int, List[QualityDiffViolation]],
) -> List[QualityDiffViolation]:
    out: List[QualityDiffViolation] = []
    for offset in range(i2 - i1):
        pre_rules = Counter(v.rule_id for v in pre_by_ln.get(i1 + offset + 1, ()))
        for post_v in post_by_ln.get(j1 + offset + 1, ()):
            if pre_rules[post_v.rule_id] > 0:
                pre_rules[post_v.rule_id] -= 1
            else:
                out.append(post_v)
    return out


def _filter_replace_hunk(
    i1: int,
    i2: int,
    j1: int,
    j2: int,
    pre_lines: List[str],
    post_lines: List[str],
    pre_by_ln: Dict[int, List[QualityDiffViolation]],
    post_by_ln: Dict[int, List[QualityDiffViolation]],
) -> List[QualityDiffViolation]:
    pre_counts: Counter[Tuple[str, str]] = Counter()
    for ln in range(i1 + 1, i2 + 1):
        txt = pre_lines[ln - 1].strip() if 1 <= ln <= len(pre_lines) else ""
        for v in pre_by_ln.get(ln, ()):
            pre_counts[(v.rule_id, txt)] += 1
    out: List[QualityDiffViolation] = []
    for ln in range(j1 + 1, j2 + 1):
        txt = post_lines[ln - 1].strip() if 1 <= ln <= len(post_lines) else ""
        for v in post_by_ln.get(ln, ()):
            if pre_counts[(key := (v.rule_id, txt))] > 0:
                pre_counts[key] -= 1
            else:
                out.append(v)
    return out


def _scan_frontend_differential(
    pre_code: str, post_code: str, file_path: str, ext: str
) -> List[QualityDiffViolation]:
    if pre_code == post_code:
        return []
    if not pre_code:
        return _scan_frontend_single(post_code, file_path, ext)
    pre_by_ln, post_by_ln = (
        _group_violations_by_line(_scan_frontend_single(pre_code, file_path, ext)),
        _group_violations_by_line(_scan_frontend_single(post_code, file_path, ext)),
    )
    pre_lines, post_lines, out = pre_code.splitlines(), post_code.splitlines(), []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, pre_lines, post_lines).get_opcodes():
        if tag == "equal":
            out.extend(_filter_equal_hunk(i1, i2, j1, pre_by_ln, post_by_ln))
        elif tag == "replace":
            out.extend(
                _filter_replace_hunk(i1, i2, j1, j2, pre_lines, post_lines, pre_by_ln, post_by_ln)
            )
        elif tag == "insert":
            for ln in range(j1 + 1, j2 + 1):
                out.extend(post_by_ln.get(ln, ()))
    return out


def scan_frontend_code(
    code: str, file_path: str, pre_code: Optional[str] = None
) -> List[QualityDiffViolation]:
    """
    Scansiona una sorgente Frontend (.ts, .tsx, .js, .jsx, .mjs, .css) con supporto differenziale e
    FE-MAX-LOC.
    """
    if (ext := Path(file_path).suffix.lower()) not in FRONTEND_EXTENSIONS:
        return []
    viols = (
        _scan_frontend_single(code, file_path, ext)
        if pre_code is None
        else _scan_frontend_differential(pre_code, code, file_path, ext)
    )
    if (loc_v := run_fe_max_loc_check(code, file_path, pre_code=pre_code)) is not None:
        viols.append(loc_v)
    return viols


def _resolve_frontend_pre_code(
    fpath: Path, root_dir: Path, pre_root: Optional[Path]
) -> Optional[str]:
    if pre_root is not None:
        cand = pre_root / (fpath.relative_to(root_dir) if root_dir.is_dir() else Path(fpath.name))
        return cand.read_text(encoding="utf-8-sig", errors="replace") if cand.is_file() else ""
    resolved = fpath.resolve()
    idx, rel_parts, _lane = strip_staging_rel_parts(resolved.parts)
    if idx < 0:
        return None
    if not rel_parts:
        return ""
    prod_cand = Path(*resolved.parts[:idx]).joinpath(*rel_parts) if idx > 0 else Path(*rel_parts)
    return (
        prod_cand.read_text(encoding="utf-8-sig", errors="replace")
        if (prod_cand.is_file() and prod_cand != resolved)
        else ""
    )


def _walk_fe_files(
    root: Path, ext_set: Set[str], skip_set: Set[str], *, excl_lanes: bool = False
) -> List[Path]:
    if not root.exists():
        return []
    if root.is_file():
        return [root] if root.suffix.lower() in ext_set else []
    if not root.is_dir():
        return []
    found: List[Path] = []
    for walk_root, dirs, files in os.walk(root, topdown=True, followlinks=False):
        wp = Path(walk_root)
        rel_parts = wp.relative_to(root).parts
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in skip_set and not (excl_lanes and is_lane_container_entry((*rel_parts, d)))
        )
        for fn in sorted(files):
            fp = wp / fn
            if fp.suffix.lower() in ext_set and fp.is_file():
                found.append(fp)
    return sorted(found)


def _collect_frontend_candidates(root_dir: Path) -> List[Path]:
    if root_dir.is_file():
        return [root_dir]
    if any(part in _SKIP_DIRS for part in root_dir.parts):
        return []
    return _walk_fe_files(
        root_dir,
        FRONTEND_EXTENSIONS,
        _SKIP_DIRS,
        excl_lanes=(root_dir.resolve().name == ".staging"),
    )


def scan_frontend_directory(
    root_dir: Path, pre_root: Optional[Path] = None
) -> List[QualityDiffViolation]:
    """Scansiona ricorsivamente i file Frontend sotto root_dir escludendo vendor dir e lanes/."""
    if not root_dir.exists():
        return []
    violations: List[QualityDiffViolation] = []
    for fpath in _collect_frontend_candidates(root_dir):
        violations.extend(
            scan_frontend_code(
                fpath.read_text(encoding="utf-8-sig", errors="replace"),
                fpath.as_posix(),
                pre_code=_resolve_frontend_pre_code(fpath, root_dir, pre_root),
            )
        )
    return violations


def _iter_fe_subroots(
    target: Path, prod_root: Path, stage_root: Path
) -> List[Tuple[Path, Path, bool]]:
    t_res = target.resolve()
    if stage_root.is_dir() and t_res.is_relative_to(stage_root):
        return [
            (prod_root / t_res.relative_to(stage_root), prod_root, False),
            (t_res, stage_root, True),
        ]
    if t_res.is_relative_to(prod_root):
        return [
            (t_res, prod_root, False),
            (stage_root / t_res.relative_to(prod_root), stage_root, True),
        ]
    return [(t_res, t_res.parent, False)]


def _iter_fe_entries(sub: Path, ext_set: Set[str], skip_set: Set[str]) -> List[Path]:
    if any(part in skip_set for part in sub.parts):
        return []
    return _walk_fe_files(sub, ext_set, skip_set, excl_lanes=(sub.resolve().name == ".staging"))


def _merge_fe_entry(
    fpath: Path,
    base: Path,
    is_stg: bool,
    excl_lanes: bool,
    deleted_norm: Set[str],
    fe_map: Dict[str, Path],
) -> None:
    res = fpath.resolve()
    if not res.is_relative_to(base):
        return
    rel_p = res.relative_to(base)
    if (not is_stg and ".staging" in rel_p.parts) or (
        is_stg and excl_lanes and is_lane_container_entry(rel_p.parts)
    ):
        return
    rel_k = rel_p.as_posix()
    fe_map.pop(_norm_rel(rel_k), None) if is_deleted_rel_path(
        rel_k, deleted_norm
    ) else fe_map.__setitem__(_norm_rel(rel_k), fpath)


def collect_overlay_frontend_files(
    targets_to_scan: Sequence[Path],
    prod_root: Path,
    stage_root: Path,
    deleted_norm: Set[str],
    fe_exts: Sequence[str],
    skip_dirs: Sequence[str],
) -> List[Path]:
    """Costruisce la lista overlaid dei file Frontend sotto targets_to_scan."""
    fe_map: Dict[str, Path] = {}
    ext_set = {e.lower() for e in fe_exts}
    skip_set = set(skip_dirs)
    excl_lanes = stage_root.name == ".staging"
    for target in targets_to_scan:
        for sub, base, is_stg in _iter_fe_subroots(target, prod_root, stage_root):
            for fpath in _iter_fe_entries(sub, ext_set, skip_set):
                _merge_fe_entry(fpath, base, is_stg, excl_lanes, deleted_norm, fe_map)
    return sorted(dict.fromkeys(fe_map.values()))


def _scan_overlay_frontend(
    targets_to_scan: List[Path], overlay_ctx: Tuple[Path, Path, Set[str]]
) -> List[Any]:
    prod_root, stage_root, deleted_norm = overlay_ctx
    fe_files = collect_overlay_frontend_files(
        targets_to_scan,
        prod_root,
        stage_root,
        deleted_norm,
        sorted(FRONTEND_EXTENSIONS),
        sorted(_SKIP_DIRS),
    )
    violations: List[Any] = []
    for fpath in fe_files:
        pre_code = (
            _resolve_frontend_pre_code(fpath, stage_root, prod_root)
            if (stage_root.is_dir() and fpath.resolve().is_relative_to(stage_root))
            else None
        )
        violations.extend(
            scan_frontend_code(
                fpath.read_text(encoding="utf-8-sig", errors="replace"),
                fpath.as_posix(),
                pre_code=pre_code,
            )
        )
    return violations


def _collect_frontend_diff_violations(
    targets_to_scan: List[Path], overlay_ctx: Optional[Tuple[Path, Path, Set[str]]] = None
) -> List[Any]:
    return (
        _scan_overlay_frontend(targets_to_scan, overlay_ctx)
        if overlay_ctx is not None
        else [v for root in targets_to_scan for v in scan_frontend_directory(root)]
    )


__all__ = [
    "FRONTEND_EXTENSIONS",
    "collect_overlay_frontend_files",
    "scan_frontend_code",
    "scan_frontend_directory",
]
