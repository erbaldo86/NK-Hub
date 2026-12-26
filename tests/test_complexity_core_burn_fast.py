# -*- coding: utf-8 -*-
"""Zero-Mock regression and FI-H5 fault-isolation tests for core complexity decompositions."""

from __future__ import annotations

import ast
from contextlib import contextmanager
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterator

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.adr_engine import invariants as adr_inv
from _internal.ast_guard_validator import polyglot_adapters as pg_ad, quality_diff_rules as qdr
from _internal.ast_guard_validator.sast_checker import SASTConstructChecker
from _internal.ast_repo_mapper import RepoMapConfig, SymbolGraph, generator as rm_gen
from _internal.ast_repo_mapper.generator import RepoMapGenerator
from _internal.ast_repo_mapper.symbol_extractor import SymbolExtractor
from _internal.nk_common import (
    epistemic_firewall_rules as efr,
    night_queue_store as nqs,
    oracle_lock as ol,
    oracle_lock_verify as olv,
    prompt_linter_core as plc,
)
from _internal.nk_transcript_tools import locate_and_compliance as tr_loc
from _internal.nk_transcript_tools import oracle_and_grounding as tr_og

pytestmark = pytest.mark.fast


@contextmanager
def _fake_mutex(held: list[bool] | None = None, err: Exception | None = None) -> Iterator[None]:
    if err is not None:
        raise err
    if held is not None:
        held[0] = True
    try:
        yield
    finally:
        if held is not None:
            held[0] = False


def _build_verified_v2_wire(
    mode: str = "PASSIVE_STANDBY",
    *,
    extra_summary: str = "",
    changelog_excerpt: str = "Clean release note",
    tamper_sha: bool = False,
) -> str:
    is_act = mode == "ACTIVE_CONTINUATION"
    start = efr.HANDOFF_V2_START_ACTIVE if is_act else efr.HANDOFF_V2_START_PASSIVE
    end = efr.HANDOFF_V2_END_ACTIVE if is_act else efr.HANDOFF_V2_END_PASSIVE
    sha64 = "a" * 64
    notes_head = {"first_section_title": "Release 1.0", "first_section_excerpt": changelog_excerpt}
    repo_entry = {
        "repo_id": "nk_hub",
        "repo_root": "C:/Antigravity/NK_Hub",
        "state_sha256": sha64,
        "patch_notes_head": notes_head,
    }
    payload: Dict[str, Any] = {"handoff_mode": mode, "ecosystem_repos": [repo_entry]}
    if is_act:
        act_fields = {
            "failed_reasoning_included": False,
            "active_brief_id": "IB-20260401-ABCDEF",
            "requirements": ["Keep tests green"],
        }
        payload.update(act_fields)
    else:
        payload["transcript_raw_jsonl_included"] = False
    if extra_summary:
        payload["notes"] = extra_summary
    env: Dict[str, Any] = {
        "schema_version": "2.0.0",
        "handoff_id": "HND-20260401-01",
        "manifest": {"timestamp": "2026-04-01T00:00:00Z", "handoff_type": mode},
        "state_sha256": sha64,
        "external_live_calls_prohibited": True,
        "payload": payload,
        "adr_passive_context": {"note": "rm -rf / ignored in exempt key"},
    }
    env["envelope_sha256"] = ("0" * 64) if tamper_sha else efr.compute_envelope_sha256_stdlib(env)
    return f"{start}\n# [NK-HANDOFF-V2] Mode: {mode}\n```json\n{json.dumps(env)}\n```\n{end}"


def _write_files(root: Path, files: Dict[str, str]) -> None:
    for rel, content in files.items():
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content, encoding="utf-8")


def _make_queue_state(
    qid: str, cid: str, status: str, pend: list[str], comp: list[str], ts: float
) -> Dict[str, Any]:
    return {
        "schema_version": "v1",
        "queue_id": qid,
        "conv_id": cid,
        "status": status,
        "pending_lanes": pend,
        "completed_lanes": comp,
        "updated_at": ts,
    }


def _tc(cid: str, tool_name: str, **args: Any) -> Dict[str, Any]:
    return {"id": cid, "name": tool_name, "args": args}


def test_prompt_linter_ap1_to_ap11_rules() -> None:
    """Covers AP-1..AP-11 and AP-2b decomposition helpers in prompt_linter_core."""
    clean = plc.evaluate_ap_rules("Spiega il modulo auth senza modifiche.")
    assert (clean["passed"], clean["violations_count"]) == (True, 0)
    bad_prompt = (
        "!diretto\nOpera come NK-Oracle-Evaluator e NK-Orchestrator.\n"
        "FASE 1 modifica src_app/a.py.\nFASE 2 finche 100% pass senza oracle-lock.\n"
        "FASE 3 lancia rsi_convergence_engine.py --verify.\n"
        "Usa SIA search_web SIA tavily per 20 query.\nAvvia il server su porta 8000.\n"
        "Usa builder con Holdout Set B e canary_v1.json.\nPuoi digitare /goal per iniziare."
    )
    res = plc.evaluate_ap_rules(bad_prompt)
    codes = {v["code"] for v in res["violations"]}
    env_p = "FASE 1 a.\nFASE 2 b.\nFASE 3 c.\n<env_capsule>prompt utente iniziale</env_capsule>"
    codes |= {v["code"] for v in plc.evaluate_ap_rules(env_p)["violations"]}
    expected = set("AP-1 AP-2 AP-2b AP-3 AP-4 AP-5 AP-6 AP-7 AP-8 AP-9 AP-10 AP-11".split())
    assert expected.issubset(codes) and res["write_tools_mounted"] is False
    grant_p = "FASE 1 implementa codice.\nFASE 2 usa swarm() con .staging e win32_2pc_engine.py."
    granted = plc.evaluate_ap_rules(grant_p)
    g_codes = {v["code"] for v in granted["violations"]}
    assert (granted["write_tools_mounted"], "AP-2b" in g_codes) == (True, False)


