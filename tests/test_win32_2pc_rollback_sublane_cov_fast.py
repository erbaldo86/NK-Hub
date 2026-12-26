# [ROLE]: Zero-Mock branch tests for win32_2pc_engine rollback_snapshots and sublane_merge_helpers.
"""Zero-Mock unit and branch tests for rollback_snapshots and sublane_merge_helpers."""

from __future__ import annotations

import hashlib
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

from _internal.nk_common.lane_registry import register_lane
from _internal.win32_2pc_engine import rollback_snapshots as rbs
from _internal.win32_2pc_engine import sublane_merge_helpers as smh
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError, compute_crc32, compute_sha256


def _setup_snap_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_ROLLBACK_SNAPSHOTS_DIR", str(tmp_path / "snaps"))
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(tmp_path / "gov.key"))
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    return repo, tmp_path / "gov.key"


def test_rollback_validate_batch_id_and_empty_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _ = _setup_snap_env(tmp_path, monkeypatch)
    assert rbs._validate_batch_id("batch_01-a.b") == "batch_01-a.b"
    for bad_id in ("", ".", "..", "bad/id", "a" * 130):
        with pytest.raises(TwoPhaseCommitError):
            rbs._validate_batch_id(bad_id)
    assert rbs.list_rollback_snapshots(repo) == []


def test_rollback_save_list_restore_and_retention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, key_p = _setup_snap_env(tmp_path, monkeypatch)
    pre_dir = tmp_path / "pre"
    pre_dir.mkdir()
    raw = b"original_bytes_v1"
    pre_f = pre_dir / "item.pre"
    pre_f.write_bytes(raw)
    manifest = {
        "timestamp_utc": 1700000000.0,
        "entries": [
            {
                "existed_before": True,
                "preimage_file": str(pre_f),
                "preimage_rel": "preimages/item.pre",
                "preimage_sha256": compute_sha256(raw),
                "preimage_crc32": compute_crc32(raw),
                "relative_path": "scripts/x.py",
                "target_path": str(repo / "scripts" / "x.py"),
            },
            {
                "existed_before": False,
                "relative_path": "scripts/new.py",
                "target_path": str(repo / "scripts" / "new.py"),
            },
        ],
    }

    s1 = rbs.save_durable_rollback_snapshot(
        repo, "b1", manifest, pre_dir, retention=2, key_path=key_p
    )
    s2 = rbs.save_durable_rollback_snapshot(
        repo, "b2", manifest, pre_dir, retention=2, key_path=key_p
    )
    s3 = rbs.save_durable_rollback_snapshot(
        repo, "b3", manifest, pre_dir, retention=2, key_path=key_p
    )
    assert s1.name == "b1" and s2.name == "b2" and s3.name == "b3"

    listed = rbs.list_rollback_snapshots(repo)
    assert len(listed) == 2
    assert listed[0]["has_hmac"] is True

    restored_seen: list[str] = []
    res = rbs._restore_durable_rollback_snapshot_with_cb(
        repo,
        "b3",
        lambda man, sdir: restored_seen.append(f"{man['batch_id']}:{sdir.name}"),
        key_path=key_p,
    )
    assert res == {"restored": True, "batch_id": "b3", "restored_count": 2}
    assert restored_seen == ["b3:b3"]


def test_rollback_corruption_and_missing_preimage_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, key_p = _setup_snap_env(tmp_path, monkeypatch)
    pre_dir = tmp_path / "pre"
    pre_dir.mkdir()
    raw = b"hello_pre"
    pre_f = pre_dir / "a.pre"
    pre_f.write_bytes(raw)

    bad_sha_man = {
        "entries": [
            {"existed_before": True, "preimage_file": str(pre_f), "preimage_sha256": "0" * 64}
        ]
    }
    with pytest.raises(TwoPhaseCommitError, match="SHA-256"):
        rbs.save_durable_rollback_snapshot(repo, "bad_sha", bad_sha_man, pre_dir, key_path=key_p)

    miss_man = {"entries": [{"existed_before": True, "relative_path": "scripts/gone.py"}]}
    with pytest.raises(TwoPhaseCommitError, match="mancante"):
        rbs.save_durable_rollback_snapshot(repo, "miss_p", miss_man, pre_dir, key_path=key_p)

    with pytest.raises(TwoPhaseCommitError, match="assente"):
        rbs._restore_durable_rollback_snapshot_with_cb(
            repo, "nonexistent_bid", lambda _m, _d: None, key_path=key_p
        )


