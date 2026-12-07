# -*- coding: utf-8 -*-
"""
Suite integration Grid G1 Zero-Mock per Promoter/JournalV3, Commit Train OCC, Sublanes e Tensor-RSI FSM.
Modulo: tests/test_g1_integration.py (C-013, C-014, C-015, C-019, C-074, C-080, C-081).
"""

from __future__ import annotations

import ast
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from _internal.nk_common.lane_paths import resolve_staging_dir
from _internal.nk_common.lane_registry import register_lane
from _internal.nk_common.oracle_lock import compute_lf_sha256, scan_directory_lf_hashes, write_oracle_lock_manifest
from _internal.nk_common.preflight_conflict_predictor import predict_lane_conflicts
from _internal.nk_common.staging_manifest import canonical_json_bytes, compute_staging_manifest_sha256
from _internal.nk_common.win32_mutex import repo_path_hash12
from _internal.tensor_rsi import (
    co_executor as tr_co,
    cold_warm_bandit as tr_cwb,
    materializer as tr_mat,
    oracle_bridge as tr_ora,
    oracle_bridge as tr_ob,
    policy_tensor as tr_pol,
    schemas as tr_sch,
    step_handlers as tr_sh,
    ticket_auth as tr_auth,
)
from _internal.win32_2pc_engine import (
    commit_train_orchestrator as w2_cto,
    delta_regate as w2_dr,
    governance_auth as gov_auth,
    staging_guards as w2_sg,
    sublane_consolidator as w2_sub,
    tensor_session_guard as w2_tsg,
)
from _internal.win32_2pc_engine.commit_train_orchestrator import run_commit_train_promote
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
from _internal.win32_2pc_engine.delta_regate import _resolve_t2_regate_targets, build_seqlock_consistent_mirror, run_delta_regate
from _internal.win32_2pc_engine.journal_multi import MultiBatchJournalV3
from _internal.win32_2pc_engine.lock_refreeze import verify_impacted_locks_pre_swap
from _internal.win32_2pc_engine.occ_and_ast_gate import capture_public_signatures_snapshot
from _internal.win32_2pc_engine.promoter import promote_staging_to_production
from _internal.win32_2pc_engine.sublane_consolidator import consolidate_sublanes_and_promote
from tests.conftest import WORKSPACE_ROOT, load_nk_script_module

pytestmark = [pytest.mark.integration, pytest.mark.grid_g1]

_TIER_C_TEMPLATE_CACHE: Dict[str, Any] = {}


def _get_tier_c_scripts_template(include_hashes: bool = True) -> tuple[Path, Dict[str, str]]:
    """Pre-copia una sola volta la chiusura core dei verifier Tier-C su NVMe Temp."""
    tpl_root = _TIER_C_TEMPLATE_CACHE.get("dir")
    if tpl_root is None or not tpl_root.is_dir():
        src_sc = WORKSPACE_ROOT / "scripts"
        tpl_root = Path(tempfile.mkdtemp(prefix="nk_g1_tc_tpl_"))
        for rel in ("__init__.py", "nk_hook_gate.py", "nk_acs_fastguard.py", "nk_sovereign_mcp.py", "win32_2pc_engine.py", "_internal/__init__.py"):
            if (src_f := src_sc / rel).is_file():
                dst_f = tpl_root / rel
                dst_f.parent.mkdir(parents=True, exist_ok=True)
                _fast_link_or_copy(str(src_f), str(dst_f))
        for sub in ("_internal/nk_common", "_internal/nk_hook_gate", "_internal/nk_acs_fastguard", "_internal/nk_sovereign_mcp", "_internal/nk_transcript_tools", "_internal/win32_2pc_engine"):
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


def _fast_link_or_copy(src: str, dst: str) -> str:
    if os.path.exists(dst):
        os.unlink(dst)
    try:
        os.link(src, dst)
        return dst
    except OSError:
        return shutil.copy2(src, dst)


def _gate_audit_mirror(mirror_dir: Path, seq: int) -> Dict[str, Any]:
    """Esegue l'audit AST reale sul mirror di consolidamento Commit Train."""
    rep = w2_dr._audit_scripts_tree(mirror_dir)
    return {
        "passed": bool(rep.get("passed", False)),
        "validated_seq": seq,
        "violations": list(rep.get("violations", [])),
    }


def _sublane_gate_check(tmp_merge: Path, _parent: str) -> Dict[str, Any]:
    """Verifica sintassi AST Python e validita JSON sui file fusi in sublane."""
    ok_j, j_errs = w2_sg.validate_staging_json_files(tmp_merge)
    if not ok_j:
        return {"passed": False, "violations": j_errs}
    for py_f in tmp_merge.rglob("*.py"):
        try:
            ast.parse(py_f.read_text(encoding="utf-8"))
        except (OSError, SyntaxError) as exc:
            return {"passed": False, "violations": [f"{py_f.name}: {exc}"]}
    return {"passed": True}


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


def _setup_g1_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Path]:
    keys = {
        "ct": tmp_path / "keys" / "ct.key",
        "jv3": tmp_path / "keys" / "jv3.key",
        "ts": tmp_path / "keys" / "ts.key",
        "gov": tmp_path / "keys" / "gov.key",
    }
    keys["ts"].parent.mkdir(parents=True, exist_ok=True)
    keys["ts"].write_bytes(b"tensor_secret_key_for_g1_integration_0123456789")
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(keys["ct"]))
    monkeypatch.setenv("NK_JOURNAL_V3_HMAC_KEY_PATH", str(keys["jv3"]))
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(keys["ts"]))
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(keys["gov"]))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hooks_tmp"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "nk_parallel"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp"))
    (tmp_path / "sys_tmp").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TEMP", str(tmp_path / "sys_tmp"))
    monkeypatch.setenv("TMP", str(tmp_path / "sys_tmp"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "sys_tmp"))
    return keys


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
        "total_golden_tests": tests_count,
        "unit_tests_total": tests_count,
        "unit_tests_passed": tests_count,
        "unit_tests_pass_pct": 100.0,
        "pass_rate_pct": 100.0,
        "failed_tests": 0,
        "tests_skipped": 0,
        "pytest_duration_s": 2.0,
        "statement_coverage_pct": 92.0,
        "true_branch_coverage_pct": 85.0,
        "combined_coverage_pct": 90.0,
        "sast_critical_violations": 0,
    }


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


def _exercise_policy_tensor_branches(ws: Path, hooks_dir: Path) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    sat = ws / ".staging" / "nk_genome" / "configs" / "saturation_thresholds.json"
    sat.parent.mkdir(parents=True, exist_ok=True)
    sat.write_text('{"autonomous_context_shield": {"z1_tokens": 999}}', encoding="utf-8")
    ignored_sat = tr_pol._load_json_overlay(ws, "nk_genome/configs/saturation_thresholds.json")
    v3_stg = ws / ".staging" / "nk_genome" / "configs" / "tensor_rsi" / "tensor_rsi_v3.json"
    v3_stg.parent.mkdir(parents=True, exist_ok=True)
    v3_stg.write_text('{"bandit": {"cold_max_n": 99}}', encoding="utf-8")
    v3_def, v3_ov = tr_pol.load_tensor_v3_config(ws), tr_pol.load_tensor_v3_config(ws, allow_staging_overlay=True)
    v3_stg.unlink()
    sat.write_text("{bad", encoding="utf-8")
    empty_ov = tr_pol._load_json_overlay(ws, "nk_genome/configs/saturation_thresholds.json", allow_staging_overlay=True)
    sat.unlink()
    ov_got = (ignored_sat, v3_def["bandit"]["cold_max_n"] != 99, v3_ov["bandit"]["cold_max_n"])
    merged = tr_pol._merge_acs_profile({"autonomous_context_shield": {"z1_tokens": 100}, "profiles": {"generation": {"autonomous_context_shield": {"z2_tokens": 200}}}}, "generation")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_CONVERSATION_ID", "cid_env_1")
        cid_env = tr_pol.resolve_conversation_id(None, ws)
        fg_p = hooks_dir / "nk_hooks" / f"fastguard_{cid_env}.json"
        fg_p.parent.mkdir(parents=True, exist_ok=True)
        fg_p.write_text("[]", encoding="utf-8")
        fg_bad = tr_pol._read_fastguard_dict(cid_env, ws)
        fg_p.write_text(json.dumps({"last_actual_tokens": 230_000, "last_velocity_delta": 50_000}), encoding="utf-8")
        z_spike = tr_pol.read_acs_state(ws, conversation_id=cid_env)
        mp.delenv("NK_CONVERSATION_ID", raising=False)
        mp.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
        cid_def = tr_pol.resolve_conversation_id(None, None)
        mp.setattr(tr_pol, "load_tensor_v3_config", lambda *_a, **_k: {})
        row_fb = tr_pol._lookup_matrix_row({}, "Z0", "PRO", 512)
        c_doc, c_z3 = tr_pol.build_policy_cell(ws, "CONTROL", acs_zone="Z1"), tr_pol.build_policy_cell(ws, "IMPROVEMENT", acs_zone="Z3")
    got = (empty_ov, merged["z2_tokens"], cid_def.startswith("default_"), fg_bad, z_spike[0], tr_pol.read_acs_state(ws, zone_override="Z2")[0], row_fb["cap"], (c_doc.max_rsi_iterations, c_doc.delegate_subagent_slices, c_z3.pytest_mode, c_z3.halt_for_handoff), (tr_pol._is_bandit_eligible_track_op("x", "CODE_TRACK"), tr_pol._is_bandit_eligible_track_op({"tracks": ["CODE_TRACK"], "bandit_eligible": False}, "CODE_TRACK")))
    return ov_got, got


def _exercise_journal_v2_edge_branches(tmp_path: Path) -> None:
    from _internal.win32_2pc_engine.journal import BatchJournalV2

    jr = tmp_path / "j2_edge_ws"
    jr.mkdir()
    ex_f, new_f = jr / "ex.txt", jr / "new.txt"
    ex_f.write_text("SAME", encoding="utf-8")
    _bid, j_root, b_dir = BatchJournalV2.begin_batch(jr, [("ex.txt", ex_f), ("ex.txt", ex_f), ("new.txt", new_f)])
    new_f.write_text("CREATED", encoding="utf-8")
    man = json.loads((j_root / "active_batch.json").read_text(encoding="utf-8"))
    man["entries"].append("not_a_dict")
    got_pre = (
        len(man["entries"]),
        BatchJournalV2._target_matches_preimage(ex_f, man["entries"][0]["preimage_sha256"]),
        BatchJournalV2._target_matches_preimage(jr, "0" * 64),
    )
    restored = BatchJournalV2.rollback_from_manifest(man, b_dir)
    assert (got_pre, len(restored), new_f.exists()) == ((3, True, False), 2, False)
    with pytest.raises(TwoPhaseCommitError, match="mancante"):
        BatchJournalV2._resolve_verified_preimage({"target_path": str(ex_f)}, None, ex_f)
    with pytest.raises(TwoPhaseCommitError, match="incompleto"):
        BatchJournalV2.rollback_from_manifest({"entries": [{"target_path": str(ex_f), "existed_before": True}]})
    BatchJournalV2.cleanup_journal(j_root, b_dir)


def _exercise_step_handlers_branches(ws: Path, t_dec: Any, st_dec: Dict[str, Any], cell: Any) -> None:
    from _internal.tensor_rsi import gate_mapper as gm

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tr_sh, "_resolve_intake_baseline", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")))
        with pytest.raises(RuntimeError, match="boom"):
            tr_sh.handle_intake(ws, None, {"classified_track": "IMPROVEMENT", "lane_id": "l_sh_fail", "tokens": 1000})
    for fn, pat in (
        (lambda: tr_sh._confine_target_files(ws, [str((ws / "a.py").resolve())]), "fuori confine"),
        (lambda: tr_sh._confine_target_files(ws, ["../esc.py"]), "traversal"),
        (lambda: tr_sh._resolve_intake_track({"classified_track": "BOGUS"}), "classified_track"),
        (lambda: tr_sh.handle_diagnose(ws, None, t_dec.model_copy(update={"last_verdict": "ACCEPT"}), st_dec, cell, {}), "DECIDE->DIAGNOSE"),
        (lambda: tr_sh.handle_decide(ws, None, t_dec, {**st_dec, "baseline_snapshot": None}, cell, {}, lambda *_a: "0" * 64, lambda *_a: "0" * 64), "MISSING_BASELINE_SNAPSHOT"),
        (lambda: tr_sh.handle_record(ws, None, t_dec, {**st_dec, "baseline_snapshot": None}, cell), "MISSING_BASELINE_SNAPSHOT"),
    ):
        with pytest.raises(tr_auth.TicketAuthError, match=pat):
            fn()
    r_rec_in = tr_sh.handle_intake(ws, None, {"classified_track": "IMPROVEMENT", "session_id": "S_REC_OK", "tokens": 10_000}, baseline_snapshot=tr_sch.MetricSnapshot.model_validate(st_dec["baseline_snapshot"]))
    t_rec, st_rec = tr_auth.load_verified_session_state(r_rec_in.ticket, ws)
    rec_out = tr_sh.handle_record(ws, None, t_rec, {**st_rec, "candidate_snapshot": st_dec["candidate_snapshot"], "pareto_decision": st_dec["pareto_decision"]}, cell)
    got = (tr_sh._resolve_lane_id(None), tr_sh._resolve_lane_id("  "), tr_sh._resolve_intake_track({"prompt": "ottimizza test"}), rec_out.phase, len(gm.read_tensor_ledger_entries(ws, "CODE_TRACK", "default")[0]) >= 1)
    assert got == (None, None, "OPTIMIZATION", "RECORDED", True)


def _exercise_engine_commit_and_shadow_branches(tmp_path: Path, eng: Any) -> None:
    from _internal.win32_2pc_engine import engine as w2_eng

    eng._cleanup_abandoned_temp_files(tmp_path / "no_such_dir")
    tgt = tmp_path / "eng_extra.txt"
    v_str = eng.atomic_write(tgt, "S1")
    ipc = eng.create_ipc_pointer(tgt, b"B1")
    p_miss = eng.prepare(tgt, "X")
    Path(p_miss.staging_path).unlink()
    v_miss = eng.commit(p_miss)
    p_sha = eng.prepare(tgt, "Y")
    v_sha = eng.commit(p_sha.model_copy(update={"expected_sha256": "0" * 64}))
    p_crc = eng.prepare(tgt, "Z")
    v_crc = eng.commit(p_crc.model_copy(update={"crc32": 123456}))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(eng, "_execute_atomic_commit", lambda *_a: False)
        p_fail = eng.prepare(tgt, "W")
        v_fail = eng.commit(p_fail)
        tgt_new = tmp_path / "eng_new.txt"
        mp.setattr(eng, "_execute_atomic_commit", lambda s, d: (Path(d).write_bytes(b"TAMPER"), os.unlink(s), True)[2])
        v_tamp_old = eng.commit(eng.prepare(tgt, "GOOD"))
        v_tamp_new = eng.commit(eng.prepare(tgt_new, "GOOD"))
        orig_rep = os.replace
        def _rep_2nd(a: Any, b: Any) -> None:
            if Path(a).name.startswith(".shadow_"):
                raise OSError("fail_2nd")
            orig_rep(a, b)
        mp.setattr(w2_eng.os, "replace", _rep_2nd)
        s_sh = tmp_path / "s_sh2.tmp"
        s_sh.write_text("S", encoding="utf-8")
        sh_fail = eng._shadow_swap_fallback(s_sh, tgt)
    got = (v_str.verdict, ipc.byte_size, v_miss.verdict, v_sha.verdict, v_crc.verdict, v_fail.verdict, v_tamp_old.verdict, v_tamp_new.verdict, tgt_new.exists(), tgt.read_text(encoding="utf-8"), sh_fail)
    assert got == ("COMMIT", 2, "ABORT", "ABORT", "ABORT", "ABORT", "ABORT", "ABORT", False, "B1", False)


