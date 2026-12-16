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
    ext_cache = tmp_path / "ext_fe_cache"
    assert project_profile.resolve_fe_cache_root(ext_cache) == ext_cache.resolve()
    assert project_profile.resolve_fe_cache_root() == Path(os.environ["NK_FE_CACHE_DIR"]).resolve()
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
    assert appsec_engine.run_npm_audit_safe(tmp_path / "missing_dir")["status"] == "UNVERIFIED"

    (app_ws / "package-lock.json").write_text('{"lockfileVersion":3}', encoding="utf-8")
    off_res = appsec_engine.run_npm_audit_safe(app_ws, run_sub_fn=lambda *_a, **_k: subprocess.CompletedProcess([], 1, "", "ENOTFOUND"), timeout_sec=99.0)
    bad_audit = appsec_engine.run_npm_audit_safe(app_ws, run_sub_fn=lambda *_a, **_k: subprocess.CompletedProcess([], 1, '{"metadata":{"vulnerabilities":{"high":1,"critical":1}}}', ""))
    ok_audit = appsec_engine.run_npm_audit_safe(app_ws, run_sub_fn=lambda cmd, *, cwd, env, timeout_sec: subprocess.CompletedProcess(cmd, 0, '{"metadata":{"vulnerabilities":{"high":0,"critical":0}}}', "") if (timeout_sec <= 15.0 and env.get("NPM_CONFIG_IGNORE_SCRIPTS") == "true") else subprocess.CompletedProcess(cmd, 1, "{}", ""))
    full_bad = appsec_engine.run_appsec_scan(app_ws, run_npm_audit=True, run_sub_fn=lambda *_a, **_k: subprocess.CompletedProcess([], 0, '{"metadata":{"vulnerabilities":{"high":0,"critical":0}}}', ""))
    rids = {f["rule_id"] for f in full_bad["findings"]}
    assert (off_res["status"], off_res["passed"], bad_audit["passed"], bad_audit["high_or_critical"], ok_audit["passed"]) == ("UNVERIFIED", None, False, 2, True)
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


def test_c093_dast_dual_runner_pytest_and_frontend_with_appsec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
    monkeypatch.setenv("PATH", str(tmp_path / "no_tools"))
    dast_ea._run_appsec_probe_if_needed(ws, True, True, extra)
    rep: Dict[str, Any] = {}
    ok_all = dast_ea._attach_extra_and_compute_overall(rep, extra, {"passed": True}, pt_res, {"passed": True}, True)
    assert ok_all is True
    assert pt_res["passed"] is True
    assert rep["frontend"]["passed"] is True
    assert rep["frontend"]["runner"] == "frontend"
    assert rep["appsec"]["status"] == "UNVERIFIED"
    assert rep["appsec"]["passed"] is None
    assert "appsec" in rep["unverified_probes"]


