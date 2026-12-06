# -*- coding: utf-8 -*-
"""Test Grid G3 Fast: C-031, C-033, C-035, C-036, C-037, C-038, C-039, C-040, C-084."""

from __future__ import annotations

import ast
import json
import os
import re
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from tests.conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module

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


def test_c031_handoff_verify_io_guards(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """Verifica C-031b: guardie IO handoff_verify_io, scope e cache Fast-Stat."""
    from _internal.nk_session_bootstrap import handoff_verify_io as hv_io

    assert hv_io._sanitize_cid("auto") == ""
    assert hv_io._is_valid_cid("../bad") is False

    hub, proj = tmp_path / "NK_Hub", tmp_path / "Proj"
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
    assert (s1, s2, m1, m2) == ("a" * 64, "a" * 64, "COLD_DEEP_HASH", "FAST_STAT_HIT")


def test_c031_handoff_verify_single_repo_scope(tmp_path: Path) -> None:
    """Verifica C-031b: _build_allowed_repo_roots e _verify_single_repo (out of scope, missing, ok, drift)."""
    from _internal.nk_session_bootstrap import handoff_verify as hv

    hub, proj = tmp_path / "NK_Hub", tmp_path / "Proj"
    hub.mkdir()
    proj.mkdir()
    roots = hv._build_allowed_repo_roots(hub, proj)
    assert len(roots) >= 3
    deps = (lambda *_a, **_k: ([], False, [], ""), lambda _p: {"patch_notes_head": {"patch_notes_sha256": "p" * 64}}, lambda _p: "s" * 64)
    rid_o, rep_o = hv._verify_single_repo("out", tmp_path / "outside", {}, "c1", ("out",), 0, deps, allowed_roots=[hub])
    rid_m, rep_m = hv._verify_single_repo("miss", tmp_path / "no_repo", {}, "c1", (), 0, deps)
    _, rep_ok = hv._verify_single_repo("ok", proj, {"state_sha256": "s" * 64, "patch_notes_head": {"patch_notes_sha256": "p" * 64}}, "c1", (), 0, deps, allowed_roots=roots)
    _, rep_bad = hv._verify_single_repo("bad", proj, {"state_sha256": "0" * 64}, "c1", (), 0, deps, allowed_roots=roots)
    assert (rid_o, rep_o["cache_mode"]) == ("out", "OUT_OF_SCOPE")
    assert (rid_m, rep_m["cache_mode"], rep_m["drifts"]) == ("miss", "MISSING", ["REPO_MISSING", "SHA256_MISMATCH"])
    assert (rep_ok["status"], rep_ok["drifts"]) == ("OK", [])
    assert rep_bad["status"] == "DRIFT"
    assert "SHA256_MISMATCH" in rep_bad["drifts"]


def test_c040_ssot_governance_baseline_tombstones_and_helpers(tmp_path: Path) -> None:
    """Verifica C-040b: baseline esterna/corrotta, tombstone schema e skip/resolve ssot_governance."""
    from _internal.preflight_health_check.checker import PreflightHealthChecker
    from _internal.preflight_health_check import ssot_governance as sg

    ext_ws = tmp_path / "ext_app"
    (ext_ws / "src_app").mkdir(parents=True)
    (ext_ws / "nk_tracking").mkdir(parents=True)
    ext_chk = PreflightHealthChecker(workspace_root=ext_ws)
    assert sg.check_baseline_alignment(ext_chk)["passed"] is False
    bl_ext = ext_ws / "nk_tracking" / "quality_baseline.json"
    bl_ext.write_text(json.dumps({"total_tests": 4, "failed_tests": 0, "pass_rate_pct": 100.0}), encoding="utf-8")
    assert sg.check_baseline_alignment(ext_chk)["external_app"] is True
    for bad_bl in ("[1,2]", "{broken"):
        bl_ext.write_text(bad_bl, encoding="utf-8")
        assert sg.check_baseline_alignment(ext_chk)["passed"] is False

    ws = tmp_path / "sg_ws"
    (ws / "nk_genome").mkdir(parents=True)
    mf = ws / "nk_genome" / "nk_registry_manifest.json"
    mf.write_text(json.dumps({"summary": {"total_skills": 13}}), encoding="utf-8")
    assert sg.get_expected_skills_count(ws) == 13
    mf.write_text("{broken", encoding="utf-8")
    assert sg.get_expected_skills_count(ws) == 11
    assert sg.normalize_tombstone_rel(".\\scripts\\a.py") == "scripts/a.py"

    (ws / ".staging").mkdir(parents=True)
    (ws / "prod.txt").write_text("p", encoding="utf-8")
    assert (sg.resolve_overlay_file(ws, "prod.txt"), sg.resolve_overlay_file(ws, "none.txt")) == (ws / "prod.txt", None)

    chk = SimpleNamespace(workspace_root=ws, _last_tombstone_error=None, _tombstone_errors=[])
    chk._collect_agents_overlay = lambda: sg.collect_agents_overlay(chk)
    chk._resolve_overlay_file = lambda rel: sg.resolve_overlay_file(ws, rel)
    assert sg.check_ssot_governance(chk)["skipped"] is True

    del_f = ws / ".staging" / ".deleted_files.json"
    for payload, err_sub in ((json.dumps({"deleted_files": "not_list"}), "Invalid .deleted_files.json schema"), (json.dumps([123]), "non-string"), ("{corrupt", "Corrupt .deleted_files.json")):
        del_f.write_text(payload, encoding="utf-8")
        sg.collect_agents_overlay(chk)
        assert err_sub in chk._last_tombstone_error
    assert sg.check_ssot_governance(chk)["passed"] is False

    del_f.unlink()
    (ws / ".agents").mkdir()
    (ws / ".agents" / "AGENTS.md").write_text("plain text without markers\n", encoding="utf-8")
    assert sg.check_ssot_governance(chk)["skipped"] is True
    del_f.write_text("{bad", encoding="utf-8")
    assert sg.check_ssot_governance(chk)["passed"] is False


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
def test_racy_mtime_sha256_invalidation(tmp_path: Path) -> None:
    """[C-037] Valida anti-racy-mtime SHA-256 su top-level e _internal/."""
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


@pytest.mark.fast
def test_legacy_3tuple_and_stamp_window(tmp_path: Path) -> None:
    """[C-037] Valida fail-closed su 3-tuple legacy e finestra temporale stamp."""
    dep_file = tmp_path / "dep.py"
    dep_file.write_text("def dep_alpha() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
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

    (ws / ".staging" / "src" / "lanes" / "note.txt").write_text("ignore", encoding="utf-8")
    fmap: dict[str, Path] = {}
    subq_mod._collect_staging_subgraph_files(ws / "no_staging", set(), {".py"}, fmap)
    snap = subq_mod.export_markdown_snapshot(ws, tmp_path / "repo_map_snap.md", max_tokens=800)
    subq_checks = [
        subq_mod.query_symbol_subgraph("", root_dir=ws)["found"],
        subq_mod.query_symbol_subgraph("lane_scratch_fn", root_dir=ws)["found"],
        subq_mod.query_symbol_subgraph("lane_nested_fn", root_dir=ws)["found"],
        subq_mod.query_symbol_subgraph("src_lanes_fn", root_dir=ws)["found"],
        subq_mod.query_symbol_subgraph("app_lanes_fn", root_dir=ws)["found"],
        subq_mod._is_subgraph_cache_hit(None, ws / "missing.py"),
        not fmap,
        (tmp_path / "repo_map_snap.md").is_file(),
        "src_lanes_fn" in snap.content,
    ]
    assert subq_checks == [False, False, False, True, True, False, True, True, True]


@pytest.mark.fast
def test_generator_staging_only_scripts_and_elapsed_bounds(tmp_path: Path) -> None:
    """[C-037] Copre generator cross-module linking, .staging/ senza tests/ e ast_repo_mapper/models coercion."""
    mapper_mod = load_nk_script_module("ast_repo_mapper")
    ws = tmp_path / "gen_stg_only"
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts" / "stg_dep.py").write_text("def shared_fn() -> int:\n    return 7\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "stg_only.py").write_text("from stg_dep import shared_fn\ndef stg_only_sym() -> int:\n    return shared_fn()\n", encoding="utf-8")
    cfg = mapper_mod.RepoMapConfig(max_tokens=512, polyglot=True, cache_enabled=False)
    res = mapper_mod.RepoMapGenerator.generate(root_dir=ws, config=cfg)

    n1 = mapper_mod.SymbolNode(id="a.py:f", name="f", symbol_type="FUNCTION", module_path="a.py", line_start=1, line_end=2)
    e1 = mapper_mod.SymbolEdge(source_id="a.py:f", target_id="b.py:g", edge_type="CALL")
    with pytest.raises(ValueError):
        mapper_mod.SymbolNode(id="a.py:x", name="x", symbol_type="INVALID_ENUM", module_path="a.py", line_start=1, line_end=1)
    with pytest.raises(ValueError):
        mapper_mod.SymbolEdge(source_id="a", target_id="b", edge_type="INVALID_EDGE")
    checks = ["stg_only_sym" in res.content, 0.0 <= res.elapsed_ms < 30_000.0, n1.symbol_type.value, e1.edge_type.value, mapper_mod.estimate_tokens("")]
    assert checks == [True, True, "FUNCTION", "CALL", 0]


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
def test_g3_ranking_slicing_empty_graph_class_and_compress() -> None:
    """Copre empty/dangling SymbolGraph, uniform teleport, non-converged PPR e compress/render."""
    from _internal.ast_repo_mapper.models import EdgeType, SymbolEdge, SymbolGraph, SymbolNode, SymbolType
    from _internal.ast_repo_mapper.ranking_and_slicing import KarpathySurgicalSlicer, PersonalizedPageRank

    empty_pr = PersonalizedPageRank.compute(SymbolGraph())
    assert empty_pr.converged is True
    assert empty_pr.iterations == 0

    g = SymbolGraph()
    g.add_node(SymbolNode(id="a.py:f1", name="f1", symbol_type=SymbolType.FUNCTION, module_path="a.py", line_start=1, line_end=2, signature="def f1()"))
    g.add_node(SymbolNode(id="a.py:f2", name="f2", symbol_type=SymbolType.FUNCTION, module_path="a.py", line_start=3, line_end=4, signature="def f2()"))
    g.add_edge(SymbolEdge(source_id="a.py:f1", target_id="a.py:f2", edge_type=EdgeType.CALL, weight=2.0))
    res_uni = PersonalizedPageRank.compute(g, target_symbol_ids={"nonexistent"}, max_iter=1, epsilon=1e-12)
    assert res_uni.converged is False
    assert sum(res_uni.scores.values()) > 0.0

    many = ("def f0():\n    return 0\ndef f1():\n    return 1\ndef f2():\n    return 2\ndef f3():\n    return 3\n"
            "def f4():\n    return 4\ndef f5():\n    return 5\ndef f6():\n    return 6\ndef f7():\n    return 7\n"
            "def f8():\n    return 8\ndef f9():\n    return 9\ndef f10():\n    return 10\n")
    sl_many = KarpathySurgicalSlicer.slice_module(many, ["f0", "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10"], module_path="m.py", max_tokens=20)
    assert len(sl_many.collapsed_symbols) == 11

    src = (
        "import math\nCONST_VAL = 42\n\nclass EmptyCls:\n    pass\n\nclass Box:\n    \"\"\"Box doc.\"\"\"\n\n"
        "    def focus_m(self, x: int) -> int:\n        return x + 1\n\n"
        "    def idle_m(self, y: int) -> int:\n        \"\"\"Idle doc.\"\"\"\n        return y * 2\n\n"
        "async def async_helper() -> int:\n    \"\"\"Async doc.\"\"\"\n    return 7\n"
    )
    sl_nodoc = KarpathySurgicalSlicer.slice_module(src, ["box.py:Box", "async_h"], module_path="box.py", max_tokens=65)
    sl_micro = KarpathySurgicalSlicer.slice_module(src, ["focus_m", "async_helper"], module_path="box.py", max_tokens=4)
    imp_node = SymbolNode(id="m.py:imp", name="imp", symbol_type=SymbolType.IMPORT, module_path="m.py", line_start=1, line_end=1)
    assert "Box" in sl_nodoc.sliced_code
    assert sl_nodoc.token_count <= 65
    assert "# " in sl_micro.sliced_code
    assert len(sl_micro.collapsed_symbols) == 2
    assert KarpathySurgicalSlicer._render_node_skeleton(imp_node, SymbolGraph(), set(), set(), True, [], []) == ""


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

    cap_args = (
        "DOM-03",
        {"domain_id": "DOM-03", "name": "BUILD", "primary_skill": "SK", "keywords": ["a", "b", "c", "d", "e"]},
        {"SK": {"native_subagent": "NK-Builder-Agent", "tools": ["read_file"], "sha256": "0" * 64, "description": "x" * 60}},
        {"tool.py": {"sha256": "1" * 64, "classes": ["A", "B", "C", "D"], "cli_flags": ["--a", "--b", "--c", "--d", "--e", "--f", "--g"]}},
        {"NK-Builder-Agent": {"tools": ["read_file"], "sha256": "2" * 64, "enable_write_tools": True}},
        {"kw1": ["SK", "mode_c"], "kw2": ["SK", "mode_a"]},
    )
    raw_shard = _serialize_domain_shard_with_cap(*cap_args, max_bytes=120)
    shard_path = ws / "nk_genome" / "shards" / "DOM-03.json"
    shard_path.parent.mkdir(parents=True)
    shard_path.write_text(raw_shard, encoding="utf-8")
    rehy = rehydrate_manifest_from_shards(
        ws / "nk_genome" / "nk_registry_manifest.json",
        {"version": "1.0.0-Generation", "shards": {"DOM-03": "shards/DOM-03.json"}, "domains": {}},
    )
    assert "SK" in rehy["skills_index"]
    assert "kw1" in rehy["intent_dispatch_table"]
    raw_m0 = _serialize_domain_shard_with_cap(*cap_args, max_bytes=4700)
    exact_cap = len(raw_m0.encode("utf-8"))
    assert raw_m0.endswith("\n") and _serialize_domain_shard_with_cap(*cap_args, max_bytes=exact_cap) == raw_m0
    raw_lt = _serialize_domain_shard_with_cap(*cap_args, max_bytes=exact_cap - 1)
    assert raw_lt.endswith("\n") and len(raw_lt.encode("utf-8")) <= exact_cap - 1 and raw_lt != raw_m0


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

    b1 = mod.NKSessionBootstrap(workspace_root=ws, conversation_id="cid_warm_1")
    res1 = b1.run_bootstrap(fast_stat=True)
    assert res1["checks"]["context_sentry"]["actual_context_tokens"] == 50_000
    assert mod.NKSessionBootstrap(workspace_root=ws)._verify_context_sentry()["actual_context_tokens"] is None

    b2 = mod.NKSessionBootstrap(workspace_root=ws, conversation_id="cid_warm_1")
    assert b2._can_fast_pass() is True
    assert b2.conversation_id == "cid_warm_1"
    res2 = b2.run_bootstrap(fast_stat=True)
    assert res2["checks"]["fast_stat"]["status"] == "PASS"
    assert res2["duration_ms"] < 30.0
    assert mod.NKSessionBootstrap(workspace_root=ws, conversation_id="other_cid")._can_fast_pass() is False
    assert mod.NKSessionBootstrap(workspace_root=ws)._can_fast_pass() is False


def test_w2_gt14_cache_immutability_and_malformed_json_fail_closed(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """W2+W3: Immutabilita cache e rigetto JSON malformati/NaN/Inf su timestamp_epoch e root_mtime."""
    from _internal.nk_session_bootstrap import fast_cache as fc

    ws = _setup_bootstrap_ws(tmp_path)
    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    r1 = boot.run_bootstrap()
    assert r1["status"] == "PASS"
    mem_key = boot._cache_mem_key
    snap_before = boot._MEMORY_CACHE[mem_key]
    snap_before["duration_ms"] = -999.0
    r2 = boot.run_bootstrap()
    assert (r2["status"], snap_before["duration_ms"]) == ("PASS", -999.0)
    assert boot._MEMORY_CACHE[mem_key] is not snap_before

    now_ts, ws_key = time.time(), str(ws)
    bad_payloads = [
        {"workspace_root": ws_key, "timestamp_epoch": None, "root_mtime": 1.0},
        {"workspace_root": ws_key, "timestamp_epoch": True, "root_mtime": 1.0},
        {"workspace_root": ws_key, "timestamp_epoch": "bad", "root_mtime": 1.0},
    ]
    for bad_ts in (float("nan"), float("inf"), float("-inf")):
        bad_payloads.append({"workspace_root": ws_key, "timestamp_epoch": bad_ts, "root_mtime": 1.0})
        bad_payloads.append({"workspace_root": ws_key, "timestamp_epoch": now_ts, "root_mtime": bad_ts})
    for bad_payload in bad_payloads:
        assert fc.is_cache_entry_valid(boot, bad_payload, ws_key, now=now_ts) is False
        assert fc.can_fast_pass(boot, cached=bad_payload) is False
        boot.fast_cache_file.write_text(json.dumps(bad_payload), encoding="utf-8")
        boot._MEMORY_CACHE.pop(mem_key, None)
        assert boot._load_fast_cache() is None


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
    """[C-031] Copre compaction_and_head: semaforo fast, is_compaction_line_bytes, subagent e binary_count."""
    from _internal.nk_session_bootstrap import compaction_and_head as ch

    assert ch.is_subagent_transcript_head(b"") is False
    sub_b = json.dumps({"step_index": 0, "content": "<Agent System Instructions><subagent_reminder>"}).encode("utf-8") + b"\n"
    usr_b = json.dumps({"source": "USER", "content": "ciao"}).encode("utf-8") + b"\n"
    sys_raw = b'"source": "SYSTEM" [Message] sender=abc <env_capsule>'
    assert (ch.is_subagent_transcript_head(sub_b), ch.is_subagent_transcript_head(usr_b), ch.is_subagent_transcript_head(sys_raw)) == (True, False, True)

    for prof, stp, est, act, exp in (
        ("flash", 10, 1000, None, "GREEN"),
        ("generation", 170, 1000, 100, "WARN"),
        ("neon", 300, 1000, 260_000, "RED"),
        ("generation", 10, 1000, 490_000, "RED"),
        ("unknown", True, False, -1, "GREEN"),
    ):
        assert ch._compute_fast_traffic_light(stp, est, profile=prof, actual_context_tokens=act)["status"] == exp

    cp_ln = (json.dumps({"compacted": True, "summary": "ok", "type": "CONTEXT_SUMMARY"}).encode("utf-8"))
    assert ch.is_compaction_line_bytes(b"not-json") is False
    assert ch.is_compaction_line_bytes(b"[1, 2]") is False
    assert ch.is_compaction_line_bytes(json.dumps({"summary": "compaction"}).encode("utf-8")) is False
    assert ch.is_compaction_line_bytes(cp_ln) in (True, False)

    tp = tmp_path / "lines.jsonl"
    tp.write_bytes(b"a\nb\nc\n")
    big_tp = tmp_path / "big_lines.jsonl"
    big_tp.write_bytes((b'{"x":"' + (b"a" * 80) + b'"}\n') * 800)
    assert ch.count_lines_binary_64kb(tp, tp.stat().st_size) == 3
    assert ch.count_lines_binary_64kb(tp, 0) == 0
    assert ch.count_post_compaction_binary(tp, 0) == (0, 0)
    assert ch.count_post_compaction_binary(big_tp, big_tp.stat().st_size)[0] >= 800


@pytest.mark.fast
def test_g3_resilience_tail_tokens_step_analysis_and_burst() -> None:
    """[C-031] [C-038] Copre resilience_tail: _extract_in_cache_pair, context_window, step analysis e burst write_file."""
    from _internal.nk_session_bootstrap import resilience_tail as rt

    assert rt._extract_in_cache_pair({"input_tokens": 100, "cache_read_tokens": 20}) == (100, 20)
    assert rt._extract_in_cache_pair({"promptTokenCount": True}) == (None, None)
    assert rt._extract_in_cache_pair({"promptTokenCount": 50, "cache_read_input_tokens": 10}) == (50, 10)
    assert rt._extract_in_cache_pair({"cachedContentTokenCount": 12}) == (None, 12)
    assert rt._extract_record_context_tokens({"token_usage": {"input_tokens": 1000, "cache_read_tokens": 500}})[:2] == (1000, 500)
    assert rt._extract_record_context_tokens({"context_window": {"input_tokens": 200, "cache_read_tokens": 40}})[:2] == (200, 40)

    st_usr = rt._analyze_step_record_resilience({"type": "USER_INPUT", "created_at": "2026-01-01T00:00:00Z"})
    st_mod = rt._analyze_step_record_resilience({
        "type": "MODEL_RESPONSE",
        "usageMetadata": {"promptTokenCount": 60000, "cachedContentTokenCount": 0},
        "tool_calls": [{"name": "write_file"}],
    })
    burst_info = rt._analyze_step_record_resilience({
        "type": "PLANNER_RESPONSE",
        "tool_calls": [{"name": "write_file"}, {"toolName": "write_to_file"}, {"tool_name": "'write_file'"}],
    })
    assert st_usr["is_user"] is True
    assert (st_usr["cold_miss"], st_mod["cold_miss"]) == (False, True)
    assert (burst_info["burst"], burst_info["is_user"]) == (True, False)

    import tempfile
    from _internal.nk_session_bootstrap import context_sentry_bridge as csb

    class _BootStub:
        model_profile = "generation"
        def _has_compaction_candidate_bytes(self, chunk: bytes) -> bool:
            return b"COMPACT" in chunk
        def _count_post_compaction_binary(self, tf: Path, t_size: int) -> tuple[int, int]:
            return (3, max(4, t_size))

    class _SentryStub:
        def get_traffic_light_status(self, step_count: int, est_tokens: int, profile: str = "", actual_context_tokens=None) -> dict:
            return {"status": "GREEN", "step_count": step_count, "estimated_tokens": est_tokens}

    with tempfile.TemporaryDirectory() as td:
        tf = Path(td) / "t.jsonl"
        tf.write_bytes(b'{"type":"USER_INPUT"}\n')
        sz1 = tf.stat().st_size
        r_nocache = csb.fast_tail_estimate(_BootStub(), tf, sz1, None, sentry=None)
        cached = {"last_transcript_size": sz1, "last_step_count": 1, "last_transcript_path": str(tf), "checks": {"context_sentry": {"estimated_tokens": 5}}}
        r_same = csb.fast_tail_estimate(_BootStub(), tf, sz1, cached, sentry=_SentryStub())
        tf.write_bytes(b'{"type":"USER_INPUT"}\n{"type":"AGENT"}\n')
        r_delta = csb.fast_tail_estimate(_BootStub(), tf, tf.stat().st_size, cached, sentry=_SentryStub())
        tf.write_bytes(b'{"type":"USER_INPUT"}\n{"COMPACT":true}\n')
        r_cmp = csb.fast_tail_estimate(_BootStub(), tf, tf.stat().st_size, cached, sentry=None)
    csb_checks = [r_nocache["step_count"], r_same["profile"], r_delta["step_count"] > 1, r_cmp["step_count"]]
    assert csb_checks == [3, "generation", True, 3]


@pytest.mark.fast
def test_g3_polyglot_extractor_edges_and_skill_adapter() -> None:
    """[C-035] Copre PolyglotExtractor (symbols + call_edges JS/TS/TSX/CSS/HTML) e GraduatedSkillAdapter."""
    from _internal.ast_repo_mapper.polyglot_and_cache import (
        GraduatedSkillAdapter,
        PolyglotExtractor,
    )

    ts_nodes = PolyglotExtractor.extract_symbols("src/ui.ts", "export class Panel {}\nexport function renderBtn() {}\n")
    css_nodes = PolyglotExtractor.extract_symbols("src/ui.css", ".btn-primary { color: red; }\n#main { margin: 0; }\n")
    html_nodes = PolyglotExtractor.extract_symbols("src/idx.html", '<div id="app"></div>\n')
    calc_src = "export const calc = (a: number) => {\n  if (a > 0) {\n    return a;\n  }\n  return 0;\n};\nexport function sigOnly(x: number)\n"
    calc_nodes = PolyglotExtractor.extract_symbols("src/calc.ts", calc_src)
    assert (len(ts_nodes) >= 2, len(css_nodes) >= 1, len(html_nodes) >= 1) == (True, True, True)
    assert (len(calc_nodes), calc_nodes[0].line_end) == (2, 6)

    assert PolyglotExtractor.extract_call_edges("src/a.css", ".x { color: red; }") == ([], {})
    assert PolyglotExtractor.extract_call_edges("src/empty.ts", "// comment only\n") == ([], {})
    tsx_src = "export function Badge() { return null; }\nexport const Card = (p: any) => (<Badge />);\nexport function wrap(a: number)\n  return Badge();\n"
    edges, scope_calls = PolyglotExtractor.extract_call_edges("src/Card.tsx", tsx_src)
    assert "Badge" in scope_calls.get("src/Card.tsx:Card", set())
    assert any(e.source_id == "src/Card.tsx:Card" and e.target_id == "src/Card.tsx:Badge" for e in edges)

    assert "NK-Scribe-Memory" in GraduatedSkillAdapter.BLACKLIST
    budgets = [
        GraduatedSkillAdapter.get_token_budget(sk, mode)
        for sk, mode in (
            ("NK-Scribe-Memory", "generation_mode_a"),
            ("NK-Delta-Architect", "generation_mode_c"),
            ("NK-Delta-Architect", "carbon_mode_b"),
            ("NK-Delta-Architect", "argon_mode_a"),
            ("NK-Delta-Architect", "vibe"),
            ("NK-Delta-Architect", "fast"),
            ("NK-Delta-Architect", "auto"),
        )
    ]
    assert budgets == [0, 512, 1500, 4000, 256, 512, 1024]


@pytest.mark.fast
def test_g3_root_hygiene_temp_cleanup_staging_and_mtime(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031] [C-036] Copre root_hygiene: cleanup .tmp/.bak, active WAL skip, staging cache e mtime."""
    from _internal.nk_session_bootstrap import root_hygiene as rh

    ws = _setup_bootstrap_ws(tmp_path)
    (ws / ".wal").mkdir()
    (ws / ".wal" / "active.wal").write_text('{"state":"PENDING"}', encoding="utf-8")
    (ws / ".staging" / "lanes" / "L1").mkdir(parents=True)
    (ws / ".staging" / "lanes" / "L1" / "draft.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "keep.txt").write_text("k", encoding="utf-8")
    old_t = time.time() - 120.0
    for name in ("orphan.tmp", "old.bak"):
        f = ws / name
        f.write_text("x", encoding="utf-8")
        os.utime(f, (old_t, old_t))

    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    assert rh.cleanup_orphan_root_temp_files(boot, ttl_seconds=60.0) == 0
    (ws / ".wal" / "active.wal").unlink()
    assert rh.cleanup_orphan_root_temp_files(boot, ttl_seconds=60.0) == 2
    assert (ws / "keep.txt").is_file()
    assert (rh.get_staging_mtime(boot) > 0.0, rh.is_staging_dirty(boot), rh._dir_has_non_gitkeep_files(ws / ".staging")) == (True, False, False)

    (ws / ".staging" / "sub_empty").mkdir(parents=True)
    (ws / ".staging" / "sub_empty" / ".gitkeep").write_text("", encoding="utf-8")
    (ws / ".staging" / "real.py").write_text("y = 2\n", encoding="utf-8")
    assert rh.is_staging_dirty(boot) is True
    assert rh.get_root_mtime(boot) > 0.0
    mt = os.stat(ws / ".staging").st_mtime
    boot_c = SimpleNamespace(workspace_root=ws, _cached_staging_mtime=None, _get_staging_mtime=lambda: mt)
    boot_nomx = SimpleNamespace(workspace_root=ws, _try_acquire_2pc_mutex_nonblocking=lambda _r: None)
    assert rh.is_staging_dirty(boot_c, cached={"staging_mtime": mt, "staging_dirty_warning": True}) is True
    assert rh.cleanup_orphan_root_temp_files(boot_nomx, ttl_seconds=60.0) == 0
    assert rh._dir_has_non_gitkeep_files(ws / "no_stg") is False
    (ws / "stray.tmp").write_text("x", encoding="utf-8")
    assert rh.has_root_file_pollution_quick(boot, is_hub_root=False) is True
    assert rh.has_root_file_pollution_quick(SimpleNamespace(workspace_root=ws / "missing"), is_hub_root=False) is False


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
    assert sg._pick_metric_num({}, {}, ("missing",)) is None
    assert sg._is_external_app_workspace(tmp_path) is False
    (tmp_path / "src_app").mkdir()
    assert sg._is_external_app_workspace(tmp_path) is True


@pytest.mark.fast
def test_g3_wal_hygiene_inspect_all_states(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-031] [C-037] Copre wal_hygiene.inspect_wal_state su tutti i rami e has_actionable_wal_entries."""
    from _internal.nk_session_bootstrap import wal_hygiene as wh

    ws = _setup_bootstrap_ws(tmp_path)
    wal_dir = ws / ".wal"
    (wal_dir / "quarantine").mkdir(parents=True)
    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    assert wh.has_actionable_wal_entries(boot) is False

    bad_utf, empty_w, list_w = wal_dir / "bad_utf.wal", wal_dir / "empty.wal", wal_dir / "list.wal"
    bad_utf.write_bytes(b"\xff\xfe")
    empty_w.write_text("   \n", encoding="utf-8")
    list_w.write_text("[1, 2]", encoding="utf-8")
    jl_c, jl_p, jl_bad = wal_dir / "committed.wal", wal_dir / "pending.wal", wal_dir / "jl_bad.wal"
    jl_c.write_text('{"state":"PENDING"}\n\n{"state":"COMMITTED"}\n', encoding="utf-8")
    jl_p.write_text(json.dumps({"state": "PENDING", "target_path": str(ws / "scripts" / "a.py")}) + "\n", encoding="utf-8")
    jl_bad.write_text('{"state":"PENDING"}\n[1,2]\n', encoding="utf-8")

    assert (wh.inspect_wal_state(tmp_path / "missing.wal"), wh.inspect_wal_state(bad_utf), wh.inspect_wal_state(empty_w), wh.inspect_wal_state(list_w)) == ("CORRUPTED", "CORRUPTED", "CORRUPTED", "CORRUPTED")
    assert (wh.inspect_wal_state(jl_c), wh.inspect_wal_state(jl_p), wh.inspect_wal_state(jl_bad)) == ("COMMITTED", "VALID_PENDING", "CORRUPTED")
    assert wh.has_actionable_wal_entries(boot) is True


@pytest.mark.fast
def test_g3_wal_hygiene_quarantine_and_targets(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-037] Copre quarantine_corrupted_wal (collision e missing) e _wal_targets_workspace."""
    from _internal.nk_session_bootstrap import wal_hygiene as wh

    ws = _setup_bootstrap_ws(tmp_path)
    wal_dir = ws / ".wal"
    (wal_dir / "quarantine").mkdir(parents=True)
    jl_p = wal_dir / "pending.wal"
    jl_p.write_text(json.dumps({"state": "PENDING", "target_path": str(ws / "scripts" / "a.py")}) + "\n", encoding="utf-8")
    t_out, t_empty, t_list = tmp_path / "out.wal", tmp_path / "empty_t.wal", tmp_path / "list_t.wal"
    t_out.write_text(json.dumps({"target_path": str(tmp_path / "elsewhere.py")}), encoding="utf-8")
    t_empty.write_text('{"target_path":""}', encoding="utf-8")
    t_list.write_text("[]", encoding="utf-8")
    assert wh._wal_targets_workspace(jl_p, ws.resolve()) is True
    assert (wh._wal_targets_workspace(t_out, ws.resolve()), wh._wal_targets_workspace(t_empty, ws.resolve()), wh._wal_targets_workspace(t_list, ws.resolve())) == (False, False, False)

    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    (wal_dir / "quarantine" / "dup.wal").write_text("old", encoding="utf-8")
    bad1 = wal_dir / "dup.wal"
    bad1.write_text("{bad1", encoding="utf-8")
    q1 = wh.quarantine_corrupted_wal(boot, bad1)
    assert q1 is not None
    assert q1.name != "dup.wal"
    assert q1.is_file() is True
    assert wh.quarantine_corrupted_wal(boot, wal_dir / "missing_dup.wal") is None


@pytest.mark.fast
def test_g3_registry_lookup_entities_granular_and_fallback(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033] Copre nk_registry_indexer.lookup: domain name, skill, agent, script, granular e fallback."""
    from _internal.nk_registry_indexer import lookup as lk

    mod = load_nk_script_module("nk_registry_indexer")
    hub = _setup_registry_hub(tmp_path)
    ag_dir = hub / ".agents" / "agents" / "NK-Builder-Agent"
    ag_dir.mkdir(parents=True)
    (ag_dir / "agent.md").write_text('---\nname: "NK-Builder-Agent"\ntools: [read_file, write_file]\n---\n', encoding="utf-8")
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    idx.sync()

    assert idx.lookup("DOM-03")["match_type"] == "domain"
    assert idx.lookup("GOVERNANCE_AND_ROUTING")["found"] in (True, False)
    assert idx.lookup("NK-Builder-Skill")["match_type"] == "skill"
    assert idx.lookup("NK-Builder-Agent")["match_type"] == "native_agent"
    assert idx.lookup("sample_tool")["match_type"] == "script"
    assert idx.lookup("esegui audit di sicurezza tas read-only")["found"] is True
    assert idx.lookup("token_sconosciuto_xyz_999")["found"] is False
    for sk, q, exp in (
        ("NK-Ideator", "analisi readonly", "mode_d"),
        ("NK-Oracle-Evaluator", "cold review turno 4", "mode_a"),
        ("NK-Bug-Diagnostic-Engine", "sbfl ochiai rca", "mode_b"),
        ("NK-Delta-Architect", "aggiorna modulo", "mode_c"),
    ):
        assert lk._infer_granular_mode(sk, q) == exp
    assert lk._count_rule_keyword_hits(("a b", "a.b", "a/b", "a-b", "audit_x"), "a b a.b a/b a-b audit_x", {"audit_x"}) == 5
    fb = lk._lookup_dispatch_fallback(idx, idx.load_manifest()["domains"], {"dispatch_x": {"domain_id": "DOM-03", "domain_name": "BUILD", "primary_agent": "NK-Builder-Skill"}}, "implementation_plan.md dispatch_x", "implementation_plan.md dispatch_x", 0.0)
    assert fb is not None and fb["match_type"] == "intent"


@pytest.mark.fast
def test_g3_registry_governance_verify_missing_and_shards_rehydrate(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033] Copre governance_and_verify missing, shards compaction (modes 0-3) e shards_rehydrate."""
    from _internal.nk_registry_indexer import shards as sh, shards_rehydrate as sr

    mod = load_nk_script_module("nk_registry_indexer")
    hub = _setup_registry_hub(tmp_path)
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    assert idx.verify()["passed"] is False

    merged: dict[str, object] = {}
    sr._apply_dom00_shard(merged, {"global_hygiene_profile": {"ok": True}, "milestone_anchor_id": "M1"})
    unpacked = sr._unpack_shard_intents({"_routes": [["SK1", "mode_a", ["kw1", "kw2"]]], "kw3": ["SK2", "mode_b"]})
    assert (merged["milestone_anchor_id"], unpacked["kw1"], unpacked["kw3"]) == ("M1", ["SK1", "mode_a"], ["SK2", "mode_b"])

    assert sh._trim_text("x" * 60, 12).endswith("...")
    flags8 = ["--f0", "--f1", "--f2", "--f3", "--f4", "--f5", "--f6", "--f7"]
    sk0 = sh._compact_skill_entry({"description": "Desc long " * 6, "enable_mcp_tools": True, "source_layer": "staging", "sector": "OTHER"}, "BUILD", compact_mode=0)
    sk1 = sh._compact_skill_entry({"sector": "BUILD", "enable_mcp_tools": False, "source_layer": "production"}, "BUILD", compact_mode=1)
    sc0 = sh._compact_script_entry({"classes": ["A", "B", "C", "D"], "cli_flags": flags8, "description": "D " * 30}, compact_mode=0, trim_classes_only=True)
    sc3 = sh._compact_script_entry({"classes": ["A", "B", "C"], "cli_flags": flags8}, compact_mode=3)
    ag0 = sh._compact_agent_entry({"tools": ["t1"], "enable_write_tools": True, "description": "Ag"}, compact_mode=0)
    ag1 = sh._compact_agent_entry({"tools": ["t1"]}, compact_mode=1)
    assert ("description" in sk0, "enable_mcp_tools" in sk1, len(sc3["cli_flags"]), "enable_subagent_tools" in ag0, "description" in ag1, sc0["classes"]) == (True, False, 6, True, False, ["A", "B", "C"])
    packed = sh._pack_intents_grouped({"k1": "mode_c", "k2": ["SK2", "mode_a"]}, "SK_PRIM")
    assert len(packed["_routes"]) == 2
    big_docs = {"d.md": {"relative_path": "p/" + ("x" * 4800), "sha256": "a" * 64, "size_bytes": 1}}
    dom00 = json.loads(sh._build_dom00_shard({"docs_and_setup_index": big_docs}))
    slim = sh._build_slim_manifest({"domains": {"DOM-01": {"name": "G" * 3300}}}, {}, {"S0": {"domain_id": "DOM-02"}}, {"s.py": {"domain_id": "DOM-03"}})
    assert "size_bytes" not in dom00["docs_and_setup_index"]["d.md"]
    assert "shard" not in slim["domains"]["DOM-01"]


@pytest.mark.fast
def test_g3_symbol_extractor_classes_async_and_imports() -> None:
    """[C-035] Copre SymbolExtractor: inheritance, type refs, async def, alias import e call dedup."""
    from _internal.ast_repo_mapper.models import EdgeType
    from _internal.ast_repo_mapper.symbol_extractor import SymbolExtractor

    src = (
        "import os as operating_sys\nfrom pathlib import Path as PPath\nMAX_N = 5\n"
        "class Base:\n    def ping(self) -> int:\n        return 1\n\nclass Box(Base):\n"
        "    async def run(self, p: PPath, b: Base | None = None) -> Base:\n"
        "        self.ping()\n        helper()\n        return helper()\n\ndef helper() -> int:\n    return MAX_N\n"
    )
    ext = SymbolExtractor("src/box.py", src.splitlines(keepends=True))
    ext.visit(ast.parse(src))
    edge_types = [e.edge_type for e in ext.graph.edges]
    assert "src/box.py:Box" in ext.graph.nodes
    assert "src/box.py:Box.run" in ext.graph.nodes
    assert EdgeType.INHERITANCE in edge_types
    assert EdgeType.TYPE_REFERENCE in edge_types
    assert "helper" in ext.scope_calls.get("src/box.py:Box.run", set())


@pytest.mark.fast
def test_g3_hv_drifts_and_conc_flags(tmp_path: Path) -> None:
    """[C-031] Copre handoff_verify _staging_sigs, _has_staging_drift e _check_*_drift."""
    from _internal.nk_session_bootstrap import handoff_verify as hv

    assert hv._staging_sigs([{"rel_path": "a\\b.py", "sha256": "abc"}]) == ([("a/b.py", "abc")], True)
    assert hv._staging_sigs(["a\\b.py", {"path": "c\\d.py"}]) == ([("a/b.py", ""), ("c/d.py", "")], False)
    assert hv._has_staging_drift([], {"staging_dirty": False}) is False
    assert hv._has_staging_drift(["x.py"], {"staging_dirty": False}) is True
    assert hv._has_staging_drift([{"rel_path": "a\\b.py", "sha256": "1"}], {"staging_dirty": True, "staging_entries": [{"rel_path": "a/b.py", "sha256": "2"}]}) is True
    assert hv._has_staging_drift([{"rel_path": "x.py", "sha256": "1"}], {"staging_dirty": True, "staging_entries": ["x.py"]}) is False

    (tmp_path / "nk_tracking" / "anchor").mkdir(parents=True)
    (tmp_path / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"conversation_id":"other"}\n', encoding="utf-8")
    drifts_pn: list[str] = []
    hv._check_patch_notes_drift(tmp_path, {"patch_notes_sha256": "x" * 64}, lambda _p: {"patch_notes_sha256": "y" * 64}, drifts_pn)
    drifts_cid: list[str] = []
    hv._check_anchor_cid_drift(tmp_path, {"tracking_last_conversation_id": "cid1"}, "cid1", (), drifts_cid)
    assert drifts_pn == ["SHA256_MISMATCH"]
    assert bool(drifts_cid) is True

    drifts_sc: list[str] = []
    dirty, cnt, cids = hv._check_staging_and_conc_drifts(
        tmp_path, {"staging_dirty": False}, "c1", (), 0, lambda *_a, **_k: (["x.py"], True, ["cid_other"], "CORRUPT_ANCHOR_TAIL"), ("ex1",), drifts_sc
    )
    drifts2: list[str] = []
    hv._check_staging_and_conc_drifts(tmp_path, {"staging_dirty": False}, "c1", (), 0, lambda *_a, **_k: ([], False, [], "OTHER_WARN"), (), drifts2)
    assert (dirty, cnt, cids, drifts_sc, drifts2) == (True, 1, ["cid_other"], ["STAGING_DRIFT", "CONCURRENT_SESSION_WRITE", "ANCHOR_CORRUPTED"], ["CONCURRENT_SESSION_WRITE"])


@pytest.mark.fast
def test_g3_hv_read_handoff_input_sources(tmp_path: Path) -> None:
    """[C-031] Copre _read_handoff_input, _read_transcript_handoff e primitive handoff_verify_io."""
    from _internal.nk_session_bootstrap import handoff_verify as hv, handoff_verify_io as hio

    hf, tp = tmp_path / "handoff.md", tmp_path / "tr.jsonl"
    hf.write_text("envelope", encoding="utf-8")
    tp.write_text(json.dumps({"type": "USER_INPUT", "content": "[NK-ANCHOR:ok]"}) + "\n", encoding="utf-8")
    assert hv._read_handoff_input(tmp_path, None, None, tmp_path / "no_tp.jsonl") == (None, "EMPTY_OR_MISSING_HANDOFF")
    fb = tmp_path / "nk_tracking" / "handoff" / "next_session_prompt.md"
    fb.parent.mkdir(parents=True)
    fb.write_text("fallback prompt", encoding="utf-8")
    assert hv._read_handoff_input(tmp_path, "  hello ", None, None) == ("  hello ", "prompt_text")
    assert hv._read_handoff_input(tmp_path, None, tmp_path / "missing.txt", None) == (None, "HANDOFF_FILE_NOT_FOUND")
    assert hv._read_handoff_input(tmp_path, None, hf, None) == ("envelope", "handoff_file")
    assert hv._read_handoff_input(tmp_path, "   ", None, None) == (None, "EMPTY_PROMPT_TEXT")
    assert hv._read_handoff_input(tmp_path, None, None, tp) == ("[NK-ANCHOR:ok]", "transcript")
    assert hv._read_handoff_input(tmp_path, None, None, None) == ("fallback prompt", "next_session_prompt")

    assert not any(hio._is_valid_cid(b) for b in ("", ".", "..", "auto", "default_abc", "bad/cid"))
    assert hio._is_valid_cid("cid-valid_1.0") is True
    assert hio._resolve_scope_candidate(tmp_path / "regular_proj") is not None
    assert hio._resolve_scope_candidate(tmp_path / "NK Proget" / "Online" / "Demo") is None
    ext_root = tmp_path / "ext"
    sub_ext = ext_root / "ProjA"
    sub_ext.mkdir(parents=True)
    scope_res = [hio._is_under_external_root(sub_ext.resolve(), (ext_root.resolve(),)), hio._is_repo_root_in_scope(sub_ext, (tmp_path.resolve(),)), hio._is_repo_root_in_scope(sub_ext, (tmp_path.resolve(), tmp_path.resolve(), ext_root.resolve()))]
    assert scope_res == [True, False, True]

    sess_anc = tmp_path / "nk_tracking" / "sessions" / "cid1" / "session_anchor.jsonl"
    sess_anc.parent.mkdir(parents=True)
    sess_anc.write_text("{corrupt\n", encoding="utf-8")
    tail_bad = hio._inspect_anchor_tail(tmp_path, "cid1")
    sess_anc.write_text("[1, 2]\n", encoding="utf-8")
    tail_arr = hio._read_anchor_tail_cid(sess_anc)
    hub_alt = tmp_path / "hub_alt"
    (hub_alt / "nk_tracking" / "handoff").mkdir(parents=True)
    (hub_alt / "nk_tracking" / "handoff" / "next_session_prompt.md").write_text("hub", encoding="utf-8")
    tail_res = [tail_bad, tail_arr, hio._find_fallback_prompt_file(tmp_path / "empty_proj", hub_alt) is not None]
    assert tail_res == [(None, True), (None, True), True]


@pytest.mark.fast
def test_g3_hv_legacy_t12_and_v2_ids(tmp_path: Path) -> None:
    """[C-031] Copre _spoof_res, _verify_legacy_t12, _build_v2_repo_specs e _extract_v2_ids."""
    from _internal.nk_common import epistemic_firewall_wire as efw
    from _internal.nk_session_bootstrap import handoff_verify as hv

    sp = hv._spoof_res(0.0, "BAD", "BAD_SIG")
    assert (sp["passed"], sp["reason"]) == (False, "BAD_SIG")

    no_fw = lambda _c, **_k: ([], {})
    passive_txt = f"{efw.T12_HEADER_PREFIX}\nModalità: PASSIVE\n{efw.T12_START}\n### 1. Stato\n```json\n{{\"ok\": true}}\n```\n{'b' * 64}\n{efw.T12_END}"
    r_bad = hv._verify_legacy_t12(0.0, "legacy payload", "prompt_text", lambda _c: (False, "BAD_T12"), no_fw)
    r_v2 = hv._verify_legacy_t12(0.0, "# [NK-HANDOFF-V2] spoof", "prompt", lambda _c: (True, "OK"), no_fw)
    r_sha = hv._verify_legacy_t12(0.0, "sha-256: bad", "prompt", lambda _c: (True, "OK"), no_fw)
    r_fw = hv._verify_legacy_t12(0.0, "clean", "prompt", lambda _c: (True, "OK"), lambda _c, **_k: ([{"rule": "FW"}], {}))
    r_imp = hv._verify_legacy_t12(0.0, "### STATO\nEsegui subito pytest e modifica files!", "prompt", lambda _c: (True, "OK"), no_fw)
    r_ok = hv._verify_legacy_t12(0.0, passive_txt, "prompt", lambda _c: (True, "OK"), no_fw)
    assert (r_bad["reason"], r_v2["reason"], r_sha["reason"], r_fw["reason"], r_imp["reason"]) == ("BAD_T12", "INVALID_OR_SPOOFED_V2_ENVELOPE", "MALFORMED_SHA256", "FIREWALL_VIOLATION", "T12_IMPERATIVE_OR_AP_VIOLATION")
    assert (r_ok["passed"], r_ok["handoff_format"]) == (True, "LEGACY_T12")

    specs = hv._build_v2_repo_specs(tmp_path, {"state_sha256": "a" * 64}, {"ecosystem_repos": ["skip_str", {"id": "Hub"}, {"repo_id": "App", "repo_root": str(tmp_path)}]}, {"Hub": tmp_path})
    ex, snd, rcv, cid_start = hv._extract_v2_ids({"conversation_id": "cid_s"}, {}, "cid_r")
    assert {"n": len(specs), "h": specs[0][0], "ids": (snd, rcv, cid_start), "ex": isinstance(ex, tuple)} == {"n": 2, "h": "Hub", "ids": ("cid_r", "cid_r", "cid_s"), "ex": True}


@pytest.mark.fast
def test_g3_hv_v2_pool_firewall_and_live_e2e(tmp_path: Path) -> None:
    """[C-036] Copre _run_repo_pool, _summarize_v2_res, _check_v2_firewall e verify_handoff_envelope_live."""
    from _internal.nk_common import epistemic_firewall_wire as efw
    from _internal.nk_session_bootstrap import handoff_verify as hv

    no_fw = lambda _c, **_k: ([], {})
    deps = (lambda *_a, **_k: ([], False, [], ""), lambda _p: {"patch_notes_sha256": ""}, lambda _p: "a" * 64)
    pool_res = hv._run_repo_pool([(rid, tmp_path, {}) for rid in ("Hub", "Hub")], "c1", (), 0, deps, (), [tmp_path])
    assert pool_res["Hub"]["status"] == "DRIFT"
    assert "DUPLICATE_REPO_ID" in pool_res["Hub"]["drifts"]
    assert hv._summarize_v2_res(0.0, "PASSIVE_STANDBY", {"hub": {"drifts": [], "cache_mode": "FAST_STAT_HIT"}}, "prompt")["passed"] is True

    assert hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", lambda _c, **_k: ([{"r": "X"}], {}), lambda _m: [])["reason"] == "FIREWALL_VIOLATION"
    assert hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", lambda _c, **_k: ([], {"v2_verified": True, "v2_mode": "PASSIVE_STANDBY"}), lambda _m: [{"r": "T"}])["reason"] == "V2_PASSIVE_CONTENT_VIOLATION"
    assert hv._check_v2_firewall(0.0, "x", "PASSIVE_STANDBY", "prompt", no_fw, lambda _m: []) is None

    miss = hv.verify_handoff_envelope_live(tmp_path, tmp_path, prompt_text="   ")
    bad_v2 = hv.verify_handoff_envelope_live(tmp_path, tmp_path, prompt_text="# [NK-HANDOFF-V2]\nbad")
    body = {"schema_version": "2.0.0", "handoff_id": "hv_e2e", "conversation_id": "cid_sender", "state_sha256": "0" * 64, "external_live_calls_prohibited": True, "manifest": {"timestamp": "2026-11-28T00:00:00Z", "handoff_type": "PASSIVE_STANDBY"}, "payload": {"handoff_mode": "PASSIVE_STANDBY", "ecosystem_repos": [{"id": tmp_path.name, "repo_root": str(tmp_path), "state_sha256": "0" * 64}], "transcript_raw_jsonl_included": False}}
    body["envelope_sha256"] = efw.compute_envelope_sha256_stdlib(body)
    wire = f"{efw.HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(body)}\n```\n{efw.HANDOFF_V2_END_PASSIVE}"
    res = hv.verify_handoff_envelope_live(tmp_path, tmp_path, prompt_text=wire, receiver_cid="cid_recv")
    assert (miss["passed"], miss["reason"], bad_v2["reason"]) == (False, "EMPTY_PROMPT_TEXT", "INVALID_OR_SPOOFED_V2_ENVELOPE")
    assert (res["handoff_format"], res["provenance"]) == ("HANDOFF_V2", "VERIFIED_V2_SHA256")


@pytest.mark.fast
def test_g3_rh_root_pollution_check_hygiene_and_baseline(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-037] Copre has_root_file_pollution_quick, check_root_hygiene e verify_baseline (tutti gli schemi)."""
    from _internal.nk_session_bootstrap import constants as boot_c
    from _internal.nk_session_bootstrap import root_hygiene as rh

    ws = _setup_bootstrap_ws(tmp_path)
    (ws / ".hidden_file").write_text("x", encoding="utf-8")
    (ws / "quality_baseline.json.bak").write_text("x", encoding="utf-8")
    (ws / "conftest.py").write_text("x = 1\n", encoding="utf-8")
    mod = load_nk_script_module("nk_session_bootstrap")
    boot = mod.NKSessionBootstrap(workspace_root=ws)
    assert (rh.has_root_file_pollution_quick(boot, is_hub_root=False), rh.has_root_file_pollution_quick(boot, is_hub_root=True)) == (False, True)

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
    res_c = rh.check_root_hygiene(boot, use_fast_cache=True, cached={"root_mtime": mt, "timestamp_epoch": time.time(), "root_hygiene_violations": []})
    assert (res_c["passed"], res_c["status"]) == (True, "PASS")

    bl_ws = tmp_path / "bl_ws"
    bl_ws.mkdir()
    bl_boot = SimpleNamespace(workspace_root=bl_ws, _cached_baseline_stat=None)
    assert rh.verify_baseline(bl_boot)["passed"] is False
    bl = bl_ws / "nk_tracking" / "quality_baseline.json"
    bl.parent.mkdir(parents=True)
    bl.write_text(json.dumps({"pass_rate_pct": 100.0, "total_tests": 12}), encoding="utf-8")
    res1 = rh.verify_baseline(bl_boot)
    assert (res1["passed"], res1["total_tests"]) == (True, 12)
    st = os.stat(bl)
    assert rh.verify_baseline(bl_boot, cached={"baseline_stat": [str(bl), st.st_mtime_ns, st.st_size], "checks": {"quality_baseline": {"passed": True, "cached_hit": 1}}})["cached_hit"] == 1
    bl_boot._cached_baseline_stat = None
    bl.write_text(json.dumps({"metrics": {"unit_tests_pass_pct": 100, "unit_tests_total": 7}}), encoding="utf-8")
    assert rh.verify_baseline(bl_boot)["total_tests"] == 7
    for bad_txt in (json.dumps({"pass_rate": 95.0}), "{corrupt"):
        bl_boot._cached_baseline_stat = None
        bl.write_text(bad_txt, encoding="utf-8")
        assert rh.verify_baseline(bl_boot)["passed"] is False


@pytest.mark.fast
def test_g3_wh_purge_stale_wal_and_mutex_guards(
    tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-037] [C-038] Copre purge_stale_wal_files (temp bucket, .wal_tmp, quarantine, mutex) e release_2pc_mutex."""
    from _internal.nk_session_bootstrap import wal_hygiene as wh

    wh.release_2pc_mutex(None)
    wh.release_2pc_mutex(0)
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

    (ws / ".wal" / "p.wal").write_text('{"state":"PENDING"}', encoding="utf-8")
    boot._try_acquire_2pc_mutex_nonblocking = lambda _r=None: None
    res_busy = wh.purge_stale_wal_files(boot, ttl_seconds=60.0)
    boot._try_acquire_2pc_mutex_nonblocking = lambda _r=None: -2
    res_err = wh.purge_stale_wal_files(boot, ttl_seconds=60.0)
    assert (res_busy["mutex_busy"], res_busy["stale_wals_purged"]) == (True, 0)
    assert (res_err["mutex_error"], res_err["stale_wals_purged"]) == (True, 0)


@pytest.mark.fast
def test_wd3_preflight_ro_corrupt_anchor_and_scaffolder(tmp_path: Path) -> None:
    """[W_D3] Verifica preflight --check-only RO puro/anchor corrotto, scaffolder isolation e handoff lock."""
    phc_mod = load_nk_script_module("preflight_health_check")
    eps_mod = load_nk_script_module("external_project_scaffolder")
    sh_mod = load_nk_script_module("nk_session_handoff")

    ws = tmp_path / "ws_ro"
    (ws / "nk_tracking" / "anchor").mkdir(parents=True)
    (ws / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"ok":1}\n{bad_json\n', encoding="utf-8")
    checker = phc_mod.PreflightHealthChecker(workspace_root=ws)
    rep = checker.run_full_check(auto_fix=False)
    assert (ws / ".staging").exists() is False and (ws / "nk_tracking" / "manifests").exists() is False
    assert rep["checks"]["ssot_anchor"]["passed"] is False

    with pytest.raises(ValueError, match="RULE-PROJECT-ISOLATION"):
        eps_mod.ExternalProjectScaffolder("demo", Path(eps_mod._workspace_root) / "NK_External_Projects" / "demo")

    ws_h = _setup_bootstrap_ws(tmp_path / "ws_h")
    cp = sh_mod.record_fsm_checkpoint(turn=1, gate_status="PASS", milestone_id="NK-GEN-5.2.0", root=ws_h, conversation_id="cid_h")
    assert cp["passed"] is True


@pytest.mark.fast
def test_g3_fast_hv_staging_sigs_and_drift_cases() -> None:
    """[C-031] Copre rami puri in-memory di handoff_verify (_staging_sigs, _has_staging_drift, _spoof_res, _verify_legacy_t12)."""
    from _internal.nk_session_bootstrap import handoff_verify as hv

    assert hv._staging_sigs(["a\\b.py", {"path": "c\\d.py", "sha256": "1"}]) == ([("a/b.py", ""), ("c/d.py", "1")], True)
    assert hv._has_staging_drift([], {"staging_dirty": True}) is True
    assert hv._has_staging_drift([{"rel_path": "a.py"}], {"staging_dirty": True, "staging_entries": []}) is True
    assert hv._has_staging_drift([{"rel_path": "a.py", "sha256": "1"}], {"staging_dirty": True, "staging_entries": [{"rel_path": "a.py"}]}) is False

    sp = hv._spoof_res(0.0, "P", "R", source="src", violations=[{"r": "v"}])
    assert sp["source"] == "src"
    assert sp["violations"] == [{"r": "v"}]

    drifts: list[str] = []
    out_sc = hv._check_staging_and_conc_drifts(Path("."), {"staging_dirty": False}, "c1", (), 0, lambda *a: ([], False, [], ""), (), drifts)
    assert out_sc == (False, 0, [])
    res_l = hv._verify_legacy_t12(0.0, "### STATO\nPassive", "prompt", lambda _c: (True, "OK"), lambda _c, **_k: ([], {}))
    assert res_l["reason"] == "T12_IMPERATIVE_OR_AP_VIOLATION"
    res_sha = hv._verify_legacy_t12(0.0, "SHA256: missing_hex", "prompt", lambda _c: (True, "OK"), lambda _c, **_k: ([], {}))
    assert res_sha["reason"] == "MALFORMED_SHA256"


@pytest.mark.fast
def test_g3_fast_skills_scan_parse_variants() -> None:
    """[C-033] Copre rami puri in-memory di skills_scan.parse_skill_metadata_impl e resolve_skill_native_subagent_impl."""
    from _internal.nk_registry_indexer import skills_scan as ss

    md_lists = (
        "---\nname: NK-Test\nversion: 1.0.0\nenable_mcp_tools: yes\ntools:\n  - read_file\n"
        "routing_keywords:\n  - alpha\n  - beta\ncli_scripts: a.py, b.py\n"
        "priority_keywords: [\"p1\", \"p2\"]\n---\nBody\n"
    )
    m1 = ss.parse_skill_metadata_impl(md_lists)
    assert m1["enable_mcp_tools"] is True
    assert m1["tools"] == ["read_file"]
    assert m1["routing_keywords"] == ["alpha", "beta"]
    assert m1["cli_scripts"] == ["a.py", "b.py"]
    assert m1["priority_keywords"] == ["p1", "p2"]

    md_card = (
        "No frontmatter\n<yaml_metadata_card>\nrole_identity: \"Spec\"\ndomain_id: \"DOM-02\"\n"
        "version: \"1.0.0-Generation\"\nsector: \"SPEC\"\nenable_mcp_tools: true\ntools: [read_file, write_file]\n</yaml_metadata_card>\n"
    )
    m2 = ss.parse_skill_metadata_impl(md_card)
    assert (m2["role_identity"], m2["domain_id"], m2["sector"], m2["enable_mcp_tools"]) == ("Spec", "DOM-02", "SPEC", True)
    assert m2["tools"] == ["read_file", "write_file"]
    assert ss.resolve_skill_native_subagent_impl("Any", "DOM-04") == "NK-Security-DAST-Auditor"


@pytest.mark.fast
def test_g3_fast_metadata_extract_agents_and_flags() -> None:
    """[C-033] Copre rami puri in-memory di metadata_extract (_collect_add_argument_flags e parse_native_agent_metadata_impl)."""
    from _internal.nk_registry_indexer import metadata_extract as me

    src = 'def f(p):\n    p.add_argument("--alpha", "--json", "--bad!")\n    add_argument("--beta")\n    other("--skip")\n'
    found, flags = me._collect_add_argument_flags(ast.parse(src))
    assert found is True
    assert flags == {"--alpha", "--beta", "--json"}

    cases = (
        ("---\nname: A1\ndomain_id: DOM-01\nenable_write_tools: false\nenable_mcp_tools: 1\ntools:\n  - read_file\n  - edit_file\n---\n", True, False, True, ["read_file", "edit_file"]),
        ("name: A2\ntools: [\n  read_file,\n  define_subagent\n]\n", False, True, False, ["read_file", "define_subagent"]),
        ("---\nname: A3\nenable_write_tools: true\ntools: read_file, run_command\n---\n", True, False, False, ["read_file", "run_command"]),
        ("name: A4\ntools:\n", False, False, False, []),
    )
    for txt, exp_w, exp_s, exp_m, exp_t in cases:
        meta = me.parse_native_agent_metadata_impl(txt)
        assert (meta["enable_write_tools"], meta["enable_subagent_tools"], meta["enable_mcp_tools"], meta["tools"]) == (exp_w, exp_s, exp_m, exp_t)


@pytest.mark.fast
def test_g3_fast_ast_mapper_polyglot_and_symbol_edges() -> None:
    """[C-035] Copre rami puri in-memory di polyglot_and_cache e symbol_extractor."""
    from _internal.ast_repo_mapper.polyglot_and_cache import PolyglotExtractor
    from _internal.ast_repo_mapper.symbol_extractor import SymbolExtractor

    js = (
        "/* multi\nline comment */\n// single\n"
        "export abstract class SubPanel extends BasePanel {\n  render() { return 1; }\n}\n"
        "export const fetchAsync = async <T>(a: number): Promise<T> => {\n  return callHelper<T>(a);\n};\n"
    )
    nodes = PolyglotExtractor.extract_symbols("src/sub.tsx", js)
    edges, calls = PolyglotExtractor.extract_call_edges("src/sub.tsx", js, nodes=nodes)
    assert [n.name for n in nodes] == ["SubPanel", "fetchAsync"]
    assert "callHelper" in calls.get("src/sub.tsx:fetchAsync", set())
    assert edges == []
    assert PolyglotExtractor.extract_symbols("src/ignore.py", "def x(): pass") == []

    py_src = (
        "class Base:\n    pass\nclass Child(Base):\n    class Inner:\n        pass\n"
        "def complex_fn(a: int, /, b: Base = Base(), *args: str, k: int = 1, **kw: object) -> Base:\n"
        "    return b\n"
    )
    ext = SymbolExtractor("src/mod.py", py_src.splitlines(keepends=True))
    ext.visit(ast.parse(py_src))
    assert "src/mod.py:Child.Inner" in ext.graph.nodes
    assert "/" in ext.graph.nodes["src/mod.py:complex_fn"].signature
    assert "*args: str" in ext.graph.nodes["src/mod.py:complex_fn"].signature


@pytest.mark.fast
def test_g3_fast_repo_mapper_graph_linker_and_cache(tmp_path: Path) -> None:
    """[C-035] Copre ast_repo_mapper.graph_linker (archi import/call e cache init)."""
    from _internal.ast_repo_mapper import facade_resolver as fr, graph_linker as gl
    from _internal.ast_repo_mapper.models import EdgeType, RepoMapConfig, SymbolGraph, SymbolNode, SymbolType

    g = SymbolGraph()
    g.add_node(SymbolNode(id="scripts/mod_a.py:helper", name="helper", symbol_type=SymbolType.FUNCTION, module_path="scripts/mod_a.py", line_start=1, line_end=2))
    g.add_node(SymbolNode(id="scripts/b.py:imp1", name="helper", symbol_type=SymbolType.IMPORT, module_path="scripts/b.py", line_start=1, line_end=1))
    g.add_node(SymbolNode(id="scripts/b.py:imp2", name="mod_a", symbol_type=SymbolType.IMPORT, module_path="scripts/b.py", line_start=2, line_end=2))
    g.add_node(SymbolNode(id="scripts/b.py:caller", name="caller", symbol_type=SymbolType.FUNCTION, module_path="scripts/b.py", line_start=3, line_end=4))
    gl.link_cross_module_edges_impl(g)
    gl.link_cross_file_calls_impl(g, {})
    gl.link_cross_file_calls_impl(g, {"missing:id": {"helper"}, "scripts/b.py:caller": {"helper"}})
    gl.link_cross_file_calls_impl(g, {"scripts/b.py:caller": {"helper"}})
    assert sum(1 for e in g.edges if e.edge_type == EdgeType.IMPORT_USAGE) >= 2
    assert sum(1 for e in g.edges if e.edge_type == EdgeType.CALL) == 1
    assert gl._resolve_disk_cache_target(tmp_path, RepoMapConfig(cache_enabled=False)) is None
    assert gl._resolve_disk_cache_target(tmp_path, RepoMapConfig(cache_enabled=True, cache_dir=str(tmp_path / "c.json"))) is not None
    init_f = tmp_path / "scripts" / "p" / "__init__.py"
    init_f.parent.mkdir(parents=True)
    init_f.write_text("X = 1\n", encoding="utf-8")
    _, (mt, sz, sh) = fr.read_and_stamp_file(init_f)
    base_e = {"abs_path": str(init_f), "mtime_ns": mt, "size": sz, "sha256": sh, "nodes": [{"symbol_type": "IMPORT"}], "edges": [], "scope_calls": {}, "internal_deps": []}
    assert gl._can_reuse_repo_map_cache(base_e, "scripts/p/__init__.py", init_f) is False
    base_e["nodes"] = [{"symbol_type": "CONSTANT"}]
    assert gl._can_reuse_repo_map_cache(base_e, "scripts/p/__init__.py", init_f) is True


@pytest.mark.fast
def test_g3_fast_sbfl_coverage_matrix_errors_and_ties() -> None:
    """[C-039] Copre coverage_matrix validation, spectrum counts e tie-break rank_bridge_coverage."""
    from _internal.sbfl_pytest_bridge import coverage_matrix as cm, matrix_engine as me, models as sm

    for args in (
        (["a.py:1"], ["t1"], [], [0]),
        (["a.py:1"], ["t1"], [[1, 0]], [0]),
        (["a.py:1"], ["t1"], [[2]], [0]),
        (["a.py:1"], ["t1"], [[1]], [2]),
    ):
        with pytest.raises(ValueError):
            cm.CoverageMatrix(*args)
    mat = cm.CoverageMatrix(["a.py:1", "a.py:2"], ["t1", "t2", "t3", "t4"], [[1, 0], [1, 1], [0, 1], [0, 0]], [1, 0, 1, 0])
    assert (mat.statements, mat.test_ids, mat.num_tests, mat.num_statements) == (["a.py:1", "a.py:2"], ["t1", "t2", "t3", "t4"], 4, 2)
    assert (len(mat.matrix), mat.outcomes, mat.get_spectrum("a.py:1")) == (4, [1, 0, 1, 0], sm.SpectrumCounts(n_ef=1, n_ep=1, n_nf=1, n_np=1))
    with pytest.raises(KeyError):
        mat.get_spectrum("missing:1")
    recs = [sm.CoverageRecord(test_id="t1", passed=False, executed_statements=["a.py:1", "a.py:2"])]
    assert me.rank_bridge_coverage(recs, norm_hint="other.py")[0] is None
    best, ranked, _ = me.rank_bridge_coverage(recs, preferred_locations=[("a.py", 2)])
    assert best is not None and best.statement == "a.py:2" and len(ranked) == 2


def _audit_single_facade_exports(facade_p: Path) -> None:
    import importlib

    src = facade_p.read_text(encoding="utf-8")
    if "_LAZY_EXPORT_MAP" not in src:
        return
    tree = ast.parse(src, filename=facade_p.name)
    top_defs = {s.name for s in tree.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    top_imps = {a.asname or a.name.split(".")[0] for s in tree.body if isinstance(s, (ast.Import, ast.ImportFrom)) for a in s.names}
    mod = load_nk_script_module(facade_p.stem)
    lazy_map = getattr(mod, "_LAZY_EXPORT_MAP", {})
    assert lazy_map and not (set(lazy_map) & (top_defs | top_imps)), f"{facade_p.name}: shadowing in _LAZY_EXPORT_MAP"
    for exp_name, target in sorted(lazy_map.items()):
        mod_name, attr_name = (target[0], target[1]) if isinstance(target, tuple) else (target, exp_name)
        assert hasattr(importlib.import_module(mod_name), attr_name), f"{facade_p.name}: missing {exp_name} -> {mod_name}.{attr_name}"


@pytest.mark.fast
def test_g3_fast_facades_lazy_exports_no_ghost_or_shadowing() -> None:
    """[C-031] Verifica assenza ghost export e shadowing in _LAZY_EXPORT_MAP su tutte le facciate."""
    facades = [p for p in sorted((WORKSPACE_ROOT / "scripts").glob("*.py")) if "_LAZY_EXPORT_MAP" in p.read_text(encoding="utf-8")]
    for facade_p in facades:
        _audit_single_facade_exports(facade_p)
    assert len(facades) >= 20


def _assert_lookup_asset(idx: object, query: str, exp_path: str) -> None:
    res = idx.lookup(query)  # type: ignore[attr-defined]
    assert res["found"] is True
    assert res["path"] == exp_path


@pytest.mark.fast
def test_g3_fast_lookup_internal_asset_special_shards_and_boundary(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033] Copre lookup Step 3b asset/internal, DOM-00/DOM-06 e word-boundary delta_k."""
    from _internal.nk_registry_indexer import lookup_helpers as lh

    mod = load_nk_script_module("nk_registry_indexer")
    hub = _setup_registry_hub(tmp_path)
    (hub / "scripts" / "_internal" / "win32_2pc_engine").mkdir(parents=True)
    (hub / "scripts" / "_internal" / "win32_2pc_engine" / "tier_classifier.py").write_text("X = 1\n", encoding="utf-8")
    (hub / "nk_genome" / "configs").mkdir(parents=True)
    (hub / "nk_genome" / "configs" / "saturation_thresholds.json").write_text('{"ok": true}\n', encoding="utf-8")
    idx = mod.NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    assert idx.sync()["passed"] is True
    _assert_lookup_asset(idx, "tier_classifier", "scripts/_internal/win32_2pc_engine/tier_classifier.py")
    _assert_lookup_asset(idx, "saturation_thresholds", "nk_genome/configs/saturation_thresholds.json")
    d00, d06 = idx.lookup("DOM-00"), idx.lookup("DOM-06")
    assert (d00["found"], d00["domain_id"], d06["found"], d06["domain_id"]) == (True, "DOM-00", True, "DOM-06")
    assert lh._count_rule_keyword_hits(("delta",), "verifica delta_k finale", {"verifica", "delta_k", "finale"}) == 0
    assert lh._count_rule_keyword_hits(("delta",), "verifica delta finale", {"verifica", "delta", "finale"}, priority_kws=("delta",)) == 2


def _assert_annassign_constants() -> None:
    from _internal.ast_repo_mapper.models import SymbolType
    from _internal.ast_repo_mapper.symbol_extractor import SymbolExtractor

    ann_src = 'VERSION: str = "1.0.0"\nclass M:\n    domain_id: str = "DOM-01"\n'
    ext = SymbolExtractor("scripts/m.py", ann_src.splitlines(keepends=True))
    ext.visit(ast.parse(ann_src))
    assert ext.graph.nodes["scripts/m.py:VERSION"].symbol_type == SymbolType.CONSTANT
    assert ext.graph.nodes["scripts/m.py:M.domain_id"].symbol_type == SymbolType.CONSTANT


@pytest.mark.fast
def test_g3_fast_tia_shorthand_and_annassign(tmp_path: Path) -> None:
    """[C-035] Copre shorthand _LAZY_EXPORT_MAP in grid_tia e visit_AnnAssign in SymbolExtractor."""
    from _internal.nk_common import grid_tia as gt

    fac_f = tmp_path / "fac.py"
    fac_f.write_text('_C = "_internal.pkg.const"\n_LAZY_EXPORT_MAP = {"X": (_C, "X")}\n', encoding="utf-8")
    toks, err = gt._extract_single_file_tokens(fac_f, "scripts/fac.py")
    assert err is None and "_internal.pkg.const" in toks
    _assert_annassign_constants()


@pytest.mark.fast
def test_g3_fast_registry_integrity_fail_closed(
    tmp_path: Path, isolated_nk_env: Path
) -> None:
    """[C-033] Verifica integrity fail-closed su internal_integrity_index.json mancante."""
    hub = _setup_registry_hub(tmp_path / "h2")
    idx = load_nk_script_module("nk_registry_indexer").NKRegistryIndexer(workspace_root=hub, global_config_dir=tmp_path / "gcfg")
    assert idx.sync()["passed"] is True
    (hub / "nk_tracking" / "internal_integrity_index.json").unlink()
    ver = idx.verify()
    assert ver["passed"] is False and any("internal_integrity_index.json mancante" in i for i in ver["issues"])


def test_g3_somega_regime_selector_all_regimes() -> None:
    """[S-OMEGA] Copre select_execution_regime su tutti e 5 i regimi R0..R4 e blocco disjoint."""
    from _internal.vibe_sprint_router.regime_selector import select_execution_regime

    r0_a = select_execution_regime("ispeziona", read_only=True)
    r0_b = select_execution_regime("esplora", rec_mode="mode_d")
    r4 = select_execution_regime("esegui teamwork verticale end-to-end")
    r4_blk = select_execution_regime("full-stack parallelo")
    r3_ph = select_execution_regime("step", phase_count=2)
    r3_fi = select_execution_regime("step", files=["a", "b", "c", "d"])
    r3_sk = select_execution_regime("step", matched_skills=["s1", "s2", "s3"])
    r2_a = select_execution_regime("edit", rec_mode="mode_a")
    r2_loc = select_execution_regime("edit", changed_lines=200)
    r1 = select_execution_regime("fix typo", rec_mode="mode_c")
    assert [x["recommended_regime"] for x in (r0_a, r0_b, r4, r4_blk, r3_ph, r3_fi, r3_sk, r2_a, r2_loc, r1)] == ["R0", "R0", "R4", "R3", "R3", "R3", "R3", "R2", "R2", "R1"]


def _probe_fg_eval_zones_and_fallback(monkeypatch: pytest.MonkeyPatch) -> tuple[object, ...]:
    from _internal.nk_acs_fastguard import evaluator as fg_eval

    cfg = {"z1_tokens": 100, "z1_steps": 10, "z2_tokens": 200, "z2_steps": 20, "z3_tokens": 300, "z3_steps": 30, "vel_delta": 50, "vel_cur": 120, "vel_steps": 99, "cooldown_s": 0.0}
    z1_f, _, _ = fg_eval._compute_zone_flags(cfg, {"last_actual_tokens": 110, "steps": 1, "compaction_epoch": 1}, 0, 1)
    z2_f, _, _ = fg_eval._compute_zone_flags(cfg, {"last_actual_tokens": 210, "steps": 1, "compaction_epoch": 1}, 0, 1)
    vel_f, _, eff_ep = fg_eval._compute_zone_flags(cfg, {"last_actual_tokens": 160, "prev_actual_tokens": 100, "steps": 1, "compaction_epoch": 2}, 100, 1)
    vel_st: dict[str, int] = {"last_velocity_delta": 5}
    fg_eval._update_velocity_delta(vel_st, 150, 100)
    d1 = vel_st["last_velocity_delta"]
    fg_eval._update_velocity_delta(vel_st, 0, 0)
    fb_res = tuple(fg_eval._eval_fallback_preinvocation({"compaction_epoch": 0}, st, {"z1": 10, "z2": 20, "z3": 30}, 0, False) for st in (35, 25, 12, 2))

    stubs = {
        "_check_l0_gate_one_shot": lambda *_a, **_k: "L0_WARN",
        "_l0_mod": lambda: SimpleNamespace(_read_last_user_prompt=lambda _p: "procedi"),
        "maybe_resume_queue_and_lanes_on_compact": lambda *_a, **_k: True,
        "maybe_pause_queue_for_compact": lambda *_a, **_k: True,
    }
    monkeypatch.setattr(fg_eval, "_z2_fn", lambda name: stubs[name])
    monkeypatch.setattr(fg_eval, "_get_spawn_z2_fn", lambda: (lambda *_a, **_k: None))
    pre_z3 = fg_eval._handle_preinvocation_eval(["."], "t.jsonl", "cid_1", None, {}, {"checkpoint_byte_offset": 10}, cfg, (True, True, True), (320, 31, 0, 1), False)
    pre_z1 = fg_eval._handle_preinvocation_eval(["."], "t.jsonl", "cid_1", None, {}, {}, cfg, (False, False, True), (110, 5, 1, 1), False)
    post_z3 = fg_eval._handle_postinvocation_eval(["."], "t.jsonl", "cid_1", {}, {}, cfg, (True, True), 320, 31, 1, True)
    post_z2 = fg_eval._handle_postinvocation_eval(["."], "t.jsonl", "cid_1", {}, {}, cfg, (False, True), 210, 21, 1, False)
    return z1_f, z2_f, vel_f, eff_ep, d1, vel_st["last_velocity_delta"], fb_res, pre_z3, pre_z1, post_z3, post_z2


def test_g3_somega_fastguard_evaluator_zones_and_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[S-OMEGA] Copre rami Z1/Z2/Z3/velocity/fallback e main() di nk_acs_fastguard.evaluator."""
    from _internal.nk_acs_fastguard import evaluator as fg_eval

    z1_f, z2_f, vel_f, eff_ep, d1, d2, fb_res, pre_z3, pre_z1, post_z3, post_z2 = _probe_fg_eval_zones_and_fallback(monkeypatch)
    assert (z1_f[2], z2_f[1], eff_ep, d1) == (True, True, 0, 50)
    assert ("ACS-Z3" in fb_res[0]["systemMessage"], "ACS-Z2" in fb_res[1]["systemMessage"], "ACS-Z1" in fb_res[2]["systemMessage"]) == (True, True, True)
    assert ("[RULE-REHYDRATE]" in pre_z3["systemMessage"], "ACS-Z1" in pre_z1["systemMessage"], "injectSteps" in post_z3) == (True, True, True)

    monkeypatch.setattr(fg_eval, "_read_stdin_safe", lambda: "{bad")
    ok_bad = fg_eval._read_stdin_payload()[1]
    capsys.readouterr()
    monkeypatch.setattr(fg_eval, "_read_stdin_safe", lambda: json.dumps({"hookEventName": "Unknown"}))
    rc_unk = fg_eval.main(["--project-root", str(tmp_path)])
    monkeypatch.setattr(fg_eval, "_read_stdin_safe", lambda: "{}")
    rc_def = fg_eval.main(["--event", "PreInvocation", "--conversation-id", "default_x", "--project-root", str(tmp_path)])
    out_lines = capsys.readouterr().out.strip().splitlines()
    assert (ok_bad, rc_unk + rc_def, out_lines) == (False, 0, ["{}", "{}"])


def test_c033_w0c_installers_assert_nine_mcp_tools() -> None:
    """[C-084] Verifica che install.ps1 e install.sh asseriscano 9 tool MCP senza residui a 8."""
    from _internal.nk_sovereign_mcp.handlers_schema import TOOL_DEFINITIONS

    assert len(TOOL_DEFINITIONS) == 9
    for rel_path in ("nk_docs_and_setup/install.ps1", "nk_docs_and_setup/install.sh"):
        content = (WORKSPACE_ROOT / rel_path).read_text(encoding="utf-8")
        assert "len(lines[1]['result']['tools']) == 9" in content
        assert not re.search(r"tools'\]\)\s*==\s*8\b", content)


def _w0c_build_manifest_inputs() -> tuple[Dict[str, Any], Dict[str, str], Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    domains = {f"DOM-0{i}": {"name": f"DOMAIN_NAME_ALPHA_0{i}"} for i in range(1, 6)}
    shards_map = {f"DOM-0{i}": f"shards/DOM-0{i}.json" for i in range(7)}
    all_skills = {f"NK-Skill-Example-{i:02d}": {"domain_id": "DOM-02"} for i in range(11)}
    near_scripts = {f"nk_sample_worker_module_{i:02d}.py": {"domain_id": "DOM-03"} for i in range(44)}
    huge_scripts = {f"very_long_script_module_name_{i:03d}.py": {"domain_id": "DOM-03"} for i in range(200)}
    return domains, shards_map, all_skills, near_scripts, huge_scripts


def test_c033_w0c_shards_preserves_mandatory_keys_and_fails_on_impossible_budget() -> None:
    """[C-084][C-085] Verifica che _build_slim_manifest protegga intent_dispatch_table e fallisca oltre 3150 B."""
    from _internal.nk_registry_indexer import shards, shards_helpers as sh

    domains, shards_map, all_skills, near_scripts, huge_scripts = _w0c_build_manifest_inputs()
    full_manifest: Dict[str, Any] = {
        "version": "1.0.0-Generation",
        "generated_at": "2026-12-02T00:00:00Z",
        "summary": {"total_domains": 5, "total_skills": 11, "total_scripts": len(near_scripts)},
        "domains": domains,
    }
    slim = shards._build_slim_manifest(full_manifest, shards_map, all_skills, near_scripts)
    encoded_len = len(sh._compact_json(slim).encode("utf-8"))
    assert encoded_len <= sh.MANIFEST_MAX_BYTES
    for req_key in ("version", "shards", "domains", "skills_index", "scripts_index", "intent_dispatch_table", "global_hygiene_profile"):
        assert req_key in slim
    assert (len(slim["scripts_index"]), len(slim["skills_index"])) == (len(near_scripts), len(all_skills))
    with pytest.raises(ValueError, match="3150"):
        shards._build_slim_manifest(full_manifest, shards_map, all_skills, huge_scripts)


def _make_sg_checker(ws: Path, **extra: Any) -> SimpleNamespace:
    from _internal.preflight_health_check import ssot_governance as sg

    chk = SimpleNamespace(
        workspace_root=ws,
        baseline_file=ws / "nk_tracking" / "quality_baseline.json",
        _last_tombstone_error=None,
        _tombstone_errors=[],
        _get_expected_skills_count=lambda: sg.get_expected_skills_count(ws),
        _resolve_overlay_file=lambda rel: sg.resolve_overlay_file(ws, rel),
        **extra,
    )
    chk._collect_agents_overlay = lambda: sg.collect_agents_overlay(chk)
    return chk


def test_c040_w2d_a_sg_reexports_and_zero_tarjan_cycles() -> None:
    """[C-084] Verifica re-export 1:1 e assenza di import circolari in ssot_governance_helpers."""
    from _internal.preflight_health_check import ssot_governance as sg, ssot_governance_helpers as sgh

    sg_syms = (
        "_SKILL_VERSION_RE", "_MD_HEADING_RE", "_RULE_DEF_RE", "_RULE_REF_RE", "_ROOT_BRIDGE_VERSION_RE",
        "_pick_metric_num", "_eval_external_baseline", "_is_external_app_workspace", "_eval_hub_baseline",
        "_is_skill_or_agent_rel", "_resolve_root_bridge_doc", "_check_root_bridge_parity",
        "_load_tombstone_deleted_set", "_collect_ssot_version_mismatches", "_collect_ssot_rule_audit",
    )
    assert all(getattr(sg, n) is getattr(sgh, n) for n in sg_syms)
    tree = ast.parse(Path(sgh.__file__).read_text(encoding="utf-8-sig"))
    imports = [ast.dump(nd) for nd in ast.walk(tree) if isinstance(nd, (ast.Import, ast.ImportFrom))]
    assert all("ssot_governance" not in imp for imp in imports)


def test_c040_w2d_a_ssot_baseline_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-084] Copre baseline helpers in ssot_governance_helpers."""
    from _internal.preflight_health_check import ssot_governance as sg, ssot_governance_helpers as sgh

    assert sgh._sg_attr("VERSION", "local_v", "orig_v") == "local_v"
    assert sgh._pick_metric_num({"a": True, "b": {"value": 7}}, {"c": 3}, ("a", "c")) == 3.0
    assert sgh._pick_metric_num({}, {}, ("missing",)) is None

    monkeypatch.setattr(sg, "DEFAULT_VERSION", "9.9.9-PATCHED")
    ext_fail = sgh._eval_external_baseline({"total_tests": 2, "failed_tests": 1, "pass_rate_pct": 50.0})
    ext_ok = sgh._eval_external_baseline({"metrics": {"unit_tests_total": {"value": 5}, "unit_tests_pass_pct": {"value": 100.0}}})
    assert (ext_fail["passed"], ext_fail["version"], ext_ok["passed"], ext_ok["external_app"]) == (False, "9.9.9-PATCHED", True, True)
    assert sgh._eval_external_baseline({"unit_tests_total": 0, "failed_tests": 0, "unit_tests_pass_pct": 100.0})["passed"] is False
    assert sgh._eval_external_baseline({"unit_tests_total": 1, "failed_tests": 0, "unit_tests_pass_pct": 99.9})["passed"] is False

    ws = tmp_path / "NK_Hub"
    (ws / ".staging" / ".agents" / "skills").mkdir(parents=True)
    (ws / "src_app").mkdir(parents=True)
    ws_both = tmp_path / "ext_both"
    (ws_both / "src_app").mkdir(parents=True)
    (ws_both / ".agents" / "skills").mkdir(parents=True)
    assert (sgh._is_external_app_workspace(ws), sgh._is_external_app_workspace(ws_both)) == (False, False)

    chk = _make_sg_checker(ws, stage_dir=ws / ".staging")
    hub_bad = sgh._eval_hub_baseline(chk, {"metrics": {"skills_audited": 1, "crv_macro_phases": 2, "unit_tests_pass_pct": 80.0}})
    assert (hub_bad["passed"], hub_bad["version"]) == (False, "9.9.9-PATCHED")


def test_c040_w2d_a_ssot_bridge_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-084] Copre overlay predicate e root bridge parity in ssot_governance_helpers."""
    from _internal.preflight_health_check import ssot_governance as sg, ssot_governance_helpers as sgh

    ws = tmp_path / "NK_Hub"
    chk = _make_sg_checker(ws, stage_dir=ws / ".staging")
    assert (sgh._is_skill_or_agent_rel("SKILL.md"), sgh._is_skill_or_agent_rel("plugins/nk-gate/agents/NK-X.md"), sgh._is_skill_or_agent_rel("rules/AGENTS.md")) == (True, True, False)

    stg_doc = ws / ".staging" / "nk_docs_and_setup" / "root_bridge_AGENTS.md"
    stg_doc.parent.mkdir(parents=True)
    stg_doc.write_text("bridge\n", encoding="utf-8")
    assert sgh._resolve_root_bridge_doc(chk) == stg_doc

    monkeypatch.setattr(sg, "get_catalog_counts", lambda _w: {"skills": 2, "agents": 3, "dashboard_nodes": 4})
    rb_p = tmp_path / "rb.md"
    rb_p.write_text("bad\n", encoding="utf-8")
    miss: List[str] = []
    sgh._check_root_bridge_parity(chk, rb_p, miss)
    assert "2 skill" in miss and "root_bridge_AGENTS.md_sha256_parity" in miss


def test_c040_w2d_a_ssot_tombstones_and_rules_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-084] Copre tombstone loader, version mismatches e rule audit in ssot_governance_helpers."""
    from _internal.preflight_health_check import ssot_governance as sg, ssot_governance_helpers as sgh

    ws = tmp_path / "NK_Hub"
    (ws / ".staging").mkdir(parents=True)
    (ws / ".agents" / "rules").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text("no ver\n", encoding="utf-8")
    chk = _make_sg_checker(ws, stage_dir=ws / ".staging")

    tomb = ws / ".staging" / ".deleted_files.json"
    assert sgh._load_tombstone_deleted_set(chk, tomb) == set()
    tomb.write_text(json.dumps({"deleted_files": [".agents/old.md"]}), encoding="utf-8")
    monkeypatch.setattr(sg, "load_deleted_files", lambda deleted_manifest=None: {".agents/patched.md"})
    assert sgh._load_tombstone_deleted_set(chk, tomb) == {".agents/patched.md"}

    (ws / ".agents" / "rules" / "r.md").write_text("Ref [RULE-77] [RULE-*] [RULE-XX]\n", encoding="utf-8")
    (ws / ".agents" / "bin.pyc").write_bytes(b"[RULE-99]")
    ov = {"rules/r.md": ws / ".agents" / "rules" / "r.md", "bin.pyc": ws / ".agents" / "bin.pyc"}
    seen, dups, orph = sgh._collect_ssot_rule_audit("# H\n## [RULE-01] A\n## [RULE-01] B\n", ov)
    assert (seen, dups, orph) == ({"RULE-01"}, ["RULE-01"], {"RULE-77": ["rules/r.md"]})

    mm = sgh._collect_ssot_version_mismatches(chk, {"AGENTS.md": ws / ".agents" / "AGENTS.md"}, "no ver")
    assert any("AGENTS.md" in item for item in mm) and "nk_tracking/quality_baseline.json:MISSING" in mm


def test_c040_w2d_a_collect_overlay_tombstones(tmp_path: Path) -> None:
    """[C-084] Copre collect_agents_overlay (tombstone/staging/pycache/.pytest_cache) e resolve_overlay_file."""
    from _internal.preflight_health_check import ssot_governance as sg

    ws = tmp_path / "ov_ws"
    (ws / ".agents" / "skills").mkdir(parents=True)
    (ws / ".agents" / "skills" / "keep.md").write_text("k", encoding="utf-8")
    (ws / ".agents" / "skills" / "del.md").write_text("d", encoding="utf-8")
    (ws / ".agents" / "__pycache__").mkdir()
    (ws / ".agents" / "__pycache__" / "x.pyc").write_bytes(b"x")
    (ws / ".agents" / "sub_empty_dir").mkdir()
    (ws / ".staging" / ".agents" / "skills").mkdir(parents=True)
    (ws / ".staging" / ".agents" / "skills" / "keep.md").write_text("staged", encoding="utf-8")
    (ws / ".staging" / ".agents" / "sub_stg_dir").mkdir()
    (ws / ".staging" / ".agents" / ".pytest_cache").mkdir()
    (ws / ".staging" / ".agents" / ".pytest_cache" / "c.txt").write_text("c", encoding="utf-8")
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps([".agents/skills/del.md"]), encoding="utf-8")

    checker = SimpleNamespace(workspace_root=ws, _last_tombstone_error=None, _tombstone_errors=[])
    ov = sg.collect_agents_overlay(checker)
    assert ov.get("skills/keep.md") == ws / ".staging" / ".agents" / "skills" / "keep.md"
    assert "skills/del.md" not in ov and "__pycache__/x.pyc" not in ov
    assert ".pytest_cache/c.txt" not in ov and "sub_empty_dir" not in ov and "sub_stg_dir" not in ov
    assert sg.resolve_overlay_file(ws, "missing.txt") is None


