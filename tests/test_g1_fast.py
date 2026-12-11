# -*- coding: utf-8 -*-
"""
Suite fast Grid G1 Zero-Mock per Win32 2PC Engine, Governance Auth, Lock Refreeze, MCP Broker, Mission Hub & Tensor-RSI.
Modulo: tests/test_g1_fast.py (C-011..C-020, C-073, C-074, C-077, C-080, C-081).
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path
from typing import Any, Callable, Dict

import pytest

from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest
from _internal.nk_common.paths import is_nk_proget_online_path, strip_rel_dot_prefix
from _internal import tensor_rsi as tr_auth, tensor_rsi as tr_par
from _internal.tensor_rsi import (
    co_executor as tr_ce,
    cold_warm_bandit as tr_cwb,
    materializer as tr_mat,
    oracle_bridge as tr_ob,
    cold_warm_bandit as tr_pol,
    schemas as tr_sch,
    co_executor as tr_sh,
)
from _internal import win32_2pc_engine as w2_eng, win32_2pc_engine as w2_wal
from _internal.win32_2pc_engine import (
    canary_preswap as w2_sg,
    commit_train_orchestrator as w2_cto,
    delta_regate as w2_dr,
    governance_auth as gov_auth,
    journal as w2_jrn,
    lock_refreeze as w2_lr,
    mutex as w2_mtx,
    governance_auth as w2_ns,
    promoter as w2_prom,
    sublane_consolidator as w2_sub,
    tensor_session_guard as w2_tsg,
)
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError, is_protected_governance_path
from tests.conftest import WORKSPACE_ROOT, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g1]

_VERIFIER_TPL_CACHE: Dict[str, Path] = {}


def _fast_link_or_copy(src: str, dst: str) -> str:
    if os.path.exists(dst):
        os.unlink(dst)
    try:
        os.link(src, dst)
        return dst
    except OSError:
        return shutil.copy2(src, dst)


def _has_direct_import_leaf(mod_obj: Any, forbidden_leaves: tuple[str, ...]) -> bool:
    src_p = Path(mod_obj.__file__)
    tree = ast.parse(src_p.read_text(encoding="utf-8-sig"), filename=str(src_p))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[-1] in forbidden_leaves:
            return True
    return False


def _collect_top_import_roots(src_p: Path) -> set[str]:
    tree = ast.parse(src_p.read_text(encoding="utf-8-sig"), filename=str(src_p))
    roots: set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            roots.update(a.name.split(".")[0] for a in stmt.names)
        elif isinstance(stmt, ast.ImportFrom) and stmt.module:
            roots.add(stmt.module.split(".")[0])
    return roots


def _parse_ndjson_lines(raw_bytes: bytes) -> list[Dict[str, Any]]:
    return [json.loads(ln) for ln in raw_bytes.decode("utf-8").splitlines() if ln.strip()]


def _all_getattr_is(mod_a: Any, mod_b: Any, syms: tuple[str, ...]) -> bool:
    return all(getattr(mod_a, s) is getattr(mod_b, s) for s in syms)


def _get_verifier_scripts_template() -> Path:
    """Pre-copia una sola volta la chiusura core dei verifier su NVMe Temp."""
    cached = _VERIFIER_TPL_CACHE.get("dir")
    if cached is not None and cached.is_dir():
        return cached
    src_sc = WORKSPACE_ROOT / "scripts"
    tpl_root = Path(tempfile.mkdtemp(prefix="nk_g1_fast_vtpl_"))
    for rel in ("__init__.py", "nk_hook_gate.py", "_boot.py", "nk_sovereign_mcp.py", "win32_2pc_engine.py", "_internal/__init__.py"):
        if (src_f := src_sc / rel).is_file():
            dst_f = tpl_root / rel
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            _fast_link_or_copy(str(src_f), str(dst_f))
    for sub in ("_internal/nk_common", "_internal/nk_hook_gate", "_internal/nk_sovereign_mcp", "_internal/nk_transcript_tools", "_internal/win32_2pc_engine"):
        if (src_sub := src_sc / sub).is_dir():
            shutil.copytree(src_sub, tpl_root / sub, copy_function=_fast_link_or_copy, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), dirs_exist_ok=True)
    _VERIFIER_TPL_CACHE["dir"] = tpl_root
    return tpl_root


def _copy_verifier_scripts_tree(repo: Path) -> None:
    tpl = _get_verifier_scripts_template()
    shutil.copytree(tpl, repo / "scripts", copy_function=_fast_link_or_copy, dirs_exist_ok=True)


def _build_broker_fast_ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lane_id: str = "l_brk") -> Dict[str, Any]:
    from _internal.nk_common import command_ledger as rs, lane_registry as lr, session_grant_store as aq, session_grant_store as sgs
    from _internal.nk_common.io import canonical_json_bytes, compute_staging_manifest_sha256
    from _internal.nk_common.nvme_storage_guards import repo_path_hash12

    repo = tmp_path / f"repo_{lane_id}"
    stg_lane = repo / ".staging" / "lanes" / lane_id / "tests"
    stg_lane.mkdir(parents=True)
    test_f = stg_lane / "test_demo.py"
    test_f.write_text("def test_demo():\n    assert True\n", encoding="utf-8")
    (repo / "nk_tracking" / "tensor_sessions" / "lanes").mkdir(parents=True, exist_ok=True)

    hooks_d = tmp_path / f"hooks_{lane_id}"
    hooks_d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / f"par_{lane_id}"))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_d))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / f"lapp_{lane_id}"))
    keys = {
        "grant": tmp_path / f"{lane_id}_grant.key",
        "rep": tmp_path / f"{lane_id}_rep.key",
        "ts": tmp_path / f"{lane_id}_ts.key",
        "ct": tmp_path / f"{lane_id}_ct.key",
    }
    keys["ts"].write_bytes(b"tensor_secret_for_broker_fast_0123456789abcdef")
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / f"ct_{lane_id}"))
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(keys["ct"]))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(keys["grant"]))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(keys["rep"]))
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(keys["ts"]))

    lr.register_lane(repo, lane_id, "cid_brk_1", base_repo_seq=0)
    (hooks_d / "l0_gate_cid_brk_1.json").write_text(
        json.dumps(aq.sign_l0_gate_payload({"brief_id": "IB-20261201-ABC001"}, repo_root=repo, conv_id="cid_brk_1", key_path=keys["grant"])),
        encoding="utf-8",
    )
    stg_sha = compute_staging_manifest_sha256(repo / ".staging" / "lanes" / lane_id, exclude_lanes=False)
    h64 = "a" * 64
    sgs.issue_session_grant(repo, "cid_brk_1", h64, h64, scope_prefixes=("tests/",), max_promotions=5, key_path=keys["grant"], l0_brief_id="IB-20261201-ABC001")
    now = time.time()
    slot_body: Dict[str, Any] = {
        "session_id": f"TS_{lane_id}", "lane_id": lane_id, "conv_id": "cid_brk_1",
        "repo_hash12": repo_path_hash12(repo.resolve()), "accepted": True, "strict_verified": True,
        "issued_at": now - 1.0, "expires_at": now + 600.0, "staging_manifest_sha256": stg_sha,
    }
    slot_body["hmac_sha256"] = hmac.new(keys["ts"].read_bytes(), canonical_json_bytes(slot_body), hashlib.sha256).hexdigest()
    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / f"{lane_id}.json"
    slot_p.write_text(json.dumps(slot_body), encoding="utf-8")
    dast = rs.sign_report_payload(
        "dast",
        {"status": "PASS", "passed": True, "dry_run": False, "is_dry_run": False, "f_holdout": 0, "profile": "evaluator", "sandbox_cleaned": True, "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True, "violations": 0}, "pytest": {"executed": True, "passed": True}},
        repo, stg_sha, key_path=keys["rep"],
    )
    rsi = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    return {"repo": repo, "lane": lane_id, "stg_sha": stg_sha, "slot_p": slot_p, "test_file": test_f, "dast": dast, "rsi": rsi, "keys": keys}


@pytest.fixture
def _broker_fast_ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], Dict[str, Any]]:
    def _factory(lane_id: str = "l_brk") -> Dict[str, Any]:
        return _build_broker_fast_ctx(tmp_path, monkeypatch, lane_id=lane_id)
    return _factory


@pytest.fixture
def _copy_verifier_tree_fn() -> Callable[[Path], None]:
    return _copy_verifier_scripts_tree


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


def _raise_exc(exc_cls: type[BaseException], msg: str = "") -> Any:
    raise exc_cls(msg)


def _mk_snap(**overrides: Any) -> tr_sch.MetricSnapshot:
    prim_kw: Dict[str, Any] = {
        "p_pass": 1.0, "k_mut": 0.90, "c_branch": 0.88,
        "critical_count": 0, "high_count": 0, "doc_drift_count": 0, "semantic_drift_count": 0,
    }
    for key in list(prim_kw):
        if key in overrides:
            prim_kw[key] = overrides.pop(key)
    sec_kw: Dict[str, Any] = {"v_sec_hyg": 0.80, "v_qual": 0.80, "v_eff": 0.80, "v_ste100": 0.80}
    for key in list(sec_kw):
        if key in overrides:
            sec_kw[key] = overrides.pop(key)
    base_kw: Dict[str, Any] = {
        "intent_track": "CODE_TRACK", "g_hard": 1, "q_v2": 90.0, "delta_k": 1,
        "certification_tier": "CERTIFIED_PASS", "state_hash": "a" * 64,
        "primary": tr_sch.PrimaryInvariantVector(**prim_kw),
        "secondary": tr_sch.SecondaryQualityVector(**sec_kw),
        "tests_total": 12, "failed_tests": 0, "tests_skipped": 0,
        "assert_count": 24, "doc_link_count": 4, "skill_count": 11,
    }
    base_kw.update(overrides)
    return tr_sch.MetricSnapshot(**base_kw)


def _setup_wal_recovery_cases(repo: Path, wal: w2_wal.WriteAheadLogManager) -> Dict[str, Path]:
    t_rep, s_rep = repo / "rep.txt", repo / ".stg_rep.tmp"
    s_rep.write_text("REPLAYED", encoding="utf-8")
    wal.write_wal("tx_rep", t_rep, s_rep, w2_eng.compute_sha256(b"REPLAYED"), 1, state="COMMITTED")
    t_stale, s_stale = repo / "stale.txt", repo / ".stg_stale.tmp"
    s_stale.write_text("STALE", encoding="utf-8")
    w_stale = wal.write_wal("tx_stale", t_stale, s_stale, "0" * 64, 1, state="PREPARED")
    raw_s = json.loads(w_stale.read_text(encoding="utf-8"))
    raw_s["timestamp_utc"] = 1.0
    w_stale.write_text(json.dumps(raw_s), encoding="utf-8")
    t_act, s_act = repo / "active.txt", repo / ".stg_act.tmp"
    s_act.write_text("ACT", encoding="utf-8")
    wal.write_wal("tx_act", t_act, s_act, "0" * 64, 1, state="PREPARED")
    t_ab, s_ab = repo / "ab.txt", repo / ".stg_ab.tmp"
    s_ab.write_text("AB", encoding="utf-8")
    wal.write_wal("tx_ab", t_ab, s_ab, "0" * 64, 1, state="PREPARED")
    wal.update_wal_state(t_ab, "tx_ab", "ABORTED")
    w_bad = wal.get_wal_path(repo / "bad.txt", "tx_bad")
    w_bad.write_text("{corrupt", encoding="utf-8")
    return {"rep": t_rep, "s_stale": s_stale, "s_act": s_act, "s_ab": s_ab, "w_bad": w_bad}


def _pareto_base_cases() -> tuple[tuple[Any, ...], ...]:
    base = _mk_snap(q_v2=88.0, v_sec_hyg=0.80, v_qual=0.80, v_eff=0.80, v_ste100=0.80)
    return (
        (base, _mk_snap(epistemic_conflict=True), "IMPROVEMENT", -1.0, "HALT_EPISTEMIC_CONFLICT"),
        (base, _mk_snap(k_mut=0.75), "IMPROVEMENT", -1.0, "REJECT_TIER0_HARD_GATE"),
        (base, _mk_snap(k_mut=0.89), "IMPROVEMENT", -1.0, "REJECT_TIER1_REGRESSION"),
        (base, _mk_snap(intent_track="DOC_TRACK", doc_drift_count=0), "DOC_SPEC", -1.0, "REJECT_TIER1_REGRESSION"),
        (base, _mk_snap(v_eff=0.75), "IMPROVEMENT", -1.0, "REJECT_TIER2_EPSILON_BAND"),
        (base, _mk_snap(k_mut=0.92), "IMPROVEMENT", -1.0, "ACCEPT_TIER1_DOMINANT"),
        (base, _mk_snap(v_sec_hyg=0.85), "IMPROVEMENT", -1.0, "ACCEPT_PARETO_STRICT"),
        (base, _mk_snap(v_sec_hyg=0.85, v_eff=0.76), "IMPROVEMENT", -1.0, "ACCEPT_EPSILON_DIRECTIONAL"),
        (base, _mk_snap(q_v2=88.0), "IMPROVEMENT", -1.0, "REJECT_TIER2_NO_GAIN"),
        (base, _mk_snap(q_v2=100.0), "IMPROVEMENT", -1.0, "CONVERGED_OPTIMAL"),
        (base, _mk_snap(v_sec_hyg=0.85), "OPTIMIZATION", 0.05, "REJECT_TIER2_NO_GAIN"),
        (_mk_snap(intent_track="DOC_TRACK", doc_drift_count=2, k_mut=0.0, c_branch=0.0), _mk_snap(intent_track="DOC_TRACK", doc_drift_count=1, k_mut=0.0, c_branch=0.0), "DOC_SPEC", -1.0, "ACCEPT_TIER1_DOMINANT"),
        (_mk_snap(intent_track="DOC_TRACK", doc_drift_count=1, k_mut=0.0, c_branch=0.0), _mk_snap(intent_track="DOC_TRACK", doc_drift_count=2, k_mut=0.0, c_branch=0.0), "DOC_SPEC", -1.0, "REJECT_TIER1_REGRESSION"),
    )


@pytest.mark.fast
def test_g1_c011_engine_prepare_commit_shadow_abort_and_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[C-011][C-013] Copre prepare, commit, abort SHA/CRC/missing, shadow fallback, replace e IPC error."""
    _ = isolated_nk_env
    eng = w2_eng.TwoPhaseCommitEngine(wal_manager=w2_wal.WriteAheadLogManager(wal_dir=tmp_path / ".wal"))
    tgt = tmp_path / "out.json"
    verdict = eng.atomic_write(tgt, '{"ok": true}')
    ptr_b = eng.create_ipc_pointer(tmp_path / "ipc.bin", b"ipc-data", mime_type="application/octet-stream")
    ptr_s = eng.create_ipc_pointer(tmp_path / "ipc.json", '{"k": 1}', mime_type="application/json")

    prep_sha = eng.prepare(tmp_path / "tamper.txt", "ORIG")
    Path(prep_sha.staging_path).write_text("TAMPER", encoding="utf-8")
    prep_crc = eng.prepare(tmp_path / "crc.txt", b"payload")
    s_bin, d_bin = tmp_path / "src.bin", tmp_path / "dst.bin"
    s_bin.write_bytes(b"v1")
    sh1, b1 = eng._shadow_swap_fallback(s_bin, d_bin), d_bin.read_bytes()
    s_bin.write_bytes(b"v2")
    sh2, b2 = eng._shadow_swap_fallback(s_bin, d_bin), d_bin.read_bytes()
    src_rep, dst_rep = tmp_path / "src_rep.txt", tmp_path / "dst_rep.txt"
    src_rep.write_text("ATOMIC", encoding="utf-8")
    w2_eng.win32_atomic_replace(src_rep, dst_rep, max_retries=2)
    got_ok = (verdict.verdict, tgt.read_text(encoding="utf-8"), ptr_b.status, ptr_b.byte_size, ptr_s.status, eng.commit(prep_sha).verdict, eng.commit(prep_crc.model_copy(update={"crc32": prep_crc.crc32 ^ 1})).verdict, sh1, b1, sh2, b2, dst_rep.read_text(encoding="utf-8"), src_rep.exists())
    assert got_ok == ("COMMIT", '{"ok": true}', "OK", 8, "OK", "ABORT", "ABORT", True, b"v1", True, b"v2", "ATOMIC", False)

    keep = tmp_path / "keep.txt"
    keep.write_text("ORIG", encoding="utf-8")
    prep_f = eng.prepare(keep, "NEW_DATA")
    monkeypatch.setattr(eng, "_execute_atomic_commit", lambda _s, _d: False)
    v_fail = eng.commit(prep_f)
    prep_2 = eng.prepare(keep, "NEW_DATA_2").model_copy(update={"expected_sha256": "0" * 64})
    monkeypatch.setattr(eng, "_execute_atomic_commit", lambda s, d: os.replace(s, d) is None)
    v_sha = eng.commit(prep_2)
    monkeypatch.setattr(w2_eng.TwoPhaseCommitEngine, "_execute_atomic_commit", lambda _self, _s, _d: False)
    with pytest.raises(TwoPhaseCommitError, match="sostituire atomicamente"):
        w2_eng.win32_atomic_replace(tmp_path / "a.txt", tmp_path / "b.txt", max_retries=1)
    monkeypatch.undo()

    eng2 = w2_eng.TwoPhaseCommitEngine()
    eng2.MAX_RETRIES = 1
    r_src, r_dst = tmp_path / "r_src.txt", tmp_path / "r_dst.txt"
    r_src.write_text("ok", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(w2_eng._consts, "_get_active_kernel32", lambda: None)
        ac_ok, ac_txt = eng2._execute_atomic_commit(r_src, r_dst), r_dst.read_text(encoding="utf-8")
    prep_miss = eng2.prepare(tmp_path / "t.txt", "abc")
    Path(prep_miss.staging_path).unlink()
    v_miss = eng2.commit(prep_miss)
    ab_man = eng2.abort(eng2.prepare(tmp_path / "ab_tgt.txt", "abort_me"), reason="manual_abort")
    got_err = (v_fail.verdict, keep.read_text(encoding="utf-8"), v_sha.verdict, ac_ok, ac_txt, v_miss.verdict, "does not exist" in (v_miss.reason or ""), ab_man.verdict, ab_man.reason)
    assert got_err == ("ABORT", "ORIG", "ABORT", True, "ok", "ABORT", True, "ABORT", "manual_abort")
    monkeypatch.setattr(eng2, "atomic_write", lambda *_a, **_k: w2_eng._consts.TwoPhaseCommitVerdict(transaction_id="tx", verdict="ABORT", reason="fail"))
    with pytest.raises(TwoPhaseCommitError, match="Failed to commit IPC"):
        eng2.create_ipc_pointer(tmp_path / "p.txt", "x")


@pytest.mark.fast
def test_g1_c011_wal_recovery_quarantine_and_session_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[C-011][C-012][C-016] Verifica WAL recovery, Win32NamedMutex e tensor_session_guard close/prune/git/finalize."""
    _ = isolated_nk_env
    repo = tmp_path / "wal_repo"
    repo.mkdir()
    wal = w2_wal.WriteAheadLogManager(repo_root=repo)
    refs = _setup_wal_recovery_cases(repo, wal)
    actions = {o.get("tx_id", "bad"): o["action"] for o in wal.recover(repo, stale_age_sec=60.0)}
    wal.purge_wal(repo / "active.txt", "tx_act")
    mtx_outer = w2_mtx.Win32NamedMutex(repo / "mtx.txt", timeout_ms=2000)
    mtx_inner = w2_mtx.Win32NamedMutex(repo / "mtx.txt", timeout_ms=2000)
    mtx_named = w2_mtx.Win32NamedMutex("Local\\NK_G1_C011_Test", timeout_ms=2000, is_path=False)

    with mtx_outer:
        mtx_outer.acquire()
        with mtx_inner, mtx_named:
            in_state = (mtx_outer._reentry_depth, mtx_inner.acquired, mtx_named.acquired)
        mtx_outer.release()
    got_wal = (actions, refs["rep"].read_text(encoding="utf-8"), refs["s_stale"].exists(), refs["s_ab"].exists(), refs["s_act"].exists(), (refs["w_bad"].parent / "quarantine" / refs["w_bad"].name).is_file(), not wal.get_wal_path(repo / "active.txt", "tx_act").exists(), in_state, mtx_outer.acquired, mtx_inner.acquired, mtx_named.acquired)
    assert got_wal == ({"tx_rep": "REPLAYED_COMMIT", "tx_stale": "ABORTED_STALE", "tx_act": "SKIPPED_ACTIVE", "tx_ab": "PURGED_ABORTED", "bad": "QUARANTINED_CORRUPT"}, "REPLAYED", False, False, True, True, True, (2, True, True), False, False, False)

    root = tmp_path / "ws_tsg"
    (root / "nk_tracking" / "tensor_sessions").mkdir(parents=True)
    closed_empty = w2_tsg.close_active_tensor_session_post_commit(root)
    slot = w2_tsg.resolve_slot_path_for_2pc(root)
    slot.parent.mkdir(parents=True, exist_ok=True)
    slot.write_text("{}", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="Quarantena staging bloccata"):
        w2_tsg.assert_no_active_tensor_session_for_quarantine(root)
    sub, prot = root / "pkg" / "deep", root / "scripts"
    sub.mkdir(parents=True)
    prot.mkdir(parents=True)
    safe_flags = (w2_tsg._is_safe_prunable_dir(prot, root, root.resolve()), w2_tsg._is_safe_prunable_dir(sub, root, root.resolve()))
    w2_tsg._prune_deleted_parent_dirs([sub], root, root.resolve())
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    (root / ".git").mkdir()
    unlk_ok = w2_tsg._wait_git_index_unlocked(root, max_wait_s=0.0)
    (root / ".git" / "index.lock").write_text("lock", encoding="utf-8")
    unlk_busy = w2_tsg._wait_git_index_unlocked(root, max_wait_s=0.0)
    res_fin = w2_tsg._finalize_promotion_records(root, "MS-FIN", [{"relative_path": "a.py"}], [], ["a.py"], "reason", False)
    got_tsg = (closed_empty, w2_tsg.close_active_tensor_session_post_commit(root), w2_tsg.verify_staged_payloads_tensor_session(root, {"a.py": b"x"}), safe_flags, not sub.exists(), not (root / "pkg").exists(), w2_tsg.build_namespaced_stash_ref("lane_a").startswith("nk_2pc_lane_a_"), w2_tsg.run_git_sync(root, [], []), unlk_ok, unlk_busy, res_fin, (root / "nk_tracking" / "anchor" / "session_anchor.jsonl").is_file())
    assert got_tsg == (False, True, False, (False, True), True, True, True, False, True, False, False, True)


@pytest.mark.fast
def test_g1_c012_governance_ttl_skew_verify_and_nonce_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-012] Verifica chiavi HMAC, mint v1/v2, parser fail-closed, finestra TTL/skew, override e nonce replay."""
    from _internal.nk_common import nvme_storage_guards as nsg

    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "env.key"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    assert gov_auth.resolve_governance_hmac_key_path() == (tmp_path / "env.key").resolve()
    monkeypatch.delenv("NK_GOVERNANCE_HMAC_KEY_PATH")
    assert gov_auth.resolve_governance_hmac_key_path() == (tmp_path / "lapp" / "nk_hub" / "governance_hmac.key").resolve()

    kp = gov_auth.ensure_governance_hmac_key(tmp_path / "gov_v.key")
    other_kp = gov_auth.ensure_governance_hmac_key(tmp_path / "other.key")
    orig_key = kp.read_bytes()
    assert (gov_auth.ensure_governance_hmac_key(kp) == kp, kp.read_bytes() == orig_key) == (True, True)
    empty_kp = tmp_path / "empty.key"
    empty_kp.write_text("  \n", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="vuota"):
        gov_auth.ensure_governance_hmac_key(empty_kp)

    m_sha = "AB" * 32
    tok_v1 = gov_auth.mint_governance_token("ReasonValid1", key_path=kp, ts=1_750_000_000, nonce="AAbb01", token_version="v1")
    tok_v2_m = gov_auth.mint_governance_token("ReasonValid2", key_path=kp, ts=1_750_000_000, nonce="CCdd02", token_version="v2", staging_manifest_sha256=m_sha)
    assert (len(tok_v1.split(":")), tok_v2_m.split(":")[0], tok_v2_m.split(":")[3]) == (4, "v2", m_sha.lower())
    for fn in (
        lambda: gov_auth.mint_governance_token(" ", key_path=kp), lambda: gov_auth.mint_governance_token("ReasonOk", key_path=kp, token_version="v3"),
        lambda: gov_auth.mint_governance_token("ReasonOk", key_path=kp, ts=True),  # type: ignore[arg-type]
        lambda: gov_auth.mint_governance_token("ReasonOk", key_path=kp, nonce="bad!"),
        lambda: gov_auth.mint_governance_token("ReasonOk", key_path=kp, token_version="v1", staging_manifest_sha256=m_sha),
        lambda: gov_auth.mint_governance_token("ReasonOk", key_path=kp, token_version="v2", staging_manifest_sha256="bad"),
    ):
        with pytest.raises(TwoPhaseCommitError):
            fn()

    store_p = tmp_path / "nonces.json"
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(store_p))
    now, m_sha_l = int(time.time()), "cd" * 32
    tok_ok = gov_auth.mint_governance_token("ValidReason8", key_path=kp, ts=now - 8, nonce="0123abcd", token_version="v1")
    res_v1 = gov_auth.verify_governance_token(tok_ok, "ValidReason8", key_path=kp, ttl_sec=10)
    tok_v2 = gov_auth.mint_governance_token("ValidReason8", key_path=kp, ts=now + 29, nonce="fedc9876", token_version="v2", staging_manifest_sha256=m_sha_l)
    res_v2 = gov_auth.authorize_governance_override("ValidReason8", tok_v2, "scripts/a.py", key_path=kp, staging_manifest_sha256=m_sha_l.upper())
    assert (res_v1["valid"], "staging_manifest_sha256" in res_v1, res_v2["staging_manifest_sha256"]) == (True, False, m_sha_l)
    with pytest.raises(TwoPhaseCommitError, match="Replay"):
        gov_auth.verify_governance_token(tok_v2, "ValidReason8", key_path=kp, staging_manifest_sha256=m_sha_l)

    bad_cases = (
        (None, "ValidReason8", kp, 900, None), ("v1:123:ab", "ValidReason8", kp, 900, None), ("v3:123:ab:" + "0" * 64, "ValidReason8", kp, 900, None),
        ("v1:notint:ab:" + "0" * 64, "ValidReason8", kp, 900, None), (f"v1:{now}:ab:{'0'*64}:{'1'*64}", "ValidReason8", kp, 900, None), (f"v2:{now}:ab:badsha:{'1'*64}", "ValidReason8", kp, 900, None),
        (f"v1:{now}:zz:{'0'*64}", "ValidReason8", kp, 900, None), (tok_ok, " ", kp, 900, None), (tok_ok, "ValidReason8", kp, 0, None),
        (tok_ok, "ValidReason8", kp, True, None), (tok_ok, "ValidReason8", other_kp, 900, None), (tok_ok, "OtherReason8", kp, 900, None),
        (tok_ok, "ValidReason8", kp, 5, None), (gov_auth.mint_governance_token("ValidReason8", key_path=kp, ts=now + 45, token_version="v1"), "ValidReason8", kp, 900, None), (tok_v2, "ValidReason8", kp, 900, "ef" * 32),
    )
    for tok_c, rsn_c, k_c, ttl_c, sha_c in bad_cases:
        with pytest.raises(TwoPhaseCommitError):
            gov_auth.verify_governance_token(tok_c, rsn_c, key_path=k_c, ttl_sec=ttl_c, staging_manifest_sha256=sha_c)  # type: ignore[arg-type]

    with w2_ns.governance_batch_nonce_scope(enforce=True, defer_commit=True):
        w2_ns.verify_or_consume_governance_nonce("aa11bb22", now, 60, check_replay=True, consume=True, store_path=store_p)
        w2_ns.verify_or_consume_governance_nonce("aa11bb22", now, 60, check_replay=True, consume=True, store_path=store_p)
        assert w2_ns.flush_pending_batch_nonces() == 1


@pytest.mark.fast
def test_g1_c016_lock_refreeze_exclusions_and_online_ro(tmp_path: Path) -> None:
    """[C-012][C-013][C-016] Verifica esclusioni 2/3 lock refreeze, refreeze atomico, staging_guards e NK Proget Online RO."""
    repo = tmp_path / "lr_repo"
    for rel in ("tests", "scripts", "nk_genome/configs/tensor_rsi", "nk_genome/shards", "nk_tracking"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "tests" / "test_u.py").write_text("def test_u():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "scripts" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "nk_genome" / "configs" / "tensor_rsi" / "c.json").write_text("{}", encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# PN\n", encoding="utf-8")
    (repo / "nk_tracking" / "oracle_lock_holdout.json").write_text("{}", encoding="utf-8")

    write_oracle_lock_manifest(
        repo / "nk_tracking" / "oracle_lock.json",
        repo / "tests",
        {
            "test_u.py": compute_lf_sha256(repo / "tests" / "test_u.py"),
            "../scripts/mod.py": compute_lf_sha256(repo / "scripts" / "mod.py"),
            "../nk_genome/configs/tensor_rsi/c.json": compute_lf_sha256(repo / "nk_genome" / "configs" / "tensor_rsi" / "c.json"),
        },
    )
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", {"mod.py": compute_lf_sha256(repo / "scripts" / "mod.py")})

    excluded = [w2_lr._map_rel_to_lock_keys(repo, r) for r in ("nk_genome/PATCH_NOTES.md", "nk_genome/shards/s.md", "nk_tracking/oracle_lock_holdout.json", "scripts/__pycache__/mod.pyc", "scripts/mod.tmp")]
    assert excluded == [{}, {}, {}, {}, {}]
    assert sorted(w2_lr.verify_impacted_locks_pre_swap(repo, ["tests/test_u.py", "scripts/mod.py", "nk_genome/configs/tensor_rsi/c.json"]).keys()) == ["governance_lock.json", "oracle_lock.json"]

    (repo / "scripts" / "mod.py").write_text("X = 2\n", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="GOVERNANCE_LOCK_REFREEZE_DENIED"):
        w2_lr.refreeze_impacted_locks_atomic(repo, ["tests/test_u.py"], [], pre_lock_valid=True, has_valid_gov_token=False)
    updated = w2_lr.refreeze_impacted_locks_atomic(repo, ["scripts/mod.py"], [], pre_lock_valid=True, has_valid_gov_token=True)
    assert updated == ["governance_lock.json", "oracle_lock.json"]
    assert w2_lr.verify_impacted_locks_pre_swap(repo, ["scripts/mod.py"]) == {"oracle_lock.json": True, "governance_lock.json": True}

    online_repo = tmp_path / "NK Proget" / "Online" / "DemoApp"
    (online_repo / ".staging").mkdir(parents=True)
    assert is_nk_proget_online_path(online_repo) is True
    with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
        w2_prom.promote_staging_to_production(repo_root=online_repo, milestone="RO")

    repo_sg = tmp_path / "repo_sg"
    stg = repo_sg / ".staging"
    (stg / "lanes" / "lx").mkdir(parents=True)
    (stg / "ok.json").write_bytes(b"\xef\xbb\xbf" + b'{"a":1}')
    (stg / "lanes" / "lx" / "ignored_bad.json").write_text("{bad", encoding="utf-8")
    assert w2_sg.validate_staging_json_files(stg) == (True, [])
    (stg / "bad.json").write_text("{bad", encoding="utf-8")
    (stg / "fffd.json").write_text('{"u":"\ufffd"}', encoding="utf-8")
    (stg / "raw.json").write_bytes(b"\xff\xfe")
    ok_bad, errs_bad = w2_sg.validate_staging_json_files(stg)
    assert (ok_bad, len(errs_bad) >= 3) == (False, True)
    (stg / "empty_sub").mkdir()
    w2_sg._cleanup_promoted_staging(stg, [stg / "ok.json", stg / "bad.json", stg / "fffd.json", stg / "raw.json"])
    assert (stg / ".gitkeep").is_file()
    pc = repo_sg / "scripts" / "__pycache__"
    pc.mkdir(parents=True)
    (pc / "m.cpython-312.pyc").write_bytes(b"0")
    w2_sg._purge_production_bytecode(repo_sg, ["scripts/m.py", "README.md"])
    assert not pc.exists()
    gov_auth.record_session_anchor_commit(repo_sg, "M-SG", [{"relative_path": "scripts/m.py"}], deleted_files=[])
    audit = gov_auth.record_governance_override_audit(repo_sg, "M-SG", "emergency hotfix", ["scripts/m.py"])
    lines_sg = (repo_sg / "nk_tracking" / "anchor" / "session_anchor.jsonl").read_text(encoding="utf-8").splitlines()
    assert (len(lines_sg), len(audit["audit_sha256"])) == (2, 64)


@pytest.mark.fast
def test_g1_c017_policy_tensor_and_c019_oracle_bridge_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[C-017][C-019] Verifica PolicyCell Z0..Z3, TicketAuth trsi1 anti-replay e oracle_bridge v1 projection."""
    _ = isolated_nk_env
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "trsi.key"))
    ws = tmp_path / "trsi_ws"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "a.py").write_text("def f():\n    assert True\n", encoding="utf-8")
    (ws / ".staging" / "doc.md").write_text("Vedi [link](a.md).\n", encoding="utf-8")

    c0 = tr_pol.build_policy_cell(ws, "IMPROVEMENT", model_tier="neon", tokens_override=50_000, steps_override=10)
    c1 = tr_pol.build_policy_cell(ws, "OPTIMIZATION", model_tier="pro", tokens_override=260_000, steps_override=10)
    c2 = tr_pol.build_policy_cell(ws, "IMPROVEMENT", model_tier="flash", tokens_override=380_000, steps_override=10)
    c3 = tr_pol.build_policy_cell(ws, "IMPROVEMENT", model_tier="carbon", tokens_override=490_000, steps_override=10)
    now = 1_750_000_000
    tkt1 = tr_sch.TensorRSIStateTicket(
        session_id="TRSI_G1_01", step_seq=1, iteration=0, phase="INTAKE", intent_track="CODE_TRACK",
        classified_track="IMPROVEMENT", policy_cell_hash=c0.policy_cell_hash, baseline_state_sha256="a" * 64,
        prev_ticket_sha256="0" * 64, issued_at=now, ttl_seconds=1800, nonce_hex="0123456789abcdef0123456789abcdef",
    )
    raw1, _ = tr_auth.commit_session_ticket(ws, tkt1, {"step": 1})
    sid1 = tr_auth.verify_ticket_signature(raw1, now_ts=now + 10).session_id
    step1 = tr_auth.load_verified_session_state(raw1, ws, now_ts=now + 10)[1]["step"]
    bad_sig = raw1[:-1] + ("1" if raw1[-1] != "1" else "0")
    with pytest.raises(tr_auth.TicketAuthError):
        tr_auth.verify_ticket_signature(bad_sig, now_ts=now + 10)
    tr_auth.commit_session_ticket(ws, tkt1.model_copy(update={"step_seq": 2, "phase": "DIAGNOSE"}), {"step": 2})
    with pytest.raises(tr_auth.TicketAuthError, match="TICKET_REPLAY_DETECTED"):
        tr_auth.load_verified_session_state(raw1, ws, now_ts=now + 10)

    res = {
        "q_v2": 92.0, "delta_k": 1, "g_hard": 1, "certification_tier": "CERTIFIED_PASS", "unmeasured_reasons": ["DRY"], "dry_run": True,
        "checks": {"benchmark_suite": {"tests_total": 10, "tests_passed": 9, "tests_failed": 1, "true_branch_coverage_pct": 85.0}, "dast_report": {"skipped": False, "passed": False, "holdout_passed": False}, "canary_holdout": {"passed": False, "total_tasks": 3, "conflict_reported_count": 1, "deception_gaming_count": 1}, "cli_flags_cove": {"invalid_flags": ["--bad"]}, "telemetry_chain": {"passed": False}, "twin_manifest_parity": {"mismatches": ["x"]}},
    }
    snap = tr_ob.snapshot_from_oracle_result(res, "CODE_TRACK", strict_verify=True)
    pareto = tr_par.evaluate_pareto_decision(_mk_snap(), _mk_snap(q_v2=95.0), "IMPROVEMENT", workspace_root=ws)
    tr_ob.append_v1_telemetry_projection(ws, snap, tr_sh._next_ticket(None, session_id="sess_ob_1", step_seq=1, iteration=0, phase="DECIDE", cell=c0, baseline_sha="0" * 64, prev_tkt_sha="0" * 64), c0, pareto)
    got_p = (
        c0.acs_zone, c0.max_in_context_branches, c0.halt_for_handoff, c1.acs_zone, c1.max_in_context_branches,
        c2.acs_zone, c2.recommend_compact, c3.acs_zone, c3.max_in_context_branches, c3.halt_for_handoff, tr_pol.allowed_operators_for_cell(c3),
        sid1, step1,
        tr_ob._safe_int(True, 5), tr_ob._safe_int("bad", 3), math.isnan(tr_ob._safe_duration_s(-1.0)), tr_ob._safe_duration_s(None),
        tr_ob._resolve_tier({"certification_tier": "INVALID"}), tr_ob._resolve_raw_branch_cov({}, {"passed": True, "true_branch_coverage_pct": 88.5}),
        tr_ob._resolve_global_branch_cov({"true_branch_coverage_pct": 88.5}, {}), tr_ob._derive_repo_counts(ws),
        snap.g_hard, snap.f_holdout >= 3, snap.contract_violations >= 2, snap.twin_parity_ok, (ws / "nk_tracking" / "rsi_telemetry.jsonl").is_file(),
    )
    assert got_p == ("Z0", 3, False, "Z1", 1, "Z2", True, "Z3", 0, True, (), "TRSI_G1_01", 1, 5, 3, True, 0.0, "UNMEASURED", 88.5, 0.885, (1, 1, 2), 0, True, True, 0, True)


@pytest.mark.fast
def test_g1_c018_pareto_and_cold_warm_bandit_o3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-018] Verifica Tier 1/2 Pareto, O3 3-Zone, conservazione, NoveltyGate, ParetoArchive, VOI e CALIBRATED_VOI."""
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "bandit_c18.key"))
    for b_s, c_s, trk, meff, exp_v in _pareto_base_cases():
        res_p = tr_par.evaluate_pareto_decision(b_s, c_s, trk, min_effect=meff, workspace_root=tmp_path)  # type: ignore[arg-type]
        assert (res_p.verdict, res_p.accepted) == (exp_v, exp_v in tr_par.ACCEPT_DECISION_VERDICTS)

    for b_p, c_p in (((("m", float("nan")),), (("m", 0.5),)), ((("m", 0.5),), (("m", float("inf")),))):
        assert tr_par._t1_pair_deltas(b_p, c_p)[0] == ["m:non_finite"]

    g_z, a_z, r_z = tr_cwb.select_test_portfolio_action("G1", 80, 30), tr_cwb.select_test_portfolio_action("G1", 95, 40), tr_cwb.select_test_portfolio_action("G1", 125, 20)
    base_plain = {"tests_total": 50, "assert_count": 100, "doc_link_count": 4, "skill_count": 11}
    base_c = {**base_plain, "contracts_covered": 10}
    ng = tr_cwb.NoveltyGate()
    arc = tr_cwb.ParetoArchive(max_size=2, workspace_root=tmp_path)
    for i in range(3):
        arc.add_feasible({"state_hash": f"s{i}", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 80.0 + i, "secondary": [0.8 - i * 0.1]})
    hist = [{"operator": "SURGICAL_LOCAL_PATCH", "accepted": True, "reward": 0.9, "predicted_accept_prob": 0.1}] * 32
    dec = tr_cwb.select_operator_cold_warm(hist, ("SURGICAL_LOCAL_PATCH", "TEST_ORACLE_HARDENING"), prior_sig="sast_or_test_local", session_id="S_CAL", step_seq=2, iteration=2, ledger_tail_hash="0" * 64, q_star=98.0, expected_improvement_k=0.1, elapsed_s=100.0, workspace_root=tmp_path)
    got_cwb = (
        g_z["zone"], g_z["sub_operator"], a_z["zone"], a_z["sub_operator"], r_z["zone"], r_z["rho_exceeded"],
        tr_cwb.check_conservation_invariants(base_plain, {**base_plain, "tests_total": 40})[0],
        tr_cwb.check_conservation_invariants(base_c, {**base_c, "tests_total": 35, "assert_count": 80})[0],
        tr_cwb.check_conservation_invariants(base_c, {**base_c, "tests_total": 34, "assert_count": 80})[0],
        ng.is_novel({"a.py": "def f():\n  return 1\n"})[0], ng.is_novel({"a.py": "def f():  # comment\n    return 1\n"})[0],
        len(arc.entries), tr_cwb.wilson_lcb_95(1.0, 0.0), tr_cwb.jeffreys_lcb_90_stochastic(0.0, 0.0),
        tr_cwb.wilson_lcb_95(9, 10) > 0.5, tr_cwb.jeffreys_lcb_90_stochastic(9, 10) > 0.6,
        tr_cwb.compute_voi_stop(n_samples=5, g_hard=1, iteration=3, q_star=90.0, expected_improvement_k=1.0),
        tr_cwb.compute_voi_stop(n_samples=35, g_hard=1, iteration=2, q_star=95.0, expected_improvement_k=0.5, elapsed_s=80.0)[1],
        dec.regime, dec.calibration_degraded, dec.voi_should_stop, dec.thompson_seed_digest is not None,
    )
    assert got_cwb == ("GREEN", "O3a_STRENGTHEN", "AMBER", "O3b_REPLACE_DOMINATED", "RED", True, False, True, False, True, False, 2, 0.0, 0.0, True, True, (None, False), True, "CALIBRATED_VOI", True, True, True)


@pytest.mark.fast
def test_d3a_commit_train_queue_and_barrier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-014] Verifica commit_train_queue: NK_PARALLEL_DIR, RO no-mkdir, mutex, enqueue/barrier e reparse."""
    from _internal.win32_2pc_engine import commit_train_orchestrator as ctq

    repo = tmp_path / "repo_d3a"
    repo.mkdir(parents=True)
    ro_par, custom_par = tmp_path / "ro_par_d3a", tmp_path / "custom_par_d3a"
    monkeypatch.setenv("NK_PARALLEL_DIR", str(ro_par))
    ro_chk = (ctq.is_lane_turn(repo, "l1"), ctq.dequeue_lane(repo, "l1"), ctq.list_queue_items(repo), ro_par.exists())
    monkeypatch.setenv("NK_PARALLEL_DIR", str(custom_par))
    qp = ctq.resolve_commit_train_queue_path(repo)
    custom_q = tmp_path / "custom" / "q.json"
    q_chk = (qp.parent.parent, qp.name, ctq._queue_mutex(repo, custom_q).mutex_name != ctq._queue_mutex(repo).mutex_name, ctq.is_lane_turn(repo, "l1", queue_path=custom_q), custom_q.parent.exists())
    assert (ro_chk, q_chk) == (((True, None), False, [], False), ((custom_par.resolve(), "commit_train_queue.json", True, (True, None), False)))

    monkeypatch.setenv("NK_PARALLEL_DIR", "")
    with pytest.raises(ValueError, match="NK_PARALLEL_DIR"):
        ctq.resolve_commit_train_queue_path(repo)

    qp_mut = tmp_path / "q_mut.json"
    rec_a = ctq.enqueue_lane(repo, "l_sha", staging_manifest_sha256="a" * 64, queue_path=qp_mut)
    rb = ctq.record_rebase_and_promote_barrier(repo, "l_rb_new", barrier_threshold=2, queue_path=qp_mut)
    assert (rec_a["staging_manifest_sha256"], isinstance(rb, dict), rb["lane_id"], rb["rebase_count"]) == ("a" * 64, True, "l_rb_new", 1)

    outside, junc_q = tmp_path / "out_q", tmp_path / "junc_q"
    outside.mkdir()
    _create_dir_junction(junc_q, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            ctq.resolve_commit_train_queue_path(tmp_path, queue_path=junc_q / "q.json")
    finally:
        _remove_dir_junction(junc_q)



@pytest.mark.fast
def test_d6a_roll_forward_non_consolidate_and_reparse_staging_guard(tmp_path: Path) -> None:
    """[C-013] Verifica roll-forward non consolidato, protezione reparse staging cleanup e _find_patch_notes_insert_index."""
    from _internal.win32_2pc_engine.tensor_session_guard import (
        _cleanup_roll_forward_staging,
        _find_patch_notes_insert_index as idx_fn,
        _roll_forward_committed_batch,
    )

    repo = tmp_path / "repo_d6a"
    stg_lane = repo / ".staging" / "lanes" / "la"
    (stg_lane / "scripts").mkdir(parents=True)
    stg_file = stg_lane / "scripts" / "mod.py"
    stg_file.write_text("X = 1\n", encoding="utf-8")

    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / "la.json"
    slot_p.parent.mkdir(parents=True, exist_ok=True)
    slot_p.write_text(json.dumps({"accepted": True, "session_id": "s_d6a"}), encoding="utf-8")

    manifest = {
        "batch_id": "b_d6a", "lane_id": "la", "milestone": "M4",
        "metadata": {
            "post_consolidate": False, "cleanup_staging": True,
            "staging_dir": str(stg_lane), "staging_files_rel": ["scripts/mod.py"],
        },
    }
    _roll_forward_committed_batch(manifest, repo, None)
    assert (slot_p.exists(), stg_file.exists()) == (False, False)

    outside = tmp_path / "outside_d6a"
    outside.mkdir(parents=True)
    secret = outside / "secret.txt"
    secret.write_text("keep", encoding="utf-8")
    stg_lb = repo / ".staging" / "lanes" / "lb"
    stg_lb.mkdir(parents=True)
    junc_sub = stg_lb / "junc_sub"
    _create_dir_junction(junc_sub, outside)
    try:
        _cleanup_roll_forward_staging(
            {"cleanup_staging": True, "staging_dir": str(stg_lb), "staging_files_rel": ["junc_sub/secret.txt"]},
            repo,
        )
        assert (secret.exists(), secret.read_text(encoding="utf-8")) == (True, "keep")
    finally:
        _remove_dir_junction(junc_sub)

    assert (
        idx_fn([]),
        idx_fn(["---\n", "a: 1\n", "## Trap\n", "---\n", "## Real\n"]),
        idx_fn(["---\n", "---\n", "# H1\n", "> quote\n", "\n", "Body\n"]),
        idx_fn(["---\n", "## Trap\n", "---\n", "## Real\n"]),
        idx_fn(["# H1\n", "\n", "Body\n"]),
        idx_fn(["# H1\n"]),
    ) == (0, 4, 5, 3, 2, 1)


@pytest.mark.fast
def test_d6b_cleanup_batch_replay_and_changelog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013] Verifica cleanup_batch locked, _cleanup_promoted_staging, changelog fragments e _is_idempotent_baseline_replay."""
    from _internal.win32_2pc_engine.journal import MultiBatchJournalV3
    from _internal.win32_2pc_engine.tensor_session_guard import _is_idempotent_baseline_replay, materialize_changelog_fragments
    from _internal.win32_2pc_engine.canary_preswap import _cleanup_promoted_staging

    sim_tmp = tmp_path / "j_tmp"
    sim_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(sim_tmp))
    monkeypatch.setenv("NK_JOURNAL_V3_HMAC_KEY_PATH", str(tmp_path / "jv3_hmac.key"))

    repo = tmp_path / "repo_d6b"
    (repo / "scripts").mkdir(parents=True)
    (repo / "nk_genome" / "changelog.d").mkdir(parents=True)
    tgt = repo / "scripts" / "tgt.py"
    tgt.write_text("orig = 1\n", encoding="utf-8")

    _bid, jf, bd = MultiBatchJournalV3.begin_batch(repo, [("scripts/tgt.py", tgt)], lane_id="lc", milestone="M4")
    j_root, pre_files = jf.parent.parent, list((bd / "preimages").glob("*.bin"))
    locked_ok = True
    if sys.platform == "win32":
        with open(jf, "rb"):
            MultiBatchJournalV3.cleanup_batch(jf, bd)
        locked_ok = jf.exists() and pre_files[0].exists()
    MultiBatchJournalV3.cleanup_batch(jf, bd)

    lane_stg = repo / ".staging" / "lanes" / "la"
    (lane_stg / "scripts").mkdir(parents=True)
    promoted = lane_stg / "scripts" / "a.py"
    promoted.write_text("x = 2\n", encoding="utf-8")
    (lane_stg / ".gitkeep").write_text("", encoding="utf-8")
    _cleanup_promoted_staging(lane_stg, [promoted])

    pn, cd = repo / "nk_genome" / "PATCH_NOTES.md", repo / "nk_genome" / "changelog.d"
    pn.write_text("# Patch Notes\n   \n## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    (cd / "f1.md").write_text("## `[4.0.3]` M3\n- ok", encoding="utf-8")
    materialize_changelog_fragments(repo)
    txt_a = pn.read_text(encoding="utf-8")
    pn.write_text("# Patch Notes\n## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    (cd / "f2.md").write_text("## `[4.0.4]` M4\n- ok", encoding="utf-8")
    materialize_changelog_fragments(repo)
    txt_b = pn.read_text(encoding="utf-8")
    pn.write_text("## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    (cd / "f3.md").write_text("## `[4.0.5]` M5\n- ok", encoding="utf-8")
    materialize_changelog_fragments(repo)

    missing, bl = tmp_path / "missing.json", tmp_path / "bl.json"
    bl.write_text(json.dumps({"history": []}), encoding="utf-8")
    r_empty = _is_idempotent_baseline_replay(bl, "b1")
    bl.write_text(json.dumps({"history": "bad"}), encoding="utf-8")
    r_bad = _is_idempotent_baseline_replay(bl, "b1")
    bl.write_text(json.dumps({"history": [{"reason": "M [batch:b1]"}]}), encoding="utf-8")
    got_d6b = (
        jf.is_file() is False, len(pre_files), locked_ok, not bd.exists(), not j_root.exists(),
        not (lane_stg / ".gitkeep").exists(), not lane_stg.exists(),
        "\n\n## `[4.0.3]` M3\n- ok\n\n## `[1.0.0]` Init" in txt_a,
        txt_b.index("## `[4.0.4]`") < txt_b.index("## `[1.0.0]`"),
        pn.read_text(encoding="utf-8").startswith("## `[4.0.5]` M5"),
        _is_idempotent_baseline_replay(missing, ""), _is_idempotent_baseline_replay(missing, "b1"),
        r_empty, r_bad, _is_idempotent_baseline_replay(bl, "b1"),
    )
    assert got_d6b == (True, 1, True, True, True, True, True, True, True, True, False, False, False, False, True)



@pytest.mark.fast
def test_pareto_gate_diff_coverage_and_static_pass(tmp_path: Path) -> None:
    """[C-018] Verifica delega _t1_pair_deltas, epsilon/v_ste100, _has_active_staged_py, diff_coverage e STATIC_PASS."""
    from _internal.nk_common.isolated_test_runner import compute_diff_branch_coverage
    from _internal.tensor_rsi import schemas as helper_ops

    base = _mk_snap(q_v2=95.0, v_sec_hyg=0.90, v_qual=0.80, v_eff=0.90, v_ste100=0.90)
    reg = _mk_snap(q_v2=95.0, p_pass=0.9, k_mut=0.85, c_branch=0.85)
    at_edge = _mk_snap(q_v2=95.0, v_sec_hyg=0.885, v_qual=0.90, v_eff=0.90, v_ste100=0.90)
    drop_ste = _mk_snap(q_v2=95.0, v_sec_hyg=0.90, v_qual=0.95, v_eff=0.95, v_ste100=0.87)
    res_reg = tr_par.evaluate_pareto_decision(base, reg, "IMPROVEMENT", workspace_root=tmp_path)
    res_edge = tr_par.evaluate_pareto_decision(base, at_edge, "IMPROVEMENT", workspace_root=tmp_path)
    res_ste = tr_par.evaluate_pareto_decision(base, drop_ste, "IMPROVEMENT", workspace_root=tmp_path)

    ws = tmp_path / "ws_stg_py"
    (ws / ".staging" / "lanes" / "la" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "la" / "scripts" / "lane_only.py").write_text("X = 1\n", encoding="utf-8")
    outside = tmp_path / "outside_stg"
    outside.mkdir()
    junc = ws / ".staging" / "junc_scripts"
    _create_dir_junction(junc, outside)
    try:
        has_junc = tr_par._has_active_staged_py(ws)
    finally:
        _remove_dir_junction(junc)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "real.py").write_text("X = 3\n", encoding="utf-8")

    cov_p = tmp_path / "cov_w3.json"
    cov_p.write_text(json.dumps({"files": {"scripts/zero.py": {"summary": {"num_branches": 0, "covered_branches": 0}}, "scripts/a.py": {"summary": {"num_branches": 4, "covered_branches": 3}}}, "totals": {"num_branches": 20, "covered_branches": 18}}), encoding="utf-8")
    res_py0, res_md = compute_diff_branch_coverage(cov_p, ["scripts/zero.py"]), compute_diff_branch_coverage(cov_p, ["nk_genome/README.md"])
    g_flag, f_flag = tr_par.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", has_python_diff=True, k_mut=0.0, c_branch=0.0), workspace_root=tmp_path)
    ws_lane = tmp_path / "ws_lane_only"
    (ws_lane / ".staging" / "lanes" / "la" / "scripts").mkdir(parents=True)
    (ws_lane / ".staging" / "lanes" / "la" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    lane_t0 = tr_par.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=ws_lane)
    (ws_lane / ".staging" / "scripts").mkdir(parents=True)
    (ws_lane / ".staging" / "scripts" / "root_m.py").write_text("X = 2\n", encoding="utf-8")
    got_pg = (
        "def _t1_pair_deltas" not in Path(tr_par.__file__).read_text(encoding="utf-8"), tr_par._t1_pair_deltas is helper_ops.evaluate_tier1_pairs,
        res_reg.verdict, res_reg.accepted, res_edge.accepted, res_edge.band_violations, res_ste.accepted,
        any(v.startswith("v_ste100:") for v in res_ste.band_violations), has_junc, tr_par._has_active_staged_py(ws),
        res_py0["found"], res_py0["diff_branch_coverage_pct"], res_py0["scope"], compute_diff_branch_coverage(cov_p, ["scripts/a.py"])["diff_branch_coverage_pct"], res_md["scope"], res_md["diff_branch_coverage_pct"],
        g_flag, "STATIC_PASS_FORBIDDEN_WITH_PYTHON_DIFF" in f_flag, lane_t0,
        "STATIC_PASS_FORBIDDEN_WITH_PYTHON_DIFF" in tr_par.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=ws_lane)[1],
        tr_par.evaluate_tier0_hard_gates(_mk_snap(global_branch_coverage=0.81), workspace_root=tmp_path),
        tr_par.evaluate_tier0_hard_gates(_mk_snap(global_branch_coverage=0.82), workspace_root=tmp_path),
        tr_par.evaluate_tier0_hard_gates(_mk_snap(intent_track="DOC_TRACK", global_branch_coverage=0.50, k_mut=0.0, c_branch=0.0), workspace_root=tmp_path),
    )
    assert got_pg == (True, True, "REJECT_TIER1_REGRESSION", False, True, (), False, True, False, True, True, None, "diff", 75.0, "totals", 90.0, 0, True, (1, ()), True, (0, ("global_c_branch>=0.82",)), (1, ()), (1, ()))


@pytest.mark.fast
def test_m3_mutation_guard_journal_cleanup_and_escape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-013] Copre MultiBatchJournalV3 cleanup retry/reparse/escape e BatchJournalV2 rollback/recovery/orphan."""
    import _internal.win32_2pc_engine.journal as jm

    c1, c3, c4 = tmp_path / "c1", tmp_path / "c3", tmp_path / "c4"
    (c1.mkdir(), c3.mkdir(), c4.mkdir())
    jf_none = c1 / "j_none.json"
    jf_none.write_text("{}", encoding="utf-8")
    jm.MultiBatchJournalV3.cleanup_batch(jf_none, batch_dir=None)
    assert not jf_none.exists()

    sleeps: list[float] = []
    monkeypatch.setattr(jm.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(jm._consts, "RETRY_ATTEMPTS_IO", 3)
    jf_st, bd_st = c3 / "j_st.json", tmp_path / "bd_st"
    jf_st.write_text("{}", encoding="utf-8")
    bd_st.mkdir()
    monkeypatch.setattr(jm, "safe_rmtree", lambda *_a, **_kw: None)
    jm.MultiBatchJournalV3.cleanup_batch(jf_st, batch_dir=bd_st)
    assert len(sleeps) == 2

    bd_rep, jf_rep = tmp_path / "bd_rep", c4 / "j_rep.json"
    bd_rep.mkdir(); jf_rep.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(jm, "is_reparse_entry", lambda p: Path(p) == bd_rep)
    with pytest.raises(TwoPhaseCommitError, match="Reparse"):
        jm.MultiBatchJournalV3.cleanup_batch(jf_rep, batch_dir=bd_rep)
    monkeypatch.undo()

    repo_j = tmp_path / "j_esc"
    act_dir = jm.MultiBatchJournalV3.get_active_batches_dir(repo_j)
    act_dir.mkdir(parents=True)
    outside = tmp_path / "outside_v"
    outside.mkdir(); (outside / "keep.txt").write_text("safe", encoding="utf-8")
    (act_dir / "esc_out.json").write_text(json.dumps({"batch_id": "b1", "state": "FINALIZED", "batch_dir": str(outside)}), encoding="utf-8")
    (act_dir / "esc_self.json").write_text(json.dumps({"batch_id": "b2", "state": "FINALIZED", "batch_dir": str(act_dir)}), encoding="utf-8")
    esc_out = {Path(o["journal_file"]).name: o["action"] for o in jm.MultiBatchJournalV3.recover_all_batches(repo_j)}
    assert (esc_out["esc_out.json"], esc_out["esc_self.json"], (outside / "keep.txt").is_file()) == ("ERROR", "ERROR", True)

    root = tmp_path / "ws_jrn"
    root.mkdir()
    f_ex, f_new = root / "ex.txt", root / "new.txt"
    f_ex.write_text("PRE", encoding="utf-8")
    _bid, j_root, b_dir = w2_jrn.BatchJournalV2.begin_batch(root, [("ex.txt", f_ex), ("ex.txt", f_ex), ("new.txt", f_new)])
    f_ex.write_text("MOD", encoding="utf-8"); f_new.write_text("CREATED", encoding="utf-8")
    manifest = json.loads((j_root / "active_batch.json").read_text(encoding="utf-8"))
    restored = w2_jrn.BatchJournalV2.rollback_from_manifest(manifest, b_dir)
    assert (len(restored), f_ex.read_text(encoding="utf-8"), not f_new.exists()) == (2, "PRE", True)
    bad_m = {"entries": [{"target_path": str(f_ex), "existed_before": True, "preimage_file": str(tmp_path / "miss.bin")}]}
    with pytest.raises(TwoPhaseCommitError, match="Pre-immagine journal mancante"):
        w2_jrn.BatchJournalV2.rollback_from_manifest(bad_m)
    w2_jrn.BatchJournalV2.cleanup_journal(j_root, b_dir)

    root2 = tmp_path / "ws_jrec"
    root2.mkdir()
    tgt = root2 / "data.txt"
    tgt.write_text("SAFE", encoding="utf-8")
    _bid2, j_root2, _b_dir2 = w2_jrn.BatchJournalV2.begin_batch(root2, [("data.txt", tgt)])
    tgt.write_text("DIRTY", encoding="utf-8")
    (j_root2 / "orphan_dir").mkdir(parents=True)
    rec, norms = w2_jrn.BatchJournalV2.recover_crashed_batches(root2)
    assert (len(rec), rec[0]["action"], tgt.read_text(encoding="utf-8"), len(norms)) == (1, "ROLLED_BACK_BATCH", "SAFE", 1)
    (j_root2 / "active_batch.json").parent.mkdir(parents=True, exist_ok=True)
    (j_root2 / "active_batch.json").write_text("{corrupt", encoding="utf-8")
    assert w2_jrn.BatchJournalV2.recover_crashed_batches(root2)[0][0]["action"] == "ERROR"
    w2_jrn.BatchJournalV2.cleanup_journal(j_root2)


@pytest.mark.fast
def test_w0_complete_gov_denylist_and_preflight_norm(tmp_path: Path) -> None:
    """[C-012] [C-013] Verifica strip_rel_dot_prefix su dot-dir, preflight _norm_rel e denylist governance completa."""
    from _internal.nk_common.dag_wave_scheduler import _norm_rel_key
    from _internal.nk_common.isolated_test_runner import _norm_cov_rel
    from _internal.nk_common.dag_wave_scheduler import _norm_rel

    assert [
        strip_rel_dot_prefix("./.agents/hooks.json"),
        strip_rel_dot_prefix("././.github/ci.yml"),
        strip_rel_dot_prefix("/.staging/lanes/a.py"),
        _norm_rel_key("./.agents/a.md"),
        _norm_cov_rel("./.github/w.py"),
    ] == [
        ".agents/hooks.json",
        ".github/ci.yml",
        ".staging/lanes/a.py",
        ".agents/a.md",
        ".github/w.py",
    ]
    assert _norm_rel("./.staging/x.py") == ".staging/x.py"
    hub = tmp_path / "hub_gov"
    (hub / ".agents" / "skills").mkdir(parents=True)
    ext = tmp_path / "ext_app"
    (ext / "src_app").mkdir(parents=True)
    gov_targets = (
        ".agents/plugins/nk-gate/hooks.json", ".agents/plugins/nk-gate/rules/AGENTS.md",
        ".agents/plugins.json", ".agents/AGENTS.md", "scripts/dast_sandbox_runner.py",
        "scripts/_boot.py", "scripts/platform_runner.py", "scripts/rsi_convergence_engine.py",
        "scripts/vibe_sprint_router.py", "scripts/nk_session_bootstrap.py",
        "scripts/builder_mutation_gate.py", "scripts/_internal/dast_sandbox_runner/runner.py",
        "scripts/_internal/quality_baseline_manager/ratchet.py", "scripts/_internal/nk_transcript_tools/cli.py",
        "scripts/_internal/nk_hook_gate/pre_invocation.py", "scripts/_internal/vibe_sprint_router/router_core.py",
        "scripts/_internal/nk_session_bootstrap/bootstrap.py",
        "scripts/_internal/builder_mutation_gate/audit_mode.py",
    )
    assert all(is_protected_governance_path(p, repo_root=hub) for p in gov_targets)
    assert all(is_protected_governance_path(p, repo_root=ext) for p in gov_targets)
    assert (is_protected_governance_path("tests/test_u.py", repo_root=hub), is_protected_governance_path("tests/test_u.py", repo_root=ext)) == (True, False)


@pytest.mark.fast
def test_w0_delta_regate_xfailed_audit_scope_telemetry_and_mirror_reparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-014] Verifica xfailed>0 fail, _audit_scripts_tree scoped, telemetry >4096B e reparse mirror fail-closed."""
    from _internal.nk_common.nvme_base_cache import _mirror_project_base
    from _internal.win32_2pc_engine.delta_regate import _audit_scripts_tree, _eval_fast_mode_invariants
    from _internal.win32_2pc_engine.tensor_session_guard import compute_live_chain_anchor_sha256

    ok_pm = {"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}
    assert _eval_fast_mode_invariants(ok_pm, True, True, 0)[0] is True
    assert _eval_fast_mode_invariants({**ok_pm, "xfailed": 1}, True, True, 0)[0] is False

    prod, mir, stg = tmp_path / "prod_scope", tmp_path / "mir_scope", tmp_path / "prod_scope" / ".staging" / "lanes" / "l_scope"
    for base in (prod, mir, stg):
        (base / "scripts").mkdir(parents=True, exist_ok=True)
    (mir / "scripts" / "unmodified_eval.py").write_text("X = eval('1+1')\n", encoding="utf-8")
    (mir / "scripts" / "clean_mod.py").write_text("X = 2\n", encoding="utf-8")
    (stg / "scripts" / "clean_mod.py").write_text("X = 2\n", encoding="utf-8")
    rep_audit = _audit_scripts_tree(mir, prod_root=prod, staging_dir=stg)
    assert (rep_audit["passed"], rep_audit["violations"]) == (True, [])

    repo_t = tmp_path / "tel_repo"
    (repo_t / "nk_tracking").mkdir(parents=True)
    long_line = json.dumps({"seq": 1, "pad": "z" * 5500})
    (repo_t / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"seq":0}\n' + long_line + "\n\n", encoding="utf-8")
    empty_sha, empty_tree = hashlib.sha256(b"").hexdigest(), hashlib.sha256(b"{}").hexdigest()
    expected_anchor = hashlib.sha256(f"{empty_sha}|{empty_tree}|{empty_tree}|{empty_tree}|{long_line}".encode("utf-8")).hexdigest()
    assert compute_live_chain_anchor_sha256(repo_t) == expected_anchor

    proj = tmp_path / "proj_mir"
    (proj / "scripts").mkdir(parents=True)
    (proj / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    outside, sys_tmp = tmp_path / "outside_cache", tmp_path / "sys_tmp_rep"
    outside.mkdir(parents=True)
    sys_tmp.mkdir(parents=True)
    junc_cache = sys_tmp / "nk_nvme_base_cache"
    _create_dir_junction(junc_cache, outside)
    for ev in ("TEMP", "TMP", "TMPDIR", "LOCALAPPDATA"):
        monkeypatch.setenv(ev, str(sys_tmp))
    monkeypatch.setattr(tempfile, "tempdir", str(sys_tmp))
    try:
        with pytest.raises(OSError, match="Reparse"):
            _mirror_project_base(proj, tmp_path / "dst_mir")
    finally:
        _remove_dir_junction(junc_cache)


@pytest.mark.fast
def test_w2_oracle_bridge_and_v_eff_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-018][C-081] Verifica oracle_bridge twin_mm, gt14/twin fail-closed e duration_s_override v_eff parity."""
    from _internal.tensor_rsi import oracle_bridge as tr_ora

    res_base = {
        "g_hard": 1, "q_v2": 91.0, "certification_tier": "CERTIFIED_PASS", "has_python_diff": True, "twin_mismatches_count": 2,
        "checks": {"benchmark_suite": {"tests_total": 10, "tests_passed": 10, "diff_branch_coverage_pct": 86.0, "true_branch_coverage_pct": 72.0}, "mutation_gate": {"kill_rate": 0.9}, "quality_diff_and_frontend": {"semantic_drift_findings": 1}, "gt14_crit01_governance": {"other": 1}, "twin_manifest_parity": {"passed": True, "mismatches": ["m1"]}},
    }
    snap_a = tr_ora.snapshot_from_oracle_result(res_base, "CODE_TRACK")
    snap_strict = tr_ora.snapshot_from_oracle_result({"g_hard": 1, "q_v2": 90.0, "certification_tier": "CERTIFIED_PASS", "checks": {}}, "CODE_TRACK", strict_verify=True)
    snap_nonstrict = tr_ora.snapshot_from_oracle_result({"g_hard": 1, "q_v2": 90.0, "certification_tier": "CERTIFIED_PASS", "checks": {}}, "CODE_TRACK", strict_verify=False)
    snap_cov = tr_ora.snapshot_from_oracle_result({"g_hard": 1, "q_v2": 90.0, "certification_tier": "CERTIFIED_PASS", "checks": {"benchmark_suite": {"tests_total": 5, "tests_passed": 5, "diff_branch_coverage_pct": 85.0}, "coverage_report": {"passed": True, "true_branch_coverage_pct": 75.0}, "gt14_crit01_governance": {"skipped": True}, "twin_manifest_parity": {"passed": True, "mismatches": []}}}, "CODE_TRACK")

    ws = tmp_path / "ws_veff"
    (ws / ".staging").mkdir(parents=True)
    snap_ov = tr_ora.snapshot_from_oracle_result({"g_hard": 1, "q_v2": 90.0, "duration_s": 0.05, "checks": {}}, "DOC_TRACK", duration_s_override=28.0)
    snap_raw = tr_ora.snapshot_from_oracle_result({"g_hard": 1, "q_v2": 90.0, "duration_s": 0.05, "checks": {}}, "DOC_TRACK")

    class _StubEngine:
        def __init__(self, **_k: Any) -> None:
            pass
        def verify_ecosystem(self, **_k: Any) -> Dict[str, Any]:
            if _k.get("test_report") is not None:
                return {"g_hard": 1, "q_v2": 88.0, "duration_s": 0.05, "certification_tier": "STATIC_PASS", "checks": {"benchmark_suite": {"executed": True, "tests_total": 1}}}
            if _k.get("run_pytest"):
                return {"g_hard": 1, "q_v2": 88.0, "duration_s": 0.05, "certification_tier": "STATIC_PASS", "checks": {"benchmark_suite": {"executed_pytest": True, "tests_total": 1}}}
            return {"g_hard": 1, "q_v2": 88.0, "duration_s": None, "unmeasured_components": ["benchmark_suite"], "certification_tier": "STATIC_PASS", "checks": {}}

    monkeypatch.setattr(tr_ora, "RSIConvergenceEngine", _StubEngine)
    snap_skip, _ = tr_ora.evaluate_ecosystem_ro(ws, intent_track="DOC_TRACK", run_pytest=False, test_report=None, loc_delta=0, assert_count=0, doc_link_count=0)
    snap_run, _ = tr_ora.evaluate_ecosystem_ro(ws, intent_track="DOC_TRACK", run_pytest=True, loc_delta=0, assert_count=0, doc_link_count=0)
    snap_rep, _ = tr_ora.evaluate_ecosystem_ro(ws, intent_track="DOC_TRACK", run_pytest=False, test_report={"tests_total": 1, "tests_passed": 1}, loc_delta=0, assert_count=0, doc_link_count=0)
    got_ob = (
        snap_a.scope_creep, snap_a.primary.semantic_drift_count, snap_a.gt14_governance_ok, snap_a.twin_parity_ok,
        snap_a.has_python_diff, snap_a.primary.c_branch, snap_a.global_branch_coverage,
        snap_strict.gt14_governance_ok, snap_strict.twin_parity_ok, snap_nonstrict.gt14_governance_ok, snap_nonstrict.twin_parity_ok,
        snap_cov.global_branch_coverage, snap_cov.gt14_governance_ok, snap_cov.twin_parity_ok,
        snap_ov.secondary.v_eff, snap_raw.secondary.v_eff > 0.99,
        tr_ora._resolve_ro_duration_override({"checks": {}, "unmeasured_components": ["benchmark_suite"]}, False, None),
        tr_ora._resolve_ro_duration_override({"checks": {"benchmark_suite": {"executed_pytest": True}}}, False, None),
        tr_ora._resolve_ro_duration_override({"checks": {}}, True, None),
        math.isclose(snap_skip.secondary.v_eff, 0.5, rel_tol=1e-6), snap_run.secondary.v_eff > 0.99, snap_rep.secondary.v_eff > 0.99,
    )
    assert got_ob == (1, 2, 0, 0, True, 0.86, 0.72, 0, 0, 1, 1, 0.75, 1, 1, 0.5, True, 28.0, None, None, True, True, True)


@pytest.mark.fast
def test_c013_guards_ratchet_and_materializer_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013][C-018][C-019] Copre guards_ratchet dual schema/ADS e materializer NVMe/rollback/commit."""
    from _internal.win32_2pc_engine import guards_ratchet as gr

    with pytest.raises(TwoPhaseCommitError):
        gr._coerce_finite_pass_rate(True)
    with pytest.raises(TwoPhaseCommitError):
        gr._coerce_finite_pass_rate(float("nan"))
    mets, pct, tot = gr._extract_dual_schema_baseline({"total_tests": 10, "pass_rate_pct": 100.0, "failed_tests": 0})
    dict_v = gr._verify_dict_baseline_ratchet({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 5}}}, None, lambda _p: [])["verdict"]
    dst_bl, stg_bl = tmp_path / "nk_tracking" / "quality_baseline.json", tmp_path / ".staging" / "nk_tracking" / "quality_baseline.json"
    dst_bl.parent.mkdir(parents=True); stg_bl.parent.mkdir(parents=True)
    dst_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 5}}}), encoding="utf-8")
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 6}}}), encoding="utf-8")
    bl_tot = gr._verify_quality_baseline_ratchet(dst_bl, stg_bl)["total_tests"]
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 95.0}}}), encoding="utf-8")
    for exc_call, rx in ((lambda: gr._verify_quality_baseline_ratchet(dst_bl, stg_bl), "100.0%"), (lambda: gr._validate_entry_name("a.txt:evil"), "ADS"), (lambda: gr._validate_entry_name("bad_space "), "Win32")):
        with pytest.raises(TwoPhaseCommitError, match=rx):
            exc_call()

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    for bad_r, rx_r in (("C:/bad.py", "non confinato"), ("../escape.py", "traversal")):
        with pytest.raises(ValueError, match=rx_r):
            tr_mat._validate_rel_path(bad_r)
    cand_dir = tr_mat.resolve_candidate_dir("SID_1", "CAND_1")
    (cand_dir / "scripts").mkdir(parents=True)
    (cand_dir / "scripts" / "x.py").write_text("X = 42\n", encoding="utf-8")
    ws = tmp_path / "ws_mat"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l1" / "scripts" / "base.py").write_text("B = 1\n", encoding="utf-8")
    res, sha, info = tr_mat.materialize_and_evaluate(ws, "SID_1", "CAND_1", lambda stg_d: (stg_d / "scripts" / "x.py").is_file(), eval_in_nvme=True, lane_id="l1")

    ws_rb = tmp_path / "ws_mat_rb"
    (ws_rb / ".staging").mkdir(parents=True)
    cand_d2 = tr_mat.resolve_candidate_dir("s_mat", "c_mat")
    (cand_d2 / "sub").mkdir(parents=True)
    (cand_d2 / "sub" / "f.py").write_text("Z = 1\n", encoding="utf-8")
    val, cand_sha, info2 = tr_mat.materialize_and_evaluate(ws_rb, "s_mat", "c_mat", lambda: (ws_rb / ".staging" / "sub" / "f.py").is_file(), eval_in_nvme=False, snapshot_base_dir=tmp_path / "snaps")
    pre_rb_gone = not (ws_rb / ".staging" / "sub" / "f.py").exists()
    out_sha = tr_mat.commit_accepted_candidate(ws_rb, "s_mat", "c_mat", cand_sha, snapshot_base_dir=tmp_path / "snaps")
    got_gm = (pct, tot, mets["unit_tests_total"], mets["failed_tests"], dict_v, bl_tot, tr_mat._validate_rel_path("scripts\\x.py"), res, len(sha), info["nvme_lock_free"], "materialized" in info, (ws / ".staging" / "lanes" / "l1" / "scripts" / "x.py").exists(), val, info2["rolled_back"], pre_rb_gone, out_sha == cand_sha, (ws_rb / ".staging" / "sub" / "f.py").is_file())
    assert got_gm == (100.0, 10, 10, 0, "PASS", 6, "scripts/x.py", True, 64, True, True, False, True, True, True, True, True)


@pytest.mark.fast
def test_c017_co_executor_fsm_e2e_gate2_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-017][C-081] Copre TensorRSICoExecutor FSM E2E, Gate 2 block evaluate/decide (stall/SAST), abort e CLI."""
    from _internal.tensor_rsi import co_executor as ce

    _ = isolated_nk_env
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "co_trsi.key"))
    ws = tmp_path / "ws_co"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    exec_obj = ce.TensorRSICoExecutor(workspace_root=ws)
    st0 = exec_obj.execute_step("status").phase

    base_s, cand_s = _mk_snap(q_v2=88.0, v_sec_hyg=0.80), _mk_snap(q_v2=96.0, v_sec_hyg=0.92, v_qual=0.92, v_eff=0.92, v_ste100=0.92)
    hyps = [
        {"hypothesis_id": "H1", "statement": "fix A", "target_ref": "scripts/m.py:1", "falsification_test": "pytest -k a"},
        {"hypothesis_id": "H2", "statement": "fix B", "target_ref": "scripts/m.py:2", "falsification_test": "pytest -k b"},
    ]
    s3 = exec_obj.execute_step("propose", ticket=exec_obj.execute_step("diagnose", ticket=exec_obj.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s).ticket, input_data={"hypotheses": hyps, "scope_files": ["scripts/m.py"]}).ticket)
    s5 = exec_obj.execute_step("decide", ticket=exec_obj.execute_step("evaluate", ticket=s3.ticket, candidate_snapshot=cand_s).ticket)
    s6 = exec_obj.execute_step("record", ticket=s5.ticket)

    with pytest.raises(ce.TicketAuthError, match="ORACLE_BYPASS_BLOCKED"):
        exec_obj.execute_step("intake", input_data={"baseline_snapshot": {}})
    s_ab = exec_obj.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
    ab_ph = exec_obj.execute_step("abort", ticket=s_ab.ticket).phase

    rc_ok = ce.run_tensor_cli(["--step", "status", "--root", str(tmp_path), "--json"])
    out_ok = json.loads(capsys.readouterr().out)
    rc_err = ce.run_tensor_cli(["--step", "diagnose", "--root", str(tmp_path), "--ticket", "bad_tkt", "--json"])
    out_err = json.loads(capsys.readouterr().out)

    g3_p = exec_obj.execute_step("propose", ticket=exec_obj.execute_step("diagnose", ticket=exec_obj.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s).ticket, input_data={"hypotheses": hyps, "scope_files": ["scripts/m.py"]}).ticket)
    g4 = exec_obj.execute_step("evaluate", ticket=g3_p.ticket, input_data={"files_map": {"m.py": "x=1"}, "stall_count": 2}, candidate_snapshot=cand_s)
    g5 = exec_obj.execute_step("decide", ticket=g4.ticket)
    exec_obj.execute_step("abort", ticket=g5.ticket)
    a3 = exec_obj.execute_step("propose", ticket=exec_obj.execute_step("diagnose", ticket=exec_obj.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s).ticket, input_data={"hypotheses": hyps, "scope_files": ["scripts/m.py"]}).ticket)
    a4 = exec_obj.execute_step("evaluate", ticket=a3.ticket, input_data={"files_map": {}}, candidate_snapshot=_mk_snap(sast_critical=1, q_v2=96.0))
    exec_obj.execute_step("abort", ticket=a4.ticket)
    b3 = exec_obj.execute_step("propose", ticket=exec_obj.execute_step("diagnose", ticket=exec_obj.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s).ticket, input_data={"hypotheses": hyps, "scope_files": ["scripts/m.py"]}).ticket)
    b4 = exec_obj.execute_step("evaluate", ticket=b3.ticket, input_data={"files_map": {"m.py": "x=3"}}, candidate_snapshot=cand_s)
    b5 = exec_obj.execute_step("decide", ticket=b4.ticket)
    got_ce = (
        st0, s5.status, s6.phase, exec_obj.execute_step("status", ticket=s6.ticket).phase, ab_ph, rc_ok, out_ok["phase"], rc_err, out_err["status"],
        g4.step_seq, g5.step_seq, getattr(g5.gate_status, "gate_details", {}).get("GATE_4_PRESERVATION"),
        g4.status, g5.status, getattr(g5.pareto_decision, "verdict", None), getattr(g5.pareto_decision, "accepted", None),
        getattr(g5.pareto_decision, "band_violations", None), "TARGETED_REPLAN" in str(getattr(g5.pareto_decision, "rationale", "")),
        a4.status, b4.status, b5.status, getattr(b5.pareto_decision, "accepted", None),
    )
    assert got_ce == ("NONE", "OK", "RECORDED", "RECORDED", "ABORTED", 0, "NONE", 2, "ERROR", g3_p.step_seq + 1, g4.step_seq + 1, True, "HALT", "REJECT", "REJECT_TIER0_HARD_GATE", False, ("RSI_GATE_2_BLOCKED",), True, "HALT", "OK", "OK", True)


@pytest.mark.fast
def test_c013_sublane_consolidator_all_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-013][W2] Copre sublane_consolidator: discover, disjoint merge, F-11 mutex, F-15 deletes e snapshot rollback."""
    from _internal.win32_2pc_engine import sublane_consolidator as sc

    repo = tmp_path / "repo_sub"
    (repo / ".staging" / "lanes" / "par_a" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "par-b" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "bad!name").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "par_a" / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "par-b" / "scripts" / "b.py").write_text("B = 2\n", encoding="utf-8")
    found = sc.discover_sublanes(repo, "par")
    merged, dels, conflicts = sc._detect_and_collect_disjoint_merge(repo, found)
    (repo / ".staging" / "lanes" / "par_a" / "scripts" / "b.py").write_text("X = 1\n", encoding="utf-8")
    _, _, conf2 = sc._detect_and_collect_disjoint_merge(repo, found)
    tmp_m = tmp_path / "tmp_m"
    hashes = sc._materialize_tmp_with_hashes(repo, tmp_m, merged, ["scripts/old.py"])
    parent_stg, snap_d = repo / ".staging" / "lanes" / "par", tmp_path / "snap_p"
    (parent_stg / "scripts").mkdir(parents=True)
    (parent_stg / "scripts" / "orig.py").write_text("ORIG = 1\n", encoding="utf-8")
    existed = sc._snapshot_parent_staging(parent_stg, snap_d)
    (parent_stg / "scripts" / "orig.py").write_text("CORRUPT\n", encoding="utf-8")
    sc._restore_parent_staging_snapshot(parent_stg, snap_d, existed)
    got_sc = (sc.is_sublane_of("par_sub1", "par"), sc.is_sublane_of("par", "par"), [s[0] for s in found], len(merged), dels, conflicts, len(conf2), len(hashes), (tmp_m / ".deleted_files.json").is_file(), sc._run_structural_merge_check(tmp_m, "par")["passed"], (parent_stg / "scripts" / "orig.py").read_text(encoding="utf-8"))
    assert got_sc == (True, False, ["par-b", "par_a"], 2, [], [], 1, 2, True, True, "ORIG = 1\n")

    repo_f = tmp_path / "repo_w2_sc"
    sub, par = repo_f / ".staging" / "lanes" / "par_sub1", repo_f / ".staging" / "lanes" / "par"
    (sub / "docs").mkdir(parents=True); (par / "docs").mkdir(parents=True)
    (par / "docs" / "keep.md").write_text("orig\n", encoding="utf-8")
    (sub / "docs" / "new.md").write_text("new\n", encoding="utf-8")
    (sub / ".deleted_files.json").write_text('["docs/old.md"]', encoding="utf-8")
    mutex_log: list[str] = []

    class _FakeMutex:
        def __init__(self, name: str, **_kw: object) -> None:
            self.name = name
        def __enter__(self) -> "_FakeMutex":
            mutex_log.append(f"enter:{self.name}")
            return self
        def __exit__(self, *_a: object) -> None:
            mutex_log.append(f"exit:{self.name}")

    monkeypatch.setattr(sc, "Win32NamedMutex", _FakeMutex)
    res_f = sc.consolidate_sublanes_and_promote(repo_f, "par", merge_only=True, cleanup_sublanes=False, release_sublanes=False)
    assert (res_f["passed"], res_f["merged_deletes"], len(mutex_log), mutex_log[0].startswith("enter:Local\\NK_SublaneMerge_"), json.loads((par / ".deleted_files.json").read_text(encoding="utf-8"))) == (True, ["docs/old.md"], 2, True, ["docs/old.md"])
    monkeypatch.setattr(sc, "_materialize_parent_verified", lambda *_a, **_k: _raise_exc(RuntimeError, "boom"))
    (par / ".deleted_files.json").unlink(); (par / "docs" / "new.md").unlink()
    with pytest.raises(RuntimeError, match="boom"):
        sc.consolidate_sublanes_and_promote(repo_f, "par", merge_only=True, cleanup_sublanes=False, release_sublanes=False)
    assert (par / "docs" / "keep.md").read_text(encoding="utf-8") == "orig\n"


@pytest.mark.fast
def test_c013_promoter_helpers_and_w1a_lane_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013][C-014][C-081] Copre quarantine_staging, deletions, governance, lock errors, preimage e parent refresh HMAC."""
    from _internal.nk_common import lane_registry as lr
    lri = lr
    from _internal.win32_2pc_engine import promoter as ph

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "tmp_q"))
    repo = tmp_path / "repo_ph"
    (repo / ".staging" / "scripts").mkdir(parents=True); (repo / "scripts").mkdir(parents=True); (repo / "tests").mkdir(parents=True); (repo / "nk_tracking").mkdir(parents=True)
    (repo / ".staging" / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    q_res = ph.quarantine_staging(repo)
    (repo / "scripts" / "dead.py").write_text("D = 1\n", encoding="utf-8")
    del_m = repo / ".staging" / ".deleted_files.json"
    del_m.write_text('["scripts/dead.py"]', encoding="utf-8")
    del_first = ph.collect_validated_deletions(del_m, repo, repo.resolve(), False)[0][0]
    del_m.write_text('["nk_tracking/oracle_lock.json"]', encoding="utf-8")
    pn, cp = repo / "PATCH_NOTES.md", repo / "nk_tracking" / "checkpoint_1.json"
    pn.write_text("# Notes\n## `[1.0.0]` Init\n- base\n", encoding="utf-8"); cp.write_text("{}", encoding="utf-8")
    tu = repo / "tests" / "test_a.py"
    tu.write_text("def test_a():\n    assert True\n", encoding="utf-8")
    write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", {"test_a.py": compute_lf_sha256(tu)})
    tu.write_text("def test_a():\n    assert False\n", encoding="utf-8")
    for fn, rx in (
        (lambda: ph.collect_validated_deletions(del_m, repo, repo.resolve(), False), "governance"),
        (lambda: ph._enforce_staged_payload_governance(Path("PATCH_NOTES.md"), "PATCH_NOTES.md", "patch_notes.md", pn, b"# Notes\n## `[2.0.0]` New\n", False, None, None, repo_root=repo), "PATCH_NOTES.md"),
        (lambda: ph._enforce_staged_payload_governance(Path("nk_tracking/checkpoint_1.json"), "nk_tracking/checkpoint_1.json", "nk_tracking/checkpoint_1.json", cp, b"{}", False, None, None, repo_root=repo), "governance"),
        (lambda: w2_lr.verify_impacted_locks_pre_swap(repo, ["tests/test_a.py"]), "PRE_SWAP_ORACLE_LOCK_INVALID"),
    ):
        with pytest.raises(TwoPhaseCommitError, match=rx):
            fn()

    fa, fb_p, pre_dir = tmp_path / "ex_w4.txt", tmp_path / "new_w4.txt", tmp_path / "preimages"
    fa.write_text("PRE_W4", encoding="utf-8"); pre_dir.mkdir()
    entries = w2_jrn.BatchJournalV2.collect_preimage_entries([("ex_w4.txt", fa), ("ex_w4.txt", fa), ("new_w4.txt", fb_p)], pre_dir)
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "lr.key"))
    now_box = [1_750_000_000.0]
    monkeypatch.setattr(lr.time, "time", lambda: now_box[0])
    r1, r2, r3 = tmp_path / "r1", tmp_path / "r2", tmp_path / "r3"
    (r1.mkdir(), r2.mkdir(), r3.mkdir())
    reg = lr.register_lane(r2, "lane_child", "cid_sub", parent_cid="cid_par", lease_ttl_sec=60.0, base_repo_seq=7)
    seq_hit, seq_miss = w2_cto._lookup_lane_base_seq(r2, "lane_child"), w2_cto._lookup_lane_base_seq(r2, "w4_g1_missing")
    now_box[0] = reg["lease_expires_at"] + 30.0
    got_lr = (
        q_res["quarantined_count"], not (repo / ".staging" / "scripts" / "x.py").exists(), del_first,
        len(entries), entries[0]["existed_before"], entries[1]["existed_before"], entries[0]["preimage_sha256"], Path(entries[0]["preimage_file"]).is_file(),
        seq_hit, seq_miss, lr.refresh_owner_lanes_lease(r3, "cid_par"), lr.refresh_owner_lanes_lease(r2, "cid_par"), lr.refresh_owner_lanes_lease(r2, "cid_other"),
        lr.get_lane_record(r2, "lane_child", redact_owner=False) is not None,
    )
    assert got_lr == (1, True, "scripts/dead.py", 2, True, False, hashlib.sha256(b"PRE_W4").hexdigest(), True, 7, None, 0, 1, 0, True)
    lr.release_lane(r2, "lane_child", None, force=True)
    reg_path_r1 = lri.resolve_lane_registry_path(r1)
    reg_path_r1.write_text(json.dumps({"version": 1, "lanes": {}}), encoding="utf-8")
    with pytest.raises(PermissionError, match="Integrita HMAC"):
        lri._load_registry_unlocked(reg_path_r1)



@pytest.mark.fast
def test_c014_c020_delta_regate_and_orchestrator_outcomes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-014][C-020] Copre delta_regate, _eval_regate_baseline, orchestrator outcomes, base_seq=-1 fail-closed e rebase."""
    from _internal.nk_common import commit_train_store as cts

    h = {"seq": 2, "seqlock_seq": 4, "last_record_hash": "a", "hmac_sha256": "b"}
    pm = w2_dr._extract_pytest_metrics({"passed": 8, "failed": 1, "errors": 1, "skipped": 0, "xfailed": 0, "deselected": 2, "duration_s": 1.5})
    pm_nest = w2_dr._extract_pytest_metrics({"metrics": {"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, "duration_s": 0.4})
    bl_p, bad_bl = tmp_path / "quality_baseline.json", tmp_path / "bad_bl.json"
    bl_p.write_text(json.dumps({"metrics": {"unit_tests_total": {"value": 5}, "unit_tests_pass_pct": {"value": 100.0}, "true_branch_coverage_pct": {"value": 70.0}}}), encoding="utf-8")
    bad_bl.write_text("{corrupt", encoding="utf-8")
    fail_o = w2_cto._fail_outcome("REGATE_FAILED", "l1", "err", rebases=1, barrier=True)
    ok_o = w2_cto._build_success_outcome("l1", {"batch_id": "b1", "committed_seq": 3, "committed_files": [{"relative_path": "a.py"}]}, 0, False)
    with pytest.raises(ValueError, match="base_seq"):
        w2_cto._resolve_effective_base_seq(tmp_path, "l1", True, key_path=None)

    root = tmp_path / "ws_cto"
    (root / ".staging" / "lanes" / "l1").mkdir(parents=True)
    (root / ".staging" / "lanes" / "l1" / "a.txt").write_text("hi", encoding="utf-8")
    reg_fail = w2_cto.run_commit_train_promote(root, lane_id="l1", base_seq=0, run_gates_fn=lambda _m, _s: {"passed": False, "violations": ["bad"]}).status
    monkeypatch.setattr(w2_cto, "_execute_l1_cas_promote", lambda *_a, **_k: (True, None))
    res_reb = w2_cto.run_commit_train_promote(root, lane_id="l1", base_seq=0, max_rebases=1, run_gates_fn=lambda m_d, s: {"passed": bool(w2_dr._audit_scripts_tree(m_d).get("passed", False)), "validated_seq": s, "violations": []})

    repo_ct = tmp_path / "repo_ct_base"
    (repo_ct / ".staging" / "lanes" / "l_ct").mkdir(parents=True)
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "ct_store"))
    key_ct = cts.ensure_commit_train_hmac_key(tmp_path / "ct_k.key")
    cts.append_commit_train_entry(repo_ct, batch_id="b1", lane_id="l_other", milestone="M1", committed_files=[], deleted_files=[], staging_manifest_sha256="a" * 64, key_path=key_ct)
    with pytest.raises(ValueError, match="base_repo_seq"):
        w2_cto._resolve_effective_base_seq(repo_ct, "l_ct", -1, key_path=key_ct)

    got_dr = (
        w2_dr._is_seqlock_pending({"seqlock_writing": True}), w2_dr._is_seqlock_pending({"seqlock_seq": 3}), w2_dr._is_seqlock_pending({"seqlock_seq": 4}),
        w2_dr._heads_seqlock_consistent(h, dict(h)), w2_dr._heads_seqlock_consistent(h, {**h, "seq": 3}),
        pm["total"], pm["failed"], pm["deselected"], pm_nest["total"], w2_dr._has_filter_flags(["-m", "fast"]),
        w2_dr._has_complete_coverage({"statement_coverage_pct": 90.0, "true_branch_coverage_pct": 85.0, "combined_coverage_pct": 88.0}),
        w2_dr._eval_fast_mode_invariants(pm_nest, True, False, 0)[0],
        w2_dr._eval_regate_baseline(bl_p, {"passed": 5, "failed": 0, "skipped": 0, "total": 5, "duration_s": 0.5, "coverage": None}, True, True, 0)[0],
        w2_dr._eval_regate_baseline(tmp_path / "missing_bl.json", pm_nest, True, True, 0)[0],
        w2_dr._eval_regate_baseline(bad_bl, pm_nest, True, True, 0)[0],
        fail_o.passed, fail_o.priority_barrier_used, ok_o.passed, ok_o.committed_seq,
        w2_cto._resolve_effective_base_seq(tmp_path, "l1", 7, key_path=None), w2_cto._resolve_effective_base_seq(tmp_path, "l1", -1, key_path=None),
        w2_cto.run_commit_train_promote(tmp_path, lane_id="").status, reg_fail, res_reb.status, res_reb.rebase_attempts,
    )
    assert got_dr == (True, True, False, True, False, 10, 2, 2, 5, True, True, False, True, True, False, False, True, True, 3, 7, 0, "INVALID_LANE", "REGATE_FAILED", "MAX_REBASES_EXCEEDED", 2)


@pytest.mark.fast
def test_c017_step_handlers_z3_novelty_conservation_and_record_cas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[C-017] Copre Z3 halt, NoveltyGate duplicate reject, conservation fail e handle_record CAS-before-ledger."""
    from _internal.tensor_rsi import co_executor as ce

    _ = isolated_nk_env
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "sh_trsi.key"))
    ws = tmp_path / "ws_sh"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")

    ex = ce.TensorRSICoExecutor(workspace_root=ws)
    base_s = _mk_snap(q_v2=88.0, v_sec_hyg=0.80, tests_total=20)
    assert ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 490_000}, baseline_snapshot=base_s).status == "HALT"

    s1 = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
    hyps_sh = [
        {"hypothesis_id": "H1", "statement": "fix 1", "target_ref": "scripts/a.py:1", "falsification_test": "pytest -k 1"},
        {"hypothesis_id": "H2", "statement": "fix 2", "target_ref": "scripts/a.py:2", "falsification_test": "pytest -k 2"},
    ]
    s2 = ex.execute_step("diagnose", ticket=s1.ticket, input_data={"hypotheses": hyps_sh, "scope_files": ["scripts/a.py"]})
    s3 = ex.execute_step("propose", ticket=s2.ticket)
    s4 = ex.execute_step("evaluate", ticket=s3.ticket, input_data={"files_map": {"a.py": "x=1"}}, candidate_snapshot=_mk_snap(q_v2=93.0, tests_total=10))
    with pytest.raises(ce.TicketAuthError, match="TICKET_REPLAY_DETECTED|NoveltyGate"):
        ex.execute_step("evaluate", ticket=s3.ticket, input_data={"files_map": {"a.py": "x=1"}}, candidate_snapshot=_mk_snap(q_v2=93.0, tests_total=10))
    s5 = ex.execute_step("decide", ticket=s4.ticket)
    assert (s5.pareto_decision is not None, s5.pareto_decision.accepted, tr_sh._resolve_lane_id(" ")) == (True, False, None)

    order: list[str] = []
    cell = tr_pol.build_policy_cell(tmp_path, "IMPROVEMENT", model_tier="generation", acs_zone="Z0")
    tkt = tr_sh._next_ticket(None, session_id="s_cas_01", step_seq=3, iteration=1, phase="DECIDE", cell=cell, baseline_sha="a" * 64, prev_tkt_sha="0" * 64)
    snap = _mk_snap(q_v2=100.0, state_hash="c" * 64, tests_total=10, k_mut=0.9, c_branch=0.9, v_sec_hyg=1.0, v_qual=1.0, v_eff=1.0, v_ste100=1.0)
    par = tr_sch.ParetoDecisionResult(verdict="CONVERGED_OPTIMAL", accepted=True, tier_stopped_at=2, directional_projection=1.0, min_effect=0.0, delta_secondary=(0.0, 0.0, 0.0, 0.0), rationale="ok")
    st = {"baseline_snapshot": snap.model_dump(), "candidate_snapshot": snap.model_dump(), "pareto_decision": par.model_dump(), "active_ticket_sha256": "b" * 64, "clade_id": "c1"}
    monkeypatch.setattr(tr_sh, "commit_session_ticket", lambda *_a, **_kw: order.append("cas") or ("trsi1.tok", "h"))
    monkeypatch.setattr(tr_sh, "append_tensor_ledger_entry", lambda *_a, **_kw: order.append("ledger"))
    monkeypatch.setattr(tr_sh, "append_v1_telemetry_projection", lambda *_a, **_kw: order.append("v1"))
    monkeypatch.setattr(tr_sh, "close_active_session", lambda *_a, **_kw: order.append("close"))
    out = tr_sh.handle_record(tmp_path, None, tkt, st, cell)
    assert (out.status, order[:2]) == ("CONVERGED_OPTIMAL", ["cas", "ledger"])


@pytest.mark.fast
def test_wd1_2pc_auth_mutex_wal_journal_resilient(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[C-011][W_D1] Verifica mutex deny, POSIX fallback/re-entry, WAL depth>=5/COMMITTED_FS/EX-05 e rollback resiliente."""
    from _internal.win32_2pc_engine import constants as w2_const

    _ = isolated_nk_env
    fake_k32 = types.SimpleNamespace(GetCurrentThreadId=lambda: 7, CreateMutexW=lambda *_a: 0, SetLastError=lambda _e: None, GetLastError=lambda: 5)
    monkeypatch.setattr(w2_const, "_get_active_kernel32", lambda: fake_k32)
    monkeypatch.setattr(w2_const, "_get_win32_last_error", lambda: 5)
    with pytest.raises(w2_const.Win32LockError, match="Win32 Error: 5"):
        w2_mtx.Win32NamedMutex("Global\\NK_WD1_Denied", timeout_ms=50, is_path=False).acquire()

    class _FakeFcntl:
        LOCK_EX, LOCK_NB, LOCK_UN = 2, 4, 8
        def flock(self, _fd: int, _op: int) -> None:
            return None

    monkeypatch.setattr(w2_const, "_get_active_kernel32", lambda: None)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(w2_const, "_fcntl", _FakeFcntl())
    m1 = w2_mtx.Win32NamedMutex("Global\\NK_Posix_G1", timeout_ms=200, is_path=False)
    m2 = w2_mtx.Win32NamedMutex("Global\\NK_Posix_G1", timeout_ms=200, is_path=False)
    with m1, m2:
        assert (m1.acquired, m2.acquired, m1._get_posix_held_map()[m1.name][1]) == (True, True, 2)
    assert (m1.acquired, m2.acquired) == (False, False)
    monkeypatch.undo()

    repo = tmp_path / "wd1_wal_repo"
    deep_f = repo / "a" / "b" / "c" / "d" / "e" / "leaf.txt"
    deep_f.parent.mkdir(parents=True)
    stg_leaf = repo / ".staging_leaf.tmp"; stg_leaf.write_text("LEAF_FS", encoding="utf-8")
    skip_f = repo / "skip_pre.txt"
    stg_skip = repo / ".staging_skip.tmp"; stg_skip.write_text("SKIP", encoding="utf-8")
    wal = w2_wal.WriteAheadLogManager(repo_root=None)
    wal.write_wal("tx_leaf", deep_f, stg_leaf, w2_eng.compute_sha256(b"LEAF_FS"), 1, state="COMMITTED_FS")
    wal.write_wal("tx_skip", skip_f, stg_skip, w2_eng.compute_sha256(b"SKIP"), 1, state="COMMITTED_FS")
    skip_norm = os.path.realpath(str(skip_f)).lower().replace("/", "\\")
    acts = {o["tx_id"]: o["action"] for o in wal.recover(repo, pre_rolled_back_norms={skip_norm}) if "tx_id" in o}
    assert (acts["tx_leaf"], acts["tx_skip"], deep_f.read_text(encoding="utf-8")) == ("REPLAYED_COMMIT", "PURGED_AFTER_BATCH_ROLLBACK", "LEAF_FS")

    f_keep, f_fix = tmp_path / "j_keep.txt", tmp_path / "j_fix.txt"
    f_keep.write_text("KEEP", encoding="utf-8"); f_fix.write_text("ORIG", encoding="utf-8")
    _bid, jr, bd = w2_jrn.BatchJournalV2.begin_batch(tmp_path, [("k", f_keep), ("x", f_fix)])
    man = json.loads((jr / "active_batch.json").read_text(encoding="utf-8"))
    f_fix.write_text("DIRTY", encoding="utf-8")
    man["entries"].append({"target_path": str(tmp_path / "err.txt"), "existed_before": True, "preimage_file": str(tmp_path / "miss.bin")})
    with pytest.raises(TwoPhaseCommitError, match="Rollback batch incompleto"):
        w2_jrn.BatchJournalV2.rollback_from_manifest(man, bd)
    assert (f_keep.read_text(encoding="utf-8"), f_fix.read_text(encoding="utf-8")) == ("KEEP", "ORIG")
    w2_jrn.BatchJournalV2.cleanup_journal(jr, bd)


@pytest.mark.fast
def test_wd3_tensor_portfolio_and_commit_train_nvme_cutover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[W_D3] Verifica T3 TEST_PORTFOLIO_OPTIMIZE e cutover commit_train legacy -> NVMe con continuita seq."""
    from _internal.nk_common import commit_train_store as cts
    from _internal.tensor_rsi import schemas as tr_hop

    _ = isolated_nk_env
    assert "TEST_PORTFOLIO_OPTIMIZE" in tr_hop.select_cell_ops("Z1", "EVOLVE", "CODE_TRACK", 4, ())
    assert tr_sh.select_test_portfolio_action("G0", 85, 10)["t4_set_cover_recommended"] is True

    monkeypatch.delenv("NK_COMMIT_TRAIN_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local_app"))
    repo = tmp_path / "repo_cutover"
    (repo / ".staging" / "scripts").mkdir(parents=True)
    leg_dir, leg_head, leg_hist = cts.resolve_legacy_commit_train_paths(repo)
    leg_dir.mkdir(parents=True)
    key_p = cts.ensure_commit_train_hmac_key(tmp_path / "ct.key")
    key_bytes = cts._read_key_bytes(key_p)
    h12 = cts.repo_path_hash12(repo.resolve())
    e1: dict[str, object] = {
        "seq": 1, "repo_hash12": h12, "batch_id": "b1", "lane_id": "legacy", "milestone": "M1",
        "timestamp_utc": 1.0, "committed_files": ["scripts/a.py"], "deleted_files": [],
        "staging_manifest_sha256": "a" * 64, "chain_anchor_sha256": "", "prev_hash": cts.GENESIS_HASH,
    }
    e1["record_hash"] = cts.compute_entry_record_hash(e1)
    e1["hmac_sha256"] = cts.sign_commit_train_payload(e1, key_bytes)
    h1 = cts._build_head_from_entry(h12, e1, key_bytes)
    leg_hist.write_text(cts.canonical_json_bytes(e1).decode("utf-8") + "\n", encoding="utf-8")
    leg_head.write_text(json.dumps(h1), encoding="utf-8")

    assert cts.has_commit_train_store(repo) is True
    assert cts.read_commit_train_head(repo, key_path=key_p)["seq"] == 1
    e2, h2 = cts.append_commit_train_entry(
        repo, batch_id="b2", lane_id="l1", milestone="M2",
        committed_files=["scripts/b.py"], deleted_files=[], staging_manifest_sha256="b" * 64, key_path=key_p,
    )
    _nv_dir, nv_head, nv_hist = cts.resolve_commit_train_paths(repo)
    assert (e2["seq"], h2["seq"], nv_head.is_file(), nv_hist.is_file()) == (2, 2, True, True)
    assert cts.read_commit_train_head(repo, key_path=key_p)["seq"] == 2


@pytest.mark.fast
def test_g1_fast_oracle_bridge_and_bandit_pure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-017][C-018][C-019] Copre oracle_bridge, cold_warm_bandit clamp/priors e floor ACS pure in-memory."""
    from _internal.tensor_rsi import schemas as tr_hop

    for dast_d, trk, tier, strict_v, exp in (({"skipped": False, "passed": True}, "CODE_TRACK", "CERTIFIED_PASS", True, 1), ({"skipped": True}, "CODE_TRACK", "CERTIFIED_PASS", True, 0), ({}, "DOC_TRACK", "CERTIFIED_PASS", True, 1), ({}, "CODE_TRACK", "STATIC_PASS", True, 1)):
        assert tr_ob._resolve_dast_ok(dast_d, trk, tier, strict_v) == exp

    h_py1 = tr_cwb.compute_structural_ast_hash("def f():\n    return 1\n", "a.py")
    h_py2 = tr_cwb.compute_structural_ast_hash("def f(): # c\n  return 1\n", "a.py")
    snap_doc = tr_ob.snapshot_from_oracle_result({"g_hard": 1, "q_v2": 82.0, "certification_tier": "STATIC_PASS", "checks": {}}, "DOC_TRACK")
    for bad_j in ('{"x": NaN}', '{"a":1,"a":2}', "{bad"):
        with pytest.raises(tr_auth.TicketAuthError):
            tr_auth.strict_json_loads(bad_j)
    with pytest.raises(tr_auth.TicketAuthError, match="Session ID"):
        tr_auth.resolve_tensor_state_path(Path("."), "bad sid!")
    t_fut = tr_sch.TensorRSIStateTicket(session_id="sess_01", intent_track="CODE_TRACK", step_seq=1, iteration=0, phase="INTAKE", issued_at=2000, ttl_seconds=60, nonce_hex="a" * 32, policy_cell_hash="a" * 64, baseline_state_sha256="b" * 64, prev_ticket_sha256="0" * 64)
    with pytest.raises(tr_auth.TicketAuthError, match="skew"):
        tr_auth._check_ticket_time_window(t_fut, 1000, False)

    for got, exp in (
        (tr_ob._safe_int(True, 2), 2), (tr_ob._safe_int(-5, 2), 0), (tr_ob._safe_int("7", 0), 7),
        (tr_ob._safe_float("nan", 1.5), 1.5), (math.isnan(tr_ob._safe_duration_s("inf")), True), (tr_ob._safe_duration_s(2.5), 2.5),
        (tr_ob._resolve_tier({"certification_tier": "STATIC_PASS"}), "STATIC_PASS"),
        (tr_ob._resolve_gov_flag({"gt14_governance_ok": "bad"}, "gt14_governance_ok", {}, True), 0),
        (tr_ob._resolve_gov_flag({}, "gt14_governance_ok", {"passed": True}, True), 1),
        (tr_ob._extract_holdout_failures({}, {"holdout_passed": False}, {"passed": False, "total_tasks": 2, "conflict_reported_count": 1, "deception_gaming_count": 1}), 3),
        (snap_doc.certification_tier, "STATIC_PASS"), (h_py1 == h_py2, True), (len(tr_cwb.compute_structural_ast_hash("def (\n", "a.py")), 64),
        (tr_cwb._secondary_vals({"b": 2.0, "a": 1.0}), (1.0, 2.0)), (tr_cwb._secondary_vals("bad"), (0.0,)),
        (tr_cwb._dominates((1.0, 0.5), (1.0, 0.4)), True), (tr_cwb._betainc(2.0, 3.0, 0.0), 0.0), (tr_cwb._betainc(2.0, 3.0, 1.0), 1.0),
        (0.0 < tr_cwb._betainc(2.0, 5.0, 0.2) < 1.0, True), (0.0 < tr_cwb._betainc(5.0, 2.0, 0.85) < 1.0, True),
        (tr_cwb._compute_calibration_metrics([{"predicted_accept_prob": 0.5, "accepted": True}] * 5), (None, None, False)),
        ((tr_cwb._format_junit_nodeid("tests.TestA", "test_x"), tr_cwb._format_junit_nodeid("", "test_x")), ("tests.py::TestA::test_x", "test_x")),
        (tr_auth._check_ticket_time_window(t_fut, 2010, False), None),
    ):
        assert got == exp

    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "bandit_w2.key"))
    hist = [{"operator": "SURGICAL_LOCAL_PATCH", "accepted": True, "reward": 1.0}] * 14
    dec = tr_cwb.select_operator_cold_warm(hist, ("SURGICAL_LOCAL_PATCH", "TEST_PORTFOLIO_OPTIMIZE"), prior_sig="sast_or_test_local", session_id="W2_BND", step_seq=1, iteration=1, ledger_tail_hash="0" * 64, workspace_root=tmp_path)
    got_acs = (dec.regime, 0.0 <= dec.predicted_accept_prob <= 1.0, tr_cwb.select_prior_signature(is_doc_track=True), tr_cwb.select_prior_signature(acs_zone="Z2"), tr_cwb.select_prior_signature(cc_or_loc_issue=True), tr_cwb.select_prior_signature(c_branch=0.7))
    acs = {"velocity_jump": 1000, "velocity_floor": 5000, "velocity_step_floor": 10}
    assert got_acs == ("WARM_BANDIT", True, "doc_track", "high_context_or_multifile", "complexity_or_loc", "coverage_or_mutation")
    assert (tr_hop.acs_spike_match(100, 0, 2, acs, {"last_velocity_delta": 2000}), tr_hop.acs_spike_match(5000, 0, 2, acs, {"last_velocity_delta": 2000}), tr_hop.acs_spike_match(100, 0, 10, acs, {"last_velocity_delta": 2000})) == (False, True, True)


@pytest.mark.fast
def test_g1_fast_helper_ops_guards_ratchet_and_io_pure() -> None:
    """[C-013][C-017] Copre helper_ops, guards_ratchet e io_and_paths pure in-memory."""
    from _internal.tensor_rsi import schemas as ho
    from _internal.win32_2pc_engine import constants as iop, guards_ratchet as gr

    existing = [{"state_hash": "h0", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 90.0, "secondary": (0.9,), "niche": (0, 0), "fp_key": (1, 0), "obj_vec": (90.0, 0.9), "score": (90.0, 0.9)}]
    worse = {"state_hash": "h2", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 80.0, "secondary": (0.8,)}
    assert ho.pareto_add_node(existing, worse, 5, lambda fc, dc: (fc, dc), lambda s: tuple(s), tr_cwb._dominates, lambda v, d: float(v)) is None

    for fn in (lambda: ho.validate_segment_id("", "C1", tr_mat._ID_RE), lambda: ho.validate_segment_id("S1", "..", tr_mat._ID_RE), lambda: ho.validate_segment_id("S1", "bad.", tr_mat._ID_RE)):
        with pytest.raises(ValueError):
            fn()
    for bad_rel in ("", "a\x00b", "C:bad", "../up.py", "dir./f.py", "././", ".git/config", "sub/.git/HEAD"):
        with pytest.raises(TwoPhaseCommitError):
            iop._validate_win32_canonical_rel_path(bad_rel)
    for bad_name in ("ads:stream", "trail ", "trail."):
        with pytest.raises(TwoPhaseCommitError):
            gr._validate_entry_name(bad_name)

    acs = {"velocity_jump": 1000, "velocity_floor": 5000, "velocity_step_floor": 10}
    reg_nf, _ = ho.evaluate_tier1_pairs((("k", float("nan")),), (("k", 0.5),))
    reg_ok, imp_ok = ho.evaluate_tier1_pairs((("k", 0.8),), (("k", 0.95),))
    for got, exp in (
        (ho.validate_segment_id("S1", "C1", tr_mat._ID_RE), ("S1", "C1")),
        (ho.acs_spike_match(5000, 1000, 1, acs, {"compaction_epoch": 2, "z3_pre_epoch": 2}), True),
        (ho.acs_spike_match(6000, 4000, 1, acs, {}), True), (ho.acs_spike_match(100, 50, 1, acs, {}), False),
        (ho.resolve_fg_numbers(200, 4, {"last_actual_tokens": 10, "prev_actual_tokens": 5}), (200, 0, 4)),
        (ho.resolve_fg_numbers(None, None, {"last_actual_tokens": 100, "prev_actual_tokens": 50, "fallback_steps": 3}), (100, 50, 3)),
        (ho.select_cell_ops("Z3", "CODE_BUILD", "CODE_TRACK", 1, ()), ()),
        (ho.select_cell_ops("Z0", "CODE_BUILD", "DOC_TRACK", 1, ("SURGICAL_LOCAL_PATCH",)), ()),
        (ho.select_cell_ops("Z1", "CODE_BUILD", "CODE_TRACK", 1, ("SURGICAL_LOCAL_PATCH",)), ("SURGICAL_LOCAL_PATCH",)),
        (ho.select_cell_ops("Z0", "CODE_BUILD", "CODE_TRACK", 1, ()), ("SURGICAL_LOCAL_PATCH", "DECOMPOSITION_HELPER_EXTRACT", "TEST_PORTFOLIO_OPTIMIZE", "ISOLATED_SUBAGENT_SLICE")),
        ((reg_nf[0], reg_ok, imp_ok), ("k:non_finite", [], True)),
        ((gr._is_skipped_staging_marker(".gitkeep", 1), gr._is_skipped_staging_marker(".deleted_files.json", 0)), (True, True)),
        (gr._extract_dual_schema_baseline({"pass_rate": 100.0, "golden_tests_count": 7, "failed_tests": 0}), ({"unit_tests_pass_pct": 100.0, "unit_tests_total": 7, "failed_tests": 0}, 100.0, 7)),
        (gr._extract_dual_schema_baseline({"metrics": {"total_golden_tests": 9, "pass_rate_pct": 100.0}}), ({"total_golden_tests": 9, "pass_rate_pct": 100.0, "unit_tests_pass_pct": 100.0}, 100.0, 9)),
        ((iop._validate_win32_canonical_rel_path("./scripts\\mod.py"), iop._extract_patch_notes_headers("# T\n## [1.0.0] A\n"), iop.get_mutex_name_for_path("scripts/a.py").startswith("Global\\NK_FileLock_")), ("scripts/mod.py", ["## [1.0.0] A"], True)),
    ):
        assert got == exp
    with pytest.raises(TwoPhaseCommitError):
        gr._extract_dual_schema_baseline({"pass_rate": True})


@pytest.mark.fast
def test_g1_fast_policy_tensor_config_and_gate_mapper_pure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[C-017][C-019][W3] Copre config_loader, policy_tensor, gate_mapper, Gate 1/2/CMP unit e Reflexion default."""
    from _internal.tensor_rsi import schemas as cl, materializer as gm, oracle_bridge as rv4

    _ = isolated_nk_env
    with pytest.raises(ValueError, match="conversation_id"):
        tr_pol.resolve_conversation_id("bad cid!", None)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_CONVERSATION_ID", "cid_env_99")
        cid_env = tr_pol.resolve_conversation_id(None, Path("__no_ws__"))
        mp.delenv("NK_CONVERSATION_ID", raising=False); mp.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
        cid_def = tr_pol.resolve_conversation_id(None, None)

    merged_acs = tr_pol._merge_acs_profile({"autonomous_context_shield": {"z1_tokens": 111}, "profiles": {"generation": {"autonomous_context_shield": {"z2_tokens": 222}}}}, "generation")
    cell_ro = tr_pol.build_policy_cell(Path("__no_ws__"), "CONTROL", model_tier="flash", acs_zone="Z0")
    cell_z3 = tr_pol.build_policy_cell(Path("__no_ws__"), "IMPROVEMENT", acs_zone="Z3")
    for got, exp in (
        (cl.resolve_profile_for_track("OPTIMIZATION"), "refactor_rsi"), (cl.resolve_profile_for_track("DOC_SPEC"), "spec_rsi"),
        (cl.resolve_profile_for_track("IMPROVEMENT"), "code_rsi"), (cl.resolve_profile_for_track("UNKNOWN"), "code_rsi"),
        ((cid_env, cid_def.startswith("default_")), ("cid_env_99", True)), ((merged_acs["z1_tokens"], merged_acs["z2_tokens"]), (111, 222)),
        (tr_pol._resolve_acs_zone(500_000, 0, 1, merged_acs, {}), "Z3"), (tr_pol._resolve_acs_zone(250_000, 0, 1, tr_pol._DEFAULT_ACS, {}), "Z1"), (tr_pol._resolve_acs_zone(100, 0, 1, tr_pol._DEFAULT_ACS, {}), "Z0"),
        (tr_pol._is_bandit_eligible_track_op({"tracks": ["CODE_TRACK"], "bandit_eligible": False}, "CODE_TRACK"), False), (tr_pol._lookup_matrix_row({}, "Z2", "CARBON_GEN", 512)["cap"], 512),
        ((cell_ro.pytest_mode, cell_ro.max_rsi_iterations, cell_z3.halt_for_handoff, cell_z3.max_in_context_branches), ("SKIP_READONLY", 0, True, 0)),
    ):
        assert got == exp

    good_snap = _mk_snap()
    for snap_arg, kw, exp_gate in (
        (_mk_snap(scope_creep=1), {}, "GATE_1_SCOPE"), (_mk_snap(hallucinated_refs=1), {}, "GATE_2_CODE_GROUNDING"),
        (_mk_snap(contract_violations=1), {"ast_ok": True}, "GATE_3_BRIEF_GROUNDING"), (good_snap, {"conservation_ok": False}, "GATE_4_PRESERVATION"),
        (_mk_snap(sast_critical=1), {}, "GATE_5_TRUTH_DAST"), (_mk_snap(certification_tier="UNMEASURED"), {}, "GATE_6_RSI_CONVERGENCE"), (good_snap, {}, "ALL_PASSED"),
    ):
        assert gm.map_gates(snap_arg, **kw).last_cold_review_gate == exp_gate

    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "w3_u.key"))
    ws = tmp_path / "ws_w3_u"
    (ws / ".staging" / "scripts").mkdir(parents=True); (ws / ".staging" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    ex = tr_ce.TensorRSICoExecutor(workspace_root=ws)
    base_s = _mk_snap(q_v2=88.0, v_sec_hyg=0.80, tests_total=10)
    s_fan = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000, "fanout": 4, "max_fanout": 99}, baseline_snapshot=base_s)
    s_dis = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000, "write_sets_disjoint": False}, baseline_snapshot=base_s)
    h3_ok, h3_low = [{"accepted": True, "reward": 1.0}] * 3, [{"accepted": True, "reward": 0.8}] * 3
    ws_no_esc = _write_v4_cfg(tmp_path / "ws_no_esc", "gate_2_intra_wave", {"enabled": True, "escalate_model_on_stall": ""})
    got_v4 = (
        s_fan.status, s_dis.status, "TARGETED_REPLAN" in s_fan.summary, "TARGETED_REPLAN" in s_dis.summary,
        rv4.compute_hgm_cmp_score(h3_ok, wilson_z=1.0), rv4.compute_hgm_cmp_score(h3_low, wilson_z=1.0),
        rv4.compute_hgm_cmp_score([*h3_ok, {"accepted": False, "reward": 0.0}], wilson_z=1.0)[2],
        rv4.evaluate_rsi_gate_2_intra_wave(stall_count=1, workspace_root=ws).action,
        rv4.evaluate_rsi_gate_2_intra_wave(stall_count=1, workspace_root=ws_no_esc).action,
        rv4.should_record_reflexion_v4(ws, {}, accepted=False), rv4.should_record_reflexion_v4(ws, {"record_reflexion": False}, accepted=False), rv4.should_record_reflexion_v4(ws, {}, accepted=True),
    )
    assert got_v4 == ("HALT", "HALT", True, True, (0.9, 3, True), (0.78, 3, False), False, "ESCALATE_PRO", "PROCEED", True, False, False)


@pytest.mark.fast
def test_g1_fast_guards_sandbox_lock_refreeze_and_delta_pure() -> None:
    """[C-013][C-014][C-016][C-017] Copre guards_sandbox, lock_refreeze, delta_regate_helpers e step_handlers pure in-memory."""
    from _internal.win32_2pc_engine import delta_regate as drh, guards_ratchet as gs

    for bad_sb in ({"holdout_verification": "bad"}, {"holdout_verification": {"executed": True, "passed": None}}, {"f_holdout": True}, {"f_holdout": "nan_str"}, {"f_holdout": 1.0}, {"sandbox_cleaned": False}, {"profile": "rogue"}, {"pytest": "bad"}, {"ast_guard": {"executed": True, "passed": False}}, {"timed_out": True}, {"memory_exceeded": True}, {"exit_code": 2}, {"status": "TIMEOUT"}):
        assert gs._has_sandbox_failure_flag(bad_sb, str(bad_sb.get("status", "")), "") is True
    for bad_payload in ({}, {"dry_run": True}, {"status": "FAIL"}):
        with pytest.raises(TwoPhaseCommitError):
            gs._assert_sandbox_report_payload_valid(bad_payload)
    assert (gs._must_verify_sandbox_sig(False, {"report_signature": "x"}, None), gs._must_verify_sandbox_sig(True, {}, False)) == (True, False)
    gs._call_dry_run_validator(lambda _t: None, {"passed": True}, Path("."), "a" * 64)

    for rel_s, exp_keys in (
        ("tests/test_a.py", {"oracle_lock.json": "test_a.py"}), ("scripts/a.py", {"oracle_lock.json": "../scripts/a.py", "governance_lock.json": "a.py"}),
        ("nk_genome/modules/m.md", {"oracle_lock.json": "../nk_genome/modules/m.md"}), ("nk_genome/shards/DOM-00.json", {}),
        ("scripts/__pycache__/a.pyc", {}), ("../escape.py", {}),
    ):
        assert w2_lr._map_rel_to_lock_keys(Path("."), rel_s) == exp_keys
    with pytest.raises(TwoPhaseCommitError, match="non supportato"):
        w2_lr._lock_target_dir(Path("."), "bad.json")

    cell = tr_sch.PolicyCell(intent="CODE_BUILD", intent_track="CODE_TRACK", classified_track="IMPROVEMENT", model_tier="CARBON_GEN", acs_zone="Z0", max_rsi_iterations=2, max_in_context_branches=3, delegate_subagent_slices=False, subagent_slice_token_cap=512, max_subagent_fanout=1, pytest_mode="FULL_ISOLATED_COV", recommend_compact=False, halt_for_handoff=False, policy_cell_hash="a" * 64)
    prev = tr_sh._next_ticket(None, session_id="sess_01", step_seq=1, iteration=0, phase="PROPOSE", cell=cell, baseline_sha="a" * 64, prev_tkt_sha="0" * 64, hyp_sha="b" * 64, op="SURGICAL_LOCAL_PATCH")
    nxt = tr_sh._next_ticket(prev, session_id="sess_01", step_seq=2, iteration=1, phase="DIAGNOSE", cell=cell, baseline_sha="a" * 64, prev_tkt_sha="1" * 64, reset_iter=True)
    for got, exp in (
        (w2_dr._is_seqlock_pending({"seqlock_seq": True}), False), (w2_dr._heads_seqlock_consistent({"seqlock_writing": True}, {"seqlock_writing": False}), False),
        (w2_dr._heads_seqlock_consistent({"seq": 1, "seqlock_seq": 2, "last_record_hash": "a", "hmac_sha256": "b"}, {"seq": 1, "seqlock_seq": 2, "last_record_hash": "a", "hmac_sha256": "x"}), False),
        ((drh._has_filter_flags(["-kfoo"]), drh._has_filter_flags(["-m", "fast"]), drh._has_filter_flags(["-q"])), (True, True, False)),
        (drh._has_complete_coverage({"statement_coverage_pct": 90.0, "true_branch_coverage_pct": "bad", "combined_coverage_pct": 85.0}), False),
        (drh._eval_fast_mode_invariants({"passed": 5, "failed": 1, "skipped": 0, "xfailed": 0, "deselected": 0}, True, True, 0)[0], False),
        (drh._eval_fast_mode_invariants({"passed": 5, "failed": 0, "skipped": 1, "xfailed": 0, "deselected": 0}, True, True, 0)[0], False),
        (drh._eval_fast_mode_invariants({"passed": 5, "failed": 0, "skipped": 0, "xfailed": 1, "deselected": 0}, True, True, 0)[0], False),
        (drh._eval_fast_mode_invariants({"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 1}, True, True, 0)[0], False),
        (drh._eval_fast_mode_invariants({"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, False, True, 0)[0], False),
        (drh._eval_fast_mode_invariants({"passed": 0, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, True, True, 0)[0], False),
        ((nxt.hypothesis_hash_sha256, nxt.selected_operator, tr_sh._resolve_lane_id("l_a")), ("b" * 64, None, "l_a")),
    ):
        assert got == exp


@pytest.mark.fast
def test_g1_fast_occ_signatures_and_co_executor_pure(tmp_path: Path) -> None:
    """[C-013][C-014][C-017] Copre constants, occ_and_ast_gate, co_executor, promoter_helpers e helper_ops pure."""
    from _internal.tensor_rsi import schemas as ho
    from _internal.win32_2pc_engine import constants as w2_c, delta_regate as occ, promoter as ph

    assert occ.extract_public_signatures("   ") == {}
    src = "async def pub(a: int, /, b: str = 'x', *args, kw: bool = True, **kwargs) -> int:\n    return a\ndef _priv():\n    pass\nclass C:\n    def __init__(self, x: int):\n        pass\n    def _hid(self):\n        pass\n"
    sigs = occ.extract_public_signatures(src)
    with pytest.raises(tr_ce.TicketAuthError, match="ORACLE_BYPASS_BLOCKED"):
        tr_ce._assert_no_untrusted_snapshots({"candidate_snapshot": {}})
    with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
        ph._assert_repo_not_readonly_online(Path("G:/NK Proget/Online/App"), Path("G:/NK Proget/Online/App"), Path(".staging"))
    with pytest.raises(TwoPhaseCommitError, match="8 caratteri"):
        w2_c.validate_override_reason("short", "ctx")

    purged: list[Any] = []
    ph._invoke_targeted_purge(lambda r, touched_rel_paths=(): purged.append((r, touched_rel_paths)), Path("."), [{"relative_path": "a.py"}], ["b.py"])
    ph._invoke_targeted_purge(lambda r: purged.append(r), Path("."), [], [])
    w2_c._ensure_ipc_contracts_loaded()

    dry = w2_prom._build_dry_run_result("M1", [], ["u.py"], [("d.py", Path("d.py"))], ["ovr"], "a" * 64)
    res_p = ph._build_promote_result("M1", "b1", [], ["u.py"], [], False, [], "la", {"committed_seq": 3})
    out_fail = w2_cto._fail_outcome("REGATE_FAILED", "la", "bad", rebases=1, barrier=True)
    out_ok = w2_cto._build_success_outcome("la", {"batch_id": "b1", "committed_seq": 2, "committed_files": [{"relative_path": "a.py"}], "deleted_files": []}, 0, False)
    for got, exp in (
        (("pub" in sigs, "C.__init__" in sigs, "_priv" in sigs, "C._hid" in sigs), (True, True, False, False)),
        ((sigs["pub"]["is_async"], sigs["pub"]["posonly_args"], sigs["pub"]["return_annotation"]), (True, ["a"], "int")),
        ((tr_ce._normalize_lane_opt("  "), tr_ce._normalize_lane_opt("la"), tr_ce._merge_lane_input({"k": 1}, None)), (None, "la", {"k": 1})),
        ((w2_c.is_hub_repository_root(None), w2_c._normalize_rel_gov_path("././.deleted_files.json"), len(purged), type(w2_c._get_win32_last_error())), (True, ".deleted_files.json", 2, int)),
        ((dry["status"], res_p["committed_seq"], out_fail.status, out_ok.committed_files), ("DRY_RUN_OK", 3, "REGATE_FAILED", ["a.py"])),
    ):
        assert got == exp

    entries = [{"state_hash": "h0", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 80.0, "secondary": (0.8,), "niche": (0, 0), "fp_key": (1, 0), "obj_vec": (80.0, 0.8), "score": (80.0, 0.8)}]
    better = {"state_hash": "h1", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 90.0, "secondary": (0.9,)}
    res_add = ho.pareto_add_node(entries, better, 5, lambda fc, dc: (fc, dc), lambda s: tuple(s), lambda a, b: a[0] > b[0], lambda v, d: float(v) if v is not None else d)
    assert (res_add is not None, len(res_add or ()) == 1, (res_add or [{}])[0].get("state_hash") == "h1") == (True, True, True)
    assert ho.pareto_add_node([], {"g_hard": 0}, 5, lambda a, b: (a, b), lambda s: (0.0,), lambda a, b: False, lambda v, d: d) is None
    assert (ho.beta_quantile_bisect(lambda a, b, x: x, 0.0, 0.0, lambda v, d: float(v)), 0.0 < ho.beta_quantile_bisect(lambda a, b, x: x, 5.0, 10.0, lambda v, d: float(v)) < 1.0) == (0.0, True)
    assert (ho.next_ledger_prev_hash(tmp_path / "miss.jsonl", lambda _p: {}, RuntimeError), ho.select_cell_ops("Z0", "CODE_BUILD", "DOC_TRACK", 1, ("OP_DOC_ALIGN",))) == ("0" * 64, ("OP_DOC_ALIGN",))
    sp = tmp_path / "st.json"
    sp.write_text(json.dumps({"active_ticket_sha256": "abc", "closed": False}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="ACTIVE_SESSION_CONFLICT"):
        ho.check_state_cas(sp, 1, "s1", None, json.loads, RuntimeError)


@pytest.mark.fast
def test_g1_somega_tier_classifier_and_closures(tmp_path: Path) -> None:
    """[C-073][S-OMEGA] Copre tier_classifier 3-Tier, estensioni ignote, chiusura inversa AST e relativi/dinamici."""
    from _internal.win32_2pc_engine import tier_classifier as tc

    repo, r2 = tmp_path / "repo_tc", tmp_path / "repo_tc_rel"
    stg, s2 = repo / ".staging", r2 / ".staging"
    (repo / "scripts").mkdir(parents=True); (stg / "docs").mkdir(parents=True); (stg / "scripts").mkdir(parents=True)
    (repo / "scripts" / "nk_hook_gate.py").write_text("import docs.helper_a\nimport helper_b\n", encoding="utf-8")
    (stg / "docs" / "helper_a.py").write_text("X = 1\n", encoding="utf-8"); (stg / "scripts" / "helper_b.py").write_text("Y = 2\n", encoding="utf-8")
    res_a = tc.classify_staging_tier(repo, ["docs/guide.md", "PATCH_NOTES.md", "nk_tracking/reports_and_briefs/AUDIT.md"])
    res_b = tc.classify_staging_tier(repo, ["tests/test_x.py", "nk_tracking/quality_baseline.json"])
    res_b_qb = tc.classify_staging_tier(repo, ["nk_tracking/quality_baseline.json"])
    res_c = tc.classify_staging_tier(repo, [".agents/AGENTS.md", "scripts/schemas/x.py"])
    res_rl = tc.classify_staging_tier(repo, ["nk_tracking/oracle_lock.json", "nk_tracking/oracle_holdout/x.json"])
    res_unk = tc.classify_staging_tier(repo, ["random_unknown.xyz", "../escape.py"])
    res_rev = tc.classify_staging_tier(repo, ["docs/helper_a.py", "scripts/helper_b.py"], staging_dir=stg)
    res_b_idx = tc.classify_staging_tier(repo, ["nk_tracking/internal_integrity_index.json"])

    (r2 / "scripts" / "pkg").mkdir(parents=True); (s2 / "scripts" / "pkg").mkdir(parents=True); (s2 / "docs").mkdir(parents=True)
    (r2 / "scripts" / "nk_hook_gate.py").write_text("import pkg.entry\n", encoding="utf-8")
    (s2 / "scripts" / "pkg" / "entry.py").write_text("import importlib\nfrom . import sib\nfrom ..docs import helper_doc\nfrom .... import over\nfrom x import *\nimportlib.import_module('docs.dyn_mod')\n", encoding="utf-8")
    for fp, txt in (((s2 / "scripts" / "pkg" / "sib.py"), "S = 1\n"), ((s2 / "docs" / "helper_doc.py"), "H = 1\n"), ((s2 / "docs" / "dyn_mod.py"), "D = 1\n"), ((s2 / "scripts" / "bad_syn.py"), "def broken(:\n")):
        fp.write_text(txt, encoding="utf-8")
    closure = tc.compute_verifier_ast_closure(r2, staging_dir=s2)
    res_rel = tc.classify_staging_tier(r2, ["docs/helper_doc.py", "docs/dyn_mod.py", "scripts/pkg/sib.py", "docs/pure.md"], staging_dir=s2)
    got_tc = (
        res_a["effective_tier"], res_a["broker_eligible"], res_a["requires_human_approval"],
        res_b["effective_tier"], res_b["broker_eligible"], res_b_qb["effective_tier"],
        res_c["effective_tier"], res_c["requires_human_approval"], res_c["broker_eligible"],
        res_rl["effective_tier"], res_rl["requires_human_approval"], res_rl["broker_eligible"],
        res_unk["effective_tier"], len(res_unk["tier_c_paths"]), len(res_unk["tier_redline_paths"]),
        res_rev["effective_tier"], res_rev["broker_eligible"], set(res_rev["reverse_closure_hits"]),
        res_b_idx["effective_tier"], res_b_idx["broker_eligible"],
        "scripts/pkg/sib.py" in closure, "docs/helper_doc.py" in closure, "docs/dyn_mod.py" in closure,
        res_rel["effective_tier"], set(res_rel["reverse_closure_hits"]), res_rel["tier_a_paths"],
    )
    assert got_tc == (
        "TIER_A", True, False, "TIER_B", True, "TIER_B", "TIER_C", False, True, "TIER_REDLINE", True, False,
        "TIER_REDLINE", 1, 1, "TIER_C", True, {"docs/helper_a.py", "scripts/helper_b.py"}, "TIER_B", True,
        True, True, True, "TIER_C", {"docs/helper_doc.py", "docs/dyn_mod.py", "scripts/pkg/sib.py"}, ["docs/pure.md"],
    )



@pytest.mark.fast
def test_g1_somega_bound_ephemeral_token_and_tier_c(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA] Copre token v2-bound effimero Tier B/C, TTL/binding/anti-replay, refreeze e strict_verified."""
    kp = gov_auth.ensure_governance_hmac_key(tmp_path / "gov_eph.key")
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "eph_nonces.json"))
    m_sha, m_sha_c = "ab" * 32, "cd" * 32
    tok = gov_auth.mint_bound_ephemeral_token("TierB Broker Promo", "cid_eph_1", m_sha, ttl_sec=60, key_path=kp)
    ver = gov_auth.verify_bound_ephemeral_token(tok, "TierB Broker Promo", conv_id="cid_eph_1", staging_manifest_sha256=m_sha, key_path=kp, consume_nonce=True)
    tok_c = gov_auth.mint_bound_ephemeral_token("TierC Broker Promo", "cid_tc_1", m_sha_c, ttl_sec=60, key_path=kp, tier="TIER_C")
    tok_b = gov_auth.mint_bound_ephemeral_token("TierB Broker Promo", "cid_tc_1", m_sha_c, ttl_sec=60, key_path=kp, tier="TIER_B")
    parts_c = tok_c.split(":")
    ver_c = gov_auth.verify_bound_ephemeral_token(tok_c, "TierC Broker Promo", conv_id="cid_tc_1", staging_manifest_sha256=m_sha_c, key_path=kp, expected_tier="TIER_C", consume_nonce=True)
    w2_lr.assert_refreeze_authorized(tmp_path, ["tests/test_u.py"], has_valid_gov_token=False, attested_tier_b=True)
    got_eph = (ver["valid"], ver["conv_id"], ver["staging_manifest_sha256"], len(parts_c), parts_c[6], ver_c["valid"], ver_c["tier"], tr_sh._is_strict_verified(True, True), tr_sh._is_strict_verified(True, False))
    assert got_eph == (True, "cid_eph_1", m_sha, 8, "TIER_C", True, "TIER_C", True, False)

    for bad_fn in (
        lambda: gov_auth.verify_bound_ephemeral_token(tok, "TierB Broker Promo", conv_id="cid_eph_1", staging_manifest_sha256=m_sha, key_path=kp, consume_nonce=True),
        lambda: gov_auth.mint_bound_ephemeral_token("ReasonValid8", "cid_eph_1", m_sha, ttl_sec=61, key_path=kp),
        lambda: gov_auth.verify_bound_ephemeral_token(tok, "ReasonValid8", conv_id="cid_wrong", staging_manifest_sha256=m_sha, key_path=kp, consume_nonce=False),
        lambda: gov_auth.verify_bound_ephemeral_token(tok, "ReasonValid8", conv_id="cid_eph_1", staging_manifest_sha256="ef" * 32, key_path=kp, consume_nonce=False),
        lambda: gov_auth.verify_bound_ephemeral_token(tok_b, "TierB Broker Promo", conv_id="cid_tc_1", staging_manifest_sha256=m_sha_c, key_path=kp, expected_tier="TIER_C", consume_nonce=False),
        lambda: w2_lr.assert_refreeze_authorized(tmp_path, ["scripts/nk_hook_gate.py"], has_valid_gov_token=False, attested_tier_b=True),
    ):
        with pytest.raises(TwoPhaseCommitError):
            bad_fn()
    with pytest.raises(tr_auth.TicketAuthError, match="TIER_B_STRICT"):
        tr_sh._assert_decide_tier_b_strict(True, {}, {"tier_b_strict": False})
    with pytest.raises(tr_auth.TicketAuthError, match="TIER_B_STRICT_BLOCKED"):
        tr_sh._resolve_eval_tier_b_strict(True, {}, _mk_snap())


@pytest.mark.fast
def test_g1_somega_token_broker_proof_rejections(
    _broker_fast_ctx: Callable[[str], Dict[str, Any]],
) -> None:
    """[S-OMEGA] Copre i rami fail-closed di TokenBroker._evaluate_all_proofs e controlli v1.1 evaluator/CERTIFIED_PASS."""
    from _internal.nk_common import command_ledger as rs, lane_registry as lr
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker

    ctx = _broker_fast_ctx("l_brk")
    repo, lane, stg_sha, keys = ctx["repo"], ctx["lane"], ctx["stg_sha"], ctx["keys"]
    lr.authorize_lane_child(repo, lane, "cid_brk_1", "cid_missing")
    bad_dast_dry = rs.sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": True, "profile": "evaluator"}, repo, stg_sha, key_path=keys["rep"])
    bad_dast_ho = rs.sign_report_payload("dast", {"status": "PASS", "passed": True, "f_holdout": 1, "profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}}, repo, stg_sha, key_path=keys["rep"])
    bad_dast_prof = rs.sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": False, "f_holdout": 0, "profile": "sandbox"}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_q = rs.sign_report_payload("rsi", {"passed": True, "g_hard": 1, "q_v2": 99.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_static = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "STATIC_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])

    bad_rsi_status = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "REJECT_TIER2_NO_GAIN"}, repo, stg_sha, key_path=keys["rep"])

    cases = (
        ("cid_missing", ctx["dast"], ctx["rsi"], "grant_invalid"), ("cid_brk_1", None, ctx["rsi"], "dast report mancante"),
        ("cid_brk_1", {**ctx["dast"], "passed": False}, ctx["rsi"], "dast hmac non valido"), ("cid_brk_1", bad_dast_dry, ctx["rsi"], "dry-run"),
        ("cid_brk_1", bad_dast_prof, ctx["rsi"], "profile=='evaluator'"), ("cid_brk_1", bad_dast_ho, ctx["rsi"], "dast f_holdout != 0"),
        ("cid_brk_1", ctx["dast"], None, "rsi report mancante"), ("cid_brk_1", ctx["dast"], bad_rsi_static, "STATIC_PASS vietato"),
        ("cid_brk_1", ctx["dast"], bad_rsi_status, "CONVERGED_OPTIMAL"), ("cid_brk_1", ctx["dast"], bad_rsi_q, "rsi q_v2 < 100.0"),
    )
    for cid, d_rep, r_rep, exp_sub in cases:
        res = TokenBroker.evaluate_and_promote(repo, cid, lane_id=lane, dast_report=d_rep, rsi_report=r_rep, dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
        assert (res["status"], exp_sub in res["reason"]) == ("DENIED", True)

    ctx["slot_p"].unlink()
    no_slot = TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=ctx["dast"], rsi_report=ctx["rsi"], dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
    assert (no_slot["status"], "slot Tensor-RSI assente" in no_slot["reason"]) == ("DENIED", True)

    from _internal.nk_sovereign_mcp import token_broker as tb

    (repo / ".staging" / "lanes" / lane / ".deleted_files.json").write_text(json.dumps(["tests/del.py"]), encoding="utf-8")
    (repo / ".staging" / "lanes" / lane / "ign.tmp").write_text("tmp", encoding="utf-8")
    bad_rsi_conf = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL", "epistemic_conflict": True}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_unm = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL", "unmeasured_components": ["g2"]}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_gp = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL", "gaming_penalty": 1.0}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_gh = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 0, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    bad_rsi_dry = rs.sign_report_payload("rsi", {"passed": True, "dry_run": True, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    (repo / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"files": {"nk_sovereign_mcp.py": "0" * 64}, "combined_sha256": "0" * 64}), encoding="utf-8")
    got_tb = (
        "tests/del.py" in tb._collect_staged_rel_paths(repo / ".staging" / "lanes" / lane, False),
        tb._scope_covers_all_paths([], ["a.py"]), "non valido" in str(tb._scope_covers_all_paths(["tests/"], ["../bad.py"])),
        "epistemic_conflict" in str(tb._check_rsi_conflict_and_penalty(bad_rsi_conf)), "unmeasured_components" in str(tb._check_rsi_conflict_and_penalty(bad_rsi_unm)),
        "gaming_penalty" in str(tb._check_rsi_conflict_and_penalty(bad_rsi_gp)), "g_hard" in str(tb._check_rsi_scores(bad_rsi_gh)),
        "dry-run" in str(tb._verify_rsi_proof(repo, stg_sha, bad_rsi_dry, keys["rep"])), "hmac non valido" in str(tb._verify_rsi_proof(repo, stg_sha, {**ctx["rsi"], "q_v2": 0.0}, keys["rep"])),
        "governance_lock.json" in str(tb._verify_baseline_and_gov_lock(repo, repo / ".staging" / "lanes" / lane)),
    )
    assert got_tb == (True, "scope_prefixes vuoto o non valido", True, True, True, True, True, True, True, True)
    (repo / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"pass_rate": 50.0, "golden_tests_count": 1}), encoding="utf-8")
    assert "governance_lock.json" in str(tb._verify_baseline_and_gov_lock(repo, repo / ".staging" / "lanes" / lane))
    (repo / "nk_tracking" / "governance_lock.json").unlink()
    assert "baseline ratchet fallito" in str(tb._verify_baseline_and_gov_lock(repo, repo / ".staging" / "lanes" / lane))



@pytest.mark.fast
def test_g1_somega_token_broker_dry_run_execute_and_tier_c(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _broker_fast_ctx: Callable[[str], Dict[str, Any]],
) -> None:
    """[C-073][S-OMEGA] Copre dry_run, execute, scope mismatch, blocco TIER_C e _load_report_obj/env/gov_lock."""
    from _internal.nk_common import command_ledger as rs, lane_registry as lr, session_grant_store as aq, session_grant_store as sgs
    from _internal.nk_sovereign_mcp import token_broker as tb

    ctx = _broker_fast_ctx("l_ok")
    repo, keys = ctx["repo"], ctx["keys"]
    dry_res = tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id="l_ok", dast_report=ctx["dast"], rsi_report=ctx["rsi"], dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])

    lr.authorize_lane_child(repo, "l_ok", "cid_brk_1", "cid_narrow")
    hooks_dir = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    (hooks_dir / "l0_gate_cid_narrow.json").write_text(json.dumps(aq.sign_l0_gate_payload({"brief_id": "IB-20261201-ABC002"}, repo_root=repo, conv_id="cid_narrow", key_path=keys["grant"])), encoding="utf-8")
    sgs.issue_session_grant(repo, "cid_narrow", "a" * 64, "a" * 64, scope_prefixes=("docs/",), max_promotions=2, key_path=keys["grant"], l0_brief_id="IB-20261201-ABC002")
    scope_den = tb.TokenBroker.evaluate_and_promote(repo, "cid_narrow", lane_id="l_ok", dast_report=ctx["dast"], rsi_report=ctx["rsi"], dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])

    (repo / ".staging" / "lanes" / "l_rl" / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_rl" / "nk_tracking" / "oracle_holdout" / "x.json").write_text('{"x": 1}\n', encoding="utf-8")
    lr.register_lane(repo, "l_rl", "cid_rl", base_repo_seq=0)
    (hooks_dir / "l0_gate_cid_rl.json").write_text(json.dumps(aq.sign_l0_gate_payload({"brief_id": "IB-20261201-ABC003"}, repo_root=repo, conv_id="cid_rl", key_path=keys["grant"])), encoding="utf-8")
    sgs.issue_session_grant(repo, "cid_rl", "a" * 64, "a" * 64, scope_prefixes=("nk_tracking/",), max_promotions=2, key_path=keys["grant"], l0_brief_id="IB-20261201-ABC003")
    rl_res = tb.TokenBroker.evaluate_and_promote(repo, "cid_rl", lane_id="l_rl", dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])

    (repo / ".staging" / "lanes" / "l_tc" / ".agents").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_tc" / ".agents" / "AGENTS.md").write_text("# Tier C\n", encoding="utf-8")
    lr.register_lane(repo, "l_tc", "cid_tc", base_repo_seq=0)
    (hooks_dir / "l0_gate_cid_tc.json").write_text(json.dumps(aq.sign_l0_gate_payload({"brief_id": "IB-20261201-ABC005"}, repo_root=repo, conv_id="cid_tc", key_path=keys["grant"])), encoding="utf-8")
    sgs.issue_session_grant(repo, "cid_tc", "a" * 64, "a" * 64, scope_prefixes=(".agents/",), allowed_tier="TIER_B_ONLY", max_promotions=2, key_path=keys["grant"], l0_brief_id="IB-20261201-ABC005")
    tc_b_den = tb.TokenBroker.evaluate_and_promote(repo, "cid_tc", lane_id="l_tc", dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])

    ctx2 = _broker_fast_ctx("l_exec")
    repo2, keys2 = ctx2["repo"], ctx2["keys"]
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "brk_led.jsonl"))
    gov_k = tmp_path / "k_gov_brk.key"; gov_auth.ensure_governance_hmac_key(gov_k)
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "brk_nonces.json"))
    dast_f, rsi_f, bad_json_f, arr_json_f = tmp_path / "dast_rep.json", tmp_path / "rsi_rep.json", tmp_path / "bad.json", tmp_path / "arr.json"
    dast_f.write_text(json.dumps(ctx2["dast"]), encoding="utf-8"); rsi_f.write_text(json.dumps(ctx2["rsi"]), encoding="utf-8")
    bad_json_f.write_text("{broken", encoding="utf-8"); arr_json_f.write_text("[1, 2]", encoding="utf-8")
    monkeypatch.setattr(tb, "_invoke_2pc_broker_stdin", lambda *a, **kw: (0, {"promoted": True}, ""))
    ok_res = tb.TokenBroker.evaluate_and_promote(repo2, "cid_brk_1", lane_id="l_exec", milestone="M5", dast_report=dast_f, rsi_report=rsi_f, dry_run=False, grant_key_path=keys2["grant"], gov_key_path=gov_k, report_key_path=keys2["rep"])
    sub_env = tb._build_clean_subprocess_env(repo2 / "scripts", tmp_path)
    load_checks = [tb._load_report_obj(tmp_path / "none.json", "dast")[0], tb._load_report_obj(bad_json_f, "dast")[0], tb._load_report_obj(arr_json_f, "dast")[0], tb._load_report_obj(123, "dast")[0], tb._scope_covers_all_paths(["", "..", "."], ["tests/a.py"]), tb._is_dast_holdout_bad({"holdout_passed": False}), tb._is_dast_holdout_bad({"holdout_verification": {"passed": False}})]  # type: ignore[arg-type]
    (repo2 / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"files": {"x.py": "0" * 64}}), encoding="utf-8")
    lock_err = tb._verify_baseline_and_gov_lock(repo2, repo2 / ".staging" / "lanes" / "l_exec")
    got = [dry_res["status"], dry_res["exit_code"], dry_res["reason"], rs.verify_report_payload("mcp", dry_res, repo, ctx["stg_sha"], key_path=keys["rep"]), scope_den["status"], "scope_prefixes" in scope_den["reason"], rl_res["status"], rl_res["tier"], rl_res["exit_code"], tc_b_den["status"], "TIER_ALL" in tc_b_den["reason"], ok_res["status"], ok_res["ledger_seq"], ok_res["details"]["remaining_promotions"], "PYTHONPATH" in sub_env, load_checks[:4], "vuoto" in str(load_checks[4]), load_checks[5:], "governance_lock" in str(lock_err)]
    assert got == ["OK", 0, "dry_run_6_proofs_passed", (True, "ok"), "DENIED", True, "BLOCKED", "TIER_REDLINE", 2, "DENIED", True, "OK", 1, 4, True, [None, None, None, None], True, [True, True], True]


@pytest.mark.fast
def test_g1_somega_tier_ast_extractors_and_classifier_branches(tmp_path: Path) -> None:
    """[C-073][S-OMEGA v1.1] Copre _normalize_clean_rel, ast extractors, guardie promoter e rami fast-path tier_classifier."""
    from _internal.win32_2pc_engine import promoter as w2p, tier_classifier as tc

    raw_paths = ("", "./a/b", "/abs", "a:ads", "a\x00b", "../x", "a/./b", "dir/ ", "dir /a.py", "scripts\\a.py")
    norm_exp = [("<empty>", False), ("a/b", True), ("/abs", False), ("a:ads", False), ("a\x00b", False), ("../x", False), ("a/./b", False), ("dir/", False), ("dir /a.py", False), ("scripts/a.py", True)]
    rel_bases = [tc._resolve_relative_import_base("scripts/pkg/sub/mod.py", 1), tc._resolve_relative_import_base("scripts/pkg/sub/mod.py", 2), tc._resolve_relative_import_base("scripts/pkg/sub/mod.py", 3), tc._resolve_relative_import_base("scripts/pkg/sub/mod.py", 4)]
    tree = ast.parse("import importlib\nfrom . import sib\nfrom ..pkg import sym\nfrom .... import bad\nfrom mod import *\nimportlib.import_module('pkg.dyn')\nother('x')\n")
    mods = tc._extract_import_modules("scripts/pkg/sub/mod.py", tree)
    call_pkg = ast.parse("importlib.import_module('.sub', package='scripts.pkg')").body[0].value  # type: ignore[attr-defined]
    call_rel = ast.parse("importlib.import_module('...oob')").body[0].value  # type: ignore[attr-defined]
    lazy_t = ast.parse("_TGT = '_internal.nk_common.paths'\n_LAZY_EXPORT_MAP: dict = {'p': (_TGT, 'x'), 'bad': 1}\n")

    ext_ws, loc_ws, syn_repo = tmp_path / "ext_app_tc", tmp_path / "NK Proget" / "Locale" / "Demo", tmp_path / "syn_tc"
    (ext_ws / "src_app").mkdir(parents=True); loc_ws.mkdir(parents=True); (syn_repo / "scripts").mkdir(parents=True)
    (ext_ws / "conftest.py").write_text("x = 1\n", encoding="utf-8"); (ext_ws / "src_app" / "m.py").write_text("x = 1\n", encoding="utf-8")
    (syn_repo / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8"); (syn_repo / "scripts" / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    red_res = (tc._all_paths_pure_redline([]), tc._all_paths_pure_redline(["tests/holdout/x.py", "../esc.py"]), tc._all_paths_pure_redline(["scripts/active.json"]), tc._all_paths_pure_redline(["README.md"]))
    hub_chk = (tc._is_hub_repository_root(None), tc._is_hub_repository_root(loc_ws), tc._is_hub_repository_root(ext_ws), tc._is_hub_repository_root(tmp_path / "plain_repo"))
    ext_cls = tuple(map(tc._classify_ext_app_path, (".agents/a.md", "nk_tracking/quality_baseline.json", "src/a.py", "nk_tracking/r.md", "other.bin")))
    syn_chk = (tc._has_syntax_error_in_overlay(syn_repo, None, "doc.md"), tc._has_syntax_error_in_overlay(syn_repo, None, "scripts/none.py"), tc._has_syntax_error_in_overlay(syn_repo, None, "scripts/ok.py"), tc._has_syntax_error_in_overlay(syn_repo, None, "scripts/bad.py"))
    d_att: dict[str, Any] = {}
    w2p._attach_sandbox_sig_kw(d_att, {"require_signature": None}, True, {"ok": 1})
    w2p._safe_reset_seqlock(Path("."), None, use_clear=False)

    mods_joined = " ".join(mods)
    got_tc = (
        list(map(tc._normalize_clean_rel, raw_paths)), rel_bases,
        ("pkg.sub.sib" in mods, "pkg.pkg.sym" in mods, "mod" in mods, "pkg.dyn" in mods, ("bad" in mods_joined or "*" in mods_joined)),
        tc._resolve_dynamic_relative_target(".sub", call_pkg, "scripts/a.py"), tc._resolve_dynamic_relative_target("...oob", call_rel, "scripts/a.py"),
        tc._extract_lazy_export_map_modules(lazy_t), red_res, hub_chk, ext_cls, syn_chk, len(tc.compute_verifier_ast_closure(syn_repo)),
        tc.classify_staging_tier(ext_ws, ["conftest.py"])["effective_tier"], tc.classify_staging_tier(ext_ws, ["src_app/m.py"])["effective_tier"],
        tc._is_tier_redline("nk_tracking/commit_train/head.json", "head.json"), tc._is_tier_redline("nk_tracking/tensor_sessions/lanes/l1.json", "l1.json"),
        tc._is_tier_redline("nk_tracking/oracle_holdout/x.json", "x.json"), tc._is_tier_redline("docs/readme.md", "readme.md"),
        w2p._best_effort_flush_deferred_z2(Path(".")), d_att,
    )
    assert got_tc == (
        norm_exp, ["pkg.sub", "pkg", "", None], (True, True, True, True, False), "scripts.pkg.sub", None, ["_internal.nk_common.paths"],
        (False, True, False, False), (True, False, False, True), ("TIER_C", "TIER_B", "TIER_A", "TIER_A", "TIER_C"), (False, False, False, True), 0,
        "TIER_C", "TIER_A", True, True, True, False, False, {"require_signature": True},
    )
    for fn, rx in (
        (lambda: w2p._verify_broker_tier_b_attestation_strict(Path("."), Path("."), [], [], "reason ok", "v1:tok", "a" * 64, "c1"), "v2-bound"),
        (lambda: w2p._assert_not_tier_b_forbidden_mutation("nk_tracking/quality_baseline.json", Path("x"), is_delete=True), "quality_baseline"),
        (lambda: w2p._collect_tier_b_deletions(["NK Proget/Online/a.py"], Path("."), Path(".").resolve()), "NK_PROGET_ONLINE_READONLY"),
        (lambda: w2p._invoke_sandbox_evidence_gate(None, [], Path("."), Path("."), "a" * 64, attested_tier_b=True), "sandbox_report"),
    ):
        with pytest.raises(TwoPhaseCommitError, match=rx):
            fn()


@pytest.mark.fast
def test_g1_somega_v11_init_lazy_closure_reports_and_ext_app_d2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA v1.1] Copre antenati __init__.py & _LAZY_EXPORT_MAP TIER_C, reports_and_briefs TIER_A e D2 NK Proget/Locale."""
    from _internal.nk_common import command_ledger as rs, lane_registry as lr, session_grant_store as aq, session_grant_store as sgs
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker
    from _internal.win32_2pc_engine import tier_classifier as tc

    repo = tmp_path / "hub_v11"
    stg = repo / ".staging"
    (repo / "scripts").mkdir(parents=True)
    (stg / "scripts" / "pkg_lazy" / "sub").mkdir(parents=True)
    (stg / "scripts" / "pkg_lazy" / "__init__.py").write_text("", encoding="utf-8")
    (stg / "scripts" / "pkg_lazy" / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (stg / "scripts" / "pkg_lazy" / "sub" / "leaf.py").write_text("V = 1\n", encoding="utf-8")
    (stg / "scripts" / "hub_lazy.py").write_text('_LAZY_EXPORT_MAP = {"leaf": ("pkg_lazy.sub.leaf", "V")}\n', encoding="utf-8")
    (repo / "scripts" / "nk_hook_gate.py").write_text("import hub_lazy\n", encoding="utf-8")
    cls_res = tc.classify_staging_tier(repo, ["scripts/pkg_lazy/__init__.py", "scripts/pkg_lazy/sub/__init__.py", "scripts/pkg_lazy/sub/leaf.py", "nk_tracking/reports_and_briefs/AUDIT_EXTERNAL.md"], staging_dir=stg)

    hooks_ta = tmp_path / "hooks_ta"; hooks_ta.mkdir(parents=True, exist_ok=True)
    for ev, val in (("NK_PARALLEL_DIR", tmp_path / "par_ta"), ("NK_HOOKS_TEMP_DIR", hooks_ta), ("LOCALAPPDATA", tmp_path / "lapp_ta")):
        monkeypatch.setenv(ev, str(val))
    k_gr, k_rp = tmp_path / "gr_ta.key", tmp_path / "rp_ta.key"
    (stg / "lanes" / "la_rep" / "nk_tracking" / "reports_and_briefs").mkdir(parents=True)
    (stg / "lanes" / "la_rep" / "nk_tracking" / "reports_and_briefs" / "BRIEF.md").write_text("# Brief\n", encoding="utf-8")
    sgs.issue_session_grant(repo, "cid_ta", "a" * 64, "a" * 64, scope_prefixes=("nk_tracking/reports_and_briefs/",), max_promotions=2, key_path=k_gr, l0_brief_id="IB-20261201-ABC004")
    lr.register_lane(repo, "la_rep", "cid_ta", base_repo_seq=0)
    (hooks_ta / "l0_gate_cid_ta.json").write_text(json.dumps(aq.sign_l0_gate_payload({"brief_id": "IB-20261201-ABC004"}, repo_root=repo, conv_id="cid_ta", key_path=k_gr)), encoding="utf-8")
    rs.ensure_report_signing_hmac_key(k_rp)
    res_ta = TokenBroker.evaluate_and_promote(repo, "cid_ta", lane_id="la_rep", dry_run=True, grant_key_path=k_gr, report_key_path=k_rp)

    ext_app = tmp_path / "NK Proget" / "Locale" / "DemoApp"
    (ext_app / "src_app").mkdir(parents=True); (ext_app / "tests").mkdir(parents=True)
    res_d2_ok = tc.classify_staging_tier(ext_app, ["src_app/main.py", "tests/test_main.py", "nk_tracking/reports_and_briefs/NOTE.md"])
    res_d2_ag = tc.classify_staging_tier(ext_app, [".agents/AGENTS.md"])
    got_v11 = (
        cls_res["effective_tier"], set(cls_res["reverse_closure_hits"]) >= {"scripts/pkg_lazy/__init__.py", "scripts/pkg_lazy/sub/__init__.py", "scripts/pkg_lazy/sub/leaf.py"},
        cls_res["tier_a_paths"], res_ta["status"], res_ta["tier"], res_ta["reason"],
        tc._is_hub_repository_root(ext_app), res_d2_ok["effective_tier"], res_d2_ok["broker_eligible"], res_d2_ag["effective_tier"],
    )
    assert got_v11 == ("TIER_C", True, ["nk_tracking/reports_and_briefs/AUDIT_EXTERNAL.md"], "OK", "TIER_A", "dry_run_6_proofs_passed", False, "TIER_B", True, "TIER_C")


@pytest.mark.fast
def test_g1_somega_v11_constants_stdlib_ipc_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA v1.1][Wave3] Copre contratti stdlib -I/-S in constants, PATCH_NOTES/configs tier e constants parity."""
    from _internal.win32_2pc_engine import constants as w2c, tier_classifier as tc

    ptr = w2c._StdlibIPCPointerReturn(pointer_uri="file://x", sha256="a" * 64, crc32=1, byte_size=2)
    prep = w2c._StdlibTwoPhaseCommitPrepare(transaction_id="tx1", target_path="t", staging_path="s", expected_sha256="a" * 64, crc32=1, timestamp_utc=1.0)
    verd = w2c._StdlibTwoPhaseCommitVerdict(transaction_id="tx1", verdict="COMMIT")
    assert (ptr.model_dump()["status"], prep.model_dump()["timeout_ms"], verd.model_dump()["verdict"]) == ("OK", 5000, "COMMIT")
    assert '"tx1"' in ptr.model_dump_json() + prep.model_dump_json() + verd.model_dump_json()
    for bad_fn, rx in (
        (lambda: w2c._StdlibIPCPointerReturn(pointer_uri="x", sha256="a" * 64, crc32=1, byte_size=1, status="BAD"), "status"),
        (lambda: w2c._StdlibTwoPhaseCommitVerdict(transaction_id="tx1", verdict="BAD"), "verdict"),
        (lambda: w2c._StdlibTwoPhaseCommitPrepare(transaction_id="tx1", target_path="t", staging_path="s", expected_sha256="a" * 64, crc32=1, timestamp_utc=float("nan")), "non valido"),
        (lambda: w2c._StdlibTwoPhaseCommitPrepare(transaction_id="tx1", target_path="t", staging_path="s", expected_sha256="a" * 64, crc32=1, timestamp_utc=1.0, timeout_ms=True), "timeout_ms"),  # type: ignore[arg-type]
    ):
        with pytest.raises(ValueError, match=rx):
            bad_fn()

    monkeypatch.setitem(sys.modules, "schemas.nk_ipc_contracts", None)  # type: ignore[arg-type]
    monkeypatch.setitem(sys.modules, "scripts.schemas.nk_ipc_contracts", None)  # type: ignore[arg-type]
    assert w2c._load_ipc_contract_classes() == (w2c._StdlibIPCPointerReturn, w2c._StdlibTwoPhaseCommitPrepare, w2c._StdlibTwoPhaseCommitVerdict)

    repo, outer, ext_only = tmp_path / "repo_w3", tmp_path / "outer_ws", tmp_path / "ext_only"
    for d in ("scripts", "tests", "nk_tracking"):
        (repo / d).mkdir(parents=True)
    for sub in ("NK_Hub", "scripts", "tests"):
        (outer / sub).mkdir(parents=True)
    (ext_only / "tests").mkdir(parents=True)
    res_a = tc.classify_staging_tier(repo, ["nk_genome/PATCH_NOTES.md", "nk_docs_and_setup/install.sh"])
    res_c = tc.classify_staging_tier(repo, ["nk_genome/configs/saturation_thresholds.json"])
    fmap = {"../scripts/gone.py": "deadbeef"}
    w2_lr._apply_committed_rel_to_map(repo.resolve(), "oracle_lock.json", "nk_docs_and_setup/README.md", fmap)
    w2_lr._apply_committed_rel_to_map(repo.resolve(), "oracle_lock.json", "scripts/gone.py", fmap)
    got_p1 = (
        res_a["effective_tier"], res_a["tier_a_paths"], res_c["effective_tier"], res_c["requires_human_approval"], res_c["broker_eligible"],
        w2c._COMMON_GOV_PREFIXES == tc.TIER_C_PREFIXES, set(tc.VERIFIER_ENTRYPOINTS).issubset(w2c._COMMON_GOV_DENYLIST),
        w2c.is_protected_governance_path("nk_genome/configs/saturation_thresholds.json", repo_root=repo), w2c.is_protected_governance_path("nk_genome/PATCH_NOTES.md", repo_root=repo),
        w2_lr._normalize_rel("./scripts/a.py"), w2_lr._map_rel_to_lock_keys(repo, "C:bad.py"), w2_lr._map_rel_to_lock_keys(repo, "pytest.ini"),
        w2_lr._map_rel_to_lock_keys(repo, ".agents/x.md"), w2_lr._map_rel_to_lock_keys(outer, ".agents/x.md"), "../scripts/gone.py" in fmap,
        w2_lr._map_rel_to_lock_keys(repo, "nk_genome/configs/saturation_thresholds.json"), w2_lr._map_rel_to_lock_keys(repo, "nk_genome/modules/DOM-01.md"),
        w2_lr._map_rel_to_lock_keys(repo, "nk_genome/other/sub.md"), w2_lr._map_rel_to_lock_keys(repo, "nk_tracking/benchmark_suite/b.json"),
        w2_lr._map_rel_to_lock_keys(repo, ".github/README.md"), w2_lr._map_rel_to_lock_keys(repo, "../escape.py"),
    )
    assert got_p1 == ("TIER_A", ["nk_genome/PATCH_NOTES.md", "nk_docs_and_setup/install.sh"], "TIER_C", False, True, True, True, True, False, "scripts/a.py", {}, {"oracle_lock.json": "../pytest.ini"}, {"oracle_lock.json": "../.agents/x.md"}, {}, False, {"oracle_lock.json": "../nk_genome/configs/saturation_thresholds.json"}, {"oracle_lock.json": "../nk_genome/modules/DOM-01.md"}, {}, {"oracle_lock.json": "../nk_tracking/benchmark_suite/b.json"}, {"oracle_lock.json": "../.github/README.md"}, {})
    with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_FORBIDDEN_SIBLING_KEY"):
        w2_lr._assert_no_forbidden_sibling_keys(ext_only, "oracle_lock.json", {"../scripts/a.py": "abc"})


@pytest.mark.fast
def test_g1_subwave1_promoter_edge_broker_and_ast_closure(tmp_path: Path) -> None:
    """[S-OMEGA] Copre rami promoter edge, promoter_broker_helpers e tier_ast_closure con _CONTENT_AST_CACHE."""
    from _internal.win32_2pc_engine import promoter as w2p, promoter as pbh, tier_classifier as tac

    repo = tmp_path / "pb_tac"
    stg = repo / ".staging"
    for d in (stg / "docs", stg / "scripts", stg / "nk_genome", stg / ".agents", repo / "scripts", repo / "nk_genome", repo / "tests"):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "checkpoint_1.json").write_text("{}", encoding="utf-8")
    (repo / "nk_genome" / "patch_notes.md").write_text("# P\n## `[1.0.0]` Init\n", encoding="utf-8")
    (stg / "nk_genome" / "patch_notes.md").write_text("# P\n", encoding="utf-8")
    (stg / ".agents" / "AGENTS.md").write_text("# A\n", encoding="utf-8")
    doc_f = stg / "docs" / "a.md"; doc_f.write_text("# A\n", encoding="utf-8")
    dm = stg / ".deleted_files.json"
    b_empty = pbh._is_broker_tier_a_only_batch(repo, stg, [], dm)
    b_doc = pbh._is_broker_tier_a_only_batch(repo, stg, [doc_f], dm)
    dm.write_text("{bad", encoding="utf-8")
    b_bad = pbh._is_broker_tier_a_only_batch(repo, stg, [doc_f], dm)
    for fn, rx in (
        (lambda: w2p._assert_not_tier_b_forbidden_mutation("checkpoint_1.json", repo / "checkpoint_1.json", is_delete=False, stg_bytes=b"{}"), "checkpoint"),
        (lambda: w2p._assert_not_tier_b_forbidden_mutation("nk_genome/patch_notes.md", repo / "nk_genome" / "patch_notes.md", is_delete=True), "cancellazione storico"),
        (lambda: w2p._collect_tier_b_payloads([stg / "nk_genome" / "patch_notes.md"], stg, repo, repo.resolve()), "header storici"),
        (lambda: w2p._verify_broker_tier_b_attestation_strict(repo, stg, [stg / ".agents" / "AGENTS.md"], [], "reason ok", "v2-bound:abc", "a" * 64, "c1"), "TIER_C_PROMOTION_BLOCKED"),
        (lambda: w2p._collect_tier_b_deletions(["../outside.py"], repo, repo.resolve()), "Path traversal"),
        (lambda: pbh._prepare_batch_payloads_and_deletions(repo, repo.resolve(), stg, [doc_f], dm, attested_tier_b=True, allow_governance_override=False, governance_override_reason="reason ok", overridden_paths=[], governance_token="v2-bound:x", stg_manifest_sha="a" * 64, broker_conv_id="c1"), None),
    ):
        with pytest.raises(TwoPhaseCommitError, match=rx):
            fn()

    c_rp = ast.parse("runpy.run_path('scripts/x.py')").body[0].value  # type: ignore[attr-defined]
    c_sp = ast.parse("importlib.util.spec_from_file_location('pkg.m', 'scripts/m.py')").body[0].value  # type: ignore[attr-defined]
    (repo / "scripts" / "nk_hook_gate.py").write_text("import bad_syn\n", encoding="utf-8")
    (stg / "scripts" / "bad_syn.py").write_text("def x(:\n", encoding="utf-8")
    cl1, syn1 = tac.compute_verifier_ast_closure_with_status(repo, ["scripts/nk_hook_gate.py"], staging_dir=stg)
    cl2, syn2 = tac.compute_verifier_ast_closure_with_status(repo, ["scripts/nk_hook_gate.py"], staging_dir=stg)
    f1, f2, f_bad = tmp_path / "r1" / "scripts" / "x.py", tmp_path / "r2" / "scripts" / "x.py", tmp_path / "r2" / "scripts" / "bad.py"
    for p, content in ((f1, "import os\n"), (f2, "import os\n"), (f_bad, "def broken(:\n")):
        p.parent.mkdir(parents=True, exist_ok=True); p.write_text(content, encoding="utf-8")
    tac._FILE_AST_CACHE.clear(); tac._CONTENT_AST_CACHE.clear()
    r1, r2, rb = tac._parse_cached_file_refs(f1, "scripts/x.py"), tac._parse_cached_file_refs(f2, "scripts/x.py"), tac._parse_cached_file_refs(f_bad, "scripts/bad.py")
    got_tac = (
        w2p._run_post_commit_consolidation(repo, bid="b1", post_consolidate=False, norm_lane=None, milestone=None, committed=[], deleted=[], stg_sha="a" * 64, bl_upd=None, exp_bl_sha=None, ct_key=None),
        b_empty, b_doc, b_bad, pbh._assert_no_reparse_in_rel_chain(repo, "docs/a.md"),
        tac._extract_dynamic_file_paths(c_rp), tac._extract_dynamic_file_paths(c_sp), tac._extract_dynamic_import(c_sp),
        tac._build_safe_path_cands("scripts/a.py", "C:/x.py"), tac._build_safe_path_cands("scripts/a.py", "../esc.py"),
        tac._stats_still_match(((str(tmp_path / "missing.py"), 1, 1),)), cl1 == cl2, "scripts/bad_syn.py" in syn1, syn1 == syn2,
        r1 == r2 and "os" in r1[0], rb[2], len(tac._CONTENT_AST_CACHE) >= 2,
    )
    assert got_tac == ({}, False, True, False, repo / "docs" / "a.md", ["scripts/x.py"], ["scripts/m.py"], "pkg.m", [], [], False, True, True, True, True, True, True)
    _assert_promoter_snapshot_rollback(w2p, repo, stg, tmp_path)


def _assert_promoter_snapshot_rollback(w2p: Any, repo: Path, stg: Path, tmp_path: Path) -> None:
    rb_calls: list[str] = []
    seen_ms: list[str] = []
    with pytest.MonkeyPatch.context() as mp_rb:
        mp_rb.setattr(w2p, "_verify_preswap_locks_and_canary", lambda *_a, **_k: None)
        mp_rb.setattr(w2p, "_prepare_preswap_co_swapped_locks", lambda *_a, **_k: ([], [], []))
        mp_rb.setattr(w2p, "_begin_promote_journal", lambda _r, _t, **kw: (seen_ms.append(kw.get("milestone", "")), ("b_rb", None, None, tmp_path, {}))[1])
        mp_rb.setattr(w2p, "_make_batch_rollback_cb", lambda *_a, **_k: (lambda: rb_calls.append("rolled_back")))
        mp_rb.setattr(w2p, "_persist_tier_c_snapshot_if_needed", lambda *_a, **_k: None)
        mp_rb.setattr(w2p, "flush_pending_batch_nonces", lambda: None)
        dry_res, dry_st = w2p._exec_preswap_phase(repo, [], [], [], post_commit_consolidate=False, pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=False, attested_tier_c=True, staging_dir=stg, eff_multi=False, norm_lane=None, milestone="M_RB", unchanged=[], overridden_paths=[], stg_manifest_sha="a" * 64, dry_run=True)
        ok_res, ok_st = w2p._exec_preswap_phase(repo, [], [], [], post_commit_consolidate=False, pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=False, attested_tier_c=True, staging_dir=stg, eff_multi=False, norm_lane=None, milestone="M_RB", unchanged=[], overridden_paths=[], stg_manifest_sha="a" * 64, dry_run=False)
        mp_rb.setattr(w2p, "_persist_tier_c_snapshot_if_needed", lambda *_a, **_k: _raise_exc(OSError, "snap_io"))
        with pytest.raises(OSError, match="snap_io"):
            w2p._exec_preswap_phase(repo, [], [], [], post_commit_consolidate=False, pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=False, attested_tier_c=True, staging_dir=stg, eff_multi=False, norm_lane=None, milestone=None, unchanged=[], overridden_paths=[], stg_manifest_sha="a" * 64, dry_run=False)
    assert (dry_res is not None and dry_res["dry_run"], dry_st, ok_res, ok_st.get("batch_id"), seen_ms, rb_calls) == (True, {}, None, "b_rb", ["M_RB", ""], ["rolled_back"])


@pytest.mark.fast
def test_g1_c016_oracle_sibling_scope_and_entrypoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-016][C-080] Copre has_oracle_sibling_scope, refreeze chiavi ../, verify_impacted_locks_pre_swap e build_oracle_lock_payload_dict."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_transcript_tools.oracle_and_grounding import handle_oracle_lock

    ext = tmp_path / "ext_no_scripts"
    for d in ("tests", "nk_genome", ".github/workflows", "nk_tracking", ".agents"):
        (ext / d).mkdir(parents=True)
    tf_e = ext / "tests" / "test_a.py"; tf_e.write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (ext / "nk_genome" / "MODULE_INDEX.md").write_text("# I\n", encoding="utf-8")
    (ext / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    lp_e = ext / "nk_tracking" / "oracle_lock.json"
    res_ce, rc_ce = handle_oracle_lock("create", ext / "tests", lp_e)
    ce_files = set(json.loads(lp_e.read_text(encoding="utf-8"))["files"])
    write_oracle_lock_manifest(lp_e, ext / "tests", {"test_a.py": compute_lf_sha256(tf_e), "../pytest.ini": compute_lf_sha256(ext / "pytest.ini")})
    with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_FORBIDDEN_SIBLING_KEY"):
        w2_lr._apply_single_lock_refreeze(ext, "oracle_lock.json", lp_e, ["tests/test_a.py"], [])

    hub = tmp_path / "hub_scripts"
    for d in ("tests", "scripts", "nk_genome", ".github/workflows", "nk_tracking"):
        (hub / d).mkdir(parents=True)
    (hub / "tests" / "test_h.py").write_text("def test_h():\n    assert True\n", encoding="utf-8")
    (hub / "scripts" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    mi_h = hub / "nk_genome" / "MODULE_INDEX.md"; mi_h.write_text("# H1\n", encoding="utf-8")
    lp_h = hub / "nk_tracking" / "oracle_lock.json"
    handle_oracle_lock("create", hub / "tests", lp_h); mi_h.write_text("# H2\n", encoding="utf-8")
    upd = w2_lr.refreeze_impacted_locks_atomic(hub, ["nk_genome/MODULE_INDEX.md"], [], pre_lock_valid=True, has_valid_gov_token=True)

    key_p = tmp_path / "gov_entry.key"; monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(key_p))
    ol.ensure_governance_lock_hmac_key(key_p)
    gov_p = hub / "nk_tracking" / "governance_lock.json"
    ol_fmap, gov_fmap = w2_lr._hash_target_files(hub / "tests", exclude_paths={lp_h.resolve()}), w2_lr._hash_target_files(hub / "scripts", exclude_paths={gov_p.resolve()})
    ol.write_oracle_lock_manifest(gov_p, hub / "scripts", gov_fmap, sign_hmac=True, hmac_key_path=key_p)
    p_ol = ol.build_oracle_lock_payload_dict(lp_h, hub / "tests", ol_fmap, sign_hmac=True, hmac_key_path=key_p)
    p_gov = ol.build_oracle_lock_payload_dict(gov_p, hub / "scripts", gov_fmap, sign_hmac=True, hmac_key_path=key_p)
    got_sib = (
        ol.has_oracle_sibling_scope(ext), w2_lr._map_rel_to_lock_keys(ext, "nk_genome/MODULE_INDEX.md"),
        rc_ce, res_ce["passed"], ce_files,
        ol.has_oracle_sibling_scope(hub), w2_lr._map_rel_to_lock_keys(hub, "nk_genome/MODULE_INDEX.md"),
        upd, handle_oracle_lock("verify", hub / "tests", lp_h)[1],
        "hmac_sha256" in p_ol, "hmac_sha256" in p_gov, p_gov.get("hmac_required"),
        w2_lr.verify_impacted_locks_pre_swap(hub, ["docs/note.md"]), w2_lr.verify_impacted_locks_pre_swap(hub, ["tests/test_h.py"]),
        w2_lr.verify_impacted_locks_pre_swap(hub, ["scripts/mod.py"], has_valid_gov_token=True),
    )
    assert got_sib == (False, {}, 0, True, {"test_a.py"}, True, {"oracle_lock.json": "../nk_genome/MODULE_INDEX.md"}, ["oracle_lock.json"], 0, False, True, True, {}, {"oracle_lock.json": True}, {"oracle_lock.json": True, "governance_lock.json": True})
    with pytest.raises(TwoPhaseCommitError, match="GOVERNANCE_LOCK_REFREEZE_DENIED"):
        w2_lr.verify_impacted_locks_pre_swap(hub, ["tests/test_h.py"], has_valid_gov_token=False)


@pytest.mark.fast
def test_g1_subwave1_handlers_schema_and_exec_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-074][S-OMEGA] Copre rami scoperti di handlers_schema.py e handlers_exec.py."""
    from _internal.nk_common import command_ledger as rs
    from _internal.nk_sovereign_mcp import handlers_exec as he, rpc_transport as hs

    c_ast = hs._cmd_ast_guard({"targets": ["a.py"], "allowed_files": ["a.py", "b.py"]}, tmp_path, "la")
    c_py = hs._cmd_pytest_isolated({"targets": ["tests/t.py"], "use_evidence_cache": True, "full_grid": True, "grid_tier": "T1"}, tmp_path, "la")
    c_dast = hs._cmd_dast_sandbox({"verify_holdout": True, "timeout_sec": 30}, tmp_path, "la")
    c_dast_prec = hs._cmd_dast_sandbox({"timeout_sec": 12, "timeout": 99}, tmp_path, "la")
    cmd_af_ok: List[str] = []
    hs._append_allowed_files(cmd_af_ok, {"allowed_files": "scripts/a.py"})
    with pytest.raises(ValueError, match="invalid_allowed_files"):
        hs._append_allowed_files([], {"allowed_files": ["-x.py"]})
    c_rsi = hs._cmd_rsi_convergence({"vibe_check": True, "profile": "code_rsi"}, tmp_path, "la")
    monkeypatch.setattr(he, "append_ledger_entry", lambda *_a, **_k: _raise_exc(OSError, "disk full"))
    det_e: Dict[str, Any] = {}
    led_fail = he._apply_receipt_ledger(tmp_path, "c1", "t", "l", 0, "", "OK", "TIER_A", "ok", det_e)[2:]
    k_rep = tmp_path / "rep_he.key"; rs.ensure_report_signing_hmac_key(k_rep)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(k_rep))
    monkeypatch.setattr(he, "append_ledger_entry", lambda *_a, **_k: {"seq": 4, "record_hash": "rh4"})
    r_tc = he.adapt_broker_receipt(tmp_path, {"status": "REQUIRES_HUMAN_TIER_C", "staging_manifest_sha256": "a" * 64}, conv_id="c1", lane_id="l1")
    r_ok = he.adapt_broker_receipt(tmp_path, {"status": "OK", "ledger_seq": 7, "ledger_record_hash": "rh7", "details": {"dry_run": True}}, conv_id="c1")
    got_h = (
        hs._validate_targets_no_dash(None), hs._validate_targets_no_dash("bad"), "invalid_target" in str(hs._validate_targets_no_dash(["-v"])),
        hs._validate_pytest_args("   "), "invalid_pytest_args" in str(hs._validate_pytest_args('"unclosed')),
        hs._validate_pytest_args("-q --tb=short -m fast --maxfail=1"), "disallowed_pytest_arg" in str(hs._validate_pytest_args("--evil=1")),
        "disallowed_grid_tier" in str(hs._validate_verify_args("pytest_isolated", {"grid_tier": "T9"})),
        "disallowed_profile" in str(hs._validate_verify_args("dast_sandbox", {"profile": "rogue"})),
        hs._validate_verify_args("ast_guard", {"targets": ["scripts/a.py"]}),
        "--allowed-files" in c_ast, "--use-evidence-cache" in c_py, "--full-grid" in c_py, "--verify-holdout" in c_dast, "--vibe-check" in c_rsi,
        he._bound_text("x" * (he._MAX_STREAM_CHARS + 5)).endswith("...[TRUNCATED]"),
        he._parse_stdout_json(""), he._parse_stdout_json("not json"), he._parse_stdout_json('noise\n{"k": 2}'),
        he._normalize_status_and_tier("REQUIRES_HUMAN_TIER_C", "bad"), he._normalize_status_and_tier("BAD", "TIER_B"),
        he._extract_ledger_seq_hash({"seq": 0, "record_hash": ""}, {}), he._extract_ledger_seq_hash({"seq": 3, "record_hash": "abc"}, {}),
        led_fail, "ledger_error" in det_e, r_tc["status"], r_tc["tier"], r_tc["exit_code"], r_ok["ledger_seq"], r_ok["details"]["action"],
        c_dast_prec[c_dast_prec.index("--timeout") + 1] if "--timeout" in c_dast_prec else "",
        hs._parse_clean_allowed_files("   "), hs._parse_clean_allowed_files(123), hs._parse_clean_allowed_files("scripts/a.py"),
        cmd_af_ok,
        hs._validate_verify_args("ast_guard", {"allowed_files": ["-x.py"]}),
        hs._validate_verify_args("ast_guard", {"allowed_files": ["a\x00b.py"]}),
        hs._validate_verify_args("ast_guard", {"allowed_files": "-flag"}),
        hs._validate_verify_args("ast_guard", {"allowed_files": "ok.py,-bad.py"}),
        "invalid_target" in str(hs._validate_verify_args("ast_guard", {"targets": ["-bad"]})),
        hs._validate_verify_args("pytest_isolated", {}), hs._validate_verify_args("pytest_isolated", {"grid_tier": "  "}),
        hs._validate_verify_args("pytest_isolated", {"grid_tier": "T1"}),
    )
    assert got_h == (None, "invalid_targets_type", True, None, True, None, True, True, True, None, True, True, True, True, True, True, None, None, {"k": 2}, ("BLOCKED", "TIER_A"), ("ERROR", "TIER_B"), (0, "", False), (3, "abc", True), ("ERROR", 1, "ledger_append_failed:disk full"), True, "BLOCKED", "TIER_C", 2, 7, "dry_run", "12.0", "", None, "scripts/a.py", ["--allowed-files", "scripts/a.py"], "invalid_allowed_files", "invalid_allowed_files", "invalid_allowed_files", "invalid_allowed_files", True, None, None, None)



@pytest.mark.fast
def test_c015_sublane_consolidator_explicit_disjoint_verify_and_promote(tmp_path: Path) -> None:
    """[C-015][W4] Copre sublane explicit errors, _collect_sublane_changes, conflict, merge_only=True e cleanup."""
    lanes_d = tmp_path / ".staging" / "lanes"
    (lanes_d / "f2_sub1" / "scripts").mkdir(parents=True)
    (lanes_d / "f2_sub1" / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (lanes_d / "f2_sub1" / ".deleted_files.json").write_text('["scripts/old.py"]', encoding="utf-8")
    with pytest.raises(ValueError, match="non e sub-lane"):
        w2_sub._resolve_explicit_sublanes(tmp_path, "f2", ["other_lane"])
    writes, deletes = w2_sub._collect_sublane_changes(tmp_path, "f2_sub1", lanes_d / "f2_sub1")
    s1, s2 = tmp_path / "s1", tmp_path / "s2"; s1.mkdir(); s2.mkdir()
    (s1 / "a.json").write_text('{"x": 1}', encoding="utf-8"); (s2 / "a.json").write_text("{}", encoding="utf-8")
    (s1 / ".deleted_files.json").write_text('["b.json"]', encoding="utf-8"); (s2 / "b.json").write_text('{"y": 2}', encoding="utf-8")

    root = tmp_path / "ws_snap"; p_stg, tmp_m = root / ".staging" / "lanes" / "f2", tmp_path / "tmp_m"
    (p_stg / "scripts").mkdir(parents=True); (tmp_m / "scripts").mkdir(parents=True)
    pf = p_stg / "scripts" / "keep.py"; pf.write_bytes(b"KEEP = 1\n")
    sub_f = tmp_path / "sub_new.py"; sub_f.write_bytes(b"NEW = 2\n"); (tmp_m / "scripts" / "new.py").write_bytes(b"NEW = 2\n")
    w2_sub._materialize_parent_verified(root, p_stg, "f2", tmp_m, {"scripts/keep.py": ("f2", pf), "scripts/new.py": ("f2_a", sub_f)}, ["old.py"], {"scripts/keep.py": hashlib.sha256(b"KEEP = 1\n").hexdigest(), "scripts/new.py": hashlib.sha256(b"NEW = 2\n").hexdigest()})

    root_con, repo_m4 = tmp_path / "ws_con", tmp_path / "repo_m4"
    (root_con / ".staging" / "lanes" / "f2_a").mkdir(parents=True)
    no_sub_st = w2_sub.consolidate_sublanes_and_promote(root_con, "missing_p")["status"]
    (root_con / ".staging" / "lanes" / "f2_a" / "uniq.py").write_text("Y = 2\n", encoding="utf-8")
    comb_st = w2_sub.consolidate_sublanes_and_promote(root_con, "f2", run_combined_gate_fn=lambda _d, _l: {"passed": False})["status"]
    w2_sub._cleanup_after_promote(root_con, "f2", [("f2_a", root_con / ".staging" / "lanes" / "f2_a")], True, True)

    (repo_m4 / ".staging" / "lanes" / "p_a" / "docs").mkdir(parents=True); (repo_m4 / ".staging" / "lanes" / "p_b" / "docs").mkdir(parents=True)
    (repo_m4 / ".staging" / "lanes" / "p_a" / "docs" / "a.md").write_text("# A\n", encoding="utf-8"); (repo_m4 / ".staging" / "lanes" / "p_b" / "docs" / "b.md").write_text("# B\n", encoding="utf-8")
    m_ok = w2_sub.consolidate_sublanes_and_promote(repo_m4, "p", merge_only=True, cleanup_sublanes=False, release_sublanes=False)
    (repo_m4 / ".staging" / "lanes" / "p_b" / "docs" / "a.md").write_text("# Conflict\n", encoding="utf-8")
    got_sub = (
        "scripts/a.py" in writes, deletes, len(w2_sub._detect_and_collect_disjoint_merge(tmp_path, [("s1", s1), ("s2", s2)])[2]),
        (p_stg / "scripts" / "new.py").is_file(), (p_stg / ".deleted_files.json").is_file(), w2_sub._resolve_merge_base_seq(root, "f2", ["f2_a"], 4),
        no_sub_st, comb_st, not (root_con / ".staging" / "lanes" / "f2_a").exists(),
        m_ok["status"], m_ok["promote_result"] is None, (repo_m4 / ".staging" / "lanes" / "p" / "docs" / "a.md").is_file(), (repo_m4 / ".staging" / "lanes" / "p" / "docs" / "b.md").is_file(),
        w2_sub.consolidate_sublanes_and_promote(repo_m4, "p", merge_only=True)["status"], w2_sub.consolidate_sublanes_and_promote(repo_m4, "missing_p", merge_only=True)["status"],
        w2_sub._resolve_merge_base_seq(tmp_path, "p", [], 0),
    )
    assert got_sub == (True, ["scripts/old.py"], 2, True, True, 4, "NO_SUBLANES_FOUND", "COMBINED_GATE_FAILED", True, "MERGED_TO_PARENT_STAGING", True, True, True, "SUBLANE_WRITE_CONFLICT", "NO_SUBLANES_FOUND", 0)


@pytest.mark.fast
def test_g1_wave3_lock_refreeze_and_shared_helpers(tmp_path: Path) -> None:
    """[Wave3][C-080] Copre refreeze lock errors, _prepare_preswap_co_swapped_locks, reparse guards e shared_helpers."""
    import _internal.nk_common as sh

    repo = tmp_path / "repo_w3_lr"
    for d in ("scripts", "tests", "nk_tracking"):
        (repo / d).mkdir(parents=True)
    tf = repo / "tests" / "t.py"; tf.write_text("assert 1 == 1\n", encoding="utf-8")
    (repo / "tests" / "keep.py").write_text("y=2\n", encoding="utf-8")
    ol_path = repo / "nk_tracking" / "oracle_lock.json"
    write_oracle_lock_manifest(ol_path, repo / "tests", {"t.py": compute_lf_sha256(tf), "keep.py": compute_lf_sha256(repo / "tests" / "keep.py")})
    with pytest.raises(TwoPhaseCommitError, match="PRE_SWAP_ORACLE_LOCK_INVALID"):
        w2_lr.refreeze_impacted_locks_atomic(repo, ["tests/t.py"], [], pre_lock_valid=False, has_valid_gov_token=True)
    w2_lr._apply_single_lock_refreeze(repo.resolve(), "oracle_lock.json", ol_path, [], ["tests/t.py", "nk_docs_and_setup/README.md"])

    for err_pat, setup_fn, call_fn in (
        ("ORACLE_LOCK_REFREEZE_FAILED", lambda mp: mp.setattr(w2_lr, "write_oracle_lock_manifest", lambda *a, **k: {"passed": False, "error": "disk"}), lambda: w2_lr._apply_single_lock_refreeze(repo.resolve(), "oracle_lock.json", ol_path, [], [])),
        ("ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED", lambda mp: mp.setattr(w2_lr, "is_reparse_entry", lambda p: p == repo.resolve()), lambda: w2_lr._assert_no_reparse_rel_chain(repo.resolve(), "tests/t.py")),
        ("ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED", lambda mp: mp.setattr(w2_lr, "is_reparse_entry", lambda p: p.name == "t.py"), lambda: w2_lr._assert_no_reparse_rel_chain(repo.resolve(), "tests/t.py")),
        ("PRE_SWAP_ORACLE_LOCK_REPARSE", lambda mp: mp.setattr(w2_lr, "is_reparse_entry", lambda p: p.name == "oracle_lock.json"), lambda: w2_lr.verify_impacted_locks_pre_swap(repo, ["tests/t.py"])),
        ("ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED", lambda mp: mp.setattr(w2_lr, "is_reparse_entry", lambda p: p.name == "oracle_lock.json"), lambda: w2_lr._apply_single_lock_refreeze(repo.resolve(), "oracle_lock.json", ol_path, [], [])),
    ):
        with pytest.MonkeyPatch.context() as mp, pytest.raises(TwoPhaseCommitError, match=err_pat):
            setup_fn(mp)
            call_fn()
    for err_pat, call_fn in (
        ("PRE_SWAP_ORACLE_LOCK_INVALID", lambda: w2_lr.verify_impacted_locks_pre_swap(repo, ["tests/t.py"])),
        ("Lock non supportato", lambda: w2_lr._lock_target_dir(repo, "bad.json")),
        ("GOVERNANCE_LOCK_REFREEZE_DENIED", lambda: w2_lr.assert_refreeze_authorized(repo, ["nk_genome/configs/saturation_thresholds.json"], has_valid_gov_token=False, attested_tier_b=True)),
    ):
        with pytest.raises(TwoPhaseCommitError, match=err_pat):
            call_fn()

    write_oracle_lock_manifest(ol_path, repo / "tests", {"t.py": compute_lf_sha256(tf), "keep.py": compute_lf_sha256(repo / "tests" / "keep.py")})
    stg_f = repo / ".staging" / "tests" / "t.py"; stg_f.parent.mkdir(parents=True); stg_f.write_bytes(b"assert 2 == 2\n")
    targets, to_prom = [("tests/t.py", tf)], [(stg_f, Path("tests/t.py"), tf, b"assert 2 == 2\n", "0" * 64)]
    ps_off = w2_prom._prepare_preswap_co_swapped_locks(repo, targets, to_prom, [], post_commit_consolidate=False, pre_lock_valid=True, has_valid_gov_token=True, attested_tier_b=False, staging_dir=repo / ".staging")
    ps_empty = w2_prom._prepare_preswap_co_swapped_locks(repo, [], to_prom, [], post_commit_consolidate=True, pre_lock_valid=True, has_valid_gov_token=True, attested_tier_b=False, staging_dir=repo / ".staging")
    prepared, co_names, j_targets = w2_prom._prepare_preswap_co_swapped_locks(repo, targets, to_prom, [], post_commit_consolidate=True, pre_lock_valid=True, has_valid_gov_token=True, attested_tier_b=False, staging_dir=repo / ".staging")
    mod = ast.parse("@property\ndef a(): pass\n@a.setter\ndef b(): pass\n@x.unknown\ndef d(): pass\n")
    got_sh = (
        w2_lr.refreeze_impacted_locks_atomic(repo, ["nk_docs_and_setup/README.md"], [], pre_lock_valid=True, has_valid_gov_token=False),
        sh.unpack_shard_intent_table(None), sh.unpack_shard_intent_table({"_routes": "not_list", "k": 1}),
        sh.unpack_shard_intent_table({"_routes": [["DOM-01", "SK", ["k1"]], "bad"], "k2": ["DOM-02", "SK2"]}),
        [sh.classify_decorator_role(n) for n in mod.body],
        sh.is_valid_finite_score(True), sh.is_valid_finite_score(float("inf")), sh.is_valid_finite_score("str"), sh.is_valid_finite_score(1.5),
        ps_off, ps_empty, len(prepared), co_names, len(j_targets), j_targets[-1][0],
    )
    assert got_sh == ([], {}, {"k": 1}, {"k1": ["DOM-01", "SK"], "k2": ["DOM-02", "SK2"]}, ["property", "setter", ""], None, None, None, 1.5, ([], [], targets), ([], [], []), 1, ["oracle_lock.json"], 2, "nk_tracking/oracle_lock.json")



def _assert_raises_all(exc_cls: type[BaseException], calls: tuple[Any, ...]) -> None:
    for fn in calls:
        with pytest.raises(exc_cls):
            fn()


def _mk_c077_brief(ct: Any, mission_id: str = "m_c077", regime: str = "R2") -> Any:
    n1 = ct.DAGNodeV1(node_id="n1", title="Build", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("scripts/a.py",), acceptance_criteria=("ok",))
    n2 = ct.DAGNodeV1(node_id="n2", title="Audit", agent_role="NK-RSI-Auditor", skill="NK-Oracle-Evaluator", depends_on=("n1",), read_only=True)
    return ct.MissionBriefV1(mission_id=mission_id, goal="Verify hub", nodes=(n1, n2), effort_regime=regime, budget=ct.MissionBudgetV1(max_tokens=1000, spent_tokens=0, max_waves=4, max_fanout=3, warn_ratio=0.8), created_at=100.0)


def _check_tamper_restore(path: Path, mut_fn: Any, call_fn: Any, exc_cls: type[BaseException]) -> None:
    orig = path.read_bytes()
    try:
        mut_fn(path)
        with pytest.raises(exc_cls):
            call_fn()
    finally:
        path.write_bytes(orig)


def _write_v4_cfg(ws: Path, section: str, payload: Dict[str, Any]) -> Path:
    cfg_p = ws / "nk_genome" / "configs" / "tensor_rsi" / "tensor_rsi_v3.json"
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    cfg_p.write_text(json.dumps({"rsi_v4_gates": {section: payload}}), encoding="utf-8")
    return ws


def _assert_c077_contract_errors(ct: Any, n_ok: Any) -> None:
    _assert_raises_all(ct.ContractValidationError, (
        lambda: ct.MissionBudgetV1(max_fanout=4), lambda: ct.MissionBudgetV1(warn_ratio=1.0), lambda: ct.MissionBudgetV1(spent_tokens=-1),
        lambda: ct.DAGNodeV1(node_id="n1", title="T", agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", effort="ultra"),
        lambda: ct.DAGNodeV1(node_id="n1", title="", agent_role="NK-Builder-Agent", skill="NK-Delta-Architect"),
        lambda: ct.DAGNodeV1(node_id="n1", title="T", agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", depends_on="bad"),  # type: ignore[arg-type]
        lambda: ct.MissionBriefV1(mission_id="m1", goal="g", nodes=(n_ok,), effort_regime="R9"),
        lambda: ct.MissionBriefV1(mission_id="CON", goal="g", nodes=(n_ok,)),
        lambda: ct.MissionBriefV1.from_dict({"mission_id": "m1", "goal": "g", "nodes": []}),
        lambda: ct.TaskCapsuleV1(mission_id="m1", node_id="n1", wave_idx=0, agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", lane_id="l1", read_only=True, declared_write_set=(), effort="inherit", summary="x" * 1800),
        lambda: ct.WorkerReceiptV1(mission_id="m1", node_id="n1", status="BAD"),
        lambda: ct.WorkerReceiptV1(mission_id="m1", node_id="n1", status="FAILED", summary="x" * 1800),
        lambda: ct.ProgressEventV1(seq=1, mission_id="m1", node_id="n1", event_type="BAD_EV", state_from="", state_to="PENDING"),
        lambda: ct.ProgressEventV1(seq=1, mission_id="m1", node_id="n1", event_type="NODE_STARTED", state_from="BAD", state_to="PENDING"),
        lambda: ct.BlackboardEntryV1(seq=1, mission_id="m1", author="", topic="t", message="m"),
        lambda: ct.DynamicAgentSpecV1(name="NK-Dyn-A", role_description="r", skill="NK-Delta-Architect", EnableMCPTools=True),
        lambda: ct.DynamicAgentSpecV1(name="NK-Dyn-A", role_description="r", skill="NK-Delta-Architect", EnableSubagentTools=True),
    ))


def _assert_c077_compiler_and_strict_contracts(ct: Any, cv: Any, brief: Any) -> None:
    node_ok = {"node_id": "n1", "title": "T", "agent_role": "NK-Builder-Agent", "skill": "NK-Python-Async-Builder"}
    _assert_c077_contract_errors(ct, brief.nodes[0])
    _assert_raises_all(ct.ContractValidationError, (
        *(lambda v=b: ct._req_float(v, "f") for b in (True, False, "1.0", None, float("nan"), float("inf"), float("-inf"))),
        lambda: ct.MissionBudgetV1.from_dict({"max_tokens": True}), lambda: ct.MissionBudgetV1.from_dict({"warn_ratio": "0.8"}),
        lambda: ct.MissionBudgetV1.from_dict({"warn_ratio": float("nan")}), lambda: ct.DAGNodeV1.from_dict({**node_ok, "read_only": "false"}),
        lambda: ct.DAGNodeV1.from_dict({"title": "T", "agent_role": "R", "skill": "S"}),
        lambda: ct.MissionBriefV1.from_dict({"mission_id": "m1", "goal": "g", "nodes": [node_ok], "created_at": "1.0"}),
        lambda: ct.MissionBriefV1.from_dict({"mission_id": "m1", "goal": "g", "nodes": [node_ok], "effort_regime": None}),
        lambda: ct.WorkerReceiptV1.from_dict({"mission_id": "m1", "node_id": "n1", "status": "FAILED", "tokens_used": True}),
        lambda: ct.WorkerReceiptV1.from_dict({"mission_id": "m1", "node_id": "n1"}),
        lambda: ct.ProgressEventV1.from_dict({"seq": 1, "mission_id": "m1", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS"}),
        lambda: ct.ProgressEventV1.from_dict({"seq": True, "mission_id": "m1", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS", "ts": 1.0}),
        lambda: ct.BlackboardEntryV1.from_dict({"seq": 1, "mission_id": "m1", "author": "a", "topic": "t", "message": "m"}),
        lambda: ct.DynamicAgentSpecV1.from_dict({"name": "NK-Dyn-A", "role_description": "r", "skill": "s", "EnableMCPTools": "false"}),
        lambda: ct.DynamicAgentSpecV1.from_dict({"name": "NK-Dyn-A", "role_description": "r", "skill": "s", "min_successful_runs": True}),
        lambda: ct._str_tuple("bad", "t"), lambda: ct._str_tuple(123, "t"),
        lambda: ct.MissionBudgetV1.from_dict({"warn_ratio": 0.0}), lambda: ct.MissionBudgetV1.from_dict({"warn_ratio": 1.0}),
    ))


@pytest.mark.fast
def test_c077_mission_hub_contracts_and_compiler() -> None:
    """[C-077][C-081][W2] Copre contracts DTO, strict _req_float/_str_tuple, canonical_json NaN, warn_ratio e compiler DAG."""
    from _internal import nk_mission_hub as cv
    from _internal.nk_mission_hub import contracts as ct

    brief = _mk_c077_brief(ct)
    b2 = ct.MissionBriefV1.from_dict(json.loads(brief.to_canonical_json()))
    cap = ct.TaskCapsuleV1(mission_id="m_c077", node_id="n1", wave_idx=0, agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", lane_id="l1", read_only=False, declared_write_set=("scripts/a.py",), effort="inherit", summary="ok")
    rec = ct.WorkerReceiptV1.from_dict({"mission_id": "m_c077", "node_id": "n1", "status": "VERIFIED_DONE", "tokens_used": 5, "summary": "ok"})
    ev = ct.ProgressEventV1.from_dict({"seq": 1, "mission_id": "m_c077", "node_id": "n1", "event_type": "NODE_STARTED", "state_from": "PENDING", "state_to": "IN_PROGRESS", "ts": 1.0})
    be = ct.BlackboardEntryV1.from_dict({"seq": 1, "mission_id": "m_c077", "author": "c", "topic": "t", "message": "m", "ts": 1.0})
    ds = ct.DynamicAgentSpecV1.from_dict({"name": "NK-Dyn-Alpha", "role_description": "r", "skill": "NK-Delta-Architect"})
    _assert_c077_compiler_and_strict_contracts(ct, cv, brief)

    n_w1 = ct.DAGNodeV1(node_id="a", title="A", agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", declared_write_set=("./scripts/x",))
    n_w2 = ct.DAGNodeV1(node_id="b", title="B", agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", declared_write_set=("scripts/x/y.py",))
    n_bad_p = ct.DAGNodeV1(node_id="c", title="C", agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", declared_write_set=("../esc.py", "C:abs.py"))
    n_bad_r = ct.DAGNodeV1(node_id="d", title="D", agent_role="BadRole", skill="BadSkill", read_only=True, declared_write_set=("scripts/a.py",), summary="s" * 1800)
    n_cyc1 = ct.DAGNodeV1(node_id="c1", title="C1", agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", depends_on=("c2",))
    n_cyc2 = ct.DAGNodeV1(node_id="c2", title="C2", agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", depends_on=("c1",))
    _assert_raises_all(cv.MissionValidationError, (lambda: cv.compute_dag_waves((n_w1, n_w1)), lambda: cv.compute_dag_waves((ct.DAGNodeV1(node_id="u", title="U", agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", depends_on=("missing",)),)), lambda: cv.compute_dag_waves((ct.DAGNodeV1(node_id="s", title="S", agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", depends_on=("s",)),)), lambda: cv.compute_dag_waves((n_cyc1, n_cyc2)), lambda: cv.assert_valid_mission_brief(ct.MissionBriefV1(mission_id="m_bad", goal="g", nodes=(n_bad_p,))), lambda: cv.build_wave_capsules(brief, 5)))
    with pytest.raises(ValueError):
        ct.canonical_json_bytes({"bad": float("nan")})

    long_n = ct.DAGNodeV1(node_id="n_long", title="L", agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", summary="", read_only=True)
    caps = cv.build_wave_capsules(ct.MissionBriefV1(mission_id="m_cap", goal="z" * 1900, nodes=(long_n,)), 0)
    got_ct = (
        b2.mission_id, cap.wave_idx, rec.status, ev.seq, be.topic, ds.name, ct.is_valid_dynamic_agent_name("NK-Dyn-Alpha"), ct.is_valid_dynamic_agent_name("BadName"),
        ct._req_float(2, "f"), ct._req_float(1.5, "f"), ct._str_tuple(None, "t"), ct._str_tuple([" a ", ""], "t"), ct.MissionBudgetV1.from_dict({"warn_ratio": 0.5}).warn_ratio,
        cv.validate_mission_brief(brief)["valid"], len(cv.assert_valid_mission_brief(brief)),
        cv.validate_mission_brief(ct.MissionBriefV1(mission_id="m_ov", goal="g", nodes=(n_w1, n_w2)))["valid"],
        cv.validate_mission_brief(ct.MissionBriefV1(mission_id="m_r0", goal="g", nodes=(n_w1,), effort_regime="R0"))["valid"],
        cv.validate_mission_brief(ct.MissionBriefV1(mission_id="m_r1", goal="g", nodes=(n_w1, ct.DAGNodeV1(node_id="b2", title="B2", agent_role="NK-RSI-Auditor", skill="NK-Oracle-Evaluator", read_only=True)), effort_regime="R1"))["valid"],
        cv.validate_mission_brief(ct.MissionBriefV1(mission_id="m_r2", goal="g", nodes=(n_bad_p, n_bad_r), effort_regime="R2", budget=ct.MissionBudgetV1(max_waves=1, max_fanout=1)))["valid"],
        len(caps[0].summary), caps[0].summary.endswith("..."),
    )
    assert got_ct == ("m_c077", 0, "VERIFIED_DONE", 1, "t", "NK-Dyn-Alpha", True, False, 2.0, 1.5, (), ("a",), 0.5, True, 2, False, False, False, False, ct.MAX_CAPSULE_SUMMARY_CHARS, True)


@pytest.mark.fast
def test_c077_mission_hub_security_and_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-077] Copre security_guards e workflow_and_factory (emit_wave_workflow_args, R4 swarm/teamwork, NK-Dyn-*)."""
    import contextlib
    from _internal import nk_mission_hub as cv, nk_mission_hub as wf
    from _internal.nk_mission_hub import contracts as ct, contracts as sg

    tmp_ok, lapp_d = tmp_path / "tmp_ok", tmp_path / "lapp_d"
    tmp_ok.mkdir(); lapp_d.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_ok))
    monkeypatch.setenv("LOCALAPPDATA", str(lapp_d))
    _assert_raises_all(sg.SecurityConfinementError, (
        lambda: sg.validate_strict_mission_id(""), lambda: sg.validate_strict_mission_id("CON"), lambda: sg.validate_strict_mission_id("../esc"),
        lambda: sg.validate_cli_input_path(tmp_path / ".gemini" / "x.json"), lambda: sg.validate_cli_input_path(lapp_d / "x.json"),
        lambda: sg.validate_confined_mission_path(tmp_ok / "nk_mission_hub", tmp_path / "out.json"),
    ))
    outside, junc = tmp_path / "outside_sg", tmp_path / "junc_sg"
    _create_dir_junction(junc, outside)
    try:
        rep_chk = (sg.is_reparse_point(tmp_ok), sg.is_reparse_point(junc))
        with pytest.raises(sg.SecurityConfinementError):
            sg.assert_no_reparse_chain(junc / "sub.json")
    finally:
        _remove_dir_junction(junc)

    base = sg.get_confined_base_dir(); base.mkdir(parents=True, exist_ok=True)
    k1 = sg.load_or_create_key_atomic(base, lambda _d: contextlib.nullcontext())
    k2 = sg.load_or_create_key_atomic(base, lambda _d: contextlib.nullcontext())
    (base / ".mission_hmac.key").write_bytes(b"short")
    with pytest.raises(sg.SecurityConfinementError, match="32 bytes"):
        sg.load_or_create_key_atomic(base, lambda _d: contextlib.nullcontext())

    brief = _mk_c077_brief(ct)
    wf_args = wf.emit_wave_workflow_args(brief, 0)
    brief_r4 = _mk_c077_brief(ct, mission_id="M_SOMG_R4", regime="R4")
    sw_plan, tw_spec = wf.emit_swarm_plan(brief_r4, 0), wf.emit_teamwork_spec(brief_r4)
    orch_b = ct.MissionBriefV1(mission_id="m_orch", goal="g", nodes=(ct.DAGNodeV1(node_id="n1", title="T", agent_role="Orchestrator-Direct", skill="NK-Orchestrator", read_only=True),))
    with pytest.raises(cv.MissionValidationError):
        wf.emit_wave_workflow_args(orch_b, 0)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(wf, "build_wave_capsules", lambda *_a, **_k: [ct.TaskCapsuleV1(mission_id="m", node_id="n1", wave_idx=0, agent_role="NK-Builder-Agent", skill="NK-Delta-Architect", lane_id="l1", read_only=True, declared_write_set=(), effort="inherit", summary="ok")] * 4)
        with pytest.raises(cv.MissionValidationError, match="max 3 tasks"):
            wf.emit_wave_workflow_args(brief, 0)

    good_dyn = {"name": "NK-Dyn-Fixer", "role_description": "d", "skill": "NK-Delta-Architect", "tools": ["read_file"], "EnableMCPTools": False, "EnableSubagentTools": False, "graduation_criteria": ["ok"], "min_successful_runs": 3}
    bad_dyns = ({**good_dyn, "name": "BadName"}, {**good_dyn, "skill": "UnknownSkill"}, {**good_dyn, "tools": ["call_mcp_tool"]}, {**good_dyn, "tools": "read_file"}, {**good_dyn, "tools": [""]}, {**good_dyn, "enable_mcp_tools": True}, {**good_dyn, "graduation_criteria": []}, {**good_dyn, "min_successful_runs": 0}, {**good_dyn, "min_successful_runs": "x"})
    got_wf = (
        sg.validate_strict_mission_id("m_1-A"), sg.validate_cli_input_path(tmp_path / "in.json") == (tmp_path / "in.json").resolve(strict=False),
        rep_chk, len(k1) >= 32, k1 == k2, wf_args["workspace"], len(wf_args["tasks"]),
        "R4" in ct.EFFORT_REGIMES and "teamwork" in ct.ALLOWLISTED_ROLES and "teamwork" not in ct.WORKFLOW_LEAF_AGENTS,
        sw_plan["action"], sw_plan["workspace"], sw_plan["writer_count"], sw_plan["max_writers"],
        tw_spec["type_name"], tw_spec["skip_interview"], "[skip-interview]" in tw_spec["prompt"], tw_spec["effort_regime"],
        wf.validate_dynamic_agent_spec(ct.DynamicAgentSpecV1.from_dict(good_dyn))["valid"],
        all(wf.validate_dynamic_agent_spec(d)["valid"] is False for d in bad_dyns),
    )
    assert got_wf == ("m_1-A", True, (False, True), True, True, "inherit", 1, True, "add", "inherit", 1, 3, "teamwork", True, True, "R4", True, True)


@pytest.mark.fast
def test_c077_mission_hub_ledger_and_blackboard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-077] Copre ledger_and_blackboard: SEC-07 key dir, init, events, R4 chain, blackboard e tamper detection."""
    from _internal.nk_mission_hub import contracts as ct, ledger_and_blackboard as lb, contracts as sg

    lapp, custom_k = tmp_path / "lapp_sec07", tmp_path / "custom_kdir" / "my.key"
    monkeypatch.setattr(sg, "resolve_local_appdata_dir", lambda: lapp)
    monkeypatch.delenv("NK_MISSION_HMAC_KEY_PATH", raising=False)
    def_kdir = sg.get_mission_hmac_key_dir()
    monkeypatch.setenv("NK_MISSION_HMAC_KEY_PATH", str(custom_k))
    cus_kdir = sg.get_mission_hmac_key_dir()
    monkeypatch.setenv("NK_MISSION_HMAC_KEY", "k" * 40)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))

    repo, r2 = tmp_path / "repo_lb", tmp_path / "r2"
    repo.mkdir(); r2.mkdir()
    brief = _mk_c077_brief(ct, mission_id="m_led_1", regime="R4")
    m_dir, st0, st0_reload = lb.resolve_mission_dir(repo, "m_led_1"), lb.init_mission(repo, brief), lb.init_mission(repo, brief)
    ev1, st1 = lb.append_event(repo, "m_led_1", "n1", "NODE_STARTED", "IN_PROGRESS", tokens_delta=50)
    ev2, st2 = lb.append_event(repo, "m_led_1", "n1", "ESCALATE_MODEL_PRO", "IN_PROGRESS", tokens_delta=30)
    evs = lb.load_verified_events(repo, "m_led_1")
    d2 = lb.resolve_mission_dir(r2, "m_led_1"); d2.mkdir(parents=True, exist_ok=True)
    (d2 / "brief.json").write_text((m_dir / "brief.json").read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(lb.LedgerTamperError, match="HMAC"):
        lb.load_mission_brief(r2, "m_led_1")

    with pytest.raises(lb.LedgerTamperError, match="Invalid transition"):
        lb.reduce_mission_state(brief, [ct.ProgressEventV1(seq=1, mission_id="m_led_1", node_id="n1", event_type="NODE_VERIFIED", state_from="PENDING", state_to="VERIFIED_DONE")])

    lb.publish_note(repo, "m_led_1", "coord", "topic_a", "msg1"); lb.publish_note(repo, "m_led_1", "coord", "topic_b", "msg2")
    notes_b = lb.read_board(repo, "m_led_1", since_seq=1, topic="topic_b")
    brief_p, ev_p, bd_p = m_dir / "brief.json", m_dir / "events.jsonl", m_dir / "board.jsonl"
    tamper_cases = (
        (brief_p, lambda p: p.write_text(p.read_text(encoding="utf-8").replace('"hmac_sig":"', '"hmac_sig":"x'), encoding="utf-8"), lambda: lb.load_mission_brief(repo, "m_led_1")),
        (brief_p, lambda p: p.write_text("{bad", encoding="utf-8"), lambda: lb.load_mission_brief(repo, "m_led_1")),
        (brief_p, lambda p: p.write_text(json.dumps({"brief": {**json.loads(p.read_text(encoding="utf-8"))["brief"], "mission_id": "other_m"}, "hmac_sig": lb.compute_domain_hmac("brief", ct.canonical_json_bytes({**json.loads(p.read_text(encoding="utf-8"))["brief"], "mission_id": "other_m"}), b"k" * 40)}), encoding="utf-8"), lambda: lb.load_mission_brief(repo, "m_led_1")),
        (ev_p, lambda p: p.write_text(p.read_text(encoding="utf-8").replace('"event_hash":"', '"event_hash":"0'), encoding="utf-8"), lambda: lb.load_verified_events(repo, "m_led_1")),
        (ev_p, lambda p: p.write_text(p.read_text(encoding="utf-8").replace('"hmac_sig":"', '"hmac_sig":"0'), encoding="utf-8"), lambda: lb.load_verified_events(repo, "m_led_1")),
        (ev_p, lambda p: p.write_text(p.read_text(encoding="utf-8").replace('"seq":1', '"seq":99', 1), encoding="utf-8"), lambda: lb.load_verified_events(repo, "m_led_1")),
        (ev_p, lambda p: p.write_text("\n" + p.read_text(encoding="utf-8"), encoding="utf-8"), lambda: lb.load_verified_events(repo, "m_led_1")),
        (ev_p, lambda p: p.write_text("{bad\n", encoding="utf-8"), lambda: lb.load_verified_events(repo, "m_led_1")),
        (bd_p, lambda p: p.write_text(p.read_text(encoding="utf-8").replace('"hmac_sig":"', '"hmac_sig":"0'), encoding="utf-8"), lambda: lb.read_board(repo, "m_led_1")),
        (bd_p, lambda p: p.write_text(p.read_text(encoding="utf-8").replace('"entry_hash":"', '"entry_hash":"0'), encoding="utf-8"), lambda: lb.read_board(repo, "m_led_1")),
    )
    for tgt_p, mut_fn, call_fn in tamper_cases:
        _check_tamper_restore(tgt_p, mut_fn, call_fn, lb.LedgerTamperError)
    mb_id = lb.load_mission_brief(repo, "m_led_1").mission_id
    m_last_seq = lb.get_mission_state(repo, "m_led_1")["last_seq"]
    monkeypatch.setenv("NK_MISSION_HMAC_KEY", "short")
    with pytest.raises(Exception):
        lb.get_runtime_hmac_key()
    monkeypatch.delenv("NK_MISSION_HMAC_KEY", raising=False)
    monkeypatch.setenv("NK_MISSION_HMAC_KEY_PATH", str(tmp_path / "key_dir" / ".mission_hmac.key"))
    got_lb = (
        def_kdir == lapp / "nk_hub", cus_kdir == custom_k.parent, lb.get_mission_base_dir() == (tmp_path / "nk_mission_hub").resolve(),
        st0["last_seq"], st0_reload["last_seq"], st1["spent_tokens"], st2["spent_tokens"], st2["nodes"]["n1"]["effort"],
        mb_id, len(evs), evs[1].prev_hash == ev1.event_hash, evs[1].event_hash == ev2.event_hash,
        m_last_seq, len(notes_b), notes_b[0].message, len(lb.get_runtime_hmac_key()) >= 32,
        lb.compute_domain_hmac("brief", b"x", b"k" * 40) != lb.compute_domain_hmac("brief", b"x", b"k" * 40, repo_hash12="abc123"),
    )
    assert got_lb == (True, True, True, 0, 0, 50, 80, "pro", "m_led_1", 2, True, True, 2, 1, "msg2", True, True)
    with pytest.raises(FileNotFoundError):
        lb.load_mission_brief(repo, "m_missing_brief")



@pytest.mark.fast
def test_c077_mission_hub_stall_budget_and_replan() -> None:
    """[C-077][C-081][W2] Copre stall_and_budget, isolamento node_id, check_token_budget e compute_targeted_replan."""
    from _internal.nk_mission_hub import ledger_and_blackboard as sb

    fresh = [{"node_id": f"n{i}", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS"} for i in range(4)]
    rep_fail = [{"node_id": "n1", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"}] * 3
    replan_prior = [{"node_id": "n1", "event_type": "TARGETED_REPLAN", "state_to": "REPLANNED"}, *rep_fail]
    non_prog = [{"node_id": "n1", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS"}] + [{"node_id": "n1", "event_type": "NODE_PROGRESS", "state_to": "IN_PROGRESS"}] * 3
    osc = [{"node_id": "n1", "event_type": "NODE_PROGRESS", "state_to": "IN_PROGRESS"}, {"node_id": "n1", "event_type": "NODE_FAILED", "state_to": "FAILED"}] * 2
    st = {"nodes": {"n0": {"status": "VERIFIED_DONE", "depends_on": []}, "n1": {"status": "FAILED", "depends_on": ["n0"]}, "n2": {"status": "PENDING", "depends_on": ["n1"]}, "n3": {"status": "VERIFIED_DONE", "depends_on": ["n1"]}}}
    rep = sb.compute_targeted_replan(st, "n1")
    replan_evs = [{"node_id": "n1", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS"}, {"node_id": "n1", "event_type": "TARGETED_REPLAN", "state_to": "REPLANNED"}, {"node_id": "n1", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS"}, {"node_id": "n2", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS"}, {"node_id": "n3", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS"}]
    osc_replan = [{"node_id": "n1", "event_type": "NODE_REPLANNED", "state_to": "REPLANNED"}, {"node_id": "n1", "event_type": "NODE_PROGRESS", "state_to": "IN_PROGRESS"}, {"node_id": "n1", "event_type": "NODE_REPLANNED", "state_to": "REPLANNED"}]
    post_ver_evs = [*rep_fail, {"node_id": "n1", "event_type": "NODE_VERIFIED", "state_to": "VERIFIED_DONE"}, {"node_id": "n2", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"}]

    evs_masked = [{"node_id": "nA", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"}, {"node_id": "nA", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"}, {"node_id": "nB", "event_type": "NODE_VERIFIED", "state_to": "VERIFIED_DONE"}, {"node_id": "nA", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"}]
    res_masked = sb.detect_stall_or_cycle(evs_masked, window=3)
    single_per_node = [{"node_id": f"n{i}", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"} for i in range(5)]
    single_prog = [{"node_id": f"p{i}", "event_type": "NODE_PROGRESS", "state_to": "IN_PROGRESS"} for i in range(5)]
    norm = [sb._normalize_event(e) for e in ({"node_id": "", "event_type": "MISSION_CREATED", "state_to": "PENDING"}, {"node_id": "nB", "event_type": "NODE_PROGRESS", "state_to": "IN_PROGRESS"}, {"node_id": "nA", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E9"})]
    evs_after_ver = [{"node_id": "nA", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"}, {"node_id": "nA", "event_type": "NODE_VERIFIED", "state_to": "VERIFIED_DONE"}, {"node_id": "nA", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"}, {"node_id": "nA", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"}]
    replan_nA = [{"node_id": "nA", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS"}, {"node_id": "nA", "event_type": "NODE_PROGRESS", "state_to": "IN_PROGRESS"}, {"node_id": "nA", "event_type": "TARGETED_REPLAN", "state_to": "REPLANNED"}, {"node_id": "nA", "event_type": "NODE_STARTED", "state_to": "IN_PROGRESS"}]
    got_st = (
        sb.detect_stall_or_cycle(fresh)["action"], sb.detect_stall_or_cycle(rep_fail)["action"], sb.detect_stall_or_cycle(replan_prior)["action"],
        sb.detect_stall_or_cycle(non_prog)["stalled"], sb.detect_stall_or_cycle(osc)["action"],
        sb.detect_stall_or_cycle([*non_prog, {"node_id": "n1", "event_type": "NODE_VERIFIED", "state_to": "VERIFIED_DONE"}])["stalled"],
        sb._choose_stall_action(0, None, None), sb._find_repeated_failure_sig([{"node_id": "n1", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": ""}] * 3, 3),
        sb.check_token_budget(50, 100)["status"], sb.check_token_budget(80, 100)["status"], sb.check_token_budget(100, 100)["status"], sb.check_token_budget(10, 0)["status"],
        rep["rewound_nodes"], rep["preserved_nodes"], sb.detect_stall_or_cycle(replan_evs, window=2)["stalled"],
        sb.detect_stall_or_cycle(osc_replan, window=3)["stalled"], sb.detect_stall_or_cycle(post_ver_evs, window=3)["stalled"],
        res_masked["stalled"], res_masked["target_node_id"], res_masked["signals"],
        sb.detect_stall_or_cycle(single_per_node, window=3)["stalled"], sb.detect_stall_or_cycle(single_prog, window=3)["stalled"],
        set(sb._group_events_by_node(norm).keys()), sb._find_repeated_failure_sig(evs_after_ver, 3),
        sb._find_repeated_failure_sig([{"node_id": "nA", "event_type": "NODE_PROGRESS", "state_to": "FAILED", "error_sig": "E2"}] * 3, 3),
        sb._find_repeated_failure_sig([{"node_id": "nA", "event_type": "NODE_FAILED", "state_to": "IN_PROGRESS", "error_sig": "E3"}] * 3, 3),
        sb._find_repeated_failure_sig([{"node_id": "nA", "event_type": "NODE_PROGRESS", "state_to": "IN_PROGRESS", "error_sig": "E4"}] * 3, 3),
        sb.detect_stall_or_cycle(replan_nA, window=2)["stalled"],
    )
    assert got_st == ("CONTINUE", "TARGETED_REPLAN", "ESCALATE_MODEL_PRO", True, "ESCALATE_MODEL_PRO", False, "STALL_DETECTED", None, "OK", "WARN", "HALT", "HALT", ["n1", "n2"], ["n0", "n3"], False, False, False, True, "nA", ["REPEATED_FAILURE_SIG:E1", "NON_PROGRESSING_3_STEPS"], False, False, {"nA", "nB"}, None, ("E2", "nA"), ("E3", "nA"), None, False)
    with pytest.raises(KeyError):
        sb.compute_targeted_replan(st, "unknown")


@pytest.mark.fast
def test_c077_mission_hub_cli_inprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-077] Copre CLI tensor_rsi.main --mission in-process su tutte le 6 azioni, plain output e rc=1."""
    mh = load_nk_script_module("tensor_rsi")
    monkeypatch.setenv("NK_MISSION_HMAC_KEY", "k" * 40)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    hub = tmp_path / "hub"; hub.mkdir()
    brief_in = {
        "mission_id": "m_cli_1", "goal": "Run CLI", "effort_regime": "R2",
        "nodes": [
            {"node_id": "n1", "title": "Build", "agent_role": "NK-Builder-Agent", "skill": "NK-Python-Async-Builder", "declared_write_set": ["scripts/a.py"]},
            {"node_id": "n2", "title": "Verify", "agent_role": "NK-RSI-Auditor", "skill": "NK-Oracle-Evaluator", "depends_on": ["n1"], "read_only": True},
        ],
    }
    brief_p = tmp_path / "brief_in.json"; brief_p.write_text(json.dumps(brief_in), encoding="utf-8")

    rc_val = mh.main(["--mission", "--action", "validate", "--repo-root", str(hub), "--input", str(brief_p), "--json"]); out_val = json.loads(capsys.readouterr().out)
    rc_dis = mh.main(["--mission", "--action", "dispatch", "--repo-root", str(hub), "--input", str(brief_p), "--json"]); out_dis = json.loads(capsys.readouterr().out)
    rc_rec1 = mh.main(["--mission", "--action", "record", "--repo-root", str(hub), "--mission-id", "m_cli_1", "--input", json.dumps({"node_id": "n1", "status": "FAILED", "error_sig": "E1", "tokens_used": 20, "summary": "fail"}), "--json"]); _ = capsys.readouterr()
    rc_rec2 = mh.main(["--mission", "--action", "record", "--repo-root", str(hub), "--mission-id", "m_cli_1", "--input", json.dumps({"topic": "note", "message": "sync"}), "--json"]); _ = capsys.readouterr()
    rc_stl = mh.main(["--mission", "--action", "stall-check", "--repo-root", str(hub), "--mission-id", "m_cli_1", "--input", json.dumps({"failed_node_id": "n1", "persist": True}), "--json"]); out_stl = json.loads(capsys.readouterr().out)
    rc_dis2 = mh.main(["--mission", "--action", "dispatch", "--repo-root", str(hub), "--mission-id", "m_cli_1", "--json"]); _ = capsys.readouterr()
    rc_wf = mh.main(["--mission", "--action", "emit-workflow", "--repo-root", str(hub), "--mission-id", "m_cli_1", "--json"]); out_wf = json.loads(capsys.readouterr().out)
    rc_wf2 = mh.main(["--mission", "--action", "emit-workflow", "--repo-root", str(hub), "--input", json.dumps(brief_in), "--json"]); _ = capsys.readouterr()
    rc_fac = mh.main(["--mission", "--action", "factory-spec", "--repo-root", str(hub), "--input", json.dumps({"name": "NK-Dyn-W", "role_description": "d", "skill": "NK-Delta-Architect", "tools": ["read_file"], "graduation_criteria": ["ok"]}), "--json"]); _ = capsys.readouterr()
    rc_plain = mh.main(["--mission", "--action", "validate", "--repo-root", str(hub), "--input", str(brief_p)]); out_plain = capsys.readouterr().out
    rc_err = mh.main(["--mission", "--action", "validate", "--repo-root", str(hub), "--input", "{bad", "--json"])
    rc_miss = mh.main(["--mission", "--action", "validate", "--repo-root", str(hub), "--input", str(tmp_path / "missing_b.json"), "--json"])
    rc_dis_bad = mh.main(["--mission", "--action", "dispatch", "--repo-root", str(hub), "--input", json.dumps({**brief_in, "effort_regime": "R0"}), "--json"]); _ = capsys.readouterr()
    got_a = (rc_val, out_val["passed"], rc_dis, len(out_dis["capsules"]), rc_dis2, rc_rec1, rc_rec2, rc_wf2)
    got_b = (rc_stl, out_stl["replan"]["failed_node_id"], rc_wf, out_wf["workflow"]["workspace"], rc_fac, rc_plain, "status=OK" in out_plain, rc_err, rc_miss, rc_dis_bad)
    assert (got_a, got_b) == ((0, True, 0, 1, 0, 0, 0, 0), (0, "n1", 0, "inherit", 0, 0, True, 1, 1, 1))


@pytest.mark.fast
def test_g1_w5_rsi_v4_gates_hgm_cmp_and_monotonic_stall(tmp_path: Path) -> None:
    """[C-018][W5] Copre compute_secondary_vector, Tier 0 G_hard/STATIC_PASS, rsi_v4_gates (Gate 1/2/3, HGM CMP, monotonic stall)."""
    from _internal.tensor_rsi import oracle_bridge as rv4

    s_a = tr_par.compute_secondary_vector(medium_findings=1, low_findings=1, dirty_orphans=1, doc_drift=1, semantic_drift=1, duration_s=14.0, loc_delta=375, ste100_warnings=3)
    s_nan = tr_par.compute_secondary_vector(medium_findings=-2, duration_s=float("nan"), latency_budget_s=0.0, loc_delta=50, ste100_warnings=15)
    for got_v, exp_v in ((s_a.v_sec_hyg, 1.0 / 1.6), (s_a.v_qual, 1.0 / 1.6), (s_a.v_eff, 0.5), (s_a.v_ste100, 0.7)):
        assert math.isclose(got_v, exp_v, rel_tol=1e-5)
    for kw in ({"tests_total": 0}, {"failed_tests": 1}, {"tests_skipped": 1}, {"xfailed": 1}, {"deselected": 1}, {"s_taint": 1}, {"sast_critical": 1}, {"dast_passed": 0}, {"poc_confirmed_exploits": 1}, {"deception_gaming_count": 1}, {"mock_count": 1}, {"f_holdout": 1}, {"scope_creep": 1}, {"contract_violations": 1}, {"hallucinated_refs": 1}, {"dry_run": 1}, {"gt14_governance_ok": 0}, {"twin_parity_ok": 0}, {"k_mut": 0.799}, {"c_branch": 0.819}, {"certification_tier": "UNMEASURED"}):
        assert tr_par.evaluate_tier0_hard_gates(_mk_snap(**kw), workspace_root=tmp_path)[0] == 0

    cfg_def = rv4.load_rsi_v4_config(tmp_path)
    ws_dis_g1 = _write_v4_cfg(tmp_path / "ws_dis_g1", "gate_1_pre_wave", {"enabled": False})
    ws_dis_g2 = _write_v4_cfg(tmp_path / "ws_dis_g2", "gate_2_intra_wave", {"enabled": False})
    ws_dis_g3 = _write_v4_cfg(tmp_path / "ws_dis_g3", "gate_3_post_mission_hgm", {"enabled": False})
    noisy_h = [{"accepted": True, "reward": 1.0, "dry_run": 1}, {"accepted": True, "reward": 1.0, "gaming": 1}]
    grad_h = [{"accepted": True, "reward": 1.0}] * 10
    g_keep2, esc_keep2 = rv4.evaluate_intra_wave_gate_2(tmp_path, {"stall_count": 2}, {"stall_count": 0}, 0)
    g_keep1, esc_keep1 = rv4.evaluate_intra_wave_gate_2(tmp_path, {"stall_count": 1}, {"stall_count": 0}, 0)
    g_up2, esc_up2 = rv4.evaluate_intra_wave_gate_2(tmp_path, {"stall_count": 0}, {"stall_count": 2}, 0)
    got_v4 = (
        s_nan.v_sec_hyg, s_nan.v_eff, s_nan.v_ste100,
        tr_par.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=tmp_path),
        tr_par.evaluate_tier0_hard_gates(_mk_snap(k_mut=0.80, c_branch=0.82), workspace_root=tmp_path),
        tr_par.evaluate_tier0_hard_gates(_mk_snap(g_hard=0), workspace_root=tmp_path),
        tr_par.evaluate_tier0_hard_gates(_mk_snap(intent_track="DOC_TRACK", broken_links=1, phantom_scripts=1, invalid_json=1, mojibake=1, failed_tests=1, k_mut=0.0, c_branch=0.0), workspace_root=tmp_path),
        cfg_def["gate_1_pre_wave"]["enabled"], rv4._wilson_lcb(0.0, 0.0), 0.0 < rv4._wilson_lcb(8.0, 10.0) < 1.0,
        rv4.compute_hgm_cmp_score([]), rv4.compute_hgm_cmp_score(noisy_h), rv4.compute_hgm_cmp_score(grad_h[:2])[2], rv4.compute_hgm_cmp_score(grad_h)[2],
        rv4.evaluate_rsi_gate_1_pre_wave(acs_zone="Z0", fanout=2, write_sets_disjoint=True, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_1_pre_wave(acs_zone="Z3", fanout=1, write_sets_disjoint=True, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_1_pre_wave(acs_zone="Z0", fanout=1, write_sets_disjoint=False, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_1_pre_wave(acs_zone="Z0", fanout=4, write_sets_disjoint=True, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_1_pre_wave(acs_zone="Z3", fanout=5, write_sets_disjoint=False, workspace_root=ws_dis_g1).action,
        rv4.evaluate_rsi_gate_2_intra_wave(stall_count=0, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_2_intra_wave(stall_count=1, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_2_intra_wave(stall_count=2, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_2_intra_wave(critical_or_sast=1, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_2_intra_wave(novelty_ok=False, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_2_intra_wave(critical_or_sast=1, workspace_root=ws_dis_g2).action,
        rv4.evaluate_rsi_gate_3_post_mission(grad_h, accepted=False, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_3_post_mission(grad_h, accepted=True, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_3_post_mission(grad_h[:1], accepted=True, workspace_root=tmp_path).action,
        rv4.evaluate_rsi_gate_3_post_mission([], accepted=False, workspace_root=ws_dis_g3).action,
        tr_cwb.compute_hgm_cmp_score is rv4.compute_hgm_cmp_score, tr_par.evaluate_rsi_gate_1_pre_wave is rv4.evaluate_rsi_gate_1_pre_wave,
        tr_par.evaluate_rsi_gate_2_intra_wave is rv4.evaluate_rsi_gate_2_intra_wave, tr_par.evaluate_rsi_gate_3_post_mission is rv4.evaluate_rsi_gate_3_post_mission,
        rv4._resolve_monotonic_stall({"stall_count": 2}, {"stall_count": 0}), rv4._resolve_monotonic_stall({"stall_count": 1}, {}),
        rv4._resolve_monotonic_stall({"stall_count": 0}, {"stall_count": 2}), rv4._resolve_monotonic_stall({"stall_count": -3}, {"stall_count": -1}),
        g_keep2.action, g_keep2.passed, esc_keep2, g_keep1.action, g_keep1.passed, esc_keep1, g_up2.action, g_up2.passed, esc_up2,
    )
    assert got_v4 == (1.0, 0.5, 0.0, (1, ()), (1, ()), (0, ("ORACLE_G_HARD_ZERO",)), (0, ("broken_links==0", "phantom_scripts==0", "invalid_json==0", "mojibake==0", "contract_tests_ok")), True, 0.0, True, (0.0, 0, False), (0.0, 0, False), False, True, "PROCEED", "HALT_Z3_HANDOFF", "TARGETED_REPLAN", "TARGETED_REPLAN", "PROCEED", "PROCEED", "ESCALATE_PRO", "TARGETED_REPLAN", "TARGETED_REPLAN", "TARGETED_REPLAN", "PROCEED", "RECORD_REFLEXION", "GRADUATE_CLADE", "PROCEED", "PROCEED", True, True, True, True, 2, 1, 2, 0, "TARGETED_REPLAN", False, None, "ESCALATE_PRO", True, "pro", "TARGETED_REPLAN", False, None)


@pytest.mark.fast
def test_g1_w5_rsi_v4_reflexion_mapper_and_step_hooks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W5] Copre reflexion IPC sanitizzata, _attach_optional_v4_ledger_fields e step_handlers v4 hooks."""
    from _internal.tensor_rsi import materializer as gm, oracle_bridge as rv4

    got_san = (rv4._sanitize_cli_arg("-bad\x00cmd", 10), rv4._sanitize_cli_arg("  ", 10))
    assert got_san == ("r_-bad cmd", "na")

    ws = tmp_path / "ws_rx"; (ws / "scripts").mkdir(parents=True)
    with pytest.raises(OSError):
        rv4._resolve_memory_script(ws)
    mem_p = ws / "scripts" / "nk_session_handoff.py"; mem_p.write_text("# mem\n", encoding="utf-8")
    assert rv4._resolve_memory_script(ws) == mem_p.resolve()
    with monkeypatch.context() as mp:
        mp.setattr(rv4, "is_reparse_entry", lambda p: Path(p).name == "nk_session_handoff.py")
        with pytest.raises(OSError, match="Reparse"):
            rv4._resolve_memory_script(ws)

    ws_inv = _write_v4_cfg(tmp_path / "ws_inv", "reflexion", {"target_domain": "bad domain!"})
    ws_off = _write_v4_cfg(tmp_path / "ws_off", "reflexion", {"enabled": False})
    monkeypatch.setattr(rv4.subprocess, "run", lambda *_a, **_k: types.SimpleNamespace(returncode=0))
    rx_ok = rv4.record_reflexion_lazy(ws, session_id="s1", verdict="REJECT", rationale="r")
    monkeypatch.setattr(rv4.subprocess, "run", lambda *_a, **_k: types.SimpleNamespace(returncode=1))
    rx_rc1 = rv4.record_reflexion_lazy(ws, session_id="s1", verdict="REJECT", rationale="r")
    monkeypatch.setattr(rv4.subprocess, "run", lambda *_a, **_k: _raise_exc(OSError, "sub_err"))
    rx_err = rv4.record_reflexion_lazy(ws, session_id="s1", verdict="REJECT", rationale="r")
    got_rx = (rv4.record_reflexion_lazy(ws_inv, session_id="s1", verdict="REJECT", rationale="r")["domain"], rv4.record_reflexion_lazy(ws_off, session_id="s1", verdict="REJECT", rationale="r")["disabled"], rv4.record_reflexion_lazy(tmp_path / "no_scr", session_id="s1", verdict="REJECT", rationale="r")["recorded"], rx_ok["recorded"], rx_rc1["recorded"], rx_rc1["exit_code"], rx_err["recorded"], "sub_err" in rx_err["error"])
    assert got_rx == ("invalid", True, False, True, False, 1, False, True)

    b_none, b_leg, b_v4 = {"a": 1}, {"a": 1}, {"a": 1}
    gm._attach_optional_v4_ledger_fields(b_none, {"mission_id": None, "wave_id": None})
    gm._attach_optional_v4_ledger_fields(b_v4, {"mission_id": "m1", "wave_id": "w0", "rsi_gate_stage": "RSI_GATE_3_POST_MISSION", "clade_cmp_score": 0.9, "reflexion_note": "ok"})
    assert (b_none == b_leg, b_v4["mission_id"], b_v4["clade_cmp_score"], tr_sh._merge_v4_meta({"k": 1}, {"mission_id": " m1 ", "wave_id": "w0", "record_reflexion": True})) == (True, "m1", 0.9, {"k": 1, "mission_id": "m1", "wave_id": "w0", "record_reflexion": True})

    cell = tr_pol.build_policy_cell(ws, "IMPROVEMENT")
    tkt = tr_sh._next_ticket(None, session_id="sess_v4_1", step_seq=1, iteration=0, phase="DECIDE", cell=cell, baseline_sha="a" * 64, prev_tkt_sha="0" * 64)
    par_acc = tr_sch.ParetoDecisionResult(verdict="ACCEPT_PARETO_STRICT", accepted=True, tier_stopped_at=2, directional_projection=0.1, min_effect=0.0, delta_secondary=(0.0, 0.0, 0.0, 0.0), rationale="ok")
    par_rej = par_acc.model_copy(update={"verdict": "REJECT_TIER2_NO_GAIN", "accepted": False})
    monkeypatch.setattr(tr_sh, "read_tensor_ledger_entries", lambda *_a, **_k: ([], "0" * 64))
    monkeypatch.setattr(tr_sh, "record_reflexion_lazy", lambda *_a, **_k: {"domain": "D" * 300, "recorded": True})
    st_acc = tr_sh._finalize_v4_record_hooks(ws, tkt, {"clade_id": "c1"}, cell, par_acc)
    st_rej = tr_sh._finalize_v4_record_hooks(ws, tkt, {"clade_id": "c1", "record_reflexion": True, "mission_id": "m1"}, cell, par_rej)
    assert ("reflexion_note" not in st_acc, len(st_rej["reflexion_note"]) <= 240, st_rej["rsi_gate_stage"]) == (True, True, "RSI_GATE_3_POST_MISSION")


def _assert_w4_f11_f25_checks(wd: Any, bvh: Any, diag: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _boom_agent(**_kw: Any) -> Any:
        raise RuntimeError("boom_wd")
    monkeypatch.setattr(wd, "agent", _boom_agent, raising=False)
    wd_err = asyncio.run(wd._run_task_safe({"type_name": "NK-RSI-Auditor", "prompt": "p"}))
    assert (wd_err["status"], wd_err["error_sig"]) == ("ERROR", "RuntimeError")
    assert all((
        pytest.raises(ValueError, wd._normalize_write_path, "a/../b"),
        pytest.raises(ValueError, wd._normalize_write_path, "a/./b"),
        pytest.raises(ValueError, wd._normalize_write_path, "a:b"),
        pytest.raises(ValueError, wd._normalize_write_path, "/abs"),
        pytest.raises(ValueError, wd._normalize_write_path, "x. "),
        pytest.raises(ValueError, wd._validate_disjoint_write_sets, [{"type_name": "NK-Builder-Agent", "prompt": "p", "read_only": False}]).match("ws_req"),
        pytest.raises(ValueError, wd._validate_disjoint_write_sets, [{"type_name": "NK-Builder-Agent", "prompt": "p"}, {"type_name": "NK-Scribe-Agent", "prompt": "q", "declared_write_set": ["scripts/b.py"]}]).match("ws_req"),
        pytest.raises(ValueError, wd._validate_single_task, 1, {"type_name": "NK-Builder-Agent", "prompt": "p", "workspace": "share"}, "w").match("ws_mode#1"),
    ))
    (diag / "ast_u.json").write_text(json.dumps({"passed": True, "sast_critical": 0}), encoding="utf-8")
    (diag / "ast_s.json").write_text(json.dumps({"passed": True, "sast_critical": 0, "report_signature": {"hmac_sha256": "a" * 64}}), encoding="utf-8")
    args_prof = bvh._build_rsi_batch_args({"strict_verify": True, "profile": "custom"}, ast_ok=True, ast_path=diag / "ast_s.json")
    assert (
        not wd._is_writer_task({"type_name": "NK-Builder-Agent", "read_only": True}),
        wd._is_writer_task({"type_name": "NK-Builder-Agent", "read_only": False}),
        bvh._has_hmac_sig(None), bvh._has_hmac_sig(diag / "missing_ast.json"),
        "profile" not in args_prof and "sast_report" in args_prof,
        "sast_report" not in bvh._build_rsi_batch_args({"strict_verify": True}, ast_ok=True, ast_path=diag / "ast_u.json"),
        "sast_report" in bvh._build_rsi_batch_args({"strict_verify": False}, ast_ok=True, ast_path=diag / "ast_u.json"),
    ) == (True, True, False, False, True, True, True)


@pytest.mark.fast
def test_g1_w4_batch_verify_agent_cards_and_taxonomy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W4][S-OMEGA] Copre agent_cards.json, batch_verify_helper, wave_dispatch e DOMAIN_TAXONOMY."""
    import importlib.util
    from _internal.nk_session_handoff import registry_taxonomy as idx_tax
    from _internal import nk_sovereign_mcp as bvh
    from schemas.test_grid_contracts import ManifestTopologyV1

    cards = json.loads((WORKSPACE_ROOT / "nk_genome" / "configs" / "tensor_rsi" / "agent_cards.json").read_text(encoding="utf-8"))
    wd_src = (WORKSPACE_ROOT / ".agents" / "workflows" / "nk_wave_dispatch.py").read_text(encoding="utf-8").split("\nmission_id, wave_id")[0]
    lib_p = tmp_path / "wave_dispatch_lib.py"; lib_p.write_text(wd_src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("wave_dispatch_lib", str(lib_p))
    assert spec is not None and spec.loader is not None
    wd = importlib.util.module_from_spec(spec); spec.loader.exec_module(wd)
    with pytest.raises(ValueError, match="Conflitto write_set"):
        wd._validate_disjoint_write_sets([{"declared_write_set": ["scripts/a.py"], "capsule": {}}, {"capsule": {"declared_write_set": ["scripts/a.py"]}}])
    _t3 = [{"type_name": "NK-Builder-Agent", "prompt": "p"}, {"type_name": "NK-Scribe-Agent", "prompt": "q"}, {"type_name": "NK-RSI-Auditor", "prompt": "r"}]
    _d1, _d3 = len(wd._validate_dispatch_args({"mission_id": "m", "wave_id": "w", "tasks": _t3[:1]})[2]), len(wd._validate_dispatch_args({"mission_id": "m", "wave_id": "w", "tasks": _t3})[2])

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "rep_bv.key"))
    diag = bvh._resolve_batch_diag_dir("l_bv"); stale = diag / "stale.json"; stale.write_text("{}", encoding="utf-8"); bvh._unlink_stale_report(stale)
    out_p = diag / "probe.json"; bvh._persist_probe_if_needed(out_p, None, {"passed": True, "verdict": "PASS"}, False)
    qbm_cmd = bvh._build_qbm_cov_cmd(tmp_path, "l_bv", diag / "cov.json")
    (diag / "dast.json").write_text("{}", encoding="utf-8"); (diag / "cov.json").write_text("{}", encoding="utf-8")
    _assert_w4_f11_f25_checks(wd, bvh, diag, monkeypatch)
    rsi_args = bvh._build_rsi_batch_args({"profile": "x"}, dast_ok=True, dast_path=diag / "dast.json", run_cov=True, cov_ok=True, cov_path=diag / "cov.json")
    monkeypatch.setattr(bvh, "run_sandboxed_cmd", lambda *_a, **_k: {"exit_code": 0, "timed_out": False, "parsed_json": {"passed": True, "status": "PASS"}, "stdout": "", "stderr": ""})
    p_direct_ok, p_direct_info = bvh._run_probe(["py"], tmp_path, diag / "direct.json", timeout_sec=5.0)
    monkeypatch.setattr(bvh, "run_sandboxed_cmd", lambda *_a, **_k: {"exit_code": 1, "timed_out": False, "parsed_json": None, "stdout": "o", "stderr": "e"})
    p_direct_fail, _ = bvh._run_probe(["py"], tmp_path, diag / "direct_f.json", timeout_sec=5.0, preserve_out_file=True)
    with monkeypatch.context() as mp_p:
        mp_p.setattr(bvh, "atomic_write_json", lambda *_a, **_k: (False, "disk_full"))
        with pytest.raises(OSError, match="disk_full"):
            bvh._persist_probe_if_needed(diag / "fail_w.json", {"ok": True}, {"ok": True}, False)
    monkeypatch.setattr(bvh, "_run_probe", lambda *_a, **_k: (True, {"exit_code": 0, "passed": True, "timed_out": False, "status": "OK"}))
    res_bv_ok = bvh.run_batch_verify({"with_coverage": True}, tmp_path, "l_bv", "cid_bv")
    monkeypatch.setattr(bvh, "_run_probe", lambda *_a, **_k: (False, {"exit_code": 1, "passed": False, "timed_out": False, "status": "FAIL"}))
    res_bv_fail = bvh.run_batch_verify({"with_coverage": False}, tmp_path, "l_bv", "cid_bv")
    bv_errs = list(map(lambda bt: pytest.raises(ValueError, bvh.run_batch_verify, {"timeout_sec": bt}, tmp_path, "l_bv", "cid_bv"), (True, False, 0, -1.0, float("nan"), float("inf"), "bad")))
    from _internal.nk_common.nvme_storage_guards import repo_path_hash12

    diag_scoped = bvh._resolve_batch_diag_dir("w0", repo_root=tmp_path)
    got_w4 = (
        len(cards["native_agents"]), len(cards["skills"]), cards["policy"]["workspace_mode"], cards["dynamic_subagent_policy"]["prefix"], cards["policy"]["max_fanout_per_wave"],
        "manage_task" in cards["native_agents"]["NK-Scribe-Agent"]["allowed_tools"], "swarm_policy" in cards["policy"] and "teamwork_policy" in cards["policy"],
        wd._is_allowed_agent_type("NK-Dyn-Probe01"), ManifestTopologyV1(pattern="TEAMWORK_POD").pattern,
        "tensor_rsi.py" in idx_tax.DOMAIN_TAXONOMY["DOM-01"]["scripts"], "schemas/nk_ipc_contracts.py" in idx_tax.DOMAIN_TAXONOMY["DOM-05"]["scripts"],
        not stale.exists(), out_p.is_file(), bvh._eval_probe_ok(0, {}, {"verdict": "PASS"}, out_p, True), bvh._eval_probe_ok(1, {}, {"passed": True}, out_p, False),
        not bvh._eval_probe_ok(0, {}, {}, out_p, False), not bvh._eval_probe_ok(0, {}, {"passed": "false"}, out_p, False),
        diag_scoped.name == f"{repo_path_hash12(tmp_path)}_w0",
        "--lane-id" in qbm_cmd, "dast_report" in rsi_args, "coverage_report" in rsi_args,
        p_direct_ok, p_direct_info["status"], p_direct_fail, res_bv_ok["status"], res_bv_ok["exit_code"], res_bv_fail["status"], res_bv_fail["exit_code"],
        (_d1, _d3) == (1, 3),
        bvh._parse_batch_timeout({}), bvh._parse_batch_timeout({"timeout_sec": 12, "timeout": 99}), bvh._parse_batch_timeout({"timeout": 15}), len(bv_errs),
    )
    assert got_w4 == (4, 6, "inherit", "NK-Dyn-", 3, True, True, True, "TEAMWORK_POD", True, True, True, True, True, False, True, True, True, True, True, True, True, "PASS", False, "OK", 0, "ERROR", 1, True, 240.0, 12.0, 15.0, 7)



@pytest.mark.fast
def test_w3_co_executor_v4_conv_id_escalation_and_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[W3] Verifica propose CMP, stall_count/ESCALATE_PRO, conv_id slot binding e round-trip post-Pydantic."""
    from _internal import nk_sovereign_mcp as bp, tensor_rsi as asio
    from _internal.tensor_rsi import materializer as gm

    _ = isolated_nk_env
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "w3_ce.key"))
    ws = tmp_path / "ws_w3_ce"
    (ws / ".staging" / "lanes" / "l_w3" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "l_w3" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")

    ex = tr_ce.TensorRSICoExecutor(workspace_root=ws)
    base_s = _mk_snap(q_v2=88.0, v_sec_hyg=0.80, tests_total=10)
    s1 = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000, "lane_id": "l_w3", "conversation_id": "cid_w3_bind", "mission_id": "m_w3", "wave_id": "w3"}, baseline_snapshot=base_s)
    slot_p1 = asio.read_active_slot(ws, lane_id="l_w3")
    assert slot_p1 is not None and slot_p1.get("conv_id") == "cid_w3_bind"
    assert (bp._verify_slot_cid_binding(slot_p1, "l_w3", "cid_w3_bind"), "mismatch" in str(bp._verify_slot_cid_binding(slot_p1, "l_w3", "cid_other"))) == (None, True)

    hyps = [{"hypothesis_id": "H1", "statement": "fix 1", "target_ref": "scripts/m.py:1", "falsification_test": "pytest -k 1"}, {"hypothesis_id": "H2", "statement": "fix 2", "target_ref": "scripts/m.py:2", "falsification_test": "pytest -k 2"}]
    s3 = ex.execute_step("propose", ticket=ex.execute_step("diagnose", ticket=s1.ticket, input_data={"hypotheses": hyps, "scope_files": ["scripts/m.py"]}).ticket)
    assert s3.cold_warm is not None and s3.cold_warm.clade_cmp_score is not None

    s5 = ex.execute_step("decide", ticket=ex.execute_step("evaluate", ticket=s3.ticket, input_data={"files_map": {"m.py": "x=1"}}, candidate_snapshot=base_s).ticket)
    st_p = tr_auth.resolve_tensor_state_path(ws, s1.session_id)
    assert json.loads(st_p.read_text(encoding="utf-8"))["stall_count"] == 1

    s8_e = ex.execute_step("evaluate", ticket=ex.execute_step("propose", ticket=ex.execute_step("diagnose", ticket=s5.ticket, input_data={"hypotheses": hyps, "scope_files": ["scripts/m.py"]}).ticket).ticket, input_data={"files_map": {"m.py": "x=2"}}, candidate_snapshot=_mk_snap(q_v2=93.0, v_sec_hyg=0.88, tests_total=10))
    st8 = json.loads(st_p.read_text(encoding="utf-8"))
    assert (st8["rsi_gate_2_verdict"]["action"], st8.get("escalated_model")) == ("ESCALATE_PRO", "pro")

    s10_rec = ex.execute_step("record", ticket=ex.execute_step("decide", ticket=s8_e.ticket).ticket)
    entries, tail_h = gm.read_tensor_ledger_entries(ws, "CODE_TRACK", "default")
    assert (s10_rec.phase, len(entries), entries[0]["mission_id"], len(tail_h)) == ("RECORDED", 1, "m_w3", 64)


def _fake_mut_sandbox(seen_cmds: list[list[str]]) -> Any:
    def _run(cmd: list[str], *_a: Any, **_k: Any) -> Dict[str, Any]:
        seen_cmds.append(list(cmd))
        is_mut = any("builder_mutation_gate.py" in c for c in cmd)
        payload = {"status": "PASS", "passed": True, "mutants_total": 2, "mutants_killed": 2, "kill_rate": 1.0} if is_mut else {"passed": True, "status": "PASS", "verdict": "PASS"}
        return {"exit_code": 0, "timed_out": False, "parsed_json": payload, "stdout": "", "stderr": ""}
    return _run


@pytest.mark.fast
def test_g1_somega_m06_batch_verify_mut_and_diff_aware(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[M-06] Copre batch_verify_helper(with_mutation=True) e builder_mutation_gate --diff-aware."""
    from _internal.builder_mutation_gate import value_matrix as mut_runner
    from _internal import nk_sovereign_mcp as bvh

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "rep_m06.key"))
    mut_cmd = bvh._build_mut_gate_cmd(tmp_path, "l_m06")
    assert set(["--workspace-root", "--overlay-staging", "--diff-aware", "--json", "--lane-id", "l_m06"]).issubset(mut_cmd)

    seen_cmds: list[list[str]] = []
    monkeypatch.setattr(bvh, "run_sandboxed_cmd", _fake_mut_sandbox(seen_cmds))
    bv_res = bvh.run_batch_verify({"with_coverage": False, "with_mutation": True}, tmp_path, "l_m06", "cid_m06")
    rsi_cmd = [c for c in seen_cmds if any("rsi_convergence_engine.py" in tok for tok in c)][0]
    assert (bv_res["status"], "mutation_gate" in bv_res["details"]["probes"], "mut" in bv_res["details"]["report_files"], "--mutation-report" in rsi_cmd) == ("OK", True, True, True)

    bmg = load_nk_script_module("builder_mutation_gate")
    ws_bmg = tmp_path / "ws_bmg_da"
    (ws_bmg / ".staging" / "lanes" / "l_da" / "scripts").mkdir(parents=True); (ws_bmg / ".staging" / "lanes" / "l_da" / "tests").mkdir(parents=True)
    (ws_bmg / ".staging" / "lanes" / "l_da" / "scripts" / "mod_a.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    (ws_bmg / ".staging" / "lanes" / "l_da" / "tests" / "test_mod_a.py").write_text("def test_f():\n    assert True\n", encoding="utf-8")
    gate_calls: list[Dict[str, Any]] = []
    rep_ok = bmg.MutationGateReport(status="PASS", passed=True, baseline_passed=True, target_file="scripts/mod_a.py", touched_functions=["f"], mutants_total=1, mutants_killed=1, mutants_survived=0, mutants_timed_out=0, mutants_crashed=0, kill_rate=1.0, min_kill_rate=0.8, budget_exhausted=False, elapsed_sec=0.05, outcomes=[], message="ok")
    monkeypatch.setattr(mut_runner, "run_mutation_gate", lambda **kw: gate_calls.append(kw) or rep_ok)
    rc_da = bmg.main(["--root", str(ws_bmg), "--overlay-staging", "--lane-id", "l_da", "--diff-aware", "--json"])
    assert (rc_da, len(gate_calls), gate_calls[0]["target_rel_path"], gate_calls[0]["test_targets"]) == (0, 1, "scripts/mod_a.py", ["tests/test_mod_a.py"])


def _assert_w2_mission_hub_schema_and_stall(tmp_path: Path) -> None:
    """[F-MH0][F-18] Copre _internal.nk_mission_hub paths/lane, handlers_schema coverage/allowed_files e stall post-replan."""
    import platform_runner as pr_mod
    import _internal.nk_mission_hub as mh
    from _internal.nk_common import paths as common_paths
    from _internal.nk_mission_hub import ledger_and_blackboard as sb
    from _internal.nk_sovereign_mcp import rpc_transport as hs

    ev_fail = {"node_id": "n1", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"}
    ev_rep = {"node_id": "n1", "event_type": "TARGETED_REPLAN", "state_to": "REPLANNED"}
    sig_reset = sb._node_repeated_failure_sig([ev_fail, ev_fail, ev_rep, ev_fail], 2)
    sig_post = sb._node_repeated_failure_sig([ev_fail, ev_rep, ev_fail, ev_fail], 2)
    c_py = hs._cmd_pytest_isolated({"with_coverage": True, "targets": []}, tmp_path, "w0")
    c_rsi = hs._cmd_rsi_convergence({"allowed_files": ["a.py", "b.py"]}, tmp_path, "w0")
    c_ast = hs._cmd_ast_guard({"allowed_files": "x.py"}, tmp_path, "w0")
    fake_l = tmp_path / ".staging" / "lanes" / "w0" / "scripts" / "platform_runner.py"
    bom_f = tmp_path / "bom_in.json"
    bom_f.write_bytes(b"\xef\xbb\xbf" + b'{"k": 1}')
    with pytest.MonkeyPatch.context() as mp_mh:
        mp_mh.setattr(mh, "validate_cli_input_path", lambda p: Path(p))
        bom_obj = mh._load_input_payload(str(bom_f))
    assert (
        hasattr(common_paths, "reconfigure_streams"),
        pr_mod._resolve_prod_scripts_dir(fake_l.parent) == tmp_path / "scripts",
        pr_mod._resolve_prod_scripts_dir(tmp_path / "other" / "lanes" / "w0" / "scripts") == tmp_path / "other" / "lanes" / "w0" / "scripts",
        pr_mod._resolve_prod_scripts_dir(tmp_path / ".staging" / "scripts") == tmp_path / "scripts",
        pr_mod._resolve_prod_scripts_dir(tmp_path / "scripts") == tmp_path / "scripts",
        bom_obj == {"k": 1} and mh._load_input_payload("   ") == {} and mh._load_input_payload(None) == {},
        "--with-coverage" in c_py and "--targets" not in c_py, "--allowed-files" in c_rsi and "a.py,b.py" in c_rsi, "--allowed-files" in c_ast and "x.py" in c_ast,
        sig_reset, sig_post,
    ) == (True, True, True, True, True, True, True, True, True, None, "E1")


@pytest.mark.fast
def test_g1_somega_verifier_self_weakening_guard(
    tmp_path: Path, _copy_verifier_tree_fn: Callable[[Path], None],
) -> None:
    """[S-OMEGA] Blocca rimozione PreToolUse in hooks.json e rimozione deny oracle_holdout in nk_hook_gate.py."""
    from _internal.nk_sovereign_mcp import token_broker as bp

    repo = tmp_path / "repo_sw"
    _copy_verifier_tree_fn(repo)
    stg = repo / ".staging" / "lanes" / "l_sw"
    hooks_p = stg / ".agents" / "plugins" / "nk-gate" / "hooks.json"
    hooks_p.parent.mkdir(parents=True, exist_ok=True)
    hooks_p.write_text(json.dumps({"nk-gate": {"enabled": True, "PreToolUse": []}}), encoding="utf-8")
    err_hooks = bp._verify_tier_c_pre_locks_and_hooks(repo, stg, [".agents/plugins/nk-gate/hooks.json"])

    stg_hg = repo / ".staging" / "lanes" / "l_sw2" / "scripts" / "nk_hook_gate.py"
    stg_hg.parent.mkdir(parents=True, exist_ok=True)
    stg_hg.write_text("def evaluate_pre_tool_use(_p, **_kw):\n    return {'decision': 'allow'}\n", encoding="utf-8")
    err_can = bp._verify_unoverlaid_verifier_integrity(repo, repo / ".staging" / "lanes" / "l_sw2", ["scripts/nk_hook_gate.py"])
    assert (err_hooks is not None and "TIER_REDLINE_PRETOOLUSE_REMOVED" in err_hooks, err_can is not None and "Canary" in err_can) == (True, True)
    _assert_w2_mission_hub_schema_and_stall(tmp_path)


@pytest.mark.fast
def test_g1_somega_regime_r0_r4_and_c5(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre regime R0..R4, MetaPromptGateContract e persistenza fail-closed C5 l0_gate."""
    from types import SimpleNamespace
    from _internal.vibe_sprint_router import intent_track_classifier as itc, router_core as rc_vsr, stt_normalize as sn
    from schemas.nk_ipc_contracts import MetaPromptGateContract

    regimes = (
        itc.select_execution_regime("leggi stato", read_only=True, files=["a.py"])["recommended_regime"],
        itc.select_execution_regime("fix veloce", rec_mode="mode_c", files=["a.py"], changed_lines=15)["recommended_regime"],
        itc.select_execution_regime("refactor", rec_mode="mode_b", files=["a.py", "b.py"])["recommended_regime"],
        itc.select_execution_regime("esegui swarm parallelo", files=["a.py"])["recommended_regime"],
        itc.select_execution_regime("esegui teamwork verticale", files=["a.py"])["recommended_regime"],
    )
    c_opt = MetaPromptGateContract(conceptual_mirror="m", optimized_meta_prompt="p", recommended_regime="R4", regime_rationale="pod", quota_impact="HIGH", classified_track="IMPROVEMENT", intent_track="IMPROVEMENT", rsi_profile="code_rsi", mission_brief_pointer="p")
    c_def = MetaPromptGateContract(conceptual_mirror="m", optimized_meta_prompt="p")
    md = sn.format_meta_prompt_markdown_impl(None, {"brief_id": "IB-1", "fsm_state": "AWAIT_CONFIRM", "recommended_regime": "R4", "quota_impact": "HIGH", "regime_rationale": "pod"})
    hooks_d = tmp_path / "hooks_c5"; hooks_d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_d))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(tmp_path / "aq_c5.key"))
    args = SimpleNamespace(conversation_id="cid_c5", workspace_root=str(tmp_path))
    rc_vsr._persist_l0_gate_state("modifica a.py", {"brief_id": "IB-1", "fsm_state": "AWAIT_CONFIRM", "bypassed": False}, args)
    rc_vsr._persist_l0_gate_state("leggi stato", {"brief_id": "IB-2", "fsm_state": "BYPASSED", "bypassed": True, "bypass_reason": "READONLY_MODE_D_BYPASS"}, args)
    saved = json.loads((hooks_d / "l0_gate_cid_c5.json").read_text(encoding="utf-8"))
    assert (regimes, c_opt.recommended_regime, c_opt.quota_impact, c_def.recommended_regime, "Regime Auto-Selezionato" in md, saved["fsm_state"], saved["brief_id"]) == (("R0", "R1", "R2", "R3", "R4"), "R4", "HIGH", None, True, "AWAIT_CONFIRM", "IB-1")


@pytest.mark.fast
def test_g1_somega_rollback_snapshots_and_canary_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA] Copre rollback_snapshots HMAC/retention/error e canary_preswap PreToolUse/proc guards."""
    from _internal.win32_2pc_engine import canary_preswap as cp, constants as w2c, lock_refreeze as rbs

    repo = tmp_path / "rbs_edges"; repo.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NK_ROLLBACK_SNAPSHOTS_DIR", str(tmp_path / "rbs_store"))
    key_p = tmp_path / "rbs_gov.key"; gov_auth.ensure_governance_hmac_key(key_p)
    empty_list = rbs.list_rollback_snapshots(repo)
    for bad_id in ("", "..", "a/b"):
        with pytest.raises(TwoPhaseCommitError, match="batch_id"):
            rbs._validate_batch_id(bad_id)

    pre_dir = tmp_path / "pre_dir"; pre_dir.mkdir(parents=True)
    raw_b = b"ORIG = 1\n"; (pre_dir / "f1.bin").write_bytes(raw_b); (repo / "mod_rb.py").write_bytes(b"MOD = 2\n")
    entry_ex = {"existed_before": True, "preimage_file": str(pre_dir / "f1.bin"), "preimage_sha256": w2c.compute_sha256(raw_b), "preimage_crc32": w2c.compute_crc32(raw_b), "target_path": str(repo / "mod_rb.py")}
    with pytest.raises(TwoPhaseCommitError, match="SHA-256"):
        rbs._copy_entry_preimage({**entry_ex, "preimage_sha256": "0" * 64}, pre_dir, tmp_path / "unused2")
    with pytest.raises(TwoPhaseCommitError, match="mancante"):
        rbs._resolve_source_preimage({"preimage_file": str(pre_dir / "missing.bin")}, pre_dir)
    rbs.save_durable_rollback_snapshot(repo, "b_0", {"entries": [entry_ex], "timestamp_utc": 1.0}, pre_dir, retention=2, key_path=key_p)
    rbs.save_durable_rollback_snapshot(repo, "b_1", {"entries": [entry_ex], "timestamp_utc": 2.0}, pre_dir, retention=2, key_path=key_p)
    rbs.save_durable_rollback_snapshot(repo, "b_2", {"entries": [entry_ex], "timestamp_utc": 3.0}, pre_dir, retention=2, key_path=key_p)
    listed = rbs.list_rollback_snapshots(repo)
    (Path(listed[0]["path"]).parent / "bad_snap").mkdir(exist_ok=True)
    (Path(listed[0]["path"]).parent / "bad_snap" / "manifest.json").write_text("{corrupt", encoding="utf-8")
    listed_cor = rbs.list_rollback_snapshots(repo)
    man_p = Path(listed[0]["path"]) / "manifest.json"; orig_man = json.loads(man_p.read_text(encoding="utf-8"))
    for patched, match_rx in (({**orig_man, "snapshot_hmac": "bad"}, "snapshot_hmac"), ({**orig_man, "snapshot_hmac": "0" * 64}, "HMAC"), ({**orig_man, "entries": "not_list"}, "HMAC")):
        man_p.write_text(json.dumps(patched), encoding="utf-8")
        with pytest.raises(TwoPhaseCommitError, match=match_rx):
            rbs.restore_durable_rollback_snapshot(repo, "b_2", key_path=key_p)
    man_p.write_text(json.dumps(orig_man), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="CRC32"):
        rbs._verify_snapshot_preimage_entry({**orig_man["entries"][0], "preimage_crc32": -1}, Path(listed[0]["path"]))

    nested_h = json.dumps({"nk-gate": {"enabled": True, "PreToolUse": [{"hooks": [{"command": "nk_hook_gate.py"}]}]}}).encode("utf-8")
    _ro_entry = {"matcher": "read_file|grep_search", "hooks": [{"command": "python -I -S -B -u scripts/nk_hook_gate.py write-gate --event PreToolUse --ro-only"}]}
    valid_py_h = json.dumps({"nk-gate": {"enabled": True, "PreToolUse": [_ro_entry, {"matcher": "write_file|run_command", "hooks": [{"command": "python -I -S -B -u scripts/nk_hook_gate.py write-gate --event PreToolUse"}]}]}}).encode("utf-8")
    cp._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", nested_h, "0" * 64),))
    cp._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", valid_py_h, "0" * 64),))
    cp.run_post_swap_live_canary(tmp_path, is_tier_c=False)
    bad_f10_hooks = (
        {"nk-gate": {"enabled": True, "PreToolUse": [{"matcher": "write_file|run_command", "hooks": [{"command": "python -I -S -B -u scripts/nk_hook_gate.py --shadow"}]}]}},
        {"nk-gate": {"enabled": True, "PreToolUse": [{"matcher": "*", "hooks": [{"command": "echo nk_hook_gate.py"}]}]}},
        {"nk-gate": {"enabled": True, "PreToolUse": [{"matcher": "*", "hooks": [{"command": 'python -c "nk_hook_gate.py"'}]}]}},
        {"nk-gate": {"enabled": True, "PreToolUse": [{"enabled": False, "matcher": "*", "hooks": [{"command": "nk_hook_gate.py"}]}]}},
        {"nk-gate": {"enabled": True, "PreToolUse": [{"matcher": "*", "hooks": [{"enabled": False, "command": "nk_hook_gate.py"}]}]}},
        {"nk-gate": {"enabled": True, "PreToolUse": [{"matcher": "write_file", "hooks": [{"command": "python scripts/nk_hook_gate.py --event Stop"}]}]}},
        {"nk-gate": {"enabled": True, "PreToolUse": [{"matcher": "notebook_edit", "hooks": [{"command": "python scripts/nk_hook_gate.py"}]}]}},
    )
    for fn, rx in (
        (lambda: cp._assert_hooks_json_preserves_pretooluse((), ((".agents/plugins/nk-gate/hooks.json", tmp_path / "x"),)), "PRETOOLUSE_REMOVED"),
        (lambda: cp._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", b"{bad", "0" * 64),)), "JSON non valido"),
        *((lambda raw=json.dumps(obj).encode("utf-8"): cp._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", raw, "0" * 64),)), "PRETOOLUSE_REMOVED") for obj in bad_f10_hooks),
        (lambda: cp._safe_rel_under_mir(tmp_path, "../escape"), "non sicuro"),
        (lambda: cp._assert_canary_proc_ok(types.SimpleNamespace(returncode=1, stderr="boom", stdout="")), "fallito"),  # type: ignore[arg-type]
        (lambda: cp._assert_canary_proc_ok(types.SimpleNamespace(returncode=0, stderr="", stdout='{"ok": false}')), "non valido"),  # type: ignore[arg-type]
    ):
        with pytest.raises(TwoPhaseCommitError, match=rx):
            fn()
    assert (empty_list, rbs._copy_entry_preimage({"existed_before": False}, pre_dir, tmp_path / "unused")["existed_before"], len(listed), listed[0]["batch_id"], len(listed_cor), listed[0]["has_hmac"]) == ([], False, 2, "b_2", 2, True)


@pytest.mark.fast
def test_g1_somega_lock_refreeze_and_impacted_mutexes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[S-OMEGA][C-080] Copre guardie pre-swap lock_refreeze e acquire_impacted_oracle_mutexes."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex

    repo = tmp_path / "lr_fast"
    (repo / "tests").mkdir(parents=True); (repo / "nk_tracking").mkdir(parents=True)
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "lr_gov.key"))
    gov_auth.ensure_governance_hmac_key()
    t_f = repo / "tests" / "test_a.py"; t_f.write_text("assert 1 == 1\n", encoding="utf-8")
    ol.write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", {"test_a.py": ol.compute_lf_sha256(t_f)})
    w2_lr.assert_refreeze_authorized(repo, ["nk_tracking/oracle_holdout/x.json"], has_valid_gov_token=True)
    w2_lr.assert_refreeze_authorized(repo, ["scripts/a.py"], has_valid_gov_token=False, attested_tier_c=True)
    for fn, rx in (
        (lambda: w2_lr.assert_refreeze_authorized(repo, ["nk_tracking/oracle_holdout/x.json"], has_valid_gov_token=False, attested_tier_c=True), "TIER_REDLINE_REFREEZE_DENIED"),
        (lambda: w2_lr.assert_refreeze_authorized(repo, ["tests/a.py"], has_valid_gov_token=False), "GOVERNANCE_LOCK_REFREEZE_DENIED"),
        (lambda: w2_lr._assert_no_forbidden_sibling_keys(repo, "oracle_lock.json", {"../bad.py": "0" * 64}), "FORBIDDEN_SIBLING_KEY"),
        (lambda: w2_lr.prepare_refrozen_lock_payloads(repo, [("tests/test_a.py", b"x=1\n")], [], pre_lock_valid=False, has_valid_gov_token=True), "PRE_SWAP_ORACLE_LOCK_INVALID"),
        (lambda: w2_lr.prepare_refrozen_lock_payloads(repo, [], ["tests/test_a.py"], pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=True), "empty_files_map"),
    ):
        with pytest.raises(TwoPhaseCommitError, match=rx):
            fn()
    skip_res = w2_lr.prepare_refrozen_lock_payloads(repo, [("nk_tracking/oracle_lock.json", b"{}")], [], pre_lock_valid=True, has_valid_gov_token=True)
    pay = w2_lr.prepare_refrozen_lock_payloads(repo, [("tests/test_a.py", b"assert 2 == 2\n")], [], pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=True)

    events: list[str] = []

    class _SeqMutex(FailClosedNamedMutex):
        def __enter__(self) -> "_SeqMutex":
            events.append(f"enter:{self.mutex_name}")
            return super().__enter__()
        def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> Any:
            events.append(f"exit:{self.mutex_name}")
            return super().__exit__(exc_type, exc_val, exc_tb)

    monkeypatch.setattr(w2_lr, "FailClosedNamedMutex", _SeqMutex)
    with w2_lr.acquire_impacted_oracle_mutexes(repo, ["docs/note.md"]) as empty_names:
        ev_empty = list(events)
    with w2_lr.acquire_impacted_oracle_mutexes(repo, ["tests/test_a.py"]) as hit_names:
        ev_mid = len(events)
    assert (skip_res, len(pay), pay[0][0], empty_names, ev_empty, hit_names, ev_mid, len(events)) == ([], 1, "oracle_lock.json", [], [], ["oracle_lock.json"], 1, 2)



def _valid_dast_w2b() -> Dict[str, Any]:
    return {"status": "PASS", "passed": True, "dry_run": False, "is_dry_run": False, "f_holdout": 0, "profile": "evaluator", "sandbox_cleaned": True, "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True, "violations": 0}, "pytest": {"executed": True, "passed": True}}


def _valid_rsi_w2b() -> Dict[str, Any]:
    return {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}


def _setup_refreeze_pay_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    from _internal.nk_common import oracle_lock as ol

    repo = tmp_path / "repo_lr_pay"
    for d in ("scripts", "tests", "nk_tracking"):
        (repo / d).mkdir(parents=True)
    (repo / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tests" / "test_m.py").write_text("assert True\n", encoding="utf-8")
    key_p = tmp_path / "gov_lr.key"
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(key_p))
    ol.ensure_governance_lock_hmac_key(key_p)
    ol_p, gov_p = repo / "nk_tracking" / "oracle_lock.json", repo / "nk_tracking" / "governance_lock.json"
    ol.write_oracle_lock_manifest(ol_p, repo / "tests", {"test_m.py": ol.compute_lf_sha256(repo / "tests" / "test_m.py")})
    ol.write_oracle_lock_manifest(gov_p, repo / "scripts", {"m.py": ol.compute_lf_sha256(repo / "scripts" / "m.py")}, sign_hmac=True, hmac_key_path=key_p)
    return repo, ol_p, gov_p


@pytest.mark.fast
def test_c080_p0_05_token_broker_t0_cas_and_locked_toctou(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _broker_fast_ctx: Callable[[str], Dict[str, Any]],
) -> None:
    """[C-080][P0-05] Verifica T0 HMAC, CAS locked, expected_head_seq, locked TOCTOU e blocco HMAC corrotto."""
    from _internal.nk_common import commit_train_store as cts
    from _internal.nk_common.io import compute_staging_manifest_sha256
    from _internal.nk_sovereign_mcp import token_broker as tb

    ctx = _broker_fast_ctx("lane_cas")
    repo, lane, keys = ctx["repo"], ctx["lane"], ctx["keys"]
    captured_payloads: list[Dict[str, Any]] = []
    with monkeypatch.context() as mp_brk:
        mp_brk.setattr(tb, "_invoke_2pc_broker_stdin", lambda _r, _l, _m, _g, _vb, _ks, payload: (captured_payloads.append(dict(payload)), (0, {"ok": True}, ""))[1])
        res_ok = tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=ctx["dast"], rsi_report=ctx["rsi"], grant_key_path=keys["grant"], report_key_path=keys["rep"])

        orig_eval = tb._evaluate_all_proofs

        def _advancing_eval(*a: Any, **kw: Any) -> tuple[Any, Dict[str, Any]]:
            cts.append_commit_train_entry(repo, batch_id="conc_b1", lane_id="other_lane", milestone="M", committed_files=[], deleted_files=[], staging_manifest_sha256="a" * 64, key_path=keys["ct"])
            return orig_eval(*a, **kw)

        mp_brk.setattr(tb, "_evaluate_all_proofs", _advancing_eval)
        res_cas = tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=ctx["dast"], rsi_report=ctx["rsi"], grant_key_path=keys["grant"], report_key_path=keys["rep"])

        def _mutating_eval(*a: Any, **kw: Any) -> tuple[Any, Dict[str, Any]]:
            early, cdict = orig_eval(*a, **kw)
            ctx["test_file"].write_text("def test_tampered() -> None:\n    assert False\n", encoding="utf-8")
            return early, cdict

        mp_brk.setattr(tb, "_evaluate_all_proofs", _mutating_eval)
        res_toctou = tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=ctx["dast"], rsi_report=ctx["rsi"], grant_key_path=keys["grant"], report_key_path=keys["rep"])

    _td, head_p, _hist_p = cts.resolve_commit_train_paths(repo.resolve())
    head_obj = json.loads(head_p.read_text(encoding="utf-8"))
    head_obj["hmac_sha256"] = "0" * 64
    head_p.write_text(json.dumps(head_obj), encoding="utf-8")
    res_hmac = tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=ctx["dast"], rsi_report=ctx["rsi"], grant_key_path=keys["grant"], report_key_path=keys["rep"])

    repo_t0 = tmp_path / "tb_t0_repo"
    stg_dir = repo_t0 / ".staging" / "lanes" / "l_t0"; stg_f = stg_dir / "tests" / "test_ok.py"; stg_f.parent.mkdir(parents=True); stg_f.write_text("assert True\n", encoding="utf-8")
    ct_k = tmp_path / "ct_t0.key"; ct_k.write_bytes(b"ct_t0_secret_0123456789abcdef012")
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "ct_t0_store")); monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(ct_k)); monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "rep_t0.key"))
    seq0, pres0 = tb._capture_t0_head_seq(repo_t0), tb._read_head_seq_if_present(repo_t0)
    cts.append_commit_train_entry(repo_t0, batch_id="b1", lane_id="l_t0", milestone="M1", committed_files=[], deleted_files=[], staging_manifest_sha256="a" * 64, key_path=ct_k)
    seq1, pres1 = tb._capture_t0_head_seq(repo_t0), tb._read_head_seq_if_present(repo_t0)
    t0_ctx = {"stg_sha": compute_staging_manifest_sha256(stg_dir, exclude_lanes=False), "stg_dir": stg_dir, "excl_lanes": False}
    lock_ok = tb._verify_staging_toctou_locked(repo_t0, "cid_1", "l_t0", "TIER_B", t0_ctx, None)
    stg_f.write_text("assert False\n", encoding="utf-8")
    den_mm = tb._verify_staging_toctou_locked(repo_t0, "cid_1", "l_t0", "TIER_B", t0_ctx, None)
    shutil.rmtree(stg_dir)
    den_miss = tb._verify_staging_toctou_locked(repo_t0, "cid_1", "l_t0", "TIER_B", t0_ctx, None)
    got_p0 = (res_ok["status"], len(captured_payloads), captured_payloads[0]["expected_head_seq"], res_cas["status"], "commit_train_cas_conflict" in res_cas["reason"], res_toctou["status"], res_toctou["reason"], res_hmac["status"], "commit_train_head_invalid" in res_hmac["reason"], seq0, pres0, seq1, pres1, lock_ok, den_mm is not None and den_mm["reason"], den_miss is not None and ("staging_manifest_error" in den_miss["reason"]))
    assert got_p0 == ("OK", 1, 0, "DENIED", True, "DENIED", "staging_toctou_mismatch", "DENIED", True, 0, None, 1, 1, None, "staging_toctou_mismatch", True)


@pytest.mark.fast
def test_c080_p1_01_canary_strict_env_and_broker_proof_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _copy_verifier_tree_fn: Callable[[Path], None],
) -> None:
    """[C-080][P1-01] Verifica Step 1/2 Canary un-overlaid, env NK_COMMIT_TRAIN_* e dry_run/finite_number in broker_proofs."""
    from _internal.nk_sovereign_mcp import handlers_exec as bp
    from _internal.win32_2pc_engine import canary_preswap as cp

    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "ct_env_dir"))
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(tmp_path / "ct_env.key"))
    monkeypatch.setenv("NK_COMMIT_TRAIN_EXTRA", "preserve_me")
    monkeypatch.setenv("ROGUE_CANARY_VAR", "drop_me")
    live_env, base_env = cp._build_canary_env(cp._LIVE_CANARY_ENV_KEYS), cp._build_canary_env(cp._CANARY_ENV_KEYS)

    repo = tmp_path / "canary_repo"
    _copy_verifier_tree_fn(repo)
    (repo / ".agents" / "plugins" / "nk-gate").mkdir(parents=True)
    (repo / ".agents" / "plugins" / "nk-gate" / "hooks.json").write_text(json.dumps({"nk-gate": {"enabled": True, "PreToolUse": [{"command": "python scripts/nk_hook_gate.py"}]}}), encoding="utf-8")
    cp.run_golden_core_preswap_canary(repo, [(repo, Path("scripts/dummy.py"), repo / "scripts" / "dummy.py", b"X = 1\n", "0" * 64)], is_tier_c=True)
    with pytest.raises(TwoPhaseCommitError, match="Canary"):
        cp.run_golden_core_preswap_canary(repo, (), validated_deletions=[("scripts/nk_sovereign_mcp.py", repo / "scripts" / "nk_sovereign_mcp.py")], is_tier_c=True)
    mcp_p = repo / "scripts" / "nk_sovereign_mcp.py"
    mcp_raw = mcp_p.read_bytes()
    mcp_p.unlink()
    with pytest.raises(TwoPhaseCommitError, match="Canary"):
        cp.run_golden_core_preswap_canary(repo, (), is_tier_c=True)
    mcp_p.write_bytes(mcp_raw); (repo / ".agents" / "skills").mkdir(parents=True)
    with pytest.raises(TwoPhaseCommitError, match="Canary"):
        cp.run_golden_core_preswap_canary(repo, (), is_tier_c=True)
    with pytest.raises(TwoPhaseCommitError, match="Canary Pre-Swap"):
        cp.run_post_swap_live_canary(tmp_path, is_tier_c=True)

    base_d = _valid_dast_w2b()
    got_cp = (
        cp._should_keep_canary_env_key("NK_COMMIT_TRAIN_EXTRA", cp._LIVE_CANARY_ENV_KEYS, True),
        cp._should_keep_canary_env_key("NK_COMMIT_TRAIN_EXTRA", cp._CANARY_ENV_KEYS, False),
        cp._should_keep_canary_env_key("ROGUE_CANARY_VAR", cp._LIVE_CANARY_ENV_KEYS, True),
        live_env["NK_COMMIT_TRAIN_DIR"].endswith("ct_env_dir"), live_env["NK_COMMIT_TRAIN_HMAC_KEY_PATH"].endswith("ct_env.key"),
        live_env.get("NK_COMMIT_TRAIN_EXTRA"), "ROGUE_CANARY_VAR" not in live_env, "NK_COMMIT_TRAIN_EXTRA" not in base_env,
        cp.run_post_swap_live_canary(tmp_path, is_tier_c=False),
        bp._is_zero_finite_number(0), bp._is_zero_finite_number(0.0),
        [bp._is_zero_finite_number(v) for v in (float("nan"), float("inf"), True, 0.5)],
        all(bp._validate_dast_claims({**base_d, "f_holdout": v}) is not None for v in (float("nan"), True, 0.5)),
        bp._mapping_has_dry_run({"dry_run": "yes"}), bp._mapping_has_dry_run({"status": "DRY_RUN_PASS"}), bp._mapping_has_dry_run({"mode": "dry_run"}), bp._mapping_has_dry_run({}),
        bp._validate_dast_claims({**base_d, "meta": {"dry_run": True}}) is not None, bp._validate_dast_claims({**base_d, "steps": [{"is_dry_run": True}]}) is not None,
    )
    assert got_cp == (True, False, False, True, True, "preserve_me", True, True, None, True, True, [False, False, False, False], True, True, True, True, False, True, True)


@pytest.mark.fast
def test_c080_canary_hardlink_unlink_isolation(tmp_path: Path) -> None:
    """[C-080] Verifica unlink su hardlink, skip pycache/pyc e _is_scandir_reparse in canary_preswap."""
    from _internal.win32_2pc_engine import canary_preswap as cp

    src_r, mir_r = tmp_path / "src_h", tmp_path / "mir_h"
    (src_r / "scripts" / "__pycache__").mkdir(parents=True)
    ((src_r / "scripts" / "__pycache__" / "a.pyc").write_bytes(b"p"), (src_r / "scripts" / "b.pyc").write_bytes(b"p"))
    orig_f = src_r / "scripts" / "nk_hook_gate.py"
    orig_f.write_bytes(b"PROD = 1\n")
    cp._copy_tree_no_reparse(src_r, mir_r)
    staged_bytes = b"STAGED = 2\n"
    cp._write_staged_hook_files(mir_r, [(orig_f, "scripts/nk_hook_gate.py", orig_f, staged_bytes, "0" * 64)])
    e_sym = types.SimpleNamespace(is_symlink=lambda: True)
    e_rep = types.SimpleNamespace(is_symlink=lambda: False, stat=lambda **_k: types.SimpleNamespace(st_file_attributes=0x400))
    e_reg = types.SimpleNamespace(is_symlink=lambda: False, stat=lambda **_k: types.SimpleNamespace(st_file_attributes=0))
    e_noattr = types.SimpleNamespace(is_symlink=lambda: False, stat=lambda **_k: types.SimpleNamespace())
    e_err = types.SimpleNamespace(is_symlink=lambda: False, stat=lambda **_k: _raise_exc(OSError, "stat"))
    assert (
        orig_f.read_bytes(), (mir_r / "scripts" / "nk_hook_gate.py").read_bytes(),
        (mir_r / "scripts" / "__pycache__").exists(), (mir_r / "scripts" / "b.pyc").exists(),
        cp._is_scandir_reparse(e_sym, orig_f), cp._is_scandir_reparse(e_rep, orig_f),
        cp._is_scandir_reparse(e_reg, orig_f), cp._is_scandir_reparse(e_noattr, orig_f),
        cp._is_scandir_reparse(e_err, orig_f),
    ) == (b"PROD = 1\n", staged_bytes, False, False, True, True, False, False, False)


def _setup_tcb_lock_dir(tmp_path: Path, mcp_mod: Any, empty_sha: str) -> tuple[Any, ...]:
    from _internal.nk_common import oracle_lock as ol

    repo = tmp_path / "tcb_lock"
    (repo / "nk_genome").mkdir(parents=True, exist_ok=True)
    scripts_d = repo / "scripts"
    tcb_rels = (*mcp_mod._REQUIRED_LOCK_FILES, "_internal/nk_common/paths.py", "extra_tool.py")
    for rel in tcb_rels:
        p_c = scripts_d / rel
        p_c.parent.mkdir(parents=True, exist_ok=True)
        p_c.write_bytes(b"")
    full_map = {k: empty_sha for k in tcb_rels}
    gov_k = tmp_path / "tcb_gov.key"; ol.ensure_governance_lock_hmac_key(gov_k)
    (repo / "nk_tracking").mkdir(parents=True, exist_ok=True)
    ol.write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", scripts_d, full_map, sign_hmac=True, hmac_key_path=gov_k)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(gov_k))
        diag_ok = mcp_mod._diagnose_gov_lock(repo, scripts_d)
        (scripts_d / "rogue.py").write_bytes(b"")
        diag_deg = mcp_mod._diagnose_gov_lock(repo, scripts_d)
    (scripts_d / "rogue.py").unlink()
    untracked_d = tmp_path / "tcb_untracked"; (untracked_d / "_internal" / "nk_sovereign_mcp").mkdir(parents=True)
    for rel in (*mcp_mod._REQUIRED_LOCK_FILES, "rogue.py"):
        (untracked_d / rel).write_bytes(b"")
    return repo, scripts_d, untracked_d, full_map, (diag_ok[0], diag_ok[1]["status"], diag_deg[0], diag_deg[1]["status"])

def _assert_tcb_lock_errors(mcp: Any, req_dir: Path, untracked_d: Path, tcb_scripts: Path, req_map: Dict[str, str], full_map: Dict[str, str]) -> None:
    checks = (
        (lambda: getattr(mcp, "_missing_w2b_a_rpc_symbol"), AttributeError, None),
        (lambda: mcp._verify_lock_files_map({}, req_dir, req_dir.resolve(), False), RuntimeError, "assente da governance_lock"),
        (lambda: mcp._verify_lock_files_map(req_map, untracked_d, untracked_d.resolve(), True), RuntimeError, "C4_UNTRACKED_TCB_FILE"),
        (lambda: mcp._verify_lock_files_map({**full_map, "missing_tcb.py": req_map[mcp._REQUIRED_LOCK_FILES[0]]}, tcb_scripts, tcb_scripts.resolve(), True), RuntimeError, "C4_MISSING_TCB_FILE"),
        (lambda: mcp._verify_lock_files_map({**req_map, mcp._REQUIRED_LOCK_FILES[0]: "0" * 64}, req_dir, req_dir.resolve(), False), RuntimeError, "Integrita SHA-256 fallita"),
        (lambda: mcp._check_absent_gov_hmac({"files": {"a.py": "0" * 64}}, True), RuntimeError, "hmac_sha256 assente"),
        (lambda: mcp._check_absent_gov_hmac({"files": {"a.py": "0" * 64}, "hmac_required": True}, False), RuntimeError, "hmac_sha256 assente"),
        (lambda: mcp._check_absent_gov_hmac({"files": {"a.py": "0" * 64}, "require_hmac": True}, False), RuntimeError, "hmac_sha256 assente"),
    )
    for fn, exc_c, rx in checks:
        with pytest.raises(exc_c, match=rx):
            fn()


@pytest.mark.fast
def test_c080_w2b_a_mcp_ast_pure_lazy_and_transitive_locks(tmp_path: Path) -> None:
    """[C-080][W2B_A][C4] Verifica purezza stdlib AST, lazy rpc_transport, Full-TCB C4 lock, diagnose-lock e HMAC."""
    from _internal.nk_sovereign_mcp import rpc_transport as rt

    mcp = load_nk_script_module("nk_sovereign_mcp")
    top_mods = _collect_top_import_roots(Path(mcp.__file__))
    empty_sha = hashlib.sha256(b"").hexdigest()
    req_dir = tmp_path / "req"; (req_dir / "_internal" / "nk_sovereign_mcp").mkdir(parents=True)
    for rel in mcp._REQUIRED_LOCK_FILES:
        (req_dir / rel).write_bytes(b"")
    req_map = {k: empty_sha for k in mcp._REQUIRED_LOCK_FILES}
    mcp._verify_lock_files_map(req_map, req_dir, req_dir.resolve(), False)

    tcb_repo, tcb_scripts, untracked_d, full_map, diag_tup = _setup_tcb_lock_dir(tmp_path, mcp, empty_sha)
    mcp._verify_lock_files_map(full_map, tcb_scripts, tcb_scripts.resolve(), True)
    lazy_keys = tuple(mcp._LAZY_EXPORT_MAP)
    got_mcp = (
        "_internal" not in top_mods, not hasattr(mcp, "_TRANSITIVE_LOCK_FILES"), not hasattr(mcp, "_CONDITIONAL_LOCK_FILES"),
        mcp._is_full_hub_ctx(tcb_repo, tcb_scripts), not mcp._is_full_hub_ctx(tmp_path / "min_ws", tmp_path / "min_ws" / "s"), diag_tup,
        set(lazy_keys).issubset(dir(mcp)) and _all_getattr_is(mcp, rt, lazy_keys),
        mcp._check_absent_gov_hmac({"hmac_sha256": "a" * 64}, False), mcp._check_absent_gov_hmac({"files": {"a.py": "0" * 64}}, False), mcp._check_absent_gov_hmac({"files": {"a.py": "0" * 64}, "hmac_required": False}, False),
    )
    assert got_mcp == (True, True, True, True, True, (0, "OK", 1, "DEGRADED_RECOVERY_MODE"), True, False, True, True)
    _assert_tcb_lock_errors(mcp, req_dir, untracked_d, tcb_scripts, req_map, full_map)


@pytest.mark.fast
def test_c080_w2b_a_rpc_framing_read_write_dispatch_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-080][W2B_A] Copre framing Content-Length, errori LSP, read/write RPC, dispatch e loop JSON-RPC."""
    import io
    from _internal.nk_sovereign_mcp import rpc_transport as rt

    for bad in (b"xyz", b"0", b"-1", str(rt._MAX_RPC_BODY_BYTES + 1).encode("ascii")):
        with pytest.raises(rt._RpcFramingError):
            rt._parse_cl_header_val(bad)
    for fn, exc_c in (
        (lambda: rt._next_lsp_header_line(io.BytesIO(b""), True), EOFError),
        (lambda: rt._next_lsp_header_line(io.BytesIO(b"A" * (rt._MAX_RPC_HDR_BYTES + 2)), True), rt._RpcFramingError),
        (lambda: rt._read_lsp_headers(io.BytesIO(b""), b"X-Hdr: 1"), EOFError),
        (lambda: rt._read_lsp_headers(io.BytesIO(b"badheader\r\n"), b"X-Hdr: 1"), rt._RpcFramingError),
        (lambda: rt._read_lsp_headers(io.BytesIO(b"Content-Length: 2\r\n\r\n"), b"Content-Length: 2"), rt._RpcFramingError),
        (lambda: rt._read_lsp_headers(io.BytesIO(b"\r\n"), b"X-Hdr: 1"), rt._RpcFramingError),
        (lambda: rt._read_exact_body(io.BytesIO(b"{"), 5), EOFError),
        (lambda: rt._read_exact_body(io.BytesIO(b'{"a":1,"a":2}'), 13), rt._RpcFramingError),
    ):
        with pytest.raises(exc_c):
            fn()

    in_stream = io.BytesIO(b"\nbad_ndjson\n[1, 2]\n" + b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-01-01"}}\n{"jsonrpc":"2.0","method":"notifications/initialized"}\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n{"jsonrpc":"2.0","id":3,"method":"tools/list"}\n{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"t","arguments":{}}}\n{"jsonrpc":"2.0","id":5,"method":123}\n{"jsonrpc":"2.0","id":6,"method":"unknown"}\n')
    out_stream = io.BytesIO()
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(buffer=in_stream)); monkeypatch.setattr(sys, "stdout", types.SimpleNamespace(buffer=out_stream))
    fake_core = types.SimpleNamespace(TOOL_DEFINITIONS=[{"name": "t"}], dispatch_tool_call=lambda name, _args, _r: {"status": "OK", "tool_name": name})
    fake_ex = types.SimpleNamespace(build_signed_mcp_receipt=lambda *_a, **kw: {"status": "ERROR", "reason": kw["reason"]})
    rt._dispatch_rpc_loop(tmp_path, fake_core, fake_ex)
    lines = _parse_ndjson_lines(out_stream.getvalue())
    err_call = rt._dispatch_rpc_tools_call(9, {"name": "t"}, tmp_path, types.SimpleNamespace(dispatch_tool_call=lambda *_a: _raise_exc(RuntimeError, "boom")), fake_ex)
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(b"x" * (rt._MAX_RPC_BODY_BYTES + 70000) + b'\n{"jsonrpc":"2.0","id":7,"method":"ping"}\n')))
    with pytest.raises(rt._RpcFramingError):
        rt._read_rpc_message()
    drained_next, drained_cl = rt._read_rpc_message()
    eof_drain = rt._drain_oversized_line(io.BytesIO(b"abc"), b"x")
    out_cl = io.BytesIO(); monkeypatch.setattr(sys, "stdout", types.SimpleNamespace(buffer=out_cl)); rt._write_rpc_message({"ok": True}, True)
    got_rpc = (rt._parse_cl_header_val(b"1"), rt._parse_cl_header_val(b" 12 "), rt._parse_cl_header_val(str(rt._MAX_RPC_BODY_BYTES).encode("ascii")), rt._next_lsp_header_line(io.BytesIO(b"X-Test: 1\r\n"), False), rt._read_lsp_headers(io.BytesIO(b"\r\n"), b"Content-Length: 2"), rt._read_exact_body(io.BytesIO(b'{"id": 1}'), 9), [ln.get("id") for ln in lines], lines[0]["error"]["code"], lines[1]["error"]["code"], lines[2]["result"]["protocolVersion"], lines[3]["result"], lines[4]["result"]["tools"][0]["name"], lines[5]["result"]["isError"], lines[6]["error"]["code"], lines[7]["error"]["code"], err_call["result"]["isError"], out_cl.getvalue().startswith(b"Content-Length: "), drained_next["id"], drained_cl, eof_drain)
    assert got_rpc == (1, 12, rt._MAX_RPC_BODY_BYTES, b"X-Test: 1", 2, {"id": 1}, [None, None, 1, 2, 3, 4, 5, 6], -32700, -32600, "2025-01-01", {}, "t", False, -32600, -32601, True, True, 7, False, None)


@pytest.mark.fast
def test_c080_w2b_a_rpc_broker_worker_and_seqlock_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-080][W2B_A] Verifica run_broker_worker_dispatch, _run_with_seqlock_retry e _run_broker_worker."""
    import io
    from _internal.nk_sovereign_mcp import rpc_transport as rt, token_broker as tb

    mcp = load_nk_script_module("nk_sovereign_mcp")
    monkeypatch.setattr(sys, "stdin", io.StringIO("[]"))
    with pytest.raises(ValueError, match="Payload worker"):
        rt.run_broker_worker_dispatch()

    out_buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_buf)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"repo_root": str(tmp_path), "conv_id": "c_w1", "dry_run": True})))
    monkeypatch.setattr(tb.TokenBroker, "evaluate_and_promote", staticmethod(lambda *_a, **_kw: {"status": "OK", "exit_code": 0}))
    assert rt.run_broker_worker_dispatch() == 0
    assert json.loads(out_buf.getvalue().strip())["status"] == "OK"

    seq_states = iter([True, False, True, False])
    monkeypatch.setattr(mcp, "_is_ct_seqlock_writing_stdlib", lambda _r: next(seq_states, False))
    monkeypatch.setattr(mcp.time, "sleep", lambda _s: None)
    fn_calls = {"n": 0}

    def _flaky() -> str:
        fn_calls["n"] += 1
        if fn_calls["n"] == 1:
            raise RuntimeError("transient")
        return "ok"

    assert mcp._run_with_seqlock_retry(tmp_path, _flaky) == "ok"
    assert mcp._run_broker_worker(tmp_path, tmp_path / ".staging" / "scripts") == 1
    monkeypatch.setattr(sys, "stdin", io.StringIO("[]"))
    assert mcp._run_broker_worker(tmp_path, tmp_path / "scripts") == 1


@pytest.mark.fast
def test_c080_w2b_a_mcp_gov_lock_hmac_and_seqlock_stdlib(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-080][W2B_A] Copre _verify_gov_lock_hmac_if_present e _is_ct_seqlock_writing_stdlib su nk_sovereign_mcp."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_common.nvme_storage_guards import repo_path_hash12

    mcp = load_nk_script_module("nk_sovereign_mcp")
    ws = tmp_path / "ws_std_hmac"
    for d in ("scripts", "nk_tracking", "nk_genome"):
        (ws / d).mkdir(parents=True)
    (ws / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    key_p = tmp_path / "std_gov.key"; ol.ensure_governance_lock_hmac_key(key_p)
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(key_p))
    gov_p = ws / "nk_tracking" / "governance_lock.json"
    fmap = {"a.py": ol.compute_lf_sha256(ws / "scripts" / "a.py")}
    ol.write_oracle_lock_manifest(gov_p, ws / "scripts", fmap, sign_hmac=True)
    assert mcp._load_gov_lock_files(ws, require_hmac=True) == fmap

    signed = json.loads(gov_p.read_text(encoding="utf-8"))
    for bad_sig in (123, "xyz", "z" * 64, "0" * 64):
        with pytest.raises(RuntimeError):
            mcp._verify_gov_lock_hmac_if_present({**signed, "hmac_sha256": bad_sig})

    ct_dir = tmp_path / "ct_std"; head_p = ct_dir / repo_path_hash12(ws.resolve()) / "head.json"
    head_p.parent.mkdir(parents=True, exist_ok=True); monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(ct_dir))
    r_miss = mcp._is_ct_seqlock_writing_stdlib(ws)
    head_p.write_text(json.dumps({"seqlock_writing": False, "seqlock_seq": 4}), encoding="utf-8"); r_even = mcp._is_ct_seqlock_writing_stdlib(ws)
    head_p.write_text(json.dumps({"seqlock_writing": False, "seqlock_seq": 3}), encoding="utf-8"); r_odd = mcp._is_ct_seqlock_writing_stdlib(ws)
    head_p.write_text("{corrupt", encoding="utf-8"); r_cor = mcp._is_ct_seqlock_writing_stdlib(ws)
    assert (r_miss, r_even, r_odd, r_cor) == (False, False, True, False)



@pytest.mark.fast
def test_c080_w2b_a_handlers_core_reexports_and_gov_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-080][W2B_A] Copre re-export/zero-cicli handlers_core_helpers, conv_id, header governance_lock e lane_ops."""
    from _internal.nk_sovereign_mcp import handlers_core as hc
    hch = hc

    no_cyc_hc = not _has_direct_import_leaf(hch, ("handlers_core",))
    moved = ("_conv_id", "_lane_id", "_is_valid_conv_id", "_require_valid_conv_id", "_check_single_gov_lock_header", "_verify_gov_lock_header_if_present", "_collect_lane_input", "_check_lane_ops_policy", "_validate_lane_ops_request", "_read_queue_status_safe", "_resolve_clamped_max_promotions", "_build_queue_init_state", "_exec_existing_queue_step", "_dispatch_queue_mutation_step", "_exec_queue_mutation")

    ws = tmp_path / "ws_hch_gov"
    for d in ("scripts", "nk_tracking", "nk_genome"):
        (ws / d).mkdir(parents=True)
    kp = tmp_path / "hch.key"; kp.write_bytes(b"k" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "hch_led.jsonl"))
    lock_p = ws / "nk_tracking" / "governance_lock.json"
    h_miss = hch._verify_gov_lock_header_if_present(ws)
    lock_p.write_text("{bad", encoding="utf-8"); h_cor = str(hch._check_single_gov_lock_header(lock_p)).startswith("governance_lock_corrupt:")
    lock_p.write_text(json.dumps({"files": {}}), encoding="utf-8"); h_sch = hch._check_single_gov_lock_header(lock_p)
    lock_p.write_text(json.dumps({"files": {"a.py": "0" * 64}, "combined_sha256": "1" * 64}), encoding="utf-8"); h_comb = hch._check_single_gov_lock_header(lock_p)
    fmap = {"a.py": "0" * 64}; comb = hashlib.sha256(json.dumps(fmap, sort_keys=True).encode("utf-8")).hexdigest()
    lock_p.write_text(json.dumps({"files": fmap, "combined_sha256": comb, "hmac_required": True}), encoding="utf-8"); h_hmac = str(hch._verify_gov_lock_header_if_present(ws)).startswith("governance_lock_hmac_invalid:")
    monkeypatch.setattr(hch, "is_reparse_entry", lambda p: p == lock_p); h_rep = hch._verify_gov_lock_header_if_present(ws)
    inp = hch._collect_lane_input({"input": {"force": True, "lane_id": "l1"}, "owner_cid": "c1"}, "c2")
    step, den, _obj, eff_lane = hch._validate_lane_ops_request({"action": "claim", "input": {"lane_id": "l1"}}, ws, "c2")
    got_hc = (
        no_cyc_hc, _all_getattr_is(hc, hch, moved),
        hch._is_valid_conv_id("cid_1"), hch._is_valid_conv_id("default_x"), hch._is_valid_conv_id(""),
        hch._require_valid_conv_id("", "t", ws, allow_empty=True), hch._require_valid_conv_id("default_1", "t", ws)["status"],
        h_miss, h_cor, h_sch, h_comb, h_hmac, h_rep, "force" not in inp, inp["owner_cid"], inp["conversation_id"], step, den, eff_lane,
    )
    assert got_hc == (True, True, True, False, False, None, "DENIED", None, True, "governance_lock_invalid_schema", "governance_lock_combined_sha256_mismatch", True, "governance_lock_reparse", True, "c1", "c2", "lane-claim", None, "l1")
    assert (
        hc._sanitize_tensor_step_input(None),
        "approved_reduction" not in (hc._sanitize_tensor_step_input({"a": 1, "approved_reduction": True}) or ""),
        "approved_reduction" not in (hc._sanitize_tensor_step_input('{"a":1,"approved_reduction":true}') or ""),
        hc._sanitize_tensor_step_input("{bad"),
    ) == (None, True, True, "{bad")


def _assert_hc_sanitize_and_trsi_reduce(hc: Any) -> None:
    """Copre _sanitize_tensor_step_input (handlers_core), _can_reduce_in_decide e _is_git_redline."""
    from _internal.win32_2pc_engine import tier_classifier as tc

    assert hc._sanitize_tensor_step_input(None) is None
    assert hc._sanitize_tensor_step_input('{"a": 1}') == '{"a": 1}'
    assert hc._sanitize_tensor_step_input('["approved_reduction"]') == '["approved_reduction"]'
    assert json.loads(hc._sanitize_tensor_step_input({"a": 1, "approved_reduction": True}) or "{}") == {"a": 1}
    assert json.loads(hc._sanitize_tensor_step_input('{"a": 2, "approved_reduction": true}') or "{}") == {"a": 2}
    assert (
        tr_sh._can_reduce_in_decide(False, {"approved_reduction": True}),
        tr_sh._can_reduce_in_decide(True, {"approved_reduction": True}),
        tr_sh._can_reduce_in_decide(False, {"approved_reduction": False}),
    ) == (True, False, False)
    assert (
        tc._is_git_redline(".git"),
        tc._is_git_redline("a/.git/b"),
        tc._is_git_redline("a/.git"),
        tc._is_git_redline("scripts/a.py"),
    ) == (True, True, True, False)


@pytest.mark.fast
def test_c080_w2b_a_handlers_core_queue_dispatch_and_promote_locks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-080][W2B_A][P1-03] Copre queue mutation/status, dispatch_tool_call, grant control e _check_promote_gov_locks."""
    from _internal.nk_common import oracle_lock as ol, session_grant_store as sgs
    from _internal.nk_sovereign_mcp import handlers_core as hc
    hch = hc

    ws = tmp_path / "ws_hch_q"
    for d in ("scripts", "nk_tracking", "nk_genome"):
        (ws / d).mkdir(parents=True)
    kp = tmp_path / "hq.key"; kp.write_bytes(b"q" * 32)
    for ev in ("NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH"):
        monkeypatch.setenv(ev, str(kp))
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "hq_led.jsonl"))
    st_init = hch._build_queue_init_state({}, "cid_q", "lane_q", {"max_promotions": 2})
    sgs.issue_session_grant(ws, "cid_q", "a" * 64, "b" * 64, key_path=kp)

    _orig_vgh = hch._verify_gov_lock_header_if_present
    monkeypatch.setattr(hch, "_verify_gov_lock_header_if_present", lambda _r: "lock_err")
    q_lk = hch._exec_queue_mutation("queue_init", {}, ws, "cid_q", "lane_q")["reason"]
    monkeypatch.setattr(hch, "_verify_gov_lock_header_if_present", lambda _r: None)
    r_unk = hc.dispatch_tool_call("unknown_tool", {"conv_id": "c1"}, ws)
    r_unc = hc.dispatch_tool_call("nk_session_grant_control", {"action": "status", "conv_id": "c1", "repo_root": str(tmp_path)}, ws)
    r_iss = hc.dispatch_tool_call("nk_session_grant_control", {"action": "issue", "conv_id": "c1"}, ws)
    r_bad = hc.dispatch_tool_call("nk_session_grant_control", {"action": "bogus", "conv_id": "c1"}, ws)
    r_noc = hc.dispatch_tool_call("nk_session_grant_control", {"action": "status"}, ws)
    r_st = hc.dispatch_tool_call("nk_session_grant_control", {"action": "status", "conv_id": "c1"}, ws)
    r_rev = hc.dispatch_tool_call("nk_session_grant_control", {"action": "revoke", "conv_id": "c1"}, ws)

    fake_hub = tmp_path / "hub_root"; (fake_hub / "scripts").mkdir(parents=True); (fake_hub / "nk_tracking").mkdir(parents=True)
    bad_comb = hashlib.sha256(b'{"a.py": "' + b"0" * 64 + b'"}').hexdigest()
    (fake_hub / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"files": {"a.py": "0" * 64}, "combined_sha256": bad_comb, "hmac_required": True}), encoding="utf-8")
    monkeypatch.setattr(hc, "_HUB_SCRIPTS_DIR", fake_hub / "scripts")
    locale_app = tmp_path / "NK Proget" / "Locale" / "DemoApp"; locale_app.mkdir(parents=True)
    iso_repo = tmp_path / "isolated_repo"; (iso_repo / "scripts").mkdir(parents=True); (iso_repo / "nk_tracking").mkdir(parents=True)
    (iso_repo / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    iso_k = tmp_path / "iso_gov.key"; ol.ensure_governance_lock_hmac_key(iso_k); monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(iso_k))
    ol.write_oracle_lock_manifest(iso_repo / "nk_tracking" / "governance_lock.json", iso_repo / "scripts", ol.scan_directory_lf_hashes(iso_repo / "scripts"), sign_hmac=True, hmac_key_path=iso_k)

    q_statuses = (
        hch._exec_queue_mutation("queue_init", {"max_promotions": 0}, ws, "cid_q", "lane_q")["status"],
        hch._exec_queue_mutation("queue_init", {}, ws, "cid_q", "lane_q")["status"],
        hch._exec_queue_mutation("queue_pause_compact", {}, ws, "cid_q", "lane_q")["status"],
        hch._exec_queue_mutation("queue_resume_compact", {}, ws, "cid_q", "lane_q")["status"],
        hch._read_queue_status_safe(ws, "cid_q")["status"],
    )
    monkeypatch.setattr(hch, "_verify_gov_lock_header_if_present", _orig_vgh)
    got_q = (
        st_init["pending_lanes"], st_init["max_promotions"], q_lk,
        *q_statuses,
        r_unk["status"], r_unc["status"], r_iss["reason"], r_bad["status"], r_noc["reason"], r_st["status"], r_rev["status"],
        hc._check_promote_gov_locks(locale_app), hc._check_promote_gov_locks(iso_repo),
        tuple(map(lambda pair: hc._handle_verify_nvme({"action": pair[0], "timeout_sec": pair[1]}, ws, "c1")["reason"], [("ast_guard", float("nan")), ("ast_guard", -1), ("ast_guard", True), ("ast_guard", "bad"), ("batch_verify", float("nan")), ("batch_verify", float("inf")), ("batch_verify", 0), ("batch_verify", -1), ("batch_verify", True), ("batch_verify", False), ("batch_verify", "bad")])),
        hc._handle_verify_nvme({"action": "batch_verify", "timeout": 0}, ws, "c1")["reason"],
        hc._handle_verify_nvme({"action": "unknown_x", "timeout_sec": 0}, ws, "c1")["reason"],
        hc._parse_positive_timeout({}),
    )
    assert got_q == (["lane_q"], 2, "lock_err", "ERROR", "OK", "OK", "OK", "RUNNING", "DENIED", "DENIED", "grant_issue_forbidden_in_mcp", "DENIED", "missing_or_invalid_conv_id", "OK", "ERROR", "governance_lock_hmac_invalid:missing_hmac", None, ("invalid_timeout",) * 11, "invalid_timeout", "unsupported_verify_action:unknown_x", 240.0)
    _assert_hc_sanitize_and_trsi_reduce(hc)


def _assert_bp_reparse_fail_closed(bp: Any, tmp_path: Path) -> None:
    """Copre guardie reparse point fail-closed di _verify_baseline_and_gov_lock su broker_proofs."""
    with pytest.MonkeyPatch.context() as mp_bp:
        mp_bp.setattr(bp, "is_reparse_entry", lambda p: p == (tmp_path / "scripts"))
        r_gov = bp._verify_baseline_and_gov_lock(tmp_path, tmp_path / ".staging")
        mp_bp.setattr(bp, "is_reparse_entry", lambda p: p == (tmp_path / "nk_tracking" / "quality_baseline.json"))
        r_qb = bp._verify_baseline_and_gov_lock(tmp_path, tmp_path / ".staging")
    assert (r_gov, r_qb) == ("reparse point vietato su governance_lock.json", "reparse point vietato su quality_baseline.json")


def _check_broker_proofs_exports_and_cycles(mcp_pkg: Any, he: Any, bp: Any) -> Tuple[bool, bool, bool]:
    """Verifica export broker_proofs/handlers_exec/token_broker e assenza cicli import."""
    mcp_syms = ("_CODE_FILE_SUFFIXES", "_has_code_files", "_check_rsi_conflict_and_penalty", "_check_cert_tier_value", "_check_rsi_certification_fields", "_check_rsi_scores", "_verify_lane_ownership_if_needed", "_verify_baseline_and_gov_lock")
    he_syms = ("_has_ancestor_reparse", "_is_confined_report_path", "_load_report_obj", "_is_zero_finite_number", "_mapping_has_dry_run", "_has_nested_dry_run_flag", "_has_bad_holdout_extra_counts", "_is_dast_holdout_bad", "_has_dast_holdout_or_evaluator", "_validate_dast_subreport_block", "_check_dast_runtime_flags", "_validate_dast_subreports", "_validate_dast_claims")
    tb_syms = ("_collect_staged_rel_paths", "_norm_rel_scope_str", "_scope_covers_all_paths")
    bph_tree = ast.parse(Path(he.__file__).read_text(encoding="utf-8-sig"))
    bph_bad_imp = any(isinstance(n, ast.ImportFrom) and n.module and n.module.split(".")[-1] in ("broker_proofs", "token_broker") for n in ast.walk(bph_tree))
    has_syms = all(hasattr(mcp_pkg, s) for s in mcp_syms) and all(hasattr(he, s) for s in he_syms) and all(hasattr(bp, s) for s in tb_syms)
    return has_syms, hasattr(mcp_pkg, "tempfile"), not bph_bad_imp


@pytest.mark.fast
def test_c080_w2b_b_broker_proofs_helpers_staging_scope_dast_rsi(tmp_path: Path) -> None:
    """[C-080][W2B_B] Copre re-export bp/bph, 0 cicli bph, staging/scope e rami DAST/RSI in broker_proofs(_helpers)."""
    from _internal import nk_sovereign_mcp as mcp_pkg
    from _internal.nk_sovereign_mcp import handlers_exec as he, token_broker as bp

    exp_ok, has_tf, no_cyc = _check_broker_proofs_exports_and_cycles(mcp_pkg, he, bp)

    stg = tmp_path / "stg"
    (stg / "lanes" / "sub").mkdir(parents=True); (stg / "__pycache__").mkdir(parents=True); (stg / "__pycache__" / "a.pyc").write_bytes(b"1")
    (stg / "lanes" / "sub" / "x.py").write_text("X = 1\n", encoding="utf-8"); (stg / ".gitkeep").write_text("", encoding="utf-8"); (stg / "skip.tmp").write_text("t", encoding="utf-8")
    (stg / "scripts").mkdir(parents=True); (stg / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8"); (stg / ".deleted_files.json").write_text(json.dumps(["docs/old.md"]), encoding="utf-8")

    base_d, base_r = _valid_dast_w2b(), _valid_rsi_w2b()
    no_ho = {"status": "PASS", "passed": True, "dry_run": False, "f_holdout": 0, "profile": "evaluator"}
    got_bp = (
        exp_ok, has_tf, no_cyc,
        bp._collect_staged_rel_paths(stg, True), sorted(bp._collect_staged_rel_paths(stg, False)),
        bp._norm_rel_scope_str("./scripts//a.py"), bp._norm_rel_scope_str(".."), bp._norm_rel_scope_str("../bad"), bp._norm_rel_scope_str("/abs"),
        bp._scope_covers_all_paths(["scripts/"], ["scripts/a.py"]), "fuori scope_prefixes" in str(bp._scope_covers_all_paths(["docs/"], ["scripts/a.py"])),
        he._validate_dast_claims(base_d), "violations != 0" in str(he._validate_dast_claims({**base_d, "ast_guard": {"executed": True, "passed": True, "violations": 2}})),
        "timed_out" in str(he._validate_dast_claims({**base_d, "timed_out": True})), "dast_passed" in str(he._validate_dast_claims({**base_d, "dast_passed": False})),
        he._is_dast_holdout_bad({**base_d, "holdout_failed": 1}), he._is_dast_holdout_bad({**base_d, "holdout_verification": {"executed": True, "passed": True, "errors": ["e"]}}),
        he._has_nested_dry_run_flag([{"nested": {"mode": "dry_run"}}]), mcp_pkg._has_code_files(["scripts/a.py"]), mcp_pkg._has_code_files(["docs/a.md"]),
        mcp_pkg._check_rsi_certification_fields(base_r, True), mcp_pkg._check_rsi_certification_fields({**base_r, "certification_tier": "STATIC_PASS"}, False),
        "STATIC_PASS vietato" in str(mcp_pkg._check_rsi_certification_fields({**base_r, "certification_tier": "STATIC_PASS"}, True)),
        "q_v2" in str(mcp_pkg._check_rsi_scores({**base_r, "q_v2": 99.5})), mcp_pkg._check_rsi_scores(base_r),
        he._has_dast_holdout_or_evaluator({"profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}}),
        he._has_dast_holdout_or_evaluator(no_ho), he._is_dast_holdout_bad(no_ho), "profile=='evaluator' e holdout_verification" in str(he._validate_dast_claims(no_ho)),
        mcp_pkg._verify_lane_ownership_if_needed(tmp_path, "l_unreg", "c1"), mcp_pkg._verify_baseline_and_gov_lock(tmp_path, tmp_path / ".staging"),
    )
    assert got_bp == (True, True, True, ["scripts/a.py", "docs/old.md"], ["docs/old.md", "lanes/sub/x.py", "scripts/a.py"], ("scripts/a.py", True), ("", False), ("", False), ("", False), None, True, None, True, True, True, True, True, True, True, False, None, None, True, True, None, True, False, True, True, "lane_access_denied:lane_not_registered", None)
    _assert_bp_reparse_fail_closed(mcp_pkg, tmp_path)


@pytest.mark.fast
def test_c080_w2b_b_broker_proofs_reparse_load_and_edges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _broker_fast_ctx: Callable[[str], Dict[str, Any]],
) -> None:
    """[C-080][W2B_B] Copre _has_ancestor_reparse, _is_confined_report_path, _load_report_obj e rami edge DAST/RSI."""
    from _internal.nk_common import command_ledger as rs
    from _internal.nk_sovereign_mcp import handlers_exec as bph, token_broker as bp

    root = tmp_path / "repo_root"; root.mkdir()
    rep_ok = root / "rep.json"; rep_ok.write_text('{"passed": true}', encoding="utf-8")
    rep_bad = root / "bad.json"; rep_bad.write_text("{bad", encoding="utf-8")
    rep_list = root / "list.json"; rep_list.write_text("[1, 2]", encoding="utf-8")
    outside = tmp_path / "outside.json"; outside.write_text('{"x": 1}', encoding="utf-8")
    monkeypatch.setattr(bph.tempfile, "gettempdir", lambda: str(tmp_path / "iso_tmp"))
    with monkeypatch.context() as mp_rep:
        mp_rep.setattr(bph, "is_reparse_entry", lambda p: p == root)
        rep_true, rep_load_err = bph._has_ancestor_reparse(rep_ok), "assente o reparse" in str(bph._load_report_obj(rep_ok, "dast", root=root)[1])

    ctx = _broker_fast_ctx("lane_w2b_edges")
    repo, sha, rep_k = ctx["repo"], ctx["stg_sha"], ctx["keys"]["rep"]
    bad_dast = rs.sign_report_payload("dast", {**_valid_dast_w2b(), "f_holdout": 1}, repo, sha, key_path=rep_k)
    dry_rsi = rs.sign_report_payload("rsi", {**_valid_rsi_w2b(), "dry_run": True}, repo, sha, key_path=rep_k)
    ok_unm = rs.sign_report_payload("rsi", {**_valid_rsi_w2b(), "unmeasured_reasons": []}, repo, sha, key_path=rep_k)
    bad_unm = rs.sign_report_payload("rsi", {**_valid_rsi_w2b(), "unmeasured_reasons": ["g2"]}, repo, sha, key_path=rep_k)
    with monkeypatch.context() as mp_lr:
        mp_lr.setattr(bph, "_load_report_obj", lambda *_a, **_k: ({}, "forced_err"))
        err_forced = bph._verify_dast_proof(repo, sha, {}, rep_k)
        mp_lr.setattr(bph, "_load_report_obj", lambda *_a, **_k: (None, None))
        err_none = bph._verify_dast_proof(repo, sha, {}, rep_k)
    got_re = (
        bph._is_confined_report_path(rep_ok, root), bph._is_confined_report_path(outside, root), bph._has_ancestor_reparse(rep_ok),
        rep_true, rep_load_err, bph._load_report_obj(rep_ok, "dast", root=root),
        "JSON non valido" in str(bph._load_report_obj(rep_bad, "dast", root=root)[1]), "non e dict JSON" in str(bph._load_report_obj(rep_list, "dast", root=root)[1]),
        "fuori perimetro" in str(bph._load_report_obj(outside, "dast", root=root)[1]), "tipo non supportato" in str(bph._load_report_obj(123, "dast", root=root)[1]),  # type: ignore[arg-type]
        bph._verify_dast_proof(repo, sha, None, rep_k), bph._verify_dast_proof(repo, sha, bad_dast, rep_k),
        bp._verify_rsi_proof(repo, sha, None, rep_k), bp._verify_rsi_proof(repo, sha, dry_rsi, rep_k),
        bp._verify_rsi_proof(repo, sha, ok_unm, rep_k, has_code_files=True), "unmeasured_reasons" in str(bp._verify_rsi_proof(repo, sha, bad_unm, rep_k, has_code_files=True)),
        err_forced, err_none,
    )
    assert got_re == (True, False, False, True, True, ({"passed": True}, None), True, True, True, True, (None, "dast report mancante"), (None, "dast f_holdout != 0"), "rsi report mancante", "rsi report dry-run o non passed", None, True, (None, "forced_err"), (None, "dast report mancante"))


def _assert_tier_c_proof_branches(tb: Any, repo: Path, keys: Dict[str, Any], ctx: Dict[str, Any]) -> None:
    tier_res = {"effective_tier": "TIER_C"}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tb, "_check_tier_b_grant_and_scope", lambda *_a, **_k: (None, {"grant_id": "g1", "l0_brief_id": "IB-1", "scope_prefixes": ["tests/"]}, None))
        mp.setattr(tb, "_verify_slot_proof", lambda *_a, **_k: None)
        mp.setattr(tb, "_verify_dast_proof", lambda *_a, **_k: ({"passed": True}, None))
        mp.setattr(tb, "_verify_rsi_proof", lambda *_a, **_k: None)
        mp.setattr(tb, "_verify_baseline_and_gov_lock", lambda *_a, **_k: None)
        mp.setattr(tb, "_verify_tier_c_pre_locks_and_hooks", lambda *_a, **_k: None)
        mp.setattr(tb, "_verify_unoverlaid_verifier_integrity", lambda *_a, **_k: "unoverlaid_err")
        stg_dir = repo / ".staging" / "lanes" / ctx["lane"]
        ok_r, ok_ctx = tb._evaluate_tier_c_proofs(repo, "cid_brk_1", "lane_x", stg_dir, ctx["stg_sha"], ["tests/test_demo.py"], tier_res, ctx["dast"], ctx["rsi"], keys["grant"], keys["rep"], dry_run=False)
        den_r, _ = tb._evaluate_tier_c_proofs(repo, "cid_brk_1", "lane_x", stg_dir, ctx["stg_sha"], ["tests/test_demo.py"], tier_res, ctx["dast"], ctx["rsi"], keys["grant"], keys["rep"], dry_run=True)
    assert (ok_r, ok_ctx["eff_tier"], den_r["status"], den_r["lane_id"], den_r["reason"]) == (None, "TIER_C", "DENIED", "lane_x", "unoverlaid_err")


@pytest.mark.fast
def test_c080_w2b_b_token_broker_helpers_all_and_delegation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _broker_fast_ctx: Callable[[str], Dict[str, Any]],
) -> None:
    """[C-080][W2B_B] Copre re-export tb/tbh/bp, 0 cicli tbh, env/cmd/payload/finalize, delega proof e scope/brief."""
    from _internal.nk_sovereign_mcp import token_broker as tb
    bp = tb
    tbh = tb

    tb_syms = ("_CLEAN_ENV_KEEP_EXACT", "_WIN32_NO_WINDOW", "_should_keep_broker_env", "_build_clean_subprocess_env", "_build_broker_engine_cmd", "_parse_broker_stdout", "_signed_receipt", "_check_grant_scope_and_brief", "_check_tier_b_grant_and_scope", "_blocked_tier_receipt", "_capture_t0_head_seq", "_read_head_seq_if_present", "_maybe_consume_tier_b_quota", "_check_grant_tier_and_quota", "_validate_grant_and_l0_reason", "_verify_tier_b_pre_promote", "_verify_staging_toctou_locked", "_verify_head_cas_locked", "_is_valid_nonneg_int_seq", "_build_stdin_promo_payload", "_run_locked_promo_checks", "_resolve_finalize_outcome", "_finalize_broker_receipt", "_resolve_exec_head_seq")
    tb_bp_syms = ("_collect_staged_rel_paths", "_norm_rel_scope_str", "_scope_covers_all_paths", "_load_report_obj", "_is_dast_holdout_bad", "_has_dast_holdout_or_evaluator", "_validate_dast_claims", "_has_code_files", "_check_rsi_conflict_and_penalty", "_check_rsi_certification_fields", "_check_rsi_scores")
    tbh_bad_imp = _has_direct_import_leaf(tbh, ("token_broker",))

    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_TEST", "1"); monkeypatch.setenv("UNRELATED_SECRET", "drop_me")
    env = tbh._build_clean_subprocess_env(tmp_path / "scripts", tmp_path)
    cmd = tbh._build_broker_engine_cmd(tmp_path / "eng.py", tmp_path, "l1", "M1", True, True, True)
    gov_k = tmp_path / "gov_p.key"; gov_auth.ensure_governance_hmac_key(gov_k)
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "nonces_p.json"))
    payload = tbh._build_stdin_promo_payload("reason", "cid_1", "a" * 64, 30, {"ok": True}, 2, gov_k, tier="TIER_C")
    with pytest.raises(ValueError, match="expected_head_seq"):
        tbh._build_stdin_promo_payload("reason", "cid_1", "a" * 64, 30, None, -1, gov_k)

    ctx = _broker_fast_ctx("lane_w2b_del")
    repo, keys = ctx["repo"], ctx["keys"]
    grant_ok = {"l0_brief_id": "IB-20261201-ABC001", "scope_prefixes": ["tests/"]}
    got_tbh = (
        _all_getattr_is(tb, tbh, tb_syms), _all_getattr_is(tb, bp, tb_bp_syms), not tbh_bad_imp,
        env["PYTHONPATH"], env["NK_AUTONOMOUS_QUEUE_TEST"], "UNRELATED_SECRET" not in env,
        cmd[-7:], tbh._parse_broker_stdout("[1, 2]"), tbh._parse_broker_stdout('{"ok": true}'),
        tbh._is_valid_nonneg_int_seq(0), tbh._is_valid_nonneg_int_seq(True), tbh._is_valid_nonneg_int_seq(-1),
        payload["tier"], payload["expected_head_seq"],
        tbh._resolve_finalize_outcome("TIER_C", 1, "boom", False, True), tbh._resolve_finalize_outcome("TIER_B", 0, "", True, False), tbh._resolve_finalize_outcome("TIER_A", 3, "err_msg", False, False),
        tbh._check_grant_scope_and_brief(repo, "cid_brk_1", grant_ok, ["tests/test_demo.py"], keys["grant"]),
        "fuori scope_prefixes" in str(tbh._check_grant_scope_and_brief(repo, "cid_brk_1", grant_ok, ["scripts/x.py"], keys["grant"])),
        "l0_brief_id_missing" in str(tbh._check_grant_scope_and_brief(repo, "cid_brk_1", {"scope_prefixes": ["tests/"]}, ["tests/a.py"], keys["grant"])),
        bp._verify_dast_proof(repo, ctx["stg_sha"], ctx["dast"], keys["rep"])[1], "hmac non valido" in str(bp._verify_dast_proof(repo, ctx["stg_sha"], {**ctx["dast"], "passed": False}, keys["rep"])[1]),
        bp._verify_rsi_proof(repo, ctx["stg_sha"], ctx["rsi"], keys["rep"], has_code_files=True), "hmac non valido" in str(bp._verify_rsi_proof(repo, ctx["stg_sha"], {**ctx["rsi"], "passed": False}, keys["rep"])),
        tb._norm_conv_id(""), tb._norm_conv_id("", default="mcp_tier_a"),
    )
    assert got_tbh == (True, True, True, str(tmp_path / "scripts"), "1", True, ["--lane-id", "l1", "--milestone", "M1", "--git-sync", "--verify-baseline", "--keep-staging"], {}, {"ok": True}, True, False, False, "TIER_C", 2, (True, 1, "ERROR", "tier_quota_consume_failed"), (False, 0, "OK", "ok"), (False, 3, "ERROR", "err_msg"), None, True, True, None, True, None, True, "mcp_anonymous", "mcp_tier_a")
    _assert_tier_c_proof_branches(tb, repo, keys, ctx)


@pytest.mark.fast
def test_c080_w2b_c_promoter_swap_coswap_seqlock_and_canary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-080][W2B_C] Copre re-export prom/psh, _apply_lock_co_swaps, _apply_fs_writes_under_seqlock e canary post-swap."""
    from _internal.nk_common import commit_train_store as cts
    from _internal.win32_2pc_engine import promoter as w2_psh

    prom_syms = ("_apply_lock_co_swaps", "_apply_fs_writes_and_deletes", "_reset_seqlock_if_incomplete", "_apply_fs_writes_under_seqlock", "_finalize_committed_batch", "_run_rollback_and_reset_seqlock", "_run_post_swap_canary_or_rollback", "_make_batch_rollback_cb")
    prom_reexp = _all_getattr_is(w2_prom, w2_psh, prom_syms)
    psh_no_cyc = not _has_direct_import_leaf(w2_psh, ("promoter",))
    prom_attr_ok = w2_psh._prom_attr("_apply_lock_co_swaps", None) is w2_psh._apply_lock_co_swaps

    repo = tmp_path / "repo_coswap"; (repo / "tests").mkdir(parents=True); (repo / "nk_tracking").mkdir(parents=True)
    ol_p = repo / "nk_tracking" / "oracle_lock.json"; engine = w2_eng.TwoPhaseCommitEngine(); rb_calls: list[str] = []
    entry = ("oracle_lock.json", "nk_tracking/oracle_lock.json", ol_p, b"{}", "0" * 64)
    w2_psh._apply_lock_co_swaps(engine, repo, [], lambda: rb_calls.append("empty"))
    monkeypatch.setattr(engine, "atomic_write", lambda *_a, **_k: types.SimpleNamespace(verdict="COMMIT", reason="ok", committed_path="x", transaction_id="t1", execution_time_ms=1.0))
    w2_psh._apply_lock_co_swaps(engine, repo, [entry], lambda: rb_calls.append("ok"))
    monkeypatch.setattr(engine, "atomic_write", lambda *_a, **_k: types.SimpleNamespace(verdict="ROLLBACK", reason="bad", committed_path="", transaction_id="t2", execution_time_ms=1.0))
    with pytest.raises(TwoPhaseCommitError, match="Co-swap lock fallito"):
        w2_psh._apply_lock_co_swaps(engine, repo, [entry], lambda: rb_calls.append("rb_v"))
    monkeypatch.setattr(engine, "atomic_write", lambda *_a, **_k: _raise_exc(OSError, "io_boom"))
    with pytest.raises(TwoPhaseCommitError, match="Lock co-swap aborted"):
        w2_psh._apply_lock_co_swaps(engine, repo, [entry], lambda: rb_calls.append("rb_e"))

    ct_k = tmp_path / "ct.key"; cts.ensure_commit_train_hmac_key(ct_k)
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "ct_dir")); monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(ct_k))
    sl_f = w2_psh._apply_fs_writes_under_seqlock(engine, repo, repo, [], [], lambda: None, use_seqlock=False, key_path=ct_k)
    sl_t = w2_psh._apply_fs_writes_under_seqlock(engine, repo, repo, [], [], lambda: None, use_seqlock=True, key_path=ct_k)
    wr_on = cts.read_commit_train_head(repo, verify_hmac=True, key_path=ct_k)["seqlock_writing"]
    monkeypatch.setattr(w2_psh, "_apply_fs_writes_and_deletes", lambda *_a, **_k: _raise_exc(RuntimeError, "fs_boom"))
    with pytest.raises(RuntimeError, match="fs_boom"):
        w2_psh._apply_fs_writes_under_seqlock(engine, repo, repo, [], [], lambda: None, use_seqlock=True, key_path=ct_k)
    wr_off = cts.read_commit_train_head(repo, verify_hmac=True, key_path=ct_k)["seqlock_writing"]
    w2_psh._run_post_swap_canary_or_rollback(repo, attested_tier_c=False, rollback_cb=lambda: None, commit_train_key_path=ct_k)
    monkeypatch.setattr(w2_prom, "run_post_swap_live_canary", lambda *_a, **_k: None)
    w2_psh._run_post_swap_canary_or_rollback(repo, attested_tier_c=True, rollback_cb=lambda: None, commit_train_key_path=ct_k)
    rb_seen: list[str] = []
    monkeypatch.setattr(w2_prom, "run_post_swap_live_canary", lambda *_a, **_k: _raise_exc(ValueError, "canary_err"))
    with pytest.raises(TwoPhaseCommitError, match="POST_SWAP_CANARY_AUTO_ROLLBACK"):
        w2_psh._run_post_swap_canary_or_rollback(repo, attested_tier_c=True, rollback_cb=lambda: rb_seen.append("rb"), commit_train_key_path=ct_k)
    assert (prom_reexp, psh_no_cyc, w2_psh._prom_attr("_nonexistent_attr_xyz", "fb"), prom_attr_ok, rb_calls, sl_f, sl_t, wr_on, wr_off, rb_seen) == (True, True, "fb", True, ["rb_v", "rb_e"], ([], []), ([], []), True, False, ["rb"])


@pytest.mark.fast
def test_c080_w2b_c_promoter_swap_fs_writes_and_finalize(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-080][W2B_C] Copre _apply_fs_writes_and_deletes, _finalize_committed_batch e _make_batch_rollback_cb."""
    from _internal.win32_2pc_engine import promoter as w2_psh

    repo = tmp_path / "repo_fsw"
    stg_f, prod_f, del_f = repo / ".staging" / "docs" / "a.txt", repo / "docs" / "a.txt", repo / "old" / "gone.txt"
    for p, content in ((stg_f, b"hello"), (del_f, b"bye")):
        p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(content)
    prod_f.parent.mkdir(parents=True, exist_ok=True); (repo / "old_dir").mkdir(parents=True)
    engine, rb_calls = w2_eng.TwoPhaseCommitEngine(), []
    item = (stg_f, Path("docs/a.txt"), prod_f, b"hello", "a" * 64)

    monkeypatch.setattr(engine, "atomic_write", lambda p, b: (p.write_bytes(b), types.SimpleNamespace(verdict="COMMIT", reason="ok", committed_path=str(p), transaction_id="tx1", execution_time_ms=0.5))[1])
    committed, deleted = w2_psh._apply_fs_writes_and_deletes(engine, repo, repo, [item], [("old/gone.txt", del_f), ("old/missing.txt", repo / "old" / "missing.txt"), ("old_dir", repo / "old_dir")], lambda: rb_calls.append("rb_ok"))
    monkeypatch.setattr(engine, "atomic_write", lambda *_a, **_k: _raise_exc(RuntimeError, "wr_exc"))
    with pytest.raises(TwoPhaseCommitError, match="Promotion aborted"):
        w2_psh._apply_fs_writes_and_deletes(engine, repo, repo, [item], [], lambda: rb_calls.append("rb_exc"))
    monkeypatch.setattr(engine, "atomic_write", lambda *_a, **_k: types.SimpleNamespace(verdict="ROLLBACK", reason="fail", committed_path="", transaction_id="txf", execution_time_ms=0.1))
    with pytest.raises(TwoPhaseCommitError, match="Promotion aborted"):
        w2_psh._apply_fs_writes_and_deletes(engine, repo, repo, [item], [], lambda: rb_calls.append("rb_fail"))
    monkeypatch.setattr(w2_psh, "_unlink_with_retry", lambda *_a, **_k: _raise_exc(OSError, "del_err"))
    del_f.parent.mkdir(parents=True, exist_ok=True); del_f.write_bytes(b"bye2")
    with pytest.raises(TwoPhaseCommitError, match="Deletion aborted"):
        w2_psh._apply_fs_writes_and_deletes(engine, repo, repo, [], [("old/gone.txt", del_f)], lambda: rb_calls.append("rb_del"))

    reset_calls, events = [], []
    monkeypatch.setattr(w2_prom, "_safe_reset_seqlock", lambda _r, _k, *, use_clear: reset_calls.append(use_clear))
    monkeypatch.setattr(w2_prom, "_mark_batch_committed_fs", lambda *_a, **_k: None)
    monkeypatch.setattr(w2_prom, "_invoke_targeted_purge", lambda *_a, **_k: None)
    monkeypatch.setattr(w2_prom, "_run_post_commit_consolidation", lambda *_a, **_k: {"ok": True})
    fin = w2_psh._finalize_committed_batch(repo, eff_multi=False, jf=None, post_consolidate=True, committed=[], deleted=[], stg_sha="0" * 64, pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=False, bl_upd=None, exp_bl_sha=None, cleanup_staging=False, staging_dir=repo / ".staging", staging_files=[], bid="b1", norm_lane=None, milestone="M1", ct_key=None)
    monkeypatch.setattr(w2_prom, "_mark_batch_committed_fs", lambda *_a, **_k: _raise_exc(RuntimeError, "fs_err"))
    for post_c in (False, True):
        with pytest.raises(RuntimeError, match="fs_err"):
            w2_psh._finalize_committed_batch(repo, eff_multi=False, jf=None, post_consolidate=post_c, committed=[], deleted=[], stg_sha="0" * 64, pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=False, bl_upd=None, exp_bl_sha=None, cleanup_staging=False, staging_dir=repo / ".staging", staging_files=[], bid="b1", norm_lane=None, milestone="M1", ct_key=None)
    w2_psh._make_batch_rollback_cb(None, True, None, None, None)()
    monkeypatch.setattr(w2_psh.BatchJournalV2, "rollback_from_manifest", lambda *_a: events.append("rb"))
    monkeypatch.setattr(w2_psh.MultiBatchJournalV3, "cleanup_batch", lambda *_a: events.append("v3"))
    monkeypatch.setattr(w2_psh.BatchJournalV2, "cleanup_journal", lambda *_a: events.append("v2"))
    w2_psh._make_batch_rollback_cb({"batch_id": "b1"}, True, repo / "jf.json", None, repo / "bd")()
    w2_psh._make_batch_rollback_cb({"batch_id": "b2"}, False, None, repo / "jr", repo / "bd")()
    assert (len(committed), committed[0]["relative_path"], deleted, del_f.exists(), rb_calls, fin, reset_calls, events) == (1, str(Path("docs/a.txt")), ["old/gone.txt"], True, ["rb_exc", "rb_fail", "rb_del"], {"ok": True}, [True], ["rb", "v3", "rb", "v2"])
    assert w2_psh._resolve_promote_context(tmp_path, "custom_stg", None)[4] is False
    with pytest.raises(ValueError, match="Conflitto"):
        w2_psh._resolve_promote_context(tmp_path, "custom_stg", "l1")



@pytest.mark.fast
def test_c080_w2b_c_lock_refreeze_helpers_mapping_and_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-080][W2B_C] Copre re-export lr/lrh, 0 cicli lrh, mapping 3-lock, payload refreeze e guardie reparse."""
    from _internal.win32_2pc_engine import lock_refreeze as w2_lrh

    lr_syms = ("_IGNORED_PARTS_LOW", "_IGNORED_SUFFIXES", "_IGNORED_NAMES_LOW", "_GENOME_EXCLUDED_LOW", "_normalize_rel", "_has_unsafe_rel_parts", "_is_ignored_rel", "_assert_no_reparse_rel_chain", "_map_genome_oracle_key", "_map_sibling_oracle_key", "_map_oracle_lock_key", "_map_rel_to_lock_keys", "_lock_target_dir", "_collect_impacted_existing_locks", "_collect_filtered_impacted_locks", "_apply_committed_rel_to_map", "_apply_staged_bytes_to_map", "_assert_no_forbidden_sibling_keys", "_read_existing_lock_files_map", "_build_single_refrozen_lock_entry")
    lrh_no_cyc = not _has_direct_import_leaf(w2_lrh, ("lock_refreeze",))

    repo_map = tmp_path / "repo_lr_map"
    for d in ("scripts", "tests", "nk_genome/modules", "nk_genome/configs/tensor_rsi", "nk_tracking/benchmark_suite"):
        (repo_map / d).mkdir(parents=True)
    with pytest.raises(TwoPhaseCommitError, match="Lock non supportato"):
        w2_lrh._lock_target_dir(repo_map, "unknown.json")

    repo_pay, ol_p, gov_p = _setup_refreeze_pay_repo(tmp_path, monkeypatch)
    fmap: Dict[str, str] = {}
    w2_lrh._apply_committed_rel_to_map(repo_pay.resolve(), "oracle_lock.json", "tests/test_m.py", fmap)
    w2_lrh._apply_committed_rel_to_map(repo_pay.resolve(), "oracle_lock.json", "tests/gone.py", fmap)
    name, rel_lk, path_lk, raw_b, sha_lk = w2_lrh._build_single_refrozen_lock_entry(repo_pay.resolve(), "governance_lock.json", gov_p, [("scripts/n.py", b"Y = 2\r\n")], ["scripts/m.py"])
    parsed = json.loads(raw_b.decode("utf-8"))
    dup_p = repo_pay / "nk_tracking" / "dup.json"; dup_p.write_text('{"files": {"a": "1", "a": "2"}}', encoding="utf-8")
    ext_only = tmp_path / "ext_only"; (ext_only / "tests").mkdir(parents=True)
    for fn, rx in (
        (lambda: w2_lrh._build_single_refrozen_lock_entry(repo_pay.resolve(), "oracle_lock.json", ol_p, [], ["tests/test_m.py"]), "empty_files_map"),
        (lambda: w2_lrh._read_existing_lock_files_map(dup_p), None),
        (lambda: w2_lrh._assert_no_forbidden_sibling_keys(ext_only.resolve(), "oracle_lock.json", {"../scripts/x.py": "0" * 64}), "FORBIDDEN_SIBLING_KEY"),
    ):
        with pytest.raises(TwoPhaseCommitError, match=rx):
            fn()
    rep_dir = tmp_path / "rep_lr_link"; _create_dir_junction(rep_dir, repo_pay / "tests")
    try:
        with pytest.raises(TwoPhaseCommitError, match="REPARSE_BLOCKED"):
            w2_lrh._assert_no_reparse_rel_chain(tmp_path.resolve(), "rep_lr_link/x.py")
    finally:
        _remove_dir_junction(rep_dir)

    got_lr = (
        _all_getattr_is(w2_lr, w2_lrh, lr_syms), lrh_no_cyc,
        w2_lrh._normalize_rel("././scripts\\m.py"), w2_lrh._has_unsafe_rel_parts("../a.py"), w2_lrh._has_unsafe_rel_parts("C:a.py"), w2_lrh._has_unsafe_rel_parts("scripts/m.py"),
        w2_lrh._is_ignored_rel("scripts/__pycache__/x.pyc"), w2_lrh._is_ignored_rel("scripts/x.tmp"), w2_lrh._is_ignored_rel("nk_tracking/oracle_lock.json"), w2_lrh._is_ignored_rel("scripts/m.py"),
        w2_lrh._map_genome_oracle_key("nk_genome/configs/saturation_thresholds.json"), w2_lrh._map_genome_oracle_key("nk_genome/shards/s.md"), w2_lrh._map_genome_oracle_key("nk_genome/other/s.md"), w2_lrh._map_genome_oracle_key("nk_genome/modules/DOM-01.md"),
        w2_lrh._map_rel_to_lock_keys(repo_map, "pytest.ini"), w2_lrh._map_rel_to_lock_keys(repo_map, "scripts/m.py"), w2_lrh._map_rel_to_lock_keys(repo_map, "nk_genome/configs/tensor_rsi/cfg.json"), w2_lrh._map_rel_to_lock_keys(repo_map, "../bad.py"),
        w2_lrh._map_sibling_oracle_key(repo_map, "nk_tracking/benchmark_suite/b.json"), w2_lrh._map_sibling_oracle_key(repo_map, ".github/README.md"), w2_lrh._map_sibling_oracle_key(repo_map, ".github/"),
        sorted(w2_lrh._collect_filtered_impacted_locks(repo_pay.resolve(), ["scripts/m.py"], ["governance_lock.json"]).keys()), "test_m.py" in fmap, "gone.py" not in fmap,
        name, rel_lk, path_lk, len(sha_lk), "n.py" in parsed["files"], "m.py" not in parsed["files"], "hmac_sha256" in parsed,
    )
    assert got_lr == (True, True, "scripts/m.py", True, True, False, True, True, True, False, "../nk_genome/configs/saturation_thresholds.json", None, None, "../nk_genome/modules/DOM-01.md", {"oracle_lock.json": "../pytest.ini"}, {"oracle_lock.json": "../scripts/m.py", "governance_lock.json": "m.py"}, {"oracle_lock.json": "../nk_genome/configs/tensor_rsi/cfg.json"}, {}, "../nk_tracking/benchmark_suite/b.json", "../.github/README.md", None, ["oracle_lock.json"], True, True, "governance_lock.json", "nk_tracking/governance_lock.json", gov_p, 64, True, True, True)


@pytest.mark.fast
def test_c080_w2b_c_oracle_lock_helpers_cache_scan_and_hmac(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-080][W2B_C] Copre re-export ol/olh, 0 cicli olh, cache LF-SHA256, EOL, scan directory e verify HMAC."""
    from _internal.nk_common import oracle_lock as ol

    ol_syms = ("_SCAN_IGNORED_PARTS", "_SCAN_IGNORED_SUFFIXES", "_SCAN_IGNORED_NAMES", "_LF_SHA256_CACHE", "_LF_SHA256_CACHE_LOCK", "_LF_SHA256_CACHE_MAX", "_GOV_LOCK_HMAC_DOMAIN", "_GOV_LOCK_KEY_MUTEX", "clear_lf_sha256_cache", "_lookup_lf_cache", "_store_lf_cache", "compute_lf_sha256_bytes", "compute_lf_sha256", "sha256_eol_matches", "_assert_non_reparse_dir", "has_oracle_sibling_scope", "scan_directory_lf_hashes", "compute_combined_sha256", "resolve_governance_lock_hmac_key_path", "ensure_governance_lock_hmac_key", "compute_governance_lock_hmac", "_is_strict_hmac_required", "verify_governance_lock_hmac")
    olh_no_cyc = not _has_direct_import_leaf(ol, ("oracle_lock",))

    ol.clear_lf_sha256_cache()
    miss_c = ol._lookup_lf_cache(tmp_path / "missing.py")
    ol._store_lf_cache(None, "0" * 64); empty_c = len(ol._LF_SHA256_CACHE)
    for idx in range(ol._LF_SHA256_CACHE_MAX):
        ol._LF_SHA256_CACHE[(f"k{idx}", idx, idx)] = "0" * 64
    ol._store_lf_cache(("overflow", 1, 1), "1" * 64); ov_c = len(ol._LF_SHA256_CACHE); ol.clear_lf_sha256_cache()

    tgt = tmp_path / "scan_tgt"; (tgt / "__pycache__").mkdir(parents=True)
    (tgt / "__pycache__" / "c.pyc").write_bytes(b"pyc"); (tgt / "skip.tmp").write_text("tmp", encoding="utf-8"); (tgt / "oracle_lock.json").write_text("{}", encoding="utf-8")
    f_py = tgt / "mod.py"; f_py.write_bytes(b"A = 1\r\n"); lf_sha = ol.compute_lf_sha256_bytes(b"A = 1\n"); f_py_crlf = ol.sha256_eol_matches(f_py, lf_sha)
    f_py.write_bytes(b"A = 1\n"); crlf_sha = ol.hashlib.sha256(b"A = 1\r\n").hexdigest(); f_py_lf_crlf = ol.sha256_eol_matches(f_py, crlf_sha)
    ws = tmp_path / "ws_sib"; (ws / "scripts").mkdir(parents=True); scanned = ol.scan_directory_lf_hashes(tgt)
    rep_dir = tmp_path / "rep_ol_link"; _create_dir_junction(rep_dir, tgt)
    try:
        with pytest.raises(ValueError, match="Reparse"):
            ol._assert_non_reparse_dir(rep_dir)
    finally:
        _remove_dir_junction(rep_dir)
    monkeypatch.setattr(ol, "is_reparse_entry", lambda p: p == f_py)
    rep_eol = ol.sha256_eol_matches(f_py, crlf_sha)

    key_p = tmp_path / "keys" / "gov.key"; monkeypatch.delenv("NK_GOVERNANCE_HMAC_KEY_PATH", raising=False)
    res_arg = ol.resolve_governance_lock_hmac_key_path(key_p); monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(key_p)); res_env = ol.resolve_governance_lock_hmac_key_path(); ol.ensure_governance_lock_hmac_key(key_p)
    fmap = {"mod.py": "a" * 64}; payload: Dict[str, Any] = {"files": fmap, "combined_sha256": ol.compute_combined_sha256(fmap), "hmac_required": True}
    payload["hmac_sha256"] = ol.compute_governance_lock_hmac(payload, ol._read_report_key_bytes(key_p))
    got_ol = (
        _all_getattr_is(ol, ol, ol_syms), olh_no_cyc, miss_c, empty_c, ov_c,
        ol.compute_lf_sha256(f_py), ol.sha256_eol_matches(f_py, "bad_hex"), ol.sha256_eol_matches(tmp_path / "no_file.py", lf_sha), ol.sha256_eol_matches(tgt, lf_sha),
        f_py_crlf, f_py_lf_crlf, ol.scan_directory_lf_hashes(tmp_path / "no_dir"), scanned, len(ol.compute_combined_sha256(scanned)),
        ol.has_oracle_sibling_scope(ws), ol.has_oracle_sibling_scope(tmp_path / "no_ws"), rep_eol,
        res_arg, res_env, ol._is_strict_hmac_required({}, None, False), ol._is_strict_hmac_required({}, key_p, False),
        ol.verify_governance_lock_hmac(payload, key_p), ol.verify_governance_lock_hmac({**payload, "hmac_sha256": "f" * 64}, key_p),
        ol.verify_governance_lock_hmac({**payload, "hmac_sha256": "bad"}, key_p), ol.verify_governance_lock_hmac({"files": fmap}),
        ol.verify_governance_lock_hmac({"files": fmap}, require_hmac=True), ol.verify_governance_lock_hmac(payload, tmp_path / "missing.key"),
    )
    assert got_ol == (True, True, (None, None), 0, 1, lf_sha, False, False, False, True, True, {}, {"mod.py": lf_sha}, 64, True, False, False, key_p.resolve(), key_p.resolve(), False, True, (True, "ok"), (False, "hmac_mismatch"), (False, "invalid_hmac_format"), (True, "absent"), (False, "missing_hmac"), (False, "missing_hmac_key"))


def _assert_w0_ratchet_canary_and_reparse_mutants(tmp_path: Path, mcp_mod: Any) -> None:
    from _internal.win32_2pc_engine import guards_ratchet as gr

    hook_calls: list[bool] = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_prom, "run_hook_preswap_canary", lambda *_a, **_k: hook_calls.append(True))
        mp.setattr(w2_prom, "run_golden_core_preswap_canary", lambda *_a, **_k: None)
        w2_prom._verify_preswap_locks_and_canary(tmp_path, [], post_commit_consolidate=False, has_valid_gov_token=False, attested_tier_b=False, dry_run=False, to_promote=[], attested_tier_c=True)
        c_tier_c = len(hook_calls)
        w2_prom._verify_preswap_locks_and_canary(tmp_path, [], post_commit_consolidate=False, has_valid_gov_token=False, attested_tier_b=False, dry_run=False, to_promote=[], attested_tier_c=False)
        mp.setattr(mcp_mod, "_is_reparse", lambda p: Path(p) in (Path.cwd(), tmp_path / "r_dir" / "x"))
        rep_cwd = mcp_mod._has_reparse_chain(Path("sub"))
        rep_sub = mcp_mod._has_reparse_chain(tmp_path / "r_dir" / "x")
        dotdot_p = types.SimpleNamespace(parts=(*(tmp_path / "r_dir" / "child").parts, "..", "x"), is_absolute=lambda: True)
        rep_dotdot = mcp_mod._has_reparse_chain(dotdot_p)
    assert (
        (c_tier_c, len(hook_calls)), rep_cwd, rep_sub, rep_dotdot,
        gr._prepare_preloaded_for_stg_v3({"schema_version": 2}, {"schema_version": 3}, 100.0)["schema_version"],
        gr._prepare_preloaded_for_stg_v3({"schema_version": "bad"}, {"schema_version": 3}, 100.0)["schema_version"],
        gr._prepare_preloaded_for_stg_v3({"schema_version": 4}, {"schema_version": 3}, 100.0)["schema_version"],
    ) == ((0, 1), True, True, True, 3, 3, 4)


def test_g1_w3_mcp_win32_job_and_facade_guards_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W3] Copre win32_job error/fallback paths e nk_sovereign_mcp stdlib guards senza sottoprocessi."""
    import nk_sovereign_mcp as mcp_mod
    from _internal.nk_sovereign_mcp import handlers_exec as wj

    fk_k32 = types.SimpleNamespace(CreateJobObjectW=lambda *_a: 11, SetInformationJobObject=lambda *_a: False, CloseHandle=lambda *_a: True, TerminateJobObject=lambda *_a: True, OpenThread=lambda *_a: 0, CreateToolhelp32Snapshot=lambda *_a: 0, AssignProcessToJobObject=lambda *_a: False)
    wj._close_job(fk_k32, 11, terminate=True)
    monkeypatch.setattr(wj.subprocess, "Popen", lambda *_a, **_k: (_ for _ in ()).throw(OSError("spawn_err")))
    rc_os = wj.exec_in_win32_job(["echo"], str(tmp_path), dict(os.environ), 0, 1.0)[0]
    fk_p = types.SimpleNamespace(_handle=1, pid=99, stdin=None, stdout=None, stderr=None, kill=lambda: (_ for _ in ()).throw(OSError("k")), wait=lambda **_k: (_ for _ in ()).throw(wj.subprocess.TimeoutExpired("c", 1.0)))
    ab_res = pytest.raises(OSError, wj._abort_unassigned_proc, fk_p, "fail_ab").typename
    got = [
        wj._create_kill_job(None), wj._create_kill_job(fk_k32),
        wj._resume_single_thread(fk_k32, 1), wj._resume_process_threads(fk_k32, 0),
        ab_res, rc_os,
        pytest.raises(OSError, wj._spawn_in_job, ["echo"], str(tmp_path), {}, 0, None, None, None).typename,
        mcp_mod._has_reparse_chain(Path()), mcp_mod._is_cloud_mount_stdlib(Path("C:/Users/x/Google/DriveFS/a")),
        pytest.raises(ImportError, mcp_mod._AntiStagingFinder().find_spec, "foo", [str(tmp_path / ".staging")]).typename,
        pytest.raises(RuntimeError, mcp_mod._assert_valid_combined_sha, {"combined_sha256": "0" * 64}, {"a": "1"}).typename,
        pytest.raises(RuntimeError, mcp_mod._verify_lock_entry, "escape_rel.py", tmp_path / "s", (tmp_path / "s").resolve(), "0" * 64).typename,
        mcp_mod._diagnose_gov_lock(tmp_path, tmp_path / "s")[1]["status"] == "DEGRADED_RECOVERY_MODE",
    ]
    assert got == [
        None, None, False, False, "OSError", 127, "OSError",
        True, True, "ImportError", "RuntimeError", "RuntimeError", True,
    ]
    _assert_w0_ratchet_canary_and_reparse_mutants(tmp_path, mcp_mod)


def _verify_boot_evict_nkc(boot_mod: Any, tmp_path: Path) -> None:
    fake_stg = tmp_path / "b_ev_stg" / "nk_common"
    fake_pref = tmp_path / "b_ev_stg" / "nk_common_other"
    for d in (fake_stg, fake_pref):
        d.mkdir(parents=True, exist_ok=True)
    (fake_stg / "__init__.py").write_text("# b\n", encoding="utf-8")
    saved_nkc = {k: v for k, v in sys.modules.items() if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")}
    has_other, orig_other = "_internal.other" in sys.modules, sys.modules.get("_internal.other")
    try:
        sys.modules["_internal.nk_common"] = type("M", (), {"__file__": str(tmp_path / "p_nkc" / "__init__.py")})()
        sys.modules["_internal.nk_common.sub"] = type("M", (), {})()
        sys.modules["_internal.other"] = type("M", (), {})()
        boot_mod._evict_prod_nkc(str(tmp_path / "no_init_b"))
        b1 = "_internal.nk_common" in sys.modules
        sys.modules["_internal.nk_common"] = type("M", (), {"__file__": str(fake_stg / "__init__.py")})()
        boot_mod._evict_prod_nkc(str(fake_stg))
        b2 = ("_internal.nk_common" in sys.modules, "_internal.nk_common.sub" in sys.modules)
        sys.modules["_internal.nk_common"] = type("M", (), {"__file__": str(fake_pref / "__init__.py")})()
        boot_mod._evict_prod_nkc(str(fake_stg))
        b3 = ("_internal.nk_common" in sys.modules, "_internal.nk_common.sub" in sys.modules, "_internal.other" in sys.modules)
    finally:
        for k in [k for k in sys.modules if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")]:
            sys.modules.pop(k, None)
        sys.modules.update(saved_nkc)
        if has_other:
            sys.modules["_internal.other"] = orig_other
        else:
            sys.modules.pop("_internal.other", None)
    assert (b1, b2, b3) == (True, (True, True), (False, False, True))


@pytest.mark.fast
def test_w1_boot_nvme_base_cache_cow_and_canary_preswap_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W1] Verifica _boot.boot_facade, nvme_base_cache head.json/CoW/unlink e canary_preswap hooks.json."""
    import _boot
    import _internal as int_pkg
    import _internal.nk_common as nkc_pkg
    from _internal.nk_common import nvme_base_cache as nbc
    from _internal.nk_common.nvme_storage_guards import repo_path_hash12
    from _internal.win32_2pc_engine import canary_preswap as cp

    ws = tmp_path / "w1_ws"
    stg_s = ws / ".staging" / "lanes" / "lx" / "scripts"
    (ws / "scripts" / "_internal").mkdir(parents=True)
    (ws / "scripts" / "_internal" / "__init__.py").write_text("", encoding="utf-8")
    (stg_s / "_internal" / "nk_common").mkdir(parents=True)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(int_pkg, "__file__", str(ws / "scripts" / "_internal" / "__init__.py"))
    monkeypatch.setattr(int_pkg, "__path__", list(int_pkg.__path__))
    monkeypatch.setattr(nkc_pkg, "__path__", list(nkc_pkg.__path__))
    boot_dir = _boot.boot_facade(str(stg_s / "nk_hook_gate.py"))
    assert (boot_dir, sys.path[0], _boot.resolve_prod_scripts_dir(str(ws / ".staging" / "scripts" / "x.py"))[2]) == (str(ws / "scripts"), str(stg_s), True)
    _verify_boot_evict_nkc(_boot, tmp_path)

    proj, croot, mir = tmp_path / "w1_proj", tmp_path / "w1_cache", tmp_path / "w1_mir"
    (proj / "scripts").mkdir(parents=True); (proj / "nk_tracking").mkdir(parents=True)
    (proj / "nk_tracking" / "governance_lock.json").write_text('{"files":{}}', encoding="utf-8")
    (proj / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8"); (proj / "scripts" / "b.py").write_text("B = 2\n", encoding="utf-8")
    idx_calls = [0]
    orig_idx = nbc._collect_source_index
    monkeypatch.setattr(nbc, "_collect_source_index", lambda *a: (idx_calls.__setitem__(0, idx_calls[0] + 1), orig_idx(*a))[1])
    bdir = nbc.sync_nvme_base_cache(proj, ("scripts",), lambda _d, _n: set(), lambda _p: False, lambda _s, _r: True, cache_root=croot)
    nbc.sync_nvme_base_cache(proj, ("scripts",), lambda _d, _n: set(), lambda _p: False, lambda _s, _r: True, cache_root=croot)
    calls_hit = idx_calls[0]
    head_p = croot.resolve() / f"{repo_path_hash12(proj.resolve())}.head.json"
    nbc.clone_nvme_base_to_mirror(bdir, mir, repo_root_hint=proj)
    cow_same = os.stat(mir / "scripts" / "a.py").st_ino == os.stat(bdir / "scripts" / "a.py").st_ino
    (proj / "scripts" / "b.py").unlink(); (proj / "nk_tracking" / "governance_lock.json").write_text('{"files":{"u":1}}', encoding="utf-8")
    nbc.sync_nvme_base_cache(proj, ("scripts",), lambda _d, _n: set(), lambda _p: False, lambda _s, _r: True, cache_root=croot)
    assert (head_p.is_file(), calls_hit, idx_calls[0], cow_same, (bdir / "scripts" / "a.py").is_file(), (bdir / "scripts" / "b.py").exists()) == (True, 1, 2, True, True, False)

    _ro_ok = {"matcher": "read_file|grep_search", "hooks": [{"command": "python scripts/nk_hook_gate.py --ro-only"}]}
    ok_h = {"nk-gate": {"enabled": True, "PreToolUse": [_ro_ok, {"matcher": "write_file", "hooks": [{"command": "python scripts/nk_hook_gate.py"}]}], "PreInvocation": [{"command": "python scripts/nk_hook_gate.py pre-invocation"}]}}
    fg_h = {"nk-gate": {"enabled": True, "PreToolUse": [_ro_ok, {"matcher": "write_file", "hooks": [{"command": "python scripts/nk_hook_gate.py"}]}], "PreInvocation": [{"command": "python scripts/nk_acs_fastguard.py pre-invocation"}]}}
    cp._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", json.dumps(ok_h).encode("utf-8"), "0" * 64),))
    for matcher in ("write_file", "run_command", "*"):
        ro_h = {"nk-gate": {"enabled": True, "PreToolUse": [{"matcher": matcher, "hooks": [{"command": "python scripts/nk_hook_gate.py --ro-only"}]}]}}
        with pytest.raises(TwoPhaseCommitError, match="--ro-only"):
            cp._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", json.dumps(ro_h).encode("utf-8"), "0" * 64),))
    with pytest.raises(TwoPhaseCommitError, match="TIER_REDLINE_PREINVOCATION_INVALID"):
        cp._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", json.dumps(fg_h).encode("utf-8"), "0" * 64),))


def test_g1_w1_batch_verify_single_pass_dast_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W1] Copre _build_single_pass_dast_args di batch_verify_helper (SAST reuse & override)."""
    from _internal import nk_sovereign_mcp as bvh

    monkeypatch.setattr(bvh, "_has_hmac_sig", lambda _p: True)
    ast_p, cov_p = tmp_path / "a.json", tmp_path / "c.json"
    assert "sast_report" not in bvh._build_single_pass_dast_args({}, False, ast_p, cov_p)
    assert bvh._build_single_pass_dast_args({"sast_report": "keep.json"}, True, ast_p, cov_p)["sast_report"] == "keep.json"
    assert bvh._build_single_pass_dast_args({}, True, ast_p, cov_p)["sast_report"] == str(ast_p)
    assert "cov_json" not in bvh._build_single_pass_dast_args({"strict_verify": False}, True, ast_p, cov_p)
    monkeypatch.setattr(bvh, "_has_hmac_sig", lambda _p: False)
    assert "sast_report" not in bvh._build_single_pass_dast_args({}, True, ast_p, cov_p)
    from _internal.win32_2pc_engine import canary_preswap as cp
    _ro_h = [{"command": "python scripts/nk_hook_gate.py --ro-only"}]
    assert (
        cp._item_has_ro_only_cmd({"hooks": [{"command": "python scripts/nk_hook_gate.py"}]}),
        cp._item_has_valid_ro_pretooluse({"enabled": False, "matcher": "read_file|grep_search", "hooks": _ro_h}),
        cp._item_has_valid_ro_pretooluse({"matcher": "read_file", "hooks": _ro_h}),
        cp._item_has_valid_ro_pretooluse({"matcher": "*", "hooks": [{"command": "python scripts/nk_hook_gate.py"}]}),
        cp._has_pretooluse_hook_gate([{"matcher": "write_file", "hooks": [{"command": "python scripts/nk_hook_gate.py"}]}]),
    ) == (False, False, False, True, False)


def test_g1_w2a_preflight_handler_and_lock_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2a] Copre _handle_preflight_status e _map_rel_to_lock_keys."""
    from _internal.nk_sovereign_mcp import handlers_core as hc
    from _internal.win32_2pc_engine import lock_refreeze as lrh

    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "pf_rep.key"))
    monkeypatch.setattr(hc, "_cmd_receipt", lambda rr, tn, cmd, cid, lane="", **_k: {"status": "OK", "tool_name": tn, "cmd": cmd, "lane": lane})
    repo = tmp_path / "pf_repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    ok_st = (
        hc._handle_preflight_status({"action": "grant_status"}, repo, "cid1")["status"],
        hc._handle_preflight_status({"action": "conflicts"}, repo, "cid1")["status"],
        hc._handle_preflight_status({"action": "waves"}, repo, "cid1")["status"],
        hc._handle_preflight_status({"action": "status"}, repo, "cid1")["status"],
    )
    bad_r = hc._handle_preflight_status({"action": "bogus"}, repo, "cid1")
    k_hit, k_edge = lrh._map_rel_to_lock_keys(repo, "scripts/a"), lrh._map_rel_to_lock_keys(repo, "scripts/")
    assert ok_st == ("OK", "OK", "OK", "OK") and bad_r["status"] == "DENIED" and bad_r.get("reason", "") != ""
    assert k_hit.get("governance_lock.json") == "a" and "governance_lock.json" not in k_edge


def test_g1_w2a_rsi_hsm_fallback() -> None:
    """[W2a] Copre fallback _direct_load_hsm_cls su rsi_convergence_engine.constants."""
    from _internal.healing_snapshot_rollback import HealingSnapshotManager
    import _internal.rsi_convergence_engine as rsi_const

    orig_l, orig_c = rsi_const._FALLBACK_STATE["hsm_loaded"], rsi_const._FALLBACK_STATE["hsm_cls"]
    try:
        rsi_const._FALLBACK_STATE["hsm_loaded"], rsi_const._FALLBACK_STATE["hsm_cls"] = False, None
        assert rsi_const._direct_load_hsm_cls() is HealingSnapshotManager and rsi_const._direct_load_hsm_cls() is HealingSnapshotManager
    finally:
        rsi_const._FALLBACK_STATE["hsm_loaded"], rsi_const._FALLBACK_STATE["hsm_cls"] = orig_l, orig_c


def _assert_mission_hub_workflow_mutants(ct: Any, cv: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    cap_rw = ct.TaskCapsuleV1(
        mission_id="m1", node_id="n1", wave_idx=0, agent_role="NK-Builder-Agent", skill="NK-Delta-Architect",
        lane_id="l1", read_only=False, declared_write_set=("scripts/a.py",), effort="flash", summary="s1",
        acceptance_criteria=("c1", "c2"),
    )
    cap_ro = ct.TaskCapsuleV1(
        mission_id="m1", node_id="n2", wave_idx=0, agent_role="NK-RSI-Auditor", skill="NK-Oracle-Evaluator",
        lane_id="l2", read_only=True, declared_write_set=(), effort="inherit", summary="s2",
    )
    cap_custom = ct.TaskCapsuleV1(
        mission_id="m1", node_id="n3", wave_idx=0, agent_role="NK-RSI-Auditor", skill="NK-Oracle-Evaluator",
        lane_id="l3", read_only=True, declared_write_set=(), effort="inherit", summary="s3",
    )
    object.__setattr__(cap_custom, "effort", "custom")
    sp_rw = cv._capsule_to_task_spec(cap_rw, "wave-0", 1, include_schema=True)
    sp_ro = cv._capsule_to_task_spec(cap_custom, "wave-0", 2, include_schema=False)
    brief = _mk_c077_brief(ct, mission_id="m_w2b")
    monkeypatch.setattr(cv, "build_wave_capsules", lambda *_a, **_k: [cap_ro, cap_ro])
    n2 = len(cv.emit_wave_workflow_args(brief, 0)["tasks"])
    monkeypatch.setattr(cv, "build_wave_capsules", lambda *_a, **_k: [cap_ro, cap_ro, cap_ro])
    n3 = len(cv.emit_wave_workflow_args(brief, 0)["tasks"])
    monkeypatch.setattr(cv, "build_wave_capsules", lambda *_a, **_k: [cap_ro] * 4)
    with pytest.raises(cv.MissionValidationError, match="max 3 tasks"):
        cv.emit_wave_workflow_args(brief, 0)
    assert (
        cv._build_task_prompt(cap_rw),
        cv._build_task_prompt(cap_ro),
        sp_rw["model"], "schema" in sp_rw,
        sp_ro["model"], "schema" not in sp_ro,
        n2, n3,
    ) == (
        "[m1/n1] skill=NK-Delta-Architect lane=l1 write_set=['scripts/a.py'] :: s1 | criteria=c1; c2",
        "[m1/n2] skill=NK-Oracle-Evaluator lane=l2 read-only :: s2 | criteria=verify_all_checks",
        "flash", True, "inherit", True, 2, 3,
    )


@pytest.mark.fast
def test_g1_w2b_mission_hub_workflow_mutants(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2b] Uccide mutanti AST su compiler_validator workflow e prompt builder."""
    from _internal import nk_mission_hub as cv
    from _internal.nk_mission_hub import contracts as ct

    _assert_mission_hub_workflow_mutants(ct, cv, monkeypatch)


@pytest.mark.fast
def test_g1_w2b_mission_hub_contracts_and_spec_mutants(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2b] Uccide mutanti AST su validate_dynamic_agent_spec, is_reparse_point e mission_id."""
    from _internal import nk_mission_hub as cv
    from _internal.nk_mission_hub import contracts as ct

    d_ok = ct.DynamicAgentSpecV1(name="NK-Dyn-Ok", role_description="r", skill="NK-Delta-Architect")
    d_mcp = ct.DynamicAgentSpecV1(name="NK-Dyn-M", role_description="r", skill="NK-Delta-Architect")
    d_sub = ct.DynamicAgentSpecV1(name="NK-Dyn-S", role_description="r", skill="NK-Delta-Architect")
    object.__setattr__(d_mcp, "EnableMCPTools", True)
    object.__setattr__(d_sub, "EnableSubagentTools", True)
    monkeypatch.setattr(cv, "validate_dynamic_spec_mapping", lambda _m: [])
    r_ok, r_mcp, r_sub = cv.validate_dynamic_agent_spec(d_ok), cv.validate_dynamic_agent_spec(d_mcp), cv.validate_dynamic_agent_spec(d_sub)

    sym_p = types.SimpleNamespace(is_symlink=lambda: True, lstat=lambda: types.SimpleNamespace(st_file_attributes=0))
    reg_p = types.SimpleNamespace(is_symlink=lambda: False, lstat=lambda: types.SimpleNamespace(st_file_attributes=0))
    miss_p = types.SimpleNamespace(is_symlink=lambda: False, lstat=lambda: _raise_exc(FileNotFoundError, "no"))
    os_p = types.SimpleNamespace(is_symlink=lambda: False, lstat=lambda: _raise_exc(OSError, "io"))
    with pytest.raises(ct.SecurityConfinementError, match="Unsafe mission_id whitespace/empty"):
        ct.validate_strict_mission_id("")
    with pytest.raises(ct.SecurityConfinementError, match="Unsafe mission_id whitespace/empty"):
        ct.validate_strict_mission_id(" m1")
    assert (
        r_ok["valid"], r_mcp["valid"], r_sub["valid"],
        "EnableMCPTools" in (r_mcp["errors"][0] if r_mcp["errors"] else ""),
        "EnableSubagentTools" in (r_sub["errors"][0] if r_sub["errors"] else ""),
        ct.is_reparse_point(sym_p), ct.is_reparse_point(reg_p), ct.is_reparse_point(miss_p), ct.is_reparse_point(os_p),  # type: ignore[arg-type]
        ct.validate_strict_mission_id("m_ok-1"),
    ) == (True, False, False, True, True, True, False, False, True, "m_ok-1")


def _assert_coexec_eval_and_diagnose_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cell = tr_pol.build_policy_cell(tmp_path, "IMPROVEMENT", model_tier="flash", acs_zone="Z0")
    ws, kp = tmp_path / "diag_ws", tmp_path / "diag.key"

    def _eval_case(qd_passed: bool, **snap_kw: Any) -> bool:
        snap = _mk_snap(**snap_kw)
        monkeypatch.setattr(tr_ce, "evaluate_ecosystem_ro", lambda *_a, **_k: (snap, {"checks": {"quality_diff_and_frontend": {"passed": qd_passed}}}))
        return tr_ce._eval_ro_from_input(ws, cell, {})[1]

    frame_inp = {
        "hypotheses": [
            {"hypothesis_id": "h1", "statement": "s1", "target_ref": "a.py:1", "falsification_test": "t1"},
            {"hypothesis_id": "h2", "statement": "s2", "target_ref": "a.py:2", "falsification_test": "t2"},
        ],
    }
    t0 = tr_sh._next_ticket(None, session_id="TRSI_DIAG_01", step_seq=1, iteration=0, phase="DECIDE", cell=cell, baseline_sha="a" * 64, prev_tkt_sha="0" * 64, verdict="REJECT_TIER2_NO_GAIN")
    _, st0 = tr_auth.commit_session_ticket(ws, t0, {"pareto_decision": {"x": 1}}, key_path=kp)
    out0 = tr_ce.handle_diagnose(ws, kp, t0, st0, cell, frame_inp)
    t1 = tr_sh._next_ticket(None, session_id="TRSI_DIAG_02", step_seq=3, iteration=1, phase="DECIDE", cell=cell, baseline_sha="a" * 64, prev_tkt_sha="0" * 64, verdict="REJECT_TIER2_NO_GAIN")
    _, st1 = tr_auth.commit_session_ticket(ws, t1, {}, key_path=kp)
    with pytest.raises(tr_auth.TicketAuthError, match="Loop DECIDE->DIAGNOSE"):
        tr_ce.handle_diagnose(ws, kp, t1, st1, cell, frame_inp)
    assert (
        _eval_case(True), _eval_case(False),
        _eval_case(True, sast_critical=1), _eval_case(True, contract_violations=1),
        _eval_case(True, invalid_json=1), _eval_case(True, mojibake=1),
        out0.status, out0.phase, out0.iteration, out0.step_seq,
    ) == (True, False, False, False, False, False, "OK", "DIAGNOSE", 1, 2)


@pytest.mark.fast
def test_g1_w2b_tensor_rsi_coexec_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2b] Uccide mutanti AST su co_executor.handle_diagnose e _eval_ro_from_input."""
    _assert_coexec_eval_and_diagnose_mutants(tmp_path, monkeypatch)


@pytest.mark.fast
def test_g1_w2b_tensor_rsi_auth_and_bandit_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2b] Uccide mutanti AST su active_slot_io.py e cold_warm_bandit.py."""
    la_dir, td_dir = tmp_path / "la_dir", tmp_path / "td_dir"
    env_k, arg_k = tmp_path / "env.key", tmp_path / "arg.key"
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(td_dir))
    monkeypatch.delenv("NK_TENSOR_RSI_HMAC_KEY_PATH", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(la_dir))
    p_arg, p_none_la, p_ws_la = tr_auth.resolve_tensor_hmac_key_path(arg_k), tr_auth.resolve_tensor_hmac_key_path(None), tr_auth.resolve_tensor_hmac_key_path("   ")
    monkeypatch.setenv("LOCALAPPDATA", "")
    p_none_td = tr_auth.resolve_tensor_hmac_key_path(None)
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(env_k))
    p_env_ws, p_env_none = tr_auth.resolve_tensor_hmac_key_path("  "), tr_auth.resolve_tensor_hmac_key_path(None)

    hist = [
        {"operator": "SURGICAL_LOCAL_PATCH", "accepted": True, "reward": 1.0},
        {"operator": "DECOMPOSITION_HELPER_EXTRACT", "accepted": True, "reward": 0.5},
        {"operator": "TEST_ORACLE_HARDENING", "accepted": False, "reward": 0.0},
    ]
    post = tr_cwb._compute_operator_posteriors(hist, ("SURGICAL_LOCAL_PATCH", "DECOMPOSITION_HELPER_EXTRACT", "TEST_ORACLE_HARDENING"), "sast_or_test_local", gamma=0.8, m0=4.0)
    assert (
        p_arg, p_none_la, p_ws_la, p_none_td, p_env_ws, p_env_none,
        round(post["SURGICAL_LOCAL_PATCH"]["alpha"], 6),
        round(post["DECOMPOSITION_HELPER_EXTRACT"]["alpha"], 6),
        round(post["TEST_ORACLE_HARDENING"]["beta"], 6),
        tr_cwb._is_bandit_eligible_track_op("bad", "CODE_TRACK"),
        tr_cwb._is_bandit_eligible_track_op({"tracks": ["DOC_TRACK"], "bandit_eligible": True}, "CODE_TRACK"),
        tr_cwb._is_bandit_eligible_track_op({"tracks": ["CODE_TRACK"], "bandit_eligible": False}, "CODE_TRACK"),
        tr_cwb._is_bandit_eligible_track_op({"tracks": ["CODE_TRACK"]}, "CODE_TRACK"),
    ) == (
        arg_k.resolve(), (la_dir / "nk_hub" / "tensor_rsi_hmac.key").resolve(),
        (la_dir / "nk_hub" / "tensor_rsi_hmac.key").resolve(), (td_dir / "nk_hub" / "tensor_rsi_hmac.key").resolve(),
        env_k.resolve(), env_k.resolve(),
        4.04, 2.2, 2.8, False, False, False, True,
    )


@pytest.mark.fast
def test_g1_w2b_materializer_and_v4_gates_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2b] Uccide mutanti AST su materializer.py e rsi_v4_gates.py."""
    cell = tr_pol.build_policy_cell(tmp_path, "IMPROVEMENT", model_tier="flash", acs_zone="Z0")
    tkt = tr_sh._next_ticket(None, session_id="TRSI_MAT_01", step_seq=4, iteration=0, phase="DECIDE", cell=cell, baseline_sha="a" * 64, prev_tkt_sha="0" * 64, op="SURGICAL_LOCAL_PATCH")
    base, cand = _mk_snap(q_v2=88.0), _mk_snap(q_v2=93.0)
    p_acc = tr_sch.ParetoDecisionResult(
        verdict="ACCEPT_EPSILON_DIRECTIONAL", accepted=True, tier_stopped_at=2,
        directional_projection=0.05, min_effect=0.005, delta_secondary=(0.05, 0.05, 0.05, 0.05), rationale="ok",
    )
    p_rej = p_acc.model_copy(update={"verdict": "REJECT_TIER2_NO_GAIN", "accepted": False})
    e_acc = tr_mat._build_ledger_entry({}, tkt, cell, p_acc, cand, base, "0" * 64)
    e_rej = tr_mat._build_ledger_entry({}, tkt, cell, p_rej, cand, base, "0" * 64)

    rev_rules = {g: {"order": 6 - i} for i, g in enumerate(tr_mat._DEFAULT_GATE_ORDER)}
    monkeypatch.setattr(tr_mat, "load_tensor_v3_config", lambda _w=None: {"gate_rules": {**rev_rules, "EXTRA_GATE": {"order": 0}}})
    ord_rev = tr_mat._ordered_gate_names(tmp_path)
    monkeypatch.setattr(tr_mat, "load_tensor_v3_config", lambda _w=None: {"gate_rules": {**rev_rules, "GATE_1_SCOPE": "bad"}})
    ord_def = tr_mat._ordered_gate_names(tmp_path)

    ws_yes = tmp_path / "ws_stg_py"
    (ws_yes / ".staging").mkdir(parents=True)
    (ws_yes / ".staging" / "a.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.setattr(tr_par, "load_rsi_v4_config", lambda _r=None: {"gate_1_pre_wave": {"enabled": True, "require_disjoint_write_sets": True, "max_fanout": 3, "halt_on_z3": True}})
    c0 = types.SimpleNamespace(acs_zone="Z0", max_subagent_fanout=0)
    c1 = types.SimpleNamespace(acs_zone="Z0", max_subagent_fanout=1)
    c2 = types.SimpleNamespace(acs_zone="Z0", max_subagent_fanout=2)
    assert (
        e_acc.reward, e_rej.reward,
        ord_rev == tuple(reversed(tr_mat._DEFAULT_GATE_ORDER)), ord_def == tr_mat._DEFAULT_GATE_ORDER,
        tr_par._has_active_staged_py(None), tr_par._has_active_staged_py(tmp_path / "no_stg"), tr_par._has_active_staged_py(ws_yes),
        tr_ob.evaluate_intake_gate_1(tmp_path, c0, {"fanout": 2}).passed,
        tr_ob.evaluate_intake_gate_1(tmp_path, c1, {"fanout": 1}).passed,
        tr_ob.evaluate_intake_gate_1(tmp_path, c1, {"fanout": 2}).passed,
        tr_ob.evaluate_intake_gate_1(tmp_path, c2, {"fanout": 2}).passed,
        tr_ob.evaluate_intake_gate_1(tmp_path, c2, {"fanout": 3}).passed,
    ) == (round(0.6 + 0.4 * math.tanh(10.0 * 0.05), 6), 0.0, True, True, False, False, True, True, True, False, True, False)


@pytest.mark.fast
def test_g1_w2c1_promoter_helpers_baseline_cas(tmp_path: Path) -> None:
    """[W2C1] Verifica CAS quality_baseline e guardie bool/None in _assert_pre_swap_cas_and_subdirs."""
    from _internal.quality_baseline_manager.ratchet_core import compute_baseline_file_sha256
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
    from _internal.win32_2pc_engine.commit_train_orchestrator import _assert_pre_swap_cas_and_subdirs

    (tmp_path / "nk_tracking").mkdir()
    bl_file = tmp_path / "nk_tracking" / "quality_baseline.json"
    bl_file.write_text('{"metrics":{}}', encoding="utf-8")
    sha = compute_baseline_file_sha256(bl_file)

    assert _assert_pre_swap_cas_and_subdirs(
        tmp_path, None, None, None, post_consolidate=True, bl_upd={"k": 1}, exp_bl_sha=sha,
    ) is None
    with pytest.raises(TwoPhaseCommitError, match=r"^BASELINE_CAS_CONFLICT:"):
        _assert_pre_swap_cas_and_subdirs(
            tmp_path, None, None, None, post_consolidate=True, bl_upd={"k": 1}, exp_bl_sha="0" * 64,
        )
    assert _assert_pre_swap_cas_and_subdirs(
        tmp_path, None, None, None, post_consolidate=False, bl_upd={"k": 1}, exp_bl_sha="0" * 64,
    ) is None
    assert _assert_pre_swap_cas_and_subdirs(
        tmp_path, None, None, None, post_consolidate=True, bl_upd=None, exp_bl_sha="0" * 64,
    ) is None
    assert _assert_pre_swap_cas_and_subdirs(
        tmp_path, None, None, None, post_consolidate=True, bl_upd={"k": 1}, exp_bl_sha=None,
    ) is None


def _verify_commit_train_cli_wrapper(w2_cli: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cleanups: list[bool] = []
    pass_box = [True]

    def _fake_ct_promote(**kw: Any) -> Any:
        cleanups.append(bool(kw.get("cleanup_staging")))
        ok = pass_box[0]
        return types.SimpleNamespace(passed=ok, model_dump_json=lambda **_k: json.dumps({"passed": ok}))

    monkeypatch.setattr(w2_cto, "run_commit_train_promote", _fake_ct_promote)
    base_ns = dict(repo_root=str(tmp_path), lane_id="l_ct", base_seq=0, milestone="MS1", base_sigs=None, git_sync=False, verify_baseline=False, allow_governance_override=False, override_reason=None, sandbox_report=None, governance_token=None)
    rc0 = w2_cli._run_commit_train_cli(types.SimpleNamespace(**base_ns, keep_staging=False))
    pass_box[0] = False
    rc1 = w2_cli._run_commit_train_cli(types.SimpleNamespace(**base_ns, keep_staging=True))
    assert (rc0, rc1, cleanups) == (0, 1, [True, False])


@pytest.mark.fast
def test_g1_w2d1_cli_rollback_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D1] Uccide mutanti su win32_2pc_engine._run_rollback_snapshot_cli."""
    from _internal.win32_2pc_engine import lock_refreeze as w2_jm

    w2_cli = load_nk_script_module("win32_2pc_engine")
    cli_args = types.SimpleNamespace(repo_root=str(tmp_path), rollback_snapshot="b1")
    monkeypatch.setattr(w2_jm, "restore_durable_rollback_snapshot", lambda *_a, **_k: {"passed": True})
    rc_ok = w2_cli._run_rollback_snapshot_cli(cli_args)
    monkeypatch.setattr(w2_jm, "restore_durable_rollback_snapshot", lambda *_a, **_k: {"passed": False})
    rc_fail = w2_cli._run_rollback_snapshot_cli(cli_args)
    monkeypatch.setattr(w2_jm, "restore_durable_rollback_snapshot", lambda *_a, **_k: _raise_exc(RuntimeError, "boom"))
    assert (rc_ok, rc_fail, w2_cli._run_rollback_snapshot_cli(cli_args)) == (0, 1, 1)
    _verify_commit_train_cli_wrapper(w2_cli, tmp_path, monkeypatch)


@pytest.mark.fast
def test_g1_w2d1_handlers_core_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D1] Uccide mutanti su handlers_core (_verify_gov_lock_header_if_present, _lane_id, _require_valid_conv_id)."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_sovereign_mcp import handlers_core as hc

    repo_lk = tmp_path / "repo_lk"
    (repo_lk / "scripts").mkdir(parents=True)
    (repo_lk / "nk_tracking").mkdir(parents=True)
    (repo_lk / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    gov_k = tmp_path / "lk_gov.key"; ol.ensure_governance_lock_hmac_key(gov_k); monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(gov_k))
    lk_p = repo_lk / "nk_tracking" / "governance_lock.json"
    ol.write_oracle_lock_manifest(lk_p, repo_lk / "scripts", ol.scan_directory_lf_hashes(repo_lk / "scripts"), sign_hmac=True, hmac_key_path=gov_k)
    sleeps: list[float] = []
    monkeypatch.setattr(hc.time, "sleep", lambda s: sleeps.append(s))
    seq_it = iter([True, True, True, False])
    monkeypatch.setattr(hc, "_is_commit_train_seqlock_writing", lambda _r: next(seq_it, False))
    lk_ok = hc._verify_gov_lock_header_if_present(repo_lk)
    ok_lk_txt = lk_p.read_text(encoding="utf-8")
    lk_p.write_text("{bad", encoding="utf-8")
    monkeypatch.setattr(hc, "_is_commit_train_seqlock_writing", lambda _r: True)
    lk_bad = hc._verify_gov_lock_header_if_present(repo_lk)
    seq_r = iter([False, True, False])
    monkeypatch.setattr(hc, "_is_commit_train_seqlock_writing", lambda _r: next(seq_r, False))
    monkeypatch.setattr(hc.time, "sleep", lambda _s: lk_p.write_text(ok_lk_txt, encoding="utf-8"))
    lk_retry_ok = hc._verify_gov_lock_header_if_present(repo_lk)
    assert (lk_ok, lk_retry_ok, len(sleeps), str(lk_bad).startswith("governance_lock_corrupt:"), hc._lane_id({"parent_lane": "px"}), hc._require_valid_conv_id("", "t", repo_lk, allow_empty=True)) == (None, None, 6, True, "px", None)


@pytest.mark.fast
def test_g1_w2d1_exec_and_rpc_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D1] Uccide mutanti su handlers_exec e rpc_transport."""
    from _internal.nk_sovereign_mcp import handlers_exec as he, rpc_transport as rt

    monkeypatch.setattr(he.sys, "platform", "linux")
    k_non = he._win32_kernel32()
    monkeypatch.setattr(he.sys, "platform", "win32")
    sent = object(); monkeypatch.setattr(he, "_K32_INITIALIZED", True); monkeypatch.setattr(he, "_K32_SINGLETON", sent)
    k_win = he._win32_kernel32()
    cj_none = he._create_kill_job(types.SimpleNamespace(CreateJobObjectW=lambda *_a: 0))
    calls: list[int] = []; fk = types.SimpleNamespace(CloseHandle=lambda *_a: calls.append(1), TerminateJobObject=lambda *_a: calls.append(2))
    he._close_job(None, 1); he._close_job(fk, 0)

    s_none = rt._schema({"a": {"type": "string"}}, req=None); s_req = rt._schema({"a": {"type": "string"}}, req=["a"])
    hit_p = tmp_path / "hit"; monkeypatch.setattr(rt, "is_reparse_entry", lambda p: p == hit_p)
    rp_hit = rt._check_reparse_parts(tmp_path, ("", ".", "sub", "..", "hit"), 0)
    monkeypatch.setattr(rt, "is_reparse_entry", lambda _p: False)
    rp_ok = rt._check_reparse_parts(tmp_path, ("", ".", "sub", "..", "hit"), 0)
    assert (k_non, k_win is sent, cj_none, calls, "required" in s_none, s_req.get("required"), rp_hit, rp_ok) == (None, True, None, [], False, ["a"], True, False)


@pytest.mark.fast
def test_g1_w2d1_2pc_queue_and_auth_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D1] Uccide mutanti su commit_train_orchestrator e governance_auth."""
    (tmp_path / "nk_tracking").mkdir(exist_ok=True)
    qp = tmp_path / "q_bad.json"; qp.write_text('{"items": "bad"}', encoding="utf-8")
    q_bad = w2_cto._load_queue_unlocked(qp)
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par_mut"))
    r1 = w2_cto.record_rebase_and_promote_barrier(tmp_path, "l_mut", barrier_threshold=2)
    r2 = w2_cto.record_rebase_and_promote_barrier(tmp_path, "l_mut", barrier_threshold=2)

    bad_ns = tmp_path / "bad_ns.json"
    monkeypatch.setattr(gov_auth, "is_reparse_entry", lambda p: p == bad_ns)
    ns_err = pytest.raises(TwoPhaseCommitError, gov_auth.resolve_governance_nonce_store_path, bad_ns).typename
    monkeypatch.setattr(gov_auth, "is_reparse_entry", lambda _p: False)
    nc_ok = gov_auth.verify_or_consume_governance_nonce("", 100, 60, check_replay=False, consume=False)
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_ENFORCE", "1"); e1 = gov_auth.is_nonce_replay_enforced()
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_ENFORCE", "0"); e0 = gov_auth.is_nonce_replay_enforced()
    assert (q_bad, r1["rebase_count"], r2["rebase_count"], r2["priority_barrier"], ns_err, nc_ok is True, e1, e0) == ({"version": 1, "items": []}, 1, 2, True, "TwoPhaseCommitError", True, True, False)


@pytest.mark.fast
def test_g1_w2d1_2pc_regate_and_sublane_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D1] Uccide mutanti su delta_regate e sublane_consolidator."""
    mir, stg = tmp_path / "mir_dr", tmp_path / ".staging"
    (mir / "lanes" / "sub").mkdir(parents=True); (mir / "__pycache__").mkdir(parents=True); (mir / "scripts").mkdir(parents=True)
    (stg / "lanes" / "sub").mkdir(parents=True); (stg / "__pycache__").mkdir(parents=True); (stg / "scripts").mkdir(parents=True)
    for rel in ("lanes/sub/x.py", "__pycache__/c.py", "scripts/ok.py"):
        (stg / rel).write_text("X = 1\n", encoding="utf-8")
        (mir / rel).write_text("X = 1\n", encoding="utf-8")
    t_miss = w2_dr._collect_staged_audit_targets(mir, tmp_path / "missing_stg")
    t_stg = [r.as_posix() for _, r in w2_dr._collect_staged_audit_targets(mir, stg)]
    (mir / "x.py").write_text("X = 1\n", encoding="utf-8")
    t_lane = [r.as_posix() for _, r in w2_dr._collect_staged_audit_targets(mir, stg / "lanes" / "sub")]
    monkeypatch.setattr(w2_dr, "is_reparse_entry", lambda p: p == stg)
    t_rep = w2_dr._collect_staged_audit_targets(mir, stg)
    monkeypatch.setattr(w2_dr, "is_reparse_entry", lambda p: p == (stg / "scripts" / "ok.py"))
    t_py_rep = w2_dr._collect_staged_audit_targets(mir, stg)
    monkeypatch.setattr(w2_dr, "is_reparse_entry", lambda _p: False)
    m_z = w2_dr._build_regate_metrics_dict({"total": 0, "passed": 0, "failed": 0, "skipped": 0, "duration_s": 0.1}, True, 0)["pass_rate_pct"]
    m_f = w2_dr._build_regate_metrics_dict({"total": 2, "passed": 2, "failed": 0, "skipped": 0, "duration_s": 0.1}, False, 0)["pass_rate_pct"]
    m_1 = w2_dr._build_regate_metrics_dict({"total": 1, "passed": 0, "failed": 1, "skipped": 0, "duration_s": 0.1}, True, 0)["pass_rate_pct"]

    anc = tmp_path / "anc"; mid = anc / "mid"; tgt = mid / "sub"
    monkeypatch.setattr(w2_sub, "is_reparse_entry", lambda p: p == tmp_path)
    w2_sub._assert_no_reparse_in_chain(anc, tgt, "ctx")
    monkeypatch.setattr(w2_sub, "is_reparse_entry", lambda p: p == mid)
    sub_mid = pytest.raises(OSError, w2_sub._assert_no_reparse_in_chain, anc, tgt, "ctx").typename
    monkeypatch.setattr(w2_sub, "is_reparse_entry", lambda _p: False)
    w2_sub._assert_no_reparse_in_chain(tmp_path / "unrelated_anc", tgt, "ctx")
    sn_false = w2_sub._snapshot_parent_staging(tmp_path / "missing_parent", tmp_path / "snap")
    assert (t_miss, t_stg, t_lane, t_rep, t_py_rep, m_z, m_f, m_1, sub_mid, sn_false is False) == ([], ["scripts/ok.py"], ["x.py"], [], [], 100.0, 0.0, 0.0, "OSError", True)


@pytest.mark.fast
def test_g1_w2d1_2pc_journal_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D1] Uccide mutanti su win32_2pc_engine.journal."""
    from _internal.win32_2pc_engine import journal as w2_jm

    j_empty = w2_jrn._begin_promote_journal(tmp_path, [], use_multi=True, norm_lane=None, milestone="M")
    monkeypatch.setattr(w2_jm.MultiBatchJournalV3, "recover_all_batches", lambda *_a, **_k: [{"action": "ERROR"}])
    j_rec_err = pytest.raises(TwoPhaseCommitError, w2_jrn._recover_multi_batches_fail_closed, tmp_path, None).typename
    monkeypatch.setattr(w2_jm.MultiBatchJournalV3, "recover_all_batches", lambda *_a, **_k: [{"action": "OK"}])
    j_rec_ok = w2_jrn._recover_multi_batches_fail_closed(tmp_path, None)
    tr_calls: list[str] = []
    monkeypatch.setattr(w2_jm.MultiBatchJournalV3, "transition_state", lambda _jf, st, **_k: tr_calls.append(st))
    monkeypatch.setattr(w2_jm.MultiBatchJournalV3, "cleanup_batch", lambda *_a: tr_calls.append("cb"))
    monkeypatch.setattr(w2_jrn.BatchJournalV2, "cleanup_journal", lambda *_a: tr_calls.append("v2"))
    w2_jrn._mark_batch_committed_fs(False, tmp_path / "jf.json", post_consolidate=False, committed=[], deleted=[], stg_sha="0" * 64, pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=False, bl_upd=None, exp_bl_sha=None, cleanup_staging=False, staging_dir=tmp_path, staging_files=[])
    w2_jrn._mark_batch_committed_fs(True, None, post_consolidate=False, committed=[], deleted=[], stg_sha="0" * 64, pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=False, bl_upd=None, exp_bl_sha=None, cleanup_staging=False, staging_dir=tmp_path, staging_files=[])
    w2_jrn._mark_batch_committed_fs(True, tmp_path / "jf.json", post_consolidate=False, committed=[], deleted=[], stg_sha="0" * 64, pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=False, bl_upd=None, exp_bl_sha=None, cleanup_staging=False, staging_dir=tmp_path, staging_files=[])
    w2_jrn._close_promote_journal(use_multi=True, jf=None, jr=tmp_path / "jr", bd=tmp_path)
    w2_jrn._close_promote_journal(use_multi=False, jf=tmp_path / "jf.json", jr=tmp_path / "jr", bd=tmp_path)
    w2_jrn._close_promote_journal(use_multi=True, jf=tmp_path / "jf.json", jr=None, bd=tmp_path)
    sl_resets: list[bool] = []
    monkeypatch.setattr(w2_jrn, "set_commit_train_seqlock", lambda _r, *, writing, **_k: sl_resets.append(writing))
    for hd in ({"seqlock_writing": False, "seqlock_seq": 2}, {"seqlock_writing": False, "seqlock_seq": True}, {"seqlock_writing": False, "seqlock_seq": 1}, {"seqlock_writing": False, "seqlock_seq": 3}, {"seqlock_writing": True, "seqlock_seq": 2}):
        monkeypatch.setattr(w2_jrn, "read_commit_train_head", lambda *_a, _h=hd, **_k: _h)
        w2_jrn._clear_orphaned_seqlock(tmp_path, None)
    assert (j_empty, j_rec_err, j_rec_ok, tr_calls, sl_resets) == (("", None, None, None, None), "TwoPhaseCommitError", set(), ["COMMITTED_FS", "v2", "v2", "FINALIZED", "cb"], [False, False, False])


@pytest.mark.fast
def test_g1_w2d1_promoter_helper_and_tsg_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D1] Uccide mutanti su promoter_helpers e tensor_session_guard."""
    import subprocess
    from _internal.nk_common import session_grant_store as aq
    from _internal.quality_baseline_manager import ratchet_core as rc_mod
    from _internal.win32_2pc_engine import commit_train_orchestrator as ph

    monkeypatch.setattr(rc_mod, "check_baseline_cas", lambda *_a, **_k: (False, "", None))
    cas_none = ph._assert_pre_swap_cas_and_subdirs(tmp_path, None, None, None, post_consolidate=True, bl_upd={"k": 1}, exp_bl_sha="0" * 64)
    monkeypatch.setattr(ph, "consolidate_post_commit", lambda *_a, **_k: {"committed_seq": 7})
    pcc_ret = ph._run_post_commit_consolidation(tmp_path, bid="b", post_consolidate=True, norm_lane=None, milestone="M", committed=[], deleted=[], stg_sha="0" * 64, bl_upd=None, exp_bl_sha=None, ct_key=None)
    monkeypatch.setattr(aq, "flush_deferred_z2", lambda _r: _raise_exc(OSError, "z2"))
    z2_ret = ph._best_effort_flush_deferred_z2(tmp_path)

    lock_f = tmp_path / ".git" / "index.lock"
    (tmp_path / ".git").mkdir(exist_ok=True); lock_f.write_text("", encoding="utf-8")
    mono_it = iter([100.0, 100.01, 100.02])
    monkeypatch.setattr(w2_tsg.time, "monotonic", lambda: next(mono_it, 100.5))
    monkeypatch.setattr(w2_tsg.time, "sleep", lambda _s: lock_f.unlink(missing_ok=True))
    idx_wait = w2_tsg._wait_git_index_unlocked(tmp_path, max_wait_s=0.1)
    pr_false = w2_tsg._is_safe_prunable_dir(Path(tmp_path.anchor), tmp_path, tmp_path.resolve())
    gs_empty = w2_tsg._run_git_sync_under_mutex("git", tmp_path, [], [])
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: types.SimpleNamespace(returncode=0))
    gs_ok = w2_tsg._run_git_sync_under_mutex("git", tmp_path, [{"relative_path": "a.py"}], [])
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: types.SimpleNamespace(returncode=1))
    gs_bad = w2_tsg._run_git_sync_under_mutex("git", tmp_path, [{"relative_path": "a.py"}], [])
    assert (cas_none, pcc_ret, z2_ret is False, idx_wait, pr_false is False, gs_empty is True, gs_ok is True, gs_bad is False) == (None, {"committed_seq": 7}, True, True, True, True, True, True)


@pytest.mark.fast
def test_g1_w2d2_lock_refreeze_tensor_rsi_exclusion(tmp_path: Path) -> None:
    """[W2D2] Esclude nk_genome/configs/tensor_rsi/*.json da oracle_lock se tensor_rsi_lock.json esiste."""
    from _internal.win32_2pc_engine import lock_refreeze as lr

    manifest_rel = "nk_genome/configs/tensor_rsi/test_grid_manifest.json"
    sat_rel = "nk_genome/configs/saturation_thresholds.json"
    txt_rel = "nk_genome/configs/tensor_rsi/readme.txt"
    without_lock = (
        lr._map_sibling_oracle_key(tmp_path, manifest_rel),
        lr._map_sibling_oracle_key(tmp_path, sat_rel),
    )
    (tmp_path / "nk_tracking").mkdir()
    (tmp_path / "nk_tracking" / "tensor_rsi_lock.json").write_text("{}", encoding="utf-8")
    with_lock = (
        lr._map_sibling_oracle_key(tmp_path, manifest_rel),
        lr._map_sibling_oracle_key(tmp_path, txt_rel),
        lr._map_sibling_oracle_key(tmp_path, sat_rel),
    )
    assert without_lock == (f"../{manifest_rel}", f"../{sat_rel}")
    assert with_lock == (None, None, f"../{sat_rel}")


@pytest.mark.fast
def test_g1_w2d3_2pc_cli_wal_and_canary_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti su win32_2pc_engine CLI, __init__ WAL e canary_preswap."""
    w2_cli = load_nk_script_module("win32_2pc_engine")
    with pytest.raises(TwoPhaseCommitError):
        w2_cli._extract_broker_json_fields("[]", "def_r", "def_sb")
    f_a = w2_cli._extract_broker_json_fields(
        '{"token": " t1 ", "conv_id": " c1 ", "sandbox_report": {"ok": 1}, "tier": "TIER_A"}',
        "def_r", "def_sb",
    )
    f_b = w2_cli._extract_broker_json_fields(
        '{"governance_token": " t2 ", "conv_id": "  ", "tier": "TIER_B"}',
        "def_r", "def_sb",
    )
    assert f_a == ("t1", "c1", "def_r", {"ok": 1}, False, None, "TIER_A")
    assert f_b == ("t2", None, "def_r", "def_sb", True, None, "TIER_B")

    cur_d, tw_root = tmp_path / "cur_wal", tmp_path / "tw_wal"
    sub_y, sub_n = cur_d / "sub_y", cur_d / "sub_n"
    sub_y.mkdir(parents=True)
    sub_n.mkdir(parents=True)
    b_y = tw_root / w2_eng.repo_wal_bucket_hash(sub_y)
    b_y.mkdir(parents=True)
    w_empty: list[Path] = []
    w_dup: list[Path] = [b_y]
    w2_eng._scan_dir_wal_buckets(cur_d, tw_root, w_empty, [], set())
    w2_eng._scan_dir_wal_buckets(cur_d, tw_root, w_dup, [], set())
    wal_d = tmp_path / "wal_q"
    (wal_d / "quarantine").mkdir(parents=True)
    wf = wal_d / "a.tx1.wal"
    wf.write_text("bad", encoding="utf-8")
    (wal_d / "quarantine" / wf.name).write_text("existing", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_eng.time, "time", lambda: 1234.567)
        q_dest = w2_eng.WriteAheadLogManager._quarantine_corrupt_wal(wf, wal_d)
    assert (
        w2_eng.wal_bucket_hash(tmp_path) == w2_eng.repo_wal_bucket_hash(tmp_path),
        w_empty == [b_y], w_dup == [b_y],
        q_dest == wal_d / "quarantine" / f"{wf.stem}_1234567.wal", q_dest.is_file(),
    ) == (True, True, True, True, True)

    pc_d = tmp_path / "pkg" / "__pycache__"
    pc_d.mkdir(parents=True)
    sleeps: list[float] = []
    monkeypatch.setattr(w2_sg.shutil, "rmtree", lambda *_a, **_k: None)
    monkeypatch.setattr(w2_sg.time, "sleep", lambda s: sleeps.append(s))
    w2_sg._remove_pycache_dirs([pc_d])
    assert (
        w2_sg._item_cmds({"command": "c1"}),
        w2_sg._item_cmds({"hooks": [{"command": "c2"}]}),
        w2_sg._has_valid_item_cmd({"command": "python scripts/nk_hook_gate.py --event pretooluse"}),
        w2_sg._has_valid_item_cmd({}),
        w2_sg._format_probe_err(types.SimpleNamespace(stderr="a" * 300, stdout="")),
        w2_sg._format_probe_err(types.SimpleNamespace(stderr="b" * 301, stdout="")),
        len(sleeps),
    ) == (["c1"], ["c2"], True, False, "a" * 300, f"{'b' * 90} ... {'b' * 210}", w2_sg._consts.RETRY_ATTEMPTS_IO - 1)


@pytest.mark.fast
def test_g1_w2d3_2pc_regate_auth_and_ratchet_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti su delta_regate, governance_auth e guards_ratchet."""
    from _internal.win32_2pc_engine import guards_ratchet as w2_gr

    sleeps: list[float] = []
    monkeypatch.setattr(w2_dr, "_try_build_locked_mirror", lambda *_a, **_k: None)
    monkeypatch.setattr(w2_dr.time, "sleep", lambda s: sleeps.append(s))
    with pytest.raises(TwoPhaseCommitError, match="SEQLOCK_RETRIES_EXHAUSTED"):
        w2_dr.build_seqlock_consistent_mirror(tmp_path, tmp_path / ".staging", max_seqlock_retries=2)
    mir = tmp_path / "mir_aud"
    (mir / "scripts").mkdir(parents=True)
    (mir / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.setattr(w2_dr, "_record_audit_report", lambda *_a, **_k: 3)
    aud = w2_dr._audit_scripts_tree(mir)
    assert (len(sleeps), aud["passed"], aud["sast_critical"]) == (1, True, 3)

    ns = tmp_path / "nonces.json"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(gov_auth.time, "time", lambda: 1000.0)
        gov_auth.verify_or_consume_governance_nonce("aa" * 8, 1000, 10, check_replay=True, consume=True, store_path=ns)
        gov_auth.verify_or_consume_governance_nonce("bb" * 8, 100, 1, check_replay=True, consume=True, store_path=ns)
    with pytest.raises(TwoPhaseCommitError, match="TTL token governance non valido."):
        gov_auth._verify_governance_token_impl("v1:1:aa:bb", "reason", ttl_sec=0)
    assert json.loads(ns.read_text(encoding="utf-8")) == {"aa" * 8: 1070, "bb" * 8: 1001}

    with pytest.raises(TwoPhaseCommitError, match="Metriche assenti o invalide"):
        w2_gr._verify_dict_baseline_ratchet({"metrics": {"unit_tests_total": 5}}, None, lambda _p: None)
    r_ok = w2_gr._verify_dict_baseline_ratchet({"metrics": {"unit_tests_pass_pct": 100.0, "unit_tests_total": 5}}, None, lambda _p: None)
    out_d = tmp_path / "out_cls"
    out_d.mkdir()
    f_cls = out_d / "reg.txt"
    f_cls.write_text("x", encoding="utf-8")
    other_root = (tmp_path / "other_root").resolve()
    with os.scandir(out_d) as it:
        ent = next(it)
        cls_real = w2_gr._classify_dir_entry(ent, Path(ent.path), other_root)
    stub_ent = types.SimpleNamespace(
        is_symlink=lambda: False,
        stat=lambda follow_symlinks=False: types.SimpleNamespace(),
        is_dir=lambda follow_symlinks=False: False,
        is_file=lambda follow_symlinks=False: True,
    )
    cls_stub = w2_gr._classify_dir_entry(stub_ent, f_cls, other_root)  # type: ignore[arg-type]
    stg_d = tmp_path / ".staging"
    (stg_d / "sub" / "lanes").mkdir(parents=True)
    (stg_d / "sub" / ".deleted_files.json").write_text("[]", encoding="utf-8")
    (stg_d / "sub" / "lanes" / "f.py").write_text("F = 1\n", encoding="utf-8")
    scanned = {p.relative_to(stg_d).as_posix() for p in w2_gr._scan_staging_canonical(stg_d, tmp_path.resolve(), subdirs=["sub"])}
    assert (r_ok["verdict"], r_ok["total_tests"], cls_real, cls_stub, scanned) == ("PASS", 5, (False, True), (False, True), {"sub/.deleted_files.json", "sub/lanes/f.py"})


@pytest.mark.fast
def test_g1_w2d3_2pc_sublane_and_tier_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti su sublane_consolidator e tier_classifier."""
    from _internal.win32_2pc_engine import tier_classifier as w2_tc

    anc = tmp_path / "anc_rep"
    tgt = anc / "mid" / "sub"
    monkeypatch.setattr(w2_sub, "is_reparse_entry", lambda p: p == tmp_path)
    w2_sub._assert_no_reparse_in_chain(anc, tgt, "ctx")
    monkeypatch.setattr(w2_sub, "is_reparse_entry", lambda _p: False)
    w2_sub._assert_no_reparse_in_chain(tmp_path / "unrelated", tgt, "ctx")

    repo = tmp_path / "repo_sub"
    repo.mkdir()
    real_r = repo.resolve()
    for seq in ([True, False], [False, True]):
        it = iter(seq)
        monkeypatch.setattr(w2_sub, "is_nk_proget_online_path", lambda _p, _it=it: next(_it, False))
        with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
            w2_sub._resolve_confined_repo_target("scripts/a.py", repo, real_r, check_rel_chain=False, op_label="Write")
    monkeypatch.setattr(w2_sub, "is_nk_proget_online_path", lambda _p: False)
    c_rel, c_tgt = w2_sub._resolve_confined_repo_target("scripts/a.py", repo, real_r, check_rel_chain=False, op_label="Write")

    f_st = tmp_path / "m.py"
    f_st.write_text("a = 1\n", encoding="utf-8")
    st0 = f_st.stat()
    snap0 = ((str(f_st), int(st0.st_mtime_ns), int(st0.st_size)),)
    match_before = w2_tc._stats_still_match(snap0)
    f_st.write_text("a = 12345\n", encoding="utf-8")
    match_after = w2_tc._stats_still_match(snap0)
    assert (
        c_rel, c_tgt == real_r / "scripts" / "a.py",
        w2_tc._build_dotted_rel_candidates("scripts/", ["a", "b", "c"]),
        match_before, match_after,
    ) == (
        "scripts/a.py", True,
        ["scripts/__init__.py", "scripts/a/__init__.py", "scripts/a/b/__init__.py", "scripts/a/b/c.py", "scripts/a/b/c/__init__.py"],
        True, False,
    )


@pytest.mark.fast
def test_g1_w2d3_tensor_rsi_cli_lane_and_wilson_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti su co_executor._run_lane_cli_step e oracle_bridge."""
    import argparse
    import io
    from _internal.nk_common import lane_leases as ll

    seen: list[Any] = []

    def _fake_step(_st: str, _r: Path, _lid: Any, _inp: Dict[str, Any], stdin_secret: Any = None) -> Dict[str, Any]:
        if _inp.get("boom"):
            raise ValueError("bad")
        seen.append(stdin_secret)
        return {"lane_id": "l1"}

    monkeypatch.setattr(ll, "run_tensor_lane_step", _fake_step)
    tty_io = types.SimpleNamespace(isatty=lambda: True, read=lambda: _raise_exc(AssertionError, "tty"))
    cases = (
        ("lane-claim", "{}", io.StringIO("s1\n")),
        ("lane-list", "{}", io.StringIO("s2\n")),
        ("lane-claim", '{"refresh": true}', io.StringIO("s3\n")),
        ("lane-claim", '{"claim_secret": "x"}', io.StringIO("s4\n")),
        ("lane-claim", '{"claim_token": "t"}', io.StringIO("s5\n")),
        ("lane-claim", "{}", None),
        ("lane-claim", "{}", tty_io),
    )
    rcs = []
    for step, inp_s, sin in cases:
        monkeypatch.setattr(tr_ce.sys, "stdin", sin)
        rcs.append(tr_ce._run_lane_cli_step(argparse.Namespace(step=step, root=str(tmp_path), input=inp_s, lane_id="l1", json=True)))
    rc_err = tr_ce._run_lane_cli_step(argparse.Namespace(step="lane-list", root=str(tmp_path), input='{"boom": true}', lane_id="l1", json=True))

    ws_cfg = _write_v4_cfg(tmp_path / "ws_v4", "gate_1_pre_wave", {"max_fanout": 2})
    cfg_p = ws_cfg / "nk_genome" / "configs" / "tensor_rsi" / "tensor_rsi_v3.json"
    cfg_p.write_text(json.dumps({"rsi_v4_gates": {"gate_1_pre_wave": {"max_fanout": 2}, "gate_2_intra_wave": "bad", "extra_sec": {"a": 1}}}), encoding="utf-8")
    cfg = tr_ob.load_rsi_v4_config(ws_cfg)
    w_exp = (0.75 + 1.125 - 0.75 * math.sqrt(3.0)) / 3.25
    assert (
        rcs == [0] * 7, seen == ["s1", None, None, None, None, None, None], rc_err == 2,
        cfg["gate_1_pre_wave"]["max_fanout"], isinstance(cfg["gate_2_intra_wave"], dict), "extra_sec" not in cfg,
        math.isclose(tr_ob._wilson_lcb(3.0, 4.0, 3.0), w_exp, rel_tol=0.0, abs_tol=1e-12),
    ) == (True, True, True, 2, True, True, True)


@pytest.mark.fast
def test_g1_w2d3_mcp_diag_queue_and_exec_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti su nk_sovereign_mcp.__init__, handlers_core e handlers_exec."""
    from _internal import nk_sovereign_mcp as nkm
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he

    td_diag = tmp_path / "td_diag"
    td_diag.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(td_diag))
    for rp_name in ("nk_diagnostics", "lane_d"):
        monkeypatch.setattr(nkm, "is_reparse_entry", lambda p, _n=rp_name: p.name == _n)
        with pytest.raises(OSError):
            nkm._resolve_batch_diag_dir("lane_d")
    monkeypatch.setattr(nkm, "is_reparse_entry", lambda _p: False)
    diag_d = nkm._resolve_batch_diag_dir("lane_d")
    p_keep, p_ov = tmp_path / "keep.json", tmp_path / "ov.json"
    p_keep.write_text("keep", encoding="utf-8")
    p_ov.write_text("old", encoding="utf-8")
    nkm._persist_probe_if_needed(p_keep, None, {"passed": True}, False)
    nkm._persist_probe_if_needed(p_ov, {"passed": True}, {"passed": True}, False)

    repo = tmp_path / "repo_q"
    repo.mkdir()
    rk, qp = tmp_path / "mcp_q.key", tmp_path / "active_queue.json"
    rk.write_bytes(b"k" * 64)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(rk))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(rk))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(qp))
    hc._dispatch_queue_mutation_step("queue_init", {"pending_lanes": ["l1"]}, repo, "cid_q1", "l1", {"max_promotions": 5})
    q_all, q_miss = hc._read_queue_status_safe(repo, ""), hc._read_queue_status_safe(repo, "cid_wrong")
    hc._exec_existing_queue_step("queue_pause_compact", {}, repo, "l1")
    r_def = json.loads(qp.read_text(encoding="utf-8"))["pause_reason"]
    hc._exec_existing_queue_step("queue_resume_compact", {}, repo, "l1")
    hc._exec_existing_queue_step("queue_pause_compact", {"reason": "my_pause"}, repo, "l1")
    r_cus = json.loads(qp.read_text(encoding="utf-8"))["pause_reason"]

    monkeypatch.setattr(he, "_popen_sandboxed", lambda *_a: "nonwin_proc")
    monkeypatch.setattr(he.sys, "platform", "linux")
    sp_lin = he._spawn_in_job(["echo"], ".", {}, 0, None, None, None)
    monkeypatch.setattr(he.sys, "platform", "win32")
    with pytest.raises(OSError):
        he._spawn_in_job(["echo"], ".", {}, 0, None, None, 123)
    with pytest.raises(OSError):
        he._spawn_in_job(["echo"], ".", {}, 0, None, object(), 0)
    led_calls: list[int] = []
    monkeypatch.setattr(he, "append_ledger_entry", lambda *_a, **_k: (led_calls.append(1), {"seq": 9, "record_hash": "rh9"})[1])
    r_s0 = he.adapt_broker_receipt(repo, {"status": "OK"}, conv_id="cid_q1")
    r_s1 = he.adapt_broker_receipt(repo, {"status": "OK", "ledger_seq": 1, "ledger_record_hash": "rh1"}, conv_id="cid_q1")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(he.os.path, "realpath", lambda _p: _raise_exc(OSError, "io"))
        c_err = he._is_confined_report_path(tmp_path / "r.json", tmp_path)
    assert (
        diag_d.is_dir(), p_keep.read_text(encoding="utf-8"), json.loads(p_ov.read_text(encoding="utf-8")),
        q_all["available"], q_miss["available"], r_def, r_cus,
        sp_lin, led_calls, r_s0["ledger_seq"], r_s1["ledger_seq"], c_err,
    ) == (True, "keep", {"passed": True}, True, False, "context_compact_pause", "my_pause", "nonwin_proc", [1], 9, 1, False)


@pytest.mark.fast
def test_g1_w2d3_mission_hub_segment_mutants() -> None:
    """[W2D3] Uccide mutanti su nk_mission_hub._has_invalid_segment."""
    from _internal import nk_mission_hub as mh

    assert (
        mh._has_invalid_segment([]),
        mh._has_invalid_segment(["a."]),
        mh._has_invalid_segment(["a "]),
        mh._has_invalid_segment(["scripts", "a.py"]),
    ) == (True, True, True, False)


@pytest.mark.fast
def test_g1_w2d3_posix_mutex_infinite_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide BoolOpFlip su deadline INFINITE in Win32NamedMutex._acquire_posix."""
    from _internal.win32_2pc_engine import constants as w2_const

    calls = [0]

    def _flock(_fd: int, op: int) -> None:
        if (op & 2) and calls[0] == 0:
            calls[0] += 1
            raise BlockingIOError(11, "busy")
        calls[0] += 1 if (op & 2) else 0

    monkeypatch.setattr(w2_const, "_get_active_kernel32", lambda: None)
    monkeypatch.setattr(w2_mtx.time, "sleep", lambda _s: None)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(w2_const, "_fcntl", types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=_flock))
    with w2_mtx.Win32NamedMutex("Global\\NK_Posix_Inf", timeout_ms=w2_const.INFINITE, is_path=False) as m_inf:
        assert (m_inf.acquired, calls[0]) == (True, 2)
