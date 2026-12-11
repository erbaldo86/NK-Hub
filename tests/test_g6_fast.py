# -*- coding: utf-8 -*-
"""
Suite Fast Grid-7 G6 (C-061..C-067): Memory 3-Tier, Handoff V2 e QBM.
Modulo: tests/test_g6_fast.py.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import importlib
import json
import os
import sqlite3
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest
from conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g6]

_sqlite_store = importlib.import_module("_internal.memory_3tier_engine.storage_and_capsule")
_search_mod = importlib.import_module("_internal.memory_3tier_engine")
_tier1_mod = importlib.import_module("_internal.memory_3tier_engine.storage_and_capsule")

_handoff_mod = load_nk_script_module("nk_session_handoff")
_lane_iso = importlib.import_module("_internal.nk_session_handoff.handoff_engine")
_tr_cursor = importlib.import_module("_internal.nk_session_handoff")
_sh_anchor = _tr_cursor
_handoff_contracts = importlib.import_module("schemas.test_grid_contracts")
from _internal.nk_session_handoff import (  # noqa: E402
    cli as _handoff_cli,
    cli_helpers as _ctx_view,
)

_tr_mod = load_nk_script_module("nk_transcript_tools")
from _internal.nk_transcript_tools import locate_and_compliance as _locate_helper  # noqa: E402

_qbm_mod = load_nk_script_module("quality_baseline_manager")
_ratchet_core = importlib.import_module("_internal.quality_baseline_manager.ratchet_core")
_recal_helpers = importlib.import_module("_internal.quality_baseline_manager.ratchet_helpers")
_qbm_cli = importlib.import_module("_internal.quality_baseline_manager")
_qbm_const = importlib.import_module("_internal.quality_baseline_manager")
_mem_models = importlib.import_module("_internal.memory_3tier_engine")
from _internal.memory_3tier_engine import engine_core as _mem_cli, engine_core as _mem_core  # noqa: E402
from _internal.nk_session_handoff import (  # noqa: E402
    constants as _sh_const,
    ecosystem_scanner as _sh_eco,
    handoff_engine as _sh_engine,
    session_state as _sh_state,
)
from _internal.quality_baseline_manager import benchmark_runner as _qbm_bench  # noqa: E402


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


def _check_wal_and_meta(db_path: Path, expected_count: int) -> None:
    """Verifica Journal Mode WAL e assenza duplicati in cold_episodes e cold_archive_meta."""
    with contextlib.closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        meta_cnt = conn.execute("SELECT episode_count FROM cold_archive_meta").fetchone()[0]
        rows_cnt = conn.execute("SELECT COUNT(*) FROM cold_episodes").fetchone()[0]
        fts_cnt = conn.execute("SELECT COUNT(*) FROM cold_episodes_fts").fetchone()[0]
    assert str(mode).lower() == "wal"
    assert meta_cnt == expected_count
    assert rows_cnt == expected_count
    assert fts_cnt == expected_count


def _make_qbm_12_metrics(
    tests: int = 100, comb: float = 90.0, stmt: float = 90.0, branch: float = 80.0,
    dur: float = 4.2, cov_dur: float | None = None,
) -> Dict[str, Any]:
    """Costruisce il payload canonico a 12 chiavi per Quality Baseline Manager."""
    data: Dict[str, Any] = {
        "total_golden_tests": tests,
        "unit_tests_total": tests,
        "unit_tests_passed": tests,
        "unit_tests_pass_pct": 100.0,
        "pass_rate_pct": 100.0,
        "failed_tests": 0,
        "tests_skipped": 0,
        "pytest_duration_s": dur,
        "statement_coverage_pct": stmt,
        "true_branch_coverage_pct": branch,
        "combined_coverage_pct": comb,
        "sast_critical_violations": 0,
    }
    if cov_dur is not None:
        data["pytest_coverage_duration_s"] = cov_dur
    return data


def _write_jsonl(path: Path, rows: list[Dict[str, Any]]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


def _verify_qbm_build_env() -> None:
    """Verifica _build_qbm_env per isolamento COV_CORE_SOURCE e cap fino a 10 worker."""
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("NK_PYTEST_WORKERS", raising=False)
        mp.setenv("COV_CORE_SOURCE", "scripts")
        mp.setattr(os, "cpu_count", lambda: None)
        env = _qbm_bench._build_qbm_env()
        mp.setattr(os, "cpu_count", lambda: 16)
        w16 = _qbm_bench._build_qbm_env()["NK_PYTEST_WORKERS"]
        mp.setattr(os, "cpu_count", lambda: 1)
        w1 = _qbm_bench._build_qbm_env()["NK_PYTEST_WORKERS"]
        assert (env["NK_PYTEST_WORKERS"], w16, w1, "COV_CORE_SOURCE" not in env, env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"]) == ("4", "10", "2", True, "1")


def test_g6_w2c2_handoff_cli_helpers_and_eco_fast_killers(tmp_path: Path) -> None:
    """[W2c2] Copre __getattr__, _normalize_optional_lane, _append_staging_file_list, _try_append, _is_concurrent_ts e _trim_excerpt_clean."""
    assert _ctx_view._read_json_dict_safe is _handoff_cli._read_json_dict_safe
    with pytest.raises(AttributeError, match="cli_helpers"):
        getattr(_ctx_view, "_missing_t12_attr_w2c2")

    assert (
        _ctx_view._normalize_optional_lane(tmp_path, None),
        _ctx_view._normalize_optional_lane(tmp_path, ""),
        _ctx_view._normalize_optional_lane(tmp_path, "   "),
        _ctx_view._normalize_optional_lane(tmp_path, "grid_g6"),
    ) == (None, None, None, "grid_g6")

    def _make_cap(buf: List[str], stop_tok: str = "") -> Any:
        def _fn(ln: str) -> bool:
            if stop_tok and stop_tok in ln:
                return False
            buf.append(ln)
            return True
        return _fn

    lines_empty: List[str] = []
    lines_fit: List[str] = []
    lines_part: List[str] = []
    _ctx_view._append_staging_file_list(_make_cap(lines_empty), [], 0)
    _ctx_view._append_staging_file_list(_make_cap(lines_fit), ["a - b.py"], 1)
    _ctx_view._append_staging_file_list(_make_cap(lines_part, "b.py"), ["a.py", "b.py"], 2)
    assert lines_empty == ["- **File in .staging/:** nessuno."]
    assert lines_fit == ["- **File in .staging/ (1):**", "  - `a_b.py`"]
    assert lines_part == ["- **File in .staging/ (2):**", "  - `a.py`", "  - *(+1 altri file in .staging/)*"]

    stg_d = tmp_path / ".staging"
    stg_d.mkdir(parents=True)
    (stg_d / "f0.py").write_text("x = 1\n", encoding="utf-8")
    (stg_d / "f1_very_long_name_for_budget_break_xxxxxxxxxxxx.py").write_text("x = 1\n", encoding="utf-8")
    (stg_d / "f2.py").write_text("x = 1\n", encoding="utf-8")
    delta_txt = "\n".join(_ctx_view._build_active_context_delta_lines(
        tmp_path, None, tmp_path / "active_context.md", {}, base_char_len=0, max_tokens=28, lane_id=None,
    ))
    assert ("f0.py" in delta_txt, "f1_very_long" in delta_txt, "f2.py" in delta_txt) == (True, False, False)

    ts_res = [
        _sh_eco._is_concurrent_ts(100, 0),
        _sh_eco._is_concurrent_ts(100, -1),
        _sh_eco._is_concurrent_ts(1, 2),
        _sh_eco._is_concurrent_ts(0, 100),
        _sh_eco._is_concurrent_ts(-1, 100),
        _sh_eco._is_concurrent_ts(1, 100),
        _sh_eco._is_concurrent_ts(100, 100),
        _sh_eco._is_concurrent_ts(101, 100),
        _sh_eco._is_concurrent_ts(99, 100),
    ]
    assert ts_res == [True, True, False, True, True, False, True, True, False]

    trim_res = [
        _sh_eco._trim_excerpt_clean("abc", 0),
        _sh_eco._trim_excerpt_clean("hello world test", 10),
        _sh_eco._trim_excerpt_clean("a" * 30, 16),
        _sh_eco._trim_excerpt_clean("alpha beta gamma delta", 16),
    ]
    assert trim_res == ["", "hello worl", ("a" * 13) + "...", "alpha beta..."]


def test_g6_w2c2_session_state_io_fast_killers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2c2] Copre _select_retained_session_names, _cid_in_lane_record, is_session_dir_protected e classify_lane_staging_rel."""
    cands = [(300, "s_a", tmp_path), (200, "s_b", tmp_path), (100, "s_c", tmp_path)]
    assert _lane_iso._select_retained_session_names(cands, "s_missing", 2) == {"s_a", "s_b"}
    assert _lane_iso._select_retained_session_names(cands, "s_c", 2) == {"s_c", "s_a"}

    cid_res = [
        _lane_iso._cid_in_lane_record({"active": False, "owner_cid": "c1"}, "c1"),
        _lane_iso._cid_in_lane_record({"active": True, "owner_cid": "c1"}, "c1"),
        _lane_iso._cid_in_lane_record({"active": True, "child_cids": ["c2"]}, "c2"),
        _lane_iso._cid_in_lane_record({"active": True, "owner_cid": "other"}, "c1"),
    ]
    assert cid_res == [False, True, True, False]

    fg_dir = tmp_path / "fg_hooks"
    fg_dir.mkdir()
    fg_file = fg_dir / "fastguard_cid_fg_live.json"
    fg_file.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(fg_dir))
    monkeypatch.setattr(_lane_iso, "list_active_lanes", lambda *_a, **_k: {})
    prot_fresh = _lane_iso.is_session_dir_protected(tmp_path, "cid_fg_live")
    old_ts = fg_file.stat().st_mtime - 7200.0
    os.utime(fg_file, (old_ts, old_ts))
    prot_stale = _lane_iso.is_session_dir_protected(tmp_path, "cid_fg_live")
    assert (prot_fresh, prot_stale) == (True, False)

    monkeypatch.setattr(_sh_eco, "verify_lane_access", lambda _r, lane, cid: (lane == "l1" and cid == "c_own", "ok"))
    cls_res = [
        _sh_eco.classify_lane_staging_rel(tmp_path, ".staging/lanes/l1/file.py", ["c_own"]),
        _sh_eco.classify_lane_staging_rel(tmp_path, ".staging/lanes/l1", ["c_own"]),
        _sh_eco.classify_lane_staging_rel(tmp_path, "scripts/other.py", ["c_own"]),
    ]
    assert cls_res == ["OWN_SESSION", "EXTERNAL_CONCURRENT", None]


def test_c061_memory_sqlite_wal_upsert_and_idempotency(tmp_path: Path) -> None:
    """C-061: Verifica SQLite WAL store, upsert FTS5 e idempotenza in memory_3tier_engine."""
    eng = _mem_core.ThreeTierMemoryEngine(
        base_dir=tmp_path / "mem", cache_dir=tmp_path / "cache", profile="generation"
    )
    eng._cold_fts_db_path = tmp_path / "cold_fts5.db"
    ep1 = _mem_models.MemoryEpisode(
        episode_id="ep1", domain="OPS", title="WAL lock fix", content="Use busy_timeout 5000", tags=["wal"]
    )
    ep2 = _mem_models.MemoryEpisode(
        episode_id="ep2", domain="OPS", title="Backup rotate", content="Circular backup depth two", tags=["bak"]
    )
    _sqlite_store.archive_to_tier3_impl(eng.base_dir, "01_Bug_Diagnostics", [ep1, ep2])
    first = eng.get_tier3_episodes("OPS")
    second = eng.get_tier3_episodes("OPS")
    cold_file = eng.base_dir / "01_Bug_Diagnostics" / "archive.cold.jsonl.gz"
    fts_hits = eng._search_cold_fts5(cold_file, "busy_timeout")
    assert _mem_core.resolve_domain("OPS") == "01_Bug_Diagnostics"
    assert [e.episode_id for e in first] == ["ep1", "ep2"]
    assert len(second) == 2
    assert fts_hits[0].episode_id == "ep1"
    _check_wal_and_meta(eng._cold_fts_db_path, 2)
    ep3 = _mem_models.MemoryEpisode(
        episode_id="ep3", domain="OPS", title="Upsert check", content="Third archive entry", tags=["upsert"]
    )
    _sqlite_store.archive_to_tier3_impl(eng.base_dir, "01_Bug_Diagnostics", [ep3])
    third = eng.get_tier3_episodes("OPS")
    assert len(third) == 3
    _check_wal_and_meta(eng._cold_fts_db_path, 3)


def test_c062_memory_bm25_rrf_and_tier1_capsule(tmp_path: Path) -> None:
    """C-062: Verifica ricerca ibrida BM25 + RRF, polarita e capsula Tier-1."""
    bm25 = _search_mod.PureBM25(["sqlite wal pragma lock", "react tailwind ui grid"])
    scores = bm25.score("sqlite wal")
    assert scores[0] > scores[1]
    v1 = _search_mod.DenseEmbedder.vector_from_text("sqlite wal lock")
    v2 = _search_mod.DenseEmbedder.vector_from_text("sqlite wal lock")
    assert len(v1) == 64
    assert _search_mod.DenseEmbedder.cosine_similarity(v1, v2) > 0.99
    assert _search_mod._has_opposite_polarity("sempre usare staging", "mai usare staging") is True
    ep_a = _mem_models.MemoryEpisode(
        episode_id="a1", domain="ARCH", title="SQLite WAL", content="Prevent WinError 32 lock", tags=["sqlite"]
    )
    ep_b = _mem_models.MemoryEpisode(
        episode_id="b1", domain="ARCH", title="CSS Grid", content="Tailwind responsive spacing", tags=["ui"]
    )
    hits = _search_mod.HybridRRFSearchEngine().search("WinError sqlite", [ep_b, ep_a], top_k=2)
    assert hits[0][0].episode_id == "a1"
    t1 = _tier1_mod.Tier1CoreMemory(token_cap=12, profile="standard")
    t1.set_item("ARCH", "low", "alpha beta gamma delta epsilon", priority=1)
    t1.set_item("ARCH", "high", "keep rule", priority=9)
    assert "keep rule" in t1.get_context_string("ARCH")
    assert _tier1_mod.Tier1CoreMemory(profile="generation").token_cap == 1200
    eng = _mem_core.ThreeTierMemoryEngine(
        base_dir=tmp_path / "m2", cache_dir=tmp_path / "c2", profile="generation"
    )
    eng.append_episode(ep_a)
    cap = _tier1_mod.sync_engine_tier1_capsule_impl(eng, profile="generation")
    assert (tmp_path / "m2" / "tier1_active_capsule.json").is_file()
    assert cap["token_cap"] == 1200


def test_c063_handoff_v2_serialize_lane_isolation_and_sha(tmp_path: Path) -> None:
    """C-063: Verifica serialize_handoff_v2, isolamento lane e verifica SHA-256."""
    ws = tmp_path / "ws"
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "nk_genome" / "PATCH_NOTES.md").write_text("# Notes\n## [1.0.0-Generation] Init\n- Ready\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "grid_g6" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "grid_g6" / "scripts" / "demo.py").write_text("x = 1\n", encoding="utf-8")
    res = _handoff_mod.serialize_handoff_v2(
        ws, ws, mode="ACTIVE_CONTINUATION", ecosystem_scan=False,
        conversation_id="cid_test_63", prompt_text="Check handoff v2",
    )
    env = res["envelope"]
    verified = _handoff_contracts.verify_envelope_v2_dict(env)
    assert verified.envelope_sha256 == env["envelope_sha256"]
    assert res["lint_result"]["passed"] is True
    tampered = dict(env, milestone="TAMPERED")
    with pytest.raises(ValueError, match="envelope_sha256 mismatch"):
        _handoff_contracts.verify_envelope_v2_dict(tampered)
    prod_p = _sh_eco.resolve_lane_prod_counterpart(ws, ".staging/lanes/grid_g6/scripts/demo.py")
    assert prod_p == (ws / "scripts" / "demo.py").resolve()
    cls_ext = _sh_eco.classify_lane_staging_rel(ws, ".staging/lanes/grid_g6/scripts/demo.py", ["cid_unknown"])
    assert cls_ext == "EXTERNAL_CONCURRENT"
    coh_ok = _lane_iso.verify_anchor_commit_train_coherence(ws, {"seq": 0})
    coh_bad = _lane_iso.verify_anchor_commit_train_coherence(ws, {"seq": 99})
    assert coh_ok["coherent"] is True
    assert coh_bad["status"] == "DRIFT"


def test_c066_qbm_bounded_ratchet_and_threshold_min_recalibration(tmp_path: Path) -> None:
    """C-066: Verifica Ratchet Schema v2/v3 bounded Grid-7 e ricalibrazione threshold_min."""
    ws = tmp_path / "qbm_ws"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_g0_p0_fast.py").write_text("# p0\n", encoding="utf-8")
    mf_dir = ws / "nk_genome" / "configs" / "tensor_rsi"
    mf_dir.mkdir(parents=True)
    (mf_dir / "test_grid_manifest.json").write_text("{}", encoding="utf-8")
    b_path = ws / "nk_tracking" / "quality_baseline.json"
    init_res = _qbm_mod.update_baseline_metrics(str(b_path), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    assert init_res["status"] == "INITIALIZED"
    data = json.loads(b_path.read_text(encoding="utf-8"))
    data["metrics"]["combined_coverage_pct"]["threshold_min"] = 88.0
    b_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    grid_ok = _ratchet_core.check_baseline_compliance(str(b_path), _make_qbm_12_metrics(105, 90.0, 90.0, 80.0))
    grid_low = _ratchet_core.check_baseline_compliance(str(b_path), _make_qbm_12_metrics(20, 90.0, 90.0, 80.0))
    reg_cov = _ratchet_core.check_baseline_compliance(str(b_path), _make_qbm_12_metrics(45, 82.0, 90.0, 80.0))
    assert grid_ok["verdict"] == "PASS"
    assert grid_low["verdict"] == "FAIL"
    assert reg_cov["verdict"] == "FAIL"
    recal_res = _ratchet_core.recalibrate_baseline(
        str(b_path), target_golden_tests=50, allow_ratchet_down=True,
        pytest_duration_s=4.2, combined_coverage_pct=82.0,
        statement_coverage_pct=82.0, true_branch_coverage_pct=70.0, reason="Grid-7 recal",
    )
    assert recal_res["status"] == "UPDATED"
    updated = json.loads(b_path.read_text(encoding="utf-8"))
    assert updated["metrics"]["combined_coverage_pct"]["threshold_min"] == 81.0


def test_c067_qbm_recalibrate_helpers_payload_and_cli_reason(tmp_path: Path) -> None:
    """C-067: Verifica payload 12-chiavi recalibrate_helpers, token auth e NaN rejection in CLI."""
    gov_auth = importlib.import_module("_internal.win32_2pc_engine.governance_auth")
    b_path = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(b_path), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    res_h = _recal_helpers._build_and_apply_recalibration(
        str(b_path), 96, True, 5.2, 87.5, update_fn=_qbm_mod.update_baseline_metrics,
        statement_coverage_pct=87.5, true_branch_coverage_pct=77.5, reason="Helper recal",
    )
    assert res_h["status"] == "UPDATED"
    payload_12 = json.dumps(_make_qbm_12_metrics(95, 86.0, 86.0, 76.0))
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "gov_hmac.key"))
        mp.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "gov_nonces.json"))
        gov_auth.ensure_governance_hmac_key()
        rc_no, out_no, _ = call_script_main_captured(_qbm_mod, ["--file", str(b_path), "--recalibrate", "--target-tests", "95", "--allow-ratchet-down", "--json"])
        rc_notok, out_notok, _ = call_script_main_captured(_qbm_mod, ["--file", str(b_path), "--update", payload_12, "--allow-ratchet-down", "--reason", "CLI reason 67", "--json"])
        tok = gov_auth.mint_governance_token("CLI reason 67")
        rc_ok, out_ok, _ = call_script_main_captured(_qbm_mod, ["--file", str(b_path), "--update", payload_12, "--allow-ratchet-down", "--reason", "CLI reason 67", "--governance-token", tok, "--json"])
    assert (rc_no, json.loads(out_no)["status"]) == (1, "REJECTED")
    assert (rc_notok, json.loads(out_notok)["status"]) == (1, "REJECTED")
    assert (rc_ok, json.loads(out_ok)["ratchet_reason"]) == (0, "CLI reason 67")
    saved = json.loads(b_path.read_text(encoding="utf-8"))
    assert saved["history"][-1]["reason"] == "CLI reason 67"
    assert set(_qbm_mod.REQUIRED_RATCHET_KEYS).issubset(saved["metrics"].keys())
    rc_nan, out_nan, _ = call_script_main_captured(_qbm_mod, ["check", "--check-only", "--file", str(b_path), "--metrics", '{"pytest_pass_rate": NaN}', "--json"])
    assert (rc_nan, json.loads(out_nan)["verdict"]) == (1, "FAIL")
    rc_ro, _, _ = call_script_main_captured(_qbm_mod, ["--file", str(b_path), "--check-only", "--update", "--json"])
    assert (rc_ro, _qbm_cli._build_cli_parser() is not None) == (1, True)


def _setup_locate_brain(tmp_path: Path) -> tuple[Path, Path]:
    """Crea directory brain sintetica con transcript subagente, main troncato e full."""
    brain = tmp_path / "brain"
    sub_logs = brain / "cid_sub" / ".system_generated" / "logs"
    main_logs = brain / "cid_main" / ".system_generated" / "logs"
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
    return brain, main_tr


def test_c063_handoff_cli_helpers_parser_and_context_view(tmp_path: Path) -> None:
    """Copre helper CLI nk_session_handoff, parser e context_view."""
    ws = tmp_path / "cli_ws"
    (ws / ".staging" / "lanes" / "grid_g6").mkdir(parents=True)
    for i in range(18):
        (ws / ".staging" / "lanes" / "grid_g6" / f"f{i}.py").write_text("x = 1\n", encoding="utf-8")
    assert (_handoff_cli._normalize_cli_conv_id("auto"), _handoff_cli._normalize_cli_conv_id("  abc  ")) == (None, "abc")
    t11_checks = [
        _handoff_cli._resolve_auto_t11_flag(True, False, True, 0, None),
        _handoff_cli._resolve_auto_t11_flag(True, False, True, 2, None),
        _handoff_cli._resolve_auto_t11_flag(True, True, False, None, None),
        _handoff_cli._resolve_auto_t11_flag(True, False, False, None, None),
    ]
    assert t11_checks == [False, True, True, False]
    ns = _handoff_cli._build_parser().parse_args(["--root", str(ws), "--serialize", "--json"])
    assert [ns.serialize, ns.json] == [True, True]

    with pytest.raises(ValueError):
        _ctx_view.generate_active_context_view(root=ws, output_path=tmp_path / "escape.md")
    ctx_std = _ctx_view.generate_active_context_view(root=ws, profile="standard", dry_run=True, lane_id="grid_g6", conversation_id="cid_ctx")
    assert ctx_std["max_tokens"] == 350
    assert "grid_g6" in ctx_std["content"]

    assert _ctx_view._format_handoff_list_field(["a", "  ", "b"]) == "a; b"
    assert _ctx_view._format_handoff_list_field("  single  ") == "single"
    assert _ctx_view._normalize_optional_lane(ws, None) is None
    assert _ctx_view._normalize_optional_lane(ws, "grid_g6") == "grid_g6"
    rel_f, total_f = _ctx_view._collect_staging_relative_files(ws, limit=5, lane_id="grid_g6")
    assert [len(rel_f), total_f] == [5, 18]
    bad_state = ws / "nk_tracking" / "handoff" / "session_handoff_latest.json"
    bad_state.parent.mkdir(parents=True)
    bad_state.write_text("{corrupt", encoding="utf-8")
    assert _ctx_view._read_latest_handoff_state(ws, None, ws / "nk_tracking" / "active_context.md") == {}


