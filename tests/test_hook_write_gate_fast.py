# -*- coding: utf-8 -*-
"""Domain suite: Slim write-only PreToolUse hook guard (Online RO, .env, Cabina leaf, worker-fence-deny, NTFS pytest)."""
from __future__ import annotations

import json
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
from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

_RAW_CASES = json.loads((Path(__file__).resolve().parent / "vectors" / "hook_write_gate_cases.json").read_text(encoding="utf-8"))


def _interp_case(obj):
    if isinstance(obj, str):
        return obj.replace("{HUB_ROOT}", HUB_ROOT.as_posix())
    if isinstance(obj, dict):
        return {k: _interp_case(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_interp_case(v) for v in obj]
    return obj


_CASES = _interp_case(_RAW_CASES)


@pytest.mark.fast
@pytest.mark.parametrize("case", _CASES)
def test_write_gate_vectors(case: dict) -> None:
    payload = {"tool_name": case["tool_name"], "tool_input": case["tool_input"]}
    dec = evaluate_pre_tool_use(payload, project_root=HUB_ROOT)
    got = str(dec.get("decision", "allow")).lower()
    assert got == case["expect"], f"case={case} got={dec}"


@pytest.mark.fast
def test_write_gate_blocks_leaf_cabina_write() -> None:
    payload = {
        "tool_name": "write_file",
        "tool_input": {"path": "C:/Antigravity/NK_Cabina/state/bus.jsonl"},
        "is_subagent": True,
        "sender_role": "worker",
    }
    dec = evaluate_pre_tool_use(payload, project_root=HUB_ROOT)
    assert str(dec.get("decision", "")).lower() == "deny", dec


@pytest.mark.fast
def test_write_gate_blocks_d4_secret_cd_cabina_rg_pre_and_foreign_lane(tmp_path: Path) -> None:
    # HUB-SEC-001: direct write to .env / .key denied even inside .staging/ or outside workspace
    for bad_path in (
        str(HUB_ROOT / ".staging" / ".env"),
        str(HUB_ROOT / ".staging" / "server.key"),
        str(tmp_path / ".env.production"),
    ):
        dec = evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"path": bad_path}}, project_root=HUB_ROOT)
        assert dec.get("decision") == "deny", (bad_path, dec)
    # Template .env.example in .staging remains allowed
    dec_tpl = evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"path": str(HUB_ROOT / ".staging" / ".env.example")}}, project_root=HUB_ROOT)
    assert dec_tpl.get("decision") == "allow", dec_tpl
    # HUB-SEC-003: cd NK_Cabina && python cabina.py blocked for leaf subagent
    dec_cd = evaluate_pre_tool_use(
        {"tool_name": "run_command", "tool_input": {"CommandLine": "cd C:/Antigravity/NK_Cabina; python cabina.py brief"}, "is_subagent": True},
        project_root=HUB_ROOT,
    )
    assert dec_cd.get("decision") == "deny", dec_cd
    dec_cd_nonexist = evaluate_pre_tool_use(
        {"tool_name": "run_command", "tool_input": {"CommandLine": f"cd {(tmp_path / 'NK_Cabina').as_posix()}; python cabina.py brief"}, "is_subagent": True},
        project_root=HUB_ROOT,
    )
    assert dec_cd_nonexist.get("decision") == "deny", dec_cd_nonexist
    dec_cd_ok = evaluate_pre_tool_use(
        {"tool_name": "run_command", "tool_input": {"CommandLine": f"cd {tmp_path.as_posix()}; python -V"}, "is_subagent": True},
        project_root=HUB_ROOT,
    )
    assert dec_cd_ok.get("decision") == "allow", dec_cd_ok
    # HUB-SEC-004: direct LLM invocation of nk_worker_fence fence-issue/revoke or rg --pre denied; status/help allowed
    for cmd in (
        "python scripts/nk_worker_fence.py fence-issue --root .",
        "python scripts/nk_worker_fence.py fence-revoke --root .",
        "rg --pre=python foo scripts/nk_worker_fence.py",
        "rg --hostname-bin evil foo scripts/nk_worker_fence.py",
    ):
        dec_wf = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": cmd}}, project_root=HUB_ROOT)
        assert dec_wf.get("decision") == "deny" and dec_wf.get("reason_code") == "WORKER_FENCE_CLI_DENIED", (cmd, dec_wf)
    for ok_cmd in (
        "python scripts/nk_worker_fence.py fence-status --root .",
        "python scripts/nk_worker_fence.py --help",
    ):
        dec_ok = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": ok_cmd}}, project_root=HUB_ROOT)
        assert dec_ok.get("decision") == "allow", (ok_cmd, dec_ok)
    # HUB-SEC-005: unregistered/foreign direct lane write denied via multi_edit
    dec_lane = evaluate_pre_tool_use(
        {"tool_name": "multi_edit", "tool_input": {"path": str(HUB_ROOT / ".staging" / "lanes" / "lane_unreg" / "scripts" / "x.py")}},
        project_root=HUB_ROOT,
        conv_id="foreign_cid_999",
    )
    assert dec_lane.get("decision") == "deny", dec_lane


