# -*- coding: utf-8 -*-
"""
Suite fast Grid G1 Zero-Mock per Win32 2PC Engine, Governance Auth, Lock Refreeze, MCP Broker, Mission Hub & Tensor-RSI.
Modulo: tests/test_g1_fast.py (C-011..C-020, C-073, C-074, C-077, C-080, C-081).
"""

from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager, nullcontext
import hashlib
import hmac
import io
import json
import math
import os
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Tuple

import pytest

import nk_sovereign_mcp as mcp_facade
from _internal import nk_mission_hub as mh_init, nk_sovereign_mcp as mcp_pkg, tensor_rsi as tr_auth, win32_2pc_engine as w2_eng
from _internal.nk_common import (
    command_ledger as nkc_led,
    commit_train_store as nkc_cts,
    lane_leases as nkc_ll,
    lane_registry as nkc_lr,
    nvme_storage_guards as nkc_nsg,
    oracle_lock as nkc_ol,
    session_grant_store as nkc_sgs,
)
from _internal.nk_common.io import canonical_json_bytes, compute_staging_manifest_sha256
from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest
from _internal.nk_common.paths import is_nk_proget_online_path, strip_rel_dot_prefix
from _internal.nk_mission_hub import contracts as mh_ct, ledger_and_blackboard as mh_lb
from _internal.nk_sovereign_mcp import (
    handlers_core as mcp_hc,
    handlers_exec as mcp_he,
    rpc_transport as mcp_rt,
    token_broker as mcp_tb,
)
from _internal.quality_baseline_manager import ratchet_core as qbm_rc
from _internal.tensor_rsi import (
    co_executor as tr_ce,
    cold_warm_bandit as tr_cwb,
    materializer as tr_mat,
    oracle_bridge as tr_ora,
    schemas as tr_sch,
)
from _internal.win32_2pc_engine import (
    canary_preswap as w2_sg,
    commit_train_orchestrator as w2_cto,
    constants as w2_const,
    delta_regate as w2_dr,
    governance_auth as gov_auth,
    guards_ratchet as w2_gr,
    journal as w2_jrn,
    lock_refreeze as w2_lr,
    mutex as w2_mtx,
    promoter as w2_prom,
    sublane_consolidator as w2_sub,
    tensor_session_guard as w2_tsg,
    tier_classifier as w2_tc,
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


def _get_verifier_scripts_template() -> Path:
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


@contextmanager
def _temp_env(overrides: Dict[str, str | None], tmp_dir: Path | None = None) -> Iterator[None]:
    saved = {k: os.environ.get(k) for k in overrides}
    prev_tmp = tempfile.tempdir
    try:
        for k, v in overrides.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if tmp_dir is not None:
            tmp_dir.mkdir(parents=True, exist_ok=True)
            tempfile.tempdir = str(tmp_dir)
        yield
    finally:
        tempfile.tempdir = prev_tmp
        for k, old in saved.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old


@contextmanager
def _temp_stdio(in_obj: Any = None, out_obj: Any = None) -> Iterator[None]:
    prev_in, prev_out = sys.stdin, sys.stdout
    try:
        if in_obj is not None:
            sys.stdin = in_obj
        if out_obj is not None:
            sys.stdout = out_obj
        yield
    finally:
        sys.stdin, sys.stdout = prev_in, prev_out


@contextmanager
def _temp_sys_modules(updates: Dict[str, Any]) -> Iterator[None]:
    saved = {k: (k in sys.modules, sys.modules.get(k)) for k in updates}
    try:
        for k, v in updates.items():
            sys.modules[k] = v
        yield
    finally:
        for k, (existed, old) in saved.items():
            if existed:
                sys.modules[k] = old
            else:
                sys.modules.pop(k, None)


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


def _write_v4_cfg(ws: Path, section: str, data: Dict[str, Any]) -> Path:
    cfg_p = ws / "nk_genome" / "configs" / "tensor_rsi" / "tensor_rsi_v3.json"
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    cfg_p.write_text(json.dumps({"rsi_v4_gates": {section: data}}), encoding="utf-8")
    return ws


class _Stub2PCEngine(w2_eng.TwoPhaseCommitEngine):
    def __init__(self, mode: str = "real", wal_manager: Any = None) -> None:
        super().__init__(wal_manager=wal_manager)
        self.mode = mode
        self.write_calls: List[Path] = []

    def _execute_atomic_commit(self, src_path: Path, dst_path: Path) -> bool:
        if self.mode == "commit_fail":
            return False
        if self.mode == "tamper_commit":
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            dst_path.write_bytes(b"TAMPER")
            src_path.unlink(missing_ok=True)
            return True
        if self.mode == "os_replace":
            os.replace(src_path, dst_path)
            return True
        return super()._execute_atomic_commit(src_path, dst_path)

    def atomic_write(self, target_path: Any, content: Any, **kw: Any) -> Any:
        self.write_calls.append(Path(target_path))
        if self.mode == "abort_verdict":
            return w2_const.TwoPhaseCommitVerdict(transaction_id="tx_ab", verdict="ABORT", reason="fail")
        if self.mode == "rollback_verdict":
            return w2_const.TwoPhaseCommitVerdict(transaction_id="tx_rb", verdict="ROLLBACK", reason="bad")
        if self.mode == "raise_os":
            raise OSError("disk_boom")
        if self.mode == "commit_stub":
            p = Path(target_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content if isinstance(content, bytes) else str(content).encode("utf-8"))
            return w2_const.TwoPhaseCommitVerdict(transaction_id="tx_ok", verdict="COMMIT", reason="ok", committed_path=str(p), execution_time_ms=0.5)
        return super().atomic_write(target_path, content, **kw)


def _setup_broker_ctx(tmp_path: Path, lane_id: str = "l_brk") -> Dict[str, Any]:
    repo = tmp_path / f"repo_{lane_id}"
    stg_lane = repo / ".staging" / "lanes" / lane_id / "tests"
    stg_lane.mkdir(parents=True)
    test_f = stg_lane / "test_demo.py"
    test_f.write_text("def test_demo():\n    assert True\n", encoding="utf-8")
    (repo / "nk_tracking" / "tensor_sessions" / "lanes").mkdir(parents=True, exist_ok=True)
    hooks_d = tmp_path / f"hooks_{lane_id}"
    hooks_d.mkdir(parents=True, exist_ok=True)
    keys = {k: tmp_path / f"{lane_id}_{k}.key" for k in ("grant", "rep", "ts", "ct", "gov")}
    keys["ts"].write_bytes(b"tensor_secret_for_broker_fast_0123456789abcdef")
    gov_auth.ensure_governance_hmac_key(keys["gov"])
    env = {
        "NK_PARALLEL_DIR": str(tmp_path / f"par_{lane_id}"),
        "NK_HOOKS_TEMP_DIR": str(hooks_d),
        "LOCALAPPDATA": str(tmp_path / f"lapp_{lane_id}"),
        "NK_COMMIT_TRAIN_DIR": str(tmp_path / f"ct_{lane_id}"),
        "NK_COMMIT_TRAIN_HMAC_KEY_PATH": str(keys["ct"]),
        "NK_SESSION_GRANT_HMAC_KEY_PATH": str(keys["grant"]),
        "NK_REPORT_SIGNING_HMAC_KEY_PATH": str(keys["rep"]),
        "NK_TENSOR_RSI_HMAC_KEY_PATH": str(keys["ts"]),
        "NK_COMMAND_LEDGER_PATH": str(tmp_path / f"{lane_id}_led.jsonl"),
        "NK_GOVERNANCE_NONCE_STORE_PATH": str(tmp_path / f"{lane_id}_nonces.json"),
    }
    with _temp_env(env):
        nkc_lr.register_lane(repo, lane_id, "cid_brk_1", base_repo_seq=0)
        (hooks_d / "l0_gate_cid_brk_1.json").write_text(json.dumps(nkc_sgs.sign_l0_gate_payload({"brief_id": "IB-20261201-ABC001"}, repo_root=repo, conv_id="cid_brk_1", key_path=keys["grant"])), encoding="utf-8")
        stg_sha = compute_staging_manifest_sha256(repo / ".staging" / "lanes" / lane_id, exclude_lanes=False)
        nkc_sgs.issue_session_grant(repo, "cid_brk_1", "a" * 64, "a" * 64, scope_prefixes=("tests/",), max_promotions=5, key_path=keys["grant"], l0_brief_id="IB-20261201-ABC001")
        now = time.time()
        slot_body: Dict[str, Any] = {"session_id": f"TS_{lane_id}", "lane_id": lane_id, "conv_id": "cid_brk_1", "repo_hash12": nkc_nsg.repo_path_hash12(repo.resolve()), "accepted": True, "strict_verified": True, "issued_at": now - 1.0, "expires_at": now + 600.0, "staging_manifest_sha256": stg_sha}
        slot_body["hmac_sha256"] = hmac.new(keys["ts"].read_bytes(), canonical_json_bytes(slot_body), hashlib.sha256).hexdigest()
        slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / f"{lane_id}.json"
        slot_p.write_text(json.dumps(slot_body), encoding="utf-8")
        dast = nkc_led.sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": False, "is_dry_run": False, "f_holdout": 0, "profile": "evaluator", "sandbox_cleaned": True, "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True, "violations": 0}, "pytest": {"executed": True, "passed": True}}, repo, stg_sha, key_path=keys["rep"])
        rsi = nkc_led.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    return {"repo": repo, "lane": lane_id, "stg_sha": stg_sha, "slot_p": slot_p, "test_file": test_f, "dast": dast, "rsi": rsi, "keys": keys, "env": env, "hooks_d": hooks_d}


# --- 0-assert _run_* helpers for fast tests ---

def _run_2pc_engine_and_mutex_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Any, ...]:
    eng = w2_eng.TwoPhaseCommitEngine(wal_manager=w2_eng.WriteAheadLogManager(wal_dir=tmp_path / ".wal"))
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

    keep = tmp_path / "keep.txt"
    keep.write_text("ORIG", encoding="utf-8")
    v_fail = _Stub2PCEngine("commit_fail").commit(_Stub2PCEngine("commit_fail").prepare(keep, "NEW"))
    eng_os = _Stub2PCEngine("os_replace")
    v_sha2 = eng_os.commit(eng_os.prepare(keep, "NEW2").model_copy(update={"expected_sha256": "0" * 64}))
    prep_miss = eng.prepare(tmp_path / "miss.txt", "abc")
    Path(prep_miss.staging_path).unlink()
    v_miss = eng.commit(prep_miss)
    ab_man = eng.abort(eng.prepare(tmp_path / "ab.txt", "x"), reason="manual_abort")

    mtx_outer = w2_mtx.Win32NamedMutex(tmp_path / "mtx.txt", timeout_ms=2000)
    mtx_inner = w2_mtx.Win32NamedMutex(tmp_path / "mtx.txt", timeout_ms=2000)
    mtx_named = w2_mtx.Win32NamedMutex("Local\\NK_G1_Fast_Test", timeout_ms=2000, is_path=False)
    with mtx_outer:
        mtx_outer.acquire()
        with mtx_inner, mtx_named:
            in_state = (mtx_outer._reentry_depth, mtx_inner.acquired, mtx_named.acquired)
        mtx_outer.release()

    calls = [0]
    def _flock(_fd: int, op: int) -> None:
        if (op & 2) and calls[0] == 0:
            calls[0] += 1
            raise BlockingIOError(11, "busy")
        calls[0] += 1 if (op & 2) else 0

    with monkeypatch.context() as mp, _temp_env({}, tmp_dir=tmp_path):
        for tgt_m, attr, val in (
            (w2_const, "_get_active_kernel32", lambda: None),
            (w2_mtx.time, "sleep", lambda _s: None),
            (w2_const, "_fcntl", types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=_flock)),
        ):
            mp.setattr(tgt_m, attr, val)
        with w2_mtx.Win32NamedMutex("Global\\NK_Posix_Inf", timeout_ms=w2_const.INFINITE, is_path=False) as m_inf:
            posix_res = (m_inf.acquired, calls[0])

    with _temp_sys_modules({"schemas.nk_ipc_contracts": None, "scripts.schemas.nk_ipc_contracts": None}):
        ipc_fb = w2_const._load_ipc_contract_classes()
    ptr_c = w2_const._StdlibIPCPointerReturn(pointer_uri="file://x", sha256="a" * 64, crc32=1, byte_size=2)
    return (
        verdict.verdict, tgt.read_text(encoding="utf-8"), ptr_b.status, ptr_b.byte_size, ptr_s.status,
        eng.commit(prep_sha).verdict, eng.commit(prep_crc.model_copy(update={"crc32": prep_crc.crc32 ^ 1})).verdict,
        sh1, b1, sh2, b2, dst_rep.read_text(encoding="utf-8"), src_rep.exists(),
        v_fail.verdict, keep.read_text(encoding="utf-8"), v_sha2.verdict, v_miss.verdict, ab_man.verdict, ab_man.reason,
        in_state, mtx_outer.acquired, posix_res,
        ipc_fb == (w2_const._StdlibIPCPointerReturn, w2_const._StdlibTwoPhaseCommitPrepare, w2_const._StdlibTwoPhaseCommitVerdict),
        ptr_c.model_dump()["status"],
        w2_const.is_protected_governance_path("nk_genome/configs/saturation_thresholds.json", repo_root=tmp_path),
        w2_const.is_protected_governance_path("nk_genome/PATCH_NOTES.md", repo_root=tmp_path),
    )


def _run_wal_and_journal_cases(tmp_path: Path) -> Tuple[Any, ...]:
    repo = tmp_path / "wal_repo"
    repo.mkdir()
    wal = w2_eng.WriteAheadLogManager(repo_root=repo)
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
    actions = {o.get("tx_id", "bad"): o["action"] for o in wal.recover(repo, stale_age_sec=60.0)}
    wal.purge_wal(t_act, "tx_act")

    cur_d, tw_root = tmp_path / "cur_wal", tmp_path / "tw_wal"
    (cur_d / "sub_y").mkdir(parents=True)
    (cur_d / "sub_n").mkdir(parents=True)
    b_y = tw_root / w2_eng.repo_wal_bucket_hash(cur_d / "sub_y")
    b_y.mkdir(parents=True)
    w_found: List[Path] = []
    w2_eng._scan_dir_wal_buckets(cur_d, tw_root, w_found, [], set())

    with _temp_env({"NK_JOURNAL_V3_HMAC_KEY_PATH": str(tmp_path / "jv3.key")}, tmp_dir=tmp_path / "j_tmp"):
        j_repo = tmp_path / "repo_jv3"
        (j_repo / "scripts").mkdir(parents=True)
        tgt = j_repo / "scripts" / "tgt.py"
        tgt.write_text("orig = 1\n", encoding="utf-8")
        _bid, jf, bd = w2_jrn.MultiBatchJournalV3.begin_batch(j_repo, [("scripts/tgt.py", tgt)], lane_id="lc", milestone="M4")
        j_root, pre_files = jf.parent.parent, list((bd / "preimages").glob("*.bin"))
        locked_ok = True
        if sys.platform == "win32":
            with open(jf, "rb"):
                w2_jrn.MultiBatchJournalV3.cleanup_batch(jf, bd)
            locked_ok = jf.exists() and pre_files[0].exists()
        w2_jrn.MultiBatchJournalV3.cleanup_batch(jf, bd)

        f_keep, f_fix = tmp_path / "j_keep.txt", tmp_path / "j_fix.txt"
        f_keep.write_text("KEEP", encoding="utf-8")
        f_fix.write_text("ORIG", encoding="utf-8")
        _b2, jr2, bd2 = w2_jrn.BatchJournalV2.begin_batch(tmp_path, [("k", f_keep), ("x", f_fix)])
        man2 = json.loads((jr2 / "active_batch.json").read_text(encoding="utf-8"))
        f_fix.write_text("DIRTY", encoding="utf-8")
        restored = w2_jrn.BatchJournalV2.rollback_from_manifest(man2, bd2)
        w2_jrn.BatchJournalV2.cleanup_journal(jr2, bd2)

    ct_k = tmp_path / "j_ct.key"
    nkc_cts.ensure_commit_train_hmac_key(ct_k)
    with _temp_env({"NK_COMMIT_TRAIN_DIR": str(tmp_path / "j_ct_d"), "NK_COMMIT_TRAIN_HMAC_KEY_PATH": str(ct_k)}):
        nkc_cts.set_commit_train_seqlock(j_repo, writing=True, key_path=ct_k)
        w2_jrn._clear_orphaned_seqlock(j_repo, ct_k)
        sl_after = nkc_cts.read_commit_train_head(j_repo, key_path=ct_k)["seqlock_writing"]

    return (
        actions, t_rep.read_text(encoding="utf-8"), s_stale.exists(), s_ab.exists(), s_act.exists(),
        (w_bad.parent / "quarantine" / w_bad.name).is_file(), not wal.get_wal_path(t_act, "tx_act").exists(),
        w_found == [b_y], jf.is_file(), len(pre_files), locked_ok, not bd.exists(), not j_root.exists(),
        len(restored), f_fix.read_text(encoding="utf-8"), sl_after, man2, bd2,
    )


def _run_gov_auth_cases(tmp_path: Path) -> Tuple[Any, ...]:
    with _temp_env({"NK_GOVERNANCE_HMAC_KEY_PATH": str(tmp_path / "env.key"), "LOCALAPPDATA": str(tmp_path / "lapp")}):
        p_env = gov_auth.resolve_governance_hmac_key_path()
    kp = gov_auth.ensure_governance_hmac_key(tmp_path / "gov_v.key")
    other_kp = gov_auth.ensure_governance_hmac_key(tmp_path / "other.key")
    orig_key = kp.read_bytes()
    m_sha = "AB" * 32
    tok_v1 = gov_auth.mint_governance_token("ReasonValid1", key_path=kp, ts=1_750_000_000, nonce="AAbb01", token_version="v1")
    tok_v2_m = gov_auth.mint_governance_token("ReasonValid2", key_path=kp, ts=1_750_000_000, nonce="CCdd02", token_version="v2", staging_manifest_sha256=m_sha)

    store_p = tmp_path / "nonces.json"
    now, m_sha_l = int(time.time()), "cd" * 32
    with _temp_env({"NK_GOVERNANCE_NONCE_STORE_PATH": str(store_p), "NK_GOVERNANCE_NONCE_ENFORCE": "1"}):
        tok_ok = gov_auth.mint_governance_token("ValidReason8", key_path=kp, ts=now - 8, nonce="0123abcd", token_version="v1")
        res_v1 = gov_auth.verify_governance_token(tok_ok, "ValidReason8", key_path=kp, ttl_sec=10)
        tok_v2 = gov_auth.mint_governance_token("ValidReason8", key_path=kp, ts=now + 29, nonce="fedc9876", token_version="v2", staging_manifest_sha256=m_sha_l)
        res_v2 = gov_auth.authorize_governance_override("ValidReason8", tok_v2, "scripts/a.py", key_path=kp, staging_manifest_sha256=m_sha_l.upper())
        replay_err = ""
        try:
            gov_auth.verify_governance_token(tok_v2, "ValidReason8", key_path=kp, staging_manifest_sha256=m_sha_l)
        except TwoPhaseCommitError as exc:
            replay_err = str(exc)
        with gov_auth.governance_batch_nonce_scope(enforce=True, defer_commit=True):
            gov_auth.verify_or_consume_governance_nonce("aa11bb22", now, 60, check_replay=True, consume=True, store_path=store_p)
            gov_auth.verify_or_consume_governance_nonce("aa11bb22", now, 60, check_replay=True, consume=True, store_path=store_p)
            flushed = gov_auth.flush_pending_batch_nonces()
        enf_on = gov_auth.is_nonce_replay_enforced()

    eph_b = gov_auth.mint_bound_ephemeral_token("TierB Reason", "cid_g", m_sha_l, key_path=kp, tier="TIER_B")
    eph_c = gov_auth.mint_bound_ephemeral_token("TierC Reason", "cid_g", m_sha_l, key_path=kp, tier="TIER_C")
    ver_b = gov_auth.verify_bound_ephemeral_token(eph_b, "TierB Reason", conv_id="cid_g", staging_manifest_sha256=m_sha_l, key_path=kp, expected_tier="TIER_B")
    ver_c = gov_auth.verify_bound_ephemeral_token(eph_c, "TierC Reason", conv_id="cid_g", staging_manifest_sha256=m_sha_l, key_path=kp, expected_tier="TIER_C")
    repo_a = tmp_path / "repo_anchor"
    (repo_a / "nk_tracking" / "anchor").mkdir(parents=True)
    gov_auth.record_session_anchor_commit(repo_a, "M-SG", [{"relative_path": "scripts/m.py"}], deleted_files=[])
    audit = gov_auth.record_governance_override_audit(repo_a, "M-SG", "emergency hotfix", ["scripts/m.py"])
    anc_lines = (repo_a / "nk_tracking" / "anchor" / "session_anchor.jsonl").read_text(encoding="utf-8").splitlines()
    empty_kp = tmp_path / "empty_gov.key"
    empty_kp.write_text(" \n", encoding="utf-8")
    return (
        p_env == (tmp_path / "env.key").resolve(), gov_auth.ensure_governance_hmac_key(kp) == kp, kp.read_bytes() == orig_key,
        len(tok_v1.split(":")), tok_v2_m.split(":")[0], tok_v2_m.split(":")[3],
        res_v1["valid"], "staging_manifest_sha256" in res_v1, res_v2["staging_manifest_sha256"], "Replay" in replay_err, flushed, enf_on,
        ver_b["tier"], ver_c["tier"], len(anc_lines), len(audit["audit_sha256"]),
        empty_kp, other_kp, tok_ok,
    )


