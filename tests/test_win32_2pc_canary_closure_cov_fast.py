# [ROLE]: Zero-Mock branch tests for canary mirror, cleanup, AST closure, delta re-gate, ratchet.
"""Zero-Mock branch tests for canary mirror, cleanup, AST closure, delta re-gate, and ratchet."""

from __future__ import annotations

import json
import sys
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

from _internal.nk_common.commit_train_store import append_commit_train_entry
from _internal.nk_common.report_signing import sign_report_payload
from _internal.win32_2pc_engine import canary_mirror_helpers as cmh
from _internal.win32_2pc_engine import canary_staging_cleanup as csc
from _internal.win32_2pc_engine import delta_regate as drg
from _internal.win32_2pc_engine import guards_ratchet as grt
from _internal.win32_2pc_engine import tier_ast_closure as tac
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError


def test_canary_mirror_surface_safe_rel_and_materialize(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(tmp_path / "ct.key"))
    repo = tmp_path / "repo"
    (repo / "scripts" / "__pycache__").mkdir(parents=True)
    (repo / "scripts" / "nk_hook_gate.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "scripts" / "old.py").write_text("y = 2\n", encoding="utf-8")
    (repo / "scripts" / "__pycache__" / "skip.pyc").write_bytes(b"\x00")
    (repo / ".agents").mkdir()
    (repo / ".agents" / "hooks.json").write_text("{}", encoding="utf-8")

    assert cmh._touches_hook_surface([(None, "scripts/nk_hook_gate.py")]) is True
    assert cmh._touches_hook_surface([(None, "docs/a.md")], [("scripts/_boot.py",)]) is True
    assert cmh._touches_hook_surface([(None, "docs/a.md")], []) is False

    mir = tmp_path / "mirror"
    cmh._materialize_minimal_hook_mirror(
        repo,
        mir,
        [(None, "scripts/nk_hook_gate.py", None, b"x = 99\n")],
        [("scripts/old.py",)],
    )
    assert (mir / "scripts" / "nk_hook_gate.py").read_text(encoding="utf-8") == "x = 99\n"
    assert not (mir / "scripts" / "old.py").exists()
    assert not (mir / "scripts" / "__pycache__").exists()

    for bad_rel in ("", "../escape.py", "/abs.py", "a:b.py", "a\x00b"):
        with pytest.raises(TwoPhaseCommitError, match="non sicuro"):
            cmh._safe_rel_under_mir(mir, bad_rel)

    iso_env = cmh._build_isolated_canary_env(cmh._LIVE_CANARY_ENV_KEYS, tmp_path / "iso")
    assert iso_env["TEMP"] == str(tmp_path / "iso")
    assert iso_env["NK_HOOKS_TEMP_DIR"] == str(tmp_path / "iso" / "hooks")


def test_canary_staging_cleanup_json_validation_and_bytecode_purge(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    stg = repo / ".staging"
    (stg / "sub" / "__pycache__").mkdir(parents=True)
    (stg / "lanes" / "l1").mkdir(parents=True)
    good_j = stg / "sub" / "ok.json"
    good_j.write_text('{"a": 1}', encoding="utf-8")
    (stg / "lanes" / "l1" / "broken_ignored.json").write_text("{bad", encoding="utf-8")
    (stg / "sub" / "__pycache__" / "x.pyc").write_bytes(b"\x00")
    (stg / "sub" / "note.tmp").write_text("tmp", encoding="utf-8")
    del_m = stg / ".deleted_files.json"
    del_m.write_text("[]", encoding="utf-8")

    ok, errs = csc.validate_staging_json_files(stg)
    assert (ok, errs) == (True, [])

    bad_utf = tmp_path / "bad_utf.json"
    bad_utf.write_bytes(b"\xff\xfe")
    bad_fffd = tmp_path / "fffd.json"
    bad_fffd.write_text('{"k": "\ufffd"}', encoding="utf-8")
    bad_syn = tmp_path / "syn.json"
    bad_syn.write_text("{bad", encoding="utf-8")
    ok_b, errs_b = csc.validate_staging_json_files(
        stg, [bad_utf, bad_fffd, bad_syn, tmp_path / "a.txt"]
    )
    assert ok_b is False
    assert len(errs_b) == 3

    csc._cleanup_promoted_staging(stg, [good_j], del_m)
    assert not good_j.exists()
    assert (stg / ".gitkeep").is_file()
    assert (stg / "lanes" / "l1" / "broken_ignored.json").is_file()

    # Lane staging cleanup removes empty lane dir
    lane_stg = repo / ".staging" / "lanes" / "l_empty"
    lane_stg.mkdir(parents=True)
    (lane_stg / ".gitkeep").write_text("", encoding="utf-8")
    csc._cleanup_promoted_staging(lane_stg, [])
    assert not lane_stg.exists()

    # Bytecode purge (scoped and full)
    (repo / "scripts" / "__pycache__").mkdir(parents=True)
    (repo / "scripts" / "m.pyc").write_bytes(b"\x00")
    (repo / "scripts" / "__pycache__" / "m.cpython-314.pyc").write_bytes(b"\x00")
    csc._purge_production_bytecode(repo, ["scripts/m.py"])
    assert not (repo / "scripts" / "__pycache__").exists()
    csc._purge_production_bytecode(repo)
    assert not (repo / "scripts" / "m.pyc").exists()


def test_tier_ast_closure_dynamic_lazy_relative_and_syntax_error(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    pkg = repo / "scripts" / "_internal" / "demo_p"
    pkg.mkdir(parents=True)
    (repo / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "__init__.py").write_text('_LAZY_SUB_MAP = {"X": ("sub_lazy", "X")}\n', encoding="utf-8")
    (pkg / "sub_lazy.py").write_text("X = 1\n", encoding="utf-8")
    (pkg / "dyn_target.py").write_text("Y = 2\n", encoding="utf-8")
    (pkg / "file_target.py").write_text("Z = 3\n", encoding="utf-8")
    (pkg / "bad_syn.py").write_text("def broken(:\n", encoding="utf-8")
    entry = repo / "scripts" / "entry.py"
    entry.write_text(
        "import importlib, runpy\n"
        "from _internal.demo_p import sub_lazy\n"
        'MOD_NAME = "_internal.demo_p.dyn_target"\n'
        "importlib.import_module(MOD_NAME)\n"
        'importlib.import_module(".bad_syn", package="_internal.demo_p")\n'
        'runpy.run_path("_internal/demo_p/file_target.py")\n',
        encoding="utf-8",
    )

    closure, syn_errs = tac.compute_verifier_ast_closure_with_status(repo, ["scripts/entry.py"])
    assert "scripts/_internal/demo_p/sub_lazy.py" in closure
    assert "scripts/_internal/demo_p/dyn_target.py" in closure
    assert "scripts/_internal/demo_p/file_target.py" in closure
    assert "scripts/_internal/demo_p/bad_syn.py" in syn_errs

    # Second call hits batch cache
    closure2, syn_errs2 = tac.compute_verifier_ast_closure_with_status(repo, ["scripts/entry.py"])
    assert closure2 == closure
    assert syn_errs2 == syn_errs


def test_delta_regate_signatures_occ_conflict_and_ast_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "ct"))
    key_p = tmp_path / "ct" / "ct.key"
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(key_p))

    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    prod_a = repo / "scripts" / "a.py"
    prod_b = repo / "scripts" / "b.py"
    prod_a.write_text(
        "def pub_fn(x: int) -> int:\n    return x\ndef _priv(): pass\n", encoding="utf-8"
    )
    prod_b.write_text("def keep_fn(y: str) -> str:\n    return y\n", encoding="utf-8")

    snap_t0 = drg.capture_public_signatures_snapshot(repo, ["scripts/a.py", "scripts/b.py"])
    assert "pub_fn" in snap_t0["scripts/a.py"]
    assert "_priv" not in snap_t0["scripts/a.py"]

    # Advance commit train modifying scripts/a.py with changed signature
    prod_a.write_text("def pub_fn(x: int, z: int) -> int:\n    return x + z\n", encoding="utf-8")
    append_commit_train_entry(
        repo,
        batch_id="b1",
        lane_id="l1",
        milestone="M1",
        committed_files=["scripts/a.py"],
        deleted_files=[],
        staging_manifest_sha256="a" * 64,
        key_path=key_p,
    )

    # 1. OCC conflict when staging also edits scripts/a.py
    stg_occ = repo / ".staging" / "lanes" / "l_occ"
    (stg_occ / "scripts").mkdir(parents=True)
    (stg_occ / "scripts" / "a.py").write_text(
        "def pub_fn(x: int) -> int:\n    return x * 2\n", encoding="utf-8"
    )
    occ_res = drg.evaluate_occ_and_ast_gate(repo, stg_occ, base_seq=0, key_path=key_p)
    assert occ_res["passed"] is False
    assert occ_res["status"] == "OCC_WRITE_CONFLICT"
    assert "scripts/a.py" in occ_res["conflicting_files"]

    # 2. AST contract drift when staging touches scripts/b.py but monitored a.py drifted
    stg_drift = repo / ".staging" / "lanes" / "l_drift"
    (stg_drift / "scripts").mkdir(parents=True)
    (stg_drift / "scripts" / "b.py").write_text(
        "def keep_fn(y: str) -> str:\n    return y\n", encoding="utf-8"
    )
    drift_res = drg.evaluate_occ_and_ast_gate(
        repo, stg_drift, base_seq=0, base_signatures=snap_t0, key_path=key_p
    )
    assert drift_res["passed"] is False
    assert drift_res["status"] == "AST_CONTRACT_DRIFT"
    assert "scripts/a.py::pub_fn" in drift_res["ast_drift_symbols"]


