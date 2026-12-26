# -*- coding: utf-8 -*-
"""Zero-Mock branch tests for DAG SCC cuts, governance tokens, night queue, and grants."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import time
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

pytestmark = pytest.mark.fast


def _create_dir_reparse(link_path: Path, target_dir: Path) -> bool:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
        return True
    link_path.symlink_to(target_dir, target_is_directory=True)
    return True


def _remove_dir_reparse(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


def _write_signed_orch_tree(
    hooks_dir: Path, repo_root: Path, key_bytes: bytes, state: dict[str, object]
) -> Path:
    from _internal.nk_common.io import canonical_json_bytes
    from _internal.nk_common.nvme_storage_guards import repo_path_hash12

    repo_h12 = repo_path_hash12(repo_root.resolve())
    payload = {"repo_hash12": repo_h12, **state}
    sig = hmac.new(key_bytes, b"nk-orch-tree-v1:" + canonical_json_bytes(payload), hashlib.sha256)
    hooks_dir.mkdir(parents=True, exist_ok=True)
    path = hooks_dir / f"orch_tree_{repo_h12}.json"
    path.write_text(json.dumps({**state, "hmac_sha256": sig.hexdigest()}), encoding="utf-8")
    return path


def _setup_orch_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, bytes, dict[str, object]]:
    repo = tmp_path / "repo_orch"
    repo.mkdir()
    hooks_dir = tmp_path / "hooks"
    key_p = tmp_path / "session_grant_hmac.key"
    key_bytes = b"orch-tree-reader-secret-key-0123456789"
    key_p.write_bytes(key_bytes)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("NK_ORCH_TREE_TTL_SEC", "60")
    state: dict[str, object] = {
        "active_mode": "R4_TEAMWORK",
        "owner_cid": "owner_1",
        "teamwork_cid": "child_1",
        "active_swarm_workers": 0,
        "updated_at": time.time(),
    }
    return repo, hooks_dir, key_bytes, state


def test_orch_tree_reader_valid_teamwork_and_cid_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify valid R4_TEAMWORK parent binding and strict CID rejection."""
    from _internal.nk_common import orch_tree_reader as otr

    repo, hooks_dir, key_bytes, valid_state = _setup_orch_env(tmp_path, monkeypatch)
    assert otr.load_orch_tree_state(repo)["active_mode"] == "NONE"
    assert otr.is_verified_teamwork_parent(repo, "child_1", "owner_1") is False

    _write_signed_orch_tree(hooks_dir, repo, key_bytes, valid_state)
    assert otr.load_orch_tree_state(repo)["active_mode"] == "R4_TEAMWORK"
    assert otr.is_verified_teamwork_parent(repo, "child_1", "owner_1") is True
    bad_pairs = (
        ("child_2", "owner_1"),
        ("child_1", "owner_2"),
        ("owner_1", "owner_1"),
        ("default_cid", "owner_1"),
        ("bad/cid", "owner_1"),
    )
    assert [otr.is_verified_teamwork_parent(repo, c, o) for c, o in bad_pairs] == [False] * 5


