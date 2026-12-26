# -*- coding: utf-8 -*-
# [ROLE]: File-level parallel pytest sharding on NVMe with JUnit XML timing and LPT partitioning.
"""Sharding parallelo file-level su NVMe, timing JUnit XML e partizionamento LPT."""

from __future__ import annotations

import concurrent.futures
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.command_ledger import WorkerBudgetSlot
from _internal.nk_common.cov_combine import (
    close_coverage_preparse,
    fast_combine_worker_coverage,
    resolve_coverage_source,
    start_coverage_preparse,
)
from _internal.nk_common.io import file_has_async_marker, filter_fast_marker_files
from _internal.nk_common.nvme_storage_guards import (  # noqa: F401
    FailClosedNamedMutex,
    repo_path_hash12,
)
from _internal.nk_common.pytest_lpt_planner import (  # noqa: F401
    _FAST_PROFILE_RE,
    _TEMP_REPO_PREFIXES,
    _TIMING_FALLBACKS,
    _build_active_timing_set,
    _classname_to_rel_path,
    _cold_estimated_weight,
    _collect_node_timings_ms,
    _collect_suite_timings_ms,
    _effective_lpt_weight,
    _estimate_heavy_scale,
    _expand_heavy_target,
    _expand_partition_item,
    _extract_suites_from_xml,
    _extract_top_level_test_nodes,
    _file_weight,
    _is_heavy_test_path,
    _load_node_timings,
    _load_timing_weights,
    _lookup_first_timing_dict,
    _maybe_merge_node_timings,
    _node_id_from_testcase,
    _normalize_timing_entries,
    _pack_nodes_lpt,
    _pick_temp_dir_env,
    _prune_and_merge_store,
    _read_timing_store,
    _save_timing_weights,
    _suite_int_attr,
    _testcase_seconds,
    _timing_profile_key,
    _timings_cache_path,
    _update_timing_store_locked,
    merge_junit_xml_files,
    partition_files_lpt,
    partition_targets_lpt,
    strip_junitxml_args,
)

_SINGLE_PROC_FLAGS = frozenset(
    {
        "--collect-only",
        "--lf",
        "--last-failed",
        "--ff",
        "--failed-first",
        "--pdb",
        "-x",
        "--exitfirst",
        "-s",
    }
)
_ASYNC_CFG_MARKERS = ("asyncio_mode", "pytest_asyncio", "anyio")


def detect_async_pytest_needed(mirror_dir: Path, test_files: Sequence[str]) -> bool:
    """Rileva configurazioni o test asyncio/anyio evitando falso positivo su test sync."""
    m_res = Path(mirror_dir)
    for cfg_name in ("pytest.ini", "pyproject.toml"):
        cfg_p = m_res / cfg_name
        if cfg_p.is_file():
            try:
                if any(
                    tok in cfg_p.read_text(encoding="utf-8-sig", errors="ignore").lower()
                    for tok in _ASYNC_CFG_MARKERS
                ):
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
    if str(env_map.get("NK_PYTEST_WORKERS", "")).strip() == "1" or any(
        "::" in str(t) for t in norm_targets
    ):
        return True
    return any(
        str(a).strip() in _SINGLE_PROC_FLAGS or str(a).strip().startswith("--maxfail")
        for a in extra_args
    )


def _expand_single_target(raw_t: str, m_res: Path) -> List[str]:
    """Espande un singolo target pytest relativo a mirror_dir escludendo __pycache__."""
    if not (text := str(raw_t).strip()):
        return []
    cand = (Path(text) if Path(text).is_absolute() else (m_res / text)).resolve()
    if not cand.is_relative_to(m_res):
        return []
    if cand.is_dir():
        return [
            fp.relative_to(m_res).as_posix()
            for fp in sorted(cand.rglob("test_*.py"))
            if fp.is_file() and "__pycache__" not in fp.parts
        ]
    return (
        [cand.relative_to(m_res).as_posix()]
        if (cand.is_file() and "__pycache__" not in cand.parts)
        else []
    )


