# -*- coding: utf-8 -*-
"""Suite Integration Grid-G4 consolidata (C-041, C-044, C-046..C-048) per Overlay CLI, Holdout & DAST."""

from __future__ import annotations

import ast
import asyncio
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

try:
    from conftest import call_script_main_captured, load_nk_script_module, load_script_by_relpath
except ImportError:
    from tests.conftest import call_script_main_captured, load_nk_script_module, load_script_by_relpath

import _internal.ast_guard_validator as agv_models  # noqa: E402
from _internal.ast_guard_validator import (  # noqa: E402
    cli_helpers as agv_cli,
    quality_diff_rules as qd_rules,
    sast_checker as sast_mod,
    scope_checker as sc_chk,
    signature_collector as sig_col_mod,
)
import _internal.dast_sandbox_runner as dast_pkg  # noqa: E402
from _internal.dast_sandbox_runner import (  # noqa: E402
    e2e_and_audit as dast_ea,
    e2e_pytest_helpers as dast_ep,
    holdout_ast_guard as dast_hag,
    holdout_verify as dast_hv,
    sandbox_fs as dast_sfs,
    staging_overlay as dast_so,
    win32_job as dast_wj,
)

pytestmark = [pytest.mark.integration, pytest.mark.grid_g4]

_FE_EVASION_CMDS: Tuple[str, ...] = (
    "npx -y npm install lodash",
    'npx --call="npm install"',
    "npm un lodash",
    "npm prune",
    "npm audit fix",
    "cmd /c rmdir /s /q node_modules",
    'powershell -Command "Remove-Item node_modules"',
    "node -e \"require('fs').rmSync('node_modules')\"",
    "node -p=\"require('child_process').execSync('npm install')\"",
)


class StubAsyncFuzzProc:
    pid = 999
    returncode = 0

    async def communicate(self) -> Tuple[bytes, bytes]:
        return b"ok_out", b""

    def kill(self) -> None:
        return None

    async def wait(self) -> int:
        return 0


class StubSyncProc:
    def __init__(self, killed: List[str]) -> None:
        self.pid, self.returncode, self.stdout, self.stderr = 321, 0, None, None
        self._killed = killed

    def communicate(self, timeout: float = 0.0) -> Tuple[str, str]:
        _ = timeout
        return "hello", ""

    def kill(self) -> None:
        self._killed.append("kill")

    def wait(self, timeout: float = 0.0) -> int:
        _ = timeout
        return 0


class StubAsyncTimeoutProc:
    def __init__(self, mode: str) -> None:
        self.pid, self.returncode, self._mode = 777, (None if mode == "to" else 0), mode

    async def communicate(self) -> Tuple[bytes, bytes]:
        if self._mode != "ok":
            await asyncio.sleep(0.25 if self._mode == "to" else 0.05)
        return b"ok_out", b""

    def kill(self) -> None:
        self.returncode = -9

    async def wait(self) -> int:
        return -9


def _setup_c046_workspace(tmp_path: Path) -> Tuple[Path, Path]:
    ws = tmp_path / "ws_c046"
    stg = ws / ".staging" / "lanes" / "g4_ov"
    (ws / "scripts").mkdir(parents=True)
    (stg / "scripts").mkdir(parents=True)
    (ws / "scripts" / "mod_a.py").write_text("def greet(name: str) -> str:\n    return name\n", encoding="utf-8")
    (ws / "scripts" / "legacy_del.py").write_text("def old_fn() -> int:\n    return 1\n", encoding="utf-8")
    (stg / "scripts" / "mod_a.py").write_text('def greet(name: str, prefix: str = "") -> str:\n    return prefix + name\n', encoding="utf-8")
    (stg / "scripts" / "rogue.py").write_text("__all__ = ('extra',)\n\ndef extra() -> int:\n    return 2\n", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps(["scripts/legacy_del.py"]), encoding="utf-8")
    return ws, stg


