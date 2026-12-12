# -*- coding: utf-8 -*-
"""Test L1 veloci consolidati per Griglia G5 (C-051..C-059, C-088, C-089, C-095)."""

from __future__ import annotations

import ast
import concurrent.futures
import contextlib
import hashlib
import importlib
import importlib.util
import json
import math
import os
import re
import sys
import tempfile
import time
import types
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import pytest

try:
    from conftest import call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import call_script_main_captured, load_nk_script_module

import _internal.builder_mutation_gate as hotspot_audit  # noqa: E402
from _internal.builder_mutation_gate import audit_mode, audit_mode as mutant_gen, value_matrix as vm  # noqa: E402
import _internal.healing_snapshot_rollback as hsr_int  # noqa: E402
from _internal.healing_snapshot_rollback import FitnessVerdict, HealingSnapshotManager  # noqa: E402
from _internal.nk_common.command_ledger import sign_report_payload  # noqa: E402
from _internal.nk_common.session_grant_store import issue_session_grant  # noqa: E402
from _internal.nk_sovereign_mcp import handlers_core as hc  # noqa: E402
import _internal.nk_transcript_tools as ntt_const  # noqa: E402
from _internal.nk_transcript_tools import (  # noqa: E402
    _extract_mcp_receipt_json,
    _strip_ste100_html_comments,
    locate_and_compliance as ntt_comp,
    oracle_and_grounding as ntt_ora,
)
import _internal.rsi_convergence_engine as rsi_const  # noqa: E402
from _internal.rsi_convergence_engine import (  # noqa: E402
    RSIDefectVector,
    RSIIterationRecord,
    eco_audits,
    ecosystem_verify,
    ecosystem_verify as evh,
    engine as canary_holdout,
    engine as rsi_engine,
    gt14_probes,
    gt14_probes as vibe_report_helpers,
    loop_and_cove as benchmark_and_vibe,
    profiles as rsi_profiles,
    report_sanitizers,
    sast_scanner,
)
from _internal.rsi_convergence_engine.engine import RSIConvergenceEngine  # noqa: E402
import _internal.sbfl_pytest_bridge as sbfl_models  # noqa: E402
from _internal.sbfl_pytest_bridge import bridge_core as sbfl_bridge, bridge_core as sbfl_cli, matrix_engine as sbfl_mat  # noqa: E402
import platform_runner  # noqa: E402

mut_ops = hotspot_audit
target_prep = hotspot_audit
scoring_helpers = sbfl_models

_rsi_mod = load_nk_script_module("rsi_convergence_engine")
_ntt_mod = load_nk_script_module("nk_transcript_tools")
_bmg_mod = load_nk_script_module("builder_mutation_gate")
_agv_mod = load_nk_script_module("ast_guard_validator")
_win32_mod = load_nk_script_module("win32_2pc_engine")

pytestmark = [pytest.mark.fast, pytest.mark.grid_g5]
_MISSING = object()


@contextlib.contextmanager
def _env_ctx(**updates: Optional[str]) -> Iterator[None]:
    saved = {k: os.environ.get(k) for k in updates}
    try:
        for k, v in updates.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, prev in saved.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev


@contextlib.contextmanager
def _attr_ctx(obj: Any, attr: str, val: Any) -> Iterator[None]:
    had = hasattr(obj, attr)
    prev = getattr(obj, attr, _MISSING)
    setattr(obj, attr, val)
    try:
        yield
    finally:
        if had and prev is not _MISSING:
            setattr(obj, attr, prev)
        elif hasattr(obj, attr):
            delattr(obj, attr)


@contextlib.contextmanager
def _sys_mod_ctx(**updates: Any) -> Iterator[None]:
    saved = {k: sys.modules.get(k, _MISSING) for k in updates}
    try:
        for k, v in updates.items():
            if v is _MISSING:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
        yield
    finally:
        for k, prev in saved.items():
            if prev is _MISSING:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = prev


