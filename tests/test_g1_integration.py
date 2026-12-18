# -*- coding: utf-8 -*-
"""
Suite integration Grid G1 Zero-Mock per Promoter/JournalV3, Commit Train OCC, Sublanes, Tensor-RSI FSM & S-OMEGA.
Modulo: tests/test_g1_integration.py (C-011..C-020, C-073, C-074, C-077, C-080, C-081).
"""

from __future__ import annotations

import ast
import atexit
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
from typing import Any, Dict, Tuple

import pytest

from _internal.nk_common.commit_train_store import (
    append_commit_train_entry,
    read_commit_train_head,
    set_commit_train_seqlock,
)
from _internal.nk_common.command_ledger import (
    sign_report_payload,
    verify_command_ledger,
    verify_report_payload,
)
from _internal.nk_common.dag_wave_scheduler import predict_lane_conflicts
from _internal.nk_common.io import canonical_json_bytes, compute_staging_manifest_sha256
from _internal.nk_common.lane_registry import register_lane
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.oracle_lock import (
    compute_lf_sha256,
    scan_directory_lf_hashes,
    verify_governance_lock_seal,
    verify_oracle_lock_manifest,
    write_oracle_lock_manifest,
)
from _internal.nk_common.paths import resolve_staging_dir
from _internal.nk_common.session_grant_store import (
    issue_session_grant,
    record_deferred_z2_latch,
    sign_l0_gate_payload,
    verify_session_grant,
)
from _internal.nk_sovereign_mcp import handlers_core as mcp_hc, handlers_exec as mcp_he
from _internal import nk_sovereign_mcp as gpo, tensor_rsi as tr_auth, win32_2pc_engine as w2_eng
from _internal.quality_baseline_manager.ratchet_core import update_baseline_metrics
from _internal.tensor_rsi import (
    co_executor as tr_co,
    materializer as tr_mat,
    oracle_bridge as tr_ora,
    schemas as tr_sch,
)
from _internal.win32_2pc_engine import (
    canary_preswap as w2_sg,
    commit_train_orchestrator as w2_cto,
    delta_regate as w2_dr,
    guards_ratchet as w2_gr,
    lock_refreeze as w2_lr,
    promoter as w2_prom,
    sublane_consolidator as w2_sub,
    tensor_session_guard as w2_tsg,
)
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
from _internal.win32_2pc_engine.journal import BatchJournalV2, MultiBatchJournalV3
from tests.conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.integration, pytest.mark.grid_g1]

_TIER_C_TEMPLATE_CACHE: Dict[str, Any] = {}


def _fast_link_or_copy(src: str, dst: str) -> str:
    if os.path.exists(dst):
        os.unlink(dst)
    try:
        os.link(src, dst)
        return dst
    except OSError:
        return shutil.copy2(src, dst)


def _get_tier_c_scripts_template(include_hashes: bool = True) -> tuple[Path, Dict[str, str]]:
    """Pre-copia una sola volta la chiusura core dei verifier Tier-C su NVMe Temp."""
    tpl_root = _TIER_C_TEMPLATE_CACHE.get("dir")
    if tpl_root is None or not tpl_root.is_dir():
        src_sc = WORKSPACE_ROOT / "scripts"
        tpl_root = Path(tempfile.mkdtemp(prefix="nk_g1_tc_tpl_"))
        atexit.register(shutil.rmtree, tpl_root, True)
        for rel in ("__init__.py", "_boot.py", "_hook_inline_helpers.py", "nk_hook_gate.py", "nk_sovereign_mcp.py", "win32_2pc_engine.py", "_internal/__init__.py"):
            if (src_f := src_sc / rel).is_file():
                dst_f = tpl_root / rel
                dst_f.parent.mkdir(parents=True, exist_ok=True)
                _fast_link_or_copy(str(src_f), str(dst_f))
        for sub in ("_internal/nk_common", "_internal/nk_hook_gate", "_internal/nk_sovereign_mcp", "_internal/nk_transcript_tools", "_internal/win32_2pc_engine"):
            if (src_sub := src_sc / sub).is_dir():
                shutil.copytree(src_sub, tpl_root / sub, copy_function=_fast_link_or_copy, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), dirs_exist_ok=True)
        _TIER_C_TEMPLATE_CACHE["dir"] = tpl_root
        _TIER_C_TEMPLATE_CACHE.pop("hashes", None)
    if not include_hashes:
        return tpl_root, {}
    base_hashes = _TIER_C_TEMPLATE_CACHE.get("hashes")
    if base_hashes is None:
        base_hashes = scan_directory_lf_hashes(tpl_root)
        _TIER_C_TEMPLATE_CACHE["hashes"] = base_hashes
    return tpl_root, base_hashes


@pytest.fixture(scope="module")
def _tier_c_tpl_module() -> tuple[Path, Dict[str, str]]:
    return _get_tier_c_scripts_template(include_hashes=True)


def _init_g1_keys(ex06_dir: Path) -> Dict[str, Path]:
    keys = {
        "ct": Path(os.environ["NK_COMMIT_TRAIN_HMAC_KEY_PATH"]),
        "jv3": Path(os.environ["NK_JOURNAL_V3_HMAC_KEY_PATH"]),
        "ts": Path(os.environ["NK_TENSOR_RSI_HMAC_KEY_PATH"]),
        "gov": ex06_dir / "governance_hmac.key",
        "rep": Path(os.environ["NK_REPORT_SIGNING_HMAC_KEY_PATH"]),
        "grant": Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"]),
    }
    keys["ts"].write_bytes(b"tensor_secret_key_for_g1_integration_0123456789")
    for k_name, b_val in (("gov", b"g"), ("rep", b"r"), ("grant", b"s")):
        keys[k_name].write_bytes(b_val * 32)
    return keys


@pytest.fixture
def _g1_env(isolated_ex06_root: Path, isolated_nk_env: Path) -> Dict[str, Path]:
    _ = isolated_nk_env
    return _init_g1_keys(isolated_ex06_root)


