# -*- coding: utf-8 -*-
"""Domain suite: AST Guard script max-LOC policy, baseline ratchet, and code_shape_adapter."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.ast_guard_validator import (
    MAX_INTERNAL_SCRIPT_LOC,
    MAX_SCRIPT_LOC,
    WARN_INTERNAL_SCRIPT_LOC,
    check_script_max_loc,
)


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.mark.fast
def test_check_script_max_loc_policy_provenance_and_scalar(tmp_path: Path) -> None:
    assert (MAX_SCRIPT_LOC, WARN_INTERNAL_SCRIPT_LOC, MAX_INTERNAL_SCRIPT_LOC) == (600, 800, 1200)
    assert check_script_max_loc("x = 1\n" * 900, "tests/test_any.py", repo_root=tmp_path) == []
    pol = tmp_path / "nk_genome/configs/code_shape_policy.json"
    _write_json(
        pol,
        {
            "schema_version": "nk-code-shape-v3.1",
            "profiles": {
                "control-plane": {"max_formatted_lines": {"value": 750, "provenance": "LOCAL"}}
            },
        },
    )
    root_py = str(tmp_path / "scripts/nk_verify_engine.py")
    int_py = str(tmp_path / "scripts/_internal/pkg/mod.py")
    assert check_script_max_loc("x = 1\n" * 750, root_py) == []
    v_root = check_script_max_loc("x = 1\n" * 751, root_py)
    assert len(v_root) == 1 and v_root[0].severity == "HIGH" and v_root[0].line_number == 751
    assert check_script_max_loc("x = 1\n" * 750, int_py) == []
    v_int = check_script_max_loc("x = 1\n" * 751, int_py)
    assert len(v_int) == 1 and v_int[0].severity == "HIGH" and v_int[0].line_number == 751
    _write_json(pol, {"profiles": {"control-plane": {"max_formatted_lines": 750}}})
    assert check_script_max_loc("x = 1\n" * 750, "scripts/rel_only.py", repo_root=tmp_path) == []
    assert check_script_max_loc("x = 1\n" * 750, root_py) == []
    assert len(check_script_max_loc("x = 1\n" * 751, root_py)) == 1


@pytest.mark.fast
def test_check_script_max_loc_arch_baseline_ratchet_and_staging_overlay(tmp_path: Path) -> None:
    _write_json(
        tmp_path / "nk_genome/configs/code_shape_policy.json",
        {
            "profiles": {
                "control-plane": {"max_formatted_lines": {"value": 750, "provenance": "LOCAL"}}
            }
        },
    )
    _write_json(
        tmp_path / "nk_tracking/arch_baseline.json",
        {
            "schema_version": "nk-code-shape-v3.1",
            "profile": "control-plane",
            "files": {
                "./scripts\\_internal\\nk_hook_gate\\constants.py": {"lines": 799},
                "scripts/_internal/legacy_loc.py": {"loc": 780},
                "scripts/_internal/bad_entry.py": "not-a-dict",
            },
        },
    )
    stg_target = str(
        tmp_path / ".staging/lanes/w0_adr_guard/scripts/_internal/nk_hook_gate/constants.py"
    )
    assert check_script_max_loc("x = 1\n" * 799, stg_target) == []
    v_grow = check_script_max_loc("x = 1\n" * 800, stg_target)
    assert len(v_grow) == 1 and v_grow[0].severity == "HIGH" and v_grow[0].line_number == 800
    loc_key_target = str(tmp_path / "scripts/_internal/legacy_loc.py")
    assert check_script_max_loc("x = 1\n" * 780, loc_key_target) == []
    assert len(check_script_max_loc("x = 1\n" * 781, loc_key_target)) == 1
    assert (
        len(check_script_max_loc("x = 1\n" * 751, str(tmp_path / "scripts/_internal/bad_entry.py")))
        == 1
    )
    assert (
        len(check_script_max_loc("x = 1\n" * 751, str(tmp_path / "scripts/_internal/brand_new.py")))
        == 1
    )


@pytest.mark.fast
def test_check_script_max_loc_missing_policy_fallback(tmp_path: Path) -> None:
    root_py = str(tmp_path / "scripts/tool.py")
    int_py = str(tmp_path / "scripts/_internal/pkg/mod.py")
    assert check_script_max_loc("x = 1\n" * 600, root_py) == []
    v_root = check_script_max_loc("x = 1\n" * 601, root_py)
    assert len(v_root) == 1 and v_root[0].severity == "HIGH" and v_root[0].line_number == 601
    assert check_script_max_loc("x = 1\n" * 800, int_py) == []
    v_warn = check_script_max_loc("x = 1\n" * 801, int_py)
    assert len(v_warn) == 1 and v_warn[0].severity == "LOW" and v_warn[0].line_number == 801
    v_blk = check_script_max_loc("x = 1\n" * 1201, int_py)
    assert len(v_blk) == 1 and v_blk[0].severity == "HIGH" and v_blk[0].line_number == 1201


@pytest.mark.fast
def test_check_script_max_loc_corrupt_policy_and_relative_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root_py = str(tmp_path / "scripts/tool.py")
    pol = tmp_path / "nk_genome/configs/code_shape_policy.json"
    pol.parent.mkdir(parents=True, exist_ok=True)
    pol.write_text("{corrupt-json", encoding="utf-8")
    assert len(check_script_max_loc("x = 1\n" * 601, root_py)) == 1
    _write_json(pol, ["not", "a", "dict"])
    assert len(check_script_max_loc("x = 1\n" * 601, root_py)) == 1
    _write_json(pol, {"profiles": {"control-plane": {"max_formatted_lines": {"value": True}}}})
    assert len(check_script_max_loc("x = 1\n" * 601, root_py)) == 1
    empty_cwd = tmp_path / "empty_cwd"
    empty_cwd.mkdir()
    monkeypatch.chdir(empty_cwd)
    assert check_script_max_loc("x = 1\n" * 50, "scripts/virtual_demo.py") == []
    assert check_script_max_loc("x = 1\n" * 50, "scripts/../outside.py") == []


@pytest.mark.fast
def test_check_script_max_loc_explicit_max_loc_override(tmp_path: Path) -> None:
    _write_json(
        tmp_path / "nk_genome/configs/code_shape_policy.json",
        {
            "profiles": {
                "control-plane": {"max_formatted_lines": {"value": 750, "provenance": "LOCAL"}}
            }
        },
    )
    _write_json(
        tmp_path / "nk_tracking/arch_baseline.json", {"files": {"scripts/tool.py": {"lines": 900}}}
    )
    root_py = str(tmp_path / "scripts/tool.py")
    assert check_script_max_loc("x = 1\n" * 500, root_py, max_loc=500) == []
    v_low = check_script_max_loc("x = 1\n" * 501, root_py, max_loc=500)
    assert len(v_low) == 1 and v_low[0].severity == "HIGH" and v_low[0].line_number == 501
    assert check_script_max_loc("x = 1\n" * 950, root_py, max_loc=950) == []
    assert check_script_max_loc("x = 1\ny = 2\n", root_py, max_loc=0) == []
    assert check_script_max_loc("x = 1\n", root_py, max_loc=1) == []
    v_one = check_script_max_loc("x = 1\ny = 2\n", root_py, max_loc=1)
    assert len(v_one) == 1 and v_one[0].line_number == 2


@pytest.mark.fast
def test_check_script_max_loc_declarative_exemption_and_relative_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pol_path = tmp_path / "nk_genome/configs/code_shape_policy.json"
    _write_json(
        pol_path,
        {
            "profiles": {
                "control-plane": {
                    "max_formatted_lines": {"value": 750, "provenance": "LOCAL"},
                    "declarative_exemption": {
                        "max_cc": {"value": 3, "provenance": "LOCAL"},
                        "zero_io": {"value": True, "provenance": "LOCAL"},
                        "max_formatted_lines": {"value": 780, "provenance": "LOCAL"},
                    },
                }
            }
        },
    )
    decl_py = str(tmp_path / "scripts/tables.py")
    pure_760 = "\n".join(f"C_{i} = {i}" for i in range(760)) + "\n"
    assert check_script_max_loc(pure_760, decl_py) == []
    io_760 = "import subprocess\n" + "\n".join(f"C_{i} = {i}" for i in range(759)) + "\n"
    assert len(check_script_max_loc(io_760, decl_py)) == 1
    assert len(check_script_max_loc("def broken(:\n" + "x = 1\n" * 759, decl_py)) == 1
    _write_json(pol_path, {"profiles": {"control-plane": {"max_formatted_lines": {"value": 0}}}})
    assert len(check_script_max_loc("x = 1\n" * 601, decl_py)) == 1
    empty_cwd = tmp_path / "other_cwd"
    empty_cwd.mkdir()
    monkeypatch.chdir(empty_cwd)
    assert check_script_max_loc("x = 1\n" * 650, ".staging/lanes/w0/scripts/tool.py") == []


@pytest.mark.fast
def test_code_shape_adapter_classify_roots_and_reexports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal import ast_guard_validator as agv
    from _internal.ast_guard_validator import code_shape_adapter as csa

    cases = {
        "": (None, ""),
        "<target>": (None, ""),
        "docs/readme.py": (None, ""),
        ".staging/scripts/a.py": ("script", "scripts/a.py"),
        "scripts/tests/test_a.py": ("test", "tests/test_a.py"),
        "backend/app/routes/auth.py": ("app", "backend/app/routes/auth.py"),
    }
    assert {k: csa.classify_loc_target(k) for k in cases} == cases
    norm_cases = {
        "./scripts/./a.py": ["scripts", "a.py"],
        "/scripts//a.py": ["scripts", "a.py"],
        ".staging/lanes/only_one": [],
        ".staging/lanes": ["lanes"],
        ".staging/lanes/w2/scripts/a.py": ["scripts", "a.py"],
        ".staging/scripts/a.py": ["scripts", "a.py"],
    }
    assert {k: csa._norm_low_parts(k) for k in norm_cases} == norm_cases
    assert (
        agv.is_production_script_path("scripts/a.py"),
        agv.is_production_script_path("src_app/a.py"),
    ) == (True, False)
    assert csa._staging_parent(tmp_path / ".staging/scripts") == tmp_path
    roots = csa._shape_roots(str(tmp_path / "backend/app/routes/auth.py"))
    assert tmp_path in roots and (tmp_path / "backend") in roots
    assert csa._shape_roots(str(tmp_path / "docs/other.py")) == [Path.cwd()]
    assert csa.load_shape_limits("docs/other.py", tmp_path) == (None, 0, None)
    reexports = (
        "_load_json",
        "_shape_roots",
        "_pos_int",
        "_parse_decl_cfg",
        "_load_shape_limits",
        "_maybe_decl_limit",
    )
    assert all(callable(getattr(agv, sym)) for sym in reexports)
    monkeypatch.setattr(csa, "is_reparse_entry", lambda _p: True)
    _write_json(tmp_path / "nk_genome/configs/code_shape_policy.json", {"profiles": {}})
    assert csa._load_json([tmp_path], "nk_genome/configs/code_shape_policy.json") is None


@pytest.mark.fast
def test_code_shape_adapter_repo_root_anchor_and_baseline_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.ast_guard_validator import code_shape_adapter as csa

    ext_repo = tmp_path / "app/my_repo"
    _write_json(ext_repo / "nk_project.json", {"schema_version": 1, "name": "demo"})
    helper = ext_repo / "docs/helper.py"
    helper.parent.mkdir(parents=True)
    assert csa.classify_loc_target(str(helper), repo_root=ext_repo) == (None, "")
    assert csa.classify_loc_target(str(helper)) == (None, "")
    assert csa.load_shape_limits(str(helper), repo_root=ext_repo) == (None, 0, None)
    assert csa.classify_loc_target(str(ext_repo / "src_app/routers/orders.py")) == (
        "app",
        "src_app/routers/orders.py",
    )

    bare_repo = tmp_path / "app/bare_repo"
    assert csa.classify_loc_target(str(bare_repo / "docs/helper.py"), repo_root=bare_repo) == (
        None,
        "",
    )
    assert csa.load_shape_limits(str(bare_repo / "docs/helper.py"), repo_root=bare_repo) == (
        None,
        0,
        None,
    )
    assert csa.classify_loc_target(str(tmp_path / "other/scripts/a.py"), repo_root=bare_repo) == (
        "script",
        "scripts/a.py",
    )
    assert csa.classify_loc_target(str(tmp_path / "other/scripts/a.py")) == (
        "script",
        "scripts/a.py",
    )

    app_root = tmp_path / "app_repo"
    _write_json(app_root / "nk_project.json", {"schema_version": 1, "name": "demo"})
    _write_json(
        app_root / "nk_tracking/arch_baseline.json",
        {"files": {"backend/tests/test_api.py": {"lines": 700}}},
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    for rel_target in ("backend/tests/test_api.py", ".staging/lanes/w2/backend/tests/test_api.py"):
        # v4.0: app-repo-fullstack demotes file line caps to soft advisory.
        assert csa.load_shape_limits(rel_target, repo_root=app_root)[:2] == (None, 700)
    assert csa.load_shape_limits(str(app_root / "backend/tests/test_api.py"), repo_root=app_root)[
        :2
    ] == (None, 700)
    assert csa.load_shape_limits("backend/tests/test_other.py", repo_root=app_root)[:2] == (
        None,
        0,
    )
    assert (
        csa._load_baseline_lines([elsewhere], "backend/tests/test_api.py", "tests/test_api.py") == 0
    )


@pytest.mark.fast
def test_check_script_max_loc_repo_root_anchor_and_relative_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ext_repo = tmp_path / "app/my_repo"
    _write_json(ext_repo / "nk_project.json", {"schema_version": 1, "name": "demo"})
    helper = ext_repo / "docs/helper.py"
    helper.parent.mkdir(parents=True)
    helper.write_text("x = 1\n", encoding="utf-8")
    assert check_script_max_loc("x = 1\n" * 650, str(helper), repo_root=ext_repo) == []
    assert check_script_max_loc("x = 1\n" * 650, str(helper)) == []
    git_repo = tmp_path / "src/git_repo"
    (git_repo / ".git").mkdir(parents=True)
    assert check_script_max_loc("x = 1\n" * 650, str(git_repo / "tools/x.py")) == []

    app_root = tmp_path / "app_repo"
    _write_json(app_root / "nk_project.json", {"schema_version": 1, "name": "demo"})
    _write_json(
        app_root / "nk_tracking/arch_baseline.json",
        {"files": {"backend/tests/test_api.py": {"lines": 700}}},
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    for rel_target in ("backend/tests/test_api.py", ".staging/lanes/w2/backend/tests/test_api.py"):
        assert check_script_max_loc("x = 1\n" * 700, rel_target, repo_root=app_root) == []
        # v4.0: app-repo-fullstack demotes hard file caps unless policy sets hard_file_cap_enforced.
        assert check_script_max_loc("x = 1\n" * 701, rel_target, repo_root=app_root) == []


@pytest.mark.fast
def test_check_script_max_loc_app_repo_roles_and_declarative(tmp_path: Path) -> None:
    _write_json(tmp_path / "nk_project.json", {"schema_version": 1, "name": "demo_app"})
    _write_json(
        tmp_path / "nk_genome/configs/code_shape_policy.json",
        {
            "profiles": {
                "app-repo-fullstack": {
                    "hard_file_cap_enforced": {"value": True},
                    "roles": {
                        "router": {"max_formatted_lines": 450},
                        "service": {"max_formatted_lines": 600},
                        "repo_domain": {"max_formatted_lines": 600},
                        "declarative": {
                            "max_formatted_lines": 1000,
                            "max_cc": 3,
                            "zero_io": True,
                        },
                    },
                }
            }
        },
    )
    _write_json(
        tmp_path / "nk_tracking/arch_baseline.json",
        {"files": {"src_app/routers/legacy_router.py": {"lines": 520}}},
    )
    hdr = "def handle(a, b, c, d):\n    return 1 if (a and b and c and d) else 0\n"
    router_py = str(tmp_path / "src_app/routers/orders.py")
    service_py = str(tmp_path / "src_app/services/billing.py")
    domain_py = str(tmp_path / "src/domain/models.py")
    staged_legacy = str(tmp_path / ".staging/lanes/w2/src_app/routers/legacy_router.py")
    assert check_script_max_loc("x = 1\n", "docs/readme.py") == []
    role_counts = [
        len(check_script_max_loc(hdr + "x = 1\n" * 448, router_py)),
        len(check_script_max_loc(hdr + "x = 1\n" * 449, router_py)),
        len(check_script_max_loc(hdr + "x = 1\n" * 598, service_py)),
        len(check_script_max_loc(hdr + "x = 1\n" * 599, service_py)),
        len(check_script_max_loc(hdr + "x = 1\n" * 598, domain_py)),
        len(check_script_max_loc(hdr + "x = 1\n" * 599, domain_py)),
        len(check_script_max_loc(hdr + "x = 1\n" * 518, staged_legacy)),
        len(check_script_max_loc(hdr + "x = 1\n" * 519, staged_legacy)),
    ]
    assert role_counts == [0, 1, 0, 1, 0, 1, 0, 1]

    decl_py = str(tmp_path / "app/models/tables.py")
    pure_900 = "\n".join(f"K_{i} = {i}" for i in range(900)) + "\n"
    pure_1001 = "\n".join(f"K_{i} = {i}" for i in range(1001)) + "\n"
    io_650 = "import subprocess\n" + "\n".join(f"K_{i} = {i}" for i in range(649)) + "\n"
    assert [len(check_script_max_loc(src, decl_py)) for src in (pure_900, pure_1001, io_650)] == [
        0,
        1,
        1,
    ]


@pytest.mark.fast
def test_check_script_max_loc_app_local_policy_and_corrupt_fallback(tmp_path: Path) -> None:
    pol = tmp_path / "nk_genome/configs/code_shape_policy.json"
    roles = {"router": {"max_formatted_lines": 300}, "service": {"max_formatted_lines": 400}}
    _write_json(
        pol,
        {"profiles": {"app-repo-fullstack": {"hard_file_cap_enforced": True, "roles": roles}}},
    )
    router_py = str(tmp_path / "backend/routes/auth.py")
    domain_py = str(tmp_path / "backend/repo/store.py")
    assert check_script_max_loc("x = 1\n" * 300, router_py) == []
    assert len(check_script_max_loc("x = 1\n" * 301, router_py)) == 1
    assert check_script_max_loc("x = 1\n" * 400, domain_py) == []
    assert len(check_script_max_loc("x = 1\n" * 401, domain_py)) == 1

    # Corrupt policy falls back to soft advisory (no hard cap cliff in v4.0).
    pol.write_text("{corrupt", encoding="utf-8")
    assert check_script_max_loc("x = 1\n" * 600, router_py) == []
    assert check_script_max_loc("x = 1\n" * 601, router_py) == []


@pytest.mark.fast
def test_check_script_max_loc_tests_profile_aware_and_structural(tmp_path: Path) -> None:
    from _internal.ast_guard_validator import _collect_structural_loc_violations

    cp_root = tmp_path / "cp_repo"
    _write_json(
        cp_root / "nk_genome/configs/code_shape_policy.json",
        {"profiles": {"control-plane": {"max_formatted_lines": {"value": 750}}}},
    )
    _write_json(
        cp_root / "nk_tracking/arch_baseline.json",
        {"files": {"tests/test_legacy.py": {"lines": 810}}},
    )
    assert check_script_max_loc("x = 1\n" * 750, str(cp_root / "tests/test_new.py")) == []
    assert len(check_script_max_loc("x = 1\n" * 751, str(cp_root / "tests/test_new.py"))) == 1
    assert check_script_max_loc("x = 1\n" * 810, str(cp_root / "tests/test_legacy.py")) == []
    assert len(check_script_max_loc("x = 1\n" * 811, str(cp_root / "tests/test_legacy.py"))) == 1

    app_root = tmp_path / "app_repo"
    _write_json(app_root / "nk_project.json", {"schema_version": 1, "name": "demo"})
    _write_json(
        app_root / "nk_genome/configs/code_shape_policy.json",
        {
            "profiles": {
                "app-repo-fullstack": {
                    "hard_file_cap_enforced": True,
                    "roles": {
                        "router": {"max_formatted_lines": 450},
                        "test": {"max_formatted_lines": 600},
                    },
                }
            }
        },
    )
    _write_json(
        app_root / "nk_tracking/arch_baseline.json",
        {"files": {"backend/tests/test_api.py": {"lines": 650}}},
    )
    assert check_script_max_loc("x = 1\n" * 600, str(app_root / "tests/test_unit.py")) == []
    assert len(check_script_max_loc("x = 1\n" * 601, str(app_root / "tests/test_unit.py"))) == 1
    assert check_script_max_loc("x = 1\n" * 650, str(app_root / "backend/tests/test_api.py")) == []
    assert (
        len(check_script_max_loc("x = 1\n" * 651, str(app_root / "backend/tests/test_api.py"))) == 1
    )

    hdr = "def handle(a, b, c, d):\n    return 1 if (a and b and c and d) else 0\n"
    items = [
        (app_root / "src_app/routers/r.py", "", hdr + "x = 1\n" * 449),
        (str(app_root / "tests/test_big.py"), "", "x = 1\n" * 601),
    ]
    struct_viols = _collect_structural_loc_violations(items)
    assert len(struct_viols) == 2 and all(v.rule_id == "QD-INTERNAL-MAX-LOC" for v in struct_viols)


def _create_dir_reparse(link_path: Path, target_dir: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
        return
    link_path.symlink_to(target_dir, target_is_directory=True)


def _remove_dir_reparse(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


@pytest.mark.fast
def test_code_shape_adapter_project_baseline_and_fail_closed(tmp_path: Path) -> None:
    from _internal.ast_guard_validator import code_shape_adapter as csa
    from _internal.nk_common import nk_project_contract as npc

    app_root = tmp_path / "app_proj"
    billing = app_root / "src_app/services/billing.py"
    other = app_root / "src_app/services/other.py"
    _write_json(
        app_root / "nk_genome/configs/code_shape_policy.json",
        {
            "profiles": {
                "app-repo-fullstack": {
                    "hard_file_cap_enforced": True,
                    "roles": {"service": {"max_formatted_lines": 600}},
                }
            }
        },
    )
    _write_json(
        app_root / "nk_tracking/arch_baseline.json",
        {
            "files": {
                "src_app/services/billing.py": {"lines": 640},
                "src_app/services/other.py": {"lines": 690},
            }
        },
    )
    _write_json(
        app_root / "nk_tracking/code_shape_baseline.json",
        {"files": {"src_app/services/billing.py": {"lines": 710}}},
    )
    _write_json(
        app_root / "nk_project.json",
        {
            "schema_version": 1,
            "name": "demo",
            "code_shape": {
                "profile": "app-repo",
                "baseline": "nk_tracking/code_shape_baseline.json",
            },
        },
    )
    assert csa._load_baseline_lines([app_root], str(billing), "src_app/services/billing.py") == 710
    assert csa._load_baseline_lines([app_root], str(other), "src_app/services/other.py") == 0
    hdr = "def handle(a, b, c, d):\n    return 1 if (a and b and c and d) else 0\n"
    assert check_script_max_loc(hdr + "x = 1\n" * 708, str(billing), repo_root=app_root) == []
    assert len(check_script_max_loc(hdr + "x = 1\n" * 709, str(billing), repo_root=app_root)) == 1

    outside = tmp_path / "outside_base"
    _write_json(outside / "escape.json", {"files": {"src_app/services/billing.py": {"lines": 999}}})
    link_dir = app_root / "nk_tracking/link_dir"
    root_link = tmp_path / "root_link"
    _create_dir_reparse(link_dir, outside)
    _create_dir_reparse(root_link, app_root)
    try:
        assert npc.resolve_baseline_path(root_link) is None
        assert (
            csa._load_baseline_lines([root_link], str(billing), "src_app/services/billing.py") == 0
        )
        bad_entries = (
            123,
            "../outside_base/escape.json",
            "/etc/passwd",
            "C:/abs.json",
            "a\x00b",
            "./nk_tracking/code_shape_baseline.json",
            "nk_tracking/",
            "nk_tracking/missing.json",
            "nk_tracking/link_dir/escape.json",
        )
        for bad_entry in bad_entries:
            _write_json(
                app_root / "nk_project.json",
                {
                    "schema_version": 1,
                    "name": "demo",
                    "code_shape": {"profile": "app-repo", "baseline": bad_entry},
                },
            )
            assert (
                csa._load_baseline_lines([app_root], str(billing), "src_app/services/billing.py")
                == 0
            )
    finally:
        _remove_dir_reparse(link_dir)
        _remove_dir_reparse(root_link)

    lane_root = tmp_path / "lane_overlay"
    _write_json(
        app_root / "nk_project.json",
        {
            "schema_version": 1,
            "name": "demo",
            "code_shape": {"baseline": "nk_tracking/code_shape_baseline.json"},
        },
    )
    assert (
        csa._load_baseline_lines([lane_root, app_root], str(billing), "src_app/services/billing.py")
        == 710
    )
    _write_json(
        lane_root / "nk_tracking/code_shape_baseline.json",
        {"files": {"src_app/services/billing.py": {"lines": 735}}},
    )
    assert (
        csa._load_baseline_lines([lane_root, app_root], str(billing), "src_app/services/billing.py")
        == 735
    )
    (app_root / "nk_tracking/code_shape_baseline.json").write_text("{corrupt", encoding="utf-8")
    assert csa._load_baseline_lines([app_root], str(billing), "src_app/services/billing.py") == 0

    def _boom_is_file(self: Path) -> bool:
        if self.name == "code_shape_baseline.json":
            raise OSError("boom")
        return False

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "is_file", _boom_is_file)
        assert npc.resolve_baseline_path(app_root) is None