@pytest.mark.fast
def test_hooks_json_is_write_only_and_mcp_disabled() -> None:
    hooks = json.loads((HUB_ROOT / ".agents/plugins/nk-gate/hooks.json").read_text(encoding="utf-8"))
    gate = hooks["nk-gate"]
    assert set(gate.keys()) == {"enabled", "PreToolUse", "PostToolUse"}
    assert len(gate["PreToolUse"]) == 1
    assert "manage_task" in gate["PreToolUse"][0]["matcher"]
    assert len(gate["PostToolUse"]) == 1
    post_entry = gate["PostToolUse"][0]
    expected_tools = {
        "write_file",
        "edit_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "multi_edit",
    }
    assert set(post_entry["matcher"].split("|")) == expected_tools
    post_hook = post_entry["hooks"][0]
    assert (post_hook["type"], post_hook["timeout"], len(post_entry["hooks"])) == ("command", 5, 1)
    assert "-I -S" in post_hook["command"]
    assert "post-tool-use --event PostToolUse --native-contract" in post_hook["command"]
    assert "--ro-only" not in json.dumps(gate)
    mcp = json.loads((HUB_ROOT / ".agents/plugins/nk-gate/mcp_config.json").read_text(encoding="utf-8"))
    assert mcp.get("mcpServers") == {}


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
    assert post_tool_advisory.evaluate_post_tool_advisory(
        {"tool_name": "read_file", "tool_input": {"path": str(bad_py)}}, tmp_path
    ) == {}
    assert post_tool_advisory.evaluate_post_tool_advisory(
        {"tool_name": "write_file", "tool_input": "not-a-dict"}, tmp_path
    ) == {}

    for skip_target in (str(note_md), str(tmp_path / "missing.py"), "null\x00.py", str(huge_py)):
        payload = {"tool_name": "write_file", "tool_input": {"path": skip_target}}
        assert post_tool_advisory.evaluate_post_tool_advisory(payload, tmp_path) == {}

    monkeypatch.setattr(post_tool_advisory, "is_reparse_entry", lambda node: node.name == "sym.py")
    assert post_tool_advisory.evaluate_post_tool_advisory(
        {"tool_name": "write_file", "tool_input": {"path": str(sym_py)}}, tmp_path
    ) == {}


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
    long_lines = router_header + "\n".join(f"VALUE_{idx} = {idx}" for idx in range(460)) + "\n"

    app_repo = tmp_path / "app_repo"
    (app_repo / "nk_project.json").parent.mkdir(parents=True, exist_ok=True)
    (app_repo / "nk_project.json").write_text('{"name": "demo"}', encoding="utf-8")
    app_router = app_repo / "src" / "router.py"
    app_router.parent.mkdir(parents=True, exist_ok=True)
    app_router.write_text(long_lines, encoding="utf-8")

    app_res = post_tool_advisory.evaluate_post_tool_advisory(
        {"tool_name": "write_file", "tool_input": {"path": str(app_router)}}, tmp_path
    )
    assert set(app_res.keys()) == {"overwriteResult"}
    assert "CS-MAX-LINES" in app_res["overwriteResult"]

    hub_like = tmp_path / "hub_like"
    (hub_like / ".agents" / "skills").mkdir(parents=True, exist_ok=True)
    (hub_like / "nk_project.json").write_text('{"name": "hub"}', encoding="utf-8")
    hub_router = hub_like / "src" / "router.py"
    hub_router.parent.mkdir(parents=True, exist_ok=True)
    hub_router.write_text(long_lines, encoding="utf-8")

    hub_res = post_tool_advisory.evaluate_post_tool_advisory(
        {"tool_name": "write_file", "tool_input": {"path": str(hub_router)}}, tmp_path
    )
    assert hub_res == {}


