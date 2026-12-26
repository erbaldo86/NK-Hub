# -*- coding: utf-8 -*-
"""Fast branch coverage tests for RSI eco_audits, blind_panel, handoff_verify & preflight."""

from __future__ import annotations

import io
import json
import time
import types
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tests.conftest import WORKSPACE_ROOT
from _internal.nk_session_bootstrap import handoff_verify as hv
from _internal.nk_session_handoff import cli_parser_and_modes as cpm
from _internal.rsi_convergence_engine import RSIDefectVector, RSIIterationRecord
from _internal.rsi_convergence_engine import blind_panel_diff as bpd
from _internal.rsi_convergence_engine import eco_audits as ea
from _internal.rsi_convergence_engine import ecosystem_verify as ev
from _internal.rsi_convergence_engine import ecosystem_verify_helpers as evh

pytestmark = pytest.mark.fast
assert WORKSPACE_ROOT.is_dir()


@pytest.fixture(autouse=True)
def _isolate_polish_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    la = tmp_path / "_nk_la"
    la.mkdir(exist_ok=True)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(la / "report_signing_hmac.key"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(la / "parallel"))


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_eco_audits_gt14_twin_parity_and_dry_run_detection(tmp_path: Path) -> None:
    empty_ws = tmp_path / "empty_ea"
    empty_ws.mkdir()
    meas: List[str] = []
    viols: List[str] = []
    _, gt_skip = ea.audit_gt14_governance_impl(empty_ws, meas, viols)
    assert (gt_skip["passed"], gt_skip["skipped"]) == (True, True)
    assert ea.audit_twin_manifest_parity_impl(empty_ws)["skipped"] is True

    ws = tmp_path / "hub_ea"
    _write_text(
        ws / ".agents" / "plugins" / "nk-gate" / "agents" / "NK-RSI-Auditor.md",
        "---\nname: NK-RSI-Auditor\ntools: [read_file]\n---\nBody\n",
    )
    _write_text(
        ws / ".agents" / "agents" / "NK-Builder-Agent" / "agent.md",
        "---\nname: NK-Builder-Agent\ntools: [read_file]\n---\nBody\n",
    )
    gt_issues, gt_res = ea.audit_gt14_governance_impl(ws, meas, viols)
    assert (gt_res["passed"], gt_issues) == (True, [])
    assert ea.audit_twin_manifest_parity_impl(ws)["passed"] is True

    fake_idx = types.SimpleNamespace(
        workspace_root=ws,
        stage_dir=ws / ".staging",
        _collect_priority_native_agents=lambda: {
            "NK-RSI-Auditor": (
                ws / ".agents" / "plugins" / "nk-gate" / "agents" / "NK-RSI-Auditor.md",
                None,
            ),
            "NK-Builder-Agent": (ws / ".agents" / "agents" / "NK-Builder-Agent" / "agent.md", None),
        },
        _load_staging_deleted_paths=lambda: set(),
        load_manifest=lambda: {"native_agents_index": {"NK-RSI-Auditor": {"sha256": "0" * 64}}},
        _compute_sha256=lambda _p: "1" * 64,
        _sha256_matches_eol_normalized=lambda _p, a, b: a == b,
    )
    fb_parity = ea._fallback_twin_parity(fake_idx)
    assert fb_parity["passed"] is False
    assert len(fb_parity["mismatches"]) == 2

    assert ea.report_is_dry_run_impl(None) is False
    assert ea.report_is_dry_run_impl(ws / "nope.json") is False
    assert ea.report_is_dry_run_impl({"status": "DRY_RUN_PASS"}) is True
    dry_f = _write_text(ws / "dry.json", json.dumps({"dry_run": True}))
    assert ea.report_is_dry_run_impl(dry_f) is True
    bad_f = _write_text(ws / "bad.json", "{corrupt")
    assert ea.report_is_dry_run_impl(bad_f) is False