@pytest.mark.integration
def test_g1_c013_promoter_journal_v3_rollforward_and_seqlock_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-013] Verifica promote_staging_to_production, MultiBatchJournalV3 roll-forward, tombstones e seqlock recovery."""
    from _internal.nk_common.commit_train_store import read_commit_train_head, set_commit_train_seqlock
    from _internal.quality_baseline_manager.ratchet_core import update_baseline_metrics

    keys = _setup_g1_env(tmp_path, monkeypatch)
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
    res = promote_staging_to_production(repo_root=repo, lane_id="lane_c13", milestone="G1-C013", use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=keys["ct"])
    c13_got = (res["passed"], res["status"], res["deleted_files"], (repo / "scripts" / "pkg" / "added.py").is_file(), (repo / "scripts" / "pkg" / "old_del.py").exists(), jf_rf.exists(), res["committed_seq"])
    assert c13_got == (True, "SUCCESS", ["scripts/pkg/old_del.py"], True, False, False, 2)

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
    res_ok = promote_staging_to_production(repo_root=repo2, lane_id="l_rec", milestone="REC-1", use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=keys["ct"])
    head_ok = read_commit_train_head(repo2, key_path=keys["ct"])
    assert (res_ok["passed"], jf_prep.exists(), app_p.read_text(encoding="utf-8"), head_ok["seqlock_writing"]) == (True, False, "V = 2\n", False)
    (repo2 / ".staging" / "lanes" / "l_err" / "scripts" / "pkg").mkdir(parents=True)
    (repo2 / ".staging" / "lanes" / "l_err" / "scripts" / "pkg" / "app.py").write_text("V = 3\n", encoding="utf-8")
    _mint_lane_slot(repo2, "l_err", keys["ts"])
    with pytest.raises(TwoPhaseCommitError, match="BASELINE_CAS_CONFLICT"):
        promote_staging_to_production(repo_root=repo2, lane_id="l_err", milestone="ERR-1", use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=keys["ct"], baseline_metrics_update=_valid_baseline_metrics(105), expected_baseline_sha256="0" * 64)
    head_err = read_commit_train_head(repo2, key_path=keys["ct"])
    assert head_err["seqlock_writing"] is False and head_err["seqlock_seq"] % 2 == 0


@pytest.mark.integration
def test_g1_c014_commit_train_occ_rebase_and_seqlock_mirror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-014] Verifica Commit Train OCC rebase, Delta Re-Gate Seqlock anti-torn mirror, T2 e .deleted_files.json."""
    from _internal.nk_common.commit_train_store import set_commit_train_seqlock

    keys = _setup_g1_env(tmp_path, monkeypatch)
    repo = _make_g1_repo(tmp_path, "c014_repo")
    (repo / "scripts" / "pkg" / "a.py").write_text("def fa(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (repo / "scripts" / "pkg" / "b.py").write_text("def fb(x: int) -> int:\n    return x + 2\n", encoding="utf-8")
    (repo / "tests" / "test_g0_p0_fast.py").write_text("def test_p0():\n    assert 1 == 1\n", encoding="utf-8")
    for lid, rel, src in (("lane_a", "scripts/pkg/a.py", "def fa(x: int) -> int:\n    return x + 10\n"), ("lane_b", "scripts/pkg/b.py", "def fb(x: int) -> int:\n    return x + 20\n"), ("lane_c", "scripts/pkg/a.py", "def fa(x: int) -> int:\n    return x + 99\n")):
        (repo / ".staging" / "lanes" / lid / "scripts" / "pkg").mkdir(parents=True)
        (repo / ".staging" / "lanes" / lid / rel).write_text(src, encoding="utf-8")
        _mint_lane_slot(repo, lid, keys["ts"])
        register_lane(repo, lid, f"cid_{lid}", base_repo_seq=0)

    mir, seq_m, retries_m = build_seqlock_consistent_mirror(repo, repo / ".staging" / "lanes" / "lane_a", lane_id="lane_a", key_path=keys["ct"])
    t2_tgts, t2_args = _resolve_t2_regate_targets(mir, repo / ".staging" / "lanes" / "lane_a")
    reg_res = run_delta_regate(repo, repo / ".staging" / "lanes" / "lane_a", lane_id="lane_a", key_path=keys["ct"], run_gates_fn=_gate_audit_mirror)
    assert (seq_m, retries_m, t2_tgts, t2_args, reg_res["passed"]) == (0, 0, ("tests",), ["-m", "fast", "-q"], True)

    sigs = capture_public_signatures_snapshot(repo, ["scripts/pkg/a.py", "scripts/pkg/b.py"])
    qp = tmp_path / "q_c014.json"
    r_a = run_commit_train_promote(repo, lane_id="lane_a", base_seq=0, base_signatures=sigs, key_path=keys["ct"], queue_path=qp, run_gates_fn=_gate_audit_mirror)
    r_b = run_commit_train_promote(repo, lane_id="lane_b", base_seq=0, base_signatures=sigs, key_path=keys["ct"], queue_path=qp, run_gates_fn=_gate_audit_mirror)
    r_c = run_commit_train_promote(repo, lane_id="lane_c", base_seq=0, base_signatures=sigs, key_path=keys["ct"], queue_path=qp, run_gates_fn=_gate_audit_mirror)
    occ_got = (r_a.passed, r_a.committed_seq, r_b.passed, r_b.committed_seq, r_c.status)
    assert occ_got == (True, 1, True, 2, "OCC_WRITE_CONFLICT")

    r_sl = _make_g1_repo(tmp_path, "seqlock_repo")
    stg = r_sl / ".staging" / "lanes" / "l_sl"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    sl_head = set_commit_train_seqlock(r_sl, writing=True, key_path=keys["ct"])
    with pytest.raises(TwoPhaseCommitError, match="SEQLOCK_RETRIES_EXHAUSTED"):
        build_seqlock_consistent_mirror(r_sl, stg, lane_id="l_sl", max_seqlock_retries=2, key_path=keys["ct"])
    sl_idle = set_commit_train_seqlock(r_sl, writing=False, key_path=keys["ct"])
    mir2, _, _ = build_seqlock_consistent_mirror(r_sl, stg, lane_id="l_sl", max_seqlock_retries=2, key_path=keys["ct"])
    (mir2 / "tests").mkdir(parents=True, exist_ok=True)
    (mir2 / "tests" / "test_g0_p0_fast.py").write_text("def test_p0():\n    assert 1 == 1\n", encoding="utf-8")
    mf_src = Path(__file__).resolve().parent.parent / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json"
    (mir2 / "nk_genome" / "configs" / "tensor_rsi").mkdir(parents=True, exist_ok=True)
    (mir2 / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json").write_text(mf_src.read_text(encoding="utf-8"), encoding="utf-8")
    stg_del = tmp_path / "stg_del_only"
    stg_del.mkdir(parents=True)
    (stg_del / ".deleted_files.json").write_text('["scripts/win32_2pc_engine.py"]', encoding="utf-8")
    tgts, extra = _resolve_t2_regate_targets(mir2, stg_del)
    sl_got = (sl_head["seqlock_writing"], sl_head["seqlock_seq"] % 2, sl_idle["seqlock_writing"], (mir2 / "scripts" / "x.py").is_file(), "tests/test_g1_integration.py" in tgts, extra)
    assert sl_got == (True, 1, False, True, True, ["-q"])


@pytest.mark.integration
def test_g1_c015_sublane_consolidation_and_preflight_predictor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-015] Verifica consolidamento sub-lane, write-set conflict, preflight, parent rollback e reparse."""
    from _internal.nk_common.commit_train_store import append_commit_train_entry

    keys = _setup_g1_env(tmp_path, monkeypatch)
    repo = _make_g1_repo(tmp_path, "c015_repo")
    s1_dir = repo / ".staging" / "lanes" / "par_sub_1" / "scripts" / "pkg"
    s2_dir = repo / ".staging" / "lanes" / "par_sub_2" / "scripts" / "pkg"
    s1_dir.mkdir(parents=True)
    s2_dir.mkdir(parents=True)
    (s1_dir / "sub1.py").write_text("def make_v():\n    return 1\n", encoding="utf-8")
    (s2_dir / "sub2.py").write_text("VAL = 2\n", encoding="utf-8")
    (s2_dir / "sub1.py").write_text("DUP = 1\n", encoding="utf-8")
    register_lane(repo, "par_sub_1", "cid_s1", base_repo_seq=0)

    rep_hard, rep_disj = predict_lane_conflicts(repo, ["scripts/pkg/sub1.py"]), predict_lane_conflicts(repo, ["scripts/pkg/other.py"])
    res_conf = consolidate_sublanes_and_promote(repo, "par", sublane_ids=["par_sub_1", "par_sub_2"], key_path=keys["ct"], queue_path=tmp_path / "q_c15.json")
    (s2_dir / "sub1.py").unlink()
    res_ok = consolidate_sublanes_and_promote(repo, "par", sublane_ids=["par_sub_1", "par_sub_2"], milestone="G1-C015", use_commit_train=True, run_combined_gate_fn=_sublane_gate_check, key_path=keys["ct"], queue_path=tmp_path / "q_c15.json")
    got_c15 = (rep_hard.severity, rep_disj.severity, res_conf["passed"], res_conf["status"], res_ok["passed"], res_ok["status"], (repo / "scripts" / "pkg" / "sub1.py").is_file(), (repo / "scripts" / "pkg" / "sub2.py").is_file())
    assert got_c15 == ("HARD_CONFLICT", "DISJOINT", False, "SUBLANE_WRITE_CONFLICT", True, "CONSOLIDATED_PROMOTED", True, True)

    rb_repo = _make_g1_repo(tmp_path, "sub_rb_repo")
    append_commit_train_entry(rb_repo, batch_id="b_prev", lane_id="other", milestone="M", committed_files=["scripts/pkg/sub_add.py"], deleted_files=[], staging_manifest_sha256="a" * 64, key_path=keys["ct"])
    parent_stg = rb_repo / ".staging" / "lanes" / "par_rb"
    (parent_stg / "scripts" / "pkg").mkdir(parents=True)
    (parent_stg / "scripts" / "pkg" / "parent_keep.py").write_text("P = 1\n", encoding="utf-8")
    sub_stg = rb_repo / ".staging" / "lanes" / "par_rb_s1" / "scripts" / "pkg"
    sub_stg.mkdir(parents=True)
    (sub_stg / "sub_add.py").write_text("S = 2\n", encoding="utf-8")
    res_fail = consolidate_sublanes_and_promote(rb_repo, "par_rb", sublane_ids=["par_rb_s1"], base_seq=0, milestone="RB-FAIL", use_commit_train=True, run_combined_gate_fn=_sublane_gate_check, key_path=keys["ct"], queue_path=tmp_path / "q_rb.json")
    assert (res_fail["passed"], res_fail["status"], (parent_stg / "scripts" / "pkg" / "parent_keep.py").is_file(), (parent_stg / "scripts" / "pkg" / "sub_add.py").exists()) == (False, "OCC_WRITE_CONFLICT", True, False)

    outside = tmp_path / "outside_sub"
    outside.mkdir(parents=True)
    (outside / "evil.py").write_text("EVIL = 1\n", encoding="utf-8")
    rep_repo = _make_g1_repo(tmp_path, "sub_rep_repo")
    (rep_repo / ".staging" / "lanes" / "rp_s1" / "scripts").mkdir(parents=True)
    (rep_repo / ".staging" / "lanes" / "rp_s1" / "scripts" / "good.py").write_text("G = 1\n", encoding="utf-8")
    par_rp = rep_repo / ".staging" / "lanes" / "rp"
    par_rp.mkdir(parents=True)
    junc_scripts = par_rp / "scripts"
    _create_junction(junc_scripts, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            consolidate_sublanes_and_promote(rep_repo, "rp", sublane_ids=["rp_s1"], use_commit_train=True, run_combined_gate_fn=_sublane_gate_check, key_path=keys["ct"], queue_path=tmp_path / "q_rp.json")
        assert not (outside / "good.py").exists()
    finally:
        _remove_junction(junc_scripts)


@pytest.mark.integration
def test_g1_c019_tensor_fsm_step_handlers_confine_and_z3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-017][C-019] Verifica flusso FSM T0..T7 step_handlers, oracle_bridge, O3, confine, Z3 e missing baseline."""
    _setup_g1_env(tmp_path, monkeypatch)
    ws = _make_g1_repo(tmp_path, "c019_ws")
    (ws / ".staging" / "scripts").mkdir(parents=True, exist_ok=True)
    (ws / ".staging" / "scripts" / "svc.py").write_text("VAL = 1\n", encoding="utf-8")
    (ws / ".agents" / "guide.md").write_text("# Guida\nFrase breve attiva.\n", encoding="utf-8")

    snap_ora = tr_ora.snapshot_from_oracle_result(
        {
            "g_hard": 1, "q_v2": 92.0, "certification_tier": "CERTIFIED_PASS",
            "checks": {
                "benchmark_suite": {"tests_total": 10, "tests_passed": 10, "tests_failed": 0, "true_branch_coverage_pct": 90.0},
                "mutation_gate": {"kill_rate": 0.92},
                "skills_and_markdown": {"skills_verified": 11, "broken_links": [], "phantom_scripts": []},
            },
        },
        "CODE_TRACK", loc_delta=10, assert_count=20, doc_link_count=4,
    )
    base_s = snap_ora.model_copy(update={"q_v2": 88.0, "secondary": tr_sch.SecondaryQualityVector(v_sec_hyg=0.80, v_qual=0.80, v_eff=0.80, v_ste100=0.80)})
    cand_s = snap_ora.model_copy(update={"q_v2": 100.0, "secondary": tr_sch.SecondaryQualityVector(v_sec_hyg=0.90, v_qual=0.90, v_eff=0.90, v_ste100=0.90)})
    hyp = {"hypotheses": [{"hypothesis_id": "H1", "statement": "S1", "target_ref": "a.py:1", "falsification_test": "t1"}, {"hypothesis_id": "H2", "statement": "S2", "target_ref": "a.py:2", "falsification_test": "t2"}], "scope_files": ["scripts/svc.py"]}

    r_in = tr_sh.handle_intake(ws, None, {"prompt": "Migliora scripts/svc.py", "model_tier": "neon", "acs_zone": "Z0"}, baseline_snapshot=base_s)
    t1, st1 = tr_auth.load_verified_session_state(r_in.ticket, ws)
    r_d = tr_sh.handle_diagnose(ws, None, t1, st1, r_in.policy_cell, {"reasoning_frame": hyp})
    t2, st2 = tr_auth.load_verified_session_state(r_d.ticket, ws)
    r_p = tr_sh.handle_propose(ws, None, t2, st2, r_d.policy_cell, {})
    t3, st3 = tr_auth.load_verified_session_state(r_p.ticket, ws)
    r_e = tr_sh.handle_evaluate(ws, None, t3, st3, r_p.policy_cell, {"files_map": {"a.py": "X = 1\n"}}, candidate_snapshot=cand_s)
    t4, st4 = tr_auth.load_verified_session_state(r_e.ticket, ws)
    r_c = tr_sh.handle_decide(ws, None, t4, st4, r_e.policy_cell, {}, tr_co._verify_decide_staging_toctou, tr_co._commit_candidate_fail_closed)
    t5, st5 = tr_auth.load_verified_session_state(r_c.ticket, ws)
    r_r = tr_sh.handle_record(ws, None, t5, st5, r_c.policy_cell)
    fsm_got = (snap_ora.g_hard, snap_ora.primary.k_mut, snap_ora.primary.c_branch, r_p.phase, r_c.status, r_r.phase, tr_cwb.select_test_portfolio_action("G1", 125, 20)["t4_set_cover_recommended"])
    assert fsm_got == (1, 0.92, 0.9, "PROPOSE", "CONVERGED_OPTIMAL", "RECORDED", True)

    c17_d = tmp_path / "ws_c17"
    (c17_d / "scripts").mkdir(parents=True)
    (c17_d / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    assert len(tr_sh._confine_target_files(c17_d, ["scripts/ok.py"])) == 1 and tr_sh._resolve_intake_track({"classified_track": "OPTIMIZATION"}) == "OPTIMIZATION"
    with pytest.raises(tr_sh.TicketAuthError, match="fuori confine"):
        tr_sh._confine_target_files(c17_d, [str(c17_d / "scripts" / "ok.py")])
    with pytest.raises(tr_sh.TicketAuthError, match="traversal"):
        tr_sh._confine_target_files(c17_d, ["../escape.py"])
    with pytest.raises(tr_sh.TicketAuthError, match="non valido"):
        tr_sh._resolve_intake_track({"classified_track": "BOGUS"})
    out_in = tr_sh.handle_intake(c17_d, None, {"classified_track": "IMPROVEMENT", "tokens": 495_000, "target_files": ["scripts/ok.py"]})
    s1 = tr_sh.handle_intake(c17_d, None, {"classified_track": "IMPROVEMENT", "tokens": 10_000}, baseline_snapshot=_mk_snap())
    tkt_obj, st = tr_auth.load_verified_session_state(s1.ticket, c17_d)
    res_p = tr_sh.handle_propose(c17_d, None, tkt_obj, st, tr_sh.build_policy_cell(c17_d, "IMPROVEMENT", tokens_override=495_000), {})
    z3_got = (out_in.status, "HALT_CONTEXT_BUDGET" in out_in.summary, res_p.status, "HALT_CONTEXT_BUDGET" in res_p.summary)
    assert z3_got == ("HALT", True, "HALT", True)
    with pytest.raises(tr_sh.TicketAuthError, match="MISSING_BASELINE_SNAPSHOT"):
        tr_sh.handle_decide(c17_d, None, tkt_obj, {**st, "baseline_snapshot": None}, s1.policy_cell, {}, lambda *_a: "", lambda *_a: "")
    with pytest.raises(tr_sh.TicketAuthError, match="MISSING_BASELINE_SNAPSHOT"):
        tr_sh.handle_record(c17_d, None, tkt_obj, {**st, "baseline_snapshot": None}, s1.policy_cell)


@pytest.mark.integration
def test_d2_record_baseline_and_train_idempotent_replay_vs_cas_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013] Verifica replay idempotente post-crash baseline vs BASELINE_CAS_CONFLICT."""
    from _internal.nk_common.commit_train_store import ensure_commit_train_hmac_key, verify_commit_train_chain
    from _internal.quality_baseline_manager.cas_guard import compute_baseline_file_sha256
    from _internal.quality_baseline_manager.ratchet_core import update_baseline_metrics
    from _internal.win32_2pc_engine.post_commit_consolidator import _record_baseline_and_train

    repo = tmp_path / "repo_d2"
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    ct_key = tmp_path / "keys" / "ct_hmac.key"
    ensure_commit_train_hmac_key(ct_key)
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(ct_key))

    bl_p = repo / "nk_tracking" / "quality_baseline.json"
    assert update_baseline_metrics(str(bl_p), _valid_baseline_metrics(100), reason="INIT")["verdict"] == "PASS"
    sha_t0 = compute_baseline_file_sha256(bl_p)

    m1 = _valid_baseline_metrics(105)
    assert update_baseline_metrics(
        str(bl_p), m1, reason="M4 [batch:b_replay_1]", expected_baseline_sha256=sha_t0,
    )["verdict"] == "PASS"

    seq, rec_hash, _anchor = _record_baseline_and_train(
        repo, batch_id="b_replay_1", lane_id=None, milestone="M4",
        committed_files=["scripts/a.py"], deleted_files=[], staging_manifest_sha256="a" * 64,
        baseline_metrics_update=m1, expected_baseline_sha256=sha_t0, key_path=ct_key,
    )
    assert (seq, len(rec_hash)) == (1, 64)
    ok_chain, entries, _ = verify_commit_train_chain(repo, key_path=ct_key)
    assert (ok_chain, len(entries), entries[0]["batch_id"]) == (True, 1, "b_replay_1")

    with pytest.raises(TwoPhaseCommitError, match="BASELINE_CAS_CONFLICT"):
        _record_baseline_and_train(
            repo, batch_id="b_other_conflict", lane_id=None, milestone="M4",
            committed_files=["scripts/b.py"], deleted_files=[], staging_manifest_sha256="b" * 64,
            baseline_metrics_update=_valid_baseline_metrics(108), expected_baseline_sha256=sha_t0, key_path=ct_key,
        )


@pytest.mark.integration
def test_w0_preswap_refreeze_external_tests_and_atomic_changelog_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013] [C-016] Verifica assenza deadlock COMMITTED_FS su tests/ esterni, pre-swap check e ordine CAS->changelog."""
    keys = _setup_g1_env(tmp_path, monkeypatch)

    ext_repo = tmp_path / "ext_app_repo"
    for rel in ("src_app", "tests", "scripts", "nk_tracking", ".staging/lanes/la/tests", ".staging/lanes/la/scripts"):
        (ext_repo / rel).mkdir(parents=True, exist_ok=True)
    (ext_repo / "scripts" / "app_mod.py").write_text("V = 1\n", encoding="utf-8")
    (ext_repo / "tests" / "test_app.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
    write_oracle_lock_manifest(
        ext_repo / "nk_tracking" / "governance_lock.json",
        ext_repo / "scripts",
        {"app_mod.py": compute_lf_sha256(ext_repo / "scripts" / "app_mod.py")},
    )
    (ext_repo / ".staging" / "lanes" / "la" / "scripts" / "app_mod.py").write_text("V = 2\n", encoding="utf-8")
    (ext_repo / ".staging" / "lanes" / "la" / "tests" / "test_app.py").write_text("def test_a():\n    assert 2 == 2\n", encoding="utf-8")
    _mint_lane_slot(ext_repo, "la", keys["ts"])

    res_ext = promote_staging_to_production(
        repo_root=ext_repo, lane_id="la", milestone="EXT-OK",
        use_multi_journal=True, post_commit_consolidate=True, commit_train_key_path=keys["ct"],
    )
    assert (res_ext["passed"], "governance_lock.json" in res_ext["refrozen_locks"]) == (True, True)
    assert (list(MultiBatchJournalV3.get_active_batches_dir(ext_repo).glob("*.json")) if MultiBatchJournalV3.get_active_batches_dir(ext_repo).exists() else []) == []

    hub_repo = _make_g1_repo(tmp_path, "hub_preswap")
    (hub_repo / "tests" / "test_u.py").write_text("def test_u():\n    assert 1 == 1\n", encoding="utf-8")
    write_oracle_lock_manifest(
        hub_repo / "nk_tracking" / "oracle_lock.json",
        hub_repo / "tests",
        {"test_u.py": compute_lf_sha256(hub_repo / "tests" / "test_u.py")},
    )
    with pytest.raises(TwoPhaseCommitError, match="GOVERNANCE_LOCK_REFREEZE_DENIED"):
        verify_impacted_locks_pre_swap(hub_repo, ["tests/test_u.py"], has_valid_gov_token=False)

    from _internal.quality_baseline_manager.ratchet_core import update_baseline_metrics
    from _internal.win32_2pc_engine.post_commit_consolidator import consolidate_post_commit

    ord_repo = _make_g1_repo(tmp_path, "ord_repo")
    bl_p = ord_repo / "nk_tracking" / "quality_baseline.json"
    update_baseline_metrics(str(bl_p), _valid_baseline_metrics(100), reason="INIT")
    frag = ord_repo / "nk_genome" / "changelog.d" / "frag1.md"
    frag.write_text("## `[9.9.9]` Ord\n- item\n", encoding="utf-8")
    pn_before = (ord_repo / "nk_genome" / "PATCH_NOTES.md").read_text(encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="BASELINE_CAS_CONFLICT"):
        consolidate_post_commit(
            ord_repo, batch_id="b_fail", lane_id=None, milestone="ORD",
            committed_files=["scripts/pkg/x.py"], deleted_files=[], staging_manifest_sha256="a" * 64,
            baseline_metrics_update=_valid_baseline_metrics(105), expected_baseline_sha256="0" * 64, key_path=keys["ct"],
        )
    assert (frag.is_file(), (ord_repo / "nk_genome" / "PATCH_NOTES.md").read_text(encoding="utf-8") == pn_before) == (True, True)



def _setup_dr_scripts_and_mirror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Dict[str, Path], Path, Path, Path]:
    keys = _setup_g1_env(tmp_path, monkeypatch)
    repo = _make_g1_repo(tmp_path, "dr_def_repo")
    stg = repo / ".staging" / "lanes" / "l_dr"
    (stg / "scripts").mkdir(parents=True)
    for idx in range(6):
        (stg / "scripts" / f"bad_{idx}.py").write_text("def broken(:\n", encoding="utf-8")
    m_ws = tmp_path / "m_root" / "ws"
    (m_ws / "scripts").mkdir(parents=True, exist_ok=True)
    return keys, repo, stg, m_ws


@pytest.mark.integration
def test_c014_c016_delta_regate_targets_audit_and_seqlock_exhaustion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-014][C-016] Copre delta_regate targets/audit/default checks, seqlock retry e orchestrator rebase."""
    from _internal.win32_2pc_engine import commit_train_queue as ctq
    import rsi_convergence_engine as rce_mod

    mir, stg_a, prod = tmp_path / "mir", tmp_path / ".staging", tmp_path / "prod"
    for p in (mir / "scripts", stg_a / "scripts", prod / "scripts"):
        p.mkdir(parents=True)
    ok_empty = w2_dr._audit_scripts_tree(mir, staging_dir=stg_a)["passed"]
    (mir / "scripts" / "a.py").write_text("X = 2\n", encoding="utf-8")
    (stg_a / "scripts" / "a.py").write_text("X = 2\n", encoding="utf-8")
    (prod / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (stg_a / ".deleted_files.json").write_text('["scripts/old.py"]', encoding="utf-8")
    changed = w2_dr._collect_staged_changed_paths(stg_a)
    out = w2_dr.run_delta_regate(tmp_path, stg_a, run_gates_fn=_gate_audit_mirror)
    got_t1 = (
        ok_empty, len(w2_dr._collect_audit_targets(mir, staging_dir=stg_a)),
        "X = 1" in w2_dr._resolve_audit_old_code(prod, stg_a, Path("scripts/a.py"), "X = 2\n"),
        w2_dr._resolve_audit_old_code(prod, stg_a, Path("scripts/new.py"), "N = 1\n"),
        "scripts/a.py" in changed, "scripts/old.py" in changed,
        w2_dr._resolve_t2_regate_targets(tmp_path, stg_a), out["passed"], out["status"],
    )
    assert got_t1 == (True, 1, True, "N = 1\n", True, True, (("tests",), ["-m", "fast", "-q"]), True, "PASS")

    keys, repo, stg, m_ws = _setup_dr_scripts_and_mirror(tmp_path, monkeypatch)
    rep_5 = w2_dr._audit_scripts_tree(stg, prod_root=repo, staging_dir=stg)
    for f in (stg / "scripts").glob("bad_*.py"):
        f.unlink()
    (stg / "scripts" / "ok.py").write_text("OK = 1\n", encoding="utf-8")
    seq_it = iter((None, (m_ws, 0)))
    monkeypatch.setattr(w2_dr, "_try_build_locked_mirror", lambda *_a: next(seq_it))
    monkeypatch.setattr(w2_dr.time, "sleep", lambda _s: None)
    _, seq_r, ret_r = build_seqlock_consistent_mirror(repo, stg, max_seqlock_retries=2, key_path=keys["ct"])
    monkeypatch.setattr(w2_dr, "run_detached_pytest", lambda *_a, **_k: {"exit_code": 1, "passed": 0, "failed": 1, "skipped": 0, "xfailed": 0, "deselected": 0, "duration_s": 0.1, "coverage": {"statement_coverage_pct": 90.0, "true_branch_coverage_pct": 85.0, "combined_coverage_pct": 88.0}})
    monkeypatch.setattr(rce_mod.RSIConvergenceEngine, "verify_ecosystem", lambda *_a, **_k: {"passed": False, "violations": ["eco_fail"]})
    out_def = w2_dr._default_regate_checks(repo, repo, stg, "l_dr", 0)

    qp = tmp_path / "q_cto.json"
    monkeypatch.setattr(w2_dr, "_try_build_locked_mirror", lambda *_a: (m_ws, 0))
    ctq.enqueue_lane(repo, "l_blk", rebase_count=3, barrier_threshold=2, queue_path=qp)
    out_blk = run_commit_train_promote(repo, lane_id="l_dr", base_seq=0, barrier_wait_sec=0.05, run_gates_fn=_gate_audit_mirror, key_path=keys["ct"], queue_path=qp)
    ctq.dequeue_lane(repo, "l_blk", queue_path=qp)
    monkeypatch.setattr(w2_cto, "_execute_l1_cas_promote", lambda *_a, **_k: (True, None))
    out_rb = run_commit_train_promote(repo, lane_id="l_dr", base_seq=0, max_rebases=1, run_gates_fn=_gate_audit_mirror, key_path=keys["ct"], queue_path=qp)
    got_t2 = (rep_5["passed"], len(rep_5["violations"]), seq_r, ret_r, out_def["passed"], out_def["pytest_passed"], run_commit_train_promote(repo, lane_id="").status, out_blk.status, out_rb.status, out_rb.rebase_attempts)
    assert got_t2 == (False, 5, 0, 1, False, False, "INVALID_LANE", "BLOCKED_BY_PRIORITY_BARRIER", "MAX_REBASES_EXCEEDED", 2)
    with pytest.raises(TwoPhaseCommitError, match="SEQLOCK_RETRIES_EXHAUSTED"):
        monkeypatch.setattr(w2_dr, "_try_build_locked_mirror", lambda *_a, **_k: None)
        w2_dr.build_seqlock_consistent_mirror(tmp_path, stg_a, max_seqlock_retries=1)
    ov_pt, got_pt = _exercise_policy_tensor_branches(repo, tmp_path / "hooks_tmp")
    assert (ov_pt, got_pt) == (({}, True, 99), ({}, 200, True, {}, "Z3", "Z2", 512, (0, False, "SKIP_READONLY", True), (False, False)))


@pytest.mark.integration
def test_promoter_cas_subdirs_boolop_and_write_delete_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-013] Copre FileNotFoundError staging assente, CAS conflict, write+delete 2PC E2E e BoolOpFlip multi-journal."""
    from _internal.win32_2pc_engine import promoter as pr
    from _internal.win32_2pc_engine.engine import TwoPhaseCommitEngine

    repo = tmp_path / "repo_prom"
    with pytest.raises(FileNotFoundError):
        promote_staging_to_production(repo_root=repo)
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "old_dead.py").write_text("x = 0\n", encoding="utf-8")
    (repo / ".staging" / "scripts" / "new_ok.py").write_text("x = 1\n", encoding="utf-8")
    (repo / ".staging" / ".deleted_files.json").write_text('["scripts/old_dead.py"]', encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="COMMIT_TRAIN_CAS_CONFLICT"):
        promote_staging_to_production(repo_root=repo, expected_head_seq=99)
    res = promote_staging_to_production(repo_root=repo, milestone="M-TEST")
    assert (res["passed"], (repo / "scripts" / "new_ok.py").is_file(), (repo / "scripts" / "old_dead.py").exists(), res["deleted_files"]) == (True, True, False, ["scripts/old_dead.py"])

    seen: list[tuple[object, object]] = []
    orig_begin = pr._begin_promote_journal

    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        seen.append((kwargs.get("use_multi"), kwargs.get("milestone")))
        return orig_begin(*args, **kwargs)

    monkeypatch.setattr(pr, "_begin_promote_journal", _wrapped)
    repo_b = tmp_path / "repo_boolop"
    (repo_b / ".staging" / "scripts").mkdir(parents=True)
    (repo_b / ".staging" / "scripts" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    d_skip = repo_b / "scripts" / "dir_skip"
    d_skip.mkdir(parents=True)
    res_b = pr.promote_staging_to_production(repo_root=repo_b, milestone="M-MULTI", subdirs=["scripts"], use_multi_journal=True)
    seen_b = list(seen)
    c_dir, d_dir = pr._apply_fs_writes_and_deletes(TwoPhaseCommitEngine(), repo_b, repo_b.resolve(), [], [("scripts/dir_skip", d_skip)], lambda: None)
    monkeypatch.undo()

    pipe_repo = tmp_path / "prom_pipe_repo"
    (pipe_repo / ".staging" / "docs").mkdir(parents=True)
    (pipe_repo / ".staging" / "docs" / "note.md").write_text("# Note\n", encoding="utf-8")
    ct_k = tmp_path / "prom_pipe_ct.key"
    ct_k.write_bytes(b"prom_pipe_ct_secret_0123456789ab")
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "prom_pipe_par"))
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "prom_pipe_ct"))
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(ct_k))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "prom_pipe_lapp"))
    dry_res = pr.promote_staging_to_production(repo_root=pipe_repo, milestone="M_DRY", dry_run=True, verify_baseline=False, post_commit_consolidate=True, commit_train_key_path=ct_k)
    pre_exists = (pipe_repo / "docs" / "note.md").exists()
    commit_res = pr.promote_staging_to_production(repo_root=pipe_repo, milestone="M_REAL", dry_run=False, verify_baseline=False, post_commit_consolidate=True, commit_train_key_path=ct_k)
    got_p = (res_b["passed"], seen_b, c_dir, d_dir, d_skip.is_dir(), dry_res.get("dry_run"), pre_exists, commit_res.get("status"), (pipe_repo / "docs" / "note.md").read_text(encoding="utf-8"))
    assert got_p == (True, [(True, "M-MULTI")], [], [], True, True, False, "SUCCESS", "# Note\n")


