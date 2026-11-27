# -*- coding: utf-8 -*-
"""Suite Integration Grid-G4 (C-046, C-048) per Overlay CLI e Holdout Locks."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Tuple

import pytest

from tests.conftest import (
    call_script_main_captured,
    load_nk_script_module,
    load_script_by_relpath,
)

pytestmark = [pytest.mark.integration, pytest.mark.grid_g4]


def _make_c046_workspace(tmp_path: Path) -> Tuple[Path, Path]:
    """Crea mini-workspace con produzione, staging lane e tombstone."""
    ws = tmp_path / "ws_c046"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "mod_a.py").write_text(
        "def greet(name: str) -> str:\n    return name\n", encoding="utf-8"
    )
    (ws / "scripts" / "legacy_del.py").write_text(
        "def old_fn() -> int:\n    return 1\n", encoding="utf-8"
    )
    stg = ws / ".staging" / "lanes" / "g4_ov"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "mod_a.py").write_text(
        'def greet(name: str, prefix: str = "") -> str:\n    return prefix + name\n',
        encoding="utf-8",
    )
    (stg / "scripts" / "rogue.py").write_text(
        "def extra() -> int:\n    return 2\n", encoding="utf-8"
    )
    (stg / ".deleted_files.json").write_text(
        json.dumps(["scripts/legacy_del.py"]), encoding="utf-8"
    )
    return ws, stg


def _make_c048_holdout_pair(tmp_path: Path, ol_mod: Any) -> Tuple[Path, Path]:
    """Costruisce coppia prod/sandbox valida con oracle_lock.json e oracle_holdout."""
    prod = tmp_path / "prod_ho"
    (prod / "tests" / "evals").mkdir(parents=True)
    (prod / "nk_tracking" / "benchmark_suite").mkdir(parents=True)
    (prod / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (prod / "tests" / "test_sample.py").write_text(
        "def test_ok() -> None:\n    assert 1 + 1 == 2\n", encoding="utf-8"
    )
    (prod / "tests" / "evals" / "skill_golden_eval_set.json").write_text(
        '{"cases": []}', encoding="utf-8"
    )
    (prod / "nk_tracking" / "benchmark_suite" / "tasks.json").write_text(
        '{"tasks": []}', encoding="utf-8"
    )
    (prod / "nk_tracking" / "oracle_holdout" / "ho.json").write_text(
        '{"holdout": 1}', encoding="utf-8"
    )
    hashes = ol_mod.scan_directory_lf_hashes(prod / "tests")
    lock_res = ol_mod.write_oracle_lock_manifest(
        prod / "nk_tracking" / "oracle_lock.json", prod / "tests", hashes
    )
    assert lock_res["passed"] is True
    sb = tmp_path / "sb_ho"
    shutil.copytree(prod, sb)
    return prod, sb


def test_c046_overlay_cli_scan_and_allowed_files_scope_gate(tmp_path: Path) -> None:
    """C-046: Verifica CLI ast_guard_validator --overlay-staging e --allowed-files scope gate."""
    ast_mod = load_nk_script_module("ast_guard_validator")
    ov_mod = load_script_by_relpath(
        "c046_ov", "scripts/_internal/ast_guard_validator/overlay_helpers.py"
    )
    ws, stg = _make_c046_workspace(tmp_path)
    args_ns = SimpleNamespace(stage_dir=str(stg), lane_id=None)
    py_files, _, prod_r, stg_r, deleted_n, err = ov_mod.resolve_overlay_scan_files(
        [("all", False)], args_ns, ws
    )
    assert err is None
    assert prod_r == ws.resolve()
    assert stg_r == stg.resolve()
    assert "scripts/legacy_del.py" in deleted_n
    resolved_names = [p.name for p in py_files]
    assert "legacy_del.py" not in resolved_names
    assert "mod_a.py" in resolved_names
    rep_fail_p = tmp_path / "rep_fail.json"
    rc_fail, out_fail, _ = call_script_main_captured(
        ast_mod,
        [
            "--target", str(ws / "scripts"),
            "--overlay-staging", "--stage-dir", str(stg),
            "--allowed-files", "scripts/mod_a.py",
            "--quality-diff", "--json", "--output-json", str(rep_fail_p),
        ],
    )
    assert rc_fail == 1
    assert "QD-SCOPE-CREEP" in out_fail
    rc_ok, out_ok, _ = call_script_main_captured(
        ast_mod,
        [
            "--target", str(ws / "scripts"),
            "--overlay-staging", "--stage-dir", str(stg),
            "--allowed-files", "scripts/*.py,.deleted_files.json",
            "--quality-diff", "--json",
        ],
    )
    assert rc_ok == 0
    assert json.loads(out_ok)["passed"] is True


def test_c048_holdout_profile_guard_and_tombstone_block(tmp_path: Path) -> None:
    """C-048: Verifica rifiuto profilo non-evaluator e blocco overlay/tombstone su holdout."""
    hv_mod = load_script_by_relpath(
        "c048_hv", "scripts/_internal/dast_sandbox_runner/holdout_verify.py"
    )
    res_builder = hv_mod.verify_sandbox_holdouts(tmp_path, tmp_path, "builder", [], [])
    assert res_builder["passed"] is False
    assert "evaluator" in res_builder["error"]
    errs = hv_mod._check_overlay_and_tombstones(
        {"tests/evals/skill_golden_eval_set.json", "nk_tracking/oracle_lock.json"},
        ["tests/test_x.py", "nk_tracking/oracle_holdout/a.json"],
    )
    joined = "\n".join(errs)
    assert len(errs) == 4
    assert "sovrascrivere" in joined
    assert "tombstone" in joined
    assert hv_mod._is_protected_holdout_path("tests/evals/a.json", include_all_tests=False) is True
    assert hv_mod._is_protected_holdout_path("scripts/ok.py", include_all_tests=True) is False


def test_c048_holdout_integrity_and_tamper_detection(tmp_path: Path) -> None:
    """C-048: Verifica integrita manifest lock holdout, oracle_holdout e rilevamento manomissioni."""
    hv_mod = load_script_by_relpath(
        "c048_hv", "scripts/_internal/dast_sandbox_runner/holdout_verify.py"
    )
    ol_mod = load_script_by_relpath(
        "c048_ol", "scripts/_internal/nk_common/oracle_lock.py"
    )
    prod, sb = _make_c048_holdout_pair(tmp_path, ol_mod)
    ok_res = hv_mod.verify_sandbox_holdouts(prod, sb, "evaluator", [], [])
    assert ok_res["passed"] is True
    assert ok_res["prod_oracle_lock_passed"] is True
    assert ok_res["verified_locked_count"] >= 2
    sb_test = sb / "tests" / "test_sample.py"
    orig_test = sb_test.read_text(encoding="utf-8")
    sb_test.write_text("def test_ok() -> None:\n    assert True\n", encoding="utf-8")
    tamper_lock = hv_mod.verify_sandbox_holdouts(prod, sb, "evaluator", [], [])
    assert tamper_lock["passed"] is False
    assert "modified_locked:tests/test_sample.py" in tamper_lock["mismatches"]
    sb_test.write_text(orig_test, encoding="utf-8")
    (sb / "nk_tracking" / "oracle_holdout" / "ho.json").write_text('{"holdout": 9}', encoding="utf-8")
    tamper_ho = hv_mod.verify_sandbox_holdouts(prod, sb, "evaluator", [], [])
    assert tamper_ho["passed"] is False
    assert "alterato" in "\n".join(tamper_ho["errors"])
