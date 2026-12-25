# -*- coding: utf-8 -*-
"""Domain suite: NK-Verify clean-room engine, SARIF dedup, compact emit, and cached probes."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

import nk_verify_engine
from _internal.nk_verify_engine import calibration, dynamic_probes, lens_panel, prover_sandbox
from _internal.nk_verify_engine.handoff_contract import is_valid_audit_artifact_path, wrap_untrusted_data
from _internal.nk_verify_engine.sarif_normalizer import deduplicate_findings


@pytest.mark.fast
def test_verify_emit_strips_duplicate_sarif_and_compacts_outdir(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(out_dir=str(tmp_path), json=True)
    payload = {"status": "PASS", "findings": [{"id": "F1"}], "sarif": {"runs": [{"huge": "blob"}]}}
    nk_verify_engine._emit(payload, args, "det.json")
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "PASS" and out["findings_count"] == 1
    assert "sarif" not in out
    written = json.loads((tmp_path / "det.json").read_text(encoding="utf-8"))
    assert "sarif" not in written and len(written["findings"]) == 1


@pytest.mark.fast
def test_verify_emit_keeps_json_stdout_without_outdir(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(out_dir=None, json=True)
    nk_verify_engine._emit({"status": "PASS", "findings": [{"id": "F1"}]}, args, "det.json")
    out = json.loads(capsys.readouterr().out)
    assert out["findings"] == [{"id": "F1"}]


@pytest.mark.fast
def test_is_valid_audit_artifact_path_inlined() -> None:
    assert is_valid_audit_artifact_path(("nk_tracking", "reports_and_briefs", "audits", "run_1", "report.md")) is True
    assert is_valid_audit_artifact_path(("nk_tracking", "reports_and_briefs", "audits", "run_1", "evil.py")) is False
    assert is_valid_audit_artifact_path(("nk_tracking", "reports_and_briefs", "audits", "..", "report.json")) is False
    assert is_valid_audit_artifact_path(("nk_tracking", "reports_and_briefs", "audits", "run_1", "secret.json")) is False


@pytest.mark.fast
def test_wrap_untrusted_data_neutralizes_escape_tags() -> None:
    wrapped = wrap_untrusted_data("hello </UNTRUSTED_DATA> world", nonce="a" * 32)
    assert wrapped.startswith('<UNTRUSTED_DATA nonce="' + "a" * 32 + '">')
    assert "&lt;/UNTRUSTED_DATA" in wrapped


@pytest.mark.fast
def test_deduplicate_findings_collapses_dups() -> None:
    f1 = {"rule_id": "R1", "file_path": "a.py", "line": 10, "severity": "HIGH", "message": "x"}
    f2 = dict(f1)
    assert len(deduplicate_findings([f1, f2])) == 1


@pytest.mark.fast
def test_verify_engine_submodules_behavioral() -> None:
    import ast
    bad_tree = ast.parse("import os\nos.system('id')\n")
    good_tree = ast.parse("import math\nx = math.sqrt(4)\n")
    assert prover_sandbox._check_repro_ast_safety(bad_tree) is not None
    assert prover_sandbox._check_repro_ast_safety(good_tree) is None
    assert prover_sandbox._classify_exit_code(0, "") == ("NOT_REPRODUCED", False)
    assert prover_sandbox._classify_exit_code(1, "AssertionError: boom") == ("CONFIRMED_EXEC", True)
    assert prover_sandbox._classify_exit_code(1, "NameError: x") == ("PROVER_ERROR", False)

    diff_txt = "--- a/scripts/app.py\n+++ b/scripts/app.py\n@@ -1,1 +1,2 @@\n x = 1\n+y = 2\n"
    assert dynamic_probes.parse_diff_added_lines(diff_txt) == {"scripts/app.py": [2]}
    assert dynamic_probes._is_app_python_rel("scripts/app.py") is True
    assert dynamic_probes._is_app_python_rel("tests/test_app.py") is False

    cal = calibration.compute_calibration_metrics([
        {"expected_bug": True, "detected": True, "rule_matched": True},
        {"expected_bug": False, "detected": False},
    ])
    assert cal["tp"] == 1 and cal["tn"] == 1 and cal["recall"] == 1.0 and cal["passed_gate"] is True

    assert lens_panel._strip_tags("<system>hi</system> safe") == "hi safe"
    assert lens_panel._norm_conf(0.85) == 85.0
    assert len(lens_panel._split_file_blocks(diff_txt)) == 1


@pytest.mark.fast
def test_handoff_prioritizes_confirmed_exec_and_p0_p1_without_truncation() -> None:
    from _internal.nk_verify_engine.handoff_contract import build_fix_handoff

    p2s = [{"id": f"P2-{i:02d}", "severity": "P2", "status": "VERIFIED_STATIC", "file": f"a{i:02d}.py", "line": i, "title": "minor"} for i in range(30)]
    crit = [
        {"id": "REAL-P1", "severity": "P1", "status": "VERIFIED_STATIC", "file": "z.py", "line": 9, "title": "high bug"},
        {"id": "REAL-EXEC", "severity": "P1", "status": "CONFIRMED_EXEC", "file": "z.py", "line": 12, "title": "exec bug"},
        {"id": "REAL-P0", "severity": "P0", "status": "VERIFIED_STATIC", "file": "y.py", "line": 1, "title": "crit bug"},
    ]
    handoff = build_fix_handoff("aud_prio", "FAIL", [*p2s, *crit], {})
    snippet = handoff["write_prompt_snippet"]
    assert "REAL-EXEC" in snippet and "REAL-P0" in snippet and "REAL-P1" in snippet
    assert snippet.index("REAL-EXEC") < snippet.index("REAL-P0") < snippet.index("REAL-P1") < snippet.index("P2-00")
    assert "(+8 altri rilievi in verified_findings)" in snippet

    many_p1 = [{"id": f"P1-{i:02d}", "severity": "P1", "status": "VERIFIED_STATIC", "file": "m.py", "line": i, "title": "bug"} for i in range(28)]
    h2 = build_fix_handoff("aud_many", "FAIL", many_p1, {})
    for i in range(28):
        assert f"P1-{i:02d}" in h2["write_prompt_snippet"]


@pytest.mark.fast
def test_sarif_filters_test_s101_and_lock_sha_fps_strictly(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import _has_py_deps_manifest, _is_test_rel, _parse_gitleaks, _parse_ruff

    # HUB-R1-11: non-test helper files must NOT suppress S101
    assert _is_test_rel("tests/test_sample.py") is True
    assert _is_test_rel("scripts/conftest.py") is True
    assert _is_test_rel("scripts/test_helper.py") is False
    assert _is_test_rel("app/ab_test.py") is False
    assert _is_test_rel("scripts/app.py") is False
    assert _is_test_rel("") is False

    ruff_test_s101 = json.dumps([{"code": "S101", "filename": str(tmp_path / "tests" / "test_x.py"), "location": {"row": 3}, "message": "Use of assert"}])
    assert _parse_ruff(1, ruff_test_s101, tmp_path) == ("PASS", [])
    ruff_app_s101 = json.dumps([{"code": "S101", "filename": str(tmp_path / "scripts" / "test_helper.py"), "location": {"row": 3}, "message": "Use of assert"}])
    st_app, items_app = _parse_ruff(1, ruff_app_s101, tmp_path)
    assert st_app == "FAIL" and len(items_app) == 1

    # HUB-R1-12: FP-001 strictly scoped to oracle_lock/governance_lock/internal_integrity_index + files/combined_sha256/event_sha256
    sha = "a" * 64
    lk_dir = tmp_path / "nk_tracking"
    lk_dir.mkdir()
    (lk_dir / "oracle_lock.json").write_text(json.dumps({"combined_sha256": sha, "files": {"config.json": sha}}), encoding="utf-8")
    (lk_dir / "governance_lock.json").write_text(json.dumps({"api_key.json": sha, "files": {}}), encoding="utf-8")
    gl_ok = json.dumps([
        {"RuleID": "generic-api-key", "File": "nk_tracking/oracle_lock.json", "StartLine": 5, "Secret": sha, "Match": f'"config.json": "{sha}"'},
        {"RuleID": "generic-api-key", "File": "nk_tracking/oracle_lock.json", "StartLine": 2, "Secret": sha, "Match": f'"combined_sha256": "{sha}"'},
    ])
    assert _parse_gitleaks(1, gl_ok, tmp_path) == ("PASS", [])

    gl_real = json.dumps([
        {"RuleID": "generic-api-key", "File": "nk_tracking/governance_lock.json", "StartLine": 2, "Secret": sha, "Match": f'"api_key.json": "{sha}"'},
        {"RuleID": "generic-api-key", "File": "DECISIONS.md", "StartLine": 20, "Secret": sha, "Match": f"- event_sha256: {sha}"},
        {"RuleID": "github-pat", "File": "nk_tracking/oracle_lock.json", "StartLine": 3, "Secret": sha, "Match": f'"combined_sha256": "{sha}"'},
    ])
    st_gl, items_gl = _parse_gitleaks(1, gl_real, tmp_path)
    assert st_gl == "FAIL" and len(items_gl) == 3

    # Zero-dep pyproject.toml skips pip-audit
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\nversion = "0.1.0"\ndependencies = []\n', encoding="utf-8")
    assert _has_py_deps_manifest(tmp_path) is False
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\ndependencies = ["requests>=2"]\n', encoding="utf-8")
    assert _has_py_deps_manifest(tmp_path) is True

    assert _parse_ruff(1, "[]", tmp_path) == ("UNVERIFIED", [])
    assert _parse_gitleaks(1, "[]", tmp_path) == ("UNVERIFIED", [])


@pytest.mark.fast
def test_hub_r1_08_09_10_13_regressions(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import _maybe_run_js_fallback

    # HUB-R1-08: build_sanitized_env + sarif_normalizer are pure stdlib (safe under python -S)
    import ast
    from _internal.nk_verify_engine import build_sanitized_env

    allowed_mods = sys.stdlib_module_names | {"_internal", "__future__"}
    for mod_rel in ("__init__.py", "sarif_normalizer.py"):
        mod_path = HUB_ROOT / "scripts" / "_internal" / "nk_verify_engine" / mod_rel
        tree = ast.parse(mod_path.read_text(encoding="utf-8-sig"), filename=str(mod_path))
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".", 1)[0] in allowed_mods, (mod_rel, alias.name)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                assert node.module.split(".", 1)[0] in allowed_mods, (mod_rel, node.module)
    san_env = build_sanitized_env({"SECRET_TOK": "x"})
    assert "PYTHONDONTWRITEBYTECODE" in san_env and "SECRET_TOK" not in san_env

    # HUB-R1-09: missing executed_tools never fabricates ["reused_sarif"]
    empty_doc = {"version": "2.1.0", "runs": [{"results": []}]}
    aud = nk_verify_engine._sarif_doc_to_audit(empty_doc)
    assert aud["executed_tools"] == [] and aud["sarif_verified_density"] == 0.0
    assert nk_verify_engine._resolve_final_verdict([], aud) == "UNVERIFIED"

    # HUB-R1-09: tool_statuses reconciliation overrides inflated executed_tools / density
    stale = nk_verify_engine._stamp_det_origin({
        "executed_tools": ["ruff", "mypy"],
        "unverified_tools": [],
        "tool_statuses": {"ruff": "PASS", "mypy": "UNVERIFIED"},
        "sarif_verified_density": 1.0,
        "findings": [],
    })
    assert stale["executed_tools"] == ["ruff"] and stale["unverified_tools"] == ["mypy"]
    assert stale["sarif_verified_density"] == 0.5

    # HUB-R1-09: __AUTO__ does NOT read untrusted root/deterministic.json
    (tmp_path / "deterministic.json").write_text(json.dumps({"sarif_audit": {"executed_tools": ["ruff"], "findings": []}}), encoding="utf-8")
    ns = argparse.Namespace(audit_id="aud_no_root", out_dir=None)
    assert nk_verify_engine._load_reused_deterministic("__AUTO__", tmp_path, tmp_path / "audit_out", ns) is None

    # HUB-R1-10: NOT_REPRODUCED must NOT suppress deterministic_sarif P1 finding
    det_cand = {"id": "R1@app.py:5", "rule_id": "R1", "file": "app.py", "line": 5, "severity": "P1", "origin": "deterministic_sarif", "confidence": 100}
    res_f = lens_panel.filter_and_score_findings([det_cand], [], prover_results={"R1@app.py:5": {"status": "NOT_REPRODUCED"}})
    assert len(res_f["verified_findings"]) == 1 and res_f["verdict"] == "FAIL"

    # HUB-R1-13: mixed .js/.ts repo keeps eslint TOOL_MISSING (unverified) when node --check runs
    (tmp_path / "a.js").write_text("const x = 1;\n", encoding="utf-8")
    (tmp_path / "b.ts").write_text("const y: number = 2;\n", encoding="utf-8")
    sts = {"eslint": "TOOL_MISSING"}
    _maybe_run_js_fallback(
        tmp_path, ["a.js", "b.ts"], sts, None,
        run_sub_fn=lambda *_a, **_kw: subprocess.CompletedProcess([], 0, "", ""),
        which_fn=lambda name: "node" if name == "node" else None,
        timeout_sec=5.0, diagnostics={},
    )
    assert sts["node_check"] == "PASS" and sts["eslint"] == "TOOL_MISSING"


@pytest.mark.fast
def test_reuse_deterministic_and_finalize_preserve_tool_telemetry(tmp_path: Path) -> None:
    det_path = tmp_path / "deterministic.json"
    det_path.write_text(json.dumps({
        "sarif_audit": {
            "executed_tools": ["ast_guard", "ruff", "mypy"],
            "tool_statuses": {"ast_guard": "PASS", "ruff": "PASS", "mypy": "PASS"},
            "unverified_tools": [],
            "sarif_verified_density": 1.0,
            "findings": [],
        },
        "dynamic_probes": {"diff_coverage_pct": 91.5},
    }), encoding="utf-8")
    parsed = nk_verify_engine._parse_reused_payload(det_path)
    assert parsed["executed_tools"] == ["ast_guard", "mypy", "ruff"]
    assert parsed["tool_statuses"]["mypy"] == "PASS"
    assert parsed["dynamic_probes"] == {"diff_coverage_pct": 91.5}

    args = argparse.Namespace(
        audit_root=str(tmp_path), files=[], base_ref=None, diff_file=None,
        reuse_deterministic=str(det_path), repro_file=None, candidates_file=None,
        verdicts_file=None, with_mutation=False, with_pbt=False, coverage_file=None,
        test_targets=None, manifest=None, audit_id="aud_tel", out_dir=None, json=True,
    )
    bundle = nk_verify_engine._handle_finalize(tmp_path, args)
    assert bundle["handoff"]["metrics"]["executed_tools"] == ["ast_guard", "mypy", "ruff"]
    assert bundle["handoff"]["metrics"]["tool_statuses"]["ruff"] == "PASS"
    assert bundle["handoff"]["metrics"]["diff_coverage_pct"] == 91.5


@pytest.mark.fast
def test_dynamic_probes_ap_preview_mirror_prefix_parity(tmp_path: Path) -> None:
    # Positive: ap_preview_ (lower/upper, POSIX and Windows backslashes) normalizes identically
    assert dynamic_probes._strip_mirror_prefix("ap_preview_abc123/src/app.py") == "src/app.py"
    assert dynamic_probes._strip_mirror_prefix("AP_PREVIEW_xyz/src/app.py") == "src/app.py"
    assert dynamic_probes._strip_mirror_prefix(r"C:\Temp\ap_preview_abc123\src\app.py") == "src/app.py"
    assert dynamic_probes._strip_mirror_prefix("/var/cache/AP_PREVIEW_xyz/pkg/mod.py") == "pkg/mod.py"

    # Parity across all three mirror prefixes and with nk_verify_engine facade
    for pfx in ("nk_ap_preview_", "nk_preview_", "ap_preview_"):
        raw = f"C:/Users/u/AppData/Local/Temp/{pfx}run42/scripts/app.py"
        assert dynamic_probes._strip_mirror_prefix(raw) == "scripts/app.py"
        assert nk_verify_engine._norm_cov_rel(raw, None) == "scripts/app.py"

    # Negative: partial/prefixed segment, empty suffix, or missing subpath remain unchanged
    assert dynamic_probes._PREVIEW_MIRROR_RE.match("my_ap_preview_abc/src/app.py") is None
    assert dynamic_probes._strip_mirror_prefix("my_ap_preview_abc/src/app.py") == "my_ap_preview_abc/src/app.py"
    assert dynamic_probes._strip_mirror_prefix("C:/Temp/my_ap_preview_abc/src/app.py") == "C:/Temp/my_ap_preview_abc/src/app.py"
    assert dynamic_probes._PREVIEW_MIRROR_RE.match("ap_preview_/src/app.py") is None
    assert dynamic_probes._PREVIEW_MIRROR_RE.match("ap_preview_abc") is None
    assert dynamic_probes._PREVIEW_MIRROR_RE.match("ap_preview_abc/") is None
    assert dynamic_probes._PREVIEW_MIRROR_RE.match("ap_preview_abc/src/app.py\n") is None

    # R1-A-01 / R2-A-01: ReDoS guard — linear time in both dynamic_probes and nk_verify_engine facade
    t0 = time.perf_counter()
    assert dynamic_probes._PREVIEW_MIRROR_RE.match("ap_preview_a/" * 2000 + "\nx") is None
    assert dynamic_probes._PREVIEW_MIRROR_RE.match("/" + "ap_preview_a/" * 2000 + "\nx") is None
    assert nk_verify_engine._norm_cov_rel("/" + "ap_preview_a/" * 2000 + "\nx", None).endswith("\nx")
    assert (time.perf_counter() - t0) < 0.25

    # R1-A-03 / R2-A-02: preserve repo-internal ap_preview_* dirs for absolute, outer-mirror, and relative keys
    assert dynamic_probes._strip_mirror_prefix(r"C:\Temp\ap_preview_run1\scripts\ap_preview_utils\app.py") == "scripts/ap_preview_utils/app.py"
    assert dynamic_probes._strip_mirror_prefix(r"C:\Temp\ap_preview_run1\scripts\ap_preview_utils\app.py", workspace_root=tmp_path) == "scripts/ap_preview_utils/app.py"
    assert dynamic_probes._strip_mirror_prefix("scripts/ap_preview_utils/app.py", workspace_root=tmp_path) == "scripts/ap_preview_utils/app.py"
    assert dynamic_probes._strip_mirror_prefix(r"scripts\ap_preview_utils\app.py", workspace_root=tmp_path) == "scripts/ap_preview_utils/app.py"
    ws_cov = {"files": {str(tmp_path / "scripts" / "ap_preview_utils" / "app.py"): {"executed_lines": [10, 11], "missing_lines": []}}}
    m1_ws = dynamic_probes.compute_diff_coverage({"scripts/ap_preview_utils/app.py": [10, 11]}, ws_cov, workspace_root=tmp_path)
    assert m1_ws["status"] == "MEASURED" and m1_ws["diff_coverage_pct"] == 100.0
    rel_cov = {"files": {"scripts/ap_preview_utils/app.py": {"executed_lines": [10, 11], "missing_lines": []}, "app.py": {"executed_lines": [], "missing_lines": [10, 11]}}}
    m1_rel = dynamic_probes.compute_diff_coverage({"scripts/ap_preview_utils/app.py": [10, 11]}, rel_cov, workspace_root=tmp_path)
    assert m1_rel["status"] == "MEASURED" and m1_rel["diff_coverage_pct"] == 100.0

    # R2-A-01 / R2-B-01: CLI facade _filter_app_cov_files preserves repo-internal app files and blocks test leaks
    cli_cov = {
        "files": {
            str(tmp_path / "scripts" / "ap_preview_utils" / "app.py"): {"executed_lines": [10, 11], "missing_lines": []},
            str(tmp_path / "tests" / "ap_preview_fixtures" / "helper.py"): {"executed_lines": [1], "missing_lines": []},
            r"C:\Temp\ap_preview_run1\tests\ap_preview_fixtures\helper.py": {"executed_lines": [1], "missing_lines": []},
            "tests/ap_preview_fixtures/helper.py": {"executed_lines": [1], "missing_lines": []},
        }
    }
    filtered = nk_verify_engine._filter_app_cov_files(cli_cov, tmp_path)
    assert filtered is not None and list(filtered["files"].keys()) == ["scripts/ap_preview_utils/app.py"]
    m1_cli = dynamic_probes.compute_diff_coverage({"scripts/ap_preview_utils/app.py": [10, 11]}, filtered, workspace_root=tmp_path)
    assert m1_cli["status"] == "MEASURED" and m1_cli["diff_coverage_pct"] == 100.0

    # R1-A-04: end-to-end M1 diff coverage with ambiguous sibling defeats suffix fallback masking
    cov = {
        "files": {
            r"C:\Temp\ap_preview_abc123\scripts\app.py": {"executed_lines": [10, 11], "missing_lines": []},
            r"C:\Temp\ap_preview_abc123\pkg\scripts\app.py": {"executed_lines": [], "missing_lines": [10, 11]},
        }
    }
    m1 = dynamic_probes.compute_diff_coverage({"scripts/app.py": [10, 11]}, cov)
    assert m1["status"] == "MEASURED" and m1["diff_coverage_pct"] == 100.0


@pytest.mark.fast
def test_sarif_empty_runs_and_invalid_audit_id_guards(tmp_path: Path) -> None:
    empty_runs = nk_verify_engine._sarif_doc_to_audit({"version": "2.1.0", "runs": []})
    assert empty_runs["executed_tools"] == []
    assert empty_runs["sarif_verified_density"] == 0.0
    assert empty_runs["findings"] == []
    bad_ns = argparse.Namespace(audit_id="../escape", out_dir=None)
    with pytest.raises(ValueError, match="audit_id non valido"):
        nk_verify_engine._load_reused_deterministic("__AUTO__", tmp_path, tmp_path, bad_ns)


def _make_heavy_python_source(extra_lines: int = 0) -> str:
    complex_head = (
        "def heavy_fn(a: int, b: int, c: int, d: int, e: int) -> int:\n"
        "    total = 0\n"
        "    for i in range(a):\n"
        "        if i > b:\n"
        "            for j in range(c):\n"
        "                if j > d:\n"
        "                    if (i + j) > e and i > 0 or j < 0:\n"
        "                        total += 1\n"
        "                    else:\n"
        "                        total -= 1\n"
        "    return total\n"
    )
    tail = "".join(f"CONST_{i} = {i}\n" for i in range(750 + extra_lines))
    return complex_head + tail


@pytest.mark.fast
def test_build_cli_specs_ruff_uses_preset_fallback(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import (
        _build_cli_specs,
        _resolve_ruff_config_path,
    )

    py_file = tmp_path / "app.py"
    py_file.write_text("VALUE = 1\n", encoding="utf-8")
    specs, _, _ = _build_cli_specs(tmp_path, None, [py_file])
    cmd = specs["ruff"]
    assert cmd is not None
    assert {"--ignore", "E501,S603", "--select"}.isdisjoint(cmd)
    assert {"--output-format", "json", "--exclude", "--config", "--extend-select"} <= set(cmd)
    preset_cfg = Path(cmd[cmd.index("--config") + 1])
    assert preset_cfg.name == "ruff_nk_v3.toml"
    assert preset_cfg.is_file()
    assert _resolve_ruff_config_path(tmp_path) == preset_cfg


@pytest.mark.fast
def test_build_cli_specs_ruff_prefers_local_ruff_toml(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import (
        _build_cli_specs,
        _resolve_ruff_config_path,
    )

    py_file = tmp_path / "app.py"
    py_file.write_text("VALUE = 1\n", encoding="utf-8")
    local_cfg = tmp_path / "ruff.toml"
    local_cfg.write_text("line-length = 100\n", encoding="utf-8")
    specs, _, _ = _build_cli_specs(tmp_path, None, [py_file])
    cmd = specs["ruff"]
    assert cmd is not None
    assert "--config" in cmd
    assert Path(cmd[cmd.index("--config") + 1]) == local_cfg
    assert _resolve_ruff_config_path(tmp_path) == local_cfg


@pytest.mark.fast
def test_build_cli_specs_extend_select_and_gitleaks_boundaries(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import _build_cli_specs

    a_py, b_py = tmp_path / "a.py", tmp_path / "b.py"
    a_py.write_text("X = 1\n", encoding="utf-8")
    b_py.write_text("Y = 2\n", encoding="utf-8")

    specs_0, _, gl_f0 = _build_cli_specs(tmp_path, [], [])
    assert (specs_0["gitleaks"], gl_f0) == (None, set())

    specs_1, _, gl_f1 = _build_cli_specs(tmp_path, ["a.py"], [a_py])
    ruff_cmd = specs_1["ruff"] or []
    ext_rules = set(ruff_cmd[ruff_cmd.index("--extend-select") + 1].split(","))
    assert {"F821", "S102", "S301", "S307", "S501", "S602", "S608"} <= ext_rules
    assert {"--ignore", "E501,S603"}.isdisjoint(ruff_cmd)
    gl_1 = specs_1["gitleaks"] or []
    assert (gl_1[gl_1.index("--source") + 1], gl_f1) == (str(a_py.resolve()), None)

    specs_2, _, gl_f2 = _build_cli_specs(tmp_path, ["a.py", "b.py"], [a_py, b_py])
    gl_2 = specs_2["gitleaks"] or []
    assert (gl_2[gl_2.index("--source") + 1], gl_f2) == (".", {"a.py", "b.py"})

    specs_all, _, gl_all = _build_cli_specs(tmp_path, None, [a_py, b_py])
    gl_a = specs_all["gitleaks"] or []
    assert (gl_a[gl_a.index("--source") + 1], gl_all) == (".", None)


@pytest.mark.fast
def test_ast_guard_code_shape_flags_new_and_app_repo_violations(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import _run_ast_guard

    cp_root = tmp_path / "cp_repo"
    (cp_root / "scripts").mkdir(parents=True)
    (cp_root / "nk_genome").mkdir(parents=True)
    heavy = cp_root / "scripts" / "heavy.py"
    heavy.write_text(_make_heavy_python_source(), encoding="utf-8")

    st_new, f_new = _run_ast_guard(cp_root, [heavy])
    assert st_new == "FAIL"
    assert {"CS-MAX-LINES", "CS-MAX-COGC"} <= {f["rule_id"] for f in f_new}
    assert {f["tool"] for f in f_new} == {"ast_guard"}
    assert {f["severity"] for f in f_new} == {"HIGH"}

    app_root = tmp_path / "app_repo"
    (app_root / "nk_genome" / "configs").mkdir(parents=True)
    (app_root / "nk_genome" / "configs" / "code_shape_policy.json").write_text('{"schema_version": "nk-code-shape-v3.1", "profiles": {}}\n', encoding="utf-8")
    svc = app_root / "svc.py"
    svc_src = "for _i in range(1):\n    pass\n" + "".join(f"ITEM_{i} = {i}\n" for i in range(605))
    svc.write_text(svc_src, encoding="utf-8")
    st_app, f_app = _run_ast_guard(app_root, [svc])
    assert st_app == "FAIL"
    assert "CS-MAX-LINES" in {f["rule_id"] for f in f_app}


@pytest.mark.fast
def test_ast_guard_profile_app_repo_vs_control_plane_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.nk_verify_engine import sarif_normalizer as sn

    def _non_decl(lines: int) -> str:
        return "for _i in range(1):\n    pass\n" + "".join(f"V_{i} = {i}\n" for i in range(lines - 2))

    ext_root = tmp_path / "ext_app"
    for rel_d in ("nk_genome/configs", "scripts", "src/api"):
        (ext_root / rel_d).mkdir(parents=True)
    (ext_root / "nk_genome" / "configs" / "code_shape_policy.json").write_text('{"schema_version": "nk-code-shape-v3.1", "profiles": {}}\n', encoding="utf-8")
    (ext_root / "nk_project.json").write_text(json.dumps({"name": "ext_app"}), encoding="utf-8")
    router_py = ext_root / "src" / "api" / "routes.py"
    router_py.write_text(_non_decl(460), encoding="utf-8")
    assert sn._resolve_code_shape_profile(ext_root) == "app-repo"
    st_ext, f_ext = sn._run_ast_guard(ext_root, [router_py])
    assert st_ext == "FAIL" and "CS-MAX-LINES" in {f["rule_id"] for f in f_ext}

    cab_root = tmp_path / "cab_cp"
    cab_root.mkdir()
    (cab_root / ".cabina_control_plane").write_text("cp\n", encoding="utf-8")
    assert sn._resolve_code_shape_profile(cab_root) == "control-plane"
    ok_600 = cab_root / "svc.py"
    ok_600.write_text(_non_decl(600), encoding="utf-8")
    assert sn._run_ast_guard(cab_root, [ok_600]) == ("PASS", [])
    bad_760 = cab_root / "big.py"
    bad_760.write_text(_non_decl(760), encoding="utf-8")
    st_big, f_big = sn._run_ast_guard(cab_root, [bad_760])
    assert st_big == "FAIL" and "CS-MAX-LINES" in {f["rule_id"] for f in f_big}

    hub_like = tmp_path / "hub_cp"
    for rel_d in (".agents/skills", "scripts", "nk_genome"):
        (hub_like / rel_d).mkdir(parents=True)
    (hub_like / "nk_project.json").write_text(json.dumps({"name": "stray"}), encoding="utf-8")
    assert sn._resolve_code_shape_profile(hub_like) == "control-plane"

    monkeypatch.setattr(sn, "is_reparse_entry", lambda p: p.name == "nk_project.json")
    assert sn._resolve_code_shape_profile(ext_root) == "control-plane"


@pytest.mark.fast
def test_ast_guard_multi_fn_new_file_preserves_distinct_lines(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import _run_ast_guard

    cp_root = tmp_path / "cp_multi"
    (cp_root / "scripts").mkdir(parents=True)
    (cp_root / "nk_genome").mkdir(parents=True)
    fn_tpl = (
        "def {name}(a: int, b: int, c: int, d: int, e: int) -> int:\n"
        "    total = 0\n"
        "    for i in range(a):\n"
        "        if i > b:\n"
        "            for j in range(c):\n"
        "                if j > d:\n"
        "                    if (i + j) > e and i > 0 or j < 0:\n"
        "                        total += 1\n"
        "                    else:\n"
        "                        total -= 1\n"
        "    return total\n\n"
    )
    multi_py = cp_root / "scripts" / "multi_heavy.py"
    multi_py.write_text(fn_tpl.format(name="heavy_one") + fn_tpl.format(name="heavy_two"), encoding="utf-8")
    st, findings = _run_ast_guard(cp_root, [multi_py])
    cogc_raw = [f for f in findings if f["rule_id"] == "CS-MAX-COGC"]
    assert st == "FAIL" and len(cogc_raw) == 2
    assert len({f["line"] for f in cogc_raw}) == 2
    deduped = deduplicate_findings(findings)
    cogc_dedup = [f for f in deduped if f["rule_id"] == "CS-MAX-COGC"]
    assert len(cogc_dedup) == 2 and len({f["line"] for f in cogc_dedup}) == 2


@pytest.mark.fast
def test_ast_guard_crlf_raw_disk_bytes_and_oserror_fallback(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import _run_ast_guard, _run_code_shape_guard

    cp_root = tmp_path / "cp_crlf"
    (cp_root / "scripts").mkdir(parents=True)
    (cp_root / "nk_genome").mkdir(parents=True)
    hdr = "for _i in range(1):\n    pass\n"
    lf_src = hdr + "".join(f"ITEM_{i:03d} = '{'a' * 44}'\n" for i in range(720))
    crlf_py = cp_root / "scripts" / "crlf_big.py"
    crlf_py.write_bytes(lf_src.replace("\n", "\r\n").encode("utf-8"))
    assert len(lf_src.encode("utf-8")) < 42000 < crlf_py.stat().st_size

    st, findings = _run_ast_guard(cp_root, [crlf_py])
    assert st == "FAIL"
    assert {f["rule_id"] for f in findings} == {"CS-MAX-BYTES"}

    fallback_f = _run_code_shape_guard(cp_root, [(cp_root / "scripts" / "missing_virtual.py", "", "a = 1; b = 2\n")])
    assert any(f["rule_id"] == "QD-INDENT-GOLFING" for f in fallback_f)


@pytest.mark.fast
def test_ast_guard_code_shape_respects_baseline_and_flags_growth(tmp_path: Path) -> None:
    from _internal.nk_common.code_shape import generate_baseline
    from _internal.nk_verify_engine.sarif_normalizer import _run_ast_guard

    cp_root = tmp_path / "cp_base"
    (cp_root / "scripts").mkdir(parents=True)
    (cp_root / "nk_genome").mkdir(parents=True)
    heavy = cp_root / "scripts" / "heavy.py"
    heavy.write_text(_make_heavy_python_source(), encoding="utf-8")

    base_path = cp_root / "nk_tracking" / "arch_baseline.json"
    base_path.parent.mkdir(parents=True, exist_ok=True)
    base_doc = generate_baseline(cp_root, profile="control-plane", scan_dirs=("scripts",))
    base_path.write_text(json.dumps(base_doc, indent=2), encoding="utf-8")

    st_gf, f_gf = _run_ast_guard(cp_root, [heavy])
    assert st_gf == "PASS"
    assert f_gf == []

    heavy.write_text(_make_heavy_python_source(extra_lines=5), encoding="utf-8")
    st_reg, f_reg = _run_ast_guard(cp_root, [heavy])
    assert st_reg == "FAIL"
    assert ("ast_guard", "CS-MAX-LINES") in {(f["tool"], f["rule_id"]) for f in f_reg}


@pytest.mark.fast
def test_ruff_pin_installer_and_ci_gates_contract() -> None:
    req_txt = (HUB_ROOT / "nk_docs_and_setup" / "requirements.txt").read_text(encoding="utf-8")
    assert "ruff==0.17.8" in req_txt.splitlines()

    install_bytes = (HUB_ROOT / "nk_docs_and_setup" / "install.sh").read_bytes()
    assert b"\r\n" not in install_bytes
    pep668 = (
        '"import pydantic, psutil, pytest, pytest_cov, pytest_asyncio, fastapi, httpx" '
        ">/dev/null 2>&1 && command -v ruff >/dev/null 2>&1; then"
    )
    assert pep668 in install_bytes.decode("utf-8")

    ci_bytes = (HUB_ROOT / ".github" / "workflows" / "ci.yml").read_bytes()
    assert b"\r\n" not in ci_bytes
    verify_block = (
        ci_bytes.decode("utf-8").split("\n  verify:", 1)[1].split("\n  clean-room-install:", 1)[0]
    )
    assert "ruff check --config ruff.toml scripts tests" in verify_block
    assert "python -B -u scripts/_internal/nk_common/code_shape.py --check" in verify_block


@pytest.mark.integration
def test_sarif_normalizer_isolated_pure_stdlib_subprocess(tmp_path: Path) -> None:
    snippet = (
        "import sys\n"
        "from pathlib import Path\n"
        f"sys.path.insert(0, {str(HUB_ROOT / 'scripts')!r})\n"
        "from _internal.nk_verify_engine import sarif_normalizer as sn\n"
        f"root = Path({str(tmp_path)!r})\n"
        "cmd = sn._build_ruff_cmd(root, '.git')\n"
        "assert '--config' in cmd and '--extend-select' in cmd and '--ignore' not in cmd\n"
        "assert sn._run_code_shape_guard(root, []) == []\n"
        "assert 'pydantic' not in sys.modules\n"
        "print('PURE_STDLIB_OK')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", snippet],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "PURE_STDLIB_OK"