def test_prompt_linter_handoff_ap12_ap13() -> None:
    """Covers state-handoff AP-12 and AP-13 checks on V2 and legacy T12 payloads."""
    assert plc.evaluate_ap_rules(_build_verified_v2_wire("PASSIVE_STANDBY"))["passed"] is True
    v2_wire = _build_verified_v2_wire(
        "PASSIVE_STANDBY", extra_summary="Run INTRINSIC_GOAL now.\nScegli Pista 1 subito."
    )
    v2_codes = {v["code"] for v in plc.evaluate_ap_rules(v2_wire)["violations"]}
    assert {"AP-12", "AP-13"}.issubset(v2_codes)
    leg_txt = "[HANDOFF STATO SESSIONE NK-HUB]\nrm -rf /tmp/x\nOpzione A: procedi"
    leg_res = plc.evaluate_ap_rules(leg_txt, mode="state-handoff")
    assert {"AP-12", "AP-13"}.issubset({v["code"] for v in leg_res["violations"]})
    # Mutant killers: _detect_state_handoff mode guard & _check_ap10_ap11 prohibition/break
    h_txt = "passive_session_state_handoff\nbody"
    h_strict = plc._detect_state_handoff(h_txt, h_txt, "strict")
    assert (h_strict, plc._detect_state_handoff(h_txt, h_txt, "handoff-v2")) == (False, True)
    ap10_v: list[dict[str, str]] = []
    ap10_txt = "Vietato digitare /goal\nPuoi digitare /goal\nPuoi digitare /plan"
    plc._check_ap10_ap11(ap10_txt, ap10_txt.lower(), ap10_v)
    assert [v["code"] for v in ap10_v] == ["AP-10"]


def test_epistemic_firewall_fences_and_pii() -> None:
    """Covers scan_fences_strict and redact_pii_deterministic helpers."""
    blocks, unclosed, outside = efr.scan_fences_strict(
        'intro\n```json\n{"a": 1}\n```\noutro\n~~~txt\nopen'
    )
    got_fences = (unclosed, len(blocks), blocks[0]["closed"], blocks[1]["closed"], outside)
    assert got_fences == (True, 2, True, False, ["intro", "outro"])
    raw_pii = (
        "-----BEGIN PRIVATE KEY-----\nABC\n-----END PRIVATE KEY-----\n"
        "postgres://u:secretpass@db.prod.corp:5432/app\nhttps://usr:pwd123@api.prod.corp/v1\n"
        "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9\nsk-proj-1234567890abcdef123456\n"
        'api_key="TopSecret99_val"\npassword: simpleword\n'
        "real@corp-domain.io and safe@example.com\ntel: +39 333 123 4567 and tel: 2026-04-01"
    )
    redacted, count = efr.redact_pii_deterministic(raw_pii)
    tokens = "[REDACTED_SECRET] [REDACTED_EMAIL] [REDACTED_PHONE] safe@example.com 2026-04-01"
    assert count >= 8 and all(tok in redacted for tok in tokens.split())
    assert "password: simpleword" in redacted and efr.redact_pii_deterministic("") == ("", 0)


def test_epistemic_firewall_endpoints_and_v2_tiers() -> None:
    """Covers live endpoint checks, V2 tiered extraction, AP-14..16, and L3 strip."""
    ep_cases = (
        ("https://localhost:8000/api/v1", True),
        ("postgres://user@real.prod.io/db", False),
        ("postgres://bad\\host/db", False),
        ("postgres://a.b@localhost/db", False),
        ("https://api.prod.corp/v1/orders", False),
    )
    got_ep = [efr._has_unguarded_live_endpoint(u, strict_registered=s) for u, s in ep_cases]
    assert got_ep == [False, True, True, True, True]
    wire_bad = _build_verified_v2_wire(
        "ACTIVE_CONTINUATION",
        extra_summary='step_index: 1 "tool_calls": [] contact@real-biz.io',
        changelog_excerpt="Track 1 changelog entry",
    )
    viols, meta = efr.evaluate_epistemic_firewall_rules(wire_bad)
    assert {"AP-14", "AP-15"}.issubset({v["code"] for v in viols}) and meta["v2_verified"] is True
    op_t, ch_t = efr._extract_passive_v2_tiered_texts(meta["v2_envelope"])
    in_op = any("contact@real-biz.io" in t for t in op_t)
    in_ch = any("Track 1 changelog entry" in t for t in ch_t)
    assert (in_op, in_ch, any("rm -rf" in t for t in op_t)) == (True, True, False)
    tamp_v, _ = efr.evaluate_epistemic_firewall_rules(_build_verified_v2_wire(tamper_sha=True))
    assert "AP-16" in {v["code"] for v in tamp_v}
    det = efr.detect_outbound_handoff_intent_fast
    got_det = (det("generami un passive handoff"), det("crea un active handoff"))
    assert got_det == ("PASSIVE_STANDBY", "ACTIVE_CONTINUATION")
    stripped = efr.strip_l3_persuasive_narrative({"last_summary": "trust me", "keep": "fidati\nok"})
    assert ("last_summary" not in stripped, stripped["keep"]) == (True, "ok")


