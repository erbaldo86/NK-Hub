# -*- coding: utf-8 -*-
"""Oracle lock, report-conflict e verify_report_grounding per nk_transcript_tools."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.constants import HALLUCINATED_SCRIPT_DENYLIST, NK_LOCK_FILENAMES
from _internal.nk_common.lane_paths import resolve_staging_dir, validate_lane_id
from _internal.nk_common.oracle_lock import (
    _acquire_lock_mutex_state, compute_lf_sha256, has_oracle_sibling_scope,
    sha256_eol_matches,  # noqa: F401
    verify_oracle_lock_manifest, write_oracle_lock_manifest,
)
from _internal.nk_common.paths import resolve_workspace_root
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.win32_mutex import release_win32_mutex
from _internal.nk_transcript_tools.constants import validate_intent_brief_id

_GROUNDING_SCRIPT_PATH_RE = re.compile(r"scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?[a-zA-Z0-9_]+\.py)")
_GROUNDING_TABLE_SCRIPT_RE = re.compile(r"^\s*\|\s*(?:\d+\s*\|\s*)?`?(?:scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?))?([a-zA-Z0-9_]+\.py)`?\s*\|")
_EXPLICIT_SCRIPT_NEGATION_RE = re.compile(r"\b(?:inesistent\w*|allucinat\w*|non\s+esist\w*|denylist\w*|vietat\w*|proibit\w*|non\s+usar\w*|mai\s+usar\w*)\b", re.IGNORECASE)


def _expand_path_guard(raw_p: Path | str) -> Path:
    return Path(os.path.expandvars(str(raw_p)))


def _hash_benchmark_suite_dir(ws_root: Path, files_map: Dict[str, str], skip_fn: Any) -> None:
    bench_dir = ws_root / "nk_tracking" / "benchmark_suite"
    if not bench_dir.is_dir() or is_reparse_entry(bench_dir):
        return
    for bf in sorted(bench_dir.rglob("*.json")):
        if not skip_fn(bf, bench_dir):
            files_map[f"../nk_tracking/benchmark_suite/{bf.relative_to(bench_dir).as_posix()}"] = compute_lf_sha256(bf)


def _normalize_exclude_set(exclude_paths: Optional[Set[Path]]) -> Set[Path]:
    return {p.resolve() for p in exclude_paths} if exclude_paths else set()


def _is_ignored_oracle_file(file_p: Path, ignored_suffixes: Set[str], ignored_names: Set[str], exclude_set: Set[Path]) -> bool:
    if is_reparse_entry(file_p) or file_p.suffix.lower() in ignored_suffixes or file_p.name in ignored_names:
        return True
    return bool(exclude_set and file_p.resolve() in exclude_set)


def _collect_safe_dir_hashes(base_dir: Path, pattern: str, prefix: str, skip_fn: Any, files_map: Dict[str, str]) -> None:
    if not base_dir.is_dir() or is_reparse_entry(base_dir):
        return
    for entry_f in sorted(base_dir.rglob(pattern)):
        if not skip_fn(entry_f, base_dir):
            files_map[f"{prefix}{entry_f.relative_to(base_dir).as_posix()}"] = compute_lf_sha256(entry_f)


def _hash_genome_tree(ws_root: Path, skip_fn: Any, files_map: Dict[str, str]) -> None:
    genome_dir = ws_root / "nk_genome"
    if not genome_dir.is_dir() or is_reparse_entry(genome_dir):
        return
    excluded = {"PATCH_NOTES.md", "repo_map.md", "SKILL_INDEX.md", "nk_registry_manifest.json"}
    for nf in sorted(genome_dir.rglob("*.md")):
        if skip_fn(nf, genome_dir):
            continue
        rel_n = nf.relative_to(genome_dir).as_posix()
        if rel_n == "shards" or rel_n.startswith("shards/") or rel_n in excluded:
            continue
        if "/" in rel_n and not rel_n.startswith("modules/"):
            continue
        files_map[f"../nk_genome/{rel_n}"] = compute_lf_sha256(nf)
    sat_cfg = genome_dir / "configs" / "saturation_thresholds.json"
    if sat_cfg.is_file() and not skip_fn(sat_cfg, genome_dir):
        files_map["../nk_genome/configs/saturation_thresholds.json"] = compute_lf_sha256(sat_cfg)

def _hash_target_files(target: Path, exclude_paths: Optional[Set[Path]] = None) -> Dict[str, str]:
    raw_target = _expand_path_guard(target)
    if is_reparse_entry(raw_target):
        return {}
    resolved = raw_target.resolve()
    if resolved.is_file():
        return {resolved.name: compute_lf_sha256(resolved)}
    ignored_parts = {"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"}
    ignored_suffixes = {".zip", ".tmp", ".bak"}
    ignored_names = {*NK_LOCK_FILENAMES, ".bootstrap_fast_cache.json", ".fast_stat_cache.json", ".session_state.json", "session_anchor.jsonl"}
    exclude_set = _normalize_exclude_set(exclude_paths)

    def _skip_entry(file_p: Path, base_p: Path) -> bool:
        if not file_p.is_file() or _is_ignored_oracle_file(file_p, ignored_suffixes, ignored_names, exclude_set) or any(pt in ignored_parts for pt in file_p.parts):
            return True
        try:
            rel_parts = file_p.relative_to(base_p).parts
        except ValueError:
            return True
        return bool((resolved / "NK_Hub").is_dir() and rel_parts and rel_parts[0] == ".agents")

    files_map: Dict[str, str] = {}
    if resolved.is_dir():
        _collect_safe_dir_hashes(resolved, "*", "", _skip_entry, files_map)
        if resolved.name == "tests" and has_oracle_sibling_scope(resolved.parent):
            ws_root = resolved.parent
            _collect_safe_dir_hashes(ws_root / "scripts", "*.py", "../scripts/", _skip_entry, files_map)
            pytest_ini = ws_root / "pytest.ini"
            if pytest_ini.is_file() and not is_reparse_entry(pytest_ini):
                files_map["../pytest.ini"] = compute_lf_sha256(pytest_ini)
            _hash_benchmark_suite_dir(ws_root, files_map, _skip_entry)
            for sub_name in (".agents", ".github"):
                _collect_safe_dir_hashes(ws_root / sub_name, "*", f"../{sub_name}/", _skip_entry, files_map)
            _hash_genome_tree(ws_root, _skip_entry, files_map)
    return files_map


def _run_oracle_lock_unlocked(action: str, target: Path, resolved_target: Path, lock_file: Path) -> Tuple[Dict[str, Any], int]:
    current_map = _hash_target_files(resolved_target, exclude_paths={lock_file.resolve()})
    if not current_map:
        return {"status": "ERROR", "passed": False, "error": f"Empty or missing target: {target}"}, 1
    if action in ("create", "freeze"):
        res = write_oracle_lock_manifest(lock_file, resolved_target, current_map)
        return res, (0 if res.get("passed") else 1)
    res = verify_oracle_lock_manifest(lock_file, resolved_target, current_map=current_map)
    return res, (0 if res.get("passed") else 1)


def handle_oracle_lock(action: str, target: Path, lock_file: Path) -> Tuple[Dict[str, Any], int]:
    """Esegue freeze/create/verify di oracle_lock.json verificando expandvars, reparse e mutex."""
    raw_target = _expand_path_guard(target)
    raw_lock = _expand_path_guard(lock_file)
    if is_reparse_entry(raw_target) or is_reparse_entry(raw_lock):
        return {"status": "ERROR", "passed": False, "error": "Refusing symlink/reparse oracle lock path."}, 1
    resolved_target = raw_target.resolve()
    resolved_lock = raw_lock.resolve()
    mutex_handle, acquired, lock_err = _acquire_lock_mutex_state(resolved_target)
    if not acquired:
        return {"status": "ERROR", "passed": False, "error": f"mutex_acquire_failed:{lock_err or 'timeout'}"}, 1
    try:
        return _run_oracle_lock_unlocked(action, target, resolved_target, resolved_lock)
    finally:
        release_win32_mutex(mutex_handle)


def _resolve_conflict_output_path(
    base_root: Path, output: Optional[Path], lane_id: Optional[str],
) -> Tuple[Path, Optional[str]]:
    norm_lane = validate_lane_id(lane_id) if (lane_id is not None and str(lane_id).strip()) else None
    if output:
        return Path(output).resolve(), norm_lane
    if norm_lane is not None:
        return base_root / "nk_tracking" / "epistemic_conflicts" / f"lane_{norm_lane}.json", norm_lane
    return base_root / "nk_tracking" / "epistemic_conflict_report.json", None


def handle_report_conflict(
    root: Optional[Path] = None, test_a: str = "", test_b: str = "",
    reason: str = "", output: Optional[Path] = None, *, lane_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], int]:
    """Genera report HALT_EPISTEMIC_CONFLICT isolato per lane o percorso legacy."""
    base_root = Path(root).resolve() if root else Path(".").resolve()
    out_path, norm_lane = _resolve_conflict_output_path(base_root, output, lane_id)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload: Dict[str, Any] = {
        "status": "HALT_EPISTEMIC_CONFLICT", "passed": True, "test_a": test_a, "test_b": test_b,
        "reason": reason or "Epistemic conflict detected between locked oracle tests or requirements.",
        "report_path": out_path.as_posix(),
    }
    if norm_lane is not None:
        payload["lane_id"] = norm_lane
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload, 0


def _is_explicitly_negated_script_mention(line: str, match_start: int, match_end: int, script_name: str) -> bool:
    prefix_window = line[max(0, match_start - 55) : match_start]
    if re.search(r"\b(?:python3?|py|esegui\w*|lancia\w*|invoca\w*|chiama\w*)\s+[`\"']?(?:scripts[/\\](?:(?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?)?)?$", prefix_window, re.IGNORECASE):
        return False
    local_ctx = line[max(0, match_start - 60) : min(len(line), match_end + 60)]
    if _EXPLICIT_SCRIPT_NEGATION_RE.search(local_ctx):
        return True
    esc_name = re.escape(script_name)
    targeted_status_re = re.compile(
        rf"(?:(?:script|modulo|file)\s+(?:rimoss\w*|bloccat\w*)[^.;,\n]{{0,25}}{esc_name})"
        rf"|(?:(?:rimoss\w*|bloccat\w*)\s+[`\"']?(?:scripts[/\\](?:(?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?)?)?{esc_name})"
        rf"|(?:{esc_name}[`\"']?\s*(?:\([^)]*(?:rimoss|bloccat|inesistent|allucinat|denylist)[^)]*\)|(?:\s+e\s+|\s+è\s+|\s+stato\s+)(?:rimoss|bloccat)))",
        re.IGNORECASE,
    )
    return bool(targeted_status_re.search(line))


def _resolve_grounding_paths(
    root_dir: Path, mpath: Path, lane_id: Optional[str] = None
) -> Tuple[List[Path], List[Path]]:
    """Restituisce (index_candidates, script_dirs) rispettando l'eventuale --lane-id."""
    stg_dir, norm_lane = (
        resolve_staging_dir(root_dir, lane_id=lane_id)
        if (lane_id is not None and str(lane_id).strip())
        else ((root_dir / ".staging").resolve(), None)
    )
    index_candidates = [
        stg_dir / "nk_tracking" / "internal_integrity_index.json",
        root_dir / "nk_tracking" / "internal_integrity_index.json",
    ]
    if mpath.parent.name == "nk_genome":
        index_candidates.append(mpath.parent.parent / "nk_tracking" / "internal_integrity_index.json")
    script_dirs = (
        [root_dir / "scripts", stg_dir / "scripts"]
        if norm_lane is not None
        else [root_dir / "scripts", root_dir / ".staging" / "scripts"]
    )
    return index_candidates, script_dirs