def should_use_parallel_shards(
    norm_targets: Sequence[str],
    extra_args: Sequence[str],
    mirror_dir: Path,
    env: Optional[Mapping[str, str]] = None,
) -> List[str]:
    """Restituisce i path relativi POSIX da shardare oppure [] per single-process."""
    src_env = os.environ if env is None else env
    if _has_disqualifying_shard_args(norm_targets, extra_args, src_env):
        return []
    m_res = mirror_dir.resolve()
    discovered = list(
        dict.fromkeys(f for raw_t in norm_targets for f in _expand_single_target(raw_t, m_res))
    )
    filtered = filter_fast_marker_files(
        discovered, _timing_profile_key(extra_args, coverage=False), m_res
    )
    return (
        filtered
        if (len(filtered) >= 4 and resolve_worker_count(len(filtered), src_env) >= 2)
        else []
    )


def combine_worker_coverage(
    cov_parts_dir: Path,
    mirror_dir: Path,
    cov_json: Path,
    cov_source: Optional[str] = None,
    *,
    preparsed: Optional[Dict[str, Any]] = None,
) -> bool:
    """Combina i file .coverage.w* dei worker ed esporta cov_json."""
    src = cov_source or resolve_coverage_source(mirror_dir)
    if preparsed is not None:
        return fast_combine_worker_coverage(
            cov_parts_dir, mirror_dir, cov_json, cov_source=src, preparsed=preparsed
        )
    return fast_combine_worker_coverage(cov_parts_dir, mirror_dir, cov_json, cov_source=src)


def _build_worker_command(
    shard_files: Sequence[str],
    w_bt: Path,
    w_xml: Path,
    clean_extra: Sequence[str],
    coverage: bool,
    w_env: Mapping[str, str],
    cov_source: str = "scripts",
    disable_async_plugins: bool = True,
) -> List[str]:
    """Costruisce il comando pytest isolato per un singolo worker shard."""
    imp_args = (
        []
        if any(str(a).startswith("--import-mode") for a in clean_extra)
        else ["--import-mode=importlib"]
    )
    async_dis = ["-p", "no:anyio", "-p", "no:asyncio"] if disable_async_plugins else []
    cov_args = (
        (
            (["-p", "pytest_cov"] if w_env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") else [])
            + [f"--cov={cov_source}", "--cov-branch", "--cov-report="]
        )
        if coverage
        else []
    )
    return [
        sys.executable,
        "-B",
        "-u",
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        *async_dis,
        *imp_args,
        f"--basetemp={w_bt.as_posix()}",
        f"--junitxml={w_xml.as_posix()}",
        *cov_args,
        *clean_extra,
        *shard_files,
    ]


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
    idx: int,
    shard_files: Sequence[str],
    mirror_dir: Path,
    mirror_root: Path,
    base_env: Mapping[str, str],
    clean_extra: Sequence[str],
    deadline: float,
    coverage: bool,
    cov_parts_dir: Optional[Path],
    kill_tree_fn: Optional[Callable[[int], None]],
    detached_flags: int,
    cov_source: str = "scripts",
    disable_async_plugins: bool = True,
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
    w_env = {
        **base_env,
        "TEMP": str(w_tmp),
        "TMP": str(w_tmp),
        "TMPDIR": str(w_tmp),
        "NK_HOOKS_TEMP_DIR": str(w_hooks),
        **cov_extra,
    }
    w_xml, w_log = w_dir / "junit.xml", w_dir / "worker.log"
    cmd = _build_worker_command(
        shard_files,
        w_bt,
        w_xml,
        clean_extra,
        coverage,
        w_env,
        cov_source=cov_source,
        disable_async_plugins=disable_async_plugins,
    )
    timed_out, w_rc = False, 1
    try:
        with open(w_log, "w", encoding="utf-8", errors="replace") as log_fh:
            proc = subprocess.Popen(
                cmd,
                cwd=str(mirror_dir),
                env=w_env,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                creationflags=detached_flags,
                shell=False,
            )
            try:
                w_rc = int(proc.wait(timeout=max(0.0, deadline - time.perf_counter())))
            except subprocess.TimeoutExpired:
                timed_out, w_rc = True, -1
                _terminate_timed_out_proc(proc, kill_tree_fn)
    except OSError as exc:
        w_rc = 1
        w_log.write_text(f"[WORKER_ERROR] {exc}\n", encoding="utf-8", errors="replace")
    return {
        "idx": idx,
        "rc": w_rc,
        "timed_out": timed_out,
        "log": w_log.read_text(encoding="utf-8", errors="replace") if w_log.is_file() else "",
        "xml": w_xml,
    }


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
    cov_parts_dir: Path,
    mirror_dir: Path,
    cov_json: Path,
    cov_source: Optional[str],
    preparsed: Optional[Dict[str, Any]],
) -> None:
    """Inoltra preparse al combinatore coverage solo quando disponibile."""
    if preparsed is not None:
        combine_worker_coverage(
            cov_parts_dir, mirror_dir, cov_json, cov_source=cov_source, preparsed=preparsed
        )
    else:
        combine_worker_coverage(cov_parts_dir, mirror_dir, cov_json, cov_source=cov_source)