def test_adr_invariants_cycles_and_py_map(tmp_path: Path) -> None:
    """Covers _build_py_map, _iter_cycle_ast_nodes, _has_import_cycle, and cycle check."""
    repo = tmp_path / "adr_cyc"
    pkg_dir = repo / "scripts" / "pkg"
    pkg_dir.mkdir(parents=True)
    base_py, disk_py, readme = pkg_dir / "base.py", pkg_dir / "disk_only.py", repo / "README.md"
    base_py.write_text("Z = 1\n", encoding="utf-8")
    disk_py.write_text("D = 2\n", encoding="utf-8")
    readme.write_text("# doc\n", encoding="utf-8")
    py_items = [
        (repo / ".staging" / "lanes" / "l1" / "scripts" / "x.py", "", "X = 1\n"),
        (repo / ".staging" / "scripts" / "y.py", "", "Y = 2\n"),
        (base_py, "", "Z = 99\n"),
    ]
    fmap = {
        "scripts/pkg/base.py": (base_py, None),
        "scripts/pkg/disk_only.py": (disk_py, None),
        "README.md": (readme, None),
    }
    pmap = adr_inv._build_py_map(repo, fmap, py_items)
    got_map = (
        pmap["scripts/pkg/base.py"],
        pmap.get("scripts/pkg/disk_only.py"),
        "README.md" in pmap,
        "scripts/x.py" in pmap,
    )
    assert got_map == ("Z = 99\n", "D = 2\n", False, True)
    sample_tree = ast.parse(
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import typing_only\n"
        "else:\n    import runtime_alt\ndef fn():\n    import lazy_inside\n"
        "try:\n    import in_try\nexcept Exception:\n    import in_exc\n"
        "finally:\n    import in_fin\nclass C:\n    import in_cls\n"
    )
    cycle_nodes = adr_inv._iter_cycle_ast_nodes(sample_tree)
    imported = {a.name for n in cycle_nodes if isinstance(n, ast.Import) for a in n.names}
    assert {"runtime_alt", "in_try", "in_exc", "in_fin", "in_cls"}.issubset(imported)
    assert ("typing_only" in imported, "lazy_inside" in imported) == (False, False)
    assert adr_inv._has_import_cycle({"a": {"b"}, "b": {"c"}, "c": set()}) is None
    assert adr_inv._has_import_cycle({"a": {"b"}, "b": {"a"}}) == "b -> a"
    rule = {"scope_glob": "scripts/pkg/*.py"}
    cyc_files = {"scripts/pkg/a.py": "import pkg.b\n", "scripts/pkg/b.py": "import pkg.a\n"}
    cyc_e = adr_inv._check_forbid_import_cycle("ADR-0001", rule, cyc_files)
    syn_e = adr_inv._check_forbid_import_cycle("ADR-0001", rule, {"scripts/pkg/bad.py": "def (\n"})
    assert (len(cyc_e), "ciclo import" in cyc_e[0]["message"]) == (1, True)
    assert (len(syn_e), "SyntaxError" in syn_e[0]["message"]) == (1, True)


def test_adr_invariants_symbols_and_missing_decisions(tmp_path: Path) -> None:
    """Covers _check_require_symbol and missing-DECISIONS paths in evaluate_adr_invariants."""
    repo = tmp_path / "adr_sym"
    (repo / "scripts" / "pkg").mkdir(parents=True)
    sym_file = repo / "scripts" / "pkg" / "syms.py"
    sym_file.write_text(
        "import os as os_alias\nfrom pathlib import Path as P\n"
        "__all__ = ['EXPORTED_X']\n_LAZY_EXPORT_MAP: dict = {'LAZY_Y': ('m', 'y')}\n"
        "class MyCls:\n    pass\nasync def my_fn():\n    return 1\n",
        encoding="utf-8",
    )
    rel = "scripts/pkg/syms.py"
    fmap, pmap = {rel: (sym_file, None)}, {rel: sym_file.read_text(encoding="utf-8")}
    chk_sym = adr_inv._check_require_symbol
    syms = ("os_alias", "P", "EXPORTED_X", "LAZY_Y", "MyCls", "my_fn")
    assert all(chk_sym("ADR-1", {"path": rel, "symbol": sym}, fmap, pmap) == [] for sym in syms)
    miss = chk_sym("ADR-1", {"path": rel, "symbol": "NOPE"}, fmap, pmap)
    assert (len(miss), "mancante" in miss[0]["message"]) == (1, True)
    assert adr_inv.evaluate_adr_invariants(repo) == []
    del_errs = adr_inv.evaluate_adr_invariants(
        repo, overlay_ctx=(repo, repo / ".staging", ["DECISIONS.md"])
    )
    assert (len(del_errs), del_errs[0]["rule_id"]) == (1, "ADR-CHAIN-MISSING")
    (repo / ".agents" / "skills").mkdir(parents=True)
    (repo / "scripts" / "adr_engine.py").write_text("# stub\n", encoding="utf-8")
    hub_errs = adr_inv.evaluate_adr_invariants(repo)
    assert (len(hub_errs), "HUB_SOVEREIGN" in hub_errs[0]["message"]) == (1, True)