def test_delta_regate_seqlock_mirror_and_custom_gate_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "ct"))
    key_p = tmp_path / "ct" / "ct.key"
    monkeypatch.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(key_p))

    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "ok.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    stg = repo / ".staging" / "lanes" / "l_ok"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "ok.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b + 1\n", encoding="utf-8"
    )

    out = drg.run_delta_regate(
        repo,
        stg,
        lane_id="l_ok",
        run_gates_fn=lambda mir, seq: {
            "passed": (mir / "scripts" / "ok.py").is_file(),
            "validated_seq": seq,
        },
        key_path=key_p,
    )
    assert out["passed"] is True
    assert out["status"] == "PASS"

    assert drg._has_filter_flags(["-m", "fast"]) is True
    assert drg._has_filter_flags(["-q"]) is False
    assert (
        drg._eval_fast_mode_invariants({"passed": 5, "failed": 0, "skipped": 0}, True, True, 0)[0]
        is True
    )
    assert (
        drg._eval_fast_mode_invariants({"passed": 0, "failed": 0, "skipped": 0}, True, True, 0)[0]
        is False
    )


def test_guards_ratchet_dual_schema_and_sv_parsing(tmp_path: Path) -> None:
    assert grt._is_skipped_staging_marker(".gitkeep", 2) is True
    assert grt._is_skipped_staging_marker(".deleted_files.json", 0) is True
    assert grt._is_skipped_staging_marker(".deleted_files.json", 1) is False

    assert grt._parse_sv_tuple("v3.2") == (3, 2)
    assert grt._parse_sv_tuple(5) == (5, 0)
    assert grt._parse_sv_tuple(2.5) == (2, 5)
    assert grt._parse_sv_tuple(True) == (0, 0)
    assert grt._parse_sv_tuple("bad.ver.x") == (0, 0)

    m, pr, tot = grt._extract_dual_schema_baseline(
        {"metrics": {"unit_tests_pass_pct": {"value": 100.0}, "unit_tests_total": {"value": 42}}}
    )
    assert (pr, tot, m["unit_tests_total"]) == (100.0, 42, 42)
    _, pr2, tot2 = grt._extract_dual_schema_baseline({"pass_rate": 100.0, "golden_tests_count": 7})
    assert (pr2, tot2) == (100.0, 7)

    with pytest.raises(TwoPhaseCommitError, match="non valido"):
        grt._coerce_finite_pass_rate(True)
    with pytest.raises(TwoPhaseCommitError, match="non finito"):
        grt._coerce_finite_pass_rate(float("nan"))

    upgraded = grt._prepare_preloaded_for_stg_v3(
        {"schema_version": "2.0"}, {"schema_version": "3.0"}, 100.0
    )
    assert upgraded["schema_version"] == "3.0"