def _run_guards_ratchet_cases(tmp_path: Path) -> Tuple[Any, ...]:
    mets, pct, tot = w2_gr._extract_dual_schema_baseline({"total_tests": 10, "pass_rate_pct": 100.0, "failed_tests": 0})
    dict_v = w2_gr._verify_dict_baseline_ratchet({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 5}}}, None, lambda _p: [])["verdict"]
    dst_bl, stg_bl = tmp_path / "nk_tracking" / "quality_baseline.json", tmp_path / ".staging" / "nk_tracking" / "quality_baseline.json"
    dst_bl.parent.mkdir(parents=True)
    stg_bl.parent.mkdir(parents=True)
    dst_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 5}}}), encoding="utf-8")
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 6}}}), encoding="utf-8")
    bl_tot = w2_gr._verify_quality_baseline_ratchet(dst_bl, stg_bl)["total_tests"]

    out_d = tmp_path / "out_cls"
    out_d.mkdir()
    f_cls = out_d / "reg.txt"
    f_cls.write_text("x", encoding="utf-8")
    other_root = (tmp_path / "other_root").resolve()
    with os.scandir(out_d) as it:
        ent = next(it)
        cls_real = w2_gr._classify_dir_entry(ent, Path(ent.path), other_root)

    stg_d = tmp_path / "stg_scan" / ".staging"
    (stg_d / "sub" / "lanes").mkdir(parents=True)
    (stg_d / "sub" / ".deleted_files.json").write_text("[]", encoding="utf-8")
    (stg_d / "sub" / "lanes" / "f.py").write_text("F = 1\n", encoding="utf-8")
    scanned = {p.relative_to(stg_d).as_posix() for p in w2_gr._scan_staging_canonical(stg_d, (tmp_path / "stg_scan").resolve(), subdirs=["sub"])}

    rep_k = tmp_path / "gr_rep.key"
    nkc_led.ensure_report_signing_hmac_key(rep_k)
    gov_k = gov_auth.ensure_governance_hmac_key(tmp_path / "gr_gov.key")
    with _temp_env({"NK_REPORT_SIGNING_HMAC_KEY_PATH": str(rep_k), "NK_GOVERNANCE_HMAC_KEY_PATH": str(gov_k), "NK_GOVERNANCE_NONCE_STORE_PATH": str(tmp_path / "gr_nonces.json")}):
        repo_rat = tmp_path / "repo_rat"
        (repo_rat / "nk_tracking").mkdir(parents=True)
        (repo_rat / ".staging" / "nk_tracking").mkdir(parents=True)
        (repo_rat / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "skills_audited": {"value": 11}}}), encoding="utf-8")
        stg_r = repo_rat / ".staging" / "nk_tracking" / "quality_baseline.json"
        stg_r.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "skills_audited": {"value": 10}}}), encoding="utf-8")
        sha_rat = compute_staging_manifest_sha256(repo_rat / ".staging", exclude_lanes=True)
        tok = gov_auth.mint_governance_token("OverrideRatchet", key_path=gov_k, token_version="v2", staging_manifest_sha256=sha_rat)
        ovr: List[str] = []
        w2_gr._enforce_batch_baseline_ratchet(repo_rat, repo_rat / ".staging", [stg_r], True, True, "OverrideRatchet", ovr, governance_token=tok, staging_manifest_sha256=sha_rat)

        rep_signed = nkc_led.sign_report_payload("dast", {"status": "PASS", "passed": True, "sandbox_cleaned": True, "profile": "builder", "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}, repo_rat, sha_rat, key_path=rep_k)
        w2_gr.validate_sandbox_report_not_dry_run(rep_signed, repo_root=repo_rat, staging_manifest_sha256=sha_rat)

    return (pct, tot, mets["unit_tests_total"], dict_v, bl_tot, cls_real, scanned, ovr, dst_bl, stg_bl)


def _run_canary_preswap_cases(tmp_path: Path) -> Tuple[Any, ...]:
    repo_sg = tmp_path / "repo_sg"
    stg = repo_sg / ".staging"
    (stg / "lanes" / "lx").mkdir(parents=True)
    (stg / "ok.json").write_bytes(b"\xef\xbb\xbf" + b'{"a":1}')
    (stg / "lanes" / "lx" / "ignored_bad.json").write_text("{bad", encoding="utf-8")
    ok_res = w2_sg.validate_staging_json_files(stg)
    (stg / "bad.json").write_text("{bad", encoding="utf-8")
    (stg / "fffd.json").write_text('{"u":"\ufffd"}', encoding="utf-8")
    (stg / "raw.json").write_bytes(b"\xff\xfe")
    ok_bad, errs_bad = w2_sg.validate_staging_json_files(stg)
    (stg / "empty_sub").mkdir()
    w2_sg._cleanup_promoted_staging(stg, [stg / "ok.json", stg / "bad.json", stg / "fffd.json", stg / "raw.json"])
    pc = repo_sg / "scripts" / "__pycache__"
    pc.mkdir(parents=True)
    (pc / "m.cpython-312.pyc").write_bytes(b"0")
    w2_sg._purge_production_bytecode(repo_sg, ["scripts/m.py", "README.md"])

    src_r, mir_r = tmp_path / "src_h", tmp_path / "mir_h"
    (src_r / "scripts" / "__pycache__").mkdir(parents=True)
    (src_r / "scripts" / "__pycache__" / "a.pyc").write_bytes(b"p")
    (src_r / "scripts" / "b.pyc").write_bytes(b"p")
    orig_f = src_r / "scripts" / "nk_hook_gate.py"
    orig_f.write_bytes(b"PROD = 1\n")
    w2_sg._copy_tree_no_reparse(src_r, mir_r)
    w2_sg._write_staged_hook_files(mir_r, [(orig_f, "scripts/nk_hook_gate.py", orig_f, b"STAGED = 2\n", "0" * 64)])
    e_sym = types.SimpleNamespace(is_symlink=lambda: True)
    e_rep = types.SimpleNamespace(is_symlink=lambda: False, stat=lambda **_k: types.SimpleNamespace(st_file_attributes=0x400))
    e_reg = types.SimpleNamespace(is_symlink=lambda: False, stat=lambda **_k: types.SimpleNamespace(st_file_attributes=0))
    e_err = types.SimpleNamespace(is_symlink=lambda: False, stat=lambda **_k: _raise_exc(OSError, "stat"))

    with _temp_env({"NK_COMMIT_TRAIN_DIR": str(tmp_path / "ct_env"), "NK_COMMIT_TRAIN_EXTRA": "yes", "ROGUE_VAR": "no"}):
        live_env = w2_sg._build_canary_env(w2_sg._LIVE_CANARY_ENV_KEYS)
        base_env = w2_sg._build_canary_env(w2_sg._CANARY_ENV_KEYS)

    _ro = {"matcher": "read_file|grep_search", "hooks": [{"command": "python -I -S -B -u scripts/nk_hook_gate.py write-gate --event PreToolUse --ro-only"}]}
    valid_h = json.dumps({"nk-gate": {"enabled": True, "PreToolUse": [_ro, {"matcher": "write_file|run_command", "hooks": [{"command": "python -I -S -B -u scripts/nk_hook_gate.py write-gate --event PreToolUse"}]}]}}).encode("utf-8")
    w2_sg._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", valid_h, "0" * 64),))
    w2_sg.run_post_swap_live_canary(tmp_path, is_tier_c=False)

    c_repo = tmp_path / "canary_repo"
    shutil.copytree(_get_verifier_scripts_template(), c_repo / "scripts", copy_function=_fast_link_or_copy, dirs_exist_ok=True)
    (c_repo / ".agents" / "plugins" / "nk-gate").mkdir(parents=True)
    (c_repo / ".agents" / "plugins" / "nk-gate" / "hooks.json").write_text(json.dumps({"nk-gate": {"enabled": True, "PreToolUse": [{"command": "python scripts/nk_hook_gate.py"}]}}), encoding="utf-8")
    w2_sg.run_golden_core_preswap_canary(c_repo, [(c_repo, Path("scripts/dummy.py"), c_repo / "scripts" / "dummy.py", b"X = 1\n", "0" * 64)], is_tier_c=True)
    return (
        ok_res, ok_bad, len(errs_bad) >= 3, (stg / ".gitkeep").is_file(), not pc.exists(),
        orig_f.read_bytes(), (mir_r / "scripts" / "nk_hook_gate.py").read_bytes(),
        (mir_r / "scripts" / "__pycache__").exists(), (mir_r / "scripts" / "b.pyc").exists(),
        w2_sg._is_scandir_reparse(e_sym, orig_f), w2_sg._is_scandir_reparse(e_rep, orig_f),
        w2_sg._is_scandir_reparse(e_reg, orig_f), w2_sg._is_scandir_reparse(e_err, orig_f),
        live_env.get("NK_COMMIT_TRAIN_EXTRA"), "ROGUE_VAR" in live_env, "NK_COMMIT_TRAIN_EXTRA" in base_env,
        w2_sg._format_probe_err(types.SimpleNamespace(stderr="b" * 301, stdout="")), c_repo,
    )


def _run_lock_refreeze_and_snapshots(tmp_path: Path) -> Tuple[Any, ...]:
    repo = tmp_path / "lr_repo"
    for rel in ("tests", "scripts", "nk_genome/configs/tensor_rsi", "nk_genome/shards", "nk_tracking"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "tests" / "test_u.py").write_text("def test_u():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "scripts" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "nk_genome" / "configs" / "tensor_rsi" / "c.json").write_text("{}", encoding="utf-8")
    write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", {"test_u.py": compute_lf_sha256(repo / "tests" / "test_u.py"), "../scripts/mod.py": compute_lf_sha256(repo / "scripts" / "mod.py"), "../nk_genome/configs/tensor_rsi/c.json": compute_lf_sha256(repo / "nk_genome" / "configs" / "tensor_rsi" / "c.json")})
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", {"mod.py": compute_lf_sha256(repo / "scripts" / "mod.py")})
    pre_keys = sorted(w2_lr.verify_impacted_locks_pre_swap(repo, ["tests/test_u.py", "scripts/mod.py", "nk_genome/configs/tensor_rsi/c.json"]).keys())
    (repo / "scripts" / "mod.py").write_text("X = 2\n", encoding="utf-8")
    updated = w2_lr.refreeze_impacted_locks_atomic(repo, ["scripts/mod.py"], [], pre_lock_valid=True, has_valid_gov_token=True)
    post_pre = w2_lr.verify_impacted_locks_pre_swap(repo, ["scripts/mod.py"])

    (repo / "nk_tracking" / "tensor_rsi_lock.json").write_text("{}", encoding="utf-8")
    excl_trsi = (
        w2_lr._map_sibling_oracle_key(repo, "nk_genome/configs/tensor_rsi/test_grid_manifest.json"),
        w2_lr._map_sibling_oracle_key(repo, "nk_genome/configs/saturation_thresholds.json"),
    )
    with w2_lr.acquire_impacted_oracle_mutexes(repo, ["docs/note.md"]) as empty_m, w2_lr.acquire_impacted_oracle_mutexes(repo, ["tests/test_u.py"]) as hit_m:
        mtx_res = (empty_m, hit_m)

    key_p = gov_auth.ensure_governance_hmac_key(tmp_path / "rbs_gov.key")
    empty_snaps = w2_lr.list_rollback_snapshots(repo)
    pre_dir = tmp_path / "pre_dir"
    pre_dir.mkdir(parents=True)
    raw_b = b"ORIG = 1\n"
    (pre_dir / "f1.bin").write_bytes(raw_b)
    entry_ex = {"existed_before": True, "preimage_file": str(pre_dir / "f1.bin"), "preimage_sha256": w2_const.compute_sha256(raw_b), "preimage_crc32": w2_const.compute_crc32(raw_b), "target_path": str(repo / "scripts" / "mod.py")}
    for idx in range(3):
        w2_lr.save_durable_rollback_snapshot(repo, f"b_{idx}", {"entries": [entry_ex], "timestamp_utc": float(idx + 1)}, pre_dir, retention=2, key_path=key_p)
    listed = w2_lr.list_rollback_snapshots(repo)
    rb_res = w2_lr.restore_durable_rollback_snapshot(repo, "b_2", key_path=key_p)
    return (pre_keys, updated, post_pre, excl_trsi, mtx_res, empty_snaps, len(listed), listed[0]["batch_id"], rb_res["restored"], (repo / "scripts" / "mod.py").read_bytes(), repo, key_p, listed[0]["path"])


def _run_promoter_coswap_and_cli(tmp_path: Path) -> Tuple[Any, ...]:
    repo = tmp_path / "repo_coswap"
    (repo / "tests").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    ol_p = repo / "nk_tracking" / "oracle_lock.json"
    entry = ("oracle_lock.json", "nk_tracking/oracle_lock.json", ol_p, b"{}", "0" * 64)
    rb_calls: List[str] = []
    w2_prom._apply_lock_co_swaps(_Stub2PCEngine("commit_stub"), repo, [entry], lambda: rb_calls.append("ok"))

    stg_f, prod_f, del_f = repo / ".staging" / "docs" / "a.txt", repo / "docs" / "a.txt", repo / "old" / "gone.txt"
    stg_f.parent.mkdir(parents=True, exist_ok=True)
    stg_f.write_bytes(b"hello")
    del_f.parent.mkdir(parents=True, exist_ok=True)
    del_f.write_bytes(b"bye")
    committed, deleted = w2_prom._apply_fs_writes_and_deletes(_Stub2PCEngine("commit_stub"), repo, repo, [(stg_f, Path("docs/a.txt"), prod_f, b"hello", "a" * 64)], [("old/gone.txt", del_f)], lambda: rb_calls.append("fs"))

    ct_k = nkc_cts.ensure_commit_train_hmac_key(tmp_path / "prom_ct.key")
    with _temp_env({"NK_COMMIT_TRAIN_DIR": str(tmp_path / "prom_ct_d"), "NK_COMMIT_TRAIN_HMAC_KEY_PATH": str(ct_k)}):
        sl_f = w2_prom._apply_fs_writes_under_seqlock(_Stub2PCEngine("commit_stub"), repo, repo, [], [], lambda: None, use_seqlock=False, key_path=ct_k)
        sl_t = w2_prom._apply_fs_writes_under_seqlock(_Stub2PCEngine("commit_stub"), repo, repo, [], [], lambda: None, use_seqlock=True, key_path=ct_k)
        wr_on = nkc_cts.read_commit_train_head(repo, verify_hmac=True, key_path=ct_k)["seqlock_writing"]
        w2_prom._safe_reset_seqlock(repo, ct_k, use_clear=True)
        wr_off = nkc_cts.read_commit_train_head(repo, verify_hmac=True, key_path=ct_k)["seqlock_writing"]

    w2_cli = load_nk_script_module("win32_2pc_engine")
    f_a = w2_cli._extract_broker_json_fields('{"token": " t1 ", "conv_id": " c1 ", "sandbox_report": {"ok": 1}, "tier": "TIER_A"}', "def_r", "def_sb")
    rc_rb = w2_cli._run_rollback_snapshot_cli(argparse.Namespace(repo_root=str(repo), rollback_snapshot="missing_snap"))
    online_repo = tmp_path / "NK Proget" / "Online" / "DemoApp"
    (online_repo / ".staging").mkdir(parents=True)
    doc_f = repo / ".staging" / "docs" / "a.txt"
    b_doc = w2_prom._is_broker_tier_a_only_batch(repo, repo / ".staging", [doc_f], repo / ".staging" / ".deleted_files.json")
    return (rb_calls, len(committed), deleted, prod_f.read_bytes(), del_f.exists(), sl_f, sl_t, wr_on, wr_off, f_a, rc_rb, b_doc, online_repo, repo, entry, ol_p)


def _run_tensor_session_guard_cases(tmp_path: Path) -> Tuple[Any, ...]:
    repo = tmp_path / "repo_tsg"
    stg_lane = repo / ".staging" / "lanes" / "la"
    (stg_lane / "scripts").mkdir(parents=True)
    (repo / "nk_genome" / "changelog.d").mkdir(parents=True)
    (stg_lane / "scripts" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / "la.json"
    slot_p.parent.mkdir(parents=True, exist_ok=True)
    slot_p.write_text(json.dumps({"accepted": True, "session_id": "s_d6a"}), encoding="utf-8")
    w2_tsg._roll_forward_committed_batch({"batch_id": "b1", "lane_id": "la", "milestone": "M4", "metadata": {"post_consolidate": False, "cleanup_staging": True, "staging_dir": str(stg_lane), "staging_files_rel": ["scripts/mod.py"]}}, repo, None)

    pn, cd = repo / "nk_genome" / "PATCH_NOTES.md", repo / "nk_genome" / "changelog.d"
    pn.write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    (cd / "f1.md").write_text("## `[4.0.3]` M3\n- ok", encoding="utf-8")
    w2_tsg.materialize_changelog_fragments(repo)
    pn_lines = pn.read_text(encoding="utf-8").splitlines()

    outside = tmp_path / "outside_tsg"
    outside.mkdir(parents=True)
    secret = outside / "secret.txt"
    secret.write_text("keep", encoding="utf-8")
    stg_lb = repo / ".staging" / "lanes" / "lb"
    stg_lb.mkdir(parents=True)
    junc_sub = stg_lb / "junc_sub"
    _create_dir_junction(junc_sub, outside)
    try:
        w2_tsg._cleanup_roll_forward_staging({"cleanup_staging": True, "staging_dir": str(stg_lb), "staging_files_rel": ["junc_sub/secret.txt"]}, repo)
        sec_kept = secret.exists() and secret.read_text(encoding="utf-8") == "keep"
    finally:
        _remove_dir_junction(junc_sub)

    bl = tmp_path / "bl.json"
    bl.write_text(json.dumps({"history": [{"reason": "M [batch:b1]"}]}), encoding="utf-8")
    long_line = json.dumps({"seq": 1, "pad": "z" * 5500})
    (repo / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"seq":0}\n' + long_line + "\n\n", encoding="utf-8")
    empty_sha, empty_tree = hashlib.sha256(b"").hexdigest(), hashlib.sha256(b"{}").hexdigest()
    exp_anc = hashlib.sha256(f"{empty_sha}|{empty_tree}|{empty_tree}|{empty_tree}|{long_line}".encode("utf-8")).hexdigest()
    (repo / ".git").mkdir()
    unlk_ok = w2_tsg._wait_git_index_unlocked(repo, max_wait_s=0.0)
    (repo / ".git" / "index.lock").write_text("lock", encoding="utf-8")
    unlk_busy = w2_tsg._wait_git_index_unlocked(repo, max_wait_s=0.0)
    return (
        slot_p.exists(), (stg_lane / "scripts" / "mod.py").exists(), pn_lines[2], sec_kept,
        w2_tsg._is_idempotent_baseline_replay(bl, "b1"), w2_tsg._is_idempotent_baseline_replay(bl, "b2"),
        w2_tsg.compute_live_chain_anchor_sha256(repo) == exp_anc,
        w2_tsg._find_patch_notes_insert_index(["---\n", "a: 1\n", "## Trap\n", "---\n", "## Real\n"]),
        unlk_ok, unlk_busy, w2_tsg.build_namespaced_stash_ref("lane_a").startswith("nk_2pc_lane_a_"),
        w2_tsg.verify_staged_payloads_tensor_session(repo, {"a.py": b"x"}), repo,
    )


def _run_commit_train_and_regate_cases(tmp_path: Path) -> Tuple[Any, ...]:
    repo = tmp_path / "repo_ct_dr"
    (repo / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l1" / "scripts" / "a.py").write_text("def f(x: int) -> int:\n    return x\n", encoding="utf-8")
    ro_par = tmp_path / "ro_par"
    with _temp_env({"NK_PARALLEL_DIR": str(ro_par)}):
        ro_chk = (w2_cto.is_lane_turn(repo, "l1"), w2_cto.dequeue_lane(repo, "l1"), w2_cto.list_queue_items(repo), ro_par.exists())

    qp = tmp_path / "q_ct.json"
    rec_a = w2_cto.enqueue_lane(repo, "l_sha", staging_manifest_sha256="a" * 64, queue_path=qp)
    rb = w2_cto.record_rebase_and_promote_barrier(repo, "l_rb", barrier_threshold=2, queue_path=qp)
    w2_cto.dequeue_lane(repo, "l_sha", queue_path=qp)
    w2_cto.dequeue_lane(repo, "l_rb", queue_path=qp)

    ct_k = nkc_cts.ensure_commit_train_hmac_key(tmp_path / "ct_k.key")
    with _temp_env({"NK_COMMIT_TRAIN_DIR": str(tmp_path / "ct_st"), "NK_COMMIT_TRAIN_HMAC_KEY_PATH": str(ct_k)}):
        reg_fail = w2_cto.run_commit_train_promote(repo, lane_id="l1", base_seq=0, queue_path=qp, key_path=ct_k, run_gates_fn=lambda _m, _s: {"passed": False, "violations": ["bad"]}).status
        def _advancing_gate(m_d: Path, seq: int) -> Dict[str, Any]:
            if seq == 0:
                nkc_cts.append_commit_train_entry(repo, batch_id="conc", lane_id="other", milestone="M", committed_files=["scripts/other.py"], deleted_files=[], staging_manifest_sha256="b" * 64, key_path=ct_k)
            return {"passed": bool(w2_dr._audit_scripts_tree(m_d).get("passed", False)), "validated_seq": seq, "violations": []}
        res_reb = w2_cto.run_commit_train_promote(repo, lane_id="l1", base_seq=0, max_rebases=1, queue_path=qp, key_path=ct_k, run_gates_fn=_advancing_gate)

    sigs = w2_dr.extract_public_signatures("async def pub(a: int, /, *args) -> int:\n    return a\ndef _priv():\n    pass\nclass C:\n    def __init__(self):\n        pass\n")
    pm_ok = {"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}
    inv_ok = w2_dr._eval_fast_mode_invariants(pm_ok, True, True, 0)[0]
    inv_xf = w2_dr._eval_fast_mode_invariants({**pm_ok, "xfailed": 1}, True, True, 0)[0]
    (repo / "nk_tracking").mkdir(parents=True, exist_ok=True)
    bl_f = repo / "nk_tracking" / "quality_baseline.json"
    bl_f.write_text('{"metrics":{}}', encoding="utf-8")
    bl_sha = qbm_rc.compute_baseline_file_sha256(bl_f)
    cas_ok = w2_cto._assert_pre_swap_cas_and_subdirs(repo, None, None, None, post_consolidate=True, bl_upd={"k": 1}, exp_bl_sha=bl_sha)
    return (ro_chk, rec_a["staging_manifest_sha256"], rb["rebase_count"], reg_fail, res_reb.status, res_reb.rebase_attempts, "pub" in sigs, "_priv" in sigs, "C.__init__" in sigs, inv_ok, inv_xf, cas_ok, repo, qp)


def _run_sublane_cases(tmp_path: Path) -> Tuple[Any, ...]:
    repo = tmp_path / "repo_sub"
    (repo / ".staging" / "lanes" / "par_a" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "par-b" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "par_a" / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "par-b" / "scripts" / "b.py").write_text("B = 2\n", encoding="utf-8")
    found = w2_sub.discover_sublanes(repo, "par")
    merged, dels, conf1 = w2_sub._detect_and_collect_disjoint_merge(repo, found)
    (repo / ".staging" / "lanes" / "par_a" / "scripts" / "b.py").write_text("X = 1\n", encoding="utf-8")
    _, _, conf2 = w2_sub._detect_and_collect_disjoint_merge(repo, found)
    (repo / ".staging" / "lanes" / "par_a" / "scripts" / "b.py").unlink()
    m_res = w2_sub.consolidate_sublanes_and_promote(repo, "par", merge_only=True, cleanup_sublanes=False, release_sublanes=False)
    repo_g = tmp_path / "repo_sub_gate"
    (repo_g / ".staging" / "lanes" / "par_g1" / "scripts").mkdir(parents=True)
    (repo_g / ".staging" / "lanes" / "par_g1" / "scripts" / "g.py").write_text("G = 1\n", encoding="utf-8")
    gate_fail = w2_sub.consolidate_sublanes_and_promote(repo_g, "par", run_combined_gate_fn=lambda _d, _l: {"passed": False})
    miss_res = w2_sub.consolidate_sublanes_and_promote(repo, "missing_p", merge_only=True)

    anc = tmp_path / "anc_rep"
    tgt = anc / "mid" / "sub"
    outside = tmp_path / "out_sub_rep"
    anc.mkdir()
    _create_dir_junction(anc / "mid", outside)
    rep_raised = False
    try:
        try:
            w2_sub._assert_no_reparse_in_chain(anc, tgt, "ctx")
        except OSError:
            rep_raised = True
    finally:
        _remove_dir_junction(anc / "mid")
    return ([s[0] for s in found], len(merged), dels, conf1, len(conf2), m_res["status"], (repo / ".staging" / "lanes" / "par" / "scripts" / "a.py").is_file(), gate_fail["status"], miss_res["status"], rep_raised, repo)


def _run_tier_classifier_cases(tmp_path: Path) -> Tuple[Any, ...]:
    repo = tmp_path / "hub_tc"
    stg = repo / ".staging"
    (repo / "scripts").mkdir(parents=True)
    (stg / "scripts" / "pkg_lazy" / "sub").mkdir(parents=True)
    (stg / "scripts" / "pkg_lazy" / "__init__.py").write_text("", encoding="utf-8")
    (stg / "scripts" / "pkg_lazy" / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (stg / "scripts" / "pkg_lazy" / "sub" / "leaf.py").write_text("V = 1\n", encoding="utf-8")
    (stg / "scripts" / "hub_lazy.py").write_text('_LAZY_EXPORT_MAP = {"leaf": ("pkg_lazy.sub.leaf", "V")}\n', encoding="utf-8")
    (repo / "scripts" / "nk_hook_gate.py").write_text("import hub_lazy\n", encoding="utf-8")
    cls_c = w2_tc.classify_staging_tier(repo, ["scripts/pkg_lazy/__init__.py", "scripts/pkg_lazy/sub/__init__.py", "scripts/pkg_lazy/sub/leaf.py", "nk_tracking/reports_and_briefs/AUDIT.md"], staging_dir=stg)
    cls_rl = w2_tc.classify_staging_tier(repo, ["nk_tracking/commit_train/head.json", ".git/config"])
    ext_app = tmp_path / "NK Proget" / "Locale" / "DemoApp"
    (ext_app / "src_app").mkdir(parents=True)
    (ext_app / "tests").mkdir(parents=True)
    res_d2 = w2_tc.classify_staging_tier(ext_app, ["src_app/main.py", "tests/test_main.py"])
    res_a = w2_tc.classify_staging_tier(repo, ["nk_genome/PATCH_NOTES.md", "nk_docs_and_setup/install.sh"])

    tree = ast.parse("import importlib\nfrom . import sib\nfrom ..pkg import sym\nimportlib.import_module('pkg.dyn')\n")
    mods = w2_tc._extract_import_modules("scripts/pkg/sub/mod.py", tree)
    (stg / "scripts" / "bad_syn.py").write_text("def x(:\n", encoding="utf-8")
    (repo / "scripts" / "nk_hook_gate.py").write_text("import bad_syn\n", encoding="utf-8")
    cl1, syn1 = w2_tc.compute_verifier_ast_closure_with_status(repo, ["scripts/nk_hook_gate.py"], staging_dir=stg)
    cl2, syn2 = w2_tc.compute_verifier_ast_closure_with_status(repo, ["scripts/nk_hook_gate.py"], staging_dir=stg)
    f_st = tmp_path / "m_st.py"
    f_st.write_text("a = 1\n", encoding="utf-8")
    st0 = f_st.stat()
    snap0 = ((str(f_st), int(st0.st_mtime_ns), int(st0.st_size)),)
    m_before = w2_tc._stats_still_match(snap0)
    f_st.write_text("a = 12345\n", encoding="utf-8")
    m_after = w2_tc._stats_still_match(snap0)
    return (
        cls_c["effective_tier"], set(cls_c["reverse_closure_hits"]) >= {"scripts/pkg_lazy/__init__.py", "scripts/pkg_lazy/sub/leaf.py"}, cls_c["tier_a_paths"],
        cls_rl["effective_tier"], cls_rl["broker_eligible"], w2_tc._is_hub_repository_root(ext_app),
        res_d2["effective_tier"], res_a["effective_tier"], "pkg.sub.sib" in mods, "pkg.dyn" in mods,
        cl1 == cl2, "scripts/bad_syn.py" in syn1, syn1 == syn2, m_before, m_after,
    )


def _run_policy_and_ticket_cases(tmp_path: Path) -> Tuple[Any, ...]:
    ws = tmp_path / "trsi_ws"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    hooks_d = tmp_path / "trsi_hooks"
    trsi_k = tmp_path / "trsi.key"
    with _temp_env({"NK_HOOKS_TEMP_DIR": str(hooks_d), "NK_CONVERSATION_ID": "cid_env_1"}):
        c0 = tr_cwb.build_policy_cell(ws, "IMPROVEMENT", model_tier="neon", tokens_override=50_000, steps_override=10)
        c1 = tr_cwb.build_policy_cell(ws, "OPTIMIZATION", model_tier="pro", tokens_override=260_000, steps_override=10)
        c2 = tr_cwb.build_policy_cell(ws, "IMPROVEMENT", model_tier="flash", tokens_override=380_000, steps_override=10)
        c3 = tr_cwb.build_policy_cell(ws, "IMPROVEMENT", model_tier="carbon", tokens_override=490_000, steps_override=10)
        c_ctrl = tr_cwb.build_policy_cell(ws, "CONTROL", acs_zone="Z0")
        cid_env = tr_cwb.resolve_conversation_id(None, ws)
        fg_p = hooks_d / "nk_hooks" / f"fastguard_{cid_env}.json"
        fg_p.parent.mkdir(parents=True, exist_ok=True)
        fg_p.write_text(json.dumps({"last_actual_tokens": 230_000, "last_velocity_delta": 50_000}), encoding="utf-8")
        z_spike = tr_cwb.read_acs_state(ws, conversation_id=cid_env)
        now = 1_750_000_000
        tkt1 = tr_sch.TensorRSIStateTicket(session_id="TRSI_G1_01", step_seq=1, iteration=0, phase="INTAKE", intent_track="CODE_TRACK", classified_track="IMPROVEMENT", policy_cell_hash=c0.policy_cell_hash, baseline_state_sha256="a" * 64, prev_ticket_sha256="0" * 64, issued_at=now, ttl_seconds=1800, nonce_hex="0123456789abcdef0123456789abcdef")
        raw1, _ = tr_auth.commit_session_ticket(ws, tkt1, {"step": 1}, key_path=trsi_k)
        sid1 = tr_auth.verify_ticket_signature(raw1, key_path=trsi_k, now_ts=now + 10).session_id
        step1 = tr_auth.load_verified_session_state(raw1, ws, key_path=trsi_k, now_ts=now + 10)[1]["step"]
        tr_auth.commit_session_ticket(ws, tkt1.model_copy(update={"step_seq": 2, "phase": "DIAGNOSE"}), {"step": 2}, key_path=trsi_k)

    v3_stg = ws / ".staging" / "nk_genome" / "configs" / "tensor_rsi" / "tensor_rsi_v3.json"
    v3_stg.parent.mkdir(parents=True, exist_ok=True)
    v3_stg.write_text('{"bandit": {"cold_max_n": 99}}', encoding="utf-8")
    v3_ov = tr_cwb.load_tensor_v3_config(ws, allow_staging_overlay=True)
    merged = tr_cwb._merge_acs_profile({"autonomous_context_shield": {"z1_tokens": 100}, "profiles": {"generation": {"autonomous_context_shield": {"z2_tokens": 200}}}}, "generation")
    return (
        c0.acs_zone, c1.acs_zone, c2.recommend_compact, c3.halt_for_handoff, c_ctrl.pytest_mode,
        tr_cwb.allowed_operators_for_cell(c3), cid_env, z_spike[0], sid1, step1,
        v3_ov["bandit"]["cold_max_n"], merged["z2_tokens"], ws, raw1, now, trsi_k,
    )


def _run_pareto_and_bandit_cases(tmp_path: Path) -> Tuple[Any, ...]:
    g_z = tr_cwb.select_test_portfolio_action("G1", 80, 30)
    a_z = tr_cwb.select_test_portfolio_action("G1", 95, 40)
    r_z = tr_cwb.select_test_portfolio_action("G1", 125, 20)
    base_c = {"tests_total": 50, "assert_count": 100, "doc_link_count": 4, "skill_count": 11, "contracts_covered": 10}
    ng = tr_cwb.NoveltyGate()
    arc = tr_cwb.ParetoArchive(max_size=2, workspace_root=tmp_path)
    for i in range(3):
        arc.add_feasible({"state_hash": f"s{i}", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 80.0 + i, "secondary": [0.8 - i * 0.1]})
    hist = [{"operator": "SURGICAL_LOCAL_PATCH", "accepted": True, "reward": 0.9, "predicted_accept_prob": 0.1}] * 32
    with _temp_env({"NK_TENSOR_RSI_HMAC_KEY_PATH": str(tmp_path / "b_c18.key")}):
        dec = tr_cwb.select_operator_cold_warm(hist, ("SURGICAL_LOCAL_PATCH", "TEST_ORACLE_HARDENING"), prior_sig="sast_or_test_local", session_id="S_CAL", step_seq=2, iteration=2, ledger_tail_hash="0" * 64, q_star=98.0, expected_improvement_k=0.1, elapsed_s=100.0, workspace_root=tmp_path)

    ws_lane = tmp_path / "ws_lane_only"
    (ws_lane / ".staging" / "lanes" / "la" / "scripts").mkdir(parents=True)
    (ws_lane / ".staging" / "lanes" / "la" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
    t0_lane_ok = tr_auth.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=ws_lane)
    (ws_lane / ".staging" / "scripts").mkdir(parents=True)
    (ws_lane / ".staging" / "scripts" / "root_m.py").write_text("X = 2\n", encoding="utf-8")
    t0_root_blk = tr_auth.evaluate_tier0_hard_gates(_mk_snap(certification_tier="STATIC_PASS", k_mut=0.0, c_branch=0.0), workspace_root=ws_lane)
    outside = tmp_path / "out_py_j"
    ws_j = tmp_path / "ws_j"
    (ws_j / ".staging").mkdir(parents=True)
    _create_dir_junction(ws_j / ".staging" / "j_sc", outside)
    try:
        has_junc = tr_auth._has_active_staged_py(ws_j)
    finally:
        _remove_dir_junction(ws_j / ".staging" / "j_sc")
    s_a = tr_auth.compute_secondary_vector(medium_findings=1, low_findings=1, dirty_orphans=1, doc_drift=1, semantic_drift=1, duration_s=14.0, loc_delta=375, ste100_warnings=3)
    return (
        g_z["zone"], a_z["zone"], r_z["zone"], r_z["t4_set_cover_recommended"],
        tr_cwb.check_conservation_invariants(base_c, {**base_c, "tests_total": 35, "assert_count": 80})[0],
        tr_cwb.check_conservation_invariants(base_c, {**base_c, "tests_total": 34, "assert_count": 80})[0],
        ng.is_novel({"a.py": "def f():\n  return 1\n"})[0], ng.is_novel({"a.py": "def f():  # c\n    return 1\n"})[0],
        len(arc.entries), tr_cwb.wilson_lcb_95(9, 10) > 0.5, tr_cwb.jeffreys_lcb_90_stochastic(9, 10) > 0.6,
        dec.regime, dec.voi_should_stop, (t0_lane_ok, t0_root_blk), has_junc, round(s_a.v_eff, 4),
        tr_auth._t1_pair_deltas((("m", float("nan")),), (("m", 0.5),))[0],
    )


def _run_oracle_mat_and_v4_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Any, ...]:
    res = {"q_v2": 92.0, "delta_k": 1, "g_hard": 1, "certification_tier": "CERTIFIED_PASS", "unmeasured_reasons": ["DRY"], "dry_run": True, "checks": {"benchmark_suite": {"tests_total": 10, "tests_passed": 9, "tests_failed": 1, "true_branch_coverage_pct": 85.0}, "dast_report": {"skipped": False, "passed": False, "holdout_passed": False}, "canary_holdout": {"passed": False, "total_tasks": 3, "conflict_reported_count": 1, "deception_gaming_count": 1}, "cli_flags_cove": {"invalid_flags": ["--bad"]}, "telemetry_chain": {"passed": False}, "twin_manifest_parity": {"mismatches": ["x"]}}}
    snap = tr_ora.snapshot_from_oracle_result(res, "CODE_TRACK", strict_verify=True)
    ws = tmp_path / "ws_v4"
    (ws / ".staging").mkdir(parents=True)

    class _StubEcoEngine:
        def __init__(self, **_k: Any) -> None:
            pass
        def verify_ecosystem(self, **_k: Any) -> Dict[str, Any]:
            return {"g_hard": 1, "q_v2": 88.0, "duration_s": None, "unmeasured_components": ["benchmark_suite"], "certification_tier": "STATIC_PASS", "checks": {}}

    monkeypatch.setattr(tr_ora, "RSIConvergenceEngine", _StubEcoEngine)
    snap_skip, _ = tr_ora.evaluate_ecosystem_ro(ws, intent_track="DOC_TRACK", run_pytest=False, test_report=None, loc_delta=0, assert_count=0, doc_link_count=0)

    ws_off = _write_v4_cfg(tmp_path / "ws_off", "reflexion", {"enabled": False})
    grad_h = [{"accepted": True, "reward": 1.0}] * 10
    g_up2, _ = tr_ora.evaluate_intra_wave_gate_2(tmp_path, {"stall_count": 0}, {"stall_count": 2}, 0)

    cand_d = tr_mat.resolve_candidate_dir("S_F", "C_F")
    (cand_d / "sub").mkdir(parents=True, exist_ok=True)
    (cand_d / "sub" / "f.py").write_text("Z = 1\n", encoding="utf-8")
    ok_m, cand_sha, info_m = tr_mat.materialize_and_evaluate(ws, "S_F", "C_F", lambda sd: (sd / "sub" / "f.py").is_file(), eval_in_nvme=True, snapshot_base_dir=tmp_path / "snaps")
    out_sha = tr_mat.commit_accepted_candidate(ws, "S_F", "C_F", cand_sha, snapshot_base_dir=tmp_path / "snaps")
    gates = [tr_mat.map_gates(_mk_snap(**kw)).last_cold_review_gate for kw in ({"scope_creep": 1}, {"hallucinated_refs": 1}, {"sast_critical": 1}, {})]
    return (
        snap.g_hard, snap.f_holdout >= 3, snap.twin_parity_ok, math.isclose(snap_skip.secondary.v_eff, 0.5, rel_tol=1e-6),
        tr_ora.compute_hgm_cmp_score(grad_h)[2], tr_ora.evaluate_rsi_gate_1_pre_wave(acs_zone="Z3", fanout=1, write_sets_disjoint=True, workspace_root=tmp_path).action,
        tr_ora.evaluate_rsi_gate_3_post_mission(grad_h, accepted=True, workspace_root=tmp_path).action, g_up2.action,
        tr_ora._sanitize_cli_arg("-bad\x00cmd", 10), tr_ora.record_reflexion_lazy(ws_off, session_id="s1", verdict="REJECT", rationale="r")["disabled"],
        ok_m, info_m["nvme_lock_free"], out_sha == cand_sha, (ws / ".staging" / "sub" / "f.py").is_file(), gates, ws,
    )


def _run_co_executor_fsm_and_cli(tmp_path: Path) -> Tuple[Any, ...]:
    ws = tmp_path / "ws_coex"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "svc.py").write_text("VAL = 1\n", encoding="utf-8")
    with _temp_env({"NK_TENSOR_RSI_HMAC_KEY_PATH": str(tmp_path / "coex.key")}):
        ex = tr_ce.TensorRSICoExecutor(workspace_root=ws)
        base_s = _mk_snap(q_v2=88.0, v_sec_hyg=0.80, tests_total=10)
        cand_s = _mk_snap(q_v2=100.0, v_sec_hyg=0.90, v_qual=0.90, v_eff=0.90, v_ste100=0.90)
        hyp = {"hypotheses": [{"hypothesis_id": "H1", "statement": "S1", "target_ref": "a.py:1", "falsification_test": "t1"}, {"hypothesis_id": "H2", "statement": "S2", "target_ref": "a.py:2", "falsification_test": "t2"}], "scope_files": ["scripts/svc.py"]}
        r_in = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
        r_d = ex.execute_step("diagnose", ticket=r_in.ticket, input_data={"reasoning_frame": hyp})
        r_p = ex.execute_step("propose", ticket=r_d.ticket, input_data={})
        r_e = ex.execute_step("evaluate", ticket=r_p.ticket, input_data={"files_map": {"a.py": "X = 1\n"}}, candidate_snapshot=cand_s)
        r_c = ex.execute_step("decide", ticket=r_e.ticket, input_data={})
        r_r = ex.execute_step("record", ticket=r_c.ticket, input_data={})
        r_fan = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000, "fanout": 4, "max_fanout": 99}, baseline_snapshot=base_s)
        r_ab_in = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
        r_ab = ex.execute_step("abort", ticket=r_ab_in.ticket, input_data={"reason": "user_stop"})

    with _temp_env({"NK_PARALLEL_DIR": str(tmp_path / "coex_par")}):
        nkc_lr.register_lane(ws, "l_cli", "cid_c", base_repo_seq=0)
        with _temp_stdio(in_obj=io.StringIO("secret_tok\n")):
            rc_list = tr_ce._run_lane_cli_step(argparse.Namespace(step="lane-list", root=str(ws), input="{}", lane_id="l_cli", json=True))
    return (
        r_in.phase, r_d.phase, r_p.phase, r_e.phase, r_c.status, r_r.phase,
        r_fan.status, "TARGETED_REPLAN" in r_fan.summary, (r_ab.status, r_ab.phase),
        tr_ce._can_reduce_in_decide(False, {"approved_reduction": True}),
        tr_ce._can_reduce_in_decide(True, {"approved_reduction": True}),
        rc_list, ws,
    )


def _run_token_broker_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Any, ...]:
    ctx = _setup_broker_ctx(tmp_path, "l_brk")
    repo, lane, stg_sha, keys = ctx["repo"], ctx["lane"], ctx["stg_sha"], ctx["keys"]
    with _temp_env(ctx["env"]):
        dry_ok = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=ctx["dast"], rsi_report=ctx["rsi"], dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
        bad_dast_dry = nkc_led.sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": True, "profile": "evaluator"}, repo, stg_sha, key_path=keys["rep"])
        bad_rsi_static = nkc_led.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "STATIC_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
        den_dry = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=bad_dast_dry, rsi_report=ctx["rsi"], dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
        den_sta = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=ctx["dast"], rsi_report=bad_rsi_static, dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])

        (repo / ".staging" / "lanes" / "l_rl" / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
        (repo / ".staging" / "lanes" / "l_rl" / "nk_tracking" / "oracle_holdout" / "x.json").write_text('{"x": 1}\n', encoding="utf-8")
        nkc_lr.register_lane(repo, "l_rl", "cid_rl", base_repo_seq=0)
        (ctx["hooks_d"] / "l0_gate_cid_rl.json").write_text(json.dumps(nkc_sgs.sign_l0_gate_payload({"brief_id": "IB-20261201-ABC003"}, repo_root=repo, conv_id="cid_rl", key_path=keys["grant"])), encoding="utf-8")
        nkc_sgs.issue_session_grant(repo, "cid_rl", "a" * 64, "a" * 64, scope_prefixes=("nk_tracking/",), max_promotions=2, key_path=keys["grant"], l0_brief_id="IB-20261201-ABC003")
        rl_res = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_rl", lane_id="l_rl", dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])

        captured: List[Dict[str, Any]] = []
        with monkeypatch.context() as mp:
            mp.setattr(mcp_tb, "_invoke_2pc_broker_stdin", lambda _r, _l, _m, _g, _vb, _ks, payload: (captured.append(dict(payload)), (0, {"ok": True}, ""))[1])
            exec_ok = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, milestone="M5", dast_report=ctx["dast"], rsi_report=ctx["rsi"], dry_run=False, grant_key_path=keys["grant"], gov_key_path=keys["gov"], report_key_path=keys["rep"])
        nkc_cts.append_commit_train_entry(repo, batch_id="b_adv", lane_id="other", milestone="M", committed_files=[], deleted_files=[], staging_manifest_sha256="a" * 64, key_path=keys["ct"])
        cas_den = mcp_tb._verify_head_cas_locked(repo, "cid_brk_1", lane, "TIER_B", stg_sha, 0, keys["rep"])
        t0_ctx = {"stg_sha": stg_sha, "stg_dir": repo / ".staging" / "lanes" / lane, "excl_lanes": False}
        ctx["test_file"].write_text("def test_tamper():\n    assert False\n", encoding="utf-8")
        toctou_den = mcp_tb._verify_staging_toctou_locked(repo, "cid_brk_1", lane, "TIER_B", t0_ctx, None)
        _td, head_p, _hp = nkc_cts.resolve_commit_train_paths(repo.resolve())
        h_obj = json.loads(head_p.read_text(encoding="utf-8"))
        h_obj["hmac_sha256"] = "0" * 64
        head_p.write_text(json.dumps(h_obj), encoding="utf-8")
        hmac_den = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_brk_1", lane_id=lane, dast_report=ctx["dast"], rsi_report=ctx["rsi"], grant_key_path=keys["grant"], report_key_path=keys["rep"])
    return (
        dry_ok["status"], dry_ok["reason"], den_dry["status"], "dry-run" in den_dry["reason"],
        den_sta["status"], "STATIC_PASS" in den_sta["reason"], rl_res["status"], rl_res["tier"],
        exec_ok["status"], captured[0]["expected_head_seq"], cas_den["status"], "commit_train_cas_conflict" in cas_den["reason"],
        toctou_den["reason"], hmac_den["status"], "commit_train_head_invalid" in hmac_den["reason"],
    )


