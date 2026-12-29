# -*- coding: utf-8 -*-
# [ROLE]: Domain unit tests for scoped pip-audit, mypy, code_shape, and JS part filtering.
"""Domain suite: P0-1 SARIF normalizer scoping (pip-audit, mypy, code_shape, *_part.js)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, List

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_verify_engine import sarif_normalizer as sn


def _non_decl_py(lines: int) -> str:
    return "for _i in range(1):\n    pass\n" + "".join(f"V_{i} = {i}\n" for i in range(lines - 2))


@pytest.mark.fast
def test_pip_audit_skipped_when_files_has_no_manifest_and_scoped_with_r(tmp_path: Path) -> None:
    """pip-audit is SKIPPED when files lacks manifests and uses -r <manifest> when present."""
    (tmp_path / "requirements.txt").write_text("fastapi==0.115.0\n", encoding="utf-8")
    (tmp_path / "requirements-dev.txt").write_text("pytest==8.3.0\n", encoding="utf-8")
    (tmp_path / "src_app").mkdir()
    app_py = tmp_path / "src_app" / "main.py"
    app_py.write_text("VALUE = 1\n", encoding="utf-8")

    # Root has requirements.txt, yet files=[src_app/main.py] must SKIP pip-audit.
    specs_no_man, _, _ = sn._build_cli_specs(tmp_path, ["src_app/main.py"], [app_py])
    assert specs_no_man["pip-audit"] is None

    # Passing requirements.txt invokes pip-audit -r <path> --format json.
    specs_req, _, _ = sn._build_cli_specs(
        tmp_path, ["src_app/main.py", "requirements.txt"], [app_py]
    )
    assert specs_req["pip-audit"] == [
        "pip-audit",
        "-r",
        str((tmp_path / "requirements.txt").resolve()),
        "--format",
        "json",
    ]

    # Passing requirements-dev.txt also uses -r <path>.
    specs_dev, _, _ = sn._build_cli_specs(tmp_path, ["requirements-dev.txt"], [])
    assert specs_dev["pip-audit"] == [
        "pip-audit",
        "-r",
        str((tmp_path / "requirements-dev.txt").resolve()),
        "--format",
        "json",
    ]

    # Passing pyproject.toml with deps runs pip-audit; zero-dep pyproject.toml skips.
    pp = tmp_path / "pyproject.toml"
    pp.write_text('[project]\nname = "demo"\ndependencies = []\n', encoding="utf-8")
    specs_zero, _, _ = sn._build_cli_specs(tmp_path, ["pyproject.toml"], [])
    assert specs_zero["pip-audit"] is None
    pp.write_text('[project]\nname = "demo"\ndependencies = ["httpx>=0.27"]\n', encoding="utf-8")
    specs_dep, _, _ = sn._build_cli_specs(tmp_path, ["pyproject.toml"], [])
    assert specs_dep["pip-audit"] == ["pip-audit", "--format", "json"]

    # Lockfiles (poetry.lock / uv.lock / pdm.lock / Pipfile.lock / setup.py) trigger pip-audit.
    for lock_name in ("poetry.lock", "uv.lock", "pdm.lock", "Pipfile.lock", "setup.py"):
        (tmp_path / lock_name).write_text("# lock\n", encoding="utf-8")
        specs_lk, _, _ = sn._build_cli_specs(tmp_path, [lock_name], [])
        assert specs_lk["pip-audit"] == ["pip-audit", "--format", "json"], lock_name

    # Unscoped audit (files=None) still detects root manifests.
    specs_all, _, _ = sn._build_cli_specs(tmp_path, None, [app_py])
    assert specs_all["pip-audit"] == ["pip-audit", "--format", "json"]


def _make_fake_sarif_runner(mypy_stdout: str, seen_cmds: List[List[str]]) -> Any:
    def _runner(cmd: List[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        seen_cmds.append(list(cmd))
        exe = Path(cmd[0]).name.lower()
        if "mypy" in exe:
            return subprocess.CompletedProcess(cmd, 1, mypy_stdout, "")
        if "ruff" in exe or "gitleaks" in exe:
            return subprocess.CompletedProcess(cmd, 0, "[]", "")
        if "bandit" in exe:
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"results": []}), "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    return _runner


def _fake_py_which(name: str) -> str | None:
    return name if name in ("ruff", "mypy", "bandit", "gitleaks") else None


@pytest.mark.fast
def test_mypy_single_file_adds_follow_imports_silent_and_filters_out_of_scope(
    tmp_path: Path,
) -> None:
    """When len(files) == 1, mypy gets --follow-imports=silent AND filters out-of-scope errors."""
    (tmp_path / "src_app").mkdir()
    target_py = tmp_path / "src_app" / "target.py"
    other_py = tmp_path / "src_app" / "other.py"
    target_py.write_text("X: int = 1\n", encoding="utf-8")
    other_py.write_text("Y: int = 'bad'\n", encoding="utf-8")

    specs_one, _, gl_one = sn._build_cli_specs(tmp_path, ["src_app/target.py"], [target_py])
    assert gl_one is None
    assert specs_one["mypy"] is not None
    assert "--follow-imports=silent" in specs_one["mypy"]

    specs_all, _, _ = sn._build_cli_specs(tmp_path, None, [target_py])
    assert specs_all["mypy"] is not None
    assert "--follow-imports=silent" not in specs_all["mypy"]

    seen_cmds: List[List[str]] = []
    out_other = "src_app/other.py:1:10: error: Incompatible types [assignment]\n"
    res = sn.run_deterministic_sarif_audit(
        tmp_path,
        files=["src_app/target.py"],
        run_sub_fn=_make_fake_sarif_runner(out_other, seen_cmds),
        which_fn=_fake_py_which,
    )
    mypy_cmds = [c for c in seen_cmds if Path(c[0]).name.lower() == "mypy"]
    assert len(mypy_cmds) == 1
    assert "--follow-imports=silent" in mypy_cmds[0]
    assert res["tool_statuses"]["mypy"] == "PASS"
    assert res["tool_statuses"]["pip-audit"] == "SKIPPED"
    assert [f for f in res["findings"] if f["tool"] == "mypy"] == []


@pytest.mark.fast
def test_mypy_single_file_still_reports_in_scope_error(tmp_path: Path) -> None:
    """When len(files) == 1, in-scope mypy errors remain FAIL while out-of-scope are filtered."""
    (tmp_path / "src_app").mkdir()
    (tmp_path / "src_app" / "target.py").write_text("X: int = 'bad'\n", encoding="utf-8")
    mixed_out = (
        "src_app/other.py:1:10: error: Out of scope [assignment]\n"
        "src_app/target.py:1:10: error: In scope [assignment]\n"
    )
    res_in = sn.run_deterministic_sarif_audit(
        tmp_path,
        files=["src_app/target.py"],
        run_sub_fn=_make_fake_sarif_runner(mixed_out, []),
        which_fn=_fake_py_which,
    )
    mypy_f = [f for f in res_in["findings"] if f["tool"] == "mypy"]
    assert res_in["tool_statuses"]["mypy"] == "FAIL"
    assert len(mypy_f) == 1
    assert mypy_f[0]["file"] == "src_app/target.py"


@pytest.mark.fast
def test_code_shape_guard_skips_app_repo_deep_module_or_missing_policy(tmp_path: Path) -> None:
    """app-repo skips _run_code_shape_guard when NK-DeepModule-v1 or policy missing."""
    # Case 1: app-repo without nk_genome/configs/code_shape_policy.json
    app_no_pol = tmp_path / "app_no_pol"
    (app_no_pol / "src_app").mkdir(parents=True)
    (app_no_pol / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "crm"}\n', encoding="utf-8"
    )
    big_py = app_no_pol / "src_app" / "router.py"
    big_py.write_text(_non_decl_py(480), encoding="utf-8")
    assert sn._run_code_shape_guard(app_no_pol, [(big_py, "", big_py.read_text("utf-8"))]) == []

    # Case 2: app-repo WITH code_shape_policy.json AND arch_baseline policy == NK-DeepModule-v1
    (app_no_pol / "nk_genome" / "configs").mkdir(parents=True)
    (app_no_pol / "nk_genome" / "configs" / "code_shape_policy.json").write_text(
        '{"schema_version": "nk-code-shape-v3.1", "profiles": {}}\n', encoding="utf-8"
    )
    (app_no_pol / "nk_tracking").mkdir(parents=True)
    (app_no_pol / "nk_tracking" / "arch_baseline.json").write_text(
        json.dumps({"policy": "NK-DeepModule-v1", "files": {}}), encoding="utf-8"
    )
    assert sn._run_code_shape_guard(app_no_pol, [(big_py, "", big_py.read_text("utf-8"))]) == []

    # Case 3: app-repo WITH code_shape_policy.json (hard_file_cap_enforced=true) enforces.
    (app_no_pol / "nk_genome" / "configs" / "code_shape_policy.json").write_text(
        json.dumps(
            {
                "schema_version": "nk-code-shape-v4.0",
                "profiles": {"app-repo-fullstack": {"hard_file_cap_enforced": {"value": True}}},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (app_no_pol / "nk_tracking" / "arch_baseline.json").write_text(
        json.dumps({"policy": "nk-code-shape-v4.0", "files": {}}), encoding="utf-8"
    )
    big_py.write_text(_non_decl_py(805), encoding="utf-8")
    enforced = sn._run_code_shape_guard(app_no_pol, [(big_py, "", big_py.read_text("utf-8"))])
    assert any(f["rule_id"] == "CS-MAX-LINES" for f in enforced)

    # Case 4: control-plane never skips even without code_shape_policy.json
    cp_root = tmp_path / "cp_repo"
    (cp_root / "scripts").mkdir(parents=True)
    (cp_root / "nk_genome").mkdir(parents=True)
    huge_cp = cp_root / "scripts" / "huge.py"
    huge_cp.write_text(_non_decl_py(765), encoding="utf-8")
    cp_f = sn._run_code_shape_guard(cp_root, [(huge_cp, "", huge_cp.read_text("utf-8"))])
    assert any(f["rule_id"] == "CS-MAX-LINES" for f in cp_f)


@pytest.mark.fast
def test_code_shape_guard_v31_app_custom_baseline_and_safety(tmp_path: Path) -> None:
    """v3.1 app-repo enforces without policy file, uses code_shape.baseline, blocks traversal."""
    from _internal.nk_common.code_shape import generate_baseline
    from _internal.nk_verify_engine import sarif_scoping as sc

    app = tmp_path / "v31_app"
    (app / "src_app").mkdir(parents=True)
    (app / "nk_tracking").mkdir(parents=True)
    proj_fp = app / "nk_project.json"
    proj_fp.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "name": "v31_demo",
                "code_shape": {
                    "schema_version": "nk-code-shape-v3.1",
                    "baseline": "code_shape_baseline.json",
                },
            }
        ),
        encoding="utf-8",
    )
    (app / "nk_tracking" / "arch_baseline.json").write_text(
        json.dumps({"policy": "NK-DeepModule-v1", "files": {}}), encoding="utf-8"
    )
    router_py = app / "src_app" / "router.py"
    router_py.write_text(_non_decl_py(480) + "a = 1; b = 2\n", encoding="utf-8")

    # Without code_shape_policy.json and before baseline: anti-golfing enforced.
    regs_init = sn._run_code_shape_guard(app, [(router_py, "", router_py.read_text("utf-8"))])
    assert any(f["rule_id"] == "QD-INDENT-GOLFING" for f in regs_init)

    # Grandfathered in code_shape_baseline.json -> clean PASS.
    bl_doc = generate_baseline(app, profile="app-repo-fullstack", scan_dirs=("src_app",))
    (app / "code_shape_baseline.json").write_text(json.dumps(bl_doc), encoding="utf-8")
    assert sn._run_code_shape_guard(app, [(router_py, "", router_py.read_text("utf-8"))]) == []

    # Growing past grandfathered baseline -> FAIL.
    router_py.write_text(_non_decl_py(480) + "a = 1; b = 2\nc = 3; d = 4\n", encoding="utf-8")
    regs_grow = sn._run_code_shape_guard(app, [(router_py, "", router_py.read_text("utf-8"))])
    assert any(f["rule_id"] == "QD-INDENT-GOLFING" for f in regs_grow)

    # v3.1 app without baseline falls back to legacy v1 arch_baseline treated as {}.
    proj_fp.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "name": "v31_demo",
                "code_shape": {"schema_version": "nk-code-shape-v3.1"},
            }
        ),
        encoding="utf-8",
    )
    regs_v1_ign = sn._run_code_shape_guard(app, [(router_py, "", router_py.read_text("utf-8"))])
    assert any(f["rule_id"] == "QD-INDENT-GOLFING" for f in regs_v1_ign)

    # Traversal baselines are strictly blocked and never read.
    outside = tmp_path / "escape.json"
    outside.write_text(json.dumps(bl_doc), encoding="utf-8")
    for bad_rel in (
        "../escape.json",
        "./code_shape_baseline.json",
        "C:/x.json",
        "/a.json",
        "a/",
        "nk_tracking/arch_baseline.json.",
        "nk_tracking/.. /x.json",
    ):
        assert sc.normalize_safe_baseline_rel(bad_rel) is None
        proj_fp.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "code_shape": {"schema_version": "nk-code-shape-v3.1", "baseline": bad_rel},
                }
            ),
            encoding="utf-8",
        )
        assert sc.resolve_code_shape_baseline_path(app) is None
    assert sc.normalize_safe_baseline_rel("bad\x00.json") is None


@pytest.mark.fast
def test_code_shape_guard_reparse_never_skips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reparse tampering on nk_project.json or code_shape_policy.json never skips enforcement."""
    from _internal.nk_verify_engine import sarif_scoping as sc

    app = tmp_path / "reparse_app"
    (app / "nk_genome" / "configs").mkdir(parents=True)
    (app / "nk_project.json").write_text('{"schema_version": 1, "name": "demo"}', encoding="utf-8")
    (app / "nk_genome" / "configs" / "code_shape_policy.json").write_text(
        '{"schema_version": "nk-code-shape-v3.1", "profiles": {}}', encoding="utf-8"
    )
    assert sc.should_skip_code_shape(app, "generic", {}) is True
    with monkeypatch.context() as mp:
        mp.setattr(sc, "is_reparse_entry", lambda p: Path(p).name == "nk_project.json")
        assert sc.should_skip_code_shape(app, "app-repo", {}) is False
        assert sc.should_skip_code_shape(app, "generic", {}) is False
    with monkeypatch.context() as mp:
        mp.setattr(sc, "is_reparse_entry", lambda p: Path(p).name == "code_shape_policy.json")
        assert sc.should_skip_code_shape(app, "app-repo", {}) is False
        assert sc.should_skip_code_shape(app, "generic", {}) is False

    # Corrupt JSON or missing schema_version on nk_project.json never skips generic enforcement.
    proj_fp = app / "nk_project.json"
    proj_fp.write_text("{bad", encoding="utf-8")
    assert sc.should_skip_code_shape(app, "generic", {}) is False
    proj_fp.write_text('{"name": "demo"}', encoding="utf-8")
    assert sc.should_skip_code_shape(app, "generic", {}) is False

    # Reparse point on code_shape.baseline is blocked.
    proj_fp.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "code_shape": {
                    "schema_version": "nk-code-shape-v3.1",
                    "baseline": "code_shape_baseline.json",
                },
            }
        ),
        encoding="utf-8",
    )
    (app / "src_app").mkdir(parents=True)
    router_py = app / "src_app" / "router.py"
    router_py.write_text(_non_decl_py(480) + "a = 1; b = 2\n", encoding="utf-8")
    monkeypatch.setattr(
        sc, "is_reparse_entry", lambda p: Path(p).name == "code_shape_baseline.json"
    )
    assert sc.resolve_code_shape_baseline_path(app) is None
    regs_rep = sn._run_code_shape_guard(app, [(router_py, "", router_py.read_text("utf-8"))])
    assert any(f["rule_id"] == "QD-INDENT-GOLFING" for f in regs_rep)


