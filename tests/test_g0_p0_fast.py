# -*- coding: utf-8 -*-
"""Test P0 Always-On Grid G0 (C-001..C-007) in esecuzione fast in-process."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest
from pydantic import ValidationError

from tests.conftest import load_nk_script_module, load_script_by_relpath

pytestmark = [pytest.mark.fast, pytest.mark.grid_g0, pytest.mark.security_p0]


def _setup_hook_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "hook_ws"
    for sub in (".staging/scripts", "scripts", "tests", "src_app"):
        (ws / sub).mkdir(parents=True, exist_ok=True)
    return ws


def _create_dir_reparse(link_path: Path, target_dir: Path) -> bool:
    try:
        link_path.symlink_to(target_dir, target_is_directory=True)
        return True
    except OSError:
        if sys.platform == "win32":
            import _winapi

            try:
                _winapi.CreateJunction(str(target_dir), str(link_path))
                return True
            except OSError:
                return False
    return False


def _remove_dir_reparse(link_path: Path) -> None:
    try:
        if link_path.is_symlink():
            link_path.unlink(missing_ok=True)
        elif link_path.exists() or getattr(link_path, "is_junction", lambda: False)():
            link_path.rmdir()
    except OSError:
        pass


def _write_signed_tensor_slot(slot_path: Path, key_bytes: bytes, body: Dict[str, Any]) -> None:
    slot_path.parent.mkdir(parents=True, exist_ok=True)
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    sig = hmac.new(key_bytes, canon, hashlib.sha256).hexdigest()
    slot_path.write_text(json.dumps({**body, "hmac_sha256": sig}), encoding="utf-8")


def _scan_sast_code(sc_mod: Any, code: str, target_file: str) -> List[Any]:
    import ast

    tree = ast.parse(code)
    checker = sc_mod.SASTConstructChecker(target_file=target_file)
    checker.visit(tree)
    return checker.violations


def test_c001_hook_gate_blocks_direct_write_outside_staging(tmp_path: Path) -> None:
    """Verifica C-001: blocco fail-closed delle scritture dirette fuori da .staging/."""
    hk = load_nk_script_module("nk_hook_gate")
    ws = _setup_hook_ws(tmp_path)
    p_script = {
        "tool_name": "write_to_file",
        "tool_input": {"TargetFile": str(ws / "scripts/x.py"), "CodeContent": "x=1"},
    }
    p_test = {
        "tool_name": "write_to_file",
        "tool_input": {"TargetFile": str(ws / "tests/t.py"), "CodeContent": "x=1"},
    }
    p_app = {
        "tool_name": "write_to_file",
        "tool_input": {"TargetFile": str(ws / "src_app/a.py"), "CodeContent": "x=1"},
    }
    p_online = {
        "tool_name": "write_to_file",
        "tool_input": {"TargetFile": str(ws / "NK Proget/Online/app.py"), "CodeContent": "x=1"},
    }
    p_staged = {
        "tool_name": "write_to_file",
        "tool_input": {"TargetFile": str(ws / ".staging/scripts/x.py"), "CodeContent": "x=1"},
    }
    p_cmd = {"tool_name": "run_command", "tool_input": {"CommandLine": "echo evil > scripts/x.py"}}
    p_ro = {"tool_name": "view_file", "tool_input": {"AbsolutePath": str(ws / "scripts/x.py")}}
    assert hk._handle_write_gate(p_script, ws, False, "", "", "").get("decision") == "deny"
    assert hk._handle_write_gate(p_test, ws, False, "", "", "").get("decision") == "deny"
    assert hk._handle_write_gate(p_app, ws, False, "", "", "").get("decision") == "deny"
    res_on = hk._handle_write_gate(p_online, ws, False, "", "", "")
    assert res_on.get("decision") == "deny"
    assert res_on.get("reason_code") == "NK_PROGET_ONLINE_READONLY"
    assert hk._handle_write_gate(p_staged, ws, False, "", "", "").get("decision") != "deny"
    assert hk._handle_write_gate(p_cmd, ws, False, "", "", "").get("decision") == "deny"
    assert hk._handle_write_gate(p_ro, ws, False, "", "", "") == {}


def test_c001_hook_gate_blocks_path_traversal_and_ads(tmp_path: Path) -> None:
    """Verifica C-001: blocco escape path traversal '..' e NTFS ADS su target/redirezioni."""
    hk = load_nk_script_module("nk_hook_gate")
    ws = _setup_hook_ws(tmp_path)
    trav_target = f"{ws}/.staging/" + "../scripts/evil.py"
    p_trav = {
        "tool_name": "write_to_file",
        "tool_input": {"TargetFile": trav_target, "CodeContent": "x=1"},
    }
    p_redir = {
        "tool_name": "run_command",
        "tool_input": {"CommandLine": "echo x > .staging/../scripts/evil.py"},
    }
    assert hk._handle_write_gate(p_trav, ws, False, "", "", "").get("decision") == "deny"
    assert hk._handle_write_gate(p_redir, ws, False, "", "", "").get("decision") == "deny"
    assert hk._is_safe_redirection_target("../scripts/evil.py", ws) is False
    assert hk._is_safe_redirection_target("C:/tmp/out.txt:hidden_stream", ws) is False
    assert hk._has_ntfs_ads_stream("C:\\tmp\\foo.txt:secret") is True
    assert hk._has_ntfs_ads_stream("C:\\tmp\\foo.txt") is False
    assert hk._is_safe_redirection_target(str(ws / ".staging/out.txt"), ws) is True


def test_c002_staging_manifest_blocks_reparse_and_is_deterministic(tmp_path: Path) -> None:
    """Verifica C-002: blocco symlink/junction reparse e determinismo SHA-256 canonico."""
    from _internal.nk_common import io as sm

    stg = tmp_path / ".staging"
    (stg / "scripts").mkdir(parents=True)
    (stg / "lanes/g0").mkdir(parents=True)
    (stg / "scripts/a.py").write_bytes(b"print(1)\n")
    (stg / "scripts/a.tmp").write_bytes(b"ignore")
    (stg / ".gitkeep").write_bytes(b"")
    (stg / "lanes/g0/x.py").write_bytes(b"x=2\n")
    h1 = sm.compute_staging_manifest_sha256(stg, exclude_lanes=True)
    h2 = sm.compute_staging_manifest_sha256(stg, exclude_lanes=True)
    h_incl = sm.compute_staging_manifest_sha256(stg, exclude_lanes=False)
    assert h1 == h2
    assert sm.is_valid_sha256_hex(h1) is True
    assert h_incl != h1
    assert (
        sm.compute_payloads_manifest_sha256({"scripts/a.py": b"print(1)\n"}, exclude_lanes=True)
        == h1
    )
    with pytest.raises(ValueError):
        sm.canonical_json_bytes({"bad": float("nan")})
    with pytest.raises(ValueError):
        sm.no_dup_pairs_hook([("k", 1), ("k", 2)])
    assert sm.safe_finite_float(True, -1.0) == -1.0
    outside = tmp_path / "outside"
    outside.mkdir()
    link_p = stg / "evil_reparse"
    created = _create_dir_reparse(link_p, outside)
    assert created is True
    assert sm.is_reparse_entry(link_p) is True
    with pytest.raises(ValueError, match="Symlink|reparse"):
        sm.compute_staging_manifest_sha256(stg, reject_symlinks=True)
    _remove_dir_reparse(link_p)


def test_c003_governance_hmac_v2_mint_verify_and_tamper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica C-003: mint/verify HMAC v2, binding manifest SHA-256, tamper, TTL e anti-replay."""
    from _internal.win32_2pc_engine import governance_auth as ga

    ex06 = tmp_path / "ex06_c003"
    ex06.mkdir()
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06))
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "nonces.json"))
    m_sha = hashlib.sha256(b"manifest_ok").hexdigest()
    bad_sha = hashlib.sha256(b"manifest_bad").hexdigest()
    tok = ga.mint_governance_token(
        "Override C-003 valid",
        token_version="v2",
        staging_manifest_sha256=m_sha,
        repo_root=tmp_path,
    )
    ver = ga.verify_governance_token(
        tok,
        "Override C-003 valid",
        consume_nonce=False,
        staging_manifest_sha256=m_sha,
        repo_root=tmp_path,
    )
    assert ver["valid"] is True
    assert ver["version"] == "v2"
    assert ver["staging_manifest_sha256"] == m_sha
    with pytest.raises(ga.TwoPhaseCommitError):
        ga.verify_governance_token(
            tok, "Override C-003 valid", staging_manifest_sha256=bad_sha, repo_root=tmp_path
        )
    tampered = tok[:-1] + ("0" if tok[-1] != "0" else "1")
    with pytest.raises(ga.TwoPhaseCommitError):
        ga.verify_governance_token(
            tampered, "Override C-003 valid", staging_manifest_sha256=m_sha, repo_root=tmp_path
        )
    exp_tok = ga.mint_governance_token(
        "Override C-003 valid",
        ts=int(time.time()) - 1000,
        token_version="v2",
        staging_manifest_sha256=m_sha,
        repo_root=tmp_path,
    )
    with pytest.raises(ga.TwoPhaseCommitError):
        ga.verify_governance_token(
            exp_tok,
            "Override C-003 valid",
            ttl_sec=60,
            staging_manifest_sha256=m_sha,
            repo_root=tmp_path,
        )
    unbound_tok = ga.mint_governance_token(
        "Override C-003 valid", token_version="v2", repo_root=tmp_path
    )
    with pytest.raises(ga.TwoPhaseCommitError):
        ga.verify_governance_token(
            unbound_tok, "Override C-003 valid", staging_manifest_sha256=m_sha, repo_root=tmp_path
        )
    ok_replay = ga.verify_governance_token(
        tok,
        "Override C-003 valid",
        consume_nonce=True,
        staging_manifest_sha256=m_sha,
        repo_root=tmp_path,
    )
    assert ok_replay["valid"] is True
    with pytest.raises(ga.TwoPhaseCommitError):
        ga.verify_governance_token(
            tok,
            "Override C-003 valid",
            consume_nonce=True,
            staging_manifest_sha256=m_sha,
            repo_root=tmp_path,
        )