def test_c093_appsec_vendor_skip_max_files_and_missing_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica skip node_modules, cap max_files in AppSec e TOOL_MISSING onesto negli adapter."""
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

    monkeypatch.setenv("PATH", str(tmp_path / "no_bins"))
    miss_r = polyglot_adapters.run_polyglot_adapter("ruff", ws)
    assert (miss_r["executed"], miss_r["status"], miss_r["passed"]) == (False, "TOOL_MISSING", None)


def test_c093_dast_fe_only_dispatch_and_failure_tails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
    sast_rep = fe_only / "sast_ok.json"
    sast_rep.write_text('{"passed":true,"files_scanned":1,"total_violations":0}', encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path / "no_tools"))
    sb_fail = dast_ea.run_staging_shadow_verification(
        fe_only, run_ast_guard=True, run_pytest=False, profile="builder", no_cache=True,
        sast_report=sast_rep, verify_report_fn=lambda *_a: (True, "ok"),
    )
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


def test_p1_external_target_sast_signature_uses_target_repo_hash(tmp_path: Path) -> None:
    """[P1-1] Verifica firma SAST con repo_hash12 dell'app esterna target e non di NK_Hub."""
    from _internal.nk_common.nvme_storage_guards import repo_path_hash12

    ext_root = tmp_path / "ext_sast_repo"
    (ext_root / "src").mkdir(parents=True)
    (ext_root / "src" / "app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    ast_mod = load_nk_script_module("ast_guard_validator")
    hub_root = Path(ast_mod.resolve_facade_workspace_root(ast_mod.__file__)).resolve()
    rc, out, _ = call_script_main_captured(ast_mod, ["--target", str(ext_root / "src"), "--json"])
    payload = json.loads(out)
    sig_hash = payload["report_signature"]["repo_hash12"]
    assert (rc, payload["passed"]) == (0, True)
    assert sig_hash == repo_path_hash12(ext_root.resolve())
    assert sig_hash != repo_path_hash12(hub_root)


def test_p1_appsec_existing_empty_dir_reports_unverified_zero_targets(tmp_path: Path) -> None:
    """[P1-2] Verifica stato onesto UNVERIFIED/0_TARGETS su directory esistente ma priva di target AppSec."""
    empty_app = tmp_path / "empty_existing_app"
    (empty_app / "src").mkdir(parents=True)
    dir_res = appsec_engine.scan_appsec_directory(empty_app)
    scan_res = appsec_engine.run_appsec_scan(empty_app, run_npm_audit=False, run_scanners=False)
    strict_res = appsec_engine.run_appsec_scan(empty_app, run_npm_audit=False, run_scanners=False, strict=True)
    mocked_ext = appsec_engine.run_appsec_scan(
        empty_app,
        run_npm_audit=False,
        run_sub_fn=lambda cmd, **_k: subprocess.CompletedProcess(
            cmd, 0, "[]" if Path(cmd[0]).name == "gitleaks" else '{"results": [], "dependencies": []}', "",
        ),
    )
    assert (dir_res["executed"], dir_res["status"], dir_res["reason"], dir_res["passed"], dir_res["files_scanned"]) == (False, "UNVERIFIED", "0_TARGETS", None, 0)
    assert (scan_res["executed"], scan_res["status"], scan_res["passed"], scan_res["files_scanned"]) == (False, "UNVERIFIED", None, 0)
    assert "static" in scan_res["unverified_tools"]
    assert (strict_res["status"], strict_res["passed"]) == ("FAIL", False)
    assert (mocked_ext["status"], mocked_ext["passed"], mocked_ext["files_scanned"]) == ("UNVERIFIED", None, 0)


def test_wv0_r3_reusable_sast_and_strict_ci_cache(tmp_path: Path) -> None:
    """[W-V0][R3] Verifica _is_reusable_sast_payload e isolamento cache DAST per strict_ci."""
    import _internal.dast_sandbox_runner as dast_pkg
    from _internal.nk_common.tas_ssot_io import write_cached_evidence

    assert dast_pkg._is_reusable_sast_payload({"passed": True, "total_violations": 0}) is True
    assert dast_pkg._is_reusable_sast_payload({"passed": None, "status": "UNVERIFIED", "total_violations": 0}) is True
    assert dast_pkg._is_reusable_sast_payload({"passed": None, "status": "UNVERIFIED", "total_violations": 0, "polyglot_lint": {"passed": True}}) is True
    assert dast_pkg._is_reusable_sast_payload({"passed": None, "status": "UNVERIFIED", "total_violations": 0, "polyglot_lint": {"passed": False}}) is False
    assert dast_pkg._is_reusable_sast_payload({"passed": None, "status": "UNVERIFIED", "total_violations": 1}) is False

    ws = tmp_path / "dast_sc_cache"
    (ws / ".staging" / "lanes" / "l1").mkdir(parents=True)
    (ws / "scripts").mkdir()
    (ws / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    k_soft, sha_s, no_c = dast_ea._build_dast_cache_ctx(ws, ws / ".staging" / "lanes" / "l1", "builder", "l1", False, True, True, 30.0, False, strict_ci=False)
    k_strict, _, _ = dast_ea._build_dast_cache_ctx(ws, ws / ".staging" / "lanes" / "l1", "builder", "l1", False, True, True, 30.0, False, strict_ci=True)
    assert no_c is False and k_soft != k_strict
    unv_rep = {"passed": True, "status": "PASS_WITH_UNVERIFIED", "profile": "builder"}
    write_cached_evidence(ws, k_soft, unv_rep, command_kind="dast_shadow_verify", staging_manifest_sha256=sha_s, lane_id="l1", verify_holdout=False, no_cache=False)
    assert dast_ea._read_dast_cache(ws, k_soft, sha_s, False, False, lane_id="l1", strict_ci=False)["status"] == "PASS_WITH_UNVERIFIED"
    assert dast_ea._read_dast_cache(ws, k_soft, sha_s, False, False, lane_id="l1", strict_ci=True) is None


def test_wv0_r4_utf8sig_lane_siblings_and_ext_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W-V0][R4] Verifica utf-8-sig baseline, sibling staged DEAD_NEW_CODE con lane_id e commonpath ext root."""
    ws = tmp_path / "r4_ws"
    lane_s = ws / ".staging" / "lanes" / "lv0" / "scripts"
    (ws / "scripts").mkdir(parents=True)
    lane_s.mkdir(parents=True)
    prod_p = ws / "scripts" / "api.py"
    prod_p.write_text("\ufeffdef old_fn() -> int:\n    return 1\n", encoding="utf-8")
    staged_api = lane_s / "api.py"
    staged_api.write_text("def new_api() -> int:\n    return 2\n", encoding="utf-8")
    staged_use = lane_s / "consumer.py"
    staged_use.write_text("from api import new_api\nVAL = new_api()\n", encoding="utf-8")

    pre_c, _ = agv_cli._resolve_pre_codes(staged_api, staged_api.read_text(encoding="utf-8"), ws, lambda _p, r: r / "scripts" / "api.py")
    assert not pre_c.startswith("\ufeff")
    args_ns = types.SimpleNamespace(quality_diff=True, overlay_staging=False, stage_dir=None, lane_id="lv0", audit_tests=False, allowed_files="", json=True, target=None, target_path=None)
    viols, _ = agv_cli._run_quality_and_scope_checks(args_ns, [(staged_api, pre_c, staged_api.read_text(encoding="utf-8"))], [staged_api], ws)
    assert not [v for v in viols if v.rule_id == "DEAD_NEW_CODE"]

    ast_mod = load_nk_script_module("ast_guard_validator")
    ext = tmp_path / "ext_multi"
    (ext / "backend").mkdir(parents=True)
    (ext / "frontend").mkdir(parents=True)
    assert ast_mod._resolve_external_targets_root(ws, [ext / "backend", ext / "frontend"]) == ext.resolve()
    def _raise_commonpath(_paths):
        raise ValueError("Paths don't have the same drive")

    with monkeypatch.context() as mp:
        mp.setattr(os.path, "commonpath", _raise_commonpath)
        assert ast_mod._resolve_external_targets_root(ws, [Path("C:/alpha/x.py"), Path("D:/beta/y.py")]) is None


def test_wv0_r3_handlers_and_mcp_batch() -> None:
    """[W-V0][R3] Verifica PASS_WITH_UNVERIFIED su handlers_exec, rpc_transport e nk_sovereign_mcp._eval_probe_ok."""
    import _internal.nk_sovereign_mcp as mcp_pkg
    from _internal.nk_sovereign_mcp import handlers_exec as mcp_he, rpc_transport as mcp_rpc

    unv_app = {"executed": True, "passed": None, "status": "UNVERIFIED", "reason": "TOOL_MISSING"}
    base_unv = {
        "status": "PASS_WITH_UNVERIFIED", "passed": True, "profile": "evaluator",
        "holdout_passed": True, "f_holdout": 0,
        "holdout_verification": {"executed": True, "passed": True},
        "ast_guard": {"executed": True, "passed": True},
        "pytest": {"executed": True, "passed": True},
        "appsec": unv_app,
    }
    assert mcp_he._validate_dast_claims(base_unv, strict_ci=False) is None
    assert mcp_he._validate_dast_claims(base_unv, strict_ci=True) is not None
    assert mcp_he._validate_dast_claims({**base_unv, "unverified_probes": ["ast_guard"]}, strict_ci=False) is not None

    nvme_props = next(t["inputSchema"]["properties"] for t in mcp_rpc.TOOL_DEFINITIONS if t["name"] == "nk_verify_nvme")
    assert {"appsec", "strict_appsec", "polyglot_lint", "browser_e2e", "strict_ci", "blind_panel_report"}.issubset(nvme_props)

    unv_ast = {"passed": None, "status": "UNVERIFIED", "total_violations": 0}
    assert mcp_pkg._eval_probe_ok(0, {}, unv_ast, Path("x"), False, allow_unverified=True) is True
    assert mcp_pkg._eval_probe_ok(0, {}, unv_ast, Path("x"), False, allow_unverified=False) is False
    rsi_args = mcp_pkg._build_rsi_batch_args({"blind_panel_report": "bp.json", "strict_ci": True})
    assert rsi_args["blind_panel_report"] == "bp.json" and rsi_args["strict_ci"] is True



def test_r0_appsec_dockerfile_secret_comment_bypass_and_ext_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[R0] Verifica _SECRET_RE su Dockerfile, blocco bypass via commento, findings_count ext e bandit/pip-audit scoping."""
    ws = tmp_path / "r0_app"
    (ws / "src").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    secret_val = "AKIA" + "IOSFODNN7EXAMPLE"
    (ws / "Dockerfile").write_text(f"FROM python:3.12-slim\nENV AWS_KEY={secret_val}\n", encoding="utf-8")
    (ws / "src" / "routes.py").write_text(
        "@app.post('/orders')  # auth Depends(require_user)\n"
        "def create_order():\n"
        "    return requests.get(target_url)  # safe_url allowlist\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_ignored.py").write_text("assert 1 == 1\n", encoding="utf-8")

    stat_r = appsec_engine.scan_appsec_directory(ws)
    rids = {f["rule_id"] for f in stat_r["findings"]}
    assert rids == {"APPSEC-HARDCODED-SECRET", "APPSEC-UNPROTECTED-ROUTE", "APPSEC-SSRF-UNVALIDATED-URL"}
    assert stat_r["high_or_critical_count"] == 2

    cmd_bandit = appsec_engine._scanner_cmd("bandit", "bandit", ws)
    assert ("src" in cmd_bandit, "-ll" in cmd_bandit, "-x" in cmd_bandit, "-s" in cmd_bandit, "B101" in cmd_bandit) == (True, True, True, True, True)

    monkeypatch.setattr(appsec_engine, "has_installed_wsl_distro", lambda *_a, **_k: False)
    monkeypatch.setattr(appsec_engine, "_resolve_python_tool_bin", lambda t: f"C:\\bin\\{t}")
    monkeypatch.setattr(
        appsec_engine,
        "_default_audit_run",
        lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, '{"results": []}', ""),
    )
    no_req = appsec_engine.run_external_appsec_scanners(ws)
    assert (no_req["tools"]["pip-audit"]["status"], no_req["tools"]["pip-audit"]["reason"]) == ("SKIPPED", "no_python_manifest")

    (ws / "requirements.txt").write_text("fastapi==0.115.0\n", encoding="utf-8")
    monkeypatch.setattr(appsec_engine, "_resolve_python_tool_bin", lambda t: f"C:\\bin\\{t}")
    ext_fail = appsec_engine.run_appsec_scan(
        ws,
        run_npm_audit=False,
        run_sub_fn=lambda cmd, **_k: subprocess.CompletedProcess(
            cmd,
            1 if "bandit" in cmd[0] else 0,
            '{"results": [{"issue_severity": "HIGH"}], "dependencies": []}',
            "",
        ),
    )
    assert (ext_fail["status"], ext_fail["passed"]) == ("FAIL", False)
    assert ext_fail["high_or_critical_count"] >= 3


