# [ROLE]: Zero-Mock branch tests for guards_ratchet, tensor_session_guard, sublane_consolidator.
"""Zero-Mock branch tests for win32_2pc_engine ratchet, tensor session guard, and consolidator."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast


def _ensure_scripts_path() -> None:
    for anc in Path(__file__).resolve().parents:
        cand = anc / "scripts"
        if (cand / "_internal").is_dir():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return


_ensure_scripts_path()

from _internal.nk_common.io import canonical_json_bytes
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.win32_2pc_engine import guards_ratchet as grt
from _internal.win32_2pc_engine import sublane_consolidator as scon
from _internal.win32_2pc_engine import tensor_session_guard as tsg
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError


def test_guards_ratchet_dict_and_dual_file_checks(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "nk_tracking").mkdir(parents=True)
    ok_dict = {
        "schema_version": "3.0",
        "metrics": {"unit_tests_pass_pct": 100.0, "unit_tests_total": 10},
    }
    res_dict = grt._verify_quality_baseline_ratchet(ok_dict)
    assert (res_dict["verdict"], res_dict["total_tests"]) == ("PASS", 10)

    with pytest.raises(TwoPhaseCommitError, match="Metriche assenti"):
        grt._verify_quality_baseline_ratchet({})
    with pytest.raises(TwoPhaseCommitError, match="100.0%"):
        grt._verify_quality_baseline_ratchet({"metrics": {"unit_tests_pass_pct": 95.0}})

    dst_bl = repo / "nk_tracking" / "quality_baseline.json"
    stg_bl = repo / ".staging" / "nk_tracking" / "quality_baseline.json"
    stg_bl.parent.mkdir(parents=True)
    dst_bl.write_text(json.dumps(ok_dict), encoding="utf-8")
    stg_bl.write_text(
        json.dumps(
            {
                "schema_version": "3.0",
                "metrics": {"unit_tests_pass_pct": 100.0, "unit_tests_total": 12},
            }
        ),
        encoding="utf-8",
    )
    res_dual = grt._verify_quality_baseline_ratchet(dst_bl, stg_bl)
    assert (res_dual["verdict"], res_dual["total_tests"]) == ("PASS", 12)

    with pytest.raises(TwoPhaseCommitError, match="100.0%"):
        grt._verify_quality_baseline_ratchet(
            dst_bl, {"metrics": {"unit_tests_pass_pct": 99.0, "unit_tests_total": 12}}
        )


def test_guards_ratchet_scan_staging_and_batch_enforce(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    stg = repo / ".staging"
    (stg / "scripts" / "__pycache__").mkdir(parents=True)
    (stg / "docs").mkdir(parents=True)
    (stg / "lanes" / "l1").mkdir(parents=True)
    s_py = stg / "scripts" / "a.py"
    s_py.write_text("x = 1\n", encoding="utf-8")
    (stg / "docs" / "d.md").write_text("hi\n", encoding="utf-8")
    (stg / ".gitkeep").write_text("", encoding="utf-8")
    (stg / ".deleted_files.json").write_text("[]", encoding="utf-8")
    (stg / "lanes" / "l1" / "skip.py").write_text("y = 2\n", encoding="utf-8")

    found_sub = grt._scan_staging_canonical(stg, repo.resolve(), subdirs=["scripts"])
    assert found_sub == [s_py]
    found_all = grt._scan_staging_canonical(stg, repo.resolve())
    assert len(found_all) == 2

    with pytest.raises(TwoPhaseCommitError, match="ADS"):
        grt._validate_entry_name("bad:stream")
    with pytest.raises(TwoPhaseCommitError, match="punto o spazio"):
        grt._validate_entry_name("trailing. ")

    with pytest.raises(TwoPhaseCommitError, match="mancante"):
        grt._enforce_batch_baseline_ratchet(repo, stg, [], True, False, None, [])


def test_tensor_session_guard_active_json_hmac_ttl_and_bindings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    key_p = tmp_path / "tensor.key"
    key_p.write_bytes(b"super_secret_tensor_key_32_bytes_ok")
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(key_p))
    repo = tmp_path / "repo"
    repo.mkdir()
    ap = tmp_path / "ACTIVE.json"

    with pytest.raises(TwoPhaseCommitError, match="Costante JSON"):
        tsg._strict_loads_active_json('{"x": NaN}', ap)
    with pytest.raises(TwoPhaseCommitError, match="oggetto JSON"):
        tsg._strict_loads_active_json("[1, 2]", ap)
    with pytest.raises(TwoPhaseCommitError, match="illeggibile"):
        tsg._strict_loads_active_json("{bad", ap)

    now = time.time()
    body = {
        "session_id": "S1",
        "lane_id": "lane_t",
        "repo_hash12": repo_path_hash12(repo.resolve()),
        "issued_at": now - 10.0,
        "expires_at": now + 120.0,
        "accepted": True,
    }
    sig = hmac.new(key_p.read_bytes(), canonical_json_bytes(body), hashlib.sha256).hexdigest()
    valid_pay = {**body, "hmac_sha256": sig}
    tsg._verify_active_hmac_and_ttl(valid_pay, now_ts=now, root=repo)
    assert tsg._assert_slot_lane_match(valid_pay, "lane_t") == "lane_t"
    tsg._assert_slot_repo_hash_match(valid_pay, repo)

    with pytest.raises(TwoPhaseCommitError, match="scaduta"):
        tsg._verify_active_hmac_and_ttl(valid_pay, now_ts=now + 500.0, root=repo)
    with pytest.raises(TwoPhaseCommitError, match="fallita"):
        tsg._verify_active_hmac_and_ttl(
            {**valid_pay, "session_id": "tampered"}, now_ts=now, root=repo
        )
    with pytest.raises(TwoPhaseCommitError, match="lane_id mismatch"):
        tsg._assert_slot_lane_match(valid_pay, "other_lane")
    with pytest.raises(TwoPhaseCommitError, match="imprevisto"):
        tsg._assert_slot_lane_match(valid_pay, None)
    with pytest.raises(TwoPhaseCommitError, match="cross-repo"):
        tsg._assert_slot_repo_hash_match({**valid_pay, "repo_hash12": "000000000000"}, repo)


def test_sublane_consolidator_governance_and_broker_attestation_guards(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / "nk_genome").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text(
        "## [2026-01-01] Old\n- a\n", encoding="utf-8"
    )

    stg = repo / ".staging" / "lanes" / "l_cons"
    (stg / "scripts").mkdir(parents=True)
    (stg / "nk_genome").mkdir(parents=True)
    ok_f = stg / "scripts" / "ok.py"
    ok_f.write_bytes(b"x = 1\n")
    bad_pn = stg / "nk_genome" / "PATCH_NOTES.md"
    bad_pn.write_bytes(b"## [2026-02-01] Wiped\n")
    del_man = stg / ".deleted_files.json"
    del_man.write_text('["scripts/old.py"]', encoding="utf-8")

    dels = scon.collect_validated_deletions(del_man, repo, repo.resolve(), False)
    assert dels[0][0] == "scripts/old.py"
    with pytest.raises(TwoPhaseCommitError, match="governance protetto"):
        scon.collect_validated_deletions(
            del_man,
            repo,
            repo.resolve(),
            False,
            precomputed_deleted_rels=["nk_tracking/quality_baseline.json"],
        )

    payloads = scon.collect_staged_payloads([ok_f], stg, repo, repo.resolve(), False)
    assert len(payloads) == 1
    with pytest.raises(TwoPhaseCommitError, match="header storici"):
        scon.collect_staged_payloads([bad_pn], stg, repo, repo.resolve(), False)

    with pytest.raises(TwoPhaseCommitError, match="v2-bound"):
        scon._verify_broker_tier_b_attestation_strict(
            repo, stg, [ok_f], [], "r", "plain_tok", "a" * 64, "cid1"
        )
    with pytest.raises(TwoPhaseCommitError, match="TIER_REDLINE"):
        scon._verify_broker_tier_b_attestation_strict(
            repo,
            stg,
            [ok_f],
            [],
            "r",
            "v2-bound:tok",
            "a" * 64,
            "cid1",
            precomputed_tier_result={"effective_tier": "TIER_REDLINE", "tier_redline_paths": ["x"]},
        )
    with pytest.raises(TwoPhaseCommitError, match="TIER_C"):
        scon._verify_broker_tier_b_attestation_strict(
            repo,
            stg,
            [ok_f],
            [],
            "r",
            "v2-bound:tok",
            "a" * 64,
            "cid1",
            attested_tier_c=False,
            precomputed_tier_result={"effective_tier": "TIER_C", "tier_c_paths": ["y"]},
        )
