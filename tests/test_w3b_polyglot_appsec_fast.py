# -*- coding: utf-8 -*-
"""Suite Fast Grid-G4 W3B (C-093): project_profile, appsec_engine, polyglot_adapters e dual-runner."""

from __future__ import annotations

import json
import os
import subprocess
import types
from pathlib import Path
from typing import Any, Dict, List

import pytest

from _internal.ast_guard_validator import appsec_engine, cli_helpers as agv_cli, polyglot_adapters, signature_collector as sig_col
from _internal.ast_guard_validator.quality_diff_rules import QualityDiffViolation  # noqa: F401
from _internal.dast_sandbox_runner import e2e_and_audit as dast_ea, project_profile, staging_overlay as dast_so
from tests.conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g4]


def test_c093_project_profile_autodetect_and_lockfile(tmp_path: Path) -> None:
    """Verifica autodetect puro Python/Frontend/Dual senza manifest proprietari."""
    empty_p = tmp_path / "empty"
    empty_p.mkdir()
    p0 = project_profile.detect_project_profile(empty_p)
    assert (p0["has_python"], p0["has_frontend"], p0["is_dual"], p0["lockfile_rel"]) == (False, False, False, "")

    dual = tmp_path / "dual_proj"
    (dual / "scripts").mkdir(parents=True)
    (dual / "scripts" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (dual / "e2e").mkdir()
    (dual / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}, "dependencies": {"next": "15", "react": "19"}, "devDependencies": {"vitest": "2"}}), encoding="utf-8")
    (dual / "package-lock.json").write_text('{"lockfileVersion": 3}\n', encoding="utf-8")
    (dual / "nk_project.json").write_text('{"override": true}', encoding="utf-8")
    p_dual = project_profile.detect_project_profile(dual)
    assert (p_dual["has_python"], p_dual["has_frontend"], p_dual["is_dual"]) == (True, True, True)
    assert (p_dual["package_manager"], p_dual["lockfile_rel"], p_dual["empty_e2e_dir"]) == ("npm", "package-lock.json", True)
    assert p_dual["fe_frameworks"] == ["next", "react", "vitest"]
    assert project_profile.detect_project_profile(dual)["fe_scripts"] == {"test": "vitest"}


def test_c093_fe_cache_root_and_manifest_isolation(tmp_path: Path) -> None:
    """Verifica isolamento fuori nk_hub, sha32 lockfile e manifest SHA-256 tamper fail-closed."""
    with pytest.raises(ValueError, match="nk_hub"):
        project_profile.resolve_fe_cache_root(tmp_path / "local" / "nk_hub" / "fe_cache")
    prev_env = os.environ.get("NK_FE_CACHE_DIR")
    try:
        os.environ["NK_FE_CACHE_DIR"] = str(tmp_path / "ext_fe_cache")
        resolved = project_profile.resolve_fe_cache_root()
        assert resolved == (tmp_path / "ext_fe_cache").resolve()
    finally:
        if prev_env is None:
            os.environ.pop("NK_FE_CACHE_DIR", None)
        else:
            os.environ["NK_FE_CACHE_DIR"] = prev_env
    proj = tmp_path / "fe_cache_proj"
    proj.mkdir()
    assert project_profile.compute_lockfile_sha32(proj) == ""
    (proj / "package.json").write_text('{"name":"x"}', encoding="utf-8")
    (proj / "package-lock.json").write_text('{"lockfileVersion":3}', encoding="utf-8")
    sha32 = project_profile.compute_lockfile_sha32(proj)
    assert len(sha32) == 32
    entry = tmp_path / "entry_dir"
    (entry / "node_modules" / "pkg").mkdir(parents=True)
    (entry / "node_modules" / "pkg" / "index.js").write_text("export const ok = 1;\n", encoding="utf-8")
    assert project_profile.verify_nm_manifest(entry) == (False, "manifest_missing_or_reparse")
    digest = project_profile.write_and_verify_nm_manifest(entry)
    assert (len(digest) == 64, project_profile.verify_nm_manifest(entry)) == (True, (True, "ok"))
    (entry / "node_modules" / "pkg" / "index.js").write_text("export const evil = 2;\n", encoding="utf-8")
    assert project_profile.verify_nm_manifest(entry) == (False, "manifest_mismatch")
    (entry / ".nm_manifest.sha256").write_text("bad", encoding="ascii")
    assert project_profile.verify_nm_manifest(entry) == (False, "manifest_malformed")


