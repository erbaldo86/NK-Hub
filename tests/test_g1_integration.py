# -*- coding: utf-8 -*-
"""
Suite integration Grid G1 Zero-Mock per Promoter/JournalV3, Commit Train OCC, Sublanes, Tensor-RSI FSM & S-OMEGA.
Modulo: tests/test_g1_integration.py (C-011..C-020, C-073, C-074, C-077, C-080, C-081).
"""

from __future__ import annotations

import ast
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
from typing import Any, Dict, Iterator, List, Tuple

import pytest

from _internal.nk_common.commit_train_store import (
    append_commit_train_entry,
    ensure_commit_train_hmac_key,
    read_commit_train_head,
    set_commit_train_seqlock,
    verify_commit_train_chain,
)
from _internal.nk_common.command_ledger import (
    sign_report_payload,
    verify_command_ledger,
    verify_report_payload,
)
from _internal.nk_common.dag_wave_scheduler import predict_lane_conflicts
from _internal.nk_common.io import canonical_json_bytes, compute_staging_manifest_sha256
from _internal.nk_common.lane_registry import register_lane
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, get_named_mutex_name, repo_path_hash12
from _internal.nk_common.oracle_lock import (
    compute_lf_sha256,
    ensure_governance_lock_hmac_key,
    scan_directory_lf_hashes,
    verify_governance_lock_hmac,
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
from _internal.nk_sovereign_mcp import handlers_exec as mcp_he, token_broker as mcp_tb
from _internal import nk_sovereign_mcp as gpo, tensor_rsi as tr_auth
from _internal.quality_baseline_manager.ratchet_core import compute_baseline_file_sha256, update_baseline_metrics
from _internal.tensor_rsi import (
    co_executor as tr_co,
    cold_warm_bandit as tr_cwb,
    materializer as tr_mat,
    oracle_bridge as tr_ora,
    schemas as tr_sch,
)
from _internal.win32_2pc_engine import (
    TwoPhaseCommitEngine,
    canary_preswap as w2_sg,
    commit_train_orchestrator as w2_cto,
    delta_regate as w2_dr,
    governance_auth as gov_auth,
    guards_ratchet as w2_gr,
    lock_refreeze as w2_lr,
    promoter as w2_prom,
    sublane_consolidator as w2_sub,
    tensor_session_guard as w2_tsg,
)
from _internal.win32_2pc_engine.commit_train_orchestrator import run_commit_train_promote
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
from _internal.win32_2pc_engine.delta_regate import (
    _resolve_t2_regate_targets,
    build_seqlock_consistent_mirror,
    capture_public_signatures_snapshot,
    run_delta_regate,
)
from _internal.win32_2pc_engine.journal import BatchJournalV2, MultiBatchJournalV3
from _internal.win32_2pc_engine.lock_refreeze import verify_impacted_locks_pre_swap
from _internal.win32_2pc_engine.promoter import promote_staging_to_production
from _internal.win32_2pc_engine.sublane_consolidator import consolidate_sublanes_and_promote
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
        for rel in ("__init__.py", "_boot.py", "nk_hook_gate.py", "nk_sovereign_mcp.py", "win32_2pc_engine.py", "_internal/__init__.py"):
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


@contextmanager
def _temp_env_ctx(overrides: Dict[str, str], tmp_dir: Path | None = None) -> Iterator[None]:
    saved = {k: os.environ.get(k) for k in overrides}
    prev_tmp = tempfile.tempdir
    try:
        for k, v in overrides.items():
            os.environ[k] = v
        if tmp_dir is not None:
            tmp_dir.mkdir(parents=True, exist_ok=True)
            tempfile.tempdir = str(tmp_dir)
        yield
    finally:
        tempfile.tempdir = prev_tmp
        for k, old in saved.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old


@contextmanager
def _temp_stdin_ctx(raw_text: str) -> Iterator[None]:
    prev_in = sys.stdin
    try:
        sys.stdin = io.StringIO(raw_text)
        yield
    finally:
        sys.stdin = prev_in


def _build_g1_keys_and_env(tmp_path: Path, prefix: str = "g1") -> tuple[Dict[str, Path], Dict[str, str]]:
    kdir = tmp_path / f"keys_{prefix}"
    kdir.mkdir(parents=True, exist_ok=True)
    keys = {
        "ct": kdir / "ct.key",
        "jv3": kdir / "jv3.key",
        "ts": kdir / "ts.key",
        "gov": kdir / "gov.key",
        "rep": kdir / "rep.key",
        "grant": kdir / "grant.key",
    }
    keys["ts"].write_bytes(b"tensor_secret_key_for_g1_integration_0123456789")
    for k_name, b_val in (("gov", b"g"), ("rep", b"r"), ("grant", b"s")):
        keys[k_name].write_bytes(b_val * 32)
    sys_tmp = tmp_path / f"sys_tmp_{prefix}"
    hooks_tmp = tmp_path / f"hooks_{prefix}"
    sys_tmp.mkdir(parents=True, exist_ok=True)
    hooks_tmp.mkdir(parents=True, exist_ok=True)
    env = {
        "NK_COMMIT_TRAIN_HMAC_KEY_PATH": str(keys["ct"]),
        "NK_JOURNAL_V3_HMAC_KEY_PATH": str(keys["jv3"]),
        "NK_TENSOR_RSI_HMAC_KEY_PATH": str(keys["ts"]),
        "NK_GOVERNANCE_HMAC_KEY_PATH": str(keys["gov"]),
        "NK_GOVERNANCE_NONCE_STORE_PATH": str(kdir / "nonces.json"),
        "NK_REPORT_SIGNING_HMAC_KEY_PATH": str(keys["rep"]),
        "NK_SESSION_GRANT_HMAC_KEY_PATH": str(keys["grant"]),
        "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH": str(keys["grant"]),
        "NK_COMMAND_LEDGER_PATH": str(tmp_path / f"{prefix}_led.jsonl"),
        "NK_ROLLBACK_SNAPSHOTS_DIR": str(tmp_path / f"{prefix}_snaps"),
        "NK_COMMIT_TRAIN_DIR": str(tmp_path / f"{prefix}_ct"),
        "NK_HOOKS_TEMP_DIR": str(hooks_tmp),
        "NK_PARALLEL_DIR": str(tmp_path / f"{prefix}_parallel"),
        "LOCALAPPDATA": str(tmp_path / f"{prefix}_lapp"),
        "TEMP": str(sys_tmp),
        "TMP": str(sys_tmp),
    }
    return keys, env


@pytest.fixture
def _g1_env(tmp_path: Path) -> Iterator[Dict[str, Path]]:
    keys, env = _build_g1_keys_and_env(tmp_path, "iso")
    with _temp_env_ctx(env, tmp_path / "sys_tmp_iso"):
        yield keys


def _setup_g1_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Path]:
    keys, env = _build_g1_keys_and_env(tmp_path, "mp")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(tempfile, "tempdir", env["TEMP"])
    return keys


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


