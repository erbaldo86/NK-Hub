# -*- coding: utf-8 -*-
"""Suite Integration Grid-G4 consolidata (C-041, C-044, C-046..C-048) per Overlay CLI, Holdout & DAST."""

from __future__ import annotations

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
    sast_checker as sast_mod,
    scope_checker as sc_chk,
    signature_collector as sig_col_mod,
)
import _internal.dast_sandbox_runner as dast_pkg  # noqa: E402
from _internal.dast_sandbox_runner import (  # noqa: E402
    e2e_and_audit as dast_ea,
    e2e_pytest_helpers as dast_ep,
    holdout_verify as dast_hv,
    sandbox_fs as dast_sfs,
    staging_overlay as dast_so,
    win32_job as dast_wj,
)

pytestmark = [pytest.mark.integration, pytest.mark.grid_g4]


def _setup_c046_workspace(tmp_path: Path) -> Tuple[Path, Path]:
    ws = tmp_path / "ws_c046"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "mod_a.py").write_text("def greet(name: str) -> str:\n    return name\n", encoding="utf-8")
    (ws / "scripts" / "legacy_del.py").write_text("def old_fn() -> int:\n    return 1\n", encoding="utf-8")
    stg = ws / ".staging" / "lanes" / "g4_ov"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "mod_a.py").write_text('def greet(name: str, prefix: str = "") -> str:\n    return prefix + name\n', encoding="utf-8")
    (stg / "scripts" / "rogue.py").write_text("def extra() -> int:\n    return 2\n", encoding="utf-8")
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