def test_r0_appsec_engine_coverage_edges(tmp_path: Path) -> None:
    """[R0] Copre branch comment-stripping, pip-audit pyproject, WSL distro decode e gitleaks config."""
    captured: Dict[str, Any] = {}

    def _cap_run(cmd: List[str], **_k: Any) -> subprocess.CompletedProcess[str]:
        if "--config" in cmd:
            captured["cmd"] = list(cmd)
            captured["toml"] = Path(cmd[cmd.index("--config") + 1]).read_text(encoding="ascii")
        return subprocess.CompletedProcess(cmd, 0, "[]", "")

    assert appsec_engine._strip_inline_comment('x = "a\\"b" # c') == 'x = "a\\"b" '
    assert appsec_engine._strip_inline_comment("fetch(u) // allowlist") == "fetch(u) "
    assert appsec_engine._strip_inline_comment("const s = `a#b` // end") == "const s = `a#b` "
    assert appsec_engine._strip_inline_comment("x = a / b") == "x = a / b"
    assert appsec_engine._strip_inline_comment("x = a/") == "x = a/"

    assert appsec_engine._decode_wsl_bytes("a\x00b") is None
    assert appsec_engine._decode_wsl_list_output(123) == ""
    assert appsec_engine.has_installed_wsl_distro("C:\\wsl.exe", run_fn=lambda *_a, **_k: (_ for _ in ()).throw(OSError("no"))) is False
    assert appsec_engine.has_installed_wsl_distro("C:\\wsl.exe", run_fn=lambda *_a, **_k: subprocess.CompletedProcess([], 1, b"", b"")) is False
    assert appsec_engine.has_installed_wsl_distro("C:\\wsl.exe", run_fn=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, b"Ubuntu\n" if cmd[0] == "C:\\wsl.exe" else b"", b"")) is True
    assert (appsec_engine.has_installed_wsl_distro("C:\\wsl.exe", run_fn=lambda *_a, **_k: subprocess.CompletedProcess([], 0, b"Windows Subsystem for Linux has no installed distributions.\n", b"")), appsec_engine.has_installed_wsl_distro("C:\\wsl.exe", run_fn=lambda *_a, **_k: subprocess.CompletedProcess([], 0, b"   \n", b""))) == (False, False)

    appsec_engine._exec_external_scanner_cmd("gitleaks", "gitleaks", tmp_path, _cap_run, 5.0, None, True)
    assert ("--config" in captured["cmd"], "regexTarget" in captured["toml"], "[0-9a-f]{64}" in captured["toml"]) == (True, True, True)


