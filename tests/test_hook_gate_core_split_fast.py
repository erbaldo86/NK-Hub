# [ROLE]: Zero-Mock branch tests for nk_hook_gate core split modules (constants, init, path_safety).
"""Zero-Mock unit and branch tests for nk_hook_gate core split modules."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.fast

import _internal.nk_hook_gate as hg
from _internal.nk_hook_gate import (
    constants,
    constants_patterns,
    constants_shell_helpers,
    env_gemini_paths,
    path_primitives,
    path_redirection_rules,
    path_safety,
    ps_quote_scanner,
)
from _internal.nk_hook_gate.shell_parser import _norm_exec_verb as _norm_verb
from _internal.nk_hook_gate.shell_tokenize import (
    _split_shell_segments,
    _tokenize_shell_tokens,
)


def _toks(cmd: str) -> list[tuple[str, str, bool]]:
    res = _tokenize_shell_tokens(cmd)
    assert res is not None
    return res


@pytest.mark.parametrize(
    ("tok", "expected"),
    [
        ("-NoProfile", True),
        ("/c", True),
        ("/?", True),
        ("/wd:c:\\tmp", True),
        ("/usr/bin/env", False),
        ("-", False),
        ("plain", False),
    ],
)
def test_constants_is_ps_flag_tok(tok: str, expected: bool) -> None:
    assert constants_shell_helpers._is_ps_flag_tok(tok) is expected


@pytest.mark.parametrize(
    ("tok", "expected"),
    [
        ("/c", True),
        ("/v:on", True),
        ("/?", True),
        ("/cd", False),
        ("/c/d", False),
        ("/c.exe", False),
        ("-c", False),
    ],
)
def test_constants_is_cmd_switch_tok(tok: str, expected: bool) -> None:
    assert constants_shell_helpers._is_cmd_switch_tok(tok) is expected


@pytest.mark.parametrize(
    ("tok", "expected"),
    [
        ("-ep", True),
        ("-executionpolicy", True),
        ("/windowstyle", True),
        ("-noprofile", False),
        ("-", False),
        ("", False),
    ],
)
def test_constants_is_ps_value_flag(tok: str, expected: bool) -> None:
    assert constants_shell_helpers._is_ps_value_flag(tok) is expected


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ('powershell -NoProfile -ExecutionPolicy Bypass -Command "echo hi"', ('"echo hi"', False)),
        ("pwsh -c:Write-Host ok", ("Write-Host ok", True)),
        ("pwsh -c:-", ("", False)),
        ("powershell -File script.ps1", ("", False)),
        ("pwsh -- { Get-Date }", ("Get-Date", True)),
        ("pwsh -NoProfile -", ("", False)),
        ("echo hello", ("", False)),
    ],
)
def test_constants_extract_ps_command_payload(cmd: str, expected: tuple[str, bool]) -> None:
    toks = _toks(cmd)
    assert constants_shell_helpers.extract_ps_command_payload(toks, _norm_verb) == expected
    assert constants_shell_helpers.extract_ps_positional_payload(toks, _norm_verb) == expected[0]


@pytest.mark.parametrize(
    ("cmd", "ps_stdin", "py_stdin"),
    [
        ("pwsh -c:-", True, False),
        ("pwsh -NoProfile -", True, False),
        ("powershell -File script.ps1", False, False),
        ("echo hello", False, False),
        ("python -u -", False, True),
        ("python -W ignore -", False, True),
        ("python -c 'x=1'", False, False),
        ("node -", False, False),
    ],
)
def test_constants_stdin_flag_tokens(cmd: str, ps_stdin: bool, py_stdin: bool) -> None:
    toks = _toks(cmd)
    assert constants_shell_helpers.has_ps_stdin_flag_tokens(toks, _norm_verb) is ps_stdin
    assert constants_shell_helpers.has_py_stdin_flag_tokens(toks, _norm_verb) is py_stdin


def test_constants_here_strings_and_ps_comments() -> None:
    sq = "@'\nline1\n'@; echo ok"
    assert constants_shell_helpers._match_here_string_open(sq, 0) == (3, "'")
    assert constants_shell_helpers._consume_here_string_raw(sq, 0, len(sq)) == 11
    assert constants_shell_helpers._match_here_string_open("echo", 0) is None
    assert constants_shell_helpers._find_sq_here_string_close("@'\nno_close", 3) == -1

    dq = "@\"\n$( <# cmt #> 'a''b' (1) `\"x`\" )\n\"@ | python"
    close_i = constants_shell_helpers._consume_here_string_raw(dq, 0, len(dq))
    assert close_i is not None
    assert dq[close_i:].strip() == "| python"

    nested_dq = '@"\n$(@"\ninner\n"@)\n"@'
    assert constants_shell_helpers._find_here_string_close(nested_dq, 3, '"') == len(nested_dq)


def test_constants_stdin_exec_and_strip_comments() -> None:
    commented = "echo hi # comment | not_pipe\n| <# block #> python"
    assert "#" not in constants_shell_helpers._strip_ps_comments_raw(commented)
    assert (
        constants_shell_helpers.has_stdin_shell_exec(
            commented, _split_shell_segments, _tokenize_shell_tokens, _norm_verb
        )
        is True
    )
    assert (
        constants_shell_helpers.has_stdin_shell_exec(
            "echo a || python -V", _split_shell_segments, _tokenize_shell_tokens, _norm_verb
        )
        is False
    )
    assert (
        constants_shell_helpers.has_stdin_shell_exec(
            "python < script.py", _split_shell_segments, _tokenize_shell_tokens, _norm_verb
        )
        is True
    )


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("cd /d C:\\work", "C:\\work"),
        ('cd/d"C:\\work"', "C:\\work"),
        ("cd..", ".."),
        ("Set-Location -Path:sub", "sub"),
        ("echo hi", ""),
    ],
)
def test_constants_extract_cd_target(cmd: str, expected: str) -> None:
    skip_f = frozenset(("-path", "/d", "-literalpath"))
    pfx = ("-path:", "-literalpath:")
    got = constants.extract_cd_target(
        _toks(cmd), _norm_verb, constants._CD_SHELL_VERBS, skip_f, pfx
    )
    assert got == expected


def test_constants_promote_gate_and_facade() -> None:
    prom_words = [
        "&",
        "python",
        "scripts/win32_2pc_engine.py",
        "--milestone",
        "M1",
        "--promote-staging",
    ]
    assert constants.has_win32_2pc_promote_tokens(prom_words) is True
    assert (
        constants.has_win32_2pc_promote_tokens(["rg", "win32_2pc_engine.py", "--promote-staging"])
        is False
    )
    assert constants.pre_command_gate("python scripts/echo.py") == {}
    first_bad = next(iter(constants.HALLUCINATED_SCRIPT_DENYLIST))
    assert constants.pre_command_gate(f"python {first_bad}")["decision"] == "deny"
    assert "```" not in constants._strip_markdown_code_spans("ok ```code``` done")
    assert "_MCP_MUTATING_TOOL_RE" in dir(constants)
    assert constants._MCP_CHROME_DEVTOOLS_TOOLS is constants_patterns._MCP_CHROME_DEVTOOLS_TOOLS
    with pytest.raises(AttributeError):
        getattr(constants, "_DOES_NOT_EXIST_XYZ")


@pytest.mark.parametrize(
    ("cmd", "tbs_ok", "dquote_haz"),
    [
        ('robocopy "C:\\src\\" C:\\dst', True, False),
        ('python "C:\\src\\"', False, True),
        ('dir "C:\\src\\" "C:\\b"', False, True),
        ('dir "C:\\src\\"glued', False, True),
        ('dir "-flag\\"', False, True),
        ('dir "$env:TEMP\\"', False, True),
        ('dir "C:\\src\\"; id', False, True),
        ('dir "C:\\src\\" "unbalanced', False, True),
        ('dir a\\"b"', False, True),
        ('dir "C:\\a\\""', False, True),
    ],
)
def test_ps_quote_scanner_dquote_and_tbs(cmd: str, tbs_ok: bool, dquote_haz: bool) -> None:
    got = ps_quote_scanner._ps_scan_trailing_bs_tokens(cmd)
    assert (got is not None) is tbs_ok
    assert ps_quote_scanner._has_ps_posix_dquote_hazard(cmd) is dquote_haz


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("echo $'a\\'b'", True),
        ("echo $'a\\c'b'", True),
        ("echo $'unterminated\\'", True),
        ("echo $'safe'", False),
        ("echo \"$'a\\'b'\"", False),
    ],
)
def test_ps_quote_scanner_ansic_hazard(cmd: str, expected: bool) -> None:
    assert ps_quote_scanner._has_ps_posix_ansic_squote_hazard(cmd) is expected


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("echo \\'; rm -rf /", True),
        ("echo \\'foo\\'", False),
        ("echo \\';id\\'", True),
        ("echo \"\\'safe\\'\"", False),
        ("echo plain", False),
    ],
)
def test_ps_quote_scanner_squote_hazard(cmd: str, expected: bool) -> None:
    assert ps_quote_scanner._has_ps_posix_squote_hazard(cmd) is expected
    if cmd == "echo plain":
        assert ps_quote_scanner._has_any_ps_posix_quote_hazard(cmd) is False


def test_ps_quote_scanner_inline_python_extractor() -> None:
    p1, s1 = ps_quote_scanner.extract_python_inline_c_payloads(
        _toks('env -u X A=1 python3.12 -Bc"print(1)"')
    )
    assert p1 == ["print(1)"]
    assert bool(s1)
    p2, s2 = ps_quote_scanner.extract_python_inline_c_payloads(
        _toks("env -- py -W ignore -c 'x=2'")
    )
    assert p2 == ["x=2"]
    assert len(s2) == 2
    assert ps_quote_scanner.extract_python_inline_c_payloads([]) == ([], set())
    assert ps_quote_scanner.extract_python_inline_c_payloads(_toks("git status")) == ([], set())


def test_env_gemini_paths_expansion_and_runtime_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_tmp = tmp_path / "tdir"
    custom_tmp.mkdir()
    monkeypatch.setenv("TEMP", str(custom_tmp))
    monkeypatch.setenv("TMP", str(custom_tmp))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "la"))
    from _internal.nk_common import nvme_storage_guards as nsg

    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: tmp_path / "la")
    assert env_gemini_paths.expand_temp_env_vars("%TEMP%/a.log").startswith(str(custom_tmp))
    assert env_gemini_paths.expand_temp_env_vars("$env:TMP/b.log").startswith(str(custom_tmp))
    assert env_gemini_paths.expand_temp_env_vars("plain/path") == "plain/path"
    assert str(tmp_path / "la") in env_gemini_paths._expand_sensitive_path("%LOCALAPPDATA%/x")
    assert env_gemini_paths._expand_sensitive_path("~/foo").endswith("foo")

    hooks_dir = custom_tmp / "nk_hooks" / "state.json"
    mission_dir = custom_tmp / "nk_mission_hub" / "bus.db"
    exempt_dir = tmp_path / ".staging" / "nk_mission_hub" / "mod.py"
    assert env_gemini_paths.is_protected_temp_runtime_dir(hooks_dir, hooks_dir.parts) is True
    assert env_gemini_paths.is_protected_temp_runtime_dir(mission_dir, mission_dir.parts) is True
    assert env_gemini_paths.is_protected_temp_runtime_dir(exempt_dir, exempt_dir.parts) is False


def test_env_gemini_paths_ro_allowlist_and_candidates(tmp_path: Path) -> None:
    assert env_gemini_paths.is_safe_teamwork_run_id("run_01-ok") is True
    assert env_gemini_paths.is_safe_teamwork_run_id("..") is False
    assert env_gemini_paths.is_safe_teamwork_run_id("a..b") is False

    ok_skill = "C:/Users/u/.gemini/antigravity/builtin/skills/demo/SKILL.md"
    ok_mcp = "~/.gemini/antigravity/mcp/srv/schema.json"
    ok_plug = "~/.gemini/config/plugins/p1/skills/s1/SKILL.md"
    assert env_gemini_paths.is_ro_gemini_allowlisted_str(ok_skill) is True
    assert env_gemini_paths.is_ro_gemini_allowlisted_str(ok_mcp) is True
    assert env_gemini_paths.is_ro_gemini_allowlisted_str(ok_plug) is True
    assert env_gemini_paths.is_ro_gemini_allowlisted_str("~/.gemini/../secret") is False

    fake_file = tmp_path / "SKILL.md"
    fake_file.write_text("ok", encoding="utf-8")
    assert (
        env_gemini_paths.is_allowed_gemini_ro_cand(
            ["antigravity", "brain", "cid1", "plan.md"], True, "cid1", False, fake_file
        )
        is True
    )
    assert (
        env_gemini_paths.is_allowed_gemini_ro_cand(
            ["antigravity", "brain", "cid1"], True, "default_0", False, fake_file
        )
        is False
    )
    assert (
        env_gemini_paths.is_allowed_gemini_ro_cand(
            ["antigravity", "scratch", "teamwork", "run1", "out.md"], True, None, False, fake_file
        )
        is True
    )
    assert (
        env_gemini_paths.is_allowed_gemini_ro_cand(
            ["config", "plugins", "p1", "skills", "SKILL.md"], True, None, True, fake_file
        )
        is True
    )


@pytest.mark.parametrize(
    ("cid", "expected"),
    [("conv_123-ABC", True), ("", False), ("a" * 65, False), ("../bad", False), (123, False)],
)
def test_init_is_safe_conv_id(cid: Any, expected: bool) -> None:
    assert hg._is_safe_conv_id(cid) is expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"is_subagent": True}, True),
        ({"isSubagent": "true"}, True),
        ({"subagent": "nk-builder-agent"}, True),
        ({"context": {"domain_id": "DOM-03"}}, True),
        ({"agent": {"name": "nk-scribe-agent"}}, True),
        ({"parent_agent": "orch"}, True),
        ({"agent": {"name": "nk-orchestrator"}}, False),
        ("not-a-dict", False),
    ],
)
def test_init_leaf_subagent_payload(payload: Any, expected: bool) -> None:
    assert hg.is_leaf_subagent_payload(payload) is expected


def test_init_tools_command_context_and_lazy_exports() -> None:
    assert hg.is_known_ro_or_delegation_tool("read_file") is True
    assert hg.is_known_ro_or_delegation_tool("send_message") is True
    assert hg.is_known_ro_or_delegation_tool("search_web") is False
    assert hg.is_known_ro_or_delegation_tool("") is False

    ctx = hg.build_command_context("echo hi # comment\npython -V")
    assert ctx.raw.startswith("echo hi")
    assert ctx.any_unbalanced_quotes is False
    assert ctx.unwrap_depth_exceeded is False
    assert hg.resolve_lazy_export("_deny_leaf_cabina_write") is None
    assert hg.resolve_lazy_export("_canonical_path") == "_internal.nk_hook_gate.path_safety"
    assert "_canonical_path" in hg.get_lazy_export_map()


def test_path_primitives_nt_device_and_ads() -> None:
    assert path_primitives._is_nt_device_namespace(r"\\.\PhysicalDrive0") is True
    assert path_primitives._is_nt_device_namespace(r"\\?\GLOBALROOT\x") is True
    assert path_primitives._is_nt_device_namespace(r"\\?\Device\Harddisk0") is True
    assert path_primitives._is_nt_device_namespace("bad\x00path") is True
    assert path_primitives._is_nt_device_namespace(r"\\?\C:\ok\a.py") is False
    assert path_primitives._strip_nt_prefix(r"\\?\UNC\srv\share") == r"\\srv\share"
    assert path_primitives._strip_nt_prefix(r"\\?\C:\ok\a.py") == r"C:\ok\a.py"
    assert path_primitives._has_ntfs_ads_stream(r"C:\dir\file.txt:hidden") is True
    assert path_primitives._has_ntfs_ads_stream(r"C:\dir\file.txt") is False
    assert path_primitives._has_ntfs_ads_stream(r"$env:TEMP\file.txt") is False


def _make_hub(tmp_path: Path) -> Path:
    hub = tmp_path / "NK_Hub"
    for sub in ("scripts", ".staging/scripts", "nk_diagnostics", "scratch"):
        (hub / sub).mkdir(parents=True)
    (hub / "scripts" / "adr_engine.py").write_text("# marker\n", encoding="utf-8")
    return hub


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("nul", True),
        ("/dev/null", True),
        ("%TEMP%/out.log", True),
        ("nk_diagnostics/run.log", True),
        ("scripts/nk_diagnostics/x", False),
        (".staging/scripts/a.py", True),
        (".staging/lanes/l1/a.py", False),
        ("scripts/bad.py", False),
        (".env", False),
        ("$unknown_var", False),
        ("file.txt:ads", False),
        ("$(evil)", False),
        ("../escape.txt", False),
    ],
)
def test_path_redirection_is_safe_target(tmp_path: Path, target: str, expected: bool) -> None:
    hub = _make_hub(tmp_path)
    assert path_redirection_rules._is_safe_redirection_target(target, hub) is expected


def test_path_redirection_sanitize_staged_tokens() -> None:
    cmd = (
        "copy .staging/a.py %temp%/b.log scripts/.staging/c.py .staging/../d.py $(x)/.staging/e.py"
    )
    san = path_redirection_rules._sanitize_staged_tokens_in_cmd(cmd)
    assert "__staged_safe__" in san
    assert "__temp_safe__" in san
    assert "scripts/.staging/c.py" in san
    assert ".staging/../d.py" in san
    assert "$(x)/.staging/e.py" in san


@pytest.mark.parametrize(
    ("rel_or_raw", "expected_code"),
    [
        ("__empty_redirect__", "deny"),
        (r"\\.\pipe\x", "deny"),
        ("a`nb", "deny"),
        ("x.txt:ads", "deny"),
        ("%LOCALAPPDATA%/nk_hub/train.db", "PROTECTED_LOCALAPPDATA_NK_STATE"),
        ("ONLINE_TARGET", "NK_PROGET_ONLINE_READONLY"),
        ("HUB:.env", "D4_SECRET_WRITE_DENIED"),
        ("HUB:PATCH_NOTES.md", "deny"),
        ("HUB:oracle_lock.json", "deny"),
        ("HUB:nk_tracking/ACTIVE.json", "deny"),
        ("HUB:quality_baseline.json", "deny"),
        ("HUB:checkpoint_1.json", "deny"),
        ("HUB:scripts/x.py", "deny"),
        ("HUB:root_unlisted.txt", "deny"),
        ("HUB:.staging/scripts/x.py", None),
        ("HUB:scratch/note.txt", None),
    ],
)
def test_path_redirection_classify_violation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rel_or_raw: str, expected_code: str | None
) -> None:
    hub = _make_hub(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalApp"))
    if rel_or_raw == "ONLINE_TARGET":
        target = str(tmp_path / "NK Proget" / "Online" / "app.py")
    elif rel_or_raw.startswith("HUB:"):
        target = str(hub / rel_or_raw[4:])
    else:
        target = rel_or_raw
    verdict = path_redirection_rules._classify_redirection_target_violation(target, hub)
    if expected_code is None:
        assert verdict is None
    elif expected_code == "deny":
        assert verdict is not None and verdict["decision"] == "deny"
    else:
        assert verdict is not None and verdict["reason_code"] == expected_code


def _make_hub_and_cabina(tmp_path: Path) -> tuple[Path, Path]:
    hub = _make_hub(tmp_path)
    cab = tmp_path / "NK_Cabina"
    (cab / "state").mkdir(parents=True)
    (cab / ".cabina_control_plane").write_text("{}", encoding="utf-8")
    return hub, cab


def test_path_safety_cabina_workspace_and_redirections(tmp_path: Path) -> None:
    hub, cab = _make_hub_and_cabina(tmp_path)
    assert path_primitives._is_cabina_workspace_root(cab) is True
    assert path_primitives._is_cabina_workspace_root(hub) is False
    assert path_primitives._is_cabina_data_subpath(cab / "state" / "s.json", cab) is True
    assert path_primitives._is_cabina_data_subpath(cab / "state" / "evil.py", cab) is False
    assert path_primitives._is_cabina_data_subpath(cab / "code" / "a.md", cab) is False
    assert path_primitives._is_cabina_data_subpath(cab / "state" / "a,b.json", cab) is False

    assert path_redirection_rules._is_safe_redirection_target("nul", cab) is True
    assert path_redirection_rules._is_safe_redirection_target("%TEMP%/a.log", cab) is False
    v_empty = path_redirection_rules._classify_redirection_target_violation(
        "__empty_redirect__", cab
    )
    v_dyn = path_redirection_rules._classify_redirection_target_violation("a`b", cab)
    v_code = path_redirection_rules._classify_redirection_target_violation(
        str(cab / "code" / "x.py"), cab
    )
    assert v_empty is not None and v_empty["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert v_dyn is not None and v_dyn["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert v_code is not None and v_code["reason_code"] == "CABINA_CONTROL_PLANE_RO"


def test_path_safety_leaf_cabina_guard_and_reparse(tmp_path: Path) -> None:
    hub, cab = _make_hub_and_cabina(tmp_path)
    assert path_safety._is_whitelisted_outside_staging(cab / "state" / "ok.json", cab) is True
    assert path_safety._is_whitelisted_outside_staging(cab / "board.md", hub) is True
    assert path_safety._is_whitelisted_outside_staging(cab / "bin.exe", hub) is False
    assert path_safety._is_whitelisted_outside_staging(cab / ".git" / "HEAD", hub) is False

    leaf_den = path_safety._deny_leaf_cabina_write(cab / "state" / "s.json", hub, is_leaf=True)
    assert leaf_den is not None and leaf_den["reason_code"] == "LEAF_CABINA_WRITE_DENIED"
    assert path_safety._deny_leaf_cabina_write(cab / "state" / "s.json", hub, is_leaf=False) is None
    assert (
        path_safety._deny_leaf_cabina_write(hub / "scratch" / "ok.txt", hub, is_leaf=True) is None
    )
    assert path_safety._is_temp_root_path(tmp_path) is True

    outside = tmp_path / "outside_dir"
    outside.mkdir()
    link_p = hub / "link_out"
    assert _make_dir_reparse(outside, link_p) is True
    try:
        assert path_primitives._has_ancestor_reparse_escape(str(link_p / "pwn.py"), hub) is True
        assert (
            path_primitives._has_unnorm_reparse_before_dotdot("link_out/../scratch/a.txt", hub)
            is True
        )
    finally:
        if os.name == "nt":
            os.rmdir(link_p)
        else:
            link_p.unlink()


def test_path_safety_temp_root_and_cabina_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub, cab = _make_hub_and_cabina(tmp_path)
    ex06 = tmp_path / "LocalApp" / "nk_hub"
    ex06.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalApp"))
    assert path_safety._is_temp_root_path(ex06 / "state.db") is False
    assert path_safety._is_temp_root_path(Path(r"C:\Antigravity\NK_Hub\scripts")) is False
    assert path_safety._is_any_cabina_path(cab / "state" / "a.json", cab) is True
    assert path_safety._is_any_cabina_path(tmp_path / "other" / "NK_Cabina" / "x", hub) is True
    assert path_primitives._resolve_effective_hub_root(tmp_path) == path_primitives._canonical_path(
        hub
    )
    assert path_primitives._resolve_target_path("NK_Hub/scratch/a.txt", hub).name == "a.txt"
    assert path_primitives._is_safe_temp_marker_path("c:/u/appdata/local/temp/x.log") is True
    assert path_primitives._is_safe_temp_marker_path("scripts/appdata/local/temp/x.log") is False
    assert path_primitives._is_safe_temp_marker_path("a/../b") is False


def test_path_primitives_hardlink_and_cabina_dotdot(tmp_path: Path) -> None:
    _, cab = _make_hub_and_cabina(tmp_path)
    orig = cab / "state" / "orig.json"
    orig.write_text("{}", encoding="utf-8")
    hl = cab / "state" / "hard.json"
    os.link(str(orig), str(hl))
    assert path_primitives._has_hardlink(hl) is True
    assert path_primitives._is_cabina_data_subpath(hl, cab) is False
    assert (
        path_primitives._is_cabina_data_subpath(orig, cab, raw_target="state/../state/orig.json")
        is False
    )
    assert path_primitives._has_hardlink(cab / "state" / "missing.json") is False


def test_env_gemini_extra_placeholders_and_runtime_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_hooks = tmp_path / "custom_hooks_dir"
    custom_hooks.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(custom_hooks))
    assert (
        env_gemini_paths.is_protected_temp_runtime_dir(
            custom_hooks / "a.json", (custom_hooks / "a.json").parts
        )
        is True
    )
    assert env_gemini_paths._lookup_env_placeholder("WINDIR")
    assert env_gemini_paths._lookup_env_placeholder("PROGRAMFILES")
    assert env_gemini_paths._lookup_env_placeholder("PROGRAMFILES(X86)")
    assert env_gemini_paths._lookup_env_placeholder("TEMP")
    skill_f = tmp_path / "SKILL.md"
    skill_f.write_text("x", encoding="utf-8")
    assert (
        env_gemini_paths.is_allowed_gemini_ro_cand(
            ["antigravity", "builtin", "skills", "s1", "SKILL.md"], True, None, True, skill_f
        )
        is True
    )
    assert (
        env_gemini_paths.is_allowed_gemini_ro_cand(
            ["antigravity", "scratch", "teamwork", "..", "x"], True, None, True, skill_f
        )
        is False
    )
    assert (
        env_gemini_paths.is_allowed_gemini_ro_cand(
            ["config", "other", "secret.json"], True, None, True, skill_f
        )
        is False
    )


def test_ps_quote_scanner_squote_and_escaped_dquote_tbs() -> None:
    toks = ps_quote_scanner._ps_scan_trailing_bs_tokens('robocopy \'a\'\'b\' """x""" "C:\\src\\"')
    assert toks is not None
    assert toks[1][1] == "a'b"
    assert toks[2][1] == '"x"'
    assert toks[3][1] == "C:\\src\\"
    assert ps_quote_scanner._env_flag_takes_value("--unset") is True
    assert ps_quote_scanner._env_flag_takes_value("-iu") is True
    assert ps_quote_scanner._env_flag_takes_value("-i") is False


def _make_dir_reparse(target: Path, link_p: Path) -> bool:
    try:
        os.symlink(str(target), str(link_p), target_is_directory=True)
        return True
    except OSError:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link_p))
            return True
        return False


def test_r1_expand_temp_localappdata_and_redir_reparse_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for R1-SEC-09 (LOCALAPPDATA parent) and R1-REG-01 (redir reparse hook)."""
    fake_temp = tmp_path / "Users" / "dev" / "AppData" / "Local" / "Temp"
    fake_temp.mkdir(parents=True)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("TEMP", str(fake_temp))
    from _internal.nk_common import nvme_storage_guards as nsg

    def _no_shell_appdata(**_kw: object) -> Path:
        raise OSError("no_shell")

    monkeypatch.setattr(nsg, "resolve_local_appdata_dir", _no_shell_appdata)
    expanded = env_gemini_paths.expand_temp_env_vars("%LOCALAPPDATA%/nk_hub/k.key")
    assert expanded.replace("\\", "/").endswith("/AppData/Local/nk_hub/k.key")

    monkeypatch.setattr(path_safety, "_has_ancestor_reparse_escape", lambda *_a: True)
    assert (
        path_redirection_rules._is_safe_redirection_target("nk_diagnostics/x.log", tmp_path)
        is False
    )
    assert path_redirection_rules._is_safe_redirection_target("%TEMP%/x.log", tmp_path) is False
    monkeypatch.setattr(
        path_safety, "_has_ancestor_reparse_escape", path_primitives._has_ancestor_reparse_escape
    )
    monkeypatch.setattr(path_redirection_rules, "_has_ancestor_reparse_escape", lambda *_a: True)
    assert (
        path_redirection_rules._is_safe_redirection_target("nk_diagnostics/x.log", tmp_path)
        is False
    )
    monkeypatch.setattr(
        path_redirection_rules,
        "_has_ancestor_reparse_escape",
        path_primitives._has_ancestor_reparse_escape,
    )
    assert (
        path_redirection_rules._is_safe_redirection_target("nk_diagnostics/x.log", tmp_path) is True
    )
    assert (
        path_redirection_rules._is_safe_redirection_target("nk_diagnostics/.env", tmp_path) is False
    )
    assert path_redirection_rules._is_safe_redirection_target("%TEMP%/priv.key", tmp_path) is False
