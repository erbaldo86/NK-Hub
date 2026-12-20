# -*- coding: utf-8 -*-
"""
Suite fast Grid G1 Zero-Mock per Win32 2PC Engine, Governance Auth, Lock Refreeze, Canary Validator & External Tier Rules.
Modulo: tests/test_g1_fast.py (C-011..C-016, C-020, C-073, C-080, C-081).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import hmac
import io
import json
import os
import shutil
import sys
import time
import types
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

import pytest

import adr_engine as adr_mod
from _internal import win32_2pc_engine as w2_eng
from _internal.dast_sandbox_runner import e2e_and_audit as dast_ea
from _internal.nk_common import (
    command_ledger as nkc_led,
    commit_train_store as nkc_cts,
    oracle_lock as nkc_ol,
)
from _internal.nk_common.io import compute_staging_manifest_sha256
from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest
from _internal.quality_baseline_manager import ratchet_core as qbm_rc
from _internal.win32_2pc_engine import (
    canary_preswap as w2_sg,
    commit_train_orchestrator as w2_cto,
    constants as w2_const,
    delta_regate as w2_dr,
    external_tier_rules as w2_etr,
    governance_auth as gov_auth,
    guards_ratchet as w2_gr,
    hooks_canary_validator as w2_hcv,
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
from tests.fakes.sovereign_fakes import FakeKernel32

pytestmark = [pytest.mark.fast, pytest.mark.grid_g1]

_W2_CLI_MOD: Any = None


def _get_w2_cli() -> Any:
    global _W2_CLI_MOD
    if _W2_CLI_MOD is None:
        _W2_CLI_MOD = load_nk_script_module("win32_2pc_engine")
    return _W2_CLI_MOD


def _cap_exc(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
    try:
        fn(*args, **kwargs)
        return ""
    except Exception as exc:
        return str(exc)


def _raise_exc(exc_cls: type[BaseException], msg: str = "") -> Any:
    raise exc_cls(msg)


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


class _Stub2PCEngine(w2_eng.TwoPhaseCommitEngine):
    def __init__(self, mode: str = "real", wal_manager: Any = None) -> None:
        w2_const._ensure_ipc_contracts_loaded()
        super().__init__(wal_manager=wal_manager)
        self.MAX_RETRIES = 1
        self.mode = mode
        self.write_calls: List[Path] = []

    def _execute_atomic_commit(self, src_path: Path, dst_path: Path) -> bool:
        if self.mode == "commit_fail":
            return False
        if self.mode == "keep_src":
            dst_path.write_bytes(src_path.read_bytes())
            return True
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
        if self.mode == "raise_os":
            raise OSError("disk_boom")
        if self.mode == "commit_stub":
            p = Path(target_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content if isinstance(content, bytes) else str(content).encode("utf-8"))
            return w2_const.TwoPhaseCommitVerdict(transaction_id="tx_ok", verdict="COMMIT", reason="ok", committed_path=str(p), execution_time_ms=0.5)
        return super().atomic_write(target_path, content, **kw)


class _FK32:
    def __init__(self) -> None:
        self.tid, self.cm, self.wf, self.err, self.rm, self.ch = 101, 42, 0, 0, True, True
    def CreateMutexW(self, *_a: Any) -> Any: return self.cm
    def WaitForSingleObject(self, *_a: Any) -> int: return self.wf
    def ReleaseMutex(self, *_a: Any) -> bool: return self.rm
    def CloseHandle(self, *_a: Any) -> bool: return self.ch
    def GetLastError(self) -> int: return self.err
    def GetCurrentThreadId(self) -> int: return self.tid


@pytest.fixture(scope="module")
def g1_cov_tpl(tmp_path_factory: pytest.TempPathFactory) -> Tuple[Path, Path]:
    """Genera una sola volta per modulo il template workspace G1 e la chiave HMAC EX-06."""
    base = tmp_path_factory.mktemp("g1_cov_tpl")
    r = base / "cov_ex_r"
    (r / "nk_tracking").mkdir(parents=True)
    (r / "scripts").mkdir()
    (r / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (r / "scripts" / "b.py").write_text("B = 2\n", encoding="utf-8")
    key_p = base / "governance_hmac.key"
    nkc_ol.ensure_governance_lock_hmac_key(key_p, repo_root=r)
    return r, key_p


@pytest.fixture
def g1_cov_ws(tmp_path: Path, isolated_ex06_root: Path, g1_cov_tpl: Tuple[Path, Path]) -> Path:
    """Clona dal template di modulo workspace e chiave EX-06 senza fsync ripetuti."""
    ws_tpl, key_tpl = g1_cov_tpl
    r = tmp_path / "cov_ex_r"
    shutil.copytree(ws_tpl, r)
    shutil.copy2(key_tpl, isolated_ex06_root / "governance_hmac.key")  # gitleaks:allow
    return r


def test_g1_2pc_engine_commit_and_fail_closed(
    tmp_path: Path, isolated_nk_env: Path,
) -> None:
    """[C-011][C-013] Copre TwoPhaseCommitEngine atomic_write, tamper/CRC/SHA abort e shadow swap."""
    _ = isolated_nk_env
    wal = w2_eng.WriteAheadLogManager(wal_dir=tmp_path / ".wal")
    eng = w2_eng.TwoPhaseCommitEngine(wal_manager=wal)
    eng.MAX_RETRIES = 1
    tgt = tmp_path / "out.json"
    assert (eng.atomic_write(tgt, '{"ok": true}').verdict, tgt.read_text(encoding="utf-8")) == ("COMMIT", '{"ok": true}')
    assert eng.create_ipc_pointer(tmp_path / "ipc.json", '{"k": 1}', mime_type="application/json").status == "OK"

    prep_sha = eng.prepare(tmp_path / "tamper.txt", "ORIG")
    Path(prep_sha.staging_path).write_text("TAMPER", encoding="utf-8")
    prep_crc = eng.prepare(tmp_path / "crc.txt", b"payload")
    assert (eng.commit(prep_sha).verdict, eng.commit(prep_crc.model_copy(update={"crc32": prep_crc.crc32 ^ 1})).verdict) == ("ABORT", "ABORT")

    s_bin, d_bin = tmp_path / "src.bin", tmp_path / "dst.bin"
    s_bin.write_bytes(b"v1")
    assert (eng._shadow_swap_fallback(s_bin, d_bin), d_bin.read_bytes()) == (True, b"v1")
    keep = tmp_path / "keep.txt"
    keep.write_text("ORIG", encoding="utf-8")
    v_fail = _Stub2PCEngine("commit_fail", wal_manager=wal).commit(_Stub2PCEngine("commit_fail", wal_manager=wal).prepare(keep, "NEW"))
    eng_os = _Stub2PCEngine("os_replace", wal_manager=wal)
    v_sha2 = eng_os.commit(eng_os.prepare(keep, "NEW2").model_copy(update={"expected_sha256": "0" * 64}))
    assert (v_fail.verdict, keep.read_text(encoding="utf-8"), v_sha2.verdict) == ("ABORT", "ORIG", "ABORT")
    assert _Stub2PCEngine("keep_src", wal_manager=wal).atomic_write(tmp_path / "keep_src.txt", "KS").verdict == "COMMIT"
    assert _Stub2PCEngine("tamper_commit", wal_manager=wal).atomic_write(tmp_path / "tam_new.txt", "NEW").verdict == "ABORT"


def test_g1_2pc_engine_cleanup_preimage_and_abort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[C-011][C-013] Copre TwoPhaseCommitEngine OSError fallback, cleanup temp, preimage restore e abort."""
    _ = isolated_nk_env
    wal = w2_eng.WriteAheadLogManager(wal_dir=tmp_path / ".wal")
    eng = w2_eng.TwoPhaseCommitEngine(wal_manager=wal)
    eng.MAX_RETRIES = 1
    tgt = tmp_path / "out.json"
    tgt.write_text('{"ok": true}', encoding="utf-8")

    monkeypatch.setattr(w2_eng, "win32_atomic_replace_file", lambda *_a, **_k: _raise_exc(OSError, "swap_err"))
    fb_src, fb_dst = tmp_path / "fb_s.txt", tmp_path / "fb_d.txt"
    fb_src.write_text("FB", encoding="utf-8")
    assert eng._execute_atomic_commit(fb_src, fb_dst) is True

    prep_ab = eng.prepare(tmp_path / "ab.txt", "x")
    Path(prep_ab.staging_path).unlink()
    Path(prep_ab.staging_path).mkdir()
    (tmp_path / ".shadow_out.json_1.tmp").write_text("s", encoding="utf-8")
    (tmp_path / ".old_out.json_1.tmp").write_text("o", encoding="utf-8")
    eng._cleanup_abandoned_temp_files(tgt)
    rm_p = tmp_path / "rm_prev.txt"
    rm_p.write_text("x", encoding="utf-8")
    eng._restore_preimage_on_commit_error(rm_p, False, None, overwrite_existing=True)
    eng._restore_preimage_on_commit_error(tgt, True, b'{"rest": 1}', overwrite_existing=True)
    prep_miss = eng.prepare(tmp_path / "miss.txt", "x")
    Path(prep_miss.staging_path).unlink()
    dst_ex = tmp_path / "ex_ss.txt"
    dst_ex.write_text("KEEP", encoding="utf-8")
    ss_ok = eng._attempt_shadow_swap_once(tmp_path / "no_s.bin", dst_ex, tmp_path / "sh_once.tmp", tmp_path / "old_once.tmp")
    assert eng.abort(prep_ab, reason="manual_abort").verdict == "ABORT"
    assert (tmp_path / ".shadow_out.json_1.tmp").exists() is False
    assert rm_p.exists() is False
    assert tgt.read_bytes() == b'{"rest": 1}'
    assert eng.commit(prep_miss).verdict == "ABORT"
    assert (ss_ok, dst_ex.read_text(encoding="utf-8")) == (False, "KEEP")
    with pytest.raises(TwoPhaseCommitError, match="Failed to commit IPC"):
        _Stub2PCEngine("abort_verdict").create_ipc_pointer(tmp_path / "p.txt", "x")


def test_g1_2pc_mutex_win32_and_posix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[C-011][C-012] Copre Win32NamedMutex reentrancy, POSIX flock e Kernel32 wait/abandoned/timeout."""
    _ = isolated_nk_env
    mtx_outer = w2_mtx.Win32NamedMutex(tmp_path / "mtx.txt", timeout_ms=2000)
    mtx_inner = w2_mtx.Win32NamedMutex(tmp_path / "mtx.txt", timeout_ms=2000)
    with mtx_outer:
        mtx_outer.acquire()
        with mtx_inner:
            in_state = (mtx_outer._reentry_depth, mtx_inner.acquired)
        mtx_outer.release()
    assert (in_state, mtx_outer.acquired) == ((2, True), False)

    k32_ref: List[Any] = [None]
    calls, busy_mode = [0], [False]

    def _flock(_fd: int, op: int) -> None:
        if busy_mode[0] and (op & 2):
            raise BlockingIOError(11, "busy")
        if (op & 2) and calls[0] == 0:
            calls[0] += 1
            raise BlockingIOError(11, "busy")
        calls[0] += 1 if (op & 2) else 0

    def _get_k32() -> Any:
        return k32_ref[0]

    def _no_sleep(_s: float) -> None:
        return None

    monkeypatch.setattr(w2_const, "_get_active_kernel32", _get_k32)
    monkeypatch.setattr(w2_mtx.time, "sleep", _no_sleep)
    monkeypatch.setattr(w2_const, "_fcntl", types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=_flock))
    with w2_mtx.Win32NamedMutex("Global\\NK_Posix_Inf", timeout_ms=w2_const.INFINITE, is_path=False) as m_inf:
        assert (m_inf.acquired, calls[0]) == (True, 2)
    busy_mode[0] = True
    assert "Timed out" in _cap_exc(w2_mtx.Win32NamedMutex("Global\\NK_Posix_TO", timeout_ms=0, is_path=False).acquire)

    fk = _FK32()
    fk.cm, fk.err = 0, 5
    k32_ref[0] = fk
    assert "Failed to create" in _cap_exc(w2_mtx.Win32NamedMutex("Global\\K_BadH", is_path=False).acquire)
    fk.cm, fk.wf, fk.err = 101, w2_const.WAIT_ABANDONED_0, 0
    with w2_mtx.Win32NamedMutex("Global\\K_Ab", is_path=False) as m_ab:
        assert m_ab.abandoned_recovered is True
    fk.cm, fk.wf = 102, w2_const.WAIT_TIMEOUT
    assert "Timed out" in _cap_exc(w2_mtx.Win32NamedMutex("Global\\K_To", is_path=False).acquire)


def test_g1_constants_retry_reparse_and_ipc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-011][C-013] Copre retry DI, reparse guard DI, fallback IPC contracts e override reason."""
    rep_calls = [0]

    def _flaky_rep(_s: Any, _d: Any) -> None:
        rep_calls[0] += 1
        if rep_calls[0] == 1:
            raise PermissionError(5, "busy")

    def _raise_fnf(*_a: Any) -> None:
        raise FileNotFoundError("nofile")

    def _no_sleep(_s: float) -> None:
        return None

    w2_const._replace_with_retry(tmp_path / "r1", tmp_path / "r2", retries=2, delay_sec=0.01, replace_fn=_flaky_rep, sleep_fn=_no_sleep)
    assert rep_calls[0] == 2
    assert "nofile" in _cap_exc(w2_const._replace_with_retry, tmp_path / "r1", tmp_path / "r2", retries=2, delay_sec=0.01, replace_fn=_raise_fnf, sleep_fn=_no_sleep)

    sub_rep = tmp_path / "sub_rep"
    sub_rep.mkdir()
    j_fake_d = sub_rep / "j_fake"
    _create_dir_junction(j_fake_d, tmp_path / "out_rep")
    try:
        fk_k32 = FakeKernel32(reparse_paths={"j_fake"})
        assert w2_const._is_reparse_point(j_fake_d, k32=fk_k32) is True
        assert bool(_cap_exc(w2_const._assert_no_external_reparse, j_fake_d, sub_rep.resolve(), k32=fk_k32)) is True
    finally:
        _remove_dir_junction(j_fake_d)

    monkeypatch.setitem(sys.modules, "schemas.nk_ipc_contracts", None)
    monkeypatch.setitem(sys.modules, "scripts.schemas.nk_ipc_contracts", None)
    assert w2_const._load_ipc_contract_classes() == (w2_const._StdlibIPCPointerReturn, w2_const._StdlibTwoPhaseCommitPrepare, w2_const._StdlibTwoPhaseCommitVerdict)
    assert is_protected_governance_path("nk_genome/configs/saturation_thresholds.json", repo_root=tmp_path) is True
    with pytest.raises(TwoPhaseCommitError, match="8 caratteri"):
        w2_const.validate_override_reason("short", "ctx")


def test_g1_wal_recovery_and_journal_v2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path) -> None:
    """[C-011][C-013] Copre WriteAheadLogManager recovery/quarantine/bucket prune e BatchJournalV2."""
    _ = isolated_nk_env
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
    w_bad = wal.get_wal_path(repo / "bad.txt", "tx_bad")
    w_bad.write_text("{corrupt", encoding="utf-8")
    actions = {o.get("tx_id", "bad"): o["action"] for o in wal.recover(repo, stale_age_sec=60.0)}
    wal.purge_wal(t_act, "tx_act")
    assert actions == {"tx_rep": "REPLAYED_COMMIT", "tx_stale": "ABORTED_STALE", "tx_act": "SKIPPED_ACTIVE", "bad": "QUARANTINED_CORRUPT"}
    assert (t_rep.read_text(encoding="utf-8"), s_stale.exists(), s_act.exists(), (w_bad.parent / "quarantine" / w_bad.name).is_file(), not wal.get_wal_path(t_act, "tx_act").exists()) == ("REPLAYED", False, True, True, True)

    monkeypatch.setenv("NK_WAL_IN_TEMP", "0")
    assert w2_eng.WriteAheadLogManager(repo_root=tmp_path)._get_wal_dir(tmp_path / "local.txt", create=False).name == ".wal"

    cur_d, tw_root = tmp_path / "cur_wal", tmp_path / "tw_wal"
    (cur_d / "sub_y").mkdir(parents=True)
    b_y = tw_root / w2_eng.repo_wal_bucket_hash(cur_d / "sub_y")
    b_y.mkdir(parents=True)
    w_found: List[Path] = []
    w2_eng._scan_dir_wal_buckets(cur_d, tw_root, w_found, [], set())
    assert w_found == [b_y] and w2_eng._prune_empty_temp_wal_bucket(b_y, tw_root) is True

    f_keep, f_fix = tmp_path / "j_keep.txt", tmp_path / "j_fix.txt"
    f_keep.write_text("KEEP", encoding="utf-8")
    f_fix.write_text("ORIG", encoding="utf-8")
    _b2, jr2, bd2 = w2_jrn.BatchJournalV2.begin_batch(tmp_path, [("k", f_keep), ("x", f_fix)])
    man2 = json.loads((jr2 / "active_batch.json").read_text(encoding="utf-8"))
    f_fix.write_text("DIRTY", encoding="utf-8")
    restored = w2_jrn.BatchJournalV2.rollback_from_manifest(man2, bd2)
    w2_jrn.BatchJournalV2.cleanup_journal(jr2, bd2)
    assert (len(restored), f_fix.read_text(encoding="utf-8")) == (2, "ORIG")
    man2["entries"].append({"target_path": str(tmp_path / "err.txt"), "existed_before": True, "preimage_file": str(tmp_path / "miss.bin")})
    with pytest.raises(TwoPhaseCommitError, match="Rollback batch incompleto"):
        w2_jrn.BatchJournalV2.rollback_from_manifest(man2, bd2)
    wf1 = tmp_path / "c1_q.wal"
    wf1.write_text("{bad", encoding="utf-8")
    q1 = wal._quarantine_corrupt_wal(wf1, tmp_path / "wal_q")
    wf1_dup = tmp_path / "wal_q" / q1.name
    wf1_dup.write_text("{bad2", encoding="utf-8")
    assert wal._quarantine_corrupt_wal(wf1_dup, tmp_path / "wal_q") != q1


def test_g1_wal_jrn_path_and_reparse_edges() -> None:
    """[C-011][C-013] Copre validazione path canonici Win32, reparse, IPC DTO, CRC/SHA e governance paths."""
    for bad_rel in ("", "a:b", ".git/config", "a.", "."):
        assert bool(_cap_exc(w2_const._validate_win32_canonical_rel_path, bad_rel)) is True
    assert w2_const._validate_win32_canonical_rel_path("scripts/a/b.py") == "scripts/a/b.py"
    assert w2_const._normalize_rel_gov_path("././scripts/a.py") == "scripts/a.py"
    assert w2_const.is_hub_repository_root(Path("NK_External_Projects/DemoApp")) is False
    assert w2_const._is_reparse_point(Path("missing_rp_f"), k32=FakeKernel32(reparse_paths=())) is False
    assert w2_const._is_reparse_point(Path("rep_f"), k32=FakeKernel32(reparse_paths=("rep_f",))) is True
    assert len(w2_const.load_ipc_contract_classes_for_dir(Path("no_such_dir_ipc"))) == 3
    w2_const._sync_ipc_facade_attrs()
    assert bool(_cap_exc(w2_const._assert_finite_float, True, "f")) is True
    assert bool(_cap_exc(w2_const._StdlibIPCPointerReturn, "file://x", "a" * 64, 1, 2, "BAD")) is True
    assert bool(_cap_exc(w2_const._StdlibTwoPhaseCommitPrepare, "t", "a", "b", "0" * 64, 1, 1.0, True)) is True
    assert bool(_cap_exc(w2_const._StdlibTwoPhaseCommitVerdict, "t", "BAD")) is True
    assert w2_const.compute_crc32(b"abc") > 0 and len(w2_const.compute_sha256(b"abc")) == 64
    assert w2_const.is_protected_governance_path("nk_tracking/oracle_holdout/x.json") is True
    assert w2_const.is_protected_governance_path("docs/readme.md") is False


def test_g1_wal_jrn_state_actions_and_patch_notes() -> None:
    """[C-011][C-013] Copre _apply_wal_state_action, recover/manifest V2, facade getattr e patch notes."""
    for st, age, rb_set, exp_act in (
        ("PREPARED", 1.0, {"t.py"}, "PURGED_AFTER_BATCH_ROLLBACK"),
        ("PREPARED", 1.0, set(), "SKIPPED_ACTIVE"),
        ("PREPARED", 99.0, set(), "ABORTED_STALE"),
        ("ABORTED", 1.0, set(), "PURGED_ABORTED"),
        ("UNKNOWN", 1.0, set(), "NONE"),
    ):
        assert w2_eng.WriteAheadLogManager._apply_wal_state_action(Path("no_w.wal"), Path("t.py"), "t.py", "", Path("t.py"), st, "0" * 64, age, 60.0, rb_set) == exp_act
    assert bool(_cap_exc(w2_jrn._verify_manifest_hmac, {"hmac_sha256": "bad"})) is True
    assert bool(_cap_exc(w2_jrn._verify_manifest_hmac, {"hmac_sha256": "0" * 64})) is True
    assert w2_jrn.BatchJournalV2._target_matches_preimage(Path("no_such_f.py"), "0" * 64) is False
    assert w2_jrn.BatchJournalV2.rollback_from_manifest({"entries": "bad"}) == []
    assert w2_jrn.BatchJournalV2.recover_crashed_batches(Path("no_such_wal_repo")) == ([], set())
    assert w2_jrn._begin_promote_journal(Path("."), [], use_multi=True, norm_lane=None, milestone="M")[0] == ""
    assert w2_mtx.Win32NamedMutex("test_unacq_rel", is_path=False).release() is None
    assert w2_eng.__getattr__("io_and_paths") is w2_const and bool(_cap_exc(w2_eng.__getattr__, "nonexistent_w2_attr")) is True
    assert w2_eng._prune_empty_temp_wal_bucket(Path("no_such_wal_d"), Path("no_such_root")) is False and len(w2_eng.wal_bucket_hash(Path("."))) == 12
    assert w2_tsg._find_patch_notes_insert_index(["---", "a: 1", "---", "## `[1.0.0]` H"]) == 3
    assert w2_tsg._find_patch_notes_insert_index(["# Title", "> quote"]) == 2 and w2_tsg._extract_anchor_from_patch_notes(Path("missing_pn.md")) is None


