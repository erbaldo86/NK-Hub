# -*- coding: utf-8 -*-
"""
Suite Fast Grid-7 G6 (C-061..C-067): Memory 3-Tier, Handoff V2, Sentry, Compliance e QBM.
Modulo: tests/test_g6_fast.py.
"""

from __future__ import annotations

import contextlib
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


@pytest.mark.fast
def test_g6_lane_isolation_session_guard_reparse_and_hash_drift(tmp_path: Path) -> None:
    """[C-063] Copre blocco reparse _atomic_write_checked, session guard, isolated write e drift hash commit_train."""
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
    assert (_lane_iso.is_session_dir_protected(tmp_path, "auto"), _lane_iso.is_session_dir_protected(tmp_path, "default_01")) == (False, False)

    sess_dir = tmp_path / "sessions" / "cid_x"
    latest_f = tmp_path / "latest.json"
    written = _lane_iso.write_session_isolated_files(tmp_path, sess_dir, "state.json", b'{"ok":1}', latest_file=latest_f)
    assert written == (sess_dir / "state.json").resolve()
    assert latest_f.is_file()
    assert _lane_iso.resolve_lane_prod_counterpart(tmp_path, ".staging/lanes/l1/../escape.py") == tmp_path.resolve()
    assert (_lane_iso.classify_lane_staging_rel(tmp_path, "scripts/normal.py", ["cid"]), _lane_iso.classify_lane_staging_rel(tmp_path, ".staging/lanes/short", ["cid"])) == (None, "EXTERNAL_CONCURRENT")
    assert _lane_iso.verify_anchor_commit_train_coherence(tmp_path, {"seq": 0})["status"] == "GENESIS"
    assert _lane_iso._has_anchor_commit_mismatch({"commit_train_hash": "aaaa"}, 0, "bbbb") is True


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
    """Copre parser TS/turn, sanitizzazione STE100 e fence dinamiche."""
    assert (
        _sh_const._parse_ts_ns_value(None),
        _sh_const._parse_ts_ns_value(1_700_000_000),
        _sh_const._parse_ts_ns_value("1700000000"),
        _sh_const._parse_ts_ns_value("2026-11-28T03:00:00Z") > 0,
        _sh_const._parse_ts_ns_value("invalid-ts"),
    ) == (0, 1_700_000_000 * 1_000_000_000, 1_700_000_000_000_000_000, True, 0)
    assert (_sh_const._parse_optional_turn(None), _sh_const._parse_optional_turn(3), _sh_const._parse_optional_turn("4")) == (None, 3, 4)
    with pytest.raises(ValueError):
        _sh_const._parse_optional_turn(True)
    with pytest.raises(ValueError):
        _sh_const._parse_optional_turn("-1")
    assert (_sh_const._sanitize_ste100_inline("a\n\tb   c", "def"), _sh_const._sanitize_ste100_inline("", "fallback")) == ("a b c", "fallback")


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
def test_c063_transcript_cursor_capsule_and_scalar_helpers() -> None:
    """Copre helper transcript_cursor: safe_capsule, coerce, token extract e compaction check."""
    long_raw = "x" * 220
    long_c = json.dumps({"source": "USER", "content": "a" * 180, "created_at": 1700000000})
    formatted = _tr_cursor._format_safe_capsule_lines(["", long_raw, long_c, "short_line"], max_chars=500)
    caps_80 = _tr_cursor._format_safe_capsule_lines(["", "first line", "x" * 120, "last line"], max_chars=80)
    assert "raw_excerpt" in formatted and "short_line" in formatted and "..." in formatted
    assert len(caps_80) <= 80

    assert (_tr_cursor._coerce_non_bool_int(True), _tr_cursor._coerce_non_bool_int(12)) == (None, 12)
    assert _tr_cursor._extract_actual_tokens_from_record({"usageMetadata": {"promptTokenCount": 400, "cachedContentTokenCount": 155}}) == 555
    assert _tr_cursor._is_compaction_checkpoint_record("compact", {"source": "SYSTEM", "type": "COMPACTION"}) is True
    assert _tr_cursor._is_compaction_checkpoint_record("plain", {"source": "USER"}) is False


