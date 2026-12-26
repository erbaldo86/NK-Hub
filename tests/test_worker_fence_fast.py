# -*- coding: utf-8 -*-
"""Domain suite: sovereign worker-fence/v1 CLI, EX-06 HMAC state, and RO verifier allowlist."""

from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path
from typing import Any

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


def _cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    stdin_obj: dict | None = None,
) -> tuple[int, dict]:
    if stdin_obj is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(stdin_obj)))
    rc = nk_worker_fence.main(argv)
    out = json.loads(capsys.readouterr().out.strip())
    return rc, out


@pytest.mark.fast
def test_worker_fence_cli_lane_write_and_hardening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, hooks, drop = tmp_path / "repo", tmp_path / "hooks", tmp_path / "drop"
    repo.mkdir()
    hooks.mkdir()
    drop.mkdir()
    kp = _mk_key(tmp_path)
    monkeypatch.delenv("WORKER_FENCE_CONTEXT", raising=False)
    monkeypatch.delenv("NK_IS_SUBAGENT", raising=False)
    base = ["--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(kp)]
    req_key = [*base, "--require-key-match"]

    rc, out = _cli(monkeypatch, capsys, ["fence-check-write", *base, "--target-path", "a.py"])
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
        rc_b, out_b = _cli(monkeypatch, capsys, ["fence-issue", *req_key], bad_req)
        assert rc_b == 2 and out_b["error_code"] == "FENCE_BAD_REQUEST", bad_req

    rc_e, out_e = _cli(
        monkeypatch,
        capsys,
        ["fence-issue", *req_key],
        {"lane_id": "l_empty", "mode": "lane_write", "write_allow": [], "ttl_sec": 120},
    )
    assert rc_e == 0
    rc_ec, out_ec = _cli(
        monkeypatch,
        capsys,
        ["fence-check-write", *base, "--target-path", ".staging/lanes/l_empty/app.py"],
    )
    assert rc_ec == 2 and out_ec["error_code"] == "FENCE_SCOPE_DENIED"
    rc_er, out_er = _cli(
        monkeypatch, capsys, ["fence-revoke", *req_key], {"fence_id": out_e["fence_id"]}
    )
    assert rc_er == 0 and out_er["removed"] is True

    rc_i, out_i = _cli(
        monkeypatch,
        capsys,
        ["fence-issue", *req_key],
        {
            "lane_id": "l1",
            "mode": "lane_write",
            "write_allow": ["src/**"],
            "dropbox_dir": str(drop),
            "ttl_sec": 120,
        },
    )
    assert rc_i == 0
    fid = out_i["fence_id"]

    rc_s, out_s = _cli(monkeypatch, capsys, ["fence-status", *base])
    assert rc_s == 0 and out_s["active"] is True and out_s["count"] == 1

    assert (
        _cli(
            monkeypatch,
            capsys,
            ["fence-check-write", *base, "--target-path", ".staging/lanes/l1/src/app.py"],
        )[0]
        == 0
    )
    assert (
        _cli(
            monkeypatch,
            capsys,
            ["fence-check-write", *base, "--target-path", str(drop / "receipt.json")],
        )[0]
        == 0
    )

    for tgt, code in (
        ("src/app.py", "FENCE_WRITE_OUTSIDE_LANE"),
        (".staging/lanes/l1/../../escape.py", "FENCE_PATH_ESCAPE"),
        (".staging/lanes/l1/tests/conftest.py", "FENCE_PROTECTED_FILE"),
        (".staging/lanes/l1/docs/a.md", "FENCE_SCOPE_DENIED"),
    ):
        rc_d, out_d = _cli(monkeypatch, capsys, ["fence-check-write", *base, "--target-path", tgt])
        assert rc_d == 2 and out_d["error_code"] == code, (tgt, out_d)
    assert (
        _cli(
            monkeypatch,
            capsys,
            ["fence-check-cmd", *base, "--cmd", "python scripts/nk_worker_fence.py fence-revoke"],
        )[1]["error_code"]
        == "FENCE_CMD_FORBIDDEN"
    )
    assert _cli(monkeypatch, capsys, ["fence-check-cmd", *base, "--cmd", "pytest -q"])[0] == 0

    forged = _mk_key(tmp_path, "forged.key", bytes([0xCD] * 32).hex())
    monkeypatch.setenv("WORKER_FENCE_CONTEXT", "1")
    assert (
        _cli(monkeypatch, capsys, ["fence-revoke", *req_key], {"fence_id": fid})[1]["error_code"]
        == "FENCE_CALLER_DENIED"
    )
    assert (
        _cli(monkeypatch, capsys, ["fence-issue", *base], {"lane_id": "l2"})[1]["error_code"]
        == "FENCE_CALLER_DENIED"
    )
    monkeypatch.delenv("WORKER_FENCE_CONTEXT")
    no_key = ["--root", str(repo), "--hooks-dir", str(hooks), "--require-key-match"]
    forged_args = ["--root", str(repo), "--hooks-dir", str(hooks), "--key-file", str(forged)]
    assert (
        _cli(monkeypatch, capsys, ["fence-revoke", *no_key], {"fence_id": fid})[1]["error_code"]
        == "FENCE_REVOKE_UNAUTHORIZED"
    )
    assert (
        _cli(
            monkeypatch,
            capsys,
            ["fence-revoke", *forged_args, "--require-key-match"],
            {"fence_id": fid},
        )[1]["error_code"]
        == "FENCE_REVOKE_UNAUTHORIZED"
    )
    assert (
        _cli(monkeypatch, capsys, ["fence-revoke", *req_key], {"fence_id": ""})[1]["error_code"]
        == "FENCE_ID_MISMATCH"
    )
    assert _cli(monkeypatch, capsys, ["fence-revoke", *req_key], {"fence_id": fid})[0] == 0
    assert (
        _cli(monkeypatch, capsys, ["fence-revoke", *req_key], {"fence_id": fid})[1]["removed"]
        is False
    )


@pytest.mark.fast
def test_worker_fence_rsi_r1_closures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from _internal.nk_hook_gate import worker_fence_helpers as wfh
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    hub, ext, hooks, drop = (
        tmp_path / "hub",
        tmp_path / "ext",
        tmp_path / "hooks",
        tmp_path / "drop",
    )
    for d in (hub, ext, hooks, drop):
        d.mkdir()
    kp = _mk_key(tmp_path, "r1.key")
    kw: dict[str, Any] = {"hooks_dir": hooks, "key_file": str(kp)}
    iss_kw: dict[str, Any] = {**kw, "env": {}}
    rev_kw: dict[str, Any] = {**kw, "require_key_match": True, "env": {}}
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    monkeypatch.setattr(wfs, "atomic_write_json", lambda *_a, **_kw: (False, "disk_full"))
    out_wf, rc_wf = wfs.issue_worker_fence(
        ext, {"lane_id": "lwf", "mode": "readonly", "ttl_sec": 60}, **iss_kw
    )
    assert rc_wf == 2 and out_wf["error_code"] == "FENCE_WRITE_FAILED"
    monkeypatch.undo()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    ext_req = {
        "lane_id": "lext",
        "mode": "readonly",
        "conv_id": "c_ext",
        "dropbox_dir": str(drop),
        "ttl_sec": 60,
    }
    out_ext, rc_ext = wfs.issue_worker_fence(ext, ext_req, **iss_kw)
    assert rc_ext == 0
    ext_fid = out_ext["fence_id"]
    dec_ew = evaluate_pre_tool_use(
        {"tool_name": "write_file", "tool_input": {"path": str(ext / "src" / "pwn.py")}},
        project_root=hub,
        conv_id="c_ext",
    )
    assert dec_ew["decision"] == "deny" and dec_ew["reason_code"] == "FENCE_READONLY_VIOLATION"
    dec_ec = evaluate_pre_tool_use(
        {"tool_name": "run_command", "tool_input": {"CommandLine": "git commit -m pwn"}},
        project_root=hub,
        conv_id="c_ext",
    )
    assert dec_ec["decision"] == "deny" and dec_ec["reason_code"] == "FENCE_CMD_FORBIDDEN"

    rev_x, rc_rx = wfs.revoke_worker_fence(hub, {"fence_id": ext_fid}, **rev_kw)
    assert rc_rx == 2 and rev_x["error_code"] == "FENCE_ID_MISMATCH"
    assert wfs.check_worker_fence_write(ext, str(drop), conv_id="c_ext", **kw)[1] == 2
    assert wfs.check_worker_fence_write(ext, str(drop / "evil.py"), conv_id="c_ext", **kw)[1] == 2
    assert (
        wfs.check_worker_fence_write(ext, str(drop / "conftest.py"), conv_id="c_ext", **kw)[1] == 2
    )
    assert (
        wfs.check_worker_fence_write(ext, str(drop / "receipt.json"), conv_id="c_ext", **kw)[1] == 0
    )
    assert wfs.revoke_worker_fence(ext, {"fence_id": ext_fid}, **rev_kw)[1] == 0

    out_lw, _ = wfs.issue_worker_fence(
        ext,
        {"lane_id": "llw", "mode": "lane_write", "write_allow": ["src/*.py"], "ttl_sec": 60},
        **iss_kw,
    )
    for bad_t in (
        ".staging/lanes/llw/tests/conftest.py.",
        ".staging/lanes/llw/tests/conftest.py::$DATA",
        ".staging/lanes/llw/nk_tracking/governance_lock.json.",
        ".staging/lanes/llw/nk_tracking/tensor_rsi_lock.json",
        ".staging/lanes/llw/src/sub/deep.py",
    ):
        assert wfs.check_worker_fence_write(ext, bad_t, **kw)[1] == 2, bad_t
    assert wfs.check_worker_fence_write(ext, ".staging/lanes/llw/src/top.py", **kw)[1] == 0
    assert (
        wfs.check_worker_fence_cmd(ext, "Set-Content .staging/lanes/llw/tests/conftest.py x", **kw)[
            0
        ]["error_code"]
        == "FENCE_PROTECTED_FILE"
    )
    assert wfs.revoke_worker_fence(ext, {"fence_id": out_lw["fence_id"]}, **rev_kw)[1] == 0

    for bad_ro in (
        "git  commit -m x",
        "git -C . push",
        "ri secret.txt",
        "ac a.txt x",
        "python -c \"open('a','w').write('x')\"",
        "rm\tfile.txt",
        "git add .",
    ):
        assert wfh.is_cmd_safe_ro(bad_ro) is False, bad_ro
    for ok_ro in ("pytest -q", "git -C . status", "git diff", "Get-Content README.md"):
        assert wfh.is_cmd_safe_ro(ok_ro) is True, ok_ro

    for bad_cli in (
        'python -c "import nk_worker_fence" -h',
        'python -c "from _internal.nk_hook_gate.worker_fence_state import revoke_worker_fence"',
        (
            'python -c "import importlib; '
            "importlib.import_module('nk_worker_'+'fence').main(['fence-revoke'])\""
        ),
        '& ("scripts/nk_worker_" + "fence.py") fence-revoke',
        "cmd /c nk_worker^_fence.py fence-revoke",
        "python evil.py --tag nk_worker_fence fence-status",
    ):
        dec = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": bad_cli}}, project_root=hub
        )
        assert dec["decision"] == "deny" and dec["reason_code"] == "WORKER_FENCE_CLI_DENIED", (
            bad_cli,
            dec,
        )