def test_r0_appsec_python_tool_bin_and_wsl_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[R0] Copre _resolve_python_tool_bin fallback user scripts e _maybe_run_semgrep_wsl non-JSON/no-distro."""
    scripts_dir = tmp_path / "bin_dir"
    scripts_dir.mkdir()
    tool_name = "bandit.exe" if os.name == "nt" else "bandit"
    (scripts_dir / tool_name).write_text("", encoding="ascii")
    empty_path = tmp_path / "empty_path"
    empty_path.mkdir()
    fake_none_which = lambda _t: None
    monkeypatch.setenv("PATH", str(empty_path))
    monkeypatch.setattr(appsec_engine, "_ORIG_SHUTIL_WHICH", fake_none_which)
    monkeypatch.setattr(appsec_engine.shutil, "which", fake_none_which)
    monkeypatch.setattr(appsec_engine, "_user_scripts_fallback_dirs", lambda: (scripts_dir,))

    assert appsec_engine.has_installed_wsl_distro() is False
    assert appsec_engine._resolve_bandit_targets(tmp_path / "missing") == ["."]
    assert "--format" in appsec_engine._pip_audit_cmd("pip-audit", ("proj", tmp_path))
    assert "-r" in appsec_engine._pip_audit_cmd("pip-audit", ("req", tmp_path / "requirements.txt"))
    assert appsec_engine.run_external_appsec_scanners(tmp_path / "nonexistent")["status"] == "UNVERIFIED"
    assert appsec_engine._resolve_python_tool_bin("bandit") == str(scripts_dir / tool_name)
    assert appsec_engine._resolve_python_tool_bin("ruff") is None

    monkeypatch.setattr(appsec_engine.shutil, "which", lambda t: "C:\\wsl.exe" if t == "wsl" else None)
    monkeypatch.setattr(appsec_engine, "has_installed_wsl_distro", lambda *_a, **_k: False)
    assert appsec_engine._maybe_run_semgrep_wsl(tmp_path, 3.0)["reason"] == "UNSUPPORTED_OS_WINDOWS"

    monkeypatch.setattr(appsec_engine, "has_installed_wsl_distro", lambda *_a, **_k: True)
    monkeypatch.setattr(appsec_engine.subprocess, "run", lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, b"/usr/bin/semgrep\n" if "command -v" in str(cmd) else b"not-json", b""))
    assert appsec_engine._maybe_run_semgrep_wsl(tmp_path, 3.0)["reason"] == "UNSUPPORTED_OS_WINDOWS"


def test_r0_appsec_doctor_g4_mutation_contracts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[R0][G4] Copre _find_user_script_bin, _probe_wsl_semgrep e _detect_wsl_distro_availability sotto Grid G4."""
    doc_mod = load_nk_script_module("nk_appsec_doctor")
    scripts_dir = tmp_path / "doc_scripts"
    scripts_dir.mkdir()
    (scripts_dir / "bandit.exe").write_text("", encoding="ascii")
    (scripts_dir / "bandit").write_text("", encoding="ascii")

    seen_schemes: List[str] = []

    def _fake_get_path(_kind: str, scheme: str) -> str:
        seen_schemes.append(scheme)
        return str(scripts_dir) if scheme == "nt_user" else ""

    monkeypatch.setattr(doc_mod.sysconfig, "get_path", _fake_get_path)
    assert doc_mod._find_user_script_bin("gitleaks", "nt") is None
    assert doc_mod._find_user_script_bin("bandit", "nt") == str(scripts_dir / "bandit.exe")
    assert doc_mod._find_user_script_bin("ruff", "posix") is None
    assert ("nt_user" in seen_schemes, "posix_user" in seen_schemes) == (True, True)

    assert doc_mod._probe_wsl_semgrep("C:\\wsl.exe", lambda *_a, **_k: subprocess.CompletedProcess([], 0, "/usr/bin/semgrep\n", "")) == "/usr/bin/semgrep"
    assert doc_mod._probe_wsl_semgrep("C:\\wsl.exe", lambda *_a, **_k: subprocess.CompletedProcess([], 0, b"/home/u/semgrep\n", b"")) == "/home/u/semgrep"
    assert doc_mod._probe_wsl_semgrep("C:\\wsl.exe", lambda *_a, **_k: subprocess.CompletedProcess([], 1, b"/usr/bin/semgrep\n", b"")) is None
    assert doc_mod._detect_wsl_distro_availability(lambda _n: None, "posix", None, subprocess.run, None) is False