@pytest.mark.integration
def test_wd3_pure_stdlib_s_canary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[W_D3][C-017] Canary python -S -B -u e scripts/tensor_rsi.py CLI/lazy exports."""
    import tensor_rsi as tr_cli

    scripts_dir = str((Path(__file__).resolve().parent.parent / "scripts").resolve())
    code = (
        f"import sys; sys.path.insert(0, {scripts_dir!r}); "
        "import nk_hook_gate, _internal.nk_acs_fastguard; "
        "from _internal.nk_common import commit_train_crypto, commit_train_store, report_signing, nvme_storage_guards, transcript_guards; "
        "assert 'pydantic' not in sys.modules"
    )
    proc = subprocess.run([sys.executable, "-S", "-B", "-u", "-c", code], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, proc.stderr

    _setup_g1_env(tmp_path, monkeypatch)
    repo = _make_g1_repo(tmp_path, "trsi_cli_repo")
    assert tr_cli.TensorRSICoExecutor is tr_co.TensorRSICoExecutor and "TensorRSICoExecutor" in dir(tr_cli)
    with pytest.raises(AttributeError):
        _ = tr_cli.__getattr__("NoSuchAttr")
    inp_f = tmp_path / "in.json"
    inp_f.write_text('{"owner_cid":"cid_o"}', encoding="utf-8")
    assert tr_cli._parse_lane_input_stdlib(str(inp_f)) == {"owner_cid": "cid_o"}
    with pytest.raises(ValueError, match="duplicata"):
        tr_cli._parse_lane_input_stdlib('{"a": 1, "a": 2}')

    rc_reg = tr_cli.main(["--step", "lane-register", "--root", str(repo), "--lane-id", "la", "--input", str(inp_f), "--json"])
    out_reg = json.loads(capsys.readouterr().out)
    rc_lst = tr_cli.main(["--step", "lane-list", "--root", str(repo)])
    out_lst = capsys.readouterr().out
    rc_err = tr_cli.main(["--step", "lane-claim", "--root", str(repo), "--lane-id", "missing_l"])
    capsys.readouterr()
    rc_st = tr_cli.main(["--step", "status", "--root", str(repo), "--json"])
    out_st = json.loads(capsys.readouterr().out)
    assert (rc_reg, out_reg["lane_id"], rc_lst, "[OK]" in out_lst, rc_err, rc_st, out_st["phase"]) == (0, "la", 0, True, 2, 0, "NONE")


@pytest.mark.integration
def test_wd1_guards_sandbox_dry_run_and_sublane_single_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_nk_env: Path
) -> None:
    """[C-013][W_D1] Verifica guards_sandbox (holdout/HMAC/sub-report/ratchet override), --dry-run e gate singolo sublane."""
    from _internal.nk_common.report_signing import sign_report_payload
    from _internal.win32_2pc_engine import guards_sandbox as gs
    from tests.conftest import call_script_main_captured

    _ = isolated_nk_env
    assert (gs._has_nested_holdout_failure({"holdout_verification": {"passed": False}}), gs._has_nested_holdout_failure({"holdout_verification": "bad"})) == (True, True)
    assert (gs._has_holdout_failure({"f_holdout": 1}), gs._has_holdout_failure({"f_holdout": 0})) == (True, False)
    for bad in ({}, {"dry_run": True, "passed": True}, {"status": "FAIL", "passed": False}, {"passed": True, "sandbox_cleaned": False}, {"passed": True, "profile": "rogue"}, {"passed": True, "ast_guard": {"executed": True, "passed": False}}):
        with pytest.raises(TwoPhaseCommitError):
            gs.validate_sandbox_report_not_dry_run(bad)

    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "rep_hmac.key"))
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "g.key"))
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "nonces.json"))
    repo_rat = tmp_path / "repo_rat"
    (repo_rat / "nk_tracking").mkdir(parents=True)
    (repo_rat / ".staging" / "nk_tracking").mkdir(parents=True)
    (repo_rat / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "skills_audited": {"value": 11}}}), encoding="utf-8")
    stg_bl = repo_rat / ".staging" / "nk_tracking" / "quality_baseline.json"
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "skills_audited": {"value": 10}}}), encoding="utf-8")
    stg_sha_rat = w2_tsg.compute_staging_manifest_sha256(repo_rat / ".staging", exclude_lanes=True)
    tok = gov_auth.mint_governance_token("OverrideRatchet", key_path=gov_auth.ensure_governance_hmac_key(tmp_path / "g.key"), token_version="v2", staging_manifest_sha256=stg_sha_rat)
    ovr: list[str] = []
    gs._enforce_batch_baseline_ratchet(repo_rat, repo_rat / ".staging", [stg_bl], True, True, "OverrideRatchet", ovr, governance_token=tok, staging_manifest_sha256=stg_sha_rat)
    assert ovr == ["ratchet_down:nk_tracking/quality_baseline.json"]

    repo = tmp_path / "repo_gs_dry"
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")

    stg_sha = w2_tsg.compute_staging_manifest_sha256(repo / ".staging", exclude_lanes=True)
    rep_p = tmp_path / "dast_rep.json"
    rep_p.write_text(json.dumps(sign_report_payload("dast", {"status": "PASS", "passed": True, "sandbox_cleaned": True, "profile": "builder", "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}, repo, stg_sha)), encoding="utf-8")
    gs.validate_sandbox_report_not_dry_run(rep_p, repo_root=repo, staging_manifest_sha256=stg_sha)
    rep_unsigned = tmp_path / "dast_unsigned.json"
    rep_unsigned.write_text(json.dumps({"status": "PASS", "passed": True}), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="HMAC"):
        gs.validate_sandbox_report_not_dry_run(rep_unsigned, repo_root=repo, staging_manifest_sha256=stg_sha)

    rc_dry, out_dry, _ = call_script_main_captured(load_nk_script_module("win32_2pc_engine"), ["--promote-staging", "--repo-root", str(repo), "--dry-run"])
    assert (rc_dry, json.loads(out_dry)["dry_run"], (repo / "scripts" / "m.py").exists()) == (0, True, False)

    calls: list[str] = []
    (repo / ".staging" / "lanes" / "pl_a" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "pl_a" / "scripts" / "s1.py").write_text("S = 1\n", encoding="utf-8")
    res_sub = w2_sub.consolidate_sublanes_and_promote(
        repo, "pl", sublane_ids=["pl_a"], base_seq=0, use_commit_train=True,
        run_combined_gate_fn=lambda _d, p: calls.append(p) or {"passed": True}, queue_path=tmp_path / "q_wd1.json",
    )
    assert (res_sub["passed"], len(calls)) == (True, 1)


@pytest.mark.integration
def test_g1_sublane_consolidator_errors_and_rollback_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-014][C-015] Copre sublane_consolidator errori/rollback e commit_train_queue FIFO/barrier/reap."""
    from _internal.win32_2pc_engine import commit_train_queue as ctq, sublane_io as w2_sio
    keys = _setup_g1_env(tmp_path, monkeypatch)
    repo = _make_g1_repo(tmp_path, "sub_err_repo")

    with pytest.raises(ValueError, match="base_seq"):
        w2_sub._resolve_merge_base_seq(repo, "par", ["par_a"], True)  # type: ignore[arg-type]
    monkeypatch.setattr(w2_sub, "list_active_lanes", lambda *_a, **_k: {"par": {"base_repo_seq": 5}, "par_a": {"base_repo_seq": 2}})
    assert w2_sub._resolve_merge_base_seq(repo, "par", ["par_a"], -1) == 2
    monkeypatch.setattr(w2_sub, "list_active_lanes", lambda *_a, **_k: (_ for _ in ()).throw(OSError("io")))
    assert w2_sub._resolve_merge_base_seq(repo, "par", ["par_a"], -1) == -1
    monkeypatch.undo()

    p_stg = repo / ".staging" / "lanes" / "par"
    (p_stg / "scripts").mkdir(parents=True)
    (p_stg / "scripts" / "keep.py").write_text("KEEP = 1\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "par_s1" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "par_s1" / "scripts" / "add.py").write_text("ADD = 1\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "plain_file.txt").write_text("x", encoding="utf-8")
    (repo / ".staging" / "lanes" / "bad lane!").mkdir(parents=True)
    assert [s[0] for s in w2_sio.discover_sublanes(repo, "par")] == ["par_s1"]

    monkeypatch.setattr(w2_sub, "_promote_parent_tree", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        w2_sub.consolidate_sublanes_and_promote(repo, "par", sublane_ids=["par_s1"], base_seq=0, run_combined_gate_fn=_sublane_gate_check, key_path=keys["ct"], queue_path=tmp_path / "q_se.json")
    assert ((p_stg / "scripts" / "keep.py").is_file(), (p_stg / "scripts" / "add.py").exists()) == (True, False)
    monkeypatch.undo()

    res_no_ct = w2_sub.consolidate_sublanes_and_promote(repo, "par", sublane_ids=["par_s1"], use_commit_train=False, run_combined_gate_fn=_sublane_gate_check)
    assert (res_no_ct["passed"], (repo / "scripts" / "add.py").is_file()) == (True, True)
    with pytest.raises(TwoPhaseCommitError, match="TOCTOU_SHA256_MISMATCH"):
        w2_sio._materialize_parent_verified(repo, p_stg, "par", tmp_path, {"scripts/keep.py": ("par", p_stg / "scripts" / "keep.py")}, [], {"scripts/keep.py": "0" * 64})

    qp = tmp_path / "q_ctq.json"
    ctq.enqueue_lane(repo, "dead_l", pid=99999999, queue_path=qp)
    ctq.enqueue_lane(repo, "l_a", queue_path=qp)
    ctq.enqueue_lane(repo, "l_a", staging_manifest_sha256="c" * 64, queue_path=qp)
    ctq.record_rebase_and_promote_barrier(repo, "l_a", barrier_threshold=2, queue_path=qp)
    promo = ctq.record_rebase_and_promote_barrier(repo, "l_a", barrier_threshold=2, queue_path=qp)
    for got, exp in (
        (promo["priority_barrier"], True), (ctq.is_lane_turn(repo, "l_b", queue_path=qp), (False, "l_a")),
        (ctq.is_lane_turn(repo, "l_a", queue_path=qp), (True, None)), (len(ctq.list_queue_items(repo, queue_path=qp)), 1),
        (ctq.dequeue_lane(repo, "l_a", queue_path=qp), True), (ctq.dequeue_lane(repo, "l_a", queue_path=qp), False),
    ):
        assert got == exp


@pytest.mark.integration
def test_g1_journal_v2_preimage_sha_cleanup_and_orphans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-011][C-013] Copre BatchJournalV2 e WriteAheadLogManager (bucket, purge, quarantine collision e recover)."""
    from _internal.win32_2pc_engine.journal import BatchJournalV2
    from _internal.win32_2pc_engine import wal as w2_wal

    _ = monkeypatch
    root = tmp_path / "jrn_edge"
    root.mkdir()
    BatchJournalV2._cleanup_entry_temp_files(root / "missing_dir" / "a.txt")
    tgt = root / "tgt.txt"
    tgt.write_text("PRE_OK", encoding="utf-8")
    (root / ".staging_tgt.txt.1.tmp").write_text("t", encoding="utf-8")

    _bid, j_root, b_dir = BatchJournalV2.begin_batch(root, [("tgt.txt", tgt)])
    man = json.loads((j_root / "active_batch.json").read_text(encoding="utf-8"))
    man["entries"][0]["preimage_file"] = str(tmp_path / "missing_abs.bin")
    assert BatchJournalV2.rollback_from_manifest(man, b_dir) == [str(tgt)] and not (root / ".staging_tgt.txt.1.tmp").exists()

    (b_dir / man["entries"][0]["preimage_rel"]).write_bytes(b"CORRUPT")
    with pytest.raises(TwoPhaseCommitError, match="Corruzione SHA-256"):
        BatchJournalV2._resolve_verified_preimage(man["entries"][0], b_dir, tgt)
    assert BatchJournalV2.rollback_from_manifest({"entries": "bad"}) == [] and BatchJournalV2._target_matches_preimage(tmp_path / "no_file.txt", "0" * 64) is False
    BatchJournalV2.cleanup_journal(j_root, b_dir)

    wal = w2_wal.WriteAheadLogManager(wal_dir=root / ".wal", repo_root=root)
    assert len(w2_wal.wal_bucket_hash(root)) == 12
    wal.update_wal_state(tgt, "tx_missing", "COMMITTED")
    bad_w = root / ".wal" / "dup.wal"
    bad_w.write_text("bad", encoding="utf-8")
    q1 = wal._quarantine_corrupt_wal(bad_w, root / ".wal")
    bad_w.write_text("bad2", encoding="utf-8")
    q2 = wal._quarantine_corrupt_wal(bad_w, root / ".wal")
    wal.write_wal("tx_p", tgt, tgt, "0" * 64, 1, state="PREPARED")
    wal.write_wal("tx_a", tgt, tgt, "0" * 64, 1, state="ABORTED")
    acts = {o["tx_id"]: o["action"] for o in wal.recover(root, stale_age_sec=60.0) if "tx_id" in o}
    assert (q1 != q2, acts["tx_p"], acts["tx_a"]) == (True, "SKIPPED_ACTIVE", "PURGED_ABORTED")
    wal.purge_wal(tgt, "tx_p")
    _exercise_journal_v2_edge_branches(tmp_path)


@pytest.mark.integration
def test_g1_oracle_bridge_counts_and_evaluate_ecosystem_ro(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-019] Copre oracle_bridge, canary_preswap (incluso hooks.json) e active_slot_io."""
    from types import SimpleNamespace
    from _internal.tensor_rsi import active_slot_io as asi
    from _internal.win32_2pc_engine import canary_preswap as cp

    keys = _setup_g1_env(tmp_path, monkeypatch)
    ws = tmp_path / "ws_ob_e2e"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "la" / "scripts").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / ".agents" / "plugins" / "nk-gate").mkdir(parents=True)
    (ws / "scripts" / "app.py").write_text("A = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "app.py").write_text("def f():\n    assert 1 == 1\n    assert 2 == 2\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "bad.py").write_text("def (\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "la" / "scripts" / "lane_f.py").write_text("assert True\n", encoding="utf-8")
    (ws / ".staging" / "guide.md").write_text("Vedi [a](a.md) e [b](b.md).\n", encoding="utf-8")

    class _MinEngine:
        def __init__(self, **_k: Any) -> None:
            pass
        def verify_ecosystem(self, root_dir: Path, run_pytest: bool = False, profile: str = "", benchmark_suite: Any = None, sast_report: Any = None, strict_verify: bool = False, persist_telemetry: bool = False, test_report: Any = None, dast_report: Any = None, mutation_report: Any = None, allowed_files: Any = None) -> Dict[str, Any]:
            return {"g_hard": 1, "q_v2": 91.0, "certification_tier": "CERTIFIED_PASS", "checks": {"benchmark_suite": {"tests_total": 5, "tests_passed": 5, "true_branch_coverage_pct": 85.0}, "mutation_gate": {"kill_rate": 0.9}}}

    monkeypatch.setattr(tr_ob, "RSIConvergenceEngine", _MinEngine)
    snap, raw = tr_ob.evaluate_ecosystem_ro(ws, loc_delta=-1, assert_count=-1, doc_link_count=-1)

    hook_src = (
        "def evaluate_pre_tool_use(ev, project_root=None):\n"
        "    tf = str((ev.get('tool_input') or {}).get('TargetFile', '')).replace('\\\\', '/')\n"
        "    return {'decision': 'allow' if '/.staging/' in tf else 'deny'}\n"
    )
    (ws / "scripts" / "nk_hook_gate.py").write_text(hook_src, encoding="utf-8")
    (ws / "scripts" / "nk_acs_fastguard.py").write_text("OK = True\n", encoding="utf-8")
    hook_tp = [(ws, Path("scripts/nk_hook_gate.py"), ws / "scripts" / "nk_hook_gate.py", hook_src.encode("utf-8"), "0" * 64)]
    hooks_json_tp = [(ws, Path(".agents/plugins/nk-gate/hooks.json"), ws / ".agents" / "plugins" / "nk-gate" / "hooks.json", b'{"hooks":{}}', "0" * 64)]
    cp.run_hook_preswap_canary(ws, [(ws, Path("scripts/other.py"), ws / "scripts" / "other.py", b"X=1\n", "0" * 64)])
    cp.run_hook_preswap_canary(ws, hook_tp)
    cp.run_hook_preswap_canary(ws, hooks_json_tp)
    cp.run_hook_preswap_canary(ws, [], validated_deletions=[((".agents/plugins/nk-gate/hooks.json"), ws / ".agents" / "plugins" / "nk-gate" / "hooks.json")])
    with monkeypatch.context() as mp:
        mp.setattr(cp.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=1, stderr="bad_canary", stdout=""))
        with pytest.raises(TwoPhaseCommitError, match="Canary Pre-Swap"):
            cp.run_hook_preswap_canary(ws, hook_tp)
        mp.setattr(cp.subprocess, "run", lambda *_a, **_k: (_ for _ in ()).throw(cp.subprocess.SubprocessError("to")))
        with pytest.raises(TwoPhaseCommitError, match="Errore esecuzione"):
            cp.run_hook_preswap_canary(ws, hook_tp)

    asi.claim_active_session_slot(ws, "S_AS", lane_id="la", base_repo_seq=2, key_path=keys["ts"])
    asi.ensure_slot_available(ws, "S_AS", lane_id="la", key_path=keys["ts"])
    loaded = asi.read_active_slot(ws, lane_id="la", key_path=keys["ts"])
    asi.close_active_slot(ws, "S_AS", lane_id="la", key_path=keys["ts"])
    for got, exp in (
        (tr_ob._derive_repo_counts(ws), (2, 2, 3)), (tr_ob._derive_repo_counts(ws, lane_id="la"), (1, 0, 1)),
        (tr_ob._derive_repo_counts(tmp_path / "missing_ws"), (0, 0, 0)),
        ((snap.g_hard, snap.assert_count, snap.doc_link_count, raw["q_v2"]), (1, 2, 2, 91.0)),
        ((cp._touches_hook_surface(hook_tp), cp._touches_hook_surface(hooks_json_tp), loaded["base_repo_seq"], asi.read_active_slot(ws, lane_id="la", key_path=keys["ts"])), (True, True, 2, None)),
    ):
        assert got == exp