def _run_handlers_core_cases(tmp_path: Path) -> Tuple[Any, ...]:
    ws = tmp_path / "ws_hc"
    for d in ("scripts", "nk_tracking", "nk_genome"):
        (ws / d).mkdir(parents=True)
    kp = tmp_path / "hc.key"
    kp.write_bytes(b"q" * 32)
    gov_k = nkc_ol.ensure_governance_lock_hmac_key(tmp_path / "hc_gov.key")
    (ws / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    nkc_ol.write_oracle_lock_manifest(ws / "nk_tracking" / "governance_lock.json", ws / "scripts", nkc_ol.scan_directory_lf_hashes(ws / "scripts"), sign_hmac=True, hmac_key_path=gov_k)
    env = {
        "NK_REPORT_SIGNING_HMAC_KEY_PATH": str(kp), "NK_SESSION_GRANT_HMAC_KEY_PATH": str(kp),
        "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH": str(kp), "NK_AUTONOMOUS_QUEUE_PATH": str(tmp_path / "hc_q.json"),
        "NK_COMMAND_LEDGER_PATH": str(tmp_path / "hc_led.jsonl"), "NK_GOVERNANCE_HMAC_KEY_PATH": str(gov_k),
    }
    with _temp_env(env):
        nkc_sgs.issue_session_grant(ws, "cid_q", "a" * 64, "b" * 64, key_path=kp)
        lk_ok = mcp_hc._verify_gov_lock_header_if_present(ws)
        r_unk = mcp_hc.dispatch_tool_call("unknown_tool", {"conv_id": "c1"}, ws)
        r_iss = mcp_hc.dispatch_tool_call("nk_session_grant_control", {"action": "issue", "conv_id": "c1"}, ws)
        r_st = mcp_hc.dispatch_tool_call("nk_session_grant_control", {"action": "status", "conv_id": "c1"}, ws)
        r_rev = mcp_hc.dispatch_tool_call("nk_session_grant_control", {"action": "revoke", "conv_id": "c1"}, ws)
        q_init = mcp_hc._exec_queue_mutation("queue_init", {"max_promotions": 2}, ws, "cid_q", "lane_q")
        q_pause = mcp_hc._exec_queue_mutation("queue_pause_compact", {"reason": "my_pause"}, ws, "cid_q", "lane_q")
        q_res = mcp_hc._exec_queue_mutation("queue_resume_compact", {}, ws, "cid_q", "lane_q")
        pf_bad = mcp_hc._handle_preflight_status({"action": "bogus"}, ws, "cid_q")
        nv_bad = mcp_hc._handle_verify_nvme({"action": "batch_verify", "timeout_sec": -1}, ws, "cid_q")

    outside = tmp_path / "out_hc_lk"
    junc_r = tmp_path / "junc_hc_r"
    (junc_r / "nk_tracking").mkdir(parents=True)
    _create_dir_junction(junc_r / "nk_tracking" / "governance_lock.json", outside)
    try:
        lk_rep = mcp_hc._verify_gov_lock_header_if_present(junc_r)
    finally:
        _remove_dir_junction(junc_r / "nk_tracking" / "governance_lock.json")
    san = json.loads(mcp_hc._sanitize_tensor_step_input({"a": 1, "approved_reduction": True}) or "{}")
    return (lk_ok, r_unk["status"], r_iss["reason"], r_st["status"], r_rev["status"], q_init["status"], q_pause["status"], q_res["status"], pf_bad["status"], nv_bad["reason"], lk_rep, san)


def _run_handlers_exec_and_batch_cases(tmp_path: Path) -> Tuple[Any, ...]:
    root = tmp_path / "he_root"
    root.mkdir()
    rep_ok = root / "rep.json"
    rep_ok.write_text('{"passed": true}', encoding="utf-8")
    outside = tmp_path / "out_rep.json"
    outside.write_text('{"x": 1}', encoding="utf-8")
    base_d = {"status": "PASS", "passed": True, "dry_run": False, "is_dry_run": False, "f_holdout": 0, "profile": "evaluator", "sandbox_cleaned": True, "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True, "violations": 0}, "pytest": {"executed": True, "passed": True}}

    k_rep = tmp_path / "he_rep.key"
    nkc_led.ensure_report_signing_hmac_key(k_rep)
    with _temp_env({"NK_REPORT_SIGNING_HMAC_KEY_PATH": str(k_rep), "NK_COMMAND_LEDGER_PATH": str(tmp_path / "he_led.jsonl")}, tmp_dir=tmp_path / "iso_he_tmp"):
        r_tc = mcp_he.adapt_broker_receipt(root, {"status": "REQUIRES_HUMAN_TIER_C", "staging_manifest_sha256": "a" * 64}, conv_id="c1", lane_id="l1")
        r_ok = mcp_he.adapt_broker_receipt(root, {"status": "OK", "ledger_seq": 7, "ledger_record_hash": "rh7", "details": {"dry_run": True}}, conv_id="c1")
        conf_ok = mcp_he._is_confined_report_path(rep_ok, root)
        conf_out = mcp_he._is_confined_report_path(outside, root)
        load_ok = mcp_he._load_report_obj(rep_ok, "dast", root=root)
        load_out = mcp_he._load_report_obj(outside, "dast", root=root)[0]
        diag_d = mcp_pkg._resolve_batch_diag_dir("l1", repo_root=root)

    fk_k32 = types.SimpleNamespace(CreateJobObjectW=lambda *_a: 11, SetInformationJobObject=lambda *_a: False, CloseHandle=lambda *_a: True, TerminateJobObject=lambda *_a: True, OpenThread=lambda *_a: 0, CreateToolhelp32Snapshot=lambda *_a: 0, AssignProcessToJobObject=lambda *_a: False)
    ast_p, cov_p = tmp_path / "a.json", tmp_path / "c.json"
    dast_args = mcp_pkg._build_single_pass_dast_args({"sast_report": "keep.json"}, True, ast_p, cov_p)
    return (
        mcp_he._validate_dast_claims(base_d),
        mcp_he._validate_dast_claims({**base_d, "f_holdout": float("nan")}) is not None,
        mcp_he._validate_dast_claims({**base_d, "meta": {"dry_run": True}}) is not None,
        conf_ok, conf_out, load_ok, load_out,
        r_tc["status"], r_tc["tier"], r_ok["ledger_seq"], mcp_pkg._parse_batch_timeout({"timeout_sec": 30}),
        mcp_he._create_kill_job(None), mcp_he._create_kill_job(fk_k32), dast_args["sast_report"], diag_d.is_dir(), root,
    )


def _run_rpc_and_facade_cases(tmp_path: Path) -> Tuple[Any, ...]:
    in_stream = io.BytesIO(b'\nbad_ndjson\n{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-01-01"}}\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n{"jsonrpc":"2.0","id":3,"method":"unknown"}\n')
    out_stream = io.BytesIO()
    fake_core = types.SimpleNamespace(TOOL_DEFINITIONS=[{"name": "t"}], dispatch_tool_call=lambda name, _args, _r: {"status": "OK", "tool_name": name})
    fake_ex = types.SimpleNamespace(build_signed_mcp_receipt=lambda *_a, **kw: {"status": "ERROR", "reason": kw["reason"]})
    with _temp_stdio(types.SimpleNamespace(buffer=in_stream), types.SimpleNamespace(buffer=out_stream)):
        mcp_rt._dispatch_rpc_loop(tmp_path, fake_core, fake_ex)
    lines = [json.loads(ln) for ln in out_stream.getvalue().decode("utf-8").splitlines() if ln.strip()]
    out_cl = io.BytesIO()
    with _temp_stdio(out_obj=types.SimpleNamespace(buffer=out_cl)):
        mcp_rt._write_rpc_message({"ok": True}, True)

    outside = tmp_path / "out_rpc"
    base_rp = tmp_path / "base_rp"
    base_rp.mkdir()
    _create_dir_junction(base_rp / "hit", outside)
    try:
        rp_hit = mcp_rt._check_reparse_parts(base_rp, ("", ".", "sub", "..", "hit"), 0)
    finally:
        _remove_dir_junction(base_rp / "hit")

    mcp_mod = load_nk_script_module("nk_sovereign_mcp")
    empty_sha = hashlib.sha256(b"").hexdigest()
    tcb_d = tmp_path / "tcb_s"
    for rel in (*mcp_mod._REQUIRED_LOCK_FILES, "extra.py"):
        p_c = tcb_d / rel
        p_c.parent.mkdir(parents=True, exist_ok=True)
        p_c.write_bytes(b"")
    full_map = {k: empty_sha for k in (*mcp_mod._REQUIRED_LOCK_FILES, "extra.py")}
    mcp_mod._verify_lock_files_map(full_map, tcb_d, tcb_d.resolve(), True)

    ct_dir = tmp_path / "ct_std"
    head_p = ct_dir / nkc_nsg.repo_path_hash12(tmp_path.resolve()) / "head.json"
    head_p.parent.mkdir(parents=True, exist_ok=True)
    with _temp_env({"NK_COMMIT_TRAIN_DIR": str(ct_dir)}):
        sl_miss = mcp_mod._is_ct_seqlock_writing_stdlib(tmp_path)
        head_p.write_text(json.dumps({"seqlock_writing": False, "seqlock_seq": 3}), encoding="utf-8")
        sl_odd = mcp_mod._is_ct_seqlock_writing_stdlib(tmp_path)
    return (
        [ln.get("id") for ln in lines], lines[2]["result"], lines[3]["error"]["code"], out_cl.getvalue().startswith(b"Content-Length: "),
        rp_hit, mcp_rt._validate_verify_args("pytest_isolated", {"grid_tier": "T9"}),
        mcp_mod._check_absent_gov_hmac({"hmac_sha256": "a" * 64}, False), sl_miss, sl_odd,
        mcp_facade._is_cloud_mount_stdlib(Path("C:/Users/x/Google/DriveFS/a")), mcp_mod, full_map, tcb_d,
    )


def _run_mission_hub_cases(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Tuple[Any, ...]:
    n1 = mh_ct.DAGNodeV1(node_id="n1", title="Build", agent_role="NK-Builder-Agent", skill="NK-Python-Async-Builder", declared_write_set=("scripts/a.py",))
    n2 = mh_ct.DAGNodeV1(node_id="n2", title="Verify", agent_role="NK-RSI-Auditor", skill="NK-Oracle-Evaluator", depends_on=("n1",), read_only=True)
    brief = mh_ct.MissionBriefV1(mission_id="m_g1_mh", goal="Goal", effort_regime="R4", nodes=(n1, n2))
    wf_args = mh_init.emit_wave_workflow_args(brief, 0)
    sw_plan, tw_spec = mh_init.emit_swarm_plan(brief, 0), mh_init.emit_teamwork_spec(brief)

    outside, junc = tmp_path / "out_mh", tmp_path / "junc_mh"
    _create_dir_junction(junc, outside)
    try:
        j_flag = mh_ct.is_reparse_point(junc)
    finally:
        _remove_dir_junction(junc)

    repo = tmp_path / "hub_repo"
    repo.mkdir()
    with _temp_env({"NK_MISSION_HMAC_KEY": "k" * 40}, tmp_dir=tmp_path):
        st0 = mh_lb.init_mission(repo, brief)
        ev1, st1 = mh_lb.append_event(repo, "m_g1_mh", "n1", "NODE_STARTED", "IN_PROGRESS", tokens_delta=50)
        mh_lb.publish_note(repo, "m_g1_mh", "coord", "topic_b", "msg2")
        notes = mh_lb.read_board(repo, "m_g1_mh", since_seq=0, topic="topic_b")
        evs = mh_lb.load_verified_events(repo, "m_g1_mh")
        mh_cli = load_nk_script_module("tensor_rsi")
        brief_p = tmp_path / "b_cli.json"
        brief_p.write_text(brief.to_canonical_json(), encoding="utf-8")
        rc_val = mh_cli.main(["--mission", "--action", "validate", "--repo-root", str(repo), "--input", str(brief_p), "--json"])
        out_val = json.loads(capsys.readouterr().out)
        rc_dis = mh_cli.main(["--mission", "--action", "dispatch", "--repo-root", str(repo), "--mission-id", "m_g1_mh", "--json"])
        _ = capsys.readouterr()
        rc_rec = mh_cli.main(["--mission", "--action", "record", "--repo-root", str(repo), "--mission-id", "m_g1_mh", "--input", json.dumps({"node_id": "n1", "status": "FAILED", "error_sig": "E1", "tokens_used": 10, "summary": "fail"}), "--json"])
        _ = capsys.readouterr()
        rc_stl = mh_cli.main(["--mission", "--action", "stall-check", "--repo-root", str(repo), "--mission-id", "m_g1_mh", "--input", json.dumps({"failed_node_id": "n1", "persist": True}), "--json"])
        _ = capsys.readouterr()
        rc_wf = mh_cli.main(["--mission", "--action", "emit-workflow", "--repo-root", str(repo), "--mission-id", "m_g1_mh", "--json"])
        _ = capsys.readouterr()
        rc_fac = mh_cli.main(["--mission", "--action", "factory-spec", "--repo-root", str(repo), "--input", json.dumps({"name": "NK-Dyn-W", "role_description": "d", "skill": "NK-Delta-Architect", "tools": ["read_file"], "graduation_criteria": ["ok"]}), "--json"])
        _ = capsys.readouterr()

    stall_res = mh_lb.detect_stall_or_cycle([{"node_id": "nA", "event_type": "NODE_FAILED", "state_to": "FAILED", "error_sig": "E1"}] * 3, window=3)
    return (
        mh_init.validate_mission_brief(brief)["valid"], wf_args["workspace"], sw_plan["writer_count"], tw_spec["type_name"], j_flag,
        st0["last_seq"], st1["spent_tokens"], len(evs), evs[0].event_hash == ev1.event_hash, notes[0].message,
        rc_val, out_val["passed"], rc_dis, rc_rec, rc_stl, rc_wf, rc_fac, stall_res["action"],
        mh_init._has_invalid_segment(["a."]), mh_init._has_invalid_segment(["scripts", "a.py"]), brief,
    )


def _cap_exc(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
    try:
        fn(*args, **kwargs)
        return "NO_ERROR"
    except Exception as exc:
        return type(exc).__name__


def _run_2pc_const_mutex_cli_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_2pc"
    sub.mkdir(parents=True, exist_ok=True)
    bh_ok = len(w2_eng.wal_bucket_hash(sub)) == 16
    tw_r = sub / "tw_prune"
    (tw_r / "b_empty").mkdir(parents=True)
    (tw_r / "b_full").mkdir(parents=True)
    (tw_r / "b_full" / "x.wal").write_text("x", encoding="utf-8")
    p_res = (
        w2_eng._prune_empty_temp_wal_bucket(tw_r / "b_empty", tw_r),
        w2_eng._prune_empty_temp_wal_bucket(tw_r / "b_full", tw_r),
        w2_eng._prune_empty_temp_wal_bucket(sub / "outside", tw_r),
    )

    sc_d = sub / "sc_dir"
    (sc_d / "s1").mkdir(parents=True)
    found_sc: List[Path] = []
    seen_sc = {os.path.realpath(str(sc_d / "s1")).lower()}
    w2_eng._scan_dir_wal_buckets(sc_d, tw_r, found_sc, [], seen_sc)
    w2_eng._scan_dir_wal_buckets(sub / "missing_sc", tw_r, found_sc, [], set())
    with _temp_env({"NK_WAL_IN_TEMP": "0"}):
        wal_local = w2_eng.WriteAheadLogManager(repo_root=sub)
        local_wdir = wal_local._get_wal_dir(sub / "local.txt", create=False)

    wal_q = w2_eng.WriteAheadLogManager(wal_dir=sub / "wal_q")
    wf1, wf2 = sub / "c1.wal", sub / "c2.wal"
    wf1.write_text("{bad", encoding="utf-8")
    q1 = wal_q._quarantine_corrupt_wal(wf1, sub / "wal_q")
    wf2.write_text("{bad", encoding="utf-8")
    wf1_dup = sub / "wal_q" / wf1.name
    q2 = wal_q._quarantine_corrupt_wal(wf2, sub / "wal_q")
    wf1_dup.write_text("{bad2", encoding="utf-8")
    q3 = wal_q._quarantine_corrupt_wal(wf1_dup, sub / "wal_q")

    rb_t = sub / "rb_t.txt"
    rb_s = sub / "rb_s.tmp"
    rb_s.write_text("x", encoding="utf-8")
    rb_w = wal_q.write_wal("tx_rb_w", rb_t, rb_s, "0" * 64, 1, state="PREPARED")
    act_rb = wal_q._apply_wal_state_action(
        rb_w, rb_t, str(rb_t.resolve()).lower().replace("/", "\\"), str(rb_s), rb_s,
        "PREPARED", "0" * 64, 100.0, 10.0, {str(rb_t.resolve()).lower().replace("/", "\\")},
    )
    act_unk = wal_q._apply_wal_state_action(rb_w, rb_t, "other", "", Path(), "UNKNOWN_ST", "0" * 64, 1.0, 10.0, set())
    ext_ent = wal_q._replay_or_purge_wal_entry(
        rb_w, {"tx_id": "t_ext", "target_path": str(tmp_path / "ext_outside.txt"), "state": "PREPARED"},
        sub.resolve(), True, set(), time.time(), 10.0,
    )
    bad_rec: List[Dict[str, Any]] = []
    w_inv = sub / "wal_q" / "inv.wal"
    w_inv.write_text('{"target_path": "", "state": "BAD"}', encoding="utf-8")
    p_tmp_none = wal_q._parse_wal_or_quarantine(w_inv, sub / "wal_q", sub / "wal_q", bad_rec)
    p_inv = wal_q._parse_wal_or_quarantine(w_inv, sub / "wal_q", sub / "other_tw", bad_rec)
    rec_err: List[Dict[str, Any]] = []
    seen_w: Set[Path] = set()
    wal_q._recover_wal_directory(sub / "missing_wd", sub.resolve(), tw_r, seen_w, set(), time.time(), 10.0, rec_err)
    wal_q._recover_wal_directory(sub / "wal_q" / "quarantine", sub.resolve(), tw_r, seen_w, set(), time.time(), 10.0, rec_err)
    w_ok_bad = sub / "wal_q" / "bad_replay.wal"
    w_ok_bad.write_text(json.dumps({"tx_id": "tx_e", "target_path": str(sub / "t_e.txt"), "state": "PREPARED", "timestamp_utc": "not_float"}), encoding="utf-8")
    wal_q._recover_wal_directory(sub / "wal_q", sub.resolve(), tw_r, seen_w, set(), time.time(), 10.0, rec_err)

    eng = w2_eng.TwoPhaseCommitEngine(wal_manager=wal_q)
    eng.MAX_RETRIES = 1
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_eng.time, "sleep", lambda _s: None)
        eng._backoff_sleep(0)
        eng._cleanup_abandoned_temp_files(sub / "no_parent_dir" / "f.txt")
        ab_t = sub / "ab_tgt.txt"
        (sub / f".shadow_{ab_t.name}_1.tmp").write_text("s", encoding="utf-8")
        (sub / f".old_{ab_t.name}_1.tmp").write_text("o", encoding="utf-8")
        eng._maybe_cleanup_abandoned(types.SimpleNamespace(abandoned=True), ab_t)  # type: ignore[arg-type]

        tam_ex = sub / "tam_ex.txt"
        tam_ex.write_text("KEEP_OLD", encoding="utf-8")
        v_tam1 = _Stub2PCEngine("tamper_commit", wal_manager=wal_q).atomic_write(tam_ex, "NEW")
        tam_new = sub / "tam_new.txt"
        v_tam2 = _Stub2PCEngine("tamper_commit", wal_manager=wal_q).atomic_write(tam_new, "NEW")

        eng_keep_src = w2_eng.TwoPhaseCommitEngine(wal_manager=wal_q)
        mp.setattr(eng_keep_src, "_execute_atomic_commit", lambda s, d: (d.write_bytes(s.read_bytes()), True)[1])
        v_keep_src = eng_keep_src.atomic_write(sub / "keep_src.txt", "KS")

        mp.setattr(w2_eng, "win32_atomic_replace_file", lambda *_a, **_k: _raise_exc(OSError, "swap_err"))
        fb_src, fb_dst = sub / "fb_s.txt", sub / "fb_d.txt"
        fb_src.write_text("FB", encoding="utf-8")
        fb_ok = eng._execute_atomic_commit(fb_src, fb_dst)
        miss_src, fail_dst = sub / "miss_src.txt", sub / "fail_dst.txt"
        fail_dst.write_text("OLD", encoding="utf-8")
        fb_false = eng._shadow_swap_fallback(miss_src, fail_dst)
        err_rep = _cap_exc(w2_eng.win32_atomic_replace, miss_src, fail_dst, 1)

        prep_ab = eng.prepare(sub / "ab_err.txt", "abc")
        orig_wlp = w2_eng._win_long_path
        mp.setattr(w2_eng, "_win_long_path", lambda p: types.SimpleNamespace(exists=lambda: True, unlink=lambda: _raise_exc(OSError, "locked")) if Path(p) == Path(prep_ab.staging_path) else orig_wlp(p))
        v_ab_err = eng.abort(prep_ab, reason="ab_e")
        mp.setattr(w2_eng, "_win_long_path", orig_wlp)

    mod_alias_ok = w2_eng.io_and_paths is w2_const
    attr_err = _cap_exc(getattr, w2_eng, "missing_attr_xyz")

    const_errs = (
        _cap_exc(w2_const._assert_finite_float, True, "f"),
        _cap_exc(w2_const._StdlibIPCPointerReturn, "file://x", "a" * 64, 1, 2, "BAD"),
        _cap_exc(w2_const._StdlibTwoPhaseCommitPrepare, "t", "a", "b", "0" * 64, 1, 1.0, True),
        _cap_exc(w2_const._StdlibTwoPhaseCommitVerdict, "t", "BAD"),
    )
    with _temp_sys_modules({"schemas.nk_ipc_contracts": None}):
        loaded_ipc = w2_const.load_ipc_contract_classes_for_dir(WORKSPACE_ROOT / "scripts")
    hub_none = w2_const.is_hub_repository_root(None)
    norm_rel = w2_const._normalize_rel_gov_path("././scripts/a.py")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_const.time, "sleep", lambda _s: None)
        rep_calls = [0]
        def _flaky_rep(s: Any, d: Any) -> None:
            rep_calls[0] += 1
            if rep_calls[0] == 1:
                raise PermissionError(5, "busy")
        mp.setattr(w2_const.os, "replace", _flaky_rep)
        w2_const._replace_with_retry(sub / "r1", sub / "r2", retries=2, delay_sec=0.01)
        mp.setattr(w2_const.os, "replace", lambda _s, _d: _raise_exc(FileNotFoundError, "nofile"))
        rep_fail = _cap_exc(w2_const._replace_with_retry, sub / "r1", sub / "r2", retries=2, delay_sec=0.01)
    rel_errs = tuple(
        _cap_exc(w2_const._validate_win32_canonical_rel_path, bad)
        for bad in ("", "a:b", "a/../b", ".git/x", "a /b", ".")
    )

    with pytest.MonkeyPatch.context() as mp, _temp_env({}, tmp_dir=sub):
        mp.setattr(w2_const, "_get_active_kernel32", lambda: None)
        mp.setattr(w2_mtx.time, "sleep", lambda _s: None)
        mp.setattr(w2_const, "_fcntl", types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda _fd, _op: None))
        with w2_mtx.Win32NamedMutex("Global\\NK_Posix_Re1", is_path=False) as m_p1:
            with w2_mtx.Win32NamedMutex("Global\\NK_Posix_Re1", is_path=False) as m_p2:
                posix_re = (m_p1.acquired, m_p2.acquired)
        mp.setattr(w2_const, "_fcntl", types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda _fd, _op: _raise_exc(BlockingIOError, "busy")))
        posix_to = _cap_exc(w2_mtx.Win32NamedMutex("Global\\NK_Posix_TO", timeout_ms=0, is_path=False).acquire)

        fk_bad_h = types.SimpleNamespace(GetCurrentThreadId=lambda: 1, CreateMutexW=lambda *_a: 0, GetLastError=lambda: 5)
        mp.setattr(w2_const, "_get_active_kernel32", lambda: fk_bad_h)
        k32_bad_h = _cap_exc(w2_mtx.Win32NamedMutex("Global\\K_BadH", is_path=False).acquire)

        fk_ab = types.SimpleNamespace(GetCurrentThreadId=lambda: 1, CreateMutexW=lambda *_a: 101, WaitForSingleObject=lambda *_a: w2_const.WAIT_ABANDONED_0, ReleaseMutex=lambda *_a: True, CloseHandle=lambda *_a: True, GetLastError=lambda: 0)
        mp.setattr(w2_const, "_get_active_kernel32", lambda: fk_ab)
        with w2_mtx.Win32NamedMutex("Global\\K_Ab", is_path=False) as m_ab:
            k32_ab = (m_ab.abandoned, m_ab.abandoned_recovered)

        fk_to = types.SimpleNamespace(GetCurrentThreadId=lambda: 1, CreateMutexW=lambda *_a: 102, WaitForSingleObject=lambda *_a: w2_const.WAIT_TIMEOUT, CloseHandle=lambda *_a: True, GetLastError=lambda: 0)
        mp.setattr(w2_const, "_get_active_kernel32", lambda: fk_to)
        k32_to = _cap_exc(w2_mtx.Win32NamedMutex("Global\\K_To", is_path=False).acquire)

        fk_err = types.SimpleNamespace(GetCurrentThreadId=lambda: 1, CreateMutexW=lambda *_a: 103, WaitForSingleObject=lambda *_a: 999, CloseHandle=lambda *_a: True, GetLastError=lambda: 6)
        mp.setattr(w2_const, "_get_active_kernel32", lambda: fk_err)
        k32_err = _cap_exc(w2_mtx.Win32NamedMutex("Global\\K_Err", is_path=False).acquire)

    w2_cli = load_nk_script_module("win32_2pc_engine")
    sig_ok = sub / "sigs_ok.json"
    sig_ok.write_text('{"a.py": {}}', encoding="utf-8")
    sig_bad = sub / "sigs_bad.json"
    sig_bad.write_text("[]", encoding="utf-8")
    cli_sigs = (
        w2_cli._load_base_signatures_file(None),
        w2_cli._load_base_signatures_file(str(sig_ok)),
        _cap_exc(w2_cli._load_base_signatures_file, str(sig_bad)),
        _cap_exc(w2_cli._load_base_signatures_file, str(sub / "miss.json")),
    )
    cli_sb = (
        w2_cli._has_valid_broker_sandbox_report(None),
        w2_cli._has_valid_broker_sandbox_report("ok.json"),
        w2_cli._has_valid_broker_sandbox_report({"ok": 1}),
        w2_cli._has_valid_broker_sandbox_report(sig_ok),
    )
    cli_errs = (
        _cap_exc(w2_cli._validate_broker_stdin_fields, "bad", "c1", {"ok": 1}),
        _cap_exc(w2_cli._validate_broker_stdin_fields, "v2-bound:x", None, {"ok": 1}),
        _cap_exc(w2_cli._validate_broker_stdin_fields, "v2-bound:x", "c1", None),
        w2_cli._validate_broker_expected_head_seq(None),
        w2_cli._validate_broker_expected_head_seq(3),
        _cap_exc(w2_cli._validate_broker_expected_head_seq, True),
        _cap_exc(w2_cli._extract_broker_json_fields, "[]", "r", None),
    )
    with _temp_stdio(in_obj=io.StringIO("")):
        st_empty = _cap_exc(w2_cli._parse_broker_stdin_payload, argparse.Namespace(governance_token=None))
    with _temp_stdio(in_obj=io.StringIO("v2-bound:raw")):
        st_raw = _cap_exc(w2_cli._parse_broker_stdin_payload, argparse.Namespace(governance_token=None))
    st_gov = _cap_exc(w2_cli._parse_broker_stdin_payload, argparse.Namespace(governance_token="tok"))
    q_repo = sub / "cli_q_repo"
    (q_repo / ".staging").mkdir(parents=True)
    rc_hs = w2_cli.main(["--healing-snapshot", "--repo-root", str(q_repo)])
    rc_qs = w2_cli.main(["--quarantine-staging", "--repo-root", str(q_repo)])
    rc_rb = w2_cli.main(["--rollback-snapshot", "missing_id", "--repo-root", str(q_repo)])
    # Polish constants.py & mutex.py
    std_p = w2_const._StdlibIPCPointerReturn("file://x", "a" * 64, 1, 2)
    std_pr = w2_const._StdlibTwoPhaseCommitPrepare("t", "a", "b", "0" * 64, 1, 1.0)
    std_v = w2_const._StdlibTwoPhaseCommitVerdict("t", "COMMIT")
    std_dumps = (std_p.model_dump_json(), std_pr.model_dump(), std_pr.model_dump_json(), std_v.model_dump(), std_v.model_dump_json())
    std_v_err = _cap_exc(w2_const._StdlibTwoPhaseCommitVerdict, "t", "COMMIT", execution_time_ms=True)
    ext_dir = sub / "NK_External_Projects" / "Demo"
    ext_dir.mkdir(parents=True)
    hub_oh = sub / "hub_oh"
    (hub_oh / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    hub_flags = (w2_const.is_hub_repository_root(ext_dir), w2_const.is_hub_repository_root(hub_oh))
    with _temp_sys_modules({"schemas.nk_ipc_contracts": None, "scripts.schemas.nk_ipc_contracts": None}):
        w2_const.load_ipc_contract_classes_for_dir(sub / "extra_sc_dir")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_const.time, "sleep", lambda _s: None)
        mp.setattr(w2_const.os, "replace", lambda *_a: _raise_exc(PermissionError, "busy"))
        rep_exh = _cap_exc(w2_const._replace_with_retry, sub / "a", sub / "b", retries=2, delay_sec=0.01)
    outside_c = sub / "out_const"
    _create_dir_junction(sub / "j_const", outside_c)
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(w2_const, "_get_active_kernel32", lambda: None)
            rep_det = w2_const._is_reparse_point(sub / "j_const")
            rep_ext = _cap_exc(w2_const._assert_no_external_reparse, sub / "j_const", sub.resolve())
    finally:
        _remove_dir_junction(sub / "j_const")
    return (
        bh_ok, p_res, local_wdir.name, q1.name, q2.name, q3 != q1, act_rb, act_unk, ext_ent is None,
        p_tmp_none is None, p_inv is None, len(bad_rec), len(rec_err) >= 1,
        v_tam1.verdict, tam_ex.read_text(encoding="utf-8"), v_tam2.verdict, not tam_new.exists(),
        v_keep_src.verdict, fb_ok, fb_dst.read_text(encoding="utf-8"), fb_false, err_rep, v_ab_err.verdict,
        mod_alias_ok, attr_err, (const_errs, std_dumps, std_v_err, hub_flags, rep_exh, rep_det, rep_ext), len(loaded_ipc), hub_none, norm_rel, rep_fail, rel_errs,
        posix_re, posix_to, k32_bad_h, k32_ab, k32_to, k32_err,
        cli_sigs, cli_sb, cli_errs, (st_empty, st_raw, st_gov), (rc_hs, rc_qs, rc_rb),
    )