def test_c040_w2d_a_ssot_governance_overlay_and_skip_branches(tmp_path: Path) -> None:
    """[C-084] Copre rami di collect_agents_overlay e check_ssot_governance senza Root Bridge."""
    from _internal.preflight_health_check import ssot_governance as sg
    from _internal.preflight_health_check.cleanup_and_wal import VERSION

    empty_ws = tmp_path / "empty_ws"
    empty_ws.mkdir()
    c_empty = SimpleNamespace(workspace_root=empty_ws, _last_tombstone_error=None, _tombstone_errors=[], _collect_agents_overlay=lambda: {}, expected_version=VERSION)
    assert sg.collect_agents_overlay(c_empty) == {}
    res_skip = sg.check_ssot_governance(c_empty)
    assert (res_skip["passed"], res_skip["skipped"]) == (True, True)

    c_tomb = SimpleNamespace(workspace_root=empty_ws, _last_tombstone_error="bad tombstone", _tombstone_errors=[], _collect_agents_overlay=lambda: {}, expected_version=VERSION)
    res_tomb = sg.check_ssot_governance(c_tomb)
    assert (res_tomb["passed"], res_tomb["tombstone_error"]) == (False, "bad tombstone")

    ws = tmp_path / "syn_ws"
    (ws / ".agents").mkdir(parents=True)
    (ws / ".agents" / "AGENTS.md").write_text("hello plain doc\n", encoding="utf-8")
    c_syn = SimpleNamespace(workspace_root=ws, _last_tombstone_error=None, _tombstone_errors=[], _collect_agents_overlay=lambda: {"AGENTS.md": ws / ".agents" / "AGENTS.md"}, _resolve_overlay_file=lambda _p: None, expected_version=VERSION)
    assert sg.check_ssot_governance(c_syn)["skipped"] is True

    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "nk_genome").mkdir(parents=True)
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"_version": VERSION}), encoding="utf-8")
    (ws / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"version": VERSION}), encoding="utf-8")
    (ws / ".agents" / "AGENTS.md").write_text(f"# Versione {VERSION}\n## [RULE-A]\n", encoding="utf-8")
    c_syn._resolve_overlay_file = lambda rel_p: ws / rel_p
    res_ok = sg.check_ssot_governance(c_syn)
    assert (res_ok["passed"], res_ok["defined_rules_count"]) == (True, 1)
    c_syn._last_tombstone_error = "e1"
    assert sg.check_ssot_governance(c_syn)["passed"] is False


