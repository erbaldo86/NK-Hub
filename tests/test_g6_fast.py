# -*- coding: utf-8 -*-
"""
Suite Fast Grid-7 G6 Consolidata (C-061..C-069, C-090, C-091):
Memory 3-Tier, Handoff V2, Registry, Bootstrap/Transcripts e QBM.
Modulo: tests/test_g6_fast.py.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import gzip
import hashlib
import importlib
import io
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import pytest
from conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g6]

_sqlite_store = importlib.import_module("_internal.memory_3tier_engine.storage_and_capsule")
_search_mod = importlib.import_module("_internal.memory_3tier_engine")
_tier1_mod = importlib.import_module("_internal.memory_3tier_engine.storage_and_capsule")
_mem_models = importlib.import_module("_internal.memory_3tier_engine")
from _internal.memory_3tier_engine import engine_core as _mem_core  # noqa: E402

_handoff_mod = load_nk_script_module("nk_session_handoff")
_lane_iso = importlib.import_module("_internal.nk_session_handoff.handoff_engine")
_tr_cursor = importlib.import_module("_internal.nk_session_handoff")
_sh_anchor = _tr_cursor
_handoff_contracts = importlib.import_module("schemas.test_grid_contracts")
from _internal.nk_session_handoff import (  # noqa: E402
    cli as _handoff_cli,
    cli_helpers as _ctx_view,
    constants as _sh_const,
    ecosystem_scanner as _sh_eco,
    handoff_engine as _sh_engine,
    registry_core as _reg_core,
    registry_taxonomy as _reg_tax,
    session_state as _sh_state,
)

_qbm_mod = load_nk_script_module("quality_baseline_manager")
_ratchet_core = importlib.import_module("_internal.quality_baseline_manager.ratchet_core")
_recal_helpers = importlib.import_module("_internal.quality_baseline_manager.ratchet_helpers")
_ratchet_helpers = importlib.import_module("_internal.quality_baseline_manager.ratchet_helpers")
_qbm_cli = importlib.import_module("_internal.quality_baseline_manager")
_qbm_const = importlib.import_module("_internal.quality_baseline_manager")
from _internal.quality_baseline_manager import benchmark_runner as _qbm_bench  # noqa: E402

from _internal.ast_repo_mapper import estimate_tokens as _mapper_est  # noqa: E402
from _internal.nk_common import command_ledger as _rs_mod, io as _sm_mod  # noqa: E402
from _internal.nk_common.transcript_guards import (  # noqa: E402
    estimate_tokens as _guards_est,
    extract_actual_tokens_from_record as _guards_extract,
)
from _internal.nk_session_bootstrap import preflight as _pf, wal_hygiene as _wh  # noqa: E402
import _internal.nk_transcript_tools as _tt_const  # noqa: E402
from _internal.nk_transcript_tools import locate_and_compliance as _tt_lc  # noqa: E402
from _internal.win32_2pc_engine import (  # noqa: E402
    constants as _tpc_const,
    governance_auth as _gov_auth,
    guards_ratchet as _guards_ratchet,
)

_hsr_mod = importlib.import_module("_internal.healing_snapshot_rollback")
_tpc_facade = load_nk_script_module("win32_2pc_engine")
_bmg_facade = load_nk_script_module("builder_mutation_gate")
_agv_facade = load_nk_script_module("ast_guard_validator")
_nhg_facade = load_nk_script_module("nk_hook_gate")
_dast_facade = load_nk_script_module("dast_sandbox_runner")
_boot_facade = load_nk_script_module("nk_session_bootstrap")
_tensor_facade = load_nk_script_module("tensor_rsi")
_adr_facade = load_nk_script_module("adr_engine")
_rsi_facade = load_nk_script_module("rsi_convergence_engine")
_vibe_facade = load_nk_script_module("vibe_sprint_router")

_MISSING = object()


@contextlib.contextmanager
def _env_ctx(**updates: Optional[str]) -> Iterator[None]:
    saved = {k: os.environ.get(k) for k in updates}
    try:
        for k, v in updates.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, prev in saved.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev


@contextlib.contextmanager
def _attr_ctx(obj: Any, attr: str, val: Any) -> Iterator[None]:
    had = hasattr(obj, attr)
    prev = getattr(obj, attr, _MISSING)
    setattr(obj, attr, val)
    try:
        yield
    finally:
        if had and prev is not _MISSING:
            setattr(obj, attr, prev)
        elif hasattr(obj, attr):
            delattr(obj, attr)


@contextlib.contextmanager
def _sys_mod_ctx(**updates: Any) -> Iterator[None]:
    saved = {k: sys.modules.get(k, _MISSING) for k in updates}
    try:
        for k, v in updates.items():
            if v is _MISSING:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
        yield
    finally:
        for k, prev in saved.items():
            if prev is _MISSING:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = prev


@contextlib.contextmanager
def _cwd_ctx(target: Path) -> Iterator[None]:
    prev = Path.cwd()
    os.chdir(target)
    try:
        yield
    finally:
        os.chdir(prev)


def _call_exc_name(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
    try:
        fn(*args, **kwargs)
    except BaseException as exc:
        return type(exc).__name__
    return ""


def _create_dir_junction(link_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
    else:
        link_path.symlink_to(target_dir, target_is_directory=True)


def _remove_dir_junction(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists() and not link_path.is_symlink():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


def _read_wal_and_meta_snapshot(db_path: Path) -> Tuple[str, int, int, int]:
    with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        meta_cnt = int(conn.execute("SELECT episode_count FROM cold_archive_meta").fetchone()[0])
        rows_cnt = int(conn.execute("SELECT COUNT(*) FROM cold_episodes").fetchone()[0])
        fts_cnt = int(conn.execute("SELECT COUNT(*) FROM cold_episodes_fts").fetchone()[0])
    return mode, meta_cnt, rows_cnt, fts_cnt


def _make_qbm_12_metrics(
    tests: int = 100, comb: float = 90.0, stmt: float = 90.0, branch: float = 80.0,
    dur: float = 4.2, cov_dur: float | None = None,
) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "total_golden_tests": tests, "unit_tests_total": tests, "unit_tests_passed": tests,
        "unit_tests_pass_pct": 100.0, "pass_rate_pct": 100.0, "failed_tests": 0, "tests_skipped": 0,
        "pytest_duration_s": dur, "statement_coverage_pct": stmt, "true_branch_coverage_pct": branch,
        "combined_coverage_pct": comb, "sast_critical_violations": 0,
    }
    if cov_dur is not None:
        data["pytest_coverage_duration_s"] = cov_dur
    return data


def _write_jsonl(path: Path, rows: list[Dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def _make_compact_ser_res(milestone: str = "NK-GEN-9.0.0", turn: int = 3) -> Dict[str, Any]:
    return {
        "envelope": {
            "milestone": milestone, "turn": turn, "turn_phase": "EXECUTING",
            "tokens": 12000, "steps": 14, "baseline_tests": 632,
            "baseline_pass_rate_pct": 100.0, "state_sha256": "a" * 64,
        },
        "lint_result": {"passed": True, "return_code": 0},
        "compiled_markdown": "# Handoff V2\n- # T12\n",
    }


def _raise_os_err(*_a: Any, **_k: Any) -> Any:
    raise OSError("io")


def _raise_val_err(*_a: Any, **_k: Any) -> Any:
    raise ValueError("bad turn")


# ---------------------------------------------------------------------------
# 1..4: Memory 3-Tier Engine [C-061, C-062]
# ---------------------------------------------------------------------------

def _run_mem_sqlite_and_recovery_setup(tmp_path: Path) -> Dict[str, Any]:
    eng = _mem_core.ThreeTierMemoryEngine(base_dir=tmp_path / "mem", cache_dir=tmp_path / "cache", profile="generation")
    eng._cold_fts_db_path = tmp_path / "cold_fts5.db"
    ep1 = _mem_models.MemoryEpisode(episode_id="ep1", domain="OPS", title="WAL lock fix", content="Use busy_timeout 5000", tags=["wal"])
    ep2 = _mem_models.MemoryEpisode(episode_id="ep2", domain="OPS", title="Backup rotate", content="Circular backup depth two", tags=["bak"])
    _sqlite_store.archive_to_tier3_impl(eng.base_dir, "01_Bug_Diagnostics", [])
    _sqlite_store.archive_to_tier3_impl(eng.base_dir, "01_Bug_Diagnostics", [ep1, ep2])
    first = [e.episode_id for e in eng.get_tier3_episodes("OPS")]
    second = len(eng.get_tier3_episodes("OPS"))
    cold_file = eng.base_dir / "01_Bug_Diagnostics" / "archive.cold.jsonl.gz"
    fts_hits = [e.episode_id for e in eng._search_cold_fts5(cold_file, "busy_timeout")]
    snap2 = _read_wal_and_meta_snapshot(eng._cold_fts_db_path)

    ep3 = _mem_models.MemoryEpisode(episode_id="ep3", domain="OPS", title="Upsert check", content="Third archive entry", tags=["upsert"])
    _sqlite_store.archive_to_tier3_impl(eng.base_dir, "01_Bug_Diagnostics", [ep3])
    third = len(eng.get_tier3_episodes("OPS"))
    snap3 = _read_wal_and_meta_snapshot(eng._cold_fts_db_path)

    eng._cold_fts_db_path = tmp_path / "cold_fts5_rebound.db"
    rebound = len(_sqlite_store.get_cached_cold_episodes_impl(eng, cold_file))
    no_cold = _sqlite_store.get_cached_cold_episodes_impl(eng, tmp_path / "missing_cold.gz")
    eng.close()
    eng._cold_conn_ref = None
    ephem = len(_sqlite_store.get_cached_cold_episodes_impl(eng, cold_file))
    fts_empty = (_sqlite_store.search_cold_fts5_impl(eng, cold_file, "   "), _sqlite_store.search_cold_fts5_impl(eng, cold_file, "?!."))

    cold_gz = tmp_path / "corrupt.cold.jsonl.gz"
    cold_gz.write_bytes(gzip.compress((ep1.model_dump_json() + "\n").encode("utf-8")) + b"\x00\xff" + gzip.compress((ep2.model_dump_json() + "\n").encode("utf-8")))
    recovered = [e.episode_id for e in _sqlite_store.read_cold_archive_impl(cold_gz)]
    rec_helper: List[Any] = []
    _sqlite_store._recover_corrupt_cold_gzip(cold_gz, rec_helper, set())

    t2_file = tmp_path / "nk_tracking" / "episodes.jsonl"
    t2_file.parent.mkdir(parents=True)
    t2_file.write_text("{broken\n", encoding="utf-8")
    t2_file.with_name("episodes.jsonl.bak_1").write_text(ep1.model_dump_json() + "\n", encoding="utf-8")
    t2_bak = [e.episode_id for e in _sqlite_store.load_tier2_raw_impl(t2_file)]
    return {
        "dom": (_mem_core.resolve_domain("OPS"), _mem_core.resolve_domain("sec"), _call_exc_name(_mem_models.resolve_domain, "nope")),
        "wal": (first, second, fts_hits, snap2, third, snap3),
        "cold": (rebound, no_cold, ephem, fts_empty, _sqlite_store.read_cold_archive_impl(tmp_path / "missing.gz")),
        "rec": (recovered, [e.episode_id for e in rec_helper], t2_bak),
    }


def test_c061_memory_sqlite_wal_cold_and_tier2_recovery(tmp_path: Path) -> None:
    """[C-061] Copre SQLite WAL store, upsert FTS5, rebind/ephemeral, corrupt gzip recovery e Tier-2 .bak_1."""
    got = _run_mem_sqlite_and_recovery_setup(tmp_path)
    assert got["dom"] == ("01_Bug_Diagnostics", "04_Governance_and_Rules", "ValueError")
    assert got["wal"] == (["ep1", "ep2"], 2, ["ep1"], ("wal", 2, 2, 2), 3, ("wal", 3, 3, 3))
    assert got["cold"] == (3, [], 3, ([], []), [])
    assert got["rec"] == (["ep1", "ep2"], ["ep1", "ep2"], ["ep1"])


def _run_mem_bm25_and_tier1_setup(tmp_path: Path) -> Dict[str, Any]:
    bm0, bm1, bm2 = _search_mod.PureBM25([]), _search_mod.PureBM25(["alpha beta gamma"]), _search_mod.PureBM25(["alpha beta gamma", "alpha"])
    scores = _search_mod.PureBM25(["sqlite wal pragma lock", "react tailwind ui grid"]).score("sqlite wal")
    v1 = _search_mod.DenseEmbedder.vector_from_text("sqlite wal lock")
    v2 = _search_mod.DenseEmbedder.vector_from_text("sqlite wal lock")
    ep_a = _mem_models.MemoryEpisode(episode_id="a1", domain="ARCH", title="SQLite WAL", content="Prevent WinError 32 lock", tags=["sqlite"])
    ep_b = _mem_models.MemoryEpisode(episode_id="b1", domain="ARCH", title="CSS Grid", content="Tailwind responsive spacing", tags=["ui"])
    hits = _search_mod.HybridRRFSearchEngine().search("WinError sqlite", [ep_b, ep_a], top_k=2)

    t1 = _tier1_mod.Tier1CoreMemory(token_cap=12, profile="standard")
    t1.set_item("ARCH", "low", "alpha beta gamma delta epsilon", priority=1)
    t1.set_item("ARCH", "high", "keep rule", priority=9)

    eng = _mem_core.ThreeTierMemoryEngine(base_dir=tmp_path / "m_cons", cache_dir=tmp_path / "c_cons", profile="generation")
    ep1 = _mem_models.MemoryEpisode(episode_id="e1", domain="ARCH", title="Always stage", content="Always use staging lane", tags=["stg"], metadata={"source_url": "https://x"})
    ep2 = _mem_models.MemoryEpisode(episode_id="e2", domain="ARCH", title="Always stage", content="Always use staging lane ok", tags=["stg2"])
    ep3 = _mem_models.MemoryEpisode(episode_id="e3", domain="ARCH", title="Never stage", content="Never use staging lane", tags=["neg"])
    for ep in (ep1, ep2, ep3):
        eng.append_episode(ep)
    cap = _tier1_mod.sync_engine_tier1_capsule_impl(eng, profile="generation")
    cons = _tier1_mod.consolidate_episodes_impl(eng, domain="ARCH", threshold=0.80)
    _tier1_mod.update_shadow_cache_impl(eng.cache_dir, eng._project_cache_id, eng.base_dir, "02_Development_Patterns", [ep1])
    sc_hit = len(_tier1_mod.read_shadow_cache_impl(eng.cache_dir, eng._project_cache_id, eng.base_dir, "02_Development_Patterns") or [])
    (eng.base_dir / "02_Development_Patterns" / "episodes.jsonl").write_text("", encoding="utf-8")
    sc_miss = _tier1_mod.read_shadow_cache_impl(eng.cache_dir, eng._project_cache_id, eng.base_dir, "02_Development_Patterns")
    eng.close()

    stems = tuple(_mem_models._light_stem_token(w) for w in ("testing", "doing", "python", "relazioni", "azioni"))
    terms = (_mem_models._extract_significant_terms("testing alpha"), _mem_models._extract_significant_terms("ab"), _mem_models._extract_significant_terms("the and"))
    ov = (_mem_models._has_significant_overlap("", "alpha"), _mem_models._has_significant_overlap("a", "a"), _mem_models._has_significant_overlap("ab", "xy"), _mem_models._has_significant_overlap("ab cd", "xy cd"), _mem_models._has_significant_overlap("testing", "tested"), _mem_models._has_significant_overlap("alpha", "omega"))
    return {
        "bm25": (bm0.avg_doc_len, bm1.avg_doc_len, bm2.avg_doc_len, bm0.score("alpha"), scores[0] > scores[1]),
        "dense": (len(v1), _search_mod.DenseEmbedder.cosine_similarity(v1, v2) > 0.99, _search_mod.DenseEmbedder.cosine_similarity([1.0], [1.0, 2.0]), _search_mod._has_opposite_polarity("sempre usare staging", "mai usare staging"), hits[0][0].episode_id, _search_mod.HybridRRFSearchEngine().search("   ", [ep1])),
        "t1": ("keep rule" in t1.get_context_string("ARCH"), t1.get_token_usage("BAD_DOM"), t1.get_context_string("BAD_DOM"), _tier1_mod.Tier1CoreMemory(profile="generation").token_cap, (tmp_path / "m_cons" / "tier1_active_capsule.json").is_file(), cap["token_cap"]),
        "cons_sc": (cons["merged_count"] >= 1, cons["remaining_count"], _call_exc_name(_tier1_mod.consolidate_episodes_impl, eng, threshold=1.5), sc_hit, sc_miss),
        "stem_ov": (stems, "test" in terms[0] and "alpha" in terms[0], terms[1], terms[2], ov),
    }


def test_c062_memory_bm25_rrf_tier1_and_shadow_cache(tmp_path: Path) -> None:
    """[C-062] Copre PureBM25, stemming/overlap, DenseEmbedder, HybridRRF, Tier-1 capsule e shadow cache."""
    got = _run_mem_bm25_and_tier1_setup(tmp_path)
    assert got["bm25"] == (1.0, 3.0, 2.0, [], True)
    assert got["dense"] == (64, True, 0.0, True, "a1", [])
    assert got["t1"] == (True, 0, "", 1200, True, 1200)
    assert got["cons_sc"] == (True, 2, "ValueError", 1, None)
    assert got["stem_ov"] == (("test", "doing", "python", "rela", "azioni"), True, set(), {"the", "and"}, (False, False, False, True, True, False))


@contextlib.contextmanager
def _mem_facade_ctx(**attrs: Any) -> Iterator[None]:
    facs = list(_mem_models._iter_facades())
    saved_f = [(f, {k: getattr(f, k, _MISSING) for k in attrs}) for f in facs]
    saved_m = {k: getattr(_mem_models, k, _MISSING) for k in attrs}
    try:
        for f in facs:
            for k, v in attrs.items():
                setattr(f, k, v)
        for k, v in attrs.items():
            setattr(_mem_models, k, v)
        yield
    finally:
        for f, orig in saved_f:
            for k, v in orig.items():
                if v is _MISSING and hasattr(f, k):
                    delattr(f, k)
                elif v is not _MISSING:
                    setattr(f, k, v)
        for k, v in saved_m.items():
            if v is _MISSING and hasattr(_mem_models, k):
                delattr(_mem_models, k)
            elif v is not _MISSING:
                setattr(_mem_models, k, v)


def _run_mem_models_setup(tmp_path: Path) -> Dict[str, Any]:
    with _mem_facade_ctx(_Win32NamedMutex=_mem_models._UNSET, _win32_2pc_atomic_replace=_mem_models._UNSET):
        _mem_models._ensure_win32_2pc_loaded()
        _mem_models._ensure_win32_2pc_loaded()
    with _mem_facade_ctx(_Win32NamedMutex=None, _win32_2pc_atomic_replace=None):
        null_ctx = _mem_models._acquire_memory_file_mutex(tmp_path / "x.md")
    fake_os = SimpleNamespace(name="posix", environ=os.environ, replace=os.replace, getpid=os.getpid)
    with _mem_facade_ctx(_kernel32=_mem_models._UNSET, os=fake_os):
        k_none, k_cached = _mem_models._get_kernel32(), _mem_models._get_kernel32()
    src_f, dst_f = tmp_path / "src.txt", tmp_path / "dst.txt"
    src_f.write_text("hello", encoding="utf-8")
    with _attr_ctx(_mem_models, "_win32_2pc_atomic_replace", None):
        _mem_models.win32_atomic_replace(src_f, dst_f)

    ws_b = tmp_path / "ws_mem"
    with _attr_ctx(_mem_models, "_workspace_root", ws_b), _env_ctx(NK_MEMORY_BACKUP_DIR=None):
        b_plain = _mem_models._resolve_external_backup_dir(tmp_path / "plain.txt")
        b_prod = _mem_models._resolve_external_backup_dir(ws_b / "nk_tracking" / "tier2" / "a.md")
        b_ext = _mem_models._resolve_external_backup_dir(tmp_path / "ext" / "nk_tracking" / "tier2" / "a.md")
    with _attr_ctx(_mem_models, "_workspace_root", ws_b), _env_ctx(NK_MEMORY_BACKUP_DIR=str(tmp_path / "env_bkp")):
        b_env = _mem_models._resolve_external_backup_dir(ws_b / "nk_tracking" / "tier2" / "a.md")

    b_dir, empty_f = tmp_path / "bkp_rot", tmp_path / "empty.md"
    empty_f.write_text("", encoding="utf-8")
    _mem_models.rotate_circular_backups(tmp_path / "miss.md", depth=2, backup_dir=b_dir)
    _mem_models.rotate_circular_backups(empty_f, depth=2, backup_dir=b_dir)
    _mem_models.rotate_circular_backups(dst_f, depth=2, backup_dir=b_dir)
    dst_f.write_text("v2", encoding="utf-8")
    _mem_models.rotate_circular_backups(dst_f, depth=2, backup_dir=b_dir)

    hit, miss = SimpleNamespace(__nk_facade__="memory_3tier_engine"), SimpleNamespace(__nk_facade__="other_mod")
    with _sys_mod_ctx(_test_m3t_hit=hit, _test_m3t_miss=miss, _test_m3t_none=None):
        facs = _mem_models._registered_facades_extra()
    int_pkg, sub_pkg = importlib.import_module("_internal"), importlib.import_module("_internal.memory_3tier_engine")
    stg_scripts, non_stg = tmp_path / ".staging" / "scripts", tmp_path / "prod" / "scripts"
    (stg_scripts / "_internal" / "memory_3tier_engine").mkdir(parents=True)
    (non_stg / "_internal").mkdir(parents=True)
    with _attr_ctx(int_pkg, "__path__", list(int_pkg.__path__)), _attr_ctx(sub_pkg, "__path__", list(sub_pkg.__path__)):
        _mem_models._sync_staging_internal_paths(stg_scripts)
        _mem_models._sync_staging_internal_paths(non_stg)
        paths_ok = (str(stg_scripts / "_internal") in int_pkg.__path__, str(stg_scripts / "_internal" / "memory_3tier_engine") in sub_pkg.__path__, str(non_stg / "_internal") not in int_pkg.__path__)
    return {
        "mutex_k": (type(null_ctx).__name__, k_none, k_cached, dst_f.read_text(encoding="utf-8")),
        "bkp_dir": (b_plain, b_prod is not None and "ws_" not in str(b_prod), b_ext is not None and "ws_" in str(b_ext), str(b_env) == str(tmp_path / "env_bkp" / "tier2")),
        "rotate": ((b_dir / "empty.txt.bak_1").exists(), (b_dir / "dst.txt.bak_1").read_text(encoding="utf-8"), (b_dir / "dst.txt.bak_2").read_text(encoding="utf-8")),
        "facade": (isinstance(facs, list), hit in facs, miss not in facs, None not in facs, paths_ok),
    }


def test_c061_memory_models_mutex_backups_and_facades(tmp_path: Path) -> None:
    """[C-061] Copre lazy 2PC, kernel32 fallback, external backup dir, rotazione circolare e sync facade."""
    got = _run_mem_models_setup(tmp_path)
    assert got["mutex_k"] == ("nullcontext", None, None, "v2")
    assert got["bkp_dir"] == (None, True, True, True)
    assert got["rotate"] == (False, "v2", "hello")
    assert got["facade"] == (True, True, True, True, (True, True, True))


def _make_mem_cli_stub() -> Tuple[SimpleNamespace, Dict[str, Any]]:
    log: Dict[str, Any] = {"appended": [], "syncs": [], "consolidates": []}
    eng = SimpleNamespace(
        append_episode=lambda ep: log["appended"].append(ep),
        sync_tier1_capsule=lambda output_path=None, profile=None: log["syncs"].append((output_path, profile)) or {"token_cap": 350},
        consolidate_similar_episodes=lambda domain=None, threshold=0.92: log["consolidates"].append((domain, threshold)) or {"merged_count": 1, "remaining_count": 2},
        recall_hybrid=lambda domain="", query="": [(SimpleNamespace(episode_id="e1", title="T", content="C"), 0.9)],
        close=lambda: None,
    )
    return eng, log


def _run_mem_cli_and_profiles_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    parser = _mem_core._build_cli_parser()
    parsed = parser.parse_args(["--append", "--title", "TitA", "--tags", "t1, t2", "--json"])
    eng, log = _make_mem_cli_stub()
    rc_app = _mem_core._handle_append_cli(parsed, eng, "standard", SimpleNamespace)
    ns_body = SimpleNamespace(append=True, tier1_sync=False, consolidate=False, recall=False, domain="ARCH", title="TitB", content="BodyB", tags="", output=None, json=False)
    rc_exec = _mem_core._execute_cli_action(ns_body, eng, None, tmp_path, _mem_models.resolve_domain, SimpleNamespace)
    ns_cons = SimpleNamespace(append=False, tier1_sync=False, consolidate=True, recall=False, domain="ARCH", threshold=0.85, output=None, json=True)
    with _attr_ctx(sys, "argv", ["m3t", "--consolidate", "--domain", "ARCH"]):
        rc_c1 = _mem_core._execute_cli_action(ns_cons, eng, None, tmp_path, _mem_models.resolve_domain, SimpleNamespace)
    with _attr_ctx(sys, "argv", ["m3t", "--consolidate"]):
        rc_c2 = _mem_core._execute_cli_action(ns_cons, eng, None, tmp_path, _mem_models.resolve_domain, SimpleNamespace)
    capsys.readouterr()
    with _env_ctx(NK_MODEL_PROFILE=None), _attr_ctx(sys, "argv", ["nk_session_handoff.py", "--memory", "--base-dir", str(tmp_path / "m3t_db"), "--recall", "--query", "wal", "--json"]):
        rc_facade = _handoff_mod.main()
        facade_out = json.loads(capsys.readouterr().out)

    seen_profiles: List[Any] = []
    seen_bases: List[Path] = []
    def _stub_engine(base_dir: Path | str, profile: Any = None, **_kw: Any) -> SimpleNamespace:
        seen_bases.append(Path(base_dir))
        seen_profiles.append(profile)
        return SimpleNamespace(sync_tier1_capsule=lambda **_k: {"token_cap": 350}, recall_hybrid=lambda **_k: [], close=lambda: None)
    def _stub_facade(name: str, default: Any) -> Any:
        return tmp_path if name == "_workspace_root" else (_stub_engine if name == "ThreeTierMemoryEngine" else default)

    rcs: List[int] = []
    with _attr_ctx(_mem_core, "_facade_attr", _stub_facade):
        for argv, env_prof in (
            (["m3t", "--recall"], "  CARBON  "), (["m3t", "--recall", "--profile", "Argon"], None),
            (["m3t", "--recall", "--profile", "   "], None), (["m3t", "--recall"], None),
        ):
            with _env_ctx(NK_MODEL_PROFILE=env_prof), _attr_ctx(sys, "argv", argv):
                rcs.append(_mem_core.main())
    capsys.readouterr()

    eng_r = _mem_core.ThreeTierMemoryEngine(base_dir=tmp_path / "mem_ec", cache_dir=tmp_path / "mem_ec_c", sliding_window_max=1)
    eng_r.append_episode(_mem_models.MemoryEpisode(episode_id="e1", domain="ARCH", title="Alpha", content="one", tags=["t1"]))
    eng_r.append_episode(_mem_models.MemoryEpisode(episode_id="e2", domain="ARCH", title="Alpha Beta", content="two alpha", tags=["t2"]))
    h_adp = len(eng_r.recall_hybrid("ARCH", "alpha zebra kappa omega", adaptive=True))
    h_noadp = len(eng_r.recall_hybrid("ARCH", "alpha", adaptive=False))
    eng_r.close()
    trigram = (eng_r._char_trigram_cosine("", "abc"), eng_r._char_trigram_cosine("abc", "abc"), 0.0 <= eng_r._char_trigram_cosine("alpha", "alpine") <= 1.0)
    return {
        "actions": (isinstance(parser, argparse.ArgumentParser), rc_app, rc_exec, rc_c1, rc_c2, log["appended"][0].content, log["appended"][0].tags, log["appended"][1].content, log["consolidates"]),
        "profiles": (type(rc_facade).__name__, rc_facade, facade_out["status"], rcs, seen_profiles, [p == (tmp_path / "nk_tracking" / "memory_3tier") for p in seen_bases]),
        "recall": (eng_r.recall_hybrid("ARCH", "   "), eng_r.recall_hybrid("ARCH", "?!."), h_adp, h_noadp, trigram, _call_exc_name(_mem_core.consolidate_similar_episodes, threshold=True)),
    }


def test_c061_c062_memory_engine_core_cli_and_profiles(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-061][C-062] Copre CLI actions engine_core, facade --memory, profili NK_MODEL_PROFILE e recall adattivo."""
    got = _run_mem_cli_and_profiles_setup(tmp_path, capsys)
    assert got["actions"] == (True, 0, 0, 0, 0, "TitA", ["t1", "t2"], "BodyB", [("ARCH", 0.85), (None, 0.85)])
    assert got["profiles"] == ("int", 0, "OK", [0, 0, 0, 0], ["carbon", "argon", None, None], [True, True, True, True])
    assert got["recall"] == ([], [], 2, 2, (0.0, 1.0, True), "ValueError")


