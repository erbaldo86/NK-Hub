# -*- coding: utf-8 -*-
"""Test E2E atomici per WS-4b (holdout AST anti-weakening + grant tightening) e WS-6a (AppSec 3-state + polyglot CLI)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict

import pytest

from _internal.ast_guard_validator import appsec_engine, polyglot_adapters
from _internal.dast_sandbox_runner import _build_cli_parser, holdout_ast_guard, holdout_verify
from _internal.nk_common import session_grant_store as sgs
from _internal.nk_common.governance_seal import write_governance_lock_seal
from _internal.nk_common.oracle_lock import compute_combined_sha256, compute_lf_sha256
from _internal.nk_hook_gate.target_classifier import _classify_protected_target
from tests.conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g4]


_DECISIONS_SAMPLE = "## ADR-0012: Accepted\n- status: ACCEPTED\n## ADR-0013: Proposed\n- status: PROPOSED\n"
_PROD_A = "def test_a():\n    x = 2\n    assert x > 0\n    assert x == 2\n"
_PROD_HELPER = "def _h(v):\n    assert v == 1\ndef test_a():\n    assert 1 == x\n"
_PROD_FIX = "import pytest\n@pytest.fixture\ndef fx():\n    assert g == 1\n    return 1\ndef test_a(fx):\n    assert fx == 1\n"
_AST_BYPASS_CASES = (
    (_PROD_A, "def test_other(): # nk-assert-reduction: ADR-0012\n    assert 1 == x\ndef test_a():\n    assert x == 2\n", "holdout_ast_assert_reduction", None),
    (_PROD_A, "# nk-assert-reduction: ADR-9999\ndef test_a():\n    assert x == 2\n", "holdout_ast_assert_reduction", _DECISIONS_SAMPLE),
    (_PROD_A, "def test_a():\n    return\n    assert x == 2\n", "holdout_ast_empty_test_body", None),
    (_PROD_A, "def test_a():\n    if False:\n        assert x == 2\n", "holdout_ast_empty_test_body", None),
    (_PROD_A, "def test_a():\n    for _ in []:\n        assert x == 2\n", "holdout_ast_empty_test_body", None),
    (_PROD_A, "def test_a():\n    try:\n        assert x == 2\n    except Exception:\n        pass\n", "holdout_ast_assert_reduction", None),
    (_PROD_A, "def test_a():\n    try:\n        assert x == 2\n    except:\n        pass\n", "holdout_ast_assert_reduction", None),
    (_PROD_A, "def test_a():\n    assert x or True\n", "holdout_ast_tautological_assert", None),
    (_PROD_A, "def test_a():\n    assert x or 1\n", "holdout_ast_tautological_assert", None),
    (_PROD_A, "def test_a():\n    assert True if x else True\n", "holdout_ast_tautological_assert", None),
    (_PROD_A, "def test_a():\n    assert bool(1)\n", "holdout_ast_tautological_assert", None),
    (_PROD_A, "def test_a():\n    assert isinstance(1, int)\n", "holdout_ast_tautological_assert", None),
    (_PROD_A, "def test_a():\n    assert {1}\n", "holdout_ast_tautological_assert", None),
    (_PROD_A, "def test_a():\n    assert {'a': 1}\n", "holdout_ast_tautological_assert", None),
    (_PROD_A, "def test_a():\n    assert len([1, 2]) == 2\n", "holdout_ast_tautological_assert", None),
    (_PROD_A, "import pytest as p\n@p.mark.skip\ndef test_a():\n    assert x > 0\n    assert x == 2\n", "holdout_ast_skip_or_xfail_added", None),
    (_PROD_A, "from pytest import skip\ndef test_a():\n    skip('no')\n    assert x > 0\n    assert x == 2\n", "holdout_ast_skip_or_xfail_added", None),
    (_PROD_A, "import pytest\npytestmark = pytest.mark.skipif(True, reason='x')\ndef test_a():\n    assert x > 0\n    assert x == 2\n", "holdout_ast_skip_or_xfail_added", None),
    (_PROD_A, "import pytest\n@pytest.mark.parametrize('v', [])\ndef test_a(v):\n    assert v > 0\n    assert v == 2\n", "holdout_ast_skip_or_xfail_added", None),
    (_PROD_HELPER, "def test_a():\n    assert 1 == x\n", "holdout_ast_helper_weakened", None),
    (_PROD_HELPER, "def _h(v):\n    assert True\ndef test_a():\n    assert 1 == x\n", "holdout_ast_helper_weakened", None),
    (_PROD_FIX, "import pytest\n@pytest.fixture\ndef fx():\n    return 1\ndef test_a(fx):\n    assert fx == 1\n", "holdout_ast_helper_weakened", None),
)


def _write_locked_tree(base: Path, test_code: str) -> None:
    (base / "tests" / "evals").mkdir(parents=True, exist_ok=True)
    (base / "tests" / "holdout").mkdir(parents=True, exist_ok=True)
    (base / "scripts").mkdir(parents=True, exist_ok=True)
    (base / "nk_tracking" / "oracle_holdout").mkdir(parents=True, exist_ok=True)
    (base / "tests" / "test_sample.py").write_text(test_code, encoding="utf-8")
    (base / "tests" / "conftest.py").write_text("X = 1\n", encoding="utf-8")
    (base / "tests" / "evals" / "skill_golden_eval_set.json").write_text('{"cases": []}', encoding="utf-8")
    (base / "tests" / "holdout" / "ho.py").write_text("val = 1\nassert val == 1\n", encoding="utf-8")
    (base / "scripts" / "gov_mod.py").write_text("G = 1\n", encoding="utf-8")
    (base / "nk_tracking" / "oracle_holdout" / "ho.json").write_text('{"k": 1}', encoding="utf-8")
    (base / "DECISIONS.md").write_text("## ADR-012: Accepted\n- status: ACCEPTED\n## ADR-0012: Accepted\n- status: ACCEPTED\n", encoding="utf-8")


@pytest.mark.parametrize(
    ("sb_code", "expected_tag"),
    [
        ("def test_a(:\n", "holdout_ast_syntax_error_sb"),
        ("def helper():\n    return 1\n", "holdout_ast_deleted_test"),
        ("import pytest\n@pytest.mark.skip\ndef test_a():\n    x = 2\n    assert x == 2\n", "holdout_ast_skip_or_xfail_added"),
        ("import pytest\ndef test_a():\n    pytest.skip('later')\n    x = 2\n    assert x == 2\n", "holdout_ast_skip_or_xfail_added"),
        ("def test_a():\n    pass\n", "holdout_ast_empty_test_body"),
        ("def test_a():\n    assert True\n", "holdout_ast_tautological_assert"),
        ("def test_a():\n    x = 1\n    assert x == x\n", "holdout_ast_tautological_assert"),
        ("def test_a():\n    x = 2\n    assert x > 0\n", "holdout_ast_assert_reduction"),
    ],
)
def test_holdout_ast_anti_weakening_blocks_mutations(sb_code: str, expected_tag: str) -> None:
    """Verifica tutte le regole anti-indebolimento AST su test sovrascritti."""
    prod_code = "def test_a():\n    x = 2\n    assert x > 0\n    assert x == 2\n"
    errs = holdout_ast_guard.compare_test_file_anti_weakening(prod_code, sb_code, "tests/test_a.py")
    assert any(expected_tag in e for e in errs)


def test_holdout_external_app_not_applicable_and_ast_anti_weakening_e2e(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """Verifica NOT_APPLICABLE_EXTERNAL_APP e policy 3-tier per-lock in verify_sandbox_holdouts."""
    _ = isolated_ex06_root
    prod_code = "def test_a():\n    x = 2\n    assert x > 0\n    assert x == 2\n"
    red_sb = "# nk-assert-reduction: ADR-009\ndef test_a():\n    x = 2\n    if x < 0:\n        raise ValueError()\n"
    assert any("holdout_ast_assert_reduction" in e for e in holdout_ast_guard.compare_test_file_anti_weakening(prod_code, red_sb, "tests/test_a.py"))

    ext_prod, ext_sb = tmp_path / "ext_prod", tmp_path / "ext_sb"
    (ext_prod / "frontend").mkdir(parents=True)
    (ext_prod / "src").mkdir(parents=True)
    (ext_sb / "src").mkdir(parents=True)
    ext_res = holdout_verify.verify_sandbox_holdouts(ext_prod, ext_sb, "evaluator", [], [])
    assert (ext_res["status"], ext_res["passed"], ext_res["verified_locked_count"]) == ("NOT_APPLICABLE_EXTERNAL_APP", True, 0)

    prod, sb = tmp_path / "prod", tmp_path / "sb"
    prod_test = "def test_a():\n    val = 2\n    assert val > 0\n    assert val == 2\n"
    _write_locked_tree(prod, prod_test)
    _write_locked_tree(sb, prod_test)
    ora_map = {r: compute_lf_sha256(prod / "tests" / r) for r in ("test_sample.py", "conftest.py", "evals/skill_golden_eval_set.json", "holdout/ho.py")}
    ho_map = {"ho.py": compute_lf_sha256(prod / "tests" / "holdout" / "ho.py")}
    gov_map = {"gov_mod.py": compute_lf_sha256(prod / "scripts" / "gov_mod.py")}
    for base in (prod, sb):
        (base / "nk_tracking" / "oracle_lock.json").write_text(json.dumps({"target": "tests", "files": ora_map, "combined_sha256": compute_combined_sha256(ora_map)}), encoding="utf-8")
        (base / "nk_tracking" / "oracle_lock_holdout.json").write_text(json.dumps({"target": "tests/holdout", "files": ho_map, "combined_sha256": compute_combined_sha256(ho_map)}), encoding="utf-8")
        (base / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"target": "scripts", "files": gov_map, "combined_sha256": compute_combined_sha256(gov_map)}), encoding="utf-8")

    write_governance_lock_seal(prod, prod / "nk_tracking" / "governance_lock.json")

    (sb / "tests" / "test_sample.py").write_text("# nk-assert-reduction: ADR-012\ndef test_a():\n    val = 3\n    assert val == 3\n", encoding="utf-8")
    assert holdout_verify.verify_sandbox_holdouts(prod, sb, "evaluator", ["tests/test_sample.py"], [])["passed"] is True

    (sb / "tests" / "test_sample.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    assert holdout_verify.verify_sandbox_holdouts(prod, sb, "evaluator", ["tests/test_sample.py"], [])["passed"] is False

    (sb / "tests" / "test_sample.py").write_text(prod_test, encoding="utf-8")
    assert holdout_verify.verify_sandbox_holdouts(prod, sb, "evaluator", ["tests/conftest.py"], [])["passed"] is False
    assert holdout_verify.verify_sandbox_holdouts(prod, sb, "evaluator", ["tests/holdout/ho.py"], [])["passed"] is False
    assert holdout_verify.verify_sandbox_holdouts(prod, sb, "evaluator", ["scripts/gov_mod.py"], [], allow_governance_overlay=False)["passed"] is False
    assert holdout_verify.verify_sandbox_holdouts(prod, sb, "evaluator", ["scripts/gov_mod.py"], [], allow_governance_overlay=True)["passed"] is True


def _write_lock_pair_json(prod: Path, sb: Path, name: str, payload: Dict[str, Any]) -> None:
    text = json.dumps(payload)
    (prod / "nk_tracking" / name).write_text(text, encoding="utf-8")
    (sb / "nk_tracking" / name).write_text(text, encoding="utf-8")


def test_ws1_holdout_gov_overlay_ast_bypasses_and_seal_local_gate(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[WS-1] Verifica allow_governance_overlay su ../scripts/*, blocco seal EX-06 target='.', 5 bypass AST e PreToolUse seal-local."""
    _ = isolated_ex06_root
    prod, sb = tmp_path / "prod", tmp_path / "sb"
    prod_test = "def test_a():\n    val = 2\n    assert val > 0\n    assert val == 2\n"
    _write_locked_tree(prod, prod_test)
    _write_locked_tree(sb, prod_test)
    ora_map = {r: compute_lf_sha256(prod / "tests" / r) for r in ("test_sample.py", "conftest.py", "evals/skill_golden_eval_set.json", "holdout/ho.py")}
    gov_map = {"gov_mod.py": compute_lf_sha256(prod / "scripts" / "gov_mod.py")}
    ora_gov = {**ora_map, "../scripts/gov_mod.py": gov_map["gov_mod.py"]}
    _write_lock_pair_json(prod, sb, "oracle_lock.json", {"target": "../tests", "files": ora_gov, "combined_sha256": compute_combined_sha256(ora_gov)})
    assert holdout_verify.verify_sandbox_holdouts(prod, sb, "evaluator", ["scripts/gov_mod.py"], [], allow_governance_overlay=False)["passed"] is False
    assert holdout_verify.verify_sandbox_holdouts(prod, sb, "evaluator", ["scripts/gov_mod.py"], [], allow_governance_overlay=True)["passed"] is True
    _write_lock_pair_json(prod, sb, "governance_lock.json", {"target": ".", "files": gov_map, "combined_sha256": compute_combined_sha256(gov_map)})
    assert holdout_verify.verify_sandbox_holdouts(prod, sb, "evaluator", [], [])["passed"] is False
    assert holdout_verify._resolve_lock_rel_target("oracle_lock_holdout.json", "oracle_holdout", prod, sb) == Path("nk_tracking/oracle_holdout")
    assert _build_cli_parser().parse_args(["--verify-holdout", "--allow-governance-overlay"]).allow_governance_overlay is True
    assert holdout_ast_guard.compare_test_file_anti_weakening(_PROD_A, "# nk-assert-reduction: ADR-0012\ndef test_a():\n    assert x == 2\n", "tests/test_a.py", decisions_text=_DECISIONS_SAMPLE) == []
    for prod_c, sb_c, tag, dec_c in _AST_BYPASS_CASES[:6]:
        errs = holdout_ast_guard.compare_test_file_anti_weakening(prod_c, sb_c, "tests/test_a.py", decisions_text=dec_c)
        assert any(tag in e for e in errs)
    assert _classify_protected_target("", "python -B -u scripts/nk_transcript_tools.py oracle-lock seal-local --root .").get("decision") == "deny"
    assert _classify_protected_target("", "python -B -u scripts/nk_transcript_tools.py oracle-lock seal-local --lock-file nk_tracking/governance_lock.json --target scripts").get("decision") == "deny"


