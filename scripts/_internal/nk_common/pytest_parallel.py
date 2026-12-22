# -*- coding: utf-8 -*-
"""Sharding parallelo file-level su NVMe, timing JUnit XML e partizionamento LPT."""

from __future__ import annotations

import ast, concurrent.futures, json, math, os, re, subprocess, sys, tempfile, time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.command_ledger import WorkerBudgetSlot
from _internal.nk_common.cov_combine import close_coverage_preparse, fast_combine_worker_coverage, resolve_coverage_source, start_coverage_preparse
from _internal.nk_common.io import file_has_async_marker, filter_fast_marker_files, is_reparse_entry
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12

_SINGLE_PROC_FLAGS = frozenset({"--collect-only", "--lf", "--last-failed", "--ff", "--failed-first", "--pdb", "-x", "--exitfirst", "-s"})
_ASYNC_CFG_MARKERS = ("asyncio_mode", "pytest_asyncio", "anyio")
_FAST_PROFILE_RE = re.compile(r"(?:^|\s)fast(?:\s|$)")
_TEMP_REPO_PREFIXES = ("nk_sandbox_", "nk_pytest_iso_", "tmp")
_TIMING_FALLBACKS: Dict[str, Tuple[str, ...]] = {
    "cov": ("cov", "full", "t1_t2", "fast"),
    "full": ("full", "t1_t2", "fast"),
    "t1_t2": ("t1_t2", "full", "fast"),
}


def _pick_temp_dir_env() -> str:
    return next((v for k in ("TEMP", "TMP", "TMPDIR") if (v := os.environ.get(k, "").strip())), tempfile.gettempdir())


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


def _lookup_first_timing_dict(raw: Dict[str, Any], profile: str, repo_key: Optional[str], *, suffix: str = "") -> Optional[Dict[str, int]]:
    """Cerca i timing per repository/profilo lungo i fallback cross-profilo ammessi."""
    fallbacks = _TIMING_FALLBACKS.get(profile, (profile,))
    keys = ([f"{repo_key}:{c}{suffix}" for c in fallbacks] + [f"{fallbacks[0]}{suffix}"]) if repo_key else [f"{c}{suffix}" for c in fallbacks]
    for key in keys:
        if isinstance(scoped := raw.get(key), dict):
            return _normalize_timing_entries(scoped)
    return None


def _load_timing_weights(profile: str = "default", repo_key: Optional[str] = None) -> Dict[str, int]:
    """Carica i tempi storici in millisecondi isolati per repository e profilo con fallback cross-profilo."""
    raw = _read_timing_store()
    hit = _lookup_first_timing_dict(raw, profile, repo_key)
    return hit if hit is not None else (_normalize_timing_entries(raw) if profile == "default" else {})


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
            if (rel := _classname_to_rel_path(tc.attrib.get("classname", ""))) and (nid := _node_id_from_testcase(tc, rel)):
                totals_s[nid] = totals_s.get(nid, 0.0) + _testcase_seconds(tc)
    return {nid: max(1, int(round(sec * 1000.0))) for nid, sec in totals_s.items()}


def _prune_and_merge_store(
    store: Dict[str, Any], store_key: str, measured: Dict[str, int], active_set: Optional[set[str]]
) -> None:
    """Rimuove chiavi legacy/sandbox e filtra i test morti prima di salvare measured."""
    for k in [k for k in store if isinstance(k, str) and (k.startswith("tests/") or k.startswith(_TEMP_REPO_PREFIXES))]:
        store.pop(k, None)
    prev_d = prev if isinstance(prev := store.get(store_key), dict) else {}
    merged = {k: v for k, v in prev_d.items() if k.split("::", 1)[0] in active_set} if active_set else dict(prev_d)
    store[store_key] = {**merged, **measured}


def _maybe_merge_node_timings(store: Dict[str, Any], store_key: str, node_measured: Optional[Dict[str, int]], active_set: Optional[set[str]]) -> None:
    if node_measured:
        _prune_and_merge_store(store, f"{store_key}:nodes", node_measured, active_set)