def test_c093_fe_cache_cold_warm_and_shadow_attach(tmp_path: Path) -> None:
    """Verifica cold npm ci --ignore-scripts, cache hit warm, fail e FrontendShadowSandbox."""
    proj = tmp_path / "fe_cold"
    (proj / "src").mkdir(parents=True)
    (proj / "package.json").write_text('{"name":"fe","scripts":{"test":"vitest"}}', encoding="utf-8")
    (proj / "package-lock.json").write_text('{"lockfileVersion":3}', encoding="utf-8")
    (proj / "src" / "a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    cache_root = tmp_path / "fe_cache_store"
    assert project_profile.populate_or_verify_fe_cache(tmp_path / "empty_no_lock", cache_root=cache_root)["reason"] == "no_lockfile"

    seen_cmds: List[List[str]] = []

    def _ok_install(cmd: List[str], *, cwd: Path, env: Dict[str, str], timeout_sec: float) -> Any:
        seen_cmds.append(list(cmd))
        assert env.get("NPM_CONFIG_IGNORE_SCRIPTS") == "true" and "--ignore-scripts" in cmd
        (cwd / "node_modules" / "vitest").mkdir(parents=True)
        (cwd / "node_modules" / "vitest" / "bin.js").write_text("console.log(1)\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    cold = project_profile.populate_or_verify_fe_cache(proj, run_sub_fn=_ok_install, cache_root=cache_root)
    warm = project_profile.populate_or_verify_fe_cache(proj, run_sub_fn=lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("should hit cache")), cache_root=cache_root)
    assert (cold["ready"], cold["cache_hit"], warm["ready"], warm["cache_hit"], len(seen_cmds)) == (True, False, True, True, 1)
    with dast_so.FrontendShadowSandbox(proj, lane_id="w3b_cache_sb", use_external_cache=True, fe_cache_root=cache_root) as sb:
        assert (sb.shadow_dir / "node_modules" / "vitest" / "bin.js").is_file()  # type: ignore[operator]
    bad_proj = tmp_path / "bad_npm_ci"
    bad_proj.mkdir()
    (bad_proj / "package-lock.json").write_text('{"lockfileVersion":3,"miss":true}', encoding="utf-8")
    fail_ci = project_profile.populate_or_verify_fe_cache(bad_proj, run_sub_fn=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 1, "", "err"), cache_root=cache_root)
    assert fail_ci == {"ready": False, "cache_hit": False, "sha32": project_profile.compute_lockfile_sha32(bad_proj), "reason": "npm_ci_failed_rc_1"}