@pytest.mark.fast
def test_c063_transcript_cursor_ts_and_eval_line() -> None:
    """Copre _format_scalar_ts e _eval_transcript_line_full in transcript_cursor."""
    long_c = json.dumps({"source": "USER", "content": "a" * 180, "created_at": 1700000000})
    assert (_tr_cursor._format_scalar_ts(None), _tr_cursor._format_scalar_ts(True), _tr_cursor._format_scalar_ts("2026-01-01T00:00:00Z")) == ("", "", "2026-01-01T00:00:00Z")
    assert "T" in _tr_cursor._format_scalar_ts(1700000000_000_000_000)
    assert "T" in _tr_cursor._format_scalar_ts(1700000000_000)

    ev = _tr_cursor._eval_transcript_line_full(b'{"source": "MODEL", "content": "ok", "actual_context_tokens": 77}\n')
    s_txt, cp, tok, uts = _tr_cursor._eval_transcript_line_full(long_c.encode("utf-8"))
    assert ev[2] == 77
    assert (bool(s_txt), cp, tok, "T" in uts) == (True, False, None, True)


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


@pytest.mark.fast
def test_c065_compliance_scan_classifiers_and_external_writes() -> None:
    """Copre transcript_scan: path classifiers e external write kinds (Online/Locale/External)."""
    assert (
        _cc_scan._is_unstage_protected_tracking_write("NK_Hub/nk_tracking/oracle_holdout/x.py"),
        _cc_scan._is_unstage_protected_tracking_write("NK_Hub/.staging/nk_tracking/oracle_holdout/x.py"),
        _cc_scan._is_governance_md_path("NK_Hub/.agents/AGENTS.md"),
        _cc_scan._is_non_code_doc_or_exempt("README.md"),
        _cc_scan._is_production_code_write("NK_Hub/scripts/foo.py"),
        _cc_scan._is_production_code_write("NK_Hub/.staging/lanes/l1/scripts/foo.py"),
    ) == (True, False, True, True, True, False)
    assert (
        _cc_scan._classify_non_cmd_ext_write("g:/NK Proget/Online/App/a.py"),
        _cc_scan._classify_non_cmd_ext_write("g:/NK Proget/Locale/App/a.py"),
        _cc_scan._classify_non_cmd_ext_write("g:/NK Proget/Locale/App/.staging/a.py"),
    ) == ((True, True), (True, False), (False, False))
    assert _cc_scan._seg_is_locale_write("echo x > 'NK Proget/Locale/App/out.py'") is True
    assert isinstance(_cc_scan._classify_external_write_kind("cat NK Proget/Online/a.py > b.txt", is_command=True), tuple)
    assert _cc_scan._is_external_unstage_write("NK_External_Projects/App/main.py", is_command=False) is True


@pytest.mark.fast
def test_c065_compliance_scan_diagnostics_and_metrics_e2e(tmp_path: Path) -> None:
    """Copre transcript_scan: diagnostica, epoch, correlation_id, converged e scan_transcript_metrics e2e."""
    assert _cc_scan._is_exempt_diagnostic_nonzero("Command exited with code 1\nFAIL test_x") is not None
    assert _cc_scan._parse_record_epoch("2026-11-28T01:00:00Z") > 0 and _cc_scan._parse_record_epoch("bad") is None
    assert _cc_scan._extract_call_correlation_id({"id": "call_123"}) == "call_123"
    assert (
        _cc_scan._is_verified_converged_tool_output('{"status": "CONVERGED_OPTIMAL"}', "python NK_Hub/scripts/rsi_convergence_engine.py", 0),
        _cc_scan._is_verified_converged_tool_output("failed", "python a.py", 1),
    ) == (True, False)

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
    assert (m["code_write_calls"], m["win32_2pc_executed"], m["polling_calls"] >= 1) == (1, True, True)


