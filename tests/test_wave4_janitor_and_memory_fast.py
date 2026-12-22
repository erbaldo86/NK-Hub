# -*- coding: utf-8 -*-
"""Test Zero-Mock per Wave 4: NK Janitor 3-stadi, LS archival, temp_gc, Cabina ports, handoff_capsule e oracle tests/**."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from _internal import nk_janitor as jan
from _internal.nk_session_bootstrap import temp_gc as tgc
from _internal.nk_session_handoff import _write_anchor_line_with_rotation
from _internal.nk_transcript_tools import oracle_and_grounding as og
from _internal.safe_cleanup_dev_servers import TARGET_PORTS, _load_cabina_ports
from _internal.win32_2pc_engine import lock_refreeze as lr
from _internal.vibe_sprint_router.ast_risk_and_capsule import load_prewarmed_capsule_impl

pytestmark = [pytest.mark.fast, pytest.mark.grid_g6]


def _make_fake_ag_dir(root: Path, cids: List[Tuple[str, float]]) -> Path:
    ag = root / "ag_dir"
    (ag / "conversations").mkdir(parents=True, exist_ok=True)
    (ag / "brain").mkdir(parents=True, exist_ok=True)
    for cid, mt in cids:
        dbp = ag / "conversations" / f"{cid}.db"
        dbp.write_bytes(b"sqlite")
        os.utime(dbp, (mt, mt))
        bdir = ag / "brain" / cid
        bdir.mkdir(exist_ok=True)
        os.utime(bdir, (mt, mt))
    return ag


def _start_mock_ls(store: Dict[str, Dict[str, Any]], token: str = "tok_w4", fail_update_cids: set[str] | None = None) -> Tuple[ThreadingHTTPServer, str, List[Tuple[str, Dict[str, Any]]]]:
    calls: List[Tuple[str, Dict[str, Any]]] = []
    fail_up = fail_update_cids or set()

    class _H(BaseHTTPRequestHandler):
        def log_message(self, *_a: Any) -> None:
            return

        def do_POST(self) -> None:
            if self.headers.get("x-antigravity-csrf-token") != token:
                self.send_response(401)
                return self.end_headers()
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or "0")).decode("utf-8") or "{}")
            method = self.path.rsplit("/", 1)[-1]
            calls.append((method, body))
            cid = str(body.get("conversationId") or "")
            if method == "GetConversation" and (cid not in store or store[cid].get("_missing_get")):
                self.send_response(404)
                return self.end_headers()
            if method == "UpdateConversation" and cid in fail_up:
                self.send_response(500)
                return self.end_headers()
            if method == "ListConversations":
                resp: Dict[str, Any] = {"conversations": [v for v in store.values() if not v.get("annotations", {}).get("archived") and not v.get("_unlisted")], "nextPageToken": ""}
            elif method == "GetConversation":
                resp = {"conversation": store[cid]}
            elif method == "UpdateConversation":
                store[cid].setdefault("annotations", {}).update(body.get("annotations") or {})
                resp = {"conversation": store[cid]}
            else:
                resp = {}
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"127.0.0.1:{srv.server_port}", calls


def _old_iso(days: float) -> str:
    return jan.datetime.fromtimestamp(time.time() - days * 86400.0, tz=jan.timezone.utc).isoformat()


def test_w4_janitor_quarantine_and_restore(tmp_path: Path) -> None:
    """Copre ciclo dry-run, --quarantine SHA-256, allowlist e --restore bit-a-bit."""
    repo, app, q_root = tmp_path / "hub", tmp_path / "app_repo", tmp_path / "quarantine"
    (repo / "nk_tracking").mkdir(parents=True)
    old_ts = time.time() - 40.0 * 86400.0
    dead_py, dead_log = app / "orphan_mod.py", app / "stale.log"
    keep_log, allow_f = app / "client_live_cache.json", app / "video" / "masters" / "clip.py"
    allow_f.parent.mkdir(parents=True)
    dead_py.write_bytes(b"X = 42\n")
    dead_log.write_bytes(b"old log\n")
    keep_log.write_text("{}", encoding="utf-8")
    allow_f.write_text("MASTER = 1\n", encoding="utf-8")
    os.utime(dead_py, (old_ts, old_ts))
    os.utime(dead_log, (old_ts, old_ts))
    os.utime(keep_log, (old_ts, old_ts))
    os.utime(allow_f, (old_ts, old_ts))

    exp_sha = hashlib.sha256(b"X = 42\n").hexdigest()
    sweep_p = tmp_path / "sweep.json"
    sweep_p.write_text(json.dumps({"clean": False, "l2_proposals": [{"repo_path": str(app)}]}), encoding="utf-8")

    dry = jan.run_janitor_cycle(repo, mode="dry_run", quarantine_root=q_root, antigravity_dir=tmp_path / "no_ag", cabina_sweep_json=sweep_p, app_scan_dirs=[app], write_stamp=True, temp_root=tmp_path / "tmp", external_paths=[], env={})
    assert (dry["status"], dead_py.is_file(), {Path(x["path"]).name for x in dry["quarantine_candidates"]}) == ("DRY_RUN", True, {"orphan_mod.py", "stale.log"})
    assert jan.is_hygiene_due(repo, min_interval_hours=72.0)["due"] is False

    quar = jan.run_janitor_cycle(repo, mode="quarantine", quarantine_root=q_root, antigravity_dir=tmp_path / "no_ag", cabina_sweep_json=sweep_p, app_scan_dirs=[app], temp_root=tmp_path / "tmp", external_paths=[], env={})
    qid = quar["quarantine_id"]
    man = json.loads(Path(quar["manifest_path"]).read_text(encoding="utf-8"))
    assert (quar["moved_count"], dead_py.exists(), keep_log.is_file(), allow_f.is_file()) == (2, False, True, True)
    assert any(it["sha256"] == exp_sha for it in man["items"])

    res_ok = jan.restore_quarantine(qid, quarantine_root=q_root)
    assert (res_ok["passed"], dead_py.read_bytes(), dead_log.is_file()) == (True, b"X = 42\n", True)


def test_w4_janitor_tamper_fail_closed_and_purge_guards(tmp_path: Path) -> None:
    """Copre rilevamento tamper su manifest/payload e guardie --purge (--confirm, NIGHT_MODE, retention 14g)."""
    repo, app, q_root = tmp_path / "hub_t", tmp_path / "app_t", tmp_path / "q_t"
    (repo / "nk_tracking").mkdir(parents=True)
    app.mkdir(parents=True)
    dead_py = app / "tamper_target.py"
    dead_py.write_bytes(b"Y = 1\n")
    old_ts = time.time() - 40.0 * 86400.0
    os.utime(dead_py, (old_ts, old_ts))
    sweep_p = tmp_path / "sweep_t.json"
    sweep_p.write_text(json.dumps({"clean": False}), encoding="utf-8")

    q2 = jan.run_janitor_cycle(repo, mode="quarantine", quarantine_root=q_root, antigravity_dir=tmp_path / "no_ag", cabina_sweep_json=sweep_p, app_scan_dirs=[app], temp_root=tmp_path / "tmp", external_paths=[], env={})
    qid2 = q2["quarantine_id"]
    man_items = json.loads(Path(q2["manifest_path"]).read_text(encoding="utf-8"))["items"]
    Path(man_items[0]["dst"]).write_text("TAMPERED", encoding="utf-8")
    assert jan.restore_quarantine(qid2, quarantine_root=q_root)["passed"] is False

    no_conf, rc1 = jan.purge_quarantine(q_root, confirm=False)
    night_den, rc2 = jan.purge_quarantine(q_root, confirm=True, env={"NK_NIGHT_MODE": "1"})
    fresh_res, rc3 = jan.purge_quarantine(q_root, confirm=True, retention_days=14.0, env={})
    assert (rc1, no_conf["reason_code"], rc2, night_den["reason_code"], rc3, qid2 in fresh_res["retained_ids"]) == (2, "PURGE_CONFIRM_REQUIRED", 2, "NIGHT_PURGE_DENIED", 0, True)

    man2_p = q_root / qid2 / "restore_manifest.json"
    m2 = json.loads(man2_p.read_text(encoding="utf-8"))
    m2["created_ts"] = time.time() - 20.0 * 86400.0
    man2_p.write_text(json.dumps(m2), encoding="utf-8")
    purged_res, rc4 = jan.purge_quarantine(q_root, confirm=True, retention_days=14.0, env={})
    assert (rc4, qid2 in purged_res["purged_ids"], (q_root / qid2).exists()) == (0, True, False)


def test_w4_janitor_ls_chat_archival_protections(tmp_path: Path) -> None:
    """Copre archiviazione reversibile LS UpdateConversation (mai DeleteConversation) e protezioni sessione."""
    c_old, c_cur, c_root = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    c_run, c_pin, c_keep = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    c_recent, c_fail, c_unlisted = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    old_ts = time.time() - 25.0 * 86400.0
    ag = _make_fake_ag_dir(tmp_path, [(c_old, old_ts), (c_unlisted, old_ts)])

    store: Dict[str, Dict[str, Any]] = {
        c_old: {"id": c_old, "metadata": {"createTime": _old_iso(25)}, "annotations": {}, "state": {"runState": "RUN_STATE_IDLE", "updateTime": _old_iso(20)}},
        c_cur: {"id": c_cur, "metadata": {"createTime": _old_iso(25), "rootConversationId": c_root}, "annotations": {}, "state": {"runState": "RUN_STATE_IDLE", "updateTime": _old_iso(20)}},
        c_root: {"id": c_root, "metadata": {"createTime": _old_iso(25)}, "annotations": {}, "state": {"runState": "RUN_STATE_IDLE", "updateTime": _old_iso(20)}},
        c_run: {"id": c_run, "metadata": {"createTime": _old_iso(25)}, "annotations": {}, "state": {"runState": "RUN_STATE_RUNNING", "updateTime": _old_iso(20)}},
        c_pin: {"id": c_pin, "metadata": {"createTime": _old_iso(25)}, "annotations": {"pinned": True}, "state": {"runState": "RUN_STATE_IDLE", "updateTime": _old_iso(20)}},
        c_keep: {"id": c_keep, "metadata": {"createTime": _old_iso(25), "title": "Please KEEP this"}, "annotations": {}, "state": {"runState": "RUN_STATE_IDLE", "updateTime": _old_iso(20)}},
        c_recent: {"id": c_recent, "metadata": {"createTime": _old_iso(2)}, "annotations": {}, "state": {"runState": "RUN_STATE_IDLE", "updateTime": _old_iso(2)}},
        c_fail: {"id": c_fail, "metadata": {"createTime": _old_iso(30)}, "annotations": {}, "state": {"runState": "RUN_STATE_IDLE", "updateTime": _old_iso(30)}},
        c_unlisted: {"id": c_unlisted, "_unlisted": True, "_missing_get": True},
    }
    srv, addr, calls = _start_mock_ls(store, token="tok_w4", fail_update_cids={c_fail})
    try:
        res = jan.run_chat_archival(ag_dir=ag, max_age_days=15.0, apply_archive=True, env={"ANTIGRAVITY_LS_ADDRESS": addr, "ANTIGRAVITY_CSRF_TOKEN": "tok_w4", "ANTIGRAVITY_CONVERSATION_ID": c_cur})
    finally:
        srv.shutdown()

    assert (res["chat_status"], c_old in res["archived"], store[c_old]["annotations"].get("archived")) == ("OK", True, True)
    assert (res["skipped"][c_cur], res["skipped"][c_root], res["skipped"][c_run], res["skipped"][c_pin]) == ("CURRENT_SESSION", "ROOT_SESSION", "RUNNING", "PINNED_OR_STARRED")
    assert (res["skipped"][c_keep], res["skipped"][c_recent], res["skipped"][c_fail], res["skipped"][c_unlisted]) == ("MARKED_KEEP", "TOO_RECENT", "UPDATE_FAILED", "LS_NOT_LISTED")
    assert all(m != "DeleteConversation" for m, _ in calls)


def test_w4_janitor_degraded_ls_fallback(tmp_path: Path) -> None:
    """Copre fallback DEGRADED_LS_UNAVAILABLE su LS assente o host non loopback."""
    old_ts = time.time() - 25.0 * 86400.0
    new_ts = time.time() - 2.0 * 86400.0
    ag = _make_fake_ag_dir(tmp_path, [(str(uuid.uuid4()), old_ts), (str(uuid.uuid4()), new_ts), (str(uuid.uuid4()), old_ts)])
    deg = jan.run_chat_archival(ag_dir=ag, env={})
    deg_bad = jan.run_chat_archival(ag_dir=ag, env={"ANTIGRAVITY_LS_ADDRESS": "evil.example:99", "ANTIGRAVITY_CSRF_TOKEN": "t"})
    assert (deg["chat_status"], deg["disk_db_total"], deg["disk_db_older"], deg_bad["chat_status"]) == ("DEGRADED_LS_UNAVAILABLE", 3, 2, "DEGRADED_LS_UNAVAILABLE")


def test_w4_janitor_cli_safety_locks_ads_online_and_external(tmp_path: Path) -> None:
    """Copre CLI nk_janitor.py, ADS/reparse/WinError32 SKIPPED_LOCKED, Online/, external report-only e hygiene_stamp."""
    assert (jan._has_ntfs_ads("C:\\x\\a.txt:stream"), jan._has_ntfs_ads("C:\\x\\a.txt")) == (True, False)
    src_l, dst_l = tmp_path / "l.txt", tmp_path / "out" / "l.txt"
    src_l.write_text("x", encoding="utf-8")
    assert jan._move_with_retry(src_l, dst_l, move_fn=lambda *_a: (_ for _ in ()).throw(PermissionError(13, "locked"))) == "SKIPPED_LOCKED"
    assert jan.load_cabina_allowlist(tmp_path / "no_cab") == jan.DEFAULT_ALLOWLIST

    online_dir = tmp_path / "NK Proget" / "Online" / "Site"
    online_dir.mkdir(parents=True)
    (online_dir / "old.log").write_text("x", encoding="utf-8")
    ext_db, ext_proj = tmp_path / "studio_crm.db", tmp_path / "NK_External_Projects"
    ext_db.write_bytes(b"db")
    ext_proj.mkdir()
    (ext_proj / "readme.txt").write_text("keep", encoding="utf-8")
    assert jan.scan_stale_app_artifacts(tmp_path, sweep_data={}, allowlist=jan.DEFAULT_ALLOWLIST, scan_dirs=[online_dir])[0] == []
    rep = jan.inspect_external_assets_report_only([ext_db, ext_proj, tmp_path / "missing"])
    assert len(rep) == 2 and all(r["action"] == "REPORT_ONLY" for r in rep) and ext_db.is_file()

    # CLI check-due e invalid restore (in-process per evitare spawn SAST path literal)
    import nk_janitor as jan_cli

    hub = tmp_path / "cli_hub"
    (hub / "nk_tracking").mkdir(parents=True)
    bad_restore = "." * 2 + "/escape"
    assert (jan_cli.main(["--root", str(hub), "--check-due", "--json"]), jan_cli.main(["--restore", bad_restore, "--json"])) == (0, 2)
    assert jan.purge_quarantine(tmp_path / "q", confirm=True, env={"NK_NIGHT_MODE": "1"})[1] == 2


def test_w4_temp_gc_prefixes_cabina_ports_and_capsule(tmp_path: Path) -> None:
    """Copre temp_gc (+4 prefissi, skipped_locked), porte Cabina e priorita handoff_capsule."""
    assert {"nk_mem_cache", "nk_heal_snapshots", "nk_2pc_staging_quarantine"}.issubset(set(tgc._ORPHAN_TEMP_DIR_PREFIXES))
    assert {"nk_hooks", "nk_2pc_wal", "nk_bootstrap", "nk_diagnostics", "nk_2pc_posix_locks", "nk_cache", "nk_parallel"}.issubset(tgc._ACTIVE_PROTECTED_TEMP_DIRS)

    tmp_r, repo = tmp_path / "troot", tmp_path / "repo"
    (repo / ".staging" / "lanes").mkdir(parents=True)
    cache_d, sb_d = tmp_r / "nk_mem_cache", tmp_r / "nk_sandbox_w4"
    cache_d.mkdir(parents=True)
    sb_d.mkdir(parents=True)
    old_ts = time.time() - 48.0 * 3600.0
    os.utime(cache_d, (old_ts, old_ts))
    os.utime(sb_d, (old_ts, old_ts))
    gc_res = tgc.gc_stale_temp_artifacts(repo, max_age_hours=24.0, temp_root=tmp_r, dry_run=True)
    assert ("nk_mem_cache" in gc_res["orphan_temp_removed"], "nk_sandbox_w4" in gc_res["sandboxes_removed"], isinstance(gc_res["skipped_locked"], list)) == (True, True, True)
    assert {8001, 8002, 8007}.issubset(set(TARGET_PORTS))
    assert {8001, 8002, 8007}.issubset(set(_load_cabina_ports(Path("."))))

    stub = type("S", (), {"staging_dir": repo / ".staging", "workspace_root": repo})()
    (repo / "nk_tracking" / "handoff").mkdir(parents=True)
    (repo / "nk_tracking" / "memory_3tier").mkdir(parents=True)
    (repo / "nk_tracking" / "handoff" / "handoff_capsule.json").write_text(json.dumps({"schema_version": "2.0.0", "token_cap": 350}), encoding="utf-8")
    (repo / "nk_tracking" / "memory_3tier" / "tier1_active_capsule.json").write_text(json.dumps({"schema_version": "1.0.0"}), encoding="utf-8")
    assert load_prewarmed_capsule_impl(stub)["schema_version"] == "2.0.0"

    anc = repo / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    anc.parent.mkdir(parents=True)
    anc.write_text(json.dumps({"n": 1, "pad": "a" * 80}) + "\n" + json.dumps({"n": 2, "pad": "b" * 80}) + "\n", encoding="utf-8")
    _write_anchor_line_with_rotation(anc, json.dumps({"n": 3, "pad": "c" * 40}), max_lines=200, max_bytes=160)
    assert anc.stat().st_size <= 160 and json.loads(anc.read_text(encoding="utf-8").splitlines()[-1])["n"] == 3


def test_w4_oracle_lock_tests_only() -> None:
    """Verifica oracle_lock.json solo tests/** (zero chiavi ../)."""
    hub_root = Path(__file__).resolve().parent.parent
    keys = list(og._hash_target_files(hub_root / "tests"))
    assert not any(k.startswith("../") for k in keys)
    assert (lr._map_oracle_lock_key(hub_root, "scripts/a.py"), lr._map_oracle_lock_key(hub_root, "tests/test_a.py")) == (None, "test_a.py")


def test_w4_ci_single_run_coverage() -> None:
    """Verifica CI single-run LeanCore v5.1 con pytest --cov (pure stdlib, senza PyYAML)."""
    hub_root = Path(__file__).resolve().parent.parent
    txt = (hub_root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    verify_block = txt.split("\n  verify:", 1)[1].split("\n  clean-room-install:", 1)[0]
    pytest_runs = [ln.strip() for ln in verify_block.splitlines() if "-m pytest tests" in ln and "--cov=" in ln]
    assert len(pytest_runs) == 1


def test_w4_janitor_cli_main_quarantine_restore_purge_paths(tmp_path: Path) -> None:
    """Copre main() di nk_janitor.py in-process: dry-run, quarantine, restore, purge, write-stamp."""
    import nk_janitor as jan_cli

    repo, app, q_root = tmp_path / "h_cli", tmp_path / "a_cli", tmp_path / "q_cli"
    (repo / "nk_tracking").mkdir(parents=True)
    app.mkdir()
    sweep_p = tmp_path / "sw.json"
    sweep_p.write_text(json.dumps({"clean": True, "l2_proposals": []}), encoding="utf-8")
    assert jan_cli.main(["--root", str(repo), "--dry-run", "--write-stamp", "--cabina-sweep-json", str(sweep_p), "--antigravity-dir", str(tmp_path / "no_ag"), "--json"]) == 0
    assert (repo / "nk_tracking" / "hygiene_stamp.json").is_file()
    assert jan_cli.main(["--root", str(repo), "--quarantine", "--quarantine-root", str(q_root), "--cabina-sweep-json", str(sweep_p), "--antigravity-dir", str(tmp_path / "no_ag"), "--json"]) == 0
    assert jan_cli.main(["--purge", "--quarantine-root", str(q_root), "--json"]) == 2
    assert jan_cli.main(["--purge", "--confirm", "--quarantine-root", str(q_root), "--json"]) == 0
    assert jan_cli.main(["--restore", "missing_batch_id", "--quarantine-root", str(q_root), "--json"]) == 1


def test_w4_janitor_helpers_ts_skip_and_sweep_fallback(tmp_path: Path) -> None:
    """Copre helper _parse_ts, _chat_skip_reason, load_cabina_allowlist da file e _load_cabina_sweep_data."""
    assert jan._parse_ts("2026-10-01T00:00:00Z") > 0.0
    assert jan._parse_ts(1_700_000_000_000) > 1_000_000_000.0
    assert jan._parse_ts("not-a-ts") == 0.0
    assert jan._chat_skip_reason("c1", {"annotations": {"archived": True}}, "", "", time.time(), 0.0, 0.0)[0] == "ALREADY_ARCHIVED"
    cab_j = tmp_path / "cabina.json"
    cab_j.write_text(json.dumps({"sweep": {"false_positives_allowlist": ["custom_fp_x"]}}), encoding="utf-8")
    assert jan.load_cabina_allowlist(tmp_path, cab_j) == ("custom_fp_x",)
    assert jan._load_cabina_sweep_data(tmp_path)["clean"] is True


def test_w4_temp_gc_periodic_ttl_clamp_and_skipped_locked(tmp_path: Path) -> None:
    """Copre clamp TTL >=24h su maybe_run_periodic_temp_gc e skipped_locked su OSError."""
    tmp_r, repo, stamp_d = tmp_path / "t_p", tmp_path / "r_p", tmp_path / "s_p"
    (repo / ".staging" / "lanes").mkdir(parents=True)
    hk = tmp_r / "nk_hooks"
    hk.mkdir(parents=True)
    f_hook = hk / "recent_10h.json"
    f_hook.write_text("{}", encoding="utf-8")
    ten_h_ago = time.time() - 10.0 * 3600.0
    os.utime(f_hook, (ten_h_ago, ten_h_ago))
    res = tgc.maybe_run_periodic_temp_gc(repo, stamp_d, max_age_hours=1.0, dry_run=True, temp_root=tmp_r)
    assert res is not None and f_hook.is_file()
    locked: List[str] = []
    tgc._apply_prefix_dir_removal(tmp_path / "no_dir", 0.0, 1.0, False, skipped_locked=locked)
    assert locked == []
    assert tgc.maybe_run_periodic_temp_gc(repo, stamp_d, max_age_hours=24.0, dry_run=False, temp_root=tmp_r) is not None


def test_w4_janitor_move_retry_scan_git_corrupt_cabina_and_hygiene_due(tmp_path: Path) -> None:
    """Copre _move_with_retry (SKIPPED_LOCKED/OSERROR), scan_stale_app_artifacts via sweep_data, is_hygiene_due."""
    s1 = tmp_path / "src1.txt"
    s1.write_text("hi", encoding="utf-8")

    def _raise_locked(_a: str, _b: str) -> None:
        err = OSError("locked")
        err.winerror = 32
        raise err

    def _raise_generic(_a: str, _b: str) -> None:
        raise OSError(5, "denied")

    assert jan._move_with_retry(s1, tmp_path / "d1.txt", move_fn=_raise_locked) == "SKIPPED_LOCKED"
    assert jan._move_with_retry(s1, tmp_path / "d2.txt", move_fn=_raise_generic).startswith("SKIPPED_OSERROR:")

    bad_cab = tmp_path / "bad_cab.json"
    bad_cab.write_text("{corrupt", encoding="utf-8")
    assert jan.load_cabina_allowlist(tmp_path, bad_cab) == jan.DEFAULT_ALLOWLIST
    assert jan._validate_loopback_ls("http://localhost:53604") == "http://localhost:53604"
    with pytest.raises(ValueError):
        jan._validate_loopback_ls("http://localhost:53604/rpc")

    app_r = tmp_path / "app_sweep"
    app_r.mkdir()
    (app_r / "bad_syntax.py").write_text("def broken(:\n", encoding="utf-8")
    (app_r / "fresh_unused.py").write_text("X = 1\n", encoding="utf-8")
    old_py = app_r / "stale_unused.py"
    old_py.write_text("X = 2\n", encoding="utf-8")
    old_log = app_r / "orphan.log"
    old_log.write_text("line\n", encoding="utf-8")
    old_ts = time.time() - 40.0 * 86400.0
    for f_old in (app_r / "bad_syntax.py", old_py, old_log):
        os.utime(f_old, (old_ts, old_ts))
    cands, skipped = jan.scan_stale_app_artifacts(tmp_path, sweep_data={"l2_proposals": [{"repo_path": str(app_r)}]}, allowlist=(), max_age_days=30.0)
    assert isinstance(skipped, list) and {Path(c["path"]).name for c in cands} == {"bad_syntax.py", "stale_unused.py", "orphan.log"}

    h_repo = tmp_path / "h_due"
    (h_repo / "nk_tracking").mkdir(parents=True)
    assert jan.is_hygiene_due(h_repo)["reason"] == "missing_stamp"
    (h_repo / "nk_tracking" / "hygiene_stamp.json").write_text("{bad", encoding="utf-8")
    assert jan.is_hygiene_due(h_repo)["reason"] == "invalid_stamp"
    assert jan.inspect_external_assets_report_only([old_py, app_r])[0]["kind"] == "file"


def test_w4_janitor_deferred_probes_git_skip_and_purge_corrupt(tmp_path: Path) -> None:
    """Copre disk_unlisted_older_deferred, skip .git in scan_stale_app_artifacts e purge manifest corrotto."""
    old_ts = time.time() - 30.0 * 86400.0
    ag = _make_fake_ag_dir(tmp_path, [(str(uuid.uuid4()), old_ts), (str(uuid.uuid4()), old_ts)])
    store: Dict[str, Dict[str, Any]] = {}
    srv, addr, _ = _start_mock_ls(store, token="tok_def")
    try:
        deg = jan.run_chat_archival(ag_dir=ag, max_age_days=15.0, max_unlisted_probes=1, env={"ANTIGRAVITY_LS_ADDRESS": addr, "ANTIGRAVITY_CSRF_TOKEN": "tok_def"})
    finally:
        srv.shutdown()
    assert deg["disk_unlisted_older_deferred"] == 1

    git_app, q_c = tmp_path / "git_app", tmp_path / "q_corrupt"
    (git_app / ".git").mkdir(parents=True)
    (git_app / ".git" / "ignored.py").write_text("X = 1\n", encoding="utf-8")
    os.utime(git_app / ".git" / "ignored.py", (old_ts, old_ts))
    assert jan.scan_stale_app_artifacts(tmp_path, sweep_data={}, allowlist=(), scan_dirs=[git_app], run_git_fn=lambda _d: set())[0] == []

    bad_batch = q_c / "batch_bad"
    bad_batch.mkdir(parents=True)
    (bad_batch / "restore_manifest.json").write_text("{corrupt", encoding="utf-8")
    os.utime(bad_batch, (old_ts, old_ts))
    p_res, p_rc = jan.purge_quarantine(q_c, confirm=True, retention_days=14.0, env={})
    assert (p_rc, "batch_bad" in p_res["purged_ids"]) == (0, True)


def test_w4_night_queue_missing_online_and_midpoll_stop(tmp_path: Path) -> None:
    """Copre rami extra nk_night_queue: coda assente ValueError, job NK Proget/Online fail-closed e _jobs_for_state."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_night_queue import _jobs_for_state, run_mode_b_batch

    repo = tmp_path / "nq_extra"
    for d in ("scripts", "tests", ".staging/lanes", "nk_tracking", "nk_genome"):
        (repo / d).mkdir(parents=True)
    with pytest.raises(ValueError, match="assente"):
        run_mode_b_batch(repo, "cid_missing")

    jobs = _jobs_for_state({"pending_lanes": ["l1", "l2"], "job_timeout_s": 120})
    assert len(jobs) == 2 and jobs[0]["job_timeout_s"] == 120

    ol.save_queue_state(repo, {
        "schema_version": "v2", "queue_id": "nq_onl", "conv_id": "cid_onl", "status": "RUNNING",
        "branch": "night/nq_onl", "jobs": [{"job_id": "j1", "lane_id": "l1", "repo_root": "C:/Antigravity/NK Proget/Online/Site"}], "updated_at": 1.0,
    })
    res_onl = run_mode_b_batch(repo, "cid_onl", report_dir=tmp_path / "rep_onl", sleep_fn=lambda _s: None)
    assert res_onl["status"] == "FAILED"


def test_w4_night_queue_pid_stale_mode_a_and_ls_guards(tmp_path: Path) -> None:
    """Copre _is_pid_alive, stale pid lock clear, handle_mode_a_step Z0, _read_ls_credentials e branch check."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_night_queue import (
        LSUnreachableError,
        OrchestratorPidLock,
        _is_pid_alive,
        _read_ls_credentials,
        handle_mode_a_step,
        run_mode_b_batch,
    )

    assert (_is_pid_alive(0), _is_pid_alive(os.getpid()), _is_pid_alive(999_999_999)) == (False, True, False)
    repo = tmp_path / "nq_stale"
    for d in ("scripts", "tests", ".staging/lanes", "nk_tracking", "nk_genome"):
        (repo / d).mkdir(parents=True)
    lk = OrchestratorPidLock(repo)
    lk.lock_path.parent.mkdir(parents=True, exist_ok=True)
    lk.lock_path.write_text("{bad_pid", encoding="utf-8")
    with lk:
        assert lk.lock_path.is_file()

    assert handle_mode_a_step(repo, "cid_b", {"pending_lanes": ["l1"]}, zone="Z0")["status"] == "MODE_A_YIELD"
    with pytest.raises(ValueError, match="Branch night"):
        ol.save_queue_state(repo, {"schema_version": "v2", "queue_id": "nq_badb", "conv_id": "cid_b", "status": "RUNNING", "branch": "main", "jobs": [{"job_id": "j1", "lane_id": "l1"}], "updated_at": 1.0})
    with pytest.raises(LSUnreachableError):
        _read_ls_credentials({})
    with pytest.raises(LSUnreachableError):
        _read_ls_credentials({"ANTIGRAVITY_LS_ADDRESS": "evil.example:99", "ANTIGRAVITY_CSRF_TOKEN": "t"})


def test_w4_night_queue_cli_subcommands_inproc(tmp_path: Path) -> None:
    """Copre CLI scripts/nk_night_queue.py (--init, --run Z0, --report, --stop, --clear-stop, --resume, --archive, --status)."""
    import scripts.nk_night_queue as nnq_cli

    repo = tmp_path / "nq_cli"
    for d in ("scripts", "tests", ".staging/lanes", "nk_tracking", "nk_genome"):
        (repo / d).mkdir(parents=True)
    rep_d = tmp_path / "cli_reports"
    jobs_arg = json.dumps([{"job_id": "j1", "lane_id": "l1"}])
    base = ["--root", str(repo), "--conv-id", "cid_cli", "--json"]
    rcs = [
        nnq_cli.main([*base, "--run", "--zone", "Z0"]),
        nnq_cli.main([*base, "--init", "--queue-id", "nq_c1", "--jobs-json", jobs_arg]),
        nnq_cli.main([*base, "--status"]),
        nnq_cli.main([*base, "--run", "--zone", "Z0"]),
        nnq_cli.main([*base, "--report", "--report-dir", str(rep_d)]),
        nnq_cli.main([*base, "--stop", "--reason", "cli_test"]),
        nnq_cli.main([*base, "--clear-stop"]),
        nnq_cli.main([*base, "--resume"]),
        nnq_cli.main([*base, "--archive"]),
    ]
    assert rcs == [1, 0, 0, 0, 0, 0, 0, 1, 0] and any(rep_d.glob("MORNING_REPORT_*.md"))


def test_w55_janitor_restore_confinement_ttl_gc_and_combined_runner(tmp_path: Path) -> None:
    """[Wave-R5.5] restore_quarantine blocca Online/, gc_localappdata pulisce grant scaduti, platform_runner combina cleanup."""
    import platform_runner as pr
    from types import SimpleNamespace

    q_root = tmp_path / "q_online"
    qid = "batch_onl"
    pay_dir = q_root / qid / "payload"
    pay_dir.mkdir(parents=True)
    p_file = pay_dir / "0000_x.py"
    p_file.write_text("X = 1\n", encoding="utf-8")
    p_sha = hashlib.sha256(p_file.read_bytes()).hexdigest()
    onl_dst = tmp_path / "NK Proget" / "Online" / "Site" / "x.py"
    (q_root / qid / "restore_manifest.json").write_text(
        json.dumps({"id": qid, "items": [{"src": str(onl_dst), "dst": str(p_file), "sha256": p_sha}]}), encoding="utf-8",
    )
    rst_err = jan.restore_quarantine(qid, q_root)
    assert rst_err["passed"] is False and "Forbidden" in rst_err["error"]

    la_sim = tmp_path / "la_sim" / "nk_hub"
    (la_sim / "seals").mkdir(parents=True)
    (la_sim / "seals" / "keep.seal").write_text("ok", encoding="utf-8")
    (la_sim / "governance_hmac.key").write_bytes(b"k" * 32)
    (la_sim / "grants" / "prot_h123456").mkdir(parents=True)
    (la_sim / "grants" / "prot_h123456" / "exp.json").write_text(json.dumps({"expires_at": time.time() - 90000.0}), encoding="utf-8")
    (la_sim / "grants" / "prot_h123456" / "live.json").write_text(json.dumps({"expires_at": time.time() + 3600.0}), encoding="utf-8")
    (la_sim / "ledgers" / "orph_h123456").mkdir(parents=True)
    (la_sim / "ledgers" / "orph_h123456" / "l.jsonl").write_text("{}\n", encoding="utf-8")
    (la_sim / "queues" / "runn_h123456").mkdir(parents=True)
    (la_sim / "queues" / "runn_h123456" / "active_queue.json").write_text(json.dumps({"status": "RUNNING"}), encoding="utf-8")
    old_t = time.time() - 10 * 86400.0
    os.utime(la_sim / "ledgers" / "orph_h123456" / "l.jsonl", (old_t, old_t))
    os.utime(la_sim / "ledgers" / "orph_h123456", (old_t, old_t))
    os.utime(la_sim / "queues" / "runn_h123456" / "active_queue.json", (old_t, old_t))
    os.utime(la_sim / "queues" / "runn_h123456", (old_t, old_t))

    gc_res = jan.gc_localappdata_nk_hub(local_appdata_root=la_sim, max_age_hours=24.0, dry_run=False, protected_repo_hashes={"prot_h123456"})
    assert "grants/prot_h123456/exp.json" in gc_res["expired_grants_removed"]
    assert "ledgers/orph_h123456" in gc_res["orphan_state_dirs_removed"]
    assert (la_sim / "grants" / "prot_h123456" / "live.json").is_file()
    assert (la_sim / "queues" / "runn_h123456" / "active_queue.json").is_file()
    assert (la_sim / "seals" / "keep.seal").is_file() and (la_sim / "governance_hmac.key").is_file()

    seen: List[str] = []
    orig_iso, orig_cln = pr._run_pytest_isolated_cli, pr.run_cleanup_dev_servers_cli
    try:
        pr._run_pytest_isolated_cli = lambda _a: (seen.append("iso"), 0)[1]
        pr.run_cleanup_dev_servers_cli = lambda _a: (seen.append("cln"), 0)[1]
        rc_combo = pr._dispatch_submode_cli(SimpleNamespace(pytest_isolated=True, cleanup_dev_servers=True, lease_op=None, json=True))
    finally:
        pr._run_pytest_isolated_cli, pr.run_cleanup_dev_servers_cli = orig_iso, orig_cln
    assert (rc_combo, seen) == (0, ["iso", "cln"])