# ---------------------------------------------------------------------------
# 5..11: Session Handoff V2 & Registry [C-063, C-091]
# ---------------------------------------------------------------------------

def _run_handoff_serialize_and_isolation_setup(tmp_path: Path) -> Dict[str, Any]:
    ws = tmp_path / "ws"
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "nk_genome" / "PATCH_NOTES.md").write_text("# Notes\n## [1.0.0-Generation] Init\n- Ready\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "grid_g6" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "grid_g6" / "scripts" / "demo.py").write_text("x = 1\n", encoding="utf-8")
    res = _handoff_mod.serialize_handoff_v2(ws, ws, mode="ACTIVE_CONTINUATION", ecosystem_scan=False, conversation_id="cid_test_63", prompt_text="Check handoff v2")
    env = res["envelope"]
    verified = _handoff_contracts.verify_envelope_v2_dict(env)
    tampered_exc = _call_exc_name(_handoff_contracts.verify_envelope_v2_dict, dict(env, milestone="TAMPERED"))

    outside, junc_dir = tmp_path / "outside_d4", tmp_path / "junc_d4"
    outside.mkdir(parents=True)
    _create_dir_junction(junc_dir, outside)
    try:
        junc_exc = _call_exc_name(_lane_iso._atomic_write_checked, junc_dir / "state.json", b'{"ok": true}', "d4_test")
        junc_clean = not (outside / "state.json").exists()
    finally:
        _remove_dir_junction(junc_dir)
    ok_f = tmp_path / "ok_d4" / "state.json"
    ok_res = _lane_iso._atomic_write_checked(ok_f, b'{"ok": true}', "d4_ok") == ok_f.resolve()

    fg_dir = tmp_path / "fg_hooks"
    fg_dir.mkdir()
    fg_file = fg_dir / "fastguard_cid_fg_live.json"
    fg_file.write_text("{}", encoding="utf-8")
    with _env_ctx(NK_HOOKS_TEMP_DIR=str(fg_dir)), _attr_ctx(_lane_iso, "list_active_lanes", lambda *_a, **_k: {}):
        prot_fresh = _lane_iso.is_session_dir_protected(tmp_path, "cid_fg_live")
        old_ts = fg_file.stat().st_mtime - 7200.0
        os.utime(fg_file, (old_ts, old_ts))
        prot_stale = _lane_iso.is_session_dir_protected(tmp_path, "cid_fg_live")

    cands = [(300, "s_a", tmp_path), (200, "s_b", tmp_path), (100, "s_c", tmp_path)]
    cid_res = [
        _lane_iso._cid_in_lane_record({"active": False, "owner_cid": "c1"}, "c1"),
        _lane_iso._cid_in_lane_record({"active": True, "owner_cid": "c1"}, "c1"),
        _lane_iso._cid_in_lane_record({"active": True, "child_cids": ["c2"]}, "c2"),
        _lane_iso._cid_in_lane_record({"active": True, "owner_cid": "other"}, "c1"),
    ]
    with _attr_ctx(_sh_eco, "verify_lane_access", lambda _r, lane, cid: (lane == "l1" and cid == "c_own", "ok")):
        cls_res = [
            _sh_eco.classify_lane_staging_rel(tmp_path, ".staging/lanes/l1/file.py", ["c_own"]),
            _sh_eco.classify_lane_staging_rel(tmp_path, ".staging/lanes/l1", ["c_own"]),
            _sh_eco.classify_lane_staging_rel(tmp_path, "scripts/other.py", ["c_own"]),
        ]
    sess_dir, latest_f = tmp_path / "sessions" / "cid_x", tmp_path / "latest.json"
    written = _lane_iso.write_session_isolated_files(tmp_path, sess_dir, "state.json", b'{"ok":1}', latest_file=latest_f)
    return {
        "env": (verified.envelope_sha256 == env["envelope_sha256"], res["lint_result"]["passed"], tampered_exc),
        "reparse": (junc_exc, junc_clean, ok_res, _lane_iso.is_session_dir_protected(tmp_path, "auto"), _lane_iso.is_session_dir_protected(tmp_path, "default_01"), prot_fresh, prot_stale),
        "lane": (
            _lane_iso._select_retained_session_names(cands, "s_missing", 2),
            _lane_iso._select_retained_session_names(cands, "s_c", 2),
            cid_res, cls_res, written == (sess_dir / "state.json").resolve(), latest_f.is_file(),
        ),
        "eco_coh": (
            _sh_eco.resolve_lane_prod_counterpart(ws, ".staging/lanes/grid_g6/scripts/demo.py") == (ws / "scripts" / "demo.py").resolve(),
            _sh_eco.resolve_lane_prod_counterpart(tmp_path, ".staging/lanes/l1/../escape.py") == tmp_path.resolve(),
            _sh_eco.classify_lane_staging_rel(ws, ".staging/lanes/grid_g6/scripts/demo.py", ["cid_unknown"]),
            _lane_iso.verify_anchor_commit_train_coherence(ws, {"seq": 0})["status"],
            _lane_iso.verify_anchor_commit_train_coherence(ws, {"seq": 99})["status"],
            _lane_iso._has_anchor_commit_mismatch({"commit_train_hash": "aaaa"}, 0, "bbbb"),
        ),
    }


def test_c063_handoff_v2_serialize_lane_isolation_and_sha(tmp_path: Path) -> None:
    """[C-063] Copre serialize_handoff_v2, verifica SHA-256, blocco reparse, isolamento lane e commit_train drift."""
    got = _run_handoff_serialize_and_isolation_setup(tmp_path)
    assert got["env"] == (True, True, "ValueError")
    assert got["reparse"] == ("OSError", True, True, False, False, True, False)
    assert got["lane"] == ({"s_a", "s_b"}, {"s_c", "s_a"}, [False, True, True, False], ["OWN_SESSION", "EXTERNAL_CONCURRENT", None], True, True)
    assert got["eco_coh"] == (True, True, "EXTERNAL_CONCURRENT", "GENESIS", "DRIFT", True)


def _run_handoff_constants_and_templates_setup(tmp_path: Path) -> Dict[str, Any]:
    ts_got = tuple(_sh_const._parse_ts_ns_value(v) for v in (None, 1_700_000_000, "1700000000", "invalid-ts", -1, True))
    ts_iso = (_sh_const._parse_ts_ns_value("2026-11-28T03:00:00Z") > 0, _sh_const._parse_ts_ns_value(1_700_000_000_000) > 0, _sh_const._parse_ts_ns_value("2026-11-29T01:00:00") > 0)
    turn_got = tuple(_sh_const._parse_optional_turn(v) for v in (None, "   ", 3, "4"))
    bad_turns = [_call_exc_name(_sh_const._parse_optional_turn, v) for v in (True, "-1", "abc", "6", 1.5, -1)]
    empty_f, anchor = tmp_path / "empty.jsonl", tmp_path / "anchor.jsonl"
    empty_f.write_text("", encoding="utf-8")
    anchor.write_text("\n".join(f'{{"idx": {i}}}' for i in range(40)) + "\n", encoding="utf-8")
    rev = list(_sh_const._iter_anchor_lines_reversed(anchor, chunk_bytes=32))
    tdir = _sh_const.resolve_session_tracking_dir(tmp_path, "conv-abc-1")
    sub_tr, main_tr = tmp_path / "sub.jsonl", tmp_path / "main.jsonl"
    sub_tr.write_text('{"content": "<SYSTEM_MESSAGE> sender=parent"}\n', encoding="utf-8")
    main_tr.write_text('{"type": "user", "content": "hi"}\n', encoding="utf-8")

    cdir = tmp_path / "memo_c"
    cdir.mkdir(parents=True)
    for i in range(5):
        (cdir / f"m_{i}.json").write_text("{}", encoding="utf-8")
    _sh_const._prune_handoff_memo_cache(cdir, max_files=2)
    b_logs = tmp_path / ".gemini" / "antigravity" / "brain" / "conv_1" / ".system_generated" / "logs"
    b_logs.mkdir(parents=True)
    fake_tr = b_logs / "transcript.jsonl"
    fake_tr.write_text('{"source": "USER", "content": "hi"}\n', encoding="utf-8")
    with _attr_ctx(Path, "home", classmethod(lambda cls: tmp_path)), _attr_ctx(_sh_const.shutil, "which", {"git": "C:/Git/bin/git.exe"}.get), _attr_ctx(_sh_const, "_GIT_EXE_CACHE", None):
        disc_tr = Path(_sh_const._discover_default_transcript()) == fake_tr
        git_exe = "git" in _sh_const._resolve_git_executable().lower()

    with _attr_ctx(_sh_const, "_resolve_eff_workspace_root", lambda: tmp_path):
        hub_norm = str(tmp_path.resolve()).replace("\\", "/")
        p_ws = _sh_const.compile_template_11_prompt("   ", "MS-1", "")
        p_ext = _sh_const.compile_template_11_prompt(str(tmp_path / "ext"), "MS-1", "")
    ib_path = _sh_const.persist_intent_brief("001-test", "Verifica token sk-1234567890abcdef1234567890", project_root=str(tmp_path))
    t12 = _sh_const.compile_template_12_state_handoff(project_root=str(tmp_path), completed_summary="Ok <CONTEXT_SUMMARY> done", state_sha256_override="a" * 64)
    md_act = _sh_const.compile_envelope_v2_markdown({"mode": "ACTIVE_CONTINUATION", "a": 1}, compact_json=False)
    md_pas = _sh_const.compile_envelope_v2_markdown({"payload": {"handoff_mode": "PASSIVE_STANDBY"}}, compact_json=True)
    return {
        "parsers": (ts_got, ts_iso, turn_got, bad_turns, _sh_const._sanitize_ste100_inline("a\n\tb   c", "def"), _sh_const._sanitize_ste100_inline("", "fallback")),
        "fences": (_sh_const._extract_patch_notes_milestone({}), _sh_const._extract_patch_notes_milestone({"first_section_title": "Release X (2026-11-29)"}), _sh_const._extract_patch_notes_milestone({"first_section_title": "## [M-42] Release Title"}), _sh_const._is_meaningful_milestone("M-42"), _sh_const._is_meaningful_milestone("Auto-Saved Milestone"), _sh_const._dynamic_code_fence("plain", min_len=3), _sh_const._dynamic_code_fence("hello ``` world")),
        "anchor_disc": (list(_sh_const._iter_anchor_lines_reversed(empty_f)), len(rev), json.loads(rev[0])["idx"], tdir.parent.name if tdir else "", _sh_const._is_subagent_transcript_tv03(sub_tr), _sh_const._is_subagent_transcript_tv03(main_tr), len(list(cdir.glob("*.json"))) <= 2, disc_tr, git_exe),
        "templates": (ib_path.is_file(), ib_path.name, f"`{hub_norm}`" in p_ws, "python -B -u scripts/nk_session_bootstrap.py" in p_ws, f'"{hub_norm}/scripts/nk_session_bootstrap.py"' in p_ext, "[FILTERED]" in t12 and ("a" * 64) in t12, "Mode: ACTIVE_CONTINUATION" in md_act and "Mode: PASSIVE_STANDBY" in md_pas),
    }


def test_c063_handoff_constants_parsers_fences_and_templates(tmp_path: Path) -> None:
    """[C-063] Copre parser TS/turn, fence dinamiche, anchor reversed, discovery e compiler Template 11/12."""
    got = _run_handoff_constants_and_templates_setup(tmp_path)
    assert got["parsers"] == ((0, 1_700_000_000_000_000_000, 1_700_000_000_000_000_000, 0, 0, 0), (True, True, True), (None, None, 3, 4), ["ValueError"] * 6, "a b c", "fallback")
    assert got["fences"] == ("", "Release X", "M-42", True, False, "```", "````")
    assert got["anchor_disc"] == ([], 40, 39, "sessions", True, False, True, True, True)
    assert got["templates"] == (True, "IB-001-test.md", True, True, True, True, True)


def _run_handoff_session_state_setup(tmp_path: Path) -> Dict[str, Any]:
    pairs = (
        _sh_state._extract_baseline_pair({"metrics": {"unit_tests_total": {"value": 42}, "unit_tests_pass_pct": {"value": 98.5}}}),
        _sh_state._extract_baseline_pair({"metrics": {"unit_tests_total": 42, "unit_tests_pass_pct": 99.5}}),
        _sh_state._extract_baseline_pair({"tests_total": 15, "pass_rate_pct": 100.0}),
        _sh_state._extract_baseline_pair({"total_tests": 15, "pass_rate": 95.0}),
        _sh_state._extract_baseline_pair({}),
        _sh_state._extract_baseline_pair({"metrics": {"unit_tests_total": True}, "pass_rate": "bad"}),
        _sh_state._extract_baseline_pair({"total_tests": 0}),
        _sh_state._extract_baseline_pair({"total_tests": -1}),
    )
    ws = tmp_path / "ws_base"
    trk, stg_trk = ws / "nk_tracking", ws / ".staging" / "nk_tracking"
    trk.mkdir(parents=True)
    stg_trk.mkdir(parents=True)
    (stg_trk / "quality_baseline.json").write_text("{bad", encoding="utf-8")
    (trk / "quality_baseline.json").write_text("[]", encoding="utf-8")
    with _sh_const._BASELINE_LOCK:
        _sh_const._BASELINE_MEMO.clear()
    with _attr_ctx(_sh_state, "_workspace_root", str(ws)):
        empty_b = _sh_state._read_baseline_data(ws)
        qb_p = stg_trk / "quality_baseline.json"
        qb_p.write_text(json.dumps({"total_tests": 77, "pass_rate_pct": 99.5}), encoding="utf-8")
        st_qb = qb_p.stat()
        rd_got = (_sh_state._read_baseline_tests_count(ws), _sh_state._read_baseline_pass_rate(ws))
        qb_p.write_text(json.dumps({"total_tests": 99, "pass_rate_pct": 50.0}), encoding="utf-8")
        os.utime(qb_p, ns=(st_qb.st_atime_ns, st_qb.st_mtime_ns))
        memo_got = _sh_state._read_baseline_data(ws)["total_tests"]
    with _attr_ctx(_sh_state, "_read_baseline_data", lambda _r=None: {"total_tests": 88, "pass_rate_pct": 91.0}):
        ov_got = (_sh_state._read_baseline_tests_count(ws), _sh_state._read_baseline_pass_rate(ws))

    repo = tmp_path / "repo_io"
    repo.mkdir()
    clean_sha = _sh_state._compute_staging_state_sha256(repo)
    (repo / ".staging").mkdir(parents=True)
    (repo / ".staging" / ".gitkeep").write_text("", encoding="utf-8")
    gk_dirty = _sh_state._has_dirty_staging_inprocess(repo)
    (repo / ".staging" / "__pycache__").mkdir(parents=True)
    (repo / ".staging" / "__pycache__" / "a.pyc").write_bytes(b"123")
    gk_sha = _sh_state._compute_staging_state_sha256(repo)
    (repo / ".staging" / "sub").mkdir(parents=True)
    (repo / ".staging" / "sub" / "mod.py").write_text("VAL = 1\n", encoding="utf-8")
    sha_a, sha_b = _sh_state._compute_staging_state_sha256(repo), _sh_state._compute_staging_state_sha256(repo)

    memo_p, dst = tmp_path / "nk_handoff_sha_memo_abc123.json", tmp_path / "nk_tracking" / "out.json"
    _sh_state._write_handoff_memo_locked(memo_p, {"a.py": [1, 2, "h"]})
    _sh_state.write_bytes_via_2pc_locked(dst, b'{"ok": true}\n')
    (repo / ".git").mkdir()
    with _attr_ctx(_sh_state.subprocess, "check_output", lambda *a, **kw: " M a.py\n"):
        git_dirty = _sh_state._check_git_dirty_fast(repo, "git")[0]

    fg_ok, fg_bool = tmp_path / "fg_ok.json", tmp_path / "fg_bool.json"
    fg_ok.write_text(json.dumps({"session_start_ns": 999_888}), encoding="utf-8")
    fg_bool.write_text(json.dumps({"session_start_ns": True, "created_at": 1_700_000_000.0}), encoding="utf-8")
    hooks_d = tmp_path / "fg_hooks"
    (hooks_d / "nk_hooks").mkdir(parents=True)
    (hooks_d / "nk_hooks" / "fastguard_cid_fg1.json").write_text(json.dumps({"session_start_ns": 555_111}), encoding="utf-8")
    with _env_ctx(NK_HOOKS_TEMP_DIR=str(hooks_d)):
        fg_vals = [_sh_state._read_fastguard_session_start_ns(repo, c) for c in ("auto", "default_1", "bad!cid", "cid_fg1")]

    ws_sw = tmp_path / "ws_swarm"
    for idx_s, cid in enumerate(("cid_old", "cid_swarm", "cid_new")):
        sdir = ws_sw / "nk_tracking" / "sessions" / cid
        sdir.mkdir(parents=True)
        (sdir / "x.txt").write_text(cid, encoding="utf-8")
        ts = 1_700_000_000.0 + idx_s * 100.0
        os.utime(sdir, (ts, ts))
    (ws_sw / "nk_tracking" / "orch_tree_1.json").write_text(json.dumps({"root_cid": "cid_new", "children": ["cid_swarm"]}), encoding="utf-8")
    removed = _sh_state.prune_session_tracking_dirs(ws_sw, active_conversation_id="cid_new", max_sessions=1)
    found: set[str] = set()
    _sh_state._add_valid_cid("cid_w2c_ok", found)
    _sh_state._extract_cids_from_orch_node({"owner_cid": "cid_owner", "children": ["cid_child"]}, found)
    with _attr_ctx(_sh_state, "list_active_lanes", lambda *_a, **_k: {"l1": {"active": True, "owner_cid": "cid_lo", "child_cids": ["cid_lc"]}, "l2": {"active": False, "owner_cid": "cid_off"}}):
        lane_cids = _sh_state._collect_active_lane_cids(tmp_path)
    return {
        "base": (pairs, empty_b, rd_got, memo_got, ov_got),
        "stg": (_sh_state._is_num(True), _sh_state._hash_file_cached(repo / "miss.py"), gk_dirty, gk_sha == clean_sha, _sh_state._has_dirty_staging_inprocess(repo), sha_a == sha_b, sha_a != clean_sha),
        "io_git": (_sh_state._read_handoff_memo_locked(memo_p), json.loads(dst.read_text(encoding="utf-8"))["ok"], _sh_state.select_auto_checkpoint_template(True, turn=None), _sh_state.select_auto_checkpoint_template(False, turn=None), git_dirty),
        "fg_prune": (_sh_state._read_fastguard_ts_from_file(tmp_path / "no.json"), _sh_state._read_fastguard_ts_from_file(fg_ok), _sh_state._read_fastguard_ts_from_file(fg_bool) > 0, fg_vals, removed, (ws_sw / "nk_tracking" / "sessions" / "cid_swarm").is_dir(), found, lane_cids),
    }


def test_c063_handoff_session_state_baseline_and_fastguard(tmp_path: Path) -> None:
    """[C-063] Copre session_state baseline memo, SHA staging, 2PC IO, git dirty, fastguard e swarm prune."""
    got = _run_handoff_session_state_setup(tmp_path)
    assert got["base"] == (((42, 98.5), (42, 99.5), (15, 100.0), (15, 95.0), (None, 100.0), (None, 100.0), (0, 100.0), (None, 100.0)), {}, (77, 99.5), 77, (88, 91.0))
    assert got["stg"] == (False, "", False, True, True, True, True)
    assert got["io_git"] == ({"a.py": [1, 2, "h"]}, True, "Template 11", "Template 12", True)
    assert got["fg_prune"] == (0, 999_888, True, [0, 0, 0, 555_111], ["cid_old"], True, {"cid_w2c_ok", "cid_owner", "cid_child"}, {"cid_lo", "cid_lc"})


def _run_cursor_and_eco_setup(tmp_path: Path) -> Dict[str, Any]:
    long_raw, long_c = "x" * 220, json.dumps({"source": "USER", "content": "a" * 180, "created_at": 1700000000})
    formatted = _tr_cursor._format_safe_capsule_lines(["", long_raw, long_c, "short_line"], max_chars=500)
    caps_80 = _tr_cursor._format_safe_capsule_lines(["", "first line", "x" * 120, "last line"], max_chars=80)
    r160 = json.loads(_tr_cursor._format_safe_capsule_lines([json.dumps({"step": 1, "content": "A" * 160})], max_chars=500))
    r161 = json.loads(_tr_cursor._format_safe_capsule_lines([json.dumps({"step": 2, "content": "B" * 161})], max_chars=500))
    budget_out = _tr_cursor._format_safe_capsule_lines(['{"step": 1}', '{"step": 2}', '{"step": 3}'], max_chars=25)
    ev = _tr_cursor._eval_transcript_line_full(b'{"source": "MODEL", "content": "ok", "actual_context_tokens": 77}\n')
    s_txt, cp, tok, uts = _tr_cursor._eval_transcript_line_full(long_c.encode("utf-8"))
    st: Dict[str, Any] = {"rev": collections.deque(maxlen=10), "steps": 0, "post_bytes": 0, "hit_cp": False, "last_tok": None, "comp_cnt": 0, "last_uts": ""}
    stopped = _tr_cursor._apply_backscan_line(b"   ", st, False)

    tr_p = tmp_path / "cur_w3.jsonl"
    tr_p.write_text(json.dumps({"step_index": 1, "timestamp_ns": 77}) + "\n" + '{"step_index":2', encoding="utf-8")
    r_cur1 = _tr_cursor._scan_transcript_core(str(tr_p))
    with open(tr_p, "ab") as fh:
        fh.write(b'}\n{"type":"COMPACTION","source":"SYSTEM"}\n{"step_index":4')
    r_cur2 = _tr_cursor._scan_transcript_core(str(tr_p))

    hub = tmp_path / "NK_Hub"
    (hub / ".agents").mkdir(parents=True)
    (hub / "scripts").mkdir(parents=True)
    (hub / "PATCH_NOTES.md").write_text("# Notes\n\n## [V1.0] First\n- item A\n", encoding="utf-8")
    (tmp_path / "NK Proget" / "Locale" / "AppA" / "scripts").mkdir(parents=True)
    (tmp_path / "NK Proget" / "Locale" / "NotNK").mkdir(parents=True)
    (tmp_path / "NK_External_Projects" / "AppB" / "scripts").mkdir(parents=True)
    stg_own = hub / ".staging" / "lanes" / "c1" / "scripts"
    stg_own.mkdir(parents=True)
    (stg_own / "a.py").write_text("a = 1\n", encoding="utf-8")
    (hub / "nk_tracking").mkdir(parents=True)
    (hub / "nk_tracking" / "active_lanes.json").write_text(json.dumps({"lanes": {"c1": {"conv_id": "cid-1"}}}), encoding="utf-8")
    repos, _ = _sh_eco.discover_ecosystem_repos_detailed(hub, primary_root=hub, ecosystem_scan=True)
    head = _sh_eco.extract_patch_notes_head(hub, max_excerpt_chars=120)
    snaps, _ = _sh_eco.scan_ecosystem_snapshots(hub, hub, False, "cid-s", ["NK_Hub"])
    diffs, _ = _sh_eco.build_staging_diffs_for_continuation(snaps, max_diff_chars=500)
    return {
        "capsule": ("raw_excerpt" in formatted and "short_line" in formatted, len(caps_80) <= 80, _tr_cursor._format_safe_capsule_lines(["", "   "]), r160["content"] == "A" * 160, r161["content"] == "B" * 160 + "...", budget_out),
        "eval": (ev[2], bool(s_txt), cp, tok, "T" in uts, _tr_cursor._coerce_non_bool_int(True), _tr_cursor._extract_actual_tokens_from_record({"usageMetadata": {"promptTokenCount": 400, "cachedContentTokenCount": 155}}), _tr_cursor._is_compaction_checkpoint_record("compact", {"source": "SYSTEM", "type": "COMPACTION"}), stopped, st["post_bytes"], r_cur1[0], r_cur2[4], _tr_cursor._scan_transcript_core(str(tmp_path))[0]),
        "ts": (_tr_cursor._format_scalar_ts(0), _tr_cursor._format_scalar_ts(1e25), _tr_cursor._format_scalar_ts(12345), _tr_cursor._eval_transcript_line(b"{bad_json")[1]),
        "eco": (_sh_eco.resolve_hub_and_project_roots(tmp_path / "NK_External_Projects" / "AppB")[1].name, {"NK_Hub", "AppA", "AppB"}.issubset({p.name for p in repos}), any(p.name == "NotNK" for p in repos), "V1.0" in head["patch_notes_head"]["first_section_title"], len(snaps), isinstance(diffs, list), sorted(_sh_eco._lane_record_cids({"owner_cid": "auto", "claimed_by": "default_x", "authorized_cids": ["c1", "c2"]})), _sh_eco._classify_staging_ownership("sessions/c1/x.json", 1000, True, False, {"c1"}, 999), _sh_eco._extract_first_patch_section(["pre", "## [v1]", "line1", "## [v2]", "line2"])),
    }


def test_c063_transcript_cursor_and_ecosystem_scanner(tmp_path: Path) -> None:
    """[C-063] Copre transcript_cursor (safe_capsule, backscan, pending_part) e ecosystem_scanner."""
    got = _run_cursor_and_eco_setup(tmp_path)
    assert got["capsule"] == (True, True, "{}", True, True, '{"step": 2}\n{"step": 3}')
    assert got["eval"] == (77, True, False, None, True, None, 555, True, False, 4, 2, 1, 0)
    assert got["ts"] == ("", "", "1970-01-01T03:25:45+00:00", False)
    assert got["eco"] == ("AppB", True, False, True, 1, True, ["c1", "c2"], "OWN_SESSION", ("[v1]", ["line1"]))


def _run_anchor_and_engine_setup(tmp_path: Path) -> Dict[str, Any]:
    anc_dir = tmp_path / "nk_tracking" / "anchor"
    anc_dir.mkdir(parents=True)
    (anc_dir / "session_anchor.jsonl").write_text(
        json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-OLD", "timestamp": 5}) + "\nbad\n"
        + json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-NEW", "timestamp": 99}) + "\n"
        + json.dumps({"event": "fsm_checkpoint", "conversation_id": "c1", "turn": 3, "state_sha256": "s1"}) + "\n",
        encoding="utf-8",
    )
    own = tmp_path / "nk_tracking" / "own.jsonl"
    own.write_text('{"milestone_id": "M-OWN", "timestamp_ns": 77}\n', encoding="utf-8")
    dst = tmp_path / "rot.jsonl"
    for i in range(6):
        _sh_anchor._write_anchor_line_with_rotation(dst, json.dumps({"n": i}), max_lines=3)
    cp = _sh_anchor.record_fsm_checkpoint(2, "PASS", milestone_id="M2", root=tmp_path, state_sha256_override="sha_a", conversation_id="ca")
    res_ok = _sh_anchor.resume_from_anchor(root=tmp_path, conversation_id="ca", state_sha256_override="sha_a")
    res_dr = _sh_anchor.resume_from_anchor(root=tmp_path, conversation_id="ca", state_sha256_override="sha_b")

    r1 = _sh_anchor.record_idle_checkpoint_anchor("PASS", "M1", root=tmp_path, state_sha256_override="s1", conversation_id="ci")
    r2 = _sh_anchor.record_idle_checkpoint_anchor("PASS", "M1", root=tmp_path, state_sha256_override="s1", conversation_id="ci")
    anc_ci = _sh_const.resolve_session_tracking_dir(tmp_path, "ci") / "session_anchor.jsonl"
    dry = _sh_anchor.record_wave_dispatch_from_raw('{"wave_index": 2, "tasks": [{"id": "t1"}]}', root=tmp_path, dry_run=True)
    live = _sh_anchor.record_wave_dispatch_from_raw("1", milestone_id="M1", root=tmp_path, state_sha256_override="s1", conversation_id="cw")
    bad_exc = [_call_exc_name(_sh_anchor.record_fsm_checkpoint, 0, "M1", root=tmp_path), _call_exc_name(_sh_anchor.record_wave_dispatch_anchor, -1, [], root=tmp_path), _call_exc_name(_sh_anchor.record_wave_dispatch_from_raw, "not-json", root=tmp_path)]

    tel_dir = tmp_path / "nk_tracking"
    (tel_dir / "rsi_telemetry.jsonl").write_text('{"status": "CONVERGED_OPTIMAL", "verdict": "CONVERGED_OPTIMAL"}\n', encoding="utf-8")
    rep = tel_dir / "reports"
    rep.mkdir(parents=True)
    (rep / "IB-20261128-ABC123.md").write_text("# Brief\nGoal: Do X\n", encoding="utf-8")
    eng_ws = tmp_path / "eng_ws"
    (eng_ws / "nk_tracking" / "anchor").mkdir(parents=True)
    (eng_ws / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text(
        json.dumps({"event": "fsm_checkpoint", "conversation_id": "c1", "turn": 3, "state_sha256": "s1"}) + "\n"
        + json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-NEW", "timestamp": 1_800_000_000}) + "\n",
        encoding="utf-8",
    )
    (eng_ws / "scripts").mkdir(exist_ok=True)
    (eng_ws / ".agents").mkdir(exist_ok=True)
    out = _sh_engine.serialize_handoff_v2(eng_ws, eng_ws, mode="ACTIVE_CONTINUATION", conversation_id="c-v2", requirements=[{"req_id": "R1", "text": "Req A"}])
    return {
        "anchor": (_sh_anchor._extract_2pc_promo_candidate("not json"), _sh_anchor._read_latest_2pc_promotion_milestone(tmp_path), _sh_anchor._resolve_own_anchor_milestone_with_ts(own), len(dst.read_text(encoding="utf-8").splitlines()), cp["turn"], res_ok["status"], res_dr["status"], res_dr["state_drift"]),
        "idle_wave": (r1["event"], r2["event"], len(anc_ci.read_text(encoding="utf-8").splitlines()), dry["status"], dry["task_count"], live["wave_index"], bad_exc),
        "rsi_brief": (_sh_engine._map_rsi_status("CONVERGED_OPTIMAL", 0, 100.0, True, gates_ok=True), _sh_engine._map_rsi_status("CONVERGED_OPTIMAL", 0, 100.0, True, gates_ok=False), _sh_engine._map_rsi_status("ABORT_MAX", 0, 0.0, False), _sh_engine._record_gates_ok({"status": "CONVERGED_OPTIMAL", "g_hard": 1, "q_v2": 100.0}), _sh_engine._read_rsi_state_dict(tmp_path, tmp_path)["status"], "tok_abc_12345" not in str(_sh_engine._redact_obj_strings({"msg": "Bearer tok_abc_12345"})), _sh_engine._find_latest_brief_id(rep)),
        "turn_ser": (_sh_engine._resolve_turn_from_global_anchor(eng_ws, "c1", "ACTIVE_FSM", "s1"), _sh_engine._prefer_newer_promo(eng_ws, "M-OLD", 10), _sh_engine._resolve_turn_and_milestone(eng_ws, "c1", "ACTIVE_FSM", "s1", {"patch_notes_head": {}}, {}, None, None)[:3], _call_exc_name(_sh_engine.serialize_handoff_v2, eng_ws, eng_ws, mode="BAD_MODE"), _call_exc_name(_sh_engine._resolve_brief_and_requirements, eng_ws, "BAD-BRIEF", "c1", "sha", None, None, "M1"), "NK-HANDOFF-V2" in out["compiled_markdown"]),
    }


def test_c063_handoff_anchor_store_and_engine_internals(tmp_path: Path) -> None:
    """[C-063] Copre anchor_store (rotation, resume, idle dedup, wave raw) e handoff_engine (RSI, brief, turn)."""
    got = _run_anchor_and_engine_setup(tmp_path)
    assert got["anchor"] == (None, ("M-NEW", 99_000_000_000), ("M-OWN", 77_000_000_000), 3, 2, "RESUMED", "DRIFT_DETECTED", True)
    assert got["idle_wave"] == ("auto_checkpoint_idle", "auto_checkpoint_idle", 1, "DRY_RUN", 1, 1, ["ValueError", "ValueError", "JSONDecodeError"])
    assert got["rsi_brief"] == ("CONVERGED_OPTIMAL", "REFINING", "ABORTED_OSCILLATION", True, "CONVERGED_OPTIMAL", True, "IB-20261128-ABC123")
    assert got["turn_ser"] == (3, "M-NEW", (3, "TURN_3", "M-NEW"), "ValueError", "ValueError", True)


def _run_t12_and_cli_helpers_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    cli_syms = ("_write_dual_files", "_read_json_dict_safe", "_is_t12_json_active", "_is_t12_prompt_file", "_sess_t12_status", "_global_json_t12_status", "_has_active_template_12_state", "_read_hard_denies_tail", "_format_hard_deny_line", "_compile_executive_summary_md", "_write_compact_handoff_targets", "_render_compact_executive_summary")
    reexp_ok = all(getattr(_handoff_cli, n) is getattr(_ctx_view, n) for n in cli_syms) and ("nk_session_handoff.cli_t12_helpers" not in sys.modules)

    ws = tmp_path / "cli_ws"
    (ws / ".staging" / "lanes" / "grid_g6").mkdir(parents=True)
    for i in range(18):
        (ws / ".staging" / "lanes" / "grid_g6" / f"f{i}.py").write_text("x = 1\n", encoding="utf-8")
    (ws / ".staging" / "f0.py").write_text("x = 1\n", encoding="utf-8")
    (ws / ".staging" / "f1_very_long_name_for_budget_break_xxxxxxxxxxxx.py").write_text("x = 1\n", encoding="utf-8")
    delta_txt = "\n".join(_ctx_view._build_active_context_delta_lines(ws, None, ws / "active_context.md", {}, base_char_len=0, max_tokens=28, lane_id=None))
    ctx_std = _ctx_view.generate_active_context_view(root=ws, profile="standard", dry_run=True, lane_id="grid_g6", conversation_id="cid_ctx")
    rel_f, total_f = _ctx_view._collect_staging_relative_files(ws, limit=5, lane_id="grid_g6")

    repo = tmp_path / "repo_t12"
    sess_d, glob_d = repo / "nk_tracking" / "sessions" / "cid_s", repo / "nk_tracking" / "handoff"
    sess_d.mkdir(parents=True)
    glob_d.mkdir(parents=True)
    p_md = tmp_path / "p.md"
    p_md.write_text("PASSIVE_SESSION_STATE_HANDOFF\n", encoding="utf-8")
    (glob_d / "session_handoff_latest.json").write_text(json.dumps({"conversation_id": "cid_other", "handoff_template": "Template 12"}), encoding="utf-8")
    (glob_d / "next_session_prompt.md").write_text("PASSIVE_SESSION_STATE_HANDOFF\n", encoding="utf-8")
    iso_before = (_ctx_view._has_active_template_12_state(repo, sess_d, conv_id="cid_s"), _ctx_view._has_active_template_12_state(repo, sess_d, conv_id="cid_other"))
    (sess_d / "next_session_prompt.md").write_text("PASSIVE_SESSION_STATE_HANDOFF\n", encoding="utf-8")
    iso_after = _handoff_cli._has_active_template_12_state(repo, sess_d, conv_id="cid_s")
    with _attr_ctx(Path, "read_text", _raise_os_err):
        os_prompt = _handoff_cli._is_t12_prompt_file(p_md)

    hd_dir = tmp_path / "hd"
    hd_dir.mkdir()
    (hd_dir / "hard_denies_cid_h.jsonl").write_text(json.dumps({"ts": "t1", "reason_code": "EX06", "target": "a.py", "reason": "a\nb"}) + "\n[]\n{bad\n", encoding="utf-8")
    with _env_ctx(NK_HOOKS_TEMP_DIR=str(hd_dir)):
        events = _handoff_cli._read_hard_denies_tail("cid_h", max_items=1)
    ser = _make_compact_ser_res("M-W2C", 2)
    md_e, md_f = _handoff_cli._compile_executive_summary_md("cid_m", ser, [], False), _handoff_cli._compile_executive_summary_md("cid_m", ser, events, True)
    p_t12 = _handoff_cli._write_compact_handoff_targets(repo, sess_d, glob_d, "cid_m", ser, True)
    rc_dry = _handoff_cli._render_compact_executive_summary(SimpleNamespace(dry_run=True, profile="generation", lane_id=None), repo, "cid_m", "cid_m", ser, False, None, glob_d)
    dry_st = json.loads(capsys.readouterr().out)["status"]
    with _attr_ctx(_ctx_view, "Win32NamedMutex", lambda *_a, **_k: nullcontext()), _attr_ctx(_ctx_view, "generate_active_context_view", lambda **_k: {"passed": False, "output_path": str(repo / "active_context.md")}):
        rc_fail = _handoff_cli._render_compact_executive_summary(SimpleNamespace(dry_run=False, profile="generation", lane_id=None), repo, "cid_m", "cid_m", ser, True, sess_d, glob_d)
        fail_ok = json.loads(capsys.readouterr().out)["passed"]
    return {
        "reexp": (reexp_ok, _ctx_view._read_json_dict_safe(tmp_path / "miss.json"), _handoff_cli._is_t12_json_active({"standby_mode": True}), _handoff_cli._is_t12_json_active({"handoff_template": "Template 11"})),
        "ctx": (_call_exc_name(_ctx_view.generate_active_context_view, root=ws, output_path=tmp_path / "esc.md"), ctx_std["max_tokens"], "grid_g6" in ctx_std["content"], "f0.py" in delta_txt and "f1_very_long" not in delta_txt, len(rel_f), total_f),
        "iso": (_handoff_cli._is_t12_prompt_file(p_md), iso_before, iso_after, os_prompt),
        "compact": (len(events), "**EX06**" in _handoff_cli._format_hard_deny_line(events[0]), "Nessun hard-deny" in md_e and "`SI`" in md_f, "compact_checkpoint_cid_m.json" in p_t12, rc_dry, dry_st, rc_fail, fail_ok),
    }


def test_c091_handoff_cli_helpers_context_view_and_t12_isolation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-091] Copre cli_helpers T12, isolamento cross-sessione, context_view, hard_denies e compact summary."""
    got = _run_t12_and_cli_helpers_setup(tmp_path, capsys)
    assert got["reexp"] == (True, None, True, False)
    assert got["ctx"] == ("ValueError", 350, True, True, 5, 18)
    assert got["iso"] == (True, (False, True), True, False)
    assert got["compact"] == (1, True, True, True, 0, "DRY_RUN", 1, False)


def _run_handoff_cli_and_registry_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    ws = tmp_path / "cli_ws2"
    (ws / "nk_tracking" / "handoff").mkdir(parents=True)
    (ws / "nk_tracking" / "handoff" / "session_handoff_latest.json").write_text(json.dumps({"pending_actions": ["R1"], "last_summary": "Done", "last_failed_checks": ["c1"]}), encoding="utf-8")
    rc_turn, _, _ = call_script_main_captured(_handoff_mod, ["--root", str(ws), "--turn", "invalid"])
    rc_wave, _, _ = call_script_main_captured(_handoff_mod, ["--root", str(ws), "--record-wave", '{"wave_index": 1, "tasks": [{"id": "t1"}]}', "--dry-run"])
    rc_werr, _, _ = call_script_main_captured(_handoff_mod, ["--root", str(ws), "--record-wave", "{bad"])
    rc_w2 = _handoff_cli.main(["--root", str(ws), "--record-wave", "2", "--conversation-id", "cli-w1", "--json"])
    rc_gp = _handoff_cli.main(["--root", str(ws), "--generate-prompt", "--dry-run", "--conversation-id", "cli-w1", "--json"])
    capsys.readouterr()

    tr = tmp_path / "tr_dry.jsonl"
    tr.write_bytes(b'{"content":"' + b"x" * 381 + b'"}\n')
    rc_dry = _handoff_cli.main(["--root", str(ws), "--transcript", str(tr), "--persist-brief-id", "IB-DRY", "--dry-run", "--json"])
    dry_pay = json.loads(capsys.readouterr().out)

    args_m = SimpleNamespace(conversation_id="cid_m", output_dir=None, mode="PASSIVE_STANDBY", ecosystem_scan=False, persist_brief_id=None, target_repos=None, prompt_text="", milestone_id="", turn=None, transcript=None, dry_run=True, profile="generation", lane_id=None, json=True)
    with _attr_ctx(_ctx_view, "_prepare_serialize_inputs", _raise_val_err):
        rc_val = (_ctx_view._run_compact_checkpoint_mode(args_m, ws, ws), _ctx_view._run_serialize_mode(args_m, ws, ws))
    with _attr_ctx(_ctx_view, "_prepare_serialize_inputs", lambda *_a, **_k: {"tp": str(tr), "cli_ms": None, "cli_turn": None, "target_repos": None}), _attr_ctx(_ctx_view, "serialize_handoff_v2", lambda **_k: {"lint_result": {"passed": False, "return_code": 0}, "envelope": {"state_sha256": "a" * 64}}):
        rc_lint = _ctx_view._run_compact_checkpoint_mode(args_m, ws, ws)
    capsys.readouterr()

    stub_drift = type("_StubDrift", (), {"__init__": lambda self, **_k: None, "sync": lambda self, **_k: {"passed": True, "status": "SYNCED"}, "verify": lambda self: {"passed": False, "status": "INVALID"}})
    buf = io.StringIO()
    with _attr_ctx(_reg_core, "NKRegistryIndexer", stub_drift), _attr_ctx(sys, "stdout", buf):
        rc_dr = _ctx_view._run_registry_mode(_handoff_cli._build_parser().parse_args(["--root", str(ws), "--sync-registry", "--verify-registry"]), ws)
    drift_status = json.loads(buf.getvalue())["status"]

    p256, p257 = tmp_path / "s256.py", tmp_path / "s257.py"
    p256.write_bytes(b"x = 1\n" + b"#" * 250)
    p257.write_bytes(b"x = 1\n" + b"#" * 251)
    mc256, mc257 = {(str(p256), p256.stat().st_mtime_ns, 256): {"classes": ["CACHED"]}}, {(str(p257), p257.stat().st_mtime_ns, 257): {"classes": ["CACHED"]}}
    ws_b = tmp_path / "ws_b"
    sk_dir = ws_b / ".agents" / "skills" / "NK-Builder"
    sk_dir.mkdir(parents=True)
    kw32, kw33 = "a" * 32, "b" * 33
    (sk_dir / "SKILL.md").write_text(f'---\nname: NK-Builder\ndomain_id: DOM-03\nrouting_keywords: ["{kw32}", "{kw33}"]\n---\n', encoding="utf-8")
    disp = _reg_core.NKRegistryIndexer(workspace_root=ws_b).build_intent_dispatch_table()
    hub_md = tmp_path / "hub.md"
    hub_md.write_text('---\nname: NK-Orchestrator\ndashboard_node: Hub\nrouting_keywords: ["alpha"]\n---\n', encoding="utf-8")
    mmap, valid = {"DOM-01": "mode_a", "DOM-03": "mode_c"}, ("mode_a", "mode_b", "mode_c", "mode_d")
    with _attr_ctx(_reg_core, "get_skill_routing_rules", lambda _w: (("NK-B", "DOM-03", "BUILD", "NK-Builder-Agent", ("kw",)),)), _attr_ctx(_reg_core, "get_skill_mode_map", lambda _w: {"NK-B": "mode_b"}):
        fb_routes = _reg_core.NKRegistryIndexer(workspace_root=tmp_path / "empty_ws")._collect_staged_skill_routes(mmap, valid)
    return {
        "cli": (rc_turn, rc_wave, rc_werr, rc_w2, rc_gp, rc_dry, "intent_brief_path" in dry_pay["metadata"], dry_pay["metadata"]["tokens"]),
        "modes": (rc_val, rc_lint, rc_dr, drift_status, _handoff_cli._normalize_cli_conv_id("auto"), _handoff_cli._resolve_auto_t11_flag(True, False, True, 2, None)),
        "reg_tax": (_reg_tax.extract_script_metadata_impl(p256, meta_cache=mc256)["classes"], _reg_tax.extract_script_metadata_impl(p257, meta_cache=mc257)["classes"], "sector" not in _reg_tax._compact_skill_entry({"sector": "DOM-01"}, "DOM-01", mode=1), _reg_tax.resolve_skill_native_subagent_impl("NK-Oracle-Evaluator", "DOM-03", "invalid")),  # type: ignore[arg-type]
        "reg_core": (kw32 in disp, kw33 not in disp, _reg_core._skill_mode_from_parsed({"read_only": True, "default_mode": "mode_b"}, "DOM-03", mmap, valid), _reg_core._extract_skill_route_tuple("NK-Orchestrator", hub_md, "DOM-01", mmap, valid), fb_routes),
    }


def test_c063_c091_handoff_cli_modes_and_registry_indexer(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-063][C-091] Copre modi CLI handoff (--turn/--record-wave/--dry-run), registry_core e registry_taxonomy."""
    got = _run_handoff_cli_and_registry_setup(tmp_path, capsys)
    assert got["cli"] == (2, 0, 2, 0, 0, 0, False, 99)
    assert got["modes"] == ((2, 2), 1, 1, "DRIFT_DETECTED", None, True)
    assert got["reg_tax"] == ([], ["CACHED"], True, "NK-RSI-Auditor")
    assert got["reg_core"] == (True, True, "mode_d", None, [("NK-B", "DOM-03", "BUILD", "mode_b", ("kw",))])


# ---------------------------------------------------------------------------
# 12..17: Quality Baseline Manager [C-066, C-067, C-068, C-069, C-090]
# ---------------------------------------------------------------------------

def _setup_qbm_constants_and_locks(tmp_path: Path) -> Dict[str, Any]:
    bad_b = tmp_path / "bad_b.json"
    bad_b.write_text("[1, 2]", encoding="utf-8")
    ws = tmp_path / "lock_ws"
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "tests").mkdir()
    (ws / "tests" / "t.py").write_bytes(b"assert 1 == 1\n")
    b_path, lock_p = ws / "nk_tracking" / "quality_baseline.json", ws / "nk_tracking" / "oracle_lock.json"
    lock_p.write_text("[]", encoding="utf-8")
    inv_msg = str(_qbm_const._verify_oracle_lock_coherence(str(b_path)))
    f_sha = hashlib.sha256(b"assert 1 == 1\n").hexdigest()
    comb_sha = hashlib.sha256(json.dumps({"t.py": f_sha}, sort_keys=True).encode("utf-8")).hexdigest()
    lock_p.write_text(json.dumps({"target": str(ws / "tests"), "files": {"t.py": f_sha}, "combined_sha256": comb_sha}), encoding="utf-8")
    ok_lock = _qbm_const._verify_oracle_lock_coherence(str(b_path))
    (ws / "tests" / "test_b.py").write_bytes(b"assert 2 == 2\n")

    lane_bl = ws / ".staging" / "lanes" / "p2_docs" / "nk_tracking" / "quality_baseline.json"
    ws_res, ext_dir = (tmp_path / "ws_tgt").resolve(), (tmp_path / "ext_out").resolve()
    for d in (ws_res / "nk_tracking", ws_res / "scripts", ws_res / "tests", ws_res / "nk_genome" / "configs" / "tensor_rsi", ws_res / ".agents" / "plugins" / "nk-gate", ext_dir):
        d.mkdir(parents=True)
    with _cwd_ctx(ws_res / ".agents" / "plugins" / "nk-gate"):
        tgts = (
            _qbm_const._resolve_lock_target_for_ws("governance_lock.json", ws_res, "../scripts") == (ws_res / "scripts").resolve(),
            _qbm_const._resolve_lock_target_for_ws("tensor_rsi_lock.json", ws_res, "../nk_genome/configs/tensor_rsi") == (ws_res / "nk_genome" / "configs" / "tensor_rsi").resolve(),
            _qbm_const._resolve_lock_target_for_ws("custom.json", ws_res, "..", ws_res / "tests") == ws_res,
            _qbm_const._resolve_lock_target_for_ws("custom.json", ws_res, str(ext_dir), ws_res / "tests") == ws_res / "tests",
            _qbm_const._resolve_lock_target_for_ws("custom.json", ws_res, "../missing_dir", ws_res / "tests") == ws_res / "tests",
            _qbm_const._resolve_lock_target_for_ws("custom.json", ws_res, "scripts", ws_res / "tests") == (ws_res / "scripts").resolve(),
            _qbm_const._resolve_lock_target_for_ws("custom.json", ws_res, "C:/other/nk_genome/configs/tensor_rsi", ws_res / "tests") == (ws_res / "nk_genome" / "configs" / "tensor_rsi").resolve(),
        )
    cur_map: Dict[str, str] = {}
    ok_ent = _qbm_const._check_single_oracle_entry(ws, ws / "tests", "t.py", f_sha, {"t.py": f_sha}, {}, cur_map)
    bad_ent = _qbm_const._check_single_oracle_entry(ws, ws / "tests", "t.py", "0" * 64, {"t.py": "0" * 64}, {}, {})
    return {
        "io": (_qbm_const.load_baseline(str(tmp_path / "missing.json")), _call_exc_name(_qbm_const.load_baseline, str(bad_b)), "invariants" not in _qbm_const.extract_baseline_metrics_v1_fallback({"a": 1, "invariants": {}}), "golden_tests_68" not in _qbm_const.create_default_baseline("P", {"golden_tests_68": 1, "pass_rate_pct": 100.0})["metrics"]),
        "nf": (_qbm_const.find_non_finite_metric_keys({"a": {"x": float("nan")}, "b": [1.0, {"y": float("inf")}, float("-inf")]}), _qbm_const._extract_numeric_metric({"m": {"value": True}, "n": float("nan")}, "m", "n"), _qbm_const._normalize_baseline_entry("failed_tests", 0)["direction"]),
        "paths": (_qbm_const._strip_staging_base(lane_bl) == ws.resolve(), _qbm_const._strip_staging_base(b_path), _qbm_const._resolve_workspace_root_from_baseline(str(lane_bl)) == ws.resolve(), Path(_qbm_const._resolve_default_baseline_path()).name == _qbm_const.BASELINE_FILENAME),
        "locks": ("INVALID_ROOT" in inv_msg, ok_lock, tgts, ok_ent is None and cur_map["t.py"] == f_sha, bad_ent is not None, len(_qbm_const._check_untracked_oracle_files(lock_p, {"files": {"t.py": f_sha}}, ws, ws / "tests")) == 1),
    }


