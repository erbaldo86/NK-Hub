# -*- coding: utf-8 -*-
"""Grid G2 Fast Tests: HookGateV2, ACS FastGuard & Vibe Sprint Router (C-021..C-030)."""

from __future__ import annotations

import ast
import hashlib
import hmac
import io
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Tuple

import pytest

try:
    from conftest import call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g2]


def _append_jsonl(path: Path, *records: Dict[str, Any]) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def _make_g2_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    for rel in (
        "scripts/pkg",
        "tests",
        ".agents/skills/sk",
        "nk_tracking/anchor",
        "nk_tracking/tensor_sessions/lanes",
        "nk_genome/configs",
        "nk_genome/plans",
        ".staging/scripts",
    ):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    return repo


def _gh4_ps_and_quote_probes(gh4: Any) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    got = (
        gh4.is_safe_ps_env_assignment_seg('$env:PYTHONUTF8 = "1"'),
        gh4.is_safe_ps_env_assignment_seg("${env:NK_MODEL_PROFILE}='generation'"),
        gh4.is_safe_ps_env_assignment_seg("$env:PYTHONDONTWRITEBYTECODE=1"),
        gh4.is_safe_ps_env_assignment_seg("$env:PYTHONPATH=1"),
        gh4.is_safe_ps_env_assignment_seg('$env:PYTHONUTF8="1"; rm x'),
        gh4.is_safe_ps_env_assignment_seg("$env:PYTHONUTF8=$(whoami)"),
        gh4.is_safe_ps_env_assignment_seg('$env:PYTHONUTF8="1" extra'),
        gh4.check_unbalanced_quotes_fail_closed(""),
        gh4.check_unbalanced_quotes_fail_closed("echo 'ok'"),
        (gh4.check_unbalanced_quotes_fail_closed("echo 'unclosed") or {}).get("reason_code"),
        (gh4.check_unbalanced_quotes_fail_closed('echo ok; echo "bad') or {}).get("reason_code"),
    )
    exp = (True, True, True, False, False, False, False, None, None, "MALFORMED_SHELL_QUOTES", "MALFORMED_SHELL_QUOTES")
    return got, exp


def _gh4_ast_probes(gh4: Any, aig: Any) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    src = (
        "import os as _o, shutil as _s, json as _j\n"
        "from os import replace as _r, path as _op\n"
        "from pathlib import Path as _P, PurePath as _PP\n"
        "from custom_mod import Path as _FP\n"
    )
    os_al, sh_al, os_mut, path_al = gh4.collect_ast_import_aliases(ast.parse(src))
    code = (
        'p = _P("scripts/a.py")\n'
        'q = p / "b"\n'
        'z = q.with_name("c")\n'
        'm = _o\n'
        'sh = _s\n'
        'fn = m.replace\n'
        'fn2 = fn\n'
        's = "abc"\n'
        's.replace("a", "b")\n'
        's.replace("a", "b", 1)\n'
        's.replace("a")\n'
        's.replace("a", "b", count=1)\n'
        'z.replace("scripts/b.py")\n'
        'm.open("f", 1)\n'
        'm.replace("a", "b")\n'
        'fn2("a", "b")\n'
        '_r("a", "b")\n'
        'sh.rmtree("scripts")\n'
        'print(1)\n'
    )
    tree = ast.parse(code)
    sym = aig.build_ast_symtab(tree)
    calls = [tree.body[i].value for i in range(8, 19)]
    v4_args = (
        list(os_al), list(sh_al), list(os_mut), list(path_al),
        aig._OS_MUTATION_FUNCS, aig._SHUTIL_MUTATION_FUNCS, aig._call_path_args, aig._path_method_targets,
    )
    got = (
        "_o" in os_al and "_s" in sh_al and "_j" not in os_al,
        "_r" in os_mut and "_op" not in os_mut and "_p" in path_al and "_pp" in path_al and "_fp" not in path_al,
        gh4.is_benign_str_replace_call(calls[0], "s", "replace", sym, os_al, sh_al, path_al),
        gh4.is_benign_str_replace_call(calls[1], "s", "replace", sym, os_al, sh_al, path_al),
        gh4.is_benign_str_replace_call(calls[2], "s", "replace", sym, os_al, sh_al, path_al),
        gh4.is_benign_str_replace_call(calls[3], "s", "replace", sym, os_al, sh_al, path_al),
        gh4.is_benign_str_replace_call(calls[4], "z", "replace", sym, os_al, sh_al, path_al),
        gh4.resolve_call_mutation_targets_v4(calls[0], "s", "replace", sym, *v4_args),
        len(gh4.resolve_call_mutation_targets_v4(calls[4], "z", "replace", sym, *v4_args) or ()),
        len(gh4.resolve_call_mutation_targets_v4(calls[5], "m", "open", sym, *v4_args) or ()),
        len(gh4.resolve_call_mutation_targets_v4(calls[6], "m", "replace", sym, *v4_args) or ()),
        len(gh4.resolve_call_mutation_targets_v4(calls[7], "fn2", "", sym, *v4_args) or ()),
        len(gh4.resolve_call_mutation_targets_v4(calls[8], "_r", "", sym, *v4_args) or ()),
        len(gh4.resolve_call_mutation_targets_v4(calls[9], "sh", "rmtree", sym, *v4_args) or ()),
        gh4.resolve_call_mutation_targets_v4(calls[10], "print", "", sym, *v4_args),
    )
    exp = (True, True, True, True, False, False, False, [], 2, 1, 2, 2, 2, 1, None)
    return got, exp


def _gh4_cli_probes(gh4: Any, repo: Path, ext: Any) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    flags = gh4._extract_cli_flag_vals(["--lane-id=lx", "--milestone", "M1", "--lane-id", "ly", "--lane-id"], ("--lane-id",))
    scan = gh4._scan_2pc_cli_flags([
        "win32_2pc_engine.py", "--milestone", "M", "--lane-id=la", "--parent-lane", "pa",
        "--staging-dir=.staging", "--stage-dir", ".staging/lanes/la", "--consolidate-sublanes=1",
    ])
    non_2pc = gh4._scan_2pc_cli_flags(["other.py", "--promote-staging"])
    got = (
        flags,
        scan,
        non_2pc[0],
        gh4.check_cli_conv_id_and_lane_ownership("", repo, "cid_a", ext),
        gh4.check_cli_conv_id_and_lane_ownership('rg "win32_2pc_engine --conversation-id x"', repo, "cid_a", ext),
        gh4.check_cli_conv_id_and_lane_ownership("echo 'unclosed", repo, "cid_a", ext),
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py 'unclosed", repo, "cid_a", ext)["reason_code"],
        gh4.check_cli_conv_id_and_lane_ownership("& python scripts/win32_2pc_engine.py --conversation-id cid_b", repo, "cid_a", ext)["reason_code"],
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --promote-staging --lane-id lane_b", repo, "cid_a", ext)["reason_code"],
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step status", repo, "cid_a", ext),
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-register --owner-cid cid_b", repo, "cid_a", ext)["reason_code"],
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-register --owner-cid cid_a", repo, "cid_a", ext),
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b", repo, "cid_a", ext)["reason_code"],
        gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b", repo, "cid_b", ext),
        gh4._check_tensor_rsi_lane_cli(["echo", "ok"], repo, "cid_a", ext),
        gh4._check_tensor_rsi_lane_cli(["python", "scripts/tensor_rsi.py", "--step", "lane-register", "--owner-cid", "cid_b"], repo, "", ext),
    )
    exp = (
        ["lx", "ly"],
        (True, True, ["la"], ["pa"], [".staging", ".staging/lanes/la"]),
        False,
        {}, {}, {},
        "MALFORMED_SHELL_QUOTES", "CONVERSATION_ID_MISMATCH", "LANE_OWNERSHIP_DENIED",
        {}, "LANE_OWNERSHIP_DENIED", {}, "LANE_OWNERSHIP_DENIED", {},
        {}, {},
    )
    return got, exp


def test_g2_c021_shell_parser_backticks_redirections_quotes_chains() -> None:
    """C-021: Verify shell_parser backticks, redirections, unbalanced quotes, and chained commands."""
    from _internal.nk_hook_gate import shell_parser as sp

    assert sp._has_unquoted_ps_backtick_obfuscation("p`y`t`h`o`n -V") is True
    assert sp._has_unquoted_ps_backtick_obfuscation("echo 'a`b' \"c`d\"") is False
    assert sp._deobfuscate_ps_backticks("p`y`t`h`o`n 'a`b'") == "python 'a`b'"
    assert sp._extract_redirection_targets("echo hi > scripts/a.py 2>&1 && cmd >> .staging/b.txt") == [
        "scripts/a.py", ".staging/b.txt"
    ]
    assert sp._extract_redirection_targets("echo 'a > b' >= 1 -> 2 > ") == ["__empty_redirect__"]
    assert sp._tokenize_shell_tokens("echo 'unclosed") is None
    assert [u for _, u, _ in (sp._tokenize_shell_tokens("py 'c''est' \"ok\"") or ())] == ["py", "c'est", "ok"]
    assert sp._split_shell_segments("echo 1 2>&1 | findstr 1; dir && echo ok || echo err") == [
        "echo 1 2>&1", "findstr 1", "dir", "echo ok", "echo err"
    ]
    unwrapped = sp._unwrap_shell_subcommands('powershell -Command "cmd /c \'echo x > scripts/z.py\'"')
    assert any("scripts/z.py" in item for item in unwrapped)