def test_c093_appsec_engine_static_and_npm_audit(tmp_path: Path) -> None:
    """Verifica AppSec static scan (secrets, CORS, JWT, Docker) e npm audit fail-closed/offline."""
    app_ws = tmp_path / "appsec_ws"
    (app_ws / "src").mkdir(parents=True)
    secret_val = "AKIA" + "IOSFODNN7EXAMPLE"
    (app_ws / "src" / "cfg.py").write_text(f"KEY = '{secret_val}'\nallow_origins=['*']\nallow_credentials=True\njwt.decode(t, options={{'verify_signature': False}})\n# AKIA1111222233334444\n", encoding="utf-8")
    (app_ws / "Dockerfile").write_text("FROM node:20\nRUN curl https://x.test/s | sh\n", encoding="utf-8")
    (app_ws / "package.json").write_text('{"name":"app"}', encoding="utf-8")
    assert appsec_engine.scan_appsec_directory(tmp_path / "missing_dir")["executed"] is False
    assert appsec_engine.run_npm_audit_safe(tmp_path / "missing_dir")["status"] == "SKIPPED_NO_LOCKFILE"

    (app_ws / "package-lock.json").write_text('{"lockfileVersion":3}', encoding="utf-8")
    off_res = appsec_engine.run_npm_audit_safe(app_ws, run_sub_fn=lambda *_a, **_k: subprocess.CompletedProcess([], 1, "", "ENOTFOUND"), timeout_sec=99.0)
    bad_audit = appsec_engine.run_npm_audit_safe(app_ws, run_sub_fn=lambda *_a, **_k: subprocess.CompletedProcess([], 1, '{"metadata":{"vulnerabilities":{"high":1,"critical":1}}}', ""))
    ok_audit = appsec_engine.run_npm_audit_safe(app_ws, run_sub_fn=lambda cmd, *, cwd, env, timeout_sec: subprocess.CompletedProcess(cmd, 0, '{"metadata":{"vulnerabilities":{"high":0,"critical":0}}}', "") if (timeout_sec <= 15.0 and env.get("NPM_CONFIG_IGNORE_SCRIPTS") == "true") else subprocess.CompletedProcess(cmd, 1, "{}", ""))
    full_bad = appsec_engine.run_appsec_scan(app_ws, run_npm_audit=True, run_sub_fn=lambda *_a, **_k: subprocess.CompletedProcess([], 0, '{"metadata":{"vulnerabilities":{"high":0,"critical":0}}}', ""))
    rids = {f["rule_id"] for f in full_bad["findings"]}
    assert (off_res["status"], off_res["passed"], bad_audit["passed"], bad_audit["high_or_critical"], ok_audit["passed"]) == ("OFFLINE_OR_SKIPPED", True, False, 2, True)
    assert (full_bad["passed"], rids) == (False, {"APPSEC-HARDCODED-SECRET", "APPSEC-WILDCARD-CORS", "APPSEC-INSECURE-JWT", "APPSEC-DOCKER-ROOT"})


def test_c093_polyglot_adapters_and_fe_max_loc(tmp_path: Path) -> None:
    """Verifica polyglot_adapters (missing, unknown, pass/fail) e FE-MAX-LOC ratchet in cli_helpers."""
    with pytest.raises(ValueError, match="non supportato"):
        polyglot_adapters.resolve_adapter_binary("unknown_tool", tmp_path)
    (tmp_path / "node_modules" / ".bin").mkdir(parents=True)
    tsc_name = "tsc.cmd" if os.name == "nt" else "tsc"
    (tmp_path / "node_modules" / ".bin" / tsc_name).write_text("echo ok\n", encoding="utf-8")
    assert polyglot_adapters.resolve_adapter_binary("tsc", tmp_path) == str(tmp_path / "node_modules" / ".bin" / tsc_name)
    pass_r = polyglot_adapters.run_polyglot_adapter("mypy", tmp_path, run_sub_fn=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "ok", ""))
    fail_r = polyglot_adapters.run_polyglot_adapter("eslint", tmp_path, run_sub_fn=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 1, "err", ""))
    assert (pass_r["status"], fail_r["status"], fail_r["exit_code"]) == ("PASS", "FAIL", 1)

    big_fe = "\n".join(f"export const v{i} = {i};" for i in range(605)) + "\n"
    smaller_fe = "\n".join(f"export const v{i} = {i};" for i in range(602)) + "\n"
    assert [v.rule_id for v in agv_cli.scan_frontend_code(big_fe, "src/big.ts")] == ["FE-MAX-LOC"]
    assert agv_cli.scan_frontend_code(smaller_fe, "src/big.ts", pre_code=big_fe) == []


def test_c093_ast_guard_always_on_fe_and_no_scan_roots(tmp_path: Path) -> None:
    """Verifica fail-closed NO_SCAN_ROOTS e FE static check sempre attivo anche senza --quality-diff."""
    ast_mod = load_nk_script_module("ast_guard_validator")
    empty_ws = tmp_path / "empty_roots"
    empty_ws.mkdir()
    assert ast_mod._collect_direct_targets_and_files([("all", False)], empty_ws)[2].startswith("NO_SCAN_ROOTS")
    assert sig_col.resolve_overlay_scan_files([("all", False)], types.SimpleNamespace(stage_dir=None, lane_id=None), empty_ws)[5].startswith("NO_SCAN_ROOTS")

    fe_ws = tmp_path / "fe_only_ws"
    (fe_ws / "src").mkdir(parents=True)
    (fe_ws / "scripts").mkdir(parents=True)
    (fe_ws / "scripts" / "other.py").write_text("X = 1\n", encoding="utf-8")
    (fe_ws / "scripts" / "only_me.py").write_text("Y = 2\n", encoding="utf-8")
    single_f = fe_ws / "scripts" / "only_me.py"
    py_one, _, err_one = ast_mod._collect_direct_targets_and_files([(str(single_f), False)], fe_ws)
    assert (err_one is None, [p.name for p in py_one]) == (True, ["only_me.py"])
    (fe_ws / "src" / "bad.tsx").write_text("const x = eval('1');\n", encoding="utf-8")
    rc, out, _ = call_script_main_captured(ast_mod, ["--target", str(fe_ws / "src"), "--json"])
    payload = json.loads(out)
    assert (rc, payload["passed"], payload["violations"][0]["rule"]) == (1, False, "FE-DYNAMIC-EXEC")