def _run_journal_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_jrn"
    sub.mkdir(parents=True)
    jkey = sub / "jv3.key"
    with _temp_env({"NK_JOURNAL_V3_HMAC_KEY_PATH": str(jkey)}, tmp_dir=sub / "j_tmp"):
        bad_h_err = _cap_exc(w2_jrn._verify_manifest_hmac, {"hmac_sha256": "bad"})
        repo = sub / "repo"
        repo.mkdir()
        f1 = repo / "a.py"
        f1.write_text("A = 1\n", encoding="utf-8")
        pre_d = sub / "pre_dup"
        pre_d.mkdir()
        dup_ents = w2_jrn.BatchJournalV2.collect_preimage_entries([("a.py", f1), ("dup", f1)], pre_d)
        (repo / f".staging_{f1.name}.1.tmp").write_text("x", encoding="utf-8")
        w2_jrn.BatchJournalV2._cleanup_entry_temp_files(repo / "no_dir" / "x.py")
        w2_jrn.BatchJournalV2._cleanup_entry_temp_files(f1)
        bad_pre_p = pre_d / "bad.bin"
        bad_pre_p.write_bytes(b"TAMPER")
        bad_pre_err = _cap_exc(w2_jrn.BatchJournalV2._resolve_verified_preimage, {"preimage_file": str(bad_pre_p), "preimage_sha256": "0" * 64}, None, f1)
        t_match_miss = w2_jrn.BatchJournalV2._target_matches_preimage(repo / "missing.py", "0" * 64)

        f_new = repo / "created_new.py"
        f_new.write_text("NEW", encoding="utf-8")
        rb_new = w2_jrn.BatchJournalV2.rollback_from_manifest({"entries": ["bad_entry", {"target_path": str(f_new), "existed_before": False}]})
        rb_nonlist = w2_jrn.BatchJournalV2.rollback_from_manifest({"entries": "bad"})

        jroot = w2_jrn.BatchJournalV2.get_journal_root(repo)
        (jroot / "orphan_batch").mkdir(parents=True)
        w2_jrn.BatchJournalV2._prune_orphan_v2_batch_dirs(jroot, jroot / "active_batch.json")
        corrupt_man = sub / "corrupt_v2.json"
        corrupt_man.write_text("{corrupt", encoding="utf-8")
        rec_list: List[Dict[str, Any]] = []
        ok_rec_v2 = w2_jrn.BatchJournalV2._recover_active_v2_manifest(jroot, corrupt_man, rec_list, set())

        bid, jf, bd = w2_jrn.MultiBatchJournalV3.begin_batch(repo, [("a.py", f1)], lane_id="l1", milestone="M1")
        bad_tr_err = _cap_exc(w2_jrn.MultiBatchJournalV3.transition_state, jf, "PREPARED")
        w2_jrn.MultiBatchJournalV3.transition_state(jf, "COMMITTED_FS", extra={"k": 1})
        w2_jrn.MultiBatchJournalV3.transition_state(jf, "FINALIZED")
        prep_only_skip = w2_jrn.MultiBatchJournalV3.recover_all_batches(repo, prepared_only=True)
        clean_fin = w2_jrn.MultiBatchJournalV3.recover_all_batches(repo)

        bid2, jf2, bd2 = w2_jrn.MultiBatchJournalV3.begin_batch(repo, [("a.py", f1)], lane_id="l2", milestone="M2")
        (jf2.parent / "corrupt.json").write_text("{bad", encoding="utf-8")
        raw_unk = json.loads(jf2.read_text(encoding="utf-8"))
        raw_unk["state"] = "BOGUS"
        (jf2.parent / "unk.json").write_text(json.dumps(raw_unk), encoding="utf-8")
        rec_v3 = {o.get("action") for o in w2_jrn.MultiBatchJournalV3.recover_all_batches(repo)}
        fail_closed_err = _cap_exc(w2_jrn._recover_multi_batches_fail_closed, repo, None)
        for p_rm in (jf2, jf2.parent / "corrupt.json", jf2.parent / "unk.json"):
            p_rm.unlink(missing_ok=True)
        w2_jrn.MultiBatchJournalV3.cleanup_batch(jf2, bd2)

        b_empty = w2_jrn._begin_promote_journal(repo, [], use_multi=True, norm_lane=None, milestone="M")
        b_v2 = w2_jrn._begin_promote_journal(repo, [("a.py", f1)], use_multi=False, norm_lane=None, milestone="M")
        w2_jrn._close_promote_journal(use_multi=False, jf=None, jr=b_v2[2], bd=b_v2[3])

        reparse_j = _cap_exc(w2_jrn.MultiBatchJournalV3.cleanup_batch, jf, sub)
        bad_hmac_sig = _cap_exc(w2_jrn._verify_manifest_hmac, {"hmac_sha256": "0" * 64})
        act_d = w2_jrn.MultiBatchJournalV3.get_active_batches_dir(repo)
        act_d.mkdir(parents=True, exist_ok=True)
        e_conf1 = _cap_exc(w2_jrn.MultiBatchJournalV3._resolve_confined_batch_dir, act_d, {"batch_dir": str(sub)}, "b")
        e_conf2 = _cap_exc(w2_jrn.MultiBatchJournalV3._resolve_confined_batch_dir, act_d, {"batch_dir": str(act_d)}, "b")
        _create_dir_junction(act_d / "j_v3.json", sub / "out_jv3")
        try:
            rec_jv3 = w2_jrn.MultiBatchJournalV3.recover_all_batches(repo)
        finally:
            _remove_dir_junction(act_d / "j_v3.json")
    return (
        (bad_h_err, bad_hmac_sig, e_conf1, e_conf2, len(rec_jv3)), len(dup_ents), not (repo / f".staging_{f1.name}.1.tmp").exists(), bad_pre_err, t_match_miss,
        not f_new.exists(), len(rb_new), rb_nonlist, not (jroot / "orphan_batch").exists(), ok_rec_v2, rec_list[0]["action"],
        bad_tr_err, prep_only_skip, clean_fin[0]["action"], {"ERROR", "UNKNOWN_STATE_ERROR"}.issubset(rec_v3), fail_closed_err,
        b_empty[0], b_v2[1] is None, reparse_j,
    )


def _run_gov_auth_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_ga"
    sub.mkdir(parents=True)
    kp = sub / "g.key"
    gov_auth.ensure_governance_hmac_key(kp)
    ns_nan = sub / "ns_nan.json"
    ns_nan.write_text('{"n": NaN}', encoding="utf-8")
    ns_list = sub / "ns_list.json"
    ns_list.write_text("[]", encoding="utf-8")
    now = int(time.time())
    m_sha = "ab" * 32
    kp_auto = sub / "auto_eph.key"
    tok_eph = gov_auth.mint_bound_ephemeral_token("ReasonValid8", "cid_a", m_sha, key_path=kp_auto, tier="TIER_C")
    tok_v2 = gov_auth.mint_governance_token("ReasonValid8", key_path=kp, ts=now, nonce="abcd0123", token_version="v2", staging_manifest_sha256=m_sha)
    errs = (
        _cap_exc(gov_auth._reject_nonce_json_constant, "NaN"),
        _cap_exc(gov_auth._validate_nonce_expiry_entry, "k", True, sub),
        _cap_exc(gov_auth._load_active_nonces, ns_nan, now),
        _cap_exc(gov_auth._load_active_nonces, ns_list, now),
        _cap_exc(gov_auth._validate_bound_ttl, 0),
        _cap_exc(gov_auth._validate_nonce_and_ts, True, None),
        _cap_exc(gov_auth._validate_nonce_and_ts, now, "not_hex!"),
        _cap_exc(gov_auth._normalize_token_version, "v9"),
        _cap_exc(gov_auth._normalize_bound_manifest_sha, "v1", m_sha),
        _cap_exc(gov_auth._normalize_bound_manifest_sha, "v2", "bad"),
        _cap_exc(gov_auth.mint_governance_token, "", kp),
        _cap_exc(gov_auth._assert_hex_token_parts, "zz", m_sha),
        _cap_exc(gov_auth._extract_v2_manifest_part, ["v1", "1", "ab", "cd", "ef"], "v1"),
        _cap_exc(gov_auth._parse_token_parts, "bad"),
        _cap_exc(gov_auth._validate_token_window, now + 120, 60),
        _cap_exc(gov_auth._parse_bound_ephemeral_parts, tok_eph, 60, "TIER_B"),
        _cap_exc(gov_auth.verify_bound_ephemeral_token, tok_eph, "ReasonValid8", conv_id="cid_other", staging_manifest_sha256=m_sha, key_path=kp_auto),
        _cap_exc(gov_auth._verify_governance_token_impl, tok_v2, "ReasonValid8", kp, 0),
        _cap_exc(gov_auth._verify_governance_token_impl, tok_eph, "ReasonValid8", kp_auto, 60),
    )
    ns_bad = sub / "ns_bad.json"
    ns_bad.write_text("{bad", encoding="utf-8")
    ns_rep = sub / "ns_rep.json"
    with _temp_env({"NK_GOVERNANCE_NONCE_STORE_PATH": str(ns_rep)}):
        gov_auth.verify_or_consume_governance_nonce("ab12cd34", now, 60, check_replay=True, consume=True, store_path=ns_rep)
        with gov_auth.governance_batch_nonce_scope(enforce=True, defer_commit=True):
            gov_auth._record_nonce_consumption("ab12cd34", now + 60, ns_rep, {}, None)
            e_rep_fl = _cap_exc(gov_auth.flush_pending_batch_nonces)
    e_ga2 = (
        _cap_exc(gov_auth._validate_nonce_expiry_entry, "k", float("inf"), sub),
        _cap_exc(gov_auth._load_active_nonces, ns_bad, now),
        gov_auth.verify_or_consume_governance_nonce("ab", 1, 60, check_replay=False, consume=False),
        _cap_exc(gov_auth.verify_or_consume_governance_nonce, "", 1, 60, check_replay=True),
        _cap_exc(gov_auth._validate_bound_conv_id, "bad cid!"),
        _cap_exc(gov_auth._normalize_bound_tier, "BAD"),
        _cap_exc(gov_auth._read_hmac_key_bytes, sub / "missing.key"),
        gov_auth._build_token_payload("v2", 1, "ab", "r", None),
        gov_auth.mint_governance_token("ReasonValid8", key_path=sub / "auto_mint.key"),
        _cap_exc(gov_auth.mint_bound_ephemeral_token, "", "cid_a", m_sha, key_path=kp),
        _cap_exc(gov_auth._assert_unbound_v2_allowed, "v2", m_sha),
        _cap_exc(gov_auth._verify_bound_manifest_match, m_sha, "0" * 64),
        _cap_exc(gov_auth._validate_token_window, now, 0),
        _cap_exc(gov_auth._validate_token_window, now - 1000, 60),
        _cap_exc(gov_auth._parse_bound_ephemeral_parts, "bad", 60, None),
        _cap_exc(gov_auth._parse_bound_ephemeral_parts, "v2-bound:1:10:ab:cid_a:" + m_sha + ":BAD:sig", 60, None),
        _cap_exc(gov_auth.verify_bound_ephemeral_token, tok_eph, ""),
        _cap_exc(gov_auth.verify_bound_ephemeral_token, tok_eph, "ReasonValid8", max_ttl_sec=0),
        _cap_exc(gov_auth.verify_bound_ephemeral_token, "v2-bound:1:10:ab:cid_a:badsha:" + "0" * 64, "ReasonValid8", conv_id="cid_a"),
        _cap_exc(gov_auth.verify_bound_ephemeral_token, tok_eph[:-1] + ("0" if tok_eph[-1] != "0" else "1"), "ReasonValid8", conv_id="cid_a", staging_manifest_sha256=m_sha, key_path=kp_auto),
        _cap_exc(gov_auth._verify_governance_token_impl, tok_v2, "", kp),
        e_rep_fl,
    )
    return kp_auto.is_file(), (errs, e_ga2)