def test_rollback_tampered_manifest_and_preimage_verify_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, key_p = _setup_snap_env(tmp_path, monkeypatch)
    pre_dir = tmp_path / "pre"
    pre_dir.mkdir()
    raw = b"secure_payload"
    pre_f = pre_dir / "p.pre"
    pre_f.write_bytes(raw)
    man = {
        "entries": [
            {
                "existed_before": True,
                "preimage_file": str(pre_f),
                "preimage_sha256": compute_sha256(raw),
                "preimage_crc32": compute_crc32(raw),
                "target_path": str(repo / "scripts" / "ok.py"),
            }
        ]
    }
    snap_dir = rbs.save_durable_rollback_snapshot(repo, "tamp1", man, pre_dir, key_path=key_p)

    # Corrupt preimage file triggers SHA-256 mismatch
    (snap_dir / "preimages" / "p.pre").write_bytes(b"tampered")
    with pytest.raises(TwoPhaseCommitError, match="SHA-256"):
        rbs._restore_durable_rollback_snapshot_with_cb(
            repo, "tamp1", lambda _m, _d: None, key_path=key_p
        )
    # Restore bytes then corrupt manifest HMAC
    (snap_dir / "preimages" / "p.pre").write_bytes(raw)
    man_p = snap_dir / "manifest.json"
    data = json.loads(man_p.read_text(encoding="utf-8"))
    data["batch_id"] = "tampered_bid"
    man_p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="HMAC"):
        rbs._restore_durable_rollback_snapshot_with_cb(
            repo, "tamp1", lambda _m, _d: None, key_path=key_p
        )

    # Bad CRC32 check directly
    bad_crc_entry = {
        "existed_before": True,
        "preimage_rel": "preimages/p.pre",
        "preimage_sha256": compute_sha256(raw),
        "preimage_crc32": compute_crc32(raw) ^ 1,
    }
    with pytest.raises(TwoPhaseCommitError, match="CRC32"):
        rbs._verify_snapshot_preimage_entry(bad_crc_entry, snap_dir)


def test_sublane_confined_targets_and_tier_b_protections(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / "nk_genome").mkdir(parents=True)
    ckpt = repo / "nk_tracking" / "checkpoint_1.json"
    ckpt.write_text("{}", encoding="utf-8")
    pn = repo / "nk_genome" / "PATCH_NOTES.md"
    pn.write_text("## [2026-01-01] Hist\n- kept\n", encoding="utf-8")

    clean, tgt = smh._resolve_confined_repo_target(
        "scripts/mod.py", repo, repo.resolve(), check_rel_chain=True, op_label="Promozione"
    )
    assert clean == "scripts/mod.py"
    assert tgt == (repo / "scripts" / "mod.py").resolve()

    with pytest.raises(TwoPhaseCommitError, match="quality_baseline"):
        smh._assert_not_tier_b_forbidden_mutation(
            "nk_tracking/quality_baseline.json",
            repo / "nk_tracking" / "quality_baseline.json",
            is_delete=True,
        )
    with pytest.raises(TwoPhaseCommitError, match="checkpoint"):
        smh._assert_not_tier_b_forbidden_mutation(
            "nk_tracking/checkpoint_1.json", ckpt, is_delete=False
        )
    with pytest.raises(TwoPhaseCommitError, match="cancellazione storico"):
        smh._assert_not_tier_b_forbidden_mutation("nk_genome/patch_notes.md", pn, is_delete=True)
    with pytest.raises(TwoPhaseCommitError, match="header storici"):
        smh._assert_not_tier_b_forbidden_mutation(
            "nk_genome/patch_notes.md", pn, is_delete=False, stg_bytes=b"## [2026-02-01] OnlyNew\n"
        )


def test_sublane_collect_payloads_deletions_and_discovery(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    stg = repo / ".staging" / "lanes" / "p1_a"
    (stg / "scripts").mkdir(parents=True)
    f1 = stg / "scripts" / "a.py"
    f1.write_bytes(b"x = 1\n")
    (repo / ".staging" / "lanes" / "p1-b").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "other_lane").mkdir(parents=True)

    payloads = smh._collect_tier_b_payloads([f1], stg, repo, repo.resolve())
    assert len(payloads) == 1
    assert payloads[0][4] == compute_sha256(b"x = 1\n")

    dels = smh._collect_tier_b_deletions(["scripts/old.py"], repo, repo.resolve())
    assert dels[0][0] == "scripts/old.py"

    assert smh.is_sublane_of("p1_a", "p1") is True
    assert smh.is_sublane_of("p1-b", "p1") is True
    assert smh.is_sublane_of("p1", "p1") is False

    disc = smh.discover_sublanes(repo, "p1")
    assert [sid for sid, _ in disc] == ["p1-b", "p1_a"]
    explicit = smh._resolve_explicit_sublanes(repo, "p1", ["p1_a"])
    assert explicit[0][0] == "p1_a"
    with pytest.raises(ValueError, match="non e sub-lane"):
        smh._resolve_explicit_sublanes(repo, "p1", ["other_lane"])