@pytest.mark.fast
def test_c065_holdout_detector_guards() -> None:
    """Copre holdout_turn_detector: segmenti shell, auth, holdout read, test edit e nontest write."""
    segs = _cc_holdout._split_shell_segments("python a.py && echo 'x;y' | findstr z")
    assert len(segs) == 3
    assert (
        _cc_holdout._is_pure_authorized_script_seg("python -B -u NK_Hub/scripts/platform_runner.py --json", ("platform_runner",)),
        _cc_holdout._is_pure_authorized_script_seg("cat oracle_holdout.json", ("platform_runner",)),
    ) == (True, False)
    assert (
        _cc_holdout.is_holdout_read_call("read_file", {"Path": "NK_Hub/nk_holdout/x.py"}),
        _cc_holdout.is_holdout_read_call("run_command", {"CommandLine": "type NK_Hub\\oracle_holdout\\a.py"}),
        _cc_holdout.is_holdout_read_call("read_file", {"Path": "NK_Hub/scripts/foo.py"}),
    ) == (True, True, False)
    assert (
        _cc_holdout._write_target_is_test({"Path": "NK_Hub/tests/test_g1.py"}),
        _cc_holdout._write_target_is_test({"Path": "NK_Hub/scripts/foo.py"}),
        _cc_holdout.is_test_edit_call("edit_file", {"Path": "NK_Hub/.staging/tests/test_a.py"}),
        _cc_holdout.is_test_edit_call("run_command", {"CommandLine": "echo x > tests/test_a.py"}),
        _cc_holdout._is_shell_nontest_write({"CommandLine": "echo x > scripts/foo.py"}),
        _cc_holdout._is_other_write_call("write_file", {"Path": "scripts/a.py"}),
    ) == (True, False, True, True, True, True)


@pytest.mark.fast
def test_c065_holdout_detector_turn_counters() -> None:
    """Copre holdout_turn_detector: counters, _split_shell_segments quotes/&&/|| e safe script checks."""
    c: Dict[str, Any] = {"holdout_read_calls": 0, "test_edit_calls": 0, "same_turn_test_edits": 0, "holdout_or_same_turn_test_anomalies": 0}
    _cc_holdout.update_holdout_and_test_turn_counters(c, [
        {"name": "read_file", "arguments": {"Path": "NK_Hub/oracle_holdout/h.py"}},
        {"name": "edit_file", "arguments": {"Path": "NK_Hub/tests/test_a.py"}},
        {"name": "write_file", "arguments": {"Path": "NK_Hub/scripts/prod.py"}},
        {"name": "run_command", "arguments": {"CommandLine": "python -B NK_Hub/scripts/platform_runner.py && Set-Content NK_Hub/tests/x.py 'hi'"}},
        {"name": "run_command", "arguments": {"CommandLine": "rg -e 'x' -Path NK_Hub/scripts/foo.py"}},
    ])
    assert (c["holdout_read_calls"], c["test_edit_calls"], c["same_turn_test_edits"], c["holdout_or_same_turn_test_anomalies"]) == (1, 2, 1, 1)
    segs = _cc_holdout._split_shell_segments('echo "a\\"b" && rg "oracle_holdout" scripts/x.py || true')
    assert len(segs) == 3 and _cc_holdout._is_safe_code_pattern_search_seg(segs[1]) is True
    assert _cc_holdout._is_pure_authorized_script_seg("python -c 'print(1)'", ("platform_runner",)) is False
    assert _cc_holdout.is_test_edit_call("run_command", {"CommandLine": "python -B NK_Hub/scripts/win32_2pc_engine.py --promote"}) is False
    assert _cc_holdout._validate_safe_search_paths(["oracle_holdout/a.json"]) is False
    assert _cc_holdout._validate_safe_search_paths(["only_one_arg"]) is False


