# -*- coding: utf-8 -*-
"""Zero-Mock fault-injection tests for Wave 4B boundaries FI-H1..FI-H5."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

pytestmark = pytest.mark.fast


def _make_cli_args(subcommand: str, event: str, project_root: Path) -> SimpleNamespace:
    false_keys = ("ro_only", "shadow", "enforce_stop", "init", "check")
    empty_keys = ("target", "command", "content")
    return SimpleNamespace(
        subcommand=subcommand,
        event=event,
        native_contract=True,
        strict_external=True,
        conversation_id="cid_fi_boundary",
        project_root=str(project_root),
        transcript=None,
        **dict.fromkeys(false_keys, False),
        **dict.fromkeys(empty_keys, ""),
    )


class _RaisingMutex:
    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    def __enter__(self) -> Any:
        raise self._exc

    def __exit__(self, *_a: Any) -> None:
        return None


def _seed_hub_repo(base: Path) -> Path:
    repo = base / "hub_fi"
    for rel in ("scripts", "tests", ".staging", "nk_tracking/anchor", "nk_tracking/handoff"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    return repo


def _run_hook_inproc(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    raw_stdin: str,
) -> tuple[int, dict[str, Any]]:
    import nk_hook_gate

    monkeypatch.setattr(sys, "stdin", io.StringIO(raw_stdin))
    rc = nk_hook_gate.main(argv)
    return rc, json.loads(capsys.readouterr().out.strip())


def test_fi_h1_pretooluse_fail_closed_malformed_empty_and_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """FI-H1: PreToolUse emits RC=0 deny on malformed/empty stdin and internal exceptions."""
    argv = ["write-gate", "--event", "PreToolUse", "--native-contract", "--strict-external"]
    for flags in (argv, [*argv, "--shadow"]):
        for raw_in in ("{malformed_json\n", "\n"):
            rc, out = _run_hook_inproc(monkeypatch, capsys, flags, raw_in)
            assert rc == 0 and out["decision"] == "deny" and out["reason"]

    import nk_hook_gate
    from _internal.nk_hook_gate import cli_dispatch, write_gate

    def _boom(*_a: Any, **_kw: Any) -> dict[str, Any]:
        raise RuntimeError("injected_write_gate_crash")

    monkeypatch.setattr(write_gate, "_handle_write_gate", _boom)
    args = _make_cli_args("write-gate", "PreToolUse", tmp_path)
    payload = json.dumps({"tool_name": "run_command", "tool_input": {"CommandLine": "echo hi"}})
    assert cli_dispatch.dispatch_hook_cli(args, stdin_text=payload, env={}) == 0
    cli_out = json.loads(capsys.readouterr().out.strip())
    assert cli_out["decision"] == "deny" and "RuntimeError" in cli_out["reason"]

    monkeypatch.setattr(nk_hook_gate, "_try_inline_entrypoint", lambda _t: None)
    monkeypatch.setattr(
        nk_hook_gate,
        "_run_post_inline_cli",
        lambda _t: (_ for _ in ()).throw(ValueError("injected_main_crash")),
    )
    assert nk_hook_gate.main(["write-gate", "--event", "PreToolUse", "--native-contract"]) == 0
    main_out = json.loads(capsys.readouterr().out.strip())
    assert main_out["decision"] == "deny" and "ValueError" in main_out["reason"]


def test_fi_h1_posttooluse_noop_on_error_preserving_orig_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """FI-H1: PostToolUse emits RC=0 {} on malformed/error/exception, preserving orig_result."""
    post_argv = ["post-tool-use", "--event", "PostToolUse", "--native-contract"]
    assert _run_hook_inproc(monkeypatch, capsys, post_argv, "{broken_post_json\n") == (0, {})

    from _internal.nk_hook_gate import cli_dispatch, post_tool_advisory

    bad_py = tmp_path / "violating.py"
    bad_py.write_text("a = 1; b = 2\n", encoding="utf-8")
    err_payload = {
        "tool_name": "write_file",
        "tool_input": {"path": str(bad_py)},
        "error": "disk_full",
        "orig_result": "ORIG_ERROR_PRESERVED",
    }
    assert post_tool_advisory.evaluate_post_tool_advisory(err_payload, tmp_path) == {}

    (tmp_path / "nk_project.json").write_text(
        json.dumps({"schema_version": 2, "profile": "control-plane"}), encoding="utf-8"
    )
    ok_payload = {"tool_name": "write_file", "tool_input": {"path": str(bad_py)}}
    advisory = post_tool_advisory.evaluate_post_tool_advisory(ok_payload, tmp_path)
    assert "overwriteResult" in advisory and "[SHAPE-ADVISORY]" in advisory["overwriteResult"]
    monkeypatch.setattr(
        post_tool_advisory,
        "handle_post_tool_use_cli",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("post_crash")),
    )
    args = _make_cli_args("post-tool-use", "PostToolUse", tmp_path)
    assert cli_dispatch.dispatch_hook_cli(args, stdin_text=json.dumps(ok_payload), env={}) == 0
    assert json.loads(capsys.readouterr().out.strip()) == {}


def test_fi_h2_2pc_mid_write_io_error_and_batch_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FI-H2: prepare I/O error cleans staging temp; mid-batch error rolls back to pre-image."""
    from _internal.win32_2pc_engine import TwoPhaseCommitEngine
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
    from _internal.win32_2pc_engine.promoter import promote_staging_to_production

    repo = _seed_hub_repo(tmp_path)
    target = repo / "docs" / "note.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("ORIGINAL_NOTE\n", encoding="utf-8")

    eng = TwoPhaseCommitEngine()
    monkeypatch.setattr(
        eng.wal, "write_wal", lambda **_kw: (_ for _ in ()).throw(OSError("injected_wal_io_error"))
    )
    with pytest.raises(OSError, match="injected_wal_io_error"):
        eng.prepare(target, b"NEW_DATA\n")
    assert target.read_text(encoding="utf-8") == "ORIGINAL_NOTE\n"
    assert list(target.parent.glob(".staging_*")) == []

    first_prod, second_prod = repo / "docs" / "a.txt", repo / "docs" / "b.txt"
    first_prod.write_text("ALPHA_OLD\n", encoding="utf-8")
    second_prod.write_text("BETA_OLD\n", encoding="utf-8")
    (repo / ".staging" / "docs").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "docs" / "a.txt").write_text("ALPHA_NEW\n", encoding="utf-8")
    (repo / ".staging" / "docs" / "b.txt").write_text("BETA_NEW\n", encoding="utf-8")

    orig_write = TwoPhaseCommitEngine.atomic_write
    calls = {"n": 0}

    def _fail_second(self: Any, target_path: Any, content: Any, timeout_ms: int = 5000) -> Any:
        calls["n"] += 1
        if Path(target_path).name == "b.txt":
            raise OSError("mid_batch_io_fault")
        return orig_write(self, target_path, content, timeout_ms=timeout_ms)

    monkeypatch.setattr(TwoPhaseCommitEngine, "atomic_write", _fail_second)
    with pytest.raises(TwoPhaseCommitError, match="rolled back"):
        promote_staging_to_production(repo_root=repo, cleanup_staging=False)
    assert calls["n"] >= 2
    assert first_prod.read_text(encoding="utf-8") == "ALPHA_OLD\n"
    assert second_prod.read_text(encoding="utf-8") == "BETA_OLD\n"


