# -*- coding: utf-8 -*-
"""Scansione SAST/Mojibake/JSON/Mock/Taint in Overlay, audit Markdown, grounding TAS e CoVe."""

from __future__ import annotations

import ast
import json
import posixpath
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from _internal.nk_common import HALLUCINATED_SCRIPT_DENYLIST
from _internal.nk_common.io import is_lane_container_entry  # noqa: F401
from _internal.nk_common.paths import resolve_staging_dir, strip_staging_rel_parts  # noqa: F401
from _internal.rsi_convergence_engine import (
    EXCLUDED_SCAN_DIRS,
    _collect_overlay_md_files,
    _get_cached_file_and_ast,
    _is_excluded_rel_path,
    _workspace_root,
    get_ast_guard_validator,
    get_report_grounding_validator,
    load_staging_deleted_set_impl,
    normalize_rel_for_root,
    resolve_effective_staging,
)
from _internal.rsi_convergence_engine.profiles import build_lane_optional_kwargs, resolve_audit_staging_dir
from _internal.rsi_convergence_engine.report_sanitizers import audit_sast_report_payload

_IGNORED_CLI_FLAGS = frozenset({"--porcelain", "--tb=short", "--version"})
_MD_LINK_RE = re.compile(r"\]\(([^\)\r\n]+)\)")
_MD_SCRIPT_RE = re.compile(r"scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?[a-zA-Z0-9_]+\.py)")
_MD_NEGATION_RE = re.compile(r"\b(?:inesistent\w*|allucinat\w*|non\s+esist\w*|denylist\w*|vietat\w*|proibit\w*|rimoss\w*|mai\s+usar\w*)\b", re.IGNORECASE)
_SKIP_LINK_PREFIXES = ("http://", "https://", "file://", "#", "conversation://", "mailto:")
_SPECIAL_LINK_CHARS = frozenset("*?{}^$[]\\<>")
_MOCK_IMPORT_MODS: Set[str] = {"unittest.mock", "mock", "pytest_mock"}
_MOCK_FROM_NAMES: Set[str] = {"MagicMock", "AsyncMock", "NonCallableMock", "Mock", "patch"}
_MOCK_ATTR_OR_NAMES: Set[str] = {"MagicMock", "AsyncMock", "NonCallableMock"}
_SKIP_SCAN_PARTS: Set[str] = {"__pycache__", ".git", ".venv", "node_modules", ".pytest_cache"}
_SP_ALIAS_FUNCS = frozenset(("run", "Popen", "call", "check_output", "check_call"))
_BUILTIN_TAINT_FUNCS = frozenset(("eval", "exec"))


