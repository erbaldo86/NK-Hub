# -*- coding: utf-8 -*-
"""Grid G2 Integration Tests: HookGateV2, ACS FastGuard, VSR & Sovereign MCP (C-021..C-030, C-076, C-082, C-083)."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest

try:
    from conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.integration, pytest.mark.grid_g2]

_SOMEGA_OVERLAY_CACHE: Optional[Path] = None
_SOMEGA_INTERNAL_PKGS = ("nk_common", "nk_hook_gate", "nk_sovereign_mcp", "win32_2pc_engine", "nk_transcript_tools")


@contextmanager
def _env_ctx(**updates: Optional[str]) -> Iterator[None]:
    saved: Dict[str, Optional[str]] = {k: os.environ.get(k) for k in updates}
    try:
        for k, v in updates.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, prev in saved.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev


@contextmanager
def _stdio_ctx(stdin_data: str) -> Iterator[io.StringIO]:
    orig_in, orig_out = sys.stdin, sys.stdout
    buf = io.StringIO()
    sys.stdin = io.StringIO(stdin_data)
    sys.stdout = buf
    try:
        yield buf
    finally:
        sys.stdin, sys.stdout = orig_in, orig_out


def _append_jsonl(path: Path, *records: Dict[str, Any]) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def _make_g2_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    for rel in (
        "scripts/pkg", "tests", ".agents/skills/sk", "nk_tracking/anchor",
        "nk_tracking/commit_train", "nk_tracking/sessions/cid_24",
        "nk_tracking/tensor_sessions/lanes", "nk_genome/configs",
        "nk_genome/plans", ".staging/scripts", ".staging/nk_genome/configs",
    ):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "scripts" / "app.py").write_text("VAL = 1\n", encoding="utf-8")
    (repo / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / ".agents" / "hooks.json").write_text('{"version": 1}\n', encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    return repo


def _resolve_hook_gate_script() -> Path:
    here_root = Path(__file__).resolve().parent.parent
    if here_root != WORKSPACE_ROOT.resolve() and (here_root / "scripts" / "nk_hook_gate.py").is_file():
        return here_root / "scripts" / "nk_hook_gate.py"
    stg_s = WORKSPACE_ROOT / ".staging" / "scripts" / "nk_hook_gate.py"
    return stg_s if stg_s.is_file() else (WORKSPACE_ROOT / "scripts" / "nk_hook_gate.py")


def _run_hook_cli(args: List[str], stdin_data: str, env: Dict[str, str], cwd: Path) -> Tuple[int, Dict[str, Any]]:
    proc = subprocess.run(
        [sys.executable, "-B", "-u", str(_resolve_hook_gate_script()), *args],
        input=stdin_data, text=True, encoding="utf-8", capture_output=True, env=env, cwd=str(cwd), timeout=30,
    )
    return proc.returncode, json.loads(proc.stdout.strip() or "{}")


def _cli_ns(**overrides: Any) -> SimpleNamespace:
    base: Dict[str, Any] = {
        "subcommand": "probe", "event": "PreToolUse", "native_contract": False,
        "conversation_id": "cid_cd", "project_root": None, "target": "", "command": "",
        "content": "", "init": False, "check": False, "shadow": False,
        "strict_external": False, "enforce_stop": False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _dispatch_inproc(cd: Any, hooks_tmp: Path, env: Dict[str, str], payload: str, **ns_kw: Any) -> Tuple[int, Dict[str, Any]]:
    with _env_ctx(NK_HOOKS_TEMP_DIR=str(hooks_tmp / "nk_hooks"), LOCALAPPDATA=env.get("LOCALAPPDATA", str(hooks_tmp))):
        with _stdio_ctx(payload) as buf:
            rc = cd.dispatch_hook_cli(_cli_ns(**ns_kw))
    raw = buf.getvalue().strip()
    return rc, json.loads(raw) if raw else {}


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
                    shutil.copytree(pkg_dir, bundle / "_internal" / pkg, ignore=ign, dirs_exist_ok=True)
            for fname in ("_boot.py", "nk_sovereign_mcp.py", "nk_hook_gate.py"):
                if (src_f := cand / fname).is_file():
                    shutil.copy2(src_f, bundle / fname)
    _SOMEGA_OVERLAY_CACHE = bundle
    return bundle


def _setup_mcp_repo(tmp_path: Path, name: str = "mcp_repo") -> Tuple[Path, Dict[str, str], Path]:
    from _internal.nk_common.oracle_lock import scan_directory_lf_hashes, write_oracle_lock_manifest

    repo = _make_g2_repo(tmp_path, name)
    scripts_root = repo / "scripts"
    shutil.copytree(_get_somega_overlay_bundle(), scripts_root, dirs_exist_ok=True)
    keys_dir, lapp_dir, hooks_dir = tmp_path / f"{name}_k", tmp_path / f"{name}_la", tmp_path / f"{name}_hk" / "nk_hooks"
    for d in (keys_dir, lapp_dir, hooks_dir):
        d.mkdir(parents=True, exist_ok=True)
    for kname in ("gov.key", "rep.key", "grant.key", "queue.key"):
        (keys_dir / kname).write_bytes(b"somega_mcp_secret_0123456789abcd")
    write_oracle_lock_manifest(
        repo / "nk_tracking" / "governance_lock.json", scripts_root,
        scan_directory_lf_hashes(scripts_root), sign_hmac=True, hmac_key_path=keys_dir / "gov.key",
    )
    sub_env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP") if k in os.environ}
    sub_env.update({
        "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
        "LOCALAPPDATA": str(lapp_dir), "NK_HOOKS_TEMP_DIR": str(hooks_dir),
        "NK_GOVERNANCE_HMAC_KEY_PATH": str(keys_dir / "gov.key"),
        "NK_REPORT_SIGNING_HMAC_KEY_PATH": str(keys_dir / "rep.key"),
        "NK_SESSION_GRANT_HMAC_KEY_PATH": str(keys_dir / "grant.key"),
        "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH": str(keys_dir / "queue.key"),
        "NK_COMMAND_LEDGER_PATH": str(tmp_path / f"{name}_led.jsonl"),
    })
    return repo, sub_env, keys_dir


# --- Group 1: Integrity Anchor Sync & Oracle Lock ---


def _run_anchor_sync_probe(repo: Path, key_p: Path, iaf: Any, append_commit_train_entry: Any) -> Tuple[Any, ...]:
    def _compute() -> Dict[str, Any]:
        _, _, _, ol, ts, sc, ag, anc = iaf._collect_live_integrity_state(repo)
        return {"oracle_lock_sha256": ol, "tests_manifest_sha256": ts, "scripts_manifest_sha256": sc, "agents_manifest_sha256": ag, "chain_anchor_sha256": anc}

    with _env_ctx(NK_COMMIT_TRAIN_HMAC_KEY_PATH=str(key_p)):
        snap1, hit1 = iaf.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1000.0)
        _snap2, hit2 = iaf.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1005.0)
        (repo / ".agents" / "hooks.json").write_text('{"version": 2}\n', encoding="utf-8")
        snap3, hit3 = iaf.compute_or_load_session_start_snapshot(repo, _compute, key_path=key_p, now_ts=1010.0)
        (repo / "scripts" / "app.py").write_text("VAL = 2\n", encoding="utf-8")
        cur_snap = iaf.attach_commit_train_anchor_fields(repo, _compute())
        append_commit_train_entry(repo, batch_id="b1", lane_id="g2", milestone="M1", committed_files=["scripts/app.py"], deleted_files=[], staging_manifest_sha256=hashlib.sha256(b"stg").hexdigest(), chain_anchor_sha256=cur_snap["chain_anchor_sha256"], key_path=key_p)
        ok_adv, st_adv, meta_adv = iaf.verify_valid_advanced_anchor(repo, snap3, cur_snap, oracle_lock_violations=[], history_violations=[], key_path=key_p)
        ok_fail, st_fail, _ = iaf.verify_valid_advanced_anchor(repo, snap3, cur_snap, oracle_lock_violations=["tampered"], history_violations=[], key_path=key_p)
    return snap1, hit1, hit2, snap3, hit3, ok_adv, st_adv, meta_adv, ok_fail, st_fail


def test_g2_int_integrity_anchor_sync_and_oracle_lock(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-024][C-025] Copre SessionStart HMAC cache, Commit Train chain, oracle_lock e fingerprint."""
    from _internal.nk_common.commit_train_store import append_commit_train_entry
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf

    key_p, repo = tmp_path / "ct_hmac.key", _make_g2_repo(tmp_path)
    snap1, hit1, hit2, snap3, hit3, ok_adv, st_adv, meta_adv, ok_fail, st_fail = _run_anchor_sync_probe(repo, key_p, iaf, append_commit_train_entry)
    ol = repo / "nk_tracking" / "oracle_lock.json"
    ol.write_text("{bad", encoding="utf-8")
    v_bad = iaf._verify_oracle_lock_files(repo, ol)[0]
    ol.write_text(json.dumps({"files": {"../esc.py": "a" * 64, "tests/miss.py": "b" * 64, "scripts/app.py": "bad"}, "combined_sha256": "c" * 64}), encoding="utf-8")
    v_ent = len(iaf._verify_oracle_lock_files(repo, ol))
    ol.unlink()
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Replaced\n", encoding="utf-8")
    res_hist, rc_hist = iaf._handle_integrity("cid_r2", repo, False, True)
    chk_chain = iaf._check_chain_and_latest_anchor([{"seq": 1, "record_hash": "a" * 64}], {"commit_train_seq": True}, {})
    assert (hit1, hit2, hit3, snap3["hooks_json_sha256"] != snap1["hooks_json_sha256"]) == (False, True, False, True)
    assert (ok_adv, st_adv, meta_adv["advanced_to_seq"], ok_fail, st_fail) == (True, "VALID_ADVANCED", 1, False, "VIOLATION")
    assert (v_bad, v_ent, rc_hist, res_hist["status"], "invalid saved commit_train_seq" in str(chk_chain)) == ("Invalid JSON in oracle_lock.json", 3, 1, "UNINITIALIZED", True)