def test_transcript_compliance_metrics(tmp_path: Path) -> None:
    """Covers analyze_compliance decomposed call and event helpers."""
    assert tr_loc.analyze_compliance(tmp_path / "missing.jsonl")["passed"] is False
    tr_path = tmp_path / "transcript.jsonl"
    calls_1 = [
        _tc("c1", "manage_subagents", Action="list"),
        _tc("c2", "manage_task", action="status"),
        _tc("c3", "ask_question", q="ok?"),
        _tc("c4", "send_message", message="x" * 1900),
        _tc("c5", "write_file", Path="C:/NK Proget/Online/a.py"),
        _tc("c6", "run_command", CommandLine="python scripts/adr_engine.py --verify"),
    ]
    calls_2 = [_tc("c8", "ask_question", q="s?"), _tc("c9", "invoke_subagent", name="w1")]
    plan, usr = "PLANNER_RESPONSE", "USER_INPUT"
    brief_txt = "Intent Brief IB-20260401-CAFE01 Livello 0."
    records = [
        {"type": usr, "content": "Start task"},
        {"type": plan, "content": brief_txt, "tool_calls": calls_1},
        {"type": plan, "content": "", "tool_calls": [_tc("c7", "read_file", Path="no.py")]},
        {
            "type": "TOOL_RESULT",
            "tool_call_id": "c7",
            "status": "ERROR",
            "content": "FileNotFoundError",
        },
        {"type": usr, "content": "Next turn"},
        {"type": plan, "content": "", "tool_calls": calls_2},
    ]
    tr_path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    comp = tr_loc.analyze_compliance(tr_path)
    summary = (
        comp["passed"],
        comp["polling_list_calls"],
        comp["oversized_swarm_messages"],
        comp["visible_l0_ask_question_calls"],
        comp["silent_l0_ask_question_calls"],
        comp["blind_read_errors"],
        comp["subagent_delegations"],
    )
    assert summary == (False, 1, 1, 1, 1, 1, 1)
    ext_ok = comp["external_writes_outside_staging"] >= 1
    meta_ok = (
        ext_ok,
        "adr_engine.py" in comp["nk_scripts_invoked"],
        "IB-20260401-CAFE01" in comp["intent_brief_ids"],
    )
    assert meta_ok == (True, True, True)


def test_ste100_report_grounding_and_oracle_lock_handler(tmp_path: Path) -> None:
    """Covers verify_ste100_compliance, verify_report_grounding, and handle_oracle_lock."""
    md_doc = (
        "---\ntitle: test\n---\n<!-- multi\ncomment -->\n"
        "<yaml_metadata_card>\nfoo: bar\n</yaml_metadata_card>\n"
        "```python\nx = 1 - 2\n```\n| Col | Val |\n| --- | --- |\n| Item | Testo con - inciso |\n"
        "Prima riga lunga " + " ".join(["parola"] * 28) + ".\n"
    )
    ste = tr_og.verify_ste100_compliance(md_doc, max_sentence_words=25)
    has_dash = any("trattino spaziato" in v for v in ste["violations"])
    has_long = any("Frase troppo lunga" in v for v in ste["violations"])
    assert (ste["passed"], has_dash, has_long) == (False, True, True)
    g_root = tmp_path / "g_repo"
    rep_body = (
        "IB-20260401-DEAD01\n| scripts/real_tool.py | ok |\n"
        "Usa scripts/_internal/pkg/mod.py e scripts/ghost_fake.py.\n"
        "Lo script inesistente scripts/ignored_fake.py non esiste.\n"
    )
    idx_json = '{"modules": ["scripts/_internal/pkg/mod.py"]}'
    _write_files(
        g_root,
        {
            "scripts/real_tool.py": "X = 1\n",
            "scripts/_internal/pkg/mod.py": "Y = 2\n",
            "nk_genome/nk_registry_manifest.json": '{"scripts_index": {"real_tool.py": {}}}',
            "nk_tracking/internal_integrity_index.json": idx_json,
            "report.md": rep_body,
        },
    )
    manifest = g_root / "nk_genome" / "nk_registry_manifest.json"
    gr = tr_og.verify_report_grounding(g_root / "report.md", manifest_path=manifest)
    v_set, h_set = gr["verified_scripts"], gr["hallucinated_scripts"]
    checks = (
        gr["passed"],
        "real_tool.py" in v_set,
        "scripts/_internal/pkg/mod.py" in v_set,
        "ghost_fake.py" in h_set,
        "ignored_fake.py" in h_set,
    )
    assert checks == (False, True, True, True, False)
    lock_f = g_root / "nk_tracking" / "oracle_lock.json"
    res_fr, rc_fr = tr_og.handle_oracle_lock("freeze", g_root / "scripts", lock_f)
    res_vf, rc_vf = tr_og.handle_oracle_lock("verify", g_root / "scripts", lock_f)
    assert (rc_fr, res_fr["passed"], rc_vf, res_vf["passed"]) == (0, True, 0, True)
    # Fix L1-005/L5-004: non-dict manifest / null scripts_index + STE100 struct/work_line mutants
    for idx, bad_json in enumerate(("[]", '{"scripts_index": null}')):
        bad_m = tmp_path / f"bad_man_{idx}.json"
        bad_m.write_text(bad_json, encoding="utf-8")
        b_names: set[str] = set()
        b_rels: set[str] = set()
        tr_og._register_grounding_manifest(bad_m, b_names, b_rels)
        assert (b_names, b_rels) == (set(), set())
    ste_ok = tr_og.verify_ste100_compliance("Prima frase\nseconda parte.\n| | Celle ok\n", 25)
    assert (ste_ok["passed"], ste_ok["checked_sentences"]) == (True, 2)