def test_g1_tsg_active_json_and_slot_validation() -> None:
    """[C-011][C-013] Copre strict active JSON, slot/repo match e _is_safe_prunable_dir di tensor_session_guard."""
    for p_dir in (Path("r"), Path("r/scripts"), Path("other_r/x")):
        assert w2_tsg._is_safe_prunable_dir(p_dir, Path("r"), Path("r").resolve()) is False
    for bad_txt in ("{bad", "[]", '{"a": NaN}'):
        assert bool(_cap_exc(w2_tsg._strict_loads_active_json, bad_txt, Path("a"))) is True
    assert bool(_cap_exc(w2_tsg._reject_active_json_const, "NaN")) is True
    assert bool(_cap_exc(w2_tsg._verify_active_hmac_and_ttl, {"hmac_sha256": "bad"})) is True
    assert bool(_cap_exc(w2_tsg._verify_active_hmac_and_ttl, {"hmac_sha256": "0" * 64})) is True
    assert w2_tsg._read_active_regular_text(Path("no_such_act.json")) is None
    assert bool(_cap_exc(w2_tsg._assert_slot_lane_match, {"lane_id": "x"}, None)) is True
    assert bool(_cap_exc(w2_tsg._assert_slot_lane_match, {"lane_id": "x"}, "y")) is True
    assert bool(_cap_exc(w2_tsg._assert_slot_repo_hash_match, {"repo_hash12": "000000000000"}, Path("."))) is True


def test_g1_journal_v3_rollforward_and_commit_train(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-011][C-013] Copre MultiBatchJournalV3 state machine, corrupt recovery, confinement e seqlock cleanup."""
    _ = isolated_nk_env
    j_repo = tmp_path / "repo_jv3"
    (j_repo / "scripts").mkdir(parents=True)
    tgt = j_repo / "scripts" / "tgt.py"
    tgt.write_text("orig = 1\n", encoding="utf-8")
    _bid, jf, bd = w2_jrn.MultiBatchJournalV3.begin_batch(j_repo, [("scripts/tgt.py", tgt)], lane_id="lc", milestone="M4")
    j_root = jf.parent.parent
    w2_jrn.MultiBatchJournalV3.cleanup_batch(jf, bd)
    assert (jf.is_file(), j_root.exists()) == (False, False)

    _bid1, jf1, _bd1 = w2_jrn.MultiBatchJournalV3.begin_batch(j_repo, [("scripts/tgt.py", tgt)], lane_id="l1", milestone="M1")
    assert bool(_cap_exc(w2_jrn.MultiBatchJournalV3.transition_state, jf1, "PREPARED"))
    w2_jrn.MultiBatchJournalV3.transition_state(jf1, "COMMITTED_FS", extra={"k": 1})
    w2_jrn.MultiBatchJournalV3.transition_state(jf1, "FINALIZED")
    assert (w2_jrn.MultiBatchJournalV3.recover_all_batches(j_repo, prepared_only=True), w2_jrn.MultiBatchJournalV3.recover_all_batches(j_repo)[0]["action"]) == ([], "CLEANED_FINALIZED")

    _bid2, jf2, bd2 = w2_jrn.MultiBatchJournalV3.begin_batch(j_repo, [("scripts/tgt.py", tgt)], lane_id="l2", milestone="M2")
    (jf2.parent / "corrupt.json").write_text("{bad", encoding="utf-8")
    raw_unk = {**json.loads(jf2.read_text(encoding="utf-8")), "state": "BOGUS"}
    (jf2.parent / "unk.json").write_text(json.dumps(raw_unk), encoding="utf-8")
    rec_v3 = {o.get("action") for o in w2_jrn.MultiBatchJournalV3.recover_all_batches(j_repo)}
    assert {"ERROR", "UNKNOWN_STATE_ERROR"}.issubset(rec_v3)
    assert bool(_cap_exc(w2_jrn._recover_multi_batches_fail_closed, j_repo, None))
    for p_rm in (jf2, jf2.parent / "corrupt.json", jf2.parent / "unk.json"):
        p_rm.unlink(missing_ok=True)
    w2_jrn.MultiBatchJournalV3.cleanup_batch(jf2, bd2)

    act_d = w2_jrn.MultiBatchJournalV3.get_active_batches_dir(j_repo)
    act_d.mkdir(parents=True, exist_ok=True)
    assert bool(_cap_exc(w2_jrn.MultiBatchJournalV3._resolve_confined_batch_dir, act_d, {"batch_dir": str(tmp_path)}, "b"))

    ct_k = nkc_cts.ensure_commit_train_hmac_key(Path(os.environ["NK_COMMIT_TRAIN_HMAC_KEY_PATH"]))
    nkc_cts.set_commit_train_seqlock(j_repo, writing=True, key_path=ct_k)
    w2_jrn._clear_orphaned_seqlock(j_repo, ct_k)
    _bid_rb, jf_rb, bd_rb = w2_jrn.MultiBatchJournalV3.begin_batch(j_repo, [("scripts/tgt.py", tgt)], lane_id="l_rb", milestone="M3")
    tgt.write_text("dirty = 2\n", encoding="utf-8")
    rec_rb = w2_jrn.MultiBatchJournalV3.recover_all_batches(j_repo)
    (j_repo / "scripts" / ".staging_tgt.py.1.tmp").write_text("tmp", encoding="utf-8")
    w2_jrn.BatchJournalV2._cleanup_entry_temp_files(tgt)
    stg_c_f = tmp_path / "wal_stg_c.txt"
    stg_c_f.write_text("COMMIT_ME", encoding="utf-8")
    tgt_c = tmp_path / "rb_u.txt"
    rep_act = w2_eng.WriteAheadLogManager._apply_wal_state_action(jf_rb, tgt_c, "other", str(stg_c_f), stg_c_f, "COMMITTED", w2_const.compute_sha256(b"COMMIT_ME"), 1.0, 10.0, set())
    assert (
        nkc_cts.read_commit_train_head(j_repo, key_path=ct_k)["seqlock_writing"],
        rec_rb[0]["action"],
        tgt.read_text(encoding="utf-8"),
        jf_rb.exists(),
    ) == (False, "ROLLED_BACK_PREPARED", "orig = 1\n", False)
    assert (
        rep_act,
        tgt_c.read_text(encoding="utf-8"),
        (j_repo / "scripts" / ".staging_tgt.py.1.tmp").exists(),
    ) == ("REPLAYED_COMMIT", "COMMIT_ME", False)


def test_g1_governance_auth_keys_and_tokens(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-012][C-073] Copre chiavi HMAC, token v1/v2, ephemeral TIER_B/C, TTL/skew, replay e anchor audit."""
    kp = gov_auth.ensure_governance_hmac_key(tmp_path / "gov_v.key")
    other_kp = gov_auth.ensure_governance_hmac_key(tmp_path / "other.key")
    orig_key = kp.read_bytes()
    tok_v1 = gov_auth.mint_governance_token("ReasonValid1", key_path=kp, ts=1_750_000_000, nonce="AAbb01", token_version="v1")
    tok_v2_m = gov_auth.mint_governance_token("ReasonValid2", key_path=kp, ts=1_750_000_000, nonce="CCdd02", token_version="v2", staging_manifest_sha256="AB" * 32)
    store_p = Path(os.environ["NK_GOVERNANCE_NONCE_STORE_PATH"])
    now_rt, m_sha_l = int(time.time()), "cd" * 32
    tok_v2 = gov_auth.mint_governance_token("ValidReason8", key_path=kp, ts=now_rt + 29, nonce="fedc9876", token_version="v2", staging_manifest_sha256=m_sha_l)
    res_v2 = gov_auth.authorize_governance_override("ValidReason8", tok_v2, "scripts/a.py", key_path=kp, staging_manifest_sha256=m_sha_l.upper())
    with gov_auth.governance_batch_nonce_scope(enforce=True, defer_commit=True):
        gov_auth.verify_or_consume_governance_nonce("aa11bb22", now_rt + 60, 60, check_replay=True, consume=True, store_path=store_p)
        gov_auth.verify_or_consume_governance_nonce("aa11bb22", now_rt + 60, 60, check_replay=True, consume=True, store_path=store_p)
        flushed = gov_auth.flush_pending_batch_nonces()
    rep_err = _cap_exc(gov_auth.verify_or_consume_governance_nonce, "aa11bb22", now_rt + 60, 60, check_replay=True, consume=True, store_path=store_p)
    eph_b = gov_auth.mint_bound_ephemeral_token("TierB Reason", "cid_g", m_sha_l, key_path=kp, tier="TIER_B")
    eph_c = gov_auth.mint_bound_ephemeral_token("TierC Reason", "cid_g", m_sha_l, key_path=kp, tier="TIER_C")
    repo_a = tmp_path / "repo_anchor"
    (repo_a / "nk_tracking" / "anchor").mkdir(parents=True)
    gov_auth.record_session_anchor_commit(repo_a, "M-SG", [{"relative_path": "scripts/m.py"}], deleted_files=[])
    audit = gov_auth.record_governance_override_audit(repo_a, "M-SG", "emergency hotfix", ["scripts/m.py"])
    empty_kp = tmp_path / "empty_gov.key"
    empty_kp.write_text(" \n", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError):
        gov_auth.verify_governance_token(tok_v1, "ReasonValid1", key_path=other_kp, ttl_sec=999_999_999)
    with pytest.raises(TwoPhaseCommitError, match="vuota"):
        gov_auth.ensure_governance_hmac_key(empty_kp)
    assert gov_auth.resolve_governance_hmac_key_path(repo_root=tmp_path) == (isolated_ex06_root / "governance_hmac.key").resolve()
    assert (gov_auth.ensure_governance_hmac_key(kp), kp.read_bytes()) == (kp, orig_key)
    assert (len(tok_v1.split(":")), tok_v2_m.split(":")[0], tok_v2_m.split(":")[3]) == (4, "v2", "ab" * 32)
    assert (res_v2["staging_manifest_sha256"], flushed, "Replay" in rep_err) == (m_sha_l, 1, True)
    assert gov_auth.verify_bound_ephemeral_token(eph_b, "TierB Reason", conv_id="cid_g", staging_manifest_sha256=m_sha_l, key_path=kp, expected_tier="TIER_B")["tier"] == "TIER_B"
    assert gov_auth.verify_bound_ephemeral_token(eph_c, "TierC Reason", conv_id="cid_g", staging_manifest_sha256=m_sha_l, key_path=kp, expected_tier="TIER_C")["tier"] == "TIER_C"
    assert (len((repo_a / "nk_tracking" / "anchor" / "session_anchor.jsonl").read_text(encoding="utf-8").splitlines()), len(audit["audit_sha256"])) == (2, 64)


def test_g1_gov_auth_bound_error_matrix(tmp_path: Path) -> None:
    """[C-012][C-073] Copre file nonces corrupt/mix, mismatch tier/conv/HMAC su token bound ephemeral."""
    kp = gov_auth.ensure_governance_hmac_key(tmp_path / "gov_m.key")
    other_kp = gov_auth.ensure_governance_hmac_key(tmp_path / "other_m.key")
    m_sha_l = "cd" * 32
    eph_b = gov_auth.mint_bound_ephemeral_token("TierB Reason", "cid_g", m_sha_l, key_path=kp, tier="TIER_B")
    nonces_bad, nonces_arr, nonces_mix = tmp_path / "nonces_bad.json", tmp_path / "nonces_arr.json", tmp_path / "nonces_mix.json"
    nonces_bad.write_text("{bad", encoding="utf-8")
    nonces_arr.write_text("[1]", encoding="utf-8")
    gov_auth._atomic_write_nonces(nonces_mix, {"old": 10, "live": 9_999_999_999})
    assert "corrotto" in _cap_exc(gov_auth._load_active_nonces, nonces_bad, 100)
    assert "Formato" in _cap_exc(gov_auth._load_active_nonces, nonces_arr, 100)
    assert gov_auth._load_active_nonces(nonces_mix, 100) == {"live": 9_999_999_999}
    assert "tier mismatch" in _cap_exc(gov_auth.verify_bound_ephemeral_token, eph_b, "TierB Reason", conv_id="cid_g", staging_manifest_sha256=m_sha_l, key_path=kp, expected_tier="TIER_C")
    assert "conv_id diverso" in _cap_exc(gov_auth.verify_bound_ephemeral_token, eph_b, "TierB Reason", conv_id="other_cid", staging_manifest_sha256=m_sha_l, key_path=kp)
    assert "HMAC" in _cap_exc(gov_auth.verify_bound_ephemeral_token, eph_b, "TierB Reason", conv_id="cid_g", staging_manifest_sha256=m_sha_l, key_path=other_kp)
    assert isinstance(gov_auth._build_token_payload("v2", 1, "ab", "r", None), bytes) is True
    assert gov_auth.verify_or_consume_governance_nonce("ab", 1, 60, check_replay=False, consume=False) is True
    assert gov_auth._load_active_nonces(Path("no_such_nonces.json"), 100) == {}


def test_g1_gov_auth_token_part_validation() -> None:
    """[C-012][C-073] Copre validazione parti token v1/v2, TTL, nonce, manifest sha e bound args."""
    assert bool(_cap_exc(gov_auth._reject_nonce_json_constant, "NaN")) is True
    assert bool(_cap_exc(gov_auth._validate_bound_ttl, 0)) is True
    assert bool(_cap_exc(gov_auth._validate_nonce_and_ts, True, None)) is True
    assert bool(_cap_exc(gov_auth._validate_nonce_and_ts, 1, "not_hex!")) is True
    assert bool(_cap_exc(gov_auth._normalize_token_version, "v9")) is True
    assert bool(_cap_exc(gov_auth._normalize_bound_manifest_sha, "v1", "ab" * 32)) is True
    assert bool(_cap_exc(gov_auth._normalize_bound_manifest_sha, "v2", "bad")) is True
    assert bool(_cap_exc(gov_auth._assert_hex_token_parts, "zz", "ab" * 32)) is True
    assert bool(_cap_exc(gov_auth._extract_v2_manifest_part, ["v1", "1", "ab", "cd", "ef"], "v1")) is True
    assert bool(_cap_exc(gov_auth._parse_token_parts, "bad")) is True
    assert bool(_cap_exc(gov_auth._validate_token_window, 10, 0)) is True
    assert bool(_cap_exc(gov_auth._parse_bound_ephemeral_parts, "bad", 60, None)) is True


def test_g1_gov_auth_nonce_and_bound_errors() -> None:
    """[C-012][C-073] Copre error guards per conv_id, bound tier, manifest match, nonce expiry e verify_token."""
    assert bool(_cap_exc(gov_auth._validate_bound_conv_id, "bad cid!")) is True
    assert bool(_cap_exc(gov_auth._normalize_bound_tier, "BAD")) is True
    assert bool(_cap_exc(gov_auth._assert_unbound_v2_allowed, "v2", "ab" * 32)) is True
    assert bool(_cap_exc(gov_auth._verify_bound_manifest_match, "ab" * 32, "0" * 64)) is True
    assert bool(_cap_exc(gov_auth.verify_or_consume_governance_nonce, "", 1, 60, check_replay=True)) is True
    assert bool(_cap_exc(gov_auth._validate_nonce_expiry_entry, "k", True, Path("n.json"))) is True
    assert bool(_cap_exc(gov_auth._validate_nonce_expiry_entry, "k", float("inf"), Path("n.json"))) is True
    assert bool(_cap_exc(gov_auth.verify_bound_ephemeral_token, "tok", "", conv_id="cid_1")) is True
    assert bool(_cap_exc(gov_auth.verify_bound_ephemeral_token, "tok", "ok reason", conv_id="cid_1", max_ttl_sec=0)) is True
    assert bool(_cap_exc(gov_auth.verify_governance_token, "v2-bound:1:10:aa:cid:" + "0" * 64 + ":bb", "reason")) is True
    assert bool(_cap_exc(gov_auth.verify_governance_token, "v1:1:aa:bb", "")) is True


def test_g1_cov_lock_refreeze_and_active_hmac_ttl(g1_cov_ws: Path) -> None:
    """[C-012][C-016] Copre lock refreeze, ratchet missing/low, active HMAC TTL e quarantine/sublanes."""
    r = g1_cov_ws
    lk = r / "nk_tracking" / "governance_lock.json"
    write_oracle_lock_manifest(lk, r / "scripts", {"a.py": compute_lf_sha256(r / "scripts" / "a.py")}, sign_hmac=True)
    w2_lr._apply_single_lock_refreeze(r, "governance_lock.json", lk, ["scripts/b.py"], ["scripts/a.py"])
    write_oracle_lock_manifest(lk, r / "scripts", {"a.py": compute_lf_sha256(r / "scripts" / "a.py")}, sign_hmac=True)
    emp_err = _cap_exc(w2_lr._build_single_refrozen_lock_entry, r, "governance_lock.json", lk, [], ["scripts/a.py"])
    dst_b, stg_b = r / "nk_tracking" / "dst_b.json", r / "nk_tracking" / "stg_b.json"
    dst_b.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}}}), encoding="utf-8")
    stg_b.write_text("{}", encoding="utf-8")
    b1 = _cap_exc(w2_gr._verify_quality_baseline_ratchet, dst_b, stg_b)
    stg_b.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 90.0}}}), encoding="utf-8")
    b2 = _cap_exc(w2_gr._verify_quality_baseline_ratchet, dst_b, stg_b)
    act_d = r / "act_dir"
    act_d.mkdir()
    d_err = _cap_exc(w2_tsg._read_active_regular_text, act_d)
    bad_hm = _cap_exc(w2_tsg._verify_active_hmac_and_ttl, {"hmac_sha256": "0" * 64})
    from _internal.tensor_rsi import ensure_tensor_hmac_key as _tr_ek
    key_ts = _tr_ek()
    p_exp = {"session_id": "s1", "expires_at": 1.0}
    p_exp["hmac_sha256"] = hmac.new(key_ts, w2_tsg.canonical_json_bytes(p_exp), hashlib.sha256).hexdigest()
    p_fut = {"session_id": "s1", "expires_at": 9_999_999_999.0, "issued_at": 9_999_999_999.0}
    p_fut["hmac_sha256"] = hmac.new(key_ts, w2_tsg.canonical_json_bytes(p_fut), hashlib.sha256).hexdigest()
    w2_tsg._cleanup_roll_forward_staging({"cleanup_staging": True, "staging_dir": str(r / "scripts")}, r)
    snap_d = r / "snap_bad_m"
    snap_d.mkdir()
    (snap_d / "manifest.json").write_text("[]", encoding="utf-8")
    lr_nd = _cap_exc(w2_lr._load_verified_snapshot_manifest, snap_d, "b1", "0" * 12, None, repo_root=r)
    (snap_d / "manifest.json").write_text('{"entries": []}', encoding="utf-8")
    lr_nh = _cap_exc(w2_lr._load_verified_snapshot_manifest, snap_d, "b1", "0" * 12, None, repo_root=r)
    assert "empty_files_map" in emp_err and "Metriche" in b1 and "100.0%" in b2
    assert "regolare" in d_err and "HMAC" in bad_hm
    assert "scaduta" in _cap_exc(w2_tsg._verify_active_hmac_and_ttl, p_exp)
    assert "futuro" in _cap_exc(w2_tsg._verify_active_hmac_and_ttl, p_fut)
    assert "oggetto JSON" in lr_nd and "snapshot_hmac" in lr_nh


