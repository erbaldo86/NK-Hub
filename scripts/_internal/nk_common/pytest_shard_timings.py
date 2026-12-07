# -*- coding: utf-8 -*-
"""Cache storica dei tempi shard JUnit XML, partizionamento LPT e merge XML per pytest_parallel."""

from __future__ import annotations

import ast
import json
import math
import os
import re
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex

_FAST_PROFILE_RE = re.compile(r"(?:^|\s)fast(?:\s|$)")
_TEMP_REPO_PREFIXES = ("nk_sandbox_", "nk_pytest_iso_", "tmp")


def _timings_cache_path() -> Path:
    """Restituisce il path cache JSON dei tempi storici shard in TEMP."""
    base = os.environ.get("TEMP", "").strip() or os.environ.get("TMP", "").strip() or tempfile.gettempdir()
    return Path(base) / "nk_diagnostics" / "pytest_shard_timings.json"


def _timing_profile_key(extra_args: Sequence[str], coverage: bool) -> str:
    """Restituisce la chiave profilo isolata per la cache dei tempi shard."""
    if coverage:
        return "cov"
    joined = " ".join(str(a).lower() for a in extra_args)
    if "not stress" in joined:
        return "t1_t2"
    if _FAST_PROFILE_RE.search(joined) and "not fast" not in joined and "or " not in joined and "and " not in joined:
        return "fast"
    return next((m for m in ("integration", "stress") if m in joined), "full")