def test_c093_dast_dual_runner_pytest_and_frontend_with_appsec(tmp_path: Path) -> None:
    """Verifica Dual-Runner pytest+frontend (C3) preservando chiave pytest + sub-report appsec."""
    ws = tmp_path / "dual_dast_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "src").mkdir(parents=True)
    (ws / "scripts" / "ok.py").write_text("def f() -> int:\n    return 1\n", encoding="utf-8")
    (ws / "tests" / "test_ok.py").write_text("def test_ok() -> None:\n    assert 1 == 1\n", encoding="utf-8")
    (ws / "src" / "app.ts").write_text("export const ok = 1;\n", encoding="utf-8")
    (ws / "package.json").write_text('{"name":"dual","scripts":{"test":"vitest"}}', encoding="utf-8")
    extra: Dict[str, Any] = {}
    pt_res = dast_ea._run_sandbox_suite_dispatch(
        ws, ws, {}, 5.0, lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "1 passed in 0.1s", ""),
        types.SimpleNamespace(executable="python"), types.SimpleNamespace(perf_counter=lambda: 1.0), None, extra_results=extra,
    )
    dast_ea._run_appsec_probe_if_needed(ws, True, True, extra)
    rep: Dict[str, Any] = {}
    ok_all = dast_ea._attach_extra_and_compute_overall(rep, extra, {"passed": True}, pt_res, {"passed": True}, True)
    assert (ok_all, pt_res["passed"], rep["frontend"]["passed"], rep["frontend"]["runner"], rep["appsec"]["passed"]) == (True, True, True, "frontend", True)


def test_c093_appsec_vendor_skip_max_files_and_missing_adapter(tmp_path: Path) -> None:
    """Verifica skip node_modules, cap max_files in AppSec e SKIPPED_TOOL_MISSING negli adapter."""
    ws = tmp_path / "app_cap"
    (ws / "src" / "node_modules" / "dep").mkdir(parents=True)
    (ws / "src" / "nested").mkdir()
    (ws / "src" / "a.py").write_text("OK_A = 1\n", encoding="utf-8")
    (ws / "src" / "b.py").write_text("OK_B = 2\n", encoding="utf-8")
    (ws / "src" / "nested" / "c.py").write_text("OK_C = 3\n", encoding="utf-8")
    secret_nm = "ghp_" + "A" * 36
    (ws / "src" / "node_modules" / "dep" / "bad.js").write_text(f"const t = '{secret_nm}';\n", encoding="utf-8")
    res_skip = appsec_engine.scan_appsec_directory(ws, max_files=10)
    res_cap = appsec_engine.scan_appsec_directory(ws, max_files=1)
    assert (res_skip["passed"], res_skip["files_scanned"], res_cap["files_scanned"]) == (True, 3, 1)

    prev_path = os.environ.get("PATH")
    try:
        os.environ["PATH"] = str(tmp_path / "no_bins")
        miss_r = polyglot_adapters.run_polyglot_adapter("ruff", ws)
        assert (miss_r["executed"], miss_r["status"], miss_r["passed"]) == (False, "SKIPPED_TOOL_MISSING", True)
    finally:
        if prev_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = prev_path


