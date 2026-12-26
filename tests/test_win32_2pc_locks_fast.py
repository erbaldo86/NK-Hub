# -*- coding: utf-8 -*-
"""
Domain suite: Win32 2PC hooks canary, tier classifier, pinned_subset oracle_lock, governance_seal.
"""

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
from _internal.nk_common.oracle_lock import (
    compute_combined_sha256,
    compute_lf_sha256,
    compute_lf_sha256_bytes,
    verify_oracle_lock_manifest,
)
from _internal.win32_2pc_engine import lock_refreeze as lr
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
from _internal.win32_2pc_engine.guards_ratchet import _prepare_preloaded_for_stg_v3
from _internal.win32_2pc_engine.lock_refreeze import (
    _apply_single_lock_refreeze,
    _is_pinned_subset_lock,
    prepare_refrozen_lock_payloads,
)


@pytest.mark.fast
def test_oracle_lock_pinned_subset_ignores_unpinned_files(tmp_path: Path) -> None:
    tdir = tmp_path / "tests"
    tdir.mkdir()
    p0 = tdir / "test_g0_p0_fast.py"
    p0.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    fmap = {"test_g0_p0_fast.py": compute_lf_sha256(p0)}
    lf = tmp_path / "oracle_lock.json"
    lf.write_text(
        json.dumps(
            {
                "mode": "pinned_subset",
                "target": "tests",
                "files": fmap,
                "combined_sha256": compute_combined_sha256(fmap),
            }
        ),
        encoding="utf-8",
    )
    (tdir / "test_new_domain_fast.py").write_text(
        "def test_new():\n    assert 1 == 1\n", encoding="utf-8"
    )
    res = verify_oracle_lock_manifest(lf, tdir)
    assert res["passed"] is True and res["mismatches"] == []
    # HUB-SEC-006: governance_lock.json must NEVER honor mode=pinned_subset
    gov_lf = tmp_path / "governance_lock.json"
    gov_lf.write_text(
        json.dumps(
            {
                "mode": "pinned_subset",
                "target": "tests",
                "files": fmap,
                "combined_sha256": compute_combined_sha256(fmap),
            }
        ),
        encoding="utf-8",
    )
    assert _is_pinned_subset_lock(gov_lf) is False
    gov_res = verify_oracle_lock_manifest(gov_lf, tdir, require_hmac=False)
    assert gov_res["passed"] is False and any(
        "added:test_new_domain_fast.py" in m for m in gov_res["mismatches"]
    )
    # HUB-SEC-006: holdout_verify rejects mode downgrade between prod and sandbox
    sb_lf = tmp_path / "sb_oracle_lock.json"
    sb_lf.write_text(
        json.dumps(
            {
                "mode": "strict",
                "target": "tests",
                "files": fmap,
                "combined_sha256": compute_combined_sha256(fmap),
            }
        ),
        encoding="utf-8",
    )
    _, pair_errs = _load_and_compare_lock_pair("oracle_lock.json", lf, sb_lf)
    assert any("alterato in sandbox" in e for e in pair_errs)
    p0.write_text("def test_ok():\n    assert False\n", encoding="utf-8")
    res_bad = verify_oracle_lock_manifest(lf, tdir)
    assert res_bad["passed"] is False and any(
        "modified:test_g0_p0_fast.py" in m for m in res_bad["mismatches"]
    )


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
    lf.write_text(
        json.dumps(
            {
                "mode": "pinned_subset",
                "target": "tests",
                "files": fmap,
                "combined_sha256": compute_combined_sha256(fmap),
            }
        ),
        encoding="utf-8",
    )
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
        assert (
            verify_oracle_lock_manifest(hl_path, HUB_ROOT / "nk_tracking/oracle_holdout")["passed"]
            is True
        )
        return
    # Inside stripped DAST shadow sandbox, verify manifest verification behavior on a synthetic
    # lock.
    assert not ol_path.exists()
    tdir = tmp_path / "tests_sb"
    tdir.mkdir()
    sample = tdir / "test_sb.py"
    sample.write_text("def test_x():\n    assert 1 == 1\n", encoding="utf-8")
    fmap = {"test_sb.py": compute_lf_sha256(sample)}
    syn_lock = tmp_path / "oracle_lock.json"
    syn_lock.write_text(
        json.dumps(
            {"target": "tests_sb", "files": fmap, "combined_sha256": compute_combined_sha256(fmap)}
        ),
        encoding="utf-8",
    )
    assert verify_oracle_lock_manifest(syn_lock, tdir)["passed"] is True


