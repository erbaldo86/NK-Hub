# -*- coding: utf-8 -*-
"""Suite Integration Grid-G4 (C-046, C-048) per Overlay CLI e Holdout Locks."""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from typing import Any, List, Tuple

import pytest

from tests.conftest import (
    call_script_main_captured,
    load_nk_script_module,
    load_script_by_relpath,
)

from _internal.ast_guard_validator import (  # noqa: E402
    cli_helpers as agv_cli,
    frontend_static_checker as fe_chk,
    overlay_helpers as ov_hlp,
    reexports as agv_reexp,
    signature_collector as sig_col_mod,
)
from _internal.dast_sandbox_runner import (  # noqa: E402
    cli as dast_cli,
    constants as dast_const,
    e2e_and_audit as dast_ea,
    fe_shadow as dast_fes,
    fuzzer as dast_fuzz,
    holdout_assets_helpers as dast_hah,
    holdout_verify as dast_hv,
    process_runner as dast_pr,
    sandbox_fs as dast_sfs,
    staging_overlay as dast_so,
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
    args_ns = types.SimpleNamespace(stage_dir=str(stg), lane_id=None)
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


def _fail_sub_runner(*_a: Any, **_k: Any) -> Any:
    raise RuntimeError("boom")


class _FakeAsyncFuzzProc:
    pid = 999
    returncode = 0

    async def communicate(self) -> tuple[bytes, bytes]:
        return b"ok_out", b""

    def kill(self) -> None:
        return None

    async def wait(self) -> int:
        return 0


def _make_fake_aio_facade(fake_aio: object) -> object:
    def _facade(name: str, default: object) -> object:
        if name == "asyncio":
            return fake_aio
        if name == "_create_kill_on_close_job":
            return lambda *_a, **_k: 11
        if name in ("_assign_pid_to_job", "_resume_process_primary_thread"):
            return lambda *_a, **_k: True
        if name == "_close_job_handle_safe":
            return lambda *_a, **_k: None
        return default

    return _facade


def test_g4_sandbox_fs_copy_tree_and_cycle_guards(tmp_path: Path) -> None:
    """Copre rami di sandbox_fs.py (_truncate_utf8_bytes, cycle guard, copy_tree, holdout strip)."""
    load_nk_script_module("dast_sandbox_runner")
    sb_fs = importlib.import_module("_internal.dast_sandbox_runner.sandbox_fs")

    assert sb_fs._truncate_utf8_bytes(b"abc", 0) == ""
    trunc = sb_fs._truncate_utf8_bytes("ciao €uro".encode("utf-8"), 6)
    assert len(trunc.encode("utf-8")) <= 6
    assert sb_fs._is_sandbox_cycle_dir(tmp_path / "nk_sandbox_cycle") is True
    pkg = tmp_path / "pkg_root"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__pycache__").mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "app.py").write_text("X = 1\n", encoding="utf-8")
    (pkg / "sub" / "mod.py").write_text("Y = 2\n", encoding="utf-8")
    (pkg / "__pycache__" / "app.pyc").write_bytes(b"00")
    with sb_fs.ShadowSandbox("sb_g4_tree_fast") as sb:
        rel_entry, py_roots = sb_fs.copy_script_package_context(sb, pkg / "app.py")
        assert rel_entry == "pkg_root/app.py"
        assert (sb.sandbox_dir / "pkg_root" / "sub" / "mod.py").is_file()
        assert not (sb.sandbox_dir / "pkg_root" / "__pycache__").exists()
        assert sb.copy_file(pkg / "app.py", "extra_dir/").name == "app.py"
        sb.write_file("tests/evals/e.json", "{}")
        sb.write_file("nk_tracking/tensor_sessions/a.json", "{}")
        stripped = sb_fs._strip_builder_holdouts_from_sandbox(sb.sandbox_dir)
        assert ("tests/evals" in stripped and "nk_tracking/tensor_sessions" in stripped)
        assert py_roots[0] == str(sb.sandbox_dir)


def test_g4_fe_shadow_blocks_evasion_and_copies_project(
    isolated_nk_env: Path, tmp_path: Path,
) -> None:
    """[C-047] Verifica blocco bypass wrapper/shell/node e copia file progetto in shadow_dir."""
    from _internal.dast_sandbox_runner import fe_shadow

    for bad in (
        "npx -y npm install lodash", "npx --yes --silent -p foo npm i bar",
        'npx --call="npm install"', 'npx -c="npm install"', "npx --package=lodash npm install",
        "npm un lodash", "npm prune", "npm audit fix",
        "cmd /c rmdir /s /q node_modules", 'powershell -Command "Remove-Item node_modules"',
        "node -e \"require('fs').rmSync('node_modules')\"",
        "node -e=\"require('fs').rmSync('node_modules')\"",
        "node -p=\"require('child_process').execSync('npm install')\"",
    ):
        with pytest.raises(ValueError):
            fe_shadow.assert_no_node_modules_mutation_cmd(bad)

    fe_proj = tmp_path / "fe_copy"
    (fe_proj / "src").mkdir(parents=True)
    (fe_proj / ".staging").mkdir(parents=True)
    (fe_proj / "node_modules/pkg").mkdir(parents=True)
    (fe_proj / "package.json").write_text('{"scripts":{"test":"vitest"}}', encoding="utf-8")
    (fe_proj / "src/app.ts").write_text("export const x = 1;\n", encoding="utf-8")
    (fe_proj / ".staging/stg.txt").write_text("skip\n", encoding="utf-8")
    (fe_proj / "node_modules/pkg/i.js").write_text("skip\n", encoding="utf-8")

    with fe_shadow.FrontendShadowSandbox(fe_proj, lane_id="g4_fe_cp") as sb:
        assert sb.shadow_dir is not None
        assert ((sb.shadow_dir / "package.json").is_file(), (sb.shadow_dir / "src/app.ts").is_file()) == (True, True)
        assert ((sb.shadow_dir / ".staging").exists(), (sb.shadow_dir / "node_modules").exists()) == (False, False)


def test_g4_fe_shadow_port_28999_and_lease_release(
    isolated_nk_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-047] Verifica rilascio lease in finally e port_min <= port_max quando fe_port == 28999."""
    from _internal.dast_sandbox_runner import fe_shadow
    from _internal.nk_common import lane_leases

    proj = tmp_path / "fe_lease"
    proj.mkdir()
    (proj / "package.json").write_text('{"scripts":{"test":"vitest"}}', encoding="utf-8")
    with pytest.raises(RuntimeError):
        fe_shadow.evaluate_frontend_test_suite(proj, {}, 5.0, _fail_sub_runner, lane_id="g4_lease_err")
    assert not any(str(r.get("lease_id", "")).startswith("fe_eval_") for r in lane_leases.list_active_leases(prune_dead=False))

    recorded: List[tuple[int, int]] = []

    def _stub_alloc(lane: str, *, port_min: int = 18000, port_max: int = 28999, **_k: Any) -> int:
        recorded.append((port_min, port_max))
        return 18001 if lane.endswith("_be2") else 28999

    monkeypatch.setattr(fe_shadow, "allocate_lane_loopback_port", _stub_alloc)
    with fe_shadow.FrontendShadowSandbox(proj, lane_id="g4_pmax") as sb:
        assert (sb.fe_port, sb.be_port, len(recorded)) == (28999, 18001, 3)
        assert recorded[-1][0] <= recorded[-1][1]


def test_g4_somega_m05_fe_shadow_staging_overlay(isolated_nk_env: Path, tmp_path: Path) -> None:
    """[S-OMEGA] [M-05] Verifica overlay staging/lane e tombstone .deleted_files.json in FrontendShadowSandbox."""
    from _internal.dast_sandbox_runner import fe_shadow

    fe_proj = tmp_path / "fe_ov"
    (fe_proj / "src").mkdir(parents=True)
    (fe_proj / "package.json").write_text('{"scripts":{"test":"vitest"}}', encoding="utf-8")
    (fe_proj / "src" / "keep.ts").write_text("old", encoding="utf-8")
    (fe_proj / "src" / "remove.ts").write_text("del", encoding="utf-8")

    lane_stg = fe_proj / ".staging" / "lanes" / "g4_fe_ov"
    (lane_stg / "src").mkdir(parents=True)
    (lane_stg / "src" / "keep.ts").write_text("staged_new", encoding="utf-8")
    (lane_stg / "src" / "added.ts").write_text("added", encoding="utf-8")
    (lane_stg / ".deleted_files.json").write_text(json.dumps(["src/remove.ts"]), encoding="utf-8")

    with fe_shadow.FrontendShadowSandbox(fe_proj, lane_id="g4_fe_ov", overlay_staging=True) as sb:
        assert sb.shadow_dir is not None
        got = (
            (sb.shadow_dir / "src" / "keep.ts").read_text(encoding="utf-8"),
            (sb.shadow_dir / "src" / "added.ts").is_file(),
            (sb.shadow_dir / "src" / "remove.ts").exists(),
            (fe_proj / "src" / "remove.ts").is_file(),
        )
    assert got == ("staged_new", True, False, True)


def test_g4_dast_sandbox_fs_copy_and_cleanup(tmp_path: Path) -> None:
    """[C-047] Copre ShadowSandbox copy_file (FileNotFound/existing dir/overwrite), write bytes, readonly strip e finalizer."""
    src_f = tmp_path / "sample.py"
    src_f.write_text("X = 1\n", encoding="utf-8")
    with dast_sfs.ShadowSandbox("sb_g4_cp_edge") as sb_cp:
        with pytest.raises(FileNotFoundError):
            sb_cp.copy_file(tmp_path / "absent.py")
        (sb_cp.sandbox_dir / "existing_d").mkdir()
        tree_d = tmp_path / "pkg_tree"
        (tree_d / "__pycache__").mkdir(parents=True)
        (tree_d / "__pycache__" / "x.pyc").write_bytes(b"0")
        (tree_d / "a.py").write_text("X = 1\n", encoding="utf-8")
        (tree_d / "b.pyc").write_bytes(b"1")
        (tree_d / "empty_sub").mkdir()
        c_first = dast_sfs._copy_tree_to_sandbox(sb_cp, tree_d, "pkg_dst", overwrite=False, max_files=1)
        c_skip = dast_sfs._copy_tree_to_sandbox(sb_cp, tree_d, "pkg_dst", overwrite=False)
        from _internal.dast_sandbox_runner import sandbox_fs_tree as sft

        c_trail = sb_cp.copy_file(src_f, "trail_d/").parent.name
        c_exist = sb_cp.copy_file(src_f, "existing_d").parent.name
    sb = dast_sfs.ShadowSandbox("sb_g4_life_1")
    written = sb.write_file("raw.bin", b"\x00\x01")
    raw_bytes = written.read_bytes()
    copied_def = sb.copy_file(src_f)
    sb.write_file("sub/sample.py", "OLD")
    copied_over = sb.copy_file(src_f, "sub/sample.py").read_text(encoding="utf-8")
    ro_f = sb.write_file("nk_tracking/tensor_sessions/ro.json", "{}")
    os.chmod(ro_f, stat.S_IREAD)
    sb.write_file("tests/evals/e.json", "{}")
    stripped = dast_sfs._strip_builder_holdouts_from_sandbox(sb.sandbox_dir)
    san_env = dast_sfs._build_sanitized_sandbox_env({"MY_TOKEN": "sec", "SAFE_G4": "ok"})

    async def _async_sb() -> bool:
        async with dast_sfs.ShadowSandbox("sb_g4_async") as asb:
            return asb.write_file("a.txt", "1").is_file()

    sb.cleanup()
    sb.cleanup()
    pairs = (
        (c_exist, "existing_d"),
        (c_trail, "trail_d"),
        ((c_first, c_skip, dast_sfs._copy_tree_to_sandbox(sb_cp, tmp_path / "nk_sandbox_x", "dst")), (1, 0, 0)),
        ((sft._is_sandbox_cycle_dir(Path(tempfile.gettempdir())), sft._is_sandbox_cycle_dir(tree_d), sft._should_copy_child_pkg(tree_d / "empty_sub"), sft._should_copy_child_pkg(tree_d)), (True, False, False, True)),
        ((raw_bytes, copied_def.name, copied_over, "nk_tracking/tensor_sessions" in stripped, "tests/evals" in stripped), (b"\x00\x01", "sample.py", "X = 1\n", True, True)),
        ((dast_sfs._truncate_utf8_bytes(b"abc", 0), dast_sfs._validate_sandbox_id(None).startswith("nk_sandbox_"), "MY_TOKEN" not in san_env, san_env.get("SAFE_G4")), ("", True, True, "ok")),
        ((asyncio.run(_async_sb()), sb.sandbox_dir.exists()), (True, False)),
    )
    for got, exp in pairs:
        assert got == exp


def test_g4_dast_staging_overlay_prepare_and_snapshot(tmp_path: Path) -> None:
    """[C-047] Copre prepare_staging_overlay, _collect_safe_staging_files, _copy_allowed_root_files e .github mirror."""
    ws = tmp_path / "ws_ov_prep"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".github").mkdir()
    (ws / ".github" / "ci.yml").write_text("name: ci\n", encoding="utf-8")
    (ws / "custom_dir").mkdir()
    (ws / "custom_dir" / "mod.py").write_text("A = 1\n", encoding="utf-8")
    (ws / "root.py").write_text("R = 1\n", encoding="utf-8")
    (ws / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (ws / "scripts" / "del_me.py").write_text("x=1\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "l_ov" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l_ov" / "scripts" / "__pycache__").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l_ov" / "scripts" / "__pycache__" / "a.pyc").write_bytes(b"0")
    (ws / ".staging" / "lanes" / "l_ov" / "scripts" / "new.py").write_text("y=2\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "l_ov" / ".deleted_files.json").write_text(json.dumps(["scripts/del_me.py"]), encoding="utf-8")
    with dast_so.nvme_staging_snapshot_ctx(ws / ".staging" / "lanes" / "l_ov", "l_ov") as snap_stg:
        with dast_sfs.ShadowSandbox("sb_g4_ov_prep") as sb:
            ov, dels, _ = dast_so.prepare_staging_overlay(ws, snap_stg, sb, "evaluator", lane_id="l_ov")
            assert (
                "scripts/new.py" in ov,
                "scripts/del_me.py" in dels,
                not (sb.sandbox_dir / "scripts" / "del_me.py").exists(),
                (sb.sandbox_dir / ".github" / "ci.yml").is_file(),
                (sb.sandbox_dir / "custom_dir" / "mod.py").is_file(),
                (sb.sandbox_dir / "root.py").is_file(),
                not (sb.sandbox_dir / ".env").exists(),
            ) == (True, True, True, True, True, True, True)


def test_g4_dast_cli_script_mount_and_pythonpath(tmp_path: Path) -> None:
    """[C-047] Copre _resolve_hub_repo_root, _mount_script_into_overlay e _compose_sandbox_pythonpath."""
    assert dast_cli._resolve_hub_repo_root().is_dir()
    ov_root, stg_dir = tmp_path / "ov", tmp_path / "ov" / ".staging"
    (stg_dir / "scripts").mkdir(parents=True)
    (ov_root / "tests" / "evals").mkdir(parents=True)
    s1 = stg_dir / "scripts" / "p.py"
    s2 = ov_root / "tests" / "evals" / "h.py"
    s1.write_text("x=1\n", encoding="utf-8")
    s2.write_text("x=1\n", encoding="utf-8")
    with dast_sfs.ShadowSandbox("sb_g4_mount") as sb:
        rel1, roots1 = dast_cli._mount_script_into_overlay(sb, s1, ov_root, stg_dir, "builder", dast_sfs.copy_script_package_context, dast_const._BUILDER_STRIP_PATHS)
        assert rel1 == "scripts/p.py" and len(roots1) == 2
        with pytest.raises(ValueError, match="holdout"):
            dast_cli._mount_script_into_overlay(sb, s2, ov_root, stg_dir, "builder", dast_sfs.copy_script_package_context, dast_const._BUILDER_STRIP_PATHS)
        pp = dast_cli._compose_sandbox_pythonpath(sb.sandbox_dir, roots1, s1, "evaluator", False)
        assert str(sb.sandbox_dir) in pp


def test_g4_dast_fuzzer_run_in_sandbox_stubbed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre DASTSandboxRunner.run_in_sandbox stub asyncio e fe_cmd_guard edge vectors."""
    from _internal.dast_sandbox_runner import fe_cmd_guard as dast_feg

    async def _fake_exec(*_a: object, **_k: object) -> _FakeAsyncFuzzProc:
        return _FakeAsyncFuzzProc()

    fake_aio = types.SimpleNamespace(
        subprocess=types.SimpleNamespace(PIPE=-1, DEVNULL=-3),
        CancelledError=asyncio.CancelledError,
        sleep=asyncio.sleep,
        create_task=asyncio.create_task,
        create_subprocess_exec=_fake_exec,
    )
    monkeypatch.setattr(dast_fuzz, "_facade_attr", _make_fake_aio_facade(fake_aio))
    runner = dast_fuzz.DASTSandboxRunner(dast_const.SandboxConfig(timeout_sec=2.0, poll_interval_sec=0.01))
    with dast_sfs.ShadowSandbox("sb_g4_fuzz_stub") as sb:
        rep = asyncio.run(runner.run_in_sandbox(sb, [sys.executable, "-c", "pass"]))
    closed_jobs: list[object] = []
    fail_assign_map = {
        "asyncio": fake_aio,
        "_create_kill_on_close_job": lambda *_a: 11,
        "_assign_pid_to_job": lambda *_a: False,
        "_close_job_handle_safe": lambda jh: closed_jobs.append(jh),
    }
    monkeypatch.setattr(dast_fuzz, "_facade_attr", lambda n, d: fail_assign_map.get(n, d))
    with dast_sfs.ShadowSandbox("sb_g4_fuzz_fail_assign") as sb_fail:
        with pytest.raises(RuntimeError, match="AssignProcessToJobObject"):
            asyncio.run(runner.run_in_sandbox(sb_fail, [sys.executable, "-c", "pass"]))
    fail_create_map = {"asyncio": fake_aio, "_create_kill_on_close_job": lambda *_a: None}
    monkeypatch.setattr(dast_fuzz, "_facade_attr", lambda n, d: fail_create_map.get(n, d))
    with dast_sfs.ShadowSandbox("sb_g4_fuzz_fail_create") as sb_none:
        with pytest.raises(RuntimeError, match="Job Object"):
            asyncio.run(runner.run_in_sandbox(sb_none, [sys.executable, "-c", "pass"]))
    assert closed_jobs == [11]
    for bad_cmd in ('npx --call "npm install"', "yarn", "pnpm exec -- rm -rf node_modules", "npm audit fix", "node -e \"fs.rmSync('node_modules')\"", "cmd /c del node_modules"):
        with pytest.raises(ValueError):
            dast_feg.assert_no_node_modules_mutation_cmd(bad_cmd)
    assert (rep.success, rep.exit_code, "ok_out" in rep.stdout, dast_feg.assert_no_node_modules_mutation_cmd("npm test")) == (True, 0, True, None)
    _ = tmp_path


def test_g4_ast_guard_cli_errors_non_json_and_allowed(tmp_path: Path) -> None:
    """[C-046] Copre CLI error paths (rc=2), non-json PASS/FAIL, IO_ERROR e --output-json."""
    ast_mod = load_nk_script_module("ast_guard_validator")
    err_json = tmp_path / "err_rep.json"
    rc_miss, out_miss, _ = call_script_main_captured(ast_mod, ["--target", str(tmp_path / "absent.py"), "--output-json", str(err_json), "--json"])
    assert (rc_miss, err_json.is_file(), json.loads(out_miss)["sast_critical"]) == (2, True, 1)
    rc_miss_txt, out_txt, _ = call_script_main_captured(ast_mod, ["--target", str(tmp_path / "absent.py")])
    assert (rc_miss_txt, "[ERROR]" in out_txt) == (2, True)
    f_not_dir = tmp_path / "not_a_dir.py"
    f_not_dir.write_text("x = 1\n", encoding="utf-8")
    assert call_script_main_captured(ast_mod, ["--stage-dir", str(f_not_dir), "--json"])[0] == 2
    assert call_script_main_captured(ast_mod, ["--target", "", "--json"])[0] == 2
    ws = tmp_path / "ws_cli_io"
    (ws / "scripts").mkdir(parents=True)
    ok_py = ws / "scripts" / "ok.py"
    ok_py.write_text("def add(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    rc_pass, out_pass, _ = call_script_main_captured(ast_mod, ["--target", str(ok_py)])
    assert (rc_pass, "[PASS]" in out_pass) == (0, True)
    bad_bytes = ws / "scripts" / "bad_enc.py"
    bad_bytes.write_bytes(b"\xff\xfe\xfd")
    rc_io, out_io, _ = call_script_main_captured(ast_mod, ["--target", str(bad_bytes)])
    assert (rc_io, "[FAIL]" in out_io) == (1, True)


def test_g4_overlay_helpers_edge_targets_and_errors(tmp_path: Path) -> None:
    """[C-046] Copre resolve_overlay_scan_files su errori/tombstone/staging-only e collect_overlay_frontend_files."""
    ws = tmp_path / "ws_ov_edge"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "skip_l" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "stg_only.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "ok.ts").write_text("export const a = 1;\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "del.ts").write_text("export const d = 1;\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "skip_l" / "scripts" / "ignored.ts").write_text("export const s = 1;\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text("{broken", encoding="utf-8")
    ns = types.SimpleNamespace(stage_dir=None, lane_id=None)
    assert ov_hlp.resolve_overlay_scan_files([("all", False)], ns, ws)[5] is not None
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/del.ts"]), encoding="utf-8")
    assert ov_hlp.resolve_overlay_scan_files([("", False)], ns, ws)[5] is not None
    assert ov_hlp.resolve_overlay_scan_files([(str(ws / "missing"), True)], ns, ws)[5] is not None
    assert ov_hlp.resolve_overlay_scan_files([(str(ws / ".staging" / "scripts" / "stg_only.py"), True)], ns, ws)[5] is not None
    assert ov_hlp.resolve_overlay_scan_files([(str(ws / "scripts" / "no_such.py"), False)], ns, ws)[5] is not None
    py_f, tgts, pr, sr, dset, err = ov_hlp.resolve_overlay_scan_files([(str(ws / "scripts" / "stg_only.py"), False)], ns, ws)
    assert err is None and [p.name for p in py_f] == ["stg_only.py"]
    fe_f = ov_hlp.collect_overlay_frontend_files([ws / "scripts"], pr, sr, dset, [".ts"], ["node_modules"])
    assert [p.name for p in fe_f] == ["ok.ts"]


def test_g4_reexports_deep_chain_and_prod_roots(tmp_path: Path) -> None:
    """[C-041] Copre catena re-export su lane staging, wildcard, broken import e _resolve_local_import_roots."""
    ws = tmp_path / "ws_re_deep"
    (ws / "scripts" / "pkg").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1" / "scripts" / "pkg").mkdir(parents=True)
    (ws / "scripts" / "pkg" / "base.py").write_text("class ProdCls:\n    def m(self) -> int:\n        return 1\ndef pub_fn(a: int) -> int:\n    return a\n_PRIV = 1\n", encoding="utf-8")
    stg_pkg = ws / ".staging" / "lanes" / "l1" / "scripts" / "pkg"
    (stg_pkg / "broken.py").write_text("def bad(:\n", encoding="utf-8")
    (stg_pkg / "mid.py").write_text("from pkg.base import *\nfrom .broken import X\n_LAZY_EXPORT_MAP = {'LzCls': ('pkg.base', 'ProdCls')}\n", encoding="utf-8")
    (stg_pkg / "top.py").write_text("from .mid import ProdCls as AliasP, pub_fn, LzCls\n", encoding="utf-8")
    top_p = stg_pkg / "top.py"
    roots, cur_d = agv_reexp._resolve_local_import_roots(str(top_p))
    assert (ws / "scripts") in roots and cur_d == stg_pkg.resolve()
    col = sig_col_mod.SignatureCollector()
    tree = __import__("ast").parse(top_p.read_text(encoding="utf-8"))
    col.visit(tree)
    agv_reexp._resolve_local_import_exports(tree, col, roots, cur_d, False, {top_p.resolve()}, {})
    assert {"AliasP", "LzCls"}.issubset(col.classes)
    assert "pub_fn" in col.signatures and "_PRIV" not in col.defined_globals


def test_g4_frontend_static_checker_dir_and_pre_code(tmp_path: Path) -> None:
    """[C-044] Copre scan_frontend_directory, pre_code, scope_checker e sast_node_checks."""
    import ast as _ast
    from _internal.ast_guard_validator import sast_checker, scope_checker

    ws = tmp_path / "ws_fe_dir"
    (ws / "src").mkdir(parents=True)
    (ws / "node_modules" / "pkg").mkdir(parents=True)
    (ws / ".staging" / "src").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l_skip" / "src").mkdir(parents=True)
    (ws / "src" / "app.ts").write_text("const old = eval('0');\n", encoding="utf-8")
    (ws / ".staging" / "src" / "app.ts").write_text("const old = eval('0');\nconst nw = eval('1');\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "l_skip" / "src" / "bad.ts").write_text("eval('9');\n", encoding="utf-8")
    (ws / "node_modules" / "pkg" / "v.js").write_text("eval('9');\n", encoding="utf-8")
    viols_stg = fe_chk.scan_frontend_directory(ws / ".staging")
    viols_single = fe_chk.scan_frontend_directory(ws / ".staging" / "src" / "app.ts", pre_root=ws / "src")
    fe_diff_ok = fe_chk.scan_frontend_code("const a = eval('1');\nconst b = 1;\n", "src/a.ts", pre_code="const a = eval('1');\n")
    fe_xss = fe_chk.scan_frontend_code("<div dangerouslySetInnerHTML={{__html: x}} />", "src/a.tsx")
    sc_src = "from __future__ import annotations\ng = 1\ndef f(arr, cm):\n    global g\n    g += 1\n    x: MissingT = 1\n    arr[0] = x\n    with cm as w:\n        del arr[0], w\n    try:\n        y = 1\n    except Exception as ex:\n        return (ex, y)\n"
    sc_chk = scope_checker.ScopeIntegrityChecker(set())
    sc_chk.visit(_ast.parse(sc_src))
    sast_src = (
        "import os, sys, ctypes\n"
        "p = root / '../x'\ns = 'PYTEST_' + 'CURRENT_TEST'\n"
        "k1 = sys.modules['pickle']\n"
        "k2 = sys.modules['pytest']\nk3 = locals()['x']\n"
        "w = ctypes.windll\nm = obj.__subclasses__\nf_ref = os.system\n"
    )
    sa_chk = sast_checker.SASTConstructChecker(target_file="src_app/api.py")
    sa_chk.visit(_ast.parse(sast_src))
    sa_ids = {v.symbol_name for v in sa_chk.violations}
    pairs = (
        (fe_chk.scan_frontend_directory(tmp_path / "absent"), []),
        ((len(viols_stg), viols_stg[0].line_number), (1, 2)),
        ((len(viols_single), viols_single[0].rule_id), (1, "FE-DYNAMIC-EXEC")),
        ((fe_diff_ok, len(fe_xss) >= 1, len(fe_chk.scan_frontend_directory(ws / "src" / "app.ts"))), ([], True, 1)),
        (sc_chk.violations, []),
        ({"Path.traversal", "SAST-GAMING-D01", "sys.modules", "ctypes.windll", "__subclasses__", "os.system"}.issubset(sa_ids), True),
    )
    for got, exp in pairs:
        assert got == exp


def test_g4_dast_staging_overlay_data_limit_and_tombstones(tmp_path: Path) -> None:
    """[C-047] Copre _parse_deleted_files_manifest, _resolve_lane_staging_dir, snapshot errore/assente e porta."""
    del_m = tmp_path / ".deleted_files.json"
    assert dast_so._parse_deleted_files_manifest(del_m) == []
    del_m.write_text(json.dumps(["  "]), encoding="utf-8")
    with pytest.raises(ValueError, match="non vuota"):
        dast_so._parse_deleted_files_manifest(del_m)
    ws = tmp_path / "ws_so"
    (ws / ".staging" / "lanes" / "l1").mkdir(parents=True)
    assert dast_so._resolve_lane_staging_dir(ws.resolve(), ws / ".staging", "l1").name == "l1"
    absent_stg = ws / "no_stg"
    assert dast_so.snapshot_overlay_staging_to_nvme(absent_stg, None) == (absent_stg, None)
    dast_so.cleanup_nvme_staging_snapshot(None)
    port = dast_so.allocate_dast_port("g4_so_p", repo_root=ws, lease_id="dast_g4_test_p")
    rep_p = dast_so.resolve_dast_lane_report_path(tmp_path, "g4_so_p", repo_root=ws)
    assert port >= 18000 and "g4_so_p" in rep_p.name


def test_g4_dast_cli_script_overlay_and_save_poc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-047] Copre _mount_script_into_overlay, _run_overlay_cli, _run_script_cli, --fe-cmd e main()."""
    ws = tmp_path / "ws_cli_sc"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging").mkdir(parents=True)
    (ws / "nk_tracking").mkdir(parents=True)
    prod_sc = ws / "scripts" / "p_sc.py"
    prod_sc.write_text("print('hi')\n", encoding="utf-8")
    ext_sc = tmp_path / "p_sc.py"
    ext_sc.write_text("print('ext')\n", encoding="utf-8")
    with dast_sfs.ShadowSandbox("sb_g4_cli_sc") as sb:
        rel_p, _ = dast_cli._mount_script_into_overlay(sb, prod_sc, ws, ws / ".staging", "evaluator", dast_sfs.copy_script_package_context, dast_const._BUILDER_STRIP_PATHS)
        sb.write_file("p_sc.py", "existing")
        rel_ext, _ = dast_cli._mount_script_into_overlay(sb, ext_sc, ws, ws / ".staging", "evaluator", dast_sfs.copy_script_package_context, dast_const._BUILDER_STRIP_PATHS)
        assert (rel_p, rel_ext.startswith("_nk_poc_")) == ("scripts/p_sc.py", True)

    class _StubRunner:
        def __init__(self, _cfg: Any) -> None:
            pass

        async def run_in_sandbox(self, sb: Any, _cmd: Any, **_k: Any) -> dast_const.SandboxTelemetryReport:
            return dast_const.SandboxTelemetryReport(
                sandbox_id=sb.sandbox_id, sandbox_dir=str(sb.sandbox_dir), command=["py"],
                exit_code=0, duration_sec=0.01, peak_memory_bytes=0, timed_out=False,
                memory_exceeded=False, stdout="ok", stderr="", success=True,
            )

    monkeypatch.setattr(dast_fuzz, "DASTSandboxRunner", _StubRunner)
    out_rep = tmp_path / "poc_out.json"
    rc = dast_cli.main(["--script", str(prod_sc), "--overlay-staging", str(ws), "--profile", "evaluator", "--output", str(out_rep)])
    args_ov = dast_cli._build_cli_parser().parse_args(["--overlay-staging", str(ws), "--lane-id", "l1", "--report-to-tracking", "--json"])
    rc_ov = dast_cli._run_overlay_cli(args_ov, lambda **_k: {"status": "PASS", "passed": True, "overlay_files_count": 1}, dast_pr.write_atomic_dast_report)
    out_txt = capsys.readouterr().out
    assert (rc, out_rep.is_file(), "[DAST-SANDBOX]" in out_txt, rc_ov, "tracking_report_file" in out_txt) == (0, True, True, 0, True)
    assert (dast_cli.main(["--script", str(tmp_path / "missing.py")]), dast_cli.main(["--script", str(prod_sc), "--overlay-staging", str(tmp_path / "no_ov"), "--json"]), dast_cli.main([]), dast_cli.main(["--profile", "builder", "--verify-holdout"])) == (1, 1, 0, 1)
    monkeypatch.setattr(dast_cli, "_run_overlay_cli", lambda *_a: 0)
    monkeypatch.setattr(dast_fes, "run_fe_shadow_cli_command", lambda *_a, **_k: 0)
    monkeypatch.setattr(importlib.import_module(f"{dast_cli.__package__}.fe_shadow"), "run_fe_shadow_cli_command", lambda *_a, **_k: 0)
    monkeypatch.setattr(dast_cli, "run_fe_shadow_cli_command", lambda *_a, **_k: 0, raising=False)
    assert (dast_cli.main(["--verify-holdout", "--profile", "evaluator"]), dast_cli.main(["--fe-cmd", "npm test", "--overlay-staging", str(tmp_path), "--json"])) == (0, 0)


def test_g4_ast_guard_cli_quality_diff_and_lane(tmp_path: Path) -> None:
    """[C-046] Copre ast_guard_validator --lane-id --overlay-staging --quality-diff --allowed-files su Python + FE."""
    ast_mod = load_nk_script_module("ast_guard_validator")
    ws_ok = tmp_path / "ws_agv_cli"
    (ws_ok / ".staging" / "scripts").mkdir(parents=True)
    (ws_ok / ".staging" / "scripts" / "ok.py").write_text("def add(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    rc_ok, out_ok, _ = call_script_main_captured(ast_mod, ["--target", str(ws_ok), "--overlay-staging", "--quality-diff", "--allowed-files", "scripts/*.py", "--json"])
    assert (rc_ok, json.loads(out_ok)["passed"]) == (0, True)
    ws = tmp_path / "ws_lane_qd"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "m.py").write_text("def api(x: int) -> int:\n    return x\n", encoding="utf-8")
    lane_dir = ws / ".staging" / "lanes" / "lane_qd"
    (lane_dir / "scripts").mkdir(parents=True)
    (lane_dir / "scripts" / "m.py").write_text("def api(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (lane_dir / "src_app").mkdir(parents=True)
    (lane_dir / "src_app" / "ui.tsx").write_text("export const a = eval('1');\n", encoding="utf-8")
    out_j = tmp_path / "qd_lane.json"
    rc_bad, out_bad, _ = call_script_main_captured(
        ast_mod,
        ["--target", str(lane_dir), "--overlay-staging", "--lane-id", "lane_qd", "--quality-diff", "--allowed-files", "scripts/*.py,src_app/*.tsx", "--output-json", str(out_j)],
    )
    assert (rc_bad, out_j.is_file(), "FE-DYNAMIC-EXEC" in out_bad) == (1, True, True)


def test_g4_dast_e2e_audit_full_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-048] Copre _run_ast_guard_on_sandbox, _run_sandbox_suite_dispatch, _persist_diagnostic_report e flow."""
    p_json = dast_ea._parse_ast_guard_output(1, '{"passed": false, "files_scanned": 2, "total_violations": 0}', "")
    p_txt = dast_ea._parse_ast_guard_output(1, "- [HIGH] bad\n", "err")
    pt_dots = dast_ea._build_pytest_metrics(0, "... [100%]\n", "", 0.1)
    pt_skip = dast_ea._build_pytest_metrics(0, "1 passed, 1 skipped\n", "", 0.1)
    pt_empty = dast_ea._build_pytest_metrics(5, "no tests ran\n", "", 0.1)
    env = dast_ea._build_shadow_probe_env(lambda: {"NK_CONVERSATION_ID": "x"}, str(tmp_path), tmp_path)
    assert (p_json["passed"], p_json["violations"], p_txt["violations"], pt_dots["tests_passed"], pt_skip["passed"], pt_empty["no_tests_collected"], "NK_CONVERSATION_ID" not in env) == (False, 1, 1, 3, False, True, True)
    assert dast_ea.run_staging_shadow_verification(tmp_path / "absent")["passed"] is False
    monkeypatch.setattr(dast_ea, "_resolve_prod_ast_guard_path", lambda **_k: tmp_path / "no_agv.py")
    miss_ast = dast_ea._run_ast_guard_on_sandbox(tmp_path, {}, 5.0, lambda *_a, **_k: None, sys)
    monkeypatch.undo()
    boom_ast = dast_ea._run_ast_guard_on_sandbox(tmp_path, {}, 5.0, lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("agv crash")), sys)
    payload_err: dict[str, Any] = {}
    dast_ea._persist_diagnostic_report(payload_err, lambda *_a, **_k: (_ for _ in ()).throw(OSError("disk full")), lane_id="l1", repo_root=tmp_path)
    disp_empty = dast_ea._run_sandbox_suite_dispatch(tmp_path, tmp_path, {}, 5.0, lambda *_a, **_k: None, sys, types, None)
    assert (miss_ast["executed"], boom_ast["passed"], "disk full" in payload_err["diagnostic_warning"], disp_empty["executed"]) == (False, False, True, False)
    ws = tmp_path / "ws_ea_ok"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "tests" / "test_a.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    monkeypatch.setattr(dast_ea, "_run_job_isolated_subprocess", lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, '{"passed": true, "files_scanned": 1, "total_violations": 0}' if "ast_guard" in " ".join(cmd) else "1 passed in 0.1s", ""))
    res = dast_ea.run_staging_shadow_verification(ws, run_ast_guard=True, run_pytest=True, profile="builder")
    assert (res["passed"], res["sandbox_cleaned"]) == (True, True)


def test_g4_dast_fe_shadow_lifecycle_and_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-047] Copre FrontendShadowSandbox con host_node_modules, run_command, _cleanup_resources e run_fe_shadow_cli_command."""
    proj = tmp_path / "fe_proj"
    (proj / "node_modules" / "pkg").mkdir(parents=True)
    (proj / "node_modules" / "pkg" / "idx.js").write_text("module.exports = 1;\n", encoding="utf-8")
    (proj / "package.json").write_text('{"name":"fe","scripts":{"test":"vitest"}}', encoding="utf-8")
    reg = tmp_path / "leases.json"
    with pytest.raises(RuntimeError, match="non attivo"):
        dast_fes.FrontendShadowSandbox(proj).run_command(["npm", "test"])
    with dast_fes.FrontendShadowSandbox(proj, lane_id="g4_fe2", host_node_modules=proj / "node_modules", lease_registry_path=reg) as sb:
        assert (sb.shadow_dir / "node_modules" / "pkg" / "idx.js").is_file()  # type: ignore[operator]
        proc_ok = sb.run_command(["npm", "test"], run_sub_fn=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "ok", ""))
        assert proc_ok.returncode == 0
    bad_file = tmp_path / "plain.txt"
    bad_file.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="non reparse"):
        dast_fes.remove_junction_safely(bad_file)
    rc_bad = dast_fes.run_fe_shadow_cli_command(proj, "npm install bad", lane_id="g4_fe3", as_json=True)
    monkeypatch.setattr(dast_fes, "_run_job_isolated_subprocess", lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "fe pass", ""))
    rc_ok = dast_fes.run_fe_shadow_cli_command(proj, "npm test", lane_id="g4_fe3", as_json=True)
    out = capsys.readouterr().out
    assert (rc_bad, rc_ok, '"PASS"' in out) == (2, 0, True)


def test_g4_dast_process_runner_edge_and_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre _resolve_explicit_report_path, _spawn_job_isolated_proc e _run_job_isolated_subprocess."""
    assert dast_pr._resolve_explicit_report_path("   ") is None
    assert dast_pr._resolve_explicit_report_path(tmp_path).name.startswith("dast_report_")  # type: ignore[union-attr]
    assert dast_pr._resolve_explicit_report_path("out.json") == Path("out.json")
    with pytest.raises(OSError, match="fail-closed"):
        dast_pr._spawn_job_isolated_proc(["py"], tmp_path, {}, [None], subprocess, subprocess.DEVNULL, lambda *_a: True, lambda *_a: True, lambda *_a: None, 0, 0, require_job=True)
    killed: list[str] = []

    class _Proc:
        pid = 321
        returncode = 0
        stdout = None
        stderr = None

        def communicate(self, timeout: float = 0.0) -> tuple[str, str]:
            _ = timeout
            return "hello", ""

        def kill(self) -> None:
            killed.append("kill")

        def wait(self, timeout: float = 0.0) -> int:
            _ = timeout
            return 0

    fake_sub = types.SimpleNamespace(PIPE=-1, DEVNULL=-3, TimeoutExpired=subprocess.TimeoutExpired, CompletedProcess=subprocess.CompletedProcess, SubprocessError=subprocess.SubprocessError, Popen=lambda *_a, **_k: _Proc(), run=lambda *_a, **_k: None)
    linux_map = {"sys": types.SimpleNamespace(platform="linux"), "subprocess": fake_sub}
    monkeypatch.setattr(dast_pr, "_facade_attr", lambda n, d: linux_map.get(n, d))
    cp = dast_pr._run_job_isolated_subprocess(["py"], tmp_path, {}, 2.0)
    assert (cp.returncode, cp.stdout) == (0, "hello")
    resume_fail = {"sys": types.SimpleNamespace(platform="win32"), "subprocess": fake_sub, "_create_kill_on_close_job": lambda *_a: 9, "_assign_pid_to_job": lambda *_a: True, "_resume_process_primary_thread": lambda *_a: False, "_close_job_handle_safe": lambda *_a: None}
    monkeypatch.setattr(dast_pr, "_facade_attr", lambda n, d: resume_fail.get(n, d))
    with pytest.raises(OSError, match="ResumeThread"):
        dast_pr._run_job_isolated_subprocess(["py"], tmp_path, {}, 2.0)
    assert "kill" in killed