def test_c093_dast_fe_only_dispatch_and_failure_tails(tmp_path: Path) -> None:
    """Verifica dispatch FE-only, _extra_failure_tail_parts, _attach_failure_tails e verdict FAIL."""
    fe_only = tmp_path / "fe_only_dast"
    (fe_only / "src").mkdir(parents=True)
    (fe_only / "package.json").write_text('{"name":"fe","scripts":{"test":"vitest"}}', encoding="utf-8")
    (fe_only / "src" / "ok.ts").write_text("export const v = 1;\n", encoding="utf-8")
    extra_fe: Dict[str, Any] = {}
    fe_r1 = dast_ea._run_sandbox_suite_dispatch(fe_only, fe_only, {}, 5.0, lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "ok", ""), types.SimpleNamespace(executable="python"), types, None, extra_results=extra_fe)
    fe_r2 = dast_ea._run_sandbox_suite_dispatch(fe_only, fe_only, {}, 5.0, lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "ok", ""), types.SimpleNamespace(executable="python"), types, None, extra_results=None)
    assert (fe_r1["runner"], extra_fe["frontend"]["passed"], fe_r2["passed"]) == ("frontend", True, True)
    assert dast_ea._extra_failure_tail_parts(None) == []
    fail_rep: Dict[str, Any] = {}
    ok_fail = dast_ea._attach_extra_and_compute_overall(fail_rep, {"appsec": {"passed": False, "status": "FAIL"}}, {"passed": True}, {"passed": True}, {"passed": True}, True)
    dast_ea._attach_failure_tails(fail_rep, {}, {}, {}, extra_results={"frontend": {"stderr": "fe_s", "error": "fe_e"}, "appsec": {"passed": False, "status": "FAIL"}})
    assert (ok_fail, "fe_s" in fail_rep["stderr_tail"], "FAIL" in fail_rep["stderr_tail"]) == (False, True, True)
    (fe_only / "src" / "leak.py").write_text(f"SECRET = '{'sk-' + 'x' * 34}'\n", encoding="utf-8")
    sb_fail = dast_ea.run_staging_shadow_verification(fe_only, run_ast_guard=True, run_pytest=False, profile="builder", no_cache=True)
    assert (sb_fail["status"], sb_fail["passed"], sb_fail["appsec"]["passed"]) == ("FAIL", False, False)


def test_agv_exempts_pytest_test_functions_only_inside_tests_dir() -> None:
    """[C-041] Verifica esenzione UNAUTHORIZED_DELETION solo su test_*/Test* entro tests/."""
    from _internal.ast_guard_validator.validator import ASTGuardValidator

    pre_fn = "def test_old() -> None:\n    pass\n\ndef _priv() -> None:\n    pass\n"
    pre_cls = "class TestSuite:\n    def run(self) -> None:\n        pass\n"
    pre_pub = "def helper_api() -> int:\n    return 1\n"
    post = "class KeepBox:\n    pass\n\ndef keep_api() -> int:\n    return 1\n"
    rep_ok = ASTGuardValidator.validate_code_edit(pre_fn, post, target_file="tests/test_g2_fast.py")
    assert (rep_ok.is_valid, rep_ok.pre_symbol_count, rep_ok.post_symbol_count) == (True, 2, 2)
    assert ASTGuardValidator.validate_code_edit(pre_cls, post, target_file="tests/stress/test_g1_stress.py").is_valid is True
    assert ASTGuardValidator.validate_code_edit(pre_fn, post, target_file="tests/foo_test.py").is_valid is True
    assert ASTGuardValidator.validate_code_edit(pre_fn, post, target_file="test_root.py").violations[0].violation_type.value == "UNAUTHORIZED_DELETION"
    assert ASTGuardValidator.validate_code_edit(pre_fn, post, target_file="tests/test_a.txt").violations[0].violation_type.value == "UNAUTHORIZED_DELETION"
    assert ASTGuardValidator.validate_code_edit(pre_fn, post, target_file="scripts/test_fake.py").violations[0].violation_type.value == "UNAUTHORIZED_DELETION"
    assert ASTGuardValidator.validate_code_edit(pre_pub, post, target_file="tests/test_g2_fast.py").violations[0].violation_type.value == "UNAUTHORIZED_DELETION"
    assert ASTGuardValidator.validate_code_edit(pre_pub, post, target_file="tests/conftest.py").violations[0].violation_type.value == "UNAUTHORIZED_DELETION"
    assert ASTGuardValidator.validate_code_edit("def gone() -> int:\n    return 1\n", post, allowed_mutations={"gone"}, target_file="scripts/x.py").is_valid is True