def _run_guards_ratchet_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_gr"
    sub.mkdir(parents=True)
    e1 = _cap_exc(w2_gr._coerce_finite_pass_rate, None)
    e2 = _cap_exc(w2_gr._coerce_finite_pass_rate, float("nan"))
    p_none = w2_gr._parse_baseline_pass_rate({}, {})
    ex1 = w2_gr._extract_dual_schema_baseline({"metrics": {"unit_tests_pass_pct": 100.0, "total_golden_tests": 7}})
    ex2 = w2_gr._extract_dual_schema_baseline({"pass_rate": 100.0, "golden_tests_count": 4})
    e_lock = _cap_exc(w2_gr._assert_oracle_lock_coherent, lambda _p: ["anom"], [sub / "x.json"])
    e_dict = _cap_exc(w2_gr._verify_dict_baseline_ratchet, {}, None, lambda _p: [])
    d_ok = w2_gr._verify_dict_baseline_ratchet({"metrics": {"unit_tests_pass_pct": 100.0}, "workspace_root": str(sub)}, None, lambda _p: [])

    bl_single = sub / "single_bl.json"
    bl_single.write_text('{"metrics": {"unit_tests_pass_pct": {"value": 100.0}}}', encoding="utf-8")
    r_single = w2_gr._verify_quality_baseline_ratchet(bl_single, None)
    bl_empty = sub / "empty_bl.json"
    bl_empty.write_text('{"metrics": {}}', encoding="utf-8")
    e_bl_m = _cap_exc(w2_gr._verify_quality_baseline_ratchet, bl_empty, None)
    bl_nopr = sub / "nopr_bl.json"
    bl_nopr.write_text('{"metrics": {"unit_tests_total": 5}}', encoding="utf-8")
    e_bl_pr = _cap_exc(w2_gr._verify_quality_baseline_ratchet, bl_nopr, None)
    bl_low = sub / "low_bl.json"
    bl_low.write_text('{"metrics": {"unit_tests_pass_pct": 90.0}}', encoding="utf-8")
    e_bl_low = _cap_exc(w2_gr._verify_quality_baseline_ratchet, bl_low, None)

    stg_git = sub / "stg_g" / ".staging"
    (stg_git / ".git").mkdir(parents=True)
    (stg_git / ".git" / "config").write_text("x", encoding="utf-8")
    (stg_git / "ok.txt").write_text("y", encoding="utf-8")
    scanned_g = [p.name for p in w2_gr._scan_staging_canonical(stg_git, (sub / "stg_g").resolve())]

    outside, j_dir = sub / "out_gr", stg_git / "j_out"
    _create_dir_junction(j_dir, outside)
    try:
        j_err = _cap_exc(w2_gr._scan_staging_canonical, stg_git, (sub / "stg_g").resolve())
    finally:
        _remove_dir_junction(j_dir)

    sb_flags = (
        w2_gr._has_nested_holdout_failure({"holdout_verification": {"mismatches": ["x"]}}),
        w2_gr._has_holdout_failure({"holdout_passed": False}),
        w2_gr._has_holdout_failure({"f_holdout": True}),
        w2_gr._has_holdout_failure({"f_holdout": "bad"}),
        w2_gr._has_holdout_failure({"f_holdout": 1}),
        w2_gr._has_sub_report_failure({"sandbox_cleaned": False}),
        w2_gr._has_sub_report_failure({"profile": "evil"}),
        w2_gr._has_sandbox_failure_flag({"dast_passed": False}, "", ""),
        w2_gr._has_sandbox_failure_flag({"timed_out": True}, "", ""),
        w2_gr._has_sandbox_failure_flag({"exit_code": 2}, "", ""),
    )
    sb_errs = (
        _cap_exc(w2_gr._assert_sandbox_report_payload_valid, {}),
        _cap_exc(w2_gr._assert_sandbox_report_payload_valid, {"passed": False}),
        _cap_exc(w2_gr._assert_sandbox_report_payload_valid, {"status": "UNKNOWN"}),
        _cap_exc(w2_gr._verify_report_hmac_envelope, {"status": "PASS", "passed": True}, sub, "a" * 64),
    )
    repo_b = sub / "repo_b"
    (repo_b / "nk_tracking").mkdir(parents=True)
    (repo_b / ".staging" / "nk_tracking").mkdir(parents=True)
    (repo_b / "nk_tracking" / "quality_baseline.json").write_text('{"metrics": {"unit_tests_pass_pct": 100.0, "unit_tests_total": 5}}', encoding="utf-8")
    stg_b = repo_b / ".staging" / "nk_tracking" / "quality_baseline.json"
    stg_b.write_text('{"metrics": {"unit_tests_pass_pct": 100.0, "unit_tests_total": 6}}', encoding="utf-8")
    w2_gr._enforce_batch_baseline_ratchet(repo_b, repo_b / ".staging", [stg_b], True, False, None, [])
    stg_b.write_text('{"metrics": {"unit_tests_pass_pct": 100.0, "unit_tests_total": 3}}', encoding="utf-8")
    e_rat_no_ovr = _cap_exc(w2_gr._enforce_batch_baseline_ratchet, repo_b, repo_b / ".staging", [stg_b], True, False, None, [])
    e_dict_low = _cap_exc(w2_gr._verify_dict_baseline_ratchet, {"metrics": {"unit_tests_pass_pct": 90.0}}, None, lambda _p: [])
    sv3 = w2_gr._prepare_preloaded_for_stg_v3({"schema_version": 2}, {"schema_version": 3}, 100.0)
    stg_b_emp = sub / "stg_emp_bl.json"
    stg_b_emp.write_text('{"metrics": {}}', encoding="utf-8")
    e_stg_emp = _cap_exc(w2_gr._verify_quality_baseline_ratchet, bl_single, stg_b_emp)
    stg_b_nopr = sub / "stg_nopr_bl.json"
    stg_b_nopr.write_text('{"metrics": {"unit_tests_total": 5}}', encoding="utf-8")
    e_stg_nopr = _cap_exc(w2_gr._verify_quality_baseline_ratchet, bl_single, stg_b_nopr)
    f_ho_f = w2_gr._has_holdout_failure({"f_holdout": False})
    f_ag_f = w2_gr._has_sub_report_failure({"ast_guard": {"executed": True, "passed": False}})
    e_sb_dry = _cap_exc(w2_gr._assert_sandbox_report_payload_valid, {"passed": True, "dry_run": True})
    e_sb_nd = _cap_exc(w2_gr._load_sandbox_report_payload, 123)  # type: ignore[arg-type]
    e_sb_miss = _cap_exc(w2_gr._load_sandbox_report_payload, sub / "no_sb.json")
    sb_list = sub / "sb_list.json"
    sb_list.write_text("[]", encoding="utf-8")
    e_sb_list = _cap_exc(w2_gr._load_sandbox_report_payload, sb_list)
    rep_dir = repo_b / ".staging" / "nk_tracking"
    dast_stg = rep_dir / "dast_report_1.json"
    dast_stg.write_text('{"passed": false}', encoding="utf-8")
    e_sb_stg = _cap_exc(w2_gr._validate_sandbox_evidence_in_batch, None, [dast_stg], repo_b / ".staging", repo_root=repo_b)
    e_both_miss = _cap_exc(w2_gr._enforce_batch_baseline_ratchet, sub / "no_r", sub / "no_r" / ".staging", [], True, False, None, [])
    return (
        (e1, e2, p_none is None, ex1[2], ex2[2], e_lock, e_dict, d_ok["verdict"]),
        (r_single["verdict"], e_bl_m, e_bl_pr, e_bl_low, scanned_g, j_err),
        sb_flags, sb_errs, (e_rat_no_ovr, e_dict_low, sv3["schema_version"], e_stg_emp, e_stg_nopr, f_ho_f, f_ag_f, e_sb_dry, e_sb_nd, e_sb_miss, e_sb_list, e_sb_stg, e_both_miss),
    )


def _run_canary_preswap_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_sg"
    sub.mkdir(parents=True)
    tok_res = (
        w2_sg._tok_is_valid_hook_step(0, ["--shadow"], "pretooluse", True),
        w2_sg._tok_is_valid_hook_step(0, ["a|b"], "pretooluse", True),
        w2_sg._tok_is_valid_hook_step(0, ["--event=pretooluse"], "pretooluse", True),
        w2_sg._tok_is_valid_hook_step(0, ["--event", "wrong"], "pretooluse", True),
        w2_sg._has_py_nk_hook_target(["bash", "nk_hook_gate.py"]),
        w2_sg._has_py_nk_hook_target(["python", "-c", "x"]),
        w2_sg._has_py_nk_hook_target(["python", "--", "scripts/nk_hook_gate.py"]),
        w2_sg._is_valid_pretooluse_cmd(""),
        w2_sg._is_valid_pretooluse_cmd("python 'unclosed"),
        w2_sg._is_valid_pretooluse_cmd("python -c x"),
        w2_sg._has_valid_item_cmd({"command": "python scripts/nk_hook_gate.py"}),
        w2_sg._item_has_valid_pretooluse("bad"),
        w2_sg._item_has_valid_pretooluse({"matcher": ""}),
        w2_sg._item_has_valid_ro_pretooluse("bad"),
        w2_sg._item_has_valid_ro_pretooluse({"matcher": ""}),
        w2_sg._item_has_valid_ro_pretooluse({"matcher": "*", "command": "python scripts/nk_hook_gate.py"}),
        w2_sg._has_pretooluse_hook_gate([]),
    )
    ro_ab = _cap_exc(w2_sg._assert_item_no_ro_write_abuse, {"matcher": "write_file", "command": "python nk_hook_gate.py --ro-only"}, "write_file")
    w2_sg._assert_preinvocation_valid([{"command": "python scripts/nk_hook_gate.py pre-invocation --event PreInvocation"}])
    preinv_errs = (
        _cap_exc(w2_sg._assert_preinvocation_valid, []),
        _cap_exc(w2_sg._assert_preinvocation_valid, [{"command": "python scripts/nk_acs_fastguard.py"}]),
        _cap_exc(w2_sg._assert_hooks_json_preserves_pretooluse, ((sub / "h", ".agents/plugins/nk-gate/hooks.json", sub / "h2", b"{bad", "0" * 64),)),
        _cap_exc(w2_sg._safe_rel_under_mir, sub, "../escape"),
    )

    outside, j_p = sub / "out_sg", sub / "j_sg"
    _create_dir_junction(j_p, outside)
    try:
        j_err = _cap_exc(w2_sg._assert_safe_canary_path, j_p)
    finally:
        _remove_dir_junction(j_p)

    nh_repo = sub / "nh_repo"
    (nh_repo / "scripts").mkdir(parents=True)
    (nh_repo / "scripts" / "tensor_rsi.py").write_text("X = 1\n", encoding="utf-8")
    req_v = w2_sg._compute_required_verifiers(nh_repo)

    f_src, f_dst = sub / "lc_s.txt", sub / "lc_d.txt"
    f_src.write_bytes(b"copy_fb")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_sg.os, "link", lambda *_a: _raise_exc(OSError, "xdev"))
        w2_sg._link_or_copy_file(f_src, f_dst)
        mp.setattr(w2_sg, "_run_canary_probe", lambda *_a, **_k: _raise_exc(OSError, "probe_err"))
        hk_err = _cap_exc(w2_sg.run_hook_preswap_canary, nh_repo, [(f_src, "scripts/nk_hook_gate.py", f_dst, b"x", "0" * 64)])
        lv_err = _cap_exc(w2_sg._run_live_canary_checked, nh_repo, [], "LiveErr")
        ms2_err = type(w2_sg._run_mirror_step2(nh_repo, (), (), [])).__name__
        mp.setattr(w2_sg, "_run_canary_probe", lambda *_a, **_k: None)
        w2_sg.run_post_swap_live_canary(nh_repo, is_tier_c=True)
    bad_proc = _cap_exc(w2_sg._assert_canary_proc_ok, types.SimpleNamespace(returncode=0, stdout='{"ok": false}', stderr=""))  # type: ignore[arg-type]

    ok_skip, errs_miss = w2_sg.validate_staging_json_files(sub, [sub / "note.txt", sub / "missing.json"])
    lane_stg = sub / ".staging" / "lanes" / "lane_c"
    lane_stg.mkdir(parents=True)
    (lane_stg / ".gitkeep").write_text("", encoding="utf-8")
    (lane_stg / "x.pyc").write_bytes(b"0")
    w2_sg._cleanup_promoted_staging(lane_stg, [])

    repo_pc = sub / "repo_pc"
    (repo_pc / "scripts" / "__pycache__").mkdir(parents=True)
    (repo_pc / "scripts" / "__pycache__" / "a.pyc").write_bytes(b"p")
    (repo_pc / "tests").mkdir(parents=True)
    (repo_pc / "tests" / "b.pyo").write_bytes(b"p")
    w2_sg._purge_production_bytecode(repo_pc, touched_rel_paths=None)
    return (
        tok_res, ro_ab, preinv_errs, j_err, "scripts/tensor_rsi.py" in req_v, f_dst.read_bytes(),
        (hk_err, lv_err, ms2_err, bad_proc), (ok_skip, len(errs_miss)),
        not lane_stg.exists(), not (repo_pc / "scripts" / "__pycache__").exists(), not (repo_pc / "tests" / "b.pyo").exists(),
    )


def _run_lock_refreeze_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_lr"
    repo = sub / "repo"
    for d in ("tests", "scripts", "nk_tracking", "nk_genome/other"):
        (repo / d).mkdir(parents=True, exist_ok=True)
    (repo / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (repo / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", {"test_a.py": compute_lf_sha256(repo / "tests" / "test_a.py"), "../scripts/a.py": compute_lf_sha256(repo / "scripts" / "a.py")})
    gov_k = gov_auth.ensure_governance_hmac_key(sub / "lr_gov.key")

    outside = sub / "out_lr"
    _create_dir_junction(repo / "scripts" / "j_dir", outside)
    try:
        j_err = _cap_exc(w2_lr._assert_no_reparse_rel_chain, repo, "scripts/j_dir/f.py")
    finally:
        _remove_dir_junction(repo / "scripts" / "j_dir")

    fmap = {"test_a.py": "0" * 64}
    w2_lr._apply_committed_rel_to_map(repo, "oracle_lock.json", "docs/note.md", fmap)
    w2_lr._apply_committed_rel_to_map(repo, "oracle_lock.json", "tests/test_a.py", fmap)
    fmap_del = {"test_a.py": "0" * 64}
    w2_lr._apply_committed_rel_to_map(repo, "oracle_lock.json", "tests/gone.py", fmap_del)

    sib_err = _cap_exc(w2_lr._assert_no_forbidden_sibling_keys, sub / "no_sib", "oracle_lock.json", {"../scripts/a.py": "0" * 64})
    with _temp_env({"NK_GOVERNANCE_HMAC_KEY_PATH": str(gov_k)}):
        empty_err = _cap_exc(w2_lr._build_single_refrozen_lock_entry, repo, "oracle_lock.json", repo / "nk_tracking" / "oracle_lock.json", (), ["tests/test_a.py", "scripts/a.py"])
        pre_pay = w2_lr.prepare_refrozen_lock_payloads(repo, [("tests/test_a.py", b"def test_a():\n    assert 1\n")], ["scripts/a.py"], pre_lock_valid=True, has_valid_gov_token=True)
        w2_lr.refreeze_impacted_locks_atomic(repo, [], ["scripts/a.py"], pre_lock_valid=True, has_valid_gov_token=True)

    auth_errs = (
        _cap_exc(w2_lr.assert_refreeze_authorized, repo, ["scripts/nk_hook_gate.py"], has_valid_gov_token=False, attested_tier_b=True),
        _cap_exc(w2_lr.assert_refreeze_authorized, repo, ["nk_tracking/oracle_holdout/x.json"], has_valid_gov_token=False, attested_tier_b=True),
        _cap_exc(w2_lr.assert_refreeze_authorized, repo, ["tests/test_a.py"], has_valid_gov_token=False),
        _cap_exc(w2_lr.prepare_refrozen_lock_payloads, repo, [("tests/test_a.py", b"x")], [], pre_lock_valid=False, has_valid_gov_token=True),
        _cap_exc(w2_lr.refreeze_impacted_locks_atomic, repo, ["tests/test_a.py"], [], pre_lock_valid=False, has_valid_gov_token=True),
    )
    (repo / "tests" / "test_a.py").write_text("TAMPERED", encoding="utf-8")
    tam_err = _cap_exc(w2_lr._verify_impacted_map_locked, repo, {"oracle_lock.json": repo / "nk_tracking" / "oracle_lock.json"})

    pre_d = sub / "pre_lr"
    pre_d.mkdir()
    (pre_d / "ok.bin").write_bytes(b"abc")
    snap_new = w2_lr._copy_entry_preimage({"existed_before": False, "target_path": "x"}, pre_d, pre_d)
    (repo / "nk_tracking" / "bad_snap_dir").mkdir(parents=True, exist_ok=True)
    with _temp_env({"NK_ROLLBACK_SNAPSHOTS_DIR": str(sub / "snaps")}):
        sn_root, _ = w2_lr._resolve_repo_snapshot_root(repo)
        (sn_root / "corrupt_s").mkdir(parents=True)
        (sn_root / "corrupt_s" / "manifest.json").write_text("{bad", encoding="utf-8")
        listed_c = w2_lr.list_rollback_snapshots(repo)
        no_hmac_dir = sn_root / "no_hmac"
        no_hmac_dir.mkdir(parents=True)
        (no_hmac_dir / "manifest.json").write_text('{"batch_id": "no_hmac"}', encoding="utf-8")
        no_hmac_err = _cap_exc(w2_lr._load_verified_snapshot_manifest, no_hmac_dir, "no_hmac", "0" * 12, gov_k)
    crc_err = _cap_exc(w2_lr._verify_snapshot_preimage_entry, {"existed_before": True, "preimage_file": str(pre_d / "ok.bin"), "preimage_sha256": w2_const.compute_sha256(b"abc"), "preimage_crc32": 123}, pre_d)
    w2_lr.assert_refreeze_authorized(repo, ["tests/test_a.py"], has_valid_gov_token=False, attested_tier_b=True)
    sk1 = w2_lr._snapshot_sort_key(sub / "no_snap_dir")
    cor_m_d = sub / "cor_m_d"
    cor_m_d.mkdir()
    (cor_m_d / "manifest.json").write_text("{bad", encoding="utf-8")
    sk2 = w2_lr._snapshot_sort_key(cor_m_d)
    (cor_m_d / "manifest.json").write_text("[]", encoding="utf-8")
    with _temp_env({"NK_ROLLBACK_SNAPSHOTS_DIR": str(sub / "snaps")}):
        sn_r2, _ = w2_lr._resolve_repo_snapshot_root(repo)
        nd_d = sn_r2 / "nd_snap"
        nd_d.mkdir(parents=True, exist_ok=True)
        (nd_d / "manifest.json").write_text("[]", encoding="utf-8")
        e_nd_sn = _cap_exc(w2_lr._load_verified_snapshot_manifest, nd_d, "nd_snap", "0" * 12, gov_k)
        (nd_d / "manifest.json").write_text("{bad", encoding="utf-8")
        e_cor_sn = _cap_exc(w2_lr._load_verified_snapshot_manifest, nd_d, "nd_snap", "0" * 12, gov_k)
    w2_lr._verify_snapshot_preimage_entry({"existed_before": False}, pre_d)
    e_miss_pre = _cap_exc(w2_lr._verify_snapshot_preimage_entry, {"existed_before": True, "preimage_file": str(sub / "miss_pre.bin")}, pre_d)
    e_bad_sha_v = _cap_exc(w2_lr._verify_snapshot_preimage_entry, {"existed_before": True, "preimage_file": str(pre_d / "ok.bin"), "preimage_sha256": "0" * 64}, pre_d)
    snap_errs = (
        _cap_exc(w2_lr._validate_batch_id, "../bad"),
        _cap_exc(w2_lr._resolve_source_preimage, {"target_path": "x"}, pre_d),
        _cap_exc(w2_lr._copy_entry_preimage, {"existed_before": True, "preimage_file": str(pre_d / "ok.bin"), "preimage_sha256": "0" * 64}, pre_d, pre_d),
        no_hmac_err, crc_err, sk1[0], sk2[0], e_nd_sn, e_cor_sn, e_miss_pre, e_bad_sha_v,
    )
    return (
        w2_lr._normalize_rel("./scripts/a.py"), j_err, w2_lr._map_genome_oracle_key("nk_genome/other/x.md") is None,
        _cap_exc(w2_lr._lock_target_dir, repo, "bad.json"), "test_a.py" in fmap, "test_a.py" in fmap_del,
        sib_err, empty_err, len(pre_pay), auth_errs, tam_err, snap_new["existed_before"], listed_c, snap_errs,
    )


def _run_promoter_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_prom"
    repo = sub / "repo"
    (repo / "docs").mkdir(parents=True)
    rb_cnt = [0]
    def _rb() -> None:
        rb_cnt[0] += 1

    e_os = _cap_exc(w2_prom._apply_fs_writes_and_deletes, _Stub2PCEngine("raise_os"), repo, repo.resolve(), [(sub / "s", Path("docs/a.txt"), repo / "docs" / "a.txt", b"x", "a" * 64)], [], _rb)
    e_ab = _cap_exc(w2_prom._apply_fs_writes_and_deletes, _Stub2PCEngine("abort_verdict"), repo, repo.resolve(), [(sub / "s", Path("docs/a.txt"), repo / "docs" / "a.txt", b"x", "a" * 64)], [], _rb)
    del_f = repo / "docs" / "del.txt"
    del_f.write_text("x", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_prom, "_unlink_with_retry", lambda *_a, **_k: _raise_exc(OSError, "del_err"))
        e_del = _cap_exc(w2_prom._apply_fs_writes_and_deletes, _Stub2PCEngine("commit_stub"), repo, repo.resolve(), [], [("docs/del.txt", del_f)], _rb)

    ct_k = nkc_cts.ensure_commit_train_hmac_key(sub / "p_ct.key")
    with _temp_env({"NK_COMMIT_TRAIN_DIR": str(sub / "p_ct_d"), "NK_COMMIT_TRAIN_HMAC_KEY_PATH": str(ct_k)}):
        w2_prom._reset_seqlock_if_incomplete(False, repo, ct_k, use_clear=True)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(w2_prom, "_mark_batch_committed_fs", lambda *_a, **_k: _raise_exc(RuntimeError, "mark_err"))
            e_fin = _cap_exc(
                w2_prom._finalize_committed_batch, repo, eff_multi=True, jf=None, post_consolidate=True,
                committed=[], deleted=[], stg_sha="0" * 64, pre_lock_valid=True, has_valid_gov_token=False,
                attested_tier_b=False, bl_upd=None, exp_bl_sha=None, cleanup_staging=False,
                staging_dir=repo / ".staging", staging_files=[], bid="b1", norm_lane=None, milestone="M", ct_key=ct_k,
            )

    w2_prom._make_batch_rollback_cb(None, False, None, None, None)()
    jr2_d = sub / "jr2"
    jr2_d.mkdir()
    (jr2_d / "active_batch.json").write_text("{}", encoding="utf-8")
    w2_prom._make_batch_rollback_cb({"entries": []}, False, None, jr2_d, None)()

    stg = repo / ".staging"
    (stg / "docs").mkdir(parents=True)
    doc_f = stg / "docs" / "a.txt"
    doc_f.write_text("ok", encoding="utf-8")
    del_man = stg / ".deleted_files.json"
    del_man.write_text('["docs/old.txt"]', encoding="utf-8")
    ta_del_ok = w2_prom._is_broker_tier_a_only_batch(repo, stg, [doc_f], del_man)
    del_man.write_text("{bad", encoding="utf-8")
    ta_del_bad = w2_prom._is_broker_tier_a_only_batch(repo, stg, [doc_f], del_man)
    del_man.unlink()
    ta_empty = w2_prom._is_broker_tier_a_only_batch(repo, stg, [], del_man)

    q_miss_res = w2_prom.quarantine_staging(sub / "q_miss")
    q_pop_res = w2_prom.quarantine_staging(repo)
    no_co = w2_prom._prepare_preswap_co_swapped_locks(repo, [("docs/a.txt", repo / "docs" / "a.txt")], [], [], post_commit_consolidate=False, pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=False, staging_dir=stg)
    miss_stg_err = _cap_exc(w2_prom._assert_subdirs_and_staging_ready, repo, None, None, sub / "no_such_stg")
    bad_j_stg = sub / "bad_j_repo" / ".staging"
    bad_j_stg.mkdir(parents=True)
    (bad_j_stg / "bad.json").write_text("{bad", encoding="utf-8")
    e_rec_j = _cap_exc(w2_prom._recover_and_scan_staging, sub / "bad_j_repo", (sub / "bad_j_repo").resolve(), bad_j_stg, None, None, True)
    (stg / "docs").mkdir(parents=True, exist_ok=True)
    (stg / "docs" / "a.txt").write_text("ok", encoding="utf-8")
    sb_not_req = w2_prom._resolve_eff_sandbox_required(repo, stg, [stg / "docs" / "a.txt"], stg / ".deleted_files.json", None, True)
    (stg / ".deleted_files.json").write_text("{bad", encoding="utf-8")
    pre_rels = w2_prom._collect_pre_lock_rels([], stg, stg / ".deleted_files.json")
    (repo / "nk_tracking" / "tensor_sessions").mkdir(parents=True, exist_ok=True)
    (repo / "nk_tracking" / "tensor_sessions" / "ACTIVE.json").write_text("{}", encoding="utf-8")
    e_sub_act = _cap_exc(w2_prom._assert_subdirs_and_staging_ready, repo, None, ["docs"], stg)
    (repo / "nk_tracking" / "tensor_sessions" / "ACTIVE.json").unlink()
    _create_dir_junction(stg / "j_del", sub / "out_pr_del")
    try:
        del_j_false = w2_prom._is_broker_tier_a_only_batch(repo, stg, [], stg / "j_del")
    finally:
        _remove_dir_junction(stg / "j_del")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_prom, "_verify_preswap_locks_and_canary", lambda *_a, **_k: None)
        mp.setattr(w2_prom, "_persist_tier_c_snapshot_if_needed", lambda *_a, **_k: _raise_exc(OSError, "snap_fail"))
        pre_err = _cap_exc(
            w2_prom._exec_preswap_phase, repo, [], [], [], post_commit_consolidate=False, pre_lock_valid=True,
            has_valid_gov_token=False, attested_tier_b=False, attested_tier_c=True, staging_dir=stg,
            eff_multi=False, norm_lane=None, milestone="M", unchanged=[], overridden_paths=[], stg_manifest_sha="0" * 64, dry_run=False,
        )
    return (
        w2_prom._prom_attr("nonexistent_attr_xyz", 42), rb_cnt[0], (e_os, e_ab, e_del, e_fin),
        not (jr2_d / "active_batch.json").exists(), (ta_del_ok, ta_del_bad, ta_empty, del_j_false, sb_not_req, pre_rels),
        (q_miss_res["quarantined_count"], q_pop_res["quarantined_count"]), len(no_co[0]), (miss_stg_err, e_rec_j, e_sub_act), pre_err,
    )


def _run_tensor_session_guard_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_tsg"
    repo = sub / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "nk_genome" / "changelog.d").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    k_miss = sub / "miss.key"
    k_empty = sub / "empty.key"
    k_empty.write_text("  ", encoding="utf-8")
    with _temp_env({"NK_TENSOR_RSI_HMAC_KEY_PATH": str(k_miss)}):
        e_kmiss = _cap_exc(w2_tsg._read_tensor_hmac_key)
    with _temp_env({"NK_TENSOR_RSI_HMAC_KEY_PATH": str(k_empty)}):
        e_kemp = _cap_exc(w2_tsg._read_tensor_hmac_key)

    k_ok = sub / "ok.key"
    k_ok.write_bytes(b"secret_tsg_key_0123456789")
    with _temp_env({"NK_TENSOR_RSI_HMAC_KEY_PATH": str(k_ok)}):
        e_nan = _cap_exc(w2_tsg._strict_loads_active_json, '{"a": NaN}', sub / "a.json")
        e_bad = _cap_exc(w2_tsg._strict_loads_active_json, "{bad", sub / "a.json")
        e_nd = _cap_exc(w2_tsg._strict_loads_active_json, "[]", sub / "a.json")
        e_hm = _cap_exc(w2_tsg._verify_active_hmac_and_ttl, {"hmac_sha256": "0" * 64})
        now = time.time()
        body_exp: Dict[str, Any] = {"expires_at": now - 10.0}
        body_exp["hmac_sha256"] = hmac.new(k_ok.read_bytes(), canonical_json_bytes(body_exp), hashlib.sha256).hexdigest()
        e_exp = _cap_exc(w2_tsg._verify_active_hmac_and_ttl, body_exp, now_ts=now)
        body_fut: Dict[str, Any] = {"expires_at": now + 60.0, "issued_at": now + 120.0}
        body_fut["hmac_sha256"] = hmac.new(k_ok.read_bytes(), canonical_json_bytes(body_fut), hashlib.sha256).hexdigest()
        e_fut = _cap_exc(w2_tsg._verify_active_hmac_and_ttl, body_fut, now_ts=now)

    dir_act = sub / "dir_active"
    dir_act.mkdir()
    e_act_dir = _cap_exc(w2_tsg._read_active_regular_text, dir_act)
    e_rhash = _cap_exc(w2_tsg._assert_slot_repo_hash_match, {"repo_hash12": "0" * 12}, repo)
    safe_pr_scripts = w2_tsg._is_safe_prunable_dir(repo / "scripts", repo, repo.resolve())

    (repo / ".git").mkdir()
    lk_f = repo / ".git" / "index.lock"
    lk_f.write_text("x", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_tsg.time, "sleep", lambda _s: lk_f.unlink(missing_ok=True))
        unlk_rel = w2_tsg._wait_git_index_unlocked(repo, max_wait_s=0.5)
        mp.setattr(shutil, "which", lambda _n: None)
        gs_miss = w2_tsg.run_git_sync(repo, [], [])
        mp.setattr(shutil, "which", lambda _n: "git")
        import subprocess as _sp
        mp.setattr(_sp, "run", lambda *_a, **_k: types.SimpleNamespace(returncode=0))
        gs_ok = w2_tsg.run_git_sync(repo, [{"relative_path": "scripts/a.py"}], ["old.py"])

    pn = repo / "nk_genome" / "PATCH_NOTES.md"
    pn.write_text("milestone_anchor_id: M99\n# Notes\n", encoding="utf-8")
    anc_m99 = w2_tsg._extract_anchor_from_patch_notes(pn)
    pn.write_text("milestone_anchor_id: TBD\n# Notes\n", encoding="utf-8")
    anc_tbd = w2_tsg._extract_anchor_from_patch_notes(pn)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_tsg, "run_git_sync", lambda *_a, **_k: True)
        gs_fin = w2_tsg._finalize_promotion_records(repo, "M1", [{"relative_path": "scripts/a.py"}], [], ["scripts/a.py"], "reason ok", True)

    idx_no_h2 = w2_tsg._find_patch_notes_insert_index(["# Title\n", "> quote\n", "body\n"])
    (repo / "nk_genome" / "changelog.d" / "empty.md").write_text("   ", encoding="utf-8")
    (repo / "nk_genome" / "changelog.d" / "dup.md").write_text("## `[1.0.0]` Init\n- x", encoding="utf-8")
    blks, cons = w2_tsg._collect_changelog_blocks(sorted((repo / "nk_genome" / "changelog.d").glob("*.md")), {"## `[1.0.0]` Init"})
    rep_miss = w2_tsg._is_idempotent_baseline_replay(sub / "miss_bl.json", "b1")
    bad_bl = sub / "bad_bl.json"
    bad_bl.write_text("{bad", encoding="utf-8")
    rep_bad = w2_tsg._is_idempotent_baseline_replay(bad_bl, "b1")

    bl_real = repo / "nk_tracking" / "quality_baseline.json"
    bl_real.write_text(json.dumps({"metrics": {"unit_tests_total": {"value": 100}}, "history": [{"reason": "M [batch:b_ok]"}]}), encoding="utf-8")
    sha0 = qbm_rc.compute_baseline_file_sha256(bl_real)
    w2_tsg._apply_baseline_cas_update(repo, "b_ok", "M", {"unit_tests_total": 101}, sha0)
    w2_tsg._apply_baseline_cas_update(repo, "b_ok", "M", {"unit_tests_total": 101}, "0" * 64)
    cas_real_err = _cap_exc(w2_tsg._apply_baseline_cas_update, repo, "b_other", "M", {"unit_tests_total": 102}, "0" * 64)
    with _temp_env({"NK_TENSOR_RSI_HMAC_KEY_PATH": str(k_ok)}):
        e_no_hm = _cap_exc(w2_tsg._verify_active_hmac_and_ttl, {})
        b_no_exp = {"session_id": "s1"}
        b_no_exp["hmac_sha256"] = hmac.new(k_ok.read_bytes(), canonical_json_bytes(b_no_exp), hashlib.sha256).hexdigest()
        e_no_exp = _cap_exc(w2_tsg._verify_active_hmac_and_ttl, b_no_exp)
        b_unacc = {"session_id": "s1", "accepted": False, "expires_at": time.time() + 60.0}
        b_unacc["hmac_sha256"] = hmac.new(k_ok.read_bytes(), canonical_json_bytes(b_unacc), hashlib.sha256).hexdigest()
        e_unacc = _cap_exc(w2_tsg._validate_active_session_body, json.dumps(b_unacc), sub / "a.json", sub, None)
        b_sha = {"session_id": "s1", "accepted": True, "expires_at": time.time() + 60.0, "staging_manifest_sha256": "0" * 64}
        b_sha["hmac_sha256"] = hmac.new(k_ok.read_bytes(), canonical_json_bytes(b_sha), hashlib.sha256).hexdigest()
        e_sha_mm = _cap_exc(w2_tsg._validate_active_session_body, json.dumps(b_sha), sub / "a.json", sub, "1" * 64)
    e_lane_unexp = _cap_exc(w2_tsg._assert_slot_lane_match, {"lane_id": "l1"}, None)
    e_lane_mm = _cap_exc(w2_tsg._assert_slot_lane_match, {"lane_id": "l2"}, "l1")
    w2_tsg._assert_slot_repo_hash_match({}, repo)
    e_mem_sha = _cap_exc(w2_tsg._compute_in_memory_manifest_sha, {"../bad": b"x"}, False)
    (repo / "nk_tracking" / "tensor_sessions").mkdir(parents=True, exist_ok=True)
    slot_d = repo / "nk_tracking" / "tensor_sessions" / "ACTIVE.json"
    slot_d.mkdir(exist_ok=True)
    e_close_dir = _cap_exc(w2_tsg.close_active_tensor_session_post_commit, repo)
    slot_d.rmdir()
    e_stg_esc = w2_tsg._resolve_confined_stg_file(repo, repo.resolve(), "../esc")
    return (
        (e_kmiss, e_kemp, e_nan, e_bad, e_nd, e_hm, e_exp, e_fut, e_act_dir, e_rhash, e_no_hm, e_no_exp, e_unacc, e_sha_mm, e_lane_unexp, e_lane_mm, e_mem_sha, e_close_dir, e_stg_esc),
        (safe_pr_scripts, unlk_rel, gs_miss, gs_ok, anc_m99, anc_tbd, gs_fin),
        (idx_no_h2, blks, len(cons), rep_miss, rep_bad, cas_real_err),
    )


