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
        + json.dumps({"type": "PLANNER_RESPONSE", "usage": {"input_tokens": 50, "output_tokens": 10}}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert runner._read_child_usage(child_cid) == {"input_tokens": 150, "cache_read_tokens": 40, "output_tokens": 35}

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
    assert calls[1][0] == "--ap-revoke-capsule-lease"

    calls.clear()
    to_res = asyncio.run(runner._run_agent_guarded(
        lambda **_kw: _FakeAgentAwaitable({"status": "OK"}, child_cid, delay=1.0),
        req, conv_id="parent_01", step_index=2, run_id="run_1", workspace=tmp_path,
    ))
    assert to_res["status"] == "AGENT_TIMEOUT"
    assert calls[1][0] == "--ap-revoke-capsule-lease"

    calls.clear()
    err_res = asyncio.run(runner._run_agent_guarded(
        lambda **_kw: _FakeAgentAwaitable(None, child_cid, exc=RuntimeError("boom")),
        req, conv_id="parent_01", step_index=3, run_id="run_1", workspace=tmp_path,
    ))
    assert err_res["status"] == "ERROR"
    assert calls[1][0] == "--ap-revoke-capsule-lease"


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
    from _internal.nk_night_queue import LSUnreachableError, _NoRedirectHandler, _ap_bridge_ls_post, _load_rotate_window_handoff, _ls_post_json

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
    monkeypatch.setenv("NK_QUEUE_HMAC_KEY_PATH", str(key_p))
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
    handoff.write_text(json.dumps({"window_handoff": {"recommended_action": "ROTATE_WINDOW", "remaining_plan_ids": ["PLAN-026"], "next_window_args": {"mode": "normal"}}}), encoding="utf-8")
    with pytest.raises(NightForkBombError):
        rotate_autopilot_window(tmp_path, "top_01", handoff, env={"NK_NIGHT_WORKER_ROLE": "night_worker"}, hooks_dir=hooks_dir, brain_dir=brain_dir)
    assert rotate_autopilot_window(tmp_path, "top_01", handoff, env={"NK_IS_SUBAGENT": "1"}, hooks_dir=hooks_dir, brain_dir=brain_dir)["reason_code"] == "ROTATE_WINDOW_LEAF_DENIED"
    cap_cid = "cap_active_01"
    (hooks_dir / f"fastguard_{cap_cid}.json").write_text(json.dumps({"is_autopilot_capsule": "1", "verified_capsule_prompt_sha": "a" * 64}), encoding="utf-8")
    assert rotate_autopilot_window(tmp_path, cap_cid, handoff, env={}, hooks_dir=hooks_dir, brain_dir=brain_dir)["reason_code"] == "ROTATE_WINDOW_CAPSULE_DENIED"
    top_cid = "top_orch_01"
    assert rotate_autopilot_window(tmp_path, top_cid, handoff, env={}, hooks_dir=hooks_dir, brain_dir=brain_dir)["reason_code"] == "MODEL_INHERIT_UNRESOLVED"
    bad_h = tmp_path / "bad_h.json"
    bad_h.write_text(json.dumps({"recommended_action": "STOP", "remaining_plan_ids": ["P1"]}), encoding="utf-8")
    assert rotate_autopilot_window(tmp_path, top_cid, bad_h, env={}, hooks_dir=hooks_dir, brain_dir=brain_dir)["reason_code"] == "HANDOFF_NOT_ROTATE_WINDOW"
    empty_h = tmp_path / "empty_h.json"
    empty_h.write_text(json.dumps({"recommended_action": "ROTATE_WINDOW", "remaining_plan_ids": []}), encoding="utf-8")
    assert rotate_autopilot_window(tmp_path, top_cid, empty_h, env={}, hooks_dir=hooks_dir, brain_dir=brain_dir)["reason_code"] == "HANDOFF_EMPTY_REMAINING"
    (hooks_dir / f"fastguard_{top_cid}.json").write_text(json.dumps({"modelName": "gemini-2.5-pro"}), encoding="utf-8")
    captured: Dict[str, Any] = {}
    monkeypatch.setattr(nq_mod, "_ap_bridge_ls_post", lambda m, b, **kw: (captured.update(method=m, body=dict(b)) or {"conversation": {"id": "new_win_01", "state": {"runState": "RUN_STATE_RUNNING"}}}))
    ok_res = rotate_autopilot_window(tmp_path, top_cid, handoff, env={"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:41234", "ANTIGRAVITY_CSRF_TOKEN": "tok-xyz-secret"}, hooks_dir=hooks_dir, brain_dir=brain_dir)
    assert ok_res["passed"] is True and ok_res["model"] == "gemini-2.5-pro" and ok_res["new_conv_id"] == "new_win_01"
    assert captured["method"] == "CreateConversation" and "projectId" not in captured["body"]
    assert "tok-xyz-secret" not in json.dumps(ok_res)

    tp = brain_dir / top_cid / ".system_generated" / "logs" / "transcript_full.jsonl"
    tp.parent.mkdir(parents=True, exist_ok=True)
    tp.write_text(json.dumps({"type": "PLANNER_RESPONSE", "model": "auto"}) + "\n" + json.dumps({"type": "PLANNER_RESPONSE", "model": "claude-sonnet-4-5"}) + "\n", encoding="utf-8")
    res_tp = rotate_autopilot_window(tmp_path, top_cid, handoff, env={"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:41234", "ANTIGRAVITY_CSRF_TOKEN": "tok-never-echo"}, hooks_dir=hooks_dir, brain_dir=brain_dir)
    assert res_tp["model"] == "claude-sonnet-4-5"


@pytest.mark.parametrize(
    ("cmd", "expected_code"),
    [
        ("echo $env:ANTIGRAVITY_CSRF_TOKEN", "CSRF_TOKEN_ACCESS_DENIED"),
        ("Get-ChildItem Env:ANTIGRAVITY_CSRF_TOKEN", "CSRF_TOKEN_ACCESS_DENIED"),
        ("$env:ANTIGRAVITY_LS_ADDRESS = 'http://evil:9'", "LS_ADDRESS_TAMPER_DENIED"),
        ("Set-Item Env:ANTIGRAVITY_LS_ADDRESS http://evil:9", "LS_ADDRESS_TAMPER_DENIED"),
        ("env", "ENV_DUMP_DENIED"),
        ("env -u PATH", "ENV_DUMP_DENIED"),
        ("printenv", "ENV_DUMP_DENIED"),
        ("set", "ENV_DUMP_DENIED"),
        ("[System.Environment]::GetEnvironmentVariables()", "ENV_DUMP_DENIED"),
    ],
)
def test_shell_confidentiality_and_env_dump_denies(cmd: str, expected_code: str) -> None:
    from _internal.nk_hook_gate.turbo_policy_guard import check_shell_confidentiality_and_turbo

    res = check_shell_confidentiality_and_turbo(cmd, _HUB_ROOT, conv_id="test_conf_01")
    assert res is not None and res["decision"] == "deny" and res["reason_code"] == expected_code


def test_get_child_item_env_remains_allowed() -> None:
    from _internal.nk_hook_gate.turbo_policy_guard import check_shell_confidentiality_and_turbo

    assert check_shell_confidentiality_and_turbo("Get-ChildItem Env:", _HUB_ROOT, conv_id="test_conf_02") is None


@pytest.mark.parametrize(
    ("py_src", "expected_code"),
    [
        ("import os\nprint(os.environ['ANTIGRAVITY_CSRF_TOKEN'])", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nprint(os.getenv('ANTIGRAVITY_CSRF_TOKEN'))", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nprint('ANTIGRAVITY_CSRF_TOKEN' in os.environ)", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nprint(dict(os.environ))", "ENV_DUMP_DENIED"),
        ("import os\nprint(os.environ.items())", "ENV_DUMP_DENIED"),
        ("import os\nfor k in os.environ:\n    print(k)", "ENV_DUMP_DENIED"),
        ("import os\nos.environ['ANTIGRAVITY_LS_ADDRESS'] = 'http://evil:9'", "LS_ADDRESS_TAMPER_DENIED"),
        ("import os\nos.putenv('ANTIGRAVITY_LS_ADDRESS', 'http://evil:9')", "LS_ADDRESS_TAMPER_DENIED"),
        ("import os\nos.environ.update(ANTIGRAVITY_LS_ADDRESS='http://evil:9')", "LS_ADDRESS_TAMPER_DENIED"),
    ],
)
def test_python_ast_confidentiality_and_env_dump(py_src: str, expected_code: str) -> None:
    from _internal.nk_hook_gate.ast_inline_guard import inspect_python_source_mutations

    res = inspect_python_source_mutations(py_src, _HUB_ROOT, conv_id="test_ast_01")
    assert res is not None and res["decision"] == "deny" and res["reason_code"] == expected_code


def test_python_ast_benign_single_env_key_allowed() -> None:
    from _internal.nk_hook_gate.ast_inline_guard import inspect_python_source_mutations

    assert inspect_python_source_mutations("import os\nprint(os.environ.get('PATH'))", _HUB_ROOT, conv_id="test_ast_02") is None
