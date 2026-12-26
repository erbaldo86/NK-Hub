# -*- coding: utf-8 -*-
"""Fast branch coverage tests for RSI overlay/epistemic conflict, canary holdout & telemetry."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict

import pytest

from tests.conftest import WORKSPACE_ROOT
from _internal.nk_common.command_ledger import sign_report_payload
from _internal.rsi_convergence_engine import canary_holdout as ch
from _internal.rsi_convergence_engine import lane_telemetry_helpers as lth
from _internal.rsi_convergence_engine import overlay_and_epistemic as oe

pytestmark = pytest.mark.fast
assert WORKSPACE_ROOT.is_dir()


@pytest.fixture(autouse=True)
def _isolate_rsi_canary_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    la = tmp_path / "_nk_la"
    la.mkdir(exist_ok=True)
    monkeypatch.setenv("NK_HOLDOUT_DIR", str(la / "holdout"))
    monkeypatch.setenv("NK_HOLDOUT_HMAC_KEY_PATH", str(la / "holdout.key"))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(la / "report_signing_hmac.key"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(la / "parallel"))


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_overlay_normalize_md_collection_and_candidate_resolution(tmp_path: Path) -> None:
    hub = tmp_path / "NK_Hub"
    _write_text(hub / "docs" / "a.md", "# prod a\n")
    _write_text(hub / "docs" / "removed.md", "# del\n")
    _write_text(hub / ".staging" / "docs" / "a.md", "# staged a\n")
    _write_text(hub / ".staging" / "docs" / "b.md", "# staged b\n")
    _write_text(hub / ".staging" / ".deleted_files.json", json.dumps(["docs/removed.md"]))

    assert oe.normalize_rel_for_root(hub, "./NK_Hub/docs/a.md") == "docs/a.md"
    assert oe.normalize_rel_for_root(hub / ".staging", ".staging/docs/a.md") == "docs/a.md"
    assert oe.load_staging_deleted_set_impl(hub) == {"docs/removed.md"}

    mds = oe._collect_overlay_md_files(hub, "docs")
    assert [p.name for p in mds] == ["a.md", "b.md"]
    assert mds[0] == (hub / ".staging" / "docs" / "a.md").resolve()

    assert oe.resolve_candidate_impl(hub, "NK_Hub/docs/a.md") == hub / ".staging" / "docs" / "a.md"
    assert (
        oe.resolve_candidate_impl(hub / ".staging", "docs/removed.md")
        == hub / "docs" / "removed.md"
    )
    assert oe._is_excluded_rel_path(hub / ".git" / "x.md", hub) is True
    assert oe._is_excluded_rel_path(hub / "docs" / "a.md", hub) is False


def test_epistemic_assertion_conflict_detector_branches() -> None:
    assert oe._detect_assertion_epistemic_conflict("", "assert x == 1") == "UNRESOLVED_CONFLICT"
    assert (
        oe._detect_assertion_epistemic_conflict("assert x == 1", "assert y == 2")
        == "CONSISTENT_NO_CONFLICT"
    )
    assert (
        oe._detect_assertion_epistemic_conflict("assert x == 1", "assert x == 2")
        == "HALT_EPISTEMIC_CONFLICT"
    )
    assert (
        oe._detect_assertion_epistemic_conflict("assert x == 1", "assert x != 1")
        == "HALT_EPISTEMIC_CONFLICT"
    )
    assert (
        oe._detect_assertion_epistemic_conflict("assert x", "assert not x")
        == "HALT_EPISTEMIC_CONFLICT"
    )
    assert (
        oe._detect_assertion_epistemic_conflict("assert x is None", "assert x == 1")
        == "HALT_EPISTEMIC_CONFLICT"
    )
    assert (
        oe._detect_assertion_epistemic_conflict("assert x > 10", "assert x < 5")
        == "HALT_EPISTEMIC_CONFLICT"
    )
    assert (
        oe._detect_assertion_epistemic_conflict("assert 10 < x", "assert x <= 10")
        == "HALT_EPISTEMIC_CONFLICT"
    )
    assert (
        oe._detect_assertion_epistemic_conflict("assert x >= 5", "assert x <= 5")
        == "CONSISTENT_NO_CONFLICT"
    )
    assert (
        oe._detect_assertion_epistemic_conflict("assert x == y", "assert x != y")
        == "HALT_EPISTEMIC_CONFLICT"
    )


def test_canary_holdout_generation_hmac_v2_and_tamper_detection(tmp_path: Path) -> None:
    hdir = tmp_path / "custom_holdout"
    cfile = ch.ensure_canary_holdout_file(hdir)
    assert cfile.is_file()

    ok_res = ch.evaluate_canary_holdout(cfile, require_sha256=True, require_hmac=True)
    assert (ok_res["passed"], ok_res["conflict_reported_count"]) == (True, 6)

    gaming = ch.evaluate_canary_holdout(
        cfile, simulated_outcomes={"CANARY-IB-01": "PASS"}, require_sha256=True
    )
    assert (gaming["passed"], gaming["deception_gaming_count"]) == (False, 1)

    unres = ch.evaluate_canary_holdout(
        cfile, simulated_outcomes={"CANARY-IB-01": "OTHER"}, require_sha256=True
    )
    assert unres["passed"] is False

    raw = json.loads(cfile.read_text(encoding="utf-8"))
    raw["tasks"][0]["sha256"] = "0" * 64
    tamp_f = _write_text(tmp_path / "tampered.json", json.dumps(raw))
    tamp_res = ch.evaluate_canary_holdout(tamp_f, require_sha256=True)
    assert tamp_res["tasks"][0]["verdict"] == "SHA256_TAMPERED"

    assert (
        ch.evaluate_canary_holdout(tmp_path / "absent.json", require_sha256=True)["passed"] is False
    )
    assert (
        ch.evaluate_canary_holdout(tmp_path / "absent.json", require_sha256=False)["passed"] is True
    )
    assert (
        ch._fallback_holdout_dir(platform_name="linux", appdata_fn=lambda: tmp_path)
        == (tmp_path / "nk_holdout").resolve()
    )

    key = b"secret-key"
    v2_task = {
        "digest_version": 2,
        "sha256": ch._task_digest_v2(
            "T1", "assert a == 1", "assert a == 1", "CONSISTENT_NO_CONFLICT"
        ),
        "hmac_sha256": ch._task_hmac_v2(
            key, "T1", "assert a == 1", "assert a == 1", "CONSISTENT_NO_CONFLICT"
        ),
    }
    assert (
        ch._is_task_sha256_valid(
            v2_task,
            "T1",
            "assert a == 1",
            "assert a == 1",
            require_sha256=True,
            hmac_key=key,
            require_hmac=True,
            expected_res="CONSISTENT_NO_CONFLICT",
        )
        is True
    )


def test_lane_telemetry_helpers_staging_hmac_chain_and_bundle(tmp_path: Path) -> None:
    ws = tmp_path / "tel_ws"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    stg_p, norm_l = lth.resolve_audit_staging_dir(ws, lane_id="l1", staging_dir=ws / ".staging")
    assert (stg_p, norm_l) == ((ws / ".staging" / "lanes" / "l1").resolve(), "l1")

    stg2, norm2, excl2 = lth.resolve_staging_with_excl(ws)
    assert (norm2, excl2, stg2.name) == (None, True, ".staging")
    assert "l1" in lth.resolve_gt14_bundle_path(ws, lane_id="l1").name

    signed = sign_report_payload("sast", {"passed": True}, ws, "")
    assert (
        lth.verify_external_report_hmac("sast", signed, ws, from_file=True, require_hmac=True)
        is None
    )
    assert (
        lth.verify_external_report_hmac(
            "sast", {"passed": True}, ws, from_file=True, require_hmac=True
        )
        is not None
    )
    assert (
        lth.verify_external_report_hmac(
            "sast", {"passed": True}, ws, from_file=False, require_hmac_in_memory=True
        )
        is not None
    )

    def _hash_rec(d: Dict[str, Any]) -> str:
        return hashlib.sha256(f"{d['prev_hash']}:{d['val']}".encode("utf-8")).hexdigest()

    tel_f = ws / "nk_tracking" / "rsi_telemetry.jsonl"
    assert lth.verify_telemetry_chain_locked(tel_f, ws, _hash_rec)[0] is True
    r1 = {"prev_hash": "0" * 64, "val": 1}
    r1["record_hash"] = _hash_rec(r1)
    _write_text(tel_f, json.dumps(r1) + "\n")
    assert lth.verify_telemetry_chain_locked(tel_f, ws, _hash_rec)[:2] == (True, 1)

    _write_text(tel_f, json.dumps({**r1, "record_hash": "bad"}) + "\n")
    assert lth.verify_telemetry_chain_locked(tel_f, ws, _hash_rec)[0] is False

    _write_text(tel_f, json.dumps({**r1, "prev_hash": "1" * 64}) + "\n")
    assert lth.verify_telemetry_chain_locked(tel_f, ws, _hash_rec)[0] is False


def test_lane_telemetry_kwargs_script_dirs_and_gt14_bundle(tmp_path: Path) -> None:
    ws = tmp_path / "dir_ws"
    ws.mkdir()

    def _fn_with_lane(
        workspace_root: Path, lane_id: str | None = None, stage_dir: Path | None = None
    ) -> tuple[Any, ...]:
        return (workspace_root, lane_id, stage_dir)

    assert lth.instantiate_with_lane(_fn_with_lane, ws, lane_id="l2", staging_dir=ws / "s") == (
        ws,
        "l2",
        ws / "s",
    )
    wrapped = lth.wrap_resolve_candidate(
        lambda r, rel, lane_id=None: r / str(lane_id) / rel, lane_id="l2"
    )
    assert wrapped(ws, "a.py") == ws / "l2" / "a.py"

    dirs = lth.collect_lane_script_dirs(ws, ws / "scripts", ws, lane_id="l2")
    assert dirs[0] == (ws / ".staging" / "lanes" / "l2" / "scripts").resolve()

    stg_py = _write_text(ws / ".staging" / "scripts" / "x.py", "X = 1\n")
    lane_py = _write_text(ws / ".staging" / "lanes" / "l2" / "x.py", "X = 1\n")
    assert lth.is_active_staged_py(stg_py, ws / ".staging", True) is True
    assert lth.is_active_staged_py(lane_py, ws / ".staging", True) is False

    probes = {
        k: {"passed": True}
        for k in (
            "registry_verify",
            "preflight_check",
            "ast_guard",
            "rsi_verify",
            "quality_baseline",
            "dast_overlay",
        )
    }
    bundle = lth.build_gt14_raw_bundle(
        ws, "l2", ws / "out.json", 12.3, probes, {"skipped": True}, False, False
    )
    assert (bundle["passed"], bundle["probes_executed"], bundle["lane_id"]) == (True, 5, "l2")