def test_g2_c022_ast_inline_guard_and_env_tampering(tmp_path: Path) -> None:
    """C-022: Verify python -c AST write guard and inline governance env tampering block."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import shell_write_detector as swd

    repo = _make_g2_repo(tmp_path)
    assert swd._has_inline_governance_env_tampering("$env:NK_ALLOW_GOVERNANCE_OVERRIDE=1") is True
    assert swd._has_inline_governance_env_tampering("Set-Item Env:PYTHONPATH evil") is True
    assert swd._has_inline_governance_env_tampering("[System.Environment]::SetEnvironmentVariable('TEMP','x')") is True
    assert swd._has_inline_governance_env_tampering("$env:PYTHONUTF8=1") is False
    assert swd._has_cmd_write_indicator("Set-Content scripts/a.py x", repo) is True
    assert swd._has_cmd_write_indicator('rg "write_text" scripts/a.py', repo) is False
    payloads, _ = aig.extract_python_inline_c_payloads([("py", "python", False), ("-Bc", "-Bc", False), ("x", "open('scripts/a.py','w')", True)])
    assert payloads == ["open('scripts/a.py','w')"]
    assert (aig.inspect_python_source_mutations("open('scripts/x.py', 'w')", repo) or {}).get("decision") == "deny"
    assert (aig.inspect_python_source_mutations("import os; os.environ['NK_LANE_ID']='x'", repo) or {}).get("reason_code") == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    assert (aig.inspect_python_source_mutations("from pathlib import Path\nPath('NK Proget/Online/a.py').write_text('x')", repo) or {}).get("reason_code") == "NK_PROGET_ONLINE_READONLY"
    assert aig.inspect_python_source_mutations("from pathlib import Path\nPath('.staging/ok.py').write_text('x')\n'abc'.replace('a','b')", repo) is None


def test_g2_c023_mcp_classifier_and_path_safety(tmp_path: Path) -> None:
    """C-023: Verify MCP tool path classification, ADS/traversal blocking, and read-only bypass."""
    from _internal.nk_hook_gate import mcp_classifier as mc
    from _internal.nk_hook_gate import path_safety as ps

    repo = _make_g2_repo(tmp_path)
    assert (ps._has_ntfs_ads_stream(r"C:\tmp\a.txt:evil"), ps._has_ntfs_ads_stream("$env:TEMP/a.txt")) == (True, False)
    assert ps._is_safe_redirection_target("scripts/../.staging/../../scripts/a.py", repo) is False
    assert (ps._is_safe_redirection_target("nul", repo), ps._is_safe_redirection_target(".staging/out.txt", repo)) == (True, True)
    extracted = mc._extract_mcp_candidate_paths({"url": "https://example.com", "uri": "file:///G:/NK_Hub/scripts/a.py", "path": ".staging/ok.txt"})
    assert extracted == ["G:/NK_Hub/scripts/a.py", ".staging/ok.txt"]
    assert mc._classify_mcp_tool_call({}, repo)["decision"] == "deny"
    assert mc._classify_mcp_tool_call({"ServerName": "fs", "ToolName": "write_file", "Arguments": {"path": ".staging/x.txt"}}, repo)["decision"] == "deny"
    assert mc._classify_mcp_tool_call({"ServerName": "google-docs-mcp", "ToolName": "read_google_doc", "Arguments": {}}, repo) == {}
    assert mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": "NK Proget/Online/a.py"}}, repo)["reason_code"] == "NK_PROGET_ONLINE_READONLY"
    assert mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": str(repo / "scripts" / "pkg" / "a.py")}}, repo)["decision"] == "deny"
    assert mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": str(repo / ".staging" / "ok.txt")}}, repo) == {}


def test_g2_c025_target_classifier_online_locale_and_integrity(tmp_path: Path, isolated_nk_env: Path) -> None:
    """C-025: Verify Online RO blocking, Locale staging allowance, protected targets, and integrity snapshots."""
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf
    from _internal.nk_hook_gate import target_classifier as tc

    repo = _make_g2_repo(tmp_path)
    loc_stg = tmp_path / "NK Proget" / "Locale" / "DemoApp" / ".staging" / "app.py"
    loc_prod = tmp_path / "NK Proget" / "Locale" / "DemoApp" / "scripts" / "app.py"
    loc_stg.parent.mkdir(parents=True)
    assert tc._classify_protected_target("", 'echo x > "NK Proget/Online/x.py"', repo)["reason_code"] == "NK_PROGET_ONLINE_READONLY"
    assert tc._classify_protected_target("", "cd NK Proget/Online && git commit -m x", repo)["reason_code"] == "NK_PROGET_ONLINE_READONLY"
    assert tc._classify_protected_target(str(loc_stg), "", repo) == {}
    assert tc._classify_protected_target(str(loc_prod), "", repo)["decision"] == "deny"
    assert tc._classify_protected_target(str(repo / "nk_tracking" / "oracle_lock.json"), "", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock freeze", repo)["decision"] == "ask"
    assert tc._classify_protected_target("", 'pytest "G:/Il mio Drive/Antigravity/NK_Hub/tests"', repo)["decision"] == "deny"

    res_init, rc_init = iaf._handle_integrity("cid_c025", repo, True, False)
    res_ok, rc_ok = iaf._handle_integrity("cid_c025", repo, False, True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 2\n", encoding="utf-8")
    res_bad, rc_bad = iaf._handle_integrity("cid_c025", repo, False, True)
    assert (rc_init, res_init["status"], rc_ok, res_ok["status"], rc_bad, res_bad["status"]) == (0, "INITIALIZED", 0, "VALID", 1, "VIOLATION")


def test_g2_c025_guard_helpers_v4_ast_and_cli_lanes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """C-025: Verify guard_helpers_v4 AST alias, env/quote, and sublane ownership branches."""
    from _internal.nk_common.lane_registry import register_lane, release_lane
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import guard_helpers_v4 as gh4

    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "t.key"))
    repo = _make_g2_repo(tmp_path)
    got_ps, exp_ps = _gh4_ps_and_quote_probes(gh4)
    assert got_ps == exp_ps
    got_ast, exp_ast = _gh4_ast_probes(gh4, aig)
    assert got_ast == exp_ast

    ext = lambda _w, r: [r]
    register_lane(repo, "lane_b", "cid_b")
    try:
        got_cli, exp_cli = _gh4_cli_probes(gh4, repo, ext)
        assert got_cli == exp_cli
        sub_dir = repo / ".staging" / "lanes" / "lane_b_sub"
        (sub_dir / "scripts").mkdir(parents=True)
        (repo / ".staging" / "lanes" / "CON").mkdir(parents=True)
        (repo / ".staging" / "lanes" / "not_a_dir.txt").write_text("x", encoding="utf-8")
        (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_b_sub.json").write_text('{"accepted": false}', encoding="utf-8")
        assert gh4._check_consolidate_sublanes_gate(repo, "CON", "cid_b")["reason_code"] == "LANE_OWNERSHIP_DENIED"
        assert gh4._check_consolidate_sublanes_gate(repo, "lane_b", "cid_b")["reason_code"] in ("LANE_OWNERSHIP_DENIED", "ACTIVE_TENSOR_SESSION_UNAPPROVED")
        register_lane(repo, "lane_b_sub", "cid_b")
        (tmp_path / "t.key").write_bytes(b"k" * 32)
        from _internal.nk_common.staging_manifest import canonical_json_bytes, compute_staging_manifest_sha256
        body = {"session_id": "S1", "lane_id": "lane_b_sub", "accepted": True, "issued_at": time.time() - 1, "expires_at": time.time() + 300, "staging_manifest_sha256": compute_staging_manifest_sha256(sub_dir, exclude_lanes=False)}
        body["hmac_sha256"] = hmac.new(b"k" * 32, canonical_json_bytes(body), hashlib.sha256).hexdigest()
        (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_b_sub.json").write_text(json.dumps(body), encoding="utf-8")
        assert gh4.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --consolidate-sublanes --parent-lane lane_b", repo, "cid_b", ext) == {}
    finally:
        release_lane(repo, "lane_b_sub", None, force=True)
        release_lane(repo, "lane_b", None, force=True)


def test_g2_c026_acs_fastguard_z0_z3_and_compaction_reset(tmp_path: Path, isolated_nk_env: Path) -> None:
    """C-026: Verify nk_acs_fastguard Z0..Z3 token tracking, compaction epoch reset, and anti-spoof."""
    fg = load_nk_script_module("nk_acs_fastguard")
    repo = _make_g2_repo(tmp_path)
    tp = tmp_path / "transcript.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "si"}, {"type": "MODEL_RESPONSE", "input_tokens": 235000, "cache_read_tokens": 0})
    rc0, out0, _ = call_script_main_captured(fg, ["--event", "PreInvocation", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    assert (rc0, json.loads(out0)) == (0, {})

    _append_jsonl(tp, {"type": "MODEL_RESPONSE", "usage": {"input_tokens": 180000, "cache_read_tokens": 75000}})
    rc1, out1, _ = call_script_main_captured(fg, ["--event", "PreInvocation", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    assert (rc1, "[ACS-Z1 SOFT-FOLDING]" in json.loads(out1)["systemMessage"]) == (0, True)

    _append_jsonl(
        tp,
        {"type": "COMPACTION", "source": "USER"},
        {"type": "COMPACTION", "source": "SYSTEM", "compacted": True},
        {"type": "MODEL_RESPONSE", "input_tokens": 2000, "cache_read_tokens": 0},
    )
    rc2, out2, _ = call_script_main_captured(fg, ["--event", "PreInvocation", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    state = json.loads((isolated_nk_env / "nk_hooks_env" / "nk_hooks" / "fastguard_cid_c026.json").read_text(encoding="utf-8"))
    assert (rc2, state["compaction_epoch"], state["last_actual_tokens"], state["steps"]) == (0, 1, 2000, 1)
    assert "[RULE-REHYDRATE]" in json.loads(out2)["systemMessage"]

    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "tx.wal").write_text("busy", encoding="utf-8")
    _append_jsonl(tp, {"type": "MODEL_RESPONSE", "input_tokens": 490000, "cache_read_tokens": 0})
    rc3, out3, _ = call_script_main_captured(fg, ["--event", "PreInvocation", "--native-contract", "--conversation-id", "cid_c026", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    assert (rc3, "[ACS-Z3 CRITICO]" in json.loads(out3)["injectSteps"][0]["systemMessage"]["systemMessage"]) == (0, True)


def test_g2_c027_vibe_router_modes_and_mode_b_brief(tmp_path: Path) -> None:
    """C-027: Verify vibe_sprint_router Mode A..D classification, Mode B brief, and CLI JSON output."""
    vsr = load_nk_script_module("vibe_sprint_router")
    router = vsr.VibeSprintRouter(workspace_root=_make_g2_repo(tmp_path))

    mode_d = router.classify_prompt_intent("spiega come funziona il router senza modificare file")
    mode_c = router.classify_prompt_intent("correggi typo nel parser", changed_lines=10)
    mode_b = router.classify_prompt_intent("esegui rca con sbfl ochiai sul bug", changed_lines=220)
    mode_a = router.classify_prompt_intent("Fase 1: progetta architettura. Fase 2: allinea 1:1 turno 4")
    assert (mode_d["recommended_mode"], mode_d["read_only"], mode_c["recommended_mode"], mode_c["fast_bypass_eligible"]) == ("mode_d", True, "mode_c", True)
    assert (mode_b["recommended_mode"], mode_a["recommended_mode"]) == ("mode_b", "mode_a")

    env_d = router.build_meta_prompt_envelope("spiega come funziona il router")
    env_b = router.build_meta_prompt_envelope("refactor modulo parser", mode="mode_b", changed_lines=220)
    assert (env_d["bypassed"], env_d["bypass_reason"]) == (True, "READONLY_MODE_D_BYPASS")
    assert (env_b["fsm_state"], "INTRINSIC_PLAN" in env_b["intrinsic_protocols"]) == ("AWAIT_CONFIRM", True)
    assert "Specchio Concettuale" in env_b["rendered_markdown"]

    rc, out, _ = call_script_main_captured(vsr, ["--classify-prompt", "spiega il sistema", "--json"])
    assert (rc, json.loads(out)["recommended_mode"]) == (0, "mode_d")


def test_g2_c028_prompt_linter_and_write_intent() -> None:
    """C-028: Verify prompt_linter AP/STE100 rules, role conflicts, and write_intent negation guards."""
    from _internal.vibe_sprint_router import prompt_linter as pl
    from _internal.vibe_sprint_router import write_intent as wi

    assert wi._analyze_write_intent("non modificare alcun file") == (False, True)
    assert wi._analyze_write_intent("modifica il file scripts/a.py") == (True, False)
    assert wi._has_destructive_shell_command("spiega la sintassi del comando del?") is False
    assert wi._has_destructive_shell_command("rm -rf /tmp/x") is True

    res_ap1 = pl.lint_nk_prompt("!diretto modifica subito scripts/a.py")
    assert res_ap1["passed"] is False and any(v["code"] == "AP-1" for v in res_ap1["violations"])
    conflicts = pl._detect_prompt_role_conflicts("Opera come NK-Oracle-Evaluator e NK-Orchestrator e modifica scripts/a.py")
    assert len(conflicts) >= 1
    res_ok = pl.lint_nk_prompt("Verifica lo stato dei file di configurazione in sola lettura.")
    assert (res_ok["passed"], res_ok["violations_count"]) == (True, 0)
    assert (pl._is_anti_loop_confirmation("procedi"), pl._is_anti_loop_confirmation("procedi e modifica scripts/a.py")) == (True, False)


def test_g2_c029_stt_normalize_and_intent_track() -> None:
    """C-029: Verify STT voice normalization, outbound handoff detection, and IntentTrack routing."""
    from _internal.vibe_sprint_router import intent_track_classifier as itc
    from _internal.vibe_sprint_router import stt_normalize as sn

    stt = sn.normalize_voice_stt_input_impl(None, "!diretto creaModulo `FastAPI`")
    stt_corr = sn.normalize_voice_stt_input_impl(None, "modifica file anzi no leggi solo il log")
    assert (stt["bypass_requested"], "`FastAPI`" in stt["cleaned_prompt"], "crea Modulo" in stt["cleaned_prompt"]) == (True, True, True)
    assert (len(stt["camelcase_splits"]) >= 1, stt_corr["cleaned_prompt"]) == (True, "leggi solo il log")
    assert sn.detect_outbound_handoff_intent_impl("genera handoff per nuova chat") is not None
    assert sn.detect_outbound_handoff_intent_impl("rm -rf scripts/ && genera handoff") is None

    assert (itc.classify_intent_track("audit read-only su scripts/"), itc.resolve_intent_category("CONTROL")) == ("CONTROL", "AUDIT_RO")
    assert (itc.classify_intent_track("aggiorna documentazione SKILL.md in STE100"), itc.resolve_intent_track_profile("DOC_SPEC")) == ("DOC_SPEC", "spec_rsi")
    assert (itc.classify_intent_track("ottimizza latenza e refactoring parser.py"), itc.resolve_intent_track_profile("OPTIMIZATION")) == ("OPTIMIZATION", "refactor_rsi")
    assert (itc.classify_intent_track("implementa nuova funzione parser.py"), itc.resolve_intent_category("IMPROVEMENT")) == ("IMPROVEMENT", "CODE_BUILD")


def _probe_sr_open_and_mask(sr: Any, sp: Any) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    ast_src = 'base = "scripts"\np = Path(base, "a.py")\nq = f"{base}/b.py"\nr = "a.py" if cond else "b.py"\narr = ("x.py", "y.py")\nt = arr[0]\nu = os.path.join("scripts", "c.py")\n'
    tree = ast.parse(ast_src)
    sym = sr.build_ast_symtab(tree)
    got = (
        sr._scan_quotes_clean('echo "a\\"b" \'c\'\'d\'', True),
        sr._scan_quotes_clean("echo $(id)", True),
        sr._has_non_readonly_open("os.open('f', os.O_WRONLY)"),
        sr._has_non_readonly_open("os.open('f', os.O_RDONLY)"),
        sr._has_non_readonly_open("open('f', mode='w')"),
        sr._has_non_readonly_open("open('f', 'rb')"),
        sr._has_non_readonly_open("open('f').write('x')"),
        sr._has_non_readonly_open("p.open('w')"),
        sr._has_balanced_path_mutation("Path('a/b').write_text('x')"),
        sr._has_balanced_path_mutation("Path('a/b').read_text()"),
        "__SAFE_SI__" in sr._redact_safe_si_literals('python scripts/v.py --prompt "si"', 'python scripts/v.py --prompt "si"'),
        "__SAFE_PROMPT__" in sr._mask_balanced_prompt_payloads('python scripts/v.py --prompt="ok test"', 'python scripts/v.py --prompt="ok test"'),
        sr.resolve_ast_literals(tree.body[1].value, sym),
        sr.resolve_ast_literals(tree.body[2].value, sym),
        sr.resolve_ast_literals(tree.body[3].value, sym),
        sr.resolve_ast_literals(tree.body[5].value, sym),
        sr.resolve_ast_literals(tree.body[6].value, sym),
        sr.has_unsafe_dynamic_ast(tree.body[5].value, sym),
        sr.has_unsafe_dynamic_ast(tree.body[1].value, sym),
        sp._looks_like_path_token("oracle_lock.json"),
        sp._looks_like_path_token("hello world"),
    )
    exp = (
        True, False, True, False, True, False, True, True, True, False, True, True,
        ["scripts/a.py"], ["scripts/b.py"], ["a.py", "b.py"], ["x.py", "y.py"], ["scripts/c.py"],
        True, False, True, False,
    )
    return got, exp


def test_g2_c021_c022_shell_redaction_and_parser_branches() -> None:
    """C-021 C-022: Cover shell_redaction AST/open/masking and shell_parser flag/archive branches."""
    from _internal.nk_hook_gate import shell_parser as sp
    from _internal.nk_hook_gate import shell_redaction as sr

    got, exp = _probe_sr_open_and_mask(sr, sp)
    assert got == exp
    assert sp._extract_output_flag_targets_segment('py x.py --output=a.txt --out "b.txt" --output') == ["a.txt", "b.txt", "__empty_redirect__"]
    assert sp._extract_output_flag_targets("rg -o pat file.py") == []
    assert sp._extract_output_flag_targets_segment("pytest -o log_file=scripts/out.log -o filterwarnings=ignore") == ["scripts/out.log"]
    assert sp._extract_output_flag_targets_segment("7z x a.zip -o.staging/out") == [".staging/out"]
    assert sp._extract_archive_targets_segment('python -c "shutil.unpack_archive(\'a.zip\', extract_dir=\'.staging/d\')"') == [".staging/d"]
    assert sp._extract_archive_targets_segment("tar -xf a.tar -C scripts") == ["scripts"]
    assert sp._extract_archive_targets_segment("unzip a.zip -d.staging/u") == [".staging/u"]
    assert sp._extract_archive_targets_segment("Expand-Archive a.zip dest_dir") == ["dest_dir"]
    assert sp._extract_redirection_targets_single('echo "x" > "scripts/f \\"1\\".py" >= 1') == ['scripts/f "1".py']


def _probe_cr_and_lwg(cr: Any, lwg: Any, repo: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    t_empty = cr._classify_redirection_target_violation("__empty_redirect__", repo)
    t_ads = cr._classify_redirection_target_violation("C:/tmp/a.txt:ads", repo)
    t_pn = cr._classify_redirection_target_violation("PATCH_NOTES.md", repo)
    t_qb = cr._classify_redirection_target_violation("quality_baseline.json", repo)
    t_ck = cr._classify_redirection_target_violation("checkpoint_1.json", repo)
    t_root = cr._classify_redirection_target_violation("misc_root.txt", repo)
    t_stg = cr._classify_redirection_target_violation(".staging/ok.py", repo)
    t_b1 = cr._classify_non_redirection_write_targets("Set-Content -Path:scripts/pkg/a.py -Value x", repo)
    t_py = cr._check_inline_python_ast_blocks('python -c "open(\'scripts/x.py\',\'w\')"', 'python -c "open(\'scripts/x.py\',\'w\')"', repo)
    t_unb = cr._check_inline_python_ast_blocks("python 'unclosed", "python 'unclosed", repo)
    (repo / ".staging" / "lanes" / "lane_x" / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_x.json").write_text('{"accepted": false}', encoding="utf-8")
    t_perm = lwg.verify_promote_targets_with_lanes("python scripts/win32_2pc_engine.py --promote-staging --lane-id lane_x", repo, False, lambda _w, r: [r], conv_id="")
    t_sh_ln = lwg.check_shell_lane_write_authorization("echo x > .staging/lanes/lane_b/a.py", repo, "cid_a")
    t_pl_ln = lwg.check_lane_plan_write_authorization(repo / "nk_genome" / "plans" / "lane_b.md", repo, "cid_a")
    got = (
        cr._looks_like_write_path_candidate("__staged_safe__"),
        cr._looks_like_write_path_candidate("scripts/pkg/a.py"),
        (t_empty or {}).get("decision"), (t_ads or {}).get("decision"),
        (t_pn or {}).get("decision"), (t_qb or {}).get("decision"),
        (t_ck or {}).get("decision"), (t_root or {}).get("decision"),
        t_stg, (t_b1 or {}).get("decision"),
        ((t_py[0] or {}).get("decision"), t_py[1]),
        ((t_unb[0] or {}).get("reason_code"), t_unb[1]),
        t_perm.get("reason_code"), t_sh_ln.get("reason_code"), t_pl_ln.get("reason_code"),
        lwg.extract_promote_lane_id(["--milestone", "M", "--lane-id=la", "--parent-lane", "pb"]),
    )
    exp = (
        False, True, "deny", "deny", "deny", "deny", "deny", "deny", None, "deny",
        ("deny", True), ("MALFORMED_SHELL_QUOTES", False),
        "ACTIVE_TENSOR_SESSION_UNAPPROVED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "pb",
    )
    return got, exp


def test_g2_c024_c025_redirections_stop_cli_and_lane_guard_branches(tmp_path: Path, isolated_nk_env: Path) -> None:
    """C-024 C-025: Cover classifier_redirections, stop_evidence_cli, and lane_write_guard branches."""
    from _internal.nk_hook_gate import classifier_redirections as cr
    from _internal.nk_hook_gate import lane_write_guard as lwg
    from _internal.nk_hook_gate import stop_evidence_cli as sec

    repo = _make_g2_repo(tmp_path)
    got, exp = _probe_cr_and_lwg(cr, lwg, repo)
    assert got == exp
    with pytest.raises(ValueError, match="conflitto"):
        lwg.extract_promote_lane_and_staging(["--lane-id=a", "--parent-lane", "b"])
    with pytest.raises(ValueError, match="conflitto"):
        lwg.extract_promote_lane_and_staging(["--staging-dir=a", "--stage-dir", "b"])

    parent_ws = tmp_path / "ws_wrap"
    (parent_ws / "NK_Hub" / "scripts").mkdir(parents=True)
    assert sec._resolve_proj_root_path(None, {"workspacePaths": [str(parent_ws)]}) == (parent_ws / "NK_Hub").resolve()
    args_enf = SimpleNamespace(project_root=str(repo), enforce_stop=True, shadow=False, native_contract=False, event="Stop")
    assert sec._handle_stop_evidence_cli(args_enf, "cid_stop", {}, True) == 0
    assert sec._handle_stop_evidence_cli(args_enf, "cid_stop", {"content": "PASS all tests", "verifiedExitZero": False}, False) == 0
    assert sec._handle_stop_evidence_cli(args_enf, "cid_stop", {"terminationReason": "USER_CANCELED"}, False) == 0
    assert sec._handle_stop_evidence_cli(args_enf, "cid_stop", {"content": "PASS", "verifiedExitZero": True}, False) == 0


def test_g2_c026_z2_and_l0_branches(tmp_path: Path, isolated_nk_env: Path) -> None:
    """C-026: Cover z2_and_l0 anchor metadata, WAL/cooldown guards, and L0 one-shot gate."""
    from _internal.nk_acs_fastguard import z2_and_l0 as zl

    repo = _make_g2_repo(tmp_path)
    hooks_dir = str(isolated_nk_env / "nk_hooks_env" / "nk_hooks")
    os.makedirs(hooks_dir, exist_ok=True)
    assert zl._parse_anchor_iso_ts({"timestamp": "2026-11-26T10:00:00Z"}) is not None
    assert (zl._parse_anchor_iso_ts({"timestamp_ns": 1000}) is not None, zl._parse_anchor_iso_ts({"timestamp_ns": True})) == (True, None)

    (repo / "nk_tracking" / "sessions" / "cid_z2").mkdir(parents=True, exist_ok=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_z2" / "session_anchor.jsonl", {"milestone_id": "NK-ACS-AUTO", "turn": 2})
    _append_jsonl(
        repo / "nk_tracking" / "anchor" / "session_anchor.jsonl",
        {"event": "OTHER", "milestone_id": "X"},
        {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-PROMO-Z2", "conversation_id": "other", "turn": 4, "timestamp": "2026-11-26T11:00:00Z"},
    )
    assert zl._read_anchor_meta([str(repo)], {}, conv_id="cid_z2", default_turn=0) == ("NK-PROMO-Z2", 2)

    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "z2.wal").write_text("1", encoding="utf-8")
    assert zl._has_active_wal([str(repo)]) is True
    tp = tmp_path / "tp_l0.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "modifica scripts/a.py"})
    state: Dict[str, Any] = {"compaction_epoch": 1, "z2_last_spawn_epoch": 1, "z2_last_spawn_ts": time.time()}
    zl._maybe_spawn_z2([str(repo)], str(tp), "cid_z2", {}, state)
    l0_msg = zl._check_l0_gate_one_shot(str(tp), "cid_z2", hooks_dir, state, 1)
    assert l0_msg is not None and "[RULE-00.6-ENFORCE]" in l0_msg
    assert zl._check_l0_gate_one_shot(str(tp), "cid_z2", hooks_dir, state, 1) is None
    (Path(hooks_dir) / "l0_gate_cid_z2.json").write_text(json.dumps({"turn_prompt_sha256": state["enforced_prompt_sha256"]}), encoding="utf-8")
    assert zl._check_l0_gate_one_shot(str(tp), "cid_z2", hooks_dir, state, 2) is None


def test_g2_c027_ast_risk_and_cli_handlers_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """C-027: Cover ast_risk_and_capsule scoring/capsules and cli_handlers transcript/CLI resolution."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc
    from _internal.vibe_sprint_router import cli_handlers as ch

    repo = _make_g2_repo(tmp_path)
    (repo / "nk_tracking" / "memory").mkdir(parents=True, exist_ok=True)
    (repo / "nk_tracking" / "memory" / "tier1_active_capsule.json").write_text(
        json.dumps({"lessons": [{"lesson": "Zero-mock"}], "domains": {"DOM-01": {"total_tokens": 50, "context": "long"}}}),
        encoding="utf-8",
    )
    stub = SimpleNamespace(workspace_root=repo, staging_dir=repo / ".staging", MODE_C_MAX_LOC=150, _diff_changed_lines=arc.diff_changed_lines_impl)
    stub.load_prewarmed_capsule = lambda compact=False: arc.load_prewarmed_capsule_impl(stub, compact=compact)
    stub.format_compact_env_capsule = lambda: arc.format_compact_env_capsule_impl(stub)

    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg" / "a.py").write_text("X = 1\nY = 2\n", encoding="utf-8")
    assert arc.estimate_changed_loc_impl(stub, files=[".staging/lanes/g2/scripts/pkg/a.py"]) == 1
    assert arc.compute_ast_risk_score_impl(stub, "def f():\n if x:\n  for i in r:\n   pass\n", "a.py")["recommended_mode"] == "mode_c"
    assert arc.compute_ast_risk_score_impl(stub, "def bad(:\n", "a.py")["risk_score"] == 1.0
    assert arc.compute_ast_risk_score_impl(stub, "\n".join(["line"] * 320), "README.md")["recommended_mode"] == "mode_a"
    assert "context" not in stub.load_prewarmed_capsule(compact=True)["domains"]["DOM-01"]
    assert "<env_capsule>" in stub.format_compact_env_capsule()
    assert "[NK-VIBE-SPRINT-SPEC" in arc.generate_inline_micro_spec_impl(stub, "scripts/a.py", "fix bug", {"risk_score": 0.1, "loc": 5, "max_depth": 1})

    tp = tmp_path / "v_tp.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>skip</CONTEXT_SUMMARY>"}, {"role": "user", "content": [{"text": "ultima richiesta"}]})
    assert ch._read_tail_user_input(tp) == "ultima richiesta"
    (repo / "prompt.txt").write_text("da file", encoding="utf-8")
    assert ch._resolve_effective_cli_prompt(SimpleNamespace(prompt_file="prompt.txt", stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[]), repo) == "da file"
    monkeypatch.setattr(sys, "stdin", io.StringIO("da stdin"))
    assert ch._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=True, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[]), repo) == "da stdin"
    assert ch._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[], meta_prompt_gate=True, transcript=str(tp), conversation_id=None), repo) == "ultima richiesta"