def test_g1_cov_quarantine_sublane_and_wal_v3(g1_cov_ws: Path) -> None:
    """[C-011][C-015] Copre quarantine guard, sublane conflict, WAL fallback, JournalV3 e CTO enqueue."""
    r = g1_cov_ws
    lanes_d = r / ".staging" / "lanes"
    (lanes_d / "par_m_1" / "scripts").mkdir(parents=True)
    (lanes_d / "par_m_2" / "scripts").mkdir(parents=True)
    (lanes_d / "par_m").mkdir(parents=True)
    (lanes_d / "stray.txt").write_text("x", encoding="utf-8")
    (lanes_d / "par_m_1" / "scripts" / "x.py").write_text("X=1\n", encoding="utf-8")
    (lanes_d / "par_m_2" / ".deleted_files.json").write_text('["scripts/x.py"]', encoding="utf-8")
    (r / ".staging" / ".gitkeep").write_text("", encoding="utf-8")
    (r / "nk_tracking" / "checkpoint_1.json").write_text("{}", encoding="utf-8")
    dr_s = lanes_d / "l_dr"
    (dr_s / "scripts").mkdir(parents=True, exist_ok=True)
    (dr_s / "scripts" / "d1.py").write_text("D=1\n", encoding="utf-8")
    (dr_s / ".deleted_files.json").write_text('["scripts/gone.py"]', encoding="utf-8")
    dr_p1 = w2_dr._collect_staged_changed_paths(dr_s)
    (dr_s / ".deleted_files.json").write_text("{bad", encoding="utf-8")
    dr_p2 = w2_dr._collect_staged_changed_paths(dr_s)
    eng_fb = w2_eng.TwoPhaseCommitEngine()
    eng_fb.MAX_RETRIES = 1
    j_dir = w2_jrn.MultiBatchJournalV3.get_active_batches_dir(r)
    j_dir.mkdir(parents=True, exist_ok=True)
    w2_jrn.MultiBatchJournalV3.cleanup_batch(j_dir / "no_jf.json", None)
    w2_jrn._close_promote_journal(use_multi=False, jf=None, jr=r / "no_jr", bd=None)
    w2_prom._make_batch_rollback_cb({"entries": []}, False, None, r / "no_jr", None, root=r, seal_backup=[None])()
    mv_os = types.SimpleNamespace(move=lambda *_a: _raise_exc(OSError, "mv"))
    w2_cto.enqueue_lane(r, "lu1", rebase_count=1, queue_path=r / "q_upd.json")
    w2_cto.enqueue_lane(r, "lu1", rebase_count=3, barrier_threshold=2, queue_path=r / "q_upd.json")
    assert len(w2_sub.discover_sublanes(r, "par_m")) == 2 and len(w2_sub._detect_and_collect_disjoint_merge(r, [("par_m_1", lanes_d / "par_m_1"), ("par_m_2", lanes_d / "par_m_2")])[2]) == 1
    assert w2_prom._move_staging_item_to_quarantine(r / ".staging" / ".gitkeep", r / ".staging", r / "q", True, shutil) is None
    assert w2_prom._move_staging_item_to_quarantine(lanes_d / "stray.txt", r / ".staging", r / "q", True, shutil) is None
    assert w2_prom._move_staging_item_to_quarantine(dr_s / "scripts" / "d1.py", dr_s, r / "q", False, mv_os) is None
    assert eng_fb._shadow_swap_fallback(r / "no_src.bin", r / "no_dst.bin") is False and len(dr_p1) == 2 and ".deleted_files.json" in dr_p2
    assert bool(_cap_exc(w2_sub._assert_not_tier_b_forbidden_mutation, "nk_tracking/checkpoint_1.json", r / "nk_tracking" / "checkpoint_1.json", is_delete=False)) is True
    assert not _cap_exc(w2_sub._materialize_parent_verified, r, lanes_d / "par_m", "par_m", r / "no_tmp", {}, ["docs/gone.txt"], {})
    assert bool(_cap_exc(w2_sub._verify_broker_tier_b_attestation_strict, r, r / ".staging", [], [], "", "v2-bound:x", "0" * 64, "c1")) is True


def test_g1_cov_mutex_win32_and_posix_branches(isolated_nk_env: Path) -> None:
    """[C-011][C-012] Copre rami Kernel32 e POSIX di Win32NamedMutex senza monkeypatch fixture."""
    _ = isolated_nk_env
    fk32 = _FK32()
    k32_mods = tuple(filter(lambda m: hasattr(m, "_kernel32"), (*w2_const._FACADE_MODULES, sys.modules.get("scripts.win32_2pc_engine"), sys.modules.get("win32_2pc_engine"), w2_const)))
    orig_k32s, orig_fcntl = list(map(lambda m: (m, getattr(m, "_kernel32")), k32_mods)), getattr(w2_const, "_fcntl", None)
    try:
        w2_const._fcntl = types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda *_a: None)
        pm1, pm2 = w2_mtx.Win32NamedMutex("px_cov_m", timeout_ms=50, is_path=False), w2_mtx.Win32NamedMutex("px_cov_m", timeout_ms=50, is_path=False)
        pm1._acquire_posix()
        pm2._acquire_posix()
        pm2._release_posix()
        pm1._release_posix()
        for m in k32_mods:
            m._kernel32 = fk32
        fk32.cm, fk32.err = 0, 5
        m_cm_e = _cap_exc(w2_mtx.Win32NamedMutex("fk_m1", timeout_ms=5).acquire)
        fk32.cm, fk32.wf = 42, w2_const.WAIT_TIMEOUT
        m_to_e = _cap_exc(w2_mtx.Win32NamedMutex("fk_m2", timeout_ms=5).acquire)
        fk32.wf, fk32.err = 0xFFFFFFFF, 6
        m_fl_e = _cap_exc(w2_mtx.Win32NamedMutex("fk_m3", timeout_ms=5).acquire)
        fk32.wf = w2_const.WAIT_OBJECT_0
        m_ok = w2_mtx.Win32NamedMutex("fk_m4", timeout_ms=5)
        m_ok.acquire()
        m_ok.acquire()
        fk32.tid = 202
        m_th1, m_th2 = _cap_exc(m_ok.acquire), _cap_exc(m_ok.release)
        fk32.tid = 101
        m_ok.release()
        m_ok.release()
        m_ok.release()
        for m in k32_mods:
            m._kernel32 = None
        w2_const._fcntl = None
        m_nf_e = _cap_exc(w2_mtx.Win32NamedMutex("px_nf", timeout_ms=5).acquire)
        w2_const._fcntl = types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda *_a: _raise_exc(BlockingIOError, "busy"))
        m_pt_e = _cap_exc(w2_mtx.Win32NamedMutex("px_to", timeout_ms=0).acquire)
        w2_const._fcntl = types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda *_a: None)
        m_px = w2_mtx.Win32NamedMutex("px_rel_b", timeout_ms=10, is_path=False)
        m_px.acquire()
        m_px._reentry_depth = 2
        m_px.release()
        m_px._owning_thread_id = 99999999
        m_px_af = _cap_exc(m_px.release)
        m_px._owning_thread_id = None
        m_px.release()
        m_px.handle = -1
        m_px._release_posix()
    finally:
        for m, ok32 in orig_k32s:
            m._kernel32 = ok32
        w2_const._fcntl = orig_fcntl
    assert all((m_cm_e, m_to_e, m_fl_e, m_th1, m_th2, m_nf_e, m_pt_e, m_px_af)) is True