def test_orch_tree_reader_expiry_wrong_mode_and_tamper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify TTL expiry, non-teamwork mode, tampered HMAC, and corrupt JSON fail closed."""
    from _internal.nk_common import orch_tree_reader as otr

    repo, hooks_dir, key_bytes, valid_state = _setup_orch_env(tmp_path, monkeypatch)
    now_ts = float(valid_state["updated_at"])  # type: ignore[arg-type]
    assert otr.is_orch_tree_expired(valid_state, now=now_ts + 10, ttl_sec=60.0) is False
    assert otr.is_orch_tree_expired(valid_state, now=now_ts + 120, ttl_sec=60.0) is True
    assert otr.is_orch_tree_expired({"active_mode": "NONE", "updated_at": 0.0}) is False

    _write_signed_orch_tree(hooks_dir, repo, key_bytes, {**valid_state, "updated_at": now_ts - 999})
    assert otr.load_orch_tree_state(repo)["active_mode"] == "NONE"

    _write_signed_orch_tree(hooks_dir, repo, key_bytes, {**valid_state, "active_mode": "R3_SWARM"})
    assert otr.is_verified_teamwork_parent(repo, "child_1", "owner_1") is False

    state_path = _write_signed_orch_tree(hooks_dir, repo, key_bytes, valid_state)
    tampered = json.loads(state_path.read_text(encoding="utf-8"))
    tampered["teamwork_cid"] = "evil_child"
    state_path.write_text(json.dumps(tampered), encoding="utf-8")
    assert otr.load_orch_tree_state(repo)["active_mode"] == "NONE"

    state_path.write_text("{corrupt", encoding="utf-8")
    assert otr.load_orch_tree_state(repo)["active_mode"] == "NONE"

    monkeypatch.setenv("NK_ORCH_TREE_TTL_SEC", "invalid_num")
    assert otr._resolve_orch_ttl_sec() == 1800.0


def test_resolve_frontend_dir_precedence_and_callers(tmp_path: Path) -> None:
    """Verify resolve_frontend_dir precedence across nk_project.json, root, subdirs, and apps."""
    from _internal.ast_guard_validator import npm_audit_runner, polyglot_adapters
    from _internal.dast_sandbox_runner import project_profile
    from _internal.nk_common import project_layout

    assert project_profile.resolve_frontend_dir is project_layout.resolve_frontend_dir
    apps_proj = tmp_path / "apps_proj"
    for name in ("zeta", "alpha"):
        (apps_proj / "apps" / name).mkdir(parents=True)
        (apps_proj / "apps" / name / "package.json").write_text("{}", encoding="utf-8")
    assert project_layout.resolve_frontend_dir(apps_proj) == apps_proj / "apps" / "alpha"

    proj = tmp_path / "fe_proj"
    for sub in ("client", "web", "frontend"):
        (proj / sub).mkdir(parents=True)
        (proj / sub / "package.json").write_text("{}", encoding="utf-8")
        assert project_layout.resolve_frontend_dir(proj) == proj / sub
    assert npm_audit_runner._resolve_fe_dir_safe(proj) == proj / "frontend"
    assert polyglot_adapters._resolve_fe_dir_opt(proj) == proj / "frontend"

    (proj / "package.json").write_text("{}", encoding="utf-8")
    assert project_layout.resolve_frontend_dir(proj) == proj

    (proj / "custom" / "ui").mkdir(parents=True)
    (proj / "custom" / "ui" / "package.json").write_text("{}", encoding="utf-8")
    (proj / "nk_project.json").write_text(
        json.dumps({"frontend_dir": "custom/ui"}), encoding="utf-8"
    )
    assert project_layout.resolve_frontend_dir(proj) == proj / "custom" / "ui"


def test_resolve_frontend_dir_rejects_traversal_and_reparse(tmp_path: Path) -> None:
    """Verify resolve_frontend_dir rejects missing dirs, path traversal, and reparse junctions."""
    from _internal.nk_common import project_layout

    outside = tmp_path / "outside_fe"
    outside.mkdir()
    (outside / "package.json").write_text("{}", encoding="utf-8")
    assert project_layout.resolve_frontend_dir(tmp_path / "missing_proj") is None
    for idx, bad_val in enumerate(("../outside_fe", str(outside), "/abs/path", "missing_dir")):
        cfg_proj = tmp_path / f"bad_cfg_{idx}"
        cfg_proj.mkdir()
        (cfg_proj / "nk_project.json").write_text(
            json.dumps({"frontend_dir": bad_val}), encoding="utf-8"
        )
        assert project_layout.resolve_frontend_dir(cfg_proj) is None
    dot_proj = tmp_path / "dot_fe"
    dot_proj.mkdir()
    (dot_proj / "package.json").write_text("{}", encoding="utf-8")
    (dot_proj / "nk_project.json").write_text(json.dumps({"frontend_dir": "."}), encoding="utf-8")
    assert project_layout.resolve_frontend_dir(dot_proj) == dot_proj
    rep_proj = tmp_path / "rep_proj"
    rep_proj.mkdir()
    link_fe = rep_proj / "frontend"
    assert _create_dir_reparse(link_fe, outside) is True
    try:
        assert project_layout.resolve_frontend_dir(rep_proj) is None
    finally:
        _remove_dir_reparse(link_fe)


def _setup_gov_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    ex06 = tmp_path / "ex06_gov"
    ex06.mkdir()
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06))
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_STORE_PATH", str(tmp_path / "nonces.json"))
    return hashlib.sha256(b"manifest-payload").hexdigest()


def test_governance_token_v1_v2_and_qbm_integration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify v1/v2 tokens, TwoPhaseCommitError inheritance, and QBM ratchet-down auth."""
    from _internal.nk_common import governance_token as gt
    from _internal.quality_baseline_manager import ratchet_core as rc
    from _internal.win32_2pc_engine import governance_auth as ga
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError

    m_sha = _setup_gov_env(tmp_path, monkeypatch)
    assert issubclass(TwoPhaseCommitError, gt.GovernanceTokenError)
    assert gt.ensure_governance_hmac_key(repo_root=tmp_path).is_file()

    v1_tok = gt.mint_governance_token("Valid v1 reason", token_version="v1", repo_root=tmp_path)
    assert (
        gt.verify_governance_token(v1_tok, "Valid v1 reason", repo_root=tmp_path)["version"] == "v1"
    )
    with pytest.raises(gt.GovernanceTokenError):
        gt.authorize_governance_override(
            "Valid v1 reason", v1_tok, "scripts/a.py", repo_root=tmp_path
        )

    v2_tok = gt.mint_governance_token(
        "Valid v2 reason", token_version="v2", staging_manifest_sha256=m_sha, repo_root=tmp_path
    )
    auth_v2 = gt.authorize_governance_override(
        "Valid v2 reason",
        v2_tok,
        "scripts/a.py",
        staging_manifest_sha256=m_sha,
        repo_root=tmp_path,
        consume_nonce=False,
    )
    assert auth_v2["valid"] is True
    with pytest.raises(TwoPhaseCommitError):
        ga.verify_governance_token(
            v2_tok, "Valid v2 reason", staging_manifest_sha256="0" * 64, repo_root=tmp_path
        )

    bl_path = str(tmp_path / "nk_tracking" / "quality_baseline.json")
    qbm_tok = gt.mint_governance_token("QBM ratchet reason", token_version="v2", repo_root=tmp_path)
    assert (
        rc._authorize_ratchet_down_governance(
            True, "QBM ratchet reason", qbm_tok, True, consume_nonce=False, baseline_path=bl_path
        )
        is None
    )
    bad = rc._authorize_ratchet_down_governance(
        True, "QBM ratchet reason", "v2:1:aa:00", True, baseline_path=bl_path
    )
    assert bad is not None and bad["status"] == "REJECTED"