# --- Group 2: HookGate CLI Dispatch & Cold-Start RO ---


def _run_ft_and_inline_ro(cd: Any, hg: Any, tmp_path: Path, hooks_tmp: Path, repo: Path, ro_pay: str) -> Tuple[int, str, int, str]:
    with _env_ctx(NK_HOOKS_TEMP_DIR=str(hooks_tmp / "nk_hooks"), NK_MODEL_PROFILE="flash"):
        with _stdio_ctx("{}") as buf_ft:
            rc_ft = cd.dispatch_hook_cli(_cli_ns(subcommand="fasttrack", event="PreInvocation", native_contract=True, conversation_id="cid_30", project_root=str(repo)))
    iso = str(tmp_path / "iso_home")
    clr = {k: None for k in hg._FAST_EX06_ENV}
    clr["NK_HOOK_DEBUG"] = None
    with _env_ctx(HOME=iso, USERPROFILE=iso, LOCALAPPDATA=iso, TEMP=iso, TMP=iso, NK_HOOKS_TEMP_DIR=str(hooks_tmp / "nk_hooks"), **clr):
        with _stdio_ctx(ro_pay) as buf_iro:
            rc_iro = hg._try_inline_ro_only(["write-gate", "--event", "PreToolUse", "--native-contract", "--ro-only", "--project-root", str(repo)])
    return rc_ft, buf_ft.getvalue(), rc_iro, buf_iro.getvalue().strip()