def test_g1_cov_retry_shadow_and_ratchet_nan(g1_cov_ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-011][C-013] Copre _replace_with_retry, shadow swap dir fail e NaN/corrupt ratchet."""
    r = g1_cov_ws
    dr_s = r / ".staging" / "lanes" / "l_dr"
    stg_qb = dr_s / "nk_tracking" / "quality_baseline.json"
    stg_qb.parent.mkdir(parents=True, exist_ok=True)
    dst_b, stg_b = r / "nk_tracking" / "dst_b.json", r / "nk_tracking" / "stg_b.json"
    sw_src, sw_dir = r / "sw_s.txt", r / "sw_d"
    sw_src.write_text("x", encoding="utf-8")
    sw_dir.mkdir()
    (sw_dir / "keep").write_text("y", encoding="utf-8")
    (r / "quarantine").mkdir()
    w2_eng.WriteAheadLogManager()._recover_wal_directory(r / "no_wal_d", r, r / "t_wal", set(), set(), time.time(), 60.0, [])
    w2_eng.WriteAheadLogManager()._recover_wal_directory(r / "quarantine", r, r / "t_wal", set(), set(), time.time(), 60.0, [])
    dst_b.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": float("nan")}, "unit_tests_total": {"value": 10}}}), encoding="utf-8")
    stg_b.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": float("nan")}, "unit_tests_total": {"value": 10}}}), encoding="utf-8")
    b_nan1, b_nan2 = _cap_exc(w2_gr._verify_quality_baseline_ratchet, dst_b, stg_b), _cap_exc(w2_gr._verify_quality_baseline_ratchet, dst_b, None)
    dst_b.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 105.0}, "unit_tests_total": {"value": 10}}}), encoding="utf-8")
    stg_b.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 10}}}), encoding="utf-8")
    b_reg = _cap_exc(w2_gr._verify_quality_baseline_ratchet, dst_b, stg_b)
    (r / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 10}}}), encoding="utf-8")
    stg_qb.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 90.0}, "unit_tests_total": {"value": 10}}}), encoding="utf-8")
    eb_no_ov = _cap_exc(w2_gr._enforce_batch_baseline_ratchet, r, dr_s, [stg_qb], False, False, None, [], governance_token=None, staging_manifest_sha256="0" * 64)
    eb_bad_tk = _cap_exc(w2_gr._enforce_batch_baseline_ratchet, r, dr_s, [stg_qb], False, True, "valid reason text", [], governance_token="bad", staging_manifest_sha256="0" * 64)
    stg_qb.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 10}}}), encoding="utf-8")
    w2_gr._enforce_batch_baseline_ratchet(r, dr_s, [stg_qb], False, False, None, [], governance_token=None, staging_manifest_sha256="0" * 64)
    stg_qb.write_text("{bad", encoding="utf-8")
    eb_cor = _cap_exc(w2_gr._enforce_batch_baseline_ratchet, r, dr_s, [stg_qb], True, False, None, [], governance_token=None, staging_manifest_sha256="0" * 64)
    assert bool(_cap_exc(w2_const._replace_with_retry, r / "no_s.t", r / "no_d.t", retries=2, delay_sec=0.0, replace_fn=lambda *_a: _raise_exc(PermissionError, "busy"), sleep_fn=lambda _s: None)) is True
    assert bool(_cap_exc(w2_const._replace_with_retry, r / "no_s.t", r / "no_d.t", retries=2, delay_sec=0.0, replace_fn=lambda *_a: _raise_exc(FileNotFoundError, "no"), sleep_fn=lambda _s: None)) is True
    assert w2_eng.TwoPhaseCommitEngine()._attempt_shadow_swap_once(sw_src, sw_dir, r / "sw_sh.tmp", r / "sw_old.tmp") is False
    assert all((b_nan1, b_nan2, b_reg, eb_no_ov, eb_bad_tk, eb_cor, _cap_exc(w2_gr._validate_entry_name, "bad."))) is True
    assert _collect_g1_swap_rollback_errors(r, monkeypatch) == []


def test_g1_cov_gov_auth_wal_cust_and_v3(g1_cov_ws: Path, tmp_path: Path) -> None:
    """[C-011][C-012] Copre gov_auth mint/verify errors, custom WAL recovery e JournalV3 confinement."""
    r = g1_cov_ws
    ga_tok = gov_auth.mint_governance_token("valid reason text", key_path=r / "fresh_keys" / "m_gov.key", token_version="v2", staging_manifest_sha256="0" * 64, repo_root=r)
    ga_key = gov_auth.ensure_governance_hmac_key(r / "fresh_keys" / "gov.key", repo_root=r)
    w_cust = w2_eng.WriteAheadLogManager(wal_dir=r / "w_cust", repo_root=r)
    w_cust.update_wal_state(r / "scripts" / "a.py", "no_tx", "COMMITTED")
    (r / "w_cust").mkdir(parents=True, exist_ok=True)
    (r / "w_cust" / "corrupt.wal").write_text("{bad", encoding="utf-8")
    rec_w: List[Dict[str, Any]] = []
    w_cust._recover_wal_directory(r / "w_cust", r, r / "t_wal", set(), set(), time.time(), 60.0, rec_w)
    wal_out = w_cust._replay_or_purge_wal_entry(r / "w_cust" / "x.wal", {"target_path": str(tmp_path / "out_wal.py"), "state": "PREPARED"}, r, True, set(), time.time(), 60.0)
    v3_act = w2_jrn.MultiBatchJournalV3.get_active_batches_dir(r)
    v3_act.mkdir(parents=True, exist_ok=True)
    snap_cor = w2_lr._resolve_repo_snapshot_root(r)[0] / "cor_s"
    snap_cor.mkdir(parents=True, exist_ok=True)
    (snap_cor / "manifest.json").write_text("{bad", encoding="utf-8")
    assert all((_cap_exc(gov_auth.mint_bound_ephemeral_token, "", "c1", "0" * 64), _cap_exc(gov_auth.mint_bound_ephemeral_token, "valid reason text", "c1", ""), _cap_exc(gov_auth.mint_governance_token, ""), ga_tok, ga_key.is_file())) is True
    assert all((_cap_exc(gov_auth._verify_bound_manifest_match, None, "0" * 64, token_version="v2"), _cap_exc(gov_auth.verify_governance_token, ga_tok, "valid reason text", key_path=r / "fresh_keys" / "m_gov.key", staging_manifest_sha256="1" * 64), _cap_exc(gov_auth._parse_token_parts, "bad"))) is True
    assert all((_cap_exc(gov_auth.verify_bound_ephemeral_token, "bad", ""), _cap_exc(gov_auth.verify_bound_ephemeral_token, "bad", "valid reason text", max_ttl_sec=0, conv_id="c1"), _cap_exc(gov_auth.verify_bound_ephemeral_token, "v2-bound:100:10:" + "a" * 32 + ":c1:" + "0" * 64 + ":TIER_X:" + "0" * 64, "valid reason text", conv_id="c1"))) is True
    assert all((_cap_exc(gov_auth.authorize_governance_override, "valid reason text", "v1:1:aa:" + "0" * 64, "x.py"), _cap_exc(gov_auth._authorize_bound_override, "v2-bound:x", "valid reason text", "c1", "0" * 64, None, 60, False))) is True
    assert bool(rec_w) and wal_out is None and isinstance(w2_lr.list_rollback_snapshots(r), list) and w2_tsg._read_active_regular_text(r / "no_act_file.json") is None
    assert bool(_cap_exc(w2_jrn.MultiBatchJournalV3._resolve_confined_batch_dir, v3_act, {"batch_dir": str(v3_act)}, "b1")) and bool(_cap_exc(w2_jrn.MultiBatchJournalV3._resolve_confined_batch_dir, v3_act, {"batch_dir": str(r)}, "b1"))


def test_g1_cov_canary_tsg_keys_cto_and_adr(g1_cov_ws: Path) -> None:
    """[C-013][C-016][C-080] Copre canary cleanup, tsg HMAC/journal keys, CTO CAS e ADR py_map/import."""
    r = g1_cov_ws
    dr_s = r / ".staging" / "lanes" / "l_dr"
    dr_s.mkdir(parents=True)
    cp_l = r / ".staging" / "lanes" / "l_cln"
    (cp_l / "empty_sub").mkdir(parents=True, exist_ok=True)
    (cp_l / "__pycache__").mkdir(parents=True, exist_ok=True)
    (r / "scripts" / "__pycache__").mkdir(parents=True, exist_ok=True)
    (cp_l / "__pycache__" / "res.pyc").write_bytes(b"0")
    (cp_l / ".gitkeep").write_text("", encoding="utf-8")
    cp_pf = cp_l / "promoted.py"
    cp_pf.write_text("P=1\n", encoding="utf-8")
    w2_sg._cleanup_promoted_staging(cp_l, [cp_pf], None)
    (r / "scripts" / "__pycache__" / "a.pyc").write_bytes(b"0")
    w2_sg._purge_production_bytecode(r, touched_rel_paths=["scripts/a.py"])
    (r / "scripts" / "__pycache__").mkdir(parents=True, exist_ok=True)
    (r / "scripts" / "__pycache__" / "b.pyo").write_bytes(b"0")
    w2_sg._purge_production_bytecode(r)
    from _internal.tensor_rsi import ensure_tensor_hmac_key as _tr_ek
    p_no_exp = {"session_id": "s1"}
    p_no_exp["hmac_sha256"] = hmac.new(_tr_ek(), w2_tsg.canonical_json_bytes(p_no_exp), hashlib.sha256).hexdigest()
    j_ts = r / "j_ts_stg"
    _create_dir_junction(j_ts, r / "scripts")
    try:
        ts_sha_e = _cap_exc(w2_tsg.compute_staging_manifest_sha256, j_ts)
    finally:
        _remove_dir_junction(j_ts)
    tk_p, jk_p = w2_tsg._resolve_tensor_hmac_key_path(), w2_jrn.resolve_journal_hmac_key_path()
    orig_tk_b = tk_p.read_bytes() if tk_p.is_file() else None
    orig_jk_b = jk_p.read_bytes() if jk_p.is_file() else None
    try:
        tk_p.parent.mkdir(parents=True, exist_ok=True)
        tk_p.write_bytes(b"")
        ts_emp_k = _cap_exc(w2_tsg._read_tensor_hmac_key)
        tk_p.unlink()
        ts_mis_k = _cap_exc(w2_tsg._read_tensor_hmac_key)
        jk_p.unlink(missing_ok=True)
        jrn_k_b = w2_jrn._ensure_and_read_journal_hmac_key()
    finally:
        tk_p.write_bytes(orig_tk_b) if orig_tk_b is not None else tk_p.unlink(missing_ok=True)
        if orig_jk_b is not None:
            jk_p.write_bytes(orig_jk_b)
    adr_pm = adr_mod._build_py_map(r, {}, [(r / ".staging" / "lanes" / "l1" / "scripts" / "x.py", "", "X=1"), (r / ".staging" / "scripts" / "y.py", "", "Y=1")])
    adr_ac: Dict[str, Any] = {}
    w2_cto._invoke_targeted_purge(lambda _r: None, r, [{"relative_path": "scripts/a.py"}], [])
    w2_cto._safe_reset_seqlock(r / "no_sq_r", r / "no_sq_k", use_clear=True)
    w2_cto._best_effort_flush_deferred_z2(r)
    w2_cto._run_post_commit_consolidation(r, bid="b1", post_consolidate=False, norm_lane="l1", milestone=None, committed=[], deleted=[], stg_sha="0" * 64, bl_upd=None, exp_bl_sha=None, ct_key=None)
    assert (not cp_l.exists(), bool(all((_cap_exc(w2_tsg._strict_loads_active_json, '{"a": NaN}', r / "a.json"), _cap_exc(w2_tsg._strict_loads_active_json, "{bad", r / "a.json"), _cap_exc(w2_tsg._strict_loads_active_json, "[]", r / "a.json"), _cap_exc(w2_tsg._verify_active_hmac_and_ttl, p_no_exp), ts_sha_e, ts_emp_k, ts_mis_k)))) == (True, True)
    assert (len(jrn_k_b) >= 32, bool(_cap_exc(w2_cto._assert_pre_swap_cas_and_subdirs, r, "l1", 999, None)), bool(_cap_exc(w2_cto._invoke_sandbox_evidence_gate, None, [], dr_s, r, "0" * 64, attested_tier_b=True))) == (True, True, True)
    assert ("scripts/x.py" in adr_pm, "scripts/y.py" in adr_pm, adr_mod._parse_py_entry("bad syntax (", "bad.py", adr_ac)[1] is not None) == (True, True, True)
    assert (adr_mod._find_forbidden_import_line("__import__('sqlite3')", "a.py", "sqlite3"), adr_mod._find_forbidden_import_line("from sqlite3 import connect", "a.py", "sqlite3")) == (1, 1)


def test_g1_cov_lock_refreeze_and_jv2_preimage(g1_cov_ws: Path) -> None:
    """[C-013][C-015] Copre lock_refreeze committed/prune/tier_b e JournalV2 preimage."""
    r = g1_cov_ws
    lr_fm: Dict[str, str] = {"no_such.py": "0" * 64}
    w2_lr._apply_committed_rel_to_map(r, "governance_lock.json", "docs/x.txt", lr_fm)
    w2_lr._apply_committed_rel_to_map(r, "governance_lock.json", "scripts/a.py", lr_fm)
    w2_lr._apply_committed_rel_to_map(r, "governance_lock.json", "scripts/no_such.py", lr_fm)
    lr_pr_m = {"nk_genome/patch_notes.md": "0" * 64}
    w2_lr._prune_excluded_oracle_keys("oracle_lock.json", lr_pr_m)
    with w2_lr.acquire_impacted_oracle_mutexes(r, ["docs/x.txt"]) as imp_m:
        lr_imp_empty = len(imp_m) == 0
    pre_f = r / "pre_bad.bin"
    pre_f.write_bytes(b"abc")
    orp_j, cln_j = r / "orphan_jr_root", r / "cln_v2_root"
    (orp_j / "orphan_b").mkdir(parents=True)
    (cln_j / "b1").mkdir(parents=True)
    (cln_j / "active_batch.json").write_text("{}", encoding="utf-8")
    w2_jrn.BatchJournalV2._prune_orphan_v2_batch_dirs(orp_j, orp_j / "active_batch.json")
    w2_jrn.BatchJournalV2.cleanup_journal(cln_j, cln_j / "b1")
    assert ("a.py" in lr_fm, "no_such.py" in lr_fm, bool(lr_pr_m), lr_imp_empty) == (True, False, False, True)
    assert bool(_cap_exc(w2_lr._assert_no_forbidden_sibling_keys, r / "no_scripts_root", "oracle_lock.json", {"../bad.py": "0" * 64})) is True
    assert (bool(_cap_exc(w2_lr._assert_tier_b_refreeze_ok, r, [".agents/rules/x.md"])), bool(_cap_exc(w2_lr._assert_tier_b_refreeze_ok, r, ["scripts/nk_sovereign_mcp.py"]))) == (True, True)
    assert (bool(_cap_exc(w2_jrn.BatchJournalV2._resolve_verified_preimage, {"preimage_file": str(r / "no_pre.bin")}, None, r / "scripts" / "a.py")), bool(_cap_exc(w2_jrn.BatchJournalV2._resolve_verified_preimage, {"preimage_file": str(pre_f), "preimage_sha256": "0" * 64}, None, r / "scripts" / "a.py"))) == (True, True)
    assert (w2_jrn.BatchJournalV2._target_matches_preimage(r / "no_t.py", "0" * 64), w2_jrn.BatchJournalV2._target_matches_preimage(pre_f, "0" * 64)) == (False, False)
    assert (w2_jrn.BatchJournalV2.rollback_from_manifest({"entries": "not_list"}), w2_jrn.BatchJournalV2.rollback_from_manifest({"entries": [{"no_target": 1}]})) == ([], [])
    assert (bool(_cap_exc(w2_jrn.BatchJournalV2.rollback_from_manifest, {"entries": [{"target_path": str(r / "pre_fail.py"), "existed_before": True, "preimage_file": str(r / "no_pre2.bin")}]})), not (orp_j.exists() or cln_j.exists())) == (True, True)


def test_g1_cov_sublanes_tier_b_and_structural_gate(g1_cov_ws: Path) -> None:
    """[C-015][C-016] Copre sublanes tier-B forbidden mutation, attestation strict e structural gate."""
    r = g1_cov_ws
    (r / "PATCH_NOTES.md").write_text("## [v1.0]\n- ok\n", encoding="utf-8")
    lanes_d = r / ".staging" / "lanes"
    (lanes_d / "par_m_1").mkdir(parents=True)
    (lanes_d / "par_m").mkdir(parents=True)
    (lanes_d / "bad!lane").mkdir()
    (r / "sub_m_bad").mkdir()
    (r / "sub_m_bad" / "bad.json").write_text("{bad", encoding="utf-8")
    w2_sub._best_effort_release_sid(r, "non_existent_sid_x")
    w2_sub._cleanup_sublanes_entries(r, [("s_cln", r / "no_s1")], True, True)
    assert (len(w2_sub._collect_tier_b_deletions(["scripts/a.py"], r, r.resolve())), bool(_cap_exc(w2_sub._assert_not_tier_b_forbidden_mutation, "patch_notes.md", r / "PATCH_NOTES.md", is_delete=False, stg_bytes=b"new"))) == (1, True)
    assert (bool(_cap_exc(w2_sub._verify_broker_tier_b_attestation_strict, r, r / ".staging", [], [".agents/rules/x.md"], "valid reason text", "v2-bound:x", "0" * 64, "c1")), bool(_cap_exc(w2_sub._verify_broker_tier_b_attestation_strict, r, r / ".staging", [], ["scripts/nk_sovereign_mcp.py"], "valid reason text", "v2-bound:x", "0" * 64, "c1", attested_tier_c=False))) == (True, True)
    assert (len(w2_sub.discover_sublanes(r, "par_m")), w2_sub._run_structural_merge_check(r / "sub_m_bad", "par_m")["passed"], w2_sub._evaluate_pre_promote_gate(r, r / "sub_m_bad", "par_m", True, None, merge_only=True)["passed"]) == (1, False, False)
    assert (w2_sub.is_sublane_of("par_m", "par_m"), w2_sub.is_sublane_of("par_m-1", "par_m")) == (False, True)


def test_g1_cov_canary_copy_and_constants(g1_cov_ws: Path) -> None:
    """[C-011][C-080] Copre copy_tree_no_reparse e DTO IPC fallback."""
    r = g1_cov_ws
    wc_p, ct_src = r / "wc_f.bin", r / "ct_src"
    wc_p.write_bytes(b"old")
    w2_sg._write_clean_bytes(wc_p, b"new")
    (ct_src / "__pycache__").mkdir(parents=True)
    (ct_src / "__pycache__" / "x.pyc").write_bytes(b"0")
    (ct_src / "sub").mkdir()
    (ct_src / "sub" / "f.py").write_text("F=1\n", encoding="utf-8")
    w2_sg._copy_tree_no_reparse(ct_src, r / "ct_dst")
    _create_dir_junction(ct_src / "j_bad", r / "scripts")
    try:
        ct_j_err = _cap_exc(w2_sg._copy_tree_no_reparse, ct_src, r / "ct_dst2")
    finally:
        _remove_dir_junction(ct_src / "j_bad")
    c_p1 = w2_const._StdlibIPCPointerReturn("u", "0" * 64, 1, 2)
    c_p2 = w2_const._StdlibTwoPhaseCommitPrepare("t", "p", "s", "0" * 64, 1, 1.0)
    c_p3 = w2_const._StdlibTwoPhaseCommitVerdict("t", "COMMIT")
    assert (wc_p.read_bytes(), (r / "ct_dst" / "sub" / "f.py").is_file(), bool(ct_j_err)) == (b"new", True, True)
    assert (c_p1.model_dump()["status"], "u" in c_p1.model_dump_json(), c_p2.model_dump()["timeout_ms"], "t" in c_p2.model_dump_json(), c_p3.model_dump()["verdict"], "COMMIT" in c_p3.model_dump_json()) == ("OK", True, 5000, True, "COMMIT", True)
    assert not w2_const._is_reparse_point(r / "no_rp", k32=types.SimpleNamespace(GetFileAttributesW=lambda _p: w2_const.INVALID_FILE_ATTRIBUTES))


def test_g1_cov_tier_cls_stats_and_delta_regate(g1_cov_ws: Path) -> None:
    """[C-073][C-080] Copre tier_classifier stats/overlay e delta_regate audit/seqlock."""
    r = g1_cov_ws
    tc_syn, tc_cp = r / "scripts" / "syn_bad.py", r / "scripts" / "a_copy.py"
    tc_syn.write_text("def (\n", encoding="utf-8")
    tc_cp.write_bytes((r / "scripts" / "a.py").read_bytes())
    tc_p1, tc_p2, tc_p3 = w2_tc._parse_cached_file_refs(tc_syn, "scripts/syn_bad.py"), w2_tc._parse_cached_file_refs(tc_syn, "scripts/syn_bad.py"), w2_tc._parse_cached_file_refs(tc_cp, "scripts/a.py")
    tc_st1 = w2_tc._snapshot_dir_py_stats(r / "scripts")
    tc_m1 = w2_tc._stats_still_match(tc_st1)
    tc_cp.unlink()
    dr_s = r / ".staging" / "lanes" / "l_dr"
    (dr_s / "scripts").mkdir(parents=True, exist_ok=True)
    (dr_s / "DECISIONS.md").write_text("## ADR-0001\n- ok\n", encoding="utf-8")
    dr_viols: List[str] = []
    dr_sa = w2_dr._record_audit_report(types.SimpleNamespace(metrics={"sast_violations_count": 2}, is_valid=False, violations=[types.SimpleNamespace(message="m1")]), r / "a.py", dr_viols)
    assert (bool(tc_p1[2]), bool(tc_p2[2]), bool(tc_p3[2]), w2_tc._snapshot_dir_py_stats(None), tc_m1, w2_tc._stats_still_match(tc_st1)) == (True, True, False, (), True, False)
    assert (w2_tc._has_syntax_error_in_overlay(r, None, "scripts/syn_bad.py"), w2_tc._has_syntax_error_in_overlay(r, None, "docs/x.md"), w2_tc._classify_decisions_md_tier(r, None), w2_tc._classify_decisions_md_tier(r, dr_s) in ("TIER_A", "TIER_C")) == (True, False, "TIER_C", True)
    assert (w2_dr._resolve_t2_regate_targets(r, dr_s)[0], dr_sa, len(dr_viols), w2_dr._audit_scripts_tree(r / "no_mir_a", r, dr_s)["passed"]) == (("tests",), 2, 1, True)
    assert all((w2_dr._is_seqlock_pending({"seqlock_seq": 3}), not w2_dr._is_seqlock_pending({"seqlock_seq": True}), w2_dr._is_seqlock_pending({"seqlock_writing": True}), not w2_dr._heads_seqlock_consistent({"seqlock_writing": True}, {}), w2_dr._heads_seqlock_consistent({"seq": 1, "seqlock_seq": 2, "last_record_hash": "a", "hmac_sha256": "b"}, {"seq": 1, "seqlock_seq": 2, "last_record_hash": "a", "hmac_sha256": "b"})))


def test_g1_cov_constants_err_and_tier_role(g1_cov_ws: Path) -> None:
    """[C-011][C-073] Copre validazione _Stdlib* IPC, _validate_win32_canonical_rel_path e classify_repo_role."""
    r = g1_cov_ws
    (r / "ext_role").mkdir()
    (r / "ext_role" / "nk_project.json").write_text("{}", encoding="utf-8")
    (r / "ext_dir" / "src").mkdir(parents=True)
    hub_fake_ext = r / "NK Proget" / "Locale" / "FakeHub"
    (hub_fake_ext / ".agents" / "skills").mkdir(parents=True)
    (hub_fake_ext / "scripts").mkdir(parents=True)
    (hub_fake_ext / "scripts" / "tensor_rsi.py").write_text("# x\n", encoding="utf-8")
    (hub_fake_ext / "nk_project.json").write_text("{bad", encoding="utf-8")
    bad_nk = r / "bad_nk_proj"
    bad_nk.mkdir()
    (bad_nk / "nk_project.json").write_text("{bad", encoding="utf-8")
    for bad_rel in ("", "a:b", ".../x", ".git/x", "a./b", "."):
        assert bool(_cap_exc(w2_const._validate_win32_canonical_rel_path, bad_rel)) is True
    assert bool(_cap_exc(w2_const._StdlibIPCPointerReturn, "u", "0" * 64, 1, 2, status="BAD")) is True
    assert bool(_cap_exc(w2_const._StdlibTwoPhaseCommitPrepare, "t", "p", "s", "0" * 64, 1, 1.0, timeout_ms=True)) is True
    assert bool(_cap_exc(w2_const._StdlibTwoPhaseCommitVerdict, "t", "BAD")) is True
    assert w2_tc.classify_repo_role(r / "ext_role") == "EXTERNAL_APP"
    assert w2_tc.classify_repo_role(r / "ext_dir") == "EXTERNAL_APP"
    assert w2_tc.classify_repo_role(None) == "HUB_SOVEREIGN"
    assert (w2_tc.classify_repo_role(hub_fake_ext), w2_tc.classify_repo_role(bad_nk), w2_tc._has_valid_nk_project_json(bad_nk), w2_tc._has_valid_nk_project_json(r / "ext_role")) == ("HUB_SOVEREIGN", "HUB_SOVEREIGN", False, True)


def test_g1_cov_promoter_and_lock_refreeze(g1_cov_ws: Path) -> None:
    """[C-013][C-080] Copre promoter Tier-A e lock_refreeze args/preimage."""
    r = g1_cov_ws
    write_oracle_lock_manifest(r / "nk_tracking" / "governance_lock.json", r / "scripts", {"a.py": compute_lf_sha256(r / "scripts" / "a.py")}, sign_hmac=True)
    (r / "docs_pr" / "docs").mkdir(parents=True)
    pr_doc, pr_del_b = r / "docs_pr" / "docs" / "a.md", r / "pr_del_b.json"
    pr_doc.write_text("hi", encoding="utf-8")
    pr_del_b.write_text("{bad", encoding="utf-8")
    assert (w2_prom._is_broker_tier_a_only_batch(r, r / ".staging", [], r / "no_del_pr.json"), w2_prom._is_broker_tier_a_only_batch(r, r / ".staging", [], pr_del_b), w2_prom._is_broker_tier_a_only_batch(r, r / "docs_pr", [pr_doc], r / "no_del_pr.json"), w2_prom._resolve_eff_sandbox_required(r, r / "docs_pr", [pr_doc], r / "no_del_pr.json", None, True)) == (False, False, True, False)
    assert (len(w2_prom._collect_pre_lock_rels([pr_doc], r / "docs_pr", pr_del_b)), w2_prom.quarantine_staging(r, lane_id="no_lane_q")["passed"], w2_lr.refreeze_impacted_locks_atomic(r, ["docs/x.md"], [], pre_lock_valid=False, has_valid_gov_token=False)) == (1, True, [])
    assert all((_cap_exc(w2_lr.refreeze_impacted_locks_atomic, r, ["scripts/a.py"], [], pre_lock_valid=False, has_valid_gov_token=False), _cap_exc(w2_lr._validate_batch_id, ""), _cap_exc(w2_lr._validate_batch_id, "bad!id"), _cap_exc(w2_lr._resolve_source_preimage, {"preimage_file": str(r / "no_p.bin"), "preimage_rel": "p.bin"}, r), not w2_lr._copy_entry_preimage({"existed_before": False}, r, r)["existed_before"]))


def test_g1_cov_canary_tsg_anchor_and_adr_decisions(g1_cov_ws: Path, tmp_path: Path) -> None:
    """[C-013][C-016][C-080] Copre canary preswap, tsg anchor e ADR parse."""
    r = g1_cov_ws
    (r / "ext_role").mkdir()
    (r / "ext_role" / "nk_project.json").write_text("{}", encoding="utf-8")
    w2_sg.run_golden_core_preswap_canary(r / "ext_role", (), ())
    w2_sg.run_golden_core_preswap_canary(r, (), ())
    w2_sg.run_post_swap_live_canary(r, is_tier_c=False)
    w2_sg.run_post_swap_live_canary(r / "ext_role", is_tier_c=True)
    (r / "del_p" / "sub" / "deep").mkdir(parents=True)
    (r / "del_p" / "keep.txt").write_text("k", encoding="utf-8")
    w2_tsg._prune_deleted_parent_dirs([r / "del_p" / "sub" / "deep", r / "del_p" / "sub" / "gone"], r, r.resolve())
    (r / "git_lock_d" / ".git").mkdir(parents=True)
    (r / "git_lock_d" / ".git" / "index.lock").write_text("", encoding="utf-8")
    (r / "PATCH_NOTES.md").write_text("## [v1.0]\n- ok\n", encoding="utf-8")
    (r / "pn_anc.md").write_text("milestone_anchor_id: M123\n", encoding="utf-8")
    dr_s = r / ".staging" / "lanes" / "l_dr"
    dr_s.mkdir(parents=True, exist_ok=True)
    (dr_s / "DECISIONS.md").write_text("## ADR-0001\n- ok\n", encoding="utf-8")
    adr_ed1 = adr_mod._read_effective_decisions(r, (r, dr_s, ["DECISIONS.md"]))[0]
    adr_ed2 = adr_mod._read_effective_decisions(r, (r, dr_s, []))[0]
    (r / "DECISIONS.md").write_text("", encoding="utf-8")
    adr_ed3 = adr_mod._read_effective_decisions(r, (r, r / "empty_stg_a", []))[0]
    adr_bm3, adr_sh3 = adr_mod.build_adr_entry_markdown("", title="T", decision="D", supersedes=["ADR-0000"])
    assert (w2_tsg._is_safe_prunable_dir(r / "nk_tracking", r, r.resolve()), w2_tsg._is_safe_prunable_dir(tmp_path / "out_pr", r, r.resolve()), w2_tsg._wait_git_index_unlocked(r / "git_lock_d", max_wait_s=0.0)) == (False, False, False)
    assert (w2_tsg._extract_anchor_from_patch_notes(r / "no_pn.md"), w2_tsg._extract_anchor_from_patch_notes(r / "PATCH_NOTES.md"), w2_tsg._extract_anchor_from_patch_notes(r / "pn_anc.md")) == (None, None, "M123")
    assert (w2_tsg.build_namespaced_stash_ref("l1").startswith("nk_2pc_l1_"), w2_tsg.build_namespaced_stash_ref(None).startswith("nk_2pc_legacy_")) == (True, True)
    assert (adr_ed1 is None, adr_ed2 is not None, adr_ed3, len(adr_sh3), "## ADR-0001:" in adr_bm3) == (True, True, "", 64, True)


def test_g1_cov_adr_parse_glob_and_epoch(g1_cov_ws: Path) -> None:
    """[C-016] Copre ADR parse, glob e format_clade_with_adr_epoch."""
    r = g1_cov_ws
    (r / "DECISIONS.md").write_text(adr_mod.build_adr_entry_markdown("", title="T", decision="D")[0], encoding="utf-8")
    assert all((adr_mod._safe_rel_posix("") is None, adr_mod._safe_rel_posix("/abs") is None, adr_mod._safe_rel_posix("a:b") is None, adr_mod._safe_rel_posix(".") is None, adr_mod._safe_rel_posix("bad.") is None, adr_mod._parse_supersedes("none") == [], adr_mod._parse_supersedes("ADR-0001, ADR-0002") == ["ADR-0001", "ADR-0002"]))
    assert all((_cap_exc(adr_mod._parse_meta_fields, ["", "- Status: ACCEPTED"], 0, "ADR-0001"), _cap_exc(adr_mod._parse_single_section, ["## ADR-0001: T", "- Status: ACCEPTED", "- Date: 2026-01-01", "- Supersedes: none", "- Invariants: {bad", "- Prev-Event-SHA256: " + "0" * 64, "- Event-SHA256: " + "0" * 64], 0), _cap_exc(adr_mod._parse_single_section, ["## ADR-0001: T", "- Status: ACCEPTED", "- Date: 2026-01-01", "- Supersedes: none", "- Invariants: {}", "- Prev-Event-SHA256: " + "0" * 64, "- Event-SHA256: " + "0" * 64], 0)))
    assert all((adr_mod.format_clade_with_adr_epoch("c1", r / "no_dec") == "c1", adr_mod.format_clade_with_adr_epoch("c1@01234567", r) == "c1@01234567", adr_mod.format_clade_with_adr_epoch("c1", r).startswith("c1@"), adr_mod._glob_match("a/b/c.py", "a/**/c.py"), not adr_mod._glob_match("a/b.py", "a/c.py"), adr_mod._scandir_sorted(r / "no_sc_d") == [], adr_mod._is_deleted_rel("a/b.py", {"a"})))
    assert (bool(_cap_exc(adr_mod.build_adr_entry_markdown, "", title="T", decision="D", status="BAD")), bool(_cap_exc(adr_mod.build_adr_entry_markdown, "## ADR-0001: T\n- status: BAD", title="T", decision="D"))) == (True, True)


def test_g1_cov_cto_queue_and_sublane_reparse(g1_cov_ws: Path) -> None:
    """[C-014][C-015] Copre CTO queue barrier e sublane reparse chain."""
    r = g1_cov_ws
    q_c2, lanes_d = r / "q_c2.json", r / ".staging" / "lanes"
    w2_cto.enqueue_lane(r, "lb1", rebase_count=3, barrier_threshold=2, queue_path=q_c2)
    cto_t1, cto_t2 = w2_cto.is_lane_turn(r, "lb1", queue_path=q_c2), w2_cto.is_lane_turn(r, "lb2", queue_path=q_c2)
    w2_cto.record_rebase_and_promote_barrier(r, "lb2", barrier_threshold=1, queue_path=q_c2)
    cto_b2 = w2_cto.record_rebase_and_promote_barrier(r, "lb2", barrier_threshold=1, queue_path=q_c2)
    cto_ls = w2_cto.list_queue_items(r, queue_path=q_c2)
    cto_dq1, cto_dq2 = w2_cto.dequeue_lane(r, "lb1", queue_path=q_c2), w2_cto.dequeue_lane(r, "no_l", queue_path=r / "no_q2.json")
    (lanes_d / "par_m_1" / "scripts").mkdir(parents=True)
    (lanes_d / "par_m_1" / "scripts" / "x.py").write_text("X=1\n", encoding="utf-8")
    (lanes_d / "par_m_3").mkdir(parents=True)
    (lanes_d / "par_m_3" / ".gitkeep").write_text("", encoding="utf-8")
    (lanes_d / "par_m_3" / ".deleted_files.json").write_text('["scripts/x.py", "scripts/y_del.py"]', encoding="utf-8")
    sub_mf, sub_md, sub_cf = w2_sub._detect_and_collect_disjoint_merge(r, [("par_m_1", lanes_d / "par_m_1"), ("par_m_3", lanes_d / "par_m_3")])
    j_sub_rp = r / "j_sub_rp"
    _create_dir_junction(j_sub_rp, r / "scripts")
    try:
        sub_rp1 = _cap_exc(w2_sub._assert_no_reparse_in_chain, j_sub_rp, j_sub_rp, "ctx")
        sub_rp2 = _cap_exc(w2_sub._assert_no_reparse_in_rel_chain, j_sub_rp, "a.py")
        sub_rp3 = _cap_exc(w2_sub._assert_no_reparse_in_rel_chain, r, "j_sub_rp/a.py")
    finally:
        _remove_dir_junction(j_sub_rp)
    assert (cto_t1, cto_t2, cto_b2["priority_barrier"], len(cto_ls)) == ((True, None), (False, "lb1"), True, 2)
    assert (cto_dq1, cto_dq2, w2_cto._lookup_lane_seq_fail_closed(r / "no_ct_r", "l1")) == (True, False, None)
    assert (bool(_cap_exc(w2_sub._resolve_explicit_sublanes, r, "par_m", ["other_l"])), len(w2_sub._resolve_explicit_sublanes(r, "par_m", ["par_m_1"])), w2_sub._walk_sublane_writes("s_no", r / "no_sub_d")) == (True, 1, {})
    assert (len(sub_cf), "scripts/y_del.py" in sub_md, "scripts/x.py" in sub_mf, bool(_cap_exc(w2_sub._materialize_tmp_with_hashes, r, r / "tmp_m_miss", {"scripts/g.py": ("s1", r / "gone_g.py")}, [])), all((sub_rp1, sub_rp2, sub_rp3))) == (1, True, True, True, True)


def test_g1_guards_ratchet_and_staging_validation(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-013] Copre dual-schema ratchet, v2 override, ADS/trailing-space, _scan_staging_canonical e DAST validator."""
    mets, pct, tot = w2_gr._extract_dual_schema_baseline({"total_tests": 10, "pass_rate_pct": 100.0, "failed_tests": 0})
    dict_v = w2_gr._verify_dict_baseline_ratchet({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 5}}}, None, lambda _p: [])["verdict"]
    dst_bl, stg_bl = tmp_path / "nk_tracking" / "quality_baseline.json", tmp_path / ".staging" / "nk_tracking" / "quality_baseline.json"
    dst_bl.parent.mkdir(parents=True)
    stg_bl.parent.mkdir(parents=True)
    dst_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 5}}}), encoding="utf-8")
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 6}}}), encoding="utf-8")
    assert (pct, tot, mets["unit_tests_total"], dict_v, w2_gr._verify_quality_baseline_ratchet(dst_bl, stg_bl)["total_tests"]) == (100.0, 10, 10, "PASS", 6)

    stg_d = tmp_path / "stg_scan" / ".staging"
    (stg_d / "sub" / "lanes").mkdir(parents=True)
    (stg_d / "sub" / ".deleted_files.json").write_text("[]", encoding="utf-8")
    (stg_d / "sub" / "lanes" / "f.py").write_text("F = 1\n", encoding="utf-8")
    scanned = {p.relative_to(stg_d).as_posix() for p in w2_gr._scan_staging_canonical(stg_d, (tmp_path / "stg_scan").resolve(), subdirs=["sub"])}
    assert scanned == {"sub/.deleted_files.json", "sub/lanes/f.py"}

    rep_k = nkc_led.ensure_report_signing_hmac_key(Path(os.environ["NK_REPORT_SIGNING_HMAC_KEY_PATH"]))
    gov_k = gov_auth.ensure_governance_hmac_key(isolated_ex06_root / "governance_hmac.key")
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
    assert ovr == ["ratchet_down:nk_tracking/quality_baseline.json"]

    (repo_rat / "nk_tracking" / "low.json").write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 50.0}}}), encoding="utf-8")
    (repo_rat / "nk_tracking" / "empty_m.json").write_text("{}", encoding="utf-8")
    j_gr = tmp_path / "stg_scan" / ".staging" / "out_j"
    _create_dir_junction(j_gr, tmp_path / "out_gr_target")
    try:
        j_err = _cap_exc(w2_gr._scan_staging_canonical, tmp_path / "stg_scan" / ".staging", (tmp_path / "stg_scan").resolve())
    finally:
        _remove_dir_junction(j_gr)
    assert w2_gr._has_holdout_failure({"holdout_passed": False}) is True
    assert w2_gr._has_sub_report_failure({"profile": "evil"}) is True
    assert w2_gr._has_sandbox_failure_flag({"timed_out": True}, "", "") is True
    assert bool(_cap_exc(w2_gr._assert_sandbox_report_payload_valid, {"passed": True, "dry_run": True})) is True
    assert bool(_cap_exc(w2_gr._coerce_finite_pass_rate, float("nan"))) is True
    assert bool(_cap_exc(w2_gr._verify_quality_baseline_ratchet, repo_rat / "nk_tracking" / "low.json", None)) is True
    assert bool(_cap_exc(w2_gr._verify_quality_baseline_ratchet, repo_rat / "nk_tracking" / "empty_m.json", None)) is True
    assert "fuori" in j_err or "reparse point vietato" in j_err.lower()