@pytest.mark.fast
def test_worker_fence_hub_r1_and_con_r1_01_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nk_hook_gate as nhg_cli
    from _internal.nk_hook_gate import worker_fence_helpers as wfh
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    repo_a, repo_b, hooks = tmp_path / "repo_a", tmp_path / "repo_b", tmp_path / "hooks_hr1"
    for d in (repo_a, repo_b, hooks):
        d.mkdir()
    kp = _mk_key(tmp_path, "hr1.key")
    kw: dict[str, Any] = {"hooks_dir": hooks, "key_file": str(kp)}
    iss_kw: dict[str, Any] = {**kw, "env": {}}
    rev_kw: dict[str, Any] = {**kw, "require_key_match": True, "env": {}}
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))

    # HUB-R1-01: % expansion, pytest -p/-c/--rootdir/--junitxml, git --textconv/--ext-diff
    assert wfh.is_cmd_safe_ro("echo %PATH%") is False
    for bad_flag in (
        "pytest -p myplugin",
        "pytest -c evil.ini",
        "pytest --rootdir=/tmp",
        "pytest --basetemp=/tmp/b",
        "pytest --junitxml=out.xml",
        "pytest --log-file=a.log",
        "git diff --textconv",
        "git diff --ext-diff=x",
    ):
        assert wfh.is_cmd_safe_ro(bad_flag) is False, bad_flag

    # HUB-R1-02: python -Bc, python3.12 -c, node -e, non-redirection write outside lane
    out_lw, _ = wfs.issue_worker_fence(
        repo_a,
        {"lane_id": "lw1", "mode": "lane_write", "write_allow": ["src/**"], "ttl_sec": 60},
        **iss_kw,
    )
    for bad_c in (
        'python -Bc "print(1)"',
        'python3.12 -c "print(1)"',
        'node -e "process.exit(0)"',
        "Set-Content outside.txt hi",
    ):
        assert wfs.check_worker_fence_cmd(repo_a, bad_c, **kw)[1] == 2, bad_c
    assert wfs.revoke_worker_fence(repo_a, {"fence_id": out_lw["fence_id"]}, **rev_kw)[1] == 0

    # HUB-R1-03: unrelated expired fence from another repo/conv does NOT poison unrelated call
    base_t = time.time()
    out_exp, _ = wfs.issue_worker_fence(
        repo_b,
        {"lane_id": "lexp", "mode": "readonly", "conv_id": "other_c", "ttl_sec": 10},
        **iss_kw,
    )
    monkeypatch.setattr(wfh.time, "time", lambda: base_t + 99.0)
    assert wfs.evaluate_worker_fence_pretool("my_c", [], "git status", repo_a) is None
    monkeypatch.undo()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))
    assert wfs.revoke_worker_fence(repo_b, {"fence_id": out_exp["fence_id"]}, **rev_kw)[1] == 0

    # CON-R1-01: dropbox_dir inside target_root or NK Proget/Online rejected
    db1 = {
        "lane_id": "ldb1",
        "mode": "readonly",
        "dropbox_dir": str(repo_a / "nk_tracking"),
        "ttl_sec": 60,
    }
    db2 = {
        "lane_id": "ldb2",
        "mode": "readonly",
        "dropbox_dir": str(tmp_path / "NK Proget" / "Online" / "d"),
        "ttl_sec": 60,
    }
    assert wfs.issue_worker_fence(repo_a, db1, **iss_kw)[1] == 2
    assert wfs.issue_worker_fence(repo_a, db2, **iss_kw)[1] == 2

    # HUB-R1-04: unexpanded %VAR% in NK_HOOKS_TEMP_DIR fails closed
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", "%UNSET_NK_VAR%/hooks")
    assert nhg_cli._inline_has_active_worker_fence() is True
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks))

    # HUB-R1-05: POSIX/PS var split denied & fake suffix script denied
    for bad_ev in (
        "a=nk_worker_; b=fence; python scripts/$a$b.py fence-revoke",
        '$env:a="nk_worker_"; $env:b="fence"; python "scripts/$env:a$env:b.py" fence-revoke',
        "python evil_nk_worker_fence.py fence-status",
    ):
        assert (
            evaluate_pre_tool_use(
                {"tool_name": "run_command", "tool_input": {"CommandLine": bad_ev}},
                project_root=repo_a,
            )["decision"]
            == "deny"
        ), bad_ev

    # HUB-R1-06: passive RO inspection of scripts/nk_worker_fence.py allowed
    for ok_ro in (
        "git diff scripts/nk_worker_fence.py",
        "ruff check scripts/nk_worker_fence.py",
        "python scripts/nk_verify_engine.py --run-deterministic --files scripts/nk_worker_fence.py",
        (
            "python -X utf8 scripts/nk_verify_engine.py --run-deterministic --files scripts/"
            "nk_worker_fence.py"
        ),
        "python scripts/ast_guard_validator.py --target scripts/nk_worker_fence.py",
    ):
        dec = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": ok_ro}}, project_root=repo_a
        )
        assert dec["decision"] == "allow", (ok_ro, dec)

    # HUB-R2-02..07: lane copy escape, pytest -qp/--junit-xml/external/git --outp,
    # -ec/bash/os.remove, conv_id=""/rel cross-repo, set "v="/${env:v}
    out_lw2, _ = wfs.issue_worker_fence(
        repo_a,
        {"lane_id": "lw2", "mode": "lane_write", "write_allow": ["src/**"], "ttl_sec": 60},
        **iss_kw,
    )
    for bad_lw in (
        "cp .staging/lanes/lw2/src/ok.py scripts/pwn.py",
        "Copy-Item .staging/lanes/lw2/src/ok.py outside.py",
        "powershell -ec SQBFAFgA",
        "bash -c 'echo x'",
        "python -c \"import os; os.remove('outside.py')\"",
    ):
        assert wfs.check_worker_fence_cmd(repo_a, bad_lw, **kw)[1] == 2, bad_lw
    assert wfs.revoke_worker_fence(repo_a, {"fence_id": out_lw2["fence_id"]}, **rev_kw)[1] == 0
    for bad_ro in (
        "pytest -qp evil_plugin",
        "pytest --junit-xml=out.xml",
        f"pytest {tmp_path / 'ext_test.py'}",
        "git diff --outp=out.txt",
    ):
        assert wfh.is_cmd_safe_ro(bad_ro, root=repo_a) is False, bad_ro
    out_cb, _ = wfs.issue_worker_fence(
        repo_a,
        {"lane_id": "lcb", "mode": "readonly", "conv_id": "w_conv", "ttl_sec": 60},
        **iss_kw,
    )
    assert wfs.evaluate_worker_fence_pretool("", [], "git push", repo_a) is not None
    assert wfs.revoke_worker_fence(repo_a, {"fence_id": out_cb["fence_id"]}, **rev_kw)[1] == 0
    for bad_ev2 in (
        'cmd /c set "a=nk_worker_" & set "b=fence" & python scripts/%a%%b%.py fence-revoke',
        (
            '${env:a}="nk_worker_"; ${env:b}="fence"; python "scripts/'
            '${env:a}${env:b}.py" fence-revoke'
        ),
        "python C:/tmp/evil/scripts/nk_worker_fence.py fence-status",
        "git -c diff.py.textconv=evil diff scripts/nk_worker_fence.py",
        "ruff check -c evil.toml scripts/nk_worker_fence.py",
        "bandit --ini evil.ini scripts/nk_worker_fence.py",
        "mypy --txt-report out scripts/nk_worker_fence.py",
    ):
        assert (
            evaluate_pre_tool_use(
                {"tool_name": "run_command", "tool_input": {"CommandLine": bad_ev2}},
                project_root=repo_a,
            )["decision"]
            == "deny"
        ), bad_ev2


