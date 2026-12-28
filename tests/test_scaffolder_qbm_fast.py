# -*- coding: utf-8 -*-
"""Domain suite: QBM Schema v5.0, scaffolder code-shape self-propagation, layout & mutation gate."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

_FILE_ROOT = Path(__file__).resolve().parent.parent
_PARTS_LOW = [part.lower() for part in _FILE_ROOT.parts]
HUB_ROOT = (
    Path(*_FILE_ROOT.parts[: _PARTS_LOW.index(".staging")])
    if ".staging" in _PARTS_LOW
    else _FILE_ROOT
)
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))
if _FILE_ROOT != HUB_ROOT:
    import importlib

    from _internal.nk_common import init_nk_facade

    init_nk_facade(
        str(_FILE_ROOT / "scripts" / "external_project_scaffolder.py"),
        pkg="external_project_scaffolder",
    )
    _eps_pkg = importlib.import_module("_internal.external_project_scaffolder")
    _eps_tpl = importlib.import_module("_internal.external_project_scaffolder.templates")
    for _sym in _eps_tpl.__all__:
        if hasattr(_eps_pkg, _sym):
            setattr(_eps_pkg, _sym, getattr(_eps_tpl, _sym))

from _internal.nk_common.project_layout import resolve_project_layout
from _internal.quality_baseline_manager import cli as qbm_cli
from _internal.quality_baseline_manager import profile_bounds, ratchet_core
from quality_baseline_manager import check_baseline_compliance


def _sha256_lf_file(path: Path) -> str:
    raw = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(raw).hexdigest()


@pytest.mark.fast
def test_qbm_v5_profile_bounds_drop_995_and_monkeypatch() -> None:
    b = profile_bounds.get_profile_bounds("hub_lean", "5.0")
    assert b["tests_floor"] == 1
    assert b["monkeypatch_density_mandatory"] is False
    assert b["diff_line_coverage_floor"] == 80.0
    assert b["diff_branch_coverage_floor"] == 75.0
    assert "monkeypatch_density" not in b["required_keys"]
    assert "total_golden_tests" not in b["required_keys"]
    assert ratchet_core._resolve_write_schema_version((5, 0)) == "5.0"


@pytest.mark.fast
def test_qbm_v5_allows_compacted_test_count_and_enforces_diff_cov(tmp_path: Path) -> None:
    bl_p = tmp_path / "quality_baseline.json"
    bl_p.write_text(
        json.dumps(
            {
                "schema_version": "5.0",
                "project_profile": "hub_lean",
                "metrics": {
                    "unit_tests_total": {
                        "value": 1225,
                        "threshold_min": 1,
                        "direction": "higher_is_better",
                    },
                    "unit_tests_passed": {
                        "value": 1225,
                        "threshold_min": 1,
                        "direction": "higher_is_better",
                    },
                    "unit_tests_pass_pct": {
                        "value": 100.0,
                        "threshold_min": 100.0,
                        "direction": "higher_is_better",
                    },
                    "pass_rate_pct": {
                        "value": 100.0,
                        "threshold_min": 100.0,
                        "direction": "higher_is_better",
                    },
                    "failed_tests": {
                        "value": 0,
                        "threshold_max": 0,
                        "direction": "lower_is_better",
                    },
                    "tests_skipped": {
                        "value": 0,
                        "threshold_max": 0,
                        "direction": "lower_is_better",
                    },
                    "sast_critical_violations": {
                        "value": 0,
                        "threshold_max": 0,
                        "direction": "lower_is_better",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    base_m = {
        "unit_tests_total": 200,
        "unit_tests_passed": 200,
        "unit_tests_pass_pct": 100.0,
        "pass_rate_pct": 100.0,
        "failed_tests": 0,
        "tests_skipped": 0,
        "sast_critical_violations": 0,
    }
    assert check_baseline_compliance(str(bl_p), base_m)["verdict"] == "PASS"
    res_ok = check_baseline_compliance(
        str(bl_p), {**base_m, "diff_line_coverage_pct": 85.0, "diff_branch_coverage_pct": 78.0}
    )
    assert res_ok["verdict"] == "PASS", res_ok
    res_bad = check_baseline_compliance(
        str(bl_p), {**base_m, "diff_line_coverage_pct": 60.0, "diff_branch_coverage_pct": 50.0}
    )
    assert res_bad["verdict"] == "FAIL"
    bad_metrics = {r["metric"] for r in res_bad["regressions"]}
    assert "diff_line_coverage_pct" in bad_metrics and "diff_branch_coverage_pct" in bad_metrics


@pytest.mark.fast
def test_qbm_cli_skips_duplicate_base_duration() -> None:
    assert qbm_cli._should_measure_base_duration("update") is False
    assert qbm_cli._should_measure_base_duration("recalibrate") is False


@pytest.mark.fast
def test_project_layout_detects_hub_and_external(tmp_path: Path) -> None:
    hub_layout = resolve_project_layout(HUB_ROOT)
    assert hub_layout["is_external_app"] is False
    (tmp_path / "src_app").mkdir()
    ext_layout = resolve_project_layout(tmp_path)
    assert ext_layout["is_external_app"] is True


@pytest.mark.fast
def test_external_project_scaffolder_and_mutation_gate_behavioral(tmp_path: Path) -> None:
    import ast
    from _internal import builder_mutation_gate as bmg
    from _internal import external_project_scaffolder as eps

    dirs, files_map, init_targets = eps.build_template_spec(
        "DemoApp", tmp_path / "demo", template="python"
    )
    assert "src" in dirs and "tests" in dirs and "tools" in dirs
    assert {".agents/rules", ".agents/hooks", ".agents/workflows"} <= set(dirs)
    assert "nk_project.json" in files_map and "nk_tracking/quality_baseline.json" in files_map
    assert "src/__init__.py" in init_targets
    pentad = eps.build_pentad_genome_templates("DemoApp")
    assert set(pentad) == {
        "concept_map.md",
        "structural_tree.md",
        "implementation_plan.md",
        "repo_map.md",
        "PATCH_NOTES.md",
    }
    with pytest.raises(ValueError):
        eps.build_template_spec("Bad", tmp_path / "bad", template="cobol")

    cmp_node = ast.parse("x == 1", mode="eval").body
    assert bmg.match_operator_for_node(cmp_node, None) == "ComparisonFlip"
    mutated = bmg.apply_node_mutation(cmp_node, "ComparisonFlip")
    assert mutated == "x != 1"
    path_div = ast.parse("root / 'file.py'", mode="eval").body
    assert isinstance(path_div, ast.BinOp) and bmg.is_path_div_binop(path_div) is True
    assert bmg.match_operator_for_node(path_div, None) is None


def _assert_agents_governance_map(files: dict[str, str]) -> None:
    for req_f in (
        "ruff.toml",
        ".editorconfig",
        ".dockerignore",
        ".agents/AGENTS.md",
        ".agents/hooks.json",
        ".agents/hooks/code_shape_advisory.py",
        ".agents/rules/code_shape_and_hygiene.md",
        ".agents/workflows/validate.md",
        "nk_tracking/arch_baseline.json",
        "tools/nk_code_shape.py",
        "tools/nk_code_shape_metrics.py",
    ):
        assert req_f in files, f"Missing {req_f}"
    agents_b = files[".agents/AGENTS.md"].encode("utf-8")
    assert len(agents_b) < 1536
    assert "NK-CodeShape-v4.0" in files[".agents/AGENTS.md"]
    assert "tools/nk_code_shape.py --check --json" in files[".agents/AGENTS.md"]
    hooks_cfg = json.loads(files[".agents/hooks.json"])
    entry = hooks_cfg["PostToolUse"][0]
    expected_matcher = (
        "write_file|edit_file|write_to_file|replace_file_content|"
        "multi_replace_file_content|multi_edit"
    )
    assert entry["matcher"] == expected_matcher
    assert entry["hooks"][0]["command"] == "python -I -S -B hooks/code_shape_advisory.py"
    assert entry["hooks"][0]["timeout"] == 5
    hook_lines = files[".agents/hooks/code_shape_advisory.py"].splitlines()
    assert len(hook_lines) < 185
    wf = files[".agents/workflows/validate.md"]
    for tok in (
        "MAX_VALIDATE_ROUNDS = 3",
        "IN_SCOPE",
        "PRE_EXISTING_DEFERRED",
        "ruff check",
        "tools/nk_code_shape.py --check --json",
    ):
        assert tok in wf, f"Missing workflow token: {tok}"
    for leak in (
        "NK-RSI-Auditor",
        "TAS v7",
        "nk_verify_engine.py",
        "adr_engine.py",
        "nk_session_handoff.py",
        "CHARTER.md",
        "memories.md",
        "nk_sandbox_",
    ):
        assert leak not in wf, f"Hub/Triad leak in app-repo validate.md: {leak}"


@pytest.mark.fast
def test_templates_runtime_roots_ruff_fallback_and_multitemplate(tmp_path: Path) -> None:
    from _internal.external_project_scaffolder import templates as tpl

    lane_f = tmp_path / ".staging" / "lanes" / "w2" / "scripts" / "x.py"
    assert tpl._detect_runtime_roots(lane_f) == (
        tmp_path.resolve(),
        (tmp_path / ".staging" / "lanes" / "w2").resolve(),
    )
    assert tpl._detect_runtime_roots(tmp_path / ".staging" / "lanes" / "w2") == (
        tmp_path.resolve(),
        (tmp_path / ".staging" / "lanes" / "w2").resolve(),
    )
    assert tpl._detect_runtime_roots(tmp_path / ".staging" / "LANES" / "w2") == (
        tmp_path.resolve(),
        (tmp_path / ".staging" / "LANES" / "w2").resolve(),
    )
    assert tpl._detect_runtime_roots(tmp_path / ".staging" / "lanes") == (
        tmp_path.resolve(),
        (tmp_path / ".staging").resolve(),
    )
    flat_f = tmp_path / ".staging" / "scripts" / "x.py"
    assert tpl._detect_runtime_roots(flat_f) == (
        tmp_path.resolve(),
        (tmp_path / ".staging").resolve(),
    )
    prod_f = tmp_path / "scripts" / "_internal" / "t.py"
    assert tpl._detect_runtime_roots(prod_f) == (tmp_path.resolve(), None)

    preset = (HUB_ROOT / "nk_genome" / "configs" / "presets" / "ruff_nk_v3.toml").read_bytes()
    preset_lf = preset.replace(b"\r\n", b"\n").decode("utf-8")
    empty_hub = tmp_path / "empty_hub"
    empty_hub.mkdir()
    fallback_ruff = tpl._load_ruff_toml(hub_root=empty_hub)
    assert 'target-version = "py312"' in fallback_ruff
    assert fallback_ruff == tpl._FALLBACK_RUFF_TOML
    assert tpl._load_ruff_toml(hub_root=HUB_ROOT) == preset_lf
    empty_meta = json.loads(tpl.build_nk_project_json("Empty", "python", hub_root=empty_hub))
    assert empty_meta["code_shape"]["profile"] == "app-repo-fullstack"

    custom_hub = tmp_path / "custom_hub"
    nk_dir = custom_hub / "scripts" / "_internal" / "nk_common"
    nk_dir.mkdir(parents=True)
    (nk_dir / "code_shape.py").write_bytes(b"A = 1\r\nB = 2\r\n")
    (nk_dir / "code_shape_metrics.py").write_bytes(b"C = 3\r\n")
    proj_meta = json.loads(tpl.build_nk_project_json("Custom", "python", hub_root=custom_hub))
    m_sha = proj_meta["code_shape"]["mirror_sha256"]
    assert m_sha["tools/nk_code_shape.py"] == hashlib.sha256(b"A = 1\nB = 2\n").hexdigest()
    assert m_sha["tools/nk_code_shape_metrics.py"] == hashlib.sha256(b"C = 3\n").hexdigest()

    for tpl_name in ("python", "node-ts", "fullstack"):
        files = tpl.build_static_project_templates(
            f"Demo_{tpl_name}", tmp_path / tpl_name, template=tpl_name, hub_root=HUB_ROOT
        )
        _assert_agents_governance_map(files)


@pytest.mark.fast
def test_scaffolder_scaffold_flag_overrides_and_target_creation(tmp_path: Path) -> None:
    from _internal.external_project_scaffolder import ExternalProjectScaffolder

    def _snap(res: dict[str, object], target: Path) -> tuple[object, object, object, object, bool]:
        return (res["status"], res["mode"], res["dry_run"], res["force"], target.is_dir())

    t_dry = tmp_path / "DryTarget"
    s_dry = ExternalProjectScaffolder(
        "DryTarget", t_dry, retrofit=True, dry_run=True, force=True, template="python"
    )
    assert _snap(s_dry.scaffold(), t_dry) == ("DRY_RUN", "retrofit", True, True, False)
    assert _snap(s_dry.scaffold(retrofit=False, dry_run=False, force=False), t_dry) == (
        "SUCCESS",
        "standard",
        False,
        False,
        True,
    )

    t_real = tmp_path / "RealTarget"
    s_real = ExternalProjectScaffolder(
        "RealTarget", t_real, retrofit=False, dry_run=False, force=False, template="python"
    )
    assert _snap(s_real.scaffold(dry_run=True), t_real) == (
        "DRY_RUN",
        "standard",
        True,
        False,
        False,
    )
    assert _snap(s_real.scaffold(retrofit=True, force=True), t_real) == (
        "SUCCESS",
        "retrofit",
        False,
        True,
        True,
    )
    assert _snap(s_real.scaffold(dry_run=False), t_real) == (
        "SUCCESS",
        "standard",
        False,
        False,
        True,
    )


@pytest.mark.fast
def test_scaffolder_retrofit_nk_project_merge_edge_cases(tmp_path: Path) -> None:
    from _internal.external_project_scaffolder import ExternalProjectScaffolder

    t_nondict = tmp_path / "NonDictCS"
    t_nondict.mkdir()
    proj_nd = t_nondict / "nk_project.json"
    proj_nd.write_text(
        json.dumps({"name": "nd", "keep": 7, "code_shape": "stale"}), encoding="utf-8"
    )
    res_nd = ExternalProjectScaffolder("nd", t_nondict, template="python").retrofit()
    assert "nk_project.json" in res_nd["created_files"]
    merged_nd = json.loads(proj_nd.read_text(encoding="utf-8"))
    assert merged_nd["keep"] == 7 and isinstance(merged_nd["code_shape"], dict)

    t_bad = tmp_path / "MalformedMeta"
    t_bad.mkdir()
    (t_bad / "nk_project.json").write_text("{broken-json", encoding="utf-8")
    res_bad = ExternalProjectScaffolder("MalformedMeta", t_bad, template="python").retrofit()
    assert "nk_project.json" in res_bad["skipped_existing"]
    assert (t_bad / "nk_project.json").read_text(encoding="utf-8") == "{broken-json"

    t_arr = tmp_path / "ArrayMeta"
    t_arr.mkdir()
    (t_arr / "nk_project.json").write_text("[1, 2]", encoding="utf-8")
    scaf_arr = ExternalProjectScaffolder("ArrayMeta", t_arr, template="python")
    res_arr = scaf_arr.retrofit()
    assert "nk_project.json" in res_arr["skipped_existing"]
    assert (
        scaf_arr._maybe_merge_nk_project_code_shape(
            "nk_project.json", t_arr / "nk_project.json", "{}", True, True, lambda _p: True
        )
        is False
    )
    assert (
        scaf_arr._maybe_merge_nk_project_code_shape(
            "nk_project.json", t_arr / "missing.json", "{}", True, True, lambda _p: False
        )
        is False
    )
    assert (
        scaf_arr._maybe_merge_nk_project_code_shape(
            "README.md", t_arr / "nk_project.json", "{}", True, True, lambda _p: False
        )
        is False
    )
    assert (
        scaf_arr._maybe_merge_nk_project_code_shape(
            "nk_project.json", proj_nd, "[]", False, True, lambda _p: False
        )
        is False
    )
    assert (
        scaf_arr._maybe_merge_nk_project_code_shape(
            "nk_project.json", proj_nd, "[]", True, True, lambda _p: False
        )
        is False
    )


@pytest.mark.fast
def test_scaffolder_maybe_merge_guards_bad_utf8_and_atomic_write_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal import external_project_scaffolder as scaf_mod

    t_merge = tmp_path / "MergeableLegacy"
    t_merge.mkdir()
    proj_p = t_merge / "nk_project.json"
    proj_p.write_text(json.dumps({"name": "legacy_app"}), encoding="utf-8")
    gen_payload = json.dumps({"code_shape": {"profile": "app-repo"}})
    scaf = scaf_mod.ExternalProjectScaffolder("legacy_app", t_merge, template="python")

    guard_cases = (
        ("nk_project.json", False, lambda _p: False),
        ("README.md", True, lambda _p: False),
        ("nk_project.json", True, lambda _p: True),
    )
    for rel_path, is_retrofit, skip_sym in guard_cases:
        assert (
            scaf._maybe_merge_nk_project_code_shape(
                rel_path, proj_p, gen_payload, is_retrofit, False, skip_sym
            )
            is False
        )
        assert "code_shape" not in json.loads(proj_p.read_text(encoding="utf-8"))

    bad_utf8 = t_merge / "bad_utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe\x00")
    assert (
        scaf._maybe_merge_nk_project_code_shape(
            "nk_project.json", bad_utf8, gen_payload, True, False, lambda _p: False
        )
        is False
    )

    monkeypatch.setattr(scaf_mod, "atomic_write_text", lambda *_a, **_kw: (False, ""))
    with pytest.raises(OSError, match="nk_project.json"):
        scaf._maybe_merge_nk_project_code_shape(
            "nk_project.json", proj_p, gen_payload, True, False, lambda _p: False
        )


def _assert_scaffold_governance_files(target: Path) -> None:
    preset_p = HUB_ROOT / "nk_genome" / "configs" / "presets" / "ruff_nk_v3.toml"
    assert _sha256_lf_file(target / "ruff.toml") == _sha256_lf_file(preset_p)
    editorcfg = (target / ".editorconfig").read_text(encoding="utf-8")
    assert all(
        tok in editorcfg
        for tok in ("root = true", "max_line_length = 100", "indent_size = 4", "indent_size = 2")
    )
    rule_bytes = (target / ".agents" / "rules" / "code_shape_and_hygiene.md").read_bytes()
    assert len(rule_bytes) <= 3072
    rule_txt = rule_bytes.decode("utf-8")
    req_tokens = (
        "trigger: glob",
        '"**/*.py, **/*.js, **/*.mjs, **/*.ts, **/*.tsx, **/*.css, **/tests/**"',
        "NK-DeepModule-v1",
        "ADR-0021",
        "tools/nk_code_shape.py",
        "nk_project.json",
        "--check --json",
        "ruff check",
        "ruff format",
    )
    assert all(tok in rule_txt for tok in req_tokens)
    gov_map = {
        rel: (target / rel).read_text(encoding="utf-8")
        for rel in (
            "ruff.toml",
            ".editorconfig",
            ".dockerignore",
            ".agents/AGENTS.md",
            ".agents/hooks.json",
            ".agents/hooks/code_shape_advisory.py",
            ".agents/rules/code_shape_and_hygiene.md",
            ".agents/workflows/validate.md",
            "nk_tracking/arch_baseline.json",
            "tools/nk_code_shape.py",
            "tools/nk_code_shape_metrics.py",
        )
    }
    _assert_agents_governance_map(gov_map)
    dockerignore = gov_map[".dockerignore"]
    req_ign = ("tools/", ".staging/", ".agents/", "tests/", "nk_tracking/", ".env")
    assert all(entry in dockerignore for entry in req_ign)
    arch_bl = json.loads(gov_map["nk_tracking/arch_baseline.json"])
    assert arch_bl == {
        "schema_version": "nk-code-shape-v4.0",
        "profile": "app-repo-fullstack",
        "files": {},
    }


def _assert_mirror_parity_and_purity(target: Path) -> None:
    from _internal.nk_common import code_shape as cs
    from _internal.nk_common import code_shape_metrics as csm

    src_cs = Path(cs.__file__).resolve()
    src_metrics = Path(csm.__file__).resolve()
    proj_meta = json.loads((target / "nk_project.json").read_text(encoding="utf-8"))
    cs_meta = proj_meta["code_shape"]
    assert cs_meta["schema_version"] == "nk-code-shape-v4.0"
    assert cs_meta["profile"] == "app-repo-fullstack"
    expected = {
        "tools/nk_code_shape.py": _sha256_lf_file(src_cs),
        "tools/nk_code_shape_metrics.py": _sha256_lf_file(src_metrics),
    }
    assert cs_meta["mirror_sha256"] == expected
    assert {rel: _sha256_lf_file(target / rel) for rel in expected} == expected
    purity_lines = (target / "tests" / "test_ast_purity.py").read_text("utf-8").splitlines()
    assert len(purity_lines) <= 50


def _run_standalone_hook(target: Path, raw_stdin: str) -> tuple[int, dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "hooks/code_shape_advisory.py"],
        cwd=str(target / ".agents"),
        input=raw_stdin,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    return proc.returncode, json.loads(proc.stdout)


@pytest.mark.integration
def test_scaffolder_standalone_hook_advisory_smoke(tmp_path: Path) -> None:
    from _internal.external_project_scaffolder import ExternalProjectScaffolder

    target = tmp_path / "HookSmokeApp"
    ExternalProjectScaffolder("HookSmokeApp", target, template="python").scaffold()
    clean_f = target / "src" / "clean_mod.py"
    clean_f.write_text('"""Clean."""\n\nVALUE = 1\n', encoding="utf-8")
    rc, out = _run_standalone_hook(
        target, json.dumps({"tool_name": "write_file", "tool_input": {"Path": str(clean_f)}})
    )
    assert rc == 0 and out == {}

    golf_f = target / "src" / "golf_mod.py"
    golf_f.write_text("x = 1; y = 2\n", encoding="utf-8")
    rc, out = _run_standalone_hook(
        target,
        json.dumps({"tool_name": "multi_edit", "arguments": {"files": [{"path": str(golf_f)}]}}),
    )
    assert rc == 0 and "[SHAPE-ADVISORY]" in str(out.get("overwriteResult", ""))

    rc, out = _run_standalone_hook(target, "{malformed-json")
    assert rc == 0 and out == {}


@pytest.mark.integration
def test_scaffolder_standalone_hook_security_guards(tmp_path: Path) -> None:
    from _internal.external_project_scaffolder import ExternalProjectScaffolder

    target = tmp_path / "HookSecApp"
    ExternalProjectScaffolder("HookSecApp", target, template="python").scaffold()
    golf_f = target / "src" / "golf_mod.py"
    golf_f.write_text("x = 1; y = 2\n", encoding="utf-8")

    # AbsolutePath key, string items in nested list keys (DEEP-10), and UNC rejection (DEEP-05).
    for payload, expect_adv in (
        ({"tool_name": "edit_file", "tool_input": {"AbsolutePath": str(golf_f)}}, True),
        ({"tool_name": "multi_edit", "arguments": {"files": [str(golf_f)]}}, True),
        (
            {
                "tool_name": "write_file",
                "tool_input": {"path": r"\\attacker.invalid\share\evil.py"},
            },
            False,
        ),
    ):
        rc, out = _run_standalone_hook(target, json.dumps(payload))
        assert rc == 0
        assert ("[SHAPE-ADVISORY]" in str(out.get("overwriteResult", ""))) is expect_adv

    # Invalid/traversal baseline MUST NOT fall back to a v3.1 arch_baseline.json (DEEP-01).
    bl_p = target / "nk_tracking" / "arch_baseline.json"
    v31_gf = {
        "schema_version": "nk-code-shape-v3.1",
        "files": {
            "src/golf_mod.py": {
                "golfing_count": 99,
                "violations": [{"rule_id": "QD-INDENT-GOLFING", "line_number": 1}],
            }
        },
    }
    bl_p.write_text(json.dumps(v31_gf), encoding="utf-8")
    (tmp_path / "outside.json").write_text(json.dumps(v31_gf), encoding="utf-8")
    meta_p = target / "nk_project.json"
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    meta["code_shape"]["baseline"] = "../outside.json"
    meta_p.write_text(json.dumps(meta), encoding="utf-8")
    rc, out = _run_standalone_hook(
        target, json.dumps({"tool_name": "write_file", "tool_input": {"Path": str(golf_f)}})
    )
    assert rc == 0 and "[SHAPE-ADVISORY]" in str(out.get("overwriteResult", ""))

    # Legacy v1 arch_baseline.json is ignored when baseline is unset.
    del meta["code_shape"]["baseline"]
    meta_p.write_text(json.dumps(meta), encoding="utf-8")
    v1_bl = {"policy": "NK-DeepModule-v1", "files": {"src/golf_mod.py": {"golfing_count": 99}}}
    bl_p.write_text(json.dumps(v1_bl), encoding="utf-8")
    rc, out = _run_standalone_hook(
        target, json.dumps({"tool_name": "edit_file", "tool_input": {"file_path": str(golf_f)}})
    )
    assert rc == 0 and "[SHAPE-ADVISORY]" in str(out.get("overwriteResult", ""))


@pytest.mark.integration
def test_scaffolder_e2e_code_shape_self_propagation(tmp_path: Path) -> None:
    from _internal.external_project_scaffolder import ExternalProjectScaffolder

    target = tmp_path / "DemoCodeShape"
    res = ExternalProjectScaffolder("DemoCodeShape", target, template="python").scaffold()
    assert res["status"] == "SUCCESS"
    assert not (target / "packages" / "nk_sdk").exists()
    assert not (target / "NK_SDK_LOCK.json").exists()
    _assert_scaffold_governance_files(target)
    _assert_mirror_parity_and_purity(target)

    shape_proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(target / "tools" / "nk_code_shape.py"),
            "--check",
            "--profile",
            "app-repo",
            "--root",
            str(target),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=25,
    )
    assert shape_proc.returncode == 0, shape_proc.stderr or shape_proc.stdout
    assert json.loads(shape_proc.stdout)["ok"] is True

    pytest_proc = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-q", "tests/test_ast_purity.py"],
        cwd=str(target),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert pytest_proc.returncode == 0, pytest_proc.stdout + pytest_proc.stderr


@pytest.mark.integration
def test_scaffolder_retrofit_adds_code_shape_and_preserves_existing(tmp_path: Path) -> None:
    from _internal.external_project_scaffolder import ExternalProjectScaffolder

    target = tmp_path / "LegacyRepo"
    (target / "src").mkdir(parents=True)
    (target / "README.md").write_text("# Preexisting Legacy\n", encoding="utf-8")
    (target / "src" / "app.py").write_text("VALUE = 42\n", encoding="utf-8")

    res = ExternalProjectScaffolder("LegacyRepo", target, template="python").retrofit()
    assert res["status"] == "SUCCESS" and res["mode"] == "retrofit"
    assert "README.md" in res["skipped_existing"]
    assert (target / "README.md").read_text(encoding="utf-8") == "# Preexisting Legacy\n"
    assert (target / "src" / "app.py").read_text(encoding="utf-8") == "VALUE = 42\n"
    for rel in (
        "ruff.toml",
        ".editorconfig",
        ".dockerignore",
        ".agents/AGENTS.md",
        ".agents/hooks.json",
        ".agents/hooks/code_shape_advisory.py",
        ".agents/rules/code_shape_and_hygiene.md",
        ".agents/workflows/validate.md",
        "nk_project.json",
        "nk_tracking/arch_baseline.json",
        "tools/nk_code_shape.py",
        "tools/nk_code_shape_metrics.py",
        "tests/test_ast_purity.py",
    ):
        assert (target / rel).is_file(), f"Missing retrofitted file {rel}"

    shape_proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(target / "tools" / "nk_code_shape.py"),
            "--check",
            "--profile",
            "app-repo",
            "--root",
            str(target),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=25,
    )
    assert shape_proc.returncode == 0, shape_proc.stderr or shape_proc.stdout
    assert json.loads(shape_proc.stdout)["ok"] is True


@pytest.mark.integration
def test_scaffolder_retrofit_merges_existing_nk_project_code_shape_e2e(tmp_path: Path) -> None:
    from _internal.external_project_scaffolder import ExternalProjectScaffolder

    target = tmp_path / "LegacyMetaApp"
    (target / "src").mkdir(parents=True)
    (target / "src" / "app.py").write_text("VALUE = 7\n", encoding="utf-8")
    legacy_raw = json.dumps({"name": "legacy_app", "custom_flag": True}, indent=2) + "\n"
    proj_p = target / "nk_project.json"
    proj_p.write_text(legacy_raw, encoding="utf-8")

    scaf = ExternalProjectScaffolder("legacy_app", target, template="python")
    res_dry = scaf.retrofit(dry_run=True)
    assert res_dry["status"] == "DRY_RUN" and "nk_project.json" in res_dry["created_files"]
    assert proj_p.read_text(encoding="utf-8") == legacy_raw
    assert not (target / "tools" / "nk_code_shape.py").exists()

    res_ok = scaf.retrofit()
    assert res_ok["status"] == "SUCCESS" and "nk_project.json" in res_ok["created_files"]
    merged = json.loads(proj_p.read_text(encoding="utf-8"))
    assert merged["name"] == "legacy_app" and merged["custom_flag"] is True
    assert "mirror_sha256" in merged["code_shape"]
    _assert_mirror_parity_and_purity(target)

    res_idem = scaf.retrofit()
    assert "nk_project.json" in res_idem["skipped_existing"]
    assert "nk_project.json" not in res_idem["created_files"]

    pytest_proc = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-q", "tests/test_ast_purity.py"],
        cwd=str(target),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert pytest_proc.returncode == 0, pytest_proc.stdout + pytest_proc.stderr