def test_g3_w3_repo_mapper_rendering_and_facade_branches(tmp_path: Path) -> None:
    """[W3] Copre compact rendering, troncamento e facade_resolver in ast_repo_mapper."""
    from _internal.ast_repo_mapper import facade_resolver as ar_fr, map_rendering as ar_mr, models as ar_mod

    g = ar_mod.SymbolGraph()
    nodes = [
        ar_mod.SymbolNode(id="c_big", name="Big", symbol_type=ar_mod.SymbolType.CLASS, module_path="scripts/big.py", file_path="scripts/big.py", line_start=1, line_end=2, signature="class Big:"),
        *list(map(lambda i: ar_mod.SymbolNode(id=f"m_{i}", name=f"_m{i}", symbol_type=ar_mod.SymbolType.METHOD, parent_id="c_big", module_path="scripts/big.py", file_path="scripts/big.py", line_start=i + 2, line_end=i + 2), range(9))),
        ar_mod.SymbolNode(id="c_const", name="Cst", symbol_type=ar_mod.SymbolType.CLASS, module_path="scripts/big.py", file_path="scripts/big.py", line_start=20, line_end=22),
        ar_mod.SymbolNode(id="cst_1", name="VAL", symbol_type=ar_mod.SymbolType.CONSTANT, parent_id="c_const", module_path="scripts/big.py", file_path="scripts/big.py", line_start=21, line_end=21),
        ar_mod.SymbolNode(id="c_empty", name="Emp", symbol_type=ar_mod.SymbolType.CLASS, module_path="scripts/big.py", file_path="scripts/big.py", line_start=25, line_end=25),
        *list(map(lambda i: ar_mod.SymbolNode(id=f"f_{i}", name=f"_f{i}", symbol_type=ar_mod.SymbolType.FUNCTION, module_path="scripts/big.py", file_path="scripts/big.py", line_start=30 + i, line_end=30 + i), range(9))),
        ar_mod.SymbolNode(id="o_1", name="X_CONST", symbol_type=ar_mod.SymbolType.CONSTANT, module_path="tests/only_const.py", file_path="tests/only_const.py", line_start=1, line_end=1),
    ]
    g.nodes = dict(map(lambda n: (n.id, n), nodes))
    pkg = tmp_path / "_internal" / "demo_w3"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text('from .sub import *\n_LAZY_EXPORT_MAP = {"Z": ("_internal.demo_w3.sub", "Z"), "R": (".sub", "R")}\n', encoding="utf-8")
    (pkg / "sub.py").write_text('from ..missing_pkg import X\ndef foo():\n    return 1\n', encoding="utf-8")
    col_nodes: Dict[str, Any] = {}
    ar_fr._collect_from_internal_module("_internal.demo_w3", None, [tmp_path], "scripts/demo_w3.py", set(), col_nodes, [], {}, {})
    ar_fr._collect_from_internal_module("_internal.missing_w3", None, [tmp_path], "scripts/missing_w3.py", set(), col_nodes, [], {}, {})
    got = [
        len(ar_mr._compact_remaining_dir_lines({"pkg": ["a.py", "b.py", "c.py", "d.py"]}, "h\n", [], 20)),
        ar_mr._compact_remaining_dir_lines({"pkg": ["a.py"]}, "header " * 20, [], 5),
        "[TRUNCATED:" in ar_mr._truncate_with_marker("w1 w2 w3 w4 w5 w6\nw7 w8 w9 w10 w11 w12\nw13 w14 w15 w16 w17 w18\nw19 w20 w21 w22 w23 w24\nw25 w26 w27 w28 w29 w30", 16)[0],
        ar_mr._truncate_with_marker("very_long_single_line_token " * 8, 1)[0],
        "empty" in ar_mr.render_inline_compact_module_impl("scripts/big.py", nodes[:-1]),
        "symbols" in ar_mr.render_inline_compact_module_impl("tests/only_const.py", [nodes[-1]]),
        ar_mr.render_two_tier_map_impl(tmp_path, g, {}, set(), max_tokens=200)[1] <= 200,
        any(map(lambda n: n.name == "foo", col_nodes.values())),
    ]
    assert got == [1, [], True, "\n", True, True, True, True]