@pytest.mark.fast
def test_node_check_fallback_skips_bundle_part_js_only_with_asset_builder(tmp_path: Path) -> None:
    """*_part.js under assets/modules/ is skipped when build_assets/build_platform_assets exists."""
    for idx, builder_rel in enumerate(
        ("scripts/build_assets.py", "scripts/build_platform_assets.py")
    ):
        repo = tmp_path / f"repo_b_{idx}"
        (repo / "scripts").mkdir(parents=True)
        (repo / builder_rel).write_text("# builder\n", encoding="utf-8")
        mod_dir = repo / "src_app" / "ui" / "assets" / "modules"
        mod_dir.mkdir(parents=True)
        part_js = mod_dir / "04_crm_part.js"
        part_js.write_text("  return x + 1;\n}\n", encoding="utf-8")
        bundle_js = repo / "src_app" / "ui" / "assets" / "bundle.js"
        bundle_js.write_text("const ok = 1;\n", encoding="utf-8")

        called: List[str] = []

        def _fake_node(cmd: List[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
            called.append(Path(cmd[-1]).name)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        # Part-only scope returns SKIPPED with zero node invocations.
        st_part, f_part = sn._run_node_check_fallback(
            repo,
            ["src_app/ui/assets/modules/04_crm_part.js"],
            run_sub_fn=_fake_node,
            which_fn=lambda n: "node" if n == "node" else None,
            timeout_sec=5.0,
            diagnostics={},
        )
        assert (st_part, f_part, called) == ("SKIPPED", [], [])

        # Mixed scope checks bundle.js and skips 04_crm_part.js.
        st_mix, f_mix = sn._run_node_check_fallback(
            repo,
            ["src_app/ui/assets/modules/04_crm_part.js", "src_app/ui/assets/bundle.js"],
            run_sub_fn=_fake_node,
            which_fn=lambda n: "node" if n == "node" else None,
            timeout_sec=5.0,
            diagnostics={},
        )
        assert (st_mix, f_mix, called) == ("PASS", [], ["bundle.js"])

    # Without build_assets.py / build_platform_assets.py, *_part.js IS checked by node --check.
    plain = tmp_path / "repo_no_builder"
    mod_plain = plain / "assets" / "modules"
    mod_plain.mkdir(parents=True)
    (mod_plain / "01_part.js").write_text("  return 1;\n}\n", encoding="utf-8")
    st_plain, f_plain = sn._run_node_check_fallback(
        plain,
        ["assets/modules/01_part.js"],
        run_sub_fn=lambda cmd, **_kw: subprocess.CompletedProcess(
            cmd, 1, "", "01_part.js:1\nSyntaxError: Illegal return statement"
        ),
        which_fn=lambda n: "node" if n == "node" else None,
        timeout_sec=5.0,
        diagnostics={},
    )
    assert st_plain == "FAIL" and len(f_plain) == 1 and f_plain[0]["rule_id"] == "NODE-SYNTAX"


@pytest.mark.integration
def test_sarif_scoping_pure_stdlib_isolated_import() -> None:
    """sarif_scoping and sarif_normalizer stay pure stdlib under python -I -S."""
    code = (
        "import sys; sys.path.insert(0, " + repr(str(HUB_ROOT / "scripts")) + "); "
        "import _internal.nk_verify_engine.sarif_scoping as sc; "
        "import _internal.nk_verify_engine.sarif_normalizer as sn; "
        "assert callable(sc.build_pip_audit_cmd) and callable(sn.run_deterministic_sarif_audit); "
        "assert callable(sc.resolve_code_shape_baseline_path) "
        "and callable(sc.is_v31_app_project) and callable(sc.is_legacy_v1_baseline); "
        "assert 'pydantic' not in sys.modules; print('SARIF_SCOPING_STDLIB_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", code],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0 and proc.stdout.strip() == "SARIF_SCOPING_STDLIB_OK", proc.stderr


@pytest.mark.fast
def test_sarif_parsers_mixed_out_of_scope_and_corrupt_stays_unverified(tmp_path: Path) -> None:
    """Scoped rc=1 output with valid out-of-scope dict + corrupt row never flips to PASS."""
    from types import SimpleNamespace

    from _internal.nk_verify_engine import sarif_parsers as sp

    ruff_mix = '[{"code":"E1","filename":"other.py","location":{"row":1},"message":"m"},"bad"]'
    bandit_mix = '{"results":[{"test_id":"B1","filename":"other.py","line_number":1},"bad"]}'
    gitleaks_mix = '[{"RuleID":"R1","File":"other.py","StartLine":1},"bad"]'
    pip_mix = '{"dependencies":[{"name":"p","vulns":[{"id":"V1"},"bad"]}]}'
    eslint_mix = '[{"filePath":"other.js","messages":[{"ruleId":"r","line":1,"severity":2},"bad"]}]'
    for fn, payload in (
        (sp._parse_ruff, ruff_mix),
        (sp._parse_bandit, bandit_mix),
        (sp._parse_gitleaks, gitleaks_mix),
        (sp._parse_pip_audit, pip_mix),
        (sp._parse_eslint, eslint_mix),
    ):
        assert fn(1, payload, tmp_path) == ("UNVERIFIED", [])

    st_scoped, items_scoped = sn._run_cli_tool(
        "ruff",
        ["ruff"],
        tmp_path,
        which_fn=lambda _t: "ruff",
        allowed_rel_filter={"target.py"},
        run_sub_fn=lambda *_a, **_kw: SimpleNamespace(returncode=1, stdout=ruff_mix, stderr=""),
    )
    assert (st_scoped, items_scoped) == ("UNVERIFIED", [])


@pytest.mark.fast
def test_sarif_parsers_sn_attr_respects_direct_parser_patch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Direct monkeypatches on sarif_parsers are not shadowed by loaded sarif_normalizer."""
    from _internal.nk_verify_engine import sarif_parsers as sp

    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["httpx"]\n', encoding="utf-8"
    )
    (tmp_path / "nk_tracking").mkdir()
    (tmp_path / "nk_tracking" / "oracle_lock.json").write_text('{"files":{}}', encoding="utf-8")
    monkeypatch.setattr(sp, "_pyproject_has_deps", lambda _p: False)
    monkeypatch.setattr(sp, "is_reparse_entry", lambda _p: True)
    assert sp._has_py_deps_manifest(tmp_path) is False
    assert sp._read_lock_files_map(tmp_path, "nk_tracking/oracle_lock.json") is None