@pytest.mark.integration
def test_g1_tensor_session_guard_hmac_ttl_and_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-012][C-016] Copre tensor_session_guard e active_slot_io (HMAC, TTL, anti-swap, strict_owner)."""
    from _internal.nk_common import nvme_storage_guards as nsg
    from _internal.tensor_rsi import active_slot_io as asi

    keys = _setup_g1_env(tmp_path, monkeypatch)
    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
    repo = _make_g1_repo(tmp_path, "tsg_repo")
    (repo / ".staging" / "a.py").write_text("X = 1\n", encoding="utf-8")

    monkeypatch.delenv("NK_TENSOR_RSI_HMAC_KEY_PATH", raising=False)
    assert w2_tsg._resolve_tensor_hmac_key_path() == (tmp_path / "lapp" / "nk_hub" / "tensor_rsi_hmac.key").resolve()
    with pytest.raises(TwoPhaseCommitError, match="assente"):
        w2_tsg._read_tensor_hmac_key()
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(keys["ts"]))
    keys["ts"].write_text("  ", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="vuota"):
        w2_tsg._read_tensor_hmac_key()
    keys["ts"].write_bytes(b"secret_tsg_key_0123456789")

    for bad_txt in ('{"a":1,"a":2}', '{"x":NaN}', '{bad', '[]'):
        with pytest.raises(TwoPhaseCommitError):
            w2_tsg._strict_loads_active_json(bad_txt, tmp_path / "ACTIVE.json")

    now = time.time()
    base_p: Dict[str, Any] = {"session_id": "S1", "accepted": True, "issued_at": now - 5, "expires_at": now + 60, "staging_manifest_sha256": w2_tsg.compute_staging_manifest_sha256(repo / ".staging")}
    base_p["hmac_sha256"] = hmac.new(keys["ts"].read_bytes(), canonical_json_bytes(base_p), hashlib.sha256).hexdigest()
    for bad_mod in ({"hmac_sha256": "bad"}, {"hmac_sha256": "0" * 64}, {"expires_at": 0}, {"expires_at": now - 1}, {"issued_at": now + 120}):
        cand_p = {**base_p, **bad_mod}
        if "hmac_sha256" not in bad_mod:
            cand_p.pop("hmac_sha256", None)
            cand_p["hmac_sha256"] = hmac.new(keys["ts"].read_bytes(), canonical_json_bytes(cand_p), hashlib.sha256).hexdigest()
        with pytest.raises(TwoPhaseCommitError):
            w2_tsg._verify_active_hmac_and_ttl(cand_p, now_ts=now)

    dir_act = tmp_path / "dir_act"
    dir_act.mkdir()
    for fn, pat in (
        (lambda: w2_tsg._assert_slot_repo_hash_match({"repo_hash12": "0" * 12}, repo), "cross-repo"),
        (lambda: w2_tsg._assert_slot_lane_match({"lane_id": "other"}, "la"), "lane_id"),
        (lambda: asi.verify_slot_payload_integrity({"hmac_sha256": "bad"}, key_path=keys["ts"]), "hmac_sha256"),
        (lambda: asi.assert_slot_owner_or_idle({"session_id": "S1", "accepted": True}, "S2", strict_owner=True), "appartiene"),
        (lambda: w2_tsg._read_active_regular_text(dir_act), "file regolare"),
    ):
        with pytest.raises(Exception, match=pat):
            fn()
    slot_p = asi.claim_active_session_slot(repo, "S_DRY", lane_id="la", write_file=False, key_path=keys["ts"])
    assert (slot_p.exists(), asi.read_active_slot(repo, lane_id="la", key_path=keys["ts"])) == (False, None)


@pytest.mark.integration
def test_g1_step_handlers_ro_diagnose_propose_voi_and_evaluate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-017][C-019] Copre step_handlers, gate_mapper ledger chain e co_executor lane/transition guards."""
    from _internal.tensor_rsi import gate_mapper as gm
    _setup_g1_env(tmp_path, monkeypatch)
    ws = _make_g1_repo(tmp_path, "sh_e2e_ws")
    (ws / ".staging" / "scripts").mkdir(parents=True, exist_ok=True)
    (ws / ".staging" / "scripts" / "svc.py").write_text("X = 1\n", encoding="utf-8")

    base_s = _mk_snap(q_v2=85.0, v_sec_hyg=0.80)
    monkeypatch.setattr(tr_sh, "evaluate_ecosystem_ro", lambda *_a, **_k: (base_s, {"checks": {"quality_diff_and_frontend": {"passed": False}}}))
    assert tr_sh._eval_ro_from_input(ws, tr_pol.build_policy_cell(ws, "IMPROVEMENT"), {})[1] is False

    r_in = tr_sh.handle_intake(ws, None, {"classified_track": "IMPROVEMENT", "tokens": 10_000, "target_files": ["scripts/svc.py"]})
    t1, st1 = tr_auth.load_verified_session_state(r_in.ticket, ws)
    hyp = {"hypotheses": [{"hypothesis_id": "H1", "statement": "S1", "target_ref": "a.py:1", "falsification_test": "t1"}, {"hypothesis_id": "H2", "statement": "S2", "target_ref": "a.py:2", "falsification_test": "t2"}], "scope_files": ["scripts/svc.py"]}
    r_d = tr_sh.handle_diagnose(ws, None, t1, st1, r_in.policy_cell, {"reasoning_frame": hyp})
    t2, st2 = tr_auth.load_verified_session_state(r_d.ticket, ws)
    r_p = tr_sh.handle_propose(ws, None, t2, st2, r_d.policy_cell, {"grid_id": "G1", "tests_count": 50})
    t3, st3 = tr_auth.load_verified_session_state(r_p.ticket, ws)
    r_e = tr_sh.handle_evaluate(ws, None, t3, st3, r_p.policy_cell, {"files_map": {"scripts/svc.py": "h_first"}})
    t4, st4 = tr_auth.load_verified_session_state(r_e.ticket, ws)
    with pytest.raises(tr_co.TicketAuthError, match="NoveltyGate"):
        tr_sh.handle_evaluate(ws, None, t4, st4, r_e.policy_cell, {"files_map": {"scripts/svc.py": "h_first"}})

    st4_cons = {**st4, "baseline_snapshot": _mk_snap(tests_total=100, q_v2=80.0).model_dump(), "candidate_snapshot": _mk_snap(tests_total=50, k_mut=0.95, c_branch=0.95, q_v2=95.0, g_hard=1).model_dump()}
    r_dec_c = tr_sh.handle_decide(ws, None, t4, st4_cons, r_e.policy_cell, {}, tr_co._verify_decide_staging_toctou, tr_co._commit_candidate_fail_closed)

    t_dec, st_dec = tr_auth.load_verified_session_state(r_dec_c.ticket, ws)
    r_d2 = tr_sh.handle_diagnose(ws, None, t_dec, st_dec, r_dec_c.policy_cell, {"reasoning_frame": hyp})
    co_la = tr_co.TensorRSICoExecutor(workspace_root=ws, lane_id="la")
    with pytest.raises(tr_co.TicketAuthError, match="LANE_TICKET_MISMATCH"):
        co_la.execute_step("status", ticket=r_d2.ticket)
    with pytest.raises(tr_co.TicketAuthError, match="Transizione"):
        tr_co.TensorRSICoExecutor(workspace_root=ws).execute_step("record", ticket=r_d2.ticket)
    with pytest.raises(tr_co.TicketAuthError, match="trsi1"):
        tr_co.TensorRSICoExecutor(workspace_root=ws).execute_step("diagnose")

    t_d2, st_d2 = tr_auth.load_verified_session_state(r_d2.ticket, ws)
    z3_cell = tr_pol.build_policy_cell(ws, "IMPROVEMENT", tokens_override=495_000)
    assert (r_dec_c.pareto_decision.verdict, r_d2.iteration, r_d2.phase, tr_sh.handle_propose(ws, None, t_d2, st_d2, z3_cell, {}).status) == ("REJECT_TIER0_HARD_GATE", 1, "DIAGNOSE", "HALT")
    _exercise_step_handlers_branches(ws, t_dec, st_dec, r_e.policy_cell)

    gm.append_tensor_ledger_entry(ws, st4, t4, r_e.policy_cell, tr_sch.ParetoDecisionResult(verdict="REJECT_TIER2_NO_GAIN", accepted=False, tier_stopped_at=2, directional_projection=0.0, min_effect=0.005, delta_secondary=(0.0, 0.0, 0.0, 0.0), rationale="no gain"), base_s, base_s)
    entries, _tail = gm.read_tensor_ledger_entries(ws, "CODE_TRACK", "default")
    (ws / "nk_tracking" / "tensor_rsi_ledger.jsonl").write_text(json.dumps({**entries[0], "prev_hash": "f" * 64}) + "\n", encoding="utf-8")

    ws_f13 = _make_g1_repo(tmp_path, "f13_strict_ws")
    (ws_f13 / ".staging" / "scripts").mkdir(parents=True, exist_ok=True)
    (ws_f13 / ".staging" / "scripts" / "svc.py").write_text("X = 1\n", encoding="utf-8")
    seen_cid: list[Any] = []
    orig_bpc = tr_sh.build_policy_cell
    monkeypatch.setattr(tr_sh, "build_policy_cell", lambda *a, **kw: (seen_cid.append(kw.get("conversation_id")), orig_bpc(*a, **kw))[1])
    rf_in = tr_sh.handle_intake(ws_f13, None, {"classified_track": "IMPROVEMENT", "conv_id": "cid_f13_alias", "tokens": 10_000, "target_files": ["scripts/svc.py"]})
    monkeypatch.setattr(tr_sh, "build_policy_cell", orig_bpc)
    tf1, sf1 = tr_auth.load_verified_session_state(rf_in.ticket, ws_f13)
    rf_d = tr_sh.handle_diagnose(ws_f13, None, tf1, sf1, rf_in.policy_cell, {"reasoning_frame": hyp})
    tf2, sf2 = tr_auth.load_verified_session_state(rf_d.ticket, ws_f13)
    rf_p = tr_sh.handle_propose(ws_f13, None, tf2, sf2, rf_d.policy_cell, {"grid_id": "G1", "tests_count": 50})
    tf3, sf3 = tr_auth.load_verified_session_state(rf_p.ticket, ws_f13)
    rf_e = tr_sh.handle_evaluate(ws_f13, None, tf3, sf3, rf_p.policy_cell, {"files_map": {"scripts/svc.py": "h_f13"}}, tier_b_strict=True)
    tf4, sf4 = tr_auth.load_verified_session_state(rf_e.ticket, ws_f13)
    sf4_cons = {**sf4, "baseline_snapshot": _mk_snap(tests_total=100, q_v2=80.0).model_dump(), "candidate_snapshot": _mk_snap(tests_total=50, k_mut=0.95, c_branch=0.95, q_v2=95.0, g_hard=1).model_dump()}
    rf_dec = tr_sh.handle_decide(ws_f13, None, tf4, sf4_cons, rf_e.policy_cell, {"approved_reduction": True}, tr_co._verify_decide_staging_toctou, tr_co._commit_candidate_fail_closed, tier_b_strict=True)
    assert (seen_cid, sf4.get("tier_b_strict"), rf_dec.pareto_decision.verdict) == (["cid_f13_alias"], True, "REJECT_TIER0_HARD_GATE")
    with pytest.raises(tr_co.TicketAuthError, match="LEDGER_CHAIN_CORRUPT"):
        gm.read_tensor_ledger_entries(ws, "CODE_TRACK", "default")