_RO_POSITIVE_CMDS: tuple[str, ...] = (
    "python -V",
    "python --version",
    "python -X utf8 -I -B -P -u -m pytest -q -p no:cacheprovider"
    " tests/test_worker_fence_fast.py::test_ok",
    "python -B -m pytest -pno:warnings --collect-only",
    "python3.12 -Xutf8 -ISBu -m pytest -q -m fast tests/test_worker_fence_fast.py",
    "node --test tests/smoke.test.mjs",
    "node --test --test-only --test-concurrency=2 web/a.test.js",
    "node --test --test-force-exit --test-timeout 5000 --test-shard 1/2"
    " --test-name-pattern smoke --test-skip-pattern slow web/a.test.mjs",
    "ruff check --no-fix scripts/adr_engine.py",
    "ruff format --check scripts/",
    "python -B -m ruff check --no-fix --output-format json scripts/",
    "python -X utf8 -B -m ruff format --check --diff scripts/",
    "mypy --no-incremental --strict --config-file pyproject.toml src_app/",
    "python -B -m mypy --no-incremental src_app/",
    "mypy --no-incremental --follow-imports=silent --python-version 3.12"
    " -p myapp -m myapp.core --exclude build src_app/",
    "python -X utf8 -B -u scripts/adr_engine.py --verify --check-invariants --json",
    "python -X utf8 -B -u ./scripts/adr_engine.py --verify --overlay-staging --lane-id plan034_d4",
    "python -X utf8 -B -u scripts/ast_guard_validator.py --target all"
    " --audit-tests --audit-golfing --json",
    "python -X utf8 -B -u scripts/build_assets.py --check",
    "python tools/build_platform_assets.py --check --json",
)