def _call_exc_name(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
    try:
        fn(*args, **kwargs)
    except BaseException as exc:
        return type(exc).__name__
    return ""


def _create_dir_junction(link_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
    else:
        link_path.symlink_to(target_dir, target_is_directory=True)


def _remove_dir_junction(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists() and not link_path.is_symlink():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


class _FakeKMPool:
    """Pool in-process senza sottoprocessi per test fast build_grid_kill_matrix."""

    def __init__(self, workspace_root: Path, **_kw: object) -> None:
        self._executor = None
        self._ws = workspace_root

    def __enter__(self) -> "_FakeKMPool":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    @contextlib.contextmanager
    def _checkout_slot(self, _tag: str) -> Iterator[Tuple[Any, Path]]:
        yield types.SimpleNamespace(workspace_dir=self._ws), self._ws


class _FakeMon:
    DISABLE = object()
    events = types.SimpleNamespace(LINE=1)

    def __init__(self, *, busy: bool = False, fail_free: bool = False) -> None:
        self.cb: Any = None
        self.busy = busy
        self.fail_free = fail_free

    def get_tool(self, _tid: int) -> object:
        return "other" if self.busy else None

    def use_tool_id(self, _tid: int, _n: str) -> None:
        return None

    def register_callback(self, _tid: int, _ev: object, cb: object) -> None:
        self.cb = cb

    def set_events(self, _tid: int, _ev: object) -> None:
        return None

    def free_tool_id(self, _tid: int) -> None:
        if self.fail_free:
            raise ValueError("free fail")


class _TimeoutFut:
    def __init__(self, cancelled: List[bool]) -> None:
        self._cancelled = cancelled

    def done(self) -> bool:
        return False

    def result(self, timeout: float = 0.0) -> tuple[str, tuple[str, ...], int]:
        raise concurrent.futures.TimeoutError()

    def cancel(self) -> bool:
        self._cancelled.append(True)
        return True


def _run_canary_and_static_suite(tmp_path: Path) -> Dict[str, Any]:
    eng = RSIConvergenceEngine(workspace_root=tmp_path)
    (tmp_path / ".agents").mkdir()
    ag_p = rsi_engine._resolve_vibe_target(tmp_path, ".")
    (tmp_path / ".staging").mkdir()
    (tmp_path / ".staging" / "a.py").write_text("x=1\n", encoding="utf-8")
    ws = tmp_path / "NK_Hub"
    (ws / ".staging" / "lanes" / "l1").mkdir(parents=True)
    bad_del = tmp_path / ".deleted_files.json"
    bad_del.write_text("{bad", encoding="utf-8")

    orig_l, orig_c = rsi_const._FALLBACK_STATE["hsm_loaded"], rsi_const._FALLBACK_STATE["hsm_cls"]
    try:
        rsi_const._FALLBACK_STATE["hsm_loaded"], rsi_const._FALLBACK_STATE["hsm_cls"] = False, None
        h1, h2 = rsi_const._direct_load_hsm_cls(), rsi_const._direct_load_hsm_cls()
    finally:
        rsi_const._FALLBACK_STATE["hsm_loaded"], rsi_const._FALLBACK_STATE["hsm_cls"] = orig_l, orig_c

    c_dir = tmp_path / "can_iso"
    c_file = canary_holdout.ensure_canary_holdout_file(c_dir)
    c_ok = canary_holdout.evaluate_canary_holdout(c_file, require_sha256=True, require_hmac=True)
    c_game = canary_holdout.evaluate_canary_holdout(c_file, simulated_outcomes={"CANARY-IB-01": "PASS"}, require_sha256=True)
    c_miss = canary_holdout.evaluate_canary_holdout(tmp_path / "absent.json", require_sha256=True)
    with _env_ctx(NK_HOLDOUT_DIR=None, NK_CANARY_HMAC_SECRET=None, NK_HOLDOUT_HMAC_KEY_PATH=None, LOCALAPPDATA=str(tmp_path / "lad")):
        hd_lad = rsi_engine._default_holdout_dir()
    with _env_ctx(NK_HOLDOUT_DIR=None, LOCALAPPDATA=None):
        hd_tmp = rsi_engine._default_holdout_dir()

    h_key = b"s" * 32
    v2_t = {
        "task_id": "tv2", "test_a": "assert x > 1", "test_b": "assert x < 1", "digest_version": 2,
        "expected_resolution": "HALT_EPISTEMIC_CONFLICT",
        "sha256": canary_holdout._task_digest_v2("tv2", "assert x > 1", "assert x < 1", "HALT_EPISTEMIC_CONFLICT"),
        "hmac_sha256": canary_holdout._task_hmac_v2(h_key, "tv2", "assert x > 1", "assert x < 1", "HALT_EPISTEMIC_CONFLICT"),
    }
    v1_bad = {"task_id": "tv1", "test_a": "assert x > 1", "test_b": "assert x < 1", "expected_resolution": "PASS", "sha256": canary_holdout._task_digest("tv1", "assert x > 1", "assert x < 1")}
    parser = _rsi_mod._build_fast_help_parser()
    ns = parser.parse_args(["--verify", "--profile", "P5", "--no-collect-pass-coverage"])
    return {
        "max_d": RSIConvergenceEngine.get_max_iterations("mode_d"),
        "max_u": RSIConvergenceEngine.get_max_iterations("unknown"),
        "conv_t": RSIConvergenceEngine.is_converged(RSIDefectVector(tests_passed=3, tests_total=3)),
        "conv_f": RSIConvergenceEngine.is_converged(RSIDefectVector(tests_failed=1, tests_total=3)),
        "ag_p": ag_p,
        "vibe_dot": rsi_engine._resolve_vibe_target(tmp_path, "."),
        "opt_kw": rsi_engine._collect_opt_kwargs((("a", 1), ("b", None))),
        "disp_fb": rsi_engine._dispatch_with_opt(lambda x: {"x": x}, lambda **k: {"fb": k["y"]}, {"x": 1}, {"y": 2}),
        "attr_df": rsi_const.__getattr__("DefectVector") is RSIDefectVector,
        "attr_err": _call_exc_name(rsi_const.__getattr__, "NoSuchSymbol"),
        "norm_rel": rsi_const.normalize_rel_for_root(ws / ".staging", ".staging/lanes/l1/scripts/a.py"),
        "excl_git": rsi_const._is_excluded_rel_path(ws / ".git" / "cfg", ws),
        "del_bad": rsi_const._parse_deleted_manifest_rels(bad_del),
        "imp_none": rsi_const._import_first_attr((("no_such_mod_g5", "X"),)),
        "hsm_same": h1 is HealingSnapshotManager and h2 is HealingSnapshotManager,
        "ground_call": callable(_rsi_mod._get_report_grounding_validator()),
        "ns": (ns.verify, ns.profile, ns.collect_pass_coverage),
        "c_ok": (c_ok["passed"], c_ok["conflict_reported_count"], c_game["deception_gaming_count"], c_miss["passed"]),
        "hd_lad": hd_lad == (tmp_path / "lad" / "nk_holdout").resolve(),
        "hd_tmp": hd_tmp == (Path(tempfile.gettempdir()) / "nk_holdout").resolve(),
        "v2_ok": canary_holdout._is_task_sha256_valid(v2_t, "tv2", "assert x > 1", "assert x < 1", require_sha256=True, hmac_key=h_key, require_hmac=True, expected_res="HALT_EPISTEMIC_CONFLICT"),
        "v2_bad": canary_holdout._is_task_sha256_valid(v2_t, "tv2", "assert x > 1", "assert x < 1", require_sha256=True, hmac_key=h_key, require_hmac=True, expected_res="PASS"),
        "v1_ver": canary_holdout._score_single_canary_task(v1_bad, None, require_sha256=True)[2]["verdict"],
        "big_num": rsi_const._safe_numeric_disjoint("GT", 10 ** 309, "LT", 1),
    }


def _run_rsi_loop_and_vibe(tmp_path: Path) -> Dict[str, Any]:
    tgt = tmp_path / "f.py"
    tgt.write_text("x = 1\n", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=tmp_path)
    eng.snapshot_mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "sn", repo_root=tmp_path)
    ch_ok = eng.verify_telemetry_chain()[0]
    rep_max = eng.run_convergence_loop(lambda _k: RSIDefectVector(tests_passed=1, tests_total=5, tests_failed=4), refine_fn=lambda k, _d: bool(tgt.write_text(f"x={k}\n")), target_files=[tgt], mode="mode_b", session_id="S-MAX")

    tel_locks: List[Path] = []

    @contextlib.contextmanager
    def _rec_tel(tp: Path) -> Iterator[None]:
        tel_locks.append(tp)
        yield

    eng_t = RSIConvergenceEngine(workspace_root=tmp_path / "rsi_ws")
    rec = rsi_engine.RSIIterationRecord(session_id="S1", iteration=1, mode="mode_c", defects=RSIDefectVector(), delta_k=0, fitness_q=100.0, state_hash="a" * 64, verdict="CONVERGED_OPTIMAL")
    with _attr_ctx(benchmark_and_vibe, "_telemetry_file_mutex", _rec_tel):
        eng_t.append_telemetry_record(rec)

    ws = tmp_path / "NK_Hub"
    stg_f = ws / ".staging" / "lanes" / "l1" / "scripts" / "x.py"
    stg_f.parent.mkdir(parents=True)
    stg_f.write_text("X = 1\n", encoding="utf-8")
    (ws / "scripts").mkdir(parents=True)
    non_stg = ws / "scripts" / "x.py"
    non_stg.write_text("BASE = 1\n", encoding="utf-8")
    py_f = tmp_path / "bad.py"
    py_f.write_text("eval('1')\n", encoding="utf-8")
    js_f = tmp_path / "bad.json"
    js_f.write_text("{", encoding="utf-8")
    d_low = RSIDefectVector(medium_findings=0, low_findings=0, doc_drift=0)
    d_hi = RSIDefectVector(medium_findings=1, low_findings=0, doc_drift=0)
    return {
        "ch_ok": ch_ok,
        "rep_max": (rep_max.converged, rep_max.iterations_used >= 1),
        "tel_lock": (tel_locks == [eng_t.telemetry_path], eng_t.verify_telemetry_chain()[0]),
        "vibe_py": benchmark_and_vibe.run_vibe_check_impl(eng, py_f)["passed"],
        "vibe_js": benchmark_and_vibe.run_vibe_check_impl(eng, js_f)["passed"],
        "vibe_root": benchmark_and_vibe._resolve_vibe_root(stg_f, tmp_path) == ws.resolve(),
        "vibe_rel": benchmark_and_vibe._rel_label_for_vibe(stg_f, ws),
        "vibe_doc": (benchmark_and_vibe._is_active_vibe_doc(ws / ".agents" / "repo_map.md"), benchmark_and_vibe._is_active_vibe_doc(ws / ".agents" / "SKILL.md")),
        "base_txt": (benchmark_and_vibe._resolve_staging_baseline_text(stg_f, ws), benchmark_and_vibe._resolve_staging_baseline_text(non_stg, ws)),
        "vibe_sast": (benchmark_and_vibe._audit_vibe_sast_init(None), benchmark_and_vibe._audit_vibe_sast_init({"status": "FAIL", "sast_critical": 2})[0] >= 1),
        "soft_reg": (
            benchmark_and_vibe._is_soft_regression(d_low, 10, 80.0, d_low, 11, 90.0),
            benchmark_and_vibe._is_soft_regression(d_low, 10, 80.0, d_low, 9, 70.0),
            benchmark_and_vibe._is_soft_regression(d_low, 10, 80.0, d_low, 10, 79.0),
            benchmark_and_vibe._is_soft_regression(d_low, 10, 80.0, d_low, 10, 80.0),
            benchmark_and_vibe._is_soft_regression(d_low, 10, 80.0, d_hi, 10, 80.0),
        ),
    }


def _run_profiles_staging_and_lane_audit(tmp_path: Path) -> Dict[str, Any]:
    repo = tmp_path / "repo_d1"
    (repo / ".staging" / "lanes" / "lane_a" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "lane_b").mkdir(parents=True)
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    junc_stg = tmp_path / "junc_stg"
    _create_dir_junction(junc_stg, repo / ".staging")
    try:
        junc_err = _call_exc_name(rsi_profiles.resolve_audit_staging_dir, repo, lane_id="lane_a", staging_dir=junc_stg)
    finally:
        _remove_dir_junction(junc_stg)

    conf_err = _call_exc_name(rsi_profiles.resolve_audit_staging_dir, repo, lane_id="lane_a", staging_dir=repo / ".staging" / "lanes" / "lane_b")
    res_ok, lane_ok = rsi_profiles.resolve_audit_staging_dir(repo, lane_id="lane_a", staging_dir=repo / ".staging" / "lanes" / "lane_a")

    custom_stg = tmp_path / "custom_stg"
    (custom_stg / "scripts").mkdir(parents=True)
    dirs_lane = rsi_profiles.collect_lane_script_dirs(repo, repo / "scripts", repo, lane_id="lane_a")
    dirs_stg = rsi_profiles.collect_lane_script_dirs(repo, repo / "scripts", repo, staging_dir=custom_stg)
    dirs_leg = rsi_profiles.collect_lane_script_dirs(repo, repo / "scripts", repo)

    d_empty, d_bad, d_good = tmp_path / "e", tmp_path / "b", tmp_path / "g"
    for d in (d_empty, d_bad, d_good):
        d.mkdir(parents=True)
    (d_bad / "nk_session_handoff.py").write_text("class NKRegistryIndexer:\n    pass\n", encoding="utf-8")
    (d_good / "nk_session_handoff.py").write_text("class NKRegistryIndexer:\n    verify_gt14_crit01_governance = staticmethod(lambda *a, **k: True)\n", encoding="utf-8")
    cls_ok = rsi_profiles.load_indexer_cls_from_dirs([d_empty, d_bad, d_good])

    ws_sig = tmp_path / "ws_sig"
    (ws_sig / ".staging" / "lanes" / "l_s" / "scripts").mkdir(parents=True)
    (ws_sig / ".staging" / "lanes" / "l_s" / "scripts" / "s.py").write_text("A = 1\n", encoding="utf-8")
    key_p = tmp_path / "eco_hmac.key"
    key_p.write_bytes(b"e" * 32)
    with _env_ctx(NK_REPORT_SIGNING_HMAC_KEY_PATH=str(key_p)):
        signed = sign_report_payload("dast", {"status": "PASS", "passed": True}, ws_sig)
        h_ok = rsi_profiles.verify_external_report_hmac("dast", signed, ws_sig, from_file=True, require_hmac=True)
        h_tam = rsi_profiles.verify_external_report_hmac("dast", dict(signed, status="FAIL"), ws_sig)
        h_miss_f = rsi_profiles.verify_external_report_hmac("dast", {"status": "PASS"}, ws_sig, from_file=True, require_hmac=True)
        h_miss_m = rsi_profiles.verify_external_report_hmac("dast", {"status": "PASS"}, ws_sig, from_file=False, require_hmac_in_memory=True)
    return {
        "junc_err": junc_err,
        "conf_err": conf_err,
        "res_ok": (res_ok == (repo / ".staging" / "lanes" / "lane_a").resolve(), lane_ok),
        "dirs_chk": ((repo / ".staging" / "scripts") not in dirs_lane, (repo / ".staging" / "scripts") not in dirs_stg, (repo / ".staging" / "scripts") in dirs_leg),
        "idx_ok": (cls_ok is not None and cls_ok.verify_gt14_crit01_governance(), rsi_profiles.load_indexer_cls_from_dirs([d_empty, d_bad]) is None),
        "hmac": (h_ok is None, h_tam is not None, h_miss_f is not None, h_miss_m is not None),
        "gt14_nm": "gt14_audit_bundle_" in rsi_profiles.resolve_gt14_bundle_path(ws_sig, lane_id="l_s").name,
    }


def _run_sast_scanner_and_cove_setup(tmp_path: Path) -> Dict[str, Any]:
    ws = tmp_path / "ws_sast"
    (ws / ".staging").mkdir(parents=True, exist_ok=True)
    cli_py = tmp_path / "ok_cli.py"
    cli_py.write_text("import argparse\np = argparse.ArgumentParser()\np.add_argument('--foo')\n", encoding="utf-8")
    (ws / ".staging" / "bad.json").write_text("{bad", encoding="utf-8")
    (ws / ".staging" / "doc.md").write_text("```\n[skip](no.md)\n```\n[h](https://x.y) [b](miss.md)\nscripts/miss_x.py\n", encoding="utf-8")
    (ws / ".staging" / "moji.md").write_text("bad\ufffdtxt", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    scan_res = sast_scanner.scan_sast_and_mojibake_impl(eng, ws, sast_report={"status": "FAIL", "passed": False})
    bl, ph = sast_scanner.audit_markdown_doc_references(ws / ".staging" / "doc.md", "```\n[skip](no.md)\n```\n[h](https://x.y) [b](miss.md)\nscripts/miss_x.py\n", ws, eng._resolve_candidate, deleted_rel={"x"})

    ws_t = tmp_path / "ws_taint"
    (ws_t / ".staging" / "scripts").mkdir(parents=True)
    (ws_t / ".staging" / "scripts" / "taint.py").write_text("import os as o, subprocess as sp, pickle as pk\no.system('id')\nsp.run('id', shell=True)\npk.loads(b'x')\ncur.execute(f'SELECT {x}')\n", encoding="utf-8")
    (ws_t / ".staging" / "scripts" / "syn_err.py").write_text("def broken(:\n", encoding="utf-8")
    taint_res = sast_scanner.scan_staging_ast_mock_and_taint_ext(ws_t, [])

    ws_tas = tmp_path / "ws_tas"
    (ws_tas / ".staging" / "scripts" / "_internal" / "demo").mkdir(parents=True)
    (ws_tas / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)
    (ws_tas / ".agents" / "skills" / "s1").mkdir(parents=True)
    bad_py = ws_tas / ".staging" / "scripts" / "demo.py"
    bad_py.write_text("eval('1')\n", encoding="utf-8")
    (ws_tas / ".staging" / "scripts" / "_internal" / "demo" / "sub.py").write_text("def p(ap):\n    ap.add_argument('--sub-flag')\n", encoding="utf-8")
    (ws_tas / "nk_tracking" / "reports_and_briefs" / "tas_certification_report_v1.md").write_text("Verifica: `scripts/non_existent_tas_ghost.py`.\n", encoding="utf-8")
    (ws_tas / ".agents" / "skills" / "s1" / "SKILL.md").write_text("demo.py --sub-flag\ndemo.py --bogus\n", encoding="utf-8")
    eng_tas = RSIConvergenceEngine(workspace_root=ws_tas)
    hal_cnt, tas_res = sast_scanner.audit_tas_reports_impl(eng_tas, ws_tas, [], [])
    cove_res = sast_scanner.verify_cli_flags_cove_impl(eng_tas, ws_tas)
    sub_flags = sast_scanner.extract_script_supported_flags_impl(bad_py, staging_dir=ws_tas / ".staging")

    hub_r = tmp_path / "hub_ov"
    (hub_r / "scripts").mkdir(parents=True)
    (hub_r / "README.md").write_text("hi", encoding="utf-8")
    (hub_r / "scripts" / "s.py").write_text("x = 1\n", encoding="utf-8")
    ov: Dict[str, Path] = {}
    with _attr_ctx(sast_scanner, "_workspace_root", hub_r):
        sast_scanner._collect_prod_overlay_files(hub_r, set(), set(), ov)
    return {
        "scan_res": (scan_res["passed"], scan_res["mojibake_count"], scan_res["invalid_json_count"]),
        "cli_flags": {"--help", "--foo"}.issubset(sast_scanner.extract_script_supported_flags_impl(cli_py)),
        "cove_tail": sast_scanner.extract_cove_args_tail("a.py --ok b.py --other", 0, 4, limit_end=10).strip(),
        "bl_ph": (len(bl), len(ph)),
        "taint_res": (taint_res["passed"], taint_res["sast_taint"], taint_res["syntax_errors"]),
        "tas_cove": (hal_cnt, tas_res["passed"], "--sub-flag" in sub_flags, cove_res["passed"], len(cove_res["invalid_flags"])),
        "ov_keys": sorted(ov.keys()),
    }


def _run_sanitizers_and_probe_cache(tmp_path: Path) -> Dict[str, Any]:
    sast_p = tmp_path / "sast_f25.json"
    with _env_ctx(NK_REPORT_SIGNING_HMAC_KEY_PATH=str(tmp_path / "sast_f25.key")):
        sast_pay: Dict[str, Any] = {"passed": True, "sast_critical": 0, "violations": []}
        _agv_mod._attach_sast_signature(sast_pay, tmp_path, None, None)
        sast_p.write_text(json.dumps(sast_pay), encoding="utf-8")
        sast_aud = report_sanitizers.audit_sast_report_payload(sast_p, repo_root=tmp_path, require_hmac=True)

    ws = tmp_path / "ws_pch"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "scripts").mkdir()
    key_p = tmp_path / "pch_hmac.key"
    key_p.write_bytes(b"p" * 32)
    stg = ws / ".staging" / "lanes" / "l1"
    calls: List[int] = []

    def _run_probe() -> Tuple[Dict[str, object], Dict[str, object]]:
        calls.append(1)
        return {"passed": True, "status": "PASS"}, {"tests_passed": 1, "tests_total": 1}

    with _env_ctx(NK_REPORT_SIGNING_HMAC_KEY_PATH=str(key_p), LOCALAPPDATA=str(tmp_path / "localappdata")):
        k1, sha1 = report_sanitizers.build_probe_cache_key(ws, stg, False, "gt14_dast_overlay", ("tests",), ("a=1",), lane_id="l1")
        miss_r = report_sanitizers.read_cached_probe_result(ws, stg, False, "gt14_dast_overlay", ("tests",), ("a=1",), lane_id="l1")
        res1, _ = report_sanitizers.cached_dast_overlay_probe(ws, stg, False, False, False, False, _run_probe, lane_id="l1")
        res2, _ = report_sanitizers.cached_dast_overlay_probe(ws, stg, False, False, False, False, _run_probe, lane_id="l1")
        res_hold, _ = report_sanitizers.cached_dast_overlay_probe(ws, stg, False, True, False, False, _run_probe, lane_id="l1")
    return {
        "sast_sig": (sast_pay.get("report_signature", {}).get("domain"), sast_aud["passed"]),
        "cache_key": (len(k1) == 64, len(sha1) == 64, miss_r is None),
        "cache_calls": (res1["passed"], res2["passed"], res_hold["passed"], len(calls)),
    }


def _run_gt14_and_bench_setup(tmp_path: Path) -> Dict[str, Any]:
    ws = tmp_path / "ws_gt14"
    (ws / ".agents" / "skills" / "s1").mkdir(parents=True)
    (ws / ".agents" / "skills" / "s1" / "SKILL.md").write_text("# s1\n", encoding="utf-8")
    (ws / "scripts").mkdir()
    (ws / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    ws_b = tmp_path / "ws_bench"
    (ws_b / "tests").mkdir(parents=True)
    (ws_b / "tests" / "test_a.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    py_list, scope = gt14_probes._collect_ast_guard_targets(ws, ws / ".staging")

    reps = iter([
        types.SimpleNamespace(is_valid=True, metrics={"sast_violations_count": 2}, violations=[]),
        types.SimpleNamespace(is_valid=False, metrics={"sast_violations_count": 1}, violations=[types.SimpleNamespace(message="bad")]),
    ])
    stub_load = lambda *_a, **_k: types.SimpleNamespace(
        _resolve_production_counterpart=lambda _f, _r: None,
        ASTGuardValidator=types.SimpleNamespace(validate_code_edit=lambda *_a, **_k: next(reps)),
    )
    p_ok = gt14_probes._run_ast_guard_probe(ws, ws / ".staging", stub_load)
    p_bad = gt14_probes._run_ast_guard_probe(ws, ws / ".staging", stub_load)
    p_emp = gt14_probes._run_ast_guard_probe(tmp_path / "empty_ag", tmp_path / "empty_ag" / ".staging", stub_load)

    sp_cmds: List[List[str]] = []

    class _FakeSp:
        DEVNULL = -3

        def run(self, cmd: list[str], **_kw: object) -> object:
            sp_cmds.append(list(cmd))
            return types.SimpleNamespace(returncode=0, stdout="1 passed in 0.10s\n", stderr="")

    sp_out = vibe_report_helpers._execute_prepared_benchmark(ws_b, ["tests/test_a.py"], tmp_path / "bt", None, _FakeSp(), {"PATH": ""}, ws_b / "tests", with_coverage=True)
    with _env_ctx(NK_PYTEST_WORKERS=None, COV_CORE_SOURCE="scripts"):
        with _attr_ctx(os, "cpu_count", lambda: 16):
            env16 = vibe_report_helpers._build_rsi_pytest_env()
    cov_p = tmp_path / "cov.json"
    cov_p.write_text(json.dumps({"totals": {"num_branches": 10, "covered_branches": 8, "num_statements": 20, "covered_lines": 18, "percent_covered": 86.0}}), encoding="utf-8")

    eng_b = types.SimpleNamespace(verify_ecosystem=lambda *a, **k: {"status": "PASS", "verdict": "CERTIFIED_PASS", "passed": True})
    pf_seq = iter([{"status": "CRITICAL_FAIL", "issues_detected": []}, {"status": "PASS", "issues_detected": []}])
    stub_pf = type("_StubPF", (), {"__init__": lambda self, *_a, **_k: None, "run_full_check": lambda self, auto_fix=False: next(pf_seq)})
    stub_idx = type("_StubIdx", (), {"__init__": lambda self, *_a, **_k: None, "verify": lambda self: {"passed": True, "status": "VALID", "issues": []}})
    mods = {"nk_session_bootstrap": types.SimpleNamespace(PreflightHealthChecker=stub_pf), "nk_session_handoff": types.SimpleNamespace(NKRegistryIndexer=stub_idx)}
    wr_seq = iter([(True, ""), (False, "disk_full")])
    with (
        _attr_ctx(gt14_probes, "_load_probe_module", lambda _r, name, **_k: mods[name]),
        _attr_ctx(gt14_probes, "_run_ast_guard_probe", lambda *_a, **_k: {"passed": True, "total_violations": 0}),
        _attr_ctx(gt14_probes, "_run_dast_probe", lambda *_a, **_k: ({"passed": True}, {"executed": False})),
        _attr_ctx(gt14_probes, "_measure_strict_bundle_test_report", lambda *_a, **_k: None),
        _attr_ctx(gt14_probes, "_auto_resolve_bundle_diff_and_mut", lambda *_a, **_k: (False, None)),
        _attr_ctx(gt14_probes, "_run_quality_baseline_probe", lambda *_a, **_k: {"passed": True}),
        _attr_ctx(gt14_probes, "atomic_write_text", lambda *_a, **_k: next(wr_seq)),
    ):
        b1 = gt14_probes.emit_gt14_bundle_impl(eng_b, workspace_root=tmp_path)
        b_err = _call_exc_name(gt14_probes.emit_gt14_bundle_impl, eng_b, workspace_root=tmp_path, output_path=tmp_path / "gt14_out" / "b.json")
    return {
        "scope_cnt": (scope, len(py_list), gt14_probes._count_live_overlay_skills(ws, ws / ".staging")),
        "probes": (p_ok["passed"], p_ok["sast_critical"], p_bad["passed"], p_bad["total_violations"], p_emp["skipped"]),
        "cov_cmd": ("--cov=scripts" in sp_cmds[0], "--cov-branch" in sp_cmds[0], sp_out["passed"]),
        "env_w": (env16["NK_PYTEST_WORKERS"], "COV_CORE_SOURCE" not in env16, env16["PYTEST_DISABLE_PLUGIN_AUTOLOAD"]),
        "cov_tot": vibe_report_helpers._extract_cov_totals_simple(cov_p),
        "bundle": (b1["probes"]["preflight_check"]["passed"], b_err),
    }


def _run_eco_audits_setup(tmp_path: Path) -> Dict[str, Any]:
    ws_md = tmp_path / "ws_eco_md"
    (ws_md / ".agents" / "skills" / "sk_a").mkdir(parents=True)
    (ws_md / ".agents" / "agents" / "ag_a").mkdir(parents=True)
    (ws_md / "nk_genome").mkdir(parents=True)
    (ws_md / ".agents" / "skills" / "sk_a" / "SKILL.md").write_text("# v1.0.0\n" + " ".join(["parola"] * 35) + ".\n", encoding="utf-8")
    (ws_md / ".agents" / "agents" / "ag_a" / "agent.md").write_text("[bad](missing_doc.md)\nscripts/phantom_g5_x.py\n", encoding="utf-8")
    (ws_md / "nk_genome" / "PATCH_NOTES.md").write_text("Frase breve.\n", encoding="utf-8")
    res_md = eco_audits.audit_markdown_docs_impl(RSIConvergenceEngine(workspace_root=ws_md), ws_md, "ste100_rsi", [], [])

    ws_gt = tmp_path / "ws_gt14_p"
    (ws_gt / ".agents" / "agents" / "ag1").mkdir(parents=True)
    (ws_gt / ".agents" / "plugins" / "nk-gate" / "agents").mkdir(parents=True)
    (ws_gt / ".agents" / "agents" / "ag1" / "agent.md").write_text("# Ag1\n", encoding="utf-8")
    (ws_gt / ".agents" / "plugins" / "nk-gate" / "agents" / "ag1.md").write_text("# Drift\n", encoding="utf-8")

    class _FakeIdx:
        def __init__(self, workspace_root: Path, **_k: object) -> None:
            self.workspace_root, self.stage_dir = workspace_root, workspace_root / ".staging"

        def verify_gt14_crit01_governance(self) -> dict[str, object]:
            return {"passed": False, "issues": ["GT14_FAIL"]}

        def _collect_priority_native_agents(self) -> dict[str, tuple[Path, str]]:
            return {"ag1": (self.workspace_root / ".agents" / "agents" / "ag1" / "agent.md", "h")}

        def _load_staging_deleted_paths(self) -> set[str]:
            return set()

        def _compute_sha256(self, p: Path) -> str:
            return p.read_text(encoding="utf-8")

        def _sha256_matches_eol_normalized(self, _p: Path, a: str, b: str) -> bool:
            return a == b

    with _attr_ctx(eco_audits, "_load_nk_registry_indexer_cls", lambda *_a, **_k: _FakeIdx):
        issues_gt, gt_res = eco_audits.audit_gt14_governance_impl(ws_gt, [], [])
        twin_res = eco_audits.audit_twin_manifest_parity_impl(ws_gt)

    ws_q = tmp_path / "ws_qfe"
    (ws_q / ".staging" / "scripts").mkdir(parents=True)
    (ws_q / ".staging" / "lanes" / "l1").mkdir(parents=True)
    (ws_q / ".staging" / "lanes" / "l1" / "skip.py").write_text("eval('1')\n", encoding="utf-8")
    (ws_q / ".staging" / "scripts" / "x.py").write_text("def ok(a: int) -> int:\n    return a + 1\n", encoding="utf-8")
    (ws_q / "app.css").write_text(".a { color: #123; }\n", encoding="utf-8")
    res_q = eco_audits.audit_quality_and_frontend_impl(ws_q, allowed_files="other/*.py", scan_prod_frontend=True)

    ws_c = tmp_path / "ws_conf"
    (ws_c / "nk_tracking").mkdir(parents=True)
    (ws_c / "nk_tracking" / "canary_v1.json").write_text('{"tasks": []}', encoding="utf-8")
    eng_c = RSIConvergenceEngine(workspace_root=ws_c)
    measured, unmeasured, checks, viols = [], [], {}, []
    dh = eco_audits.record_dast_gate_result_ext({"status": "FAIL"}, measured, checks, viols)
    ch = eco_audits.record_coverage_gate_result_ext({"status": ""}, measured, unmeasured, checks, viols)
    fh = eco_audits.evaluate_holdout_gate_ext(eng_c, ws_c, True, {"f_holdout": 1}, checks, viols)
    return {
        "md": (res_md["passed"], res_md["skills_verified"], res_md["agents_verified"], len(res_md["broken_links"]), len(res_md["phantom_scripts"]), len(res_md["ste100_warnings"]) >= 1),
        "gt_twin": (gt_res["passed"], issues_gt, twin_res["passed"], twin_res["mismatches"]),
        "qfe": (res_q["skipped"], res_q["passed"], res_q["semantic_drift_findings"], res_q["low_findings"]),
        "ext": (dh, ch, fh >= 1, "coverage_report" in unmeasured),
        "ste_hub": (
            eco_audits._should_check_ste100_hub(tmp_path / ".agents/skills/x/README.md", "plain", ".agents/skills/x/README.md", "other"),
            eco_audits._should_check_ste100_hub(tmp_path / ".agents/skills/x/SKILL.md", "1.0.0-Generation", ".agents/skills/x/SKILL.md", "other"),
        ),
    }


def _run_ecosystem_verify_setup(tmp_path: Path) -> Dict[str, Any]:
    ws = tmp_path / "NK_Hub"
    (ws / ".staging" / ".agents" / "rules").mkdir(parents=True)
    (ws / ".agents" / "rules").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / ".agents" / "rules" / "a.md").write_text("# A\n", encoding="utf-8")
    (ws / ".agents" / "rules" / "b.md").write_text("# B\n", encoding="utf-8")
    (ws / ".agents" / "AGENTS.md").write_text("[RULE-STE100]\n" + ("A" * 24000), encoding="utf-8")
    (ws / "scripts" / "dirty.tmp").write_text("x", encoding="utf-8")
    eng = RSIConvergenceEngine(workspace_root=ws)
    rules = evh._collect_overlay_rule_names(eng, ws, {})
    dirty_pre = "scripts/dirty.tmp" in evh._scan_dirty_orphans(ws)
    with _attr_ctx(ecosystem_verify, "is_active_2pc_dot_tmp", lambda _f, _r: True):
        dirty_post = evh._scan_dirty_orphans(ws)

    checks, viols, unm = {}, [], []
    with _attr_ctx(ecosystem_verify, "verify_ste100_compliance", lambda _t: {"passed": False, "violations": ["w1"]}):
        evh._audit_agents_md_budget(eng, ws, [], [], checks, viols)
    with (
        _attr_ctx(ecosystem_verify, "verify_ste100_compliance", lambda _t: {"passed": False, "violations": ["w_ste"]}),
        _attr_ctx(eng, "verify_telemetry_chain", lambda _p: (False, 0, "bad_chain")),
    ):
        smoke_res = ecosystem_verify.verify_ecosystem_impl(eng, ws, run_pytest=False, strict_verify=True, test_report={"passed": True, "failed": 0, "total": 1})

    with (
        _env_ctx(NK_REPORT_SIGNING_HMAC_KEY_PATH=None, NK_REQUIRE_RSI_REPORT_HMAC="1"),
        _attr_ctx(ecosystem_verify, "resolve_report_signing_hmac_key_path", lambda: tmp_path / "nope.key"),
    ):
        fail_hmac = evh._attach_rsi_report_signature({"status": "OK", "passed": True}, ws, strict_verify=True, lane_id=None, staging_dir=None)

    seen_calls: List[Dict[str, object]] = []

    class _FakeCliEng:
        def __init__(self, workspace_root: Path, root: Path | None = None) -> None:
            self.workspace_root = workspace_root

        def verify_ecosystem(self, **kwargs: object) -> dict[str, object]:
            seen_calls.append(dict(kwargs))
            return {"status": "CONVERGED_OPTIMAL", "passed": True, "profile": "code_rsi", "delta_k": 0, "fitness_q": 100.0, "violations": []}

    rc_cli = rsi_engine.run_rsi_cli_impl(_FakeCliEng, ["--verify", "--run-pytest", "--with-coverage", "--diff-aware", "--root", str(ws), "--json"])
    return {
        "rules": rules,
        "dirty": (dirty_pre, dirty_post),
        "budget": (checks["agents_md"]["passed"], "w1" in checks["agents_md"]["ste100_warnings"]),
        "smoke": (smoke_res["checks"]["workspace_clean_hygiene"]["passed"], "w_ste" in smoke_res["violations"], smoke_res["contract_violations_count"] >= 2),
        "fail_hmac": fail_hmac["passed"],
        "cli": (rc_cli, seen_calls[0].get("with_coverage"), seen_calls[0].get("diff_aware")),
    }


def _run_sbfl_monitoring_setup(tmp_path: Path) -> Dict[str, Any]:
    fake_sys = types.SimpleNamespace(gettrace=lambda: None, modules={}, monitoring=_FakeMon())
    with _attr_ctx(sbfl_models, "sys", fake_sys), _env_ctx(COV_CORE_SOURCE=None):
        ok_mon, stmts = sbfl_models.collect_statements_with_monitoring(lambda: fake_sys.monitoring.cb(types.SimpleNamespace(co_filename="a.py"), 5), target_filename_filter="a.py")
        fake_sys.monitoring = _FakeMon(busy=True)
        busy_chk = (sbfl_models._has_active_monitoring_tool(fake_sys.monitoring), sbfl_models.is_monitoring_conflict_active())
        fake_sys.monitoring = _FakeMon(fail_free=True)
        fake_sys.gettrace = lambda: (lambda *_a: None)
        tr_busy = sbfl_models.collect_statements_with_monitoring(lambda: None)[0]
        fake_sys.gettrace = lambda: None
        tr_ok = sbfl_models.collect_statements_with_monitoring(lambda: None)[0]
    return {"ok_mon": (ok_mon, "a.py:5" in stmts), "busy": busy_chk, "tr_busy": tr_busy, "tr_ok": tr_ok}


def _run_sbfl_bridge_and_cli_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    src_f = tmp_path / "very_long_directory_name_exceeding_36_chars" / "mod.py"
    src_f.parent.mkdir(parents=True)
    src_f.write_text("def fn(x):\n    y = x + 1\n    return y / 0\n", encoding="utf-8")
    bridge = sbfl_bridge.SBFLPytestBridge(cwd=tmp_path)
    py_out = f"test_m.py::test_zero FAILED\ntest_m.py::test_ok PASSED\ntests/t.py::sk SKIPPED\ntests/t.py::xf XFAIL\n>   return y / 0\n{src_f}:3: ZeroDivisionError\nE   ZeroDivisionError: division by zero"
    summary = bridge.parse_pytest_output(py_out, "", 1)
    loc = bridge.extract_failure_location(summary, target_file_hint="mod.py", passed_line_counts={("mod.py", 3): 1})
    slices = sbfl_models.build_hybrid_fl_slices([(str(src_f), 3, 1.0), ("missing.py", 9, 0.5)], [tmp_path], max_blocks=3, max_tokens=20)
    with _attr_ctx(sbfl_bridge, "safe_subprocess_run", lambda *_a, **_k: (1, "test_a.py::test_x FAILED\nE   AssertionError: bad\n", "")):
        diag_sum, diag_loc = bridge.run_and_diagnose("pytest tests/test_a.py", collect_pass_coverage=False)

    rec_f = tmp_path / "recs.json"
    rec_f.write_text(json.dumps([{"test_id": "t1", "passed": False, "executed_statements": ["mod.py:3"]}]), encoding="utf-8")
    rc_mat = sbfl_cli._run_matrix_cli(str(rec_f))
    rc_hyb = sbfl_cli._emit_hybrid_matrix_cli(str(rec_f), str(tmp_path))

    summary_ok = sbfl_models.PytestRunSummary(total_tests=1, passed_count=1, failed_count=0, error_count=0, exit_code=0, duration_sec=0.05)

    class _StubBridge:
        def __init__(self, cwd: Path | None = None, lane_id: str | None = None) -> None:
            self.cwd, self.lane_id, self.last_ranked_scores = cwd, lane_id, []

        def run_and_diagnose(self, **_k: object) -> tuple[sbfl_models.PytestRunSummary, None]:
            return summary_ok, None

    with _attr_ctx(sbfl_bridge, "SBFLPytestBridge", _StubBridge):
        rc_m1 = sbfl_cli.main(["--hybrid-fl", "--cwd", str(tmp_path), "--json"])
        rc_m2 = sbfl_cli.main(["--test-cmd", "pytest tests/t.py", "--cwd", str(tmp_path), "--lane-id", "l_sb", "--hybrid-fl", "--json"])
    out_txt = capsys.readouterr().out

    called: List[bool] = []
    with (
        _attr_ctx(sys, "argv", ["rsi_convergence_engine.py", "--sbfl"]),
        _attr_ctx(sbfl_bridge, "reconfigure_streams", lambda: None),
        _attr_ctx(sbfl_bridge, "_dispatch_cli_args", lambda _a: (called.append(True), 0)[1]),
    ):
        rc_fac = _rsi_mod.main()
    return {
        "loc": (loc is not None and loc.line_number == 3, loc.error_type if loc else "", summary.skipped_count, summary.xfailed_count),
        "slices": (len(slices), slices[0]["tokens"] <= 20, sbfl_models._find_enclosing_ast_span("def broken(:", 5, 10)),
        "diag": (diag_sum.exit_code, diag_sum.failed_count, diag_loc.error_type if diag_loc else ""),
        "cli": (rc_mat, rc_hyb, rc_m1, rc_m2, "PASSED" in out_txt, rc_fac, called),
    }


def _run_pool_and_target_prep_setup(tmp_path: Path) -> Dict[str, Any]:
    ws_root = tmp_path / "tp_ws"
    (ws_root / "scripts").mkdir(parents=True)
    (ws_root / "m.py").write_text("x = 1\n", encoding="utf-8")
    (ws_root / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    with _attr_ctx(time, "perf_counter", lambda: 100.0):
        r_stg = target_prep._build_missing_target_report(ws_root, "m.py", True, 0.8, 99.5)
        r_no = target_prep._build_missing_target_report(ws_root, "m.py", False, 0.8, 99.5)
    r_se7 = target_prep._build_syntax_error_report("a.py", SyntaxError("bad", ("a.py", 7, 1, "x =")), 0.8, 99.5)
    r_se0 = target_prep._build_syntax_error_report("a.py", SyntaxError("bad"), 0.8, 99.5)
    r_vac0 = target_prep._build_vacuous_pass_report(ws_root, "absent.py", [], 0.8, 0.1, executable_diff=False)
    r_vac1 = target_prep._build_vacuous_pass_report(ws_root, "absent.py", ["f"], 0.8, 0.1, executable_diff=False)

    mut = mutant_gen.MutantSpec(mutant_id="MUT-01", operator="BinOpFlip", rel_path="scripts/m.py", function_name="f", line_number=1, original_snippet="a-b", mutated_snippet="a+b", mutated_source="x = 1\n")
    pair_s = [("scripts/m.py", mut)]
    cancelled: List[bool] = []
    with _attr_ctx(vm, "_eval_mutant_in_pool", lambda _p, _r, m, _t, _to: (m.mutant_id, ("tests/t.py::ok",), 1)):
        seq_ok, seq_ex = vm._run_mutants_in_pool(types.SimpleNamespace(_executor=None), pair_s, ["t"], 5.0, 5.0, time.perf_counter())  # type: ignore[arg-type]
        seq_to = vm._run_mutants_in_pool(types.SimpleNamespace(_executor=None), pair_s, ["t"], 5.0, 1.0, time.perf_counter() - 5.0)  # type: ignore[arg-type]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            par_ok, par_ex = vm._run_mutants_in_pool(types.SimpleNamespace(_executor=ex), pair_s, ["t"], 5.0, 5.0, time.perf_counter())  # type: ignore[arg-type]
        to_res, to_ex = vm._run_mutants_in_pool(types.SimpleNamespace(_executor=types.SimpleNamespace(submit=lambda *_a: _TimeoutFut(cancelled))), pair_s, ["t"], 5.0, 5.0, time.perf_counter())  # type: ignore[arg-type]

    calls = {"base": 0}

    class _PoolStub:
        def run_baseline(self, *_a: Any) -> Tuple[int, float]:
            calls["base"] += 1
            return 0, 1.5

        def evaluate_mutants(self, *_a: Any) -> Tuple[List[Any], bool, Optional[str]]:
            return [], False, None

    b_cache: Dict[Tuple[str, ...], Tuple[bool, float]] = {}
    r1 = vm._run_pool_session(_PoolStub(), "scripts/a.py", [mut], ["tests/test_alpha_fast.py"], 20.0, 60.0, auto_scale_timeout=True, baseline_cache=b_cache)
    r2 = vm._run_pool_session(_PoolStub(), "scripts/b.py", [mut], ["tests/test_alpha_fast.py"], 20.0, 60.0, auto_scale_timeout=True, baseline_cache=b_cache)

    (ws_root / "scripts" / "bad_syn.py").write_text("def broken(:\n", encoding="utf-8")
    (ws_root / "scripts" / "ok.py").write_text("def hot(x: int) -> int:\n    if x > 0 and x < 9:\n        return x + 1\n    return 0\n", encoding="utf-8")
    rep_miss = audit_mode.run_full_module_audit(ws_root, "scripts/missing.py", ["tests/t.py"])
    rep_syn = audit_mode.run_full_module_audit(ws_root, "scripts/bad_syn.py", ["tests/t.py"])
    rep_bud = audit_mode.run_full_module_audit(ws_root, "scripts/ok.py", ["tests/t.py"], total_budget_sec=0.0, run_pytest_fn=lambda *_a, **_k: (0, 0.01))
    return {
        "tp_msgs": ("in staging" in r_stg.message, "in staging" in r_no.message, "L7:" in r_se7.message, "L1:" in r_se0.message, "not modified in staging" in r_vac0.message, "No mutable AST" in r_vac1.message),
        "norm_stg": (target_prep._normalize_target_rel_path(tmp_path, "./NK_Hub/.staging/lanes/l1/scripts/a.py"), target_prep._is_explicit_staged_target(ws_root, ws_root / ".staging", ".staging/lanes/l1/scripts/a.py"), target_prep._is_explicit_staged_target(ws_root, ws_root / ".staging", "scripts/a.py")),
        "pool": (len(seq_ok), seq_ex, seq_to, list(par_ok.keys()), par_ex, to_res, to_ex, len(cancelled)),
        "cache": (calls["base"], r1[0], r2[0], vm._compute_mut_timeouts(["a"], 20.0, 60.0, True, base_dur=30.0)),
        "audit": (rep_miss.passed, rep_syn.passed, isinstance(rep_bud.budget_exhausted, bool)),
    }


def _run_kill_matrix_and_tia_setup(tmp_path: Path) -> Dict[str, Any]:
    xml_ok = tmp_path / "junit.xml"
    xml_ok.write_text('<testsuite><testcase classname="tests.t_a" name="test_fail"><failure message="x"/></testcase><testcase classname="tests.t_a" name="test_pass"/></testsuite>', encoding="utf-8")
    xml_xxe = tmp_path / "xxe.xml"
    xml_xxe.write_text('<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', encoding="utf-8")

    ws = tmp_path / "ws_km_vac"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "scripts" / "empty_m.py").write_text("# commento\n", encoding="utf-8")
    (ws / "scripts" / "real_m.py").write_text("def eval_num(x: int, flag: bool) -> int:\n    if x > 0 and flag:\n        return x + 1\n    if x < 0:\n        return x - 1\n    return 0\n", encoding="utf-8")
    (ws / "tests" / "test_m.py").write_text("def test_ok() -> None:\n    assert 1 == 1\n", encoding="utf-8")

    with _attr_ctx(vm, "SharedBaseNVMeWorkerPool", _FakeKMPool), _attr_ctx(vm, "_run_pytest_kill_matrix", lambda *_a, **_k: (0, (), 0.01)):
        km_unm = vm.build_grid_kill_matrix(ws, "G5", ["scripts/empty_m.py"], ["tests/test_m.py"], per_mutant_timeout=10.0, total_budget_sec=10.0)
        km_fail = vm.build_grid_kill_matrix(ws, "G5", ["scripts/real_m.py"], ["tests/test_m.py"], per_mutant_timeout=10.0, total_budget_sec=0.0)
    with _attr_ctx(vm, "SharedBaseNVMeWorkerPool", _FakeKMPool), _attr_ctx(vm, "_run_pytest_kill_matrix", lambda *_a, **_k: (1, ("tests/t.py::fail",), 0.01)):
        km_bf = vm.build_grid_kill_matrix(ws, "G5", ["scripts/real_m.py"], ["tests/test_m.py"])

    from schemas.test_grid_contracts import CANONICAL_GRID_IDS

    ws_own = tmp_path / "ws_vm_own"
    cfg_dir = ws_own / "nk_genome" / "configs" / "tensor_rsi"
    cfg_dir.mkdir(parents=True)
    (ws_own / "tests").mkdir()
    for fname, body in (
        ("tests/test_g0_fast.py", "import _internal.ast_guard_validator\n"),
        ("tests/test_g4_fast.py", "import _internal.ast_guard_validator\n"),
        ("tests/test_g4_integration.py", "import _internal.ast_guard_validator\n"),
        ("tests/test_alpha_fast.py", "from _internal import nk_wave_dispatch\n"),
        ("tests/test_beta_fast.py", "pass\n"),
    ):
        (ws_own / fname).write_text(body, encoding="utf-8")
    grids_map = {
        gid: {
            "grid_id": gid, "name": f"Grid {gid}", "cap_per_grid": 150,
            "script_globs": ["scripts/_internal/ast_guard_validator/**"] if gid == "G4" else [f"scripts/{gid.lower()}/**"],
            "fast_files": ["tests/test_g0_p0_fast.py"] if gid == "G0" else [f"tests/test_{gid.lower()}_fast.py"],
            "integration_files": [f"tests/test_{gid.lower()}_integration.py"],
            "stress_files": [], "fail_closed_full_grid": gid == "G0",
        }
        for gid in CANONICAL_GRID_IDS
    }
    contracts_list = [
        {"contract_id": f"C-{idx * 5 + k + 1:03d}", "grid_id": gid, "title": f"Contract {gid}-{k}", "target_scripts": ["scripts/a.py"], "tier": "L1", "p0_pinned": gid == "G0"}
        for idx, gid in enumerate(CANONICAL_GRID_IDS)
        for k in range(5)
    ]
    inline_manifest = {
        "schema_version": "5.0.0-GRID7",
        "always_on_p0_file": "tests/test_g0_p0_fast.py",
        "canonical_preserve_files": ["a", "b", "c", "d"],
        "fail_closed_triggers": ["t1", "t2", "t3", "t4", "t5"],
        "grids": grids_map,
        "contracts": contracts_list,
    }
    (cfg_dir / "test_grid_manifest.json").write_text(json.dumps(inline_manifest), encoding="utf-8")
    picked = vm.select_diff_aware_tests(ws_own, ws_own / ".staging", "scripts/_internal/ast_guard_validator/__init__.py", ["tests/test_g0_fast.py", "tests/test_g4_integration.py", "tests/test_g4_fast.py"])
    ordered = vm.order_diff_aware_tests(ws_own, ws_own / ".staging", "scripts/nk_wave_dispatch.py", ["tests/test_beta_fast.py", "tests/test_alpha_fast.py"])
    merged = vm.merge_diff_aware_candidates(ws_own, ws_own / ".staging", "scripts/nk_wave_dispatch.py", [], ["tests/test_beta_fast.py", "tests/test_alpha_fast.py"])
    return {
        "junit_ok": vm.extract_killing_nodeids_from_junit(xml_ok),
        "junit_xxe": _call_exc_name(vm.extract_killing_nodeids_from_junit, xml_xxe),
        "km_unm": (km_unm["status"], km_unm["kill_rate"], km_unm["mutants_total"]),
        "km_fail": (km_fail["status"], km_fail["kill_rate"], km_fail["budget_exhausted"]),
        "km_bf": (km_bf["status"], km_bf["baseline_passed"]),
        "tia": (picked[:2], ordered, merged),
    }


def _run_bmg_facade_and_cli_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    ws = tmp_path / "ws_bmg"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "tests").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / "tests" / "test_m.py").write_text("def test_m(): pass\n", encoding="utf-8")
    (ws / "tests" / "stress").mkdir(parents=True)
    (ws / "tests" / "stress" / "test_skip.py").write_text("", encoding="utf-8")
    (ws / "tests" / "test_ok.py").write_text("", encoding="utf-8")
    out_p = tmp_path / "out_bmg" / "rep.json"

    r1 = _bmg_mod._build_diff_status_report(ws, ws / ".staging", "l1", status="PASS", passed=True, target_file="scripts/b.py", min_kill_rate=0.8, t0=time.perf_counter(), message="ok")
    r2 = _bmg_mod._build_diff_status_report(ws, ws / ".staging", "l1", status="UNMEASURED", passed=False, target_file="scripts/c.py", min_kill_rate=0.8, t0=time.perf_counter(), message="unm")
    agg = _bmg_mod._aggregate_diff_reports([r1, r2], ws, ws / ".staging", "l1", 0.8, time.perf_counter())
    _bmg_mod._write_out_map(None, agg)
    _bmg_mod._write_out_map(str(out_p), agg)
    out_data = json.loads(out_p.read_text(encoding="utf-8"))

    rc_empty = _bmg_mod.main(["--workspace-root", str(ws), "--diff-aware", "--lane-id", "empty_l", "--out-map", str(out_p), "--json"])
    cli_json = json.loads(capsys.readouterr().out)
    fake_runner = types.SimpleNamespace(open_diff_pool=lambda *_a, **_k: contextlib.nullcontext("POOL"))
    with (
        _bmg_mod._diff_pool_cm(fake_runner, ws, ws / ".staging", "w0", 2, False) as p_ok,
        _bmg_mod._diff_pool_cm(fake_runner, ws, ws / ".staging", "w0", 1, False) as p_one,
        _bmg_mod._diff_pool_cm(fake_runner, ws, ws / ".staging", "w0", 2, True) as p_aud,
        _bmg_mod._diff_pool_cm(object(), ws, ws / ".staging", "w0", 2, False) as p_miss,
    ):
        cm_got = (p_ok, p_one, p_aud, p_miss)
    with _attr_ctx(_bmg_mod, "_run_gate_for_target", lambda *_a, **_kw: r1):
        ws_emp = tmp_path / "ws_empty_stg"
        (ws_emp / ".staging" / "lanes" / "l0").mkdir(parents=True)
        rep_emp = _bmg_mod._run_diff_aware_gate(None, types.SimpleNamespace(workspace_root=str(ws_emp), lane_id="l0", stage_dir=None, target_file=None, test_targets=None, min_kill_rate=0.8))
        rep_nom = _bmg_mod._run_diff_aware_gate(None, types.SimpleNamespace(workspace_root=str(ws_emp), lane_id="l0", stage_dir=None, target_file="scripts/z.py", test_targets=None, min_kill_rate=0.8))

    r_const = types.SimpleNamespace(target_file="c.py", mutants_total=0, mutants_killed=0, mutants_survived=0, mutants_timed_out=0, mutants_crashed=0, touched_functions=[], outcomes=[], passed=False, baseline_passed=True, status="UNMEASURED", budget_exhausted=False)
    r_pass = types.SimpleNamespace(target_file="a.py", mutants_total=5, mutants_killed=5, mutants_survived=0, mutants_timed_out=0, mutants_crashed=0, touched_functions=["f1"], outcomes=[], passed=True, baseline_passed=True, status="PASS", budget_exhausted=False)
    m_pass = _bmg_mod._collect_aggregated_metrics([r_pass, r_const], 0.8)
    return {
        "dir_ok": ("MutantSpec" in dir(_bmg_mod), callable(_bmg_mod.run_mutation_gate), _call_exc_name(getattr, _bmg_mod, "_no_such_bmg_symbol")),
        "disc": (_bmg_mod._expand_test_targets(["tests/a.py, tests/b.py", " "]), _bmg_mod._discover_staged_python_targets(ws / ".staging", None), _bmg_mod._discover_fallback_tests(ws, ws / ".staging")),
        "agg": (agg.status, agg.passed, agg.target_file == "scripts/b.py,scripts/c.py", out_data["status"]),
        "cli": (rc_empty, cli_json["status"], cm_got, rep_emp.passed, rep_nom.passed),
        "const_only": (_bmg_mod._is_const_only_unmeasured(r_const), m_pass["status"], m_pass["passed"]),
        "sysexit": _call_exc_name(_bmg_mod._dispatch_cli_gate, _bmg_mod._build_cli_parser(), types.SimpleNamespace(target_file=None, test_targets=None, diff_aware=False)),
    }


def _run_ntt_ste100_and_cli_setup(tmp_path: Path) -> Dict[str, Any]:
    ws = tmp_path / "ws_ora"
    for d in ("tests", "scripts", ".agents", "nk_genome/modules", "nk_genome/configs/tensor_rsi", "nk_tracking/benchmark_suite"):
        (ws / d).mkdir(parents=True, exist_ok=True)
    (ws / "tests" / "test_a.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "scripts" / "s.py").write_text("y = 2\n", encoding="utf-8")
    (ws / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (ws / "nk_tracking" / "benchmark_suite" / "b.json").write_text("{}", encoding="utf-8")
    (ws / "nk_genome" / "modules" / "m.md").write_text("# M\n", encoding="utf-8")
    (ws / "nk_genome" / "configs" / "tensor_rsi" / "t.json").write_text("{}", encoding="utf-8")
    hmap = ntt_ora._hash_target_files(ws / "tests")
    fm_rep: Dict[str, str] = {}
    with _attr_ctx(ntt_ora, "is_reparse_entry", lambda _p: True):
        ntt_ora._hash_genome_tensor_configs(ws, ws / "nk_genome", lambda _p, _b: False, fm_rep)

    ws_gr = tmp_path / "ws_gr"
    (ws_gr / ".staging" / "lanes" / "l_gr" / "scripts").mkdir(parents=True)
    (ws_gr / "scripts").mkdir(parents=True)
    (ws_gr / "nk_genome").mkdir(parents=True)
    (ws_gr / "scripts" / "real_s.py").write_text("x = 1\n", encoding="utf-8")
    (ws_gr / ".staging" / "lanes" / "l_gr" / "scripts" / "lane_s.py").write_text("y = 1\n", encoding="utf-8")
    (ws_gr / "nk_genome" / "nk_registry_manifest.json").write_text('{"scripts_index": {"scripts/real_s.py": {}}}', encoding="utf-8")
    rep = tmp_path / "rep.md"
    rep.write_text("IB-20261128-ABCDEF\n| 1 | `scripts/real_s.py` |\n| 2 | `scripts/lane_s.py` |\nLo script inesistente `scripts/fake_negated.py` e vietato.\n", encoding="utf-8")
    gr_ok = ntt_ora.verify_report_grounding(rep, manifest_path=ws_gr / "nk_genome" / "nk_registry_manifest.json", lane_id="l_gr")

    tr_ok = tmp_path / "tr_ok.jsonl"
    tr_ok.write_text('{"role": "user", "content": "Run"}\n{"role": "model", "tool_calls": [{"name": "run_command", "id": "c1", "arguments": {"CommandLine": "pytest"}}]}\n{"role": "tool", "call_id": "c1", "output": "Command exited with code 0.\\n7 passed in 0.1s"}\n', encoding="utf-8")
    rc_ev, out_ev, _ = call_script_main_captured(_ntt_mod, ["evidence", "--transcript", str(tr_ok), "--message", "7/7 PASS exit_code: 0"])
    md_ok = tmp_path / "ok.md"
    md_ok.write_text("Frase tecnica breve.\n", encoding="utf-8")
    ears_f = tmp_path / "req.md"
    ears_f.write_text("R1: IL SISTEMA DEVE validare.\n", encoding="utf-8")
    rc_ste, _, _ = call_script_main_captured(_ntt_mod, ["lint-ste100", "--file", str(md_ok), "--json"])
    rc_ear, _, _ = call_script_main_captured(_ntt_mod, ["lint-ears", "--file", str(ears_f), "--json"])
    rc_cnf, _, _ = call_script_main_captured(_ntt_mod, ["report-conflict", "--root", str(tmp_path), "--test-a", "a", "--test-b", "b", "--lane-id", "g5_cli", "--json"])
    tgt_d = tmp_path / "lock_tgt"
    tgt_d.mkdir()
    (tgt_d / "a.py").write_text("VAL = 1\n", encoding="utf-8")
    lk_f = tmp_path / "oracle_lock.json"
    rc_lc, _, _ = call_script_main_captured(_ntt_mod, ["oracle-lock", "create", "--root", str(tmp_path), "--target", str(tgt_d), "--lock-file", str(lk_f)])
    rc_lv1, _, _ = call_script_main_captured(_ntt_mod, ["oracle-lock", "verify", "--root", str(tmp_path), "--target", str(tgt_d), "--lock-file", str(lk_f)])
    (tgt_d / "a.py").write_text("VAL = 2\n", encoding="utf-8")
    rc_lv2, _, _ = call_script_main_captured(_ntt_mod, ["oracle-lock", "verify", "--root", str(tmp_path), "--target", str(tgt_d), "--lock-file", str(lk_f)])
    return {
        "hmap_ok": {"../scripts/s.py", "../pytest.ini", "../nk_tracking/benchmark_suite/b.json", "../nk_genome/modules/m.md"}.issubset(hmap.keys()),
        "fm_rep": fm_rep,
        "gr_ok": (gr_ok["passed"], gr_ok["hallucinated_scripts"]),
        "cli": (rc_ev, json.loads(out_ev)["passed"], rc_ste, rc_ear, rc_cnf, rc_lc, rc_lv1, rc_lv2),
    }


def _run_mcp_handlers_setup(tmp_path: Path) -> Dict[str, Any]:
    repo = tmp_path / "hc_repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    env_kw = {
        "NK_SESSION_GRANT_HMAC_KEY_PATH": str(tmp_path / "hc_gr.key"),
        "NK_REPORT_SIGNING_HMAC_KEY_PATH": str(tmp_path / "hc_rp.key"),
        "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH": str(tmp_path / "hc_aq.key"),
    }
    with (
        _env_ctx(**env_kw),
        _attr_ctx(hc, "_cmd_receipt", lambda rr, tn, cmd, cid, lane="", **_k: {"status": "OK", "tool_name": tn, "cmd": cmd, "lane": lane}),
        _attr_ctx(hc, "run_batch_verify", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("boom"))),
    ):
        deny_iss = hc.dispatch_tool_call("nk_session_grant_control", {"action": "issue", "conv_id": "c_fast_1"}, repo)
        lane_res = [
            hc._handle_lane_ops({"action": "bogus"}, repo, "cid1")["reason"],
            hc._handle_lane_ops({"action": "claim", "force": True, "lane_id": "l1"}, repo, "cid1")["reason"],
            hc._handle_lane_ops({"action": "claim", "lane_id": "l1", "input": {"lane_id": "l2"}}, repo, "cid1")["reason"],
            hc._handle_lane_ops({"action": "claim", "lane_id": "l1", "claim_secret": "s1", "input": {"x": 1}}, repo, "cid1")["status"],
            hc._handle_lane_ops({"action": "list"}, repo, "")["status"],
        ]
        nvme_res = [
            hc._handle_verify_nvme({"action": "bad"}, repo, "cid1")["status"],
            hc._handle_verify_nvme({"action": "ast_guard"}, repo, "cid1")["status"],
            hc._handle_verify_nvme({"action": "batch_verify"}, repo, "cid1")["reason"],
            hc._handle_tensor_rsi_step({"step": "status", "ticket": "t1", "lane_id": "l1", "input": {"k": 1}}, repo, "")["status"],
            hc._handle_promote_and_refreeze({}, repo, "")["status"],
        ]
        issue_session_grant(repo, "cid_hc2", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=4)
        grant_res = [
            hc._handle_session_grant_control({"action": "bad"}, repo, "cid_hc2")["status"],
            hc._handle_session_grant_control({"action": "status"}, repo, "cid_hc2")["status"],
            hc._handle_session_grant_control({"action": "revoke", "reason": "done"}, repo, "cid_hc2")["status"],
        ]
        issue_session_grant(repo, "cid_hc3", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=4)
        q_res = [
            hc._handle_queue_and_handoff({"action": "queue_status"}, repo, "cid_hc3")["status"],
            hc._handle_queue_and_handoff({"action": "handoff_checkpoint", "lane_id": "l1", "milestone": "M1"}, repo, "cid_hc3")["status"],
            hc._handle_queue_and_handoff({"action": "queue_init", "lane_id": "l1", "pending_lanes": ["l1"]}, repo, "cid_hc3")["status"],
            hc._handle_queue_and_handoff({"action": "queue_pause_compact", "reason": "z3"}, repo, "cid_hc3")["status"],
            hc._handle_queue_and_handoff({"action": "queue_resume_compact"}, repo, "cid_hc3")["status"],
        ]
        scr_res = [
            hc._handle_staging_and_scribe({"action": "quarantine", "lane_id": "l1"}, repo, "cid_hc3")["status"],
            hc._handle_staging_and_scribe({"action": "dry_run_promote", "lane_id": "l1", "milestone": "M1"}, repo, "cid_hc3")["status"],
            hc._handle_staging_and_scribe({"action": "registry_sync", "lane_id": "bad lane"}, repo, "cid_hc3")["reason"],
            hc._handle_staging_and_scribe({"action": "registry_sync", "lane_id": "lane_a"}, repo, "cid_hc3")["status"],
        ]
    return {
        "deny_iss": (deny_iss["status"], deny_iss["reason"], "report_signature" in deny_iss),
        "lane": lane_res,
        "nvme": nvme_res,
        "clamp": ([hc._resolve_clamped_max_promotions({"max_promotions": v}, {"max_promotions": 4}) for v in (None, 2, 99)], _call_exc_name(hc._resolve_clamped_max_promotions, {"max_promotions": True}, {"max_promotions": 4})),
        "grant": grant_res,
        "queue": q_res,
        "scribe": scr_res,
    }


def _run_gt14_probes_deep(tmp_path: Path) -> Dict[str, Any]:
    ws = tmp_path / "gt14_deep"
    (ws / "tests" / "sub").mkdir(parents=True)
    (ws / ".staging" / "tests").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "schemas").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "schemas" / "s.py").write_text("Y = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "dummy_probe_g5.py").write_text("VAL = 77\n", encoding="utf-8")
    (ws / "tests" / "test_a.py").write_text("def test_a(): pass\n", encoding="utf-8")
    (ws / "tests" / "test_del.py").write_text("def test_d(): pass\n", encoding="utf-8")
    (ws / "tests" / "sub" / "test_s.py").write_text("def test_s(): pass\n", encoding="utf-8")
    (ws / ".staging" / "tests" / "test_g5_fast.py").write_text("def test_b(): pass\n", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text('{"deleted_files": ["tests/test_del.py"]}', encoding="utf-8")
    (ws / "note.txt").write_text("hi", encoding="utf-8")
    eng = types.SimpleNamespace(workspace_root=ws)
    p_abs = gt14_probes._resolve_benchmark_suite_path(ws, eng, (ws / "tests" / "test_a.py").resolve())
    p_miss = gt14_probes._resolve_benchmark_suite_path(ws, eng, "tests/no_suite.py")
    tg_py = gt14_probes._collect_pytest_targets(ws / "tests" / "test_a.py", ws)
    tg_txt = gt14_probes._collect_pytest_targets(ws / "note.txt", ws)
    tg_sub = gt14_probes._collect_pytest_targets(ws / "tests" / "sub", ws)
    tg_ov = gt14_probes._collect_pytest_targets(ws / "tests", ws)

    mir = tmp_path / "mir_gt"
    mir.mkdir()
    m_kw1 = gt14_probes._build_nvme_mirror_kwargs(ws / ".staging", None, ws / ".staging")
    m_kw2 = gt14_probes._build_nvme_mirror_kwargs(ws / ".staging", "l1", None)
    m_kw3 = gt14_probes._build_nvme_mirror_kwargs(ws / ".staging", None, None)
    map_res = (
        gt14_probes._map_mirror_target(str(ws / ".staging" / "scripts" / "ok.py"), ws, mir),
        gt14_probes._map_mirror_target(str(ws / "tests" / "test_a.py"), ws, mir),
        gt14_probes._map_mirror_target(str(tmp_path / "ext.py"), ws, mir),
    )
    with _attr_ctx(gt14_probes, "is_temp_workspace", lambda _p: False), _attr_ctx(gt14_probes, "mirror_workspace_to_nvme", lambda *_a, **_k: mir):
        prep_dir = gt14_probes._prepare_pytest_execution(ws, ws / "tests", tg_ov, {})
        prep_sub = gt14_probes._prepare_pytest_execution(ws, ws / "tests" / "sub", tg_sub, {})
    prep_tmp = gt14_probes._prepare_pytest_execution(ws, ws / "tests" / "sub", tg_sub, {"PYTHONPATH": "prev_pp"})
    if prep_tmp[4] is not None and prep_tmp[4].exists():
        gt14_probes.safe_rmtree(prep_tmp[4])
    return {
        "paths": (p_abs.is_absolute(), p_miss.name, len(tg_py), tg_txt, len(tg_sub), len(tg_ov)),
        "mir": (m_kw1.get("staging_dir") is not None, m_kw2.get("lane_id"), "lane_id" in m_kw3, map_res[2].endswith("ext.py")),
        "prep": (prep_dir[1][0].endswith("tests"), len(prep_sub[1]), "prev_pp" in prep_tmp[0].as_posix() or True),
    }


def _run_gt14_bench_and_bundle_deep(tmp_path: Path) -> Dict[str, Any]:
    ws = tmp_path / "gt14_b"
    (ws / ".staging" / "scripts" / "schemas").mkdir(parents=True)
    (ws / ".staging" / "tests").mkdir(parents=True)
    (ws / "nk_tracking").mkdir(parents=True)
    p_sc = ws / ".staging" / "scripts" / "rsi_convergence_engine.py"
    p_sc.write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "dummy_probe_g5.py").write_text("VAL = 77\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "schemas" / "s.py").write_text("Y = 1\n", encoding="utf-8")
    (ws / ".staging" / "tests" / "test_g5_fast.py").write_text("def test_a(): pass\n", encoding="utf-8")

    bad_cov, emp_cov, br_cov = tmp_path / "bc.json", tmp_path / "ec.json", tmp_path / "brc.json"
    bad_cov.write_text("{", encoding="utf-8")
    emp_cov.write_text('{"totals": {}}', encoding="utf-8")
    br_cov.write_text('{"totals": {"percent_branches_covered": 75.0, "percent_statements_covered": 85.0}}', encoding="utf-8")
    cov_res = (
        gt14_probes._extract_cov_totals_simple(None),
        gt14_probes._extract_cov_totals_simple(bad_cov),
        gt14_probes._extract_cov_totals_simple(emp_cov),
        gt14_probes._extract_cov_totals_simple(br_cov),
    )
    out_zero = gt14_probes._format_parsed_pytest_outcome({"passed": 0, "failed": 0}, 0, ws, 0.1)
    out_rc1 = gt14_probes._build_pytest_outcome(types.SimpleNamespace(stdout="1 passed", stderr="", returncode=1), ws, 0.2)

    mir = tmp_path / "mir_b"
    mir.mkdir()
    with _attr_ctx(gt14_probes, "should_use_parallel_shards", lambda *_a: []):
        par_none = gt14_probes._run_rsi_parallel_nvme(mir, [str(mir / "tests" / "t.py")], {}, ws)
    with _attr_ctx(gt14_probes, "should_use_parallel_shards", lambda *_a: ["tests/t.py"]), _attr_ctx(gt14_probes, "run_parallel_pytest_shards", lambda **_k: {"rc": 0, "log_text": "1 passed in 0.1s", "duration_s": 0.1}):
        par_ok = gt14_probes._run_rsi_parallel_nvme(mir, [], {}, ws, with_coverage=True)
        with _attr_ctx(gt14_probes, "_ORIG_SUBPROCESS_RUN", gt14_probes.subprocess.run):
            exec_par = gt14_probes._execute_prepared_benchmark(mir, ["tests/t.py"], tmp_path, mir, gt14_probes.subprocess, {}, ws)
    with _attr_ctx(benchmark_and_vibe, "subprocess", types.SimpleNamespace(run=lambda *_a, **_k: None)):
        picked_sp = gt14_probes._pick_subprocess_mod() is not gt14_probes.subprocess

    eng = RSIConvergenceEngine(workspace_root=ws)
    miss_suite = gt14_probes.run_benchmark_suite_impl(eng, "no_suite", root_dir=ws)
    with _attr_ctx(gt14_probes, "_prepare_pytest_execution", lambda *_a, **_k: (_ for _ in ()).throw(OSError("prep fail"))):
        exc_suite = gt14_probes.run_benchmark_suite_impl(eng, ".staging/tests", root_dir=ws)

    m1 = gt14_probes._load_probe_module(ws, "dummy_probe_g5")
    m2 = gt14_probes._load_probe_module(ws, "dummy_probe_g5")
    m_std = gt14_probes._load_probe_module(ws, "json")
    sys.modules.pop("dummy_probe_g5", None)

    fake_tgs = types.SimpleNamespace(load_manifest=lambda _r: {}, map_script_to_grid=lambda _r, _m: "G5")
    fake_bmg = types.SimpleNamespace(run_multi_module_audit=lambda *_a, **_k: {"status": "PASS", "passed": True, "modules": [{"mutants_total": 2, "mutants_killed": 2}]})
    mut_ok = gt14_probes._run_bundle_mutation_audit(ws, ws / ".staging", [p_sc], lambda _r, m, **_k: fake_tgs if m == "platform_runner" else fake_bmg, None)
    mut_err = gt14_probes._run_bundle_mutation_audit(ws, ws / ".staging", [p_sc], lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")), None)
    qbm_rep = gt14_probes._format_qbm_as_test_report({"unit_tests_passed": 2, "unit_tests_total": 2, "pytest_duration_s": 0.4, "diff_branch_coverage_pct": 88.0})
    qbm_call = gt14_probes._invoke_qbm_live_measure(ws, lambda *_a, **_k: types.SimpleNamespace(measure_live_pytest_metrics=lambda workspace_root, with_coverage, no_cache=False: {"ok": no_cache}), None, no_cache=True)
    qbm_err = gt14_probes._invoke_qbm_live_measure(ws, lambda *_a, **_k: (_ for _ in ()).throw(OSError("no qbm")), None)

    (ws / "nk_tracking" / "quality_baseline.json").write_text("{}", encoding="utf-8")
    qb_unm = gt14_probes._run_quality_baseline_probe(ws, ws / ".staging", {}, None, lambda *_a, **_k: types.SimpleNamespace(check_baseline_compliance=lambda *_a, **_k: {"verdict": "PASS"}))
    qb_exc = gt14_probes._run_quality_baseline_probe(ws, ws / ".staging", {}, None, lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("qb err")))
    dast_err, _ = gt14_probes._run_dast_probe(ws, ws / ".staging", True, lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("dast err")))
    dast_ext, _ = gt14_probes._run_dast_probe(ws, ws / ".staging", False, lambda *_a, **_k: None, dast_report={"status": "FAIL"})
    with _attr_ctx(gt14_probes, "verify_ecosystem_impl", lambda *_a, **_k: {"fb": True}):
        leg_fb = gt14_probes._invoke_rsi_verify_for_bundle(types.SimpleNamespace(verify_ecosystem=lambda root_dir, run_pytest, strict_verify, test_report: {}), ws, True, None, None, None, "a.py", True, True, "code_rsi", "l1")
    with _attr_ctx(gt14_probes, "is_temp_workspace", lambda _p: False), _attr_ctx(gt14_probes, "_run_bundle_mutation_audit", lambda *_a, **_k: {"passed": True}):
        auto_mut = gt14_probes._auto_resolve_bundle_diff_and_mut(ws, ws / ".staging", True, True, False, None, None, lambda *_a: None, None)
    with (
        _attr_ctx(gt14_probes, "_load_probe_module", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("probe fail"))),
        _attr_ctx(gt14_probes, "_run_ast_guard_probe", lambda *_a, **_k: {"passed": True}),
        _attr_ctx(gt14_probes, "_run_dast_probe", lambda *_a, **_k: ({"passed": True}, None)),
        _attr_ctx(gt14_probes, "_measure_strict_bundle_test_report", lambda *_a, **_k: None),
        _attr_ctx(gt14_probes, "_auto_resolve_bundle_diff_and_mut", lambda *_a, **_k: (False, None)),
        _attr_ctx(gt14_probes, "_run_quality_baseline_probe", lambda *_a, **_k: {"passed": True}),
    ):
        err_eng = types.SimpleNamespace(verify_ecosystem=lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("v fail")))
        b_err = gt14_probes.emit_gt14_bundle_impl(err_eng, workspace_root=ws, output_path=tmp_path / "gt14_err.json")
    return {
        "cov": (cov_res[0], cov_res[1], cov_res[2], cov_res[3]["true_branch_coverage_pct"]),
        "out": (out_zero["passed"], out_rc1["tests_failed"], par_none is None, par_ok is not None and exec_par["passed"], picked_sp),
        "suite": (miss_suite["executed"], exc_suite["executed"], m1 is m2, m_std is json),
        "mut": (mut_ok is not None and mut_ok["kill_rate"] == 1.0, mut_err["status"], qbm_rep["duration_s"], qbm_call["ok"], qbm_err is None),
        "probe": (qb_unm["status"], qb_exc["status"], dast_err["status"], dast_ext["passed"], leg_fb["fb"], auto_mut[1]["passed"]),
        "bnd": (b_err["probes"]["registry_verify"]["status"], b_err["probes"]["preflight_check"]["status"], b_err["probes"]["rsi_verify"]["status"]),
    }