@pytest.mark.fast
def test_governance_seal_promoter_and_mutex_behavioral(tmp_path: Path) -> None:
    from _internal.nk_common.governance_seal import (
        has_forbidden_inline_hmac,
        is_extra_governance_tcb_rel,
    )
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
    _assert_repo_not_readonly_online(
        tmp_path / "ok_repo", tmp_path / "ok_repo", tmp_path / "ok_repo" / ".staging"
    )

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
    gov_lf.write_text(
        json.dumps(
            {
                "schema_version": "gov-manifest-v2",
                "target": "../scripts",
                "files": fmap,
                "combined_sha256": compute_combined_sha256(fmap),
            }
        ),
        encoding="utf-8",
    )
    return gov_lf


@pytest.mark.fast
def test_lock_refreeze_dynamic_gov_extra_from_staged_seal(tmp_path: Path) -> None:
    _seed_gov_repo(tmp_path)
    staged_seal = (
        "from typing import Tuple\n"
        "GOV_LOCK_EXTRA_REPO_FILES: Tuple[str, ...] = (\n"
        '    "../ruff.toml",\n'
        '    "../new_staged.toml",\n'
        '    "../del_extra.toml",\n'
        '    "../absent_optional.toml",\n'
        ")\n"
    ).encode("utf-8")
    new_bytes = b"fresh = 1\r\n"
    entries = prepare_refrozen_lock_payloads(
        tmp_path,
        [
            ("scripts/_internal/nk_common/governance_seal.py", staged_seal),
            ("new_staged.toml", new_bytes),
        ],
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
    assert lr._extract_gov_extra_files_from_source(
        b'GOV_LOCK_EXTRA_REPO_FILES = ("../plain.toml",)\n'
    ) == ("../plain.toml",)
    assert (
        lr._extract_gov_extra_files_from_source(b"GOV_LOCK_EXTRA_REPO_FILES = dynamic_var\n")
        is None
    )
    assert lr._extract_gov_extra_files_from_source(b"def broken(:\n") is None
    assert lr._extract_gov_extra_files_from_source(b"OTHER = 1\n") is None
    assert (
        lr._extract_gov_extra_files_from_source(
            b'GOV_LOCK_EXTRA_REPO_FILES = ("no_parent.toml",)\n'
        )
        is None
    )
    assert lr._extract_gov_extra_files_from_source(b"GOV_LOCK_EXTRA_REPO_FILES = 123\n") is None

    no_seal = prepare_refrozen_lock_payloads(
        tmp_path, [("scripts/a.py", b"X = 2\n")], [], pre_lock_valid=True, has_valid_gov_token=True
    )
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
    fallback_files, from_stg = lr._resolve_gov_extra_files(
        [("scripts/_internal/nk_common/governance_seal.py", b"def broken(:\n")]
    )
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
            "scripts/_internal/pkg/mod_a.py": {
                "kind": "internal",
                "package": "pkg",
                "sha256": "0" * 64,
                "loc": 1,
            },
            "scripts/_internal/pkg/mod_del.py": {
                "kind": "internal",
                "package": "pkg",
                "sha256": "1" * 64,
                "loc": 1,
            },
        },
    }
    idx_file.write_text(json.dumps(seed_idx, indent=2) + "\n", encoding="utf-8")

    mod_a_bytes = b"A = 1\r\nB = 2\r\n"
    schema_bytes = b"S = 3\n"
    entries = prepare_refrozen_lock_payloads(
        tmp_path,
        [
            ("scripts/_internal/pkg/mod_a.py", mod_a_bytes),
            ("scripts/schemas/sc.py", schema_bytes),
            ("README.md", b"hi\n"),
        ],
        ["scripts/_internal/pkg/mod_del.py", "docs/note.md"],
        pre_lock_valid=True,
        has_valid_gov_token=True,
    )
    assert len(entries) == 1 and entries[0][0] == "internal_integrity_index.json"
    raw_idx = entries[0][3]
    assert raw_idx.endswith(b"\n")
    parsed = json.loads(raw_idx.decode("utf-8"))
    assert parsed["schema_version"] == "1.0.0-Generation" and parsed["total_files"] == 2
    assert list(parsed["files"].keys()) == [
        "scripts/_internal/pkg/mod_a.py",
        "scripts/schemas/sc.py",
    ]
    assert parsed["files"]["scripts/_internal/pkg/mod_a.py"] == {
        "kind": "internal",
        "package": "pkg",
        "sha256": compute_lf_sha256_bytes(mod_a_bytes),
        "loc": 2,
    }
    assert parsed["files"]["scripts/schemas/sc.py"] == {
        "kind": "schema",
        "package": "schemas",
        "sha256": compute_lf_sha256_bytes(schema_bytes),
        "loc": 1,
    }
    assert (
        prepare_refrozen_lock_payloads(
            tmp_path,
            [("README.md", b"x\n"), ("scripts/top.py", b"Y = 1\n")],
            [],
            pre_lock_valid=True,
            has_valid_gov_token=True,
        )
        == []
    )
    assert (
        prepare_refrozen_lock_payloads(
            tmp_path,
            [
                ("scripts/_internal/pkg/mod_a.py", mod_a_bytes),
                ("nk_tracking/internal_integrity_index.json", b"{}\n"),
            ],
            [],
            pre_lock_valid=True,
            has_valid_gov_token=True,
        )
        == []
    )


