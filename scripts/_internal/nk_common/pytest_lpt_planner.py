# [ROLE]: Pytest LPT shard partitioning, JUnit XML timing store, and JUnit merge helpers.
"""Partizionamento LPT per file/nodi pytest, cache timing storici e merge JUnit XML."""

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
_TIMING_FALLBACKS: Dict[str, Tuple[str, ...]] = {
    "cov": ("cov", "full", "t1_t2", "fast"),
    "full": ("full", "t1_t2", "fast"),
    "t1_t2": ("t1_t2", "full", "fast"),
}


def _pick_temp_dir_env() -> str:
    return next(
        (v for k in ("TEMP", "TMP", "TMPDIR") if (v := os.environ.get(k, "").strip())),
        tempfile.gettempdir(),
    )


def _timings_cache_path() -> Path:
    """Restituisce il path cache JSON dei tempi storici shard in TEMP."""
    return Path(_pick_temp_dir_env()) / "nk_diagnostics" / "pytest_shard_timings.json"


def _timing_profile_key(extra_args: Sequence[str], coverage: bool) -> str:
    """Restituisce la chiave profilo isolata per la cache dei tempi shard."""
    if coverage:
        return "cov"
    joined = " ".join(str(a).lower() for a in extra_args)
    if "not stress" in joined:
        return "t1_t2"
    if (
        _FAST_PROFILE_RE.search(joined)
        and "not fast" not in joined
        and "or " not in joined
        and "and " not in joined
    ):
        return "fast"
    return next((m for m in ("integration", "stress") if m in joined), "full")


def _normalize_timing_entries(entries: Mapping[Any, Any]) -> Dict[str, int]:
    """Filtra e converte una mappa di timing in millisecondi interi positivi."""
    return {
        str(k): max(1, int(v))
        for k, v in entries.items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    }