@pytest.mark.integration
def test_g1_cold_warm_bandit_junit_flaky_and_pareto_evict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-018] Copre cold_warm_bandit JUnit/flaky/Pareto e tensor_rsi.helper_ops CAS/session/active guards."""
    from types import SimpleNamespace
    from _internal.tensor_rsi import helper_ops as ho

    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(tmp_path / "bnd_c18.key"))
    assert tr_cwb.extract_failed_nodeids_from_junit(tmp_path / "missing.xml") == []
    ent_xml = tmp_path / "ent.xml"
    ent_xml.write_text('<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', encoding="utf-8")
    with pytest.raises(ValueError, match="ENTITY"):
        tr_cwb.extract_failed_nodeids_from_junit(ent_xml)

    j_xml = tmp_path / "res.xml"
    j_xml.write_text('<testsuite><testcase classname="tests.test_a" name="test_1"><failure/></testcase><testcase classname="tests.test_a" name="test_2"><error/></testcase></testsuite>', encoding="utf-8")
    nids = tr_cwb.extract_failed_nodeids_from_junit(j_xml)
    flaky, consistent = tr_cwb.classify_flaky_nodeids(nids, rerun_fn=lambda nid: nid.endswith("test_1"), reruns=2)
    assert (nids, flaky, consistent) == (["tests/test_a.py::test_1", "tests/test_a.py::test_2"], ("tests/test_a.py::test_1",), ("tests/test_a.py::test_2",))

    arc = tr_cwb.ParetoArchive(max_size=2, workspace_root=tmp_path)
    for i in range(4):
        arc.add_feasible({"state_hash": f"st_{i}", "g_hard": 1, "file_count": 1, "delta_cc": 0, "q_v2": 80.0 + i, "secondary": [0.9 - i * 0.1]})
    hist = [{"operator": "SURGICAL_LOCAL_PATCH", "accepted": True, "dry_run": 1}] * 20 + [{"operator": "SURGICAL_LOCAL_PATCH", "accepted": True}]
    dec = tr_cwb.select_operator_cold_warm(hist, ("SURGICAL_LOCAL_PATCH", "TEST_ORACLE_HARDENING"), prior_sig="sast_or_test_local", session_id="S_C", step_seq=1, iteration=0, ledger_tail_hash="0" * 64, workspace_root=tmp_path)
    assert (len(arc.entries), dec.regime, dec.n_samples) == (2, "COLD", 1)

    st_p, act_p, led_p = tmp_path / "st.json", tmp_path / "ACTIVE.json", tmp_path / "led.jsonl"
    st_p.write_text(json.dumps({"closed": False, "active_step_seq": 1, "active_ticket_sha256": "a" * 64, "baseline_state_sha256": "b" * 64, "policy_cell_hash": "c" * 64}), encoding="utf-8")
    tkt_stub = SimpleNamespace(session_id="S1", step_seq=1, issued_at=100, ttl_seconds=10, baseline_state_sha256="b" * 64, policy_cell_hash="d" * 64)
    act_p.write_text("{bad", encoding="utf-8")
    led_p.write_text(json.dumps({"k": 1}) + "\n", encoding="utf-8")
    for fn, msg in (
        (lambda: ho.check_state_cas(tmp_path / "miss.json", 1, "S1", "x", json.loads, RuntimeError), "assente"),
        (lambda: ho.check_state_cas(st_p, 1, "S1", "wrong", json.loads, RuntimeError), "concorrentemente"),
        (lambda: ho.check_state_cas(st_p, 1, "S1", None, json.loads, RuntimeError), "attiva"),
        (lambda: ho.validate_session_record(tmp_path / "miss.json", tkt_stub, "a" * 64, False, False, 100, json.loads, RuntimeError), "assente"),
        (lambda: ho.validate_session_record(st_p, tkt_stub, "a" * 64, False, True, 500, json.loads, RuntimeError), "TTL"),
        (lambda: ho.validate_session_record(st_p, tkt_stub, "bad", False, False, 100, json.loads, RuntimeError), "REPLAY"),
        (lambda: ho.validate_session_record(st_p, tkt_stub, "a" * 64, False, False, 100, json.loads, RuntimeError), "PolicyCell"),
        (lambda: ho.parse_verified_active_file(act_p, None, False, lambda *_a: None, lambda *_a, **_k: None, json.loads, RuntimeError), "corrotto"),
        (lambda: ho.next_ledger_prev_hash(led_p, lambda _p: {"x": 1}, RuntimeError), "LEDGER_CHAIN_CORRUPT"),
    ):
        with pytest.raises(RuntimeError, match=msg):
            fn()
    act_p.write_text(json.dumps({"accepted": False, "expires_at": 1}), encoding="utf-8")
    assert (ho.parse_verified_active_file(act_p, None, False, lambda *_a: None, lambda p, **_k: p.unlink(), json.loads, RuntimeError), act_p.exists()) == (None, False)


@pytest.mark.integration
def test_g1_materializer_nvme_eval_args_rollback_and_commit_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-018] Copre materializer (NVMe eval, rollback, commit) e helper_ops (write_new_key_exclusive, scan_cand_tree)."""
    from _internal.tensor_rsi import helper_ops as ho

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp_mat"))
    ws = tmp_path / "ws_mat_e"
    (ws / ".staging" / "lanes" / "la" / "__pycache__").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "la" / "keep.py").write_text("K = 1\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "la" / "__pycache__" / "k.pyc").write_bytes(b"0")

    res0, _s0, info0 = tr_mat.materialize_and_evaluate(ws, "S_M", None, lambda staging_dir: (staging_dir / "keep.py").is_file(), lane_id="la")
    with pytest.raises(FileNotFoundError):
        tr_mat.materialize_and_evaluate(ws, "S_M", "C_MISS", lambda: True, eval_in_nvme=True)

    cand_d = tr_mat.resolve_candidate_dir("S_M", "C_OK")
    (cand_d / "__pycache__").mkdir(parents=True, exist_ok=True)
    (cand_d / "__pycache__" / "skip.pyc").write_bytes(b"0")
    (cand_d / "keep.py").write_text("K = 2\n", encoding="utf-8")
    (cand_d / "new.py").write_text("N = 1\n", encoding="utf-8")
    ok_m, cand_sha_m, _inf_m = tr_mat.materialize_and_evaluate(ws, "S_M", "C_OK", lambda: (ws / ".staging" / "lanes" / "la" / "new.py").is_file(), lane_id="la", eval_in_nvme=False)

    with pytest.raises(ValueError, match="TOCTOU_STAGING_MISMATCH"):
        tr_mat.commit_accepted_candidate(ws, "S_M", "C_OK", "0" * 64, pre_staging_sha256="1" * 64)
    with pytest.raises(ValueError, match="mismatch"):
        tr_mat.commit_accepted_candidate(ws, "S_M", "C_OK", "0" * 64, snapshot_base_dir=tmp_path / "snaps")
    pre_ok = tr_mat.commit_accepted_candidate(ws, "S_M", "C_OK", cand_sha_m, lane_id="la", snapshot_base_dir=tmp_path / "snaps")

    k_empty, k_fallback = tmp_path / "k_e.key", tmp_path / "k_fb.key"
    k_empty.write_bytes(b"   ")
    with pytest.raises(RuntimeError, match="vuota"):
        ho.write_new_key_exclusive(k_empty, b"sec", lambda *_a, **_k: (True, ""), RuntimeError)
    with monkeypatch.context() as mp:
        mp.setattr(ho.os, "open", lambda *_a, **_k: _raise_err_w0b(OSError("denied")))
        fb_sec = ho.write_new_key_exclusive(k_fallback, b"sec", lambda *_a, **_k: (True, ""), RuntimeError)
    got_mat = (
        res0, info0["materialized"], info0["nvme_lock_free"],
        tr_mat._invoke_nvme_eval_fn(lambda: "z", ws / ".staging"),
        tr_mat._invoke_nvme_eval_fn(lambda d: d.name, ws / ".staging"),
        tr_mat.collect_candidate_payloads(tmp_path / "missing_cand"),
        ok_m, (ws / ".staging" / "lanes" / "la" / "new.py").exists(),
        (ws / ".staging" / "lanes" / "la" / "new.py").read_text(encoding="utf-8"),
        (ws / ".staging" / "lanes" / "la" / "keep.py").is_file(),
        len(pre_ok), fb_sec,
    )
    assert got_mat == (True, [], True, "z", ".staging", {}, True, True, "N = 1\n", True, 64, b"sec")
    with pytest.raises(ValueError, match="symlink/reparse"):
        ho.scan_cand_tree(cand_d, (), lambda p: p.name == "new.py", lambda s: s)


@pytest.mark.integration
def test_g1_engine_win32_movefileex_backoff_and_atomic_write_abort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-011] Copre TwoPhaseCommitEngine (MoveFileExW, shadow) e Win32NamedMutex (POSIX fallback, abandoned, timeout)."""
    import types
    from _internal.win32_2pc_engine import engine as w2_eng, mutex as w2_mtx

    eng = w2_eng.TwoPhaseCommitEngine()
    eng.MAX_RETRIES = 2
    monkeypatch.setattr(w2_eng.TwoPhaseCommitEngine, "_backoff_sleep", staticmethod(lambda _a: None))
    _exercise_engine_commit_and_shadow_branches(tmp_path, eng)

    tgt = tmp_path / "eng_tgt.txt"
    tgt.write_text("OLD", encoding="utf-8")
    (tmp_path / ".shadow_eng_tgt.txt_1.tmp").write_text("s", encoding="utf-8")
    (tmp_path / ".old_eng_tgt.txt_1.tmp").write_text("o", encoding="utf-8")
    eng._maybe_cleanup_abandoned(types.SimpleNamespace(abandoned=True), tgt)
    assert not (tmp_path / ".shadow_eng_tgt.txt_1.tmp").exists()

    src, dst = tmp_path / "s_mf.txt", tmp_path / "d_mf.txt"
    src.write_text("MF_OK", encoding="utf-8")
    monkeypatch.setattr(w2_eng._consts, "_get_active_kernel32", lambda: types.SimpleNamespace(MoveFileExW=lambda s, d, _f: (os.replace(s, d), True)[1]))
    assert (eng._execute_atomic_commit(src, dst), dst.read_text(encoding="utf-8")) == (True, "MF_OK")

    src2, dst2 = tmp_path / "s_sh.txt", tmp_path / "d_sh.txt"
    src2.write_text("SH_OK", encoding="utf-8")
    monkeypatch.setattr(w2_eng._consts, "_get_active_kernel32", lambda: types.SimpleNamespace(MoveFileExW=lambda *_a: 0))
    monkeypatch.setattr(w2_eng._consts, "_get_win32_last_error", lambda: w2_eng._consts.ERROR_SHARING_VIOLATION)
    assert (eng._execute_atomic_commit(src2, dst2), dst2.read_text(encoding="utf-8")) == (True, "SH_OK")

    dst2.write_text("KEEP", encoding="utf-8")
    src2.write_text("BAD", encoding="utf-8")
    monkeypatch.setattr(w2_eng, "os", types.SimpleNamespace(**{**vars(os), "replace": lambda *_a: (_ for _ in ()).throw(OSError("busy"))}))
    assert (eng._shadow_swap_fallback(src2, dst2), dst2.read_text(encoding="utf-8")) == (False, "KEEP")

    ab_k32 = types.SimpleNamespace(GetCurrentThreadId=lambda: 1, CreateMutexW=lambda *_a: 55, WaitForSingleObject=lambda *_a: w2_eng._consts.WAIT_ABANDONED_0, ReleaseMutex=lambda _h: True, CloseHandle=lambda _h: True)
    monkeypatch.setattr(w2_eng._consts, "_get_active_kernel32", lambda: ab_k32)
    m_ab = w2_mtx.Win32NamedMutex("Local\\NK_AbTest", timeout_ms=10, is_path=False)
    m_ab.__enter__()
    assert m_ab.abandoned_recovered is True
    m_ab.release()

    monkeypatch.setattr(w2_eng._consts, "_get_active_kernel32", lambda: None)
    monkeypatch.setattr(w2_eng._consts, "_fcntl", types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda _fd, _op: None))
    m_pos = w2_mtx.Win32NamedMutex("Local\\NK_PosTest", timeout_ms=10, is_path=False)
    m_pos.acquire()
    m_pos.acquire()
    assert m_pos._reentry_depth == 2
    m_pos.release()
    m_pos.release()
    monkeypatch.setattr(w2_eng._consts, "_fcntl", types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda _fd, _op: (_ for _ in ()).throw(BlockingIOError("busy"))))
    with pytest.raises(w2_eng._consts.Win32LockTimeoutError):
        w2_mtx.Win32NamedMutex("Local\\NK_PosTo", timeout_ms=1, is_path=False).acquire()


@pytest.mark.integration
def test_g1_guards_ratchet_dict_dual_schema_and_scan_reparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-013] Copre guards_ratchet allow_ratchet_down, dict workspace_root, _scan_staging_canonical e _replace_with_retry."""
    from _internal.win32_2pc_engine import guards_ratchet as gr, io_and_paths as iop

    ws = tmp_path / "gr_ws"
    (ws / ".staging" / "lanes" / "lx").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "other").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "ign.tmp").write_text("tmp", encoding="utf-8")
    (ws / ".staging" / "other" / "skip.py").write_text("S = 1\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "lx" / "lane.py").write_text("L = 1\n", encoding="utf-8")
    scanned = gr._scan_staging_canonical(ws / ".staging", ws.resolve(), subdirs=["scripts"])
    assert [p.name for p in scanned] == ["ok.py"]

    outside = tmp_path / "outside_gr"
    outside.mkdir()
    junc = ws / ".staging" / "scripts" / "junc_bad"
    _create_junction(junc, outside)
    try:
        with pytest.raises(TwoPhaseCommitError, match="fuori da root"):
            gr._scan_staging_canonical(ws / ".staging", ws.resolve(), subdirs=["scripts"])
    finally:
        _remove_junction(junc)

    assert gr._verify_dict_baseline_ratchet({"metrics": {"unit_tests_pass_pct": {"value": 100.0}}, "workspace_root": str(ws)}, None, lambda _p: [])["verdict"] == "PASS"
    with pytest.raises(TwoPhaseCommitError, match="Regressione"):
        gr._verify_dict_baseline_ratchet({"metrics": {"unit_tests_pass_pct": {"value": 100.0}}}, ws / "nk_tracking" / "quality_baseline.json", lambda _p: ["lock_mismatch"])

    dst_bl, stg_bl = ws / "nk_tracking" / "quality_baseline.json", ws / ".staging" / "nk_tracking" / "quality_baseline.json"
    dst_bl.parent.mkdir(parents=True, exist_ok=True)
    stg_bl.parent.mkdir(parents=True, exist_ok=True)
    dst_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 10}}}), encoding="utf-8")
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 90.0}, "unit_tests_total": {"value": 10}}}), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="100.0%"):
        gr._verify_quality_baseline_ratchet(dst_bl, stg_bl)
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 8}}}), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="Regressione"):
        gr._verify_quality_baseline_ratchet(dst_bl, stg_bl, allow_ratchet_down=False)
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 12}}}), encoding="utf-8")
    assert gr._verify_quality_baseline_ratchet(dst_bl, stg_bl, allow_ratchet_down=True)["pass_rate_pct"] == 100.0
    dst_bl.unlink()
    stg_bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 90.0}, "unit_tests_total": {"value": 5}}}), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="Regressione"):
        gr._verify_quality_baseline_ratchet(dst_bl, stg_bl)

    s_p, d_p = tmp_path / "r_src.txt", tmp_path / "r_dst.txt"
    s_p.write_text("R1", encoding="utf-8")
    calls = [0]
    orig_rep = os.replace
    def _flaky_rep(a: Any, b: Any) -> None:
        calls[0] += 1
        if calls[0] == 1:
            raise PermissionError(13, "locked")
        orig_rep(a, b)
    monkeypatch.setattr(iop.os, "replace", _flaky_rep)
    monkeypatch.setattr(iop.time, "sleep", lambda _s: None)
    iop._replace_with_retry(s_p, d_p, retries=2, delay_sec=0.0)
    assert d_p.read_text(encoding="utf-8") == "R1"