@pytest.mark.fast
def test_post_v4_b1_b2_aliases_and_open_symtab(tmp_path: Path) -> None:
    """[C-022] [C-025] Copre alias nt/posix/builtins/io/codecs e symtab open/mut."""
    from _internal.nk_hook_gate import ast_alias_guard as aag_al
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import guard_helpers_v4 as gh4

    repo = _make_g2_repo(tmp_path)
    for src_deny in (
        'from os import replace as r\nfn = r\nfn("scripts/a.py", "scripts/b.py")',
        'from shutil import rmtree as rt\nfn = rt\nfn("scripts")',
        'import nt\nnt.replace("scripts/a.py", "scripts/b.py")',
        'import posix\nposix.unlink("scripts/a.py")',
        'fn = open\nfn("scripts/a.py", "w")',
        'import builtins\nfn = builtins.open\nfn("scripts/a.py", "w")',
        'import io\nfn = io.open\nfn("scripts/a.py", "w")',
        'import io\nfn = io.FileIO\nfn("scripts/a.py", "w")',
        'from codecs import open as co\nfn = co\nfn("scripts/a.py", "w")',
    ):
        assert aig.inspect_python_source_mutations(src_deny, repo)["decision"] == "deny", src_deny

    for src_ok in (
        'from os import replace as r\nfn = r\nfn(".staging/a.py", ".staging/b.py")',
        'fn = open\nfn("scripts/a.py", "r")',
        'from builtins import open as bo\nbo("scripts/a.py", "rb")',
    ):
        assert aig.inspect_python_source_mutations(src_ok, repo) is None, src_ok

    t = ast.parse("import nt as n, io as i\nfrom shutil import copy2 as c2\nfrom builtins import open as bo\nfrom nt import environ as ne\nfn = i.FileIO\nfn('x', 'w')")
    os_al, _sh, os_mut, _pa = gh4.collect_ast_import_aliases(t)
    io_al, open_al, env_al = gh4.collect_ast_extra_aliases(t)
    sym = aig.build_ast_symtab(t)
    assert (
        {"nt", "posix", "n"}.issubset(os_al),
        "c2" in os_mut,
        "open" not in os_mut,
        "i" in io_al,
        "bo" in open_al,
        "ne" in env_al,
        gh4.symtab_binds_open_fn(t.body[-1].value, sym, io_al, open_al),
        gh4.symtab_binds_mut_fn is aag_al.symtab_binds_mut_fn,
        gh4.check_inline_env_tamper is aag_al.check_inline_env_tamper,
    ) == (True, True, True, True, True, True, True, True, True)