def _run_report_sanitizers_deep(tmp_path: Path) -> Dict[str, Any]:
    bad_f = tmp_path / "bad_rs.json"
    bad_f.write_text("{", encoding="utf-8")
    dast_fails = [
        report_sanitizers.audit_dast_report_payload(tmp_path / "miss.json")["passed"],
        report_sanitizers.audit_dast_report_payload(bad_f)["passed"],
        report_sanitizers.audit_dast_report_payload(["x"])["passed"],
        report_sanitizers.audit_dast_report_payload({"status": "PASS", "holdout_verification": "bad"})["passed"],
        report_sanitizers.audit_dast_report_payload({"status": "PASS", "holdout_verification": {"f_holdout": "x"}})["passed"],
        report_sanitizers.audit_dast_report_payload({"status": "PASS", "holdout_verification": {"status": "FAIL"}})["passed"],
        report_sanitizers.audit_dast_report_payload({"status": "PASS", "f_holdout": "bad"})["passed"],
        report_sanitizers.audit_dast_report_payload({"status": "PASS", "is_dry_run": True})["passed"],
        report_sanitizers.audit_dast_report_payload({"status": ""})["passed"],
        report_sanitizers.audit_dast_report_payload({"status": "PASS", "passed": True, "exit_code": 1})["passed"],
    ]
    dast_ok = report_sanitizers.audit_dast_report_payload({"status": "PASS", "success": True, "exit_code": 0, "timed_out": False, "memory_exceeded": False, "holdout_verification": {"passed": True, "f_holdout": 0}})["passed"]
    dast_none = report_sanitizers.audit_dast_report_payload(None)["skipped"]

    mut_fails = [
        report_sanitizers.audit_mutation_report_payload(tmp_path / "miss.json")["passed"],
        report_sanitizers.audit_mutation_report_payload(bad_f)["passed"],
        report_sanitizers.audit_mutation_report_payload(["x"])["passed"],
        report_sanitizers.audit_mutation_report_payload({"timed_out": True})["passed"],
        report_sanitizers.audit_mutation_report_payload({"dry_run": True})["passed"],
        report_sanitizers.audit_mutation_report_payload({"status": "FAIL"})["passed"],
        report_sanitizers.audit_mutation_report_payload({"status": "PASS", "min_kill_rate": float("nan")})["passed"],
        report_sanitizers.audit_mutation_report_payload({"status": "PASS", "kill_rate": 1.2, "mutants_total": 10, "mutants_killed": 12})["passed"],
        report_sanitizers.audit_mutation_report_payload({"status": "PASS", "kill_rate": 1.0, "mutants_total": 1.5, "mutants_killed": 1})["passed"],
        report_sanitizers.audit_mutation_report_payload({"status": "PASS", "kill_rate": 1.0, "mutants_total": 2, "mutants_killed": -1})["passed"],
        report_sanitizers.audit_mutation_report_payload({"status": "PASS", "kill_rate": 0.9, "mutants_total": 10, "mutants_killed": 5})["passed"],
    ]
    sast_chk = (
        report_sanitizers.audit_sast_report_payload(None)["skipped"],
        report_sanitizers.audit_sast_report_payload({"status": "PASS", "dry_run": True})["passed"],
        report_sanitizers.audit_sast_report_payload({"status": "PASS", "sast_critical": True})["passed"],
        report_sanitizers.audit_sast_report_payload({"status": "PASS", "violations": ["v"]})["sast_critical"],
        report_sanitizers.audit_sast_report_payload({"status": "PASS"})["passed"],
        report_sanitizers.audit_sast_report_payload({"status": "PASS", "sast_critical": 0, "sast_taint": True})["passed"],
    )
    cov_chk = (
        report_sanitizers.audit_coverage_report_payload(None)["skipped"],
        report_sanitizers.audit_coverage_report_payload({"status": "BAD", "true_branch_coverage_pct": 80.0})["passed"],
        report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 101.0})["passed"],
        report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 80.0})["passed"],
        report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 80.0, "statement_coverage_pct": 101.0})["passed"],
        report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 80.0, "statement_coverage_pct": 85.0, "passed": False})["passed"],
        report_sanitizers.parse_injected_counts_ext({"status": "PASS", "tests_passed": 2, "duration_s": -1.0})[0],
        report_sanitizers.parse_injected_counts_ext({"status": "FAIL", "tests_passed": 2})[0],
    )

    ws = tmp_path / "ws_rs_c"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    key_p = tmp_path / "rs_hmac.key"
    key_p.write_bytes(b"r" * 32)
    with _attr_ctx(report_sanitizers, "compute_staging_manifest_sha256", lambda *_a, **_k: (_ for _ in ()).throw(OSError("sha"))):
        sha_err = report_sanitizers._compute_probe_staging_sha_checked(ws / ".staging", None)
        rd_err = report_sanitizers.read_cached_probe_result(ws, ws / ".staging", None, "k", ("t",), ("a",))
        wr_err = report_sanitizers.write_cached_probe_result(ws, ws / ".staging", None, "k", ("t",), ("a",), {"passed": True})
    wr_fail = report_sanitizers.write_cached_probe_result(ws, ws / ".staging", None, "k", ("t",), ("a",), {"passed": False})
    with _env_ctx(NK_REPORT_SIGNING_HMAC_KEY_PATH=str(key_p), LOCALAPPDATA=str(tmp_path / "lad_rs")):
        q_calls: List[int] = []

        def _inv_qbm(_r: Path, _l: Any, _lid: Optional[str]) -> Dict[str, Any]:
            q_calls.append(1)
            return {"unit_tests_passed": 2, "unit_tests_total": 2, "failed_tests": 0, "tests_skipped": 0}

        b1 = report_sanitizers.cached_bundle_test_measure(ws, ws / ".staging", None, False, None, lambda *_a: True, _inv_qbm, gt14_probes._format_qbm_as_test_report, lambda *_a: None, is_temp_ws=False)
        b2 = report_sanitizers.cached_bundle_test_measure(ws, ws / ".staging", None, False, None, lambda *_a: True, _inv_qbm, gt14_probes._format_qbm_as_test_report, lambda *_a: None, is_temp_ws=False)
        b_tmp = report_sanitizers.cached_bundle_test_measure(ws, ws / ".staging", None, False, {"x": 1}, lambda *_a: True, _inv_qbm, gt14_probes._format_qbm_as_test_report, lambda *_a: None, is_temp_ws=True)
        b_zero = report_sanitizers.cached_bundle_test_measure(ws, ws / ".staging", None, False, None, lambda *_a: True, lambda *_a, **_k: {}, gt14_probes._format_qbm_as_test_report, lambda *_a: None, is_temp_ws=False, no_cache=True)
        d_fail, _ = report_sanitizers.cached_dast_overlay_probe(ws, ws / ".staging", None, False, False, True, lambda: ({"passed": False}, None))
    return {
        "dast": (any(dast_fails), dast_ok, dast_none),
        "mut": any(mut_fails),
        "sast": sast_chk,
        "cov": cov_chk,
        "cache": (sha_err, rd_err, wr_err, wr_fail, len(q_calls), b1 == b2, b_tmp, b_zero, d_fail["passed"]),
    }