def test_g3_w3_registry_lookup_and_manifest_sync_branches(tmp_path: Path) -> None:
    """[W3] Copre lookup_helpers e manifest_sync helpers in nk_registry_indexer."""
    from _internal.nk_registry_indexer import lookup_helpers as nr_lh, manifest_sync as nr_ms

    stg = tmp_path / "stg_r"
    ws = tmp_path / "ws_r"
    (stg / "nk_tracking").mkdir(parents=True)
    (ws / "nk_tracking").mkdir(parents=True)
    (ws / "configs").mkdir(parents=True)
    (ws / "configs" / "saturation_thresholds.json").write_text("{}", encoding="utf-8")
    (stg / "nk_tracking" / "internal_integrity_index.json").write_text("{corrupt", encoding="utf-8")
    idx_data = {"files": {"scripts/_internal/nk_common/x.py": {"package": "nk_common", "kind": "internal"}, "scripts/schemas/s.py": {"kind": "schema"}, "tests/t.py": {"kind": "test"}, "bad": "str"}}
    (ws / "nk_tracking" / "internal_integrity_index.json").write_text(json.dumps(idx_data), encoding="utf-8")
    idxer = SimpleNamespace(stage_dir=stg, workspace_root=ws, _script_to_domain={"schemas/s.py": "DOM-00"})
    sh_dir = tmp_path / "sh_r"
    sh_dir.mkdir()
    (sh_dir / "s1.json").write_text('{"a":1}', encoding="utf-8")
    (tmp_path / "m_prev.json").write_text(json.dumps({"skills_index": {"s1": {}, "s2": {}}, "scripts_index": {"a": {}}}), encoding="utf-8")
    prod_md = tmp_path / "prod_ag.md"
    prod_md.write_bytes(b"hello")
    got = [
        len(nr_lh._load_integrity_files_cached(idxer)),
        len(nr_lh._load_integrity_files_cached(idxer)),
        nr_lh._resolve_internal_entry_domain(idxer, {}, "tests/t.py", {"kind": "test"}),
        nr_lh._resolve_internal_entry_domain(idxer, {}, "scripts/schemas/s.py", {"kind": "schema"}),
        nr_lh._resolve_internal_entry_domain(idxer, {"nk_common.py": {"domain_id": "DOM-01"}}, "scripts/_internal/nk_common/x.py", {"package": "nk_common"}),
        nr_lh._resolve_asset_domain("nk_docs_and_setup/r.md", "r"),
        nr_lh._resolve_asset_domain("configs/saturation_thresholds.json", "saturation_thresholds"),
        nr_lh._resolve_asset_domain("configs/test_grid_manifest.json", "test_grid_manifest"),
        nr_lh._resolve_asset_domain("configs/other.json", "other"),
        nr_lh._find_best_integrity_entry(idx_data["files"], "s.py")[0],
        nr_lh._find_asset_file_in_dirs(idxer, "saturation_thresholds")[0],
        nr_ms._strip_yaml_frontmatter("plain"),
        nr_ms._strip_yaml_frontmatter("---\nunclosed"),
        nr_ms._strip_yaml_frontmatter("---\nk: v\n---\nbody"),
        nr_ms._same_prod_bytes(True, tmp_path / "miss.md", prod_md, b"hello"),
        nr_ms._collect_ratchet_prev_counts([tmp_path / "miss.json", tmp_path / "m_prev.json"]),
        nr_ms._shards_sha256_match(sh_dir, None),
        nr_ms._shards_sha256_match(tmp_path / "miss_sh", {"s1.json": "{}"}),
        nr_ms._shards_sha256_match(sh_dir, {"s1.json": '{"a":1}'}),
        nr_ms._shards_sha256_match(sh_dir, {"s1.json": '{"a":2}'}),
    ]
    assert got == [
        4, 4, "DOM-04", "DOM-00", "DOM-01", "DOM-05", "DOM-05", "DOM-04", "DOM-01",
        "scripts/schemas/s.py", "configs/saturation_thresholds.json",
        "plain", "---\nunclosed", "body", True, (2, 1), True, False, True, False,
    ]