def test_fi_h2_2pc_invalid_utf8_syntax_and_mutex_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FI-H2: invalid JSON/UTF-8/Python syntax and mutex timeout block swap with zero partials."""
    from _internal.win32_2pc_engine import promoter as prom_mod
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError, Win32LockTimeoutError
    from _internal.win32_2pc_engine.promoter import promote_staging_to_production

    repo = _seed_hub_repo(tmp_path)
    prod_doc = repo / "docs" / "good.txt"
    prod_doc.parent.mkdir(parents=True, exist_ok=True)
    prod_doc.write_text("KEEP_ME\n", encoding="utf-8")

    (repo / ".staging" / "docs").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "docs" / "good.txt").write_text("SHOULD_NOT_LAND\n", encoding="utf-8")
    (repo / ".staging" / "docs" / "bad.json").write_bytes(b"\xff\xfe{invalid")
    with pytest.raises(TwoPhaseCommitError, match="JSON"):
        promote_staging_to_production(repo_root=repo, cleanup_staging=False)
    assert prod_doc.read_text(encoding="utf-8") == "KEEP_ME\n"
    (repo / ".staging" / "docs" / "bad.json").unlink()

    pol_dst = repo / "nk_genome" / "configs" / "code_shape_policy.json"
    pol_dst.parent.mkdir(parents=True, exist_ok=True)
    pol_dst.write_text(
        (HUB_ROOT / "nk_genome" / "configs" / "code_shape_policy.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (repo / ".staging" / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "scripts" / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    with pytest.raises(
        TwoPhaseCommitError,
        match=r"External Tier-C Canary: errore sintassi|CODE_SHAPE_RATCHET_REGRESSION",
    ):
        promote_staging_to_production(repo_root=repo, cleanup_staging=False)
    assert prod_doc.read_text(encoding="utf-8") == "KEEP_ME\n"
    assert not (repo / "scripts" / "broken.py").exists()
    (repo / ".staging" / "scripts" / "broken.py").unlink()

    monkeypatch.setattr(
        prom_mod,
        "Win32NamedMutex",
        lambda *_a, **_kw: _RaisingMutex(Win32LockTimeoutError("simulated_mutex_timeout")),
    )
    with pytest.raises(Win32LockTimeoutError, match="simulated_mutex_timeout"):
        promote_staging_to_production(repo_root=repo, cleanup_staging=False)
    assert prod_doc.read_text(encoding="utf-8") == "KEEP_ME\n"


def test_fi_h3_sarif_containment_missing_error_malformed_and_timeout(tmp_path: Path) -> None:
    """FI-H3: missing, timed-out, crashing, and malformed linters degrade cleanly without crash."""
    from _internal.nk_verify_engine.sarif_normalizer import run_deterministic_sarif_audit

    repo = tmp_path / "verify_fi"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text(
        "def ok(x: int) -> int:\n    return x + 1\n", encoding="utf-8"
    )

    missing = run_deterministic_sarif_audit(repo, files=["src/app.py"], which_fn=lambda _t: None)
    assert missing["tool_statuses"]["ruff"] == "TOOL_MISSING"
    assert "ruff" in missing["unverified_tools"] and missing["sarif"]["version"] == "2.1.0"

    def _faulty_sub(cmd: list[str], **_kw: Any) -> Any:
        exe = Path(cmd[0]).name.lower()
        if "ruff" in exe:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=1.0)
        if "mypy" in exe:
            return SimpleNamespace(returncode=2, stdout="internal crash", stderr="mypy panic")
        if "bandit" in exe:
            return SimpleNamespace(returncode=1, stdout="{not_valid_json", stderr="bad json")
        if "opengrep" in exe:
            raise OSError("opengrep_exec_denied")
        return SimpleNamespace(returncode=0, stdout="[]", stderr="")

    res = run_deterministic_sarif_audit(
        repo,
        files=["src/app.py"],
        which_fn=lambda name: f"/fake/{name}",
        run_sub_fn=_faulty_sub,
        timeout_sec=2.0,
    )
    st, diag = res["tool_statuses"], res["tool_diagnostics"]
    assert st["ruff"] == "UNVERIFIED" and "TimeoutExpired" in diag["ruff"]
    assert st["mypy"] == "UNVERIFIED" and "mypy panic" in diag["mypy"]
    assert st["bandit"] == "UNVERIFIED" and st["opengrep"] == "UNVERIFIED"
    assert st["ast_guard"] == "PASS" and res["sarif"]["version"] == "2.1.0"


def test_fi_h4_bootstrap_and_handoff_resilience_no_silent_overwrite(tmp_path: Path) -> None:
    """FI-H4: corrupt/missing JSON tracking/anchor files yield structured errors, zero overwrite."""
    from _internal.nk_session_bootstrap.bootstrap import NKSessionBootstrap
    from _internal.nk_session_bootstrap.handoff_verify import _inspect_anchor_tail
    from _internal.nk_session_handoff import resume_from_anchor
    from _internal.nk_session_handoff.handoff_engine import _load_latest_handoff_json

    repo = _seed_hub_repo(tmp_path)
    rep_miss = NKSessionBootstrap(workspace_root=repo, conversation_id="cid_h4_miss").run_bootstrap(
        fast_stat=False
    )
    assert (
        rep_miss["status"] == "FAIL" and rep_miss["checks"]["quality_baseline"]["passed"] is False
    )
    assert not (repo / "nk_tracking" / "quality_baseline.json").exists()

    bl_path = repo / "nk_tracking" / "quality_baseline.json"
    bl_path.write_text("{corrupt_baseline_json", encoding="utf-8")
    boot_bad = NKSessionBootstrap(workspace_root=repo, conversation_id="cid_h4_bad")
    boot_bad.state_file.write_text("{corrupt_fast_cache", encoding="utf-8")
    assert boot_bad._load_fast_cache() is None
    rep_bad = boot_bad.run_bootstrap(fast_stat=True)
    assert rep_bad["status"] == "FAIL" and rep_bad["checks"]["quality_baseline"]["passed"] is False
    assert bl_path.read_text(encoding="utf-8") == "{corrupt_baseline_json"

    assert resume_from_anchor(root=repo)["gate_status"] == "MISSING"
    anchor_p = repo / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    valid_line = json.dumps({"event": "fsm_checkpoint", "turn": 2, "state_sha256": "a" * 64})
    anchor_content = f"{valid_line}\n{{corrupt_tail_line\n"
    anchor_p.write_text(anchor_content, encoding="utf-8")
    res_anchor = resume_from_anchor(root=repo)
    assert res_anchor["passed"] is False and res_anchor["gate_status"] == "CORRUPTED"
    assert _inspect_anchor_tail(repo, "cid_h4_bad") == (None, True)
    assert anchor_p.read_text(encoding="utf-8") == anchor_content

    latest_p = repo / "nk_tracking" / "handoff" / "session_handoff_latest.json"
    latest_p.write_text("{corrupt_latest", encoding="utf-8")
    assert _load_latest_handoff_json(repo) == {}
    assert latest_p.read_text(encoding="utf-8") == "{corrupt_latest"


def test_fi_h5_night_queue_contention_and_corrupt_quarantine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FI-H5: corrupt queue/archive entries are quarantined without poisoning healthy entries."""
    from _internal.nk_common import night_queue_store as nqs

    repo = _seed_hub_repo(tmp_path)
    q_dir = tmp_path / "ex06_q"
    q_dir.mkdir()
    key_p = q_dir / "q_hmac.key"
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(q_dir))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_p))

    state = {
        "queue_id": "q_healthy",
        "conv_id": "cid_q1",
        "status": "COMPLETED",
        "pending_lanes": [],
        "completed_lanes": ["l1"],
        "updated_at": 100.0,
    }
    nqs.save_queue_state(repo, state, key_path=key_p)
    archived = nqs.archive_queue_state(repo, key_path=key_p)
    assert archived is not None and archived.is_file()

    corrupt_arch = archived.parent / "corrupt_entry.json"
    corrupt_arch.write_text("{corrupt_archive_json", encoding="utf-8")
    tampered_arch = archived.parent / "tampered_entry.json"
    tampered_arch.write_text(
        json.dumps({"queue_id": "q_bad", "repo_hash12": "0" * 12, "queue_hmac": "a" * 64}),
        encoding="utf-8",
    )
    listed = nqs.list_queue_archives_safe(repo, key_path=key_p, quarantine_corrupt=True)
    got_q = ([i["queue_id"] for i in listed["healthy"]], len(listed["quarantined"]))
    assert got_q == (["q_healthy"], 2)
    assert (archived.is_file(), corrupt_arch.exists(), tampered_arch.exists()) == (
        True,
        False,
        False,
    )
    with pytest.raises(ValueError):
        nqs.list_queue_archives_safe(repo, key_path=tmp_path / "missing_hmac.key")
    assert archived.is_file()

    qp = nqs.resolve_queue_path(repo)
    qp.write_text("{corrupt_active", encoding="utf-8")
    with pytest.raises(ValueError, match="corrotto"):
        nqs.load_queue_state(repo, key_path=key_p)
    q_res = nqs.quarantine_corrupt_queue_file(repo, key_path=key_p)
    q_ok = (q_res["quarantined"], Path(q_res["quarantine_path"]).is_file(), archived.is_file())
    assert q_ok == (True, True, True)

    monkeypatch.setattr(nqs, "is_repo_batch_lock_held", lambda _r: True)
    with pytest.raises(RuntimeError, match="LOCK_ORDER_VIOLATION"):
        nqs.load_queue_state(repo, key_path=key_p)