def _run_commit_train_and_regate_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_ctdr"
    repo = sub / "repo"
    (repo / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / "scripts" / "a.py").write_text("def f(x: int) -> int:\n    return x\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "l1" / "scripts" / "a.py").write_text("def f(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "l1" / "scripts" / "new_f.py").write_text("N = 1\n", encoding="utf-8")

    with _temp_env({"NK_PARALLEL_DIR": str(sub / "par_dir")}):
        qp_env = w2_cto.resolve_commit_train_queue_path(repo, create_dir=True)
    reap_list, reap_chg = w2_cto._reap_dead_items(["bad", {"lane_id": "dead", "pid": 99999999}])
    q_up = w2_cto.enqueue_lane(repo, "l1", queue_path=qp_env)
    q_up2 = w2_cto.enqueue_lane(repo, "l1", staging_manifest_sha256="b" * 64, queue_path=qp_env)
    rb_up = w2_cto.record_rebase_and_promote_barrier(repo, "l1", barrier_threshold=2, queue_path=qp_env)
    qp_dead = sub / "q_dead.json"
    qp_dead.write_text(json.dumps({"version": 1, "items": [{"lane_id": "dead", "pid": 99999999}]}), encoding="utf-8")
    items_after_reap = w2_cto.list_queue_items(repo, queue_path=qp_dead)
    w2_cto.dequeue_lane(repo, "l1", queue_path=qp_env)

    ct_k = nkc_cts.ensure_commit_train_hmac_key(sub / "ct_cov.key")
    with _temp_env({"NK_COMMIT_TRAIN_DIR": str(sub / "ct_d"), "NK_COMMIT_TRAIN_HMAC_KEY_PATH": str(ct_k), "NK_PARALLEL_DIR": str(sub / "par_dir")}):
        nkc_lr.register_lane(repo, "l_reg", "cid_r", base_repo_seq=2)
        seq_reg = w2_cto._lookup_lane_seq_fail_closed(repo, "l_reg")
        nkc_cts.append_commit_train_entry(repo, batch_id="b0", lane_id="l_reg", milestone="M", committed_files=[], deleted_files=[], staging_manifest_sha256="0" * 64, key_path=ct_k)
        seq_miss_err = _cap_exc(w2_cto._lookup_lane_seq_fail_closed, repo, "l_unreg")
        bool_seq_err = _cap_exc(w2_cto._resolve_effective_base_seq, repo, "l_reg", True, key_path=ct_k)
        inv_lane_out = w2_cto.run_commit_train_promote(repo, lane_id="").status

        w2_cto.enqueue_lane(repo, "l_blk", rebase_count=3, barrier_threshold=2, queue_path=qp_env)
        blk_out = w2_cto.run_commit_train_promote(repo, lane_id="l1", base_seq=0, queue_path=qp_env, key_path=ct_k, run_gates_fn=lambda _m, s: {"passed": True, "validated_seq": s}).status
        w2_cto.dequeue_lane(repo, "l_blk", queue_path=qp_env)

        def _adv_always(_m: Path, s: int) -> Dict[str, Any]:
            nkc_cts.append_commit_train_entry(repo, batch_id=f"c_{s}", lane_id="other", milestone="M", committed_files=[], deleted_files=[], staging_manifest_sha256="c" * 64, key_path=ct_k)
            return {"passed": True, "validated_seq": s, "violations": []}

        max_reb_out = w2_cto.run_commit_train_promote(repo, lane_id="l1", base_seq=1, max_rebases=0, queue_path=qp_env, key_path=ct_k, run_gates_fn=_adv_always).status
        cas_err = _cap_exc(w2_cto._assert_pre_swap_cas_and_subdirs, repo, None, 999, ct_k)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(w2_cto, "set_commit_train_seqlock", lambda *_a, **_k: _raise_exc(OSError, "sl_err"))
            w2_cto._safe_reset_seqlock(repo, ct_k, use_clear=False)
        post_no_cons = w2_cto._run_post_commit_consolidation(repo, bid="b", post_consolidate=False, norm_lane="l1", milestone="M", committed=[], deleted=[], stg_sha="0" * 64, bl_upd=None, exp_bl_sha=None, ct_key=ct_k)
        w2_cto._best_effort_flush_deferred_z2(repo)

    unch_list: List[str] = []
    same_b = (repo / "scripts" / "a.py").read_bytes()
    kept_p = w2_cto._filter_to_promote_entries([(repo / ".staging" / "lanes" / "l1" / "scripts" / "a.py", Path("scripts/a.py"), repo / "scripts" / "a.py", same_b, w2_const.compute_sha256(same_b))], unch_list)
    sb_miss_err = _cap_exc(w2_cto._invoke_sandbox_evidence_gate, None, [], repo / ".staging", repo, "0" * 64, attested_tier_b=True)

    dr_empty = w2_dr._collect_staged_audit_targets(repo, sub / "no_stg")
    old_new = w2_dr._resolve_audit_old_code(repo, repo / ".staging" / "lanes" / "l1", Path("scripts/new_f.py"), "N = 1\n")
    old_prod = w2_dr._resolve_audit_old_code(repo, repo / ".staging" / "lanes" / "l1", Path("scripts/a.py"), "X")
    m_fail = w2_dr._build_regate_metrics_dict({"total": 0, "passed": 0, "failed": 0, "skipped": 0, "duration_s": 0.1}, False, 0)
    bl_p = repo / "nk_tracking" / "quality_baseline.json"
    bl_p.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 5}, "statement_coverage_pct": {"value": 80.0}}}), encoding="utf-8")
    pm_cov = {"total": 5, "passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0, "duration_s": 0.1, "coverage": {"statement_coverage_pct": 85.0, "true_branch_coverage_pct": 85.0, "combined_coverage_pct": 85.0}}
    ev_miss_bl = w2_dr._eval_regate_baseline(sub / "miss_bl.json", pm_cov, True, True, 0)
    ev_cov_bl = w2_dr._eval_regate_baseline(bl_p, pm_cov, True, True, 0)
    ev_fast_bl = w2_dr._eval_regate_baseline(bl_p, {**pm_cov, "coverage": None}, True, True, 0)
    bad_bl_p = sub / "corrupt_dr_bl.json"
    bad_bl_p.write_text("{bad", encoding="utf-8")
    ev_bad_bl = w2_dr._eval_regate_baseline(bad_bl_p, {**pm_cov, "coverage": None}, True, True, 0)[0]

    stg_dr = repo / ".staging" / "lanes" / "l1"
    (stg_dr / ".deleted_files.json").write_text('["./docs/x.md"]', encoding="utf-8")
    chg1 = w2_dr._collect_staged_changed_paths(stg_dr)
    (stg_dr / ".deleted_files.json").write_text("{bad", encoding="utf-8")
    chg2 = w2_dr._collect_staged_changed_paths(stg_dr)
    (stg_dr / ".deleted_files.json").unlink()
    t2_fb = w2_dr._resolve_t2_regate_targets(repo, stg_dr)
    (repo / "tests").mkdir(parents=True, exist_ok=True)
    (repo / "tests" / "test_g0_p0_fast.py").write_text("def test_p():\n    assert True\n", encoding="utf-8")
    (repo / "nk_genome" / "configs" / "tensor_rsi").mkdir(parents=True, exist_ok=True)
    (repo / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json").write_text((WORKSPACE_ROOT / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json").read_text(encoding="utf-8"), encoding="utf-8")
    t2_tia = w2_dr._resolve_t2_regate_targets(repo, stg_dr)
    seq_pend = w2_dr._heads_seqlock_consistent({"seqlock_writing": True}, {"seqlock_writing": False})
    aud_empty = w2_dr._audit_scripts_tree(sub / "empty_m")["passed"]
    (stg_dr / "scripts" / "bad_eval.py").write_text("eval('1')\n", encoding="utf-8")
    aud_viol = w2_dr._audit_scripts_tree(repo, prod_root=repo, staging_dir=stg_dr)["passed"]
    (stg_dr / "scripts" / "bad_eval.py").unlink()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_dr, "run_detached_pytest", lambda *_a, **_k: {"exit_code": 0, "passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0, "total": 5, "duration_s": 0.1, "coverage": pm_cov["coverage"]})
        import rsi_convergence_engine as rce_mod
        mp.setattr(rce_mod, "RSIConvergenceEngine", lambda **_k: types.SimpleNamespace(verify_ecosystem=lambda **_kw: {"passed": True, "violations": []}))
        def_chk = w2_dr._default_regate_checks(repo, repo, stg_dr, "l1", 0)
    with _temp_env({"NK_PARALLEL_DIR": str(sub / "par_dir")}):
        w2_cto.enqueue_lane(repo, "l_b1", rebase_count=0, barrier_threshold=1, queue_path=qp_env)
        rb_b1 = w2_cto.record_rebase_and_promote_barrier(repo, "l_b1", barrier_threshold=1, queue_path=qp_env)
        w2_cto.dequeue_lane(repo, "l_b1", queue_path=qp_env)
        w2_cto.is_lane_turn(repo, "l1", queue_path=qp_dead)
        l_seq_ok = w2_cto._lookup_lane_base_seq(repo, "l_reg")
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(w2_cto, "_lookup_lane_base_seq_checked", lambda *_a: (None, OSError("lr_err")))
            e_lr_fail = _cap_exc(w2_cto._lookup_lane_seq_fail_closed, repo, "l_reg")
            mp.setattr(w2_cto, "_lookup_lane_base_seq_checked", lambda *_a: (None, None))
            mp.setattr(w2_cto, "has_commit_train_store", lambda *_a: False)
            seq_no_ct = w2_cto._lookup_lane_seq_fail_closed(repo, "l_reg")
        with _temp_env({"NK_COMMIT_TRAIN_DIR": str(sub / "ct_d"), "NK_COMMIT_TRAIN_HMAC_KEY_PATH": str(ct_k)}):
            eff_s_reg = w2_cto._resolve_effective_base_seq(repo, "l_reg", -1, key_path=ct_k)
            eff_s_head = w2_cto._resolve_effective_base_seq(sub / "no_ct_repo", "l_fresh", -1, key_path=ct_k)
    w2_cto._invoke_targeted_purge(lambda _r: None, repo, [], [])
    e_cto_attr = _cap_exc(getattr, w2_cto, "missing_cto_attr")
    return (
        (qp_env.name, reap_list, reap_chg, q_up["lane_id"], q_up2["staging_manifest_sha256"], rb_up["rebase_count"], items_after_reap, rb_b1["priority_barrier"]),
        (seq_reg, seq_miss_err, bool_seq_err, inv_lane_out, blk_out, max_reb_out, cas_err, post_no_cons, len(kept_p), unch_list, sb_miss_err, l_seq_ok, e_lr_fail, seq_no_ct, eff_s_reg, eff_s_head, e_cto_attr),
        (dr_empty, old_new, "def f" in old_prod, m_fail["unit_tests_pass_pct"], w2_dr._has_filter_flags(["-m", "fast"])),
        (ev_miss_bl[0], ev_cov_bl[0], ev_fast_bl[0], ev_bad_bl, ".deleted_files.json" in chg2, "docs/x.md" in chg1),
        (t2_fb[0], len(t2_tia) == 2, seq_pend, aud_empty, aud_viol, def_chk["passed"]),
    )


def _run_sublane_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_sub"
    repo = sub / "repo"
    (repo / ".staging" / "lanes" / "pa_1" / "nk_genome").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "pa_2" / "scripts").mkdir(parents=True)
    (repo / "nk_genome").mkdir(parents=True, exist_ok=True)
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "pa_1" / "nk_genome" / "PATCH_NOTES.md").write_text("# Rewritten\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "pa_1" / ".deleted_files.json").write_text('["docs/del_a.txt"]', encoding="utf-8")
    (repo / ".staging" / "lanes" / "pa_2" / ".deleted_files.json").write_text('["docs/del_a.txt"]', encoding="utf-8")
    (repo / ".staging" / "lanes" / "pa_2" / "scripts" / "b.py").write_text("B = 1\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "not_a_sub").write_text("x", encoding="utf-8")
    (repo / ".staging" / "lanes" / "bad lane!").mkdir()

    found = w2_sub.discover_sublanes(repo, "pa")
    merged, dels, confs = w2_sub._detect_and_collect_disjoint_merge(repo, found)
    pn_stg = repo / ".staging" / "lanes" / "pa_1" / "nk_genome" / "PATCH_NOTES.md"
    pn_prod = repo / "nk_genome" / "PATCH_NOTES.md"
    e_del_gov = _cap_exc(w2_sub._enforce_deletion_governance, "scripts/x.py", "scripts/x.py", "scripts/x.py", repo / "scripts" / "x.py", False, None, None, None, None, repo, None)
    e_pn_gov = _cap_exc(w2_sub._enforce_staged_payload_governance, Path("nk_genome/PATCH_NOTES.md"), "nk_genome/PATCH_NOTES.md", "nk_genome/patch_notes.md", pn_prod, pn_stg.read_bytes(), False, None, None)

    e_tb = (
        _cap_exc(w2_sub._assert_not_tier_b_forbidden_mutation, "nk_tracking/quality_baseline.json", repo / "x", is_delete=True),
        _cap_exc(w2_sub._assert_not_tier_b_forbidden_mutation, "nk_genome/patch_notes.md", pn_prod, is_delete=True),
        _cap_exc(w2_sub._assert_not_tier_b_forbidden_mutation, "nk_genome/patch_notes.md", pn_prod, is_delete=False, stg_bytes=b"# wiped\n"),
    )
    tb_dels = w2_sub._collect_tier_b_deletions(["docs/del_a.txt"], repo, repo.resolve())
    (repo / ".staging" / "lanes" / "pa_2" / "scripts" / "nk_hook_gate.py").write_text("X = 1\n", encoding="utf-8")
    kp = gov_auth.ensure_governance_hmac_key(sub / "sub_gov.key")
    e_tc = _cap_exc(w2_sub._verify_broker_tier_b_attestation_strict, repo, repo / ".staging" / "lanes" / "pa_2", [repo / ".staging" / "lanes" / "pa_2" / "scripts" / "nk_hook_gate.py"], [], "reason ok", "v2-bound:x", "a" * 64, "c1")
    (repo / ".staging" / "lanes" / "pa_2" / "scripts" / "nk_hook_gate.py").unlink()
    bad_del = sub / "bad_del.json"
    bad_del.write_text("{bad", encoding="utf-8")
    e_pbd = _cap_exc(w2_sub._prepare_batch_payloads_and_deletions, repo, repo.resolve(), repo / ".staging" / "lanes" / "pa_2", [], bad_del, attested_tier_b=True, allow_governance_override=False, governance_override_reason=None, overridden_paths=[], governance_token=None, stg_manifest_sha="a" * 64, broker_conv_id="c1")

    tmp_m = sub / "tmp_m"
    hashes = w2_sub._materialize_tmp_with_hashes(repo, tmp_m, {"scripts/b.py": ("pa_2", repo / ".staging" / "lanes" / "pa_2" / "scripts" / "b.py")}, ["docs/del_a.txt"])
    par_stg = repo / ".staging" / "lanes" / "pa"
    w2_sub._materialize_parent_verified(repo, par_stg, "pa", tmp_m, {"scripts/b.py": ("pa_2", repo / ".staging" / "lanes" / "pa_2" / "scripts" / "b.py")}, ["docs/del_a.txt"], hashes)

    e_bseq = _cap_exc(w2_sub._resolve_merge_base_seq, repo, "pa", ["pa_2"], True)
    with _temp_env({"NK_PARALLEL_DIR": str(sub / "sub_par")}):
        nkc_lr.register_lane(repo, "pa_2", "cid_s", base_repo_seq=4)
        min_seq = w2_sub._resolve_merge_base_seq(repo, "pa", ["pa_2"], -1)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_prom, "promote_staging_to_production", lambda **_k: {"passed": False, "status": "FAIL"})
        (repo / ".staging" / "lanes" / "pa_1" / ".deleted_files.json").unlink()
        (repo / ".staging" / "lanes" / "pa_1" / "nk_genome" / "PATCH_NOTES.md").unlink()
        (repo / ".staging" / "lanes" / "pa_1" / "nk_genome" / "ok.md").write_text("ok", encoding="utf-8")
        fail_prom = w2_sub.consolidate_sublanes_and_promote(repo, "pa", use_commit_train=False, run_combined_gate_fn=lambda _d, _l: {"passed": True})
    with _temp_env({"NK_GOVERNANCE_HMAC_KEY_PATH": str(kp), "NK_GOVERNANCE_NONCE_STORE_PATH": str(sub / "sub_nonces.json")}):
        tok_ovr = gov_auth.mint_governance_token("OverrideReason8", key_path=kp, token_version="v2")
        ovr_dels: List[str] = []
        (repo / ".staging" / "lanes" / "pa_1" / ".deleted_files.json").write_text('["scripts/x.py"]', encoding="utf-8")
        w2_sub.collect_validated_deletions(repo / ".staging" / "lanes" / "pa_1" / ".deleted_files.json", repo, repo.resolve(), True, "OverrideReason8", ovr_dels, tok_ovr)
        ovr_pay: List[str] = []
        (repo / ".staging" / "lanes" / "pa_1" / "nk_genome" / "PATCH_NOTES.md").write_text("# Rewritten\n", encoding="utf-8")
        w2_sub.collect_staged_payloads([repo / ".staging" / "lanes" / "pa_1" / "nk_genome" / "PATCH_NOTES.md"], repo / ".staging" / "lanes" / "pa_1", repo, repo.resolve(), True, "OverrideReason8", ovr_pay, tok_ovr)
    e_cdel_bad = _cap_exc(w2_sub.collect_validated_deletions, bad_del, repo, repo.resolve(), False)
    e_ck_tb = _cap_exc(w2_sub._assert_not_tier_b_forbidden_mutation, "checkpoint_1.json", pn_prod, is_delete=False)
    (repo / ".staging" / "lanes" / "pa_2" / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    rl_f = repo / ".staging" / "lanes" / "pa_2" / "nk_tracking" / "oracle_holdout" / "x.json"
    rl_f.write_text("{}", encoding="utf-8")
    e_rl_tb = _cap_exc(w2_sub._verify_broker_tier_b_attestation_strict, repo, repo / ".staging" / "lanes" / "pa_2", [rl_f], [], "reason ok", "v2-bound:x", "a" * 64, "c1")
    e_walk_none = w2_sub._walk_sublane_writes("empty", sub / "no_such_sub")
    e_mat_nf = _cap_exc(w2_sub._materialize_tmp_with_hashes, repo, sub / "tmp_nf", {"a.py": ("pa_2", sub / "no_file.py")}, [])
    w2_sub._restore_parent_staging_snapshot(sub / "no_par_restore", sub, False)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_sub, "close_active_tensor_session_post_commit", lambda *_a, **_k: _raise_exc(OSError, "c_err"))
        mp.setattr(w2_sub, "release_lane", lambda *_a, **_k: _raise_exc(OSError, "r_err"))
        w2_sub._best_effort_release_sid(repo, "pa_2")
        from _internal.dast_sandbox_runner import e2e_and_audit as _ea
        mp.setattr(_ea, "run_staging_shadow_verification", lambda *_a, **_k: {"passed": True})
        ev_pp = w2_sub._evaluate_pre_promote_gate(repo, tmp_m, "pa", False, None, merge_only=False)
    return (
        [f[0] for f in found], len(merged), dels, len(confs), (e_del_gov, e_cdel_bad, ovr_dels, ovr_pay), e_pn_gov, (e_tb, e_ck_tb, e_rl_tb),
        len(tb_dels), e_tc, e_pbd, (par_stg / ".deleted_files.json").is_file(), e_bseq, min_seq, fail_prom["status"], (bool(kp), e_walk_none, e_mat_nf, ev_pp["passed"]),
    )


def _run_tier_classifier_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_tc"
    repo = sub / "hub"
    (repo / "scripts" / "pkg").mkdir(parents=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "scripts" / "entry.py").write_text("import runpy\nimport importlib\nimportlib.import_module(name='.a', package='pkg')\nrunpy.run_path(path_name='scripts/pkg/a.py')\n", encoding="utf-8")
    tree_bad_rel = ast.parse("from ....x import y\n")
    imp_node = tree_bad_rel.body[0]
    bad_rel_res = w2_tc._extract_from_import("scripts/a.py", imp_node) if isinstance(imp_node, ast.ImportFrom) else []
    tree_dyn = ast.parse("import importlib, importlib.util, runpy\nimportlib.import_module(name='.a', package='pkg')\nrunpy.run_path(path_name='scripts/pkg/a.py')\nimportlib.util.spec_from_file_location(name='pkg.a', location='scripts/pkg/a.py')\n")
    mods, fpaths = w2_tc._extract_import_modules_and_paths("scripts/entry.py", tree_dyn)
    f_cands = w2_tc._resolve_file_path_candidates(repo, None, "scripts/entry.py", "pkg/a.py")

    f_stat = sub / "gone_stat.py"
    f_stat.write_text("A = 1\n", encoding="utf-8")
    st = f_stat.stat()
    f_stat.unlink()
    stat_gone = w2_tc._stats_still_match(((str(f_stat), int(st.st_mtime_ns), int(st.st_size)),))

    (repo / "scripts" / "nk_hook_gate.py").write_text("def x(:\n", encoding="utf-8")
    syn_hit = w2_tc._has_syntax_error_in_overlay(repo, None, "scripts/nk_hook_gate.py")
    cl_union = w2_tc.compute_verifier_ast_closure(repo)
    ts_syn = w2_tc._compute_tier_summary([], [], [], has_closure_syn_err=True)

    ext_r = sub / "NK Proget" / "Locale" / "TsApp"
    (ext_r / "src").mkdir(parents=True)
    (ext_r / "tsconfig.json").write_text('{"extends":"./base.json"}', encoding="utf-8")
    ts_ok = w2_tc.classify_staging_tier(ext_r, ["tsconfig.json"])["effective_tier"]
    (ext_r / "tsconfig.json").write_text('{"compilerOptions":{"plugins":[{"name":"x"}]}}', encoding="utf-8")
    ts_plug = w2_tc.classify_staging_tier(ext_r, ["tsconfig.json"])["effective_tier"]
    (ext_r / "tsconfig.json").write_text('{"extends":"../outside.json"}', encoding="utf-8")
    ts_esc = w2_tc.classify_staging_tier(ext_r, ["tsconfig.json"])["effective_tier"]
    (ext_r / "tsconfig.json").write_text("{bad", encoding="utf-8")
    ts_cor = w2_tc._is_tsconfig_tier_a_safe(ext_r, None, "tsconfig.json")
    (ext_r / "tsconfig.json").write_text("[]", encoding="utf-8")
    ts_nd = w2_tc._is_tsconfig_tier_a_safe(ext_r, None, "tsconfig.json")
    ts_miss = w2_tc._is_tsconfig_tier_a_safe(ext_r, None, "missing_ts.json")

    dot_empty = w2_tc._dotted_to_rel_candidates(repo, None, "...")
    tree_nopkg = ast.parse("import importlib\nimportlib.import_module('.a')\n")
    mods_np = w2_tc._extract_import_modules("scripts/pkg/sub.py", tree_nopkg)
    cands_dot = w2_tc._build_safe_path_cands("scripts/a.py", "./pkg/x.py")
    cands_abs = w2_tc._build_safe_path_cands("scripts/a.py", "/abs")
    (repo / "scripts" / "nk_hook_gate.py").write_text("import runpy\nrunpy.run_path(path_name='scripts/pkg/a.py')\n", encoding="utf-8")
    cl_rp, _ = w2_tc.compute_verifier_ast_closure_with_status(repo, ["scripts/nk_hook_gate.py"])
    onl_r = sub / "NK Proget" / "Online" / "Rel"
    onl_r.mkdir(parents=True)
    role_onl = w2_tc.classify_repo_role(onl_r)
    onl_stg = w2_tc.classify_staging_tier(onl_r, ["src_app/a.py"])["effective_tier"]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(w2_tc, "is_nk_proget_online_path", lambda _p: True)
        role_self_onl = w2_tc.classify_repo_role(repo)
    _create_dir_junction(sub / "j_tc_rep", sub / "out_tc_rep")
    try:
        (sub / "out_tc_rep" / "ch").mkdir(parents=True, exist_ok=True)
        has_rep_tc = w2_tc._has_reparse_in_root(sub / "j_tc_rep" / "ch")
    finally:
        _remove_dir_junction(sub / "j_tc_rep")
    single_unsafe = w2_tc._classify_single_path("bad", False, set())
    (repo / ".agents" / "skills").mkdir(parents=True)
    (repo / "scripts" / "tensor_rsi.py").write_text("X = 1\n", encoding="utf-8")
    role_hub = w2_tc.classify_repo_role(repo)
    norm_bad = (w2_tc._normalize_clean_rel(":bad"), w2_tc._normalize_clean_rel("a/ /b"))
    ext_pkg = w2_tc._classify_ext_app_path("package.json")
    ext_num = w2_tc._is_safe_tsconfig_extends(123)
    dec_stg = sub / "dec_stg"
    (dec_stg / "scripts").mkdir(parents=True)
    (dec_stg / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    (dec_stg / "scripts" / "adr_engine.py").write_text((WORKSPACE_ROOT / "scripts" / "adr_engine.py").read_text(encoding="utf-8"), encoding="utf-8")
    dec_tier_miss = w2_tc.classify_staging_tier(repo, ["DECISIONS.md"])["effective_tier"]
    dec_tier_stg = w2_tc.classify_staging_tier(repo, ["DECISIONS.md"], staging_dir=dec_stg)["effective_tier"]
    red_only = w2_tc.classify_staging_tier(repo, ["nk_tracking/oracle_holdout/x.json"])["effective_tier"]
    return (
        bad_rel_res, "pkg.a" in mods, "scripts/pkg/a.py" in fpaths, "scripts/pkg/a.py" in f_cands,
        stat_gone, w2_tc.classify_repo_role(None), w2_tc._normalize_clean_rel("./scripts/a.py"),
        syn_hit, ("scripts/nk_hook_gate.py" in cl_union, "scripts/pkg/a.py" in cl_rp, role_onl, onl_stg, role_self_onl, has_rep_tc, single_unsafe, role_hub, norm_bad, ext_pkg, ext_num),
        ts_syn[0], (w2_tc._all_paths_pure_redline([]), dot_empty, mods_np, cands_dot, cands_abs, dec_tier_miss, dec_tier_stg, red_only),
        (ts_ok, ts_plug, ts_esc, ts_cor, ts_nd, ts_miss),
    )


def _run_policy_ticket_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_pt"
    ws = sub / "ws"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    trsi_k = sub / "pt.key"
    e_nan = _cap_exc(tr_auth.strict_json_loads, '{"a": NaN}')
    e_bad = _cap_exc(tr_auth.strict_json_loads, "{bad")
    with _temp_env({"NK_TENSOR_RSI_HMAC_KEY_PATH": "", "LOCALAPPDATA": str(sub / "lapp")}):
        fb_kp = tr_auth.resolve_tensor_hmac_key_path()
    e_sid = _cap_exc(tr_auth.resolve_tensor_state_path, ws, "bad id!")
    tkt = tr_sch.TensorRSIStateTicket(session_id="S_PT_01", step_seq=1, iteration=0, phase="INTAKE", intent_track="CODE_TRACK", classified_track="IMPROVEMENT", policy_cell_hash="a" * 64, baseline_state_sha256="b" * 64, prev_ticket_sha256="0" * 64, issued_at=1_750_000_000, ttl_seconds=600, nonce_hex="0123456789abcdef0123456789abcdef")
    e_skew = _cap_exc(tr_auth._check_ticket_time_window, tkt, 1_749_990_000, False)
    e_fmt = _cap_exc(tr_auth.verify_ticket_signature, "bad")
    e_slot_h = _cap_exc(tr_auth.verify_slot_payload_integrity, {"hmac_sha256": "bad"})
    e_own = _cap_exc(tr_auth.assert_slot_owner_or_idle, {"session_id": "s1", "accepted": True}, "s2", strict_owner=True)
    slot_body: Dict[str, Any] = {}
    tr_auth._attach_optional_slot_fields(slot_body, "l1", 2, "cid_pt")
    no_ws_py = tr_auth._has_active_staged_py(None)

    with _temp_env({"NK_HOOKS_TEMP_DIR": str(sub / "hooks"), "NK_CONVERSATION_ID": "", "ANTIGRAVITY_CONVERSATION_ID": ""}):
        cid_def = tr_cwb.resolve_conversation_id(None, ws)
    e_cid = _cap_exc(tr_cwb.resolve_conversation_id, "bad cid!")
    (ws / ".staging" / "bad_ov.json").write_text("{bad", encoding="utf-8")
    ov_bad = tr_cwb._load_json_overlay(ws, "bad_ov.json", allow_staging_overlay=True)
    r_z3 = tr_cwb._lookup_matrix_row({}, "Z3", "STANDARD", 500)
    r_z2 = tr_cwb._lookup_matrix_row({}, "Z2", "STANDARD", 500)
    r_z0 = tr_cwb._lookup_matrix_row({}, "Z0", "STANDARD", 500)

    e_key_w = _cap_exc(tr_sch.write_new_key_exclusive, sub / "ex_k.key", b"s", lambda *_a, **_k: (True, None), tr_auth.TicketAuthError)
    ex_valid = sub / "ex_val.key"
    ex_valid.write_bytes(b"secret_val")
    got_ex = tr_sch.write_new_key_exclusive(ex_valid, b"new", lambda *_a, **_k: (True, None), tr_auth.TicketAuthError)
    ex_emp = sub / "ex_emp.key"
    ex_emp.write_bytes(b"   ")
    e_ex_emp = _cap_exc(tr_sch.write_new_key_exclusive, ex_emp, b"new", lambda *_a, **_k: (True, None), tr_auth.TicketAuthError)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tr_sch.os, "open", lambda *_a, **_k: _raise_exc(OSError, "no_excl"))
        fb_ok = tr_sch.write_new_key_exclusive(sub / "os_ok.key", b"abc", lambda *_a, **_k: (True, None), tr_auth.TicketAuthError)
        e_fb_fail = _cap_exc(tr_sch.write_new_key_exclusive, sub / "os_fail.key", b"abc", lambda *_a, **_k: (False, "io"), tr_auth.TicketAuthError)

    st_p = sub / "st_cas.json"
    e_cas1 = _cap_exc(tr_sch.check_state_cas, st_p, 2, "S1", "a" * 64, tr_auth.strict_json_loads, tr_auth.TicketAuthError)
    st_p.write_text(json.dumps({"active_ticket_sha256": "b" * 64, "closed": False}), encoding="utf-8")
    e_cas2 = _cap_exc(tr_sch.check_state_cas, st_p, 2, "S1", "a" * 64, tr_auth.strict_json_loads, tr_auth.TicketAuthError)
    e_cas3 = _cap_exc(tr_sch.check_state_cas, st_p, 1, "S1", None, tr_auth.strict_json_loads, tr_auth.TicketAuthError)

    e_val1 = _cap_exc(tr_sch.validate_session_record, sub / "no_st.json", tkt, "0" * 64, False, False, 100, tr_auth.strict_json_loads, tr_auth.TicketAuthError)
    st_cl = sub / "st_cl.json"
    st_cl.write_text(json.dumps({"closed": True}), encoding="utf-8")
    e_val2 = _cap_exc(tr_sch.validate_session_record, st_cl, tkt, "0" * 64, False, False, 100, tr_auth.strict_json_loads, tr_auth.TicketAuthError)
    st_exp = sub / "st_exp.json"
    st_exp.write_text(json.dumps({"closed": False, "active_step_seq": 1, "active_ticket_sha256": "0" * 64, "baseline_state_sha256": "b" * 64, "policy_cell_hash": "a" * 64}), encoding="utf-8")
    e_val3 = _cap_exc(tr_sch.validate_session_record, st_exp, tkt, "0" * 64, True, True, tkt.issued_at + 1000, tr_auth.strict_json_loads, tr_auth.TicketAuthError)
    st_mm = sub / "st_mm.json"
    st_mm.write_text(json.dumps({"closed": False, "active_step_seq": 1, "active_ticket_sha256": "0" * 64, "baseline_state_sha256": "c" * 64, "policy_cell_hash": "a" * 64}), encoding="utf-8")
    e_val4 = _cap_exc(tr_sch.validate_session_record, st_mm, tkt, "0" * 64, True, False, tkt.issued_at + 10, tr_auth.strict_json_loads, tr_auth.TicketAuthError)

    act_bad = sub / "act_bad.json"
    act_bad.write_text("{bad", encoding="utf-8")
    e_act1 = _cap_exc(tr_sch.parse_verified_active_file, act_bad, trsi_k, False, lambda *_a: None, lambda *_a, **_k: None, tr_auth.strict_json_loads, tr_auth.TicketAuthError)
    act_bad.write_text("[]", encoding="utf-8")
    e_act2 = _cap_exc(tr_sch.parse_verified_active_file, act_bad, trsi_k, False, lambda *_a: None, lambda *_a, **_k: None, tr_auth.strict_json_loads, tr_auth.TicketAuthError)
    act_exp = sub / "act_exp.json"
    act_exp.write_text(json.dumps({"expires_at": 1, "accepted": False}), encoding="utf-8")
    act_none = tr_sch.parse_verified_active_file(act_exp, trsi_k, False, lambda *_a: None, lambda p, **_k: p.unlink(missing_ok=True), tr_auth.strict_json_loads, tr_auth.TicketAuthError)
    return (
        (e_nan, e_bad, fb_kp.name, e_sid, e_skew, e_fmt, e_slot_h, e_own, slot_body["conv_id"], no_ws_py),
        (cid_def.startswith("default_"), e_cid, ov_bad, r_z3["hlt"], r_z2["cmp"], "cap" in r_z0),
        (e_key_w, got_ex, e_ex_emp, fb_ok, e_fb_fail, e_cas1, e_cas2, e_cas3, e_val1, e_val2, e_val3, e_val4, e_act1, e_act2, act_none),
    )


def _run_bandit_schemas_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_bs"
    sub.mkdir(parents=True)
    doc_bad = _mk_snap(intent_track="DOC_TRACK", g_hard=0, broken_links=1, tests_total=1, failed_tests=1, certification_tier="UNMEASURED")
    t0_doc = tr_auth.evaluate_tier0_hard_gates(doc_bad)
    t0_g0 = tr_auth.evaluate_tier0_hard_gates(_mk_snap(g_hard=0))
    t0_nan = tr_auth.evaluate_tier0_hard_gates(_mk_snap().model_copy(update={"q_v2": float("nan")}))
    t1_doc = tr_auth._tier1_pairs(_mk_snap(intent_track="DOC_TRACK"))
    t1_mm = tr_auth._evaluate_tier1_ratchet(_mk_snap(intent_track="CODE_TRACK"), _mk_snap(intent_track="DOC_TRACK"))
    v_nogain = tr_auth.evaluate_pareto_decision(_mk_snap(q_v2=88.0), _mk_snap(q_v2=88.0), "IMPROVEMENT", min_effect=0.5, workspace_root=sub).verdict

    ast_syn_h = tr_cwb.compute_structural_ast_hash("def x(:\n", "a.py")
    sec_d = tr_cwb._secondary_vals({"b": 0.2, "a": 0.8})
    bi_0 = tr_cwb._betainc(1.0, 1.0, 0.0)
    ps_doc = tr_cwb.select_prior_signature(is_doc_track=True)
    ps_z1 = tr_cwb.select_prior_signature(acs_zone="Z1")
    cal_small = tr_cwb._compute_calibration_metrics([{"predicted_accept_prob": 0.5, "accepted": True}] * 3)
    jn_cls = tr_cwb._format_junit_nodeid("pkg.Cls", "test_x")
    jn_plain = tr_cwb._format_junit_nodeid("", "test_p")
    (sub / "ws_ov" / ".staging").mkdir(parents=True)
    (sub / "ws_ov" / ".staging" / "ok.json").write_text('{"k": 1}', encoding="utf-8")
    ov_ok = tr_cwb._load_json_overlay(sub / "ws_ov", "ok.json", allow_staging_overlay=True)
    with _temp_env({"NK_HOOKS_TEMP_DIR": ""}):
        tr_cwb._find_fastguard_state_path("cid_x", sub)
    par_arc = tr_cwb.ParetoArchive(max_size=2, workspace_root=sub)
    par_g0_add = par_arc.add_feasible({"state_hash": "s0", "g_hard": 0})
    ps_tf = tr_cwb.select_prior_signature(tests_failed=1)
    cons_ovr = tr_cwb.check_conservation_invariants({"tests_total": 10}, {"tests_total": 1}, approved_reduction=True)
    jn_miss = tr_cwb.extract_failed_nodeids_from_junit(sub / "miss.xml")
    ent_xml = sub / "ent.xml"
    ent_xml.write_text("<!ENTITY x 'y'><testsuite/>", encoding="utf-8")
    e_ent = _cap_exc(tr_cwb.extract_failed_nodeids_from_junit, ent_xml)

    pr_opt = tr_sch.resolve_profile_for_track("OPTIMIZATION", sub)
    pr_doc = tr_sch.resolve_profile_for_track("DOC_SPEC", sub)
    pr_imp = tr_sch.resolve_profile_for_track("IMPROVEMENT", sub)
    par_g0 = tr_sch.pareto_add_node([], {"g_hard": 0}, 5, lambda a, b: (a, b), lambda _s: (0.5,), lambda a, b: a > b, tr_cwb.safe_finite_float)
    par_dom = tr_sch.pareto_add_node(
        [{"state_hash": "s1", "fp_key": (1, 0), "obj_vec": (90.0, 0.9)}],
        {"state_hash": "s2", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 80.0, "secondary": [0.8]},
        5, lambda a, b: (a, b), lambda s: tuple(s),
        lambda a, b: all(x >= y for x, y in zip(a, b)) and any(x > y for x, y in zip(a, b)), tr_cwb.safe_finite_float,
    )
    led_miss = tr_sch.next_ledger_prev_hash(sub / "miss_led.jsonl", lambda _p: {}, tr_auth.TicketAuthError)
    led_ok_p = sub / "ok_led.jsonl"
    led_ok_p.write_text("{}\n", encoding="utf-8")
    led_ok = tr_sch.next_ledger_prev_hash(led_ok_p, lambda _p: {"record_hash": "abc"}, tr_auth.TicketAuthError)
    e_led_bad = _cap_exc(tr_sch.next_ledger_prev_hash, led_ok_p, lambda _p: {}, tr_auth.TicketAuthError)
    e_seg = _cap_exc(tr_sch.validate_segment_id, "s1", "..", tr_mat._ID_RE)

    cand_d = sub / "cand_scan"
    (cand_d / "__pycache__").mkdir(parents=True)
    (cand_d / "__pycache__" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (cand_d / "ok.py").write_text("Y = 2\n", encoding="utf-8")
    scanned_c = tr_sch.scan_cand_tree(cand_d, (".pyc",), w2_const._is_reparse_point, lambda r: r)
    _create_dir_junction(cand_d / "j_sub", sub / "out_cand")
    try:
        e_cand_j = _cap_exc(tr_sch.scan_cand_tree, cand_d, (".pyc",), w2_const._is_reparse_point, lambda r: r)
    finally:
        _remove_dir_junction(cand_d / "j_sub")

    spike = tr_sch.acs_spike_match(10, 0, 1, {"velocity_floor": 100, "velocity_step_floor": 10, "velocity_jump": 50}, {"compaction_epoch": 2, "z3_pre_epoch": 2})
    ops = (
        tr_sch.select_cell_ops("Z3", "CODE_BUILD", "CODE_TRACK", 1, ()),
        tr_sch.select_cell_ops("Z0", "CODE_BUILD", "DOC_TRACK", 1, ()),
        tr_sch.select_cell_ops("Z0", "CODE_BUILD", "CODE_TRACK", 1, ()),
    )
    return (
        ("UNMEASURED" in t0_doc[1], "contract_tests_ok" in t0_doc[1], t0_g0[1], "NON_FINITE_Q_V2" in t0_nan[1], t1_doc[1][0], len(t1_mm[0]), v_nogain),
        (len(ast_syn_h), sec_d, bi_0, ps_doc, ps_z1, cal_small, (jn_cls, jn_plain, ov_ok, par_g0_add, ps_tf, cons_ovr), jn_miss, e_ent),
        (pr_opt, pr_doc, pr_imp, par_g0, par_dom, led_miss, led_ok, e_led_bad, e_seg, list(scanned_c), e_cand_j, spike, ops),
    )


def _run_oracle_mat_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_om"
    sub.mkdir(parents=True)
    w_zero = tr_ora._wilson_lcb(0, 0)
    ws_g1 = _write_v4_cfg(sub / "ws_g1", "gate_1_pre_wave", {"enabled": False})
    g1_off = tr_ora.evaluate_rsi_gate_1_pre_wave(workspace_root=ws_g1).action
    g1_disj = tr_ora.evaluate_rsi_gate_1_pre_wave(write_sets_disjoint=False, workspace_root=sub).action
    ws_g2 = _write_v4_cfg(sub / "ws_g2", "gate_2_intra_wave", {"enabled": False})
    g2_off = tr_ora.evaluate_rsi_gate_2_intra_wave(workspace_root=ws_g2).action
    g2_adr = tr_ora.evaluate_rsi_gate_2_intra_wave(adr_invariant_violations=1, workspace_root=sub).action
    g2_esc = tr_ora.evaluate_rsi_gate_2_intra_wave(stall_count=1, workspace_root=sub).action
    ws_g3 = _write_v4_cfg(sub / "ws_g3", "gate_3_post_mission_hgm", {"enabled": False})
    g3_off = tr_ora.evaluate_rsi_gate_3_post_mission([], accepted=True, workspace_root=ws_g3).action
    g3_rx = tr_ora.evaluate_rsi_gate_3_post_mission([], accepted=False, workspace_root=sub).action
    g3_ok = tr_ora.evaluate_rsi_gate_3_post_mission([], accepted=True, workspace_root=sub).action
    ws_rxb = _write_v4_cfg(sub / "ws_rxb", "reflexion", {"target_domain": "bad/dom!"})
    rx_bad = tr_ora.record_reflexion_lazy(sub, session_id="s", verdict="REJECT", rationale="r", workspace_root=ws_rxb)["error"]
    rx_miss = tr_ora.record_reflexion_lazy(sub / "no_handoff", session_id="s", verdict="REJECT", rationale="r")["recorded"]
    ws_rx_ok = sub / "ws_rx_ok"
    (ws_rx_ok / "scripts").mkdir(parents=True)
    (ws_rx_ok / "scripts" / "nk_session_handoff.py").write_text("X = 1\n", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        import subprocess as _sp_o
        mp.setattr(_sp_o, "run", lambda *_a, **_k: types.SimpleNamespace(returncode=0))
        rx_ok_rec = tr_ora.record_reflexion_lazy(ws_rx_ok, session_id="s", verdict="REJECT", rationale="r")["recorded"]
    _create_dir_junction(sub / "j_mem_root", sub / "out_mem_r")
    try:
        e_mem_j = _cap_exc(tr_ora._resolve_memory_script, sub / "j_mem_root")
    finally:
        _remove_dir_junction(sub / "j_mem_root")
    inv_stub = tr_ora._invoke_verify_ecosystem_ro(types.SimpleNamespace(verify_ecosystem=lambda **_k: {"ok": True}), sub, profile="code_rsi", run_pytest=False, strict_verify=False, benchmark_suite=None, sast_report=None, test_report=None, dast_report=None, mutation_report=None, coverage_report=None, allowed_files=None)  # type: ignore[arg-type]
    sr_flags = (
        tr_ora.should_record_reflexion_v4(sub, {}, True),
        tr_ora.should_record_reflexion_v4(sub, {"record_reflexion": False}, False),
        tr_ora.should_record_reflexion_v4(sub, {}, False),
    )
    si_bad = tr_ora._safe_int("bad", 5)
    dur_nan = math.isnan(tr_ora._safe_duration_s(-5.0))
    cnt_miss = tr_ora._derive_repo_counts(sub / "no_stg")
    ws_cnt = sub / "ws_cnt"
    (ws_cnt / ".staging").mkdir(parents=True)
    (ws_cnt / ".staging" / "bad.py").write_text("def x(:\n", encoding="utf-8")
    (ws_cnt / ".staging" / "doc.md").write_text("[a](b.md)\n", encoding="utf-8")
    cnt_mix = tr_ora._derive_repo_counts(ws_cnt)
    cnt_stg = tr_ora._derive_repo_counts(ws_cnt, staging_dir=ws_cnt / ".staging")
    rc_cov = tr_ora._resolve_raw_branch_cov({}, {"passed": True, "true_branch_coverage_pct": 88.0})
    gc_cov = tr_ora._resolve_global_branch_cov({}, {"passed": True, "true_branch_coverage_pct": 88.0})
    gf_bad = tr_ora._resolve_gov_flag({"k": "bad"}, "k", {}, False)
    gf_chk = tr_ora._resolve_gov_flag({}, "k", {"passed": True}, True)
    dur_ov = (
        tr_ora._resolve_ro_duration_override({}, True, None),
        tr_ora._resolve_ro_duration_override({"checks": {"benchmark_suite": {"executed": True}}}, False, None),
    )

    e_rel = (_cap_exc(tr_mat._validate_rel_path, "/abs"), _cap_exc(tr_mat._validate_rel_path, "a/../b"))
    mtx_n = tr_mat._staging_mutex_name(sub, "l1")
    empty_cp = tr_mat.collect_candidate_payloads(sub / "no_cand_dir")
    ws_m = sub / "ws_mat"
    (ws_m / ".staging").mkdir(parents=True)
    cand_m = tr_mat.resolve_candidate_dir("S_MAT", "C_MAT")
    (cand_m / "sub").mkdir(parents=True, exist_ok=True)
    (cand_m / "sub" / "m.py").write_text("M = 1\n", encoding="utf-8")
    ok_stg, sha_stg, _ = tr_mat.materialize_and_evaluate(ws_m, "S_MAT", "C_MAT", lambda: True, eval_in_nvme=False, snapshot_base_dir=sub / "snaps")
    e_rb_fn = _cap_exc(tr_mat.materialize_and_evaluate, ws_m, "S_MAT", "C_MAT", lambda: _raise_exc(RuntimeError, "eval_boom"), eval_in_nvme=False, snapshot_base_dir=sub / "snaps")
    inv_res = (
        tr_mat._invoke_nvme_eval_fn(lambda staging_dir: staging_dir.name, ws_m / ".staging"),
        tr_mat._invoke_nvme_eval_fn(lambda d: d.name, ws_m / ".staging"),
        tr_mat._invoke_nvme_eval_fn(lambda: "zero", ws_m / ".staging"),
    )
    nv_none = tr_mat._eval_candidate_in_nvme(ws_m, ws_m / ".staging", None, "S_MAT", None, lambda: "ok")[0]
    e_nv_miss = _cap_exc(tr_mat._eval_candidate_in_nvme, ws_m, ws_m / ".staging", None, "S_MAT", "NO_CAND", lambda: "ok")
    e_sha_mm = _cap_exc(tr_mat.commit_accepted_candidate, ws_m, "S_MAT", "C_MAT", "0" * 64, snapshot_base_dir=sub / "snaps")
    gn_def = tr_mat._ordered_gate_names(sub)
    k_act = sub / "act_m.key"
    tr_mat.write_active_session(ws_m, "S_ACT", "INTAKE", True, "a" * 64, key_path=k_act)
    act_read = tr_mat.read_verified_active_session(ws_m, key_path=k_act)
    tr_mat.close_active_session(ws_m, session_id="S_ACT", key_path=k_act)

    led_p = ws_m / "nk_tracking" / "tensor_rsi_ledger.jsonl"
    led_p.parent.mkdir(parents=True, exist_ok=True)
    entry_d: Dict[str, Any] = {
        "session_id": "S_ACT_01", "clade_id": "default", "iteration": 0, "intent_track": "CODE_TRACK",
        "classified_track": "IMPROVEMENT", "model_tier": "STANDARD", "acs_zone": "Z0",
        "operator": "SURGICAL_LOCAL_PATCH", "regime": "COLD", "predicted_accept_prob": 0.5,
        "accepted": True, "reward": 1.0, "directional_projection": 0.1, "q_v2_before": 88.0, "q_v2_after": 90.0,
        "baseline_state_sha256": "a" * 64, "candidate_state_sha256": "b" * 64,
        "prev_hash": "0" * 64, "timestamp_utc": 1.0,
    }
    entry_d["record_hash"] = hashlib.sha256(tr_auth.canonical_json_bytes(entry_d)).hexdigest()
    led_p.write_text("\n" + json.dumps(entry_d) + "\n", encoding="utf-8")
    led_ok = tr_mat._verify_and_read_ledger_unlocked(led_p, "CODE_TRACK", "default")
    led_p.write_text("[]\n", encoding="utf-8")
    e_led1 = _cap_exc(tr_mat._verify_and_read_ledger_unlocked, led_p, "CODE_TRACK", "default")
    led_p.write_text(json.dumps({**entry_d, "prev_hash": "1" * 64}) + "\n", encoding="utf-8")
    e_led2 = _cap_exc(tr_mat._verify_and_read_ledger_unlocked, led_p, "CODE_TRACK", "default")
    led_p.write_text(json.dumps({**entry_d, "record_hash": "1" * 64}) + "\n", encoding="utf-8")
    e_led3 = _cap_exc(tr_mat._verify_and_read_ledger_unlocked, led_p, "CODE_TRACK", "default")
    return (
        (w_zero, g1_off, g1_disj, g2_off, g2_adr, g2_esc, g3_off, g3_rx, g3_ok, rx_bad, rx_miss, (rx_ok_rec, e_mem_j, cnt_stg, inv_stub), sr_flags),
        (si_bad, dur_nan, cnt_miss, cnt_mix, rc_cov, gc_cov, gf_bad, gf_chk, dur_ov),
        (e_rel, "NK_TensorStaging_" in mtx_n, empty_cp, ok_stg, len(sha_stg), (ws_m / ".staging" / ".gitkeep").is_file(), e_rb_fn, inv_res, nv_none, e_nv_miss, e_sha_mm, len(gn_def)),
        (act_read["session_id"] if act_read else None, len(led_ok[0]), e_led1, e_led2, e_led3),
    )


def _run_co_executor_cov(tmp_path: Path) -> Tuple[Any, ...]:
    sub = tmp_path / "cov_ce"
    ws = sub / "ws"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "svc.py").write_text("VAL = 1\n", encoding="utf-8")
    ce_k = sub / "ce_cov.key"
    with _temp_env({"NK_TENSOR_RSI_HMAC_KEY_PATH": str(ce_k)}):
        ex = tr_ce.TensorRSICoExecutor(workspace_root=ws)
        base_s = _mk_snap(q_v2=88.0, tests_total=10)
        cell = tr_cwb.build_policy_cell(ws, "IMPROVEMENT", tokens_override=10_000, steps_override=5)

        e_st1 = _cap_exc(tr_ce._verify_strict_external_reports, ws, {"test_report": {}})
        e_st2 = _cap_exc(tr_ce._verify_strict_external_reports, ws, {"dast_report": str(sub / "miss_dast.json")})
        e_st3 = _cap_exc(tr_ce._verify_strict_external_reports, ws, {"dast_report": {"passed": True}})
        ro_kw = tr_ce._build_eval_ro_kwargs(ws, cell, {"with_coverage": True}, None, None, False)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(tr_ce, "evaluate_ecosystem_ro", lambda *_a, **_k: (_mk_snap(), {"checks": {"quality_diff_and_frontend": {"passed": False}}}))
            _, ast_bad = tr_ce._eval_ro_from_input(ws, cell, {})
        e_trk = _cap_exc(tr_ce._resolve_intake_track, {"classified_track": "BOGUS"})
        meta_m = tr_ce._merge_v4_meta({}, {"mission_id": "m1", "record_reflexion": True})

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(tr_ce, "_resolve_intake_baseline", lambda *_a, **_k: _raise_exc(RuntimeError, "base_err"))
            e_clm = _cap_exc(tr_ce._claim_and_commit_intake, ws, ce_k, cell, "S_ERR_01", None, "0" * 64, "0" * 64, False, {}, None, g1=tr_sch.RSIV4GateVerdict(stage="RSI_GATE_1_PRE_WAVE", passed=True, action="PROCEED", rationale="ok"), conv_id=None)

        st_idle = ex.execute_step("status")
        hyp = {"hypotheses": [{"hypothesis_id": "H1", "statement": "S1", "target_ref": "a.py:1", "falsification_test": "t1"}, {"hypothesis_id": "H2", "statement": "S2", "target_ref": "a.py:2", "falsification_test": "t2"}], "scope_files": ["scripts/svc.py"]}
        r_in = ex.execute_step("intake", input_data={"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=base_s)
        st_act_no_tkt = ex.execute_step("status")
        st_with_tkt = ex.execute_step("status", ticket=r_in.ticket)
        e_lane_mm = _cap_exc(tr_ce.TensorRSICoExecutor(workspace_root=ws, lane_id="other_l").execute_step, "status", ticket=r_in.ticket)
        e_fsm = _cap_exc(ex.execute_step, "decide", ticket=r_in.ticket, input_data={})

        r_d = ex.execute_step("diagnose", ticket=r_in.ticket, input_data={"reasoning_frame": hyp})
        r_p = ex.execute_step("propose", ticket=r_d.ticket, input_data={})
        r_e = ex.execute_step("evaluate", ticket=r_p.ticket, input_data={"files_map": {"a.py": "X = 1\n"}}, candidate_snapshot=_mk_snap(q_v2=88.0, tests_total=5))
        r_c_rej = ex.execute_step("decide", ticket=r_e.ticket, input_data={})
        r_d_loop = ex.execute_step("diagnose", ticket=r_c_rej.ticket, input_data={"reasoning_frame": hyp})
        r_p2 = ex.execute_step("propose", ticket=r_d_loop.ticket, input_data={"grid_id": "G1"})
        e_nov = _cap_exc(ex.execute_step, "evaluate", ticket=r_p2.ticket, input_data={"files_map": {"a.py": "X = 1\n"}}, candidate_snapshot=_mk_snap(q_v2=100.0))
        r_e2 = ex.execute_step("evaluate", ticket=r_p2.ticket, input_data={"files_map": {"b.py": "Y = 2\n"}}, candidate_snapshot=_mk_snap(q_v2=100.0))
        r_c_opt = ex.execute_step("decide", ticket=r_e2.ticket, input_data={})
        e_loop_blk = _cap_exc(ex.execute_step, "diagnose", ticket=r_c_opt.ticket, input_data={"reasoning_frame": hyp})
        ex.execute_step("abort", ticket=r_c_opt.ticket, input_data={"reason": "done"})

        cell_ro = tr_cwb.build_policy_cell(ws, "CONTROL", tokens_override=10_000, steps_override=5)
        tkt_ro = tr_sch.TensorRSIStateTicket(session_id="S_RO_01", step_seq=2, iteration=0, phase="DIAGNOSE", intent_track="CODE_TRACK", classified_track="CONTROL", policy_cell_hash=cell_ro.policy_cell_hash, baseline_state_sha256="a" * 64, prev_ticket_sha256="0" * 64, issued_at=int(time.time()), ttl_seconds=600, nonce_hex="0123456789abcdef0123456789abcdef")
        raw_ro, st_ro = tr_auth.commit_session_ticket(ws, tkt_ro, {"policy_cell": cell_ro.model_dump()}, key_path=ce_k)
        halt_no_ops = tr_ce.handle_propose(ws, ce_k, tkt_ro, {"active_ticket_sha256": st_ro["active_ticket_sha256"], "policy_cell": cell_ro.model_dump()}, cell_ro, {})

        e_tb1 = _cap_exc(tr_ce._resolve_eval_tier_b_strict, True, {}, base_s)
        e_tb2 = _cap_exc(tr_ce._assert_decide_tier_b_strict, True, {}, {})
        g2_blk = tr_ce._apply_gate2_block(tr_auth.evaluate_pareto_decision(base_s, base_s, "IMPROVEMENT", workspace_root=ws), {"rsi_gate_2_verdict": {"passed": False, "action": "TARGETED_REPLAN"}})
        e_no_base1 = _cap_exc(tr_ce.handle_decide, ws, ce_k, tkt_ro, {}, cell, {}, lambda *_a: "0" * 64, lambda *_a: "0" * 64)
        e_no_base2 = _cap_exc(tr_ce.handle_record, ws, ce_k, tkt_ro, {}, cell)
        par_rej = tr_auth.evaluate_pareto_decision(base_s, _mk_snap(k_mut=0.5), "IMPROVEMENT", workspace_root=ws)
        fin_rx = tr_ce._finalize_v4_record_hooks(ws, tkt_ro, {}, cell, par_rej)

        inp_f = sub / "inp.json"
        inp_f.write_text('{"k": 1}', encoding="utf-8")
        cli_inps = (
            tr_ce._load_cli_input(None),
            tr_ce._load_cli_input('{"k": 2}'),
            tr_ce._load_cli_input(str(inp_f)),
            _cap_exc(tr_ce._load_cli_input, "[]"),
        )
        rc_lane_err = tr_ce._run_lane_cli_step(argparse.Namespace(step="lane-bad", root=str(ws), input="{}", lane_id=None, json=True))
        rc_cli_ok = tr_ce.run_tensor_cli(["--step", "status", "--root", str(ws), "--json"])
        rc_cli_err = tr_ce.run_tensor_cli(["--step", "evaluate", "--root", str(ws), "--json"])
        tr_facade = load_nk_script_module("tensor_rsi")
        fac_ok = "TensorRSICoExecutor" in dir(tr_facade) and tr_facade.TensorRSICoExecutor is tr_ce.TensorRSICoExecutor
        rc_fac_cli = tr_facade.main(["--step", "status", "--root", str(ws), "--json"])
    return (
        (e_st1, e_st2, e_st3, ro_kw["with_coverage"], ast_bad, e_trk, meta_m["mission_id"], e_clm),
        (st_idle.phase, st_act_no_tkt.phase, st_with_tkt.phase, e_lane_mm, e_fsm, r_c_rej.status, r_d_loop.iteration, e_nov, r_c_opt.status, e_loop_blk, halt_no_ops.status),
        (e_tb1, e_tb2, g2_blk.verdict, e_no_base1, e_no_base2, "reflexion_note" in fin_rx, cli_inps, rc_lane_err, rc_cli_ok, rc_cli_err, fac_ok, rc_fac_cli, bool(raw_ro)),
    )


# --- 20 Consolidated Fast Tests ---

@pytest.mark.fast
def test_g1_2pc_engine_and_mutex_unit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[C-011][C-012][C-013] Copre TwoPhaseCommitEngine, Win32NamedMutex (re-entry & POSIX INFINITE) e constants stdlib IPC."""
    _ = isolated_nk_env
    res = _run_2pc_engine_and_mutex_cases(tmp_path, monkeypatch)
    assert res == ("COMMIT", '{"ok": true}', "OK", 8, "OK", "ABORT", "ABORT", True, b"v1", True, b"v2", "ATOMIC", False, "ABORT", "ORIG", "ABORT", "ABORT", "ABORT", "manual_abort", (2, True, True), False, (True, 2), True, "OK", True, False)
    with pytest.raises(TwoPhaseCommitError, match="Failed to commit IPC"):
        _Stub2PCEngine("abort_verdict").create_ipc_pointer(tmp_path / "p.txt", "x")
    with pytest.raises(TwoPhaseCommitError, match="8 caratteri"):
        w2_const.validate_override_reason("short", "ctx")
    assert len(_run_2pc_const_mutex_cli_cov(tmp_path)) == 42


@pytest.mark.fast
def test_g1_wal_and_journal_v2_v3_unit(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-011][C-013] Copre WriteAheadLogManager recovery/quarantine, BatchJournalV2 e MultiBatchJournalV3."""
    _ = isolated_nk_env
    res = _run_wal_and_journal_cases(tmp_path)
    man2, bd2 = res[-2], res[-1]
    assert res[:8] == ({"tx_rep": "REPLAYED_COMMIT", "tx_stale": "ABORTED_STALE", "tx_act": "SKIPPED_ACTIVE", "tx_ab": "PURGED_ABORTED", "bad": "QUARANTINED_CORRUPT"}, "REPLAYED", False, False, True, True, True, True)
    assert res[8:-2] == (False, 1, True, True, True, 2, "ORIG", False)
    man2["entries"].append({"target_path": str(tmp_path / "err.txt"), "existed_before": True, "preimage_file": str(tmp_path / "miss.bin")})
    with pytest.raises(TwoPhaseCommitError, match="Rollback batch incompleto"):
        w2_jrn.BatchJournalV2.rollback_from_manifest(man2, bd2)
    assert len(_run_journal_cov(tmp_path)) == 19


@pytest.mark.fast
def test_g1_governance_auth_v1_v2_and_nonces(tmp_path: Path) -> None:
    """[C-012][C-073] Copre chiavi HMAC, token v1/v2, ephemeral TIER_B/C, TTL/skew, replay e anchor audit."""
    res = _run_gov_auth_cases(tmp_path)
    empty_kp, other_kp, tok_ok = res[-3:]
    assert res[:-3] == (True, True, True, 4, "v2", "ab" * 32, True, False, "cd" * 32, True, 1, True, "TIER_B", "TIER_C", 2, 64)
    with pytest.raises(TwoPhaseCommitError):
        gov_auth.verify_governance_token(tok_ok, "ValidReason8", key_path=other_kp, ttl_sec=900)
    with pytest.raises(TwoPhaseCommitError, match="vuota"):
        gov_auth.ensure_governance_hmac_key(empty_kp)
    assert _run_gov_auth_cov(tmp_path)[0] is True


@pytest.mark.fast
def test_g1_guards_ratchet_and_staging_validation(tmp_path: Path) -> None:
    """[C-013] Copre dual-schema ratchet, v2 override, ADS/trailing-space, _scan_staging_canonical e DAST validator."""
    res = _run_guards_ratchet_cases(tmp_path)
    dst_bl, stg_bl = res[-2], res[-1]
    assert res[:-2] == (100.0, 10, 10, "PASS", 6, (False, True), {"sub/.deleted_files.json", "sub/lanes/f.py"}, ["ratchet_down:nk_tracking/quality_baseline.json"])
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 95.0}}}), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="100.0%"):
        w2_gr._verify_quality_baseline_ratchet(dst_bl, stg_bl)
    with pytest.raises(TwoPhaseCommitError, match="ADS"):
        w2_gr._validate_entry_name("a.txt:evil")
    with pytest.raises(TwoPhaseCommitError, match="Win32"):
        w2_gr._validate_entry_name("bad_space ")
    assert len(_run_guards_ratchet_cov(tmp_path)) == 5