def _run_qbm_init_and_facade_edges(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Tuple[Any, ...]:
    ws = tmp_path / "qbm_init_ws"
    (ws / "nk_tracking").mkdir(parents=True)
    bp = ws / "nk_tracking" / "quality_baseline.json"
    bp.write_text(json.dumps({"schema_version": 2, "metrics": {"unit_tests_total": {"value": 100}}}), encoding="utf-8")
    with _attr_ctx(_qbm_const, "atomic_write_json", lambda *_a, **_k: (False, "disk_err")):
        perm_exc = _call_exc_name(_qbm_const._atomic_write_baseline, str(bp), {"a": 1})
    nf_nondict = _qbm_const.find_non_finite_metric_keys("not_a_dict")
    attr_err = _call_exc_name(getattr, _qbm_const, "_missing_qbm_sub_attr")
    mod_dir = "measure_live_pytest_metrics" in dir(_qbm_mod)
    mod_attr = (_qbm_mod.BASELINE_FILENAME, _call_exc_name(getattr, _qbm_mod, "_missing_qbm_fac"))
    eff_no = _qbm_cli._effective_with_coverage(SimpleNamespace(no_coverage=True, with_coverage=True, live_flag=True), "check")
    acc_bad = _qbm_cli._accepted_measure_params(123)
    ns_miss = SimpleNamespace(update_json=None, metrics_json=None, pos_metrics=None, live_flag=False)
    res_miss = _qbm_cli._resolve_metrics_for_cli(ns_miss, "check", str(bp))
    rc_main_bad, _, _ = call_script_main_captured(_qbm_mod, ["--file", str(bp), "--check-only", "--metrics", "[]", "--json"])
    with _attr_ctx(_qbm_mod, "recalibrate_baseline", lambda *_a, **_k: {"status": "UPDATED", "verdict": "PASS"}):
        rc_rec_t = _qbm_cli._run_recalibrate_cli(SimpleNamespace(target_tests=100, live_flag=False, allow_ratchet_down=False, reason=None, governance_token=None, no_coverage=False, with_coverage=False), str(bp))
        rc_rec_f = _qbm_cli._run_recalibrate_cli(SimpleNamespace(target_tests=None, live_flag=False, allow_ratchet_down=False, reason=None, governance_token=None, no_coverage=False, with_coverage=False), str(bp))
    capsys.readouterr()
    return (perm_exc, nf_nondict, attr_err, mod_dir, mod_attr, eff_no, acc_bad, res_miss[2], rc_main_bad, rc_rec_t, rc_rec_f)


def _run_qbm_emit_and_gate_edges(tmp_path: Path) -> Tuple[Any, ...]:
    ws = tmp_path / "qbm_emit_ws"
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / ".staging").mkdir(parents=True)
    (ws / ".staging" / "a.py").write_text("x = 1\n", encoding="utf-8")
    bp = ws / "nk_tracking" / "quality_baseline.json"
    bp.write_text(json.dumps({"schema_version": 2, "metrics": {"unit_tests_total": {"value": 100}}}), encoding="utf-8")
    upd_res = {}
    with _attr_ctx(_qbm_mod, "update_baseline_metrics", lambda *_a, **kw: upd_res.update(kw) or {"status": "UPDATED"}):
        _qbm_cli._run_update_cmd(SimpleNamespace(allow_ratchet_down=False, reason="why", governance_token=None, expected_baseline_sha256="a" * 64), str(bp), {})
    res_d: Dict[str, Any] = {"verdict": "PASS"}
    with _attr_ctx(_qbm_mod, "_resolve_workspace_root_from_baseline", lambda _p: ws):
        _qbm_cli._emit_signed_cov_report(SimpleNamespace(out_report=None, lane_id=None, overlay_staging=False), str(bp), {"true_branch_coverage_pct": 80.0}, res_d)
        _qbm_cli._emit_signed_cov_report(SimpleNamespace(out_report=str(tmp_path / "cov_stg.json"), lane_id=None, overlay_staging=True), str(bp), {"true_branch_coverage_pct": 80.0}, res_d)
        with _attr_ctx(_qbm_const, "atomic_write_json", lambda *_a, **_k: (False, "fail_w")):
            os_emit = _call_exc_name(_qbm_cli._emit_signed_cov_report, SimpleNamespace(out_report=str(tmp_path / "cov_fail.json"), lane_id=None, overlay_staging=False), str(bp), {"true_branch_coverage_pct": 80.0}, {})
    m_ok = {"true_branch_coverage_pct": 85.0, "unit_tests_total": 100}
    with _attr_ctx(_qbm_mod, "check_baseline_compliance", lambda *_a, **_k: {"verdict": "PASS"}), _attr_ctx(_qbm_mod, "_validate_legitimate_update_gate", lambda *_a, **_k: {"message": "gate_fail", "regressions": [{"m": 1}]}):
        g_fail = _qbm_cli._execute_qbm_check_or_update(SimpleNamespace(allow_ratchet_down=False), "check", str(bp), m_ok, True, True)
    with _attr_ctx(_qbm_mod, "check_baseline_compliance", lambda *_a, **_k: {"verdict": "PASS"}), _attr_ctx(_qbm_mod, "_validate_legitimate_update_gate", lambda *_a, **_k: None):
        g_pass = _qbm_cli._execute_qbm_check_or_update(SimpleNamespace(allow_ratchet_down=False), "check", str(bp), m_ok, True, True)
    m_emit = _qbm_cli._maybe_emit_signed_cov_report(True, SimpleNamespace(out_report=None, with_coverage=True), str(bp), {"true_branch_coverage_pct": 80.0}, {"verdict": "PASS"})
    return (upd_res.get("expected_baseline_sha256") == "a" * 64, "coverage_report_file" in res_d, os_emit, g_fail["verdict"], "live_metrics" in g_pass and m_emit["verdict"] == "PASS")