@pytest.mark.integration
def test_g1_staging_guards_residual_cleanup_and_full_bytecode_purge(tmp_path: Path) -> None:
    """[C-012][C-013] Copre staging_guards e promoter_helpers (quarantine, patch_notes, deletions, filter)."""
    from _internal.win32_2pc_engine import nonce_store as w2_ns, promoter_helpers as ph
    ns_p = tmp_path / "nonces.json"
    ns_p.write_text('{"n1": NaN}', encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="Costante JSON"):
        w2_ns._load_active_nonces(ns_p, 100)
    ns_p.write_text('["bad"]', encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="oggetto JSON"):
        w2_ns._load_active_nonces(ns_p, 100)
    ns_p.write_text('{"n_ok": true}', encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="corrotta"):
        w2_ns._load_active_nonces(ns_p, 100)
    w2_ns._atomic_write_nonces(ns_p, {"old": 50, "live": 500})
    with w2_ns.governance_batch_nonce_scope(enforce=True, defer_commit=True):
        empty_fl = w2_ns.flush_pending_batch_nonces()
        replay_on = w2_ns.is_nonce_replay_enforced()

    repo = tmp_path / "sg_full"
    stg = repo / ".staging"
    q_miss = ph.quarantine_staging(repo)
    keep_gitkeep0 = (stg / ".gitkeep").is_file()

    (stg / "lanes" / "lx" / "sub").mkdir(parents=True)
    (stg / "sub" / "__pycache__").mkdir(parents=True)
    (stg / "sub" / "__pycache__" / "a.pyc").write_bytes(b"0")
    (stg / "sub" / "res.tmp").write_text("tmp", encoding="utf-8")
    (stg / "lanes" / "lx" / "keep.py").write_text("K = 1\n", encoding="utf-8")
    (stg / "ok.txt").write_text("not json", encoding="utf-8")
    val_ok = w2_sg.validate_staging_json_files(stg, [stg / "ok.txt"])

    w2_sg._cleanup_promoted_staging(stg, [])
    st_clean = (not (stg / "sub").exists(), (stg / ".gitkeep").is_file(), (stg / "lanes" / "lx" / "keep.py").is_file())
    (repo / "scripts" / "__pycache__").mkdir(parents=True)
    (repo / "tests" / "__pycache__").mkdir(parents=True)
    (repo / "scripts" / "__pycache__" / "x.pyc").write_bytes(b"1")
    (repo / "tests" / "__pycache__" / "y.pyo").write_bytes(b"2")
    w2_sg._purge_production_bytecode(repo, touched_rel_paths=None)
    st_purge = (not (repo / "scripts" / "__pycache__").exists(), not (repo / "tests" / "__pycache__").exists())

    (repo / "patch_notes.md").write_text("# PN\n## `[1.0.0]` Init\n", encoding="utf-8")
    (stg / "patch_notes.md").write_text("# PN\n", encoding="utf-8")
    (stg / "unch.txt").write_text("SAME", encoding="utf-8")
    (repo / "unch.txt").write_text("SAME", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="header storici"):
        ph.collect_staged_payloads([stg / "patch_notes.md"], stg, repo, repo.resolve(), False)
    (stg / ".deleted_files.json").write_text(json.dumps(["patch_notes.md"]), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="governance"):
        ph.collect_validated_deletions(stg / ".deleted_files.json", repo, repo.resolve(), False)
    unch: list[str] = []
    payloads = ph.collect_staged_payloads([stg / "unch.txt"], stg, repo, repo.resolve(), False)
    filt_res = ph._filter_to_promote_entries(payloads, unch)
    q_done = ph.quarantine_staging(repo)
    for got, exp in (
        ((q_miss["quarantined_count"], keep_gitkeep0), (0, True)),
        ((w2_ns._load_active_nonces(ns_p, 100), empty_fl, replay_on), ({"live": 500}, 0, True)),
        (val_ok, (True, [])), (st_clean, (True, True, True)), (st_purge, (True, True)),
        ((filt_res, unch), ([], ["unch.txt"])), ((q_done["quarantined_count"] >= 2, (stg / "lanes" / "lx" / "keep.py").is_file()), (True, True)),
    ):
        assert got == exp


@pytest.mark.integration
def test_g1_cli_and_journal_multi_hmac_transitions_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-013][C-014][C-015][C-016] Copre CLI win32_2pc_engine, JournalV3, lock_refreeze e post_commit_consolidator."""
    from _internal.win32_2pc_engine import lock_refreeze as lr, post_commit_consolidator as pcc
    from tests.conftest import call_script_main_captured

    _ = capsys
    keys = _setup_g1_env(tmp_path, monkeypatch)
    w2_cli = load_nk_script_module("win32_2pc_engine")
    repo = _make_g1_repo(tmp_path, "cli_jm_repo")
    (repo / ".staging" / "scripts").mkdir(parents=True)
    (repo / ".staging" / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")

    for argv, exp_rc in (([], 0), (["--quarantine-staging", "--repo-root", str(repo)], 0), (["--commit-train", "--repo-root", str(repo), "--lane-id", ""], 1), (["--consolidate-sublanes", "--repo-root", str(repo), "--parent-lane", "missing"], 1)):
        assert call_script_main_captured(w2_cli, argv)[0] == exp_rc

    sigs_p = tmp_path / "sigs.json"
    sigs_p.write_text('{"a": 1}', encoding="utf-8")
    assert w2_cli._load_base_signatures_file(str(sigs_p)) == {"a": 1}
    sigs_p.write_text("[1]", encoding="utf-8")
    with pytest.raises(ValueError, match="dict"):
        w2_cli._load_base_signatures_file(str(sigs_p))

    _bid, jf, _bd = MultiBatchJournalV3.begin_batch(repo, [("scripts/a.py", repo / "scripts" / "a.py")], lane_id="la")
    MultiBatchJournalV3.transition_state(jf, "FINALIZED")
    with pytest.raises(TwoPhaseCommitError, match="Transizione"):
        MultiBatchJournalV3.transition_state(jf, "PREPARED")
    assert MultiBatchJournalV3.recover_all_batches(repo, prepared_only=False)[0]["action"] == "CLEANED_FINALIZED"

    _bid2, jf2, _bd2 = MultiBatchJournalV3.begin_batch(repo, [("scripts/a.py", repo / "scripts" / "a.py")], lane_id="la")
    MultiBatchJournalV3.transition_state(jf2, "COMMITTED_FS")
    rf_calls: list[str] = []
    rf_res = MultiBatchJournalV3.recover_all_batches(repo, roll_forward_cb=lambda m: rf_calls.append(m["batch_id"]))
    assert (rf_res[0]["action"], len(rf_calls)) == ("ROLLED_FORWARD_COMMITTED_FS", 1)

    act_dir = MultiBatchJournalV3.get_active_batches_dir(repo)
    act_dir.mkdir(parents=True, exist_ok=True)
    (act_dir / "bad_state.json").write_text(json.dumps({"batch_id": "b_u", "state": "BOGUS"}), encoding="utf-8")
    assert MultiBatchJournalV3.recover_all_batches(repo)[0]["action"] == "UNKNOWN_STATE_ERROR"

    lock_f = repo / "nk_tracking" / "oracle_lock.json"
    (repo / "tests" / "t_a.py").write_text("assert True\n", encoding="utf-8")
    write_oracle_lock_manifest(lock_f, repo / "tests", {"t_a.py": compute_lf_sha256(repo / "tests" / "t_a.py")})
    with pytest.raises(TwoPhaseCommitError, match="PRE_SWAP"):
        lr.refreeze_impacted_locks_atomic(repo, ["tests/t_a.py"], [], pre_lock_valid=False, has_valid_gov_token=True)
    (repo / "tests" / "t_b.py").write_text("assert 2 == 2\n", encoding="utf-8")
    (repo / "tests" / "t_a.py").unlink()
    upd = lr.refreeze_impacted_locks_atomic(repo, ["tests/t_b.py"], ["tests/t_a.py"], pre_lock_valid=True, has_valid_gov_token=True)
    assert upd == ["oracle_lock.json"]

    (repo / "nk_genome" / "changelog.d" / "empty.md").write_text("   ", encoding="utf-8")
    (repo / "nk_genome" / "changelog.d" / "dup.md").write_text("## `[1.0.0]` Init\n- dup", encoding="utf-8")
    assert set(pcc.materialize_changelog_fragments(repo)) == {"empty.md", "dup.md"}
    _ = keys


def _prepare_tier_b_broker_e2e_ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    from _internal.nk_common.autonomous_queue import record_deferred_z2_latch, sign_l0_gate_payload
    from _internal.nk_common.report_signing import sign_report_payload
    from _internal.nk_common.session_grant_store import issue_session_grant
    from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files

    keys = _setup_g1_env(tmp_path, monkeypatch)
    hooks_e2e = tmp_path / "hooks_e2e"
    hooks_e2e.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par_e2e"))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_e2e))
    keys["rep"], keys["grant"] = tmp_path / "keys" / "rep.key", tmp_path / "keys" / "grant.key"
    for k_name, byte_val in (("gov", b"g"), ("rep", b"r"), ("grant", b"s")):
        keys[k_name].write_bytes(byte_val * 32)
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "keys" / "nonces.json"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(keys["rep"]))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(keys["grant"]))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(keys["grant"]))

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
    (hooks_e2e / f"l0_gate_{cid}.json").write_text(
        json.dumps(sign_l0_gate_payload({"brief_id": "IB-20261201-E2E001"}, repo_root=repo, conv_id=cid, key_path=keys["grant"])),
        encoding="utf-8",
    )
    now = time.time()
    slot_body: Dict[str, Any] = {
        "session_id": "TS_lane_brk", "lane_id": "lane_brk", "conv_id": cid, "repo_hash12": repo_path_hash12(repo.resolve()),
        "accepted": True, "strict_verified": True, "issued_at": now - 1.0, "expires_at": now + 600.0,
        "staging_manifest_sha256": stg_sha,
    }
    slot_body["hmac_sha256"] = hmac.new(keys["ts"].read_bytes().strip(), canonical_json_bytes(slot_body), hashlib.sha256).hexdigest()
    (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "lane_brk.json").write_text(json.dumps(slot_body), encoding="utf-8")

    issue_session_grant(repo, cid, "a" * 64, "b" * 64, scope_prefixes=("tests/",), max_promotions=3, allowed_tier="TIER_B_ONLY", key_path=keys["grant"], l0_brief_id="IB-20261201-E2E001")
    dast_rep = sign_report_payload("dast", {"status": "PASS", "passed": True, "f_holdout": 0, "sandbox_cleaned": True, "profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True}, "pytest": {"executed": True, "passed": True}}, repo, stg_sha, key_path=keys["rep"])
    rsi_rep = sign_report_payload("rsi", {"status": "CONVERGED_OPTIMAL", "certification_tier": "CERTIFIED_PASS", "passed": True, "g_hard": 1, "q_v2": 100.0}, repo, stg_sha, key_path=keys["rep"])
    latch_p = record_deferred_z2_latch(repo, str(tp_f), cid, "M-BRK", 2, str(handoff_stub), key_path=keys["grant"])
    return {"repo": repo, "cid": cid, "stg_sha": stg_sha, "keys": keys, "latch_p": latch_p, "dast_rep": dast_rep, "rsi_rep": rsi_rep}


@pytest.mark.integration
def test_g1_somega_tier_b_token_broker_promote_e2e_and_z2_flush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-074][C-080][S-OMEGA] Verifica TokenBroker Tier-B E2E, dry_run, CAS/pre-promote guards e Z2 flush."""
    from _internal.nk_common.command_ledger import verify_command_ledger
    from _internal.nk_common.report_signing import verify_report_payload
    from _internal.nk_common.session_grant_store import verify_session_grant
    from _internal.nk_sovereign_mcp import token_broker as tb, token_broker_helpers as tbh

    ctx = _prepare_tier_b_broker_e2e_ctx(tmp_path, monkeypatch)
    repo, cid, stg_sha, keys, latch_p = ctx["repo"], ctx["cid"], ctx["stg_sha"], ctx["keys"], ctx["latch_p"]
    blk = tbh._blocked_tier_receipt(repo, cid, "lane_brk", stg_sha, {"effective_tier": "TIER_REDLINE", "tier_redline_paths": ["nk_tracking/head.json"], "reason": "redline"}, keys["rep"])
    dry = tb.TokenBroker.evaluate_and_promote(repo, cid, lane_id="lane_brk", dast_report=ctx["dast_rep"], rsi_report=ctx["rsi_rep"], dry_run=True, grant_key_path=keys["grant"], report_key_path=keys["rep"])
    cas_den = tbh._verify_head_cas_locked(repo, cid, "lane_brk", "TIER_B", stg_sha, 99, keys["rep"])
    seq_val, seq_err = tbh._resolve_exec_head_seq(repo, cid, "lane_brk", {"eff_tier": "TIER_A", "stg_sha": stg_sha}, None, keys["rep"])
    pre_ok = tbh._verify_tier_b_pre_promote(repo, cid, cid, "lane_brk", "TIER_A", stg_sha, keys["grant"], keys["rep"])
    pre_den = tbh._verify_tier_b_pre_promote(repo, cid, cid, "lane_brk", "TIER_C", stg_sha, keys["grant"], keys["rep"])
    assert (latch_p.is_file(), blk["status"], blk["tier"], blk["exit_code"], dry["status"], dry["reason"]) == (True, "BLOCKED", "TIER_REDLINE", 2, "OK", "dry_run_6_proofs_passed")

    res = tb.TokenBroker.evaluate_and_promote(
        repo, cid, lane_id="lane_brk", milestone="S-OMEGA-BRK", dast_report=ctx["dast_rep"], rsi_report=ctx["rsi_rep"],
        dry_run=False, grant_key_path=keys["grant"], gov_key_path=keys["gov"], report_key_path=keys["rep"],
    )
    ok_sig, _ = verify_report_payload("mcp", res, repo, stg_sha, key_path=keys["rep"])
    led_v = verify_command_ledger(repo, key_path=keys["rep"])
    gr_after = verify_session_grant(repo, cid, key_path=keys["grant"])
    promo_out = (res.get("details") or {}).get("promote_result") or {}
    lock_data = json.loads((repo / "nk_tracking" / "oracle_lock.json").read_text(encoding="utf-8"))
    got_res = (
        res["status"], ok_sig, led_v["valid"], led_v["entries_count"] >= 1, gr_after["remaining_promotions"],
        (repo / "tests" / "test_tierb.py").is_file(), latch_p.exists(), "oracle_lock.json" in promo_out.get("refrozen_locks", []),
        lock_data["files"]["test_tierb.py"] == compute_lf_sha256(repo / "tests" / "test_tierb.py"),
        cas_den is not None and "commit_train_cas_conflict" in cas_den["reason"],
        seq_val, seq_err, pre_ok, pre_den is not None and "requires_TIER_ALL" in pre_den["reason"],
    )
    assert got_res == ("OK", True, True, True, 2, True, False, True, True, True, 0, None, None, True)