@pytest.mark.fast
def test_lock_refreeze_internal_index_errors_and_reparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "scripts" / "_internal" / "pkg").mkdir(parents=True)
    (tmp_path / "nk_tracking").mkdir()
    idx_file = tmp_path / "nk_tracking" / "internal_integrity_index.json"
    idx_file.write_text("{broken json", encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_FAILED"):
        prepare_refrozen_lock_payloads(
            tmp_path,
            [("scripts/_internal/pkg/a.py", b"X = 1\n")],
            [],
            pre_lock_valid=True,
            has_valid_gov_token=True,
        )

    idx_file.write_text(json.dumps({"files": "not_a_dict"}), encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError, match="invalid_schema"):
        prepare_refrozen_lock_payloads(
            tmp_path,
            [("scripts/_internal/pkg/a.py", b"X = 1\n")],
            [],
            pre_lock_valid=True,
            has_valid_gov_token=True,
        )

    idx_file.write_text(
        json.dumps({"schema_version": "1.0.0-Generation", "total_files": 0, "files": {}}),
        encoding="utf-8",
    )
    with monkeypatch.context() as mp:
        mp.setattr(lr, "_lr_is_reparse", lambda p: Path(p).name == "internal_integrity_index.json")
        with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED"):
            prepare_refrozen_lock_payloads(
                tmp_path,
                [("scripts/_internal/pkg/a.py", b"X = 1\n")],
                [],
                pre_lock_valid=True,
                has_valid_gov_token=True,
            )
        with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED"):
            lr._build_internal_integrity_index_entry(
                tmp_path, idx_file, [("scripts/_internal/pkg/a.py", b"X = 1\n")], []
            )

    assert lr._classify_internal_index_rel("../escape.py") is None
    assert lr._classify_internal_index_rel("scripts/_internal/pkg/readme.md") is None


@pytest.mark.fast
def test_lock_refreeze_mutex_includes_index_and_disk_seal_coherence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.nk_common.governance_seal import write_governance_lock_seal

    # Kill M2 boundary mutants: Windows case-folding on _build_gov_extra_map_nc & len("scripts/")==8
    gmap = lr._build_gov_extra_map_nc(("../Ruff.TOML",))
    if sys.platform == "win32":
        assert "../ruff.toml" in gmap and gmap["../ruff.toml"] == "../Ruff.TOML"
    assert lr._map_rel_to_lock_keys(tmp_path, "scripts/") == {}

    # R1-P2-05: acquire_impacted_oracle_mutexes includes internal_integrity_index.json
    gov_lf = _seed_gov_repo(tmp_path)
    idx_file = tmp_path / "nk_tracking" / "internal_integrity_index.json"
    idx_file.write_text(
        json.dumps({"schema_version": "1.0.0-Generation", "total_files": 0, "files": {}}),
        encoding="utf-8",
    )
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
    gov_lf.write_text(
        json.dumps(
            {
                "schema_version": "gov-manifest-v2",
                "target": "../scripts",
                "files": fmap,
                "combined_sha256": compute_combined_sha256(fmap),
            }
        ),
        encoding="utf-8",
    )
    assert write_governance_lock_seal(tmp_path, gov_lf, ex06_root=ex06_dir).get("passed") is True
    assert (
        lr.is_explicitly_promoted_lock_coherent(
            tmp_path,
            "governance_lock.json",
            ["nk_tracking/governance_lock.json", "scripts/_internal/nk_common/governance_seal.py"],
            [],
        )
        is True
    )

    # _apply_single_lock_refreeze also honors on-disk GOV_LOCK_EXTRA_REPO_FILES and prunes stale
    # ../old_extra.toml
    stale_map = {**fmap, "../old_extra.toml": compute_lf_sha256(tmp_path / "old_extra.toml")}
    gov_lf.write_text(
        json.dumps(
            {
                "schema_version": "gov-manifest-v2",
                "target": "../scripts",
                "files": stale_map,
                "combined_sha256": compute_combined_sha256(stale_map),
            }
        ),
        encoding="utf-8",
    )
    lr._apply_single_lock_refreeze(
        tmp_path,
        "governance_lock.json",
        gov_lf,
        ["scripts/_internal/nk_common/governance_seal.py"],
        [],
    )
    refrozen_files = json.loads(gov_lf.read_text(encoding="utf-8"))["files"]
    assert "../ruff.toml" in refrozen_files and "../old_extra.toml" not in refrozen_files


@pytest.mark.fast
def test_lock_refreeze_disk_seal_parent_reparse_and_followup_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    gov_lf.write_text(
        json.dumps(
            {
                "schema_version": "gov-manifest-v2",
                "target": "../scripts",
                "files": fmap,
                "combined_sha256": compute_combined_sha256(fmap),
            }
        ),
        encoding="utf-8",
    )
    assert write_governance_lock_seal(tmp_path, gov_lf, ex06_root=ex06_dir).get("passed") is True

    # R2-LOG-01 & R3-LOG-01: follow-up batch touching ONLY ruff.toml passes pre-swap even when
    # pytest.ini exists on disk
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    assert lr.verify_impacted_locks_pre_swap(tmp_path, ["ruff.toml"], has_valid_gov_token=True) == {
        "governance_lock.json": True
    }
    with lr.acquire_impacted_oracle_mutexes(tmp_path, ["ruff.toml"]) as held:
        assert "governance_lock.json" in held
    new_ruff = b"line-length = 120\n"
    entries = prepare_refrozen_lock_payloads(
        tmp_path, [("ruff.toml", new_ruff)], [], pre_lock_valid=True, has_valid_gov_token=True
    )
    assert len(entries) == 1 and entries[0][0] == "governance_lock.json"
    assert json.loads(entries[0][3].decode("utf-8"))["files"][
        "../ruff.toml"
    ] == compute_lf_sha256_bytes(new_ruff)
    (tmp_path / "ruff.toml").write_bytes(new_ruff)
    updated = lr.refreeze_impacted_locks_atomic(
        tmp_path, ["ruff.toml"], [], pre_lock_valid=True, has_valid_gov_token=True
    )
    assert updated == ["governance_lock.json"]
    assert json.loads(gov_lf.read_text(encoding="utf-8"))["files"][
        "../ruff.toml"
    ] == compute_lf_sha256_bytes(new_ruff)

    # R2-SEC-01: parent-dir reparse on scripts/_internal/nk_common fails closed
    with monkeypatch.context() as mp:
        mp.setattr(lr, "_lr_is_reparse", lambda p: Path(p).name == "nk_common")
        with pytest.raises(TwoPhaseCommitError, match="ORACLE_LOCK_REFREEZE_REPARSE_BLOCKED"):
            lr._resolve_disk_gov_extra(tmp_path)


@pytest.mark.fast
def test_lock_refreeze_pre_swap_disk_extra_and_reparse_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    gov_lf.write_text(
        json.dumps(
            {
                "schema_version": "gov-manifest-v2",
                "target": "../scripts",
                "files": fmap_missing,
                "combined_sha256": compute_combined_sha256(fmap_missing),
            }
        ),
        encoding="utf-8",
    )
    assert write_governance_lock_seal(tmp_path, gov_lf, ex06_root=ex06_dir).get("passed") is True

    # R3-LOG-01 fail-closed: missing ../ruff.toml fails pre-swap; scripts/ reparse aborts pre-swap &
    # coherence
    with pytest.raises(TwoPhaseCommitError, match="PRE_SWAP_ORACLE_LOCK_INVALID"):
        lr.verify_impacted_locks_pre_swap(tmp_path, ["ruff.toml"], has_valid_gov_token=True)
    with monkeypatch.context() as mp:
        mp.setattr(
            lr,
            "scan_directory_lf_hashes",
            lambda _d: (_ for _ in ()).throw(ValueError("Symlink o reparse point vietato")),
        )
        with pytest.raises(TwoPhaseCommitError, match="PRE_SWAP_ORACLE_LOCK_REPARSE"):
            lr.verify_impacted_locks_pre_swap(tmp_path, ["ruff.toml"], has_valid_gov_token=True)
        assert (
            lr.is_explicitly_promoted_lock_coherent(
                tmp_path, "governance_lock.json", ["nk_tracking/governance_lock.json"], []
            )
            is False
        )

    # Explicit coherence returns False on committed hash mismatch; oracle_lock.json pre-swap
    # exercises _get_hash_target_files
    assert (
        lr.is_explicitly_promoted_lock_coherent(
            tmp_path, "governance_lock.json", ["nk_tracking/governance_lock.json", "ruff.toml"], []
        )
        is False
    )
    tdir = tmp_path / "tests"
    tdir.mkdir(exist_ok=True)
    tdoc = tdir / "test_demo.py"
    tdoc.write_text("def test_ok(): assert True\n", encoding="utf-8")
    omap = {"test_demo.py": compute_lf_sha256(tdoc)}
    (tmp_path / "nk_tracking" / "oracle_lock.json").write_text(
        json.dumps(
            {
                "schema_version": "oracle-manifest-v1",
                "target": "../tests",
                "files": omap,
                "combined_sha256": compute_combined_sha256(omap),
            }
        ),
        encoding="utf-8",
    )
    assert lr.verify_impacted_locks_pre_swap(tmp_path, ["tests/test_demo.py"]) == {
        "oracle_lock.json": True
    }


@pytest.mark.integration
def test_lock_refreeze_isolated_stdlib_import() -> None:
    smoke_code = (
        f"import sys; sys.path.insert(0, {str(Path(lr.__file__).resolve().parents[2])!r}); "
        "import _internal.win32_2pc_engine.lock_refreeze as m; "
        "assert 'pydantic' not in sys.modules; "
        "assert '_internal.nk_session_handoff' not in sys.modules; "
        "print('STDLIB_OK', m.REFREEZABLE_LOCKS)"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", smoke_code],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0 and "STDLIB_OK" in proc.stdout, proc.stderr