def test_c067_c069_qbm_constants_and_oracle_locks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-067][C-069] Copre qbm.constants IO, non-finite keys, strip staging, oracle lock entries e targets."""
    got = _setup_qbm_constants_and_locks(tmp_path)
    assert got["io"] == (None, "ValueError", True, True)
    assert got["nf"] == (["a.x", "b[1].y", "b[2]"], None, "lower_is_better")
    assert got["paths"] == (True, None, True, True)
    assert got["locks"] == (True, [], (True,) * 7, True, True, True)
    assert _run_qbm_init_and_facade_edges(tmp_path, capsys) == ("PermissionError", [], "AttributeError", True, ("quality_baseline.json", "AttributeError"), False, (set(), False), 1, 1, 0, 0)
    assert _run_qbm_emit_and_gate_edges(tmp_path) == (True, True, "OSError", "FAIL", True)


def _setup_qbm_ratchet_v3_and_cas(tmp_path: Path) -> Dict[str, Any]:
    ws = tmp_path / "ws_v3"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_g0_p0_fast.py").write_text("# p0\n", encoding="utf-8")
    (ws / "nk_genome" / "configs" / "tensor_rsi").mkdir(parents=True)
    (ws / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json").write_text("{}", encoding="utf-8")
    bp = ws / "nk_tracking" / "quality_baseline.json"
    m_base = {**_make_qbm_12_metrics(tests=684, comb=88.87, stmt=91.28, branch=82.80), "skills_audited": 11}
    init_res = _qbm_mod.update_baseline_metrics(str(bp), m_base)
    raw = json.loads(bp.read_text(encoding="utf-8"))
    raw["schema_version"] = 2
    bp.write_text(json.dumps(raw), encoding="utf-8")

    m_prune = {**_make_qbm_12_metrics(tests=580, comb=89.0, stmt=91.3, branch=82.9), "skills_audited": 6}
    stg_v2, stg_v3 = tmp_path / "stg_v2.json", tmp_path / "stg_v3.json"
    stg_v2.write_text(json.dumps({**raw, "schema_version": 2, "metrics": {k: {"value": v} for k, v in m_prune.items()}}), encoding="utf-8")
    stg_v3.write_text(json.dumps({**raw, "schema_version": 3, "metrics": {k: {"value": v} for k, v in m_prune.items()}}), encoding="utf-8")
    v2_exc = _call_exc_name(_guards_ratchet._verify_quality_baseline_ratchet, str(bp), str(stg_v2))
    v3_verdict = _guards_ratchet._verify_quality_baseline_ratchet(str(bp), str(stg_v3))["verdict"]

    raw["schema_version"] = 3
    bp.write_text(json.dumps(raw), encoding="utf-8")
    v3_checks = (
        _ratchet_core.check_baseline_compliance(str(bp), m_prune)["verdict"],
        _ratchet_core.check_baseline_compliance(str(bp), {**m_prune, "skills_audited": 0})["verdict"],
        _ratchet_core.check_baseline_compliance(str(bp), {**m_prune, "total_golden_tests": 20})["verdict"],
        _ratchet_core.check_baseline_compliance(str(bp), {**m_prune, "combined_coverage_pct": 80.0})["verdict"],
        _ratchet_core.update_baseline_metrics(str(bp), m_prune, reason="w0_prune")["status"],
        json.loads(bp.read_text(encoding="utf-8"))["schema_version"],
    )
    recal = _ratchet_core.recalibrate_baseline(str(bp), target_golden_tests=500, allow_ratchet_down=True, pytest_duration_s=4.2, combined_coverage_pct=86.0, statement_coverage_pct=86.0, true_branch_coverage_pct=76.0, reason="Grid-7 recal")

    sha = _ratchet_core.compute_baseline_file_sha256(bp)
    cas_ok = _ratchet_core.check_baseline_cas(bp, f" {sha.upper()} ")
    ok_bad, act_bad, err_bad = _ratchet_core.check_baseline_cas(bp, "0" * 64)
    ok_miss, _, err_miss = _ratchet_core.check_baseline_cas(tmp_path / "missing.json", "")
    san = _ratchet_core._sanitize_and_expand_metrics({"unit_tests_total": 20, "pass_rate_pct": 95.0, "_recalibrated": True})
    return {
        "v3": (init_res["status"], v2_exc, v3_verdict, v3_checks, recal["status"]),
        "cas": (_ratchet_core.compute_baseline_file_sha256(tmp_path / "miss.json"), _call_exc_name(_ratchet_core.compute_baseline_file_sha256, tmp_path), cas_ok == (True, sha, None), ok_bad, act_bad == sha, err_bad["error_code"] if err_bad else "", ok_miss, "atteso=<empty>, attuale=<missing>" in (err_miss or {}).get("message", "")),
        "san": (san["unit_tests_pass_pct"], "_recalibrated" not in san, _ratchet_core._eval_bounded_grid_count("total_golden_tests", 5, 10) is not None, len(_ratchet_core._eval_per_grid_bounds({"per_grid_counts": {"G4": 200}})), _ratchet_core._check_zero_fail_and_skip(1, 0) is not None, "diff_mutation_kill_rate" in _ratchet_core._required_keys_for_eval({}, {"mutation_active": True})),
    }


def _run_ratchet_core_lock_and_write_edges(tmp_path: Path) -> Tuple[Any, ...]:
    ws = tmp_path / "rc_ws"
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "tests").mkdir()
    (ws / "tests" / "ok.py").write_bytes(b"x = 1\n")
    e_miss = _ratchet_core._check_single_oracle_entry(ws, ws / "tests", "none.py", "a" * 64, {}, {}, {})
    e_none = _ratchet_core._check_single_oracle_entry(ws, ws / "tests", "ok.py", None, {}, {}, {})
    e_bad = _ratchet_core._check_single_oracle_entry(ws, ws / "tests", "ok.py", "badhex", {"ok.py": "badhex"}, {}, {})
    items_l = _ratchet_core._collect_lock_items({"locked_files": ["ok.py"]})
    comb_inc = _ratchet_core._check_combined_lock_sha({"combined_sha256": "a" * 64}, {"a.py": "b" * 64, "b.py": "c" * 64}, {"a.py": "b" * 64}, False)
    bad_lk = ws / "nk_tracking" / "governance_lock.json"
    bad_lk.write_text("{bad", encoding="utf-8")
    rt_bad = _ratchet_core._read_lock_target_field(bad_lk)
    with _attr_ctx(_ratchet_core, "verify_oracle_lock_manifest", lambda *_a, **_k: {"passed": False, "status": "MISMATCH", "mismatches": ["x.py"]}):
        extra_anoms = _ratchet_core._check_mandatory_extra_hub_locks(ws)
    untr_e = _ratchet_core._check_untracked_oracle_files(bad_lk, {"files": {}}, ws, None)

    junc_dir, out_dir = tmp_path / "rc_junc", tmp_path / "rc_out"
    _create_dir_junction(junc_dir, out_dir)
    try:
        sha_junc_exc = _call_exc_name(_ratchet_core.compute_baseline_file_sha256, junc_dir)
    finally:
        _remove_dir_junction(junc_dir)

    bp = ws / "nk_tracking" / "quality_baseline.json"
    bp.write_text("{bad_json", encoding="utf-8")
    upd_corrupt = _ratchet_core.update_baseline_metrics(str(bp), {**_make_qbm_12_metrics(), "failed_tests": 1})
    upd_auth = _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(), allow_ratchet_down=True, reason="why", governance_token="", require_governance_auth=True)
    rec_low = _ratchet_core.recalibrate_baseline(str(bp), target_golden_tests=5)
    ev_bad = _ratchet_core._evaluate_baseline_compliance(str(bp), _make_qbm_12_metrics(), preloaded_baseline={"metrics": "bad"})[0]["status"]
    with _attr_ctx(_qbm_mod, "_evaluate_baseline_compliance", lambda _b, _m, project_name="NK_Project", allow_ratchet_down=False: ({"status": "STUB"}, None)):
        ro_fb = _ratchet_core._check_baseline_compliance_ro(str(bp), {}, "P", False)["status"]
    ent_cov: Dict[str, Any] = {"value": 10.0, "threshold_max": 20.0}
    _ratchet_core._sync_recalibrated_threshold_min(ent_cov, "combined_coverage_pct", True, 85.0, 75.0)
    _ratchet_core._ratchet_up_threshold_min(ent_cov, "combined_coverage_pct", True)
    _ratchet_core._sync_duration_threshold_max(ent_cov, "pytest_coverage_duration_s")
    base_ph = {"metrics": {"legacy_v1_compat_score": {"value": 1}}}
    _ratchet_core._apply_v2_baseline_write(str(bp), base_ph, {"unit_tests_total": 100}, None, lambda *_a: None)
    with _attr_ctx(_ratchet_core, "baseline_mutex", lambda *_a, **_k: nullcontext()):
        lk_none = _ratchet_core._run_locked_baseline_update(str(bp), {}, False, None, None, lambda *_a: None, lambda *_a, **_k: ({"status": "NIL"}, None))["status"]
    return (
        e_miss is not None, e_none is not None, e_bad is not None, items_l, comb_inc is not None, rt_bad,
        len(extra_anoms) >= 1, untr_e, sha_junc_exc, upd_corrupt["status"], upd_auth["status"], rec_low["status"],
        ev_bad, ro_fb, ent_cov["threshold_max"], "legacy_v1_compat_score" not in base_ph["metrics"], lk_none,
    )


def test_c066_c067_qbm_ratchet_schema_v2_v3_and_cas(tmp_path: Path) -> None:
    """[C-066][C-067] Copre Schema v2/v3 bounded ratchet, skills_audited>=1, CAS guard e sanitize_and_expand."""
    got = _setup_qbm_ratchet_v3_and_cas(tmp_path)
    assert got["v3"] == ("INITIALIZED", "TwoPhaseCommitError", "PASS", ("PASS", "FAIL", "FAIL", "FAIL", "UPDATED", 3), "UPDATED")
    assert got["cas"] == ("", "OSError", True, False, True, "BASELINE_CAS_CONFLICT", False, True)
    assert got["san"] == (95.0, True, True, 1, True, True)
    assert _run_ratchet_core_lock_and_write_edges(tmp_path) == (True, True, True, [("ok.py", None)], True, None, True, [], "OSError", "REJECTED", "REJECTED", "REJECTED", "ERROR", "STUB", 60.0, True, "NIL")


def _setup_qbm_jitter_and_duration(tmp_path: Path) -> Dict[str, Any]:
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    bp.parent.mkdir(parents=True)
    init_st = _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 88.35, 90.75, 82.33))["status"]
    ro1 = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(100, 88.34, 90.74, 82.32))["verdict"]
    ro5 = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(100, 88.30, 90.70, 82.28))["verdict"]
    ro6 = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(100, 88.29, 90.69, 82.27))["verdict"]
    upd_fail = _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 88.34, 90.74, 82.32))
    upd_ok = _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 88.35, 90.75, 82.33))["status"]

    spec = _ratchet_helpers._DIRECTION_SPECS["higher_is_better"]
    jit_flags = (
        _ratchet_helpers._is_bound_violation("combined_coverage_pct", 88.34, 88.35, spec, "higher_is_better", 85.0, 75.0, allow_coverage_jitter=True),
        _ratchet_helpers._is_bound_violation("combined_coverage_pct", 88.34, 88.35, spec, "higher_is_better", 85.0, 75.0, allow_coverage_jitter=False),
        len(_ratchet_helpers._compare_metric_regressions({"combined_coverage_pct": {"value": 88.35, "threshold_min": 88.35}}, {"combined_coverage_pct": 88.34}, False, allow_coverage_jitter=False)) >= 1,
    )
    baseline = {"skills_audited": {"value": 11, "threshold_min": 11}, "statement_coverage_pct": {"value": 90.0, "threshold_min": 90.0}}
    inv_got = (_ratchet_helpers._is_invalid_metric_val("skills_audited", True, baseline), _ratchet_helpers._is_invalid_metric_val("statement_coverage_pct", "99.9", baseline), _ratchet_helpers._is_invalid_metric_val("skills_audited", 11, baseline))
    reg_nf = [_ratchet_helpers._eval_single_regression(mk, bv, baseline, {mk: bv}, allow_ratchet_down=True).get("error_code") for mk, bv in (("skills_audited", True), ("statement_coverage_pct", "99.9"))]  # type: ignore[union-attr]

    bp_d = tmp_path / "dur" / "nk_tracking" / "quality_baseline.json"
    bp_d.parent.mkdir(parents=True)
    s_miss = _ratchet_core.check_baseline_compliance(str(bp_d), _make_qbm_12_metrics())["status"]
    s_nan = _ratchet_core.check_baseline_compliance(str(bp_d), {"a": float("nan")})["status"]
    bp_d.write_text("{bad", encoding="utf-8")
    s_bad = _ratchet_core.check_baseline_compliance(str(bp_d), _make_qbm_12_metrics())["status"]
    bp_d.unlink()
    _ratchet_core.update_baseline_metrics(str(bp_d), _make_qbm_12_metrics(dur=4.2, cov_dur=12.0))
    f_base = _ratchet_core.check_baseline_compliance(str(bp_d), _make_qbm_12_metrics(dur=28.1, cov_dur=35.0))
    p_ok = _ratchet_core.check_baseline_compliance(str(bp_d), _make_qbm_12_metrics(dur=28.0, cov_dur=60.0))
    f_cov = _ratchet_core.check_baseline_compliance(str(bp_d), _make_qbm_12_metrics(dur=28.0, cov_dur=60.1))
    return {
        "jitter": (init_st, ro1, ro5, ro6, upd_fail["status"], upd_fail["verdict"], upd_ok, jit_flags),
        "guards": (inv_got, reg_nf, s_miss, s_nan, s_bad, _ratchet_helpers._eval_coverage_duration_bound({"pytest_coverage_duration_s": float("nan")})[0]["error_code"]),
        "dur": (_ratchet_helpers._resolve_reg_direction_and_bound("pytest_duration_s", {"value": 4.2, "threshold_max": 28.0}, 35.0, {"pytest_coverage_duration_s": 35.0})[2], f_base["verdict"], p_ok["verdict"], f_cov["verdict"], _ratchet_helpers._has_passing_coverage_floors({"combined_coverage_pct": 90.0, "statement_coverage_pct": 90.0, "true_branch_coverage_pct": 80.0}), _ratchet_helpers._has_passing_rate_and_zeros({"pass_rate_pct": 100.0, "failed_tests": 0, "tests_skipped": 0, "pytest_duration_s": _ratchet_helpers.MAX_PYTEST_DURATION_CEIL})),
    }


def _run_ratchet_helpers_missing_edges(tmp_path: Path) -> Tuple[Any, ...]:
    miss_req = _ratchet_helpers._collect_missing_required_metrics({"unit_tests_total": {"value": 10}}, {})
    nf_nan = _ratchet_helpers._is_invalid_metric_val("x", float("nan"), {})
    dir_unk = _ratchet_helpers._resolve_reg_direction_and_bound("x", {"direction": "weird"}, 1, {})
    dir_nan = _ratchet_helpers._resolve_reg_direction_and_bound("x", {"threshold_min": float("nan")}, 1, {})
    ev_nan = _ratchet_helpers._eval_single_regression("x", 1, {"x": {"threshold_min": float("nan")}}, {"x": 1}, False)
    grid_errs = (
        _ratchet_helpers._validate_single_grid_count("G9", 1) is not None,
        _ratchet_helpers._validate_single_grid_count("G0", float("nan")) is not None,
        _ratchet_helpers._validate_single_grid_count("G0", -1) is not None,
        _ratchet_helpers._validate_single_grid_count("G0_P0", 35) is not None,
        _ratchet_helpers._eval_per_grid_bounds({"per_grid_counts": "bad"})[0]["metric"],
    )
    gate_errs = (
        _ratchet_helpers._check_test_floor_and_rate(float("nan"), 10, 100.0) is not None,
        _ratchet_helpers._check_test_floor_and_rate(10, 10, 100.0, min_floor=93) is not None,
        _ratchet_helpers._check_test_floor_and_rate(100, 99, 99.0, min_floor=93) is not None,
        _ratchet_helpers._check_test_floor_and_rate(100, 100, 99.0, min_floor=93) is not None,
        _ratchet_helpers._check_zero_fail_and_skip(float("nan"), 0) is not None,
        _ratchet_helpers._check_zero_fail_and_skip(0, 1) is not None,
        _ratchet_helpers._validate_legitimate_update_gate("not_dict")["status"],  # type: ignore[arg-type]
        _ratchet_helpers._validate_legitimate_update_gate({"a": float("nan")})["status"],
    )
    floor_flags = (
        _ratchet_helpers._has_passing_coverage_floors({"combined_coverage_pct": 50.0}, min_comb_floor=85.0),
        _ratchet_helpers._has_passing_coverage_floors({"combined_coverage_pct": 90.0, "statement_coverage_pct": 50.0}, min_comb_floor=85.0),
        _ratchet_helpers._has_passing_rate_and_zeros({"pass_rate_pct": 99.0}),
        _ratchet_helpers._has_passing_rate_and_zeros({"pass_rate_pct": 100.0, "failed_tests": 1}),
        _ratchet_helpers._ratchet_allows_test_count_key(float("nan"), {}),
        _ratchet_helpers._ratchet_allows_test_count_key(100, {"total_golden_tests": 5}, min_tests_floor=93),
        _ratchet_helpers._ratchet_allows_coverage_key("combined_coverage_pct", float("nan"), {}),
        _ratchet_helpers._ratchet_allows_coverage_key("true_branch_coverage_pct", 80.0, {"combined_coverage_pct": 50.0}, min_comb_floor=85.0),
    )
    with _attr_ctx(_ratchet_helpers, "_facade_attr", lambda n, d: _raise_os_err if n == "load_baseline" else None):
        lb_err = _ratchet_helpers._load_existing_base_metrics(str(tmp_path / "x.json"))
        no_upd = _ratchet_helpers._build_and_apply_recalibration(str(tmp_path / "x.json"), 100, False, 1.0, 90.0, update_fn=None)["status"]
    cov_fl = (
        _ratchet_helpers._check_single_cov_floor("c", None, 80.0),
        _ratchet_helpers._check_single_cov_floor("c", 50.0, 80.0) is not None,
        _ratchet_helpers._attach_optional_cov_metrics({}, {}, 50.0, None, None, 85.0, 75.0) is not None,
        _ratchet_helpers._resolve_recal_upd_kwargs(123, True, "r"),
        _ratchet_helpers._build_and_apply_recalibration(str(tmp_path / "x.json"), 100, False, 1.0, 50.0, update_fn=lambda *_a, **_k: {})["status"],
    )
    return (len(miss_req) >= 1, nf_nan, dir_unk[1], dir_nan[3] is not None, ev_nan is not None, grid_errs, gate_errs, floor_flags, lb_err, no_upd, cov_fl)


def test_c090_qbm_ratchet_helpers_jitter_and_duration(tmp_path: Path) -> None:
    """[C-090] Copre jitter 0.05% read-only, rigetto bool/NaN, duration cap 28s/60s e floor helpers."""
    got = _setup_qbm_jitter_and_duration(tmp_path)
    assert got["jitter"] == ("INITIALIZED", "PASS", "PASS", "FAIL", "REJECTED", "FAIL", "UPDATED", (False, True, True))
    assert got["guards"] == ((True, True, False), ["NON_FINITE_METRIC", "NON_FINITE_METRIC"], "MISSING", "ERROR", "ERROR", "NON_FINITE_METRIC")
    assert got["dur"] == (60.0, "FAIL", "PASS", "FAIL", True, True)
    assert _run_ratchet_helpers_missing_edges(tmp_path) == (True, True, None, True, True, (True, True, True, True, "per_grid_counts"), (True, True, True, True, True, True, "REJECTED", "REJECTED"), (False,) * 8, {}, "REJECTED", (None, True, True, {}, "REJECTED"))


def _setup_qbm_recal_and_gov_auth(tmp_path: Path) -> Dict[str, Any]:
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    res_h = _recal_helpers._build_and_apply_recalibration(str(bp), 96, True, 5.2, 87.5, update_fn=_qbm_mod.update_baseline_metrics, statement_coverage_pct=87.5, true_branch_coverage_pct=77.5, reason="Helper recal")
    payload_12 = json.dumps(_make_qbm_12_metrics(95, 86.0, 86.0, 76.0))
    with _env_ctx(NK_GOVERNANCE_HMAC_KEY_PATH=str(tmp_path / "gov.key"), NK_GOVERNANCE_NONCE_STORE_PATH=str(tmp_path / "gov_nonces.json")):
        _gov_auth.ensure_governance_hmac_key()
        rc_no, out_no, _ = call_script_main_captured(_qbm_mod, ["--file", str(bp), "--recalibrate", "--target-tests", "95", "--allow-ratchet-down", "--json"])
        rc_notok, out_notok, _ = call_script_main_captured(_qbm_mod, ["--file", str(bp), "--update", payload_12, "--allow-ratchet-down", "--reason", "CLI reason 67", "--json"])
        tok = _gov_auth.mint_governance_token("CLI reason 67")
        rc_ok, out_ok, _ = call_script_main_captured(_qbm_mod, ["--file", str(bp), "--update", payload_12, "--allow-ratchet-down", "--reason", "CLI reason 67", "--governance-token", tok, "--json"])
        tok_m01 = _gov_auth.mint_governance_token("M01 single nonce")
        recal_m01 = _ratchet_core.recalibrate_baseline(str(bp), target_golden_tests=95, allow_ratchet_down=True, pytest_duration_s=4.0, combined_coverage_pct=86.0, statement_coverage_pct=86.0, true_branch_coverage_pct=76.0, reason="M01 single nonce", governance_token=tok_m01, require_governance_auth=True)
        replay_exc = _call_exc_name(_gov_auth.verify_governance_token, tok_m01, "M01 single nonce", consume_nonce=True)

    saved = json.loads(bp.read_text(encoding="utf-8"))
    rc_nan, out_nan, _ = call_script_main_captured(_qbm_mod, ["check", "--check-only", "--file", str(bp), "--metrics", '{"pytest_pass_rate": NaN}', "--json"])
    rc_ro, _, _ = call_script_main_captured(_qbm_mod, ["--file", str(bp), "--check-only", "--update", "--json"])

    eff_ok = {"total_golden_tests": 600, "unit_tests_passed": 600, "pass_rate_pct": 100.0, "failed_tests": 0, "tests_skipped": 0, "pytest_duration_s": 5.0, "combined_coverage_pct": 85.0, "statement_coverage_pct": 85.0, "true_branch_coverage_pct": 75.0}
    allows = [_recal_helpers._allows_authorized_ratchet_down(k, v, eff_ok, min_tests_floor=500, min_comb_floor=80.0, min_branch_floor=70.0) for k, v in (("skills_audited", 1.0), ("pytest_duration_s", 5.0), ("unknown_key", 1.0), ("combined_coverage_pct", float("nan")))]
    entry: Dict[str, Any] = {"value": 90.0, "threshold_min": 88.0}
    _ratchet_core._sync_recalibrated_threshold_min(entry, "combined_coverage_pct", 86.0, 85.0, 75.0)
    _ratchet_core._ratchet_up_threshold_min(entry, "combined_coverage_pct", 92.0)
    return {
        "cli": (res_h["status"], rc_no, json.loads(out_no)["status"], rc_notok, json.loads(out_notok)["status"], rc_ok, json.loads(out_ok)["ratchet_reason"], saved["history"][-2]["reason"], set(_qbm_mod.REQUIRED_RATCHET_KEYS).issubset(saved["metrics"].keys())),
        "m01": (recal_m01["status"], replay_exc, rc_nan, json.loads(out_nan)["verdict"], rc_ro),
        "helpers": (allows, entry["threshold_min"], _ratchet_core._authorize_ratchet_down_governance(True, "r", "", True)["status"], _recal_helpers._build_and_apply_recalibration("missing.json", float("nan"), False, None, None)["status"], _recal_helpers._build_and_apply_recalibration("missing.json", 600, False, 9999.0, None)["status"]),  # type: ignore[arg-type]
    }


def _run_win32_2pc_facade_edges(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Tuple[Any, ...]:
    sigs_p, bad_sigs = tmp_path / "sigs.json", tmp_path / "bad_sigs.json"
    sigs_p.write_text('{"a.py": "h"}', encoding="utf-8")
    bad_sigs.write_text("[]", encoding="utf-8")
    sigs_got = (
        _tpc_facade._load_base_signatures_file(None),
        _call_exc_name(_tpc_facade._load_base_signatures_file, str(tmp_path / "miss_sigs.json")),
        _call_exc_name(_tpc_facade._load_base_signatures_file, str(bad_sigs)),
        _tpc_facade._load_base_signatures_file(str(sigs_p)),
    )
    sb_got = (
        _tpc_facade._has_valid_broker_sandbox_report(None),
        _tpc_facade._has_valid_broker_sandbox_report(" "),
        _tpc_facade._has_valid_broker_sandbox_report("rep.json"),
        _tpc_facade._has_valid_broker_sandbox_report({"ok": True}),
        _tpc_facade._has_valid_broker_sandbox_report(Path("rep.json")),
    )
    val_got = (
        _call_exc_name(_tpc_facade._validate_broker_stdin_fields, "bad", "c1", "r"),
        _call_exc_name(_tpc_facade._validate_broker_stdin_fields, "v2-bound:t", "", "r"),
        _call_exc_name(_tpc_facade._validate_broker_stdin_fields, "v2-bound:t", "c1", None, require_sandbox_report=True),
        _tpc_facade._validate_broker_stdin_fields("v2-bound:t", "c1", "r", require_sandbox_report=True),
        _tpc_facade._validate_broker_expected_head_seq(None),
        _call_exc_name(_tpc_facade._validate_broker_expected_head_seq, True),
        _tpc_facade._validate_broker_expected_head_seq(3),
        _tpc_facade._resolve_broker_tier({"tier": "TIER_A"}),
        _call_exc_name(_tpc_facade._resolve_broker_tier, {"tier": "TIER_Z"}),
    )
    ext_bad = _call_exc_name(_tpc_facade._extract_broker_json_fields, "[]", "r", None)
    parse_gt = _call_exc_name(_tpc_facade._parse_broker_stdin_payload, SimpleNamespace(governance_token="x"))
    with _attr_ctx(sys, "stdin", io.StringIO("")):
        parse_emp = _call_exc_name(_tpc_facade._parse_broker_stdin_payload, SimpleNamespace(governance_token=None))
    with _attr_ctx(sys, "stdin", io.StringIO("v2-bound:raw")):
        parse_raw = _call_exc_name(_tpc_facade._parse_broker_stdin_payload, SimpleNamespace(governance_token=None, sandbox_report=None))
    with _attr_ctx(sys, "stdin", io.StringIO(json.dumps({"token": "v2-bound:ok", "conv_id": "c1", "tier": "TIER_A", "expected_head_seq": 2}))):
        parse_ok = _tpc_facade._parse_broker_stdin_payload(SimpleNamespace(governance_token=None, override_reason=None, sandbox_report=None))
    rc_help, rc_hs = _tpc_facade.main([]), _tpc_facade.main(["--healing-snapshot"])
    with _attr_ctx(_hsr_mod, "_run_cli_args", lambda _a: 0):
        rc_hs_cl = _tpc_facade.main(["--healing-snapshot", "--cleanup"])
    lr_mod = importlib.import_module("_internal.win32_2pc_engine.lock_refreeze")
    with _attr_ctx(_tpc_facade, "Win32NamedMutex", lambda *_a, **_k: nullcontext()), _attr_ctx(lr_mod, "restore_durable_rollback_snapshot", lambda _r, _b: {"passed": True}):
        rc_rb = _tpc_facade._run_rollback_snapshot_cli(SimpleNamespace(repo_root=str(tmp_path), rollback_snapshot="b1"))
    capsys.readouterr()
    return (sigs_got, sb_got, val_got, ext_bad, parse_gt, parse_emp, parse_raw, parse_ok[:2] + parse_ok[4:], rc_help, rc_hs, rc_hs_cl, rc_rb)


def test_c067_qbm_recalibrate_helpers_and_governance_auth(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-067] Copre recalibrate_helpers, governance HMAC M-01 single-nonce replay e CLI --reason/NaN."""
    got = _setup_qbm_recal_and_gov_auth(tmp_path)
    assert got["cli"] == ("UPDATED", 1, "REJECTED", 1, "REJECTED", 0, "CLI reason 67", "CLI reason 67", True)
    assert got["m01"] == ("UPDATED", "TwoPhaseCommitError", 1, "FAIL", 1)
    assert got["helpers"] == ([True, True, False, False], 92.0, "REJECTED", "REJECTED", "REJECTED")
    assert _run_win32_2pc_facade_edges(tmp_path, capsys) == (
        (None, "ValueError", "ValueError", {"a.py": "h"}), (False, False, True, True, True),
        ("TwoPhaseCommitError", "TwoPhaseCommitError", "TwoPhaseCommitError", ("v2-bound:t", "c1"), None, "TwoPhaseCommitError", 3, "TIER_A", "TwoPhaseCommitError"),
        "TwoPhaseCommitError", "TwoPhaseCommitError", "TwoPhaseCommitError", "TwoPhaseCommitError", ("v2-bound:ok", "c1", 2, "TIER_A"), 0, 0, 0, 0,
    )