def _collect_grounding_valid_scripts(
    root_dir: Path, mpath: Path, lane_id: Optional[str] = None
) -> Tuple[Set[str], Set[str]]:
    valid_basenames: Set[str] = set()
    valid_rel_paths: Set[str] = set()

    def _register_entry(raw_key: str) -> None:
        norm_k = re.sub(r"^(?:\./)+", "", str(raw_key).strip().replace("\\", "/")).lstrip("/")
        if not norm_k.endswith(".py"):
            return
        valid_basenames.add(Path(norm_k).name)
        if norm_k.startswith("scripts/"):
            valid_rel_paths.add(norm_k)
        elif norm_k.startswith(("_internal/", "schemas/")) or "/" not in norm_k:
            valid_rel_paths.add(f"scripts/{norm_k}")

    if mpath.is_file():
        try:
            for k in json.loads(mpath.read_text(encoding="utf-8")).get("scripts_index", {}).keys():
                _register_entry(k)
        except Exception:
            pass

    index_candidates, script_dirs = _resolve_grounding_paths(root_dir, mpath, lane_id=lane_id)
    for idx_path in index_candidates:
        if not idx_path.is_file():
            continue
        try:
            idata = json.loads(idx_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(idata, dict):
            for sect_k in ("files", "scripts_index", "internal_index", "modules"):
                sect = idata.get(sect_k)
                if isinstance(sect, dict):
                    for k in sect.keys():
                        _register_entry(k)
                elif isinstance(sect, list):
                    for item in sect:
                        if isinstance(item, str):
                            _register_entry(item)
            for k in idata.keys():
                _register_entry(k)

    for sdir in script_dirs:
        if sdir.is_dir():
            for p in sdir.rglob("*.py"):
                if "__pycache__" not in p.parts:
                    valid_basenames.add(p.name)
                    valid_rel_paths.add(f"scripts/{p.relative_to(sdir).as_posix()}")
    return valid_basenames, valid_rel_paths


def _resolve_grounding_root_and_manifest(
    base_root: Path, manifest_path: Optional[Path], lane_id: Optional[str],
) -> Tuple[Path, Path]:
    root_dir = base_root
    if manifest_path:
        mpath = Path(manifest_path).resolve()
        if mpath.parent.name == "nk_genome":
            root_dir = mpath.parent.parent
        return root_dir, mpath
    if lane_id is not None and str(lane_id).strip():
        stg_dir, _ = resolve_staging_dir(root_dir, lane_id=lane_id)
        lane_man = stg_dir / "nk_genome" / "nk_registry_manifest.json"
        return root_dir, (lane_man if lane_man.is_file() else (root_dir / "nk_genome" / "nk_registry_manifest.json"))
    return root_dir, root_dir / "nk_genome" / "nk_registry_manifest.json"


def verify_report_grounding(
    report_path: Path, manifest_path: Optional[Path] = None, *, lane_id: Optional[str] = None
) -> Dict[str, Any]:
    rpath = Path(report_path).resolve()
    if not rpath.is_file():
        return {"passed": False, "status": "MISSING_REPORT", "report": str(rpath), "verified_scripts": [], "hallucinated_scripts": [], "intent_brief_ids": [], "exit_code": 1}
    root_dir, mpath = _resolve_grounding_root_and_manifest(Path(resolve_workspace_root(__file__)).resolve(), manifest_path, lane_id)
    valid_basenames, valid_rel_paths = _collect_grounding_valid_scripts(root_dir, mpath, lane_id=lane_id)

    denylist_set = {s.lower() for s in HALLUCINATED_SCRIPT_DENYLIST}
    content = rpath.read_text(encoding="utf-8", errors="replace")
    ib_info = validate_intent_brief_id(content)
    referenced: List[Tuple[str, bool]] = []
    seen_refs: Set[Tuple[str, bool]] = set()

    for line in content.splitlines():
        for m in _GROUNDING_SCRIPT_PATH_RE.finditer(line):
            rel_part = m.group(1).replace("\\", "/")
            sc_name = Path(rel_part).name
            has_subdir = "/" in rel_part
            if (sc_name.lower() in denylist_set or f"scripts/{rel_part}" not in valid_rel_paths) and _is_explicitly_negated_script_mention(line, m.start(), m.end(), sc_name):
                continue
            ref_key = (f"scripts/{rel_part}" if has_subdir else sc_name, has_subdir)
            if ref_key not in seen_refs:
                seen_refs.add(ref_key)
                referenced.append(ref_key)

        for m in _GROUNDING_TABLE_SCRIPT_RE.finditer(line):
            sub_prefix, sc_name = (m.group(1) or "").replace("\\", "/"), m.group(2)
            has_sp = m.group(1) is not None
            if has_sp:
                is_miss = sc_name.lower() in denylist_set or f"scripts/{sub_prefix}{sc_name}" not in valid_rel_paths
                ref_label = f"scripts/{sub_prefix}{sc_name}" if sub_prefix else sc_name
            else:
                is_miss = sc_name.lower() in denylist_set or sc_name not in valid_basenames
                ref_label = sc_name
            if is_miss and _is_explicitly_negated_script_mention(line, m.start(), m.end(), sc_name):
                continue
            ref_key = (ref_label, has_sp)
            if ref_key not in seen_refs:
                seen_refs.add(ref_key)
                referenced.append(ref_key)

        for h_sc in HALLUCINATED_SCRIPT_DENYLIST:
            for m_h in re.finditer(rf"\b{re.escape(h_sc)}\b", line, re.IGNORECASE):
                if not _is_explicitly_negated_script_mention(line, m_h.start(), m_h.end(), h_sc):
                    ref_key = (h_sc, False)
                    if ref_key not in seen_refs:
                        seen_refs.add(ref_key)
                        referenced.append(ref_key)

    verified, hallucinated = [], []
    for ref_label, check_rel in sorted(referenced, key=lambda item: item[0]):
        if Path(ref_label).name.lower() in denylist_set:
            hallucinated.append(ref_label)
        elif check_rel:
            (verified if (ref_label if ref_label.startswith("scripts/") else f"scripts/{ref_label}") in valid_rel_paths else hallucinated).append(ref_label)
        elif ref_label in valid_basenames:
            verified.append(ref_label)
        else:
            hallucinated.append(ref_label)
    passed = len(hallucinated) == 0
    return {"passed": passed, "status": "GROUNDED" if passed else "HALLUCINATED_SCRIPTS_DETECTED", "report": str(rpath), "verified_scripts": verified, "hallucinated_scripts": hallucinated, "intent_brief_ids": ib_info["ids"], "exit_code": 0 if passed else 1}