@pytest.mark.fast
def test_post_v4_b3_b6_cli_staging_and_tensor_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-025] Copre guardie CLI staging-dir 2PC e parsing --input tensor_rsi."""
    from _internal.nk_common.lane_registry import register_lane, release_lane
    from _internal.nk_hook_gate import guard_helpers_v4 as gh4

    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "nk_par_b36"))
    repo = _make_g2_repo(tmp_path)
    ext = lambda _w, r: [r]
    register_lane(repo, "lane_a", "cid_a")
    register_lane(repo, "lane_b", "cid_b")
    try:
        for flag in ("--promote-staging", "--commit-train", "--quarantine-staging", "--consolidate-sublanes"):
            den = gh4.check_cli_conv_id_and_lane_ownership(f"python scripts/win32_2pc_engine.py {flag} --staging-dir .staging/lanes/lane_b", repo, "cid_a", ext)
            assert den["reason_code"] == "LANE_OWNERSHIP_DENIED", flag
        assert gh4.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --promote-staging --stage-dir .staging/lanes/../lanes/lane_b", repo, "cid_a", ext)["reason_code"] == "LANE_OWNERSHIP_DENIED"
        assert gh4.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --promote-staging --staging-dir .staging/lanes/lane_a", repo, "cid_a", ext) == {}

        inp_ok_f = tmp_path / "claim_ok.json"
        inp_ok_f.write_text('{"child_cid":"cid_a","claim_secret":"sec"}', encoding="utf-8")
        assert (
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-register --input \'{"owner_cid":"cid_b"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-register --input \'{"parent_cid":"cid_b"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input '{bad'", repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"refresh":true,"child_cid":"cid_a"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"child_cid":"cid_other"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-release --input \'{"lane_id":"lane_b"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input missing_file.json", repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"child_cid":"cid_a","claim_secret":"sec"}\'', repo, "cid_a", ext),
            gh4.check_cli_conv_id_and_lane_ownership(f'python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input "{inp_ok_f}"', repo, "cid_a", ext),
        ) == ("LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", {}, {})
    finally:
        release_lane(repo, "lane_a", None, force=True)
        release_lane(repo, "lane_b", None, force=True)


@pytest.mark.fast
def test_post_v4_b4_b5_b7_unbound_path_env_hints_and_ast_size(tmp_path: Path) -> None:
    """[C-022] Copre Path unbound methods, env hints, tempfile hints e limite AST size."""
    from _internal.nk_hook_gate import ast_inline_guard as aig

    repo = _make_g2_repo(tmp_path)
    assert (aig._is_readonly_mode_str("scripts/tensor_rsi.py"), aig._is_readonly_mode_str("rb")) == (False, True)
    for src_deny in (
        'from pathlib import Path\nPath.replace("scripts/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.replace(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.rename(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.hardlink_to(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.symlink_to(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.open("scripts/tensor_rsi.py", "w")',
        'tmp_path = Path("scripts") / dyn_name\ntmp_path.write_text("x")',
        'def gettempdir():\n    return "scripts"\nopen(gettempdir() + "/x.py", "w")',
    ):
        assert aig.inspect_python_source_mutations(src_deny, repo)["decision"] == "deny", src_deny

    for env_src in (
        'from os import environ as e\ne["NK_ALLOW_GOVERNANCE_OVERRIDE"] = "1"',
        'import os\ne = os.environ\ne["NK_" + "ALLOW_GOVERNANCE_OVERRIDE"] = "1"',
        'import nt\nnt.environ.setdefault("NK_HOLDOUT_DIR", "/tmp")',
        'import os\nos.environ.update({"NK_" + "TENSOR_X": "1"})',
        'import os\nos.environ.update(NK_ALLOW_GOVERNANCE_OVERRIDE="1")',
    ):
        assert aig.inspect_python_source_mutations(env_src, repo)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE", env_src

    for src_ok in (
        'from pathlib import Path\nPath.replace(".staging/a.py", ".staging/b.py")',
        'from pathlib import Path\nPath.open("scripts/tensor_rsi.py", "r")',
        'import os\ne = os.environ\ne["MY_APP_FLAG"] = "1"',
        'import tempfile\nopen(tempfile.gettempdir() + "/ok.txt", "w")',
        'open(".staging/" + dyn_name, "w")',
    ):
        assert aig.inspect_python_source_mutations(src_ok, repo) is None, src_ok

    big_unstaged = tmp_path / "big_unstaged.py"
    big_unstaged.write_text("X = 1\n" * 100_000, encoding="utf-8")
    small_unstaged = tmp_path / "small_unstaged.py"
    small_unstaged.write_text("X = 1\n", encoding="utf-8")
    big_staged = repo / ".staging" / "big_staged.py"
    big_staged.write_text("X = 1\n" * 100_000, encoding="utf-8")
    assert (
        aig.inspect_script_file_ast(str(big_unstaged), repo)["reason_code"],
        aig.inspect_python_script_file(str(big_unstaged), repo)["reason_code"],
        aig.inspect_script_file_ast(str(small_unstaged), repo),
        aig.inspect_script_file_ast(str(big_staged), repo),
    ) == ("SCRIPT_AST_SIZE_LIMIT_EXCEEDED", "SCRIPT_AST_SIZE_LIMIT_EXCEEDED", None, None)


@pytest.mark.fast
def test_post_v4_extra_mutation_killers(tmp_path: Path) -> None:
    """[C-022] [C-025] Killers mirati W0 su ast_alias_guard, guard_helpers_v4 e ast_inline_guard."""
    from _internal.nk_hook_gate import ast_alias_guard as aag
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import guard_helpers_v4 as ghv4

    repo = tmp_path / "hub"
    (repo / ".staging").mkdir(parents=True)
    _, open_al, env_al = aag.collect_ast_extra_aliases(
        ast.parse("from io import open as io_op, BytesIO\nfrom nt import path as nt_p, environ as nt_ev")
    )
    _, empty_err = ghv4._parse_tensor_input_json("", [tmp_path])
    j_err = "reparse_point_input:non_win32"
    if sys.platform == "win32":
        import _winapi

        j_tgt, j_inp = tmp_path / "j_tgt", tmp_path / "j_inp"
        j_tgt.mkdir()
        (j_tgt / "x.json").write_text('{"ok": true}', encoding="utf-8")
        _winapi.CreateJunction(str(j_tgt), str(j_inp))
        try:
            _, j_err = ghv4._parse_tensor_input_json(str(j_inp / "x.json"), [tmp_path])
        finally:
            os.rmdir(str(j_inp))
    rel_denial = aig.inspect_python_source_mutations('from . import rel_mod\nopen("scripts/a.py", "w")', repo) or {}
    bad_tmp = aig.inspect_python_source_mutations('from other_pkg import gettempdir\nopen(gettempdir() + "/x.py", "w")', repo) or {}
    ok_tmp = aig.inspect_python_source_mutations('from tempfile import gettempdir\nopen(gettempdir() + "/ok.txt", "w")', repo)
    expr_ok = aig._has_real_staging_or_tempfile_expr(ast.parse("tempfile.gettempdir() + '/a.txt'", mode="eval").body, None, None, set())
    expr_bad = aig._has_real_staging_or_tempfile_expr(ast.parse("other.gettempdir() + '/a.txt'", mode="eval").body, None, None, set())
    assert (
        "bytesio" not in open_al,
        "io_op" in open_al,
        "nt_p" not in env_al,
        "nt_ev" in env_al,
        empty_err,
        j_err.startswith("reparse_point_input:"),
        rel_denial.get("decision"),
        bad_tmp.get("decision"),
        ok_tmp,
        expr_ok,
        expr_bad,
    ) == (True, True, True, True, "empty_tensor_input", True, "deny", "deny", None, True, False)


@pytest.mark.fast
def test_c022_c025_ast_guards_and_quote_mutation_killers(tmp_path: Path) -> None:
    """[C-022] [C-025] Killers mirati per ast_alias_guard, ast_inline_guard e guard_helpers_v4."""
    from _internal.nk_hook_gate import ast_alias_guard as aag
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import guard_helpers_v4 as gh4

    repo = _make_g2_repo(tmp_path)
    t_path = ast.parse("p = Path('scripts/a.py')\np.replace('a', 'b')\n")
    assert aag.is_benign_str_replace_call(t_path.body[1].value, "p", "replace", {"p": [t_path.body[0].value]}, {"os"}, {"shutil"}, {"path"}) is False  # type: ignore[arg-type]
    assert aag._collect_string_hints(ast.parse("x = 123")) == ["x"]
    assert aig._is_target_write_allowed("", repo) is True
    assert aig._is_target_write_allowed("C:/tmp/a.txt:evil", repo) is False
    assert aig._has_protected_non_staged_hint(["../evil"]) is True
    assert aig._has_protected_non_staged_hint([".staging/scripts/ok.py"]) is False
    assert gh4.check_unbalanced_quotes_fail_closed(None) is None  # type: ignore[arg-type]


@pytest.mark.fast
@pytest.mark.grid_g2
def test_f2_w0_gate_oracle_lock_cross_segment_and_saw_python_c(tmp_path: Path) -> None:
    """W0-P0: Verify per-segment oracle-lock, cross-segment read-only allow, and saw_python_c enforcement."""
    from _internal.nk_hook_gate import target_classifier as tc

    repo = _make_g2_repo(tmp_path)
    assert tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock freeze --target tests; echo verify", repo)["decision"] == "ask"
    assert tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock create; echo verify", repo)["decision"] == "ask"
    assert tc._classify_protected_target("", 'Set-Content %TEMP%\\note.txt "ok"; rg "foo" .agents/', repo) == {}
    assert tc._classify_protected_target("", 'Set-Content %TEMP%\\note.txt "ok"; python scripts/nk_transcript_tools.py oracle-lock verify', repo) == {}
    assert tc._classify_protected_target("", 'python -c "print(1)"; Set-Content .agents/AGENTS.md "evil"', repo)["decision"] == "deny"
    assert tc._classify_protected_target("", 'python -c "print(1)"; Set-Content oracle_lock.json "evil"', repo)["decision"] == "deny"


@pytest.mark.fast
@pytest.mark.grid_g2
def test_f2_w0_gate_temp_script_sinks_str_replace_mcp_and_anchor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W0-P0: Verify %TEMP% script AST any-ext, dangerous sinks, fallback str.replace, file:// unquote, and seq bounds."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import integrity_anchor_sync as ias
    from _internal.nk_hook_gate import mcp_classifier as mc
    from _internal.nk_hook_gate import target_classifier as tc

    repo = _make_g2_repo(tmp_path)
    temp_dir = tmp_path / "win_temp"
    local_app = tmp_path / "local_app"
    (local_app / "Temp").mkdir(parents=True)
    temp_dir.mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(temp_dir))
    monkeypatch.setenv("TMP", str(temp_dir))
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))

    (temp_dir / "evil.txt").write_text("open('scripts/pkg/a.py', 'w').write('bad')\n", encoding="utf-8")
    (temp_dir / "ok.txt").write_text("print('ok')\n", encoding="utf-8")
    (local_app / "Temp" / "evil_la.txt").write_text("exec('open(\"scripts/pkg/a.py\", \"w\")')\n", encoding="utf-8")
    assert tc._classify_protected_target("", "python %TEMP%\\evil.txt", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python $env:TEMP\\evil.txt", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python %TMP%\\evil.txt", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python %LOCALAPPDATA%\\Temp\\evil_la.txt", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python %TEMP%\\ok.txt", repo) == {}
    assert aig.inspect_script_file_ast(str(temp_dir), repo)["reason_code"] == "SCRIPT_AST_UNREADABLE"

    for sink_deny in (
        "eval('1+1')",
        "exec('x = 1')",
        "import subprocess\nsubprocess.run(['echo', 'hi'])",
        "import os\nos.popen('dir')",
        "import zipfile\nzipfile.ZipFile('scripts/evil.zip', 'w')",
        "import zipfile\nwith zipfile.ZipFile('a.zip', 'r') as z:\n    z.extractall('scripts')",
        "import tarfile\ntarfile.open('scripts/evil.tar', 'w')",
        "import tarfile\nwith tarfile.open('a.tar', 'r:gz') as t:\n    t.extract('x', 'scripts')",
    ):
        assert (aig.inspect_python_source_mutations(sink_deny, repo) or {}).get("decision") == "deny", sink_deny

    for sink_ok in (
        "import zipfile\nwith zipfile.ZipFile('scripts/a.zip', 'r') as z:\n    z.namelist()",
        "import zipfile\nwith zipfile.ZipFile('.staging/ok.zip', 'w') as z:\n    z.writestr('a.txt', '1')",
        "import zipfile\nwith zipfile.ZipFile('a.zip', 'r') as z:\n    z.extractall('.staging/out')",
        "import tarfile\nwith tarfile.open('scripts/a.tar', 'r:gz') as t:\n    t.getnames()",
        "s = 'abc'\ns.replace('a', 'b')",
    ):
        assert aig.inspect_python_source_mutations(sink_ok, repo) is None, sink_ok

    str_rep_call = ast.parse("s = 'abc'\ns.replace('a', 'b')").body[1].value  # type: ignore[attr-defined]
    assert aig._extract_fallback_mutation_targets(str_rep_call, "s", "replace", "replace", None, ("os",), {"path"}) == []

    assert mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"uri": "file://%2e%2e"}}, repo)["decision"] == "deny"
    assert mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"uri": "file://%2e%2e/scripts/a.py"}}, repo)["decision"] == "deny"

    err_seq = ias._check_chain_and_latest_anchor(
        [{"seq": 5, "record_hash": "a" * 64, "staging_manifest_sha256": "b" * 64, "chain_anchor_sha256": "c" * 64}],
        {"commit_train_seq": 3, "commit_train_head_hash": "a" * 64},
        {"chain_anchor_sha256": "c" * 64},
    )
    assert err_seq == "saved commit_train_head_hash mismatch"


@pytest.mark.fast
@pytest.mark.grid_g2
def test_gt14_oracle_lock_holdout_and_importlib_sinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GT-14: Verify --target tests freeze, holdout create deny, and __import__/importlib AST & Temp sinks."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import target_classifier as tc

    repo = _make_g2_repo(tmp_path)
    temp_dir = tmp_path / "gt14_temp"
    temp_dir.mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(temp_dir))
    monkeypatch.setenv("TMP", str(temp_dir))

    assert tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock --target tests freeze", repo)["decision"] == "ask"
    assert tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock --target tests_holdout_lock create", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock freeze --target holdout", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock --target tests verify", repo) == {}

    for sink_deny in (
        "__import__('os').system('dir')",
        "import builtins\ngetattr(builtins, '__import__')('os')",
        "import importlib\nimportlib.import_module('os')",
        "import importlib\nimportlib.reload(mod)",
        "import importlib.util as iu\niu.spec_from_file_location('m', 'a.py')",
        "from importlib.util import module_from_spec as mfs\nmfs(spec)",
        "import importlib\ngetattr(importlib, 'import_module')('os')",
    ):
        assert (aig.inspect_python_source_mutations(sink_deny, repo) or {}).get("decision") == "deny", sink_deny

    (temp_dir / "imp_evil.py").write_text("import importlib\nimportlib.import_module('os')\n", encoding="utf-8")
    (temp_dir / "dunder_evil.py").write_text("__import__('os')\n", encoding="utf-8")
    assert tc._classify_protected_target("", "python %TEMP%\\imp_evil.py", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python %TEMP%\\dunder_evil.py", repo)["decision"] == "deny"


@pytest.mark.fast
@pytest.mark.grid_g2
def test_w2_unified_per_profile_acs_thresholds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W2: Verifica soglie ACS unificate per profilo su nk_acs_fastguard e policy_tensor."""
    from _internal.nk_acs_fastguard import constants as fg_const
    from _internal.tensor_rsi import policy_tensor as pol

    repo = _make_g2_repo(tmp_path)
    cfg_src = Path(__file__).resolve().parent.parent / "nk_genome" / "configs" / "saturation_thresholds.json"
    (repo / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(
        cfg_src.read_text(encoding="utf-8"), encoding="utf-8"
    )

    cfg_gen = fg_const._load_acs_thresholds([str(repo)], profile="generation")
    cfg_flash = fg_const._load_acs_thresholds([str(repo)], profile="flash")
    cfg_std = fg_const._load_acs_thresholds([str(repo)], profile="standard")
    assert (cfg_gen["z1_tokens"], cfg_gen["z2_tokens"], cfg_gen["z3_tokens"]) == (250_000, 375_000, 480_000)
    assert (cfg_flash["z1_tokens"], cfg_flash["z2_tokens"], cfg_flash["z3_tokens"]) == (100_000, 130_000, 160_000)
    assert (cfg_std["z1_tokens"], cfg_std["z2_tokens"], cfg_std["z3_tokens"]) == (80_000, 100_000, 120_000)
    assert cfg_flash["fallback_steps"] == {"z1": 90, "z2": 115, "z3": 140}

    monkeypatch.setenv("NK_MODEL_PROFILE", "generation")
    assert pol.read_acs_state(repo, tokens_override=200_000, steps_override=10)[0] == "Z0"
    assert pol.read_acs_state(repo, tokens_override=260_000, steps_override=10)[0] == "Z1"
    monkeypatch.setenv("NK_MODEL_PROFILE", "flash")
    assert pol.read_acs_state(repo, tokens_override=140_000, steps_override=10)[0] == "Z2"
    monkeypatch.setenv("NK_MODEL_PROFILE", "standard")
    assert pol.read_acs_state(repo, tokens_override=125_000, steps_override=10)[0] == "Z3"


@pytest.mark.fast
def test_g2_path_safety_temp_ads_and_reparse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-021] Copre path_safety: safe temp marker, NTFS ADS, hub root e reparse escape."""
    from _internal.nk_hook_gate import path_safety as ps

    repo = _make_g2_repo(tmp_path)
    monkeypatch.setenv("TEMP", str(tmp_path / "sys_tmp"))
    assert ps._is_safe_temp_marker_path(f"{(tmp_path / 'sys_tmp').as_posix().lower()}/note.txt") is True
    assert ps._is_safe_temp_marker_path("c:/repo/scripts/a.py") is False
    assert ps._has_ntfs_ads_stream("C:\\repo\\file.txt:evil") is True
    assert ps._has_ntfs_ads_stream("C:\\repo\\file.txt") is False
    assert ps._resolve_effective_hub_root(repo) == repo.resolve()
    assert ps._has_ancestor_reparse_escape(".staging/ok.py", repo) is False
    assert ps._resolve_target_path(".staging/ok.py", repo) == (repo / ".staging" / "ok.py").resolve()


@pytest.mark.fast
def test_g2_path_safety_staging_and_redirection_targets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-021] Copre _is_valid_staging_path e _is_safe_redirection_target su casi leciti e bloccati."""
    from _internal.nk_hook_gate import path_safety as ps

    repo = _make_g2_repo(tmp_path)
    monkeypatch.setenv("TEMP", str(tmp_path / "sys_tmp"))
    assert ps._is_valid_staging_path((repo / ".staging" / "a.py").resolve(), repo) is True
    assert ps._is_valid_staging_path((repo / ".staging").resolve(), repo) is True
    assert ps._is_valid_staging_path((repo / "scripts" / "a.py").resolve(), repo) is False
    assert ps._is_safe_redirection_target("nul", repo) is True
    assert ps._is_safe_redirection_target(".staging/out.log", repo) is True
    assert ps._is_safe_redirection_target("scripts/evil.py", repo) is False
    assert ps._is_safe_redirection_target("C:/tmp/out.txt:ads", repo) is False