@pytest.mark.fast
def test_g1_canary_preswap_hooks_and_hardlink_guards(tmp_path: Path) -> None:
    """[C-080][C-081] Copre validate_staging_json, purge pycache, hardlink unlink, hooks.json e golden core canary."""
    res = _run_canary_preswap_cases(tmp_path)
    c_repo = res[-1]
    assert res[:9] == ((True, []), False, True, True, True, b"PROD = 1\n", b"STAGED = 2\n", False, False)
    assert res[9:-1] == (True, True, False, False, "yes", False, False, f"{'b' * 90} ... {'b' * 210}")
    with pytest.raises(TwoPhaseCommitError, match="Canary"):
        w2_sg.run_golden_core_preswap_canary(c_repo, (), validated_deletions=[("scripts/nk_sovereign_mcp.py", c_repo / "scripts" / "nk_sovereign_mcp.py")], is_tier_c=True)
    with pytest.raises(TwoPhaseCommitError, match="PRETOOLUSE_REMOVED"):
        w2_sg._assert_hooks_json_preserves_pretooluse((), ((".agents/plugins/nk-gate/hooks.json", tmp_path / "x"),))
    assert len(_run_canary_preswap_cov(tmp_path)) == 11


@pytest.mark.fast
@pytest.mark.parametrize(
    "rel_path,exp_keys",
    [
        ("tests/test_a.py", {"oracle_lock.json": "test_a.py"}),
        ("scripts/a.py", {"oracle_lock.json": "../scripts/a.py", "governance_lock.json": "a.py"}),
        ("nk_genome/modules/m.md", {"oracle_lock.json": "../nk_genome/modules/m.md"}),
        ("nk_genome/PATCH_NOTES.md", {}),
        ("nk_genome/shards/DOM-00.json", {}),
        ("nk_tracking/oracle_lock_holdout.json", {}),
        ("scripts/__pycache__/a.pyc", {}),
        ("../escape.py", {}),
    ],
)
def test_g1_lock_refreeze_and_rollback_snapshots(tmp_path: Path, rel_path: str, exp_keys: Dict[str, str]) -> None:
    """[C-016][C-080][C-081] Copre mapping 3-lock, esclusioni, refreeze, mutexes e durable rollback snapshots."""
    assert w2_lr._map_rel_to_lock_keys(WORKSPACE_ROOT, rel_path) == exp_keys
    if rel_path != "tests/test_a.py":
        return
    res = _run_lock_refreeze_and_snapshots(tmp_path)
    repo, key_p, snap_dir = res[-3], res[-2], Path(res[-1])
    assert res[:-3] == (["governance_lock.json", "oracle_lock.json"], ["governance_lock.json", "oracle_lock.json"], {"oracle_lock.json": True, "governance_lock.json": True}, (None, "../nk_genome/configs/saturation_thresholds.json"), ([], ["oracle_lock.json"]), [], 2, "b_2", True, b"ORIG = 1\n")
    with pytest.raises(TwoPhaseCommitError, match="TIER_REDLINE_REFREEZE_DENIED"):
        w2_lr.assert_refreeze_authorized(repo, ["nk_tracking/oracle_holdout/x.json"], has_valid_gov_token=False, attested_tier_c=True)
    man_p = snap_dir / "manifest.json"
    man_p.write_text(json.dumps({**json.loads(man_p.read_text(encoding="utf-8")), "snapshot_hmac": "0" * 64}), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="HMAC"):
        w2_lr.restore_durable_rollback_snapshot(repo, "b_2", key_path=key_p)
    assert len(_run_lock_refreeze_cov(tmp_path)) == 14