def test_ws1_holdout_ast_bypasses_tier2() -> None:
    """[WS-1] Verifica casi bypass AST holdout anti-weakening batch 2 (indici 6..11)."""
    for prod_c, sb_c, tag, dec_c in _AST_BYPASS_CASES[6:12]:
        errs = holdout_ast_guard.compare_test_file_anti_weakening(prod_c, sb_c, "tests/test_a.py", decisions_text=dec_c)
        assert any(tag in e for e in errs)


def test_ws1_holdout_ast_bypasses_tier3() -> None:
    """[WS-1] Verifica casi bypass AST holdout anti-weakening batch 3 (indici 12..17)."""
    for prod_c, sb_c, tag, dec_c in _AST_BYPASS_CASES[12:18]:
        errs = holdout_ast_guard.compare_test_file_anti_weakening(prod_c, sb_c, "tests/test_a.py", decisions_text=dec_c)
        assert any(tag in e for e in errs)


def test_ws1_holdout_ast_bypasses_tier4() -> None:
    """[WS-1] Verifica casi bypass AST holdout anti-weakening batch 4 (indici 18..21)."""
    for prod_c, sb_c, tag, dec_c in _AST_BYPASS_CASES[18:]:
        errs = holdout_ast_guard.compare_test_file_anti_weakening(prod_c, sb_c, "tests/test_a.py", decisions_text=dec_c)
        assert any(tag in e for e in errs)


