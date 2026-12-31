# [ROLE]: Zero-Mock branch tests for inline_fast_ro, inline_io_primitives, cli_fastpath_helpers.
"""Zero-Mock unit and branch tests for nk_hook_gate inline RO, IO, and CLI fast-path helpers."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast


def _ensure_scripts_path() -> Path:
    for anc in Path(__file__).resolve().parents:
        cand = anc / "scripts"
        if (cand / "_internal").is_dir():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return anc
    raise RuntimeError("NK_Hub root not found")


_HUB_ROOT = _ensure_scripts_path()

from _internal.nk_hook_gate import cli_fastpath_helpers as cfh
from _internal.nk_hook_gate import inline_fast_ro as ifr
from _internal.nk_hook_gate import inline_io_primitives as iio


def test_inline_io_cid_reparse_and_json_strict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NK_CONVERSATION_ID", "cid_alpha-1")
    assert iio.inline_env_cid() == "cid_alpha-1"
    assert iio.is_valid_inline_cid("abc_123-XYZ") is True
    assert iio.is_valid_inline_cid("") is False
    assert iio.is_valid_inline_cid("bad/cid") is False
    assert iio.is_valid_inline_cid("a" * 65) is False
    assert iio.inline_is_reparse(str(tmp_path / "missing_xyz")) is False
    assert iio.inline_is_reparse(str(tmp_path)) is False

    assert iio.parse_inline_json_dict("") == {}
    assert iio.parse_inline_json_dict("\ufeff{}") == {}
    assert iio.parse_inline_json_dict('{"a": 1, "b": 2.5}') == {"a": 1, "b": 2.5}
    assert iio.parse_inline_json_dict('{"a": 1, "a": 2}') is None
    assert iio.parse_inline_json_dict('{"x": NaN}') is None
    assert iio.parse_inline_json_dict("[1, 2]") is None
    assert iio.parse_inline_json_dict('{"a": 1} trailing') is None


def test_inline_io_stdlib_depth_and_file_read(tmp_path: Path) -> None:
    assert iio.inline_json_stdlib('{"ok": true}') == {"ok": True}
    assert iio.inline_json_stdlib('{"a": 1, "a": 2}') is None
    assert iio.inline_json_stdlib('{"x": Infinity}') is None
    assert iio.inline_json_stdlib("[1]") is None

    deep: dict[str, object] = {}
    cur = deep
    for _ in range(35):
        nxt: dict[str, object] = {}
        cur["k"] = nxt
        cur = nxt
    assert iio.json_depth_ok(deep, limit=32) is False
    assert iio.json_depth_ok({"a": [1, {"b": 2}]}, limit=32) is True

    with pytest.raises(ValueError, match="non_finite_float"):
        iio.finite_float("nan")
    with pytest.raises(ValueError, match="Infinity"):
        iio.bad_json_const("Infinity")

    assert iio.inline_read_dict_file(str(tmp_path / "absent.json")) == (False, None)
    assert iio.inline_read_dict_file(str(tmp_path)) == (True, None)
    jf = tmp_path / "good.json"
    jf.write_text('{"k": "v"}', encoding="utf-8")
    assert iio.inline_read_dict_file(str(jf)) == (True, {"k": "v"})


def test_inline_io_stdin_and_localappdata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old_stdin = sys.stdin
    try:
        sys.stdin = None  # type: ignore[assignment]
        assert iio.inline_read_stdin_raw() == ""
        sys.stdin = io.StringIO('{"hello": 1}')
        assert iio.inline_read_stdin_raw() == '{"hello": 1}'
        assert iio.inline_abort('{"restored": 2}') is None
        assert sys.stdin.read() == '{"restored": 2}'
    finally:
        sys.stdin = old_stdin

    sub_la = tmp_path / "la_test"
    sub_la.mkdir()
    monkeypatch.setenv("TEMP", str(tmp_path))
    assert Path(iio.resolve_win32_localappdata({"LOCALAPPDATA": str(sub_la)})).is_dir()


def test_inline_io_checked_paths_validation() -> None:
    assert iio.is_checked_path_key(123, ("path",), iio.PATH_CANONICAL_NAMES) is False
    assert iio.is_checked_path_key("File_Path", (), iio.PATH_CANONICAL_NAMES) is True
    assert iio.validate_checked_path_val(None) == (True, None)
    assert iio.validate_checked_path_val(True) == (False, None)
    assert iio.validate_checked_path_val("a\x00b") == (False, None)
    assert iio.validate_checked_path_val("bad. ") == (False, None)
    assert iio.validate_checked_path_val("scripts/a.py") == (True, "scripts/a.py")
    assert (
        iio.inline_extract_checked_paths({"CommandLine": "dir"}, ("path",), staging_mode=True)
        is None
    )
    assert (
        iio.inline_extract_checked_paths(
            {"Path": "a.py", "TargetFile": "b.py"}, ("Path",), staging_mode=True
        )
        is None
    )
    assert iio.inline_extract_checked_paths(
        {"Path": "a.py", "other": 1}, ("Path",), staging_mode=True
    ) == ["a.py"]
    assert iio.inline_extract_checked_paths({"Path": 123}, ("Path",), staging_mode=False) is None


def _non_d4_ws_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ifr._FAST_EX06_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("NK_HOOK_DEBUG", raising=False)
    clean_env_dir = tmp_path / "env_iso"
    clean_env_dir.mkdir(exist_ok=True)
    for k in (
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "XDG_DATA_HOME",
        "TEMP",
        "TMP",
        "TMPDIR",
    ):
        monkeypatch.setenv(k, str(clean_env_dir))
    if not ifr._inline_hits_d4(str(_HUB_ROOT)):
        return _HUB_ROOT
    if os.name != "nt" and Path("/usr").is_dir():
        return Path("/usr")
    anchor = Path(_HUB_ROOT.anchor)
    return anchor if anchor.is_dir() else _HUB_ROOT


def test_inline_fast_ro_d4_env_and_ws_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_p = ifr._inline_env_prefixes(
        os_name="posix", env={"HOME": str(tmp_path), "TEMP": str(tmp_path)}
    )
    assert len(env_p) >= 1
    assert ifr._inline_hits_d4("path/to/.env", env_prefixes=()) is True
    assert ifr._inline_hits_d4("nk_tracking/a.md", allow_nk_tracking=True, env_prefixes=()) is False
    assert ifr._inline_hits_d4("nk_tracking/a.md", allow_nk_tracking=False, env_prefixes=()) is True
    assert ifr._inline_hits_d4("some/nk_hub/x", check_nk_hub=True, env_prefixes=()) is True
    assert ifr._inline_hits_d4("scripts/ok.py", env_prefixes=()) is False

    assert ifr._inline_payload_ws_root({"workspacePaths": [" ", "/ws/a"]}) == "/ws/a"
    assert ifr._inline_payload_ws_root({"projectRoot": "/ws/b"}) == "/ws/b"
    assert ifr._inline_payload_ws_root({}) is None

    # Non-D4 root passes safe_ws; tmp_path matching TEMP env prefix is blocked.
    safe_ws = _non_d4_ws_root(tmp_path, monkeypatch)
    ws_ok = ifr._inline_safe_ws(str(safe_ws), {}, env_prefixes=())
    assert ws_ok is not None
    assert (
        ifr._inline_safe_ws(
            str(tmp_path), {}, env_prefixes=(str(tmp_path).replace("\\", "/").lower(),)
        )
        is None
    )
    assert ifr._is_appdata_nk_hub_scope("C:/Users/u/AppData/Local", "x", env={}) is True
    assert ifr._is_appdata_nk_hub_scope(str(safe_ws), "scripts/a.py", env={}) is False


def test_inline_fast_ro_path_checks_and_hub_rel_stripping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    safe_ws = _non_d4_ws_root(tmp_path, monkeypatch)
    ws_ok = ifr._inline_safe_ws(str(safe_ws), {}, env_prefixes=())
    assert ws_ok is not None
    ws_abs, ws_nc = ws_ok

    assert (
        ifr._inline_safe_ro_path("README.md", ws_abs, ws_nc, tool_name="read_file", env_prefixes=())
        is True
    )
    assert (
        ifr._inline_safe_ro_path(
            "nk_tracking/active_context.md", ws_abs, ws_nc, tool_name="read_file", env_prefixes=()
        )
        is True
    )
    assert (
        ifr._inline_safe_ro_path(
            "nk_tracking/reports_and_briefs/r.md",
            ws_abs,
            ws_nc,
            tool_name="view_file",
            env_prefixes=(),
        )
        is True
    )
    assert (
        ifr._inline_safe_ro_path(
            "nk_tracking/oracle_lock.json", ws_abs, ws_nc, tool_name="read_file", env_prefixes=()
        )
        is False
    )
    assert (
        ifr._inline_safe_ro_path(
            "nk_tracking/active_context.md", ws_abs, ws_nc, tool_name="grep_search", env_prefixes=()
        )
        is False
    )
    outside_target = "Z:\\outside\\win.ini" if os.name == "nt" else "/etc/passwd"
    assert ifr._inline_safe_ro_path(outside_target, ws_abs, ws_nc, env_prefixes=()) is False
    assert ifr._inline_safe_ro_path("file:stream", ws_abs, ws_nc, env_prefixes=()) is False


def test_inline_fast_ro_raw_nkt_and_hub_rel_stripping(tmp_path: Path) -> None:
    assert ifr._inline_raw_nkt_ok("nk_tracking/bad. ") is False
    assert ifr._inline_raw_nkt_ok("nk_tracking/$var") is False
    assert ifr._inline_raw_nkt_ok("nk_tracking/../x") is False

    fake_parent = tmp_path / "hub_parent"
    (fake_parent / "NK_Hub" / "scripts").mkdir(parents=True)
    assert ifr._strip_verified_hub_repo_rel("NK_Hub/README.md", str(fake_parent)) == "README.md"
    assert ifr._strip_verified_hub_repo_rel("NK_Hub", str(fake_parent)) == ""
    assert ifr._strip_verified_hub_repo_rel("other/file.py", str(fake_parent)) == "other/file.py"


def test_inline_fast_ro_cli_flags_ro_only_and_post_tool_use(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    safe_ws = _non_d4_ws_root(tmp_path, monkeypatch)

    assert ifr._scan_cli_flags(["--shadow"], ("--event",)) is None
    assert ifr._parse_flag_value(["--event", "PostToolUse"], {"--event": "event"}) is None
    assert ifr._parse_flag_value(
        ["--native-contract", "--event=PreToolUse", "--project-root", str(safe_ws)],
        {"--event": "event", "--project-root": "project_root"},
    ) == (True, "PreToolUse", str(safe_ws))

    assert ifr._has_unsafe_inline_ro_fields({"CommandLine": "ls"}, env_prefixes=()) is True
    assert ifr._has_unsafe_inline_ro_fields({"Query": "holdout"}, env_prefixes=()) is True
    assert ifr._extract_inline_ro_args({"tool_name": "write_file", "tool_input": {}}) is None
    assert (
        ifr._extract_inline_ro_args({"tool_name": "read_file", "tool_input": {"bad-k": 1}}) is None
    )

    old_stdin = sys.stdin
    try:
        good_pay = json.dumps(
            {
                "tool_name": "read_file",
                "tool_input": {"Path": "README.md"},
                "projectRoot": str(safe_ws),
            }
        )
        sys.stdin = io.StringIO(good_pay)
        rc = ifr._try_inline_ro_only(["--ro-only", "--event", "PreToolUse", "--native-contract"])
        assert rc == 0
        assert json.loads(capsys.readouterr().out) == {"decision": "allow"}

        sys.stdin = io.StringIO('{"tool_name": "write_file", "tool_input": {"Path": "x"}}')
        assert ifr._try_inline_ro_only(["--ro-only", "--event", "PreToolUse"]) is None

        sys.stdin = io.StringIO('{"tool_name": "read_file", "tool_input": "{\\"Path\\": \\"a\\"}"}')
        assert ifr._try_inline_post_tool_use(["post-tool-use", "--event", "PostToolUse"]) == 0
        assert capsys.readouterr().out.strip() == "{}"

        sys.stdin = io.StringIO('{"tool_name": "swarm", "tool_input": {"action": "add"}}')
        assert ifr._try_inline_post_tool_use(["post-tool-use", "--event", "PostToolUse"]) is None
    finally:
        sys.stdin = old_stdin


def test_inline_parse_slim_hook_args() -> None:
    ns = ifr._parse_slim_hook_args(
        [
            "browser-loopback",
            "--native-contract",
            "--ro-only",
            "--event=PostToolUse",
            "--project-root",
            "C:/ws",
            "--ports=3000,5173",
            "--ttl-sec",
            "120",
            "--action",
            "grant",
        ]
    )
    assert ns.subcommand == "browser-loopback"
    assert ns.native_contract is True
    assert ns.ro_only is True
    assert ns.event == "PostToolUse"
    assert ns.project_root == "C:/ws"
    assert ns.ports == "3000,5173"
    assert ns.ttl_sec == "120"
    assert ns.action == "grant"


def test_cli_fastpath_root_and_cabina_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NK_PROJECT_ROOT", raising=False)
    hub_dir = tmp_path / "parent" / "NK_Hub"
    (hub_dir / "scripts").mkdir(parents=True)
    cab_dir = tmp_path / "cabina"
    cab_dir.mkdir()
    (cab_dir / ".cabina_control_plane").write_text("ok", encoding="utf-8")

    assert cfh._clean_raw_root("  abc  ") == "abc"
    assert cfh._clean_raw_root("bad\x00root") is None
    assert cfh._resolve_existing_dir("bad\x00path") is None
    assert cfh._match_candidate_hub_root(tmp_path / "parent") == hub_dir.resolve()
    assert (
        cfh._resolve_payload_root({"workspacePaths": [str(tmp_path / "parent")]})
        == hub_dir.resolve()
    )
    assert cfh._resolve_payload_root({"cwd": str(cab_dir)}) == Path(os.path.abspath(str(cab_dir)))
    assert cfh._resolve_cli_or_cabina_root(str(hub_dir), {"cwd": str(cab_dir)}) == Path(
        os.path.abspath(str(cab_dir))
    )
    assert cfh._format_write_gate_output({"decision": "deny", "reason": "no"}, True) == {
        "decision": "deny",
        "reason": "no",
    }
    assert cfh._format_write_gate_output({}, True) == {"decision": "allow"}
    assert cfh._format_write_gate_output({"x": 1}, False) == {"x": 1}


def test_cli_fastpath_staging_target_extraction(tmp_path: Path) -> None:
    lane_file = tmp_path / "hub" / ".staging" / "lanes" / "lane_ok" / "tests" / "t.py"
    lane_file.parent.mkdir(parents=True)

    assert cfh._is_staging_target_key(42) is False
    assert cfh._is_staging_target_key("Target_File") is True
    assert cfh._extract_single_staging_target({"edits": [], "Path": str(lane_file)}) is None
    assert (
        cfh._extract_single_staging_target({"CommandLine": "echo", "Path": str(lane_file)}) is None
    )
    assert cfh._extract_single_staging_target({"Path": " " + str(lane_file)}) is None
    assert cfh._extract_single_staging_target({"Path": str(lane_file)}) == str(lane_file)


def test_cli_fastpath_staging_lane_and_worker_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hooks"))
    (tmp_path / "hooks").mkdir()
    lane_file = tmp_path / "hub" / ".staging" / "lanes" / "lane_ok" / "tests" / "t.py"
    lane_file.parent.mkdir(parents=True)

    assert cfh._is_unsafe_staging_raw_path("~/.ssh/id_rsa") is True
    assert cfh._is_unsafe_staging_raw_path("C:/a/.staging/lanes/l1/foo:ads") is True
    assert cfh._is_unsafe_staging_raw_path("C:/a/.staging/lanes/l1/../x.py") is True
    assert cfh._is_unsafe_staging_raw_path("C:/a/.staging/lanes/l1/.env") is True
    assert cfh._is_unsafe_staging_raw_path(str(lane_file)) is False
    assert cfh._resolve_verified_staging_lane(str(lane_file), tmp_path / "hub") == "lane_ok"
    assert (
        cfh._resolve_verified_staging_lane(
            str(tmp_path / "hub" / ".staging" / "lanes" / "lane_ok"), tmp_path / "hub"
        )
        is None
    )
    assert cfh._has_active_worker_fence() is False
    (tmp_path / "hooks" / "wf_123.json").write_text("{}", encoding="utf-8")
    assert cfh._has_active_worker_fence() is True
    assert cfh._should_bail_fast_staging(tmp_path / "hub", "cid1", {}) is True


def test_cli_fastpath_ro_confidentiality_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    safe_ws = _non_d4_ws_root(tmp_path, monkeypatch)
    for k in cfh._EX06_ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "la"))

    root_str, out_str, in_str = (
        ("C:/ws", "c:/other/a.py", "c:/ws/a.py")
        if os.name == "nt"
        else ("/ws", "/other/a.py", "/ws/a.py")
    )
    assert cfh._strip_verified_hub_repo_rel(f"{root_str}/scripts/a.py", root_str) == "scripts/a.py"
    assert (
        cfh._ro_outside_root(out_str, root_str),
        cfh._ro_outside_root(in_str, root_str),
        cfh._ro_path_has_reparse("a\x00b", root_str),
    ) == (True, False, True)
    assert cfh._ro_path_has_reparse("rel.py", None) is True
    assert cfh._ro_val_needs_deep(["ok.py", ".env"], (), (), str(safe_ws)) is True
    assert cfh._ro_query_needs_deep({"Query": "governance_lock"}, (), (), str(safe_ws)) is True
    assert cfh._ro_query_needs_deep({"Query": "plain_symbol"}, (), (), str(safe_ws)) is False
    assert cfh._ro_needs_deep_confidentiality_check({"Path": "README.md"}, str(safe_ws)) is False
    assert (
        cfh._ro_needs_deep_confidentiality_check({"Path": ".gemini/config/x"}, str(safe_ws)) is True
    )
    assert cfh._extract_raw_payload_root({"workspacePaths": [" ", "/p"]}) == "/p"
    assert cfh._extract_raw_payload_root("not_dict") is None


def test_internal_extend_path_prefers_staging_and_lazy_nhg_pkg(tmp_path: Path) -> None:
    import _internal
    import _internal.nk_hook_gate as nhg_pkg

    stg_scripts = tmp_path / ".staging" / "scripts"
    prod_scripts = tmp_path / "scripts"
    (stg_scripts / "_internal" / "nk_hook_gate").mkdir(parents=True)
    (prod_scripts / "_internal" / "nk_hook_gate").mkdir(parents=True)
    old_sp = list(sys.path)
    try:
        sys.path[:] = [str(stg_scripts), str(prod_scripts)]
        ext_root = _internal._extend_pkg_path([str(prod_scripts / "_internal")], "_internal")
        assert Path(ext_root[0]).resolve() == (stg_scripts / "_internal").resolve()
        ext_sub = nhg_pkg._extend_subpkg_path(
            [str(prod_scripts / "_internal" / "nk_hook_gate")], "_internal.nk_hook_gate"
        )
        assert Path(ext_sub[0]).resolve() == (stg_scripts / "_internal" / "nk_hook_gate").resolve()
    finally:
        sys.path[:] = old_sp
    assert "CommandContext" in dir(nhg_pkg)
    assert callable(nhg_pkg.get_lazy_export_map)
    with pytest.raises(AttributeError):
        getattr(nhg_pkg, "_definitely_missing_hook_symbol_xyz")