def test_g1_guards_ratchet_dual_schema_and_names() -> None:
    """[C-013] Copre ratchet baseline dual-schema, coerce pass rate, entry name e sandbox loaders."""
    for bad_name in ("bad:ads", "trail.", "trail "):
        assert bool(_cap_exc(w2_gr._validate_entry_name, bad_name)) is True
    assert bool(_cap_exc(w2_gr._coerce_finite_pass_rate, None)) is True
    assert w2_gr._parse_baseline_pass_rate({}, {}) is None
    assert w2_gr._extract_dual_schema_baseline({"metrics": {"unit_tests_pass_pct": 100.0, "total_golden_tests": 7}})[2] == 7
    assert w2_gr._extract_dual_schema_baseline({"pass_rate": 100.0, "golden_tests_count": 4})[2] == 4
    assert w2_gr._extract_dual_schema_baseline({"metrics": {"unit_tests_pass_pct": {"value": 99.0}, "unit_tests_total": {"value": 8}}})[1:] == (99.0, 8)
    assert w2_gr._prepare_preloaded_for_stg_v3({"schema_version": 2}, {"schema_version": 3}, 100.0)["schema_version"] == 3
    assert bool(_cap_exc(w2_gr._assert_oracle_lock_coherent, lambda _p: ["anom"], [Path("x.json")])) is True
    assert bool(_cap_exc(w2_gr._verify_dict_baseline_ratchet, {}, None, lambda _p: [])) is True
    assert bool(_cap_exc(w2_gr._verify_quality_baseline_ratchet, Path("miss_a"), Path("miss_b"))) is True
    assert bool(_cap_exc(w2_gr._load_sandbox_report_payload, 123)) is True  # type: ignore[arg-type]
    assert bool(_cap_exc(w2_gr._load_sandbox_report_payload, Path("missing_sb.json"))) is True


def test_g1_guards_holdout_and_sandbox_flags() -> None:
    """[C-013] Copre holdout/sub-report/sandbox failure flags e _parse_sv_tuple."""
    for pay, exp_h in (({"f_holdout": True}, True), ({"f_holdout": "bad"}, True), ({"f_holdout": 1}, True), ({"f_holdout": False}, True), ({"holdout_failures": 1}, True), ({"holdout_failed": 2}, True)):
        assert w2_gr._has_holdout_failure(pay) is exp_h
    for pay_s in ({"sandbox_cleaned": False}, {"ast_guard": {"executed": True, "passed": False}}, {"pytest": {"executed": True, "passed": False}}, {"holdout_verification": {"executed": True, "passed": False}}):
        assert w2_gr._has_sub_report_failure(pay_s) is True
    for raw_sv, exp_sv in ((True, (0, 0)), (-5, (0, 0)), (float("nan"), (0, 0)), (7.0, (7, 0)), ("3.4", (3, 4)), ([2, 5], (0, 0))):
        assert w2_gr._parse_sv_tuple(raw_sv) == exp_sv
    assert w2_gr._has_nested_holdout_failure({"holdout_verification": {"mismatches": ["x"]}}) is True
    assert w2_gr._has_nested_holdout_failure({}) is False
    assert w2_gr._has_sandbox_failure_flag({"dast_passed": False}, "", "") is True
    assert w2_gr._has_sandbox_failure_flag({"exit_code": 2}, "", "") is True
    assert w2_gr._has_sandbox_failure_flag({"status": "FAIL"}, "FAIL", "") is True
    assert w2_gr._has_sandbox_failure_flag({"timed_out": True}, "", "") is True
    assert "atteso dizionario" in _cap_exc(w2_gr._assert_sandbox_report_payload_valid, {})
    assert bool(_cap_exc(w2_gr._assert_sandbox_report_payload_valid, {"passed": False})) is True
    assert bool(_cap_exc(w2_gr._assert_sandbox_report_payload_valid, {"status": "UNKNOWN"})) is True


def test_g1_canary_preswap_hooks_and_hardlink_guards(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-080][C-081] Copre validate_staging_json, purge pycache, hardlink/reparse guards e canary DI via probe_fn=."""
    _ = isolated_nk_env
    repo_sg = tmp_path / "repo_sg"
    stg = repo_sg / ".staging"
    (stg / "lanes" / "lx").mkdir(parents=True)
    (stg / "ok.json").write_bytes(b"\xef\xbb\xbf" + b'{"a":1}')
    (stg / "lanes" / "lx" / "ignored_bad.json").write_text("{bad", encoding="utf-8")
    assert w2_sg.validate_staging_json_files(stg) == (True, [])
    (stg / "bad.json").write_text("{bad", encoding="utf-8")
    (stg / "fffd.json").write_text('{"u":"\ufffd"}', encoding="utf-8")
    ok_bad, errs_bad = w2_sg.validate_staging_json_files(stg)
    w2_sg._cleanup_promoted_staging(stg, [stg / "ok.json", stg / "bad.json", stg / "fffd.json"])
    pc = repo_sg / "scripts" / "__pycache__"
    pc.mkdir(parents=True)
    (pc / "m.cpython-312.pyc").write_bytes(b"0")
    w2_sg._purge_production_bytecode(repo_sg, ["scripts/m.py", "README.md"])
    assert (ok_bad, len(errs_bad) >= 2, (stg / ".gitkeep").is_file(), not pc.exists()) == (False, True, True, True)

    src_r, mir_r = tmp_path / "src_h", tmp_path / "mir_h"
    (src_r / "scripts" / "__pycache__").mkdir(parents=True)
    (src_r / "scripts" / "__pycache__" / "a.pyc").write_bytes(b"p")
    orig_f = src_r / "scripts" / "nk_hook_gate.py"
    orig_f.write_bytes(b"PROD = 1\n")
    w2_sg._copy_tree_no_reparse(src_r, mir_r)
    w2_sg._write_staged_hook_files(mir_r, [(orig_f, "scripts/nk_hook_gate.py", orig_f, b"STAGED = 2\n", "0" * 64)])
    assert (orig_f.read_bytes(), (mir_r / "scripts" / "nk_hook_gate.py").read_bytes(), (mir_r / "scripts" / "__pycache__").exists()) == (b"PROD = 1\n", b"STAGED = 2\n", False)

    e_rep = types.SimpleNamespace(is_symlink=lambda: False, stat=lambda **_k: types.SimpleNamespace(st_file_attributes=0x400))
    e_err = types.SimpleNamespace(is_symlink=lambda: False, stat=lambda **_k: _raise_exc(OSError, "stat"))
    probe_calls: List[Tuple[Path, str]] = []
    nh_repo = tmp_path / "nh_repo"
    (nh_repo / "scripts").mkdir(parents=True)
    (nh_repo / "scripts" / "nk_hook_gate.py").write_text("X = 1\n", encoding="utf-8")
    (nh_repo / "scripts" / "rsi_loop.py").write_text("X = 1\n", encoding="utf-8")
    tp_hk = [(orig_f, "scripts/nk_hook_gate.py", nh_repo / "scripts" / "nk_hook_gate.py", b"X = 2\n", "0" * 64)]
    w2_sg.run_hook_preswap_canary(nh_repo, tp_hk, probe_fn=lambda mir, prb, _ek: probe_calls.append((mir, prb)))
    w2_sg.run_golden_core_preswap_canary(nh_repo, tp_hk, is_tier_c=True, probe_fn=lambda mir, prb, _ek, **_kw: probe_calls.append((mir, prb)))
    w2_sg.run_post_swap_live_canary(nh_repo, is_tier_c=True, probe_fn=lambda rt, prb, _ek, **_kw: probe_calls.append((rt, prb)))
    assert w2_sg._is_scandir_reparse(e_rep, orig_f) is True and w2_sg._is_scandir_reparse(e_err, orig_f) is False
    assert w2_sg._format_probe_err(types.SimpleNamespace(stderr="b" * 301, stdout="")) == f"{'b' * 90} ... {'b' * 210}"
    assert len(probe_calls) == 4 and "scripts/rsi_loop.py" in w2_sg._compute_required_verifiers(nh_repo)
    assert "Output Canary" in _cap_exc(w2_sg._assert_canary_proc_ok, types.SimpleNamespace(returncode=0, stdout='{"ok": false}', stderr=""))
    with pytest.raises(TwoPhaseCommitError, match="Canary"):
        w2_sg.run_hook_preswap_canary(nh_repo, tp_hk, probe_fn=lambda *_a: _raise_exc(OSError, "probe_err"))


def test_g1_canary_hook_token_and_cmd_guards() -> None:
    """[C-080][C-081] Copre tokenizzazione step hook, pretooluse/ro commands e touches_hook_surface."""
    for tok_args, exp_v in (
        (["--shadow"], False), (["a|b"], False), (["--event=pretooluse"], True), (["--event", "wrong"], False),
    ):
        assert w2_sg._tok_is_valid_hook_step(0, tok_args, "pretooluse", True) is exp_v
    assert w2_sg._has_py_nk_hook_target(["bash", "nk_hook_gate.py"]) is False
    assert w2_sg._has_py_nk_hook_target(["python", "-c", "x"]) is False
    assert w2_sg._has_py_nk_hook_target(["python", "--", "scripts/nk_hook_gate.py"]) is True
    for cmd_s in ("", "python 'unclosed", "python -c x"):
        assert w2_sg._is_valid_pretooluse_cmd(cmd_s) is False
    assert w2_sg._has_valid_item_cmd({"command": "python scripts/nk_hook_gate.py"}) is True
    assert w2_sg._item_has_valid_pretooluse("bad") is False and w2_sg._item_has_valid_pretooluse({"matcher": ""}) is False
    assert w2_sg._item_has_valid_ro_pretooluse({"matcher": ""}) is False
    assert w2_sg._item_has_valid_ro_pretooluse({"matcher": "*", "command": "python scripts/nk_hook_gate.py"}) is True
    assert w2_sg._has_pretooluse_hook_gate([]) is False
    assert bool(_cap_exc(w2_sg._safe_rel_under_mir, Path("."), "../escape")) is True
    assert w2_hcv._normalize_canary_rel("./scripts\\a.py") == "scripts/a.py"
    assert w2_sg._touches_hook_surface((("", "scripts/nk_hook_gate.py", Path("x"), b"", "0"),), ()) is True
    assert w2_sg._touches_hook_surface((("", "docs/a.md", Path("x"), b"", "0"),), ()) is False


def test_g1_canary_preswap_prisma_and_mirror_errors() -> None:
    """[C-080][C-081] Copre preinvocation cmd, hooks.json error, prisma syntax e mirror/canary errors."""
    def _raise_os(*_a: Any, **_k: Any) -> None:
        raise OSError("os_err")

    def _raise_tc(*_a: Any, **_k: Any) -> None:
        raise TwoPhaseCommitError("tc_err")

    def _raise_val(*_a: Any, **_k: Any) -> None:
        raise ValueError("val_err")

    for pre_c in ("", "python 'unclosed", "nk_hook_gate.py --ro-only"):
        assert w2_hcv._is_valid_preinvocation_cmd(pre_c) is False
    assert bool(_cap_exc(w2_hcv._extract_ext_staged_entry, ("bad",))) is True
    assert w2_hcv._extract_ext_staged_entry(("", "docs/a.md", Path("x"), b"hi", "0"))[0] == "docs/a.md"
    assert bool(_cap_exc(w2_hcv._assert_hooks_json_preserves_pretooluse, ((Path("x"), ".agents/plugins/nk-gate/hooks.json", Path("y"), b"{bad", "0"),))) is True
    assert bool(_cap_exc(w2_hcv._assert_hooks_json_preserves_pretooluse, ((Path("x"), ".agents/plugins/nk-gate/hooks.json", Path("y"), b'{"nk-gate":{"enabled":false}}', "0"),))) is True
    assert bool(_cap_exc(w2_hcv._validate_ext_prisma_syntax, "s.prisma", 'model U {\n  // c\n  a String @default("\\"x\\"")\n}\n}')) is True
    assert w2_hcv._validate_ext_prisma_syntax("ok.prisma", 'model U {\n  // c\n  a String @default("\\"x\\"")\n}\n') is None
    assert w2_sg.run_post_swap_live_canary(Path("."), is_tier_c=False) is None
    assert bool(_cap_exc(w2_sg.run_post_swap_live_canary, Path("C:/Antigravity/NK Proget/Online/App"), is_tier_c=True)) is True
    assert bool(_cap_exc(w2_sg._run_live_canary_checked, Path("."), [], "Pref", probe_fn=_raise_os)) is True
    assert isinstance(w2_sg._run_mirror_step2(Path("."), [], [], (), probe_fn=_raise_tc), TwoPhaseCommitError) is True
    assert isinstance(w2_sg._run_mirror_step2(Path("."), [], [], (), probe_fn=_raise_val), TwoPhaseCommitError) is True
    assert w2_sg.run_golden_core_preswap_canary(Path("."), [], ()) is None and w2_sg._purge_dir_bytecode(Path("no_such_bc_dir")) is None


def test_g1_hooks_canary_validator_external_syntax_wiring(tmp_path: Path) -> None:
    """[C-080][C-081] E2E wiring per hooks_canary_validator: hooks.json anti-tamper, syntax EXT TIER_C e smoke gates."""
    ro_item = {"matcher": "read_file|grep_search", "hooks": [{"command": "python -I -S -B -u scripts/nk_hook_gate.py write-gate --event PreToolUse --ro-only"}]}
    wr_item = {"matcher": "write_file|edit_file|run_command", "hooks": [{"command": "python -I -S -B -u scripts/nk_hook_gate.py write-gate --event PreToolUse"}]}
    preinv = [{"command": "python scripts/nk_hook_gate.py pre-invocation --event PreInvocation"}]
    valid_h = json.dumps({"nk-gate": {"enabled": True, "PreToolUse": [ro_item, wr_item], "PreInvocation": preinv}}).encode("utf-8")
    w2_hcv._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", valid_h, "0" * 64),))
    no_edit_h = json.dumps({"nk-gate": {"enabled": True, "PreToolUse": [ro_item, {**wr_item, "matcher": "write_file|run_command"}], "PreInvocation": preinv}}).encode("utf-8")
    with pytest.raises(TwoPhaseCommitError, match="PRETOOLUSE"):
        w2_hcv._assert_hooks_json_preserves_pretooluse(((tmp_path / "h.json", ".agents/plugins/nk-gate/hooks.json", tmp_path / "h2.json", no_edit_h, "0" * 64),))
    with pytest.raises(TwoPhaseCommitError, match="PRETOOLUSE_REMOVED"):
        w2_hcv._assert_hooks_json_preserves_pretooluse((), ((".agents/plugins/nk-gate/hooks.json", tmp_path / "x"),))
    with pytest.raises(TwoPhaseCommitError, match="ro-only"):
        w2_hcv._assert_item_no_ro_write_abuse({"matcher": "write_file", "command": "python nk_hook_gate.py --ro-only"}, "write_file")
    with pytest.raises(TwoPhaseCommitError, match="PREINVOCATION_INVALID"):
        w2_hcv._assert_preinvocation_valid([{"command": "python scripts/nk_acs_fastguard.py"}])

    for rel_s, raw in (
        ("a.json", b'{"ok": 1}'), ("pyproject.toml", b'[project]\nname = "app"\n'),
        ("m.py", b"X = 1\n"), ("alembic.ini", b"[alembic]\nscript_location = migrations\n"),
        (".env", b"APP_ENV=prod\n"), ("ci.yml", b"name: ci\n"),
    ):
        w2_hcv._validate_ext_staged_syntax(rel_s, raw)
    w2_hcv._validate_ext_staged_syntax("Dockerfile", b"FROM python:3.12-slim\n")
    w2_hcv._validate_ext_staged_syntax("schema.prisma", b'datasource db { provider = "postgresql" }\n')

    ext_app = tmp_path / "NK Proget" / "Locale" / "ExtCanary"
    (ext_app / "src").mkdir(parents=True)
    w2_hcv._run_ext_pytest_collect_smoke(ext_app, lambda _p: "")
    w2_hcv._run_ext_tsc_smoke(ext_app, lambda _p: "")
    for rel_b, raw_b in (("b.json", b"{bad"), ("b.toml", b"[bad"), ("b.py", b"def x(:\n"), (".env", b"BAD KEY=1\n"), ("a.yml", b":\n\t:\n"), ("Dockerfile", b"INVALID_INST\n")):
        assert bool(_cap_exc(w2_hcv._validate_ext_staged_syntax, rel_b, raw_b))
    assert bool(_cap_exc(w2_hcv._validate_ext_staged_syntax, "schema.prisma", b"bad {"))
    assert w2_hcv._validate_ext_staged_syntax("logo.png", b"\xff\xfe") is None
    w2_sg._run_external_post_swap_canary(ext_app)
    mir_err = w2_sg._run_mirror_step2(ext_app, [], [], (), probe_fn=lambda *_a, **_k: _raise_exc(OSError, "mir_boom"))
    assert mir_err is not None
    assert w2_sg._run_mirror_step2(ext_app, [], [], (), probe_fn=lambda *_a, **_k: None) is None
    with pytest.raises(TwoPhaseCommitError, match="UTF-8"):
        w2_sg.run_external_tier_c_preswap_canary(ext_app, [(ext_app, Path("bad.py"), ext_app / "bad.py", b"\xff\xfe", "0" * 64)])
    with pytest.raises(TwoPhaseCommitError, match="ONLINE_READONLY"):
        w2_sg.run_external_tier_c_preswap_canary(tmp_path / "NK Proget" / "Online" / "RO", ())


def test_g1_lock_mapping_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-016][C-080] Copre mapping 3-lock, skip re-hash governance_lock, cache hash e safe_rmtree."""
    from _internal.nk_common import nvme_base_cache as nkc_bc
    from _internal.win32_2pc_engine import journal as w2_j

    assert w2_lr._map_rel_to_lock_keys(WORKSPACE_ROOT, "tests/test_a.py") == {"oracle_lock.json": "test_a.py"}
    assert w2_lr._map_rel_to_lock_keys(WORKSPACE_ROOT, "scripts/a.py") == {"governance_lock.json": "a.py"}
    assert w2_lr._map_rel_to_lock_keys(WORKSPACE_ROOT, "nk_genome/modules/m.md") == {}
    assert w2_lr._map_rel_to_lock_keys(WORKSPACE_ROOT, "nk_genome/PATCH_NOTES.md") == {}
    assert w2_lr._map_rel_to_lock_keys(WORKSPACE_ROOT, "nk_genome/shards/DOM-00.json") == {}
    assert w2_lr._map_rel_to_lock_keys(WORKSPACE_ROOT, "nk_tracking/oracle_lock_holdout.json") == {}
    assert w2_lr._map_rel_to_lock_keys(WORKSPACE_ROOT, "scripts/__pycache__/a.pyc") == {}
    assert w2_lr._map_rel_to_lock_keys(WORKSPACE_ROOT, "../escape.py") == {}

    (tmp_path / "nk_tracking").mkdir()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "nk_tracking" / "governance_lock.json").write_text("{}", encoding="utf-8")
    (tmp_path / "nk_tracking" / "oracle_lock.json").write_text("{}", encoding="utf-8")
    seen_cmap: Dict[str, Any] = {}
    def _spy_vol(lf: Any, _td: Any, current_map: Any = None, **_kw: Any) -> Dict[str, Any]:
        seen_cmap[Path(lf).name] = current_map
        return {"passed": True}
    monkeypatch.setattr(w2_lr, "verify_oracle_lock_manifest", _spy_vol)
    cmap_res = w2_lr.verify_impacted_locks_pre_swap(tmp_path, ["scripts/mod.py", "tests/test_u.py"])
    fn1, fn2 = w2_lr._get_hash_target_files(), w2_lr._get_hash_target_files()
    assert (cmap_res == {"oracle_lock.json": True, "governance_lock.json": True}, seen_cmap.get("governance_lock.json") is None, isinstance(seen_cmap.get("oracle_lock.json"), dict), fn1 is fn2, w2_j.safe_rmtree is nkc_bc.safe_rmtree) == (True, True, True, True, True)


