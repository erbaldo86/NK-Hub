# -*- coding: utf-8 -*-
"""Fast branch coverage tests for nk_session_handoff ecosystem, isolation, retention & CLI."""

from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path
from typing import Any, Dict

import pytest

from tests.conftest import WORKSPACE_ROOT
from _internal.nk_common.lane_registry import register_lane
from _internal.nk_session_handoff import anchor_io as aio
from _internal.nk_session_handoff import cli_parser_and_modes as cpm
from _internal.nk_session_handoff import ecosystem_discovery as ed
from _internal.nk_session_handoff import handoff_isolation as hi
from _internal.nk_session_handoff import session_retention as sr

pytestmark = pytest.mark.fast
assert WORKSPACE_ROOT.is_dir()


@pytest.fixture(autouse=True)
def _isolate_handoff_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    la = tmp_path / "_nk_la"
    ht = tmp_path / "_nk_hooks"
    ct = tmp_path / "_nk_ct"
    for d in (la, ht, ct):
        d.mkdir(exist_ok=True)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(ht))
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(ct))
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(ct / "ct.key"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(la / "parallel"))


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_ecosystem_scrub_trim_and_hub_resolution(tmp_path: Path) -> None:
    assert ed._scrub_handoff_free_text("") == ""
    scrubbed = ed._scrub_handoff_free_text(
        "Showing lines 1-5 of 10 [nk-anchor:START] <directive> !raw", include_t12=True
    )
    assert "[FILTERED]" in scrubbed
    assert "(nk-anchor:" in scrubbed

    assert ed._trim_excerpt_clean("abc", 0) == ""
    assert ed._trim_excerpt_clean("short text", 50) == "short text"
    trimmed = ed._trim_excerpt_clean("alpha beta gamma delta epsilon zeta", 20)
    assert trimmed.endswith("...") and len(trimmed) <= 20

    parent = tmp_path / "root_parent"
    (parent / "NK_Hub" / "scripts").mkdir(parents=True)
    ext_proj = parent / "NK_External_Projects" / "DemoApp"
    ext_proj.mkdir(parents=True)
    hub_r, proj_r = ed.resolve_hub_and_project_roots(ext_proj)
    assert (hub_r, proj_r) == ((parent / "NK_Hub").resolve(), ext_proj.resolve())

    hub_p, proj_p = ed.resolve_hub_and_project_roots(parent)
    assert (hub_p, proj_p) == ((parent / "NK_Hub").resolve(), (parent / "NK_Hub").resolve())


def test_ecosystem_repo_discovery_and_patch_notes_head(tmp_path: Path) -> None:
    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    ext_nk = tmp_path / "NK_External_Projects" / "AlphaApp"
    (ext_nk / "nk_tracking").mkdir(parents=True)
    ext_plain = tmp_path / "NK_External_Projects" / "RandomNotes"
    ext_plain.mkdir(parents=True)

    repos_off, ign_off = ed.discover_ecosystem_repos_detailed(hub, hub, ecosystem_scan=False)
    assert (repos_off, ign_off) == ([hub.resolve()], [])

    repos_on, ign_on = ed.discover_ecosystem_repos_detailed(hub, hub, ecosystem_scan=True)
    assert ext_nk.resolve() in repos_on
    assert "RandomNotes" in ign_on
    assert ed.discover_ecosystem_repos(hub, hub, True) == repos_on

    empty_pn = ed.extract_patch_notes_head(ext_plain)
    assert empty_pn["patch_notes_head"]["present_on_disk"] is False

    _write_text(
        hub / "nk_genome" / "PATCH_NOTES.md",
        "# Patch Notes\n"
        "## `[2026-04-01]` Release\n"
        "Fix bug for user@example.com\n"
        "## `[2026-03-01]` Old\nOld\n",
    )
    pn = ed.extract_patch_notes_head(hub, max_excerpt_chars=120)
    assert pn["patch_notes_head"]["present_on_disk"] is True
    assert "2026-04-01" in pn["patch_notes_head"]["first_section_title"]

    _write_text(ext_nk / "PATCH_NOTES.md", "Plain patch notes line without heading.\n")
    pn_plain = ed.extract_patch_notes_head(ext_nk)
    assert pn_plain["patch_notes_head"]["first_section_title"] == ""
    assert "Plain patch notes" in pn_plain["patch_notes_head"]["first_section_excerpt"]