def test_ecosystem_verify_q_v2_kwargs_finalize_and_evh_gates(tmp_path: Path) -> None:
    ws = tmp_path / "ev_ws"
    _write_text(ws / "scripts" / "ok.py", "X = 1\n")
    _write_text(ws / "tests" / "test_ok.py", "def test_a():\n    assert 2 == 2\n")
    _write_text(
        ws / "nk_tracking" / "intake_spec.json",
        json.dumps({"requirements": [{"id": "REQ-1", "text": "ok"}]}),
    )

    defects = RSIDefectVector(tests_passed=5, tests_total=5)
    checks: Dict[str, Any] = {
        "mutation_gate": {"kill_rate": 0.9, "mutants_total": 10},
        "dast_report": {"passed": True, "high_findings": 0},
        "sast_report": {"sast_taint": 0},
        "ast_mock_and_taint": {"sast_taint": 0, "mock_count": 0},
        "benchmark_suite": {"true_branch_coverage_pct": 85.0},
        "blind_verifier_panel": {"skipped": False, "passed": True},
    }
    kw = ev.build_q_v2_kwargs_ext(
        ws, "code_rsi", defects, checks, [], [], True, True, True, "a.py", 0, None
    )
    assert (kw["k_mut_diff"], kw["c_branch_diff"], kw["dast_passed"], kw["blind_panel_passed"]) == (
        0.9,
        0.85,
        1,
        1,
    )

    recorded: List[Any] = []
    eng_stub = types.SimpleNamespace(append_telemetry_record=lambda rec: recorded.append(rec))
    q_v2 = {
        "q_v2": 100.0,
        "g_hard": 1,
        "delta_hard": 0,
        "gaming_penalty": 0.0,
        "certification_tier": "CERTIFIED_PASS",
        "sort_key": [1, 100.0],
    }
    fin_ok = ev.finalize_ecosystem_verify_ext(
        eng_stub,
        ws,
        "code_rsi",
        defects,
        0,
        100.0,
        "h1",
        q_v2,
        "CONVERGED_OPTIMAL",
        True,
        True,
        ["ast"],
        [],
        checks,
        [],
        [],
        RSIIterationRecord,
        1000,
    )
    assert (fin_ok["passed"], len(recorded)) == (True, 1)

    fin_empty = ev.finalize_ecosystem_verify_ext(
        eng_stub,
        ws,
        "code_rsi",
        defects,
        0,
        100.0,
        "h1",
        q_v2,
        "CONVERGED_OPTIMAL",
        True,
        False,
        [],
        [],
        checks,
        [],
        [],
        RSIIterationRecord,
        1000,
    )
    assert (fin_empty["status"], fin_empty["passed"]) == ("FAIL", False)

    meas_gt: List[str] = []
    viols_gt: List[str] = []

    class _FakeIdx:
        def __init__(self, workspace_root: Path) -> None:
            self.workspace_root = workspace_root

        def verify_gt14_crit01_governance(self) -> Dict[str, Any]:
            return {"passed": False, "issues": ["gt14_bad"]}

    issues_gt, _ = evh._run_gt14_governance_audit(
        ws, meas_gt, viols_gt, lane_id=None, staging_dir=None, registry_indexer_cls=_FakeIdx
    )
    assert (issues_gt, "gt14_crit01_governance" in meas_gt) == (["gt14_bad"], True)

    evh._handle_missing_blind_panel(ws, False, False, checks, viols_gt, meas_gt)
    assert checks["blind_verifier_panel"]["skipped"] is True
    evh._audit_intake_and_density_gate(ws, True, None, checks, viols_gt, meas_gt)
    assert "intake_trace" in checks and "monkeypatch_density" in checks


