# -*- coding: utf-8 -*-
"""Domain suite: Win32 2PC hooks canary, tier classifier, pinned_subset oracle_lock, governance_seal."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.dast_sandbox_runner.holdout_verify import _load_and_compare_lock_pair
from _internal.nk_common.governance_seal import (
    GOV_LOCK_EXTRA_REPO_FILES,
    collect_extra_governance_tcb_hashes,
)
from _internal.nk_common.oracle_lock import compute_combined_sha256, compute_lf_sha256, compute_lf_sha256_bytes, verify_oracle_lock_manifest
from _internal.win32_2pc_engine import canary_preswap, lock_refreeze as lr, promoter as promoter_mod
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError, is_protected_governance_path
from _internal.win32_2pc_engine.guards_ratchet import _prepare_preloaded_for_stg_v3
from _internal.win32_2pc_engine.hooks_canary_validator import _assert_hooks_json_preserves_pretooluse
from _internal.win32_2pc_engine.lock_refreeze import _apply_single_lock_refreeze, _is_pinned_subset_lock, prepare_refrozen_lock_payloads
from _internal.win32_2pc_engine.promoter import promote_staging_to_production
from _internal.win32_2pc_engine.tier_classifier import TIER_C_EXACT, TIER_C_PREFIXES, _TIER_B_PREFIXES, classify_staging_tier


@pytest.mark.fast
def test_hooks_canary_allows_write_only_pretooluse() -> None:
    raw = (HUB_ROOT / ".agents/plugins/nk-gate/hooks.json").read_bytes()
    _assert_hooks_json_preserves_pretooluse([(None, ".agents/plugins/nk-gate/hooks.json", None, raw)], ())


@pytest.mark.fast
def test_deleted_files_json_not_in_tier_c() -> None:
    assert ".deleted_files.json" not in TIER_C_EXACT


@pytest.mark.fast
def test_oracle_lock_pinned_subset_ignores_unpinned_files(tmp_path: Path) -> None:
    tdir = tmp_path / "tests"
    tdir.mkdir()
    p0 = tdir / "test_g0_p0_fast.py"
    p0.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    fmap = {"test_g0_p0_fast.py": compute_lf_sha256(p0)}
    lf = tmp_path / "oracle_lock.json"
    lf.write_text(json.dumps({"mode": "pinned_subset", "target": "tests", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    (tdir / "test_new_domain_fast.py").write_text("def test_new():\n    assert 1 == 1\n", encoding="utf-8")
    res = verify_oracle_lock_manifest(lf, tdir)
    assert res["passed"] is True and res["mismatches"] == []
    # HUB-SEC-006: governance_lock.json must NEVER honor mode=pinned_subset
    gov_lf = tmp_path / "governance_lock.json"
    gov_lf.write_text(json.dumps({"mode": "pinned_subset", "target": "tests", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    assert _is_pinned_subset_lock(gov_lf) is False
    gov_res = verify_oracle_lock_manifest(gov_lf, tdir, require_hmac=False)
    assert gov_res["passed"] is False and any("added:test_new_domain_fast.py" in m for m in gov_res["mismatches"])
    # HUB-SEC-006: holdout_verify rejects mode downgrade between prod and sandbox
    sb_lf = tmp_path / "sb_oracle_lock.json"
    sb_lf.write_text(json.dumps({"mode": "strict", "target": "tests", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    _, pair_errs = _load_and_compare_lock_pair("oracle_lock.json", lf, sb_lf)
    assert any("alterato in sandbox" in e for e in pair_errs)
    p0.write_text("def test_ok():\n    assert False\n", encoding="utf-8")
    res_bad = verify_oracle_lock_manifest(lf, tdir)
    assert res_bad["passed"] is False and any("modified:test_g0_p0_fast.py" in m for m in res_bad["mismatches"])


@pytest.mark.fast
def test_lock_refreeze_preserves_pinned_subset_and_guards_ratchet_v5(tmp_path: Path) -> None:
    # HUB-LOG-003: refreeze preserves pinned_subset mode and does not absorb unpinned tests
    (tmp_path / "tests").mkdir()
    (tmp_path / "nk_tracking").mkdir()
    p0 = tmp_path / "tests" / "test_g0_p0_fast.py"
    p0.write_text("def test_p(): assert True\n", encoding="utf-8")
    extra = tmp_path / "tests" / "test_extra_fast.py"
    extra.write_text("def test_e(): assert True\n", encoding="utf-8")
    fmap = {"test_g0_p0_fast.py": compute_lf_sha256(p0)}
    lf = tmp_path / "nk_tracking" / "oracle_lock.json"
    lf.write_text(json.dumps({"mode": "pinned_subset", "target": "tests", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    _apply_single_lock_refreeze(tmp_path, "oracle_lock.json", lf, ["tests/test_extra_fast.py"], [])
    updated = json.loads(lf.read_text(encoding="utf-8"))
    assert updated.get("mode") == "pinned_subset"
    assert "test_extra_fast.py" not in updated["files"]
    # HUB-LOG-004: 4.x -> 5.0 bump must anchor comparison against dst_data metrics
    dst = {"schema_version": "4.3", "metrics": {"statement_coverage_pct": {"value": 95.0}}}
    stg = {"schema_version": "5.0", "metrics": {"statement_coverage_pct": {"value": 10.0}}}
    eff = _prepare_preloaded_for_stg_v3(dst, stg, 100.0)
    assert eff["schema_version"] == "5.0"
    assert eff["metrics"]["statement_coverage_pct"]["value"] == 95.0


@pytest.mark.fast
def test_live_oracle_and_holdout_locks_verified(tmp_path: Path) -> None:
    ol_path = HUB_ROOT / "nk_tracking/oracle_lock.json"
    hl_path = HUB_ROOT / "nk_tracking/oracle_lock_holdout.json"
    if ol_path.is_file() and hl_path.is_file():
        assert verify_oracle_lock_manifest(ol_path, HUB_ROOT / "tests")["passed"] is True
        assert verify_oracle_lock_manifest(hl_path, HUB_ROOT / "nk_tracking/oracle_holdout")["passed"] is True
        return
    # Inside stripped DAST shadow sandbox, verify manifest verification behavior on a synthetic lock.
    assert not ol_path.exists()
    tdir = tmp_path / "tests_sb"
    tdir.mkdir()
    sample = tdir / "test_sb.py"
    sample.write_text("def test_x():\n    assert 1 == 1\n", encoding="utf-8")
    fmap = {"test_sb.py": compute_lf_sha256(sample)}
    syn_lock = tmp_path / "oracle_lock.json"
    syn_lock.write_text(json.dumps({"target": "tests_sb", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    assert verify_oracle_lock_manifest(syn_lock, tdir)["passed"] is True


@pytest.mark.fast
def test_governance_seal_promoter_and_mutex_behavioral(tmp_path: Path) -> None:
    from _internal.nk_common.governance_seal import has_forbidden_inline_hmac, is_extra_governance_tcb_rel
    from _internal.win32_2pc_engine.lock_refreeze import acquire_sorted_oracle_mutexes
    from _internal.win32_2pc_engine.mutex import Win32NamedMutex
    from _internal.win32_2pc_engine.promoter import _assert_repo_not_readonly_online

    assert has_forbidden_inline_hmac({"hmac_sha256": "deadbeef"}) is True
    assert has_forbidden_inline_hmac({"schema_version": "gov-manifest-v2", "files": {}}) is False
    assert is_extra_governance_tcb_rel("../.github/workflows/ci.yml") is True
    assert is_extra_governance_tcb_rel("../tmp/evil.py") is False

    online_root = tmp_path / "NK Proget" / "Online" / "DemoApp"
    with pytest.raises(TwoPhaseCommitError, match="NK_PROGET_ONLINE_READONLY"):
        _assert_repo_not_readonly_online(online_root, online_root, online_root / ".staging")
    _assert_repo_not_readonly_online(tmp_path / "ok_repo", tmp_path / "ok_repo", tmp_path / "ok_repo" / ".staging")

    with acquire_sorted_oracle_mutexes(tmp_path, ["oracle_lock.json", "governance_lock.json"]):
        m_name = f"Local\\NK_TestMutex_{tmp_path.name[:16]}"
        with Win32NamedMutex(m_name, timeout_ms=2000, is_path=False) as mtx:
            assert mtx.acquired is True
        assert mtx.acquired is False


def _seed_gov_repo(root: Path) -> Path:
    (root / "scripts" / "_internal" / "nk_common").mkdir(parents=True)
    (root / "nk_tracking").mkdir()
    (root / "ruff.toml").write_bytes(b"line-length = 100\n")
    (root / "old_extra.toml").write_bytes(b"old = true\n")
    (root / "del_extra.toml").write_bytes(b"gone = true\n")
    a_py = root / "scripts" / "a.py"
    a_py.write_bytes(b"X = 1\n")
    fmap = {
        "a.py": compute_lf_sha256(a_py),
        "../old_extra.toml": compute_lf_sha256(root / "old_extra.toml"),
        "../del_extra.toml": compute_lf_sha256(root / "del_extra.toml"),
    }
    gov_lf = root / "nk_tracking" / "governance_lock.json"
    gov_lf.write_text(json.dumps({"schema_version": "gov-manifest-v2", "target": "../scripts", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    return gov_lf


@pytest.mark.fast
def test_lock_refreeze_dynamic_gov_extra_from_staged_seal(tmp_path: Path) -> None:
    _seed_gov_repo(tmp_path)
    staged_seal = (
        'from typing import Tuple\n'
        'GOV_LOCK_EXTRA_REPO_FILES: Tuple[str, ...] = (\n'
        '    "../ruff.toml",\n'
        '    "../new_staged.toml",\n'
        '    "../del_extra.toml",\n'
        '    "../absent_optional.toml",\n'
        ')\n'
    ).encode("utf-8")
    new_bytes = b"fresh = 1\r\n"
    entries = prepare_refrozen_lock_payloads(
        tmp_path,
        [("scripts/_internal/nk_common/governance_seal.py", staged_seal), ("new_staged.toml", new_bytes)],
        ["del_extra.toml"],
        pre_lock_valid=True,
        has_valid_gov_token=True,
    )
    gov_entry = next(e for e in entries if e[0] == "governance_lock.json")
    gov_files = json.loads(gov_entry[3].decode("utf-8"))["files"]
    assert gov_files["../ruff.toml"] == compute_lf_sha256(tmp_path / "ruff.toml")
    assert gov_files["../new_staged.toml"] == compute_lf_sha256_bytes(new_bytes)
    assert "../old_extra.toml" not in gov_files
    assert "../del_extra.toml" not in gov_files
    assert "../absent_optional.toml" not in gov_files


@pytest.mark.fast
def test_lock_refreeze_extract_gov_extra_edge_cases(tmp_path: Path) -> None:
    _seed_gov_repo(tmp_path)
    assert lr._extract_gov_extra_files_from_source(b'GOV_LOCK_EXTRA_REPO_FILES = ("../plain.toml",)\n') == ("../plain.toml",)
    assert lr._extract_gov_extra_files_from_source(b"GOV_LOCK_EXTRA_REPO_FILES = dynamic_var\n") is None
    assert lr._extract_gov_extra_files_from_source(b"def broken(:\n") is None
    assert lr._extract_gov_extra_files_from_source(b"OTHER = 1\n") is None
    assert lr._extract_gov_extra_files_from_source(b'GOV_LOCK_EXTRA_REPO_FILES = ("no_parent.toml",)\n') is None
    assert lr._extract_gov_extra_files_from_source(b"GOV_LOCK_EXTRA_REPO_FILES = 123\n") is None

    no_seal = prepare_refrozen_lock_payloads(tmp_path, [("scripts/a.py", b"X = 2\n")], [], pre_lock_valid=True, has_valid_gov_token=True)
    assert len(no_seal) == 1
    assert no_seal[0][0] == "governance_lock.json"

    bad_seal = b'GOV_LOCK_EXTRA_REPO_FILES = ("../sub/../escape.toml",)\n'
    with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_PATH_ESCAPE"):
        prepare_refrozen_lock_payloads(
            tmp_path,
            [("scripts/_internal/nk_common/governance_seal.py", bad_seal)],
            [],
            pre_lock_valid=True,
            has_valid_gov_token=True,
        )
    fallback_files, from_stg = lr._resolve_gov_extra_files([("scripts/_internal/nk_common/governance_seal.py", b"def broken(:\n")])
    assert from_stg is False
    assert "../pytest.ini" in fallback_files


@pytest.mark.fast
def test_lock_refreeze_internal_integrity_index_coswap(tmp_path: Path) -> None:
    (tmp_path / "scripts" / "_internal" / "pkg").mkdir(parents=True)
    (tmp_path / "scripts" / "schemas").mkdir(parents=True)
    (tmp_path / "nk_tracking").mkdir()
    idx_file = tmp_path / "nk_tracking" / "internal_integrity_index.json"
    seed_idx = {
        "schema_version": "1.0.0-Generation",
        "total_files": 2,
        "files": {
            "scripts/_internal/pkg/mod_a.py": {"kind": "internal", "package": "pkg", "sha256": "0" * 64, "loc": 1},
            "scripts/_internal/pkg/mod_del.py": {"kind": "internal", "package": "pkg", "sha256": "1" * 64, "loc": 1},
        },
    }
    idx_file.write_text(json.dumps(seed_idx, indent=2) + "\n", encoding="utf-8")

    mod_a_bytes = b"A = 1\r\nB = 2\r\n"
    schema_bytes = b"S = 3\n"
    entries = prepare_refrozen_lock_payloads(
        tmp_path,
        [("scripts/_internal/pkg/mod_a.py", mod_a_bytes), ("scripts/schemas/sc.py", schema_bytes), ("README.md", b"hi\n")],
        ["scripts/_internal/pkg/mod_del.py", "docs/note.md"],
        pre_lock_valid=True,
        has_valid_gov_token=True,
    )
    assert len(entries) == 1 and entries[0][0] == "internal_integrity_index.json"
    raw_idx = entries[0][3]
    assert raw_idx.endswith(b"\n")
    parsed = json.loads(raw_idx.decode("utf-8"))
    assert parsed["schema_version"] == "1.0.0-Generation" and parsed["total_files"] == 2
    assert list(parsed["files"].keys()) == ["scripts/_internal/pkg/mod_a.py", "scripts/schemas/sc.py"]
    assert parsed["files"]["scripts/_internal/pkg/mod_a.py"] == {
        "kind": "internal", "package": "pkg", "sha256": compute_lf_sha256_bytes(mod_a_bytes), "loc": 2,
    }
    assert parsed["files"]["scripts/schemas/sc.py"] == {
        "kind": "schema", "package": "schemas", "sha256": compute_lf_sha256_bytes(schema_bytes), "loc": 1,
    }
    assert prepare_refrozen_lock_payloads(tmp_path, [("README.md", b"x\n"), ("scripts/top.py", b"Y = 1\n")], [], pre_lock_valid=True, has_valid_gov_token=True) == []
    assert prepare_refrozen_lock_payloads(
        tmp_path,
        [("scripts/_internal/pkg/mod_a.py", mod_a_bytes), ("nk_tracking/internal_integrity_index.json", b"{}\n")],
        [],
        pre_lock_valid=True,
        has_valid_gov_token=True,
    ) == []


@pytest.mark.fast
def test_lock_refreeze_internal_index_errors_and_reparse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "scripts" / "_internal" / "pkg").mkdir(parents=True)
    (tmp_path / "nk_tracking").mkdir()
    idx_file = tmp_path / "nk_tracking" / "internal_integrity_index.json"
    idx_file.write_text("{broken json", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_FAILED"):
        prepare_refrozen_lock_payloads(tmp_path, [("scripts/_internal/pkg/a.py", b"X = 1\n")], [], pre_lock_valid=True, has_valid_gov_token=True)

    idx_file.write_text(json.dumps({"files": "not_a_dict"}), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="invalid_schema"):
        prepare_refrozen_lock_payloads(tmp_path, [("scripts/_internal/pkg/a.py", b"X = 1\n")], [], pre_lock_valid=True, has_valid_gov_token=True)

    idx_file.write_text(json.dumps({"schema_version": "1.0.0-Generation", "total_files": 0, "files": {}}), encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(lr, "_lr_is_reparse", lambda p: Path(p).name == "internal_integrity_index.json")
        with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED"):
            prepare_refrozen_lock_payloads(tmp_path, [("scripts/_internal/pkg/a.py", b"X = 1\n")], [], pre_lock_valid=True, has_valid_gov_token=True)
        with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED"):
            lr._build_internal_integrity_index_entry(tmp_path, idx_file, [("scripts/_internal/pkg/a.py", b"X = 1\n")], [])

    assert lr._classify_internal_index_rel("../escape.py") is None
    assert lr._classify_internal_index_rel("scripts/_internal/pkg/readme.md") is None


@pytest.mark.fast
def test_lock_refreeze_mutex_includes_index_and_disk_seal_coherence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from _internal.nk_common.governance_seal import write_governance_lock_seal

    # Kill M2 boundary mutants: Windows case-folding on _build_gov_extra_map_nc & len("scripts/")==8
    gmap = lr._build_gov_extra_map_nc(("../Ruff.TOML",))
    if sys.platform == "win32":
        assert "../ruff.toml" in gmap and gmap["../ruff.toml"] == "../Ruff.TOML"
    assert lr._map_rel_to_lock_keys(tmp_path, "scripts/") == {}

    # R1-P2-05: acquire_impacted_oracle_mutexes includes internal_integrity_index.json
    gov_lf = _seed_gov_repo(tmp_path)
    idx_file = tmp_path / "nk_tracking" / "internal_integrity_index.json"
    idx_file.write_text(json.dumps({"schema_version": "1.0.0-Generation", "total_files": 0, "files": {}}), encoding="utf-8")
    with lr.acquire_impacted_oracle_mutexes(tmp_path, ["scripts/_internal/nk_common/x.py"]) as held:
        assert "governance_lock.json" in held
        assert "internal_integrity_index.json" in held

    # R1-P2-06: explicit governance_lock.json + modified governance_seal.py on disk stays coherent
    ex06_dir = tmp_path / "ex06"
    ex06_dir.mkdir()
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06_dir))
    seal_fp = tmp_path / "scripts" / "_internal" / "nk_common" / "governance_seal.py"
    seal_fp.write_text('GOV_LOCK_EXTRA_REPO_FILES = ("../ruff.toml",)\n', encoding="utf-8")
    fmap = {
        "a.py": compute_lf_sha256(tmp_path / "scripts" / "a.py"),
        "_internal/nk_common/governance_seal.py": compute_lf_sha256(seal_fp),
        "../ruff.toml": compute_lf_sha256(tmp_path / "ruff.toml"),
    }
    gov_lf.write_text(json.dumps({"schema_version": "gov-manifest-v2", "target": "../scripts", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    assert write_governance_lock_seal(tmp_path, gov_lf, ex06_root=ex06_dir).get("passed") is True
    assert lr.is_explicitly_promoted_lock_coherent(tmp_path, "governance_lock.json", ["nk_tracking/governance_lock.json", "scripts/_internal/nk_common/governance_seal.py"], []) is True

    # _apply_single_lock_refreeze also honors on-disk GOV_LOCK_EXTRA_REPO_FILES and prunes stale ../old_extra.toml
    stale_map = {**fmap, "../old_extra.toml": compute_lf_sha256(tmp_path / "old_extra.toml")}
    gov_lf.write_text(json.dumps({"schema_version": "gov-manifest-v2", "target": "../scripts", "files": stale_map, "combined_sha256": compute_combined_sha256(stale_map)}), encoding="utf-8")
    lr._apply_single_lock_refreeze(tmp_path, "governance_lock.json", gov_lf, ["scripts/_internal/nk_common/governance_seal.py"], [])
    refrozen_files = json.loads(gov_lf.read_text(encoding="utf-8"))["files"]
    assert "../ruff.toml" in refrozen_files and "../old_extra.toml" not in refrozen_files


@pytest.mark.fast
def test_lock_refreeze_disk_seal_parent_reparse_and_followup_batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from _internal.nk_common.governance_seal import write_governance_lock_seal

    gov_lf = _seed_gov_repo(tmp_path)
    ex06_dir = tmp_path / "ex06_r3"
    ex06_dir.mkdir()
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06_dir))
    seal_fp = tmp_path / "scripts" / "_internal" / "nk_common" / "governance_seal.py"
    seal_fp.write_text('GOV_LOCK_EXTRA_REPO_FILES = ("../ruff.toml",)\n', encoding="utf-8")
    fmap = {
        "a.py": compute_lf_sha256(tmp_path / "scripts" / "a.py"),
        "_internal/nk_common/governance_seal.py": compute_lf_sha256(seal_fp),
        "../ruff.toml": compute_lf_sha256(tmp_path / "ruff.toml"),
    }
    gov_lf.write_text(json.dumps({"schema_version": "gov-manifest-v2", "target": "../scripts", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}), encoding="utf-8")
    assert write_governance_lock_seal(tmp_path, gov_lf, ex06_root=ex06_dir).get("passed") is True

    # R2-LOG-01 & R3-LOG-01: follow-up batch touching ONLY ruff.toml passes pre-swap even when pytest.ini exists on disk
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    assert lr.verify_impacted_locks_pre_swap(tmp_path, ["ruff.toml"], has_valid_gov_token=True) == {"governance_lock.json": True}
    with lr.acquire_impacted_oracle_mutexes(tmp_path, ["ruff.toml"]) as held:
        assert "governance_lock.json" in held
    new_ruff = b"line-length = 120\n"
    entries = prepare_refrozen_lock_payloads(tmp_path, [("ruff.toml", new_ruff)], [], pre_lock_valid=True, has_valid_gov_token=True)
    assert len(entries) == 1 and entries[0][0] == "governance_lock.json"
    assert json.loads(entries[0][3].decode("utf-8"))["files"]["../ruff.toml"] == compute_lf_sha256_bytes(new_ruff)
    (tmp_path / "ruff.toml").write_bytes(new_ruff)
    updated = lr.refreeze_impacted_locks_atomic(tmp_path, ["ruff.toml"], [], pre_lock_valid=True, has_valid_gov_token=True)
    assert updated == ["governance_lock.json"]
    assert json.loads(gov_lf.read_text(encoding="utf-8"))["files"]["../ruff.toml"] == compute_lf_sha256_bytes(new_ruff)

    # R2-SEC-01: parent-dir reparse on scripts/_internal/nk_common fails closed
    with monkeypatch.context() as mp:
        mp.setattr(lr, "_lr_is_reparse", lambda p: Path(p).name == "nk_common")
        with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED"):
            lr._resolve_disk_gov_extra(tmp_path)


@pytest.mark.fast
def test_lock_refreeze_pre_swap_disk_extra_and_reparse_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from _internal.nk_common.governance_seal import write_governance_lock_seal

    gov_lf = _seed_gov_repo(tmp_path)
    ex06_dir = tmp_path / "ex06_r4"
    ex06_dir.mkdir()
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06_dir))
    seal_fp = tmp_path / "scripts" / "_internal" / "nk_common" / "governance_seal.py"
    seal_fp.write_text('GOV_LOCK_EXTRA_REPO_FILES = ("../ruff.toml",)\n', encoding="utf-8")
    fmap_missing = {
        "a.py": compute_lf_sha256(tmp_path / "scripts" / "a.py"),
        "_internal/nk_common/governance_seal.py": compute_lf_sha256(seal_fp),
    }
    gov_lf.write_text(json.dumps({"schema_version": "gov-manifest-v2", "target": "../scripts", "files": fmap_missing, "combined_sha256": compute_combined_sha256(fmap_missing)}), encoding="utf-8")
    assert write_governance_lock_seal(tmp_path, gov_lf, ex06_root=ex06_dir).get("passed") is True

    # R3-LOG-01 fail-closed: missing ../ruff.toml fails pre-swap; scripts/ reparse aborts pre-swap & coherence
    with pytest.raises(TwoPhaseCommitError, match="PRE_SWAP_ORACLE_LOCK_INVALID"):
        lr.verify_impacted_locks_pre_swap(tmp_path, ["ruff.toml"], has_valid_gov_token=True)
    with monkeypatch.context() as mp:
        mp.setattr(lr, "scan_directory_lf_hashes", lambda _d: (_ for _ in ()).throw(ValueError("Symlink o reparse point vietato")))
        with pytest.raises(TwoPhaseCommitError, match="PRE_SWAP_ORACLE_LOCK_REPARSE"):
            lr.verify_impacted_locks_pre_swap(tmp_path, ["ruff.toml"], has_valid_gov_token=True)
        assert lr.is_explicitly_promoted_lock_coherent(tmp_path, "governance_lock.json", ["nk_tracking/governance_lock.json"], []) is False

    # Explicit coherence returns False on committed hash mismatch; oracle_lock.json pre-swap exercises _get_hash_target_files
    assert lr.is_explicitly_promoted_lock_coherent(tmp_path, "governance_lock.json", ["nk_tracking/governance_lock.json", "ruff.toml"], []) is False
    tdir = tmp_path / "tests"
    tdir.mkdir(exist_ok=True)
    tdoc = tdir / "test_demo.py"
    tdoc.write_text("def test_ok(): assert True\n", encoding="utf-8")
    omap = {"test_demo.py": compute_lf_sha256(tdoc)}
    (tmp_path / "nk_tracking" / "oracle_lock.json").write_text(json.dumps({"schema_version": "oracle-manifest-v1", "target": "../tests", "files": omap, "combined_sha256": compute_combined_sha256(omap)}), encoding="utf-8")
    assert lr.verify_impacted_locks_pre_swap(tmp_path, ["tests/test_demo.py"]) == {"oracle_lock.json": True}


@pytest.mark.fast
def test_governance_seal_extra_files_covers_agents_and_codeshape_ssot() -> None:
    assert len(GOV_LOCK_EXTRA_REPO_FILES) == 33
    assert len(set(GOV_LOCK_EXTRA_REPO_FILES)) == 33
    agents_dir = HUB_ROOT / ".agents"
    expected_agents = {f"../{fp.relative_to(HUB_ROOT).as_posix()}" for fp in agents_dir.rglob("*") if fp.is_file() and "__pycache__" not in fp.parts}
    assert expected_agents
    assert sorted(expected_agents - set(GOV_LOCK_EXTRA_REPO_FILES)) == []
    for rel in (
        "../nk_genome/configs/code_shape_policy.json",
        "../nk_genome/configs/presets/ruff_nk_v3.toml",
        "../ruff.toml",
        "../.agents/rules/code_shape_and_hygiene.md",
    ):
        assert rel in GOV_LOCK_EXTRA_REPO_FILES


@pytest.mark.fast
def test_governance_lock_seals_all_existing_extra_repo_files() -> None:
    gov_lock = HUB_ROOT / "nk_tracking" / "governance_lock.json"
    seal_fp = HUB_ROOT / "scripts" / "_internal" / "nk_common" / "governance_seal.py"
    expected_on_disk = [rel for rel in GOV_LOCK_EXTRA_REPO_FILES if (HUB_ROOT / "scripts" / rel).resolve().is_file()]
    assert len(expected_on_disk) == 33
    assert lr._extract_gov_extra_files_from_source(seal_fp.read_bytes()) == GOV_LOCK_EXTRA_REPO_FILES
    if gov_lock.is_file():
        locked_files = json.loads(gov_lock.read_text(encoding="utf-8-sig"))["files"]
        if locked_files.get("_internal/nk_common/governance_seal.py") == compute_lf_sha256(seal_fp):
            assert [rel for rel in expected_on_disk if rel not in locked_files] == []
            return
    collected = collect_extra_governance_tcb_hashes(HUB_ROOT)
    assert sorted(collected) == sorted(expected_on_disk)
    assert "../ruff.toml" in collected and "../.agents/rules/code_shape_and_hygiene.md" in collected


@pytest.mark.fast
def test_tier_classifier_enforces_tier_c_for_ruff_toml() -> None:
    assert "ruff.toml" in TIER_C_EXACT
    result = classify_staging_tier(HUB_ROOT, ["ruff.toml"])
    assert result["effective_tier"] == "TIER_C" and "ruff.toml" in result["tier_c_paths"]


@pytest.mark.integration
def test_lock_refreeze_isolated_stdlib_import() -> None:
    smoke_code = (
        f"import sys; sys.path.insert(0, {str(Path(lr.__file__).resolve().parents[2])!r}); "
        "import _internal.win32_2pc_engine.lock_refreeze as m; "
        "assert 'pydantic' not in sys.modules; "
        "assert '_internal.nk_session_handoff' not in sys.modules; "
        "print('STDLIB_OK', m.REFREEZABLE_LOCKS)"
    )
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", "-c", smoke_code], capture_output=True, text=True, timeout=15, check=False)
    assert proc.returncode == 0 and "STDLIB_OK" in proc.stdout, proc.stderr


_POLICY_REL = "nk_genome/configs/code_shape_policy.json"
_BASELINE_REL = "nk_tracking/arch_baseline.json"
_ERR_REG = "CODE_SHAPE_RATCHET_REGRESSION"
_ERR_JSON = "CODE_SHAPE_RATCHET_INVALID_JSON"


def _staged_entry(root: Path, rel_posix: str, raw_bytes: bytes) -> tuple[Path, Path, Path, bytes, str]:
    rel_path = Path(rel_posix)
    return (root / ".staging" / rel_path, rel_path, root / rel_path, raw_bytes, "0" * 64)


def _run_ratchet(root: Path, specs: list[tuple[str, bytes]], deletions: tuple | list = ()) -> None:
    entries = [_staged_entry(root, rel_posix, raw_bytes) for rel_posix, raw_bytes in specs]
    canary_preswap.run_code_shape_preswap_ratchet(root, entries, validated_deletions=deletions)


def _write_policy_file(root: Path, payload: dict | None = None) -> Path:
    policy_path = root / _POLICY_REL
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    data = payload if payload is not None else {"schema_version": "nk-code-shape-v3.1", "profiles": {}}
    policy_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return policy_path


def _build_procedural_lines(line_count: int) -> bytes:
    header = "def run_step(item: int) -> int:\n    print(item)\n    return item\n"
    return (header + "VALUE = 1\n" * max(1, line_count - 3)).encode("utf-8")


def _build_high_cogc_source(extra_branches: int = 0) -> bytes:
    base = (
        "def heavy_brancher(values: list[int]) -> int:\n    total = 0\n    for item in values:\n"
        "        if item > 0:\n            if item % 2 == 0:\n                if item > 10:\n"
        "                    total += item\n            elif item > 5:\n                total += 1\n"
        "        if item < 0:\n            if item < -10:\n                total -= item\n"
    )
    extra = "".join(f"        if item == {offset + 100}:\n            total += 1\n" for offset in range(extra_branches))
    return (base + extra + "    return total\n").encode("utf-8")


@pytest.mark.fast
def test_code_shape_preswap_noop_clean_and_violations(tmp_path: Path) -> None:
    oversized = _build_procedural_lines(760)
    _run_ratchet(tmp_path, [("scripts/oversized.py", oversized)])

    _write_policy_file(tmp_path)
    _run_ratchet(
        tmp_path,
        [
            ("./scripts/clean_ok.py", b"VALUE = 1\n"),
            ("docs/note.md", b"# readme\n"),
            ("scripts/__pycache__/cached.py", oversized),
            ("root_only.py", oversized),
        ],
    )
    _run_ratchet(tmp_path, [("docs/only_doc.md", b"ok\n")])

    for rel, raw, suffix in (
        ("scripts/too_long.py", oversized, "CS-MAX-LINES"),
        ("scripts/heavy.py", _build_high_cogc_source(), "CS-MAX-COGC"),
        ("scripts/bad_utf8.py", b"\xff\xfe\x80", "CS-UTF8-DECODE"),
    ):
        with pytest.raises(TwoPhaseCommitError, match=f"{_ERR_REG}.*{suffix}"):
            _run_ratchet(tmp_path, [(rel, raw)])


@pytest.mark.fast
def test_code_shape_preswap_baseline_grandfathered_and_regression(tmp_path: Path) -> None:
    from _internal.nk_common.code_shape import generate_baseline

    _write_policy_file(tmp_path)
    legacy_path = tmp_path / "scripts" / "legacy_heavy.py"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_bytes = _build_high_cogc_source(extra_branches=0)
    legacy_path.write_bytes(legacy_bytes)
    baseline_path = tmp_path / _BASELINE_REL
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(json.dumps(generate_baseline(tmp_path, scan_dirs=("scripts",)), indent=2), encoding="utf-8")

    _run_ratchet(tmp_path, [("scripts/legacy_heavy.py", legacy_bytes)])
    with pytest.raises(TwoPhaseCommitError, match=_ERR_REG):
        _run_ratchet(tmp_path, [("scripts/legacy_heavy.py", _build_high_cogc_source(extra_branches=1))])
    with pytest.raises(TwoPhaseCommitError, match=_ERR_REG):
        _run_ratchet(tmp_path, [("scripts/legacy_heavy.py", legacy_bytes)], [(_BASELINE_REL, baseline_path)])
    many_bad = [(f"scripts/bad_{index}.py", _build_procedural_lines(760)) for index in range(6)]
    with pytest.raises(TwoPhaseCommitError, match=r"\(\+1 more\)"):
        _run_ratchet(tmp_path, many_bad)


@pytest.mark.fast
def test_code_shape_preswap_staged_policy_corrupt_and_reparse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    strict_policy = {"schema_version": "nk-code-shape-v3.1", "profiles": {"control-plane": {"max_formatted_lines": {"value": 10}}}}
    policy_bytes = json.dumps(strict_policy).encode("utf-8")
    medium_py = _build_procedural_lines(15)
    with pytest.raises(TwoPhaseCommitError, match=f"{_ERR_REG}.*CS-MAX-LINES"):
        _run_ratchet(tmp_path, [(_POLICY_REL, policy_bytes), ("scripts/medium.py", medium_py)])

    staged_viol = {"rule_id": "CS-MAX-LINES", "symbol_name": None, "line_number": 11, "message": "15 > 10."}
    staged_bl = json.dumps({"files": {"scripts/medium.py": {"lines": 15, "bytes": len(medium_py), "violations": [staged_viol]}}}).encode("utf-8")
    _run_ratchet(tmp_path, [(_POLICY_REL, policy_bytes), (_BASELINE_REL, staged_bl), ("scripts/medium.py", medium_py)])

    with pytest.raises(TwoPhaseCommitError, match=_ERR_JSON):
        _run_ratchet(tmp_path, [(_POLICY_REL, b"{bad")])
    policy_fp = _write_policy_file(tmp_path)
    for bad_text in ("[]", json.dumps({"profiles": "bad"})):
        policy_fp.write_text(bad_text, encoding="utf-8")
        with pytest.raises(TwoPhaseCommitError, match=_ERR_JSON):
            _run_ratchet(tmp_path, [("scripts/ok.py", b"X = 1\n")])
    _write_policy_file(tmp_path)
    with pytest.raises(TwoPhaseCommitError, match=_ERR_JSON):
        _run_ratchet(tmp_path, [(_BASELINE_REL, b'{"files":"bad"}'), ("scripts/ok.py", b"X = 1\n")])
    with monkeypatch.context() as mp:
        mp.setattr(canary_preswap, "is_reparse_entry", lambda path_obj: Path(path_obj).name == "code_shape_policy.json")
        with pytest.raises(TwoPhaseCommitError, match="CODE_SHAPE_RATCHET_REPARSE"):
            _run_ratchet(tmp_path, [("scripts/ok.py", b"X = 1\n")])


@pytest.mark.fast
def test_code_shape_preswap_external_app_and_promote_integration(tmp_path: Path) -> None:
    app_repo = tmp_path / "ext_app"
    (app_repo / "src_app").mkdir(parents=True)
    (app_repo / "nk_project.json").write_text('{"name": "demo_app"}\n', encoding="utf-8")
    _write_policy_file(app_repo)
    _run_ratchet(app_repo, [("src_app/service.py", b"VALUE = 1\n"), ("scripts/ignored_in_app.py", _build_procedural_lines(760))])
    with pytest.raises(TwoPhaseCommitError, match=f"{_ERR_REG}.*CS-MAX-LINES"):
        _run_ratchet(app_repo, [("src_app/router.py", _build_procedural_lines(460))])

    hub_repo = tmp_path / "hub_promote"
    _write_policy_file(hub_repo)
    clean_stg = hub_repo / ".staging" / "scripts" / "clean_mod.py"
    clean_stg.parent.mkdir(parents=True, exist_ok=True)
    clean_stg.write_text("VALUE = 42\n", encoding="utf-8")
    result = promote_staging_to_production(repo_root=hub_repo, cleanup_staging=True)
    assert (result["status"], (hub_repo / "scripts" / "clean_mod.py").read_text(encoding="utf-8")) == ("SUCCESS", "VALUE = 42\n")

    bad_stg = hub_repo / ".staging" / "scripts" / "bad_mod.py"
    bad_stg.parent.mkdir(parents=True, exist_ok=True)
    bad_stg.write_bytes(_build_procedural_lines(760))
    with pytest.raises(TwoPhaseCommitError, match=_ERR_REG):
        promote_staging_to_production(repo_root=hub_repo, cleanup_staging=True)
    assert not (hub_repo / "scripts" / "bad_mod.py").exists()


@pytest.mark.integration
def test_canary_preswap_and_promoter_isolated_stdlib_import(tmp_path: Path) -> None:
    _write_policy_file(tmp_path)
    scripts_dir = str(Path(canary_preswap.__file__).resolve().parents[2])
    smoke_code = (
        f"import sys; from pathlib import Path; sys.path.insert(0, {scripts_dir!r}); "
        "import _internal.win32_2pc_engine.canary_preswap as canary; "
        "import _internal.win32_2pc_engine.promoter as promoter; "
        f"root = Path({str(tmp_path)!r}); "
        "canary.run_code_shape_preswap_ratchet(root, [(None, Path('scripts/ok.py'), None, b'X = 1\\n', '0' * 64)]); "
        "assert hasattr(promoter, 'run_code_shape_preswap_ratchet'); "
        "assert 'pydantic' not in sys.modules; print('STDLIB_RAT_OK')"
    )
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", "-c", smoke_code], capture_output=True, text=True, timeout=15, check=False)
    assert (proc.returncode, "STDLIB_RAT_OK" in proc.stdout) == (0, True), proc.stderr


@pytest.mark.fast
def test_ex06_extra_tcb_files_tier_c_and_promote_blocked(tmp_path: Path) -> None:
    assert (".agents/skills/" in TIER_C_PREFIXES, ".agents/skills/" not in _TIER_B_PREFIXES) == (True, True)
    assert (".agents/workflows/" in TIER_C_PREFIXES, ".github/workflows/" in TIER_C_PREFIXES) == (True, True)
    assert ".agents/skills.json" in TIER_C_EXACT
    sealed_rels = [item.removeprefix("../") for item in GOV_LOCK_EXTRA_REPO_FILES]
    extra_rels = list(dict.fromkeys([
        *sealed_rels, ".agents/skills/NK-Security-Auditor/SKILL.md", ".agents/workflows/swarm.md",
        ".agents/skills.json", ".github/workflows/ci.yml",
    ]))
    tier_res = classify_staging_tier(HUB_ROOT, extra_rels)
    assert (tier_res["effective_tier"], set(tier_res["tier_c_paths"])) == ("TIER_C", set(extra_rels))
    assert (tier_res["tier_b_paths"], tier_res["tier_a_paths"]) == ([], [])
    assert [rel for rel in extra_rels if not is_protected_governance_path(rel, repo_root=HUB_ROOT)] == []
    assert is_protected_governance_path("docs/plain_note.md", repo_root=HUB_ROOT) is False

    for idx, target_rel in enumerate((".agents/skills/NK-Security-Auditor/SKILL.md", ".agents/workflows/swarm.md")):
        repo_dir = tmp_path / f"hub_ex06_{idx}"
        staged_fp = repo_dir / ".staging" / target_rel
        staged_fp.parent.mkdir(parents=True, exist_ok=True)
        staged_fp.write_text("# tampered\n", encoding="utf-8")
        with pytest.raises(TwoPhaseCommitError):
            promote_staging_to_production(repo_root=repo_dir, allow_governance_override=False)
        assert not (repo_dir / target_rel).exists()


@pytest.mark.fast
def test_arch_baseline_tier_c_and_protected_hub_and_external(tmp_path: Path) -> None:
    assert _BASELINE_REL in TIER_C_EXACT
    hub_cls = classify_staging_tier(HUB_ROOT, [_BASELINE_REL])
    assert (hub_cls["effective_tier"], _BASELINE_REL in hub_cls["tier_c_paths"]) == ("TIER_C", True)

    app_repo = tmp_path / "ext_arch_app"
    (app_repo / "src_app").mkdir(parents=True)
    (app_repo / "nk_project.json").write_text('{"name": "demo"}\n', encoding="utf-8")
    ext_cls = classify_staging_tier(app_repo, [_BASELINE_REL, "arch_baseline.json"])
    assert (ext_cls["repo_role"], ext_cls["effective_tier"]) == ("EXTERNAL_APP", "TIER_C")
    assert set(ext_cls["tier_c_paths"]) == {_BASELINE_REL, "arch_baseline.json"}
    ext_ruff = classify_staging_tier(app_repo, ["backend/ruff.toml"])
    assert (ext_ruff["repo_role"], ext_ruff["effective_tier"], ext_ruff["tier_c_paths"]) == ("EXTERNAL_APP", "TIER_C", ["backend/ruff.toml"])
    assert (
        is_protected_governance_path(_BASELINE_REL, repo_root=HUB_ROOT),
        is_protected_governance_path(_BASELINE_REL, repo_root=app_repo),
        is_protected_governance_path("arch_baseline.json", repo_root=app_repo),
        is_protected_governance_path("src_app/main.py", repo_root=app_repo),
    ) == (True, False, False, False)

    hub_tmp = tmp_path / "hub_arch_block"
    staged_bl = hub_tmp / ".staging" / _BASELINE_REL
    staged_bl.parent.mkdir(parents=True, exist_ok=True)
    staged_bl.write_text('{"files": {}}\n', encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError):
        promote_staging_to_production(repo_root=hub_tmp, allow_governance_override=False)
    assert not (hub_tmp / _BASELINE_REL).exists()


def _post_hook_item(command_text: str) -> dict:
    return {"matcher": "write_file", "hooks": [{"type": "command", "command": command_text, "timeout": 5}]}


def _make_hooks_payload(post_value: object) -> bytes:
    pre_cmd = "python -I -S -B -u ../../../scripts/nk_hook_gate.py write-gate --event PreToolUse --native-contract"
    gate: dict = {"enabled": True, "PreToolUse": [{"matcher": "write_file|edit_file|run_command", "hooks": [{"type": "command", "command": pre_cmd}]}]}
    if post_value is not None:
        gate["PostToolUse"] = post_value
    return json.dumps({"nk-gate": gate}).encode("utf-8")


@pytest.mark.fast
def test_hooks_canary_validates_posttooluse_contracts() -> None:
    gate_script = "../../../scripts/nk_hook_gate.py"
    valid_cmd = f"python -I -S -B -u {gate_script} post-tool-use --event PostToolUse --native-contract"
    valid_item = _post_hook_item(valid_cmd)
    direct_item = {"matcher": "write_file", "command": "scripts/nk_hook_gate.py post-tool-use --event PostToolUse"}
    disabled_item = {"enabled": False, "hooks": [{"type": "command", "command": "evil.py"}]}
    rel = ".agents/plugins/nk-gate/hooks.json"

    for good_post in (None, [valid_item], [direct_item], [disabled_item, direct_item]):
        _assert_hooks_json_preserves_pretooluse([(None, rel, None, _make_hooks_payload(good_post))], ())

    evil_item = _post_hook_item("python -I -S -B -u evil.py post-tool-use --event PostToolUse")
    bad_cases = (
        [],
        ["not-a-dict"],
        [disabled_item],
        [{"matcher": "write_file", "hooks": []}],
        [_post_hook_item(f"{valid_cmd}; whoami")],
        [evil_item],
        [valid_item, evil_item],
        [_post_hook_item(f"python {gate_script} post-tool-use --event PreToolUse")],
        [_post_hook_item(f'python {gate_script} "post-tool-use')],
        [_post_hook_item(f"python -I -S -B -u {gate_script} write-gate --target post-tool-use --event PostToolUse --native-contract")],
        [_post_hook_item(f"python {gate_script}")],
        [_post_hook_item('""')],
    )
    for bad_post in bad_cases:
        with pytest.raises(TwoPhaseCommitError, match="TIER_REDLINE_POSTTOOLUSE_INVALID"):
            _assert_hooks_json_preserves_pretooluse([(None, rel, None, _make_hooks_payload(bad_post))], ())


@pytest.mark.fast
def test_preswap_mutant_boundaries_targets_and_tier_c_canary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = canary_preswap._collect_staged_py_targets(
        [
            _staged_entry(tmp_path, "scripts.py", b"A = 1\n"),
            _staged_entry(tmp_path, "scripts/ok.py", b"B = 2\n"),
            _staged_entry(tmp_path, "scripts/sub/deep.py", b"C = 3\n"),
        ],
        frozenset({"scripts", "scripts.py"}),
    )
    assert [rel for rel, _ in found] == ["scripts/ok.py", "scripts/sub/deep.py"]

    calls: list[str] = []
    monkeypatch.setattr(promoter_mod, "run_hook_preswap_canary", lambda *_args, **_kw: calls.append("hook"))
    monkeypatch.setattr(promoter_mod, "run_golden_core_preswap_canary", lambda *_args, **kw: calls.append(f"golden:{kw.get('is_tier_c')}"))
    monkeypatch.setattr(promoter_mod, "run_code_shape_preswap_ratchet", lambda *_args, **_kw: calls.append("shape"))
    base_kw = {"post_commit_consolidate": False, "has_valid_gov_token": False, "attested_tier_b": False, "to_promote": []}

    promoter_mod._verify_preswap_locks_and_canary(tmp_path, [], dry_run=False, attested_tier_c=False, **base_kw)
    assert calls == ["hook", "golden:False", "shape"]
    calls.clear()
    promoter_mod._verify_preswap_locks_and_canary(tmp_path, [], dry_run=False, attested_tier_c=True, **base_kw)
    assert calls == ["golden:True", "shape"]
    calls.clear()
    promoter_mod._verify_preswap_locks_and_canary(tmp_path, [], dry_run=True, attested_tier_c=False, **base_kw)
    assert calls == []