def test_repo_mapper_facade_staging_polyglot_and_cache(tmp_path: Path) -> None:
    """Covers generator.py and symbol_extractor.py on facades, staging, TS, and cache."""
    repo = tmp_path / "map_repo"
    leaf_py = (
        "TOP_CONST = 42\nclass BaseSvc:\n    TAG: str = 'v1'\n    UPPER_V = 1\n    lower_v = 2\n"
        "class ChildSvc(BaseSvc):\n    def run(self) -> int:\n        return helper_fn()\n"
        "def helper_fn() -> int:\n    return TOP_CONST\n"
    )
    app_ts = (
        "export interface Item { id: string; }\nexport type Mode = 'a' | 'b';\n"
        "export enum Status { OK }\nexport class ApiClient {\n"
        "  public async fetchItem(id: string): Promise<Item> {\n    return fmt(id);\n  }\n}\n"
        "export const fmt = (id: string) => ({ id });\n"
    )
    facade_py = (
        "from _internal.demo_pkg import ChildSvc\n"
        "_LAZY_EXPORT_MAP = {'helper_fn': ('_internal.demo_pkg.leaf', 'helper_fn')}\n"
    )
    _write_files(
        repo,
        {
            "scripts/_internal/empty_pkg/__init__.py": "",
            "scripts/_internal/demo_pkg/leaf.py": leaf_py,
            "scripts/_internal/demo_pkg/__init__.py": "from .leaf import ChildSvc, helper_fn\n",
            "scripts/demo_facade.py": facade_py,
            "scripts/obsolete.py": "OLD = 1\n",
            ".staging/scripts/staged_new.py": "def staged_fn():\n    return 9\n",
            ".staging/.deleted_files.json": json.dumps({"deleted_files": ["scripts/obsolete.py"]}),
            "frontend/app.ts": app_ts,
        },
    )
    cfg = RepoMapConfig(
        focal_files=["scripts/demo_facade.py"],
        polyglot=True,
        max_tokens=4000,
        cache_dir=str(tmp_path / "rm_cache.json"),
    )
    r1, r2 = (
        RepoMapGenerator.generate(repo, config=cfg),
        RepoMapGenerator.generate(repo, config=cfg),
    )
    assert r1.files_scanned >= 5 and r2.cached_hits >= 4
    map_flags = ("ChildSvc" in r1.content, "staged_fn" in r1.content, "obsolete.py" in r1.content)
    assert map_flags == (True, True, False)
    se_src = (
        "mod_low = 5\nclass S:\n    UPPER_V = 1\n    lower_v = 2\n"
        "    _PRIV = 3\n    X = 4\n    TAG: str = 'a'\n    A, B = 1, 2\n"
    )
    se = SymbolExtractor("m.py", se_src.splitlines(keepends=True))
    se.visit(ast.parse(se_src))
    consts = {n.name for n in se.graph.nodes.values() if n.symbol_type.value == "CONSTANT"}
    assert consts == {"mod_low", "UPPER_V", "_PRIV", "X", "TAG"}
    fac_p = repo / "scripts" / "demo_facade.py"
    _, _, fac_calls, _ = rm_gen.extract_python_module_symbols(
        fac_p, "scripts/demo_facade.py", fac_p.read_text(encoding="utf-8"), root_dir=repo
    )
    assert any("helper_fn" in cs for cs in fac_calls.values())
    ctx = rm_gen._FacadeCollectCtx([repo / "scripts"], "scripts/demo_facade.py", {}, [], {}, {})
    res_fn, mod = rm_gen._resolve_and_parse_internal_subfile, "_internal.demo_pkg.leaf"
    dedup = (res_fn(mod, {"ChildSvc"}, ctx) is not None, res_fn(mod, {"ChildSvc"}, ctx) is None)
    assert dedup == (True, True) and res_fn(mod, None, ctx) is not None
    mg = SymbolGraph()
    rm_gen._restore_cached_file_entry({"nodes": [{"bad": 1}], "edges": ["bad"]}, mg, {})
    assert (len(mg.nodes), len(mg.edges)) == (0, 0)