_RO_ADVERSARIAL_CMDS: tuple[str, ...] = (
    # Global @argfile smuggling across families
    "pytest @args.txt",
    "mypy --no-incremental @files.txt",
    "ruff check --no-fix @a.txt",
    "node --test @a.txt",
    "python scripts/adr_engine.py --verify @a.txt",
    "python scripts/ast_guard_validator.py --target all @a.txt",
    # Global dangerous flags
    "go test --toolexec=evil ./...",
    "rg --pre evil foo",
    "rg --hostname-bin evil foo",
    # mypy attacks
    "mypy --no-incremental --python-executable /tmp/evil.py src_app",
    "mypy --no-incremental --python-executable=/tmp/evil.py src_app",
    "mypy --no-incremental --config-file ../evil.ini src_app",
    "mypy --no-incremental --config-file /tmp/evil.ini src_app",
    "mypy --no-incremental --config-file C:/evil.ini src_app",
    "mypy --no-incremental --config-file=../evil.ini src_app",
    "mypy src_app/",
    "mypy --no-incremental --txt-report out src_app",
    'mypy --no-incremental -c "print(1)"',
    'mypy --no-incremental --command "print(1)"',
    "mypy --no-incremental --install-types src_app",
    "mypy --no-incremental --html-report out src_app",
    "mypy --no-incremental --junit-xml out.xml src_app",
    "mypy --no-incremental --cache-dir /tmp src_app",
    "mypy --no-incremental --sqlite-cache src_app",
    # ruff attacks
    "ruff check scripts/",
    "ruff check --no-fix --fix scripts/",
    "ruff check --no-fix --fix-only scripts/",
    "ruff check --no-fix --unsafe-fixes scripts/",
    "ruff check --no-fix --add-noqa scripts/",
    "ruff check --no-fix -o out.txt scripts/",
    "ruff check --no-fix -c evil.toml scripts/",
    "ruff check --no-fix --cache-dir /tmp scripts/",
    "ruff check --no-fix -w scripts/",
    "ruff format scripts/",
    "ruff format --check -o x scripts/",
    "ruff format --check --stdin-filename a.py",
    # node attacks
    "node --test --test-reporter=evil",
    "node --test --test-reporter-destination=out.txt",
    "node --test --test-global-setup=evil.mjs",
    "node --test --experimental-loader=evil.mjs",
    'node -e "1"',
    'node -p "1"',
    'node --eval "1"',
    "node --require ./evil.js --test",
    "node --import ./evil.mjs --test",
    "node --test --require ./evil.js",
    "node --test ../escape.test.js",
    "node --test /abs/path.test.js",
    "node --test C:/abs/path.test.js",
    # pytest & python interpreter attacks
    "pytest -p evil",
    "pytest -p=evil",
    "pytest -p no:../evil",
    "pytest -p no:pkg.mod",
    "pytest -p no:",
    "pytest -p",
    "pytest -qp evil_plugin",
    "pytest -o addopts=x",
    "pytest -c evil.ini",
    "pytest --cov=src",
    "pytest --html=out.html",
    "pytest --json-report",
    "pytest --profile",
    "pytest ../escape.py::test_x",
    "pytest tests/a.py:ads::test_x",
    "python -X pycache_prefix=/tmp -m pytest",
    "python -W ignore -m pytest",
    "python -O -m pytest",
    'python -c "import os"',
    "python -m http.server",
    "python -- scripts/adr_engine.py --verify",
    # Pinned script attacks
    "python scripts/adr_engine.py --append",
    "python scripts/adr_engine.py --verify --output out.json",
    "python C:/tmp/evil/adr_engine.py --verify",
    "python ../scripts/adr_engine.py --verify",
    "python scripts/ast_guard_validator.py --target all --output-json out.json",
    "python scripts/ast_guard_validator.py --target all --snapshot-out out.md",
    "python scripts/ast_guard_validator.py --target all --polyglot-lint",
    "python scripts/ast_guard_validator.py --target all --appsec",
    "python scripts/ast_guard_validator.py --target ../escape",
    "python scripts/ast_guard_validator.py --audit-tests",
    "pytest --over=addopts=-p_evil",
    "pytest --baset=/tmp/b",
    "pytest --pdbcls=os:system",
    "pytest --tx=popen//python=evil",
    "python scripts/build_assets.py",
    "python scripts/build_assets.py --check --write",
    "python scripts/build_platform_assets.py --fix",
    "python C:/tmp/evil/build_assets.py --check",
)