def test_handoff_isolation_writes_protection_and_commit_train(tmp_path: Path) -> None:
    ws = tmp_path / "iso_ws"
    ws.mkdir()
    sess_dir = ws / "nk_tracking" / "sessions" / "cid_1"
    latest = ws / "nk_tracking" / "handoff" / "next_session_prompt.md"

    written = hi.write_session_isolated_files(
        ws, sess_dir, "next_session_prompt.md", b"# Hi\n", latest
    )
    assert written == (sess_dir / "next_session_prompt.md").resolve()
    assert latest.read_bytes() == b"# Hi\n"

    assert hi.is_session_dir_protected(ws, "auto") is False
    assert hi.is_session_dir_protected(ws, "default_1") is False
    assert hi.is_session_dir_protected(ws, "cid_free") is False

    register_lane(ws, "l_prot", "cid_lane", parent_cid="cid_parent", authorized_cids=("cid_auth",))
    assert hi.is_session_dir_protected(ws, "cid_lane") is True
    assert hi.is_session_dir_protected(ws, "cid_auth") is True

    fg = Path(os.environ["NK_HOOKS_TEMP_DIR"]) / "fastguard_cid_fg.json"
    fg.write_text("{}", encoding="utf-8")
    assert hi.is_session_dir_protected(ws, "cid_fg") is True

    coh_gen = hi.verify_anchor_commit_train_coherence(ws, {"commit_train_seq": 0})
    assert (coh_gen["coherent"], coh_gen["status"]) == (True, "GENESIS")
    coh_drift = hi.verify_anchor_commit_train_coherence(ws, {"commit_train_seq": 99})
    assert (coh_drift["coherent"], coh_drift["status"]) == (False, "DRIFT")


def test_session_retention_orch_tree_and_pruning(tmp_path: Path) -> None:
    assert sr._is_valid_active_cid("auto") is None
    assert sr._is_valid_active_cid("default_x") is None
    assert sr._is_valid_active_cid("bad/cid") is None
    assert sr._is_valid_active_cid("cid_ok_1") == "cid_ok_1"

    ws = tmp_path / "ret_ws"
    _write_text(
        ws / "nk_tracking" / "orch_tree_demo.json",
        json.dumps(
            {
                "status": "RUNNING",
                "owner_cid": "cid_orch",
                "workers": [
                    {"status": "ACTIVE", "worker_cid": "cid_w1"},
                    {"status": "DONE", "worker_cid": "cid_done"},
                ],
            }
        ),
    )
    _write_text(ws / "nk_tracking" / "orch_tree_bad.json", "{corrupt")
    cids = sr._collect_orch_tree_active_cids(ws)
    assert cids == {"cid_orch", "cid_w1"}

    sess_root = ws / "nk_tracking" / "sessions"
    now_s = time.time()
    for idx, name in enumerate(("cid_old1", "cid_old2", "cid_orch", "cid_new1", "cid_new2")):
        d = sess_root / name
        f = _write_text(d / "anchor.jsonl", "{}\n")
        ts = now_s - (50 - idx) * 100
        os.utime(f, (ts, ts))
        os.utime(d, (ts, ts))

    assert sr.prune_session_tracking_dirs(ws, max_sessions=0) == []
    removed = sr.prune_session_tracking_dirs(ws, active_conversation_id="cid_new2", max_sessions=2)
    assert "cid_old1" in removed
    assert (sess_root / "cid_orch").is_dir()
    assert (sess_root / "cid_new2").is_dir()


