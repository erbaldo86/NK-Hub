# [ROLE]: Zero-Mock branch tests for ast_guard facade, nk_verify facade, rsi_loop, command_ledger.
"""Zero-Mock branch tests for ast_guard_validator, nk_verify_engine, rsi_loop, command_ledger."""

from __future__ import annotations

import json
import sys
import types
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

import ast_guard_validator as agv
import nk_verify_engine as nve
import rsi_loop as rsil
from _internal.nk_common import command_ledger as cl


def test_ast_guard_facade_targets_and_root_resolvers(tmp_path: Path) -> None:
    assert "ASTGuardValidator" in dir(agv)
    assert agv.ASTGuardValidator is not None
    with pytest.raises(AttributeError):
        getattr(agv, "NoSuchAgvAttr_XYZ")

    empty_ws = tmp_path / "empty"
    empty_ws.mkdir()
    _, _, err_empty = agv._collect_direct_targets_and_files([("all", False)], empty_ws)
    assert err_empty is not None and "NO_SCAN_ROOTS" in err_empty

    ws = tmp_path / "ws"
    (ws / "scripts").mkdir(parents=True)
    py_f = ws / "scripts" / "ok.py"
    py_f.write_text("x = 1\n", encoding="utf-8")
    files, tgts, err_ok = agv._collect_direct_targets_and_files([("all", False)], ws)
    assert (err_ok, py_f in files, len(tgts)) == (None, True, 1)

    assert agv._collect_direct_targets_and_files([("", False)], ws)[2] is not None
    assert (
        agv._collect_direct_targets_and_files([(str(ws / "missing.py"), False)], ws)[2] is not None
    )
    assert agv._collect_direct_targets_and_files([(str(py_f), True)], ws)[2] is not None

    ext_f = tmp_path / "ext" / "m.py"
    ext_f.parent.mkdir()
    ext_f.write_text("y = 2\n", encoding="utf-8")
    assert agv._resolve_external_targets_root(ws, [ext_f]) == ext_f.parent.resolve()
    assert agv._resolve_external_targets_root(ws, [py_f]) is None
    assert agv._resolve_probe_root(types.SimpleNamespace(root=None), ws, ws, ws, None, [ext_f]) == (
        ext_f.parent.resolve()
    )


def test_ast_guard_facade_scan_emit_and_sast_signature(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "sast.key"))
    ws = tmp_path / "ws"
    (ws / "scripts").mkdir(parents=True)
    good = ws / "scripts" / "good.py"
    good.write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    bad = ws / "scripts" / "bad.py"
    bad.write_text("def broken(:\n", encoding="utf-8")

    ns_txt = types.SimpleNamespace(json=False, output_json=str(tmp_path / "out.json"))
    validator = agv.ASTGuardValidator()
    v_cnt, _s_cnt, items, _qd = agv._scan_python_files_batch(
        [good, bad, ws / "scripts" / "absent.py"],
        ns_txt,
        validator,
        ws,
        agv._resolve_production_counterpart,
    )
    assert v_cnt >= 2 and len(items) >= 2

    pay = {"status": "PASS", "passed": True}
    agv._attach_sast_signature(pay, ws, None, (ws, ws / ".staging", set()))
    assert "report_signature" in pay

    written: list[Path] = []
    rc_pass = agv._emit_ast_guard_cli_output(
        ns_txt, {"status": "PASS"}, 0, 1, lambda p, _d: written.append(p)
    )
    rc_unv = agv._emit_ast_guard_cli_output(
        ns_txt, {"status": "UNVERIFIED"}, 0, 1, lambda p, _d: written.append(p), exit_rc=0
    )
    rc_fail = agv._emit_ast_guard_cli_output(
        types.SimpleNamespace(json=True, output_json=None),
        {"status": "FAIL"},
        2,
        1,
        lambda _p, _d: None,
    )
    rc_err = agv._fail_closed_missing_cli(ns_txt, "bad cli", lambda p, _d: written.append(p))
    capsys.readouterr()
    assert (rc_pass, rc_unv, rc_fail, rc_err, len(written)) == (0, 0, 1, 2, 3)


def test_nk_verify_engine_facade_doctor_changes_and_lenses(tmp_path: Path) -> None:
    diff_f = tmp_path / "diff.patch"
    diff_f.write_text(
        "--- a/scripts/a.py\n+++ b/scripts/a.py\n@@ -1 +1 @@\n-x=1\n+x=2\n", encoding="utf-8"
    )
    cov_f = tmp_path / "cov.json"
    cov_f.write_text(
        json.dumps({"files": {"scripts/a.py": {}, "tests/test_a.py": {}}}), encoding="utf-8"
    )

    ns_ok = types.SimpleNamespace(
        files=["scripts/a.py"], base_ref=None, diff_file=str(diff_f), coverage_file=str(cov_f)
    )
    files, diff_txt = nve._resolve_changes(tmp_path, ns_ok)
    assert files == ["scripts/a.py"] and "+x=2" in diff_txt

    with pytest.raises(ValueError, match="base_ref"):
        nve._resolve_changes(
            tmp_path, types.SimpleNamespace(files=[], base_ref="bad;ref", diff_file=None)
        )

    filtered = nve._load_coverage_json(ns_ok, tmp_path)
    assert filtered is not None and "scripts/a.py" in filtered["files"]
    assert "tests/test_a.py" not in filtered["files"]

    doc_all = nve._handle_doctor(ns_ok, {"which_fn": lambda n: f"/bin/{n}"})
    doc_part = nve._handle_doctor(
        ns_ok, {"which_fn": lambda n: "/bin/ruff" if n == "ruff" else None}
    )
    doc_none = nve._handle_doctor(ns_ok, {"which_fn": lambda _n: None})
    assert (doc_all["status"], doc_part["status"], doc_none["status"]) == (
        "PASS",
        "PARTIAL",
        "UNVERIFIED",
    )

    lenses = nve._handle_prepare_lenses(
        tmp_path,
        types.SimpleNamespace(
            files=["scripts/a.py"],
            base_ref=None,
            diff_file=str(diff_f),
            profile="quick",
            requirements=None,
        ),
    )
    assert isinstance(lenses, dict) and len(lenses) >= 1

    cand_f = tmp_path / "cands.json"
    cand_f.write_text('[{"id": "C1", "summary": "check"}]', encoding="utf-8")
    disp = nve._handle_prepare_disprover(
        tmp_path,
        types.SimpleNamespace(
            files=[], base_ref=None, diff_file=str(diff_f), candidates_file=str(cand_f)
        ),
    )
    assert isinstance(disp, str) and len(disp) > 10


