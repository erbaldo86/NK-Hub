# -*- coding: utf-8 -*-
"""Test E2E Integration WS-2: real git init/commit/push hygiene su EXTERNAL_APP e ONLINE_READONLY."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from _internal.nk_common import oracle_lock as ol, session_grant_store as sgs
from _internal.nk_sovereign_mcp import execute_nk_git_push

pytestmark = [pytest.mark.integration, pytest.mark.grid_g3]


def _exec_git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, check=True)


def _git_commit(repo: Path, msg: str) -> subprocess.CompletedProcess[str]:
    return _exec_git(repo, "-c", "user.email=ws2@example.com", "-c", "user.name=WS2 Bot", "commit", "-m", msg)


def test_external_git_push_hygiene_e2e(tmp_path: Path) -> None:
    """Verifica git_push EXTERNAL_APP: dirty tree, secret block (.env/.pem/key), .env.example allow, oracle_lock e bare push."""
    key_p = Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"])
    key_p.write_bytes(b"ws2_secret_key_material_0123456789")
    bare = tmp_path / "remote.git"
    _exec_git(tmp_path, "init", "--bare", str(bare))
    ext = tmp_path / "ext_push_app"
    ext.mkdir()
    _exec_git(ext, "init", "-b", "main")
    _exec_git(ext, "remote", "add", "origin", str(bare))
    (ext / "src").mkdir()
    (ext / "tests").mkdir()
    (ext / "src" / "main.py").write_text("OK = True\n", encoding="utf-8")
    (ext / "tests" / "test_m.py").write_text("def test_m() -> None:\n    assert True\n", encoding="utf-8")
    (ext / ".env.example").write_text("PORT=8000\n", encoding="utf-8")
    _exec_git(ext, "add", ".")
    _git_commit(ext, "init")

    sgs.issue_session_grant(ext, "cid_ws2_push", "a" * 64, "b" * 64, key_path=key_p, allowed_tier="TIER_ALL")
    (ext / "untracked.txt").write_text("dirty\n", encoding="utf-8")
    assert execute_nk_git_push({"remote": "origin", "branch": "main"}, ext, "cid_ws2_push")["reason"] == "GIT_PUSH_EXTERNAL_DIRTY_TREE"
    (ext / "untracked.txt").unlink()

    ok_res = execute_nk_git_push({"remote": "origin", "branch": "main", "set_upstream": True}, ext, "cid_ws2_push")
    assert (ok_res["status"], ok_res["reason"]) == ("OK", "ok")

    (ext / ".env").write_text("SECRET=1\n", encoding="utf-8")
    _exec_git(ext, "add", ".env")
    _git_commit(ext, "add env")
    assert execute_nk_git_push({"remote": "origin", "branch": "main"}, ext, "cid_ws2_push")["reason"] == "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
    (ext / ".env").unlink()
    (ext / "src" / "leak.txt").write_text("-----BEGIN PRIVATE KEY-----\nabc\n", encoding="utf-8")
    _exec_git(ext, "add", "-A")
    _exec_git(ext, "-c", "user.email=ws2@example.com", "-c", "user.name=WS2 Bot", "commit", "--amend", "-m", "add key marker")
    assert execute_nk_git_push({"remote": "origin", "branch": "main"}, ext, "cid_ws2_push")["reason"] == "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"

    (ext / "src" / "leak.txt").unlink()
    (ext / "nk_tracking").mkdir(exist_ok=True)
    ol.write_oracle_lock_manifest(ext / "nk_tracking" / "oracle_lock.json", ext / "tests", ol.scan_directory_lf_hashes(ext / "tests"))
    _exec_git(ext, "add", "-A")
    _exec_git(ext, "-c", "user.email=ws2@example.com", "-c", "user.name=WS2 Bot", "commit", "--amend", "-m", "remove leak and add oracle lock")
    assert execute_nk_git_push({"remote": "origin", "branch": "main", "dry_run": True}, ext, "cid_ws2_push")["status"] == "OK"

    (ext / "tests" / "test_m.py").write_text("def test_m() -> None:\n    assert 1 == 2\n", encoding="utf-8")
    _exec_git(ext, "add", "tests/test_m.py")
    _git_commit(ext, "drift tests")
    assert execute_nk_git_push({"remote": "origin", "branch": "main", "dry_run": True}, ext, "cid_ws2_push")["reason"] == "GIT_PUSH_LOCK_DRIFT_DENIED"

    ro_app = tmp_path / "NK Proget" / "Online" / "ReadOnlyApp"
    (ro_app / "src").mkdir(parents=True)
    assert execute_nk_git_push({"remote": "origin", "branch": "main"}, ro_app, "cid_ws2_push")["reason"] == "GIT_PUSH_ONLINE_READONLY_DENIED"