def test_g4_dast_fuzzer_runner_and_watchdog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Copre DASTSandboxRunner.run_in_sandbox (timeout/oom/fallback/cov), _resolve_sandbox_pythonpath e kill_process_tree."""
    in_dir = tmp_path / "pkg_sub"
    in_dir.mkdir()
    pp_b = dast_fuzz._resolve_sandbox_pythonpath(tmp_path, f"{in_dir}{os.pathsep}C:/outside_unconfined", True)
    pp_e = dast_fuzz._resolve_sandbox_pythonpath(tmp_path, "C:/outside_unconfined", False)
    assert (str(in_dir.resolve()) in pp_b, "outside_unconfined" in pp_b, "outside_unconfined" in pp_e) == (True, False, True)
    cov_f = tmp_path / "cov.json"
    cov_f.write_text('[{"file_name": "a.py", "line_number": 5, "execution_count": 2}]', encoding="utf-8")
    tr, stmts = dast_fuzz._parse_coverage_traces(cov_f)
    cov_f.write_text("{bad", encoding="utf-8")
    assert (stmts, len(tr), dast_fuzz._parse_coverage_traces(cov_f)) == (["a.py:5"], 1, ([], []))

    class _FakeAsyncProc:
        def __init__(self, mode: str) -> None:
            self.pid, self.returncode, self._mode = 777, (None if mode == "to" else 0), mode

        async def communicate(self) -> tuple[bytes, bytes]:
            await asyncio.sleep(0.05)
            return b"out", b""

        def kill(self) -> None:
            self.returncode = -9

        async def wait(self) -> int:
            return -9

    async def _run_case(mode: str) -> dast_const.SandboxTelemetryReport:
        fake_sub = types.SimpleNamespace(PIPE=-1, DEVNULL=-3, run=lambda *_a, **_k: (_ for _ in ()).throw(OSError("no taskkill")))
        fake_aio = types.SimpleNamespace(subprocess=types.SimpleNamespace(PIPE=-1, DEVNULL=-3), create_subprocess_exec=lambda *_a, **_k: asyncio.sleep(0, result=_FakeAsyncProc(mode)), sleep=lambda _s: asyncio.sleep(0.005), create_task=asyncio.create_task, CancelledError=asyncio.CancelledError)
        rss_val = 500 * 1024 * 1024 if mode == "oom" else 1024
        t_seq = iter([0.0, 0.0, 0.02, 5.0, 5.1] if mode == "to" else [0.0, 0.0, 0.01, 0.02, 0.03])
        f_map = {
            "asyncio": fake_aio, "subprocess": fake_sub, "sys": types.SimpleNamespace(platform="win32"), "_HAS_PSUTIL": False,
            "_create_kill_on_close_job": lambda *_a: 11, "_assign_pid_to_job": lambda *_a: True,
            "_resume_process_primary_thread": lambda *_a: True, "_close_job_handle_safe": lambda *_a: None,
            "_get_process_memory_rss": lambda *_a, **_k: rss_val, "_terminate_process_tree_fallback": lambda *_a: 0,
            "time": types.SimpleNamespace(perf_counter=lambda: next(t_seq, 5.2)),
        }
        monkeypatch.setattr(dast_fuzz, "_facade_attr", lambda n, d: f_map.get(n, d))
        runner = dast_fuzz.DASTSandboxRunner(dast_const.SandboxConfig(timeout_sec=0.5, max_memory_mb=1, poll_interval_sec=0.005))
        with dast_sfs.ShadowSandbox(f"sb_fuzz_{mode}") as sb:
            return await runner.run_in_sandbox(sb, ["py", "-c", "1"])

    rep_to = asyncio.run(_run_case("to"))
    rep_oom = asyncio.run(_run_case("oom"))
    assert (rep_to.timed_out, rep_oom.memory_exceeded, dast_fuzz.DASTSandboxRunner().kill_process_tree(None)) == (True, True, True)


def test_g4_dast_holdout_verify_and_assets_deep(tmp_path: Path) -> None:
    """[C-048] Copre _check_prod_extra_entries, _verify_prod_extra_lock, _run_all_lock_verifications e holdout_assets_helpers."""
    ws, sb = tmp_path / "ws_hvd", tmp_path / "sb_hvd"
    (ws / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (sb / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    exp_sha = dast_hah.compute_lf_sha256(ws / "scripts" / "x.py")
    (ws / "nk_tracking" / "gov.json").write_text("{}", encoding="utf-8")
    comb_ok = dast_hv.compute_combined_sha256({"scripts/x.py": exp_sha})
    assert dast_hv._check_prod_extra_entries("gov.json", ws.resolve(), Path("."), {"scripts/x.py": exp_sha}, "0" * 64) is not None
    assert dast_hv._verify_prod_extra_lock("gov.json", ws / "nk_tracking" / "gov.json", ws, {"files": {"scripts/x.py": exp_sha}, "combined_sha256": comb_ok}, Path(".")) is None
    assert dast_hv._verify_prod_extra_lock("gov.json", ws / "nk_tracking" / "gov.json", ws, {"files": []}, Path(".")) is not None
    (sb / "nk_tracking" / "governance_lock.json").write_text("{}", encoding="utf-8")
    _vc, _ov, _mm, lk_errs, _pok, _chk = dast_hv._run_all_lock_verifications(ws, sb, set(), set())
    lk_txt = "|".join(lk_errs)
    assert ("non autorizzato" in lk_txt, len(lk_errs) >= 1) == (True, True)
    (ws / "nk_tracking" / "oracle_holdout" / "a.json").write_text('{"a": 1}', encoding="utf-8")
    (sb / "nk_tracking" / "oracle_holdout" / "a.json").write_text('{"a": 2}', encoding="utf-8")
    oh_txt = "|".join(dast_hah._check_oracle_holdout_assets(ws, sb) + dast_hah._check_overlay_and_tombstones({"nk_tracking/oracle_holdout/a.json"}, ["tests/test_a.py"]))
    assert ("alterato" in oh_txt, "sovrascrivere" in oh_txt, "tombstone" in oh_txt) == (True, True, True)


def test_g4_ast_guard_cli_helpers_and_reexports_deep(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-046] Copre _collect_quality_diff_violations, expand_py_files_from_targets, collect_overlay_frontend_files e reexports."""
    ws = tmp_path / "ws_agv_deep"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "skip_l").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "skip_l" / "x.py").write_text("x=1\n", encoding="utf-8")
    (ws / "scripts" / "ok.py").write_text("def a(): return 1\n", encoding="utf-8")
    stg_py = ws / ".staging" / "scripts" / "ok.py"
    stg_py.write_text("def a(): return 2\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "ui.ts").write_text("export const x = eval('1');\n", encoding="utf-8")
    ns = agv_cli._build_cli_parser().parse_args(["--overlay-staging", "--quality-diff", "--allowed-files", "tests/*.py", "--json", "all"])
    py_found = agv_cli.expand_py_files_from_targets([ws / ".staging"], exclude_lanes=True)
    ov_ctx = (ws.resolve(), (ws / ".staging").resolve(), set())
    qd_v, blocked = agv_cli._run_quality_and_scope_checks(ns, [(stg_py, "def a(): return 1\n", "def a(): return 2\n")], [ws / ".staging"], ws, overlay_ctx=ov_ctx)
    fe_exp = ov_hlp.collect_overlay_frontend_files([ws / ".staging" / "scripts" / "ui.ts"], ws.resolve(), (ws / ".staging").resolve(), set(), [".ts"], ["node_modules"])
    bad_f = tmp_path / "syn.py"
    bad_f.write_text("def broken(:\n", encoding="utf-8")
    col_bad = agv_reexp._collect_resolved_module(bad_f, [], False, set(), {})
    agv_mod = load_nk_script_module("ast_guard_validator")
    all_py, all_t, all_err = agv_mod._collect_direct_targets_and_files([("all", False)], ws, exclude_lanes=True)
    _, _, empty_err = agv_mod._collect_direct_targets_and_files([("", False)], ws)
    _, _, miss_err = agv_mod._collect_direct_targets_and_files([(str(ws / "no_dir"), False)], ws)
    _, _, notdir_err = agv_mod._collect_direct_targets_and_files([(str(bad_f), True)], ws)
    with pytest.raises(AttributeError):
        agv_mod.__getattr__("NO_SUCH_AGV_EXPORT")
    assert (len(py_found), blocked >= 2, any(v.rule_id == "QD-SCOPE-CREEP" for v in qd_v), any(v.rule_id == "FE-DYNAMIC-EXEC" for v in qd_v), len(fe_exp), col_bad.signatures == {}, len(all_py) >= 1, len(all_t) >= 1, all_err is None, "Empty" in str(empty_err), "does not exist" in str(miss_err), "not a directory" in str(notdir_err), agv_mod.__getattr__("ASTGuardValidator") is not None) == (1, True, True, True, 1, True, True, True, True, True, True, True, True)
    _ = capsys.readouterr()