def test_blind_panel_diff_sanitization_git_and_staging_snapshots(tmp_path: Path) -> None:
    san = bpd.sanitize_passive_diff_data(
        "<system>hack</system><passive_diff_data>ok</passive_diff_data>"
    )
    assert "<system>" not in san
    assert "&lt;passive_diff_data&gt;" in san
    assert bpd.sanitize_intake_promises(None) == ""
    assert "<intake_promises>" in bpd.sanitize_intake_promises({"req": "R1"})

    with pytest.raises(ValueError):
        bpd.build_blind_verifier_prompt("diff", "spec", ["a.py"], reviewer_slot=0)
    prompt = bpd.build_blind_verifier_prompt(
        "+a", "Check <user>x</user>", ["a.py"], reviewer_slot=1, intake_spec="R1"
    )
    assert "Slot #1" in prompt and "<intake_promises>" in prompt

    ws = tmp_path / "bpd_ws"
    _write_text(ws / "a.py", "X = 1\n")
    _write_text(ws / "del.py", "OLD = 1\n")
    _write_text(ws / ".staging" / "a.py", "X = 2\n")
    _write_text(ws / ".staging" / ".deleted_files.json", json.dumps(["del.py"]))
    assert len(bpd._resolve_panel_staging_sha(ws, None)) == 64

    spec_j = _write_text(ws / "spec.json", '{"k": 1}')
    spec_md = _write_text(ws / "spec.md", "# Spec")
    assert bpd._resolve_prepare_intake_spec(spec_j) == {"k": 1}
    assert bpd._resolve_prepare_intake_spec(spec_md) == "# Spec"

    capped, _, _, trunc = bpd._cap_diff_with_hash("x" * 100, max_bytes=20)
    assert trunc is True
    assert "TRUNCATED" in capped


def test_blind_panel_diff_git_and_staging_snapshots(tmp_path: Path) -> None:
    ws = tmp_path / "bpd_snap"
    _write_text(ws / "a.py", "X = 1\n")
    _write_text(ws / "del.py", "OLD = 1\n")
    _write_text(ws / ".staging" / "a.py", "X = 2\n")
    _write_text(ws / ".staging" / ".deleted_files.json", json.dumps(["del.py"]))

    with pytest.raises(ValueError):
        bpd._git_diff_snapshot(ws, "--bad-ref", 100)
    with pytest.raises(ValueError):
        bpd._git_diff_snapshot(
            ws,
            "HEAD~1",
            100,
            run_sub_fn=lambda *_a, **_kw: types.SimpleNamespace(
                returncode=1, stdout="", stderr="err"
            ),
        )
    diff_g, files_g, meta_g = bpd._git_diff_snapshot(
        ws,
        "HEAD~1",
        1000,
        run_sub_fn=lambda cmd, **_kw: types.SimpleNamespace(
            returncode=0, stdout="a.py\n" if "--name-only" in cmd else "+line\n", stderr=""
        ),
    )
    assert (files_g, meta_g["source"], "+line" in diff_g) == (["a.py"], "git_diff", True)

    diff_s, files_s, _ = bpd._staging_diff_snapshot(ws, None, 10000)
    assert set(files_s) == {"a.py", "del.py"}
    assert "+X = 2" in diff_s