def test_g2_int_hook_gate_cli_and_cold_start_ro(tmp_path: Path, isolated_nk_ws_factory: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-030][C-082][C-083] Copre dispatch_hook_cli, fasttrack, cold-start RO inline."""
    from _internal.nk_hook_gate import cli_dispatch as cd, json_io as jio

    env, hooks_tmp, _ = isolated_nk_ws_factory("cli_g2")
    env["NK_MODEL_PROFILE"] = "generation"
    repo = _make_g2_repo(tmp_path, "repo_cli")
    rc_ss, out_ss = _run_hook_cli(["session-start", "--native-contract", "--conversation-id", "cid_30", "--project-root", str(repo)], "{}", env, repo)
    bad_pay = json.dumps({"tool_name": "run_command", "tool_input": {"CommandLine": 'echo x > "NK Proget/Online/x.py"'}})
    rc_bad, out_bad = _run_hook_cli(["write-gate", "--event", "PreToolUse", "--native-contract", "--conversation-id", "cid_30", "--project-root", str(repo)], bad_pay, env, repo)
    ro_pay = json.dumps({"tool_name": "read_file", "tool_input": {"AbsolutePath": str(repo / "scripts" / "app.py")}})
    wr_pay = json.dumps({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / "scripts" / "app.py")}})
    rc_ro, out_ro = _dispatch_inproc(cd, hooks_tmp, env, ro_pay, subcommand="write-gate", native_contract=True, conversation_id="cid_30", project_root=str(repo))
    rc_mal, out_mal = _dispatch_inproc(cd, hooks_tmp, env, "{broken", subcommand="write-gate", native_contract=True, conversation_id="cid_30", project_root=str(repo))
    rc_sh, out_sh = _dispatch_inproc(cd, hooks_tmp, env, wr_pay, subcommand="write-gate", shadow=True, native_contract=True, conversation_id="cid_30", project_root=str(repo))
    rc_se, out_se = _dispatch_inproc(cd, hooks_tmp, env, wr_pay, subcommand="write-gate", strict_external=True, native_contract=True, conversation_id="cid_30", project_root=str(repo))

    jio._write_json_atomic_safe(hooks_tmp / "nk_hooks" / "fasttrack_cid_30.json", {"streak": 35})
    hg = load_nk_script_module("nk_hook_gate")
    monkeypatch.setattr(hg, "_FAST_D4_MARKERS", tuple(m for m in hg._FAST_D4_MARKERS if m != "appdata"))
    rc_ft, ft_out, rc_iro, iro_raw = _run_ft_and_inline_ro(cd, hg, tmp_path, hooks_tmp, repo, ro_pay)
    assert (rc_ss, out_ss, rc_bad, out_bad["decision"], (hooks_tmp / "nk_hooks" / "cid_30_integrity.json").is_file()) == (0, {}, 0, "deny", True)
    assert ([rc_ro, rc_mal, rc_sh, rc_se], out_ro["decision"], out_mal["decision"], out_sh["decision"], out_se["decision"]) == ([0] * 4, "allow", "deny", "allow", "deny")
    assert (rc_ft, "injectSteps" in ft_out, rc_iro, json.loads(iro_raw)["decision"]) == (0, True, 0, "allow")


# --- Group 3: Write-Gate -S Flag, Governance Override & Sublanes ---


def _run_s_flag_and_sublanes(repo: Path, tmp_path: Path, key_t: Path, key_gov: Path, ok_cmd: str, swd: Any, lwg: Any, register_lane: Any, release_lane: Any, compute_staging_manifest_sha256: Any) -> Tuple[bool, str, Dict[str, Any], str]:
    from _internal.nk_common.io import canonical_json_bytes

    with _env_ctx(NK_GOVERNANCE_HMAC_KEY_PATH=str(key_gov), NK_ALLOW_GOVERNANCE_OVERRIDE="1", NK_TENSOR_RSI_HMAC_KEY_PATH=str(key_t)):
        ov_ok = swd._is_authorized_governance_override_cmd(ok_cmd, repo)
        ov_deny = swd._check_governance_override_denial("python scripts/x.py --allow-governance-override", "python scripts/x.py --allow-governance-override", repo)["reason_code"]
        sub_dir = repo / ".staging" / "lanes" / "lane_b_sub"
        (sub_dir / "scripts").mkdir(parents=True)
        (repo / ".staging" / "lanes" / "CON").mkdir(parents=True)
        register_lane(repo, "lane_b", "cid_b")
        register_lane(repo, "lane_b_sub", "cid_b")
        try:
            s_body = {"session_id": "S1", "lane_id": "lane_b_sub", "accepted": True, "issued_at": time.time() - 1.0, "expires_at": time.time() + 300.0, "staging_manifest_sha256": compute_staging_manifest_sha256(sub_dir, exclude_lanes=False)}
            s_body["hmac_sha256"] = hmac.new(b"z" * 32, canonical_json_bytes(s_body), hashlib.sha256).hexdigest()
            (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_b_sub.json").write_text(json.dumps(s_body), encoding="utf-8")
            con_ok = lwg.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --consolidate-sublanes --parent-lane lane_b", repo, "cid_b", lambda _w, r: [r])
            con_deny = lwg._check_consolidate_sublanes_gate(repo, "CON", "cid_other")["reason_code"]
        finally:
            release_lane(repo, "lane_b_sub", None, force=True)
            release_lane(repo, "lane_b", None, force=True)
    return ov_ok, ov_deny, con_ok, con_deny


def test_g2_int_write_gate_s_flag_override_and_lanes(tmp_path: Path, isolated_nk_ws_factory: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-021][C-022][C-024][C-025][C-029][C-076][C-082][C-083] Copre -S -B -u ACTIVE.json, -I -S path ext, HMAC override e sublanes."""
    import _internal
    import _internal.nk_hook_gate as nhg
    from _internal.nk_common.io import canonical_json_bytes, compute_staging_manifest_sha256
    from _internal.nk_common.lane_registry import register_lane, release_lane
    from _internal.nk_hook_gate import lane_write_guard as lwg, shell_write_detector as swd
    from _internal.win32_2pc_engine.governance_auth import ensure_governance_hmac_key, mint_governance_token

    env, _hooks, _ = isolated_nk_ws_factory("wd2_s")
    repo = _make_g2_repo(tmp_path, "wd2_repo")
    (repo / "scripts" / "win32_2pc_engine.py").write_text("X = 1\n", encoding="utf-8")
    (repo / ".staging" / "ok.py").write_text("OK = 1\n", encoding="utf-8")
    key_t = tmp_path / "wd2_t.key"
    key_t.write_bytes(b"z" * 32)
    env["LOCALAPPDATA"] = str(tmp_path / "wd2_la")
    env["NK_TENSOR_RSI_HMAC_KEY_PATH"] = str(key_t)
    (tmp_path / "wd2_la").mkdir(parents=True)
    body = {"session_id": "S_WD2", "accepted": True, "issued_at": time.time() - 1.0, "expires_at": time.time() + 300.0, "staging_manifest_sha256": compute_staging_manifest_sha256(repo / ".staging", exclude_lanes=True)}
    body["hmac_sha256"] = hmac.new(b"z" * 32, canonical_json_bytes(body), hashlib.sha256).hexdigest()
    (repo / "nk_tracking" / "tensor_sessions" / "ACTIVE.json").write_text(json.dumps(body), encoding="utf-8")

    hk = _resolve_hook_gate_script()
    cases = [
        ({"tool_name": "run_command", "tool_input": {"CommandLine": 'python -c "import win32_2pc_engine"'}}, "deny"),
        ({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(tmp_path / "wd2_la" / "nk_hub" / "k.key")}}, "deny"),
        ({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / ".staging" / "ok.py")}}, "allow"),
        ({"tool_name": "run_command", "tool_input": {"CommandLine": "python scripts/win32_2pc_engine.py --promote-staging --repo-root . --milestone M1"}}, "allow"),
    ]
    code = f"import sys; sys.path.insert(0, {str(hk.parent)!r}); import nk_hook_gate as hg; from pathlib import Path; r = Path({str(repo)!r}); assert 'pydantic' not in sys.modules and all(hg.evaluate_pre_tool_use(p, project_root=r, conv_id='cid_s').get('decision', 'allow') == exp for p, exp in {cases!r})"
    proc = subprocess.run([sys.executable, "-S", "-B", "-u", "-c", code], text=True, capture_output=True, env=env, cwd=str(repo), timeout=20)
    key_gov = ensure_governance_hmac_key(tmp_path / "gov.key")
    stg_sha = compute_staging_manifest_sha256(repo / ".staging", reject_symlinks=True, exclude_lanes=True)
    tok = mint_governance_token("valid reason 123", key_path=key_gov, token_version="v2", staging_manifest_sha256=stg_sha)
    ok_cmd = f'python "{repo / "scripts" / "win32_2pc_engine.py"}" --repo-root "{repo}" --allow-governance-override --override-reason "valid reason 123" --governance-token "{tok}"'
    ov_ok, ov_deny, con_ok, con_deny = _run_s_flag_and_sublanes(repo, tmp_path, key_t, key_gov, ok_cmd, swd, lwg, register_lane, release_lane, compute_staging_manifest_sha256)
    base_a, base_b = tmp_path / "ov_a", tmp_path / "ov_b"
    (base_a / "_internal" / "nk_hook_gate").mkdir(parents=True)
    (base_b / "_internal").mkdir(parents=True)
    monkeypatch.setattr(sys, "path", [str(base_a), str(base_b)])
    pkg_ext = _internal._extend_pkg_path([str(base_a / "_internal")], "_internal")
    sub_ext = nhg._extend_subpkg_path([str(base_a / "_internal" / "nk_hook_gate")], "_internal.nk_hook_gate")
    p_np = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", "-c", f"import sys; sys.path[:0]={[str((WORKSPACE_ROOT / 'scripts').resolve())]!r}; import _internal, _internal.nk_hook_gate; print('pkgutil' in sys.modules)"], capture_output=True, text=True, timeout=15)
    assert (proc.returncode, ov_ok, ov_deny, con_ok, con_deny) == (0, True, "UNAUTHORIZED_GOVERNANCE_OVERRIDE", {}, "LANE_OWNERSHIP_DENIED")
    assert (len(pkg_ext), len(sub_ext), p_np.returncode, p_np.stdout.strip()) == (2, 1, 0, "False")