def test_c063_handoff_cli_turn_wave_and_prompt_cmds(tmp_path: Path) -> None:
    """Copre rami CLI nk_session_handoff --turn, --record-wave e --generate-prompt."""
    ws = tmp_path / "cli_ws2"
    (ws / "nk_tracking" / "handoff").mkdir(parents=True)
    (ws / "nk_tracking" / "handoff" / "session_handoff_latest.json").write_text(
        json.dumps({"pending_actions": ["R1"], "last_summary": "Done", "last_failed_checks": ["c1"]}), encoding="utf-8"
    )
    rc_turn, _, _ = call_script_main_captured(_handoff_mod, ["--root", str(ws), "--turn", "invalid"])
    rc_wave, _, _ = call_script_main_captured(_handoff_mod, ["--root", str(ws), "--record-wave", '{"wave_index": 1, "tasks": [{"id": "t1"}]}', "--dry-run"])
    rc_werr, _, _ = call_script_main_captured(_handoff_mod, ["--root", str(ws), "--record-wave", "{bad"])
    rc_w2 = _handoff_cli.main(["--root", str(ws), "--record-wave", "2", "--conversation-id", "cli-w1", "--json"])
    rc_gp = _handoff_cli.main(["--root", str(ws), "--generate-prompt", "--dry-run", "--conversation-id", "cli-w1", "--json"])
    assert (rc_turn, rc_wave, rc_werr, rc_w2, rc_gp) == (2, 0, 2, 0, 0)


def test_qbm_constants_and_oracle_lock_branches(tmp_path: Path) -> None:
    """Copre constants QBM (oracle_lock, fallback v1)."""
    bad_b = tmp_path / "bad_baseline.json"
    bad_b.write_text("[1, 2]", encoding="utf-8")
    assert _qbm_const.load_baseline(str(tmp_path / "missing.json")) is None
    with pytest.raises(ValueError):
        _qbm_const.load_baseline(str(bad_b))
    assert "invariants" not in _qbm_const.extract_baseline_metrics_v1_fallback({"a": 1, "b": True, "invariants": {}})
    assert "golden_tests_68" not in _qbm_const.create_default_baseline("P", {"golden_tests_68": 1, "pass_rate_pct": 100.0})["metrics"]
    ws = tmp_path / "lock_ws"
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "tests").mkdir()
    (ws / "tests" / "t.py").write_bytes(b"assert 1 == 1\n")
    b_path = ws / "nk_tracking" / "quality_baseline.json"
    lock_p = ws / "nk_tracking" / "oracle_lock.json"
    lock_p.write_text("[]", encoding="utf-8")
    assert "INVALID_ROOT" in str(_qbm_const._verify_oracle_lock_coherence(str(b_path)))
    f_sha = hashlib.sha256(b"assert 1 == 1\n").hexdigest()
    comb_sha = hashlib.sha256(json.dumps({"t.py": f_sha}, sort_keys=True).encode("utf-8")).hexdigest()
    lock_p.write_text(json.dumps({"target": str(ws / "tests"), "files": {"t.py": f_sha}, "combined_sha256": comb_sha}), encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(b_path)) == []
    lane_bl = ws / ".staging" / "lanes" / "p2_docs" / "nk_tracking" / "quality_baseline.json"
    stg_bl = ws / ".staging" / "nk_tracking" / "quality_baseline.json"
    assert (
        _qbm_const._strip_staging_base(lane_bl),
        _qbm_const._strip_staging_base(stg_bl),
        _qbm_const._strip_staging_base(Path("x/.staging/a.json")),
        _qbm_const._strip_staging_base(Path(".staging/a.json")),
        _qbm_const._strip_staging_base(b_path),
    ) == (ws.resolve(), ws.resolve(), Path("x").resolve(), Path(".").resolve(), None)
    assert (
        _qbm_const._resolve_workspace_root_from_baseline(str(lane_bl)),
        _qbm_const._resolve_workspace_root_from_baseline(str(b_path)),
        _qbm_const._resolve_workspace_root_from_baseline(str(tmp_path / "other.json")).is_dir(),
        Path(_qbm_const._resolve_default_baseline_path()).name,
    ) == (ws.resolve(), ws.resolve(), True, _qbm_const.BASELINE_FILENAME)


def test_qbm_lane_root_env_and_locate_helper(tmp_path: Path) -> None:
    """Copre _build_qbm_env e locate_helper (discovery, hydration, events)."""
    _verify_qbm_build_env()
    brain, main_tr = _setup_locate_brain(tmp_path)
    assert _locate_helper.locate_transcript()[1] == 2
    assert _locate_helper.locate_transcript(conversation_id="cid_main", brain_dir=brain)[1] == 0
    assert _locate_helper.discover_active_main_transcript(brain_dir=brain) == main_tr.resolve()
    recs = _locate_helper.load_transcript_records(main_tr, only_after_last_turn=True, hydrate_truncated=True)
    assert recs[0]["content"] == "hydrated_ok"
    assert (_locate_helper.count_transcript_steps(main_tr)[0] >= 3, len(_locate_helper.parse_transcript_events(main_tr))) == (True, 3)


