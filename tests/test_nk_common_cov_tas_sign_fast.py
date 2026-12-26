# [ROLE]: Zero-Mock branch tests for nk_common cov metrics, TAS parsing, signing, and cache.
"""Zero-Mock unit and branch tests for nk_common coverage, TAS parsing, signing, and cache."""

from __future__ import annotations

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

from _internal.nk_common import cov_combine as cc
from _internal.nk_common import isolated_cov_metrics as icm
from _internal.nk_common import report_signing as rs
from _internal.nk_common import tas_pytest_parse as tpp
from _internal.nk_common import tas_ssot_io as tsi


def test_isolated_cov_metrics_export_and_norm_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("TMP", str(tmp_path))
    src = tmp_path / "src_cov.json"
    src.write_text('{"files": {}, "totals": {}}', encoding="utf-8")
    dst = tmp_path / "exported" / "out.json"

    assert icm._maybe_export_cov_json(False, src, dst) is False
    assert icm._maybe_export_cov_json(True, src, None) is False
    assert icm._maybe_export_cov_json(True, tmp_path / "absent.json", dst) is False
    assert icm._atomic_export_cov_json(tmp_path / "absent.json", dst) is False
    assert icm._maybe_export_cov_json(True, src, dst) is True
    assert dst.read_text(encoding="utf-8") == '{"files": {}, "totals": {}}'

    with pytest.raises(ValueError, match="TEMP"):
        icm._validate_cov_json_out_path(tmp_path / "bad.txt")
    with pytest.raises(ValueError, match="TEMP"):
        icm._validate_cov_json_out_path(Path("C:/nonexistent_outside_temp_xyz/out.json"))

    assert icm._norm_cov_rel("scripts/a.py") == "scripts/a.py"
    assert icm._norm_cov_rel("C:\\repo\\scripts\\a.py") == "scripts/a.py"
    assert icm._norm_cov_rel("C:/app/custom_pkg/m.py", cov_source="custom_pkg") == "custom_pkg/m.py"
    assert icm._norm_cov_rel("./plain/mod.py") == "plain/mod.py"


def test_compute_diff_branch_coverage_scopes(tmp_path: Path) -> None:
    assert icm.compute_diff_branch_coverage(tmp_path / "no.json", ["scripts/a.py"])["scope"] == (
        "missing"
    )
    bad = tmp_path / "bad.json"
    bad.write_text("{broken", encoding="utf-8")
    assert icm.compute_diff_branch_coverage(bad, ["scripts/a.py"])["scope"] == "invalid"
    assert icm._parse_cov_totals(bad) is None

    empty_f = tmp_path / "empty.json"
    empty_f.write_text(json.dumps({"totals": {}}), encoding="utf-8")
    assert icm.compute_diff_branch_coverage(empty_f, ["scripts/a.py"])["scope"] == "empty"
    assert icm._parse_cov_totals(empty_f) is None

    cov_p = tmp_path / "cov.json"
    cov_p.write_text(
        json.dumps(
            {
                "files": {
                    "C:/ws/scripts/a.py": {"summary": {"num_branches": 10, "covered_branches": 8}},
                    "scripts/grid_f.py": {"summary": {"num_branches": 4, "covered_branches": 3}},
                },
                "totals": {
                    "num_statements": 20,
                    "covered_lines": 16,
                    "num_branches": 14,
                    "covered_branches": 11,
                    "percent_covered": 79.41,
                },
            }
        ),
        encoding="utf-8",
    )
    assert icm.compute_diff_branch_coverage(cov_p, ["scripts/a.py"])[
        "diff_branch_coverage_pct"
    ] == (80.0)
    grid_res = icm.compute_diff_branch_coverage(
        cov_p, ["scripts/unmatched.py"], fallback_grid_files=["scripts/grid_f.py"]
    )
    assert (grid_res["scope"], grid_res["diff_branch_coverage_pct"]) == ("grid", 75.0)
    assert icm.compute_diff_branch_coverage(cov_p, [])["scope"] == "totals"
    assert (
        icm.compute_diff_branch_coverage(cov_p, ["scripts/unmatched.py"])[
            "diff_branch_coverage_pct"
        ]
        is None
    )


