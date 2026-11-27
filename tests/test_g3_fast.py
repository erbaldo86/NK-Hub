# -*- coding: utf-8 -*-
"""Test Grid G3 Fast: C-031, C-033, C-035, C-036, C-037, C-038, C-039, C-040."""

from __future__ import annotations

import json
import os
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