def _run_c046_overlay_cli_matrix(tmp_path: Path) -> Dict[str, Any]:
    ast_mod = load_nk_script_module("ast_guard_validator")
    ws, stg = _setup_c046_workspace(tmp_path)
    py_files, _, prod_r, stg_r, deleted_n, err = agv_cli.resolve_overlay_scan_files([("all", False)], types.SimpleNamespace(stage_dir=str(stg), lane_id=None), ws)
    rep_fail_p = tmp_path / "rep_fail.json"
    rc_fail, out_fail, _ = call_script_main_captured(
        ast_mod,
        ["--target", str(ws / "scripts"), "--overlay-staging", "--stage-dir", str(stg), "--allowed-files", "scripts/mod_a.py", "--quality-diff", "--json", "--output-json", str(rep_fail_p)],
    )
    rc_ok, out_ok, _ = call_script_main_captured(
        ast_mod,
        ["--target", str(ws / "scripts"), "--overlay-staging", "--stage-dir", str(stg), "--allowed-files", "scripts/*.py,.deleted_files.json", "--quality-diff", "--json"],
    )

    ws_lane = tmp_path / "ws_lane_qd"
    (ws_lane / "scripts").mkdir(parents=True)
    (ws_lane / "scripts" / "m.py").write_text("def api(x: int) -> int:\n    return x\n", encoding="utf-8")
    lane_dir = ws_lane / ".staging" / "lanes" / "lane_qd"
    (lane_dir / "scripts").mkdir(parents=True)
    (lane_dir / "scripts" / "m.py").write_text("def api(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (lane_dir / "src_app").mkdir(parents=True)
    (lane_dir / "src_app" / "ui.tsx").write_text("export const a = eval('1');\n", encoding="utf-8")
    out_j = tmp_path / "qd_lane.json"
    rc_lane_bad, out_lane_bad, _ = call_script_main_captured(
        ast_mod,
        ["--target", str(lane_dir), "--overlay-staging", "--lane-id", "lane_qd", "--quality-diff", "--allowed-files", "scripts/*.py,src_app/*.tsx", "--output-json", str(out_j)],
    )

    err_json = tmp_path / "err_rep.json"
    rc_miss, out_miss, _ = call_script_main_captured(ast_mod, ["--target", str(tmp_path / "absent.py"), "--output-json", str(err_json), "--json"])
    rc_miss_txt, out_txt, _ = call_script_main_captured(ast_mod, ["--target", str(tmp_path / "absent.py")])
    f_not_dir = tmp_path / "not_a_dir.py"
    f_not_dir.write_text("x = 1\n", encoding="utf-8")
    rc_stage_file = call_script_main_captured(ast_mod, ["--stage-dir", str(f_not_dir), "--json"])[0]
    rc_empty = call_script_main_captured(ast_mod, ["--target", "", "--json"])[0]
    ok_py = ws / "scripts" / "ok_plain.py"
    ok_py.write_text("def add(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    rc_pass_txt, out_pass_txt, _ = call_script_main_captured(ast_mod, ["--target", str(ok_py)])
    bad_bytes = ws / "scripts" / "bad_enc.py"
    bad_bytes.write_bytes(b"\xff\xfe\xfd")
    rc_io, out_io, _ = call_script_main_captured(ast_mod, ["--target", str(bad_bytes)])
    return {
        "ov_resolve": (err is None, prod_r == ws.resolve(), stg_r == stg.resolve(), "scripts/legacy_del.py" in deleted_n, [p.name for p in py_files]),
        "scope_gate": (rc_fail, "QD-SCOPE-CREEP" in out_fail, rc_ok, json.loads(out_ok)["passed"]),
        "lane_fe": (rc_lane_bad, out_j.is_file(), "FE-DYNAMIC-EXEC" in out_lane_bad),
        "cli_errors": (rc_miss, err_json.is_file(), json.loads(out_miss)["sast_critical"], rc_miss_txt, "[ERROR]" in out_txt, rc_stage_file, rc_empty),
        "cli_plain": (rc_pass_txt, "[PASS]" in out_pass_txt, rc_io, "[FAIL]" in out_io),
    }


def _run_c046_c041_c044_helpers_and_fe(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    ws = tmp_path / "ws_ov_edge"
    (ws / "scripts" / "pkg").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "skip_l" / "scripts" / "pkg").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "stg_only.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "ok.ts").write_text("export const a = 1;\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "del.ts").write_text("export const d = 1;\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "skip_l" / "scripts" / "ignored.ts").write_text("export const s = 1;\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text("{broken", encoding="utf-8")
    ns = types.SimpleNamespace(stage_dir=None, lane_id=None)
    bad_del_err = agv_cli.resolve_overlay_scan_files([("all", False)], ns, ws)[5] is not None
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/del.ts"]), encoding="utf-8")
    edge_errs = [
        agv_cli.resolve_overlay_scan_files([(t, d)], ns, ws)[5] is not None
        for t, d in (("", False), (str(ws / "missing"), True), (str(ws / ".staging" / "scripts" / "stg_only.py"), True), (str(ws / "scripts" / "no_such.py"), False))
    ]
    py_f, _, pr, sr, dset, ok_err = agv_cli.resolve_overlay_scan_files([(str(ws / "scripts" / "stg_only.py"), False)], ns, ws)
    fe_f = agv_cli.collect_overlay_frontend_files([ws / "scripts"], pr, sr, dset, [".ts"], ["node_modules"])

    (ws / "scripts" / "pkg" / "base.py").write_text("class ProdCls:\n    def m(self) -> int:\n        return 1\ndef pub_fn(a: int) -> int:\n    return a\n_PRIV = 1\n", encoding="utf-8")
    stg_pkg = ws / ".staging" / "lanes" / "skip_l" / "scripts" / "pkg"
    (stg_pkg / "broken.py").write_text("def bad(:\n", encoding="utf-8")
    (stg_pkg / "mid.py").write_text("from pkg.base import *\nfrom .broken import X\n_LAZY_EXPORT_MAP = {'LzCls': ('pkg.base', 'ProdCls')}\n", encoding="utf-8")
    top_p = stg_pkg / "top.py"
    top_p.write_text("from .mid import ProdCls as AliasP, pub_fn, LzCls\n", encoding="utf-8")
    roots, cur_d = agv_models._resolve_local_import_roots(str(top_p))
    col = sig_col_mod.SignatureCollector()
    import ast as _ast
    tree = _ast.parse(top_p.read_text(encoding="utf-8"))
    col.visit(tree)
    sig_col_mod._resolve_local_import_exports(tree, col, roots, cur_d, False, {top_p.resolve()}, {})
    col_bad = sig_col_mod._collect_resolved_module(stg_pkg / "broken.py", [], False, set(), {})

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

    sc_inst = sc_chk.ScopeIntegrityChecker(set())
    sc_inst.visit(_ast.parse("from __future__ import annotations\ng = 1\ndef f(arr, cm):\n    global g\n    g += 1\n    x: MissingT = 1\n    arr[0] = x\n    with cm as w:\n        del arr[0], w\n    try:\n        y = 1\n    except Exception as ex:\n        return (ex, y)\n"))
    sa_inst = sast_mod.SASTConstructChecker(target_file="src_app/api.py")
    sa_inst.visit(_ast.parse("import os, sys, ctypes\np = root / '../x'\ns = 'PYTEST_' + 'CURRENT_TEST'\nk1 = sys.modules['pickle']\nw = ctypes.windll\nm = obj.__subclasses__\nf_ref = os.system\n"))
    sa_ids = {v.symbol_name for v in sa_inst.violations}

    ws_deep = tmp_path / "ws_deep"
    (ws_deep / "scripts").mkdir(parents=True)
    (ws_deep / ".staging" / "scripts").mkdir(parents=True)
    (ws_deep / ".staging" / "scripts" / "stg_only.py").write_text("X = 1\n", encoding="utf-8")
    (ws_deep / ".staging" / "scripts" / "ui.ts").write_text("export const x = eval('1');\n", encoding="utf-8")
    agv_mod = load_nk_script_module("ast_guard_validator")
    ns_qd = agv_cli._build_cli_parser().parse_args(["--overlay-staging", "--quality-diff", "--allowed-files", "tests/*.py", "--json", "all"])
    py_found = agv_cli.expand_py_files_from_targets([ws_deep / ".staging"], exclude_lanes=True)
    qd_v, blocked = agv_cli._run_quality_and_scope_checks(ns_qd, [(ws_deep / ".staging" / "scripts" / "stg_only.py", "def a(): return 1\n", "def a(): return 2\n")], [ws_deep / ".staging"], ws_deep, overlay_ctx=(ws_deep.resolve(), (ws_deep / ".staging").resolve(), set()))
    all_py, all_t, all_err = agv_mod._collect_direct_targets_and_files([("all", False)], ws, exclude_lanes=True)
    _, _, empty_err = agv_mod._collect_direct_targets_and_files([("", False)], ws)
    _, _, miss_err = agv_mod._collect_direct_targets_and_files([(str(ws / "no_dir"), False)], ws)
    _, _, notdir_err = agv_mod._collect_direct_targets_and_files([(str(stg_pkg / "broken.py"), True)], ws)
    try:
        agv_mod.__getattr__("NO_SUCH_AGV_EXPORT")
        attr_err = False
    except AttributeError:
        attr_err = True
    _ = capsys.readouterr()
    return {
        "ov_edge": (bad_del_err, all(edge_errs), ok_err is None, [p.name for p in py_f], [p.name for p in fe_f]),
        "reexp": ((ws / "scripts") in roots and cur_d == stg_pkg.resolve(), {"AliasP", "LzCls"}.issubset(col.classes), "pub_fn" in col.signatures and "_PRIV" not in col.defined_globals, col_bad.signatures == {}),
        "fe_dir": (agv_cli.scan_frontend_directory(tmp_path / "absent"), len(viols_stg), viols_stg[0].line_number, len(viols_single), viols_single[0].rule_id),
        "scope_sast": (sc_inst.violations, {"Path.traversal", "SAST-GAMING-D01", "sys.modules", "ctypes.windll", "__subclasses__", "os.system"}.issubset(sa_ids)),
        "agv_deep": (len(py_found), blocked >= 2, any(v.rule_id == "QD-SCOPE-CREEP" for v in qd_v), any(v.rule_id == "FE-DYNAMIC-EXEC" for v in qd_v), len(all_py) >= 1 and len(all_t) >= 1 and all_err is None),
        "agv_errs": ("Empty" in str(empty_err), "does not exist" in str(miss_err), "not a directory" in str(notdir_err), attr_err, agv_mod.__getattr__("ASTGuardValidator") is not None),
    }


def _run_c048_holdout_integrity_and_assets(tmp_path: Path) -> Dict[str, Any]:
    ol_mod = load_script_by_relpath("c048_ol", "scripts/_internal/nk_common/oracle_lock.py")
    res_builder = dast_hv.verify_sandbox_holdouts(tmp_path, tmp_path, "builder", [], [])
    tomb_errs = dast_hv._check_overlay_and_tombstones({"tests/evals/skill_golden_eval_set.json", "nk_tracking/oracle_lock.json"}, ["tests/test_x.py", "nk_tracking/oracle_holdout/a.json"])

    prod, sb = _setup_c048_holdout_pair(tmp_path, ol_mod)
    ok_res = dast_hv.verify_sandbox_holdouts(prod, sb, "evaluator", [], [])
    sb_test = sb / "tests" / "test_sample.py"
    orig_test = sb_test.read_text(encoding="utf-8")
    sb_test.write_text("def test_ok() -> None:\n    assert True\n", encoding="utf-8")
    tamper_lock = dast_hv.verify_sandbox_holdouts(prod, sb, "evaluator", [], [])
    sb_test.write_text(orig_test, encoding="utf-8")
    (sb / "nk_tracking" / "oracle_holdout" / "ho.json").write_text('{"holdout": 9}', encoding="utf-8")
    tamper_ho = dast_hv.verify_sandbox_holdouts(prod, sb, "evaluator", [], [])

    ws_d, sb_d = tmp_path / "ws_hvd", tmp_path / "sb_hvd"
    (ws_d / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (sb_d / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (ws_d / "scripts").mkdir(parents=True)
    (ws_d / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    exp_sha = dast_hv.compute_lf_sha256(ws_d / "scripts" / "x.py")
    (ws_d / "nk_tracking" / "gov.json").write_text("{}", encoding="utf-8")
    comb_ok = dast_hv.compute_combined_sha256({"scripts/x.py": exp_sha})
    (sb_d / "nk_tracking" / "governance_lock.json").write_text("{}", encoding="utf-8")
    _, _, _, lk_errs, _, _ = dast_hv._run_all_lock_verifications(ws_d, sb_d, set(), set())
    (ws_d / "nk_tracking" / "oracle_holdout" / "a.json").write_text('{"a": 1}', encoding="utf-8")
    (sb_d / "nk_tracking" / "oracle_holdout" / "a.json").write_text('{"a": 2}', encoding="utf-8")
    oh_txt = "|".join(dast_hv._check_oracle_holdout_assets(ws_d, sb_d))
    return {
        "guard": (res_builder["passed"], "evaluator" in res_builder["error"], len(tomb_errs), "sovrascrivere" in "\n".join(tomb_errs) and "tombstone" in "\n".join(tomb_errs), dast_hv._is_protected_holdout_path("tests/evals/a.json", False), dast_hv._is_protected_holdout_path("scripts/ok.py", True)),
        "integrity": (ok_res["passed"], ok_res["prod_oracle_lock_passed"], ok_res["verified_locked_count"] >= 2, tamper_lock["passed"], "modified_locked:tests/test_sample.py" in tamper_lock["mismatches"], tamper_ho["passed"], "alterato" in "\n".join(tamper_ho["errors"])),
        "deep": (
            dast_hv._check_prod_extra_entries("gov.json", ws_d.resolve(), Path("."), {"scripts/x.py": exp_sha}, "0" * 64) is not None,
            dast_hv._verify_prod_extra_lock("gov.json", ws_d / "nk_tracking" / "gov.json", ws_d, {"files": {"scripts/x.py": exp_sha}, "combined_sha256": comb_ok}, Path(".")) is None,
            dast_hv._verify_prod_extra_lock("gov.json", ws_d / "nk_tracking" / "gov.json", ws_d, {"files": []}, Path(".")) is not None,
            "non autorizzato" in "|".join(lk_errs) and len(lk_errs) >= 1,
            "alterato" in oh_txt,
        ),
    }


def _run_c048_dast_e2e_audit(tmp_path: Path) -> Dict[str, Any]:
    p_json = dast_ea._parse_ast_guard_output(1, '{"passed": false, "files_scanned": 2, "total_violations": 0}', "")
    p_txt = dast_ea._parse_ast_guard_output(1, "- [HIGH] bad\n", "err")
    pt_dots = dast_ea._build_pytest_metrics(0, "... [100%]\n", "", 0.1)
    pt_skip = dast_ea._build_pytest_metrics(0, "1 passed, 1 skipped\n", "", 0.1)
    pt_empty = dast_ea._build_pytest_metrics(5, "no tests ran\n", "", 0.1)
    env = dast_ea._build_shadow_probe_env(lambda: {"NK_CONVERSATION_ID": "x"}, str(tmp_path), tmp_path)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_ea, "_resolve_prod_ast_guard_path", lambda **_k: tmp_path / "no_agv.py")
        miss_ast = dast_ea._run_ast_guard_on_sandbox(tmp_path, {}, 5.0, lambda *_a, **_k: None, sys)
    boom_ast = dast_ea._run_ast_guard_on_sandbox(tmp_path, {}, 5.0, lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("agv crash")), sys)
    payload_err: Dict[str, Any] = {}
    dast_ea._persist_diagnostic_report(payload_err, lambda *_a, **_k: (_ for _ in ()).throw(OSError("disk full")), lane_id="l1", repo_root=tmp_path)
    disp_empty = dast_ea._run_sandbox_suite_dispatch(tmp_path, tmp_path, {}, 5.0, lambda *_a, **_k: None, sys, types, None)

    ws = tmp_path / "ws_ea_ok"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "tests" / "test_a.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_ea, "_run_job_isolated_subprocess", lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, '{"passed": true, "files_scanned": 1, "total_violations": 0}' if "ast_guard" in " ".join(cmd) else "1 passed in 0.1s", ""))
        ok_res = dast_ea.run_staging_shadow_verification(ws, run_ast_guard=True, run_pytest=True, profile="builder")
    return {
        "parsers": (p_json["passed"], p_json["violations"], p_txt["violations"], pt_dots["tests_passed"], pt_skip["passed"], pt_empty["no_tests_collected"], "NK_CONVERSATION_ID" not in env),
        "absent": dast_ea.run_staging_shadow_verification(tmp_path / "absent")["passed"],
        "errors": (miss_ast["executed"], boom_ast["passed"], "disk full" in payload_err["diagnostic_warning"], disp_empty["executed"]),
        "flow": (ok_res["passed"], ok_res["sandbox_cleaned"]),
    }


def _run_c047_sandbox_fs_and_overlay_lifecycle(tmp_path: Path) -> Dict[str, Any]:
    pkg = tmp_path / "pkg_root"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__pycache__").mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "app.py").write_text("X = 1\n", encoding="utf-8")
    (pkg / "sub" / "mod.py").write_text("Y = 2\n", encoding="utf-8")
    (pkg / "__pycache__" / "app.pyc").write_bytes(b"00")
    with dast_sfs.ShadowSandbox("sb_g4_tree_int") as sb_t:
        rel_entry, py_roots = dast_sfs.copy_script_package_context(sb_t, pkg / "app.py")
        sub_ok = (sb_t.sandbox_dir / "pkg_root" / "sub" / "mod.py").is_file()
        cache_skip = not (sb_t.sandbox_dir / "pkg_root" / "__pycache__").exists()
        extra_name = sb_t.copy_file(pkg / "app.py", "extra_dir/").name
        sb_t.write_file("tests/evals/e.json", "{}")
        sb_t.write_file("nk_tracking/tensor_sessions/a.json", "{}")
        stripped_t = dast_sfs._strip_builder_holdouts_from_sandbox(sb_t.sandbox_dir)
        py_root_ok = py_roots[0] == str(sb_t.sandbox_dir)

    src_f = tmp_path / "sample.py"
    src_f.write_text("X = 1\n", encoding="utf-8")
    with dast_sfs.ShadowSandbox("sb_g4_cp_edge") as sb_cp:
        try:
            sb_cp.copy_file(tmp_path / "absent.py")
            miss_err = False
        except FileNotFoundError:
            miss_err = True
        (sb_cp.sandbox_dir / "existing_d").mkdir()
        tree_d = tmp_path / "pkg_tree"
        (tree_d / "empty_sub").mkdir(parents=True)
        (tree_d / "a.py").write_text("X = 1\n", encoding="utf-8")
        (tree_d / "b.pyc").write_bytes(b"1")
        c_first = dast_sfs._copy_tree_to_sandbox(sb_cp, tree_d, "pkg_dst", overwrite=False, max_files=1)
        c_skip = dast_sfs._copy_tree_to_sandbox(sb_cp, tree_d, "pkg_dst", overwrite=False)
        c_trail = sb_cp.copy_file(src_f, "trail_d/").parent.name
        c_exist = sb_cp.copy_file(src_f, "existing_d").parent.name

    sb = dast_sfs.ShadowSandbox("sb_g4_life_1")
    raw_bytes = sb.write_file("raw.bin", b"\x00\x01").read_bytes()
    sb.write_file("sub/sample.py", "OLD")
    copied_over = sb.copy_file(src_f, "sub/sample.py").read_text(encoding="utf-8")
    ro_f = sb.write_file("nk_tracking/tensor_sessions/ro.json", "{}")
    os.chmod(ro_f, stat.S_IREAD)
    stripped_ro = dast_sfs._strip_builder_holdouts_from_sandbox(sb.sandbox_dir)

    async def _async_sb() -> bool:
        async with dast_sfs.ShadowSandbox("sb_g4_async") as asb:
            return asb.write_file("a.txt", "1").is_file()

    async_ok = asyncio.run(_async_sb())
    sb.cleanup()
    sb.cleanup()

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
            ov_flags = ("scripts/new.py" in ov, "scripts/del_me.py" in dels, not (sb_ov.sandbox_dir / "scripts" / "del_me.py").exists(), (sb_ov.sandbox_dir / ".github" / "ci.yml").is_file(), (sb_ov.sandbox_dir / "custom_dir" / "mod.py").is_file(), (sb_ov.sandbox_dir / "root.py").is_file(), not (sb_ov.sandbox_dir / ".env").exists())

    del_m = tmp_path / ".deleted_files.json"
    empty_m = dast_so._parse_deleted_files_manifest(del_m)
    del_m.write_text(json.dumps(["  "]), encoding="utf-8")
    try:
        dast_so._parse_deleted_files_manifest(del_m)
        bad_m_err = False
    except ValueError:
        bad_m_err = True
    port = dast_so.allocate_dast_port("g4_so_p", repo_root=ws, lease_id="dast_g4_test_p")
    rep_p = dast_so.resolve_dast_lane_report_path(tmp_path, "g4_so_p", repo_root=ws)
    dast_so.cleanup_nvme_staging_snapshot(None)
    return {
        "pkg": (rel_entry, sub_ok, cache_skip, extra_name, "tests/evals" in stripped_t and "nk_tracking/tensor_sessions" in stripped_t, py_root_ok),
        "copy_edge": (miss_err, c_first, c_skip, c_trail, c_exist, dast_sfs._should_copy_child_pkg(tree_d / "empty_sub"), dast_sfs._should_copy_child_pkg(tree_d), dast_sfs._is_sandbox_cycle_dir(Path(tempfile.gettempdir()))),
        "life": (raw_bytes, copied_over, "nk_tracking/tensor_sessions" in stripped_ro, async_ok, sb.sandbox_dir.exists()),
        "ov_prep": ov_flags,
        "so_misc": (empty_m, bad_m_err, dast_so._resolve_lane_staging_dir(ws.resolve(), ws / ".staging", "l_ov").name, dast_so.snapshot_overlay_staging_to_nvme(ws / "no_stg", None) == (ws / "no_stg", None), port >= 18000 and "g4_so_p" in rep_p.name),
    }


def _run_c047_fe_shadow_and_lifecycle(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    from _internal.nk_common import lane_leases

    ev_errs = 0
    for bad in (
        "npx -y npm install lodash", 'npx --call="npm install"', "npm un lodash", "npm prune", "npm audit fix",
        "cmd /c rmdir /s /q node_modules", 'powershell -Command "Remove-Item node_modules"',
        "node -e \"require('fs').rmSync('node_modules')\"", "node -p=\"require('child_process').execSync('npm install')\"",
    ):
        try:
            dast_so.assert_no_node_modules_mutation_cmd(bad)
        except ValueError:
            ev_errs += 1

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

    with dast_so.FrontendShadowSandbox(fe_proj, lane_id="g4_fe_ov", overlay_staging=True, host_node_modules=fe_proj / "node_modules", lease_registry_path=tmp_path / "leases.json") as sb:
        ov_got = (
            (sb.shadow_dir / "src" / "keep.ts").read_text(encoding="utf-8"),  # type: ignore[operator]
            (sb.shadow_dir / "src" / "added.ts").is_file(),  # type: ignore[operator]
            (sb.shadow_dir / "src" / "remove.ts").exists(),  # type: ignore[operator]
            (fe_proj / "src" / "remove.ts").is_file(),
            (sb.shadow_dir / "node_modules" / "pkg" / "idx.js").is_file(),  # type: ignore[operator]
            sb.run_command(["npm", "test"], run_sub_fn=lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "ok", "")).returncode,
        )

    try:
        dast_so.FrontendShadowSandbox(fe_proj).run_command(["npm", "test"])
        inact_err = False
    except RuntimeError:
        inact_err = True
    try:
        dast_so.evaluate_frontend_test_suite(fe_proj, {}, 5.0, lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")), lane_id="g4_lease_err")
        lease_err = False
    except RuntimeError:
        lease_err = True
    lease_clean = not any(str(r.get("lease_id", "")).startswith("fe_eval_") for r in lane_leases.list_active_leases(prune_dead=False))

    recorded: List[Tuple[int, int]] = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_so, "allocate_lane_loopback_port", lambda lane, *, port_min=18000, port_max=28999, **_k: recorded.append((port_min, port_max)) or (18001 if lane.endswith("_be2") else 28999))
        with dast_so.FrontendShadowSandbox(fe_proj, lane_id="g4_pmax") as sb_p:
            ports = (sb_p.fe_port, sb_p.be_port, len(recorded), recorded[-1][0] <= recorded[-1][1])
        rc_bad = dast_so.run_fe_shadow_cli_command(fe_proj, "npm install bad", lane_id="g4_fe3", as_json=True)
        mp.setattr(dast_so, "_run_job_isolated_subprocess", lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "fe pass", ""))
        rc_ok = dast_so.run_fe_shadow_cli_command(fe_proj, "npm test", lane_id="g4_fe3", as_json=True)
    out = capsys.readouterr().out
    return {"evasion": ev_errs, "ov_got": ov_got, "errors": (inact_err, lease_err, lease_clean), "ports": ports, "cli": (rc_bad, rc_ok, '"PASS"' in out)}


class _FakeAsyncFuzzProc:
    pid = 999
    returncode = 0

    async def communicate(self) -> tuple[bytes, bytes]:
        return b"ok_out", b""

    def kill(self) -> None:
        return None

    async def wait(self) -> int:
        return 0


def _run_c047_dast_cli_process_and_fuzzer(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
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
        try:
            dast_pkg._mount_script_into_overlay(sb, ho_sc, ws, ws / ".staging", "builder", dast_sfs.copy_script_package_context, dast_pkg._BUILDER_STRIP_PATHS)
            ho_err = False
        except ValueError:
            ho_err = True
        pp_ok = str(sb.sandbox_dir) in dast_pkg._compose_sandbox_pythonpath(sb.sandbox_dir, roots_s, stg_sc, "evaluator", False)

    args_ov = dast_pkg._build_cli_parser().parse_args(["--overlay-staging", str(ws), "--lane-id", "l1", "--report-to-tracking", "--json"])
    rc_ov = dast_pkg._run_overlay_cli(args_ov, lambda **_k: {"status": "PASS", "passed": True, "overlay_files_count": 1}, dast_pkg.write_atomic_dast_report)
    ov_txt = capsys.readouterr().out
    cli_rcs = (
        dast_pkg.main(["--script", str(tmp_path / "missing.py")]),
        dast_pkg.main(["--script", str(prod_sc), "--overlay-staging", str(tmp_path / "no_ov"), "--json"]),
        dast_pkg.main([]),
        dast_pkg.main(["--profile", "builder", "--verify-holdout"]),
    )

    killed: List[str] = []

    class _SyncProc:
        pid, returncode, stdout, stderr = 321, 0, None, None

        def communicate(self, timeout: float = 0.0) -> Tuple[str, str]:
            return "hello", ""

        def kill(self) -> None:
            killed.append("kill")

        def wait(self, timeout: float = 0.0) -> int:
            return 0

    fake_sub = types.SimpleNamespace(PIPE=-1, DEVNULL=-3, TimeoutExpired=subprocess.TimeoutExpired, CompletedProcess=subprocess.CompletedProcess, SubprocessError=subprocess.SubprocessError, Popen=lambda *_a, **_k: _SyncProc(), run=lambda *_a, **_k: None)
    wj_map: Dict[str, Any] = {"sys": types.SimpleNamespace(platform="linux"), "subprocess": fake_sub}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_wj, "_facade_attr", lambda n, d: wj_map.get(n, d))
        cp_lin = dast_wj._run_job_isolated_subprocess(["py"], tmp_path, {}, 2.0)
        wj_map = {"sys": types.SimpleNamespace(platform="win32"), "subprocess": fake_sub, "_create_kill_on_close_job": lambda *_a: 9, "_assign_pid_to_job": lambda *_a: True, "_resume_process_primary_thread": lambda *_a: False, "_close_job_handle_safe": lambda *_a: None}
        try:
            dast_wj._run_job_isolated_subprocess(["py"], tmp_path, {}, 2.0)
            res_err = False
        except OSError:
            res_err = True

    class _AsyncProc:
        def __init__(self, mode: str) -> None:
            self.pid, self.returncode, self._mode = 777, (None if mode == "to" else 0), mode

        async def communicate(self) -> Tuple[bytes, bytes]:
            if self._mode != "ok":
                await asyncio.sleep(0.05)
            return b"ok_out", b""

        def kill(self) -> None:
            self.returncode = -9

        async def wait(self) -> int:
            return -9

    async def _run_fuzz(mode: str, ep_map: Dict[str, Any]) -> Any:
        runner = dast_ep.DASTSandboxRunner(dast_pkg.SandboxConfig(timeout_sec=0.5, max_memory_mb=1, poll_interval_sec=0.005))
        with dast_sfs.ShadowSandbox(f"sb_fuzz_{mode}") as sb_f:
            try:
                return await runner.run_in_sandbox(sb_f, ["py", "-c", "1"])
            except RuntimeError as exc:
                return str(exc)

    closed_jobs: List[object] = []
    ep_map: Dict[str, Any] = {}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_ep, "_facade_attr", lambda n, d: ep_map.get(n, d))
        fuzz_results: List[Any] = []
        for mode in ("ok", "fail_assign", "to", "oom"):
            rss_val = 500 * 1024 * 1024 if mode == "oom" else 1024
            t_seq = iter([0.0, 0.0, 0.02, 5.0, 5.1] if mode == "to" else [0.0, 0.0, 0.01, 0.02, 0.03])
            proc_obj = _FakeAsyncFuzzProc() if mode == "ok" else _AsyncProc(mode)
            fake_aio = types.SimpleNamespace(subprocess=types.SimpleNamespace(PIPE=-1, DEVNULL=-3), create_subprocess_exec=lambda *_a, _p=proc_obj, **_k: asyncio.sleep(0, result=_p), sleep=lambda _s: asyncio.sleep(0.005), create_task=asyncio.create_task, CancelledError=asyncio.CancelledError)
            ep_map = {
                "asyncio": fake_aio, "subprocess": fake_sub, "sys": types.SimpleNamespace(platform="win32"), "_HAS_PSUTIL": False,
                "_create_kill_on_close_job": lambda *_a: 11, "_assign_pid_to_job": lambda *_a, _ok=(mode != "fail_assign"): _ok,
                "_resume_process_primary_thread": lambda *_a: True, "_close_job_handle_safe": lambda jh: closed_jobs.append(jh),
                "_get_process_memory_rss": lambda *_a, **_k: rss_val, "_terminate_process_tree_fallback": lambda *_a: 0,
                "time": types.SimpleNamespace(perf_counter=lambda: next(t_seq, 5.2)),
            }
            fuzz_results.append(asyncio.run(_run_fuzz(mode, ep_map)))

    return {
        "mount": (dast_pkg._resolve_hub_repo_root().is_dir(), rel_p, rel_s, len(roots_p) >= 1 and len(roots_s) == 2, rel_ext.startswith("_nk_poc_"), ho_err, pp_ok),
        "cli": (rc_ov, "tracking_report_file" in ov_txt, cli_rcs, dast_pkg._resolve_explicit_report_path("   ") is None, dast_pkg._resolve_explicit_report_path("out.json") == Path("out.json")),
        "win32": ((cp_lin.returncode, cp_lin.stdout), res_err, "kill" in killed),
        "fuzz": (fuzz_results[0].success, "AssignProcessToJobObject" in str(fuzz_results[1]), 11 in closed_jobs, fuzz_results[2].timed_out, fuzz_results[3].memory_exceeded, dast_ep.DASTSandboxRunner().kill_process_tree(None)),
    }


def test_c046_overlay_cli_scan_scope_and_lane(tmp_path: Path) -> None:
    """[C-046] Verifica CLI ast_guard_validator --overlay-staging, --allowed-files, --lane-id e rc=2/IO_ERROR."""
    res = _run_c046_overlay_cli_matrix(tmp_path)
    assert res["ov_resolve"] == (True, True, True, True, ["mod_a.py", "rogue.py"])
    assert res["scope_gate"] == (1, True, 0, True)
    assert res["lane_fe"] == (1, True, True)
    assert res["cli_errors"] == (2, True, 1, 2, True, 2, 2)
    assert res["cli_plain"] == (0, True, 1, True)


def test_c046_c041_c044_overlay_helpers_reexports_and_fe_dir(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-046][C-041][C-044] Verifica overlay helpers, catena re-export su lane e scan_frontend_directory."""
    res = _run_c046_c041_c044_helpers_and_fe(tmp_path, capsys)
    assert res["ov_edge"] == (True, True, True, ["stg_only.py"], ["ok.ts"])
    assert res["reexp"] == (True, True, True, True)
    assert res["fe_dir"] == ([], 1, 2, 1, "FE-DYNAMIC-EXEC")
    assert res["scope_sast"] == ([], True)
    assert res["agv_deep"] == (1, True, True, True, True)
    assert res["agv_errs"] == (True, True, True, True, True)


def test_c048_holdout_guards_integrity_and_assets_deep(tmp_path: Path) -> None:
    """[C-048] Verifica guard profilo/tombstone holdout, integrita oracle_lock, tamper detection e extra lock."""
    res = _run_c048_holdout_integrity_and_assets(tmp_path)
    assert res["guard"] == (False, True, 4, True, True, False)
    assert res["integrity"] == (True, True, True, False, True, False, True)
    assert res["deep"] == (True, True, True, True, True)


def test_c048_dast_e2e_audit_full_flow(tmp_path: Path) -> None:
    """[C-048] Verifica run_staging_shadow_verification end-to-end, parser AST/pytest e diagnostica."""
    res = _run_c048_dast_e2e_audit(tmp_path)
    assert res["parsers"] == (False, 1, 1, 3, False, True, True)
    assert res["absent"] is False
    assert res["errors"] == (False, False, True, False)
    assert res["flow"] == (True, True)


def test_c047_dast_sandbox_fs_and_staging_overlay_lifecycle(tmp_path: Path) -> None:
    """[C-047] Verifica ShadowSandbox sync/async, copy_tree, strip RO holdouts e prepare_staging_overlay."""
    res = _run_c047_sandbox_fs_and_overlay_lifecycle(tmp_path)
    assert res["pkg"] == ("pkg_root/app.py", True, True, "app.py", True, True)
    assert res["copy_edge"] == (True, 1, 0, "trail_d", "existing_d", False, True, True)
    assert res["life"] == (b"\x00\x01", "X = 1\n", True, True, False)
    assert res["ov_prep"] == (True, True, True, True, True, True, True)
    assert res["so_misc"] == ([], True, "l_ov", True, True)


def test_c047_fe_shadow_evasion_overlay_and_lifecycle(isolated_nk_env: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-047] Verifica FrontendShadowSandbox evasion, staging overlay/tombstone, port 28999 clamp e lease."""
    _ = isolated_nk_env
    res = _run_c047_fe_shadow_and_lifecycle(tmp_path, capsys)
    assert res["evasion"] == 9
    assert res["ov_got"] == ("staged_new", True, False, True, True, 0)
    assert res["errors"] == (True, True, True)
    assert res["ports"] == (28999, 18001, 3, True)
    assert res["cli"] == (2, 0, True)


def test_c047_dast_cli_mount_process_and_fuzzer_watchdog(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-047] Verifica DAST CLI mount/overlay, JobObject win32_job e DASTSandboxRunner timeout/OOM."""
    res = _run_c047_dast_cli_process_and_fuzzer(tmp_path, capsys)
    assert res["mount"] == (True, "scripts/p_sc.py", "scripts/s.py", True, True, True, True)
    assert res["cli"] == (0, True, (1, 1, 0, 1), True, True)
    assert res["win32"] == ((0, "hello"), True, True)
    assert res["fuzz"] == (True, True, True, True, True, True)
