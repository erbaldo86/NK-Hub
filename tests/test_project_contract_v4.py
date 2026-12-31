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
    exp_tiers = (
        ("hub-sovereign", "nk-platform")
        if meta["floor"] == 2
        else (("nk-platform",) if meta["floor"] in (3, 4) else ("nk-app",))
    )
    exp_role = "HUB_SOVEREIGN" if meta["floor"] in (2, 3, 4) else "EXTERNAL_APP"
    assert contract.governance_tier in exp_tiers, f"{slug}: {contract.governance_tier}"
    assert contract.repo_role == exp_role, slug
    if meta["floor"] in (3, 4):
        assert contract.governance_mode == meta["governance_mode"], slug


@pytest.mark.fast
@pytest.mark.skipif(not INDEX_JSON.is_file(), reason="External ecosystem index not present in CI")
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
@pytest.mark.skipif(not INDEX_JSON.is_file(), reason="External ecosystem index not present in CI")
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
@pytest.mark.skipif(
    not Path(r"C:\Antigravity\orchestration\NK Board").is_dir(),
    reason="External NK Board repo not present in CI",
)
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
@pytest.mark.skipif(
    not (
        Path(r"C:\Antigravity\orchestration\NK Board").is_dir()
        and Path(r"C:\Antigravity\control\NK Cabina").is_dir()
    ),
    reason="External NK Board/Cabina repos not present in CI",
)
def test_p1_1_staged_app_profile_cannot_bypass_floor3_or_floor4_cap() -> None:
    huge_src = ("for _idx in range(1):\n    pass\n" + "VALUE = 1\n" * 800).encode("utf-8")
    spoof_cfg = json.dumps(
        {"schema_version": 2, "profile": "app-repo-fullstack", "governance_tier": "nk-app"}
    ).encode("utf-8")
    for repo_root, rel_py in (
        (Path(r"C:\Antigravity\orchestration\NK Board"), "src/nk_board/huge.py"),
        (Path(r"C:\Antigravity\control\NK Cabina"), "cabina_core/huge.py"),
    ):
        assert repo_root.is_dir()
        staged = [
            (repo_root / "nk_project.json", "nk_project.json", False, spoof_cfg),
            (repo_root / rel_py, rel_py, False, huge_src),
        ]
        with pytest.raises(
            TwoPhaseCommitError, match="CODE_SHAPE_RATCHET_REGRESSION.*CS-MAX-LINES"
        ):
            canary_preswap.run_code_shape_preswap_ratchet(repo_root, staged, ())


@pytest.mark.fast
@pytest.mark.skipif(not INDEX_JSON.is_file(), reason="External ecosystem index not present in CI")
def test_p1_2_corrupt_schema_version_preserves_index_and_fails_closed() -> None:
    entries = _load_index_entries()
    bad_payloads = (
        {"schema_version": True, "profile": "app-repo-fullstack"},
        {"schema_version": False, "profile": "control-plane"},
        {"schema_version": 2.0, "profile": "app-repo-fullstack"},
        {"schema_version": "2", "profile": "app-repo-fullstack"},
        {"schema_version": 99, "profile": "app-repo-fullstack"},
        {"profile": "app-repo-fullstack"},
    )
    for slug, rel_py in (
        ("nk-board", "src/nk_board/ok.py"),
        ("nk-cabina", "cabina_core/ok.py"),
    ):
        meta = entries[slug]
        repo_root = Path(str(meta["abs_path"]))
        assert repo_root.is_dir()
        for bad_doc in bad_payloads:
            c = npc.load_project_contract(repo_root, staged_project_data=bad_doc)
            assert c.project_json_corrupt is True, (slug, bad_doc)
            assert c.baseline_invalid is True, (slug, bad_doc)
            assert c.floor == meta["floor"], (slug, bad_doc)
            assert c.index_governance_tier == meta["governance_tier"], (slug, bad_doc)
            assert c.governance_mode == meta["governance_mode"], (slug, bad_doc)
            assert c.index_slug == slug, (slug, bad_doc)
            staged = [
                (
                    repo_root / "nk_project.json",
                    "nk_project.json",
                    False,
                    json.dumps(bad_doc).encode("utf-8"),
                ),
                (repo_root / rel_py, rel_py, False, b"VALUE = 1\n"),
            ]
            with pytest.raises(TwoPhaseCommitError, match="CODE_SHAPE_RATCHET_INVALID_JSON"):
                canary_preswap.run_code_shape_preswap_ratchet(repo_root, staged, ())