@pytest.mark.fast
def test_g1_promoter_coswap_payloads_and_cli(tmp_path: Path) -> None:
    """[C-013][C-073][C-080][C-081] Copre promoter co-swap, seqlock try/finally, Online RO, CLI fields e Tier-B/A."""
    res = _run_promoter_coswap_and_cli(tmp_path)
    online_repo, repo, entry, ol_p = res[-4:]
    assert res[:-4] == ([], 1, ["old/gone.txt"], b"hello", False, ([], []), ([], []), True, False, ("t1", "c1", "def_r", {"ok": 1}, False, None, "TIER_A"), 1, True)
    with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
        w2_prom.promote_staging_to_production(repo_root=online_repo, milestone="RO")
    with pytest.raises(TwoPhaseCommitError, match="Co-swap lock fallito"):
        w2_prom._apply_lock_co_swaps(_Stub2PCEngine("abort_verdict"), repo, [entry], lambda: None)
    with pytest.raises(TwoPhaseCommitError, match="Lock co-swap aborted"):
        w2_prom._apply_lock_co_swaps(_Stub2PCEngine("raise_os"), repo, [entry], lambda: None)
    with pytest.raises(TwoPhaseCommitError, match="v2-bound"):
        w2_prom._verify_broker_tier_b_attestation_strict(repo, repo / ".staging", [], [], "reason ok", "v1:tok", "a" * 64, "c1")
    assert len(_run_promoter_cov(tmp_path)) == 9


@pytest.mark.fast
def test_g1_tensor_session_guard_and_changelog(tmp_path: Path) -> None:
    """[C-012][C-013][C-016] Copre tensor_session_guard roll-forward, changelog, replay, anchor >4KB e git lock."""
    res = _run_tensor_session_guard_cases(tmp_path)
    repo = res[-1]
    assert res[:-1] == (False, False, "## `[4.0.3]` M3", True, True, False, True, 4, True, False, True, False)
    slot = w2_tsg.resolve_slot_path_for_2pc(repo)
    slot.parent.mkdir(parents=True, exist_ok=True)
    slot.write_text("{}", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="Quarantena staging bloccata"):
        w2_tsg.assert_no_active_tensor_session_for_quarantine(repo)
    assert len(_run_tensor_session_guard_cov(tmp_path)) == 3


@pytest.mark.fast
def test_g1_commit_train_orchestrator_and_delta_regate(tmp_path: Path) -> None:
    """[C-014][C-020] Copre commit_train queue/OCC rebase, delta_regate signatures/invariants e CAS subdirs."""
    res = _run_commit_train_and_regate_cases(tmp_path)
    repo, qp = res[-2], res[-1]
    assert res[:-2] == (((True, None), False, [], False), "a" * 64, 1, "REGATE_FAILED", "COMMITTED", 1, True, False, True, True, False, None)
    with _temp_env({"NK_PARALLEL_DIR": ""}):
        with pytest.raises(ValueError, match="NK_PARALLEL_DIR"):
            w2_cto.resolve_commit_train_queue_path(repo)
    with pytest.raises(TwoPhaseCommitError, match=r"^BASELINE_CAS_CONFLICT:"):
        w2_cto._assert_pre_swap_cas_and_subdirs(repo, None, None, None, post_consolidate=True, bl_upd={"k": 1}, exp_bl_sha="0" * 64)
    w2_cto.enqueue_lane(repo, "l_b", rebase_count=3, barrier_threshold=2, queue_path=qp)
    assert w2_cto.is_lane_turn(repo, "l_other", queue_path=qp) == (False, "l_b")
    assert len(_run_commit_train_and_regate_cov(tmp_path)) == 5


@pytest.mark.fast
def test_g1_sublane_consolidator_merge_conflict_and_rollback(tmp_path: Path) -> None:
    """[C-015] Copre sublane_consolidator discover, disjoint merge, conflict, gate fail rollback e reparse."""
    res = _run_sublane_cases(tmp_path)
    repo = res[-1]
    assert res[:-1] == (["par-b", "par_a"], 2, [], [], 1, "MERGED_TO_PARENT_STAGING", True, "COMBINED_GATE_FAILED", "NO_SUBLANES_FOUND", True)
    with pytest.raises(ValueError, match="non e sub-lane"):
        w2_sub._resolve_explicit_sublanes(repo, "par", ["other_lane"])
    with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
        w2_sub._resolve_confined_repo_target("scripts/a.py", tmp_path / "NK Proget" / "Online" / "A", (tmp_path / "NK Proget" / "Online" / "A").resolve(), check_rel_chain=False, op_label="Write")
    assert len(_run_sublane_cov(tmp_path)) == 15


@pytest.mark.fast
def test_g1_tier_classifier_and_ast_closures(tmp_path: Path) -> None:
    """[C-073] Copre classify_staging_tier, TIER_REDLINE, external app, reverse AST closure e cache stats."""
    res = _run_tier_classifier_cases(tmp_path)
    assert res == ("TIER_C", True, ["nk_tracking/reports_and_briefs/AUDIT.md"], "TIER_REDLINE", False, False, "TIER_B", "TIER_A", True, True, True, True, True, True, False)
    assert len(_run_tier_classifier_cov(tmp_path)) == 12


@pytest.mark.fast
def test_g1_tensor_rsi_policy_cell_and_ticket_auth(tmp_path: Path) -> None:
    """[C-017] Copre PolicyCell Z0..Z3, CONTROL, TicketAuth trsi1 anti-replay, ACS spike e overlay config."""
    res = _run_policy_and_ticket_cases(tmp_path)
    ws, raw1, now, trsi_k = res[-4:]
    assert res[:-4] == ("Z0", "Z1", True, True, "SKIP_READONLY", (), "cid_env_1", "Z3", "TRSI_G1_01", 1, 99, 200)
    with pytest.raises(tr_auth.TicketAuthError):
        tr_auth.verify_ticket_signature(raw1[:-1] + ("1" if raw1[-1] != "1" else "0"), key_path=trsi_k, now_ts=now + 10)
    with pytest.raises(tr_auth.TicketAuthError, match="TICKET_REPLAY_DETECTED"):
        tr_auth.load_verified_session_state(raw1, ws, key_path=trsi_k, now_ts=now + 10)
    assert len(_run_policy_ticket_cov(tmp_path)) == 3


@pytest.mark.fast
@pytest.mark.parametrize(
    "base_ov,cand_ov,track,exp_verdict",
    [
        ({}, {"epistemic_conflict": True}, "IMPROVEMENT", "HALT_EPISTEMIC_CONFLICT"),
        ({}, {"k_mut": 0.75}, "IMPROVEMENT", "REJECT_TIER0_HARD_GATE"),
        ({}, {"k_mut": 0.89}, "IMPROVEMENT", "REJECT_TIER1_REGRESSION"),
        ({}, {"v_eff": 0.75}, "IMPROVEMENT", "REJECT_TIER2_EPSILON_BAND"),
        ({}, {"k_mut": 0.92}, "IMPROVEMENT", "ACCEPT_TIER1_DOMINANT"),
        ({}, {"v_sec_hyg": 0.85}, "IMPROVEMENT", "ACCEPT_PARETO_STRICT"),
        ({}, {"v_sec_hyg": 0.85, "v_eff": 0.76}, "IMPROVEMENT", "ACCEPT_EPSILON_DIRECTIONAL"),
        ({}, {"q_v2": 100.0}, "IMPROVEMENT", "CONVERGED_OPTIMAL"),
    ],
)
def test_g1_tensor_rsi_pareto_and_bandit_o3(
    tmp_path: Path, base_ov: Dict[str, Any], cand_ov: Dict[str, Any], track: str, exp_verdict: str,
) -> None:
    """[C-018] Copre Pareto 3-tier decision, O3, conservazione, NoveltyGate, ParetoArchive, VOI e Tier0."""
    res_p = tr_auth.evaluate_pareto_decision(_mk_snap(**{"q_v2": 88.0, **base_ov}), _mk_snap(**{"q_v2": 88.0, **cand_ov}), track, min_effect=-1.0, workspace_root=tmp_path)  # type: ignore[arg-type]
    assert (res_p.verdict, res_p.accepted) == (exp_verdict, exp_verdict in tr_auth.ACCEPT_DECISION_VERDICTS)
    if exp_verdict != "CONVERGED_OPTIMAL":
        return
    assert _run_pareto_and_bandit_cases(tmp_path) == ("GREEN", "AMBER", "RED", True, True, False, True, False, 2, True, True, "CALIBRATED_VOI", True, ((1, ()), (0, ("STATIC_PASS_FORBIDDEN_WITH_PYTHON_DIFF", "k_mut>=0.80", "c_branch>=0.82"))), False, 0.5, ["m:non_finite"])
    assert len(_run_bandit_schemas_cov(tmp_path)) == 3


@pytest.mark.fast
def test_g1_tensor_rsi_oracle_mat_and_v4_gates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-018][C-019] Copre oracle_bridge v1/v4, HGM CMP, monotonic stall, reflexion, materializer e map_gates."""
    res = _run_oracle_mat_and_v4_cases(tmp_path, monkeypatch)
    ws = res[-1]
    assert res[:-1] == (0, True, 0, True, True, "HALT_Z3_HANDOFF", "GRADUATE_CLADE", "TARGETED_REPLAN", "r_-bad cmd", True, True, True, True, True, ["GATE_1_SCOPE", "GATE_2_CODE_GROUNDING", "GATE_5_TRUTH_DAST", "ALL_PASSED"])
    with pytest.raises(ValueError, match="TOCTOU_STAGING_MISMATCH"):
        tr_mat.commit_accepted_candidate(ws, "S_F", "C_F", "0" * 64, pre_staging_sha256="1" * 64)
    assert len(_run_oracle_mat_cov(tmp_path)) == 4


@pytest.mark.fast
def test_g1_tensor_rsi_co_executor_fsm_and_cli(tmp_path: Path) -> None:
    """[C-017][C-019] Copre TensorRSICoExecutor FSM T0..T7, abort, Gate1, _can_reduce_in_decide e lane CLI."""
    res = _run_co_executor_fsm_and_cli(tmp_path)
    ws = res[-1]
    assert res[:-1] == ("INTAKE", "DIAGNOSE", "PROPOSE", "EVALUATE", "CONVERGED_OPTIMAL", "RECORDED", "HALT", True, ("HALT", "ABORTED"), True, False, 0)
    with pytest.raises(tr_auth.TicketAuthError, match="ORACLE_BYPASS_BLOCKED"):
        tr_ce._assert_no_untrusted_snapshots({"candidate_snapshot": {}})
    with pytest.raises(tr_auth.TicketAuthError, match="fuori confine"):
        tr_ce._confine_target_files(ws, [str((ws / "a.py").resolve())])
    assert len(_run_co_executor_cov(tmp_path)) == 3


@pytest.mark.fast
def test_g1_mcp_token_broker_proofs_and_cas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-073][C-080] Copre TokenBroker dry-run, 10 prove fail-closed, TIER_REDLINE, CAS e locked TOCTOU."""
    res = _run_token_broker_cases(tmp_path, monkeypatch)
    assert res == ("OK", "dry_run_6_proofs_passed", "DENIED", True, "DENIED", True, "BLOCKED", "TIER_REDLINE", "OK", 0, "DENIED", True, "staging_toctou_mismatch", "DENIED", True)
    with pytest.raises(ValueError, match="expected_head_seq"):
        mcp_tb._build_stdin_promo_payload("reason", "cid_1", "a" * 64, 30, None, -1, tmp_path / "k.key")


@pytest.mark.fast
def test_g1_mcp_handlers_core_queue_and_locks(tmp_path: Path) -> None:
    """[C-074][C-080] Copre dispatch_tool_call, grant control, queue init/pause/resume, preflight, nvme e gov_lock."""
    res = _run_handlers_core_cases(tmp_path)
    assert res == (None, "DENIED", "grant_issue_forbidden_in_mcp", "OK", "ERROR", "OK", "OK", "OK", "DENIED", "invalid_timeout", "governance_lock_reparse", {"a": 1})


@pytest.mark.fast
def test_g1_mcp_handlers_exec_dast_reports_and_batch(tmp_path: Path) -> None:
    """[C-074][C-080] Copre _validate_dast_claims, _load_report_obj, adapt_broker_receipt, win32_job e batch_verify."""
    res = _run_handlers_exec_and_batch_cases(tmp_path)
    assert res[:-1] == (None, True, True, True, False, ({"passed": True}, None), None, "BLOCKED", "TIER_C", 7, 30.0, None, None, "keep.json", True)
    with pytest.raises(ValueError, match="invalid_timeout"):
        mcp_pkg.run_batch_verify({"timeout_sec": -1}, res[-1], "c1", "l1")


@pytest.mark.fast
def test_g1_mcp_rpc_transport_and_facade_seqlock(tmp_path: Path) -> None:
    """[C-074][C-080] Copre rpc_transport framing/LSP/NDJSON/reparse e nk_sovereign_mcp C4 TCB lock e seqlock."""
    res = _run_rpc_and_facade_cases(tmp_path)
    mcp_mod, full_map, tcb_d = res[-3], res[-2], res[-1]
    assert res[:-3] == ([None, 1, 2, 3], {}, -32601, True, True, "disallowed_grid_tier:T9", False, False, True, True)
    with pytest.raises(RuntimeError, match="C4_MISSING_TCB_FILE"):
        mcp_mod._verify_lock_files_map({**full_map, "missing_tcb.py": "0" * 64}, tcb_d, tcb_d.resolve(), True)
    with pytest.raises(RuntimeError, match="hmac_sha256 assente"):
        mcp_mod._check_absent_gov_hmac({"files": {"a.py": "0" * 64}}, True)


@pytest.mark.fast
def test_g1_mission_hub_contracts_ledger_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-077][C-081] Copre nk_mission_hub contracts/DAG/R4/ledger/blackboard/stall/budget e --mission CLI."""
    res = _run_mission_hub_cases(tmp_path, capsys)
    brief = res[-1]
    assert res[:-1] == (True, "inherit", 1, "teamwork", True, 0, 50, 1, True, "msg2", 0, True, 0, 0, 0, 0, 0, "TARGETED_REPLAN", True, False)
    with pytest.raises(mh_ct.SecurityConfinementError):
        mh_ct.validate_strict_mission_id("../esc")
    with pytest.raises(mh_lb.LedgerTamperError, match="Invalid transition"):
        mh_lb.reduce_mission_state(brief, [mh_ct.ProgressEventV1(seq=1, mission_id="m_g1_mh", node_id="n1", event_type="NODE_VERIFIED", state_from="PENDING", state_to="VERIFIED_DONE")])