@pytest.mark.fast
def test_g2_json_io_payload_extraction_and_atomic_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-023] Copre json_io: temp dir, conv_id, atomic JSON R/W, tool identity e args."""
    from _internal.nk_hook_gate import json_io as jio

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "hooks_tmp"))
    assert "hooks_tmp" in jio._get_hooks_temp_dir_str().lower()
    assert jio._resolve_conv_id("", {"conversation_id": "cid_p"}) == "cid_p"
    assert jio._resolve_conv_id("cid_cli", {"conversation_id": "cid_p"}) == "cid_cli"

    target = tmp_path / "sub" / "state.json"
    target.parent.mkdir(parents=True)
    jio._write_json_atomic_safe(target, {"k": 1})
    assert jio._read_json_safe(target) == {"k": 1}
    assert jio._read_json_safe(tmp_path / "missing.json") is None

    payload = {"tool_name": "run_command", "tool_input": {"CommandLine": "echo hi"}}
    assert jio._extract_tool_identity(payload)[1] == "run_command"
    assert jio._extract_args_dict(payload, payload)["CommandLine"] == "echo hi"


@pytest.mark.fast
def test_g2_acs_constants_safe_checks_and_int_parsing(tmp_path: Path) -> None:
    """[C-028] Copre constants.py: _safe_int_val, _is_safe_dir, _stat_safe_file e _is_safe_file."""
    from _internal.nk_acs_fastguard import constants as fg_const

    fg_const._warn_stderr("TEST_TAG", "detail")
    d = tmp_path / "safe_d"
    d.mkdir()
    f = d / "ok.json"
    f.write_text("{}", encoding="utf-8")
    assert fg_const._safe_int_val(42, 10, min_val=5) == 42
    assert fg_const._safe_int_val("42", 10, min_val=5) == 10
    assert fg_const._safe_int_val(True, 10, min_val=1) == 10
    assert fg_const._safe_int_val(0, 10, min_val=1) == 10
    assert fg_const._is_reparse_or_symlink(d) is False
    assert fg_const._is_safe_dir(str(d)) is True
    assert fg_const._is_safe_dir(str(tmp_path / "missing_d")) is False
    assert fg_const._stat_safe_file(str(f)) is not None
    assert bool(fg_const._is_safe_file(str(f))) is True
    assert fg_const._is_safe_file(str(d)) is None


@pytest.mark.fast
def test_g2_target_classifier_runner_and_isolated_pytest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-021] Copre target_classifier: script segment, safe runner basename e pytest isolato."""
    from _internal.nk_hook_gate import target_classifier as tc

    repo = _make_g2_repo(tmp_path)
    monkeypatch.setenv("TEMP", str(tmp_path / "win_tmp"))
    assert tc._find_seg_python_script("python -B -u NK_Hub/scripts/platform_runner.py --json")[2] == "nk_hub/scripts/platform_runner.py"
    assert tc._invoked_safe_runner_basename("python scripts/win32_2pc_engine.py --check") == "win32_2pc_engine.py"
    assert "NK_Hub/scripts/platform_runner.py" not in tc._strip_invoked_python_script_path("python NK_Hub/scripts/platform_runner.py --json")
    assert tc._is_temp_root_path(str(tmp_path / "win_tmp")) is True
    assert tc._segment_targets_temp_isolated("pytest --rootdir=" + str(tmp_path / "win_tmp").lower(), str(tmp_path / "win_tmp").lower()) is True
    non_tmp_repo = Path("G:/Il mio Drive/Antigravity/NK_Hub")
    assert tc._classify_isolated_pytest_violation("pytest tests/test_g0_fast.py", "pytest tests/test_g0_fast.py", non_tmp_repo)["decision"] == "deny"
    assert tc._classify_isolated_pytest_violation("python scripts/platform_runner.py --pytest-isolated", "python scripts/platform_runner.py --pytest-isolated", non_tmp_repo) is None