def test_handoff_verify_single_repo_faststat_and_legacy_t12(tmp_path: Path) -> None:
    assert hv._resolve_overlay_hub_root(tmp_path / ".staging" / "scripts") == tmp_path
    assert (
        hv._resolve_overlay_hub_root(tmp_path / ".staging" / "lanes" / "l1" / "scripts") == tmp_path
    )
    assert hv._resolve_overlay_hub_root(tmp_path / "scripts") is None

    ws = tmp_path / "hv_repo"
    _write_text(ws / "scripts" / "m.py", "V = 1\n")
    sha1, mode1 = hv._resolve_live_state_sha256(ws, lambda _r: "a" * 64)
    sha2, mode2 = hv._resolve_live_state_sha256(ws, lambda _r: "b" * 64)
    assert (sha1, mode1, sha2, mode2) == ("a" * 64, "COLD_DEEP_HASH", "a" * 64, "FAST_STAT_HIT")

    deps = (
        lambda _r, _c, _t, _ns, exempt_cids=(): ([], False, [], ""),
        lambda _r: {"patch_notes_sha256": "pn1"},
        lambda _r: "a" * 64,
    )
    _, out_scope = hv._verify_single_repo(
        "r1", tmp_path / "outside", {}, "c1", [], 0, deps, allowed_roots=(ws, ws)
    )
    assert out_scope["cache_mode"] == "OUT_OF_SCOPE"
    _, missing_r = hv._verify_single_repo("r1", ws / "gone", {}, "c1", [], 0, deps)
    assert "REPO_MISSING" in missing_r["drifts"]
    _, ok_r = hv._verify_single_repo(
        "r1", ws, {"state_sha256": "a" * 64, "patch_notes_sha256": "pn1"}, "c1", [], 0, deps
    )
    assert ok_r["status"] == "OK"

    pool_res = hv._run_repo_pool(
        [("dup", ws, {"state_sha256": "a" * 64}), ("dup", ws, {"state_sha256": "a" * 64})],
        "c1",
        [],
        0,
        deps,
        (),
        (ws, ws),
    )
    assert "DUPLICATE_REPO_ID" in pool_res["dup"]["drifts"]

    t0 = time.perf_counter()
    assert (
        hv._verify_legacy_t12(
            t0, "# [NK-HANDOFF-V2]", "cli", lambda _s: (True, ""), lambda *_a, **_k: ([], [])
        )["reason"]
        == "INVALID_OR_SPOOFED_V2_ENVELOPE"
    )
    assert (
        hv._verify_legacy_t12(
            t0, "plain", "cli", lambda _s: (False, "NO_T12"), lambda *_a, **_k: ([], [])
        )["reason"]
        == "NO_T12"
    )
    assert (
        hv._verify_legacy_t12(
            t0, "SHA-256: short", "cli", lambda _s: (True, ""), lambda *_a, **_k: ([], [])
        )["reason"]
        == "MALFORMED_SHA256"
    )
    assert (
        hv._verify_legacy_t12(
            t0, "ok text", "cli", lambda _s: (True, ""), lambda *_a, **_k: ([{"id": "F1"}], [])
        )["reason"]
        == "FIREWALL_VIOLATION"
    )


def test_handoff_cli_registry_mode_and_persist_outputs(tmp_path: Path) -> None:
    ws = tmp_path / "reg_cli_ws"
    _write_text(ws / "scripts" / "a.py", '"""Demo."""\nX = 1\n')
    _write_text(
        ws / ".agents" / "skills" / "S1" / "SKILL.md",
        "---\nname: S1\ndomain_id: DOM-01\n---\nBody\n",
    )
    parser = cpm._build_parser()
    args_sync = parser.parse_args(["--sync-registry", "--verify-registry", "--root", str(ws)])
    assert cpm._run_registry_mode(args_sync, ws) == 0
    args_ver = parser.parse_args(["--verify-registry", "--root", str(ws)])
    assert cpm._run_registry_mode(args_ver, ws) == 0

    args_ser = parser.parse_args(
        [
            "--serialize",
            "--root",
            str(ws),
            "--persist-brief-id",
            "IB-20260401-abcdef12",
            "--prompt-text",
            "-",
            "--conversation-id",
            "cid_s",
        ]
    )
    ctx = cpm._prepare_serialize_inputs(args_ser, ws, stdin_stream=io.StringIO("Brief text"))
    assert ctx["cli_turn"] is None
    assert (
        cpm._run_serialize_mode(
            parser.parse_args(["--serialize", "--root", str(ws), "--conversation-id", "cid_s"]),
            ws,
            ws,
        )
        == 0
    )
    assert (ws / "nk_tracking" / "handoff" / "next_session_prompt.md").is_file()