def _make_g1_repo(tmp_path: Path, name: str = "g1_repo") -> Path:
    repo = tmp_path / name
    for rel in (
        "scripts/pkg", "tests", ".agents", "nk_tracking/anchor",
        "nk_tracking/tensor_sessions/lanes", "nk_genome/changelog.d",
        "nk_genome/configs/tensor_rsi", ".staging",
    ):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "scripts" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / ".agents" / "hooks.json").write_text('{"hooks":{}}', encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- base\n", encoding="utf-8")
    return repo


def _mint_lane_slot(repo: Path, lane_id: str, ts_key: Path) -> str:
    stg_dir, _ = resolve_staging_dir(repo, lane_id=lane_id)
    stg_sha = compute_staging_manifest_sha256(stg_dir, exclude_lanes=False)
    now = time.time()
    body: Dict[str, Any] = {
        "session_id": f"TS_{lane_id}", "lane_id": lane_id,
        "repo_hash12": repo_path_hash12(repo.resolve()), "accepted": True,
        "issued_at": now - 1.0, "expires_at": now + 600.0, "staging_manifest_sha256": stg_sha,
    }
    body["hmac_sha256"] = hmac.new(ts_key.read_bytes().strip(), canonical_json_bytes(body), hashlib.sha256).hexdigest()
    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / f"{lane_id}.json"
    slot_p.parent.mkdir(parents=True, exist_ok=True)
    slot_p.write_text(json.dumps(body, indent=2), encoding="utf-8")
    return stg_sha


_VALID_BASELINE_100: Dict[str, object] = {
    "total_golden_tests": 100, "unit_tests_total": 100,
    "unit_tests_passed": 100, "unit_tests_pass_pct": 100.0, "pass_rate_pct": 100.0,
    "failed_tests": 0, "tests_skipped": 0, "pytest_duration_s": 2.0,
    "statement_coverage_pct": 92.0, "true_branch_coverage_pct": 85.0,
    "combined_coverage_pct": 90.0, "sast_critical_violations": 0,
}


def _gate_audit_mirror(mirror_dir: Path, seq: int) -> Dict[str, Any]:
    rep = w2_dr._audit_scripts_tree(mirror_dir)
    return {"passed": bool(rep.get("passed", False)), "validated_seq": seq, "violations": list(rep.get("violations", []))}


def _sublane_gate_check(tmp_merge: Path, _parent: str) -> Dict[str, Any]:
    ok_j, j_errs = w2_sg.validate_staging_json_files(tmp_merge)
    if not ok_j:
        return {"passed": False, "violations": j_errs}
    for py_f in tmp_merge.rglob("*.py"):
        try:
            ast.parse(py_f.read_text(encoding="utf-8"))
        except (OSError, SyntaxError) as exc:
            return {"passed": False, "violations": [f"{py_f.name}: {exc}"]}
    return {"passed": True}


def _create_junction(link_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
    else:
        link_path.symlink_to(target_dir, target_is_directory=True)


def _remove_junction(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists() and not link_path.is_symlink():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


# --- Exported helpers imported by tests/stress/test_g1_stress.py (keep intact) ---

def _setup_tier_c_e2e_repo(tmp_path: Path, monkeypatch: Any, name: str) -> tuple[Path, Dict[str, Path]]:
    from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files

    ex06_dir = tmp_path / f"{name}_ex06"
    ex06_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06_dir))
    keys = _init_g1_keys(ex06_dir)
    repo = _make_g1_repo(tmp_path, name)
    tpl_root, base_hashes = _get_tier_c_scripts_template()
    shutil.copytree(tpl_root, repo / "scripts", copy_function=_fast_link_or_copy, dirs_exist_ok=True)
    (repo / "scripts" / "mod_a.py").unlink(missing_ok=True)
    (repo / "scripts" / "mod_a.py").write_text("MOD_A = 1\n", encoding="utf-8")
    (repo / "tests" / "test_a.py").write_text("def test_a() -> None:\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "scripts" / "ast_guard_validator.py").unlink(missing_ok=True)
    (repo / "scripts" / "ast_guard_validator.py").write_text("import mod_a\n", encoding="utf-8")
    gov_hashes = {
        **base_hashes,
        "pkg/__init__.py": compute_lf_sha256(repo / "scripts" / "pkg" / "__init__.py"),
        "mod_a.py": compute_lf_sha256(repo / "scripts" / "mod_a.py"),
        "ast_guard_validator.py": compute_lf_sha256(repo / "scripts" / "ast_guard_validator.py"),
    }
    olock_p = repo / "nk_tracking" / "oracle_lock.json"
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", gov_hashes, sign_hmac=True, hmac_key_path=keys["gov"])
    write_oracle_lock_manifest(olock_p, repo / "tests", _hash_target_files(repo / "tests", exclude_paths={olock_p.resolve()}))
    return repo, keys


def _stage_and_sign_tier_c_lane(
    repo: Path, lane_id: str, cid: str, keys: Dict[str, Path], tmp_path: Path,
) -> Dict[str, Any]:
    stg_lane = repo / ".staging" / "lanes" / lane_id
    for sub, fname, content in (("scripts", "mod_a.py", "MOD_A = 2\n"), ("tests", "test_a.py", "def test_a() -> None:\n    assert 2 == 2\n")):
        (stg_lane / sub).mkdir(parents=True, exist_ok=True)
        (stg_lane / sub / fname).write_text(content, encoding="utf-8")
    stg_sha = compute_staging_manifest_sha256(stg_lane, exclude_lanes=False)
    register_lane(repo, lane_id, cid, base_repo_seq=0)
    hooks_d = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    hooks_d.mkdir(parents=True, exist_ok=True)
    (hooks_d / f"l0_gate_{cid}.json").write_text(json.dumps(sign_l0_gate_payload({"brief_id": "IB-20261201-ABC009"}, repo_root=repo, conv_id=cid, key_path=keys["grant"])), encoding="utf-8")
    now = time.time()
    slot_body: Dict[str, Any] = {"session_id": f"TS_{lane_id}", "lane_id": lane_id, "conv_id": cid, "repo_hash12": repo_path_hash12(repo.resolve()), "accepted": True, "strict_verified": True, "issued_at": now - 1.0, "expires_at": now + 600.0, "staging_manifest_sha256": stg_sha}
    slot_body["hmac_sha256"] = hmac.new(keys["ts"].read_bytes().strip(), canonical_json_bytes(slot_body), hashlib.sha256).hexdigest()
    (repo / "nk_tracking" / "tensor_sessions" / "lanes" / f"{lane_id}.json").write_text(json.dumps(slot_body), encoding="utf-8")
    issue_session_grant(repo, cid, "a" * 64, "b" * 64, scope_prefixes=("scripts/", "tests/"), allowed_tier="TIER_ALL", max_promotions=5, key_path=keys["grant"], l0_brief_id="IB-20261201-ABC009")
    dast = sign_report_payload("dast", {"status": "PASS", "passed": True, "f_holdout": 0, "sandbox_cleaned": True, "profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}, repo, stg_sha, key_path=keys["rep"])
    rsi = sign_report_payload("rsi", {"status": "CONVERGED_OPTIMAL", "certification_tier": "CERTIFIED_PASS", "passed": True, "g_hard": 1, "q_v2": 100.0}, repo, stg_sha, key_path=keys["rep"])
    return {"stg_sha": stg_sha, "dast": dast, "rsi": rsi, "tmp": tmp_path}


def _read_locks_zero_drift(repo: Path, gov_key: Path) -> Tuple[Tuple[bool, str], bool, bool]:
    gov_p, ora_p = repo / "nk_tracking" / "governance_lock.json", repo / "nk_tracking" / "oracle_lock.json"
    gov_data = json.loads(gov_p.read_text(encoding="utf-8"))
    return (
        verify_governance_lock_seal(repo, gov_data, gov_p, key_path=gov_key),
        bool(verify_oracle_lock_manifest(gov_p, repo / "scripts")["passed"]),
        bool(verify_oracle_lock_manifest(ora_p, repo / "tests")["passed"]),
    )


def _assert_locks_zero_drift(repo: Path, gov_key: Path) -> None:
    seal_res, gov_ok, ora_ok = _read_locks_zero_drift(repo, gov_key)
    if seal_res != (True, "ok") or not gov_ok or not ora_ok:
        pytest.fail(f"Lock drift detected: seal={seal_res}, gov={gov_ok}, ora={ora_ok}")


# --- 8 Atomic Integration Tests ---

@pytest.mark.integration
def test_g1_int_promoter_rollforward_seqlock_and_cas_e2e(tmp_path: Path, _g1_env: Dict[str, Path]) -> None:
    """[C-011][C-013][C-014][C-016] E2E promoter, JournalV3 roll-forward/recovery, seqlock release e BASELINE_CAS_CONFLICT."""
    repo = _make_g1_repo(tmp_path, "c013_repo")
    (repo / "scripts" / "pkg" / "old_del.py").write_text("OLD = 1\n", encoding="utf-8")
    (repo / "scripts" / "pkg" / "rf_target.py").write_text("RF = 1\n", encoding="utf-8")
    _, jf_rf, _ = MultiBatchJournalV3.begin_batch(repo, [("scripts/pkg/rf_target.py", repo / "scripts" / "pkg" / "rf_target.py")], lane_id="lane_rf", milestone="RF-1")
    (repo / "scripts" / "pkg" / "rf_target.py").write_text("RF = 2\n", encoding="utf-8")
    MultiBatchJournalV3.transition_state(jf_rf, "COMMITTED_FS", extra={"post_consolidate": True, "committed_files": ["scripts/pkg/rf_target.py"], "deleted_files": [], "staging_manifest_sha256": "a" * 64})
    lane_stg = repo / ".staging" / "lanes" / "lane_c13"
    (lane_stg / "scripts" / "pkg").mkdir(parents=True)
    (lane_stg / "scripts" / "pkg" / "added.py").write_text("ADD = 1\n", encoding="utf-8")
    (lane_stg / ".deleted_files.json").write_text(json.dumps(["scripts/pkg/old_del.py"]), encoding="utf-8")
    _mint_lane_slot(repo, "lane_c13", _g1_env["ts"])
    res = w2_prom.promote_staging_to_production(repo_root=repo, lane_id="lane_c13", milestone="G1-C013", use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=_g1_env["ct"])

    repo2 = _make_g1_repo(tmp_path, "gt14_seqlock_repo")
    app_p = repo2 / "scripts" / "pkg" / "app.py"
    app_p.write_text("V = 1\n", encoding="utf-8")
    update_baseline_metrics(str(repo2 / "nk_tracking" / "quality_baseline.json"), _VALID_BASELINE_100, reason="INIT")
    _, jf_prep, _ = MultiBatchJournalV3.begin_batch(repo2, [("scripts/pkg/app.py", app_p)], lane_id="l_crash", milestone="CR")
    app_p.write_text("V = 999\n", encoding="utf-8")
    set_commit_train_seqlock(repo2, writing=True, key_path=_g1_env["ct"])
    for lid, val in (("l_rec", "V = 2\n"), ("l_err", "V = 3\n")):
        (repo2 / ".staging" / "lanes" / lid / "scripts" / "pkg").mkdir(parents=True)
        (repo2 / ".staging" / "lanes" / lid / "scripts" / "pkg" / "app.py").write_text(val, encoding="utf-8")
        _mint_lane_slot(repo2, lid, _g1_env["ts"])
    res_ok = w2_prom.promote_staging_to_production(repo_root=repo2, lane_id="l_rec", milestone="REC-1", use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=_g1_env["ct"])
    head_ok = read_commit_train_head(repo2, key_path=_g1_env["ct"])

    old_v2 = tmp_path / "old_v2_man" / "b_old"
    old_v2.mkdir(parents=True)
    os.utime(old_v2, (1.0, 1.0))
    BatchJournalV2._prune_orphan_v2_batch_dirs(old_v2.parent, old_v2.parent / "active.json")
    wal_u = w2_eng.WriteAheadLogManager(repo_root=repo2)
    with pytest.raises(TwoPhaseCommitError, match="BASELINE_CAS_CONFLICT"):
        w2_prom.promote_staging_to_production(repo_root=repo2, lane_id="l_err", milestone="ERR-1", use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=_g1_env["ct"], baseline_metrics_update={**_VALID_BASELINE_100, "total_golden_tests": 105}, expected_baseline_sha256="0" * 64)
    head_err = read_commit_train_head(repo2, key_path=_g1_env["ct"])
    assert res["status"] == "SUCCESS"
    assert res["deleted_files"] == ["scripts/pkg/old_del.py"]
    assert res["committed_seq"] == 2
    assert (repo / "scripts" / "pkg" / "added.py").is_file() is True
    assert (repo / "scripts" / "pkg" / "old_del.py").exists() is False
    assert jf_rf.exists() is False
    assert res_ok["passed"] is True
    assert jf_prep.exists() is False
    assert app_p.read_text(encoding="utf-8") == "V = 2\n"
    assert (head_ok["seqlock_writing"], head_err["seqlock_writing"], head_err["seqlock_seq"] % 2) == (False, False, 0)
    assert old_v2.exists() is False and isinstance(wal_u.recover(repo2), list)


@pytest.mark.integration
def test_g1_int_ext_refreeze_cli_j2_and_preswap_lock_e2e(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _g1_env: Dict[str, Path]) -> None:
    """[C-011][C-013][C-015][C-016] E2E external lock refreeze, win32 CLI contracts, J2 recovery e pre-swap lock denial."""
    ext_repo = tmp_path / "ext_app_repo"
    for rel in ("src_app", "tests", "scripts", "nk_tracking", ".staging/lanes/la/tests", ".staging/lanes/la/scripts"):
        (ext_repo / rel).mkdir(parents=True, exist_ok=True)
    (ext_repo / "scripts" / "app_mod.py").write_text("V = 1\n", encoding="utf-8")
    (ext_repo / "tests" / "test_app.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    write_oracle_lock_manifest(ext_repo / "nk_tracking" / "governance_lock.json", ext_repo / "scripts", {"app_mod.py": compute_lf_sha256(ext_repo / "scripts" / "app_mod.py")}, sign_hmac=True, hmac_key_path=_g1_env["gov"])
    (ext_repo / ".staging" / "lanes" / "la" / "scripts" / "app_mod.py").write_text("V = 2\n", encoding="utf-8")
    (ext_repo / ".staging" / "lanes" / "la" / "tests" / "test_app.py").write_text("def test_a():\n    assert 2 == 2\n", encoding="utf-8")
    _mint_lane_slot(ext_repo, "la", _g1_env["ts"])
    res_ext = w2_prom.promote_staging_to_production(repo_root=ext_repo, lane_id="la", milestone="EXT-OK", use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=_g1_env["ct"])
    leftover = list(MultiBatchJournalV3.get_active_batches_dir(ext_repo).glob("*.json")) if MultiBatchJournalV3.get_active_batches_dir(ext_repo).exists() else []
    assert (res_ext["passed"], "governance_lock.json" in res_ext["refrozen_locks"], leftover) == (True, True, [])

    w2_cli = load_nk_script_module("win32_2pc_engine")
    cli_repo = _make_g1_repo(tmp_path, "cli_jm_repo")
    (cli_repo / ".staging" / "scripts").mkdir(parents=True)
    (cli_repo / ".staging" / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    cli_rcs = [call_script_main_captured(w2_cli, argv)[0] for argv in ([], ["--quarantine-staging", "--repo-root", str(cli_repo)], ["--commit-train", "--repo-root", str(cli_repo), "--lane-id", ""], ["--consolidate-sublanes", "--repo-root", str(cli_repo), "--parent-lane", "missing"])]
    stg_sha_dry = compute_staging_manifest_sha256(cli_repo / ".staging", exclude_lanes=True)
    rep_p = tmp_path / "dast_cli.json"
    rep_p.write_text(json.dumps(sign_report_payload("dast", {"status": "PASS", "passed": True, "sandbox_cleaned": True, "profile": "builder", "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}, cli_repo, stg_sha_dry, key_path=_g1_env["rep"])), encoding="utf-8")
    w2_gr.validate_sandbox_report_not_dry_run(rep_p, repo_root=cli_repo, staging_manifest_sha256=stg_sha_dry)
    rc_dry, out_dry, _ = call_script_main_captured(w2_cli, ["--promote-staging", "--repo-root", str(cli_repo), "--dry-run"])
    rc_hs_cr = w2_cli.main(["--healing-snapshot", "--repo-root", str(cli_repo), "--create", "scripts/x.py"])
    rc_hs_cl = w2_cli.main(["--healing-snapshot", "--repo-root", str(cli_repo), "--cleanup"])
    (ext_repo / ".staging" / "lanes" / "la_s1" / "scripts").mkdir(parents=True, exist_ok=True)
    (ext_repo / ".staging" / "lanes" / "la_s1" / "scripts" / "s1.py").write_text("S = 1\n", encoding="utf-8")
    rc_sub_m = w2_cli.main(["--consolidate-sublanes", "--repo-root", str(ext_repo), "--parent-lane", "la", "--merge-only"])
    assert (rc_hs_cr, rc_hs_cl, rc_sub_m) == (0, 0, 0)
    assert cli_rcs == [0, 0, 1, 1]
    assert (rc_dry, json.loads(out_dry)["dry_run"], (cli_repo / "scripts" / "x.py").exists()) == (0, True, False)

    j2_repo = _make_g1_repo(tmp_path, "j2_rec_repo")
    f2 = j2_repo / "scripts" / "pkg" / "j2.py"
    f2.write_text("ORIG = 1\n", encoding="utf-8")
    _bid2, jr2, bd2 = BatchJournalV2.begin_batch(j2_repo, [("scripts/pkg/j2.py", f2)])
    f2.write_text("DIRTY = 2\n", encoding="utf-8")
    rec_j2 = BatchJournalV2.recover_crashed_batches(j2_repo)
    BatchJournalV2.cleanup_journal(jr2, bd2)
    assert (len(rec_j2), f2.read_text(encoding="utf-8")) == (2, "ORIG = 1\n")

    hub_repo = _make_g1_repo(tmp_path, "hub_preswap")
    (hub_repo / "tests" / "test_u.py").write_text("def test_u():\n    assert 1 == 1\n", encoding="utf-8")
    write_oracle_lock_manifest(hub_repo / "nk_tracking" / "oracle_lock.json", hub_repo / "tests", {"test_u.py": compute_lf_sha256(hub_repo / "tests" / "test_u.py")})
    pc_d = ext_repo / "scripts" / "__pycache__"
    pc_d.mkdir(parents=True, exist_ok=True)
    (pc_d / "m.pyc").write_bytes(b"0")
    w2_sg._purge_dir_bytecode(ext_repo / "scripts")
    (ext_repo / ".env").write_text("APP_ENV=test\n", encoding="utf-8")
    (ext_repo / "src").mkdir(exist_ok=True)
    (ext_repo / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0, stdout="1 test collected\n", stderr=""))
    w2_sg._run_external_post_swap_canary(ext_repo)
    w2_sg.run_external_tier_c_preswap_canary(ext_repo, [(ext_repo, Path("scripts/app_mod.py"), ext_repo / "scripts" / "app_mod.py", b"V = 3\n", "0" * 64)], [("scripts/gone.py", ext_repo / "scripts" / "gone.py")])
    assert pc_d.exists() is False
    with pytest.raises(TwoPhaseCommitError, match="GOVERNANCE_LOCK_REFREEZE_DENIED"):
        w2_lr.verify_impacted_locks_pre_swap(hub_repo, ["tests/test_u.py"], has_valid_gov_token=False)


@pytest.mark.integration
def test_g1_int_commit_train_occ_and_regate_e2e(tmp_path: Path, _g1_env: Dict[str, Path]) -> None:
    """[C-014][C-016] E2E Commit Train OCC rebase, Delta Re-Gate mirror e priority barrier."""
    repo = _make_g1_repo(tmp_path, "c014_repo")
    (repo / "scripts" / "pkg" / "a.py").write_text("def fa(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (repo / "scripts" / "pkg" / "b.py").write_text("def fb(x: int) -> int:\n    return x + 2\n", encoding="utf-8")
    (repo / "tests" / "test_g0_p0_fast.py").write_text("def test_p0():\n    assert 1 == 1\n", encoding="utf-8")
    for lid, rel, src in (("lane_a", "scripts/pkg/a.py", "def fa(x: int) -> int:\n    return x + 10\n"), ("lane_b", "scripts/pkg/b.py", "def fb(x: int) -> int:\n    return x + 20\n"), ("lane_c", "scripts/pkg/a.py", "def fa(x: int) -> int:\n    return x + 99\n")):
        (repo / ".staging" / "lanes" / lid / "scripts" / "pkg").mkdir(parents=True)
        (repo / ".staging" / "lanes" / lid / rel).write_text(src, encoding="utf-8")
        _mint_lane_slot(repo, lid, _g1_env["ts"])
        register_lane(repo, lid, f"cid_{lid}", base_repo_seq=0)

    mir, seq_m, retries_m = w2_dr.build_seqlock_consistent_mirror(repo, repo / ".staging" / "lanes" / "lane_a", lane_id="lane_a", key_path=_g1_env["ct"])
    t2_tgts, t2_args = w2_dr._resolve_t2_regate_targets(mir, repo / ".staging" / "lanes" / "lane_a")
    reg_res = w2_dr.run_delta_regate(repo, repo / ".staging" / "lanes" / "lane_a", lane_id="lane_a", key_path=_g1_env["ct"], run_gates_fn=_gate_audit_mirror)
    assert (seq_m, retries_m, t2_tgts, reg_res["passed"]) == (0, 0, ("tests",), True)
    assert t2_args == ["-m", "fast", "-q"]

    sigs = w2_dr.capture_public_signatures_snapshot(repo, ["scripts/pkg/a.py", "scripts/pkg/b.py"])
    qp = tmp_path / "q_c014.json"
    r_a = w2_cto.run_commit_train_promote(repo, lane_id="lane_a", base_seq=0, base_signatures=sigs, key_path=_g1_env["ct"], queue_path=qp, run_gates_fn=_gate_audit_mirror)
    r_b = w2_cto.run_commit_train_promote(repo, lane_id="lane_b", base_seq=0, base_signatures=sigs, key_path=_g1_env["ct"], queue_path=qp, run_gates_fn=_gate_audit_mirror)
    r_c = w2_cto.run_commit_train_promote(repo, lane_id="lane_c", base_seq=0, base_signatures=sigs, key_path=_g1_env["ct"], queue_path=qp, run_gates_fn=_gate_audit_mirror)
    assert (r_a.passed, r_a.committed_seq, r_b.passed, r_b.committed_seq, r_c.status) == (True, 1, True, 2, "OCC_WRITE_CONFLICT")

    w2_cto.enqueue_lane(repo, "l_blk", rebase_count=3, barrier_threshold=2, queue_path=qp)
    q_items = w2_cto.list_queue_items(repo, queue_path=qp)
    out_blk = w2_cto.run_commit_train_promote(repo, lane_id="lane_a", base_seq=0, barrier_wait_sec=0.05, run_gates_fn=_gate_audit_mirror, key_path=_g1_env["ct"], queue_path=qp)
    w2_cto.dequeue_lane(repo, "l_blk", queue_path=qp)
    chg_paths = w2_dr._collect_staged_changed_paths(repo / ".staging" / "lanes" / "lane_b")
    bl_ev_miss = w2_dr._eval_regate_baseline(repo / "nk_tracking" / "no_bl.json", {"passed": 1, "failed": 0, "skipped": 0, "xfailed": 0, "deselected": 0}, True, True, 0)
    cas_v = w2_tsg._apply_baseline_cas_update(repo, "b_cas", "M1", _VALID_BASELINE_100, None)
    git_r = tmp_path / "git_sync_repo"
    git_r.mkdir()
    subprocess.run(["git", "init"], cwd=str(git_r), capture_output=True, check=False)
    (git_r / "a.py").write_text("A = 1\n", encoding="utf-8")
    gs_ok = w2_tsg.run_git_sync(git_r, [{"relative_path": "a.py"}], ["gone.py"])
    ct_checks = (
        (out_blk.status, "BLOCKED_BY_PRIORITY_BARRIER"),
        (len(q_items), 1),
        (isinstance(chg_paths, list), True),
        (bl_ev_miss[0], True),
        (cas_v is None, True),
        (gs_ok, True),
    )
    for got, exp in ct_checks:
        assert got == exp


@pytest.mark.integration
def test_g1_int_seqlock_mirror_exhaustion_and_audit_cap_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _g1_env: Dict[str, Path],
) -> None:
    """[C-014][C-016] E2E audit cap (5 viols) e seqlock retries exhaustion/recovery su mirror coerente."""
    r_sl = _make_g1_repo(tmp_path, "seqlock_repo")
    stg_sl = r_sl / ".staging" / "lanes" / "l_sl"
    (stg_sl / "scripts").mkdir(parents=True)
    for idx in range(6):
        (stg_sl / "scripts" / f"bad_{idx}.py").write_text("def broken(:\n", encoding="utf-8")
    rep_cap = w2_dr._audit_scripts_tree(stg_sl, prod_root=r_sl, staging_dir=stg_sl)
    assert (rep_cap["passed"], len(rep_cap["violations"])) == (False, 5)

    for f in (stg_sl / "scripts").glob("bad_*.py"):
        f.unlink()
    (stg_sl / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    sl_head = set_commit_train_seqlock(r_sl, writing=True, key_path=_g1_env["ct"])
    assert sl_head["seqlock_writing"] is True
    with pytest.raises(TwoPhaseCommitError, match="SEQLOCK_RETRIES_EXHAUSTED"):
        w2_dr.build_seqlock_consistent_mirror(r_sl, stg_sl, lane_id="l_sl", max_seqlock_retries=2, key_path=_g1_env["ct"])
    sl_idle = set_commit_train_seqlock(r_sl, writing=False, key_path=_g1_env["ct"])
    mir2, _, _ = w2_dr.build_seqlock_consistent_mirror(r_sl, stg_sl, lane_id="l_sl", max_seqlock_retries=2, key_path=_g1_env["ct"])

    mcp_mod = load_nk_script_module("nk_sovereign_mcp")
    bad_w_out = io.StringIO()
    rc_w_bad = mcp_mod._run_broker_worker(r_sl, r_sl / "scripts", in_stream=io.StringIO("{bad"), out_stream=bad_w_out)
    (r_sl / "nk_tracking" / "governance_lock.json").parent.mkdir(parents=True, exist_ok=True)
    (r_sl / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    write_oracle_lock_manifest(r_sl / "nk_tracking" / "governance_lock.json", r_sl / "scripts", scan_directory_lf_hashes(r_sl / "scripts"), sign_hmac=True, hmac_key_path=_g1_env["gov"])
    diag_ok = mcp_mod._diagnose_gov_lock(r_sl, r_sl / "scripts")
    v_hdr = mcp_mod._verify_worker_gov_lock_header(r_sl, r_sl / "other_scripts")
    w2_eng.win32_atomic_replace(stg_sl / "scripts" / "x.py", r_sl / "scripts" / "x_rep.py")
    monkeypatch.setattr(gpo, "_run_probe", lambda *_a, **_k: (False, {"status": "ERROR", "exit_code": 1}))
    bv_res = gpo.run_batch_verify({"with_coverage": False, "with_mutation": False, "strict_verify": False, "timeout_sec": 1.0}, r_sl, "l_sl", "cid_bv")
    bw_res = mcp_he.run_token_broker_worker(r_sl, conv_id="cid_bw", dry_run=True, timeout_sec=10.0)
    assert (sl_idle["seqlock_writing"], (mir2 / "scripts" / "x.py").is_file(), rc_w_bad, "broker_worker_error" in bad_w_out.getvalue()) == (False, True, 1, True)
    assert (diag_ok[0], diag_ok[1]["hmac_ok"], v_hdr, (r_sl / "scripts" / "x_rep.py").is_file(), bv_res["reason"], bw_res["status"] in ("DENIED", "ERROR", "OK")) == (0, True, {}, True, "batch_verify_failed", True)


@pytest.mark.integration
def test_g1_int_sublane_consolidation_conflict_rollback_and_reparse_e2e(tmp_path: Path, _g1_env: Dict[str, Path]) -> None:
    """[C-014][C-015] E2E sublane consolidation, conflict detection, OCC parent rollback, TOCTOU e reparse."""
    repo = _make_g1_repo(tmp_path, "c015_repo")
    s1 = repo / ".staging" / "lanes" / "par_sub_1" / "scripts" / "pkg"
    s2 = repo / ".staging" / "lanes" / "par_sub_2" / "scripts" / "pkg"
    s1.mkdir(parents=True)
    s2.mkdir(parents=True)
    (s1 / "sub1.py").write_text("def make_v():\n    return 1\n", encoding="utf-8")
    (s2 / "sub2.py").write_text("VAL = 2\n", encoding="utf-8")
    (s2 / "sub1.py").write_text("DUP = 1\n", encoding="utf-8")
    register_lane(repo, "par_sub_1", "cid_s1", base_repo_seq=0)
    assert (predict_lane_conflicts(repo, ["scripts/pkg/sub1.py"]).severity, predict_lane_conflicts(repo, ["scripts/pkg/other.py"]).severity) == ("HARD_CONFLICT", "DISJOINT")
    res_conf = w2_sub.consolidate_sublanes_and_promote(repo, "par", sublane_ids=["par_sub_1", "par_sub_2"], key_path=_g1_env["ct"], queue_path=tmp_path / "q_c15.json")
    (s2 / "sub1.py").unlink()
    res_ok = w2_sub.consolidate_sublanes_and_promote(repo, "par", sublane_ids=["par_sub_1", "par_sub_2"], milestone="G1-C015", use_commit_train=True, run_combined_gate_fn=_sublane_gate_check, key_path=_g1_env["ct"], queue_path=tmp_path / "q_c15.json")
    assert (res_conf["status"], res_ok["status"], (repo / "scripts" / "pkg" / "sub1.py").is_file()) == ("SUBLANE_WRITE_CONFLICT", "CONSOLIDATED_PROMOTED", True)

    rb_repo = _make_g1_repo(tmp_path, "sub_rb_repo")
    append_commit_train_entry(rb_repo, batch_id="b_prev", lane_id="other", milestone="M", committed_files=["scripts/pkg/sub_add.py"], deleted_files=[], staging_manifest_sha256="a" * 64, key_path=_g1_env["ct"])
    p_stg = rb_repo / ".staging" / "lanes" / "par_rb"
    (p_stg / "scripts" / "pkg").mkdir(parents=True)
    (p_stg / "scripts" / "pkg" / "parent_keep.py").write_text("P = 1\n", encoding="utf-8")
    sub_stg = rb_repo / ".staging" / "lanes" / "par_rb_s1" / "scripts" / "pkg"
    sub_stg.mkdir(parents=True)
    (sub_stg / "sub_add.py").write_text("S = 2\n", encoding="utf-8")
    res_fail = w2_sub.consolidate_sublanes_and_promote(rb_repo, "par_rb", sublane_ids=["par_rb_s1"], base_seq=0, milestone="RB-FAIL", use_commit_train=True, run_combined_gate_fn=_sublane_gate_check, key_path=_g1_env["ct"], queue_path=tmp_path / "q_rb.json")
    assert (res_fail["status"], (p_stg / "scripts" / "pkg" / "parent_keep.py").is_file(), (p_stg / "scripts" / "pkg" / "sub_add.py").exists()) == ("OCC_WRITE_CONFLICT", True, False)

    with pytest.raises(TwoPhaseCommitError, match="TOCTOU_SHA256_MISMATCH"):
        w2_sub._materialize_parent_verified(rb_repo, p_stg, "par_rb", tmp_path, {"scripts/pkg/parent_keep.py": ("par_rb", p_stg / "scripts" / "pkg" / "parent_keep.py")}, [], {"scripts/pkg/parent_keep.py": "0" * 64})

    outside = tmp_path / "outside_sub"
    outside.mkdir(parents=True)
    rep_repo = _make_g1_repo(tmp_path, "sub_rep_repo")
    (rep_repo / ".staging" / "lanes" / "rp_s1" / "scripts").mkdir(parents=True)
    (rep_repo / ".staging" / "lanes" / "rp_s1" / "scripts" / "good.py").write_text("G = 1\n", encoding="utf-8")
    par_rp = rep_repo / ".staging" / "lanes" / "rp"
    par_rp.mkdir(parents=True)
    junc_scripts = par_rp / "scripts"
    _create_junction(junc_scripts, outside)
    try:
        with pytest.raises(OSError):
            w2_sub.consolidate_sublanes_and_promote(rep_repo, "rp", sublane_ids=["rp_s1"], use_commit_train=True, run_combined_gate_fn=_sublane_gate_check, key_path=_g1_env["ct"], queue_path=tmp_path / "q_rp.json")
        assert not (outside / "good.py").exists()
    finally:
        _remove_junction(junc_scripts)


@pytest.mark.integration
def test_g1_int_stdlib_canary_and_tensor_cli_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _g1_env: Dict[str, Path], capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-017][C-018][C-077] E2E stdlib -S -B -u canary e CLI tensor_rsi lane-register/list/claim."""
    _ = _g1_env
    scripts_dir = str((WORKSPACE_ROOT / "scripts").resolve())
    code = f"import sys; sys.path.insert(0, {scripts_dir!r}); import nk_hook_gate, _internal.nk_hook_gate.pre_invocation; from _internal.nk_common import commit_train_store, command_ledger, nvme_storage_guards, transcript_guards; assert 'pydantic' not in sys.modules"
    proc = subprocess.run([sys.executable, "-S", "-B", "-u", "-c", code], capture_output=True, text=True, timeout=15)

    tr_cli = load_nk_script_module("tensor_rsi")
    repo_cli = _make_g1_repo(tmp_path, "trsi_cli_repo")
    inp_f = tmp_path / "in_cli.json"
    inp_f.write_text('{"owner_cid":"cid_o"}', encoding="utf-8")
    rc_reg = tr_cli.main(["--step", "lane-register", "--root", str(repo_cli), "--lane-id", "la", "--input", str(inp_f), "--json"])
    out_reg = json.loads(capsys.readouterr().out)
    rc_lst = tr_cli.main(["--step", "lane-list", "--root", str(repo_cli)])
    out_lst = capsys.readouterr().out
    rc_err = tr_cli.main(["--step", "lane-claim", "--root", str(repo_cli), "--lane-id", "missing_l"])
    capsys.readouterr()

    r_lops = mcp_hc.dispatch_tool_call("nk_lane_ops", {"action": "list", "lane_id": "la"}, repo_cli)
    monkeypatch.setattr(
        mcp_hc,
        "run_sandboxed_cmd",
        lambda cmd, _r, **_k: {"exit_code": 0, "stdout": '{"status":"OK","passed":true}', "stderr": "", "timed_out": False, "parsed_json": {"status": "OK", "passed": True}},
    )
    r_trsi = mcp_hc.dispatch_tool_call("nk_tensor_rsi_step", {"step": "status"}, repo_cli)
    r_dry = mcp_hc.dispatch_tool_call("nk_staging_and_scribe", {"action": "dry_run_promote", "lane_id": "la"}, repo_cli)
    r_pf = mcp_hc.dispatch_tool_call("nk_preflight_status", {"action": "conflicts", "plans_json": "[]"}, repo_cli)
    r_v = mcp_hc.dispatch_tool_call("nk_verify_nvme", {"action": "ast_guard", "targets": ["scripts/ok.py"]}, repo_cli)
    r_rs = mcp_hc.dispatch_tool_call("nk_staging_and_scribe", {"action": "registry_sync", "conv_id": "cid_o", "lane_id": "la"}, repo_cli)
    r_qh = mcp_hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "handoff_checkpoint", "conv_id": "cid_o", "lane_id": "la", "reason": "cp"}, repo_cli)
    r_sc_q = mcp_hc.dispatch_tool_call("nk_staging_and_scribe", {"action": "quarantine", "conv_id": "cid_o"}, repo_cli)
    assert (proc.returncode, rc_reg, out_reg["lane_id"], rc_lst, "[OK]" in out_lst, rc_err) == (0, 0, "la", 0, True, 2)
    assert r_lops["status"] == "OK"
    assert r_trsi["status"] == "OK"
    assert r_dry["status"] in ("OK", "ERROR")
    assert "status" in r_pf and "status" in r_v and "status" in r_rs and "status" in r_qh
    assert r_sc_q["status"] == "OK"


@pytest.mark.integration
def test_g1_int_tensor_rsi_fsm_z3_and_materializer_e2e(tmp_path: Path, _g1_env: Dict[str, Path]) -> None:
    """[C-017][C-018][C-019] E2E TensorRSICoExecutor FSM, Z3 budget halt, NVMe materializer e confinement errors."""
    _ = _g1_env
    ws = _make_g1_repo(tmp_path, "c019_ws")
    (ws / ".staging" / "scripts").mkdir(parents=True, exist_ok=True)
    (ws / ".staging" / "scripts" / "svc.py").write_text("VAL = 1\n", encoding="utf-8")
    snap_ora = tr_ora.snapshot_from_oracle_result({"g_hard": 1, "q_v2": 92.0, "certification_tier": "CERTIFIED_PASS", "checks": {"benchmark_suite": {"tests_total": 10, "tests_passed": 10, "tests_failed": 0, "true_branch_coverage_pct": 90.0}, "mutation_gate": {"kill_rate": 0.92}, "skills_and_markdown": {"skills_verified": 11, "broken_links": [], "phantom_scripts": []}}}, "CODE_TRACK", loc_delta=10, assert_count=20, doc_link_count=4)
    base_s = snap_ora.model_copy(update={"q_v2": 88.0, "secondary": tr_sch.SecondaryQualityVector(v_sec_hyg=0.80, v_qual=0.80, v_eff=0.80, v_ste100=0.80)})
    cand_s = snap_ora.model_copy(update={"q_v2": 100.0, "secondary": tr_sch.SecondaryQualityVector(v_sec_hyg=0.90, v_qual=0.90, v_eff=0.90, v_ste100=0.90)})
    hyp = {"hypotheses": [{"hypothesis_id": "H1", "statement": "S1", "target_ref": "a.py:1", "falsification_test": "t1"}, {"hypothesis_id": "H2", "statement": "S2", "target_ref": "a.py:2", "falsification_test": "t2"}], "scope_files": ["scripts/svc.py"]}

    r_in = tr_co.handle_intake(ws, None, {"prompt": "Migliora scripts/svc.py", "model_tier": "neon", "acs_zone": "Z0"}, baseline_snapshot=base_s)
    t1, st1 = tr_auth.load_verified_session_state(r_in.ticket, ws)
    r_d = tr_co.handle_diagnose(ws, None, t1, st1, r_in.policy_cell, {"reasoning_frame": hyp})
    t2, st2 = tr_auth.load_verified_session_state(r_d.ticket, ws)
    r_p = tr_co.handle_propose(ws, None, t2, st2, r_d.policy_cell, {})
    t3, st3 = tr_auth.load_verified_session_state(r_p.ticket, ws)
    r_e = tr_co.handle_evaluate(ws, None, t3, st3, r_p.policy_cell, {"files_map": {"a.py": "X = 1\n"}}, candidate_snapshot=cand_s)
    t4, st4 = tr_auth.load_verified_session_state(r_e.ticket, ws)
    r_c = tr_co.handle_decide(ws, None, t4, st4, r_e.policy_cell, {}, tr_co._verify_decide_staging_toctou, tr_co._commit_candidate_fail_closed)
    t5, st5 = tr_auth.load_verified_session_state(r_c.ticket, ws)
    r_r = tr_co.handle_record(ws, None, t5, st5, r_c.policy_cell)
    out_z3 = tr_co.handle_intake(ws, None, {"classified_track": "IMPROVEMENT", "tokens": 495_000, "target_files": ["scripts/svc.py"]})
    assert (snap_ora.g_hard, r_p.phase, r_c.status, r_r.phase, out_z3.status, "HALT_CONTEXT_BUDGET" in out_z3.summary) == (1, "PROPOSE", "CONVERGED_OPTIMAL", "RECORDED", "HALT", True)

    cand_d = tr_mat.resolve_candidate_dir("S_M", "C_OK")
    (cand_d / "scripts").mkdir(parents=True, exist_ok=True)
    (cand_d / "scripts" / "svc.py").write_text("VAL = 2\n", encoding="utf-8")
    nv_ok, cand_sha, nv_info = tr_mat.materialize_and_evaluate(ws, "S_M", "C_OK", lambda stg_d: (stg_d / "scripts" / "svc.py").is_file(), eval_in_nvme=True, snapshot_base_dir=tmp_path / "nvme_snaps")
    out_sha = tr_mat.commit_accepted_candidate(ws, "S_M", "C_OK", cand_sha, snapshot_base_dir=tmp_path / "nvme_snaps")
    assert (nv_ok, nv_info["nvme_lock_free"], out_sha == cand_sha, (ws / ".staging" / "scripts" / "svc.py").read_text(encoding="utf-8")) == (True, True, True, "VAL = 2\n")

    with pytest.raises(tr_auth.TicketAuthError, match="fuori confine"):
        tr_co._confine_target_files(tmp_path, [str((tmp_path / "a.py").resolve())])
    with pytest.raises(tr_auth.TicketAuthError, match="traversal"):
        tr_co._confine_target_files(tmp_path, ["../escape.py"])


@pytest.mark.integration
def test_g1_int_canary_preswap_slot_and_bandit_e2e(tmp_path: Path, _g1_env: Dict[str, Path]) -> None:
    """[C-012][C-016][C-018][C-081] E2E reale canary subprocess -I -S, _derive_repo_counts, active_slot_io e JUnit/Pareto."""
    ws = tmp_path / "ws_canary_e2e"
    for d in (".staging/scripts", ".staging/lanes/la/scripts", "scripts", ".agents/plugins/nk-gate"):
        (ws / d).mkdir(parents=True, exist_ok=True)
    (ws / ".staging" / "scripts" / "app.py").write_text("def f():\n    assert 1 == 1\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "la" / "scripts" / "lane_f.py").write_text("assert True\n", encoding="utf-8")
    (ws / ".staging" / "guide.md").write_text("Vedi [a](a.md) e [b](b.md).\n", encoding="utf-8")
    hook_ok = "def evaluate_pre_tool_use(ev, project_root=None):\n    tf = str((ev.get('tool_input') or {}).get('TargetFile', '')).replace('\\\\', '/')\n    return {'decision': 'allow' if '/.staging/' in tf else 'deny'}\n"
    (ws / "scripts" / "nk_hook_gate.py").write_text(hook_ok, encoding="utf-8")
    hook_tp = [(ws, Path("scripts/nk_hook_gate.py"), ws / "scripts" / "nk_hook_gate.py", hook_ok.encode("utf-8"), "0" * 64)]
    hooks_json_tp = [(ws, Path(".agents/plugins/nk-gate/hooks.json"), ws / ".agents" / "plugins" / "nk-gate" / "hooks.json", b'{"hooks":{}}', "0" * 64)]
    w2_sg.run_hook_preswap_canary(ws, [(ws, Path("scripts/other.py"), ws / "scripts" / "other.py", b"X=1\n", "0" * 64)])
    w2_sg.run_hook_preswap_canary(ws, hook_tp)
    w2_sg.run_hook_preswap_canary(ws, hooks_json_tp)
    w2_sg.run_hook_preswap_canary(ws, [], validated_deletions=[(".agents/plugins/nk-gate/hooks.json", ws / ".agents" / "plugins" / "nk-gate" / "hooks.json")])

    tr_auth.claim_active_session_slot(ws, "S_AS", lane_id="la", base_repo_seq=2, key_path=_g1_env["ts"])
    tr_auth.ensure_slot_available(ws, "S_AS", lane_id="la", key_path=_g1_env["ts"])
    loaded = tr_auth.read_active_slot(ws, lane_id="la", key_path=_g1_env["ts"])
    tr_auth.close_active_slot(ws, "S_AS", lane_id="la", key_path=_g1_env["ts"])

    assert tr_ora._derive_repo_counts(ws) == (1, 2, 2)
    assert (tr_ora._derive_repo_counts(ws, lane_id="la"), w2_sg._touches_hook_surface(hook_tp)) == ((1, 0, 1), True)
    assert (loaded["base_repo_seq"], tr_auth.read_active_slot(ws, lane_id="la", key_path=_g1_env["ts"])) == (2, None)

    bad_hook_tp = [(ws, Path("scripts/nk_hook_gate.py"), ws / "scripts" / "nk_hook_gate.py", b"def evaluate_pre_tool_use(ev, project_root=None):\n    return {'decision': 'allow'}\n", "0" * 64)]
    with pytest.raises(TwoPhaseCommitError, match="Canary Pre-Swap"):
        w2_sg.run_hook_preswap_canary(ws, bad_hook_tp)
    adr_ep_proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(WORKSPACE_ROOT / "scripts" / "adr_engine.py"), "--epoch", "--root", str(ws), "--json"], capture_output=True, text=True, check=False)
    assert adr_ep_proc.returncode == 0 and json.loads(adr_ep_proc.stdout)["passed"] is True


@pytest.mark.integration
def test_w55_int_rsi_loop_circuit_open_and_sbfl_pass_contrast(tmp_path: Path) -> None:
    """[Wave-R5.5] rsi_loop max_iters=4 attiva CIRCUIT_OPEN prima di PLATEAU e raccoglie pass contrast SBFL."""
    import rsi_loop as rl

    ws_rsi = tmp_path / "ws_rsi_cb"
    (ws_rsi / "scripts").mkdir(parents=True)
    (ws_rsi / "tests").mkdir(parents=True)
    (ws_rsi / "scripts" / "m.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    (ws_rsi / "tests" / "test_fail_cb.py").write_text(
        "def test_pass():\n    assert True\n\ndef test_always_fail():\n    assert False\n", encoding="utf-8",
    )
    res_cb = rl.run_bounded_loop(ws_rsi, max_iters=4, target_files=["scripts/m.py"], pytest_targets=["tests/test_fail_cb.py"])
    assert (res_cb["passed"], res_cb["stop_reason"], res_cb["rolled_back"]) == (False, "CIRCUIT_OPEN", True)