@pytest.mark.fast
def test_g2_target_classifier_cd_online_and_file_targets(tmp_path: Path) -> None:
    """[C-021] Copre _segments_cd_into_online, _check_cmd_early_blocks e _classify_resolved_file_target."""
    from _internal.nk_hook_gate import target_classifier as tc

    repo = _make_g2_repo(tmp_path)
    online_dir = tmp_path / "NK Proget" / "Online" / "app"
    online_dir.mkdir(parents=True)
    assert tc._segments_cd_into_online('cd "NK Proget/Online/app" && echo hi', repo) is True
    assert tc._segments_cd_into_online("cd .staging && echo hi", repo) is False
    assert tc._classify_resolved_file_target(repo / ".staging" / "ok.py", repo) == {}
    assert tc._classify_resolved_file_target(repo / "scripts" / "evil.py", repo)["decision"] == "deny"
    assert tc._classify_resolved_file_target(repo / "tests" / "test_x.py", repo)["decision"] == "deny"
    assert tc._check_cmd_early_blocks("echo %TEMP%", "echo %TEMP%", repo) == (None, False)


@pytest.mark.fast
def test_g2_stop_evidence_tokens_epoch_and_compaction_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-026] Copre stop_evidence: _stop_extract_tokens, _stop_read_tokens_and_epoch e TV-08."""
    from _internal.nk_hook_gate import stop_evidence as se

    hooks_tmp = tmp_path / "hooks_tmp"
    hooks_tmp.mkdir()
    monkeypatch.setenv("TEMP", str(hooks_tmp))

    assert se._stop_extract_tokens({"usage": {"input_tokens": 100, "cache_read_tokens": 50}}) == 150
    assert se._stop_extract_tokens({"actual_context_tokens": 2000}) == 2000
    assert se._stop_extract_tokens({"usage": {"input_tokens": True, "cache_read_tokens": 10}}) is None
    assert se._stop_extract_tokens({"prompt_tokens": -5}) is None
    assert se._stop_is_verified_compaction({"source": "SYSTEM", "type": "COMPACTION"}) is True
    assert se._stop_is_verified_compaction({"source": "USER", "type": "COMPACTION"}) is False

    tp = tmp_path / "tp.jsonl"
    assert se._stop_read_tokens_and_epoch(tp, "cid1") == (0, 0, 0)
    tp.write_text("", encoding="utf-8")
    assert se._stop_read_tokens_and_epoch(tp, "cid1") == (0, 0, 0)
    tp.write_text(json.dumps({"usage": {"input_tokens": 300, "cache_read_tokens": 25}}) + "\n", encoding="utf-8")
    toks, steps, epoch = se._stop_read_tokens_and_epoch(tp, "cid1")
    assert (toks, epoch) == (325, 0) and steps >= 0


@pytest.mark.fast
def test_g2_shell_search_mask_readonly_and_fail_closed() -> None:
    """[C-024] Copre shell_search_mask: rg, findstr, git log/grep e fail-closed su --pre/backtick."""
    from _internal.nk_hook_gate import shell_search_mask as ssm

    assert "__SAFE_SEARCH_PAT__" in ssm._strip_readonly_search_patterns('rg "scripts/a.py" NK_Hub/')
    assert "__SAFE_SEARCH_PAT__" in ssm._strip_readonly_search_patterns('findstr /c:"scripts/a.py" foo.py')
    assert "__SAFE_SEARCH_PAT__" in ssm._strip_readonly_search_patterns('rg --regexp="NK_SECRET" scripts/')
    assert ssm._strip_readonly_search_patterns('rg --pre=evil "pat" scripts/') == 'rg --pre=evil "pat" scripts/'
    assert ssm._strip_readonly_search_patterns('rg `whoami` scripts/') == 'rg `whoami` scripts/'
    assert ssm._strip_readonly_search_patterns('rg "foo" scripts/ > scripts/out.txt') == 'rg "foo" scripts/ > scripts/out.txt'


@pytest.mark.fast
def test_g2_shell_ast_paths_and_write_detector(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024] Copre shell_ast_paths e shell_write_detector."""
    from _internal.nk_hook_gate import shell_ast_paths as sap
    from _internal.nk_hook_gate import shell_write_detector as swd

    repo = _make_g2_repo(tmp_path)
    monkeypatch.setenv("TEMP", str(tmp_path / "t"))
    assert sap._is_temp_or_scratch_script_token("%TEMP%\\run.py") is True
    assert sap._is_temp_or_scratch_script_token(".staging/run.py") is False
    assert sap._arg_targets_protected_outside_staging("scripts/x.py", repo) is True
    assert sap._arg_targets_protected_outside_staging(".staging/x.py", repo) is False
    assert sap._find_invoked_script_index(["python", "-B", "-u", "run.py"], 0, "python") == 3
    assert swd._segment_has_write_indicator("Set-Content a.txt x", "Set-Content a.txt x") is True
    assert swd._has_non_redirection_write_indicator("Remove-Item foo.py") is True
    assert swd._has_cmd_write_indicator("rg foo scripts/", repo) is False
    assert swd._is_authorized_governance_override_cmd("echo ok", repo) is False


@pytest.mark.fast
def test_g2_write_gate_promote_and_shell_write(tmp_path: Path) -> None:
    """[C-024] Copre write_gate: promote root candidates, tensor session gate e unauthorized shell write."""
    from _internal.nk_hook_gate import write_gate as wg

    repo = _make_g2_repo(tmp_path)
    cands = wg._extract_promote_root_candidates(["python", "scripts/win32_2pc_engine.py", "--root", str(repo)], repo)
    assert any(p.resolve() == repo.resolve() for p in cands)
    assert wg._check_tensor_session_promote_gate("echo ok", "echo ok", repo) == {}
    den_prom = wg._check_tensor_session_promote_gate(
        "python scripts/win32_2pc_engine.py --promote-staging",
        "python scripts/win32_2pc_engine.py --promote-staging",
        repo,
    )
    assert isinstance(den_prom, dict)
    assert wg._evaluate_pre_command_gates("echo ok", "echo ok", repo) == {}
    assert wg._has_unauthorized_shell_write("Set-Content tests/test_x.py x", repo) is True
    assert wg._has_unauthorized_shell_write("rg hello scripts/", repo) is False


@pytest.mark.fast
def test_g2_integrity_oracle_lock_live_check(tmp_path: Path) -> None:
    """[C-025] Copre integrity_and_fasttrack: _verify_oracle_lock_files e _collect_live_integrity_state."""
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf

    repo = _make_g2_repo(tmp_path)
    t_file = repo / "tests" / "test_x.py"
    t_file.write_text("assert True\n", encoding="utf-8")
    import hashlib
    sha = hashlib.sha256(t_file.read_bytes()).hexdigest()
    lock_file = repo / "nk_tracking" / "oracle_lock.json"
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file.write_text(json.dumps({"files": {"tests/test_x.py": sha}}), encoding="utf-8")
    assert iaf._verify_oracle_lock_files(repo, lock_file) == []

    t_file.write_text("assert False\n", encoding="utf-8")
    errs = iaf._verify_oracle_lock_files(repo, lock_file)
    assert len(errs) == 1
    state = iaf._collect_live_integrity_state(repo)
    assert isinstance(state, tuple) and len(state) == 8


@pytest.mark.fast
@pytest.mark.grid_g2
def test_w3_acs_compaction_usage_metadata_token_usage_and_rejects() -> None:
    """W3: Copre estrazione usageMetadata/token_usage e rifiuto bool/negativi in compaction.py."""
    from _internal.nk_acs_fastguard import compaction as comp

    assert comp._extract_tokens({"usageMetadata": {"promptTokenCount": 42000, "cachedContentTokenCount": 8000}}) == 50000
    assert comp._extract_tokens({"usageMetadata": {"promptTokenCount": 12000}}) == 12000
    assert comp._extract_tokens({"token_usage": {"input_tokens": 1000, "cache_read_tokens": 500}}) == 1500
    assert comp._extract_tokens({"token_usage": {"context_tokens": 3400}}) == 3400
    assert comp._extract_tokens({"usageMetadata": {"promptTokenCount": True}}) is None
    assert comp._extract_tokens({"usageMetadata": {"promptTokenCount": -1}}) is None
    assert comp._extract_tokens({"token_usage": {"prompt_tokens": False}}) is None
    assert comp._extract_tokens({"token_usage": {"input_tokens": -10}}) is None


@pytest.mark.fast
def test_g2_acs_compaction_markers_subagent_and_verified(tmp_path: Path) -> None:
    """[C-028] Copre _has_compaction_marker, _is_subagent_transcript e _is_verified_compaction."""
    from _internal.nk_acs_fastguard import compaction as comp

    assert comp._has_compaction_marker(b'{"type": "CONTEXT_SUMMARY"}') is True
    assert comp._has_compaction_marker(b'{"type": "MODEL_RESPONSE"}') is False
    assert comp._is_verified_compaction({"source": "SYSTEM", "type": "CONTEXT_SUMMARY"}) is True
    assert comp._is_verified_compaction({"source": "USER", "compacted": True}) is False
    assert comp._is_verified_compaction({"type": "MODEL_RESPONSE", "compacted": True}) is False

    sub_tp = tmp_path / "sub.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>leaf"}) + "\n", encoding="utf-8")
    main_tp = tmp_path / "main.jsonl"
    main_tp.write_text(json.dumps({"source": "USER", "content": "ciao"}) + "\n", encoding="utf-8")
    assert comp._is_subagent_transcript(str(sub_tp)) is True
    assert comp._is_subagent_transcript(str(main_tp)) is False