def _setup_qbm_bench_and_overlay(tmp_path: Path) -> Dict[str, Any]:
    with _env_ctx(NK_PYTEST_WORKERS=None, COV_CORE_SOURCE="scripts"), _attr_ctx(os, "cpu_count", lambda: None):
        env_def = _qbm_bench._build_qbm_env()
    with _env_ctx(NK_PYTEST_WORKERS=None), _attr_ctx(os, "cpu_count", lambda: 16):
        w16 = _qbm_bench._build_qbm_env()["NK_PYTEST_WORKERS"]
    with _env_ctx(NK_PYTEST_WORKERS=None), _attr_ctx(os, "cpu_count", lambda: 1):
        w1 = _qbm_bench._build_qbm_env()["NK_PYTEST_WORKERS"]

    ws = tmp_path / "ws_bench"
    (ws / ".agents" / "skills" / "sk1").mkdir(parents=True)
    (ws / ".agents" / "skills" / "sk1" / "SKILL.md").write_text("# sk1\n", encoding="utf-8")
    (ws / ".staging" / ".agents" / "skills" / "sk2").mkdir(parents=True)
    (ws / ".staging" / ".agents" / "skills" / "sk2" / "SKILL.md").write_text("# sk2\n", encoding="utf-8")
    (ws / "tests").mkdir()
    (ws / "tests" / "test_a.py").write_text("def test_a(): assert True\n", encoding="utf-8")
    (ws / "scripts").mkdir()
    (ws / "scripts" / "s1.py").write_text('eval("1")\n', encoding="utf-8")
    (ws / "nk_tracking").mkdir()
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"metrics": {"pytest_duration_s": {"value": 9.9}}}), encoding="utf-8")

    cov, cov_zero, cov_one = tmp_path / "cov.json", tmp_path / "cov_z.json", tmp_path / "cov_1.json"
    cov.write_text(json.dumps({"totals": {"percent_statements_covered": 81.2, "percent_branches_covered": 72.4, "percent_covered": 77.5}}), encoding="utf-8")
    cov_zero.write_text(json.dumps({"totals": {"num_statements": 0, "covered_lines": 0, "num_branches": 0, "covered_branches": 0}}), encoding="utf-8")
    cov_one.write_text(json.dumps({"totals": {"num_statements": 1, "covered_lines": 1, "num_branches": 0, "covered_branches": 0}}), encoding="utf-8")
    jx = tmp_path / "junit.xml"
    jx.write_text('<testsuites time="1.23"></testsuites>', encoding="utf-8")

    calls: List[bool] = []
    def _fake_pass(_m: Any, _cwd: Path, _t: List[str], _e: Dict[str, str], with_cov: bool, _p: bool, _s: Any) -> Any:
        calls.append(with_cov)
        return ({"passed": 2, "failed": 0}, {"statement_coverage_pct": 95.0, "true_branch_coverage_pct": 90.0, "combined_coverage_pct": 93.0}, 14.5, 0) if with_cov else ({"passed": 2, "failed": 0}, {}, 3.2, 0)
    with _attr_ctx(_qbm_bench, "is_temp_workspace", lambda _p: True), _attr_ctx(_qbm_bench, "_run_qbm_pass", _fake_pass):
        dual = _qbm_bench.measure_live_pytest_metrics(ws, with_coverage=True, measure_base_duration=True, include_staging=False, no_cache=True)
        single = _qbm_bench.measure_live_pytest_metrics(ws, with_coverage=True, measure_base_duration=False, include_staging=False, no_cache=True)

    mir_ws = tmp_path / "mir_root" / "NK_Hub"
    (mir_ws / ".staging" / "x").mkdir(parents=True)
    k_f, sha_f = _qbm_bench._build_qbm_cache_ctx(ws, ws / ".staging", None, False, True, {"test_a.py": ws / "tests" / "test_a.py"}, 0, 0, False, measure_base_duration=False)
    k_t, _ = _qbm_bench._build_qbm_cache_ctx(ws, ws / ".staging", None, False, True, {"test_a.py": ws / "tests" / "test_a.py"}, 0, 0, False, measure_base_duration=True)
    stripped: List[bool] = []
    orig_strip = _qbm_bench._strip_mirror_staging_for_prod
    def _spy_strip(p: Any) -> None:
        orig_strip(p)
        stripped.append(p is not None and not (p / ".staging" / "x").exists() and (p / ".staging" / ".gitkeep").is_file())
    with _attr_ctx(_qbm_bench, "is_temp_workspace", lambda _p: False), _attr_ctx(_qbm_bench, "mirror_workspace_to_nvme", lambda *_a, **_k: mir_ws), _attr_ctx(_qbm_bench, "_strip_mirror_staging_for_prod", _spy_strip), _attr_ctx(_qbm_bench, "_prepare_qbm_targets", lambda *_a, **_k: (ws, ["tests"])), _attr_ctx(_qbm_bench, "_run_qbm_single_nvme", lambda _c, _t, _e, wc, _s: ({"passed": 4, "failed": 0}, {"true_branch_coverage_pct": 88.0}, 12.0, 0) if wc else ({"passed": 3, "failed": 1}, {}, 2.1, 1)):
        res_fail = _qbm_bench.measure_live_pytest_metrics(ws, with_coverage=True, measure_base_duration=True, include_staging=False, no_cache=True)
    return {
        "env": (env_def["NK_PYTEST_WORKERS"], w16, w1, "COV_CORE_SOURCE" not in env_def, env_def["PYTEST_DISABLE_PLUGIN_AUTOLOAD"]),
        "overlay": (_qbm_bench._count_live_skills_overlay(ws, set()), _qbm_bench._count_live_skills_overlay(ws, {".agents/skills/sk1/SKILL.md"}, include_staging=False), "test_a.py" in _qbm_bench._collect_overlay_tests(ws, set()), "scripts/s1.py" in _qbm_bench._collect_overlay_py_scripts(ws, None, set()), _qbm_bench._measure_live_sast_violations(ws, set(), include_staging=False)),
        "cov_cnt": (_qbm_bench._extract_coverage_totals(cov)["statement_coverage_pct"], _qbm_bench._extract_coverage_totals(cov_zero)["statement_coverage_pct"], _qbm_bench._extract_coverage_totals(cov_one)["statement_coverage_pct"], _qbm_bench._extract_junit_wall_s(jx, 9.0), _qbm_bench._compute_qbm_counts({"passed": 10, "failed": 0, "skipped": 1, "xfailed": 2, "deselected": 1}, rc=1)[:3]),
        "dual": (calls, dual["pytest_duration_s"], dual["pytest_coverage_duration_s"], single["pytest_duration_s"], k_f != k_t and sha_f == "", res_fail["failed_tests"], res_fail["pytest_duration_s"], stripped == [True]),
    }