def _setup_c048_holdout_pair(tmp_path: Path, ol_mod: Any) -> Tuple[Path, Path]:
    prod = tmp_path / "prod_ho"
    (prod / "tests" / "evals").mkdir(parents=True)
    (prod / "nk_tracking" / "benchmark_suite").mkdir(parents=True)
    (prod / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (prod / "tests" / "test_sample.py").write_text("def test_ok() -> None:\n    assert 1 + 1 == 2\n", encoding="utf-8")
    (prod / "tests" / "evals" / "skill_golden_eval_set.json").write_text('{"cases": []}', encoding="utf-8")
    (prod / "nk_tracking" / "benchmark_suite" / "tasks.json").write_text('{"tasks": []}', encoding="utf-8")
    (prod / "nk_tracking" / "oracle_holdout" / "ho.json").write_text('{"holdout": 1}', encoding="utf-8")
    hashes = ol_mod.scan_directory_lf_hashes(prod / "tests")
    ol_mod.write_oracle_lock_manifest(prod / "nk_tracking" / "oracle_lock.json", prod / "tests", hashes)
    sb = tmp_path / "sb_ho"
    shutil.copytree(prod, sb)
    return prod, sb


@pytest.fixture
def c046_ov_edge_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws_ov_edge"
    (ws / "scripts" / "pkg").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "skip_l" / "scripts" / "pkg").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "stg_only.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "ok.ts").write_text("export const a = 1;\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "del.ts").write_text("export const d = 1;\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "skip_l" / "scripts" / "ignored.ts").write_text("export const s = 1;\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text("{broken", encoding="utf-8")
    (ws / "scripts" / "pkg" / "base.py").write_text(
        "class ProdCls:\n    def m(self) -> int:\n        return 1\ndef pub_fn(a: int) -> int:\n    return a\n_PRIV = 1\n",
        encoding="utf-8",
    )
    stg_pkg = ws / ".staging" / "lanes" / "skip_l" / "scripts" / "pkg"
    (stg_pkg / "broken.py").write_text("def bad(:\n", encoding="utf-8")
    (stg_pkg / "mid.py").write_text("from pkg.base import *\nfrom .broken import X\n_LAZY_EXPORT_MAP = {'LzCls': ('pkg.base', 'ProdCls')}\n", encoding="utf-8")
    (stg_pkg / "top.py").write_text("from .mid import ProdCls as AliasP, pub_fn, LzCls\n", encoding="utf-8")
    return ws


@pytest.fixture
def c047_fe_ov_proj(tmp_path: Path) -> Path:
    fe_proj = tmp_path / "fe_ov"
    (fe_proj / "src").mkdir(parents=True)
    (fe_proj / "node_modules" / "pkg").mkdir(parents=True)
    (fe_proj / "package.json").write_text('{"name":"fe","scripts":{"test":"vitest"}}', encoding="utf-8")
    (fe_proj / "src" / "keep.ts").write_text("old", encoding="utf-8")
    (fe_proj / "src" / "remove.ts").write_text("del", encoding="utf-8")
    (fe_proj / "node_modules" / "pkg" / "idx.js").write_text("module.exports = 1;\n", encoding="utf-8")
    lane_stg = fe_proj / ".staging" / "lanes" / "g4_fe_ov"
    (lane_stg / "src").mkdir(parents=True)
    (lane_stg / "src" / "keep.ts").write_text("staged_new", encoding="utf-8")
    (lane_stg / "src" / "added.ts").write_text("added", encoding="utf-8")
    (lane_stg / ".deleted_files.json").write_text(json.dumps(["src/remove.ts"]), encoding="utf-8")
    return fe_proj


def test_c046_overlay_cli_scan_scope_and_lane(tmp_path: Path) -> None:
    """[C-046] Verifica CLI ast_guard_validator --overlay-staging, --allowed-files, --lane-id e rc=2/IO_ERROR."""
    ast_mod = load_nk_script_module("ast_guard_validator")
    ws, stg = _setup_c046_workspace(tmp_path)
    py_files, _, prod_r, stg_r, deleted_n, err = agv_cli.resolve_overlay_scan_files([("all", False)], types.SimpleNamespace(stage_dir=str(stg), lane_id=None), ws)
    assert (err is None, prod_r == ws.resolve(), stg_r == stg.resolve(), "scripts/legacy_del.py" in deleted_n, [p.name for p in py_files]) == (True, True, True, True, ["mod_a.py", "rogue.py"])

    rep_fail_p = tmp_path / "rep_fail.json"
    rc_fail, out_fail, _ = call_script_main_captured(ast_mod, ["--target", str(ws / "scripts"), "--overlay-staging", "--stage-dir", str(stg), "--allowed-files", "scripts/mod_a.py", "--quality-diff", "--json", "--output-json", str(rep_fail_p)])
    rc_ok, out_ok, _ = call_script_main_captured(ast_mod, ["--target", str(ws / "scripts"), "--overlay-staging", "--stage-dir", str(stg), "--allowed-files", "scripts/*.py,.deleted_files.json", "--quality-diff", "--json"])
    assert (rc_fail, "QD-SCOPE-CREEP" in out_fail, rc_ok, json.loads(out_ok)["passed"]) == (1, True, 0, True)

    ws_lane = tmp_path / "ws_lane_qd"
    (ws_lane / "scripts").mkdir(parents=True)
    (ws_lane / "scripts" / "m.py").write_text("def api(x: int) -> int:\n    return x\n", encoding="utf-8")
    lane_dir = ws_lane / ".staging" / "lanes" / "lane_qd"
    (lane_dir / "scripts").mkdir(parents=True)
    (lane_dir / "scripts" / "m.py").write_text("def api(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (lane_dir / "src_app").mkdir(parents=True)
    (lane_dir / "src_app" / "ui.tsx").write_text("export const a = eval('1');\n", encoding="utf-8")
    out_j = tmp_path / "qd_lane.json"
    rc_lane_bad, out_lane_bad, _ = call_script_main_captured(ast_mod, ["--target", str(lane_dir), "--overlay-staging", "--lane-id", "lane_qd", "--quality-diff", "--allowed-files", "scripts/*.py,src_app/*.tsx", "--output-json", str(out_j)])
    assert (rc_lane_bad, out_j.is_file(), "FE-DYNAMIC-EXEC" in out_lane_bad) == (1, True, True)

    err_json = tmp_path / "err_rep.json"
    rc_miss, out_miss, _ = call_script_main_captured(ast_mod, ["--target", str(tmp_path / "absent.py"), "--output-json", str(err_json), "--json"])
    f_not_dir = tmp_path / "not_a_dir.py"
    f_not_dir.write_text("x = 1\n", encoding="utf-8")
    ok_py = ws / "scripts" / "ok_plain.py"
    ok_py.write_text("def add(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    bad_bytes = ws / "scripts" / "bad_enc.py"
    bad_bytes.write_bytes(b"\xff\xfe\xfd")
    rcs = (
        rc_miss if (err_json.is_file() and json.loads(out_miss)["sast_critical"] == 1) else -1,
        call_script_main_captured(ast_mod, ["--target", str(tmp_path / "absent.py")])[0],
        call_script_main_captured(ast_mod, ["--stage-dir", str(f_not_dir), "--json"])[0],
        call_script_main_captured(ast_mod, ["--target", "", "--json"])[0],
    )
    assert rcs == (2, 2, 2, 2)
    assert (call_script_main_captured(ast_mod, ["--target", str(ok_py)])[0], call_script_main_captured(ast_mod, ["--target", str(bad_bytes)])[0]) == (0, 1)


def test_c046_c041_c044_overlay_helpers_reexports_and_fe_dir(tmp_path: Path, c046_ov_edge_ws: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-046][C-041][C-044] Verifica overlay helpers, catena re-export su lane e scan_frontend_directory."""
    ws = c046_ov_edge_ws
    ns = types.SimpleNamespace(stage_dir=None, lane_id=None)
    assert agv_cli.resolve_overlay_scan_files([("all", False)], ns, ws)[5] is not None
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/del.ts"]), encoding="utf-8")
    py_f, _, pr, sr, dset, ok_err = agv_cli.resolve_overlay_scan_files([(str(ws / "scripts" / "stg_only.py"), False)], ns, ws)
    fe_f = agv_cli.collect_overlay_frontend_files([ws / "scripts"], pr, sr, dset, [".ts"], ["node_modules"])
    assert (ok_err is None, [p.name for p in py_f], [p.name for p in fe_f]) == (True, ["stg_only.py"], ["ok.ts"])

    stg_pkg = ws / ".staging" / "lanes" / "skip_l" / "scripts" / "pkg"
    top_p = stg_pkg / "top.py"
    roots, cur_d = agv_models._resolve_local_import_roots(str(top_p))
    col = sig_col_mod.SignatureCollector()
    tree = ast.parse(top_p.read_text(encoding="utf-8"))
    col.visit(tree)
    sig_col_mod._resolve_local_import_exports(tree, col, roots, cur_d, False, {top_p.resolve()}, {})
    col_bad = sig_col_mod._collect_resolved_module(stg_pkg / "broken.py", [], False, set(), {})
    assert (cur_d == stg_pkg.resolve(), {"AliasP", "LzCls"}.issubset(col.classes), "pub_fn" in col.signatures) == (True, True, True)
    assert col_bad.signatures == {}

    ws_fe = tmp_path / "ws_fe_dir"
    (ws_fe / "src").mkdir(parents=True)
    (ws_fe / "node_modules" / "pkg").mkdir(parents=True)
    (ws_fe / ".staging" / "src").mkdir(parents=True)
    (ws_fe / ".staging" / "lanes" / "l_skip" / "src").mkdir(parents=True)
    (ws_fe / "src" / "app.ts").write_text("const old = eval('0');\n", encoding="utf-8")
    (ws_fe / ".staging" / "src" / "app.ts").write_text("const old = eval('0');\nconst nw = eval('1');\n", encoding="utf-8")
    (ws_fe / ".staging" / "lanes" / "l_skip" / "src" / "bad.ts").write_text("eval('9');\n", encoding="utf-8")
    (ws_fe / "node_modules" / "pkg" / "v.js").write_text("eval('9');\n", encoding="utf-8")
    viols_stg = agv_cli.scan_frontend_directory(ws_fe / ".staging")
    viols_single = agv_cli.scan_frontend_directory(ws_fe / ".staging" / "src" / "app.ts", pre_root=ws_fe / "src")
    assert (viols_stg[0].line_number, viols_single[0].rule_id) == (2, "FE-DYNAMIC-EXEC")

    sc_inst = sc_chk.ScopeIntegrityChecker(set())
    sc_inst.visit(ast.parse("from __future__ import annotations\ng = 1\ndef f(arr, cm):\n    global g\n    g += 1\n    x: MissingT = 1\n    arr[0] = x\n    with cm as w:\n        del arr[0], w\n    try:\n        y = 1\n    except Exception as ex:\n        return (ex, y)\n"))
    sa_inst = sast_mod.SASTConstructChecker(target_file="src_app/api.py")
    sa_inst.visit(ast.parse("import os, sys, ctypes\np = root / '../x'\ns = 'PYTEST_' + 'CURRENT_TEST'\nk1 = sys.modules['pickle']\nw = ctypes.windll\nm = obj.__subclasses__\nf_ref = os.system\n"))
    assert (sc_inst.violations, len(sa_inst.violations) >= 6) == ([], True)

    agv_mod = load_nk_script_module("ast_guard_validator")
    ns_qd = agv_cli._build_cli_parser().parse_args(["--overlay-staging", "--quality-diff", "--allowed-files", "tests/*.py", "--json", "all"])
    qd_v, blocked = agv_cli._run_quality_and_scope_checks(ns_qd, [(ws / ".staging" / "scripts" / "stg_only.py", "def a(): return 1\n", "def a(): return 2\n")], [ws / ".staging"], ws, overlay_ctx=(ws.resolve(), (ws / ".staging").resolve(), set()))
    _ = capsys.readouterr()
    assert blocked >= 2
    assert qd_v[0].rule_id == "QD-SCOPE-CREEP"
    with pytest.raises(AttributeError):
        agv_mod.__getattr__("NO_SUCH_AGV_EXPORT")


def test_c048_holdout_guards_integrity_and_assets_deep(tmp_path: Path) -> None:
    """[C-048] Verifica guard profilo/tombstone holdout, integrita oracle_lock, tamper detection e extra lock."""
    ol_mod = load_script_by_relpath("c048_ol", "scripts/_internal/nk_common/oracle_lock.py")
    res_builder = dast_hv.verify_sandbox_holdouts(tmp_path, tmp_path, "builder", [], [])
    tomb_errs = dast_hv._check_overlay_and_tombstones({"tests/evals/skill_golden_eval_set.json", "nk_tracking/oracle_lock.json"}, ["tests/test_x.py", "nk_tracking/oracle_holdout/a.json"])
    tomb_txt = "\n".join(tomb_errs)
    assert (res_builder["passed"], "evaluator" in res_builder["error"], "sovrascrivere" in tomb_txt and "tombstone" in tomb_txt) == (False, True, True)
    assert (dast_hv._is_protected_holdout_path("tests/evals/a.json", False), dast_hv._is_protected_holdout_path("scripts/ok.py", True)) == (True, False)

    prod, sb = _setup_c048_holdout_pair(tmp_path, ol_mod)
    ok_res = dast_hv.verify_sandbox_holdouts(prod, sb, "evaluator", [], [])
    sb_test = sb / "tests" / "test_sample.py"
    orig_test = sb_test.read_text(encoding="utf-8")
    sb_test.write_text("def test_ok() -> None:\n    assert True\n", encoding="utf-8")
    tamper_lock = dast_hv.verify_sandbox_holdouts(prod, sb, "evaluator", [], [])
    sb_test.write_text(orig_test, encoding="utf-8")
    (sb / "nk_tracking" / "oracle_holdout" / "ho.json").write_text('{"holdout": 9}', encoding="utf-8")
    tamper_ho = dast_hv.verify_sandbox_holdouts(prod, sb, "evaluator", [], [])
    assert (ok_res["passed"], ok_res["prod_oracle_lock_passed"], tamper_lock["passed"], "modified_locked:tests/test_sample.py" in tamper_lock["mismatches"], tamper_ho["passed"], "alterato" in "\n".join(tamper_ho["errors"])) == (True, True, False, True, False, True)

    ws_d, sb_d = tmp_path / "ws_hvd", tmp_path / "sb_hvd"
    (ws_d / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (sb_d / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (ws_d / "scripts").mkdir(parents=True)
    (ws_d / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    exp_sha = dast_hv.compute_lf_sha256(ws_d / "scripts" / "x.py")
    (ws_d / "nk_tracking" / "gov.json").write_text("{}", encoding="utf-8")
    comb_ok = dast_hv.compute_combined_sha256({"scripts/x.py": exp_sha})
    (sb_d / "nk_tracking" / "governance_lock.json").write_text("{}", encoding="utf-8")
    lk_errs = dast_hv._run_all_lock_verifications(ws_d, sb_d, set(), set())[3]
    (ws_d / "nk_tracking" / "oracle_holdout" / "a.json").write_text('{"a": 1}', encoding="utf-8")
    (sb_d / "nk_tracking" / "oracle_holdout" / "a.json").write_text('{"a": 2}', encoding="utf-8")
    assert (
        dast_hv._check_prod_extra_entries("gov.json", ws_d.resolve(), Path("."), {"scripts/x.py": exp_sha}, "0" * 64) is not None,
        dast_hv._verify_prod_extra_lock("gov.json", ws_d / "nk_tracking" / "gov.json", ws_d, {"files": {"scripts/x.py": exp_sha}, "combined_sha256": comb_ok}, Path(".")) is None,
        dast_hv._verify_prod_extra_lock("gov.json", ws_d / "nk_tracking" / "gov.json", ws_d, {"files": []}, Path(".")) is not None,
        "non autorizzato" in "|".join(lk_errs) and "alterato" in "|".join(dast_hv._check_oracle_holdout_assets(ws_d, sb_d)),
    ) == (True, True, True, True)


def test_c048_dast_e2e_audit_full_flow(tmp_path: Path) -> None:
    """[C-048] Verifica run_staging_shadow_verification end-to-end, parser AST/pytest e diagnostica."""
    p_json = dast_ea._parse_ast_guard_output(1, '{"passed": false, "files_scanned": 2, "total_violations": 0}', "")
    p_txt = dast_ea._parse_ast_guard_output(1, "- [HIGH] bad\n", "err")
    pt_dots = dast_ea._build_pytest_metrics(0, "... [100%]\n", "", 0.1)
    pt_skip = dast_ea._build_pytest_metrics(0, "1 passed, 1 skipped\n", "", 0.1)
    pt_empty = dast_ea._build_pytest_metrics(5, "no tests ran\n", "", 0.1)
    env = dast_ea._build_shadow_probe_env(lambda: {"NK_CONVERSATION_ID": "x"}, str(tmp_path), tmp_path)
    assert (p_json["passed"], p_json["violations"], p_txt["violations"], pt_dots["tests_passed"], pt_skip["passed"], pt_empty["no_tests_collected"]) == (False, 1, 1, 3, False, True)
    assert "NK_CONVERSATION_ID" not in env

    boom_ast = dast_ea._run_ast_guard_on_sandbox(tmp_path, {}, 5.0, lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("agv crash")), sys)
    payload_err: Dict[str, Any] = {}
    dast_ea._persist_diagnostic_report(payload_err, lambda *_a, **_k: (_ for _ in ()).throw(OSError("disk full")), lane_id="l1", repo_root=tmp_path)
    disp_empty = dast_ea._run_sandbox_suite_dispatch(tmp_path, tmp_path, {}, 5.0, lambda *_a, **_k: None, sys, types, None)
    assert (dast_ea.run_staging_shadow_verification(tmp_path / "absent")["passed"], boom_ast["passed"], "disk full" in payload_err["diagnostic_warning"], disp_empty["executed"]) == (False, False, True, False)

    ws = tmp_path / "ws_ea_ok"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "tests" / "test_a.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    ok_res = dast_ea.run_staging_shadow_verification(ws, run_ast_guard=True, run_pytest=True, profile="builder")
    assert (ok_res["passed"], ok_res["sandbox_cleaned"]) == (True, True)


def test_c047_dast_sandbox_fs_lifecycle(tmp_path: Path) -> None:
    """[C-047] Verifica ShadowSandbox sync, copy_tree e strip RO holdouts."""
    pkg = tmp_path / "pkg_root"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__pycache__").mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "app.py").write_text("X = 1\n", encoding="utf-8")
    (pkg / "sub" / "mod.py").write_text("Y = 2\n", encoding="utf-8")
    (pkg / "__pycache__" / "app.pyc").write_bytes(b"00")
    with dast_sfs.ShadowSandbox("sb_g4_tree_int") as sb_t:
        rel_entry, py_roots = dast_sfs.copy_script_package_context(sb_t, pkg / "app.py")
        extra_name = sb_t.copy_file(pkg / "app.py", "extra_dir/").name
        sb_t.write_file("tests/evals/e.json", "{}")
        sb_t.write_file("nk_tracking/tensor_sessions/a.json", "{}")
        stripped_t = dast_sfs._strip_builder_holdouts_from_sandbox(sb_t.sandbox_dir)
        assert (rel_entry, (sb_t.sandbox_dir / "pkg_root" / "sub" / "mod.py").is_file(), extra_name, py_roots[0] == str(sb_t.sandbox_dir)) == ("pkg_root/app.py", True, "app.py", True)
        assert "tests/evals" in stripped_t

    src_f = tmp_path / "sample.py"
    src_f.write_text("X = 1\n", encoding="utf-8")
    with dast_sfs.ShadowSandbox("sb_g4_cp_edge") as sb_cp:
        with pytest.raises(FileNotFoundError):
            sb_cp.copy_file(tmp_path / "absent.py")
        (sb_cp.sandbox_dir / "existing_d").mkdir()
        tree_d = tmp_path / "pkg_tree"
        (tree_d / "empty_sub").mkdir(parents=True)
        (tree_d / "a.py").write_text("X = 1\n", encoding="utf-8")
        assert (dast_sfs._copy_tree_to_sandbox(sb_cp, tree_d, "pkg_dst", overwrite=False, max_files=1), dast_sfs._copy_tree_to_sandbox(sb_cp, tree_d, "pkg_dst", overwrite=False), sb_cp.copy_file(src_f, "trail_d/").parent.name, sb_cp.copy_file(src_f, "existing_d").parent.name) == (1, 0, "trail_d", "existing_d")
        assert (dast_sfs._should_copy_child_pkg(tree_d), dast_sfs._is_sandbox_cycle_dir(Path(tempfile.gettempdir()))) == (True, True)

    sb = dast_sfs.ShadowSandbox("sb_g4_life_1")
    raw_bytes = sb.write_file("raw.bin", b"\x00\x01").read_bytes()
    sb.write_file("sub/sample.py", "OLD")
    copied_over = sb.copy_file(src_f, "sub/sample.py").read_text(encoding="utf-8")
    sb.cleanup()
    sb.cleanup()
    assert (raw_bytes, copied_over, sb.sandbox_dir.exists()) == (b"\x00\x01", "X = 1\n", False)


def test_c047_dast_staging_overlay_and_async_lifecycle(tmp_path: Path) -> None:
    """[C-047] Verifica ShadowSandbox async, prepare_staging_overlay, tombstones e porte DAST."""
    async def _async_sb() -> bool:
        async with dast_sfs.ShadowSandbox("sb_g4_async") as asb:
            return asb.write_file("a.txt", "1").is_file()

    assert asyncio.run(_async_sb()) is True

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
    (ws / ".staging" / "lanes" / "l_ov" / "scripts" / "new.py").write_text("y=2\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "l_ov" / ".deleted_files.json").write_text(json.dumps(["scripts/del_me.py"]), encoding="utf-8")
    with dast_so.nvme_staging_snapshot_ctx(ws / ".staging" / "lanes" / "l_ov", "l_ov") as snap_stg:
        with dast_sfs.ShadowSandbox("sb_g4_ov_prep") as sb_ov:
            ov, dels, _ = dast_so.prepare_staging_overlay(ws, snap_stg, sb_ov, "evaluator", lane_id="l_ov")
            assert ("scripts/new.py" in ov, "scripts/del_me.py" in dels, not (sb_ov.sandbox_dir / "scripts" / "del_me.py").exists(), (sb_ov.sandbox_dir / ".github" / "ci.yml").is_file(), (sb_ov.sandbox_dir / "custom_dir" / "mod.py").is_file(), (sb_ov.sandbox_dir / "root.py").is_file()) == (True, True, True, True, True, True)
            assert not (sb_ov.sandbox_dir / ".env").exists()

    del_m = tmp_path / ".deleted_files.json"
    empty_m = dast_so._parse_deleted_files_manifest(del_m)
    del_m.write_text(json.dumps(["  "]), encoding="utf-8")
    with pytest.raises(ValueError):
        dast_so._parse_deleted_files_manifest(del_m)
    port = dast_so.allocate_dast_port("g4_so_p", repo_root=ws, lease_id="dast_g4_test_p")
    rep_p = dast_so.resolve_dast_lane_report_path(tmp_path, "g4_so_p", repo_root=ws)
    dast_so.cleanup_nvme_staging_snapshot(None)
    assert (empty_m, dast_so._resolve_lane_staging_dir(ws.resolve(), ws / ".staging", "l_ov").name, dast_so.snapshot_overlay_staging_to_nvme(ws / "no_stg", None) == (ws / "no_stg", None), port >= 18000 and "g4_so_p" in rep_p.name) == ([], "l_ov", True, True)


def test_c047_fe_shadow_evasion_overlay_and_lifecycle(isolated_nk_env: Path, tmp_path: Path, c047_fe_ov_proj: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-047] Verifica FrontendShadowSandbox evasion, staging overlay/tombstone, port 28999 clamp e lease."""
    from _internal.nk_common import lane_leases

    _ = isolated_nk_env
    ev_errs = 0
    for bad in _FE_EVASION_CMDS:
        with pytest.raises(ValueError):
            dast_so.assert_no_node_modules_mutation_cmd(bad)
        ev_errs += 1
    assert ev_errs == 9

    fe_proj = c047_fe_ov_proj
    with dast_so.FrontendShadowSandbox(fe_proj, lane_id="g4_fe_ov", overlay_staging=True, host_node_modules=fe_proj / "node_modules", lease_registry_path=tmp_path / "leases.json") as sb:
        assert ((sb.shadow_dir / "src" / "keep.ts").read_text(encoding="utf-8"), (sb.shadow_dir / "src" / "added.ts").is_file(), (sb.shadow_dir / "src" / "remove.ts").exists(), (sb.shadow_dir / "node_modules" / "pkg" / "idx.js").is_file()) == ("staged_new", True, False, True)  # type: ignore[operator]
        assert sb.run_command(["npm", "test"], run_sub_fn=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "ok", "")).returncode == 0

    with pytest.raises(RuntimeError):
        dast_so.FrontendShadowSandbox(fe_proj).run_command(["npm", "test"])
    with pytest.raises(RuntimeError):
        dast_so.evaluate_frontend_test_suite(fe_proj, {}, 5.0, lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")), lane_id="g4_lease_err")
    assert "fe_eval_g4_lease_err" not in str(lane_leases.list_active_leases(prune_dead=False))

    monkeypatch.setattr(dast_so, "allocate_lane_loopback_port", lambda lane, **_k: {"g4_pmax_be2": 18001}.get(lane, 28999))
    with dast_so.FrontendShadowSandbox(fe_proj, lane_id="g4_pmax") as sb_p:
        assert (sb_p.fe_port, sb_p.be_port) == (28999, 18001)
    rc_bad = dast_so.run_fe_shadow_cli_command(fe_proj, "npm install bad", lane_id="g4_fe3", as_json=True)
    rc_ok = dast_so.run_fe_shadow_cli_command(fe_proj, f'"{sys.executable}" -I -S -c "print(1)"', lane_id="g4_fe3", as_json=True)
    assert (rc_bad, rc_ok, '"PASS"' in capsys.readouterr().out) == (2, 0, True)


def test_c047_dast_cli_mount_and_main(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-047] Verifica DAST CLI mount/overlay, _run_overlay_cli e entrypoints main()."""
    ws = tmp_path / "ws_cli_sc"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "tests" / "evals").mkdir(parents=True)
    prod_sc = ws / "scripts" / "p_sc.py"
    prod_sc.write_text("print('hi')\n", encoding="utf-8")
    ext_sc = tmp_path / "p_sc.py"
    ext_sc.write_text("print('ext')\n", encoding="utf-8")
    stg_sc = ws / ".staging" / "scripts" / "s.py"
    stg_sc.write_text("x = 1\n", encoding="utf-8")
    ho_sc = ws / "tests" / "evals" / "h.py"
    ho_sc.write_text("x = 1\n", encoding="utf-8")
    with dast_sfs.ShadowSandbox("sb_g4_cli_sc") as sb:
        rel_p, roots_p = dast_pkg._mount_script_into_overlay(sb, prod_sc, ws, ws / ".staging", "evaluator", dast_sfs.copy_script_package_context, dast_pkg._BUILDER_STRIP_PATHS)
        rel_s, roots_s = dast_pkg._mount_script_into_overlay(sb, stg_sc, ws, ws / ".staging", "builder", dast_sfs.copy_script_package_context, dast_pkg._BUILDER_STRIP_PATHS)
        sb.write_file("p_sc.py", "existing")
        rel_ext, _ = dast_pkg._mount_script_into_overlay(sb, ext_sc, ws, ws / ".staging", "evaluator", dast_sfs.copy_script_package_context, dast_pkg._BUILDER_STRIP_PATHS)
        with pytest.raises(ValueError):
            dast_pkg._mount_script_into_overlay(sb, ho_sc, ws, ws / ".staging", "builder", dast_sfs.copy_script_package_context, dast_pkg._BUILDER_STRIP_PATHS)
        pp_ok = str(sb.sandbox_dir) in dast_pkg._compose_sandbox_pythonpath(sb.sandbox_dir, roots_s, stg_sc, "evaluator", False)

    assert (dast_pkg._resolve_hub_repo_root().is_dir(), rel_p, rel_s, len(roots_p) >= 1 and len(roots_s) == 2, rel_ext.startswith("_nk_poc_"), pp_ok) == (True, "scripts/p_sc.py", "scripts/s.py", True, True, True)

    args_ov = dast_pkg._build_cli_parser().parse_args(["--overlay-staging", str(ws), "--lane-id", "l1", "--report-to-tracking", "--json"])
    rc_ov = dast_pkg._run_overlay_cli(args_ov, lambda **_k: {"status": "PASS", "passed": True, "overlay_files_count": 1}, dast_pkg.write_atomic_dast_report)
    ov_txt = capsys.readouterr().out
    cli_rcs = [
        dast_pkg.main(["--script", str(tmp_path / "missing.py")]),
        dast_pkg.main(["--script", str(prod_sc), "--overlay-staging", str(tmp_path / "no_ov"), "--json"]),
        dast_pkg.main([]),
        dast_pkg.main(["--profile", "builder", "--verify-holdout"]),
    ]
    assert rc_ov == 0
    assert "tracking_report_file" in ov_txt
    assert cli_rcs == [1, 1, 0, 1]
    assert dast_pkg._resolve_explicit_report_path("   ") is None
    assert dast_pkg._resolve_explicit_report_path("out.json") == Path("out.json")


def test_c047_win32_job_and_fuzzer_watchdog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-047] Verifica JobObject win32_job e DASTSandboxRunner timeout/OOM."""
    killed: List[str] = []
    fake_sub = types.SimpleNamespace(PIPE=-1, DEVNULL=-3, TimeoutExpired=subprocess.TimeoutExpired, CompletedProcess=subprocess.CompletedProcess, SubprocessError=subprocess.SubprocessError, Popen=lambda *_a, **_k: StubSyncProc(killed), run=lambda *_a, **_k: None)
    wj_map: Dict[str, Any] = {"sys": types.SimpleNamespace(platform="linux"), "subprocess": fake_sub}
    monkeypatch.setattr(dast_wj, "_facade_attr", lambda n, d: wj_map.get(n, d))
    cp_lin = dast_wj._run_job_isolated_subprocess(["py"], tmp_path, {}, 2.0)
    wj_map = {"sys": types.SimpleNamespace(platform="win32"), "subprocess": fake_sub, "_create_kill_on_close_job": lambda *_a: 9, "_assign_pid_to_job": lambda *_a: True, "_resume_process_primary_thread": lambda *_a: False, "_close_job_handle_safe": lambda *_a: None}
    with pytest.raises(OSError):
        dast_wj._run_job_isolated_subprocess(["py"], tmp_path, {}, 2.0)
    assert ((cp_lin.returncode, cp_lin.stdout), "kill" in killed) == ((0, "hello"), True)

    closed_jobs: List[object] = []
    ep_map: Dict[str, Any] = {}
    monkeypatch.setattr(dast_ep, "_facade_attr", lambda n, d: ep_map.get(n, d))

    async def _run_fuzz(mode: str) -> Any:
        runner = dast_ep.DASTSandboxRunner(dast_pkg.SandboxConfig(timeout_sec=0.5, max_memory_mb=1, poll_interval_sec=0.005))
        with dast_sfs.ShadowSandbox(f"sb_fuzz_{mode}") as sb_f:
            try:
                return await runner.run_in_sandbox(sb_f, ["py", "-c", "1"])
            except RuntimeError as exc:
                return str(exc)

    fuzz_results: List[Any] = []
    for mode in ("ok", "fail_assign", "to", "oom"):
        t_seq = iter([0.0, 0.0, 0.02, 5.0, 5.1] if mode == "to" else [0.0, 0.0, 0.01, 0.02, 0.03])
        proc_obj = StubAsyncFuzzProc() if mode == "ok" else StubAsyncTimeoutProc(mode)
        fake_aio = types.SimpleNamespace(subprocess=types.SimpleNamespace(PIPE=-1, DEVNULL=-3), create_subprocess_exec=lambda *_a, _p=proc_obj, **_k: asyncio.sleep(0, result=_p), sleep=lambda _s: asyncio.sleep(0), create_task=asyncio.create_task, CancelledError=asyncio.CancelledError)
        ep_map = {
            "asyncio": fake_aio, "subprocess": fake_sub, "sys": types.SimpleNamespace(platform="win32"), "_HAS_PSUTIL": False,
            "_create_kill_on_close_job": lambda *_a: 11, "_assign_pid_to_job": lambda *_a, _ok=(mode != "fail_assign"): _ok,
            "_resume_process_primary_thread": lambda *_a: True, "_close_job_handle_safe": lambda jh: closed_jobs.append(jh),
            "_get_process_memory_rss": lambda *_a, **_k: (500 * 1024 * 1024 if mode == "oom" else 1024), "_terminate_process_tree_fallback": lambda *_a: 0,
            "time": types.SimpleNamespace(perf_counter=lambda: next(t_seq, 5.2)),
        }
        fuzz_results.append(asyncio.run(_run_fuzz(mode)))
    assert (fuzz_results[0].success, "AssignProcessToJobObject" in str(fuzz_results[1]), 11 in closed_jobs, fuzz_results[2].timed_out, fuzz_results[3].memory_exceeded, dast_ep.DASTSandboxRunner().kill_process_tree(None)) == (True, True, True, True, True, True)


def test_c048_dast_tri_state_strict_ci_and_port_subst(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-048] Verifica tri-state PASS_WITH_UNVERIFIED vs --strict-ci FAIL su sandbox Shadow E2E."""
    ws = tmp_path / "ws_tri_e2e"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "tests" / "test_a.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path / "no_tools_bin"))

    res_soft = dast_ea.run_staging_shadow_verification(ws, run_ast_guard=True, run_pytest=False, no_cache=True, strict_ci=False)
    res_strict = dast_ea.run_staging_shadow_verification(ws, run_ast_guard=True, run_pytest=False, no_cache=True, strict_ci=True)
    assert (res_soft["status"], res_soft["passed"]) == ("PASS_WITH_UNVERIFIED", True)
    assert "appsec" in res_soft["unverified_probes"]
    assert (res_strict["status"], res_strict["passed"], res_strict["strict_ci"]) == ("FAIL", False, True)

    rc_cli = dast_pkg.main(["--overlay-staging", str(ws), "--strict-ci", "--no-cache", "--json"])
    cli_out = json.loads(capsys.readouterr().out)
    assert (rc_cli, cli_out["strict_ci"], cli_out["status"]) == (1, True, "FAIL")


def test_c048_hag_const_eval_and_alias_edges() -> None:
    """[C-048] Verify holdout_ast_guard constant folding and pytest alias map edge cases."""
    assert dast_hag._attr_chain(ast.parse("f().attr", mode="eval").body) == ""
    assert dast_hag._resolve_aliased_chain(ast.parse("f().attr", mode="eval").body, {"f": "pytest"}) == ""
    assert dast_hag._build_pytest_alias_map(ast.parse("import os\nfrom pytest import *\n")) == {}
    assert dast_hag._eval_const_node(ast.parse("len(123)", mode="eval").body) == (False, None)
    assert dast_hag._eval_const_node(ast.parse("not x", mode="eval").body) == (False, None)
    assert dast_hag._eval_const_node(ast.parse("not True", mode="eval").body) == (True, False)
    assert dast_hag._eval_const_node(ast.parse("[x]", mode="eval").body) == (False, None)
    assert dast_hag._eval_const_node(ast.parse("{[1]}", mode="eval").body) == (False, None)
    assert dast_hag._eval_const_node(ast.parse("{**d}", mode="eval").body) == (False, None)
    assert dast_hag._eval_const_node(ast.parse("{1: x}", mode="eval").body) == (False, None)
    assert dast_hag._eval_const_node(ast.parse("{[1]: 1}", mode="eval").body) == (False, None)
    assert dast_hag._eval_const_node(ast.parse("1 + x", mode="eval").body) == (False, None)
    assert dast_hag._eval_const_node(ast.parse("1 == 2 == 2", mode="eval").body) == (True, False)


def test_c048_hag_tautology_empty_seq_and_except_swallow() -> None:
    """[C-048] Verify tautological isinstance/len asserts, empty sequences, and exception swallowing checks."""
    assert dast_hag._is_tautological_assert(ast.parse("assert isinstance(1, (int, str))").body[0]) is True
    assert dast_hag._is_tautological_assert(ast.parse("assert isinstance(1, [int])").body[0]) is False
    assert dast_hag._is_tautological_assert(ast.parse("assert len(1)").body[0]) is False
    assert dast_hag._is_empty_const_seq(ast.parse("set()", mode="eval").body) is True
    assert dast_hag._is_empty_const_seq(ast.parse("range(0)", mode="eval").body) is True
    assert dast_hag._is_empty_const_seq(ast.parse("range(2)", mode="eval").body) is False
    assert dast_hag._is_empty_const_seq(ast.parse("range(3, 1)", mode="eval").body) is True
    assert dast_hag._is_empty_const_seq(ast.parse("range(1, 3)", mode="eval").body) is False
    assert dast_hag._is_empty_const_seq(ast.parse("foo()", mode="eval").body) is False
    assert dast_hag._exc_type_swallows(ast.parse("pkg.Exception", mode="eval").body) is True
    assert dast_hag._exc_type_swallows(ast.parse("(ValueError, KeyError)", mode="eval").body) is False
    assert dast_hag._exc_type_swallows(ast.parse("(ValueError, Exception)", mode="eval").body) is True
    assert dast_hag._exc_type_swallows(ast.parse("get_exc()", mode="eval").body) is False


def test_c048_hag_compound_blocks_for_while_with_match() -> None:
    """[C-048] Verify holdout_ast_guard traversal across for, while, with, match, and early return."""
    src1 = (
        "def f1(x, ctx, v):\n"
        "    for i in [1]:\n"
        "        assert x == 1\n"
        "    while True:\n"
        "        assert x == 2\n"
        "        break\n"
        "    while False:\n"
        "        assert x == 3\n"
        "    with ctx():\n"
        "        assert x == 4\n"
        "    match v:\n"
        "        case 1:\n"
        "            assert x == 5\n"
    )
    src2 = "def f2(ctx):\n    with ctx():\n        return\n"
    assert dast_hag._count_asserts_and_tautologies(ast.parse(src1).body[0])[0] == 4
    assert dast_hag._count_asserts_and_tautologies(ast.parse(src2).body[0])[2] == 0


def test_c048_hag_pytestmark_helpers_and_unchanged_markers() -> None:
    """[C-048] Verify pytestmark list, empty_parametrize, and preserved test/helper decorators."""
    prod_src = (
        "import pytest\n"
        "pytestmark = pytest.mark.skip\n"
        "def _h_no_a():\n    return 1\n"
        "@my_dec\ndef _h_ok(x):\n    assert x == 1\n"
        "class TestA:\n"
        "    def helper(self):\n        pass\n"
        "    @pytest.mark.skip\n    @my_dec\n    def test_a(self):\n        assert 1 == x\n"
    )
    sb_src = (
        "import pytest\n"
        "pytestmark: list = [pytest.mark.skip, pytest.mark.other, pytest.mark.parametrize('a', argvalues=[])]\n"
        "def _h_no_a():\n    return 1\n"
        "@my_dec\ndef _h_ok(x):\n    assert x == 1\n"
        "class TestA:\n"
        "    def helper(self):\n        pass\n"
        "    @pytest.mark.skip\n    @my_dec\n    @pytest.mark.parametrize('a', argvalues=[])\n    def test_a(self):\n        assert 1 == x\n"
    )
    viols = dast_hag.compare_test_file_anti_weakening(prod_src, sb_src, "tests/test_x.py")
    assert any("pytestmark:empty_parametrize" in v for v in viols)
    assert any("decorator:empty_parametrize" in v for v in viols)
    assert not any("helper_weakened" in v for v in viols)


def test_c045_qd_pure_eval_nesting_cc_and_asserts() -> None:
    """[C-045] Verify quality_diff_rules pure constant folding, max nesting, control CC, and logical asserts."""
    assert qd_rules._eval_pure_const_node(ast.parse("1 == x", mode="eval").body) == (False, None)
    assert qd_rules._eval_pure_const_node(ast.parse("-1", mode="eval").body) == (True, -1)
    assert qd_rules._eval_pure_const_node(ast.parse("~1", mode="eval").body) == (False, None)
    fn_src = (
        "@other_dec\n"
        "@pytest.mark.parametrize('a', [1, 2])\n"
        "def test_x(a, items):\n"
        "    def inner():\n"
        "        pass\n"
        "    with open('f') as fh:\n"
        "        y = [i for i in items if i]\n"
        "    with pytest.raises(ValueError):\n"
        "        raise ValueError()\n"
        "    assert a and y\n"
    )
    fn = ast.parse(fn_src).body[0]
    assert qd_rules.compute_max_nesting(fn) == 1
    assert qd_rules.compute_test_control_cc(fn) == 5
    assert qd_rules.count_unpacked_logical_asserts(fn) == 3
    assert qd_rules._count_parametrize_cases(fn) == 2