@pytest.mark.fast
def test_g6_lane_isolation_session_guard_reparse_and_hash_drift(tmp_path: Path) -> None:
    """[C-063] Copre blocco reparse _atomic_write_checked, session guard, isolated write e drift hash commit_train."""
    from _internal.nk_session_handoff.handoff_engine import _atomic_write_checked

    outside = tmp_path / "outside_d4"
    outside.mkdir(parents=True)
    junc_dir = tmp_path / "junc_d4"
    _create_dir_junction(junc_dir, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            _atomic_write_checked(junc_dir / "state.json", b'{"ok": true}', "d4_test")
        assert not (outside / "state.json").exists()
    finally:
        _remove_dir_junction(junc_dir)
    ok_f = tmp_path / "ok_d4" / "state.json"
    assert _atomic_write_checked(ok_f, b'{"ok": true}', "d4_ok") == ok_f.resolve()
    assert (_lane_iso.is_session_dir_protected(tmp_path, "auto"), _lane_iso.is_session_dir_protected(tmp_path, "default_01")) == (False, False)

    sess_dir = tmp_path / "sessions" / "cid_x"
    latest_f = tmp_path / "latest.json"
    written = _lane_iso.write_session_isolated_files(tmp_path, sess_dir, "state.json", b'{"ok":1}', latest_file=latest_f)
    assert written == (sess_dir / "state.json").resolve()
    assert latest_f.is_file()
    assert _sh_eco.resolve_lane_prod_counterpart(tmp_path, ".staging/lanes/l1/../escape.py") == tmp_path.resolve()
    assert (_sh_eco.classify_lane_staging_rel(tmp_path, "scripts/normal.py", ["cid"]), _sh_eco.classify_lane_staging_rel(tmp_path, ".staging/lanes/short", ["cid"])) == (None, "EXTERNAL_CONCURRENT")
    assert _lane_iso.verify_anchor_commit_train_coherence(tmp_path, {"seq": 0})["status"] == "GENESIS"
    assert _lane_iso._has_anchor_commit_mismatch({"commit_train_hash": "aaaa"}, 0, "bbbb") is True


@pytest.mark.fast
def test_g6_tier1_shadow_cache_consolidate_and_bm25_edges(tmp_path: Path) -> None:
    """Copre shadow cache hit/mismatch, consolidamento polarita opposta e edge BM25/Dense."""
    t1 = _tier1_mod.Tier1CoreMemory(token_cap=50, profile="standard")
    assert t1.get_token_usage("BAD_DOM") == 0
    assert t1.get_context_string("BAD_DOM") == ""

    eng = _mem_core.ThreeTierMemoryEngine(base_dir=tmp_path / "m_cons", cache_dir=tmp_path / "c_cons", profile="standard")
    ep1 = _mem_models.MemoryEpisode(episode_id="e1", domain="ARCH", title="Always stage", content="Always use staging lane", tags=["stg"], metadata={"source_url": "https://x"})
    ep2 = _mem_models.MemoryEpisode(episode_id="e2", domain="ARCH", title="Always stage", content="Always use staging lane ok", tags=["stg2"])
    ep3 = _mem_models.MemoryEpisode(episode_id="e3", domain="ARCH", title="Never stage", content="Never use staging lane", tags=["neg"])
    for ep in (ep1, ep2, ep3):
        eng.append_episode(ep)

    cons = _tier1_mod.consolidate_episodes_impl(eng, domain="ARCH", threshold=0.80)
    assert cons["merged_count"] >= 1
    assert cons["remaining_count"] == 2
    with pytest.raises(ValueError):
        _tier1_mod.consolidate_episodes_impl(eng, threshold=1.5)

    _tier1_mod.update_shadow_cache_impl(eng.cache_dir, eng._project_cache_id, eng.base_dir, "02_Development_Patterns", [ep1])
    assert len(_tier1_mod.read_shadow_cache_impl(eng.cache_dir, eng._project_cache_id, eng.base_dir, "02_Development_Patterns") or []) == 1
    (eng.base_dir / "02_Development_Patterns" / "episodes.jsonl").write_text("", encoding="utf-8")
    assert _tier1_mod.read_shadow_cache_impl(eng.cache_dir, eng._project_cache_id, eng.base_dir, "02_Development_Patterns") is None
    assert _search_mod._has_significant_overlap("ab cd", "xy cd") is True
    assert _search_mod.DenseEmbedder.cosine_similarity([1.0], [1.0, 2.0]) == 0.0
    assert _search_mod.HybridRRFSearchEngine().search("   ", [ep1]) == []


@pytest.mark.fast
def test_g6_handoff_templates_compiler_and_intent_brief(tmp_path: Path) -> None:
    """Copre persist_intent_brief, compile_template_11/12 e compile_envelope_v2_markdown."""
    from _internal.nk_session_handoff import constants as tc

    ib_path = tc.persist_intent_brief("001-test", "Verifica token sk-1234567890abcdef1234567890", project_root=str(tmp_path))
    assert ib_path.is_file()
    assert ib_path.name == "IB-001-test.md"

    t11 = tc.compile_template_11_prompt(project_root=str(tmp_path), milestone_id="MS-1", capsule='{"step": 1}')
    assert "MS-1" in t11
    assert "nk_session_bootstrap.py" in t11

    t12 = tc.compile_template_12_state_handoff(
        project_root=str(tmp_path),
        completed_summary="Ok <CONTEXT_SUMMARY> done",
        state_sha256_override="a" * 64,
    )
    assert "[FILTERED]" in t12
    assert ("a" * 64) in t12

    md_act = tc.compile_envelope_v2_markdown({"mode": "ACTIVE_CONTINUATION", "a": 1}, compact_json=False)
    md_pas = tc.compile_envelope_v2_markdown({"payload": {"handoff_mode": "PASSIVE_STANDBY"}}, compact_json=True)
    assert "Mode: ACTIVE_CONTINUATION" in md_act
    assert "Mode: PASSIVE_STANDBY" in md_pas


@pytest.mark.fast
def test_w2_ssot_tokens_gemini_usage_and_profile_caps(tmp_path: Path) -> None:
    """W2: Verifica SSOT estimate_tokens e usageMetadata/context_window."""
    from _internal.ast_repo_mapper import estimate_tokens as mapper_est
    from _internal.nk_common.transcript_guards import (
        estimate_tokens as guards_est,
        extract_actual_tokens_from_record as guards_extract,
    )

    assert tmp_path.is_dir()
    sample = "Verifica tokenizzazione SSOT con Gemini usageMetadata."
    assert guards_est(sample) == mapper_est(sample)
    assert guards_extract({"input_tokens": 0, "cache_read_tokens": 0}) == 0
    assert guards_extract({"actual_context_tokens": 900}) == 900
    assert guards_extract({"usageMetadata": {"promptTokenCount": 310_000, "cachedContentTokenCount": 20_000}}) == 330_000
    assert guards_extract({"context_window": {"total_tokens": 45_000}}) == 45_000


@pytest.mark.fast
def test_c063_handoff_constants_parsers_and_fences() -> None:
    """Copre parser TS/turn, sanitizzazione STE100, fence dinamiche e milestone edges in constants."""
    ts_got = (
        _sh_const._parse_ts_ns_value(None),
        _sh_const._parse_ts_ns_value(1_700_000_000),
        _sh_const._parse_ts_ns_value("1700000000"),
        _sh_const._parse_ts_ns_value("2026-11-28T03:00:00Z") > 0,
        _sh_const._parse_ts_ns_value("invalid-ts"),
        _sh_const._parse_ts_ns_value(-1),
        _sh_const._parse_ts_ns_value(True),
        _sh_const._parse_ts_ns_value(1_700_000_000_000) > 0,
        _sh_const._parse_ts_ns_value("2026-11-29T01:00:00") > 0,
    )
    assert ts_got == (0, 1_700_000_000 * 1_000_000_000, 1_700_000_000_000_000_000, True, 0, 0, 0, True, True)
    turn_got = (_sh_const._parse_optional_turn(None), _sh_const._parse_optional_turn("   "), _sh_const._parse_optional_turn(3), _sh_const._parse_optional_turn("4"))
    assert turn_got == (None, None, 3, 4)
    for bad_t in (True, "-1", "abc", "6", 1.5, -1):
        with pytest.raises(ValueError):
            _sh_const._parse_optional_turn(bad_t)
    san_got = (_sh_const._sanitize_ste100_inline("a\n\tb   c", "def"), _sh_const._sanitize_ste100_inline("", "fallback"))
    assert san_got == ("a b c", "fallback")
    assert _sh_const._extract_patch_notes_milestone({}) == ""
    assert _sh_const._extract_patch_notes_milestone({"first_section_title": "Release X (2026-11-29)"}) == "Release X"
    assert _sh_const._dynamic_code_fence("plain", min_len=3) == "```"
    assert _sh_const._is_fsm_checkpoint_rec({"turn": 1, "state_sha256": "abc"}) is True


@pytest.mark.fast
def test_c063_handoff_constants_milestones_anchors_and_tv03(tmp_path: Path) -> None:
    """Copre milestone, dynamic fence, _iter_anchor_lines_reversed e _is_subagent_transcript_tv03."""
    assert (
        _sh_const._is_meaningful_milestone("M-42"),
        _sh_const._is_meaningful_milestone("Auto-Saved Milestone"),
        _sh_const._dynamic_code_fence("hello ``` world"),
        _sh_const._extract_patch_notes_milestone({"first_section_title": "## [M-42] Release Title"}),
    ) == (True, False, "````", "M-42")

    empty_f, anchor = tmp_path / "empty.jsonl", tmp_path / "anchor.jsonl"
    empty_f.write_text("", encoding="utf-8")
    anchor.write_text("\n".join(f'{{"idx": {i}}}' for i in range(40)) + "\n", encoding="utf-8")
    rev = list(_sh_const._iter_anchor_lines_reversed(anchor, chunk_bytes=32))
    assert list(_sh_const._iter_anchor_lines_reversed(empty_f)) == []
    assert len(rev) == 40
    assert json.loads(rev[0])["idx"] == 39

    tdir = _sh_const.resolve_session_tracking_dir(tmp_path, "conv-abc-1")
    sub_tr, main_tr = tmp_path / "sub.jsonl", tmp_path / "main.jsonl"
    sub_tr.write_text('{"content": "<SYSTEM_MESSAGE> sender=parent"}\n', encoding="utf-8")
    main_tr.write_text('{"type": "user", "content": "hi"}\n', encoding="utf-8")
    assert tdir is not None
    assert tdir.parent.name == "sessions"
    assert (_sh_const._is_subagent_transcript_tv03(sub_tr), _sh_const._is_subagent_transcript_tv03(main_tr)) == (True, False)


@pytest.mark.fast
def test_c063_handoff_constants_cache_retention_and_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre memo cache, session retention, idle anchor state key, discovery transcript e git exe."""
    assert _sh_const._state_memo_cache_path(tmp_path).parent.name == "handoff_memo"
    cdir = tmp_path / "memo_c"
    cdir.mkdir(parents=True, exist_ok=True)
    for i in range(5):
        (cdir / f"m_{i}.json").write_text("{}", encoding="utf-8")
    _sh_const._prune_handoff_memo_cache(cdir, max_files=2)
    assert len(list(cdir.glob("*.json"))) <= 2

    sdir = tmp_path / "nk_tracking" / "sessions"
    sdir.mkdir(parents=True, exist_ok=True)
    for name in ("s1", "s2", "s3", "s4"):
        d = sdir / name
        d.mkdir()
        (d / "session_anchor.jsonl").write_text('{"event": "idle"}\n', encoding="utf-8")
    cands = [_sh_const._scan_session_dir_candidate(e, sdir) for e in list(os.scandir(sdir))]
    kept = _sh_const._select_retained_session_names(cands, "s1", max_sessions=2)
    assert "s1" in kept
    assert len(kept) <= 2
    assert (
        _sh_const._drift_response(2, "FAIL", "M1")["gate_status"],
        _sh_const._is_fsm_checkpoint_rec({"event": "fsm_checkpoint", "turn": 3}),
        _sh_const._idle_anchor_state_key({"milestone_id": "M1", "gate_status": "PASS", "state_sha256": "abc"})[0],
    ) == ("FAIL", True, "abc")

    b_logs = tmp_path / ".gemini" / "antigravity" / "brain" / "conv_1" / ".system_generated" / "logs"
    b_logs.mkdir(parents=True)
    fake_tr = b_logs / "transcript.jsonl"
    fake_tr.write_text('{"source": "USER", "content": "hi"}\n', encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(_sh_const.shutil, "which", {"git": "C:/Git/bin/git.exe"}.get)
    monkeypatch.setattr(_sh_const, "_GIT_EXE_CACHE", None, raising=False)
    assert Path(_sh_const._discover_default_transcript()) == fake_tr
    assert "git" in _sh_const._resolve_git_executable().lower()


@pytest.mark.fast
def test_c063_session_state_baseline_staging_and_prune(tmp_path: Path) -> None:
    """Copre session_state: _extract_baseline_pair, prune_session_tracking_dirs e dirty staging."""
    v2 = {"metrics": {"unit_tests_total": {"value": 42}, "unit_tests_pass_pct": {"value": 98.5}}}
    assert (
        _sh_state._extract_baseline_pair(v2),
        _sh_state._extract_baseline_pair({"metrics": {"unit_tests_total": 42, "unit_tests_pass_pct": 99.5}}),
        _sh_state._extract_baseline_pair({"tests_total": 15, "pass_rate_pct": 100.0}),
        _sh_state._extract_baseline_pair({"total_tests": 15, "pass_rate": 95.0}),
        _sh_state._extract_baseline_pair({}),
    ) == ((42, 98.5), (42, 99.5), (15, 100.0), (15, 95.0), (None, 100.0))

    bdir = tmp_path / "nk_tracking"
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / "quality_baseline.json").write_text(json.dumps(v2), encoding="utf-8")
    assert (_sh_state._read_baseline_tests_count(tmp_path), _sh_state._read_baseline_pass_rate(tmp_path)) == (42, 98.5)

    sess_root = bdir / "sessions"
    for name in ("keep_me", "old_1", "old_2", "old_3"):
        d = sess_root / name
        d.mkdir(parents=True)
        (d / "a.txt").write_text("1", encoding="utf-8")
    assert _sh_state.prune_session_tracking_dirs(tmp_path, max_sessions=0) == []
    res = _sh_state.prune_session_tracking_dirs(tmp_path, active_conversation_id="keep_me", max_sessions=2)
    assert (sess_root / "keep_me").is_dir() and len(res) >= 1

    (tmp_path / ".staging" / "scripts").mkdir(parents=True)
    assert _sh_state._has_dirty_staging_inprocess(tmp_path) is False
    (tmp_path / ".staging" / "scripts" / "x.py").write_text("X=1\n", encoding="utf-8")
    assert _sh_state._has_dirty_staging_inprocess(tmp_path) is True
    nd_ws = tmp_path / "nd_ws"
    (nd_ws / "nk_tracking").mkdir(parents=True)
    (nd_ws / "nk_tracking" / "quality_baseline.json").write_text("[1, 2]", encoding="utf-8")
    assert _sh_state._read_baseline_tests_count(nd_ws) >= 0
    assert _sh_state._extract_baseline_pair({"metrics": {"unit_tests_total": True}, "pass_rate": "bad"}) == (None, 100.0)


@pytest.mark.fast
def test_c063_session_state_atomic_templates_and_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre session_state: write_bytes_via_2pc_locked, select_auto_checkpoint_template e _check_git_dirty_fast."""
    dst = tmp_path / "nk_tracking" / "out.json"
    _sh_state.write_bytes_via_2pc_locked(dst, b'{"ok": true}\n')
    assert json.loads(dst.read_text(encoding="utf-8"))["ok"] is True
    assert (
        _sh_state.select_auto_checkpoint_template(True, turn=None),
        _sh_state.select_auto_checkpoint_template(False, turn=2),
        _sh_state.select_auto_checkpoint_template(False, turn=None),
    ) == ("Template 11", "Template 11", "Template 12")
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(_sh_state.subprocess, "check_output", lambda *a, **kw: " M a.py\n")
    assert _sh_state._check_git_dirty_fast(tmp_path, "git")[0] is True


@pytest.mark.fast
def test_c063_transcript_cursor_capsule_and_eval_line() -> None:
    """Copre helper transcript_cursor: safe_capsule, coerce, token extract, _format_scalar_ts e _eval_transcript_line_full."""
    long_raw = "x" * 220
    long_c = json.dumps({"source": "USER", "content": "a" * 180, "created_at": 1700000000})
    formatted = _tr_cursor._format_safe_capsule_lines(["", long_raw, long_c, "short_line"], max_chars=500)
    caps_80 = _tr_cursor._format_safe_capsule_lines(["", "first line", "x" * 120, "last line"], max_chars=80)
    assert "raw_excerpt" in formatted and "short_line" in formatted and "..." in formatted
    assert len(caps_80) <= 80
    coerce_got = (_tr_cursor._coerce_non_bool_int(True), _tr_cursor._coerce_non_bool_int(12))
    assert coerce_got == (None, 12)
    assert _tr_cursor._extract_actual_tokens_from_record({"usageMetadata": {"promptTokenCount": 400, "cachedContentTokenCount": 155}}) == 555
    comp_got = (_tr_cursor._is_compaction_checkpoint_record("compact", {"source": "SYSTEM", "type": "COMPACTION"}), _tr_cursor._is_compaction_checkpoint_record("plain", {"source": "USER"}))
    assert comp_got == (True, False)
    ts_got = (_tr_cursor._format_scalar_ts(None), _tr_cursor._format_scalar_ts(True), _tr_cursor._format_scalar_ts("2026-01-01T00:00:00Z"), "T" in _tr_cursor._format_scalar_ts(1700000000_000_000_000), "T" in _tr_cursor._format_scalar_ts(1700000000_000))
    assert ts_got == ("", "", "2026-01-01T00:00:00Z", True, True)
    ev = _tr_cursor._eval_transcript_line_full(b'{"source": "MODEL", "content": "ok", "actual_context_tokens": 77}\n')
    s_txt, cp, tok, uts = _tr_cursor._eval_transcript_line_full(long_c.encode("utf-8"))
    ev_got = (ev[2], bool(s_txt), cp, tok, "T" in uts)
    assert ev_got == (77, True, False, None, True)


@pytest.mark.fast
def test_c063_anchor_store_rotation_and_resume(tmp_path: Path) -> None:
    """Copre anchor_store: promo/own milestone, rotazione e fsm checkpoint/resume."""
    assert _sh_anchor._extract_2pc_promo_candidate('{"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-1", "timestamp": 10}') == ("M-1", 10_000_000_000)
    assert _sh_anchor._extract_2pc_promo_candidate("not json") is None
    anc_dir = tmp_path / "nk_tracking" / "anchor"
    anc_dir.mkdir(parents=True)
    (anc_dir / "session_anchor.jsonl").write_text(
        '{"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-OLD", "timestamp": 5}\nbad\n{"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-NEW", "timestamp": 99}\n',
        encoding="utf-8",
    )
    own = tmp_path / "nk_tracking" / "own.jsonl"
    own.write_text('{"milestone_id": "M-OWN", "timestamp_ns": 77}\n', encoding="utf-8")
    assert _sh_anchor._read_latest_2pc_promotion_milestone(tmp_path) == ("M-NEW", 99_000_000_000)
    assert _sh_anchor._resolve_own_anchor_milestone_with_ts(own) == ("M-OWN", 77_000_000_000)

    dst = tmp_path / "rot.jsonl"
    for i in range(6):
        _sh_anchor._write_anchor_line_with_rotation(dst, json.dumps({"n": i}), max_lines=3)
    assert len(dst.read_text(encoding="utf-8").splitlines()) == 3

    cp = _sh_anchor.record_fsm_checkpoint(2, "PASS", milestone_id="M2", root=tmp_path, state_sha256_override="sha_a", conversation_id="ca")
    res_ok = _sh_anchor.resume_from_anchor(root=tmp_path, conversation_id="ca", state_sha256_override="sha_a")
    res_drift = _sh_anchor.resume_from_anchor(root=tmp_path, conversation_id="ca", state_sha256_override="sha_b")
    assert (cp["turn"], res_ok["status"], res_ok["turn"]) == (2, "RESUMED", 2)
    assert (res_drift["status"], res_drift["state_drift"]) == ("DRIFT_DETECTED", True)


@pytest.mark.fast
def test_c063_anchor_store_idle_dedup_and_wave_raw(tmp_path: Path) -> None:
    """Copre anchor_store: idle checkpoint dedup, record_wave_dispatch_from_raw e validazioni errori."""
    r1 = _sh_anchor.record_idle_checkpoint_anchor("PASS", "M1", root=tmp_path, state_sha256_override="s1", conversation_id="ci")
    r2 = _sh_anchor.record_idle_checkpoint_anchor("PASS", "M1", root=tmp_path, state_sha256_override="s1", conversation_id="ci")
    anc_ci = _sh_const.resolve_session_tracking_dir(tmp_path, "ci") / "session_anchor.jsonl"
    assert (r1["event"], r2["event"], len(anc_ci.read_text(encoding="utf-8").splitlines())) == ("auto_checkpoint_idle", "auto_checkpoint_idle", 1)

    dry = _sh_anchor.record_wave_dispatch_from_raw('{"wave_index": 2, "tasks": [{"id": "t1"}]}', root=tmp_path, dry_run=True)
    live = _sh_anchor.record_wave_dispatch_from_raw("1", milestone_id="M1", root=tmp_path, state_sha256_override="s1", conversation_id="cw")
    assert (dry["status"], dry["task_count"], live["wave_index"]) == ("DRY_RUN", 1, 1)

    for bad_turn in (True, 0, 6, "x"):
        with pytest.raises(ValueError):
            _sh_anchor.record_fsm_checkpoint(bad_turn, "M1", root=tmp_path)  # type: ignore[arg-type]
    for bad_wave in (True, -1):
        with pytest.raises(ValueError):
            _sh_anchor.record_wave_dispatch_anchor(bad_wave, [], root=tmp_path)  # type: ignore[arg-type]
    for bad_raw in ("not-json", '"str"', "{"):
        with pytest.raises(ValueError):
            _sh_anchor.record_wave_dispatch_from_raw(bad_raw, root=tmp_path)

    _sh_anchor.record_fsm_checkpoint(1, "M1", root=tmp_path, conversation_id="ci")
    r_after_fsm = _sh_anchor.record_idle_checkpoint_anchor("PASS", "M1", root=tmp_path, state_sha256_override="s1", conversation_id="ci")
    wf_json = tmp_path / "wave_list.json"
    wf_json.write_text('[{"id":"t1"}]', encoding="utf-8")
    raw_list_dry = _sh_anchor.record_wave_dispatch_from_raw(str(wf_json), root=tmp_path, dry_run=True)
    with pytest.raises(ValueError):
        _sh_anchor.record_wave_dispatch_from_raw("-1", root=tmp_path, dry_run=True)
    promo_root = tmp_path / "promo_mix"
    (promo_root / "nk_tracking" / "anchor").mkdir(parents=True)
    (promo_root / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"event":"2PC_ATOMIC_PROMOTION","milestone_id":"M-GOOD","timestamp":100}\n{"event":"2PC_ATOMIC_PROMOTION","milestone_id":"M-Z","timestamp":0}\n', encoding="utf-8")
    corrupt_anc = tmp_path / "bad_anc.jsonl"
    corrupt_anc.write_text("{corrupt\n", encoding="utf-8")
    anc_checks = [
        _sh_anchor._extract_2pc_promo_candidate('{"event":"2PC_ATOMIC_PROMOTION","milestone_id":""}'),
        _sh_anchor._read_latest_2pc_promotion_milestone(promo_root),
        _sh_anchor._resolve_own_anchor_milestone(tmp_path / "no_anc.jsonl"),
        r_after_fsm["event"],
        raw_list_dry["task_count"],
        _sh_anchor._scan_last_fsm_checkpoint(corrupt_anc),
    ]
    assert anc_checks == [None, ("M-GOOD", 100_000_000_000), "", "auto_checkpoint_idle", 1, (None, True)]


@pytest.mark.fast
def test_c063_ecosystem_scanner_discover_staging_and_diffs(tmp_path: Path) -> None:
    """Copre ecosystem_scanner: discover repos, staging walk ownership, patch notes e continuation diffs."""
    hub = tmp_path / "NK_Hub"
    (hub / ".agents").mkdir(parents=True)
    (hub / "scripts").mkdir(parents=True)
    (hub / "PATCH_NOTES.md").write_text("# Notes\n\n## [V1.0] First\n- item A\n", encoding="utf-8")
    (tmp_path / "NK Proget" / "Locale" / "AppA" / "scripts").mkdir(parents=True)
    (tmp_path / "NK_External_Projects" / "AppB" / "scripts").mkdir(parents=True)
    stg_own, stg_other = hub / ".staging" / "lanes" / "c1" / "scripts", hub / ".staging" / "lanes" / "c2" / "scripts"
    stg_own.mkdir(parents=True)
    stg_other.mkdir(parents=True)
    (stg_own / "a.py").write_text("a = 1\n", encoding="utf-8")
    (stg_other / "b.py").write_text("b = 2\n", encoding="utf-8")
    (hub / "nk_tracking").mkdir(parents=True)
    (hub / "nk_tracking" / "active_lanes.json").write_text(json.dumps({"lanes": {"c1": {"conv_id": "cid-1"}, "c2": {"conv_id": "cid-2"}}}), encoding="utf-8")

    h_res, p_res = _sh_eco.resolve_hub_and_project_roots(hub)
    (tmp_path / "NK Proget" / "Locale" / "NotNK").mkdir(parents=True)
    h_loc, p_loc = _sh_eco.resolve_hub_and_project_roots(tmp_path / "NK Proget" / "Locale" / "AppA")
    h_ext, p_ext = _sh_eco.resolve_hub_and_project_roots(tmp_path / "NK_External_Projects" / "AppB")
    h_par, p_par = _sh_eco.resolve_hub_and_project_roots(tmp_path)
    repos, _ = _sh_eco.discover_ecosystem_repos_detailed(hub, primary_root=hub, ecosystem_scan=True)
    assert (h_res, p_res) == (hub.resolve(), hub.resolve())
    eco_checks = [h_loc == hub.resolve(), p_loc.name, h_ext == hub.resolve(), p_ext.name, h_par == hub.resolve(), p_par == hub.resolve(), {"NK_Hub", "AppA", "AppB"}.issubset({p.name for p in repos}), any(p.name == "NotNK" for p in repos)]
    assert eco_checks == [True, "AppA", True, "AppB", True, True, True, False]

    start_ns = _sh_eco.resolve_session_start_ns(hub, "cid-1")
    walk_res = _sh_eco.walk_staging_entries_recursive(hub, "cid-1", ["NK_Hub"], 0)
    assert isinstance(start_ns, int)
    assert len(walk_res) == 4
    assert isinstance(walk_res[0], list)

    head = _sh_eco.extract_patch_notes_head(hub, max_excerpt_chars=120)
    snaps, _ = _sh_eco.scan_ecosystem_snapshots(hub, hub, False, "cid-s", ["NK_Hub"])
    diff_txt = _sh_eco.build_staging_diffs_for_continuation(snaps, max_diff_chars=500)
    assert "V1.0" in head["patch_notes_head"]["first_section_title"]
    assert len(snaps) == 1
    assert isinstance(diff_txt, tuple)
    assert isinstance(diff_txt[0], list)


@pytest.mark.fast
def test_c063_handoff_engine_rsi_redaction_and_brief_reqs(tmp_path: Path) -> None:
    """Copre handoff_engine: stato RSI, redazione segreti, brief IB-* e normalizzazione requisiti."""
    assert (
        _sh_engine._map_rsi_status("CONVERGED_OPTIMAL", 0, 100.0, True, gates_ok=True),
        _sh_engine._map_rsi_status("CONVERGED_OPTIMAL", 0, 100.0, True, gates_ok=False),
        _sh_engine._map_rsi_status("FAIL", 1, 0.0, False),
    ) == ("CONVERGED_OPTIMAL", "REFINING", "ROLLED_BACK")
    assert _sh_engine._record_gates_ok({"status": "CONVERGED_OPTIMAL", "g_hard": 1, "q_v2": 100.0}) is True
    assert _sh_engine._coerce_rsi_entry({"status": "CONVERGED_OPTIMAL"})["status"] == "CONVERGED_OPTIMAL"
    eng_checks = [
        _sh_engine._map_rsi_status("ABORT_MAX", 0, 0.0, False),
        _sh_engine._map_rsi_status("OTHER", 0, 0.0, False),
        _sh_engine._record_gates_ok({"g_hard": True}),
        _sh_engine._record_gates_ok({"q_v2": 90.0}),
        _sh_engine._parse_rsi_record_dict("   "),
        _sh_engine._parse_rsi_record_dict("[1]"),
        _sh_engine._parse_rsi_record_dict("{bad"),
    ]
    assert eng_checks == ["ABORTED_OSCILLATION", "REFINING", False, False, None, None, None]

    tel_dir = tmp_path / "nk_tracking"
    tel_dir.mkdir()
    (tel_dir / "rsi_telemetry.jsonl").write_text('{"status": "CONVERGED_OPTIMAL", "verdict": "CONVERGED_OPTIMAL"}\n', encoding="utf-8")
    assert _sh_engine._read_rsi_state_dict(tmp_path, tmp_path)["status"] == "CONVERGED_OPTIMAL"
    assert "tok_abc_12345" not in str(_sh_engine._redact_obj_strings({"api_key": "secret123", "msg": "Bearer tok_abc_12345"}))

    rep = tel_dir / "reports"
    rep.mkdir()
    (rep / "IB-20261128-ABC123.md").write_text("# Brief\nGoal: Do X\n", encoding="utf-8")
    assert _sh_engine._find_latest_brief_id(rep) == "IB-20261128-ABC123"
    assert _sh_engine._read_brief_file_meta(rep, "IB-20261128-ABC123")[0] is not None
    reqs = _sh_engine._normalize_requirements_list([{"req_id": "R1", "text": "Req one"}], "", "M1")
    _, _, _, out_reqs = _sh_engine._resolve_brief_and_requirements(tmp_path, None, "c1", "sha", [{"req_id": "R1", "text": "Req 1"}], "prompt", "M1", mode="PASSIVE_STANDBY")
    assert len(reqs) == 1 and reqs[0]["req_id"].startswith("R") and len(out_reqs) == 1


@pytest.mark.fast
def test_c063_handoff_engine_turn_milestone_and_serialize(tmp_path: Path) -> None:
    """Copre handoff_engine: turn/milestone da anchor, fallback, errori brief/mode e serialize_handoff_v2."""
    anc_dir = tmp_path / "nk_tracking" / "anchor"
    anc_dir.mkdir(parents=True)
    (anc_dir / "session_anchor.jsonl").write_text(
        json.dumps({"event": "fsm_checkpoint", "conversation_id": "c1", "turn": 3, "state_sha256": "s1"}) + "\n"
        + json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-PROMO", "timestamp": 1_800_000_000}) + "\n",
        encoding="utf-8",
    )
    assert _sh_engine._resolve_turn_from_global_anchor(tmp_path, "c1", "ACTIVE_FSM", "s1") == 3
    assert _sh_engine._prefer_newer_promo(tmp_path, "M-OLD", 10) == "M-PROMO"
    assert _sh_engine._resolve_turn_and_milestone(tmp_path, "c1", "ACTIVE_FSM", "s1", {"patch_notes_head": {}}, {}, None, None)[:3] == (3, "TURN_3", "M-PROMO")

    assert _sh_engine._extract_matching_global_turn({"conversation_id": "other", "turn": 2}, "c1", "ACTIVE_CONTINUATION", "s1") == 0
    assert _sh_engine._extract_matching_global_turn({"conversation_id": "c1", "turn": True}, "c1", "ACTIVE_CONTINUATION", "s1") == 0
    assert _sh_engine._resolve_milestone_from_promo_or_pn(tmp_path, {"patch_notes_head": {"first_section_title": "[V9.9] Title"}}, {"milestone": "M-LAT", "timestamp": 2_000_000_000}) == "M-LAT"
    assert _sh_engine._norm_target_repos(None, "DemoProj") == ["DemoProj"]

    (tmp_path / "scripts").mkdir()
    (tmp_path / ".agents").mkdir()
    with pytest.raises(ValueError):
        _sh_engine.serialize_handoff_v2(tmp_path, tmp_path, mode="BAD_MODE")
    with pytest.raises(ValueError):
        _sh_engine._resolve_brief_and_requirements(tmp_path, "BAD-BRIEF", "c1", "sha", None, None, "M1")
    out = _sh_engine.serialize_handoff_v2(tmp_path, tmp_path, mode="ACTIVE_CONTINUATION", conversation_id="c-v2", requirements=[{"req_id": "R1", "text": "Req A"}])
    assert "envelope" in out and "NK-HANDOFF-V2" in out["compiled_markdown"]


def _assert_qbm_lock_targets(ws_res: Path, ext_dir: Path) -> None:
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(ws_res / ".agents" / "plugins" / "nk-gate")
        assert _qbm_const._resolve_lock_target_for_ws("governance_lock.json", ws_res, "../scripts") == (ws_res / "scripts").resolve()
        assert _qbm_const._resolve_lock_target_for_ws("tensor_rsi_lock.json", ws_res, "../nk_genome/configs/tensor_rsi") == (ws_res / "nk_genome" / "configs" / "tensor_rsi").resolve()
        assert _qbm_const._resolve_lock_target_for_ws("custom.json", ws_res, "..", ws_res / "tests") == ws_res
        assert _qbm_const._resolve_lock_target_for_ws("custom.json", ws_res, str(ext_dir), ws_res / "tests") == ws_res / "tests"
        assert _qbm_const._resolve_lock_target_for_ws("custom.json", ws_res, "../missing_dir", ws_res / "tests") == ws_res / "tests"
        assert _qbm_const._resolve_lock_target_for_ws("custom.json", ws_res, "scripts", ws_res / "tests") == (ws_res / "scripts").resolve()
        assert _qbm_const._resolve_lock_target_for_ws("custom.json", ws_res, "C:/other/nk_genome/configs/tensor_rsi", ws_res / "tests") == (ws_res / "nk_genome" / "configs" / "tensor_rsi").resolve()


@pytest.mark.fast
def test_c067_qbm_constants_floors_and_oracle_helpers(tmp_path: Path) -> None:
    """Copre qbm.constants: baseline IO, floor, oracle entry, combined SHA, target lock e untracked."""
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    bp.parent.mkdir(parents=True)
    bp.write_text(json.dumps(_qbm_const.create_default_baseline("Demo", {**_make_qbm_12_metrics(100), "per_grid_counts": {"G1": 1}, "mutation_kill_rate": 99.0})), encoding="utf-8")
    miss_b = _qbm_const.load_baseline(str(tmp_path / "missing_qbm.json"))
    bad_b = tmp_path / "bad_list_b.json"
    bad_b.write_text("[1]", encoding="utf-8")
    with pytest.raises(ValueError):
        _qbm_const.load_baseline(str(bad_b))
    qbm_checks = [
        miss_b is None,
        _qbm_const._strip_staging_base(tmp_path / ".staging" / "lanes" / "l1" / "nk_tracking" / "b.json") == tmp_path.resolve(),
        _qbm_const.resolve_effective_floors(str(bp), _make_qbm_12_metrics(100))[0] >= 1,
        _qbm_const.extract_baseline_metrics_v1_fallback({"tests_total": 12, "history": [], "custom_bad": "str"})["tests_total"],
    ]
    assert qbm_checks == [True, True, True, 12]

    target = tmp_path / "mod.py"
    target.write_text("x = 1\n", encoding="utf-8")
    good_sha = hashlib.sha256(b"x = 1\n").hexdigest()
    cur_map: Dict[str, str] = {}
    assert _qbm_const._check_single_oracle_entry(tmp_path, tmp_path, "mod.py", good_sha, {"mod.py": good_sha}, {}, cur_map) is None
    assert cur_map["mod.py"] == good_sha
    assert _qbm_const._check_single_oracle_entry(tmp_path, tmp_path, "mod.py", "0" * 64, {"mod.py": "0" * 64}, {}, {}) is not None
    comb = hashlib.sha256(json.dumps({"mod.py": good_sha}, sort_keys=True).encode()).hexdigest()
    assert _qbm_const._collect_lock_items({"files": {"mod.py": good_sha}}) == [("mod.py", good_sha)]
    assert _qbm_const._check_combined_lock_sha({"combined_sha256": comb}, {"mod.py": good_sha}, {"mod.py": good_sha}, False) is None
    assert _qbm_const._check_combined_lock_sha({"combined_sha256": "dead"}, {"mod.py": good_sha}, {"mod.py": good_sha}, False) is not None

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
    (tmp_path / "tests" / "test_b.py").write_text("def test_y(): pass\n", encoding="utf-8")
    lk = tmp_path / "tests_lock.json"
    lk.write_text(json.dumps({"files": {"test_a.py": "a"}}), encoding="utf-8")
    assert _qbm_const._resolve_lock_target_for_ws("tests_lock.json", tmp_path, "", tmp_path / "tests") == tmp_path / "tests"
    assert len(_qbm_const._check_untracked_oracle_files(lk, {"files": {"test_a.py": "a"}}, tmp_path, tmp_path / "tests")) == 1
    ws_res, ext_dir = (tmp_path / "ws_lock").resolve(), (tmp_path / "ext_outside").resolve()
    for d in (ws_res / "nk_tracking", ws_res / "scripts", ws_res / "tests", ws_res / "nk_genome" / "configs" / "tensor_rsi", ws_res / ".agents" / "plugins" / "nk-gate", ext_dir):
        d.mkdir(parents=True)
    _assert_qbm_lock_targets(ws_res, ext_dir)


@pytest.mark.fast
def test_c067_qbm_bench_overlay_cov_and_targets(tmp_path: Path) -> None:
    """Copre benchmark_runner: overlay collectors, skills count, coverage JSON, junit, targets, counts e format."""
    (tmp_path / ".agents" / "skills" / "sk1").mkdir(parents=True)
    (tmp_path / ".agents" / "skills" / "sk1" / "SKILL.md").write_text("# sk1\n", encoding="utf-8")
    (tmp_path / ".staging" / ".agents" / "skills" / "sk2").mkdir(parents=True)
    (tmp_path / ".staging" / ".agents" / "skills" / "sk2" / "SKILL.md").write_text("# sk2\n", encoding="utf-8")
    assert (
        _qbm_bench._count_live_skills_overlay(tmp_path, set()),
        _qbm_bench._count_live_skills_overlay(tmp_path, {".agents/skills/sk1/SKILL.md"}, include_staging=False),
    ) == (2, 0)

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a(): pass\n", encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "s1.py").write_text("x = 1\n", encoding="utf-8")
    assert "test_a.py" in _qbm_bench._collect_overlay_tests(tmp_path, set())
    assert "scripts/s1.py" in _qbm_bench._collect_overlay_py_scripts(tmp_path, None, set())
    assert _qbm_bench._measure_live_sast_violations(tmp_path, set()) == 0

    cov = tmp_path / "cov.json"
    cov.write_text(json.dumps({"totals": {"percent_statements_covered": 81.2, "percent_branches_covered": 72.4, "percent_covered": 77.5}}), encoding="utf-8")
    ext = _qbm_bench._extract_coverage_totals(cov)
    assert (ext["statement_coverage_pct"], ext["true_branch_coverage_pct"]) == (81.2, 72.4)
    assert _qbm_bench._extract_coverage_totals(tmp_path / "no.json") == {}

    jx = tmp_path / "junit.xml"
    jx.write_text('<testsuites time="1.23"></testsuites>', encoding="utf-8")
    assert _qbm_bench._extract_junit_wall_s(jx, 9.0) == 1.23
    cwd, tgts = _qbm_bench._prepare_qbm_targets(tmp_path, None, {"a.py": tmp_path / "tests" / "a.py"}, {}, include_staging=False)
    assert (cwd, tgts) == (tmp_path, [str(tmp_path / "tests")])

    c_ok = _qbm_bench._compute_qbm_counts({"passed": 10, "failed": 0, "skipped": 1, "xfailed": 2, "deselected": 1}, rc=1)
    c_err = _qbm_bench._compute_qbm_counts({"passed": 0, "failed": 0, "errors": 2}, rc=2)
    c_zero = _qbm_bench._compute_qbm_counts({"passed": 0, "failed": 0, "errors": 0}, rc=1)
    fmt = _qbm_bench._format_qbm_live_result({"passed": 10}, {"statement_coverage_pct": 85.0}, 0.5, 0, 11, 0)
    bench_got = (
        c_ok[0], c_ok[1], c_ok[2], c_ok[5], c_err[1], c_zero[1],
        fmt["unit_tests_passed"], fmt["statement_coverage_pct"], fmt["sast_critical_violations"],
    )
    assert bench_got == (10, 1, 3, 15, 2, 1, 10, 85.0, 0)


@pytest.mark.fast
def test_c067_qbm_ratchet_sanitize_gates_and_recalibrate(tmp_path: Path) -> None:
    """Copre ratchet_core: sanitize/bounds, check_baseline_compliance, gate e update/recalibrate."""
    san = _ratchet_core._sanitize_and_expand_metrics({"unit_tests_total": 20, "pass_rate_pct": 95.0, "_recalibrated": True})
    assert san["unit_tests_pass_pct"] == 95.0 and "_recalibrated" not in san
    miss = _ratchet_core._collect_missing_required_metrics({"total_golden_tests": {"current": 10}, "unit_tests_passed": {"current": 10}}, {"total_golden_tests": 10})
    assert any(item["metric"] == "unit_tests_passed" for item in miss)
    assert _ratchet_core._eval_bounded_grid_count("total_golden_tests", 5, 10) is not None
    assert len(_ratchet_core._eval_per_grid_bounds({"per_grid_counts": {"G4": 200}})) == 1

    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    bad = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(100, 70.0, 70.0, 60.0))
    ok = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    assert (bad["verdict"], ok["verdict"]) == ("FAIL", "PASS")
    assert _ratchet_core._check_zero_fail_and_skip(1, 0) is not None
    assert _ratchet_core._validate_legitimate_update_gate(_make_qbm_12_metrics(10), min_floor=20) is not None

    up = _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(105, 91.0, 91.0, 81.0), reason="w3")
    rec = _ratchet_core.recalibrate_baseline(str(bp), target_golden_tests=105, pytest_duration_s=4.0, combined_coverage_pct=91.0, statement_coverage_pct=91.0, true_branch_coverage_pct=81.0, reason="w3")
    assert (up["status"], rec["status"]) == ("UPDATED", "UPDATED")