@pytest.mark.fast
def test_post_tool_advisory_baseline_ratchet_staging_and_fail_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "hub_repo"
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
    _write_violating_py(bad_py)
    probe_code = (
        "import io, json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import nk_hook_gate\n"
        "sys.stdin = io.StringIO(json.dumps({'tool_name': 'write_file', 'tool_input': {'path': sys.argv[2]}}))\n"
        "rc = nk_hook_gate.main(['post-tool-use', '--event', 'PostToolUse', '--native-contract', '--project-root', sys.argv[3]])\n"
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
    (staged_root_dir / "nk_project.json").write_text('{"name": "nested"}\n', encoding="utf-8")
    resolved_zero = post_tool_advisory._resolve_repo_root(Path(".staging/nested_app/mod.py"), fallback_root)
    assert resolved_zero == Path(".staging/nested_app")

    repo_one = tmp_path / "repo_one"
    decoy_dir = repo_one / ".staging" / "decoy"
    decoy_dir.mkdir(parents=True, exist_ok=True)
    (repo_one / "nk_project.json").write_text('{"name": "repo_one"}\n', encoding="utf-8")
    (decoy_dir / "nk_project.json").write_text('{"name": "decoy"}\n', encoding="utf-8")
    resolved_one = post_tool_advisory._resolve_repo_root(Path("repo_one/.staging/decoy/mod.py"), fallback_root)
    assert resolved_one == Path("repo_one")


@pytest.mark.fast
@pytest.mark.parametrize(
    "cmd",
    [
        "python -B -m pytest -q --tb=short --no-header --maxfail=3",
        "python -B -m pytest tests/test_triad_purity.py",
        (
            "python -B -u -m pytest tests -q --tb=short --no-header "
            "--cov=scripts --cov-branch --cov-report=json:%TEMP%/cov.json "
            "--junitxml=%TEMP%/pytest.xml"
        ),
        "python -m ruff check scripts/",
        "python -m ruff format --check scripts/",
        "python -m ruff format --diff scripts/",
        "python -m mypy scripts/",
        "python -m py_compile scripts/nk_hook_gate.py",
        "python -m json.tool nk_tracking/quality_baseline.json",
        "python -B -m pytest -o addopts=\"\" -q tests/test_triad_purity.py",
    ],
)
def test_fix1_python_m_verify_commands_allowed(cmd: str, tmp_path: Path) -> None:
    dec = evaluate_pre_tool_use(
        {"tool_name": "run_command", "tool_input": {"CommandLine": cmd}},
        project_root=HUB_ROOT,
    )
    assert dec.get("decision") == "allow", (cmd, dec)

    locale_app = tmp_path / "NK Proget" / "Locale" / "DemoApp"
    locale_app.mkdir(parents=True, exist_ok=True)
    if "pytest" in cmd and "cov" not in cmd:
        dec_loc = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": cmd}},
            project_root=locale_app,
        )
        assert dec_loc.get("decision") == "allow", (cmd, dec_loc)


@pytest.mark.fast
@pytest.mark.parametrize(
    "cmd",
    [
        "python -m ruff check --fix scripts/",
        "python -m ruff format scripts/",
        "python -m pytest --log-file=scripts/nk_hook_gate.py",
        "python -m pytest --log-file scripts/nk_hook_gate.py",
        "python -m pytest -o log_file=scripts/nk_hook_gate.py",
        "python -m pytest --cov-report=json:scripts/cov.json tests/",
        "python -m pytest -p scratch.evil tests/",
        "python -m mypy --html-report scripts/pwn scripts/",
        "python -m mypy --install-types scripts/",
        "python -m json.tool a.json scripts/nk_hook_gate.py",
        "python -m pytest tests/holdout/secret.py",
    ],
)
def test_fix1_python_m_mutating_or_secret_commands_denied(cmd: str) -> None:
    dec = evaluate_pre_tool_use(
        {"tool_name": "run_command", "tool_input": {"CommandLine": cmd}},
        project_root=HUB_ROOT,
    )
    assert dec.get("decision") == "deny", (cmd, dec)


@pytest.mark.fast
def test_fix2a_protected_cwd_shell_gate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    online_cwd = "C:/Antigravity/NK Proget/Online/MyApp"
    for bad_cmd in ("npm install", "git commit --allow-empty -m x", "del README.md"):
        dec = evaluate_pre_tool_use(
            {"tool_name": "run_command", "tool_input": {"CommandLine": bad_cmd, "Cwd": online_cwd}},
            project_root=HUB_ROOT,
        )
        assert dec.get("decision") == "deny", (bad_cmd, dec)
        assert dec.get("reason_code") == "NK_PROGET_ONLINE_READONLY", dec

    dec_ro = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {"CommandLine": "git status", "Cwd": online_cwd},
        },
        project_root=HUB_ROOT,
    )
    assert dec_ro.get("decision") == "allow", dec_ro

    dec_loc = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {
                "CommandLine": "git commit -m ok",
                "Cwd": "C:/Antigravity/NK Proget/Locale/MyApp",
            },
        },
        project_root=HUB_ROOT,
    )
    assert dec_loc.get("decision") == "allow", dec_loc

    dec_nul = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {"CommandLine": "git status", "Cwd": "C:/a\x00b"},
        },
        project_root=HUB_ROOT,
    )
    assert dec_nul.get("decision") == "deny" and dec_nul.get("reason_code") == "INVALID_CWD"

    local_app = tmp_path / "LocalAppData"
    ex06_dir = local_app / "nk_hub"
    ex06_dir.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    dec_ex06 = evaluate_pre_tool_use(
        {
            "tool_name": "run_command",
            "tool_input": {"CommandLine": "git status", "Cwd": str(ex06_dir)},
        },
        project_root=HUB_ROOT,
    )
    assert dec_ex06.get("decision") == "deny", dec_ex06
    assert dec_ex06.get("reason_code") == "EX06_CWD_DENIED", dec_ex06
