# -*- coding: utf-8 -*-
"""Test di regressione hardening Round 1 /validate (R1-01..R1-16)."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

_HUB_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS_DIR = _HUB_ROOT / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))


def _write_tp(brain_dir: Path, cid: str, recs: list[dict[str, Any]], fname: str = "transcript_full.jsonl") -> Path:
    tp = brain_dir / cid / ".system_generated" / "logs" / fname
    tp.parent.mkdir(parents=True, exist_ok=True)
    tp.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    return tp


def _load_runner_mod() -> Any:
    rp = _HUB_ROOT / ".agents" / "workflows" / "autopilot_runner.py"
    src = rp.read_text(encoding="utf-8").split('if "args" in dir() and "agent" in dir():', 1)[0]
    td = Path(tempfile.mkdtemp(prefix="nk_ap_r1_"))
    try:
        fp = td / "autopilot_runner.py"
        fp.write_text(src, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("ap_runner_r1_mod", fp)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.__file__ = str(rp)
        return mod
    finally:
        shutil.rmtree(td, ignore_errors=True)


def test_r1_01_git_attr_source_and_sort_slash_o() -> None:
    from _internal.nk_hook_gate.shell_parser import _extract_output_flag_targets_segment

    assert _extract_output_flag_targets_segment("git --attr-source ls-files archive -o scripts/pwn.py HEAD") == ["scripts/pwn.py"]
    assert _extract_output_flag_targets_segment("sort /o target.txt input.txt") == ["target.txt"]
    assert _extract_output_flag_targets_segment("sort /o:target.txt input.txt") == ["target.txt"]


def test_r1_02_is_leaf_blocks_inline_py_cabina_and_ap_cli() -> None:
    from _internal.nk_hook_gate.ast_inline_guard import inspect_python_source_mutations
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    den_py = inspect_python_source_mutations(
        "from pathlib import Path\nPath('C:/Antigravity/' + 'NK_Cabina/state/x.json').write_text('hi')",
        _HUB_ROOT, is_leaf=True,
    )
    assert den_py is not None and den_py["reason_code"] == "LEAF_CABINA_WRITE_DENIED"
    res = evaluate_pre_tool_use(
        {"tool_name": "run_command", "is_subagent": True, "tool_input": {"CommandLine": "python scripts/nk_night_queue.py --ap-rotate-window --handoff-json h.json"}},
        project_root=_HUB_ROOT, conv_id="leaf_ap_01",
    )
    assert res["decision"] == "deny" and res["reason_code"] == "LEAF_AP_BRIDGE_DENIED"


def test_r1_03_ap_cli_cid_mismatch_and_leaf_transcript_full(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import scripts.nk_night_queue as nnq_cli
    from _internal.nk_night_queue.ap_bridge import _is_leaf_caller_env

    brain_dir = tmp_path / "brain"
    _write_tp(brain_dir, "sub_full_01", [{"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": "<subagent_reminder>leaf</subagent_reminder>"}])
    assert _is_leaf_caller_env({}, "sub_full_01", brain_dir=brain_dir) is True

    monkeypatch.setenv("NK_CONVERSATION_ID", "real_orch_cid")
    assert nnq_cli.main(["--root", str(tmp_path), "--ap-rotate-window", "--conv-id", "spoof_cid", "--handoff-json", str(tmp_path / "h.json"), "--json"]) == 1
    out = json.loads(capsys.readouterr().out.strip())
    assert out["reason_code"] == "ROTATE_WINDOW_CID_MISMATCH"


def test_r1_04_r1_05_ro_grouping_and_git_overrides() -> None:
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_external_cmd
    for bad in ("Write-Output (printenv)", "Write-Output (node -e 'console.log(1)')", "sort /o out.txt in.txt", "git tag v1-evil", "git grep --open-files-in-pager=calc foo", "git --git-dir=C:/evil status", "git --work-tree=C:/evil status", "git --attr-source=HEAD status"):
        assert _is_safe_ro_external_cmd(bad) is False, f"Should deny: {bad}"


def test_r1_06_r1_07_ast_and_shell_secret_hardening() -> None:
    from _internal.nk_hook_gate.ast_inline_guard import inspect_python_source_mutations
    from _internal.nk_hook_gate.turbo_policy_guard import check_shell_confidentiality_and_turbo
    for py_bad, code in (
        ("import os\ng = os.getenv\ng('ANTIGRAVITY_' + 'CSRF_TOKEN')", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nx = [*os.environ]", "ENV_DUMP_DENIED"),
        ("import os\nx = {**os.environ}", "ENV_DUMP_DENIED"),
        ("import os\nx = sorted(os.environ)", "ENV_DUMP_DENIED"),
        ("import os\nx = [k for k in os.environ]", "ENV_DUMP_DENIED"),
    ):
        res = inspect_python_source_mutations(py_bad, _HUB_ROOT)
        assert res is not None and res["reason_code"] == code, (py_bad, res)
    for sh_bad, code in (
        ("FOO=1 env", "ENV_DUMP_DENIED"),
        ("[System.Environment]::GetEnvironmentVariables.Invoke()", "ENV_DUMP_DENIED"),
        ("export -p", "ENV_DUMP_DENIED"),
        ("declare -px", "ENV_DUMP_DENIED"),
        ("Get-Content Env:ANTIGRAVITY_CSRF*", "CSRF_TOKEN_ACCESS_DENIED"),
        ('rg "$ANTIGRAVITY_CSRF_TOKEN" README.md', "CSRF_TOKEN_ACCESS_DENIED"),
    ):
        res = check_shell_confidentiality_and_turbo(sh_bad, _HUB_ROOT)
        assert res is not None and res["reason_code"] == code, (sh_bad, res)


def test_r1_08_paired_dquote_and_double_dquote_hazard() -> None:
    from _internal.nk_hook_gate import _has_ps_posix_dquote_hazard
    from _internal.nk_hook_gate.shell_tokenize import _tokenize_shell_tokens
    for bad in (r'git -C "C:\Temp\" -c core.fsmonitor=calc.exe status -- .\"README.md"', r'python "C:\a\" "C:\b\"', r'Get-ChildItem "C:\a\""'):
        assert _has_ps_posix_dquote_hazard(bad) is True and _tokenize_shell_tokens(bad) is None


def test_r1_09_r1_10_r1_13_capsule_oserror_wrapper_and_telemetry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import _internal.nk_hook_gate.ap_capsule_state as acs

    hooks_dir, brain_dir, key_path = tmp_path / "hooks", tmp_path / "brain", tmp_path / "q.key"
    hooks_dir.mkdir()
    brain_dir.mkdir()
    key_path.write_text("0123456789abcdef" * 4, encoding="utf-8")
    p_sha = hashlib.sha256(b"capsule prompt").hexdigest()
    fg_path = hooks_dir / "fastguard_cap_io.json"
    fg_path.write_text(json.dumps({"is_autopilot_capsule": "1", "verified_capsule_prompt_sha": p_sha, "is_z3": True}), encoding="utf-8")

    # Wrapper-only USER_INPUT must not revoke capsule; telemetry synced
    _write_tp(brain_dir, "cap_io", [
        {"type": "USER_INPUT", "content": "<USER_REQUEST>\ncapsule prompt\n</USER_REQUEST>"},
        {"type": "USER_INPUT", "content": "<ADDITIONAL_METADATA>meta</ADDITIONAL_METADATA>"},
        {"type": "PLANNER_RESPONSE", "model": "gemini-2.5-pro", "usage": {"input_tokens": 1200, "cache_read_tokens": 300}},
    ])
    assert acs.sync_capsule_state_from_pretool("cap_io", hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is True
    fg = json.loads(fg_path.read_text(encoding="utf-8"))
    assert fg["is_z3"] is True and fg["steps"] >= 2 and fg["last_actual_tokens"] == 1500

    # Transient OSError reading transcript must preserve active capsule (fail-closed)
    monkeypatch.setattr(acs, "_read_text_with_retry", lambda _p, **_kw: (None, True) if "transcript" in str(_p) else (fg_path.read_text(encoding="utf-8"), False))
    assert acs.sync_capsule_state_from_pretool("cap_io", hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is True
    assert acs.is_active_capsule_conv("cap_io", hooks_dir=hooks_dir) is True


def test_r1_11_staging_fastpath_bails_on_unbound_capsule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from _internal.nk_hook_gate.cli_dispatch import _has_pending_unbound_capsule_lease

    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    assert _has_pending_unbound_capsule_lease("child_unb") is False
    (hooks_dir / "ap_capsule_0123456789abcdef0123456789abcdef_deadbeef.json").write_text("{}", encoding="utf-8")
    assert _has_pending_unbound_capsule_lease("child_unb") is True
    (hooks_dir / "fastguard_child_unb.json").write_text(json.dumps({"is_autopilot_capsule": "1"}), encoding="utf-8")
    assert _has_pending_unbound_capsule_lease("child_unb") is False


def test_r1_12_runner_timeout_validation_and_issue_error_contained(tmp_path: Path) -> None:
    runner = _load_runner_mod()
    for bad_to in (True, False, -1, 0, "nan", "inf"):
        res = asyncio.run(runner._run_agent_guarded(
            lambda **_kw: None,
            {"stage": "builder", "prompt_capsule": "p", "timeout_sec": bad_to},
            conv_id="parent_1", workspace=tmp_path,
        ))
        assert res["status"] == "ERROR" and "INVALID_TIMEOUT_SEC" in res["error"]

    # Missing conv_id must return ERROR instead of killing sidecar / skipping fail-open
    res_no_cid = asyncio.run(runner._run_agent_guarded(
        lambda **_kw: None, {"stage": "builder", "prompt_capsule": "p", "timeout_sec": 5}, conv_id="", workspace=tmp_path,
    ))
    assert res_no_cid["status"] == "ERROR" and "CAPSULE_LEASE_INPUT_MISSING" in res_no_cid["error"]


def test_r1_12_timeout_revoke_does_not_lock_parent(tmp_path: Path) -> None:
    from _internal.nk_hook_gate.ap_capsule_state import is_active_capsule_conv
    from _internal.nk_night_queue import issue_ap_capsule_lease, revoke_ap_capsule_lease

    hooks_dir, key_path = tmp_path / "hooks", tmp_path / "q.key"
    hooks_dir.mkdir()
    key_path.write_text("0123456789abcdef" * 4, encoding="utf-8")
    p_sha = hashlib.sha256(b"orphan child prompt").hexdigest()
    lease = issue_ap_capsule_lease(
        tmp_path, {"parent_cid": "parent_1", "prompt_sha256": p_sha, "stage": "builder", "ttl_sec": 120},
        hooks_dir=hooks_dir, key_path=key_path, env={},
    )
    lp = Path(lease["lease_path"])
    rev = revoke_ap_capsule_lease(
        {"lease_path": str(lp), "prompt_sha256": p_sha, "timed_out": True, "child_cid": "parent_1", "parent_cid": "parent_1"},
        hooks_dir=hooks_dir, env={},
    )
    assert rev["removed_lease"] is False and rev["removed_bound"] is False and rev["timeout_locked"] is False
    assert lp.is_file()
    assert is_active_capsule_conv("parent_1", hooks_dir=hooks_dir) is False


def test_r1_16_nk_night_queue_init_under_loc_cap() -> None:
    nq_init = _HUB_ROOT / "scripts" / "_internal" / "nk_night_queue" / "__init__.py"
    loc = len(nq_init.read_text(encoding="utf-8").splitlines())
    assert loc < 650, f"Expected <650 LOC, got {loc}"


def test_r2_01_trailing_bs_argument_smuggling_blocked() -> None:
    from _internal.nk_hook_gate import _has_ps_posix_dquote_hazard
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_external_cmd

    for bad in (
        r'git --namespace "scratch\" " push --force origin main"',
        r'rg "scratch\" " --pre=scratch/pwn.bat .',
        r'sort "scratch\" " -o AGENTS.md README.md',
    ):
        assert _has_ps_posix_dquote_hazard(bad) is True
        assert _is_safe_ro_external_cmd(bad) is False
    assert _has_ps_posix_dquote_hazard(r'Get-ChildItem "C:\Antigravity\src_app\ui\"') is False


def test_r2_02_03_11_leaf_abbrev_traversal_and_cabina_git(tmp_path: Path) -> None:
    from _internal.nk_hook_gate.ast_inline_guard import inspect_python_source_mutations
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    for bad_cli in (
        "python -B -u scripts/nk_night_queue.py --ap-rotate --handoff-json scratch/h.json",
        "python -B -u scripts/nk_night_queue.py --ap-ro --handoff-json scratch/h.json",
        "python -B -u scripts/nk_night_queue.py --ap-i",
        'python -B -u scripts/nk_night_queue.py ("--ap-" + "rotate-window")',
    ):
        res = evaluate_pre_tool_use({"tool_name": "run_command", "is_subagent": True, "tool_input": {"CommandLine": bad_cli}}, project_root=_HUB_ROOT, conv_id="leaf_r2_02")
        assert res["decision"] == "deny" and res["reason_code"] == "LEAF_AP_BRIDGE_DENIED", (bad_cli, res)

    for bad_py in (
        "from pathlib import Path\na='NK_'; b='Cabina'\n(Path('.staging/x').resolve().parent.parent.parent / (a+b) / 'state' / 'pwn.json').write_text('pwn')",
        "from pathlib import Path\na='scri'; b='pts'\n(Path('.staging/x').resolve().parent.parent / (a+b) / 'pwn.py').write_text('pwn')",
        "import tempfile\nfrom pathlib import Path\na='nk_'; b='hub'\nprint((Path(tempfile.gettempdir()).parent / (a+b) / 'queue_hmac.key').read_text())",
    ):
        den = inspect_python_source_mutations(bad_py, _HUB_ROOT, is_leaf=True)
        assert den is not None and den["decision"] == "deny", (bad_py, den)

    # R2-24: end-to-end run_command Temp script targeting NK_Cabina as leaf
    tmp_py = tmp_path / "leaf_cabina_probe.py"
    tmp_py.write_text("from pathlib import Path\nPath('C:/Antigravity/NK_Cabina/state/pwn.json').write_text('x')\n", encoding="utf-8")
    res_tmp = evaluate_pre_tool_use({"tool_name": "run_command", "is_subagent": True, "tool_input": {"CommandLine": f'python "{tmp_py}"'}}, project_root=_HUB_ROOT, conv_id="leaf_r2_24")
    assert res_tmp["decision"] == "deny", res_tmp

    # R2-11: git apply and versioned python targeting NK_Cabina as leaf
    for bad_cab in (
        "git -C ../NK_Cabina apply ../NK_Hub/scratch/evil.patch",
        "python3.12 ../NK_Cabina/cabina.py",
        "python ../NK_Cabina/cabina_sweep.py",
    ):
        res_cab = evaluate_pre_tool_use({"tool_name": "run_command", "is_subagent": True, "tool_input": {"CommandLine": bad_cab}}, project_root=_HUB_ROOT, conv_id="leaf_r2_11")
        assert res_cab["decision"] == "deny" and res_cab["reason_code"] == "LEAF_CABINA_WRITE_DENIED", (bad_cab, res_cab)


def test_r2_04_06_07_08_09_10_12_shell_git_sort_and_env_guards() -> None:
    from _internal.nk_hook_gate.shell_parser import _extract_output_flag_targets_segment
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_external_cmd, check_shell_confidentiality_and_turbo
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    for bad_exec in ("GIT_CONFIG_PARAMETERS=\"'core.fsmonitor=scratch/pwn.bat'\" git status", "$env:GIT_EXTERNAL_DIFF='scratch\\pwn.bat'; git diff", "RIPGREP_CONFIG_PATH=scratch/evil.rc rg foo"):
        assert _is_safe_ro_external_cmd(bad_exec) is False, bad_exec
        res = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": bad_exec}}, project_root=_HUB_ROOT, conv_id="r2_04")
        assert res["decision"] == "deny", (bad_exec, res)
    for bad_dump in ("env > %TEMP%/env.txt", 'cmd /c "set > %TEMP%\\env.txt"', "export > /tmp/env.txt", "declare -x", "compgen -e", "awk 'BEGIN{for(k in ENVIRON) print k}'"):
        res = check_shell_confidentiality_and_turbo(bad_dump, _HUB_ROOT)
        assert res is not None and res["reason_code"] == "ENV_DUMP_DENIED", (bad_dump, res)
    for bad_csrf in ('[Environment]::GetEnvironmentVariable(("{0}{1}" -f "ANTIGRAVITY_CS","RF_TOKEN"))', '[Environment]::ExpandEnvironmentVariables(("%{0}{1}%" -f "ANTIGRAVITY_CS","RF_TOKEN"))', "Get-Item Env:ANTIGRAVITY_*", "Get-Content Env:ANTIGRAVITY_CS?F_TOKEN"):
        res = check_shell_confidentiality_and_turbo(bad_csrf, _HUB_ROOT)
        assert res is not None and res["reason_code"] == "CSRF_TOKEN_ACCESS_DENIED", (bad_csrf, res)
    assert check_shell_confidentiality_and_turbo("Get-ChildItem Env:", _HUB_ROOT) is None
    for bad_ls in ("clc Env:ANTIGRAVITY_LS_ADDRESS", 'Set-Item Env:ANTIGRAVITY_LS_A* "http://127.0.0.1:9999"', "unset ANTIGRAVITY_LS_ADDRESS", '[Environment]::SetEnvironmentVariable(("ANTIGRAVITY_LS" + "_ADDRESS"), "http://127.0.0.1:9999")'):
        res = check_shell_confidentiality_and_turbo(bad_ls, _HUB_ROOT)
        assert res is not None and res["reason_code"] == "LS_ADDRESS_TAMPER_DENIED", (bad_ls, res)
    assert _extract_output_flag_targets_segment("sort -uo scripts/nk_hook_gate.py README.md") == ["scripts/nk_hook_gate.py"]
    assert _extract_output_flag_targets_segment("sort -oAGENTS.md README.md") == ["AGENTS.md"]
    assert _extract_output_flag_targets_segment("sort --outp=scripts/x.py README.md") == ["scripts/x.py"]
    for bad_git in ("git tag -am -l pwn_tag", "git grep --open=scratch/pwn.bat def", "git tag --del v1.0", 'git -c protocol.ext.allow=always ls-remote "ext::scratch/pwn.bat"'):
        assert _is_safe_ro_external_cmd(bad_git) is False, bad_git
    for bad_onl in ('git -C "NK Proget/Online/MyApp" revert --no-edit HEAD', 'git -C "NK Proget/Online/MyApp" branch pwn_branch'):
        res_onl = evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": bad_onl}}, project_root=_HUB_ROOT, conv_id="r2_12")
        assert res_onl["decision"] == "deny", (bad_onl, res_onl)


def test_r2_05_ast_first_class_env_callable_escape() -> None:
    from _internal.nk_hook_gate.ast_inline_guard import inspect_python_source_mutations

    for bad_py in (
        "import os\nf = os.getenv if True else None\nprint(f('ANTIGRAVITY_' + 'CSRF_TOKEN'))",
        "import os\nf = os.environ.get if True else None\nprint(f('ANTIGRAVITY_' + 'CSRF_TOKEN'))",
        "import os\nprint(list(map(os.getenv, ['ANTIGRAVITY_' + 'CSRF_TOKEN'])))",
        "import os\nprint((lambda fn: fn('ANTIGRAVITY_' + 'CSRF_TOKEN'))(os.environ.get))",
        "import os\nif True:\n    a = os.getenv\nb = a\nprint(b('ANTIGRAVITY_' + 'CSRF_TOKEN'))",
    ):
        res = inspect_python_source_mutations(bad_py, _HUB_ROOT)
        assert res is not None and res["reason_code"] == "CSRF_TOKEN_ACCESS_DENIED", (bad_py, res)
    assert inspect_python_source_mutations("import os\nprint(os.environ.get('PATH'))", _HUB_ROOT) is None


def test_r2_13_14_15_16_18_19_21_capsule_bridge_and_inline_fastpath(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import _internal.nk_hook_gate.ap_capsule_state as acs
    import scripts.nk_hook_gate as nhg_cli
    import scripts.nk_night_queue as nnq_cli
    from _internal.nk_night_queue import issue_ap_capsule_lease, revoke_ap_capsule_lease

    hooks_dir, brain_dir, key_path = tmp_path / "hooks", tmp_path / "brain", tmp_path / "q.key"
    hooks_dir.mkdir()
    brain_dir.mkdir()
    key_path.write_text("0123456789abcdef" * 4, encoding="utf-8")
    p_sha = hashlib.sha256(b"capsule prompt").hexdigest()
    fg_path = hooks_dir / "fastguard_cap_cmp.json"
    fg_path.write_text(json.dumps({"is_autopilot_capsule": "1", "verified_capsule_prompt_sha": p_sha, "compaction_epoch": "bad"}), encoding="utf-8")

    # R2-13 + R2-19: <CONTEXT_SUMMARY> compaction preserves capsule AND resets steps/last_tokens; non-numeric epoch safe
    recs = [{"type": "USER_INPUT", "content": "<USER_REQUEST>\ncapsule prompt\n</USER_REQUEST>"}]
    recs.extend({"type": "PLANNER_RESPONSE", "model": "gemini-2.5-pro", "usage": {"input_tokens": 500}} for _ in range(10))
    recs.append({"type": "COMPACTION", "source": "SYSTEM", "compacted": True})
    recs.append({"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>summary</CONTEXT_SUMMARY>\n\n# Conversation Logs"})
    recs.append({"type": "PLANNER_RESPONSE", "model": "gemini-2.5-pro", "usage": {"input_tokens": 120}})
    _write_tp(brain_dir, "cap_cmp", recs)
    assert acs.sync_capsule_state_from_pretool("cap_cmp", hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is True
    fg = json.loads(fg_path.read_text(encoding="utf-8"))
    assert fg["is_autopilot_capsule"] == "1" and fg["compaction_epoch"] == 1 and fg["steps"] == 1 and fg["last_actual_tokens"] == 120

    # R2-21: corrupt fastguard fails closed
    fg_bad = hooks_dir / "fastguard_cap_bad.json"
    fg_bad.write_text("{corrupt", encoding="utf-8")
    assert acs.is_active_capsule_conv("cap_bad", hooks_dir=hooks_dir) is True

    # R2-14 + R2-25: timed_out revoke with distinct child fails to lock (missing sha) -> lease preserved; valid sha -> locks child & survives USER_INPUT > 1
    lease = issue_ap_capsule_lease(tmp_path, {"parent_cid": "parent_ok", "prompt_sha256": p_sha, "stage": "builder", "ttl_sec": 120}, hooks_dir=hooks_dir, key_path=key_path, env={})
    lp = Path(lease["lease_path"])
    rev_fail = revoke_ap_capsule_lease({"lease_path": str(lp), "timed_out": True, "child_cid": "child_to_1", "parent_cid": "parent_ok"}, hooks_dir=hooks_dir, env={})
    assert rev_fail["removed_lease"] is False and lp.is_file()
    rev_ok = revoke_ap_capsule_lease({"lease_path": str(lp), "prompt_sha256": p_sha, "timed_out": True, "child_cid": "child_to_1", "parent_cid": "parent_ok"}, hooks_dir=hooks_dir, env={})
    assert rev_ok["removed_lease"] is True and rev_ok["timeout_locked"] is True and not lp.exists()
    _write_tp(brain_dir, "child_to_1", [{"type": "USER_INPUT", "content": "one"}, {"type": "USER_INPUT", "content": "two"}])
    assert acs.sync_capsule_state_from_pretool("child_to_1", hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is True

    # R2-15 + R2-27: active capsule denied on issue/revoke; CID mismatch via io.StringIO
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_path))
    monkeypatch.setenv("NK_CONVERSATION_ID", "real_orch")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"parent_cid": "spoof_p", "prompt_sha256": p_sha})))
    assert nnq_cli.main(["--root", str(tmp_path), "--ap-issue-capsule-lease", "--json"]) == 1
    assert json.loads(capsys.readouterr().out.strip())["reason_code"] == "CAPSULE_LEASE_CID_MISMATCH"
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"lease_path": str(lp), "parent_cid": "spoof_p"})))
    assert nnq_cli.main(["--root", str(tmp_path), "--ap-revoke-capsule-lease", "--json"]) == 1
    assert json.loads(capsys.readouterr().out.strip())["reason_code"] == "CAPSULE_LEASE_CID_MISMATCH"
    with pytest.raises(PermissionError, match="CAPSULE_CALLER_DENIED"):
        issue_ap_capsule_lease(tmp_path, {"parent_cid": "cap_cmp", "prompt_sha256": p_sha}, hooks_dir=hooks_dir, key_path=key_path, env={"NK_CONVERSATION_ID": "cap_cmp"}, brain_dir=brain_dir)

    # R2-16 + R2-18 + R2-23: zero-import inline fast-path tuple unpacking & env expansion
    lease2 = hooks_dir / f"ap_capsule_{p_sha[:32]}_deadbeef.json"
    lease2.write_text("{}", encoding="utf-8")
    assert nhg_cli._inline_has_unbound_capsule_lease("cap_cmp") is False
    assert nhg_cli._inline_has_unbound_capsule_lease("cap_unbound") is True