@pytest.mark.fast
def test_g6_fast_transcript_cursor_format_and_eval_edges() -> None:
    """[C-063] Copre rami puri in-memory di transcript_cursor (_format_safe_capsule_lines, _format_scalar_ts, _eval_transcript_line*)."""
    assert _tr_cursor._format_safe_capsule_lines(["", "   "]) == "{}"
    assert _tr_cursor._format_safe_capsule_lines(["x" * 300], max_chars=50) == "{}"

    ts_cases = (
        (0, ""), (-5, ""), (1e25, ""), (12345, "1970-01-01T03:25:45+00:00"),
        ("  2026-11-29T00:00:00Z  ", "2026-11-29T00:00:00Z"),
    )
    for raw_ts, exp in ts_cases:
        assert _tr_cursor._format_scalar_ts(raw_ts) == exp

    ev_empty = _tr_cursor._eval_transcript_line(b"   ")
    ev_bad = _tr_cursor._eval_transcript_line(b"{bad_json")
    ev_list = _tr_cursor._eval_transcript_line_full(b"[1, 2]")
    ev_role = _tr_cursor._eval_transcript_line_full(b'{"role": "user", "timestamp": "2026-11-29T01:00:00Z"}')
    assert (ev_empty, ev_bad, ev_list[1], ev_role[3]) == (("", False, None), ("{bad_json", False, None), False, "2026-11-29T01:00:00Z")


@pytest.mark.fast
def test_g6_fast_tt_constants_tools_and_classify_edges() -> None:
    """[C-065] Copre rami puri in-memory di nk_transcript_tools.constants."""
    from _internal import nk_transcript_tools as tt_c

    assert (tt_c.clean_tool_path(None), tt_c.clean_tool_path('"a/b.py"')) == ("", "a/b.py")
    assert (tt_c.clean_tool_str(None), tt_c.clean_tool_str('"hello"'), tt_c.clean_tool_str("'hi'"), tt_c.clean_tool_str('"bad')) == ("", "hello", "hi", '"bad')
    assert tt_c.extract_tool_args({"arguments": '{"Path": "a.py"}'}) == {"Path": "a.py"}
    assert tt_c.extract_tool_args({"arguments": "{bad"}) == {}
    assert tt_c._extract_call_id({"tool_result": {"call_id": "c_nest"}}) == "c_nest"
    assert tt_c._extract_call_id({"tool_results": [{"id": "c_list"}]}) == "c_list"
    pending = [{"id": "c1"}, {"id": "c2"}]
    assert tt_c._pop_correlated_tool_call(pending, {"call_id": "c2"})["id"] == "c2"
    cls_checks = [
        tt_c._pop_correlated_tool_call(pending, {}).get("id"),
        tt_c._pop_correlated_tool_call([], {}),
        tt_c.classify_transcript_record({"source": "MODEL", "content": "Showing lines 1-5 of 10"}),
        tt_c.classify_transcript_record({"output": "ok"}),
        tt_c.classify_transcript_record({"type": "USER_INPUT"}),
        tt_c.classify_transcript_record({"source": "AGENT"}),
        tt_c.extract_command_exit_code("exited with code 2", correlated_tool="run_command"),
        tt_c.extract_command_exit_code('"returncode": 0', correlated_tool="write_file"),
        tt_c.extract_command_exit_code('"exit_code": 3'),
    ]
    assert cls_checks == ["c1", {}, "TOOL", "TOOL", "USER", "OTHER", 2, None, 3]

    import tempfile
    from _internal.nk_transcript_tools import locate_and_compliance as tt_lc

    with tempfile.TemporaryDirectory() as td:
        tr = Path(td) / "comp.jsonl"
        recs = [
            {"source": "MODEL", "tool_calls": [{"name": "ask_question", "arguments": {}}]},
            {"source": "MODEL", "content": "Specchio concettuale", "tool_calls": [{"name": "ask_question", "arguments": {}}, {"name": "manage_task", "arguments": {"Action": "status"}}, {"name": "manage_task", "arguments": {"Action": "status"}}, {"name": "send_message", "arguments": {"Message": "x" * 1900}}, {"name": "invoke_subagent", "arguments": {}}, {"name": "write_file", "arguments": {"Path": "NK Proget/Online/a.py"}}, {"name": "run_command", "arguments": {"CommandLine": "git commit -m x NK Proget/Online/a.py"}}]},
            {"source": "MODEL", "tool_calls": [{"name": "write_file"}] * 4},
        ]
        tr.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
        comp_ok = tt_lc.analyze_compliance(tr)
        comp_miss = tt_lc.analyze_compliance(Path(td) / "none.jsonl")
    lc_checks = [
        tt_lc._is_unstage_file_write_target("NK Proget/Online/x.py", (".staging",)),
        tt_lc._is_unstage_external_cmd_write("Set-Content NK Proget/Locale/App/a.py x"),
        tt_lc._is_unstage_external_cmd_write("pytest NK Proget/Locale/App/a.py"),
        comp_miss["passed"],
        comp_ok["polling_list_calls"] >= 1,
        comp_ok["silent_l0_ask_question_calls"] >= 1,
        comp_ok["oversized_swarm_messages"] >= 1,
        comp_ok["write_burst_steps"] >= 1,
    ]
    assert lc_checks == [True, True, False, False, True, True, True, True]


@pytest.mark.fast
def test_g6_fast_qbm_constants_and_ratchet_sanitize_edges() -> None:
    """[C-066] [C-067] Copre rami puri in-memory di qbm constants, ratchet_core e recalibrate_helpers."""
    bad_nf = _qbm_const.find_non_finite_metric_keys({"a": {"x": float("nan")}, "b": [1.0, {"y": float("inf")}, float("-inf")]})
    assert bad_nf == ["a.x", "b[1].y", "b[2]"]
    assert _qbm_const._extract_numeric_metric({"m": {"value": True}, "n": float("nan")}, "m", "n") is None
    assert _qbm_const._normalize_baseline_entry("failed_tests", 0)["direction"] == "lower_is_better"

    entry: Dict[str, Any] = {"value": 90.0, "threshold_min": 88.0}
    _ratchet_core._sync_recalibrated_threshold_min(entry, "combined_coverage_pct", 86.0, 85.0, 75.0)
    assert entry["threshold_min"] == 85.0
    _ratchet_core._ratchet_up_threshold_min(entry, "combined_coverage_pct", 92.0)
    _ratchet_core._ratchet_up_threshold_min(entry, "combined_coverage_pct", True)
    assert entry["threshold_min"] == 92.0
    assert _ratchet_core._authorize_ratchet_down_governance(True, "r", "", True)["status"] == "REJECTED"

    eff_ok = {"total_golden_tests": 600, "unit_tests_passed": 600, "pass_rate_pct": 100.0, "failed_tests": 0, "tests_skipped": 0, "pytest_duration_s": 5.0, "combined_coverage_pct": 85.0, "statement_coverage_pct": 85.0, "true_branch_coverage_pct": 75.0}
    for k, v, exp in (
        ("skills_audited", 1.0, True),
        ("pytest_duration_s", 5.0, True),
        ("total_golden_tests", 600, True),
        ("true_branch_coverage_pct", 76.0, True),
        ("unknown_key", 1.0, False),
        ("combined_coverage_pct", float("nan"), False),
    ):
        assert _recal_helpers._allows_authorized_ratchet_down(k, v, eff_ok, min_tests_floor=500, min_comb_floor=80.0, min_branch_floor=70.0) is exp
    assert _recal_helpers._has_passing_rate_and_zeros({"pass_rate_pct": 99.0}) is False
    assert _recal_helpers._build_and_apply_recalibration("missing.json", float("nan"), False, None, None)["status"] == "REJECTED"  # type: ignore[arg-type]
    assert _recal_helpers._build_and_apply_recalibration("missing.json", 600, False, 9999.0, None)["status"] == "REJECTED"

    from _internal.quality_baseline_manager import ratchet_helpers as _rh

    exp_gt = _ratchet_core._sanitize_and_expand_metrics({"unit_tests_passed": 68, "total_golden_tests": 68, "pass_rate_pct": 100.0})
    rh_checks = [
        [exp_gt["unit_tests_passed"], exp_gt["total_golden_tests"], exp_gt["unit_tests_pass_pct"]],
        "diff_mutation_kill_rate" in _ratchet_core._required_keys_for_eval({}, {"mutation_active": True}),
        _rh._has_valid_coverage_duration({"pytest_coverage_duration_s": 5.0}),
        _rh._eval_coverage_duration_bound({"pytest_coverage_duration_s": float("nan")})[0]["error_code"],
        len(_rh._eval_coverage_duration_bound({"pytest_coverage_duration_s": 9999.0})),
    ]
    assert rh_checks == [[68, 68, 100.0], True, True, "NON_FINITE_METRIC", 1]


@pytest.mark.fast
def test_g6_fast_temp_gc_and_wal_hygiene(tmp_path: Path) -> None:
    """[C-065] Copre preflight temp_gc e preflight_wal su directory sintetiche."""
    from _internal.nk_session_bootstrap import preflight as tgc, wal_hygiene as wh

    old_ts = 100.0
    base_d = tmp_path / "nk_nvme_base_cache" / "old_h12"
    base_d.mkdir(parents=True)
    os.utime(base_d, (old_ts, old_ts))
    (tmp_path / "nk_2pc_journal_1" / "active_batches").mkdir(parents=True)
    sb1 = tmp_path / "nk_sandbox_old"
    sb1.mkdir()
    os.utime(sb1, (old_ts, old_ts))
    diag = tmp_path / "nk_diagnostics"
    diag.mkdir()
    (diag / "old.log").write_text("x", encoding="utf-8")
    os.utime(diag / "old.log", (old_ts, old_ts))
    assert tgc._gc_dir_prefixes(tmp_path / "nk_nvme_base_cache", 200.0, skip_names=set()) == ["old_h12"]
    assert tgc._gc_dir_prefixes(tmp_path, 200.0, prefix="nk_2pc_journal_", remove_empty=True) == ["nk_2pc_journal_1"]
    assert tgc._gc_dir_prefixes(tmp_path, 200.0, prefix="nk_sandbox_") == ["nk_sandbox_old"]
    assert tgc._gc_diagnostics(tmp_path, "active12", 200.0, keep_recent=0) == ["old.log"]
    w_dir = tmp_path / ".wal"
    w_dir.mkdir()
    wf_ok, wf_bad, wf_jl = w_dir / "a.wal", w_dir / "b.wal", w_dir / "c.wal_2pc.jsonl"
    wf_ok.write_text('{"state": "COMMITTED"}', encoding="utf-8")
    wf_bad.write_text("{broken", encoding="utf-8")
    wf_jl.write_text('{"state": "PREPARE"}\n{"state": "COMMITTED"}\n', encoding="utf-8")
    assert (wh.is_committed_wal(wf_ok), wh.is_committed_wal(wf_bad), wh.is_committed_wal(wf_jl)) == (True, False, True)
    assert wh.is_committed_wal(w_dir / "missing.wal") is False
    (w_dir / "quarantine").mkdir()
    assert wh._quarantine_or_remove_wal(wf_bad, w_dir / "quarantine", True, 1, 0) == (True, True)
    assert (wh.safe_remove_file(w_dir / "no_file.wal"), wh.safe_remove_dir(w_dir)) == (True, True)


@pytest.mark.fast
def test_g6_fast_shell_utils_write_rules_and_tas_dict() -> None:
    """[C-065] Copre shell_utils e extract_pytest_metrics_from_dict."""
    import _internal.nk_common as su
    from _internal.nk_common import tas_ssot_io as tas

    hs = lambda s, i, _n: (i + 5) if s[i : i + 2] == "@'" else None
    for cmd, exp in (("", []), ("echo 'a''b'; ls || pwd && whoami", ["echo 'a''b'", "ls", "pwd", "whoami"]), ('echo "a\\"b"; c', ['echo "a\\"b"', "c"]), ('echo "' + chr(92), ['echo "' + chr(92)])):
        assert su.split_shell_segments(cmd) == exp
    assert su.split_shell_segments('echo "a`"b"; c', ps_backtick_in_double=True) == ['echo "a`"b"', "c"]
    assert su.split_shell_segments("cmd 2>&1 & tail", split_single_ampersand=True) == ["cmd 2>&1", "& tail"]
    assert su.split_shell_segments("@'hi'; next", here_string_consumer=hs) == ["@'hi'", "next"]
    pm = tas.extract_pytest_metrics_from_dict(
        {"metrics": {"passed": 5, "failed": 1, "errors": 2, "skipped": 1, "xfailed": 1, "deselected": 2}, "coverage": {"statement_coverage_pct": 91.0}}
    )
    assert (pm["passed"], pm["failed"], pm["total"], pm["xfailed"], pm["deselected"]) == (5, 3, 9, 1, 2)


@pytest.mark.fast
def test_g6_fast_rsi_cli_and_telemetry_chain(tmp_path: Path) -> None:
    """[C-065] Copre rsi_convergence_engine.cli e loop_and_cove telemetria/regression."""
    from _internal import rsi_convergence_engine as rc
    from _internal.rsi_convergence_engine import engine as rsi_cli, profiles as lah, loop_and_cove as rl

    bad_j, list_j = tmp_path / "bad.json", tmp_path / "list.json"
    bad_j.write_text("{", encoding="utf-8")
    list_j.write_text("[]", encoding="utf-8")
    for p_bad in (tmp_path / "miss.json", bad_j, list_j):
        with pytest.raises(ValueError):
            rsi_cli._load_cli_test_report(str(p_bad))

    class _Eng:
        def __init__(self, **_k: object) -> None:
            self.telemetry_path = tmp_path / "tel.jsonl"
        def run_vibe_check(self, **_k: object) -> dict[str, object]:
            return {"status": "VIBE_STATIC_PASS", "passed": True, "delta_k": 0, "fitness_q": 100.0, "elapsed_ms": 1.0, "violations": []}
        def verify_ecosystem(self, **_k: object) -> dict[str, object]:
            return {"status": "UNMEASURED", "passed": False, "profile": "code_rsi", "delta_k": 0, "fitness_q": 0.0, "violations": ["u"]}
        def _compute_record_hash(self, d: dict[str, Any]) -> str:
            return rl.compute_record_hash_impl(d)
        def _get_last_telemetry_hash(self) -> str:
            return rl.get_last_telemetry_hash_impl(self)

    assert rsi_cli.run_rsi_cli_impl(_Eng, ["--vibe-check", str(tmp_path), "--json"]) == 0
    with pytest.MonkeyPatch.context() as mp_h:
        mp_h.setenv("NK_HOLDOUT_DIR", str(tmp_path / "empty_holdout"))
        assert rsi_cli.run_rsi_cli_impl(_Eng, ["--verify-canary", "--root", str(tmp_path)]) == 1
    assert rsi_cli.run_rsi_cli_impl(_Eng, ["--test-report", str(bad_j), "--root", str(tmp_path), "--json"]) == 1
    eng = _Eng()
    assert lah.verify_telemetry_chain_locked(eng.telemetry_path, tmp_path, eng._compute_record_hash)[0] is True
    rec = rl.append_telemetry_record_impl(eng, rc.RSIIterationRecord(iteration=0, defects=rc.RSIDefectVector(tests_passed=2, tests_total=2)))
    assert (lah.verify_telemetry_chain_locked(eng.telemetry_path, tmp_path, eng._compute_record_hash)[:2], rec.prev_hash == "0" * 64) == ((True, 1), True)
    bad_p = tmp_path / "tamper.jsonl"
    bad_p.write_text(json.dumps({**rec.model_dump(exclude_none=True), "record_hash": "f" * 64}) + "\n", encoding="utf-8")
    assert lah.verify_telemetry_chain_locked(bad_p, tmp_path, eng._compute_record_hash)[0] is False
    v_ok, v_drop = rc.RSIDefectVector(tests_passed=40, tests_total=40), rc.RSIDefectVector(tests_passed=35, tests_total=35)
    assert rl.check_hard_gate_regression_impl(v_ok, v_drop, allow_compaction=True)[0] is False
    assert rl.check_hard_gate_regression_impl(v_ok, rc.RSIDefectVector(tests_passed=10, tests_total=10))[0] is True
    assert rl.check_hard_gate_regression_impl(rc.RSIDefectVector(tests_failed=1), rc.RSIDefectVector(tests_failed=1), strict_monotonic=True)[0] is True


@pytest.mark.fast
def test_g6_fast_rsi_vibe_and_gt14_runners(tmp_path: Path) -> None:
    """[C-065] Copre benchmark_and_vibe (mojibake/frontend/strict) e gt14_probe_runners."""
    from _internal.rsi_convergence_engine import loop_and_cove as bv, engine as re_mod, gt14_probes as gr

    ws = tmp_path / "ws_v2"
    (ws / ".staging" / "scripts" / "schemas").mkdir(parents=True)
    (ws / ".agents" / "skills" / "s1").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "schemas" / "s.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "ok.py").write_text("def broken(:\n", encoding="utf-8")
    (ws / ".staging" / "bad.tsx").write_text("eval('1');\n", encoding="utf-8")
    (ws / ".staging" / "moji.txt").write_text("bad\ufffdchar", encoding="utf-8")
    (ws / ".agents" / "skills" / "s1" / "SKILL.md").write_text(" ".join(["parola"] * 35) + ".\n", encoding="utf-8")
    (ws / "tests").mkdir()
    (ws / "tests" / "test_g5_fast.py").write_text("", encoding="utf-8")
    eng = re_mod.RSIConvergenceEngine(workspace_root=ws)
    st = {"violations": [], "ste100_warnings": [], "sast": 0, "contract": 0, "drift": 0, "semantic": 0, "high": 0, "medium": 0, "low": 0, "qd_ran": False, "fe_ran": False}
    bv._inspect_single_vibe_file(eng, ws / ".staging" / "scripts" / "ok.py", ws, set(), None, st)
    bv._inspect_single_vibe_file(eng, ws / ".staging" / "bad.tsx", ws, set(), None, st)
    bv._inspect_single_vibe_file(eng, ws / ".staging" / "moji.txt", ws, set(), None, st)
    v_res = bv.run_vibe_check_impl(eng, ws, strict_verify=True)
    assert (st["contract"] >= 1, st["fe_ran"], v_res["passed"], len(v_res["ste100_warnings"]) >= 1) == (True, True, False, True)
    qbm_miss = gr._run_quality_baseline_probe(ws, ws / ".staging", {}, None, lambda *_a, **_k: None)
    staged_py = gr._collect_staged_py_files(ws / ".staging", True)
    specs = gr._build_bundle_mutation_specs(ws, ws / ".staging", staged_py, type("_T", (), {"load_manifest": lambda _s, _r: {}, "map_script_to_grid": lambda _s, rel, _m: "G5"})())
    assert (qbm_miss["status"], len(staged_py), specs) == ("MISSING", 2, [("scripts/ok.py", ["tests/test_g5_fast.py"])])


@pytest.mark.fast
def test_g6_fast_preflight_ssot_anchor_and_staging(tmp_path: Path) -> None:
    """[C-066] Copre check_ssot_anchor e check_staging_and_temp in preflight."""
    from _internal.nk_session_bootstrap import preflight as pf, wal_hygiene as cw

    ws = tmp_path / "ws_pf"
    (ws / ".commit_ready").mkdir(parents=True)
    (ws / "nk_tracking" / "handoff" / "stashes").mkdir(parents=True)
    (ws / "nk_tracking" / "handoff" / "stashes" / "a.patch").write_text("p", encoding="utf-8")
    chk = type("_Chk", (), {
        "workspace_root": ws,
        "tracking_dir": ws / "nk_tracking",
        "manifests_dir": ws / "nk_tracking" / "manifests",
        "stashes_dir": ws / "nk_tracking" / "handoff" / "stashes",
        "anchor_file": ws / "nk_tracking" / "session_anchor.jsonl",
    })()
    assert cw.check_ssot_anchor(chk, auto_fix=False)["passed"] is False
    assert cw.check_ssot_anchor(chk, auto_fix=True)["passed"] is True
    chk.anchor_file.write_text('{"a":1}\n\n{"a":1}\n{bad\n', encoding="utf-8")
    (ws / "session_anchor.jsonl").write_text('{"rogue":1}\n', encoding="utf-8")
    assert cw.check_ssot_anchor(chk, auto_fix=False)["passed"] is False
    assert cw.check_ssot_anchor(chk, auto_fix=True)["passed"] is True
    assert not (ws / "session_anchor.jsonl").exists()
    st_res = pf.check_staging_and_temp(chk, auto_fix=False)
    assert (st_res["passed"], len(st_res["cleaned_directories"])) == (False, 2)


@pytest.mark.fast
def test_c091_qbm_coverage_jitter_confined_to_readonly(tmp_path: Path) -> None:
    """[C-090][C-091] Verifica tolleranza jitter 0.05% read-only, blocco update sotto min e floor."""
    from _internal.quality_baseline_manager import ratchet_helpers as rh

    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    bp.parent.mkdir(parents=True)
    assert _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 88.35, 90.75, 82.33))["status"] == "INITIALIZED"
    ro1 = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(100, 88.34, 90.74, 82.32))
    ro5 = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(100, 88.30, 90.70, 82.28))
    ro6 = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(100, 88.29, 90.69, 82.27))
    upd_fail = _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 88.34, 90.74, 82.32))
    upd_ok = _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 88.35, 90.75, 82.33))
    assert (ro1["verdict"], ro5["verdict"], ro6["verdict"]) == ("PASS", "PASS", "FAIL")
    assert (upd_fail["status"], upd_fail["verdict"], upd_ok["status"]) == ("REJECTED", "FAIL", "UPDATED")

    spec = rh._DIRECTION_SPECS["higher_is_better"]
    base_m = {"combined_coverage_pct": {"value": 88.35, "threshold_min": 88.35}}
    assert rh._is_bound_violation("combined_coverage_pct", 88.34, 88.35, spec, "higher_is_better", 85.0, 75.0, allow_coverage_jitter=True) is False
    assert rh._is_bound_violation("combined_coverage_pct", 88.34, 88.35, spec, "higher_is_better", 85.0, 75.0, allow_coverage_jitter=False) is True
    assert len(rh._compare_metric_regressions(base_m, {"combined_coverage_pct": 88.34}, False, allow_coverage_jitter=False)) >= 1
    bp_f = tmp_path / "floor" / "nk_tracking" / "quality_baseline.json"
    bp_f.parent.mkdir(parents=True)
    _qbm_mod.update_baseline_metrics(str(bp_f), _make_qbm_12_metrics(100, 85.00, 85.00, 75.00))
    assert _ratchet_core.check_baseline_compliance(str(bp_f), _make_qbm_12_metrics(100, 84.99, 84.99, 74.99))["verdict"] == "FAIL"


@pytest.mark.fast
def test_c091_qbm_duration_bounds_and_non_numeric_guards(tmp_path: Path) -> None:
    """[C-090][C-091] Verifica rigetto bool/non-numerici, cap 28s/60s e guardie compliance."""
    from _internal.quality_baseline_manager import ratchet_helpers as rh

    baseline = {"skills_audited": {"value": 11, "threshold_min": 11}, "statement_coverage_pct": {"value": 90.0, "threshold_min": 90.0}}
    inv_got = (rh._is_invalid_metric_val("skills_audited", True, baseline), rh._is_invalid_metric_val("skills_audited", False, baseline), rh._is_invalid_metric_val("statement_coverage_pct", "99.9", baseline), rh._is_invalid_metric_val("skills_audited", 11, baseline))
    assert inv_got == (True, True, True, False)
    for mk, bv in (("skills_audited", True), ("skills_audited", False), ("statement_coverage_pct", "99.9")):
        reg = rh._eval_single_regression(mk, bv, baseline, {mk: bv}, allow_ratchet_down=True)
        assert reg is not None and reg.get("error_code") == "NON_FINITE_METRIC"
    ev_ok = (rh._eval_single_regression("skills_audited", 11, baseline, {"skills_audited": 11}, allow_ratchet_down=True), rh._eval_single_regression("statement_coverage_pct", 90.0, baseline, {"statement_coverage_pct": 90.0}, allow_ratchet_down=False))
    assert ev_ok == (None, None)

    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    bp.parent.mkdir(parents=True)
    s_miss = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics())["status"]
    s_nan = _ratchet_core.check_baseline_compliance(str(bp), {"a": float("nan")})["status"]
    bp.write_text("{bad_json", encoding="utf-8")
    s_bad = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics())["status"]
    bp.write_text(json.dumps({"metrics": ["invalid"]}), encoding="utf-8")
    st_got = (s_miss, s_nan, s_bad, _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics())["status"])
    assert st_got == ("MISSING", "ERROR", "ERROR", "ERROR")
    bp.unlink()
    _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(dur=4.2, cov_dur=12.0))
    dir_got = (rh._has_valid_coverage_duration({"pytest_coverage_duration_s": 35.0}), rh._resolve_reg_direction_and_bound("x", {"value": 1, "direction": "unknown"}, 1, {})[1:])
    assert dir_got == (True, (None, None, None))
    bnd_got = (
        rh._resolve_reg_direction_and_bound("pytest_duration_s", {"value": 4.2, "threshold_max": 28.0}, 28.1, {"pytest_coverage_duration_s": 35.0})[2],
        rh._resolve_reg_direction_and_bound("pytest_duration_s", {"value": 4.2, "threshold_max": 28.0}, 35.0, {"pytest_coverage_duration_s": 35.0})[2],
        rh._resolve_reg_direction_and_bound("pytest_coverage_duration_s", {"value": 12.0, "threshold_max": 60.0}, 59.0, {"pytest_coverage_duration_s": 59.0})[2],
    )
    assert bnd_got == (28.0, 60.0, 60.0)
    f_base = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(dur=28.1, cov_dur=35.0))
    p_ok = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(dur=28.0, cov_dur=60.0))
    f_cov = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(dur=28.0, cov_dur=60.1))
    ver_got = (f_base["verdict"], p_ok["verdict"], f_cov["verdict"], any(r.get("metric") == "pytest_duration_s" for r in f_base["regressions"]))
    assert ver_got == ("FAIL", "PASS", "FAIL", True)


