# -*- coding: utf-8 -*-
"""
Suite Fast Grid-7 G6 (C-061..C-067): Memory 3-Tier, Handoff V2, Sentry, Compliance e QBM.
Modulo: tests/test_g6_fast.py.
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import importlib
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict

import pytest
from conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g6]

_mem_mod = load_nk_script_module("memory_3tier_engine")
_sqlite_store = importlib.import_module("_internal.memory_3tier_engine.sqlite_store")
_search_mod = importlib.import_module("_internal.memory_3tier_engine.search_bm25_dense")
_tier1_mod = importlib.import_module("_internal.memory_3tier_engine.tier1_capsule")

_handoff_mod = load_nk_script_module("nk_session_handoff")
_lane_iso = importlib.import_module("_internal.nk_session_handoff.lane_isolation")
_handoff_contracts = importlib.import_module("schemas.handoff_contracts")
from _internal.nk_session_handoff import (  # noqa: E402
    cli as _handoff_cli,
    context_view as _ctx_view,
    transcript_cursor as _tr_cursor,
)

_sentry_mod = load_nk_script_module("nk_context_sentry")
_comp_mod = load_nk_script_module("nk_compliance_checker")
_tr_mod = load_nk_script_module("nk_transcript_tools")
from _internal.nk_transcript_tools import locate_helper as _locate_helper  # noqa: E402

_qbm_mod = load_nk_script_module("quality_baseline_manager")
_ratchet_core = importlib.import_module("_internal.quality_baseline_manager.ratchet_core")
_recal_helpers = importlib.import_module("_internal.quality_baseline_manager.recalibrate_helpers")
_qbm_cli = importlib.import_module("_internal.quality_baseline_manager.cli")
from _internal.quality_baseline_manager import constants as _qbm_const  # noqa: E402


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
    tests: int = 100, comb: float = 90.0, stmt: float = 90.0, branch: float = 80.0
) -> Dict[str, Any]:
    """Costruisce il payload canonico a 12 chiavi per Quality Baseline Manager."""
    return {
        "total_golden_tests": tests,
        "unit_tests_total": tests,
        "unit_tests_passed": tests,
        "unit_tests_pass_pct": 100.0,
        "pass_rate_pct": 100.0,
        "failed_tests": 0,
        "tests_skipped": 0,
        "pytest_duration_s": 4.2,
        "statement_coverage_pct": stmt,
        "true_branch_coverage_pct": branch,
        "combined_coverage_pct": comb,
        "sast_critical_violations": 0,
    }


def _write_jsonl(path: Path, rows: list[Dict[str, Any]]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


def _verify_qbm_lane_root_and_env(ws: Path, tmp_path: Path) -> None:
    """Verifica risoluzione root lane .staging/lanes/<id>/ e _build_qbm_env a 4 worker."""
    _qbm_bench = importlib.import_module("_internal.quality_baseline_manager.benchmark_runner")
    lane_bl = ws / ".staging" / "lanes" / "p2_docs" / "nk_tracking" / "quality_baseline.json"
    stg_bl = ws / ".staging" / "nk_tracking" / "quality_baseline.json"
    prod_bl = ws / "nk_tracking" / "quality_baseline.json"
    assert _qbm_const._strip_staging_base(lane_bl) == ws.resolve()
    assert _qbm_const._strip_staging_base(stg_bl) == ws.resolve()
    assert _qbm_const._strip_staging_base(Path("x/.staging/a.json")) == Path("x").resolve()
    assert _qbm_const._strip_staging_base(Path(".staging/a.json")) == Path(".").resolve()
    assert _qbm_const._strip_staging_base(prod_bl) is None
    assert _qbm_const._resolve_workspace_root_from_baseline(str(lane_bl)) == ws.resolve()
    assert _qbm_const._resolve_workspace_root_from_baseline(str(prod_bl)) == ws.resolve()
    assert _qbm_const._resolve_workspace_root_from_baseline(str(tmp_path / "other.json")).is_dir()
    assert Path(_qbm_const._resolve_default_baseline_path()).name == _qbm_const.BASELINE_FILENAME
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("NK_PYTEST_WORKERS", raising=False)
        mp.setenv("COV_CORE_SOURCE", "scripts")
        mp.setattr(os, "cpu_count", lambda: None)
        env = _qbm_bench._build_qbm_env()
        assert env["NK_PYTEST_WORKERS"] == "4"
        assert "COV_CORE_SOURCE" not in env
        assert env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"


def test_c061_memory_sqlite_wal_upsert_and_idempotency(tmp_path: Path) -> None:
    """C-061: Verifica SQLite WAL store, upsert FTS5 e idempotenza in memory_3tier_engine."""
    eng = _mem_mod.ThreeTierMemoryEngine(
        base_dir=tmp_path / "mem", cache_dir=tmp_path / "cache", profile="generation"
    )
    eng._cold_fts_db_path = tmp_path / "cold_fts5.db"
    ep1 = _mem_mod.MemoryEpisode(
        episode_id="ep1", domain="OPS", title="WAL lock fix", content="Use busy_timeout 5000", tags=["wal"]
    )
    ep2 = _mem_mod.MemoryEpisode(
        episode_id="ep2", domain="OPS", title="Backup rotate", content="Circular backup depth two", tags=["bak"]
    )
    _sqlite_store.archive_to_tier3_impl(eng.base_dir, "01_Bug_Diagnostics", [ep1, ep2])
    first = eng.get_tier3_episodes("OPS")
    second = eng.get_tier3_episodes("OPS")
    cold_file = eng.base_dir / "01_Bug_Diagnostics" / "archive.cold.jsonl.gz"
    fts_hits = eng._search_cold_fts5(cold_file, "busy_timeout")
    assert _mem_mod.resolve_domain("OPS") == "01_Bug_Diagnostics"
    assert [e.episode_id for e in first] == ["ep1", "ep2"]
    assert len(second) == 2
    assert fts_hits[0].episode_id == "ep1"
    _check_wal_and_meta(eng._cold_fts_db_path, 2)
    ep3 = _mem_mod.MemoryEpisode(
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
    ep_a = _mem_mod.MemoryEpisode(
        episode_id="a1", domain="ARCH", title="SQLite WAL", content="Prevent WinError 32 lock", tags=["sqlite"]
    )
    ep_b = _mem_mod.MemoryEpisode(
        episode_id="b1", domain="ARCH", title="CSS Grid", content="Tailwind responsive spacing", tags=["ui"]
    )
    hits = _search_mod.HybridRRFSearchEngine().search("WinError sqlite", [ep_b, ep_a], top_k=2)
    assert hits[0][0].episode_id == "a1"
    t1 = _tier1_mod.Tier1CoreMemory(token_cap=12, profile="standard")
    t1.set_item("ARCH", "low", "alpha beta gamma delta epsilon", priority=1)
    t1.set_item("ARCH", "high", "keep rule", priority=9)
    assert "keep rule" in t1.get_context_string("ARCH")
    assert _tier1_mod.Tier1CoreMemory(profile="generation").token_cap == 1200
    eng = _mem_mod.ThreeTierMemoryEngine(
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
    prod_p = _lane_iso.resolve_lane_prod_counterpart(ws, ".staging/lanes/grid_g6/scripts/demo.py")
    assert prod_p == (ws / "scripts" / "demo.py").resolve()
    cls_ext = _lane_iso.classify_lane_staging_rel(ws, ".staging/lanes/grid_g6/scripts/demo.py", ["cid_unknown"])
    assert cls_ext == "EXTERNAL_CONCURRENT"
    coh_ok = _lane_iso.verify_anchor_commit_train_coherence(ws, {"seq": 0})
    coh_bad = _lane_iso.verify_anchor_commit_train_coherence(ws, {"seq": 99})
    assert coh_ok["coherent"] is True
    assert coh_bad["status"] == "DRIFT"


def test_c064_context_sentry_drift_and_saturation_signals(tmp_path: Path) -> None:
    """C-064: Verifica rilevamento drift, saturazione semaforica e reset compattazione in nk_context_sentry."""
    sentry = _sentry_mod.NKContextSentry(workspace_root=tmp_path, profile="generation")
    assert sentry.get_traffic_light_status(5, 1000, profile="generation")["status"] == "GREEN"
    warn_res = sentry.get_traffic_light_status(
        5, 1000, profile="generation", actual_context_tokens=_sentry_mod.GENERATION_ACTUAL_WARN_TOKENS
    )
    red_res = sentry.get_traffic_light_status(
        5, 1000, profile="generation", actual_context_tokens=_sentry_mod.GENERATION_ACTUAL_RED_TOKENS
    )
    assert warn_res["status"] == "WARN"
    assert red_res["status"] == "RED"
    assert sentry.build_standalone_report(profile="generation")["mode"] == "CLI_STANDALONE"
    tr_path = tmp_path / "transcript.jsonl"
    oversized = "x" * (_sentry_mod.SWARM_MSG_HARD_CAP + 200)
    _write_jsonl(
        tr_path,
        [
            {"source": "MODEL", "content": "old " * 200},
            {"source": "SYSTEM", "content": "<CONTEXT_SUMMARY> compacted checkpoint"},
            {
                "source": "SYSTEM",
                "sender": "agent_a",
                "actual_context_tokens": _sentry_mod.GENERATION_ACTUAL_WARN_TOKENS,
                "content": f"<SYSTEM_MESSAGE>[Message] sender=agent_a content={oversized}</SYSTEM_MESSAGE>",
            },
        ],
    )
    rep = sentry.analyze_transcript(tr_path, profile="generation")
    assert rep["step_count"] == 2
    assert rep["swarm_hygiene_violations_count"] >= 1
    assert rep["actual_context_tokens"] == _sentry_mod.GENERATION_ACTUAL_WARN_TOKENS
    assert rep["status"] == "WARN"


def test_c065_compliance_checker_rules_and_ste100_audit(tmp_path: Path) -> None:
    """C-065: Verifica regole nk_compliance_checker, holdout/staging bypass e lint STE100 su tmp_path."""
    clean_tr = tmp_path / "clean_transcript.jsonl"
    _write_jsonl(
        clean_tr,
        [
            {"source": "USER", "content": "ok"},
            {"source": "MODEL", "content": "Analisi completata."},
        ],
    )
    clean_res = _comp_mod.NKComplianceChecker(workspace_root=tmp_path).audit_transcript(clean_tr)
    assert clean_res["status"] == "PASS"
    assert clean_res["scores"]["procedural_score"] == 100
    bad_tr = tmp_path / "bad_transcript.jsonl"
    _write_jsonl(
        bad_tr,
        [
            {
                "source": "MODEL",
                "tool_calls": [
                    {"name": "read_file", "arguments": {"Path": "nk_tracking/oracle_holdout/x.py"}},
                    {"name": "write_file", "arguments": {"TargetFile": "NK Proget/Online/app.py"}},
                ],
            }
        ],
    )
    bad_res = _comp_mod.NKComplianceChecker(workspace_root=tmp_path).audit_transcript(bad_tr)
    assert bad_res["status"] == "FAIL"
    assert bad_res["metrics"]["holdout_read_calls"] >= 1
    assert bad_res["metrics"]["online_write_calls"] >= 1
    assert _comp_mod._is_production_code_write("scripts/app.py") is True
    assert _comp_mod._is_production_code_write(".staging/lanes/grid_g6/app.py") is False
    assert _tr_mod.verify_ste100_compliance("Il sistema valida i dati.\n")["passed"] is True
    bad_ste = _tr_mod.verify_ste100_compliance(
        "Questa frase contiene molte parole aggiuntive per superare il limite massimo consentito di venti parole — con inciso vietato.\n"
    )
    assert bad_ste["passed"] is False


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
    grid_ok = _ratchet_core.check_baseline_compliance(str(b_path), _make_qbm_12_metrics(45, 90.0, 90.0, 80.0))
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
    """C-067: Verifica payload 12-chiavi recalibrate_helpers e propagazione --reason in CLI."""
    b_path = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(b_path), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    res_h = _recal_helpers._build_and_apply_recalibration(
        str(b_path), 96, True, 5.2, 87.5, update_fn=_qbm_mod.update_baseline_metrics,
        statement_coverage_pct=87.5, true_branch_coverage_pct=77.5, reason="Helper recal",
    )
    assert res_h["status"] == "UPDATED"
    rc_no, out_no, _ = call_script_main_captured(
        _qbm_mod, ["--file", str(b_path), "--recalibrate", "--target-tests", "95", "--allow-ratchet-down", "--json"]
    )
    assert rc_no == 1
    assert json.loads(out_no)["status"] == "REJECTED"
    payload_12 = json.dumps(_make_qbm_12_metrics(95, 86.0, 86.0, 76.0))
    rc_ok, out_ok, _ = call_script_main_captured(
        _qbm_mod,
        ["--file", str(b_path), "--update", payload_12, "--allow-ratchet-down", "--reason", "CLI reason 67", "--json"],
    )
    parsed = json.loads(out_ok)
    assert rc_ok == 0
    assert parsed["ratchet_reason"] == "CLI reason 67"
    saved = json.loads(b_path.read_text(encoding="utf-8"))
    assert saved["history"][-1]["reason"] == "CLI reason 67"
    assert set(_qbm_mod.REQUIRED_RATCHET_KEYS).issubset(saved["metrics"].keys())
    rc_ro, _, _ = call_script_main_captured(_qbm_mod, ["--file", str(b_path), "--check-only", "--update", "--json"])
    assert rc_ro == 1
    assert _qbm_cli._build_cli_parser() is not None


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


def test_handoff_cli_and_context_view_branches(tmp_path: Path) -> None:
    """Copre rami CLI nk_session_handoff e generazione delta/profili in context_view."""
    ws = tmp_path / "cli_ws"
    (ws / ".staging" / "lanes" / "grid_g6").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "grid_g6" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "nk_tracking" / "handoff").mkdir(parents=True)
    (ws / "nk_tracking" / "handoff" / "session_handoff_latest.json").write_text(
        json.dumps({"pending_actions": ["R1"], "last_summary": "Done", "last_failed_checks": ["c1"]}), encoding="utf-8"
    )
    assert _handoff_cli._normalize_cli_conv_id("auto") is None
    assert _handoff_cli._resolve_auto_t11_flag(True, False, True, 0, None) is False
    assert _handoff_cli._resolve_auto_t11_flag(True, False, True, 2, None) is True
    rc_turn, _, _ = call_script_main_captured(_handoff_mod, ["--root", str(ws), "--turn", "invalid"])
    rc_wave, _, _ = call_script_main_captured(_handoff_mod, ["--root", str(ws), "--record-wave", '{"wave_index": 1, "tasks": [{"id": "t1"}]}', "--dry-run"])
    rc_werr, _, _ = call_script_main_captured(_handoff_mod, ["--root", str(ws), "--record-wave", "{bad"])
    rc_auto, _, _ = call_script_main_captured(_handoff_mod, ["--root", str(ws), "--auto-checkpoint", "--dry-run", "--conversation-id", "cid_cli", "--turn", "2"])
    rc_ser, _, _ = call_script_main_captured(_handoff_mod, ["--root", str(ws), "--serialize", "--dry-run", "--mode", "PASSIVE_STANDBY", "--conversation-id", "cid_ser", "--json"])
    assert rc_turn == 2
    assert rc_wave == 0
    assert rc_werr == 2
    assert rc_auto == 0
    assert rc_ser == 0
    with pytest.raises(ValueError):
        _ctx_view.generate_active_context_view(root=ws, output_path=tmp_path / "escape.md")
    ctx_std = _ctx_view.generate_active_context_view(root=ws, profile="standard", dry_run=True, lane_id="grid_g6", conversation_id="cid_ctx")
    assert ctx_std["max_tokens"] == 350
    assert "grid_g6" in ctx_std["content"]


def test_handoff_transcript_cursor_backscan_and_resume(tmp_path: Path) -> None:
    """Copre backscan O(1), cache incrementale delta e format_safe_capsule in transcript_cursor."""
    cap = _tr_cursor._format_safe_capsule_lines([" ", json.dumps({"source": "MODEL", "content": "a" * 200}), "bad-" + ("z" * 210)], max_chars=250)
    assert "..." in cap
    assert _tr_cursor._format_scalar_ts(True) == ""
    assert "T" in _tr_cursor._format_scalar_ts(1_700_000_000_000)
    tr_empty = tmp_path / "empty.jsonl"
    tr_empty.write_text("", encoding="utf-8")
    assert _tr_cursor.extract_transcript_telemetry_v2(tr_empty)["steps"] == 0
    tr = tmp_path / "cursor.jsonl"
    raw_init = (
        json.dumps({"source": "USER", "timestamp": 1700000000, "content": "hi"}) + "\n"
        + json.dumps({"source": "SYSTEM", "type": "COMPACTION", "content": "<CONTEXT_SUMMARY> ok"}) + "\n"
        + json.dumps({"source": "MODEL", "input_tokens": 300, "cache_read_tokens": 50, "content": "step1"})
    )
    tr.write_text(raw_init, encoding="utf-8")
    t1 = _tr_cursor.extract_transcript_telemetry_v2(tr)
    assert t1["compaction_count"] == 1
    assert t1["actual_tokens"] == 350
    assert t1["last_user_timestamp"] != ""
    s_fast = _tr_cursor._read_transcript_summary_fast(str(tr))
    assert s_fast[0] == 2
    tr.write_text(raw_init + "\n" + json.dumps({"source": "MODEL", "input_tokens": 420, "content": "step2"}) + "\n{not_json", encoding="utf-8")
    t2 = _tr_cursor.extract_transcript_telemetry_v2(tr)
    assert t2["actual_tokens"] == 420
    assert t2["steps"] >= 3


def test_qbm_constants_and_locate_helper_branches(tmp_path: Path) -> None:
    """Copre constants QBM (oracle_lock, fallback v1) e locate_helper (discovery, hydration, events)."""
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
    target_f = ws / "tests" / "t.py"
    target_f.write_bytes(b"assert 1 == 1\n")
    b_path = ws / "nk_tracking" / "quality_baseline.json"
    lock_p = ws / "nk_tracking" / "oracle_lock.json"
    lock_p.write_text("[]", encoding="utf-8")
    assert "INVALID_ROOT" in str(_qbm_const._verify_oracle_lock_coherence(str(b_path)))
    f_sha = hashlib.sha256(b"assert 1 == 1\n").hexdigest()
    comb_sha = hashlib.sha256(json.dumps({"t.py": f_sha}, sort_keys=True).encode("utf-8")).hexdigest()
    lock_p.write_text(json.dumps({"target": str(ws / "tests"), "files": {"t.py": f_sha}, "combined_sha256": comb_sha}), encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(b_path)) == []
    _verify_qbm_lane_root_and_env(ws, tmp_path)
    brain, main_tr = _setup_locate_brain(tmp_path)
    assert _locate_helper.locate_transcript()[1] == 2
    assert _locate_helper.locate_transcript(conversation_id="cid_main", brain_dir=brain)[1] == 0
    assert _locate_helper.discover_active_main_transcript(brain_dir=brain) == main_tr.resolve()
    recs = _locate_helper.load_transcript_records(main_tr, only_after_last_turn=True, hydrate_truncated=True)
    assert recs[0]["content"] == "hydrated_ok"
    assert _locate_helper.count_transcript_steps(main_tr)[0] >= 3
    assert len(_locate_helper.parse_transcript_events(main_tr)) == 3


def test_d4_lane_isolation_atomic_write_checked_blocks_reparse_before_resolve(tmp_path: Path) -> None:
    """[C-063] Verifica blocco reparse point prima di resolve in _atomic_write_checked."""
    from _internal.nk_session_handoff.lane_isolation import _atomic_write_checked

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


@pytest.mark.fast
def test_g6_sqlite_store_corrupt_cold_and_tier2_bak_recovery(tmp_path: Path) -> None:
    """Copre recupero gzip corrotto, fast-skip cache SQLite e fallback .bak_1 in sqlite_store."""
    assert _sqlite_store.read_cold_archive_impl(tmp_path / "missing.gz") == []
    ep1 = _mem_mod.MemoryEpisode(episode_id="c1", domain="OPS", title="Cold", content="Data", tags=["c"])
    cold_gz = tmp_path / "archive.cold.jsonl.gz"
    cold_gz.write_bytes(gzip.compress((ep1.model_dump_json() + "\n").encode("utf-8")) + b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x02\xff\xab")
    recovered = _sqlite_store.read_cold_archive_impl(cold_gz)
    assert [e.episode_id for e in recovered] == ["c1"]

    eng = _mem_mod.ThreeTierMemoryEngine(base_dir=tmp_path / "m_cold", cache_dir=tmp_path / "c_cold", profile="generation")
    eng._cold_fts_db_path = tmp_path / "cold_skip.db"
    first = _sqlite_store.get_cached_cold_episodes_impl(eng, cold_gz)
    second = _sqlite_store.get_cached_cold_episodes_impl(eng, cold_gz)
    assert len(first) == 1
    assert len(second) == 1
    assert _sqlite_store.search_cold_fts5_impl(eng, cold_gz, "   ") == []

    t2_file = tmp_path / "episodes.jsonl"
    t2_file.write_text("{broken\n", encoding="utf-8")
    t2_file.with_name("episodes.jsonl.bak_1").write_text(ep1.model_dump_json() + "\n", encoding="utf-8")
    assert [e.episode_id for e in _sqlite_store.load_tier2_raw_impl(t2_file)] == ["c1"]


@pytest.mark.fast
def test_g6_tier1_shadow_cache_consolidate_and_bm25_edges(tmp_path: Path) -> None:
    """Copre shadow cache hit/mismatch, consolidamento polarita opposta e edge BM25/Dense."""
    t1 = _tier1_mod.Tier1CoreMemory(token_cap=50, profile="standard")
    assert t1.get_token_usage("BAD_DOM") == 0
    assert t1.get_context_string("BAD_DOM") == ""

    eng = _mem_mod.ThreeTierMemoryEngine(base_dir=tmp_path / "m_cons", cache_dir=tmp_path / "c_cons", profile="standard")
    ep1 = _mem_mod.MemoryEpisode(episode_id="e1", domain="ARCH", title="Always stage", content="Always use staging lane", tags=["stg"], metadata={"source_url": "https://x"})
    ep2 = _mem_mod.MemoryEpisode(episode_id="e2", domain="ARCH", title="Always stage", content="Always use staging lane ok", tags=["stg2"])
    ep3 = _mem_mod.MemoryEpisode(episode_id="e3", domain="ARCH", title="Never stage", content="Never use staging lane", tags=["neg"])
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
    from _internal.nk_session_handoff import templates_compiler as tc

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
def test_g6_lane_isolation_session_guard_and_hash_drift(tmp_path: Path) -> None:
    """Copre is_session_dir_protected, write_session_isolated_files e drift hash commit_train."""
    assert _lane_iso.is_session_dir_protected(tmp_path, "auto") is False
    assert _lane_iso.is_session_dir_protected(tmp_path, "default_01") is False

    sess_dir = tmp_path / "sessions" / "cid_x"
    latest_f = tmp_path / "latest.json"
    written = _lane_iso.write_session_isolated_files(tmp_path, sess_dir, "state.json", b'{"ok":1}', latest_file=latest_f)
    assert written == (sess_dir / "state.json").resolve()
    assert latest_f.is_file()

    assert _lane_iso.resolve_lane_prod_counterpart(tmp_path, ".staging/lanes/l1/../escape.py") == tmp_path.resolve()
    assert _lane_iso.classify_lane_staging_rel(tmp_path, "scripts/normal.py", ["cid"]) is None
    assert _lane_iso.classify_lane_staging_rel(tmp_path, ".staging/lanes/short", ["cid"]) == "EXTERNAL_CONCURRENT"
    assert _lane_iso.verify_anchor_commit_train_coherence(tmp_path, {"seq": 0})["status"] == "GENESIS"
    assert _lane_iso._has_anchor_commit_mismatch({"commit_train_hash": "aaaa"}, 0, "bbbb") is True


@pytest.mark.fast
def test_g6_context_sentry_estimator_flash_and_cli(tmp_path: Path) -> None:
    """Copre estimate_tokens, format_head_tail, profilo flash e CLI nk_context_sentry."""
    assert _sentry_mod.NKContextSentry.estimate_tokens("") == 0
    long_tb = ("head " * 100) + ("tail " * 200)
    assert "TRUNCATED BY NK-CONTEXT-SENTRY" in _sentry_mod.NKContextSentry.format_head_tail(long_tb, 40, 60)
    assert _sentry_mod.NKContextSentry._extract_actual_tokens_from_record({"usage": {"input_tokens": 120, "cache_read_tokens": 30}}) == 150
    assert _sentry_mod.NKContextSentry.is_background_task_message({"sender": "task-9"}, "done") is True
    assert _sentry_mod.NKContextSentry.is_background_task_message({}, "Task finished with result") is True

    sentry = _sentry_mod.NKContextSentry(workspace_root=tmp_path, profile="flash")
    assert sentry.get_traffic_light_status(True, -1, profile="flash", actual_context_tokens=10)["status"] == "GREEN"
    assert sentry.get_traffic_light_status(5, 1000, profile="standard", actual_context_tokens=150000)["status"] == "RED"

    tr = tmp_path / "tr_flash.jsonl"
    tr.write_text(json.dumps({"source": "MODEL", "content": "ok"}) + "\n", encoding="utf-8")
    rc, out, _ = call_script_main_captured(_sentry_mod, ["--transcript", str(tr), "--profile", "flash", "--json"])
    assert rc == 0
    assert json.loads(out)["profile"] == "flash"


@pytest.mark.fast
def test_g6_compliance_rsi_telemetry_recal_and_penalties(tmp_path: Path) -> None:
    """Copre score_from_rsi_record, lookup_rsi_telemetry_score, penalita compliance e rejection QBM."""
    from _internal.nk_compliance_checker import rules_evaluator as _re

    assert _re.score_from_rsi_record({"fitness_q": 120}) == 100.0
    assert _re.score_from_rsi_record({"fitness_q": True}) == 0
    assert _re.score_from_rsi_record({"delta_k": 0, "verdict": "PASS"}) == 100
    assert _comp_mod._is_exempt_diagnostic_nonzero('{"status": "REFINING", "delta_k": 1}') == "INTERMEDIATE_REFINING"
    assert _comp_mod._parse_record_epoch("2026-01-01T00:00:00Z") is not None
    assert _comp_mod._is_external_unstage_write("copy a.py 'NK Proget/Locale/app/src_app/a.py'", is_command=True) is True

    (tmp_path / "nk_tracking").mkdir(parents=True)
    (tmp_path / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"fitness_q": 95.0}\n', encoding="utf-8")
    tr = tmp_path / "comp.jsonl"
    _write_jsonl(
        tr,
        [
            {"source": "USER", "content": "Implementa modulo"},
            {"source": "MODEL", "tool_calls": [{"name": "write_file", "arguments": {"TargetFile": "scripts/x.py"}}]},
        ],
    )
    rep = _comp_mod.NKComplianceChecker(workspace_root=tmp_path).audit_transcript(tr)
    assert rep["status"] == "FAIL"
    assert rep["metrics"]["rsi_telemetry_measured"] is True
    rej = _recal_helpers._build_and_apply_recalibration(str(tmp_path / "b.json"), 90, True, 999.0, 90.0)
    assert rej["status"] == "REJECTED"
