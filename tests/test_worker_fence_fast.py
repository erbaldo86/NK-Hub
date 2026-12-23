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


def _mk_key(tmp_path: Path, name: str = "fence.key", content: str = "0123456789abcdef" * 4) -> Path:
    kp = tmp_path / name
    kp.write_text(content, encoding="utf-8")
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
    repo.mkdir(); hooks.mkdir(); drop.mkdir()
    kp = _mk_key(tmp_path)
    monkeypatch.delenv("WORKER_FENCE_CONTEXT", raising=False)
    monkeypatch.delenv("NK_IS_SUBAGENT", raising=False)

    # Inactive fence allows
    rc, out = _cli(monkeypatch, capsys, ["fence-check-write", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--target-path", "a.py"])
    assert rc == 0 and out["note"] == "FENCE_INACTIVE"

    # Bad requests: lane_id=".", "..", NaN ttl, non-list write_allow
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

    # Empty write_allow MUST fail closed (FENCE_SCOPE_DENIED)
    rc_e, out_e = _cli(monkeypatch, capsys, ["fence-issue", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--require-key-match"], {"lane_id": "l_empty", "mode": "lane_write", "write_allow": [], "ttl_sec": 120})
    assert rc_e == 0
    rc_ec, out_ec = _cli(monkeypatch, capsys, ["fence-check-write", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--target-path", ".staging/lanes/l_empty/app.py"])
    assert rc_ec == 2 and out_ec["error_code"] == "FENCE_SCOPE_DENIED"
    rc_er, out_er = _cli(monkeypatch, capsys, ["fence-revoke", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--require-key-match"], {"fence_id": out_e["fence_id"]})
    assert rc_er == 0 and out_er["removed"] is True

    # Valid scoped lane_write fence
    rc_i, out_i = _cli(monkeypatch, capsys, ["fence-issue", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--require-key-match"], {"lane_id": "l1", "mode": "lane_write", "write_allow": ["src/**"], "dropbox_dir": str(drop), "ttl_sec": 120})
    assert rc_i == 0
    fid = out_i["fence_id"]

    # Status shows active
    rc_s, out_s = _cli(monkeypatch, capsys, ["fence-status", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp)])
    assert rc_s == 0 and out_s["active"] is True and out_s["count"] == 1

    # In-lane allowed + dropbox allowed
    assert _cli(monkeypatch, capsys, ["fence-check-write", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--target-path", ".staging/lanes/l1/src/app.py"])[0] == 0
    assert _cli(monkeypatch, capsys, ["fence-check-write", "--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp), "--target-path", str(drop / "receipt.json")])[0] == 0

    # Denies: outside lane, traversal, conftest, out of scope, forbidden cmd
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

    # Revoke security: worker env, missing key, forged key, bad/empty fence_id
    forged = _mk_key(tmp_path, "forged.key", "fedcba9876543210" * 4)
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
    repo.mkdir(); hooks.mkdir()
    kp = _mk_key(tmp_path)
    out_r, rc_r = wfs.issue_worker_fence(repo, {"lane_id": "lro", "mode": "readonly", "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    assert rc_r == 0
    assert wfs.check_worker_fence_write(repo, "app.py", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_READONLY_VIOLATION"
    assert wfs.check_worker_fence_write(repo, ".staging/lanes/lro/app.py", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_READONLY_VIOLATION"
    assert wfs.check_worker_fence_cmd(repo, "git commit -m x", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_CMD_FORBIDDEN"
    assert wfs.check_worker_fence_cmd(repo, "pytest -q", hooks_dir=hooks, key_file=str(kp))[1] == 0

    # Tampered HMAC fails closed
    fp = hooks / f"{out_r['fence_id']}.json"
    tampered = json.loads(fp.read_text(encoding="utf-8"))
    tampered["mode"] = "lane_write"
    fp.write_text(json.dumps(tampered), encoding="utf-8")
    assert wfs.check_worker_fence_write(repo, ".staging/lanes/lro/app.py", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_HMAC_INVALID"
    fp.unlink()

    # Expired fence fails closed (deterministic clock advance, zero sleep)
    base_t = time.time()
    out_x, rc_x = wfs.issue_worker_fence(repo, {"lane_id": "lx", "mode": "lane_write", "write_allow": ["**"], "ttl_sec": 30}, hooks_dir=hooks, key_file=str(kp), env={})
    assert rc_x == 0
    assert wfs.check_worker_fence_write(repo, ".staging/lanes/lx/any.py", hooks_dir=hooks, key_file=str(kp))[1] == 0
    monkeypatch.setattr(wfh.time, "time", lambda: base_t + 60.0)
    assert wfs.check_worker_fence_write(repo, ".staging/lanes/lx/any.py", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_EXPIRED"
    assert wfs.check_worker_fence_cmd(repo, "pytest -q", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_EXPIRED"
    assert wfs.revoke_worker_fence(repo, {"fence_id": out_x["fence_id"]}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})[1] == 0

    # Corrupt fence filename fails closed
    (hooks / "wf_badname.json").write_text("{}", encoding="utf-8")
    assert wfs.check_worker_fence_write(repo, "x.py", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_HMAC_INVALID"
    assert wfs.check_worker_fence_cmd(repo, "pytest", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_HMAC_INVALID"


@pytest.mark.fast
def test_worker_fence_inband_pretool_fastpath_bailout_and_isolated_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import scripts.nk_hook_gate as nhg_cli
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

    # In-band PreToolUse denies write and mutating cmd when fence active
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

    # B-2: failed atomic_write_json MUST fail closed
    monkeypatch.setattr(wfs, "atomic_write_json", lambda *_a, **_kw: (False, "disk_full"))
    out_wf, rc_wf = wfs.issue_worker_fence(ext, {"lane_id": "lwf", "mode": "readonly", "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    assert rc_wf == 2 and out_wf["error_code"] == "FENCE_WRITE_FAILED"
    monkeypatch.undo()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    # B-1: cross-repo fence bound to conv_id enforced when project_root is NK_Hub
    out_ext, rc_ext = wfs.issue_worker_fence(ext, {"lane_id": "lext", "mode": "readonly", "conv_id": "c_ext", "dropbox_dir": str(drop), "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    assert rc_ext == 0
    ext_fid = out_ext["fence_id"]
    dec_ew = evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"path": str(ext / "src" / "pwn.py")}}, project_root=hub, conv_id="c_ext")
    assert dec_ew["decision"] == "deny" and dec_ew["reason_code"] == "FENCE_READONLY_VIOLATION"
    dec_ec = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "git commit -m pwn"}}, project_root=hub, conv_id="c_ext")
    assert dec_ec["decision"] == "deny" and dec_ec["reason_code"] == "FENCE_CMD_FORBIDDEN"

    # M-3: cross-repo revoke refused
    rev_x, rc_rx = wfs.revoke_worker_fence(hub, {"fence_id": ext_fid}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})
    assert rc_rx == 2 and rev_x["error_code"] == "FENCE_ID_MISMATCH"
    # m-1: dropbox exact dir & non-json in readonly denied; json allowed; protected denied
    assert wfs.check_worker_fence_write(ext, str(drop), conv_id="c_ext", hooks_dir=hooks, key_file=str(kp))[1] == 2
    assert wfs.check_worker_fence_write(ext, str(drop / "evil.py"), conv_id="c_ext", hooks_dir=hooks, key_file=str(kp))[1] == 2
    assert wfs.check_worker_fence_write(ext, str(drop / "conftest.py"), conv_id="c_ext", hooks_dir=hooks, key_file=str(kp))[1] == 2
    assert wfs.check_worker_fence_write(ext, str(drop / "receipt.json"), conv_id="c_ext", hooks_dir=hooks, key_file=str(kp))[1] == 0
    assert wfs.revoke_worker_fence(ext, {"fence_id": ext_fid}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})[1] == 0

    # M-2 & m-4: trailing-dot, NTFS ADS, tensor_rsi_lock, and segment-aware glob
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

    # M-4: RO allowlist blocks disguised mutations and allows pure git -C status / pytest
    for bad_ro in ("git  commit -m x", "git -C . push", "ri secret.txt", "ac a.txt x", "python -c \"open('a','w').write('x')\"", "rm\tfile.txt", "git add ."):
        assert wfh.is_cmd_safe_ro(bad_ro) is False, bad_ro
    for ok_ro in ("pytest -q", "git -C . status", "git diff", "Get-Content README.md"):
        assert wfh.is_cmd_safe_ro(ok_ro) is True, ok_ro

    # M-1: write_gate blocks obfuscated & internal-module invocations of worker_fence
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

    # m-3: renamed fence file for another repo fails closed
    out_r, _ = wfs.issue_worker_fence(hub, {"lane_id": "lren", "mode": "readonly", "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    orig_fp = hooks / f"{out_r['fence_id']}.json"
    fake_fp = hooks / f"wf_{wfh.repo_path_hash12(ext.resolve())}_deadbeef0000.json"
    fake_fp.write_text(orig_fp.read_text(encoding="utf-8"), encoding="utf-8")
    assert wfh.verify_fence_file(fake_fp, ext, str(kp), False)[1] == "FENCE_HMAC_INVALID"
    fake_fp.unlink()
    orig_fp.unlink()


@pytest.mark.fast
def test_worker_fence_rsi_r2_closures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from _internal.nk_hook_gate import worker_fence_helpers as wfh
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    hub, hooks = tmp_path / "hub_r2", tmp_path / "hooks_r2"
    hub.mkdir()
    hooks.mkdir()
    kp = _mk_key(tmp_path, "r2.key")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    # R2-m1: cross-segment PS/cmd variable split denied; pure RO + unrelated cmd allowed
    dec_split = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '$x="nk_worker_"; $y="fence"; python "scripts/$x$y.py" fence-revoke'}}, project_root=hub)
    assert dec_split["decision"] == "deny" and dec_split["reason_code"] == "WORKER_FENCE_CLI_DENIED"
    dec_cmd_split = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'set a=nk_worker_&set b=fence&python scripts/%a%%b%.py fence-revoke'}}, project_root=hub)
    assert dec_cmd_split["decision"] == "deny" and dec_cmd_split["reason_code"] == "WORKER_FENCE_CLI_DENIED"
    dec_ro_ok = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Content scripts/nk_worker_fence.py; git status"}}, project_root=hub)
    assert dec_ro_ok["decision"] == "allow"

    # R2-m2: python -m pytest -o / --override-ini blocked in readonly mode
    assert wfh.is_cmd_safe_ro('python -m pytest -o addopts=""') is False
    assert wfh.is_cmd_safe_ro("python -b -m pytest --override-ini=x=1") is False
    assert wfh.is_cmd_safe_ro("python -m pytest -q") is True
    assert wfh.is_cmd_safe_ro("python -b -m pytest -q") is True

    # R2-m3: holdout/commit_train/python -c mutations and out-of-scope lane shell writes denied
    out_lw, rc_lw = wfs.issue_worker_fence(hub, {"lane_id": "l1", "mode": "lane_write", "write_allow": ["src/**"], "ttl_sec": 60}, hooks_dir=hooks, key_file=str(kp), env={})
    assert rc_lw == 0
    assert wfs.check_worker_fence_cmd(hub, "echo x > .staging/lanes/l1/tests/holdout/a.py", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_PROTECTED_FILE"
    assert wfs.check_worker_fence_cmd(hub, "echo x > .staging/lanes/l1/nk_tracking/commit_train/a.json", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_PROTECTED_FILE"
    assert wfs.check_worker_fence_cmd(hub, "python -c \"open('conftest.py','w').write('x')\"", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_PROTECTED_FILE"
    assert wfs.check_worker_fence_cmd(hub, "Set-Content .staging/lanes/l1/docs/outside_scope.md x", hooks_dir=hooks, key_file=str(kp))[0]["error_code"] == "FENCE_SCOPE_DENIED"
    assert wfs.check_worker_fence_cmd(hub, "Set-Content .staging/lanes/l1/src/ok.py x", hooks_dir=hooks, key_file=str(kp))[1] == 0

    # revoke_worker_fence reparse parity
    monkeypatch.setattr(wfs, "has_reparse_chain", lambda _p: True)
    rev_rp, rc_rp = wfs.revoke_worker_fence(hub, {"fence_id": out_lw["fence_id"]}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})
    assert rc_rp == 2 and rev_rp["error_code"] == "FENCE_PATH_ESCAPE"
    monkeypatch.undo()
    assert wfs.revoke_worker_fence(hub, {"fence_id": out_lw["fence_id"]}, hooks_dir=hooks, key_file=str(kp), require_key_match=True, env={})[1] == 0