@pytest.mark.fast
def test_w0_qbm_schema_v3_bounded_counts_and_upgrade(tmp_path: Path) -> None:
    """[W0][QBM-V3] Verifica schema_version=3 bounded count keys, skills_audited>=1 e v2->v3 ratchet upgrade."""
    from _internal.win32_2pc_engine import guards_ratchet as gr
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError

    ws = tmp_path / "ws_v3"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_g0_p0_fast.py").write_text("# p0\n", encoding="utf-8")
    (ws / "nk_genome" / "configs" / "tensor_rsi").mkdir(parents=True)
    (ws / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json").write_text("{}", encoding="utf-8")
    bp = ws / "nk_tracking" / "quality_baseline.json"
    m_base = {**_make_qbm_12_metrics(tests=684, comb=88.87, stmt=91.28, branch=82.80), "skills_audited": 11}
    _ratchet_core.update_baseline_metrics(str(bp), m_base)
    raw = json.loads(bp.read_text(encoding="utf-8"))
    raw["schema_version"] = 2
    bp.write_text(json.dumps(raw), encoding="utf-8")

    m_prune = {**_make_qbm_12_metrics(tests=580, comb=89.0, stmt=91.3, branch=82.9), "skills_audited": 6}
    stg_v2 = tmp_path / "stg_v2.json"
    stg_v2.write_text(json.dumps({**raw, "schema_version": 2, "metrics": {k: {"value": v} for k, v in m_prune.items()}}), encoding="utf-8")
    stg_v3 = tmp_path / "stg_v3.json"
    stg_v3.write_text(json.dumps({**raw, "schema_version": 3, "metrics": {k: {"value": v} for k, v in m_prune.items()}}), encoding="utf-8")

    with pytest.raises(TwoPhaseCommitError):
        gr._verify_quality_baseline_ratchet(str(bp), str(stg_v2))
    assert gr._verify_quality_baseline_ratchet(str(bp), str(stg_v3))["verdict"] == "PASS"

    raw["schema_version"] = 3
    bp.write_text(json.dumps(raw), encoding="utf-8")
    chk_ok = _ratchet_core.check_baseline_compliance(str(bp), m_prune)["verdict"]
    chk_zero_sk = _ratchet_core.check_baseline_compliance(str(bp), {**m_prune, "skills_audited": 0})["verdict"]
    chk_low_t = _ratchet_core.check_baseline_compliance(str(bp), {**m_prune, "total_golden_tests": 20})["verdict"]
    chk_low_cov = _ratchet_core.check_baseline_compliance(str(bp), {**m_prune, "combined_coverage_pct": 80.0})["verdict"]
    upd_v3 = _ratchet_core.update_baseline_metrics(str(bp), m_prune, reason="w0_prune")
    saved_v3 = json.loads(bp.read_text(encoding="utf-8"))
    assert (chk_ok, chk_zero_sk, chk_low_t, chk_low_cov, upd_v3["status"], saved_v3["schema_version"]) == ("PASS", "FAIL", "FAIL", "FAIL", "UPDATED", 3)


@pytest.mark.fast
def test_c091_qbm_benchmark_measure_base_duration_dual_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-090][C-091] Verifica doppia passata measure_live_pytest_metrics con measure_base_duration=True vs False."""
    ws = tmp_path / "ws_bench"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_a.py").write_text("def test_a(): assert True\n", encoding="utf-8")
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"metrics": {"pytest_duration_s": {"value": 9.9}}}), encoding="utf-8")
    calls: List[Tuple[bool, str]] = []

    def _fake_pass(_m: Any, run_cwd: Path, _t: List[str], _e: Dict[str, str], with_cov: bool, _p: bool, _s: Any) -> Any:
        calls.append((with_cov, str(run_cwd)))
        if with_cov:
            return {"passed": 2, "failed": 0}, {"statement_coverage_pct": 95.0, "true_branch_coverage_pct": 90.0, "combined_coverage_pct": 93.0}, 14.5, 0
        return {"passed": 2, "failed": 0}, {}, 3.2, 0

    monkeypatch.setattr(_qbm_bench, "is_temp_workspace", lambda _p: True)
    monkeypatch.setattr(_qbm_bench, "_run_qbm_pass", _fake_pass)
    dual = _qbm_bench.measure_live_pytest_metrics(ws, with_coverage=True, measure_base_duration=True, include_staging=False, no_cache=True)
    assert calls == [(True, str(ws)), (False, str(ws))]
    assert (dual["pytest_duration_s"], dual["pytest_coverage_duration_s"], dual["pass_rate_pct"]) == (3.2, 14.5, 100.0)
    calls.clear()
    single = _qbm_bench.measure_live_pytest_metrics(ws, with_coverage=True, measure_base_duration=False, include_staging=False, no_cache=True)
    assert calls == [(True, str(ws))]
    assert (single["pytest_duration_s"], single["pytest_coverage_duration_s"]) == (9.9, 14.5)


@pytest.mark.fast
def test_c091_qbm_benchmark_base_pass_failure_and_cache_ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-090][C-091] Verifica propagazione fallimento base pass, _run_qbm_pass, strip staging e cache key."""
    ws = tmp_path / "ws_fail"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_a.py").write_text("def test_a(): assert True\n", encoding="utf-8")
    mir_ws = tmp_path / "mir_root" / "NK_Hub"
    (mir_ws / ".staging" / "x").mkdir(parents=True)
    k_f, sha_f = _qbm_bench._build_qbm_cache_ctx(ws, ws / ".staging", None, False, True, {"test_a.py": ws / "tests" / "test_a.py"}, 0, 0, False, measure_base_duration=False)
    k_t, _ = _qbm_bench._build_qbm_cache_ctx(ws, ws / ".staging", None, False, True, {"test_a.py": ws / "tests" / "test_a.py"}, 0, 0, False, measure_base_duration=True)
    assert k_f and k_t and k_f != k_t and sha_f == ""
    stripped: List[bool] = []
    orig_strip = _qbm_bench._strip_mirror_staging_for_prod

    def _spy_strip(p: Any) -> None:
        orig_strip(p)
        stripped.append(not (p / ".staging" / "x").exists() and (p / ".staging" / ".gitkeep").is_file())

    monkeypatch.setattr(_qbm_bench, "is_temp_workspace", lambda _p: False)
    monkeypatch.setattr(_qbm_bench, "mirror_workspace_to_nvme", lambda *_a, **_k: mir_ws)
    monkeypatch.setattr(_qbm_bench, "_strip_mirror_staging_for_prod", _spy_strip)
    monkeypatch.setattr(_qbm_bench, "_prepare_qbm_targets", lambda *_a, **_k: (ws, ["tests"]))

    def _fake_single(_c: Path, _t: List[str], _e: Dict[str, str], with_cov: bool, _s: Any) -> Any:
        return ({"passed": 4, "failed": 0}, {"true_branch_coverage_pct": 88.0}, 12.0, 0) if with_cov else ({"passed": 3, "failed": 1}, {}, 2.1, 1)

    monkeypatch.setattr(_qbm_bench, "_run_qbm_single_nvme", _fake_single)
    monkeypatch.setattr(_qbm_bench, "_run_qbm_parallel_nvme", lambda *_a: ({"passed": 5}, {"true_branch_coverage_pct": 99.0}, 1.1, 0))
    res_fail = _qbm_bench.measure_live_pytest_metrics(ws, with_coverage=True, measure_base_duration=True, include_staging=False, no_cache=True)
    assert stripped == [True]
    assert (res_fail["failed_tests"], res_fail["unit_tests_passed"], res_fail["pytest_duration_s"], res_fail["pytest_coverage_duration_s"]) == (1, 3, 2.1, 12.0)
    assert res_fail["pass_rate_pct"] < 100.0
    par_hit = _qbm_bench._run_qbm_pass(ws, ws, ["tests"], {}, True, True, _qbm_bench.subprocess)
    no_mir = _qbm_bench._run_qbm_pass(None, ws, ["tests"], {}, False, True, _qbm_bench.subprocess)
    assert (par_hit[0]["passed"], par_hit[2], no_mir[0]["passed"], no_mir[2]) == (5, 1.1, 3, 2.1)


@pytest.mark.fast
def test_c091_qbm_cli_measure_base_duration_forwarding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-090][C-091] Verifica forwarding measure_base_duration in qbm.cli._call_measure_live."""
    assert (_qbm_cli._should_measure_base_duration("update"), _qbm_cli._should_measure_base_duration("recalibrate"), _qbm_cli._should_measure_base_duration("check")) == (True, True, False)
    r_all = _qbm_cli._call_measure_live(lambda ws, with_coverage=False, lane_id=None, include_staging=False, measure_base_duration=False: {"lane": lane_id, "stg": include_staging, "mb": measure_base_duration}, tmp_path, True, lane_id="L1", include_staging=True, measure_base_duration=True)
    r_var = _qbm_cli._call_measure_live(lambda ws, **kw: kw, tmp_path, True, lane_id=None, include_staging=True, measure_base_duration=True)
    r_min = _qbm_cli._call_measure_live(lambda ws, with_coverage=False: {"ok": with_coverage}, tmp_path, True, lane_id="L1", include_staging=True, measure_base_duration=True)
    assert r_all == {"lane": "L1", "stg": True, "mb": True} and r_min == {"ok": True}
    assert "lane_id" not in r_var and (r_var["include_staging"], r_var["measure_base_duration"]) == (True, True)
    seen: List[Tuple[bool, bool]] = []
    monkeypatch.setattr(_qbm_mod, "measure_live_pytest_metrics", lambda ws_r, with_coverage=False, include_staging=False, measure_base_duration=False: seen.append((with_coverage, measure_base_duration)) or _make_qbm_12_metrics(dur=3.5, cov_dur=11.0))
    monkeypatch.setattr(_qbm_mod, "recalibrate_baseline", lambda *_a, **_k: {"status": "UPDATED", "verdict": "PASS"})
    bp = str(tmp_path / "nk_tracking" / "quality_baseline.json")
    ns_upd = argparse.Namespace(update_json="__LIVE__", metrics_json=None, pos_metrics=None, live_flag=True, with_coverage=True, no_coverage=False, lane_id=None, overlay_staging=False)
    ns_chk = argparse.Namespace(update_json=None, metrics_json=None, pos_metrics=None, live_flag=True, with_coverage=False, no_coverage=False, lane_id=None, overlay_staging=False)
    ns_rec = argparse.Namespace(target_tests=None, live_flag=True, with_coverage=True, no_coverage=False, lane_id=None, overlay_staging=False, allow_ratchet_down=False, reason="r", governance_token=None)
    _qbm_cli._resolve_metrics_for_cli(ns_upd, "update", bp)
    _qbm_cli._resolve_metrics_for_cli(ns_chk, "check", bp)
    rc_rec = _qbm_cli._run_recalibrate_cli(ns_rec, bp)
    capsys.readouterr()
    assert rc_rec == 0 and seen == [(True, True), (True, False), (True, True)]


@pytest.mark.fast
def test_g6_somega_m01_nonce_and_handoff_races(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre M-01 single nonce recalibrate_baseline, memo mutex e protezione swarm CIDs in prune/scanner."""
    gov_auth = importlib.import_module("_internal.win32_2pc_engine.governance_auth")
    tpc_const = importlib.import_module("_internal.win32_2pc_engine.constants")
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "m01.key"))
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "m01_nonces.json"))
    gov_auth.ensure_governance_hmac_key()
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    tok = gov_auth.mint_governance_token("M01 single nonce")
    recal = _ratchet_core.recalibrate_baseline(
        str(bp), target_golden_tests=95, allow_ratchet_down=True,
        pytest_duration_s=4.0, combined_coverage_pct=86.0,
        statement_coverage_pct=86.0, true_branch_coverage_pct=76.0,
        reason="M01 single nonce", governance_token=tok, require_governance_auth=True,
    )
    with pytest.raises(tpc_const.TwoPhaseCommitError):
        gov_auth.verify_governance_token(tok, "M01 single nonce", consume_nonce=True)

    memo_p = tmp_path / "nk_handoff_sha_memo_abc123.json"
    _sh_state._write_handoff_memo_locked(memo_p, {"a.py": [1, 2, "h"]})
    memo_loaded = _sh_state._read_handoff_memo_locked(memo_p)

    ws = tmp_path / "ws_swarm_prune"
    for idx_s, cid in enumerate(("cid_old", "cid_swarm", "cid_new")):
        sdir = ws / "nk_tracking" / "sessions" / cid
        sdir.mkdir(parents=True)
        (sdir / "x.txt").write_text(cid, encoding="utf-8")
        ts = 1_700_000_000.0 + idx_s * 100.0
        os.utime(sdir, (ts, ts))
    (ws / "nk_tracking" / "orch_tree_1.json").write_text(json.dumps({"root_cid": "cid_new", "children": ["cid_swarm"]}), encoding="utf-8")
    removed = _sh_state.prune_session_tracking_dirs(ws, active_conversation_id="cid_new", max_sessions=1)
    cohort = _sh_eco._collect_verified_swarm_cids(ws, {"cid_new"})

    assert (recal["status"], memo_loaded) == ("UPDATED", {"a.py": [1, 2, "h"]})
    assert (removed, (ws / "nk_tracking" / "sessions" / "cid_swarm").is_dir(), "cid_swarm" in cohort) == (["cid_old"], True, True)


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


def _raise_os_w2c(*_a: Any, **_k: Any) -> Any:
    raise OSError("io")


def _raise_val_w2c(*_a: Any, **_k: Any) -> Any:
    raise ValueError("bad turn")


@pytest.mark.fast
def test_g6_somega_handoff_cli_helpers_compact_and_hard_denies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[S-OMEGA] Copre cli_helpers (hard_denies_tail, executive_summary, compact_handoff_targets e Template 12)."""
    from _internal.nk_session_handoff import cli_helpers as _sh_ch

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hd_hooks"))
    hd_dir = tmp_path / "hd_hooks"
    hd_dir.mkdir(parents=True)
    (hd_dir / "hard_denies_cid_hd.jsonl").write_text(
        json.dumps({"ts": "2026-12-01T00:00:00Z", "reason_code": "EX06", "target": "oracle_lock.json", "reason": "Blocked\nline"}) + "\n{corrupt\n",
        encoding="utf-8",
    )
    bad_hds = (_sh_ch._read_hard_denies_tail(None), _sh_ch._read_hard_denies_tail("bad/cid"))
    hds = _sh_ch._read_hard_denies_tail("cid_hd")
    assert (bad_hds, len(hds), "**EX06**" in _sh_ch._format_hard_deny_line(hds[0])) == (([], []), 1, True)

    ser = _make_compact_ser_res()
    md_with = _sh_ch._compile_executive_summary_md("cid_hd", ser, hds, True)
    md_none = _sh_ch._compile_executive_summary_md("cid_hd", ser, [], False)
    assert ("Template 12 Preservato:** `SI`" in md_with, "Nessun hard-deny" in md_none) == (True, True)

    repo = tmp_path / "ch_repo"
    out_d = repo / "nk_tracking" / "handoff"
    out_d.mkdir(parents=True)
    t12_0 = _sh_ch._has_active_template_12_state(repo, None)
    (out_d / "session_handoff_latest.json").write_text(json.dumps({"standby_mode": True}), encoding="utf-8")
    t12_1 = _sh_ch._has_active_template_12_state(repo, None)
    (out_d / "session_handoff_latest.json").unlink()
    (out_d / "next_session_prompt.md").write_text("PASSIVE_SESSION_STATE_HANDOFF\n", encoding="utf-8")
    assert (t12_0, t12_1, _sh_ch._has_active_template_12_state(repo, None)) == (False, True, True)

    p_t12 = _sh_ch._write_compact_handoff_targets(repo, None, out_d, "cid_hd", ser, True)
    p_std = _sh_ch._write_compact_handoff_targets(repo, None, out_d, "cid_hd", ser, False)
    assert ("compact_checkpoint_cid_hd.json" in p_t12, "next_session_prompt.md" in p_std) == (True, True)

    args_dry = SimpleNamespace(dry_run=True, profile="generation", lane_id=None)
    rc_dry = _sh_ch._render_compact_executive_summary(args_dry, repo, "cid_hd", "cid_hd", ser, False, None, out_d)
    dry_j = json.loads(capsys.readouterr().out)
    monkeypatch.setattr(_sh_ch, "generate_active_context_view", lambda **_k: {"passed": True, "output_path": str(repo / "nk_tracking" / "active_context.md")})
    args_live = SimpleNamespace(dry_run=False, profile="generation", lane_id=None)
    rc_live = _sh_ch._render_compact_executive_summary(args_live, repo, "cid_hd", "cid_hd", ser, True, None, out_d)
    live_j = json.loads(capsys.readouterr().out)
    assert (rc_dry, dry_j["status"], rc_live, live_j["status"]) == (0, "DRY_RUN", 0, "COMPACT_CHECKPOINT_SAVED")


@pytest.mark.fast
def test_g6_somega_handoff_session_state_helpers_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA] Copre session_state (template T11/T12, dirty staging sha256 e fastguard session_start_ns)."""
    from _internal.nk_session_handoff import session_state as _sh_sh

    t_chk = [_sh_sh.select_auto_checkpoint_template(d, t) for d, t in ((True, None), (False, 2), (False, 5), (False, None))]
    assert t_chk == ["Template 11", "Template 11", "Template 12", "Template 12"]

    repo = tmp_path / "sh_helpers_repo"
    repo.mkdir()
    dirty_0 = _sh_sh._has_dirty_staging_inprocess(repo)
    clean_sha = _sh_sh._compute_staging_state_sha256(repo)
    miss_h = _sh_sh._hash_file_cached(repo / "nope.py")
    (repo / ".staging" / "sub").mkdir(parents=True)
    (repo / ".staging" / ".gitkeep").write_text("", encoding="utf-8")
    dirty_gk = _sh_sh._has_dirty_staging_inprocess(repo)
    gk_sha = _sh_sh._compute_staging_state_sha256(repo)
    f_stg = repo / ".staging" / "sub" / "ok.py"
    f_stg.write_text("X = 1\n", encoding="utf-8")
    dirty_1 = _sh_sh._has_dirty_staging_inprocess(repo)
    sha1, sha2 = _sh_sh._compute_staging_state_sha256(repo), _sh_sh._compute_staging_state_sha256(repo)
    assert (dirty_0, dirty_gk, dirty_1, miss_h, clean_sha == gk_sha, sha1 == sha2) == (False, False, True, "", True, True)

    fg_bad, fg_list, fg_bool = tmp_path / "fg_bad.json", tmp_path / "fg_list.json", tmp_path / "fg_bool.json"
    fg_ok, fg_empty = tmp_path / "fg_ok.json", tmp_path / "fg_empty.json"
    fg_bad.write_text("{bad", encoding="utf-8")
    fg_list.write_text("[]", encoding="utf-8")
    fg_bool.write_text(json.dumps({"session_start_ns": True, "created_at": 1_700_000_000.0}), encoding="utf-8")
    fg_ok.write_text(json.dumps({"session_start_ns": 999_888}), encoding="utf-8")
    fg_empty.write_text("{}", encoding="utf-8")
    fg_zeros = [_sh_sh._read_fastguard_ts_from_file(p) for p in (tmp_path / "miss.json", fg_bad, fg_list, fg_empty)]
    assert (fg_zeros, _sh_sh._read_fastguard_ts_from_file(fg_bool) > 0, _sh_sh._read_fastguard_ts_from_file(fg_ok)) == ([0, 0, 0, 0], True, 999_888)

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "fg_env"))
    (tmp_path / "fg_env" / "nk_hooks").mkdir(parents=True)
    (tmp_path / "fg_env" / "nk_hooks" / "fastguard_cid_fg1.json").write_text(json.dumps({"session_start_ns": 555_111}), encoding="utf-8")
    sess_fg = repo / "nk_tracking" / "sessions" / "cid_fg2" / "fastguard_cid_fg2.json"
    sess_fg.parent.mkdir(parents=True)
    sess_fg.write_text(json.dumps({"session_start_ns": 777_222}), encoding="utf-8")
    ns_vals = [_sh_sh._read_fastguard_session_start_ns(repo, c) for c in ("auto", "default_1", "cid_fg1", "cid_fg2")]
    assert ns_vals == [0, 0, 555_111, 777_222]


def _assert_reexported_acyclic(
    dst_mod: Any, src_mod: Any, syms: tuple[str, ...], forbidden: tuple[str, ...]
) -> None:
    assert all(getattr(dst_mod, n) is getattr(src_mod, n) for n in syms)
    src_text = Path(src_mod.__file__).read_text(encoding="utf-8-sig")
    dumped = "\n".join(ast.dump(nd) for nd in ast.walk(ast.parse(src_text)) if isinstance(nd, (ast.Import, ast.ImportFrom)))
    assert all(tok not in dumped for tok in forbidden)