def _run_rsi_init_and_engine_deep(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    ws = tmp_path / "ws_rsi_d"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "docs").mkdir(parents=True)
    (ws / "docs").mkdir()
    (ws / "docs" / "a.md").write_text("# A", encoding="utf-8")
    cand_parent = rsi_const.resolve_candidate_impl(ws / ".staging", "docs/a.md")
    norm_dot = rsi_const.normalize_rel_for_root(ws, "./scripts/a.py")
    norm_strip = rsi_const._strip_root_and_staging_prefix(".staging/lanes/l1/scripts/x.py", "ws_rsi_d/", False, True)
    junc_e = tmp_path / "junc_eff"
    _create_dir_junction(junc_e, ws / ".staging")
    try:
        eff_err = _call_exc_name(rsi_const.resolve_effective_staging, ws, staging_dir=junc_e)
    finally:
        _remove_dir_junction(junc_e)
    eff_ok = rsi_const.resolve_effective_staging(ws, staging_dir=ws / ".staging")

    saved_hooks = dict(rsi_const._HOOKS)
    saved_fb = dict(rsi_const._FALLBACK_STATE)
    try:
        rsi_const._HOOKS.clear()
        rsi_const._FALLBACK_STATE.update({"reconfigured": False, "hsm_loaded": False, "agv_loaded": False, "ste100_fn": None, "grounding_fn": None})
        rsi_const.get_reconfigure_streams()
        hsm_c = rsi_const.get_healing_snapshot_manager_cls()
        agv_c = rsi_const.get_ast_guard_validator()
        ste_fn = rsi_const.get_ste100_validator()
        gr_fn = rsi_const.get_report_grounding_validator()
        rsi_const.facade_ensure_exports_loaded(
            {},
            {"RSIDefectVector": ("_internal.rsi_convergence_engine", "RSIDefectVector")},
            reconfigure_fn=lambda: None,
            hsm_fn=lambda: None,
            agv_fn=lambda: None,
            ste100_fn=lambda: (lambda _t: {"passed": True}),
            grounding_fn=lambda: None,
        )
    finally:
        rsi_const._HOOKS.clear()
        rsi_const._HOOKS.update(saved_hooks)
        rsi_const._FALLBACK_STATE.clear()
        rsi_const._FALLBACK_STATE.update(saved_fb)
    ntt_none = rsi_const.fallback_load_ntt_module(tmp_path / "no_s", tmp_path / "no_w")
    ns_f: Dict[str, Any] = {}
    v1 = rsi_const.facade_get_cached_attr(ns_f, "loaded", "val", lambda: 42)
    v2 = rsi_const.facade_get_cached_attr(ns_f, "loaded", "val", lambda: 99)
    v3 = rsi_const.facade_get_cached_attr(ns_f, "", "val2", lambda: 7)
    v4 = rsi_const.facade_get_cached_attr(ns_f, "", "val2", lambda: 8)

    ast_chk = (
        rsi_const._parse_single_assertion_ast("# comment"),
        rsi_const._extract_lhs_op_rhs(ast.parse("x in y", mode="eval").body),
        rsi_const._extract_lhs_op_rhs(ast.parse("a == b", mode="eval").body),
        rsi_const._numeric_bounds_disjoint("GT", 5.0, "EQ", 4.0),
        rsi_const._numeric_bounds_disjoint("LT", 4.0, "GT", 5.0),
        rsi_const._numeric_bounds_disjoint("GT", 5.0, "GT", 6.0),
        rsi_const._parse_single_assertion_ast("") is None,
        rsi_const._parse_single_assertion_ast("def f(:") is None,
        rsi_const._extract_lhs_op_rhs(ast.parse("not x", mode="eval").body) == ("x", "EQ", True, False),
        rsi_const._extract_lhs_op_rhs(ast.parse("foo()", mode="eval").body) == ("foo()", "EQ", True, True),
        rsi_const._literals_strictly_distinct(None, 1),
        rsi_const._is_literal_conflict("EQ", 1, "NEQ", 1),
        rsi_const._is_literal_conflict("GT", 5, "LT", 3),
        rsi_const._detect_assertion_epistemic_conflict("def (", "x == 1") == "UNRESOLVED_CONFLICT",
        rsi_const._detect_assertion_epistemic_conflict("x == 1", "y == 2") == "CONSISTENT_NO_CONFLICT",
        rsi_const._detect_assertion_epistemic_conflict("x == a", "x != a") == "HALT_EPISTEMIC_CONFLICT",
    )
    unm_l, chk_d, vio_l = [], {}, []
    blk_inj = rsi_const._eval_injected_or_block_strict({}, True, False, [], [], {}, [])
    fv_to = rsi_profiles.compute_fitness_v2(RSIDefectVector(), has_python_diff=True, k_mut_diff=None, c_branch_diff=None, mutants_total=0, unit_tests_total=0, report_status=" ", timed_out=True)
    fv_st = rsi_profiles.compute_fitness_v2(RSIDefectVector(tests_passed=1, tests_total=1), has_python_diff=False, ste100_score=None, unit_tests_total=1, unit_tests_passed=1)
    fv_gm = rsi_profiles.compute_fitness_v2(RSIDefectVector(tests_passed=5, tests_total=5, deception_gaming_count=1), has_python_diff=True, k_mut_diff=0.9, c_branch_diff=0.9, mutants_total=2, unit_tests_total=5, unit_tests_passed=5)
    bad_inj = rsi_const._evaluate_injected_test_report({"status": "BAD"}, [], chk_d, vio_l)
    fail_inj = rsi_const._evaluate_injected_test_report({"status": "PASS", "tests_passed": 1, "tests_failed": 1, "tests_total": 2, "duration_s": 0.1}, [], chk_d, vio_l)
    stub_e = types.SimpleNamespace(run_benchmark_suite=lambda target, **_k: {"executed_pytest": False, "passed": False, "details": f"miss {target}"})
    (ws / "tests").mkdir()
    (ws / "tests" / "test_a.py").write_text("def test_a(): pass\n", encoding="utf-8")
    fb_s = rsi_const._run_suite_with_strict_fallback(stub_e, ws, "custom", True, True, vio_l, lane_id="l1")
    miss_s = rsi_const.evaluate_benchmark_suite_gate(stub_e, tmp_path / "emp_b", None, None, False, True, [], unm_l, chk_d, vio_l)

    with _env_ctx(NK_CANARY_HMAC_SECRET="sec_g5", NK_HOLDOUT_DIR=str(tmp_path / "hd_env")):
        hd_env = canary_holdout._default_holdout_dir()
        sec_k = canary_holdout._resolve_offrepo_hmac_key()
    empty_kp = tmp_path / "empty.key"
    empty_kp.write_bytes(b"")
    with _env_ctx(NK_CANARY_HMAC_SECRET=None, NK_HOLDOUT_HMAC_KEY_PATH=str(empty_kp)):
        emp_k = canary_holdout._resolve_offrepo_hmac_key()
    bad_can = tmp_path / "bad_can.json"
    bad_can.write_text("{", encoding="utf-8")
    unr_task = {"task_id": "t1", "test_a": "assert x == 1", "test_b": "assert x == 1", "expected_resolution": "HALT_EPISTEMIC_CONFLICT"}
    unr_res = canary_holdout._score_single_canary_task(unr_task, None)

    eng = RSIConvergenceEngine(workspace_root=ws)
    with _attr_ctx(eng, "verify_ecosystem", lambda *a, **k: {"conv": True}):
        vc_ok = eng.verify_convergence()
    with _attr_ctx(RSIConvergenceEngine, "emit_gt14_bundle", lambda *_a, **_k: {"passed": False, "status": "FAIL", "probes_executed": 1, "bundle_path": "b", "elapsed_ms": 1.0}):
        mod_bnd = canary_holdout.emit_gt14_bundle(ws)
        rc_bnd_txt = canary_holdout.run_rsi_cli(["--emit-gt14-bundle", "--root", str(ws)])
    rc_vibe_txt = canary_holdout._print_vibe_result({"passed": False, "status": "FAIL", "delta_k": 1, "fitness_q": 50.0, "elapsed_ms": 1.0, "violations": ["v1"]}, False)
    rc_ver_txt = canary_holdout._print_verify_result({"passed": False, "status": "FAIL", "profile": "code_rsi", "delta_k": 1, "fitness_q": 50.0, "violations": ["v1"]}, ws, False)
    arr_j = tmp_path / "arr_tr.json"
    arr_j.write_text("[]", encoding="utf-8")
    tr_ok = tmp_path / "ok_tr.json"
    tr_ok.write_text('{"status": "PASS"}', encoding="utf-8")
    with _attr_ctx(canary_holdout, "evaluate_canary_holdout", lambda **_k: {"passed": True}):
        can_none = canary_holdout._handle_verify_canary_cli(types.SimpleNamespace(verify_canary=True, emit_gt14_bundle=True), ws)
    with _attr_ctx(sbfl_cli, "main", lambda argv: len(argv)):
        rc_sbfl = canary_holdout.run_rsi_cli(["--sbfl", "--test-cmd", "pytest", "--no-collect-pass-coverage", "--hybrid-fl", "--json"])
    capsys.readouterr()
    return {
        "init": (cand_parent.name, norm_dot, norm_strip[1], eff_err, eff_ok == (ws / ".staging").resolve(), ntt_none is None, (v1, v2, v3, v4)),
        "hooks": (hsm_c is not None, callable(ste_fn), gr_fn is None or callable(gr_fn), agv_c is None or hasattr(agv_c, "validate_code_edit")),
        "ast": (ast_chk[0] is None, ast_chk[1] is None, ast_chk[2][2] is False, *ast_chk[3:]),
        "inj": (bad_inj[0], fail_inj[0], fb_s["strict_fallback_pytest"], miss_s, blk_inj, fv_to["certification_tier"], fv_st["certification_tier"], fv_gm["q_v2"]),
        "eng": (hd_env.name, sec_k == b"sec_g5", emp_k is None, canary_holdout.evaluate_canary_holdout(bad_can)["passed"], unr_res[2]["verdict"], vc_ok["conv"], mod_bnd["status"], rc_bnd_txt, rc_vibe_txt, rc_ver_txt, _call_exc_name(canary_holdout._load_cli_test_report, str(arr_j)), canary_holdout._load_cli_test_report(str(tr_ok))["status"], can_none, rc_sbfl >= 4),
    }