def test_governance_token_v2_bound_skew_and_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify v2-bound TIER_B/TIER_C tokens, future skew rejection, kwargs check, and 2PC audit."""
    from _internal.nk_common import governance_token as gt
    from _internal.win32_2pc_engine import governance_auth as ga

    m_sha = _setup_gov_env(tmp_path, monkeypatch)
    auth = gt.authorize_governance_override
    b_tok = gt.mint_bound_ephemeral_token(
        "Broker tier B reason", "cid_1", m_sha, ttl_sec=30, tier="TIER_B", repo_root=tmp_path
    )
    c_tok = gt.mint_bound_ephemeral_token(
        "Broker tier C reason", "cid_1", m_sha, ttl_sec=30, tier="TIER_C", repo_root=tmp_path
    )
    b_kw = {"staging_manifest_sha256": m_sha, "repo_root": tmp_path, "conv_id": "cid_1"}
    with pytest.raises(gt.GovernanceTokenError):
        gt.verify_governance_token(b_tok, "Broker tier B reason", repo_root=tmp_path)
    with pytest.raises(gt.GovernanceTokenError):
        auth("Broker tier B reason", b_tok, "scripts/a.py", allow_bound_ephemeral=False, **b_kw)
    res_b = auth(
        "Broker tier B reason",
        b_tok,
        "scripts/a.py",
        allow_bound_ephemeral=True,
        expected_tier="TIER_B",
        **b_kw,
    )
    assert res_b["tier"] == "TIER_B"
    res_c = ga.verify_bound_ephemeral_token(
        c_tok, "Broker tier C reason", expected_tier="TIER_C", **b_kw
    )
    assert res_c["tier"] == "TIER_C"

    fut = gt.mint_governance_token(
        "Future tok", ts=int(time.time()) + 120, token_version="v2", repo_root=tmp_path
    )
    with pytest.raises(gt.GovernanceTokenError):
        gt.verify_governance_token(fut, "Future tok", repo_root=tmp_path)
    with pytest.raises(TypeError):
        gt.mint_bound_ephemeral_token("Bad kw", "cid_1", m_sha, repo_root=tmp_path, bad_kw=1)

    ga.record_session_anchor_commit(tmp_path, "M1", [{"relative_path": "scripts/a.py"}])
    audit = ga.record_governance_override_audit(
        tmp_path, "M1", "Valid audit reason", ["scripts/a.py"]
    )
    assert len(audit["audit_sha256"]) == 64


def test_governance_nonce_store_replay_and_deferred_flush(tmp_path: Path) -> None:
    """Verify immediate replay rejection and Goldilocks deferred batch nonce flush."""
    from _internal.nk_common import governance_nonce_store as gns

    store_p, now_i, vc = (
        tmp_path / "gov_nonces.json",
        int(time.time()),
        gns.verify_or_consume_governance_nonce,
    )
    assert vc("aa11", now_i, 60) is True
    assert vc("aa11", now_i, 60, check_replay=True, consume=True, store_path=store_p) is True
    with pytest.raises(gns.GovernanceTokenError, match="Replay"):
        vc("aa11", now_i, 60, check_replay=True, store_path=store_p)

    with gns.governance_batch_nonce_scope(enforce=True, defer_commit=True):
        assert gns.is_nonce_replay_enforced(token_version="v1") is True
        vc("bb22", now_i, 60, check_replay=True, consume=True, store_path=store_p)
        vc("bb22", now_i, 60, check_replay=True, consume=True, store_path=store_p)
        assert "bb22" not in json.loads(store_p.read_text(encoding="utf-8"))
        assert gns.flush_pending_batch_nonces() == 1
        assert gns.flush_pending_batch_nonces() == 0

    with pytest.raises(gns.GovernanceTokenError, match="Replay"):
        vc("bb22", now_i, 60, check_replay=True, store_path=store_p)


def test_governance_nonce_store_conflict_prune_and_corrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify deferred flush replay race, expired pruning, NaN/corrupt JSON, and env enforce."""
    from _internal.nk_common import governance_nonce_store as gns

    store_p = tmp_path / "gov_nonces_corrupt.json"
    now_i = int(time.time())
    with gns.governance_batch_nonce_scope(enforce=True, defer_commit=True):
        gns.verify_or_consume_governance_nonce(
            "cc33", now_i, 60, check_replay=True, consume=True, store_path=store_p
        )
        store_p.write_text(json.dumps({"cc33": now_i + 600}), encoding="utf-8")
        with pytest.raises(gns.GovernanceTokenError, match="Replay"):
            gns.flush_pending_batch_nonces()

    store_p.write_text(json.dumps({"old_nonce": now_i - 50}), encoding="utf-8")
    gns.verify_or_consume_governance_nonce(
        "dd44", now_i, 60, check_replay=True, consume=True, store_path=store_p
    )
    assert "old_nonce" not in json.loads(store_p.read_text(encoding="utf-8"))

    for bad_content in ('{"n": NaN}', '{"n": true}', '["not_a_dict"]', "{corrupt"):
        store_p.write_text(bad_content, encoding="utf-8")
        with pytest.raises(gns.GovernanceTokenError):
            gns.verify_or_consume_governance_nonce(
                "ee55", now_i, 60, check_replay=True, store_path=store_p
            )

    with pytest.raises(gns.GovernanceTokenError):
        gns.verify_or_consume_governance_nonce("", now_i, 60, check_replay=True, store_path=store_p)
    monkeypatch.setenv("NK_GOVERNANCE_NONCE_ENFORCE", "1")
    assert gns.is_nonce_replay_enforced(token_version="v1") is True


