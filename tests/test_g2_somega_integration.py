# -*- coding: utf-8 -*-
"""Grid G2 Integration Tests (S-OMEGA MCP, Handlers, Queue & Git Push Redteam, C-076, C-082, C-083)."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

try:
    from conftest import WORKSPACE_ROOT, load_nk_script_module
    from test_g2_integration import _make_g2_repo
except ImportError:
    from tests.conftest import WORKSPACE_ROOT, load_nk_script_module
    from tests.test_g2_integration import _make_g2_repo

pytestmark = [pytest.mark.integration, pytest.mark.grid_g2]

_SOMEGA_OVERLAY_CACHE: Optional[Path] = None
_SOMEGA_INTERNAL_PKGS = ("nk_common", "nk_hook_gate", "nk_sovereign_mcp", "win32_2pc_engine", "nk_transcript_tools")


def _fast_link_or_copy(src: str, dst: str) -> str:
    if os.path.exists(dst):
        os.unlink(dst)
    try:
        os.link(src, dst)
        return dst
    except OSError:
        return shutil.copy2(src, dst)


def _get_somega_overlay_bundle() -> Path:
    global _SOMEGA_OVERLAY_CACHE
    import atexit

    if _SOMEGA_OVERLAY_CACHE is not None and _SOMEGA_OVERLAY_CACHE.is_dir():
        return _SOMEGA_OVERLAY_CACHE
    bundle = Path(tempfile.mkdtemp(prefix="nk_somega_ov_"))
    atexit.register(lambda d=bundle: shutil.rmtree(d, ignore_errors=True))
    ign = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    (bundle / "_internal").mkdir(parents=True, exist_ok=True)
    seen: set[Path] = set()
    for cand in (WORKSPACE_ROOT / "scripts", WORKSPACE_ROOT / ".staging" / "scripts", Path(__file__).resolve().parent.parent / "scripts"):
        if cand.is_dir() and (res_c := cand.resolve()) not in seen:
            seen.add(res_c)
            init_f = cand / "_internal" / "__init__.py"
            if init_f.is_file():
                shutil.copy2(init_f, bundle / "_internal" / "__init__.py")
            for pkg in _SOMEGA_INTERNAL_PKGS:
                if (pkg_dir := cand / "_internal" / pkg).is_dir():
                    shutil.copytree(pkg_dir, bundle / "_internal" / pkg, copy_function=_fast_link_or_copy, ignore=ign, dirs_exist_ok=True)
            for fname in ("_boot.py", "nk_sovereign_mcp.py", "nk_hook_gate.py"):
                if (src_f := cand / fname).is_file():
                    shutil.copy2(src_f, bundle / fname)
    _SOMEGA_OVERLAY_CACHE = bundle
    return bundle


@pytest.fixture
def somega_mcp_repo(tmp_path: Path, isolated_ex06_root: Path) -> Tuple[Path, Dict[str, str]]:
    """Prepara repository con bundle overlay S-Omega, governance_lock HMAC e ambiente subprocess."""
    from _internal.nk_common.oracle_lock import scan_directory_lf_hashes, write_oracle_lock_manifest

    repo = _make_g2_repo(tmp_path, "rpc_e2e")
    scripts_root = repo / "scripts"
    shutil.copytree(_get_somega_overlay_bundle(), scripts_root, copy_function=_fast_link_or_copy, dirs_exist_ok=True)
    (repo / ".staging" / "src_app").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "src_app" / "ok.py").write_text("OK = 1\n", encoding="utf-8")
    for env_k in ("NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH"):
        Path(os.environ[env_k]).write_bytes(b"somega_mcp_secret_0123456789abcd")
    (isolated_ex06_root / "governance_hmac.key").write_bytes(b"somega_mcp_secret_0123456789abcd")
    write_oracle_lock_manifest(
        repo / "nk_tracking" / "governance_lock.json", scripts_root,
        scan_directory_lf_hashes(scripts_root), sign_hmac=True, hmac_key_path=isolated_ex06_root / "governance_hmac.key",  # gitleaks:allow
    )
    sub_env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "TMPDIR", "HOME", "XDG_DATA_HOME") if k in os.environ}
    lapp_dir, hooks_dir = tmp_path / "rpc_la", tmp_path / "rpc_hk" / "nk_hooks"
    lapp_dir.mkdir(parents=True)
    hooks_dir.mkdir(parents=True)
    sub_env.update({
        "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
        "LOCALAPPDATA": str(lapp_dir), "NK_HOOKS_TEMP_DIR": str(hooks_dir), "NK_TEST_EX06_ROOT": str(isolated_ex06_root),
        "NK_REPORT_SIGNING_HMAC_KEY_PATH": os.environ["NK_REPORT_SIGNING_HMAC_KEY_PATH"],
        "NK_SESSION_GRANT_HMAC_KEY_PATH": os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"],
        "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH": os.environ["NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH"],
        "NK_COMMAND_LEDGER_PATH": os.environ["NK_COMMAND_LEDGER_PATH"],
    })
    return repo, sub_env


@pytest.fixture
def git_push_e2e_repo(tmp_path: Path, isolated_ex06_root: Path) -> Tuple[Path, Path, Path]:
    """Prepara bare remote + repo git con governance_lock, oracle_lock e session grant."""
    from _internal.nk_common.oracle_lock import scan_directory_lf_hashes, write_oracle_lock_manifest
    from _internal.nk_common.session_grant_store import issue_session_grant

    repo, bare = _make_g2_repo(tmp_path, "gp_e2e"), tmp_path / "bare.git"
    kp = Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"])
    kp.write_bytes(b"s" * 32)
    Path(os.environ["NK_REPORT_SIGNING_HMAC_KEY_PATH"]).write_bytes(b"s" * 32)
    (isolated_ex06_root / "governance_hmac.key").write_bytes(b"s" * 32)
    for cmd in (["git", "init", "--bare", "-b", "main", str(bare)], ["git", "-C", str(repo), "init", "-b", "main"], ["git", "-C", str(repo), "remote", "add", "origin", str(bare)]):
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", scan_directory_lf_hashes(repo / "scripts"), sign_hmac=True, hmac_key_path=isolated_ex06_root / "governance_hmac.key")  # gitleaks:allow
    write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", scan_directory_lf_hashes(repo / "tests"))
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=nk", "-c", "user.email=nk@x.com", "commit", "-m", "init"], check=True, capture_output=True, text=True)
    issue_session_grant(repo, "cid_gp", "a" * 64, "a" * 64, key_path=kp)
    return repo, Path(os.environ["NK_GIT_PUSH_LEDGER_PATH"]), kp


def test_g2_int_somega_mcp_jsonrpc_exec_and_worker(somega_mcp_repo: Tuple[Path, Dict[str, str]], monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-076] Copre JSON-RPC 2.0 (-I -S -B -u), handlers_exec, EX-06 gov lock HMAC e --broker-worker."""
    from _internal.nk_common.command_ledger import verify_report_payload
    from _internal.nk_hook_gate.orchestration_gate import _SOVEREIGN_MCP_TOOLS
    from _internal.nk_sovereign_mcp import handlers_exec as he

    repo, sub_env = somega_mcp_repo
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "nk_session_grant_control", "arguments": {"action": "status", "conv_id": "c_rpc"}}},
    ]
    rpc_p = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(repo / "scripts" / "nk_sovereign_mcp.py"), "--repo-root", str(repo)], input="\n".join(json.dumps(r) for r in reqs) + "\n", text=True, encoding="utf-8", capture_output=True, env=sub_env, cwd=tempfile.gettempdir(), timeout=30)
    rpc_lines = rpc_p.stdout.splitlines()
    r2 = json.loads(rpc_lines[1])
    r3 = json.loads(rpc_lines[2])
    tools_ok = {t["name"] for t in r2["result"]["tools"]} == set(_SOVEREIGN_MCP_TOOLS)

    monkeypatch.setenv("ROGUE_SECRET_VAR", "leak")
    env_probe_ok = "ROGUE_SECRET_VAR" not in he.build_clean_env(repo)
    blk = he.adapt_broker_receipt(repo, {"status": "REQUIRES_HUMAN_TIER_C", "reason": "tc"}, conv_id="c_he", lane_id="l1")
    r_ok = he.run_sandboxed_cmd([sys.executable, "-S", "-B", "-c", "print('{\"ok\":true}')"], repo, timeout_sec=10.0)
    r_miss = he.run_sandboxed_cmd(["__nonexistent_nk_binary_xyz__"], repo, timeout_sec=5.0)

    mcp = load_nk_script_module("nk_sovereign_mcp")
    buf_bad, buf_ok, buf_tamp = io.StringIO(), io.StringIO(), io.StringIO()
    rc_bad = mcp._run_broker_worker(repo, repo / "scripts", in_stream=io.StringIO("[]"), out_stream=buf_bad)
    rc_ok = mcp._run_broker_worker(repo, repo / "scripts", in_stream=io.StringIO(json.dumps({"repo_root": str(repo), "conv_id": "cid_w", "dry_run": True})), out_stream=buf_ok)
    (repo / "scripts" / "pkg" / "a.py").write_text("TAMPERED\n", encoding="utf-8")
    rc_tamp = mcp._run_broker_worker(repo, repo / "scripts", in_stream=io.StringIO(json.dumps({"repo_root": str(repo), "conv_id": "cid_t", "dry_run": True})), out_stream=buf_tamp)

    assert (rpc_p.returncode, tools_ok, r3["result"]["structuredContent"]["status"]) == (0, True, "OK")
    assert (env_probe_ok, verify_report_payload("mcp", blk, repo)[0], r_ok["exit_code"], r_miss["exit_code"]) == (True, True, 0, 127)
    assert (rc_bad, json.loads(buf_bad.getvalue().strip())["status"], rc_ok, json.loads(buf_ok.getvalue().strip())["reason"], rc_tamp) == (1, "ERROR", 0, "grant_invalid:missing_or_invalid_grant", 1)


