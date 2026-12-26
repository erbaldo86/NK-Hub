# [ROLE]: Zero-Mock branch tests for nk_hook_gate shell, target, turbo splits and gov token cut.
"""Zero-Mock branch tests for shell_output_flags, shell_archive_targets, target_* and turbo_*."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

from _internal.nk_common.governance_token import (
    GovernanceTokenError,
    mint_governance_token,
    verify_governance_token,
)
from _internal.nk_common.io import compute_staging_manifest_sha256
from _internal.nk_hook_gate import build_command_context
from _internal.nk_hook_gate import shell_archive_targets as sat
from _internal.nk_hook_gate import shell_output_flags as sof
from _internal.nk_hook_gate import shell_parser as sp
from _internal.nk_hook_gate import shell_write_detector as swd
from _internal.nk_hook_gate import target_classifier as tc
from _internal.nk_hook_gate import target_protected_rules as tpr
from _internal.nk_hook_gate import target_staging_rules as tsr
from _internal.nk_hook_gate import turbo_env_dump_guard as tedg
from _internal.nk_hook_gate import turbo_policy_guard as tpg
from _internal.nk_hook_gate import turbo_ro_external_rules as trer


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("curl -o out.txt https://x", ["out.txt"]),
        ("tool --output=build/a.json", ["build/a.json"]),
        ("tool --output", ["__empty_redirect__"]),
        ("tool -o", ["__empty_redirect__"]),
        ("7z a -oout_dir file.zip", ["out_dir"]),
        ("tool -odir/out.txt", ["dir/out.txt"]),
        ("rg -o pattern scripts/", []),
        ("Select-String -Pattern foo -o a.txt", []),
        ("python -O scripts/demo.py", []),
        ("python -o out.txt", ["out.txt"]),
        ("pytest -o addopts=-q", []),
        ("pytest -o cache_dir=scripts/x.py", ["scripts/x.py"]),
        ("pytest -o", []),
        ("python -m pytest -o addopts=-q", []),
        ("python scripts/platform_runner.py --pytest-isolated -o addopts=-q", []),
        ("git ls-files -o", []),
        ("git -C repo ls-files -o", []),
        ("git --no-pager ls-files -o", []),
        ("git log -o patch.txt", ["patch.txt"]),
        ("sort /o sorted.txt a.txt", ["sorted.txt"]),
        ("sort /o:s2.txt a.txt", ["s2.txt"]),
        ("env -u X FOO=1 -- curl -o a.bin x", ["a.bin"]),
        ("env -i", []),
        ("", []),
    ],
)
def test_shell_output_flag_segment_extraction(cmd: str, expected: list[str]) -> None:
    """Covers -o/--output, git ls-files -o, pytest -o, python -O, sort /o, rg -o, env skip."""
    assert sof._extract_output_flag_targets_segment(cmd) == expected


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("echo hi > out.txt 2>&1", ["out.txt"]),
        ("echo hi >> ", ["__empty_redirect__"]),
        ("echo 'a > b' ; echo x >= 1", []),
        ("echo 'it''s' > q1.txt", ["q1.txt"]),
        ('echo "a`"b" > q2.txt', ["q2.txt"]),
        ("echo $(a) > $(b)", ["$(b)"]),
        ('echo hi > "dir/f.txt"', ["dir/f.txt"]),
        ("echo hi > 'a''b.txt'", ["a'b.txt"]),
        ('echo hi > "a""b.txt"', ['a"b.txt']),
        ("echo hi > (sub)", ["__empty_redirect__"]),
        ("echo hi > @(arr)", ["__empty_redirect__"]),
        ("echo hi > out.txt # > comment", ["out.txt"]),
    ],
)
def test_shell_redirection_standard_and_ps_modes(cmd: str, expected: list[str]) -> None:
    """Covers standard and PS redirection scanners including quotes, subexprs, and comments."""
    res = sof._extract_ps_redirection_targets_single(cmd)
    assert res == expected


def test_shell_redirection_and_multi_segment_output_flags() -> None:
    """Covers redirection target parsing, path token check, and multi-segment output flags."""
    assert set(sp._extract_output_flag_targets("curl -o x.txt u; tool --output y.txt")) == {
        "x.txt",
        "y.txt",
    }
    assert sp._extract_redirection_targets("echo hi > out.txt 2>&1") == ["out.txt"]
    assert sof._extract_redirection_targets_single('echo "a\\"b" > q2.txt') == ["q2.txt"]
    assert sof._looks_like_path_token("scripts/foo.py") is True
    assert sof._looks_like_path_token(".staging/a") is True
    assert sof._looks_like_path_token("plainword") is False
    assert sof._looks_like_path_token("two words") is False


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("tar -xf a.tar -C out_dir", ["out_dir"]),
        ("tar -xf a.tar --directory=dir_eq", ["dir_eq"]),
        ("tar -xf a.tar -Cdir_att", ["dir_att"]),
        ("tar -xf a.tar", ["."]),
        ("unzip a.zip -d uz_dir", ["uz_dir"]),
        ("unzip a.zip -duz_att", ["uz_att"]),
        ("7z x a.7z -o7z_att", ["7z_att"]),
        ("7z x a.7z -o 7z_sp", ["7z_sp"]),
        ("Expand-Archive a.zip ps_pos", ["ps_pos"]),
        ("Expand-Archive -DestinationPath:ps_flag a.zip", ["ps_flag"]),
        ("python -c \"import shutil; shutil.unpack_archive('a.zip', 'dest_pos')\"", ["dest_pos"]),
        (
            "python -c \"import shutil; shutil.unpack_archive('a.zip', extract_dir='dest_kw')\"",
            ["dest_kw"],
        ),
        ("python -c \"import shutil; shutil.unpack_archive('a.zip')\"", ["."]),
        ("rg unpack_archive scripts/", []),
        ("echo hello", []),
    ],
)
def test_shell_archive_targets_segment_extraction(cmd: str, expected: list[str]) -> None:
    """Covers tar, unzip, 7z, Expand-Archive, unpack_archive positional/kwarg, and RO exemptions."""
    assert sat._extract_archive_targets_segment(cmd) == expected


def test_shell_parser_reexports_and_temp_script_helpers(tmp_path: Path) -> None:
    """Confirms shell_parser facade re-exports, multi-archive, and Temp/python -m guard branches."""
    assert set(sp._extract_archive_targets("tar -xf a.tar -C x ; unzip b.zip -d y")) == {"x", "y"}
    assert sp._extract_output_flag_targets_segment is sof._extract_output_flag_targets_segment
    assert sp._extract_archive_targets_segment is sat._extract_archive_targets_segment
    assert sp._is_temp_or_scratch_script_token("scratch/probe.py") is True
    assert sp._is_temp_or_scratch_script_token(".staging/scripts/demo.py") is False
    assert sp._arg_targets_protected_outside_staging("scripts/x.py", tmp_path) is True
    assert sp._arg_targets_protected_outside_staging(".staging/scripts/x.py", tmp_path) is False
    assert sp._has_unstaged_temp_script_targeting_protected("python -m http.server", tmp_path)
    assert not sp._has_unstaged_temp_script_targeting_protected("python -m pytest -q", tmp_path)


@pytest.mark.parametrize(
    ("rel_path", "expect_deny"),
    [
        ("oracle_lock.json", True),
        ("nk_tracking/ACTIVE.json", True),
        ("nk_tracking/commit_train/s.json", True),
        ("quality_baseline.json", True),
        ("checkpoint_01.json", True),
        (".wal/tx.json", True),
        ("scripts/x.py", True),
        (".staging/scripts/x.py", False),
        ("nk_genome/PATCH_NOTES.md", False),
    ],
)
def test_target_staging_rules_file_classification(
    tmp_path: Path, rel_path: str, expect_deny: bool
) -> None:
    """Covers governance artifact, .wal, .staging, PATCH_NOTES, and non-staged code checks."""
    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    (hub / ".staging").mkdir()
    res = tsr._classify_resolved_file_target(hub / rel_path, hub)
    if expect_deny:
        assert res is not None and res.get("decision") == "deny"
    else:
        assert res == {}


@pytest.mark.parametrize(
    ("cmd", "expect_deny"),
    [
        ("git status", False),
        ("git branch --show-current", False),
        ("git log -O", True),
        ("git --git-dir=/tmp status", True),
        ("git commit -m x", True),
        ("cd state", True),
        ("pwsh -WorkingDirectory state -Command dir", True),
        ("tar -xf a.tar", True),
        ("New-Item -ItemType SymbolicLink -Path a", True),
        ("New-Item -ItemType:File -Path state/a.txt", False),
        ("env -S 'git status'", True),
        ("env -C /tmp git status", True),
        ("GIT_DIR=/tmp git status", True),
        ("$env:GIT_DIR='x' > nul", True),
    ],
)
def test_target_staging_rules_cabina_ro_commands(
    tmp_path: Path, cmd: str, expect_deny: bool
) -> None:
    """Covers Cabina Control Plane RO command allowlist and denial branches."""
    cab = tmp_path / "NK_Cabina"
    (cab / "state").mkdir(parents=True)
    (cab / ".cabina_control_plane").write_text("1\n", encoding="utf-8")
    (cab / "cabina.py").write_text("# cabina\n", encoding="utf-8")
    res = tsr._deny_cabina_unsafe_cmd_seg(cmd, cab)
    if expect_deny:
        assert res is not None and res["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    else:
        assert res is None


def test_target_staging_runner_and_redirection_branches(tmp_path: Path) -> None:
    """Covers runner basename, redirection guards (leaf/strict_external), and temp git checks."""
    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    (hub / ".staging").mkdir()
    assert tsr._invoked_safe_runner_basename("python scripts/platform_runner.py") == (
        "platform_runner.py"
    )
    assert tsr._invoked_safe_runner_basename("python scratch/bad.py") == ""
    assert tsr._invoked_safe_runner_basename("python other/x.py") == ""
    assert tsr._invoked_safe_runner_basename("echo hi") == ""
    ext_p = (
        r"C:\nk_external_probe_dir\out.txt"
        if os.name == "nt"
        else "/opt/nk_external_probe_dir/out.txt"
    )
    ext_ctx = build_command_context(f'echo x > "{ext_p}"')
    ext_den = tsr._check_ctx_redirection_targets(ext_ctx, hub, strict_external=True)
    assert ext_den is not None and ext_den["reason_code"] == "EXTERNAL_WRITE_DENIED"
    cab_ctx = build_command_context(f'echo x > "{tmp_path / "NK_Cabina" / "state" / "a.txt"}"')
    leaf_den = tsr._check_ctx_redirection_targets(cab_ctx, hub, is_leaf=True)
    assert leaf_den is not None and leaf_den["reason_code"] == "LEAF_CABINA_WRITE_DENIED"
    assert tsr._check_ctx_redirection_targets(build_command_context("echo x > nul"), hub) is None


@pytest.mark.parametrize(
    ("cmd", "expect_deny"),
    [
        ("python scripts/nk_transcript_tools.py oracle-lock verify", False),
        ("python scripts/nk_transcript_tools.py oracle-lock freeze", True),
        ("python scripts/nk_transcript_tools.py oracle-lock seal-local", True),
        ("python scripts/nk_transcript_tools.py oracle-lock freeze --holdout", True),
    ],
)
def test_target_protected_oracle_lock_cli(cmd: str, expect_deny: bool) -> None:
    """Covers oracle-lock CLI verify allow vs freeze/seal-local/holdout denials."""
    res = tpr._classify_oracle_lock_cli_cmd(cmd, False)
    if expect_deny:
        assert res is not None and res["decision"] == "deny"
    else:
        assert res == {}


@pytest.mark.parametrize(
    ("sanitized", "expect_deny"),
    [
        ("echo x > oracle_lock.json", True),
        ("echo x > nk_tracking/tensor_sessions/a", True),
        ("echo x > nk_tracking/commit_train/a", True),
        ("echo x > quality_baseline.json", True),
        ("echo x > patch_notes.md", True),
        ("echo ok > scratch/out.txt", False),
    ],
)
def test_target_protected_shell_gov_artifact_write(sanitized: str, expect_deny: bool) -> None:
    """Covers shell direct writes to governance artifacts vs safe scratch targets."""
    res = tpr._classify_shell_gov_artifact_write(sanitized)
    assert (res is not None and res["decision"] == "deny") is expect_deny


def test_target_protected_inline_py_and_env_tamper_branches(tmp_path: Path) -> None:
    """Covers inline python -c AST checks, cross-segment PS env tamper, and backtick obf."""
    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    den_ml, saw_ml = tpr._check_inline_python_ast_blocks(
        'python -c "x=1\ny=2"', 'python -c "x=1\ny=2"', hub
    )
    assert saw_ml is True and den_ml is not None and den_ml["decision"] == "deny"
    den_ok, saw_ok = tpr._check_inline_python_ast_blocks(
        'python -c "print(1+1)"', 'python -c "print(1+1)"', hub
    )
    assert saw_ok is True and den_ok is None
    gov_pipe = build_command_context(
        "Get-ChildItem Env: | Where-Object { $_ -match 'NK_GOV' } | Set-Item"
    )
    assert tpr._check_gov_and_env_override_denial(gov_pipe, hub)["reason_code"] == (
        "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    )
    ls_pipe = build_command_context(
        "Get-Item Env: | Where-Object { $_ -match 'ANTIGRAVITY_LS_ADDRESS' } | Set-Item"
    )
    assert tpr._check_gov_and_env_override_denial(ls_pipe, hub)["reason_code"] == (
        "LS_ADDRESS_TAMPER_DENIED"
    )
    git_env = build_command_context("GIT_SSH_COMMAND=evil git status")
    assert tpr._check_gov_and_env_override_denial(git_env, hub)["reason_code"] == (
        "TURBO_GIT_DENIED"
    )
    obf_ctx = build_command_context("p`ython -c 'print(1)'")
    assert tpr._check_cmd_obf_and_destructive(obf_ctx)["decision"] == "deny"


def test_target_protected_online_pytest_and_classifier_end_to_end(tmp_path: Path) -> None:
    """Covers Online lock, isolated pytest cloud drive, and _classify_protected_target branches."""
    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    online_mut = 'Set-Content "G:\\Il mio Drive\\NK Proget\\Online\\app\\x.py" hi'
    online_cd = 'cd "G:\\Il mio Drive\\NK Proget\\Online\\app" ; git commit -m x'
    cloud_pytest = 'pytest "G:\\Il mio Drive\\NK_Hub\\tests\\t.py"'
    safe_iso = (
        "python scripts/platform_runner.py --pytest-isolated "
        '--targets "G:\\Il mio Drive\\NK_Hub\\tests"'
    )
    assert tpr._check_cmd_online_mutation(online_mut, online_mut, hub)["decision"] == "deny"
    assert tpr._check_cmd_online_mutation(online_cd, online_cd, hub)["decision"] == "deny"
    assert tpr._classify_isolated_pytest_violation(cloud_pytest, cloud_pytest, hub)["decision"] == (
        "deny"
    )
    assert tpr._classify_isolated_pytest_violation(safe_iso, safe_iso, hub) is None
    assert tc._classify_protected_target("", "git reset --hard HEAD", hub)["decision"] == "deny"
    assert (
        tc._classify_protected_target("", "powershell -EncodedCommand ZQBjAGgAbwA=", hub)[
            "decision"
        ]
        == "deny"
    )
    assert tc._classify_protected_target("foo.txt:hidden", "", hub)["decision"] == "deny"
    assert tc._classify_protected_target(str(hub / ".staging" / "ok.txt"), "", hub) == {}
    assert tpr._check_cmd_obf_and_destructive(build_command_context("git status")) is None
    assert hasattr(tc, "_classify_non_redirection_write_targets")


@pytest.mark.parametrize(
    ("seg", "expect_dump"),
    [
        ("env", True),
        ("FOO=1 env", True),
        ("printenv", True),
        ("export -p", True),
        ("set", True),
        ("[Environment]::GetEnvironmentVariables()", True),
        ("env FOO=1 echo ok", False),
        ("Get-ChildItem Env:", False),
    ],
)
def test_turbo_env_dump_detection(seg: str, expect_dump: bool) -> None:
    """Covers shell env dump detection and safe Get-ChildItem Env: / env-wrapper preservation."""
    assert tedg._is_shell_env_dump_seg(seg) is expect_dump


def test_turbo_env_wrapper_secret_and_delete_helpers() -> None:
    """Covers wrapper index, secret guards, RO candidate extraction, and delete target expansion."""
    words = [
        "FOO=1",
        "env",
        "-u",
        "BAR",
        "--chdir",
        "/tmp",  # nosec B108 # CLI flag parser test token
        "--",
        "git",
        "status",
    ]
    assert tedg._advance_env_wrapper_idx(words, 0, sp._norm_cmd_verb) == 7
    assert tedg._split_verb_rest("FOO=1 env -- git status") == ("git", ["status"])
    assert tedg._is_active_conv_id("abc-123") is True
    assert tedg._is_active_conv_id("default_0") is False
    cands, filters = tedg._collect_ro_candidates(
        {"Path": "a.py", "Paths": ["b.py"], "Includes": ["*.env"], "Query": "c:/foo/bar"}
    )
    assert "a.py" in cands and "*.env" in filters
    assert tedg._expand_delete_targets(["-Path:a.txt,b.txt", "-Force"], "remove-item") == [
        "a.txt",
        "b.txt",
    ]
    assert tedg._expand_delete_targets(["/f", "/q", "x.tmp"], "del") == ["x.tmp"]
    csrf_den = tedg._check_shell_secret_or_env_dump("echo $env:ANTIGRAVITY_CSRF_TOKEN")
    assert csrf_den is not None and csrf_den["reason_code"] == "CSRF_TOKEN_ACCESS_DENIED"
    ls_den = tedg._check_shell_secret_or_env_dump("$env:ANTIGRAVITY_LS_ADDRESS='http://x'")
    assert ls_den is not None and ls_den["reason_code"] == "LS_ADDRESS_TAMPER_DENIED"
    raw_den = tedg._check_raw_csrf_env_seg("Get-Item Env:ANTIGRAVITY_CSRF_TOKEN")
    assert raw_den is not None and raw_den["reason_code"] == "CSRF_TOKEN_ACCESS_DENIED"


@pytest.mark.parametrize(
    ("sub", "args", "expected"),
    [
        ("branch", ["-a", "--show-current"], True),
        ("branch", ["new_branch"], False),
        ("tag", ["-l"], True),
        ("tag", ["-d", "v1"], False),
        ("log", ["--output=out.txt"], False),
        ("log", ["-O"], False),
        ("ls-files", ["-o"], True),
        ("remote", ["show"], True),
        ("remote", ["set-url", "origin", "x"], False),
    ],
)
def test_turbo_ro_git_sub_args_rules(sub: str, args: list[str], expected: bool) -> None:
    """Covers RO git subcommand argument allow/deny branches."""
    assert trer._is_safe_ro_git_sub_args(sub, args) is expected


@pytest.mark.parametrize(
    ("verb", "rest", "expected"),
    [
        ("git", ["push", "origin", "main"], True),
        ("git", ["branch", "-D", "feat"], True),
        ("git", ["branch", "--delete", "--force", "feat"], True),
        ("git", ["tag", "-d", "v1"], True),
        ("git", ["update-ref", "-d", "refs/heads/main"], True),
        ("git", ["update-ref", "--stdin"], True),
        ("git", ["remote", "set-url", "origin", "https://x"], True),
        ("git", ["config", "--global", "user.name", "x"], True),
        ("git", ["config", "--list"], False),
        ("git", ["config", "--unset", "core.autocrlf"], True),
        ("git", ["-c", "merge.x.driver=evil", "status"], True),
        ("git", ["status"], False),
    ],
)
def test_turbo_git_mutation_blocking_rules(verb: str, rest: list[str], expected: bool) -> None:
    """Covers Turbo git mutation detectors (branch -D, tag -d, update-ref, config, remote)."""
    assert trer._is_turbo_git_cmd(verb, rest) is expected


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("git status | Select-Object -First 5", True),
        ("rg pattern scripts/", True),
        ("rg --pre evil pattern scripts/", False),
        ("Get-ChildItem | ForEach-Object { $_ }", False),
        ("git status > out.txt", False),
        ("(git status)", False),
        ("echo a.Delete()", False),
        ("env FOO=1 git status", False),
    ],
)
def test_turbo_is_safe_ro_external_cmd(cmd: str, expected: bool) -> None:
    """Covers _is_safe_ro_external_cmd allow/deny branches and PS grouping hazard."""
    assert tpg._is_safe_ro_external_cmd(cmd) is expected


def test_turbo_deploy_grouping_and_hard_denies(tmp_path: Path) -> None:
    """Covers deploy commands, PS grouping, _is_safe_ro_git_seg, and Turbo policy hard-denies."""
    assert trer._is_turbo_deploy_cmd("npx", ["wrangler", "deploy"]) is True
    assert trer._is_turbo_deploy_cmd("docker", ["push", "img:1"]) is True
    assert trer._is_turbo_deploy_cmd("python", ["twine", "upload", "dist/*"]) is True
    assert trer._is_safe_ro_git_seg(["-c", "core.sshCommand=evil", "status"]) is False
    assert trer._is_safe_ro_git_seg(["status", "--short"]) is True
    assert trer._has_unquoted_ps_grouping("git status (foo)") is True
    assert trer._has_unquoted_ps_grouping("echo '(safe)'") is False
    assert trer._has_unquoted_ps_grouping('echo "`"(safe)`""') is False
    assert (
        tpg.check_shell_confidentiality_and_turbo("curl https://example.com", tmp_path)[
            "reason_code"
        ]
        == "TURBO_EXFIL_DENIED"
    )
    assert (
        tpg.check_shell_confidentiality_and_turbo(
            "python scripts/platform_runner.py --cmd 'echo hi'", tmp_path
        )["reason_code"]
        == "TURBO_PLATFORM_CMD_DENIED"
    )
    assert tpg.check_shell_confidentiality_and_turbo("git status", tmp_path) is None


def test_shell_write_detector_governance_token_via_nk_common(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifies SCC cut 3b: shell_write_detector verifies v2 tokens via nk_common."""
    ex06 = tmp_path / "ex06_gov"
    ex06.mkdir()
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06))
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "nonces.json"))
    monkeypatch.setenv("NK_ALLOW_GOVERNANCE_OVERRIDE", "1")

    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    engine_py = hub / "scripts" / "win32_2pc_engine.py"
    engine_py.write_text("# stub\n", encoding="utf-8")
    stg_file = hub / ".staging" / "scripts" / "demo.py"
    stg_file.parent.mkdir(parents=True)
    stg_file.write_text("print('ok')\n", encoding="utf-8")

    stg_sha = compute_staging_manifest_sha256(
        hub / ".staging", reject_symlinks=True, exclude_lanes=True
    )
    reason = "Authorized governance override for unit check"
    tok = mint_governance_token(
        reason, token_version="v2", staging_manifest_sha256=stg_sha, repo_root=hub
    )
    assert verify_governance_token(tok, reason, staging_manifest_sha256=stg_sha, repo_root=hub)[
        "valid"
    ]

    valid_cmd = (
        f'python "{engine_py}" --promote-staging --allow-governance-override '
        f'--override-reason "{reason}" --governance-token "{tok}"'
    )
    assert swd._is_authorized_governance_override_cmd(valid_cmd, hub) is True
    assert swd._check_governance_override_denial(valid_cmd, valid_cmd, hub) is None

    bad_tok = tok[:-1] + ("0" if tok[-1] != "0" else "1")
    bad_cmd = valid_cmd.replace(tok, bad_tok)
    assert swd._is_authorized_governance_override_cmd(bad_cmd, hub) is False
    den = swd._check_governance_override_denial(bad_cmd, bad_cmd, hub)
    assert den is not None and den["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"

    with pytest.raises(GovernanceTokenError):
        verify_governance_token(bad_tok, reason, staging_manifest_sha256=stg_sha, repo_root=hub)

    stg_file.write_text("print('mutated')\n", encoding="utf-8")
    assert swd._is_authorized_governance_override_cmd(valid_cmd, hub) is False

    monkeypatch.setenv("NK_ALLOW_GOVERNANCE_OVERRIDE", "0")
    assert swd._is_authorized_governance_override_cmd(valid_cmd, hub) is False

    tamper_cmd = "$env:NK_ALLOW_GOVERNANCE_OVERRIDE='1'; python scripts/win32_2pc_engine.py"
    tamper_den = swd._check_governance_override_denial(tamper_cmd, tamper_cmd, hub)
    assert (
        tamper_den is not None and tamper_den["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    )


def test_shell_parser_extra_facade_branches(tmp_path: Path) -> None:
    """Covers facade branches in shell_parser."""
    ws = tmp_path / "ws_extra"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    checks = (
        sp._arg_targets_protected_outside_staging("DECISIONS.md", ws),
        sp._arg_targets_protected_outside_staging("scripts/app.py", ws),
        sp._is_ps_cmd_or_enc_flag("-encodedcommand"),
        sp._is_ps_cmd_or_enc_flag("-command"),
        not sp._is_ps_cmd_or_enc_flag("--version"),
        not sp._has_unstaged_temp_script_targeting_protected("echo hello", ws),
    )
    assert all(checks)


def test_turbo_and_classifier_extra_facade_branches(tmp_path: Path) -> None:
    """Covers facade branches in turbo_policy_guard and target_classifier."""
    ws = tmp_path / "ws_turbo"
    (ws / "scripts").mkdir(parents=True)
    ctx_obj, _ = tc._coerce_cmd_ctx_and_root("git status", "git status", ws)
    den_unbal = tc._check_ctx_structural_denial(
        tc.build_command_context('echo "unterminated > scripts/a.py')
    )
    checks = (
        tpg.is_sensitive_read_target(str(ws / ".env"), ws),
        (
            (ssh_den := tpg._is_always_denied_external_path(ws / ".ssh" / "id_rsa", "cid_1"))
            is not None
            and ssh_den.get("decision") == "deny"
        ),
        not tpg._has_reparse_in_gemini_path(ws / "scripts"),
        not tpg._is_allowed_gemini_write_path(ws / "scripts" / "x.py", "cid_1"),
        ctx_obj.raw == "git status",
        not tc._is_safe_temp_git_segment("git -C scripts status", ws),
        den_unbal is not None and den_unbal.get("decision") == "deny",
    )
    assert all(checks)


def test_r1_archive_tar_abbreviations_bundled_c_and_unpack_space() -> None:
    """Regression for R1-SEC-05 (tar --dir= and -vC), Slot2-W3, and M2 archive scan killers."""
    assert "." in sat._extract_archive_targets_segment("tar -xf .staging/a.tar -C .staging --dir=.")
    assert "." in sat._extract_archive_targets_segment(
        "tar -xf .staging/a.tar -C .staging --dire ."
    )
    assert "." in sat._extract_archive_targets_segment("tar -xf .staging/a.tar -C .staging -vC .")
    assert "." in sat._extract_archive_targets_segment("tar -xf .staging/a.tar -C .staging -vC.")
    assert sat._extract_archive_targets_segment("tar -xzf a.tar.gz -C") == ["."]
    assert sat._extract_archive_targets_segment("tar -xzf a.tar.gz -vC") == ["."]
    assert sat._extract_archive_targets_segment("unzip a.zip -d out_dir") == ["out_dir"]
    assert sat._extract_archive_targets_segment("unzip a.zip -dout_dir") == ["out_dir"]
    assert sat._extract_archive_targets_segment(
        "python -c \"import shutil; shutil.unpack_archive ('a.zip', 'scripts/x')\""
    ) == ["scripts/x"]


def test_r2_archive_verb_scoping_bundled_xfc_and_exclude_bypass() -> None:
    """Regression tests for R2 Slot #2: tar -xfC, unzip -C, and --exclude unpack_archive decoy."""
    assert "." in sat._extract_archive_targets_segment("tar -xfC .staging/a.tar .")
    assert sat._extract_archive_targets_segment("unzip -C .staging/a.zip") == ["."]
    res_ex = sat._extract_archive_targets_segment(
        "tar -xf .staging/a.tar --exclude=\"unpack_archive('a','.staging/ok')\""
    )
    assert "." in res_ex


def test_r3_archive_unzip_upper_d_exclude_stop_and_oldstyle_tar() -> None:
    """Regression tests for R3: unzip -D, tar --exclude -C, unzip -x, tar xfC."""
    assert sat._extract_archive_targets_segment("unzip -D .staging/a.zip") == ["."]
    assert sat._extract_archive_targets_segment("tar -xf .staging/a.tar --exclude -C.staging") == [
        "."
    ]
    assert sat._extract_archive_targets_segment(
        "tar -xf .staging/a.tar --exclude --dir=.staging"
    ) == ["."]
    assert sat._extract_archive_targets_segment("unzip .staging/a.zip -x -d.staging") == ["."]
    assert "." in sat._extract_archive_targets_segment("tar xfC .staging/a.tar . -C .staging")


def test_r4_archive_tar_noarg_v_x_and_unzip_password_flag() -> None:
    """Regression tests for R4: tar -v/-x must not swallow -C; unzip -P skips password."""
    assert ".." in sat._extract_archive_targets_segment(
        "tar -xf .staging/a.tar -C .staging -v -C .."
    )
    assert ".." in sat._extract_archive_targets_segment(
        "tar -f .staging/a.tar -C .staging -x -C .."
    )
    assert sat._extract_archive_targets_segment("tar -xf .staging/a.tar -v -C .staging") == [
        ".staging"
    ]
    assert sat._extract_archive_targets_segment("unzip -P -d.staging .staging/a.zip") == ["."]
    assert sat._extract_archive_targets_segment("tar -xs -C.staging/a-b- -f .staging/a.tar") == [
        "."
    ]
    assert sat._extract_archive_targets_segment("unzip -oP -d.staging .staging/a.zip") == ["."]
    assert "." in sat._extract_archive_targets_segment(
        "unzip .staging/a.zip -d .staging -x foo -d ."
    )
    assert "." in sat._extract_archive_targets_segment("unzip .staging/a.zip -d .staging -od .")


def test_r4_fix1_archive_tar_attached_flag_and_unzip_password_deny(tmp_path: Path) -> None:
    """Zero-Mock regressions for W4A-R3-006 (tar -f<att>) and W4A-R3-007 (unzip -P<att>)."""
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    (hub / ".staging" / "ok").mkdir(parents=True)
    tar_cmd = "tar -x -C .staging/ok -f.staging/a.f -C ."
    unzip_spoof = "unzip -uPd.staging/out .staging/a.zip"
    unzip_swallow = "unzip -d .staging/ok -PpassP -d . .staging/evil.zip"

    assert "." in sat._extract_archive_targets_segment(tar_cmd)
    assert sat._extract_archive_targets_segment(unzip_spoof) == ["."]
    assert "." in sat._extract_archive_targets_segment(unzip_swallow)
    assert sat._extract_archive_targets_segment("unzip -d.staging/aP .staging/a.zip") == [
        ".staging/aP"
    ]
    for cmd in (tar_cmd, unzip_spoof, unzip_swallow):
        res = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": cmd}},
            project_root=hub,
        )
        assert res["decision"] == "deny"
    safe_tar = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {"CommandLine": "tar -xzf .staging/a.tar -C .staging/ok"},
        },
        project_root=hub,
    )
    assert safe_tar["decision"] == "allow"
    for adv_cmd in (
        "tar -xPF --directory=.staging/ok -f .staging/a.tar",
        "tar -xPf --directory=.staging/ok",
        "tar -xqf --directory=.staging/ok",
        "tar -x -C .staging/ok -xs -C../.. -f .staging/a.tar",
        "tar -x -C .staging/ok -s -C ../.. -f .staging/a.tar",
        "unzip -o .staging/a.zip -x -qd.staging/ok",
        "unzip .staging/a.zip -x -od .staging/ok",
        "unzip .staging/a.zip -x -foo-d.staging/ok",
        'unzip -o .staging/a.zip "*" -qd.staging/ok',
        "unzip -foo-d.staging/ok .staging/a.zip",
    ):
        adv_res = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": adv_cmd}},
            project_root=hub,
        )
        assert adv_res["decision"] == "deny", f"Expected deny for {adv_cmd}: {adv_res}"
    safe_unzip = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {"CommandLine": "unzip -P secret -d .staging/ok .staging/a.zip"},
        },
        project_root=hub,
    )
    assert safe_unzip["decision"] == "allow"


