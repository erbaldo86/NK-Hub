# -*- coding: utf-8 -*-
"""Domain suite: PostToolUse shape advisory, hook CLI dispatch, and isolated subprocess guards."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

import nk_hook_gate
from _internal.nk_hook_gate import cli_dispatch, post_tool_advisory


def _write_clean_py(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '# [ROLE]: Sample clean module.\n"""Clean module."""\n\n__all__ = ["add"]\n\n\n'
        "def add(left: int, right: int) -> int:\n    return left + right\n",
        encoding="utf-8",
    )


def _write_violating_py(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "def many(p1, p2, p3, p4, p5, p6, p7, p8, p9):\n"
        "    a = 1; b = 2\n"
        "    c = 3; d = 4\n"
        "    e = 5; f = 6\n"
        "    return p1 + a + b + c + d + e + f + p9\n",
        encoding="utf-8",
    )


@pytest.mark.fast
def test_is_post_tool_use_tokens_detection() -> None:
    cases = (
        ([], False),
        (["post-tool-use"], True),
        (["write-gate", "--event=PostToolUse"], True),
        (["write-gate", "--event", "PostToolUse"], True),
        (["write-gate", "--event", "PreToolUse"], False),
        (["write-gate", "--event"], False),
    )
    for tokens, expected in cases:
        assert nk_hook_gate._is_post_tool_use_tokens(tokens) is expected, tokens


@pytest.mark.fast
def test_main_exception_handling_pre_fail_closed_and_post_fail_open(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _boom(_tokens: list[str]) -> int:
        raise RuntimeError("boom")

    monkeypatch.setattr(nk_hook_gate, "_try_inline_entrypoint", lambda _tokens: None)
    monkeypatch.setattr(nk_hook_gate, "_run_post_inline_cli", _boom)

    rc_pre = nk_hook_gate.main(["write-gate", "--event", "PreToolUse", "--native-contract"])
    assert (rc_pre, json.loads(capsys.readouterr().out)) == (
        0,
        {"decision": "deny", "reason": "Hook internal error (fail-closed): RuntimeError"},
    )

    rc_post = nk_hook_gate.main(["post-tool-use", "--event", "PostToolUse", "--native-contract"])
    assert (rc_post, json.loads(capsys.readouterr().out)) == (0, {})

    rc_post_eq = nk_hook_gate.main(["write-gate", "--event=PostToolUse"])
    assert (rc_post_eq, json.loads(capsys.readouterr().out)) == (0, {})

    def _raise_exit(_tokens: list[str]) -> int:
        raise SystemExit(2)

    monkeypatch.setattr(nk_hook_gate, "_try_inline_entrypoint", _raise_exit)
    with pytest.raises(SystemExit) as exc_info:
        nk_hook_gate.main(["write-gate", "--event", "PreToolUse"])
    assert exc_info.value.code == 2

    monkeypatch.setattr(nk_hook_gate, "_try_inline_entrypoint", lambda _tokens: 0)
    assert nk_hook_gate.main(["write-gate"]) == 0
    monkeypatch.setattr(nk_hook_gate, "_try_inline_entrypoint", lambda _tokens: None)
    monkeypatch.setattr(nk_hook_gate, "_run_post_inline_cli", lambda _tokens: 0)
    assert nk_hook_gate.main(["post-tool-use"]) == 0


@pytest.mark.fast
def test_post_tool_advisory_guards_errors_non_write_and_invalid_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_py = tmp_path / "bad.py"
    _write_violating_py(bad_py)
    note_md = tmp_path / "notes.md"
    note_md.write_text("# heading\n", encoding="utf-8")
    huge_py = tmp_path / "huge.py"
    huge_py.write_text("x = 1; y = 2\n" + ("# pad\n" * 50000), encoding="utf-8")
    sym_py = tmp_path / "sym.py"
    _write_violating_py(sym_py)

    assert post_tool_advisory.handle_post_tool_use_cli({}, True, tmp_path) == 0
    assert json.loads(capsys.readouterr().out) == {}

    assert post_tool_advisory.evaluate_post_tool_advisory("invalid", tmp_path) == {}  # type: ignore[arg-type]
    err_payload = {"tool_name": "write_file", "tool_input": {"path": str(bad_py)}, "error": "boom"}
    assert post_tool_advisory.evaluate_post_tool_advisory(err_payload, tmp_path) == {}
    assert (
        post_tool_advisory.evaluate_post_tool_advisory(
            {"tool_name": "read_file", "tool_input": {"path": str(bad_py)}}, tmp_path
        )
        == {}
    )
    assert (
        post_tool_advisory.evaluate_post_tool_advisory(
            {"tool_name": "write_file", "tool_input": "not-a-dict"}, tmp_path
        )
        == {}
    )

    for skip_target in (str(note_md), str(tmp_path / "missing.py"), "null\x00.py", str(huge_py)):
        payload = {"tool_name": "write_file", "tool_input": {"path": skip_target}}
        assert post_tool_advisory.evaluate_post_tool_advisory(payload, tmp_path) == {}

    monkeypatch.setattr(post_tool_advisory, "is_reparse_entry", lambda node: node.name == "sym.py")
    assert (
        post_tool_advisory.evaluate_post_tool_advisory(
            {"tool_name": "write_file", "tool_input": {"path": str(sym_py)}}, tmp_path
        )
        == {}
    )


@pytest.mark.fast
def test_post_tool_advisory_clean_violating_multi_edit_and_external(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    clean_py = repo / "src" / "clean.py"
    bad_py = repo / "src" / "bad.py"
    _write_clean_py(clean_py)
    _write_violating_py(bad_py)

    clean_payload = {"tool_name": "write_file", "tool_input": {"path": "src/clean.py"}}
    assert post_tool_advisory.evaluate_post_tool_advisory(clean_payload, repo) == {}

    multi_payload = {
        "tool_call": {
            "name": "multi_edit",
            "arguments": {
                "files": [str(clean_py), str(clean_py)],
                "edits": [{"TargetFile": str(bad_py)}],
            },
        }
    }
    advisory = post_tool_advisory.evaluate_post_tool_advisory(multi_payload, repo)
    assert set(advisory.keys()) == {"overwriteResult"}
    assert "injectSteps" not in advisory
    msg = advisory["overwriteResult"]
    assert "Write succeeded (src/bad.py). [SHAPE-ADVISORY]" in msg
    assert "(run code_shape.py --single-file src/bad.py for details)" in msg
    items_block = msg.split("[SHAPE-ADVISORY] ", 1)[1].split(" (run code_shape.py", 1)[0]
    assert len(items_block.split("; ")) == 3

    outside_dir = tmp_path / "other_root"
    outside_dir.mkdir(parents=True, exist_ok=True)
    (outside_dir / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "other"}\n', encoding="utf-8"
    )
    ext_advisory = post_tool_advisory.evaluate_post_tool_advisory(
        {"toolName": "edit_file", "toolInput": {"filePath": str(bad_py)}}, outside_dir
    )
    assert "Write succeeded (bad.py). [SHAPE-ADVISORY]" in ext_advisory["overwriteResult"]


@pytest.mark.fast
def test_post_tool_advisory_app_repo_and_hub_profiles(tmp_path: Path) -> None:
    router_header = (
        "def dispatch(mode: int) -> int:\n"
        "    if mode == 1:\n        return 1\n"
        "    if mode == 2:\n        return 2\n"
        "    if mode == 3:\n        return 3\n"
        "    return 0\n\n"
    )
    long_lines = router_header + "\n".join(f"VALUE_{idx} = {idx}" for idx in range(790)) + "\n"

    app_repo = tmp_path / "app_repo"
    (app_repo / "nk_project.json").parent.mkdir(parents=True, exist_ok=True)
    (app_repo / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "demo"}', encoding="utf-8"
    )
    app_router = app_repo / "src" / "router.py"
    app_router.parent.mkdir(parents=True, exist_ok=True)
    app_router.write_text(long_lines, encoding="utf-8")

    # v4.0: app-repo-fullstack demotes file line caps to soft advisory (no blocking violation).
    app_res = post_tool_advisory.evaluate_post_tool_advisory(
        {"tool_name": "write_file", "tool_input": {"path": str(app_router)}}, tmp_path
    )
    assert app_res == {}

    hub_like = tmp_path / "hub_like"
    for rel_d in (".agents/skills", "scripts", "nk_genome"):
        (hub_like / rel_d).mkdir(parents=True, exist_ok=True)
    (hub_like / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "hub"}', encoding="utf-8"
    )
    hub_router = hub_like / "src" / "router.py"
    hub_router.parent.mkdir(parents=True, exist_ok=True)
    hub_router.write_text(long_lines, encoding="utf-8")

    hub_res = post_tool_advisory.evaluate_post_tool_advisory(
        {"tool_name": "write_file", "tool_input": {"path": str(hub_router)}}, tmp_path
    )
    assert "CS-MAX-LINES" in hub_res["overwriteResult"]


@pytest.mark.fast
def test_post_tool_advisory_baseline_ratchet_staging_and_fail_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "hub_repo"
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / "nk_genome").mkdir(parents=True, exist_ok=True)
    staged_py = repo / ".staging" / "lanes" / "lane_demo" / "scripts" / "legacy.py"
    staged_py.parent.mkdir(parents=True, exist_ok=True)
    staged_py.write_text("x = 1; y = 2\n", encoding="utf-8")

    baseline_file = repo / "nk_tracking" / "arch_baseline.json"
    baseline_file.parent.mkdir(parents=True, exist_ok=True)
    baseline_payload = {
        "schema_version": "nk-code-shape-v3.1",
        "profile": "control-plane",
        "files": {
            "scripts/legacy.py": {
                "lines": 1,
                "bytes": 20,
                "sloc_fmt": 1,
                "max_cogc": 0,
                "max_cc": 0,
                "max_nesting": 0,
                "max_params": 0,
                "golfing_count": 1,
                "violations": [
                    {
                        "rule_id": "QD-INDENT-GOLFING",
                        "symbol_name": None,
                        "line_number": 1,
                        "message": "Multiple statements packed with ';'.",
                    }
                ],
            }
        },
    }
    baseline_file.write_text(json.dumps(baseline_payload), encoding="utf-8")

    payload = {"tool_name": "write_file", "tool_input": {"path": str(staged_py)}}
    assert post_tool_advisory.evaluate_post_tool_advisory(payload, repo) == {}

    staged_py.write_text("x = 1; y = 2\nz = 3; w = 4\n", encoding="utf-8")
    reg_res = post_tool_advisory.evaluate_post_tool_advisory(payload, repo)
    assert set(reg_res.keys()) == {"overwriteResult"}
    assert "Write succeeded (scripts/legacy.py). [SHAPE-ADVISORY]" in reg_res["overwriteResult"]

    baseline_file.write_text("{corrupt", encoding="utf-8")
    corrupt_res = post_tool_advisory.evaluate_post_tool_advisory(payload, repo)
    assert "QD-INDENT-GOLFING" in corrupt_res["overwriteResult"]

    baseline_file.write_text("[]", encoding="utf-8")
    list_res = post_tool_advisory.evaluate_post_tool_advisory(payload, repo)
    assert "QD-INDENT-GOLFING" in list_res["overwriteResult"]

    def _explode(_payload: dict, _root: Path) -> dict:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(post_tool_advisory, "_evaluate_payload_shape", _explode)
    assert post_tool_advisory.evaluate_post_tool_advisory(payload, repo) == {}


@pytest.mark.fast
def test_cli_dispatch_post_tool_use_routes_to_advisory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clean_py = tmp_path / "clean.py"
    bad_py = tmp_path / "bad.py"
    (tmp_path / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "demo"}\n', encoding="utf-8"
    )
    _write_clean_py(clean_py)
    _write_violating_py(bad_py)
    args = SimpleNamespace(
        subcommand="post-tool-use",
        event="PostToolUse",
        native_contract=True,
        strict_external=False,
        ro_only=False,
        shadow=False,
        enforce_stop=False,
        init=False,
        check=False,
        target="",
        command="",
        content="",
        conversation_id="cid_post_advisory",
        project_root=str(tmp_path),
        transcript=None,
    )

    rc_clean = cli_dispatch.dispatch_hook_cli(
        args,
        stdin_text=json.dumps({"tool_name": "write_file", "tool_input": {"path": str(clean_py)}}),
        env={},
    )
    assert rc_clean == 0
    assert json.loads(capsys.readouterr().out) == {}

    rc_bad = cli_dispatch.dispatch_hook_cli(
        args,
        stdin_text=json.dumps({"tool_name": "write_file", "tool_input": {"path": str(bad_py)}}),
        env={},
    )
    assert rc_bad == 0
    out_bad = json.loads(capsys.readouterr().out)
    assert set(out_bad.keys()) == {"overwriteResult"}
    assert "[SHAPE-ADVISORY]" in out_bad["overwriteResult"]

    rc_err = cli_dispatch.dispatch_hook_cli(args, stdin_text="{not-json", env={})
    assert rc_err == 0
    assert json.loads(capsys.readouterr().out) == {}


@pytest.mark.integration
def test_hook_gate_subprocess_isolated_contracts(tmp_path: Path) -> None:
    hook_script = HUB_ROOT / "scripts" / "nk_hook_gate.py"
    clean_py = tmp_path / "ok.py"
    bad_py = tmp_path / "bad.py"
    (tmp_path / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "demo"}\n', encoding="utf-8"
    )
    _write_clean_py(clean_py)
    _write_violating_py(bad_py)

    def _run_hook(cli_args: list[str], stdin_raw: str) -> tuple[int, dict, float]:
        t0 = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-u", str(hook_script), *cli_args],
            input=stdin_raw,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )
        return proc.returncode, json.loads(proc.stdout.strip()), time.perf_counter() - t0

    rc_pre, pre_out, _ = _run_hook(
        ["write-gate", "--event", "PreToolUse", "--native-contract"], "{broken"
    )
    assert (rc_pre, pre_out["decision"]) == (0, "deny")

    post_cli = [
        "post-tool-use",
        "--event",
        "PostToolUse",
        "--native-contract",
        "--project-root",
        str(tmp_path),
    ]
    rc_ok, out_ok, lat_ok = _run_hook(
        post_cli, json.dumps({"tool_name": "write_file", "tool_input": {"path": str(clean_py)}})
    )
    assert (rc_ok, out_ok) == (0, {})
    assert lat_ok < 5.0

    rc_bad, out_bad, lat_bad = _run_hook(
        post_cli, json.dumps({"tool_name": "write_file", "tool_input": {"path": str(bad_py)}})
    )
    assert (rc_bad, set(out_bad.keys())) == (0, {"overwriteResult"})
    assert "[SHAPE-ADVISORY]" in out_bad["overwriteResult"]
    assert lat_bad < 5.0

    rc_err, out_err, _ = _run_hook(
        post_cli,
        json.dumps(
            {"tool_name": "write_file", "tool_input": {"path": str(bad_py)}, "error": "failed"}
        ),
    )
    rc_mal, out_mal, _ = _run_hook(post_cli, "{malformed")
    assert (rc_err, out_err, rc_mal, out_mal) == (0, {}, 0, {})


@pytest.mark.integration
def test_hook_gate_subprocess_isolated_zero_pydantic(tmp_path: Path) -> None:
    bad_py = tmp_path / "bad.py"
    (tmp_path / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "demo"}\n', encoding="utf-8"
    )
    _write_violating_py(bad_py)
    probe_code = (
        "import io, json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import nk_hook_gate\n"
        "payload = {'tool_name': 'write_file', 'tool_input': {'path': sys.argv[2]}}\n"
        "sys.stdin = io.StringIO(json.dumps(payload))\n"
        "argv = [\n"
        "    'post-tool-use', '--event', 'PostToolUse',\n"
        "    '--native-contract', '--project-root', sys.argv[3],\n"
        "]\n"
        "rc = nk_hook_gate.main(argv)\n"
        "assert rc == 0 and 'pydantic' not in sys.modules\n"
    )
    probe = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-u",
            "-c",
            probe_code,
            str(HUB_ROOT / "scripts"),
            str(bad_py),
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
    )
    assert probe.returncode == 0, probe.stderr
    assert "[SHAPE-ADVISORY]" in probe.stdout


@pytest.mark.fast
def test_cli_dispatch_probe_and_fasttrack_return_int_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    base_kw = {
        "native_contract": True,
        "strict_external": False,
        "ro_only": False,
        "shadow": False,
        "enforce_stop": False,
        "init": False,
        "check": False,
        "target": "",
        "command": "",
        "content": "",
        "conversation_id": "cid_m2_dispatch",
        "project_root": str(tmp_path),
        "transcript": None,
    }
    probe_args = SimpleNamespace(subcommand="probe", event="PreToolUse", **base_kw)
    rc_probe = cli_dispatch.dispatch_hook_cli(probe_args, stdin_text="{}", env={})
    assert rc_probe == 0 and isinstance(rc_probe, int)
    assert json.loads(capsys.readouterr().out) == {}

    fasttrack_args = SimpleNamespace(subcommand="fasttrack", event="PreInvocation", **base_kw)
    rc_fasttrack = cli_dispatch.dispatch_hook_cli(fasttrack_args, stdin_text="{}", env={})
    assert rc_fasttrack == 0 and isinstance(rc_fasttrack, int)
    assert json.loads(capsys.readouterr().out) == {}


@pytest.mark.fast
def test_post_tool_advisory_resolve_repo_root_staging_index_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    fallback_root = tmp_path / "fallback_root"

    staged_root_dir = tmp_path / ".staging" / "nested_app"
    staged_root_dir.mkdir(parents=True, exist_ok=True)
    (staged_root_dir / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "nested"}\n', encoding="utf-8"
    )
    resolved_zero = post_tool_advisory._resolve_repo_root(
        Path(".staging/nested_app/mod.py"), fallback_root
    )
    assert resolved_zero == Path(".staging/nested_app")

    repo_one = tmp_path / "repo_one"
    decoy_dir = repo_one / ".staging" / "decoy"
    decoy_dir.mkdir(parents=True, exist_ok=True)
    (repo_one / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "repo_one"}\n', encoding="utf-8"
    )
    (decoy_dir / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "decoy"}\n', encoding="utf-8"
    )
    resolved_one = post_tool_advisory._resolve_repo_root(
        Path("repo_one/.staging/decoy/mod.py"), fallback_root
    )
    assert resolved_one == Path("repo_one")


@pytest.mark.fast
def test_post_tool_advisory_custom_baseline_dual_v1_and_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "dual_app"
    target = repo / "src" / "legacy.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x = 1; y = 2\n", encoding="utf-8")
    legacy_v1 = {
        "policy": "NK-DeepModule-v1",
        "files": {"src/legacy.py": {"violations": [{"rule_id": "QD-INDENT-GOLFING"}]}},
    }
    v1_file = repo / "nk_tracking" / "arch_baseline.json"
    v1_file.parent.mkdir(parents=True, exist_ok=True)
    v1_file.write_text(json.dumps(legacy_v1), encoding="utf-8")

    # Legacy v1 arch_baseline.json alone is ignored (returns None -> raw violations).
    proj_fp = repo / "nk_project.json"
    proj_fp.write_text(
        json.dumps({"schema_version": 1, "code_shape": {"schema_version": "nk-code-shape-v3.1"}}),
        encoding="utf-8",
    )
    assert post_tool_advisory._load_baseline_dict(repo) is None
    payload = {"tool_name": "write_file", "tool_input": {"path": str(target)}}
    adv_v1 = post_tool_advisory.evaluate_post_tool_advisory(payload, repo)
    assert "QD-INDENT-GOLFING" in adv_v1["overwriteResult"]

    # Custom v3.1 code_shape_baseline.json grandfathers legacy file while ignoring v1 baseline.
    v31_bl = {
        "schema_version": "nk-code-shape-v3.1",
        "profile": "app-repo",
        "files": {
            "src/legacy.py": {
                "lines": 1,
                "bytes": 13,
                "golfing_count": 1,
                "violations": [
                    {
                        "rule_id": "QD-INDENT-GOLFING",
                        "symbol_name": None,
                        "line_number": 1,
                        "message": "Multiple statements packed with ';'.",
                    }
                ],
            }
        },
    }
    custom_fp = repo / "code_shape_baseline.json"
    custom_fp.write_text(json.dumps(v31_bl), encoding="utf-8")
    proj_fp.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "code_shape": {
                    "schema_version": "nk-code-shape-v3.1",
                    "baseline": "code_shape_baseline.json",
                },
            }
        ),
        encoding="utf-8",
    )
    assert post_tool_advisory.evaluate_post_tool_advisory(payload, repo) == {}

    target.write_text("x = 1; y = 2\nz = 3; w = 4\n", encoding="utf-8")
    reg = post_tool_advisory.evaluate_post_tool_advisory(payload, repo)
    assert "[SHAPE-ADVISORY]" in reg["overwriteResult"]

    # Traversal and invalid paths return None and never read outside files.
    escape_fp = tmp_path / "escape.json"
    escape_fp.write_text(json.dumps(v31_bl), encoding="utf-8")
    for bad in (
        "../escape.json",
        "./code_shape_baseline.json",
        "C:/x.json",
        "/a.json",
        "a\x00.j",
        "nk_tracking/arch_baseline.json.",
    ):
        proj_fp.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "code_shape": {"schema_version": "nk-code-shape-v3.1", "baseline": bad},
                }
            ),
            encoding="utf-8",
        )
        assert post_tool_advisory._load_baseline_dict(repo) is None

    # Corrupt or reparse nk_project.json fails closed to None (no fallback to arch_baseline.json).
    (repo / "nk_tracking" / "arch_baseline.json").write_text(json.dumps(v31_bl), encoding="utf-8")
    proj_fp.write_text("{corrupt-json", encoding="utf-8")
    assert post_tool_advisory._load_baseline_dict(repo) is None
    proj_fp.write_text("[]", encoding="utf-8")
    assert post_tool_advisory._load_baseline_dict(repo) is None

    # Reparse point on nk_project.json or custom baseline returns None.
    proj_fp.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "code_shape": {
                    "schema_version": "nk-code-shape-v3.1",
                    "baseline": "code_shape_baseline.json",
                },
            }
        ),
        encoding="utf-8",
    )
    with monkeypatch.context() as mp:
        mp.setattr(
            post_tool_advisory,
            "is_reparse_entry",
            lambda node: Path(node).name == "nk_project.json",
        )
        assert post_tool_advisory._load_baseline_dict(repo) is None
    monkeypatch.setattr(
        post_tool_advisory,
        "is_reparse_entry",
        lambda node: Path(node).name == "code_shape_baseline.json",
    )
    assert post_tool_advisory._load_baseline_dict(repo) is None


@pytest.mark.fast
def test_post_tool_advisory_reparse_walk_bounded_to_repo_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mount_parent = tmp_path / "ext_mount"
    repo = mount_parent / "bounded_repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    bad_py = repo / "src" / "bad.py"
    _write_violating_py(bad_py)
    payload = {"tool_name": "write_file", "tool_input": {"path": str(bad_py)}}

    checked_outside: list[Path] = []

    def _fake_reparse_outside(node: Path) -> bool:
        checked_outside.append(Path(node))
        return Path(node) == mount_parent

    monkeypatch.setattr(post_tool_advisory, "is_reparse_entry", _fake_reparse_outside)
    adv = post_tool_advisory.evaluate_post_tool_advisory(payload, repo)
    assert "[SHAPE-ADVISORY]" in adv["overwriteResult"]
    assert mount_parent not in checked_outside
    assert tmp_path not in checked_outside
    assert repo in checked_outside
    assert bad_py in checked_outside

    monkeypatch.setattr(post_tool_advisory, "is_reparse_entry", lambda node: Path(node) == repo)
    assert post_tool_advisory.evaluate_post_tool_advisory(payload, repo) == {}

    monkeypatch.setattr(
        post_tool_advisory, "is_reparse_entry", lambda node: Path(node) == bad_py.parent
    )
    assert post_tool_advisory.evaluate_post_tool_advisory(payload, repo) == {}

    checked_baseline: list[Path] = []

    def _fake_reparse_bl(node: Path) -> bool:
        checked_baseline.append(Path(node))
        return Path(node) == mount_parent

    monkeypatch.setattr(post_tool_advisory, "is_reparse_entry", _fake_reparse_bl)
    assert post_tool_advisory._resolve_baseline_path(repo) == (
        repo / "nk_tracking" / "arch_baseline.json"
    )
    assert mount_parent not in checked_baseline
    assert repo in checked_baseline


@pytest.mark.fast
def test_post_tool_advisory_reparse_nested_marker_and_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mount_parent = tmp_path / "ext_mount"
    repo = mount_parent / "bounded_repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    bad_py = repo / "src" / "bad.py"
    _write_violating_py(bad_py)

    # Nested marker under a reparse directory inside project_root must still be rejected.
    evil_link = repo / "evil_link"
    nested_app = evil_link / "sub"
    nested_app.mkdir(parents=True, exist_ok=True)
    (nested_app / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "nested"}\n', encoding="utf-8"
    )
    nested_bad = nested_app / "bad.py"
    _write_violating_py(nested_bad)
    monkeypatch.setattr(
        post_tool_advisory, "is_reparse_entry", lambda node: Path(node) == evil_link
    )
    assert (
        post_tool_advisory.evaluate_post_tool_advisory(
            {"tool_name": "write_file", "tool_input": {"path": str(nested_bad)}}, repo
        )
        == {}
    )

    # stop_at=None and non-ancestor stop_at fall back to full chain; case-mismatch stops cleanly.
    checked_full: list[Path] = []
    monkeypatch.setattr(
        post_tool_advisory,
        "is_reparse_entry",
        lambda node: checked_full.append(Path(node)) or Path(node) == mount_parent,
    )
    assert post_tool_advisory._has_reparse_in_chain(bad_py) is True
    assert mount_parent in checked_full
    checked_non_anc: list[Path] = []
    monkeypatch.setattr(
        post_tool_advisory,
        "is_reparse_entry",
        lambda node: checked_non_anc.append(Path(node)) or Path(node) == mount_parent,
    )
    assert post_tool_advisory._has_reparse_in_chain(bad_py, stop_at=tmp_path / "other") is True
    assert mount_parent in checked_non_anc
    if os.name == "nt":
        checked_case: list[Path] = []
        monkeypatch.setattr(
            post_tool_advisory,
            "is_reparse_entry",
            lambda node: checked_case.append(Path(node)) or Path(node) == mount_parent,
        )
        assert (
            post_tool_advisory._has_reparse_in_chain(bad_py, stop_at=Path(str(repo).upper()))
            is False
        )
        assert mount_parent not in checked_case