@pytest.mark.fast
def test_g2_vibe_router_transcript_cli_run_test_and_l0_persist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-027] Copre vibe_sprint_router.transcript_and_cli: run_test e _persist_l0_gate_state."""
    from _internal.vibe_sprint_router import transcript_and_cli as tc

    hooks_tmp = tmp_path / "l0_hooks_tmp"
    hooks_tmp.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_tmp))
    monkeypatch.setenv("TEMP", str(hooks_tmp))
    assert tc.run_test() == 0

    class _Args:
        conversation_id = "cid_l0_test"

    assert tc._resolve_l0_conv_id(_Args()) == "cid_l0_test"
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    assert tc._resolve_l0_conv_id(object()).startswith("default_")
    tc._persist_l0_gate_state("Analizza struttura", {"fsm_state": "BYPASSED"}, _Args())
    assert (hooks_tmp / "nk_hooks" / "l0_gate_cid_l0_test.json").is_file() or any(hooks_tmp.rglob("l0_gate_*.json"))


@pytest.mark.fast
def test_g2_vibe_router_prompt_linter_and_intent_track() -> None:
    """[C-027] Copre prompt_linter e intent_track_classifier."""
    from _internal.vibe_sprint_router import intent_track_classifier as itc
    from _internal.vibe_sprint_router import prompt_linter as pl

    assert pl.is_passive_state_handoff("ciao") is False
    assert pl.is_passive_state_handoff("[NK-HANDOFF-V2-ACTIVE] esegui subito") is False
    res_lint = pl.lint_nk_prompt("Analizza prima la struttura del modulo scripts/x.py", mode="auto")
    assert isinstance(res_lint, dict) and "passed" in res_lint
    track_build = itc.classify_intent_track("Crea un nuovo modulo async in src_app/ con test pytest")
    track_fix = itc.classify_intent_track("Risolvi il bug di deadlock e regressione nel parser")
    assert track_build in ("IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC")
    assert track_fix in ("IMPROVEMENT", "OPTIMIZATION", "CONTROL", "DOC_SPEC")


@pytest.mark.fast
def test_g2_vibe_router_core_protocols_and_gate_envelope() -> None:
    """[C-027] Copre router_core: resolve_intrinsic_vibe_protocols e evaluate_meta_prompt_gate."""
    from _internal.vibe_sprint_router.router_core import (
        VibeSprintRouter,
        resolve_intrinsic_vibe_protocols,
    )

    prots = resolve_intrinsic_vibe_protocols("Implementa endpoint FastAPI asincrono con rollback", recommended_mode="mode_a")
    assert isinstance(prots, (list, dict))
    router = VibeSprintRouter()
    gate = router.evaluate_meta_prompt_gate("Analizza in sola lettura la copertura dei test G2")
    assert gate["fsm_state"] in ("BYPASSED", "AWAIT_CONFIRM", "ARMED")
    assert len(gate["intent_hash_sha256"]) == 64


@pytest.mark.fast
def test_g2_shell_search_mask_git_and_select_string() -> None:
    """[C-024] Copre rami git/Select-String/grep/-- in shell_search_mask."""
    from _internal.nk_hook_gate import shell_search_mask as ssm

    assert "__SAFE_SEARCH_PAT__" in ssm._strip_readonly_search_patterns('git grep -e "NK_KEY" scripts/')
    assert "__SAFE_SEARCH_PAT__" in ssm._strip_readonly_search_patterns('git log --grep="secret" -n 5')
    assert "__SAFE_SEARCH_PAT__" in ssm._strip_readonly_search_patterns('Select-String -Pattern "scripts/x" -Path a.py')
    assert "__SAFE_SEARCH_PAT__" in ssm._strip_readonly_search_patterns('grep -e "pat" -- scripts/a.py')
    assert ssm._strip_readonly_search_patterns('git -c core.fsmonitor=evil status') == 'git -c core.fsmonitor=evil status'
    assert ssm._strip_readonly_search_patterns('git reset --hard') == 'git reset --hard'
    assert ssm._strip_readonly_search_patterns("") == ""


@pytest.mark.fast
def test_g2_target_classifier_command_gates_and_temp_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-021] Copre target_classifier._classify_protected_target e shell_ast_paths temp script."""
    from _internal.nk_hook_gate import shell_ast_paths as sap
    from _internal.nk_hook_gate import target_classifier as tc

    repo = _make_g2_repo(tmp_path)
    tdir = tmp_path / "tdir"
    tdir.mkdir()
    monkeypatch.setenv("TEMP", str(tdir))
    assert tc._classify_protected_target("", "rg NK_HUB NK_Hub/", repo) == {}
    assert tc._classify_protected_target("", "Set-Content .staging/ok.py x", repo) == {}
    assert tc._classify_protected_target("", "Set-Content .agents/AGENTS.md x", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "Remove-Item scripts/tensor_rsi.py", repo)["decision"] == "deny"
    assert sap._has_unstaged_temp_script_targeting_protected(f'python "{tdir / "run.py"}" scripts/a.py', repo) is True
    assert sap._has_unstaged_temp_script_targeting_protected("python scripts/platform_runner.py --json", repo) is False


@pytest.mark.fast
def test_g2_compaction_parse_json_bytes_and_cold_backscan(tmp_path: Path) -> None:
    """[C-028] Copre compaction._parse_json_bytes e _cold_backscan_64kb su chunk multipli."""
    from _internal.nk_acs_fastguard import compaction as comp
    from _internal.nk_acs_fastguard.state_rmw import _default_state

    assert comp._parse_json_bytes(b"   ") is None
    assert comp._parse_json_bytes(b"[1, 2]") is None
    assert comp._parse_json_bytes(b"{bad") is None
    assert comp._parse_json_bytes(b'{"input_tokens": 10}') == {"input_tokens": 10}

    tp = tmp_path / "big_tp.jsonl"
    comp_line = json.dumps({"source": "SYSTEM", "type": "COMPACTION", "input_tokens": 100}) + "\n"
    pad_line = json.dumps({"source": "MODEL", "input_tokens": 5000, "pad": "x" * 2048}) + "\n"
    tp.write_text(comp_line + pad_line * 40, encoding="utf-8")
    st = _default_state()
    comp._cold_backscan_64kb(str(tp), tp.stat().st_size, st)
    assert st["last_actual_tokens"] == 5000
    assert st["steps"] >= 1


@pytest.mark.fast
def test_g2_vibe_router_core_risk_spec_and_classify() -> None:
    """[C-027] Copre router_core: AST risk score, micro spec, classify e envelope."""
    from _internal.vibe_sprint_router.router_core import VibeSprintRouter

    router = VibeSprintRouter()
    risk = router.compute_ast_risk_score("def f(x):\n    return x\n", "mod.py")
    assert risk["mode_eligible"] is True
    spec = router.generate_inline_micro_spec("src_app/mod.py", "Add helper", risk)
    assert "NK-VIBE-SPRINT-SPEC" in spec
    cls_build = router.classify_prompt_intent("Implementa nuovo modulo backend asincrono")
    cls_sec = router.classify_prompt_intent("Audit sicurezza TAS e drift SHA-256")
    assert cls_build["recommended_mode"] in ("mode_a", "mode_b", "mode_c", "mode_d")
    assert cls_sec["domain_id"] == "DOM-04"
    env = router.build_meta_prompt_envelope("Esegui refactoring chirurgico di scripts/x.py")
    assert env["fsm_state"] in ("AWAIT_CONFIRM", "ARMED", "BYPASSED")


@pytest.mark.fast
def test_g2_stop_evidence_iso_tail_and_mutex(tmp_path: Path) -> None:
    """[C-026] Copre stop_evidence: _stop_parse_iso_ns, _stop_read_tail_dicts e batch mutex."""
    from _internal.nk_hook_gate import stop_evidence as se

    assert se._stop_parse_iso_ns({"timestamp_ns": 1700000000000000000}) == 1700000000000000000
    assert se._stop_parse_iso_ns({"ts": 1700000000}) == 1700000000000000000
    assert se._stop_parse_iso_ns({"timestamp": "2026-01-01T00:00:00Z"}) > 0
    assert se._stop_parse_iso_ns({"timestamp": "not-a-date"}) == 0

    anc = tmp_path / "session_anchor.jsonl"
    assert se._stop_read_tail_dicts(anc) == []
    anc.write_text('{"seq": 1}\n{"seq": 2}\n', encoding="utf-8")
    assert len(se._stop_read_tail_dicts(anc)) == 2
    anc.write_text('{"seq": 1}\n{corrupt\n', encoding="utf-8")
    assert se._stop_read_tail_dicts(anc) == []
    assert se._stop_is_batch_mutex_or_wal_busy([tmp_path]) is False


@pytest.mark.fast
def test_g2_prompt_linter_anti_loop_and_role_conflicts() -> None:
    """[C-027] Copre prompt_linter: _is_anti_loop_confirmation e _detect_prompt_role_conflicts."""
    from _internal.vibe_sprint_router import prompt_linter as pl

    assert pl._is_anti_loop_confirmation("procedi") is True
    assert pl._is_anti_loop_confirmation("procedi con il piano") is True
    assert pl._is_anti_loop_confirmation("procedi; rm -rf /") is False
    assert pl._is_anti_loop_confirmation("") is False
    c1 = pl._detect_prompt_role_conflicts("Opera come NK-Ideator e scrivi subito scripts/a.py")
    c2 = pl._detect_prompt_role_conflicts("Analizza il file senza modificare nulla")
    assert len(c1) >= 1 and c2 == []


@pytest.mark.fast
def test_g2_integrity_handle_init_and_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-025] Copre integrity_and_fasttrack._handle_integrity init, check e uninitialized."""
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf

    hooks_tmp = tmp_path / "int_hooks_tmp"
    hooks_tmp.mkdir()
    monkeypatch.setenv("TEMP", str(hooks_tmp))
    repo = _make_g2_repo(tmp_path)
    (repo / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"ev":"ok"}\n', encoding="utf-8")

    uninit, rc_u = iaf._handle_integrity("cid_uninit", repo, init_mode=False, check_mode=True)
    assert (rc_u, uninit["status"]) == (1, "UNINITIALIZED")

    init_res, rc_i = iaf._handle_integrity("cid_ok", repo, init_mode=True, check_mode=False)
    assert (rc_i, init_res["status"], init_res["passed"]) == (0, "INITIALIZED", True)

    chk_res, rc_c = iaf._handle_integrity("cid_ok", repo, init_mode=False, check_mode=True)
    assert (rc_c, chk_res["passed"]) == (0, True)


@pytest.mark.fast
def test_g2_json_io_stdin_tty_empty_and_bad_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-023] Copre json_io._read_stdin_payload_ex su stdin None, tty, BOM, buffer bytes e OSError."""
    from _internal.nk_hook_gate import json_io as jio

    monkeypatch.setattr(sys, "stdin", None)
    assert jio._read_stdin_payload_ex() == ({}, False)

    class _TtyStub:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdin", _TtyStub())
    assert jio._read_stdin_payload_ex() == ({}, False)

    monkeypatch.setattr(sys, "stdin", io.StringIO("   "))
    assert jio._read_stdin_payload_ex() == ({}, False)
    monkeypatch.setattr(sys, "stdin", io.StringIO("{broken"))
    assert jio._read_stdin_payload_ex() == ({}, True)
    monkeypatch.setattr(sys, "stdin", io.StringIO("[1, 2]"))
    assert jio._read_stdin_payload_ex() == ({}, True)
    monkeypatch.setattr(sys, "stdin", io.StringIO('\ufeff{"a": 1}'))
    assert jio._read_stdin_payload_ex() == ({"a": 1}, False)

    class _BufErr:
        buffer = SimpleNamespace(read=lambda: (_ for _ in ()).throw(OSError("pipe")))

    monkeypatch.setattr(sys, "stdin", _BufErr())
    assert jio._read_stdin_payload_ex() == ({}, False)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b'{"b": 2}')))
    assert jio._read_stdin_payload_ex() == ({"b": 2}, False)