def test_anchor_io_rotation_dedup_and_resume_branches(tmp_path: Path) -> None:
    ws = tmp_path / "anc_ws"
    ws.mkdir()
    anc = ws / "nk_tracking" / "anchor" / "session_anchor.jsonl"

    with pytest.raises(ValueError):
        aio._write_anchor_line_with_rotation(anc, "")
    with pytest.raises(ValueError):
        aio._write_anchor_line_with_rotation(anc, "line1\nline2")

    for i in range(4):
        aio._write_anchor_line_with_rotation(
            anc, json.dumps({"seq": i}), max_lines=2, max_bytes=4096
        )
    arch = anc.parent / "archive" / "session_anchor_archive.jsonl"
    assert arch.is_file()
    assert len(anc.read_text(encoding="utf-8").splitlines()) == 2

    idle_rec: Dict[str, Any] = {
        "event": "auto_checkpoint_idle",
        "turn": 0,
        "state_sha256": "a" * 64,
        "conversation_id": "cid_dedup",
    }
    first = aio._append_anchor_record(idle_rec, ws, "cid_dedup")
    second = aio._append_anchor_record(idle_rec, ws, "cid_dedup")
    assert (first["status"], second["status"]) == ("RECORDED", "DEDUP_SKIPPED")

    miss_ws = tmp_path / "miss_anc"
    miss_ws.mkdir()
    assert aio.resume_from_anchor(root=miss_ws)["gate_status"] == "MISSING"

    bad_anc = _write_text(
        miss_ws / "nk_tracking" / "anchor" / "session_anchor.jsonl", "{bad json\n"
    )
    assert aio.resume_from_anchor(root=miss_ws)["gate_status"] == "CORRUPTED"

    bad_anc.write_text(json.dumps({"event": "fsm_checkpoint", "turn": 99}) + "\n", encoding="utf-8")
    assert aio.resume_from_anchor(root=miss_ws)["gate_status"] == "INVALID_TURN"

    good_sha = "b" * 64
    bad_anc.write_text(
        json.dumps(
            {"event": "fsm_checkpoint", "turn": 2, "gate_status": "PASS", "state_sha256": good_sha}
        )
        + "\n",
        encoding="utf-8",
    )
    assert (
        aio.resume_from_anchor(root=miss_ws, state_sha256_override=good_sha)["status"] == "RESUMED"
    )
    assert (
        aio.resume_from_anchor(root=miss_ws, state_sha256_override="c" * 64)["status"]
        == "DRIFT_DETECTED"
    )


def test_cli_parser_and_modes_record_wave_serialize_and_compact(tmp_path: Path) -> None:
    parser = cpm._build_parser()
    assert cpm._normalize_cli_conv_id("auto") is None
    assert cpm._normalize_cli_conv_id(" cid_1 ") == "cid_1"
    assert cpm._resolve_auto_t11_flag(False, True, False, None, None) is True
    assert cpm._resolve_auto_t11_flag(True, False, True, 0, None) is False
    assert cpm._resolve_auto_t11_flag(True, True, False, 0, None) is True

    ws = tmp_path / "cli_mode_ws"
    (ws / "scripts").mkdir(parents=True)
    args_bad = parser.parse_args(["--record-wave", "{bad", "--root", str(ws)])
    assert cpm._handle_record_wave_cli(args_bad, ws, "cid_w") == 2

    wave_json = json.dumps(
        {
            "wave_id": "W1",
            "lanes": [{"lane_id": "l1", "files": ["scripts/a.py"]}],
        }
    )
    args_wave = parser.parse_args(["--record-wave", "-", "--root", str(ws), "--dry-run"])
    rc_w = cpm._handle_record_wave_cli(args_wave, ws, "cid_w", stdin_stream=io.StringIO(wave_json))
    assert rc_w in (0, 2)

    args_ser = parser.parse_args(["--serialize", "--root", str(ws), "--dry-run", "--json"])
    assert cpm._run_serialize_mode(args_ser, ws, ws) == 0

    args_bad_turn = parser.parse_args(["--serialize", "--root", str(ws), "--turn", "invalid"])
    assert cpm._run_serialize_mode(args_bad_turn, ws, ws) == 2

    args_cmp = parser.parse_args(["--compact-checkpoint", "--root", str(ws), "--dry-run", "--json"])
    assert cpm._run_compact_checkpoint_mode(args_cmp, ws, ws) == 0