def _issue_ro_fence_for_test(tmp_path: Path, tag: str) -> tuple[Path, Path, Path, str]:
    repo, hooks = tmp_path / f"repo_{tag}", tmp_path / f"hooks_{tag}"
    repo.mkdir()
    hooks.mkdir()
    kp = _mk_key(tmp_path, f"{tag}.key")
    issued, rc_i = wfs.issue_worker_fence(
        repo,
        {"lane_id": f"lro_{tag}", "mode": "readonly", "ttl_sec": 60},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_i == 0
    return repo, hooks, kp, str(issued["fence_id"])


def _revoke_ro_fence_for_test(repo: Path, hooks: Path, kp: Path, fence_id: str) -> None:
    res, rc = wfs.revoke_worker_fence(
        repo,
        {"fence_id": fence_id},
        hooks_dir=hooks,
        key_file=str(kp),
        require_key_match=True,
        env={},
    )
    assert rc == 0 and res["removed"] is True


@pytest.mark.fast
def test_worker_fence_ro_verifier_allowlist_positive_and_adversarial(
    tmp_path: Path,
) -> None:
    from _internal.nk_hook_gate import worker_fence_helpers as wfh

    repo, hooks, kp, fid = _issue_ro_fence_for_test(tmp_path, "d4")
    for cmd in _RO_POSITIVE_CMDS:
        assert wfh.is_cmd_safe_ro(cmd, root=repo) is True, cmd
        res_ok, rc_ok = wfs.check_worker_fence_cmd(
            repo,
            cmd,
            hooks_dir=hooks,
            key_file=str(kp),
        )
        assert rc_ok == 0 and res_ok["decision"] == "ALLOW", (cmd, res_ok)

    for cmd in _RO_ADVERSARIAL_CMDS:
        assert wfh.is_cmd_safe_ro(cmd, root=repo) is False, cmd
        res_bad, rc_bad = wfs.check_worker_fence_cmd(
            repo,
            cmd,
            hooks_dir=hooks,
            key_file=str(kp),
        )
        assert rc_bad == 2 and res_bad["error_code"] == "FENCE_CMD_FORBIDDEN", (cmd, res_bad)

    _revoke_ro_fence_for_test(repo, hooks, kp, fid)