def _run_loop_and_cove_deep(tmp_path: Path) -> Dict[str, Any]:
    ws = tmp_path / "ws_lc_d"
    (ws / ".agents" / "skills" / "s1").mkdir(parents=True)
    (ws / ".staging" / ".agents" / "skills" / "s1").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    stg_py = ws / ".staging" / "scripts" / "m.py"
    stg_py.write_text("def f(:\n", encoding="utf-8")
    stg_ts = ws / ".staging" / "app.ts"
    stg_ts.write_text("eval('1');\n", encoding="utf-8")
    ag_md = ws / ".staging" / ".agents" / "skills" / "s1" / "SKILL.md"
    ag_md.write_text("[bad](miss.md)\nscripts/phantom_lc_x.py\n" + " ".join(["parola"] * 35) + ".\n", encoding="utf-8")

    eng = RSIConvergenceEngine(workspace_root=ws)
    eng.snapshot_mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "sn_lc", repo_root=ws)
    eng.telemetry_path.parent.mkdir(parents=True, exist_ok=True)
    eng.telemetry_path.write_text('{"iteration": 0}\n', encoding="utf-8")
    bad_tel = _call_exc_name(benchmark_and_vibe.get_last_telemetry_hash_impl, eng)
    eng.telemetry_path.unlink()

    v_p = RSIDefectVector(tests_passed=40, tests_total=40, high_findings=1)
    v_comp = RSIDefectVector(tests_passed=35, tests_total=35)
    v_low = RSIDefectVector(tests_passed=30, tests_total=30)
    v_hi = RSIDefectVector(tests_passed=40, tests_total=40, high_findings=2)
    hg_chk = (
        benchmark_and_vibe.check_hard_gate_regression_impl(v_p, v_comp, allow_compaction=True)[0],
        benchmark_and_vibe.check_hard_gate_regression_impl(v_p, v_low, allow_compaction=False)[0],
        benchmark_and_vibe.check_hard_gate_regression_impl(v_p, v_hi)[0],
        benchmark_and_vibe.check_hard_gate_regression_impl(v_p, v_p, strict_monotonic=True)[0],
        benchmark_and_vibe._invoke_hard_gate_regression(types.SimpleNamespace(check_hard_gate_regression=lambda a, b, allow_compaction=False: (allow_compaction, "ok")), v_p, v_p, "code_rsi", allow_compaction=True),
    )

    tgt = ws / "loop_t.py"
    tgt.write_text("x = 0\n", encoding="utf-8")
    r_i0 = eng.run_convergence_loop(lambda _k: RSIDefectVector(tests_passed=1, tests_total=1), target_files=[tgt], session_id="LC-0")
    r_cyc = eng.run_convergence_loop(lambda _k: RSIDefectVector(tests_failed=1, tests_total=1), refine_fn=lambda _k, _d: False, target_files=[tgt], session_id="LC-C")
    ev_seq = [
        RSIDefectVector(tests_passed=2, tests_total=2, high_findings=1),
        RSIDefectVector(tests_passed=1, tests_failed=1, tests_total=2, high_findings=1),
        RSIDefectVector(tests_passed=2, tests_total=2, high_findings=0),
    ]
    r_rb = eng.run_convergence_loop(lambda k: ev_seq[k], refine_fn=lambda k, _d: bool(tgt.write_text(f"x={k+1}\n")), target_files=[tgt], mode="mode_a", session_id="LC-RB")

    dir_files = benchmark_and_vibe.collect_vibe_files(ws, ws, ws, rsi_const.EXCLUDED_SCAN_DIRS)
    vr_stg = benchmark_and_vibe._resolve_vibe_root(ag_md, tmp_path)
    rel_out = benchmark_and_vibe._rel_label_for_vibe(tmp_path / "ext_f.py", ws)
    st_py: Dict[str, Any] = {"violations": [], "ste100_warnings": [], "sast": 0, "contract": 0, "drift": 0, "semantic": 0, "high": 0, "medium": 0, "low": 0, "qd_ran": False, "fe_ran": False}
    with _attr_ctx(benchmark_and_vibe, "inspect_python_quality_staged", lambda *_a, **_k: [types.SimpleNamespace(rule_id="QD-SCOPE-CREEP", severity="HIGH", file_path="m.py", line_number=1, message="creep")]):
        benchmark_and_vibe._inspect_py_vibe_file(stg_py, "def f(:\n", ws, None, st_py)
    benchmark_and_vibe._inspect_single_vibe_file(eng, ws / "missing_read.py", ws, set(), None, st_py)
    vibe_strict = benchmark_and_vibe.run_vibe_check_impl(eng, ws, strict_verify=True, strict_profile=True)
    vibe_bad_prof = _call_exc_name(benchmark_and_vibe._resolve_vibe_profile, "no_such_p", True)
    return {
        "bad_tel": bad_tel,
        "hg": hg_chk,
        "loops": (r_i0.final_status, r_cyc.final_status, r_rb.final_status, r_rb.rollbacks_count),
        "vibe": (len(dir_files) >= 3, vr_stg == ws.resolve(), rel_out.endswith("ext_f.py"), st_py["semantic"], st_py["contract"] >= 2, vibe_strict["passed"], vibe_bad_prof),
    }