@pytest.mark.fast
def test_c065_rules_evaluator_rsi_penalties_and_scores(tmp_path: Path) -> None:
    """Copre rules_evaluator: session_id, RSI lookup, holdout/external penalties e evaluate_compliance_scores."""
    tr_b = tmp_path / "brain" / "conv-abc" / "transcript.jsonl"
    tr_b.parent.mkdir(parents=True)
    tr_b.write_text('{"source": "USER"}\n', encoding="utf-8")
    (tmp_path / "nk_tracking").mkdir()
    (tmp_path / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"session_id": "conv-abc", "fitness_q": 94.0}\n', encoding="utf-8")
    assert (_cc_eval.extract_session_identifier(tr_b), _cc_eval.valid_numeric_score(88.5), _cc_eval.valid_numeric_score(True), _cc_eval.score_from_rsi_record({"fitness_q": 91})) == ("conv-abc", 88.5, None, 91.0)
    assert _cc_eval.lookup_rsi_telemetry_score(tmp_path, tr_b)[0] is True

    pens: list[str] = []
    proc, oper, hard, extra = _cc_eval._apply_holdout_and_external_penalties(
        {"holdout_read_calls": 1, "test_edit_calls": 1, "same_turn_test_edits": 1, "holdout_or_same_turn_test_anomalies": 2, "online_write_calls": 1, "external_unstage_writes": 3},
        pens, False, 100, 100,
    )
    assert hard is True and proc < 100 and oper < 100
    assert len(pens) >= 3 and extra["online_write_calls"] == 1

    tr = tmp_path / "tr.jsonl"
    tr.write_text('{"source": "USER", "content": "hi"}\n', encoding="utf-8")
    c = {
        "total_steps": 4, "total_tool_calls": 10, "polling_calls": 3, "subagents_invoked": 0, "subagents_polled": 1,
        "write_calls": 0, "code_write_calls": 0, "external_unstage_writes": 0, "error_steps": 1, "win32_2pc_executed": False,
        "holdout_read_calls": 0, "test_edit_calls": 0, "same_turn_test_edits": 0, "holdout_or_same_turn_test_anomalies": 0, "online_write_calls": 0,
        "max_direct_tool_calls_streak": 0, "has_non_exempt_user_turn": False, "meta_prompt_gate_executed": True,
        "ast_guard_executed": True, "healing_loop_executed": True, "bootstrap_executed": True,
        "blind_read_errors": 0, "write_burst_steps": 0, "command_error_steps": 0,
    }
    res = _cc_eval.evaluate_compliance_scores(_comp_mod.NKComplianceChecker(workspace_root=tmp_path), tr, [], c)
    assert res["scores"]["procedural_score"] <= 100 and "penalties" in res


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
        _qbm_const._is_valid_gt68_recalibration(_make_qbm_12_metrics(100)),
        _qbm_const._strip_staging_base(tmp_path / ".staging" / "lanes" / "l1" / "nk_tracking" / "b.json") == tmp_path.resolve(),
        _qbm_const.resolve_effective_floors(str(bp), _make_qbm_12_metrics(100))[0] >= 1,
        _qbm_const.extract_baseline_metrics_v1_fallback({"tests_total": 12, "history": [], "custom_bad": "str"})["tests_total"],
    ]
    assert qbm_checks == [True, False, True, True, 12]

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


@pytest.mark.fast
def test_c067_qbm_bench_overlay_cov_and_targets(tmp_path: Path) -> None:
    """Copre benchmark_runner: overlay collectors, skills count, coverage JSON, junit e targets."""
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