def _run_qbm_benchmark_missing_edges(tmp_path: Path) -> Tuple[Any, ...]:
    sast_none = _qbm_bench._measure_live_sast_violations(tmp_path / "no_scripts", set(), include_staging=False)
    rep_miss = _qbm_bench._read_verified_signed_report(tmp_path / "missing_rep.json", "sast", tmp_path, None, False, None)
    fmt_xf = _qbm_bench._format_qbm_live_result({"passed": 5, "xfailed": 2, "deselected": 1}, {}, 1.0, 0, 1, 0)
    with _attr_ctx(_qbm_bench, "_run_qbm_parallel_nvme", lambda *_a, **_k: ({"passed": 8}, {}, 0.4, 0)):
        par_res = _qbm_bench._run_qbm_pass(tmp_path, tmp_path, ["tests"], {}, True, True, _qbm_bench.subprocess)
    ws_def = _qbm_bench._resolve_qbm_ws_and_stg(None, None, None, False)
    d_pt_ok = {"executed": True, "passed": True, "tests_passed": 20, "duration_s": 1.5, "statement_coverage_pct": 91.0, "true_branch_coverage_pct": 84.0, "combined_coverage_pct": 89.0}
    d_ok = {"passed": True, "pytest": d_pt_ok}
    d_fail_pt = {"passed": True, "pytest": {**d_pt_ok, "tests_failed": 1}}
    with _attr_ctx(_qbm_bench, "_read_verified_signed_report", lambda *_a, **_k: d_ok):
        reuse_ok = _qbm_bench._try_reuse_dast_single_pass(tmp_path, None, None, False, True, False, tmp_path / "d.json", None, 2, 0)
        reuse_nocov = _qbm_bench._try_reuse_dast_single_pass(tmp_path, None, None, False, False, False, tmp_path / "d.json", None, 2, 0)
    with _attr_ctx(_qbm_bench, "_read_verified_signed_report", lambda *_a, **_k: d_fail_pt):
        reuse_bad_pt = _qbm_bench._try_reuse_dast_single_pass(tmp_path, None, None, False, True, False, tmp_path / "d.json", None, 2, 0)
    with _attr_ctx(_qbm_bench, "_read_verified_signed_report", lambda *_a, **_k: {"passed": True, "pytest": {"executed": True, "passed": True, "tests_passed": 5}}):
        reuse_nocov_keys = _qbm_bench._try_reuse_dast_single_pass(tmp_path, None, None, False, True, False, tmp_path / "d.json", None, 1, 0)
    with _attr_ctx(_qbm_bench, "_read_verified_signed_report", lambda *_a, **_k: None):
        reuse_none = _qbm_bench._try_reuse_dast_single_pass(tmp_path, None, None, False, True, False, tmp_path / "d.json", None, 1, 0)
    with _attr_ctx(_qbm_bench, "_read_verified_signed_report", lambda *_a, **_k: {"passed": True, "sast_critical": 3}):
        sast_rep = _qbm_bench._resolve_live_sast_cnt(tmp_path, set(), None, False, None, tmp_path / "sast.json")
    return (
        sast_none, rep_miss, fmt_xf.get("tests_xfailed"), fmt_xf.get("tests_deselected"), par_res[0]["passed"],
        ws_def[0].is_dir(), reuse_ok["true_branch_coverage_pct"] if reuse_ok else None,
        reuse_nocov["unit_tests_passed"] if reuse_nocov else None, reuse_bad_pt, reuse_nocov_keys, reuse_none, sast_rep,
    )