@pytest.mark.fast
def test_p1_3_basename_spoof_outside_index_abs_path_rejected(tmp_path: Path) -> None:
    for spoof_name in ("NK Board", "NK Core", "NK_Hub", "NK_Cabina"):
        fake = tmp_path / "elsewhere" / spoof_name
        fake.mkdir(parents=True)
        c_bare = npc.load_project_contract(fake)
        assert c_bare.governance_tier not in ("hub-sovereign", "nk-platform"), spoof_name
        assert c_bare.repo_role != "HUB_SOVEREIGN", spoof_name
        assert c_bare.index_slug is None, spoof_name

        (fake / "nk_project.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "profile": "control-plane",
                    "governance_tier": "nk-platform",
                }
            ),
            encoding="utf-8",
        )
        c_json = npc.load_project_contract(fake)
        assert c_json.governance_tier not in ("hub-sovereign", "nk-platform"), spoof_name
        assert c_json.repo_role != "HUB_SOVEREIGN", spoof_name
        assert c_json.index_slug is None, spoof_name


@pytest.mark.fast
def test_strict_schema_version_rejects_non_int_and_missing(tmp_path: Path) -> None:
    for idx, bad_doc in enumerate(
        (
            {"schema_version": 2.0, "profile": "control-plane"},
            {"schema_version": "2", "profile": "control-plane"},
            {"schema_version": 99, "profile": "control-plane"},
            {"schema_version": True, "profile": "control-plane"},
            {"schema_version": False, "profile": "control-plane"},
            {"schema_version": None, "profile": "control-plane"},
            {"name": "no_sv", "profile": "control-plane"},
        )
    ):
        d = tmp_path / f"bad_sv_{idx}"
        d.mkdir()
        (d / "nk_project.json").write_text(json.dumps(bad_doc), encoding="utf-8")
        c = npc.load_project_contract(d)
        assert c.project_json_corrupt is True, bad_doc
        assert c.baseline_invalid is True, bad_doc
        assert c.source == "nk_project.json:invalid-schema-version", bad_doc


@pytest.mark.fast
def test_post_tool_advisory_realpath_blocks_online_ancestor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.nk_hook_gate import post_tool_advisory as pta

    target = tmp_path / "safe_alias" / "secret.py"
    target.parent.mkdir(parents=True)
    target.write_text("a = 1; b = 2\n", encoding="utf-8")
    real_online = str(Path(r"C:\Antigravity\NK Proget\Online\secret.py"))
    orig_realpath = pta.os.path.realpath

    def _fake_realpath(p: object, **kwargs: object) -> str:
        return real_online if Path(str(p)) == target else orig_realpath(str(p), **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(pta.os.path, "realpath", _fake_realpath)
        res = pta.evaluate_post_tool_advisory(
            {"tool_name": "write_file", "tool_input": {"path": str(target)}}, tmp_path
        )
    assert res == {}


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
@pytest.mark.skipif(
    not (ECO_ROOT / ".agents" / "AGENTS.md").is_file(),
    reason="External ecosystem .agents/AGENTS.md not present in CI",
)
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
    assert (
        data["ok"] is True
        and data["drifted"] == []
        and data["workflow_drifted"] == []
        and data["agent_drifted"] == []
    )

    for agents_dir in (HUB_ROOT / ".agents", ECO_ROOT / ".agents"):
        total_bytes = (agents_dir / "AGENTS.md").stat().st_size
        total_bytes += sum(p.stat().st_size for p in (agents_dir / "rules").glob("*.md"))
        assert (total_bytes / 4.0) <= 3500.0, f"{agents_dir}: {total_bytes / 4.0:.1f} tokens"


@pytest.mark.integration
@pytest.mark.skipif(
    not (ECO_ROOT / "index" / "DECISIONS.md").is_file(),
    reason="External ecosystem index/DECISIONS.md not present in CI",
)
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


@pytest.mark.fast
def test_generic_scan_dirs_override_and_fallback(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "pkg").mkdir()
    (tmp_path / "custom").mkdir()
    (tmp_path / "tool.py").write_text("VALUE = 1\n", encoding="utf-8")
    cfg_p = tmp_path / "nk_project.json"
    cfg_p.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "profile": "generic",
                "code_shape": {
                    "scan_dirs": ["custom", "tool.py", "custom", "../escape", "missing_dir"]
                },
            }
        ),
        encoding="utf-8",
    )
    assert cs._resolve_scan_dirs(tmp_path, "generic") == ("custom", "tool.py")
    assert cs._cfg_scan_dirs(tmp_path, {"code_shape": {"scan_dirs": ["tool.py"]}}) == ("tool.py",)

    for bad_dirs in ([], ["../escape", "missing_dir"], "not-a-list"):
        cfg_p.write_text(
            json.dumps(
                {"schema_version": 2, "profile": "generic", "code_shape": {"scan_dirs": bad_dirs}}
            ),
            encoding="utf-8",
        )
        assert cs._resolve_scan_dirs(tmp_path, "generic") == ("src", "pkg")

    cfg_p.unlink()
    assert cs._resolve_scan_dirs(tmp_path, "generic") == ("src", "pkg")
    bare = tmp_path / "bare"
    bare.mkdir()
    assert cs._resolve_scan_dirs(bare, "generic") == ("src", "tests")


