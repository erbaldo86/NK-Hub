# -*- coding: utf-8 -*-
"""Test unitari anti-regressione per isolamento pytest_bt in BMG e overlay test in holdout_verify."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from _internal.dast_sandbox_runner import holdout_verify as dast_hv
from _internal.nk_common.oracle_lock import compute_combined_sha256, compute_lf_sha256

pytestmark = [pytest.mark.fast, pytest.mark.grid_g5]


def _make_locked_pair(tmp_path: Path) -> Tuple[Path, Path]:
    """Costruisce coppia prod/sb minima con oracle_lock.json e oracle_holdout allineati."""
    prod, sb = tmp_path / "prod", tmp_path / "sb"
    for base, mod_sample in ((prod, "def test_ok():\n    val = 2\n    assert val == 2\n"), (sb, "def test_ok():\n    val = 2\n    assert val > 1\n")):
        (base / "tests" / "evals").mkdir(parents=True)
        (base / "tests" / "holdout").mkdir(parents=True)
        (base / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
        (base / "tests" / "test_sample.py").write_text(mod_sample, encoding="utf-8")
        (base / "tests" / "evals" / "skill_golden_eval_set.json").write_text('{"cases": []}', encoding="utf-8")
        (base / "tests" / "holdout" / "secret.py").write_text("assert True\n", encoding="utf-8")
        (base / "nk_tracking" / "oracle_holdout" / "ho.json").write_text('{"holdout": 1}', encoding="utf-8")
    files_map = {
        rel: compute_lf_sha256(prod / "tests" / rel)
        for rel in ("test_sample.py", "evals/skill_golden_eval_set.json", "holdout/secret.py")
    }
    lock_payload = {"target": str((prod / "tests").resolve()), "files": files_map, "combined_sha256": compute_combined_sha256(files_map)}
    for base in (prod, sb):
        (base / "nk_tracking" / "oracle_lock.json").write_text(json.dumps(lock_payload), encoding="utf-8")
    return prod, sb


@pytest.mark.fast
def test_hotfix_bmg_uses_pytest_bt_subdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica che --basetemp punti a basetemp_dir/sys_tmp/pytest_bt dentro TEMP."""
    import _internal.builder_mutation_gate as bmg

    captured: Dict[str, Any] = {}

    def _fake_run(*, cmd: List[str], cwd: str, timeout: float, env: Dict[str, str], replace_env: bool) -> tuple[int, str, str]:
        captured.update({"cmd": cmd, "cwd": cwd, "timeout": timeout, "env": dict(env), "replace_env": replace_env})
        return 0, "", ""

    monkeypatch.setattr(bmg, "safe_subprocess_run", _fake_run)
    sb_dir, bt_dir = tmp_path / "sb", tmp_path / "bt"
    sb_dir.mkdir()
    rc, elapsed = bmg._run_sandbox_pytest_cmd(sb_dir, ["tests/test_x.py"], bt_dir, 10.0, ("-q",))
    exp_bt = f"--basetemp={(bt_dir / 'sys_tmp' / 'pytest_bt').as_posix()}"
    assert (rc, 0.0 <= elapsed < 10.0, exp_bt in captured["cmd"], f"--basetemp={(bt_dir / 'pytest_bt').as_posix()}" not in captured["cmd"], Path(captured["env"]["TEMP"]) == (bt_dir / "sys_tmp"), (bt_dir / "sys_tmp" / "pytest_bt").parent == Path(captured["env"]["TEMP"])) == (0, True, True, True, True, True)
    bmg._run_sandbox_pytest_cmd(sb_dir, ["tests/test_g6_integration.py"], bt_dir, 10.0, ("-q",))
    assert ("-k" in captured["cmd"], "not test_skill_evals_golden_set_and_contracts" in captured["cmd"]) == (True, True)
    (sb_dir / "tests" / "evals").mkdir(parents=True)
    bmg._run_sandbox_pytest_cmd(sb_dir, ["tests/test_g6_integration.py"], bt_dir, 10.0, ("-q",))
    assert "-k" not in captured["cmd"]


@pytest.mark.fast
def test_hotfix_holdout_verify_allows_regular_test_overlay(tmp_path: Path) -> None:
    """Verifica che verify_sandbox_holdouts consenta overlay di test ordinari preservando i default strict."""
    prod, sb = _make_locked_pair(tmp_path)
    res = dast_hv.verify_sandbox_holdouts(prod, sb, "evaluator", ["tests/test_sample.py"], [])
    assert (res["passed"], res["mismatches"], res["verified_locked_count"], "tests/test_sample.py" in res["overlaid_locked_files"]) == (True, [], 2, True)
    assert dast_hv._overlaid_lock_result("tests/test_a.py", include_all_tests=False) == (0, ["tests/test_a.py"], [])
    assert dast_hv._overlaid_lock_result("tests/test_a.py")[2] == ["overlaid_locked_holdout:tests/test_a.py"]
    assert dast_hv._check_single_locked_entry(sb, sb.resolve(), "test_sample.py", "0" * 64, {"tests/test_sample.py"}, set())[2] == ["overlaid_locked_holdout:tests/test_sample.py"]
    assert (dast_hv._verify_single_lock_manifest("oracle_lock.json", prod, sb, {"tests/test_sample.py"}, set())[2], dast_hv._run_all_lock_verifications(prod, sb, {"tests/test_sample.py"}, set())[2]) == (["overlaid_locked_holdout:tests/test_sample.py"], ["overlaid_locked_holdout:tests/test_sample.py"])


@pytest.mark.fast
def test_hotfix_holdout_verify_blocks_true_holdouts_and_deletions(tmp_path: Path) -> None:
    """Verifica che verify_sandbox_holdouts continui a bloccare holdout reali e cancellazioni test."""
    prod, sb = _make_locked_pair(tmp_path)
    assert dast_hv.verify_sandbox_holdouts(prod, sb, "evaluator", ["tests/holdout/secret.py"], [])["passed"] is False
    assert dast_hv.verify_sandbox_holdouts(prod, sb, "evaluator", ["tests/evals/skill_golden_eval_set.json"], [])["passed"] is False
    assert dast_hv.verify_sandbox_holdouts(prod, sb, "evaluator", [], ["tests/test_sample.py"])["passed"] is False
    assert dast_hv._overlaid_lock_result("tests/holdout/secret.py", include_all_tests=False)[2] == ["overlaid_locked_holdout:tests/holdout/secret.py"]