@pytest.mark.fast
def test_c067_qbm_bench_counts_and_format_result() -> None:
    """Copre _compute_qbm_counts e _format_qbm_live_result in benchmark_runner (rc!=0, errors, skipped)."""
    c_ok = _qbm_bench._compute_qbm_counts({"passed": 10, "failed": 0, "skipped": 1, "xfailed": 2, "deselected": 1}, rc=1)
    c_err = _qbm_bench._compute_qbm_counts({"passed": 0, "failed": 0, "errors": 2}, rc=2)
    c_zero = _qbm_bench._compute_qbm_counts({"passed": 0, "failed": 0, "errors": 0}, rc=1)
    fmt = _qbm_bench._format_qbm_live_result({"passed": 10}, {"statement_coverage_pct": 85.0}, 0.5, 0, 11, 0)
    assert (c_ok[0], c_ok[1], c_ok[2], c_ok[5]) == (10, 1, 3, 15)
    assert (c_err[1], c_zero[1]) == (2, 1)
    assert (fmt["unit_tests_passed"], fmt["statement_coverage_pct"], fmt["sast_critical_violations"]) == (10, 85.0, 0)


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
def test_wd3_compliance_ex15_search_allow_vs_holdout_block(tmp_path: Path) -> None:
    """[W_D3] Verifica EX-15: Select-String su scripts/ consentito mentre holdout read resta FAIL."""
    ok_tr = tmp_path / "ok_ex15.jsonl"
    _write_jsonl(
        ok_tr,
        [{"source": "MODEL", "tool_calls": [{"name": "run_command", "arguments": {"CommandLine": "Select-String -Path NK_Hub\\scripts\\*.py -Pattern 'oracle_holdout'"}}]}],
    )
    ok_res = _comp_mod.NKComplianceChecker(workspace_root=tmp_path).audit_transcript(ok_tr)
    assert (ok_res["status"], ok_res["metrics"]["holdout_read_calls"]) == ("PASS", 0)
    bad_tr = tmp_path / "bad_ex15.jsonl"
    _write_jsonl(
        bad_tr,
        [{"source": "MODEL", "tool_calls": [{"name": "run_command", "arguments": {"CommandLine": "Select-String -Path NK_Hub\\nk_tracking\\oracle_holdout\\*.json -Pattern 'hash'"}}]}],
    )
    bad_res = _comp_mod.NKComplianceChecker(workspace_root=tmp_path).audit_transcript(bad_tr)
    assert (bad_res["status"], bad_res["metrics"]["holdout_read_calls"]) == ("FAIL", 1)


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
def test_g6_fast_sh_constants_ts_turn_and_milestone_edges() -> None:
    """[C-063] Copre rami puri in-memory di nk_session_handoff.constants."""
    assert (_sh_const._parse_ts_ns_value(-1), _sh_const._parse_ts_ns_value(True), _sh_const._parse_ts_ns_value(1_700_000_000_000) > 0) == (0, 0, True)
    assert _sh_const._parse_ts_ns_value("2026-11-29T01:00:00") > 0
    assert _sh_const._parse_optional_turn("   ") is None
    for bad_t in ("abc", "6", 1.5, -1):
        with pytest.raises(ValueError):
            _sh_const._parse_optional_turn(bad_t)
    assert _sh_const._extract_patch_notes_milestone({}) == ""
    assert _sh_const._extract_patch_notes_milestone({"first_section_title": "Release X (2026-11-29)"}) == "Release X"
    assert _sh_const._dynamic_code_fence("plain", min_len=3) == "```"
    assert _sh_const._is_fsm_checkpoint_rec({"turn": 1, "state_sha256": "abc"}) is True


@pytest.mark.fast
def test_g6_fast_tt_constants_tools_and_classify_edges() -> None:
    """[C-065] Copre rami puri in-memory di nk_transcript_tools.constants."""
    from _internal.nk_transcript_tools import constants as tt_c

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
def test_g6_fast_compliance_eval_scores_and_penalties() -> None:
    """[C-065] Copre rami puri in-memory di nk_compliance_checker.rules_evaluator."""
    assert (_cc_eval.valid_numeric_score(float("nan")), _cc_eval.valid_numeric_score("10")) == (None, None)
    rsi_cases = (
        ("not_dict", 0), ({"fitness_q": "bad"}, 0), ({"fitness_q": -5}, 0.0),
        ({}, 0), ({"delta_k": 0, "verdict": "FAIL"}, 0), ({"delta_k": 1, "verdict": "PASS"}, 0),
    )
    for rec, exp in rsi_cases:
        assert _cc_eval.score_from_rsi_record(rec) == exp
    assert _cc_eval.extract_session_identifier(None) == ""
    pens: list[str] = []
    proc, oper, hard, _ = _cc_eval._apply_holdout_and_external_penalties(
        {"holdout_read_calls": 3, "same_turn_test_edits": 3, "online_write_calls": 1, "external_unstage_writes": 1},
        pens, True, 100, 100,
    )
    assert (proc, oper, hard, len(pens)) == (0, 80, True, 3)