def test_r0_dast_hub_skip_appsec_g4(tmp_path: Path) -> None:
    """[R0][G4] Verifica _should_run_appsec_probe su repo Hub completo, app esterna e empty dir."""
    hub_ws = tmp_path / "hub_ws"
    (hub_ws / ".agents" / "skills").mkdir(parents=True)
    (hub_ws / "nk_genome").mkdir(parents=True)
    (hub_ws / "scripts").mkdir(parents=True)
    (hub_ws / "scripts" / "tensor_rsi.py").write_text("# hub\n", encoding="utf-8")
    app_ws = tmp_path / "app_ws"
    (app_ws / "src").mkdir(parents=True)
    empty_ws = tmp_path / "empty_ws"
    empty_ws.mkdir()

    assert (
        dast_ea._should_run_appsec_probe(hub_ws, True, {"has_frontend": False}),
        dast_ea._should_run_appsec_probe(app_ws, False, {"has_frontend": False}),
        dast_ea._should_run_appsec_probe(empty_ws, False, {"has_frontend": False}),
        dast_ea._should_run_appsec_probe(empty_ws, True, {"has_frontend": False}),
    ) == (False, True, False, True)


def _verify_run_in_sandbox_posix_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[int, Any, bool, int]:
    import asyncio
    from types import SimpleNamespace
    from _internal.dast_sandbox_runner import e2e_pytest_helpers as eph

    sb_dir = tmp_path / "sb_run"
    sb_dir.mkdir()
    created, spawn_kw = [0], []
    fake_sb = SimpleNamespace(
        sandbox_id="sb1", sandbox_dir=sb_dir, _is_active=False,
        create=lambda: created.__setitem__(0, created[0] + 1),
    )

    async def _fake_comm() -> Tuple[bytes, bytes]:
        return b"ok", b""

    async def _fake_wait() -> int:
        return 0

    fake_proc = SimpleNamespace(pid=99, returncode=0, communicate=_fake_comm, kill=lambda: None, wait=_fake_wait)

    async def _fake_exec(*_a: Any, **kw: Any) -> Any:
        spawn_kw.append(kw)
        return fake_proc

    fake_aio = SimpleNamespace(
        subprocess=asyncio.subprocess, create_subprocess_exec=_fake_exec,
        create_task=asyncio.create_task, wait_for=asyncio.wait_for, sleep=asyncio.sleep,
        CancelledError=asyncio.CancelledError, TimeoutError=asyncio.TimeoutError,
    )
    overrides = {
        "sys": SimpleNamespace(platform="linux"), "asyncio": fake_aio,
        "_HAS_PSUTIL": False, "psutil": None,
        "_strip_builder_holdouts_from_sandbox": lambda *_a, **_k: None,
        "_build_sanitized_sandbox_env": lambda *_a, **_k: {},
    }
    with monkeypatch.context() as mp:
        mp.setattr(eph, "_facade_attr", lambda name, default=None: overrides.get(name, default))
        rep = asyncio.run(eph.DASTSandboxRunner(eph.SandboxConfig(timeout_sec=5.0, trace_coverage=False)).run_in_sandbox(fake_sb, ["python", "-c", "pass"]))
    return (created[0], spawn_kw[0].get("start_new_session") if spawn_kw else None, bool(rep is not None and rep.success), rep.exit_code if rep is not None else -1)