@pytest.mark.fast
def test_c090_cli_t12_reexports_json_and_hard_denies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-090] Verifica re-export cli_t12_helpers, zero cicli, _read_json_dict_safe e hard_denies summary."""
    from _internal.nk_session_handoff import cli as ct12, cli_helpers as ch

    cli_syms = ("_write_dual_files", "_read_json_dict_safe", "_is_t12_json_active", "_is_t12_prompt_file", "_sess_t12_status", "_global_json_t12_status", "_has_active_template_12_state", "_read_hard_denies_tail", "_format_hard_deny_line", "_compile_executive_summary_md", "_write_compact_handoff_targets", "_render_compact_executive_summary")
    _assert_reexported_acyclic(ct12, ch, cli_syms, ("nk_session_handoff.cli'", "cli_t12_helpers"))
    assert ct12._parent_attr("is_reparse_entry", "local_ov", object()) == "local_ov"
    ok_j, bad_j, list_j = tmp_path / "ok.json", tmp_path / "bad.json", tmp_path / "list.json"
    ok_j.write_text('{"standby_mode": true}', encoding="utf-8")
    bad_j.write_text("{corrupt", encoding="utf-8")
    list_j.write_text("[1, 2]", encoding="utf-8")
    r_got = (ct12._read_json_dict_safe(tmp_path / "miss.json"), ct12._read_json_dict_safe(bad_j), ct12._read_json_dict_safe(list_j), ct12._read_json_dict_safe(ok_j))
    assert r_got == (None, None, None, {"standby_mode": True})
    monkeypatch.setattr(ch, "is_reparse_entry", lambda _p: True)
    assert ct12._read_json_dict_safe(ok_j) is None
    monkeypatch.undo()
    monkeypatch.setattr(ct12, "is_reparse_entry", lambda _p: True)
    t12_got = (ct12._read_json_dict_safe(ok_j), ct12._is_t12_json_active({"handoff_template": "Template 12"}), ct12._is_t12_json_active({"standby_mode": True}), ct12._is_t12_json_active({"handoff_template": "Template 11", "standby_mode": False}))
    assert t12_got == (None, True, True, False)
    monkeypatch.undo()
    hd_dir = tmp_path / "hd"
    hd_dir.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hd_dir))
    (hd_dir / "hard_denies_cid_h.jsonl").write_text(json.dumps({"ts": "t1", "reason_code": "R1", "target": "f.py", "reason": "bad\nline"}) + "\n[]\n{bad\n" + json.dumps({"ts": "t2", "code": "R2", "tool_name": "run", "reason": "ok"}) + "\n", encoding="utf-8")
    events = ct12._read_hard_denies_tail("cid_h", max_items=1)
    ev_got = (ct12._read_hard_denies_tail(None), ct12._read_hard_denies_tail("bad/cid"), len(events), events[0]["code"])
    assert ev_got == ([], [], 1, "R2")
    line = ct12._format_hard_deny_line({"ts": "t1", "reason_code": "EX06", "target": "a.py", "reason": "a\nb"})
    ser = _make_compact_ser_res("M-W2C", 2)
    md_e, md_f = ct12._compile_executive_summary_md("cid_m", ser, [], False), ct12._compile_executive_summary_md("cid_m", ser, [{"code": "C1", "target": "t"}], True)
    md_got = ("**EX06**" in line, "\n" not in line, "Nessun hard-deny" in md_e, "**C1**" in md_f, "`SI`" in md_f)
    assert md_got == (True, True, True, True, True)


@pytest.mark.fast
def test_c090_cli_t12_prompt_state_and_cross_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-090] Verifica isolamento cross-sessione Template 12, prompt detection e state resolution."""
    from _internal.nk_session_handoff import cli as ct12, cli_helpers as ch

    repo = tmp_path / "repo"
    sess_d, glob_d = repo / "nk_tracking" / "sessions" / "cid_s", repo / "nk_tracking" / "handoff"
    sess_d.mkdir(parents=True)
    glob_d.mkdir(parents=True)
    p_md = tmp_path / "p.md"
    assert ct12._is_t12_prompt_file(p_md) is False
    p_md.write_text("plain", encoding="utf-8")
    assert ct12._is_t12_prompt_file(p_md) is False
    p_md.write_text("PASSIVE_SESSION_STATE_HANDOFF\n", encoding="utf-8")
    pr_got = (ct12._is_t12_prompt_file(p_md), ct12._sess_t12_status(sess_d), ct12._global_json_t12_status(repo, "cid_s"))
    assert pr_got == (True, None, None)
    assert ct12._has_active_template_12_state(repo, sess_d, conv_id="cid_s") is False
    (glob_d / "session_handoff_latest.json").write_text(json.dumps({"conversation_id": "cid_s", "handoff_template": "Template 11"}), encoding="utf-8")
    g11_got = (ct12._global_json_t12_status(repo, "cid_s"), ct12._global_json_t12_status(repo, None))
    assert g11_got == (False, None)
    (glob_d / "session_handoff_latest.json").write_text(json.dumps({"conversation_id": "cid_other", "handoff_template": "Template 12"}), encoding="utf-8")
    g12_got = (ct12._global_json_t12_status(repo, "cid_s"), ct12._global_json_t12_status(repo, "cid_other"))
    assert g12_got == (False, True)
    (glob_d / "next_session_prompt.md").write_text("PASSIVE_SESSION_STATE_HANDOFF\n", encoding="utf-8")
    iso_got = (ch._has_active_template_12_state(repo, sess_d, conv_id="cid_s"), ch._has_active_template_12_state(repo, sess_d, conv_id="cid_other"))
    assert iso_got == (False, True)
    (sess_d / "next_session_prompt.md").write_text("PASSIVE_SESSION_STATE_HANDOFF\n", encoding="utf-8")
    assert ct12._has_active_template_12_state(repo, sess_d, conv_id="cid_s") is True
    (sess_d / "next_session_prompt.md").unlink()
    (glob_d / "session_handoff_latest.json").unlink()
    assert ct12._has_active_template_12_state(repo, sess_d, conv_id="cid_s") is True
    monkeypatch.setattr(ch, "serialize_handoff_v2", lambda **_k: {"lint_result": {"passed": True, "return_code": 0}, "envelope": {"state_sha256": "a" * 64}})
    monkeypatch.setattr(ch, "_render_compact_executive_summary", lambda *_a, **_k: 0)
    args = SimpleNamespace(conversation_id="cid_s", output_dir=None, mode="ACTIVE_CONTINUATION", ecosystem_scan=False, persist_brief_id=None, target_repos=None, prompt_text="", milestone_id="", turn=None, transcript=None)
    assert ch._run_compact_checkpoint_mode(args, repo, repo) == 0
    monkeypatch.setattr(Path, "read_text", _raise_os_w2c)
    assert ct12._is_t12_prompt_file(p_md) is False


@pytest.mark.fast
def test_c090_cli_t12_compact_render(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-090] Copre _write_compact_handoff_targets e _render_compact_executive_summary."""
    from _internal.nk_session_handoff import cli as ct12, cli_helpers as ch

    repo = tmp_path / "repo_c"
    out_d, sess_d = repo / "nk_tracking" / "handoff", repo / "nk_tracking" / "sessions" / "cid_m"
    out_d.mkdir(parents=True)
    sess_d.mkdir(parents=True)
    ser = _make_compact_ser_res("M-W2C", 2)
    writes: List[str] = []
    monkeypatch.setattr(ch, "_write_dual_files", lambda _r, dst, _s, nm, _p, already_locked=False: writes.append(nm))
    p1 = ct12._write_compact_handoff_targets(repo, sess_d, out_d, "cid_m", ser, True)
    p2 = ct12._write_compact_handoff_targets(repo, sess_d, out_d, "cid_m", ser, False)
    assert ("compact_checkpoint_cid_m.json" in p1, "next_session_prompt.md" in p2, writes) == (True, True, ["compact_checkpoint_cid_m.json", "next_session_prompt.md", "session_handoff_latest.json"])
    monkeypatch.undo()
    ct12._write_dual_files(repo, out_d / "direct.txt", sess_d, "direct.txt", b"ok")
    assert ((out_d / "direct.txt").is_file(), (sess_d / "direct.txt").is_file()) == (True, True)
    assert ct12._render_compact_executive_summary(SimpleNamespace(dry_run=True, profile="generation", lane_id=None), repo, "cid_m", "cid_m", ser, False, None, out_d) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "DRY_RUN"
    monkeypatch.setattr(ch, "Win32NamedMutex", lambda *_a, **_k: nullcontext())
    monkeypatch.setattr(ch, "generate_active_context_view", lambda **_k: {"passed": False, "output_path": str(repo / "active_context.md")})
    assert ct12._render_compact_executive_summary(SimpleNamespace(dry_run=False, profile="generation", lane_id=None), repo, "cid_m", "cid_m", ser, True, sess_d, out_d) == 1
    assert json.loads(capsys.readouterr().out)["passed"] is False


@pytest.mark.fast
def test_c090_cli_helpers_compact_and_serialize_modes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-090] Copre _run_compact_checkpoint_mode, _run_serialize_mode e _serialize_and_check_lint."""
    from _internal.nk_session_handoff import cli_helpers as ch

    repo = tmp_path / "repo_cm"
    out_d = repo / "nk_tracking" / "handoff"
    out_d.mkdir(parents=True)
    ser = _make_compact_ser_res("M-W2C", 2)
    args_m = SimpleNamespace(conversation_id="cid_m", output_dir=None, mode="PASSIVE_STANDBY", ecosystem_scan=False, persist_brief_id=None, target_repos=None, prompt_text="", milestone_id="", turn=None, transcript=None, dry_run=True, profile="generation", lane_id=None, json=True)
    monkeypatch.setattr(ch, "_prepare_serialize_inputs", _raise_val_w2c)
    assert (ch._run_compact_checkpoint_mode(args_m, repo, repo), ch._run_serialize_mode(args_m, repo, repo)) == (2, 2)
    capsys.readouterr()
    monkeypatch.setattr(ch, "_prepare_serialize_inputs", lambda *_a, **_k: {"tp": str(tmp_path / "tr.jsonl"), "cli_ms": None, "cli_turn": None, "target_repos": None})
    monkeypatch.setattr(ch, "serialize_handoff_v2", lambda **_k: {"lint_result": {"passed": False, "return_code": 0}, "envelope": {"state_sha256": "a" * 64}})
    assert ch._run_compact_checkpoint_mode(args_m, repo, repo) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "LINT_FAILED"
    monkeypatch.setattr(ch, "serialize_handoff_v2", lambda **_k: {"lint_result": {"passed": True, "return_code": 1}, "envelope": {"state_sha256": "a" * 64}})
    assert (ch._run_compact_checkpoint_mode(args_m, repo, repo), ch._run_serialize_mode(args_m, repo, repo)) == (1, 1)
    capsys.readouterr()
    captured: List[tuple[Any, Any]] = []
    monkeypatch.setattr(ch, "serialize_handoff_v2", lambda **kw: captured.append(("ser", kw.get("prompt_text"))) or ser)
    monkeypatch.setattr(ch, "_render_compact_executive_summary", lambda _a, _r, _c, _sc, _sr, _pt, sd, _od: captured.append(("sd", sd)) or 0)
    args_out = SimpleNamespace(**{**vars(args_m), "output_dir": str(out_d), "prompt_text": "hello"})
    assert ch._run_compact_checkpoint_mode(args_out, repo, repo) == 0
    args_m.prompt_text = "hello"
    assert ch._run_compact_checkpoint_mode(args_m, repo, repo) == 0
    assert (captured[0], captured[1], captured[3][1] is not None) == (("ser", "hello"), ("sd", None), True)
    assert ch._run_serialize_mode(args_out, repo, repo) == 0
    assert json.loads(capsys.readouterr().out)["envelope"]["milestone"] == "M-W2C"
    args_out.json = False
    assert ch._run_serialize_mode(args_out, repo, repo) == 0
    assert "# T12" in capsys.readouterr().out


@pytest.mark.fast
def test_c090_session_state_helpers_cid_and_reexports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-090] Copre re-export session_state/ecosystem_scanner, zero cicli e _collect_active_lane_cids."""
    from _internal.nk_session_handoff import ecosystem_scanner as _sh_eco, session_state as ssh

    ss_syms = ("_is_num", "_extract_pass_rate_from_baseline", "_extract_baseline_pair", "_read_baseline_data", "_read_baseline_tests_count", "_read_baseline_pass_rate", "_hash_file_cached", "_scan_staging_dir_entries", "_compute_staging_state_sha256", "_scan_dirty_dir", "_has_dirty_staging_inprocess")
    _assert_reexported_acyclic(ssh, ssh, ss_syms, ("session_state_io", "nk_session_handoff.cli"))
    _assert_reexported_acyclic(_sh_eco, ssh, ("_read_fastguard_ts_from_file", "_read_fastguard_session_start_ns"), ("session_state_io", "nk_session_handoff.cli"))
    found: set[str] = set()
    cid_got = (ssh._add_valid_cid("auto", found), ssh._add_valid_cid("cid_w2c_ok", found))
    assert cid_got == (False, True)
    ssh._extract_cids_from_orch_node(None, found)
    ssh._extract_cids_from_orch_node(123, found)
    ssh._extract_cids_from_orch_node({"cid": "c_deep"}, found, depth=7)
    ssh._extract_cids_from_orch_node({"cid": "c_d6"}, found, depth=6)
    ssh._extract_cids_from_orch_node([{"cid": "c_d7"}], found, depth=6)
    ssh._extract_cids_from_orch_node({"status": "DONE", "cid": "c_done"}, found)
    ssh._extract_cids_from_orch_node([{"cid": "c_nest"}, "bad/cid"], found)
    ssh._extract_cids_from_orch_node({"owner_cid": "cid_owner", "children": ["cid_child"]}, found)
    assert found == {"cid_w2c_ok", "c_d6", "c_nest", "cid_owner", "cid_child"}
    monkeypatch.setattr(ssh, "list_active_lanes", lambda *_a, **_k: {"l1": {"active": True, "owner_cid": "cid_lo", "child_cids": ["cid_lc"]}, "l2": {"active": False, "owner_cid": "cid_off"}})
    assert ssh._collect_active_lane_cids(tmp_path) == {"cid_lo", "cid_lc"}
    monkeypatch.setattr(ssh, "list_active_lanes", _raise_os_w2c)
    assert ssh._collect_active_lane_cids(tmp_path) == set()


@pytest.mark.fast
def test_c090_session_state_io_baseline_extract_and_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-090] Copre session_state: _is_num, _extract_baseline_pair e cache _read_baseline_data."""
    from _internal.nk_session_handoff import constants as sh_const, session_state as ssh
    ssio = ssh

    num_got = (ssio._is_num(3), ssio._is_num(2.5), ssio._is_num(True), ssio._is_num("3"))
    assert num_got == (True, True, False, False)
    pr_got = (
        ssio._extract_pass_rate_from_baseline({"unit_tests_pass_pct": {"value": 98.5}}, {}),
        ssio._extract_pass_rate_from_baseline({"unit_tests_pass_pct": 97}, {}),
        ssio._extract_pass_rate_from_baseline({}, {"pass_rate_pct": 96.0}),
        ssio._extract_pass_rate_from_baseline({}, {"pass_rate": "bad"}),
    )
    assert pr_got == (98.5, 97.0, 96.0, 100.0)
    pair_got = (
        ssio._extract_baseline_pair({}),
        ssio._extract_baseline_pair({"metrics": {"unit_tests_total": {"value": 42}}, "pass_rate": 99.0}),
        ssio._extract_baseline_pair({"total_tests": 0}),
        ssio._extract_baseline_pair({"total_tests": -1}),
        ssio._extract_baseline_pair({"total_tests": 12, "pass_rate_pct": 95.5}),
    )
    assert pair_got == ((None, 100.0), (42, 99.0), (0, 100.0), (None, 100.0), (12, 95.5))
    ws = tmp_path / "ws_base"
    trk, stg_trk = ws / "nk_tracking", ws / ".staging" / "nk_tracking"
    trk.mkdir(parents=True)
    stg_trk.mkdir(parents=True)
    (stg_trk / "quality_baseline.json").write_text("{bad", encoding="utf-8")
    (trk / "quality_baseline.json").write_text("[]", encoding="utf-8")
    with sh_const._BASELINE_LOCK:
        sh_const._BASELINE_MEMO.clear()
    monkeypatch.setattr(ssh, "_workspace_root", str(ws))
    assert ssio._read_baseline_data(ws) == {}
    (stg_trk / "quality_baseline.json").write_text(json.dumps({"total_tests": 77, "pass_rate_pct": 99.5}), encoding="utf-8")
    rd_got = (ssio._read_baseline_tests_count(ws), ssio._read_baseline_pass_rate(ws))
    assert rd_got == (77, 99.5)
    (stg_trk / "quality_baseline.json").write_text(json.dumps({"total_tests": 99, "pass_rate_pct": 50.0}), encoding="utf-8")
    memo_got = (ssio._read_baseline_data(ws)["total_tests"], ssio._parent_attr("x", "local_ov", object()))
    assert memo_got == (77, "local_ov")
    monkeypatch.setattr(ssh, "_read_baseline_data", lambda _r=None: {"total_tests": 88, "pass_rate_pct": 91.0})
    ov_got = (ssio._read_baseline_tests_count(ws), ssio._read_baseline_pass_rate(ws))
    assert ov_got == (88, 91.0)


@pytest.mark.fast
def test_c090_session_state_io_staging_and_fastguard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-090] Copre hash staging, dirty staging check e fastguard_session_start_ns in session_state/ecosystem_scanner."""
    from _internal.nk_session_handoff import ecosystem_scanner as _sh_eco, session_state as ssh
    ssio = ssh

    repo = tmp_path / "repo_io"
    repo.mkdir()
    clean_sha = ssio._compute_staging_state_sha256(repo)
    init_got = (ssio._has_dirty_staging_inprocess(repo), ssio._hash_file_cached(repo / "missing.py"))
    assert init_got == (False, "")
    stg = repo / ".staging"
    (stg / "empty_sub").mkdir(parents=True)
    (stg / ".gitkeep").write_text("", encoding="utf-8")
    assert ssio._has_dirty_staging_inprocess(repo) is False
    (stg / "__pycache__").mkdir(parents=True)
    (stg / "__pycache__" / "a.pyc").write_bytes(b"123")
    assert ssio._compute_staging_state_sha256(repo) == clean_sha
    sub_f = stg / "sub" / "mod.py"
    sub_f.parent.mkdir(parents=True)
    sub_f.write_text("VAL = 1\n", encoding="utf-8")
    sha_a, sha_b = ssio._compute_staging_state_sha256(repo), ssio._compute_staging_state_sha256(repo)
    stg_got = (ssio._has_dirty_staging_inprocess(repo), sha_a == sha_b, sha_a != clean_sha)
    assert stg_got == (True, True, True)
    monkeypatch.setattr(ssh, "_hash_file_cached", lambda _p: "patched_hash")
    assert ssio._compute_staging_state_sha256(repo) != sha_a
    monkeypatch.undo()
    fg_ok = tmp_path / "fg_upd.json"
    fg_ok.write_text(json.dumps({"updated_at": 1_700_000_000.0}), encoding="utf-8")
    assert (_sh_eco._read_fastguard_ts_from_file(fg_ok) > 0, _sh_eco._read_fastguard_ts_from_file(tmp_path / "no.json")) == (True, 0)
    sess_d = repo / "nk_tracking" / "sessions" / "cid_f"
    sess_d.mkdir(parents=True)
    (sess_d / "fastguard_cid_f.json").write_text(json.dumps({"session_start_ns": 123_456}), encoding="utf-8")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "empty_hooks"))
    monkeypatch.setattr(ssh, "resolve_session_tracking_dir", lambda _r, _c: sess_d)
    fg_got = (_sh_eco._read_fastguard_session_start_ns(repo, "cid_f"), _sh_eco._read_fastguard_session_start_ns(repo, "auto"), _sh_eco._read_fastguard_session_start_ns(repo, "miss"))
    assert fg_got == (123_456, 0, 0)
    monkeypatch.setattr(ssh, "_read_fastguard_ts_from_file", lambda _p: 987_654)
    assert (_sh_eco._read_fastguard_session_start_ns(repo, "cid_f"), ssio._scan_dirty_dir(repo / "nonexistent_dir", [])) == (987_654, False)


@pytest.mark.fast
def test_g6_somega_autonomous_queue_compact_l0_and_z2_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA] Copre autonomous_queue (compact, L0 HMAC, deferred_z2, maybe_issue_host_session_grant)."""
    from _internal.nk_common import oracle_lock as aq, session_grant_store as sgs_z2
    from _internal.nk_common.session_grant_store import revoke_session_grant
    from _internal.nk_common.nvme_storage_guards import repo_path_hash12

    for ev, fn in (("NK_SESSION_GRANT_HMAC_KEY_PATH", "aq_gr.key"), ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "aq_q.key"), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", "aq_rp.key")):
        monkeypatch.setenv(ev, str(tmp_path / fn))
    repo = tmp_path / "aq_repo"
    (repo / "scripts").mkdir(parents=True)
    flush_miss = aq.flush_queue_sync(repo)
    aq.save_queue_state(repo, {"schema_version": "v1", "queue_id": "q1", "conv_id": "cid_aq", "active_wave": "W1", "status": "RUNNING", "pending_lanes": ["l1"], "max_promotions": 2})
    flush_ok = aq.flush_queue_sync(repo)
    st_pc = aq.pause_queue_compact(repo, reason="sat")["status"]
    st_rs = aq.resume_queue_compact(repo)["status"]
    st_dn = aq.advance_queue_lane(repo, "l1", "completed")["status"]
    assert (flush_miss, flush_ok, st_pc, st_rs, st_dn) == (False, True, "PAUSED_COMPACT", "RUNNING", "COMPLETED")

    for fn in (lambda: aq.pause_queue_tier_c(repo), lambda: aq.pause_queue_compact(repo), lambda: aq.resume_queue_compact(repo), lambda: aq.advance_queue_lane(repo, "", "completed"), lambda: sgs_z2._deferred_z2_path(repo, "bad/cid")):
        with pytest.raises(ValueError):
            fn()

    flat = sgs_z2.sign_l0_gate_payload({"brief_id": "IB-1"}, repo_root=repo, conv_id="cid_aq")
    l0_chk = [
        sgs_z2.verify_l0_gate_hmac("not_dict"),  # type: ignore[arg-type]
        sgs_z2.verify_l0_gate_hmac({"brief_id": "IB-1"}),
        sgs_z2.verify_l0_gate_hmac(flat, conv_id="cid_aq", repo_root=repo),
        sgs_z2.verify_l0_gate_hmac(flat, conv_id="other_cid", repo_root=repo),
        sgs_z2.verify_l0_gate_hmac({"l0_signature": {"version": "v0", "hmac_sha256": "0" * 64}}),
    ]
    lp = sgs_z2._deferred_z2_path(repo, "cid_aq")
    z2_miss = sgs_z2._flush_single_deferred_z2(lp, repo, repo_path_hash12(repo.resolve()), None)
    lp.write_text("{bad", encoding="utf-8")
    z2_bad = sgs_z2._flush_single_deferred_z2(lp, repo, repo_path_hash12(repo.resolve()), None)
    tp_f = tmp_path / "tp_aq.jsonl"
    tp_f.write_text("{}\n", encoding="utf-8")
    sgs_z2.record_deferred_z2_latch(repo, str(tp_f), "cid_aq", "M1", 1, "")
    z2_noscr = sgs_z2._flush_single_deferred_z2(lp, repo, repo_path_hash12(repo.resolve()), None)
    assert (l0_chk, z2_miss, z2_bad, z2_noscr) == ([False, False, True, False, False], False, False, False)

    g_bad = sgs_z2.maybe_issue_host_session_grant(repo, "default_1", "a" * 64)
    g1 = sgs_z2.maybe_issue_host_session_grant(repo, "cid_aq", "a" * 64, l0_brief_id="IB-20261201-AAA001")
    g2 = sgs_z2.maybe_issue_host_session_grant(repo, "cid_aq", "a" * 64, l0_brief_id="IB-20261201-AAA002")
    g3 = sgs_z2.maybe_issue_host_session_grant(repo, "cid_aq", "a" * 64, l0_brief_id="IB-20261201-AAA002")
    revoke_session_grant(repo, "cid_aq")
    g_rev = sgs_z2.maybe_issue_host_session_grant(repo, "cid_aq", "a" * 64)
    assert (g_bad, g1 is not None, g2.get("grant", g2).get("l0_brief_id"), g3.get("valid"), g_rev) == (None, True, "IB-20261201-AAA002", True, None)  # type: ignore[union-attr]


