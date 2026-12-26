# -*- coding: utf-8 -*-
"""Fast branch coverage tests for QBM oracle lock audit, writer, CLI, and ratchet core."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Dict

import pytest

from tests.conftest import call_script_main_captured
import _internal.quality_baseline_manager as qbm_pkg
from _internal.nk_common.governance_token import mint_governance_token
from _internal.quality_baseline_manager import baseline_writer as bw
from _internal.quality_baseline_manager import cli as qbm_cli
from _internal.quality_baseline_manager import cli_helpers as ch
from _internal.quality_baseline_manager import oracle_lock_audit as ola
from _internal.quality_baseline_manager import profile_bounds as pb
from _internal.quality_baseline_manager import ratchet_core as rc

pytestmark = pytest.mark.fast


@pytest.fixture(autouse=True)
def _isolate_qbm_ratchet_stores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    la = tmp_path / "_nk_la"
    la.mkdir(exist_ok=True)
    monkeypatch.setenv("NK_EVIDENCE_CACHE_DIR", str(la / "evidence_cache"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(la / "report_signing_hmac.key"))
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(la / "governance_nonces.json"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(la / "parallel"))


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _make_v5_baseline(ws: Path) -> Path:
    bl = {
        "_version": "1.0.0",
        "schema_version": "5.0",
        "project": "DemoApp",
        "project_profile": "hub_lean",
        "baseline_date": "2026-01-01T00:00:00",
        "metrics": {
            "unit_tests_total": {"value": 10, "direction": "higher_is_better"},
            "unit_tests_passed": {"value": 10, "direction": "higher_is_better"},
            "unit_tests_pass_pct": {"value": 100.0, "direction": "higher_is_better"},
            "pass_rate_pct": {"value": 100.0, "direction": "higher_is_better"},
            "failed_tests": {"value": 0, "direction": "lower_is_better"},
            "tests_skipped": {"value": 0, "direction": "lower_is_better"},
            "sast_critical_violations": {"value": 0, "direction": "lower_is_better"},
        },
        "history": [],
    }
    return _write_json(ws / "nk_tracking" / "quality_baseline.json", bl)


def test_oracle_lock_single_entry_branches(tmp_path: Path) -> None:
    ws = tmp_path / "ws_oracle"
    tfile = ws / "tests" / "test_one.py"
    tfile.parent.mkdir(parents=True)
    tfile.write_bytes(b"def test_ok():\r\n    assert 2 == 2\r\n")
    lf_sha = _sha256_bytes(b"def test_ok():\n    assert 2 == 2\n")

    assert ola._oracle_anom("A", "B", "msg")["metric"] == "oracle_lock_integrity"
    assert ola._oracle_anom("A", "B", "msg", field="f1")["field"] == "f1"
    assert ola._resolve_locked_target_file(ws, ws / "tests", "test_one.py") == tfile.resolve()
    assert ola._resolve_locked_target_file(ws, ws / "tests", "../outside.py") is None

    eff_map: Dict[str, str] = {}
    assert (
        ola._check_single_oracle_entry(ws, ws / "tests", "missing.py", lf_sha, {}, {}, eff_map)
        is not None
    )
    assert (
        ola._check_single_oracle_entry(ws, ws / "tests", "test_one.py", None, {}, {}, eff_map)
        is not None
    )
    assert (
        ola._check_single_oracle_entry(
            ws, ws / "tests", "test_one.py", "nothex", {"test_one.py": "nothex"}, {}, eff_map
        )
        is not None
    )
    bad_sha = "0" * 64
    assert (
        ola._check_single_oracle_entry(
            ws, ws / "tests", "test_one.py", bad_sha, {"test_one.py": bad_sha}, {}, eff_map
        )
        is not None
    )
    assert (
        ola._check_single_oracle_entry(
            ws, ws / "tests", "test_one.py", lf_sha, {"test_one.py": lf_sha}, {}, eff_map
        )
        is None
    )
    assert eff_map == {"test_one.py": lf_sha}


def test_oracle_lock_items_and_combined_sha() -> None:
    lf_sha = "a" * 64
    items = ola._collect_lock_items({"locked_files": ["a.py"], "files": {"b.py": lf_sha}})
    assert items == [("a.py", None), ("b.py", lf_sha)]

    assert ola._check_combined_lock_sha({}, {}, {}, False) is None
    assert (
        ola._check_combined_lock_sha(
            {"combined_sha256": "bad"}, {"a": lf_sha}, {"a": lf_sha}, False
        )
        is not None
    )
    comb_ok = _sha256_bytes(json.dumps({"a.py": lf_sha}, sort_keys=True).encode("utf-8"))
    assert (
        ola._check_combined_lock_sha(
            {"combined_sha256": comb_ok}, {"a.py": lf_sha, "b.py": lf_sha}, {"a.py": lf_sha}, False
        )
        is not None
    )
    assert (
        ola._check_combined_lock_sha(
            {"combined_sha256": "f" * 64}, {"a.py": lf_sha}, {"a.py": lf_sha}, False
        )
        is not None
    )
    assert (
        ola._check_combined_lock_sha(
            {"combined_sha256": comb_ok}, {"a.py": lf_sha}, {"a.py": lf_sha}, False
        )
        is None
    )


def test_oracle_lock_target_resolution_and_full_hub(tmp_path: Path) -> None:
    ws = tmp_path / "hub_ws"
    (ws / "tests").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    assert ola._match_mirror_lock_target(ws, "C:/other/mirror/tests") == (ws / "tests").resolve()
    assert ola._match_mirror_lock_target(ws, "C:/other/unknown_dir") is None
    assert (
        ola._resolve_lock_target_for_ws("oracle_lock.json", ws, str(ws / "tests"))
        == (ws / "tests").resolve()
    )
    assert (
        ola._resolve_lock_target_for_ws("oracle_lock.json", ws, "C:/remote/tests")
        == (ws / "tests").resolve()
    )
    assert (
        ola._resolve_lock_target_for_ws("governance_lock.json", ws, None)
        == (ws / "scripts").resolve()
    )

    bad_lk = ws / "nk_tracking" / "bad_target.json"
    bad_lk.parent.mkdir(parents=True, exist_ok=True)
    bad_lk.write_text("{corrupt", encoding="utf-8")
    assert ola._read_lock_target_field(bad_lk) is None
    assert (
        ola._read_lock_target_field(_write_json(ws / "nk_tracking" / "list_lk.json", [1, 2]))
        is None
    )

    (ws / ".agents" / "skills").mkdir(parents=True)
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "scripts" / "tensor_rsi.py").write_text("X = 1\n", encoding="utf-8")
    assert ola._is_full_hub_for_locks(ws) is True

    extra = ola._check_mandatory_extra_hub_locks(ws)
    assert extra[0]["current_value"] == "MISSING"
    _write_json(
        ws / "nk_tracking" / "governance_lock.json",
        {"target": "scripts", "files": {"x.py": "0" * 64}},
    )
    assert any(
        a.get("field") == "governance_lock.json" for a in ola._check_mandatory_extra_hub_locks(ws)
    )


def test_verify_oracle_lock_coherence_end_to_end(tmp_path: Path) -> None:
    ws = tmp_path / "coh_ws"
    bl = _make_v5_baseline(ws)
    (ws / "tests").mkdir(parents=True)
    (ws / ".agents").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text("# agents\n", encoding="utf-8")

    assert ola._verify_oracle_lock_coherence(str(bl))[0]["current_value"] == "MISSING"
    assert ola._verify_oracle_lock_coherence(str(bl), require_lock=False) == []

    lk = ws / "nk_tracking" / "oracle_lock.json"
    _write_json(lk, [1, 2, 3])
    assert ola._verify_oracle_lock_coherence(str(bl))[0]["current_value"] == "INVALID_ROOT"
    _write_json(lk, {"files": {}})
    assert ola._verify_oracle_lock_coherence(str(bl))[0]["current_value"] == "EMPTY"
    lk.write_text("{broken json", encoding="utf-8")
    assert ola._verify_oracle_lock_coherence(str(bl))[0]["baseline_value"] == "VALID_JSON"

    tf = ws / "tests" / "test_a.py"
    tf.write_bytes(b"def test_a():\n    assert 1 == 1\n")
    sha_a = _sha256_bytes(tf.read_bytes())
    comb = _sha256_bytes(json.dumps({"test_a.py": sha_a}, sort_keys=True).encode("utf-8"))
    _write_json(
        lk, {"target": str(ws / "tests"), "files": {"test_a.py": sha_a}, "combined_sha256": comb}
    )
    assert ola._verify_oracle_lock_coherence(str(bl)) == []

    (ws / "tests" / "test_untracked.py").write_text(
        "def test_u():\n    assert 2 == 2\n", encoding="utf-8"
    )
    assert ola._verify_oracle_lock_coherence(str(bl))[0]["baseline_value"] == "NO_UNTRACKED_FILES"

    _write_json(
        lk,
        {
            "mode": "pinned_subset",
            "target": str(ws / "tests"),
            "files": {"test_a.py": sha_a},
            "combined_sha256": comb,
        },
    )
    assert ola._verify_oracle_lock_coherence(str(bl)) == []


def test_baseline_writer_cas_mutex_and_governance_auth(tmp_path: Path) -> None:
    ws = tmp_path / "bw_ws"
    bl_path = ws / "nk_tracking" / "quality_baseline.json"
    assert bw.compute_baseline_file_sha256(bl_path) == ""

    bl_dir = tmp_path / "as_dir"
    bl_dir.mkdir()
    with pytest.raises(OSError):
        bw.compute_baseline_file_sha256(bl_dir)

    _make_v5_baseline(ws)
    sha = bw.compute_baseline_file_sha256(bl_path)
    with bw.baseline_mutex(bl_path):
        assert bw.check_baseline_cas(bl_path, None) == (True, sha, None)
        assert bw.check_baseline_cas(bl_path, sha.upper()) == (True, sha, None)
        ok_bad, sha_b, err_b = bw.check_baseline_cas(bl_path, "a" * 64)
        assert (ok_bad, sha_b) == (False, sha)
        assert err_b is not None
        assert err_b["error_code"] == bw.BASELINE_CAS_CONFLICT

    assert bw._authorize_ratchet_down_governance(False, None, None, True) is None
    assert bw._authorize_ratchet_down_governance(True, "r", None, False) is None
    assert (
        bw._authorize_ratchet_down_governance(True, "audit-reason", "", True)["status"]
        == "REJECTED"
    )
    assert (
        bw._authorize_ratchet_down_governance(
            True, "audit-reason", "v1:bad:token", True, baseline_path=str(bl_path)
        )["status"]
        == "REJECTED"
    )
    valid_tok = mint_governance_token("ratchet down test audit", repo_root=ws)
    assert (
        bw._authorize_ratchet_down_governance(
            True,
            "ratchet down test audit",
            valid_tok,
            True,
            consume_nonce=False,
            baseline_path=str(bl_path),
        )
        is None
    )


def test_baseline_writer_threshold_sync_and_versions() -> None:
    ent_br: Dict[str, Any] = {"value": 80.0, "threshold_min": 80.0}
    bw._sync_recalibrated_threshold_min(ent_br, "true_branch_coverage_pct", True, 85.0, 75.0)
    bw._sync_recalibrated_threshold_min(ent_br, "unit_tests_total", 78.0, 85.0, 75.0)
    assert ent_br["threshold_min"] == 80.0
    bw._sync_recalibrated_threshold_min(ent_br, "true_branch_coverage_pct", 78.0, 85.0, 75.0)
    assert ent_br["threshold_min"] == 77.0
    bw._sync_recalibrated_threshold_min(ent_br, "combined_coverage_pct", 80.0, 85.0, 75.0)
    assert ent_br["threshold_min"] == 85.0

    ent_up: Dict[str, Any] = {"value": 80, "threshold_min": 80}
    bw._ratchet_up_threshold_min(ent_up, "failed_tests", 95)
    bw._ratchet_up_threshold_min(ent_up, "unit_tests_total", float("nan"))
    bw._ratchet_up_threshold_min(ent_up, "unit_tests_total", 95)
    bw._ratchet_up_threshold_min(ent_up, "unit_tests_total", 90)
    assert ent_up["threshold_min"] == 95

    assert (bw._target_v4_duration_ceil("4.1"), bw._target_v4_duration_ceil("4.2")) == (25.0, 60.0)
    assert bw._clamp_v4_duration_max(0.0, schema_version="4.2") == 60.0
    assert bw._clamp_v4_duration_max(25.0, schema_version="4.2") == 60.0
    assert bw._clamp_v4_duration_max(40.0, schema_version="4.2") == 40.0
    assert bw._read_finite_threshold_max({"threshold_max": float("inf")}) == 0.0

    ent_cov_d: Dict[str, Any] = {"threshold_max": 30.0}
    bw._sync_duration_threshold_max(ent_cov_d, "pytest_coverage_duration_s")
    assert ent_cov_d["threshold_max"] == 60.0
    ent_dur: Dict[str, Any] = {"threshold_max": 15.0}
    bw._sync_duration_threshold_max(
        ent_dur, "pytest_duration_s", schema_v4_lean=True, schema_version="4.2"
    )
    assert ent_dur["threshold_max"] == 15.0
    bw._sync_duration_threshold_max(ent_dur, "pytest_duration_s", schema_v4_lean=False)
    assert ent_dur["threshold_max"] == 25.0

    vers = [bw._resolve_write_schema_version(v) for v in ((5, 0), (4, 3), (4, 2), (4, 1), (3, 0))]
    assert vers == ["5.0", "4.3", "4.2", "4.1", 3]


def test_cli_helpers_parser_params_and_fe_recal(tmp_path: Path) -> None:
    parser = ch._build_cli_parser()
    assert ch._effective_with_coverage(parser.parse_args(["check", "--live"]), "check") is True
    assert (
        ch._effective_with_coverage(
            parser.parse_args(["check", "--live", "--no-coverage"]), "check"
        )
        is False
    )
    assert (
        ch._effective_with_coverage(parser.parse_args(["update", "--with-coverage"]), "update")
        is True
    )
    assert ch._should_measure_base_duration("check") is False

    def _sample_fn(ws: Any, with_coverage: bool = False, from_dast_report: Any = None) -> dict:
        return {"ws": ws, "cov": with_coverage, "dast": from_dast_report}

    pnames, has_var = ch._accepted_measure_params(_sample_fn)
    kw: Dict[str, Any] = {}
    ch._attach_path_measure_kwargs(
        kw, pnames, has_var, [("from_dast_report", "d.json"), ("cov_json", "c.json")]
    )
    assert kw == {"from_dast_report": Path("d.json")}

    rec_calls: list[tuple[Any, ...]] = []
    ch._invoke_recalibrate_fn(
        lambda b_path, tgt, **kwargs: (
            rec_calls.append((b_path, tgt, kwargs)) or {"verdict": "PASS"}
        ),
        "bl.json",
        100,
        True,
        {"pytest_duration_s": 5.0, "true_branch_coverage_pct": 85.0},
        reason="why",
        governance_token="tok",
    )
    assert rec_calls[0][2]["reason"] == "why"
    assert rec_calls[0][2]["true_branch_coverage_pct"] == 85.0
    assert (
        ch._should_include_staging(parser.parse_args(["check", "--overlay-staging"]), "check")
        is True
    )
    assert ch._resolve_gov_token(parser.parse_args(["check", "--governance-token", " t1 "])) == "t1"
    assert ch._safe_load_baseline_opt(str(tmp_path / "missing.json")) is None


def test_cli_helpers_signed_cov_report_and_validators(tmp_path: Path) -> None:
    parser = ch._build_cli_parser()
    fe_ws = tmp_path / "fe_only_ws"
    _write_json(fe_ws / "package.json", {"name": "fe"})
    fe_bl = _write_json(fe_ws / "nk_tracking" / "quality_baseline.json", {"template": "node-ts"})
    assert (
        ch._is_fe_only_zero_py_live(
            str(fe_bl),
            {"unit_tests_total": 0, "failed_tests": 0, "tests_skipped": 0},
            {"template": "node-ts"},
        )
        is True
    )
    assert ch._live_recal_failed({"failed_tests": 0}, False, fe_only_zero_py=True) is False
    assert ch._live_recal_failed({"failed_tests": 1, "pass_rate_pct": 50.0}, False) is True
    assert ch._live_recal_failed({"failed_tests": 0, "pass_rate_pct": 100.0}, True) is True
    assert (
        ch._live_recal_failed(
            {"failed_tests": 0, "pass_rate_pct": 100.0, "true_branch_coverage_pct": 80.0}, True
        )
        is False
    )

    with pytest.raises(ValueError):
        ch._validate_safe_out_report_path("../escape.json", lambda _p: False)
    with pytest.raises(ValueError):
        ch._validate_safe_out_report_path("rep.json", lambda _p: True)

    ws = tmp_path / "cov_rep_ws"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    bl = _make_v5_baseline(ws)
    out_rep = ws / "cov_out.json"
    ns_rep = parser.parse_args(
        ["check", "--live", "--with-coverage", "--overlay-staging", "--out-report", str(out_rep)]
    )
    res_out = ch._maybe_emit_signed_cov_report(
        True,
        ns_rep,
        str(bl),
        {
            "true_branch_coverage_pct": 88.0,
            "statement_coverage_pct": 92.0,
            "unit_tests_total": 10,
            "unit_tests_passed": 10,
            "failed_tests": 0,
        },
        {"verdict": "PASS"},
        with_coverage=True,
    )
    assert out_rep.is_file()
    assert res_out["coverage_report_file"] == str(out_rep.resolve())

    ns_bad = parser.parse_args(
        ["check", "--live", "--with-coverage", "--out-report", "../bad.json"]
    )
    err_out = ch._maybe_emit_signed_cov_report(
        True,
        ns_bad,
        str(bl),
        {"true_branch_coverage_pct": 88.0},
        {"verdict": "PASS"},
        with_coverage=True,
    )
    assert err_out["status"] == "ERROR"
    assert ch._resolve_cli_baseline_path(parser.parse_args(["check", "--file", str(bl)])) == str(bl)


def test_qbm_cli_main_error_and_success_paths(tmp_path: Path) -> None:
    ws = tmp_path / "cli_ws"
    bl = _make_v5_baseline(ws)
    ok_metrics = json.dumps(
        {
            "unit_tests_total": 120,
            "unit_tests_passed": 120,
            "unit_tests_pass_pct": 100.0,
            "pass_rate_pct": 100.0,
            "failed_tests": 0,
            "tests_skipped": 0,
            "sast_critical_violations": 0,
        }
    )
    assert call_script_main_captured(qbm_cli, ["bogus_action"])[0] == 1
    assert call_script_main_captured(qbm_cli, ["update", "--check-only", "--file", str(bl)])[0] == 1
    assert (
        call_script_main_captured(
            qbm_cli,
            ["check", "--duration-ceiling-s", "0", "--file", str(bl), "--metrics", ok_metrics],
        )[0]
        == 1
    )
    assert (
        call_script_main_captured(
            qbm_cli,
            ["update", "--duration-ceiling-s", "10", "--file", str(bl), "--metrics", ok_metrics],
        )[0]
        == 1
    )
    assert (
        call_script_main_captured(
            qbm_cli, ["check", "--allow-ratchet-down", "--file", str(bl), "--metrics", ok_metrics]
        )[0]
        == 1
    )
    assert (
        call_script_main_captured(qbm_cli, ["check", "--file", str(bl), "--metrics", "{bad"])[0]
        == 1
    )
    assert call_script_main_captured(qbm_cli, ["check", "--file", str(bl)])[0] == 1

    rc_chk, out_chk, _ = call_script_main_captured(
        qbm_cli, ["check", "--file", str(bl), "--duration-ceiling-s", "30", "--metrics", ok_metrics]
    )
    assert (rc_chk, json.loads(out_chk)["verdict"]) == (0, "PASS")

    rc_upd, out_upd, _ = call_script_main_captured(
        qbm_cli, ["update", "--file", str(bl), "--metrics", ok_metrics]
    )
    assert (rc_upd, json.loads(out_upd)["status"]) == (0, "UPDATED")


def test_ratchet_core_profile_bounds_and_pkg_helpers(tmp_path: Path) -> None:
    ws = tmp_path / "rc_ws"
    bl = _make_v5_baseline(ws)
    ok_dict = {
        "unit_tests_total": 120,
        "unit_tests_passed": 120,
        "unit_tests_pass_pct": 100.0,
        "pass_rate_pct": 100.0,
        "failed_tests": 0,
        "tests_skipped": 0,
        "sast_critical_violations": 0,
    }
    ns_live = ch._build_cli_parser().parse_args(["check", "--live", "--with-coverage"])
    assert (
        qbm_cli._execute_qbm_check_or_update(
            ns_live, "check", str(bl), {"unit_tests_total": 10}, True, True
        )["verdict"]
        == "FAIL"
    )
    assert (
        rc.check_baseline_compliance(
            str(bl), {"unit_tests_total": 10}, duration_ceiling_s=math.nan
        )["status"]
        == "REJECTED"
    )
    assert (
        rc.check_baseline_compliance(str(bl), {"unit_tests_total": float("inf")})["status"]
        == "ERROR"
    )

    corrupt_bl = ws / "nk_tracking" / "corrupt_bl.json"
    corrupt_bl.write_text("{bad", encoding="utf-8")
    assert (
        rc.check_baseline_compliance(str(corrupt_bl), {"unit_tests_total": 10})["status"] == "ERROR"
    )
    assert (
        rc.update_baseline_metrics(str(corrupt_bl), {"unit_tests_total": 0})["status"] == "REJECTED"
    )
    assert (
        rc.check_baseline_compliance(
            str(ws / "nk_tracking" / "absent.json"), {"unit_tests_total": 10}
        )["status"]
        == "MISSING"
    )

    bad_m = _write_json(ws / "nk_tracking" / "bad_m.json", {"schema_version": "5.0", "metrics": []})
    assert rc.check_baseline_compliance(str(bad_m), {"unit_tests_total": 10})["status"] == "ERROR"
    assert (
        rc.update_baseline_metrics(str(bl), ok_dict, expected_baseline_sha256="0" * 64)[
            "error_code"
        ]
        == bw.BASELINE_CAS_CONFLICT
    )
    assert rc.recalibrate_baseline(str(bl), target_golden_tests=0)["status"] == "REJECTED"

    ext_ws = tmp_path / "ext_node"
    _write_json(ext_ws / "package.json", {"name": "fe-app"})
    (ext_ws / "src").mkdir(parents=True)
    assert (
        pb.is_fe_only_external_app(None, str(ext_ws / "nk_tracking" / "quality_baseline.json"))
        is True
    )
    with pytest.raises(ValueError):
        pb.resolve_project_profile(explicit_profile="unknown_prof")
    with pytest.raises(AttributeError):
        getattr(qbm_pkg, "nonexistent_qbm_symbol_xyz")
    with pytest.raises(ValueError):
        qbm_pkg.load_baseline(str(_write_json(tmp_path / "list_bl.json", [1, 2])))
    with pytest.raises(ValueError):
        qbm_pkg._reject_nonfinite_json_constant("NaN")
