# [ROLE]: Zero-Mock branch tests for split nk_janitor and QBM ratchet helper modules.
"""Zero-Mock branch coverage for nk_janitor and quality_baseline_manager split modules."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from _internal import nk_janitor as jan
from _internal.nk_janitor import chat_and_artifacts as ca
from _internal.nk_janitor import quarantine_and_gc as qgc
from _internal.quality_baseline_manager import ratchet_eval_bounds as reb
from _internal.quality_baseline_manager import ratchet_helpers as rh
from _internal.quality_baseline_manager import ratchet_recalibration as rrec

pytestmark = [pytest.mark.fast, pytest.mark.grid_g6]


def _dispatch_ls_rpc(
    method: str,
    body: Dict[str, Any],
    pages: List[List[Dict[str, Any]]],
    details: Dict[str, Dict[str, Any]],
) -> Tuple[int, Optional[Dict[str, Any]]]:
    if method == "ListConversations":
        idx = int(body.get("pageToken") or "0")
        convs = pages[idx] if idx < len(pages) else []
        nxt = str(idx + 1) if idx + 1 < len(pages) else ""
        return 200, {"conversations": convs, "nextPageToken": nxt}
    if method == "GetConversation":
        cid = str(body.get("conversationId") or "")
        return (200, {"conversation": details[cid]}) if cid in details else (404, None)
    return 200, {"ok": True} if method == "UpdateConversation" else {}


def _start_ls_server(
    pages: List[List[Dict[str, Any]]],
    details: Dict[str, Dict[str, Any]],
    *,
    token: str = "tok_split",
    redirect_method: str = "",
) -> Tuple[ThreadingHTTPServer, str, List[Tuple[str, Dict[str, Any]]]]:
    calls: List[Tuple[str, Dict[str, Any]]] = []

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *_a: Any) -> None:
            return

        def do_POST(self) -> None:
            if self.headers.get("x-antigravity-csrf-token") != token:
                self.send_response(401)
                return self.end_headers()
            body = json.loads(
                self.rfile.read(int(self.headers.get("Content-Length") or "0")).decode() or "{}"
            )
            method = self.path.rsplit("/", 1)[-1]
            calls.append((method, body))
            if redirect_method and method == redirect_method:
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:1/blocked")
                return self.end_headers()
            status, payload = _dispatch_ls_rpc(method, body, pages, details)
            self.send_response(status)
            if payload is None:
                return self.end_headers()
            raw = json.dumps(payload).encode("utf-8")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"127.0.0.1:{srv.server_port}", calls


def _write_old(path: Path, data: bytes, age_days: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    ts = time.time() - age_days * 86400.0
    os.utime(path, (ts, ts))


def test_janitor_chat_timestamps_pbtxt_and_cache(tmp_path: Path) -> None:
    """Covers _parse_ts, _ls_post method guard, pbtxt scan, and archived cache I/O."""
    pts = ca._parse_ts
    got_ts = (pts(1_700_000_000_000_000_000), pts(1_700_000_000_000), pts(1_700_000_000), pts(True))
    assert got_ts == (1_700_000_000.0, 1_700_000_000.0, 1_700_000_000.0, 0.0)
    assert pts("2026-01-01T00:00:00") > 0.0
    with pytest.raises(ValueError, match="Invalid LS method"):
        ca._ls_post("127.0.0.1:9", "t", "bad/method", {})

    c_pb, c_cache = str(uuid.uuid4()), str(uuid.uuid4())
    ag = tmp_path / "ag"
    ann = ag / "annotations"
    ann.mkdir(parents=True)
    (ann / f"{c_pb}.pbtxt").write_text("archived: true\n", encoding="utf-8")
    (ann / f"{c_cache}.pbtxt").write_text("archived: false\n", encoding="utf-8")
    (ann / "bad-name.pbtxt").write_text("archived: true\n", encoding="utf-8")
    (ann / f"{uuid.uuid4()}.pbtxt").write_bytes(b"a" * 70000)
    assert ca._read_pbtxt_archived_cids(ag) == {c_pb}
    assert ca._read_pbtxt_archived_cids(tmp_path / "no") == set()

    cache_p, bad_c = tmp_path / "c.json", tmp_path / "bad.json"
    bad_c.write_text("{corrupt", encoding="utf-8")
    ca._save_archived_cache(cache_p, {c_cache})
    res_p = ca._resolve_archived_cache_path
    assert (ca._load_archived_cache(cache_p), ca._load_archived_cache(bad_c)) == ({c_cache}, set())
    assert res_p(ag, ag, archived_cache_path=cache_p) == cache_p
    assert res_p(ag, ag, local_appdata_root=tmp_path).parent == tmp_path
    assert res_p(None, ag).name == "janitor_archived_cache.json"


def test_janitor_chat_archival_pagination_redirect_and_budget(tmp_path: Path) -> None:
    """Covers paginated ListConversations, dry-run/apply, redirect block, and budget defer."""
    c_pb, c_cache = str(uuid.uuid4()), str(uuid.uuid4())
    c_arch, c_elig = str(uuid.uuid4()), str(uuid.uuid4())
    ag = tmp_path / "ag_pg"
    (ag / "annotations").mkdir(parents=True)
    (ag / "annotations" / f"{c_pb}.pbtxt").write_text("archived: true\n", encoding="utf-8")
    cache_p = tmp_path / "cache_pg.json"
    ca._save_archived_cache(cache_p, {c_cache})

    pages = [
        [{"id": c_pb, "annotations": {}}, {"id": c_cache, "annotations": {}}],
        [{"id": c_arch, "annotations": {}}, {"id": c_elig, "annotations": {}}],
    ]
    details = {
        c_arch: {"id": c_arch, "annotations": {"archived": True}, "state": {}},
        c_elig: {"id": c_elig, "annotations": {}, "state": {"updateTime": "2020-01-01T00:00:00Z"}},
    }
    srv, addr, calls = _start_ls_server(pages, details, token="tok_pg")
    try:
        env = {"ANTIGRAVITY_LS_ADDRESS": addr, "ANTIGRAVITY_CSRF_TOKEN": "tok_pg"}
        dry = ca.run_chat_archival(ag_dir=ag, archived_cache_path=cache_p, env=env)
        app = ca.run_chat_archival(
            ag_dir=ag, apply_archive=True, archived_cache_path=cache_p, env=env
        )
    finally:
        srv.shutdown()

    assert dry["chat_status"] == "OK" and len(dry["eligible"]) == 1 and dry["archived"] == []
    assert (dry["pbtxt_pre_filtered"], dry["cache_pre_filtered"]) == (1, 1)
    assert dry["skipped"][c_arch] == "ALREADY_ARCHIVED" and app["archived"] == [c_elig]
    assert {c_pb, c_cache, c_arch, c_elig} <= ca._load_archived_cache(cache_p)
    assert any(m == "ListConversations" and b.get("pageToken") == "1" for m, b in calls)

    srv_r, addr_r, _ = _start_ls_server([], {}, token="tok_r", redirect_method="ListConversations")
    try:
        env_r = {"ANTIGRAVITY_LS_ADDRESS": addr_r, "ANTIGRAVITY_CSRF_TOKEN": "tok_r"}
        deg = ca.run_chat_archival(ag_dir=ag, env=env_r)
    finally:
        srv_r.shutdown()
    assert deg["chat_status"] == "DEGRADED_LS_UNAVAILABLE"

    dead = time.perf_counter() - 1.0
    ctx = ca._ChatArchivalCtx(
        "http://127.0.0.1:9", "t", "", "", time.time(), 0.0, False, dead, {}, {}
    )
    res_b: Dict[str, Any] = {"eligible": [], "archived": [], "skipped": {}}
    ca._process_single_chat_candidate(ctx, c_elig, res_b, set())
    assert res_b["skipped"][c_elig] == "TIME_BUDGET_DEFERRED"


def test_janitor_cabina_roots_sweep_stale_artifacts_and_external(tmp_path: Path) -> None:
    """Covers Cabina scan roots, sibling cabina_sweep.py, stale classification, ADS & external."""
    ws = tmp_path / "ws"
    hub, cab, app_a, ref_b = ws / "NK_Hub", ws / "NK_Cabina", ws / "AppA", ws / "RefB"
    arch_d = ws / "_Archivio_Progetti" / "OldProj"
    for d in (hub, cab, app_a, ref_b, arch_d):
        d.mkdir(parents=True)

    cab_doc = {
        "repos": [{"path": "../AppA"}, "bad"],
        "non_git_refs": [{"path": "../RefB"}, {"path": "../Missing"}],
    }
    cab_j = cab / "cabina.json"
    cab_j.write_text(json.dumps(cab_doc), encoding="utf-8")
    sweep_in = {"l2_proposals": [{"repo_path": str(app_a)}]}
    assert ca._collect_cabina_scan_roots(hub, sweep_in, cab_j) == [app_a.resolve(), ref_b.resolve()]

    bad_sw = tmp_path / "bad_sw.json"
    bad_sw.write_text("{corrupt", encoding="utf-8")
    good_sw = tmp_path / "good_sw.json"
    good_sw.write_text(json.dumps({"clean": True, "l2_proposals": []}), encoding="utf-8")
    assert jan._load_cabina_sweep_data(hub, good_sw)["clean"] is True
    assert "sweep_json_error:" in jan._load_cabina_sweep_data(hub, bad_sw)["error"]
    assert jan._load_cabina_sweep_data(hub)["sweep_available"] is False

    for rel, raw in (
        ("__init__.py", b""),
        ("used_mod.py", b"A = 1\n"),
        ("helper_x.py", b"B = 2\n"),
        ("main.py", b"import used_mod\nfrom pkg.helper_x import B\n"),
        ("dead_script.py", b"C = 3\n"),
        ("kept.log", b"log\n"),
        ("README.md", b"See kept.log\n"),
        ("orphan.jsonl", b"{}\n"),
    ):
        _write_old(app_a / rel, raw, 45.0)
    _write_old(arch_d / "protected.py", b"P = 1\n", 45.0)

    cands, skipped = ca.scan_stale_app_artifacts(
        hub, sweep_data={}, allowlist=ca.DEFAULT_ALLOWLIST, scan_dirs=[app_a, arch_d]
    )
    exp = {
        "dead_script.py": "zero_import_py",
        "main.py": "zero_import_py",
        "orphan.jsonl": "unreferenced_log",
    }
    assert {Path(c["path"]).name: c["kind"] for c in cands} == exp and skipped == []

    idx = ca._AppRootIndex(set(), (), time.time(), set(), "")
    _, ads_skip = ca._classify_stale_candidate(Path("C:/tmp/file.py:stream"), idx)
    assert ads_skip is not None and ads_skip["reason"] == "SKIPPED_ADS"

    ext_d = tmp_path / "ext_assets"
    (ext_d / ".git").mkdir(parents=True)
    (ext_d / ".git" / "config").write_text("ignored", encoding="utf-8")
    (ext_d / "keep.txt").write_text("ok", encoding="utf-8")
    rep = ca.inspect_external_assets_report_only([ext_d])
    assert rep == [{"path": str(ext_d), "kind": "dir", "file_count": 1, "action": "REPORT_ONLY"}]


def test_janitor_localappdata_gc_branches(tmp_path: Path) -> None:
    """Covers localappdata GC dry-run/real, m1_test, cache, orphan grants, commit_train & queues."""
    miss = qgc.gc_localappdata_nk_hub(local_appdata_root=tmp_path / "missing_la", dry_run=False)
    assert miss["m1_test_removed"] == []

    la = tmp_path / "la" / "nk_hub"
    dirs = ("m1_test_old", "m1_test_fresh", "evidence_cache/old_dir", "commit_train/fresh_ct")
    for rel in (*dirs, "queues/bad_q"):
        (la / rel).mkdir(parents=True)
    for rel, raw, age in (
        ("evidence_cache/old.json", b"{}", 3.0),
        ("evidence_cache/secret.key", b"k", 3.0),
        ("grants/orphan_g/g.json", b'{"expires_at": 1}', 10.0),
        ("grants/corrupt_g/bad.json", b"{bad", 0.01),
        ("commit_train/old_ct/c.json", b"{}", 10.0),
        ("queues/bad_q/active_queue.json", b"{bad", 10.0),
    ):
        _write_old(la / rel, raw, age)
    (la / "evidence_cache" / "fresh.json").write_text("{}", encoding="utf-8")
    old_ts = time.time() - 10 * 86400.0
    for rel in ("m1_test_old", "evidence_cache/old_dir", "grants/orphan_g", "commit_train/old_ct"):
        os.utime(la / rel, (old_ts, old_ts))
    os.utime(la / "queues" / "bad_q", (old_ts, old_ts))

    gc_fn = qgc.gc_localappdata_nk_hub
    dry_gc = gc_fn(local_appdata_root=la, dry_run=True, protected_repo_hashes={"corrupt_g"})
    real_gc = gc_fn(local_appdata_root=la, dry_run=False, protected_repo_hashes={"corrupt_g"})
    assert (
        "m1_test_old" in dry_gc["m1_test_removed"] and "m1_test_old" in real_gc["m1_test_removed"]
    )
    assert not (la / "m1_test_old").exists() and (la / "m1_test_fresh").is_dir()
    assert (la / "evidence_cache" / "secret.key").is_file() and (la / "queues" / "bad_q").is_dir()
    orph = set(real_gc["orphan_state_dirs_removed"])
    assert {"grants/orphan_g", "commit_train/old_ct"} <= orph
    assert any("corrupt_g" in s for s in real_gc["skipped_locked"])


def test_janitor_quarantine_restore_purge_and_full_cycle(tmp_path: Path) -> None:
    """Covers forbidden restore targets, ADS/escape errors, purge night guards, and full cycle."""
    forb_fn = qgc._is_forbidden_restore_target
    forb_got = (
        forb_fn(Path("C:/x/.agents/rules/a.md")),
        forb_fn(Path("C:/x/DECISIONS.md")),
        forb_fn(Path("C:/x/.env")),
        forb_fn(Path("C:/x/.env.local")),
        forb_fn(Path("C:/x/.env.example")),
        forb_fn(Path("C:/x/app/safe.py")),
    )
    assert forb_got == (True, True, True, True, False, False)

    q_root = tmp_path / "q_ops"
    gone = [{"path": str(tmp_path / "gone.py"), "size_bytes": 1, "kind": "zero_import_py"}]
    _, _, moved, skipped = qgc._apply_quarantine(gone, q_root)
    assert moved == [] and skipped[0]["reason"] == "SKIPPED_MISSING_OR_REPARSE"

    for bad_id in ("", "../esc", "a/b", "id:ads"):
        with pytest.raises(ValueError):
            qgc.restore_quarantine(bad_id, q_root)

    b_ads, b_esc = q_root / "b_ads", q_root / "b_esc"
    (b_ads / "payload").mkdir(parents=True)
    (b_esc / "payload").mkdir(parents=True)
    ads_it = {"src": "C:/x/a.py:s", "dst": str(b_ads / "payload/x"), "sha256": "0" * 64}
    (b_ads / "restore_manifest.json").write_text(json.dumps({"items": [ads_it]}), encoding="utf-8")
    out_p = tmp_path / "outside.py"
    out_p.write_bytes(b"X=1\n")
    sha_x = hashlib.sha256(b"X=1\n").hexdigest()
    esc_it = {"src": str(tmp_path / "t.py"), "dst": str(out_p), "sha256": sha_x}
    (b_esc / "restore_manifest.json").write_text(json.dumps({"items": [esc_it]}), encoding="utf-8")
    err_ads = qgc.restore_quarantine("b_ads", q_root)["error"]
    err_esc = qgc.restore_quarantine("b_esc", q_root)["error"]
    assert "ADS" in err_ads and "Invalid quarantine item path" in err_esc

    pq = qgc.purge_quarantine
    rc_w = pq(q_root, confirm=True, env={"NK_NIGHT_WORKER_ROLE": "night_worker"})[1]
    rc_s = pq(q_root, confirm=True, env={"NK_NIGHT_MAX_CHILD_SPAWNS": "0"})[1]
    empty_p, _ = pq(tmp_path / "no_q", confirm=True, env={})
    assert (rc_w, rc_s, empty_p["purged_ids"]) == (2, 2, [])

    hub, la = tmp_path / "hub_full", tmp_path / "la_cycle"
    (hub / "nk_tracking").mkdir(parents=True)
    la.mkdir()
    stamp = json.dumps({"ts": time.time() - 80 * 3600.0})
    (hub / "nk_tracking" / "hygiene_stamp.json").write_text(stamp, encoding="utf-8")
    ext_f = tmp_path / "crm.db"
    ext_f.write_bytes(b"db")
    cyc = jan.run_janitor_cycle(
        hub,
        local_appdata_root=la,
        antigravity_dir=tmp_path / "no_ag",
        app_scan_dirs=[],
        external_paths=[ext_f],
        temp_root=tmp_path / "tmp_gc",
        env={},
    )
    due = jan.is_hygiene_due(hub, min_interval_hours=72.0)["due"]
    assert (
        due,
        cyc["status"],
        cyc["localappdata_gc"]["root"],
        len(cyc["external_assets_report_only"]),
    ) == (True, "DRY_RUN", str(la), 1)


def test_qbm_v5_diff_coverage_and_jitter() -> None:
    """Covers v5 diff coverage pass/fail/missing/non-finite and cross-OS jitter."""
    jit = reb._effective_coverage_jitter_pct
    assert jit("posix", current_os="nt") == reb.CROSS_OS_COVERAGE_JITTER_TOLERANCE_PCT
    assert jit("nt", current_os="nt") == reb.COVERAGE_JITTER_TOLERANCE_PCT
    assert jit(None, current_os="nt") == reb.COVERAGE_JITTER_TOLERANCE_PCT

    ev5 = reb._eval_v5_diff_coverage_bounds
    assert ev5({}, {}) == []
    assert ev5({}, {"diff_line_coverage_pct": 85.0, "diff_branch_coverage_pct": 76.0}) == []
    low = ev5({}, {"diff_line_coverage_pct": 70.0, "diff_branch_coverage_pct": 50.0})
    miss = ev5({"diff_line_coverage_pct": {"value": 85.0}}, {"diff_branch_coverage_pct": None})
    nf = ev5({}, {"diff_line_coverage_pct": float("nan")})
    assert {r["metric"] for r in low} == {"diff_line_coverage_pct", "diff_branch_coverage_pct"}
    assert {r["error_code"] for r in miss} == {"MISSING_REQUIRED_METRIC"}
    assert nf[0]["error_code"] == "NON_FINITE_METRIC"
    assert ev5({}, {"diff_line_coverage_pct": None}, profile="external_app") == []


def test_qbm_duration_and_monkeypatch_bounds() -> None:
    """Covers duration ceilings, coverage duration, and monkeypatch density bounds."""
    ec = reb._effective_duration_ceil
    cl = reb._clamp_lean_duration_bound
    rpb = reb._resolve_pytest_duration_bound
    assert (ec(True, "4.1"), ec(True, "4.2"), ec(False, "5.0")) == (25.0, 60.0, 60.0)
    assert (cl(25.0, 60.0, "4.2"), cl(80.0, 60.0, "4.2")) == (60.0, 60.0)
    assert rpb(15.0, 10.0, {}, duration_ceiling_s=45.0) == 45.0
    assert rpb(10.0, 10.0, {}, schema_v4_lean=False, schema_version=3) == 25.0
    assert reb._resolve_cov_duration_bound(40.0, 90.0) == 90.0

    ecd, emp = reb._eval_coverage_duration_bound, reb._eval_monkeypatch_density_bound
    assert ecd({}) == [] and ecd({"pytest_coverage_duration_s": 30.0}) == []
    assert ecd({"pytest_coverage_duration_s": float("inf")})[0]["error_code"] == "NON_FINITE_METRIC"
    assert len(ecd({"pytest_coverage_duration_s": 99.0})) == 1
    assert len(ecd({"pytest_coverage_duration_s": -1.0})) == 1
    assert emp({"monkeypatch_density": 0.9}, schema_version=3) == []
    assert emp({"monkeypatch_density": 0.9}, profile="external_app", schema_version="4.2") == []
    mp_nf = emp({"monkeypatch_density": float("nan")}, schema_version="4.2")
    assert mp_nf[0]["error_code"] == "NON_FINITE_METRIC"
    assert len(emp({"monkeypatch_density": -0.1}, schema_version="4.2")) == 1


def test_qbm_bounded_grid_and_per_grid_bounds() -> None:
    """Covers v3/v4/v5 bounded grid count resolution, passing rate checks, and per-grid caps."""
    rgb = reb._resolve_grid_count_bounds
    cases = (
        ((35, False, "hub_lean", "5.0"), (1, 100000)),
        ((0, False, "external_app", 4), (0, 100000)),
        ((5, False, "external_app", 4), (1, 100000)),
        ((35, True, "hub_lean", "4.1"), (120, 500)),
        ((35, True, "hub_lean", "4.2"), (120, 1050)),
        ((35, True, "hub_lean", "4.3"), (120, 100000)),
        ((35, False, "hub_lean", 3), (35, 1050)),
    )
    assert [rgb(a, b, profile=p, schema_version=sv) for (a, b, p, sv), _ in cases] == [
        e for _, e in cases
    ]

    ok = {"pass_rate_pct": 100.0, "failed_tests": 0, "tests_skipped": 0, "pytest_duration_s": 10.0}
    ev3 = rh._eval_v3_or_bounded_grid
    ok_oob, err_oob = ev3(
        "unit_tests_total", 10, ok, True, 35, True, schema_v4_lean=True, schema_version="4.2"
    )
    assert [
        ev3("skills_audited", 5, ok, False, 35, True),
        ev3("unit_tests_total", 150, ok, True, 35, True, schema_v4_lean=True, schema_version="4.2"),
        ev3("combined_coverage_pct", 90.0, ok, True, 35, True),
    ] == [(True, None), (True, None), (False, None)]
    assert ok_oob is True and err_oob is not None and "fuori banda" in err_oob["message"]

    hpr = reb._has_passing_rate_and_zeros
    fe0 = {"unit_tests_total": 0, "pass_rate_pct": 0.0, "failed_tests": 0, "tests_skipped": 0}
    assert [
        hpr({"pass_rate_pct": 99.0}),
        hpr({"pass_rate_pct": 100.0, "failed_tests": 1}),
        hpr({"pass_rate_pct": 100.0, "pytest_duration_s": 999.0}),
        hpr(fe0, profile="external_app", min_tests_floor=0),
    ] == [False, False, False, True]

    epg = reb._eval_per_grid_bounds
    bad_pg = {"per_grid_counts": {"BAD": 1, "G0": float("nan"), "G1": -1, "G0_P0": 35, "G2": 160}}
    assert [
        epg({}),
        epg({"per_grid_counts": "bad"})[0]["metric"],
        len(epg(bad_pg, schema_version="4.2")),
        epg({"per_grid_counts": {"G2": 200, "G0_P0": 20}}, schema_version="4.3"),
    ] == [[], "per_grid_counts", 5, []]


def test_qbm_direction_bound_violation_and_grid_regression() -> None:
    """Covers direction resolution, floor overrides, jitter tolerance, and strict grid drop."""
    rdb = rh._resolve_reg_direction_and_bound
    _, sp0, _, er0 = rdb("x", {"value": 1, "direction": "unknown"}, 1, {})
    _, _, _, ernf = rdb("x", {"value": float("nan")}, 1, {})
    _, _, bs, _ = rdb("statement_coverage_pct", {"value": 80.0}, 85.0, {}, min_stmt_floor=92.0)
    _, _, bb, _ = rdb("true_branch_coverage_pct", {"value": 70.0}, 85.0, {}, min_branch_floor=85.0)
    _, _, bd, _ = rdb(
        "pytest_coverage_duration_s", {"value": 30.0}, 40.0, {}, duration_ceiling_s=75.0
    )
    assert sp0 is None and er0 is None and ernf is not None
    assert (ernf["error_code"], bs, bb, bd) == ("NON_FINITE_METRIC", 92.0, 85.0, 75.0)

    hi_d, lo_d = "higher_is_better", "lower_is_better"
    hi, lo, ibv = reb._DIRECTION_SPECS[hi_d], reb._DIRECTION_SPECS[lo_d], rh._is_bound_violation
    got_v = [
        ibv("combined_coverage_pct", 89.96, 90.0, hi, hi_d, 85.0, 75.0, True),
        ibv("combined_coverage_pct", 89.5, 90.0, hi, hi_d, 85.0, 75.0, True),
        ibv("statement_coverage_pct", 92.0, 92.04, hi, hi_d, 85.0, 75.0, True, min_stmt_floor=92.0),
        ibv("true_branch_coverage_pct", 84.99, 85.0, hi, hi_d, 85.0, 85.0, True),
        ibv("failed_tests", 1, 0, lo, lo_d, 85.0, 75.0, False),
    ]
    assert got_v == [False, True, False, True, True]

    egr = rh._eval_grid_or_bound_regression
    drop = egr("unit_tests_total", 90, 100, hi, 35, hi_d, True, False)
    ok_r = egr("combined_coverage_pct", 91.0, 90.0, hi, 90.0, hi_d, False, False)
    bad_r = egr("combined_coverage_pct", 80.0, 90.0, hi, 90.0, hi_d, False, False)
    assert drop is not None and "atteso >= 100" in drop["message"]
    assert ok_r is None and bad_r is not None


def test_qbm_sanitization_and_update_gates() -> None:
    """Covers pass-rate alias mirroring and legitimate update gate rejection/pass branches."""
    san, ug = rh._sanitize_and_expand_metrics, rh._validate_legitimate_update_gate
    exp_s = {"pass_rate_pct": 100.0, "unit_tests_pass_pct": 100.0}
    assert san({"pass_rate_pct": 100.0, "_recalibrated": True}) == exp_s
    assert san({"unit_tests_pass_pct": 100.0})["pass_rate_pct"] == 100.0

    bad_payloads: List[Any] = [
        "bad",
        {"x": float("nan")},
        {"total_golden_tests": 10},
        {"total_golden_tests": 100, "unit_tests_passed": 99},
        {"pass_rate_pct": 95.0},
        {"failed_tests": 1},
        {"tests_skipped": 2},
        {"pytest_duration_s": -0.5},
    ]
    assert all((r := ug(p)) is not None and r["status"] == "REJECTED" for p in bad_payloads)
    fe_z = {"total_golden_tests": 0, "unit_tests_passed": 0, "pass_rate_pct": 0.0}
    good = {"total_golden_tests": 150, "unit_tests_passed": 150, "pass_rate_pct": 100.0}
    good.update({"failed_tests": 0, "tests_skipped": 0, "pytest_duration_s": 5.0})
    assert ug(fe_z, min_floor=0) is None and ug(good) is None


def test_qbm_ratchet_down_and_regression_comparison() -> None:
    """Covers authorized ratchet-down allowed/blocked and full regression comparison."""
    ok_eff = {"total_golden_tests": 150, "unit_tests_passed": 150, "pass_rate_pct": 100.0}
    ok_eff.update({"failed_tests": 0, "tests_skipped": 0, "combined_coverage_pct": 88.0})
    ok_eff.update({"statement_coverage_pct": 90.0, "true_branch_coverage_pct": 80.0})
    ard = rh._allows_authorized_ratchet_down
    rd_res = [
        ard("skills_audited", 3.0, ok_eff),
        ard("skills_audited", float("nan"), ok_eff),
        ard("unit_tests_total", 150.0, ok_eff, min_tests_floor=120),
        ard("unit_tests_total", 50.0, ok_eff, min_tests_floor=120),
        ard("unit_tests_total", 150.0, {**ok_eff, "unit_tests_passed": 149}, min_tests_floor=120),
        ard("pytest_duration_s", 40.0, ok_eff, schema_v4_lean=True, schema_version="4.2"),
        ard("pytest_duration_s", 70.0, ok_eff, schema_v4_lean=True, schema_version="4.2"),
        ard("true_branch_coverage_pct", 78.0, ok_eff, min_branch_floor=75.0),
        ard("true_branch_coverage_pct", 70.0, ok_eff, min_branch_floor=75.0),
        ard("statement_coverage_pct", 90.0, {**ok_eff, "combined_coverage_pct": 60.0}),
        ard("unknown_metric", 1.0, ok_eff),
    ]
    assert rd_res == [True, False, True, False, False, True, False, True, False, False, False]

    def _hi(v: float) -> Dict[str, Any]:
        return {"value": v, "threshold_min": v, "direction": "higher_is_better"}

    def _lo(v: float, mx: float) -> Dict[str, Any]:
        return {"value": v, "threshold_max": mx, "direction": "lower_is_better"}

    hi_keys = (
        ("unit_tests_total", 200),
        ("unit_tests_passed", 200),
        ("unit_tests_pass_pct", 100.0),
    )
    base = {
        k: _hi(v) for k, v in (*hi_keys, ("pass_rate_pct", 100.0), ("combined_coverage_pct", 90.0))
    }
    base.update(
        {k: _lo(0, 0) for k in ("failed_tests", "tests_skipped", "sast_critical_violations")}
    )
    base["pytest_duration_s"] = _lo(12.0, 25.0)
    curr = dict(
        unit_tests_total=150,
        unit_tests_passed=150,
        unit_tests_pass_pct=100.0,
        pass_rate_pct=100.0,
        failed_tests=0,
        tests_skipped=0,
        sast_critical_violations=0,
        pytest_coverage_duration_s=20.0,
        combined_coverage_pct=89.6,
        mutation_active=True,
    )
    regs = rh._compare_metric_regressions(
        base,
        curr,
        False,
        min_tests_floor=120,
        monkeypatch_mandatory=True,
        baseline_os=("nt" if os.name == "posix" else "posix"),
        cov_only_pass=True,
    )
    reg_m = {r["metric"] for r in regs}
    assert {"diff_mutation_kill_rate", "monkeypatch_density"} <= reg_m
    assert not ({"pytest_duration_s", "combined_coverage_pct"} & reg_m)

    erg, esr = rh._eval_ratchet_or_bounded_grid, rh._eval_single_regression
    _, nf_err = erg("unit_tests_total", "bad", base, curr, False, False, 120, 85.0, 75.0)
    _, neg_err = erg("pytest_duration_s", -1.0, base, curr, False, False, 120, 85.0, 75.0)
    fe0 = {"unit_tests_total": 0, "failed_tests": 0, "tests_skipped": 0}
    assert (
        nf_err is not None and nf_err["error_code"] == "NON_FINITE_METRIC" and neg_err is not None
    )
    assert (
        esr("pass_rate_pct", 0.0, base, fe0, False, profile="external_app", min_tests_floor=0)
        is None
    )
    assert esr("combined_coverage_pct", 88.0, base, ok_eff, True, min_tests_floor=120) is None
    assert esr("combined_coverage_pct", 88.0, base, ok_eff, False, min_tests_floor=120) is not None


def test_qbm_recalibration_builder_apply_and_rejections(tmp_path: Path) -> None:
    """Covers recalibration profile floors, scalar/coverage rejections, kwargs filter & apply."""
    bl_v41, bl_ext, bl_bad = tmp_path / "v41.json", tmp_path / "ext.json", tmp_path / "bad.json"
    v41_m = {"statement_coverage_pct": {"value": 93.0}, "sast_critical_violations": {"value": 0}}
    bl_v41.write_text(
        json.dumps({"schema_version": "4.1", "project_profile": "hub_lean", "metrics": v41_m})
    )
    bl_ext.write_text(
        json.dumps({"schema_version": "4.2", "project_profile": "external_app", "metrics": {}})
    )
    bl_bad.write_text("{corrupt", encoding="utf-8")

    assert rrec._load_existing_base_metrics(str(bl_bad)) == {}
    assert rrec._resolve_recal_profile_floors_and_ceil(str(bl_ext)) == (0.0, 0.0, 60.0)
    assert rrec._resolve_recal_profile_floors_and_ceil(str(bl_v41))[2] == 25.0

    captured: List[Tuple[str, Dict[str, Any], Dict[str, Any]]] = []

    def _strict_upd(
        path: str, metrics: dict, allow_ratchet_down: bool = False, reason: str = ""
    ) -> dict:
        captured.append(
            (path, metrics, {"allow_ratchet_down": allow_ratchet_down, "reason": reason})
        )
        return {"status": "UPDATED", "verdict": "PASS"}

    rec = rh._build_and_apply_recalibration
    rejs = (
        rec(str(bl_v41), float("nan"), True, 10.0, 90.0, _strict_upd),  # type: ignore[arg-type]
        rec(str(bl_v41), 150, True, 30.0, 90.0, _strict_upd),
        rec(str(bl_v41), 150, True, 10.0, 90.0, _strict_upd, monkeypatch_density=0.9),
        rec(str(bl_v41), 150, True, 10.0, 50.0, _strict_upd),
        rec(str(bl_v41), 150, True, 10.0, 90.0, _strict_upd, true_branch_coverage_pct=40.0),
    )
    assert all(r["status"] == "REJECTED" for r in rejs)

    res_ok = rec(
        str(bl_v41),
        160,
        True,
        12.5,
        91.0,
        _strict_upd,
        statement_coverage_pct=92.5,
        true_branch_coverage_pct=86.0,
        monkeypatch_density=0.1,
        reason="split_recal",
        governance_token="tok",
        require_governance_auth=True,
        governance_already_authorized=True,
    )
    _p, m, kw = captured[0]
    exp_m = (160, 0, 92.5, False, 12.5, 0.1)
    got_m = (
        m["total_golden_tests"],
        m["sast_critical_violations"],
        m["statement_coverage_pct"],
        "true_branch_coverage_pct" in m,
        m["pytest_duration_s"],
        m["monkeypatch_density"],
    )
    assert (
        res_ok["status"] == "UPDATED"
        and got_m == exp_m
        and kw == {"allow_ratchet_down": True, "reason": "split_recal"}
    )

    def _var_upd(*_a: Any, **k: Any) -> dict:
        return {"kw": k}

    got_k = set(rrec._resolve_recal_upd_kwargs(_var_upd, True, "r", "tok", True, True))
    assert got_k == {
        "allow_ratchet_down",
        "reason",
        "governance_token",
        "require_governance_auth",
        "governance_already_authorized",
    }


def test_r1_m2_prune_state_bucket_all_branches(tmp_path: Path) -> None:
    """M2 mutation killers for quarantine_and_gc._prune_state_bucket."""
    import os
    import time
    from _internal.nk_janitor import quarantine_and_gc as qgc

    now = time.time()
    old_ts = now - 10_000.0
    cutoff = now - 3600.0
    q_root = tmp_path / "queues"
    q_root.mkdir()
    (q_root / "stray_file.txt").write_text("x", encoding="utf-8")
    prot = q_root / "prot_h12"
    prot.mkdir()
    os.utime(prot, (old_ts, old_ts))
    running = q_root / "run_h12"
    running.mkdir()
    rq = running / "active_queue.json"
    rq.write_text(json.dumps({"status": "RUNNING"}), encoding="utf-8")
    os.utime(rq, (old_ts, old_ts))
    os.utime(running, (old_ts, old_ts))
    fresh = q_root / "fresh_h12"
    fresh.mkdir()
    stale = q_root / "stale_h12"
    stale.mkdir()
    os.utime(stale, (old_ts, old_ts))
    out_dry: Dict[str, Any] = {"orphan_state_dirs_removed": [], "skipped_locked": []}
    qgc._prune_state_bucket(q_root, "queues", {"prot_h12"}, cutoff, True, out_dry)
    assert out_dry["orphan_state_dirs_removed"] == ["queues/stale_h12"] and stale.exists()
    out_real: Dict[str, Any] = {"orphan_state_dirs_removed": [], "skipped_locked": []}
    qgc._prune_state_bucket(q_root, "queues", {"prot_h12"}, cutoff, False, out_real)
    assert out_real["orphan_state_dirs_removed"] == ["queues/stale_h12"]
    assert not stale.exists() and prot.exists() and running.exists() and fresh.exists()