def _update_timing_store_locked(store_key: str, measured: Dict[str, int], active_set: Optional[set[str]] = None, node_measured: Optional[Dict[str, int]] = None) -> None:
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
    return {str(f).replace("\\", "/") for f in active_files if str(f).strip()} if active_files else None


def _save_timing_weights(suites: Sequence[ET.Element], profile: str = "default", repo_key: Optional[str] = None, active_files: Optional[Sequence[str]] = None) -> None:
    """Aggiorna atomicamente il profilo timing e nodi in pytest_shard_timings.json sotto Named Mutex."""
    if (repo_key and str(repo_key).startswith(_TEMP_REPO_PREFIXES)) or not (measured := _collect_suite_timings_ms(suites)):
        return
    store_key = f"{repo_key}:{profile}" if repo_key else profile
    try:
        _update_timing_store_locked(
            store_key, measured, active_set=_build_active_timing_set(active_files),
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
    test_files: Sequence[str], mirror_dir: Path, workers: int, profile: str = "default", repo_key: Optional[str] = None,
) -> List[List[str]]:
    """Partiziona i file test con LPT pesato su timing storici per profilo o euristica cold-start."""
    if not test_files:
        return []
    w_cnt, timings = max(1, int(workers)), _load_timing_weights(profile, repo_key=repo_key)
    ordered = sorted(
        ((timings.get(str(f)) or _cold_estimated_weight(mirror_dir, str(f), bool(timings)), str(f)) for f in test_files),
        key=lambda item: (item[0], item[1]), reverse=True,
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


def _pack_nodes_lpt(
    rel_path: str, nodes: Sequence[str], weight_ms: int, k: int, node_timings: Optional[Mapping[str, int]],
) -> List[Tuple[int, List[str]]]:
    if not node_timings or not any(f"{rel_path}::{nm}" in node_timings for nm in nodes):
        chunk_w = max(1, weight_ms // k)
        return [(chunk_w, [f"{rel_path}::{nm}" for nm in nodes[i::k]]) for i in range(k)]
    fb_w = max(1, weight_ms // max(1, len(nodes)))
    ordered = sorted(((node_timings.get(f"{rel_path}::{nm}", fb_w), f"{rel_path}::{nm}") for nm in nodes), reverse=True)
    loads, chunks = [0] * k, [[] for _ in range(k)]
    for w_ms, nid in ordered:
        idx = min(range(k), key=lambda i: (loads[i], i))
        chunks[idx].append(nid)
        loads[idx] += w_ms
    return [(loads[i], chunks[i]) for i in range(k) if chunks[i]]


def _expand_heavy_target(
    rel_path: str, weight_ms: int, mirror_dir: Path, target_ms: int,
    node_timings: Optional[Mapping[str, int]] = None,
) -> List[Tuple[int, List[str]]]:
    """Suddivide un modulo test pesante (>=2.5s e oltre target_ms) in 2-5 sotto-target node-id."""
    if weight_ms < 2500 or weight_ms <= target_ms:
        return [(weight_ms, [rel_path])]
    nodes = _extract_top_level_test_nodes(mirror_dir / rel_path)
    is_heavy = _is_heavy_test_path(rel_path)
    if len(nodes) < (2 if is_heavy else 6) or sum(len(rel_path) + 3 + len(nm) for nm in nodes) > 12000:
        return [(weight_ms, [rel_path])]
    k = len(nodes) if (is_heavy and len(nodes) <= 5) else min(5, len(nodes), max(2, math.ceil(weight_ms / max(1, int(target_ms * 0.75)))))
    return _pack_nodes_lpt(rel_path, nodes, weight_ms, k, node_timings)


def _expand_partition_item(
    rel_path: str, weight: int, mirror_dir: Path, w_cnt: int, target_ms: int, in_timings: bool,
    node_timings: Optional[Mapping[str, int]] = None,
) -> List[Tuple[int, List[str]]]:
    """Espande un file test pesante o noto se il parallelismo ha almeno 2 worker."""
    if w_cnt < 2 or not (in_timings or _is_heavy_test_path(rel_path)):
        return [(weight, [rel_path])]
    shard_cap = min(target_ms, max(5000, int(target_ms * 0.55))) if in_timings else min(target_ms, max(4000, int(target_ms * 0.45)))
    return _expand_heavy_target(rel_path, weight, mirror_dir, shard_cap, node_timings=node_timings)


def _estimate_heavy_scale(test_files: Sequence[str], timings: Mapping[str, int]) -> float:
    measured = [timings[str(f)] for f in test_files if str(f) in timings]
    if len(measured) < 8 or not any(str(f) not in timings and _is_heavy_test_path(str(f)) for f in test_files):
        return 1.0
    return max(1.0, min(4.0, (sum(measured) / len(measured)) / 2200.0))


def _effective_lpt_weight(
    mirror_dir: Path, rel_path: str, timings: Mapping[str, int], *, heavy_scale: float = 1.0,
) -> int:
    """Scala i pesi dei moduli heavy non ancora misurati per ridurre lo squilibrio LPT cold-start."""
    if rel_path in timings:
        return timings[rel_path]
    if timings and _is_heavy_test_path(rel_path):
        base = 10000 if ("stress/" in rel_path or rel_path.endswith("_stress.py")) else max(6000, min(14000, int(_file_weight(mirror_dir, rel_path) * 0.45)))
        return max(1, int(round(base * heavy_scale)))
    return _cold_estimated_weight(mirror_dir, rel_path, bool(timings))


def partition_targets_lpt(
    test_files: Sequence[str], mirror_dir: Path, workers: int, profile: str = "default", repo_key: Optional[str] = None,
) -> List[List[str]]:
    """Partiziona i file test con LPT espandendo i file pesanti in sotto-target AST bilanciati."""
    if not test_files:
        return []
    w_cnt = max(1, int(workers))
    timings, node_timings = _load_timing_weights(profile, repo_key=repo_key), _load_node_timings(profile, repo_key=repo_key)
    h_scale = _estimate_heavy_scale(test_files, timings)
    weighted = [(_effective_lpt_weight(mirror_dir, str(f), timings, heavy_scale=h_scale), str(f)) for f in test_files]
    target_ms = max(2500, sum(w for w, _ in weighted) // w_cnt)
    expanded: List[Tuple[int, List[str]]] = []
    for weight, rel_path in weighted:
        expanded.extend(_expand_partition_item(rel_path, weight, mirror_dir, w_cnt, target_ms, rel_path in timings, node_timings=node_timings))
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


def merge_junit_xml_files(worker_xmls: Sequence[Path], dest_xml: Path, wall_duration_s: float, record_timings: bool = False, profile: str = "default", repo_key: Optional[str] = None, active_files: Optional[Sequence[str]] = None) -> Optional[Path]:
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


def detect_async_pytest_needed(mirror_dir: Path, test_files: Sequence[str]) -> bool:
    """Rileva configurazioni o test asyncio/anyio evitando falso positivo su test sync."""
    m_res = Path(mirror_dir)
    for cfg_name in ("pytest.ini", "pyproject.toml"):
        cfg_p = m_res / cfg_name
        if cfg_p.is_file():
            try:
                if any(tok in cfg_p.read_text(encoding="utf-8-sig", errors="ignore").lower() for tok in _ASYNC_CFG_MARKERS):
                    return True
            except OSError:
                pass
    for rel_f in test_files:
        fp = (m_res / str(rel_f)) if not Path(str(rel_f)).is_absolute() else Path(str(rel_f))
        if file_has_async_marker(fp):
            return True
    return False


def resolve_worker_count(num_files: int, env: Optional[Mapping[str, str]] = None) -> int:
    """Calcola il numero di worker pytest paralleli con override NK_PYTEST_WORKERS."""
    if num_files < 2:
        return 1
    src_env = os.environ if env is None else env
    if raw := str(src_env.get("NK_PYTEST_WORKERS", "")).strip():
        try:
            return max(1, min(12, num_files, int(raw)))
        except ValueError:
            raw = ""
    return min(10, max(2, (os.cpu_count() or 4) * 2), num_files)


def _has_disqualifying_shard_args(
    norm_targets: Sequence[str], extra_args: Sequence[str], env_map: Mapping[str, str]
) -> bool:
    """Verifica le condizioni che impongono il percorso single-process."""
    if str(env_map.get("NK_PYTEST_WORKERS", "")).strip() == "1" or any("::" in str(t) for t in norm_targets):
        return True
    return any(str(a).strip() in _SINGLE_PROC_FLAGS or str(a).strip().startswith("--maxfail") for a in extra_args)


def _expand_single_target(raw_t: str, m_res: Path) -> List[str]:
    """Espande un singolo target pytest relativo a mirror_dir escludendo __pycache__."""
    if not (text := str(raw_t).strip()):
        return []
    cand = (Path(text) if Path(text).is_absolute() else (m_res / text)).resolve()
    if not cand.is_relative_to(m_res):
        return []
    if cand.is_dir():
        return [fp.relative_to(m_res).as_posix() for fp in sorted(cand.rglob("test_*.py")) if fp.is_file() and "__pycache__" not in fp.parts]
    return [cand.relative_to(m_res).as_posix()] if (cand.is_file() and "__pycache__" not in cand.parts) else []


def should_use_parallel_shards(
    norm_targets: Sequence[str], extra_args: Sequence[str], mirror_dir: Path, env: Optional[Mapping[str, str]] = None
) -> List[str]:
    """Restituisce i path relativi POSIX da shardare oppure [] per single-process."""
    src_env = os.environ if env is None else env
    if _has_disqualifying_shard_args(norm_targets, extra_args, src_env):
        return []
    m_res = mirror_dir.resolve()
    discovered = list(dict.fromkeys(f for raw_t in norm_targets for f in _expand_single_target(raw_t, m_res)))
    filtered = filter_fast_marker_files(discovered, _timing_profile_key(extra_args, coverage=False), m_res)
    return filtered if (len(filtered) >= 4 and resolve_worker_count(len(filtered), src_env) >= 2) else []


def combine_worker_coverage(cov_parts_dir: Path, mirror_dir: Path, cov_json: Path, cov_source: Optional[str] = None, *, preparsed: Optional[Dict[str, Any]] = None) -> bool:
    """Combina i file .coverage.w* dei worker ed esporta cov_json."""
    src = cov_source or resolve_coverage_source(mirror_dir)
    if preparsed is not None:
        return fast_combine_worker_coverage(cov_parts_dir, mirror_dir, cov_json, cov_source=src, preparsed=preparsed)
    return fast_combine_worker_coverage(cov_parts_dir, mirror_dir, cov_json, cov_source=src)


def _build_worker_command(
    shard_files: Sequence[str], w_bt: Path, w_xml: Path, clean_extra: Sequence[str],
    coverage: bool, w_env: Mapping[str, str], cov_source: str = "scripts", disable_async_plugins: bool = True,
) -> List[str]:
    """Costruisce il comando pytest isolato per un singolo worker shard."""
    imp_args = [] if any(str(a).startswith("--import-mode") for a in clean_extra) else ["--import-mode=importlib"]
    async_dis = ["-p", "no:anyio", "-p", "no:asyncio"] if disable_async_plugins else []
    cov_args = ((["-p", "pytest_cov"] if w_env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") else []) + [f"--cov={cov_source}", "--cov-branch", "--cov-report="]) if coverage else []
    return [sys.executable, "-B", "-u", "-m", "pytest", "-p", "no:cacheprovider", *async_dis, *imp_args, f"--basetemp={w_bt.as_posix()}", f"--junitxml={w_xml.as_posix()}", *cov_args, *clean_extra, *shard_files]


def _terminate_timed_out_proc(proc: Any, kill_tree_fn: Optional[Callable[[int], None]]) -> None:
    """Termina l'albero processi di un worker scaduto senza bloccare."""
    if kill_tree_fn is not None and (pid := getattr(proc, "pid", 0) or 0):
        kill_tree_fn(int(pid))
    try:
        proc.kill()
        proc.wait(timeout=2.0)
    except (OSError, subprocess.SubprocessError, ValueError):
        return


def _run_single_worker(
    idx: int, shard_files: Sequence[str], mirror_dir: Path, mirror_root: Path,
    base_env: Mapping[str, str], clean_extra: Sequence[str], deadline: float,
    coverage: bool, cov_parts_dir: Optional[Path], kill_tree_fn: Optional[Callable[[int], None]],
    detached_flags: int, cov_source: str = "scripts", disable_async_plugins: bool = True,
) -> Dict[str, Any]:
    """Esegue un singolo shard pytest in directory temporanee isolate."""
    w_dir = mirror_root / f"w_{idx}"
    w_tmp, w_hooks, w_bt = w_dir / "tmp", w_dir / "hooks_tmp", w_dir / "tmp" / "bt"
    [sub.mkdir(parents=True, exist_ok=True) for sub in (w_tmp, w_hooks, w_bt)]
    cov_extra: Dict[str, str] = {}
    if coverage and cov_parts_dir is not None:
        cov_extra["COVERAGE_FILE"] = str(cov_parts_dir / f".coverage.w{idx}")
        has_ctx = any("--cov-context" in str(a) for a in clean_extra)
        if has_ctx:
            cov_extra["COVERAGE_CORE"] = "ctrace"
        elif sys.version_info >= (3, 14) and "COVERAGE_CORE" not in base_env:
            cov_extra["COVERAGE_CORE"] = "sysmon"
    w_env = {**base_env, "TEMP": str(w_tmp), "TMP": str(w_tmp), "TMPDIR": str(w_tmp), "NK_HOOKS_TEMP_DIR": str(w_hooks), **cov_extra}
    w_xml, w_log = w_dir / "junit.xml", w_dir / "worker.log"
    cmd = _build_worker_command(shard_files, w_bt, w_xml, clean_extra, coverage, w_env, cov_source=cov_source, disable_async_plugins=disable_async_plugins)
    timed_out, w_rc = False, 1
    try:
        with open(w_log, "w", encoding="utf-8", errors="replace") as log_fh:
            proc = subprocess.Popen(cmd, cwd=str(mirror_dir), env=w_env, stdin=subprocess.DEVNULL, stdout=log_fh, stderr=subprocess.STDOUT, creationflags=detached_flags, shell=False)
            try:
                w_rc = int(proc.wait(timeout=max(0.0, deadline - time.perf_counter())))
            except subprocess.TimeoutExpired:
                timed_out, w_rc = True, -1
                _terminate_timed_out_proc(proc, kill_tree_fn)
    except OSError as exc:
        w_rc = 1
        w_log.write_text(f"[WORKER_ERROR] {exc}\n", encoding="utf-8", errors="replace")
    return {"idx": idx, "rc": w_rc, "timed_out": timed_out, "log": w_log.read_text(encoding="utf-8", errors="replace") if w_log.is_file() else "", "xml": w_xml}


def _aggregate_worker_outcomes(outcomes: Sequence[Dict[str, Any]]) -> Tuple[int, bool]:
    """Aggrega exit code e timeout dei worker gestendo rc=5 di shard vuoti."""
    if not outcomes:
        return 5, False
    if any(bool(o.get("timed_out")) for o in outcomes):
        return -1, True
    if non_0_5 := [int(o["rc"]) for o in outcomes if int(o["rc"]) not in (0, 5)]:
        return non_0_5[0], False
    return (5, False) if all(int(o["rc"]) == 5 for o in outcomes) else (0, False)


def _write_combined_log(outcomes: Sequence[Dict[str, Any]], log_file: Optional[Path]) -> str:
    """Unisce i log dei worker e li salva opzionalmente su log_file."""
    parts = [str(o["log"]).rstrip("\n") for o in outcomes if o.get("log")]
    combined_log = ("\n".join(parts) + "\n") if parts else ""
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        log_file.write_text(combined_log, encoding="utf-8", errors="replace")
    return combined_log


def _invoke_combine_worker_coverage(
    cov_parts_dir: Path, mirror_dir: Path, cov_json: Path, cov_source: Optional[str], preparsed: Optional[Dict[str, Any]],
) -> None:
    """Inoltra preparse al combinatore coverage solo quando disponibile."""
    if preparsed is not None:
        combine_worker_coverage(cov_parts_dir, mirror_dir, cov_json, cov_source=cov_source, preparsed=preparsed)
    else:
        combine_worker_coverage(cov_parts_dir, mirror_dir, cov_json, cov_source=cov_source)


def _finalize_parallel_artifacts(
    outcomes: Sequence[Dict[str, Any]], wall_s: float, coverage: bool, timed_out: bool,
    cov_parts_dir: Optional[Path], mirror_dir: Path, cov_json: Optional[Path], junit_xml_path: Optional[Path], log_file: Optional[Path],
    profile: str = "default", cov_source: Optional[str] = None, repo_key: Optional[str] = None, active_files: Optional[Sequence[str]] = None,
    preparsed: Optional[Dict[str, Any]] = None,
) -> str:
    """Consolida log combinato, JUnit XML unificato e coverage JSON."""
    combined_log = _write_combined_log(outcomes, log_file)
    if junit_xml_path is not None:
        merge_junit_xml_files([o["xml"] for o in outcomes], junit_xml_path, wall_s, record_timings=True, profile=profile, repo_key=repo_key, active_files=active_files)
    if coverage and not timed_out and cov_json is not None and cov_parts_dir is not None:
        _invoke_combine_worker_coverage(cov_parts_dir, mirror_dir, cov_json, cov_source, preparsed)
    return combined_log


def _resolve_parallel_env(base_env: Mapping[str, str], disable_async: bool) -> Mapping[str, str]:
    return base_env if (not disable_async or "PYTEST_DISABLE_PLUGIN_AUTOLOAD" in base_env) else {**base_env, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}


def _resolve_eff_repo_key(repo_key: Optional[str], mirror_dir: Path) -> str:
    clean = repo_key.strip() if repo_key and repo_key.strip() else ""
    if clean and not clean.lower().startswith("mirror_"):
        return clean
    name = mirror_dir.name
    if name and not name.lower().startswith("mirror_"):
        return name
    return repo_path_hash12(mirror_dir.parent if name.lower().startswith("mirror_") else mirror_dir)


def _run_shard_pool(
    shards: Sequence[Sequence[str]], mirror_dir: Path, mirror_root: Path, eff_env: Mapping[str, str],
    clean_extra: Sequence[str], deadline: float, coverage: bool, cov_parts_dir: Optional[Path],
    cov_src: Optional[str], disable_async: bool, kill_tree_fn: Optional[Callable[[int], None]], detached_flags: int, preparse_cov: bool,
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Esegue gli shard nel pool e sovrappone il preparse AST coverage."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(shards)) as pool:
        futs = [pool.submit(_run_single_worker, idx, sf, mirror_dir, mirror_root, eff_env, clean_extra, deadline, coverage, cov_parts_dir, kill_tree_fn, detached_flags, cov_source=cov_src, disable_async_plugins=disable_async) for idx, sf in enumerate(shards)]
        preparsed = start_coverage_preparse(mirror_dir, cov_src) if preparse_cov else None
        try:
            return [fut.result() for fut in futs], preparsed
        except Exception:
            close_coverage_preparse(preparsed)
            raise


def _execute_shards_with_budget(
    mirror_dir: Path, mirror_root: Path, test_files: Sequence[str], eff_env: Mapping[str, str],
    clean_extra: Sequence[str], deadline: float, coverage: bool, cov_parts_dir: Optional[Path],
    req_w: int, prof: str, repo_key: str, cov_src: Optional[str], disable_async: bool,
    kill_tree_fn: Optional[Callable[[int], None]], detached_flags: int, *, preparse_cov: bool = False,
) -> Tuple[List[Dict[str, Any]], int, Optional[Dict[str, Any]]]:
    """Acquisisce lo slot di budget globale ed esegue gli shard pytest in parallelo."""
    with WorkerBudgetSlot(req_w) as budget:
        shards = partition_targets_lpt(test_files, mirror_dir, min(req_w, budget.workers), profile=prof, repo_key=repo_key)
        if not shards:
            return [], 0, None
        outcomes, preparsed = _run_shard_pool(shards, mirror_dir, mirror_root, eff_env, clean_extra, deadline, coverage, cov_parts_dir, cov_src, disable_async, kill_tree_fn, detached_flags, preparse_cov)
    return outcomes, len(shards), preparsed


def run_parallel_pytest_shards(
    mirror_dir: Path, mirror_root: Path, test_files: Sequence[str], base_env: Mapping[str, str],
    extra_args: Sequence[str], timeout_sec: float, coverage: bool, cov_json: Optional[Path] = None,
    junit_xml_path: Optional[Path] = None, log_file: Optional[Path] = None, workers: Optional[int] = None,
    kill_tree_fn: Optional[Callable[[int], None]] = None, detached_flags: int = 0, repo_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Esegue gli shard pytest in parallelo su NVMe sotto budget globale <= 12 worker."""
    t0, deadline = time.perf_counter(), time.perf_counter() + max(0.05, float(timeout_sec))
    req_w = min(max(1, len(test_files)), max(1, min(12, int(workers)))) if (workers is not None and workers >= 1) else resolve_worker_count(len(test_files), base_env)
    clean_extra = strip_junitxml_args(extra_args)
    prof, eff_repo_key = _timing_profile_key(clean_extra, coverage), _resolve_eff_repo_key(repo_key, mirror_dir)
    cov_src, disable_async = resolve_coverage_source(mirror_dir), not detect_async_pytest_needed(mirror_dir, test_files)
    eff_env, cov_parts_dir = _resolve_parallel_env(base_env, disable_async), ((mirror_root / "cov_parts") if coverage else None)
    if cov_parts_dir is not None:
        cov_parts_dir.mkdir(parents=True, exist_ok=True)
    outcomes, workers_used, preparsed = _execute_shards_with_budget(
        mirror_dir, mirror_root, test_files, eff_env, clean_extra, deadline, coverage, cov_parts_dir, req_w, prof, eff_repo_key, cov_src, disable_async, kill_tree_fn, detached_flags, preparse_cov=bool(coverage and cov_json is not None),
    )
    try:
        wall_s = round(time.perf_counter() - t0, 3)
        rc, timed_out = _aggregate_worker_outcomes(outcomes)
        combined_log = _finalize_parallel_artifacts(outcomes, wall_s, coverage, timed_out, cov_parts_dir, mirror_dir, cov_json, junit_xml_path, log_file, profile=prof, cov_source=cov_src, repo_key=eff_repo_key, active_files=test_files, preparsed=preparsed)
    finally:
        close_coverage_preparse(preparsed)
    return {"rc": rc, "timed_out": timed_out, "duration_s": round(time.perf_counter() - t0, 3), "log_text": combined_log, "workers_used": workers_used, "junit_xml": junit_xml_path}