# --- Group 4: ACS FastGuard Z0..Z3, Compaction Reset & Resume ---


def _run_acs_compact_resume(ev: Any, repo: Path, hooks_d: Path, bargs: List[str], tp_cmp: Path, now_box: List[float]) -> Tuple[int, str, int, str, int, str]:
    with _env_ctx(NK_HOOKS_TEMP_DIR=str(hooks_d)):
        with _stdio_ctx("{}") as buf_p:
            rc_post = ev.main(["--event", "PostInvocation", *bargs])
        tp_cmp.write_text(json.dumps({"type": "USER_INPUT", "content": "/compact"}) + "\n", encoding="utf-8")
        now_box[0] += 120.0
        with _stdio_ctx("{}") as buf_1:
            rc_p1 = ev.main(["--event", "PreInvocation", *bargs])
        _append_jsonl(tp_cmp, {"type": "USER_INPUT", "content": "/compact procedi"})
        with _stdio_ctx("{}") as buf_2:
            rc_p2 = ev.main(["--event", "PreInvocation", *bargs])
    return rc_post, buf_p.getvalue(), rc_p1, buf_1.getvalue(), rc_p2, buf_2.getvalue()


def test_g2_int_acs_fastguard_z0_z3_and_compact_resume(tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026][C-028][C-083] Copre pre_invocation Z0..Z3, compaction epoch, RMW retry e PAUSED_COMPACT resume."""
    from _internal.nk_common import lane_registry as lr, oracle_lock as aq
    from _internal.nk_hook_gate import pre_invocation as ev, pre_invocation_anchors as fg_a, pre_invocation_state as srw

    repo = _make_g2_repo(tmp_path, "acs_repo")
    cfg_src = WORKSPACE_ROOT / "nk_genome" / "configs" / "saturation_thresholds.json"
    (repo / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(cfg_src.read_text(encoding="utf-8"), encoding="utf-8")
    hg = load_nk_script_module("nk_hook_gate")
    tp = tmp_path / "tp_acs.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "si"}, {"type": "MODEL_RESPONSE", "input_tokens": 235_000, "cache_read_tokens": 0})
    rc0, out0, _ = call_script_main_captured(hg, ["pre-invocation", "--event", "PreInvocation", "--conversation-id", "cid_26", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    _append_jsonl(tp, {"type": "MODEL_RESPONSE", "usage": {"input_tokens": 180_000, "cache_read_tokens": 75_000}})
    rc1, out1, _ = call_script_main_captured(hg, ["pre-invocation", "--event", "PreInvocation", "--conversation-id", "cid_26", "--project-root", str(repo), "--transcript", str(tp)], "{}")
    _append_jsonl(tp, {"type": "COMPACTION", "source": "USER"}, {"type": "COMPACTION", "source": "SYSTEM", "compacted": True}, {"type": "MODEL_RESPONSE", "input_tokens": 2_000, "cache_read_tokens": 0})
    rc2, out2, _ = call_script_main_captured(hg, ["pre-invocation", "--event", "PreInvocation", "--conversation-id", "cid_26", "--project-root", str(repo), "--transcript", str(tp)], "{}")

    now_box, calls, orig_rep = [1_750_000_000.0], [0], os.replace
    monkeypatch.setattr(srw.time, "sleep", lambda _s: None)
    monkeypatch.setattr(srw.os, "replace", lambda s, d: (calls.__setitem__(0, calls[0] + 1), (_ for _ in ()).throw(OSError(13, "busy")) if calls[0] == 1 else orig_rep(s, d))[-1])
    monkeypatch.setattr(fg_a, "_resolve_handoff_script", lambda: None)
    monkeypatch.setattr(lr.time, "time", lambda: now_box[0])

    hooks_d = isolated_nk_env / "nk_hooks_env" / "nk_hooks"
    hooks_d.mkdir(parents=True, exist_ok=True)
    aq.save_queue_state(repo, {"queue_id": "q_cmp", "conv_id": "cid_cmp", "status": "RUNNING", "pending_lanes": ["l1"]})
    lr.register_lane(repo, "l1", "cid_cmp", authorized_cids=["cid_child_1"], lease_ttl_sec=60.0, base_repo_seq=0)
    (hooks_d / "fastguard_cid_cmp.json").write_text(json.dumps({"last_granted_prompt_sha": "a" * 64, "last_granted_brief_id": "br1"}), encoding="utf-8")
    tp_cmp = tmp_path / "tp_cmp.jsonl"
    _append_jsonl(tp_cmp, {"type": "USER_INPUT", "content": "procedi"}, {"input_tokens": 495_000, "pad": "x" * 120})
    bargs = ["--native-contract", "--conversation-id", "cid_cmp", "--project-root", str(repo), "--transcript", str(tp_cmp)]
    rc_post, out_p, rc_p1, out_1, rc_p2, out_2 = _run_acs_compact_resume(ev, repo, hooks_d, bargs, tp_cmp, now_box)
    rec = lr.get_lane_record(repo, "l1", redact_owner=False) or {}
    assert (rc0, json.loads(out0), rc1, "[ACS-Z1 SOFT-FOLDING]" in json.loads(out1)["systemMessage"], rc2, "[RULE-REHYDRATE]" in json.loads(out2)["systemMessage"]) == (0, {}, 0, True, 0, True)
    assert (rc_post, "/compact" in out_p, rc_p1, "[RULE-REHYDRATE]" in out_1, rc_p2, "[S-OMEGA-COMPACT-RESUMED]" in out_2) == (0, True, 0, True, 0, True)
    assert (aq.load_queue_state(repo, "cid_cmp")["status"], rec.get("lease_expires_at", 0.0) > now_box[0], rec.get("child_cids")) == ("RUNNING", True, ["cid_child_1"])


# --- Group 5: Stop Evidence Resumed Offset, Subagent Guard & Unlink ---


def test_g2_int_stop_evidence_resumed_and_idle_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-026] Copre stop_evidence: resumed offset, tail > 512KB, subagent/WAL cooldown e OSError unlink."""
    from _internal.nk_hook_gate import json_io as jio, stop_evidence as se

    repo = _make_g2_repo(tmp_path, "se_repo")
    with _env_ctx(NK_HOOKS_TEMP_DIR=None, TEMP=str(tmp_path / "se_tmp")):
        hooks_dir = Path(jio._get_hooks_temp_dir_str())
        tp = tmp_path / "tp_res.jsonl"
        tp.write_text(json.dumps({"input_tokens": 500}) + "\n", encoding="utf-8")
        jio._write_json_atomic_safe(hooks_dir / "fastguard_cid_se.json", {"byte_offset": tp.stat().st_size, "last_actual_tokens": 500, "steps": 2, "compaction_epoch": 1})
        res_same = se._stop_read_tokens_and_epoch(tp, "cid_se")
        _append_jsonl(tp, {"type": "COMPACTION", "source": "SYSTEM", "compacted": True}, {"actual_context_tokens": 900})
        res_adv = se._stop_read_tokens_and_epoch(tp, "cid_se")
        big_tp = tmp_path / "big_se.jsonl"
        big_tp.write_text((json.dumps({"input_tokens": 42, "pad": "a" * 4096}) + "\n") * 140, encoding="utf-8")
        res_big = se._stop_read_tokens_and_epoch(big_tp, "cid_big")

        fake_tp = tmp_path / "sub_tp.jsonl"
        fake_tp.write_text('{"input_tokens": 200000}\n', encoding="utf-8")
        monkeypatch.setitem(sys.modules, "nk_transcript_tools", SimpleNamespace(locate_transcript=lambda _r, _c: ({"transcript_path": str(fake_tp)}, 0), is_subagent_transcript_file=lambda _p: True))
        se._maybe_spawn_stop_idle_checkpoint("cid_se", repo, None, {})
        monkeypatch.delitem(sys.modules, "nk_transcript_tools", raising=False)
        (repo / ".wal").mkdir(parents=True, exist_ok=True)
        (repo / ".wal" / "busy.wal").write_text("1", encoding="utf-8")
        se._maybe_spawn_stop_idle_checkpoint("cid_c", repo, tp, {})
        r_file = tmp_path / "r_unlink.json"
        r_file.write_text('{"count": 1}', encoding="utf-8")
        with monkeypatch.context() as mp:
            mp.setattr(Path, "unlink", lambda *_a, **_k: (_ for _ in ()).throw(OSError("busy")))
            unlink_fail = se._unlink_retry_file_safe(r_file, lambda _p: False)
        sh_calls: List[Any] = []
        rc_sh = se._emit_stop_warn_or_retry(SimpleNamespace(shadow=True, enforce_stop=False, native_contract=True, event="Stop"), r_file, "h", "w", lambda p: json.loads(p.read_text(encoding="utf-8")), lambda *_a: None, lambda _p: False, lambda *a: sh_calls.append(a), "c_s")
    assert (res_same, res_adv, res_big) == ((500, 2, 1), (900, 1, 2), (42, 126, 0))
    assert (se._stop_is_batch_mutex_or_wal_busy([repo]), unlink_fail, rc_sh, len(sh_calls), not (hooks_dir / "stop_ckpt_cid_c.json").exists()) == (True, False, 0, 1, True)