def _setup_queue_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    repo = tmp_path / "repo_q"
    repo.mkdir()
    q_file = tmp_path / "queue_dir" / "active_queue.json"
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(q_file))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(tmp_path / "q_hmac.key"))
    return repo, q_file


def test_night_queue_v2_advance_pause_resume_and_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify V2 queue save/load, retry/fail/complete, pause/resume variants, and archive."""
    from _internal.nk_common import night_queue_store as nq
    from _internal.nk_common import oracle_lock as ol

    repo, q_file = _setup_queue_env(tmp_path, monkeypatch)
    assert nq.read_queue_status(repo) == {"available": False, "status": "IDLE"}
    assert (nq.flush_queue_sync(repo), ol.save_queue_state is nq.save_queue_state) == (False, True)

    st = nq.save_queue_state(
        repo,
        {
            "schema_version": "v2",
            "queue_id": "q_night_1",
            "conv_id": "cid_q1",
            "status": "RUNNING",
            "mode": "AUTO",
            "branch": "night/w4_test",
            "max_promotions": 2,
            "worker_cids": {"w1": {"status": "ok"}, "w2": "cid_w2"},
            "jobs": [
                {"job_id": "j1", "lane_id": "lane_1"},
                {"job_id": "j2", "lane_id": "lane_2"},
                {"job_id": "j3", "lane_id": "lane_3"},
            ],
        },
    )
    assert st["pending_lanes"] == ["lane_1", "lane_2", "lane_3"]
    assert (nq.load_queue_state(repo, conv_id="wrong_cid"), nq.flush_queue_sync(repo)) == (
        None,
        True,
    )

    r1 = nq.advance_queue_lane(repo, "lane_1", outcome="retry", max_retries=1)
    r2 = nq.advance_queue_lane(repo, "lane_1", outcome="failed", max_retries=1)
    assert ("lane_1" in r1["pending_lanes"], r2["jobs"][0]["status"]) == (True, "FAILED")

    statuses = (
        nq.pause_queue_tier_c(repo)["status"],
        nq.resume_queue_tier_c(repo, lane_id="lane_2", skip_lane=True)["jobs"][1]["status"],
        nq.pause_queue_compact(repo)["status"],
        nq.resume_queue_compact(repo)["status"],
        nq.pause_queue_ls_unreachable(repo)["status"],
        nq.resume_queue(repo)["status"],
    )
    assert statuses == (
        "PAUSED_TIER_C",
        "SKIPPED",
        "PAUSED_COMPACT",
        "RUNNING",
        "PAUSED_LS_UNREACHABLE",
        "RUNNING",
    )

    done = nq.advance_queue_lane(repo, "lane_3", outcome="completed", increment_promotion=True)
    arch = nq.archive_queue_state(repo)
    assert done["used_promotions"] == 1
    assert arch is not None and arch.is_file() and not q_file.exists()


def test_night_queue_stop_sentinel_tamper_and_schema_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify stop sentinel, HMAC tamper, non-terminal archive guard, and schema errors."""
    from _internal.nk_common import night_queue_schema as nqs
    from _internal.nk_common import night_queue_store as nq

    repo, q_file = _setup_queue_env(tmp_path, monkeypatch)
    assert nq.archive_queue_state(repo) is None
    nq.save_queue_state(
        repo,
        {
            "schema_version": "v1",
            "queue_id": "q_stop",
            "conv_id": "cid_s",
            "status": "RUNNING",
            "pending_lanes": ["l1"],
            "max_promotions": 1,
        },
    )
    with pytest.raises(ValueError, match="non terminale"):
        nq.archive_queue_state(repo)
    assert nq.stop_queue(repo, reason="manual_stop")["status"] == "STOPPED"
    assert nq.is_stop_queue_requested(repo) is True
    assert nq.clear_stop_queue_sentinel(repo) is True
    assert nq.is_stop_queue_requested(repo) is False

    raw = json.loads(q_file.read_text(encoding="utf-8"))
    raw["status"] = "RUNNING"
    q_file.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="HMAC"):
        nq.load_queue_state(repo)

    with pytest.raises(ValueError):
        nqs.normalize_queue_state({"schema_version": "v9", "queue_id": "q", "conv_id": "c"})
    with pytest.raises(ValueError):
        nqs.normalize_queue_state(
            {
                "schema_version": "v2",
                "queue_id": "q",
                "conv_id": "c",
                "jobs": [{"job_id": "dup"}, {"job_id": "dup"}],
            }
        )