def _normalize_timing_entries(entries: Mapping[Any, Any]) -> Dict[str, int]:
    """Filtra e converte una mappa di timing in millisecondi interi positivi."""
    return {str(k): max(1, int(v)) for k, v in entries.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def _read_timing_store() -> Dict[str, Any]:
    """Legge il dizionario JSON dei profili timing fallendo vuoto se assente o corrotto."""
    try:
        raw = json.loads(_timings_cache_path().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _load_timing_weights(profile: str = "default", repo_key: Optional[str] = None) -> Dict[str, int]:
    """Carica i tempi storici in millisecondi isolati per repository e profilo."""
    raw = _read_timing_store()
    if repo_key and isinstance(scoped_repo := raw.get(f"{repo_key}:{profile}"), dict):
        return _normalize_timing_entries(scoped_repo)
    scoped = raw.get(profile)
    if isinstance(scoped, dict):
        return _normalize_timing_entries(scoped)
    return _normalize_timing_entries(raw) if profile == "default" else {}


def _classname_to_rel_path(classname: str) -> Optional[str]:
    """Converte un classname JUnit in percorso relativo tests/.../test_*.py."""
    parts = [p for p in str(classname or "").strip().split(".") if p]
    for idx, seg in enumerate(parts):
        if seg.startswith("test_"):
            rel = "/".join(parts[: idx + 1]) + ".py"
            return rel if rel.startswith("tests/") else None
    return None


def _testcase_seconds(tc: ET.Element) -> float:
    """Estrae in modo sicuro l'attributo time in secondi da un elemento testcase."""
    try:
        return max(0.0, float(tc.attrib.get("time", "0") or 0))
    except (TypeError, ValueError):
        return 0.0


def _collect_suite_timings_ms(suites: Sequence[ET.Element]) -> Dict[str, int]:
    """Accumula la durata storica in ms per ogni modulo tests/... dalle suite JUnit."""
    totals_s: Dict[str, float] = {}
    for suite in suites:
        for tc in suite.iter("testcase"):
            if rel := _classname_to_rel_path(tc.attrib.get("classname", "")):
                totals_s[rel] = totals_s.get(rel, 0.0) + _testcase_seconds(tc)
    return {rel: max(1, int(round(sec * 1000.0))) for rel, sec in totals_s.items()}


def _prune_and_merge_store(
    store: Dict[str, Any], store_key: str, measured: Dict[str, int], active_set: Optional[set[str]]
) -> None:
    """Rimuove chiavi legacy/sandbox e filtra i test morti prima di salvare measured."""
    for k in [k for k in store if isinstance(k, str) and (k.startswith("tests/") or k.startswith(_TEMP_REPO_PREFIXES))]:
        store.pop(k, None)
    prev = store.get(store_key)
    prev_d = prev if isinstance(prev, dict) else {}
    merged = {k: v for k, v in prev_d.items() if k in active_set} if active_set else dict(prev_d)
    store[store_key] = {**merged, **measured}


def _update_timing_store_locked(
    store_key: str, measured: Dict[str, int], active_set: Optional[set[str]] = None
) -> None:
    """Aggiorna il file JSON dei tempi shard sotto Named Mutex potando chiavi morte."""
    cache_p = _timings_cache_path()
    tmp_p = cache_p.parent / f".timings_{os.getpid()}_{time.monotonic_ns()}.tmp"
    with FailClosedNamedMutex("Local\\NK_PytestShardTimings", wait_ms=2000):
        store = _read_timing_store()
        _prune_and_merge_store(store, store_key, measured, active_set)
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        tmp_p.write_text(json.dumps(store, sort_keys=True), encoding="utf-8")
        os.replace(tmp_p, cache_p)


def _build_active_timing_set(active_files: Optional[Sequence[str]]) -> Optional[set[str]]:
    return {str(f).replace("\\", "/") for f in active_files if str(f).strip()} if active_files else None


def _save_timing_weights(
    suites: Sequence[ET.Element],
    profile: str = "default",
    repo_key: Optional[str] = None,
    active_files: Optional[Sequence[str]] = None,
) -> None:
    """Aggiorna atomicamente il profilo timing in pytest_shard_timings.json sotto Named Mutex."""
    if (repo_key and str(repo_key).startswith(_TEMP_REPO_PREFIXES)) or not (measured := _collect_suite_timings_ms(suites)):
        return
    store_key = f"{repo_key}:{profile}" if repo_key else profile
    try:
        _update_timing_store_locked(store_key, measured, active_set=_build_active_timing_set(active_files))
    except (OSError, TimeoutError):
        return


def _file_weight(mirror_dir: Path, rel_path: str) -> int:
    """Restituisce il peso in byte del file test con fallback 1 su OSError."""
    try:
        return max(1, int((mirror_dir / rel_path).stat().st_size))
    except OSError:
        return 1


def partition_files_lpt(
    test_files: Sequence[str],
    mirror_dir: Path,
    workers: int,
    profile: str = "default",
    repo_key: Optional[str] = None,
) -> List[List[str]]:
    """Partiziona i file test con LPT pesato su timing storici per profilo o fallback st_size//10."""
    if not test_files:
        return []
    w_cnt, timings = max(1, int(workers)), _load_timing_weights(profile, repo_key=repo_key)
    ordered = sorted(
        (
            (
                timings.get(str(f)) or (max(1, _file_weight(mirror_dir, str(f)) // 10) if timings else _file_weight(mirror_dir, str(f))),
                str(f),
            )
            for f in test_files
        ),
        key=lambda item: (item[0], item[1]),
        reverse=True,
    )
    loads, shards = [0] * w_cnt, [[] for _ in range(w_cnt)]
    for weight, rel_path in ordered:
        idx = min(range(w_cnt), key=lambda i: (loads[i], i))
        shards[idx].append(rel_path)
        loads[idx] += weight
    return [shard for shard in shards if shard]


def _extract_top_level_test_nodes(file_path: Path) -> List[str]:
    """Estrae in ordine deterministico i nodi top-level test_* e Test* tramite AST."""
    try:
        tree = ast.parse(file_path.read_text(encoding="utf-8-sig"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return []
    return [
        n.name for n in tree.body
        if (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_"))
        or (isinstance(n, ast.ClassDef) and n.name.startswith("Test"))
    ]


def _expand_heavy_target(rel_path: str, weight_ms: int, mirror_dir: Path, target_ms: int) -> List[Tuple[int, List[str]]]:
    """Suddivide un modulo test pesante (>=8s e oltre target_ms) in 2-3 sotto-target node-id."""
    if weight_ms < 8000 or weight_ms <= target_ms:
        return [(weight_ms, [rel_path])]
    nodes = _extract_top_level_test_nodes(mirror_dir / rel_path)
    if len(nodes) < 6 or sum(len(rel_path) + 3 + len(nm) for nm in nodes) > 12000:
        return [(weight_ms, [rel_path])]
    k = min(3, max(2, math.ceil(weight_ms / max(1, int(target_ms * 0.75)))))
    chunk_w = max(1, weight_ms // k)
    return [(chunk_w, [f"{rel_path}::{nm}" for nm in nodes[i::k]]) for i in range(k)]


def partition_targets_lpt(
    test_files: Sequence[str],
    mirror_dir: Path,
    workers: int,
    profile: str = "default",
    repo_key: Optional[str] = None,
) -> List[List[str]]:
    """Partiziona i file test con LPT espandendo i file pesanti in sotto-target AST bilanciati."""
    if not test_files:
        return []
    w_cnt, timings = max(1, int(workers)), _load_timing_weights(profile, repo_key=repo_key)
    weighted = [
        (timings.get(str(f)) or (max(1, _file_weight(mirror_dir, str(f)) // 10) if timings else _file_weight(mirror_dir, str(f))), str(f))
        for f in test_files
    ]
    target_ms = max(6000, sum(w for w, _ in weighted) // w_cnt)
    expanded: List[Tuple[int, List[str]]] = []
    for weight, rel_path in weighted:
        if w_cnt >= 2 and rel_path in timings:
            expanded.extend(_expand_heavy_target(rel_path, weight, mirror_dir, target_ms))
        else:
            expanded.append((weight, [rel_path]))
    expanded.sort(key=lambda item: (item[0], item[1][0]), reverse=True)
    loads, shards = [0] * w_cnt, [[] for _ in range(w_cnt)]
    for weight, chunk_targets in expanded:
        idx = min(range(w_cnt), key=lambda i: (loads[i], i))
        shards[idx].extend(chunk_targets)
        loads[idx] += weight
    return [shard for shard in shards if shard]


def strip_junitxml_args(extra_args: Sequence[str]) -> List[str]:
    """Rimuove --junitxml=... e coppia --junitxml <path> da extra_args."""
    cleaned: List[str] = []
    skip_next = False
    for raw_arg in extra_args:
        if skip_next:
            skip_next = False
            continue
        if (arg := str(raw_arg)) == "--junitxml":
            skip_next = True
        elif not arg.startswith("--junitxml="):
            cleaned.append(arg)
    return cleaned


def _extract_suites_from_xml(xml_path: Path) -> List[ET.Element]:
    """Valida XML senza ENTITY ed estrae gli elementi testsuite."""
    txt = xml_path.read_text(encoding="utf-8-sig")
    if "<!ENTITY" in txt.upper():
        raise ValueError(f"Dichiarazione XML ENTITY non consentita: {xml_path}")
    try:
        root = ET.fromstring(txt)
    except ET.ParseError:
        return []
    if root.tag == "testsuite":
        return [root]
    return [child for child in root if child.tag == "testsuite"] if root.tag == "testsuites" else []


def _suite_int_attr(elem: ET.Element, attr: str) -> int:
    """Estrae un attributo intero non negativo da un elemento testsuite."""
    try:
        return max(0, int(elem.attrib.get(attr, "0") or 0))
    except ValueError:
        return 0


def merge_junit_xml_files(
    worker_xmls: Sequence[Path],
    dest_xml: Path,
    wall_duration_s: float,
    record_timings: bool = False,
    profile: str = "default",
    repo_key: Optional[str] = None,
    active_files: Optional[Sequence[str]] = None,
) -> Optional[Path]:
    """Unisce i report JUnit XML dei worker in dest_xml registrando opzionalmente i tempi."""
    suites = [s for xml_p in worker_xmls if xml_p.is_file() for s in _extract_suites_from_xml(xml_p)]
    if not suites:
        return None
    totals = {k: str(sum(_suite_int_attr(s, k) for s in suites)) for k in ("tests", "failures", "errors", "skipped")}
    merged = ET.Element("testsuites", {**totals, "time": f"{max(0.0, float(wall_duration_s)):.3f}"})
    merged.extend(suites)
    dest_xml.parent.mkdir(parents=True, exist_ok=True)
    dest_xml.write_text('<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(merged, encoding="unicode"), encoding="utf-8")
    if record_timings:
        _save_timing_weights(suites, profile, repo_key=repo_key, active_files=active_files)
    return dest_xml