# --- Group 6: VSR CLI Shards & Handoff V2 / T12 E2E ---


def _run_vsr_cli_batch(rc: Any, tmp_path: Path) -> List[int]:
    with _env_ctx(NK_HOOKS_TEMP_DIR=str(tmp_path / "vsr_h" / "nk_hooks"), NK_CONVERSATION_ID=None, ANTIGRAVITY_CONVERSATION_ID=None, TEMP=str(tmp_path / "vsr_t")):
        base = dict(test=False, lane_id="g2", prompt_file=None, stdin=False, classify_prompt=None, prompt="Verifica lo stato in sola lettura.", positional_prompt=[], validate_generated_prompt=None, mode=None, json=False, meta_prompt_gate=False, no_gate=False, files=None, compact=False, force_gate=False, changed_lines=None, conversation_id="cid_v2", discovery_check=False, capsule=False, transcript=None)
        return [
            rc.dispatch_router_cli(SimpleNamespace(**{**base, "test": True})),
            rc.dispatch_router_cli(SimpleNamespace(**{**base, "validate_generated_prompt": "__USE_PROMPT__", "json": True})),
            rc.dispatch_router_cli(SimpleNamespace(**{**base, "meta_prompt_gate": True, "compact": False})),
            rc.dispatch_router_cli(SimpleNamespace(**{**base, "meta_prompt_gate": True, "compact": True})),
            rc.dispatch_router_cli(SimpleNamespace(**{**base, "files": ["scripts/nk_hook_gate.py"], "mode": "mode_a", "changed_lines": 10})),
            rc.dispatch_router_cli(SimpleNamespace(**{**base, "classify_prompt": "spiega architettura", "capsule": True})),
        ]