def test_rsi_loop_check_gate_and_stop_reason(tmp_path: Path) -> None:
    pass_res = rsil.run_check_gate(tmp_path, components_override=["ast", "locks"])
    assert (pass_res["passed"], pass_res["g_hard"], pass_res["q_v2"]) == (True, 1, 100.0)

    empty_fail = rsil.run_check_gate(tmp_path, components_override=[])
    assert (
        empty_fail["passed"] is False
        and "empty_measured_components" in empty_fail["failed_components"]
    )

    st_conv = {"prev_q": None, "plateau_hits": 0, "converged": False, "last_heal": None}
    assert rsil._evaluate_loop_stop_reason({"passed": True}, True, 100.0, st_conv) == "CONVERGED"
    assert st_conv["converged"] is True

    st_circ = {"prev_q": None, "plateau_hits": 0, "converged": False, "last_heal": {"halted": True}}
    assert (
        rsil._evaluate_loop_stop_reason({"passed": False}, False, 50.0, st_circ) == "CIRCUIT_OPEN"
    )

    st_plat = {"prev_q": 50.0, "plateau_hits": 1, "converged": False, "last_heal": None}
    assert rsil._evaluate_loop_stop_reason({"passed": False}, False, 50.0, st_plat) == "PLATEAU"


def test_command_ledger_append_verify_tail_and_tamper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    ledger_p = tmp_path / "cmd_ledger.jsonl"
    key_p = tmp_path / "cmd.key"
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(ledger_p))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))
    repo = tmp_path / "repo"
    repo.mkdir()

    assert cl.verify_command_ledger(repo, key_path=key_p)["entries_count"] == 0
    assert cl.read_ledger_tail(repo, tail_limit=5, key_path=key_p)["entries"] == []

    e1 = cl.append_ledger_entry(
        repo,
        conv_id="c1",
        tool_name="nk_verify",
        exit_code=0,
        staging_manifest_sha256="a" * 64,
        key_path=key_p,
    )
    e2 = cl.append_ledger_entry(
        repo, conv_id="c1", tool_name="nk_promote", exit_code=0, key_path=key_p
    )
    assert (e1["seq"], e2["seq"], e2["prev_hash"]) == (1, 2, e1["record_hash"])

    ver = cl.verify_command_ledger(repo, key_path=key_p)
    assert (ver["valid"], ver["entries_count"]) == (True, 2)
    tail = cl.read_ledger_tail(repo, tail_limit=1, key_path=key_p)
    assert (tail["valid"], len(tail["entries"]), tail["entries"][0]["seq"]) == (True, 1, 2)

    # Tamper line 2 -> fail-closed
    lines = ledger_p.read_text(encoding="utf-8").splitlines()
    mut = json.loads(lines[1])
    mut["tool_name"] = "tampered"
    ledger_p.write_text(lines[0] + "\n" + json.dumps(mut) + "\n", encoding="utf-8")
    assert cl.verify_command_ledger(repo, key_path=key_p)["valid"] is False
    with pytest.raises(ValueError, match="corrotto"):
        cl.append_ledger_entry(repo, conv_id="c1", tool_name="after_tamper", key_path=key_p)


def test_command_ledger_inputs_and_worker_budget_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NK_GLOBAL_WORKER_CAP", "8")
    assert cl._resolve_global_cap() == 8
    assert cl.compute_fair_worker_budget(1, 4, cap=8) == 1
    assert cl.compute_fair_worker_budget(6, 2, cap=8) == 4

    with pytest.raises(ValueError, match="obbligatori"):
        cl._validate_append_inputs("", "tool", 0, "")
    with pytest.raises(ValueError, match="exit_code"):
        cl._validate_append_inputs("c1", "tool", True, "")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="staging_manifest_sha256"):
        cl._validate_append_inputs("c1", "tool", 0, "not_sha")
    with pytest.raises(ValueError, match="tail_limit"):
        cl.read_ledger_tail(tmp_path, tail_limit=True)  # type: ignore[arg-type]

    bp = tmp_path / "wb.json"
    with cl.WorkerBudgetSlot(1, budget_path=bp) as s1:
        assert s1.workers == 1
    with cl.WorkerBudgetSlot(4, budget_path=bp) as s4:
        assert 1 <= s4.workers <= 4
    assert json.loads(bp.read_text(encoding="utf-8"))["slots"] == {}