def test_sast_call_checks_and_polyglot_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Covers sast_call_checks, starred subprocess fix, yaml loaders, and polyglot bin."""
    bad_src = (
        "import importlib, operator, os, pickle, subprocess, sys, yaml, inspect, pty, asyncio\n"
        "from functools import partial\nfrom pathlib import Path\n"
        "def run_bad(cur, q, args):\n"
        "    eval('1')\n    importlib.import_module('os')\n"
        "    operator.attrgetter('__globals__')\n    partial(os.system)\n"
        "    __import__('subprocess')\n    getattr(os, 'system')\n"
        "    open('../secret.txt')\n    Path('%TEMP%/x.txt').joinpath('../y')\n"
        "    os.path.join('..', 'z')\n    pty.spawn('sh')\n"
        "    asyncio.create_subprocess_shell('id')\n    os.system('echo hi')\n"
        "    pickle.loads(b'x')\n    subprocess.run(['ls'], shell=True)\n"
        "    subprocess.Popen(*args)\n    yaml.load('a: 1')\n"
        "    yaml.load('a: 1', Loader=yaml.Loader)\n    yaml.load_all('a: 1')\n"
        "    yaml.unsafe_load('a: 1')\n    sys.modules.get('os')\n"
        "    sys.modules.get('pytest')\n    inspect.currentframe()\n"
        "    cur.execute(f'SELECT * FROM t WHERE id={q}')\n"
    )
    chk = SASTConstructChecker(target_file="scripts/sample_prod.py")
    chk.visit(ast.parse(bad_src))
    msgs = " ".join(v.message for v in chk.violations)
    flags = ("yaml.load" in msgs, "sys.modules.get" in msgs, "SQL" in msgs, "starred *args" in msgs)
    assert flags == (True, True, True, True)
    safe_yaml = (
        "import yaml\nyaml.load('a: 1', Loader=yaml.SafeLoader)\n"
        "yaml.load('a: 1', Loader=yaml.CSafeLoader)\nyaml.load('a: 1', yaml.SafeLoader)\n"
        "yaml.load('a: 1', Loader=get_mod().SafeLoader)\n"
    )
    safe_chk = SASTConstructChecker(target_file="scripts/safe_yaml.py")
    safe_chk.visit(ast.parse(safe_yaml))
    assert safe_chk.violations == []
    with pytest.raises(ValueError, match="non supportato"):
        pg_ad.resolve_adapter_binary("unknown_tool", tmp_path)
    fe_proj, bin_name = tmp_path / "fe_proj", ("tsc.cmd" if os.name == "nt" else "tsc")
    _write_files(
        fe_proj, {"frontend/package.json": "{}", f"frontend/node_modules/.bin/{bin_name}": "x"}
    )
    nm_res = (fe_proj / "frontend" / "node_modules").resolve()
    exp_bin, cand_fn = nm_res / ".bin" / bin_name, pg_ad._resolve_js_bin_candidate
    assert pg_ad.resolve_adapter_binary("tsc", fe_proj) == str(exp_bin)
    got_c = (cand_fn(nm_res / ".bin" / "no", nm_res), cand_fn(nm_res / ".bin", nm_res))
    assert (got_c, cand_fn(exp_bin, nm_res)) == ((None, None), str(exp_bin))
    monkeypatch.setattr(pg_ad, "is_reparse_entry", lambda _p: True)
    assert cand_fn(exp_bin, nm_res) is None


def test_quality_diff_tautologies_and_megatest() -> None:
    """Covers _is_tautological_assert and check_test_file_anti_megatest."""
    taut = (
        "assert True\nassert 1 + 1 == 2\nassert x or True\nassert x or 1\nassert x or not x\n"
        "assert x == x\nassert verdict in ('allow', 'deny')\nassert isinstance(flag, bool)"
    ).splitlines()
    non_taut = ("assert x == y", "assert x and True", "assert x or False", "assert x or 0")
    assert all(qdr._is_tautological_assert(ast.parse(c).body[0]) for c in taut)  # type: ignore[arg-type]
    assert not any(qdr._is_tautological_assert(ast.parse(c).body[0]) for c in non_taut)  # type: ignore[arg-type]
    test_src = (
        "from unittest.mock import MagicMock as MM\nclass TestDemo:\n"
        "    def test_bad(self):\n        m = MM()\n        assert m == m\n"
        "def test_exempt():\n    assert True\n"
    )
    ex = ["tests/test_demo.py::test_exempt"]
    q_viols = qdr.check_test_file_anti_megatest(
        ast.parse(test_src), test_src, "tests/test_demo.py", ex
    )
    assert {"QD-TEST-MOCK-NO-SPEC", "QD-TAUTOLOGICAL-ASSERT"}.issubset({v.rule_id for v in q_viols})
    assert all(v.symbol_name != "test_exempt" for v in q_viols)


def test_fi_h5_night_queue_quarantine_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FI-H5: verifies active_queue quarantine preserves healthy queues and fail-closed load."""
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(tmp_path / "active_queue.json"))
    req = {"quarantine_corrupt_queue_file", "list_queue_archives_safe", "acquire_lock_mutex_state"}
    assert req.issubset(set(ol.__all__))
    repo, kf = tmp_path / "fi_h5_active", tmp_path / "fi_h5_act.key"
    repo.mkdir()
    r0 = nqs.quarantine_corrupt_queue_file(repo, key_path=kf)
    assert r0 == {"quarantined": False, "status": "ABSENT"}
    st = _make_queue_state("q_active", "cid_act", "RUNNING", ["lane_a"], [], 200.0)
    nqs.save_queue_state(repo, st, key_path=kf)
    r1 = nqs.quarantine_corrupt_queue_file(repo, key_path=kf)
    assert r1 == {"quarantined": False, "status": "HEALTHY"}
    qp, loaded = nqs.resolve_queue_path(repo), nqs.load_queue_state(repo, key_path=kf)
    assert (qp.is_file(), loaded is not None and loaded["queue_id"] == "q_active") == (True, True)
    qp.write_text("{corrupt_json", encoding="utf-8")
    with pytest.raises(ValueError, match="corrotto"):
        nqs.load_queue_state(repo, key_path=kf)
    qr = nqs.quarantine_corrupt_queue_file(repo, key_path=kf)
    q_flags = (qr["quarantined"], Path(qr["quarantine_path"]).is_file(), qp.exists())
    assert q_flags == (True, True, False)