@pytest.mark.fast
def test_g6_somega_broker_proofs_tier_c_and_turbo_git_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA] Copre broker_proofs (Tier-C, slot/L0/hooks/pre-locks) e turbo_policy_guard git/deploy/delete."""
    from _internal import nk_sovereign_mcp as bp
    from _internal.nk_common.oracle_lock import write_oracle_lock_manifest
    from _internal.nk_hook_gate import turbo_policy_guard as tpg
    from _internal.nk_sovereign_mcp import token_broker as tb

    hooks_d = tmp_path / "bp_hooks"
    hooks_d.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_d))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(tmp_path / "bp_gr.key"))
    repo = tmp_path / "bp_repo"
    stg_d = repo / ".staging" / "lanes" / "l1"
    for p in (repo / "tests", repo / "nk_tracking", stg_d):
        p.mkdir(parents=True, exist_ok=True)
    (repo / "tests" / "test_x.py").write_text("assert True\n", encoding="utf-8")
    write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", {"test_x.py": "0" * 64})
    (hooks_d / "l0_gate_c_bad.json").write_text("{corrupt", encoding="utf-8")
    (stg_d / ".deleted_files.json").write_text(json.dumps([".agents/plugins/nk-gate/hooks.json"]), encoding="utf-8")

    bp_res = [
        "requires_TIER_ALL" in str(tb._verify_tier_c_grant_capability({"allowed_tier": "TIER_B"}, {})),
        tb._verify_tier_c_grant_capability({"allowed_tier": "TIER_ALL"}, {"broker_eligible": False, "reason": "no_brk"}),
        tb._verify_tier_c_grant_capability({"allowed_tier": "TIER_ALL"}, {"broker_eligible": True, "tier_redline_paths": ["x"]}),
        tb._verify_tier_c_grant_capability({"allowed_tier": "TIER_ALL"}, {"broker_eligible": True, "tier_redline_paths": []}),
        "STATIC_PASS vietato" in str(bp._check_cert_tier_value("STATIC_PASS", True)),
        bp._check_cert_tier_value("STATIC_PASS", False),
        "mismatch" in str(bp._verify_slot_cid_binding({"conv_id": "c1"}, "l1", "c2")),
        "mancante" in str(bp._verify_slot_cid_binding({}, "l1", "c2")),
        bp._verify_lane_ownership_if_needed(repo, None, "c1"),
        "lane_access_denied" in str(bp._verify_lane_ownership_if_needed(repo, "missing_lane", "c1")),
        bp._verify_l0_brief_binding(repo, "c1", {}, None),
        bp._verify_l0_brief_binding(repo, "c1", {"l0_brief_id": "IB-1"}, None),
        "l0_gate_invalid" in str(bp._verify_l0_brief_binding(repo, "c_bad", {"l0_brief_id": "IB-1"}, None)),
        "pre-lock mismatch" in str(tb._verify_tier_c_pre_locks_and_hooks(repo, stg_d, ["tests/test_x.py"])),
        "TIER_REDLINE_PRETOOLUSE_REMOVED" in str(tb._verify_tier_c_pre_locks_and_hooks(repo, stg_d, [])),
    ]
    assert bp_res == [True, "no_brk", "tier_redline_paths_present", None, True, None, True, True, None, True, "l0_brief_id_missing_in_grant", "l0_gate_missing_for_brief:IB-1", True, True, True]

    tpg_res = [
        tpg._has_dangerous_git_config_override(["-c", "alias.p=!git push"]),
        tpg._has_dangerous_git_config_override(["-calias.p=!git push"]),
        tpg._has_dangerous_git_config_override(["-C", "d", "status"]),
        tpg._is_turbo_git_cmd("git", ["branch", "-D", "b1"]),
        tpg._is_turbo_git_cmd("git", ["branch", "-d", "-f", "b1"]),
        tpg._is_turbo_git_cmd("git", ["tag", "-d", "v1"]),
        tpg._is_turbo_git_cmd("git", ["update-ref", "-d", "refs/heads/main"]),
        tpg._is_turbo_git_cmd("git", ["remote", "set-url", "origin", "https://x"]),
        tpg._is_turbo_git_cmd("git", ["config", "--global", "a", "b"]),
        tpg._is_turbo_git_cmd("git", ["status"]),
        tpg._is_turbo_deploy_cmd("npx", ["wrangler", "deploy"]),
        tpg._is_turbo_deploy_cmd("docker", ["push", "img"]),
        tpg._is_turbo_deploy_cmd("npm", ["publish"]),
        tpg._is_turbo_deploy_cmd("npm", ["test"]),
        tpg._is_recursive_delete_cmd("rm", ["-rf", "x"]),
        tpg._is_recursive_delete_cmd("remove-item", ["-recurse:$false"]),
        tpg._is_recursive_delete_cmd("remove-item", ["-rec", "x"]),
    ]
    assert tpg_res == [True, True, False, True, True, True, True, True, True, False, True, True, True, False, True, False, True]


def test_g6_w3_qbm_cli_signed_report_and_recal_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W3] Copre helper CLI, report firmati, validate path e ricalibrazione in QBM cli."""
    ws = tmp_path / "ws_qbm_w3"
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "w3").mkdir(parents=True)
    b_p = ws / "nk_tracking" / "quality_baseline.json"
    b_p.write_text('{"schema_version":"3.0.0","metrics":{"unit_tests_total":{"value":1},"unit_tests_pass_pct":{"value":100.0},"statement_coverage_pct":{"value":90.0},"true_branch_coverage_pct":{"value":80.0},"combined_coverage_pct":{"value":88.0}}}', encoding="utf-8")
    kw_empty: Dict[str, Any] = {}
    _qbm_cli._attach_live_metric_kwargs(kw_empty, set(), False, None)
    kw_opt: Dict[str, Any] = {}
    _qbm_cli._attach_recal_opt_kwargs(kw_opt, {"reason", "governance_token", "require_governance_auth", "pytest_duration_s"}, False, {"pytest_duration_s": 1.2}, "why", "tok")
    monkeypatch.setattr(_qbm_mod, "_resolve_workspace_root_from_baseline", lambda _p: ws)
    monkeypatch.setattr(_qbm_mod, "measure_live_pytest_metrics", lambda *_a, **_k: {"unit_tests_total": 1, "unit_tests_passed": 0, "failed_tests": 1, "pass_rate_pct": 0.0, "statement_coverage_pct": 91.0, "true_branch_coverage_pct": 83.0, "combined_coverage_pct": 89.0})
    monkeypatch.setattr(_qbm_mod, "recalibrate_baseline", lambda bp, tc, **_k: {"verdict": "PASS", "tc": tc, "bp": bp})
    monkeypatch.setattr(_qbm_mod, "update_baseline_metrics", lambda bp, m, **kw: {"verdict": "PASS", "kw": sorted(kw), "m": m})
    monkeypatch.setattr(_qbm_mod, "check_baseline_compliance", lambda *_a, **_k: {"verdict": "FAIL", "status": "SUCCESS"})
    ns_rec1 = SimpleNamespace(target_tests=2, live_flag=False, lane_id=None, overlay_staging=False, allow_ratchet_down=False, reason=" r1 ", governance_token=None, with_coverage=False, no_coverage=True)
    ns_rec2 = SimpleNamespace(target_tests=None, live_flag=True, lane_id="w3", overlay_staging=True, allow_ratchet_down=False, reason=None, governance_token=None, with_coverage=False, no_coverage=False)
    ns_upd = SimpleNamespace(allow_ratchet_down=True, reason=" why ", governance_token="gtok", expected_baseline_sha256=" ab ")
    out_cov = tmp_path / "cov_out.json"
    res_emit: Dict[str, Any] = {"verdict": "PASS"}
    ns_emit = SimpleNamespace(out_report=str(out_cov), lane_id="w3", overlay_staging=True, with_coverage=True)
    _qbm_cli._emit_signed_cov_report(ns_emit, str(b_p), {"statement_coverage_pct": 91.0, "true_branch_coverage_pct": 83.0, "combined_coverage_pct": 89.0, "unit_tests_total": 1, "unit_tests_passed": 1, "failed_tests": 0}, res_emit)
    err_emit = _qbm_cli._maybe_emit_signed_cov_report(True, SimpleNamespace(out_report="a/../b", with_coverage=True), str(b_p), {"true_branch_coverage_pct": 83.0}, {"verdict": "PASS"})
    monkeypatch.setattr(sys, "argv", ["qbm", "check", "--file", str(b_p), "--live", "--no-coverage", "--reason", "audit", "--json"])
    rc_main = _qbm_cli.main()
    capsys.readouterr()
    got = [
        kw_empty, kw_opt, _qbm_cli._inspect_fn_params(123),
        _qbm_cli._live_recal_failed({"failed_tests": 1}, False), _qbm_cli._live_recal_failed({"pass_rate_pct": 99.0}, False), _qbm_cli._live_recal_failed({"pass_rate_pct": 100.0}, True),
        _qbm_cli._run_recalibrate_cli(ns_rec1, str(b_p)), _qbm_cli._run_recalibrate_cli(ns_rec2, str(b_p)),
        _qbm_cli._run_update_cmd(ns_upd, str(b_p), {"x": 1})["kw"],
        _qbm_cli._validate_safe_out_report_path(" a/b ", lambda _p: False).as_posix(),
        out_cov.is_file(), "coverage_report_file" in res_emit, err_emit["status"], rc_main,
        pytest.raises(ValueError, _qbm_cli._reject_nonfinite_json_constant, "NaN").typename,
        pytest.raises(ValueError, _qbm_cli._validate_safe_out_report_path, "rep_p", lambda _p: True).typename,
    ]
    assert got == [
        {}, {"reason": "why", "governance_token": "tok", "require_governance_auth": True, "pytest_duration_s": 1.2}, ({}, False),
        True, True, True, 0, 1, ["allow_ratchet_down", "expected_baseline_sha256", "governance_token", "reason", "require_governance_auth"],
        "a/b", True, True, "ERROR", 1, "ValueError", "ValueError",
    ]


def test_g6_w3_handoff_eco_scanner_and_cursor_branches(tmp_path: Path) -> None:
    """[W3] Copre ecosystem_scanner e incremental pending_part in transcript_cursor."""
    hub = tmp_path / "hub_ec"
    ext = tmp_path / "ext_ec"
    (hub / "nk_tracking" / "anchor").mkdir(parents=True)
    (ext / "scripts").mkdir(parents=True)
    (tmp_path / "non_nk").mkdir()
    tr_p = tmp_path / "cur_w3.jsonl"
    tr_p.write_text(json.dumps({"step_index": 1, "timestamp_ns": 77}) + "\n" + '{"step_index":2', encoding="utf-8")
    r_cur1 = _tr_cursor._scan_transcript_core(str(tr_p))
    with open(tr_p, "ab") as fh:
        fh.write(b'}\n{"type":"COMPACTION","source":"SYSTEM"}\n{"step_index":4')
    r_cur2 = _tr_cursor._scan_transcript_core(str(tr_p))
    r_dir = _tr_cursor._scan_transcript_core(str(tmp_path))
    (hub / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{bad}\n{"conversation_id":"other","timestamp_ns":5}\n{"conversation_id":"cid1","timestamp_ns":99}\n', encoding="utf-8")
    sha_target = tmp_path / "f_sha.txt"
    sha_target.write_text("abc", encoding="utf-8")
    got = [
        len(_sh_eco.discover_ecosystem_repos_detailed(hub, ext, ecosystem_scan=False)[0]),
        len(_sh_eco.discover_ecosystem_repos_detailed(hub, ext, ecosystem_scan=True)[0]),
        _sh_eco._read_transcript_start_ns(tmp_path / "miss.jsonl"),
        _sh_eco._read_transcript_start_ns(tr_p),
        _sh_eco.resolve_session_start_ns(hub, "cid1", None),
        _sh_eco._read_file_sha256(tmp_path / "miss.txt"),
        len(_sh_eco._read_file_sha256(sha_target) or ""),
        sorted(_sh_eco._lane_record_cids({"owner_cid": "auto", "claimed_by": "default_x", "authorized_cids": ["c1", "c2"]})),
        _sh_eco._collect_verified_swarm_cids(None, {"c1"}),
        _sh_eco._classify_staging_ownership("scripts/a.py", 10, False, False, {"c1"}, 1),
        _sh_eco._classify_staging_ownership("sessions/c1/x.json", 1000, True, False, {"c1"}, 999),
        _sh_eco._extract_first_patch_section(["pre", "## [v1]", "line1", "## [v2]", "line2"]),
        _sh_eco._extract_first_patch_section(["only1", ""]),
        r_cur1[0], r_cur2[4], r_dir[0],
    ]
    assert got == [
        1, 2, 0, 77000000000, 99000000000, None, 64, ["c1", "c2"], set(),
        "EXTERNAL_CONCURRENT", "OWN_SESSION", ("[v1]", ["line1"]), ("", ["only1"]), 2, 1, 0,
    ]


def _patch_mem_facades(monkeypatch: pytest.MonkeyPatch, **attrs: Any) -> None:
    for _fac in _mem_models._iter_facades():
        for k, v in attrs.items():
            monkeypatch.setattr(_fac, k, v, raising=False)
    for k, v in attrs.items():
        monkeypatch.setattr(_mem_models, k, v)


def test_g6_w3_memory_models_and_backup_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W3] Copre lazy 2PC, kernel32, resolve_domain e backup rotation in memory_3tier_engine.models."""
    _patch_mem_facades(monkeypatch, _Win32NamedMutex=_mem_models._UNSET, _win32_2pc_atomic_replace=_mem_models._UNSET)
    _mem_models._ensure_win32_2pc_loaded()
    _mem_models._ensure_win32_2pc_loaded()
    _patch_mem_facades(monkeypatch, _Win32NamedMutex=None, _win32_2pc_atomic_replace=None)
    null_ctx = _mem_models._acquire_memory_file_mutex(tmp_path / "x.md")
    fake_os = SimpleNamespace(name="posix", environ=os.environ, replace=os.replace, getpid=os.getpid)
    _patch_mem_facades(monkeypatch, _kernel32=_mem_models._UNSET, os=fake_os)
    k_none = _mem_models._get_kernel32()
    k_cached = _mem_models._get_kernel32()
    monkeypatch.setattr(_mem_models, "_win32_2pc_atomic_replace", None)
    src_f, dst_f = tmp_path / "src.txt", tmp_path / "dst.txt"
    src_f.write_text("hello", encoding="utf-8")
    _mem_models.win32_atomic_replace(src_f, dst_f)
    ws_b = tmp_path / "ws_mem"
    monkeypatch.setattr(_mem_models, "_workspace_root", ws_b)
    monkeypatch.delenv("NK_MEMORY_BACKUP_DIR", raising=False)
    b_prod = _mem_models._resolve_external_backup_dir(ws_b / "nk_tracking" / "tier2" / "a.md")
    b_ext = _mem_models._resolve_external_backup_dir(tmp_path / "ext" / "nk_tracking" / "tier2" / "a.md")
    monkeypatch.setenv("NK_MEMORY_BACKUP_DIR", str(tmp_path / "env_bkp"))
    b_env = _mem_models._resolve_external_backup_dir(ws_b / "nk_tracking" / "tier2" / "a.md")
    b_dir = tmp_path / "bkp_rot"
    _mem_models.rotate_circular_backups(tmp_path / "miss.md", depth=2, backup_dir=b_dir)
    empty_f = tmp_path / "empty.md"
    empty_f.write_text("", encoding="utf-8")
    _mem_models.rotate_circular_backups(empty_f, depth=2, backup_dir=b_dir)
    _mem_models.rotate_circular_backups(dst_f, depth=2, backup_dir=b_dir)
    dst_f.write_text("v2", encoding="utf-8")
    _mem_models.rotate_circular_backups(dst_f, depth=2, backup_dir=b_dir)
    got = [
        type(null_ctx).__name__, k_none, k_cached,
        _mem_models.resolve_domain("OPS"), _mem_models.resolve_domain("sec"),
        pytest.raises(ValueError, _mem_models.resolve_domain, "nope_domain").typename,
        dst_f.read_text(encoding="utf-8"),
        _mem_models._resolve_external_backup_dir(tmp_path / "plain.txt"),
        b_prod is not None and "ws_" not in str(b_prod),
        b_ext is not None and "ws_" in str(b_ext),
        str(b_env) == str(tmp_path / "env_bkp" / "tier2"),
        (b_dir / "dst.txt.bak_1").read_text(encoding="utf-8"),
        (b_dir / "dst.txt.bak_2").read_text(encoding="utf-8"),
    ]
    assert got == [
        "nullcontext", None, None, "01_Bug_Diagnostics", "04_Governance_and_Rules", "ValueError", "v2",
        None, True, True, True, "v2", "hello",
    ]


def test_g6_w1_qbm_read_verified_signed_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W1] Copre _read_verified_signed_report di benchmark_helpers per HMAC, staging e lane."""
    from _internal.nk_common import command_ledger as rs, io as sm
    import _internal.quality_baseline_manager as qbm_bh

    assert qbm_bh._read_verified_signed_report(None, "sast", tmp_path, None, False, None) is None
    assert qbm_bh._read_verified_signed_report(tmp_path / "miss.json", "sast", tmp_path, None, False, None) is None

    rep = tmp_path / "rep.json"
    rep.write_text(json.dumps({"passed": True, "sast_critical": 0}), encoding="utf-8")
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(rs, "verify_report_payload", lambda dom, _d, _r, sha: seen.append((dom, sha)) or (True, "OK"))
    monkeypatch.setattr(sm, "is_reparse_entry", lambda _p: True)
    assert qbm_bh._read_verified_signed_report(rep, "sast", tmp_path, None, False, None) is None
    monkeypatch.setattr(sm, "is_reparse_entry", lambda _p: False)

    stg = tmp_path / ".staging"
    (stg / "lanes" / "w1").mkdir(parents=True)
    (stg / "a.txt").write_text("1", encoding="utf-8")
    (stg / "lanes" / "w1" / "b.txt").write_text("2", encoding="utf-8")

    res1 = qbm_bh._read_verified_signed_report(rep, "sast", tmp_path, stg, True, None)
    res2 = qbm_bh._read_verified_signed_report(rep, "sast", tmp_path, stg, True, "w1")
    res3 = qbm_bh._read_verified_signed_report(rep, "sast", tmp_path, stg, False, None)
    assert res1 == {"passed": True, "sast_critical": 0}
    assert res2 is not None and res3 is not None
    assert seen[0][1] == sm.compute_staging_manifest_sha256(stg, exclude_lanes=True)
    assert seen[1][1] == sm.compute_staging_manifest_sha256(stg, exclude_lanes=False)
    assert seen[2][1] == ""

    monkeypatch.setattr(rs, "verify_report_payload", lambda *_a: (False, "BAD"))
    assert qbm_bh._read_verified_signed_report(rep, "sast", tmp_path, stg, False, None) is None


def test_g6_w1_qbm_attach_path_measure_kwargs() -> None:
    """[W1] Copre _attach_path_measure_kwargs di quality_baseline_manager/cli."""
    import _internal.quality_baseline_manager as qbm_cli

    kw1: dict[str, Any] = {}
    qbm_cli._attach_path_measure_kwargs(kw1, {"cov_json"}, False, [("cov_json", "a.json"), ("other", "b.json"), ("sast_report", None)])
    assert list(kw1.keys()) == ["cov_json"]

    kw2: dict[str, Any] = {}
    qbm_cli._attach_path_measure_kwargs(kw2, set(), True, [("other", "b.json"), ("empty", "")])
    assert list(kw2.keys()) == ["other"]


def test_g6_w2a_registry_cli_and_compaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2a] Copre _dispatch_early_cli_modes, _run_registry_mode, _scan_schemas_py_dir e registry_shards/taxonomy."""
    from _internal.nk_session_handoff import cli_helpers as sh_ch, registry_core as rc, registry_taxonomy as rs, registry_taxonomy as rt

    parser = _handoff_cli._build_parser()
    assert _handoff_cli._dispatch_early_cli_modes(parser.parse_args(["--root", str(tmp_path)]), tmp_path, tmp_path) is None
    monkeypatch.setattr(_handoff_cli, "_run_registry_mode", lambda _a, _r: 0)
    assert (_handoff_cli._dispatch_early_cli_modes(parser.parse_args(["--root", str(tmp_path), "--sync-registry"]), tmp_path, tmp_path), _handoff_cli._dispatch_early_cli_modes(parser.parse_args(["--root", str(tmp_path), "--verify-registry"]), tmp_path, tmp_path)) == (0, 0)

    v_calls: list[int] = []
    stub_idx = type("_StubIdx", (), {"__init__": lambda self, **_k: None, "sync": lambda self, **_k: {"passed": True}, "verify": lambda self: (v_calls.append(1), {"passed": True, "status": "VALID"})[1]})
    monkeypatch.setattr(rc, "NKRegistryIndexer", stub_idx)
    rc1 = sh_ch._run_registry_mode(parser.parse_args(["--root", str(tmp_path), "--sync-registry"]), tmp_path)
    rc2 = sh_ch._run_registry_mode(parser.parse_args(["--root", str(tmp_path), "--sync-registry", "--verify-registry"]), tmp_path)
    assert (rc1, rc2, len(v_calls)) == (0, 0, 1)

    sch = tmp_path / "scripts" / "schemas"
    sch.mkdir(parents=True)
    (sch / "__init__.py").write_text("", encoding="utf-8")
    (sch / "keep.py").write_text("x = 1\n", encoding="utf-8")
    (sch / "drop.py").write_text("x = 2\n", encoding="utf-8")
    (sch / "notes.txt").write_text("txt", encoding="utf-8")
    out_p: Dict[str, Any] = {"schemas/keep.py": (sch / "keep.py", (sch / "keep.py").stat())}
    rc._scan_schemas_py_dir(sch, True, out_p, {"scripts/schemas/drop.py"})
    out_s: Dict[str, Any] = {}
    rc._scan_schemas_py_dir(sch, False, out_s, {"scripts/schemas/drop.py"})
    assert (list(out_p.keys()), sorted(out_s.keys())) == (["schemas/keep.py"], ["schemas/drop.py", "schemas/keep.py"])

    sk_tup = ("sector" in rs._compact_skill_entry({"sector": "DOM-01"}, "DOM-01", mode=0), "sector" in rs._compact_skill_entry({"sector": "DOM-01"}, "DOM-01", mode=1), "sector" in rs._compact_skill_entry({"sector": "DOM-02"}, "DOM-01", mode=1), "sector" in rs._compact_skill_entry({"sector": ""}, "DOM-01", mode=0))
    sc_tup = (rs._compact_script_entry({"classes": ["A", "B", "C"]}, mode=2, trim_cls=False).get("classes"), "classes" in rs._compact_script_entry({"classes": ["A", "B", "C"]}, mode=2, trim_cls=True))
    assert (sk_tup, sc_tup, rt._parse_inline_list('["a", "b"]'), rt._parse_inline_list("[a, b")) == ((True, False, True, False), (["A", "B"], False), ["a", "b"], ["[a", "b"])


def test_g6_w2a_handoff_early_modes_and_meta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2a] Copre _dispatch_early_cli_modes serialize/compact, _run_registry_mode drift e cache size 256/257."""
    import io
    from _internal.nk_session_handoff import cli_helpers as sh_ch, registry_core as rc, registry_taxonomy as rt

    monkeypatch.setattr(_handoff_cli, "_run_serialize_mode", lambda *_a: 0)
    monkeypatch.setattr(_handoff_cli, "_run_compact_checkpoint_mode", lambda *_a: 0)
    rc_ser = _handoff_cli._dispatch_early_cli_modes(SimpleNamespace(sync_registry=False, verify_registry=False, serialize=True, compact_checkpoint=False), tmp_path, tmp_path)
    rc_cmp = _handoff_cli._dispatch_early_cli_modes(SimpleNamespace(sync_registry=False, verify_registry=False, serialize=False, compact_checkpoint=True), tmp_path, tmp_path)

    stub_drift = type("_StubDrift", (), {"__init__": lambda self, **_k: None, "sync": lambda self, **_k: {"passed": True, "status": "SYNCED"}, "verify": lambda self: {"passed": False, "status": "INVALID"}})
    monkeypatch.setattr(rc, "NKRegistryIndexer", stub_drift)
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    rc_dr = sh_ch._run_registry_mode(_handoff_cli._build_parser().parse_args(["--root", str(tmp_path), "--sync-registry", "--verify-registry"]), tmp_path)
    drift_status = json.loads(buf.getvalue())["status"]

    p256, p257 = tmp_path / "s256.py", tmp_path / "s257.py"
    p256.write_bytes(b"x = 1\n" + b"#" * 250)
    p257.write_bytes(b"x = 1\n" + b"#" * 251)
    mc256 = {(str(p256), p256.stat().st_mtime_ns, 256): {"classes": ["CACHED"]}}
    mc257 = {(str(p257), p257.stat().st_mtime_ns, 257): {"classes": ["CACHED"]}}
    m256 = rt.extract_script_metadata_impl(p256, meta_cache=mc256)["classes"]
    m257 = rt.extract_script_metadata_impl(p257, meta_cache=mc257)["classes"]
    assert (rc_ser, rc_cmp, rc_dr, drift_status, m256, m257) == (0, 0, 1, "DRIFT_DETECTED", [], ["CACHED"])