def test_guards_ratchet_sandbox_report_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    key_p = tmp_path / "rs.key"
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))
    repo = tmp_path / "repo"
    repo.mkdir()

    with pytest.raises(TwoPhaseCommitError, match="vuoto"):
        grt.validate_sandbox_report_not_dry_run({})
    with pytest.raises(TwoPhaseCommitError, match="dry-run"):
        grt.validate_sandbox_report_not_dry_run({"dry_run": True, "passed": True})
    with pytest.raises(TwoPhaseCommitError, match="assente"):
        grt.validate_sandbox_report_not_dry_run(tmp_path / "missing_dast.json")

    valid_rep = {
        "status": "PASS",
        "passed": True,
        "verdict": "PASS",
        "dry_run": False,
        "fail_hard_open": False,
        "checks": [{"name": "c1", "passed": True}],
        "executed_checks": 1,
    }
    stg_sha = "a" * 64
    signed = sign_report_payload("dast", valid_rep, repo, stg_sha, key_path=key_p)
    rep_file = tmp_path / "dast_report.json"
    rep_file.write_text(json.dumps(signed), encoding="utf-8")

    grt.validate_sandbox_report_not_dry_run(
        rep_file, repo_root=repo, staging_manifest_sha256=stg_sha, require_signature=True
    )
    signed_no_sha = sign_report_payload("dast", valid_rep, repo, "", key_path=key_p)
    with pytest.raises(TwoPhaseCommitError, match="staging_manifest_sha256"):
        grt.validate_sandbox_report_not_dry_run(
            signed_no_sha, repo_root=repo, require_signature=True
        )