def test_g2_int_vsr_cli_shards_and_handoff_e2e(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-027][C-028][C-029] Copre dispatch_router_cli, shard manifest rehydration e HANDOFF_V2/T12."""
    from _internal.nk_common.epistemic_firewall_rules import HANDOFF_V2_END_PASSIVE, HANDOFF_V2_START_PASSIVE, T12_END, T12_START, compute_envelope_sha256_stdlib
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc, prompt_linter as pl, router_core as rc, stt_normalize as dm

    repo = _make_g2_repo(tmp_path, "vsr_repo")
    (repo / "nk_genome" / "shards").mkdir(parents=True)
    (repo / ".staging" / "nk_genome" / "shards").mkdir(parents=True)
    (repo / "nk_genome" / "shards" / "dom04.json").write_text(json.dumps({"domain": {"domain_id": "DOM-04", "name": "AUDIT_DAST_AND_RCA", "primary_skill": "NK-Security-Auditor", "keywords": ["sast_probe"]}, "skills_index": {"NK-Security-Auditor": {"sector": "SEC"}}, "scripts_index": {"win32_2pc_engine.py": {"domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL"}}, "intent_dispatch_table": {"_routes": [["NK-Security-Auditor", "mode_d", ["cove_audit"]]], "solo_str": "mode_d"}}), encoding="utf-8")
    (repo / ".staging" / "nk_genome" / "shards" / "bad.json").write_text("{corrupt", encoding="utf-8")
    (repo / ".staging" / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"shards": {"DOM-04": "shards/dom04.json", "DOM-01": "shards/bad.json"}}), encoding="utf-8")

    rcs = _run_vsr_cli_batch(rc, tmp_path)
    out = capsys.readouterr().out
    stub = SimpleNamespace(workspace_root=repo, staging_dir=repo / ".staging", DISCOVERY_KEYWORDS=("scamper",), _load_registry_manifest=lambda: dm.load_registry_manifest_impl(stub))
    m1 = dm.load_registry_manifest_impl(stub)
    env_obj: Dict[str, Any] = {"schema_version": "2.0.0", "handoff_id": "H-1", "manifest": {"timestamp": "2026-11-29T00:00:00Z", "mode": "PASSIVE_STANDBY"}, "state_sha256": "a" * 64, "external_live_calls_prohibited": True, "payload": {"handoff_mode": "PASSIVE_STANDBY", "transcript_raw_jsonl_included": False, "ecosystem_repos": [{"repo_id": "NK_Hub", "repo_root": ".", "state_sha256": "b" * 64}]}}
    env_obj["envelope_sha256"] = compute_envelope_sha256_stdlib(env_obj)
    v2_ok = f"{HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(env_obj)}\n```\n{HANDOFF_V2_END_PASSIVE}"
    assert (rcs, "[L0-COMPACT]" in out, "[META-PROMPT-GATE]" in out, "DOM-04" in m1["domains"]) == ([0] * 6, True, True, True)
    assert (rc.resolve_domain_from_manifest_impl(stub, "audit win32_2pc_engine.py")["domain_id"], arc.load_prewarmed_capsule_impl(SimpleNamespace(workspace_root=repo, staging_dir=repo / ".staging"))["status"]) == ("DOM-04", "EMPTY")
    assert (pl.is_passive_state_handoff(v2_ok), pl.is_passive_state_handoff(f"{T12_START}\n### 1. Stato\nNon modificare.\n{T12_END}"), pl.is_passive_state_handoff(f"{T12_START}\nModifica il file adesso.\n{T12_END}")) == (True, True, False)


# --- Group 7: Sovereign MCP JSON-RPC, EX-06 Gov Lock & Broker Worker ---


def _run_mcp_rpc_init(mcp_py: Path, repo: Path, sub_env: Dict[str, str], expected_tools: Any) -> Tuple[int, bool, str]:
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "nk_session_grant_control", "arguments": {"action": "status", "conv_id": "c_rpc"}}},
    ]
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(mcp_py), "--repo-root", str(repo)], input="\n".join(json.dumps(r) for r in reqs) + "\n", text=True, encoding="utf-8", capture_output=True, env=sub_env, cwd=tempfile.gettempdir(), timeout=30)
    resps = {r["id"]: r for r in (json.loads(line) for line in proc.stdout.splitlines() if line.strip())}
    tools_ok = {t["name"] for t in resps[2]["result"]["tools"]} == set(expected_tools)
    return proc.returncode, tools_ok, resps[3]["result"]["structuredContent"]["status"]


def _run_mcp_exec_and_worker(mcp: Any, he: Any, repo: Path, sub_env: Dict[str, str], verify_report_payload: Any) -> Tuple[Any, ...]:
    orig_path, orig_meta = list(sys.path), list(sys.meta_path)
    try:
        with _env_ctx(LOCALAPPDATA=sub_env["LOCALAPPDATA"], NK_GOVERNANCE_HMAC_KEY_PATH=sub_env["NK_GOVERNANCE_HMAC_KEY_PATH"], NK_REPORT_SIGNING_HMAC_KEY_PATH=sub_env["NK_REPORT_SIGNING_HMAC_KEY_PATH"], NK_COMMAND_LEDGER_PATH=sub_env["NK_COMMAND_LEDGER_PATH"], ROGUE_SECRET_VAR="leak"):
            clean_env = he.build_clean_env(repo)
            blk = he.adapt_broker_receipt(repo, {"status": "REQUIRES_HUMAN_TIER_C", "reason": "tc"}, conv_id="c_he", lane_id="l1")
            blk_ok = verify_report_payload("mcp", blk, repo)[0]
            r_ok = he.run_sandboxed_cmd([sys.executable, "-c", "print('{\"ok\":true}')"], repo, timeout_sec=10.0)
            r_miss = he.run_sandboxed_cmd(["__nonexistent_nk_binary_xyz__"], repo, timeout_sec=5.0)
            with _stdio_ctx("[]") as buf_bad:
                rc_bad = mcp._run_broker_worker(repo, repo / "scripts")
            with _stdio_ctx(json.dumps({"repo_root": str(repo), "conv_id": "cid_w", "dry_run": True})) as buf_ok:
                rc_ok = mcp._run_broker_worker(repo, repo / "scripts")
            (repo / "scripts" / "pkg" / "a.py").write_text("TAMPERED\n", encoding="utf-8")
            with _stdio_ctx(json.dumps({"repo_root": str(repo), "conv_id": "cid_t", "dry_run": True})):
                rc_tamp = mcp._run_broker_worker(repo, repo / "scripts")
    finally:
        sys.path[:] = orig_path
        sys.meta_path[:] = orig_meta
    return clean_env, blk_ok, r_ok, r_miss, rc_bad, buf_bad.getvalue().strip(), rc_ok, buf_ok.getvalue().strip(), rc_tamp


def test_g2_int_somega_mcp_jsonrpc_exec_and_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-076] Copre JSON-RPC 2.0 (-I -S -B -u), handlers_exec, EX-06 gov lock HMAC e --broker-worker."""
    from _internal.nk_common.command_ledger import verify_report_payload
    from _internal.nk_hook_gate.orchestration_gate import _SOVEREIGN_MCP_TOOLS
    from _internal.nk_sovereign_mcp import handlers_exec as he, token_broker as tb

    repo, sub_env, _keys_dir = _setup_mcp_repo(tmp_path, "rpc_e2e")
    rpc_rc, tools_ok, st_rpc = _run_mcp_rpc_init(repo / "scripts" / "nk_sovereign_mcp.py", repo, sub_env, _SOVEREIGN_MCP_TOOLS)
    mcp = load_nk_script_module("nk_sovereign_mcp")
    monkeypatch.setattr(tb.TokenBroker, "evaluate_and_promote", staticmethod(lambda *_a, **_kw: {"status": "OK", "exit_code": 0}))
    clean_env, blk_ok, r_ok, r_miss, rc_bad, out_bad, rc_ok, out_ok, rc_tamp = _run_mcp_exec_and_worker(mcp, he, repo, sub_env, verify_report_payload)
    assert (rpc_rc, tools_ok, st_rpc, "ROGUE_SECRET_VAR" not in clean_env, blk_ok, r_ok["exit_code"], r_miss["exit_code"]) == (0, True, "OK", True, True, 0, 127)
    assert (rc_bad, json.loads(out_bad)["status"], rc_ok, json.loads(out_ok)["status"], rc_tamp) == (1, "ERROR", 0, "OK", 1)


