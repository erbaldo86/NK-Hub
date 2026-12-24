# -*- coding: utf-8 -*-
"""Domain suite: sovereign worker-fence/v1 CLI, EX-06 HMAC state, PreToolUse in-band & fast-path bailout."""
from __future__ import annotations

import io
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

import nk_worker_fence
from _internal.nk_hook_gate import worker_fence_state as wfs


def _mk_key(tmp_path: Path, name: str = "fence.key", content: str | None = None) -> Path:
    kp = tmp_path / name
    kp.write_text(content if content is not None else bytes([0x12] * 32).hex(), encoding="utf-8")
    return kp


def _cli(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv: list[str], stdin_obj: dict | None = None) -> tuple[int, dict]:
    if stdin_obj is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(stdin_obj)))
    rc = nk_worker_fence.main(argv)
    out = json.loads(capsys.readouterr().out.strip())
    return rc, out


@pytest.mark.fast
def test_worker_fence_cli_lane_write_and_hardening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, hooks, drop = tmp_path / "repo", tmp_path / "hooks", tmp_path / "drop"
    repo.mkdir()
    hooks.mkdir()
    drop.mkdir()
    kp = _mk_key(tmp_path)
    monkeypatch.delenv("WORKER_FENCE_CONTEXT", raising=False)
    monkeypatch.delenv("NK_IS_SUBAGENT", raising=False)

    rc, out = _cli(monkeypatch, capsys, ["fence-check-write", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--target-path", "a.py"])
    assert rc == 0 and out["note"] == "FENCE_INACTIVE"

    for bad_req in (
        {"lane_id": ".", "mode": "lane_write"},
        {"lane_id": "..", "mode": "lane_write"},
        {"lane_id": "ok", "mode": "lane_write", "ttl_sec": "nan"},
        {"lane_id": "ok", "mode": "lane_write", "ttl_sec": True},
        {"lane_id": "ok", "mode": "lane_write", "ttl_sec": 0},
        {"lane_id": "ok", "mode": "lane_write", "write_allow": "src/**"},
        {"lane_id": "ok", "mode": "bogus"},
    ):
        rc_b, out_b = _cli(monkeypatch, capsys, ["fence-issue", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--require-key-match"], bad_req)
        assert rc_b == 2 and out_b["error_code"] == "FENCE_BAD_REQUEST", bad_req

    rc_e, out_e = _cli(monkeypatch, capsys, ["fence-issue", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--require-key-match"], {"lane_id": "l_empty", "mode": "lane_write", "write_allow": [], "ttl_sec": 120})
    assert rc_e == 0
    rc_ec, out_ec = _cli(monkeypatch, capsys, ["fence-check-write", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--target-path", ".staging/lanes/l_empty/app.py"])
    assert rc_ec == 2 and out_ec["error_code"] == "FENCE_SCOPE_DENIED"
    rc_er, out_er = _cli(monkeypatch, capsys, ["fence-revoke", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--require-key-match"], {"fence_id": out_e["fence_id"]})
    assert rc_er == 0 and out_er["removed"] is True

    rc_i, out_i = _cli(monkeypatch, capsys, ["fence-issue", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--require-key-match"], {"lane_id": "l1", "mode": "lane_write", "write_allow": ["src/**"], "dropbox_dir": str(drop), "ttl_sec": 120})
    assert rc_i == 0
    fid = out_i["fence_id"]

    rc_s, out_s = _cli(monkeypatch, capsys, ["fence-status", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp)])
    assert rc_s == 0 and out_s["active"] is True and out_s["count"] == 1

    assert _cli(monkeypatch, capsys, ["fence-check-write", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--target-path", ".staging/lanes/l1/src/app.py"])[0] == 0
    assert _cli(monkeypatch, capsys, ["fence-check-write", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--target-path", str(drop / "receipt.json")])[0] == 0

    for tgt, code in (
        ("src/app.py", "FENCE_WRITE_OUTSIDE_LANE"),
        (".staging/lanes/l1/../../escape.py", "FENCE_PATH_ESCAPE"),
        (".staging/lanes/l1/tests/conftest.py", "FENCE_PROTECTED_FILE"),
        (".staging/lanes/l1/docs/a.md", "FENCE_SCOPE_DENIED"),
    ):
        rc_d, out_d = _cli(monkeypatch, capsys, ["fence-check-write", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--target-path", tgt])
        assert rc_d == 2 and out_d["error_code"] == code, (tgt, out_d)
    assert _cli(monkeypatch, capsys, ["fence-check-cmd", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--cmd", "python scripts/nk_worker_fence.py fence-revoke"])[1]["error_code"] == "FENCE_CMD_FORBIDDEN"
    assert _cli(monkeypatch, capsys, ["fence-check-cmd", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--cmd", "pytest -q"])[0] == 0

    forged = _mk_key(tmp_path, "forged.key", bytes([0xCD] * 32).hex())
    monkeypatch.setenv("WORKER_FENCE_CONTEXT", "1")
    assert _cli(monkeypatch, capsys, ["fence-revoke", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--require-key-match"], {"fence_id": fid})[1]["error_code"] == "FENCE_CALLER_DENIED"
    assert _cli(monkeypatch, capsys, ["fence-issue", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp)], {"lane_id": "l2"})[1]["error_code"] == "FENCE_CALLER_DENIED"
    monkeypatch.delenv("WORKER_FENCE_CONTEXT")
    assert _cli(monkeypatch, capsys, ["fence-revoke", "--root", str(repo), "--hooks-dir", str(hooks), "--require-key-match"], {"fence_id": fid})[1]["error_code"] == "FENCE_REVOKE_UNAUTHORIZED"
    assert _cli(monkeypatch, capsys, ["fence-revoke", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(forged), "--require-key-match"], {"fence_id": fid})[1]["error_code"] == "FENCE_REVOKE_UNAUTHORIZED"
    assert _cli(monkeypatch, capsys, ["fence-revoke", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--require-key-match"], {"fence_id": ""})[1]["error_code"] == "FENCE_ID_MISMATCH"
    assert _cli(monkeypatch, capsys, ["fence-revoke", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--require-key-match"], {"fence_id": fid})[0] == 0
    assert _cli(monkeypatch, capsys, ["fence-revoke", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--require-key-match"], {"fence_id": fid})[1]["removed"] is False


@pytest.mark.fast
def test_worker_fence_readonly_expiry_tamper_and_explicit_wildcard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from _internal.nk_hook_gate import worker_fence_helpers as wfh

    repo, hooks = tmp_path / "repo_ro", tmp_path / "hooks_ro"
    repo.mkdir()
    hooks.mkdir()
    kp = _mk_key(tmp_path)
    out_r, rc_r = wfs.issue_worker_fence(repo, {"lane_id": "lro", "mode": "readonly", "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    assert rc_r == 0
    assert wfs.check_worker_fence_write(repo, "app.py", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_READONLY_VIOLATION"
    assert wfs.check_worker_fence_write(repo, ".staging/lanes/lro/app.py", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_READONLY_VIOLATION"
    assert wfs.check_worker_fence_cmd(repo, "git commit -m x", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_CMD_FORBIDDEN"
    assert wfs.check_worker_fence_cmd(repo, "pytest -q", hooks_dir=hooks, key_file=str(kp))[1] == 0

    fp = hooks / f"{out_r['fence_id']}.json"
    tampered = json.loads(fp.read_text(encoding="utf-8"))
    tampered["mode"] = "lane_write"
    fp.write_text(json.dumps(tampered), encoding="utf-8")
    assert wfs.check_worker_fence_write(repo, ".staging/lanes/lro/app.py", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_HMAC_INVALID"
    fp.unlink()

    base_t = time.time()
    out_x, rc_x = wfs.issue_worker_fence(repo, {"lane_id": "lx", "mode": "lane_write", "write_allow": ["**"], "ttl_sec": 30}, hooks_dir=hooks, key_file=str(kp), env={})
    assert rc_x == 0
    assert wfs.check_worker_fence_write(repo, ".staging/lanes/lx/any.py", hooks_dir=hooks, key_file=str(kp))[1] == 0
    monkeypatch.setattr(wfh.time, "time", lambda: base_t + 60.0)
    assert wfs.check_worker_fence_write(repo, ".staging/lanes/lx/any.py", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_EXPIRED"
    assert wfs.check_worker_fence_cmd(repo, "pytest -q", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_EXPIRED"
    assert wfs.revoke_worker_fence(repo, {"fence_id": out_x["fence_id"]}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})[1] == 0

    (hooks / "wf_badname.json").write_text("{}", encoding="utf-8")
    assert wfs.check_worker_fence_write(repo, "x.py", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_HMAC_INVALID"
    assert wfs.check_worker_fence_cmd(repo, "pytest", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_HMAC_INVALID"


@pytest.mark.fast
def test_worker_fence_inband_pretool_fastpath_bailout_and_isolated_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import nk_hook_gate as nhg_cli
    from _internal.nk_hook_gate.cli_dispatch import _has_active_worker_fence
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    hooks, key_p = tmp_path / "hooks_ib", _mk_key(tmp_path, "ib.key")
    hooks.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_p))
    assert nhg_cli._inline_has_active_worker_fence() is False
    assert _has_active_worker_fence() is False
    assert wfs.has_active_worker_fence() is False

    out_ib, rc_ib = wfs.issue_worker_fence(tmp_path, {"lane_id": "lib", "mode": "readonly", "conv_id": "c_ib", "ttl_sec": 60}, hooks_dir=hooks, key_file=str(key_p), env={})
    assert rc_ib == 0
    assert nhg_cli._inline_has_active_worker_fence() is True
    assert _has_active_worker_fence() is True
    assert wfs.has_active_worker_fence() is True

    dec_w = evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"path": str(tmp_path / ".staging/lanes/lib/a.py")}}, project_root=tmp_path, conv_id="c_ib")
    assert dec_w["decision"] == "deny" and dec_w["reason_code"] == "FENCE_READONLY_VIOLATION"
    dec_c = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "git commit -m nope"}}, project_root=tmp_path, conv_id="c_ib")
    assert dec_c["decision"] == "deny" and dec_c["reason_code"] == "FENCE_CMD_FORBIDDEN"
    assert wfs.revoke_worker_fence(tmp_path, {"fence_id": out_ib["fence_id"]}, hooks_dir=hooks, key_file=str(key_p), require_key_match=True, env={})[1] == 0


@pytest.mark.integration
def test_worker_fence_isolated_stdlib_import() -> None:
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", f"import sys; sys.path.insert(0, {str(HUB_ROOT / 'scripts')!r}); import nk_worker_fence, _internal.nk_hook_gate.worker_fence_state"],
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.fast
def test_worker_fence_rsi_r1_closures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from _internal.nk_hook_gate import worker_fence_helpers as wfh
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    hub, ext, hooks, drop = tmp_path / "hub", tmp_path / "ext", tmp_path / "hooks", tmp_path / "drop"
    for d in (hub, ext, hooks, drop):
        d.mkdir()
    kp = _mk_key(tmp_path, "r1.key")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    monkeypatch.setattr(wfs, "atomic_write_json", lambda *_a, **_kw: (False, "disk_full"))
    out_wf, rc_wf = wfs.issue_worker_fence(ext, {"lane_id": "lwf", "mode": "readonly", "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    assert rc_wf == 2 and out_wf["error_code"] == "FENCE_WRITE_FAILED"
    monkeypatch.undo()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    out_ext, rc_ext = wfs.issue_worker_fence(ext, {"lane_id": "lext", "mode": "readonly", "conv_id": "c_ext", "dropbox_dir": str(drop), "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    assert rc_ext == 0
    ext_fid = out_ext["fence_id"]
    dec_ew = evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"path": str(ext / "src" / "pwn.py")}}, project_root=hub, conv_id="c_ext")
    assert dec_ew["decision"] == "deny" and dec_ew["reason_code"] == "FENCE_READONLY_VIOLATION"
    dec_ec = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "git commit -m pwn"}}, project_root=hub, conv_id="c_ext")
    assert dec_ec["decision"] == "deny" and dec_ec["reason_code"] == "FENCE_CMD_FORBIDDEN"

    rev_x, rc_rx = wfs.revoke_worker_fence(hub, {"fence_id": ext_fid}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})
    assert rc_rx == 2 and rev_x["error_code"] == "FENCE_ID_MISMATCH"
    assert wfs.check_worker_fence_write(ext, str(drop), conv_id="c_ext", hooks_dir=hooks, key_file=str(kp))[1] == 2
    assert wfs.check_worker_fence_write(ext, str(drop / "evil.py"), conv_id="c_ext", hooks_dir=hooks, key_file=str(kp))[1] == 2
    assert wfs.check_worker_fence_write(ext, str(drop / "conftest.py"), conv_id="c_ext", hooks_dir=hooks, key_file=str(kp))[1] == 2
    assert wfs.check_worker_fence_write(ext, str(drop / "receipt.json"), conv_id="c_ext", hooks_dir=hooks, key_file=str(kp))[1] == 0
    assert wfs.revoke_worker_fence(ext, {"fence_id": ext_fid}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})[1] == 0

    out_lw, _ = wfs.issue_worker_fence(ext, {"lane_id": "llw", "mode": "lane_write", "write_allow": ["src/*.py"], "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    for bad_t in (
        ".staging/lanes/llw/tests/conftest.py.",
        ".staging/lanes/llw/tests/conftest.py::$DATA",
        ".staging/lanes/llw/nk_tracking/governance_lock.json.",
        ".staging/lanes/llw/nk_tracking/tensor_rsi_lock.json",
        ".staging/lanes/llw/src/sub/deep.py",
    ):
        assert wfs.check_worker_fence_write(ext, bad_t, hooks_dir=hooks, key_file=str(kp))[1] == 2, bad_t
    assert wfs.check_worker_fence_write(ext, ".staging/lanes/llw/src/top.py", hooks_dir=hooks, key_file=str(kp))[1] == 0
    assert wfs.check_worker_fence_cmd(ext, "Set-Content .staging/lanes/llw/tests/conftest.py x", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_PROTECTED_FILE"
    assert wfs.revoke_worker_fence(ext, {"fence_id": out_lw["fence_id"]}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})[1] == 0

    for bad_ro in ("git  commit -m x", "git -C . push", "ri secret.txt", "ac a.txt x", "python -c \"open('a','w').write('x')\"", "rm\tfile.txt", "git add ."):
        assert wfh.is_cmd_safe_ro(bad_ro) is False, bad_ro
    for ok_ro in ("pytest -q", "git -C . status", "git diff", "Get-Content README.md"):
        assert wfh.is_cmd_safe_ro(ok_ro) is True, ok_ro

    for bad_cli in (
        'python -c "import nk_worker_fence" -h',
        'python -c "from _internal.nk_hook_gate.worker_fence_state import revoke_worker_fence"',
        "python -c \"import importlib; importlib.import_module('nk_worker_'+'fence').main(['fence-revoke'])\"",
        '& ("scripts/nk_worker_" + "fence.py") fence-revoke',
        "cmd /c nk_worker^_fence.py fence-revoke",
        "python evil.py --tag nk_worker_fence fence-status",
    ):
        dec = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": bad_cli}}, project_root=hub)
        assert dec["decision"] == "deny" and dec["reason_code"] == "WORKER_FENCE_CLI_DENIED", (bad_cli, dec)


@pytest.mark.fast
def test_worker_fence_hub_r1_and_con_r1_01_regressions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import nk_hook_gate as nhg_cli
    from _internal.nk_hook_gate import worker_fence_helpers as wfh
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    repo_a, repo_b, hooks = tmp_path / "repo_a", tmp_path / "repo_b", tmp_path / "hooks_hr1"
    for d in (repo_a, repo_b, hooks):
        d.mkdir()
    kp = _mk_key(tmp_path, "hr1.key")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    # HUB-R1-01: % expansion, pytest -p/-c/--rootdir/--junitxml, git --textconv/--ext-diff
    assert wfh.is_cmd_safe_ro("echo %PATH%") is False
    for bad_flag in (
        "pytest -p myplugin", "pytest -c evil.ini", "pytest --rootdir=/tmp", "pytest --basetemp=/tmp/b",
        "pytest --junitxml=out.xml", "pytest --log-file=a.log", "git diff --textconv", "git diff --ext-diff=x",
    ):
        assert wfh.is_cmd_safe_ro(bad_flag) is False, bad_flag

    # HUB-R1-02: python -Bc, python3.12 -c, node -e, non-redirection write outside lane
    out_lw, _ = wfs.issue_worker_fence(repo_a, {"lane_id": "lw1", "mode": "lane_write", "write_allow": ["src/**"], "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    for bad_c in (
        'python -Bc "print(1)"',
        'python3.12 -c "print(1)"',
        'node -e "process.exit(0)"',
        "Set-Content outside.txt hi",
    ):
        assert wfs.check_worker_fence_cmd(repo_a, bad_c, hooks_dir=hooks, key_file=str(kp))[1] == 2, bad_c
    assert wfs.revoke_worker_fence(repo_a, {"fence_id": out_lw["fence_id"]}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})[1] == 0

    # HUB-R1-03: unrelated expired fence from another repo/conv does NOT poison unrelated call
    base_t = time.time()
    out_exp, _ = wfs.issue_worker_fence(repo_b, {"lane_id": "lexp", "mode": "readonly", "conv_id": "other_c", "ttl_sec": 10}, hooks_dir=hooks, key_file=str(kp), env={})
    monkeypatch.setattr(wfh.time, "time", lambda: base_t + 99.0)
    assert wfs.evaluate_worker_fence_pretool("my_c", [], "git status", repo_a) is None
    monkeypatch.undo()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))
    assert wfs.revoke_worker_fence(repo_b, {"fence_id": out_exp["fence_id"]}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})[1] == 0

    # CON-R1-01: dropbox_dir inside target_root or NK Proget/Online rejected
    assert wfs.issue_worker_fence(repo_a, {"lane_id": "ldb1", "mode": "readonly", "dropbox_dir": str(repo_a / "nk_tracking"), "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})[1] == 2
    assert wfs.issue_worker_fence(repo_a, {"lane_id": "ldb2", "mode": "readonly", "dropbox_dir": str(tmp_path / "NK Proget" / "Online" / "d"), "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})[1] == 2

    # HUB-R1-04: unexpanded %VAR% in NK_HOOKS_TEMP_DIR fails closed
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", "%UNSET_NK_VAR%/hooks")
    assert nhg_cli._inline_has_active_worker_fence() is True
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))

    # HUB-R1-05: POSIX/PS var split denied & fake suffix script denied
    for bad_ev in (
        'a=nk_worker_; b=fence; python scripts/$a$b.py fence-revoke',
        '$env:a="nk_worker_"; $env:b="fence"; python "scripts/$env:a$env:b.py" fence-revoke',
        "python evil_nk_worker_fence.py fence-status",
    ):
        assert evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": bad_ev}}, project_root=repo_a)["decision"] == "deny", bad_ev

    # HUB-R1-06: passive RO inspection of scripts/nk_worker_fence.py allowed
    for ok_ro in (
        "git diff scripts/nk_worker_fence.py",
        "ruff check scripts/nk_worker_fence.py",
        "python scripts/nk_verify_engine.py --run-deterministic --files scripts/nk_worker_fence.py",
        "python -X utf8 scripts/nk_verify_engine.py --run-deterministic --files scripts/nk_worker_fence.py",
        "python scripts/ast_guard_validator.py --target scripts/nk_worker_fence.py",
    ):
        dec = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": ok_ro}}, project_root=repo_a)
        assert dec["decision"] == "allow", (ok_ro, dec)

    # HUB-R2-02..07: lane copy escape, pytest -qp/--junit-xml/external/git --outp, -ec/bash/os.remove, conv_id=""/rel cross-repo, set "v="/${env:v}
    out_lw2, _ = wfs.issue_worker_fence(repo_a, {"lane_id": "lw2", "mode": "lane_write", "write_allow": ["src/**"], "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    for bad_lw in (
        "cp .staging/lanes/lw2/src/ok.py scripts/pwn.py",
        "Copy-Item .staging/lanes/lw2/src/ok.py outside.py",
        "powershell -ec SQBFAFgA",
        "bash -c 'echo x'",
        'python -c "import os; os.remove(\'outside.py\')"',
    ):
        assert wfs.check_worker_fence_cmd(repo_a, bad_lw, hooks_dir=hooks, key_file=str(kp))[1] == 2, bad_lw
    assert wfs.revoke_worker_fence(repo_a, {"fence_id": out_lw2["fence_id"]}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})[1] == 0
    for bad_ro in ("pytest -qp evil_plugin", "pytest --junit-xml=out.xml", f"pytest {tmp_path / 'ext_test.py'}", "git diff --outp=out.txt"):
        assert wfh.is_cmd_safe_ro(bad_ro, root=repo_a) is False, bad_ro
    out_cb, _ = wfs.issue_worker_fence(repo_a, {"lane_id": "lcb", "mode": "readonly", "conv_id": "w_conv", "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    assert wfs.evaluate_worker_fence_pretool("", [], "git push", repo_a) is not None
    assert wfs.revoke_worker_fence(repo_a, {"fence_id": out_cb["fence_id"]}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})[1] == 0
    for bad_ev2 in (
        'cmd /c set "a=nk_worker_" & set "b=fence" & python scripts/%a%%b%.py fence-revoke',
        '${env:a}="nk_worker_"; ${env:b}="fence"; python "scripts/${env:a}${env:b}.py" fence-revoke',
        "python C:/tmp/evil/scripts/nk_worker_fence.py fence-status",
        "git -c diff.py.textconv=evil diff scripts/nk_worker_fence.py",
        "ruff check -c evil.toml scripts/nk_worker_fence.py",
        "bandit --ini evil.ini scripts/nk_worker_fence.py",
        "mypy --txt-report out scripts/nk_worker_fence.py",
    ):
        assert evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": bad_ev2}}, project_root=repo_a)["decision"] == "deny", bad_ev2


@pytest.mark.fast
def test_worker_fence_cross_repo_cmd_path_ancestor_matching(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    kp = tmp_path / "gov.key"
    kp.write_bytes(b"Z" * 32)
    hub = tmp_path / "hub"
    ext = tmp_path / "ext"
    hub.mkdir()
    ext.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))
    out, rc = wfs.issue_worker_fence(ext, {"lane_id": "xrepo", "mode": "readonly", "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    assert rc == 0
    dec_abs = wfs.evaluate_worker_fence_pretool("", [], f"git -C {ext} commit -m pwn", hub)
    assert dec_abs is not None
    assert dec_abs["decision"] == "deny"
    assert dec_abs["reason_code"] == "FENCE_CMD_FORBIDDEN"
    dec_rel = wfs.evaluate_worker_fence_pretool("", [], "git -C ../ext commit -m pwn", hub)
    assert dec_rel is not None
    assert dec_rel["decision"] == "deny"
    assert dec_rel["reason_code"] == "FENCE_CMD_FORBIDDEN"
    assert wfs.revoke_worker_fence(ext, {"fence_id": out["fence_id"]}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})[1] == 0