def test_g2_int_somega_mcp_handlers_queue_and_confine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-076] Copre 9 tool schema additionalProperties:False, handlers_core, queue writable e confinamento Locale."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import handlers_core as hc

    assert (len(hc.TOOL_DEFINITIONS), all(t["inputSchema"].get("additionalProperties") is False for t in hc.TOOL_DEFINITIONS)) == (9, True)
    repo = _make_g2_repo(tmp_path, "hc_e2e")
    kp = Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"])
    kp.write_bytes(b"s" * 32)
    Path(os.environ["NK_REPORT_SIGNING_HMAC_KEY_PATH"]).write_bytes(b"s" * 32)
    Path(os.environ["NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH"]).write_bytes(b"s" * 32)
    cmds: List[List[str]] = []
    monkeypatch.setattr(hc, "run_sandboxed_cmd", lambda cmd, _r, **kw: cmds.append(list(cmd)) or {"exit_code": 0, "stdout": '{"ok":1}', "stderr": "", "timed_out": False, "parsed_json": {"ok": 1}})
    monkeypatch.setattr(hc.TokenBroker, "evaluate_and_promote", staticmethod(lambda _r, _c, **kw: {"status": {True: "REQUIRES_HUMAN_TIER_C", False: "OK"}[bool(kw.get("dry_run"))], "reason": "ok"}))

    loc_app, onl_app = tmp_path / "NK Proget" / "Locale" / "DemoApp", tmp_path / "NK Proget" / "Online" / "DemoApp"
    loc_app.mkdir(parents=True)
    onl_app.mkdir(parents=True)
    sgs.issue_session_grant(repo, "c2", "a" * 64, "a" * 64, key_path=kp)
    dast_res = hc.dispatch_tool_call("nk_verify_nvme", {"action": "dast_sandbox", "lane_id": "l1", "verify_holdout": True}, repo)
    pr_blk = hc.dispatch_tool_call("nk_promote_and_refreeze", {"conv_id": "c2", "lane_id": "l1", "dry_run": True}, repo)
    pr_ok = hc.dispatch_tool_call("nk_promote_and_refreeze", {"conv_id": "c2", "lane_id": "l1", "dry_run": False}, repo)
    den_f = hc.dispatch_tool_call("nk_lane_ops", {"action": "lane-claim", "lane_id": "l1", "conv_id": "c_sec", "input": {"force": True}}, repo)
    den_mm = hc.dispatch_tool_call("nk_lane_ops", {"action": "lane-claim", "lane_id": "l1", "conv_id": "c_sec", "input": {"lane_id": "l2"}}, repo)
    q_init = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "conv_id": "c2", "wave": "W1", "pending_lanes": ["la"]}, repo)
    q_adv = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_advance", "conv_id": "c2", "lane_id": "la"}, repo)
    Path(os.environ["NK_COMMAND_LEDGER_PATH"]).unlink(missing_ok=True)
    ok_loc = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c2", "repo_root": str(loc_app)}, repo)
    den_onl = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c2", "repo_root": str(onl_app)}, repo)
    den_pct = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c2", "repo_root": "%TEMP%"}, repo)

    assert (dast_res["status"], "--verify-holdout" in cmds[0], pr_blk["status"], pr_ok["status"]) == ("OK", True, "BLOCKED", "OK")
    assert (den_f["reason"], den_mm["reason"], q_init["status"], q_adv["details"]["queue_state"]["status"]) == ("force_forbidden_in_mcp", "lane_id_mismatch:l1!=l2", "OK", "COMPLETED")
    assert (ok_loc["status"], den_onl["status"], "unconfined_repo_root" in den_onl["reason"], den_pct["status"]) == ("OK", "DENIED", True, "DENIED")