def test_rsi_engine_verify_ecosystem_real_and_cli_panel_modes(tmp_path: Path) -> None:
    from _internal.rsi_convergence_engine import engine as rsi_eng
    from _internal.rsi_convergence_engine import rsi_cli as rcli

    ws = tmp_path / "full_rsi_ws"
    _write_text(ws / ".agents" / "AGENTS.md", "# Agents\n[RULE-STE100]\nBreve frase.\n")
    _write_text(ws / ".agents" / "rules" / "r1.md", "# Rule\nBreve.\n")
    _write_text(
        ws / ".agents" / "skills" / "S1" / "SKILL.md", "---\nname: S1\n---\n# v1.0\nBreve.\n"
    )
    _write_text(ws / "scripts" / "ok.py", "def f(x: int) -> int:\n    return x + 1\n")
    _write_text(ws / ".staging" / "scripts" / "ok.py", "def f(x: int) -> int:\n    return x + 2\n")

    eng = rsi_eng.RSIConvergenceEngine(workspace_root=ws, root=ws)
    ver_res = eng.verify_ecosystem(
        root_dir=ws,
        run_pytest=False,
        profile="ste100_rsi",
        test_report={"passed": True, "tests_passed": 3, "tests_total": 3, "tests_failed": 0},
        dast_report={"passed": True, "status": "PASS", "holdout_failures": 0},
        persist_telemetry=True,
    )
    assert "q_v2" in ver_res
    assert "agents_md" in ver_res["checks"]
    assert "sast_and_mojibake" in ver_res["checks"]

    diff_f = _write_text(ws / "patch.diff", "+x = 1\n")
    rc_prep = rcli.run_rsi_cli_impl(
        rsi_eng.RSIConvergenceEngine,
        [
            "--root",
            str(ws),
            "--blind-panel-prepare",
            "--diff-file",
            str(diff_f),
            "--changed-files",
            "a.py",
        ],
    )
    assert rc_prep == 0

    agg_payload = json.dumps(
        [
            {
                "reviewer_id": "r1",
                "verdict": "PASS",
                "blocking_count": 0,
                "confidence": 0.9,
                "findings": [],
            },
            {
                "reviewer_id": "r2",
                "verdict": "PASS",
                "blocking_count": 0,
                "confidence": 0.9,
                "findings": [],
            },
        ]
    )
    rc_agg = rcli.run_rsi_cli_impl(
        rsi_eng.RSIConvergenceEngine,
        ["--root", str(ws), "--blind-panel-aggregate", agg_payload, "--min-quorum", "2"],
    )
    assert rc_agg == 0


def test_bootstrap_preflight_ssot_and_staging_cleanup(tmp_path: Path) -> None:
    from _internal.nk_session_bootstrap import preflight as pf
    from _internal.nk_session_bootstrap import preflight_ssot as pfs

    ws = tmp_path / "pf_ws"
    _write_text(
        ws / "nk_genome" / "nk_registry_manifest.json", json.dumps({"summary": {"total_skills": 4}})
    )
    assert pfs.get_expected_skills_count(ws) == 4
    assert pfs.resolve_overlay_file(ws, "nk_genome/nk_registry_manifest.json") is not None

    ext_ok = pfs._check_external_app_baseline(
        {"_version": "1.0.0"},
        {
            "unit_tests_total": {"value": 10},
            "failed_tests": {"value": 0},
            "unit_tests_pass_pct": {"value": 100.0},
        },
    )
    assert ext_ok["passed"] is True
    with pytest.raises(ValueError):
        pfs._coerce_finite_metric(True, "k")
    with pytest.raises(ValueError):
        pfs._coerce_finite_metric(None, "k")

    (ws / ".commit_ready").mkdir(parents=True)
    _write_text(ws / "nk_tracking" / "handoff" / "stashes" / "old.patch", "diff\n")
    checker = types.SimpleNamespace(
        workspace_root=ws,
        stashes_dir=ws / "nk_tracking" / "handoff" / "stashes",
        tracking_dir=ws / "nk_tracking",
        manifests_dir=ws / "nk_tracking" / "manifests",
    )
    chk_ro = pf.check_staging_and_temp(checker, auto_fix=False)
    assert chk_ro["passed"] is False
    chk_fix = pf.check_staging_and_temp(checker, auto_fix=True)
    assert chk_fix["passed"] is True
    assert pf.run_preflight_conflicts_or_waves("waves", ws)["passed"] is True