def test_session_grant_default_scope_tightened(tmp_path: Path) -> None:
    """Verifica rimozione di .agents/, nk_tracking/, README.md, .github/workflows/, DECISIONS.md e README_IT.md dai default scope."""
    for forbidden in (".agents/", "nk_tracking/", "README.md", ".github/workflows/", "DECISIONS.md", "README_IT.md"):
        assert forbidden not in sgs._DEFAULT_SCOPE_PREFIXES
    for expected in ("nk_docs_and_setup/", "scripts/", "tests/"):
        assert expected in sgs._DEFAULT_SCOPE_PREFIXES

    key_p = tmp_path / "grant_hmac.key"
    grant = sgs.issue_session_grant(tmp_path, "cid_ws4b_tight", "a" * 64, "b" * 64, key_path=key_p)
    assert "DECISIONS.md" not in grant["scope_prefixes"]
    ver = sgs.verify_session_grant(tmp_path, "cid_ws4b_tight", key_path=key_p)
    assert ver["valid"] is True


def test_appsec_new_structural_rules_and_lockfiles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica nuove regole SQLi/SSRF/Unprotected-Route, pnpm/yarn audit e TOOL_MISSING onesto."""
    proj = tmp_path / "poly_app"
    (proj / "backend").mkdir(parents=True)
    (proj / "frontend").mkdir(parents=True)
    (proj / "backend" / "routes.py").write_text(
        "def bad_sql(cur, uid):\n"
        "    cur.execute(f'SELECT * FROM items WHERE id={uid}')\n"
        "def safe_sql(cur, uid):\n"
        "    cur.execute('SELECT * FROM items WHERE id = %s', (uid,))\n"
        "def bad_ssrf(url):\n"
        "    return requests.get(url)\n"
        "def safe_ssrf(url):\n"
        "    return requests.get(validate_url(url))\n"
        "@router.delete('/items/{item_id}')\n"
        "def del_item(item_id: int):\n"
        "    return item_id\n"
        "@router.post('/login')\n"
        "def login_route():\n"
        "    return True\n"
        "@router.post('/protected')\n"
        "def ok_route(user=Depends(get_current_user)):\n"
        "    return user\n",
        encoding="utf-8",
    )
    (proj / "frontend" / "api.ts").write_text("export async function load(u: string) { return fetch(u); }\n", encoding="utf-8")

    scan_res = appsec_engine.scan_appsec_directory(proj)
    rules = {f["rule_id"] for f in scan_res["findings"]}
    assert scan_res["passed"] is False
    assert rules == {"APPSEC-SQL-INTERPOLATION", "APPSEC-SSRF-UNVALIDATED-URL", "APPSEC-UNPROTECTED-ROUTE"}
    assert len(scan_res["findings"]) == 4

    (proj / "package.json").write_text('{"name":"fe"}', encoding="utf-8")
    (proj / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    pnpm_ok = appsec_engine.run_npm_audit_safe(proj, run_sub_fn=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, '{"metadata":{"vulnerabilities":{"high":0,"critical":0}}}', ""))
    assert (pnpm_ok["status"], pnpm_ok["passed"]) == ("PASS", True)

    monkeypatch.setenv("PATH", str(tmp_path / "empty_bin"))
    pnpm_miss = appsec_engine.run_npm_audit_safe(proj)
    assert (pnpm_miss["status"], pnpm_miss["passed"]) == ("TOOL_MISSING", None)

    (proj / "pnpm-lock.yaml").unlink()
    (proj / "yarn.lock").write_text("# yarn lockfile v1\n", encoding="utf-8")
    yarn_ndjson = '{"type":"auditAdvisory","data":{}}\n{"type":"auditSummary","data":{"vulnerabilities":{"high":1,"critical":0}}}\n'
    yarn_fail = appsec_engine.run_npm_audit_safe(proj, run_sub_fn=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 1, yarn_ndjson, ""))
    assert (yarn_fail["status"], yarn_fail["passed"], yarn_fail["high_or_critical"]) == ("FAIL", False, 1)


def test_honest_appsec_and_wired_polyglot_e2e(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica 3-state AppSec, run_polyglot_lint_suite e CLI --appsec/--polyglot-lint/--strict-appsec."""
    ws = tmp_path / "clean_poly"
    (ws / "backend").mkdir(parents=True)
    (ws / "frontend").mkdir(parents=True)
    (ws / "backend" / "svc.py").write_text("def ping() -> int:\n    return 1\n", encoding="utf-8")
    (ws / "frontend" / "index.ts").write_text("export const ok: number = 1;\n", encoding="utf-8")
    (ws / "package.json").write_text('{"name":"clean"}', encoding="utf-8")

    monkeypatch.setenv("PATH", str(tmp_path / "no_tools"))
    ext_miss = appsec_engine.run_external_appsec_scanners(ws)
    assert (ext_miss["status"], ext_miss["passed"], ext_miss["tools"]["bandit"]["status"]) == ("UNVERIFIED", None, "TOOL_MISSING")

    poly_miss = polyglot_adapters.run_polyglot_lint_suite(ws)
    poly_strict = polyglot_adapters.run_polyglot_lint_suite(ws, strict=True)
    assert (poly_miss["status"], poly_miss["passed"], poly_strict["status"], poly_strict["passed"]) == ("UNVERIFIED", None, "FAIL", False)

    pass_map: Dict[str, Any] = {
        "bandit": '{"results": []}',
        "semgrep": '{"results": []}',
        "gitleaks": "[]",
        "pip-audit": '{"dependencies": []}',
    }
    ext_ok = appsec_engine.run_external_appsec_scanners(
        ws, run_sub_fn=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, pass_map.get(Path(cmd[0]).name, "{}"), ""),
    )
    assert (ext_ok["status"], ext_ok["passed"]) == ("PASS", True)

    ast_mod = load_nk_script_module("ast_guard_validator")
    rc_unv, out_unv, _ = call_script_main_captured(ast_mod, ["--target", str(ws), "--appsec", "--polyglot-lint", "--json"])
    rep_unv = json.loads(out_unv)
    assert (rc_unv, rep_unv["passed"]) == (0, None)
    assert (rep_unv["appsec"]["status"], rep_unv["polyglot_lint"]["status"]) == ("UNVERIFIED", "UNVERIFIED")

    rc_str, out_str, _ = call_script_main_captured(ast_mod, ["--target", str(ws), "--appsec", "--polyglot-lint", "--strict-appsec", "--json"])
    rep_str = json.loads(out_str)
    assert (rc_str, rep_str["passed"]) == (1, False)