def test_extract_pytest_metrics_with_corrupt_xml_fallback(tmp_path: Path) -> None:
    cov_p = tmp_path / "cov.json"
    cov_p.write_text(
        json.dumps(
            {
                "files": {"scripts/a.py": {"summary": {"num_branches": 10, "covered_branches": 8}}},
                "totals": {
                    "num_statements": 20,
                    "covered_lines": 16,
                    "num_branches": 10,
                    "covered_branches": 8,
                    "percent_covered": 80.0,
                },
            }
        ),
        encoding="utf-8",
    )
    bad_xml = tmp_path / "corrupt.xml"
    bad_xml.write_text("<testsuite", encoding="utf-8")
    metrics = icm._extract_pytest_metrics(
        "=== 4 passed, 1 skipped in 0.25s ===",
        cov_p,
        junit_xml=bad_xml,
        changed_files=["scripts/a.py"],
    )
    assert metrics["passed"] == 4
    assert metrics["skipped"] == 1
    assert metrics["coverage"]["statement_coverage_pct"] == 80.0
    assert metrics["coverage"]["diff_branch_coverage_pct"] == 80.0
    assert metrics["coverage"]["diff_branch_coverage_scope"] == "diff"


def test_tas_deleted_manifest_and_junit_errors(tmp_path: Path) -> None:
    tpp.reconfigure_stdio_utf8()
    assert tpp.parse_deleted_files_manifest(tmp_path / "none.json") == []
    with pytest.raises(ValueError, match="non valido"):
        tpp.parse_deleted_files_manifest(tmp_path)

    m_list = tmp_path / "del_list.json"
    m_list.write_text('[" a.py ", "", "b.py"]', encoding="utf-8")
    assert tpp.parse_deleted_files_manifest(m_list) == ["a.py", "b.py"]
    assert tpp.parse_deleted_files_manifest_bytes(b'{"deleted_files": ["c.py"]}') == ["c.py"]

    for bad_raw in (b"{bad", b'{"other": []}', b"[123]"):
        with pytest.raises(ValueError):
            tpp.parse_deleted_files_manifest_bytes(bad_raw)

    with pytest.raises(FileNotFoundError):
        tpp.parse_junit_xml_summary(tmp_path / "absent.xml")


@pytest.mark.parametrize(
    ("xml_body", "match_txt"),
    [
        ("<!ENTITY x 'y'><testsuite/>", "ENTITY"),
        ("<invalid/>", "Tag radice"),
        ('<testsuite tests="abc" time="0.1"/>', "intero"),
        ('<testsuite tests="1" time="nope"/>', "float"),
        ("<broken", "corrotto"),
    ],
)
def test_tas_junit_xml_rejection_cases(tmp_path: Path, xml_body: str, match_txt: str) -> None:
    xml_f = tmp_path / "bad.xml"
    xml_f.write_text(xml_body, encoding="utf-8")
    with pytest.raises(ValueError, match=match_txt):
        tpp.parse_junit_xml_summary(xml_f)


def test_tas_parse_pytest_summary_modes(tmp_path: Path) -> None:
    good_xml = tmp_path / "ok.xml"
    good_xml.write_text(
        "<testsuites>"
        '<testsuite tests="5" failures="1" errors="0" skipped="1" time="1.5"/>'
        "</testsuites>",
        encoding="utf-8",
    )
    merged = tpp.parse_pytest_summary(
        "=== 3 passed, 1 failed, 1 xfailed, 2 deselected in 1.5s ===",
        junit_xml_path=good_xml,
    )
    assert (merged["source"], merged["passed"], merged["deselected"], merged["xfailed"]) == (
        "junit_xml",
        3,
        2,
        1,
    )

    no_tests = tpp.parse_pytest_summary("\x1b[33m=== no tests ran in 0.05s ===\x1b[0m")
    assert (no_tests["found"], no_tests["total"], no_tests["duration_s"]) == (True, 0, 0.05)

    bare = tpp.parse_pytest_summary("2 passed, 1 xpassed, 1 error")
    assert (bare["passed"], bare["errors"]) == (3, 1)
    assert tpp._match_pytest_summary_line("3 passed the audit check") is None

    dots = tpp.parse_pytest_summary(".sFExX [100%]")
    assert (dots["source"], dots["passed"], dots["failed"], dots["errors"]) == (
        "stdout_dots",
        2,
        1,
        1,
    )
    assert tpp.parse_pytest_summary("ordinary log line")["found"] is False