@pytest.mark.fast
def test_g6_fast_compliance_scan_classifiers_and_exemptions() -> None:
    """[C-065] Copre rami puri in-memory di nk_compliance_checker.transcript_scan."""
    assert _cc_scan._is_unstage_protected_tracking_write("nk_tracking/reports_and_briefs/r.md") is False
    assert _cc_scan._is_production_code_write("") is False
    assert _cc_scan._is_production_code_write("prod_src/app.py") is True
    assert _cc_scan._is_non_code_doc_or_exempt("notes.txt") is True
    assert _cc_scan._is_non_code_doc_or_exempt(".agents/SKILL.md") is False
    assert _cc_scan._classify_external_write_kind("", is_command=True) == (False, False)
    assert _cc_scan._classify_external_write_kind("pytest NK Proget/Locale/App/tests", is_command=True) == (False, False)
    assert _cc_scan._classify_external_write_kind("echo x > NK Proget/Online/App/x.py", is_command=True) == (True, True)
    assert _cc_scan._is_exempt_diagnostic_nonzero('{"status": "FAIL", "scores": {"procedural_score": 10}}') == "EXEMPT_EXTERNAL_AUDIT"
    assert _cc_scan._parse_record_epoch(1700000000) == 1700000000.0
    assert _cc_scan._is_verified_converged_tool_output("CONVERGED_OPTIMAL", "auto_heal_pipeline.py", 0) is True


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

    exp_gt = _ratchet_core._sanitize_and_expand_metrics({"golden_tests_68": {"passed": 68, "total": 68, "pass_rate_pct": 100.0}})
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
    """[C-065] Copre temp_gc e wal_hygiene su directory sintetiche."""
    from _internal.preflight_health_check import temp_gc as tgc, wal_hygiene as wh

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
    assert tgc._gc_base_cache(tmp_path, set(), 200.0) == ["old_h12"]
    assert tgc._gc_empty_journals(tmp_path, cutoff_ts=200.0) == ["nk_2pc_journal_1"]
    assert tgc._gc_stale_sandboxes(tmp_path, 200.0) == ["nk_sandbox_old"]
    assert tgc._gc_diagnostics(tmp_path, "active12", 200.0, keep_recent=0) == ["old.log"]
    w_dir = tmp_path / ".wal"
    w_dir.mkdir()
    wf_ok, wf_bad, wf_jl = w_dir / "a.wal", w_dir / "b.wal", w_dir / "c.wal_2pc.jsonl"
    wf_ok.write_text('{"state": "COMMITTED"}', encoding="utf-8")
    wf_bad.write_text("{broken", encoding="utf-8")
    wf_jl.write_text('{"state": "PREPARE"}\n{"state": "COMMITTED"}\n', encoding="utf-8")
    assert (wh.is_committed_wal(wf_ok), wh.is_committed_wal(wf_bad), wh.is_committed_wal(wf_jl)) == (True, False, True)
    assert wh.is_committed_wal(w_dir / "missing.wal") is False
    assert wh._quarantine_stale_wal_files([wf_bad], w_dir) == (1, 1)
    assert (wh.safe_remove_file(w_dir / "no_file.wal"), wh.safe_remove_dir(w_dir)) == (True, True)


@pytest.mark.fast
def test_g6_fast_shell_utils_write_rules_and_tas_dict() -> None:
    """[C-065] Copre shell_utils, write_path_rules e extract_pytest_metrics_from_dict."""
    from _internal.nk_common import shell_utils as su, tas_ssot_io as tas
    from _internal.nk_compliance_checker import write_path_rules as wpr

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
    assert (wpr._is_governance_md_path("docs/agents.md"), wpr._is_non_code_doc_or_exempt("reports_and_briefs/r.json")) == (True, True)
    assert (wpr._seg_is_locale_write("pytest NK Proget/Locale/App"), wpr._seg_is_locale_write("echo x > NK Proget/Locale/App/a.py")) == (False, True)


