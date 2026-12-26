# [ROLE]: Zero-Mock branch tests for lane_cli_steps, nvme_mutex_wal, epistemic_firewall_wire.
"""Zero-Mock unit and branch tests for nk_common lane CLI, mutex/WAL guards, and firewall wire."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast


def _ensure_scripts_path() -> None:
    for anc in Path(__file__).resolve().parents:
        cand = anc / "scripts"
        if (cand / "_internal").is_dir():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return


_ensure_scripts_path()

from _internal.nk_common import epistemic_firewall_wire as efw
from _internal.nk_common import lane_cli_steps as lcs
from _internal.nk_common import nvme_mutex_wal as nmw


def test_lane_cli_steps_conflict_paths_and_full_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par"))
    repo = tmp_path / "repo"
    repo.mkdir()

    leg_paths = lcs.resolve_epistemic_conflict_paths(repo)
    assert len(leg_paths) == 2 and leg_paths[0].name == "epistemic_conflict_report.json"
    lane_paths = lcs.resolve_epistemic_conflict_paths(repo, "lane_z")
    assert lane_paths[0].name == "lane_lane_z.json"

    reg = lcs.run_tensor_lane_step(
        "lane-register",
        repo,
        "lane_z",
        {"owner_cid": "cid_p", "base_repo_seq": 3, "lease_ttl_sec": 300.0},
    )
    assert reg["status"] == "OK" and "claim_secret" in reg
    secret = reg["claim_secret"]

    auth = lcs.run_tensor_lane_step(
        "lane-authorize-child", repo, "lane_z", {"owner_cid": "cid_p", "child_cid": "cid_c"}
    )
    assert auth["status"] == "OK"

    claimed = lcs.run_tensor_lane_step(
        "lane-claim",
        repo,
        "lane_z",
        {"child_cid": "cid_c", "parent_cid": "cid_p"},
        stdin_secret=secret,
    )
    assert claimed["status"] == "OK"

    refreshed = lcs.run_tensor_lane_step(
        "lane-claim", repo, "lane_z", {"conv_id": "cid_p", "refresh": True, "lease_ttl_sec": 200.0}
    )
    assert refreshed["status"] == "OK"

    listed = lcs.run_tensor_lane_step("lane-list", repo, None, {})
    assert listed["count"] >= 1

    released = lcs.run_tensor_lane_step("lane-release", repo, "lane_z", {"owner_cid": "cid_p"})
    assert released["released"] is True


def test_lane_cli_steps_error_branches(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="obbligatorio"):
        lcs._require_lane_id(None, {})
    with pytest.raises(ValueError, match="booleano"):
        lcs.run_tensor_lane_step(
            "lane-register", tmp_path, "lane_bad", {"owner_cid": "c1", "base_repo_seq": True}
        )
    with pytest.raises(ValueError, match="non supportato"):
        lcs.run_tensor_lane_step("lane-unknown", tmp_path, "lane_x", {})


def test_nvme_mutex_wal_lock_order_and_canonical_names(tmp_path: Path) -> None:
    nmw.clear_win32_last_error()
    assert nmw.get_win32_last_error() >= 0
    assert nmw._strip_win_nt_prefix("\\\\?\\UNC\\srv\\share\\a") == "\\\\srv\\share\\a"
    assert nmw._strip_win_nt_prefix("\\\\?\\C:\\repo") == "C:\\repo"
    assert nmw._strip_win_nt_prefix("C:/repo") == "C:\\repo"

    batch_m = nmw.get_repo_batch_mutex_name(tmp_path)
    queue_m = f"Local\\NK_QueueLock_{nmw.repo_path_hash12(tmp_path)}"
    assert batch_m.startswith("Global\\NK_RepoBatchLock_")
    assert nmw.get_tensor_active_mutex_name(tmp_path).startswith("Local\\NK_TensorActive_")

    nmw.register_held_mutex("")
    nmw.unregister_held_mutex("")
    nmw.register_held_mutex(batch_m)
    nmw.register_held_mutex(batch_m)
    try:
        assert nmw.is_repo_batch_lock_held(tmp_path) is True
        assert batch_m in nmw.get_held_mutex_names()
        with pytest.raises(RuntimeError, match="LOCK_ORDER_VIOLATION"):
            nmw.assert_lock_order_for_mutex(queue_m)
    finally:
        nmw.unregister_held_mutex(batch_m)
        nmw.unregister_held_mutex(batch_m)

    nmw.register_held_mutex(queue_m)
    try:
        assert nmw.is_queue_lock_held(tmp_path) is True
        with pytest.raises(RuntimeError, match="LOCK_ORDER_VIOLATION"):
            nmw.assert_lock_order_for_mutex(batch_m)
    finally:
        nmw.unregister_held_mutex(queue_m)
    assert nmw.is_queue_lock_held(tmp_path) is False


def test_nvme_mutex_wal_scoped_active_wal_detection(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    temp_root = tmp_path / "tmp_wal"
    temp_root.mkdir()
    nmw._harden_posix_dir(temp_root / "nk_2pc_wal", create=True, label="test")

    dirs = nmw.get_scoped_wal_dirs(["", repo, repo], temp_root=temp_root)
    assert len(dirs) == 2
    assert nmw.has_scoped_active_wal([repo], temp_root=temp_root) is False

    bucket = temp_root / "nk_2pc_wal" / nmw.repo_wal_bucket_hash(repo)
    bucket.mkdir(parents=True)
    (bucket / "not_wal.txt").write_text("x", encoding="utf-8")
    assert nmw.has_scoped_active_wal([repo], temp_root=temp_root) is False
    (bucket / "active.wal").write_text("{}", encoding="utf-8")
    assert nmw.has_scoped_active_wal([repo], max_age_sec=60.0, temp_root=temp_root) is True


def _build_signed_v2_wire(mode: str, extra_payload: dict[str, object]) -> str:
    env_obj: dict[str, object] = {
        "schema_version": "2.0.0",
        "handoff_id": "H-001",
        "state_sha256": "a" * 64,
        "external_live_calls_prohibited": True,
        "manifest": {"timestamp": "2026-01-01T00:00:00Z", "handoff_type": mode},
        "payload": {
            "handoff_mode": mode,
            "ecosystem_repos": [
                {
                    "repo_id": "nk_hub",
                    "repo_root": "C:/Antigravity/NK_Hub",
                    "state_sha256": "b" * 64,
                }
            ],
            **extra_payload,
        },
    }
    env_obj["envelope_sha256"] = efw.compute_envelope_sha256_stdlib(env_obj)
    start = (
        efw.HANDOFF_V2_START_PASSIVE if mode == "PASSIVE_STANDBY" else efw.HANDOFF_V2_START_ACTIVE
    )
    end = efw.HANDOFF_V2_END_PASSIVE if mode == "PASSIVE_STANDBY" else efw.HANDOFF_V2_END_ACTIVE
    return f"{start}\n# [NK-HANDOFF-V2] Mode: {mode}\n```json\n{json.dumps(env_obj)}\n```\n{end}"


def test_epistemic_firewall_wire_v2_passive_active_and_rejects() -> None:
    passive = _build_signed_v2_wire("PASSIVE_STANDBY", {"transcript_raw_jsonl_included": False})
    parsed_p = efw.parse_verified_handoff_v2_wire("\ufeff" + passive)
    assert parsed_p is not None and parsed_p["handoff_id"] == "H-001"

    active = _build_signed_v2_wire(
        "ACTIVE_CONTINUATION",
        {
            "failed_reasoning_included": False,
            "active_brief_id": "IB-20260101-ABC123",
            "requirements": ["R1"],
        },
    )
    assert efw.parse_verified_handoff_v2_wire(active) is not None

    assert efw.parse_verified_handoff_v2_wire("") is None
    assert efw.parse_verified_handoff_v2_wire(passive + " extra") is None
    assert efw.parse_verified_handoff_v2_wire(passive.replace("H-001", "H-999")) is None
    assert efw._validate_ecosystem_repo_entries([]) is False
    assert efw._validate_ecosystem_repo_entries(["bad"]) is False
    assert (
        efw._validate_ecosystem_repo_entries(
            [{"repo_id": "x", "repo_root": "/", "state_sha256": "zz"}]
        )
        is False
    )
    with pytest.raises(ValueError, match="Non-standard"):
        efw._strict_json_loads('{"x": NaN}')


def test_epistemic_firewall_wire_t12_framing_and_fences() -> None:
    blocks, unclosed, outside = efw.scan_fences_strict("out\n~~~log\nline1\n~~~\n```py\nunclosed")
    assert (len(blocks), unclosed, outside) == (2, True, ["out"])

    sha = "c" * 64
    t12_ok = (
        f"{efw.T12_HEADER_PREFIX}\nModalita: PASSIVE\n{efw.T12_START}\n"
        f'### 1. Summary ({sha})\n```json\n{{"ok": 1}}\n```\n{efw.T12_END}'
    )
    assert efw.check_legacy_t12_framing(t12_ok) == (True, "HAS_SHA")
    assert efw.is_sealed_t12_json_capsule(t12_ok) is True
    strict_l, neut_l = efw.extract_t12_scan_lines(t12_ok)
    assert any("### 1." in ln for ln in strict_l) and neut_l == []

    t12_jsonl = f'{efw.T12_START}\n### 1. Log\n```json\n{{"a": 1}}\n{{"b": 2}}\n```\n{efw.T12_END}'
    assert efw.check_legacy_t12_framing(t12_jsonl) == (True, "PROVENANCE_UNVERIFIED")
    assert efw.is_sealed_t12_json_capsule(t12_jsonl) is True

    t12_neutral = f"{efw.T12_START}\n### 1. Text\n```txt\nhello\n```\n{efw.T12_END}"
    _, neut2 = efw.extract_t12_scan_lines(t12_neutral)
    assert neut2 == ["hello"]

    assert efw.check_legacy_t12_framing("bad")[1] == "INVALID_T12_ANCHORS"
    assert (
        efw.check_legacy_t12_framing(f"{efw.T12_START}\n### 1.\n{efw.T12_END} tail")[1]
        == "T12_END_NOT_AT_EOF"
    )
    assert (
        efw.check_legacy_t12_framing(f"bad header\n{efw.T12_START}\n### 1.\n{efw.T12_END}")[1]
        == "INVALID_T12_HEADER"
    )
    assert (
        efw.check_legacy_t12_framing(f"{efw.T12_START}\nno sec\n{efw.T12_END}")[1]
        == "MISSING_SECTION_1"
    )