def test_oracle_lock_verify_governance_seal_and_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify oracle_lock + oracle_lock_verify with governance_lock EX-06 seal and path escape."""
    from _internal.nk_common import oracle_lock as ol

    ex06 = tmp_path / "ex06_ol"
    ex06.mkdir()
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06))

    repo = tmp_path / "repo_ol"
    scripts_d = repo / "scripts"
    scripts_d.mkdir(parents=True)
    (scripts_d / "mod.py").write_bytes(b"X = 1\r\n")
    ol.clear_lf_sha256_cache()
    assert ol.has_oracle_sibling_scope(repo) is True

    fmap = ol.scan_directory_lf_hashes(scripts_d)
    gov_lock = repo / "nk_tracking" / "governance_lock.json"
    wr = ol.write_oracle_lock_manifest(gov_lock, scripts_d, fmap, sign_hmac=True)
    assert wr["passed"] is True and wr["hmac_status"] == "VERIFIED"

    ver = ol.verify_oracle_lock_manifest(gov_lock, scripts_d, require_hmac=True)
    assert ver["passed"] is True and ver["seal_verified"] is True

    bad_map = {**fmap, "../../escape.py": "a" * 64}
    gov_lock.write_text(
        json.dumps(
            {
                "schema_version": "gov-manifest-v2",
                "target": "../scripts",
                "files": bad_map,
                "combined_sha256": ol.compute_combined_sha256(bad_map),
            }
        ),
        encoding="utf-8",
    )
    esc_res = ol.verify_oracle_lock_manifest(gov_lock, scripts_d, require_hmac=False)
    assert esc_res["passed"] is False
    assert any("escaped:" in m for m in esc_res["mismatches"])


def _setup_grant_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str, str]:
    repo = tmp_path / "repo_sg"
    repo.mkdir()
    monkeypatch.delenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", raising=False)
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(tmp_path / "sg_hmac.key"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(tmp_path / "z2_q" / "active_queue.json"))
    return repo, hashlib.sha256(b"prompt-a").hexdigest(), hashlib.sha256(b"plan-b").hexdigest()


def test_session_grant_issue_verify_consume_and_revoke(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify issue, verify, consume, revoke, and reissue guard branches on session_grant_store."""
    from _internal.nk_common import session_grant_store as sgs

    repo, sha_a, sha_b = _setup_grant_env(tmp_path, monkeypatch)
    grant = sgs.issue_session_grant(
        repo,
        "cid_sg1",
        sha_a,
        sha_b,
        ttl_sec=600,
        max_promotions=2,
        l0_brief_id="IB-20261226-ABCDEF",
        allowed_tier="TIER_B_AUTO_EXT",
    )
    gid = grant["grant_id"]
    v_ok = sgs.verify_session_grant(
        repo, "cid_sg1", expected_plan_sha256=sha_b, expected_brief_id="IB-20261226-ABCDEF"
    )
    assert v_ok["valid"] is True and v_ok["remaining_promotions"] == 2
    bad_reasons = (
        sgs.verify_session_grant(repo, "default_bad")["reason"],
        sgs.verify_session_grant(repo, "cid_sg1", expected_plan_sha256=sha_a)["reason"],
        sgs.verify_session_grant(repo, "cid_sg1", now_ts=grant["expires_at"] + 5)["reason"],
    )
    assert bad_reasons == ("invalid_conv_id", "plan_sha256_mismatch", "grant_expired")

    assert sgs.consume_grant_promotion(repo, "cid_sg1", "gr_wrong")["reason"] == "grant_id_mismatch"
    c1 = sgs.consume_grant_promotion(repo, "cid_sg1", gid, batch_id="b1")
    c2 = sgs.consume_grant_promotion(repo, "cid_sg1", gid, batch_id="b2")
    c3 = sgs.consume_grant_promotion(repo, "cid_sg1", gid)
    assert (c1["remaining_promotions"], c2["remaining_promotions"], c3["reason"]) == (
        1,
        0,
        "promotions_exhausted",
    )

    assert sgs.revoke_session_grant(repo, "cid_sg1", reason="done_test")["revoked"] is True
    assert sgs.verify_session_grant(repo, "cid_sg1")["reason"] == "grant_revoked"
    with pytest.raises(ValueError, match="revocato"):
        sgs.issue_session_grant(repo, "cid_sg1", sha_a, sha_b)
    reissued = sgs.issue_session_grant(repo, "cid_sg1", sha_a, sha_b, allow_reissue_revoked=True)
    assert reissued["grant_id"] != gid