def _make_mem_cli_stub() -> Tuple[SimpleNamespace, Dict[str, Any]]:
    log: Dict[str, Any] = {"appended": [], "syncs": [], "consolidates": []}
    eng = SimpleNamespace(
        append_episode=lambda ep: log["appended"].append(ep),
        sync_tier1_capsule=lambda output_path=None, profile=None: (
            log["syncs"].append((output_path, profile)) or {"token_cap": 350}
        ),
        consolidate_similar_episodes=lambda domain=None, threshold=0.92: (
            log["consolidates"].append((domain, threshold)) or {"merged_count": 1, "remaining_count": 2}
        ),
        recall_hybrid=lambda domain="", query="": [
            (SimpleNamespace(episode_id="e1", title="T", content="C"), 0.9)
        ],
        close=lambda: None,
    )
    return eng, log


def _collect_m3t_profile_cases(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> List[Any]:
    seen_profiles: List[Any] = []
    seen_bases: List[Path] = []

    def _stub_engine(base_dir: Path | str, profile: Any = None, **_kw: Any) -> SimpleNamespace:
        seen_bases.append(Path(base_dir))
        seen_profiles.append(profile)
        return SimpleNamespace(
            sync_tier1_capsule=lambda **_k: {"token_cap": 350},
            recall_hybrid=lambda **_k: [],
            close=lambda: None,
        )

    def _stub_facade(name: str, default: Any) -> Any:
        if name == "_workspace_root":
            return tmp_path
        if name == "ThreeTierMemoryEngine":
            return _stub_engine
        return default

    monkeypatch.setattr(_mem_core, "_facade_attr", _stub_facade)
    cases = (
        (["m3t", "--recall"], "  CARBON  "),
        (["m3t", "--recall", "--profile", "Argon"], None),
        (["m3t", "--recall", "--profile", "   "], None),
        (["m3t", "--recall"], None),
    )
    rcs: List[int] = []
    for argv, env_prof in cases:
        monkeypatch.setattr(sys, "argv", argv)
        if env_prof is None:
            monkeypatch.delenv("NK_MODEL_PROFILE", raising=False)
        else:
            monkeypatch.setenv("NK_MODEL_PROFILE", env_prof)
        rcs.append(_mem_core.main())
    return [rcs, seen_profiles, [p == (tmp_path / "nk_tracking" / "memory_3tier") for p in seen_bases]]


@pytest.mark.fast
def test_g6_w2b_memory_engine_core_cli_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W2b] Copre _build_cli_parser, _handle_append_cli e _execute_cli_action in engine_core."""
    parser = _mem_core._build_cli_parser()
    parsed = parser.parse_args(["--append", "--title", "TitA", "--tags", "t1, t2", "--json"])
    eng, log = _make_mem_cli_stub()
    rc_app = _mem_core._handle_append_cli(parsed, eng, "standard", SimpleNamespace)
    ns_body = SimpleNamespace(
        append=True, tier1_sync=False, consolidate=False, recall=False,
        domain="ARCH", title="TitB", content="BodyB", tags="", output=None, json=False,
    )
    rc_exec_app = _mem_core._execute_cli_action(ns_body, eng, None, tmp_path, _mem_models.resolve_domain, SimpleNamespace)
    ns_cons = SimpleNamespace(
        append=False, tier1_sync=False, consolidate=True, recall=False,
        domain="ARCH", threshold=0.85, output=None, json=True,
    )
    monkeypatch.setattr(sys, "argv", ["m3t", "--consolidate", "--domain", "ARCH"])
    rc_c1 = _mem_core._execute_cli_action(ns_cons, eng, None, tmp_path, _mem_models.resolve_domain, SimpleNamespace)
    monkeypatch.setattr(sys, "argv", ["m3t", "--consolidate"])
    rc_c2 = _mem_core._execute_cli_action(ns_cons, eng, None, tmp_path, _mem_models.resolve_domain, SimpleNamespace)
    capsys.readouterr()
    assert isinstance(parser, argparse.ArgumentParser)
    assert (type(rc_app), rc_app, type(rc_exec_app), rc_exec_app, rc_c1, rc_c2) == (int, 0, int, 0, 0, 0)
    assert (log["appended"][0].content, log["appended"][0].tags, log["appended"][1].content) == ("TitA", ["t1", "t2"], "BodyB")
    assert log["consolidates"] == [("ARCH", 0.85), (None, 0.85)]


@pytest.mark.fast
def test_g6_w2b_memory_engine_main_profiles_and_facade_rc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W2b] Copre facade nk_session_handoff.main --memory e branch profilo di engine_core.main."""
    monkeypatch.delenv("NK_MODEL_PROFILE", raising=False)
    monkeypatch.setattr(
        sys, "argv",
        ["nk_session_handoff.py", "--memory", "--base-dir", str(tmp_path / "m3t_db"), "--recall", "--query", "wal", "--json"],
    )
    rc_facade = _handoff_mod.main()
    facade_out = json.loads(capsys.readouterr().out)
    prof_res = _collect_m3t_profile_cases(monkeypatch, tmp_path)
    capsys.readouterr()
    assert (type(rc_facade), rc_facade, facade_out["status"]) == (int, 0, "OK")
    assert prof_res == [[0, 0, 0, 0], ["carbon", "argon", None, None], [True, True, True, True]]


@pytest.mark.fast
def test_g6_w2b_memory_models_bm25_stem_and_overlap() -> None:
    """[W2b] Copre PureBM25.__init__, _light_stem_token, _extract_significant_terms e _has_significant_overlap."""
    bm0 = _mem_models.PureBM25([])
    bm1 = _mem_models.PureBM25(["alpha beta gamma"])
    bm2 = _mem_models.PureBM25(["alpha beta gamma", "alpha"])
    stems = (
        _mem_models._light_stem_token("testing"),
        _mem_models._light_stem_token("doing"),
        _mem_models._light_stem_token("python"),
        _mem_models._light_stem_token("relazioni"),
        _mem_models._light_stem_token("azioni"),
    )
    terms_ok = _mem_models._extract_significant_terms("testing alpha")
    terms_empty = _mem_models._extract_significant_terms("ab")
    terms_stop = _mem_models._extract_significant_terms("the and")
    ov_got = (
        _mem_models._has_significant_overlap("", "alpha"),
        _mem_models._has_significant_overlap("a", "a"),
        _mem_models._has_significant_overlap("ab", "xy"),
        _mem_models._has_significant_overlap("ab cd", "xy cd"),
        _mem_models._has_significant_overlap("testing", "tested"),
        _mem_models._has_significant_overlap("alpha", "omega"),
    )
    assert (bm0.avg_doc_len, bm1.avg_doc_len, bm2.avg_doc_len, bm0.score("alpha")) == (1.0, 3.0, 2.0, [])
    assert stems == ("test", "doing", "python", "rela", "azioni")
    assert ("test" in terms_ok, "testing" in terms_ok, "alpha" in terms_ok, terms_empty, terms_stop) == (
        True, True, True, set(), {"the", "and"},
    )
    assert ov_got == (False, False, False, True, True, False)


@pytest.mark.fast
def test_g6_w2c1_ratchet_core_cas_guard_killers(tmp_path: Path) -> None:
    """[W2c1] Copre compute_baseline_file_sha256 e check_baseline_cas in ratchet_core."""
    from _internal.quality_baseline_manager.ratchet_core import check_baseline_cas, compute_baseline_file_sha256

    assert compute_baseline_file_sha256(tmp_path / "missing.json") == ""
    with pytest.raises(OSError):
        compute_baseline_file_sha256(tmp_path)

    f = tmp_path / "quality_baseline.json"
    f.write_text('{"schema_version": 3}', encoding="utf-8")
    sha = compute_baseline_file_sha256(f)
    assert len(sha) == 64
    assert check_baseline_cas(f, None) == (True, sha, None)
    assert check_baseline_cas(f, f" {sha.upper()} ") == (True, sha, None)
    ok_bad, act_bad, err_bad = check_baseline_cas(f, "0" * 64)
    ok_emp, _, err_emp = check_baseline_cas(f, "")
    ok_miss, _, err_miss = check_baseline_cas(tmp_path / "missing.json", "")
    assert (ok_bad, act_bad, err_bad is not None and err_bad["error_code"]) == (False, sha, "BASELINE_CAS_CONFLICT")
    assert (ok_emp, err_emp is not None and err_emp["expected_baseline_sha256"]) == (False, "")
    assert ok_miss is False and err_miss is not None and "atteso=<empty>, attuale=<missing>" in err_miss["message"]


@pytest.mark.fast
def test_g6_w2c1_qbm_cov_totals_and_ratchet_floors(tmp_path: Path) -> None:
    """[W2c1] Copre _extract_coverage_totals e helper floor/rate in ratchet_helpers."""
    from _internal.quality_baseline_manager import _extract_coverage_totals
    from _internal.quality_baseline_manager.ratchet_helpers import (
        MAX_PYTEST_DURATION_CEIL, _has_passing_coverage_floors, _has_passing_rate_and_zeros, _is_below_floor,
    )

    cov_ok = tmp_path / "cov.json"
    cov_ok.write_text(json.dumps({"totals": {"num_statements": 100, "covered_lines": 92, "num_branches": 50, "covered_branches": 42, "percent_covered": 89.0}}), encoding="utf-8")
    cov_zero = tmp_path / "cov_zero.json"
    cov_zero.write_text(json.dumps({"totals": {"num_statements": 0, "covered_lines": 0, "num_branches": 0, "covered_branches": 0}}), encoding="utf-8")
    assert _extract_coverage_totals(cov_ok) == {"statement_coverage_pct": 92.0, "true_branch_coverage_pct": 84.0, "combined_coverage_pct": 89.0}
    assert _extract_coverage_totals(cov_zero) == {"statement_coverage_pct": 0.0, "true_branch_coverage_pct": 0.0, "combined_coverage_pct": 0.0}
    assert (_is_below_floor({"a": 84.9}, 85.0, "a"), _is_below_floor({"a": 85.0}, 85.0, "a"), _is_below_floor({}, 85.0, "a")) == (True, False, False)
    assert _has_passing_coverage_floors({"combined_coverage_pct": 50.0, "statement_coverage_pct": 95.0, "true_branch_coverage_pct": 90.0}) is False
    assert _has_passing_coverage_floors({"combined_coverage_pct": 90.0, "statement_coverage_pct": 80.0, "true_branch_coverage_pct": 80.0}) is False
    assert _has_passing_coverage_floors({"combined_coverage_pct": 90.0, "statement_coverage_pct": 90.0, "true_branch_coverage_pct": 70.0}) is False
    assert _has_passing_coverage_floors({"combined_coverage_pct": 90.0, "statement_coverage_pct": 90.0, "true_branch_coverage_pct": 80.0}) is True
    assert (_has_passing_rate_and_zeros({"pass_rate_pct": 99.9}), _has_passing_rate_and_zeros({"failed_tests": 1}), _has_passing_rate_and_zeros({"tests_skipped": 1})) == (False, False, False)
    assert (_has_passing_rate_and_zeros({"pytest_duration_s": MAX_PYTEST_DURATION_CEIL + 0.1}), _has_passing_rate_and_zeros({"pass_rate_pct": 100.0, "failed_tests": 0, "tests_skipped": 0, "pytest_duration_s": MAX_PYTEST_DURATION_CEIL})) == (False, True)


@pytest.mark.fast
def test_g6_w2c1_qbm_init_sast_and_unit_stmt_killers(tmp_path: Path) -> None:
    """[W2c1] Copre _extract_coverage_totals num_statements==1 e _measure_live_sast_violations."""
    from _internal.quality_baseline_manager import _extract_coverage_totals, _measure_live_sast_violations

    cov_one = tmp_path / "cov_one.json"
    cov_one.write_text(json.dumps({"totals": {"num_statements": 1, "covered_lines": 1, "num_branches": 0, "covered_branches": 0}}), encoding="utf-8")
    assert _extract_coverage_totals(cov_one)["statement_coverage_pct"] == 100.0
    bad_py = tmp_path / "scripts" / "bad.py"
    bad_py.parent.mkdir(parents=True)
    bad_py.write_text('eval("1")\n', encoding="utf-8")
    assert _measure_live_sast_violations(tmp_path, set(), include_staging=False) == 1


@pytest.mark.fast
def test_g6_w2d3_memory_facade_staging_and_cold_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2d3] Copre _registered_facades_extra, _sync_staging_internal_paths, rotate_circular_backups e _recover_corrupt_cold_gzip."""
    import gzip

    hit = SimpleNamespace(__nk_facade__="memory_3tier_engine")
    miss = SimpleNamespace(__nk_facade__="other_mod")
    monkeypatch.setitem(sys.modules, "_test_m3t_hit", hit)
    monkeypatch.setitem(sys.modules, "_test_m3t_miss", miss)
    monkeypatch.setitem(sys.modules, "_test_m3t_none", None)
    facs = _mem_models._registered_facades_extra()
    assert (isinstance(facs, list), hit in facs, miss not in facs, None not in facs) == (True, True, True, True)

    int_pkg = importlib.import_module("_internal")
    sub_pkg = importlib.import_module("_internal.memory_3tier_engine")
    monkeypatch.setattr(int_pkg, "__path__", list(int_pkg.__path__))
    monkeypatch.setattr(sub_pkg, "__path__", list(sub_pkg.__path__))
    stg_scripts = tmp_path / ".staging" / "scripts"
    (stg_scripts / "_internal" / "memory_3tier_engine").mkdir(parents=True)
    non_stg = tmp_path / "prod" / "scripts"
    (non_stg / "_internal").mkdir(parents=True)
    _mem_models._sync_staging_internal_paths(stg_scripts)
    _mem_models._sync_staging_internal_paths(non_stg)
    assert (
        str(stg_scripts / "_internal") in int_pkg.__path__,
        str(stg_scripts / "_internal" / "memory_3tier_engine") in sub_pkg.__path__,
        str(non_stg / "_internal") not in int_pkg.__path__,
    ) == (True, True, True)

    b_dir = tmp_path / "bkp"
    empty_f, one_f = tmp_path / "empty.txt", tmp_path / "one.txt"
    empty_f.write_bytes(b"")
    one_f.write_bytes(b"x")
    _mem_models.rotate_circular_backups(empty_f, depth=2, backup_dir=b_dir)
    _mem_models.rotate_circular_backups(one_f, depth=2, backup_dir=b_dir)
    assert ((b_dir / "empty.txt.bak_1").exists(), (b_dir / "one.txt.bak_1").read_bytes()) == (False, b"x")

    ep1 = _mem_models.MemoryEpisode(episode_id="ep1", domain="OPS", title="T1", content="C1").model_dump_json() + "\n"
    ep2 = _mem_models.MemoryEpisode(episode_id="ep2", domain="OPS", title="T2", content="C2").model_dump_json() + "\n"
    cold_f = tmp_path / "cold.jsonl.gz"
    cold_f.write_bytes(gzip.compress(ep1.encode("utf-8")) + b"\x00\xff" + gzip.compress(ep2.encode("utf-8")))
    eps: List[Any] = []
    _sqlite_store._recover_corrupt_cold_gzip(cold_f, eps, set())
    assert [e.episode_id for e in eps] == ["ep1", "ep2"]


@pytest.mark.fast
def test_g6_w2d3_handoff_capsule_backscan_and_t11_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2d3] Copre _format_safe_capsule_lines, _apply_backscan_line e compile_template_11_prompt."""
    import collections

    c160, c161 = "A" * 160, "B" * 161
    r160 = json.loads(_tr_cursor._format_safe_capsule_lines([json.dumps({"step": 1, "content": c160})], max_chars=500))
    r161 = json.loads(_tr_cursor._format_safe_capsule_lines([json.dumps({"step": 2, "content": c161})], max_chars=500))
    budget_out = _tr_cursor._format_safe_capsule_lines(['{"step": 1}', '{"step": 2}', '{"step": 3}'], max_chars=25)
    assert (r160["content"], r161["content"], budget_out) == (c160, "B" * 160 + "...", '{"step": 2}\n{"step": 3}')

    st: Dict[str, Any] = {
        "rev": collections.deque(maxlen=10), "steps": 0, "post_bytes": 0,
        "hit_cp": False, "last_tok": None, "comp_cnt": 0, "last_uts": "",
    }
    stopped = _tr_cursor._apply_backscan_line(b"   ", st, False)
    assert (stopped, st["post_bytes"], st["steps"]) == (False, 4, 0)

    monkeypatch.setattr(_sh_const, "_resolve_eff_workspace_root", lambda: tmp_path)
    hub_norm = str(tmp_path.resolve()).replace("\\", "/")
    p_ws = _sh_const.compile_template_11_prompt("   ", "MS-1", "")
    p_ext = _sh_const.compile_template_11_prompt(str(tmp_path / "ext"), "MS-1", "")
    assert (
        f"`{hub_norm}`" in p_ws,
        "python -B -u scripts/nk_session_bootstrap.py" in p_ws,
        f'"{hub_norm}/scripts/nk_session_bootstrap.py"' in p_ext,
    ) == (True, True, True)


@pytest.mark.fast
def test_g6_w2d3_handoff_cli_main_and_fastguard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W2d3] Copre cli.main dry-run/tokens e _read_fastguard_ts_from_file/_read_fastguard_session_start_ns."""
    tr = tmp_path / "tr.jsonl"
    tr.write_bytes(b'{"content":"' + b"x" * 381 + b'"}\n')
    rc = _handoff_cli.main([
        "--root", str(tmp_path), "--transcript", str(tr), "--persist-brief-id", "IB-DRY", "--dry-run", "--json",
    ])
    payload = json.loads(capsys.readouterr().out)
    assert (
        rc,
        (tmp_path / "nk_tracking" / "reports_and_briefs" / "IB-DRY.md").exists(),
        "intent_brief_path" in payload["metadata"],
        payload["metadata"]["tokens"],
    ) == (0, False, False, 99)

    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    fg0, fg1 = hooks_dir / "fastguard_fg0.json", hooks_dir / "fastguard_fg1.json"
    fg0.write_text('{"session_start_ns": 0, "created_at": 5}', encoding="utf-8")
    fg1.write_text('{"session_start_ns": 1}', encoding="utf-8")
    for cid in ("", "auto", "default_x", "bad!cid", "valid_1"):
        (hooks_dir / f"fastguard_{cid}.json").write_text('{"session_start_ns": 777}', encoding="utf-8")
    assert (_sh_eco._read_fastguard_ts_from_file(fg0), _sh_eco._read_fastguard_ts_from_file(fg1)) == (5_000_000_000, 1)
    assert (
        _sh_eco._read_fastguard_session_start_ns(tmp_path, ""),
        _sh_eco._read_fastguard_session_start_ns(tmp_path, "auto"),
        _sh_eco._read_fastguard_session_start_ns(tmp_path, "default_x"),
        _sh_eco._read_fastguard_session_start_ns(tmp_path, "bad!cid"),
        _sh_eco._read_fastguard_session_start_ns(tmp_path, "valid_1"),
    ) == (0, 0, 0, 0, 777)


@pytest.mark.fast
def test_g6_w2d3_registry_meta_trim_and_qbm_oracle_lock(tmp_path: Path) -> None:
    """[W2d3] Copre extract_script_metadata_impl, _trim_text, _resolve_locked_target_file e _check_single_oracle_entry."""
    from _internal.nk_session_handoff import registry_taxonomy as rt

    p_attr, p_doc, p_both = tmp_path / "a.py", tmp_path / "d.py", tmp_path / "b.py"
    p_attr.write_text('__nk_domain__ = "dom-03"\n', encoding="utf-8")
    p_doc.write_text("# @domain_id: dom-04\n", encoding="utf-8")
    p_both.write_text('"""@domain_id: DOM-01"""\n__nk_domain__ = "dom-03"\n', encoding="utf-8")
    assert (
        rt.extract_script_metadata_impl(p_attr)["domain_id"],
        rt.extract_script_metadata_impl(p_doc)["domain_id"],
        rt.extract_script_metadata_impl(p_both)["domain_id"],
        rt._trim_text("abcdefghij", limit=7),
        rt._trim_text("abcdefghij", limit=10),
    ) == ("DOM-03", "DOM-04", "DOM-01", "abcd...", "abcdefghij")

    custom_dir = tmp_path / "locked_sub"
    custom_dir.mkdir()
    f_custom, f_root = custom_dir / "a.py", tmp_path / "b.py"
    f_custom.write_text("x = 1\n", encoding="utf-8")
    f_root.write_text("y = 2\n", encoding="utf-8")
    a_miss = _ratchet_core._check_single_oracle_entry(tmp_path, custom_dir, "a.py", None, None, None, {})
    a_files = _ratchet_core._check_single_oracle_entry(tmp_path, custom_dir, "a.py", None, {"a.py": None}, None, {})
    a_locked = _ratchet_core._check_single_oracle_entry(tmp_path, custom_dir, "a.py", None, None, {"a.py": None}, {})
    assert (
        _ratchet_core._resolve_locked_target_file(tmp_path, custom_dir, "a.py"),
        _ratchet_core._resolve_locked_target_file(tmp_path, None, "b.py"),
        a_miss["current_value"],
        a_files["current_value"],
        a_locked["current_value"],
    ) == (f_custom.resolve(), f_root.resolve(), "MISSING_DIGEST", "None", "None")


@pytest.mark.fast
def test_g6_w4_mut_registry_and_subagent_resolve(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W4] Uccide mutanti su registry_core e resolve_skill_native_subagent_impl."""
    from _internal.nk_session_handoff import registry_core as rc, registry_taxonomy as tax

    mmap = {"DOM-01": "mode_a", "DOM-03": "mode_c"}
    valid = ("mode_a", "mode_b", "mode_c", "mode_d")
    assert rc._skill_mode_from_parsed({"read_only": True, "default_mode": "mode_b"}, "DOM-03", mmap, valid) == "mode_d"
    assert rc._skill_mode_from_parsed({"read_only": False, "default_mode": "mode_b"}, "DOM-03", mmap, valid) == "mode_b"
    assert rc._skill_mode_from_parsed({"read_only": False, "default_mode": "bad"}, "DOM-03", mmap, valid) == "mode_c"

    hub_md = tmp_path / "hub.md"
    hub_md.write_text("---\nname: NK-Orchestrator\ndashboard_node: Hub\nrouting_keywords: [\"alpha\"]\n---\n", encoding="utf-8")
    assert rc._extract_skill_route_tuple("NK-Orchestrator", hub_md, "DOM-01", mmap, valid) is None

    empty_ws = tmp_path / "empty_ws"
    empty_ws.mkdir()
    with monkeypatch.context() as mp:
        mp.setattr(rc, "get_skill_routing_rules", lambda ws: (("NK-B", "DOM-03", "BUILD", "NK-Builder-Agent", ("kw",)),))
        mp.setattr(rc, "get_skill_mode_map", lambda ws: {"NK-B": "mode_b"})
        fb_routes = rc.NKRegistryIndexer(workspace_root=empty_ws)._collect_staged_skill_routes(mmap, valid)
    assert fb_routes == [("NK-B", "DOM-03", "BUILD", "mode_b", ("kw",))]

    ws_b = tmp_path / "ws_b"
    sk_dir = ws_b / ".agents" / "skills" / "NK-Builder"
    sk_dir.mkdir(parents=True)
    kw32, kw33 = "a" * 32, "b" * 33
    (sk_dir / "SKILL.md").write_text(f"---\nname: NK-Builder\ndomain_id: DOM-03\nrouting_keywords: [\"{kw32}\", \"{kw33}\"]\n---\n", encoding="utf-8")
    disp = rc.NKRegistryIndexer(workspace_root=ws_b).build_intent_dispatch_table()
    assert kw32 in disp and kw33 not in disp

    assert tax.resolve_skill_native_subagent_impl("X", "DOM-02", {"native_subagent": "Custom"}) == "Custom"
    assert tax.resolve_skill_native_subagent_impl("NK-Oracle-Evaluator", "DOM-03", "invalid") == "NK-RSI-Auditor"  # type: ignore[arg-type]
    assert tax.resolve_skill_native_subagent_impl("X", "DOM-02", {}) == "NK-Specifier-Agent"
