# -*- coding: utf-8 -*-
"""Domain suite: ecosystem ADR tiers, RSI profiles, blind-panel shuffling, dispatch, watchdog."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Dict, List, Tuple

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

import adr_engine
from _internal.adr_engine.chain_and_prompt import (
    GENESIS_SHA256,
    build_adr_entry_markdown,
    compute_adr_event_sha256,
    compute_adr_event_sha256_record,
    parse_decisions_md,
    verify_decisions_chain,
)
from _internal.rsi_convergence_engine import blind_panel_diff as bpd
from _internal.rsi_convergence_engine import rsi_loop_cli_helpers as rlch
import ecosystem_watchdog as ew
import rsi_loop

pytestmark = [pytest.mark.fast]


def _make_madr_body(choice: str = "B") -> str:
    return (
        f"Context: governance check. Opzioni: A or B. Decision: {choice}. "
        "Conseguenze: bounded risk. Revisit-If: schema changes."
    )


def test_adr_digest_backward_compat_and_optional_metadata() -> None:
    invs = [{"type": "require_file", "path": "scripts/adr_engine.py"}]
    body = _make_madr_body()
    base_sha = compute_adr_event_sha256(
        "ADR-0001", "Base", "ACCEPTED", "2026-12-28", [], invs, GENESIS_SHA256, body
    )
    none_sha = compute_adr_event_sha256_record(
        {
            "adr_id": "ADR-0001",
            "title": "Base",
            "status": "ACCEPTED",
            "date": "2026-12-28",
            "supersedes": [],
            "invariants": invs,
            "prev_event_sha256": GENESIS_SHA256,
            "body": body,
            "tier": None,
            "inherits": None,
            "profile": None,
            "scope": None,
        }
    )
    tier_sha = compute_adr_event_sha256_record(
        {
            "adr_id": "ADR-0001",
            "title": "Base",
            "status": "ACCEPTED",
            "date": "2026-12-28",
            "supersedes": [],
            "invariants": invs,
            "prev_event_sha256": GENESIS_SHA256,
            "body": body,
            "tier": "project",
            "inherits": "ECO-ADR-0001",
            "profile": "generic",
            "scope": "local",
        }
    )
    assert base_sha == none_sha
    assert tier_sha != base_sha

    eco_sec, eco_sha = build_adr_entry_markdown(
        "",
        title="Ecosystem Policy",
        decision=body,
        invariants=invs,
        date="2026-12-28",
        tier="ecosystem",
        inherits="none",
        profile="control-plane",
        scope="all-floors",
    )
    assert "## ECO-ADR-0001: Ecosystem Policy" in eco_sec
    eco_chain = verify_decisions_chain(eco_sec)
    assert eco_chain["valid"] is True
    assert eco_chain["head_sha256"] == eco_sha
    parsed = parse_decisions_md(eco_sec)
    assert parsed[0]["tier"] == "ecosystem"
    assert parsed[0]["profile"] == "control-plane"
    assert verify_decisions_chain(eco_sec.replace("ecosystem", "project"))["valid"] is False


def test_adr_grandfathering_chain_boundaries() -> None:
    anchor = "a" * 64
    invs = [{"type": "require_file", "path": "marker.py"}]
    sec70, sha70 = build_adr_entry_markdown(
        "",
        title="Post Grandfather",
        decision=_make_madr_body(),
        invariants=invs,
        date="2026-12-28",
        grandfather_through=69,
        grandfather_sha256=anchor,
    )
    assert "## ADR-0070: Post Grandfather" in sec70
    ok_chain = verify_decisions_chain(sec70, grandfather_through=69, grandfather_sha256=anchor)
    assert ok_chain["valid"] is True and ok_chain["head_sha256"] == sha70
    assert (
        verify_decisions_chain(sec70, grandfather_through=69, grandfather_sha256="b" * 64)["valid"]
        is False
    )
    assert (
        verify_decisions_chain(sec70, grandfather_through=-1, grandfather_sha256=anchor)["valid"]
        is False
    )
    assert (
        verify_decisions_chain(sec70, grandfather_through=68, grandfather_sha256=anchor)["valid"]
        is False
    )


def test_adr_cli_append_write_and_verify_ecosystem(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    anchor = "a" * 64
    invs = [{"type": "require_file", "path": "marker.py"}]
    body = _make_madr_body()
    eco_dir = tmp_path / "eco"
    eco_dir.mkdir()
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    (proj_dir / "marker.py").write_text("OK = 1\n", encoding="utf-8")
    inv_json = json.dumps(invs[0])

    rc_dry = adr_engine.main(
        [
            "--append",
            "--root",
            str(eco_dir),
            "--tier",
            "ecosystem",
            "--title",
            "Eco Init",
            "--decision",
            body,
            "--invariant",
            inv_json,
            "--json",
        ]
    )
    out_dry = json.loads(capsys.readouterr().out)
    assert rc_dry == 0 and out_dry["passed"] is True
    assert "written" not in out_dry
    assert not (eco_dir / "DECISIONS.md").exists()

    rc_wr = adr_engine.main(
        [
            "--append",
            "--write",
            "--root",
            str(eco_dir),
            "--tier",
            "ecosystem",
            "--title",
            "Eco Init",
            "--decision",
            body,
            "--invariant",
            inv_json,
            "--json",
        ]
    )
    out_wr = json.loads(capsys.readouterr().out)
    assert rc_wr == 0 and out_wr["written"] is True
    assert (eco_dir / "DECISIONS.md").is_file()

    rc_gf = adr_engine.main(
        [
            "--append",
            "--write",
            "--root",
            str(proj_dir),
            "--grandfather-through",
            "69",
            "--grandfather-sha256",
            anchor,
            "--title",
            "Project Rule",
            "--decision",
            body,
            "--invariant",
            inv_json,
            "--json",
        ]
    )
    out_gf = json.loads(capsys.readouterr().out)
    assert rc_gf == 0 and "ADR-0070" in out_gf["markdown"]

    rc_eco = adr_engine.main(
        [
            "--verify-ecosystem",
            "--root",
            str(proj_dir),
            "--parent-decisions",
            str(eco_dir / "DECISIONS.md"),
            "--grandfather-through",
            "69",
            "--grandfather-sha256",
            anchor,
            "--json",
        ]
    )
    out_eco = json.loads(capsys.readouterr().out)
    assert rc_eco == 0 and out_eco["passed"] is True and out_eco["local_chain_valid"] is True


def test_rsi_profile_mapping_and_scan_dirs(tmp_path: Path) -> None:
    app_dir = tmp_path / "sample_app"
    (app_dir / "custom_pkg").mkdir(parents=True)
    (app_dir / "custom_pkg" / "service.py").write_text("VALUE = 1\n", encoding="utf-8")
    (app_dir / "nk_project.json").write_text(
        json.dumps(
            {
                "governance_tier": "tier-3",
                "code_shape": {"profile": "app-repo", "scan_dirs": ["custom_pkg"]},
            }
        ),
        encoding="utf-8",
    )
    assert rlch.resolve_rsi_profile(app_dir, "auto") == "app-repo-fullstack"
    assert rlch.resolve_rsi_profile(app_dir, "orchestration") == "generic"
    assert rlch.resolve_rsi_profile(app_dir, "docs-asset") == "generic"
    assert rlch.resolve_rsi_profile(app_dir, "control-plane") == "control-plane"

    ast_targets = rlch._discover_static_ast_targets(app_dir, None)
    cs_targets, rel_base = rlch._discover_code_shape_targets(app_dir, None)
    assert [p.name for p in ast_targets] == ["service.py"]
    assert [p.name for p in cs_targets] == ["service.py"]
    assert rel_base == app_dir


def test_rsi_ecosystem_index_locks_and_chunk_compat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    idx_path = tmp_path / "ECOSYSTEM_INDEX.json"
    gen_dir = tmp_path / "gen_repo"
    (gen_dir / "src").mkdir(parents=True)
    (gen_dir / "src" / "helper.py").write_text("ANSWER = 42\n", encoding="utf-8")
    idx_path.write_text(
        json.dumps({"repos": [{"name": "gen_repo", "path": str(gen_dir), "profile": "generic"}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("NK_ECOSYSTEM_INDEX_PATH", str(idx_path))
    assert rlch.resolve_rsi_profile(gen_dir, "auto") == "generic"

    gate_ok = rsi_loop.run_check_gate(gen_dir, strict=True, with_ecosystem=True, profile="auto")
    assert gate_ok["passed"] is True
    assert gate_ok["profile"] == "generic"
    assert gate_ok["details"]["oracle_governance_locks"]["status"] == "advisory_absent"
    assert gate_ok["details"]["ecosystem_registry"]["status"] == "advisory_index_ok"

    (gen_dir / "nk_tracking").mkdir()
    (gen_dir / "nk_tracking" / "oracle_lock.json").write_text("{broken", encoding="utf-8")
    present, errs = rlch.check_locks_component(gen_dir, strict=True, profile="generic")
    assert present is True and len(errs) == 1
    gate_bad = rsi_loop.run_check_gate(gen_dir, strict=True, profile="generic")
    assert gate_bad["passed"] is False
    assert "oracle_governance_locks" in gate_bad["failed_components"]

    scr_dir = str(HUB_ROOT / "scripts")
    r3 = rlch._eval_code_shape_chunk((scr_dir, {}, [("src/helper.py", b"ANSWER = 42\n")]))
    r4 = rlch._eval_code_shape_chunk(
        (scr_dir, {}, [("src/helper.py", b"ANSWER = 42\n")], "app-repo")
    )
    assert len(r3) == 1 and len(r4) == 1 and r3[0]["bytes"] == r4[0]["bytes"]


def test_blind_panel_diff_deterministic_hunk_shuffle(tmp_path: Path) -> None:
    multi_diff = "\n".join(
        [
            "diff --git a/one.py b/one.py",
            "--- a/one.py",
            "+++ b/one.py",
            "@@ -1,1 +1,1 @@",
            "-a = 1",
            "+a = 2",
            "diff --git a/two.py b/two.py",
            "--- a/two.py",
            "+++ b/two.py",
            "@@ -1,1 +1,1 @@",
            "-b = 1",
            "+b = 2",
            "diff --git a/three.py b/three.py",
            "--- a/three.py",
            "+++ b/three.py",
            "@@ -1,1 +1,1 @@",
            "-c = 1",
            "+c = 2",
            "diff --git a/four.py b/four.py",
            "--- a/four.py",
            "+++ b/four.py",
            "@@ -1,1 +1,1 @@",
            "-d = 1",
            "+d = 2",
            "",
        ]
    )
    diff_f = tmp_path / "multi.diff"
    diff_f.write_text(multi_diff, encoding="utf-8")
    expected_sha = hashlib.sha256(multi_diff.encode("utf-8")).hexdigest()

    d1, _, m1 = bpd._resolve_prepare_diff_and_files(
        diff_f, "one.py,two.py,three.py,four.py", None, None, False, None, 0, reviewer_slot=1
    )
    d2, _, m2 = bpd._resolve_prepare_diff_and_files(
        diff_f, "one.py,two.py,three.py,four.py", None, None, False, None, 0, reviewer_slot=2
    )
    d1_repeat, _, _ = bpd._resolve_prepare_diff_and_files(
        diff_f, "one.py,two.py,three.py,four.py", None, None, False, None, 0, reviewer_slot=1
    )
    assert m1["diff_sha256"] == expected_sha
    assert m2["diff_sha256"] == expected_sha
    assert m1["hunks_shuffled"] is True and m2["hunks_shuffled"] is True
    assert d1 == d1_repeat
    assert d1 != d2
    for token in ("a/one.py", "a/two.py", "a/three.py", "a/four.py"):
        assert token in d1 and token in d2

    p1 = bpd.build_blind_verifier_prompt(multi_diff, "check", ["one.py"], reviewer_slot=1)
    p2 = bpd.build_blind_verifier_prompt(multi_diff, "check", ["one.py"], reviewer_slot=2)
    assert p1 != p2
    assert "a/one.py" in p1 and "a/four.py" in p2


def _exec_wave_dispatch(raw_args: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    calls: List[Dict[str, Any]] = []
    wf_path = HUB_ROOT / ".agents" / "workflows" / "nk_wave_dispatch.py"
    src = wf_path.read_text(encoding="utf-8")

    async def _fake_agent(**kwargs: Any) -> Dict[str, Any]:
        calls.append(dict(kwargs))
        return {"status": "PASS", "summary": "ok"}

    async def _fake_parallel(items: List[Any], fn: Any) -> List[Any]:
        return [await fn(it) for it in items]

    body_src = src.split("\n_ALLOWED_LEAF_AGENTS", 1)
    assert len(body_src) == 2
    head_clean = [
        ln
        for ln in body_src[0].splitlines()
        if ln.strip() != "from __future__ import annotations"
        and not ln.strip().startswith("if TYPE_CHECKING:")
        and not ln.startswith("    ")
    ]
    body_lines = head_clean + ("_ALLOWED_LEAF_AGENTS" + body_src[1]).splitlines()
    preamble = "async def __runner():\n    global args, phase, log, agent, parallel\n"
    indented = "\n".join(f"    {ln}" for ln in body_lines)
    epilogue = "\n    globals().update({k: v for k, v in locals().items() if k != '__runner'})\n"
    runner_src = preamble + indented + epilogue
    with tempfile.TemporaryDirectory() as tmp_dir:
        mod_path = Path(tmp_dir) / "nk_wave_dispatch_test.py"
        mod_path.write_text(runner_src, encoding="utf-8", newline="\n")
        spec = importlib.util.spec_from_file_location("nk_wave_dispatch_test", mod_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        mod.__dict__.update(
            {
                "args": raw_args,
                "phase": lambda _n: None,
                "log": lambda *_a: None,
                "agent": _fake_agent,
                "parallel": _fake_parallel,
            }
        )
        spec.loader.exec_module(mod)
        asyncio.run(mod.__runner())
        return dict(vars(mod)), calls


def _wave_task(idx: int, ws: str = "branch") -> Dict[str, Any]:
    return {
        "type_name": "NK-Builder-Agent",
        "prompt": f"Work item {idx}",
        "workspace": ws,
        "declared_write_set": [f"src/mod_{idx}.py"],
    }


def test_wave_dispatch_fanout_and_workspace_modes() -> None:
    ns, calls = _exec_wave_dispatch(
        {
            "mission_id": "M1",
            "wave_id": "W1",
            "tasks": [_wave_task(1, "inherit"), _wave_task(2, "branch"), _wave_task(3, "share")],
        }
    )
    assert (ns["DEFAULT_MAX_FANOUT"], ns["HARD_MAX_FANOUT"], ns["_MAX_WAVE_TASKS"]) == (3, 6, 3)
    assert [c["workspace"] for c in calls] == ["inherit", "branch", "share"]

    with pytest.raises(ValueError, match="tasks"):
        _exec_wave_dispatch(
            {"mission_id": "M1", "wave_id": "W2", "tasks": [_wave_task(i) for i in range(1, 5)]}
        )
    _, calls_ov = _exec_wave_dispatch(
        {
            "mission_id": "M1",
            "wave_id": "W2",
            "user_override": True,
            "tasks": [_wave_task(i) for i in range(1, 5)],
        }
    )
    assert len(calls_ov) == 4
    with pytest.raises(ValueError, match="tasks"):
        _exec_wave_dispatch(
            {
                "mission_id": "M1",
                "wave_id": "W3",
                "user_override": True,
                "tasks": [_wave_task(i) for i in range(1, 8)],
            }
        )
    with pytest.raises(ValueError, match="ws_mode"):
        _exec_wave_dispatch(
            {"mission_id": "M1", "wave_id": "W4", "tasks": [_wave_task(1, "invalid")]}
        )


def test_wave_dispatch_coord_leases_overlap_and_hmac(tmp_path: Path) -> None:
    ns, _ = _exec_wave_dispatch({"mission_id": "M1", "wave_id": "W0", "tasks": [_wave_task(1)]})
    checker = ns["check_coord_leases_overlap"]
    key = b"unit-test-hmac-key"
    lease_doc = {
        "leases": [
            {"owner": "peer-a", "status": "active", "write_set": ["src/mod_2.py"]},
            {"owner": "peer-b", "status": "released", "write_set": ["src/mod_3.py"]},
        ]
    }
    canon = json.dumps(lease_doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    signed_doc = {**lease_doc, "hmac_sha256": hmac.new(key, canon, hashlib.sha256).hexdigest()}
    leases_f = tmp_path / "coord_leases.json"
    leases_f.write_text(json.dumps(signed_doc), encoding="utf-8")

    ok_free, errs_free = checker(
        leases_f, ["src/mod_3.py"], expected_hmac_key=key, require_hmac=True
    )
    assert ok_free is True and errs_free == []
    ok_hit, errs_hit = checker(leases_f, ["src/mod_2.py"], expected_hmac_key=key, require_hmac=True)
    assert ok_hit is False and any("coord_lease_overlap" in e for e in errs_hit)
    ok_bad_key, errs_bad_key = checker(
        leases_f, ["src/mod_9.py"], expected_hmac_key=b"wrong-key", require_hmac=True
    )
    assert ok_bad_key is False and "coord_leases_hmac_mismatch" in errs_bad_key


def test_ecosystem_watchdog_checks_and_cli_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    idx_dir = tmp_path / "index"
    idx_dir.mkdir()
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    (repo_a / "contracts").mkdir(parents=True)
    (repo_b / "contracts").mkdir(parents=True)
    abi_payload = json.dumps({"schema": "cabina-abi-v1", "version": "1.0.0"}, indent=2)
    (repo_a / "contracts" / "cabina_abi_v1.json").write_text(abi_payload, encoding="utf-8")
    (repo_b / "contracts" / "cabina_abi_v1.json").write_text(abi_payload, encoding="utf-8")

    pyz_file = tmp_path / "tool.pyz"
    pyz_file.write_bytes(b"deterministic-archive-bytes")
    pyz_sha = hashlib.sha256(pyz_file.read_bytes()).hexdigest()

    temp_box = tmp_path / "fake_temp"
    temp_box.mkdir()
    (temp_box / "small.tmp").write_bytes(b"x" * 64)

    (idx_dir / "ECOSYSTEM_INDEX.json").write_text(
        json.dumps(
            {
                "repos": [
                    {"id": "a", "path": str(repo_a), "profile": "control-plane"},
                    {"id": "b", "path": str(repo_b), "profile": "generic"},
                ],
                "pyz_pins": [{"name": "tool", "path": str(pyz_file), "sha256": pyz_sha}],
            }
        ),
        encoding="utf-8",
    )
    (idx_dir / "gc_policy.json").write_text(json.dumps({"max_temp_bytes": 4096}), encoding="utf-8")

    rep_ok = ew.run_watchdog(idx_dir, temp_dir=temp_box)
    assert rep_ok["passed"] is True
    assert rep_ok["written"] is True
    assert (idx_dir / "watchdog_last_report.json").is_file()

    dry_rep = ew.run_watchdog(
        idx_dir, report_path=idx_dir / "never_written.json", dry_run=True, temp_dir=temp_box
    )
    assert dry_rep["passed"] is True and not (idx_dir / "never_written.json").exists()

    # Fail-closed on WinError 5 / PermissionError in os.lstat
    real_lstat = os.lstat

    def _deny_repo_b(p: Any, *args: Any, **kwargs: Any) -> Any:
        if "repo_b" in str(p):
            err = PermissionError(13, "Access is denied")
            err.winerror = 5  # type: ignore[attr-defined]
            raise err
        return real_lstat(p, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", _deny_repo_b)
    rep_deny = ew.run_watchdog(idx_dir, dry_run=True, temp_dir=temp_box)
    assert rep_deny["passed"] is False
    assert any("access_denied_winerror5" in e for e in rep_deny["errors"])
    monkeypatch.setattr(os, "lstat", real_lstat)

    # ABI drift + pyz mismatch + temp budget overflow
    (repo_b / "contracts" / "cabina_abi_v1.json").write_text(
        json.dumps({"schema": "cabina-abi-v1", "version": "2.0.0"}), encoding="utf-8"
    )
    pyz_file.write_bytes(b"tampered")
    (temp_box / "big.tmp").write_bytes(b"z" * 5000)
    rep_fail = ew.run_watchdog(idx_dir, dry_run=True, temp_dir=temp_box)
    assert rep_fail["passed"] is False
    assert rep_fail["checks"]["abi_parity"]["passed"] is False
    assert rep_fail["checks"]["pyz_pins"]["passed"] is False
    assert rep_fail["checks"]["temp_budget"]["passed"] is False

    # Direct CLI entrypoint check (fail exit code 2 + structured JSON)
    rc_fail = ew.main(["--index-dir", str(idx_dir), "--dry-run", "--json"])
    assert rc_fail == 2
    cli_json = json.loads(capsys.readouterr().out)
    assert cli_json["passed"] is False


def test_workflow_docs_allow_combined_ecosystem_execution() -> None:
    swarm_txt = (HUB_ROOT / ".agents" / "workflows" / "swarm.md").read_text(encoding="utf-8")
    team_txt = (HUB_ROOT / ".agents" / "workflows" / "teamwork.md").read_text(encoding="utf-8")
    for text in (swarm_txt, team_txt):
        assert "solo nk_hub" not in text.lower()
        assert "solo `nk_hub`" not in text.lower()
        assert "solo `nk proget/locale/*`" not in text.lower()
        assert "coord_leases.json" in text
        assert "2pc" in text.lower()
        assert "ex-06" in text.lower()
        assert "gate-0" in text.lower()
        assert "gate #2" in text.lower()