def test_sublane_disjoint_merge_conflicts_snapshot_and_materialize(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par"))
    repo = tmp_path / "repo"
    parent_stg = repo / ".staging" / "lanes" / "p1"
    sub_a = repo / ".staging" / "lanes" / "p1_a"
    sub_b = repo / ".staging" / "lanes" / "p1_b"
    for d in (parent_stg / "scripts", sub_a / "scripts", sub_b / "scripts"):
        d.mkdir(parents=True)

    (parent_stg / "scripts" / "keep.py").write_text("k = 1\n", encoding="utf-8")
    (sub_a / "scripts" / "a.py").write_text("a = 1\n", encoding="utf-8")
    (sub_a / ".deleted_files.json").write_text('["scripts/del_a.py"]', encoding="utf-8")
    (sub_b / "scripts" / "b.py").write_text("b = 2\n", encoding="utf-8")
    (sub_b / "scripts" / "cfg.json").write_text('{"ok": true}', encoding="utf-8")

    p_stg, sources = smh._resolve_merge_sources_and_parent(
        repo, "p1", [("p1_a", sub_a), ("p1_b", sub_b)]
    )
    assert p_stg == parent_stg.resolve()
    merged_f, merged_d, conflicts = smh._detect_and_collect_disjoint_merge(repo, sources)
    assert conflicts == []
    assert merged_d == ["scripts/del_a.py"]

    tmp_merge = tmp_path / "tmp_merge"
    hashes = smh._materialize_tmp_with_hashes(repo, tmp_merge, merged_f, merged_d)
    assert smh._run_structural_merge_check(tmp_merge, "p1")["passed"] is True

    snap_dir = tmp_path / "snap_parent"
    existed = smh._snapshot_parent_staging(parent_stg, snap_dir)
    assert existed is True
    smh._materialize_parent_verified(repo, parent_stg, "p1", tmp_merge, merged_f, merged_d, hashes)
    assert (parent_stg / "scripts" / "a.py").read_text(encoding="utf-8") == "a = 1\n"
    assert (parent_stg / ".deleted_files.json").is_file()

    smh._restore_parent_staging_snapshot(parent_stg, snap_dir, existed)
    assert (parent_stg / "scripts" / "keep.py").is_file()
    assert not (parent_stg / "scripts" / "a.py").exists()


def test_sublane_conflict_detection_toctou_and_base_seq(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par"))
    repo = tmp_path / "repo"
    sub_a = repo / ".staging" / "lanes" / "p2_a"
    sub_b = repo / ".staging" / "lanes" / "p2_b"
    (sub_a / "scripts").mkdir(parents=True)
    (sub_b / "scripts").mkdir(parents=True)
    (sub_a / "scripts" / "dup.py").write_text("v1", encoding="utf-8")
    (sub_b / "scripts" / "dup.py").write_text("v2", encoding="utf-8")
    (sub_b / ".deleted_files.json").write_text('["scripts/dup.py"]', encoding="utf-8")

    _, _, conflicts = smh._detect_and_collect_disjoint_merge(
        repo, [("p2_a", sub_a), ("p2_b", sub_b)]
    )
    assert len(conflicts) >= 2

    register_lane(repo, "p2", owner_cid="c1", base_repo_seq=7)
    register_lane(repo, "p2_a", owner_cid="c1", base_repo_seq=4)
    assert smh._resolve_merge_base_seq(repo, "p2", ["p2_a"], -1) == 4
    assert smh._resolve_merge_base_seq(repo, "p2", ["p2_a"], 9) == 9
    with pytest.raises(ValueError, match="base_seq"):
        smh._resolve_merge_base_seq(repo, "p2", [], True)  # type: ignore[arg-type]

    # TOCTOU mismatch when tmp file hash differs
    tmp_m = tmp_path / "tm"
    (tmp_m / "scripts").mkdir(parents=True)
    (tmp_m / "scripts" / "dup.py").write_text("changed", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="TOCTOU"):
        smh._verify_and_write_single_parent_file(
            repo,
            tmp_m,
            tmp_path / "dst" / "dup.py",
            "scripts/dup.py",
            sub_a / "scripts" / "dup.py",
            hashlib.sha256(b"v1").hexdigest(),
        )

    smh._cleanup_after_promote(
        repo, "p2", [("p2_a", sub_a)], cleanup_sublanes=True, release_sublanes=True
    )
    assert not sub_a.exists()