# --- Group 8: Sovereign MCP Handlers Queue & Locale Confinement ---


def _run_handlers_queue_and_confine(hc: Any, sgs: Any, repo: Path, kp: Path, loc_app: Path, onl_app: Path, tmp_path: Path) -> Tuple[Any, ...]:
    with _env_ctx(NK_REPORT_SIGNING_HMAC_KEY_PATH=str(kp), NK_SESSION_GRANT_HMAC_KEY_PATH=str(kp), NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH=str(kp), NK_COMMAND_LEDGER_PATH=str(tmp_path / "hc_led.jsonl"), LOCALAPPDATA=str(tmp_path / "hc_la")):
        sgs.issue_session_grant(repo, "c2", "a" * 64, "a" * 64, key_path=kp)
        dast_res = hc.dispatch_tool_call("nk_verify_nvme", {"action": "dast_sandbox", "lane_id": "l1", "verify_holdout": True}, repo)
        pr_blk = hc.dispatch_tool_call("nk_promote_and_refreeze", {"conv_id": "c2", "lane_id": "l1", "dry_run": True}, repo)
        pr_ok = hc.dispatch_tool_call("nk_promote_and_refreeze", {"conv_id": "c2", "lane_id": "l1", "dry_run": False}, repo)
        den_f = hc.dispatch_tool_call("nk_lane_ops", {"action": "lane-claim", "lane_id": "l1", "conv_id": "c_sec", "input": {"force": True}}, repo)
        den_mm = hc.dispatch_tool_call("nk_lane_ops", {"action": "lane-claim", "lane_id": "l1", "conv_id": "c_sec", "input": {"lane_id": "l2"}}, repo)
        q_init = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "conv_id": "c2", "wave": "W1", "pending_lanes": ["la"]}, repo)
        q_adv = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_advance", "conv_id": "c2", "lane_id": "la"}, repo)
        with _env_ctx(NK_COMMAND_LEDGER_PATH=str(tmp_path / "loc_led.jsonl")):
            ok_loc = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c2", "repo_root": str(loc_app)}, repo)
        den_onl = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c2", "repo_root": str(onl_app)}, repo)
        den_pct = hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "c2", "repo_root": "%TEMP%"}, repo)
    return dast_res, pr_blk, pr_ok, den_f, den_mm, q_init, q_adv, ok_loc, den_onl, den_pct