def test_session_grant_host_reissue_and_expired_renewal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify host grant issuance, scope/brief reissue, and expired L0 renewal."""
    from _internal.nk_common import session_grant_crypto as sgc
    from _internal.nk_common import session_grant_store as sgs

    repo, sha_a, _sha_b = _setup_grant_env(tmp_path, monkeypatch)
    bid1, bid2 = "IB-20261226-123456", "IB-20261226-ABCDEF"
    host_g = sgs.maybe_issue_host_session_grant(
        repo, "cid_host", sha_a, l0_brief_id=bid1, extra_scopes=("docs/",)
    )
    same_g = sgs.maybe_issue_host_session_grant(
        repo, "cid_host", sha_a, l0_brief_id=bid1, extra_scopes=("docs/",)
    )
    exp_g = sgs.maybe_issue_host_session_grant(
        repo, "cid_host", sha_a, l0_brief_id=bid2, extra_scopes=("config/",)
    )
    assert host_g is not None and "docs/" in host_g["scope_prefixes"]
    assert same_g is not None and same_g["valid"] is True
    assert exp_g is not None and "config/" in exp_g["scope_prefixes"]

    gp = sgs.resolve_grant_path(repo, "cid_host")
    kb = sgc._read_report_key_bytes(sgc.resolve_session_grant_hmac_key_path(repo_root=repo))
    gd = json.loads(gp.read_text(encoding="utf-8"))
    gd["issued_at"], gd["expires_at"] = 1000.0, 1060.0
    gd["hmac_sha256"] = sgc._compute_grant_hmac(gd, kb)
    gp.write_text(json.dumps(gd), encoding="utf-8")
    renewed = sgs.maybe_issue_host_session_grant(
        repo, "cid_host", sha_a, allow_expired_reissue=True
    )
    assert renewed is not None and renewed["grant_id"] != exp_g["grant_id"]
    assert sgs.maybe_issue_host_session_grant(repo, "default_nope", sha_a) is None


def test_session_grant_l0_hmac_and_deferred_z2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify L0 gate HMAC signing/verification and deferred Z2 latch fail-closed flush."""
    from _internal.nk_common import session_grant_crypto as sgc
    from _internal.nk_common import session_grant_z2 as sgz

    repo, _sha_a, _sha_b = _setup_grant_env(tmp_path, monkeypatch)
    l0_rec = sgc.sign_l0_gate_record({"intent": "ok"}, repo, "cid_sg1")
    rec_checks = (
        sgc.verify_l0_gate_record(l0_rec, repo, "cid_sg1"),
        sgz.verify_l0_gate_hmac(l0_rec, conv_id="cid_sg1", repo_root=repo),
        sgc.verify_l0_gate_record({**l0_rec, "intent": "bad"}, repo, "cid_sg1"),
    )
    assert rec_checks == (True, True, False)

    l0_flat = sgz.sign_l0_gate_payload({"intent": "flat"}, repo_root=repo, conv_id="cid_sg1")
    flat_checks = (
        sgz.verify_l0_gate_hmac(l0_flat, conv_id="cid_sg1", repo_root=repo),
        sgz.verify_l0_gate_hmac(
            {**l0_flat, "intent": "tampered"}, conv_id="cid_sg1", repo_root=repo
        ),
    )
    assert flat_checks == (True, False)

    assert sgz.flush_deferred_z2(repo) is False
    lp = sgz.record_deferred_z2_latch(repo, str(tmp_path / "missing.pb"), "cid_z2", "M1", 5, "x.py")
    assert lp.is_file() and sgz.flush_deferred_z2(repo, conv_id="cid_z2") is False
    assert not lp.exists()

    lp2 = sgz.record_deferred_z2_latch(repo, str(tmp_path / "tp.pb"), "cid_z2", "M1", 0, "x.py")
    bad_z2 = json.loads(lp2.read_text(encoding="utf-8"))
    bad_z2["turn_val"] = 99
    lp2.write_text(json.dumps(bad_z2), encoding="utf-8")
    assert sgz.flush_deferred_z2(repo, conv_id="cid_z2") is False and not lp2.exists()