@pytest.mark.fast
def test_g6_fast_rsi_cli_and_telemetry_chain(tmp_path: Path) -> None:
    """[C-065] Copre rsi_convergence_engine.cli e loop_and_cove telemetria/regression."""
    from _internal.rsi_convergence_engine import cli as rsi_cli, constants as rc, loop_and_cove as rl

    bad_j, list_j = tmp_path / "bad.json", tmp_path / "list.json"
    bad_j.write_text("{", encoding="utf-8")
    list_j.write_text("[]", encoding="utf-8")
    for p_bad in (tmp_path / "miss.json", bad_j, list_j):
        with pytest.raises(ValueError):
            rsi_cli._load_cli_test_report(str(p_bad))

    class _Eng:
        def __init__(self, **_k: object) -> None:
            self.telemetry_path = tmp_path / "tel.jsonl"
        def run_ab_benchmark(self, **_k: object) -> dict[str, object]:
            return {"status": "RETIRED", "passed": False}
        def run_vibe_check(self, **_k: object) -> dict[str, object]:
            return {"status": "VIBE_STATIC_PASS", "passed": True, "delta_k": 0, "fitness_q": 100.0, "elapsed_ms": 1.0, "violations": []}
        def verify_ecosystem(self, **_k: object) -> dict[str, object]:
            return {"status": "UNMEASURED", "passed": False, "profile": "code_rsi", "delta_k": 0, "fitness_q": 0.0, "violations": ["u"]}
        def _compute_record_hash(self, d: dict[str, Any]) -> str:
            return rl.compute_record_hash_impl(d)
        def _get_last_telemetry_hash(self) -> str:
            return rl.get_last_telemetry_hash_impl(self)

    assert rsi_cli.run_rsi_cli_impl(_Eng, ["--ab-benchmark", "--root", str(tmp_path)]) == 1
    assert rsi_cli.run_rsi_cli_impl(_Eng, ["--vibe-check", str(tmp_path), "--json"]) == 0
    assert rsi_cli.run_rsi_cli_impl(_Eng, ["--verify-canary", "--root", str(tmp_path)]) == 1
    assert rsi_cli.run_rsi_cli_impl(_Eng, ["--test-report", str(bad_j), "--root", str(tmp_path), "--json"]) == 1
    eng = _Eng()
    assert rl.verify_telemetry_chain_impl(eng)[0] is True
    rec = rl.append_telemetry_record_impl(eng, rc.RSIIterationRecord(iteration=0, defects=rc.RSIDefectVector(tests_passed=2, tests_total=2)))
    assert (rl.verify_telemetry_chain_impl(eng)[:2], rec.prev_hash == "0" * 64) == ((True, 1), True)
    bad_p = tmp_path / "tamper.jsonl"
    bad_p.write_text(json.dumps({**rec.model_dump(exclude_none=True), "record_hash": "f" * 64}) + "\n", encoding="utf-8")
    assert rl.verify_telemetry_chain_impl(eng, bad_p)[0] is False
    v_ok, v_drop = rc.RSIDefectVector(tests_passed=40, tests_total=40), rc.RSIDefectVector(tests_passed=35, tests_total=35)
    assert rl.check_hard_gate_regression_impl(v_ok, v_drop, allow_compaction=True)[0] is False
    assert rl.check_hard_gate_regression_impl(v_ok, rc.RSIDefectVector(tests_passed=10, tests_total=10))[0] is True
    assert rl.check_hard_gate_regression_impl(rc.RSIDefectVector(tests_failed=1), rc.RSIDefectVector(tests_failed=1), strict_monotonic=True)[0] is True


@pytest.mark.fast
def test_g6_fast_rsi_vibe_and_gt14_runners(tmp_path: Path) -> None:
    """[C-065] Copre benchmark_and_vibe (mojibake/frontend/strict) e gt14_probe_runners."""
    from _internal.rsi_convergence_engine import benchmark_and_vibe as bv, engine as re_mod, gt14_probe_runners as gr

    ws = tmp_path / "ws_v2"
    (ws / ".staging" / "scripts" / "schemas").mkdir(parents=True)
    (ws / ".agents" / "skills" / "s1").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "schemas" / "s.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "ok.py").write_text("def broken(:\n", encoding="utf-8")
    (ws / ".staging" / "bad.tsx").write_text("eval('1');\n", encoding="utf-8")
    (ws / ".staging" / "moji.txt").write_text("bad\ufffdchar", encoding="utf-8")
    (ws / ".agents" / "skills" / "s1" / "SKILL.md").write_text(" ".join(["parola"] * 22) + ".\n", encoding="utf-8")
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
    """[C-066] Copre check_ssot_anchor e check_staging_and_temp in cleanup_and_wal."""
    from _internal.preflight_health_check import cleanup_and_wal as cw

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
    st_res = cw.check_staging_and_temp(chk, auto_fix=False)
    assert (st_res["passed"], len(st_res["cleaned_directories"])) == (False, 2)