def test_fi_h5_oracle_lock_contention_and_corrupt_entry_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FI-H5: oracle_lock isolates corrupt entries & mutex timeout without corrupting healthy."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_common import oracle_lock_verify as olv

    t_dir = tmp_path / "locked_dir"
    t_dir.mkdir()
    (t_dir / "a.py").write_text("a = 1\n", encoding="utf-8")
    (t_dir / "b.py").write_text("b = 2\n", encoding="utf-8")
    lock_p = tmp_path / "oracle_lock.json"

    fmap = ol.scan_directory_lf_hashes(t_dir)
    assert ol.write_oracle_lock_manifest(lock_p, t_dir, fmap)["passed"] is True
    saved_valid = lock_p.read_text(encoding="utf-8")

    mixed = {**fmap, "bad_hash.py": "not_a_sha256", "../../escape.py": "0" * 64}
    lock_p.write_text(
        json.dumps({"target": "locked_dir", "files": mixed, "combined_sha256": "0" * 64}),
        encoding="utf-8",
    )
    res_mixed = ol.verify_oracle_lock_manifest(lock_p, t_dir)
    assert res_mixed["passed"] is False
    assert "invalid_digest:bad_hash.py" in res_mixed["mismatches"]
    assert "escaped:../../escape.py" in res_mixed["mismatches"]
    assert not any(m in res_mixed["mismatches"] for m in ("modified:a.py", "modified:b.py"))

    lock_p.write_text(saved_valid, encoding="utf-8")

    monkeypatch.setattr(
        olv, "_lock_mutex", lambda _t: _RaisingMutex(TimeoutError("oracle_mutex_busy"))
    )
    assert "mutex_acquire_failed" in ol.verify_oracle_lock_manifest(lock_p, t_dir)["mismatches"][0]
    assert "mutex_acquire_failed" in ol.write_oracle_lock_manifest(lock_p, t_dir, fmap)["error"]
    assert lock_p.read_text(encoding="utf-8") == saved_valid