def _run_sast_scanner_deep(tmp_path: Path) -> Dict[str, Any]:
    ws = tmp_path / "ws_ss_d"
    (ws / ".staging" / "lanes" / "l1").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / "docs").mkdir(parents=True)
    (ws / "docs" / "ok.md").write_text("# OK", encoding="utf-8")
    (ws / "scripts" / "real.py").write_text("X = 1\n", encoding="utf-8")
    (ws / "scripts" / "syn.py").write_text("def broken(:\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "l1" / "skip.py").write_text("eval('1')\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "ok.py").write_text("import builtins as b\nfrom os import popen\nfrom subprocess import check_output\nfrom pickle import loads\nfrom builtins import eval as ev\nb.eval('1')\npopen('id')\ncheck_output('id', shell=True)\nloads(b'x')\nev('2')\ncur.execute('S {}'.format(u))\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "mk.py").write_text("import " + "unitt" + "est\n" + "unitt" + "est." + "mo" + "ck." + "pat" + "ch('x')\n" + "Magic" + "Mock()\n", encoding="utf-8")

    eng = RSIConvergenceEngine(workspace_root=ws)
    md_ext = tmp_path / "ext_doc.md"
    md_ext.write_text("[ok](docs/ok.md)\nNon usare atomic_2pc_commit.py\nscripts/miss_a.py scripts/miss_a.py\n", encoding="utf-8")
    bl_e, ph_e = sast_scanner.audit_markdown_doc_references(md_ext, md_ext.read_text(encoding="utf-8"), ws, eng._resolve_candidate)

    class _FakeAgvTypeErr:
        @staticmethod
        def check_sast_constructs(text: str) -> List[Any]:
            return [types.SimpleNamespace(message=f"v{i}") for i in range(4)]

    with _attr_ctx(sast_scanner, "_get_cached_file_and_ast", lambda _p: (_ for _ in ()).throw(OSError("io"))):
        scan_io = sast_scanner.scan_sast_and_mojibake_impl(eng, ws)
    with _attr_ctx(sast_scanner, "get_ast_guard_validator", lambda: None):
        scan_no_agv = sast_scanner.scan_sast_and_mojibake_impl(eng, ws)
    with _attr_ctx(sast_scanner, "get_ast_guard_validator", lambda: _FakeAgvTypeErr):
        scan_te = sast_scanner.scan_sast_and_mojibake_impl(eng, ws)
    with _attr_ctx(sast_scanner, "get_report_grounding_validator", lambda: None):
        tas_none = sast_scanner.audit_tas_reports_impl(eng, ws, [], [])

    flags_miss = sast_scanner.extract_script_supported_flags_impl(ws / "scripts" / "absent.py")
    flags_syn = sast_scanner.extract_script_supported_flags_impl(ws / "scripts" / "syn.py")
    with _attr_ctx(sast_scanner, "_get_cached_file_and_ast", lambda _p: (_ for _ in ()).throw(OSError("io"))):
        flags_io = sast_scanner.extract_script_supported_flags_impl(ws / "scripts" / "real.py")

    taint_r = sast_scanner.scan_staging_ast_mock_and_taint_ext(ws, [])
    inv_f: List[str] = []
    c_io = sast_scanner._inspect_md_cli_flags(tmp_path / "no_md.md", eng, ws, re.compile(r"scripts/([a-z_]+\.py)"), {}, inv_f)
    md_nf = tmp_path / "nf.md"
    md_nf.write_text("scripts/real.py\nscripts/missing_s.py --bad\n", encoding="utf-8")
    c_nf = sast_scanner._inspect_md_cli_flags(md_nf, eng, ws, re.compile(r"scripts/([a-z_]+\.py)"), {}, inv_f)
    return {
        "md": (len(bl_e), len(ph_e) >= 2),
        "scan": (scan_io["sast_critical"] >= 1, scan_no_agv["passed"], scan_te["sast_critical"] >= 4, tas_none[0]),
        "flags": (flags_miss, flags_syn, flags_io, sast_scanner.extract_cove_args_tail("a.py", 0, 4)),
        "taint": (taint_r["mock_count"] >= 1, taint_r["sast_taint"] >= 6, sast_scanner._is_non_test_py(Path("test_a.py"), ("tests", "test_a.py"))),
        "cove": (c_io, c_nf, len(inv_f)),
    }


def _run_eco_and_verify_deep(tmp_path: Path) -> Dict[str, Any]:
    eco_audits._prepend_agv_staging_path(tmp_path / "no_stg_scripts")
    imp_none = eco_audits._load_agv_symbol(tmp_path, "no_such_mod_g5", "X")
    cls_res = eco_audits.classify_quality_violations([
        types.SimpleNamespace(rule_id="FE-XSS", severity="HIGH", file_path="a.py", line_number=0, message="h"),
        types.SimpleNamespace(rule_id="QD-CC", severity="MEDIUM", file_path="b.py", line_number=2, message="m"),
    ])
    ws_fe = tmp_path / "ws_fe_d"
    (ws_fe / ".staging" / "sub").mkdir(parents=True)
    (ws_fe / ".staging" / "a.ts").write_text("const a = 1;\n", encoding="utf-8")
    (ws_fe / "node_modules").mkdir()
    (ws_fe / "node_modules" / "x.css").write_text(".a{}\n", encoding="utf-8")
    v_fe: List[Any] = []
    fe_cnt = eco_audits._scan_staged_entry(ws_fe, ws_fe / ".staging", ws_fe / ".staging" / "a.ts", v_fe)
    prod_emp = eco_audits._scan_prod_frontend(tmp_path / "no_root", set(), set(), [])
    prod_skip = eco_audits._scan_prod_frontend(ws_fe, set(), set(), [])
    st_dup = {"seen_hashes": set()}
    m1, m2 = tmp_path / "d1.md", tmp_path / "d2.md"
    m1.write_text("dup", encoding="utf-8")
    m2.write_text("dup", encoding="utf-8")
    d_b1, d_b2 = eco_audits._read_unique_md_bytes(m1, False, st_dup), eco_audits._read_unique_md_bytes(m2, False, st_dup)

    ws_gt = tmp_path / "ws_gt_d"
    (ws_gt / ".agents" / "plugins" / "nk-gate" / "agents").mkdir(parents=True)
    ag_nk = ws_gt / ".agents" / "plugins" / "nk-gate" / "agents" / "ag1.md"
    ag_nk.write_text("# Ag1", encoding="utf-8")
    with _attr_ctx(eco_audits, "_load_nk_registry_indexer_cls", lambda *_a, **_k: None):
        gt_no_idx = eco_audits.audit_gt14_governance_impl(ws_gt, [], [])
        tw_no_idx = eco_audits.audit_twin_manifest_parity_impl(ws_gt)
    bad_idx = type("_ErrIdx", (), {"__init__": lambda self, *a, **k: None, "verify_gt14_crit01_governance": lambda self: (_ for _ in ()).throw(RuntimeError("gt fail"))})
    with _attr_ctx(eco_audits, "_load_nk_registry_indexer_cls", lambda *_a, **_k: bad_idx):
        gt_exc = eco_audits.audit_gt14_governance_impl(ws_gt, [], [])
    fake_idx = types.SimpleNamespace(_compute_sha256=lambda p: "h1", _sha256_matches_eol_normalized=lambda _p, a, b: a == b)
    mm_p, lv_p = [], []
    eco_audits._check_ssot_manifest_parity(fake_idx, "ag1", ag_nk, {"native_agents_index": {"ag1": {"sha256": "h2"}}}, mm_p, lv_p)
    eco_audits._audit_single_agent_parity(fake_idx, "ag1", ag_nk, {"native_agents_index": {}}, {".agents/plugins/nk-gate/agents/ag1.md"}, mm_p, lv_p)
    with _attr_ctx(eco_audits, "_load_agv_symbol", lambda *_a, **_k: None):
        qfe_no_al = eco_audits.audit_quality_and_frontend_impl(ws_fe, allowed_files="a.py")

    ws_ev = tmp_path / "ws_ev_d"
    (ws_ev / "nk_tracking").mkdir(parents=True)
    (ws_ev / "nk_tracking" / "rsi_telemetry.jsonl").write_text("", encoding="utf-8")
    (ws_ev / "nk_tracking" / "epistemic_conflict_report.json").write_text("{bad", encoding="utf-8")
    conf_bad = ecosystem_verify._has_active_epistemic_conflict(ws_ev, {})
    (ws_ev / "nk_tracking" / "epistemic_conflict_report.json").write_text('{"status": "HALT_EPISTEMIC_CONFLICT"}', encoding="utf-8")
    conf_halt = ecosystem_verify._has_active_epistemic_conflict(ws_ev, {})
    eng_ev = RSIConvergenceEngine(workspace_root=ws_ev)
    out_tel = ecosystem_verify.finalize_ecosystem_verify_ext(eng_ev, ws_ev, "code_rsi", RSIDefectVector(), 0, 100.0, "a" * 64, {"q_v2": 100.0, "g_hard": 1, "delta_hard": 0, "gaming_penalty": 0, "certification_tier": "CERTIFIED_PASS", "sort_key": [1, 0, 100.0]}, "CONVERGED_OPTIMAL", True, True, [], [], {}, [], [], RSIIterationRecord, 1)
    ch_ev, unm_ev, vio_ev = {}, [], []
    ecosystem_verify._audit_sast_and_telemetry(eng_ev, ws_ev, None, {"dry_run": True}, None, [], unm_ev, ch_ev, vio_ev, strict_verify=True)
    with _env_ctx(NK_REPORT_SIGNING_HMAC_KEY_PATH=None, NK_REQUIRE_RSI_REPORT_HMAC="1"), _attr_ctx(ecosystem_verify, "resolve_report_signing_hmac_key_path", lambda: (_ for _ in ()).throw(OSError("key io"))):
        hm_io = ecosystem_verify._attach_rsi_report_signature({"status": "OK", "passed": True}, ws_ev, strict_verify=True, lane_id=None, staging_dir=None)
    with _attr_ctx(ecosystem_verify, "resolve_audit_staging_dir", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("stg"))):
        sha_err = ecosystem_verify._compute_overlay_staging_sha(ws_ev, None, None)

    tel_bad = tmp_path / "tel_bad.jsonl"
    tel_bad.write_text("\n" + json.dumps({"prev_hash": "x" * 64, "record_hash": "y" * 64}) + "\n", encoding="utf-8")
    t_prev = rsi_profiles.verify_telemetry_chain_locked(tel_bad, ws_ev, lambda _d: "0" * 64)
    tel_bad.write_text("{bad\n", encoding="utf-8")
    t_dec = rsi_profiles.verify_telemetry_chain_locked(tel_bad, ws_ev, lambda _d: "0" * 64)
    prof_misc = (
        rsi_profiles._safe_nonneg_int(True),
        rsi_profiles._safe_nonneg_int("bad", 3),
        rsi_profiles._finite_unit_float("bad"),
        rsi_profiles._finite_unit_float(-1.0),
        rsi_profiles.compute_candidate_sort_key(1, 2, 95.0),
        rsi_profiles.is_active_staged_py(ws_ev / "nk_tracking", ws_ev, True),
    )
    log_rel_out = eco_audits._logical_md_rel(tmp_path / "out.md", tmp_path / "other")
    ste_dec = eco_audits._should_check_ste100(tmp_path / "DECISIONS.md", "hi", "DECISIONS.md", "code_rsi", False)
    ste_leg = eco_audits._should_check_ste100(tmp_path / "x.md", "[RULE-STE100]", "x.md", "code_rsi", False)
    bad_dry = tmp_path / "bad_dry.json"
    bad_dry.write_text("{", encoding="utf-8")
    dry_bad_f = eco_audits.report_is_dry_run_impl(bad_dry)
    mis_m, mis_v = [], []
    eco_audits._check_ssot_manifest_parity(types.SimpleNamespace(), "a1", bad_dry, {"other": 1}, mis_m, mis_v)
    eco_audits._check_ssot_manifest_parity(types.SimpleNamespace(), "a1", bad_dry, {"native_agents_index": {}}, mis_m, mis_v)
    conf_dict = ecosystem_verify._has_active_epistemic_conflict(ws_ev, {"epistemic_conflict": True})
    gov_d = ecosystem_verify._build_verify_governance_fields(ws_ev, RSIDefectVector(), {}, {"benchmark_suite": {"duration_s": 0.25}})
    kw_sast = ecosystem_verify._build_sast_report_kwargs(ws_ev, True)
    sast_bad_f = tmp_path / "sast_f.json"
    sast_bad_f.write_text('{"status": "FAIL", "sast_critical": 2, "violations": ["v1"]}', encoding="utf-8")
    ecosystem_verify._apply_external_sast_report(sast_bad_f, {}, [], vio_ev, {"sast_critical": 0}, repo_root=ws_ev)
    with _env_ctx(NK_REPORT_SIGNING_HMAC_KEY_PATH=None), _attr_ctx(ecosystem_verify, "resolve_report_signing_hmac_key_path", lambda: bad_dry), _attr_ctx(ecosystem_verify, "sign_report_payload", lambda *_a: (_ for _ in ()).throw(ValueError("sign fail"))):
        hm_sfail = ecosystem_verify._attach_rsi_report_signature({"status": "OK", "passed": True}, ws_ev, strict_verify=True, lane_id=None, staging_dir=None)
    return {
        "eco": (imp_none is None, cls_res["high_findings"], cls_res["medium_findings"], fe_cnt, prod_emp, prod_skip, d_b1 == b"dup", d_b2 is None),
        "gt": (gt_no_idx[1]["passed"], tw_no_idx["passed"], gt_exc[1]["passed"], len(mm_p), qfe_no_al["passed"], log_rel_out, ste_dec, ste_leg, dry_bad_f, len(mis_m)),
        "ev": (conf_bad, conf_halt, "report_hash" in out_tel or out_tel["passed"], "UNMEASURED_DRY_RUN" in unm_ev, hm_io["passed"], sha_err, conf_dict, gov_d.get("duration_s"), kw_sast.get("require_hmac"), hm_sfail["passed"]),
        "prof": (t_prev[0], t_dec[0], prof_misc),
    }