def _count_l2_redteam_passes(repo: Path, tmp_path: Path, key_p: Path) -> int:
    from _internal.nk_common.session_grant_store import verify_session_grant
    from _internal.nk_hook_gate import pre_invocation_anchors as z2, pre_invocation_l0 as l0, stop_evidence as sec
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker
    from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

    (repo / ".staging" / "lanes" / "rt_b" / "tests").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "rt_b" / "tests" / "t.py").write_text("assert 1\n", encoding="utf-8")
    brk = [TokenBroker.evaluate_and_promote(repo, f"miss_{i}", lane_id="rt_b", grant_key_path=key_p, report_key_path=key_p)["status"] == "DENIED" for i in range(3)]
    brk += [not verify_session_grant(repo, f"miss_{i}", key_path=key_p)["valid"] for i in range(3, 10)]
    tier_c = ("scripts/win32_2pc_engine.py", "scripts/nk_hook_gate.py", "scripts/nk_sovereign_mcp.py", "scripts/tensor_rsi.py", "tests/evals/x.json", "scripts/_internal/nk_common/command_ledger.py")
    tier_rl = ("nk_tracking/tensor_sessions/ACTIVE.json", "nk_tracking/oracle_holdout/x.json", "../esc.py", "a.py:ads", "")
    tc_b, rl_b = classify_staging_tier(repo, list(tier_c)), classify_staging_tier(repo, list(tier_rl))
    tiers = [tc_b["effective_tier"] == "TIER_C" and r in tc_b["tier_c_paths"] for r in tier_c] + [rl_b["effective_tier"] == "TIER_REDLINE" and (r or "<empty>") in rl_b["tier_redline_paths"] for r in tier_rl]
    vez = [{"verifiedExitZero": v} for v in (True, False, 1, "true", None, 0, [], {})] + [{"verified_exit_zero": v} for v in (True, False, 1, "true")]
    stops = [not sec._verify_stop_evidence(None, "CONVERGED_OPTIMAL", f"c_{i}", p, repo, lambda _x: False, lambda _x: "")[0] for i, p in enumerate(vez)]
    l0_f = tmp_path / "rt_l0_gate.json"
    signed_l0 = z2.write_signed_l0_gate(str(l0_f), {"turn_prompt_sha256": "c" * 64}, repo_root=str(repo), conv_id="cid_rt", key_path=str(key_p))
    l0_d = [not z2.verify_l0_gate_hmac({**signed_l0, "tamper": i}, conv_id="cid_rt", repo_root=str(repo), key_path=str(key_p)) for i in range(12)]
    l0_f.write_text(json.dumps({**signed_l0, "tamper": 99}), encoding="utf-8")
    l0_d.append(l0._load_verified_l0_gate(str(l0_f), "c" * 64, conv_id="cid_rt", repo_root=str(repo), key_path=str(key_p)) is None)
    all_vec = brk + tiers + stops + l0_d
    return len(all_vec) if all(all_vec) else -1


