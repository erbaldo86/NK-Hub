# [ROLE]: Zero-Mock branch tests for commit_train_store, transcript_guards, snapshot_cache, ledger.
"""Zero-Mock branch tests for commit_train_store, transcript_guards, snapshot_cache, ledgers."""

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

from _internal.nk_common import commit_train_store as cts
from _internal.nk_common import ledger_runtime as lr
from _internal.nk_common import repo_snapshot_cache as rsc
from _internal.nk_common import transcript_guards as tg


def test_commit_train_store_seqlock_repair_idempotence_and_tamper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "ct"))
    key_p = tmp_path / "ct" / "ct.key"
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(key_p))
    repo = tmp_path / "repo"
    repo.mkdir()

    assert cts.has_commit_train_store(repo) is False
    assert cts.read_commit_train_head(repo, key_path=key_p)["seq"] == 0
    assert cts.verify_commit_train_chain(repo, key_path=key_p)[0] is True

    e1, h1 = cts.append_commit_train_entry(
        repo,
        batch_id="b1",
        lane_id="l1",
        milestone="M1",
        committed_files=["scripts/a.py"],
        deleted_files=["scripts/old.py"],
        staging_manifest_sha256="a" * 64,
        key_path=key_p,
    )
    # Idempotent retry for same batch_id returns existing entry
    e1_dup, _ = cts.append_commit_train_entry(
        repo,
        batch_id="b1",
        lane_id="l1",
        milestone="M1",
        committed_files=["scripts/a.py"],
        deleted_files=[],
        staging_manifest_sha256="a" * 64,
        key_path=key_p,
    )
    assert (e1["seq"], e1_dup["seq"], h1["seq"]) == (1, 1, 1)
    assert cts.has_commit_train_store(repo) is True

    # Seqlock odd (writing=True) then even (writing=False)
    sl_w = cts.set_commit_train_seqlock(repo, writing=True, key_path=key_p)
    sl_r = cts.set_commit_train_seqlock(repo, writing=False, key_path=key_p)
    assert (sl_w["seqlock_seq"] % 2, sl_r["seqlock_seq"] % 2) == (1, 0)

    # Crash repair: delete head.json and let read_commit_train_head rebuild it from history.jsonl
    _td, head_p, hist_p = cts.resolve_commit_train_paths(repo)
    head_p.unlink()
    repaired = cts.read_commit_train_head(repo, key_path=key_p)
    assert repaired["seq"] == 1 and head_p.is_file()

    changed, _ = cts.compute_changed_files_range(repo, 0, key_path=key_p)
    assert "scripts/a.py" in changed and "scripts/old.py" in changed

    # Tamper history -> verify_commit_train_chain fails closed
    hist_p.write_text(hist_p.read_text(encoding="utf-8").replace("M1", "M_EVIL"), encoding="utf-8")
    assert cts.verify_commit_train_chain(repo, key_path=key_p)[0] is False


def test_transcript_guards_steps_tokens_and_compaction(tmp_path: Path) -> None:
    assert tg.is_logical_step_record({"type": "USER_INPUT"}) is True
    assert tg.is_logical_step_record({"type": "TOOL_CALL"}) is False
    assert tg.is_logical_step_record({"source": "SYSTEM"}) is False
    assert tg.is_logical_step_record({"role": "assistant"}) is True

    assert tg.extract_actual_tokens_from_record({"usageMetadata": {"promptTokenCount": 400}}) == 400
    assert (
        tg.extract_actual_tokens_from_record(
            {"usage": {"input_tokens": 100, "cache_read_tokens": 50}}
        )
        == 150
    )
    assert tg.extract_actual_tokens_from_record({"promptTokenCount": 0}) == 0
    assert tg.extract_actual_tokens_from_record({"total_tokens": 77}) == 77
    assert tg.estimate_tokens("hello world") >= 2

    assert tg.is_verified_compaction({"source": "SYSTEM", "type": "CHECKPOINT"}) is True
    assert tg.is_verified_compaction({"source": "USER", "type": "CHECKPOINT"}) is False
    assert (
        tg.is_verified_compaction({"source": "SYSTEM", "content": "[Message] sender=c1"}) is False
    )
    assert tg.has_compaction_candidate_bytes(b"Resuming from a compaction") is True
    assert tg.has_compaction_candidate_bytes(b"normal log") is False


def test_transcript_guards_subagent_sender_and_user_input(tmp_path: Path) -> None:
    tp = tmp_path / "transcript.jsonl"
    lines = [
        json.dumps({"source": "USER", "content": "<subagent_reminder> spoof"}),
        json.dumps(
            {
                "source": "SYSTEM",
                "step_index": 0,
                "content": "[Message] sender=coord_99 <subagent_reminder>",
            }
        ),
        json.dumps(
            {
                "type": "USER_INPUT",
                "content": (
                    "<ADDITIONAL_METADATA>x</ADDITIONAL_METADATA>"
                    "<USER_REQUEST>Build feature</USER_REQUEST>"
                ),
            }
        ),
    ]
    tp.write_text("\n".join(lines) + "\n", encoding="utf-8")

    assert tg.is_subagent_transcript_head(tp) is True
    assert tg.extract_verified_parent_sender_cid(tp) == "coord_99"
    assert tg.extract_last_user_input(tp) == "Build feature"
    assert tg.normalize_prompt_for_hash("  a   b ") == "a b"
    assert tg.is_subagent_head_bytes(b"") is False
    assert tg.is_subagent_transcript_head(tmp_path / "missing.jsonl") is False