@pytest.mark.fast
def test_worker_fence_posix_flags_ro_pipeline_cd_and_real_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.nk_hook_gate import worker_fence_helpers as wfh
    from _internal.nk_hook_gate import worker_fence_state as wfs
    from _internal.nk_hook_gate import write_gate
    from _internal.nk_hook_gate import write_gate_shell_guards as wgs

    repo = tmp_path / "wf_repo"
    (repo / ".staging" / "lanes" / "lane1" / "scripts").mkdir(parents=True)
    doc = {"lane_id": "lane1", "mode": "lane_write", "write_allow": ["scripts/**"]}
    for ok_cmd in (
        "cp -p -r .staging/lanes/lane1/scripts/a.py .staging/lanes/lane1/scripts/b.py",
        "mkdir -p -v .staging/lanes/lane1/scripts/sub",
        "Set-Content -Path=.staging/lanes/lane1/scripts/a.py -Value hi",
    ):
        assert wfh.cmd_lane_write_violation(repo, doc, ok_cmd) is None, ok_cmd
    assert (
        wfh.cmd_lane_write_violation(
            repo, doc, "Set-Content -Path=evil.py:.staging/lanes/lane1/scripts/x.py -Value hi"
        )
        == "FENCE_PATH_ESCAPE"
    )

    wf = "scripts/nk_worker_fence.py"
    hub_root = Path(__file__).resolve().parents[1]
    for ro_pipe in (
        f"Get-Content {wf} | Select-Object -First 20",
        f"Get-Content {wf} | head -n 20",
        f"$env:PYTHONUTF8=1; python -B -u {wf} fence-status",
    ):
        assert wgs._check_worker_fence_cli_deny(ro_pipe, hub_root) == {}, ro_pipe
    for bad_pipe in (
        f"Get-Content {wf}; a=nk_worker_; b=fence; python scripts/$a$b.py",
        f"python {wf} fence-revoke | Select-Object -First 10",
        f"Get-Content {wf} | Select-Object -First 1 -ov f",
        f"Get-Item {wf} \u2013ov f",
        f"Get-Item {wf} -ev r",
        f"Get-Item {wf} -pi f",
        f"Select-String -Path {wf} -Pattern 'fence-revoke' | ForEach-Object {{ python $_.Path }}",
        f"cd {tmp_path.as_posix()} && python {wf} fence-status",
    ):
        res = wgs._check_worker_fence_cli_deny(bad_pipe, hub_root)
        assert res.get("reason_code") == "WORKER_FENCE_CLI_DENIED", bad_pipe

    # Zero-Mock real HMAC-signed worker fence with alternate cwd preserves project_root
    hooks_dir, esc_dir, key_p = tmp_path / "nk_hooks", tmp_path / "esc_dir", tmp_path / "wf.key"
    hooks_dir.mkdir()
    esc_dir.mkdir()
    key_p.write_bytes(b"0123456789abcdef0123456789abcdef")
    for k, v in (
        ("NK_HOOKS_TEMP_DIR", str(hooks_dir)),
        ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_p)),
        ("LOCALAPPDATA", str(tmp_path / "la")),
        ("TEMP", str(tmp_path / "t")),
        ("TMP", str(tmp_path / "t")),
    ):
        monkeypatch.setenv(k, v)
    req = {"lane_id": "lane1", "mode": "lane_write", "write_allow": ["scripts/**"], "ttl_sec": 60}
    _, rc = wfs.issue_worker_fence(repo, req, hooks_dir=hooks_dir, key_file=str(key_p), env={})
    assert rc == 0
    for cmd_s, exp_d in (("git status", "allow"), ("echo pwn > scratch/out.txt", "deny")):
        inp = {"CommandLine": cmd_s, "cwd": str(esc_dir)}
        pay = {"tool_name": "run_command", "tool_input": inp}
        assert write_gate.evaluate_pre_tool_use(pay, project_root=repo)["decision"] == exp_d