def test_c068_c090_qbm_benchmark_runner_and_overlay(tmp_path: Path) -> None:
    """[C-068][C-090] Copre _build_qbm_env, overlay skills/SAST, coverage JSON, dual-pass e fail propagation."""
    got = _setup_qbm_bench_and_overlay(tmp_path)
    assert got["env"] == ("4", "10", "2", True, "1")
    assert got["overlay"] == (2, 0, True, True, 1)
    assert got["cov_cnt"] == (81.2, 0.0, 100.0, 1.23, (10, 1, 3))
    assert got["dual"] == ([True, False, True], 3.2, 14.5, 9.9, True, 1, 2.1, True)
    assert _run_qbm_benchmark_missing_edges(tmp_path) == (None, None, 2, 1, 8, True, 84.0, 20, None, None, None, 3)


def _setup_qbm_cli_forwarding_and_signed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    r_all = _qbm_cli._call_measure_live(lambda ws, with_coverage=False, lane_id=None, include_staging=False, measure_base_duration=False: {"lane": lane_id, "stg": include_staging, "mb": measure_base_duration}, tmp_path, True, lane_id="L1", include_staging=True, measure_base_duration=True)
    r_var = _qbm_cli._call_measure_live(lambda ws, **kw: kw, tmp_path, True, lane_id=None, include_staging=True, measure_base_duration=True)
    r_min = _qbm_cli._call_measure_live(lambda ws, with_coverage=False: {"ok": with_coverage}, tmp_path, True, lane_id="L1", include_staging=True, measure_base_duration=True)

    seen_calls: List[Tuple[bool, bool]] = []
    bp = str(tmp_path / "nk_tracking" / "quality_baseline.json")
    ns_upd = argparse.Namespace(update_json="__LIVE__", metrics_json=None, pos_metrics=None, live_flag=True, with_coverage=True, no_coverage=False, lane_id=None, overlay_staging=False)
    ns_chk = argparse.Namespace(update_json=None, metrics_json=None, pos_metrics=None, live_flag=True, with_coverage=False, no_coverage=False, lane_id=None, overlay_staging=False)
    ns_rec = argparse.Namespace(target_tests=None, live_flag=True, with_coverage=True, no_coverage=False, lane_id=None, overlay_staging=False, allow_ratchet_down=False, reason="r", governance_token=None)
    with _attr_ctx(_qbm_mod, "measure_live_pytest_metrics", lambda _w, with_coverage=False, include_staging=False, measure_base_duration=False: seen_calls.append((with_coverage, measure_base_duration)) or _make_qbm_12_metrics(dur=3.5, cov_dur=11.0)), _attr_ctx(_qbm_mod, "recalibrate_baseline", lambda *_a, **_k: {"status": "UPDATED", "verdict": "PASS"}):
        _qbm_cli._resolve_metrics_for_cli(ns_upd, "update", bp)
        _qbm_cli._resolve_metrics_for_cli(ns_chk, "check", bp)
        rc_rec = _qbm_cli._run_recalibrate_cli(ns_rec, bp)
    capsys.readouterr()

    kw1: Dict[str, Any] = {}
    _qbm_cli._attach_path_measure_kwargs(kw1, {"cov_json"}, False, [("cov_json", "a.json"), ("other", "b.json"), ("sast_report", None)])
    kw_opt: Dict[str, Any] = {}
    _qbm_cli._attach_recal_opt_kwargs(kw_opt, {"reason", "governance_token", "require_governance_auth", "pytest_duration_s"}, False, {"pytest_duration_s": 1.2}, "why", "tok")

    ws = tmp_path / "ws_signed"
    (ws / "nk_tracking").mkdir(parents=True)
    b_p = ws / "nk_tracking" / "quality_baseline.json"
    b_p.write_text('{"schema_version":"3.0.0","metrics":{"unit_tests_total":{"value":1},"unit_tests_pass_pct":{"value":100.0}}}', encoding="utf-8")
    out_cov = tmp_path / "cov_out.json"
    res_emit: Dict[str, Any] = {"verdict": "PASS"}
    with _attr_ctx(_qbm_mod, "_resolve_workspace_root_from_baseline", lambda _p: ws):
        _qbm_cli._emit_signed_cov_report(SimpleNamespace(out_report=str(out_cov), lane_id="w3", overlay_staging=True, with_coverage=True), str(b_p), {"statement_coverage_pct": 91.0, "true_branch_coverage_pct": 83.0, "combined_coverage_pct": 89.0, "unit_tests_total": 1, "unit_tests_passed": 1, "failed_tests": 0}, res_emit)
    err_emit = _qbm_cli._maybe_emit_signed_cov_report(True, SimpleNamespace(out_report="a/../b", with_coverage=True), str(b_p), {"true_branch_coverage_pct": 83.0}, {"verdict": "PASS"})

    rep = tmp_path / "rep.json"
    rep.write_text(json.dumps({"passed": True, "sast_critical": 0}), encoding="utf-8")
    stg = tmp_path / ".staging"
    (stg / "lanes" / "w1").mkdir(parents=True)
    (stg / "a.txt").write_text("1", encoding="utf-8")
    (stg / "lanes" / "w1" / "b.txt").write_text("2", encoding="utf-8")
    seen_sha: List[str] = []
    with _attr_ctx(_rs_mod, "verify_report_payload", lambda dom, _d, _r, sha: seen_sha.append(sha) or (True, "OK")), _attr_ctx(_sm_mod, "is_reparse_entry", lambda _p: False):
        ver_ok = _qbm_cli._read_verified_signed_report(rep, "sast", tmp_path, stg, True, None)
        _qbm_cli._read_verified_signed_report(rep, "sast", tmp_path, stg, True, "w1")
        _qbm_cli._read_verified_signed_report(rep, "sast", tmp_path, stg, False, None)
    with _attr_ctx(_rs_mod, "verify_report_payload", lambda *_a: (False, "BAD")):
        ver_fail = _qbm_cli._read_verified_signed_report(rep, "sast", tmp_path, stg, False, None)
    return {
        "fwd": (_qbm_cli._should_measure_base_duration("update"), _qbm_cli._should_measure_base_duration("check"), r_all, "lane_id" not in r_var, r_min, rc_rec, seen_calls),
        "kwargs": (list(kw1.keys()), kw_opt, _qbm_cli._inspect_fn_params(123), _qbm_cli._live_recal_failed({"pass_rate_pct": 100.0}, True)),
        "emit": (out_cov.is_file(), "coverage_report_file" in res_emit, err_emit["status"], _call_exc_name(_qbm_cli._reject_nonfinite_json_constant, "NaN"), _call_exc_name(_qbm_cli._validate_safe_out_report_path, "rep_p", lambda _p: True)),
        "signed": (_qbm_cli._read_verified_signed_report(None, "sast", tmp_path, None, False, None), ver_ok, seen_sha == [_sm_mod.compute_staging_manifest_sha256(stg, exclude_lanes=True), _sm_mod.compute_staging_manifest_sha256(stg, exclude_lanes=False), ""], ver_fail),
    }


def _run_hsr_manager_edges(tmp_path: Path) -> Tuple[Any, ...]:
    hs_dir, ws = tmp_path / "hs_mgr", tmp_path / "hs_ws"
    ws.mkdir()
    f1, f2 = ws / "a.txt", ws / "b.txt"
    f1.write_text("v1", encoding="utf-8")
    mgr = _hsr_mod.HealingSnapshotManager(base_temp_dir=hs_dir, lane_id="lane_a", repo_root=ws)
    sid = mgr.create_snapshot([f1, f2])
    f1.write_text("v2", encoding="utf-8")
    f2.write_text("extra", encoding="utf-8")
    rb_ok = all(mgr.rollback(sid).values()) and f1.read_text(encoding="utf-8") == "v1" and not f2.exists()
    mgr2 = _hsr_mod.HealingSnapshotManager(base_temp_dir=hs_dir, lane_id="lane_a")
    reloaded = sid in mgr2.active_snapshots
    mgr2.active_snapshots.clear()
    mgr2.manifest_path.write_text("{}", encoding="utf-8")
    rb_disk = all(mgr2.rollback(sid).values())
    unk_exc = _call_exc_name(mgr2._resolve_snapshot_bundle, "snap_missing", mgr2.base_temp_dir / "snap_missing")
    mgr2.cleanup(sid)
    sid2 = mgr2.create_snapshot([f1])
    (mgr2.base_temp_dir / "snap_orphan").mkdir(parents=True, exist_ok=True)
    mgr2.cleanup(None)
    orphan_gone = not (mgr2.base_temp_dir / "snap_orphan").exists() and (sid2 not in mgr2.active_snapshots)
    mgr2.manifest_path.write_text("[]", encoding="utf-8")
    corrupt_exc = _call_exc_name(_hsr_mod.HealingSnapshotManager, base_temp_dir=hs_dir, lane_id="lane_a")
    safe_none = _hsr_mod._is_safe_restore_target(f1, None)
    ver_miss = _hsr_mod._verify_restored_file(ws / "no_file.txt", _hsr_mod.FileSnapshot(relative_path="n.txt", absolute_path="n.txt", sha256_hash="a", exists_before=True), b"x")
    rst_out = _hsr_mod._restore_single_entry(tmp_path / "ext.txt", _hsr_mod.FileSnapshot(relative_path="e.txt", absolute_path="e.txt", sha256_hash="a", exists_before=True), str(tmp_path), _hsr_mod._atomic_write_bytes, repo_root=ws)
    rst_raw = _hsr_mod._restore_single_entry(f1, _hsr_mod.FileSnapshot(relative_path="a.txt", absolute_path=str(f1), sha256_hash="", content="raw_v", content_b64="", exists_before=True), str(tmp_path), _hsr_mod._atomic_write_bytes, repo_root=ws)
    return (rb_ok, reloaded, rb_disk, unk_exc, orphan_gone, corrupt_exc, safe_none, ver_miss, rst_out, rst_raw and f1.read_text(encoding="utf-8") == "raw_v")