def _valid_baseline_metrics(tests_count: int = 100) -> Dict[str, object]:
    return {
        "total_golden_tests": tests_count, "unit_tests_total": tests_count,
        "unit_tests_passed": tests_count, "unit_tests_pass_pct": 100.0, "pass_rate_pct": 100.0,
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


def _mk_snap(**overrides: Any) -> tr_sch.MetricSnapshot:
    prim_kw: Dict[str, Any] = {
        "p_pass": 1.0, "k_mut": 0.90, "c_branch": 0.88,
        "critical_count": 0, "high_count": 0, "doc_drift_count": 0, "semantic_drift_count": 0,
    }
    for key in list(prim_kw):
        if key in overrides:
            prim_kw[key] = overrides.pop(key)
    sec_kw: Dict[str, Any] = {"v_sec_hyg": 0.80, "v_qual": 0.80, "v_eff": 0.80, "v_ste100": 0.80}
    for key in list(sec_kw):
        if key in overrides:
            sec_kw[key] = overrides.pop(key)
    base_kw: Dict[str, Any] = {
        "intent_track": "CODE_TRACK", "g_hard": 1, "q_v2": 90.0, "delta_k": 1,
        "certification_tier": "CERTIFIED_PASS", "state_hash": "a" * 64,
        "primary": tr_sch.PrimaryInvariantVector(**prim_kw),
        "secondary": tr_sch.SecondaryQualityVector(**sec_kw),
        "tests_total": 12, "failed_tests": 0, "tests_skipped": 0,
        "assert_count": 24, "doc_link_count": 4, "skill_count": 11,
    }
    base_kw.update(overrides)
    return tr_sch.MetricSnapshot(**base_kw)


# --- Exported helpers imported by tests/stress/test_g1_stress.py (keep intact) ---

def _setup_tier_c_e2e_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> tuple[Path, Dict[str, Path]]:
    from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files

    keys = _setup_g1_env(tmp_path, monkeypatch)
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


def _assert_locks_zero_drift(repo: Path, gov_key: Path) -> None:
    gov_p, ora_p = repo / "nk_tracking" / "governance_lock.json", repo / "nk_tracking" / "oracle_lock.json"
    gov_data = json.loads(gov_p.read_text(encoding="utf-8"))
    assert verify_governance_lock_hmac(gov_data, key_path=gov_key) == (True, "ok")
    assert verify_oracle_lock_manifest(gov_p, repo / "scripts")["passed"] is True
    assert verify_oracle_lock_manifest(ora_p, repo / "tests")["passed"] is True


def _read_locks_zero_drift(repo: Path, gov_key: Path) -> Tuple[Tuple[bool, str], bool, bool]:
    gov_p, ora_p = repo / "nk_tracking" / "governance_lock.json", repo / "nk_tracking" / "oracle_lock.json"
    gov_data = json.loads(gov_p.read_text(encoding="utf-8"))
    return (
        verify_governance_lock_hmac(gov_data, key_path=gov_key),
        bool(verify_oracle_lock_manifest(gov_p, repo / "scripts")["passed"]),
        bool(verify_oracle_lock_manifest(ora_p, repo / "tests")["passed"]),
    )


# --- 0-assert _run_* / _setup_* helpers for the 7 integration tests ---

def _run_promoter_rollforward_and_seqlock(tmp_path: Path, keys: Dict[str, Path]) -> Tuple[Any, ...]:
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
    _mint_lane_slot(repo, "lane_c13", keys["ts"])
    res = w2_prom.promote_staging_to_production(repo_root=repo, lane_id="lane_c13", milestone="G1-C013", use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=keys["ct"])

    repo2 = _make_g1_repo(tmp_path, "gt14_seqlock_repo")
    app_p = repo2 / "scripts" / "pkg" / "app.py"
    app_p.write_text("V = 1\n", encoding="utf-8")
    update_baseline_metrics(str(repo2 / "nk_tracking" / "quality_baseline.json"), _valid_baseline_metrics(100), reason="INIT")
    _, jf_prep, _ = MultiBatchJournalV3.begin_batch(repo2, [("scripts/pkg/app.py", app_p)], lane_id="l_crash", milestone="CR")
    app_p.write_text("V = 999\n", encoding="utf-8")
    set_commit_train_seqlock(repo2, writing=True, key_path=keys["ct"])
    (repo2 / ".staging" / "lanes" / "l_rec" / "scripts" / "pkg").mkdir(parents=True)
    (repo2 / ".staging" / "lanes" / "l_rec" / "scripts" / "pkg" / "app.py").write_text("V = 2\n", encoding="utf-8")
    _mint_lane_slot(repo2, "l_rec", keys["ts"])
    res_ok = w2_prom.promote_staging_to_production(repo_root=repo2, lane_id="l_rec", milestone="REC-1", use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=keys["ct"])
    head_ok = read_commit_train_head(repo2, key_path=keys["ct"])
    (repo2 / ".staging" / "lanes" / "l_err" / "scripts" / "pkg").mkdir(parents=True)
    (repo2 / ".staging" / "lanes" / "l_err" / "scripts" / "pkg" / "app.py").write_text("V = 3\n", encoding="utf-8")
    _mint_lane_slot(repo2, "l_err", keys["ts"])
    return (
        res["passed"], res["status"], res["deleted_files"], (repo / "scripts" / "pkg" / "added.py").is_file(),
        (repo / "scripts" / "pkg" / "old_del.py").exists(), jf_rf.exists(), res["committed_seq"],
        res_ok["passed"], jf_prep.exists(), app_p.read_text(encoding="utf-8"), head_ok["seqlock_writing"], repo2,
    )


def _run_ext_refreeze_and_cli_recovery(tmp_path: Path, keys: Dict[str, Path]) -> Tuple[Any, ...]:
    ext_repo = tmp_path / "ext_app_repo"
    for rel in ("src_app", "tests", "scripts", "nk_tracking", ".staging/lanes/la/tests", ".staging/lanes/la/scripts"):
        (ext_repo / rel).mkdir(parents=True, exist_ok=True)
    (ext_repo / "scripts" / "app_mod.py").write_text("V = 1\n", encoding="utf-8")
    (ext_repo / "tests" / "test_app.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    write_oracle_lock_manifest(ext_repo / "nk_tracking" / "governance_lock.json", ext_repo / "scripts", {"app_mod.py": compute_lf_sha256(ext_repo / "scripts" / "app_mod.py")})
    (ext_repo / ".staging" / "lanes" / "la" / "scripts" / "app_mod.py").write_text("V = 2\n", encoding="utf-8")
    (ext_repo / ".staging" / "lanes" / "la" / "tests" / "test_app.py").write_text("def test_a():\n    assert 2 == 2\n", encoding="utf-8")
    _mint_lane_slot(ext_repo, "la", keys["ts"])
    res_ext = w2_prom.promote_staging_to_production(repo_root=ext_repo, lane_id="la", milestone="EXT-OK", use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=keys["ct"])
    leftover = list(MultiBatchJournalV3.get_active_batches_dir(ext_repo).glob("*.json")) if MultiBatchJournalV3.get_active_batches_dir(ext_repo).exists() else []

    w2_cli = load_nk_script_module("win32_2pc_engine")
    cli_repo = _make_g1_repo(tmp_path, "cli_jm_repo")
    (cli_repo / ".staging" / "scripts").mkdir(parents=True)
    (cli_repo / ".staging" / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    cli_rcs = [call_script_main_captured(w2_cli, argv)[0] for argv in ([], ["--quarantine-staging", "--repo-root", str(cli_repo)], ["--commit-train", "--repo-root", str(cli_repo), "--lane-id", ""], ["--consolidate-sublanes", "--repo-root", str(cli_repo), "--parent-lane", "missing"])]
    stg_sha_dry = compute_staging_manifest_sha256(cli_repo / ".staging", exclude_lanes=True)
    rep_p = tmp_path / "dast_cli.json"
    rep_p.write_text(json.dumps(sign_report_payload("dast", {"status": "PASS", "passed": True, "sandbox_cleaned": True, "profile": "builder", "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}, cli_repo, stg_sha_dry, key_path=keys["rep"])), encoding="utf-8")
    w2_gr.validate_sandbox_report_not_dry_run(rep_p, repo_root=cli_repo, staging_manifest_sha256=stg_sha_dry)
    rc_dry, out_dry, _ = call_script_main_captured(w2_cli, ["--promote-staging", "--repo-root", str(cli_repo), "--dry-run"])

    j2_repo = _make_g1_repo(tmp_path, "j2_rec_repo")
    f2 = j2_repo / "scripts" / "pkg" / "j2.py"
    f2.write_text("ORIG = 1\n", encoding="utf-8")
    _bid2, jr2, bd2 = BatchJournalV2.begin_batch(j2_repo, [("scripts/pkg/j2.py", f2)])
    f2.write_text("DIRTY = 2\n", encoding="utf-8")
    rec_j2 = BatchJournalV2.recover_crashed_batches(j2_repo)
    BatchJournalV2.cleanup_journal(jr2, bd2)
    return (res_ext["passed"], "governance_lock.json" in res_ext["refrozen_locks"], leftover, cli_rcs, rc_dry, json.loads(out_dry)["dry_run"], (cli_repo / "scripts" / "x.py").exists(), len(rec_j2), f2.read_text(encoding="utf-8"))


def _run_occ_and_regate_setup(tmp_path: Path, keys: Dict[str, Path]) -> Tuple[Any, ...]:
    repo = _make_g1_repo(tmp_path, "c014_repo")
    (repo / "scripts" / "pkg" / "a.py").write_text("def fa(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (repo / "scripts" / "pkg" / "b.py").write_text("def fb(x: int) -> int:\n    return x + 2\n", encoding="utf-8")
    (repo / "tests" / "test_g0_p0_fast.py").write_text("def test_p0():\n    assert 1 == 1\n", encoding="utf-8")
    for lid, rel, src in (("lane_a", "scripts/pkg/a.py", "def fa(x: int) -> int:\n    return x + 10\n"), ("lane_b", "scripts/pkg/b.py", "def fb(x: int) -> int:\n    return x + 20\n"), ("lane_c", "scripts/pkg/a.py", "def fa(x: int) -> int:\n    return x + 99\n")):
        (repo / ".staging" / "lanes" / lid / "scripts" / "pkg").mkdir(parents=True)
        (repo / ".staging" / "lanes" / lid / rel).write_text(src, encoding="utf-8")
        _mint_lane_slot(repo, lid, keys["ts"])
        register_lane(repo, lid, f"cid_{lid}", base_repo_seq=0)
    mir, seq_m, retries_m = w2_dr.build_seqlock_consistent_mirror(repo, repo / ".staging" / "lanes" / "lane_a", lane_id="lane_a", key_path=keys["ct"])
    t2_tgts, t2_args = w2_dr._resolve_t2_regate_targets(mir, repo / ".staging" / "lanes" / "lane_a")
    reg_res = w2_dr.run_delta_regate(repo, repo / ".staging" / "lanes" / "lane_a", lane_id="lane_a", key_path=keys["ct"], run_gates_fn=_gate_audit_mirror)
    sigs = w2_dr.capture_public_signatures_snapshot(repo, ["scripts/pkg/a.py", "scripts/pkg/b.py"])
    qp = tmp_path / "q_c014.json"
    r_a = w2_cto.run_commit_train_promote(repo, lane_id="lane_a", base_seq=0, base_signatures=sigs, key_path=keys["ct"], queue_path=qp, run_gates_fn=_gate_audit_mirror)
    r_b = w2_cto.run_commit_train_promote(repo, lane_id="lane_b", base_seq=0, base_signatures=sigs, key_path=keys["ct"], queue_path=qp, run_gates_fn=_gate_audit_mirror)
    r_c = w2_cto.run_commit_train_promote(repo, lane_id="lane_c", base_seq=0, base_signatures=sigs, key_path=keys["ct"], queue_path=qp, run_gates_fn=_gate_audit_mirror)
    w2_cto.enqueue_lane(repo, "l_blk", rebase_count=3, barrier_threshold=2, queue_path=qp)
    out_blk = w2_cto.run_commit_train_promote(repo, lane_id="lane_a", base_seq=0, barrier_wait_sec=0.05, run_gates_fn=_gate_audit_mirror, key_path=keys["ct"], queue_path=qp)
    w2_cto.dequeue_lane(repo, "l_blk", queue_path=qp)

    r_sl = _make_g1_repo(tmp_path, "seqlock_repo")
    stg_sl = r_sl / ".staging" / "lanes" / "l_sl"
    (stg_sl / "scripts").mkdir(parents=True)
    for idx in range(6):
        (stg_sl / "scripts" / f"bad_{idx}.py").write_text("def broken(:\n", encoding="utf-8")
    rep_cap = w2_dr._audit_scripts_tree(stg_sl, prod_root=r_sl, staging_dir=stg_sl)
    for f in (stg_sl / "scripts").glob("bad_*.py"):
        f.unlink()
    (stg_sl / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    sl_head = set_commit_train_seqlock(r_sl, writing=True, key_path=keys["ct"])
    return (seq_m, retries_m, t2_tgts, t2_args, reg_res["passed"], r_a.passed, r_a.committed_seq, r_b.passed, r_b.committed_seq, r_c.status, out_blk.status, rep_cap["passed"], len(rep_cap["violations"]), sl_head["seqlock_writing"], r_sl, stg_sl)


def _run_sublane_reparse_probe(tmp_path: Path, keys: Dict[str, Path]) -> Tuple[bool, bool]:
    outside = tmp_path / "outside_sub"
    outside.mkdir(parents=True)
    rep_repo = _make_g1_repo(tmp_path, "sub_rep_repo")
    (rep_repo / ".staging" / "lanes" / "rp_s1" / "scripts").mkdir(parents=True)
    (rep_repo / ".staging" / "lanes" / "rp_s1" / "scripts" / "good.py").write_text("G = 1\n", encoding="utf-8")
    par_rp = rep_repo / ".staging" / "lanes" / "rp"
    par_rp.mkdir(parents=True)
    junc_scripts = par_rp / "scripts"
    _create_junction(junc_scripts, outside)
    raised = False
    try:
        try:
            w2_sub.consolidate_sublanes_and_promote(rep_repo, "rp", sublane_ids=["rp_s1"], use_commit_train=True, run_combined_gate_fn=_sublane_gate_check, key_path=keys["ct"], queue_path=tmp_path / "q_rp.json")
        except OSError:
            raised = True
        return raised, not (outside / "good.py").exists()
    finally:
        _remove_junction(junc_scripts)


def _run_tensor_fsm_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Tuple[Any, ...]:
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

    cand_d = tr_mat.resolve_candidate_dir("S_M", "C_OK")
    (cand_d / "scripts").mkdir(parents=True, exist_ok=True)
    (cand_d / "scripts" / "svc.py").write_text("VAL = 2\n", encoding="utf-8")
    nv_ok, cand_sha, nv_info = tr_mat.materialize_and_evaluate(ws, "S_M", "C_OK", lambda stg_d: (stg_d / "scripts" / "svc.py").is_file(), eval_in_nvme=True, snapshot_base_dir=tmp_path / "nvme_snaps")
    out_sha = tr_mat.commit_accepted_candidate(ws, "S_M", "C_OK", cand_sha, snapshot_base_dir=tmp_path / "nvme_snaps")
    return (proc.returncode, rc_reg, out_reg["lane_id"], rc_lst, "[OK]" in out_lst, rc_err, snap_ora.g_hard, r_p.phase, r_c.status, r_r.phase, out_z3.status, "HALT_CONTEXT_BUDGET" in out_z3.summary, nv_ok, nv_info["nvme_lock_free"], out_sha == cand_sha, (ws / ".staging" / "scripts" / "svc.py").read_text(encoding="utf-8"))


def _run_canary_slot_and_bandit_e2e(tmp_path: Path, keys: Dict[str, Path]) -> Tuple[Any, ...]:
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

    tr_auth.claim_active_session_slot(ws, "S_AS", lane_id="la", base_repo_seq=2, key_path=keys["ts"])
    tr_auth.ensure_slot_available(ws, "S_AS", lane_id="la", key_path=keys["ts"])
    loaded = tr_auth.read_active_slot(ws, lane_id="la", key_path=keys["ts"])
    tr_auth.close_active_slot(ws, "S_AS", lane_id="la", key_path=keys["ts"])

    junit_p = tmp_path / "junit.xml"
    junit_p.write_text('<testsuite><testcase classname="tests.test_a" name="test_1"><failure/></testcase><testcase classname="tests.test_a" name="test_2"><error/></testcase></testsuite>', encoding="utf-8")
    nids = tr_cwb.extract_failed_nodeids_from_junit(junit_p)
    flaky_n, perm_n = tr_cwb.classify_flaky_nodeids(nids, rerun_fn=lambda nid: nid.endswith("test_1"), reruns=2)
    arc = tr_cwb.ParetoArchive(max_size=2, workspace_root=ws)
    for idx in range(4):
        arc.add_feasible({"state_hash": f"s{idx}", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 85.0 + idx, "secondary": [0.9 - idx * 0.1]})
    bad_hook_tp = [(ws, Path("scripts/nk_hook_gate.py"), ws / "scripts" / "nk_hook_gate.py", b"def evaluate_pre_tool_use(ev, project_root=None):\n    return {'decision': 'allow'}\n", "0" * 64)]
    return (
        tr_ora._derive_repo_counts(ws), tr_ora._derive_repo_counts(ws, lane_id="la"),
        w2_sg._touches_hook_surface(hook_tp), loaded["base_repo_seq"], tr_auth.read_active_slot(ws, lane_id="la", key_path=keys["ts"]),
        nids, flaky_n, perm_n, len(arc.entries), ws, bad_hook_tp,
    )


def _run_tier_b_broker_e2e(tmp_path: Path, keys: Dict[str, Path]) -> Tuple[Any, ...]:
    from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files

    repo = _make_g1_repo(tmp_path, "somega_broker_e2e")
    handoff_stub = repo / "scripts" / "nk_session_handoff.py"
    handoff_stub.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    tp_f = tmp_path / "tp_broker_e2e.jsonl"
    tp_f.write_text('{"source": "USER", "content": "ok"}\n', encoding="utf-8")
    (repo / "tests" / "test_tierb.py").write_text("def test_tb() -> None:\n    assert False\n", encoding="utf-8")
    olock_p = repo / "nk_tracking" / "oracle_lock.json"
    write_oracle_lock_manifest(olock_p, repo / "tests", _hash_target_files(repo / "tests", exclude_paths={olock_p.resolve()}))

    stg_lane = repo / ".staging" / "lanes" / "lane_brk"
    (stg_lane / "tests").mkdir(parents=True)
    (stg_lane / "tests" / "test_tierb.py").write_text("def test_tb() -> None:\n    assert True\n", encoding="utf-8")
    stg_sha = compute_staging_manifest_sha256(stg_lane, exclude_lanes=False)
    cid = "cid_broker_e2e"
    register_lane(repo, "lane_brk", cid, base_repo_seq=0)
    hooks_d = Path(os.environ["NK_HOOKS_TEMP_DIR"])
    (hooks_d / f"l0_gate_{cid}.json").write_text(json.dumps(sign_l0_gate_payload({"brief_id": "IB-20261201-E2E001"}, repo_root=repo, conv_id=cid, key_path=keys["grant"])), encoding="utf-8")
    _mint_lane_slot(repo, "lane_brk", keys["ts"])
    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_brk.json"
    slot_d = json.loads(slot_p.read_text(encoding="utf-8"))
    slot_d.pop("hmac_sha256", None)
    slot_d.update({"conv_id": cid, "strict_verified": True})
    slot_d["hmac_sha256"] = hmac.new(keys["ts"].read_bytes().strip(), canonical_json_bytes(slot_d), hashlib.sha256).hexdigest()
    slot_p.write_text(json.dumps(slot_d), encoding="utf-8")

    issue_session_grant(repo, cid, "a" * 64, "b" * 64, scope_prefixes=("tests/",), max_promotions=3, allowed_tier="TIER_B_ONLY", key_path=keys["grant"], l0_brief_id="IB-20261201-E2E001")
    dast_rep = sign_report_payload("dast", {"status": "PASS", "passed": True, "f_holdout": 0, "sandbox_cleaned": True, "profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}, repo, stg_sha, key_path=keys["rep"])
    rsi_rep = sign_report_payload("rsi", {"status": "CONVERGED_OPTIMAL", "certification_tier": "CERTIFIED_PASS", "passed": True, "g_hard": 1, "q_v2": 100.0}, repo, stg_sha, key_path=keys["rep"])
    latch_p = record_deferred_z2_latch(repo, str(tp_f), cid, "M-BRK", 2, str(handoff_stub), key_path=keys["grant"])

    dry = mcp_tb.TokenBroker.evaluate_and_promote(repo, cid, lane_id="lane_brk", dast_report=dast_rep, rsi_report=rsi_rep, dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
    res = mcp_tb.TokenBroker.evaluate_and_promote(repo, cid, lane_id="lane_brk", milestone="S-OMEGA-BRK", dast_report=dast_rep, rsi_report=rsi_rep, dry_run=False, grant_key_path=keys["grant"], gov_key_path=keys["gov"], report_key_path=keys["rep"])
    ok_sig, _ = verify_report_payload("mcp", res, repo, stg_sha, key_path=keys["rep"])
    led_v = verify_command_ledger(repo, key_path=keys["rep"])
    gr_after = verify_session_grant(repo, cid, key_path=keys["grant"])
    promo_out = (res.get("details") or {}).get("promote_result") or {}
    return (dry["status"], dry["reason"], res["status"], ok_sig, led_v["valid"], led_v["entries_count"] >= 1, gr_after["remaining_promotions"], latch_p.exists(), "oracle_lock.json" in promo_out.get("refrozen_locks", []))


def _run_tier_c_9proofs_and_cli_stdin(tmp_path: Path, keys: Dict[str, Path]) -> Tuple[Any, ...]:
    repo = _make_g1_repo(tmp_path, "tc9_repo")
    (repo / ".staging" / "lanes" / "l_tc9" / "tests").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_tc9" / "tests" / "test_demo.py").write_text("def test_demo():\n    assert True\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "l_tc9" / ".agents").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_tc9" / ".agents" / "AGENTS.md").write_text("# Tier C\n", encoding="utf-8")
    tpl_root, _ = _get_tier_c_scripts_template(include_hashes=False)
    shutil.copytree(tpl_root, repo / "scripts", copy_function=_fast_link_or_copy, dirs_exist_ok=True)
    register_lane(repo, "l_tc9", "cid_tc9", base_repo_seq=0)
    (Path(os.environ["NK_HOOKS_TEMP_DIR"]) / "l0_gate_cid_tc9.json").write_text(json.dumps(sign_l0_gate_payload({"brief_id": "IB-20261201-ABC001"}, repo_root=repo, conv_id="cid_tc9", key_path=keys["grant"])), encoding="utf-8")
    stg_sha = _mint_lane_slot(repo, "l_tc9", keys["ts"])
    slot_p = repo / "nk_tracking" / "tensor_sessions" / "lanes" / "l_tc9.json"
    slot_d = json.loads(slot_p.read_text(encoding="utf-8"))
    slot_d.pop("hmac_sha256", None)
    slot_d.update({"conv_id": "cid_tc9", "strict_verified": True})
    slot_d["hmac_sha256"] = hmac.new(keys["ts"].read_bytes().strip(), canonical_json_bytes(slot_d), hashlib.sha256).hexdigest()
    slot_p.write_text(json.dumps(slot_d), encoding="utf-8")
    issue_session_grant(repo, "cid_tc9", "a" * 64, "a" * 64, scope_prefixes=("tests/", ".agents/"), allowed_tier="TIER_ALL", max_promotions=5, key_path=keys["grant"], l0_brief_id="IB-20261201-ABC001")
    dast = sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": False, "f_holdout": 0, "profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}}, repo, stg_sha, key_path=keys["rep"])
    rsi = sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    tc_dry = mcp_tb.TokenBroker.evaluate_and_promote(repo, "cid_tc9", lane_id="l_tc9", dast_report=dast, rsi_report=rsi, dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])

    eph_tok = gov_auth.mint_bound_ephemeral_token("TierB CLI", "cid_tc9", stg_sha, key_path=keys["gov"])
    w2_cli = load_nk_script_module("win32_2pc_engine")
    with _temp_stdin_ctx(json.dumps({"token": eph_tok, "conv_id": "cid_tc9", "sandbox_report": dast})):
        cli_opts = w2_cli._resolve_promote_cli_auth_opts(SimpleNamespace(broker_promote_stdin=True, governance_token=None, allow_governance_override=True, override_reason="TierB CLI", sandbox_report=None))
    return (tc_dry["status"], tc_dry["tier"], tc_dry["reason"], cli_opts[0], cli_opts[4])


def _run_mcp_startup_and_git_push_setup(tmp_path: Path, keys: Dict[str, Path]) -> Tuple[Any, ...]:
    mcp_mod = load_nk_script_module("nk_sovereign_mcp")
    mcp_repo = _make_g1_repo(tmp_path, "mcp_startup_repo")
    tpl_root, base_hashes = _get_tier_c_scripts_template(include_hashes=True)
    shutil.copytree(tpl_root, mcp_repo / "scripts", copy_function=_fast_link_or_copy, dirs_exist_ok=True)
    gov_hashes = {**base_hashes, "pkg/__init__.py": compute_lf_sha256(mcp_repo / "scripts" / "pkg" / "__init__.py")}
    gov_p = mcp_repo / "nk_tracking" / "governance_lock.json"
    write_oracle_lock_manifest(gov_p, mcp_repo / "scripts", gov_hashes, sign_hmac=True, hmac_key_path=keys["gov"])
    proc_ok = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(mcp_repo / "scripts" / "nk_sovereign_mcp.py"), "--repo-root", str(mcp_repo)], input="", capture_output=True, text=True, encoding="utf-8", timeout=15)
    tamper_cp = mcp_repo / "scripts" / "_internal" / "win32_2pc_engine" / "canary_preswap.py"
    tamper_cp.unlink()
    tamper_cp.write_text("# tampered\n", encoding="utf-8")
    proc_tamp = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(mcp_repo / "scripts" / "nk_sovereign_mcp.py"), "--repo-root", str(mcp_repo)], input="", capture_output=True, text=True, encoding="utf-8", timeout=15)
    proc_diag = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(mcp_repo / "scripts" / "nk_sovereign_mcp.py"), "--repo-root", str(mcp_repo), "--diagnose-lock"], input="", capture_output=True, text=True, encoding="utf-8", timeout=15)

    with _temp_env_ctx({"GIT_SSH_COMMAND": "evil", "GIT_EXEC_PATH": "/evil", "NK_EXTRA_INJECT": "bad"}):
        clean_env = gpo._build_git_env()

    gp_repo = _make_g1_repo(tmp_path, "repo_gp")
    (gp_repo / "nk_tracking" / "oracle_holdout").mkdir(parents=True)
    (gp_repo / "scripts" / "s.py").write_text("A = 1\n", encoding="utf-8")
    (gp_repo / "tests" / "test_s.py").write_text("assert True\n", encoding="utf-8")
    (gp_repo / "nk_tracking" / "oracle_holdout" / "h.json").write_text("{}\n", encoding="utf-8")
    write_oracle_lock_manifest(gp_repo / "nk_tracking" / "governance_lock.json", gp_repo / "scripts", scan_directory_lf_hashes(gp_repo / "scripts"), sign_hmac=True, hmac_key_path=keys["gov"])
    write_oracle_lock_manifest(gp_repo / "nk_tracking" / "oracle_lock.json", gp_repo / "tests", scan_directory_lf_hashes(gp_repo / "tests"))
    write_oracle_lock_manifest(gp_repo / "nk_tracking" / "oracle_lock_holdout.json", gp_repo / "nk_tracking" / "oracle_holdout", scan_directory_lf_hashes(gp_repo / "nk_tracking" / "oracle_holdout"))
    issue_session_grant(gp_repo, "cid_gp_w0b", "a" * 64, "b" * 64, key_path=keys["grant"])
    return (hasattr(mcp_mod, "_resolve_full_tcb_targets"), proc_ok.returncode, proc_tamp.returncode, "canary_preswap.py" in proc_tamp.stderr, proc_diag.returncode, json.loads(proc_diag.stdout)["status"], any(k.startswith("GIT_") for k in clean_env), "NK_EXTRA_INJECT" in clean_env, gp_repo)


# --- 7 Consolidated Integration Tests ---

@pytest.mark.integration
def test_g1_int_promoter_journal_cli_and_recovery_e2e(tmp_path: Path, _g1_env: Dict[str, Path]) -> None:
    """[C-011][C-013][C-014][C-015][C-016] E2E promoter, JournalV3 roll-forward, seqlock, CLI, ext refreeze e J2 recovery."""
    rf_res = _run_promoter_rollforward_and_seqlock(tmp_path, _g1_env)
    repo2 = rf_res[-1]
    assert rf_res[:-1] == (True, "SUCCESS", ["scripts/pkg/old_del.py"], True, False, False, 2, True, False, "V = 2\n", False)
    with pytest.raises(TwoPhaseCommitError, match="BASELINE_CAS_CONFLICT"):
        w2_prom.promote_staging_to_production(repo_root=repo2, lane_id="l_err", milestone="ERR-1", use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=_g1_env["ct"], baseline_metrics_update=_valid_baseline_metrics(105), expected_baseline_sha256="0" * 64)
    head_err = read_commit_train_head(repo2, key_path=_g1_env["ct"])
    assert (head_err["seqlock_writing"], head_err["seqlock_seq"] % 2) == (False, 0)

    ext_cli = _run_ext_refreeze_and_cli_recovery(tmp_path, _g1_env)
    assert ext_cli == (True, True, [], [0, 0, 1, 1], 0, True, False, 2, "ORIG = 1\n")

    hub_repo = _make_g1_repo(tmp_path, "hub_preswap")
    (hub_repo / "tests" / "test_u.py").write_text("def test_u():\n    assert 1 == 1\n", encoding="utf-8")
    write_oracle_lock_manifest(hub_repo / "nk_tracking" / "oracle_lock.json", hub_repo / "tests", {"test_u.py": compute_lf_sha256(hub_repo / "tests" / "test_u.py")})
    with pytest.raises(TwoPhaseCommitError, match="GOVERNANCE_LOCK_REFREEZE_DENIED"):
        w2_lr.verify_impacted_locks_pre_swap(hub_repo, ["tests/test_u.py"], has_valid_gov_token=False)


@pytest.mark.integration
def test_g1_int_commit_train_occ_regate_and_seqlock_e2e(tmp_path: Path, _g1_env: Dict[str, Path]) -> None:
    """[C-014][C-016] E2E Commit Train OCC rebase, Delta Re-Gate mirror, priority barrier e seqlock exhaustion."""
    res = _run_occ_and_regate_setup(tmp_path, _g1_env)
    r_sl, stg_sl = res[-2], res[-1]
    assert res[:-2] == (0, 0, ("tests",), ["-m", "fast", "-q"], True, True, 1, True, 2, "OCC_WRITE_CONFLICT", "BLOCKED_BY_PRIORITY_BARRIER", False, 5, True)
    with pytest.raises(TwoPhaseCommitError, match="SEQLOCK_RETRIES_EXHAUSTED"):
        w2_dr.build_seqlock_consistent_mirror(r_sl, stg_sl, lane_id="l_sl", max_seqlock_retries=2, key_path=_g1_env["ct"])
    sl_idle = set_commit_train_seqlock(r_sl, writing=False, key_path=_g1_env["ct"])
    mir2, _, _ = w2_dr.build_seqlock_consistent_mirror(r_sl, stg_sl, lane_id="l_sl", max_seqlock_retries=2, key_path=_g1_env["ct"])
    assert (sl_idle["seqlock_writing"], (mir2 / "scripts" / "x.py").is_file()) == (False, True)


@pytest.mark.integration
def test_g1_int_sublane_consolidation_conflict_and_rollback_e2e(tmp_path: Path, _g1_env: Dict[str, Path]) -> None:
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
    sev_hard = predict_lane_conflicts(repo, ["scripts/pkg/sub1.py"]).severity
    sev_disj = predict_lane_conflicts(repo, ["scripts/pkg/other.py"]).severity
    res_conf = w2_sub.consolidate_sublanes_and_promote(repo, "par", sublane_ids=["par_sub_1", "par_sub_2"], key_path=_g1_env["ct"], queue_path=tmp_path / "q_c15.json")
    (s2 / "sub1.py").unlink()
    res_ok = w2_sub.consolidate_sublanes_and_promote(repo, "par", sublane_ids=["par_sub_1", "par_sub_2"], milestone="G1-C015", use_commit_train=True, run_combined_gate_fn=_sublane_gate_check, key_path=_g1_env["ct"], queue_path=tmp_path / "q_c15.json")

    rb_repo = _make_g1_repo(tmp_path, "sub_rb_repo")
    append_commit_train_entry(rb_repo, batch_id="b_prev", lane_id="other", milestone="M", committed_files=["scripts/pkg/sub_add.py"], deleted_files=[], staging_manifest_sha256="a" * 64, key_path=_g1_env["ct"])
    p_stg = rb_repo / ".staging" / "lanes" / "par_rb"
    (p_stg / "scripts" / "pkg").mkdir(parents=True)
    (p_stg / "scripts" / "pkg" / "parent_keep.py").write_text("P = 1\n", encoding="utf-8")
    sub_stg = rb_repo / ".staging" / "lanes" / "par_rb_s1" / "scripts" / "pkg"
    sub_stg.mkdir(parents=True)
    (sub_stg / "sub_add.py").write_text("S = 2\n", encoding="utf-8")
    res_fail = w2_sub.consolidate_sublanes_and_promote(rb_repo, "par_rb", sublane_ids=["par_rb_s1"], base_seq=0, milestone="RB-FAIL", use_commit_train=True, run_combined_gate_fn=_sublane_gate_check, key_path=_g1_env["ct"], queue_path=tmp_path / "q_rb.json")

    assert (sev_hard, sev_disj) == ("HARD_CONFLICT", "DISJOINT")
    assert (res_conf["status"], res_ok["status"], (repo / "scripts" / "pkg" / "sub1.py").is_file(), res_fail["status"], (p_stg / "scripts" / "pkg" / "parent_keep.py").is_file(), (p_stg / "scripts" / "pkg" / "sub_add.py").exists()) == ("SUBLANE_WRITE_CONFLICT", "CONSOLIDATED_PROMOTED", True, "OCC_WRITE_CONFLICT", True, False)
    assert _run_sublane_reparse_probe(tmp_path, _g1_env) == (True, True)
    with pytest.raises(TwoPhaseCommitError, match="TOCTOU_SHA256_MISMATCH"):
        w2_sub._materialize_parent_verified(rb_repo, p_stg, "par_rb", tmp_path, {"scripts/pkg/parent_keep.py": ("par_rb", p_stg / "scripts" / "pkg" / "parent_keep.py")}, [], {"scripts/pkg/parent_keep.py": "0" * 64})


@pytest.mark.integration
def test_g1_int_tensor_rsi_fsm_materializer_and_stdlib_e2e(
    tmp_path: Path, _g1_env: Dict[str, Path], capsys: pytest.CaptureFixture[str],
) -> None:
    """[C-017][C-018][C-019][C-077] E2E stdlib -S -B -u canary, CLI lane-*, TensorRSICoExecutor FSM, Z3 e materializer."""
    _ = _g1_env
    got = _run_tensor_fsm_and_cli(tmp_path, capsys)
    assert got == (0, 0, "la", 0, True, 2, 1, "PROPOSE", "CONVERGED_OPTIMAL", "RECORDED", "HALT", True, True, True, True, "VAL = 2\n")
    with pytest.raises(tr_auth.TicketAuthError, match="fuori confine"):
        tr_co._confine_target_files(tmp_path, [str((tmp_path / "a.py").resolve())])
    with pytest.raises(tr_auth.TicketAuthError, match="traversal"):
        tr_co._confine_target_files(tmp_path, ["../escape.py"])


@pytest.mark.integration
def test_g1_int_canary_preswap_slot_and_bandit_e2e(tmp_path: Path, _g1_env: Dict[str, Path]) -> None:
    """[C-012][C-016][C-018][C-081] E2E reale canary subprocess -I -S, _derive_repo_counts, active_slot_io e JUnit/Pareto."""
    got = _run_canary_slot_and_bandit_e2e(tmp_path, _g1_env)
    ws, bad_hook_tp = got[-2], got[-1]
    assert got[:-2] == ((1, 2, 2), (1, 0, 1), True, 2, None, ["tests/test_a.py::test_1", "tests/test_a.py::test_2"], ("tests/test_a.py::test_1",), ("tests/test_a.py::test_2",), 2)
    with pytest.raises(TwoPhaseCommitError, match="Canary Pre-Swap"):
        w2_sg.run_hook_preswap_canary(ws, bad_hook_tp)


def _run_tier_c_rollback_e2e(tmp_path: Path, mp: Any) -> Tuple[Any, ...]:
    rb_repo, rb_keys = _setup_tier_c_e2e_repo(tmp_path, mp, "tc_rb_e2e")
    ctx_rb = _stage_and_sign_tier_c_lane(rb_repo, "lane_tc_rb", "cid_tc_rb", rb_keys, tmp_path)
    eph_rb = gov_auth.mint_bound_ephemeral_token("TierC Canary Rollback", "cid_tc_rb", ctx_rb["stg_sha"], key_path=rb_keys["gov"], tier="TIER_C")
    mp.setattr(w2_prom, "run_golden_core_preswap_canary", lambda *_a, **_k: None)
    mp.setattr(w2_prom, "run_post_swap_live_canary", lambda *_a, **_k: (_ for _ in ()).throw(TwoPhaseCommitError("canary_fail")))
    err_msg = ""
    try:
        w2_prom.promote_staging_to_production(repo_root=rb_repo, lane_id="lane_tc_rb", milestone="TC-RB", post_commit_consolidate=True, attested_tier_c=True, broker_conv_id="cid_tc_rb", governance_override_reason="TierC Canary Rollback", governance_token=eph_rb, sandbox_report=ctx_rb["dast"], commit_train_key_path=rb_keys["ct"])
    except TwoPhaseCommitError as exc:
        err_msg = str(exc)
    return (
        "POST_SWAP_CANARY_AUTO_ROLLBACK" in err_msg,
        (rb_repo / "scripts" / "mod_a.py").read_text(encoding="utf-8"),
        (rb_repo / "tests" / "test_a.py").read_text(encoding="utf-8"),
        _read_locks_zero_drift(rb_repo, rb_keys["gov"]),
    )


@pytest.mark.integration
def test_g1_int_somega_broker_tier_b_c_and_rollback_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _g1_env: Dict[str, Path],
) -> None:
    """[C-073][C-074][C-080][C-081] E2E TokenBroker Tier-B + Z2 flush, Tier-C 9-proofs, CLI stdin e POST_SWAP_CANARY_AUTO_ROLLBACK."""
    assert _run_tier_b_broker_e2e(tmp_path, _g1_env) == ("OK", "dry_run_6_proofs_passed", "OK", True, True, True, 2, False, True)
    assert _run_tier_c_9proofs_and_cli_stdin(tmp_path, _g1_env) == ("OK", "TIER_C", "dry_run_9_proofs_passed", False, True)
    assert _run_tier_c_rollback_e2e(tmp_path, monkeypatch) == (True, "MOD_A = 1\n", "def test_a() -> None:\n    assert 1 == 1\n", ((True, "ok"), True, True))


