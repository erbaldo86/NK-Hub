# -*- coding: utf-8 -*-
"""Test Grid G3 Fast: C-031, C-033, C-035, C-036, C-037, C-038, C-039, C-040."""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

import pytest

from tests.conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g3]


def _setup_bootstrap_ws(base: Path) -> Path:
    ws = base / "ws"
    (ws / "nk_tracking").mkdir(parents=True, exist_ok=True)
    baseline = {
        "metrics": {
            "unit_tests_total": {"value": 1},
            "unit_tests_pass_pct": {"value": 100.0},
        }
    }
    (ws / "nk_tracking" / "quality_baseline.json").write_text(
        json.dumps(baseline), encoding="utf-8"
    )
    return ws


def _setup_registry_hub(base: Path) -> Path:
    hub = base / "hub"
    sk_dir = hub / ".agents" / "skills" / "NK-Builder-Skill"
    sk_dir.mkdir(parents=True, exist_ok=True)
    (sk_dir / "SKILL.md").write_text(
        '---\nname: "NK-Builder-Skill"\nversion: "1.0.0-Generation"\n'
        'domain_id: "DOM-03"\ntools: [read_file]\nenable_mcp_tools: false\n---\n# Builder\n',
        encoding="utf-8",
    )
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    (hub / "scripts" / "sample_tool.py").write_text(
        '"""Sample tool.\n@domain_id: DOM-03\n"""\n\ndef run() -> int:\n    return 1\n',
        encoding="utf-8",
    )
    (hub / "nk_genome").mkdir(parents=True, exist_ok=True)
    return hub