def test_tas_jsonl_tail_and_extract_metrics_dict(tmp_path: Path) -> None:
    assert tpp.read_last_jsonl_entry(tmp_path / "missing.jsonl") is None
    empty_jl = tmp_path / "empty.jsonl"
    empty_jl.write_text("", encoding="utf-8")
    assert tpp.read_last_jsonl_entry(empty_jl) is None

    single_jl = tmp_path / "single.jsonl"
    single_jl.write_text('{"k": 1}', encoding="utf-8")
    assert tpp.read_last_jsonl_entry(single_jl) == {"k": 1}

    multi_jl = tmp_path / "multi.jsonl"
    multi_jl.write_text('{"a": 1}\n' + '{"pad": "' + "x" * 600 + '"}\n\n', encoding="utf-8")
    assert tpp.read_last_jsonl_entry(multi_jl, chunk_size=256)["pad"].startswith("xxx")

    bad_jl = tmp_path / "bad.jsonl"
    bad_jl.write_text("[1, 2]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="oggetto JSON"):
        tpp.read_last_jsonl_entry(bad_jl)

    ext = tpp.extract_pytest_metrics_from_dict(
        {
            "metrics": {"passed": 5, "failed": 1, "errors": 2, "skipped": 1, "xfailed": 1},
            "duration_s": 2.2,
            "coverage": {"statement_coverage_pct": 91.0},
        }
    )
    assert (ext["failed"], ext["total"], ext["duration_s"]) == (3, 9, 2.2)
    assert ext["coverage"] == {"statement_coverage_pct": 91.0}


def test_report_signing_keys_and_valid_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    key_p = tmp_path / "keys" / "report.key"
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))
    repo = tmp_path / "repo"
    repo.mkdir()

    ensured = rs.ensure_report_signing_hmac_key(key_p)
    assert ensured == key_p.resolve()
    rs._create_report_key_exclusive(ensured)
    assert len(rs._read_key_bytes(ensured)) >= 32

    empty_key = tmp_path / "empty.key"
    empty_key.write_text("   ", encoding="utf-8")
    with pytest.raises(ValueError, match="vuota"):
        rs._read_report_key_bytes(empty_key)
    with pytest.raises(ValueError, match="assente"):
        rs._read_report_key_bytes(tmp_path / "no.key")

    stg_sha = "a" * 64
    now = 1_700_000_000.0
    signed = rs.sign_report_payload(
        "cov", {"score": 95}, repo, stg_sha, issued_at=now, key_path=key_p
    )
    assert rs.verify_report_payload(
        "cov", signed, repo, stg_sha, max_age_sec=60.0, now_ts=now + 10.0, key_path=key_p
    ) == (True, "ok")


def test_report_signing_error_paths_and_mutations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    key_p = tmp_path / "keys" / "report.key"
    repo = tmp_path / "repo"
    repo.mkdir()
    now = 1_700_000_000.0
    stg_sha = "a" * 64
    signed = rs.sign_report_payload(
        "cov", {"score": 95}, repo, stg_sha, issued_at=now, key_path=key_p
    )

    with pytest.raises(ValueError, match="Dominio"):
        rs.sign_report_payload("unknown_dom", {}, repo, key_path=key_p)
    with pytest.raises(ValueError, match="staging_manifest_sha256"):
        rs.sign_report_payload("cov", {}, repo, "not_sha", key_path=key_p)
    for bad_ts in (-1.0, True, float("nan"), "bad"):
        with pytest.raises(ValueError, match="issued_at"):
            rs.sign_report_payload("cov", {}, repo, issued_at=bad_ts, key_path=key_p)

    assert rs.verify_report_payload("bad_dom", signed, repo, key_path=key_p) == (
        False,
        "invalid_domain",
    )
    assert rs.verify_report_payload("cov", {}, repo, key_path=key_p) == (
        False,
        "missing_report_signature",
    )
    assert rs.verify_report_payload(
        "cov", signed, repo, "b" * 64, now_ts=now + 5.0, key_path=key_p
    ) == (False, "staging_manifest_mismatch")
    assert rs.verify_report_payload(
        "cov", signed, repo, stg_sha, now_ts=now - 60.0, key_path=key_p
    ) == (False, "future_issued_at")
    assert rs.verify_report_payload(
        "cov", signed, repo, stg_sha, max_age_sec=5.0, now_ts=now + 20.0, key_path=key_p
    ) == (False, "expired_report")