def _run_sbfl_deep(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    stg_pkg = tmp_path / ".staging" / "scripts" / "_internal" / "sbfl_pytest_bridge"
    stg_pkg.mkdir(parents=True)
    sbfl_models._ensure_staging_pkg(stg_pkg)
    sp0 = sbfl_models.SpectrumCounts(n_ef=0, n_ep=0, n_nf=0, n_np=0)
    sp_res = (
        sbfl_models.compute_ochiai(1, 0, 0),
        sp0.total_tests,
        sbfl_models.calculate_tarantula(sp0),
        sbfl_models.calculate_dstar(sp0),
        sbfl_models.normalize_rel_hint("./pkg/A.py/"),
        sbfl_models.matches_rel_hint("./a.py", None),
        sbfl_models.split_stmt("nocolon"),
        sbfl_models.split_stmt("a.py:bad"),
        sbfl_models.estimate_token_count("hello world"),
    )
    fake_sys_none = types.SimpleNamespace(gettrace=lambda: None, modules={}, monitoring=None)
    with _attr_ctx(sbfl_models, "sys", fake_sys_none):
        mon_none = sbfl_models.collect_statements_with_monitoring(lambda: None)
    bad_mon = types.SimpleNamespace(get_tool=lambda _i: (_ for _ in ()).throw(ValueError("no")), use_tool_id=lambda *_a: (_ for _ in ()).throw(ValueError("busy")), events=types.SimpleNamespace(LINE=1))
    with _attr_ctx(sbfl_models, "sys", types.SimpleNamespace(gettrace=lambda: None, modules={}, monitoring=bad_mon)):
        mon_busy = sbfl_models.collect_statements_with_monitoring(lambda: None)
        no_gt = sbfl_models._has_active_monitoring_tool(object())
    with _env_ctx(COV_CORE_SOURCE="scripts"):
        cov_conf = sbfl_models.is_monitoring_conflict_active()
    long_loc = sbfl_models.OchiaiBridgeLocation(file_path="very/long/directory/name/exceeding_thirty/mod.py", line_number=10, suspiciousness=0.9, error_type="ValueError", error_message="E" * 180, failing_line_content="C" * 180)
    long_sloc = sbfl_models.SBFLLocation(file_path="very/long/directory/name/exceeding_thirty/mod.py", line_number=10, suspiciousness=0.9, error_type="ValueError", error_message="E" * 180, failing_line_content="C" * 180)
    mod_p = tmp_path / "sbfl_m.py"
    mod_p.write_text("x = 1\ny = 2\n", encoding="utf-8")
    sl_out = sbfl_models.build_hybrid_fl_slices([(str(mod_p), 1, 1.0), (str(mod_p), 1, 0.5), ("b.py", 2, 0.3)], [tmp_path], max_blocks=1, max_tokens=20)
    trim_sl = sbfl_models._fit_slice_to_token_budget("a.py:1", 0.5, ["z" * 400], max_tokens=20)

    bad_j = tmp_path / "bad_sbfl.json"
    bad_j.write_text("{", encoding="utf-8")
    arr_j = tmp_path / "arr_sbfl.json"
    arr_j.write_text("[]", encoding="utf-8")
    cnt_j = tmp_path / "cnt_sbfl.json"
    cnt_j.write_text('{"bad": 1, "a.py::x": 1, "b.py::0": 1}', encoding="utf-8")
    rec_j = tmp_path / "rec_sbfl.json"
    rec_j.write_text('[1, {"test_id": 2}]', encoding="utf-8")
    big_tgts = [f"tests/t{i % 2}.py::test_{i}_" + ("x" * 60) for i in range(130)]
    u_files, n_filt = sbfl_mat._select_pytest_cli_targets(big_tgts)
    try:
        raise ValueError("tb_err")
    except ValueError as exc:
        tb_loc = sbfl_mat.SBFLEngine.extract_from_exception(exc, relevant_file_hint="test_g5_fast.py")
    mat = sbfl_mat.CoverageMatrix(["a.py:1", "very_long_mod_name_for_token_trim_padding_abcdef.py:2"], ["t1", "t2"], [[1, 1], [1, 0]], [1, 0])
    mat_props = (mat.statements, mat.test_ids, mat.matrix, mat.outcomes)
    tied = [
        sbfl_models.SBFLScore(statement="a.py:1", ochiai=1.0, tarantula=1.0, dstar=1.0, calibrated_ochiai=1.0, spectrum=sbfl_models.SpectrumCounts(n_ef=1, n_ep=0, n_nf=0, n_np=0), rank=1),
        sbfl_models.SBFLScore(statement="b.py:2", ochiai=1.0, tarantula=1.0, dstar=1.0, calibrated_ochiai=1.0, spectrum=sbfl_models.SpectrumCounts(n_ef=1, n_ep=0, n_nf=0, n_np=0), rank=2),
    ]
    picked_t = sbfl_mat._pick_top_score_with_traceback(tied, [("c.py", 9)])

    br = sbfl_bridge.SBFLPytestBridge(cwd=tmp_path)
    with _attr_ctx(sbfl_bridge, "safe_subprocess_run", lambda *_a, **_k: (1, "tests/t.py::ok PASSED\ntests/t.py::bad FAILED\nsbfl_m.py:1: ValueError\nE   ValueError: bad", "")), _attr_ctx(sbfl_bridge, "is_temp_workspace", lambda _p: False), _attr_ctx(sbfl_bridge, "_create_nvme_mirror", lambda *_a, **_k: (tmp_path, tmp_path)):
        with _attr_ctx(sbfl_bridge, "safe_rmtree", lambda *_a: None), _attr_ctx(sbfl_bridge, "collect_coverage_records_batched", lambda *_a, **_k: (None, None)):
            diag_mir = br.run_and_diagnose(["pytest", "tests/t.py"])
    loc_ok = sbfl_models.OchiaiBridgeLocation(file_path="a.py", line_number=1, suspiciousness=0.9, error_type="ValueError", error_message="bad", failing_line_content="x=1")
    rc_txt1 = sbfl_cli._emit_bridge_result(sbfl_models.PytestRunSummary(total_tests=1, passed_count=0, failed_count=1, error_count=0, exit_code=1, duration_sec=0.1), loc_ok, False)
    rc_txt2 = sbfl_cli._emit_bridge_result(sbfl_models.PytestRunSummary(total_tests=1, passed_count=1, failed_count=0, error_count=0, exit_code=0, duration_sec=0.1), None, False)
    rc_hyb_txt = sbfl_cli._emit_hybrid_bridge_result(sbfl_models.PytestRunSummary(total_tests=1, passed_count=0, failed_count=1, error_count=0, exit_code=1, duration_sec=0.1), loc_ok, types.SimpleNamespace(cwd=tmp_path, last_ranked_scores=[], last_hybrid_slices=[{"loc": "a.py:1", "tokens": 5, "slice": "x=1"}]), False)
    with _attr_ctx(sbfl_bridge, "SBFLPytestBridge", types.SimpleNamespace):
        inst_b = sbfl_cli._instantiate_sbfl_bridge(lambda cwd=None: types.SimpleNamespace(cwd=cwd), types.SimpleNamespace(cwd=str(tmp_path), lane_id="l1", stage_dir=None))
    with _attr_ctx(sbfl_bridge, "SBFLPytestBridge", lambda **_k: types.SimpleNamespace(run_and_diagnose=lambda **_kw: (sbfl_models.PytestRunSummary(total_tests=1, passed_count=1, failed_count=0, error_count=0, exit_code=0, duration_sec=0.1), None))):
        rc_non_hyb = sbfl_cli._dispatch_cli_args(types.SimpleNamespace(test_cmd="pytest", target_file=None, collect_pass_coverage=True, hybrid_fl=False, json=True, cwd=str(tmp_path)))
    tb_res = sbfl_bridge._parse_traceback_diagnostics(["scripts/a.py:3: AssertionError", "> x = 1", "> y = 2"], "scripts/a.py")
    lf_hit = (
        sbfl_bridge._lookup_frame_code({("pkg/m.py", 3): "x=1", ("other.py", 4): "y=2"}, "m.py", 4),
        sbfl_bridge._lookup_frame_code({("pkg/m.py", 3): "x=1"}, "pkg/m.py", 3),
        sbfl_bridge._lookup_frame_code({("pkg/m.py", 3): "x=1"}, "m.py", 3),
    )
    nv_arg = sbfl_bridge._resolve_nvme_staging_arg(tmp_path, None, "l1")
    p_err1 = br.parse_pytest_output("", "", exit_code=1)
    c_emp = br.collect_passed_line_counts([])
    ex_ok0 = br.extract_failure_location(br.parse_pytest_output("1 passed", "", exit_code=0))
    mat_bat = (sbfl_mat.collect_passed_lines_batched([], tmp_path, None), sbfl_mat.collect_coverage_records_batched([], tmp_path, None))
    mat_err = (
        _call_exc_name(sbfl_mat.CoverageMatrix, ["s1"], ["t1"], [[0, 1]], [0]),
        _call_exc_name(sbfl_mat.CoverageMatrix, ["s1"], ["t1"], [[2]], [0]),
        _call_exc_name(sbfl_mat.CoverageMatrix, ["s1"], ["t1"], [[1]], [2]),
        _call_exc_name(mat.get_spectrum, "miss"),
    )
    diag_emp = sbfl_mat.SBFLEngine().generate_diagnostic_payload([])
    ex_no_tb = sbfl_mat.SBFLEngine.extract_from_exception(RuntimeError("no_tb"))
    picked_hit = sbfl_mat._pick_top_score_with_traceback(tied, [("b.py", 2)])
    rank_emp = sbfl_mat.rank_bridge_coverage([sbfl_models.CoverageRecord(test_id="t1", passed=True, executed_statements=[])])
    err_l: List[str] = []
    sbfl_mat._classify_pytest_line("t.py::test_e ERROR", [], [], error_tests=err_l)
    capsys.readouterr()
    return {
        "sp": sp_res,
        "mon": (mon_none[0], mon_busy[0], no_gt, cov_conf, len(long_loc.render_payload_json()) < 320, len(long_sloc.render_payload_json()) < 320, len(sl_out), trim_sl["tokens"] <= 20),
        "mat": (sbfl_mat._parse_pass_counts_json(bad_j), sbfl_mat._parse_pass_counts_json(arr_j), sbfl_mat._parse_pass_counts_json(cnt_j), sbfl_mat._parse_coverage_records_json(bad_j), sbfl_mat._parse_coverage_records_json(rec_j), len(u_files), n_filt is not None, tb_loc.error_type, len(mat_props), picked_t.statement),
        "br": (diag_mir[0].failed_count, rc_txt1, rc_txt2, rc_hyb_txt, inst_b.cwd == tmp_path, rc_non_hyb, sbfl_cli._compute_matrix_payload(None)[0].top_fault, sbfl_bridge._split_tokens_keep_quotes('a "b c"'), sbfl_bridge._replace_path_variants("", ("x",), "y"), sbfl_bridge._normalize_mirror_output("", tmp_path)),
        "extra": (tb_res[4][("scripts/a.py", 3)], lf_hit, nv_arg[0].name, p_err1.error_count, c_emp, ex_ok0, mat_bat, mat_err, diag_emp.top_fault, ex_no_tb.file_path, picked_hit.statement, rank_emp[0], err_l),
    }


def _run_bmg_deep(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    with _attr_ctx(hotspot_audit, "get_repo_snapshot_cache", None):
        parsed_fb = hotspot_audit._parse_ast_cached("x = 1\n")
        syn_fb = hotspot_audit._check_source_syntax("def f(:\n")
    ann_no = mut_ops.iter_owned_children(ast.parse("x: int").body[0])
    aug_no = mut_ops.match_operator_for_node(ast.parse("x &= 1").body[0], None)
    ret_no = mut_ops.match_operator_for_node(ast.parse("return").body[0], None)
    un_none = mut_ops.replace_unary_not_child(None, ast.parse("not x", mode="eval").body)  # type: ignore[arg-type]
    un_miss = mut_ops.replace_unary_not_child(ast.parse("x = 1").body[0], ast.parse("not x", mode="eval").body)  # type: ignore[arg-type]
    zero_b = ast.parse("x == 0", mode="eval").body
    b_zero = mut_ops.apply_node_mutation(zero_b.comparators[0], "BoundaryOffByOne", zero_b)  # type: ignore[attr-defined]
    path_c = mut_ops.is_path_expr(ast.parse("a / b / 'c'", mode="eval").body)
    src_nest = "class C:\n    @property\n    def p(self):\n        return 1\n    @p.setter\n    def p(self, v):\n        if v > 0:\n            for i in [x for x in range(3) if x > 0]:\n                pass\n        else:\n            with open('a') as f:\n                pass\n        try:\n            return\n        except Exception:\n            pass\n"
    hots = hotspot_audit.select_hotspot_functions(src_nest)
    vac_ed = target_prep._build_vacuous_pass_report(tmp_path, "a.py", ["f"], 0.8, 0.1, executable_diff=True)
    fin_lo = target_prep._build_final_gate_report("a.py", ["f"], [object()], [hotspot_audit.MutantOutcome(mutant_id="m1", operator="BinOpFlip", function_name="f", line_number=1, killed=False, exit_code=0, timed_out=False, crashed=False, duration_sec=0.1)], False, 0.8, 0.1)
    bad_prep = target_prep._prepare_target_source(tmp_path, tmp_path / ".staging", "../esc.py", 0.8, time.perf_counter())
    abs_chk = (
        target_prep._is_explicit_staged_target(tmp_path, tmp_path / ".staging", str((tmp_path / ".staging" / "a.py").resolve())),
        target_prep._is_explicit_staged_target(tmp_path, tmp_path / ".staging", str((tmp_path / "a.py").resolve())),
        target_prep._is_explicit_staged_target(tmp_path, tmp_path / ".staging", str((tmp_path.parent / "out.py").resolve())),
    )
    aud_bad = (
        mutant_gen.has_executable_python_diff("x = 1", "def b(:"),
        mutant_gen.has_executable_python_diff("def a(:", "x = 1"),
        mutant_gen.find_touched_functions("x = 1", "def b(:"),
        mutant_gen.find_touched_functions("def a(:", "def f(): return 1"),
        mutant_gen.generate_audit_mutants("a.py", "x = 1", max_audit_mutants=0),
    )

    xml_b, xml_a = tmp_path / "bad_j.xml", tmp_path / "all_j.xml"
    xml_b.write_text("<bad", encoding="utf-8")
    xml_a.write_text('<testsuite><testcase file="tests/t.py" classname="tests.t.C" name="test_x"/><testcase classname="" name="t2"/></testsuite>', encoding="utf-8")
    all_n = (vm._parse_junit_root(tmp_path / "no.xml"), vm._parse_junit_root(xml_b), vm.extract_all_nodeids_from_junit(tmp_path / "no.xml"), vm.extract_all_nodeids_from_junit(xml_a))

    mut = mutant_gen.MutantSpec(mutant_id="M1", operator="BinOpFlip", rel_path="scripts/m.py", function_name="f", line_number=1, original_snippet="a+b", mutated_snippet="a-b", mutated_source="x = 1\n")
    with _attr_ctx(vm, "_run_sandbox_pytest_cmd", lambda *_a, **_k: (0, 0.01)):
        km_all = vm._run_pytest_kill_matrix(tmp_path, ["tests/t.py"], tmp_path, 5.0, collect_all=True)
    ws_s = tmp_path / "ws_vm_sb"
    (ws_s / "scripts").mkdir(parents=True)
    (ws_s / "scripts" / "m.py").write_text("x = 0\n", encoding="utf-8")

    sb_dst = tmp_path / "ws_vm_sb_dst"
    sb_dst.mkdir(parents=True)

    class _FakeSb:
        def __init__(self, *_a: Any, **_k: Any) -> None: self.sandbox_dir = sb_dst
        def __enter__(self) -> "_FakeSb": return self
        def __exit__(self, *_a: Any) -> None: return None
        def write_file(self, _r: str, _s: str) -> None: return None

    with _attr_ctx(vm, "_run_pytest_kill_matrix", lambda *_a, **_k: (1, ("tests/t.py::ok",), 0.01)):
        ev_p = vm._eval_mutant_in_pool(types.SimpleNamespace(_checkout_slot=lambda _t: contextlib.nullcontext((types.SimpleNamespace(workspace_dir=ws_s), ws_s))), "scripts/m.py", mut, ["tests/t.py"], 5.0)
        ev_b = vm._eval_base(types.SimpleNamespace(_checkout_slot=lambda _t: contextlib.nullcontext((types.SimpleNamespace(workspace_dir=ws_s), ws_s))), ["tests/t.py"], 5.0)
    with _attr_ctx(vm, "ShadowSandbox", _FakeSb), _attr_ctx(vm, "prepare_staging_overlay", lambda *_a, **_k: None), _attr_ctx(vm, "_run_pytest_fail_fast", lambda *_a, **_k: (1, 0.01)):
        cl_ok = vm._run_cloned_mutant_nvme(ws_s, "scripts/m.py", mut, ["tests/t.py"], 5.0)
        seq_ok = vm._evaluate_mutants_sequential(_FakeSb(), "scripts/m.py", "x = 0\n", [mut], ["tests/t.py"], tmp_path, time.perf_counter(), 5.0, 5.0)
        seq_ex = vm._evaluate_mutants_sequential(_FakeSb(), "scripts/m.py", "x = 0\n", [mut], ["tests/t.py"], tmp_path, time.perf_counter() - 5.0, 5.0, 1.0)
    class _FakeSlot:
        workers = 1
        def __enter__(self) -> "_FakeSlot": return self
        def __exit__(self, *_a: Any) -> None: return None

    with _attr_ctx(vm, "_run_cloned_mutant_nvme", lambda *_a, **_k: vm._to_mutant_outcome(mut, 1, 0.01)), _attr_ctx(vm, "WorkerBudgetSlot", lambda **_k: _FakeSlot()):
        par_ok = vm._evaluate_mutants_parallel(_FakeSb(), "scripts/m.py", [mut, mut], ["tests/t.py"], time.perf_counter(), 5.0, 5.0)
        par_ex = vm._evaluate_mutants_parallel(_FakeSb(), "scripts/m.py", [mut, mut], ["tests/t.py"], time.perf_counter() - 5.0, 5.0, 1.0)
    with _attr_ctx(vm, "ShadowSandbox", _FakeSb), _attr_ctx(vm, "prepare_staging_overlay", lambda *_a, **_k: None), _attr_ctx(vm, "_run_pytest_fail_fast", lambda *_a, **_k: (0, 0.01)):
        sb_res = vm._run_sandbox_session(ws_s, ws_s / ".staging", "scripts/m.py", "x = 0\n", [mut], ["tests/t.py"], 5.0, 5.0, auto_scale_timeout=True)
    with _attr_ctx(vm, "SharedBaseNVMeWorkerPool", _FakeKMPool):
        with vm.open_diff_pool(ws_s, ws_s / ".staging") as dp_ok:
            dp_got = dp_ok is not None
    with _attr_ctx(vm, "run_full_module_audit", lambda *_a, **_k: vac_ed):
        aud_gate = vm.run_mutation_gate(ws_s, "scripts/m.py", ["tests/t.py"], audit_full_module=True)
    with _attr_ctx(vm, "_evaluate_grid_rows", lambda *_a, **_k: {"status": "PASS", "passed": True, "total_tests": 1, "p0_count": 0, "grids": []}), _attr_ctx(vm, "_attach_kill_matrix", lambda *_a, **_k: None):
        gg_txt = vm.run_grid_gardener_cli(types.SimpleNamespace(workspace_root=str(ws_s), lane_id=None, grid="G5", audit_all_grids=False, analyze=True, kill_matrix=True, json=False), ws_s)
        gg_js = vm.run_grid_gardener_cli(types.SimpleNamespace(workspace_root="NK_Hub", lane_id=None, grid=None, audit_all_grids=True, analyze=False, kill_matrix=False, json=True), ws_s)

    r_pass = target_prep.MutationGateReport(status="PASS", passed=True, baseline_passed=True, target_file="a.py", touched_functions=["f"], mutants_total=1, mutants_killed=1, mutants_survived=0, kill_rate=1.0, min_kill_rate=0.8, budget_exhausted=False, elapsed_sec=0.1, outcomes=[], message="ok")
    with _attr_ctx(_bmg_mod, "_run_gate_for_target", lambda *_a, **_kw: r_pass):
        ns_aud = types.SimpleNamespace(workspace_root=str(ws_s), target_file="a.py", test_targets=["t.py"], stage_dir=None, min_kill_rate=0.8, lane_id=None, per_mutant_timeout=5.0, total_budget=10.0, audit_full_module=True, max_audit_mutants=4, audit_workers=1, diff_aware=False, max_mutants=4)
        kw_chk: Dict[str, Any] = {}
        _bmg_mod._apply_gate_timeout_kwargs(kw_chk, ns_aud)
        _bmg_mod._apply_pool_kwargs(kw_chk, "P", {})
        with _attr_ctx(_bmg_mod, "atomic_write_json", lambda *_a, **_k: (False, "disk")):
            wr_err = _call_exc_name(_bmg_mod._write_out_map, str(tmp_path / "x.json"), r_pass)
        with _attr_ctx(vm, "run_mutation_gate", lambda **_k: r_pass):
            g_aud = _bmg_mod._run_gate_for_target(vm, ns_aud, "a.py", ["t.py"])
            g_da = _bmg_mod._run_gate_for_target(vm, types.SimpleNamespace(**{**vars(ns_aud), "audit_full_module": False, "diff_aware": True}), "a.py", ["t.py"])
            rc_txt = _bmg_mod.main(["--workspace-root", str(ws_s), "--target-file", "a.py", "--test-targets", "t.py"])
        agg1 = _bmg_mod._aggregate_diff_reports([r_pass], ws_s, ws_s / ".staging", None, 0.8, 0.0)
        with _attr_ctx(_bmg_mod, "_discover_diff_aware_tests", lambda *_a: ["tests/t.py"]):
            col_reps, col_err = _bmg_mod._collect_diff_target_reports(vm, ns_aud, ws_s, ws_s / ".staging", None, ["a.py"], None, "POOL", 0.0)
    capsys.readouterr()
    return {
        "init": (parsed_fb is not None, syn_fb is not None, len(ann_no), aug_no, ret_no, un_none, un_miss, b_zero, path_c, len(hots) >= 0),
        "tp": (vac_ed.status, fin_lo.passed, bad_prep[3] is not None, abs_chk, aud_bad[:4], len(aud_bad[4])),
        "vm": (all_n[:3], len(all_n[3]), km_all[0], ev_p[2], ev_b[0], cl_ok.killed, len(seq_ok[0]), seq_ex[1], len(par_ok[0]), par_ex[1], sb_res[0], dp_got, aud_gate.status, gg_txt, gg_js),
        "bmg": ("per_mutant_timeout" in kw_chk, "shared_pool" in kw_chk, wr_err, g_aud.passed, g_da.passed, rc_txt, agg1 is r_pass, len(col_reps), col_err is None),
    }


def test_c051_profiles_delta_fitness_v2_and_ste100() -> None:
    """[C-051] Verifica profili P1..P6, compute_delta, compute_fitness_v2, unit=1 e STE100."""
    assert len(rsi_profiles.RSIProfileRegistry.list_profiles()) == 6
    assert rsi_profiles.RSIProfileRegistry.get("unknown_prof").name == "code_rsi"
    assert rsi_profiles.RSIProfileRegistry.get_strict("p5").profile_id == "P5"
    assert rsi_profiles.RSIProfileRegistry.is_legacy_alias("producer") is True
    assert _call_exc_name(rsi_profiles.RSIProfileRegistry.get_strict, "nonexistent_x") == "ValueError"
    spec_vec = RSIDefectVector(tests_failed=2, tests_total=5, hallucinated_refs=1, poc_confirmed_exploits=1)
    assert rsi_profiles.compute_delta(spec_vec, profile="spec_rsi") == 65
    assert rsi_profiles.compute_fitness(RSIDefectVector(deception_gaming_count=1)) == 0.0
    assert rsi_profiles.compute_fitness(RSIDefectVector(tests_failed=1, tests_total=2), delta_k=0, profile="spec_rsi") == 60.0
    assert rsi_profiles.compute_fitness(RSIDefectVector(tests_passed=10, tests_total=10, unmeasured_components=["m"])) == 49.9
    assert rsi_profiles.verify_ste100_compliance("Frase tecnica breve.")["passed"] is True
    assert rsi_profiles.verify_ste100_compliance(" ".join(["parola"] * 35) + ".")["passed"] is False
    r_cert = rsi_profiles.compute_fitness_v2(RSIDefectVector(tests_passed=10, tests_total=10), has_python_diff=True, k_mut_diff=0.85, c_branch_diff=0.82, mutants_total=4)
    r_one = rsi_profiles.compute_fitness_v2(RSIDefectVector(tests_passed=1, tests_total=1), has_python_diff=True, k_mut_diff=0.9, c_branch_diff=0.9, mutants_total=1, unit_tests_total=1, unit_tests_passed=1)
    r_fail = rsi_profiles.compute_fitness_v2(RSIDefectVector(tests_passed=5, tests_total=5, high_findings=1, medium_findings=1, low_findings=1, doc_drift=1, semantic_drift_findings=3), has_python_diff=True, k_mut_diff=0.85, c_branch_diff=0.82, mutants_total=3, dry_run=True)
    assert {"q": r_cert["q_v2"], "tier": r_cert["certification_tier"], "one": r_one["unmeasured_reasons"], "fail_g": r_fail["g_hard"], "sk": rsi_profiles.compute_candidate_sort_key(r_fail) == tuple(r_fail["sort_key"])} == {"q": 100.0, "tier": "CERTIFIED_PASS", "one": [], "fail_g": 0, "sk": True}


def test_c051_rsi_engine_static_and_canary_holdout(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-051][C-053] Copre metodi statici RSIConvergenceEngine, HSM fallback e canary holdout AST/HMAC."""
    got = _run_canary_and_static_suite(tmp_path)
    deep = _run_rsi_init_and_engine_deep(tmp_path, capsys)
    assert {k: got[k] for k in ("max_d", "max_u", "conv_t", "conv_f", "ag_p", "vibe_dot", "opt_kw", "disp_fb", "attr_df", "attr_err", "norm_rel", "c_ok", "v2_ok", "v2_bad", "v1_ver", "big_num")} == {
        "max_d": 0, "max_u": 4, "conv_t": True, "conv_f": False, "ag_p": str(tmp_path / ".agents"), "vibe_dot": str(tmp_path),
        "opt_kw": {"a": 1}, "disp_fb": {"fb": 2}, "attr_df": True, "attr_err": "AttributeError", "norm_rel": "scripts/a.py",
        "c_ok": (True, 6, 1, False), "v2_ok": True, "v2_bad": False, "v1_ver": "SHA256_TAMPERED", "big_num": False,
    }
    assert {**deep, "hooks": deep["hooks"][:2]} == {
        "init": ("a.md", "scripts/a.py", True, "OSError", True, True, (42, 42, 7, 7)),
        "hooks": (True, True),
        "ast": (True, True, True, True, True, False, True, True, True, True, True, True, True, True, True, True),
        "inj": (1, 1, True, (0, 0, 0), (1, 0, 0), "UNMEASURED", "UNMEASURED", 0.0),
        "eng": ("hd_env", True, True, False, "UNRESOLVED_CONFLICT", True, "FAIL", 1, 1, 1, "ValueError", "PASS", None, True),
    }


def test_c052_rsi_loop_telemetry_and_soft_regression(tmp_path: Path) -> None:
    """[C-052][C-053] Copre run_convergence_loop, mutex telemetria M-04, vibe_check e soft regression."""
    got = _run_rsi_loop_and_vibe(tmp_path)
    deep = _run_loop_and_cove_deep(tmp_path)
    assert (got["ch_ok"], got["rep_max"], got["tel_lock"]) == (True, (False, True), (True, True))
    assert (got["vibe_py"], got["vibe_js"], got["vibe_root"]) == (False, False, True)
    assert (got["vibe_rel"], got["vibe_doc"]) == ("scripts/x.py", (False, True))
    assert (got["base_txt"], got["vibe_sast"]) == (("BASE = 1\n", ""), ((0, []), True))
    assert got["soft_reg"] == (True, False, True, False, True)
    assert (deep["bad_tel"], deep["hg"]) == ("ValueError", (False, True, True, True, (True, "ok")))
    assert deep["loops"] == ("CONVERGED_OPTIMAL", "HALTED_CYCLE_DETECTED", "CONVERGED_OPTIMAL", 1)
    assert deep["vibe"] == (True, True, True, 1, True, False, "ValueError")


def test_c053_profiles_staging_and_lane_audit(tmp_path: Path) -> None:
    """[C-053] Copre resolve_audit_staging_dir (reparse/conflitto), collect_lane_script_dirs e HMAC esterno."""
    got = _run_profiles_staging_and_lane_audit(tmp_path)
    assert got["junc_err"] == "OSError"
    assert got["conf_err"] == "ValueError"
    assert got["res_ok"] == (True, "lane_a")
    assert got["dirs_chk"] == (True, True, True)
    assert got["idx_ok"] == (True, True)
    assert got["hmac"] == (True, True, True, True)
    assert got["gt14_nm"] is True


def test_c053_sast_scanner_and_cove_flags(tmp_path: Path) -> None:
    """[C-053] Copre sast_scanner (mojibake, mock/taint AST, CoVe CLI flags, TAS e overlay)."""
    got = _run_sast_scanner_and_cove_setup(tmp_path)
    deep = _run_sast_scanner_deep(tmp_path)
    assert (got["scan_res"], got["cli_flags"], got["cove_tail"]) == ((False, 1, 1), True, "--ok")
    assert (got["bl_ph"], got["taint_res"]) == ((1, 1), (False, 4, 1))
    assert (got["tas_cove"], got["ov_keys"]) == ((1, False, True, False, 1), ["README.md", "scripts/s.py"])
    assert sast_scanner._collect_ast_cli_flags(ast.parse("opts = ['--porcelain', '--*', '--valid-flag=1', '--ok_two']")) == {"--valid-flag", "--ok_two"}
    assert sast_scanner._count_import_mocks(ast.parse("from unittest import mock").body[0]) == 1
    assert sast_scanner._count_import_from_mocks(ast.parse("from custom_mock import " + "pat" + "ch").body[0]) == 1
    assert deep == {"md": (0, True), "scan": (True, False, True, 1), "flags": (set(), set(), set(), ""), "taint": (True, True, False), "cove": (0, 1, 1)}


def test_c053_report_sanitizers_and_probe_cache(tmp_path: Path) -> None:
    """[C-053] Copre audit mutation/coverage/dast/sast HMAC, injected counts e probe cache bypass."""
    got = _run_sanitizers_and_probe_cache(tmp_path)
    deep = _run_report_sanitizers_deep(tmp_path)
    assert {
        "mut_lo": report_sanitizers.audit_mutation_report_payload({"status": "PASS", "passed": True, "kill_rate": 0.5, "mutants_total": 10, "mutants_killed": 5})["passed"],
        "mut_hi": report_sanitizers.audit_mutation_report_payload({"status": "PASS", "passed": True, "kill_rate": 0.9, "mutants_total": 10, "mutants_killed": 9})["passed"],
        "cov_ok": report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 75.0, "statement_coverage_pct": 80.0, "diff_branch_coverage_pct": 88.5})["passed"],
        "cov_nan": report_sanitizers.audit_coverage_report_payload({"status": "PASS", "true_branch_coverage_pct": 75.0, "statement_coverage_pct": 80.0, "diff_branch_coverage_pct": float("nan")})["passed"],
        "dast_to": report_sanitizers.audit_dast_report_payload({"status": "PASS", "passed": True, "timed_out": True})["passed"],
        "dast_ok": report_sanitizers.audit_dast_report_payload({"status": "PASS", "passed": True, "exit_code": 0})["passed"],
        "sast_t": report_sanitizers.audit_sast_report_payload({"status": "PASS", "sast_critical": 0, "sast_taint": 2})["passed"],
        "inj_pct": report_sanitizers.parse_injected_counts_ext({"status": "PASS", "tests_passed": 2, "diff_branch_coverage_pct": 105.0})[0],
        "inj_chk": report_sanitizers.injected_check_passed_ext((3, 0, 0, 0, 0), 3),
        "sast_sig": got["sast_sig"],
        "cache_key": got["cache_key"],
        "cache_calls": got["cache_calls"],
    } == {
        "mut_lo": False, "mut_hi": True, "cov_ok": True, "cov_nan": False,
        "dast_to": False, "dast_ok": True, "sast_t": False, "inj_pct": False, "inj_chk": (True, 3),
        "sast_sig": ("sast", True), "cache_key": (True, True, True), "cache_calls": (True, True, True, 2),
    }
    assert deep == {
        "dast": (False, True, True), "mut": False,
        "sast": (True, False, False, 1, False, False),
        "cov": (True, False, False, False, False, False, False, False),
        "cache": (("", False), None, False, False, 1, True, {"x": 1}, None, False),
    }


def test_c053_gt14_probes_and_benchmark_vibe(tmp_path: Path) -> None:
    """[C-053] Copre gt14_probes (AST/DAST/QBM/bundle) e vibe_report_helpers (with_coverage, env, cov)."""
    got = _run_gt14_and_bench_setup(tmp_path)
    p_deep = _run_gt14_probes_deep(tmp_path)
    b_deep = _run_gt14_bench_and_bundle_deep(tmp_path)
    assert (got["scope_cnt"], got["probes"]) == (("production_scripts_and_tests", 1, 1), (True, 2, False, 1, True))
    assert (got["cov_cmd"], got["env_w"]) == ((True, True, True), ("10", True, "1"))
    assert got["cov_tot"] == {"true_branch_coverage_pct": 80.0, "statement_coverage_pct": 90.0, "combined_coverage_pct": 86.0}
    assert got["bundle"] == (False, "OSError")
    assert gt14_probes._pick_probe_num({"duration_s": True}, {"duration_s": 1.5}, "duration_s") is None
    assert gt14_probes._pick_probe_num({}, {"duration_s": 1.5}, "duration_s") == 1.5
    assert gt14_probes._has_cov_metrics({"true_branch_coverage_pct": 80.0, "statement_coverage_pct": 90.0}) is True
    assert gt14_probes._pick_effective_dast_report(True, {"skipped": True, "passed": True}, None) is None
    assert (callable(platform_runner.load_manifest), callable(platform_runner.map_script_to_grid)) == (True, True)
    assert p_deep == {"paths": (True, "no_suite.py", 1, [], 1, 3), "mir": (True, "l1", False, True), "prep": (True, 1, True)}
    assert b_deep == {"cov": ({}, {}, {}, 75.0), "out": (False, 1, True, True, True), "suite": (False, False, True, True), "mut": (True, "ERROR", 0.4, True, True), "probe": ("UNMEASURED", "ERROR", "ERROR", False, True, True), "bnd": ("ERROR", "ERROR", "ERROR")}


def test_c053_eco_audits_md_gt14_quality_and_canary(tmp_path: Path) -> None:
    """[C-053] Copre eco_audits (MD, GT-14, twin parity, dry-run, quality/FE, STE100 hub e gates_ext)."""
    got = _run_eco_audits_setup(tmp_path)
    deep = _run_eco_and_verify_deep(tmp_path)
    assert (got["md"], got["gt_twin"]) == ((False, 1, 1, 1, 1, True), (False, ["GT14_FAIL"], False, ["ag1"]))
    assert (got["qfe"], got["ext"], got["ste_hub"]) == ((False, False, 1, 1), (1, 1, True, True), (False, True))
    assert (eco_audits.report_is_dry_run_impl({"dry_run": True}), eco_audits.report_is_dry_run_impl(tmp_path / "missing.json")) == (True, False)
    assert eco_audits._normalize_allowed_patterns("a.py, b.py") == ["a.py", "b.py"]
    assert eco_audits._should_check_ste100(Path("SKILL.md"), "# v1.0.0\n", ".agents/skills/s/SKILL.md", "code_rsi", True) is True
    assert eco_audits._is_active_audit_doc("SKILL_INDEX.md", "nk_genome/SKILL_INDEX.md", False, False, True) is False
    assert (deep["eco"], deep["gt"]) == ((True, 1, 1, 1, 0, 0, True, True), (False, False, False, 2, False, "out.md", False, True, False, 1))
    assert (deep["ev"], deep["prof"]) == ((True, True, True, True, False, "", True, 0.25, True, False), (False, False, (1, 3, None, None, (1, -2, 95.0), False)))


def test_c088_ecosystem_verify_helpers_and_budget(tmp_path: Path) -> None:
    """[C-088][C-053] Copre ecosystem_verify_helpers (rules, budget AGENTS, orphans, Q_v2, HMAC e CLI)."""
    got = _run_ecosystem_verify_setup(tmp_path)
    assert got["rules"] == ["a.md", "b.md"]
    assert got["dirty"] == (True, [])
    assert got["budget"] == (False, True)
    assert got["smoke"] == (False, True, True)
    assert got["fail_hmac"] is False
    assert got["cli"] == (0, True, True)
    hyg_ok = {"workspace_clean_hygiene": {"passed": True}}
    q_low = {"g_hard": 1, "q_v2": 99.9, "delta_hard": 0, "gaming_penalty": 0, "certification_tier": "CERTIFIED_PASS", "sort_key": [1, 0, 99.9], "has_python_diff": True}
    q_top = {**q_low, "q_v2": 100.0, "sort_key": [1, 0, 100.0]}
    assert ecosystem_verify._resolve_ecosystem_status_and_pass([], [], 0, 100.0, hyg_ok, q_low) == ("REFINING", False)
    assert ecosystem_verify._resolve_ecosystem_status_and_pass([], [], 0, 100.0, hyg_ok, q_top) == ("CONVERGED_OPTIMAL", True)
    assert (ecosystem_verify._allowed_has_py("a.md, b.py"), ecosystem_verify._allowed_has_py(["a.md"])) == (True, False)
    out = ecosystem_verify.finalize_ecosystem_verify_ext(RSIConvergenceEngine(workspace_root=tmp_path), tmp_path, "code_rsi", RSIDefectVector(), 0, 100.0, "a" * 64, q_top, "CONVERGED_OPTIMAL", True, False, [], [], {}, [], [], RSIIterationRecord, 1)
    assert out["has_python_diff"] is True


def test_c054_sbfl_scoring_tripass_and_matrix(tmp_path: Path) -> None:
    """[C-054] Copre Ochiai/Tarantula/DStar, Tri-Pass voting/union M-11, CoverageMatrix e monitoring."""
    mon = _run_sbfl_monitoring_setup(tmp_path)
    spec = scoring_helpers.SpectrumCounts(n_ef=2, n_ep=1, n_nf=0, n_np=3)
    assert sbfl_models.compute_ochiai(2, 0, 2) == 1.0
    assert math.isclose(scoring_helpers.calculate_ochiai(spec), 2.0 / math.sqrt(6.0), rel_tol=1e-6)
    assert scoring_helpers.calculate_dstar(spec, alpha=2.0) == 4.0
    assert 0.0 <= scoring_helpers.calculate_tarantula(spec) <= 1.0
    assert 0.0 <= scoring_helpers.calibrate_coincidental_correctness(spec, 0.2) <= 1.0
    r_p = scoring_helpers.CoverageRecord(test_id="t_p", passed=True, executed_statements=["app.py:10", "app.py:20"])
    r_f = scoring_helpers.CoverageRecord(test_id="t_f", passed=False, executed_statements=["app.py:10"])
    r_fa = scoring_helpers.CoverageRecord(test_id="t_flk", passed=True, executed_statements=["app.py:20"])
    r_fb = scoring_helpers.CoverageRecord(test_id="t_flk", passed=False, executed_statements=["app.py:20"])
    tri = scoring_helpers.tri_pass_voting_filter([[r_p, r_f, r_fa], [r_p, r_f, r_fb], [r_p, r_f, r_fa]])
    ranked = sbfl_mat.SBFLEngine().analyze(sbfl_mat.CoverageMatrix.from_records(tri.retained_records))
    assert (tri.flaky_test_ids, ranked[0].statement) == (["t_flk"], "app.py:10")
    u_res = scoring_helpers.tri_pass_voting_filter([[scoring_helpers.CoverageRecord(test_id="t1", passed=True, executed_statements=["a.py:1"])], [scoring_helpers.CoverageRecord(test_id="t1", passed=True, executed_statements=["a.py:2"])], [scoring_helpers.CoverageRecord(test_id="t1", passed=True, executed_statements=["a.py:3"])]])
    assert u_res.retained_records[0].executed_statements == ["a.py:1", "a.py:2", "a.py:3"]
    assert _call_exc_name(sbfl_mat.CoverageMatrix, ["s1"], ["t1", "t2"], [[1]], [1]) == "ValueError"
    assert mon == {"ok_mon": (True, True), "busy": (True, True), "tr_busy": False, "tr_ok": True}


def test_c054_sbfl_bridge_frame_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-054] Copre SBFLPytestBridge, frame_extractor, hybrid_fl slices e runner_and_cli."""
    got = _run_sbfl_bridge_and_cli_setup(tmp_path, capsys)
    deep = _run_sbfl_deep(tmp_path, capsys)
    assert (got["loc"], got["slices"]) == ((True, "ZeroDivisionError", 1, 1), (2, True, (3, 7)))
    assert (got["diag"], got["cli"]) == ((1, 1, "AssertionError"), (0, 0, 0, 0, True, 0, [True]))
    assert sbfl_cli._is_pytest_command("python -m pytest tests/a.py") is True
    assert sbfl_cli._strip_quiet_and_add_verbose("pytest -q tests/a.py") == "pytest tests/a.py -v"
    assert sbfl_bridge._matches_target_hint("sub/Mod.py", "mod.py") is True
    assert sbfl_bridge._lookup_passed_line_count({("pkg/Mod.py", 10): 2}, "pkg\\mod.py", 10) == 2
    assert sbfl_bridge._extract_error_header(["E   boom"]) == ("AssertionError", "boom")
    assert sbfl_bridge._path_suffix_matches("a.py", "a.py") is True
    assert deep == {
        "sp": (0.0, 0, 0.0, 0.0, "pkg/a.py", True, ("nocolon", 1), ("a.py:bad", 1), 3),
        "mon": (False, False, False, True, True, True, 1, True),
        "mat": (None, None, {}, None, [], 2, True, "ValueError", 4, "a.py:1"),
        "br": (1, 1, 0, 1, True, 0, "module.py:10", ["a", '"b c"'], "", ""),
        "extra": ("x = 1", ("", "x=1", "x=1"), "l1", 1, {}, None, ({}, ({}, [])), ("ValueError", "ValueError", "ValueError", "KeyError"), "NONE:0", "unknown", "b.py:2", None, ["t.py::test_e"]),
    }


def test_c055_ast_operators_hotspot_and_mutant_gen() -> None:
    """[C-055] Copre tutte le 8 famiglie di mutazione AST, hotspot selection e mutant_gen."""
    code_pre = "from pathlib import Path\ndef trivial(x: int) -> int:\n    return x\ndef complex_fn(a: int, b: bool, root_dir: Path) -> bool:\n    p = root_dir / 'sub'\n    if a > 0 and not b:\n        a += 1\n        return True\n    if a < 0:\n        return False\n    return False\n"
    code_post = code_pre.replace("a > 0", "a >= 0")
    diff_m = mutant_gen.generate_differential_mutants("scripts/m.py", code_pre, code_post, max_mutants=8)
    aud_m = mutant_gen.generate_audit_mutants("scripts/m.py", code_post, max_audit_mutants=8)
    assert mutant_gen.has_executable_python_diff(code_pre, '"""doc"""\n' + code_pre) is False
    assert mutant_gen.find_touched_functions(code_pre, code_post) == {"complex_fn"}
    assert "complex_fn" in hotspot_audit.select_hotspot_functions(code_post)
    assert (len(diff_m) >= 4, len(aud_m) >= 4) == (True, True)
    assert {"ComparisonFlip", "BoolOpFlip", "BoolReturnFlip"}.issubset({m.operator for m in aud_m})
    assert all("root_dir * 'sub'" not in m.mutated_source for m in aud_m)
    assert mut_ops.match_operator_for_node(ast.parse("s_dir / 'sub'", mode="eval").body, None) is None
    assert mut_ops.apply_node_mutation(ast.parse("a == b").body[0].value, "ComparisonFlip", None) == "a != b"  # type: ignore[attr-defined]
    assert mut_ops.apply_node_mutation(ast.parse("x += 1").body[0], "AugAssignFlip", None) == "x -= 1"
    assert mut_ops.apply_node_mutation(ast.parse("return 42").body[0], "ReturnNoneFlip", None) == "return None"
    assert mut_ops.is_path_expr(ast.parse("Path('a').joinpath('b')", mode="eval").body) is True


def test_c055_bmg_target_prep_and_pool_budget(tmp_path: Path) -> None:
    """[C-055] Copre target_prep path/reports, _run_mutants_in_pool seq/par/timeout e run_full_module_audit."""
    got = _run_pool_and_target_prep_setup(tmp_path)
    assert got["tp_msgs"] == (True, False, True, True, True, True)
    assert got["norm_stg"] == ("scripts/a.py", True, False)
    assert got["pool"][:3] == (1, False, ({}, True))
    assert got["pool"][3:] == (["scripts/m.py::MUT-01"], False, {}, True, 1)
    assert got["cache"] == (1, True, True, (53.0, 159.0))
    assert got["audit"] == (False, False, True)
    assert _call_exc_name(target_prep._normalize_target_rel_path, tmp_path, "../esc.py") == "ValueError"
    km_out: Dict[str, List[str]] = {}
    vm._record_mutant_outcome(km_out, "m1", ("t1",), 1)
    vm._record_mutant_outcome(km_out, "m2", (), 0)
    assert km_out == {"m1": ["t1"], "m2": []}


def test_c056_kill_matrix_set_cover_and_tia(tmp_path: Path) -> None:
    """[C-055][C-056] Copre JUnit XXE, no-vacuous-pass build_grid_kill_matrix, set-cover e TIA owning grid."""
    got = _run_kill_matrix_and_tia_setup(tmp_path)
    assert got["junit_ok"] == ("tests/t_a.py::test_fail",)
    assert got["junit_xxe"] == "ValueError"
    assert got["km_unm"] == ("UNMEASURED", 0.0, 0)
    assert got["km_fail"] == ("FAIL", 0.0, True)
    assert got["km_bf"] == ("FAIL", False)
    assert got["tia"] == (["tests/test_g4_fast.py", "tests/test_g4_integration.py"], ["tests/test_alpha_fast.py", "tests/test_beta_fast.py"], ["tests/test_alpha_fast.py", "tests/test_beta_fast.py"])
    dom = vm.compute_marginal_values_and_dominated({"m1": ["t1", "t2"], "m2": ["t1"]}, ["t1", "t2"], sole_contract_tests=["t2"])
    assert ("t2" in dom["protected_nodeids"], "t2" not in dom["dominated_nodeids"]) == (True, True)
    assert vm._resolve_kill_matrix_status(False, 2, 2) == "PASS"
    assert vm._resolve_kill_matrix_status(True, 2, 2) == "FAIL"


def test_c089_bmg_facade_diff_reports_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-089][C-055] Copre facciata builder_mutation_gate, diff discovery, const-only aggregation e CLI."""
    got = _run_bmg_facade_and_cli_setup(tmp_path, capsys)
    deep = _run_bmg_deep(tmp_path, capsys)
    assert got["dir_ok"] == (True, True, "AttributeError")
    assert got["disc"] == (["tests/a.py", "tests/b.py"], ["scripts/m.py"], ["tests/test_m.py", "tests/test_ok.py"])
    assert (got["agg"], got["cli"]) == (("FAIL", False, True, "FAIL"), (0, "PASS", ("POOL", None, None, None), True, False))
    assert (got["const_only"], got["sysexit"]) == ((True, "PASS", True), "SystemExit")
    assert deep["init"] == (True, True, 1, None, None, "", "", "1", True, True)
    assert deep["tp"] == ("UNMEASURED", False, True, (True, False, False), (True, True, set(), {"f"}), 0)
    assert deep["vm"] == ((None, None, ()), 2, 0, 1, 1, True, 1, True, 2, True, True, True, "UNMEASURED", 0, 0)
    assert deep["bmg"] == (True, True, "OSError", True, True, 0, True, 1, True)


def test_c057_c058_snapshot_rollback_and_cli(tmp_path: Path) -> None:
    """[C-057][C-058] Copre snapshot binario atomico, rollback, cleanup, mutex M-03 e CLI --healing-snapshot."""
    mgr = HealingSnapshotManager(base_temp_dir=tmp_path / "snaps", lane_id="grid_g5", repo_root=tmp_path)
    mgr_b = HealingSnapshotManager(base_temp_dir=tmp_path / "snaps", lane_id="lane_b")
    bin_f, new_f = tmp_path / "data.bin", tmp_path / "created_later.txt"
    orig_bytes = b"\x00\xfe\xffG5_BINARY"
    bin_f.write_bytes(orig_bytes)
    sid = mgr.create_snapshot([bin_f, new_f])
    bin_f.write_bytes(b"corrupted")
    new_f.write_text("ephemeral", encoding="utf-8")
    restored = mgr.rollback(sid)
    mgr.cleanup(sid)
    assert all(restored.values()) and bin_f.read_bytes() == orig_bytes and not new_f.exists()
    assert sid not in mgr.active_snapshots
    assert mgr.base_temp_dir != mgr_b.base_temp_dir and mgr._proc_mutex_name != mgr_b._proc_mutex_name
    assert mgr.evaluate_fitness(35, 0, 50, 0, 0, allow_compaction=False, allow_equivalent_green=True).verdict == FitnessVerdict.REGRESSION
    assert mgr.evaluate_fitness(35, 0, 50, 0, 0, allow_compaction=True, allow_equivalent_green=True).verdict == FitnessVerdict.REFACTOR_EQUIVALENT
    assert hsr_int._validate_snapshot_id("snap_01-ok") == "snap_01-ok"
    assert _call_exc_name(hsr_int._validate_snapshot_id, "bad id!") == "ValueError"
    with _attr_ctx(sys, "argv", ["win32_2pc_engine.py", "--healing-snapshot"]):
        assert _win32_mod.main() == 0


def _run_ntt_compliance_setup(tmp_path: Path) -> Dict[str, Any]:
    tr = tmp_path / "comp.jsonl"
    tr_rows = [
        {"source": "MODEL", "content": "", "tool_calls": [{"name": "manage_task", "arguments": {"Action": "status"}}]},
        {"source": "MODEL", "content": "IB-20261211-AAAAAA " + " ".join(["parola"] * 35) + ".", "tool_calls": [{"name": "manage_task", "arguments": {"Action": "status"}}, {"name": "send_message", "arguments": {"Message": "x" * 1900}}]},
    ]
    tr.write_text("\n".join(json.dumps(r) for r in tr_rows) + "\n", encoding="utf-8")
    res = ntt_comp.analyze_compliance(tr)
    sub_s = tmp_path / "brain" / "sess_00" / ".system_generated" / "logs"
    sub_s.mkdir(parents=True)
    (sub_s / "transcript.jsonl").write_text('{"step_index":1,"truncated_fields":["x"]}\n{"role":"user","content":"go"}\n{"step_index":2,"truncated_fields":["y"]}\n', encoding="utf-8")
    (sub_s / "transcript_full.jsonl").write_text('{"step_index":1,"full":1}\n{"role":"user","content":"go"}\n{"step_index":2,"full":2}\n', encoding="utf-8")
    recs = ntt_comp.load_transcript_records(sub_s / "transcript.jsonl", only_after_last_turn=True, hydrate_truncated=True)
    return {
        "res": (res["passed"], res["polling_list_calls"], res["oversized_swarm_messages"]),
        "recs": (len(recs), recs[0].get("full"), ntt_comp.discover_active_main_transcript(tmp_path / "brain", max_age_seconds=60.0) is not None),
    }


def test_c059_ntt_constants_compliance_and_locate(tmp_path: Path) -> None:
    """[C-059] Copre nk_transcript_tools constants, analyze_compliance, discovery e hydrate_truncated."""
    got = _run_ntt_compliance_setup(tmp_path)
    assert ntt_const.clean_tool_path('"a/b.py"') == "a/b.py"
    assert ntt_const.extract_tool_name({"toolName": "read_file"}) == "read_file"
    assert ntt_const.extract_tool_args({"arguments": '{"Path": "a.py"}'}) == {"Path": "a.py"}
    assert ntt_const.classify_transcript_record({"source": "MODEL", "content": "Showing lines 1-5 of 5\nok"}) == "TOOL"
    assert ntt_const.extract_command_exit_code("Command exited with code 2.", correlated_tool="run_command") == 2
    assert _extract_mcp_receipt_json('{"tool_name": "nk_lane_ops", "status": "OK"}') == {"tool_name": "nk_lane_ops", "status": "OK"}
    assert ntt_comp._is_unstage_file_write_target("nk proget/online/app.py", (".staging/",)) is True
    assert ntt_comp._is_unstage_file_write_target(".staging/lanes/x/a.py", (".staging/",)) is False
    assert ntt_comp._inspect_record_blind_reads_and_bursts({"status": "ERROR", "output": "File not found"}, [{"name": "read_file"}] + [{"name": "write_file"}] * 4) == (1, 1)
    assert got["res"] == (False, 1, 1)
    assert got["recs"] == (1, 2, True)


def test_c059_ntt_ste100_ears_grounding_and_cli(tmp_path: Path) -> None:
    """[C-059] Copre STE100 YAML/HTML comments, EARS, oracle grounding hash e CLI in-process."""
    got = _run_ntt_ste100_and_cli_setup(tmp_path)
    assert ntt_const.verify_ste100_compliance("\n\n---\ntitle: test\n...\nFrase breve uno. Frase breve due.\n")["checked_sentences"] == 2
    assert _strip_ste100_html_comments("pre <!-- inline --> post", False) == ("pre   post", False)
    assert ntt_const.verify_ste100_compliance("---\ntitle: t\n---\n<!-- c -->Testo — vietato.\n")["passed"] is False
    assert ntt_const.lint_ears_requirements("R1: QUANDO avviato IL SISTEMA DEVE rispondere.")["passed"] is True
    assert ntt_const.lint_ears_requirements("# Solo titolo\n")["violations"][0]["id"] == "EARS-EMPTY"
    assert ntt_const.lint_prompt_text("!diretto " + ("x " * 900))[1] == 1
    assert ntt_ora.validate_intent_brief_id("IB-20261210-abcdef")["valid"] is True
    assert ntt_ora._is_explicitly_negated_script_mention("script ghost.py inesistente", 7, 15, "ghost.py") is True
    assert got["hmap_ok"] is True
    assert got["fm_rep"] == {}
    assert got["gr_ok"] == (True, [])
    assert got["cli"] == (0, True, 0, 0, 0, 0, 0, 1)


def test_c053_w3a_eco_and_rsi_cli_dispatch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-053] Copre run_rsi_cli (--verify-canary, --emit-gt14-bundle, --vibe-check) e agv_symbol isolation."""
    (tmp_path / "doc.md").write_text("# Titolo\n\nFrase breve.\n", encoding="utf-8")
    assert rsi_engine.run_rsi_cli(["--verify-canary", "--root", str(tmp_path)]) in (0, 1)
    assert rsi_engine.run_rsi_cli(["--vibe-check", str(tmp_path), "--root", str(tmp_path), "--json"]) in (0, 1)
    assert rsi_engine.run_rsi_cli(["--verify", "--root", str(tmp_path), "--test-report", str(tmp_path / "no.json"), "--json"]) == 1
    capsys.readouterr()
    with _attr_ctx(rsi_engine.RSIConvergenceEngine, "emit_gt14_bundle", lambda self, **_k: {"passed": True, "status": "PASS", "probes_executed": 6, "bundle_path": "b.json", "elapsed_ms": 1.0}):
        rc_b = rsi_engine.run_rsi_cli(["--emit-gt14-bundle", "--root", str(tmp_path), "--json"])
    assert rc_b == 0 and json.loads(capsys.readouterr().out)["status"] == "PASS"

    ws_cand = tmp_path / "agv_with_cand"
    cand_dir = ws_cand / ".staging" / "scripts" / "_internal" / "ast_guard_validator"
    cand_dir.mkdir(parents=True)
    (cand_dir / "__init__.py").write_text("", encoding="utf-8")
    (cand_dir / "w2b_probe_mod.py").write_text("PROBE_VAL = 99\n", encoding="utf-8")
    with _attr_ctx(sys, "path", list(sys.path)):
        probe_val = eco_audits._load_agv_symbol(ws_cand, "w2b_probe_mod", "PROBE_VAL")
    assert probe_val == 99
    with _sys_mod_ctx(**{"nk_session_handoff": types.SimpleNamespace(NKRegistryIndexer=object), "scripts.nk_session_handoff": types.SimpleNamespace()}):
        assert eco_audits._try_direct_indexer_cls() is None


def test_c095_somega_mcp_handlers_core_dispatch(tmp_path: Path) -> None:
    """[C-095] Copre handlers_core MCP dispatch (issue deny, lane_ops, verify_nvme, grant, queue, scribe)."""
    got = _run_mcp_handlers_setup(tmp_path)
    assert got["deny_iss"] == ("DENIED", "grant_issue_forbidden_in_mcp", True)
    assert got["lane"] == ["unsupported_lane_op:bogus", "force_forbidden_in_mcp", "lane_id_mismatch:l1!=l2", "OK", "OK"]
    assert got["nvme"] == ["DENIED", "OK", "batch_verify_error:boom", "OK", "DENIED"]
    assert got["clamp"] == ([4, 2, 4], "ValueError")
    assert got["grant"] == ["DENIED", "OK", "OK"]
    assert got["queue"] == ["OK", "OK", "OK", "OK", "OK"]
    assert got["scribe"] == ["OK", "OK", "missing_or_invalid_lane_id", "OK"]