def test_lane_registry_provenance_and_polyglot_audit_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Covers lane_registry register/claim/verify/provenance plus npm_audit & polyglot branches."""
    from _internal.ast_guard_validator import npm_audit_runner as nar
    from _internal.ast_guard_validator import polyglot_adapters as pad
    from _internal.nk_common import lane_registry as lr
    from _internal.nk_common import orch_tree_reader as otr

    repo = tmp_path / "repo_lr"
    repo.mkdir()
    ex06 = tmp_path / "ex06_lr"
    ex06.mkdir()
    hooks_d = tmp_path / "hooks_lr"
    hooks_d.mkdir()
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_d))

    reg = lr.register_lane(repo, "lane_alpha", "cid_owner_1", base_repo_seq=1)
    assert reg["owner_cid"] == "cid_owner_1"
    assert lr.verify_lane_access(repo, "lane_alpha", "cid_owner_1")[0] is True
    assert lr.verify_lane_access(repo, "lane_alpha", "cid_stranger")[1] == "foreign_cid_denied"

    claimed = lr.claim_lane(
        repo, "lane_alpha", "cid_worker_2", reg["claim_secret"], parent_cid="cid_owner_1"
    )
    assert "cid_worker_2" in claimed["authorized_cids"]
    assert lr.verify_lane_access(repo, "lane_alpha", "cid_worker_2")[0] is True
    assert lr.release_lane(repo, "lane_alpha", "cid_owner_1") is True

    # Transcript provenance branch through nk_common.orch_tree_reader (0 upward edge)
    tp = tmp_path / "sub_transcript.jsonl"
    tp.write_text('{"step_index": 0, "content": "sender=cid_tw_parent"}\n', encoding="utf-8")
    assert otr.is_verified_teamwork_parent(repo, "cid_tw_parent", "cid_owner_1") is False
    assert lr._has_verified_transcript_provenance(repo, "cid_owner_1", tp) is False

    # npm_audit_runner & polyglot_adapters non-cyclic resolve_frontend_dir branches
    fe_proj = tmp_path / "fe_proj"
    (fe_proj / "frontend").mkdir(parents=True)
    (fe_proj / "frontend" / "package.json").write_text('{"name": "fe"}', encoding="utf-8")
    assert nar._resolve_fe_dir_safe(fe_proj) == fe_proj / "frontend"
    assert pad._resolve_fe_dir_opt(fe_proj) == fe_proj / "frontend"
    assert nar._extract_audit_vulns(
        '{"type":"info"}\n{"type":"auditSummary","data":{"vulnerabilities":{"high":2}}}', "yarn"
    ) == {"high": 2}
    assert nar._parse_npm_audit_output("", "ENOTFOUND registry", "npm")["status"] == "UNVERIFIED"

    class _FakeProc:
        returncode, stdout, stderr = 0, "[]", ""

    es_res = pad.run_polyglot_adapter("eslint", fe_proj, run_sub_fn=lambda *a, **k: _FakeProc())
    assert es_res["status"] in ("PASS", "TOOL_MISSING", "SKIPPED")


def test_r1_m2_layout_schema_orch_branches(tmp_path: Path) -> None:
    from _internal.nk_common import (
        night_queue_schema as nqs,
        orch_tree_reader as otr,
        project_layout as pl,
    )

    ext = tmp_path / "ext_app"
    for d in ("backend/app", "backend/tests", "frontend"):
        (ext / d).mkdir(parents=True)
    (ext / "backend/app/m.py").write_text("x=1\n", encoding="utf-8")
    (ext / "backend/tests/test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
    (ext / "frontend/package.json").write_text("{}", encoding="utf-8")
    (ext / "nk_project.json").write_text(json.dumps({"template": "fullstack"}), encoding="utf-8")
    lay = pl.resolve_project_layout(ext, staging_dir=tmp_path / "no_stg")
    assert (
        lay["is_hub"],
        lay["is_external_app"],
        lay["template"],
        lay["frontend_dir"],
        lay["has_python_tests"],
    ) == (False, True, "fullstack", "frontend", True)
    fhub = tmp_path / "fhub"
    (fhub / "scripts").mkdir(parents=True)
    (fhub / "scripts" / "tensor_rsi.py").write_text("x=1\n", encoding="utf-8")
    assert "backend" in lay["ast_py_scan_dirs"] and pl.resolve_project_layout(fhub)[
        "ast_py_scan_dirs"
    ] == ("scripts", "tests")
    assert (nqs._normalize_worker_cids_v2(None), nqs._normalize_worker_cids_v2(["a"])) == ({}, {})
    assert nqs._normalize_worker_cids_v2(
        {"w1": {"cid": "c1"}, "w2": "c2", "w3": None, "bad!": "x", "": "y"}
    ) == {"w1": {"cid": "c1"}, "w2": "c2", "w3": ""}
    st_n = otr._normalize_orch_tree_state(
        {"active_mode": "R3_SWARM", "active_swarm_workers": True, "updated_at": float("nan")}
    )
    assert (
        otr._normalize_orch_tree_state(None)["active_mode"],
        st_n["active_mode"],
        st_n["active_swarm_workers"],
        st_n["updated_at"],
    ) == ("NONE", "R3_SWARM", 0, 0.0)