@pytest.mark.parametrize(
    ("patch_dict", "exp_err"),
    [
        ({"version": "v2"}, "invalid_signature_version"),
        ({"domain": "sast"}, "domain_mismatch"),
        ({"repo_hash12": "000000000000"}, "repo_hash12_mismatch"),
        ({"staging_manifest_sha256": "zz"}, "invalid_staging_manifest_sha256"),
        ({"issued_at": "bad"}, "invalid_issued_at"),
        ({"hmac_sha256": "nothex"}, "invalid_hmac_format"),
    ],
)
def test_report_signing_verify_sig_field_mutations(
    tmp_path: Path, patch_dict: dict[str, object], exp_err: str
) -> None:
    key_p = tmp_path / "k.key"
    repo = tmp_path / "repo"
    repo.mkdir()
    now = 1_700_000_000.0
    signed = rs.sign_report_payload(
        "cov", {"score": 1}, repo, "a" * 64, issued_at=now, key_path=key_p
    )
    signed["report_signature"].update(patch_dict)
    assert rs.verify_report_payload("cov", signed, repo, now_ts=now + 1.0, key_path=key_p) == (
        False,
        exp_err,
    )


def test_report_signing_hmac_mismatch_and_chain_anchor(tmp_path: Path) -> None:
    key_p = tmp_path / "k.key"
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / "scripts" / "m.py").write_bytes(b"x = 1\r\n")
    (repo / "tests" / "test_m.py").write_bytes(b"def test_x(): pass\n")
    (repo / "oracle_lock.json").write_text('{"v": 1}', encoding="utf-8")
    tel = repo / "nk_tracking" / "rsi_telemetry.jsonl"
    tel.write_text('{"seq": 1}\n          \n', encoding="utf-8")

    now = 1_700_000_000.0
    signed = rs.sign_report_payload("cov", {"score": 9}, repo, issued_at=now, key_path=key_p)
    assert rs.verify_report_payload(
        "cov", signed, repo, max_age_sec=-1.0, now_ts=now, key_path=key_p
    ) == (False, "invalid_max_age")
    assert rs.verify_report_payload("cov", signed, repo, now_ts=-5.0, key_path=key_p) == (
        False,
        "invalid_now_ts",
    )
    assert rs.verify_report_payload(
        "cov", signed, repo, now_ts=now + 1.0, key_path=tmp_path / "missing.key"
    ) == (False, "missing_hmac_key")
    signed["score"] = 0
    assert rs.verify_report_payload("cov", signed, repo, now_ts=now + 1.0, key_path=key_p) == (
        False,
        "hmac_mismatch",
    )

    assert rs.read_last_nonempty_line(tmp_path / "none.log") == ""
    blank_f = tmp_path / "blank.log"
    blank_f.write_text("\n   \r\n", encoding="utf-8")
    assert rs.read_last_nonempty_line(blank_f) == ""
    one_f = tmp_path / "one.log"
    one_f.write_text("only_line", encoding="utf-8")
    assert rs.read_last_nonempty_line(one_f, chunk_size=4) == "only_line"
    assert rs.read_last_nonempty_line(tel, chunk_size=8) == '{"seq": 1}'
    parts = rs.compute_live_chain_anchor_parts(repo)
    assert parts[0] == (repo / "oracle_lock.json").resolve()
    assert rs.compute_live_chain_anchor_sha256(repo) == parts[-1]


def test_tas_ssot_io_fingerprint_and_evidence_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_EVIDENCE_CACHE_DIR", str(tmp_path / "ev_cache"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "ev.key"))

    repo = tmp_path / "repo"
    (repo / "scripts" / "__pycache__").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / "scripts" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "scripts" / "app.pyc").write_bytes(b"\x00")
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (repo / "nk_tracking" / "oracle_lock.json").write_text("{}", encoding="utf-8")

    assert len(tsi.compute_prod_tree_fingerprint(repo)) == 64
    h_seq = tsi.hash_sequence(["a", "b"])
    k1 = tsi.build_evidence_cache_key("abc123def456", "lane1", "a" * 64, "pytest", h_seq, h_seq)
    k2 = tsi.build_evidence_cache_key("abc123def456", "lane1", "b" * 64, "pytest", h_seq, h_seq)
    k3 = tsi.build_evidence_cache_key("abc123def456", "lane1", "c" * 64, "pytest", h_seq, h_seq)

    assert (
        tsi.write_cached_evidence(repo, k1, {"ok": 1}, command_kind="pytest", no_cache=True)
        is False
    )
    assert tsi.write_cached_evidence(repo, "badkey", {"ok": 1}, command_kind="pytest") is False
    assert (
        tsi.write_cached_evidence(repo, k1, {"ok": 1}, command_kind="pytest", max_entries=0)
        is False
    )

    assert (
        tsi.write_cached_evidence(
            repo,
            k1,
            {"ok": 1},
            command_kind="pytest",
            staging_manifest_sha256="a" * 64,
            lane_id="lane1",
        )
        is True
    )
    assert tsi.read_cached_evidence(
        repo, k1, command_kind="pytest", staging_manifest_sha256="a" * 64, lane_id="lane1"
    ) == {"ok": 1}
    assert tsi.read_cached_evidence(repo, k1, command_kind="pytest", verify_holdout=True) is None
    assert tsi.read_cached_evidence(repo, k1, command_kind="wrong_cmd", lane_id="lane1") is None

    for key, val in ((k1, 1), (k2, 2), (k3, 3)):
        assert (
            tsi.write_cached_evidence(repo, key, {"v": val}, command_kind="pytest", max_entries=2)
            is True
        )
    repo_dir, _ = tsi.resolve_evidence_cache_dir(repo)
    assert len(list(repo_dir.glob("*.json"))) == 2
    assert tsi._is_entry_expired_subsec({"report_signature": {"issued_at": "bad"}}, 60.0) is True
    assert (
        tsi._is_entry_expired_subsec({"report_signature": {"issued_at": time.time()}}, 60.0)
        is False
    )