def test_g1_lock_refreeze_and_rollback_snapshots(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[C-016][C-080][C-081] Copre refreeze 3-lock, mutexes, TIER_REDLINE auth e durable rollback snapshots."""
    repo = tmp_path / "lr_repo"
    for rel in ("tests", "scripts", "nk_genome/configs/tensor_rsi", "nk_genome/shards", "nk_tracking"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "tests" / "test_u.py").write_text("def test_u():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "scripts" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "nk_genome" / "configs" / "tensor_rsi" / "c.json").write_text("{}", encoding="utf-8")
    nkc_ol.ensure_governance_lock_hmac_key(isolated_ex06_root / "governance_hmac.key", repo_root=repo)
    write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", {"test_u.py": compute_lf_sha256(repo / "tests" / "test_u.py")})
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", {"mod.py": compute_lf_sha256(repo / "scripts" / "mod.py")}, sign_hmac=True)
    pre_keys = sorted(w2_lr.verify_impacted_locks_pre_swap(repo, ["tests/test_u.py", "scripts/mod.py", "nk_genome/configs/tensor_rsi/c.json"]).keys())
    (repo / "scripts" / "mod.py").write_text("X = 2\n", encoding="utf-8")
    updated = w2_lr.refreeze_impacted_locks_atomic(repo, ["scripts/mod.py"], [], pre_lock_valid=True, has_valid_gov_token=True)
    assert (
        "governance_lock.json" in pre_keys,
        updated == ["governance_lock.json"],
        w2_lr.verify_impacted_locks_pre_swap(repo, ["scripts/mod.py"]) == {"governance_lock.json": True},
        w2_lr._map_oracle_lock_key(repo, "nk_genome/configs/saturation_thresholds.json"),
    ) == (True, True, True, None)

    with w2_lr.acquire_impacted_oracle_mutexes(repo, ["docs/note.md"]) as empty_m, w2_lr.acquire_impacted_oracle_mutexes(repo, ["tests/test_u.py"]) as hit_m:
        assert (empty_m, hit_m) == ([], ["oracle_lock.json"])

    key_p = gov_auth.ensure_governance_hmac_key(tmp_path / "rbs_gov.key")
    pre_dir = tmp_path / "pre_dir"
    pre_dir.mkdir(parents=True)
    raw_b = b"ORIG = 1\n"
    (pre_dir / "f1.bin").write_bytes(raw_b)
    entry_ex = {"existed_before": True, "preimage_file": str(pre_dir / "f1.bin"), "preimage_sha256": w2_const.compute_sha256(raw_b), "preimage_crc32": w2_const.compute_crc32(raw_b), "target_path": str(repo / "scripts" / "mod.py")}
    for idx in range(3):
        w2_lr.save_durable_rollback_snapshot(repo, f"b_{idx}", {"entries": [entry_ex], "timestamp_utc": float(idx + 1)}, pre_dir, retention=2, key_path=key_p)
    listed = w2_lr.list_rollback_snapshots(repo)
    rb_res = w2_lr.restore_durable_rollback_snapshot(repo, "b_2", key_path=key_p)
    man_p = Path(listed[0]["path"]) / "manifest.json"
    man_p.write_text(json.dumps({**json.loads(man_p.read_text(encoding="utf-8")), "snapshot_hmac": "0" * 64}), encoding="utf-8")
    hmac_rb_err = _cap_exc(w2_lr.restore_durable_rollback_snapshot, repo, "b_2", key_path=key_p)
    man_p.write_text("{bad", encoding="utf-8")
    assert (
        len(listed), listed[0]["batch_id"], rb_res["restored"],
        "HMAC" in hmac_rb_err,
        "corrotto" in _cap_exc(w2_lr._verify_snapshot_preimage_entry, {**entry_ex, "preimage_sha256": "0" * 64}, pre_dir),
        "CRC32" in _cap_exc(w2_lr._verify_snapshot_preimage_entry, {**entry_ex, "preimage_crc32": 999}, pre_dir),
    ) == (2, "b_2", True, True, True, True)
    assert "corrotto" in _cap_exc(w2_lr._load_verified_snapshot_manifest, Path(listed[0]["path"]), "b_2", w2_lr._resolve_repo_snapshot_root(repo)[1], key_p, repo_root=repo)


def test_g1_lr_prom_and_dr_fast_invariants() -> None:
    """[C-016][C-020] Copre lock_refreeze missing paths e delta_regate fast invariants."""
    for pm, p_ok, s_ok, st_c in (
        ({"passed": 5, "failed": 1, "skipped": 0, "xfailed": 0, "deselected": 0}, True, True, 0),
        ({"passed": 5, "failed": 0, "skipped": 1, "xfailed": 0, "deselected": 0}, True, True, 0),
        ({"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 1}, True, True, 0),
        ({"passed": 0, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, True, True, 0),
        ({"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, False, True, 0),
        ({"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, True, False, 0),
    ):
        assert w2_dr._eval_fast_mode_invariants(pm, p_ok, s_ok, st_c)[0] is False
    assert w2_dr._eval_fast_mode_invariants({"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, True, True, 1)[0] is False
    assert (w2_lr._normalize_rel("./scripts/a.py"), w2_lr._map_oracle_lock_key(Path("."), "nk_genome/other/x.md")) == ("scripts/a.py", None)
    assert (bool(_cap_exc(w2_lr._lock_target_dir, Path("."), "bad.json")), bool(_cap_exc(w2_lr._validate_batch_id, "../bad"))) == (True, True)
    assert (w2_lr._snapshot_sort_key(Path("no_such_snap_dir"))[0], w2_lr._verify_snapshot_preimage_entry({"existed_before": False}, Path("."))) == (0.0, None)
    assert (w2_prom._prom_attr("nonexistent_attr_xyz", 42), w2_dr._has_filter_flags(["-m", "fast"]), w2_dr._build_regate_metrics_dict({"total": 0, "passed": 0, "failed": 0, "skipped": 0, "duration_s": 0.1}, False, 0)["unit_tests_pass_pct"]) == (42, True, 0.0)
    assert (w2_dr._heads_seqlock_consistent({"seqlock_writing": True}, {"seqlock_writing": False}), w2_dr._heads_seqlock_consistent({"seq": 1, "head_hash": "a"}, {"seq": 2, "head_hash": "a"})) == (False, False)


def test_g1_cto_sub_and_ext_tier_edges() -> None:
    """[C-016][C-073] Copre edge cases CTO reap, sublane tier-B e ext_tier_rules."""
    assert (w2_cto._reap_dead_items(["bad", {"lane_id": "dead", "pid": 99999999}])[1], bool(_cap_exc(getattr, w2_cto, "missing_cto_attr"))) == (True, True)
    assert bool(_cap_exc(w2_sub._assert_not_tier_b_forbidden_mutation, "nk_tracking/quality_baseline.json", Path("x"), is_delete=True))
    assert (bool(_cap_exc(w2_sub._assert_not_tier_b_forbidden_mutation, "checkpoint_1.json", Path("x"), is_delete=False)), w2_sub._walk_sublane_writes("empty", Path("no_such_sub"))) == (False, {})
    assert (w2_etr._classify_ext_app_path("src/auth/jwt.py"), w2_etr._classify_ext_app_path("docs/guide.md")) == ("TIER_C", "TIER_A")
    assert (w2_etr._is_tsconfig_tier_a_safe(Path("."), None, "tsconfig.json"), w2_etr._is_safe_tsconfig_extends(["./base.json"])) == (False, True)


def test_g1_tc_dynamic_imports_and_clean_rel() -> None:
    """[C-073] Copre dynamic import AST extractors, clean rel e tier summary."""
    assert w2_tc._compute_tier_summary([], [], [], has_closure_syn_err=True)[0] == "TIER_C"
    assert w2_tc._dotted_to_rel_candidates(Path("."), None, "...") == []
    assert w2_tc._extract_dynamic_import(ast.parse("importlib.import_module('.sub', 'pkg.mod')").body[0].value, "pkg/a.py") == "pkg.mod.sub"
    assert w2_tc._extract_dynamic_import(ast.parse("importlib.util.spec_from_file_location('pkg.x', 'a.py')").body[0].value, "a.py") == "pkg.x"
    assert w2_tc._extract_dynamic_file_paths(ast.parse("runpy.run_path('scripts/b.py')").body[0].value) == ["scripts/b.py"]
    assert w2_tc._extract_dynamic_import(ast.parse("runpy.run_module(mod_name='pkg.m')").body[0].value, "a.py") == "pkg.m"
    assert w2_tc._extract_dynamic_file_paths(ast.parse("importlib.util.spec_from_file_location('m', 'scripts/c.py')").body[0].value) == ["scripts/c.py"]
    assert w2_tc._resolve_dynamic_relative_target("....sub", ast.parse("importlib.import_module('....sub', 'pkg.mod')").body[0].value, "a.py") is None
    assert w2_tc._extract_dynamic_import(ast.parse("__import__('pkg.mod')").body[0].value, "a.py") == "pkg.mod"
    assert (w2_tc._normalize_clean_rel("./scripts\\a.py"), w2_tc._normalize_clean_rel("/abs")) == (("scripts/a.py", True), ("/abs", False))


def test_g1_lr_cto_dr_sg_missing_path_edges(tmp_path: Path) -> None:
    """[C-016][C-073] Copre ratchet, lock sibling/preimage, CTO fail outcome, staging JSON e cache AST."""
    assert bool(_cap_exc(w2_lr._assert_no_forbidden_sibling_keys, Path("no_such_sibling_repo"), "oracle_lock.json", {"../sib/a.py": "0" * 64}))
    assert (bool(_cap_exc(w2_gr._verify_quality_baseline_ratchet, {"metrics": {"unit_tests_pass_pct": 90.0}}, None)), bool(_cap_exc(w2_gr._verify_quality_baseline_ratchet, {"metrics": {}}, None))) == (True, True)
    assert (bool(_cap_exc(w2_lr._verify_snapshot_preimage_entry, {"existed_before": True, "preimage_rel": "missing.bin"}, Path("."))), w2_lr.list_rollback_snapshots(Path("no_such_lr_root"))) == (True, [])
    assert (w2_cto._fail_outcome("ERR", "l1", "msg").passed, w2_dr._collect_staged_changed_paths(Path("no_such_dr_stg"))) == (False, [])
    assert w2_sg.validate_staging_json_files(Path("."), [Path("a.txt"), Path("no_such.json")])[0] is False
    f_hit = tmp_path / "hit_tc.py"
    f_hit.write_text("import json\n", encoding="utf-8")
    saved_file_cache = dict(w2_tc._FILE_AST_CACHE)
    saved_content_cache = dict(w2_tc._CONTENT_AST_CACHE)
    try:
        w2_tc._FILE_AST_CACHE.clear()
        w2_tc._CONTENT_AST_CACHE.clear()
        r_first = w2_tc._parse_cached_file_refs(f_hit, "scripts/hit_tc.py")
        r_fhit = w2_tc._parse_cached_file_refs(f_hit, "scripts/hit_tc.py")
        c_len1 = len(w2_tc._FILE_AST_CACHE)
        sha_h = hashlib.sha256(f_hit.read_bytes()).hexdigest()
        w2_tc._CONTENT_AST_CACHE[("scripts/b_tc.py", sha_h)] = (("json",), (), False)
        w2_tc._FILE_AST_CACHE.clear()
        w2_tc._FILE_AST_CACHE.update(dict.fromkeys(range(511)))
        w2_tc._parse_cached_file_refs(f_hit, "scripts/b_tc.py")
        b511 = len(w2_tc._FILE_AST_CACHE)
        w2_tc._FILE_AST_CACHE.clear()
        w2_tc._FILE_AST_CACHE.update(dict.fromkeys(range(512)))
        w2_tc._parse_cached_file_refs(f_hit, "scripts/b_tc.py")
        b512 = len(w2_tc._FILE_AST_CACHE)
    finally:
        w2_tc._FILE_AST_CACHE.clear()
        w2_tc._FILE_AST_CACHE.update(saved_file_cache)
        w2_tc._CONTENT_AST_CACHE.clear()
        w2_tc._CONTENT_AST_CACHE.update(saved_content_cache)
    assert r_fhit is r_first and r_first[0] == ("json",)
    assert (c_len1, b511, b512) == (1, 512, 512)


def test_g1_lr_sub_cto_merge_and_deletion_gov() -> None:
    """[C-015][C-016][C-080] Copre batch ratchet/refreeze missing, drift signature, sublane merge/deletion e ADR args."""
    assert bool(_cap_exc(w2_gr._enforce_batch_baseline_ratchet, Path("no_gr_r"), Path("no_gr_s"), [], True, False, None, []))
    assert w2_gr._enforce_batch_baseline_ratchet(Path("no_gr"), Path("no_gr_s"), [], False, False, None, []) is None
    assert bool(_cap_exc(w2_lr._build_single_refrozen_lock_entry, Path("no_lr"), "oracle_lock.json", Path("no_lr/nk_tracking/oracle_lock.json"), [], []))
    assert bool(_cap_exc(w2_lr._apply_single_lock_refreeze, Path("no_lr"), "oracle_lock.json", Path("no_lr/nk_tracking/oracle_lock.json"), [], []))
    assert bool(_cap_exc(w2_sub._materialize_parent_verified, Path("no_r"), Path("no_p"), "p", Path("no_t"), {"a.py": ("s1", Path("no_s"))}, [], {"a.py": "0" * 64}))
    assert w2_dr._build_regate_metrics_dict({"total": 4, "passed": 4, "failed": 0, "skipped": 0, "duration_s": 0.5}, True, 4)["unit_tests_pass_pct"] == 100.0
    assert w2_dr._detect_signature_drift(Path("no_such_repo_dr"), {"scripts/a.py"}, {"scripts/a.py": "scripts/a.py"}, {"scripts/a.py": {"f": {"params": []}}})[0] == ["scripts/a.py::f"]
    assert bool(_cap_exc(w2_sub._enforce_deletion_governance, "nk_tracking/oracle_lock.json", "nk_tracking/oracle_lock.json", "nk_tracking/oracle_lock.json", Path("x"), False, None, None, None, None, Path("."), None))
    assert w2_sub._enforce_deletion_governance("docs/a.md", "docs/a.md", "docs/a.md", Path("x"), False, None, None, None, None, Path("."), None) is None
    assert bool(_cap_exc(w2_sub._resolve_merge_base_seq, Path("."), "par", [], True)) and w2_sub._resolve_merge_base_seq(Path("."), "par", [], 5) == 5
    assert bool(_cap_exc(w2_cto._resolve_effective_base_seq, Path("."), "l1", True, key_path=None)) and w2_cto._lookup_lane_base_seq_checked(Path("no_such_cto"), "l1") == (None, None)
    assert bool(_cap_exc(adr_mod._parse_cli_invariants, ['["not_dict"]'])) and bool(_cap_exc(adr_mod._validate_adr_lane_id, "bad lane!"))


def test_g1_adr_parse_and_w2_cli_broker_guards() -> None:
    """[C-016][C-073][C-080] Copre DECISIONS.md parse errors, broker stdin/sandbox guards e CLI error exits."""
    w2_cli = _get_w2_cli()
    for argv in (
        ["--consolidate-sublanes", "--parent-lane", "bad!", "--repo-root", "."],
        ["--promote-staging", "--repo-root", "C:/Antigravity/NK Proget/Online/NoApp"],
        ["--quarantine-staging", "--lane-id", "bad!", "--repo-root", "."],
        ["--commit-train", "--lane-id", "l1", "--base-sigs", "no_such_sigs.json", "--repo-root", "."],
    ):
        assert w2_cli.main(argv) == 1
    for bad_md in (
        "## ADR-0001: T\n- Status: ACCEPTED\n- Date: 2026-01-01\n- Supersedes: \n- Invariants: {bad\n- PrevEventSHA256: " + "0" * 64 + "\n- EventSHA256: " + "0" * 64,
        "## ADR-0001: T\n- Status: ACCEPTED\n- Date: 2026-01-01\n- Supersedes: \n- Invariants: [1]\n- PrevEventSHA256: " + "0" * 64 + "\n- EventSHA256: " + "0" * 64,
        "## ADR-0001: T\n- Status: ACCEPTED\n",
    ):
        assert bool(_cap_exc(adr_mod.parse_decisions_md, bad_md)) is True
    assert w2_cli._resolve_broker_tier({"tier": "TIER_C"}) == "TIER_C"
    assert w2_cli._has_valid_broker_sandbox_report(Path("r.json")) is True
    assert w2_cli._has_valid_broker_sandbox_report({}) is False
    assert w2_cli._has_valid_broker_sandbox_report({"ok": 1}) is True
    assert bool(_cap_exc(w2_cli._validate_broker_stdin_fields, "v1:raw", "c1", {"ok": 1})) is True
    assert bool(_cap_exc(w2_cli._validate_broker_stdin_fields, "v2-bound:raw", "c1", None)) is True
    assert w2_cli._validate_broker_expected_head_seq(None) is None
    assert bool(_cap_exc(w2_cli._validate_broker_expected_head_seq, True)) is True
    w2_const._sync_ipc_facade_attrs()


def test_g1_promoter_coswap_seqlock_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[C-013][C-073][C-080][C-081] Copre promoter co-swap, seqlock, Online RO, CLI fields, quarantine e Tier-B/A."""
    _ = isolated_nk_env
    repo = tmp_path / "repo_coswap"
    (repo / "tests").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    entry = ("oracle_lock.json", "nk_tracking/oracle_lock.json", repo / "nk_tracking" / "oracle_lock.json", b"{}", "0" * 64)
    rb_calls: List[str] = []
    w2_prom._apply_lock_co_swaps(_Stub2PCEngine("commit_stub"), repo, [entry], lambda: rb_calls.append("ok"))

    stg_f, prod_f, del_f = repo / ".staging" / "docs" / "a.txt", repo / "docs" / "a.txt", repo / "old" / "gone.txt"
    stg_f.parent.mkdir(parents=True, exist_ok=True)
    stg_f.write_bytes(b"hello")
    del_f.parent.mkdir(parents=True, exist_ok=True)
    del_f.write_bytes(b"bye")
    committed, deleted = w2_prom._apply_fs_writes_and_deletes(_Stub2PCEngine("commit_stub"), repo, repo, [(stg_f, Path("docs/a.txt"), prod_f, b"hello", "a" * 64)], [("old/gone.txt", del_f)], lambda: rb_calls.append("fs"))
    ct_k = nkc_cts.ensure_commit_train_hmac_key(Path(os.environ["NK_COMMIT_TRAIN_HMAC_KEY_PATH"]))
    w2_prom._apply_fs_writes_under_seqlock(_Stub2PCEngine("commit_stub"), repo, repo, [], [], lambda: None, use_seqlock=False, key_path=ct_k)
    w2_prom._apply_fs_writes_under_seqlock(_Stub2PCEngine("commit_stub"), repo, repo, [], [], lambda: None, use_seqlock=True, key_path=ct_k)
    wr_on = nkc_cts.read_commit_train_head(repo, verify_hmac=True, key_path=ct_k)["seqlock_writing"]
    w2_prom._safe_reset_seqlock(repo, ct_k, use_clear=True)
    wr_off = nkc_cts.read_commit_train_head(repo, verify_hmac=True, key_path=ct_k)["seqlock_writing"]
    w2_cli = _get_w2_cli()
    fields = w2_cli._extract_broker_json_fields('{"token": " t1 ", "conv_id": " c1 ", "sandbox_report": {"ok": 1}, "tier": "TIER_A"}', "def_r", "def_sb")
    monkeypatch.setattr(sys, "stdin", io.StringIO("v2-bound:raw"))
    tier_a_ok = w2_prom._is_broker_tier_a_only_batch(repo, repo / ".staging", [stg_f], repo / ".staging" / ".deleted_files.json")
    q_cnt_ok = w2_prom.quarantine_staging(repo)["quarantined_count"] >= 1
    online_repo = tmp_path / "NK Proget" / "Online" / "DemoApp"
    (online_repo / ".staging").mkdir(parents=True)
    py_stg = repo / ".staging" / "scripts" / "x.py"
    py_stg.parent.mkdir(parents=True, exist_ok=True)
    py_stg.write_text("X = 1\n", encoding="utf-8")
    bad_del = repo / ".staging" / ".deleted_files.json"
    bad_del.write_text("{bad", encoding="utf-8")
    assert (len(committed), deleted, prod_f.read_bytes(), del_f.exists()) == (1, ["old/gone.txt"], b"hello", False)
    assert (wr_on, wr_off) == (True, False) and fields[:4] == ("t1", "c1", "def_r", {"ok": 1}) and fields[4:] == (False, None, "TIER_A")
    assert "conv_id" in _cap_exc(w2_cli._parse_broker_stdin_payload, argparse.Namespace(governance_token=None))
    assert tier_a_ok is True and q_cnt_ok is True
    assert "NK_PROGET_ONLINE_READONLY" in _cap_exc(w2_prom.promote_staging_to_production, repo_root=online_repo, milestone="RO")
    assert "Co-swap lock fallito" in _cap_exc(w2_prom._apply_lock_co_swaps, _Stub2PCEngine("abort_verdict"), repo, [entry], lambda: None)
    assert "v2-bound" in _cap_exc(w2_prom._verify_broker_tier_b_attestation_strict, repo, repo / ".staging", [], [], "reason ok", "v1:tok", "a" * 64, "c1")


def test_g1_promoter_tier_a_and_quarantine_guards(tmp_path: Path) -> None:
    """[C-013][C-080][C-081] Copre rollback fs_writes_and_deletes, Tier-A/sandbox check e quarantine."""
    repo = tmp_path / "repo_q_g"
    stg_f, prod_f = repo / ".staging" / "docs" / "a.txt", repo / "docs" / "a.txt"
    py_stg = repo / ".staging" / "scripts" / "x.py"
    stg_f.parent.mkdir(parents=True)
    py_stg.parent.mkdir(parents=True)
    stg_f.write_bytes(b"hi")
    py_stg.write_text("X = 1\n", encoding="utf-8")
    bad_del = repo / ".staging" / ".deleted_files.json"
    bad_del.write_text("{bad", encoding="utf-8")
    rb_calls: List[str] = []
    assert "Promotion aborted" in _cap_exc(w2_prom._apply_fs_writes_and_deletes, _Stub2PCEngine("abort_verdict"), repo, repo, [(stg_f, Path("docs/a.txt"), prod_f, b"hi", "a" * 64)], [], lambda: rb_calls.append("fs_ab"))
    assert "Promotion aborted" in _cap_exc(w2_prom._apply_fs_writes_and_deletes, _Stub2PCEngine("raise_os"), repo, repo, [(stg_f, Path("docs/a.txt"), prod_f, b"hi", "a" * 64)], [], lambda: rb_calls.append("fs_os"))
    assert w2_prom._is_broker_tier_a_only_batch(repo, repo / ".staging", [], bad_del) is False
    assert w2_prom._is_broker_tier_a_only_batch(repo, repo / ".staging", [py_stg], repo / ".staging" / "no_del.json") is False
    assert w2_prom._resolve_eff_sandbox_required(repo, repo / ".staging", [py_stg], repo / ".staging" / "no_del.json", None, True) is True
    assert w2_prom._move_staging_item_to_quarantine(repo / ".staging" / "scripts", repo / ".staging", tmp_path / "q_out", True, shutil) is None
    assert "fs_ab" in rb_calls and "fs_os" in rb_calls


def test_g1_tensor_session_guard_and_changelog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[C-012][C-013][C-016] Copre tensor_session_guard roll-forward, changelog, replay, anchor >4KB e git lock."""
    _ = isolated_nk_env
    repo = tmp_path / "repo_tsg"
    stg_lane = repo / ".staging" / "lanes" / "la"
    (stg_lane / "scripts").mkdir(parents=True)
    (repo / "nk_genome" / "changelog.d").mkdir(parents=True)
    (stg_lane / "scripts" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / "la.json"
    slot_p.parent.mkdir(parents=True, exist_ok=True)
    slot_p.write_text(json.dumps({"accepted": True, "session_id": "s_d6a"}), encoding="utf-8")
    w2_tsg._roll_forward_committed_batch({"batch_id": "b1", "lane_id": "la", "milestone": "M4", "metadata": {"post_consolidate": False, "cleanup_staging": True, "staging_dir": str(stg_lane), "staging_files_rel": ["scripts/mod.py"]}}, repo, None)
    pn = repo / "nk_genome" / "PATCH_NOTES.md"
    pn.write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    (repo / "nk_genome" / "changelog.d" / "f1.md").write_text("## `[4.0.3]` M3\n- ok", encoding="utf-8")
    w2_tsg.materialize_changelog_fragments(repo)
    assert (slot_p.exists(), (stg_lane / "scripts" / "mod.py").exists(), pn.read_text(encoding="utf-8").splitlines()[2]) == (False, False, "## `[4.0.3]` M3")

    bl = tmp_path / "bl.json"
    bl.write_text(json.dumps({"history": [{"reason": "M [batch:b1]"}]}), encoding="utf-8")
    long_line = json.dumps({"seq": 1, "pad": "z" * 5500})
    (repo / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"seq":0}\n' + long_line + "\n\n", encoding="utf-8")
    empty_sha, empty_tree = hashlib.sha256(b"").hexdigest(), hashlib.sha256(b"{}").hexdigest()
    exp_anc = hashlib.sha256(f"{empty_sha}|{empty_tree}|{empty_tree}|{empty_tree}|{long_line}".encode("utf-8")).hexdigest()
    assert (w2_tsg._is_idempotent_baseline_replay(bl, "b1"), w2_tsg._is_idempotent_baseline_replay(bl, "b2"), w2_tsg.compute_live_chain_anchor_sha256(repo) == exp_anc) == (True, False, True)

    (repo / ".git").mkdir()
    unlk_ok = w2_tsg._wait_git_index_unlocked(repo, max_wait_s=0.0)
    (repo / ".git" / "index.lock").write_text("lock", encoding="utf-8")
    assert (unlk_ok, w2_tsg._wait_git_index_unlocked(repo, max_wait_s=0.0)) == (True, False)
    monkeypatch.setattr(shutil, "which", lambda _n: None)
    assert w2_tsg.run_git_sync(repo, [], []) is False
    assert w2_tsg._finalize_promotion_records(repo, "M1", [{"relative_path": "scripts/a.py"}], [], ["scripts/a.py"], "reason ok", True) is False

    slot = w2_tsg.resolve_slot_path_for_2pc(repo)
    slot.parent.mkdir(parents=True, exist_ok=True)
    slot.write_text("{}", encoding="utf-8")
    del_par = repo / "deep_a" / "deep_b"
    del_par.mkdir(parents=True)
    w2_tsg._prune_deleted_parent_dirs([del_par], repo, repo.resolve())
    pn.write_text("milestone_anchor_id: MS-ANCHOR-9\n", encoding="utf-8")
    assert del_par.exists() is False
    assert w2_tsg._resolve_promotion_milestone(repo, None) == "MS-ANCHOR-9"
    assert w2_tsg._resolve_promotion_milestone(repo, "M_EXPLICIT") == "M_EXPLICIT"
    assert w2_tsg._finalize_promotion_records(repo, "M_F", [{"relative_path": "scripts/a.py"}], [], [], "reason ok", False) is False
    with pytest.raises(TwoPhaseCommitError, match="Quarantena staging bloccata"):
        w2_tsg.assert_no_active_tensor_session_for_quarantine(repo)


def test_g1_commit_train_orchestrator_rebase_and_signatures(
    tmp_path: Path, isolated_nk_env: Path,
) -> None:
    """[C-014][C-020] Copre commit_train queue/OCC rebase, delta_regate signatures/invariants e CAS."""
    _ = isolated_nk_env
    repo = tmp_path / "repo_ct_dr"
    (repo / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l1" / "scripts" / "a.py").write_text("def f(x: int) -> int:\n    return x\n", encoding="utf-8")
    assert (w2_cto.is_lane_turn(repo, "l1"), w2_cto.dequeue_lane(repo, "l1"), w2_cto.list_queue_items(repo)) == ((True, None), False, [])

    qp = tmp_path / "q_ct.json"
    ct_k = nkc_cts.ensure_commit_train_hmac_key(Path(os.environ["NK_COMMIT_TRAIN_HMAC_KEY_PATH"]))
    reg_fail = w2_cto.run_commit_train_promote(repo, lane_id="l1", base_seq=0, queue_path=qp, key_path=ct_k, run_gates_fn=lambda _m, _s: {"passed": False, "violations": ["bad"]}).status

    def _adv_gate(m_d: Path, seq: int) -> Dict[str, Any]:
        if seq == 0:
            nkc_cts.append_commit_train_entry(repo, batch_id="conc", lane_id="other", milestone="M", committed_files=["scripts/other.py"], deleted_files=[], staging_manifest_sha256="b" * 64, key_path=ct_k)
        return {"passed": bool(w2_dr._audit_scripts_tree(m_d).get("passed", False)), "validated_seq": seq, "violations": []}

    res_reb = w2_cto.run_commit_train_promote(repo, lane_id="l1", base_seq=0, max_rebases=1, queue_path=qp, key_path=ct_k, run_gates_fn=_adv_gate)
    assert (reg_fail, res_reb.status, res_reb.rebase_attempts) == ("REGATE_FAILED", "COMMITTED", 1)

    sigs = w2_dr.extract_public_signatures("async def pub(a: int, /, *args) -> int:\n    return a\ndef _priv():\n    pass\n")
    pm_ok = {"passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}
    assert ("pub" in sigs, "_priv" in sigs, w2_dr._eval_fast_mode_invariants(pm_ok, True, True, 0)[0], w2_dr._eval_fast_mode_invariants({**pm_ok, "xfailed": 1}, True, True, 0)[0]) == (True, False, True, False)

    (repo / "nk_tracking").mkdir(parents=True, exist_ok=True)
    bl_f = repo / "nk_tracking" / "quality_baseline.json"
    bl_f.write_text('{"metrics":{}}', encoding="utf-8")
    assert w2_cto._assert_pre_swap_cas_and_subdirs(repo, None, None, None, post_consolidate=True, bl_upd={"k": 1}, exp_bl_sha=qbm_rc.compute_baseline_file_sha256(bl_f)) is None


def test_g1_commit_train_barrier_cas_and_delta_regate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path,
) -> None:
    """[C-014][C-020] Copre barrier queue, default regate checks, CAS conflict e signature drift."""
    _ = isolated_nk_env
    repo = tmp_path / "repo_ct_dr2"
    (repo / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l1" / "scripts" / "a.py").write_text("def f(x: int) -> int:\n    return x\n", encoding="utf-8")
    qp = tmp_path / "q_ct2.json"
    import rsi_convergence_engine as rce_mod

    monkeypatch.setattr(w2_dr, "run_detached_pytest", lambda *_a, **_k: {"exit_code": 0, "passed": 5, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0, "total": 5, "duration_s": 0.1, "coverage": None})
    monkeypatch.setattr(rce_mod, "RSIConvergenceEngine", lambda **_k: types.SimpleNamespace(verify_ecosystem=lambda **_kw: {"passed": True, "violations": []}))
    assert w2_dr._default_regate_checks(repo, repo, repo / ".staging" / "lanes" / "l1", "l1", 0)["passed"] is True

    w2_cto.enqueue_lane(repo, "l_b", rebase_count=3, barrier_threshold=2, queue_path=qp)
    assert w2_cto.is_lane_turn(repo, "l_other", queue_path=qp) == (False, "l_b")
    monkeypatch.setenv("NK_PARALLEL_DIR", "")
    (repo / ".staging" / "lanes" / "l_ws" / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "l_ws" / "scripts" / "w.py").write_text("W = 1\n", encoding="utf-8")
    st_ws, _st_map = w2_dr.collect_staged_write_set(repo / ".staging" / "lanes" / "l_ws")
    dr_hits, _dr_diff = w2_dr._detect_signature_drift(repo, {"scripts/a.py"}, {"scripts/a.py": "scripts/a.py"}, {"scripts/a.py": {"gone_fn": {"params": []}}})
    assert "NK_PARALLEL_DIR" in _cap_exc(w2_cto.resolve_commit_train_queue_path, repo)
    assert "BASELINE_CAS_CONFLICT:" in _cap_exc(w2_cto._assert_pre_swap_cas_and_subdirs, repo, None, None, None, post_consolidate=True, bl_upd={"k": 1}, exp_bl_sha="0" * 64)
    assert ("scripts/w.py" in st_ws, len(dr_hits)) == (True, 1)
    assert w2_cto._wait_for_priority_barrier_turn(repo, "l_other", queue_path=qp, barrier_wait_sec=0.01)[0] is False
    assert "base_repo_seq" in _cap_exc(w2_cto._lookup_lane_seq_fail_closed, repo, "unreg_lane")


def test_g1_sublane_consolidator_merge_conflict_and_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-015] Copre sublane_consolidator discover, disjoint merge, conflict, gate fail, pre-promote e reparse."""
    repo = tmp_path / "repo_sub"
    (repo / ".staging" / "lanes" / "par_a" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "par-b" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "par_a" / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "par-b" / "scripts" / "b.py").write_text("B = 2\n", encoding="utf-8")
    found = w2_sub.discover_sublanes(repo, "par")
    merged, dels, conf1 = w2_sub._detect_and_collect_disjoint_merge(repo, found)
    assert ([s[0] for s in found], len(merged), conf1) == (["par-b", "par_a"], 2, [])

    (repo / ".staging" / "lanes" / "par_a" / "scripts" / "b.py").write_text("X = 1\n", encoding="utf-8")
    assert len(w2_sub._detect_and_collect_disjoint_merge(repo, found)[2]) == 1
    (repo / ".staging" / "lanes" / "par_a" / "scripts" / "b.py").unlink()
    m_res = w2_sub.consolidate_sublanes_and_promote(repo, "par", merge_only=True, cleanup_sublanes=False, release_sublanes=False)
    assert (m_res["status"], (repo / ".staging" / "lanes" / "par" / "scripts" / "a.py").is_file()) == ("MERGED_TO_PARENT_STAGING", True)

    repo_g = tmp_path / "repo_sub_gate"
    (repo_g / ".staging" / "lanes" / "par_g1" / "scripts").mkdir(parents=True)
    (repo_g / ".staging" / "lanes" / "par_g1" / "scripts" / "g.py").write_text("G = 1\n", encoding="utf-8")
    assert w2_sub.consolidate_sublanes_and_promote(repo_g, "par", run_combined_gate_fn=lambda _d, _l: {"passed": False})["status"] == "COMBINED_GATE_FAILED"
    assert w2_sub.consolidate_sublanes_and_promote(repo, "missing_p", merge_only=True)["status"] == "NO_SUBLANES_FOUND"

    monkeypatch.setattr(dast_ea, "run_staging_shadow_verification", lambda *_a, **_k: {"passed": True})
    assert w2_sub._evaluate_pre_promote_gate(repo, tmp_path / "tmp_m", "par", False, None, merge_only=False)["passed"] is True

    anc = tmp_path / "anc_rep"
    anc.mkdir()
    _create_dir_junction(anc / "mid", tmp_path / "out_sub_rep")
    try:
        with pytest.raises(OSError):
            w2_sub._assert_no_reparse_in_chain(anc, anc / "mid" / "sub", "ctx")
    finally:
        _remove_dir_junction(anc / "mid")
    with pytest.raises(ValueError, match="non e sub-lane"):
        w2_sub._resolve_explicit_sublanes(repo, "par", ["other_lane"])
    with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
        w2_sub._resolve_confined_repo_target("scripts/a.py", tmp_path / "NK Proget" / "Online" / "A", (tmp_path / "NK Proget" / "Online" / "A").resolve(), check_rel_chain=False, op_label="Write")
    pn_prod = repo / "nk_genome" / "PATCH_NOTES.md"
    pn_prod.parent.mkdir(parents=True, exist_ok=True)
    pn_prod.write_text("## `[1.0.0]` Keep\n", encoding="utf-8")
    del_m = repo / ".staging" / "lanes" / "par" / ".deleted_files.json"
    del_m.write_text(json.dumps(["docs/gone.txt"]), encoding="utf-8")
    assert w2_sub.collect_validated_deletions(del_m, repo, repo.resolve(), allow_governance_override=False)[0][0] == "docs/gone.txt"
    assert w2_sub._resolve_merge_base_seq(repo, "par", ["par_a"], -1) == -1
    assert w2_sub._best_effort_release_sid(repo, "par_a") is None


def test_g1_sublane_consolidator_tier_b_and_payload_gov(tmp_path: Path) -> None:
    """[C-015] Copre materializzazione tmp, snapshot parent, divieti Tier-B e governance payload sublane."""
    repo = tmp_path / "repo_sub_g"
    m_src = repo / ".staging" / "lanes" / "par_a" / "scripts" / "a.py"
    m_src.parent.mkdir(parents=True)
    m_src.write_text("A = 1\n", encoding="utf-8")
    par_stg = repo / ".staging" / "lanes" / "par"
    (par_stg / "docs").mkdir(parents=True)
    (par_stg / "docs" / "p.md").write_text("p", encoding="utf-8")
    pn_prod = repo / "nk_genome" / "PATCH_NOTES.md"
    pn_prod.parent.mkdir(parents=True)
    pn_prod.write_text("## `[1.0.0]` Keep\n", encoding="utf-8")
    assert bool(_cap_exc(w2_sub._assert_not_tier_b_forbidden_mutation, "nk_genome/patch_notes.md", pn_prod, is_delete=True)) is True
    assert bool(_cap_exc(w2_sub._assert_not_tier_b_forbidden_mutation, "nk_genome/patch_notes.md", pn_prod, is_delete=False, stg_bytes=b"empty")) is True
    assert len(w2_sub._materialize_tmp_with_hashes(repo, tmp_path / "tmp_sub_m", {"scripts/a.py": ("par_a", m_src)}, ["docs/gone.txt"])) == 1
    assert w2_sub._snapshot_parent_staging(par_stg, tmp_path / "snap_sub") is True
    assert bool(_cap_exc(w2_sub._enforce_staged_payload_governance, Path("nk_tracking/oracle_lock.json"), "nk_tracking/oracle_lock.json", "nk_tracking/oracle_lock.json", repo / "nk_tracking/oracle_lock.json", b"{}", False, None, None, repo_root=repo)) is True
    assert bool(_cap_exc(w2_sub._enforce_staged_payload_governance, Path("nk_genome/PATCH_NOTES.md"), "nk_genome/patch_notes.md", "nk_genome/patch_notes.md", pn_prod, b"# No headers\n", False, None, None, repo_root=repo)) is True


def test_g1_tier_classifier_and_ast_closures(tmp_path: Path) -> None:
    """[C-073] Copre classify_staging_tier, TIER_REDLINE, reverse AST closure, role detection e cache stats."""
    repo = tmp_path / "hub_tc"
    stg = repo / ".staging"
    (repo / "scripts").mkdir(parents=True)
    (stg / "scripts" / "pkg_lazy" / "sub").mkdir(parents=True)
    (stg / "scripts" / "pkg_lazy" / "__init__.py").write_text("", encoding="utf-8")
    (stg / "scripts" / "pkg_lazy" / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (stg / "scripts" / "pkg_lazy" / "sub" / "leaf.py").write_text("V = 1\n", encoding="utf-8")
    (stg / "scripts" / "hub_lazy.py").write_text('_LAZY_EXPORT_MAP = {"leaf": ("pkg_lazy.sub.leaf", "V")}\n', encoding="utf-8")
    (repo / "scripts" / "nk_hook_gate.py").write_text("import hub_lazy\n", encoding="utf-8")
    (repo / ".agents" / "skills").mkdir(parents=True, exist_ok=True)
    assert bool(_cap_exc(w2_lr.assert_refreeze_authorized, repo, ["scripts/nk_hook_gate.py"], has_valid_gov_token=False, attested_tier_b=True)) is True
    assert bool(_cap_exc(w2_lr.assert_refreeze_authorized, repo, ["tests/test_u.py"], has_valid_gov_token=False)) is True
    assert w2_lr.assert_refreeze_authorized(repo, ["scripts/nk_hook_gate.py"], has_valid_gov_token=False, attested_tier_c=True) is None
    cls_c = w2_tc.classify_staging_tier(repo, ["scripts/pkg_lazy/__init__.py", "scripts/pkg_lazy/sub/__init__.py", "scripts/pkg_lazy/sub/leaf.py", "nk_tracking/reports_and_briefs/AUDIT.md"], staging_dir=stg)
    cls_rl = w2_tc.classify_staging_tier(repo, ["nk_tracking/commit_train/head.json", ".git/config"])
    ext_app, onl_r = tmp_path / "NK Proget" / "Locale" / "DemoApp", tmp_path / "NK Proget" / "Online" / "Rel"
    (ext_app / "src_app").mkdir(parents=True)
    (ext_app / "tests").mkdir(parents=True)
    onl_r.mkdir(parents=True)
    assert cls_c["effective_tier"] == "TIER_C" and {"scripts/pkg_lazy/__init__.py", "scripts/pkg_lazy/sub/leaf.py"}.issubset(cls_c["reverse_closure_hits"])
    assert cls_c["tier_a_paths"] == ["nk_tracking/reports_and_briefs/AUDIT.md"] and cls_rl["effective_tier"] == "TIER_REDLINE" and cls_rl["broker_eligible"] is False
    assert w2_tc.classify_staging_tier(ext_app, ["src_app/main.py", "tests/test_main.py"])["effective_tier"] == "TIER_B"
    assert w2_tc.classify_repo_role(onl_r) == "ONLINE_READONLY"
    assert w2_tc.classify_staging_tier(repo, ["nk_genome/PATCH_NOTES.md", "nk_docs_and_setup/install.sh"])["effective_tier"] == "TIER_A"


def test_g1_tier_classifier_imports_stats_and_overlay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-073] Copre estrazione moduli AST, cache stats, syntax error in closure e overlay paths."""
    repo = tmp_path / "hub_tc2"
    stg = repo / ".staging"
    (repo / "scripts").mkdir(parents=True)
    (stg / "scripts" / "pkg_lazy" / "sub").mkdir(parents=True)
    (stg / "scripts" / "pkg_lazy" / "sub" / "leaf.py").write_text("V = 1\n", encoding="utf-8")
    (stg / "scripts" / "bad_syn.py").write_text("def x(:\n", encoding="utf-8")
    (repo / "scripts" / "nk_hook_gate.py").write_text("import bad_syn\n", encoding="utf-8")
    mods = w2_tc._extract_import_modules("scripts/pkg/sub/mod.py", ast.parse("import importlib\nfrom . import sib\nimportlib.import_module('pkg.dyn')\n"))
    cl1, syn1 = w2_tc.compute_verifier_ast_closure_with_status(repo, ["scripts/nk_hook_gate.py"], staging_dir=stg)
    cl2, _ = w2_tc.compute_verifier_ast_closure_with_status(repo, ["scripts/nk_hook_gate.py"], staging_dir=stg)
    f_st = tmp_path / "m_st.py"
    f_st.write_text("a = 1\n", encoding="utf-8")
    st0 = f_st.stat()
    snap0 = ((str(f_st), int(st0.st_mtime_ns), int(st0.st_size)),)
    m_before = w2_tc._stats_still_match(snap0)
    f_st.write_text("a = 12345\n", encoding="utf-8")
    dyn_t = w2_tc._resolve_dynamic_relative_target("scripts/pkg/sub/mod.py", "..leaf", repo, stg)
    f_static, f_dyn, f_utf = tmp_path / "tc_static.py", tmp_path / "tc_dyn.py", tmp_path / "tc_utf.py"
    st_src = "import os\nif True:\n    from pathlib import Path\nelse:\n    import sys\ntry:\n    import json\nexcept Exception:\n    import re\nfinally:\n    import math\ndef f():\n    import time\n"
    f_static.write_text(st_src, encoding="utf-8")
    f_dyn.write_text("import importlib, runpy\nimportlib.import_module('pkg.dyn_m')\nrunpy.run_path('scripts/sub_d.py')\n", encoding="utf-8")
    f_utf.write_text("# café\nimport os\n", encoding="utf-8")
    st_tree = ast.parse(st_src)
    r_fast = w2_tc._extract_import_modules_and_paths("scripts/a.py", st_tree, scan_calls=False)
    r_full = w2_tc._extract_import_modules_and_paths("scripts/a.py", st_tree, scan_calls=True)
    calls_dyn: List[bool] = []
    orig_ext = w2_tc._extract_import_modules_and_paths
    def _spy_ext(cur_r: str, tr: Any, scan_calls: bool = True) -> Any:
        calls_dyn.append(scan_calls)
        return orig_ext(cur_r, tr, scan_calls=scan_calls)
    monkeypatch.setattr(w2_tc, "_extract_import_modules_and_paths", _spy_ext)
    w2_tc._parse_cached_file_refs(f_utf, "scripts/u.py")
    w2_tc._parse_cached_file_refs(f_static, "scripts/s2.py")
    monkeypatch.undo()
    assert ((sorted(r_fast[0]), sorted(r_fast[1])) == (sorted(r_full[0]), sorted(r_full[1])), "pkg.dyn_m" in w2_tc._parse_cached_file_refs(f_dyn, "scripts/d.py")[0], calls_dyn == [True, False]) == (True, True, True)
    assert ("pkg.sub.sib" in mods, "pkg.dyn" in mods, cl1 == cl2, "scripts/bad_syn.py" in syn1) == (True, True, True, True)
    assert (m_before, w2_tc._stats_still_match(snap0)) == (True, False)
    assert (len(w2_tc._build_safe_path_cands("scripts/pkg/a.py", "./sub/b.py")) >= 2, w2_tc._build_safe_path_cands("scripts/a.py", "/abs")) == (True, [])
    assert (dyn_t is None or isinstance(dyn_t, str), w2_etr._resolve_ext_overlay_file(repo, stg, "scripts/pkg_lazy/sub/leaf.py") is not None) == (True, True)


def test_g1_external_tier_rules_classification_and_tsconfig_wiring(tmp_path: Path) -> None:
    """[C-073] E2E wiring per external_tier_rules: classificazione TIER_A/B/C, active.json bypass e tsconfig guard."""
    assert (w2_etr._classify_ext_app_path("src_app/page.tsx"), w2_etr._classify_ext_app_path("tests/test_api.py"), w2_etr._classify_ext_app_path("package.json")) == ("TIER_A", "TIER_B", "TIER_C")
    assert (w2_etr._is_ext_sensitive_subpath("src/auth/login.ts", "login.ts"), w2_etr._is_ext_tier_b("ui/app.spec.tsx", "app.spec.tsx")) == (True, True)
    assert (w2_etr._ext_bypasses_tier_c("active.json", "active.json", False), w2_etr._ext_bypasses_tier_c("active.json", "active.json", True)) == (True, False)

    ext_r = tmp_path / "NK Proget" / "Locale" / "TsApp"
    (ext_r / "src").mkdir(parents=True)
    (ext_r / "tsconfig.json").write_text('{"extends":"./base.json"}', encoding="utf-8")
    ts_ok = w2_tc.classify_staging_tier(ext_r, ["tsconfig.json"])["effective_tier"]
    (ext_r / "tsconfig.json").write_text('{"compilerOptions":{"plugins":[{"name":"x"}]}}', encoding="utf-8")
    ts_plug = w2_tc.classify_staging_tier(ext_r, ["tsconfig.json"])["effective_tier"]
    (ext_r / "tsconfig.json").write_text('{"extends":"../outside.json"}', encoding="utf-8")
    ts_esc = w2_tc.classify_staging_tier(ext_r, ["tsconfig.json"])["effective_tier"]
    (ext_r / "tsconfig.json").write_text("{bad", encoding="utf-8")
    assert (ts_ok, ts_plug, ts_esc, w2_etr._is_tsconfig_tier_a_safe(ext_r, None, "tsconfig.json")) == ("TIER_A", "TIER_C", "TIER_C", False)
    assert w2_etr._is_safe_tsconfig_extends(["./a.json", "../esc.json"]) is False and w2_etr._is_safe_tsconfig_extends(123) is False
    assert {w2_etr._classify_ext_app_path(p) for p in ("src/security/a.py", "src/rbac/r.ts", "src/middleware/m.ts", ".eslintrc.js", ".babelrc.json", "backend/rbac.py")} == {"TIER_C"}
    assert [w2_etr._is_safe_tsconfig_extends(v) for v in (" ", "/abs.json", "C:/x.json", "a\x00b", "foo\\..\\bar.json", ["./sub/base.json"])] == [False, False, False, False, False, True]


def test_g1_w2_cli_broker_sigs_and_dispatch(tmp_path: Path) -> None:
    """[C-073] Copre _load_base_signatures_file, broker report/seq/tier helpers e main CLI dispatch."""
    w2_cli = _get_w2_cli()
    cli_repo, empty_ct = tmp_path / "cli_repo", tmp_path / "empty_ct_repo"
    (cli_repo / ".staging" / "docs").mkdir(parents=True)
    (cli_repo / ".staging" / "docs" / "note.md").write_text("# hi\n", encoding="utf-8")
    empty_ct.mkdir()
    sigs_p, bad_sigs = tmp_path / "base_sigs.json", tmp_path / "bad_sigs.json"
    sigs_p.write_text('{"a": 1}', encoding="utf-8")
    bad_sigs.write_text("[1, 2]", encoding="utf-8")
    assert w2_cli._load_base_signatures_file(None) is None
    assert w2_cli._load_base_signatures_file(str(sigs_p)) == {"a": 1}
    assert bool(_cap_exc(w2_cli._load_base_signatures_file, str(bad_sigs))) is True
    assert bool(_cap_exc(w2_cli._load_base_signatures_file, str(tmp_path / "no_sigs.json"))) is True
    assert w2_cli._has_valid_broker_sandbox_report(None) is False and w2_cli._has_valid_broker_sandbox_report("rep.json") is True
    assert bool(_cap_exc(w2_cli._validate_broker_expected_head_seq, -1)) is True and w2_cli._validate_broker_expected_head_seq(3) == 3
    assert bool(_cap_exc(w2_cli._resolve_broker_tier, {"tier": "TIER_Z"})) is True
    assert w2_cli.main(["--healing-snapshot", "--repo-root", str(cli_repo)]) == 0
    assert w2_cli.main(["--quarantine-staging", "--repo-root", str(cli_repo)]) == 0
    assert w2_cli.main(["--promote-staging", "--dry-run", "--repo-root", str(cli_repo)]) == 0
    assert w2_cli.main(["--commit-train", "--lane-id", "", "--repo-root", str(empty_ct)]) == 1
    assert w2_cli.main(["--rollback-snapshot", "missing_snap", "--repo-root", str(cli_repo)]) == 1


def test_g1_adr_engine_and_sublane_cov(tmp_path: Path) -> None:
    """[C-016][C-080] Copre adr_engine parse/chain/overlay/glob/epoch e snapshot DI."""
    sec1, sha1 = adr_mod.build_adr_entry_markdown("", title="Init Lock", decision="Use 3 locks.", date="2026-12-01")
    sec2, sha2 = adr_mod.build_adr_entry_markdown(sec1, title="Add Gate", decision="Use AST.", supersedes=("ADR-0001",), date="2026-12-02")
    ws = tmp_path / "adr_ws"
    (ws / ".staging").mkdir(parents=True)
    (ws / "DECISIONS.md").write_text(sec1 + "\n", encoding="utf-8")
    (ws / ".staging" / "DECISIONS.md").write_text(sec1 + "\n" + sec2, encoding="utf-8")
    ep_stg = adr_mod.adr_epoch8(ws, adr_mod._read_effective_decisions(ws, (ws, ws / ".staging", ()))[0])
    ep_del = adr_mod._read_effective_decisions(ws, (ws, ws / ".staging", ("decisions.md",)))[0]
    lane_del_d = ws / ".staging" / "lanes" / "ld1"
    lane_del_d.mkdir(parents=True)
    (lane_del_d / ".deleted_files.json").write_text('{"deleted_files": ["scripts/x.py"]}', encoding="utf-8")
    t_imp = ast.parse('__import__("os"); importlib.import_module(name="sys")')
    assert (adr_mod.verify_decisions_chain("")["count"], adr_mod.verify_decisions_chain("just text")["errors"]) == (0, ["non_empty_file_zero_adrs"])
    assert (adr_mod.verify_decisions_chain(sec1 + "\n" + sec2)["head_sha256"], adr_mod.verify_decisions_chain(sec2)["valid"]) == (sha2, False)
    assert (adr_mod.adr_epoch8(ws), ep_stg, ep_del) == (sha1[:8], sha2[:8], None)
    assert (adr_mod._glob_match("scripts/a.py", "scripts/*.py"), adr_mod._safe_rel_posix("../esc")) == (True, None)
    assert len(adr_mod._check_forbid_import("ADR-1", {"module": "subprocess"}, {"scripts/bad_imp.py": "import subprocess\n"})) == 1
    assert len(adr_mod._check_forbid_import("ADR-1", {"module": "subprocess"}, {"scripts/syn.py": "def f(:\n"})) == 1
    assert len(adr_mod._check_max_loc("ADR-1", {"limit": 3}, {}, {"scripts/a.py": "a\nb\nc\nd\n"})) == 1
    assert adr_mod._load_lane_deleted(lane_del_d) == ("scripts/x.py",)
    assert (adr_mod._extract_call_import_targets(t_imp.body[0].value), adr_mod._extract_call_import_targets(t_imp.body[1].value)) == (["os"], ["sys"])


def _collect_g1_crossos_guard_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> List[str]:
    import subprocess
    from types import SimpleNamespace
    from _internal.nk_sovereign_mcp import handlers_exec as he
    from _internal.win32_2pc_engine import commit_train_orchestrator as cto

    errs: List[str] = []
    turns = iter([(False, "b0"), (True, None), (False, "b1"), (False, "b1"), (True, None)])
    t_now, mono_calls, sleeps, popen_kw = [0.0], [0], [], []

    def _cap_sleep(sec: float) -> None:
        if len(sleeps) >= 10:
            raise RuntimeError("sleep_cap_exceeded")
        sleeps.append(sec)

    with monkeypatch.context() as mp:
        mp.setattr(cto, "is_lane_turn", lambda *_a, **_kw: next(turns, (False, "busy")))
        mp.setattr(cto.time, "monotonic", lambda: mono_calls.__setitem__(0, mono_calls[0] + 1) or t_now.__setitem__(0, t_now[0] + 0.006) or t_now[0])
        mp.setattr(cto.time, "sleep", _cap_sleep)
        r_no_wait = cto._wait_for_priority_barrier_turn(tmp_path, "l1", queue_path=None, barrier_wait_sec=0.0)
        r_immediate = cto._wait_for_priority_barrier_turn(tmp_path, "l1", queue_path=None, barrier_wait_sec=0.05)
        early_mono = mono_calls[0]
        r_ok = cto._wait_for_priority_barrier_turn(tmp_path, "l1", queue_path=None, barrier_wait_sec=0.02)
        t_now[0] = 0.0
        r_timeout = cto._wait_for_priority_barrier_turn(tmp_path, "l1", queue_path=None, barrier_wait_sec=0.01)
    if (r_no_wait, r_immediate, early_mono, r_ok, r_timeout, len(sleeps)) != ((False, "b0"), (True, None), 0, (True, None), (False, "busy"), 3):
        errs.append(f"barrier:{(r_no_wait, r_immediate, early_mono, r_ok, r_timeout, sleeps)!r}")

    fake_proc = SimpleNamespace(pid=77)
    with monkeypatch.context() as mp:
        mp.setattr(he.subprocess, "Popen", lambda _cmd, **kw: popen_kw.append(kw) or fake_proc)
        mp.setattr(he.sys, "platform", "win32")
        p_win = he._popen_sandboxed(["py"], str(tmp_path), {}, 0x08000200, None)
        mp.setattr(he.sys, "platform", "linux")
        p_lin = he._popen_sandboxed(["py"], str(tmp_path), {}, 0x08000200, "hi")
    if (p_win is fake_proc, p_lin is fake_proc, popen_kw[0]["creationflags"], popen_kw[0]["stdin"], popen_kw[1]["creationflags"], popen_kw[1]["stdin"]) != (True, True, 0x08000200, subprocess.DEVNULL, 0, subprocess.PIPE):
        errs.append("popen")
    return errs


def _collect_g1_swap_rollback_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> List[str]:
    from _internal.win32_2pc_engine import TwoPhaseCommitEngine

    errs: List[str] = []
    eng = TwoPhaseCommitEngine(tmp_path)
    src_d, dst_d, sh_d, old_d = tmp_path / "swap_src.txt", tmp_path / "swap_dst_dir", tmp_path / "swap_sh.tmp", tmp_path / "swap_old.tmp"
    src_d.write_text("x", encoding="utf-8")
    dst_d.mkdir()
    if eng._attempt_shadow_swap_once(src_d, dst_d, sh_d, old_d) is not False:
        errs.append("swap_dir")

    src_a, dst_a, sh_a, old_a = tmp_path / "rb_a_s", tmp_path / "rb_a_d", tmp_path / "rb_a_sh", tmp_path / "rb_a_old"
    src_a.write_bytes(b"NEW")
    dst_a.write_bytes(b"ORIG")
    orig_rep, calls, fail_on = os.replace, [0], [2]

    def _rep_fail(s: Any, d: Any) -> None:
        calls[0] += 1
        if calls[0] == fail_on[0]:
            raise OSError("swap_fail")
        orig_rep(s, d)

    with monkeypatch.context() as mp:
        mp.setattr(w2_eng.os, "replace", _rep_fail)
        res_a = eng._attempt_shadow_swap_once(src_a, dst_a, sh_a, old_a)
        src_b, dst_b, sh_b, old_b = tmp_path / "rb_b_s", tmp_path / "rb_b_d", tmp_path / "rb_b_sh", tmp_path / "rb_b_old"
        src_b.write_bytes(b"NEW")
        dst_b.write_bytes(b"LIVE")
        old_b.write_bytes(b"STALE")
        calls[0], fail_on[0] = 0, 1
        res_b = eng._attempt_shadow_swap_once(src_b, dst_b, sh_b, old_b)
    if res_a is not False or not dst_a.is_file() or dst_a.read_bytes() != b"ORIG":
        errs.append("swap_rollback_restore")
    if res_b is not False or not dst_b.is_file() or dst_b.read_bytes() != b"LIVE":
        errs.append("swap_rollback_no_overwrite")
    return errs


def test_g1_adr_engine_cli_subcommands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-016][C-080] Copre CLI main adr_engine (--verify, --epoch, --sanitize, --append, --check-invariants)."""
    sec1, _ = adr_mod.build_adr_entry_markdown("", title="Init Lock", decision="Use 3 locks.", date="2026-12-01")
    ws = tmp_path / "adr_cli_ws"
    (ws / "ws_inv" / "scripts").mkdir(parents=True)
    (ws / "DECISIONS.md").write_text(sec1 + "\n", encoding="utf-8")
    inv_md = sec1 + '\n```json\n{"forbid_import": "subprocess", "max_loc": 5, "scope_glob": "scripts/**/*.py"}\n```\n'
    (ws / "ws_inv" / "DECISIONS.md").write_text(inv_md, encoding="utf-8")
    (ws / "ws_inv" / "scripts" / "a.py").write_text("import subprocess\n" + "x = 1\n" * 8, encoding="utf-8")
    assert adr_mod.main(["--verify", "--root", str(ws), "--json"]) == 0
    assert adr_mod.main(["--epoch", "--root", str(ws), "--json"]) == 0
    assert adr_mod.main(["--sanitize", "--root", str(ws)]) == 0
    assert adr_mod.main(["--append", "--root", str(ws), "--title", "T2", "--decision", "D2", "--invariant", '{"type":"forbid_import","module":"os"}']) == 0
    assert adr_mod.main(["--verify", "--root", str(ws), "--lane-id", "../bad"]) == 2
    assert adr_mod.main(["--verify", "--check-invariants", "--root", str(ws / "ws_inv")]) == 2
    assert bool(_cap_exc(adr_mod._load_lane_deleted, tmp_path / "bad_del_dir")) is False
    assert _collect_g1_crossos_guard_errors(tmp_path, monkeypatch) == []


@pytest.mark.parametrize(
    "bad_cmd",
    [
        "python scripts/nk_hook_gate.py `whoami`",
        "python scripts/nk_hook_gate.py $(whoami)",
        "python scripts/nk_hook_gate.py < in.txt",
        "python scripts/nk_hook_gate.py > out.txt",
        "python scripts/nk_hook_gate.py\nwhoami",
        "python scripts/nk_hook_gate.py\rwhoami",
        "python scripts/nk_hook_gate.py --^shadow",
        "python scripts/nk_hook_gate.py\x00--shadow",
    ],
)
def test_g1_hardening_r2_hooks_canary_rejects_shell_metachars(bad_cmd: str) -> None:
    """Regressioni zero-mock hardening R2 su metacaratteri shell nei comandi hook canary."""
    assert w2_hcv._is_valid_pretooluse_cmd(bad_cmd) is False
    assert w2_hcv._is_valid_preinvocation_cmd(bad_cmd + " pre-invocation") is False


def test_g1_hardening_r2_hooks_canary_canonical_paths_and_safe_rel(tmp_path: Path) -> None:
    """Regressioni zero-mock hardening R2 su path canonici hook canary e caso valido _safe_rel_under_mir."""
    for bad_cmd in (
        "python C:/evil/nk_hook_gate.py",
        "python /tmp/nk_hook_gate.py",
        "python ../other/nk_hook_gate.py",
        "python scripts/nk_hook_gate.py:ads",
    ):
        assert w2_hcv._is_valid_pretooluse_cmd(bad_cmd) is False
        assert w2_hcv._is_valid_preinvocation_cmd(bad_cmd + " pre-invocation") is False
    assert w2_hcv._is_valid_pretooluse_cmd("python -I -S -B -u scripts/nk_hook_gate.py write-gate --event PreToolUse") is True
    assert w2_hcv._is_valid_pretooluse_cmd("python -I -S -B -u ../../../scripts/nk_hook_gate.py write-gate --event PreToolUse") is True
    assert w2_hcv._is_valid_preinvocation_cmd("python -I -S -B -u ../../../scripts/nk_hook_gate.py pre-invocation --event PreInvocation") is True
    assert w2_sg._safe_rel_under_mir(tmp_path, "scripts/ok.py") == tmp_path / "scripts" / "ok.py"


@pytest.mark.parametrize("bad_rel", ["", ".", "C:foo.py", "\\foo.py", "a.py:ads", "bad\x00name.py", "../esc.py", "..\\esc.py"])
def test_g1_hardening_r2_safe_rel_under_mir_rejects_invalid(tmp_path: Path, bad_rel: str) -> None:
    """Regressione zero-mock cross-OS: _safe_rel_under_mir rifiuta path assoluti, ADS, NUL e traversal."""
    assert bool(_cap_exc(w2_sg._safe_rel_under_mir, tmp_path, bad_rel)) is True
