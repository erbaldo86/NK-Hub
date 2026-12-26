# [ROLE]: Zero-Mock branch tests for shell_ro_search_mask and write_gate_inputs.
"""Zero-Mock unit and branch tests for nk_hook_gate shell RO search mask and write gate inputs."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast


def _ensure_scripts_path() -> None:
    for anc in Path(__file__).resolve().parents:
        cand = anc / "scripts"
        if (cand / "_internal").is_dir():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return


_ensure_scripts_path()

from _internal.nk_common.lane_registry import register_lane
from _internal.nk_hook_gate import shell_ro_search_mask as srm
from _internal.nk_hook_gate import write_gate_inputs as wgi


@pytest.mark.parametrize(
    ("cmd", "expected_sub"),
    [
        ("rg -n foo scripts/a.py", "__SAFE_SEARCH_PAT__"),
        ("rg -e foo -e bar scripts/a.py", "__SAFE_SEARCH_PAT__"),
        ("rg --regexp=secret_pat scripts/a.py", "--regexp=__SAFE_SEARCH_PAT__"),
        ("rg -g *.py -- literal_pat scripts/a.py", "__SAFE_SEARCH_PAT__"),
        ("findstr /i /c:secret_pat scripts/a.py", '/c:"__SAFE_SEARCH_PAT__"'),
        ("findstr /c secret_pat /d dir1 scripts/a.py", "__SAFE_SEARCH_PAT__"),
        ("findstr /g:pats.txt pat scripts/a.py", "__SAFE_SEARCH_PAT__"),
        ("Select-String -Pattern:my_secret -Path scripts/a.py", "-Pattern:__SAFE_SEARCH_PAT__"),
        ("git --no-pager log -S secret_tok --oneline", "__SAFE_SEARCH_PAT__"),
        ("git diff --grep=secret_tok -Gpat -- a.py", "--grep=__SAFE_SEARCH_PAT__"),
        ("git grep -e tok1 scripts/", "__SAFE_SEARCH_PAT__"),
        ("git grep --regexp=tok2 scripts/", "-e__SAFE_SEARCH_PAT__"),
        ("git grep plain_tok scripts/", "__SAFE_SEARCH_PAT__"),
        ('powershell -NoProfile -Command "rg secret scripts/a.py"', "__SAFE_SEARCH_PAT__"),
        ("cmd /c rg secret scripts/a.py", "__SAFE_SEARCH_PAT__"),
        ("rg secret scripts/a.py | Select-Object -First 5", "__SAFE_SEARCH_PAT__"),
    ],
)
def test_strip_readonly_search_patterns_masks_safe_queries(cmd: str, expected_sub: str) -> None:
    masked = srm._strip_readonly_search_patterns(cmd)
    assert expected_sub in masked
    assert masked != cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "",
        "rg --pre=evil.exe secret scripts/a.py",
        "rg secret scripts/a.py > out.txt",
        "git -c core.pager=evil log -S tok",
        "git status",
        "git push origin main",
        "$rg secret scripts/a.py",
        "rg secret scripts/a.py | Set-Content out.txt",
        "echo hello | Sort-Object",
        "powershell -File script.ps1",
        'cmd /c "rg a x; rm y"',
    ],
)
def test_strip_readonly_search_patterns_leaves_unsafe_or_non_search_unchanged(cmd: str) -> None:
    assert srm._strip_readonly_search_patterns(cmd) == cmd


def test_shell_ro_search_mask_pure_segment_and_write_sink_helpers() -> None:
    assert srm._is_pure_ro_search_segment("rg pattern scripts/") is True
    assert srm._is_pure_ro_search_segment("& rg pattern scripts/") is False
    assert srm._is_pure_ro_search_segment("rg --pre evil pattern scripts/") is False
    assert srm._is_pure_ro_search_segment("rg pattern scripts/ > out.txt") is False
    assert srm._is_pure_ro_search_segment("$cmd arg") is False
    assert srm._is_pure_ro_search_segment("") is False

    assert srm._stage_has_write_sink("Set-Content out.txt", "set-content") is True
    assert srm._stage_has_write_sink("cat a.txt > b.txt", "cat") is True
    assert srm._stage_has_write_sink("Invoke-Expression $x", "invoke-expression") is True
    assert srm._stage_has_write_sink("Select-Object -First 10", "select-object") is False


def test_write_gate_promote_trigger_and_broker_deny(tmp_path: Path) -> None:
    assert wgi._first_nonempty_str({"a": "", "b": "val"}, ("a", "b")) == "val"
    assert wgi._first_nonempty_str({}, ("a",)) == ""
    assert wgi._first_present_arg({"a": None}, ("a",), "fb") == ""
    assert wgi._first_present_arg({}, ("a",), "fb") == "fb"
    assert wgi._is_pure_consolidate_merge_only_cmd("any") is False

    has_cli, has_inline = wgi._has_promote_trigger(
        "python scripts/win32_2pc_engine.py --promote-staging", ""
    )
    assert (has_cli, has_inline) == (True, False)
    _, has_inline2 = wgi._has_promote_trigger("promote_staging_to_production()", "")
    assert has_inline2 is True

    den = wgi._check_tensor_session_promote_gate(
        "python scripts/win32_2pc_engine.py --broker-promote-stdin",
        "python scripts/win32_2pc_engine.py --broker-promote-stdin",
        tmp_path,
    )
    assert den["reason_code"] == "BROKER_PROMOTE_STDIN_FORBIDDEN"
    assert wgi._check_tensor_session_promote_gate("echo hi", "echo hi", tmp_path) == {}


def test_write_gate_patch_notes_prepend_simulation(tmp_path: Path) -> None:
    pn = tmp_path / "PATCH_NOTES.md"
    assert wgi._check_patch_notes_prepend(pn, {}, [], "new") == {}
    assert wgi._is_canonical_patch_notes(pn, (tmp_path,)) is True

    old_body = "## [2026-01-01] First Release\n- Old bullet\n\n## [2025-12-01] Init\n- Base\n"
    pn.write_text(old_body, encoding="utf-8")

    # Prepending preserves history -> allow
    prepended = "## [2026-02-01] New\n- Added\n\n" + old_body
    assert wgi._check_patch_notes_prepend(pn, {}, [], prepended) == {}

    # Overwriting drops old headers -> deny
    den = wgi._check_patch_notes_prepend(pn, {}, [], "## [2026-02-01] Only New\n")
    assert den["decision"] == "deny"

    # Chunk-based replacement preserving history
    chunks = [
        {
            "TargetContent": "## [2026-01-01] First Release",
            "ReplacementContent": "## [2026-02-01] New\n## [2026-01-01] First Release",
        }
    ]
    assert wgi._check_patch_notes_prepend(pn, {}, chunks, "") == {}
    # Single-edit Replacement preserving vs dropping
    assert (
        wgi._check_patch_notes_prepend(
            pn,
            {
                "TargetContent": "## [2026-01-01] First Release",
                "ReplacementContent": "## [2026-02-01] New\n## [2026-01-01] First Release",
            },
            [],
            "",
        )
        == {}
    )
    den_chunk = wgi._check_patch_notes_prepend(
        pn, {}, [{"TargetContent": "", "ReplacementContent": "wiped"}], ""
    )
    assert den_chunk["decision"] == "deny"


def test_write_gate_extract_targets_and_nesting() -> None:
    assert wgi._resolve_write_cmd({"Input": "dir"}, "", "manage_task") == "dir"
    assert wgi._resolve_write_cmd({}, "", "read_file") == ""

    targets, conflict = wgi._extract_all_write_targets(
        {
            "TargetFile": "a.py",
            "edits": [{"path": "b.py"}, {"nested": [{"file_path": "c.py"}]}],
        },
        "",
    )
    assert (targets, conflict) == (["a.py", "b.py", "c.py"], False)
    assert wgi._extract_all_write_targets({"TargetFile": "a.py", "Path": "b.py"}, "")[1] is True
    assert wgi._extract_all_write_targets({"edits": {"path": "x.py"}}, "")[1] is True
    assert wgi._extract_all_write_targets({"Path": 123}, "")[1] is True

    deep_obj: dict[str, object] = {}
    cur = deep_obj
    for _ in range(10):
        nxt: dict[str, object] = {}
        cur["sub"] = nxt
        cur = nxt
    assert wgi._walk_nested_write_value(deep_obj, 0)[1] is True


def test_write_gate_extract_inputs_and_d4_secrets(tmp_path: Path) -> None:
    tgt, cmd, chunks, content = wgi._extract_write_inputs(
        {"TargetFile": "x.py", "ReplacementChunks": [{"ReplacementContent": "abc"}]},
        "",
        "",
        "",
    )
    assert (tgt, cmd, len(chunks), content) == ("x.py", "", 1, "abc")
    assert wgi._is_d4_secret_write_target(tmp_path / ".env") is True
    assert wgi._is_d4_secret_write_target(tmp_path / ".env.local") is True
    assert wgi._is_d4_secret_write_target(tmp_path / ".env.example") is False
    assert wgi._is_d4_secret_write_target(tmp_path / ".ssh" / "config") is True
    assert wgi._is_d4_secret_write_target(tmp_path / "cert.pem") is True
    assert wgi._is_d4_secret_write_target(tmp_path / "normal.py") is False


def test_write_gate_lane_access_and_protected_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par"))
    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    repo = tmp_path / "repo"
    repo.mkdir()
    register_lane(repo, "lane_w", owner_cid="cid_w")

    lane_f = repo / ".staging" / "lanes" / "lane_w" / "a.py"
    assert wgi._check_direct_lane_write_access(lane_f, "cid_w") is None
    den_lane = wgi._check_direct_lane_write_access(lane_f, "cid_other")
    assert den_lane is not None and den_lane["reason_code"] == "LANE_ACCESS_DENIED"
    assert wgi._check_direct_lane_write_access(repo / "scripts" / "a.py", "cid_other") is None

    assert wgi._iter_shell_cwd_paths({"Cwd": str(repo)}, repo) == [repo.resolve()]
    assert (
        wgi._check_protected_cwd_shell_gate({"Cwd": "bad\x00cwd"}, "echo hi", repo)["reason_code"]
        == "INVALID_CWD"
    )
    assert (
        wgi._check_protected_cwd_shell_gate({"Cwd": str(hooks_dir)}, "echo hi", repo)["reason_code"]
        == "EX06_CWD_DENIED"
    )
    assert (
        wgi._check_protected_cwd_shell_gate({"Cwd": str(repo / "tests" / "holdout")}, "dir", repo)[
            "reason_code"
        ]
        == "EX06_CWD_DENIED"
    )
    online_dir = tmp_path / "NK Proget" / "Online" / "app"
    assert (
        wgi._check_protected_cwd_shell_gate({"Cwd": str(online_dir)}, "rm -rf x", repo)[
            "reason_code"
        ]
        == "NK_PROGET_ONLINE_READONLY"
    )
    assert wgi._check_protected_cwd_shell_gate({"Cwd": str(repo)}, "echo ok", repo) == {}