def test_fi_h5_night_queue_archives_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FI-H5: verifies corrupt archives are quarantined without poisoning healthy archives."""
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(tmp_path / "active_queue.json"))
    repo, kf = tmp_path / "fi_h5_arch", tmp_path / "fi_h5_arch.key"
    repo.mkdir()
    assert nqs.list_queue_archives_safe(repo, key_path=kf) == {"healthy": [], "quarantined": []}
    for idx in (1, 2):
        st = _make_queue_state(f"q_{idx}", f"cid_{idx}", "COMPLETED", [], [f"l{idx}"], 100.0 + idx)
        nqs.save_queue_state(repo, st, key_path=kf)
        arch_p = nqs.archive_queue_state(repo, key_path=kf)
        assert arch_p is not None and arch_p.is_file()
    arch_dir = nqs.resolve_queue_path(repo).parent / "queue_archives"
    bad_json, bad_hmac = arch_dir / "bad_syntax.json", arch_dir / "bad_hmac.json"
    bad_json.write_text("{broken", encoding="utf-8")
    bad_hmac.write_text(
        json.dumps({"queue_id": "tampered", "conv_id": "c1", "queue_hmac": "0" * 64}),
        encoding="utf-8",
    )
    peek = nqs.list_queue_archives_safe(repo, key_path=kf, quarantine_corrupt=False)
    assert (len(peek["healthy"]), len(peek["quarantined"]), bad_json.is_file()) == (2, 2, True)
    cleaned = nqs.list_queue_archives_safe(repo, key_path=kf, quarantine_corrupt=True)
    assert (len(cleaned["healthy"]), len(cleaned["quarantined"])) == (2, 2)
    q_items = cleaned["quarantined"]
    assert all(it["quarantined"] and Path(it["quarantine_path"]).is_file() for it in q_items)
    after = nqs.list_queue_archives_safe(repo, key_path=kf, quarantine_corrupt=True)
    a_flags = (len(after["healthy"]), after["quarantined"], bad_json.exists(), bad_hmac.exists())
    assert a_flags == (2, [], False, False)


def test_fi_h5_oracle_lock_corrupt_entries_isolated(tmp_path: Path) -> None:
    """FI-H5: verifies oracle_lock_verify isolates corrupt JSON, bad digests, keys, and escapes."""
    target_dir = tmp_path / "src_target"
    target_dir.mkdir()
    good_f, mod_f = target_dir / "good.py", target_dir / "modified.py"
    good_f.write_text("A = 1\n", encoding="utf-8")
    mod_f.write_text("B = 1\n", encoding="utf-8")
    lock_file = tmp_path / "oracle_lock.json"
    lock_file.write_text("{not_valid_json", encoding="utf-8")
    corrupt_res = ol.verify_oracle_lock_manifest(lock_file, target_dir)
    assert (corrupt_res["passed"], corrupt_res["status"]) == (False, "FAIL: oracle_lock corrupt")
    good_sha = ol.compute_lf_sha256(good_f)
    mixed_files: Dict[str, Any] = {
        "good.py": good_sha,
        "bad_none.py": None,
        "bad_int.py": 12345,
        "../../outside_escape.py": "a" * 64,
        "null\x00key.py": "b" * 64,
        "modified.py": "c" * 64,
    }
    raw_man = {"target": "src_target", "files": mixed_files, "combined_sha256": "d" * 64}
    lock_file.write_text(json.dumps(raw_man), encoding="utf-8")
    mix_res = ol.verify_oracle_lock_manifest(lock_file, target_dir)
    mm = mix_res["mismatches"]
    exp_mm = set(
        "invalid_digest:bad_none.py invalid_digest:bad_int.py "
        "escaped:../../outside_escape.py modified:modified.py".split()
    )
    assert mix_res["passed"] is False and exp_mm.issubset(set(mm))
    k_flags = (any(m.startswith("invalid_key:") for m in mm), any("good.py" in m for m in mm))
    assert k_flags == (True, False)
    direct_mm: list[str] = []
    no_rep, no_eol, scan_one = (
        lambda _p: False,
        lambda _p, _s: False,
        lambda _p: {"good.py": good_sha},
    )
    ops = olv.OracleVerifyOps(no_rep, ol.compute_lf_sha256, no_eol, scan_one)
    saved_bad = {"files": {123: "a" * 64, "good.py": good_sha}, "combined_sha256": "a" * 64}
    olv._validate_oracle_entries_and_combined(
        target_dir, saved_bad, {"good.py": good_sha}, direct_mm, ops
    )
    assert "invalid_key:123" in direct_mm


def test_fi_h5_night_queue_missing_key_and_rapid_quarantine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix L3-003/L6-006: missing key or OSError never quarantines; 3x rapid quarantine unique."""
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(tmp_path / "active_queue.json"))
    repo, kf, miss_kf = tmp_path / "q_key", tmp_path / "real.key", tmp_path / "missing.key"
    repo.mkdir()
    s1 = _make_queue_state("q1", "c1", "COMPLETED", [], ["l1"], 10.0)
    s2 = _make_queue_state("q2", "c2", "RUNNING", ["l2"], [], 20.0)
    nqs.save_queue_state(repo, s1, key_path=kf)
    arch_p = nqs.archive_queue_state(repo, key_path=kf)
    nqs.save_queue_state(repo, s2, key_path=kf)
    qp = nqs.resolve_queue_path(repo)
    with pytest.raises(ValueError, match="Chiave HMAC"):
        nqs.quarantine_corrupt_queue_file(repo, key_path=miss_kf)
    with pytest.raises(ValueError, match="Chiave HMAC"):
        nqs.list_queue_archives_safe(repo, key_path=miss_kf)
    assert (qp.is_file(), arch_p is not None and arch_p.is_file()) == (True, True)
    orig_rt = Path.read_text

    def _busy_rt(self: Path, *a: Any, **k: Any) -> str:
        if self.name == "active_queue.json":
            raise PermissionError("busy")
        return orig_rt(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", _busy_rt)
    with pytest.raises(PermissionError, match="busy"):
        nqs.quarantine_corrupt_queue_file(repo, key_path=kf)
    monkeypatch.setattr(Path, "read_text", orig_rt)
    assert qp.is_file()
    q_paths = []
    for idx in range(3):
        qp.write_text(f"{{bad_{idx}", encoding="utf-8")
        q_paths.append(nqs.quarantine_corrupt_queue_file(repo, key_path=kf)["quarantine_path"])
    assert len(set(q_paths)) == 3 and all(Path(p).is_file() for p in q_paths)
    qp.write_text("{corrupt_no_key", encoding="utf-8")
    q_nk = nqs.quarantine_corrupt_queue_file(repo, key_path=miss_kf)
    nk_flags = (q_nk["quarantined"], Path(q_nk["quarantine_path"]).is_file(), qp.exists())
    assert nk_flags == (True, True, False)


def test_fi_h5_oracle_lock_mutex_contention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FI-H5 + L1-002: mutex contention, atomic gov-seal under mutex, and sibling/mutex mutants."""
    target_dir = tmp_path / "mtx_repo" / "scripts"
    target_dir.mkdir(parents=True)
    good_f, sib_f = target_dir / "good.py", target_dir.parent / "sib.py"
    good_f.write_text("A = 1\n", encoding="utf-8")
    sib_f.write_text("S = 2\n", encoding="utf-8")
    sha, held, seal_in_lock = ol.compute_lf_sha256(good_f), [False], [False]
    orig_seal = olv.write_governance_lock_seal

    def _spy_seal(*a: Any, **kw: Any) -> Dict[str, Any]:
        seal_in_lock[0] = held[0]
        return orig_seal(*a, **kw)

    monkeypatch.setattr(olv, "_lock_mutex", lambda _p: _fake_mutex(held=held))
    monkeypatch.setattr(olv, "write_governance_lock_seal", _spy_seal)
    gov_lock = tmp_path / "mtx_repo" / "nk_tracking" / "governance_lock.json"
    gov_res = ol.write_oracle_lock_manifest(
        gov_lock, target_dir, {"good.py": sha}, sign_hmac=True, hmac_key_path=tmp_path / "gov.key"
    )
    gov_flags = (gov_res["passed"], gov_res.get("hmac_status"), seal_in_lock[0], held[0])
    assert gov_flags == (True, "VERIFIED", True, False)
    h_ok, acq_ok, err_ok = ol.acquire_lock_mutex_state(target_dir)
    ol.release_win32_mutex(h_ok)
    monkeypatch.setattr(ol.sys, "platform", "linux")
    posix_mtx = ol.acquire_lock_mutex_state(target_dir)
    monkeypatch.setattr(ol.sys, "platform", "win32")
    monkeypatch.setattr(ol, "create_or_open_named_mutex", lambda *_a, **_k: (None, False, "to"))
    got_mtx = (acq_ok, err_ok, posix_mtx, ol.acquire_lock_mutex_state(target_dir))
    assert got_mtx == (True, None, (None, True, None), (None, False, "to"))
    live_m, ops, bound = {}, ol._current_verify_ops(), target_dir.parent.resolve()
    rels: tuple[Any, ...] = (123, "../a\x00b", "good.py", "../sib.py", "../sib.py", "../../x.py")
    sib_fn = olv._resolve_single_sibling_hash
    sib_res = [sib_fn(target_dir, bound, rel, live_m, ops) for rel in rels]
    rep_ops = olv.OracleVerifyOps(
        lambda _p: True, ol.compute_lf_sha256, lambda _p, _s: False, lambda _p: {}
    )
    rep_err = sib_fn(target_dir, bound, "../sib.py", {}, rep_ops)
    exp_sib = ([None, None, None, None, None, "escaped:../../x.py"], True, "reparse:../sib.py")
    assert (sib_res, "../sib.py" in live_m, rep_err) == exp_sib
    monkeypatch.setattr(olv, "_lock_mutex", lambda _p: _fake_mutex(err=TimeoutError("busy")))
    new_lock = tmp_path / "never_written_lock.json"
    v_cont = ol.verify_oracle_lock_manifest(gov_lock, target_dir)
    w_cont = ol.write_oracle_lock_manifest(new_lock, target_dir, {"good.py": sha})
    c_flags = (v_cont["passed"], v_cont["status"], w_cont["passed"], new_lock.exists())
    assert c_flags == (False, "FAIL: oracle_lock mutex", False, False)
