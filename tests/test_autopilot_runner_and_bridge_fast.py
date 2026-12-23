# -*- coding: utf-8 -*-
"""Test modulari Plane 1 autopilot_runner.py, Option A Bridge e guardie confidenzialita ADR-0007.4."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest

_HUB_ROOT = Path(__file__).resolve().parents[1]
_RUNNER_PATH = _HUB_ROOT / ".agents" / "workflows" / "autopilot_runner.py"
_SCRIPTS_DIR = _HUB_ROOT / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))


def _load_runner_mod() -> Any:
    raw = _RUNNER_PATH.read_text(encoding="utf-8")
    marker = 'if "args" in dir() and "agent" in dir():'
    src = raw.split(marker, 1)[0]
    tmp_dir = Path(tempfile.mkdtemp(prefix="nk_ap_mod_"))
    try:
        tmp_py = tmp_dir / "autopilot_runner.py"
        tmp_py.write_text(src, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("ap_runner_test_mod", tmp_py)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.__file__ = str(_RUNNER_PATH)
        return mod
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


class _FakeAgentAwaitable:
    def __init__(self, result: Any, conv_id: str, exc: BaseException | None = None, delay: float = 0.0) -> None:
        self._result, self.conversation_id, self._exc, self._delay = result, conv_id, exc, delay

    def __await__(self):
        async def _coro():
            if self._delay > 0:
                await asyncio.sleep(self._delay)
            if self._exc is not None:
                raise self._exc
            return self._result
        return _coro().__await__()


class _FakeProc:
    def __init__(self, lines: list[str] | None = None, rc: int = 0) -> None:
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("".join(ln + "\n" for ln in (lines or [])))
        self.returncode = rc

    def poll(self) -> int:
        return self.returncode

    def terminate(self) -> None:
        self.returncode = 0

    def wait(self, timeout: float = 5) -> int:
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9


def test_runner_pins_verify_handshake_and_loc_cap(tmp_path: Path) -> None:
    runner = _load_runner_mod()
    assert runner.CORE_ZIPAPP_SHA256 == "b2ecbfd14b3d7f4d3df6f574e7bd10ea7320ad006677321407baad53c85cd209"
    assert runner.REQUIRED_PROTOCOL_VERSION == "2.1"
    assert len(_RUNNER_PATH.read_text(encoding="utf-8").splitlines()) <= 160
    req = runner._build_sidecar_request({"op": "run_dag", "max_plans_per_window": 3}, "a" * 64, host_cid="parent_1")
    assert req["max_plans_per_window"] == 3 and req["host_cid"] == "parent_1"

    zpath = tmp_path / "core.pyz"
    zpath.write_bytes(b"zipapp-bytes")
    good_sha = hashlib.sha256(b"zipapp-bytes").hexdigest()
    assert runner._verify_zipapp(zpath, good_sha) == zpath.resolve()
    with pytest.raises(RuntimeError, match="SHA256_MISMATCH"):
        runner._verify_zipapp(zpath, "0" * 64)

    tok_hex = "a" * 64
    proc_ok = _FakeProc([
        json.dumps({"event": "hello", "protocol_version": "2.1", "capability_token": tok_hex, "run_id": "r1"}),
        json.dumps({"ok": True}),
    ])
    assert runner._handshake(proc_ok) == (tok_hex, "r1")
    proc_bad = _FakeProc([json.dumps({"event": "hello", "protocol_version": "1.0", "capability_token": tok_hex})])
    with pytest.raises(RuntimeError, match="HANDSHAKE_INVALID"):
        runner._handshake(proc_bad)


def test_runner_spawn_strips_csrf_and_preserves_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = _load_runner_mod()
    monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "secret-val-do-not-leak")
    captured_env: Dict[str, str] = {}

    def _fake_popen(cmd, **kw):
        captured_env.update(kw.get("env") or {})
        return _FakeProc(rc=2)

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    zpath = tmp_path / "core.pyz"
    zpath.write_bytes(b"z")
    proc, pyc_dir = runner._spawn_sidecar(zpath, tmp_path, state_root=tmp_path, config_path=zpath)
    assert "ANTIGRAVITY_CSRF_TOKEN" not in captured_env
    (pyc_dir / "sidecar_stderr.log").write_text("boom trace\n", encoding="utf-8")
    preserved = Path(tempfile.gettempdir()) / f"{pyc_dir.name}_stderr.log"
    try:
        runner._cleanup_sidecar(proc, pyc_dir, had_error=False)
        assert preserved.is_file() and "boom trace" in preserved.read_text(encoding="utf-8")
        assert not pyc_dir.exists()
    finally:
        preserved.unlink(missing_ok=True)


def test_runner_drive_loop_usage_timeout_and_lease_revoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = _load_runner_mod()
    child_cid = "child_usage_01"
    tp = tmp_path / ".gemini" / "antigravity" / "brain" / child_cid / ".system_generated" / "logs" / "transcript.jsonl"
    tp.parent.mkdir(parents=True, exist_ok=True)
    tp.write_text(
        json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": 100, "cache_read_tokens": 40, "output_tokens": 25}) + "\n"
        + "{truncated-line\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "usage": {"input_tokens": 50, "output_tokens": 10}, "input_tokens": 999}) + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "usageMetadata": {"promptTokenCount": 20, "cachedContentTokenCount": 5, "candidatesTokenCount": 8}}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert runner._read_child_usage(child_cid) == {"input_tokens": 165, "cache_read_tokens": 45, "output_tokens": 43}

    calls: list[tuple[str, Dict[str, Any]]] = []

    def _fake_lease(flag: str, payload: Dict[str, Any], workspace: Any = None) -> Dict[str, Any]:
        calls.append((flag, payload))
        return {"lease_path": str(tmp_path / "ap_capsule_x.json"), "nonce": "abcdef12"} if flag == "--ap-issue-capsule-lease" else {"status": "OK"}

    monkeypatch.setattr(runner, "_capsule_lease_op", _fake_lease)
    prompt = "Execute capsule plan."
    req = {"stage": "builder", "lane_id": "lane_a", "prompt_capsule": prompt, "timeout_sec": 0.05}
    proc = _FakeProc([
        json.dumps({"event": "stage_request", "call_id": "c1", **req}),
        json.dumps({"event": "done", "ok": True}),
    ])
    done = asyncio.run(runner._drive_sidecar_loop(
        proc, "a" * 64, {"op": "run_dag"},
        lambda **_kw: _FakeAgentAwaitable({"status": "OK"}, child_cid),
        "parent_01", 0, run_id="run_1", workspace=tmp_path,
    ))
    assert done["event"] == "done"
    assert calls[0][0] == "--ap-issue-capsule-lease"
    assert calls[0][1]["prompt_sha256"] == hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    assert calls[1][0] == "--ap-revoke-capsule-lease" and calls[1][1]["timed_out"] is False

    calls.clear()
    to_res = asyncio.run(runner._run_agent_guarded(
        lambda **_kw: _FakeAgentAwaitable({"status": "OK"}, child_cid, delay=1.0),
        req, conv_id="parent_01", step_index=2, run_id="run_1", workspace=tmp_path,
    ))
    assert to_res["status"] == "AGENT_TIMEOUT"
    assert calls[1][0] == "--ap-revoke-capsule-lease" and calls[1][1]["timed_out"] is True

    calls.clear()
    err_res = asyncio.run(runner._run_agent_guarded(
        lambda **_kw: _FakeAgentAwaitable(None, child_cid, exc=RuntimeError("boom")),
        req, conv_id="parent_01", step_index=3, run_id="run_1", workspace=tmp_path,
    ))
    assert err_res["status"] == "ERROR"
    assert calls[1][0] == "--ap-revoke-capsule-lease"


def test_runner_real_capsule_lease_op_subprocess(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = _load_runner_mod()
    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    key_p = tmp_path / "queue_hmac.key"
    key_p.write_text("0123456789abcdef" * 4, encoding="utf-8")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_p))
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    p_sha = hashlib.sha256(b"real op prompt").hexdigest()
    issued = runner._capsule_lease_op(
        "--ap-issue-capsule-lease",
        {"parent_cid": "p_real_op", "prompt_sha256": p_sha, "stage": "builder", "ttl_sec": 120},
        workspace=tmp_path,
    )
    assert Path(issued["lease_path"]).is_file()
    rev = runner._capsule_lease_op("--ap-revoke-capsule-lease", {"lease_path": issued["lease_path"]}, workspace=tmp_path)
    assert rev["removed_lease"] is True


def test_runner_run_autopilot_error_preserves_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = _load_runner_mod()
    zpath = tmp_path / "core.pyz"
    zpath.write_bytes(b"zip")
    sha = hashlib.sha256(b"zip").hexdigest()
    pyc_dir = Path(tempfile.mkdtemp(prefix="nk_ap_err_"))
    (pyc_dir / "sidecar_stderr.log").write_text("fatal err\n", encoding="utf-8")
    preserved = Path(tempfile.gettempdir()) / f"{pyc_dir.name}_stderr.log"
    monkeypatch.setattr(runner, "_spawn_sidecar", lambda *_a, **_kw: (_FakeProc([]), pyc_dir))
    try:
        with pytest.raises(RuntimeError, match="STDOUT_EOF"):
            asyncio.run(runner.run_autopilot({"workspace": str(tmp_path)}, _zipapp_path=zpath, _expected_sha256=sha))
        assert preserved.is_file() and "fatal err" in preserved.read_text(encoding="utf-8")
    finally:
        preserved.unlink(missing_ok=True)


def test_night_queue_cli_ap_dispatch_and_bridge_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import scripts.nk_night_queue as nnq_cli
    from _internal.nk_night_queue import LSUnreachableError, _NoRedirectHandler, _ap_bridge_ls_post, _ls_post_json
    from _internal.nk_night_queue.ap_bridge import _load_rotate_window_handoff

    with pytest.raises(ValueError, match="DELETE_CONVERSATION_FORBIDDEN"):
        _ls_post_json("DeleteConversation", {"conversationId": "c1"}, env={"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9", "ANTIGRAVITY_CSRF_TOKEN": "tok"})
    with pytest.raises(ValueError, match="AP_BRIDGE_METHOD_FORBIDDEN"):
        _ap_bridge_ls_post("CancelConversation", {"conversationId": "c1"}, env={"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9", "ANTIGRAVITY_CSRF_TOKEN": "tok"})
    with pytest.raises(LSUnreachableError, match="redirect forbidden"):
        _NoRedirectHandler().redirect_request(None, None, 302, "Found", {}, "http://evil.invalid")

    assert _load_rotate_window_handoff(tmp_path / "missing.json")[1]["reason_code"] == "HANDOFF_JSON_INVALID"
    bad_j = tmp_path / "bad.json"
    bad_j.write_text("{bad", encoding="utf-8")
    assert _load_rotate_window_handoff(bad_j)[1]["reason_code"] == "HANDOFF_JSON_INVALID"

    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    key_p = tmp_path / "queue_hmac.key"
    key_p.write_text("0123456789abcdef" * 4, encoding="utf-8")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_p))
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    p_sha = hashlib.sha256(b"cli prompt").hexdigest()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"parent_cid": "p_cli_1", "prompt_sha256": p_sha, "stage": "builder", "ttl_sec": 120})))
    assert nnq_cli.main(["--root", str(tmp_path), "--ap-issue-capsule-lease", "--json"]) == 0
    issued = json.loads(capsys.readouterr().out.strip())
    assert Path(issued["lease_path"]).is_file()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"lease_path": issued["lease_path"]})))
    assert nnq_cli.main(["--root", str(tmp_path), "--ap-revoke-capsule-lease", "--json"]) == 0
    assert json.loads(capsys.readouterr().out.strip())["removed_lease"] is True
    assert nnq_cli.main(["--root", str(tmp_path), "--ap-rotate-window", "--json"]) == 1


def test_rotate_window_guards_and_model_inheritance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import _internal.nk_night_queue as nq_mod
    from _internal.nk_night_queue import NightForkBombError, rotate_autopilot_window

    hooks_dir, brain_dir = tmp_path / "hooks", tmp_path / "brain"
    hooks_dir.mkdir()
    brain_dir.mkdir()
    handoff = tmp_path / "handoff.json"
    handoff.write_text(json.dumps({"window_handoff": {"recommended_action": "WAIT", "remaining_plan_ids": ["PLAN-026"]}}), encoding="utf-8")
    assert rotate_autopilot_window(tmp_path, "top_01", handoff, env={}, hooks_dir=hooks_dir, brain_dir=brain_dir)["reason_code"] == "HANDOFF_NOT_ROTATE_WINDOW"
    handoff.write_text(json.dumps({"window_handoff": {"recommended_action": "ROTATE_WINDOW", "remaining_plan_ids": []}}), encoding="utf-8")
    assert rotate_autopilot_window(tmp_path, "top_01", handoff, env={}, hooks_dir=hooks_dir, brain_dir=brain_dir)["reason_code"] == "HANDOFF_EMPTY_REMAINING"
    handoff.write_text(json.dumps({"window_handoff": {"recommended_action": "ROTATE_WINDOW", "remaining_plan_ids": ["PLAN-026"], "next_window_args": {"mode": "normal"}}}), encoding="utf-8")
    with pytest.raises(NightForkBombError):
        rotate_autopilot_window(tmp_path, "top_01", handoff, env={"NK_NIGHT_WORKER_ROLE": "night_worker"}, hooks_dir=hooks_dir, brain_dir=brain_dir)
    assert rotate_autopilot_window(tmp_path, "top_01", handoff, env={"NK_IS_SUBAGENT": "1"}, hooks_dir=hooks_dir, brain_dir=brain_dir)["reason_code"] == "ROTATE_WINDOW_LEAF_DENIED"
    cap_cid = "cap_active_01"
    (hooks_dir / f"fastguard_{cap_cid}.json").write_text(json.dumps({"is_autopilot_capsule": "1", "verified_capsule_prompt_sha": "a" * 64}), encoding="utf-8")
    assert rotate_autopilot_window(tmp_path, cap_cid, handoff, env={}, hooks_dir=hooks_dir, brain_dir=brain_dir)["reason_code"] == "ROTATE_WINDOW_CAPSULE_DENIED"
    top_cid = "top_orch_01"
    assert rotate_autopilot_window(tmp_path, top_cid, handoff, env={}, hooks_dir=hooks_dir, brain_dir=brain_dir)["reason_code"] == "MODEL_INHERIT_UNRESOLVED"
    (hooks_dir / f"fastguard_{top_cid}.json").write_text(json.dumps({"modelName": "gemini-2.5-pro"}), encoding="utf-8")
    captured: Dict[str, Any] = {}
    monkeypatch.setattr(nq_mod, "_ap_bridge_ls_post", lambda m, b, **kw: (captured.update(method=m, body=dict(b)) or {"conversation": {"id": "new_win_01", "state": {"runState": "RUN_STATE_RUNNING"}}}))
    ok_res = rotate_autopilot_window(tmp_path, top_cid, handoff, env={"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:41234", "ANTIGRAVITY_CSRF_TOKEN": "tok-xyz-secret"}, hooks_dir=hooks_dir, brain_dir=brain_dir)
    assert ok_res["passed"] is True and ok_res["model"] == "gemini-2.5-pro" and ok_res["new_conv_id"] == "new_win_01"
    assert captured["method"] == "CreateConversation" and "projectId" not in captured["body"]
    assert "tok-xyz-secret" not in json.dumps(ok_res)

    # Reversed order: concrete model first, 'auto' last -> must skip 'auto'
    tp = brain_dir / top_cid / ".system_generated" / "logs" / "transcript_full.jsonl"
    tp.parent.mkdir(parents=True, exist_ok=True)
    tp.write_text(json.dumps({"type": "PLANNER_RESPONSE", "model": "claude-sonnet-4-5"}) + "\n" + json.dumps({"type": "PLANNER_RESPONSE", "model": "auto"}) + "\n", encoding="utf-8")
    res_tp = rotate_autopilot_window(tmp_path, top_cid, handoff, env={"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:41234", "ANTIGRAVITY_CSRF_TOKEN": "tok-never-echo"}, hooks_dir=hooks_dir, brain_dir=brain_dir)
    assert res_tp["model"] == "claude-sonnet-4-5"

    # auto-only transcript without fastguard fallback -> MODEL_INHERIT_UNRESOLVED
    auto_cid = "top_auto_only"
    tp_a = brain_dir / auto_cid / ".system_generated" / "logs" / "transcript_full.jsonl"
    tp_a.parent.mkdir(parents=True, exist_ok=True)
    tp_a.write_text(json.dumps({"type": "PLANNER_RESPONSE", "model": "auto"}) + "\n", encoding="utf-8")
    assert rotate_autopilot_window(tmp_path, auto_cid, handoff, env={}, hooks_dir=hooks_dir, brain_dir=brain_dir)["reason_code"] == "MODEL_INHERIT_UNRESOLVED"


def test_r2_runner_cleanup_popen_cancel_and_usage_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = _load_runner_mod()

    # R2-26: _cleanup_sidecar graceful shutdown + stream close when returncode is None
    proc = _FakeProc([], rc=None)  # type: ignore[arg-type]
    sent_buf: list[str] = []
    orig_close = proc.stdin.close

    def _capture_close() -> None:
        sent_buf.append(proc.stdin.getvalue())
        orig_close()

    proc.stdin.close = _capture_close  # type: ignore[method-assign]
    pyc_dir = Path(tempfile.mkdtemp(prefix="nk_ap_cln_"))
    runner._cleanup_sidecar(proc, pyc_dir, had_error=False, tok="a" * 64)
    assert sent_buf and '"op": "shutdown"' in sent_buf[0]
    assert proc.stdin.closed and proc.stdout.closed and not pyc_dir.exists()

    # R2-26: _spawn_sidecar cleans pyc_dir on Popen error
    created_dirs: list[Path] = []
    orig_mkdtemp = tempfile.mkdtemp

    def _track_mkdtemp(*a: Any, **kw: Any) -> str:
        d = orig_mkdtemp(*a, **kw)
        created_dirs.append(Path(d))
        return d

    monkeypatch.setattr(tempfile, "mkdtemp", _track_mkdtemp)
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: (_ for _ in ()).throw(OSError("spawn fail")))
    zpath = tmp_path / "core.pyz"
    zpath.write_bytes(b"z")
    with pytest.raises(OSError, match="spawn fail"):
        runner._spawn_sidecar(zpath, tmp_path)
    assert created_dirs and not created_dirs[0].exists()

    # R2-26: untrusted workspace/scripts/nk_night_queue.py ignored; missing hub script fails closed
    fake_ws = tmp_path / "ws"
    (fake_ws / "scripts").mkdir(parents=True)
    (fake_ws / "scripts" / "nk_night_queue.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    iso_runner = tmp_path / "isolated" / "a" / "b" / "autopilot_runner.py"
    iso_runner.parent.mkdir(parents=True)
    runner.__file__ = str(iso_runner)
    with pytest.raises(RuntimeError, match="CAPSULE_LEASE_SCRIPT_MISSING"):
        runner._capsule_lease_op("--ap-issue-capsule-lease", {"parent_cid": "p", "prompt_sha256": "0" * 64}, workspace=fake_ws)

    # R2-20: traversal cid rejected & Gemini promptTokenCount not double-counted
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert runner._read_child_usage("../evil") == {}
    g_cid = "child_gem_01"
    tp = tmp_path / ".gemini" / "antigravity" / "brain" / g_cid / ".system_generated" / "logs" / "transcript_full.jsonl"
    tp.parent.mkdir(parents=True, exist_ok=True)
    tp.write_text(json.dumps({"type": "PLANNER_RESPONSE", "usageMetadata": {"promptTokenCount": 100000, "cachedContentTokenCount": 90000, "candidatesTokenCount": 1000}}) + "\n", encoding="utf-8")
    assert runner._read_child_usage(g_cid) == {"input_tokens": 10000, "cache_read_tokens": 90000, "output_tokens": 1000}

    # R2-17: asyncio.CancelledError propagates AND locks orphan child with timed_out=True
    rev_calls: list[Dict[str, Any]] = []

    def _fake_lease(flag: str, payload: Dict[str, Any], workspace: Any = None) -> Dict[str, Any]:
        if flag == "--ap-issue-capsule-lease":
            return {"lease_path": str(tmp_path / "ap_capsule_c.json"), "nonce": "12345678"}
        rev_calls.append(payload)
        return {"status": "OK"}

    monkeypatch.setattr(runner, "_capsule_lease_op", _fake_lease)

    class _BlockAwait:
        conversation_id = "child_cancel_01"

        def __await__(self):
            return asyncio.sleep(10).__await__()

    async def _run_cancel() -> None:
        task = asyncio.create_task(runner._run_agent_guarded(
            lambda **_kw: _BlockAwait(),
            {"stage": "builder", "prompt_capsule": "cancel test", "timeout_sec": 30},
            conv_id="parent_01", workspace=tmp_path,
        ))
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run_cancel())
    assert rev_calls and rev_calls[0]["timed_out"] is True and rev_calls[0]["child_cid"] == "child_cancel_01"