def test_g2_int_somega_mcp_handlers_queue_and_confine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-076] Copre 9 tool schema additionalProperties:False, handlers_core, queue writable e confinamento Locale."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_sovereign_mcp import handlers_core as hc

    assert (len(hc.TOOL_DEFINITIONS), all(t["inputSchema"].get("additionalProperties") is False for t in hc.TOOL_DEFINITIONS)) == (9, True)
    repo, kp = _make_g2_repo(tmp_path, "hc_e2e"), tmp_path / "hc.key"
    kp.write_bytes(b"s" * 32)
    cmds: List[List[str]] = []
    monkeypatch.setattr(hc, "run_sandboxed_cmd", lambda cmd, _r, **kw: cmds.append(list(cmd)) or {"exit_code": 0, "stdout": '{"ok":1}', "stderr": "", "timed_out": False, "parsed_json": {"ok": 1}})
    monkeypatch.setattr(hc.TokenBroker, "evaluate_and_promote", staticmethod(lambda _r, _c, **kw: {"status": {True: "REQUIRES_HUMAN_TIER_C", False: "OK"}[bool(kw.get("dry_run"))], "reason": "ok"}))

    loc_app, onl_app = tmp_path / "NK Proget" / "Locale" / "DemoApp", tmp_path / "NK Proget" / "Online" / "DemoApp"
    loc_app.mkdir(parents=True)
    onl_app.mkdir(parents=True)
    dast_res, pr_blk, pr_ok, den_f, den_mm, q_init, q_adv, ok_loc, den_onl, den_pct = _run_handlers_queue_and_confine(hc, sgs, repo, kp, loc_app, onl_app, tmp_path)
    assert (dast_res["status"], "--verify-holdout" in cmds[0], pr_blk["status"], pr_ok["status"]) == ("OK", True, "BLOCKED", "OK")
    assert (den_f["reason"], den_mm["reason"], q_init["status"], q_adv["details"]["queue_state"]["status"]) == ("force_forbidden_in_mcp", "lane_id_mismatch:l1!=l2", "OK", "COMPLETED")
    assert (ok_loc["status"], den_onl["status"], "unconfined_repo_root" in den_onl["reason"], den_pct["status"]) == ("OK", "DENIED", True, "DENIED")


# --- Group 9: Sovereign Git Push E2E & L2 Adversarial Vectors ---


def _run_git_push_flow(hc: Any, repo: Path, kp: Path, led_p: Path, tmp_path: Path) -> Tuple[Any, ...]:
    from _internal.nk_common.session_grant_store import issue_session_grant

    with _env_ctx(NK_REPORT_SIGNING_HMAC_KEY_PATH=str(kp), NK_SESSION_GRANT_HMAC_KEY_PATH=str(kp), NK_GOVERNANCE_HMAC_KEY_PATH=str(kp), NK_GIT_PUSH_LEDGER_PATH=str(led_p), NK_COMMAND_LEDGER_PATH=str(tmp_path / "gp_cmd.jsonl"), LOCALAPPDATA=str(tmp_path / "gp_la")):
        issue_session_grant(repo, "cid_gp", "a" * 64, "a" * 64, key_path=kp)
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
    return r_dry, dry_led_exists, r_frc, r_p1, r_dr, r_p2, r_p3, r_cb


def _collect_l2_redteam_vectors(repo: Path, tmp_path: Path, key_p: Path) -> List[bool]:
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
    return brk + tiers + stops + l0_d


def test_g2_int_somega_git_push_and_l2_redteam(tmp_path: Path) -> None:
    """[C-082][C-083] E2E reale nk_git_push (dry/force/drift/circuit breaker) + 46 vettori avversariali L2."""
    from _internal.nk_common.oracle_lock import scan_directory_lf_hashes, write_oracle_lock_manifest
    from _internal.nk_sovereign_mcp import handlers_core as hc

    repo, bare, led_p, kp = _make_g2_repo(tmp_path, "gp_e2e"), tmp_path / "bare.git", tmp_path / "gp_led.json", tmp_path / "gp.key"
    kp.write_bytes(b"s" * 32)
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(bare)], check=True, capture_output=True, text=True)
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", scan_directory_lf_hashes(repo / "scripts"), sign_hmac=True, hmac_key_path=kp)
    write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", scan_directory_lf_hashes(repo / "tests"))
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=nk", "-c", "user.email=nk@x.com", "commit", "-m", "init"], check=True, capture_output=True, text=True)
    r_dry, dry_led_exists, r_frc, r_p1, r_dr, r_p2, r_p3, r_cb = _run_git_push_flow(hc, repo, kp, led_p, tmp_path)
    rt = _collect_l2_redteam_vectors(_make_g2_repo(tmp_path, "rt_repo"), tmp_path, kp)
    assert (r_dry["status"], dry_led_exists, r_frc["reason"], r_p1["status"], r_dr["reason"], r_p2["status"], r_p3["status"], r_cb["reason"]) == ("OK", False, "GIT_PUSH_FORCE_PROTECTED_BRANCH_DENIED", "OK", "GIT_PUSH_LOCK_DRIFT_DENIED", "OK", "OK", "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED")
    assert all(rt) and len(rt) == 46