def _strip_fenced_code(text: str) -> str:
    """Rimuove i blocchi di codice recintati per evitare falsi positivi sui link."""
    out_lines: List[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            out_lines.append("")
            continue
        out_lines.append("" if in_fence else line)
    return "\n".join(out_lines)


def _is_valid_md_link_target(
    link_path: str, resolved_md: Path, resolved_root: Path, logical_dir: str,
    resolve_candidate_fn: Callable[[Path, str], Path], del_set: Set[str],
) -> bool:
    norm_link = link_path.replace("\\", "/")
    cand_rel = normalize_rel_for_root(resolved_root, posixpath.normpath(f"{logical_dir}/{norm_link}") if logical_dir else posixpath.normpath(norm_link))
    if (resolved_md.parent / link_path).exists() and (cand_rel.startswith("..") or cand_rel not in del_set):
        return True
    if not cand_rel.startswith("..") and cand_rel not in del_set and resolve_candidate_fn(resolved_root, cand_rel).exists():
        return True
    root_rel = normalize_rel_for_root(resolved_root, norm_link)
    return bool(root_rel) and root_rel not in del_set and resolve_candidate_fn(resolved_root, root_rel).exists()


def _check_markdown_links(
    prose_only: str, resolved_md: Path, resolved_root: Path, logical_rel: str,
    logical_dir: str, resolve_candidate_fn: Callable[[Path, str], Path], del_set: Set[str],
) -> List[str]:
    """Verifica tutti i link relativi presenti nel documento Markdown."""
    broken: List[str] = []
    for match in _MD_LINK_RE.finditer(prose_only):
        raw_inner = match.group(1).strip()
        if not raw_inner or raw_inner.startswith(_SKIP_LINK_PREFIXES):
            continue
        link_path = re.split(r'\s+["\']', raw_inner, maxsplit=1)[0].strip().split("#", 1)[0].strip().strip("<>")
        if link_path and not any(ch in _SPECIAL_LINK_CHARS for ch in link_path) and not _is_valid_md_link_target(link_path, resolved_md, resolved_root, logical_dir, resolve_candidate_fn, del_set):
            broken.append(f"{logical_rel} -> {raw_inner}")
    return broken


def _check_markdown_scripts(
    content: str, resolved_root: Path, logical_rel: str,
    resolve_candidate_fn: Callable[[Path, str], Path], del_set: Set[str],
) -> List[str]:
    """Verifica gli script referenziati e i nomi vietati in un documento Markdown."""
    phantom, seen = [], set()
    hub_root = _workspace_root() if callable(_workspace_root) else _workspace_root
    for line in content.splitlines():
        if _MD_NEGATION_RE.search(line):
            continue
        for m_sc in _MD_SCRIPT_RE.finditer(line):
            rel_sc = f"scripts/{m_sc.group(1).replace(chr(92), '/')}"
            if rel_sc in seen:
                continue
            is_hub_ref = line[: m_sc.start()].lower().endswith(("nk_hub/", "nk_hub\\"))
            is_missing = (not (hub_root / rel_sc).exists() and not (hub_root / ".staging" / rel_sc).exists()) if is_hub_ref else (rel_sc in del_set or not resolve_candidate_fn(resolved_root, rel_sc).exists())
            if is_missing:
                seen.add(rel_sc)
                phantom.append(f"{logical_rel}: script mancante '{rel_sc}'")
        for h_sc in HALLUCINATED_SCRIPT_DENYLIST:
            if h_sc not in seen and re.search(rf"\b{re.escape(h_sc)}\b", line, re.IGNORECASE):
                seen.add(h_sc)
                phantom.append(f"{logical_rel}: script vietato '{h_sc}'")
    return phantom


def _normalize_deleted_rel_set(items: Any) -> Set[str]:
    return {re.sub(r"^(?:\./)+", "", str(item).strip().replace("\\", "/")).lstrip("/") for item in (items or ()) if str(item).strip()}


def audit_markdown_doc_references(
    md_file: Path, content: str, root: Path, resolve_candidate_fn: Callable[[Path, str], Path],
    deleted_rel: Optional[Set[str]] = None, check_scripts: bool = True,
) -> Tuple[List[str], List[str]]:
    """Verifica link relativi rotti e script mancanti o vietati nei documenti attivi."""
    del_set = _normalize_deleted_rel_set(deleted_rel)
    resolved_root, resolved_md = Path(root).resolve(), Path(md_file).resolve()
    try:
        rel_md = resolved_md.relative_to(resolved_root).as_posix()
    except ValueError:
        rel_md = resolved_md.name
    stg_idx, rel_after, _lane = strip_staging_rel_parts(Path(rel_md).parts)
    logical_rel = "/".join(rel_after) if stg_idx == 0 else rel_md
    broken_links = _check_markdown_links(_strip_fenced_code(content), resolved_md, resolved_root, logical_rel, posixpath.dirname(logical_rel), resolve_candidate_fn, del_set)
    phantom_scripts = _check_markdown_scripts(content, resolved_root, logical_rel, resolve_candidate_fn, del_set) if check_scripts else []
    return broken_links, phantom_scripts


def _should_skip_overlay_prod(p: Path, root: Path, is_hub_root: bool, idx: int, staging_excluded: Set[str]) -> bool:
    rel_parts = p.relative_to(root).parts
    if ".staging" in rel_parts:
        return True
    if is_hub_root and idx > 0:
        return _is_excluded_rel_path(p, root)
    return (not is_hub_root) and any(part in staging_excluded for part in rel_parts)


def _collect_prod_overlay_files(root: Path, deleted_rel: Set[str], staging_excluded: Set[str], overlay_map: Dict[str, Path]) -> None:
    is_hub_root = root.resolve() == _workspace_root.resolve()
    sub_dirs = [root / s for s in ("scripts", "tests", ".agents", "nk_genome", "nk_tracking") if (root / s).is_dir()]
    base_dirs = ([root] + sub_dirs) if is_hub_root else [root]
    for idx, base in enumerate(base_dirs):
        iterator = base.iterdir() if (is_hub_root and idx == 0) else base.rglob("*")
        for p in iterator:
            if not (p.is_file() and p.suffix in (".py", ".md", ".json")) or _should_skip_overlay_prod(p, root, is_hub_root, idx, staging_excluded):
                continue
            if (rel_k := p.relative_to(root).as_posix()) not in deleted_rel:
                overlay_map[rel_k] = p


def _collect_stg_overlay_entries(stg_root: Path, staging_excluded: Set[str], overlay_map: Dict[str, Path], exclude_lanes: Optional[bool] = None) -> None:
    """Raccoglie i file .py/.md/.json da staging_dir o lane escludendo lanes/ in legacy."""
    if not stg_root.is_dir():
        return
    is_base_stg = (stg_root.name == ".staging") if exclude_lanes is None else bool(exclude_lanes)
    for p in stg_root.rglob("*"):
        if not p.is_file() or p.suffix not in (".py", ".md", ".json"):
            continue
        rel_parts = p.relative_to(stg_root).parts
        if (is_base_stg and rel_parts and is_lane_container_entry(rel_parts)) or any(part in staging_excluded for part in rel_parts):
            continue
        overlay_map[p.relative_to(stg_root).as_posix()] = p


def _collect_overlay_scan_files(root: Path, deleted_rel: Set[str], lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> List[Path]:
    """Raccoglie i file .py, .md e .json attivi in overlay .staging/ > produzione."""
    staging_excluded, overlay_map = EXCLUDED_SCAN_DIRS - {".staging"}, {}
    _collect_prod_overlay_files(root, deleted_rel, staging_excluded, overlay_map)
    stg_root = resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    _collect_stg_overlay_entries(stg_root, staging_excluded, overlay_map, exclude_lanes=(lane_id is None and staging_dir is None and stg_root.name == ".staging"))
    return sorted({p.resolve() for p in overlay_map.values()})


def _audit_external_sast_report(sast_report: Optional[Path | str]) -> Tuple[int, List[str]]:
    if sast_report is None:
        return 0, []
    rep_chk = audit_sast_report_payload(sast_report)
    sast_count = int(rep_chk.get("sast_critical", 0))
    return (max(1, sast_count), list(rep_chk.get("violations", []))) if not rep_chk.get("passed", False) else (sast_count, [])


def _collect_deleted_and_overlay_files(engine: Any, root: Path, lane_id: Optional[str], staging_dir: Optional[Path]) -> List[Path]:
    raw_del = load_staging_deleted_set_impl(root, lane_id=lane_id, staging_dir=staging_dir) if (lane_id is not None or staging_dir is not None) else engine._load_staging_deleted_set(root)
    return _collect_overlay_scan_files(root, _normalize_deleted_rel_set(raw_del), lane_id=lane_id, staging_dir=staging_dir)


def _scan_py_sast_entry(agv_cls: Any, fpath: Path, text: str, rel_label: str) -> List[str]:
    try:
        v_list = agv_cls.check_sast_constructs(text, target_file=fpath.as_posix())
    except TypeError:
        v_list = agv_cls.check_sast_constructs(text)
    return [f"{rel_label}: {v.message}" for v in v_list[:3]] if v_list else []


def _count_all_py_sast(agv_cls: Any, fpath: Path, text: str, errs: List[str]) -> int:
    if len(errs) < 3:
        return len(errs)
    try:
        return len(agv_cls.check_sast_constructs(text, target_file=fpath.as_posix()))
    except TypeError:
        return len(agv_cls.check_sast_constructs(text))


def scan_sast_and_mojibake_impl(
    engine: Any, root: Path, sast_report: Optional[Path | str] = None,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Scansiona .staging/ e produzione (codice, JSON e doc) per SAST, syntax e U+FFFD."""
    sast_count, sast_issues = _audit_external_sast_report(sast_report)
    mojibake_files, invalid_json_files, agv_cls, agv_checked = [], [], None, False
    unique_files = _collect_deleted_and_overlay_files(engine, root, lane_id, staging_dir)
    for fpath in unique_files:
        try:
            rel_label = fpath.relative_to(root.resolve()).as_posix()
        except ValueError:
            rel_label = fpath.name
        suffix_low = fpath.suffix.lower()
        try:
            text, _cached_ast = _get_cached_file_and_ast(fpath)
        except OSError as exc:
            if suffix_low == ".py":
                sast_count += 1
                sast_issues.append(f"{rel_label}: errore lettura file ({exc})")
            else:
                invalid_json_files.append(f"{rel_label}: errore lettura file ({exc})")
            continue
        if "\ufffd" in text:
            mojibake_files.append(rel_label)
        if suffix_low == ".json":
            try:
                json.loads(text)
            except (json.JSONDecodeError, ValueError) as exc:
                invalid_json_files.append(f"{rel_label}: {exc}")
        elif suffix_low == ".py":
            if not agv_checked:
                agv_cls, agv_checked = get_ast_guard_validator(), True
            if agv_cls is None:
                sast_count += 1
                sast_issues.append(f"{rel_label}: ASTGuardValidator non disponibile (fail-closed)")
                continue
            if errs := _scan_py_sast_entry(agv_cls, fpath, text, rel_label):
                sast_count += _count_all_py_sast(agv_cls, fpath, text, errs)
                sast_issues.extend(errs)
    return {
        "passed": sast_count == 0 and not mojibake_files and not invalid_json_files,
        "sast_critical": sast_count, "sast_issues": sast_issues,
        "mojibake_count": len(mojibake_files), "mojibake_files": mojibake_files,
        "invalid_json_count": len(invalid_json_files), "invalid_json_files": invalid_json_files,
        "scanned_files": unique_files,
    }


def audit_tas_reports_impl(
    engine: Any, root: Path, verified_files: List[Path], violations: List[str], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Verifica Grounding dei report TAS (tas_certification_report*.md)."""
    hallucinated_refs_count, tas_grounding_reports = 0, []
    verify_report_grounding = get_report_grounding_validator()
    if verify_report_grounding is None:
        violations.append("verify_report_grounding non disponibile (fail-closed)")
        return 1, {"passed": False, "reports_checked": 0, "hallucinated_refs": 1, "details": [], "error": "report_grounding_validator_unavailable"}
    tas_deleted = engine._load_staging_deleted_set(root, **build_lane_optional_kwargs(engine._load_staging_deleted_set, {}, lane_id=lane_id, staging_dir=staging_dir))
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    tas_map: Dict[str, Path] = {}
    for is_stg, rep_dir in ((False, root / "nk_tracking" / "reports_and_briefs"), (True, stg_dir / "nk_tracking" / "reports_and_briefs")):
        if not rep_dir.is_dir():
            continue
        for t_pat in ("tas_certification_report*.md", "TAS_Report_*.md"):
            for rep_p in sorted(rep_dir.glob(t_pat)):
                if rep_p.is_file() and (is_stg or rep_p.relative_to(root).as_posix() not in tas_deleted):
                    tas_map[rep_p.name] = rep_p
    gr_kw = build_lane_optional_kwargs(verify_report_grounding, {}, lane_id=lane_id)
    for rep_name, rep_path in sorted(tas_map.items()):
        verified_files.append(rep_path)
        g_res = verify_report_grounding(rep_path, **gr_kw)
        tas_grounding_reports.append(g_res)
        if h_list := g_res.get("hallucinated_scripts", []):
            hallucinated_refs_count += len(h_list)
            violations.append(f"{rep_name}: script allucinati rilevati da verify_report_grounding: {h_list}")
    return hallucinated_refs_count, {"passed": hallucinated_refs_count == 0, "reports_checked": len(tas_grounding_reports), "hallucinated_refs": hallucinated_refs_count, "details": tas_grounding_reports}


def _collect_ast_cli_flags(tree: ast.AST) -> Set[str]:
    found: Set[str] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        val = node.value.strip()
        if not (val.startswith("--") and "*" not in val and val not in _IGNORED_CLI_FLAGS):
            continue
        tok = val.split("=", 1)[0]
        if tok not in _IGNORED_CLI_FLAGS and re.match(r"^--[a-zA-Z0-9][a-zA-Z0-9_-]*$", tok):
            found.add(tok)
    return found


def _merge_subpkg_py_dir(sub_map: Dict[str, Path], sub_dir: Path) -> None:
    if sub_dir.is_dir():
        for py_f in sorted(sub_dir.glob("*.py")):
            sub_map[py_f.name] = py_f


def _collect_internal_subpkg_files(script_path: Path, *, staging_dir: Optional[Path] = None) -> List[Path]:
    """Raccoglie i moduli _internal/<stem>/*.py unendo produzione e overlay .staging/."""
    if script_path.parent.name != "scripts":
        return []
    sub_map: Dict[str, Path] = {}
    stg_idx, _r, _l = strip_staging_rel_parts(script_path.parts)
    if stg_idx >= 0:
        _merge_subpkg_py_dir(sub_map, Path(*script_path.parts[:stg_idx]) / "scripts" / "_internal" / script_path.stem)
    _merge_subpkg_py_dir(sub_map, script_path.parent / "_internal" / script_path.stem)
    if stg_idx < 0 and staging_dir is not None:
        _merge_subpkg_py_dir(sub_map, Path(staging_dir) / "scripts" / "_internal" / script_path.stem)
    return [sub_map[k] for k in sorted(sub_map)]


def extract_script_supported_flags_impl(script_path: Path, *, staging_dir: Optional[Path] = None) -> Set[str]:
    """Estrae i flag CLI --flag supportati nell'AST inclusi i sottomoduli _internal/<stem>."""
    if not script_path.exists() or not script_path.is_file():
        return set()
    flags, scan_paths = set(), [script_path, *_collect_internal_subpkg_files(script_path, staging_dir=staging_dir)]
    for cand_p in scan_paths:
        try:
            source_text, tree = _get_cached_file_and_ast(cand_p)
        except OSError:
            continue
        if tree is None:
            continue
        if any(tok in source_text for tok in ("argparse", "ArgumentParser", "sys.argv")):
            flags.add("--help")
        flags.update(_collect_ast_cli_flags(tree))
    return flags


def _resolve_cove_line_end(content: str, match_end: int, limit_end: Optional[int]) -> int:
    line_end = content.find("\n", match_end)
    bound = len(content) if line_end == -1 else line_end
    return min(bound, limit_end) if limit_end is not None else bound


def extract_cove_args_tail(content: str, match_start: int, match_end: int, *, limit_end: Optional[int] = None) -> str:
    """Estrae gli argomenti sulla riga corrente rispettando apici e delimitatori."""
    line_start = content.rfind("\n", 0, match_start) + 1
    tail_end = _resolve_cove_line_end(content, match_end, limit_end)
    if content[line_start:match_start].count("`") % 2 == 1 and (close_tick := content.find("`", match_end, tail_end)) != -1:
        tail_end = close_tick
    m_tail = re.match(r"""^['"]?[ \t]+(.*)$""", content[match_end:tail_end])
    if not m_tail:
        return ""
    sanitized = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', m_tail.group(1))
    return re.split(r"&&|\|\||[;|]", sanitized, maxsplit=1)[0]


def _resolve_script_flag_entry(
    engine: Any, root: Path, script_rel: str, flag_cache: Dict[str, Tuple[bool, Set[str]]], *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Tuple[bool, Set[str]]:
    if script_rel not in flag_cache:
        cand_kw = build_lane_optional_kwargs(engine._resolve_candidate, {}, lane_id=lane_id, staging_dir=staging_dir)
        cand_script = engine._resolve_candidate(root, f"scripts/{script_rel}", **cand_kw)
        if not cand_script.exists():
            cand_script = engine._resolve_candidate(engine.workspace_root, f"scripts/{script_rel}", **cand_kw)
        exists = cand_script.exists() and cand_script.is_file()
        eff_stg, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
        flag_kw = build_lane_optional_kwargs(engine._extract_script_supported_flags, {}, staging_dir=eff_stg)
        flag_cache[script_rel] = (exists, engine._extract_script_supported_flags(cand_script, **flag_kw) if exists else set())
    return flag_cache[script_rel]


def _next_match_start(matches: List[re.Match[str]], idx: int) -> Optional[int]:
    return matches[idx + 1].start() if idx + 1 < len(matches) else None


def _extract_cove_script_rel(match: re.Match[str], pattern: re.Pattern[str]) -> str:
    raw_rel = match.group(1) if pattern.groups < 2 else (match.group(1) or match.group(2) or "")
    return raw_rel.replace("\\", "/")


def _build_cove_script_pattern(root: Path, stg_dir: Path) -> re.Pattern[str]:
    top_py: Set[str] = set()
    for scr_d in (root / "scripts", stg_dir / "scripts"):
        if scr_d.is_dir():
            top_py.update(p.name for p in scr_d.glob("*.py") if p.is_file() and p.name != "__init__.py")
    if not top_py:
        return re.compile(r"scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?[a-zA-Z0-9_]+\.py)")
    return re.compile(r"(?<![\w/\\])(?:scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?[a-zA-Z0-9_]+\.py)|(" + "|".join(sorted(map(re.escape, top_py))) + r"))(?!\w)")


def _inspect_md_cli_flags(
    md_file: Path, engine: Any, root: Path, pattern: re.Pattern[str], flag_cache: Dict[str, Tuple[bool, Set[str]]], invalid_flags: List[str],
    *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> int:
    try:
        content = md_file.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return 0
    checked, matches = 0, list(pattern.finditer(content))
    for idx, match in enumerate(matches):
        args_tail = extract_cove_args_tail(content, match.start(), match.end(), limit_end=_next_match_start(matches, idx))
        cited_flags = re.findall(r"(?<![-\w])(--(?:\*|[a-zA-Z0-9][a-zA-Z0-9_-]*))(?:=[^\s]*)?", args_tail) if args_tail else []
        if not cited_flags:
            continue
        script_rel = _extract_cove_script_rel(match, pattern)
        script_exists, supported = _resolve_script_flag_entry(engine, root, script_rel, flag_cache, lane_id=lane_id, staging_dir=staging_dir)
        for fl in cited_flags:
            checked += 1
            if not script_exists:
                invalid_flags.append(f"{md_file.name}: {script_rel} {fl} (script not found)")
            elif fl == "--*" or fl not in supported:
                invalid_flags.append(f"{md_file.name}: {script_rel} {fl}")
    return checked


def verify_cli_flags_cove_impl(engine: Any, root_dir: Optional[Path] = None, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Verifica i flag CLI su skill, agent e workflow inclusi moduli _internal e schemas."""
    root = Path(root_dir).resolve() if root_dir else engine.workspace_root
    invalid_flags, checked_invocations, flag_cache = [], 0, {}
    stg_dir, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
    has_agents_tree = (root / ".agents").is_dir() or (stg_dir / ".agents").is_dir()
    md_files = _collect_overlay_md_files(root, ".agents" if has_agents_tree else "", recursive=True, lane_id=lane_id, staging_dir=staging_dir)
    pattern = _build_cove_script_pattern(root, stg_dir)
    for md_file in md_files:
        checked_invocations += _inspect_md_cli_flags(md_file, engine, root, pattern, flag_cache, invalid_flags, lane_id=lane_id, staging_dir=staging_dir)
    return {"passed": not invalid_flags, "checked_flags_count": checked_invocations, "files_checked": len(md_files), "invalid_flags": invalid_flags}


def _is_non_test_py(fpath: Path, rel_parts: Tuple[str, ...]) -> bool:
    if fpath.suffix != ".py" or any(part in _SKIP_SCAN_PARTS for part in rel_parts) or "tests" in rel_parts:
        return False
    return not (fpath.name.startswith("test_") or fpath.name.endswith("_test.py"))


def _is_dynamic_sql_arg(arg_node: ast.AST) -> bool:
    if isinstance(arg_node, ast.JoinedStr) or (isinstance(arg_node, ast.BinOp) and isinstance(arg_node.op, (ast.Add, ast.Mod))):
        return True
    return isinstance(arg_node, ast.Call) and isinstance(arg_node.func, ast.Attribute) and arg_node.func.attr == "format"


def _reg_import_alias(node: ast.Import, os_mods: set[str], sp_mods: set[str], pk_funcs: set[str]) -> None:
    for al in node.names:
        alias = al.asname or al.name.split(".", 1)[0]
        if al.name == "os":
            os_mods.add(alias)
        elif al.name == "subprocess":
            sp_mods.add(alias)
        elif al.name in ("pickle", "_pickle"):
            pk_funcs.add(f"{alias}.loads")
        elif al.name == "builtins":
            pk_funcs.update((f"{alias}.eval", f"{alias}.exec"))


def _reg_from_alias(node: ast.ImportFrom, os_funcs: set[str], sp_funcs: set[str], pk_funcs: set[str]) -> None:
    mod = node.module or ""
    for al in node.names:
        local = al.asname or al.name
        if mod == "os" and al.name in ("system", "popen"):
            os_funcs.add(local)
        elif mod == "subprocess" and al.name in _SP_ALIAS_FUNCS:
            sp_funcs.add(local)
        elif (mod in ("pickle", "_pickle") and al.name == "loads") or (mod == "builtins" and al.name in _BUILTIN_TAINT_FUNCS):
            pk_funcs.add(local)


def _collect_taint_aliases(tree: ast.AST) -> Tuple[set[str], set[str], set[str], set[str], set[str]]:
    os_mods, os_funcs, sp_mods, sp_funcs, pk_funcs = {"os"}, set(), {"subprocess"}, set(), {"pickle.loads", "_pickle.loads", "builtins.eval", "builtins.exec"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _reg_import_alias(node, os_mods, sp_mods, pk_funcs)
        elif isinstance(node, ast.ImportFrom):
            _reg_from_alias(node, os_funcs, sp_funcs, pk_funcs)
    return os_mods, os_funcs, sp_mods, sp_funcs, pk_funcs


def _has_true_shell_kw(node: ast.Call) -> bool:
    return any(kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True for kw in node.keywords)


def _attr_call_taint(node: ast.Call, func: ast.Attribute, os_mods: set[str], sp_mods: set[str], pk_funcs: set[str]) -> int:
    base_id = func.value.id if isinstance(func.value, ast.Name) else ""
    if func.attr in ("execute", "executemany") and node.args and _is_dynamic_sql_arg(node.args[0]):
        return 1
    if (func.attr in ("system", "popen") and base_id in os_mods) or (func.attr in ("loads", "eval", "exec") and base_id and f"{base_id}.{func.attr}" in pk_funcs):
        return 1
    return 1 if (func.attr in _SP_ALIAS_FUNCS and (not base_id or base_id in sp_mods) and _has_true_shell_kw(node)) else 0


def _count_call_taint_and_mock(node: ast.Call, os_mods: set[str], os_funcs: set[str], sp_mods: set[str], sp_funcs: set[str], pk_funcs: set[str]) -> Tuple[int, int]:
    func = node.func
    if isinstance(func, ast.Attribute):
        return 0, _attr_call_taint(node, func, os_mods, sp_mods, pk_funcs)
    if isinstance(func, ast.Name):
        if func.id in _MOCK_ATTR_OR_NAMES:
            return 1, 0
        return 0, int(func.id in os_funcs or func.id in pk_funcs or func.id in _BUILTIN_TAINT_FUNCS or (func.id in sp_funcs and _has_true_shell_kw(node)))
    return 0, 0


def _count_import_from_mocks(node: ast.ImportFrom) -> int:
    mod = node.module or ""
    if mod in _MOCK_IMPORT_MODS or mod.startswith("unittest.mock."):
        return len(node.names)
    if mod == "unittest":
        return sum(1 for al in node.names if al.name == "mock")
    return sum(1 for al in node.names if al.name in _MOCK_FROM_NAMES) if "mock" in mod.lower() else 0


def _count_import_mocks(node: ast.AST) -> int:
    if isinstance(node, ast.Import):
        return sum(1 for al in node.names if al.name in _MOCK_IMPORT_MODS or al.name.startswith("unittest.mock."))
    return _count_import_from_mocks(node) if isinstance(node, ast.ImportFrom) else 0


def _collect_unittest_aliases(tree: ast.AST) -> set[str]:
    return {al.asname or al.name for n in ast.walk(tree) if isinstance(n, ast.Import) for al in n.names if al.name == "unittest"}


def _is_mock_attr(node: ast.Attribute, ut_mods: set[str]) -> bool:
    return node.attr in _MOCK_ATTR_OR_NAMES or (node.attr == "mock" and isinstance(node.value, ast.Name) and node.value.id in ut_mods)


def _scan_py_ast_for_mock_and_taint(tree: ast.AST) -> Tuple[int, int]:
    mocks, taint = 0, 0
    os_mods, os_funcs, sp_mods, sp_funcs, pk_funcs = _collect_taint_aliases(tree)
    ut_mods = _collect_unittest_aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mocks += _count_import_mocks(node)
        elif isinstance(node, ast.Call):
            cm, ct = _count_call_taint_and_mock(node, os_mods, os_funcs, sp_mods, sp_funcs, pk_funcs)
            mocks, taint = mocks + cm, taint + ct
        elif isinstance(node, ast.Attribute) and _is_mock_attr(node, ut_mods):
            mocks += 1
    return mocks, taint


def _is_active_non_test_py(fpath: Path, stg_root: Path, exclude_lanes: Optional[bool] = None) -> bool:
    rel_parts = fpath.relative_to(stg_root).parts
    is_base = (stg_root.name == ".staging") if exclude_lanes is None else bool(exclude_lanes)
    return not (is_base and rel_parts and is_lane_container_entry(rel_parts)) and _is_non_test_py(fpath, rel_parts)


def _scan_staging_py_entry(fpath: Path, stg_root: Path, flagged: List[str], exclude_lanes: Optional[bool] = None) -> Tuple[int, int, int]:
    if not _is_active_non_test_py(fpath, stg_root, exclude_lanes=exclude_lanes):
        return 0, 0, 0
    rel_str = fpath.relative_to(stg_root).as_posix()
    try:
        tree = ast.parse(fpath.read_text(encoding="utf-8-sig", errors="replace"), filename=str(fpath))
    except SyntaxError as exc:
        flagged.append(f"{rel_str}:L{exc.lineno or 0}")
        return 0, 0, 1
    m_cnt, t_cnt = _scan_py_ast_for_mock_and_taint(tree)
    if m_cnt > 0 or t_cnt > 0:
        flagged.append(rel_str)
    return m_cnt, t_cnt, 0


def _append_ast_scan_violations(violations: List[str], flagged: List[str], mock_total: int, taint_total: int, syntax_total: int) -> None:
    sample = ", ".join(flagged[:5])
    if mock_total > 0:
        violations.append(f"Mock vietati rilevati in .staging/ non-test: {mock_total} ({sample}).")
    if taint_total > 0:
        violations.append(f"Taint sink non sanitizzati rilevati in .staging/: {taint_total} ({sample}).")
    if syntax_total > 0:
        violations.append(f"SyntaxError AST rilevati in .staging/ non-test: {syntax_total} ({sample}).")


def scan_staging_ast_mock_and_taint_ext(
    root: Path, violations: List[str], lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Scansiona i file .py non-test in .staging/ via AST puro per mock, taint sink e SyntaxError."""
    use_root_stg = root.name == ".staging" and staging_dir is None and lane_id is None
    stg_root = root if use_root_stg else resolve_effective_staging(root, lane_id=lane_id, staging_dir=staging_dir)
    excl_lanes = lane_id is None and staging_dir is None and stg_root.name == ".staging"
    if not stg_root.is_dir():
        return {"passed": True, "skipped": True, "mock_count": 0, "sast_taint": 0, "syntax_errors": 0, "files": []}
    mock_total, taint_total, syntax_total, flagged = 0, 0, 0, []
    for fpath in sorted(stg_root.rglob("*.py")):
        m_cnt, t_cnt, s_cnt = _scan_staging_py_entry(fpath, stg_root, flagged, exclude_lanes=excl_lanes)
        mock_total, taint_total, syntax_total = mock_total + m_cnt, taint_total + t_cnt, syntax_total + s_cnt
    _append_ast_scan_violations(violations, flagged, mock_total, taint_total, syntax_total)
    return {"passed": (mock_total + taint_total + syntax_total) == 0, "skipped": False, "mock_count": mock_total, "sast_taint": taint_total, "syntax_errors": syntax_total, "files": flagged}