def _read_timing_store() -> Dict[str, Any]:
    """Legge il dizionario JSON dei profili timing fallendo vuoto se assente o corrotto."""
    try:
        raw = json.loads(_timings_cache_path().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _lookup_first_timing_dict(
    raw: Dict[str, Any], profile: str, repo_key: Optional[str], *, suffix: str = ""
) -> Optional[Dict[str, int]]:
    """Cerca i timing per repository/profilo lungo i fallback cross-profilo ammessi."""
    fallbacks = _TIMING_FALLBACKS.get(profile, (profile,))
    keys = (
        ([f"{repo_key}:{c}{suffix}" for c in fallbacks] + [f"{fallbacks[0]}{suffix}"])
        if repo_key
        else [f"{c}{suffix}" for c in fallbacks]
    )
    for key in keys:
        if isinstance(scoped := raw.get(key), dict):
            return _normalize_timing_entries(scoped)
    return None


def _load_timing_weights(
    profile: str = "default", repo_key: Optional[str] = None
) -> Dict[str, int]:
    """Carica i tempi storici in millisecondi isolati per repository e profilo con fallback
    cross-profilo.
    """
    raw = _read_timing_store()
    hit = _lookup_first_timing_dict(raw, profile, repo_key)
    return (
        hit if hit is not None else (_normalize_timing_entries(raw) if profile == "default" else {})
    )


def _load_node_timings(profile: str = "default", repo_key: Optional[str] = None) -> Dict[str, int]:
    """Carica i tempi storici per nodo JUnit (rel::test_name) se disponibili."""
    return _lookup_first_timing_dict(_read_timing_store(), profile, repo_key, suffix=":nodes") or {}


def _classname_to_rel_path(classname: str) -> Optional[str]:
    """Converte un classname JUnit in percorso relativo tests/.../test_*.py."""
    parts = [p for p in str(classname or "").strip().split(".") if p]
    for idx, seg in enumerate(parts):
        if seg.startswith("test_"):
            rel = "/".join(parts[: idx + 1]) + ".py"
            return rel if rel.startswith("tests/") else None
    return None


def _node_id_from_testcase(tc: ET.Element, rel: str) -> str:
    raw_nm = str(tc.attrib.get("name", "") or "").strip().split("[", 1)[0]
    parts = [p for p in str(tc.attrib.get("classname", "")).strip().split(".") if p]
    for idx, seg in enumerate(parts):
        if seg.startswith("test_") and idx + 1 < len(parts):
            return f"{rel}::{parts[idx + 1]}"
    return f"{rel}::{raw_nm}" if raw_nm else ""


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


def _collect_node_timings_ms(suites: Sequence[ET.Element]) -> Dict[str, int]:
    """Accumula la durata storica in ms per ogni nodo top-level tests/...::test_*."""
    totals_s: Dict[str, float] = {}
    for suite in suites:
        for tc in suite.iter("testcase"):
            if (rel := _classname_to_rel_path(tc.attrib.get("classname", ""))) and (
                nid := _node_id_from_testcase(tc, rel)
            ):
                totals_s[nid] = totals_s.get(nid, 0.0) + _testcase_seconds(tc)
    return {nid: max(1, int(round(sec * 1000.0))) for nid, sec in totals_s.items()}


def _prune_and_merge_store(
    store: Dict[str, Any], store_key: str, measured: Dict[str, int], active_set: Optional[set[str]]
) -> None:
    """Rimuove chiavi legacy/sandbox e filtra i test morti prima di salvare measured."""
    for k in [
        k
        for k in store
        if isinstance(k, str) and (k.startswith("tests/") or k.startswith(_TEMP_REPO_PREFIXES))
    ]:
        store.pop(k, None)
    prev_d = prev if isinstance(prev := store.get(store_key), dict) else {}
    merged = (
        {k: v for k, v in prev_d.items() if k.split("::", 1)[0] in active_set}
        if active_set
        else dict(prev_d)
    )
    store[store_key] = {**merged, **measured}


def _maybe_merge_node_timings(
    store: Dict[str, Any],
    store_key: str,
    node_measured: Optional[Dict[str, int]],
    active_set: Optional[set[str]],
) -> None:
    if node_measured:
        _prune_and_merge_store(store, f"{store_key}:nodes", node_measured, active_set)


def _update_timing_store_locked(
    store_key: str,
    measured: Dict[str, int],
    active_set: Optional[set[str]] = None,
    node_measured: Optional[Dict[str, int]] = None,
) -> None:
    """Aggiorna il file JSON dei tempi shard sotto Named Mutex potando chiavi morte."""
    cache_p = _timings_cache_path()
    tmp_p = cache_p.parent / f".timings_{os.getpid()}_{time.monotonic_ns()}.tmp"
    with FailClosedNamedMutex("Local\\NK_PytestShardTimings", wait_ms=2000):
        store = _read_timing_store()
        _prune_and_merge_store(store, store_key, measured, active_set)
        _maybe_merge_node_timings(store, store_key, node_measured, active_set)
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        tmp_p.write_text(json.dumps(store, sort_keys=True), encoding="utf-8")
        os.replace(tmp_p, cache_p)


def _build_active_timing_set(active_files: Optional[Sequence[str]]) -> Optional[set[str]]:
    return (
        {str(f).replace("\\", "/") for f in active_files if str(f).strip()}
        if active_files
        else None
    )


def _save_timing_weights(
    suites: Sequence[ET.Element],
    profile: str = "default",
    repo_key: Optional[str] = None,
    active_files: Optional[Sequence[str]] = None,
) -> None:
    """
    Aggiorna atomicamente il profilo timing e nodi in pytest_shard_timings.json sotto Named Mutex.
    """
    if (repo_key and str(repo_key).startswith(_TEMP_REPO_PREFIXES)) or not (
        measured := _collect_suite_timings_ms(suites)
    ):
        return
    store_key = f"{repo_key}:{profile}" if repo_key else profile
    try:
        _update_timing_store_locked(
            store_key,
            measured,
            active_set=_build_active_timing_set(active_files),
            node_measured=_collect_node_timings_ms(suites),
        )
    except (OSError, TimeoutError):
        return


def _file_weight(mirror_dir: Path, rel_path: str) -> int:
    """Restituisce il peso in byte del file test con fallback 1 su OSError."""
    try:
        return max(1, int((mirror_dir / rel_path).stat().st_size))
    except OSError:
        return 1


def _is_heavy_test_path(rel_path: str) -> bool:
    return ("stress/" in rel_path) or rel_path.endswith(("_stress.py", "_integration.py"))


def _cold_estimated_weight(mirror_dir: Path, rel_path: str, has_timings: bool) -> int:
    """Stima il peso di un file test non ancora misurato dando priorita a integration/stress."""
    sz = _file_weight(mirror_dir, rel_path)
    if _is_heavy_test_path(rel_path):
        return max(25000, sz) if has_timings else max(90000, sz * 8)
    return max(1, sz // 10) if has_timings else sz


def partition_files_lpt(
    test_files: Sequence[str],
    mirror_dir: Path,
    workers: int,
    profile: str = "default",
    repo_key: Optional[str] = None,
) -> List[List[str]]:
    """Partiziona i file test con LPT pesato su timing storici per profilo o
    euristica cold-start.
    """
    if not test_files:
        return []
    w_cnt, timings = max(1, int(workers)), _load_timing_weights(profile, repo_key=repo_key)
    ordered = sorted(
        (
            (
                timings.get(str(f)) or _cold_estimated_weight(mirror_dir, str(f), bool(timings)),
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
        n.name
        for n in tree.body
        if (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_"))
        or (isinstance(n, ast.ClassDef) and n.name.startswith("Test"))
    ]


def _pack_nodes_lpt(
    rel_path: str,
    nodes: Sequence[str],
    weight_ms: int,
    k: int,
    node_timings: Optional[Mapping[str, int]],
) -> List[Tuple[int, List[str]]]:
    if not node_timings or not any(f"{rel_path}::{nm}" in node_timings for nm in nodes):
        chunk_w = max(1, weight_ms // k)
        return [(chunk_w, [f"{rel_path}::{nm}" for nm in nodes[i::k]]) for i in range(k)]
    fb_w = max(1, weight_ms // max(1, len(nodes)))
    ordered = sorted(
        ((node_timings.get(f"{rel_path}::{nm}", fb_w), f"{rel_path}::{nm}") for nm in nodes),
        reverse=True,
    )
    loads, chunks = [0] * k, [[] for _ in range(k)]
    for w_ms, nid in ordered:
        idx = min(range(k), key=lambda i: (loads[i], i))
        chunks[idx].append(nid)
        loads[idx] += w_ms
    return [(loads[i], chunks[i]) for i in range(k) if chunks[i]]


def _expand_heavy_target(
    rel_path: str,
    weight_ms: int,
    mirror_dir: Path,
    target_ms: int,
    node_timings: Optional[Mapping[str, int]] = None,
) -> List[Tuple[int, List[str]]]:
    """Suddivide un modulo test pesante (>=2.5s e oltre target_ms) in 2-5 sotto-target node-id."""
    if weight_ms < 2500 or weight_ms <= target_ms:
        return [(weight_ms, [rel_path])]
    nodes = _extract_top_level_test_nodes(mirror_dir / rel_path)
    is_heavy = _is_heavy_test_path(rel_path)
    if (
        len(nodes) < (2 if is_heavy else 6)
        or sum(len(rel_path) + 3 + len(nm) for nm in nodes) > 12000
    ):
        return [(weight_ms, [rel_path])]
    k = (
        len(nodes)
        if (is_heavy and len(nodes) <= 5)
        else min(5, len(nodes), max(2, math.ceil(weight_ms / max(1, int(target_ms * 0.75)))))
    )
    return _pack_nodes_lpt(rel_path, nodes, weight_ms, k, node_timings)


def _expand_partition_item(
    rel_path: str,
    weight: int,
    mirror_dir: Path,
    w_cnt: int,
    target_ms: int,
    in_timings: bool,
    node_timings: Optional[Mapping[str, int]] = None,
) -> List[Tuple[int, List[str]]]:
    """Espande un file test pesante o noto se il parallelismo ha almeno 2 worker."""
    if w_cnt < 2 or not (in_timings or _is_heavy_test_path(rel_path)):
        return [(weight, [rel_path])]
    shard_cap = (
        min(target_ms, max(5000, int(target_ms * 0.55)))
        if in_timings
        else min(target_ms, max(4000, int(target_ms * 0.45)))
    )
    return _expand_heavy_target(rel_path, weight, mirror_dir, shard_cap, node_timings=node_timings)


def _estimate_heavy_scale(test_files: Sequence[str], timings: Mapping[str, int]) -> float:
    measured = [timings[str(f)] for f in test_files if str(f) in timings]
    if len(measured) < 8 or not any(
        str(f) not in timings and _is_heavy_test_path(str(f)) for f in test_files
    ):
        return 1.0
    return max(1.0, min(4.0, (sum(measured) / len(measured)) / 2200.0))


def _effective_lpt_weight(
    mirror_dir: Path,
    rel_path: str,
    timings: Mapping[str, int],
    *,
    heavy_scale: float = 1.0,
) -> int:
    """Scala i pesi dei moduli heavy non ancora misurati per ridurre lo
    squilibrio LPT cold-start.
    """
    if rel_path in timings:
        return timings[rel_path]
    if timings and _is_heavy_test_path(rel_path):
        base = (
            10000
            if ("stress/" in rel_path or rel_path.endswith("_stress.py"))
            else max(6000, min(14000, int(_file_weight(mirror_dir, rel_path) * 0.45)))
        )
        return max(1, int(round(base * heavy_scale)))
    return _cold_estimated_weight(mirror_dir, rel_path, bool(timings))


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
    w_cnt = max(1, int(workers))
    timings, node_timings = (
        _load_timing_weights(profile, repo_key=repo_key),
        _load_node_timings(profile, repo_key=repo_key),
    )
    h_scale = _estimate_heavy_scale(test_files, timings)
    weighted = [
        (_effective_lpt_weight(mirror_dir, str(f), timings, heavy_scale=h_scale), str(f))
        for f in test_files
    ]
    target_ms = max(2500, sum(w for w, _ in weighted) // w_cnt)
    expanded: List[Tuple[int, List[str]]] = []
    for weight, rel_path in weighted:
        expanded.extend(
            _expand_partition_item(
                rel_path,
                weight,
                mirror_dir,
                w_cnt,
                target_ms,
                rel_path in timings,
                node_timings=node_timings,
            )
        )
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
    suites = [
        s for xml_p in worker_xmls if xml_p.is_file() for s in _extract_suites_from_xml(xml_p)
    ]
    if not suites:
        return None
    totals = {
        k: str(sum(_suite_int_attr(s, k) for s in suites))
        for k in ("tests", "failures", "errors", "skipped")
    }
    merged = ET.Element("testsuites", {**totals, "time": f"{max(0.0, float(wall_duration_s)):.3f}"})
    merged.extend(suites)
    dest_xml.parent.mkdir(parents=True, exist_ok=True)
    dest_xml.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(merged, encoding="unicode"),
        encoding="utf-8",
    )
    if record_timings:
        _save_timing_weights(suites, profile, repo_key=repo_key, active_files=active_files)
    return dest_xml


__all__ = [
    "_FAST_PROFILE_RE",
    "_TEMP_REPO_PREFIXES",
    "_TIMING_FALLBACKS",
    "_build_active_timing_set",
    "_classname_to_rel_path",
    "_cold_estimated_weight",
    "_collect_node_timings_ms",
    "_collect_suite_timings_ms",
    "_effective_lpt_weight",
    "_estimate_heavy_scale",
    "_expand_heavy_target",
    "_expand_partition_item",
    "_extract_suites_from_xml",
    "_extract_top_level_test_nodes",
    "_file_weight",
    "_is_heavy_test_path",
    "_load_node_timings",
    "_load_timing_weights",
    "_lookup_first_timing_dict",
    "_maybe_merge_node_timings",
    "_node_id_from_testcase",
    "_normalize_timing_entries",
    "_pack_nodes_lpt",
    "_pick_temp_dir_env",
    "_prune_and_merge_store",
    "_read_timing_store",
    "_save_timing_weights",
    "_suite_int_attr",
    "_testcase_seconds",
    "_timing_profile_key",
    "_timings_cache_path",
    "_update_timing_store_locked",
    "merge_junit_xml_files",
    "partition_files_lpt",
    "partition_targets_lpt",
    "strip_junitxml_args",
]