@pytest.mark.integration
def test_g1_int_somega_mcp_startup_and_git_push_e2e(
    tmp_path: Path, _g1_env: Dict[str, Path],
) -> None:
    """[C-074][C-080] E2E MCP -I -S -B -u startup/tamper/--diagnose-lock, DAST claims e git push 3-lock + circuit breaker."""
    got = _run_mcp_startup_and_git_push_setup(tmp_path, _g1_env)
    gp_repo = got[-1]
    assert got[:-1] == (True, 0, 1, True, 1, "DEGRADED_RECOVERY_MODE", False, False)
    assert gpo.execute_nk_git_push({"branch": "feat/ok", "force": True, "push_tags": True}, gp_repo, "cid_gp_w0b")["reason"] == "GIT_PUSH_FORCE_WITH_TAGS_DENIED"
    (gp_repo / "tests" / "test_s.py").write_text("assert False\n", encoding="utf-8")
    assert gpo._verify_push_locks(gp_repo) == "GIT_PUSH_LOCK_DRIFT_DENIED"

    write_oracle_lock_manifest(gp_repo / "nk_tracking" / "oracle_lock.json", gp_repo / "tests", scan_directory_lf_hashes(gp_repo / "tests"))
    statuses = [gpo.execute_nk_git_push({"branch": "feat/ok"}, gp_repo, "cid_gp_w0b")["status"] for _ in range(3)]
    tripped = gpo.execute_nk_git_push({"branch": "feat/ok"}, gp_repo, "cid_gp_w0b")
    assert (statuses, tripped["status"], tripped["reason"]) == (["ERROR", "ERROR", "ERROR"], "DENIED", "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED")
    base_d = {"status": "PASS", "passed": True, "dry_run": False, "is_dry_run": False, "f_holdout": 0, "profile": "evaluator", "sandbox_cleaned": True, "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True, "violations": 0}, "pytest": {"executed": True, "passed": True}}
    assert (mcp_he._validate_dast_claims(base_d), mcp_he._validate_dast_claims({**base_d, "exit_code": 1}) is not None) == (None, True)
