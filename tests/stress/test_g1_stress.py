# -*- coding: utf-8 -*-
"""
Suite stress Grid G1 Zero-Mock per serializzazione 2PC dual-lane concorrente e co-swap Tier-C.
Modulo: tests/stress/test_g1_stress.py (C-020, C-073).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict

import pytest

try:
    from conftest import _resolve_staged_or_prod
except ImportError:
    from tests.conftest import _resolve_staged_or_prod

from _internal.nk_common.commit_train_store import read_commit_train_head, verify_commit_train_chain
from _internal.nk_common.lane_paths import resolve_staging_dir
from _internal.nk_common.staging_manifest import canonical_json_bytes, compute_staging_manifest_sha256
from _internal.nk_common.win32_mutex import repo_path_hash12

pytestmark = [pytest.mark.stress, pytest.mark.grid_g1]


def _prepare_dual_lane_stress_repo(tmp_path: Path) -> tuple[Path, Dict[str, str], Path]:
    repo = tmp_path / "stress_2pc_repo"
    for rel in ("scripts", "tests", ".agents", "nk_tracking/tensor_sessions/lanes", "nk_genome/changelog.d", ".staging"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / ".agents" / "hooks.json").write_text('{"hooks":{}}', encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- base\n", encoding="utf-8")

    keys_dir = tmp_path / "keys"
    keys_dir.mkdir(parents=True, exist_ok=True)
    ts_key = keys_dir / "ts.key"
    ts_key.write_bytes(b"stress_tensor_key_0123456789abcdef0123456789")
    ct_key = keys_dir / "ct.key"
    sys_tmp = tmp_path / "sys_tmp"
    sys_tmp.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["NK_COMMIT_TRAIN_HMAC_KEY_PATH"] = str(ct_key)
    env["NK_JOURNAL_V3_HMAC_KEY_PATH"] = str(keys_dir / "jv3.key")
    env["NK_TENSOR_RSI_HMAC_KEY_PATH"] = str(ts_key)
    env["NK_GOVERNANCE_HMAC_KEY_PATH"] = str(keys_dir / "gov.key")
    env["NK_HOOKS_TEMP_DIR"] = str(tmp_path / "hooks_tmp")
    env["NK_PARALLEL_DIR"] = str(tmp_path / "nk_parallel")
    env["LOCALAPPDATA"] = str(tmp_path / "lapp")
    env["TEMP"] = str(sys_tmp)
    env["TMP"] = str(sys_tmp)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    for lid in ("lane_alpha", "lane_beta"):
        stg_dir, _ = resolve_staging_dir(repo, lane_id=lid)
        (stg_dir / "scripts").mkdir(parents=True, exist_ok=True)
        (stg_dir / "scripts" / f"{lid}.py").write_text(f"LANE = '{lid}'\n", encoding="utf-8")
        now = time.time()
        body: Dict[str, Any] = {
            "session_id": f"TS_{lid}", "lane_id": lid,
            "repo_hash12": repo_path_hash12(repo.resolve()), "accepted": True,
            "issued_at": now - 1.0, "expires_at": now + 600.0,
            "staging_manifest_sha256": compute_staging_manifest_sha256(stg_dir, exclude_lanes=False),
        }
        body["hmac_sha256"] = hmac.new(ts_key.read_bytes().strip(), canonical_json_bytes(body), hashlib.sha256).hexdigest()
        (repo / "nk_tracking" / "tensor_sessions" / "lanes" / f"{lid}.json").write_text(json.dumps(body, indent=2), encoding="utf-8")
    return repo, env, ct_key


@pytest.mark.stress
def test_g1_c020_concurrent_dual_lane_2pc_serialization_stress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-020] Stress test serializzazione 2PC dual-lane concorrente su mirror tmp_path."""
    repo, env, ct_key = _prepare_dual_lane_stress_repo(tmp_path)
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(ct_key))
    monkeypatch.setenv("TEMP", env["TEMP"])
    monkeypatch.setenv("TMP", env["TMP"])
    monkeypatch.setattr(tempfile, "tempdir", env["TEMP"])
    w2pc_script = _resolve_staged_or_prod("scripts/win32_2pc_engine.py")

    def _run_lane(lid: str) -> tuple[int, Dict[str, Any]]:
        proc = subprocess.run(
            [sys.executable, "-B", "-u", str(w2pc_script), "--promote-staging", "--repo-root", str(repo), "--lane-id", lid, "--milestone", f"STRESS-{lid}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=25, check=False,
        )
        return proc.returncode, json.loads(proc.stdout) if proc.returncode == 0 else {"stderr": proc.stderr}

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [fut.result() for fut in (pool.submit(_run_lane, "lane_alpha"), pool.submit(_run_lane, "lane_beta"))]

    assert [rc for rc, _ in results] == [0, 0]
    assert [payload["status"] for _, payload in results] == ["SUCCESS", "SUCCESS"]
    assert ((repo / "scripts" / "lane_alpha.py").is_file(), (repo / "scripts" / "lane_beta.py").is_file()) == (True, True)
    head = read_commit_train_head(repo, key_path=ct_key)
    ok_chain, entries, errs = verify_commit_train_chain(repo, key_path=ct_key)
    assert (head["seq"], ok_chain, len(entries), errs) == (2, True, 2, [])


@pytest.mark.stress
def test_g1_somega_tier_c_broker_coswap_and_snapshot_restore_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA] E2E reale Tier-C TokenBroker: co-swap atomico 3-lock + HMAC EX-06 + restore snapshot NVMe."""
    from _internal.nk_common.session_grant_store import verify_session_grant
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker
    from _internal.win32_2pc_engine.rollback_snapshots import list_rollback_snapshots, restore_durable_rollback_snapshot
    try:
        from test_g1_integration import _assert_locks_zero_drift, _setup_tier_c_e2e_repo, _stage_and_sign_tier_c_lane
    except ImportError:
        from tests.test_g1_integration import _assert_locks_zero_drift, _setup_tier_c_e2e_repo, _stage_and_sign_tier_c_lane

    repo, keys = _setup_tier_c_e2e_repo(tmp_path, monkeypatch, "tc_e2e")
    ctx = _stage_and_sign_tier_c_lane(repo, "lane_tc_e2e", "cid_tc_e2e", keys, tmp_path)
    res = TokenBroker.evaluate_and_promote(
        repo, "cid_tc_e2e", lane_id="lane_tc_e2e", milestone="TC-E2E", dast_report=ctx["dast"], rsi_report=ctx["rsi"],
        dry_run=False, grant_key_path=keys["grant"], gov_key_path=keys["gov"], report_key_path=keys["rep"],
    )
    gr = verify_session_grant(repo, "cid_tc_e2e", key_path=keys["grant"])
    assert (res["status"], res["tier"], gr["used_promotions"]) == ("OK", "TIER_C", 1), res.get("reason")
    assert ((repo / "scripts" / "mod_a.py").read_text(encoding="utf-8"), "assert 2 == 2" in (repo / "tests" / "test_a.py").read_text(encoding="utf-8")) == ("MOD_A = 2\n", True)
    _assert_locks_zero_drift(repo, keys["gov"])

    snaps = list_rollback_snapshots(repo)
    assert len(snaps) >= 1
    rb = restore_durable_rollback_snapshot(repo, snaps[0]["batch_id"], key_path=keys["gov"])
    assert (rb["restored"], (repo / "scripts" / "mod_a.py").read_text(encoding="utf-8"), "assert 1 == 1" in (repo / "tests" / "test_a.py").read_text(encoding="utf-8")) == (True, "MOD_A = 1\n", True)
    _assert_locks_zero_drift(repo, keys["gov"])

