# -*- coding: utf-8 -*-
"""Domain suite: worker-fence/v1 readonly expiry, in-band fast-path, and RO allowlist vectors."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_hook_gate import worker_fence_state as wfs


def _mk_key(tmp_path: Path, name: str = "fence.key", content: str | None = None) -> Path:
    kp = tmp_path / name
    kp.write_text(content if content is not None else bytes([0x12] * 32).hex(), encoding="utf-8")
    return kp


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
def test_worker_fence_readonly_expiry_tamper_and_explicit_wildcard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.nk_hook_gate import worker_fence_helpers as wfh

    repo, hooks = tmp_path / "repo_ro", tmp_path / "hooks_ro"
    repo.mkdir()
    hooks.mkdir()
    kp = _mk_key(tmp_path)
    out_r, rc_r = wfs.issue_worker_fence(
        repo,
        {"lane_id": "lro", "mode": "readonly", "ttl_sec": 60},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_r == 0
    assert (
        wfs.check_worker_fence_write(repo, "app.py", hooks_dir=hooks, key_file=str(kp))[0][
            "error_code"
        ]
        == "FENCE_READONLY_VIOLATION"
    )
    assert (
        wfs.check_worker_fence_write(
            repo, ".staging/lanes/lro/app.py", hooks_dir=hooks, key_file=str(kp)
        )[0]["error_code"]
        == "FENCE_READONLY_VIOLATION"
    )
    assert (
        wfs.check_worker_fence_cmd(repo, "git commit -m x", hooks_dir=hooks, key_file=str(kp))[0][
            "error_code"
        ]
        == "FENCE_CMD_FORBIDDEN"
    )
    assert wfs.check_worker_fence_cmd(repo, "pytest -q", hooks_dir=hooks, key_file=str(kp))[1] == 0

    fp = hooks / f"{out_r['fence_id']}.json"
    tampered = json.loads(fp.read_text(encoding="utf-8"))
    tampered["mode"] = "lane_write"
    fp.write_text(json.dumps(tampered), encoding="utf-8")
    assert (
        wfs.check_worker_fence_write(
            repo, ".staging/lanes/lro/app.py", hooks_dir=hooks, key_file=str(kp)
        )[0]["error_code"]
        == "FENCE_HMAC_INVALID"
    )
    fp.unlink()

    base_t = time.time()
    out_x, rc_x = wfs.issue_worker_fence(
        repo,
        {"lane_id": "lx", "mode": "lane_write", "write_allow": ["**"], "ttl_sec": 30},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc_x == 0
    assert (
        wfs.check_worker_fence_write(
            repo, ".staging/lanes/lx/any.py", hooks_dir=hooks, key_file=str(kp)
        )[1]
        == 0
    )
    monkeypatch.setattr(wfh.time, "time", lambda: base_t + 60.0)
    assert (
        wfs.check_worker_fence_write(
            repo, ".staging/lanes/lx/any.py", hooks_dir=hooks, key_file=str(kp)
        )[0]["error_code"]
        == "FENCE_EXPIRED"
    )
    assert (
        wfs.check_worker_fence_cmd(repo, "pytest -q", hooks_dir=hooks, key_file=str(kp))[0][
            "error_code"
        ]
        == "FENCE_EXPIRED"
    )
    assert (
        wfs.revoke_worker_fence(
            repo,
            {"fence_id": out_x["fence_id"]},
            hooks_dir=hooks,
            key_file=str(kp),
            require_key_match=True,
            env={},
        )[1]
        == 0
    )

    (hooks / "wf_badname.json").write_text("{}", encoding="utf-8")
    assert (
        wfs.check_worker_fence_write(repo, "x.py", hooks_dir=hooks, key_file=str(kp))[0][
            "error_code"
        ]
        == "FENCE_HMAC_INVALID"
    )
    assert (
        wfs.check_worker_fence_cmd(repo, "pytest", hooks_dir=hooks, key_file=str(kp))[0][
            "error_code"
        ]
        == "FENCE_HMAC_INVALID"
    )


@pytest.mark.fast
def test_worker_fence_inband_pretool_fastpath_bailout_and_isolated_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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

    out_ib, rc_ib = wfs.issue_worker_fence(
        tmp_path,
        {"lane_id": "lib", "mode": "readonly", "conv_id": "c_ib", "ttl_sec": 60},
        hooks_dir=hooks,
        key_file=str(key_p),
        env={},
    )
    assert rc_ib == 0
    assert nhg_cli._inline_has_active_worker_fence() is True
    assert _has_active_worker_fence() is True
    assert wfs.has_active_worker_fence() is True

    dec_w = evaluate_pre_tool_use(
        {
            "tool_name": "write_file",
            "tool_input": {"path": str(tmp_path / ".staging/lanes/lib/a.py")},
        },
        project_root=tmp_path,
        conv_id="c_ib",
    )
    assert dec_w["decision"] == "deny" and dec_w["reason_code"] == "FENCE_READONLY_VIOLATION"
    dec_c = evaluate_pre_tool_use(
        {"tool_name": "run_command", "tool_input": {"CommandLine": "git commit -m nope"}},
        project_root=tmp_path,
        conv_id="c_ib",
    )
    assert dec_c["decision"] == "deny" and dec_c["reason_code"] == "FENCE_CMD_FORBIDDEN"
    assert (
        wfs.revoke_worker_fence(
            tmp_path,
            {"fence_id": out_ib["fence_id"]},
            hooks_dir=hooks,
            key_file=str(key_p),
            require_key_match=True,
            env={},
        )[1]
        == 0
    )


@pytest.mark.integration
def test_worker_fence_isolated_stdlib_import() -> None:
    snippet = (
        f"import sys; sys.path.insert(0, {str(HUB_ROOT / 'scripts')!r}); "
        "import nk_worker_fence, _internal.nk_hook_gate.worker_fence_state"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", snippet],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.fast
def test_worker_fence_cross_repo_cmd_path_ancestor_matching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    out, rc = wfs.issue_worker_fence(
        ext,
        {"lane_id": "xrepo", "mode": "readonly", "ttl_sec": 60},
        hooks_dir=hooks,
        key_file=str(kp),
        env={},
    )
    assert rc == 0
    dec_abs = wfs.evaluate_worker_fence_pretool("", [], f"git -C {ext} commit -m pwn", hub)
    assert dec_abs is not None
    assert dec_abs["decision"] == "deny"
    assert dec_abs["reason_code"] == "FENCE_CMD_FORBIDDEN"
    dec_rel = wfs.evaluate_worker_fence_pretool("", [], "git -C ../ext commit -m pwn", hub)
    assert dec_rel is not None
    assert dec_rel["decision"] == "deny"
    assert dec_rel["reason_code"] == "FENCE_CMD_FORBIDDEN"
    assert (
        wfs.revoke_worker_fence(
            ext,
            {"fence_id": out["fence_id"]},
            hooks_dir=hooks,
            key_file=str(kp),
            require_key_match=True,
            env={},
        )[1]
        == 0
    )


_RO_FAMILY_BASES: tuple[str, ...] = (
    "pytest -q",
    "node --test tests/smoke.test.mjs",
    "ruff check --no-fix scripts/",
    "mypy --no-incremental src_app/",
    "python scripts/adr_engine.py --verify",
    "python scripts/ast_guard_validator.py --target all",
    "python scripts/build_assets.py --check",
)

_RO_SHELL_META_TAILS: tuple[str, ...] = (
    "&& echo pwn",
    "; echo pwn",
    "| cat",
    "$(whoami)",
    "`whoami`",
    "> out.txt",
    "%PATH%",
)

_RO_R1_ADVERSARIAL_CMDS: tuple[str, ...] = (
    # R1-A-01: escaped-quote parity inversion + leading/trailing space + bad pattern values
    r'pytest "a\" " -p evil x\" tests/',
    r'python scripts/ast_guard_validator.py --target "a\" --root "'
    r" --output-json scripts/nk_hook_gate.py x\"",
    r'ruff check --no-fix "a\" " --fix x\" scripts/',
    r'mypy --no-incremental --exclude "a\" --exclude " --python-executable evil.py x\" src_app',
    r'node --test "a\" " --require ./evil.js x\"',
    r'git diff "a\" " --output=pwn.py x\"',
    r'rg "a\" " --pre evil x\" foo',
    'pytest " tests/a.py"',
    'node --test --test-name-pattern "-r evil" tests/smoke.test.mjs',
    'mypy --no-incremental --exclude "../evil" src_app',
    # R1-A-02: embedded quotes inside tokens
    'node --test ."."/evil.mjs',
    'mypy --no-incremental --config-file ."."/evil.ini src_app',
    'pytest ."."/evil.py',
    'git -C ."."/outside status',
    'rg --p"r"e evil foo',
    'rg --p""re=evil foo',
    'git diff --o"u"tput=pwn.py',
    'git diff --""ext-diff',
    'git diff --""textconv',
    # R1-A-03: single-quote parser differential on Windows
    "pytest 'tests/a.py -p evil x'",
    "pytest -k 'a -p evil x'",
    "ruff check --no-fix 'scripts/a.py --fix scripts/b.py'",
    "git diff 'a --output=pwn.py b'",
    "rg 'a --pre evil b' foo",
    # R1-A-04 / R1-B-01: arbitrary path-qualified verb smuggling
    r"\\attacker\share\pytest.exe -q",
    "../evil/node.exe --test tests/smoke.test.mjs",
    "C:/tmp/evil/python.exe -V",
    "./fake/ruff.exe check --no-fix scripts/",
    "C:/Temp/evil/git.exe status",
    "./evil/rg foo",
    # R1-A-05: Windows half-absolute / drive-relative / drive-less paths
    "pytest C:",
    "pytest C:foo.py",
    "ruff check --no-fix C:",
    "mypy --no-incremental C:",
    "python scripts/ast_guard_validator.py --target C:",
    "pytest /Antigravity/NK_Hub/tests/a.py",
    # R1-A-06: python -v REPL + case-sensitive pytest short flags
    "python -v",
    "pytest -Q",
    "pytest -K foo",
    "pytest -M fast",
    "pytest -N 2",
    "pytest -P no:cacheprovider",
    "pytest -S",
    "pytest -X",
    "pytest -L",
    "pytest -H",
    "pytest -R a",
)

_RO_R2_ADVERSARIAL_CMDS: tuple[str, ...] = (
    "ruff format scripts/ # --check",
    "python -B -m ruff format . # --check",
    "ruff check scripts/ # --no-fix",
    "mypy src_app/ # --no-incremental",
    "rg foo,--pre=evil",
    "rg {foo,--pre=evil}",
    "git diff HEAD,--output=scripts/pwn.py",
    "ruff check --no-fix scripts/,--output-file=scripts/pwn.py",
    "ruff check --no-fix scripts/,--fix",
    "mypy --no-incremental src_app/,--python-executable=evil.py",
    "pytest tests/a.py,-p,evil",
    "pytest tests/a.py,--junitxml=pwn.xml",
    "node --test tests/smoke.test.mjs,--import=sub/evil.mjs",
    "python scripts/ast_guard_validator.py --target all --allowed-files a,--output-json,pwn.json",
    "ruff check --no-fix --select --fix scripts/",
    "ruff check --no-fix --output-format -o scripts/",
    "python scripts/adr_engine.py --verify --lane-id --append",
    "python scripts/adr_engine.py --verify --lane-id .hidden",
    "python scripts/adr_engine.py --verify --lane-id bad.",
    "python scripts/ast_guard_validator.py --target all --allowed-files --output-json",
    "mypy --no-incremental --config-file ~/evil.ini src_app",
    "node --test ~/evil.mjs",
    "pytest ~/evil.py",
    "git -C ~/other status",
)


@pytest.mark.fast
def test_worker_fence_ro_verifier_shell_meta_and_abs_pinned_paths(
    tmp_path: Path,
) -> None:
    from _internal.nk_hook_gate import worker_fence_helpers as wfh

    repo, hooks, kp, fid = _issue_ro_fence_for_test(tmp_path, "d4m")
    for base in _RO_FAMILY_BASES:
        for tail in _RO_SHELL_META_TAILS:
            cmd = f"{base} {tail}"
            assert wfh.is_cmd_safe_ro(cmd, root=repo) is False, cmd
            res, rc = wfs.check_worker_fence_cmd(repo, cmd, hooks_dir=hooks, key_file=str(kp))
            assert rc == 2 and res["error_code"] == "FENCE_CMD_FORBIDDEN", (cmd, res)

    res_parts = Path(__file__).resolve().parts
    low_parts = [p.lower() for p in res_parts]
    real_hub = (
        Path(*res_parts[: low_parts.index(".staging")]) if ".staging" in low_parts else HUB_ROOT
    )
    trusted_adr = real_hub / "scripts" / "adr_engine.py"
    for cmd in (
        f'python -X utf8 -B -u "{trusted_adr}" --verify --json',
        f'python -X utf8 -B -u "{repo / "scripts" / "build_assets.py"}" --check',
    ):
        assert wfh.is_cmd_safe_ro(cmd, root=repo) is True, cmd

    outside_cmd = f'python -X utf8 -B -u "{tmp_path / "other" / "adr_engine.py"}" --verify'
    assert wfh.is_cmd_safe_ro(outside_cmd, root=repo) is False
    _revoke_ro_fence_for_test(repo, hooks, kp, fid)


@pytest.mark.fast
def test_worker_fence_ro_r1_adversarial_parser_and_verb_hardening(
    tmp_path: Path,
) -> None:
    from _internal.nk_hook_gate import worker_fence_helpers as wfh
    from _internal.nk_hook_gate import worker_fence_ro_allowlist as wfra

    repo, hooks, kp, fid = _issue_ro_fence_for_test(tmp_path, "r1fix")
    for cmd in _RO_R1_ADVERSARIAL_CMDS:
        assert wfh.is_cmd_safe_ro(cmd, root=repo) is False, cmd
        res, rc = wfs.check_worker_fence_cmd(repo, cmd, hooks_dir=hooks, key_file=str(kp))
        assert (rc, res["error_code"]) == (2, "FENCE_CMD_FORBIDDEN"), (cmd, res)

    for cmd in (
        f'"{sys.executable}" -m pytest -q',
        "python -V",
        "pytest -V",
        "pytest -p no:cacheprovider -q -k fast -m fast -r a -n auto",
    ):
        assert wfh.is_cmd_safe_ro(cmd, root=repo) is True, cmd
        res_ok, rc_ok = wfs.check_worker_fence_cmd(repo, cmd, hooks_dir=hooks, key_file=str(kp))
        assert (rc_ok, res_ok["decision"]) == (0, "ALLOW"), (cmd, res_ok)

    for bad_args in (['."."/evil.py'], [" tests/a.py"], ["-k", " foo"]):
        assert wfra.has_bad_pytest_flag_impl(bad_args, root=repo) is True, bad_args

    assert wfh._SHELL_META_CHARS is wfra._SHELL_META_CHARS
    assert wfh._BAD_PYTEST_EXACT is wfra._BAD_PYTEST_EXACT
    _revoke_ro_fence_for_test(repo, hooks, kp, fid)


@pytest.mark.fast
def test_worker_fence_ro_r2_comment_comma_tilde_and_backtick_cont(
    tmp_path: Path,
) -> None:
    from _internal.nk_hook_gate import worker_fence_helpers as wfh
    from _internal.nk_hook_gate import worker_fence_ro_allowlist as wfra

    repo, hooks, kp, fid = _issue_ro_fence_for_test(tmp_path, "r2fix")
    for cmd in _RO_R2_ADVERSARIAL_CMDS:
        assert wfh.is_cmd_safe_ro(cmd, root=repo) is False, cmd
        res, rc = wfs.check_worker_fence_cmd(repo, cmd, hooks_dir=hooks, key_file=str(kp))
        assert (rc, res["error_code"]) == (2, "FENCE_CMD_FORBIDDEN"), (cmd, res)

    assert wfra.has_bad_pytest_flag_impl(["tests/a.py,--junitxml=pwn.xml"], root=repo) is True
    assert wfh.is_cmd_safe_ro(f'"{sys.executable}" -m pytest -q', root=repo) is True
    for ok_cmd in (
        'ruff check --no-fix --select "E501,F401" scripts/',
        'python scripts/ast_guard_validator.py --target all --allowed-files "src/*.py,tests/*.py"',
        "git diff HEAD~1",
    ):
        assert wfh.is_cmd_safe_ro(ok_cmd, root=repo) is True, ok_cmd

    bt_cmd = "pytest -q `\ngit commit -m pwn"
    assert wfh.is_cmd_safe_ro(bt_cmd, root=repo) is False
    bt_res, bt_rc = wfs.check_worker_fence_cmd(repo, bt_cmd, hooks_dir=hooks, key_file=str(kp))
    assert (bt_rc, bt_res["error_code"]) == (2, "FENCE_CMD_FORBIDDEN")
    _revoke_ro_fence_for_test(repo, hooks, kp, fid)


@pytest.mark.fast
def test_validate_path_verb_allows_exact_symlinked_sys_executable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from _internal.nk_hook_gate import worker_fence_ro_allowlist as wfra

    monkeypatch.setattr(wfra, "_has_symlink_or_reparse_chain", lambda _p: True)
    assert wfra.is_cmd_safe_ro_impl(f'"{sys.executable}" -m pytest -q', root=tmp_path) is True
    assert (
        wfra.is_cmd_safe_ro_impl(f'"{tmp_path / "evil_python"}" -m pytest -q', root=tmp_path)
        is False
    )
    if sys.platform != "win32":
        fake_py = "/opt/hostedtoolcache/Python/3.12.16/x64/bin/python"
        monkeypatch.setattr(wfra.sys, "executable", fake_py)
        assert wfra.is_cmd_safe_ro_impl(f'"{fake_py}" -m pytest -q', root=tmp_path) is True
