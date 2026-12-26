# [ROLE]: Zero-Mock branch tests for post_commit_records, promoter_ops, and wal_manager.
"""Zero-Mock unit and branch tests for win32_2pc_engine post-commit, promoter ops, and WAL."""

from __future__ import annotations

import json
import sys
import time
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

from _internal.win32_2pc_engine import TwoPhaseCommitEngine
from _internal.win32_2pc_engine import post_commit_records as pcr
from _internal.win32_2pc_engine import promoter_ops as pops
from _internal.win32_2pc_engine import wal_manager as wm
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError, compute_crc32, compute_sha256


def test_post_commit_prune_dirs_and_stash_ref(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    deep_empty = repo / "scripts" / "tmp_sub" / "leaf"
    deep_empty.mkdir(parents=True)
    non_empty = repo / "scripts" / "keep_sub"
    non_empty.mkdir(parents=True)
    (non_empty / "f.py").write_text("x = 1\n", encoding="utf-8")

    assert pcr._is_safe_prunable_dir(repo / "scripts", repo, repo.resolve()) is False
    assert pcr._is_safe_prunable_dir(repo, repo, repo.resolve()) is False
    assert pcr._is_safe_prunable_dir(deep_empty, repo, repo.resolve()) is True

    pcr._prune_deleted_parent_dirs([deep_empty, non_empty], repo, repo.resolve())
    assert not (repo / "scripts" / "tmp_sub").exists()
    assert (repo / "scripts").is_dir()
    assert non_empty.is_dir()

    assert pcr.build_namespaced_stash_ref().startswith("nk_2pc_legacy_")
    assert pcr.build_namespaced_stash_ref("lane_a").startswith("nk_2pc_lane_a_")


def test_post_commit_git_lock_anchor_and_changelog_materialization(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    assert pcr._wait_git_index_unlocked(repo, max_wait_s=0.01) is True
    (repo / ".git" / "index.lock").write_text("lock", encoding="utf-8")
    assert pcr._wait_git_index_unlocked(repo, max_wait_s=0.0) is False

    (repo / "nk_genome").mkdir(parents=True)
    pn = repo / "nk_genome" / "PATCH_NOTES.md"
    pn.write_text(
        "---\nmilestone_anchor_id: M-2026-Q4\n---\n\n# Patch Notes\n\n"
        "## [2026-01-01] Existing\n- old\n",
        encoding="utf-8",
    )
    assert pcr._extract_anchor_from_patch_notes(pn) == "M-2026-Q4"
    assert pcr._resolve_promotion_milestone(repo, None) == "M-2026-Q4"
    assert pcr._resolve_promotion_milestone(repo, "M-CUSTOM") == "M-CUSTOM"

    ch_dir = repo / "nk_genome" / "changelog.d"
    ch_dir.mkdir()
    (ch_dir / "01_new.md").write_text("## [2026-02-01] Added\n- feat\n", encoding="utf-8")
    (ch_dir / "02_dup.md").write_text("## [2026-01-01] Existing\n- dup\n", encoding="utf-8")
    (ch_dir / "03_empty.md").write_text("   \n", encoding="utf-8")

    consumed = pcr.materialize_changelog_fragments(repo)
    assert consumed == ["01_new.md", "02_dup.md", "03_empty.md"]
    merged_txt = pn.read_text(encoding="utf-8")
    assert "## [2026-02-01] Added" in merged_txt
    assert merged_txt.index("## [2026-02-01] Added") < merged_txt.index("## [2026-01-01] Existing")
    assert pcr.materialize_changelog_fragments(repo) == []


def test_post_commit_finalize_records_and_insert_index_no_headers(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "nk_tracking").mkdir(parents=True)
    assert pcr._find_patch_notes_insert_index(["# Title\n", "> intro\n", "body\n"]) == 2
    synced = pcr._finalize_promotion_records(
        repo,
        "M-TEST-1",
        [{"relative_path": "scripts/a.py", "sha256": "a" * 64}],
        [],
        ["scripts/a.py"],
        "audit reason",
        git_sync=False,
    )
    assert synced is False
    assert (repo / "nk_tracking" / "anchor" / "session_anchor.jsonl").is_file()


def test_promoter_ops_context_result_and_tier_a_helpers(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".staging").mkdir(parents=True)
    root, real_root, stg, norm_lane, excl = pops._resolve_promote_context(repo, ".staging", None)
    assert (root, stg.name, norm_lane, excl) == (repo.resolve(), ".staging", None, True)
    assert real_root.is_dir()

    online_p = tmp_path / "NK Proget" / "Online" / "repo"
    online_p.mkdir(parents=True)
    with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
        pops._assert_repo_not_readonly_online(online_p, online_p.resolve(), online_p / ".staging")

    res = pops._build_promote_result(
        "M1",
        "b1",
        [],
        ["u.py"],
        [],
        meta={
            "effective_git_sync": True,
            "overridden_paths": ["x"],
            "norm_lane": "l1",
            "cons_res": {"committed_seq": 3, "refrozen_locks": ["oracle_lock.json"]},
        },
    )
    assert res["lane_id"] == "l1"
    assert res["committed_seq"] == 3
    assert res["governance_override_recorded"] is True

    assert pops._resolve_eff_ct_key(Path("a"), Path("b"), Path("c")) == Path("a")
    assert pops._resolve_eff_ct_key(None, Path("b"), Path("c")) == Path("b")
    assert pops._resolve_eff_ct_key(None, None, Path("c")) == Path("c") / "commit_train_hmac.key"


def test_promoter_ops_apply_writes_deletes_and_quarantine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("TMP", str(tmp_path))
    repo = tmp_path / "repo"
    stg = repo / ".staging"
    (stg / "docs").mkdir(parents=True)
    (repo / "docs" / "old_dir").mkdir(parents=True)
    stg_f = stg / "docs" / "new.md"
    stg_f.write_bytes(b"# Hello\n")
    old_f = repo / "docs" / "old_dir" / "gone.md"
    old_f.write_bytes(b"bye\n")

    engine = TwoPhaseCommitEngine()
    engine.wal.repo_root = repo.resolve()
    committed, deleted = pops._apply_fs_writes_under_seqlock(
        engine,
        repo.resolve(),
        repo.resolve(),
        [
            (
                stg_f,
                Path("docs/new.md"),
                repo / "docs" / "new.md",
                b"# Hello\n",
                compute_sha256(b"# Hello\n"),
            )
        ],
        [("docs/old_dir/gone.md", old_f)],
        lambda: None,
        seqlock_opts={"use_seqlock": False},
    )
    assert len(committed) == 1
    assert deleted == ["docs/old_dir/gone.md"]
    assert not old_f.exists()

    # Quarantine staging moves remaining files to TEMP and creates .gitkeep
    q_res = pops.quarantine_staging(repo)
    assert q_res["passed"] is True
    assert q_res["quarantined_count"] == 1
    assert (stg / ".gitkeep").is_file()

    q_empty = pops.quarantine_staging(tmp_path / "fresh_repo")
    assert q_empty["quarantined_count"] == 0


def test_promoter_ops_sandbox_required_and_subdirs_guards(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    stg = repo / ".staging"
    (stg / "docs").mkdir(parents=True)
    doc_f = stg / "docs" / "guide.md"
    doc_f.write_text("hi", encoding="utf-8")
    del_man = stg / ".deleted_files.json"

    assert pops._is_broker_tier_a_only_batch(repo, stg, [doc_f], del_man) is True
    assert (
        pops._resolve_eff_sandbox_required(
            repo,
            stg,
            [doc_f],
            del_man,
            None,
            attested_tier_b=True,
            precomputed_tier_result={"effective_tier": "TIER_A"},
        )
        is False
    )
    assert (
        pops._resolve_eff_sandbox_required(repo, stg, [doc_f], del_man, None, attested_tier_b=True)
        is False
    )
    with pytest.raises(FileNotFoundError):
        pops._assert_subdirs_and_staging_ready(repo, None, None, tmp_path / "missing_stg")

    # _prepare_preswap_co_swapped_locks noop when post_commit_consolidate is False
    lw, lnames, targets = pops._prepare_preswap_co_swapped_locks(
        repo, [("docs/guide.md", repo / "docs" / "guide.md")], [], [], lock_opts={}
    )
    assert (lw, lnames, len(targets)) == ([], [], 1)


def test_wal_manager_write_update_purge_and_temp_bucket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_WAL_IN_TEMP", "1")
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    tgt = repo / "scripts" / "t.py"
    stg = tmp_path / "t.stg"
    stg.write_bytes(b"v1")

    mgr = wm.WriteAheadLogManager(repo_root=repo)
    assert len(wm.wal_bucket_hash(repo)) == 12
    wp = mgr.write_wal(
        "tx1", tgt, stg, compute_sha256(b"v1"), compute_crc32(b"v1"), state="PREPARED"
    )
    assert wp.is_file()
    mgr.update_wal_state(tgt, "tx1", "COMMITTED")
    assert json.loads(wp.read_text(encoding="utf-8"))["state"] == "COMMITTED"
    mgr.update_wal_state(tgt, "tx_missing", "ABORTED")
    mgr.purge_wal(tgt, "tx1")
    assert not wp.exists()

    # Local .wal mode when NK_WAL_IN_TEMP=0
    monkeypatch.setenv("NK_WAL_IN_TEMP", "0")
    local_mgr = wm.WriteAheadLogManager()
    lwp = local_mgr.get_wal_path(tgt, "tx_loc")
    assert lwp.parent == tgt.parent / ".wal"


def test_wal_manager_recover_replay_abort_active_and_corrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    wal_dir = repo / ".wal"
    wal_dir.mkdir()
    mgr = wm.WriteAheadLogManager(wal_dir=wal_dir, repo_root=repo)

    # 1. COMMITTED replay
    t_commit = repo / "scripts" / "c.py"
    s_commit = tmp_path / "c.stg"
    s_commit.write_bytes(b"replayed_data")
    mgr.write_wal(
        "tx_c",
        t_commit,
        s_commit,
        compute_sha256(b"replayed_data"),
        compute_crc32(b"replayed_data"),
        state="COMMITTED",
    )
    # 2. PREPARED stale (backdated) -> ABORTED_STALE
    t_stale = repo / "scripts" / "s.py"
    s_stale = tmp_path / "s.stg"
    s_stale.write_bytes(b"stale")
    wp_stale = mgr.write_wal(
        "tx_s", t_stale, s_stale, compute_sha256(b"stale"), 0, state="PREPARED"
    )
    d_stale = json.loads(wp_stale.read_text(encoding="utf-8"))
    d_stale["timestamp_utc"] = time.time() - 999.0
    wp_stale.write_text(json.dumps(d_stale), encoding="utf-8")
    # 3. PREPARED active -> SKIPPED_ACTIVE
    t_act = repo / "scripts" / "a.py"
    mgr.write_wal("tx_a", t_act, t_act, compute_sha256(b""), 0, state="PREPARED")
    # 4. ABORTED -> PURGED_ABORTED
    t_ab = repo / "scripts" / "ab.py"
    mgr.write_wal("tx_ab", t_ab, t_ab, compute_sha256(b""), 0, state="ABORTED")
    # 5. Corrupt WAL -> QUARANTINED_CORRUPT
    (wal_dir / "bad.wal").write_text("{broken", encoding="utf-8")

    rec = mgr.recover(repo, stale_age_sec=60.0)
    actions = {r["action"] for r in rec}
    assert "REPLAYED_COMMIT" in actions
    assert "ABORTED_STALE" in actions
    assert "SKIPPED_ACTIVE" in actions
    assert "PURGED_ABORTED" in actions
    assert "QUARANTINED_CORRUPT" in actions
    assert t_commit.read_bytes() == b"replayed_data"
    assert not s_stale.exists()
