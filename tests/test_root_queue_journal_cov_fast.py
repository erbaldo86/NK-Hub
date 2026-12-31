# [ROLE]: Zero-Mock branch tests for root facades, inline_io_primitives, wal, promoter, sublane.
"""Zero-Mock branch tests for root facades and high-gap core engine helpers."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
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

import nk_hook_gate as nhg
import nk_night_queue as nnq
import platform_runner as pr
from _internal.nk_common.nvme_storage_guards import repo_wal_bucket_hash
from _internal.nk_hook_gate import inline_io_primitives as iop
from _internal.win32_2pc_engine import journal as jrn
from _internal.win32_2pc_engine import promoter_ops as pops
from _internal.win32_2pc_engine import sublane_merge_helpers as smh
from _internal.win32_2pc_engine import wal_manager as wm
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError


def _hub_root() -> Path:
    for anc in Path(__file__).resolve().parents:
        if (anc / "scripts" / "_internal").is_dir():
            return anc
    raise RuntimeError("NK_Hub root not found")


def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    local = tmp_path / "local"
    tmp_dir = tmp_path / "tmp"
    local.mkdir()
    tmp_dir.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("TEMP", str(tmp_dir))
    monkeypatch.setenv("TMP", str(tmp_dir))
    for k in (
        "NK_CONVERSATION_ID",
        "ANTIGRAVITY_CONVERSATION_ID",
        "NK_AUTONOMOUS_QUEUE_PATH",
        "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH",
        "NK_HOOKS_TEMP_DIR",
        "NK_HOOK_DEBUG",
        "NK_PROJECT_ROOT",
        "NK_NIGHT_WORKER",
        "NK_COMMIT_TRAIN_DIR",
        "NK_COMMIT_TRAIN_HMAC_KEY_PATH",
    ):
        monkeypatch.delenv(k, raising=False)
    return local, tmp_dir


def test_nk_hook_gate_facade_dir_getattr_and_error_emission(
    capsys: pytest.CaptureFixture[str],
) -> None:
    names = nhg.__dir__()
    assert "_LAZY_EXPORT_MAP" in names
    assert "evaluate_pre_tool_use" in nhg._LAZY_EXPORT_MAP
    with pytest.raises(AttributeError):
        getattr(nhg, "__nonexistent_symbol_xyz__")

    assert nhg._emit_internal_hook_error(["post-tool-use"], RuntimeError("boom")) == 0
    assert capsys.readouterr().out.strip() == "{}"
    assert nhg._emit_internal_hook_error(["write-gate"], ValueError("bad")) == 0
    denied = json.loads(capsys.readouterr().out.strip())
    assert (denied["decision"], "ValueError" in denied["reason"]) == ("deny", True)


@pytest.mark.parametrize(
    ("tokens", "is_browser", "is_post", "is_noop"),
    [
        ([], False, False, False),
        (["browser-loopback"], True, False, False),
        (["post-tool-use"], False, True, True),
        (["write-gate", "--event=PostToolUse"], False, True, True),
        (["write-gate", "--event", "PostToolUse"], False, True, True),
        (["session-start"], False, False, True),
        (["write-gate"], False, False, False),
    ],
)
def test_nk_hook_gate_token_classifiers(
    tokens: list[str], is_browser: bool, is_post: bool, is_noop: bool
) -> None:
    assert nhg._is_browser_loopback_tokens(tokens) is is_browser
    assert nhg._is_post_tool_use_tokens(tokens) is is_post
    assert nhg._is_non_pretool_noop_tokens(tokens) is is_noop


def test_nk_hook_gate_inline_temp_dirs_and_worker_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local, tmp_dir = _isolate_env(tmp_path, monkeypatch)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", "%UNEXPANDED_VAR%")
    assert nhg._inline_collect_temp_hook_dirs() is None

    custom_h = tmp_dir / "custom_hooks"
    custom_h.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(custom_h))
    dirs = nhg._inline_collect_temp_hook_dirs()
    assert dirs is not None
    assert dirs[0] == str(custom_h)

    ok_app, app_dir = nhg._inline_appdata_hook_dir()
    assert (
        ok_app,
        bool(app_dir) and app_dir.replace("\\", "/").lower().endswith("/nk_hub/hooks"),
    ) == (True, True)
    assert nhg._inline_hdir_has_fence(str(tmp_dir / "missing_hdir")) is False
    assert nhg._inline_has_active_worker_fence() is False

    (custom_h / "wf_active.json").write_text("{}", encoding="utf-8")
    assert nhg._inline_has_active_worker_fence() is True


def test_nk_hook_gate_cabina_detection_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    normal_ws = tmp_path / "ws_ok"
    cabina_ws = tmp_path / "ws_cabina"
    normal_ws.mkdir()
    cabina_ws.mkdir()
    (cabina_ws / ".cabina_control_plane").write_text("1", encoding="utf-8")

    assert nhg._inline_path_is_cabina("") is False
    assert nhg._inline_path_is_cabina("a\x00b") is True
    assert nhg._inline_path_is_cabina(str(normal_ws)) is False
    assert nhg._inline_path_is_cabina(str(cabina_ws)) is True
    assert nhg._inline_has_cabina_ws({"workspacePaths": [str(cabina_ws)]}, str(normal_ws)) is True
    assert nhg._inline_has_cabina_ws({"cwd": str(normal_ws)}, str(normal_ws)) is False
    assert nhg._inline_safe_ws_non_cabina(str(cabina_ws), {}) is None


def test_nk_hook_gate_inline_stg_target_and_lane_containment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    ws = tmp_path / "repo"
    lane_dir = ws / ".staging" / "lanes" / "lane_alpha"
    lane_dir.mkdir(parents=True)
    target = lane_dir / "file.py"

    assert nhg._inline_has_nested_write_key({"edits": []}) is True
    assert nhg._inline_stg_target({"TargetFile": str(target)}) == str(target)
    assert nhg._inline_stg_target({"TargetFile": str(target), "edits": []}) is None
    assert nhg._inline_extract_lane_id(str(target).replace("\\", "/")) == "lane_alpha"
    assert nhg._inline_extract_lane_id("C:/repo/scripts/a.py") == ""
    assert nhg._inline_cand_in_lane(str(ws), "", str(target)) is False
    assert nhg._inline_cand_in_lane(str(ws), "lane_alpha", str(lane_dir)) is False
    assert nhg._inline_cand_in_lane(str(ws), "lane_alpha", str(target)) is True
    assert nhg._inline_cand_in_lane(str(ws), "lane_alpha", str(ws / "scripts" / "x.py")) is False


def test_nk_hook_gate_inline_stg_parse_and_auth_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    for env_key in nhg._FAST_EX06_ENV:
        monkeypatch.delenv(env_key, raising=False)
    monkeypatch.delenv("NK_HOOK_DEBUG", raising=False)
    env_iso = tmp_path / "env_iso"
    env_iso.mkdir(exist_ok=True)
    for k in (
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "XDG_DATA_HOME",
        "TEMP",
        "TMP",
        "TMPDIR",
    ):
        monkeypatch.setenv(k, str(env_iso))
    hub = _hub_root()
    if nhg._inline_hits_d4(str(hub)):
        hub = Path("/usr") if (os.name != "nt" and Path("/usr").is_dir()) else Path(hub.anchor)
    target = hub / ".staging" / "lanes" / "nonexistent_cov_lane_xyz" / "file.py"

    assert nhg._inline_stg_eligible_tokens(["read-gate"]) is None
    assert nhg._inline_stg_eligible_tokens(["write-gate", "--ro-only"]) is None
    assert nhg._inline_stg_eligible_tokens(["write-gate", "--event", "PreToolUse"]) is not None

    raw_pay = json.dumps(
        {
            "tool_name": "write_to_file",
            "tool_input": {"TargetFile": str(target)},
            "projectRoot": str(hub),
        }
    )
    ctx = nhg._inline_stg_parse_context(raw_pay, str(hub))
    assert ctx is not None
    assert ctx[1] == str(target)
    assert nhg._inline_stg_parse_context("not-json", str(hub)) is None
    assert nhg._inline_stg_lane_authorized(ctx[2], str(target), {}, ctx[0]) is False


def test_nk_night_queue_purge_and_missing_queue_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()

    assert nnq.main(["--purge"]) == 2
    assert json.loads(capsys.readouterr().out)["reason_code"] == "NIGHT_PURGE_FORBIDDEN"

    jobs_file = tmp_path / "jobs.json"
    jobs_file.write_text(json.dumps([{"job_id": "job_01", "lane_id": "lane_01"}]), encoding="utf-8")
    assert nnq._load_jobs_arg(str(jobs_file)) == [{"job_id": "job_01", "lane_id": "lane_01"}]
    with pytest.raises(ValueError, match="lista JSON"):
        nnq._load_jobs_arg('{"not": "list"}')

    assert nnq.main(["--root", str(repo), "--run", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "queue_missing"
    assert nnq.main(["--root", str(repo), "--authorize-overnight", "--json"]) == 1
    assert "ERROR" in capsys.readouterr().out


def test_nk_night_queue_init_stop_report_and_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    jobs_file = tmp_path / "jobs.json"
    jobs_file.write_text(
        json.dumps([{"job_id": "job_01", "lane_id": "lane_01", "prompt": "verify"}]),
        encoding="utf-8",
    )

    assert nnq.main(["--root", str(repo), "--status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "OK"

    rc_init = nnq.main(
        [
            "--root",
            str(repo),
            "--init",
            "--queue-id",
            "nq_test_01",
            "--conv-id",
            "11111111-1111-1111-1111-111111111111",
            "--jobs-json",
            str(jobs_file),
            "--json",
        ]
    )
    assert rc_init == 0
    assert json.loads(capsys.readouterr().out)["action"] == "init"

    assert nnq.main(["--root", str(repo), "--stop", "--reason", "drill"]) == 0
    assert "STOPPED" in capsys.readouterr().out
    assert nnq.main(["--root", str(repo), "--clear-stop", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "OK"

    rep_dir = tmp_path / "reports"
    assert nnq.main(["--root", str(repo), "--report", "--report-dir", str(rep_dir), "--json"]) == 0
    assert Path(json.loads(capsys.readouterr().out)["report_path"]).is_file()
    assert nnq.main(["--root", str(repo), "--archive", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "OK"


def test_platform_runner_facade_getattr_and_helpers(tmp_path: Path) -> None:
    resolved = pr._resolve_prod_scripts_dir(tmp_path / "scripts")
    assert resolved.name == "scripts"
    assert callable(pr.load_manifest)
    assert callable(pr.select_grid_targets)
    with pytest.raises(AttributeError):
        getattr(pr, "__no_such_runner_attr__")
    assert pr._win32_detached_flags() >= 0
    pr.reconfigure_streams()
    pr._kill_process_tree_sync(0)
    pr._kill_process_tree_sync(-1)


def test_win32_2pc_journal_hmac_sign_verify_and_tamper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    key_path = tmp_path / "keys" / "journal.key"
    monkeypatch.setenv("NK_JOURNAL_V3_HMAC_KEY_PATH", str(key_path))
    assert jrn.resolve_journal_hmac_key_path() == key_path.resolve()

    with pytest.raises(TwoPhaseCommitError):
        jrn._read_journal_hmac_key_bytes(key_path)

    key_bytes = jrn._ensure_and_read_journal_hmac_key()
    assert len(key_bytes) == 64
    assert jrn._ensure_and_read_journal_hmac_key() == key_bytes

    signed = jrn._sign_manifest({"batch_id": "b1", "state": "PREPARED"})
    jrn._verify_manifest_hmac(signed)
    with pytest.raises(TwoPhaseCommitError):
        jrn._verify_manifest_hmac({"batch_id": "b1"})
    with pytest.raises(TwoPhaseCommitError):
        jrn._verify_manifest_hmac(dict(signed, state="FINALIZED"))


def test_win32_2pc_journal_batch_root_json_and_preimage_collection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    jroot = jrn.BatchJournalV2.get_journal_root(repo)
    assert jroot.parent == Path(tempfile.gettempdir())
    assert jroot.name.startswith("nk_2pc_journal_")

    out_json = tmp_path / "jout" / "active.json"
    jrn.BatchJournalV2._write_json_fsync(out_json, {"ok": True})
    assert json.loads(out_json.read_text(encoding="utf-8")) == {"ok": True}

    pre_dir = tmp_path / "pre"
    pre_dir.mkdir()
    existing = repo / "a.txt"
    existing.write_bytes(b"hello-2pc")
    entries = jrn.BatchJournalV2.collect_preimage_entries(
        [("a.txt", existing), ("a.txt", existing), ("b.txt", repo / "b.txt")], pre_dir
    )
    assert len(entries) == 2
    assert (entries[0]["existed_before"], entries[1]["existed_before"]) == (True, False)
    assert Path(entries[0]["preimage_file"]).read_bytes() == b"hello-2pc"


def test_inline_io_primitives_pipe_stdin_stdlib_json_and_appdata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert iop.win32_pipe_empty(-1, deadline_ms=5.0) is False
    r_fd, w_fd = os.pipe()
    try:
        assert iop.win32_pipe_empty(r_fd, deadline_ms=5.0) is (sys.platform == "win32")
        os.write(w_fd, b"ping")
        assert iop.win32_pipe_empty(r_fd, deadline_ms=5.0) is False
    finally:
        os.close(r_fd)
        os.close(w_fd)

    monkeypatch.setattr(sys, "stdin", None)
    assert iop.inline_read_stdin_raw() == ""
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"k": 1}'), encoding="utf-8"))
    assert iop.inline_read_stdin_raw() == '{"k": 1}'
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"s": 2}'))
    assert iop.inline_read_stdin_raw() == '{"s": 2}'
    assert iop.inline_abort('{"restored": true}') is None
    assert sys.stdin.read() == '{"restored": true}'


def test_inline_io_primitives_stdlib_json_and_appdata_resolution(tmp_path: Path) -> None:
    assert iop.inline_json_stdlib('{"ok": 1.5}') == {"ok": 1.5}
    assert iop.inline_json_stdlib('{"a": 1, "a": 2}') is None
    assert iop.inline_json_stdlib("[1, 2]") is None
    assert iop.inline_json_stdlib('{"a": NaN}') is None

    la_tmp = tmp_path / "la_test"
    la_tmp.mkdir()
    assert iop.resolve_win32_localappdata({"LOCALAPPDATA": str(la_tmp)}) == str(la_tmp)
    assert bool(iop.resolve_win32_localappdata({})) is True


def test_wal_manager_temp_bucket_unlink_prune_and_scan(tmp_path: Path) -> None:
    victim = tmp_path / "stale.tmp"
    victim.write_bytes(b"abc")
    wm._unlink_temp_best_effort(victim)
    wm._unlink_temp_best_effort(tmp_path / "missing.tmp")
    assert not victim.exists()

    temp_wal_root = tmp_path / "nk_2pc_wal"
    empty_b = temp_wal_root / "bucket_empty"
    full_b = temp_wal_root / "bucket_full"
    empty_b.mkdir(parents=True)
    full_b.mkdir(parents=True)
    (full_b / "x.wal").write_text("{}", encoding="utf-8")

    assert wm._prune_empty_temp_wal_bucket(temp_wal_root, temp_wal_root) is False
    assert wm._prune_empty_temp_wal_bucket(empty_b, temp_wal_root) is True
    assert wm._prune_empty_temp_wal_bucket(full_b, temp_wal_root) is False

    scan_root = tmp_path / "workspace"
    sub = scan_root / "pkg_a"
    (scan_root / ".git").mkdir(parents=True)
    sub.mkdir(parents=True)
    matched_b = temp_wal_root / repo_wal_bucket_hash(sub)
    matched_b.mkdir(parents=True)

    wal_dirs: list[Path] = []
    stack: list[Path] = []
    seen: set[str] = set()
    wm._scan_dir_wal_buckets(scan_root, temp_wal_root, wal_dirs, stack, seen)
    wm._scan_dir_wal_buckets(scan_root, temp_wal_root, wal_dirs, stack, seen)
    assert wal_dirs == [matched_b]
    assert stack == [sub]


def test_promoter_ops_seqlock_reset_rollback_and_canary_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    ct_dir = tmp_path / "ct"
    key_p = ct_dir / "ct.key"
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(ct_dir))
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(key_p))
    repo = tmp_path / "repo"
    repo.mkdir()

    pops._default_reset_seqlock(repo, key_p, use_clear=False)
    pops._default_reset_seqlock(repo, key_p, use_clear=True)
    pops._reset_seqlock_if_incomplete(True, repo, key_p, use_clear=False)
    pops._reset_seqlock_if_incomplete(False, repo, key_p, use_clear=False)

    called: list[str] = []
    pops._run_rollback_and_reset_seqlock(repo, lambda: called.append("rb"), key_p)
    assert called == ["rb"]

    pops._run_post_swap_canary_or_rollback(
        repo,
        attested_tier_c=False,
        rollback_cb=lambda: called.append("nope"),
        commit_train_key_path=key_p,
    )
    assert called == ["rb"]
    pops._make_batch_rollback_cb(None, False, None, None, None)()


def test_sublane_merge_helpers_discover_explicit_and_collect(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    lanes = repo / ".staging" / "lanes"
    sub_a = lanes / "wave1_a"
    sub_b = lanes / "wave1-b"
    bad_dir = lanes / "bad name!"
    sub_a.mkdir(parents=True)
    sub_b.mkdir(parents=True)
    bad_dir.mkdir(parents=True)
    (lanes / "plain.txt").write_text("x", encoding="utf-8")

    assert (smh.is_sublane_of("wave1_a", "wave1"), smh.is_sublane_of("wave1", "wave1")) == (
        True,
        False,
    )
    found = smh.discover_sublanes(repo, "wave1")
    assert [sid for sid, _ in found] == ["wave1-b", "wave1_a"]

    explicit = smh._resolve_explicit_sublanes(repo.resolve(), "wave1", ["wave1_a"])
    assert len(explicit) == 1 and explicit[0][0] == "wave1_a"
    with pytest.raises(ValueError, match="non e sub-lane"):
        smh._resolve_explicit_sublanes(repo.resolve(), "wave1", ["other_lane"])

    (sub_a / ".gitkeep").write_text("", encoding="utf-8")
    (sub_a / "scripts").mkdir()
    (sub_a / "scripts" / "new.py").write_text("x = 1\n", encoding="utf-8")
    (sub_a / ".deleted_files.json").write_text('["scripts/old.py"]', encoding="utf-8")
    writes, deletes = smh._collect_sublane_changes(repo.resolve(), "wave1_a", sub_a)
    assert (list(writes.keys()), deletes) == (["scripts/new.py"], ["scripts/old.py"])
    assert smh._walk_sublane_writes("missing", lanes / "missing") == {}