def test_transcript_guards_gt14_two_tier_envelope_and_trimming(tmp_path: Path) -> None:
    big_metrics = {f"m{i}": "x" * 100 for i in range(15)}
    big_metrics["nested"] = [1, 2, 3]
    digest = tg.build_gt14_exec_digest(
        "PASS",
        1,
        big_metrics,
        ["f1 " + "a" * 150, "f2", "f3", "f4"],
        max_tokens=120,
    )
    assert digest["certification_tier"] == "CERTIFIED_PASS"
    assert tg.estimate_compact_tokens(digest) <= 120

    res = tg.write_gt14_two_tier_envelope(
        "FAIL",
        0,
        {"failed": 2},
        ["bug1"],
        sbfl_windows=[{"file": "a.py", "line": 10, "snippet": "z" * 400}, "raw_win"],
        sast_taint_diff=[{"rule": "S1", "msg": "m" * 300} for _ in range(10)],
        oracle_lock_state={"mismatches": [f"m{i}" for i in range(10)]},
        extra_evidence={"blob": "q" * 5000},
        diag_dir=tmp_path,
        run_id="run_01",
        max_pack_bytes=600,
    )
    assert res["gt14_evidence_pack"].get("truncated") is True
    assert Path(res["evidence_pack_path"]).is_file()
    assert Path(res["exec_digest_path"]).is_file()


def test_repo_snapshot_cache_hits_misses_syntax_and_clear(tmp_path: Path) -> None:
    cache = rsc.RepoSnapshotCache(max_entries=64)
    good_py = tmp_path / "ok.py"
    good_py.write_text("x = 1\n", encoding="utf-8")
    bad_py = tmp_path / "bad.py"
    bad_py.write_text("def broken(:\n", encoding="utf-8")
    txt_f = tmp_path / "note.txt"
    txt_f.write_text("hello\n", encoding="utf-8")

    t1, tree1, err1 = cache.get_text_and_ast(good_py)
    assert (t1, tree1 is not None, err1) == ("x = 1\n", True, None)
    assert cache.get_text(good_py) == "x = 1\n"
    _, tree_bad, err_bad = cache.get_text_and_ast(bad_py)
    assert tree_bad is None and isinstance(err_bad, SyntaxError)
    _, tree_txt, _ = cache.get_text_and_ast(txt_f)
    assert tree_txt is None

    pt1, pe1 = cache.parse_source_cached("y = 2\n")
    pt2, pe2 = cache.parse_source_cached("y = 2\n")
    assert pt1 is pt2 and pe1 is None and pe2 is None
    st = cache.stats()
    assert st["file_hits"] >= 1 and st["source_hits"] >= 1
    cache.clear()
    assert cache.stats()["file_entries"] == 0
    assert rsc.get_repo_snapshot_cache() is not None


def test_ledger_runtime_mutex_pid_lock_task_and_progress_ledgers(tmp_path: Path) -> None:
    with lr.LedgerMutexLock(tmp_path / "lock_target"):
        pass

    stale_lock = tmp_path / "stale.lock"
    stale_lock.write_text(
        json.dumps({"pid": 99999999, "nonce": "old", "timestamp": 1.0}), encoding="utf-8"
    )
    with lr.PIDFileLock(stale_lock, stale_timeout_sec=1.0, acquire_timeout_sec=1.0) as lk:
        assert lk.acquired is True
    assert not stale_lock.exists()

    tl = lr.TaskLedger(tmp_path / "tasks.jsonl")
    n1 = tl.add_task("T1", "build", "builder")
    n2 = tl.add_task("T2", "verify", "verifier", parent_ids=["T1"])
    assert (len(tl.list_tasks()), tl.get_roots()[0].task_id, tl.get_leaves()[0].task_id) == (
        2,
        "T1",
        "T2",
    )
    assert tl.verify_dag()[0] is True
    assert n1.task_id == "T1" and n2.task_id == "T2"
    with pytest.raises(ValueError, match="Duplicate"):
        tl.add_task("T1", "dup", "builder")
    with pytest.raises(ValueError, match="does not exist"):
        tl.add_task("T3", "x", "builder", parent_ids=["MISSING"])

    pl = lr.ProgressLedger(tmp_path / "progress.jsonl")
    assert pl.read_events() == []
    pl.append_event("E1", "T1", 1, "STARTED", {"ok": True})
    pl.append_event("E2", "T2", 2, "COMPLETED")
    assert len(pl.read_events()) == 2
    assert len(pl.read_events(task_id="T1")) == 1