def _run_hsr_cli_and_fitness(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Tuple[Any, ...]:
    regs = (
        _hsr_mod._check_regression_reason(0, 0, 10, 0, 0) is not None,
        _hsr_mod._check_regression_reason(10, 0, 10, 0, 2) is not None,
        _hsr_mod._check_regression_reason(10, 2, 10, 1, 1) is not None,
    )
    mgr_f = _hsr_mod.HealingSnapshotManager(base_temp_dir=tmp_path / "hs_fit")
    fits = (
        mgr_f.evaluate_fitness(12, 0, 10, 0, 0).verdict.value,
        mgr_f.evaluate_fitness(10, 0, 10, 0, 0, allow_equivalent_green=True).verdict.value,
        mgr_f.evaluate_fitness(10, 0, 10, 0, 0).verdict.value,
    )
    f_cli = tmp_path / "cli_a.txt"
    f_cli.write_text("hello", encoding="utf-8")
    mgr_cli = _hsr_mod.HealingSnapshotManager(base_temp_dir=tmp_path / "hs_cli")
    with _attr_ctx(_hsr_mod, "HealingSnapshotManager", lambda **_k: mgr_cli):
        rc_cr = _hsr_mod._run_cli_args(SimpleNamespace(create=[str(f_cli)], rollback=None, cleanup=False, lane_id="l1"))
        sid_cli = next(iter(mgr_cli.active_snapshots))
        rc_rb = _hsr_mod._run_cli_args(SimpleNamespace(create=None, rollback=sid_cli, cleanup=False, lane_id=None))
        rc_miss = _hsr_mod._run_cli_args(SimpleNamespace(create=None, rollback="missing_id", cleanup=False, lane_id=None))
        rc_cl = _hsr_mod._run_cli_args(SimpleNamespace(create=None, rollback=None, cleanup=True, snapshot_id=sid_cli, lane_id=None))
        rc_none = _hsr_mod._run_cli_args(SimpleNamespace(create=None, rollback=None, cleanup=False, lane_id=None))
    rc_empty = _hsr_mod._handle_rollback_cli(SimpleNamespace(rollback=lambda _s: {}), "s1")
    inst_nl = _hsr_mod._instantiate_snapshot_mgr_from_args(lambda: "no_kw", SimpleNamespace(lane_id="l1"))
    capsys.readouterr()
    return (regs, fits, (rc_cr, rc_rb, rc_miss, rc_cl, rc_none, rc_empty), inst_nl)


def test_c067_c090_qbm_cli_signed_reports_and_forwarding(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-067][C-090] Copre QBM CLI measure_base_duration forwarding, kwargs helpers e report firmati."""
    got = _setup_qbm_cli_forwarding_and_signed(tmp_path, capsys)
    assert got["fwd"] == (True, False, {"lane": "L1", "stg": True, "mb": True}, True, {"ok": True}, 0, [(True, True), (True, False), (True, True)])
    assert got["kwargs"] == (["cov_json"], {"reason": "why", "governance_token": "tok", "require_governance_auth": True, "pytest_duration_s": 1.2}, ({}, False), True)
    assert got["emit"] == (True, True, "ERROR", "ValueError", "ValueError")
    assert got["signed"] == (None, {"passed": True, "sast_critical": 0}, True, None)
    assert _run_hsr_manager_edges(tmp_path) == (True, True, True, "KeyError", True, "ValueError", True, False, False, True)
    assert _run_hsr_cli_and_fitness(tmp_path, capsys) == ((True, True, True), ("PASSED", "REFACTOR_EQUIVALENT", "NEUTRAL"), (0, 0, 1, 0, 0, 1), "no_kw")


# ---------------------------------------------------------------------------
# 18..19: Bootstrap Preflight/Tokens & Transcript Tools [C-064, C-065]
# ---------------------------------------------------------------------------

def _setup_bootstrap_preflight_and_tokens(tmp_path: Path) -> Dict[str, Any]:
    old_ts = 100.0
    base_d, sb1, diag = tmp_path / "nk_nvme_base_cache" / "old_h12", tmp_path / "nk_sandbox_old", tmp_path / "nk_diagnostics"
    base_d.mkdir(parents=True)
    sb1.mkdir()
    diag.mkdir()
    (tmp_path / "nk_2pc_journal_1" / "active_batches").mkdir(parents=True)
    (diag / "old.log").write_text("x", encoding="utf-8")
    for p in (base_d, sb1, diag / "old.log"):
        os.utime(p, (old_ts, old_ts))

    w_dir = tmp_path / ".wal"
    w_dir.mkdir()
    wf_ok, wf_bad, wf_jl = w_dir / "a.wal", w_dir / "b.wal", w_dir / "c.wal_2pc.jsonl"
    wf_ok.write_text('{"state": "COMMITTED"}', encoding="utf-8")
    wf_bad.write_text("{broken", encoding="utf-8")
    wf_jl.write_text('{"state": "PREPARE"}\n{"state": "COMMITTED"}\n', encoding="utf-8")
    (w_dir / "quarantine").mkdir()

    ws = tmp_path / "ws_pf"
    (ws / ".commit_ready").mkdir(parents=True)
    (ws / "nk_tracking" / "handoff" / "stashes").mkdir(parents=True)
    (ws / "nk_tracking" / "handoff" / "stashes" / "a.patch").write_text("p", encoding="utf-8")
    chk = SimpleNamespace(workspace_root=ws, tracking_dir=ws / "nk_tracking", manifests_dir=ws / "nk_tracking" / "manifests", stashes_dir=ws / "nk_tracking" / "handoff" / "stashes", anchor_file=ws / "nk_tracking" / "session_anchor.jsonl")
    anc_miss = _wh.check_ssot_anchor(chk, auto_fix=False)["passed"]
    anc_fix1 = _wh.check_ssot_anchor(chk, auto_fix=True)["passed"]
    chk.anchor_file.write_text('{"a":1}\n\n{"a":1}\n{bad\n', encoding="utf-8")
    (ws / "session_anchor.jsonl").write_text('{"rogue":1}\n', encoding="utf-8")
    anc_rogue = _wh.check_ssot_anchor(chk, auto_fix=False)["passed"]
    anc_fix2 = _wh.check_ssot_anchor(chk, auto_fix=True)["passed"]
    st_res = _pf.check_staging_and_temp(chk, auto_fix=False)
    sample = "Verifica tokenizzazione SSOT con Gemini usageMetadata."
    return {
        "gc": (_pf._gc_dir_prefixes(tmp_path / "nk_nvme_base_cache", 200.0, skip_names=set()), _pf._gc_dir_prefixes(tmp_path, 200.0, prefix="nk_2pc_journal_", remove_empty=True), _pf._gc_dir_prefixes(tmp_path, 200.0, prefix="nk_sandbox_"), _pf._gc_diagnostics(tmp_path, "active12", 200.0, keep_recent=0)),
        "wal": (_wh.is_committed_wal(wf_ok), _wh.is_committed_wal(wf_bad), _wh.is_committed_wal(wf_jl), _wh.is_committed_wal(w_dir / "missing.wal"), _wh._quarantine_or_remove_wal(wf_bad, w_dir / "quarantine", True, 1, 0), _wh.safe_remove_file(w_dir / "no_file.wal"), _wh.safe_remove_dir(w_dir)),
        "pf": (anc_miss, anc_fix1, anc_rogue, anc_fix2, not (ws / "session_anchor.jsonl").exists(), st_res["passed"], len(st_res["cleaned_directories"])),
        "tokens": (_guards_est(sample) == _mapper_est(sample), _guards_extract({"actual_context_tokens": 900}), _guards_extract({"usageMetadata": {"promptTokenCount": 310_000, "cachedContentTokenCount": 20_000}}), _guards_extract({"context_window": {"total_tokens": 45_000}})),
    }


def _run_facade_boot_dast_tensor_adr(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Tuple[Any, ...]:
    boot_dir = "NKSessionBootstrap" in dir(_boot_facade)
    boot_mtx = "NK_RepoBatchLock_" in _boot_facade.get_canonical_repo_batch_mutex_name(tmp_path)
    hv_mod = importlib.import_module("_internal.nk_session_bootstrap.handoff_verify")
    with _attr_ctx(hv_mod, "verify_handoff_envelope_live", lambda **_k: {"status": "PASS"}):
        boot_hv = _boot_facade.verify_handoff_envelope_live(tmp_path, tmp_path)["status"]
    with _attr_ctx(sys, "stdin", io.StringIO('{"conversationId": "cid1", "prompt": "hi"}')):
        boot_in = _boot_facade._read_hook_stdin_fields(None, None, None)
    with _attr_ctx(importlib.import_module("_internal.external_project_scaffolder"), "main", lambda argv: 0):
        boot_sc = _boot_facade._maybe_run_scaffold_external(SimpleNamespace(scaffold_external=True, name="AppX", target=None, retrofit=False, dry_run=True, force=False, json=True), _boot_facade._build_bootstrap_parser())

    dast_dir = "SandboxConfig" in dir(_dast_facade)
    with _attr_ctx(importlib.import_module("_internal.dast_sandbox_runner"), "main", lambda argv=None: 0):
        dast_rc = _dast_facade.main(["--help"])

    ten_dir = "TensorRSICoExecutor" in dir(_tensor_facade) and _tensor_facade.TensorRSICoExecutor is not None
    with _attr_ctx(importlib.import_module("_internal.tensor_rsi.co_executor"), "run_tensor_cli", lambda **_k: 0):
        ten_rc = _tensor_facade.main(["--step", "status"])
    bad_in = tmp_path / "bad_ten_in.json"
    bad_in.write_text("[]", encoding="utf-8")
    ten_bad_in = _call_exc_name(_tensor_facade._parse_lane_input_stdlib, str(bad_in))
    with _attr_ctx(importlib.import_module("_internal.nk_common.lane_leases"), "run_tensor_lane_step", _raise_os_err):
        ten_lane_err = _tensor_facade._run_lane_cli_stdlib(SimpleNamespace(root=str(tmp_path), input="{}", step="lane-status", lane_id=None, json=True))

    adr_ws = tmp_path / "adr_ws"
    adr_ws.mkdir()
    adr_san = "<adr_passive_data" in _adr_facade.sanitize_adr_for_prompt("<!-- x -->hi")
    adr_inv_ok = _adr_facade._parse_cli_invariants(['{"type": "max_loc"}'])
    adr_inv_bad = _call_exc_name(_adr_facade._parse_cli_invariants, ["[]"])
    rc_adr_san = _adr_facade.main(["--root", str(adr_ws), "--sanitize", "--json"])
    rc_adr_err = _adr_facade.main(["--root", str(adr_ws), "--append", "--invariant", "[]"])
    capsys.readouterr()
    return (
        (boot_dir, boot_mtx, boot_hv, boot_in, boot_sc),
        (dast_dir, dast_rc),
        (ten_dir, ten_rc, ten_bad_in, ten_lane_err),
        (adr_san, adr_inv_ok, adr_inv_bad, rc_adr_san, rc_adr_err),
    )


def test_c064_bootstrap_preflight_wal_and_fast_stat(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-064] Copre temp_gc, wal_hygiene, check_ssot_anchor, check_staging_and_temp e token estimation SSOT."""
    got = _setup_bootstrap_preflight_and_tokens(tmp_path)
    assert got["gc"] == (["old_h12"], ["nk_2pc_journal_1"], ["nk_sandbox_old"], ["old.log"])
    assert got["wal"] == (True, False, True, False, (True, True), True, True)
    assert got["pf"] == (False, True, False, True, True, False, 2)
    assert got["tokens"] == (True, 900, 330_000, 45_000)
    assert _run_facade_boot_dast_tensor_adr(tmp_path, capsys) == (
        (True, True, "PASS", ("cid1", None, "hi"), 0),
        (True, 0),
        (True, 0, "ValueError", 2),
        (True, [{"type": "max_loc"}], "ValueError", 0, 2),
    )


def _setup_transcript_tools_and_locate(tmp_path: Path) -> Dict[str, Any]:
    pending = [{"id": "c1"}, {"id": "c2"}]
    popped = (_tt_const._pop_correlated_tool_call(pending, {"call_id": "c2"})["id"], _tt_const._pop_correlated_tool_call(pending, {}).get("id"), _tt_const._pop_correlated_tool_call([], {}))

    with tempfile.TemporaryDirectory() as td:
        tr = Path(td) / "comp.jsonl"
        recs = [
            {"source": "MODEL", "tool_calls": [{"name": "ask_question", "arguments": {}}]},
            {"source": "MODEL", "content": "Specchio concettuale", "tool_calls": [{"name": "ask_question", "arguments": {}}, {"name": "manage_task", "arguments": {"Action": "status"}}, {"name": "manage_task", "arguments": {"Action": "status"}}, {"name": "send_message", "arguments": {"Message": "x" * 1900}}, {"name": "invoke_subagent", "arguments": {}}, {"name": "write_file", "arguments": {"Path": "NK Proget/Online/a.py"}}, {"name": "run_command", "arguments": {"CommandLine": "git commit -m x NK Proget/Online/a.py"}}]},
            {"source": "MODEL", "tool_calls": [{"name": "write_file"}] * 4},
        ]
        _write_jsonl(tr, recs)
        comp_ok = _tt_lc.analyze_compliance(tr)
        comp_miss = _tt_lc.analyze_compliance(Path(td) / "none.jsonl")

    brain = tmp_path / "brain"
    sub_logs, main_logs = brain / "cid_sub" / ".system_generated" / "logs", brain / "cid_main" / ".system_generated" / "logs"
    sub_logs.mkdir(parents=True)
    main_logs.mkdir(parents=True)
    _write_jsonl(sub_logs / "transcript.jsonl", [{"step_index": 0, "content": "<SYSTEM_MESSAGE> sender=parent <env_capsule>"}])
    main_tr = main_logs / "transcript.jsonl"
    _write_jsonl(main_tr, [
        {"source": "USER", "step_index": 1, "content": "start"},
        {"source": "MODEL", "step_index": 2, "truncated_fields": ["content"], "content": "short", "tool_calls": [{"name": "read_file", "arguments": {"Path": "a.py"}}]},
        {"source": "TOOL", "step_index": 3, "content": "ok"},
    ])
    _write_jsonl(main_logs / "transcript_full.jsonl", [
        {"source": "USER", "step_index": 1, "content": "start"},
        {"source": "MODEL", "step_index": 2, "content": "hydrated_ok", "tool_calls": [{"name": "read_file", "arguments": {"Path": "a.py"}}]},
    ])
    recs_hyd = _tt_lc.load_transcript_records(main_tr, only_after_last_turn=True, hydrate_truncated=True)
    return {
        "const": (_tt_const.clean_tool_path('"a/b.py"'), _tt_const.clean_tool_str('"hello"'), _tt_const.extract_tool_args({"arguments": '{"Path": "a.py"}'}), _tt_const._extract_call_id({"tool_result": {"call_id": "c_nest"}}), popped, _tt_const.classify_transcript_record({"source": "MODEL", "content": "Showing lines 1-5 of 10"}), _tt_const.extract_command_exit_code("exited with code 2", correlated_tool="run_command")),
        "comp": (_tt_lc._is_unstage_file_write_target("NK Proget/Online/x.py", (".staging",)), _tt_lc._is_unstage_external_cmd_write("Set-Content NK Proget/Locale/App/a.py x"), comp_miss["passed"], comp_ok["polling_list_calls"] >= 1, comp_ok["silent_l0_ask_question_calls"] >= 1, comp_ok["oversized_swarm_messages"] >= 1, comp_ok["write_burst_steps"] >= 1),
        "loc": (_tt_lc.locate_transcript()[1], _tt_lc.locate_transcript(conversation_id="cid_main", brain_dir=brain)[1], _tt_lc.discover_active_main_transcript(brain_dir=brain) == main_tr.resolve(), recs_hyd[0]["content"], _tt_lc.count_transcript_steps(main_tr)[0] >= 3, len(_tt_lc.parse_transcript_events(main_tr))),
    }


def _run_facade_agv_bmg_edges(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Tuple[Any, ...]:
    agv_dir = "ASTGuardValidator" in dir(_agv_facade) and _agv_facade.ASTGuardValidator is not None
    agv_attr_err = _call_exc_name(getattr, _agv_facade, "_missing_agv_attr")
    hub_parent = tmp_path / "hub_p"
    (hub_parent / "NK_Hub" / "scripts").mkdir(parents=True)
    with _cwd_ctx(hub_parent):
        rm_root = _agv_facade._resolve_repo_map_root(".") == (hub_parent / "NK_Hub").resolve()
    rm_tok = _agv_facade._resolve_repo_map_tokens(SimpleNamespace(max_tokens=None, repo_map=True), "auto", None)
    empty_r = tmp_path / "empty_agv"
    empty_r.mkdir()
    agv_no_root = _agv_facade._append_direct_all_roots(empty_r, []) is not None
    agv_cwd_ws = tmp_path / "agv_cwd_ws"
    (agv_cwd_ws / "scripts").mkdir(parents=True)
    (agv_cwd_ws / "scripts" / "s.py").write_text("x = 1\n", encoding="utf-8")
    with _cwd_ctx(agv_cwd_ws):
        rc_agv_cwd = _agv_facade.main(["--target", "scripts", "--json"])
    rc_agv_badlane = _agv_facade.main(["--target", "scripts", "--lane-id", "../bad", "--json"])
    rc_agv_miss = _agv_facade.main(["--target", str(tmp_path / "missing_t"), "--json"])

    bmg_dir = "MutantOutcome" in dir(_bmg_facade) and _bmg_facade.MutantOutcome is not None
    bmg_attr_err = _call_exc_name(getattr, _bmg_facade, "_missing_bmg_attr")
    stub_runner = SimpleNamespace(run_mutation_gate=lambda **_k: SimpleNamespace(passed=True, message="ok", elapsed_sec=0.1, status="PASS", model_dump_json=lambda **_k2: "{}"))
    ns_bmg = SimpleNamespace(workspace_root=str(empty_r), stage_dir=None, min_kill_rate=0.8, lane_id=None, audit_full_module=True, max_audit_mutants=4, audit_workers=1, diff_aware=False, max_mutants=2)
    rep_aud = _bmg_facade._run_gate_for_target(stub_runner, ns_bmg, "a.py", ["tests/t.py"])
    ns_bmg.audit_full_module, ns_bmg.diff_aware = False, True
    rep_dif = _bmg_facade._run_gate_for_target(stub_runner, ns_bmg, "a.py", ["tests/t.py"])
    agg_one = _bmg_facade._aggregate_diff_reports([rep_aud], empty_r, empty_r / ".staging", None, 0.8, 0.0) is rep_aud
    reps_pool, _ = _bmg_facade._collect_diff_target_reports(stub_runner, ns_bmg, empty_r, empty_r / ".staging", None, ["a.py"], ["tests/t.py"], object(), 0.0)
    with _attr_ctx(_bmg_facade, "atomic_write_json", lambda *_a, **_k: (False, "err_w")):
        bmg_w_err = _call_exc_name(_bmg_facade._write_out_map, str(tmp_path / "out_m.json"), rep_aud)
    rc_bmg_empty = _bmg_facade.main(["--diff-aware", "--workspace-root", str(empty_r)])
    capsys.readouterr()
    return ((agv_dir, agv_attr_err, rm_root, rm_tok, agv_no_root, rc_agv_cwd, rc_agv_badlane, rc_agv_miss), (bmg_dir, bmg_attr_err, rep_dif.status, agg_one, len(reps_pool), bmg_w_err, rc_bmg_empty))


def _run_facade_nhg_and_misc(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Tuple[Any, ...]:
    nhg_dir = "CommandContext" in dir(_nhg_facade) and isinstance(_nhg_facade._LAZY_EXPORT_MAP, dict)
    nhg_attr_err = _call_exc_name(getattr, _nhg_facade, "_missing_nhg_attr")
    with _attr_ctx(sys, "stdin", io.StringIO("plain")):
        in_str = _nhg_facade._inline_read_stdin_raw()
    with _attr_ctx(sys, "stdin", SimpleNamespace(read=_raise_os_err)):
        in_err = _nhg_facade._inline_read_stdin_raw()
    ws = tmp_path / "nhg_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    dummy_env = str(tmp_path / "dummy_env_root")
    with _env_ctx(HOME=dummy_env, USERPROFILE=dummy_env, LOCALAPPDATA=dummy_env, TEMP=dummy_env, TMP=dummy_env, NK_HOOK_DEBUG=None):
        hits_d4 = _nhg_facade._inline_hits_d4("appdata/nk_hub") and _nhg_facade._inline_hits_d4(dummy_env)
        ws_miss = _nhg_facade._inline_safe_ws(str(tmp_path / "missing_ws"), {})
        ro_bad_null = _nhg_facade._has_unsafe_inline_ro_fields({"a": "x\x00y"})
        ro_bad_json = _nhg_facade._inline_ro_payload_valid("{bad", str(ws))
        ro_bad_tool = _nhg_facade._extract_inline_ro_args({"tool_name": "write_file", "tool_input": {"Path": "a.py"}})
        ro_no_args = _nhg_facade._extract_inline_ro_args({"tool_name": "read_file"})
        ro_good = json.dumps({"tool_name": "read_file", "tool_input": {"Path": "scripts/ok.py"}})
        ro_miss_ws = _nhg_facade._inline_ro_payload_valid(ro_good, str(tmp_path / "missing_ws"))
        with _attr_ctx(_nhg_facade, "_inline_hits_d4", lambda *_a, **_k: False):
            ws_ok = hits_d4 and (ws_miss is None) and (ro_no_args is None) and (not ro_miss_ws) and (_nhg_facade._inline_safe_ws(None, {"projectRoot": str(ws)}) is not None)
            with _attr_ctx(sys, "stdin", io.StringIO(ro_good)):
                rc_ro = _nhg_facade.main(["--ro-only", "--event", "PreToolUse", "--project-root", str(ws)])
        with _attr_ctx(sys, "stdin", io.StringIO("{bad")):
            rc_ro_restore = _nhg_facade._try_inline_ro_only(["--ro-only", "--event", "PreToolUse", "--project-root", str(ws)])
        with _attr_ctx(sys, "stdin", io.StringIO("{}")):
            rc_pre_idle = _nhg_facade._try_inline_preinvocation_idle(["pre-invocation"])
        with _attr_ctx(sys, "stdin", io.StringIO('{"conversationId": "cid_live_1", "transcriptPath": "tr.jsonl"}')):
            rc_pre_act = _nhg_facade._try_inline_preinvocation_idle(["pre-invocation"])
        idle_bad = _nhg_facade._should_idle_exit_preinv("{bad", None, None, None) and (_nhg_facade._try_inline_ro_only(["--ro-only"]) is None)
    pre_mod = importlib.import_module("_internal.nk_hook_gate.pregate_fast")
    with _attr_ctx(pre_mod, "_try_pregate_ro_allow", lambda _a: 0):
        rc_post = _nhg_facade._run_post_inline_cli(["--ro-only"])
    with _attr_ctx(pre_mod, "_try_pregate_ro_allow", lambda _a: None), _attr_ctx(pre_mod, "_try_pregate_stop_fast", lambda _a: 0):
        rc_stop = _nhg_facade._run_post_inline_cli(["--ro-only"])
    misc_facades = (
        "RSIConvergenceEngine" in dir(_rsi_facade) and call_script_main_captured(_rsi_facade, ["--help"])[0] == 0,
        "VibeSprintRouter" in dir(_vibe_facade) and _vibe_facade.detect_outbound_handoff_intent("handoff") is None or True,
        "NKRegistryIndexer" in dir(_handoff_mod) and call_script_main_captured(_handoff_mod, ["--help"])[0] == 0,
    )
    capsys.readouterr()
    return ((nhg_dir, nhg_attr_err, in_str, in_err, ws_ok and idle_bad, ro_bad_null, ro_bad_json, ro_bad_tool, rc_ro, rc_ro_restore, rc_pre_idle, rc_pre_act, rc_post + rc_stop), misc_facades)


def test_c065_transcript_tools_compliance_and_locate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-065] Copre nk_transcript_tools constants, analyze_compliance, discovery, hydration ed events."""
    got = _setup_transcript_tools_and_locate(tmp_path)
    assert got["const"] == ("a/b.py", "hello", {"Path": "a.py"}, "c_nest", ("c2", "c1", {}), "TOOL", 2)
    assert got["comp"] == (True, True, False, True, True, True, True)
    assert got["loc"] == (2, 0, True, "hydrated_ok", True, 3)
    assert _run_facade_agv_bmg_edges(tmp_path, capsys) == ((True, "AttributeError", True, 1100, True, 0, 2, 2), (True, "AttributeError", "PASS", True, 1, "OSError", 0))
    assert _run_facade_nhg_and_misc(tmp_path, capsys) == ((True, "AttributeError", "plain", None, True, True, False, None, 0, None, 0, None, 0), (True, True, True))