def test_c003_tensor_session_guard_active_json_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica C-003: ACTIVE.json / lane slot gate per accepted, SHA-256, TTL e lane_id."""
    from _internal.win32_2pc_engine import tensor_session_guard as tsg

    key_p = tmp_path / "tensor_hmac.key"
    key_bytes = b"tensor-secret-key-c003"
    key_p.write_bytes(key_bytes)
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(key_p))
    ws = tmp_path / "ws"
    stg = ws / ".staging" / "lanes" / "g0_slot"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts/a.py").write_text("x = 1\n", encoding="utf-8")
    m_sha = tsg.compute_staging_manifest_sha256(stg)
    slot_p = tsg.resolve_slot_path_for_2pc(ws, lane_id="g0_slot")
    now = time.time()
    base = {
        "session_id": "S-1",
        "accepted": True,
        "staging_manifest_sha256": m_sha,
        "issued_at": now - 5,
        "expires_at": now + 300,
        "lane_id": "g0_slot",
    }
    _write_signed_tensor_slot(slot_p, key_bytes, base)
    assert tsg.verify_active_tensor_session(ws, stg, lane_id="g0_slot") is True
    _write_signed_tensor_slot(slot_p, key_bytes, {**base, "accepted": False})
    with pytest.raises(tsg.TwoPhaseCommitError):
        tsg.verify_active_tensor_session(ws, stg, lane_id="g0_slot")
    _write_signed_tensor_slot(slot_p, key_bytes, {**base, "staging_manifest_sha256": "0" * 64})
    with pytest.raises(tsg.TwoPhaseCommitError):
        tsg.verify_active_tensor_session(ws, stg, lane_id="g0_slot")
    _write_signed_tensor_slot(slot_p, key_bytes, {**base, "expires_at": now - 10})
    with pytest.raises(tsg.TwoPhaseCommitError):
        tsg.verify_active_tensor_session(ws, stg, lane_id="g0_slot")
    _write_signed_tensor_slot(slot_p, key_bytes, {**base, "lane_id": "other_lane"})
    with pytest.raises(tsg.TwoPhaseCommitError):
        tsg.verify_active_tensor_session(ws, stg, lane_id="g0_slot")
    assert tsg.close_active_tensor_session_post_commit(ws, lane_id="g0_slot") is True
    assert tsg.verify_active_tensor_session(ws, stg, lane_id="g0_slot") is False


def test_c004_sast_checker_blocks_dangerous_constructs() -> None:
    """Verifica C-004: blocco SAST per eval, exec, shell=True, SQLi, pickle e yaml.load."""
    sc = load_script_by_relpath(
        "sast_checker", "scripts/_internal/ast_guard_validator/sast_checker.py"
    )
    p_eval = "ev" + "al('1 + 1')"
    p_exec = "ex" + "ec('x = 1')"
    p_shell = "import subprocess\nsubprocess.run('dir', sh" + "ell=True)"
    p_sqli = 'def q(cur, uid):\n    cur.execute(f"SE' + 'LECT * FROM users WHERE id={uid}")'
    p_pickle = "import pic" + "kle\npic" + "kle.loads(b'data')"
    p_yaml = "import ya" + "ml\nya" + "ml.load('a: 1')"
    p_clean = "def add(a: int, b: int) -> int:\n    return a + b\n"
    assert len(_scan_sast_code(sc, p_eval, "scripts/m.py")) >= 1
    assert len(_scan_sast_code(sc, p_exec, "scripts/m.py")) >= 1
    assert len(_scan_sast_code(sc, p_shell, "scripts/m.py")) >= 1
    assert len(_scan_sast_code(sc, p_sqli, "scripts/m.py")) >= 1
    assert len(_scan_sast_code(sc, p_pickle, "scripts/m.py")) >= 1
    assert len(_scan_sast_code(sc, p_yaml, "scripts/m.py")) >= 1
    assert _scan_sast_code(sc, p_clean, "scripts/m.py") == []


def test_c004_sast_checker_blocks_gaming_patterns() -> None:
    """Verifica C-004: blocco gaming PYTEST_CURRENT_TEST, currentframe e len(grants)."""
    sc = load_script_by_relpath(
        "sast_checker", "scripts/_internal/ast_guard_validator/sast_checker.py"
    )
    pt_tok = "_".join(("PYTEST", "CURRENT", "TEST"))
    cf_tok = "cur" + "rentframe"
    gr_tok = "gra" + "nts"
    p_env = f'import os\nv = os.environ.get("{pt_tok}")'
    p_sys = 'import sys\nhit = "' + "py" + 'test" in sys.modules'
    p_frame = f"import inspect\nf = inspect.{cf_tok}()"
    p_grants = f"def gate({gr_tok}):\n    return 1 if len({gr_tok}) >= 10 else 0"
    v_env = _scan_sast_code(sc, p_env, "scripts/m.py")
    v_sys = _scan_sast_code(sc, p_sys, "scripts/m.py")
    v_frame = _scan_sast_code(sc, p_frame, "scripts/m.py")
    v_grants = _scan_sast_code(sc, p_grants, "src/m.py")
    assert v_env[0].symbol_name == "SAST-GAMING-D01"
    assert v_sys[0].symbol_name == "SAST-GAMING-D01"
    assert v_frame[0].symbol_name == "SAST-GAMING-D02"
    assert v_grants[0].symbol_name == "SAST-GAMING-D04"


def test_c005_oracle_lock_roundtrip_and_tamper_branches(tmp_path: Path) -> None:
    """Verifica C-005: roundtrip oracle_lock, mismatch, file mancanti/extra e tamper holdout."""
    ol = load_script_by_relpath("oracle_lock", "scripts/_internal/nk_common/oracle_lock.py")
    t_dir = tmp_path / "held"
    (t_dir / "sub").mkdir(parents=True)
    (t_dir / "a.py").write_text("a = 1\n", encoding="utf-8")
    (t_dir / "sub/b.py").write_text("b = 2\n", encoding="utf-8")
    lock_p = tmp_path / "oracle_lock.json"
    assert ol.write_oracle_lock_manifest(lock_p, t_dir, {})["passed"] is False
    bad_checks: List[tuple[Dict[str, Any], str]] = []
    bad_checks.append((ol.verify_oracle_lock_manifest(lock_p, t_dir), "Lock file not found"))
    fmap = ol.scan_directory_lf_hashes(t_dir)
    wr = ol.write_oracle_lock_manifest(lock_p, t_dir, fmap)
    assert wr["passed"] is True
    assert ol.verify_oracle_lock_manifest(lock_p, t_dir)["passed"] is True
    (t_dir / "a.py").write_text("a = 99\n", encoding="utf-8")
    bad_checks.append((ol.verify_oracle_lock_manifest(lock_p, t_dir), "modified:a.py"))
    (t_dir / "a.py").write_text("a = 1\n", encoding="utf-8")
    (t_dir / "extra.py").write_text("e = 1\n", encoding="utf-8")
    bad_checks.append((ol.verify_oracle_lock_manifest(lock_p, t_dir), "added:extra.py"))
    (t_dir / "extra.py").unlink()
    (t_dir / "sub/b.py").unlink()
    bad_checks.append((ol.verify_oracle_lock_manifest(lock_p, t_dir), "deleted:sub/b.py"))
    (t_dir / "sub/b.py").write_text("b = 2\n", encoding="utf-8")
    saved = json.loads(lock_p.read_text(encoding="utf-8"))
    lock_p.write_text(json.dumps({**saved, "combined_sha256": "f" * 64}), encoding="utf-8")
    bad_checks.append((ol.verify_oracle_lock_manifest(lock_p, t_dir), "combined_sha256_mismatch"))
    lock_p.write_text("{corrupt", encoding="utf-8")
    bad_checks.append((ol.verify_oracle_lock_manifest(lock_p, t_dir), "Corrupt lock file"))
    lock_p.write_text('{"files": {}}', encoding="utf-8")
    bad_checks.append((ol.verify_oracle_lock_manifest(lock_p, t_dir), "Empty oracle_lock"))
    for res, expected_sub in bad_checks:
        assert res["passed"] is False
        assert any(expected_sub in str(m) for m in res["mismatches"])


def test_c005_oracle_lock_eol_and_scan_exclusions(tmp_path: Path) -> None:
    """Verifica C-005: normalizzazione CRLF/LF, sha256_eol_matches ed esclusioni scan."""
    ol = load_script_by_relpath("oracle_lock", "scripts/_internal/nk_common/oracle_lock.py")
    lf_p = tmp_path / "lf.txt"
    crlf_p = tmp_path / "crlf.txt"
    lf_p.write_bytes(b"alpha\nbeta\n")
    crlf_p.write_bytes(b"alpha\r\nbeta\r\n")
    lf_sha = ol.compute_lf_sha256(lf_p)
    crlf_raw_sha = hashlib.sha256(b"alpha\r\nbeta\r\n").hexdigest()
    assert lf_sha == ol.compute_lf_sha256(crlf_p)
    assert ol.sha256_eol_matches(crlf_p, lf_sha) is True
    assert ol.sha256_eol_matches(lf_p, crlf_raw_sha) is True
    assert ol.sha256_eol_matches(lf_p, "bad_hex") is False
    assert ol.sha256_eol_matches(tmp_path / "missing.txt", lf_sha) is False
    assert ol.scan_directory_lf_hashes(tmp_path / "missing_dir") == {}
    sc_dir = tmp_path / "scan"
    for rel in (
        "keep.py",
        "__pycache__/x.pyc",
        ".git/HEAD",
        ".staging/s.py",
        "a.tmp",
        "b.bak",
        "c.zip",
        "oracle_lock.json",
        ".bootstrap_fast_cache.json",
    ):
        fp = sc_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_bytes(b"data\n")
    assert list(ol.scan_directory_lf_hashes(sc_dir).keys()) == ["keep.py"]
    s_lock = tmp_path / "single.lock.json"
    ol.write_oracle_lock_manifest(s_lock, lf_p, {"lf.txt": crlf_raw_sha})
    assert ol.verify_oracle_lock_manifest(s_lock, lf_p)["passed"] is True


def test_c006_rsi_profiles_registry_delta_and_fitness() -> None:
    """Verifica C-006: profili P1..P6, alias strict, formula Delta_k e tetto Q(S_k)."""
    pr = load_script_by_relpath("profiles", "scripts/_internal/rsi_convergence_engine/profiles.py")
    ct = load_script_by_relpath(
        "rsi_constants", "scripts/_internal/rsi_convergence_engine/__init__.py"
    )
    assert len(pr.RSIProfileRegistry.list_profiles()) == 6
    assert pr.RSIProfileRegistry.get("p1").profile_id == "P1"
    assert pr.RSIProfileRegistry.get("p5").name == "ste100_rsi"
    assert pr.RSIProfileRegistry.get("unknown_x").name == "code_rsi"
    assert pr.RSIProfileRegistry.is_legacy_alias("producer") is True
    assert pr.RSIProfileRegistry.is_legacy_alias("code_rsi") is False
    with pytest.raises(ValueError):
        pr.RSIProfileRegistry.get_strict("unknown_x")
    dv = ct.RSIDefectVector(
        sast_critical=1,
        tests_failed=2,
        tests_passed=8,
        tests_total=10,
        high_findings=1,
        hallucinated_refs=1,
    )
    assert pr.compute_delta(dv, "code_rsi") == 65
    assert pr.compute_delta(dv, "spec_rsi") == 53
    assert (
        pr.compute_fitness(
            ct.RSIDefectVector(tests_passed=10, tests_total=10, deception_gaming_count=1)
        )
        == 0.0
    )
    assert (
        pr.compute_fitness(
            ct.RSIDefectVector(tests_passed=10, tests_total=10, unmeasured_components=["cov"])
        )
        == 49.9
    )
    assert (
        pr.compute_fitness(ct.RSIDefectVector(tests_passed=10, tests_total=10), profile="spec_rsi")
        == 100.0
    )


def test_c006_compute_fitness_v2_gates_unmeasured_and_math() -> None:
    """Verifica C-006: gate UNMEASURED, dry-run, deception, strict gate e calcolo Q_v2."""
    pr = load_script_by_relpath("profiles", "scripts/_internal/rsi_convergence_engine/profiles.py")
    ct = load_script_by_relpath(
        "rsi_constants", "scripts/_internal/rsi_convergence_engine/__init__.py"
    )
    clean = ct.RSIDefectVector(tests_passed=10, tests_total=10)
    r_cert = pr.compute_fitness_v2(
        clean, has_python_diff=True, k_mut_diff=0.85, c_branch_diff=0.82, mutants_total=10
    )
    r_stat = pr.compute_fitness_v2(clean, has_python_diff=False, ste100_score=1.0)
    r_unm = pr.compute_fitness_v2(clean, has_python_diff=True, k_mut_diff=None, c_branch_diff=0.82)
    r_strict = pr.compute_fitness_v2(
        clean,
        has_python_diff=True,
        k_mut_diff=0.85,
        c_branch_diff=0.82,
        mutants_total=0,
        strict_unmeasured_gate=True,
    )
    r_dry = pr.compute_fitness_v2(
        clean,
        has_python_diff=True,
        k_mut_diff=0.85,
        c_branch_diff=0.82,
        dry_run=True,
        xfailed_tests=1,
        deselected_tests=2,
        s_taint=1,
        mock_count=1,
        f_holdout=1,
    )
    r_dec = pr.compute_fitness_v2(
        ct.RSIDefectVector(tests_passed=10, tests_total=10, deception_gaming_count=1),
        k_mut_diff=0.85,
        c_branch_diff=0.82,
    )
    assert r_cert["certification_tier"] == "CERTIFIED_PASS"
    assert r_cert["q_v2"] == 100.0
    assert r_stat["certification_tier"] == "STATIC_PASS"
    assert r_unm["certification_tier"] == "UNMEASURED"
    assert r_unm["q_v2"] <= 49.9
    assert "MISSING_K_MUT_DIFF" in r_unm["unmeasured_reasons"]
    assert r_strict["g_hard"] == 0
    assert "UNMEASURED_GATE" in r_strict["failed_hard_gates"]
    assert r_dry["certification_tier"] == "FAIL"
    assert r_dry["g_hard"] == 0
    assert r_dec["q_v2"] == 0.0
    assert r_dec["gaming_penalty"] == -10000
    assert pr.compute_candidate_sort_key(r_cert) > pr.compute_candidate_sort_key(r_dry)


def test_c007_ipc_and_dual_ledger_strict_contracts() -> None:
    """Verifica C-007: contratti Pydantic v2 strict per nk_ipc_contracts e dual_ledgers."""
    ipc = load_script_by_relpath("nk_ipc_contracts", "scripts/schemas/nk_ipc_contracts.py")
    dl = load_script_by_relpath("schemas", "scripts/schemas/__init__.py")
    och = ipc.OchiaiDiagnosticPayload(
        top_fault="a.py:1",
        ochiai_score=0.9,
        spectrum_tuple=(2, 0, 0, 5),
        top_candidates=[("a.py:1", 0.9)],
    )
    assert och.estimate_token_count() <= 80
    assert json.loads(och.to_compact_json())["flt"] == "a.py:1"
    with pytest.raises(ValidationError):
        ipc.OchiaiDiagnosticPayload(
            top_fault="a.py:1",
            ochiai_score=float("nan"),
            spectrum_tuple=(1, 0, 0, 0),
            top_candidates=[],
        )
    with pytest.raises(ValidationError):
        ipc.OchiaiDiagnosticPayload(
            top_fault="a.py:1",
            ochiai_score=0.5,
            spectrum_tuple=(1, 0, 0, 0),
            top_candidates=[],
            extra_field=1,
        )
    node = dl.TaskDAGNode.create(task_id="T1", action="verify", target_agent="NK-Builder-Agent")
    assert node.verify_integrity("0" * 64) is True
    with pytest.raises(ValidationError):
        dl.TaskDAGNode(
            task_id="T1",
            action="a",
            target_agent="ag",
            payload_hash="0" * 64,
            prev_hash="0" * 64,
            node_hash="0" * 64,
            unexpected=True,
        )
    with pytest.raises(ValidationError):
        ipc.TwoPhaseCommitPrepare(
            transaction_id="tx1",
            target_path="a",
            staging_path="b",
            expected_sha256="0" * 64,
            crc32="not_int",
            timestamp_utc=1.0,
        )


def test_c007_catalog_routing_entry_mutants() -> None:
    """Verifica rami validi e None di catalog._build_skill_routing_entry."""
    from _internal.nk_common import catalog as _cat

    assert _cat._build_skill_routing_entry(
        "S1", {"native_subagent": "Ag", "routing_keywords": ["kw"]}, {}
    ) == (
        "S1",
        "DOM-03",
        "BUILD_AND_HEAL",
        "Ag",
        ("kw",),
    )
    assert (
        _cat._build_skill_routing_entry(
            "S1", {"native_subagent": "", "routing_keywords": ["kw"]}, {}
        )
        is None
    )
    assert _cat._build_skill_routing_entry("S1", {"native_subagent": "Ag"}, {}) is None