def test_w3b_fast_crossos_semgrep_and_fe_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-093] Copre _is_windows_os, _missing_scanner_result e _default_fe_cache_base/resolve_fe_cache_root."""
    import shutil, tempfile
    from types import SimpleNamespace
    from _internal.nk_common import nvme_storage_guards as nsg

    with monkeypatch.context() as mp:
        mp.setattr(shutil, "which", lambda *_a, **_kw: None)
        mp.setattr(appsec_engine, "os", SimpleNamespace(name="nt", environ=os.environ, pathsep=os.pathsep, path=os.path))
        win_pair = (appsec_engine._is_windows_os(), appsec_engine._missing_scanner_result("semgrep", tmp_path, 2.0)["reason"])
        mp.setattr(appsec_engine, "os", SimpleNamespace(name="posix", environ=os.environ, pathsep=os.pathsep, path=os.path))
        px_pair = (appsec_engine._is_windows_os(), appsec_engine._missing_scanner_result("semgrep", tmp_path, 2.0)["reason"])
    assert (win_pair, px_pair) == ((True, "UNSUPPORTED_OS_WINDOWS"), (False, "binary_missing"))

    la_fe, px_fe, calls = tmp_path / "la_fe", tmp_path / "px_fe", [0]

    def _px_or_err() -> Path:
        calls[0] += 1
        if calls[0] > 1:
            raise OSError("no xdg")
        return px_fe

    with monkeypatch.context() as mp:
        mp.setenv("NK_FE_CACHE_DIR", "")
        mp.setattr(project_profile, "os", SimpleNamespace(name="nt", environ=os.environ))
        mp.setenv("LOCALAPPDATA", str(la_fe))
        r_nt = (project_profile._default_fe_cache_base() == la_fe, project_profile.resolve_fe_cache_root() == (la_fe / "nk_fe_cache").resolve())
        mp.setenv("LOCALAPPDATA", "")
        r_tmp = project_profile._default_fe_cache_base() == Path(tempfile.gettempdir())
        mp.setattr(project_profile, "os", SimpleNamespace(name="posix", environ=os.environ))
        mp.setattr(nsg, "resolve_local_appdata_dir", _px_or_err)
        r_px = project_profile._default_fe_cache_base() == px_fe
        r_fb = project_profile._default_fe_cache_base() == Path(tempfile.gettempdir())
    assert (r_nt, r_tmp, r_px, r_fb) == ((True, True), True, True, True)
    assert _verify_run_in_sandbox_posix_contract(tmp_path, monkeypatch) == (1, True, True, 0)