def test_cov_combine_source_resolution_and_close_helpers(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "backend_custom").mkdir(parents=True)
    (ws / "backend_custom" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "nk_project.json").write_text(
        json.dumps({"backend_dir": "backend_custom"}), encoding="utf-8"
    )
    assert cc.resolve_coverage_source(ws) == "backend_custom"

    (ws / "nk_project.json").write_text(json.dumps({"backend_dir": "../escape"}), encoding="utf-8")
    (ws / ".agents" / "skills").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    assert cc.resolve_coverage_source(ws) == "scripts"

    ws2 = tmp_path / "ws2"
    (ws2 / "src_app").mkdir(parents=True)
    (ws2 / "src_app" / "app.py").write_text("x = 1\n", encoding="utf-8")
    assert cc.resolve_coverage_source(ws2) == "src_app"
    assert cc._resolve_cov_config_file(ws2) is False
    (ws2 / ".coveragerc").write_text("[run]\nbranch = True\n", encoding="utf-8")
    assert cc._resolve_cov_config_file(ws2) == str(ws2 / ".coveragerc")

    class _ForceClose:
        closed = False

        def close(self, force: bool = False) -> None:
            self.closed = force

    class _SimpleClose:
        closed = False

        def close(self) -> None:
            self.closed = True

    fc, sc = _ForceClose(), _SimpleClose()
    cc._safe_close_cov_data(fc)
    cc._safe_close_cov_data(sc)
    cc._safe_close_cov_data(object())
    assert (fc.closed, sc.closed) == (True, True)


def test_cov_combine_fast_combine_and_preparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import coverage

    monkeypatch.setenv("NK_COV_COMBINE_SERIAL", "1")
    mirror = tmp_path / "mirror"
    src_dir = mirror / "scripts"
    src_dir.mkdir(parents=True)
    mod_file = src_dir / "sample_cov_mod.py"
    mod_file.write_text(
        "def calc(v):\n    if v > 0:\n        return v\n    return -v\n", encoding="utf-8"
    )
    parts_dir = tmp_path / "parts"
    parts_dir.mkdir(parents=True)
    cov_data = coverage.CoverageData(basename=str(parts_dir / ".coverage.w0"))
    cov_data.add_arcs({str(mod_file.resolve()): [(-1, 1), (1, -1), (-1, 2), (2, 3), (3, -1)]})
    cov_data.write()
    parts_dir2 = tmp_path / "parts2"
    parts_dir2.mkdir(parents=True)
    (parts_dir2 / ".coverage.w0").write_bytes((parts_dir / ".coverage.w0").read_bytes())

    out_json = tmp_path / "cov_out.json"
    assert cc.fast_combine_worker_coverage(tmp_path / "no_parts", mirror, out_json) is False
    assert (
        cc.fast_combine_worker_coverage(
            parts_dir, mirror, out_json, cov_source="scripts", include_lines=True
        )
        is True
    )
    rep = json.loads(out_json.read_text(encoding="utf-8"))
    assert rep["meta"]["branch_coverage"] is True
    assert rep["totals"]["covered_lines"] >= 3

    monkeypatch.delenv("NK_COV_COMBINE_SERIAL", raising=False)
    handle = cc.start_coverage_preparse(mirror, "scripts", parallel_threshold=1)
    assert handle is not None
    out_json2 = tmp_path / "cov_out2.json"
    assert (
        cc.fast_combine_worker_coverage(
            parts_dir2,
            mirror,
            out_json2,
            cov_source="scripts",
            parallel_threshold=999,
            preparsed=handle,
        )
        is True
    )
    cc.close_coverage_preparse(handle)
    assert out_json2.is_file()