@pytest.mark.integration
def test_g1_somega_v11_h1_no_ratchet_down_and_h2_refreeze_security(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA v1.1] H1: v2-bound/--broker-promote-stdin non consente ratchet-down; H2: attested_tier_b refreeze lock."""
    import io
    from types import SimpleNamespace
    from _internal.nk_common.report_signing import sign_report_payload
    from _internal.win32_2pc_engine.lock_refreeze import refreeze_impacted_locks_atomic

    keys = _setup_g1_env(tmp_path, monkeypatch)
    keys["rep"] = tmp_path / "keys" / "rep_h.key"
    keys["gov"].write_bytes(b"g" * 32)
    keys["rep"].write_bytes(b"r" * 32)
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "keys" / "nonces_h.json"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(keys["rep"]))

    repo = _make_g1_repo(tmp_path, "h1_h2_repo")
    bl_prod = repo / "nk_tracking" / "quality_baseline.json"
    bl_prod.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 50}}}), encoding="utf-8")

    stg_h1 = repo / ".staging" / "lanes" / "l_h1"
    (stg_h1 / "nk_tracking").mkdir(parents=True)
    (stg_h1 / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 10}}}), encoding="utf-8")
    stg_sha_h1 = compute_staging_manifest_sha256(stg_h1, exclude_lanes=False)
    eph_tok = gov_auth.mint_bound_ephemeral_token("TierB Ratchet Attempt", "cid_h1", stg_sha_h1, key_path=keys["gov"])
    dast_h1 = sign_report_payload("dast", {"status": "PASS", "passed": True, "f_holdout": 0, "profile": "evaluator"}, repo, stg_sha_h1, key_path=keys["rep"])

    with pytest.raises(TwoPhaseCommitError, match="Regressione"):
        promote_staging_to_production(
            repo_root=repo, lane_id="l_h1", attested_tier_b=True, allow_governance_override=True,
            governance_override_reason="TierB Ratchet Attempt", governance_token=eph_tok,
            sandbox_report=dast_h1, broker_conv_id="cid_h1", verify_baseline=True,
        )

    w2_cli = load_nk_script_module("win32_2pc_engine")
    with pytest.raises(TwoPhaseCommitError, match="argv"):
        w2_cli._resolve_promote_cli_auth_opts(SimpleNamespace(broker_promote_stdin=True, governance_token=eph_tok, allow_governance_override=True, override_reason="x", sandbox_report=None))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"token": eph_tok, "conv_id": "cid_h1", "sandbox_report": dast_h1})))
    cli_opts = w2_cli._resolve_promote_cli_auth_opts(SimpleNamespace(broker_promote_stdin=True, governance_token=None, allow_governance_override=True, override_reason="TierB CLI", sandbox_report=None))
    assert cli_opts[0] is False and cli_opts[4] is True

    (repo / "tests" / "test_h2.py").write_text("assert 1 == 1\n", encoding="utf-8")
    write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", {"test_h2.py": compute_lf_sha256(repo / "tests" / "test_h2.py")})
    (repo / "tests" / "test_h2.py").write_text("assert 2 == 2\n", encoding="utf-8")
    upd = refreeze_impacted_locks_atomic(repo, ["tests/test_h2.py"], [], pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=True)
    assert upd == ["oracle_lock.json"]
    with pytest.raises(TwoPhaseCommitError, match="GOVERNANCE_LOCK_REFREEZE_DENIED"):
        refreeze_impacted_locks_atomic(repo, ["scripts/nk_hook_gate.py"], [], pre_lock_valid=True, has_valid_gov_token=False, attested_tier_b=True)


def _setup_tier_c_e2e_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> tuple[Path, Dict[str, Path]]:
    from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files

    keys = _setup_g1_env(tmp_path, monkeypatch)
    keys["rep"], keys["grant"] = tmp_path / "keys" / f"{name}_rep.key", tmp_path / "keys" / f"{name}_gr.key"
    for k_name, b_val in (("gov", b"g"), ("rep", b"r"), ("grant", b"s")):
        keys[k_name].write_bytes(b_val * 32)
    for ev, val in (("NK_GOVERNANCE_NONCE_STORE_PATH", tmp_path / "keys" / f"{name}_nonces.json"), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", keys["rep"]), ("NK_SESSION_GRANT_HMAC_KEY_PATH", keys["grant"]), ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", keys["grant"]), ("NK_COMMAND_LEDGER_PATH", tmp_path / f"{name}_led.jsonl"), ("NK_ROLLBACK_SNAPSHOTS_DIR", tmp_path / f"{name}_snaps")):
        monkeypatch.setenv(ev, str(val))
    repo = _make_g1_repo(tmp_path, name)
    tpl_root, base_hashes = _get_tier_c_scripts_template()
    shutil.copytree(tpl_root, repo / "scripts", copy_function=_fast_link_or_copy, dirs_exist_ok=True)
    (repo / "scripts" / "mod_a.py").unlink(missing_ok=True)
    (repo / "scripts" / "mod_a.py").write_text("MOD_A = 1\n", encoding="utf-8")
    (repo / "tests" / "test_a.py").write_text("def test_a() -> None:\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "scripts" / "ast_repo_mapper.py").unlink(missing_ok=True)
    (repo / "scripts" / "ast_repo_mapper.py").write_text("import mod_a\n", encoding="utf-8")
    gov_hashes = {
        **base_hashes,
        "pkg/__init__.py": compute_lf_sha256(repo / "scripts" / "pkg" / "__init__.py"),
        "mod_a.py": compute_lf_sha256(repo / "scripts" / "mod_a.py"),
        "ast_repo_mapper.py": compute_lf_sha256(repo / "scripts" / "ast_repo_mapper.py"),
    }
    olock_p = repo / "nk_tracking" / "oracle_lock.json"
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", gov_hashes, sign_hmac=True, hmac_key_path=keys["gov"])
    write_oracle_lock_manifest(olock_p, repo / "tests", _hash_target_files(repo / "tests", exclude_paths={olock_p.resolve()}))
    return repo, keys


def _stage_and_sign_tier_c_lane(
    repo: Path, lane_id: str, cid: str, keys: Dict[str, Path], tmp_path: Path,
) -> Dict[str, Any]:
    from _internal.nk_common.autonomous_queue import sign_l0_gate_payload
    from _internal.nk_common.report_signing import sign_report_payload
    from _internal.nk_common.session_grant_store import issue_session_grant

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
    from _internal.nk_common.oracle_lock import verify_governance_lock_hmac, verify_oracle_lock_manifest

    gov_p, ora_p = repo / "nk_tracking" / "governance_lock.json", repo / "nk_tracking" / "oracle_lock.json"
    gov_data = json.loads(gov_p.read_text(encoding="utf-8"))
    assert verify_governance_lock_hmac(gov_data, key_path=gov_key) == (True, "ok")
    assert verify_oracle_lock_manifest(gov_p, repo / "scripts")["passed"] is True
    assert verify_oracle_lock_manifest(ora_p, repo / "tests")["passed"] is True


@pytest.fixture
def _tier_c_9proofs_ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    from _internal.nk_common import autonomous_queue as aq, report_signing as rs, session_grant_store as sgs

    repo = tmp_path / "repo_l_tc9"
    (repo / ".staging" / "lanes" / "l_tc9" / "tests").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_tc9" / "tests" / "test_demo.py").write_text("def test_demo():\n    assert True\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "l_tc9" / ".agents").mkdir(parents=True)
    (repo / ".staging" / "lanes" / "l_tc9" / ".agents" / "AGENTS.md").write_text("# Tier C\n", encoding="utf-8")
    (repo / "nk_tracking" / "tensor_sessions" / "lanes").mkdir(parents=True, exist_ok=True)
    hooks_d = tmp_path / "hooks_l_tc9"
    hooks_d.mkdir(parents=True, exist_ok=True)
    keys = {k: tmp_path / f"l_tc9_{k}.key" for k in ("grant", "rep", "ts", "ct")}
    keys["ts"].write_bytes(b"tensor_secret_for_broker_fast_0123456789abcdef")
    for ev, val in (
        ("NK_PARALLEL_DIR", tmp_path / "par_l_tc9"),
        ("NK_HOOKS_TEMP_DIR", hooks_d),
        ("LOCALAPPDATA", tmp_path / "lapp_l_tc9"),
        ("NK_COMMIT_TRAIN_DIR", tmp_path / "ct_l_tc9"),
        ("NK_COMMIT_TRAIN_HMAC_KEY_PATH", keys["ct"]),
        ("NK_SESSION_GRANT_HMAC_KEY_PATH", keys["grant"]),
        ("NK_REPORT_SIGNING_HMAC_KEY_PATH", keys["rep"]),
        ("NK_TENSOR_RSI_HMAC_KEY_PATH", keys["ts"]),
    ):
        monkeypatch.setenv(ev, str(val))
    tpl_root, _ = _get_tier_c_scripts_template(include_hashes=False)
    shutil.copytree(tpl_root, repo / "scripts", copy_function=_fast_link_or_copy, dirs_exist_ok=True)
    register_lane(repo, "l_tc9", "cid_brk_1", base_repo_seq=0)
    (hooks_d / "l0_gate_cid_brk_1.json").write_text(
        json.dumps(aq.sign_l0_gate_payload({"brief_id": "IB-20261201-ABC001"}, repo_root=repo, conv_id="cid_brk_1", key_path=keys["grant"])),
        encoding="utf-8",
    )
    stg_sha = compute_staging_manifest_sha256(repo / ".staging" / "lanes" / "l_tc9", exclude_lanes=False)
    sgs.issue_session_grant(repo, "cid_brk_1", "a" * 64, "a" * 64, scope_prefixes=("tests/", ".agents/"), allowed_tier="TIER_ALL", max_promotions=5, key_path=keys["grant"], l0_brief_id="IB-20261201-ABC001")
    now = time.time()
    slot_body = {"session_id": "TS_TC9", "lane_id": "l_tc9", "conv_id": "cid_brk_1", "repo_hash12": repo_path_hash12(repo.resolve()), "accepted": True, "strict_verified": True, "issued_at": now - 1.0, "expires_at": now + 600.0, "staging_manifest_sha256": stg_sha}
    slot_body["hmac_sha256"] = hmac.new(keys["ts"].read_bytes(), canonical_json_bytes(slot_body), hashlib.sha256).hexdigest()
    (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "l_tc9.json").write_text(json.dumps(slot_body), encoding="utf-8")
    dast = rs.sign_report_payload("dast", {"status": "PASS", "passed": True, "dry_run": False, "f_holdout": 0, "profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}}, repo, stg_sha, key_path=keys["rep"])
    rsi = rs.sign_report_payload("rsi", {"passed": True, "dry_run": False, "g_hard": 1, "q_v2": 100.0, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL"}, repo, stg_sha, key_path=keys["rep"])
    return {"repo": repo, "keys": keys, "dast": dast, "rsi": rsi}


@pytest.mark.integration
def test_g1_somega_tier_c_9_proofs_dry_run_ok(_tier_c_9proofs_ctx: Dict[str, Any]) -> None:
    """[S-OMEGA] Copre TIER_C con grant TIER_ALL e tutte le 9 prove TokenBroker in dry_run."""
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker

    ctx = _tier_c_9proofs_ctx
    res = TokenBroker.evaluate_and_promote(ctx["repo"], "cid_brk_1", lane_id="l_tc9", dast_report=ctx["dast"], rsi_report=ctx["rsi"], dry_run=True, grant_key_path=ctx["keys"]["grant"], report_key_path=ctx["keys"]["rep"])
    assert (res["status"], res["tier"], res["exit_code"], res["reason"]) == ("OK", "TIER_C", 0, "dry_run_9_proofs_passed")


def _setup_tier_c_rollback_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> tuple[Path, Dict[str, Path]]:
    from _internal.nk_transcript_tools.oracle_and_grounding import _hash_target_files

    keys = _setup_g1_env(tmp_path, monkeypatch)
    keys["rep"], keys["grant"] = tmp_path / "keys" / f"{name}_rep.key", tmp_path / "keys" / f"{name}_gr.key"
    for k_name, b_val in (("gov", b"g"), ("rep", b"r"), ("grant", b"s")):
        keys[k_name].write_bytes(b_val * 32)
    for ev, val in (("NK_GOVERNANCE_NONCE_STORE_PATH", tmp_path / "keys" / f"{name}_nonces.json"), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", keys["rep"]), ("NK_SESSION_GRANT_HMAC_KEY_PATH", keys["grant"]), ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", keys["grant"]), ("NK_COMMAND_LEDGER_PATH", tmp_path / f"{name}_led.jsonl"), ("NK_ROLLBACK_SNAPSHOTS_DIR", tmp_path / f"{name}_snaps")):
        monkeypatch.setenv(ev, str(val))
    repo = _make_g1_repo(tmp_path, name)
    (repo / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "scripts" / "mod_a.py").write_text("MOD_A = 1\n", encoding="utf-8")
    (repo / "scripts" / "ast_repo_mapper.py").write_text("import mod_a\n", encoding="utf-8")
    (repo / "tests" / "test_a.py").write_text("def test_a() -> None:\n    assert 1 == 1\n", encoding="utf-8")
    olock_p = repo / "nk_tracking" / "oracle_lock.json"
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", scan_directory_lf_hashes(repo / "scripts"), sign_hmac=True, hmac_key_path=keys["gov"])
    write_oracle_lock_manifest(olock_p, repo / "tests", _hash_target_files(repo / "tests", exclude_paths={olock_p.resolve()}))
    return repo, keys


@pytest.mark.integration
def test_g1_somega_tier_c_post_swap_canary_auto_rollback_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA] E2E reale POST_SWAP_CANARY_AUTO_ROLLBACK: ripristina file produzione e lock co-swappati senza drift."""
    from _internal.win32_2pc_engine import promoter as w2_prom

    repo, keys = _setup_tier_c_rollback_repo(tmp_path, monkeypatch, "tc_rb_e2e")
    ctx = _stage_and_sign_tier_c_lane(repo, "lane_tc_rb", "cid_tc_rb", keys, tmp_path)
    eph = gov_auth.mint_bound_ephemeral_token("TierC Canary Rollback", "cid_tc_rb", ctx["stg_sha"], key_path=keys["gov"], tier="TIER_C")

    def _fail_canary(*_a: Any, **_k: Any) -> None:
        raise TwoPhaseCommitError("canary_fail")

    monkeypatch.setattr(w2_prom, "run_post_swap_live_canary", _fail_canary)
    monkeypatch.setattr(w2_prom, "run_golden_core_preswap_canary", lambda *_a, **_k: None)
    with pytest.raises(TwoPhaseCommitError, match="POST_SWAP_CANARY_AUTO_ROLLBACK"):
        w2_prom.promote_staging_to_production(
            repo_root=repo, lane_id="lane_tc_rb", milestone="TC-RB", post_commit_consolidate=True,
            attested_tier_c=True, broker_conv_id="cid_tc_rb", governance_override_reason="TierC Canary Rollback",
            governance_token=eph, sandbox_report=ctx["dast"], commit_train_key_path=keys["ct"],
        )
    assert ((repo / "scripts" / "mod_a.py").read_text(encoding="utf-8"), "assert 1 == 1" in (repo / "tests" / "test_a.py").read_text(encoding="utf-8")) == ("MOD_A = 1\n", True)
    _assert_locks_zero_drift(repo, keys["gov"])