def _finalize_parallel_artifacts(
    outcomes: Sequence[Dict[str, Any]],
    wall_s: float,
    coverage: bool,
    timed_out: bool,
    cov_parts_dir: Optional[Path],
    mirror_dir: Path,
    cov_json: Optional[Path],
    junit_xml_path: Optional[Path],
    log_file: Optional[Path],
    profile: str = "default",
    cov_source: Optional[str] = None,
    repo_key: Optional[str] = None,
    active_files: Optional[Sequence[str]] = None,
    preparsed: Optional[Dict[str, Any]] = None,
) -> str:
    """Consolida log combinato, JUnit XML unificato e coverage JSON."""
    combined_log = _write_combined_log(outcomes, log_file)
    if junit_xml_path is not None:
        merge_junit_xml_files(
            [o["xml"] for o in outcomes],
            junit_xml_path,
            wall_s,
            record_timings=True,
            profile=profile,
            repo_key=repo_key,
            active_files=active_files,
        )
    if coverage and not timed_out and cov_json is not None and cov_parts_dir is not None:
        _invoke_combine_worker_coverage(cov_parts_dir, mirror_dir, cov_json, cov_source, preparsed)
    return combined_log


def _resolve_parallel_env(base_env: Mapping[str, str], disable_async: bool) -> Mapping[str, str]:
    return (
        base_env
        if (not disable_async or "PYTEST_DISABLE_PLUGIN_AUTOLOAD" in base_env)
        else {**base_env, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    )


def _resolve_eff_repo_key(repo_key: Optional[str], mirror_dir: Path) -> str:
    clean = repo_key.strip() if repo_key and repo_key.strip() else ""
    if clean and not clean.lower().startswith("mirror_"):
        return clean
    name = mirror_dir.name
    if name and not name.lower().startswith("mirror_"):
        return name
    return repo_path_hash12(mirror_dir.parent if name.lower().startswith("mirror_") else mirror_dir)


def _run_shard_pool(
    shards: Sequence[Sequence[str]],
    mirror_dir: Path,
    mirror_root: Path,
    eff_env: Mapping[str, str],
    clean_extra: Sequence[str],
    deadline: float,
    coverage: bool,
    cov_parts_dir: Optional[Path],
    cov_src: Optional[str],
    disable_async: bool,
    kill_tree_fn: Optional[Callable[[int], None]],
    detached_flags: int,
    preparse_cov: bool,
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Esegue gli shard nel pool e sovrappone il preparse AST coverage."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(shards)) as pool:
        futs = [
            pool.submit(
                _run_single_worker,
                idx,
                sf,
                mirror_dir,
                mirror_root,
                eff_env,
                clean_extra,
                deadline,
                coverage,
                cov_parts_dir,
                kill_tree_fn,
                detached_flags,
                cov_source=cov_src,
                disable_async_plugins=disable_async,
            )
            for idx, sf in enumerate(shards)
        ]
        preparsed = start_coverage_preparse(mirror_dir, cov_src) if preparse_cov else None
        try:
            return [fut.result() for fut in futs], preparsed
        except Exception:
            close_coverage_preparse(preparsed)
            raise


def _execute_shards_with_budget(
    mirror_dir: Path,
    mirror_root: Path,
    test_files: Sequence[str],
    eff_env: Mapping[str, str],
    clean_extra: Sequence[str],
    deadline: float,
    coverage: bool,
    cov_parts_dir: Optional[Path],
    req_w: int,
    prof: str,
    repo_key: str,
    cov_src: Optional[str],
    disable_async: bool,
    kill_tree_fn: Optional[Callable[[int], None]],
    detached_flags: int,
    *,
    preparse_cov: bool = False,
) -> Tuple[List[Dict[str, Any]], int, Optional[Dict[str, Any]]]:
    """Acquisisce lo slot di budget globale ed esegue gli shard pytest in parallelo."""
    with WorkerBudgetSlot(req_w) as budget:
        shards = partition_targets_lpt(
            test_files, mirror_dir, min(req_w, budget.workers), profile=prof, repo_key=repo_key
        )
        if not shards:
            return [], 0, None
        outcomes, preparsed = _run_shard_pool(
            shards,
            mirror_dir,
            mirror_root,
            eff_env,
            clean_extra,
            deadline,
            coverage,
            cov_parts_dir,
            cov_src,
            disable_async,
            kill_tree_fn,
            detached_flags,
            preparse_cov,
        )
    return outcomes, len(shards), preparsed


def run_parallel_pytest_shards(
    mirror_dir: Path,
    mirror_root: Path,
    test_files: Sequence[str],
    base_env: Mapping[str, str],
    extra_args: Sequence[str],
    timeout_sec: float,
    coverage: bool,
    cov_json: Optional[Path] = None,
    junit_xml_path: Optional[Path] = None,
    log_file: Optional[Path] = None,
    workers: Optional[int] = None,
    kill_tree_fn: Optional[Callable[[int], None]] = None,
    detached_flags: int = 0,
    repo_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Esegue gli shard pytest in parallelo su NVMe sotto budget globale <= 12 worker."""
    t0, deadline = time.perf_counter(), time.perf_counter() + max(0.05, float(timeout_sec))
    req_w = (
        min(max(1, len(test_files)), max(1, min(12, int(workers))))
        if (workers is not None and workers >= 1)
        else resolve_worker_count(len(test_files), base_env)
    )
    clean_extra = strip_junitxml_args(extra_args)
    prof, eff_repo_key = (
        _timing_profile_key(clean_extra, coverage),
        _resolve_eff_repo_key(repo_key, mirror_dir),
    )
    cov_src, disable_async = (
        resolve_coverage_source(mirror_dir),
        not detect_async_pytest_needed(mirror_dir, test_files),
    )
    eff_env, cov_parts_dir = (
        _resolve_parallel_env(base_env, disable_async),
        ((mirror_root / "cov_parts") if coverage else None),
    )
    if cov_parts_dir is not None:
        cov_parts_dir.mkdir(parents=True, exist_ok=True)
    outcomes, workers_used, preparsed = _execute_shards_with_budget(
        mirror_dir,
        mirror_root,
        test_files,
        eff_env,
        clean_extra,
        deadline,
        coverage,
        cov_parts_dir,
        req_w,
        prof,
        eff_repo_key,
        cov_src,
        disable_async,
        kill_tree_fn,
        detached_flags,
        preparse_cov=bool(coverage and cov_json is not None),
    )
    try:
        wall_s = round(time.perf_counter() - t0, 3)
        rc, timed_out = _aggregate_worker_outcomes(outcomes)
        combined_log = _finalize_parallel_artifacts(
            outcomes,
            wall_s,
            coverage,
            timed_out,
            cov_parts_dir,
            mirror_dir,
            cov_json,
            junit_xml_path,
            log_file,
            profile=prof,
            cov_source=cov_src,
            repo_key=eff_repo_key,
            active_files=test_files,
            preparsed=preparsed,
        )
    finally:
        close_coverage_preparse(preparsed)
    return {
        "rc": rc,
        "timed_out": timed_out,
        "duration_s": round(time.perf_counter() - t0, 3),
        "log_text": combined_log,
        "workers_used": workers_used,
        "junit_xml": junit_xml_path,
    }


__all__ = [
    "FailClosedNamedMutex",
    "combine_worker_coverage",
    "detect_async_pytest_needed",
    "merge_junit_xml_files",
    "partition_files_lpt",
    "partition_targets_lpt",
    "repo_path_hash12",
    "resolve_coverage_source",
    "resolve_worker_count",
    "run_parallel_pytest_shards",
    "should_use_parallel_shards",
    "strip_junitxml_args",
]