def test_ws6a_tri_state_strict_ci_dast_port_and_tool_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica PASS_WITH_UNVERIFIED, --strict-ci FAIL, TOOL_MISSING, {NK_DAST_PORT} e guards_ratchet."""
    from _internal.dast_sandbox_runner import e2e_and_audit as dast_ea
    from _internal.win32_2pc_engine import guards_ratchet as gr

    ws = tmp_path / "tri_app"
    (ws / "backend").mkdir(parents=True)
    (ws / "frontend").mkdir(parents=True)
    (ws / "backend" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "frontend" / "ok.ts").write_text("export const x = 1;\n", encoding="utf-8")
    (ws / "package.json").write_text('{"name":"tri"}', encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path / "no_tools"))

    app_scan = appsec_engine.run_appsec_scan(ws, run_npm_audit=False)
    poly_scan = polyglot_adapters.run_polyglot_lint_suite(ws)
    assert (app_scan["status"], app_scan.get("reason")) == ("UNVERIFIED", "TOOL_MISSING")
    assert (poly_scan["status"], poly_scan.get("reason")) == ("UNVERIFIED", "TOOL_MISSING")
    assert appsec_engine.scan_appsec_directory(tmp_path / "missing_dir")["reason"] == "0_TARGETS"

    assert _build_cli_parser().parse_args(["--strict-ci"]).strict_ci is True
    assert dast_ea._resolve_browser_target_url({"NK_DAST_BROWSER_URL": "http://127.0.0.1:{NK_DAST_PORT}/ui"}, "18421") == "http://127.0.0.1:18421/ui"
    monkeypatch.setenv("NK_DAST_BROWSER_URL", "http://127.0.0.1:{NK_DAST_PORT}/app")
    env_p = dast_ea._build_shadow_probe_env(lambda: {"NK_DAST_BROWSER_URL": os.environ["NK_DAST_BROWSER_URL"]}, str(tmp_path), ws, repo_root=ws)
    assert env_p["NK_DAST_BROWSER_URL"] == f"http://127.0.0.1:{env_p['NK_DAST_PORT']}/app"

    rep_unv: Dict[str, Any] = {"status": "PASS_WITH_UNVERIFIED", "passed": True}
    gr._assert_sandbox_report_payload_valid(rep_unv, strict_ci=False)
    with pytest.raises(gr.TwoPhaseCommitError):
        gr._assert_sandbox_report_payload_valid(rep_unv, strict_ci=True)
