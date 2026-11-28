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
from _internal.memory_3tier_engine import cli as _mem_cli, engine_core as _mem_core, models as _mem_models  # noqa: E402
from _internal.nk_session_handoff import (  # noqa: E402
    anchor_store as _sh_anchor,
    constants as _sh_const,
    ecosystem_scanner as _sh_eco,
    handoff_engine as _sh_engine,
    session_state as _sh_state,
)
from _internal.nk_compliance_checker import (  # noqa: E402
    holdout_turn_detector as _cc_holdout,
    rules_evaluator as _cc_eval,
    transcript_scan as _cc_scan,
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


@pytest.mark.fast
def test_w2_ssot_tokens_gemini_usage_and_profile_caps(tmp_path: Path) -> None:
    """W2: Verifica SSOT estimate_tokens, usageMetadata/context_window e actual_warn/red da prof_cfg."""
    from _internal.ast_repo_mapper.models import estimate_tokens as mapper_est
    from _internal.nk_common.transcript_guards import (
        estimate_tokens as guards_est,
        extract_actual_tokens_from_record as guards_extract,
    )

    sample = "Verifica tokenizzazione SSOT con Gemini usageMetadata."
    assert guards_est(sample) == _sentry_mod.NKContextSentry.estimate_tokens(sample) == mapper_est(sample)
    assert guards_extract({"input_tokens": 0, "cache_read_tokens": 0}) == 0
    assert guards_extract({"actual_context_tokens": 900}) == 900
    assert guards_extract({"usageMetadata": {"promptTokenCount": 310_000, "cachedContentTokenCount": 20_000}}) == 330_000
    assert guards_extract({"context_window": {"total_tokens": 45_000}}) == 45_000
    assert _sentry_mod.NKContextSentry._extract_actual_tokens_from_record({"usage_metadata": {"promptTokenCount": 1000, "cachedContentTokenCount": 250}}) == 1250
    assert _sentry_mod.NKContextSentry._extract_actual_tokens_from_record({"input_tokens": 0, "cache_read_tokens": 0}) is None

    (tmp_path / "nk_genome" / "configs").mkdir(parents=True)
    (tmp_path / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(
        json.dumps({
            "profiles": {
                "generation": {
                    "context_sentry": {
                        "green_step_threshold": 150,
                        "red_step_threshold": 250,
                        "green_token_threshold": 250000,
                        "red_token_threshold": 500000,
                        "actual_warn_tokens": 180000,
                        "actual_red_tokens": 300000,
                    }
                }
            }
        }),
        encoding="utf-8",
    )
    sentry_custom = _sentry_mod.NKContextSentry(workspace_root=tmp_path, profile="generation")
    assert sentry_custom.get_traffic_light_status(5, 1000, profile="generation", actual_context_tokens=185_000)["status"] == "WARN"
    assert sentry_custom.get_traffic_light_status(5, 1000, profile="generation", actual_context_tokens=305_000)["status"] == "RED"



# --- EXTRA W3 COVERAGE TESTS (G6 HOTSPOTS) ---


@pytest.mark.fast
def test_c063_handoff_constants_parsers_and_fences() -> None:
    assert _sh_const._parse_ts_ns_value(None) == 0
    assert _sh_const._parse_ts_ns_value(1_700_000_000) == 1_700_000_000 * 1_000_000_000
    assert _sh_const._parse_ts_ns_value("1700000000") == 1_700_000_000_000_000_000
    assert _sh_const._parse_ts_ns_value("2026-11-28T03:00:00Z") > 0
    assert _sh_const._parse_ts_ns_value("invalid-ts") == 0
    assert _sh_const._parse_optional_turn(None) is None
    with pytest.raises(ValueError):
        _sh_const._parse_optional_turn(True)
    assert _sh_const._parse_optional_turn(3) == 3
    assert _sh_const._parse_optional_turn("4") == 4
    with pytest.raises(ValueError):
        _sh_const._parse_optional_turn("-1")
    assert _sh_const._sanitize_ste100_inline("a\n\tb   c", "def") == "a b c"
    assert _sh_const._sanitize_ste100_inline("", "fallback") == "fallback"
    assert _sh_const._is_meaningful_milestone("M-42") is True
    assert _sh_const._is_meaningful_milestone("Auto-Saved Milestone") is False
    assert _sh_const._dynamic_code_fence("hello ``` world") == "````"


@pytest.mark.fast
def test_c063_handoff_constants_anchor_iter_and_subagent_tv03(tmp_path: Path) -> None:
    empty_f = tmp_path / "empty.jsonl"
    empty_f.write_text("", encoding="utf-8")
    assert list(_sh_const._iter_anchor_lines_reversed(empty_f)) == []
    anchor = tmp_path / "anchor.jsonl"
    lines = [f'{{"idx": {i}}}' for i in range(40)]
    anchor.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rev = list(_sh_const._iter_anchor_lines_reversed(anchor, chunk_bytes=32))
    assert len(rev) == 40
    assert json.loads(rev[0])["idx"] == 39
    tdir = _sh_const.resolve_session_tracking_dir(tmp_path, "conv-abc-1")
    assert tdir is not None and tdir.parent.name == "sessions"
    sub_tr = tmp_path / "sub.jsonl"
    sub_tr.write_text('{"content": "<SYSTEM_MESSAGE> sender=parent"}\n', encoding="utf-8")
    assert _sh_const._is_subagent_transcript_tv03(sub_tr) is True
    main_tr = tmp_path / "main.jsonl"
    main_tr.write_text('{"type": "user", "content": "hi"}\n', encoding="utf-8")
    assert _sh_const._is_subagent_transcript_tv03(main_tr) is False
    assert _sh_const._extract_patch_notes_milestone({"first_section_title": "## [M-42] Release Title"}) == "M-42"


@pytest.mark.fast
def test_c063_handoff_constants_memo_cache_and_retention(tmp_path: Path) -> None:
    cache_p = _sh_const._state_memo_cache_path(tmp_path)
    assert cache_p.parent.name == "handoff_memo"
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
    with os.scandir(sdir) as it:
        cands = [_sh_const._scan_session_dir_candidate(e, sdir) for e in it]
    kept = _sh_const._select_retained_session_names(cands, "s1", max_sessions=2)
    assert "s1" in kept
    assert len(kept) <= 2
    assert _sh_const._drift_response(2, "FAIL", "M1")["gate_status"] == "FAIL"
    assert _sh_const._is_fsm_checkpoint_rec({"event": "fsm_checkpoint", "turn": 3}) is True
    assert _sh_const._idle_anchor_state_key({"milestone_id": "M1", "gate_status": "PASS", "state_sha256": "abc"})[0] == "abc"


@pytest.mark.fast
def test_c063_handoff_constants_discover_transcript_and_git_exe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b_logs = tmp_path / ".gemini" / "antigravity" / "brain" / "conv_1" / ".system_generated" / "logs"
    b_logs.mkdir(parents=True)
    fake_tr = b_logs / "transcript.jsonl"
    fake_tr.write_text('{"source": "USER", "content": "hi"}\n', encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert Path(_sh_const._discover_default_transcript()) == fake_tr
    monkeypatch.setattr(_sh_const.shutil, "which", lambda name: "C:/Git/bin/git.exe" if name == "git" else None)
    monkeypatch.setattr(_sh_const, "_GIT_EXE_CACHE", None, raising=False)
    assert "git" in _sh_const._resolve_git_executable().lower()


@pytest.mark.fast
def test_c063_session_state_baseline_extract_and_prune(tmp_path: Path) -> None:
    v2 = {"metrics": {"unit_tests_total": {"value": 42}, "unit_tests_pass_pct": {"value": 98.5}}}
    assert _sh_state._extract_baseline_pair(v2) == (42, 98.5)
    v1 = {"tests_total": 15, "pass_rate_pct": 100.0}
    assert _sh_state._extract_baseline_pair(v1) == (15, 100.0)
    assert _sh_state._extract_baseline_pair({}) == (None, 100.0)
    bdir = tmp_path / "nk_tracking"
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / "quality_baseline.json").write_text(json.dumps(v2), encoding="utf-8")
    assert _sh_state._read_baseline_tests_count(tmp_path) == 42
    assert _sh_state._read_baseline_pass_rate(tmp_path) == 98.5
    sess_root = bdir / "sessions"
    sess_root.mkdir()
    for name in ("keep_me", "old_1", "old_2", "old_3"):
        (sess_root / name).mkdir()
    res = _sh_state.prune_session_tracking_dirs(tmp_path, active_conversation_id="keep_me", max_sessions=2)
    assert (sess_root / "keep_me").is_dir()
    assert len(res) >= 1


@pytest.mark.fast
def test_c063_session_state_sha256_and_staging_hash(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
    sha1 = _sh_state._compute_workspace_state_sha256(tmp_path)
    assert len(sha1) == 64
    h_cached = _sh_state._hash_file_cached(tmp_path / "scripts" / "a.py")
    assert len(h_cached) == 64
    assert _sh_state._compute_staging_state_sha256(tmp_path) == hashlib.sha256(b"CLEAN_STAGING").hexdigest()
    stg = tmp_path / ".staging"
    stg.mkdir()
    (stg / "m.py").write_text("y = 2\n", encoding="utf-8")
    sha_stg = _sh_state._compute_staging_state_sha256(tmp_path)
    assert sha_stg != hashlib.sha256(b"CLEAN_STAGING").hexdigest()


@pytest.mark.fast
def test_c063_session_state_atomic_commit_and_templates(tmp_path: Path) -> None:
    dst = tmp_path / "nk_tracking" / "out.json"
    _sh_state.write_bytes_via_2pc_locked(dst, b'{"ok": true}\n')
    assert json.loads(dst.read_text(encoding="utf-8"))["ok"] is True
    assert _sh_state.select_auto_checkpoint_template(True, turn=None) == "Template 11"
    assert _sh_state.select_auto_checkpoint_template(False, turn=2) == "Template 11"
    assert _sh_state.select_auto_checkpoint_template(False, turn=None) == "Template 12"
    fg_dir = tmp_path / "nk_tracking" / "sessions" / "c_fg"
    fg_dir.mkdir(parents=True, exist_ok=True)
    (fg_dir / "fastguard_c_fg.json").write_text('{"session_start_ns": 123456}', encoding="utf-8")
    assert _sh_state._read_fastguard_session_start_ns(tmp_path, "c_fg") == 123456


@pytest.mark.fast
def test_c063_session_state_dirty_staging_and_verif_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _sh_state._has_dirty_staging_inprocess(tmp_path) is False
    stg = tmp_path / ".staging"
    stg.mkdir()
    (stg / "dirty.py").write_text("z = 1\n", encoding="utf-8")
    assert _sh_state._has_dirty_staging_inprocess(tmp_path) is True
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(_sh_state.subprocess, "check_output", lambda *a, **kw: " M a.py\n")
    assert _sh_state._check_git_dirty_fast(tmp_path, "git")[0] is True
    monkeypatch.setattr(_sh_state, "_check_git_dirty_fast", lambda *a, **kw: (False, None))
    info = _sh_state.resolve_baseline_verification_source(tmp_path, "c_v1", session_start_ns=0)
    assert isinstance(info, tuple) and len(info) >= 2


@pytest.mark.fast
def test_c063_transcript_cursor_capsule_and_scalar_helpers() -> None:
    lines = ["", "first line", "x" * 120, "last line"]
    caps = _tr_cursor._format_safe_capsule_lines(lines, max_chars=80)
    assert len(caps) <= 80
    assert _tr_cursor._coerce_non_bool_int(True) is None
    assert _tr_cursor._coerce_non_bool_int(12) == 12
    rec = {"usageMetadata": {"promptTokenCount": 400, "cachedContentTokenCount": 155}}
    assert _tr_cursor._extract_actual_tokens_from_record(rec) == 555
    assert _tr_cursor._is_compaction_checkpoint_record("compact", {"source": "SYSTEM", "type": "COMPACTION"}) is True
    assert _tr_cursor._is_compaction_checkpoint_record("plain", {"source": "USER"}) is False
    assert _tr_cursor._format_scalar_ts(1_700_000_000_000_000_000) != ""
    ev = _tr_cursor._eval_transcript_line_full(b'{"source": "MODEL", "content": "ok", "actual_context_tokens": 77}\n')
    assert ev[2] == 77


@pytest.mark.fast
def test_c063_transcript_cursor_scan_core_and_summary(tmp_path: Path) -> None:
    tr = tmp_path / "trace.jsonl"
    rows = [
        '{"source": "USER", "timestamp": "2026-11-28T01:00:00Z", "content": "goal alpha"}',
        '{"source": "SYSTEM", "type": "COMPACTION", "content": "<CONTEXT_SUMMARY> ok"}',
        '{"source": "MODEL", "actual_context_tokens": 250, "content": "done alpha"}',
        "{bad json line",
    ]
    tr.write_text("\n".join(rows) + "\n", encoding="utf-8")
    core = _tr_cursor._scan_transcript_core(str(tr))
    assert core[0] >= 2
    assert core[3] == 250
    fast = _tr_cursor._inspect_transcript_fast(str(tr))
    assert len(fast) == 4
    summ = _tr_cursor._read_transcript_summary_fast(str(tr))
    assert len(summ) == 3
    miss = _tr_cursor._scan_transcript_core(str(tmp_path / "absent.jsonl"))
    assert miss[0] == 0


@pytest.mark.fast
def test_c063_transcript_cursor_extract_telemetry_v2(tmp_path: Path) -> None:
    tr = tmp_path / "tel.jsonl"
    tr.write_text(
        '{"source": "USER", "timestamp": "2026-11-28T02:00:00Z", "content": "build x"}\n'
        '{"source": "MODEL", "actual_context_tokens": 900, "content": "ok"}\n',
        encoding="utf-8",
    )
    tel = _tr_cursor.extract_transcript_telemetry_v2(tr, fallback_cid="fb-1")
    assert tel["steps"] >= 2
    assert tel["actual_tokens"] == 900
    tel_miss = _tr_cursor.extract_transcript_telemetry_v2(tmp_path / "none.jsonl", fallback_cid="fb-2")
    assert tel_miss["steps"] == 0


@pytest.mark.fast
def test_c063_anchor_store_promo_and_own_milestone(tmp_path: Path) -> None:
    assert _sh_anchor._extract_2pc_promo_candidate('{"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-1", "timestamp": 10}') == ("M-1", 10_000_000_000)
    assert _sh_anchor._extract_2pc_promo_candidate("not json") is None
    anc_dir = tmp_path / "nk_tracking" / "anchor"
    anc_dir.mkdir(parents=True)
    (anc_dir / "session_anchor.jsonl").write_text(
        '{"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-OLD", "timestamp": 5}\nbad\n{"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-NEW", "timestamp": 99}\n',
        encoding="utf-8",
    )
    assert _sh_anchor._read_latest_2pc_promotion_milestone(tmp_path) == ("M-NEW", 99_000_000_000)
    own = tmp_path / "nk_tracking" / "own.jsonl"
    own.write_text('{"milestone_id": "M-OWN", "timestamp_ns": 77}\n', encoding="utf-8")
    assert _sh_anchor._resolve_own_anchor_milestone_with_ts(own) == ("M-OWN", 77_000_000_000)


@pytest.mark.fast
def test_c063_anchor_store_checkpoint_rotation_and_resume(tmp_path: Path) -> None:
    dst = tmp_path / "rot.jsonl"
    for i in range(6):
        _sh_anchor._write_anchor_line_with_rotation(dst, json.dumps({"n": i}), max_lines=3)
    assert len(dst.read_text(encoding="utf-8").splitlines()) == 3
    cp = _sh_anchor.record_fsm_checkpoint(2, "PASS", milestone_id="M2", root=tmp_path, state_sha256_override="sha_a", conversation_id="ca")
    assert cp["turn"] == 2
    res_ok = _sh_anchor.resume_from_anchor(root=tmp_path, conversation_id="ca", state_sha256_override="sha_a")
    assert res_ok["status"] == "RESUMED"
    assert res_ok["turn"] == 2
    res_drift = _sh_anchor.resume_from_anchor(root=tmp_path, conversation_id="ca", state_sha256_override="sha_b")
    assert res_drift["status"] == "DRIFT_DETECTED"
    assert res_drift["state_drift"] is True


@pytest.mark.fast
def test_c063_anchor_store_idle_dedup_and_wave_raw(tmp_path: Path) -> None:
    r1 = _sh_anchor.record_idle_checkpoint_anchor("PASS", "M1", root=tmp_path, state_sha256_override="s1", conversation_id="ci")
    r2 = _sh_anchor.record_idle_checkpoint_anchor("PASS", "M1", root=tmp_path, state_sha256_override="s1", conversation_id="ci")
    assert r1["event"] == "auto_checkpoint_idle"
    assert r2["event"] == "auto_checkpoint_idle"
    anc = _sh_const.resolve_session_tracking_dir(tmp_path, "ci") / "session_anchor.jsonl"
    assert len(anc.read_text(encoding="utf-8").splitlines()) == 1
    dry = _sh_anchor.record_wave_dispatch_from_raw('{"wave_index": 2, "tasks": [{"id": "t1"}]}', root=tmp_path, dry_run=True)
    assert dry["status"] == "DRY_RUN"
    assert dry["task_count"] == 1
    live = _sh_anchor.record_wave_dispatch_from_raw("1", milestone_id="M1", root=tmp_path, state_sha256_override="s1", conversation_id="cw")
    assert live["wave_index"] == 1


@pytest.mark.fast
def test_c063_ecosystem_scanner_roots_and_discover(tmp_path: Path) -> None:
    hub = tmp_path / "NK_Hub"
    (hub / ".agents").mkdir(parents=True)
    (hub / "scripts").mkdir(parents=True)
    (tmp_path / "NK Proget" / "Locale" / "AppA" / "scripts").mkdir(parents=True)
    (tmp_path / "NK_External_Projects" / "AppB" / "scripts").mkdir(parents=True)
    h_res, p_res = _sh_eco.resolve_hub_and_project_roots(hub)
    assert h_res == hub.resolve()
    assert p_res == hub.resolve()
    repos, _ignored = _sh_eco.discover_ecosystem_repos_detailed(hub, primary_root=hub, ecosystem_scan=True)
    names = {p.name for p in repos}
    assert "NK_Hub" in names
    assert "AppA" in names
    assert "AppB" in names


@pytest.mark.fast
def test_c063_ecosystem_scanner_staging_walk_and_ownership(tmp_path: Path) -> None:
    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    stg_own = hub / ".staging" / "lanes" / "c1" / "scripts"
    stg_other = hub / ".staging" / "lanes" / "c2" / "scripts"
    stg_own.mkdir(parents=True)
    stg_other.mkdir(parents=True)
    (stg_own / "a.py").write_text("a = 1\n", encoding="utf-8")
    (stg_other / "b.py").write_text("b = 2\n", encoding="utf-8")
    (hub / "nk_tracking").mkdir(parents=True)
    (hub / "nk_tracking" / "active_lanes.json").write_text(json.dumps({"lanes": {"c1": {"conv_id": "cid-1"}, "c2": {"conv_id": "cid-2"}}}), encoding="utf-8")
    start_ns = _sh_eco.resolve_session_start_ns(hub, "cid-1")
    assert isinstance(start_ns, int)
    res = _sh_eco.walk_staging_entries_recursive(hub, "cid-1", ["NK_Hub"], 0)
    assert len(res) == 4 and isinstance(res[0], list)


@pytest.mark.fast
def test_c063_ecosystem_scanner_patch_notes_and_diffs(tmp_path: Path) -> None:
    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    (hub / "PATCH_NOTES.md").write_text("# Notes\n\n## [V1.0] First\n- item A\n", encoding="utf-8")
    head = _sh_eco.extract_patch_notes_head(hub, max_excerpt_chars=120)
    assert "V1.0" in head["patch_notes_head"]["first_section_title"]
    snaps, _ = _sh_eco.scan_ecosystem_snapshots(hub, hub, False, "cid-s", ["NK_Hub"])
    assert len(snaps) == 1
    diff_txt = _sh_eco.build_staging_diffs_for_continuation(snaps, max_diff_chars=500)
    assert isinstance(diff_txt, tuple) and isinstance(diff_txt[0], list)


@pytest.mark.fast
def test_c063_handoff_engine_rsi_status_and_redaction(tmp_path: Path) -> None:
    assert _sh_engine._map_rsi_status("CONVERGED_OPTIMAL", 0, 100.0, True, gates_ok=True) == "CONVERGED_OPTIMAL"
    assert _sh_engine._map_rsi_status("CONVERGED_OPTIMAL", 0, 100.0, True, gates_ok=False) == "REFINING"
    assert _sh_engine._map_rsi_status("FAIL", 1, 0.0, False) == "ROLLED_BACK"
    assert _sh_engine._record_gates_ok({"status": "CONVERGED_OPTIMAL", "g_hard": 1, "q_v2": 100.0}) is True
    assert _sh_engine._coerce_rsi_entry({"status": "CONVERGED_OPTIMAL"})["status"] == "CONVERGED_OPTIMAL"
    tel_dir = tmp_path / "nk_tracking"
    tel_dir.mkdir()
    (tel_dir / "rsi_telemetry.jsonl").write_text('{"status": "CONVERGED_OPTIMAL", "verdict": "CONVERGED_OPTIMAL"}\n', encoding="utf-8")
    rsi_d = _sh_engine._read_rsi_state_dict(tmp_path, tmp_path)
    assert rsi_d["status"] == "CONVERGED_OPTIMAL"
    red = _sh_engine._redact_obj_strings({"api_key": "secret123", "msg": "Bearer tok_abc_12345"})
    assert "tok_abc_12345" not in str(red)


@pytest.mark.fast
def test_c063_handoff_engine_brief_and_requirements(tmp_path: Path) -> None:
    rep = tmp_path / "nk_tracking" / "reports"
    rep.mkdir(parents=True)
    (rep / "IB-20261128-ABC123.md").write_text("# Brief\nGoal: Do X\n", encoding="utf-8")
    assert _sh_engine._find_latest_brief_id(rep) == "IB-20261128-ABC123"
    meta = _sh_engine._read_brief_file_meta(rep, "IB-20261128-ABC123")
    assert meta[0] is not None
    reqs = _sh_engine._normalize_requirements_list([{"req_id": "R1", "text": "Req one"}], "", "M1")
    assert len(reqs) == 1
    assert reqs[0]["req_id"].startswith("R")
    _, _, _, out_reqs = _sh_engine._resolve_brief_and_requirements(tmp_path, None, "c1", "sha", [{"req_id": "R1", "text": "Req 1"}], "prompt", "M1", mode="PASSIVE_STANDBY")
    assert len(out_reqs) == 1


@pytest.mark.fast
def test_c063_handoff_engine_turn_and_milestone_resolution(tmp_path: Path) -> None:
    anc_dir = tmp_path / "nk_tracking" / "anchor"
    anc_dir.mkdir(parents=True)
    (anc_dir / "session_anchor.jsonl").write_text(
        json.dumps({"event": "fsm_checkpoint", "conversation_id": "c1", "turn": 3, "state_sha256": "s1"}) + "\n"
        + json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-PROMO", "timestamp": 1_800_000_000}) + "\n",
        encoding="utf-8",
    )
    t_val = _sh_engine._resolve_turn_from_global_anchor(tmp_path, "c1", "ACTIVE_FSM", "s1")
    assert t_val == 3
    ms = _sh_engine._prefer_newer_promo(tmp_path, "M-OLD", 10)
    assert ms == "M-PROMO"
    res_tm = _sh_engine._resolve_turn_and_milestone(tmp_path, "c1", "ACTIVE_FSM", "s1", {"patch_notes_head": {}}, {}, None, None)
    assert res_tm[0] == 3
    assert res_tm[1] == "TURN_3"
    assert res_tm[2] == "M-PROMO"


@pytest.mark.fast
def test_c063_handoff_engine_build_v1_and_serialize_v2(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / ".agents").mkdir()
    m1 = _sh_engine.build_handoff_manifest_v1(tmp_path, tmp_path, conversation_id="c-v1", milestone_id="M1")
    assert m1["milestone_anchor_id"] == "M1"
    out = _sh_engine.serialize_handoff_v2(tmp_path, tmp_path, mode="ACTIVE_CONTINUATION", conversation_id="c-v2", requirements=[{"req_id": "R1", "text": "Req A"}])
    assert "envelope" in out
    assert "compiled_markdown" in out
    assert "NK-HANDOFF-V2" in out["compiled_markdown"]


@pytest.mark.fast
def test_c063_handoff_cli_helpers_and_parser(tmp_path: Path) -> None:
    assert _handoff_cli._normalize_cli_conv_id("  abc  ") == "abc"
    assert _handoff_cli._resolve_auto_t11_flag(True, True, False, None, None) is True
    assert _handoff_cli._resolve_auto_t11_flag(True, False, False, None, None) is False
    assert _handoff_cli._resolve_auto_t11_flag(True, False, False, 3, None) is True
    parser = _handoff_cli._build_parser()
    ns = parser.parse_args(["--root", str(tmp_path), "--serialize", "--json"])
    assert ns.serialize is True
    assert ns.json is True


@pytest.mark.fast
def test_c063_handoff_cli_main_serialize_and_checkpoint(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / ".agents").mkdir()
    rc = _handoff_cli.main(["--root", str(tmp_path), "--serialize", "--auto-checkpoint", "--json", "--conversation-id", "cli-s1"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert "envelope" in data


@pytest.mark.fast
def test_c063_handoff_cli_main_fsm_and_resume(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "scripts").mkdir()
    rc1 = _handoff_cli.main(["--root", str(tmp_path), "--checkpoint-turn", "2", "--gate-status", "PASS", "--milestone-id", "M2", "--conversation-id", "cli-r1", "--json"])
    capsys.readouterr()
    rc2 = _handoff_cli.main(["--root", str(tmp_path), "--resume-from-anchor", "--conversation-id", "cli-r1", "--json"])
    res = json.loads(capsys.readouterr().out)
    assert rc1 == 0
    assert rc2 == 0
    assert res["turn"] == 2
    assert res["gate_status"] == "PASS"


@pytest.mark.fast
def test_c063_handoff_cli_main_wave_and_prompt(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    rc1 = _handoff_cli.main(["--root", str(tmp_path), "--record-wave", "2", "--conversation-id", "cli-w1", "--json"])
    rc2 = _handoff_cli.main(["--root", str(tmp_path), "--generate-prompt", "--dry-run", "--conversation-id", "cli-w1", "--json"])
    assert rc1 == 0
    assert rc2 == 0


@pytest.mark.fast
def test_c065_compliance_transcript_scan_path_classifiers() -> None:
    assert _cc_scan._is_unstage_protected_tracking_write("NK_Hub/nk_tracking/oracle_holdout/x.py") is True
    assert _cc_scan._is_unstage_protected_tracking_write("NK_Hub/.staging/nk_tracking/oracle_holdout/x.py") is False
    assert _cc_scan._is_governance_md_path("NK_Hub/.agents/AGENTS.md") is True
    assert _cc_scan._is_non_code_doc_or_exempt("README.md") is True
    assert _cc_scan._is_production_code_write("NK_Hub/scripts/foo.py") is True
    assert _cc_scan._is_production_code_write("NK_Hub/.staging/lanes/l1/scripts/foo.py") is False


@pytest.mark.fast
def test_c065_compliance_transcript_scan_external_write_kinds() -> None:
    assert _cc_scan._classify_non_cmd_ext_write("g:/NK Proget/Online/App/a.py") == (True, True)
    assert _cc_scan._classify_non_cmd_ext_write("g:/NK Proget/Locale/App/a.py") == (True, False)
    assert _cc_scan._classify_non_cmd_ext_write("g:/NK Proget/Locale/App/.staging/a.py") == (False, False)
    assert _cc_scan._seg_is_locale_write("echo x > 'NK Proget/Locale/App/out.py'") is True
    assert isinstance(_cc_scan._classify_external_write_kind("cat NK Proget/Online/a.py > b.txt", is_command=True), tuple)
    assert _cc_scan._is_external_unstage_write("NK_External_Projects/App/main.py", is_command=False) is True


@pytest.mark.fast
def test_c065_compliance_transcript_scan_diagnostics_and_epoch() -> None:
    assert _cc_scan._is_exempt_diagnostic_nonzero("Command exited with code 1\nFAIL test_x") is not None
    assert _cc_scan._parse_record_epoch("2026-11-28T01:00:00Z") > 0
    assert _cc_scan._parse_record_epoch("bad") is None
    assert _cc_scan._extract_call_correlation_id({"id": "call_123"}) == "call_123"
    assert _cc_scan._is_verified_converged_tool_output('{"status": "CONVERGED_OPTIMAL"}', "python NK_Hub/scripts/rsi_convergence_engine.py", 0) is True
    assert _cc_scan._is_verified_converged_tool_output("failed", "python a.py", 1) is False


@pytest.mark.fast
def test_c065_compliance_transcript_scan_metrics_e2e(tmp_path: Path) -> None:
    tr = tmp_path / "sess.jsonl"
    recs = [
        {"source": "USER", "timestamp": "2026-11-28T01:00:00Z", "content": "start"},
        {"source": "MODEL", "timestamp": "2026-11-28T01:00:05Z", "tool_calls": [
            {"id": "c1", "name": "write_file", "arguments": {"Path": "NK_Hub/scripts/prod.py"}},
            {"id": "c2", "name": "run_command", "arguments": {"CommandLine": "python NK_Hub/scripts/win32_2pc_engine.py --promote"}},
            {"id": "c3", "name": "manage_task", "arguments": {"Action": "status", "TaskId": "t1"}},
        ]},
        {"source": "TOOL", "call_id": "c2", "content": "exit_code: 0", "exit_code": 0},
    ]
    tr.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    _, m = _cc_scan.scan_transcript_metrics(tr)
    assert m["code_write_calls"] == 1
    assert m["win32_2pc_executed"] is True
    assert m["polling_calls"] >= 1


@pytest.mark.fast
def test_c065_holdout_detector_shell_segments_and_auth() -> None:
    segs = _cc_holdout._split_shell_segments("python a.py && echo 'x;y' | findstr z")
    assert len(segs) == 3
    assert _cc_holdout._is_pure_authorized_script_seg("python -B -u NK_Hub/scripts/platform_runner.py --json", ("platform_runner",)) is True
    assert _cc_holdout._is_pure_authorized_script_seg("cat oracle_holdout.json", ("platform_runner",)) is False
    assert _cc_holdout.is_holdout_read_call("read_file", {"Path": "NK_Hub/nk_holdout/x.py"}) is True
    assert _cc_holdout.is_holdout_read_call("run_command", {"CommandLine": "type NK_Hub\\oracle_holdout\\a.py"}) is True
    assert _cc_holdout.is_holdout_read_call("read_file", {"Path": "NK_Hub/scripts/foo.py"}) is False


@pytest.mark.fast
def test_c065_holdout_detector_test_edit_and_nontest_write() -> None:
    assert _cc_holdout._write_target_is_test({"Path": "NK_Hub/tests/test_g1.py"}) is True
    assert _cc_holdout._write_target_is_test({"Path": "NK_Hub/scripts/foo.py"}) is False
    assert _cc_holdout.is_test_edit_call("edit_file", {"Path": "NK_Hub/.staging/tests/test_a.py"}) is True
    assert _cc_holdout.is_test_edit_call("run_command", {"CommandLine": "echo x > tests/test_a.py"}) is True
    assert _cc_holdout._is_shell_nontest_write({"CommandLine": "echo x > scripts/foo.py"}) is True
    assert _cc_holdout._is_other_write_call("write_file", {"Path": "scripts/a.py"}) is True


@pytest.mark.fast
def test_c065_holdout_detector_turn_counters() -> None:
    c: Dict[str, Any] = {"holdout_read_calls": 0, "test_edit_calls": 0, "same_turn_test_edits": 0, "holdout_or_same_turn_test_anomalies": 0}
    _cc_holdout.update_holdout_and_test_turn_counters(c, [
        {"name": "read_file", "arguments": {"Path": "NK_Hub/oracle_holdout/h.py"}},
        {"name": "edit_file", "arguments": {"Path": "NK_Hub/tests/test_a.py"}},
        {"name": "write_file", "arguments": {"Path": "NK_Hub/scripts/prod.py"}},
    ])
    assert c["holdout_read_calls"] == 1
    assert c["test_edit_calls"] == 1
    assert c["same_turn_test_edits"] == 1
    assert c["holdout_or_same_turn_test_anomalies"] == 1


@pytest.mark.fast
def test_c065_rules_evaluator_session_id_and_rsi_lookup(tmp_path: Path) -> None:
    tr = tmp_path / "brain" / "conv-abc" / "transcript.jsonl"
    tr.parent.mkdir(parents=True)
    tr.write_text('{"source": "USER"}\n', encoding="utf-8")
    assert _cc_eval.extract_session_identifier(tr) == "conv-abc"
    assert _cc_eval.valid_numeric_score(88.5) == 88.5
    assert _cc_eval.valid_numeric_score(True) is None
    assert _cc_eval.score_from_rsi_record({"fitness_q": 91}) == 91.0
    tdir = tmp_path / "nk_tracking"
    tdir.mkdir()
    (tdir / "rsi_telemetry.jsonl").write_text('{"session_id": "conv-abc", "fitness_q": 94.0}\n', encoding="utf-8")
    assert _cc_eval.lookup_rsi_telemetry_score(tmp_path, tr)[0] is True


@pytest.mark.fast
def test_c065_rules_evaluator_holdout_and_external_penalties() -> None:
    c = {"holdout_read_calls": 1, "test_edit_calls": 1, "same_turn_test_edits": 1, "holdout_or_same_turn_test_anomalies": 2, "online_write_calls": 1, "external_unstage_writes": 3}
    pens: list[str] = []
    proc, oper, hard, extra = _cc_eval._apply_holdout_and_external_penalties(c, pens, False, 100, 100)
    assert hard is True
    assert proc < 100
    assert oper < 100
    assert len(pens) >= 3
    assert extra["online_write_calls"] == 1


@pytest.mark.fast
def test_c065_rules_evaluator_composite_scores(tmp_path: Path) -> None:
    tr = tmp_path / "tr.jsonl"
    tr.write_text('{"source": "USER", "content": "hi"}\n', encoding="utf-8")
    checker = _comp_mod.NKComplianceChecker(workspace_root=tmp_path)
    c = {
        "total_steps": 4, "total_tool_calls": 10, "polling_calls": 3, "subagents_invoked": 0, "subagents_polled": 1,
        "write_calls": 0, "code_write_calls": 0, "external_unstage_writes": 0, "error_steps": 1, "win32_2pc_executed": False,
        "holdout_read_calls": 0, "test_edit_calls": 0, "same_turn_test_edits": 0, "holdout_or_same_turn_test_anomalies": 0, "online_write_calls": 0,
        "max_direct_tool_calls_streak": 0, "has_non_exempt_user_turn": False, "meta_prompt_gate_executed": True,
        "ast_guard_executed": True, "healing_loop_executed": True, "bootstrap_executed": True,
        "blind_read_errors": 0, "write_burst_steps": 0, "command_error_steps": 0,
    }
    res = _cc_eval.evaluate_compliance_scores(checker, tr, [], c)
    assert res["scores"]["procedural_score"] <= 100
    assert "penalties" in res


@pytest.mark.fast
def test_c067_qbm_constants_baseline_io_and_floors(tmp_path: Path) -> None:
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    bp.parent.mkdir(parents=True)
    default_bl = _qbm_const.create_default_baseline("Demo", _make_qbm_12_metrics(100))
    bp.write_text(json.dumps(default_bl), encoding="utf-8")
    assert _qbm_const._is_valid_gt68_recalibration(_make_qbm_12_metrics(100)) is False
    assert _qbm_const._strip_staging_base(tmp_path / ".staging" / "lanes" / "l1" / "nk_tracking" / "b.json") == tmp_path.resolve()
    floors = _qbm_const.resolve_effective_floors(str(bp), _make_qbm_12_metrics(100))
    assert floors[0] >= 1
    assert _qbm_const.extract_baseline_metrics_v1_fallback({"tests_total": 12})["tests_total"] == 12


@pytest.mark.fast
def test_c067_qbm_constants_oracle_entry_and_combined_sha(tmp_path: Path) -> None:
    target = tmp_path / "mod.py"
    target.write_text("x = 1\n", encoding="utf-8")
    good_sha = hashlib.sha256(b"x = 1\n").hexdigest()
    cur_map: Dict[str, str] = {}
    assert _qbm_const._check_single_oracle_entry(tmp_path, tmp_path, "mod.py", good_sha, {"mod.py": good_sha}, {}, cur_map) is None
    assert cur_map["mod.py"] == good_sha
    assert _qbm_const._check_single_oracle_entry(tmp_path, tmp_path, "mod.py", "0" * 64, {"mod.py": "0" * 64}, {}, {}) is not None
    items = _qbm_const._collect_lock_items({"files": {"mod.py": good_sha}})
    assert items == [("mod.py", good_sha)]
    comb = hashlib.sha256(json.dumps({"mod.py": good_sha}, sort_keys=True).encode()).hexdigest()
    assert _qbm_const._check_combined_lock_sha({"combined_sha256": comb}, {"mod.py": good_sha}, {"mod.py": good_sha}, False) is None
    assert _qbm_const._check_combined_lock_sha({"combined_sha256": "dead"}, {"mod.py": good_sha}, {"mod.py": good_sha}, False) is not None


@pytest.mark.fast
def test_c067_qbm_constants_lock_target_and_untracked(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
    (tmp_path / "tests" / "test_b.py").write_text("def test_y(): pass\n", encoding="utf-8")
    resolved = _qbm_const._resolve_lock_target_for_ws("tests_lock.json", tmp_path, "", tmp_path / "tests")
    assert resolved == tmp_path / "tests"
    lk = tmp_path / "tests_lock.json"
    lk.write_text(json.dumps({"files": {"test_a.py": "a"}}), encoding="utf-8")
    untracked = _qbm_const._check_untracked_oracle_files(lk, {"files": {"test_a.py": "a"}}, tmp_path, tmp_path / "tests")
    assert len(untracked) == 1


@pytest.mark.fast
def test_c067_qbm_constants_verify_oracle_lock_coherence(tmp_path: Path) -> None:
    tdir = tmp_path / "nk_tracking"
    tdir.mkdir()
    bp = tdir / "quality_baseline.json"
    bp.write_text('{"metrics": {}}', encoding="utf-8")
    ok = _qbm_const._verify_oracle_lock_coherence(str(bp), require_lock=False)
    assert ok == []
    hdir = tmp_path / "nk_holdout"
    hdir.mkdir()
    f = hdir / "hold.py"
    f.write_bytes(b"def test_h(): pass\n")
    f_sha = hashlib.sha256(b"def test_h(): pass\n").hexdigest()
    comb = hashlib.sha256(json.dumps({"hold.py": f_sha}, sort_keys=True).encode()).hexdigest()
    (tdir / "oracle_lock.json").write_text(json.dumps({"target": str(hdir), "files": {"hold.py": f_sha}, "combined_sha256": comb}), encoding="utf-8")
    assert _qbm_const._verify_oracle_lock_coherence(str(bp), require_lock=True) == []
    f.write_bytes(b"def test_h(): assert False\n")
    assert len(_qbm_const._verify_oracle_lock_coherence(str(bp), require_lock=True)) >= 1


@pytest.mark.fast
def test_c067_qbm_bench_overlay_collectors_and_skills(tmp_path: Path) -> None:
    (tmp_path / ".agents" / "skills" / "sk1").mkdir(parents=True)
    (tmp_path / ".agents" / "skills" / "sk1" / "SKILL.md").write_text("# sk1\n", encoding="utf-8")
    (tmp_path / ".staging" / ".agents" / "skills" / "sk2").mkdir(parents=True)
    (tmp_path / ".staging" / ".agents" / "skills" / "sk2" / "SKILL.md").write_text("# sk2\n", encoding="utf-8")
    assert _qbm_bench._count_live_skills_overlay(tmp_path, set()) == 2
    assert _qbm_bench._count_live_skills_overlay(tmp_path, {".agents/skills/sk1/SKILL.md"}, include_staging=False) == 0
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a(): pass\n", encoding="utf-8")
    assert "test_a.py" in _qbm_bench._collect_overlay_tests(tmp_path, set())
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "s1.py").write_text("x = 1\n", encoding="utf-8")
    assert "scripts/s1.py" in _qbm_bench._collect_overlay_py_scripts(tmp_path, None, set())
    assert _qbm_bench._measure_live_sast_violations(tmp_path, set()) == 0


@pytest.mark.fast
def test_c067_qbm_bench_cov_junit_and_targets(tmp_path: Path) -> None:
    cov = tmp_path / "cov.json"
    cov.write_text(json.dumps({"totals": {"percent_statements_covered": 81.2, "percent_branches_covered": 72.4, "percent_covered": 77.5}}), encoding="utf-8")
    ext = _qbm_bench._extract_coverage_totals(cov)
    assert ext["statement_coverage_pct"] == 81.2
    assert ext["true_branch_coverage_pct"] == 72.4
    assert _qbm_bench._extract_coverage_totals(tmp_path / "no.json") == {}
    jx = tmp_path / "junit.xml"
    jx.write_text('<testsuites time="1.23"></testsuites>', encoding="utf-8")
    assert _qbm_bench._extract_junit_wall_s(jx, 9.0) == 1.23
    env: Dict[str, str] = {}
    cwd, tgts = _qbm_bench._prepare_qbm_targets(tmp_path, None, {"a.py": tmp_path / "tests" / "a.py"}, env, include_staging=False)
    assert cwd == tmp_path
    assert tgts == [str(tmp_path / "tests")]


@pytest.mark.fast
def test_c067_qbm_bench_counts_and_format_result() -> None:
    counts = _qbm_bench._compute_qbm_counts({"passed": 10, "failed": 0, "skipped": 1, "xfailed": 2, "deselected": 1}, rc=1)
    assert counts[0] == 10
    assert counts[1] == 1
    assert counts[2] == 3
    assert counts[5] == 15
    fmt = _qbm_bench._format_qbm_live_result({"passed": 10}, {"statement_coverage_pct": 85.0}, 0.5, 0, 11, 0)
    assert fmt["unit_tests_passed"] == 10
    assert fmt["statement_coverage_pct"] == 85.0
    assert fmt["sast_critical_violations"] == 0


@pytest.mark.fast
def test_c067_qbm_bench_run_single_and_measure_live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_ok.py").write_text("def test_ok(): assert 1 == 1\n", encoding="utf-8")
    fake_proc = type("Proc", (), {"returncode": 0, "stdout": "3 passed in 0.12s\n", "stderr": ""})()
    fake_sub = type("Sub", (), {"DEVNULL": -3, "run": staticmethod(lambda *a, **kw: fake_proc)})()
    monkeypatch.setattr(_qbm_mod, "subprocess", fake_sub)
    res = _qbm_bench.measure_live_pytest_metrics(workspace_root=tmp_path, with_coverage=False)
    assert res["unit_tests_passed"] == 3
    assert res["failed_tests"] == 0
    assert res["pass_rate_pct"] == 100.0


@pytest.mark.fast
def test_c067_qbm_ratchet_sanitize_missing_and_bounds() -> None:
    san = _ratchet_core._sanitize_and_expand_metrics({"unit_tests_total": 20, "pass_rate_pct": 95.0, "_recalibrated": True})
    assert san["unit_tests_pass_pct"] == 95.0
    assert "_recalibrated" not in san
    miss = _ratchet_core._collect_missing_required_metrics({"total_golden_tests": {"current": 10}, "unit_tests_passed": {"current": 10}}, {"total_golden_tests": 10})
    assert any(item["metric"] == "unit_tests_passed" for item in miss)
    assert _ratchet_core._eval_bounded_grid_count("total_golden_tests", 5, 10) is not None
    assert len(_ratchet_core._eval_per_grid_bounds({"per_grid_counts": {"G4": 200}})) == 1


@pytest.mark.fast
def test_c067_qbm_ratchet_check_compliance_and_gates(tmp_path: Path) -> None:
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    bad = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(100, 70.0, 70.0, 60.0))
    assert bad["verdict"] == "FAIL"
    ok = _ratchet_core.check_baseline_compliance(str(bp), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    assert ok["verdict"] == "PASS"
    assert _ratchet_core._check_zero_fail_and_skip(1, 0) is not None
    assert _ratchet_core._validate_legitimate_update_gate(_make_qbm_12_metrics(10), min_floor=20) is not None


@pytest.mark.fast
def test_c067_qbm_ratchet_update_and_recalibrate(tmp_path: Path) -> None:
    bp = tmp_path / "nk_tracking" / "quality_baseline.json"
    _qbm_mod.update_baseline_metrics(str(bp), _make_qbm_12_metrics(100, 90.0, 90.0, 80.0))
    up = _ratchet_core.update_baseline_metrics(str(bp), _make_qbm_12_metrics(105, 91.0, 91.0, 81.0), reason="w3")
    assert up["status"] == "UPDATED"
    rec = _ratchet_core.recalibrate_baseline(str(bp), target_golden_tests=105, pytest_duration_s=4.0, combined_coverage_pct=91.0, statement_coverage_pct=91.0, true_branch_coverage_pct=81.0, reason="w3")
    assert rec["status"] == "UPDATED"