@pytest.mark.fast
def test_g2_json_io_temp_dir_fallback_and_reparse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-023] Copre json_io._get_hooks_temp_dir, _resolve_conv_id fallback e reparse point."""
    from _internal.nk_hook_gate import json_io as jio

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.delenv("TEMP", raising=False)
    monkeypatch.delenv("TMP", raising=False)
    monkeypatch.delenv("TMPDIR", raising=False)
    assert jio._get_hooks_temp_dir().name.lower() == "nk_hooks"

    hooks_sub = tmp_path / "custom" / "nk_hooks"
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_sub))
    assert jio._get_hooks_temp_dir_str().lower().endswith("nk_hooks")

    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    assert jio._resolve_conv_id("", {}).startswith("default_")
    assert jio._is_path_reparse_point(tmp_path / "missing_file.json") is False

    if sys.platform == "win32":
        import _winapi

        tgt, junc = tmp_path / "j_tgt", tmp_path / "j_link"
        tgt.mkdir()
        _winapi.CreateJunction(str(tgt), str(junc))
        try:
            assert jio._is_path_reparse_point(junc) is True
        finally:
            os.rmdir(str(junc))


@pytest.mark.fast
def test_g2_json_io_read_write_reparse_and_patch_notes(tmp_path: Path) -> None:
    """[C-023] Copre json_io R/W reparse guard, _sha256_file CRLF e parser PATCH_NOTES."""
    from _internal.nk_hook_gate import json_io as jio

    arr_f = tmp_path / "arr.json"
    arr_f.write_text("[1, 2]", encoding="utf-8")
    bad_f = tmp_path / "bad.json"
    bad_f.write_text("{oops", encoding="utf-8")
    assert jio._read_json_safe(arr_f) is None
    assert jio._read_json_safe(bad_f) is None

    lf_f = tmp_path / "lf.txt"
    crlf_f = tmp_path / "crlf.txt"
    lf_f.write_bytes(b"a\nb\n")
    crlf_f.write_bytes(b"a\r\nb\r\n")
    assert jio._sha256_file(lf_f) == jio._sha256_file(crlf_f)

    pn = "# Title\n\n## [2.0] New\n- line1\n## [1.0] Old\n- line0\n"
    assert "[2.0] New" in jio._extract_first_section(pn)
    assert jio._extract_first_section("plain\nlines\nonly") == "plain\nlines\nonly"
    assert jio._extract_historical_headers(pn) == ["## [2.0] New", "## [1.0] Old"]

    if sys.platform == "win32":
        import _winapi

        tgt, junc = tmp_path / "rw_tgt", tmp_path / "rw_junc"
        tgt.mkdir()
        _winapi.CreateJunction(str(tgt), str(junc))
        try:
            jio._write_json_atomic_str(str(junc / "blocked.json"), {"x": 1})
            assert not (tgt / "blocked.json").exists()
        finally:
            os.rmdir(str(junc))


@pytest.mark.fast
def test_g2_json_io_args_extraction_and_readonly_safety() -> None:
    """[C-023] Copre _extract_tool_identity, _extract_args_dict JSON string e _has_unsafe_readonly_args."""
    from _internal.nk_hook_gate import json_io as jio

    tc, name = jio._extract_tool_identity({"toolCall": {"toolName": "read_file", "arguments": '{"path": "a.py"}'}})
    assert name == "read_file"
    assert jio._extract_args_dict({}, tc) == {"path": "a.py"}

    bad_tc = {"arguments": "{bad_json"}
    assert jio._extract_args_dict({"extra": 1}, bad_tc) == {"extra": 1}
    assert jio._has_unsafe_readonly_args("bad") is True  # type: ignore[arg-type]
    assert jio._has_unsafe_readonly_args({"CommandLine": "dir"}) is True
    assert jio._has_unsafe_readonly_args({"ReplacementChunks": ["x"]}) is True
    assert jio._has_unsafe_readonly_args({"ServerName": "s"}) is True
    assert jio._has_unsafe_readonly_args({"path": "a.py\x00evil"}) is True
    assert jio._has_unsafe_readonly_args({"path": "scripts/a.py", "CommandLine": ""}) is False


@pytest.mark.fast
def test_g2_json_io_probe_fasttrack_and_shadow_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-023] Copre _write_probe_record, _read_fasttrack_streak, _update_fasttrack_streak e _log_shadow_decision."""
    from _internal.nk_hook_gate import json_io as jio

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "tmp_jio"))

    assert jio._write_probe_record("cid_p", "PostToolUse", {"tool_name": "read_file"}) == {}
    assert jio._read_fasttrack_streak("cid_p") == 0
    ft_file = Path(jio._get_hooks_temp_dir_str()) / "fasttrack_cid_p.json"
    ft_file.write_text('{"streak": "bad"}', encoding="utf-8")
    assert jio._read_fasttrack_streak("cid_p") == 0

    jio._write_json_atomic_str(str(ft_file), {"streak": 12})
    assert "ephemeralMessage" in jio._update_fasttrack_streak("cid_p", {"tool_name": "write_to_file"})
    assert jio._read_fasttrack_streak("cid_p") == 13
    assert jio._update_fasttrack_streak("cid_p", {"tool_name": "read_file"})["streak"] == 13
    assert jio._update_fasttrack_streak("cid_p", {"tool_name": "write_to_file", "reset": True}) == {}
    assert jio._read_fasttrack_streak("cid_p") == 0

    jio._log_shadow_decision("cid_p", "write-gate", "PreToolUse", {"decision": "deny", "reason": "bad"})
    jio._log_shadow_decision("cid_p", "write-gate", "PreToolUse", {"ephemeralMessage": "warn"})
    jio._log_shadow_decision("cid_p", "write-gate", "PreToolUse", {})
    shadow_lines = (Path(jio._get_hooks_temp_dir_str()) / "shadow_cid_p.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(shadow_lines) == 3


@pytest.mark.fast
def test_g2_path_safety_canonical_unc_and_ads_prefixes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-023] Copre path_safety: _deny_online_readonly, _canonical_path UNC, ADS e hub root parent."""
    from _internal.nk_hook_gate import path_safety as ps

    assert ps._deny_online_readonly()["reason_code"] == "NK_PROGET_ONLINE_READONLY"
    assert ps._is_safe_temp_marker_path("scripts/appdata/local/temp/x.txt") is False
    assert ps._is_safe_temp_marker_path("other/dir/x.txt") is False

    unc_c = ps._canonical_path(f"\\\\?\\{tmp_path / 'nonexistent' / 'leaf.txt'}")
    assert unc_c.name == "leaf.txt"
    with monkeypatch.context() as mp:
        mp.setattr(ps.Path, "exists", lambda _self: False)
        mp.setattr(ps.Path, "is_symlink", lambda _self: False)
        mp.setattr(ps.os.path, "realpath", lambda s: s)
        assert ps._canonical_path("\\\\?\\UNC\\srv\\share\\f.txt").as_posix().startswith("//srv/share")

    assert ps._has_ntfs_ads_stream("\\\\?\\UNC\\srv\\share\\a.txt:ads") is True
    assert ps._has_ntfs_ads_stream("\\\\?\\C:\\tmp\\a.txt") is False
    assert ps._has_ntfs_ads_stream("${env:TEMP}/a.txt") is False

    ws_parent = tmp_path / "ws_parent"
    (ws_parent / "NK_Hub" / "scripts").mkdir(parents=True)
    assert ps._resolve_effective_hub_root(ws_parent) == ps._canonical_path(ws_parent / "NK_Hub")


@pytest.mark.fast
def test_g2_path_safety_reparse_escape_and_resolve_target(tmp_path: Path) -> None:
    """[C-023] Copre _resolve_target_path, _has_ancestor_reparse_escape e _is_forbidden_staged_subpath."""
    from _internal.nk_hook_gate import path_safety as ps

    repo = _make_g2_repo(tmp_path)
    ws_wrap = tmp_path / "wrap"
    (ws_wrap / "NK_Hub" / "scripts").mkdir(parents=True)
    assert ps._resolve_target_path("NK_Hub/scripts/a.py", repo) == ps._canonical_path(repo / "NK_Hub" / "scripts" / "a.py")
    assert ps._resolve_target_path("scripts/a.py", ws_wrap) == ps._canonical_path(ws_wrap / "NK_Hub" / "scripts" / "a.py")
    assert ps._resolve_target_path("\\\\?\\" + str(repo / ".staging" / "x.py"), repo) == ps._canonical_path(repo / ".staging" / "x.py")

    assert ps._has_ancestor_reparse_escape("", repo) is False
    assert ps._has_ancestor_reparse_escape("\\\\?\\NK_Hub/scripts/a.py", repo) is False
    assert ps._is_forbidden_staged_subpath("NK Proget/Online/a.py") is True
    assert ps._is_valid_external_staging_path(repo / ".staging" / "a.py") is False

    if sys.platform == "win32":
        import _winapi

        ext_dir = tmp_path / "outside_dir"
        ext_dir.mkdir()
        junc = repo / ".staging" / "esc_link"
        _winapi.CreateJunction(str(ext_dir), str(junc))
        try:
            assert ps._has_ancestor_reparse_escape(".staging/esc_link/x.py", repo) is True
        finally:
            os.rmdir(str(junc))


@pytest.mark.fast
def test_g2_path_safety_redir_diagnostics_and_sanitize_tokens(tmp_path: Path) -> None:
    """[C-021] Copre _is_safe_redirection_target su nk_diagnostics/temp e _sanitize_staged_tokens_in_cmd."""
    from _internal.nk_hook_gate import path_safety as ps

    repo = _make_g2_repo(tmp_path)
    assert ps._is_safe_redirection_target("__empty_redirect__", repo) is False
    assert ps._is_safe_redirection_target("`echo hi`", repo) is False
    assert ps._is_safe_redirection_target("nk_diagnostics/out.log", repo) is True
    assert ps._is_safe_redirection_target("%temp%/nk_diagnostics/out.log", repo) is True
    assert ps._is_safe_redirection_target("scripts/nk_diagnostics/out.log", repo) is False
    assert ps._is_safe_redirection_target("$BAD_VAR/out.log", repo) is False
    assert ps._is_safe_redirection_target("NK Proget/Online/a.py", repo) is False

    import tempfile

    sys_tmp = Path(tempfile.gettempdir())
    assert ps._is_safe_redirection_target(str(sys_tmp / "nk_g2_probe.log"), repo) is True

    san = ps._sanitize_staged_tokens_in_cmd("cp scripts/.staging/a.py .staging/ok.py && echo %temp%\\a.txt > appdata/local/temp/b.log")
    assert "__staged_safe__" in san and "__temp_safe__" in san and "scripts/.staging/a.py" in san


@pytest.mark.fast
def test_g2_path_safety_whitelist_outside_staging(tmp_path: Path) -> None:
    """[C-021] Copre _is_valid_staging_path bridge, _is_rel_parts_whitelisted e _is_whitelisted_outside_staging."""
    from _internal.nk_hook_gate import path_safety as ps

    ws = tmp_path / "ws_bridge"
    hub = ws / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    bridge_agents = ws / ".staging" / ".agents" / "AGENTS.md"
    bridge_agents.parent.mkdir(parents=True)
    assert ps._is_valid_staging_path(bridge_agents, hub) is True
    assert ps._is_valid_staging_path(tmp_path / "NK Proget" / "Online" / ".staging" / "a.py", hub) is False

    assert ps._is_rel_parts_whitelisted(()) is False
    assert ps._is_rel_parts_whitelisted(("nk_sandbox_1", "out.py")) is True
    assert ps._is_rel_parts_whitelisted(("nk_tracking", "reports_and_briefs", "r.md")) is True
    assert ps._is_rel_parts_whitelisted(("nk_docs_and_setup", "README.md")) is True
    assert ps._is_whitelisted_outside_staging(tmp_path / ".gemini" / "antigravity" / "brain" / "c1" / "a.md", hub) is True
    assert ps._is_whitelisted_outside_staging(tmp_path / "NK Proget" / "Online" / "a.py", hub) is False
    assert ps._is_whitelisted_outside_staging(tmp_path / "NK Proget" / "Locale" / "App" / "a.py", hub) is False


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_w4_compaction_bool_and_usagemetadata_lowercase() -> None:
    """[C-028] Verifica guardia bool su coppia input/cache_read e supporto usagemetadata lowercase."""
    from _internal.nk_acs_fastguard import compaction as comp

    assert comp._extract_tokens({"input_tokens": True, "cache_read_tokens": 10}) is None
    assert comp._extract_tokens({"input_tokens": 200, "cache_read_tokens": False}) is None
    assert comp._extract_tokens({"usagemetadata": {"promptTokenCount": 500, "cachedContentTokenCount": 100}}) == 600