def test_c031_session_bootstrap_root_wal_and_ttl(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-031: validazione root, bonifica WAL e invariante TTL Fast-Stat."""
    mod = load_nk_script_module("nk_session_bootstrap")
    ws = _setup_bootstrap_ws(tmp_path)
    assert mod.verify_project_isolation(ws)["passed"] is True

    rogue = ws / "rogue_root.py"
    rogue.write_text("x = 1\n", encoding="utf-8")
    iso_bad = mod.verify_project_isolation(ws)
    assert iso_bad["passed"] is False
    assert "rogue_root.py" in iso_bad["violations"]
    rogue.unlink()

    wal_dir = ws / ".wal"
    wal_dir.mkdir()
    (wal_dir / "corrupt.wal").write_text("{broken", encoding="utf-8")
    stale_wal = wal_dir / "stale.wal"
    stale_wal.write_text('{"state": "PENDING"}', encoding="utf-8")
    old_ts = time.time() - 120.0
    os.utime(stale_wal, (old_ts, old_ts))
    (wal_dir / "committed.wal").write_text('{"state": "COMMITTED"}', encoding="utf-8")

    wal_res = mod.enforce_wal_hygiene(workspace_root=ws, ttl_seconds=60.0)
    assert wal_res["passed"] is True
    assert wal_res["corrupted_wals_quarantined"] == 1
    assert wal_res["stale_wals_purged"] == 1
    assert (wal_dir / "committed.wal").is_file()

    boot1 = mod.run_bootstrap(workspace_root=ws, fast_stat=True, conversation_id="g3_c031")
    boot2 = mod.run_bootstrap(workspace_root=ws, fast_stat=True, conversation_id="g3_c031")
    inv = mod.verify_fast_stat_invariant(workspace_root=ws, conversation_id="g3_c031")
    assert boot1["status"] == "PASS"
    assert boot2["checks"]["fast_stat"]["status"] == "PASS"
    assert inv["fast_pass_eligible"] is True
    assert inv["ttl_seconds"] == 900.0


def test_c033_registry_indexer_sync_lookup_and_drift(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-033: sync manifesto, lookup O(1) e rilevamento drift SHA-256."""
    mod = load_nk_script_module("nk_registry_indexer")
    hub = _setup_registry_hub(tmp_path)
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")

    sync_res = idx.sync()
    assert sync_res["passed"] is True
    assert sync_res["status"] == "SYNCED"
    assert (hub / "nk_genome" / "nk_registry_manifest.json").is_file()

    ver_ok = idx.verify()
    assert ver_ok["passed"] is True
    assert ver_ok["status"] == "VALID"

    lk_dom = idx.lookup("DOM-03")
    lk_sc = idx.lookup("sample_tool.py")
    assert lk_dom["found"] is True
    assert lk_sc["found"] is True
    assert lk_sc["match_type"] == "script"

    (hub / "scripts" / "sample_tool.py").write_text(
        '"""Sample tool.\n@domain_id: DOM-03\n"""\n\ndef run() -> int:\n    return 2  # drift\n',
        encoding="utf-8",
    )
    ver_drift = idx.verify()
    assert ver_drift["passed"] is False
    assert ver_drift["status"] == "DRIFT_DETECTED"

    rc, out, _ = call_script_main_captured(
        mod, ["--root", str(hub), "--lookup", "DOM-01", "--json"]
    )
    assert rc == 0
    assert json.loads(out)["domain_id"] == "DOM-01"


def test_c035_ast_repo_mapper_pagerank_and_slicing() -> None:
    """Verifica C-035: estrazione simboli, Personalized PageRank e slicing Karpathy."""
    from _internal.ast_repo_mapper.ranking_and_slicing import (
        KarpathySurgicalSlicer,
        PersonalizedPageRank,
    )

    mod = load_nk_script_module("ast_repo_mapper")
    src = (
        "import os\n\n"
        "def helper_a(v: int) -> int:\n"
        "    return v + 1\n\n"
        "def target_fn(x: int) -> int:\n"
        '    """Calcola risultato focale."""\n'
        "    return helper_a(x)\n\n"
        "def noise_alpha(a: int, b: int) -> int:\n"
        '    """Funzione secondaria lunga da comprimere nello slicing."""\n'
        "    total = a + b + 10\n"
        "    return total * 2\n\n"
        "def noise_beta(c: int, d: int) -> int:\n"
        '    """Seconda funzione secondaria lunga da omettere nello slicing."""\n'
        "    acc = c * d + 42\n"
        "    return acc - 3\n"
    )
    tree, warns = mod.ResilientParser.parse_safe(src, filename="sample.py")
    ext = mod.SymbolExtractor("sample.py", src.splitlines(keepends=True))
    ext.visit(tree)

    assert warns == []
    assert "sample.py:target_fn" in ext.graph.nodes

    pr = PersonalizedPageRank.compute(ext.graph, target_symbol_ids={"sample.py:target_fn"})
    assert pr.converged is True
    assert pr.ranked_symbols[0][0] == "sample.py:target_fn"

    sl = KarpathySurgicalSlicer.slice_module(
        src, focal_symbol_names=["target_fn"], module_path="sample.py", max_tokens=110
    )
    assert "def target_fn" in sl.sliced_code
    assert sl.token_count <= 110
    assert "sample.py:target_fn" in sl.focal_symbols
    assert (len(sl.collapsed_symbols) + len(sl.omitted_symbols)) >= 1


def test_c036_facade_resolver_and_subgraph_query(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-036: risoluzione lazy facade _internal e query sottografo simboli."""
    from _internal.ast_repo_mapper.facade_resolver import (
        extract_python_module_symbols,
        internal_deps_still_valid,
    )
    from _internal.ast_repo_mapper.subgraph_query import query_symbol_subgraph

    ws = tmp_path / "repo"
    pkg_dir = ws / "scripts" / "_internal" / "pkg"
    pkg_dir.mkdir(parents=True)
    (ws / "scripts" / "_internal" / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    impl = pkg_dir / "impl.py"
    impl.write_text("def compute_magic(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    fac = ws / "scripts" / "my_facade.py"
    fac.write_text(
        '_LAZY_EXPORT_MAP = {"compute_magic": ("_internal.pkg.impl", "compute_magic")}\n',
        encoding="utf-8",
    )
    (ws / "scripts" / "caller.py").write_text(
        "from my_facade import compute_magic\n\ndef invoke_magic() -> int:\n    return compute_magic(5)\n",
        encoding="utf-8",
    )

    nodes, _edges, _calls, deps = extract_python_module_symbols(
        fac, "scripts/my_facade.py", fac.read_text(encoding="utf-8"), root_dir=ws
    )
    names = {n.name for n in nodes}
    assert "compute_magic" in names
    assert internal_deps_still_valid({"internal_deps": deps}) is True

    sub = query_symbol_subgraph("compute_magic", root=ws)
    assert sub["found"] is True
    assert len(sub["definitions"]) >= 1
    assert any(c["name"] == "invoke_magic" for c in sub["callers"])

    impl.write_text(
        "def compute_magic(x: int) -> int:\n    return x + 2  # modified\n",
        encoding="utf-8",
    )
    assert internal_deps_still_valid({"internal_deps": deps}) is False


def test_c038_scaffolder_templates_and_path_confinement(tmp_path: Path) -> None:
    """Verifica C-038: rendering template Pentad e confinamento path dello scaffolder."""
    from _internal.external_project_scaffolder.templates import (
        build_baseline_json,
        build_pentad_genome_templates,
        build_static_project_templates,
    )

    mod = load_nk_script_module("external_project_scaffolder")
    base_data = json.loads(build_baseline_json("DemoApp"))
    pentad = build_pentad_genome_templates("DemoApp")
    statics = build_static_project_templates("DemoApp", tmp_path / "DemoApp")
    assert base_data["project_name"] == "DemoApp"
    assert "implementation_plan.md" in pentad
    assert "tests/test_ast_purity.py" in statics

    proj_dir = tmp_path / "DemoApp"
    sc = mod.ExternalProjectScaffolder("DemoApp", proj_dir, dry_run=True)
    dry = sc.scaffold()
    assert dry["status"] == "DRY_RUN"
    assert not (proj_dir / "README.md").exists()

    real = sc.scaffold(dry_run=False)
    assert real["status"] == "SUCCESS"
    assert (proj_dir / "nk_genome" / "implementation_plan.md").is_file()
    assert (proj_dir / "nk_tracking" / "quality_baseline.json").is_file()

    with pytest.raises(ValueError):
        mod.ExternalProjectScaffolder("Bad/../Name", tmp_path / "x")
    with pytest.raises(ValueError):
        sc._assert_safe_child_path(tmp_path)
    with pytest.raises(ValueError):
        mod.ExternalProjectScaffolder("InsideHub", sc.hub_root / "sub")


def test_c039_env_capability_probe_inproc(tmp_path: Path) -> None:
    """Verifica C-039: sonda tool, CPU ed export JSON in-process."""
    mod = load_nk_script_module("env_capability_probe")
    out_json = tmp_path / "probe.json"
    rc, out, err = call_script_main_captured(
        mod, ["--json", "--export", str(out_json)]
    )
    data = json.loads(out)
    assert rc == 0
    assert err == ""
    assert data["cpu"]["count"] >= 1
    assert data["summary"]["all_standard_available"] is True
    assert data["summary"]["status"] in ("PASS", "DEGRADED")
    assert out_json.is_file()

    rc_ok, out_ok, _ = call_script_main_captured(
        mod, ["--check-module", "json", "--json"]
    )
    rc_miss, out_miss, _ = call_script_main_captured(
        mod, ["--check-module", "missing_mod_g3_xyz", "--json"]
    )
    assert rc_ok == 0
    assert json.loads(out_ok)["available"] is True
    assert rc_miss == 1
    assert json.loads(out_miss)["available"] is False


def test_c040_preflight_health_check_staging_wal_and_locks(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-040: coerenza staging, WAL e lock in check-only e auto-fix."""
    mod = load_nk_script_module("preflight_health_check")
    ws = tmp_path / "hub"
    (ws / "nk_tracking" / "anchor").mkdir(parents=True)
    (ws / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text(
        '{"event": "INIT"}\n', encoding="utf-8"
    )
    baseline = {
        "_version": "1.0.0-Generation",
        "metrics": {"skills_audited": 11, "crv_macro_phases": 4, "unit_tests_pass_pct": 100.0},
    }
    (ws / "nk_tracking" / "quality_baseline.json").write_text(
        json.dumps(baseline), encoding="utf-8"
    )
    (ws / ".sandbox_tmp").mkdir()
    (ws / ".wal").mkdir()
    stale = ws / ".wal" / "stale.wal"
    stale.write_text('{"state": "PENDING"}', encoding="utf-8")
    old_ts = time.time() - 120.0
    os.utime(stale, (old_ts, old_ts))
    committed = ws / ".wal" / "ok.wal"
    committed.write_text('{"state": "COMMITTED"}', encoding="utf-8")

    rc1, out1, _ = call_script_main_captured(
        mod, ["--root", str(ws), "--check-only", "--json"]
    )
    rep1 = json.loads(out1)
    assert rc1 == 1
    assert rep1["status"] == "FAIL"
    assert rep1["checks"]["staging_hygiene"]["passed"] is False
    assert rep1["checks"]["wal_hygiene"]["passed"] is False

    rc2, out2, _ = call_script_main_captured(mod, ["--root", str(ws), "--json"])
    rep2 = json.loads(out2)
    assert rc2 == 0
    assert rep2["status"] == "HEALTHY_GREEN"
    assert not (ws / ".sandbox_tmp").exists()
    assert not stale.exists()
    assert committed.is_file()


def _build_rich_render_graph():
    from _internal.ast_repo_mapper.models import SymbolGraph, SymbolNode, SymbolType

    g = SymbolGraph()
    for i in range(13):
        mod = f"scripts/mod_{i}.py"
        cls_id = f"{mod}:Cls{i}"
        g.add_node(SymbolNode(id=cls_id, name=f"Cls{i}", symbol_type=SymbolType.CLASS, module_path=mod, line_start=1, line_end=10, signature=f"class Cls{i}:"))
        for m_idx in range(10 if i == 0 else 1):
            g.add_node(SymbolNode(id=f"{cls_id}.m{m_idx}", name=f"_m{m_idx}" if m_idx % 2 else f"pub{m_idx}", symbol_type=SymbolType.METHOD, module_path=mod, parent_id=cls_id, line_start=2 + m_idx, line_end=2 + m_idx, signature=f"def m{m_idx}(self):"))
    g.add_node(SymbolNode(id="src/const.py:C1", name="C1", symbol_type=SymbolType.CONSTANT, module_path="src/const.py", line_start=1, line_end=1, signature="C1 = 1"))
    g.add_node(SymbolNode(id="src/empty.py:EmptyCls", name="EmptyCls", symbol_type=SymbolType.CLASS, module_path="src/empty.py", line_start=1, line_end=1))
    g.add_node(SymbolNode(id="src/empty.py:EmptyCls.K", name="K", symbol_type=SymbolType.CONSTANT, module_path="src/empty.py", parent_id="src/empty.py:EmptyCls", line_start=2, line_end=2))
    for f_idx in range(10):
        g.add_node(SymbolNode(id=f"src/fns.py:fn{f_idx}", name=f"_fn{f_idx}" if f_idx < 3 else f"fn{f_idx}", symbol_type=SymbolType.FUNCTION, module_path="src/fns.py", line_start=1 + f_idx, line_end=1 + f_idx))
    g.add_node(SymbolNode(id="tests/test_sample.py:test_x", name="test_x", symbol_type=SymbolType.FUNCTION, module_path="tests/test_sample.py", line_start=1, line_end=2))
    return g


def test_c031_handoff_verify_drifts_and_io_guards(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-031b: branch drift handoff_verify, scope e cache Fast-Stat IO."""
    from _internal.nk_session_bootstrap import handoff_verify as hv
    from _internal.nk_session_bootstrap import handoff_verify_io as hv_io

    assert hv._has_staging_drift([], {"staging_dirty": False}) is False
    assert hv._has_staging_drift(
        [{"rel_path": "a\\b.py", "sha256": "1"}],
        {"staging_dirty": True, "staging_entries": [{"rel_path": "a/b.py", "sha256": "2"}]},
    ) is True
    assert hv_io._sanitize_cid("auto") == ""
    assert hv_io._is_valid_cid("../bad") is False

    hub, proj = tmp_path / "hub", tmp_path / "proj"
    ext_root = tmp_path / "NK_External_Projects"
    ext_app, online = ext_root / "app1", tmp_path / "NK Proget" / "Online" / "app1"
    for d in (hub, proj / "nk_tracking" / "anchor", ext_app, online):
        d.mkdir(parents=True, exist_ok=True)
    allowed = (hub.resolve(), proj.resolve(), ext_root.resolve())
    assert hv_io._is_repo_root_in_scope(ext_app, allowed) is True
    assert hv_io._is_repo_root_in_scope(online, allowed) is False

    anc = proj / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    anc.write_text('{"conversation_id": "other"}\n', encoding="utf-8")
    assert hv_io._inspect_anchor_tail(proj, "cid_1") == ("other", False)
    anc.write_text("{corrupt\n", encoding="utf-8")
    assert hv_io._inspect_anchor_tail(proj, "cid_1") == (None, True)

    (proj / "mod.py").write_text("x = 1\n", encoding="utf-8")
    s1, m1 = hv_io._resolve_live_state_sha256(proj, lambda _p: "a" * 64)
    s2, m2 = hv_io._resolve_live_state_sha256(proj, lambda _p: "a" * 64)
    assert s1 == s2 == "a" * 64
    assert m1 == "COLD_DEEP_HASH"
    assert m2 == "FAST_STAT_HIT"
    assert hv.verify_handoff_envelope_live(hub, proj, prompt_text="  ")["reason"] == "EMPTY_PROMPT_TEXT"
    assert hv.verify_handoff_envelope_live(hub, proj, prompt_text="# [NK-HANDOFF-V2]\nbad")["reason"] == "INVALID_OR_SPOOFED_V2_ENVELOPE"


def test_c040_ssot_governance_branches_and_external_baseline(tmp_path: Path) -> None:
    """Verifica C-040b: branch ssot_governance, baseline esterna, tombstone e rule ID."""
    from _internal.preflight_health_check.checker import PreflightHealthChecker
    from _internal.preflight_health_check import ssot_governance as sg

    ext_ws = tmp_path / "ext_app"
    (ext_ws / "src_app").mkdir(parents=True)
    (ext_ws / "nk_tracking").mkdir(parents=True)
    ext_chk = PreflightHealthChecker(workspace_root=ext_ws)
    assert sg.check_baseline_alignment(ext_chk)["passed"] is False
    (ext_ws / "nk_tracking" / "quality_baseline.json").write_text(
        json.dumps({"total_tests": 4, "failed_tests": 0, "pass_rate_pct": 100.0}),
        encoding="utf-8",
    )
    assert sg.check_baseline_alignment(ext_chk)["external_app"] is True

    ws = tmp_path / "hub_gov"
    for rel in (".agents/skills/SK1", ".staging/.agents/agents/AG1", "nk_tracking", "nk_genome"):
        (ws / rel).mkdir(parents=True, exist_ok=True)
    (ws / ".staging" / ".deleted_files.json").write_text('{"deleted_files": [123]}', encoding="utf-8")
    (ws / ".agents" / "AGENTS.md").write_text(
        "Version 0.0.1\n## [RULE-01] Uno\n## [RULE-01] Dup\nVedi [RULE-999]\n",
        encoding="utf-8",
    )
    (ws / ".agents" / "skills" / "SK1" / "SKILL.md").write_text('version: "0.9.0"\n', encoding="utf-8")
    (ws / ".staging" / ".agents" / "agents" / "AG1" / "agent.md").write_text(
        "Version 1.0.0-Generation\n", encoding="utf-8"
    )
    bad_gov = sg.check_ssot_governance(PreflightHealthChecker(workspace_root=ws))
    assert bad_gov["passed"] is False
    assert bad_gov["duplicate_rule_ids"] == ["RULE-01"]
    assert "RULE-999" in bad_gov["orphan_rule_refs"]
    assert bad_gov["tombstone_error"] is not None

    (ws / ".staging" / ".deleted_files.json").write_text("[]", encoding="utf-8")
    (ws / ".agents" / "AGENTS.md").write_text("1.0.0-Generation\n## [RULE-01] Ok\n", encoding="utf-8")
    (ws / ".agents" / "skills" / "SK1" / "SKILL.md").write_text('version: "1.0.0-Generation"\n', encoding="utf-8")
    (ws / "nk_tracking" / "quality_baseline.json").write_text(
        json.dumps({"_version": "1.0.0-Generation"}), encoding="utf-8"
    )
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text(
        json.dumps({"version": "1.0.0-Generation", "skills_index": {"SK1": {}}}), encoding="utf-8"
    )
    ok_gov = sg.check_ssot_governance(PreflightHealthChecker(workspace_root=ws))
    assert ok_gov["passed"] is True
    assert sg.get_expected_skills_count(ws) == 1


def test_c035_map_rendering_tiers_ste100_and_caps(tmp_path: Path) -> None:
    """Verifica C-035b: compattazione STE100, inline/expanded e tier cap map_rendering."""
    from _internal.ast_repo_mapper import map_rendering as mr
    from _internal.ast_repo_mapper.models import SymbolGraph, estimate_tokens

    long_sig = (
        "def very_long_fn(alpha: int, beta: int, gamma: int, delta: int, "
        "eps: int, zeta: int, eta: int) -> dict[str, list[tuple[int, str, bool]]]:"
    )
    short_sig = mr.compact_sig_for_ste100_impl(long_sig, max_words=10)
    assert "..." in short_sig
    assert len(mr.compact_sig_for_ste100_impl("one two three four five six", max_words=3).split()) == 3

    empty_out, empty_tok = mr.render_two_tier_map_impl(tmp_path, SymbolGraph(), {}, set(), 512)
    assert empty_out == "# REPO-MAP (AST Snapshot)\n"
    assert empty_tok == estimate_tokens(empty_out)

    rich_g = _build_rich_render_graph()
    inline_txt = mr.render_inline_compact_module_impl("scripts/mod_0.py", [n for n in rich_g.nodes.values() if n.module_path == "scripts/mod_0.py"])
    assert "class Cls0" in inline_txt
    exp_other = mr.render_expanded_module_impl("src/const.py", [rich_g.nodes["src/const.py:C1"]])
    assert "C1 = 1" in exp_other

    out_1024, tok_1024 = mr.render_two_tier_map_impl(tmp_path, rich_g, {"scripts/mod_0.py:Cls0": 0.9}, {"scripts/mod_0.py:Cls0"}, 1024)
    out_full, tok_full = mr.render_two_tier_map_impl(tmp_path, rich_g, {}, set(), 960)
    out_tiny, tok_tiny = mr.render_two_tier_map_impl(tmp_path, rich_g, {}, set(), 128)
    assert tok_1024 <= 850
    assert tok_full <= 960
    assert "Moduli Secondari" in out_full
    assert tok_tiny <= 128
    assert "# REPO-MAP" in out_1024


def _overwrite_same_mtime(path: Path, content: str) -> None:
    st = path.stat()
    assert len(content.encode("utf-8")) == st.st_size
    path.write_text(content, encoding="utf-8", newline="\n")
    os.utime(path, ns=(st.st_mtime_ns, st.st_mtime_ns))
    st2 = path.stat()
    assert (st2.st_mtime_ns, st2.st_size) == (st.st_mtime_ns, st.st_size)


def _assert_legacy_3tuple_and_stamp_window(dep_file: Path) -> None:
    from _internal.ast_repo_mapper import facade_resolver as facade_res

    dep_st = dep_file.stat()
    legacy_3tuple = [[str(dep_file), dep_st.st_mtime_ns, dep_st.st_size]]
    assert facade_res.are_internal_deps_fresh(legacy_3tuple) is False
    assert facade_res.internal_deps_still_valid({"internal_deps": legacy_3tuple}) is False
    _, (cur_m, cur_s, cur_h) = facade_res.read_and_stamp_file(dep_file)
    assert facade_res.is_file_stamp_valid(dep_file, cur_m, cur_s, "") is False
    old_ns = time.time_ns() - 10_000_000_000
    os.utime(dep_file, ns=(old_ns, old_ns))
    assert facade_res.is_file_stamp_valid(dep_file, old_ns, cur_s, cur_h, cached_at_ns=time.time_ns()) is True


def _assert_racy_repomap_cycle(ws: Path, cache_file: Path, top_file: Path, dep_file: Path) -> None:
    mapper_mod = load_nk_script_module("ast_repo_mapper")
    cfg = mapper_mod.RepoMapConfig(max_tokens=1024, polyglot=False, cache_enabled=True, cache_dir=str(cache_file))
    res1 = mapper_mod.RepoMapGenerator.generate(root_dir=ws, config=cfg)
    assert res1.cached_hits == 0
    assert "top_alpha" in res1.content
    assert "dep_alpha" in res1.content

    payload = mapper_mod.AtomicCacheManager.load_safe(cache_file)
    top_entry = payload["files"]["scripts/top_mod.py"]
    facade_entry = payload["files"]["scripts/racy_facade.py"]
    assert len(str(top_entry.get("sha256", ""))) == 64
    assert isinstance(top_entry.get("cached_at_ns"), int)
    assert len(facade_entry["internal_deps"][0]) == 4

    _overwrite_same_mtime(top_file, "def top_bravo() -> int:\n    return 2\n")
    res2 = mapper_mod.RepoMapGenerator.generate(root_dir=ws, config=cfg)
    assert res2.cached_hits < res1.files_scanned
    assert "top_bravo" in res2.content
    assert "top_alpha" not in res2.content

    _overwrite_same_mtime(dep_file, "def dep_bravo() -> int:\n    return 2\n")
    res3 = mapper_mod.RepoMapGenerator.generate(root_dir=ws, config=cfg)
    assert "dep_bravo" in res3.content
    assert "dep_alpha" not in res3.content


@pytest.mark.fast
def test_racy_mtime_sha256_invalidation_and_legacy_fail_closed(tmp_path: Path) -> None:
    """[C-037] Valida anti-racy-mtime SHA-256 su top-level e _internal/, piu fail-closed su 3-tuple legacy."""
    from _internal.ast_repo_mapper import subgraph_query as subq_mod

    ws = tmp_path / "racy_ws"
    pkg = ws / "scripts" / "_internal" / "racy_pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    dep_file = pkg / "dep.py"
    dep_file.write_text("def dep_alpha() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
    (ws / "scripts" / "racy_facade.py").write_text("from _internal.racy_pkg.dep import *\n", encoding="utf-8", newline="\n")
    top_file = ws / "scripts" / "top_mod.py"
    top_file.write_text("def top_alpha() -> int:\n    return 1\n", encoding="utf-8", newline="\n")

    _assert_racy_repomap_cycle(ws, tmp_path / "racy_cache.json", top_file, dep_file)
    assert subq_mod.query_symbol_subgraph("top_bravo", root_dir=ws)["found"] is True
    _overwrite_same_mtime(top_file, "def top_charl() -> int:\n    return 3\n")
    assert subq_mod.query_symbol_subgraph("top_charl", root_dir=ws)["found"] is True
    assert subq_mod.query_symbol_subgraph("top_bravo", root_dir=ws)["found"] is False
    _assert_legacy_3tuple_and_stamp_window(dep_file)


@pytest.mark.fast
def test_subgraph_query_excludes_toplevel_staging_lanes_only(tmp_path: Path) -> None:
    """[C-036] Esclude .staging/lanes/* top-level ma preserva .staging/src/lanes/* e .staging/app/lanes/*."""
    from _internal.ast_repo_mapper import subgraph_query as subq_mod

    ws = tmp_path / "staging_lanes_ws"
    (ws / ".staging" / "lanes" / "L1").mkdir(parents=True)
    (ws / ".staging" / "src" / "lanes").mkdir(parents=True)
    (ws / ".staging" / "app" / "lanes").mkdir(parents=True)

    (ws / ".staging" / "lanes" / "foo.py").write_text("def lane_scratch_fn() -> int:\n    return 1\n", encoding="utf-8")
    (ws / ".staging" / "lanes" / "L1" / "nested.py").write_text("def lane_nested_fn() -> int:\n    return 1\n", encoding="utf-8")
    (ws / ".staging" / "src" / "lanes" / "bar.py").write_text("def src_lanes_fn() -> int:\n    return 2\n", encoding="utf-8")
    (ws / ".staging" / "app" / "lanes" / "baz.py").write_text("def app_lanes_fn() -> int:\n    return 3\n", encoding="utf-8")

    assert subq_mod.query_symbol_subgraph("lane_scratch_fn", root_dir=ws)["found"] is False
    assert subq_mod.query_symbol_subgraph("lane_nested_fn", root_dir=ws)["found"] is False
    assert subq_mod.query_symbol_subgraph("src_lanes_fn", root_dir=ws)["found"] is True
    assert subq_mod.query_symbol_subgraph("app_lanes_fn", root_dir=ws)["found"] is True


@pytest.mark.fast
def test_generator_staging_only_scripts_and_elapsed_bounds(tmp_path: Path) -> None:
    """[C-037] Copre ramo .staging/ con soli scripts/ assente tests/ e intervallo elapsed_ms positivo."""
    mapper_mod = load_nk_script_module("ast_repo_mapper")
    ws = tmp_path / "gen_stg_only"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "stg_only.py").write_text("def stg_only_sym() -> int:\n    return 7\n", encoding="utf-8")
    cfg = mapper_mod.RepoMapConfig(max_tokens=512, polyglot=False, cache_enabled=False)
    res = mapper_mod.RepoMapGenerator.generate(root_dir=ws, config=cfg)
    assert "stg_only_sym" in res.content and 0.0 <= res.elapsed_ms < 30_000.0


@pytest.mark.fast
def test_facade_resolver_keeps_wanted_nested_methods_only(tmp_path: Path) -> None:
    """[C-036] Preserva solo i metodi figli delle classi importate dalla facciata senza includere sibling."""
    mapper_mod = load_nk_script_module("ast_repo_mapper")
    ws = tmp_path / "fac_nested"
    pkg = ws / "scripts" / "_internal" / "nest_pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "dep.py").write_text(
        "class ClsA:\n    def meth_inner(self) -> int:\n        return 1\n\n"
        "class ClsB:\n    def other_inner(self) -> int:\n        return 2\n",
        encoding="utf-8",
    )
    (ws / "scripts" / "fac.py").write_text("from _internal.nest_pkg.dep import ClsA\n", encoding="utf-8")
    res = mapper_mod.RepoMapGenerator.generate(root_dir=ws, config=mapper_mod.RepoMapConfig(max_tokens=512, polyglot=False, cache_enabled=False))
    fac_sec = res.content.split("## 📄 `scripts/fac.py`")[1].split("\n## 📄 ")[0]
    assert "meth_inner" in fac_sec and "ClsB" not in fac_sec and "other_inner" not in fac_sec


@pytest.mark.fast
def test_facade_resolver_relative_lazy_export_level(tmp_path: Path) -> None:
    """[C-036] Verifica risoluzione _LAZY_EXPORT_MAP relativo (len-len) e filtro membri sibling."""
    from _internal.ast_repo_mapper.facade_resolver import extract_python_module_symbols

    ws = tmp_path / "fac_lazy"
    pkg = ws / "scripts" / "_internal" / "nest_lazy"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "dep.py").write_text(
        "class ClsA:\n    def meth_inner(self) -> int:\n        return 1\n\n"
        "class ClsB:\n    def other_inner(self) -> int:\n        return 2\n",
        encoding="utf-8",
    )
    (pkg / "mid.py").write_text('_LAZY_EXPORT_MAP = {"ClsA": (".dep", "ClsA")}\n', encoding="utf-8")
    fac = ws / "scripts" / "fac_lazy.py"
    fac.write_text("from _internal.nest_lazy.mid import ClsA\n", encoding="utf-8")
    nodes, _, _, _ = extract_python_module_symbols(fac, "scripts/fac_lazy.py", fac.read_text(encoding="utf-8"), root_dir=ws)
    names = {n.name for n in nodes}
    assert "ClsA" in names and "meth_inner" in names and "ClsB" not in names and "other_inner" not in names


@pytest.mark.fast
def test_c036_c037_cache_hit_and_stamp_mutation_killers(tmp_path: Path) -> None:
    """[C-036] [C-037] Killers per facade_resolver, generator e subgraph_query."""
    from _internal.ast_repo_mapper import facade_resolver as facade_res
    from _internal.ast_repo_mapper import subgraph_query as subq_mod

    mapper_mod = load_nk_script_module("ast_repo_mapper")
    stamp_f = tmp_path / "stamp.py"
    stamp_f.write_text("X = 1\n", encoding="utf-8")
    _, (cur_m, cur_s, cur_h) = facade_res.read_and_stamp_file(stamp_f)
    assert facade_res.is_file_stamp_valid(stamp_f, cur_m, float(cur_s), cur_h) is False  # type: ignore[arg-type]
    old_ns = time.time_ns() - 10_000_000_000
    os.utime(stamp_f, ns=(old_ns, old_ns))
    assert facade_res.is_file_stamp_valid(stamp_f, old_ns, cur_s, "f" * 64, cached_at_ns=old_ns) is False
    assert subq_mod._is_subgraph_cache_hit({}, tmp_path / "x.py") is False

    ws = tmp_path / "warm_ws"
    (ws / "scripts" / "pkg").mkdir(parents=True)
    (ws / "scripts" / "pkg" / "__init__.py").write_text("PKG_VAL = 1\n", encoding="utf-8")
    (ws / "scripts" / "pkg" / "m.py").write_text("def warm_fn() -> int:\n    return 1\n", encoding="utf-8")
    cfg = mapper_mod.RepoMapConfig(max_tokens=512, polyglot=False, cache_enabled=True, cache_dir=str(tmp_path / "warm_c.json"))
    r1 = mapper_mod.RepoMapGenerator.generate(root_dir=ws, config=cfg)
    r2 = mapper_mod.RepoMapGenerator.generate(root_dir=ws, config=cfg)
    assert (r1.cached_hits, r2.cached_hits) == (0, 2)


@pytest.mark.fast
def test_c036_subgraph_query_mutation_killers(tmp_path: Path) -> None:
    """[C-036] Killers mirati su query_symbol_subgraph (empty, signature, version/cache)."""
    from _internal.ast_repo_mapper import facade_resolver as facade_res
    from _internal.ast_repo_mapper import subgraph_query as subq_mod

    mapper_mod = load_nk_script_module("ast_repo_mapper")
    ws = tmp_path / "subq_mk"
    (ws / "scripts").mkdir(parents=True)
    mod_f = ws / "scripts" / "a.py"
    mod_f.write_text("def real_fn() -> int:\n    return 1\n", encoding="utf-8")
    assert subq_mod.query_symbol_subgraph(" ", root=ws)["found"] is False
    sub_real = subq_mod.query_symbol_subgraph("real_fn", root=ws)
    assert "def " in sub_real["definitions"][0]["signature"]

    _, (mt, sz, sh) = facade_res.read_and_stamp_file(mod_f)
    cache_p = mapper_mod.AtomicCacheManager.get_default_cache_path(ws)
    fake_node = {"id": "scripts/a.py:cached_only_fn", "name": "cached_only_fn", "symbol_type": "FUNCTION", "module_path": "scripts/a.py", "line_start": 1, "line_end": 2}
    entry = {"abs_path": str(mod_f.resolve()), "mtime_ns": mt, "size": sz, "sha256": sh, "cached_at_ns": time.time_ns(), "nodes": [fake_node], "edges": [], "scope_calls": {}, "internal_deps": []}
    cache_p.write_text(json.dumps({"version": "BAD_VER", "files": {"scripts/a.py": entry}}), encoding="utf-8")
    assert subq_mod.query_symbol_subgraph("cached_only_fn", root=ws)["found"] is False
    cache_p.write_text(json.dumps({"version": subq_mod.CACHE_SCHEMA_VERSION, "files": {"scripts/a.py": entry}}), encoding="utf-8")
    assert subq_mod.query_symbol_subgraph("cached_only_fn", root=ws)["found"] is True


@pytest.mark.fast
def test_g3_preflight_anchor_stashes_and_committed_wal(tmp_path: Path) -> None:
    """Copre is_committed_wal, check_ssot_anchor e cleanup stashes in preflight_health_check."""
    from _internal.preflight_health_check import cleanup_and_wal as cw
    from _internal.preflight_health_check.checker import PreflightHealthChecker

    assert cw.is_committed_wal(tmp_path / "missing.wal") is False
    empty_w = tmp_path / "empty.wal"
    empty_w.write_text("", encoding="utf-8")
    assert cw.is_committed_wal(empty_w) is False
    list_w = tmp_path / "list.wal"
    list_w.write_text("[1, 2]", encoding="utf-8")
    assert cw.is_committed_wal(list_w) is False
    multi_w = tmp_path / "multi.wal"
    multi_w.write_text('{"state": "PENDING"}\n{"state": "COMMITTED"}\n', encoding="utf-8")
    assert cw.is_committed_wal(multi_w) is True
    bad_tail_w = tmp_path / "bad_tail.wal"
    bad_tail_w.write_text('{"state": "COMMITTED"}\n{corrupt\n', encoding="utf-8")
    assert cw.is_committed_wal(bad_tail_w) is False

    ws = tmp_path / "pf_ws"
    (ws / "nk_tracking" / "handoff" / "stashes").mkdir(parents=True)
    chk = PreflightHealthChecker(workspace_root=ws)
    assert cw.check_ssot_anchor(chk, auto_fix=False)["passed"] is False
    assert cw.check_ssot_anchor(chk, auto_fix=True)["passed"] is True

    chk.anchor_file.write_text('{"event":"A"}\n\n{"event":"A"}\n{bad\n', encoding="utf-8")
    (ws / "session_anchor.jsonl").write_text('{"event":"ROGUE"}\n', encoding="utf-8")
    san = cw.check_ssot_anchor(chk, auto_fix=True)
    assert san["passed"] is True
    assert not (ws / "session_anchor.jsonl").exists()

    (ws / "nk_tracking" / "handoff" / "stashes" / "old.patch").write_text("diff\n", encoding="utf-8")
    assert cw.check_staging_and_temp(chk, auto_fix=False)["passed"] is False
    assert cw.check_staging_and_temp(chk, auto_fix=True)["passed"] is True


@pytest.mark.fast
def test_g3_preflight_report_retention_and_bak_prune(tmp_path: Path) -> None:
    """Copre _check_report_retention (prompt temp, IB-* finestra mobile, sottocartelle e .bak)."""
    from _internal.preflight_health_check.checker import PreflightHealthChecker

    ws = tmp_path / "ret_ws"
    rep = ws / "nk_tracking" / "reports_and_briefs"
    (rep / "sub").mkdir(parents=True)
    (ws / "nk_tracking" / "anchor").mkdir(parents=True)
    (ws / "nk_tracking" / "anchor" / "session_anchor.jsonl.bak_1").write_text("bak\n", encoding="utf-8")
    (rep / "FORENSIC_INSPECTOR_01.md").write_text("tmp\n", encoding="utf-8")
    (rep / "sub" / "TAS_Report_20260101_01.json").write_text("{}", encoding="utf-8")
    base_t = time.time() - 100.0
    for idx in range(4):
        ib = rep / f"IB-20260101-{idx}.md"
        ib.write_text(f"# IB {idx}\n", encoding="utf-8")
        os.utime(ib, (base_t + idx * 10.0, base_t + idx * 10.0))

    chk = PreflightHealthChecker(workspace_root=ws)
    ro = chk._check_report_retention(auto_fix=False, max_per_target=2)
    assert ro["passed"] is False
    assert ro["pruned_count"] == 0

    fix = chk._enforce_report_retention(auto_fix=True, max_per_target=2)
    assert fix["passed"] is True
    assert fix["pruned_count"] >= 4
    assert not (rep / "FORENSIC_INSPECTOR_01.md").exists()
    assert not (ws / "nk_tracking" / "anchor" / "session_anchor.jsonl.bak_1").exists()
    assert len(list(rep.glob("IB-*.md"))) == 2


@pytest.mark.fast
def test_g3_scaffolder_retrofit_legacy_genome_and_cli(tmp_path: Path) -> None:
    """Copre retrofit, legacy genome/, guardie ADS/Online e CLI main di external_project_scaffolder."""
    from _internal.external_project_scaffolder import scaffolder_cli

    proj = tmp_path / "AppRetro"
    (proj / "genome").mkdir(parents=True)
    (proj / "genome" / "implementation_plan.md").write_text("# Legacy Plan\n", encoding="utf-8")

    sc = scaffolder_cli.ExternalProjectScaffolder("AppRetro", proj, retrofit=True)
    res_ret = sc.retrofit(dry_run=False)
    assert res_ret["status"] == "SUCCESS"
    assert res_ret["mode"] == "retrofit"
    assert "# Legacy Plan" in (proj / "nk_genome" / "implementation_plan.md").read_text(encoding="utf-8")

    res_skip = sc.scaffold(retrofit=False, dry_run=False, force=False)
    assert res_skip["skipped_existing_count"] > 0
    res_force = sc.scaffold(retrofit=False, dry_run=False, force=True)
    assert res_force["created_files_count"] > 0

    with pytest.raises(ValueError, match="Alternate Data Stream"):
        scaffolder_cli.ExternalProjectScaffolder("BadADS", Path(f"{tmp_path}/sub:ads"))
    with pytest.raises(ValueError, match="NK_PROGET_ONLINE_READONLY"):
        scaffolder_cli.ExternalProjectScaffolder("BadOn", tmp_path / "NK Proget" / "Online" / "app")

    cli_dir = tmp_path / "CliDry"
    rc_ok, out_ok, _ = call_script_main_captured(
        scaffolder_cli, ["--name", "CliDry", "--target", str(cli_dir), "--dry-run", "--json"]
    )
    rc_bad, _, _ = call_script_main_captured(
        scaffolder_cli, ["--name", "Bad.", "--target", str(tmp_path / "bad_t")]
    )
    assert rc_ok == 0
    assert json.loads(out_ok)["status"] == "DRY_RUN"
    assert rc_bad == 1


@pytest.mark.fast
def test_g3_ranking_slicing_empty_graph_class_and_compress() -> None:
    """Copre empty SymbolGraph, uniform teleport, class/async/const e _multi_focal_compress."""
    from _internal.ast_repo_mapper.models import SymbolGraph
    from _internal.ast_repo_mapper.ranking_and_slicing import (
        KarpathySurgicalSlicer,
        PersonalizedPageRank,
    )

    empty_pr = PersonalizedPageRank.compute(SymbolGraph())
    assert empty_pr.converged is True
    assert empty_pr.iterations == 0

    src = (
        "CONST_VAL = 42\n\n"
        "class EmptyCls:\n    pass\n\n"
        "class Box:\n"
        '    """Box doc."""\n\n'
        "    def focus_m(self, x: int) -> int:\n        return x + 1\n\n"
        "    def idle_m(self, y: int) -> int:\n"
        '        """Idle doc."""\n'
        "        return y * 2\n\n"
        "async def async_helper() -> int:\n"
        '    """Async doc."""\n'
        "    return 7\n"
    )
    sl_tight = KarpathySurgicalSlicer.slice_module(src, ["focus_m"], module_path="box.py", max_tokens=65)
    assert "def focus_m" in sl_tight.sliced_code
    assert sl_tight.token_count <= 65

    sl_micro = KarpathySurgicalSlicer.slice_module(
        src, ["focus_m", "async_helper"], module_path="box.py", max_tokens=4
    )
    assert "# " in sl_micro.sliced_code
    assert len(sl_micro.collapsed_symbols) == 2


@pytest.mark.fast
def test_g3_subgraph_polyglot_export_and_method_callees(tmp_path: Path) -> None:
    """Copre export_markdown_snapshot, file polyglot .ts e callee esterni in subgraph_query."""
    from _internal.ast_repo_mapper.subgraph_query import (
        export_markdown_snapshot,
        query_symbol_subgraph,
    )

    ws = tmp_path / "sub_poly"
    (ws / "src").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / "src" / "app.ts").write_text(
        "export function tsHelper() { return 1; }\n"
        "export function tsCaller() { return tsHelper(); }\n",
        encoding="utf-8",
    )
    (ws / "scripts" / "svc.py").write_text(
        "class Svc:\n"
        "    def run_task(self) -> int:\n"
        "        return ext_unknown()\n",
        encoding="utf-8",
    )

    snap_path = tmp_path / "repo_map.md"
    snap_res = export_markdown_snapshot(ws, snap_path, max_tokens=512)
    assert snap_path.is_file()
    assert "tsHelper" in snap_res.content

    sub_ts = query_symbol_subgraph("tsHelper", root_dir=ws)
    assert sub_ts["found"] is True
    assert any(c["name"] == "tsCaller" for c in sub_ts["callers"])

    sub_py = query_symbol_subgraph("run_task", root_dir=ws)
    assert sub_py["found"] is True
    assert any(c["name"] == "ext_unknown" for c in sub_py["callees"])


@pytest.mark.fast
def test_g3_registry_hygiene_filter_and_shard_compaction(tmp_path: Path) -> None:
    """Copre apply_global_filter in-workspace, quarantena config.json e compattazione shard."""
    from _internal.nk_registry_indexer.shards import (
        _serialize_domain_shard_with_cap,
        rehydrate_manifest_from_shards,
    )

    mod = load_nk_script_module("nk_registry_indexer")
    ws = tmp_path / "reg_ws"
    gcfg = ws / "gcfg"
    (gcfg / "skills" / "data-autocleaning").mkdir(parents=True)
    (gcfg / "skills" / "data-autocleaning" / "SKILL.md").write_text("# GCP\n", encoding="utf-8")
    (gcfg / "plugins" / "science").mkdir(parents=True)
    (gcfg / "plugins" / "science" / "plugin.json").write_text('{"name":"science"}', encoding="utf-8")
    (gcfg / "config.json").write_text("{corrupt", encoding="utf-8")

    idx = mod.NKRegistryIndexer(workspace_root=ws, global_config_dir=gcfg)
    flt_bad = idx.apply_global_filter()
    assert flt_bad["read_only"] is False
    assert flt_bad["moved_gcp_skills"] == 1
    assert flt_bad["config_corrupt"] is True

    (gcfg / "config.json").write_text('{"plugins":{"science":{"enabled":true}}}', encoding="utf-8")
    flt_ok = idx.apply_global_filter()
    assert flt_ok["applied"] is True
    prof = idx.scan_global_hygiene_profile(1)
    assert prof["disabled_external_skills_count"] >= 1

    raw_shard = _serialize_domain_shard_with_cap(
        "DOM-03",
        {"domain_id": "DOM-03", "name": "BUILD", "primary_skill": "SK", "keywords": ["a", "b", "c", "d", "e"]},
        {"SK": {"native_subagent": "NK-Builder-Agent", "tools": ["read_file"], "sha256": "0" * 64, "description": "x" * 60}},
        {"tool.py": {"sha256": "1" * 64, "classes": ["A", "B", "C", "D"], "cli_flags": ["--a", "--b", "--c", "--d", "--e", "--f", "--g"]}},
        {"NK-Builder-Agent": {"tools": ["read_file"], "sha256": "2" * 64, "enable_write_tools": True}},
        {"kw1": ["SK", "mode_c"], "kw2": ["SK", "mode_a"]},
        max_bytes=120,
    )
    shard_path = ws / "nk_genome" / "shards" / "DOM-03.json"
    shard_path.parent.mkdir(parents=True)
    shard_path.write_text(raw_shard, encoding="utf-8")
    rehy = rehydrate_manifest_from_shards(
        ws / "nk_genome" / "nk_registry_manifest.json",
        {"version": "1.0.0-Generation", "shards": {"DOM-03": "shards/DOM-03.json"}, "domains": {}},
    )
    assert "SK" in rehy["skills_index"]
    assert "kw1" in rehy["intent_dispatch_table"]


@pytest.mark.fast
def test_w1_gc_stale_temp_artifacts_preserves_active_and_cleans_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-040] Verifica gc_stale_temp_artifacts su root simulate (diag, base_cache, journals, lanes)."""
    from _internal.nk_common.win32_mutex import repo_path_hash12
    from _internal.preflight_health_check.temp_gc import gc_stale_temp_artifacts

    sim_tmp = tmp_path / "sim_gc_tmp"
    ws = tmp_path / "ws_gc"
    ws.mkdir()
    h12 = repo_path_hash12(ws)
    diag, base_c = sim_tmp / "nk_diagnostics", sim_tmp / "nk_nvme_base_cache"
    diag.mkdir(parents=True)
    (base_c / h12).mkdir(parents=True)
    (base_c / "deaddeadbeef").mkdir(parents=True)
    (sim_tmp / "nk_2pc_journal_empty1" / "active_batches").mkdir(parents=True)
    (sim_tmp / "nk_2pc_journal_busy1" / "active_batches").mkdir(parents=True)
    (sim_tmp / "nk_2pc_journal_busy1" / "active_batches" / "b1.json").write_text("{}", encoding="utf-8")
    (ws / ".staging" / "lanes" / "inactive_empty").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "inactive_empty" / ".gitkeep").write_text("", encoding="utf-8")
    (ws / ".staging" / "lanes" / "inactive_dirty").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "inactive_dirty" / "x.py").write_text("x=1\n", encoding="utf-8")

    old_ts = time.time() - 7200.0
    for name in ("pytest_shard_timings.json", "pytest_iso_last.json", f"repo_map_cache_{h12}.json", "old_trace.log"):
        f = diag / name
        f.write_text("{}", encoding="utf-8")
        os.utime(f, (old_ts, old_ts))
    os.utime(base_c / h12, (old_ts, old_ts))
    os.utime(base_c / "deaddeadbeef", (old_ts, old_ts))

    monkeypatch.setattr(tempfile, "tempdir", str(sim_tmp))
    res = gc_stale_temp_artifacts(ws, max_age_hours=1.0, diag_keep_recent=0)
    assert (res["diagnostics_removed"], res["base_cache_removed"]) == (["old_trace.log"], ["deaddeadbeef"])
    assert (res["journals_removed"], res["lanes_removed"]) == (["nk_2pc_journal_empty1"], ["inactive_empty"])
    assert ((diag / "pytest_shard_timings.json").is_file(), (diag / "pytest_iso_last.json").is_file(), (diag / f"repo_map_cache_{h12}.json").is_file()) == (True, True, True)
    assert ((base_c / h12).is_dir(), (sim_tmp / "nk_2pc_journal_busy1").is_dir(), (ws / ".staging" / "lanes" / "inactive_dirty").is_dir()) == (True, True, True)


@pytest.mark.fast
def test_w1_repomap_generate_temp_ws_skips_nk_diagnostics_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-037] Verifica che RepoMapGenerator.generate su tmp_path senza cache_dir non scriva in nk_diagnostics."""
    mapper_mod = load_nk_script_module("ast_repo_mapper")
    sim_tmp = tmp_path / "sim_rm_tmp"
    sim_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(sim_tmp))

    ws = tmp_path / "tmp_ws_rm"
    (ws / "scripts").mkdir(parents=True)
    (ws / "scripts" / "sample_rm.py").write_text("def sample_rm_fn() -> int:\n    return 1\n", encoding="utf-8")
    res = mapper_mod.RepoMapGenerator.generate(
        root_dir=ws,
        config=mapper_mod.RepoMapConfig(max_tokens=256, polyglot=False, cache_enabled=True),
    )
    assert "sample_rm_fn" in res.content
    assert not (sim_tmp / "nk_diagnostics").exists()


@pytest.mark.fast
def test_w2_bootstrap_dynamic_thresholds_and_warm_fast_pass(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W2: Verifica soglie dinamiche, Gemini usageMetadata, warning RED e Fast-Pass warm con conv_id=None."""
    from _internal.nk_session_bootstrap import compaction_and_head as ch
    from _internal.nk_session_bootstrap import resilience_tail as rt

    mod = load_nk_script_module("nk_session_bootstrap")
    lt_gen = ch._compute_fast_traffic_light(10, 1000, profile="generation", actual_context_tokens=260_000)
    lt_red = ch._compute_fast_traffic_light(10, 1000, profile="generation", actual_context_tokens=490_000)
    lt_flash = ch._compute_fast_traffic_light(10, 1000, profile="flash", actual_context_tokens=125_000)
    assert (lt_gen["status"], lt_gen["actual_context_tokens"], lt_red["status"], lt_flash["status"]) == ("WARN", 260_000, "RED", "WARN")

    assert rt._extract_record_context_tokens({"usageMetadata": {"promptTokenCount": 310_000, "cachedContentTokenCount": 20_000}}) == (310_000, 20_000, 330_000)
    red_msg = rt._build_context_warning("RED", 42, 1000, {"effective_context_tokens": 485_000}) or ""
    assert "485,000 tokens" in red_msg

    ws = _setup_bootstrap_ws(tmp_path)
    home_dir = tmp_path / "home"
    brain_dir = home_dir / ".gemini" / "antigravity" / "brain"
    tp = brain_dir / "cid_warm_1" / ".system_generated" / "logs" / "transcript.jsonl"
    tp.parent.mkdir(parents=True)
    tp.write_text(
        json.dumps({"type": "USER_INPUT", "content": "verifica contesto"}) + "\n"
        + json.dumps({"source": "MODEL", "usageMetadata": {"promptTokenCount": 42000, "cachedContentTokenCount": 8000}}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("USERPROFILE", str(home_dir))
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    hooks_dir = isolated_nk_env / "nk_hooks_env" / "nk_hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    (hooks_dir / "fastguard_cid_a.json").write_text("{}", encoding="utf-8")
    (hooks_dir / "fastguard_cid_b.json").write_text("{}", encoding="utf-8")

    b1 = mod.NKSessionBootstrap(workspace_root=ws)
    res1 = b1.run_bootstrap(fast_stat=True)
    assert res1["checks"]["context_sentry"]["actual_context_tokens"] == 50_000
    assert mod.NKSessionBootstrap(workspace_root=ws)._verify_context_sentry()["actual_context_tokens"] is None

    b2 = mod.NKSessionBootstrap(workspace_root=ws)
    assert b2._can_fast_pass() is True
    assert b2.conversation_id == "cid_warm_1"
    res2 = b2.run_bootstrap(fast_stat=True)
    assert res2["checks"]["fast_stat"]["status"] == "PASS"
    assert res2["duration_ms"] < 30.0
    assert mod.NKSessionBootstrap(workspace_root=ws, conversation_id="other_cid")._can_fast_pass() is False

    newer_dir = brain_dir / "cid_warm_2"
    newer_dir.mkdir(parents=True)
    future_ts = time.time() + 5.0
    os.utime(newer_dir, (future_ts, future_ts))
    assert mod.NKSessionBootstrap(workspace_root=ws)._can_fast_pass() is False


def test_w2_gt14_cache_immutability_and_malformed_json_fail_closed(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    ws = _setup_bootstrap_ws(tmp_path)
    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    r1 = boot.run_bootstrap()
    assert r1["status"] == "PASS"
    mem_key = boot._cache_mem_key
    snap_before = boot._MEMORY_CACHE[mem_key]
    snap_before["duration_ms"] = -999.0
    r2 = boot.run_bootstrap()
    assert r2["status"] == "PASS"
    assert snap_before["duration_ms"] == -999.0
    assert boot._MEMORY_CACHE[mem_key] is not snap_before

    now_ts = time.time()
    for bad_payload in (
        {"workspace_root": str(ws), "timestamp_epoch": None},
        {"workspace_root": str(ws), "timestamp_epoch": float("inf")},
        {"workspace_root": str(ws), "timestamp_epoch": True},
        {"workspace_root": str(ws), "timestamp_epoch": "bad"},
        {"workspace_root": str(ws), "timestamp_epoch": now_ts, "root_mtime": float("nan")},
    ):
        assert boot._is_cache_entry_valid(bad_payload, str(ws), now=now_ts) is False
        boot.fast_cache_file.write_text(json.dumps(bad_payload), encoding="utf-8")
        boot._MEMORY_CACHE.pop(mem_key, None)
        assert boot._load_fast_cache() is None


@pytest.mark.fast
def test_w3_fast_cache_rejects_nan_and_inf_timestamps(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """W3: Copre rigetto NaN e Inf per timestamp_epoch e root_mtime in fast_cache.py."""
    from _internal.nk_session_bootstrap import fast_cache as fc

    ws = _setup_bootstrap_ws(tmp_path)
    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    now_ts = time.time()
    ws_key = str(ws)

    for bad_ts in (float("nan"), float("inf"), float("-inf")):
        p1 = {"workspace_root": ws_key, "timestamp_epoch": bad_ts, "root_mtime": 1.0}
        p2 = {"workspace_root": ws_key, "timestamp_epoch": now_ts, "root_mtime": bad_ts}
        assert fc.is_cache_entry_valid(boot, p1, ws_key, now=now_ts) is False
        assert fc.is_cache_entry_valid(boot, p2, ws_key, now=now_ts) is False
        assert fc.can_fast_pass(boot, cached=p1) is False
        assert fc.can_fast_pass(boot, cached=p2) is False


@pytest.mark.fast
def test_w3_scaffolder_templates_no_asyncio_mode_in_pytest_ini(tmp_path: Path) -> None:
    """W3: Verifica assenza di asyncio_mode in pytest.ini generato da templates.py."""
    from _internal.external_project_scaffolder.templates import (
        build_baseline_json,
        build_pentad_genome_templates,
        build_static_project_templates,
    )

    statics = build_static_project_templates("W3Proj", tmp_path / "W3Proj")
    assert "pytest.ini" in statics
    assert "asyncio_mode" not in statics["pytest.ini"]
    assert json.loads(build_baseline_json("W3Proj"))["project_name"] == "W3Proj"
    assert "structural_tree.md" in build_pentad_genome_templates("W3Proj")


@pytest.mark.fast
def test_g3_compaction_and_head_subagent_and_binary_count(tmp_path: Path) -> None:
    """[C-031] Copre compaction_and_head: is_subagent_transcript_head e count_lines_binary_64kb."""
    from _internal.nk_session_bootstrap import compaction_and_head as ch

    assert ch.is_subagent_transcript_head(b"") is False
    sub_b = (json.dumps({"step_index": 0, "content": "<Agent System Instructions><subagent_reminder>"}).encode("utf-8") + b"\n")
    usr_b = (json.dumps({"source": "USER", "content": "ciao"}).encode("utf-8") + b"\n")
    sys_raw = b'"source": "SYSTEM" [Message] sender=abc <env_capsule>'
    assert ch.is_subagent_transcript_head(sub_b) is True
    assert ch.is_subagent_transcript_head(usr_b) is False
    assert ch.is_subagent_transcript_head(sys_raw) is True

    tp = tmp_path / "lines.jsonl"
    tp.write_bytes(b"a\nb\nc\n")
    assert ch.count_lines_binary_64kb(tp, tp.stat().st_size) == 3
    assert ch.count_lines_binary_64kb(tp, 0) == 0


@pytest.mark.fast
def test_g3_resilience_tail_tokens_and_step_analysis() -> None:
    """[C-031] Copre resilience_tail: _extract_in_cache_pair, _extract_record_context_tokens e step analysis."""
    from _internal.nk_session_bootstrap import resilience_tail as rt

    assert rt._extract_in_cache_pair({"input_tokens": 100, "cache_read_tokens": 20}) == (100, 20)
    assert rt._extract_in_cache_pair({"promptTokenCount": True}) == (None, None)
    assert rt._extract_record_context_tokens({"token_usage": {"input_tokens": 1000, "cache_read_tokens": 500}})[:2] == (1000, 500)
    st_usr = rt._analyze_step_record_resilience({"type": "USER_INPUT", "created_at": "2026-01-01T00:00:00Z"})
    st_mod = rt._analyze_step_record_resilience({
        "type": "MODEL_RESPONSE",
        "usageMetadata": {"promptTokenCount": 60000, "cachedContentTokenCount": 0},
        "tool_calls": [{"name": "write_file"}],
    })
    assert st_usr["is_user"] is True or st_usr["cold_miss"] is False
    assert st_mod["cold_miss"] is True


@pytest.mark.fast
def test_g3_handoff_verify_sigs_anchor_and_scope(tmp_path: Path) -> None:
    """[C-031] Copre handoff_verify: _staging_sigs, _check_patch_notes_drift e _verify_single_repo."""
    from _internal.nk_session_bootstrap import handoff_verify as hv

    sigs, has_sha = hv._staging_sigs([{"rel_path": "a\\b.py", "sha256": "abc"}])
    assert sigs == [("a/b.py", "abc")] and has_sha is True

    drifts: list[str] = []
    hv._check_patch_notes_drift(tmp_path, {"patch_notes_sha256": "x" * 64}, lambda _p: {"patch_notes_sha256": "y" * 64}, drifts)
    assert drifts == ["SHA256_MISMATCH"]

    (tmp_path / "nk_tracking" / "anchor").mkdir(parents=True)
    (tmp_path / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"conversation_id":"other"}\n', encoding="utf-8")
    drifts_cid: list[str] = []
    hv._check_anchor_cid_drift(tmp_path, {"tracking_last_conversation_id": "cid1"}, "cid1", (), drifts_cid)
    assert drifts_cid
    rid, rep = hv._verify_single_repo(
        "out", tmp_path / "outside", {}, "cid1", ("out",), 0, (lambda _p: {}, lambda _p: {}, lambda _p: "0" * 64), allowed_roots=[tmp_path / "hub"]
    )
    assert rid == "out"
    assert rep["cache_mode"] == "OUT_OF_SCOPE"


@pytest.mark.fast
def test_g3_registry_skills_scan_and_native_agent_metadata(tmp_path: Path) -> None:
    """[C-033] Copre skills_scan e metadata_extract su SKILL.md, agent.md e integrity index."""
    from _internal.nk_registry_indexer import metadata_extract as me
    from _internal.nk_registry_indexer import skills_scan as ss

    sk_meta = ss.parse_skill_metadata_impl(
        '---\nname: "NK-Delta-Architect"\nversion: "1.0.0-Generation"\ndomain_id: "DOM-03"\ntools: [read_file, write_file]\n---\n'
    )
    assert sk_meta["domain_id"] == "DOM-03"
    assert ss.resolve_skill_native_subagent_impl("NK-Delta-Architect", "DOM-03", sk_meta) == "NK-Builder-Agent"

    ag_meta = me.parse_native_agent_metadata_impl(
        '---\nname: "NK-Builder-Agent"\ntools: [read_file, write_file, run_command]\nenable_mcp_tools: false\n---\n'
    )
    assert ag_meta["enable_write_tools"] is True
    assert "run_command" in ag_meta["tools"]

    ws = tmp_path / "idx_ws"
    (ws / "scripts" / "_internal" / "pkg").mkdir(parents=True)
    (ws / "scripts" / "_internal" / "pkg" / "m.py").write_text("def f() -> int:\n    return 1\n", encoding="utf-8")
    (ws / "tests").mkdir()
    (ws / "tests" / "test_x.py").write_text("assert True\n", encoding="utf-8")
    idx = me.collect_internal_integrity_index(ws, ws / ".staging")
    assert len(idx) >= 2


@pytest.mark.fast
def test_g3_polyglot_extractor_js_ts_css_html_and_cache(tmp_path: Path) -> None:
    """[C-035] Copre PolyglotExtractor su JS/TS/CSS/HTML e AtomicCacheManager/GraduatedSkillAdapter."""
    from _internal.ast_repo_mapper.polyglot_and_cache import (
        AtomicCacheManager,
        GraduatedSkillAdapter,
        PolyglotExtractor,
    )

    ts_nodes = PolyglotExtractor.extract_symbols("src/ui.ts", "export class Panel {}\nexport function renderBtn() {}\n")
    css_nodes = PolyglotExtractor.extract_symbols("src/ui.css", ".btn-primary { color: red; }\n#main { margin: 0; }\n")
    html_nodes = PolyglotExtractor.extract_symbols("src/idx.html", '<div id="app"></div>\n')
    assert len(ts_nodes) >= 2
    assert len(css_nodes) >= 1
    assert len(html_nodes) >= 1
    assert "NK-Scribe-Memory" in GraduatedSkillAdapter.BLACKLIST
    cfile = tmp_path / "c.json"
    assert AtomicCacheManager.save_atomic({"version": "1", "files": {}}, cfile) is True
    assert AtomicCacheManager.load_safe(cfile)["version"] == "1"


@pytest.mark.fast
def test_g3_root_hygiene_temp_cleanup_staging_and_mtime(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031] Copre root_hygiene: cleanup .tmp/.bak, is_staging_dirty, get_root_mtime e check_root_hygiene."""
    from _internal.nk_session_bootstrap import root_hygiene as rh

    ws = _setup_bootstrap_ws(tmp_path)
    (ws / ".staging" / "lanes" / "L1").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "L1" / "draft.py").write_text("x = 1\n", encoding="utf-8")
    stale_tmp = ws / "orphan.tmp"
    stale_tmp.write_text("tmp", encoding="utf-8")
    old_t = time.time() - 120.0
    os.utime(stale_tmp, (old_t, old_t))

    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    assert rh.cleanup_orphan_root_temp_files(boot, ttl_seconds=60.0) == 1
    assert rh.get_staging_mtime(boot) > 0.0
    assert rh.is_staging_dirty(boot) is False
    (ws / ".staging" / "real.py").write_text("y = 2\n", encoding="utf-8")
    assert rh.is_staging_dirty(boot) is True
    assert rh.get_root_mtime(boot) > 0.0
    assert rh.has_root_file_pollution_quick(boot, is_hub_root=False) is False
    assert rh.check_root_hygiene(boot)["passed"] is True


@pytest.mark.fast
def test_g3_handoff_verify_input_legacy_t12_and_v2_helpers(tmp_path: Path) -> None:
    """[C-031] Copre handoff_verify: _read_handoff_input, _verify_legacy_t12 e _summarize_v2_res."""
    from _internal.nk_session_bootstrap import handoff_verify as hv

    assert hv._read_handoff_input(tmp_path, "  hello ", None, None) == ("  hello ", "prompt_text")
    assert hv._read_handoff_input(tmp_path, None, tmp_path / "missing.txt", None) == (None, "HANDOFF_FILE_NOT_FOUND")
    sp = hv._spoof_res(0.0, "BAD", "BAD_SIG")
    assert sp["passed"] is False and sp["reason"] == "BAD_SIG"

    t12_bad = hv._verify_legacy_t12(0.0, "legacy payload", "prompt_text", lambda _c: (False, "BAD_T12"), lambda _c, **_k: ([], {}))
    assert t12_bad["reason"] == "BAD_T12"

    specs = hv._build_v2_repo_specs(tmp_path, {"state_sha256": "a" * 64}, {}, {})
    assert len(specs) == 1
    ex, snd, rcv, cid_start = hv._extract_v2_ids({"conversation_id": "cid_s"}, {}, "cid_r")
    assert (snd, rcv, cid_start) == ("cid_r", "cid_r", "cid_s") and isinstance(ex, tuple)
    summary = hv._summarize_v2_res(0.0, "PASSIVE_STANDBY", {"hub": {"drifts": [], "cache_mode": "FAST_STAT_HIT"}}, "prompt")
    assert summary["passed"] is True


@pytest.mark.fast
def test_g3_bootstrap_facade_lazy_exports_and_ssot_expected_count(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031] [C-040] Copre lazy exports nk_session_bootstrap.py e helper ssot_governance."""
    from _internal.preflight_health_check import ssot_governance as sg

    mod = load_nk_script_module("nk_session_bootstrap")
    assert mod._valid_token_int(123) == 123
    assert mod._valid_token_int(True) is None
    assert mod._compute_fast_traffic_light(5, 100)["status"] == "GREEN"
    assert mod._extract_record_context_tokens({"input_tokens": 500})[0] == 500

    assert sg._pick_metric_num({"x": 4}, {}, ("missing", "x")) == 4.0
    assert sg._is_external_app_workspace(tmp_path) is False
    (tmp_path / "src_app").mkdir()
    assert sg._is_external_app_workspace(tmp_path) is True


@pytest.mark.fast
def test_g3_wal_hygiene_inspect_quarantine_and_targets(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031] Copre wal_hygiene: inspect_wal_state, quarantine_corrupted_wal e _wal_targets_workspace."""
    from _internal.nk_session_bootstrap import wal_hygiene as wh

    ws = _setup_bootstrap_ws(tmp_path)
    wal_dir = ws / ".wal"
    wal_dir.mkdir()
    c_file = wal_dir / "committed.wal"
    c_file.write_text('{"state":"COMMITTED"}\n', encoding="utf-8")
    p_file = wal_dir / "pending.wal"
    p_file.write_text(json.dumps({"state": "PENDING", "target_path": str(ws / "scripts" / "a.py")}) + "\n", encoding="utf-8")
    bad_file = wal_dir / "bad.wal"
    bad_file.write_text("{broken", encoding="utf-8")

    assert wh.inspect_wal_state(c_file) == "COMMITTED"
    assert wh.inspect_wal_state(p_file) == "VALID_PENDING"
    assert wh.inspect_wal_state(bad_file) == "CORRUPTED"
    assert wh._wal_targets_workspace(p_file, ws.resolve()) is True

    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    assert wh.has_actionable_wal_entries(boot) is True
    q_path = wh.quarantine_corrupted_wal(boot, bad_file)
    assert q_path is not None and q_path.is_file()


@pytest.mark.fast
def test_g3_registry_lookup_entities_granular_and_fallback(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033] Copre nk_registry_indexer.lookup: skill, agent, script, granular e fallback."""
    from _internal.nk_registry_indexer import lookup as lk

    mod = load_nk_script_module("nk_registry_indexer")
    hub = _setup_registry_hub(tmp_path)
    ag_dir = hub / ".agents" / "agents" / "NK-Builder-Agent"
    ag_dir.mkdir(parents=True)
    (ag_dir / "agent.md").write_text('---\nname: "NK-Builder-Agent"\ntools: [read_file, write_file]\n---\n', encoding="utf-8")
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    idx.sync()

    assert idx.lookup("NK-Builder-Skill")["match_type"] == "skill"
    assert idx.lookup("NK-Builder-Agent")["match_type"] == "native_agent"
    assert idx.lookup("sample_tool.py")["match_type"] == "script"
    assert idx.lookup("esegui audit di sicurezza tas read-only")["found"] is True
    assert idx.lookup("token_sconosciuto_xyz_999")["found"] is False
    assert lk._infer_granular_mode("NK-Ideator", "analisi readonly") == "mode_d"
    assert lk._count_rule_keyword_hits(("audit", "sicurezza"), "audit sicurezza", {"audit", "sicurezza"}) == 2


@pytest.mark.fast
def test_g3_registry_governance_verify_missing_and_shards_rehydrate(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033] Copre governance_and_verify (missing manifest) e shards_rehydrate (_unpack/_apply)."""
    from _internal.nk_registry_indexer import shards_rehydrate as sr

    mod = load_nk_script_module("nk_registry_indexer")
    hub = _setup_registry_hub(tmp_path)
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    miss = idx.verify()
    assert miss["passed"] is False

    merged: dict[str, object] = {}
    sr._apply_dom00_shard(merged, {"global_hygiene_profile": {"ok": True}, "milestone_anchor_id": "M1"})
    assert merged["milestone_anchor_id"] == "M1"
    unpacked = sr._unpack_shard_intents({"_routes": [["SK1", "mode_a", ["kw1", "kw2"]]], "kw3": ["SK2", "mode_b"]})
    assert unpacked["kw1"] == ["SK1", "mode_a"] and unpacked["kw3"] == ["SK2", "mode_b"]


@pytest.mark.fast
def test_g3_symbol_extractor_classes_async_and_imports() -> None:
    """[C-035] Copre SymbolExtractor: async def, metodi classe, costanti e import."""
    from _internal.ast_repo_mapper.symbol_extractor import SymbolExtractor

    src = (
        "from pathlib import Path\nMAX_N = 5\nclass Box:\n    async def run(self, p: Path) -> int:\n"
        "        return helper()\n\ndef helper() -> int:\n    return MAX_N\n"
    )
    import ast
    ext = SymbolExtractor("src/box.py", src.splitlines(keepends=True))
    ext.visit(ast.parse(src))
    assert "src/box.py:Box" in ext.graph.nodes
    assert "src/box.py:Box.run" in ext.graph.nodes
    assert "src/box.py:MAX_N" in ext.graph.nodes
    assert "helper" in ext.scope_calls.get("src/box.py:Box.run", set())


@pytest.mark.fast
def test_g3_hv_staging_drift_and_conc_flags(tmp_path: Path) -> None:
    """[C-031] Copre handoff_verify _staging_sigs, _has_staging_drift e _check_staging_and_conc_drifts."""
    from _internal.nk_session_bootstrap import handoff_verify as hv

    assert hv._staging_sigs(["a\\b.py", {"path": "c\\d.py"}]) == ([("a/b.py", ""), ("c/d.py", "")], False)
    assert hv._has_staging_drift([], {"staging_dirty": False}) is False
    assert hv._has_staging_drift(["x.py"], {"staging_dirty": False}) is True
    assert hv._has_staging_drift([{"rel_path": "x.py", "sha256": "1"}], {"staging_dirty": True, "staging_entries": ["x.py"]}) is False

    def _walk_plain(_r: Path, _c: str, _t: object, _ns: int) -> tuple[list[str], bool, list[str], str]:
        return ["x.py"], True, ["cid_other"], "CORRUPT_ANCHOR_TAIL"

    drifts: list[str] = []
    dirty, cnt, cids = hv._check_staging_and_conc_drifts(tmp_path, {"staging_dirty": False}, "c1", (), 0, _walk_plain, ("ex1",), drifts)
    assert (dirty, cnt, cids) == (True, 1, ["cid_other"])
    assert drifts == ["STAGING_DRIFT", "CONCURRENT_SESSION_WRITE", "ANCHOR_CORRUPTED"]

    drifts2: list[str] = []
    hv._check_staging_and_conc_drifts(tmp_path, {"staging_dirty": False}, "c1", (), 0, lambda *_a, **_k: ([], False, [], "OTHER_WARN"), (), drifts2)
    assert drifts2 == ["CONCURRENT_SESSION_WRITE"]


@pytest.mark.fast
def test_g3_hv_verify_single_repo_missing_and_ok_drift(tmp_path: Path) -> None:
    """[C-031] Copre _verify_single_repo (missing, ok, sha mismatch) e _build_allowed_repo_roots."""
    from _internal.nk_session_bootstrap import handoff_verify as hv

    roots = hv._build_allowed_repo_roots(tmp_path / "NK_Hub", tmp_path / "Proj")
    assert len(roots) >= 3
    deps = (lambda *_a, **_k: ([], False, [], ""), lambda _p: {"patch_notes_head": {"patch_notes_sha256": "p" * 64}}, lambda _p: "s" * 64)
    rid_m, rep_m = hv._verify_single_repo("miss", tmp_path / "no_repo", {}, "c1", (), 0, deps)
    assert (rid_m, rep_m["cache_mode"], rep_m["drifts"]) == ("miss", "MISSING", ["REPO_MISSING", "SHA256_MISMATCH"])

    ok_repo = tmp_path / "Proj"
    ok_repo.mkdir()
    _, rep_ok = hv._verify_single_repo("ok", ok_repo, {"state_sha256": "s" * 64, "patch_notes_head": {"patch_notes_sha256": "p" * 64}}, "c1", (), 0, deps, allowed_roots=roots)
    assert rep_ok["status"] == "OK" and rep_ok["drifts"] == []
    _, rep_bad = hv._verify_single_repo("bad", ok_repo, {"state_sha256": "0" * 64}, "c1", (), 0, deps, allowed_roots=roots)
    assert rep_bad["status"] == "DRIFT" and "SHA256_MISMATCH" in rep_bad["drifts"]


@pytest.mark.fast
def test_g3_hv_read_handoff_input_sources(tmp_path: Path) -> None:
    """[C-031] Copre _read_handoff_input e _read_transcript_handoff su file, prompt, transcript e fallback."""
    from _internal.nk_session_bootstrap import handoff_verify as hv

    hf = tmp_path / "handoff.md"
    hf.write_text("envelope", encoding="utf-8")
    assert hv._read_handoff_input(tmp_path, None, hf, None) == ("envelope", "handoff_file")
    assert hv._read_handoff_input(tmp_path, "   ", None, None) == (None, "EMPTY_PROMPT_TEXT")
    assert hv._read_handoff_input(tmp_path, None, None, tmp_path / "no_tp.jsonl") == (None, "EMPTY_OR_MISSING_HANDOFF")

    tp = tmp_path / "tr.jsonl"
    tp.write_text(json.dumps({"type": "USER_INPUT", "content": "[NK-ANCHOR:ok]"}) + "\n", encoding="utf-8")
    assert hv._read_handoff_input(tmp_path, None, None, tp) == ("[NK-ANCHOR:ok]", "transcript")

    fb = tmp_path / "nk_tracking" / "handoff" / "next_session_prompt.md"
    fb.parent.mkdir(parents=True)
    fb.write_text("fallback prompt", encoding="utf-8")
    assert hv._read_handoff_input(tmp_path, None, None, None) == ("fallback prompt", "next_session_prompt")


@pytest.mark.fast
def test_g3_hv_verify_legacy_t12_paths() -> None:
    """[C-031] Copre _verify_legacy_t12 su V2 spoof, sha256 malformato, firewall, passive ok e imperativo."""
    from _internal.nk_common import epistemic_firewall_wire as efw
    from _internal.nk_session_bootstrap import handoff_verify as hv

    res_v2 = hv._verify_legacy_t12(0.0, "# [NK-HANDOFF-V2] spoof", "prompt", lambda _c: (True, "OK"), lambda _c, **_k: ([], {}))
    res_sha = hv._verify_legacy_t12(0.0, "sha-256: bad", "prompt", lambda _c: (True, "OK"), lambda _c, **_k: ([], {}))
    res_fw = hv._verify_legacy_t12(0.0, "clean", "prompt", lambda _c: (True, "OK"), lambda _c, **_k: ([{"rule": "FW"}], {}))
    assert res_v2["reason"] == "INVALID_OR_SPOOFED_V2_ENVELOPE"
    assert res_sha["reason"] == "MALFORMED_SHA256"
    assert res_fw["reason"] == "FIREWALL_VIOLATION"

    passive_txt = (
        f"{efw.T12_HEADER_PREFIX}\nModalità: PASSIVE\n{efw.T12_START}\n### 1. Stato\n"
        f"```json\n{{\"ok\": true}}\n```\n{'b' * 64}\n{efw.T12_END}"
    )
    res_ok = hv._verify_legacy_t12(0.0, passive_txt, "prompt", lambda _c: (True, "OK"), lambda _c, **_k: ([], {}))
    res_imp = hv._verify_legacy_t12(0.0, "### STATO\nEsegui subito pytest e modifica files!", "prompt", lambda _c: (True, "OK"), lambda _c, **_k: ([], {}))
    assert res_ok["passed"] is True and res_ok["handoff_format"] == "LEGACY_T12"
    assert res_imp["reason"] == "T12_IMPERATIVE_OR_AP_VIOLATION"


@pytest.mark.fast
def test_g3_hv_v2_specs_pool_and_firewall(tmp_path: Path) -> None:
    """[C-036] Copre _build_v2_repo_specs, _run_repo_pool duplicati e _check_v2_firewall."""
    from _internal.nk_session_bootstrap import handoff_verify as hv

    specs = hv._build_v2_repo_specs(
        tmp_path,
        {"state_sha256": "a" * 64},
        {"ecosystem_repos": ["skip_str", {"id": "Hub"}, {"repo_id": "App", "repo_root": str(tmp_path)}]},
        {"Hub": tmp_path},
    )
    assert len(specs) == 2 and specs[0][0] == "Hub"

    deps = (lambda *_a, **_k: ([], False, [], ""), lambda _p: {"patch_notes_sha256": ""}, lambda _p: "a" * 64)
    pool_res = hv._run_repo_pool([(rid, tmp_path, {}) for rid in ("Hub", "Hub")], "c1", (), 0, deps, (), [tmp_path])
    assert pool_res["Hub"]["status"] == "DRIFT"
    assert "DUPLICATE_REPO_ID" in pool_res["Hub"]["drifts"]

    assert hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", lambda _c, **_k: ([{"r": "X"}], {}), lambda _m: [])["reason"] == "FIREWALL_VIOLATION"
    assert hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", lambda _c, **_k: ([], {"v2_verified": True, "v2_mode": "PASSIVE_STANDBY"}), lambda _m: [{"r": "T"}])["reason"] == "V2_PASSIVE_CONTENT_VIOLATION"
    assert hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", lambda _c, **_k: ([], {}), lambda _m: []) is None


@pytest.mark.fast
def test_g3_hv_verify_envelope_live_end_to_end(tmp_path: Path) -> None:
    """[C-036] Copre verify_handoff_envelope_live su payload vuoto e V2 firmato con DRIFT/OK."""
    from _internal.nk_common import epistemic_firewall_wire as efw
    from _internal.nk_session_bootstrap import handoff_verify as hv

    miss = hv.verify_handoff_envelope_live(tmp_path, tmp_path, prompt_text="   ")
    assert miss["passed"] is False and miss["provenance"] == "INVALID_OR_MISSING"

    body = {
        "schema_version": "2.0.0", "handoff_id": "hv_e2e", "conversation_id": "cid_sender",
        "state_sha256": "0" * 64, "external_live_calls_prohibited": True,
        "manifest": {"timestamp": "2026-11-28T00:00:00Z", "handoff_type": "PASSIVE_STANDBY"},
        "payload": {"handoff_mode": "PASSIVE_STANDBY", "ecosystem_repos": [{"id": tmp_path.name, "repo_root": str(tmp_path), "state_sha256": "0" * 64}], "transcript_raw_jsonl_included": False},
    }
    body["envelope_sha256"] = efw.compute_envelope_sha256_stdlib(body)
    wire = f"{efw.HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(body)}\n```\n{efw.HANDOFF_V2_END_PASSIVE}"
    res = hv.verify_handoff_envelope_live(tmp_path, tmp_path, prompt_text=wire, receiver_cid="cid_recv")
    assert res["handoff_format"] == "HANDOFF_V2"
    assert res["provenance"] == "VERIFIED_V2_SHA256"


@pytest.mark.fast
def test_g3_rh_cleanup_orphan_temp_and_staging_cache(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-036] Copre root_hygiene _unlink_if_stale_temp_entry, active WAL skip e staging cache."""
    from types import SimpleNamespace
    from _internal.nk_session_bootstrap import root_hygiene as rh

    ws = _setup_bootstrap_ws(tmp_path)
    (ws / ".wal").mkdir()
    (ws / ".wal" / "active.wal").write_text('{"state":"PENDING"}', encoding="utf-8")
    stale_bak = ws / "old.bak"
    stale_bak.write_text("b", encoding="utf-8")
    old_t = time.time() - 120.0
    os.utime(stale_bak, (old_t, old_t))
    (ws / "keep.txt").write_text("k", encoding="utf-8")

    boot = SimpleNamespace(workspace_root=ws, repo_root=ws, _cached_staging_mtime=None)
    assert rh.cleanup_orphan_root_temp_files(boot, ttl_seconds=60.0) == 0
    (ws / ".wal" / "active.wal").unlink()
    assert rh.cleanup_orphan_root_temp_files(boot, ttl_seconds=60.0) == 1
    assert (ws / "keep.txt").is_file()

    (ws / ".staging" / "sub").mkdir(parents=True)
    (ws / ".staging" / "sub" / ".gitkeep").write_text("", encoding="utf-8")
    assert rh._dir_has_non_gitkeep_files(ws / ".staging") is False
    mt = os.stat(ws / ".staging").st_mtime
    boot_c = SimpleNamespace(workspace_root=ws, _cached_staging_mtime=None, _get_staging_mtime=lambda: mt)
    assert rh.is_staging_dirty(boot_c, cached={"staging_mtime": mt, "staging_dirty_warning": True}) is True


@pytest.mark.fast
def test_g3_rh_root_pollution_and_check_root_hygiene_branches(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-037] Copre has_root_file_pollution_quick e check_root_hygiene fast-cache e hub."""
    from _internal.nk_session_bootstrap import constants as boot_c
    from _internal.nk_session_bootstrap import root_hygiene as rh

    ws = _setup_bootstrap_ws(tmp_path)
    (ws / ".hidden_file").write_text("x", encoding="utf-8")
    (ws / "quality_baseline.json.bak").write_text("x", encoding="utf-8")
    (ws / "conftest.py").write_text("x = 1\n", encoding="utf-8")
    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    assert rh.has_root_file_pollution_quick(boot, is_hub_root=False) is False
    assert rh.has_root_file_pollution_quick(boot, is_hub_root=True) is True

    (ws / "src_app").mkdir()
    (ws / "src_app" / "main.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(boot_c, "HUB_ROOT", ws.resolve())
    monkeypatch.setattr(mod, "HUB_ROOT", ws.resolve())
    res_hub = rh.check_root_hygiene(boot)
    assert res_hub["passed"] is False and "src_app" in res_hub["violations"] and "conftest.py" in res_hub["violations"]

    (ws / "conftest.py").unlink()
    (ws / "src_app" / "main.py").unlink()
    (ws / "src_app").rmdir()
    mt = rh.get_root_mtime(boot)
    boot._last_root_mtime = mt
    cached_hit = {"root_mtime": mt, "timestamp_epoch": time.time(), "root_hygiene_violations": []}
    res_c = rh.check_root_hygiene(boot, use_fast_cache=True, cached=cached_hit)
    assert res_c["passed"] is True and res_c["status"] == "PASS"


@pytest.mark.fast
def test_g3_rh_verify_baseline_schemas_and_cache(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-037] Copre verify_baseline: missing, cached stat hit, pass_rate_pct, pass_rate e corrupt."""
    from types import SimpleNamespace
    from _internal.nk_session_bootstrap import root_hygiene as rh

    ws = tmp_path / "bl_ws"
    ws.mkdir()
    boot = SimpleNamespace(workspace_root=ws, _cached_baseline_stat=None)
    assert rh.verify_baseline(boot)["passed"] is False

    bl = ws / "nk_tracking" / "quality_baseline.json"
    bl.parent.mkdir(parents=True)
    bl.write_text(json.dumps({"pass_rate_pct": 100.0, "total_tests": 12}), encoding="utf-8")
    res1 = rh.verify_baseline(boot)
    assert res1["passed"] is True and res1["total_tests"] == 12

    st = os.stat(bl)
    cached_bl = {"baseline_stat": [str(bl), st.st_mtime_ns, st.st_size], "checks": {"quality_baseline": {"passed": True, "cached_hit": 1}}}
    assert rh.verify_baseline(boot, cached=cached_bl)["cached_hit"] == 1

    boot._cached_baseline_stat = None
    bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": 100, "unit_tests_total": 7}}), encoding="utf-8")
    assert rh.verify_baseline(boot)["total_tests"] == 7

    boot._cached_baseline_stat = None
    bl.write_text(json.dumps({"pass_rate": 95.0}), encoding="utf-8")
    assert rh.verify_baseline(boot)["passed"] is False

    boot._cached_baseline_stat = None
    bl.write_text("{corrupt", encoding="utf-8")
    assert rh.verify_baseline(boot)["passed"] is False


@pytest.mark.fast
def test_g3_wh_inspect_wal_state_all_branches(tmp_path: Path) -> None:
    """[C-037] Copre inspect_wal_state su file mancante, non-UTF8, vuoto, lista e JSONL multilinea."""
    from _internal.nk_session_bootstrap import wal_hygiene as wh

    assert wh.inspect_wal_state(tmp_path / "missing.wal") == "CORRUPTED"
    bad_utf = tmp_path / "bad_utf.wal"
    bad_utf.write_bytes(b"\xff\xfe")
    empty_w = tmp_path / "empty.wal"
    empty_w.write_text("   \n", encoding="utf-8")
    list_w = tmp_path / "list.wal"
    list_w.write_text("[1, 2]", encoding="utf-8")
    assert (wh.inspect_wal_state(bad_utf), wh.inspect_wal_state(empty_w), wh.inspect_wal_state(list_w)) == ("CORRUPTED", "CORRUPTED", "CORRUPTED")

    jl_c = tmp_path / "jl_c.wal"
    jl_c.write_text('{"state":"PENDING"}\n\n{"state":"COMMITTED"}\n', encoding="utf-8")
    jl_p = tmp_path / "jl_p.wal"
    jl_p.write_text('{"state":"PENDING"}\n{"state":"PREPARE"}\n', encoding="utf-8")
    jl_bad = tmp_path / "jl_bad.wal"
    jl_bad.write_text('{"state":"PENDING"}\n[1,2]\n', encoding="utf-8")
    assert (wh.inspect_wal_state(jl_c), wh.inspect_wal_state(jl_p), wh.inspect_wal_state(jl_bad)) == ("COMMITTED", "VALID_PENDING", "CORRUPTED")


@pytest.mark.fast
def test_g3_wh_has_actionable_quarantine_collision_and_targets(tmp_path: Path) -> None:
    """[C-037] Copre has_actionable_wal_entries, quarantine collision e _wal_targets_workspace."""
    from types import SimpleNamespace
    from _internal.nk_session_bootstrap import wal_hygiene as wh

    ws = tmp_path / "wh_ws"
    ws.mkdir()
    boot = SimpleNamespace(workspace_root=ws, _wal_dir_exists=False)
    assert wh.has_actionable_wal_entries(boot) is False
    boot._wal_dir_exists = None
    assert wh.has_actionable_wal_entries(boot) is False and boot._wal_dir_exists is False

    (ws / ".wal" / "quarantine").mkdir(parents=True)
    boot._wal_dir_exists = None
    assert wh.has_actionable_wal_entries(boot) is False

    bad1 = ws / ".wal" / "dup.wal"
    bad2 = ws / ".wal" / "sub_dup.wal"
    (ws / ".wal" / "quarantine" / "dup.wal").write_text("old", encoding="utf-8")
    bad1.write_text("{bad1", encoding="utf-8")
    q1 = wh.quarantine_corrupted_wal(boot, bad1)
    assert q1 is not None and q1.name != "dup.wal" and q1.is_file()
    assert wh.quarantine_corrupted_wal(boot, bad2) is None

    t_out = tmp_path / "out.wal"
    t_out.write_text(json.dumps({"target_path": str(tmp_path / "elsewhere.py")}), encoding="utf-8")
    t_empty = tmp_path / "empty_t.wal"
    t_empty.write_text('{"target_path":""}', encoding="utf-8")
    t_list = tmp_path / "list_t.wal"
    t_list.write_text("[]", encoding="utf-8")
    assert (wh._wal_targets_workspace(t_out, ws.resolve()), wh._wal_targets_workspace(t_empty, ws.resolve()), wh._wal_targets_workspace(t_list, ws.resolve())) == (False, False, False)


@pytest.mark.fast
def test_g3_wh_purge_stale_wal_temp_bucket_and_tmp_suffix(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-037] Copre purge_stale_wal_files su temp_wal_base, .wal_tmp, quarantine e COMMITTED."""
    from _internal.nk_session_bootstrap import wal_hygiene as wh

    ws = _setup_bootstrap_ws(tmp_path)
    sim_tmp = tmp_path / "sim_wal_tmp"
    bucket = sim_tmp / "nk_2pc_wal" / "custom_bucket"
    bucket.mkdir(parents=True)
    (sim_tmp / "nk_2pc_wal" / "quarantine").mkdir(parents=True)
    tmp_wal = ws / ".wal" / "draft.wal_tmp"
    tmp_wal.parent.mkdir(parents=True)
    tmp_wal.write_text("tmp", encoding="utf-8")
    (ws / ".wal" / "quarantine").mkdir()
    (ws / ".wal" / "quarantine" / "q.wal").write_text("{bad", encoding="utf-8")
    ext_wal = bucket / "ext.wal"
    ext_wal.write_text(json.dumps({"state": "PENDING", "target_path": str(ws / "scripts" / "x.py")}), encoding="utf-8")
    old_t = time.time() - 120.0
    os.utime(tmp_wal, (old_t, old_t))
    os.utime(ext_wal, (old_t, old_t))

    monkeypatch.setattr(tempfile, "tempdir", str(sim_tmp))
    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    res = wh.purge_stale_wal_files(boot, ttl_seconds=60.0)
    assert res["stale_wals_purged"] == 2
    assert (ws / ".wal" / "quarantine" / "q.wal").is_file()


@pytest.mark.fast
def test_g3_wh_purge_mutex_busy_and_release_noop(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-038] Copre purge_stale_wal_files su mutex_busy/mutex_error e release_2pc_mutex noop."""
    from _internal.nk_session_bootstrap import wal_hygiene as wh

    wh.release_2pc_mutex(None)
    wh.release_2pc_mutex(0)
    ws = _setup_bootstrap_ws(tmp_path)
    (ws / ".wal").mkdir()
    (ws / ".wal" / "p.wal").write_text('{"state":"PENDING"}', encoding="utf-8")
    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)

    boot._try_acquire_2pc_mutex_nonblocking = lambda _r=None: None
    res_busy = wh.purge_stale_wal_files(boot, ttl_seconds=60.0)
    assert res_busy["mutex_busy"] is True and res_busy["stale_wals_purged"] == 0

    boot._try_acquire_2pc_mutex_nonblocking = lambda _r=None: -2
    res_err = wh.purge_stale_wal_files(boot, ttl_seconds=60.0)
    assert res_err["mutex_error"] is True and res_err["stale_wals_purged"] == 0


@pytest.mark.fast
def test_g3_rt_extract_tokens_and_burst_writes() -> None:
    """[C-038] Copre resilience_tail _extract_in_cache_pair, context_window e burst >= 3 write_file."""
    from _internal.nk_session_bootstrap import resilience_tail as rt

    assert rt._extract_in_cache_pair({"promptTokenCount": 50, "cache_read_input_tokens": 10}) == (50, 10)
    assert rt._extract_in_cache_pair({"cachedContentTokenCount": 12}) == (None, 12)
    assert rt._extract_record_context_tokens({"context_window": {"input_tokens": 200, "cache_read_tokens": 40}})[:2] == (200, 40)

    burst_rec = {
        "type": "PLANNER_RESPONSE",
        "tool_calls": [
            {"name": "write_file"},
            {"toolName": "write_to_file"},
            {"tool_name": "'write_file'"},
        ],
    }
    info = rt._analyze_step_record_resilience(burst_rec)
    assert info["burst"] is True and info["is_user"] is False


@pytest.mark.fast
def test_g3_rt_inspect_tail_small_compaction_and_subagent(tmp_path: Path) -> None:
    """[C-038] Copre _inspect_tail_resilience_risks: vuoto, subagent, mancante, compaction e idle gap."""
    from _internal.nk_session_bootstrap import resilience_tail as rt

    assert rt._inspect_tail_resilience_risks(tmp_path / "missing.jsonl")["idle_gap_seconds"] == 0.0
    empty_f = tmp_path / "empty.jsonl"
    empty_f.write_bytes(b"")
    assert rt._inspect_tail_resilience_risks(empty_f)["effective_context_tokens"] == 0

    sub_f = tmp_path / "sub.jsonl"
    sub_f.write_text(json.dumps({"step_index": 0, "content": "<Agent System Instructions><subagent_reminder>"}) + "\n", encoding="utf-8")
    assert rt._inspect_tail_resilience_risks(sub_f)["kv_cache_cold_risk"] is False

    tr_f = tmp_path / "tr.jsonl"
    rows = [
        {"type": "PLANNER_RESPONSE", "created_at": "2026-01-01T00:00:00Z", "tool_calls": [{"name": "write_file"}] * 3},
        {"type": "CONTEXT_COMPACTION", "created_at": "2026-01-01T00:01:00Z"},
        {"type": "USER_INPUT", "created_at": "2026-01-01T00:02:00Z"},
        {"type": "USER_INPUT", "created_at": "2026-01-01T00:10:00Z", "input_tokens": 55000, "cache_read_tokens": 100},
    ]
    tr_f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    res = rt._inspect_tail_resilience_risks(tr_f, now_ts=1767226800.0)
    assert res["rpc_stream_burst_risk"] is False
    assert res["kv_cache_cold_risk"] is True and res["idle_gap_seconds"] >= 480.0