def _raise_err_w0b(exc: BaseException) -> Any:
    raise exc


def _has_git_env_prefix(env: Dict[str, str]) -> bool:
    return any(k.startswith("GIT_") for k in env)


@pytest.mark.integration
def test_c080_p1_02_coswap_continuous_mutex_and_seqlock_try_finally(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-080][P1-02] Verifica mutex continui nel co-swap e try/finally su _safe_reset_seqlock su eccezione rollback."""
    from _internal.nk_common import commit_train_store as cts, oracle_lock as ol
    from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
    from _internal.nk_common.win32_mutex import get_named_mutex_name
    from _internal.win32_2pc_engine import lock_refreeze as w2_lr, promoter as w2_prom
    from _internal.win32_2pc_engine.engine import TwoPhaseCommitEngine

    repo = tmp_path / "repo_p102"
    (repo / "tests").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / "tests" / "test_x.py").write_text("assert 1 == 1\n", encoding="utf-8")
    ol_path = repo / "nk_tracking" / "oracle_lock.json"
    ol.write_oracle_lock_manifest(ol_path, repo / "tests", ol.scan_directory_lf_hashes(repo / "tests"))

    ct_key = tmp_path / "ct_p102.key"
    cts.ensure_commit_train_hmac_key(ct_key)
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "ct_p102_dir"))
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(ct_key))
    cts.set_commit_train_seqlock(repo, writing=True, key_path=ct_key)

    monkeypatch.setattr(w2_prom, "run_post_swap_live_canary", lambda *_a, **_k: _raise_err_w0b(TwoPhaseCommitError("boom_canary")))
    with pytest.raises(RuntimeError, match="rollback_failed"):
        w2_prom._run_post_swap_canary_or_rollback(
            repo, attested_tier_c=True,
            rollback_cb=lambda: _raise_err_w0b(RuntimeError("rollback_failed")),
            commit_train_key_path=ct_key,
        )
    head_after_rb = cts.read_commit_train_head(repo, verify_hmac=True, key_path=ct_key)
    assert head_after_rb["seqlock_writing"] is False
    assert int(head_after_rb["seqlock_seq"]) % 2 == 0

    expected_mutex = get_named_mutex_name((repo / "tests").resolve(), "Local\\NK_OracleLock", chars=12)
    entered: List[str] = []
    exited: List[str] = []
    rb_active: List[bool] = []

    class _TrackingMutex(FailClosedNamedMutex):
        def __enter__(self) -> "_TrackingMutex":
            entered.append(self.mutex_name)
            return super().__enter__()  # type: ignore[return-value]

        def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
            exited.append(self.mutex_name)
            super().__exit__(exc_type, exc_val, exc_tb)

    monkeypatch.setattr(w2_lr, "FailClosedNamedMutex", _TrackingMutex)
    engine = TwoPhaseCommitEngine()
    monkeypatch.setattr(engine, "atomic_write", lambda *_a, **_k: _raise_err_w0b(OSError("disk_fail")))
    with pytest.raises(TwoPhaseCommitError, match="Lock co-swap aborted"):
        w2_prom._apply_lock_co_swaps(engine, repo, [("oracle_lock.json", "nk_tracking/oracle_lock.json", ol_path, b"{}", "0" * 64)], lambda: rb_active.append(expected_mutex in entered and expected_mutex not in exited))
    assert rb_active == [True]
    assert exited == [expected_mutex]


def _setup_mcp_startup_repo_w0b(tmp_path: Path, key_p: Path, mcp_mod: Any) -> Path:
    from _internal.nk_common import oracle_lock as ol

    mcp_repo = tmp_path / "mcp_startup_repo"
    (mcp_repo / "nk_tracking").mkdir(parents=True)
    hashes: Dict[str, str] = {}
    for rel in (*mcp_mod._REQUIRED_LOCK_FILES, *mcp_mod._TRANSITIVE_LOCK_FILES):
        dst_f = mcp_repo / "scripts" / rel
        dst_f.parent.mkdir(parents=True, exist_ok=True)
        _fast_link_or_copy(str(WORKSPACE_ROOT / "scripts" / rel), str(dst_f))
        hashes[rel] = ol.compute_lf_sha256(dst_f)
    ol.write_oracle_lock_manifest(mcp_repo / "nk_tracking" / "governance_lock.json", mcp_repo / "scripts", hashes, sign_hmac=True, hmac_key_path=key_p)
    return mcp_repo


@pytest.mark.integration
def test_c080_p1_03_hmac_fail_closed_redline_mcp_and_dast_strict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-080][P1-03] Verifica HMAC strict fail-closed, TIER_REDLINE, transitive lock MCP e campi DAST."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_sovereign_mcp import broker_proofs as bp
    from _internal.win32_2pc_engine import tier_classifier as tc

    key_p = tmp_path / "gov_hmac.key"
    ol.ensure_governance_lock_hmac_key(key_p)
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(key_p))
    tgt = tmp_path / "scripts_t"
    tgt.mkdir()
    (tgt / "m.py").write_text("X = 1\n", encoding="utf-8")
    fmap = ol.scan_directory_lf_hashes(tgt)
    unsigned_lk = tmp_path / "nk_tracking" / "governance_lock.json"
    unsigned_lk.parent.mkdir(parents=True)
    ol.write_oracle_lock_manifest(unsigned_lk, tgt, fmap, sign_hmac=False)
    hmac_got = (ol.verify_governance_lock_hmac({"files": fmap}, require_hmac=True), ol.verify_governance_lock_hmac({"files": fmap}, key_p), ol.verify_governance_lock_hmac({"files": fmap, "hmac_required": True}), ol.verify_oracle_lock_manifest(unsigned_lk, tgt, require_hmac=True))
    assert hmac_got[:3] == ((False, "missing_hmac"), (False, "missing_hmac"), (False, "missing_hmac"))
    assert hmac_got[3]["passed"] is False
    assert "governance_lock_hmac:missing_hmac" in hmac_got[3]["mismatches"]

    cls_rl = tc.classify_staging_tier(tmp_path, ["nk_tracking/commit_train/head.json", "nk_tracking/tensor_sessions/lanes/l1.json"])
    rl_got = ("nk_tracking/commit_train/" in tc.TIER_REDLINE_PREFIXES, "nk_tracking/tensor_sessions/" in tc.TIER_REDLINE_PREFIXES, cls_rl["effective_tier"], cls_rl["broker_eligible"], len(cls_rl["tier_redline_paths"]))
    assert rl_got == (True, True, "TIER_REDLINE", False, 2)
    cls_git = tc.classify_staging_tier(tmp_path, [".git/config", "sub/.git/HEAD", "canary_v1.json", ".git"])
    assert (cls_git["effective_tier"], cls_git["broker_eligible"], set(cls_git["tier_redline_paths"])) == ("TIER_REDLINE", False, {".git/config", "sub/.git/HEAD", "canary_v1.json", ".git"})

    mcp_mod = load_nk_script_module("nk_sovereign_mcp")
    assert {"_internal/win32_2pc_engine/canary_preswap.py", "_internal/win32_2pc_engine/lock_refreeze.py", "_internal/nk_common/nvme_mirror_helpers.py", "_internal/nk_common/nvme_base_cache.py", "_internal/nk_transcript_tools/oracle_and_grounding.py", "_internal/nk_transcript_tools/constants.py"}.issubset(set(mcp_mod._TRANSITIVE_LOCK_FILES))
    mcp_repo = _setup_mcp_startup_repo_w0b(tmp_path, key_p, mcp_mod)
    gov_p = mcp_repo / "nk_tracking" / "governance_lock.json"
    orig_txt = gov_p.read_text(encoding="utf-8")
    signed_data = json.loads(orig_txt)
    stripped_data = dict(signed_data)
    stripped_data.pop("hmac_sha256", None)
    gov_p.write_text(json.dumps(stripped_data), encoding="utf-8")
    res_strip = ol.verify_oracle_lock_manifest(gov_p, mcp_repo / "scripts")
    assert (signed_data.get("hmac_required"), res_strip["passed"], "governance_lock_hmac:missing_hmac" in res_strip["mismatches"]) == (True, False, True)
    with pytest.raises(RuntimeError, match="hmac_sha256 assente"):
        mcp_mod._load_gov_lock_files(mcp_repo)
    gov_p.write_text(orig_txt, encoding="utf-8")

    proc_mcp = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(mcp_repo / "scripts" / "nk_sovereign_mcp.py"), "--repo-root", str(mcp_repo)], input="", capture_output=True, text=True, encoding="utf-8", timeout=15)
    tamper_cp = mcp_repo / "scripts" / "_internal" / "win32_2pc_engine" / "canary_preswap.py"
    tamper_cp.unlink()
    tamper_cp.write_text("# tampered\n", encoding="utf-8")
    proc_tamper = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", str(mcp_repo / "scripts" / "nk_sovereign_mcp.py"), "--repo-root", str(mcp_repo)], input="", capture_output=True, text=True, encoding="utf-8", timeout=15)
    mcp_got = (proc_mcp.returncode, proc_tamper.returncode, "canary_preswap.py" in proc_tamper.stderr)
    assert mcp_got == (0, 1, True)

    base_d: Dict[str, Any] = {"status": "PASS", "passed": True, "dry_run": False, "is_dry_run": False, "f_holdout": 0, "profile": "evaluator", "sandbox_cleaned": True, "holdout_passed": True, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True, "violations": 0}, "pytest": {"executed": True, "passed": True}}
    dast_got = (bp._validate_dast_claims(base_d), "dry-run" in str(bp._validate_dast_claims({**base_d, "ast_guard": {"executed": True, "passed": True, "dry_run": True}})), "dry-run" in str(bp._validate_dast_claims({**base_d, "holdout_verification": {"executed": True, "passed": True, "is_dry_run": True}})), "sotto-report ast_guard" in str(bp._validate_dast_claims({**base_d, "ast_guard": {"executed": True}})), "sotto-report pytest" in str(bp._validate_dast_claims({**base_d, "pytest": {}})), "sandbox_cleaned" in str(bp._validate_dast_claims({**base_d, "sandbox_cleaned": False})), "exit_code" in str(bp._validate_dast_claims({**base_d, "exit_code": 1})))
    assert dast_got == (None, True, True, True, True, True, True)


def _setup_git_push_repo_w0b(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Path, Path]:
    from _internal.nk_common import oracle_lock as ol, session_grant_store as sgs

    repo = tmp_path / "repo_gp"
    for d in ("scripts", "tests", "nk_tracking/oracle_holdout", "nk_genome/configs/tensor_rsi"):
        (repo / d).mkdir(parents=True)
    (repo / "scripts" / "s.py").write_text("A = 1\n", encoding="utf-8")
    (repo / "tests" / "test_s.py").write_text("assert True\n", encoding="utf-8")
    (repo / "nk_tracking" / "oracle_holdout" / "h.json").write_text("{}\n", encoding="utf-8")
    (repo / "nk_genome" / "configs" / "tensor_rsi" / "c.json").write_text("{}\n", encoding="utf-8")

    gov_k, grant_k, rep_k, led_p = tmp_path / "gp_gov.key", tmp_path / "gp_grant.key", tmp_path / "gp_rep.key", tmp_path / "gp_push_ledger.json"
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(gov_k))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(grant_k))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(rep_k))
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "gp_cmd_led.jsonl"))
    monkeypatch.setenv("NK_GIT_PUSH_LEDGER_PATH", str(led_p))

    ol.ensure_governance_lock_hmac_key(gov_k)
    ol.write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", ol.scan_directory_lf_hashes(repo / "scripts"), sign_hmac=True, hmac_key_path=gov_k)
    ol.write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock.json", repo / "tests", ol.scan_directory_lf_hashes(repo / "tests"))
    ol.write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock_holdout.json", repo / "nk_tracking" / "oracle_holdout", ol.scan_directory_lf_hashes(repo / "nk_tracking" / "oracle_holdout"))
    ol.write_oracle_lock_manifest(repo / "nk_tracking" / "tensor_rsi_lock.json", repo / "nk_genome" / "configs" / "tensor_rsi", ol.scan_directory_lf_hashes(repo / "nk_genome" / "configs" / "tensor_rsi"))
    sgs.issue_session_grant(repo, "cid_gp_w0b", "a" * 64, "b" * 64, key_path=grant_k)
    return repo, led_p


@pytest.mark.integration
def test_c080_p1_04_git_push_hardening_locks_preregister_tags_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-080][P1-04] Verifica 4-lock fail-closed, pre-registrazione breaker, blocco force+--tags e allowlist env."""
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_sovereign_mcp import git_push_ops as gpo

    monkeypatch.setenv("GIT_SSH_COMMAND", "evil_cmd")
    monkeypatch.setenv("GIT_EXEC_PATH", "/evil")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'core.sshCommand=evil'")
    monkeypatch.setenv("NK_EXTRA_INJECT", "bad")
    clean_env = gpo._build_git_env()
    assert not _has_git_env_prefix(clean_env)
    assert "NK_EXTRA_INJECT" not in clean_env

    repo, led_p = _setup_git_push_repo_w0b(tmp_path, monkeypatch)
    res_ft = gpo.execute_nk_git_push({"branch": "feat/ok", "force": True, "push_tags": True}, repo, "cid_gp_w0b")
    assert (res_ft["status"], res_ft["reason"]) == ("DENIED", "GIT_PUSH_FORCE_WITH_TAGS_DENIED")

    assert gpo._verify_push_locks(repo) is None
    (repo / "nk_genome" / "configs" / "tensor_rsi" / "c.json").write_text('{"tampered":true}\n', encoding="utf-8")
    assert gpo._verify_push_locks(repo) == "GIT_PUSH_LOCK_DRIFT_DENIED"
    ol.write_oracle_lock_manifest(repo / "nk_tracking" / "tensor_rsi_lock.json", repo / "nk_genome" / "configs" / "tensor_rsi", ol.scan_directory_lf_hashes(repo / "nk_genome" / "configs" / "tensor_rsi"))
    (repo / "nk_tracking" / "oracle_lock_holdout.json").unlink()
    assert gpo._verify_push_locks(repo) == "GIT_PUSH_LOCK_DRIFT_DENIED"
    ol.write_oracle_lock_manifest(repo / "nk_tracking" / "oracle_lock_holdout.json", repo / "nk_tracking" / "oracle_holdout", ol.scan_directory_lf_hashes(repo / "nk_tracking" / "oracle_holdout"))
    assert gpo._verify_push_locks(repo) is None

    seen_ledger: List[int] = []

    def _fake_exec_push(cmd: List[str], _cwd: str, env: Dict[str, str], *_a: Any) -> Tuple[int, bool, str, str]:
        assert not _has_git_env_prefix(env)
        if led_p.is_file():
            seen_ledger.append(len(json.loads(led_p.read_text(encoding="utf-8"))["pushes"]))
        return 1, False, "", "remote rejected"

    monkeypatch.setattr(gpo, "exec_in_win32_job", _fake_exec_push)
    for _ in range(3):
        assert gpo.execute_nk_git_push({"branch": "feat/ok"}, repo, "cid_gp_w0b")["status"] == "ERROR"
    assert seen_ledger == [1, 2, 3]
    r_tripped = gpo.execute_nk_git_push({"branch": "feat/ok"}, repo, "cid_gp_w0b")
    assert (r_tripped["status"], r_tripped["reason"]) == ("DENIED", "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED")

    empty_repo = tmp_path / "gp_empty_lock"
    for d in ("nk_tracking", "scripts", "tests", "nk_tracking/oracle_holdout", "nk_genome/configs/tensor_rsi"):
        (empty_repo / d).mkdir(parents=True, exist_ok=True)
    lk_pre = gpo._verify_push_locks(empty_repo)
    (empty_repo / "scripts" / "untracked.py").write_text("X = 1\n", encoding="utf-8")
    now_ts = 10000.0
    got_gp = (
        lk_pre, gpo._verify_push_locks(empty_repo),
        gpo._is_breaker_tripped([{"ts": now_ts - 10.0}] * 3, now_ts),
        gpo._is_breaker_tripped([{"ts": now_ts - 10.0}, {"ts": now_ts - 20.0}], now_ts),
        gpo._is_breaker_tripped([{"ts": now_ts - 200.0}] * 10, now_ts),
        gpo._is_breaker_tripped([{"ts": now_ts - 4000.0}] * 15, now_ts),
    )
    assert got_gp == (None, "GIT_PUSH_LOCK_DRIFT_DENIED", True, False, True, False)