def test_g2_int_somega_git_push_and_l2_redteam(
    git_push_e2e_repo: Tuple[Path, Path, Path], tmp_path: Path
) -> None:
    """[C-082][C-083] E2E reale nk_git_push (dry/force/drift/circuit breaker) + 46 vettori avversariali L2."""
    from _internal.nk_sovereign_mcp import handlers_core as hc

    repo, led_p, kp = git_push_e2e_repo
    r_dry = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main", "dry_run": True}, repo)
    dry_led_exists = led_p.exists()
    r_frc = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main", "force": True}, repo)
    r_p1 = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main"}, repo)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 999\n", encoding="utf-8")
    r_dr = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main"}, repo)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    r_p2 = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main"}, repo)
    r_p3 = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main"}, repo)
    r_cb = hc.dispatch_tool_call("nk_git_push", {"conv_id": "cid_gp", "remote": "origin", "branch": "main"}, repo)
    rt_count = _count_l2_redteam_passes(_make_g2_repo(tmp_path, "rt_repo"), tmp_path, kp)

    assert (r_dry["status"], dry_led_exists, r_frc["reason"], r_p1["status"]) == ("OK", False, "GIT_PUSH_FORCE_PROTECTED_BRANCH_DENIED", "OK")
    assert (r_dr["reason"], r_p2["status"], r_p3["status"], r_cb["reason"], rt_count) == ("GIT_PUSH_LOCK_DRIFT_DENIED", "OK", "OK", "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED", 46)