def _init_sync_fixture(
    tmp_path: Path,
    sg: object,
) -> tuple[Path, Path, Path, Path, Path]:
    hub = tmp_path / "hub"
    tdir = hub / "nk_genome" / "rules_templates"
    tdir.mkdir(parents=True)
    for name in sg.TEMPLATE_ORDER:
        (tdir / name).write_text(f"# {name}\n", encoding="utf-8", newline="\n")
    src_agents = hub / ".agents" / "plugins" / "nk-gate" / "agents"
    src_agents.mkdir(parents=True)
    toolkit = tmp_path / "toolkit"
    dst_agents = toolkit / "agents"
    dst_agents.mkdir(parents=True)
    for name in sg.AGENT_PARITY_FILES:
        (src_agents / name).write_text(f"canonical {name}\n", encoding="utf-8", newline="\n")
        (dst_agents / name).write_text(f"stale {name}\n", encoding="utf-8", newline="\n")
    eco_agents = tmp_path / "eco_agents"
    (eco_agents / "workflows").mkdir(parents=True)
    (toolkit / "workflows").mkdir(parents=True)
    for name in sg.WORKFLOW_PARITY_FILES:
        (eco_agents / "workflows" / name).write_text(f"wf {name}\n", encoding="utf-8", newline="\n")
        (toolkit / "workflows" / name).write_text(f"wf {name}\n", encoding="utf-8", newline="\n")
    return hub, eco_agents, toolkit, src_agents, dst_agents


@pytest.mark.fast
def test_sync_governance_agent_parity_check_and_apply(tmp_path: Path) -> None:
    import sync_governance as sg

    hub, eco_agents, toolkit, src_agents, dst_agents = _init_sync_fixture(tmp_path, sg)
    sg.sync_governance(hub, agents_root=eco_agents, toolkit_root=toolkit, apply=True)
    res_check = sg.sync_governance(hub, agents_root=eco_agents, toolkit_root=toolkit, apply=False)
    assert res_check["ok"] is True
    assert res_check["agent_drifted"] == []
    assert res_check["agent_updated"] == []

    target_agent = dst_agents / sg.AGENT_PARITY_FILES[0]
    target_agent.write_text("drifted\n", encoding="utf-8", newline="\n")
    res_drift = sg.sync_governance(hub, agents_root=eco_agents, toolkit_root=toolkit, apply=False)
    assert res_drift["ok"] is False
    assert res_drift["agent_drifted"] == [sg.AGENT_PARITY_FILES[0]]

    res_apply = sg.sync_governance(hub, agents_root=eco_agents, toolkit_root=toolkit, apply=True)
    assert res_apply["ok"] is True
    assert res_apply["agent_drifted"] == [sg.AGENT_PARITY_FILES[0]]
    assert res_apply["agent_updated"] == [sg.AGENT_PARITY_FILES[0]]
    assert target_agent.read_bytes() == (src_agents / sg.AGENT_PARITY_FILES[0]).read_bytes()

    (src_agents / sg.AGENT_PARITY_FILES[1]).unlink()
    res_missing = sg.sync_governance(hub, agents_root=eco_agents, toolkit_root=toolkit, apply=True)
    assert res_missing["ok"] is False
    assert sg.AGENT_PARITY_FILES[1] in res_missing["agent_drifted"]
    assert sg.AGENT_PARITY_FILES[1] not in res_missing["agent_updated"]
