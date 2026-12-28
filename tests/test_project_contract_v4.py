# -*- coding: utf-8 -*-
"""Tests for unified 6-floor nk_project_contract v4.0, governance sync, SARIF, and Floor 4 gate."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
ECO_ROOT = HUB_ROOT.parents[1]
INDEX_JSON = ECO_ROOT / "index" / "ECOSYSTEM_INDEX.json"

if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_common import code_shape as cs
from _internal.nk_common import nk_project_contract as npc
from _internal.nk_verify_engine import sarif_normalizer as sn
from _internal.win32_2pc_engine import canary_preswap
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError


def _load_index_entries() -> dict[str, dict[str, object]]:
    doc = json.loads(INDEX_JSON.read_text(encoding="utf-8-sig"))
    return dict(doc["entries"])


def _assert_floor_contract(slug: str, meta: dict[str, object]) -> None:
    repo = Path(str(meta["abs_path"]))
    contract = npc.load_project_contract(repo)
    assert contract.online_readonly is False, slug
    assert contract.profile == meta["profile"], f"{slug}: {contract.profile}"
    assert contract.floor == meta["floor"], slug
    assert contract.index_governance_tier == meta["governance_tier"], slug
    exp_tier = (
        "hub-sovereign"
        if meta["floor"] == 2
        else ("nk-platform" if meta["floor"] in (3, 4) else "nk-app")
    )
    exp_role = "HUB_SOVEREIGN" if meta["floor"] in (2, 3, 4) else "EXTERNAL_APP"
    assert contract.governance_tier == exp_tier, slug
    assert contract.repo_role == exp_role, slug
    if meta["floor"] in (3, 4):
        assert contract.governance_mode == meta["governance_mode"], slug


@pytest.mark.fast
def test_all_live_six_floor_repos_read_only() -> None:
    entries = _load_index_entries()
    floor_repos = [
        (slug, meta)
        for slug, meta in entries.items()
        if meta.get("floor") in (2, 3, 4, 5) and Path(str(meta["abs_path"])).is_dir()
    ]
    assert len(floor_repos) >= 13
    for slug, meta in floor_repos:
        _assert_floor_contract(slug, meta)


@pytest.mark.fast
def test_archive_entry_is_readonly() -> None:
    entries = _load_index_entries()
    arch_path = Path(str(entries["_archivio_progetti"]["abs_path"]))
    contract = npc.load_project_contract(arch_path)
    assert contract.online_readonly is True
    assert contract.repo_role == "ONLINE_READONLY"


@pytest.mark.fast
def test_evil_app_escalation_rejected_and_fail_closed(tmp_path: Path) -> None:
    for parent_rel in (
        "projects/NK Progetti/EvilApp",
        "NK Proget/Locale/EvilApp",
        "NK_External_Projects/EvilApp",
        "EvilApp",
    ):
        evil = tmp_path / parent_rel
        evil.mkdir(parents=True)
        (evil / "nk_project.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "name": "EvilApp",
                    "profile": "control-plane",
                    "governance_tier": "hub-sovereign",
                }
            ),
            encoding="utf-8",
        )
        c = npc.load_project_contract(evil)
        assert c.governance_tier not in ("hub-sovereign", "nk-platform"), parent_rel

    spoof_ext = tmp_path / "projects" / "NK Progetti" / "NK Board"
    spoof_ext.mkdir(parents=True)
    (spoof_ext / "nk_project.json").write_text(
        json.dumps(
            {"schema_version": 2, "profile": "control-plane", "governance_tier": "nk-platform"}
        ),
        encoding="utf-8",
    )
    sc = npc.load_project_contract(spoof_ext)
    assert sc.governance_tier == "nk-app"
    assert sc.repo_role == "EXTERNAL_APP"

    empty = tmp_path / "unknown_empty"
    empty.mkdir()
    ec = npc.load_project_contract(empty)
    assert (ec.profile, ec.governance_tier, ec.source) == (
        "generic",
        "external",
        "fallback:default",
    )

    for bad_sv in (True, False):
        bad = tmp_path / f"bool_sv_{bad_sv}"
        bad.mkdir()
        (bad / "nk_project.json").write_text(
            json.dumps({"schema_version": bad_sv, "profile": "control-plane"}), encoding="utf-8"
        )
        bc = npc.load_project_contract(bad)
        assert bc.project_json_corrupt is True
        assert bc.baseline_invalid is True
        assert bc.profile == "generic"
        assert bc.governance_tier == "external"

    rep_dir = tmp_path / "reparse_cfg"
    rep_dir.mkdir()
    (rep_dir / "nk_project.json").write_text('{"schema_version": 2}', encoding="utf-8")
    rc = npc.load_project_contract(rep_dir, reparse_fn=lambda p: Path(p).name == "nk_project.json")
    assert rc.online_readonly is True
    assert rc.source == "nk_project.json:reparse"


@pytest.mark.fast
def test_canary_preswap_rejects_huge_src_file_on_nk_board() -> None:
    board_root = Path(r"C:\Antigravity\orchestration\NK Board")
    assert board_root.is_dir()
    huge_src = ("for _idx in range(1):\n    pass\n" + "VALUE = 1\n" * 800).encode("utf-8")
    staged = [
        (board_root / "src" / "nk_board" / "huge.py", "src/nk_board/huge.py", False, huge_src)
    ]
    with pytest.raises(TwoPhaseCommitError, match="CODE_SHAPE_RATCHET_REGRESSION.*CS-MAX-LINES"):
        canary_preswap.run_code_shape_preswap_ratchet(board_root, staged, ())


@pytest.mark.fast
def test_sarif_structured_properties_emitted(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "nk_genome").mkdir()
    mod = tmp_path / "scripts" / "big.py"
    src = "for _i in range(1):\n    pass\n" + ("ITEM = 1\n" * 760)
    mod.write_text(src, encoding="utf-8")
    base_dir = tmp_path / "nk_tracking"
    base_dir.mkdir()
    base = cs.generate_baseline(tmp_path, profile="control-plane", scan_dirs=("scripts",))
    base["files"]["scripts/big.py"]["lines"] = 755
    (base_dir / "arch_baseline.json").write_text(json.dumps(base), encoding="utf-8")

    findings = sn._run_code_shape_guard(tmp_path, [(mod, "", src)])
    assert findings
    line_hit = next(f for f in findings if f["rule_id"] == "CS-MAX-LINES")
    for key in ("metric", "symbol_name", "baseline", "current", "delta"):
        assert key in line_hit
    assert (line_hit["metric"], line_hit["baseline"], line_hit["current"], line_hit["delta"]) == (
        "lines",
        755,
        762,
        7,
    )
    sarif = sn.build_sarif_document(findings)
    res_props = sarif["runs"][0]["results"][0]["properties"]
    for key in ("metric", "symbol_name", "baseline", "current", "delta"):
        assert key in res_props


@pytest.mark.integration
def test_sync_governance_check_and_token_budget() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(HUB_ROOT / "scripts" / "sync_governance.py"),
            "--check",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert data["ok"] is True and data["drifted"] == [] and data["workflow_drifted"] == []

    for agents_dir in (HUB_ROOT / ".agents", ECO_ROOT / ".agents"):
        total_bytes = (agents_dir / "AGENTS.md").stat().st_size
        total_bytes += sum(p.stat().st_size for p in (agents_dir / "rules").glob("*.md"))
        assert (total_bytes / 4.0) <= 3500.0, f"{agents_dir}: {total_bytes / 4.0:.1f} tokens"


@pytest.mark.integration
def test_adr_engine_verify_ecosystem_default_root() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(HUB_ROOT / "scripts" / "adr_engine.py"),
            "--verify-ecosystem",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = json.loads(proc.stdout)
    assert out["passed"] is True
    exp = (ECO_ROOT / "index" / "DECISIONS.md").resolve()
    assert Path(out["parent_decisions"]).resolve() == exp
