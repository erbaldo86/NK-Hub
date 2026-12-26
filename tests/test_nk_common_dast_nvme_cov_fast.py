# [ROLE]: Zero-Mock branch tests for dast_contract, nvme_fs_ops, and nvme_base_cache.
"""Zero-Mock unit and branch tests for nk_common dast_contract, nvme_fs_ops, and nvme_base_cache."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast


def _ensure_scripts_path() -> None:
    for anc in Path(__file__).resolve().parents:
        cand = anc / "scripts"
        if (cand / "_internal").is_dir():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return


_ensure_scripts_path()

from _internal.nk_common import dast_contract as dc
from _internal.nk_common import nvme_base_cache as nbc
from _internal.nk_common import nvme_fs_ops as nfo


def _valid_broker_dast() -> dict[str, object]:
    return {
        "status": "PASS",
        "passed": True,
        "profile": "evaluator",
        "sandbox_cleaned": True,
        "holdout_passed": True,
        "f_holdout": 0,
        "exit_code": 0,
        "holdout_verification": {"status": "PASS", "passed": True, "executed": True},
        "ast_guard": {"status": "PASS", "passed": True, "executed": True, "violations": 0},
        "pytest": {"status": "PASS", "passed": True, "executed": True},
    }


def test_dast_contract_primitives_and_broker_mode() -> None:
    assert dc.is_zero_finite_number(0) is True
    assert dc.is_zero_finite_number(False) is False
    assert dc.parse_nonneg_int(3.0) == 3
    assert dc.parse_nonneg_int(-1) is None
    assert dc.parse_nonneg_int(True) is None
    assert dc.has_nested_dry_run_flag({"nested": [{"mode": "dry_run"}]}) is True
    assert dc.has_nested_dry_run_flag({"status": "PASS"}) is False

    ok, fho, err = dc.validate_dast_report_tristate(_valid_broker_dast(), mode="broker")
    assert (ok, fho, err) == (True, 0, None)

    bad_unv = {
        **_valid_broker_dast(),
        "status": "PASS_WITH_UNVERIFIED",
        "unverified_probes": ["appsec"],
        "appsec": {"status": "TOOL_MISSING", "passed": None, "reason": "TOOL_MISSING"},
    }
    assert dc.validate_dast_report_tristate(bad_unv, strict_ci=False, mode="broker")[0] is True
    assert dc.validate_dast_report_tristate(bad_unv, strict_ci=True, mode="broker")[0] is False
    assert dc.validate_dast_report_tristate({}, mode="broker")[0] is False
    assert dc.validate_dast_report_tristate(_valid_broker_dast(), mode="unknown")[0] is False


@pytest.mark.parametrize(
    ("mut", "mode"),
    [
        ({"sandbox_cleaned": False}, "broker"),
        ({"timed_out": True}, "broker"),
        ({"exit_code": 1}, "broker"),
        ({"holdout_passed": False}, "broker"),
        ({"profile": "builder"}, "broker"),
        (
            {"holdout_verification": {"status": "PASS", "passed": True, "mismatches": ["x"]}},
            "broker",
        ),
        ({"unverified_probes": ["ast_guard"], "status": "PASS_WITH_UNVERIFIED"}, "broker"),
        (
            {"ast_guard": {"status": "PASS", "passed": True, "executed": True, "violations": 2}},
            "broker",
        ),
        ({"dry_run": True}, "sandbox_2pc"),
        ({"profile": "invalid"}, "sandbox_2pc"),
        ({"passed": False}, "sandbox_2pc"),
        ({"status": "FAIL"}, "sandbox_2pc"),
        ({"status": "DRY_RUN"}, "rsi_sanitizer"),
        ({"timed_out": True}, "rsi_sanitizer"),
    ],
)
def test_dast_contract_rejection_matrix(mut: dict[str, object], mode: str) -> None:
    pay = {**_valid_broker_dast(), **mut}
    assert dc.validate_dast_report_tristate(pay, mode=mode)[0] is False


def test_dast_contract_sandbox_rsi_and_subreports_only() -> None:
    s2 = {"status": "PASS", "passed": True, "profile": "builder"}
    assert dc.validate_dast_report_tristate(s2, mode="sandbox_2pc")[0] is True

    rsi_ok = {
        "status": "PASS",
        "passed": True,
        "success": True,
        "timed_out": False,
        "memory_exceeded": False,
        "exit_code": 0,
    }
    assert dc.validate_dast_report_tristate(rsi_ok, mode="rsi_sanitizer")[0] is True
    assert dc.validate_dast_report_tristate({"note": "empty"}, mode="rsi_sanitizer")[0] is False

    assert dc.validate_dast_subreports_only({"profile": "builder", "sandbox_cleaned": True}) is True
    assert dc.validate_dast_subreports_only({"profile": "bad"}) is False
    assert dc.validate_dast_subreports_only({"sandbox_cleaned": False}) is False


def test_nvme_fs_ops_readonly_unlink_and_safe_rmtree(tmp_path: Path) -> None:
    ro_dir = tmp_path / "ro_tree"
    (ro_dir / "sub").mkdir(parents=True)
    ro_file = ro_dir / "sub" / "locked.txt"
    ro_file.write_text("immutable", encoding="utf-8")
    os.chmod(ro_file, stat.S_IREAD)

    nfo.unlink_cow_target(ro_file)
    assert not ro_file.exists()
    nfo.unlink_cow_target(tmp_path / "never_existed.txt")

    ro_file2 = ro_dir / "sub" / "locked2.txt"
    ro_file2.write_text("immutable2", encoding="utf-8")
    os.chmod(ro_file2, stat.S_IREAD)
    assert nfo.safe_rmtree(ro_dir) is True
    assert not ro_dir.exists()
    assert nfo.safe_rmtree(tmp_path / "already_gone") is True
    if sys.platform == "win32":
        assert str(nfo._win32_long_rmdir_path(tmp_path)).startswith("\\\\?\\")
    else:
        assert nfo._win32_long_rmdir_path(tmp_path) == tmp_path


def test_nvme_base_cache_sync_head_hit_clone_and_overlay(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / "01_blueprint").mkdir(parents=True)
    (repo / "scripts" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "tests" / "test_old.py").write_text("def test_o(): pass\n", encoding="utf-8")
    (repo / "nk_tracking" / "governance_lock.json").write_text("{}", encoding="utf-8")
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")

    assert "01_blueprint" in nbc._iter_mirror_subdir_names(repo)
    assert nbc._is_mirror_root_file(repo / "pytest.ini") is True
    assert nbc._is_mirror_root_file(repo / ".env") is False
    assert nbc._is_safe_local_dir(repo / "scripts", repo) is True
    assert nbc._is_safe_local_dir(repo, repo) is False

    cache_root = tmp_path / "cache_root"
    ign = nbc._build_mirror_ignore(repo)
    bdir = nbc.sync_nvme_base_cache(
        repo,
        ["scripts", "tests", "nk_tracking"],
        ign,
        nbc._is_mirror_root_file,
        nbc._is_safe_local_dir,
        cache_root=cache_root,
    )
    assert (bdir / "scripts" / "app.py").is_file()
    # Second sync hits head.json fast-manifest
    bdir2 = nbc.sync_nvme_base_cache(
        repo,
        ["scripts", "tests", "nk_tracking"],
        ign,
        nbc._is_mirror_root_file,
        nbc._is_safe_local_dir,
        cache_root=cache_root,
    )
    assert bdir2 == bdir

    mirror = tmp_path / "mirror"
    nbc.clone_nvme_base_to_mirror(bdir, mirror, repo_root_hint=repo)
    assert (mirror / "scripts" / "app.py").read_text(encoding="utf-8") == "x = 1\n"

    # Overlay + tombstone deletion
    stg = repo / ".staging"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "app.py").write_text("x = 2\n", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps(["tests/test_old.py"]), encoding="utf-8")
    nbc._apply_staging_overlay_to_mirror(mirror, stg, repo, exclude_lanes=True)
    assert (mirror / "scripts" / "app.py").read_text(encoding="utf-8") == "x = 2\n"
    assert not (mirror / "tests" / "test_old.py").exists()

    targets = nbc._resolve_mirror_targets(
        mirror,
        repo,
        [".staging/lanes/l1/tests/test_a.py", ".staging/lanes/l1/scripts/x.py", "./tests"],
    )
    assert targets == ["tests/test_a.py", ".staging/scripts/x.py", "tests"]
    nbc.safe_rmtree(cache_root)