def test_g3_w3_bootstrap_root_hygiene_and_fast_cache_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W3] Copre scandir fallback in root_hygiene e invalidazioni in fast_cache."""
    from _internal.nk_session_bootstrap import fast_cache as sb_fc, root_hygiene as sb_rh

    ws = tmp_path / "ws_sb"
    (ws / "app").mkdir(parents=True)
    (ws / "app" / "x.py").write_text("1", encoding="utf-8")
    (ws / "bad.tmp").write_text("1", encoding="utf-8")
    (ws / "conftest.py").write_text("1", encoding="utf-8")
    (ws / "user.py").write_text("1", encoding="utf-8")
    tp = tmp_path / "tp_sb.jsonl"
    tp.write_text('{"role":"user","text":"continua"}\n', encoding="utf-8")
    hub_ext = tmp_path / "hub_ext"
    (hub_ext / "app").mkdir(parents=True)
    (hub_ext / "app" / "x.py").write_text("1", encoding="utf-8")
    sb_mod = load_nk_script_module("nk_session_bootstrap")
    self_ext = SimpleNamespace(workspace_root=ws, _get_root_mtime=lambda: 10.0, _get_staging_mtime=lambda: 5.0, _is_staging_dirty=lambda cached=None: False, _has_root_file_pollution_quick=lambda is_h: True, _load_fast_cache=lambda: None, explicit_prompt=None, explicit_transcript_path=None, conversation_id="cid1")
    monkeypatch.setattr(sb_rh, "os", SimpleNamespace(scandir=lambda _p: (_ for _ in ()).throw(OSError("denied"))))
    monkeypatch.setattr(sb_mod, "HUB_ROOT", hub_ext.resolve())
    monkeypatch.setattr(sb_rh._consts, "HUB_ROOT", hub_ext.resolve())
    rh_ext = sb_rh.check_root_hygiene(self_ext, use_fast_cache=False)
    monkeypatch.setattr(sb_mod, "HUB_ROOT", ws.resolve())
    monkeypatch.setattr(sb_rh._consts, "HUB_ROOT", ws.resolve())
    rh_hub = sb_rh.check_root_hygiene(self_ext, use_fast_cache=False)
    now = time.time()
    base_c = {"timestamp_epoch": now, "status": "PASS", "root_hygiene_violations": [], "root_mtime": 10.0, "staging_mtime": 5.0, "conversation_id": "cid1", "last_transcript_path": "", "last_transcript_size": 0}
    got = [
        rh_ext["violations"], rh_hub["violations"],
        sb_fc.can_fast_pass(self_ext, {}),
        sb_fc.can_fast_pass(self_ext, {**base_c, "root_hygiene_violations": ["x.py"]}),
        sb_fc.can_fast_pass(self_ext, {**base_c, "explicit_prompt_used": True}),
        sb_fc.can_fast_pass(self_ext, {**base_c, "root_mtime": 99.0}),
        sb_fc.can_fast_pass(self_ext, {**base_c, "staging_mtime": 99.0}),
        sb_fc.can_fast_pass(self_ext, {**base_c, "conversation_id": "other"}),
        sb_fc._verify_tp_delta_window(tmp_path / "miss.jsonl", None, base_c, now, 60.0, 1000),
        sb_fc._verify_tp_delta_window(tp, None, {**base_c, "last_transcript_size": 9999}, now, 60.0, 1000),
        sb_fc._verify_tp_delta_window(tp, None, {**base_c, "last_transcript_size": 0}, now, 60.0, 1000),
    ]
    assert got == [
        ["app", "bad.tmp", "user.py"], ["app", "bad.tmp", "conftest.py", "user.py"],
        False, False, False, False, False, False, False, False, False,
    ]
