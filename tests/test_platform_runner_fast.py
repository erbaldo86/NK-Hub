# -*- coding: utf-8 -*-
"""Domain suite: Platform runner, NVMe mirror audits exclude, parallel shards, cov_combine, holdout
target.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_common import (
    catalog,
    cov_combine,
    grid_tia,
    nvme_base_cache,
    oracle_lock,
    pytest_parallel,
    release_packager,
)
from _internal.platform_runner import (
    _PREVIEW_MIRROR_PREFIXES,
    _is_preview_temp_mirror,
    _resolve_grid_isolated_targets,
    _resolve_preview_and_cov_opts,
    _temp_relative_parts,
    is_holdout_target,
    run_pytest_isolated_with_cache,
)


@pytest.mark.fast
def test_nvme_mirror_excludes_reports_audits_only(tmp_path: Path) -> None:
    rep_dir = tmp_path / "nk_tracking" / "reports_and_briefs"
    other_dir = tmp_path / "other"
    assert nvme_base_cache._is_mirror_ignored_name("audits", rep_dir, in_trk=True) is True
    assert nvme_base_cache._is_mirror_ignored_name("audits", other_dir, in_trk=False) is False
    assert (
        nvme_base_cache._is_mirror_ignored_name("sessions", tmp_path / "nk_tracking", in_trk=True)
        is True
    )


@pytest.mark.fast
def test_pytest_parallel_canonical_repo_key() -> None:
    k1 = pytest_parallel._resolve_eff_repo_key("mirror_abc123", Path("C:/tmp/mirror_abc123/NK_Hub"))
    k2 = pytest_parallel._resolve_eff_repo_key("mirror_xyz999", Path("C:/tmp/mirror_xyz999/NK_Hub"))
    assert k1 == "NK_Hub" and k2 == "NK_Hub"
    assert pytest_parallel._resolve_eff_repo_key("my_repo", Path("C:/tmp/mirror_abc")) == "my_repo"


@pytest.mark.fast
def test_cov_combine_accepts_include_lines_flag(tmp_path: Path) -> None:
    sig = inspect.signature(cov_combine.fast_combine_worker_coverage)
    assert "include_lines" in sig.parameters
    assert (
        cov_combine.fast_combine_worker_coverage(
            tmp_path, tmp_path, tmp_path / "cov.json", include_lines=True
        )
        is False
    )
    # Verify real worker .coverage sqlite merge with include_lines=True
    src_file = tmp_path / "scripts" / "demo_cov.py"
    src_file.parent.mkdir(parents=True)
    src_file.write_text("def f(x):\n    if x:\n        return 1\n    return 2\n", encoding="utf-8")
    for idx, line_no in ((1, 3), (2, 4)):
        db = tmp_path / f".coverage.w{idx}"
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE coverage_schema (version INTEGER)")
        con.execute("INSERT INTO coverage_schema VALUES (7)")
        con.execute("CREATE TABLE meta (key TEXT, value TEXT, UNIQUE (key))")
        con.execute("INSERT INTO meta VALUES ('has_arcs', '0')")
        con.execute("CREATE TABLE file (id INTEGER PRIMARY KEY, path TEXT UNIQUE)")
        con.execute("CREATE TABLE context (id INTEGER PRIMARY KEY, context TEXT UNIQUE)")
        con.execute("CREATE TABLE line_bits (file_id INTEGER, context_id INTEGER, numbits BLOB)")
        con.execute(
            "CREATE TABLE arc (file_id INTEGER, context_id INTEGER, fromno INTEGER, tono INTEGER)"
        )
        con.execute("CREATE TABLE tracer (file_id INTEGER PRIMARY KEY, tracer TEXT)")
        con.execute("INSERT INTO file (id, path) VALUES (1, ?)", (str(src_file),))
        con.execute("INSERT INTO context (id, context) VALUES (1, '')")
        bits = bytearray(2)
        bits[line_no // 8] |= 1 << (line_no % 8)
        con.execute("INSERT INTO line_bits VALUES (1, 1, ?)", (bytes(bits),))
        con.commit()
        con.close()
    cov_out = tmp_path / "merged_cov.json"
    ok = cov_combine.fast_combine_worker_coverage(tmp_path, tmp_path, cov_out, include_lines=True)
    assert ok is True
    assert cov_out.is_file()
    data = json.loads(cov_out.read_text(encoding="utf-8"))
    assert "totals" in data
    files_map = data.get("files") or {}
    assert len(files_map) == 1
    entry = next(iter(files_map.values()))
    assert {3, 4}.issubset(set(entry["executed_lines"]))


@pytest.mark.fast
def test_holdout_target_distinguishes_evals_file_from_tests_dir(tmp_path: Path) -> None:
    (tmp_path / "tests" / "evals").mkdir(parents=True)
    (tmp_path / "tests" / "evals" / "skill_golden_eval_set.json").write_text("{}", encoding="utf-8")
    (tmp_path / "tests" / "test_sample_fast.py").write_text(
        "def test_s(): assert True\n", encoding="utf-8"
    )
    assert is_holdout_target(["tests/evals/x.py"]) is True
    assert is_holdout_target(["tests"], ws_root=tmp_path) is False


@pytest.mark.fast
def test_grid_tier_fallback_without_manifest(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_g0_p0_fast.py").write_text(
        "def test_p(): assert True\n", encoding="utf-8"
    )
    (tmp_path / "tests" / "test_dom_fast.py").write_text(
        "def test_d(): assert True\n", encoding="utf-8"
    )
    args = SimpleNamespace(
        external_app=False,
        full_grid=False,
        grid_tier="T1",
        changed=["tests/test_dom_fast.py"],
        lane_id=None,
        overlay_staging=False,
        targets=["tests"],
    )
    targets, plan = _resolve_grid_isolated_targets(args, tmp_path, ())
    assert "tests/test_g0_p0_fast.py" in targets and "tests/test_dom_fast.py" in targets
    assert plan is not None and plan["mode"] == "leancore_fallback"


@pytest.mark.fast
def test_preview_temp_mirror_ap_preview_prefix_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _PREVIEW_MIRROR_PREFIXES == ("nk_ap_preview_", "nk_preview_", "ap_preview_")
    # R1-B-01: isolate from LOCALAPPDATA fallback (Linux CI parity) and use active conftest temp
    # root
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    temp_root = Path(tempfile.gettempdir())
    args = SimpleNamespace(cov_json_out=None, skip_mirror=False)

    # Positive & parity: all three prefixes (plus uppercase AP_PREVIEW_) inside active TEMP
    for name in (
        "nk_ap_preview_abc123",
        "nk_preview_abc123",
        "ap_preview_abc123",
        "AP_PREVIEW_xyz",
    ):
        ws = temp_root / name
        ws.mkdir()
        assert _is_preview_temp_mirror(ws) is True
        assert _resolve_preview_and_cov_opts(args, ws, apply_overlay=False, lane_id=None) == (
            None,
            True,
            True,
        )

    # Positive: nested repo child and relative Path('.') inside an ap_preview_ mirror
    nested_child = temp_root / "ap_preview_abc123" / "NK_Hub"
    nested_child.mkdir()
    assert _is_preview_temp_mirror(nested_child) is True
    monkeypatch.chdir(nested_child)
    assert _is_preview_temp_mirror(Path(".")) is True

    # Negative: prefix mismatch, missing underscore, empty suffix, traversal escape, cloud mount
    for bad_name in ("my_ap_preview_abc", "ap_previewabc", "ap_preview_"):
        bad_ws = temp_root / bad_name
        bad_ws.mkdir()
        assert _is_preview_temp_mirror(bad_ws) is False
        assert _resolve_preview_and_cov_opts(args, bad_ws, apply_overlay=False, lane_id=None) == (
            None,
            False,
            False,
        )
    traversal = Path(os.path.join(str(temp_root), "ap_preview_fake", os.pardir, "other_workspace"))
    assert _is_preview_temp_mirror(traversal) is False
    cloud_ws = temp_root / "OneDrive" / "ap_preview_abc123"
    assert _is_preview_temp_mirror(cloud_ws) is False

    # Negative: ap_preview_abc outside active TEMP
    outside = Path(tmp_path.anchor) / "nk_non_temp_root_9f3a" / "ap_preview_abc"
    assert _temp_relative_parts(outside) == ()
    assert _is_preview_temp_mirror(outside) is False
    assert _resolve_preview_and_cov_opts(args, outside, apply_overlay=False, lane_id=None) == (
        None,
        False,
        False,
    )

    # Negative: ap_preview_abc inside TEMP when lane_id or apply_overlay is active
    valid_ws = temp_root / "ap_preview_abc"
    valid_ws.mkdir()
    assert _is_preview_temp_mirror(valid_ws) is True
    assert _resolve_preview_and_cov_opts(args, valid_ws, apply_overlay=True, lane_id=None) == (
        None,
        False,
        False,
    )
    assert _resolve_preview_and_cov_opts(args, valid_ws, apply_overlay=False, lane_id="lane_1") == (
        None,
        False,
        False,
    )
    assert _resolve_preview_and_cov_opts(args, valid_ws, apply_overlay=True, lane_id="lane_1") == (
        None,
        False,
        False,
    )

    # Positive: run_pytest_isolated_with_cache forwards skip_mirror=True for ap_preview_ mirror
    captured: dict[str, object] = {}

    def _stub_run(**kw: object) -> dict[str, object]:
        captured.update(kw)
        return {"exit_code": 0, "success": True}

    run_args = SimpleNamespace(
        timeout=10.0,
        coverage=False,
        overlay_staging=False,
        lane_id=None,
        cov_json_out=None,
        skip_mirror=False,
        use_evidence_cache=True,
        no_cache=False,
        verify_holdout=False,
    )
    res = run_pytest_isolated_with_cache(run_args, valid_ws, ("tests",), (), _stub_run)
    assert res["exit_code"] == 0 and captured.get("skip_mirror") is True

    # R2-A-03: ancestor above deeper TEMP must NOT match normal TEMP dirs (kills max->min, max->[0],
    # env-scan drop)
    outer_subtmp = temp_root / "ap_preview_outer" / "subtmp"
    normal_ws = outer_subtmp / "normal_ws"
    normal_ws.mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(outer_subtmp))
    monkeypatch.delenv("TMP", raising=False)
    monkeypatch.delenv("TMPDIR", raising=False)
    assert _is_preview_temp_mirror(normal_ws) is False

    # Positive: LOCALAPPDATA/Temp fallback recognizes ap_preview_ mirror when LOCALAPPDATA is set
    la_home = tmp_path / "la_home"
    la_ws = la_home / "Temp" / "ap_preview_la1"
    la_ws.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(la_home))
    assert _is_preview_temp_mirror(la_ws) is True


@pytest.mark.fast
def test_grid_manifest_matches_actual_test_suites() -> None:
    manifest = grid_tia.load_grid_manifest(HUB_ROOT)
    mapped_tests = {
        rel
        for spec in manifest.grids.values()
        for rel in (*spec.fast_files, *spec.integration_files, *spec.stress_files)
    }
    actual_tests = {
        p.relative_to(HUB_ROOT).as_posix()
        for p in (HUB_ROOT / "tests").rglob("test_*.py")
        if "__pycache__" not in p.parts
    }
    assert mapped_tests == actual_tests
    assert len(actual_tests) >= 29


_SB_STRIPPED_PREFIXES = (
    "nk_tracking/oracle_lock.json",
    "nk_tracking/oracle_lock_holdout.json",
    "nk_tracking/governance_lock.json",
    "nk_tracking/oracle_holdout",
    "nk_tracking/benchmark_suite",
    "tests/evals",
)


def _filter_sb_missing(rels: list[str], stripped_sb: bool) -> list[str]:
    if not stripped_sb:
        return rels
    return [
        rel
        for rel in rels
        if not any(rel == pref or rel.startswith(f"{pref}/") for pref in _SB_STRIPPED_PREFIXES)
    ]


@pytest.mark.fast
def test_grid_manifest_covers_scripts_and_preserve_files() -> None:
    manifest = grid_tia.load_grid_manifest(HUB_ROOT)
    from _internal.nk_common.governance_seal import _is_strictly_inside_tempdir

    stripped_sb = (
        _is_strictly_inside_tempdir(HUB_ROOT)
        and not (HUB_ROOT / "nk_tracking/oracle_lock.json").is_file()
    )
    missing_paths = _filter_sb_missing(manifest.validate_paths_exist(HUB_ROOT), stripped_sb)
    assert missing_paths == []
    missing_preserve = _filter_sb_missing(
        [rel for rel in manifest.canonical_preserve_files if not (HUB_ROOT / rel).exists()],
        stripped_sb,
    )
    assert missing_preserve == []
    scripts = [
        p.relative_to(HUB_ROOT).as_posix()
        for p in sorted((HUB_ROOT / "scripts").rglob("*.py"))
        if "__pycache__" not in p.parts
    ]
    unmapped = [rel for rel in scripts if grid_tia.map_script_to_grid(rel, manifest) is None]
    assert scripts and unmapped == []


@pytest.mark.fast
def test_grid_manifest_tia_routes_qbm_and_bootstrap() -> None:
    qbm_plan = grid_tia.select_grid_targets(
        HUB_ROOT, ["scripts/_internal/quality_baseline_manager/cli.py"], tier="T1"
    )
    assert "G3" in qbm_plan.impacted_grids
    assert "tests/test_scaffolder_qbm_fast.py" in qbm_plan.target_test_files

    boot_plan = grid_tia.select_grid_targets(
        HUB_ROOT, ["scripts/_internal/nk_session_bootstrap/preflight.py"], tier="T1"
    )
    assert "G6" in boot_plan.impacted_grids
    assert "tests/test_session_handoff_memory_fast.py" in boot_plan.target_test_files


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


def _make_mini_hub(root: Path) -> Path:
    hub = root / "mini_hub"
    (hub / "nk_docs_and_setup").mkdir(parents=True)
    (hub / "scripts").mkdir(parents=True)
    (hub / "nk_tracking" / "reports_and_briefs" / "audits" / "dummy").mkdir(parents=True)
    (hub / ".git").mkdir(parents=True)
    (hub / ".mypy_cache").mkdir(parents=True)
    (hub / "no_p").mkdir(parents=True)
    (hub / "nk_docs_and_setup" / "install.ps1").write_text("Write-Output 'ok'\n", encoding="utf-8")
    (hub / "nk_docs_and_setup" / "install.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    (hub / "nk_docs_and_setup" / "root_bridge_AGENTS.md").write_text("# Bridge\n", encoding="utf-8")
    (hub / "scripts" / "sample.py").write_text("X = 1\n", encoding="utf-8")
    (hub / "nk_tracking" / "reports_and_briefs" / "ext_cert_nk_hub_v1_manifest.json").write_text(
        '{"schema_version":"1.0.0"}\n', encoding="utf-8"
    )
    (hub / "nk_tracking" / "reports_and_briefs" / "audits" / "dummy" / "secret.log").write_text(
        "secret\n", encoding="utf-8"
    )
    (hub / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (hub / ".mypy_cache" / "cache.json").write_text("{}\n", encoding="utf-8")
    (hub / "no_p" / "junk.txt").write_text("junk\n", encoding="utf-8")
    (hub / ".coverage").write_text("cov\n", encoding="utf-8")
    files_map = oracle_lock.scan_directory_lf_hashes(hub / "scripts")
    oracle_lock.write_oracle_lock_manifest(
        hub / "nk_tracking" / "governance_lock.json",
        hub / "scripts",
        files_map,
        sign_hmac=False,
    )
    return hub


@pytest.mark.fast
def test_release_packager_excluded_paths() -> None:
    cases = (
        ("nk_tracking/reports_and_briefs/audits/x.json", True),
        (r".\nk_tracking\reports_and_briefs\audits\x.json", True),
        ("nk_tracking/reports_and_briefs/ext_cert_nk_hub_v1_manifest.json", False),
        ("nk_tracking/handoff/handoff_capsule.json", False),
        ("nk_tracking/sessions/a.json", True),
        ("nk_tracking/anchor/session_anchor.jsonl", True),
        (".git/HEAD", True),
        (".mypy_cache/x.json", True),
        (".ruff_cache/x.json", True),
        ("no_p/a.txt", True),
        ("nk_diagnostics/diag.log", True),
        (".coverage", True),
        (".coverage.w1", True),
        ("scripts/foo.pyc", True),
        ("x.hmac.json", True),
        (".env.local", True),
        ("nk_docs_and_setup/nk_hub_oneclick_package.zip", True),
        ("scripts/sample.py", False),
    )
    mismatches = [
        (p, exp) for p, exp in cases if release_packager._is_excluded_hub_rel(p) is not exp
    ]
    assert mismatches == []


@pytest.mark.fast
def test_release_packager_preconditions_fail_closed(tmp_path: Path) -> None:
    hub = _make_mini_hub(tmp_path)
    lock_p = hub / "nk_tracking" / "governance_lock.json"
    orig_lock = lock_p.read_text(encoding="utf-8")

    # Missing required release asset
    ps1 = hub / "nk_docs_and_setup" / "install.ps1"
    ps1.unlink()
    with pytest.raises(ValueError, match="Asset release obbligatorio"):
        release_packager._assert_clean_packaging_preconditions(hub)
    ps1.write_text("Write-Output 'ok'\n", encoding="utf-8")

    # Wrong governance_lock schema version
    bad_schema = {"schema_version": "v1", "files": {"sample.py": "0" * 64}}
    lock_p.write_text(json.dumps(bad_schema), encoding="utf-8")
    with pytest.raises(ValueError, match="gov-manifest-v2"):
        release_packager._assert_clean_packaging_preconditions(hub)

    # Forbidden inline HMAC in manifest
    bad_hmac = json.loads(orig_lock)
    bad_hmac["hmac_sha256"] = "a" * 64
    lock_p.write_text(json.dumps(bad_hmac), encoding="utf-8")
    with pytest.raises(ValueError, match="HMAC inline"):
        release_packager._assert_clean_packaging_preconditions(hub)

    # Script hash mismatch against manifest
    lock_p.write_text(orig_lock, encoding="utf-8")
    (hub / "scripts" / "sample.py").write_text("X = 2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="mismatch"):
        release_packager._assert_clean_packaging_preconditions(hub)


@pytest.mark.fast
def test_release_packager_blocks_raw_reparse_and_prunes_audits_reparse(tmp_path: Path) -> None:
    hub = _make_mini_hub(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    hub_link = tmp_path / "hub_link"
    out_link = tmp_path / "out_link"
    audits_link = hub / "nk_tracking" / "reports_and_briefs" / "audits" / "linked_dir"
    assert _create_dir_reparse(hub_link, hub) is True
    assert _create_dir_reparse(out_link, outside) is True
    assert _create_dir_reparse(audits_link, outside) is True
    try:
        with pytest.raises(ValueError, match="Reparse point vietato su hub_root"):
            release_packager.build_release_zip(hub_link, tmp_path / "safe.zip")
        with pytest.raises(ValueError, match="Reparse point vietato su output_zip"):
            release_packager.build_release_zip(hub, out_link / "evil.zip")
        res = release_packager.build_release_zip(hub, tmp_path / "ok_pruned.zip")
        assert res["passed"] is True
        # Reparse on intermediate required directory nk_docs_and_setup must fail closed
        docs_dir = hub / "nk_docs_and_setup"
        docs_backup = tmp_path / "docs_backup"
        docs_dir.rename(docs_backup)
        assert _create_dir_reparse(docs_dir, docs_backup) is True
        try:
            with pytest.raises(ValueError, match="Directory release obbligatoria"):
                release_packager.build_release_zip(hub, tmp_path / "bad_docs.zip")
        finally:
            _remove_dir_reparse(docs_dir)
            docs_backup.rename(docs_dir)
    finally:
        _remove_dir_reparse(audits_link)
        _remove_dir_reparse(out_link)
        _remove_dir_reparse(hub_link)


@pytest.mark.fast
def test_release_packager_build_release_zip_e2e(tmp_path: Path) -> None:
    hub = _make_mini_hub(tmp_path)
    out_zip = tmp_path / "dist" / "nk_hub_release.zip"
    res = release_packager.build_release_zip(hub, out_zip)
    assert res["status"] == "PACKAGED"
    assert res["passed"] is True
    assert out_zip.is_file()
    assert res["sha256"] == hashlib.sha256(out_zip.read_bytes()).hexdigest()
    expected_entries = {
        "NK_Hub/nk_tracking/reports_and_briefs/ext_cert_nk_hub_v1_manifest.json",
        ".agents/AGENTS.md",
        "NK_Hub/scripts/sample.py",
    }
    with zipfile.ZipFile(out_zip, "r") as zf:
        names = set(zf.namelist())
        assert expected_entries <= names
        assert "NK_Hub/nk_tracking/reports_and_briefs/audits/dummy/secret.log" not in names
        assert "NK_Hub/.git/HEAD" not in names
        assert "NK_Hub/.mypy_cache/cache.json" not in names
        assert "NK_Hub/no_p/junk.txt" not in names
        assert "NK_Hub/.coverage" not in names
        assert (zf.getinfo("NK_Hub/nk_docs_and_setup/install.sh").external_attr >> 16) == 0o755
        assert (zf.getinfo("NK_Hub/nk_docs_and_setup/install.ps1").external_attr >> 16) == 0o644


@pytest.mark.fast
def test_release_packager_build_zip_error_cleanup(tmp_path: Path) -> None:
    hub = _make_mini_hub(tmp_path)
    bad_target = tmp_path / "dir_as_zip"
    bad_target.mkdir()
    with pytest.raises(OSError):
        release_packager.build_release_zip(hub, bad_target)
    assert list(tmp_path.glob(".nk_pkg_*.tmp")) == []


@pytest.mark.fast
def test_catalog_counts_fallback_and_non_empty_branches(tmp_path: Path) -> None:
    empty_ws = tmp_path / "empty_ws"
    empty_ws.mkdir()
    fallback_counts = catalog.get_catalog_counts(workspace_root=empty_ws)
    assert fallback_counts["skills"] >= 1
    assert fallback_counts["agents"] >= 1
    assert fallback_counts["dashboard_nodes"] >= 1

    # skills=1, agents=0 -> must NOT fall back to HUB_ROOT
    only_skill_ws = tmp_path / "only_skill_ws"
    (only_skill_ws / ".agents" / "skills" / "Demo-Skill").mkdir(parents=True)
    (only_skill_ws / ".agents" / "skills" / "Demo-Skill" / "SKILL.md").write_text(
        "---\nname: Demo-Skill\n---\nBody\n", encoding="utf-8"
    )
    c_skill = catalog.get_catalog_counts(workspace_root=only_skill_ws)
    assert c_skill["skills"] == 1
    assert c_skill["agents"] == 0

    # skills=0, agents=1 -> must NOT fall back to HUB_ROOT
    only_agent_ws = tmp_path / "only_agent_ws"
    (only_agent_ws / ".agents" / "plugins" / "nk-gate" / "agents").mkdir(parents=True)
    (only_agent_ws / ".agents" / "plugins" / "nk-gate" / "agents" / "Demo-Agent.md").write_text(
        "---\nname: Demo-Agent\n---\n", encoding="utf-8"
    )
    c_agent = catalog.get_catalog_counts(workspace_root=only_agent_ws)
    assert c_agent["skills"] == 0
    assert c_agent["agents"] == 1

    # Explicit workspace_root == HUB_ROOT -> direct hub counts
    hub_counts = catalog.get_catalog_counts(workspace_root=HUB_ROOT)
    assert hub_counts == catalog.get_catalog_counts(workspace_root=None)
