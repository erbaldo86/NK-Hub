# -*- coding: utf-8 -*-
# [ROLE]: Regression suite for worker-fence/v1 TTL, owner_pid pruning, and cross-repo scoping.
"""Regression suite for worker-fence/v1 TTL, owner_pid pruning, and cross-repo parallel scoping."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parents[1]
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

import nk_worker_fence
from _internal.nk_hook_gate import worker_fence_helpers as wfh
from _internal.nk_hook_gate import worker_fence_state as wfs


def _mk_test_key(tmp_path: Path, name: str = "fence.key") -> Path:
    kp = tmp_path / name
    kp.write_text(bytes([0x34] * 32).hex(), encoding="utf-8")
    return kp


def _find_dead_pid() -> int:
    for cand in range(999_996, 900_000, -4):
        if not wfh.is_pid_alive(cand):
            return cand
    raise RuntimeError("No dead PID candidate found")


@pytest.mark.fast
def test_worker_fence_ttl_7200_accepted_and_over_cap_rejected(tmp_path: Path) -> None:
    """F-02: MAX_TTL_SEC is 7200.0; ttl<=7200 accepted and ttl>7200 rejected fail-closed."""
    repo, hooks = tmp_path / "repo_ttl", tmp_path / "hooks_ttl"
    repo.mkdir()
    hooks.mkdir()
    kp = _mk_test_key(tmp_path, "ttl.key")

    assert wfh.MAX_TTL_SEC == 7200.0
    out_ok, rc_ok = wfs.issue_worker_fence(
        repo,
        {"lane_id": "l7200", "mode": "lane_write", "write_allow": ["src/**"], "ttl_sec": 7200.0},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_ok == 0 and out_ok["ok"] is True
    fid = str(out_ok["fence_id"])

    out_over, rc_over = wfs.issue_worker_fence(
        repo,
        {"lane_id": "l7201", "mode": "lane_write", "write_allow": ["src/**"], "ttl_sec": 7200.1},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_over == 2 and out_over["error_code"] == "FENCE_BAD_REQUEST"
    rev, rc_rev = wfs.revoke_worker_fence(
        repo,
        {"fence_id": fid},
        hooks_dir=hooks,
        key_file=str(kp),
        require_key_match=True,
        env={},
    )
    assert rc_rev == 0 and rev["removed"] is True


@pytest.mark.fast
def test_worker_fence_owner_pid_saved_and_cli_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """RT-12: owner_pid persisted in signed fence JSON with CLI --owner-pid and validation."""
    repo, hooks = tmp_path / "repo_pid", tmp_path / "hooks_pid"
    repo.mkdir()
    hooks.mkdir()
    kp = _mk_test_key(tmp_path, "pid.key")
    monkeypatch.delenv("WORKER_FENCE_CONTEXT", raising=False)
    monkeypatch.delenv("NK_IS_SUBAGENT", raising=False)

    out_api, rc_api = wfs.issue_worker_fence(
        repo,
        {"lane_id": "lapi", "mode": "readonly", "ttl_sec": 120},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_api == 0 and out_api["owner_pid"] == os.getpid()
    doc_api = json.loads((hooks / f"{out_api['fence_id']}.json").read_text(encoding="utf-8"))
    assert doc_api["owner_pid"] == os.getpid()

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"lane_id": "lcli", "ttl_sec": 120})))
    rc_cli = nk_worker_fence.main(
        [
            "fence-issue",
            "--root",
            str(repo),
            "--hooks-dir",
            str(hooks),
            "--key-file",
            str(kp),
            "--require-key-match",
            "--owner-pid",
            str(os.getpid()),
        ]
    )
    cli_out = json.loads(capsys.readouterr().out.strip())
    assert rc_cli == 0 and cli_out["owner_pid"] == os.getpid()

    for bad_pid in (0, -7, True, "123"):
        out_b, rc_b = wfs.issue_worker_fence(
            repo,
            {"lane_id": "lbad", "mode": "readonly", "ttl_sec": 60, "owner_pid": bad_pid},
            hooks_dir=hooks,
            key_file=str(kp),
            env={},
        )
        assert rc_b == 2 and out_b["error_code"] == "FENCE_BAD_REQUEST"


@pytest.mark.fast
def test_worker_fence_dead_owner_pid_pruned(tmp_path: Path) -> None:
    """RT-12: fences whose owner_pid is dead are deterministically unlinked."""
    repo, hooks = tmp_path / "repo_pr", tmp_path / "hooks_pr"
    repo.mkdir()
    hooks.mkdir()
    kp = _mk_test_key(tmp_path, "pr.key")
    dead_pid = _find_dead_pid()
    assert wfh.is_pid_alive(os.getpid()) is True
    assert wfh.is_pid_alive(dead_pid) is False

    out_dead, rc_dead = wfs.issue_worker_fence(
        repo,
        {"lane_id": "ldead", "mode": "readonly", "ttl_sec": 300, "owner_pid": dead_pid},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_dead == 0
    dead_fp = hooks / f"{out_dead['fence_id']}.json"
    assert dead_fp.is_file()

    st_after = wfs.status_worker_fence(repo, hooks_dir=hooks, key_file=str(kp))
    assert st_after["ok"] is True
    assert st_after["active"] is False
    assert st_after["count"] == 0
    assert not dead_fp.exists()


@pytest.mark.fast
def test_worker_fence_live_owner_pid_preserved_and_expired_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RT-12: live owner_pid fence is retained even after expiry (FENCE_EXPIRED)."""
    repo, hooks = tmp_path / "repo_live", tmp_path / "hooks_live"
    repo.mkdir()
    hooks.mkdir()
    kp = _mk_test_key(tmp_path, "live.key")

    out_live, rc_live = wfs.issue_worker_fence(
        repo,
        {"lane_id": "llive", "mode": "readonly", "ttl_sec": 300, "owner_pid": os.getpid()},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_live == 0
    live_fp = hooks / f"{out_live['fence_id']}.json"
    st_live = wfs.status_worker_fence(repo, hooks_dir=hooks, key_file=str(kp))
    assert st_live["active"] is True
    assert st_live["count"] == 1
    assert live_fp.is_file()

    base_t = time.time()
    monkeypatch.setattr(wfh.time, "time", lambda: base_t + 999.0)
    exp_res, exp_rc = wfs.check_worker_fence_write(repo, "a.py", hooks_dir=hooks, key_file=str(kp))
    assert exp_rc == 2
    assert exp_res["error_code"] == "FENCE_EXPIRED"
    assert live_fp.is_file()
    monkeypatch.undo()
    wfs.revoke_worker_fence(
        repo,
        {"fence_id": out_live["fence_id"]},
        hooks_dir=hooks,
        key_file=str(kp),
        require_key_match=True,
        env={},
    )


@pytest.mark.fast
def test_worker_fence_legacy_no_pid_and_tampered_never_pruned(tmp_path: Path) -> None:
    """RT-12: fences without owner_pid or with invalid HMAC are never auto-pruned."""
    repo, hooks = tmp_path / "repo_leg", tmp_path / "hooks_leg"
    repo.mkdir()
    hooks.mkdir()
    kp = _mk_test_key(tmp_path, "leg.key")
    key_bytes = wfh.load_fence_key(repo, str(kp), require_explicit=True)
    repo_h = wfh.repo_path_hash12(repo.resolve())
    fid = f"wf_{repo_h}_abcdef012345"
    legacy_doc = {
        "schema": wfh.SCHEMA,
        "fence_id": fid,
        "repo_h12": repo_h,
        "lane_id": "legacy1",
        "mode": "readonly",
        "conv_id": "",
        "write_allow": [],
        "dropbox_dir": "",
        "issued_at": time.time(),
        "expires_at": time.time() + 300.0,
    }
    legacy_doc["hmac_sha256"] = wfh.sign_fence(key_bytes, legacy_doc)
    leg_fp = hooks / f"{fid}.json"
    leg_fp.write_text(json.dumps(legacy_doc), encoding="utf-8")

    st_leg = wfs.status_worker_fence(repo, hooks_dir=hooks, key_file=str(kp))
    assert st_leg["active"] is True and st_leg["count"] == 1 and leg_fp.is_file()
    chk_leg, rc_leg = wfs.check_worker_fence_write(repo, "x.py", hooks_dir=hooks, key_file=str(kp))
    assert rc_leg == 2 and chk_leg["error_code"] == "FENCE_READONLY_VIOLATION"

    dead_pid = _find_dead_pid()
    tampered = dict(legacy_doc, owner_pid=dead_pid)
    leg_fp.write_text(json.dumps(tampered), encoding="utf-8")
    chk_t, rc_t = wfs.check_worker_fence_write(repo, "x.py", hooks_dir=hooks, key_file=str(kp))
    assert rc_t == 2 and chk_t["error_code"] == "FENCE_HMAC_INVALID" and leg_fp.is_file()


@pytest.mark.fast
def test_worker_fence_cross_repo_parallel_target_scoping(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F-12/RT-18: conv_id=='' applies target fence strictly to ancestor eff_root."""
    repo_a, repo_b, hooks = tmp_path / "repo_a", tmp_path / "repo_b", tmp_path / "hooks_t"
    for d in (repo_a, repo_b, hooks):
        d.mkdir()
    kp = _mk_test_key(tmp_path, "xt.key")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    out_a, rc_a = wfs.issue_worker_fence(
        repo_a,
        {"lane_id": "la", "mode": "lane_write", "write_allow": ["src/**"], "ttl_sec": 300},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    out_b, rc_b = wfs.issue_worker_fence(
        repo_b,
        {"lane_id": "lb", "mode": "lane_write", "write_allow": ["app/**"], "ttl_sec": 300},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert (rc_a, rc_b) == (0, 0)
    ok_a = str(repo_a / ".staging" / "lanes" / "la" / "src" / "ok.py")
    ok_b = str(repo_b / ".staging" / "lanes" / "lb" / "app" / "ok.py")
    bad_b = str(repo_b / "app" / "pwn.py")
    assert wfs.evaluate_worker_fence_pretool("", [ok_a], "", repo_a) is None
    assert wfs.evaluate_worker_fence_pretool("", [ok_a, ok_b], "", repo_a) is None

    den_abs = wfs.evaluate_worker_fence_pretool("", [bad_b], "", repo_a) or {}
    assert den_abs.get("reason_code") == "FENCE_WRITE_OUTSIDE_LANE"
    den_rel = wfs.evaluate_worker_fence_pretool("", ["../repo_b/app/pwn.py"], "", repo_a) or {}
    assert den_rel.get("reason_code") in ("FENCE_PATH_ESCAPE", "FENCE_WRITE_OUTSIDE_LANE")
    den_mix = wfs.evaluate_worker_fence_pretool("", [ok_a, bad_b], "", repo_a) or {}
    assert den_mix.get("reason_code") == "FENCE_WRITE_OUTSIDE_LANE"
    den_esc = wfs.evaluate_worker_fence_pretool("", ["../escape.py"], "", repo_a) or {}
    assert den_esc.get("reason_code") == "FENCE_PATH_ESCAPE"

    wfs.revoke_worker_fence(
        repo_a,
        {"fence_id": out_a["fence_id"]},
        hooks_dir=hooks,
        key_file=str(kp),
        require_key_match=True,
        env={},
    )
    den_unfen = wfs.evaluate_worker_fence_pretool("", ["../repo_b/app/pwn.py"], "", repo_a) or {}
    assert den_unfen.get("decision") == "deny"
    wfs.revoke_worker_fence(
        repo_b,
        {"fence_id": out_b["fence_id"]},
        hooks_dir=hooks,
        key_file=str(kp),
        require_key_match=True,
        env={},
    )


@pytest.mark.fast
def test_worker_fence_cross_repo_parallel_cmd_ro_allowed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F-12/RT-18: sibling fence must NOT block RO commands on current or sibling repo."""
    repo_a, repo_b, hooks = tmp_path / "repo_a", tmp_path / "repo_b", tmp_path / "hooks_ro"
    for d in (repo_a, repo_b, hooks):
        d.mkdir()
    kp = _mk_test_key(tmp_path, "xro.key")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    out_b, rc_b = wfs.issue_worker_fence(
        repo_b,
        {"lane_id": "lbro", "mode": "readonly", "ttl_sec": 300},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_b == 0

    ro_cmds = (
        "git status",
        f"git -C {repo_b} status",
        "git -C ../repo_b diff",
        f"Get-Content {repo_b / 'README.md'}",
        f"Get-Content {repo_b / 'README.md'} | Select-Object -First 5",
        f"rg pattern {repo_b / 'src'}",
        f"Set-Location {repo_b}; git status",
    )
    for cmd in ro_cmds:
        assert wfs.evaluate_worker_fence_pretool("", [], cmd, repo_a) is None, cmd

    wfs.revoke_worker_fence(
        repo_b,
        {"fence_id": out_b["fence_id"]},
        hooks_dir=hooks,
        key_file=str(kp),
        require_key_match=True,
        env={},
    )


@pytest.mark.fast
def test_worker_fence_cross_repo_parallel_cmd_mutating_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RT-18: mutating shell commands from repo_a targeting fenced sibling repo_b fail closed."""
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    repo_sp = tmp_path / "repo space"
    hooks = tmp_path / "hooks_mut"
    for d in (repo_a, repo_b, repo_sp, hooks):
        d.mkdir()
    kp = _mk_test_key(tmp_path, "xmut.key")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    out_lw, rc_lw = wfs.issue_worker_fence(
        repo_b,
        {"lane_id": "lblw", "mode": "lane_write", "write_allow": ["src/**"], "ttl_sec": 300},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    out_sp, rc_sp = wfs.issue_worker_fence(
        repo_sp,
        {"lane_id": "lsp", "mode": "readonly", "ttl_sec": 300},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_lw == 0 and rc_sp == 0

    mut_cmds = (
        f"git -C {repo_b} commit -m pwn",
        "git -C ../repo_b commit -m pwn",
        f"Set-Content {repo_b / 'src' / 'pwn.py'} hi",
        "echo pwn > ../repo_b/src/pwn.py",
        f"Remove-Item {repo_b / 'src' / 'app.py'}",
        f"Set-Location {repo_b}; git commit -m pwn",
        f"Set-Location {repo_b}; Set-Content pwn.py hi",
        f"python -c \"open(r'{repo_b / 'pwn.py'}', 'w').write('x')\"",
        f"ruff check --fix {repo_b / 'src'}",
        f"git status; echo pwn > {repo_b / 'pwn.py'}",
        f'git -C "{repo_sp}" commit -m pwn',
    )
    for cmd in mut_cmds:
        dec = wfs.evaluate_worker_fence_pretool("", [], cmd, repo_a)
        assert dec is not None and dec["decision"] == "deny", (cmd, dec)

    for r, o in ((repo_b, out_lw), (repo_sp, out_sp)):
        wfs.revoke_worker_fence(
            r,
            {"fence_id": o["fence_id"]},
            hooks_dir=hooks,
            key_file=str(kp),
            require_key_match=True,
            env={},
        )


@pytest.mark.fast
def test_worker_fence_dual_parallel_repos_ro_and_reparse_prune_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RT-12/RT-18: dual fenced repos allow cross-repo RO, block cross-repo writes & reparse."""
    repo_a, repo_b, hooks = tmp_path / "repo_da", tmp_path / "repo_db", tmp_path / "hooks_dual"
    for d in (repo_a, repo_b, hooks):
        d.mkdir()
    kp = _mk_test_key(tmp_path, "dual.key")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    out_a, rc_a = wfs.issue_worker_fence(
        repo_a,
        {"lane_id": "lda", "mode": "lane_write", "write_allow": ["src/**"], "ttl_sec": 300},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    out_b, rc_b = wfs.issue_worker_fence(
        repo_b,
        {"lane_id": "ldb", "mode": "readonly", "ttl_sec": 300},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_a == 0 and rc_b == 0
    assert wfs.evaluate_worker_fence_pretool("", [], f"git -C {repo_b} status", repo_a) is None
    assert wfs.evaluate_worker_fence_pretool("", [], "git -C ../repo_db diff", repo_a) is None
    den_b = wfs.evaluate_worker_fence_pretool("", [], f"git -C {repo_b} commit -m pwn", repo_a)
    assert den_b is not None and den_b["reason_code"] == "FENCE_CMD_FORBIDDEN"

    dead_pid = _find_dead_pid()
    fake_doc = {
        "fence_id": out_b["fence_id"],
        "repo_h12": wfh.repo_path_hash12(repo_b.resolve()),
        "owner_pid": dead_pid,
    }
    monkeypatch.setattr(wfh, "is_reparse_or_junc", lambda _p: True)
    pruned = wfh.prune_dead_owner_fence(hooks / f"{out_b['fence_id']}.json", fake_doc, hooks)
    assert pruned is False
    monkeypatch.undo()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    for r, o in ((repo_a, out_a), (repo_b, out_b)):
        wfs.revoke_worker_fence(
            r,
            {"fence_id": o["fence_id"]},
            hooks_dir=hooks,
            key_file=str(kp),
            require_key_match=True,
            env={},
        )


@pytest.mark.integration
def test_worker_fence_cli_subprocess_owner_pid_and_dead_child_prune(tmp_path: Path) -> None:
    """RT-12 integration: CLI subprocess binds live parent PID; dead child PID gets pruned."""
    repo, hooks = tmp_path / "repo_sub", tmp_path / "hooks_sub"
    repo.mkdir()
    hooks.mkdir()
    kp = _mk_test_key(tmp_path, "sub.key")
    cli = str(HUB_ROOT / "scripts" / "nk_worker_fence.py")
    proc = subprocess.run(
        [
            sys.executable,
            cli,
            "fence-issue",
            "--root",
            str(repo),
            "--hooks-dir",
            str(hooks),
            "--key-file",
            str(kp),
            "--require-key-match",
        ],
        input=json.dumps({"lane_id": "lsub", "mode": "readonly", "ttl_sec": 7200}),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    issued = json.loads(proc.stdout.strip())
    assert issued["owner_pid"] == os.getpid()
    assert wfs.status_worker_fence(repo, hooks_dir=hooks, key_file=str(kp))["active"] is True
    wfs.revoke_worker_fence(
        repo,
        {"fence_id": issued["fence_id"]},
        hooks_dir=hooks,
        key_file=str(kp),
        require_key_match=True,
        env={},
    )
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait(timeout=10)
    out_d, rc_d = wfs.issue_worker_fence(
        repo,
        {"lane_id": "ldc", "mode": "readonly", "ttl_sec": 300, "owner_pid": int(child.pid)},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_d == 0
    assert wfs.status_worker_fence(repo, hooks_dir=hooks, key_file=str(kp))["active"] is False
    assert not (hooks / f"{out_d['fence_id']}.json").exists()
