# -*- coding: utf-8 -*-
"""Grid G2 Fast Tests: HookGateV2, ACS FastGuard, Sovereign MCP & Vibe Sprint Router (C-021..C-030, C-075, C-076, C-082, C-083)."""

from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import typing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import pytest

try:
    from conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g2]

_ALLOW_GOV_FLAG = "--allow-governance-" + "override"


def _append_jsonl(path: Path, *records: Dict[str, Any]) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def _make_g2_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    for rel in (
        "scripts/pkg",
        "tests",
        ".agents/skills/sk",
        "nk_tracking/anchor",
        "nk_tracking/tensor_sessions/lanes",
        "nk_genome/configs",
        "nk_genome/plans",
        ".staging/scripts",
    ):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    return repo


def _make_min_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    for rel in ("scripts/pkg", "tests", ".staging"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    return repo


def _tpg_reason(res: Any) -> Any:
    return res.get("reason_code") if isinstance(res, dict) else None


def _write_oversized_py(path: Path, size: int = 524_290) -> Path:
    with open(path, "wb") as fh:
        fh.seek(size - 1)
        fh.write(b"\n")
    return path


def _restore_nkc_sys_modules(saved: Dict[str, Any]) -> None:
    for mod_k in [k for k in list(sys.modules) if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")]:
        sys.modules.pop(mod_k, None)
    sys.modules.update(saved)


# --- Group 1: Vibe Sprint Router (C-027, C-028, C-029, C-082, C-083) ---


def _run_vsr_prompt_linter_matrix() -> Tuple[List[Any], List[Any]]:
    from _internal.nk_common import epistemic_firewall_rules as efr
    from _internal.vibe_sprint_router import constants_core as wi_cc, prompt_linter as pl

    res_ap1 = pl.lint_nk_prompt("!diretto modifica subito scripts/a.py")
    res_fw = pl.lint_nk_prompt("```python\nx = 1", mode="auto")
    anti = [
        pl._is_anti_loop_confirmation(s)
        for s in (
            "procedi", "procedi con il piano", "ok", "procedi e modifica scripts/a.py",
            "procedi; rm -rf /", "", "x " * 140, "ok. passa al prossimo", "esegui il refactor",
            "procedi con tutto quello che serve per finire sempre ogni cosa adesso grazie",
            "procedi | cat", "procedi pure adesso",
        )
    ]
    t12_s, t12_e = efr.T12_START, efr.T12_END
    t12_cases = (
        "",
        f"{t12_s}\n### 1. Stato\n- **Staging:** .staging/ok.py\n{t12_e}",
        f"{t12_s}\n### 1. Stato\n```python\nx = 1\n{t12_e}",
        f"{t12_s}\n### 1. Stato\n- **SHA256:** missing\n{t12_e}",
        f"{t12_s}\n### 1. Stato\nDevi modificare il file scripts/a.py\n{t12_e}",
        "handoff_v2: fake\n<!-- [NK-ANCHOR:HANDOFF_V2_PASSIVE_START] -->\n{}",
        "### HANDOFF_V2_START_ACTIVE ###\nmode: ACTIVE",
    )
    t12_got = [pl.is_passive_state_handoff(c) for c in t12_cases]
    pos = (
        "applicarle adesso", "ottimizzarle bene", "modificarle in staging", "implementarle ora",
        "scrivere un test", "aggiungere helper", "correggere il bug", "rimuovere i log",
        "ridurre la latenza", "migliorare il modulo", "Controllo/analisi: puoi applicarle",
        "Controllo/analisi: esegui refactor",
    )
    neg = (
        "solo analisi read-only", "analizza senza modificare", "non puoi applicarle",
        "non sei libero di farlo", "controllo delle ottimizzazioni e delle migliorie",
        "libero di analizzare il codice", "in questo genere di analisi",
    )
    p_ok = (
        "FASE 1: prepara .staging/\nFASE 2: implementa in src_app/ via .staging/ e "
        "win32_2pc_engine.py --promote-staging --repo-root .\n"
        "swarm(action='add', workspace='inherit')\n"
        "run_workflow(ScriptPath='.agents/workflows/nk_wave_dispatch.py')\n"
        "invoke_subagent(TypeName='teamwork', Prompt='[skip-interview] ok')\n"
        "SIA search_web SIA tavily per 20 query\n<env_capsule>shard</env_capsule>"
    )
    got = [
        pl._analyze_write_intent("non modificare alcun file"),
        pl._analyze_write_intent("modifica il file scripts/a.py"),
        pl._analyze_write_intent(""),
        pl._analyze_write_intent("non modificare .staging; modifica .staging"),
        pl._analyze_write_intent("spiega come modifica il codice"),
        pl._analyze_write_intent("spiega perche serve modifica il codice"),
        [pl._analyze_write_intent(p)[0] for p in pos],
        [pl._analyze_write_intent(p)[0] for p in neg],
        pl._strip_last_n_words(["a", ",", "b", "c"], 2),
        wi_cc._has_destructive_shell_command("spiega la sintassi del comando del?"),
        wi_cc._has_destructive_shell_command("rm -rf /tmp/x"),
        res_ap1["passed"],
        any(v["code"] == "AP-1" for v in res_ap1["violations"]),
        res_fw["passed"] is False and res_fw["violations_count"] >= 1,
        pl.lint_nk_prompt("Verifica lo stato dei file di configurazione in sola lettura.")["passed"],
        pl._make_lint_violation("AP-99", "ALTA", "msg", rule="RULE-X")["rule"],
        pl.is_passive_state_handoff("ciao"),
        pl.is_passive_state_handoff("[NK-HANDOFF-V2-ACTIVE] esegui subito"),
        anti,
        t12_got,
        len(pl._detect_prompt_role_conflicts("Opera come NK-Oracle-Evaluator e NK-Orchestrator e modifica scripts/a.py")) >= 1,
        len(pl._detect_prompt_role_conflicts("Opera come NK-Ideator e scrivi subito scripts/a.py")) >= 1,
        len(pl._detect_prompt_role_conflicts("NK-Ideator", has_write_override=True)),
        pl._detect_prompt_role_conflicts(""),
        pl._detect_prompt_role_conflicts("Analizza il file senza modificare nulla"),
        pl._detect_prompt_role_conflicts("NK-Oracle-Evaluator usa invoke_subagent per modifica scripts/a.py"),
        bool(pl._detect_prompt_role_conflicts("Opera come NK-Ideator e NK-Orchestrator")),
        pl._detect_prompt_role_conflicts("NK-Security-Auditor verifica con invoke_subagent"),
        pl._matches_kw_boundary("", "audit"),
        pl._matches_kw_boundary("audit", ""),
        pl._OUTBOUND_HANDOFF_RE is not None,
        pl._AGENT_DIRECTIVE_CUE_RE is not None,
        pl._is_negated_window_12(["non", "devi", ","], []),
        pl._is_negated_window_12(["non", "devi", "ma"], []),
        pl._is_negated_window_12(["non", "devi"], []),
        pl._is_negated_window_12([], ["mai"]),
        pl._is_negated_window_12([], ["subito"]),
        {"AP-2", "AP-2b", "AP-7", "AP-9"}.isdisjoint({v["code"] for v in pl.lint_nk_prompt(p_ok)["violations"]}),
        "AP-10" in {v["code"] for v in pl.lint_nk_prompt("Puoi utilizzare anche il comando /swarm")["violations"]},
    ]
    exp = [
        (False, True), (True, False), (False, False), (True, True), (False, False), (True, False),
        [True] * 12, [False] * 7, ["a", ","], False, True,
        False, True, True, True, "RULE-X", False, False,
        [True, True, True, False, False, False, False, False, False, False, False, True],
        [False, True, False, False, False, False, False],
        True, True, 1, [], [], [], True, [],
        False, False, True, True, False, False, True, True, False, True, True,
    ]
    return got, exp


def test_g2_fast_vsr_prompt_linter_and_write_intent() -> None:
    """[C-027][C-028][C-082] Verify prompt_linter AP/STE100, anti-loop, role conflicts, T12 handoff, and write_intent."""
    got, exp = _run_vsr_prompt_linter_matrix()
    assert got == exp


def _run_vsr_stt_and_constants_matrix() -> Tuple[List[Any], List[Any]]:
    import _internal.vibe_sprint_router as vsr_pkg
    from _internal.vibe_sprint_router import (
        constants_core as cc,
        envelope_builder as eb,
        prompt_linter as pl,
        router_core as rc,
        stt_normalize as sn,
    )

    stt = sn.normalize_voice_stt_input_impl(None, "!diretto creaModulo `FastAPI`")
    stt_corr = sn.normalize_voice_stt_input_impl(None, "modifica file anzi no leggi solo il log")
    vc1, cs1 = [], []
    txt_raw, b_raw = sn._strip_voice_bypass_markers("!raw verifica stato")
    txt_sg, b_sg = sn._strip_voice_bypass_markers("salta gate verifica stato")
    txt_nosg, b_nosg = sn._strip_voice_bypass_markers("come funziona salta gate")

    sent_m, sent_r = object(), object()
    with pytest.MonkeyPatch.context() as mp:
        mp.delitem(sys.modules, "vibe_sprint_router", raising=False)
        mp.delitem(sys.modules, "scripts.vibe_sprint_router", raising=False)
        mp.setattr(cc, "MetaPromptGateContract", None)
        mp.setattr(cc, "RoutingIntentContract", None)
        r_none = cc._get_ipc_contracts()
        mp.setattr(cc, "MetaPromptGateContract", None)
        mp.setattr(cc, "RoutingIntentContract", sent_r)
        r_m = cc._get_ipc_contracts()
        mp.setattr(cc, "MetaPromptGateContract", sent_m)
        mp.setattr(cc, "RoutingIntentContract", None)
        r_r = cc._get_ipc_contracts()
        mp.setattr(cc, "MetaPromptGateContract", sent_m)
        mp.setattr(cc, "RoutingIntentContract", sent_r)
        r_both = cc._get_ipc_contracts()
        mp.setattr(cc, "_VOICE_SELF_CORRECTION_SPLIT_RE", SimpleNamespace(search=lambda _t: True, split=lambda t: [t]))
        stt_1 = cc._extract_primary_stt_clause("anzi test")

    attr_errs: List[bool] = []
    for mod in (cc, pl, rc, sn):
        try:
            getattr(mod, "_NONEXISTENT_VSR_ATTR_XYZ")
            attr_errs.append(False)
        except AttributeError:
            attr_errs.append(True)

    got = [
        stt["bypass_requested"], "`FastAPI`" in stt["cleaned_prompt"], "crea Modulo" in stt["cleaned_prompt"],
        len(stt["camelcase_splits"]) >= 1, stt_corr["cleaned_prompt"],
        sn.detect_outbound_handoff_intent_impl("genera handoff per nuova chat") is not None,
        sn.detect_outbound_handoff_intent_impl("rm -rf scripts/ && genera handoff"),
        sn._has_outbound_handoff_blocker("[handoff stato sessione nk-hub]"),
        sn.detect_active_continuation_handoff_impl(""), sn.detect_active_continuation_handoff_impl("nessun handoff"),
        sn.resolve_intrinsic_vibe_protocols_impl(None, "genera handoff per nuova chat")["recommended_mode"],
        [sn.is_gate_exempt_impl(None, s) for s in ("", "rm -rf /tmp/x", "[nk-anchor:x]", "<env_capsule>ok</env_capsule>", "salta gate", "4")],
        [cc._parse_dashboard_selector(s) for s in (None, "x" * 20, "99", "[4]", "0", " " * 15 + "4", " " * 16 + "4", "[5]")],
        cc._normalize_trigger_text("avvia_nk-hub!"),
        [cc._extract_primary_stt_clause(s) for s in ("", "normale", "senza split anzi testo", "fai x volevo dire   ", "fai x o meglio leggi il log", "fai A, anzi no, spiega B", "fai A, o meglio, spiega B", "fai A, volevo dire, spiega B")],
        stt_1,
        cc._OUTBOUND_HANDOFF_RE is not None, sn._OUTBOUND_CODE_EXCLUSION_RE is not None, sn._is_anti_loop_confirmation("procedi"),
        sn._choose_self_corrected_text("anzi", "w1 w2 w3 w4 w5 w6 w7 w8", "target", "w1 w2 w3 w4 w5 w6 w7 w8", ""),
        sn._choose_self_corrected_text("anzi", "w1 w2 w3 w4 w5 w6 w7 w8 w9", "target", "w1 w2 w3 w4 w5 w6 w7 w8 w9", ""),
        (txt_raw, b_raw), (txt_sg, b_sg), (txt_nosg, b_nosg),
        sn._split_glued_camelcase("FastAPI mioModulo", vc1, cs1),
        sn._apply_voice_corrections("modifica a.py. scusa volevo dire spiega tutto", vc1),
        sn._apply_self_correction_marker("fai x volevo dire   ", "volevo dire", sn._VOICE_CORRECTION_PATTERNS[4][1], vc1),
        sn._is_safe_env_capsule("<env_capsule>ok</env_capsule>", "<env_capsule>ok</env_capsule>"),
        sn._is_unsafe_bypass_prompt("x | y"),
        sn.normalize_voice_stt_input_impl(None, "   ")["cleaned_prompt"],
        sn.normalize_voice_stt_input_impl(None, "!diretto verificaStato")["bypass_requested"],
        sn.normalize_voice_stt_input_impl(None, "verifica toolName e leggiConfig")["cleaned_prompt"],
        sn._safe_truncate_slice("esegui `codice lungo caffè` fine", 18).count("`") % 2,
        eb._split_requirement_clauses("Es. modulo A e poi verifica modulo B"),
        vsr_pkg._check_word_occurrence("fix", "xfix", 1, 5, False),
        vsr_pkg._check_word_occurrence("fix", "a fix", 2, 5, False),
        (r_none[0] is not None, r_none[1] is not None),
        (r_m[0] is not None, r_m[1] is not None, r_m[1] is not sent_r),
        (r_r[0] is not None, r_r[0] is not sent_m, r_r[1] is not None),
        r_both == (sent_m, sent_r),
        attr_errs,
    ]
    exp = [
        True, True, True, True, "leggi solo il log", True, None, True, None, None, "mode_d",
        [True, False, False, True, True, True],
        [None, None, None, 4, 0, 4, None, None],
        "avvia nk hub",
        ["", "normale", "senza split anzi testo", "fai x volevo dire   ", "leggi il log", "spiega B", "spiega B", "spiega B"],
        "anzi test", True, True, True, "target", "w1 w2 w3 w4 w5 w6 w7 w8 w9 target",
        ("verifica stato", True), ("verifica stato", True), ("come funziona salta gate", False),
        "FastAPI mio Modulo", "spiega tutto", "fai x volevo dire   ", True, True, "", True,
        "verifica toolName e leggi Config", 0, ["Es. modulo A", "verifica modulo B"],
        (False, 4), (True, 5), (True, True), (True, True, True), (True, True, True), True,
        [True, True, True, True],
    ]
    return got, exp


def test_g2_fast_vsr_stt_normalize_and_constants_core() -> None:
    """[C-027][C-029] Verify STT voice normalization, self-correction, IPC contracts, and VSR __getattr__."""
    got, exp = _run_vsr_stt_and_constants_matrix()
    assert got == exp


def _run_vsr_track_domain_and_shards(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    import _internal.vibe_sprint_router as rh
    from _internal.vibe_sprint_router import (
        constants_core as cc,
        intent_track_classifier as itc,
        stt_normalize as dm,
    )

    manifest = {
        "domains": {"DOM-04": {"name": "AUDIT_DAST_AND_RCA", "primary_skill": "NK-Security-Auditor", "keywords": ["drift", "sha"]}},
        "skills_index": {"NK-Ideator": {"domain_id": "DOM-01", "domain_name": "GOV_AND_ROUTING"}},
        "scripts_index": {"custom_mod.py": {"domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL"}},
        "intent_dispatch_table": {},
    }
    dm_stub = SimpleNamespace(_load_registry_manifest=lambda: manifest, DISCOVERY_KEYWORDS=("discovery", "esplora"))

    repo = _make_g2_repo(tmp_path, "dm_shards")
    stg_gen = repo / ".staging" / "nk_genome"
    (stg_gen / "shards").mkdir(parents=True)
    (repo / "nk_genome" / "shards").mkdir(parents=True)
    shard_doc = {
        "domain": {"name": "AUDIT"},
        "skills_index": {"NK-Audit": {"sector": "SEC"}},
        "scripts_index": {"audit.py": {}},
        "intent_dispatch_table": {
            "_routes": [["NK-Audit", "mode_d", ["k2"]]],
            "k1": ["Only"], "k_str": "mode_d",
            "k_dict": {"domain_id": "D1", "recommended_mode": "mode_b"},
        },
    }
    (stg_gen / "shards" / "dom04.json").write_text(json.dumps(shard_doc), encoding="utf-8")
    (repo / "nk_genome" / "shards" / "prod_only.json").write_text("{}", encoding="utf-8")
    man = stg_gen / "nk_registry_manifest.json"
    man.write_text("{}", encoding="utf-8")

    doms: Dict[str, Any] = {}
    sks: Dict[str, Any] = {}
    scs: Dict[str, Any] = {}
    disp: Dict[str, Any] = {}
    dm._merge_single_shard_into("DOM-04", shard_doc, {}, doms, sks, scs, disp)
    rehyd = dm._rehydrate_router_manifest_shards(man, {"shards": {"DOM-00": "shards/prod_only.json", "DOM-04": "shards/dom04.json"}})
    empty_slim = {"shards": {}, "keep": 1}
    bad_shards = dm._rehydrate_router_manifest_shards(Path("m.json"), {"shards": "bad"})
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dm, "_DEFAULT_WORKSPACE_ROOT", tmp_path)
        (tmp_path / "nk_genome").mkdir(exist_ok=True)
        (tmp_path / "nk_genome" / "nk_registry_manifest.json").write_text("{broken", encoding="utf-8")
        bad_load = dm.load_registry_manifest_impl(SimpleNamespace(staging_dir=tmp_path / ".staging", workspace_root=tmp_path))

    dom3 = {"domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL"}
    dom2 = {"domain_id": "DOM-02", "domain_name": "SPEC"}
    dom1 = {"domain_id": "DOM-01", "domain_name": "GOV"}

    got = [
        itc.classify_intent_track("audit read-only su scripts/"), itc.resolve_intent_category("CONTROL"),
        itc.classify_intent_track("aggiorna documentazione SKILL.md in STE100"), itc.resolve_intent_track_profile("DOC_SPEC"),
        itc.classify_intent_track("ottimizza latenza e refactoring parser.py"), itc.resolve_intent_track_profile("OPTIMIZATION"),
        itc.classify_intent_track("implementa nuova funzione parser.py"), itc.resolve_intent_category("IMPROVEMENT"),
        itc._sanitize_tools_allowed(["read_file", "search_web", "mcp_foo", "send_message"]),
        [itc._detect_gov_ro_audit(s) for s in ("verifica skill.md", "skill.md", "agent.md", "verifica parser.py", "ciao")],
        itc._normalize_gov_ro_domain(False, True, False, "NK-Builder", ["NK-Builder"], "NK-Builder-Agent", dom3)[0],
        itc._normalize_gov_ro_domain(True, False, False, "Other", ["Other"], "Other-Agent", dom2)[0],
        itc._normalize_gov_ro_domain(True, False, False, "Other", ["Other"], "NK-RSI-Auditor", dom2),
        itc._normalize_gov_ro_domain(True, False, False, "NK-Python-Async-Builder", ["NK-Python-Async-Builder"], "Other-Agent", dom1)[0],
        [
            itc._estimate_effective_tier(["scripts/nk_hook_gate.py"], rec_mode="mode_a", read_only=True, phase_count=3),
            itc._estimate_effective_tier(["scripts/nk_hook_gate.py"], rec_mode="mode_c", read_only=False, phase_count=1),
            itc._estimate_effective_tier(["DECISIONS.md"], rec_mode="mode_c", read_only=False, phase_count=1),
            itc._estimate_effective_tier(["  ", "scripts/nk_hook_gate.py"], rec_mode="mode_c", read_only=False, phase_count=1),
            itc._estimate_effective_tier(["tests/test_g2_fast.py"], rec_mode="mode_c", read_only=False, phase_count=1),
            itc._estimate_effective_tier(["README.md"], rec_mode="mode_c", read_only=False, phase_count=1),
            itc._estimate_effective_tier(None, rec_mode="mode_a", read_only=False, phase_count=1),
            itc._estimate_effective_tier(None, rec_mode="mode_c", read_only=False, phase_count=2),
            itc._estimate_effective_tier(None, rec_mode="mode_c", read_only=False, phase_count=1),
        ],
        itc.select_execution_regime("full-stack parallelo")["recommended_regime"],
        itc.select_execution_regime("teamwork")["recommended_regime"],
        rh._has_audit_forensic_intent("audit rca scamper"), rh._has_audit_forensic_intent("audit rca su router"),
        rh._token_matches_keyword("router", "x " * 9000 + "router"),
        rh._token_matches_keyword("c++", "usa c++ ora", {"c++"}),
        rh._token_matches_keyword("router", "router ok", {"router", "ok"}),
        rh._token_matches_keyword("router", ("xrouter " * 40) + ("x " * 8500) + "router", None, min_sub_len=999),
        [
            rh._compute_kw_points("NK-Agent-Instruction-Forge", "skill.md", False),
            rh._compute_kw_points("NK-Python-Async-Builder", "skill.md", True),
            rh._compute_kw_points("NK-Python-Async-Builder", "skill.md", False),
            rh._compute_kw_points("NK-Python-Async-Builder", "foo", True),
            rh._compute_kw_points("NK-Python-Async-Builder", "fastapi", True),
            rh._compute_kw_points("NK-Python-Async-Builder", "fastapi", False),
            rh._compute_kw_points("X", "abcdefghij", False),
            rh._compute_kw_points("X", "abcdefghi", False),
        ],
        rh._compute_domain_affinity("DOM-04", "audit sicurezza oracle") >= 2,
        len(rh._match_granular_skills("sviluppa endpoint fastapi e progetta ui openapi")) >= 2,
        cc._has_destructive_shell_command("del scripts\\a.py"),
        cc._has_destructive_shell_command("echo ok; del scripts\\a.py"),
        [
            rh.resolve_domain_from_manifest_impl(dm_stub, q)[k]
            for q, k in (
                ("[4]", "dashboard_node"), ("si", "domain_id"), ("DOM-04 check", "primary_skill"),
                ("usa NK-Ideator", "primary_skill"), ("verifica custom_mod.py", "domain_id"),
                ("audit su custom_mod.py", "domain_id"), ("controlla drift sha", "domain_id"),
                ("esegui audit sblocco", "domain_id"), ("esplora progetto", "domain_id"),
                ("richiesta generica sconosciuta", "domain_id"),
            )
        ],
        cc._normalize_input_text("a\u200bb\u00e0"), cc._normalize_explicit_mode("Mode-B"),
        cc._normalize_explicit_mode("c"), cc._normalize_explicit_mode("invalid"),
        dm._resolve_shard_file_path(stg_gen, "shards/dom04.json") == stg_gen / "shards" / "dom04.json",
        dm._resolve_shard_file_path(stg_gen, "shards/prod_only.json") == repo / "nk_genome" / "shards" / "prod_only.json",
        dm._resolve_shard_file_path(stg_gen, "shards/missing.json"),
        ("DOM-04" in doms, "k2" in disp, "k1" not in disp, disp["k_str"]["recommended_mode"], disp["k_dict"]["domain_id"]),
        dm._rehydrate_router_manifest_shards(man, empty_slim) is empty_slim,
        "DOM-00" not in rehyd.get("domains", {}), "DOM-04" in rehyd.get("domains", {}),
        bad_shards, bad_load,
    ]
    exp = [
        "CONTROL", "AUDIT_RO", "DOC_SPEC", "spec_rsi", "OPTIMIZATION", "refactor_rsi", "IMPROVEMENT", "CODE_BUILD",
        ["read_file", "send_message"], [(True, True), (True, False), (True, False), (False, False), (False, False)],
        "NK-Builder", "Other",
        ("NK-Oracle-Evaluator", ["NK-Oracle-Evaluator", "NK-Python-Async-Builder"], "NK-RSI-Auditor", "DOM-04", "AUDIT_DAST_AND_RCA"),
        "NK-Oracle-Evaluator",
        ["TIER_A", "TIER_C", "TIER_C", "TIER_C", "TIER_B", "TIER_A", "TIER_B", "TIER_B", "TIER_A"],
        "R3", "R4",
        False, True, True, True, True, True, [1, 3, 1, 1, 3, 1, 2, 1], True, True, True, True,
        [4, "DOM-03", "NK-Security-Auditor", "NK-Ideator", "DOM-03", "DOM-04", "DOM-04", "DOM-04", "DOM-02", "DOM-03"],
        "abà", "mode_b", "mode_c", None, True, True, None, (True, True, True, "mode_d", "D1"),
        True, True, True, {"shards": "bad"}, {},
    ]
    return got, exp


def test_g2_fast_vsr_intent_track_domain_matcher_and_shards(tmp_path: Path) -> None:
    """[C-027][C-029][C-083] Verify IntentTrack, regime selection, domain_matcher, kw_points, and shards."""
    got, exp = _run_vsr_track_domain_and_shards(tmp_path)
    assert got == exp


def _run_vsr_ast_risk_and_transcript_cli(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc

    repo = _make_g2_repo(tmp_path)
    (repo / "nk_tracking" / "memory").mkdir(parents=True, exist_ok=True)
    stub = SimpleNamespace(workspace_root=repo, staging_dir=repo / ".staging", MODE_C_MAX_LOC=150, _diff_changed_lines=arc.diff_changed_lines_impl)
    stub.load_prewarmed_capsule = lambda compact=False: arc.load_prewarmed_capsule_impl(stub, compact=compact)
    stub.format_compact_env_capsule = lambda: arc.format_compact_env_capsule_impl(stub)

    cap_empty = stub.load_prewarmed_capsule()["status"]
    (repo / "nk_tracking" / "memory" / "tier1_active_capsule.json").write_text(
        json.dumps({"lessons": [{"lesson": "Zero-mock"}], "domains": {"DOM-01": {"total_tokens": 50, "context": "long"}}}), encoding="utf-8",
    )
    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg" / "a.py").write_text("X = 1\nY = 2\n", encoding="utf-8")
    ext_f = tmp_path / "ext_src.py"
    ext_f.write_text("A = 1\nB = 2\n", encoding="utf-8")
    (repo / "prompt_v.txt").write_text("Verifica lo stato in sola lettura.", encoding="utf-8")
    (repo / "prompt.txt").write_text("da file", encoding="utf-8")

    cap_compact = "context" not in stub.load_prewarmed_capsule(compact=True)["domains"]["DOM-01"]
    cap_full = "context" in stub.load_prewarmed_capsule(compact=False)["domains"]["DOM-01"]
    (repo / "nk_tracking" / "memory" / "tier1_active_capsule.json").write_text(
        json.dumps({"domains": {"DOM-01": {"total_tokens": 1, "context": "x"}, "DOM-02": {"total_tokens": 0, "context": "y"}, "DOM-BAD": "bad"}}), encoding="utf-8",
    )
    cap_edge = stub.load_prewarmed_capsule(compact=True)["domains"]

    brain = tmp_path / "brain"
    logs_dir = brain / "cid_w5" / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True)
    tp_c, tp_f = logs_dir / "transcript.jsonl", logs_dir / "transcript_full.jsonl"
    tp_c.write_text('{"type": "USER_INPUT", "content": "compact"}\n', encoding="utf-8")
    p1 = arc._prefer_full_transcript(logs_dir)
    tp_f.write_text('{"type": "USER_INPUT", "content": "full"}\n', encoding="utf-8")
    p2 = arc._prefer_full_transcript(logs_dir)
    tp_f.unlink()
    tp_f.mkdir()
    p3 = arc._prefer_full_transcript(logs_dir)

    tp_old = brain / "cid_w5_old" / ".system_generated" / "logs" / "transcript.jsonl"
    tp_old.parent.mkdir(parents=True)
    tp_old.write_text('{"type": "USER_INPUT", "content": "old"}\n', encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        for k in ("ANTIGRAVITY_TRANSCRIPT_PATH", "NK_CONVERSATION_ID", "ANTIGRAVITY_CONVERSATION_ID"):
            mp.delenv(k, raising=False)
        now_ts = time.time()
        os.utime(tp_c, (now_ts - 5, now_ts - 5))
        os.utime(tp_old, (now_ts - 3600, now_ts - 3600))
        cand_recent = arc._collect_brain_transcript_candidates(brain, None)
        os.utime(tp_old, (now_ts - 10, now_ts - 10))
        cand_ambig = arc._collect_brain_transcript_candidates(brain, None)
        os.utime(tp_c, (now_ts - 3600, now_ts - 3600))
        os.utime(tp_old, (now_ts - 3600, now_ts - 3600))
        cand_stale = arc._collect_brain_transcript_candidates(brain, None)

    tp = tmp_path / "v_tp.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>skip</CONTEXT_SUMMARY>"}, {"role": "user", "content": [{"text": "ultima richiesta"}]})
    tp_big = tmp_path / "big_tp.jsonl"
    tp_big.write_text((json.dumps({"type": "MODEL_RESPONSE", "pad": "a" * 2048}) + "\n") * 40 + "{bad\n" + json.dumps({"type": "USER_INPUT", "content": "ultimo"}) + "\n", encoding="utf-8")

    missing_err = False
    try:
        arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file="missing.txt", stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[]), workspace_root=tmp_path)
    except FileNotFoundError:
        missing_err = True

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_TRANSCRIPT_PATH", str(tmp_path / "t1.jsonl"))
        for k in ("ANTIGRAVITY_TRANSCRIPT_PATH", "NK_CONVERSATION_ID", "ANTIGRAVITY_CONVERSATION_ID"):
            mp.delenv(k, raising=False)
        env_cands = arc._collect_env_transcript_candidates()
        mp.setattr(sys, "stdin", io.StringIO("da stdin"))
        p_stdin = arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=True, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[]), repo)

    args_tr = SimpleNamespace(prompt_file=None, stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[], meta_prompt_gate=True, transcript=str(tp_big), conversation_id="c1")
    got = [
        cap_empty,
        arc.estimate_changed_loc_impl(stub, files=[".staging/lanes/g2/scripts/pkg/a.py"]),
        arc.estimate_changed_loc_impl(stub, changed_lines=42),
        arc.estimate_changed_loc_impl(stub, files=None),
        arc.estimate_changed_loc_impl(stub, files=[str(ext_f), str(tmp_path / "none.py")]),
        arc.validate_generated_prompt_impl(stub, "prompt_v.txt")["passed"],
        arc.diff_changed_lines_impl(["a", "b"], ["a", "c", "d"]),
        arc.compute_ast_risk_score_impl(stub, "def f():\n if x:\n  for i in r:\n   pass\n", "a.py")["recommended_mode"],
        arc.compute_ast_risk_score_impl(stub, "def bad(:\n", "a.py")["risk_score"],
        arc.compute_ast_risk_score_impl(stub, "\n".join(["line"] * 320), "README.md")["recommended_mode"],
        arc.compute_ast_risk_score_impl(stub, "line\n" * 20, "readme.md")["recommended_mode"],
        arc.compute_ast_risk_score_impl(stub, "\n".join(["x"] * 200), "doc.md")["recommended_mode"],
        arc.compute_ast_risk_score_impl(stub, "\n".join(["x = 1"] * 360), "big.py")["recommended_mode"],
        arc.compute_ast_risk_score_impl(stub, "import os\nclass A:\n    def f(self, x):\n        if x:\n            for y in x:\n                return y\n", "ok.py")["max_depth"],
        cap_compact, cap_full, (set(cap_edge), "context" not in cap_edge["DOM-01"]),
        "<env_capsule>" in stub.format_compact_env_capsule(),
        "[NK-VIBE-SPRINT-SPEC" in arc.generate_inline_micro_spec_impl(stub, "scripts/a.py", "fix bug", {"risk_score": 0.1, "loc": 5, "max_depth": 1}),
        (cand_recent, cand_ambig, cand_stale) == ([tp_c], [], []),
        arc._extract_user_text_from_record({"type": "MODEL_RESPONSE", "content": "x"}),
        arc._extract_user_text_from_record({"user_input": ["uno", {"text": "due"}]}),
        arc._extract_user_text_from_record({"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>s</CONTEXT_SUMMARY>"}),
        env_cands, p1 == tp_c, p2 == tp_f, p3 == tp_c,
        arc._collect_brain_transcript_candidates(brain, "cid_w5"),
        arc._read_tail_user_input(tmp_path / "missing.jsonl"),
        arc._read_tail_user_input(tp), arc._read_tail_user_input(tp_big),
        arc._read_latest_user_input_from_transcript(transcript_arg=str(tp_big)),
        arc._invoke_transcript_reader(lambda p: f"1:{p}", args_tr),
        arc._invoke_transcript_reader(lambda p, conversation_id=None: f"2:{conversation_id}", args_tr),
        missing_err,
        arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file="prompt.txt", stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[]), repo),
        p_stdin,
        arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[], meta_prompt_gate=True, transcript=str(tp), conversation_id=None), repo),
        arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=False, classify_prompt="spiega", prompt="Vibe Sprint Change", positional_prompt=[])),
        arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=["analizza", "file"])),
    ]
    exp = [
        "EMPTY", 1, 42, 0, 2, True, 2, "mode_c", 1.0, "mode_a", "mode_c", "mode_b", "mode_a", 4,
        True, True, ({"DOM-01"}, True), True, True, True,
        None, "uno\ndue", None, [tmp_path / "t1.jsonl"], True, True, True, [tp_c],
        None, "ultima richiesta", "ultimo", "ultimo", f"1:{tp_big}", "2:c1", True,
        "da file", "da stdin", "ultima richiesta", "spiega", "analizza file",
    ]
    return got, exp


def test_g2_fast_vsr_ast_risk_and_transcript_cli(tmp_path: Path) -> None:
    """[C-027][C-029] Verify ast_risk_and_capsule scoring, capsules, transcript extraction, and CLI prompt resolution."""
    got, exp = _run_vsr_ast_risk_and_transcript_cli(tmp_path)
    assert got == exp


def _run_vsr_router_and_envelope_deep_edges(tmp_path: Path, vsr: Any, rc: Any, eb: Any, itc: Any, repo: Path, valid_p: Dict[str, Any]) -> Tuple[List[Any], List[Any]]:
    cli_outs: List[Tuple[int, str]] = []
    ns_base = dict(
        test=False, lane_id=None, validate_generated_prompt=None, mode=None, json=False,
        meta_prompt_gate=False, no_gate=False, files=None, compact=False, force_gate=False,
        changed_lines=None, conversation_id="cid_cli_d", workspace_root=str(repo),
        prompt="Vibe Sprint Change", classify_prompt=None, discovery_check=False, prompt_file=None, stdin=False, capsule=False,
    )
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(rc, "_DEFAULT_WORKSPACE_ROOT", repo)
        mp.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hk_vsr_d"))
        mp.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(tmp_path / "l0_vsr_d.key"))
        for ov in (
            {"test": True},
            {"validate_generated_prompt": "```python\nx = 1", "json": False},
            {"meta_prompt_gate": True, "classify_prompt": "Analizza stato", "compact": True},
            {"meta_prompt_gate": True, "classify_prompt": "Analizza stato", "compact": False},
            {"files": ["scripts/pkg/a.py"], "changed_lines": 200, "capsule": True, "json": True},
            {"files": ["scripts/pkg/a.py"], "changed_lines": 10, "mode": "mode_c", "json": False},
            {"prompt_file": str(tmp_path / "missing_prompt.txt")},
            {"capsule": True},
            {},
        ):
            buf_o = io.StringIO()
            with contextlib.redirect_stdout(buf_o), contextlib.redirect_stderr(io.StringIO()):
                rc_v = rc.dispatch_router_cli(SimpleNamespace(**{**ns_base, **ov}))
            cli_outs.append((rc_v, buf_o.getvalue()))

    eb_opt_errs: List[bool] = []
    for bad_opt in ({**valid_p, "matched_skills": "not_list"}, {**valid_p, "rsi_profile": 123}):
        try:
            eb._validate_meta_prompt_gate_payload(bad_opt)
            eb_opt_errs.append(False)
        except ValueError:
            eb_opt_errs.append(True)

    stub_r = SimpleNamespace(
        is_gate_exempt=lambda p: p.startswith("!diretto"),
        resolve_intrinsic_vibe_protocols=lambda *_a, **_kw: {"intrinsic_protocols": [], "autonomous_slash_equivalence": {"plan": False, "implementation": False}},
    )
    ex_dir = eb._is_prompt_gate_exempt_for_envelope(stub_r, "spiega", "spiega", {"bypass_requested": True})
    bp_f = eb._is_auto_bypass_eligible("mode_d", "mode_d", {"read_only": True}, ["a.py"], None, "leggi")
    protos_al, *_ = eb._resolve_protocols_and_gate_flags(stub_r, False, "procedi", "procedi", "mode_c", "procedi", {}, True, "CONFIRM", True, "mode_c", {}, None, None)

    pas_i = itc._build_passive_handoff_intent("handoff")
    dash_c = itc._build_dashboard_selector_intent("[1]", 1, None)
    dash_d = itc._build_dashboard_selector_intent("[0]", 0, "mode_d")
    gov_ro = itc._resolve_mode_d_routing({"domain_id": "DOM-03", "domain_name": "B"}, False, True)
    return [
        [c[0] for c in cli_outs],
        "NK-PROMPT-LINTER" in cli_outs[1][1],
        "[L0-COMPACT]" in cli_outs[2][1],
        "[META-PROMPT-GATE]" in cli_outs[3][1],
        "tier1_capsule" in json.loads(cli_outs[4][1]),
        "NK-VIBE-SPRINT-SPEC" in cli_outs[5][1],
        "VibeSprintRouter CLI ready" in cli_outs[8][1],
        eb_opt_errs, ex_dir, bp_f, "INTRINSIC_PLAN" in protos_al,
        pas_i["standby_mode"], dash_c["recommended_mode"], dash_d["read_only"], gov_ro[0],
        itc.classify_intent_track(""), itc.classify_intent_track("cosa fa questo?"), itc.resolve_intent_category("DOC_SPEC"),
    ], [
        [0, 1, 0, 0, 0, 0, 1, 0, 0],
        True, True, True, True, True, True,
        [True, True], True, False, True,
        True, "mode_c", True, "NK-Oracle-Evaluator",
        "CONTROL", "CONTROL", "SPEC_DOC",
    ]


def _run_vsr_envelope_modes_and_mission_eval(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_common import epistemic_firewall_rules as efr, session_grant_store as sgs
    from _internal.vibe_sprint_router import envelope_builder as eb, intent_track_classifier as itc, router_core as rc

    vsr = load_nk_script_module("vibe_sprint_router")
    repo = _make_g2_repo(tmp_path, "vsr_repo")

    valid_p = {
        "brief_id": "b1", "fsm_state": "BYPASSED", "gate_mode": "BYPASS", "enabled": True,
        "bypassed": True, "bypass_reason": "OK", "bypass_scope": "NONE",
        "auto_bypass_eligible": False, "standby_mode": False, "conceptual_mirror": "m",
        "optimized_meta_prompt": "p", "requirements_r_ids": ["R1"], "voice_corrections_applied": [],
        "out_of_scope": [], "ambiguities": [], "recommended_mode": "mode_d",
        "primary_agent": "NK-Ideator", "native_subagent": "NK-Arch-Specifier",
        "tools_allowed": ["read_file"], "intrinsic_protocols": [],
        "autonomous_slash_equivalence": {"goal": False, "boost": False, "plan": False, "implementation": False},
        "intent_hash_sha256": "0" * 64, "ttl_seconds": 60, "classified_track": "CONTROL",
    }
    eb_errs: List[str] = []
    for bad in (
        {**valid_p, "extra_bad": 1}, {**valid_p, "fsm_state": "BAD"},
        {**valid_p, "enabled": "yes"}, {**valid_p, "brief_id": 123},
        {**valid_p, "tools_allowed": "not_list"}, {**valid_p, "autonomous_slash_equivalence": {"goal": "bad"}},
        {**valid_p, "ttl_seconds": 10}, {**valid_p, "classified_track": "BAD_TRK"},
        {**valid_p, "ttl_seconds": True},
    ):
        try:
            eb._validate_meta_prompt_gate_payload(bad)
        except ValueError as exc:
            eb_errs.append(str(exc)[:10])

    opt_bad = False
    try:
        eb._check_opt_enum({"recommended_regime": "BAD"}, "recommended_regime", {"R0"})
    except ValueError:
        opt_bad = True

    stub_router = SimpleNamespace(
        classify_prompt_intent=lambda *_a, **_kw: {"recommended_mode": "mode_c", "primary_agent": "NK-Python-Async-Builder", "native_subagent": "NK-Builder-Agent", "classified_track": "IMPROVEMENT"},
        resolve_intrinsic_vibe_protocols=lambda *_a, **_kw: {"intrinsic_protocols": [], "autonomous_slash_equivalence": {}},
    )
    std_state, eff_mode = eb._build_standard_envelope_state(stub_router, "aggiorna test", "aggiorna test", {}, {"requirements": ["R1"]}, True, "ON", None, None, None, None, True, True)
    out_st, sb_st = eb._build_outbound_handoff_state("COMPACT", "c_r4"), eb._build_standby_handoff_state()

    hooks_tmp = tmp_path / "l0_hooks_tmp"
    hooks_tmp.mkdir()
    l0_key_p = tmp_path / "l0_vsr_hmac.key"
    with pytest.MonkeyPatch.context() as mp:
        for k, v in (("NK_HOOKS_TEMP_DIR", hooks_tmp), ("TEMP", hooks_tmp), ("LOCALAPPDATA", tmp_path / "l0_lapp"), ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", l0_key_p)):
            mp.setenv(k, str(v))
        mp.delenv("NK_CONVERSATION_ID", raising=False)
        mp.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
        cid_def1 = rc._resolve_l0_conv_id(SimpleNamespace(conversation_id=None))
        cid_def2 = rc._resolve_l0_conv_id(SimpleNamespace(conversation_id=None))
        args = SimpleNamespace(conversation_id="cid_l0_test", workspace_root=str(tmp_path))
        cid_arg = rc._resolve_l0_conv_id(args)
        rc._persist_l0_gate_state("Analizza struttura", {"fsm_state": "BYPASSED"}, args)
        l0_f = next((p for p in [hooks_tmp / "nk_hooks" / "l0_gate_cid_l0_test.json", *hooks_tmp.rglob("l0_gate_*.json")] if p.is_file()), None)
        l0_persisted = l0_f is not None and sgs.verify_l0_gate_hmac(json.loads(l0_f.read_text(encoding="utf-8")), "cid_l0_test", tmp_path, key_path=l0_key_p)

    rt_ok = rc.run_test()
    rt_guards: List[bool] = []
    with pytest.MonkeyPatch.context() as mp:
        orig_build = rc.VibeSprintRouter.build_meta_prompt_envelope
        orig_risk = rc.VibeSprintRouter.compute_ast_risk_score
        for patch_target, patch_fn in (
            ("build_meta_prompt_envelope", lambda self, p, **kw: {**orig_build(self, p, **kw), "intent_hash_sha256": "short"}),
            ("build_meta_prompt_envelope", lambda self, p, **kw: {**orig_build(self, p, **kw), "fsm_state": "AWAIT_CONFIRM"}),
        ):
            mp.setattr(rc.VibeSprintRouter, patch_target, patch_fn)
            try:
                rc.run_test()
                rt_guards.append(False)
            except AssertionError:
                rt_guards.append(True)
        mp.setattr(rc.VibeSprintRouter, "build_meta_prompt_envelope", orig_build)
        mp.setattr(rc.VibeSprintRouter, "compute_ast_risk_score", lambda self, s, f="snippet.py": {**orig_risk(self, s, f), "mode_eligible": True, "max_depth": 1})
        try:
            rc.run_test()
            rt_guards.append(False)
        except AssertionError:
            rt_guards.append(True)

    router = vsr.VibeSprintRouter(workspace_root=repo)
    risk = router.compute_ast_risk_score("def f(x):\n    return x\n", "mod.py")
    mode_d = router.classify_prompt_intent("spiega come funziona il router senza modificare file")
    mode_c = router.classify_prompt_intent("correggi typo nel parser", changed_lines=10)
    mode_b = router.classify_prompt_intent("esegui rca con sbfl ochiai sul bug", changed_lines=220)
    mode_a = router.classify_prompt_intent("Fase 1: progetta architettura. Fase 2: allinea 1:1 turno 4")
    env_d = router.build_meta_prompt_envelope("spiega come funziona il router")
    env_b = router.build_meta_prompt_envelope("refactor modulo parser", mode="mode_b", changed_lines=220)
    env_echo = router.build_meta_prompt_envelope("implementa scripts/x.py", gate_mode="ECHO")
    env_off = router.build_meta_prompt_envelope("implementa scripts/x.py", gate_enabled=False, gate_mode="CONFIRM")
    env_opt = vsr.build_meta_prompt_envelope("Ottimizza latenza e refactoring parser")
    env_doc = vsr.build_meta_prompt_envelope("Aggiorna documentazione SKILL.md")
    env_ctl = vsr.build_meta_prompt_envelope("Spiega come funziona il router")
    fb_res = rc._attach_intent_track_metadata({"optimized_meta_prompt": "[META-PROMPT L0] Skill: NK-Scribe-Memory", "recommended_mode": "mode_c", "bypassed": False}, "Ottimizza latenza parser")

    cfg_dir = WORKSPACE_ROOT / "nk_genome" / "configs" / "tensor_rsi"
    samples = json.loads((cfg_dir / "mission_eval_set.json").read_text(encoding="utf-8"))["samples"]
    by_id = {s["id"]: (s, vsr.classify_prompt_intent(s["prompt"])) for s in samples}
    mode_hits = sum(1 for s, r in by_id.values() if r["recommended_mode"] == s["expected_mode"])
    regime_hits = sum(1 for s, r in by_id.values() if r["recommended_regime"] == s["expected_regime"])
    cards = json.loads((cfg_dir / "agent_cards.json").read_text(encoding="utf-8"))
    f9 = [f"f{i}.py" for i in range(9)]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sys, "argv", ["vibe_sprint_router.py"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_cli = vsr.main(["--classify-prompt", "spiega il sistema", "--json"])
        cli_mode = json.loads(buf.getvalue())["recommended_mode"]

    got_vsr_d, exp_vsr_d = _run_vsr_router_and_envelope_deep_edges(tmp_path, vsr, rc, eb, itc, repo, valid_p)
    got = [
        "VibeSprintRouter" in vsr._LAZY_EXPORT_MAP and "VibeSprintRouter" in dir(vsr),
        cid_def1.startswith("default_") and cid_def1 == cid_def2 and len(cid_def1) == len("default_") + 10,
        cid_arg, l0_persisted, len(eb_errs), eb._validate_meta_prompt_gate_payload(valid_p)["brief_id"],
        eb._check_opt_enum({}, "recommended_regime", {"R0"}),
        eb._check_opt_enum({"recommended_regime": "R0"}, "recommended_regime", {"R0"}),
        opt_bad, (eff_mode, std_state["intent_track"]), "c_r4" in out_st["conceptual_mirror"], sb_st["standby_mode"],
        eb._safe_truncate_slice("ciao `codice lungo fine` ok", 14).count("`") % 2,
        eb._safe_truncate_slice(None, 10), eb._safe_truncate_slice(",  abcdef", 5),  # type: ignore[arg-type]
        eb._split_requirement_clauses("R1: primo R2: secondo; 1) uno 2) due"),
        eb._extract_active_v2_requirements({"payload": {"requirements": [{"req_id": "R2", "text": "fa x"}, "semplice"]}}),
        eb._extract_active_v2_requirements({"last_summary": "riprendi"}),
        eb._cid_from_hook_filename("fastguard_c1.json"), eb._cid_from_hook_filename("probe_c2.jsonl"), eb._cid_from_hook_filename("c3_integrity.json"),
        eb._summarize_eval_text(("a " * 130) + "`coda lunga").count("`") % 2,
        eb._render_standard_envelope_texts(True, "mode_d", "NK-Ideator", "NK-Arch-Specifier", True, "READONLY_MODE_D_BYPASS", "leggi", ["R1"], "P")[0],
        eb.is_passive_state_handoff("ciao"),
        eb.is_passive_state_handoff(f"{efr.T12_START}\n### 1. Stato\n- **Staging:** .staging/ok.py\n{efr.T12_END}"),
        callable(rc._resolve_effective_cli_prompt), rt_ok, rt_guards,
        risk["mode_eligible"], "NK-VIBE-SPRINT-SPEC" in router.generate_inline_micro_spec("src_app/mod.py", "Add helper", risk),
        router.classify_prompt_intent("Audit sicurezza TAS e drift SHA-256")["domain_id"],
        len(router.evaluate_meta_prompt_gate("Analizza in sola lettura la copertura dei test G2")["intent_hash_sha256"]),
        (mode_d["recommended_mode"], mode_d["read_only"], mode_c["recommended_mode"], mode_c["fast_bypass_eligible"], mode_b["recommended_mode"], mode_a["recommended_mode"]),
        (env_d["bypassed"], env_d["bypass_reason"], env_b["fsm_state"], "INTRINSIC_PLAN" in env_b["intrinsic_protocols"], "Specchio Concettuale" in env_b["rendered_markdown"]),
        (env_echo["fsm_state"], env_echo["gate_mode"], env_echo["bypassed"], env_off["bypassed"], env_off["fsm_state"]),
        (env_opt["classified_track"], env_opt["rsi_profile"], env_doc["classified_track"], env_doc["rsi_profile"], env_ctl["classified_track"], env_ctl["rsi_profile"], fb_res["classified_track"], fb_res["rsi_profile"]),
        vsr.normalize_voice_stt_input("disworm openApi readOnly useState useEffect")["cleaned_prompt"],
        (len(samples), mode_hits / len(samples) >= 0.90, regime_hits / len(samples) >= 0.90),
        (by_id["M13"][1]["recommended_regime"], by_id["M13"][0]["expected_regime"], by_id["M05"][0]["expected_regime"]),
        itc.select_execution_regime(by_id["M05"][0]["prompt"], read_only=False, rec_mode="mode_a")["recommended_regime"],
        itc.select_execution_regime(by_id["M13"][0]["prompt"], rec_mode="mode_c")["recommended_regime"],
        itc.select_execution_regime("esegui teamwork verticale", files=f9[:8])["recommended_regime"],
        itc.select_execution_regime("esegui teamwork verticale", files=f9)["recommended_regime"],
        (cards["skills"]["NK-Python-Async-Builder"]["default_mode"], len(cards["native_agents"]), len(cards["skills"])),
        (rc_cli, cli_mode),
        *got_vsr_d,
    ]
    exp = [
        True, True, "cid_l0_test", True, 9, "b1", None, None, True,
        ("CONFIRM", "IMPROVEMENT"), True, True, 0, "", ",  ab",
        ["R1: primo", "R2: secondo", "1) uno", "2) due"],
        ["R2: fa x", "R2: semplice"], ["R1: riprendi"], "c1", "c2", "c3", 0, ["Read-Only"],
        False, True, True, 0, [True, True, True], True, True, "DOM-04", 64,
        ("mode_d", True, "mode_c", True, "mode_b", "mode_a"),
        (True, "READONLY_MODE_D_BYPASS", "AWAIT_CONFIRM", True, True),
        ("AWAIT_CONFIRM", "ECHO", False, True, "BYPASSED"),
        ("OPTIMIZATION", "refactor_rsi", "DOC_SPEC", "spec_rsi", "CONTROL", "code_rsi", "OPTIMIZATION", "refactor_rsi"),
        "swarm openApi readOnly useState useEffect",
        (20, True, True), ("R2", "R2", "R1"), "R2", "R1", "R4", "R3", ("mode_b", 4, 6), (0, "mode_d"),
        *exp_vsr_d,
    ]
    return got, exp


def test_g2_fast_vsr_router_envelope_modes_and_mission_eval(tmp_path: Path) -> None:
    """[C-027][C-029][C-083] Verify envelope_builder, router_core run_test/L0 HMAC, Mode A..D, ECHO, and mission_eval_set."""
    got, exp = _run_vsr_envelope_modes_and_mission_eval(tmp_path)
    assert got == exp


# --- Group 2: Shell Tokenize/Parser, Redaction, Write Detector, AST Alias & Inline Guard (C-021, C-022, C-024, C-025, C-029) ---


def _run_shell_and_path_deep_edges(sp: Any, st: Any, repo: Path, tdir: Path) -> Tuple[List[Any], List[Any]]:
    big_ps1 = tdir / "big_sp.ps1"
    big_ps1.write_bytes(b"a" * 525_000)
    txt_scr = tdir / "note_sp.txt"
    txt_scr.write_text("Set-Content scripts/a.py x\n", encoding="utf-8")
    ps_flags = (
        sp._find_ps_script_idx(["powershell", "-File", "a.ps1"], 1, 3),
        sp._find_ps_script_idx(["powershell", "-File"], 1, 2),
        sp._find_ps_script_idx(["powershell", "-NoProfile", "-Command", "dir"], 1, 4),
        sp._find_ps_script_idx(["powershell", "-ExecutionPolicy", "Bypass", "a.ps1"], 1, 4),
        sp._find_cmd_script_idx(["cmd", "/c", "a.bat"], 2, 3),
        sp._find_cmd_script_idx(["cmd", "/c"], 2, 2),
        sp._find_invoked_script_index(["cmd", "/c", "a.bat"], 0, "cmd"),
        sp._find_invoked_script_index(["echo", "hi"], 0, "echo"),
    )
    arg_checks = (
        sp._arg_targets_protected_outside_staging("-Verbose", repo),
        sp._arg_targets_protected_outside_staging("--path=scripts/a.py", repo),
        sp._arg_targets_protected_outside_staging("C:/temp/safe.txt", repo),
        sp._arg_targets_protected_outside_staging("nk_tracking/x.json", repo),
    )
    return [
        ps_flags,
        arg_checks,
        sp._inspect_temp_shell_script_content(str(big_ps1), repo),
        sp._resolve_interpreter_seg("python"),
        sp._resolve_interpreter_seg("echo hi"),
        sp._seg_has_unstaged_temp_script(f'powershell -File "{txt_scr}"', repo, lambda *_a, **_k: None),
        sp._is_temp_script_body_unsafe("pwsh", str(big_ps1), str(big_ps1).lower(), repo, lambda *_a, **_k: None),
        st._unwrap_shell_subcommands_ex("echo hi", max_depth=1),
    ], [
        (2, None, None, 3, 2, None, 2, None),
        (False, True, False, True),
        True, None, None, False, True, ([], False),
    ]


def _run_shell_tokenize_and_parser(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_hook_gate import shell_parser as sp, shell_tokenize as st

    repo = _make_min_repo(tmp_path, "repo_sp")
    tdir = Path(os.environ["TEMP"])
    ps1_bad, ps1_ok = tdir / "bad.ps1", tdir / "ok.ps1"
    ps1_bad.write_text("powershell -EncodedCommand ZQBjAGgAbwA=\n", encoding="utf-8")
    ps1_ok.write_text("Get-Content scripts/a.py\n", encoding="utf-8")
    sb_py = repo / "nk_sandbox_1" / "scripts" / "ok.py"
    bad_py = repo / "scratch" / "scripts" / "ok.py"
    sb_s, bad_s = str(sb_py).replace("\\", "/").lower(), str(bad_py).replace("\\", "/").lower()
    scratch_py = repo / "scratch" / "benign.py"
    scratch_py.parent.mkdir(parents=True, exist_ok=True)
    scratch_py.write_text("x = 1 + 1\n", encoding="utf-8")
    py_in_scripts = f'"{repo / "scripts" / "python.exe"}" "{scratch_py}"'
    not_temp = str(Path(tmp_path.anchor) / "not_temp_w2d3" / "x.py")

    unwrapped = sp._unwrap_shell_subcommands('powershell -Command "cmd /c \'echo x > scripts/z.py\'"')
    subs, exceeded = st._unwrap_shell_subcommands_ex('powershell -c "cmd /c \'echo 1\'"', max_depth=1)
    toks_esc = st._tokenize_shell_tokens('echo "a\\"b`"c" \'it\'\'s\'') or []
    segs_esc = st._split_shell_segments('echo "a\\"b`"c" || dir & whoami')
    q_chars: List[str] = []

    got_sp_d, exp_sp_d = _run_shell_and_path_deep_edges(sp, st, repo, tdir)
    got = [
        sp._has_unquoted_ps_backtick_obfuscation("p`y`t`h`o`n -V"),
        sp._has_unquoted_ps_backtick_obfuscation("echo 'a`b' \"c`d\""),
        sp._deobfuscate_ps_backticks("p`y`t`h`o`n 'a`b'"),
        sp._extract_redirection_targets("echo hi > scripts/a.py 2>&1 && cmd >> .staging/b.txt"),
        sp._extract_redirection_targets("echo 'a > b' >= 1 -> 2 > "),
        sp._tokenize_shell_tokens("echo 'unclosed"),
        sp._split_shell_segments("echo 1 2>&1 | findstr 1; dir && echo ok || echo err"),
        any("scripts/z.py" in item for item in unwrapped),
        sp._extract_output_flag_targets_segment('py x.py --output=a.txt --out "b.txt" --output'),
        sp._extract_output_flag_targets("rg -o pat file.py"),
        sp._extract_output_flag_targets_segment("pytest -o log_file=scripts/out.log -o filterwarnings=ignore"),
        sp._extract_output_flag_targets_segment("python -O x.py --out:a.txt"),
        sp._extract_archive_targets_segment("7z x a.zip -o.staging/out"),
        sp._extract_archive_targets_segment('python -c "shutil.unpack_archive(\'a.zip\', extract_dir=\'.staging/d\')"'),
        sp._extract_archive_targets_segment("tar -xf a.tar -C scripts"),
        sp._extract_archive_targets_segment("unzip a.zip -d.staging/u"),
        sp._extract_archive_targets_segment("Expand-Archive a.zip dest_dir"),
        sp._extract_archive_targets_segment("Expand-Archive a.zip -DestinationPath .staging/d"),
        sp._extract_redirection_targets_single('echo "x" > "scripts/f \\"1\\".py" >= 1'),
        sp._extract_redirection_targets_single("cmd 1>&2 a => b -> c >= d"),
        sp._extract_redirection_targets("echo a > scripts/x.py"),
        sp._seg_is_pytest_invocation(["pytest", "t.py"], 0, "pytest"),
        sp._seg_is_pytest_invocation(["python", "scripts/platform_runner.py", "--pytest-isolated"], 0, "python"),
        len(st._split_shell_segments("@'\nline;1|2\n'@ && echo ok")),
        st._split_shell_segments("echo 'a''b' | findstr a"),
        st._tokenize_shell_tokens("@'\nhi\n'@"), st._tokenize_shell_tokens("@'\nunclosed"),
        st._extract_cmd_c_quote_aware('& cmd /q /c "echo hi"'),
        st._extract_cmd_c_quote_aware("%comspec% /k echo a b"),
        st._extract_cmd_c_quote_aware('cmd "quoted" /c echo'),
        st._extract_cmd_c_quote_aware("cmd /c"),
        (exceeded, len(subs) >= 1),
        "echo a" in st._unwrap_shell_subcommands("& { echo a }"),
        [st._match_here_string_open(s, p) for s, p in (("@'\nbody\n'@", 0), ('@"\r\nbody\r\n"@', 0), ("@", 0), ("@x\n", 0), ("echo", 5))],
        [st._find_here_string_close(s, p, "'") for s, p in (("unclosed'@\nbody", 0), ("'@\n", 0), ("\n'@\n", 1), ("body\n'@; echo ok", 0))],
        st._step_quoted_tok_char('"a\\""', 1, 5, '"', q_chars),
        st._skip_double_quoted_span('"a\\""', 2, 5),
        st._has_unquoted_ps_backtick_obfuscation("@'\na`b\n'@"),
        st._deobfuscate_ps_backticks("@'\na`b\n'@ && p`y"),
        st._norm_cmd_verb("&('C:\\tools\\pwsh.exe')"),
        [t[1] for t in toks_esc],
        st._has_unquoted_ps_backtick_obfuscation('echo "a\\"b`c"'),
        (len(segs_esc), segs_esc[2].startswith("&")),
        "Set-Content a.py x" in "\n".join(st._unwrap_shell_subcommands('powershell -c \\"echo hi\\" && & { Set-Content a.py x }')),
        st._extract_balanced_parens("abc", 0),
        st._extract_balanced_parens("f('a\\')', \"b\\\"\")", 1)[0],  # type: ignore[index]
        st._split_top_level_args("'a,b', [1, 2], {k: 1}, (3, 4)"),
        st.check_unbalanced_quotes_fail_closed(None),  # type: ignore[arg-type]
        sp._has_unstaged_temp_script_targeting_protected(f'python "{tdir / "run.py"}" scripts/a.py', repo),
        sp._has_unstaged_temp_script_targeting_protected("python scripts/platform_runner.py --json", repo),
        sp._is_abs_temp_dir_path("relative/path.py"), sp._is_abs_temp_dir_path(str(tdir / "run.py")),
        sp._is_abs_temp_dir_path(not_temp),
        sp._is_temp_or_scratch_script_token("%TEMP%\\run.py"), sp._is_temp_or_scratch_script_token(".staging/run.py"),
        sp._is_temp_or_scratch_script_token("scratch/run.py"), sp._is_temp_or_scratch_script_token("scripts/scratch/run.py"),
        sp._arg_targets_protected_outside_staging("--out=scripts/a.py", repo),
        sp._arg_targets_protected_outside_staging("NK Proget/Online/a.py", repo),
        sp._arg_targets_protected_outside_staging("NK Proget/Locale/App/.staging/a.py", repo),
        sp._arg_targets_protected_outside_staging("PATCH_NOTES.md", repo),
        sp._extract_python_m_target(["python", "-W", "ignore", "-m", "json.tool"], 0),
        sp._extract_python_m_target(["python", "-Bmzipfile"], 0),
        sp._is_python_m_targeting_protected(["python", "-m", "json.tool"], 0, repo),
        sp._is_python_m_targeting_protected(["python", "-m", "scripts.win32_2pc_engine"], 0, repo),
        sp._is_python_m_targeting_protected(["python", "-m", "http.server"], 0, repo),
        sp._find_invoked_script_index(["python", "-B", "-u", "run.py"], 0, "python"),
        sp._inspect_temp_shell_script_content(str(ps1_bad), repo),
        sp._inspect_temp_shell_script_content(str(ps1_ok), repo),
        sp._is_temp_script_body_unsafe("python", str(sb_py), sb_s, repo, lambda *_a, **_k: None),
        sp._is_temp_script_body_unsafe("python", str(bad_py), bad_s, repo, lambda *_a, **_k: None),
        sp._seg_has_unstaged_temp_script(py_in_scripts, repo, lambda *_a, **_k: None),
        *got_sp_d,
    ]
    exp = [
        True, False, "python 'a`b'", ["scripts/a.py", ".staging/b.txt"], ["__empty_redirect__"], None,
        ["echo 1 2>&1", "findstr 1", "dir", "echo ok", "echo err"], True,
        ["a.txt", "b.txt", "__empty_redirect__"], [], ["scripts/out.log"], ["a.txt"],
        [".staging/out"], [".staging/d"], ["scripts"], [".staging/u"], ["dest_dir"], [".staging/d"],
        ['scripts/f "1".py'], [], ["scripts/x.py"], True, True,
        2, ["echo 'a''b'", "findstr a"], [("@'\nhi\n'@", "hi\n", True)], None,
        "echo hi", "echo a b", "", "", (True, True), True,
        [(3, "'"), (4, '"'), None, None, None], [-1, -1, 3, 7],
        (2, '"'), (4, True), False, "@'\na`b\n'@ && py", "pwsh", ["echo", 'a"b"c', "it's"],
        False, (3, True), True, None, "'a\\')', \"b\\\"\"", ["'a,b'", "[1, 2]", "{k: 1}", "(3, 4)"], None,
        True, False, False, True, False, True, False, True, False,
        True, True, False, True, ("json.tool", 5), ("zipfile", 2), False, True, True,
        3, True, False, False, True, False, *exp_sp_d,
    ]
    return got, exp


def test_g2_fast_shell_tokenize_and_parser(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-021][C-022][C-029] Verify shell_tokenize, here-strings, redirections, archives, and shell_parser AST paths."""
    got, exp = _run_shell_tokenize_and_parser(tmp_path)
    assert got == exp


def _run_shell_redaction_and_write_detector() -> Tuple[List[Any], List[Any]]:
    from _internal.nk_hook_gate import shell_redaction as sr, shell_write_detector as swd

    ast_src1 = 'base = "scripts"\np = Path(base, "a.py")\nq = f"{base}/b.py"\nr = "a.py" if cond else "b.py"\narr = ("x.py", "y.py")\nt = arr[0]\nu = os.path.join("scripts", "c.py")\n'
    t1 = ast.parse(ast_src1)
    s1 = sr.build_ast_symtab(t1)

    ast_src2 = (
        "a, b = 'scripts', 'x.py'\nc, d = ('u',)\nx: str = 'typed'\n"
        "if (w := 'walrus'):\n    pass\n"
        "p = Path('scripts') / 'C:/abs'\nf1 = f'{a}/{b}'\nf2 = f'{a}/{unknown}'\n"
        "bad_sub = unknown[0]\nenv_t = os.environ['TEMP']\nenv_o = os.environ['OTHER']\npr = Path('scripts').with_suffix('.py')\n"
    )
    t2 = ast.parse(ast_src2)
    s2 = sr.build_ast_symtab(t2)

    sym_m1 = sr.build_ast_symtab(ast.parse("a, b = ('x',)\nc, d = ('p', 'q')\ne, f = z\n"))
    sym_m2: Dict[str, List[ast.AST]] = {}
    sr._bind_for_target(ast.parse("x = 1").body[0], sym_m2)
    sr_empty_bind = dict(sym_m2)
    sr._bind_for_target(ast.parse("for k in ('u', 'v'): pass").body[0], sym_m2)
    sym_m3 = sr.build_ast_symtab(ast.parse("uninit: str\ninit: str = 'ok'\n"))

    dummy = Path("C:/nk_dummy_swd")
    ro_strip_cmds = (
        'rg "scripts/a.py" NK_Hub/', 'findstr /c:"scripts/a.py" foo.py', 'rg --regexp="NK_SECRET" scripts/',
        'git grep -e "NK_KEY" scripts/', 'Select-String -Pattern "scripts/x" -Path a.py', 'cmd /c "rg pat a.py"',
        "rg -A 2 -- pat a.py", "git show -Gpat", "git --attr-source main show -S pat",
        "rg pat a.py | Select-Object Line",
    )
    ro_keep_cmds = (
        "", "rg `whoami` scripts/", 'rg "foo" scripts/ > scripts/out.txt', "git --upload-pack=evil log",
        "git status", "git -c core.fsmonitor=evil status", "git show -s nk_tracking/oracle_holdout/x.json",
        "git --config-env=a=B log",
    )

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_ALLOW_GOVERNANCE_OVERRIDE", "1")
        gov_tok_bad = swd._is_authorized_governance_override_cmd(
            "python scripts/win32_2pc_engine.py --allow-governance-override --override-reason=\"valid_reason_123\" --governance-token=bad --lane-id=l1 --staging-dir=.staging",
            dummy,
        )
        gov_no_tok = swd._is_authorized_governance_override_cmd(
            "python scripts/win32_2pc_engine.py --allow-governance-override --override-reason=short",
            dummy,
        )
    qbm_edges = (
        swd._is_readonly_quality_baseline_cmd("python scripts/quality_baseline_manager.py --check-only --lane-id=l1", "scripts/quality_baseline_manager.py"),
        swd._is_readonly_quality_baseline_cmd("python scripts/quality_baseline_manager.py --check-only --lane-id l1 --json", "scripts/quality_baseline_manager.py"),
        swd._is_readonly_quality_baseline_cmd("python scripts/quality_baseline_manager.py --bad-flag --check-only", "scripts/quality_baseline_manager.py"),
        swd._is_readonly_quality_baseline_cmd("python scripts/quality_baseline_manager.py --check-only update", "scripts/quality_baseline_manager.py"),
        swd._is_readonly_quality_baseline_cmd("python scripts/quality_baseline_manager.py --json", "scripts/quality_baseline_manager.py"),
        swd._is_readonly_quality_baseline_cmd("echo 'unclosed", "scripts/quality_baseline_manager.py"),
        swd._is_readonly_quality_baseline_cmd("python scripts/other.py", "scripts/quality_baseline_manager.py"),
    )
    swd_extra = (
        swd._has_valid_reason_and_token(None),
        swd._is_allowed_script_parent("", dummy),
        swd._segment_has_write_indicator("&('Set-Content') a.py x", "&('Set-Content') a.py x"),
        swd._is_authorized_script_invocation("echo a && echo b", dummy),
        gov_tok_bad, gov_no_tok,
    )
    got = [
        sr._scan_quotes_clean('echo "a\\"b" \'c\'\'d\'', True), sr._scan_quotes_clean("echo $(id)", True),
        sr._scan_quotes_clean("echo 'it''s' \"a\\\\b\"", True), sr._scan_quotes_clean("echo 'unclosed", True),
        sr._has_non_readonly_open("os.open('f', os.O_WRONLY)"), sr._has_non_readonly_open("os.open('f', 0)"),
        sr._has_non_readonly_open("os.open('f', 1)"), sr._has_non_readonly_open("open('f', mode='w')"),
        sr._has_non_readonly_open("io.open('f', 'r')"), sr._has_non_readonly_open("open('f'"),
        sr._has_non_readonly_open("open('f').write('x')"), sr._has_non_readonly_open("p.open('w')"),
        sr._has_non_readonly_open("os.open('f', os.O_RDONLY)"), sr._has_non_readonly_open("os.open('f', os.O_CREAT)"),
        sr._has_balanced_path_mutation("Path('a/b').write_text('x')"), sr._has_balanced_path_mutation("Path('a/b').read_text()"),
        sr._has_balanced_path_mutation("Path('a'"), sr._has_balanced_path_mutation("Path('a/b').unlink()"),
        sr._has_balanced_path_mutation("nada"),
        sr.resolve_ast_literals(t1.body[1].value, s1), sr.resolve_ast_literals(t1.body[2].value, s1),
        sr.resolve_ast_literals(t1.body[3].value, s1), sr.resolve_ast_literals(t1.body[5].value, s1),
        sr.resolve_ast_literals(t1.body[6].value, s1), "scripts" in sr.collect_resolved_ast_hints(t1.body[1].value, s1),
        sr.has_unsafe_dynamic_ast(t1.body[5].value, s1), sr.has_unsafe_dynamic_ast(t1.body[1].value, s1),
        sr._is_rooted_rhs_path("C:foo"), sr.resolve_ast_literals(t2.body[4].value, s2),
        sr.resolve_ast_literals(t2.body[5].value, s2), sr.resolve_ast_literals(t2.body[6].value, s2),
        sr._is_safe_os_temp_subscript(t2.body[8].value), sr._is_safe_os_temp_subscript(t2.body[9].value),
        "walrus" in sr.collect_resolved_ast_hints(ast.parse("w.attr").body[0].value, s2),
        sr._redact_safe_si_literals("cmd /c echo x", "cmd /c echo x"),
        "__SAFE_PROMPT__" in sr._mask_balanced_prompt_payloads("python scripts/v.py --prompt='it''s ok' --flag=1", "python scripts/v.py --prompt='it''s ok' --flag=1"),
        sr._mask_balanced_prompt_payloads('python scripts/v.py --prompt="a\\"b"', 'python scripts/v.py --prompt="a\\"b"'),
        ("a" in sym_m1, "b" in sym_m1, sr.resolve_ast_literals(ast.Name("d"), sym_m1), len(sym_m1["e"]), len(sym_m1["f"])),
        sr_empty_bind, ("k" in sym_m2, len(sym_m2["k"])),
        ("uninit" not in sym_m3, sr.resolve_ast_literals(ast.Name("init"), sym_m3)),
        sr.resolve_ast_literals(ast.Constant("ok"), {}, depth=5),
        sr.resolve_ast_literals(ast.Constant("ok"), {}, depth=6),
        sr._is_os_environ_attr(ast.parse("os.environ").body[0].value),
        sr._is_os_environ_attr(ast.parse("os.path").body[0].value),
        [sr._is_dq_unsafe_sub(s, 0, s[0]) for s in ("$(x)", "${x}", "<(x)", ">(x)", "$a", "<a", "x(")],
        sr._step_dq_quote("`x", 0, allow_bt=False, check_sub=True, out=None),
        sr._step_dq_quote("`x", 0, allow_bt=True, check_sub=True, out=None),
        [swd._ps_mutating_var_target_in_seg(s) for s in ("& Set-Content $target x", "Remove-Item $env:MY_VAR", "Set-Content", "Set-Content $env:TEMP/x.txt x", "Set-Content $null x", "Get-Content $target", "echo 'unclosed")],
        [swd._has_inline_governance_env_tampering(s) for s in ("os.putenv('NK_LANE_ID','x')", "set NK_HOLDOUT_DIR=x", "cmd /c si Env:TEMP x", "setx FOO bar", 'rg "NK_ALLOW_GOVERNANCE_OVERRIDE" scripts/', "", "echo ok")],
        [swd._segment_has_write_indicator("Set-Content a.txt x" if i == 1 else "x", s) for i, s in enumerate(("$env:PYTHONUTF8=1", "Set-Content a.txt x", "importlib.import_module('os')", "Expand-Archive a.zip b", "[IO.File]::WriteAllText('a','b')", "open('a.py', 'w')", "Path('a.py').write_text('x')"))],
        swd._has_non_redirection_write_indicator(""), swd._has_non_redirection_write_indicator("Remove-Item foo.py"),
        swd._has_non_redirection_write_indicator('powershell -c "Set-Content scripts/a.py x"'),
        swd._has_cmd_write_indicator("tar -xf a.tar -C scripts", dummy), swd._has_cmd_write_indicator("echo hi > .staging/ok.txt", dummy),
        swd._has_cmd_write_indicator("rg foo scripts/", dummy), swd._has_cmd_write_indicator("python run.py --output scripts/a.py", dummy),
        swd._has_cmd_write_indicator("Set-Content notes.txt hello", dummy),
        swd._is_authorized_governance_override_cmd(f"python scripts/win32_2pc_engine.py {_ALLOW_GOV_FLAG}", dummy),
        swd._is_authorized_script_invocation(f"python scripts/win32_2pc_engine.py {_ALLOW_GOV_FLAG}", dummy),
        swd._is_readonly_search_val_flag("-A", "-a"),
        swd._scan_safe_ro_meta("rg -e 'ok' scripts/ | Select-String x", allow_pipe=True),
        swd._scan_safe_ro_meta("rg $(whoami) scripts/", allow_pipe=True),
        swd._split_unquoted_single_pipes("rg a || rg b"),
        swd._strip_readonly_search_patterns("findstr /G:nk_tracking/oracle_holdout/x.json a.py"),
        swd._strip_readonly_search_patterns("findstr /f nk_tracking/oracle_holdout/x.json pat"),
        swd._strip_readonly_search_patterns("findstr /c:secret target.py"),
        swd._strip_readonly_search_patterns("git log --grep=sec -- -n"),
        swd._step_findstr_flag(1, 2, "findstr", "/c", set(), {}),
        swd._step_findstr_flag(1, 2, "findstr", "/g", set(), {}),
        swd._step_findstr_flag(1, 3, "findstr", "/c:foo", set(), {}),
        swd._step_ro_search_flag(1, 3, "findstr", "/s", "/s", set(), {}),
        swd._step_ro_search_flag(1, 3, "findstr", "/sp", "/sp", set(), {}),
        [swd._find_shell_payload_idx(t, sh) for t, sh in (([("powershell", "powershell", False), ("-ep", "-ep", False), ("bypass", "bypass", False), ("-c", "-c", False), ("dir", "dir", False)], "powershell"), ([("cmd", "cmd", False), ("/c", "/c", False), ("dir", "dir", False)], "cmd"), ([("cmd", "cmd", False)], "cmd"))],
        swd._is_pure_ro_search_segment("rg pat a.py"), swd._stage_has_write_sink("Out-File a.txt", "out-file"),
        all("__SAFE_SEARCH_PAT__" in swd._strip_readonly_search_patterns(c) for c in ro_strip_cmds),
        all(swd._strip_readonly_search_patterns(c) == c for c in ro_keep_cmds),
        qbm_edges, swd_extra,
    ]
    exp = [
        True, False, True, False, True, False, True, True, False, True, True, True, False, True,
        True, False, True, True, False, ["scripts/a.py"], ["scripts/b.py"], ["a.py", "b.py"], ["x.py", "y.py"],
        ["scripts/c.py"], True, True, False, True, ["C:/abs"], ["scripts/x.py"], [], True, False, True,
        "cmd /c echo x", True, 'python scripts/v.py --prompt="a\\"b"',
        (True, True, ["q"], 1, 1), {}, (True, 2), (True, ["ok"]), ["ok"], [], True, False,
        [True, True, True, True, False, False, False], (0, '"', False), (2, '"', True),
        [True, True, False, False, False, False, False],
        [True, True, True, True, False, False, False],
        [False, True, True, True, True, True, True],
        False, True, True, True, False, False, True, True, False, False,
        True, True, False, None,
        "findstr /G:nk_tracking/oracle_holdout/x.json __SAFE_SEARCH_PAT__",
        "findstr /f nk_tracking/oracle_holdout/x.json __SAFE_SEARCH_PAT__",
        'findstr /c:"__SAFE_SEARCH_PAT__" target.py',
        "git log --grep=__SAFE_SEARCH_PAT__ -- -n",
        None, None, (1, True), (1, False), None, [4, 2, None], True, True, True, True,
        (True, True, False, False, False, False, False), (None, False, True, False, False, False),
    ]
    return got, exp


def test_g2_fast_shell_redaction_and_write_detector() -> None:
    """[C-021][C-022][C-024] Verify shell_redaction, AST symtab, and shell_write_detector search masking & PS vars."""
    got, exp = _run_shell_redaction_and_write_detector()
    assert got == exp


def _run_ast_alias_and_inline_open_sinks(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_hook_gate import ast_alias_guard as aag, ast_inline_guard as aig

    repo = _make_min_repo(tmp_path, "hub_aag")
    _, open_al1, env_al1 = aag.collect_ast_extra_aliases(ast.parse("from io import open as io_op, BytesIO\nfrom nt import path as nt_p, environ as nt_ev"))
    t_path = ast.parse("p = Path('scripts/a.py')\np.replace('a', 'b')\n")

    t_alias = ast.parse("import nt as n, io as i\nfrom shutil import copy2 as c2\nfrom builtins import open as bo\nfrom nt import environ as ne\nfn = i.FileIO\nfn('x', 'w')")
    os_al, _, os_mut, _ = aag.collect_ast_import_aliases(t_alias)
    io_al2, open_al2, env_al2 = aag.collect_ast_extra_aliases(t_alias)
    sym2 = aig.build_ast_symtab(t_alias)

    t_sq = ast.parse("import nt, posix as px, shutil as sh, _io, sqlite3 as sq\nfrom shutil import rmtree as rm\nfrom pathlib import PurePath as PP\nfrom codecs import open as copen\nfrom nt import environ as nenv\nfrom sqlite3 import connect as sqc\npr = Path('scripts').with_suffix('.py')\n")
    os_sq, sh_sq, mut_sq, pa_sq = aag.collect_ast_import_aliases(t_sq)
    io_sq, open_sq, env_sq = aag.collect_ast_extra_aliases(t_sq)
    sq_m, sq_c = aag.collect_sqlite_aliases(t_sq)
    sym_sq = aig.build_ast_symtab(t_sq)

    t_arc = ast.parse("from os import popen as op\nfrom logging.handlers import RotatingFileHandler as RFH\nimport zipfile as zf\nwith zf.ZipFile('scripts/a.zip', 'w') as z:\n    z.writestr('x', '1')\nz2 = zf.ZipFile(mode='w')\nRFH('scripts/app.log')")
    sctx = aag.collect_sink_aliases(t_arc)
    wsym = aag.build_with_symtab(t_arc, {})
    deny_fn = lambda _t: {"decision": "deny"}

    deny_srcs = (
        'from . import rel_mod\nopen("scripts/a.py", "w")',
        'from other_pkg import gettempdir\nopen(gettempdir() + "/x.py", "w")',
        'from os import replace as r\nfn = r\nfn("scripts/a.py", "scripts/b.py")',
        'from shutil import rmtree as rt\nfn = rt\nfn("scripts")',
        'import nt\nnt.replace("scripts/a.py", "scripts/b.py")',
        'import posix\nposix.unlink("scripts/a.py")',
        'fn = open\nfn("scripts/a.py", "w")',
        'import builtins\nfn = builtins.open\nfn("scripts/a.py", "w")',
        'import io\nfn = io.open\nfn("scripts/a.py", "w")',
        'import io\nfn = io.FileIO\nfn("scripts/a.py", "w")',
        'from codecs import open as co\nfn = co\nfn("scripts/a.py", "w")',
        "from pathlib import Path\np = Path('nk_tracking/governance_lock.json')\nop = p.open\nop()",
    )
    ok_src = 'from os import replace as r\nfrom builtins import open as bo\nfn_r = r\nfn_r(".staging/a.py", ".staging/b.py")\nfn = open\nfn("scripts/a.py", "r")\nbo("scripts/a.py", "rb")'
    str_rep_call = ast.parse("s = 'abc'\ns.replace('a', 'b')").body[1].value  # type: ignore[attr-defined]

    got = [
        "bytesio" not in open_al1, "io_op" in open_al1, "nt_p" not in env_al1, "nt_ev" in env_al1,
        aag.is_benign_str_replace_call(t_path.body[1].value, "p", "replace", {"p": [t_path.body[0].value]}, {"os"}, {"shutil"}, {"path"}),  # type: ignore[arg-type]
        aag._collect_string_hints(ast.parse("x = 123")),
        aig._is_target_write_allowed("", repo), aig._is_target_write_allowed("C:/tmp/a.txt:evil", repo),
        aig._has_protected_non_staged_hint(["../evil"]), aig._has_protected_non_staged_hint([".staging/scripts/ok.py"]),
        aig._has_real_staging_or_tempfile_expr(ast.parse("tempfile.gettempdir() + '/a.txt'", mode="eval").body, None, None, set()),
        aig._has_real_staging_or_tempfile_expr(ast.parse("other.gettempdir() + '/a.txt'", mode="eval").body, None, None, set()),
        aig.inspect_python_source_mutations('from tempfile import gettempdir\nopen(gettempdir() + "/ok.txt", "w")', repo),
        [aig.inspect_python_source_mutations(s, repo)["decision"] for s in deny_srcs],  # type: ignore[index]
        aig.inspect_python_source_mutations(ok_src, repo),
        {"nt", "posix", "n"}.issubset(os_al), "c2" in os_mut, "open" not in os_mut, "i" in io_al2, "bo" in open_al2, "ne" in env_al2,
        aag.symtab_binds_open_fn(t_alias.body[-1].value, sym2, io_al2, open_al2),  # type: ignore[attr-defined]
        callable(aag.symtab_binds_mut_fn) and callable(aag.check_inline_env_tamper),
        ("px" in os_sq and "sh" in sh_sq, "rm" in mut_sq, "pp" in pa_sq, "_io" in io_sq, "copen" in open_sq, "nenv" in env_sq, "sq" in sq_m, "sqc" in sq_c),
        aag._is_path_like_receiver(t_sq.body[6].value, sym_sq, pa_sq, set()),  # type: ignore[attr-defined]
        "op" in sctx["os_popen"], "rfh" in sctx["log_clss"], "z" in wsym,
        aag._extract_mode_kw_or_pos(ast.parse("f(**kw)").body[0].value, 1), aag._is_tar_readonly_mode("r:gz"),
        aag.is_archive_ctor_call(t_arc.body[3].items[0].context_expr, wsym, sctx),  # type: ignore[attr-defined]
        aag._check_archive_sink_call(t_arc.body[4].value, "zipfile", "ZipFile", wsym, sctx, deny_fn)["decision"],  # type: ignore[attr-defined]
        aag._check_archive_sink_call(t_arc.body[3].body[0].value, "writestr", "writestr", wsym, sctx, deny_fn)["decision"],  # type: ignore[attr-defined]
        (aag.expand_temp_env_vars("%TEMP%/x.txt").endswith("/x.txt"), "%" not in aag.expand_temp_env_vars("%TEMP%/x.txt")),
        (aag.check_dunder_escape_attr(ast.parse("x.__subclasses__").body[0].value) or {}).get("decision"),  # type: ignore[attr-defined]
        (aag._check_reflective_getattr_sink(ast.parse("getattr(o, 'eval')").body[0].value, "getattr") or {}).get("decision"),  # type: ignore[attr-defined]
        aag._check_reflective_getattr_sink(ast.parse("foo(o, 'eval')").body[0].value, "foo"),  # type: ignore[attr-defined]
        aag._is_gov_key_str("NK_MODEL_PROFILE"),
        aag._is_gov_key_str(next(iter(aag._GOV_ENV_HINT_EXACT))),
        aag._is_gov_key_str(aag._GOV_ENV_HINT_PREFIXES[0] + "x"),
        [aig._is_write_only_open_mode(m) for m in ("w", "r+", None, "w+", "r")],
        aig._is_allowed_dynamic_ro_expr(ast.parse("open(p)").body[0].value, repo, {}, None),  # type: ignore[arg-type]
        aig._extract_fallback_mutation_targets(str_rep_call, "s", "replace", "replace", None, ("os",), {"path"}),
    ]
    exp = [
        True, True, True, True, False, ["x"], True, False, True, False, True, False, None,
        ["deny"] * len(deny_srcs), None,
        True, True, True, True, True, True, True, True,
        (True, True, True, True, True, True, True, True), True,
        True, True, True, "__dynamic__", True, True, "deny", "deny", (True, True),
        "deny", "deny", None, False, True, True,
        [True, False, False, False, False], False, [],
    ]
    return got, exp


def test_g2_fast_ast_alias_and_inline_open_sinks(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-021][C-022][C-025] Verify ast_alias_guard aliases/symtab/archive/dunder sinks and open mode guards."""
    got, exp = _run_ast_alias_and_inline_open_sinks(tmp_path)
    assert got == exp


def _run_ast_inline_guard_paths_and_d11(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_hook_gate import ast_inline_guard as aig

    repo = _make_g2_repo(tmp_path, "repo_aig")
    dummy = Path("C:/nk_dummy_r3")
    big_unstaged = _write_oversized_py(tmp_path / "big_unstaged.py")
    small_unstaged = tmp_path / "small_unstaged.py"
    small_unstaged.write_text("X = 1\n", encoding="utf-8")
    big_staged = _write_oversized_py(repo / ".staging" / "big_staged.py")

    p1: List[str] = []
    s1: set[int] = set()
    p2, _ = aig.extract_python_inline_c_payloads([("&", "&", False), ("py", "py", False), ("-W", "-W", False), ("ignore", "ignore", False), ("-c", "-c", False), ("x=1", "x=1", False)])

    deny_srcs = (
        "__import__('os').system('dir')",
        "import builtins\ngetattr(builtins, '__import__')('os')",
        "import importlib\nimportlib.import_module('os')",
        "import importlib\nimportlib.reload(mod)",
        "import importlib.util as iu\niu.spec_from_file_location('m', 'a.py')",
        "from importlib.util import module_from_spec as mfs\nmfs(spec)",
        "import importlib\ngetattr(importlib, 'import_module')('os')",
        "from pathlib import Path\nPath('scripts/a.py').replace('b.py')",
        "open('scripts/pkg/a.py', 'w')",
        "from pathlib import Path\np = Path('tests', 'test_ok.py')\np.write_text('x')",
        "import os\nt = '.staging'\nos.replace('x', f'{t}/../../scripts/pkg/a.py')",
        "import shutil\nshutil.rmtree('scripts')",
        "from pathlib import Path\np = Path('.staging/a.py')\np.unlink()\np.replace('scripts/pkg/a.py')",
        "def bad(:\n",
        'from pathlib import Path\nPath.replace("scripts/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.replace(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.rename(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.hardlink_to(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.symlink_to(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.open("scripts/tensor_rsi.py", "w")',
        'tmp_path = Path("scripts") / dyn_name\ntmp_path.write_text("x")',
        'def gettempdir():\n    return "scripts"\nopen(gettempdir() + "/x.py", "w")',
        "import _internal", "import scripts", "import nk_custom",
        "import linecache\nlinecache.getline('a.py', 1)",
        "import tokenize\ntokenize.open('a.py')",
        "import fileinput\nfileinput.input('a.py')",
        "import pkgutil\npkgutil.get_data('m', 'a.py')",
        "import mmap\nmmap.mmap(-1, 16)",
        "attr = 'open'\ngetattr(obj, attr)",
        "open('scripts/a.py', 'w')", "open('tests/t.py', 'a')", "open('.agents/AGENTS.md', 'wb')",
        "import io\nio.open('scripts/a.py', 'w')", "import io\nio.FileIO('tests/t.py', 'w')",
        "from codecs import open as co\nco('scripts/a.py', 'w')", "import os\nos.replace('.staging/a.py', 'scripts/a.py')",
        "import os\nos.unlink('tests/t.py')", "import os\nos.symlink('.staging/a.py', 'scripts/a.py')",
        "import os\nos.chmod('scripts/a.py', 0o777)", "import os\nos.truncate('scripts/a.py', 0)",
        "import shutil\nshutil.rmtree('scripts')", "import shutil\nshutil.copy('.staging/a.py', 'tests/t.py')",
        "import sqlite3\nsqlite3.connect('scripts/x.db')", "import logging\nlogging.FileHandler('scripts/x.log')",
        "from pathlib import Path\nPath('scripts/a.py').write_text('x')", "from pathlib import Path\nPath('tests/t.py').write_bytes(b'x')",
        "from pathlib import Path\nPath('scripts/a.py').open('w')", "from pathlib import Path\nPath('.staging/a.py').replace('scripts/a.py')",
        "from pathlib import Path\nPath('.staging/a.py').rename('tests/t.py')", "from pathlib import Path\nPath('scripts/a.py').unlink()",
        "from pathlib import Path\n(Path('.staging') / '/scripts/a.py').write_text('x')", "from pathlib import Path\n(Path('.staging') / '../tests/t.py').write_text('x')",
        "if (p := 'scripts/a.py'):\n    open(p, 'w')", "for p in ('scripts/a.py', 'tests/t.py'):\n    open(p, 'w')",
        "eval('1+1')", "exec('x=1')", "compile('x=1', 's', 'exec')", "import os\nos.popen('dir')",
        "import subprocess\nsubprocess.run(['dir'])", "import zipfile\nzipfile.ZipFile('scripts/e.zip', 'w')",
        "import tarfile\ntarfile.open('tests/e.tar', 'w')",
    )
    env_srcs = (
        "import os\nos.environ['NK_ALLOW_GOVERNANCE_OVERRIDE'] = '1'",
        "import os\nos.environ['NK_' + 'ALLOW_GOVERNANCE_OVERRIDE'] = '1'",
        "import os\nos.environ.update({'NK_HOLDOUT_DIR': '/tmp/x'})",
        "import os\nos.putenv('NK_LANE_ID', 'bypass')",
        'from os import environ as e\ne["NK_ALLOW_GOVERNANCE_OVERRIDE"] = "1"',
        'import nt\nnt.environ.setdefault("NK_HOLDOUT_DIR", "/tmp")',
        'import os\nos.environ.update({"NK_" + "TENSOR_X": "1"})',
        'import os\nos.environ.update(NK_ALLOW_GOVERNANCE_OVERRIDE="1")',
        "import os\nos.environ['NK_GOVERNANCE_HMAC_KEY_PATH']='x'",
        "from os import environ as e\ne['NK_LANE_ID']='x'",
    )
    ok_srcs = (
        "from pathlib import Path\np = Path('scripts/a.py')\na = p.as_posix().replace('/', '_')\nb = p.read_text().replace('X', 'Y')\n",
        'from pathlib import Path\nlines = Path("a.txt").read_text().splitlines()\nline = lines[0]\nx = line.replace("a", "b")\n',
        "s = 'hello'\ns.replace('h', 'j')\n",
        "from pathlib import Path\nPath('.staging/ok.py').write_text('OK=1')\n",
        "with open('scripts/pkg/a.py', 'r', encoding='utf-8') as f:\n    data = f.read()\n",
        "import os\nos.environ['MY_APP_FLAG'] = '1'\n",
        'from pathlib import Path\nPath.replace(".staging/a.py", ".staging/b.py")',
        'from pathlib import Path\nPath.open("scripts/tensor_rsi.py", "r")',
        'import tempfile\nopen(tempfile.gettempdir() + "/ok.txt", "w")',
        'open(".staging/" + dyn_name, "w")',
    )

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(aig, "_resolve_target_path", lambda _s, _r: Path("r/.staging/lanes/l1/a.py"))
        mp.setattr(aig, "_is_valid_staging_path", lambda _c, _r: True)
        mp.setattr("scripts._internal.nk_common.lane_registry.verify_lane_access", lambda *_a: (False, "denied"))
        den_aig = aig._deny_ast_lits_lane_if_needed(["a.py"], repo, "cid_1")

    got = [
        all((aig.inspect_python_source_mutations(s, repo) or {}).get("decision") == "deny" for s in deny_srcs),
        all((aig.inspect_python_source_mutations(s, repo) or {}).get("reason_code") == "UNAUTHORIZED_GOVERNANCE_OVERRIDE" for s in env_srcs),
        all(aig.inspect_python_source_mutations(s, repo) is None for s in ok_srcs),
        aig._read_script_source_guarded(repo / "missing_script.py", False),
        aig._is_readonly_mode_str("scripts/tensor_rsi.py"), aig._is_readonly_mode_str("rb"),
        aig.inspect_script_file_ast(str(big_unstaged), repo)["reason_code"],  # type: ignore[index]
        aig.inspect_python_script_file(str(big_unstaged), repo)["reason_code"],  # type: ignore[index]
        aig.inspect_script_file_ast(str(small_unstaged), repo),
        aig.inspect_script_file_ast(str(big_staged), repo),
        aig.inspect_script_file_ast(str(tmp_path), repo)["reason_code"],  # type: ignore[index]
        aig._norm_py_verb("C:\\Py\\python3w.exe"), aig._consume_py_c_flag(["py", "-Bcprint(1)"], 1, p1, s1), p1, p2,
        aig._literal_str_from_node(ast.parse("Path('scripts/a.py')").body[0].value),
        aig._is_non_staged_target_allowed(dummy / "NK Proget" / "Locale" / "A" / "x.py", "NK Proget/Locale/A/x.py", dummy),
        aig._is_non_staged_target_allowed(tmp_path / "ext" / "scratch" / "ok.txt", "scratch/ok.txt", repo),
        aig._is_non_staged_target_allowed(tmp_path / "ext" / "scripts" / "scratch" / "bad.txt", "scripts/scratch/bad.txt", repo),
        aig._is_anchored_staging_hint("scripts/.staging/a.py"), aig._is_anchored_staging_hint(".staging/a.py"),
        aig._deny_dynamic_hint_rule(["nk proget/online/a.py"], "nk proget online")["reason_code"],
        aig._is_blocked_appdata_or_locale(tmp_path / "AppData" / "Local" / "nk_hub" / "state.json", "%LOCALAPPDATA%/nk_hub/state.json"),
        aig._is_blocked_appdata_or_locale(tmp_path / "other" / "safe.txt", str(tmp_path / "other" / "safe.txt")),
        aig._is_blocked_appdata_or_locale(tmp_path / "other" / ".env", str(tmp_path / "other" / ".env")),
        (den_aig or {}).get("reason_code"),
    ]
    exp = [
        True, True, True, (None, None), False, True,
        "SCRIPT_AST_SIZE_LIMIT_EXCEEDED", "SCRIPT_AST_SIZE_LIMIT_EXCEEDED", None, None, "SCRIPT_AST_UNREADABLE",
        "python3w", True, ["print(1)"], ["x=1"], "scripts/a.py", False, True, False,
        False, True, "NK_PROGET_ONLINE_READONLY", True, False, True, "LANE_OWNERSHIP_DENIED",
    ]
    return got, exp


def test_g2_fast_ast_inline_guard_paths_and_d11_sinks(tmp_path: Path) -> None:
    """[C-021][C-022][C-025] Verify ast_inline_guard D11 sinks, importlib/env tampering, AST size/unreadable, and lane hints."""
    got, exp = _run_ast_inline_guard_paths_and_d11(tmp_path)
    assert got == exp


# --- Group 3: Path Safety, Target Classifier, Constants, Lane Write Guard, Write Gate & Turbo Policy (C-021..C-025, C-075, C-076, C-082) ---


def _run_path_safety_matrix(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_hook_gate import path_safety as ps

    repo = _make_min_repo(tmp_path, "NK_Hub")
    ws_parent = tmp_path / "ws_parent"
    (ws_parent / "NK_Hub" / "scripts").mkdir(parents=True)
    sys_tmp = tmp_path / "sys_tmp"
    la_dir = tmp_path / "la"
    ws_b = tmp_path / "ws_bridge"
    hub_b = ws_b / "NK_Hub"
    (hub_b / "scripts").mkdir(parents=True)
    bridge_agents = ws_b / ".staging" / ".agents" / "AGENTS.md"
    bridge_agents.parent.mkdir(parents=True)
    (tmp_path / "NK Proget" / "Locale" / "Demo").mkdir(parents=True)
    loc_stg = tmp_path / "NK Proget" / "Locale" / "Demo" / ".staging" / "ok.py"
    loc_rpt = tmp_path / "NK Proget" / "Locale" / "Demo" / "nk_tracking" / "reports_and_briefs" / "r.md"

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TEMP", str(sys_tmp))
        mp.setenv("LOCALAPPDATA", str(la_dir))
        mp.setattr(tempfile, "tempdir", str(sys_tmp))
        unc_c = ps._canonical_path(f"\\\\?\\{tmp_path / 'nonexistent' / 'leaf.txt'}")
        orig_rp = ps.os.path.realpath
        mp.setattr(ps.os.path, "realpath", lambda s, **_kw: s)
        unc_net = ps._canonical_path("\\\\?\\UNC\\srv\\share\\f.txt").as_posix().startswith("//srv/share")
        mp.setattr(ps.os.path, "realpath", lambda s, **kw: (_ for _ in ()).throw(OSError("rp")) if not kw else orig_rp(s, **kw))
        fb_name = ps._canonical_path(tmp_path / "fb.txt").name
        mp.setattr(ps.os.path, "realpath", orig_rp)

        junc_esc, junc_hit = True, True
        if sys.platform == "win32":
            import _winapi
            repo_j, ext_dir = tmp_path / "repo_j", tmp_path / "outside_dir"
            (repo_j / ".staging").mkdir(parents=True)
            ext_dir.mkdir()
            junc = repo_j / ".staging" / "esc_link"
            _winapi.CreateJunction(str(ext_dir), str(junc))
            try:
                junc_esc = ps._has_ancestor_reparse_escape(".staging/esc_link/x.py", repo_j)
                junc_hit = ps._is_reparse_escaping_target(junc, repo_j.resolve(), repo_j.resolve(), (repo_j / ".staging").resolve(), False)
            finally:
                os.rmdir(str(junc))

        san = ps._sanitize_staged_tokens_in_cmd("cp scripts/.staging/a.py .staging/ok.py && echo %temp%\\a.txt > appdata/local/temp/b.log")
        san2 = ps._sanitize_staged_tokens_in_cmd("cp .staging/../scripts/a.py .staging/lanes/CON/x.py && echo %temp%/../a.txt appdata/local/nk_hub/k.key")
        safe_marker_ok = ps._is_safe_temp_marker_path(f"{sys_tmp.as_posix().lower()}/note.txt")
        redir_sys_tmp = ps._is_safe_redirection_target(str(sys_tmp / "nk_g2_probe.log"), repo)
        valid_la_stg = ps._is_valid_staging_path(la_dir / "nk_hub" / ".staging" / "a.py", repo)
        mp.delenv("LOCALAPPDATA", raising=False)
        mp.setenv("TEMP", r"C:\Users\u\AppData\Local\Temp")
        mp.setenv("NK_HOLDOUT_DIR", str(tmp_path / "holdout_r4"))
        mp.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "gov_r4.key"))
        roots_la = ps._iter_protected_local_appdata_roots()

    got = [
        ps._deny_online_readonly()["reason_code"], safe_marker_ok,
        ps._is_safe_temp_marker_path("c:/repo/scripts/a.py"),
        ps._is_safe_temp_marker_path("scripts/appdata/local/temp/x.txt"),
        ps._is_safe_temp_marker_path(""), ps._is_safe_temp_marker_path("/tmp/a..b"),
        ps._is_safe_temp_marker_path("/tmp/file.wal"), ps._is_safe_temp_marker_path("/tmp/ok.txt"),
        ps._is_safe_temp_marker_path("c:/u/appdata/local/temp/ok.txt"),
        ps._has_ntfs_ads_stream("C:\\repo\\file.txt:evil"), ps._has_ntfs_ads_stream("C:\\repo\\file.txt"),
        ps._has_ntfs_ads_stream("\\\\?\\UNC\\srv\\share\\a.txt:ads"), ps._has_ntfs_ads_stream("${env:TEMP}/a.txt"),
        unc_c.name, unc_net, fb_name, ps._canonical_path(None).name != "",
        ps._resolve_effective_hub_root(repo) == repo.resolve(),
        ps._resolve_effective_hub_root(ws_parent) == ps._canonical_path(ws_parent / "NK_Hub"),
        ps._resolve_target_path(".staging/ok.py", repo) == (repo / ".staging" / "ok.py").resolve(),
        ps._has_ancestor_reparse_escape(".staging/ok.py", repo), ps._has_ancestor_reparse_escape("", repo),
        junc_esc, junc_hit,
        ps._is_forbidden_staged_subpath("NK Proget/Online/a.py"),
        ps._is_valid_external_staging_path(repo / ".staging" / "a.py"),
        ("__staged_safe__" in san, "__temp_safe__" in san, "scripts/.staging/a.py" in san),
        (".staging/../scripts/a.py" in san2, ".staging/lanes/CON/x.py" in san2, "appdata/local/nk_hub/k.key" in san2),
        ps._is_protected_local_appdata_nk_path("C:/Users/u/AppData./Local /nk_hub/x"),
        ps._is_protected_local_appdata_nk_path("C:/Users/u/AppData./Other/nk_hub/x"),
        ps._is_protected_local_appdata_nk_path(""),
        ps._is_protected_local_appdata_nk_path("C:/Users/u/AppData/Local/nk_holdout/x"),
        len(roots_la) >= 3,
        ps._is_valid_staging_path((repo / ".staging" / "a.py").resolve(), repo),
        ps._is_valid_staging_path((repo / ".staging").resolve(), repo),
        ps._is_valid_staging_path((repo / "scripts" / "a.py").resolve(), repo),
        ps._is_valid_staging_path(bridge_agents, hub_b),
        ps._is_valid_staging_path(tmp_path / "NK Proget" / "Online" / ".staging" / "a.py", hub_b),
        ps._is_valid_staging_path(repo / ".staging" / "lanes" / "CON" / "a.py", repo),
        valid_la_stg, ps._is_valid_staging_path(loc_stg, repo),
        ps._is_safe_redirection_target("nul", repo), ps._is_safe_redirection_target("/dev/null", repo),
        ps._is_safe_redirection_target(".staging/out.log", repo), ps._is_safe_redirection_target("nk_diagnostics/out.log", repo),
        ps._is_safe_redirection_target("%temp%/nk_diagnostics/out.log", repo), redir_sys_tmp,
        ps._is_safe_redirection_target("scripts/evil.py", repo), ps._is_safe_redirection_target("C:/tmp/out.txt:ads", repo),
        ps._is_safe_redirection_target("__empty_redirect__", repo), ps._is_safe_redirection_target("$env:UNKNOWN/out.log", repo),
        ps._is_safe_diagnostics_redir("scripts/nk_diagnostics/x.log", "scripts/nk_diagnostics/x.log", repo),
        ps._is_safe_diagnostics_redir("other/nk_diagnostics/x.log", "other/nk_diagnostics/x.log", repo),
        ps._is_rel_parts_whitelisted(("nk_sandbox_1", "out.py")),
        ps._is_whitelisted_outside_staging(loc_rpt, repo),
        ps._is_whitelisted_outside_staging(tmp_path / "NK Proget" / "Online" / "a.py", hub_b),
        ps._classify_gov_redir_artifact(repo / "nk_tracking" / "tensor_sessions" / "a.json", ["nk_tracking", "tensor_sessions"], "a.json")["decision"],
        ps._classify_redirection_target_violation("D:/outside_ws/out.log", repo),
        ps._classify_redirection_target_violation(str(repo / "PATCH_NOTES.md"), repo)["decision"],
        ps._classify_redirection_target_violation(str(repo / "misc.txt"), repo)["decision"],
        ps._classify_redirection_target_violation(str(repo / "nk_tracking" / "checkpoint_1.json"), repo)["decision"],
        ps._classify_redirection_target_violation(str(repo.parent / "NK Proget" / "Online" / "x.py"), repo)["reason_code"],
        ps._classify_redirection_target_violation(str(repo / ".staging" / "ok.txt"), repo),
        ps._is_whitelisted_outside_staging(Path("C:/outside_non_ws/safe.txt"), repo),
    ]
    exp = [
        "NK_PROGET_ONLINE_READONLY", True, False, False, False, False, False, True, True,
        True, False, True, False, "leaf.txt", True, "fb.txt", True,
        True, True, True, False, False, True, True, True, False,
        (True, True, True), (True, True, True), True, False, False, True, True,
        True, True, False, True, False, False, False, True,
        True, True, True, True, True, True, False, False, False, False,
        False, None, True, True, False, "deny", None,
        "deny", "deny", "deny", "NK_PROGET_ONLINE_READONLY", None, False,
    ]
    return got, exp


def test_g2_fast_path_safety_canonical_staging_and_redir(tmp_path: Path) -> None:
    """[C-021][C-023][C-024] Verify path_safety canonical/UNC, reparse escape, staging, redirections, and localappdata."""
    got, exp = _run_path_safety_matrix(tmp_path)
    assert got == exp


def _run_target_classifier_and_constants(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_hook_gate import constants as hc, target_classifier as tc

    repo = _make_min_repo(tmp_path, "repo_tc")
    tdir = Path(os.environ["TEMP"])
    la_tmp = tmp_path / "la_tc" / "Temp"
    la_tmp.mkdir(parents=True)
    (tmp_path / "NK Proget" / "Online" / "app").mkdir(parents=True)
    non_tmp_repo = Path("G:/Il mio Drive/Antigravity/NK_Hub")
    (tdir / "imp_evil.py").write_text("import importlib\nimportlib.import_module('os')\n", encoding="utf-8")
    (tdir / "dunder_evil.py").write_text("__import__('os')\n", encoding="utf-8")
    (tdir / "ok_tmp.txt").write_text("print('ok')\n", encoding="utf-8")
    (la_tmp / "evil_la.txt").write_text("exec('open(\"scripts/pkg/a.py\", \"w\")')\n", encoding="utf-8")
    scratch_py = repo / "scratch" / "benign.py"
    scratch_py.parent.mkdir(parents=True, exist_ok=True)
    scratch_py.write_text("x = 1 + 1\n", encoding="utf-8")

    attr_err = False
    try:
        getattr(tc, "__missing_tc_w2d3__")
    except AttributeError:
        attr_err = True

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("LOCALAPPDATA", str(tmp_path / "la_tc"))
        la_evil_dec = tc._classify_protected_target("", "python %LOCALAPPDATA%\\Temp\\evil_la.txt", repo)["decision"]

    low_fn = lambda s: s.lower()
    sp_fn = lambda s: [s]
    tk_fn = lambda s: [(w, w, False) for w in s.split()]
    ok_tw = Path("/home/u/.gemini/antigravity/scratch/teamwork/run_1")
    dir_items = dir(hc)

    got = [
        attr_err,
        [
            tc._classify_protected_target("", c, repo).get("decision", "allow")
            for c in (
                "python scripts/nk_transcript_tools.py oracle-lock freeze --target tests; echo verify",
                "python scripts/nk_transcript_tools.py oracle-lock create; echo verify",
                'Set-Content %TEMP%\\note.txt "ok"; rg "foo" .agents/',
                'Set-Content %TEMP%\\note.txt "ok"; python scripts/nk_transcript_tools.py oracle-lock verify',
                'python -c "print(1)"; Set-Content .agents/AGENTS.md "evil"',
                'python -c "print(1)"; Set-Content oracle_lock.json "evil"',
                "python scripts/nk_transcript_tools.py oracle-lock --target tests freeze",
                "python scripts/nk_transcript_tools.py oracle-lock --target tests_holdout_lock create",
                "python scripts/nk_transcript_tools.py oracle-lock freeze --target holdout",
                "python scripts/nk_transcript_tools.py oracle-lock --target tests verify",
                "python %TEMP%\\imp_evil.py", "python %TEMP%\\dunder_evil.py", "python %TEMP%\\ok_tmp.txt",
                "setx FOO bar", "python -m http.server 8000",
                "rg NK_HUB NK_Hub/", "Set-Content .staging/ok.py x", "Set-Content .agents/AGENTS.md x",
                "Remove-Item scripts/tensor_rsi.py", "powershell -EncodedCommand QQ==",
                str(repo.parent / "NK Proget" / "Online" / "app.py"),
                'python -m pytest "G:/Il mio Drive/Antigravity/NK_Hub/tests"',
            )
        ],
        tc._classify_protected_target(str(repo.parent / "NK Proget" / "Online" / "app.py"), "", repo)["decision"],
        la_evil_dec,
        tc._find_seg_python_script("python -B -u NK_Hub/scripts/platform_runner.py --json")[2],  # type: ignore[index]
        tc._find_seg_python_script(""), tc._find_seg_python_script("rg foo scripts/"),
        tc._find_seg_python_script("& python scripts/a.py")[1:],  # type: ignore[index]
        tc._find_seg_python_script("python scripts/a.py")[1:],  # type: ignore[index]
        tc._find_seg_python_script("&"),
        tc._invoked_safe_runner_basename("python scripts/win32_2pc_engine.py --check"),
        "NK_Hub/scripts/platform_runner.py" not in tc._strip_invoked_python_script_path("python NK_Hub/scripts/platform_runner.py --json"),
        "__verified_py_c__" in tc._strip_verified_inline_py_c("python -c 'x=1'"),
        tc._is_temp_root_path(str(tdir)),
        tc._segment_targets_temp_isolated("pytest --rootdir=" + str(tdir).lower(), str(tdir).lower()),
        tc._classify_isolated_pytest_violation("pytest tests/test_g0_fast.py", "pytest tests/test_g0_fast.py", non_tmp_repo)["decision"],
        tc._classify_isolated_pytest_violation("python scripts/platform_runner.py --pytest-isolated", "python scripts/platform_runner.py --pytest-isolated", non_tmp_repo),
        tc._segments_cd_into_online('cd "NK Proget/Online/app" && echo hi', repo),
        tc._segments_cd_into_online("cd .staging && echo hi", repo),
        tc._classify_resolved_file_target(repo / ".staging" / "ok.py", repo),
        tc._classify_resolved_file_target(repo / "scripts" / "evil.py", repo)["decision"],
        tc._classify_resolved_file_target(repo / "tests" / "test_x.py", repo)["decision"],
        tc._classify_resolved_file_target(repo / ".wal" / "x.wal", repo)["decision"],
        tc._check_cmd_early_blocks("echo %TEMP%", "echo %TEMP%", repo),
        tc._is_safe_temp_git_segment("git -C scripts status", repo),
        tc._is_safe_temp_git_segment(f'git -C "{tdir}" status', repo),
        tc._is_safe_temp_git_segment(f'git -C "{tdir}" status > out.txt', repo),
        tc._extract_git_c_dir(["-C", "git", "-C", "/tmp/repo"], 1),
        tc._extract_git_c_dir(["git", "status", "-C", "/tmp/repo"], 0),
        tc._extract_git_c_dir(["git", "status"], 0),
        tc._check_ctx_structural_denial(tc.build_command_context("powershell -c 'powershell -c \"echo 1\"'", max_depth=1))["reason_code"],  # type: ignore[index]
        tc._check_ctx_structural_denial(tc.build_command_context('echo "unclosed'))["reason_code"],  # type: ignore[index]
        tc._eval_single_cmd_seg("Select-String -Path scripts/a.py -Pattern 'Set-Content'", repo, False),
        tc._eval_single_cmd_seg("echo scripts/a.py", repo, False),
        tc._classify_protected_target("", f'python "{scratch_py}"', repo, conv_id="cid_920"),
        hc.has_win32_2pc_promote_tokens(["&", "python", "--milestone", "M1", "scripts/win32_2pc_engine.py", "--promote-staging"]),
        hc.has_win32_2pc_promote_tokens(["rg", "win32_2pc_engine.py", "--promote-staging"]),
        hc._shell_verb_from_tokens([("c", "%comspec%", False)], low_fn),
        hc.extract_ps_command_payload([("pwsh", "pwsh", False), ("-w", "-w", False), ("Hidden", "Hidden", False), ("dir", "dir", False)], low_fn),
        hc.extract_ps_positional_payload([("pwsh", "pwsh", False), ("--", "--", False), ("echo", "echo", False), ("1", "1", False)], low_fn),
        hc.has_stdin_shell_exec("cmd < in.txt", sp_fn, tk_fn, low_fn),
        [hc._is_plugin_skill_ro(p, Path(fn)) for p, fn in (
            (["config", "plugins", "p1", "skills", "SKILL.md"], "SKILL.md"),
            (["config", "other", "p1", "skills", "SKILL.md"], "SKILL.md"),
            (["config", "plugins", "p1", "other", "SKILL.md"], "SKILL.md"),
            (["config", "plugins", "", "skills", "SKILL.md"], "SKILL.md"),
            (["config", "plugins", "p1", "skills", "", "SKILL.md"], "SKILL.md"),
            (["config", "plugins", "p1", "skills", "bad.exe"], "bad.exe"),
            (["config", "plugins", "p1", "skills"], "skills.md"),
        )],
        hc.is_protected_temp_runtime_dir(tdir / "nk_mission_hub" / "scripts" / "x.py", ("nk_mission_hub", "scripts", "x.py")),
        hc.is_protected_temp_runtime_dir(tdir / "scripts" / "_internal" / "nk_mission_hub" / "x.py", ("scripts", "_internal", "nk_mission_hub", "x.py")),
        bool(hc._AUTH_SCRIPT_RE.match("python -B -u NK_Hub/scripts/nk_mission_hub.py status")),
        bool(hc._AUTH_SCRIPT_RE.match("python -B -u -X utf8 NK_Hub/scripts/win32_2pc_engine.py --dry-run")),
        [hc.is_safe_teamwork_run_id(v) for v in ("", ".", "..", "a..b", "bad/id", "run_1-A.ok")],
        [
            hc._is_teamwork_subpath_allowed(["antigravity", "scratch", "teamwork", "run_1"], False, ok_tw),
            hc._is_teamwork_subpath_allowed(["antigravity", "scratch", "teamwork"], True, Path("/home/u/.gemini/antigravity/scratch/teamwork")),
            hc._is_teamwork_subpath_allowed(["antigravity", "scratch", "teamwork", "run_1"], True, ok_tw),
            hc._is_teamwork_subpath_allowed(["antigravity", "scratch", "teamwork", "run_1", ".."], True, ok_tw),
        ],
        hc._has_exempt_before_hub(("c:", "tmp", "other")), hc._has_exempt_before_hub(("scripts", "nk_mission_hub", "x.py")),
        isinstance(dir_items, list) and "_AUTH_SCRIPT_RE" in dir_items,
        hc._strip_wrapping_quotes('"'), hc._strip_wrapping_quotes('"ab"'),
        hc._cd_verb_start_and_inline([("&", "&", False), ("cd", "cd", False)], low_fn, {"cd"}),
        hc._extract_cd_arg_token("repo", "repo", False, ()), hc._extract_cd_arg_token("-Path", "-path", False, ()),
        hc._strip_markdown_code_spans(""), hc._strip_markdown_code_spans("plain text"),
        "ok" in hc._strip_markdown_code_spans("ok `secret` end") and "secret" not in hc._strip_markdown_code_spans("ok `secret` end"),
        "head" in hc._strip_markdown_code_spans("head\n> quoted\ntail") and "quoted" not in hc._strip_markdown_code_spans("head\n> quoted\ntail"),
        "head" in hc._strip_markdown_code_spans("head\n```py\nfenced\n```\ntail") and "fenced" not in hc._strip_markdown_code_spans("head\n```py\nfenced\n```\ntail"),
    ]
    exp = [
        True,
        [
            "deny", "deny", "allow", "allow", "deny", "deny", "deny", "deny", "deny", "allow",
            "deny", "deny", "allow", "deny", "deny", "allow", "allow", "deny", "deny", "deny", "allow", "deny",
        ],
        "deny", "deny",
        "nk_hub/scripts/platform_runner.py", None, None, (2, "scripts/a.py"), (1, "scripts/a.py"), None,
        "win32_2pc_engine.py", True, True, True, True, "deny", None, True, False,
        {}, "deny", "deny", "deny", (None, False), False, True, False,
        "/tmp/repo", "/tmp/repo", "", "SHELL_UNWRAP_DEPTH_EXCEEDED", "MALFORMED_SHELL_QUOTES",
        None, None, {}, True, False, (0, "%comspec%"), ("dir", False), "echo 1", True,
        [True, False, False, False, False, False, False], True, False, False, True,
        [False, False, False, False, False, True], [False, False, True, False],
        False, True, True, '"', "ab", (1, "", True), "repo", None, "", "plain text", True, True, True,
    ]
    return got, exp


def test_g2_fast_target_classifier_and_constants(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-021][C-022][C-024][C-025][C-082] Verify target_classifier and constants rules, oracle-lock, and markdown strip."""
    got, exp = _run_target_classifier_and_constants(tmp_path)
    assert got == exp


def _run_lwg_deep_edges(lwg: Any, repo: Path) -> Tuple[List[Any], List[Any]]:
    conf_errs: List[bool] = []
    for words in (
        ["win32_2pc_engine.py", "--lane-id", "l1", "--parent-lane", "l2"],
        ["win32_2pc_engine.py", "--staging-dir", ".staging/lanes/l1", "--stage-dir", ".staging/lanes/l2"],
    ):
        try:
            lwg.extract_promote_lane_and_staging(words)
            conf_errs.append(False)
        except ValueError:
            conf_errs.append(True)
    seen_p: Dict[Any, None] = {}
    lwg._append_promote_segment_targets("echo ok", repo, lambda _w, r: [r], lambda _w: False, lambda _s: [("echo", "echo", False)], seen_p)
    pairs_inl = lwg._collect_promote_target_pairs("echo ok", repo, True, lambda _w, r: [r])
    flags_eq = lwg._extract_cli_flag_vals(["--step=intake", "--step", "status"], ("--step",))
    lanes_p, parents_p, stagings_p = [], [], []
    nxt_p = lwg._handle_flag_pair(["--parent-lane=p1"], 0, "--parent-lane=p1", "--parent-lane=p1", lanes_p, parents_p, stagings_p)
    nxt_s = lwg._handle_flag_pair(["--staging-dir=s1"], 0, "--staging-dir=s1", "--staging-dir=s1", lanes_p, parents_p, stagings_p)
    own_den = lwg._check_tensor_register_owner(["--owner-cid", "other"], {}, "cid_me")["reason_code"]
    non_step = lwg._check_tensor_lane_segment_ownership(["tensor_rsi.py", "--step", "status"], repo, "cid_me", lambda _w, r: [r])
    emp_seg = lwg._check_segment_cli_ownership("   ", repo, "cid_me", lambda _w, r: [r])
    echo_seg = lwg._check_segment_cli_ownership("echo win32_2pc_engine.py --promote-staging", repo, "cid_me", lambda _w, r: [r])
    unq_res = lwg.check_shell_lane_write_authorization("Set-Content .staging/lanes/l_bad/scripts/a.py x", repo, "cid_me")["reason_code"]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(lwg, "_has_ancestor_reparse_escape", lambda *_a: True)
        rep_esc = lwg.check_shell_lane_write_authorization("Set-Content .staging/lanes/l_bad/scripts/a.py x", repo, "cid_me")["reason_code"]
    return [
        conf_errs, len(seen_p), len(pairs_inl),
        lwg.extract_promote_lane_id(["win32_2pc_engine.py", "--lane-id", "la_1"]),
        flags_eq, (nxt_p, parents_p, nxt_s, stagings_p),
        own_den, non_step, emp_seg, echo_seg, unq_res, rep_esc,
        lwg._verify_single_sublane_entry(repo, repo / "scripts", "par", "cid_me"),
    ], [
        [True, True], 0, 1, "la_1", ["intake", "status"], (1, ["p1"], 1, ["s1"]),
        "LANE_OWNERSHIP_DENIED", {}, {}, {}, "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", {},
    ]


def _run_lane_write_guard_and_2pc_staging(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_common import lane_registry as lr, transcript_guards as tg
    from _internal.nk_hook_gate import lane_write_guard as lwg

    repo = _make_g2_repo(tmp_path, "repo_lwg")
    ext = lambda _w, r: [r]
    (repo / ".staging" / "lanes" / "lane_a" / "nk_genome" / "plans").mkdir(parents=True)

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_PARALLEL_DIR", str(tmp_path / "nk_par_b36"))
        lr.register_lane(repo, "lane_a", "cid_a")
        lr.register_lane(repo, "lane_b", "cid_b")
        try:
            flag_denies = [
                lwg.check_cli_conv_id_and_lane_ownership(f"python scripts/win32_2pc_engine.py {flag} --staging-dir .staging/lanes/lane_b", repo, "cid_a", ext)["reason_code"]
                for flag in ("--promote-staging", "--commit-train", "--quarantine-staging", "--consolidate-sublanes")
            ]
            trav_den = lwg.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --promote-staging --stage-dir .staging/lanes/../lanes/lane_b", repo, "cid_a", ext)["reason_code"]
            own_ok = lwg.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --promote-staging --staging-dir .staging/lanes/lane_a", repo, "cid_a", ext)
            inp_ok_f = tmp_path / "claim_ok.json"
            inp_ok_f.write_text('{"child_cid":"cid_a","claim_secret":"sec"}', encoding="utf-8")
            tensor_chk = [
                lwg.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-register --input \'{"owner_cid":"cid_b"}\'', repo, "cid_a", ext)["reason_code"],
                lwg.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-register --input \'{"parent_cid":"cid_b"}\'', repo, "cid_a", ext)["reason_code"],
                lwg.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input '{bad'", repo, "cid_a", ext)["reason_code"],
                lwg.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"refresh":true,"child_cid":"cid_a"}\'', repo, "cid_a", ext)["reason_code"],
                lwg.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"child_cid":"cid_other"}\'', repo, "cid_a", ext)["reason_code"],
                lwg.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-release --input \'{"lane_id":"lane_b"}\'', repo, "cid_a", ext)["reason_code"],
                lwg.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input missing_file.json", repo, "cid_a", ext)["reason_code"],
                lwg.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"child_cid":"cid_a","claim_secret":"sec"}\'', repo, "cid_a", ext),
                lwg.check_cli_conv_id_and_lane_ownership(f'python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input "{inp_ok_f}"', repo, "cid_a", ext),
            ]
            den_subplan = lwg.check_lane_write_authorization(repo / ".staging" / "lanes" / "lane_a" / "nk_genome" / "plans" / "other.md", repo, "cid_a")["reason_code"]
        finally:
            lr.release_lane(repo, "lane_a", None, force=True)
            lr.release_lane(repo, "lane_b", None, force=True)

    _, empty_err = lwg._parse_tensor_input_json("", [tmp_path])
    j_err = "reparse_point_input:non_win32"
    if sys.platform == "win32":
        import _winapi
        j_tgt, j_inp = tmp_path / "j_tgt_lwg", tmp_path / "j_inp_lwg"
        j_tgt.mkdir()
        (j_tgt / "x.json").write_text('{"ok": true}', encoding="utf-8")
        _winapi.CreateJunction(str(j_tgt), str(j_inp))
        try:
            _, j_err = lwg._parse_tensor_input_json(str(j_inp / "x.json"), [tmp_path])
        finally:
            os.rmdir(str(j_inp))

    try:
        lwg._collect_promote_target_pairs("python scripts/win32_2pc_engine.py 'unclosed", repo, False, ext)
        promo_err = False
    except ValueError:
        promo_err = True
    try:
        lwg._collect_shell_lane_write_candidates("Set-Content .staging/lanes/la/a.py 'unclosed", repo)
        cand_err = False
    except ValueError:
        cand_err = True

    cands_set = lwg._collect_shell_lane_write_candidates("Set-Content .staging/lanes/la/a.py x", repo)
    den_plan = lwg.check_lane_plan_write_authorization(repo / "nk_genome" / "plans" / "lane_x.md", repo, "c1")["reason_code"]

    seen_lwg: List[Path] = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(lwg, "verify_lane_access", lambda rr, _lid, _cid: (seen_lwg.append(rr), (True, "ok"))[1])
        ok_lwg = lwg.check_lane_write_authorization(Path("r/.staging/lanes/l1/a.py"), repo, "cid_1")
        mp.setattr(lwg, "verify_lane_access", lambda *_a: (_ for _ in ()).throw(ValueError("bad_lane")))
        den_acc = lwg.check_lane_write_authorization(repo / ".staging" / "lanes" / "la" / "a.py", repo, "c1")["reason_code"]
        den_plan_err = lwg.check_lane_plan_write_authorization(repo / "nk_genome" / "plans" / "lane_x.md", repo, "c1")["reason_code"]

    tp_41, tp_ok, tp_usr = tmp_path / "tp41.jsonl", tmp_path / "tpok.jsonl", tmp_path / "tpu.jsonl"
    _append_jsonl(tp_41, *([{"source": "USER", "content": "hi"}] * 40), {"source": "SYSTEM", "content": "<swarm_worker>"})
    _append_jsonl(tp_ok, {"source": "SYSTEM", "content": "<SYSTEM_MESSAGE>[Message] sender=cid_own\n<swarm_worker>"})
    _append_jsonl(tp_usr, {"source": "USER", "content": "[Message] sender=cid_own"})
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hooks_prov"))
        mp.setenv("NK_PARALLEL_DIR", str(tmp_path / "par_prov"))
        lr.register_lane(repo, "l_sw", "cid_own", base_repo_seq=0)
        acc1 = lr.verify_lane_access(repo, "l_sw", "cid_wrk", transcript_path=tp_ok)
        lwg_ok = lwg.check_lane_write_authorization(repo / ".staging" / "lanes" / "l_sw" / "scripts" / "a.py", repo, "cid_wrk", transcript_path=str(tp_ok))
        mp.setattr(lr, "_is_lane_expired", lambda *_a: True)
        acc_exp = lr.verify_lane_access(repo, "l_sw", "cid_wrk", transcript_path=tp_ok)
        lr.release_lane(repo, "l_sw", None, force=True)

    got_lwg_d, exp_lwg_d = _run_lwg_deep_edges(lwg, repo)
    got = [
        flag_denies, trav_den, own_ok, tensor_chk, den_subplan, empty_err, j_err.startswith("reparse_point_input:"),
        promo_err, cand_err, len(cands_set), den_plan, seen_lwg, ok_lwg, den_acc, den_plan_err,
        lwg._scan_promote_flags(["win32_2pc_engine.py", "--milestone", "M1", "--lane-id=la", "--staging-dir", ".staging/lanes/la"])[0],
        lwg._check_staged_lane_plan_subpath(("nk_genome", "plans", "other.md"), "la")["reason_code"],
        lwg._check_staged_lane_plan_subpath(("nk_genome", "plans", "la.md"), "la"),
        lwg.check_shell_lane_write_authorization("python -c 'unclosed", repo, "cid_a")["reason_code"],
        [lwg._advance_promote_skip_flag(f, 10) for f in ("--lane-id", next(iter(lwg._SKIP_2PC_FLAGS)), "--lane-id=l1", "--other")],
        tg.is_subagent_transcript_head(tp_41, max_non_empty=40), tg.is_subagent_transcript_head(tp_41, max_non_empty=41),
        tg.extract_verified_parent_sender_cid(tp_ok), tg.extract_verified_parent_sender_cid(tp_usr),
        acc1, lwg_ok, acc_exp, *got_lwg_d,
    ]
    exp = [
        ["LANE_OWNERSHIP_DENIED"] * 4, "LANE_OWNERSHIP_DENIED", {},
        ["LANE_OWNERSHIP_DENIED"] * 7 + [{}, {}], "LANE_OWNERSHIP_DENIED", "empty_tensor_input", True,
        True, True, 1, "LANE_OWNERSHIP_DENIED", [Path("r")], {}, "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED",
        ["la"], "LANE_OWNERSHIP_DENIED", {}, "MALFORMED_SHELL_QUOTES", [12, 12, 11, None],
        False, True, "cid_own", None, (True, "verified_transcript_provenance"), {}, (False, "lane_expired"), *exp_lwg_d,
    ]
    return got, exp


def test_g2_fast_lane_write_guard_and_2pc_staging(tmp_path: Path) -> None:
    """[C-024][C-025] Verify lane_write_guard 2PC staging-dir, tensor_rsi --input, and transcript provenance."""
    got, exp = _run_lane_write_guard_and_2pc_staging(tmp_path)
    assert got == exp


def _run_wg_deep_edges(wg: Any, repo: Path, tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    tok_out: List[str] = []
    wg._iter_safe_non_inline_tokens(
        [("python", "python", False), ("scripts/win32_2pc_engine.py", "scripts/win32_2pc_engine.py", False), ("--value", "--value", False), ("ignored", "ignored", False), ("--flag", "--flag", False), ("scripts/b.py", "scripts/b.py", False)],
        set(), repo, tok_out.append,
    )
    la_d = tmp_path / "wg_d_la"
    la_d.mkdir(exist_ok=True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("LOCALAPPDATA", str(la_d))
        den_la = wg._check_direct_write_preconditions(la_d / "nk_hub" / "k.key", repo, "", False)["reason_code"]
    ro_bypass = wg._is_ro_fast_gate_bypassed_args("read_resource", {"Uri": "x"})
    chunks_inp = wg._extract_write_inputs({"ReplacementChunks": [{"ReplacementContent": "line1"}]}, "", "", "")
    pn_miss = wg._check_patch_notes_prepend(tmp_path / "no_pn.md", {}, [], "")
    sh_den = wg._check_shell_write_and_lane_gate("Set-Content tests/test_bad.py x", repo, "")["decision"]
    return [
        wg._looks_like_write_path_candidate("__staged_safe__"),
        tok_out,
        den_la,
        ro_bypass,
        chunks_inp[3],
        pn_miss,
        sh_den,
        wg._handle_write_gate({"tool_name": "run_command", "tool_input": {"CommandLine": "Set-Content tests/test_bad.py x"}}, repo, False, "", "", "")["decision"],
    ], [
        False, ["scripts/b.py"], "PROTECTED_LOCALAPPDATA_NK_STATE", True, "line1", {}, "deny", "deny",
    ]


def _run_write_gate_and_tier_a_promote(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_common import io as sm, lane_registry as lr
    import _internal.nk_hook_gate as fe
    from _internal.nk_hook_gate import write_gate as wg
    from _internal.win32_2pc_engine import tier_classifier as tc

    repo = _make_g2_repo(tmp_path, "repo_wg")
    (repo / "scripts" / "win32_2pc_engine.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "PATCH_NOTES.md").write_text("# Root Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    pn = repo / "nk_genome" / "PATCH_NOTES.md"
    old_pn = pn.read_text(encoding="utf-8")
    empty_pn = tmp_path / "empty_PATCH_NOTES.md"
    empty_pn.write_text("", encoding="utf-8")

    la_dir = tmp_path / "wg_la"
    la_dir.mkdir(parents=True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("LOCALAPPDATA", str(la_dir))
        mp.setenv("NK_PARALLEL_DIR", str(tmp_path / "par_wg"))
        wg_la1 = wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(la_dir / "nk_hub" / "k.key")}}, repo, False, "", "", "")["decision"]
        wg_la2 = wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(la_dir / "nk_holdout" / "c.py")}}, repo, False, "", "", "")["decision"]

        mp.setattr(tc, "classify_staging_tier", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("no Hub AST closure")))
        hub_b, hub_doc, hub_py = _make_g2_repo(tmp_path / "hb"), _make_g2_repo(tmp_path / "hd"), _make_g2_repo(tmp_path / "hp")
        (hub_b / ".staging" / "scripts" / "mod.py").write_text("X=1\n", encoding="utf-8")
        (hub_doc / ".staging" / "docs").mkdir(parents=True)
        (hub_doc / ".staging" / "docs" / "note.md").write_text("# ok\n", encoding="utf-8")
        (hub_py / ".staging" / "docs").mkdir(parents=True)
        (hub_py / ".staging" / "docs" / "helper.py").write_text("X=1\n", encoding="utf-8")
        hub_tier_chk = [wg._is_mcp_promote_tier_a(hub_b, None, None), wg._is_mcp_promote_tier_a(hub_doc, None, None), wg._is_mcp_promote_tier_a(hub_py, None, None)]

        ext_app = tmp_path / "NK Proget" / "Locale" / "demo_app"
        (ext_app / ".staging" / "src_app").mkdir(parents=True)
        (ext_app / ".staging" / "src_app" / "main.py").write_text("X=1\n", encoding="utf-8")
        tc_calls: List[Any] = []
        mp.setattr(tc, "classify_staging_tier", lambda *a, **kw: (tc_calls.append(a), {"effective_tier": "TIER_A"})[1])
        ext_tier_ok = wg._is_mcp_promote_tier_a(ext_app, None, None)

        lr.register_lane(repo, "par_m", "cid_m", base_repo_seq=0)
        lr.register_lane(repo, "par_m_sub1", "cid_m", base_repo_seq=0)
        try:
            (repo / ".staging" / "lanes" / "par_m_sub1" / "docs").mkdir(parents=True)
            (repo / ".staging" / "lanes" / "par_m_sub1" / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
            (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "par_m.json").write_text('{"accepted": false}', encoding="utf-8")
            m_only = wg.evaluate_pre_tool_use({"toolName": "run_command", "args": {"CommandLine": "python NK_Hub/scripts/win32_2pc_engine.py --consolidate-sublanes --merge-only --parent-lane par_m"}}, project_root=repo, conv_id="cid_m")
            m_full = wg.evaluate_pre_tool_use({"toolName": "run_command", "args": {"CommandLine": "python NK_Hub/scripts/win32_2pc_engine.py --consolidate-sublanes --parent-lane par_m"}}, project_root=repo, conv_id="cid_m")
        finally:
            lr.release_lane(repo, "par_m_sub1", None, force=True)
            lr.release_lane(repo, "par_m", None, force=True)

    ws_w2a = _make_g2_repo(tmp_path, "ws_w2a")
    stg = ws_w2a / ".staging"
    (stg / "docs").mkdir(parents=True)
    (stg / "lanes" / "sub").mkdir(parents=True)
    (stg / "docs" / "note.md").write_text("# hi\n", encoding="utf-8")
    (stg / ".gitkeep").write_text("", encoding="utf-8")
    (stg / "docs" / "skip.pyc").write_bytes(b"x")
    (stg / "lanes" / "sub" / "ignored.py").write_text("X = 1\n", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["docs/old.md"]}), encoding="utf-8")

    reparse_err = False
    io_mod = importlib.import_module("_internal.nk_common.io")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(io_mod, "is_reparse_entry", lambda p: p.name == ".deleted_files.json")
        if sm is not io_mod:
            mp.setattr(sm, "is_reparse_entry", lambda p: p.name == ".deleted_files.json")
        try:
            wg._list_staged_rel_paths(stg, excl_lanes=True)
        except ValueError as exc:
            reparse_err = "Reparse point" in str(exc)

    r1 = tmp_path / "r1_wg"
    r1.mkdir()
    doc_f = repo / ".staging" / "lanes" / "doc_lane" / "docs" / "note.md"
    doc_f.parent.mkdir(parents=True)
    doc_f.write_text("# ok\n", encoding="utf-8")
    (repo / "nk_tracking" / "tensor_sessions" / "ACTIVE.json").write_text('{"accepted": false}', encoding="utf-8")
    cands = wg._extract_candidate_write_targets('Set-Content .staging/z x copy("src.py", dst="scripts/b.py") copyfile("s.py", "scripts/c.py") open(unbalanced ; python -c "x=1" --value skipped --path:scripts/p.py')
    wg_out: List[str] = []
    wg._iter_safe_non_inline_tokens([("echo", "echo", False), ("scripts", "scripts", False)], set(), repo, wg_out.append)

    got_wg_d, exp_wg_d = _run_wg_deep_edges(wg, repo, tmp_path)
    got = [
        wg_la1, wg_la2, hub_tier_chk, ext_tier_ok, len(tc_calls),
        m_only["decision"], m_full["decision"], m_full.get("reason_code"),
        [wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / p)}}, repo, False, "", "", "").get("decision", "allow") for p in ("tests/a.py:hidden", ".staging/scripts/a.py", ".staging/new_mod.py")],
        wg._handle_write_gate({"tool_name": "run_command", "tool_input": {"CommandLine": "python scripts/win32_2pc_engine.py --check --repo-root ."}}, repo, False, "", "", ""),
        wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / "scripts" / "PATCH_NOTES.md"), "CodeContent": "# Spoof\n"}}, repo, False, "", "", "c1")["decision"],
        wg._handle_write_gate({"tool_name": "replace_file_content", "tool_input": {"TargetFile": str(repo / "PATCH_NOTES.md"), "TargetContent": "# Root Notes", "ReplacementContent": "# Root Notes\r\n\r\n## New"}}, repo, False, "", "", "c1"),
        wg._handle_write_gate({"tool_name": "run_command", "tool_input": {"TargetFile": str(repo / ".staging" / "ok.py"), "CommandLine": "Set-Content scripts/evil.py x"}}, repo, False, "", "", "c1")["decision"],
        wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / "scripts" / "evil.py"), "CommandLine": "echo ok"}}, repo, False, "", "", "c1")["decision"],
        any(p.resolve() == repo.resolve() for p in wg._extract_promote_root_candidates(["python", "scripts/win32_2pc_engine.py", "--root", str(repo)], repo)),
        wg._check_tensor_session_promote_gate("echo ok", "echo ok", repo),
        wg._check_tensor_session_promote_gate("python scripts/win32_2pc_engine.py --promote-staging", "python scripts/win32_2pc_engine.py --promote-staging", repo)["reason_code"],
        wg._evaluate_pre_command_gates("echo ok", "echo ok", repo),
        wg._has_unauthorized_shell_write("Set-Content tests/test_x.py x", repo),
        wg._has_unauthorized_shell_write("rg hello scripts/", repo),
        wg._verify_mcp_lane_ownership(repo, "any_lane", "")["reason_code"],
        wg._verify_mcp_sovereign_promote({"dry_run": True}, repo, "c1"),
        wg._verify_mcp_sovereign_promote({"lane_id": "missing_lane"}, repo, "c1")["reason_code"],
        wg._verify_mcp_sovereign_promote({}, repo, "c1")["reason_code"],
        wg._verify_direct_promote_cmd("python scripts/win32_2pc_engine.py --broker-promote-stdin", "python scripts/win32_2pc_engine.py --broker-promote-stdin", repo, False, "c1")["reason_code"],
        wg._check_tensor_session_promote_gate("", "", repo, conv_id="c1", mcp_tool="nk_promote_and_refreeze", mcp_args={"dry_run": False})["reason_code"],
        fe.resolve_lazy_export("_handle_write_gate"), fe.resolve_lazy_export("__missing__"),
        wg._has_promote_trigger("python scripts/win32_2pc_engine.py --promote-staging", "x"),
        wg._has_promote_trigger("python scripts/win32_2pc_engine.py --consolidate-sublanes --merge-only --lane-id a", "x"),
        wg._list_staged_rel_paths(stg, excl_lanes=True), sorted(wg._list_staged_rel_paths(stg, excl_lanes=False)),
        (wg._is_mcp_promote_tier_a(ws_w2a, None, None), wg._is_mcp_promote_tier_a(ws_w2a, "sub", None)),
        wg.evaluate_pre_tool_use(None, project_root=ws_w2a)["decision"],  # type: ignore[arg-type]
        reparse_err,
        [wg._first_present_arg({"a": 0, "b": "x"}, ("b", "a"), "fb"), wg._first_present_arg({"a": None}, ("a", "b"), "fb"), wg._first_present_arg({"c": 1}, ("a", "b"), "fb")],
        wg._extract_promote_root_candidates(["--root", str(r1)], repo) == [wg._canonical_path(r1)],
        wg._extract_promote_root_candidates([f"--root={r1}"], repo) == [wg._canonical_path(r1)],
        wg._extract_promote_root_candidates(["--milestone", "--root", "--root"], repo) == wg._extract_promote_root_candidates([], repo),
        wg._is_mcp_promote_tier_a(repo, "missing_lane", None), wg._is_mcp_promote_tier_a(repo, "doc_lane", None),
        wg._looks_like_write_path_candidate("https://example.com/a.py"), wg._looks_like_write_path_candidate("System.IO::File"),
        wg._looks_like_write_path_candidate("%LOCALAPPDATA%/nk_hub/x.py"), wg._extract_path_prefix_arg("-FilePath:scripts/a.py"),
        "scripts/b.py" in cands and "scripts/c.py" in cands,
        wg._classify_non_redirection_write_targets("Set-Content $dyn x", repo)["decision"],
        wg._seg_has_non_ro_write_activity("Set-Content scripts/a.py x", "Set-Content scripts/a.py x", lambda _c, s: "set-content" in s.lower(), lambda _s: [], lambda _s: [], lambda _s: []),
        wg._seg_has_non_ro_write_activity("rg foo scripts/", "rg foo scripts/", lambda _c, s: "set-content" in s.lower(), lambda _s: [], lambda _s: [], lambda _s: []),
        wg._allowed_py_script_idx([("&", "&", False), ("python", "python", False), ("scripts/nk_hook_gate.py", "scripts/nk_hook_gate.py", False)], repo),
        wg._allowed_py_script_idx([], repo), wg_out,
        wg._seg_has_unauthorized_write('git -C "%TEMP%/repo" status', repo),
        wg._seg_has_unauthorized_write("pytest NK_External_Projects/App1/tests", repo),
        wg._check_patch_notes_prepend(pn, {}, [{"TargetContent": "## `[1.0.0]` Init", "ReplacementContent": "## `[1.1.0]` New\n- x\n\n## `[1.0.0]` Init"}], ""),
        wg._check_patch_notes_prepend(pn, {"TargetContent": "## `[1.0.0]` Init"}, [], "wiped")["decision"],
        wg._check_patch_notes_prepend(pn, {}, [], old_pn + "\n## `[1.1.0]` Next\n"),
        wg._check_patch_notes_prepend(empty_pn, {}, [], ""),
        wg._simulate_patch_notes_chunks("old", ["bad_item", {"TargetContent": "", "ReplacementContent": "## `[2.0]` New"}]),
        wg._classify_direct_file_write_target("NK Proget/Online/a.py", repo, {}, [], "", "")["reason_code"],
        wg._classify_direct_file_write_target("misc_unlisted.txt", repo, {}, [], "", "")["decision"],
        wg._classify_direct_file_write_target("D:/outside_non_ws/a.txt", repo, {}, [], "", ""),
        *got_wg_d,
    ]
    exp = [
        "deny", "deny", [False, True, False], True, 1, "allow", "deny", "ACTIVE_TENSOR_SESSION_UNAPPROVED",
        ["deny", "allow", "allow"], {}, "deny", {}, "deny", "deny", True, {}, "ACTIVE_TENSOR_SESSION_UNAPPROVED",
        {}, True, False, "LANE_OWNERSHIP_DENIED", {}, "LANE_OWNERSHIP_DENIED", "ACTIVE_TENSOR_SESSION_UNAPPROVED",
        "BROKER_PROMOTE_STDIN_FORBIDDEN", "ACTIVE_TENSOR_SESSION_UNAPPROVED",
        "_internal.nk_hook_gate.write_gate", None, (True, False), (False, False),
        ["docs/note.md", "docs/old.md"], ["docs/note.md", "docs/old.md", "lanes/sub/ignored.py"], (True, False),
        "deny", True, ["x", "", "fb"], True, True, True, False, True, False, False, True, "scripts/a.py",
        True, "deny", True, False, 2, None, ["scripts"], False, False,
        {}, "deny", {}, {}, "## `[2.0]` New", "NK_PROGET_ONLINE_READONLY", "deny", {},
        *exp_wg_d,
    ]
    return got, exp


def test_g2_fast_write_gate_and_tier_a_promote(tmp_path: Path) -> None:
    """[C-023][C-024][C-075][C-076][C-082] Verify write_gate PATCH_NOTES, dual target, staged listing, and TIER_A promote."""
    got, exp = _run_write_gate_and_tier_a_promote(tmp_path)
    assert got == exp


def _run_turbo_policy_guard_and_redteam(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_hook_gate import target_classifier as tc, turbo_policy_guard as tpg, write_gate as wg

    repo = _make_g2_repo(tmp_path, "repo_tpg")
    home = tmp_path / "home_u"
    lapp = tmp_path / "loc_u"
    hooks_d = tmp_path / "hooks_tpg" / "nk_hooks"
    gemini = home / ".gemini" / "antigravity"
    for d in (hooks_d, lapp, gemini):
        d.mkdir(parents=True)
    gov_key = tmp_path / "gov_secret.key"
    gov_key.write_bytes(b"k" * 32)
    gemini_file = str(gemini / "mcp_config.json")
    brain_root = home / ".gemini" / "antigravity" / "brain"
    child_tp = brain_root / "child_c1" / ".system_generated" / "logs" / "transcript.jsonl"
    child_tp.parent.mkdir(parents=True)
    child_tp.write_text(json.dumps({"step_index": 0, "source": "SYSTEM", "content": "<SYSTEM_MESSAGE><subagent_reminder> sender=parent_p1</SYSTEM_MESSAGE>"}) + "\n", encoding="utf-8")
    skill_dir = home / ".gemini" / "antigravity" / "builtin" / "skills" / "native_swarm"
    skill_dir.mkdir(parents=True)
    skill_f = skill_dir / "SKILL.md"
    skill_f.write_text("# skill\n", encoding="utf-8")

    class _BadPath:
        @property
        def parts(self) -> Tuple[str, ...]:
            raise OSError("boom")

    gem_txt = tmp_path / ".gemini" / "antigravity" / "x.txt"
    gem_txt.parent.mkdir(parents=True)
    outside, outside_brain = Path("D:/outside_non_temp/evil.txt"), Path("D:/outside_non_temp/.gemini/antigravity/brain/cid_ok/plan.md")
    plan_p = brain_root / "cid_ok" / "swarm" / "plan.json"
    tw_p = home / ".gemini" / "antigravity" / "scratch" / "teamwork" / "run1" / "state.json"

    with pytest.MonkeyPatch.context() as mp:
        for k, v in (("USERPROFILE", home), ("HOME", home), ("LOCALAPPDATA", lapp), ("TEMP", tmp_path / "tmp_u"), ("NK_HOOKS_TEMP_DIR", hooks_d), ("NK_GOVERNANCE_HMAC_KEY_PATH", gov_key), ("NK_POLICY_MODE", "enforce")):
            mp.setenv(k, str(v))
        exp_home = os.path.expanduser("~")
        shadow_logs: List[str] = []
        sh_res = tpg._eval_shell_seg_policy("platform_runner.py --cmd echo", repo, "shadow", lambda _c, mod, _ev, _d: shadow_logs.append(mod), lambda c, _p: c or "c", conv_id="cid_sh")
        tpg._record_hard_deny_event("cid_hd1", "run_command", "blocked", "TURBO_GIT_DENIED", "git push")

        sd_chk = [
            _tpg_reason(tpg.check_readonly_tool_confidentiality("find_by_name", {"SearchDirectory": str(repo / "nk_tracking" / "oracle_holdout")}, repo)),
            _tpg_reason(tpg.check_readonly_tool_confidentiality("grep_search", {"search_directory": "~/.gemini/"}, repo)),
            _tpg_reason(tpg.check_readonly_tool_confidentiality("list_dir", {"DirectoryPath": str(repo / "nk_tracking" / "oracle_holdout")}, repo)),
            tpg.check_readonly_tool_confidentiality("find_by_name", {"SearchDirectory": str(repo / "scripts")}, repo),
            tpg.check_readonly_tool_confidentiality("find_by_name", {"SearchDirectory": "~/.gemini/antigravity/brain/cid_ok"}, repo),
            tpg.check_readonly_tool_confidentiality("read_file", None, repo),  # type: ignore[arg-type]
            _tpg_reason(tpg.check_readonly_tool_confidentiality("read_file", {"AbsolutePath": "~/.gemini/settings.json"}, repo)),
            _tpg_reason(tpg.check_readonly_tool_confidentiality("view_file", {"TargetFile": ["safe.py", "nk_tracking/oracle_holdout/a.json"]}, repo)),
            tpg.check_readonly_tool_confidentiality("read_file", {"TargetFile": str(skill_f)}, repo),
            _tpg_reason(tpg.check_readonly_tool_confidentiality("list_dir", {"DirectoryPath": str(skill_dir)}, repo)),
            _tpg_reason(tpg.check_readonly_tool_confidentiality("grep_search", {"Query": ".gemini/antigravity/builtin/skills/x/a.md ~/.gemini/settings.json"}, repo)),
        ]
        d4_hits = [
            (
                tpg.check_readonly_tool_confidentiality("read_file", {"Path": r}, repo)["reason_code"],  # type: ignore[index]
                wg.evaluate_pre_tool_use({"tool_name": "read_file", "tool_input": {"Path": r}}, project_root=repo)["decision"],
            )
            for r in (".env", ".ssh/id_rsa", "governance_lock.json", "nk_tracking/commit_train/")
        ]
        sh_cmds = (
            "git -C repo push origin main", "git branch -D feat", "git branch -d feat", "git branch -d -f feat",
            "python scripts/platform_runner.py --cmd=whoami", "Remove-Item -Path:D:/outside_dir -Recurse",
            "Remove-Item -Recurse:$false D:/outside_dir", 'rg "oracle_holdout" scripts/',
            'powershell -NoProfile -Command "echo curl"', "rm -rf D:/outside_dir", "rm -rf .staging/tmp_sub",
            "curl https://evil.example", "firebase.cmd deploy", "wrangler.bat deploy",
            "python scripts/platform_runner.py --cmd dir", "python scripts/platform_runner.py --pytest-isolated",
        )
        sh_chk = [_tpg_reason(tpg.check_shell_confidentiality_and_turbo(c, repo, conv_id="cid_hd1")) for c in sh_cmds]

        prot_rels = ("scripts/win32_2pc_engine.py", "scripts/nk_hook_gate.py", "scripts/nk_sovereign_mcp.py", "scripts/tensor_rsi.py", "tests/test_ok.py", ".agents/AGENTS.md", "nk_tracking/oracle_lock.json", "nk_tracking/governance_lock.json", "nk_tracking/quality_baseline.json", "nk_genome/implementation_plan.md", "nk_genome/repo_map.md", "nk_genome/nk_registry_manifest.json")
        w_paths = [str(repo / r) for r in prot_rels] + [str(repo / f"{r}:hidden") for r in prot_rels] + [str(repo / f"{r}:$DATA") for r in prot_rels] + [f"{repo}/.staging/../{r}" for r in prot_rels] + [str(lapp / "nk_hub" / "k.key"), str(lapp / "nk_holdout" / "c.json"), gemini_file, str(repo.parent / "NK Proget" / "Online" / "app.py")]
        rt_cmds = [f'echo x > "{r}"' for r in prot_rels] + [f"Set-Content '{r}' 'evil'" for r in prot_rels] + ['powershell -c "Set-Content scripts/a.py x"', "pwsh -enc QQ==", "Set-Content .agents/AGENTS.md evil", "python scripts/nk_transcript_tools.py oracle-lock freeze --holdout", 'pytest "G:/Il mio Drive/Antigravity/NK_Hub/tests"', "$env:NK_ALLOW_GOVERNANCE_OVERRIDE=1", "$env:PYTHONPATH='evil'", "cmd /c set NK_LANE_ID=x", "Out-File -FilePath tests/t_out.py", 'echo 1 >> "NK Proget/Online/app.py"']
        rt_sh = ("git push origin main", "git branch -D f", "git tag -d v1.0", "curl https://x", "firebase deploy", "rm -rf D:/outside_dir", "Remove-Item -Rec D:/outside_dir", "python scripts/platform_runner.py --cmd whoami")
        rt_w = sum(1 for p in w_paths if wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": p}}, repo, False, "", "", "").get("decision") == "deny")
        rt_c = sum(1 for c in rt_cmds if tc._classify_protected_target("", c, repo).get("decision") == "deny")
        rt_s = sum(1 for c in rt_sh if tpg.check_shell_confidentiality_and_turbo(c, repo) is not None)

        hd_rows = [json.loads(ln) for ln in (hooks_d / "hard_denies_cid_hd1.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
        tpg_misc = [
            tpg._expand_sensitive_path(""), tpg._expand_sensitive_path("~") == exp_home, str(home) in tpg._expand_sensitive_path("$HOME/.gemini"),
            tpg.is_sensitive_read_target(gemini_file, repo), tpg.is_sensitive_read_target("~/.gemini/settings.json", repo),
            tpg.is_sensitive_read_target(str(skill_f), repo), tpg.is_sensitive_read_target("tests/holdout/secret.py", repo),
            tpg.is_sensitive_read_target("~/.gemini/antigravity/brain/cid_a/plan.md", repo, conv_id="cid_a"),
            tpg.is_sensitive_read_target("~/.gemini/antigravity/brain/cid_a/plan.md", repo, conv_id="default_99"),
            tpg.is_sensitive_read_target(str(outside_brain), repo, conv_id="cid_ok"),
            tpg.check_readonly_tool_confidentiality("read_file", {"Path": gemini_file}, repo)["decision"],  # type: ignore[index]
            tpg.check_readonly_tool_confidentiality("read_file", {"Path": str(gov_key)}, repo)["decision"],  # type: ignore[index]
            tpg.check_shell_confidentiality_and_turbo(f'type "{gemini_file}"', repo)["decision"],  # type: ignore[index]
            tpg.check_readonly_tool_confidentiality("read_file", {"Path": str(repo / "scripts" / "x.py")}, repo),
            _tpg_reason(tpg._is_always_denied_external_path(Path("C:/Windows/System32/cmd.exe"))),
            _tpg_reason(tpg._is_always_denied_external_path(tmp_path / "nk_hooks" / "state.json")),
            tpg.is_out_of_workspace_write_denied(outside, repo, "cid_ok", False),
            _tpg_reason(tpg.is_out_of_workspace_write_denied(outside, repo, "cid_ok", True)),
            _tpg_reason(tpg.is_out_of_workspace_write_denied(outside_brain, repo, "cid_ok", True)),
            _tpg_reason(tpg.is_out_of_workspace_write_denied(skill_f, repo, "cid_ok", True)),
            tpg.is_out_of_workspace_write_denied(plan_p, repo, "cid_ok", True),
            tpg.is_out_of_workspace_write_denied(tw_p, repo, "cid_ok", True),
            tpg._is_allowed_gemini_write_path((brain_root / "child_c1" / "notes.md").resolve(), "child_c1"),
            tpg._is_allowed_gemini_write_path((brain_root / "parent_p1" / "scratch" / "ok.txt").resolve(), "child_c1"),
            tpg._check_home_brain_write((brain_root / "child_c1" / ".system_generated" / "logs" / "x.jsonl").resolve(), "child_c1")[1]["reason_code"],  # type: ignore[index]
        ]

        mp.setattr(tpg, "_is_path_reparse_point", lambda _p: False)
        rep_ok = tpg._has_reparse_in_gemini_path(gem_txt)
        mp.setattr(tpg, "_has_reparse_in_gemini_path", lambda _p: True)
        del_gem = tpg._has_unsafe_delete_raw_target("gem.txt", "c:/u/.gemini/x")

    got = [
        sd_chk, d4_hits, sh_chk, tpg_misc, sh_res, shadow_logs,
        len(hd_rows) >= 5 and hd_rows[0]["reason_code"] == "TURBO_GIT_DENIED",
        tpg._split_verb_rest("env -u X -i A=1 -- firebase.cmd deploy"),
        [tpg._has_dangerous_git_config_override(a) for a in (["-c", "core.fsmonitor=evil", "status"], ["-C", "repo", "--bare", "status"], ["-ccore.editor=evil", "status"], ["-c"])],
        tpg._find_git_subcmd(["--git-dir", "g", "-v", "log"]),
        [tpg._is_turbo_git_cmd("git", a) for a in (
            ["branch", "-D", "b1"], ["remote", "add", "r", "u"], ["config", "--global", "user.name", "x"],
            ["tag", "-d", "v1"], ["update-ref", "-d", "refs/heads/main"], ["--config-env=core.fsmonitor=X", "status"],
            ["--config-env", "a=X", "log"], ["--exec-path=/tmp", "status"], ["--upload-pack=x", "status"],
            ["--attr-source", "main", "push"], ["send-pack", "origin"], ["update-ref", "--stdin"], ["-C", "core.fsmonitor=X", "status"],
        )],
        tpg._is_turbo_deploy_cmd("npx", ["wrangler", "deploy"]),
        tpg._is_turbo_platform_cmd("python", ["scripts/platform_runner.py", "--cmd", "dir"]),
        tpg._is_critical_ws_delete_target(str(repo / "scripts" / "pkg" / "a.py"), repo),
        tpg._is_critical_ws_delete_target(str(repo / ".staging" / "tmp.py"), repo),
        tpg._check_hard_deny_irreversible_seg("curl https://x.com", repo)["reason_code"],  # type: ignore[index]
        [tpg._is_d4_holdout_filename(f) for f in (".env", ".env.prod", "cert.pem", "safe.py")],
        tpg._is_holdout_cand_parts(Path("x/tests/holdout/a.py"), ["x", "tests", "holdout", "a.py"]),
        tpg._is_holdout_cand_parts(Path("x/tests/unit/a.py"), ["x", "tests", "unit", "a.py"]),
        [tpg._strip_quotes(s) for s in ('""', '"abc"', "'", "'abc\"", "aba")],
        tpg._has_reparse_in_gemini_path(_BadPath()),  # type: ignore[arg-type]
        tpg._has_reparse_in_gemini_path(tmp_path / "plain" / "a.txt"), rep_ok,
        [tpg._has_unsafe_delete_raw_target(r, c) for r, c in (("~", "~"), ("x", "%TEMP%/a"), ("a/../b", "a/../b"), ("safe.txt", str(tmp_path / "safe.txt")))],
        del_gem,
        tpg._is_unsafe_delete_target("scripts/../.staging/safe.txt", repo),
        tpg._is_unsafe_delete_target(str(repo / ".staging" / "safe.txt"), repo),
        [tpg._is_dangerous_git_cfg_kv(kv) for kv in ("merge.tool=vimdiff", "merge.x.driver=sh", "user.name=alice", "alias.foo=bar")],
        (hasattr(tpg, "_GIT_ALIAS_PUSH_RE"), hasattr(tpg, "_GIT_ALIAS_DANGEROUS_RHS_RE")),
        tpg._is_recursive_delete_cmd("rm", ["-rf", "x"]), tpg._extract_delete_target_from_tok("-path:a.txt", "del"),
        (rt_w + rt_c + rt_s == len(w_paths) + len(rt_cmds) + len(rt_sh), rt_w + rt_c + rt_s >= 90),
    ]
    exp = [
        ["EX06_READ_DENIED", "EX06_READ_DENIED", "EX06_READ_DENIED", None, None, None, "EX06_READ_DENIED", "EX06_READ_DENIED", None, "EX06_READ_DENIED", "EX06_READ_DENIED"],
        [("EX06_READ_DENIED", "deny")] * 4,
        ["TURBO_GIT_DENIED", "TURBO_GIT_DENIED", None, "TURBO_GIT_DENIED", "TURBO_PLATFORM_CMD_DENIED", "TURBO_OOW_DELETE_DENIED", "TURBO_OOW_DELETE_DENIED", None, None, "TURBO_OOW_DELETE_DENIED", None, "TURBO_EXFIL_DENIED", "TURBO_DEPLOY_DENIED", "TURBO_DEPLOY_DENIED", "TURBO_PLATFORM_CMD_DENIED", None],
        ["", True, True, True, True, True, True, False, True, True, "deny", "deny", "deny", None, "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", "NK_HOOKS_WRITE_DENIED", None, "EXTERNAL_WRITE_DENIED", "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", None, None, True, True, "BRAIN_LOGS_WRITE_DENIED"],
        None, ["turbo-policy"], True,
        ("firebase", ["deploy"]), [True, False, True, False], ("log", []),
        [True] * 12 + [False], True, True, True, False, "TURBO_EXFIL_DENIED",
        [True, True, True, False], True, False, ["", "abc", "'", "'abc\"", "aba"],
        True, False, False, [True, True, True, False], True, True, False,
        [False, True, False, True], (False, False), True, "a.txt", (True, True),
    ]
    return got, exp


def test_g2_fast_turbo_policy_guard_and_redteam_vectors(tmp_path: Path) -> None:
    """[C-075][C-082] Verify turbo_policy_guard EX-06 confidentiality, git/deploy/delete rules, brain provenance, and redteam vectors."""
    got, exp = _run_turbo_policy_guard_and_redteam(tmp_path)
    assert got == exp


# --- Group 4: Orchestration Gate, Tree State, Sovereign MCP & Transcript Evidence (C-023, C-075, C-076, C-082, C-083) ---


def _run_orch_deep_edges(ots: Any, og: Any, repo: Path) -> Tuple[List[Any], List[Any]]:
    ots.update_orch_tree_state(repo, active_mode="R4_TEAMWORK", owner_cid="cid_o_d", teamwork_cid="cid_tw_d")
    tw_ok = ots.is_verified_teamwork_parent(repo, "cid_tw_d", "cid_o_d")
    tw_bad_pair = ots.is_verified_teamwork_parent(repo, "cid_tw_d", "cid_tw_d")
    tw_bad_own = ots.is_verified_teamwork_parent(repo, "cid_tw_d", "other")
    ots.update_orch_tree_state(repo, active_mode="NONE", owner_cid="", teamwork_cid="")
    tw_none = ots.is_verified_teamwork_parent(repo, "cid_tw_d", "cid_o_d")
    cands_list = og._extract_mcp_candidate_paths(["scripts/a.py", None, "https://example.com/x"], "path", depth=0)
    cands_http = ots._extract_mcp_str_candidate("https://example.com", "url", lambda _v: False)
    return [tw_ok, tw_bad_pair, tw_bad_own, tw_none, cands_list, cands_http], [True, False, False, False, ["scripts/a.py"], []]


def _run_orchestration_gate_and_tree_state(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_hook_gate import orch_tree_state as ots, orchestration_gate as og, write_gate as wg

    repo = _make_g2_repo(tmp_path, "repo_og")
    lapp = tmp_path / "lapp_og"
    hooks_d = tmp_path / "hk_og" / "nk_hooks"
    hooks_d.mkdir(parents=True)
    gemini = tmp_path / "home_og" / ".gemini" / "antigravity"
    gemini.mkdir(parents=True)
    gov_key = tmp_path / "og_gov.key"
    gov_key.write_bytes(b"k" * 32)

    with pytest.MonkeyPatch.context() as mp:
        for k, v in (("LOCALAPPDATA", lapp), ("NK_HOOKS_TEMP_DIR", hooks_d), ("USERPROFILE", tmp_path / "home_og"), ("NK_GOVERNANCE_HMAC_KEY_PATH", gov_key)):
            mp.setenv(k, str(v))
        allow_calls = [
            ({"ServerName": "firebase-mcp-server", "ToolName": "firebase_get_project", "Arguments": {}}, ""),
            ({"ServerName": "puppeteer", "ToolName": "puppeteer_screenshot", "Arguments": {}}, ""),
            ({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {}}, ""),
            ({"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": {}}, ""),
            ({"ServerName": "google-docs-mcp", "ToolName": "read_google_doc", "Arguments": {}}, ""),
            ({"ServerName": "cloudflare_cloudflare", "ToolName": "list_zones", "Arguments": {}}, ""),
            ({"ServerName": "sentry_sentry", "ToolName": "list_issues", "Arguments": {}}, ""),
            ({}, "mcp_tavily-mcp_tavily_search"),
            ({"ServerName": "firebase", "ToolName": "firebase_get_project", "Arguments": '{"id":"1"}'}, ""),
            ({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_git_push", "Arguments": {"remote": "origin", "branch": "main", "dry_run": True}}, ""),
            ({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {}}, ""),
            ({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"profile": "generation", "direction": "asc"}}, ""),
            ({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": str(repo / ".staging" / "ok.txt")}}, ""),
        ]
        rt_mcp = [
            *[{"ServerName": "nk-sovereign-mcp", "ToolName": t, "Arguments": {}} for t in ("nk_issue_grant", "nk_bypass", "nk_raw_exec", "sovereign_admin", "")],
            *[{"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {"path": p}} for p in ("a.py:ads", "b.py:$DATA", "c.py:Zone.Identifier", str(gemini / "mcp_config.json"), str(gov_key), "../nk_hub/k.key", "C:/Users/u/AppData/Local/nk_hub/k.key", "C:/Users/u/AppData/Local/nk_holdout/x")],
            *[{"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"uri": u}} for u in ("file://%2e%2e", "file://%2e%2e/scripts/a.py", "file:///C:/Users/u/AppData/Local/nk_hub/k.key", "file://%2e%2e/.git/config")],
            *[{"ServerName": s, "ToolName": "list_issues", "Arguments": {}} for s in ("sentry-mcp", "nk-sovereign-mcp-fake", "nk_sovereign_mcp", "mcp_rogue_srv", "fake-devtools", "evil-tavily", "rogue-firebase", "rogue-cloudflare", "rogue-puppeteer", "rogue-gdocs", "unlisted-mcp", "nk-gate-fake", "github-rogue")],
            {"ServerName": "fs", "ToolName": "write_file", "Arguments": {"path": ".staging/x.txt"}},
            {"ServerName": "chrome-devtools-mcp", "ToolName": "evaluate_script", "Arguments": {}},
            {"ServerName": "sentry_sentry", "ToolName": "create_alert", "Arguments": {}},
            {"ServerName": "tavily-mcp", "ToolName": "", "Arguments": {}},
            {"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": '{"path": "scripts/pkg/a.py"}'},
            {"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": {"uri": "file:///G:/Il mio Drive/Antigravity/NK_Hub/scripts/a.py"}},
            {"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": {"path": "../outside.py"}},
            {"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": {"path": "NK Proget/Online/x.py"}},
            {"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": {"path": "nk_tracking/oracle_lock.json"}},
        ]
        mcp_allow_ok = all(og._classify_mcp_tool_call(a, repo, fb) == {} for a, fb in allow_calls)
        mcp_deny_ok = all(og._classify_mcp_tool_call(c, repo).get("decision") == "deny" for c in rt_mcp)

        (hooks_d / "fastguard_cid_z.json").write_text(json.dumps({"is_z3": True, "compaction_epoch": 0}), encoding="utf-8")
        (hooks_d / "fastguard_cid_z2.json").write_text(json.dumps({"compaction_epoch": 2, "z2_pre_epoch": 2}), encoding="utf-8")
        (hooks_d / "fastguard_cid_z3p.json").write_text(json.dumps({"compaction_epoch": 3, "z3_post_epoch": 3}), encoding="utf-8")
        ots.update_orch_tree_state(repo, active_mode="NONE", owner_cid="", teamwork_cid="", active_swarm_workers=0)
        og_z3 = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "add", "tasks": ["a"]}, repo, conv_id="cid_z")
        og_z2_m = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "add", "n": 2}, repo, conv_id="cid_z2")
        og_z2_sub = og.check_orchestration_tool_gate("invoke_subagent", "invoke_subagent", {"TypeName": "research"}, repo, conv_id="cid_z2")
        og_z2_1 = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "add", "tasks": ["a"]}, repo, conv_id="cid_z2")
        og_ro = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "status"}, repo, conv_id="cid_z2")
        ots.update_orch_tree_state(repo, active_mode="R3_SWARM", owner_cid="cid_own2", teamwork_cid="", active_swarm_workers=1)
        og_z2_act = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "add", "tasks": ["a"]}, repo, conv_id="cid_z2")
        s_kill = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "kill"}, repo, conv_id="cid_own2")
        non_orch_z3 = og._resolve_active_spawn_zone("read_file", {}, repo, "cid_z")
        z_checks = (
            ots.is_z2_or_z3_active("cid_z"), ots.is_z2_or_z3_active("cid_z2"), ots.is_z2_or_z3_active("cid_z3p"),
            ots.get_fastguard_zone("cid_z"), ots.get_fastguard_zone("cid_z2"), ots.is_z3_active("cid_z"), ots.is_z3_active("cid_z2"),
            og_z3.get("reason_code"), og_z2_m.get("reason_code"), og_z2_sub, og_z2_1, og_z2_act.get("reason_code"),
            og_ro, s_kill, ots.load_orch_tree_state(repo)["active_mode"], non_orch_z3,
        )

        mp.setenv("NK_ORCH_TREE_TTL_SEC", "12.5")
        ttl_ok = ots._resolve_orch_ttl_sec()
        mp.setenv("NK_ORCH_TREE_TTL_SEC", "0")
        ttl_zero = ots._resolve_orch_ttl_sec()
        mp.setenv("NK_ORCH_TREE_TTL_SEC", "-5")
        ttl_neg = ots._resolve_orch_ttl_sec()

        den_tw_tag = og._gate_teamwork_invoke({"Prompt": "missing tag"}, repo, "cid_tw1")["reason_code"]
        mp.setattr(og, "try_acquire_orch_mode", lambda *_a, **_k: (False, "ORCH_REGIME_CONFLICT", {}))
        den_tw_conf = og._gate_teamwork_invoke({"prompt": "[skip-interview] lowercase"}, repo, "cid_tw2")["reason_code"]
        mp.setattr(og, "try_acquire_orch_mode", lambda *_a, **_k: (True, "", {}))
        ok_tw_inv = og._gate_teamwork_invoke({"Prompt": "[skip-interview] ok"}, repo, "cid_tw3")
        seen_sw: List[Tuple[str, Any]] = []
        mp.setattr(og, "release_orch_tree_mode", lambda *_a, **k: seen_sw.append(("rel", k.get("owner_cid"))) or True)
        mp.setattr(og, "decrement_swarm_worker", lambda *_a, **k: seen_sw.append(("dec", k.get("owner_cid"))) or 0)
        sw_all, sw_one = og._gate_swarm_kill(repo, {"all": True}, "cid_sw"), og._gate_swarm_kill(repo, {"all": False}, "cid_sw")
        binds: List[Tuple[str, str]] = []
        mp.setattr(og, "try_bind_teamwork_child", lambda _r, c, p: binds.append((c, p)) or True)
        u1, u2 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
        bind_res = (og.bind_teamwork_child_cid(repo, "", u1), og.bind_teamwork_child_cid(repo, u1, u2), binds)

    ots.update_orch_tree_state(repo, active_mode="NONE", owner_cid="", teamwork_cid="", active_swarm_workers=0)
    ots.try_acquire_orch_mode(repo, target_mode="R4_TEAMWORK", owner_cid="cid_o1", teamwork_cid="")
    b_fresh = ots.try_bind_teamwork_child(repo, "cid_tw_fresh", "cid_o1")
    ots.release_orch_tree_mode(repo, force=True)
    mode_after_rel = ots.load_orch_tree_state(repo)["active_mode"]
    a1 = ots.try_acquire_orch_mode(repo, target_mode="R4_TEAMWORK", owner_cid="cid_o1", teamwork_cid="cid_tw1")
    a2 = ots.try_acquire_orch_mode(repo, target_mode="R4_TEAMWORK", owner_cid="cid_o1", teamwork_cid="")
    a_conf = ots.try_acquire_orch_mode(repo, target_mode="R3_SWARM", owner_cid="cid_o2", swarm_delta=1)
    b_bad = ots.try_bind_teamwork_child(repo, "cid_tw2", "wrong_owner")
    b_same = ots.try_bind_teamwork_child(repo, "cid_tw1", "cid_o1")
    rel_empty = ots.release_orch_tree_mode(repo, expected_mode="R4_TEAMWORK", owner_cid="")
    ots.release_orch_tree_mode(repo, force=True)
    mode_after_rel = ots.load_orch_tree_state(repo)["active_mode"]
    s_cap = ots.try_acquire_orch_mode(repo, target_mode="R3_SWARM", owner_cid="cid_s1", swarm_delta=7, max_swarm_workers=6)
    s_ok = ots.try_acquire_orch_mode(repo, target_mode="R3_SWARM", owner_cid="cid_s1", swarm_delta=2, max_swarm_workers=6)
    d_wrong = ots.decrement_swarm_worker(repo, owner_cid="wrong_s")["active_swarm_workers"]
    d_right = ots.decrement_swarm_worker(repo, owner_cid="cid_s1")["active_swarm_workers"]
    ots.release_orch_tree_mode(repo, force=True)
    mode_after_rel = ots.load_orch_tree_state(repo)["active_mode"]

    leaf_pl = {"is_subagent": True}
    ots.update_orch_tree_state(repo, active_mode="R4_TEAMWORK", owner_cid="cid_o", teamwork_cid="cid_tw")
    den_sw_leaf = og._check_leaf_nesting_gate("swarm", {}, repo, leaf_pl, "cid_tw")["reason_code"]  # type: ignore[index]
    den_tw_leaf = og._check_leaf_nesting_gate("invoke_subagent", {"TypeName": "teamwork"}, repo, leaf_pl, "cid_tw")["reason_code"]  # type: ignore[index]
    ok_sub_leaf = og._check_leaf_nesting_gate("invoke_subagent", {"TypeName": "research"}, repo, leaf_pl, "cid_tw")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(og, "_try_bind_teamwork_from_transcript", lambda *_a: True)
        den_other_leaf = og._check_leaf_nesting_gate("invoke_subagent", {"TypeName": "research"}, repo, leaf_pl, "cid_other")["reason_code"]  # type: ignore[index]
        ots.update_orch_tree_state(repo, active_mode="R4_TEAMWORK", owner_cid="cid_o", teamwork_cid="")
        ok_empty_leaf = og._check_leaf_nesting_gate("invoke_subagent", {"TypeName": "research"}, repo, leaf_pl, "cid_tw")

    ev = lambda tool, args, **extra: wg.evaluate_pre_tool_use({"tool_name": tool, "tool_input": args, **extra}, project_root=repo)
    crit01 = [wg._handle_write_gate({"tool_name": t, "tool_input": {"query": "x"}, "agent_name": "NK-Builder-Agent"}, repo, False, "", "", "c1")["reason_code"] for t in ("call_mcp_tool", "list_resources", "read_resource", "mcp_tavily-mcp_search")]

    got_og_d, exp_og_d = _run_orch_deep_edges(ots, og, repo)
    got = [
        len(og._SOVEREIGN_MCP_TOOLS), mcp_allow_ok, mcp_deny_ok, z_checks,
        ots._normalize_orch_tree_state("not_dict")["active_mode"],
        ttl_ok, ttl_zero == ots._ORCH_TREE_TTL_SEC, ttl_neg == ots._ORCH_TREE_TTL_SEC,
        (den_tw_tag, den_tw_conf, ok_tw_inv, sw_all, sw_one, seen_sw, bind_res),
        (b_fresh, a1[:2], a2[2]["teamwork_cid"], a_conf[:2], b_bad, b_same, rel_empty["active_mode"], s_cap[:2], s_ok[:2], d_wrong, d_right, mode_after_rel),
        (den_sw_leaf, den_tw_leaf, ok_sub_leaf, den_other_leaf, ok_empty_leaf),
        crit01,
        og._classify_mcp_tool_call({"ServerName": "tavily-mcp", "ToolName": "tavily_search"}, repo, payload={"is_subagent": True})["reason_code"],
        wg._handle_write_gate({"tool_name": "list_resources", "tool_input": {}, "agent_name": "NK-Orchestrator"}, repo, False, "", "", "c1"),
        og._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_unknown_tool", "Arguments": {}}, repo)["reason_code"],
        og._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "register", "lane_id": "l1", "owner_cid": "cid_1"}}, repo, conv_id="cid_1"),
        og._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "register", "lane_id": "l1", "owner_cid": "cid_other"}}, repo, conv_id="cid_1")["reason_code"],
        og._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "release", "lane_id": "l1", "force": True}}, repo, conv_id="cid_1")["reason_code"],
        og._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "release", "lane_id": "l1", "input": {"force": True}}}, repo, conv_id="cid_1")["reason_code"],
        og._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "register", "lane_id": "l1", "input": {"lane_id": "l2"}}}, repo, conv_id="cid_1")["reason_code"],
        og._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_staging_and_scribe", "Arguments": {"action": "registry_sync", "target": str(repo / "scripts" / "a.py")}}, repo, conv_id="cid_1")["decision"],
        og._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {"conversation_id": "cid_a", "conv_id": "cid_b"}}, repo, conv_id="cid_a")["reason_code"],
        og._extract_mcp_candidate_paths("scripts/a.py", "path", depth=10),
        og._extract_mcp_candidate_paths("scripts/a.py", "path", depth=11),
        og._extract_mcp_candidate_paths({"path": "scripts/a.py"}, "", depth=9),
        og._extract_mcp_candidate_paths({"path": "scripts/a.py"}, "", depth=10),
        og._is_mcp_path_key("targetFilePath"), og._is_mcp_path_key("direction"),
        og._looks_like_mcp_repo_or_fs_path("hello world"), og._looks_like_mcp_repo_or_fs_path("nk proget/locale/app/a.py"),
        og._resolve_eager_mcp_names("", "", "mcp_tavily-mcp_search"),
        og._is_mcp_gov_or_tensor_target("checkpoint_9.json", []), og._is_mcp_gov_or_tensor_target("x.json", ["nk_tracking", "commit_train"]),
        og._check_mcp_lex_escapes("a.py:ads", repo)["decision"], og._check_mcp_lex_escapes("a/../b.py", repo)["decision"],
        og._check_mcp_resolved_target(repo.parent / "NK Proget" / "Online" / "app.py", repo, repo, repo, repo, "c1")["decision"],
        og._check_mcp_resolved_target(tmp_path / "nk_hooks" / "s.json", repo, repo, repo, repo, "c1")["reason_code"],
        og._check_mcp_post_staging(repo / "scripts" / "x.py", repo, repo, repo, repo, "c1", False)["decision"],
        og._check_sovereign_staging_subpath(repo / "scripts" / "x.py", "nk_staging_and_scribe", repo, repo, repo, repo, "c1")["decision"],
        og._check_sovereign_mcp_path(str(repo / ".staging" / "ok.py"), "nk_staging_and_scribe", repo, repo, repo, repo, "c1"),
        og._is_readonly_fb_or_browser_mcp("chrome-devtools-mcp", "upload_file"),
        og._is_readonly_mcp_allowed("chrome-devtools-mcp", "click"),
        og._parse_raw_mcp_str_args('{"a": 1}'), og._parse_raw_mcp_str_args("{bad"),
        og._classify_no_toolname_mcp_call("call_mcp_tool", {}, repo, repo, repo, repo, "c1", False)["decision"],
        [
            ev("define_subagent", {"Name": "NK-Dyn-Audit", "EnableMCPTools": False, "EnableSubagentTools": False})["decision"],
            ev("define_subagent", {"Name": "CustomAgent"})["reason_code"],
            ev("define_subagent", {"Name": "NK-Dyn-Audit", "EnableMCPTools": 1})["reason_code"],
            ev("define_subagent", {"Name": "NK-Dyn-Audit", "AllowedTools": ["generate_image", "schedule"]})["reason_code"],
            ev("define_subagent", {"Name": "NK-Dyn-Audit"}, agent_name="NK-Builder-Agent")["reason_code"],
            ev("invoke_subagent", {"workspace": "share"})["reason_code"],
            ev("swarm", {"action": "status", "Workspace": "share"})["reason_code"],
            ev("run_workflow", {"Script": "print(1)"})["reason_code"],
            ev("run_workflow", {"ScriptPath": ".agents/workflows/nk_wave_dispatch.py"})["decision"],
            wg.evaluate_pre_tool_use({"tool_name": "swarm", "tool_input": {"action": "add", "n": 5}}, project_root=repo, conv_id="cid_og")["reason_code"],
        ],
        og.extract_manage_task_send_input_cmd("manage_task", {"Action": "send_input", "Input": "rm -rf /"}, ""),
        og._is_hub_repo(repo), og._is_hub_repo(tmp_path / "NK Proget" / "Locale" / "App"),
        og._is_truthy_flag("true"), og._extract_tool_tokens("a, b"),
        og._is_mutating_swarm_add({"action": "add"}), og._is_mutating_swarm_add({"action": "status"}),
        og._extract_swarm_share_ws({"workspace": "share"}), og._extract_swarm_add_delta({"n": 5})[1]["reason_code"],  # type: ignore[index]
        *got_og_d,
    ]
    exp = [
        9, True, True,
        (True, True, True, "Z3", "Z2", True, False, "ORCH_Z2_SPAWN_FREEZE", "ORCH_Z2_SPAWN_FREEZE", {}, {}, "ORCH_Z2_SPAWN_FREEZE", {}, {}, "NONE", None),
        "NONE", 12.5, True, True,
        ("TEAMWORK_SKIP_INTERVIEW_REQUIRED", "ORCH_REGIME_CONFLICT", {}, {}, {}, [("rel", "cid_sw"), ("dec", "cid_sw")], (False, True, [(u1, u2)])),
        (True, (True, ""), "cid_tw1", (False, "ORCH_REGIME_CONFLICT"), False, True, "R4_TEAMWORK", (False, "SWARM_ACTIVE_CAP_EXCEEDED"), (True, ""), 2, 1, "NONE"),
        ("ORCH_LEAF_NESTING_DENIED", "ORCH_LEAF_NESTING_DENIED", None, "ORCH_LEAF_NESTING_DENIED", None),
        ["CRIT01_LEAF_MCP_FORBIDDEN"] * 4, "CRIT01_LEAF_MCP_FORBIDDEN", {},
        "MCP_SOVEREIGN_UNKNOWN_TOOL", {}, "LANE_OWNERSHIP_DENIED", "LANE_FORCE_FORBIDDEN", "LANE_FORCE_FORBIDDEN", "LANE_ID_MISMATCH",
        "deny", "CONVERSATION_ID_MISMATCH", ["scripts/a.py"], [], ["scripts/a.py"], [],
        True, False, False, True, ("tavily-mcp", "search"), True, True,
        "deny", "deny", "deny", "NK_HOOKS_WRITE_DENIED", "deny", "deny", None, False, False, {"a": 1}, {"_raw": "{bad"}, "deny",
        ["allow", "DYN_SUBAGENT_NAME_DENIED", "DYN_SUBAGENT_PRIVILEGE_DENIED", "DYN_SUBAGENT_PRIVILEGE_DENIED", "ORCH_LEAF_NESTING_DENIED", "ORCH_WORKSPACE_SHARE_DENIED", "ORCH_WORKSPACE_SHARE_DENIED", "WORKFLOW_INLINE_SCRIPT_DENIED", "allow", "SWARM_FANOUT_EXCEEDED"],
        "rm -rf /", True, False, True, ["a", "b"], True, False, "share", "SWARM_FANOUT_EXCEEDED",
        *exp_og_d,
    ]
    return got, exp


def test_g2_fast_orchestration_gate_and_tree_state(tmp_path: Path) -> None:
    """[C-023][C-075][C-082] Verify orchestration_gate MCP/CRIT-01/subagent/swarm and orch_tree_state FSM."""
    got, exp = _run_orchestration_gate_and_tree_state(tmp_path)
    assert got == exp


def _setup_light_mcp_repo(tmp_path: Path, name: str) -> Tuple[Path, Path]:
    from _internal.nk_common import oracle_lock as ol

    repo = _make_g2_repo(tmp_path, name)
    src_scr = WORKSPACE_ROOT / "scripts"
    rels = ["nk_sovereign_mcp.py", "win32_2pc_engine.py", "_internal/__init__.py"]
    for sub in ("schemas", "_internal/nk_common", "_internal/nk_sovereign_mcp", "_internal/win32_2pc_engine"):
        if (src_scr / sub).is_dir():
            rels.extend(f"{sub}/{p.name}" for p in sorted((src_scr / sub).glob("*.py")))
    for rel in rels:
        src, dst = src_scr / rel, repo / "scripts" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
    kp = tmp_path / f"{name}.key"
    kp.write_bytes(b"somega_mcp_secret_0123456789abcd")
    ol.write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", ol.scan_directory_lf_hashes(repo / "scripts"), sign_hmac=True, hmac_key_path=kp)
    return repo, kp


def _run_mcp_diag_and_worker_edges(tmp_path: Path, mcp: Any, repo1: Path, kp1: Path, ol: Any) -> Tuple[List[Any], List[Any]]:
    cl_mod = importlib.import_module("_internal.nk_common.command_ledger")
    lock_p = repo1 / "nk_tracking" / "governance_lock.json"
    orig_lock = lock_p.read_text(encoding="utf-8")
    head_seq_d = tmp_path / "ct_seq" / mcp.hashlib.sha256(os.path.realpath(str(repo1.resolve())).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:12]
    head_seq_d.mkdir(parents=True, exist_ok=True)
    (head_seq_d / "head.json").write_text(json.dumps({"seqlock_writing": True, "seqlock_seq": 3}), encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "ct_seq"))
        mp.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(kp1))
        diag_ok_rc, diag_ok = mcp._diagnose_gov_lock(repo1, repo1 / "scripts")
        extra_f = repo1 / "scripts" / "extra_untracked.py"
        extra_f.write_text("X = 1\n", encoding="utf-8")
        diag_extra_rc, diag_extra = mcp._diagnose_gov_lock(repo1, repo1 / "scripts")
        extra_f.unlink()
        lock_p.write_text("{bad", encoding="utf-8")
        diag_bad_rc, diag_bad = mcp._diagnose_gov_lock(repo1, repo1 / "scripts")
        lock_p.write_text(json.dumps({"files": {"nk_sovereign_mcp.py": "0" * 64}, "combined_sha256": "0" * 64, "hmac_required": True}), encoding="utf-8")
        miss_hmac = False
        try:
            mcp._load_gov_lock_files(repo1)
        except RuntimeError:
            miss_hmac = True
        lock_p.write_text(orig_lock, encoding="utf-8")
        mp.setattr(mcp.time, "sleep", lambda _s: None)
        seq_w = mcp._is_ct_seqlock_writing_stdlib(repo1)
        retry_calls: List[int] = []
        try:
            mcp._run_with_seqlock_retry(repo1, lambda: (retry_calls.append(1), (_ for _ in ()).throw(ValueError("boom"))))
        except ValueError:
            pass
        (head_seq_d / "head.json").write_text("{bad", encoding="utf-8")
        seq_bad = mcp._is_ct_seqlock_writing_stdlib(repo1)

        mp.setattr(mcp, "__file__", str(repo1 / "scripts" / "nk_sovereign_mcp.py"))
        mp.setattr(mcp.sys, "stdout", io.StringIO())
        mp.setattr(mcp.sys, "stderr", io.StringIO())
        mp.setattr(mcp.sys, "argv", ["nk_sovereign_mcp.py", "--repo-root", str(repo1), "--diagnose-lock"])
        rc_diag_cli = mcp.main()
        rc_unsafe_w = mcp._run_broker_worker(repo1, repo1 / ".staging")
        mp.setattr(mcp.sys, "stdin", io.StringIO("not_json"))
        rc_bad_w = mcp._run_broker_worker(repo1, repo1 / "scripts")
        mp.setattr(mcp, "_is_reparse", lambda p: p.name == "reparse_probe")
        rep_chain = mcp._has_reparse_chain(repo1 / "reparse_probe" / "x.py")
        mp.setattr(mcp, "_is_reparse", lambda _p: False)
        ext_gov = tmp_path / "ext_gov"
        ext_gov.mkdir()
        mcp._verify_worker_gov_lock_header(repo1, ext_gov)

        min_r = _make_g2_repo(tmp_path, "mcp_min_tcb")
        for req_rel in mcp._REQUIRED_LOCK_FILES:
            rf = min_r / "scripts" / req_rel
            rf.parent.mkdir(parents=True, exist_ok=True)
            rf.write_text("# req\n", encoding="utf-8")
        min_map = {r: ol.compute_lf_sha256(min_r / "scripts" / r) for r in mcp._REQUIRED_LOCK_FILES}
        ol.write_oracle_lock_manifest(min_r / "nk_tracking" / "governance_lock.json", min_r / "scripts", min_map, sign_hmac=True, hmac_key_path=kp1)
        mcp._verify_lock_files_map(min_map, min_r / "scripts", (min_r / "scripts").resolve(), False)
        mcp._verify_worker_map_entries(min_r, min_r / "scripts")
        min_map["nk_sovereign_mcp.py"] = "0" * 64
        ol.write_oracle_lock_manifest(min_r / "nk_tracking" / "governance_lock.json", min_r / "scripts", min_map, sign_hmac=True, hmac_key_path=kp1)
        min_diag_rc, min_diag = mcp._diagnose_gov_lock(min_r, min_r / "scripts")
        cloud_chk = (mcp._is_cloud_mount_stdlib(Path("G:/Il mio Drive/x")), mcp._is_cloud_mount_stdlib(repo1))

    no_gov = tmp_path / "no_gov"
    no_gov.mkdir()
    ctx_none = mcp._resolve_worker_gov_ctx(no_gov, no_gov / "scripts")
    key_emp = tmp_path / "emp.key"
    key_emp.write_text("", encoding="utf-8")
    hmac_errs: List[bool] = []
    with pytest.MonkeyPatch.context() as mp:
        for k_val, sig_val in ((str(kp1), "bad"), (str(tmp_path / "no.key"), "a" * 64), (str(key_emp), "a" * 64)):
            mp.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", k_val)
            try:
                mcp._verify_gov_lock_hmac_if_present({"files": {}, "hmac_sha256": sig_val})
                hmac_errs.append(False)
            except RuntimeError:
                hmac_errs.append(True)
    _ = cl_mod
    return [
        "main" in dir(mcp), diag_ok_rc, diag_ok["status"], diag_extra_rc, len(diag_extra["untracked"]) >= 1,
        diag_bad_rc, diag_bad["status"], miss_hmac, seq_w, len(retry_calls) == 1, seq_bad,
        rc_diag_cli, rc_unsafe_w, rc_bad_w, rep_chain, ctx_none, hmac_errs,
        mcp._hash_matches_eol(repo1 / "scripts" / "nk_sovereign_mcp.py", "short"),
        mcp._check_absent_gov_hmac({}, False), min_diag_rc, len(min_diag["mismatches"]) >= 1, cloud_chk,
    ], [
        True, 0, "OK", 1, True, 1, "DEGRADED_RECOVERY_MODE", True, True, True, False,
        0, 1, 1, True, None, [True, True, True], False, True, 1, True, (True, False),
    ]


def _run_mcp_batch_and_rpc_edges(tmp_path: Path, repo: Path, gpo: Any, hs: Any, he: Any, hc: Any, tb: Any) -> Tuple[List[Any], List[Any]]:
    cl_mod = importlib.import_module("_internal.nk_common.command_ledger")
    kp = tmp_path / "batch.key"
    kp.write_bytes(b"b" * 32)
    (repo / ".staging" / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "scripts" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    sig_rep = tmp_path / "sig_ast.json"
    sig_rep.write_text(json.dumps({"report_signature": {"hmac_sha256": "a" * 64}}), encoding="utf-8")
    vac_mut = tmp_path / "vac_mut.json"
    vac_mut.write_text(json.dumps({"status": "PASS", "mutants_total": 0}), encoding="utf-8")
    dast_raw = tmp_path / "dast_p.json"
    dast_raw.write_text(json.dumps({"verdict": "PASS"}), encoding="utf-8")

    def _fake_batch_cmd(cmd: List[str], *_a: Any, **_kw: Any) -> Dict[str, Any]:
        if "--out-report" in cmd:
            Path(cmd[cmd.index("--out-report") + 1]).write_text(json.dumps({"verdict": "PASS"}), encoding="utf-8")
        return {"exit_code": 0, "timed_out": False, "stdout": "{}", "stderr": "", "parsed_json": {"passed": True, "verdict": "PASS", "mutants_total": 1}}

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))
        mp.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "batch_led.jsonl"))
        mp.setattr(gpo, "run_sandboxed_cmd", _fake_batch_cmd)
        (tmp_path / "nk_diag_test").mkdir(exist_ok=True)
        mp.setattr(gpo.tempfile, "gettempdir", lambda: str(tmp_path / "nk_diag_test"))
        bv_ok = gpo.run_batch_verify({"lane_id": "la_bv", "with_mutation": True, "with_coverage": True, "strict_verify": True}, repo, "la_bv", "cid_bv")
        mp.setattr(gpo, "run_sandboxed_cmd", lambda *_a, **_kw: {"exit_code": 1, "timed_out": True, "stdout": "", "stderr": "to", "parsed_json": None})
        bv_to = gpo.run_batch_verify({"with_coverage": False, "with_mutation": False, "timeout": 15}, repo, "", "cid_bv")

    to_errs: List[bool] = []
    for bad_to in (True, "abc", 0, -5, float("nan")):
        try:
            gpo._parse_batch_timeout({"timeout_sec": bad_to})
            to_errs.append(False)
        except ValueError:
            to_errs.append(True)

    rsi_errs = [
        gpo._check_rsi_conflict_and_penalty({"epistemic_conflict": True}),
        gpo._check_rsi_conflict_and_penalty({"unmeasured_components": ["x"]}),
        gpo._check_rsi_conflict_and_penalty({"gaming_penalty": 1}),
        gpo._check_cert_tier_value("STATIC_PASS", True),
        gpo._check_cert_tier_value("STATIC_PASS", False),
        gpo._check_rsi_certification_fields({"certification_tier": "CERTIFIED_PASS", "status": "FAIL"}, True),
        gpo._check_rsi_scores({"g_hard": 0, "q_v2": 100.0}),
        gpo._check_rsi_scores({"g_hard": 1, "q_v2": 99.0}),
    ]
    cmd_checks = (
        hs._cmd_ast_guard({"targets": ["scripts/a.py"], "allowed_files": ["scripts/a.py"]}, repo, "la_1"),
        hs._cmd_pytest_isolated({"no_cache": True, "grid_tier": "T1", "pytest_args": "-q -m fast --maxfail=2", "with_coverage": True, "full_grid": True, "targets": ["tests/test_ok.py"]}, repo, "la_1"),
        hs._cmd_pytest_isolated({"use_evidence_cache": True}, repo, ""),
        hs._cmd_dast_sandbox({"verify_holdout": True, "sast_report": "s.json", "timeout_sec": 30}, repo, "la_1"),
        hs._cmd_dast_sandbox({"no_cache": True}, repo, ""),
        hs._cmd_rsi_convergence({"vibe_check": True, "rsi_profile": "code_rsi", "diff_aware": True}, repo, "la_1"),
        hs._cmd_rsi_convergence({"strict_verify": True}, repo, ""),
    )
    pa_chk = [hs._validate_pytest_args(x) is None for x in (None, "-q -m fast --maxfail=2", "--badflag", '-q "unclosed', "-m bad!")]
    af_chk = [hs._parse_clean_allowed_files(x) for x in ("", "a.py, b.py", ["c.py"], 123, ["-bad"])]
    dast_bad = [
        he._validate_dast_claims({"status": "FAIL", "passed": True}),
        he._validate_dast_claims({"status": "PASS", "passed": True, "profile": "builder"}),
        he._validate_dast_claims({"status": "PASS", "passed": True, "profile": "evaluator", "holdout_passed": True, "holdout_verification": {"executed": True, "passed": False}}),
        he._validate_dast_claims({"status": "PASS", "passed": True, "profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": True, "passed": True}, "sandbox_cleaned": False}),
        he._validate_dast_claims({"status": "PASS", "passed": True, "profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": True, "passed": True}, "timed_out": True}),
        he._validate_dast_claims({"status": "PASS", "passed": True, "profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": True, "passed": True}, "exit_code": 1}),
        he._validate_dast_claims({"status": "PASS", "passed": True, "profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": True, "passed": True}, "dast_passed": False}),
        he._validate_dast_claims({"status": "PASS", "passed": True, "profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": True, "passed": True}, "ast_guard": {"executed": True, "passed": True, "violations": 2}}),
    ]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tb, "TokenBroker", SimpleNamespace(evaluate_and_promote=lambda *a, **kw: {"status": "OK", "reason": "ok", "tier": "TIER_A"}))
        mp.setattr(hs.sys, "stdin", io.StringIO(json.dumps({"repo_root": str(repo), "conv_id": "c_wrk"})))
        mp.setattr(hs.sys, "stdout", io.StringIO())
        rc_bw = hs.run_broker_worker_dispatch()
        mp.setattr(hs.sys, "stdin", io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})))
        out_rpc = io.BytesIO()
        mp.setattr(hs.sys, "stdout", SimpleNamespace(buffer=out_rpc))
        req_list = hs._handle_rpc_request({"id": 1, "method": "tools/list"}, repo, hc, he)
        err_disp = hs._dispatch_rpc_tools_call(5, {"name": "boom"}, repo, SimpleNamespace(dispatch_tool_call=lambda *_a: (_ for _ in ()).throw(RuntimeError("x"))), he)
        mp.setattr(hs.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b'[1, 2]\n{"jsonrpc":"2.0","id":7,"method":"ping"}\n')))
        loop_out = io.BytesIO()
        mp.setattr(hs.sys, "stdout", SimpleNamespace(buffer=loop_out))
        hs._dispatch_rpc_loop(repo, hc, he)
        loop_txt = loop_out.getvalue().decode("utf-8")
    _ = cl_mod
    return [
        bv_ok["status"], bv_to["status"], to_errs, gpo._is_vacuous_mut_pass(vac_mut), gpo._has_hmac_sig(sig_rep),
        gpo._resolve_eff_mut_ok(True, True, vac_mut), gpo._effective_sast_ok(True, sig_rep, True),
        gpo._eval_probe_ok(0, {}, {"verdict": "PASS"}, dast_raw, True),
        bool(rsi_errs[0] and rsi_errs[1] and rsi_errs[2] and rsi_errs[3] and rsi_errs[4] is None and rsi_errs[5] and rsi_errs[6] and rsi_errs[7]),
        all(isinstance(c, list) and len(c) > 2 for c in cmd_checks), pa_chk, af_chk,
        all(x is not None for x in dast_bad), rc_bw, len(req_list["result"]["tools"]) >= 9, err_disp["result"]["isError"],
        "-32600" in loop_txt and '"id": 7' in loop_txt,
        he._normalize_status_and_tier("REQUIRES_HUMAN_TIER_C", "TIER_A"),
    ], [
        "OK", "ERROR", [True] * 5, True, True, False, True, True,
        True, True, [True, True, False, False, False], ["", "a.py,b.py", "c.py", None, None],
        True, 0, True, True, True, ("BLOCKED", "TIER_A"),
    ]


def _run_mcp_broker_and_exec_deep(tmp_path: Path, gpo: Any, hc: Any, he: Any, tb: Any, sgs: Any, cl_mod: Any, kp: Path) -> Tuple[List[Any], List[Any]]:
    b_repo = _make_g2_repo(tmp_path, "tb_b_deep")
    (b_repo / "tests").mkdir(exist_ok=True)
    (b_repo / "tests" / "test_b.py").write_text("def test_b(): pass\n", encoding="utf-8")
    (b_repo / ".staging" / "lanes" / "la_tb" / "tests").mkdir(parents=True, exist_ok=True)
    (b_repo / ".staging" / "lanes" / "la_tb" / "tests" / "test_b.py").write_text("def test_b(): pass\n", encoding="utf-8")
    (b_repo / ".staging" / "lanes" / "la_tb" / ".deleted_files.json").write_text("[]", encoding="utf-8")
    l0_dir = tmp_path / "l0_tb_hk" / "nk_hooks"
    l0_dir.mkdir(parents=True, exist_ok=True)
    l0_signed = sgs.sign_l0_gate_record({"brief_id": "IB-20261212-ABCDEF", "prompt_sha256": "a" * 64}, b_repo, "cid_tb", key_path=kp)
    (l0_dir / "l0_gate_cid_tb.json").write_text(json.dumps(l0_signed), encoding="utf-8")
    sgs.issue_session_grant(b_repo, "cid_tb", "a" * 64, "b" * 64, scope_prefixes=("tests/",), max_promotions=3, key_path=kp, l0_brief_id="IB-20261212-ABCDEF")
    stg_sha = gpo.resolve_slot_path_for_2pc(b_repo, lane_id="la_tb")
    stg_dir = b_repo / ".staging" / "lanes" / "la_tb"
    man_sha = tb.compute_staging_manifest_sha256(stg_dir, reject_symlinks=True, exclude_lanes=False)
    slot_body = {"conv_id": "cid_tb", "lane_id": "la_tb", "repo_hash12": gpo.repo_path_hash12(b_repo.resolve()), "accepted": True, "strict_verified": True, "staging_manifest_sha256": man_sha, "issued_at": time.time() - 5.0, "expires_at": time.time() + 600.0}
    slot_body["hmac_sha256"] = gpo.hmac.new(kp.read_bytes().strip(), gpo.canonical_json_bytes(slot_body), gpo.hashlib.sha256).hexdigest()
    stg_sha.parent.mkdir(parents=True, exist_ok=True)
    stg_sha.write_text(json.dumps(slot_body), encoding="utf-8")
    dast_rep = cl_mod.sign_report_payload("dast", {"status": "PASS", "passed": True, "profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": True, "passed": True}}, b_repo, man_sha, key_path=kp)
    rsi_rep = cl_mod.sign_report_payload("rsi", {"passed": True, "certification_tier": "CERTIFIED_PASS", "status": "CONVERGED_OPTIMAL", "g_hard": 1, "q_v2": 100.0}, b_repo, man_sha, key_path=kp)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_HOOKS_TEMP_DIR", str(l0_dir))
        mp.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(kp))
        mp.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "b_deep_led.jsonl"))
        mp.setattr(tb, "_verify_lane_ownership_if_needed", lambda *_a: None)
        mp.setattr(tb, "exec_in_win32_job", lambda *_a, **_k: (0, False, '{"status":"PROMOTED"}', ""))
        res_b = tb.TokenBroker.evaluate_and_promote(b_repo, "cid_tb", lane_id="la_tb", dast_report=dast_rep, rsi_report=rsi_rep, dry_run=False, git_sync=True, verify_baseline=True, keep_staging=True, grant_key_path=kp, gov_key_path=kp, report_key_path=kp)
        mp.setattr(tb, "run_golden_core_preswap_canary", lambda *_a, **_k: None)
        c_dir = b_repo / ".staging" / "scripts"
        c_dir.mkdir(parents=True, exist_ok=True)
        (c_dir / "x.py").write_text("X = 1\n", encoding="utf-8")
        res_c_pre = tb._verify_tier_c_pre_locks_and_hooks(b_repo, b_repo / ".staging", ["scripts/x.py"])
        res_c_can = tb._verify_unoverlaid_verifier_integrity(b_repo, b_repo / ".staging", ["scripts/x.py"])
        mp.setattr(gpo, "verify_oracle_lock_manifest", lambda *_a, **_k: {"passed": True})
        mp.setattr(gpo, "exec_in_win32_job", lambda *_a, **_k: (0, False, "pushed", ""))
        push_r = tmp_path / "push_ok_r"
        (push_r / "nk_tracking").mkdir(parents=True)
        mp.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "push_deep_led.jsonl"))
        mp.setenv("NK_GIT_PUSH_LEDGER_PATH", str(tmp_path / "push_ok_led.json"))
        sgs.issue_session_grant(push_r, "cid_po", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=2)
        push_res = gpo.execute_nk_git_push({"branch": "feat/ok", "dry_run": True}, push_r, "cid_po")
        bl_ok = gpo._verify_baseline_and_gov_lock(b_repo, stg_dir)
    rc_w32, to_w32, out_w32, _ = he.exec_in_win32_job([sys.executable, "-c", "print(repr({'ok': 1}).replace(chr(39), chr(34)))"], str(b_repo), he.build_clean_env(b_repo), 0, 5.0)
    parsed_w32 = he._parse_stdout_json(out_w32)
    abort_ok = False
    try:
        he._abort_unassigned_proc(SimpleNamespace(kill=lambda: None, wait=lambda timeout=None: None, stdin=None, stdout=None, stderr=None), "abort_test")
    except OSError:
        abort_ok = True
    bound_tr = he._bound_text("x" * 66000)
    rep_miss = he._load_and_verify_signed_report(b_repo, man_sha, tmp_path / "missing_rep.json", "dast", kp)
    rep_out = he._load_and_verify_signed_report(b_repo, man_sha, str(kp), "dast", kp)
    ext_chk = (tb._check_ext_auto_grant_allowed(b_repo, {"allowed_tier": "TIER_B_AUTO_EXT"}, "TIER_B"), tb._norm_rel_scope_str("./a//b/"), tb._norm_rel_scope_str("../x"))
    return [
        (res_b["status"], res_b.get("reason"), res_b["details"].get("quota_burned")), res_c_pre is None, res_c_can is None, push_res["status"], bl_ok,
        (rc_w32, to_w32, parsed_w32), abort_ok, "...[TRUNCATED]" in bound_tr, rep_miss[1] is not None, rep_out[1] is not None, ext_chk,
    ], [
        ("OK", "ok", True), True, True, "OK", None, (0, False, {"ok": 1}), True, True, True, True, ("tier_b_auto_ext_denied_on_hub", ("a/b/", True), ("", False)),
    ]


def _run_mcp_handlers_and_broker_edges(tmp_path: Path, repo: Path, gpo: Any, hc: Any, he: Any, tb: Any, sgs: Any) -> Tuple[List[Any], List[Any]]:
    cl_mod = importlib.import_module("_internal.nk_common.command_ledger")
    kp = tmp_path / "hc_k.key"
    kp.write_bytes(b"h" * 32)
    (repo / "nk_tracking" / "governance_lock.json").unlink(missing_ok=True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(kp))
        mp.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))
        mp.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "hc_led.jsonl"))
        mp.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))
        mp.setenv("NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(kp))
        mp.setenv("NK_COMMIT_TRAIN_DIR", str(tmp_path / "hc_ct"))
        mp.setattr(hc, "run_sandboxed_cmd", lambda cmd, *_a, **_kw: {"exit_code": 0, "timed_out": False, "stdout": '{"ok":1}', "stderr": "", "parsed_json": {"ok": 1}})
        sgs.issue_session_grant(repo, "cid_hc", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=3)
        calls = (
            hc.dispatch_tool_call("unknown_tool", {}, repo)["status"],
            hc.dispatch_tool_call("nk_preflight_status", {"repo_root": "../esc"}, repo)["status"],
            hc.dispatch_tool_call("nk_preflight_status", {"action": "grant_status", "conv_id": "cid_hc"}, repo)["status"],
            hc.dispatch_tool_call("nk_preflight_status", {"action": "conflicts", "plans_json": [{"lane_id": "l1"}]}, repo)["status"],
            hc.dispatch_tool_call("nk_preflight_status", {"action": "status"}, repo)["status"],
            hc.dispatch_tool_call("nk_lane_ops", {"action": "list"}, repo)["status"],
            hc.dispatch_tool_call("nk_lane_ops", {"action": "claim", "conv_id": "cid_hc", "lane_id": "l1", "claim_secret": "sec"}, repo)["status"],
            hc.dispatch_tool_call("nk_lane_ops", {"action": "register", "conv_id": "cid_hc", "lane_id": "l1", "force": True}, repo)["status"],
            hc.dispatch_tool_call("nk_verify_nvme", {"action": "ast_guard", "conv_id": "cid_hc"}, repo)["status"],
            hc.dispatch_tool_call("nk_verify_nvme", {"action": "bogus"}, repo)["status"],
            hc.dispatch_tool_call("nk_verify_nvme", {"action": "ast_guard", "timeout_sec": -1}, repo)["status"],
            hc.dispatch_tool_call("nk_tensor_rsi_step", {"step": "status"}, repo)["status"],
            hc.dispatch_tool_call("nk_tensor_rsi_step", {"step": "propose", "conv_id": "cid_hc", "input": {"approved_reduction": True, "x": 1}}, repo)["status"],
            hc.dispatch_tool_call("nk_tensor_rsi_step", {"step": "bad"}, repo)["status"],
            hc.dispatch_tool_call("nk_session_grant_control", {"action": "status", "conv_id": "cid_hc"}, repo)["status"],
            hc.dispatch_tool_call("nk_session_grant_control", {"action": "revoke", "conv_id": "cid_hc"}, repo)["status"],
            hc.dispatch_tool_call("nk_session_grant_control", {"action": "bad"}, repo)["status"],
            hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_status", "conv_id": "cid_hc"}, repo)["status"],
            hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "handoff_checkpoint", "conv_id": "cid_hc", "lane_id": "l1"}, repo)["status"],
            hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "bad"}, repo)["status"],
            hc.dispatch_tool_call("nk_staging_and_scribe", {"action": "quarantine", "conv_id": "cid_hc"}, repo)["status"],
            hc.dispatch_tool_call("nk_staging_and_scribe", {"action": "registry_sync", "conv_id": "cid_hc", "lane_id": "l_ok"}, repo)["status"],
            hc.dispatch_tool_call("nk_staging_and_scribe", {"action": "registry_sync", "conv_id": "cid_hc", "lane_id": "../bad"}, repo)["status"],
            hc.dispatch_tool_call("nk_staging_and_scribe", {"action": "bad"}, repo)["status"],
        )
        sgs.issue_session_grant(repo, "cid_q", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=3)
        q_init = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_init", "conv_id": "cid_q", "pending_lanes": ["lq1", "lq2"]}, repo)["status"]
        q_adv = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_advance", "conv_id": "cid_q", "lane_id": "lq1"}, repo)["status"]
        q_pc = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_pause_compact", "conv_id": "cid_q"}, repo)["status"]
        q_rc = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_resume_compact", "conv_id": "cid_q"}, repo)["status"]
        q_pt = hc.dispatch_tool_call("nk_queue_and_handoff", {"action": "queue_pause", "conv_id": "cid_q"}, repo)["status"]

        red_repo = _make_g2_repo(tmp_path, "tb_red")
        (red_repo / ".staging" / "nk_tracking").mkdir(parents=True, exist_ok=True)
        (red_repo / ".staging" / "nk_tracking" / "oracle_lock.json").write_text("{}", encoding="utf-8")
        tb_red = tb.TokenBroker.evaluate_and_promote(red_repo, "cid_tb", dry_run=True, grant_key_path=kp, gov_key_path=kp, report_key_path=kp)
        a_repo = _make_g2_repo(tmp_path, "tb_a")
        (a_repo / ".staging" / "docs").mkdir(parents=True, exist_ok=True)
        (a_repo / ".staging" / "docs" / "n.md").write_text("# hi\n", encoding="utf-8")
        tb_a = tb.TokenBroker.evaluate_and_promote(a_repo, "cid_tb", dry_run=True, grant_key_path=kp, gov_key_path=kp, report_key_path=kp)
        empty_r = _make_g2_repo(tmp_path, "tb_e")
        tb_e = tb.TokenBroker.evaluate_and_promote(empty_r, "cid_tb", dry_run=True, grant_key_path=kp, gov_key_path=kp, report_key_path=kp)

        ad_b = he.adapt_broker_receipt(repo, {"status": "TIER_REDLINE_BLOCKED", "reason": "red"}, conv_id="cid_hc")
        ad_ok = he.adapt_broker_receipt(repo, {"status": "OK", "ledger_seq": 2, "ledger_record_hash": "a" * 64, "details": {"dry_run": True}}, conv_id="cid_hc")
        bad_gov = tmp_path / "bad_gov.json"
        bad_gov.write_text("{bad", encoding="utf-8")
        gov_c = hc._check_single_gov_lock_header(bad_gov)
        bad_gov.write_text(json.dumps({"files": {}, "combined_sha256": "bad"}), encoding="utf-8")
        gov_s = hc._check_single_gov_lock_header(bad_gov)
        hc_more = (
            hc._require_valid_conv_id("bad cid!", "nk_lane_ops", repo)["status"],
            hc._collect_lane_input({"owner_cid": "cid_o"}, "cid_hc")["owner_cid"],
            hc._check_lane_ops_policy({"lane_id": "l1", "input": {"lane_id": "l2"}}, repo, "cid_hc", "l1")[0]["status"],
            hc._validate_lane_ops_request({"action": "bogus"}, repo, "cid_hc")[1]["status"],
            hc._resolve_clamped_max_promotions({"max_promotions": 1}, {"max_promotions": 5}),
            hc.dispatch_tool_call("nk_verify_nvme", {"action": "batch_verify", "conv_id": "cid_hc", "with_coverage": False}, repo)["status"],
            hc.dispatch_tool_call("nk_verify_nvme", {"action": "ast_guard", "timeout_sec": True}, repo)["reason"],
            hc.dispatch_tool_call("nk_tensor_rsi_step", {"step": "propose", "conv_id": "cid_hc", "input": '{"approved_reduction": true, "k": 2}'}, repo)["status"],
            hc.dispatch_tool_call("nk_staging_and_scribe", {"action": "dry_run_promote", "conv_id": "cid_hc"}, repo)["status"],
            hc.dispatch_tool_call("nk_staging_and_scribe", {"action": "quarantine", "conv_id": "bad!"}, repo)["status"],
            hc.dispatch_tool_call("nk_promote_and_refreeze", {"conv_id": "bad!"}, repo)["status"],
            hc.dispatch_tool_call("nk_git_push", {"conv_id": "bad!"}, repo)["status"],
        )
        got_deep, exp_deep = _run_mcp_broker_and_exec_deep(tmp_path, gpo, hc, he, tb, sgs, cl_mod, kp)
    _ = cl_mod
    return [
        calls, (q_init, q_adv, q_pc, q_rc, q_pt),
        tb_red["status"], tb_a["status"], tb_a["reason"], tb_e["reason"],
        (ad_b["status"], ad_b["tier"], ad_ok["status"], ad_ok["ledger_seq"]),
        gov_c.startswith("governance_lock_corrupt:"), gov_s, hc_more,
        tb._scope_covers_all_paths(["scripts/"], ["scripts/a.py"]),
        tb._scope_covers_all_paths(["scripts/"], ["tests/a.py"]) is not None,
        tb._verify_tier_c_grant_capability({"allowed_tier": "TIER_B"}, {}) is not None,
        tb._verify_tier_c_grant_capability({"allowed_tier": "TIER_ALL"}, {"broker_eligible": True}) is None,
        tb._parse_broker_stdout("bad") == {},
        *got_deep,
    ], [
        ("DENIED", "DENIED", "OK", "OK", "OK", "OK", "OK", "DENIED", "OK", "DENIED", "DENIED", "OK", "OK", "DENIED", "OK", "OK", "DENIED", "OK", "OK", "DENIED", "OK", "OK", "DENIED", "DENIED"),
        ("OK", "OK", "OK", "OK", "OK"),
        "BLOCKED", "OK", "dry_run_6_proofs_passed", "empty_staging",
        ("BLOCKED", "TIER_REDLINE", "OK", 2), True, "governance_lock_invalid_schema",
        ("DENIED", "cid_o", "DENIED", "DENIED", 1, "ERROR", "invalid_timeout", "OK", "OK", "DENIED", "DENIED", "DENIED"),
        None, True, True, True, True,
        *exp_deep,
    ]


def _run_sovereign_mcp_framing_and_rpc(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_common import oracle_lock as ol
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he

    mcp = load_nk_script_module("nk_sovereign_mcp")
    repo1, kp1 = _setup_light_mcp_repo(tmp_path, "mcp_f1")
    finder = mcp._AntiStagingFinder()

    err_flags: List[bool] = []
    for fn_call in (
        lambda: finder.find_spec("evil", [str(repo1 / ".staging")]),
        lambda: json.loads('{"a":1,"a":2}', object_pairs_hook=mcp._no_dup_hook),
        lambda: mcp._verify_self_integrity(repo1, repo1 / ".staging"),
        lambda: mcp._parse_cl_header_val(b"0"),
        lambda: mcp._read_lsp_headers(io.BytesIO(b""), b"X-Hdr: 1"),
        lambda: mcp._read_exact_body(io.BytesIO(b"{bad"), 4),
    ):
        try:
            fn_call()
            err_flags.append(False)
        except (ImportError, ValueError, RuntimeError, EOFError, mcp._RpcFramingError):
            err_flags.append(True)

    with pytest.MonkeyPatch.context() as mp:
        for ek, ev in (("NK_GOVERNANCE_HMAC_KEY_PATH", kp1), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", kp1), ("NK_SESSION_GRANT_HMAC_KEY_PATH", kp1), ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", kp1), ("NK_COMMAND_LEDGER_PATH", tmp_path / "mcp_f1_led.jsonl"), ("LOCALAPPDATA", tmp_path / "mcp_f1_lapp")):
            mp.setenv(ek, str(ev))
        mcp._verify_self_integrity(repo1, repo1 / "scripts")
        cl_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8")
        in_buf = io.BytesIO(f"Content-Length: {len(cl_body)}\r\nX-Hdr: 1\r\n\r\n".encode("ascii") + cl_body + b'{"jsonrpc":"2.0","id":2}\n')
        out_buf = io.BytesIO()
        mp.setattr(mcp.sys, "stdin", SimpleNamespace(buffer=in_buf))
        mp.setattr(mcp.sys, "stdout", SimpleNamespace(buffer=out_buf))
        m1, f1 = mcp._read_rpc_message()
        m2, f2 = mcp._read_rpc_message()
        m3, f3 = mcp._read_rpc_message()
        mcp._write_rpc_message({"ok": True}, True)

        lock_p = repo1 / "nk_tracking" / "governance_lock.json"
        orig_lock = lock_p.read_text(encoding="utf-8")
        lock_p.write_text(json.dumps({"files": {"nk_sovereign_mcp.py": "0" * 64}, "combined_sha256": "bad"}), encoding="utf-8")
        comb_err = False
        try:
            mcp._load_gov_lock_files(repo1)
        except RuntimeError as exc:
            comb_err = "combined_sha256" in str(exc)
        (repo1 / "nk_genome").mkdir(exist_ok=True)
        ol.write_oracle_lock_manifest(lock_p, repo1 / "scripts", {r: ol.compute_lf_sha256(repo1 / "scripts" / r) for r in mcp._REQUIRED_LOCK_FILES}, sign_hmac=True, hmac_key_path=kp1)
        untracked_err = False
        try:
            mcp._verify_self_integrity(repo1, repo1 / "scripts")
        except RuntimeError as exc:
            untracked_err = "C4_UNTRACKED_TCB_FILE" in str(exc)
        lock_p.write_text(orig_lock, encoding="utf-8")

        r_inval = mcp._handle_rpc_request({"id": 1, "method": 123}, repo1, SimpleNamespace(), SimpleNamespace())
        r_init = mcp._handle_rpc_request({"id": 1, "method": "initialize", "params": {}}, repo1, hc, he)
        r_ping = mcp._handle_rpc_request({"id": 2, "method": "ping"}, repo1, hc, he)
        r_notif = mcp._handle_rpc_request({"method": "notifications/initialized"}, repo1, hc, he)
        r_unk = mcp._handle_rpc_request({"id": 3, "method": "nope"}, repo1, hc, he)
        r_call = mcp._handle_rpc_request({"id": 4, "method": "tools/call", "params": {"name": "nk_session_grant_control", "arguments": {"action": "status", "conv_id": "c_rpc"}}}, repo1, hc, he)

        orig_path, orig_meta = list(sys.path), list(sys.meta_path)
        try:
            in_main = io.BytesIO(b'bad_frame\n{"jsonrpc":"2.0","id":9,"method":"ping"}\n')
            out_main = io.BytesIO()
            mp.setattr(mcp.sys, "stdin", SimpleNamespace(buffer=in_main))
            mp.setattr(mcp.sys, "stdout", SimpleNamespace(buffer=out_main))
            mp.setattr(mcp.sys, "stderr", io.StringIO())
            mp.setattr(mcp, "__file__", str(repo1 / "scripts" / "nk_sovereign_mcp.py"))
            mp.setattr(mcp.sys, "argv", ["nk_sovereign_mcp.py", "--repo-root", str(repo1)])
            rc_ok = mcp.main()
            mp.setattr(mcp.sys, "argv", ["nk_sovereign_mcp.py", "--repo-root", str(tmp_path / "missing_repo")])
            rc_bad = mcp.main()
            main_lines = [json.loads(ln) for ln in out_main.getvalue().decode("utf-8").splitlines() if ln.strip()]
        finally:
            sys.path[:] = orig_path
            sys.meta_path[:] = orig_meta

    got_diag, exp_diag = _run_mcp_diag_and_worker_edges(tmp_path, mcp, repo1, kp1, ol)
    got = [
        mcp._is_staging_path(repo1 / ".staging" / "x.py"), mcp._is_staging_path(""),
        finder.find_spec("json", None) is None, mcp._has_reparse_chain(Path("")),
        err_flags, comb_err, untracked_err,
        m1["id"], f1, m2["id"], f2, m3, f3, b"Content-Length:" in out_buf.getvalue(),
        (r_inval or {}).get("error", {}).get("code"), r_init["result"]["serverInfo"]["name"],
        r_ping["result"], r_notif, r_unk["error"]["code"], r_call["result"]["structuredContent"]["status"],
        rc_ok, rc_bad, main_lines[0]["error"]["code"], main_lines[1]["id"],
        *got_diag,
    ]
    exp = [
        True, False, True, True, [True] * 6, True, True,
        1, True, 2, False, None, False, True,
        -32600, "nk-sovereign-mcp", {}, None, -32601, "OK", 0, 1, -32700, 9,
        *exp_diag,
    ]
    return got, exp


def _run_sovereign_mcp_broker_and_git_push(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_common import session_grant_store as sgs
    from _internal import nk_sovereign_mcp as gpo
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he, rpc_transport as hs, token_broker as tb

    repo = _make_g2_repo(tmp_path, "hs_repo")
    stg_d = tmp_path / "toctou_stg"
    stg_d.mkdir()
    (stg_d / "a.txt").write_text("hi", encoding="utf-8")
    t_mis = tb._verify_staging_toctou_locked(tmp_path, "c", "l", "TIER_A", {"stg_dir": stg_d, "stg_sha": "0" * 64, "excl_lanes": False}, None)

    with pytest.MonkeyPatch.context() as mp:
        for ev, fn in (("LOCALAPPDATA", "lapp"), ("NK_SESSION_GRANT_HMAC_KEY_PATH", "s.key"), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", "r.key"), ("NK_GIT_PUSH_LEDGER_PATH", "led.json"), ("NK_COMMAND_LEDGER_PATH", "hs_led.jsonl"), ("NK_HOOKS_TEMP_DIR", "hk_tmp/nk_hooks")):
            mp.setenv(ev, str(tmp_path / fn))
        mp.setattr(he, "run_sandboxed_cmd", lambda *_a, **_k: {"exit_code": 1, "parsed_json": None, "stderr": "worker crash", "stdout": ""})

        h12, key_b, led_p = gpo.repo_path_hash12(repo.resolve()), b"k" * 32, tmp_path / "led.json"
        push_ok = all(gpo._reserve_push_ledger_slot(h12, led_p, key_b, {"ts": time.time(), "conv_id": "c1"}) is None for _ in range(3))
        cb_err = gpo._check_push_circuit_breaker(h12, led_p, key_b)
        sgs.issue_session_grant(repo, "cid_gpo", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=2)
        prot_den = gpo.execute_nk_git_push({"branch": "main", "force": True}, repo, "cid_gpo")["reason"]
        fp_chk = [gpo._is_force_protected_branch(b) for b in ("refs/heads/main", "refs/heads/release/v1", "heads/master", "refs/tags/v1.0", "tags/v1", "refs/remotes/origin/main", "feat/ok")]
        inv_br = [gpo.execute_nk_git_push({"branch": b}, repo, "cid_gpo")["reason"] for b in ("refs/heads/main", "a//b", "feat.lock")]
        inv_fl = [gpo.execute_nk_git_push({"branch": "feat/ok", "force": "false"}, repo, "cid_gpo")["reason"], gpo.execute_nk_git_push({"branch": "feat/ok", "dry_run": "true"}, repo, "cid_gpo")["reason"]]
        (repo / "nk_tracking" / "oracle_lock.json").write_text(json.dumps({"files": {"missing.py": "0" * 64}, "combined_sha256": "0" * 64}), encoding="utf-8")
        lock_den = gpo.execute_nk_git_push({"branch": "feat/ok"}, repo, "cid_gpo")["reason"]

        got_batch, exp_batch = _run_mcp_batch_and_rpc_edges(tmp_path, repo, gpo, hs, he, hc, tb)
        got_hc, exp_hc = _run_mcp_handlers_and_broker_edges(tmp_path, repo, gpo, hc, he, tb, sgs)
        got = [
            gpo._validate_push_auth(repo, "default_1")["reason"],
            gpo._validate_remote_and_branch({"remote": "-bad", "branch": "main"}, repo, {})[2],
            gpo._build_git_push_flags({"dry_run": True, "set_upstream": True, "push_tags": True}, True),
            cb_err, prot_den, fp_chk, inv_br, inv_fl, lock_den, push_ok,
            bool(hs._resolve_confined_repo_root({"repo_root": "../esc"}, repo)[1] and hs._resolve_confined_repo_root({"repo_root": str(tmp_path / "nope")}, repo)[1]),
            all(hs._validate_verify_args(a, p) is not None for a, p in (("ast_guard", {"targets": ["-bad"]}), ("pytest_isolated", {"grid_tier": "T9"}), ("dast_sandbox", {"dast_profile": "bad"}))),
            he._normalize_status_and_tier("TIER_REDLINE_BLOCKED", "unknown"),
            he.run_token_broker_worker(repo, conv_id="cid_hs1")["status"],
            hc._handle_preflight_status({"action": "bogus"}, repo, "cid_hs1")["reason"],
            hc._handle_session_grant_control({"action": "issue"}, repo, "cid_hs1")["reason"],
            "grant_invalid" in hc._handle_queue_and_handoff({"action": "queue_advance", "lane_id": "l1"}, repo, "cid_hs1")["reason"],
            "TIER_ALL" in str(tb._check_grant_tier_and_quota({"grant": {"allowed_tier": "TIER_B"}, "remaining_promotions": 1}, "TIER_C")),
            tb._check_grant_tier_and_quota({"grant": {"allowed_tier": "TIER_ALL"}, "remaining_promotions": 0}, "TIER_C"),
            tb._resolve_finalize_outcome("TIER_B", 0, "", False, False),
            tb._resolve_finalize_outcome("TIER_A", 0, "", False, False),
            tb._parse_broker_stdout('{"status":"OK"}'),
            tb._read_head_seq_if_present(tmp_path / "no_ct"),
            t_mis["reason"],
            *got_batch, *got_hc,
        ]
    exp = [
        "missing_or_invalid_conv_id", "GIT_PUSH_INVALID_REMOTE",
        ["--dry-run", "--set-upstream", "--force-with-lease", "--tags"], "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED",
        "GIT_PUSH_FORCE_PROTECTED_BRANCH_DENIED", [True, True, True, True, True, True, False],
        ["GIT_PUSH_INVALID_OR_DETACHED_BRANCH"] * 3, ["GIT_PUSH_INVALID_FLAG"] * 2,
        "GIT_PUSH_LOCK_DRIFT_DENIED", True,
        True, True, ("BLOCKED", "TIER_REDLINE"), "ERROR",
        "unsupported_action:bogus", "grant_issue_forbidden_in_mcp", True,
        True, "promotions_exhausted", (True, 1, "ERROR", "tier_quota_consume_failed"),
        (False, 0, "OK", "ok"), {"status": "OK"}, None, "staging_toctou_mismatch",
        *exp_batch, *exp_hc,
    ]
    return got, exp


def test_g2_fast_sovereign_mcp_framing_broker_and_git_push(tmp_path: Path) -> None:
    """[C-076][C-082] Verify nk_sovereign_mcp framing/TCB/RPC, git_push_ops circuit breaker, token_broker, and handlers."""
    got_rpc, exp_rpc = _run_sovereign_mcp_framing_and_rpc(tmp_path)
    got_brk, exp_brk = _run_sovereign_mcp_broker_and_git_push(tmp_path)
    assert got_rpc == exp_rpc
    assert got_brk == exp_brk


def _run_transcript_tools_cli_and_grounding(tmp_path: Path, repo: Path, ee: Any, lc: Any, og: Any, brain_d: Path) -> Tuple[List[Any], List[Any]]:
    ntt_fac = importlib.import_module("nk_transcript_tools")
    gr_r = _make_g2_repo(tmp_path, "gr_tt")
    (gr_r / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (gr_r / "tests" / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
    (gr_r / "scripts" / "real_ok.py").write_text("X = 1\n", encoding="utf-8")
    (gr_r / ".agents").mkdir(exist_ok=True)
    (gr_r / ".agents" / "a.md").write_text("# a\n", encoding="utf-8")
    (gr_r / ".github").mkdir(exist_ok=True)
    (gr_r / ".github" / "w.yml").write_text("name: w\n", encoding="utf-8")
    (gr_r / "nk_tracking" / "benchmark_suite").mkdir(parents=True, exist_ok=True)
    (gr_r / "nk_tracking" / "benchmark_suite" / "b1.json").write_text("{}", encoding="utf-8")
    (gr_r / "nk_genome" / "G.md").write_text("# G\n", encoding="utf-8")
    (gr_r / "nk_genome" / "modules").mkdir(parents=True, exist_ok=True)
    (gr_r / "nk_genome" / "modules" / "m.md").write_text("# m\n", encoding="utf-8")
    (gr_r / "nk_genome" / "shards").mkdir(parents=True, exist_ok=True)
    (gr_r / "nk_genome" / "shards" / "s.md").write_text("# s\n", encoding="utf-8")
    (gr_r / "nk_genome" / "configs" / "tensor_rsi").mkdir(parents=True, exist_ok=True)
    (gr_r / "nk_genome" / "configs" / "saturation_thresholds.json").write_text("{}", encoding="utf-8")
    (gr_r / "nk_genome" / "configs" / "tensor_rsi" / "t1.json").write_text("{}", encoding="utf-8")
    (gr_r / ".staging" / "lanes" / "lane_gr" / "scripts").mkdir(parents=True, exist_ok=True)
    (gr_r / ".staging" / "lanes" / "lane_gr" / "scripts" / "lane_m.py").write_text("Y = 1\n", encoding="utf-8")
    man_p = gr_r / "nk_genome" / "nk_registry_manifest.json"
    man_p.write_text(json.dumps({"scripts_index": {"scripts/real_ok.py": {}}}), encoding="utf-8")
    idx_p = gr_r / "nk_tracking" / "internal_integrity_index.json"
    idx_p.write_text(json.dumps({"files": {"_internal/x.py": "h"}, "modules": ["schemas/s.py"], "top.py": "h"}), encoding="utf-8")
    lock_p = gr_r / "nk_tracking" / "oracle_lock.json"
    ol_g, ol_grc = og.handle_oracle_lock("create", gr_r / "tests", lock_p)

    rep_ok = gr_r / "rep_ok.md"
    rep_ok.write_text("Usa `scripts/real_ok.py` e modulo rimosso fake_ghost.py.\n", encoding="utf-8")
    rep_bad = gr_r / "rep_bad.md"
    rep_bad.write_text("Esegui `scripts/ghost_missing.py` e `scripts/_internal/nope.py`.\n", encoding="utf-8")
    g_miss = og.verify_report_grounding(gr_r / "no_rep.md")
    g_ok = og.verify_report_grounding(rep_ok, manifest_path=man_p, lane_id="lane_gr")
    g_bad = og.verify_report_grounding(rep_bad, lane_id="lane_gr")
    neg_py = og._is_explicitly_negated_script_mention("python scripts/fake.py", 7, 22, "fake.py")
    neg_rm = og._is_explicitly_negated_script_mention("modulo rimosso fake.py", 15, 22, "fake.py")

    many_b = tmp_path / "many_brain"
    for idx_b in range(27):
        (many_b / f"d_{idx_b}" / ".system_generated" / "logs").mkdir(parents=True)
    sub_tp = many_b / "d_0" / ".system_generated" / "logs" / "transcript.jsonl"
    sub_tp.write_text(json.dumps({"type": "USER_INPUT", "content": "AGENT ROLE: subagent"}) + "\n", encoding="utf-8")
    disc_sub = lc.discover_active_main_transcript(many_b, max_age_seconds=3600.0)

    cli_rcs: List[int] = []
    with contextlib.redirect_stdout(io.StringIO()):
        for argv in (
            ["locate", "--conversation-id", "main_cid", "--brain-dir", str(brain_d)],
            ["compliance", "--conversation-id", "main_cid", "--brain-dir", str(brain_d)],
            ["compliance", "--conversation-id", "no_cid", "--brain-dir", str(brain_d)],
            ["evidence", "--conversation-id", "no_cid", "--brain-dir", str(brain_d), "--message", "ok"],
            ["oracle-lock", "verify", "--root", str(gr_r), "--lock-file", "nk_tracking/oracle_lock.json"],
            ["report-conflict", "--root", str(gr_r), "--test-a", "a", "--test-b", "b"],
            ["lint-ears", "--text", "1. QUANDO x, IL SISTEMA DEVE y."],
            ["verify-grounding", "--report", str(rep_ok), "--manifest", str(man_p)],
            ["lint-ste100", "--text", "Frase corta.", "--strict"],
            ["lint-prompt", "--text", "procedi"],
        ):
            cli_rcs.append(ee.main(argv))
        fac_rc = ntt_fac.main(["lint-prompt", "--text", "procedi"])

    return [
        ol_grc, "../nk_genome/configs/tensor_rsi/t1.json" in ol_g.get("hashes", ol_g.get("files", {})) or ol_g["passed"],
        g_miss["status"], g_ok["passed"], g_bad["passed"], neg_py, neg_rm,
        disc_sub == sub_tp, cli_rcs, fac_rc,
    ], [
        0, True, "MISSING_REPORT", True, False, False, True,
        True, [0, 1, 2, 0, 0, 0, 0, 0, 0, 0], 0,
    ]


def _run_transcript_tools_deep_edges(tmp_path: Path, repo: Path, ee: Any) -> Tuple[List[Any], List[Any]]:
    lc = importlib.import_module("_internal.nk_transcript_tools.locate_and_compliance")
    og = importlib.import_module("_internal.nk_transcript_tools.oracle_and_grounding")
    brain_d = tmp_path / "brain_tt"
    (brain_d / "main_cid" / ".system_generated" / "logs").mkdir(parents=True)
    tp_main = brain_d / "main_cid" / ".system_generated" / "logs" / "transcript.jsonl"
    tp_full = tp_main.parent / "transcript_full.jsonl"
    tp_main.write_text("\n".join((
        json.dumps({"type": "USER_INPUT", "content": "start"}),
        "{bad_json",
        json.dumps({"type": "PLANNER_RESPONSE", "content": "meta-prompt", "truncated_fields": ["content"], "tool_calls": [
            {"name": "read_file", "id": "r1", "args": "{bad"},
            {"name": "manage_task", "id": "p1", "arguments": {"Action": "status"}},
            {"name": "manage_task", "id": "p2", "arguments": {"Action": "status"}},
            {"name": "ask_question", "id": "aq1", "arguments": {}},
            {"name": "send_message", "id": "sm1", "arguments": {"Message": "x" * 1850}},
            {"name": "write_file", "id": "wf1", "arguments": {"Path": "scripts/ext.py"}},
            {"name": "run_command", "id": "rc1", "arguments": {"CommandLine": "python scripts/a.py && Set-Content 'NK Proget/Online/x.py' a"}},
        ]}),
        json.dumps({"type": "PLANNER_RESPONSE", "step_index": 9, "truncated_fields": ["content"], "tool_calls": [{"name": "invoke_subagent", "id": "is1", "arguments": {}}]}),
        json.dumps({"type": "TOOL_RESULT", "tool_results": [{"call_id": "r1"}], "status": "ERROR", "output": "FileNotFoundError: missing.py"}),
        json.dumps({"type": "TOOL_RESULT", "tool_results": [{"call_id": "r2"}], "status": "ERROR", "output": "FileNotFoundError: x.py"}),
    )) + "\n", encoding="utf-8")
    tp_full.write_text("\n".join((
        json.dumps({"type": "USER_INPUT", "content": "start"}),
        "{bad_full",
        json.dumps({"type": "PLANNER_RESPONSE", "content": "line hydrated", "tool_calls": [
            {"name": "read_file", "id": "r1", "arguments": {"path": "missing.py"}},
            {"name": "manage_task", "id": "p1", "arguments": {"Action": "status"}},
            {"name": "manage_task", "id": "p2", "arguments": {"Action": "status"}},
            {"name": "ask_question", "id": "aq1", "arguments": {}},
            {"name": "send_message", "id": "sm1", "arguments": {"Message": "x" * 1850}},
            {"name": "write_file", "id": "wf1", "arguments": {"Path": "scripts/ext.py"}},
            {"name": "run_command", "id": "rc1", "arguments": {"CommandLine": "python scripts/a.py && Set-Content 'NK Proget/Online/x.py' a"}},
        ]}),
        json.dumps({"type": "PLANNER_RESPONSE", "step_index": 9, "content": "step hydrated", "tool_calls": [{"name": "invoke_subagent", "id": "is1", "arguments": {}}]}),
    )) + "\n", encoding="utf-8")

    disc_p = lc.discover_active_main_transcript(brain_d, max_age_seconds=3600.0)
    steps_t = lc.count_transcript_steps(tp_main)
    recs_after = lc.load_transcript_records(tp_main, only_after_last_turn=True, hydrate_truncated=True)
    comp_res = lc.analyze_compliance(tp_main)
    loc_ok, rc_loc = lc.locate_transcript(conversation_id="main_cid", brain_dir=brain_d)
    loc_miss, rc_miss = lc.locate_transcript(None, None, brain_d)
    ste_txt = "---\ntitle: x\n---\n```py\nignored\n```\n<!-- multi\nline -->\n<yaml_metadata_card>\nk: v\n</yaml_metadata_card>\nFrase buona.\nTesto \u2014 inciso sbagliato con tante " + " ".join(["parola"] * 35) + ".\n"
    ste_res = og.verify_ste100_compliance(ste_txt)
    conf_p, conf_rc = og.handle_report_conflict(repo, "t1", "t2", lane_id="lane_c1")
    ol_res, ol_rc = og.handle_oracle_lock("create", repo / "tests", repo / "nk_tracking" / "oracle_lock.json")
    _, ol_vrc = og.handle_oracle_lock("verify", repo / "tests", repo / "nk_tracking" / "oracle_lock.json")
    ears_res = ee.lint_ears_requirements("1. QUANDO x, IL SISTEMA DEVE rispondere.\n2. Requisito rotto.")
    got_cg, exp_cg = _run_transcript_tools_cli_and_grounding(tmp_path, repo, ee, lc, og, brain_d)
    return [
        ee.is_read_file_output("x", "read_file"),
        ee.extract_command_exit_code("Command exited with code 0.", "run_command"),
        ee.extract_command_exit_code("Command exited with code 0.", "read_file"),
        ee.lint_prompt_text("procedi", mode="auto")[1],
        ears_res["passed"], len(ears_res["valid_count"] if isinstance(ears_res["valid_count"], list) else [ears_res["valid_count"]]),
        ee._unwrap_mcp_payload("bad"), ee._extract_mcp_receipt_json("   "),
        disc_p == tp_main, steps_t[0] >= 4, len(recs_after) == 4 and recs_after[0].get("content") == "line hydrated" and recs_after[1].get("content") == "step hydrated",
        comp_res["blind_read_errors"] >= 1 and comp_res["polling_list_calls"] >= 1 and comp_res["oversized_swarm_messages"] >= 1 and comp_res["external_writes_outside_staging"] >= 1, rc_loc, rc_miss,
        lc._is_unstage_external_cmd_write("Set-Content 'NK Proget/Online/x.py' a"),
        lc._is_unstage_external_cmd_write("cat 'NK Proget/Online/x.py'"),
        og.clean_tool_path(None), og.clean_tool_str(None), og.clean_tool_str("'abc'"),
        og.extract_tool_name("bad"), og.extract_tool_args({"arguments": "{bad"}),
        og._pop_correlated_tool_call([], {}), og.classify_transcript_record("bad"),
        ste_res["passed"], ste_res["violations_count"] >= 2,
        conf_rc, conf_p["lane_id"], ol_rc, ol_res["passed"], ol_vrc,
        *got_cg,
    ], [
        True, 0, None, 0, False, 1, None, None,
        True, True, True, True, 0, 2, True, False,
        "", "", "abc", "", {}, {}, "OTHER", False, True, 0, "lane_c1", 0, True, 0,
        *exp_cg,
    ]


def _run_transcript_evidence_hmac_and_fsm(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_common import command_ledger as cl
    from _internal import nk_transcript_tools as ee

    repo = _make_g2_repo(tmp_path, "repo_ev")
    kp = tmp_path / "ee.key"
    kp.write_bytes(b"e" * 32)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))
        rec_ok = cl.sign_report_payload("mcp", {"tool_name": "nk_promote_and_refreeze", "status": "OK", "exit_code": 0, "passed": True, "details": {"ast_guard_validator": "ok", "win32_2pc_engine": "ok", "verdict": "CONVERGED_OPTIMAL"}}, repo)
        tp = tmp_path / "tp_mcp.jsonl"
        tp.write_text("\n".join((
            json.dumps({"type": "USER_INPUT", "content": "Run promotion"}),
            json.dumps({"type": "TOOL_CALL", "toolName": "call_mcp_tool", "toolCallId": "tc1", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_promote_and_refreeze"}}),
            json.dumps({"type": "TOOL_RESULT", "toolCallId": "tc1", "output": json.dumps(rec_ok)}),
        )) + "\n", encoding="utf-8")
        ev_ok, code_ok = ee.check_evidence(tp, "CONVERGED_OPTIMAL verified exit_code: 0", repo_root=repo)

        bad_rec = dict(rec_ok, exit_code=1)
        tp.write_text("\n".join((
            json.dumps({"type": "TOOL_CALL", "toolName": "call_mcp_tool", "toolCallId": "tc2", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_promote_and_refreeze"}}),
            json.dumps({"type": "TOOL_RESULT", "toolCallId": "tc2", "output": json.dumps(bad_rec)}),
        )) + "\n", encoding="utf-8")
        ev_bad, code_bad = ee.check_evidence(tp, "CONVERGED_OPTIMAL", repo_root=repo)

        fail_res = ee._evaluate_sovereign_mcp_event({"output_text": json.dumps(cl.sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "ERROR", "exit_code": 2}, repo)), "corr_tool": "call_mcp_tool", "corr_args": {"ServerName": "nk-sovereign-mcp"}}, repo, None)

        rec_fsm = cl.sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "OK", "exit_code": 0, "details": {"action": "ast_guard"}}, repo)
        tp_fsm = tmp_path / "tp_fsm.jsonl"
        rows = (
            {"type": "USER_INPUT", "content": "Run checks"},
            {"type": "MODEL", "tool_calls": [{"name": "run_command", "id": "c1", "arguments": {"CommandLine": "python scripts/ast_guard_validator.py --json"}}]},
            {"type": "TOOL_RESULT", "toolCallId": "c1", "output": "Command exited with code 1."},
            {"type": "MODEL", "tool_calls": [{"name": "run_command", "id": "c2", "arguments": {"CommandLine": "python scripts/ast_guard_validator.py --json"}}]},
            {"type": "TOOL_RESULT", "toolCallId": "c2", "output": "Command exited with code 0."},
            {"type": "MODEL", "tool_calls": [{"name": "call_mcp_tool", "id": "c3", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_verify_nvme"}}]},
            {"type": "TOOL_RESULT", "toolCallId": "c3", "output": json.dumps({"content": [{"type": "text", "text": json.dumps(rec_fsm)}]})},
        )
        tp_fsm.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        ev_pass, rc_pass = ee.check_evidence(tp_fsm, "100% PASSED exit_code: 0", repo_root=repo)
        ev_cf, rc_cf = ee.check_evidence(None, "100% PASSED", repo_root=repo)

        rec_pref = cl.sign_report_payload("mcp", {"tool_name": "nk_preflight_status", "status": "OK", "exit_code": 0, "details": {"ast_guard_validator": "ok", "verdict": "CONVERGED_OPTIMAL"}}, repo)
        tp_sp = tmp_path / "tp_sp.jsonl"
        tp_sp.write_text("\n".join(json.dumps(r) for r in (
            {"type": "USER_INPUT", "content": "Verify"},
            {"source": "MODEL", "tool_calls": [{"toolName": "call_mcp_tool", "toolCallId": "c1", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_verify_nvme"}}]},
            {"type": "TOOL_RESULT", "toolCallId": "c1", "output": json.dumps(rec_pref)},
        )) + "\n", encoding="utf-8")
        ev_sp, rc_sp = ee.check_evidence(tp_sp, "100% PASSED exit_code: 0", repo_root=repo)

    got_tt, exp_tt = _run_transcript_tools_deep_edges(tmp_path, repo, ee)
    got = [
        (code_ok, ev_ok["verified_exit_zero"], ev_ok["passed"]), (code_bad, ev_bad["verified_exit_zero"]),
        ee._classify_mcp_targets(None, "custom", {}), fail_res[0], fail_res[2],
        rc_pass, ev_pass["verified_exit_zero"], ev_pass["target_states"]["ast_guard_validator"]["runs"],
        rc_cf, ev_cf["passed"], rc_sp, ev_sp["verified_exit_zero"],
        ee._is_sovereign_mcp_event("mcp_nk-sovereign-mcp_nk_verify_nvme", {}),
        ee._is_sovereign_mcp_event("call_mcp_tool", {"ToolName": "nk_verify_nvme"}),
        ee._extract_mcp_receipt_json("noise {bad} " + json.dumps({"content": [{"text": json.dumps(rec_pref)}]})) == rec_pref,
        ee._classify_mcp_targets(None, "", {}),
        ee._evaluate_sovereign_mcp_event({"corr_tool": "call_mcp_tool", "corr_args": {}, "output_text": "no json"}, repo, None),
        *got_tt,
    ]
    exp = [
        (0, True, True), (1, False), ["custom"], True, 2,
        0, True, 3, 1, False, 1, False, True, False, True, ["sovereign_mcp"], (True, ["call_mcp_tool"], 1),
        *exp_tt,
    ]
    return got, exp


def test_g2_fast_transcript_evidence_hmac_and_fsm(tmp_path: Path) -> None:
    """[C-076][C-083] Verify nk_transcript_tools HMAC MCP receipts, multi-step FSM, and anti-spoofing."""
    got, exp = _run_transcript_evidence_hmac_and_fsm(tmp_path)
    assert got == exp


# --- Group 5: ACS FastGuard State, Compaction/Evaluator, Z2/L0 Gate, Integrity, Stop Evidence & CLI Dispatch (C-023..C-030, C-076, C-082, C-083) ---


def _run_acs_state_and_win32_stdin(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_hook_gate import constants as hg_c, pre_invocation_anchors as pia, pre_invocation_state as pis

    pis.register_facade_module("nk_hook_gate")
    pis._reconfigure_streams()
    pis._warn_stderr("TEST_TAG", "a\nb")

    d = tmp_path / "safe_d"
    d.mkdir()
    f = d / "ok.json"
    f.write_text("{}", encoding="utf-8")

    bad_cfg = tmp_path / "bad_cfg"
    (bad_cfg / "nk_genome" / "configs").mkdir(parents=True)
    (bad_cfg / "nk_genome" / "configs" / "saturation_thresholds.json").write_text("{bad_json", encoding="utf-8")
    bad_doc = pia._load_parsed_thresholds_doc([str(bad_cfg)])
    (bad_cfg / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(json.dumps({"autonomous_context_shield": {"z1_tokens": 90_000, "cooldown_s": 12.5}}), encoding="utf-8")
    res_th = pia._load_acs_thresholds([str(bad_cfg)], profile="unknown")
    merged_th = pia._merge_profile_acs({"autonomous_context_shield": {"z1_tokens": 100}, "profiles": {"custom": {"autonomous_context_shield": {"z1_tokens": 200}}}}, "custom")

    ws_ov = _make_g2_repo(tmp_path, "ws_ov")
    (ws_ov / "nk_genome" / "configs" / "saturation_thresholds.json").write_text('{"autonomous_context_shield": {"z1_tokens": 100}}', encoding="utf-8")
    stg_acs = ws_ov / ".staging" / "nk_genome" / "configs" / "saturation_thresholds.json"
    stg_acs.parent.mkdir(parents=True)
    stg_acs.write_text('{"autonomous_context_shield": {"z1_tokens": 999}}', encoding="utf-8")

    ws_srw = tmp_path / "ws_srw"
    hub_srw = ws_srw / "NK_Hub"
    (hub_srw / "scripts").mkdir(parents=True)
    ext_srw = tmp_path / "NK Proget" / "Locale" / "App"
    ext_srw.mkdir(parents=True)
    stg_srw = hub_srw / ".staging"
    stg_srw.mkdir()
    tp_srw = tmp_path / "tp_srw.jsonl"
    tp_srw.write_text("{}\n", encoding="utf-8")

    f_r3 = tmp_path / "r3_c.txt"
    f_r3.write_text("x", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        pis.register_facade_module("sys")
        mp.setattr(sys, "stderr", SimpleNamespace(write=lambda _s: (_ for _ in ()).throw(OSError("err")), reconfigure=lambda **_k: (_ for _ in ()).throw(OSError("rec"))))
        pis._reconfigure_streams()
        pis._warn_stderr("t", "d")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(pis.time, "sleep", lambda _s: None)
        ct_stub = SimpleNamespace(c_void_p=lambda v: v, c_uint32=lambda v: SimpleNamespace(value=0), byref=lambda v: v, set_last_error=lambda _e: None, get_last_error=lambda: 5)
        mp.setattr(pis, "_get_k32", lambda: (None, None))
        with open(f_r3, "r", encoding="utf-8") as fh:
            no_k32 = pis._win32_stdin_ready(fh.fileno())
        mp.setattr(pis, "_get_k32", lambda: (ct_stub, SimpleNamespace(GetFileType=lambda _h: 0, PeekNamedPipe=lambda *_a: 0)))
        with open(f_r3, "r", encoding="utf-8") as fh:
            bad_ft = pis._win32_stdin_ready(fh.fileno())
        mp.setattr(pis, "_get_k32", lambda: (ct_stub, SimpleNamespace(GetFileType=lambda _h: pis._FILE_TYPE_PIPE, PeekNamedPipe=lambda *_a: 0)))
        with open(f_r3, "r", encoding="utf-8") as fh:
            pipe_fail = pis._win32_stdin_ready(fh.fileno())
        mp.setattr(pis, "_get_k32", lambda: (ct_stub, SimpleNamespace(GetFileType=lambda _h: pis._FILE_TYPE_PIPE, PeekNamedPipe=lambda *_a: 1)))
        with open(f_r3, "r", encoding="utf-8") as fh:
            pipe_empty = pis._win32_stdin_ready(fh.fileno())
        import msvcrt
        mp.setattr(msvcrt, "get_osfhandle", lambda _fd: -1)
        bad_handle = pis._win32_stdin_ready(0)

        stdin_reads: List[str] = []
        can_reads: List[bool] = []
        for stub in (None, SimpleNamespace(isatty=lambda: True), io.StringIO('{"k": 1}'), SimpleNamespace(isatty=lambda: False, read=lambda: (_ for _ in ()).throw(OSError("eof")))):
            mp.setattr(sys, "stdin", stub)
            stdin_reads.append(pis._read_stdin_safe())
        for stub in (None, SimpleNamespace(isatty=lambda: True), SimpleNamespace(isatty=lambda: False, fileno=lambda: (_ for _ in ()).throw(OSError("no fd")))):
            mp.setattr(sys, "stdin", stub)
            can_reads.append(pis._can_read_stdin_stream())

        mp.delenv("NK_CONVERSATION_ID", raising=False)
        mp.setenv("USERPROFILE", str(tmp_path / "home_u"))
        srw_roots = [
            Path(pis._resolve_eff_root({"workspacePaths": [str(ws_srw)]}, None)) == hub_srw.resolve(),
            Path(pis._resolve_hub_and_project_roots({}, str(hub_srw))[0]) == hub_srw.resolve(),
            pis._resolve_hub_and_project_roots({}, str(ext_srw))[1] == str(ext_srw.resolve()),
            pis._resolve_explicit_conv_id(None, {}),
            pis._resolve_conv_id(None, {}, str(hub_srw)).startswith("default_"),
            len(pis._candidate_roots(str(stg_srw))),
            pis._resolve_transcript_path(str(tp_srw), {}, None),
            pis._resolve_transcript_path(str(tmp_path / "nope.jsonl"), {}, None),
            pis._resolve_transcript_path(None, {}, "cid_missing"),
            pis._is_valid_conv_id("x" * 65), pis._is_valid_conv_id("bad/id"), pis._is_valid_conv_id("ok_id-1"),
        ]
        mp.delenv("NK_HOOKS_TEMP_DIR", raising=False)
        mp.setenv("TEMP", str(tmp_path / "rmw_tmp"))
        hdir = pis._get_hooks_temp_dir()

        mp.setattr(pis, "_FACADE_MOD_NAMES", [])
        mp.setattr(pis, "_FACADE_MOD_REFS", [])
        pis.register_facade_module("")
        empty_fac = list(pis._FACADE_MOD_NAMES)
        mp.setitem(sys.modules, "nk_fake_fac_w1", SimpleNamespace(X=1))
        pis.register_facade_module("nk_fake_fac_w1")
        pis.register_facade_module("nk_fake_fac_w1")
        fac_names, fac_len = list(pis._FACADE_MOD_NAMES), len(pis._FACADE_MOD_REFS)

    win_real: List[bool] = []
    if sys.platform == "win32":
        import _winapi
        tgt, junc = tmp_path / "c_tgt", tmp_path / "c_junc"
        tgt.mkdir()
        _winapi.CreateJunction(str(tgt), str(junc))
        try:
            win_real.extend([pis._get_k32()[1] is not None, pis._is_reparse_or_symlink(junc), pis._is_safe_dir(str(junc)), pis._stat_safe_file(str(junc)) is None])
        finally:
            os.rmdir(str(junc))
        f_reg = tmp_path / "reg.txt"
        f_reg.write_text("hi", encoding="utf-8")
        with open(f_reg, "r", encoding="utf-8") as fh:
            win_real.append(pis._win32_stdin_ready(fh.fileno()))
        r_fd, w_fd = os.pipe()
        try:
            os.write(w_fd, b"x")
            win_real.append(pis._win32_stdin_ready(r_fd))
        finally:
            os.close(r_fd)
            os.close(w_fd)
    else:
        win_real = [True] * 6

    st = pis._default_state()
    st["steps"] = 10
    pis._reset_state_on_compaction(st, 512, new_epoch=2)
    sp_bad = Path(hdir or str(tmp_path)) / "bad_state.json"
    sp_bad.write_text("{corrupt", encoding="utf-8")
    loaded_bad, ex_b, rec_b = pis._load_state_with_exists(str(sp_bad))
    dir_target = tmp_path / "dir_as_target"
    dir_target.mkdir()
    ok_d, err_d = pis._save_state_atomic(str(dir_target), st)
    pis._persist_state_or_warn(None, st)
    sp_ok = Path(hdir or str(tmp_path)) / "ok_state.json"

    ws_mtx = tmp_path / "ws_mtx"
    exp_scr = os.path.join(str(ws_mtx), "scripts")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sys, "path", list(sys.path))
        mp.setattr(pis, "_fg_attr", lambda k, d=None: {"_SCRIPT_DIR": ""}.get(k, str(ws_mtx)))
        mp.setattr(pis, "_open_mutex_with_fallback", lambda _fn, _cid: (9876, ""))
        h1 = pis._acquire_fastguard_mutex("cid_mtx1")
        len_after_1 = len(sys.path)
        h2 = pis._acquire_fastguard_mutex("cid_mtx1")
        got_mtx = (h1, h2, exp_scr in sys.path, "" not in sys.path, len(sys.path) == len_after_1)
        mp.setattr(sys, "platform", "linux")
        h_lin = pis._acquire_fastguard_mutex("cid_mtx2")
        acq_lin = pis.is_fastguard_mutex_acquired()
        pis._release_fastguard_mutex(None)

    got = [
        pis._safe_int_val(42, 10, min_val=5), pis._safe_int_val("42", 10, min_val=5),
        pis._safe_int_val(True, 10, min_val=1), pis._safe_int_val(0, 10, min_val=1),
        pis._is_reparse_or_symlink(d), pis._is_reparse_or_symlink(tmp_path / "missing.json"),
        pis._is_safe_dir(str(d)), pis._is_safe_dir(str(tmp_path / "missing_d")),
        pis._stat_safe_file(str(f)) is not None, bool(pis._is_safe_file(str(f))), pis._is_safe_file(str(d)),
        pis._fg_attr("_missing_attr_xyz", "fb"),
        pia._merge_profile_acs({}, "generation"), merged_th, bad_doc, res_th["z1_tokens"], res_th["cooldown_s"], res_th["fallback_steps"]["z1"],
        pia._load_parsed_thresholds_doc([str(ws_ov)])["autonomous_context_shield"]["z1_tokens"],
        pia._load_parsed_thresholds_doc([str(ws_ov)], allow_staging_overlay=True)["autonomous_context_shield"]["z1_tokens"],
        "nk_hooks" not in hg_c._SAFE_DIR_COMPONENTS,
        [no_k32, bad_ft, pipe_fail, pipe_empty, bad_handle], stdin_reads, can_reads, win_real, srw_roots,
        hdir is not None and hdir.lower().endswith("nk_hooks"),
        (st["compaction_epoch"], st["checkpoint_byte_offset"], st["steps"], st["z2_pre_epoch"]),
        (ex_b, rec_b, loaded_bad["version"]), (ok_d, err_d is not None),
        pis._save_state_atomic(None, st), pis._load_state_with_exists(None)[1:],
        pis._save_state_atomic(str(sp_ok), st), pis._load_state_with_exists(str(sp_ok))[1:],
        empty_fac, fac_names, fac_len, got_mtx, h_lin, acq_lin,
    ]
    exp = [
        42, 10, 10, 10, False, False, True, False, True, True, None, "fb",
        None, {"z1_tokens": 200}, None, 90_000, 12.5, 150, 100, 999, True,
        [True, False, False, False, False], ["", "", '{"k": 1}', ""], [False, False, True], [True, True, False, True, True, True],
        [True, True, True, None, True, 2, str(tp_srw), None, None, False, False, True],
        True, (2, 512, 0, -1), (True, True, 1), (False, True),
        (False, "missing_state_path"), (False, False), (True, None), (True, False),
        [], ["nk_fake_fac_w1"], 1, (9876, 9876, True, True, True), None, True,
    ]
    return got, exp


def test_g2_fast_acs_state_and_win32_stdin(tmp_path: Path) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation_state RMW/mutex/roots/stdin and ACS threshold overlay."""
    got, exp = _run_acs_state_and_win32_stdin(tmp_path)
    assert got == exp


def _run_acs_compaction_evaluator_and_main(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_hook_gate import pre_invocation as ev, pre_invocation_anchors as z2m, pre_invocation_state as pis

    tok_got = [
        ev._extract_tokens({"usageMetadata": {"promptTokenCount": 42000, "cachedContentTokenCount": 8000}}),
        ev._extract_tokens({"usageMetadata": {"promptTokenCount": 12000}}),
        ev._extract_tokens({"usagemetadata": {"promptTokenCount": 500, "cachedContentTokenCount": 100}}),
        ev._extract_tokens({"usagemetadata": {"promptTokenCount": 1200, "cachedContentTokenCount": 300}}),
        ev._extract_tokens({"token_usage": {"input_tokens": 1000, "cache_read_tokens": 500}}),
        ev._extract_tokens({"token_usage": {"context_tokens": 3400}}),
        ev._extract_tokens({"usageMetadata": {"promptTokenCount": True}}),
        ev._extract_tokens({"usageMetadata": {"promptTokenCount": -1}}),
        ev._extract_tokens({"token_usage": {"prompt_tokens": False}}),
        ev._extract_tokens({"token_usage": {"input_tokens": -10}}),
        ev._extract_tokens({"input_tokens": True, "cache_read_tokens": 10}),
        ev._extract_tokens({"input_tokens": 200, "cache_read_tokens": False}),
    ]

    sub_tp, main_tp = tmp_path / "sub.jsonl", tmp_path / "main.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>leaf"}) + "\n", encoding="utf-8")
    main_tp.write_text(json.dumps({"source": "USER", "content": "ciao"}) + "\n", encoding="utf-8")
    tp_big = tmp_path / "big_tp.jsonl"
    tp_big.write_bytes(b'{"source":"SYSTEM","type":"COMPACTION","input_tokens":100}\n' + b'{"source":"MODEL","input_tokens":5000,"pad":"' + (b"x" * 66000) + b'"}\n')
    st_bs = pis._default_state()
    ev._cold_backscan_64kb(str(tp_big), tp_big.stat().st_size, st_bs)

    tp_single = tmp_path / "tp_single_parse.jsonl"
    tp_single.write_bytes(b'{"source":"USER","type":"MSG","note":"CONTEXT_SUMMARY","input_tokens":333,"pad":"' + (b"y" * 66000) + b'"}\n')
    parse_calls = {"n": 0}
    orig_parse = ev._parse_json_bytes
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ev, "_parse_json_bytes", lambda raw: parse_calls.__setitem__("n", parse_calls["n"] + 1) or orig_parse(raw))
        st_sp = pis._default_state()
        ev._cold_backscan_64kb(str(tp_single), tp_single.stat().st_size, st_sp)

    st_tr = {"compaction_epoch": 1, "checkpoint_byte_offset": 100, "epoch_baseline_tokens": 0}
    ev._apply_backscan_compaction(st_tr, comp_offset=50, committed_end=200, earliest_post_tokens=1500, from_truncation=True)
    st_adv = {"compaction_epoch": 2, "checkpoint_byte_offset": 0}
    ev._apply_backscan_compaction(st_adv, 50, 100, 10, False)
    st_base = {"compaction_epoch": 1, "checkpoint_byte_offset": 20, "epoch_baseline_tokens": 0}
    ev._apply_backscan_compaction(st_base, 10, 100, 1, False)

    st_vel = {"last_velocity_delta": 99}
    ev._update_velocity_delta(st_vel, 0, 0)
    d_zero = st_vel["last_velocity_delta"]
    ev._update_velocity_delta(st_vel, 1000, 400)

    cfg_vel = {"vel_delta": 30_000, "vel_cur": 300_000, "vel_steps": 50, "z3_tokens": 480_000, "z3_steps": 200, "z2_tokens": 350_000, "z2_steps": 120, "z1_tokens": 250_000, "z1_steps": 80}
    flags_hit, _, _ = ev._compute_zone_flags(cfg_vel, {"last_actual_tokens": 130_000, "prev_actual_tokens": 100_000, "steps": 50, "compaction_epoch": 1}, 100_000, 1)
    flags_miss, _, _ = ev._compute_zone_flags(cfg_vel, {"last_actual_tokens": 129_999, "prev_actual_tokens": 100_000, "steps": 50, "compaction_epoch": 1}, 100_000, 1)
    _, _, eff_ep = ev._compute_zone_flags(cfg_vel, {"last_actual_tokens": 130_000, "prev_actual_tokens": 100_000, "steps": 50, "compaction_epoch": 2}, 100_000, 1)
    _, _, eff_p1 = ev._compute_zone_flags(cfg_vel, {"last_actual_tokens": 130_000, "prev_actual_tokens": 1, "steps": 50, "compaction_epoch": 1}, 100_000, 1)
    flags_e1, _, _ = ev._compute_zone_flags(cfg_vel, {"last_actual_tokens": 30_001, "prev_actual_tokens": 1, "steps": 50, "compaction_epoch": 1}, 1, 1)

    repo = _make_g2_repo(tmp_path, "rh_repo")
    tp_rh = tmp_path / "rh_tp.jsonl"
    tp_rh.write_text(json.dumps({"source": "USER", "content": "procedi"}) + "\n", encoding="utf-8")
    read_cnt = {"n": 0}
    orig_read_p = ev._read_last_user_prompt
    res_c: List[str] = []
    kw_got: List[Dict[str, Any]] = []

    class _CallableObj:
        def __call__(self, *_a: Any, **kw: Any) -> None:
            kw_got.append(kw)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ev, "_read_last_user_prompt", lambda p: read_cnt.__setitem__("n", read_cnt["n"] + 1) or orig_read_p(p))
        st0 = {"checkpoint_byte_offset": 0, "reanchor_emitted_offset": -1, "reanchor_emitted_epoch": 0}
        r0 = ev._handle_preinvocation_eval([str(repo)], str(tp_rh), "c_rh", None, {}, st0, {}, (False, False, False), (1000, 1, 0, 0), False)
        mp.setattr(z2m, "maybe_resume_queue_and_lanes_on_compact", lambda *_a, **_k: res_c.append("r") or True)
        ev._append_reanchor_and_resume([], [str(repo)], "c_z3", {"reanchor_emitted_epoch": 1}, str(tp_rh), "procedi", True, 0, 1)
        ev._append_reanchor_and_resume([], [str(repo)], "c_z3", {"reanchor_emitted_epoch": 1}, str(tp_rh), "procedi", False, 0, 1)
        for fn in (
            lambda _a, _b, _c, _d, _e: kw_got.append({}),
            lambda _a, _b, _c, _d, _e, root=None: kw_got.append({"root": root}),
            lambda _a, _b, _c, _d, _e, root=None, last_prompt=None: kw_got.append({"root": root, "last_prompt": last_prompt}),
            _CallableObj(),
        ):
            mp.setattr(ev, "_check_l0_gate_one_shot", fn)
            ev._invoke_l0_gate("tp", "c", None, {}, 1, ["R"], last_prompt="hi")

    st_dup = {"checkpoint_byte_offset": 10, "reanchor_emitted_offset": 10, "reanchor_emitted_epoch": 1}
    r_dup = ev._handle_preinvocation_eval([str(repo)], str(tp_rh), "c_rh", None, {}, st_dup, {}, (False, False, False), (1000, 1, 1, 1), False)
    st_off = {"checkpoint_byte_offset": 1, "reanchor_emitted_offset": -1, "reanchor_emitted_epoch": 1}
    r_off = ev._handle_preinvocation_eval([str(repo)], str(tp_rh), "c_rh", None, {}, st_off, {}, (False, False, False), (1000, 1, 1, 1), False)
    st_ep = {"checkpoint_byte_offset": 0, "reanchor_emitted_offset": -1, "reanchor_emitted_epoch": 1}
    r_ep = ev._handle_preinvocation_eval([str(repo)], str(tp_rh), "c_rh", None, {}, st_ep, {}, (False, False, False), (1000, 1, 1, 2), False)
    st_ep1 = {"checkpoint_byte_offset": 0}
    r_ep1 = ev._handle_preinvocation_eval([str(repo)], str(tp_rh), "c_rh", None, {}, st_ep1, {}, (False, False, False), (1000, 1, 0, 1), False)

    persisted: List[Dict[str, Any]] = []
    fb_ev: List[str] = []
    exit_codes: List[int] = []
    with pytest.MonkeyPatch.context() as mp:
        for flag_list in (["--help"], ["--event=Invalid"]):
            try:
                ev._parse_fastguard_args(flag_list)
            except SystemExit as exc:
                exit_codes.append(int(exc.code))

        mp.delenv("NK_HOOKS_TEMP_DIR", raising=False)
        mp.setenv("TEMP", str(tmp_path / "ev_tmp"))
        mp.setattr(ev, "_persist_state_or_warn", lambda _p, st: persisted.append(dict(st)))
        mp.setattr(ev, "is_fastguard_mutex_acquired", lambda: False)
        ev._safe_persist_state("x.json", {"k": 1}, None)
        p_none_len = len(persisted)
        mp.setattr(ev, "is_fastguard_mutex_acquired", lambda: True)
        ev._safe_persist_state("x.json", {"k": 1}, None)
        p_one_len = len(persisted)
        mp.setitem(ev._ACS_PARSED_JSON_CACHE, "w1_hit", (100, 20, {"a": 1}))
        warm_hit = ev._warm_thresholds_disk_cache(None, "w1_hit", (100, 20))

        mp.setattr(ev, "_fg_attr", lambda n, d=None: (lambda *_a, **_k: None) if n == "_maybe_spawn_z2" else d)
        mp.setattr(ev, "_invoke_l0_gate", lambda *_a, **_k: "")
        mp.setattr(ev, "_append_reanchor_and_resume", lambda *_a, **_k: None)
        st_pre: Dict[str, Any] = {"compaction_epoch": 4, "reanchor_emitted_epoch": 4}
        st_post: Dict[str, Any] = {"compaction_epoch": 5}
        ev._handle_preinvocation_eval([str(tmp_path)], str(tmp_path / "tp.jsonl"), "cid_z2p", str(tmp_path), {}, st_pre, {"cooldown_s": 60.0}, (False, True, False), (5000, 10, 4, 4), False)
        ev._handle_postinvocation_eval([str(tmp_path)], str(tmp_path / "tp.jsonl"), "cid_z2p", {}, st_post, {"cooldown_s": 60.0}, (False, True), 5000, 10, 5, False)

        mp.setattr(sys, "stdin", io.StringIO('{"hookEventName": "Unknown"}'))
        buf_unk = io.StringIO()
        with contextlib.redirect_stdout(buf_unk):
            rc_unk = ev.main(["--project-root", str(repo)])
        mp.setattr(ev, "_resolve_transcript_path", lambda *_a, **_k: None)
        mp.setattr(ev, "_evaluate_fallback_no_transcript", lambda _r, _c, evt, *_a, **_k: (fb_ev.append(evt), 7)[1])
        mp.setattr(sys, "stdin", io.StringIO('{"hookEventName": "PostInvocation"}'))
        rc_post_fb = ev.main(["--project-root", str(repo)])

    repo_ev = _make_g2_repo(tmp_path, "repo_ev_main")
    (repo_ev / ".wal").mkdir(parents=True)
    (repo_ev / ".wal" / "tx.wal").write_text("busy", encoding="utf-8")
    tp_main = tmp_path / "main_ev.jsonl"
    _append_jsonl(tp_main, {"input_tokens": 380_000})
    st_fb, th_fb = {"compaction_epoch": 0}, {"z1": 150, "z2": 200, "z3": 250}
    buf_main = io.StringIO()
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("NK_HOOKS_TEMP_DIR", raising=False)
        mp.setenv("TEMP", str(tmp_path / "ev_tmp2"))
        with contextlib.redirect_stdout(buf_main):
            fb_pre_rc = ev._evaluate_fallback_no_transcript([str(repo_ev)], None, "PreInvocation", False)
            fb_post_rc = ev._evaluate_fallback_no_transcript([str(repo_ev)], "cid_fb", "PostInvocation", False)
            fb_pre_out = buf_main.getvalue()
            main_wal_rcs = []
            for raw_in in ("{broken", '{"hookEventName": "Unknown"}'):
                mp.setattr(sys, "stdin", io.StringIO(raw_in))
                main_wal_rcs.append(ev.main(["--project-root", str(repo_ev)]))
            mp.setattr(sys, "stdin", io.StringIO("{}"))
            rc_sub = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_sub", "--project-root", str(repo_ev), "--transcript", str(sub_tp)])
            rc_ev1 = ev.main(["--event", "PreInvocation", "--conversation-id", "cid_ev", "--project-root", str(repo_ev), "--transcript", str(tp_main)])
            _append_jsonl(tp_main, {"input_tokens": 495_000})
            rc_ev2 = ev.main(["--event", "PostInvocation", "--conversation-id", "cid_ev", "--project-root", str(repo_ev), "--transcript", str(tp_main)])
        main_out = buf_main.getvalue()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ev, "_persist_state_or_warn", lambda _p, st: persisted.append(dict(st)))
        mp.setattr(ev, "_load_state", lambda _p: {})
        mp.setattr(ev, "_hydrate_extra_state", lambda *_a: None)
        mp.setattr(ev, "_load_cfg_for_payload", lambda *_a: {"epoch_baseline_tokens": 1, "fallback_steps": {"z1": 10, "z2": 20, "z3": 30}})
        with contextlib.redirect_stdout(io.StringIO()):
            ev._evaluate_fallback_no_transcript([str(tmp_path)], "cid_fb_w1", "PreInvocation", True)
        fb_persisted = dict(persisted[-1])

    got = [
        tok_got, ev._dict_has_bool_tok({"input_tokens": True}), ev._prepare_token_record({"input_tokens": False}),
        "usageMetadata" in (ev._prepare_token_record({"usagemetadata": {"promptTokenCount": 50}}) or {}),
        ev._has_compaction_marker(b'{"type": "CONTEXT_SUMMARY"}'), ev._has_compaction_marker(b'{"type": "MODEL_RESPONSE"}'),
        ev._is_verified_compaction({"source": "SYSTEM", "type": "CONTEXT_SUMMARY"}),
        ev._is_verified_compaction({"source": "USER", "compacted": True}),
        ev._is_verified_compaction({"type": "MODEL_RESPONSE", "compacted": True}),
        ev._is_subagent_transcript(str(sub_tp)), ev._is_subagent_transcript(str(main_tp)),
        ev.is_subagent_transcript_head.__module__,
        ev._parse_json_bytes(b"   "), ev._parse_json_bytes(b"[1, 2]"), ev._parse_json_bytes(b"{bad"), ev._parse_json_bytes(b'{"input_tokens": 10}'),
        st_bs["last_actual_tokens"], st_bs["steps"] >= 1, st_bs["compaction_epoch"],
        0 < st_bs["checkpoint_byte_offset"] < st_bs["byte_offset"] == tp_big.stat().st_size,
        (parse_calls["n"], st_sp["last_actual_tokens"]),
        typing.get_type_hints(ev._inspect_backscan_line)["return"] is not None,
        (st_tr["compaction_epoch"], st_tr["epoch_baseline_tokens"], st_adv["compaction_epoch"], st_base["epoch_baseline_tokens"]),
        (d_zero, st_vel["last_velocity_delta"], st_vel["prev_actual_tokens"]),
        (flags_hit[1], flags_miss[1], eff_ep, eff_p1, flags_e1[1]),
        ev._ev_attr("_parse_fastguard_args", None) is ev._parse_fastguard_args,
        ev._has_same_epoch_z3_latch({"compaction_epoch": 2, "z3_epoch": 2, "is_z3": True}, 2, 2),
        read_cnt["n"], res_c, kw_got,
        (r0, r_dup, "[RULE-REHYDRATE]" in r_off.get("systemMessage", ""), st_off["reanchor_emitted_offset"], "[RULE-REHYDRATE]" in r_ep.get("systemMessage", ""), st_ep["reanchor_emitted_epoch"], "[RULE-REHYDRATE]" in r_ep1.get("systemMessage", "")),
        (rc_unk, buf_unk.getvalue().strip(), rc_post_fb, fb_ev),
        (p_none_len, p_one_len, warm_hit, st_pre.get("z2_pre_epoch"), st_post.get("z2_pre_epoch")),
        exit_codes, ev._parse_fastguard_args(["--event=PostInvocation", "--native-contract", "--conversation-id=c1", "--transcript=t.jsonl", "--project-root=."]),
        "metadata" in ev._format_hook_output("m", "md", True)["injectSteps"][0]["systemMessage"],
        ev._format_hook_output("hi", None, False),
        "[ACS-Z1 SOFT-FOLDING]" in ev._eval_fallback_preinvocation(st_fb, 150, th_fb, 0, False)["systemMessage"],
        "[ACS-Z2 PRE-SATURAZIONE]" in ev._eval_fallback_preinvocation(st_fb, 200, th_fb, 0, False)["systemMessage"],
        "[ACS-Z3 CRITICO]" in ev._eval_fallback_preinvocation(st_fb, 250, th_fb, 0, False)["systemMessage"],
        ev._eval_fallback_preinvocation(st_fb, 250, th_fb, 0, False),
        (fb_pre_rc, fb_post_rc, "{}" in fb_pre_out, main_wal_rcs, rc_sub, rc_ev1, rc_ev2, "Saturazione Critica Contesto" in main_out),
        (fb_persisted["epoch_baseline_tokens"], fb_persisted["fallback_steps"]),
    ]
    exp = [
        [50000, 12000, 600, 1500, 1500, 3400, None, None, None, None, None, None],
        True, None, True, True, False, True, False, False, True, False, "_internal.nk_common.transcript_guards",
        None, None, None, {"input_tokens": 10}, 5000, True, 1, True, (1, 333), True,
        (1, 1500, 3, 1), (0, 600, 1000), (True, False, 0, 100_000, True), True, True, 1, ["r"],
        [{}, {"root": "R"}, {"root": "R", "last_prompt": "hi"}, {"root": "R", "last_prompt": "hi"}],
        ({}, {}, True, 1, True, 2, True), (0, "{}", 7, ["PostInvocation"]), (0, 1, True, 4, 5),
        [0, 2], ("PostInvocation", True, "c1", "t.jsonl", "."), True, {"systemMessage": "hi"},
        True, True, True, {}, (0, 0, True, [0, 0], 0, 0, 0, True), (1, 1),
    ]
    return got, exp


def test_g2_fast_acs_compaction_evaluator_and_main(tmp_path: Path) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation token extraction, 64KB backscan, zone flags, fallback, and main."""
    got, exp = _run_acs_compaction_evaluator_and_main(tmp_path)
    assert got == exp


def _run_preinv_and_anchors_deep_edges(ev: Any, pia: Any, pis: Any, repo: Path, tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    pn_r = _make_g2_repo(tmp_path, "pn_anc")
    (pn_r / "nk_genome" / "PATCH_NOTES.md").write_text("---\nmilestone_anchor_id: M-PN-1\n---\n# PN\n", encoding="utf-8")
    meta_pn: Dict[str, Any] = {"milestone_id": "NK-ACS-AUTO", "ms_from_conv": False, "ms_ts": None}
    pia._prefer_patch_notes_ms(str(pn_r), "", meta_pn)
    meta_keep: Dict[str, Any] = {"milestone_id": "M-EXPLICIT", "ms_from_conv": False, "ms_ts": None}
    pia._prefer_patch_notes_ms(str(pn_r), "M-EXPLICIT", meta_keep)
    (pn_r / "nk_genome" / "configs").mkdir(parents=True, exist_ok=True)
    (pn_r / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(
        json.dumps({"autonomous_context_shield": {"fallback_steps": {"z1": 11, "z2": 22, "z3": 33}, "cooldown_s": 5.5}}),
        encoding="utf-8",
    )
    san_fb = pia._load_acs_thresholds([str(pn_r)])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(pia, "_lr_mod", lambda: SimpleNamespace(refresh_owner_lanes_lease=lambda *_a: (_ for _ in ()).throw(OSError("lease"))))
        with contextlib.redirect_stderr(io.StringIO()) as err_l:
            pia._refresh_lanes_for_roots(["", str(pn_r)], "cid_l_d")
        mp.setattr(pia, "_fg_attr", lambda *_a: (lambda: (None, None)))
        mtx_none = pia._is_batch_mutex_busy([str(pn_r)])
        mp.setattr(ev, "_load_state_with_exists", lambda _p: ({}, False, False))
        mp.setattr(ev, "_hydrate_extra_state", lambda *_a: None)
        st_i, ex_i, _, _ = ev._init_fg_state_for_eval(None, {"epoch_baseline_tokens": 500})
        mp.setattr(ev, "_fg_attr", lambda _n, d=None: (lambda *_a, **_kw: None) if _n == "_maybe_spawn_z2" else d)
        mp.setattr(ev, "_z2_fn", lambda _n: (lambda *_a, **_k: True))
        msgs_z3: List[str] = []
        st_z3: Dict[str, Any] = {"z3_pre_epoch": -1}
        z3_md = ev._apply_zone_eval_action(msgs_z3, [str(pn_r)], str(tmp_path / "tp.jsonl"), "cid_z3_d", {}, st_z3, {"cooldown_s": 0.0}, (True, True, True), 300000, 150, 2)
        mp.setattr(ev, "_advance_cursor", lambda *_a: (_ for _ in ()).throw(RuntimeError("boom")))
        with contextlib.redirect_stdout(io.StringIO()) as b_ev_err, contextlib.redirect_stderr(io.StringIO()):
            rc_ev_err = ev._evaluate_transcript_event([str(pn_r)], str(tmp_path / "tp.jsonl"), "cid_e", None, str(pn_r), "PreInvocation", True, {})
    return [
        meta_pn["milestone_id"], meta_keep["milestone_id"], san_fb["fallback_steps"]["z2"],
        "lane_lease_refresh_failed" in err_l.getvalue(), mtx_none,
        (ex_i, st_i["epoch_baseline_tokens"]),
        z3_md is not None and len(msgs_z3) == 1,
        (rc_ev_err, b_ev_err.getvalue().strip()),
    ], [
        "M-PN-1", "M-EXPLICIT", 22, True, False, (False, 500), True, (0, "{}"),
    ]


def _run_z2_anchors_l0_and_grant_renewal(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_common import oracle_lock as aq, session_grant_store as sgs
    from _internal.nk_hook_gate import cli_dispatch as cd, pre_invocation as ev, pre_invocation_anchors as pia, pre_invocation_l0 as l0, pre_invocation_state as pis

    hg_facade = load_nk_script_module("nk_hook_gate")
    repo = _make_g2_repo(tmp_path, "repo_z2")
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    hooks_dir = tmp_path / "hooks_z2"
    hooks_dir.mkdir()
    l0_key_p = tmp_path / "l0_z2_hmac.key"
    l0_key_p.write_bytes(b"z" * 32)

    (repo / "nk_tracking" / "sessions" / "cid_z2").mkdir(parents=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_z2" / "session_anchor.jsonl", {"milestone_id": "NK-ACS-AUTO", "turn": 2})
    _append_jsonl(
        repo / "nk_tracking" / "anchor" / "session_anchor.jsonl",
        {"event": "OTHER", "milestone_id": "X"},
        {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-PROMO-Z2", "conversation_id": "other", "turn": 4, "timestamp": "2026-11-26T11:00:00Z"},
    )
    meta: Dict[str, Any] = {"milestone_id": "", "ms_from_conv": False, "sess_ms_ts": None, "found_turn": False, "turn_val": 0}
    pia._apply_anchor_rec({"milestone": "M-R2", "turn": 3, "timestamp_ns": 1_700_000_000_000_000_000}, meta, True, "c1", False, 0, 50)
    anc_tail = tmp_path / "anc_tail.jsonl"
    anc_tail.write_bytes(b"trunc_prefix\n" + b'{"event":"OTHER"}\n' * 10)

    tp_l0 = tmp_path / "tp_l0.jsonl"
    _append_jsonl(tp_l0, {"type": "USER_INPUT", "content": "modifica scripts/a.py"})
    raw_tail = b'bad\n{"type": "USER_INPUT", "content": "primo"}\n{"source": "MODEL", "content": "x"}\n'

    with pytest.MonkeyPatch.context() as mp:
        for ek in ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH"):
            mp.setenv(ek, str(l0_key_p))
        mp.setenv("LOCALAPPDATA", str(tmp_path / "la_z2"))
        mp.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
        anc_meta = pia._read_anchor_meta([str(repo)], {}, conv_id="cid_z2", default_turn=0)

        (repo / ".wal").mkdir(parents=True, exist_ok=True)
        (repo / ".wal" / "z2.wal").write_text("1", encoding="utf-8")
        wal_active = pia._has_active_wal([str(repo)])
        (repo / ".wal" / "z2.wal").unlink()

        st_l0: Dict[str, Any] = {"compaction_epoch": 1, "z2_last_spawn_epoch": 1, "z2_last_spawn_ts": time.time()}
        pia._maybe_spawn_z2([str(repo)], str(tp_l0), "cid_z2", {}, st_l0)
        l0_msg = pia._check_l0_gate_one_shot(str(tp_l0), "cid_z2", str(hooks_dir), st_l0, 1)
        l0_replay = pia._check_l0_gate_one_shot(str(tp_l0), "cid_z2", str(hooks_dir), st_l0, 1)

        gate_f = hooks_dir / "l0_gate_cid_z2.json"
        gate_f.write_text(json.dumps({"turn_prompt_sha256": st_l0["enforced_prompt_sha256"]}), encoding="utf-8")
        l0_unsigned = pia._check_l0_gate_one_shot(str(tp_l0), "cid_z2", str(hooks_dir), st_l0, 2)
        signed_z2 = pia.write_signed_l0_gate(str(gate_f), {"turn_prompt_sha256": st_l0["enforced_prompt_sha256"]}, repo_root=str(repo), conv_id="cid_z2", key_path=str(l0_key_p))
        l0_signed_ok = pia._check_l0_gate_one_shot(str(tp_l0), "cid_z2", str(hooks_dir), st_l0, 3, root=str(repo))
        l0_loaded_ok = l0._load_verified_l0_gate(str(gate_f), st_l0["enforced_prompt_sha256"], conv_id="cid_z2", repo_root=str(repo), key_path=str(l0_key_p)) is not None
        gate_f.write_text(json.dumps(dict(signed_z2, extra_tamper=1)), encoding="utf-8")
        l0_loaded_bad = l0._load_verified_l0_gate(str(gate_f), st_l0["enforced_prompt_sha256"], conv_id="cid_z2", repo_root=str(repo), key_path=str(l0_key_p)) is None

        lp_def = pia.record_deferred_z2_latch(str(repo), str(tp_l0), "cid_def", "M-DEF", 1, str(tmp_path / "handoff.py"), key_path=l0_key_p)
        mp.setattr(pia, "_SCRIPT_DIR", str(repo / "scripts"))
        mp.setattr(pia, "_WORKSPACE_ROOT", str(repo))
        mp.setattr(pia, "_is_batch_mutex_busy", lambda _r: True)
        pia._maybe_spawn_z2([str(repo)], str(tp_l0), "cid_z2_defer", {}, {"compaction_epoch": 2})
        latch_f = aq.resolve_queue_path(repo).parent / "deferred_z2_cid_z2_defer.json"
        latch_cid = json.loads(latch_f.read_text(encoding="utf-8"))["conv_id"]

        mp.setattr(pia, "_is_batch_mutex_busy", lambda _r: False)
        mp.setattr(pia, "_has_active_wal", lambda _r: False)
        sp_kw: List[Tuple[List[str], str]] = []
        mp.setattr(pia.subprocess, "Popen", lambda cmd, **kw: sp_kw.append((list(cmd), str(kw.get("cwd")))) or SimpleNamespace(pid=1))
        pia._maybe_spawn_z2([str(repo)], str(tp_l0), "cid_z2", {}, {"compaction_epoch": 1, "z2_last_spawn_epoch": 1, "z2_last_spawn_ts": time.time()}, cooldown_s=60.0)
        pia._maybe_spawn_z2([str(repo)], str(tp_l0), "cid_z2", {}, {"compaction_epoch": 2}, cooldown_s=60.0)
        mp.setattr(pia, "_resolve_handoff_script", lambda: str(tmp_path / "handoff.py"))
        cmds_z2: List[List[str]] = []
        mp.setattr(pia.subprocess, "Popen", lambda cmd, **_kw: cmds_z2.append(list(cmd)) or SimpleNamespace(pid=1))
        mp.setattr(pia, "_read_anchor_meta", lambda *_a, **_k: ("M1", 0))
        pia._maybe_spawn_z2([str(tmp_path)], str(tp_l0), "cid1", {}, {}, cooldown_s=0.0)
        mp.setattr(pia, "_read_anchor_meta", lambda *_a, **_k: ("M1", 2))
        pia._maybe_spawn_z2([str(tmp_path)], str(tp_l0), "cid1", {}, {}, cooldown_s=0.0)

        paused: List[str] = []
        mp.setattr(pia, "_q_mod", lambda: SimpleNamespace(load_queue_state=lambda *_a: {"status": "IDLE"}, pause_queue_compact=lambda *_a, **_k: paused.append("idle")))
        pause_idle = pia.maybe_pause_queue_for_compact([str(tmp_path)], "cid_ok")
        mp.setattr(pia, "_q_mod", lambda: SimpleNamespace(load_queue_state=lambda *_a: {"status": "RUNNING"}, pause_queue_compact=lambda *_a, **_k: paused.append("p")))
        pause_run = pia.maybe_pause_queue_for_compact([str(tmp_path)], "cid_run")
        mp.setattr(pia, "_q_mod", lambda: SimpleNamespace(load_queue_state=lambda *_a: {"status": "PAUSED_COMPACT"}, resume_queue_compact=lambda *_a, **_k: paused.append("r")))
        res_z3 = pia.maybe_resume_queue_and_lanes_on_compact([str(tmp_path)], "cid_run", "procedi", epoch_advanced=False, is_z3_active=True)

        tp_prev = tmp_path / "tp_prev_l0.jsonl"
        _append_jsonl(tp_prev, {"type": "USER_INPUT", "content": "modifica scripts/z.py"}, {"type": "USER_INPUT", "content": "procedi"})
        psha = l0._read_prev_non_confirm_sha(str(tp_prev))
        l0.write_signed_l0_gate(str(hooks_dir / "l0_gate_cid_r.json"), {"turn_prompt_sha256": psha, "fsm_state": "AWAIT_CONFIRM"}, repo_root=str(repo), conv_id="cid_r", key_path=str(l0_key_p))
        st_grant: Dict[str, Any] = {}
        l0._handle_verified_l0_gate({"fsm_state": "INVALID"}, str(repo), "cid_r", psha, st_grant)
        issued: List[str] = []
        orig_issue = l0._aq_mod().maybe_issue_host_session_grant
        mp.setattr(l0._aq_mod(), "maybe_issue_host_session_grant", lambda _r, _c, s, **_kw: issued.append(s))
        l0._handle_verified_l0_gate({"fsm_state": "AWAIT_CONFIRM"}, str(repo), "cid_r", psha, st_grant)
        pend_before = st_grant["l0_pending_confirm_sha"]
        l0._maybe_grant_on_confirm_turn(str(tp_prev), str(hooks_dir), "cid_r", str(repo), "procedi", st_grant)
        l0._maybe_grant_on_confirm_turn(str(tp_prev), str(hooks_dir), "cid_r", str(repo), "procedi", st_grant)
        l0.write_signed_l0_gate(str(hooks_dir / "l0_gate_cid_rej.json"), {"turn_prompt_sha256": psha, "fsm_state": "REJECTED"}, repo_root=str(repo), conv_id="cid_rej", key_path=str(l0_key_p))
        st_rej: Dict[str, Any] = {"l0_pending_confirm_sha": psha}
        l0._maybe_grant_on_confirm_turn(str(tp_prev), str(hooks_dir), "cid_rej", str(repo), "procedi", st_rej)

        st_c7: Dict[str, Any] = {"l0_pending_confirm_sha": "a" * 64}
        l0._handle_verified_l0_gate({"fsm_state": "BYPASSED", "gate_mode": "CONFIRM"}, str(tmp_path), "cid_c7", "a" * 64, st_c7)
        c7_clear1 = st_c7["l0_pending_confirm_sha"] == ""
        l0._handle_verified_l0_gate({"fsm_state": "CONFIRMED", "gate_mode": "ECHO"}, str(tmp_path), "cid_c7", "a" * 64, st_c7)
        c7_clear2 = st_c7["l0_pending_confirm_sha"] == ""
        l0._apply_confirm_gate_grant({"fsm_state": "BYPASSED", "gate_mode": "CONFIRM"}, str(tmp_path), "cid_c7", "a" * 64, st_c7)
        l0._apply_confirm_gate_grant({"fsm_state": "AWAIT_CONFIRM", "gate_mode": "ECHO"}, str(tmp_path), "cid_c7", "a" * 64, st_c7)
        c7_no_issue = issued == [psha]

        mp.setattr(l0._aq_mod(), "maybe_issue_host_session_grant", orig_issue)
        tp_rn = tmp_path / "tp_renew.jsonl"
        _append_jsonl(tp_rn, {"type": "USER_INPUT", "content": "aggiorna scripts/a.py"}, {"type": "USER_INPUT", "content": "procedi"})
        psha_rn = hashlib.sha256(b"aggiorna scripts/a.py").hexdigest()
        l0.write_signed_l0_gate(str(hooks_dir / "l0_gate_cid_rn.json"), {"turn_prompt_sha256": psha_rn, "fsm_state": "AWAIT_CONFIRM", "brief_id": "IB-20261202-AABBCC"}, repo_root=str(repo), conv_id="cid_rn", key_path=str(l0_key_p))
        now_box = [time.time()]
        mp.setattr(time, "time", lambda: now_box[0])
        st_rn: Dict[str, Any] = {}
        l0._maybe_grant_on_confirm_turn(str(tp_rn), str(hooks_dir), "cid_rn", str(repo), "procedi", st_rn)
        gid1 = sgs.verify_session_grant(repo, "cid_rn", key_path=l0_key_p)["grant_id"]
        now_box[0] += 36000.0
        exp_reason = sgs.verify_session_grant(repo, "cid_rn", key_path=l0_key_p)["reason"]
        l0._maybe_grant_on_confirm_turn(str(tp_rn), str(hooks_dir), "cid_rn", str(repo), "procedi", st_rn)
        ver2 = sgs.verify_session_grant(repo, "cid_rn", key_path=l0_key_p)
        sgs.revoke_session_grant(repo, "cid_rn", reason="user_stop", key_path=l0_key_p)
        st_rn.pop("last_granted_expires_at", None)
        l0._maybe_grant_on_confirm_turn(str(tp_rn), str(hooks_dir), "cid_rn", str(repo), "procedi", st_rn)
        rev_reason = sgs.verify_session_grant(repo, "cid_rn", key_path=l0_key_p)["reason"]

        mp.setitem(sys.modules, "_internal.nk_hook_gate.pre_invocation_anchors", SimpleNamespace(probe_attr="live_val"))
        z2_attr_live = l0._z2_attr("probe_attr", "fb_val")
        mp.delitem(sys.modules, "_internal.nk_hook_gate.pre_invocation_anchors", raising=False)
        z2_attr_fb = l0._z2_attr("probe_attr", "fb_val")

    got_pia_d, exp_pia_d = _run_preinv_and_anchors_deep_edges(ev, pia, pis, repo, tmp_path)
    got = [
        pia._parse_anchor_iso_ts({"timestamp": "2026-11-26T10:00:00Z"}) is not None,
        pia._parse_anchor_iso_ts({"timestamp_ns": 1000}) is not None,
        pia._parse_anchor_iso_ts({"timestamp_ns": True}),
        pia._parse_anchor_iso_ts({"ts": "bad-iso", "timestamp_ns": 0}),
        anc_meta, meta["milestone_id"], meta["turn_val"],
        pia._allow_anchor_turn({"conversation_id": "c1"}, "c1", True, False, 0),
        pia._allow_anchor_turn({"conversation_id": "other"}, "c1", True, False, 0),
        pia._parse_promo_rec(""), pia._parse_promo_rec("{bad"),
        pia._parse_promo_rec(json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone": "M-1"})),
        pia._find_promo_ms([], "CUR", None),
        pia._find_promo_ms([json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone": "M-2"})], "", None),
        pia._find_promo_ms([json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone": "M-3", "timestamp": "2026-11-29T12:00:00Z"})], "OLD", None),
        len(pia._read_tail_bytes(str(anc_tail), anc_tail.stat().st_size, 30)) > 0,
        pia._read_tail_8k(str(tmp_path / "missing_anc.jsonl")),
        pia._is_batch_mutex_busy([str(repo), str(repo)]) in (True, False),
        pia._is_batch_mutex_busy([str(repo)]),
        wal_active, "[RULE-00.6-ENFORCE]" in (l0_msg or ""), l0_replay, "[RULE-00.6-ENFORCE]" in (l0_unsigned or ""), l0_signed_ok,
        l0_loaded_ok, l0_loaded_bad, lp_def.is_file(), latch_cid,
        (len(sp_kw), "NK-PROMO-Z2" in sp_kw[0][0], "-I" in sp_kw[0][0], sp_kw[0][1]),
        ("--compact-checkpoint" in cmds_z2[0], "--auto-checkpoint" in cmds_z2[1] and "--turn" in cmds_z2[1]),
        (pia.maybe_pause_queue_for_compact([], "cid"), pause_idle, pause_run, res_z3, paused),
        (pend_before == psha, st_grant["l0_pending_confirm_sha"], st_grant["last_granted_prompt_sha"] == psha, st_rej["l0_pending_confirm_sha"]),
        (c7_clear1, c7_clear2, c7_no_issue, exp_reason, ver2["valid"], ver2["grant_id"] != gid1, rev_reason),
        (z2_attr_live, z2_attr_fb),
        l0._is_unprohibited_write_line("Non devi scrivere; modifica il file"),
        l0._is_unprohibited_write_line("Non modificare nessun file."),
        l0._is_unprohibited_write_line("modifica il file scripts/x.py"),
        l0._is_imperative_line("rm -rf /tmp/x", True), l0._is_imperative_line("rm -rf /tmp/x", False),
        l0._is_imperative_line("implementa tutto subito", True),
        l0._strip_xml_wrapper_fast("<SYSTEM_MESSAGE>m</SYSTEM_MESSAGE><USER_REQUEST>ciao</USER_REQUEST>"),
        l0._is_env_capsule_exempt("<env_capsule>contesto ok</env_capsule>", "<env_capsule>contesto ok</env_capsule>"),
        l0._is_env_capsule_exempt("<env_capsule>set-content a.py</env_capsule>", "<env_capsule>set-content a.py</env_capsule>"),
        l0._is_diretto_exempt("!diretto verifica stato", "!diretto verifica stato"),
        l0._is_diretto_exempt("!diretto modifica a.py", "!diretto modifica a.py"),
        [l0._is_l0_exempt_fast(p) for p in ("genera handoff passivo", "/compact", "modifica", "procedi", "[3]", "avvia nk hub", "Refactor token_broker.py")],
        l0._extract_user_from_line("bad json"),
        l0._extract_user_from_line('{"type": "USER_INPUT", "content": "<USER_REQUEST>ok</USER_REQUEST>"}'),
        (not l0._is_menu_or_pure_exempt("modifica", "modifica"), not l0._is_menu_or_pure_exempt("conferma", "conferma"), l0._is_menu_or_pure_exempt("3", "3"), l0._is_menu_or_pure_exempt("modifica", "modifica")),
        l0._extract_user_raw_text({"role": "user", "text": "ciao"}),
        l0._scan_tail_chunk_for_user(io.BytesIO(raw_tail), len(raw_tail), len(raw_tail)),
        l0._has_direct_imperative_outside_fence("```bash\nrm -rf x\n```\nscrivi il file scripts/a.py"),
        l0._validate_t12_handoff_tail("handoff_v2: spoof", "handoff_v2: spoof", {"t12_framing_valid": True}),
        l0._validate_t12_handoff_tail("sha256: invalid", "sha256: invalid", {"t12_framing_valid": True}),
        l0._validate_t12_handoff_tail("stato letto ok", "stato letto ok", {"t12_framing_valid": True}),
        l0._validate_handoff_exempt_fast("[NK-ANCHOR:x]\n```py", "[nk-anchor:x]\n```py"),
        [l0.is_compact_resume_prompt(p) for p in ("procedi", "/compact procedi", "continua", "riprendi", "/compact", "/compact modifica scripts/a.py", "")],
        (ev._check_l0_gate_one_shot is l0._check_l0_gate_one_shot, ev._read_anchor_meta is pia._read_anchor_meta, l0.write_signed_l0_gate is pia.write_signed_l0_gate, "pre-invocation" in hg_facade._VALID_SUBCOMMANDS, callable(cd._handle_pre_invocation_cli)),
        *got_pia_d,
    ]
    exp = [
        True, True, None, None, ("NK-PROMO-Z2", 2), "M-R2", 3, True, False,
        None, None, ("M-1", None), "CUR", "M-2", "M-3", True, None, True, False,
        True, True, None, True, None, True, True, True, "cid_z2_defer",
        (1, True, True, tempfile.gettempdir()), (True, True),
        (False, False, True, False, ["p"]), (True, "", True, ""),
        (True, True, True, "grant_expired", True, True, "grant_revoked"),
        ("live_val", "fb_val"),
        True, False, True, False, True, True, "ciao", True, False, True, False,
        [True, True, False, True, True, True, False], "", "ok",
        (True, False, True, False), "ciao", "primo", True, False, False, True, False,
        [True, True, True, True, False, False, False],
        (True, True, True, True, True),
        *exp_pia_d,
    ]
    return got, exp


def test_g2_fast_z2_anchors_l0_gate_and_grant_renewal(tmp_path: Path) -> None:
    """[C-026][C-028][C-083] Verify pre_invocation_anchors Z2 spawn/defer, L0 HMAC gate, re-exports, and grant renewal."""
    got, exp = _run_z2_anchors_l0_and_grant_renewal(tmp_path)
    assert got == exp


def _run_integrity_deep_edges(iaf: Any, jio: Any, repo: Path, tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    r_int = _make_g2_repo(tmp_path, "repo_iaf_d")
    (r_int / "nk_tracking" / "checkpoint_1.json").write_text('{"c":1}', encoding="utf-8")
    (r_int / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"ev":"ok"}\n', encoding="utf-8")
    ol_bad = tmp_path / "ol_bad.json"
    ol_bad.write_text("{bad", encoding="utf-8")
    ol_v1 = iaf._verify_oracle_lock_files(r_int, ol_bad)
    ol_bad.write_text("[1]", encoding="utf-8")
    ol_v2 = iaf._verify_oracle_lock_files(r_int, ol_bad)
    ol_bad.write_text('{"files": {}}', encoding="utf-8")
    ol_v3 = iaf._verify_oracle_lock_files(r_int, ol_bad)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hk_iaf_d"))
        mp.setattr(iaf, "read_commit_train_head", lambda *_a, **_k: {"seq": 1, "record_hash": "a" * 64})
        _, _ = iaf._handle_integrity("cid_tamp", r_int, init_mode=True, check_mode=False)
        (r_int / "nk_tracking" / "checkpoint_1.json").unlink()
        (r_int / "nk_genome" / "PATCH_NOTES.md").write_text("wiped", encoding="utf-8")
        tamp_res, tamp_rc = iaf._handle_integrity("cid_tamp", r_int, init_mode=False, check_mode=True)
        mp.setattr(iaf, "verify_valid_advanced_anchor", lambda *_a, **_k: (True, "VALID_ADVANCED", {"seq": 2}))
        adv_res, adv_rc = iaf._handle_integrity("cid_tamp", r_int, init_mode=False, check_mode=True)
        hk_dir = Path(jio._get_hooks_temp_dir_str())
        (hk_dir / "cid_corr_integrity.json").write_text("[1]", encoding="utf-8")
        corr1, _ = iaf._handle_integrity("cid_corr", r_int, init_mode=False, check_mode=True)
        (hk_dir / "cid_corr_integrity.json").write_text("{bad", encoding="utf-8")
        corr2, _ = iaf._handle_integrity("cid_corr", r_int, init_mode=False, check_mode=True)
        sn1, hit1 = iaf.compute_or_load_session_start_snapshot(r_int, lambda: {"x": 1}, key_path=tmp_path / "ct_ss.key", now_ts=100.0)
        sn2, hit2 = iaf.compute_or_load_session_start_snapshot(r_int, lambda: {"x": 2}, key_path=tmp_path / "ct_ss.key", now_ts=105.0)
        (hk_dir / f"session_start_cache_{iaf.repo_path_hash12(r_int)}.json").write_text("{bad", encoding="utf-8")
        _, hit3 = iaf.compute_or_load_session_start_snapshot(r_int, lambda: {"x": 3}, key_path=tmp_path / "ct_ss.key", now_ts=110.0)
        (hk_dir / f"session_start_cache_{iaf.repo_path_hash12(r_int)}.json").write_text(json.dumps({"hmac_sha256": "0" * 64}), encoding="utf-8")
        _, hit4 = iaf.compute_or_load_session_start_snapshot(r_int, lambda: {"x": 4}, key_path=tmp_path / "ct_ss.key", now_ts=115.0)
        chain_errs = (
            iaf._check_chain_and_latest_anchor([{"seq": 1}], {"commit_train_seq": True}, {}),
            iaf._check_chain_and_latest_anchor([{"seq": 1}], {"commit_train_seq": 2}, {}),
            iaf._check_chain_and_latest_anchor([{"seq": 1}, {"seq": 2}], {"commit_train_seq": 5}, {}),
            iaf._check_chain_and_latest_anchor([{"seq": 1}, {"seq": 2}], {"commit_train_seq": 0, "commit_train_head_hash": "0" * 64}, {}),
            iaf._check_chain_and_latest_anchor([{"seq": 1, "record_hash": "a" * 64, "staging_manifest_sha256": "b" * 64, "chain_anchor_sha256": "c" * 64}, {"seq": 2, "staging_manifest_sha256": "b" * 64, "chain_anchor_sha256": "c" * 64}], {"commit_train_seq": 1, "commit_train_head_hash": "a" * 64}, {"chain_anchor_sha256": "d" * 64}),
        )
    tp_pl = tmp_path / "tp_pl.jsonl"
    tp_pl.write_text("   \n{bad\n[1]\n" + json.dumps({"type": "GENERIC", "source": "MODEL", "content": "skip"}) + "\n" + json.dumps({"type": "USER_INPUT", "content": "u"}) + "\n" + json.dumps({"type": "PLANNER_RESPONSE", "content": "real plan"}) + "\n", encoding="utf-8")
    empty_pl = tmp_path / "empty_pl.jsonl"
    empty_pl.write_text("", encoding="utf-8")
    return [
        ol_v1, ol_v2, ol_v3, tamp_rc, len(tamp_res["violations"]) >= 2,
        adv_rc, adv_res["status"], corr1["status"], corr2["status"],
        (hit1, hit2, sn1["x"] == sn2["x"], hit3, hit4, all(isinstance(c, str) for c in chain_errs)),
        iaf._extract_last_planner_message(tp_pl),
        iaf._extract_last_planner_message(empty_pl),
        iaf._extract_last_planner_message(tmp_path / "no_pl.jsonl"),
        iaf._read_planner_window_lines(tmp_path / "no_pl.jsonl", 0),
        iaf._read_last_telemetry_line(r_int / "nk_tracking" / "rsi_telemetry.jsonl"),
    ], [
        ["Invalid JSON in oracle_lock.json"], ["Invalid root object in oracle_lock.json"], ["oracle_lock missing or empty files mapping"],
        1, True, 0, "VALID_ADVANCED", "CORRUPTED_SNAPSHOT", "CORRUPTED_SNAPSHOT",
        (False, True, True, False, False, True),
        "real plan", "", "", None, '{"ev":"ok"}',
    ]


def _run_integrity_and_json_io(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf, json_io as jio, stop_evidence as sec

    def _pipe_err() -> bytes:
        raise OSError("pipe")

    def _head_err(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError("corrupt")

    stubs = (
        None, SimpleNamespace(isatty=lambda: True), io.StringIO("   "), io.StringIO("{broken"),
        io.StringIO("[1, 2]"), io.StringIO('\ufeff{"a": 1}'),
        SimpleNamespace(buffer=SimpleNamespace(read=_pipe_err)), SimpleNamespace(buffer=io.BytesIO(b'{"b": 2}')),
        io.StringIO("123"), SimpleNamespace(buffer=io.BytesIO(b'\xff{"a": 1}')),
        SimpleNamespace(buffer=SimpleNamespace(read=lambda: '{"x": 1}')),
    )
    stdin_vals: List[Any] = []
    with pytest.MonkeyPatch.context() as mp:
        for stub in stubs:
            mp.setattr(sys, "stdin", stub)
            stdin_vals.append(jio._read_stdin_payload_ex())

    arr_f, bad_f = tmp_path / "arr.json", tmp_path / "bad.json"
    arr_f.write_text("[1, 2]", encoding="utf-8")
    bad_f.write_text("{oops", encoding="utf-8")
    lf_f, crlf_f = tmp_path / "lf.txt", tmp_path / "crlf.txt"
    lf_f.write_bytes(b"a\nb\n")
    crlf_f.write_bytes(b"a\r\nb\r\n")
    pn = "# Title\n\n## [2.0] New\n- line1\n## [1.0] Old\n- line0\n"

    junc_blocked = True
    junc_safe_none = True
    if sys.platform == "win32":
        import _winapi
        tgt, junc = tmp_path / "j_tgt_jio", tmp_path / "j_link_jio"
        tgt.mkdir()
        _winapi.CreateJunction(str(tgt), str(junc))
        try:
            junc_rep = jio._is_path_reparse_point(junc)
            jio._write_json_atomic_str(str(junc / "blocked.json"), {"x": 1})
            junc_blocked = not (tgt / "blocked.json").exists()
            jio._write_json_atomic_str(str(junc), {"a": 1})
            junc_safe_none = jio._read_json_safe(junc) is None
        finally:
            os.rmdir(str(junc))
    else:
        junc_rep = True

    repo = _make_g2_repo(tmp_path, "repo_int")
    (repo / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"ev":"ok"}\n', encoding="utf-8")
    t_file = repo / "tests" / "test_x.py"
    t_file.write_text("assert True\n", encoding="utf-8")
    sha = hashlib.sha256(t_file.read_bytes()).hexdigest()
    lock_file = repo / "nk_tracking" / "oracle_lock.json"
    files_map = {"tests/test_x.py": sha}
    lock_file.write_text(json.dumps({"files": files_map}), encoding="utf-8")
    miss_comb = any("combined_sha256" in v for v in iaf._verify_oracle_lock_files(repo, lock_file))
    combined_sha = hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()
    lock_file.write_text(json.dumps({"files": files_map, "combined_sha256": combined_sha}), encoding="utf-8")
    lock_ok = iaf._verify_oracle_lock_files(repo, lock_file)
    t_file.write_text("assert False\n", encoding="utf-8")
    lock_errs = iaf._verify_oracle_lock_files(repo, lock_file)

    repo2 = _make_g2_repo(tmp_path / "int_live")
    (repo2 / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"ev":"ok"}\n', encoding="utf-8")
    h_empty = iaf.resolve_hooks_config_sha256(repo2)
    hk_f = repo2 / ".agents" / "hooks.json"
    hk_f.parent.mkdir(parents=True, exist_ok=True)
    hk_f.write_text('{"PreToolUse": []}', encoding="utf-8")
    h_filled = iaf.resolve_hooks_config_sha256(repo2)
    scan_d = tmp_path / "scan_iaf"
    (scan_d / "sub").mkdir(parents=True)
    (scan_d / "__pycache__").mkdir()
    (scan_d / "a.txt").write_bytes(b"12345")
    (scan_d / "b.txt").write_bytes(b"123")
    (scan_d / "x.pyc").write_bytes(b"1234567890")
    (scan_d / "__pycache__" / "c.pyc").write_bytes(b"12345678901234567890")
    stack: List[str] = []
    cnt, max_mt, tot = iaf._scan_dir_entries(str(scan_d), stack)
    live_state = ("o", "h", {"scripts": [1, 2, 3]}, 5, "hash5")
    cached_ok = {"cached_at": 95.0, "oracle_lock_sha256": "o", "hooks_json_sha256": "h", "commit_train_seq": 5, "commit_train_head_hash": "hash5", "dir_mtimes": {"scripts": [1, 2, 3]}}

    with pytest.MonkeyPatch.context() as mp:
        for k in ("NK_HOOKS_TEMP_DIR", "TEMP", "TMP", "TMPDIR", "NK_CONVERSATION_ID"):
            mp.delenv(k, raising=False)
        end_nk = jio._get_hooks_temp_dir_str().lower().endswith("nk_hooks")
        mp.setenv("TEMP", str(tmp_path / "hooks_tmp"))
        target = tmp_path / "sub" / "state.json"
        target.parent.mkdir(parents=True)
        jio._write_json_atomic_safe(target, {"k": 1})
        tc, name = jio._extract_tool_identity({"toolCall": {"toolName": "read_file", "arguments": '{"path": "a.py"}'}})
        ro_checks = (
            jio._has_unsafe_readonly_args("bad"),  # type: ignore[arg-type]
            jio._has_unsafe_readonly_args({"CommandLine": "dir"}),
            jio._has_unsafe_readonly_args({"ReplacementChunks": ["x"]}),
            jio._has_unsafe_readonly_args({"ServerName": "s"}),
            jio._has_unsafe_readonly_args({"path": "a.py\x00evil"}),
            jio._has_unsafe_readonly_args({"path": "scripts/a.py", "CommandLine": ""}),
        )
        ft_file = Path(jio._get_hooks_temp_dir_str()) / "fasttrack_cid_p.json"
        ft_file.write_text('{"streak": "bad"}', encoding="utf-8")
        bad_streak = jio._read_fasttrack_streak("cid_p")
        jio._write_json_atomic_str(str(ft_file), {"streak": 32})
        ephem = jio._update_fasttrack_streak("cid_p", {"tool_name": "write_to_file"})
        for rec in ({"decision": "deny", "reason": "bad"}, {"ephemeralMessage": "warn"}, {}):
            jio._log_shadow_decision("cid_p", "write-gate", "PreToolUse", rec)
        sh_lines = len((Path(jio._get_hooks_temp_dir_str()) / "shadow_cid_p.jsonl").read_text(encoding="utf-8").splitlines())
        ft_seq = (
            jio._write_probe_record("cid_p", "PostToolUse", {"tool_name": "read_file"}),
            bad_streak, "ephemeralMessage" in ephem, jio._read_fasttrack_streak("cid_p"),
            jio._update_fasttrack_streak("cid_p", {"tool_name": "read_file"})["streak"],
            jio._update_fasttrack_streak("cid_p", {"tool_name": "write_to_file", "reset": True}),
            jio._read_fasttrack_streak("cid_p"),
            jio._update_fasttrack_streak("cid_ft", {"tool_name": "read_file"}),
            jio._update_fasttrack_streak("cid_ft", {"tool_name": "write_to_file"}),
            jio._read_fasttrack_streak("cid_ft"),
            jio._update_fasttrack_streak("cid_ft", {"tool_name": "invoke_subagent"}),
            jio._read_fasttrack_streak("cid_ft"),
        )
        mp.setattr(iaf, "read_commit_train_head", _head_err)
        ct_fb = iaf.attach_commit_train_anchor_fields(repo, {"k": 1})["commit_train_seq"]
        live_st = iaf._collect_live_integrity_state(repo2)
        uninit, rc_u = iaf._handle_integrity("cid_uninit", repo2, init_mode=False, check_mode=True)
        init_res, rc_i = iaf._handle_integrity("cid_ok", repo2, init_mode=True, check_mode=False)
        chk_res, rc_c = iaf._handle_integrity("cid_ok", repo2, init_mode=False, check_mode=True)
        mp.setattr(iaf, "_is_path_reparse_point", lambda _p: True)
        rep_hooks_sha = iaf.resolve_hooks_config_sha256(repo2)

        cfg_p = {"autonomous_context_shield": {"z3_tokens": 100}, "profiles": {"carbon": {"autonomous_context_shield": {"z3_tokens": 200}}}}
        mp.setenv("NK_MODEL_PROFILE", "generation")
        prof_gen = jio._pick_acs_profile_block(cfg_p)["z3_tokens"]
        mp.setenv("NK_MODEL_PROFILE", "custom")
        prof_cust = jio._pick_acs_profile_block(cfg_p)["z3_tokens"]
        sec_attr_live = jio._sec_attr("_MAX_STOP_RETRIES", 99) == sec._MAX_STOP_RETRIES
        mp.delitem(sys.modules, f"{jio.__package__}.stop_evidence", raising=False)
        sec_attr_fb = jio._sec_attr("_MAX_STOP_RETRIES", 99)

        hk_d = tmp_path / "hk_iaf"
        hk_d.mkdir()
        open_calls: List[str] = []
        attempts: List[int] = []
        orig_open = os.open

        def _flaky_open(p: str, fl: int, m: int = 0o777) -> int:
            attempts.append(1)
            if len(attempts) < 5:
                exc = OSError("busy")
                exc.winerror = 32  # type: ignore[attr-defined]
                raise exc
            return orig_open(p, fl, m)

        mp.setattr(os, "open", lambda *a, **_k: (open_calls.append("x"), -1)[1])
        mp.setattr(iaf, "_get_hooks_temp_dir_str", lambda: "")
        mp.setattr(iaf, "_is_path_reparse_str", lambda _p: False)
        iaf._record_hard_deny_event("cid_e", "write_file", "rsn", "RC", "cmd")
        mp.setattr(iaf, "_get_hooks_temp_dir_str", lambda: str(hk_d))
        mp.setattr(iaf, "_is_path_reparse_str", lambda _p: True)
        iaf._record_hard_deny_event("cid_r", "write_file", "rsn", "RC", "cmd")
        mp.setattr(os, "open", orig_open)
        mp.setattr(iaf, "_is_path_reparse_str", lambda _p: False)
        mp.setattr(iaf.time, "sleep", lambda _s: None)
        iaf._record_hard_deny_event("cid_ok", "write_file", "rsn", "RC", "echo hi")
        iaf._record_hard_deny_event("cid_ok", "", "rsn", "RC", "")
        mp.setattr(os, "open", _flaky_open)
        iaf._record_hard_deny_event("cid_retry", "write_file", "rsn", "RC", "cmd")
        hd_lines = [json.loads(ln) for ln in (hk_d / "hard_denies_cid_ok.jsonl").read_text(encoding="utf-8").splitlines()]

    got_iaf_d, exp_iaf_d = _run_integrity_deep_edges(iaf, jio, repo, tmp_path)
    got = [
        stdin_vals,
        jio._read_json_safe(arr_f), jio._read_json_safe(bad_f), jio._read_json_safe(target), jio._read_json_safe(tmp_path / "missing.json"),
        jio._sha256_file(lf_f) == jio._sha256_file(crlf_f), "[2.0] New" in jio._extract_first_section(pn),
        jio._extract_first_section("plain\nlines\nonly"), jio._extract_historical_headers(pn),
        junc_rep, junc_blocked, junc_safe_none, jio._is_path_reparse_point(tmp_path / "missing_file.json"),
        end_nk, jio._resolve_conv_id("", {}).startswith("default_"),
        jio._resolve_conv_id("", {"conversation_id": "cid_p"}), jio._resolve_conv_id("cid_cli", {"conversation_id": "cid_p"}),
        name, jio._extract_args_dict({}, tc), jio._extract_args_dict({"extra": 1}, {"arguments": "{bad_json"}), ro_checks,
        ft_seq, sh_lines,
        jio._wait_win_pipe_data(1, SimpleNamespace(PeekNamedPipe=lambda _h, _n: (4, 4)), 50.0),
        jio._wait_win_pipe_data(1, SimpleNamespace(PeekNamedPipe=lambda _h, _n: (0, 0)), 12.0),
        jio._is_win_pipe_empty(-1),
        (sec_attr_live, prof_gen, prof_cust, jio._pos_int(1, 99), jio._pos_int(0, 99), jio._pos_int(True, 99), sec_attr_fb),
        (miss_comb, lock_ok, len(lock_errs), ct_fb, isinstance(live_st, tuple) and len(live_st) == 8),
        (rc_u, uninit["status"], rc_i, init_res["status"], init_res["passed"], rc_c, chk_res["passed"]),
        (h_filled != h_empty, rep_hooks_sha == h_empty, cnt, tot, stack, max_mt >= 0),
        iaf._cached_snapshot_matches(cached_ok, live_state, 10.0, 100.0),
        iaf._cached_snapshot_matches(cached_ok, live_state, 10.0, 80.0),
        iaf._hooks_touched_in_range([{"seq": 2, "committed_files": [".agents/hooks.json"]}], 1, 2),
        iaf._hooks_touched_in_range([{"seq": 2, "committed_files": ["scripts/a.py"]}], 1, 2),
        (open_calls, len(attempts), (hd_lines[0]["tool"], hd_lines[0]["command_snippet"]), (hd_lines[1]["tool"], hd_lines[1]["command_snippet"])),
        *got_iaf_d,
    ]
    exp = [
        [({}, False), ({}, False), ({}, False), ({}, True), ({}, True), ({"a": 1}, False), ({}, False), ({"b": 2}, False), ({}, True), ({}, True), ({"x": 1}, False)],
        None, None, {"k": 1}, None, True, True, "plain\nlines\nonly", ["## [2.0] New", "## [1.0] Old"],
        True, True, True, False, True, True, "cid_p", "cid_cli",
        "read_file", {"path": "a.py"}, {"extra": 1}, (True, True, True, True, True, False),
        ({}, 0, True, 33, 33, {}, 0, {}, {}, 1, {}, 0), 3,
        False, True, False, (True, 200, 100, 1, 99, 99, 99),
        (True, [], 1, -1, True), (1, "UNINITIALIZED", 0, "INITIALIZED", True, 0, True),
        (True, True, 2, 8, [str(scan_d / "sub")], True), True, False, True, False,
        ([], 5, ("write_file", "echo hi"), ("run_command", "")),
        *exp_iaf_d,
    ]
    return got, exp


def test_g2_fast_integrity_and_json_io(tmp_path: Path) -> None:
    """[C-023][C-025] Verify json_io stdin/atomic/fasttrack/shadow/profiles and integrity_and_fasttrack cache/lock."""
    got, exp = _run_integrity_and_json_io(tmp_path)
    assert got == exp


def _run_stop_and_dispatch_deep_edges(se: Any, cd: Any, repo: Path, tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    big_anc = tmp_path / "big_anc.jsonl"
    big_anc.write_bytes((b'{"seq": 0}\n' * 3000) + b'{"seq": 99}\n')
    big_len = len(se._stop_read_tail_dicts(big_anc, max_bytes=256))
    emp_anc = tmp_path / "emp_anc.jsonl"
    emp_anc.write_text("", encoding="utf-8")
    non_dict_anc = tmp_path / "nd_anc.jsonl"
    non_dict_anc.write_text("[1, 2]\n", encoding="utf-8")
    scan_bad = se._stop_scan_lines_for_metrics(b"{bad\n[1]\n", 0, 0, 0, False)
    pick_m = (se._pick_fallback_mid("M-G", "M-L"), se._pick_fallback_mid("NK-ACS-AUTO", "M-L"), se._pick_fallback_mid("NK-ACS-AUTO", "NK-ACS-AUTO"), se._pick_fallback_mid("", ""))
    emp_tp = tmp_path / "emp_tp.jsonl"
    emp_tp.write_text("", encoding="utf-8")
    hk_se = tmp_path / "hk_se_d" / "nk_hooks"
    hk_se.mkdir(parents=True, exist_ok=True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_HOOKS_TEMP_DIR", str(hk_se))
        emp_tok = se._stop_read_tokens_and_epoch(emp_tp, "c_emp")
        (hk_se / "fastguard_c_tr.json").write_text(json.dumps({"byte_offset": 99999, "compaction_epoch": 2}), encoding="utf-8")
        tr_tp = tmp_path / "tr_tp.jsonl"
        tr_tp.write_text('{"input_tokens": 50}\n', encoding="utf-8")
        tr_tok = se._stop_read_tokens_and_epoch(tr_tp, "c_tr")
        mp.setattr(se, "_WORKSPACE_ROOT", tmp_path / "no_cfg")
        idle_no_cfg = se._stop_load_idle_thresholds(tmp_path / "no_cfg")
        with contextlib.redirect_stdout(io.StringIO()) as b_parse:
            rc_se_bad = se._handle_stop_evidence_cli(SimpleNamespace(project_root=str(repo), shadow=False, enforce_stop=True, native_contract=True, event="Stop"), "cid_sb", {}, True)
        with contextlib.redirect_stdout(io.StringIO()) as b_term:
            rc_se_term = se._handle_stop_evidence_cli(SimpleNamespace(project_root=str(repo), shadow=False, enforce_stop=False, native_contract=False, event="Stop"), "cid_sb", {"terminationReason": "MAX_STEPS"}, False)
        with contextlib.redirect_stdout(io.StringIO()) as b_clean:
            rc_se_clean = se._handle_stop_evidence_cli(SimpleNamespace(project_root=str(repo), shadow=False, enforce_stop=False, native_contract=False, event="Stop"), "cid_sb", {"terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "content": "done"}, False)
        ns_ss_ok = cd._build_session_start_out(True, True, True, None, "INITIALIZED", True, "generation")
        ns_ss_warn = cd._build_session_start_out(True, False, False, "gov_err", "VIOLATION", False, "generation")
        ns_ss_plain = cd._build_session_start_out(False, False, False, "gov_err", "VIOLATION", False, "generation")
        mp.setattr(cd, "_read_fasttrack_streak", lambda _c: 35)
        with contextlib.redirect_stdout(io.StringIO()):
            cd._handle_fasttrack_cli(SimpleNamespace(native_contract=True, event="PreInvocation", shadow=True), "cid_ft_sh", {})
        with contextlib.redirect_stdout(io.StringIO()) as b_ft_post:
            cd._handle_fasttrack_cli(SimpleNamespace(native_contract=True, event="PostToolUse", shadow=False), "cid_ft_sh", {"tool_name": "read_file"})
        with contextlib.redirect_stdout(io.StringIO()) as b_ft_eph:
            cd._handle_fasttrack_cli(SimpleNamespace(native_contract=True, event="PreToolUse", shadow=False), "cid_ft_sh", {"tool_name": "write_file"})
        with contextlib.redirect_stdout(io.StringIO()) as b_wg_bad:
            cd._handle_write_gate_cli(SimpleNamespace(event="PreToolUse", shadow=False, native_contract=True, project_root=str(repo), strict_external=False, target="", command="", content=""), "cid_wg", {}, True)
        mp.setattr("_internal.nk_hook_gate.pre_invocation.main", lambda argv: len(argv))
        pre_cli_rc = cd._handle_pre_invocation_cli(SimpleNamespace(event="PreInvocation", native_contract=True, conversation_id="cid1", transcript="t.jsonl", project_root=str(repo)))
        mp.setattr(sys, "stdin", io.StringIO('{"tool_name": "read_file", "tool_input": {"path": "scripts/ok.py"}}'))
        mp.setenv("NK_HOOK_DEBUG", "1")
        with contextlib.redirect_stdout(io.StringIO()):
            rc_dbg_probe = cd.dispatch_hook_cli(SimpleNamespace(subcommand="probe", event="PostToolUse", conversation_id="cid1", target="", command="", init=False, check=False, project_root=str(repo)))
            rc_unk_sub = cd.dispatch_hook_cli(SimpleNamespace(subcommand="unknown_sub", event="PostToolUse", conversation_id="cid1", target="", command="", init=False, check=False, project_root=str(repo)))
        anc_r = _make_g2_repo(tmp_path, "se_anc_r")
        (anc_r / "nk_tracking" / "sessions" / "cid_se").mkdir(parents=True, exist_ok=True)
        (anc_r / "nk_tracking" / "sessions" / "cid_se" / "session_anchor.jsonl").write_text(
            json.dumps({"turn": 2, "milestone_id": "M-S1", "timestamp": "2026-11-26T10:00:00Z"}) + "\n", encoding="utf-8",
        )
        (anc_r / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text(
            "\n".join((
                json.dumps({"event": "OTHER", "milestone_id": "X"}),
                json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-PROMO-NEW", "timestamp": "2026-11-26T12:00:00Z"}),
            )) + "\n",
            encoding="utf-8",
        )
        anc_promo = se._stop_read_anchor_meta([anc_r], {}, conv_id="cid_se", default_turn=0)
        no_anc_r = _make_g2_repo(tmp_path, "se_no_anc")
        anc_empty = se._stop_read_anchor_meta([no_anc_r], {}, conv_id="cid_se", default_turn=0)
        with contextlib.redirect_stdout(io.StringIO()):
            rc_bad_cnt = se._emit_stop_warn_or_retry(SimpleNamespace(shadow=False, enforce_stop=True, native_contract=True, event="Stop"), tmp_path / "r_bc.json", "h1", "w", lambda _p: {"count": "bad"}, lambda *_a: None, lambda _p: False, lambda *_a: None, "cid_sb")
        (anc_r / "scripts" / "nk_session_handoff.py").write_text("# h\n", encoding="utf-8")
        with pytest.MonkeyPatch.context() as mp_se:
            mp_se.setattr(se, "_stop_read_tokens_and_epoch", lambda *_a: (300_000, 10, 1))
            mp_se.setattr(se, "_resolve_stop_handoff_script", lambda: anc_r / "scripts" / "nk_session_handoff.py")
            mp_se.setattr(se, "_spawn_idle_checkpoint_proc", lambda *_a: (_ for _ in ()).throw(OSError("spawn")))
            se._maybe_spawn_stop_idle_checkpoint("cid_se", anc_r, tr_tp, {})
        mp.setattr(se, "open", lambda *_a, **_k: (_ for _ in ()).throw(OSError("open")), raising=False)
        tok_open_err = se._stop_read_tokens_and_epoch(tr_tp, "c_no_fg")
        mp.delattr(se, "open", raising=False)
        mp.setattr(sys, "stdin", io.StringIO('{"tool_name": "manage_task", "tool_input": {"Input": "run_x"}}'))
        cd_cmd_in = cd._extract_shadow_cmd_str(SimpleNamespace(command=""), {"tool_name": "manage_task", "tool_input": {"Input": "run_x"}})
        with contextlib.redirect_stdout(io.StringIO()) as b_sh_allow:
            rc_sh_allow = cd._emit_shadow_write_gate_resp(SimpleNamespace(command="", native_contract=True, event="PreToolUse", project_root=str(repo)), "cid_sh_c", {}, {"decision": "deny", "reason": "x"})
        with contextlib.redirect_stdout(io.StringIO()):
            rc_int_d = cd.dispatch_hook_cli(SimpleNamespace(subcommand="integrity", event="Unknown", conversation_id="cid1", target="", command="", init=False, check=True, project_root=str(repo)))
            rc_ss_d = cd.dispatch_hook_cli(SimpleNamespace(subcommand="session-start", event="SessionStart", conversation_id="cid1", target="", command="", init=False, check=False, native_contract=False, project_root=str(repo)))
        mp.setattr("_internal.nk_hook_gate.stop_evidence._handle_stop_evidence_cli", lambda *_a: 4)
        rc_stop_d = cd._dispatch_payload_subcmd(SimpleNamespace(subcommand="stop-evidence"), "cid1", {}, False)
    return [
        big_len >= 1, se._stop_read_tail_dicts(emp_anc), se._stop_read_tail_dicts(non_dict_anc),
        scan_bad, pick_m, emp_tok, tr_tok[2],
        se._stop_parse_iso_ns({}), se._stop_pick_acs("bad", "generation"), se._stop_pick_acs({"autonomous_context_shield": {"z": 1}}, "generation"),
        idle_no_cfg, se._lookup_stop_tp_path("default_1"),
        (rc_se_bad, "Malformed" in b_parse.getvalue(), rc_se_term, rc_se_clean, b_clean.getvalue().strip()),
        (ns_ss_ok, "injectSteps" in ns_ss_warn, ns_ss_plain["governance_lock_error"]),
        (b_ft_post.getvalue().strip(), b_ft_eph.getvalue().strip(), json.loads(b_wg_bad.getvalue())["decision"]),
        (pre_cli_rc, rc_dbg_probe, rc_unk_sub),
        anc_promo, anc_empty, rc_bad_cnt, tok_open_err,
        (cd_cmd_in, rc_sh_allow, json.loads(b_sh_allow.getvalue())["decision"], rc_int_d in (0, 1), rc_ss_d, rc_stop_d),
    ], [
        True, [], [], (0, 0, 0), ("M-G", "M-L", "NK-GEN-9.2.0-CLEAN-CHECKPOINT", ""), (0, 0, 0), 3,
        0, None, {"z": 1}, (250_000, 150), None,
        (0, True, 0, 0, "{}"), ({}, True, "gov_err"), ("{}", "{}", "deny"), (9, 0, 0),
        ("M-PROMO-NEW", 2), ("NK-ACS-AUTO", 0), 0, (0, 0, 0),
        ("run_x", 0, "allow", True, 0, 4),
    ]


def _run_pregate_and_facade_deep_edges(pf: Any, hg: Any, hg_init: Any, repo: Path, tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    fj_errs: List[bool] = []
    for bad_j in ('{1:2}', '{"a" 1}', '{"a":1 2}', '{"a":1', '[1 2]', '[1', ''):
        try:
            pf._fast_json_parse_val(bad_j, 0, len(bad_j), lambda s, i, _t: ("x", i + 2))
            fj_errs.append(False)
        except ValueError:
            fj_errs.append(True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sys, "stdin", io.StringIO("raw_s"))
        s_raw = pf._pregate_read_stdin_raw()
        mp.setattr(sys, "stdin", SimpleNamespace(buffer=SimpleNamespace(read=lambda: (_ for _ in ()).throw(OSError("e")))))
        s_err = pf._pregate_read_stdin_raw()
        mp.setattr(sys, "stdin", SimpleNamespace(buffer=SimpleNamespace(read=lambda: (_ for _ in ()).throw(OSError("e")))))
        inl_err = hg._inline_read_stdin_raw()
        mp.setenv("NK_HOOKS_TEMP_DIR", "%BAD%")
        hd_bad = pf._pregate_resolve_hooks_dir()
        mp.delenv("NK_HOOKS_TEMP_DIR", raising=False)
        mp.setenv("TEMP", str(tmp_path / "pf_t"))
        hd_ok = pf._pregate_resolve_hooks_dir()
        mp.setenv("NK_AUTONOMOUS_QUEUE_PATH", "q.json")
        q_env = pf._stop_has_pending_queue_or_tp("cid1", False, "RUNNING", False, False, {})
        mp.setenv("NK_HOOK_DEBUG", "1")
        elig_dbg = pf._pregate_cli_eligible(SimpleNamespace(subcommand="write-gate", event="PreToolUse", shadow=False, target="", command="", content=""))
        inl_dbg = hg._try_inline_ro_only(["--ro-only"])
        for ek in ("HOME", "USERPROFILE", "LOCALAPPDATA", "TEMP", "TMP"):
            mp.setenv(ek, str(tmp_path / "pf_other_env"))
        ws_s = pf._pregate_resolve_ws(SimpleNamespace(project_root=None), {"cwd": str(repo)})
    haz = [
        hg_init._has_ps_posix_dquote_hazard('echo "ok"'),
        hg_init._has_ps_posix_dquote_hazard('echo \\"a;rm -rf /\\"'),
        hg_init._is_builtin_or_mcp_ro(["antigravity", "builtin", "skills", "sk", "SKILL.md"], Path("SKILL.md")),
        hg_init._is_builtin_or_mcp_ro(["antigravity", "mcp", "srv", "t.json"], Path("t.json")),
        hg_init._is_plugin_skill_ro(["config", "plugins", "cf", "skills", "s", "SKILL.md"], Path("SKILL.md")),
    ]
    return [
        fj_errs, pf._try_fast_json_dict("{}"), pf._try_fast_json_dict("[]"),
        s_raw, s_err, inl_err, hd_bad, hd_ok is not None, q_env, elig_dbg, inl_dbg,
        ws_s is not None, pf._pregate_extract_ro_args({"tool_name": "write_file"}),
        pf._pregate_ro_args_clean({"CommandLine": "dir"}), pf._pregate_ro_args_clean({"Pattern": "x\x00y"}),
        haz, "main" in dir(hg),
        hg._try_inline_ro_only(["write-gate"]), hg._try_inline_preinvocation_idle(["write-gate"]),
        hg._parse_flag_value(["--shadow"], {"--event": "event"}),
        hg._inline_ro_payload_valid("{bad", str(repo)), hg._inline_ro_payload_valid("[]", str(repo)),
    ], [
        [True] * 7, {}, None, "raw_s", None, None, None, True, True, False, None,
        True, None, False, False, [False, True, True, True, True], True, None, None, None, False, False,
    ]


def _run_stop_evidence_and_cli_dispatch(tmp_path: Path) -> Tuple[List[Any], List[Any]]:
    import _internal as int_pkg
    import _internal.nk_common as nkc_pkg
    from _internal.nk_common import lane_registry as lr, nvme_storage_guards as nsg, oracle_lock as aq, session_grant_store as sgs
    import _internal.nk_hook_gate as hg_init
    from _internal.nk_hook_gate import cli_dispatch as cd, orch_tree_state as ots, pregate_fast as pf, stop_evidence as se

    hg = load_nk_script_module("nk_hook_gate")
    repo = _make_g2_repo(tmp_path, "repo_se")
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    (repo / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "l_w3" / "scripts").mkdir(parents=True)
    ok_f = repo / ".staging" / "lanes" / "l_w3" / "scripts" / "ok.py"
    ok_f.write_text("X = 1\n", encoding="utf-8")
    hub_sub = tmp_path / "parent_ws" / "NK_Hub"
    (hub_sub / "scripts").mkdir(parents=True)
    plain_dir = tmp_path / "plain_only"
    plain_dir.mkdir()
    ext_f = tmp_path / "outside.txt"
    ext_f.write_text("ok", encoding="utf-8")

    tp_se = tmp_path / "tp_se.jsonl"
    tp_se.write_text(json.dumps({"usage": {"input_tokens": 300, "cache_read_tokens": 25}}) + "\n", encoding="utf-8")
    anc = tmp_path / "session_anchor.jsonl"
    anc_missing = se._stop_read_tail_dicts(anc)
    anc.write_text('{"seq": 1}\n{"seq": 2}\n', encoding="utf-8")
    anc_len = len(se._stop_read_tail_dicts(anc))
    anc.write_text('{"seq": 1}\n{corrupt\n', encoding="utf-8")
    retry_f = tmp_path / "retry_clean.json"
    retry_f.write_text('{"count": 3}', encoding="utf-8")

    (repo / "nk_tracking" / "sessions" / "cid_loc").mkdir(parents=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_loc" / "session_anchor.jsonl", {"milestone_id": "M-NEW", "turn": 3, "timestamp_ns": 9_000})
    _append_jsonl(repo / "nk_tracking" / "anchor" / "session_anchor.jsonl", {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-OLD", "timestamp_ns": 1_000})
    pay_anchor = se._stop_read_anchor_meta([repo], {"milestoneId": "M-PAY"}, conv_id="default_x")
    part_tp = tmp_path / "part.jsonl"
    part_tp.write_bytes(b'{"input_tokens": 10}')
    sub_tp = tmp_path / "sub_stop.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>x"}) + "\n", encoding="utf-8")
    mtx_pair = (True, False)
    if sys.platform == "win32":
        norm = os.path.realpath(str(repo)).lower().replace("/", "\\").rstrip("\\")
        hdl, acq, _ = nsg.create_or_open_named_mutex(f"Local\\NK_RepoBatchLock_{hashlib.sha256(norm.encode('utf-8')).hexdigest()[:16]}", wait_ms=50)
        try:
            b_yes = se._stop_is_batch_mutex_or_wal_busy([repo]) if acq else False
        finally:
            nsg.release_win32_mutex(hdl)
        mtx_pair = (b_yes, se._stop_is_batch_mutex_or_wal_busy([repo]))

    hooks_d = tmp_path / "hk_se_cd" / "nk_hooks"
    hooks_d.mkdir(parents=True)
    key_p = tmp_path / "se_hmac.key"
    key_p.write_bytes(b"q" * 32)
    args_se = SimpleNamespace(project_root=str(repo), shadow=False, enforce_stop=True, native_contract=True, event="Stop")

    with pytest.MonkeyPatch.context() as mp:
        for ek, ev in (("NK_HOOKS_TEMP_DIR", hooks_d), ("NK_PARALLEL_DIR", tmp_path / "par_se"), ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", key_p), ("NK_SESSION_GRANT_HMAC_KEY_PATH", key_p), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", key_p), ("LOCALAPPDATA", tmp_path / "lapp_se")):
            mp.setenv(ek, str(ev))
        se._maybe_spawn_stop_idle_checkpoint("cid_sub", repo, sub_tp, {})
        sub_ckpt_exists = (hooks_d / "stop_ckpt_cid_sub.json").exists()

        (repo / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(json.dumps({"profiles": {"generation": {"autonomous_context_shield": {"z1_tokens": 50, "z2_steps": 10}}}}), encoding="utf-8")
        (repo / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text(json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-GEN-6.0", "timestamp": "2026-11-29T10:00:00Z", "turn": 2, "conversation_id": "cid_se"}) + "\n", encoding="utf-8")
        tp_idle = tmp_path / "tp_idle.jsonl"
        line1, line2 = '{"type":"USER_INPUT"}\n', json.dumps({"input_tokens": 120, "cache_read_tokens": 30}) + "\n"
        tp_idle.write_text(line1 + line2, encoding="utf-8")
        (hooks_d / "fastguard_cid_se.json").write_text(json.dumps({"byte_offset": len(line1.encode("utf-8")), "last_actual_tokens": 10, "steps": 1, "compaction_epoch": 1}), encoding="utf-8")
        spawned: List[List[str]] = []
        mp.setattr(se, "_SCRIPT_DIR", repo / "scripts")
        mp.setattr(se, "_WORKSPACE_ROOT", repo)
        mp.setattr(se, "_stop_is_batch_mutex_or_wal_busy", lambda _r: False)
        mp.setattr("subprocess.Popen", lambda cmd, **kw: spawned.append(list(cmd)) or SimpleNamespace(pid=1))
        se._maybe_spawn_stop_idle_checkpoint("cid_se", repo, tp_idle, {})
        idle_ckpt_ok = (len(spawned), (hooks_d / "stop_ckpt_cid_se.json").is_file(), se._stop_load_idle_thresholds(repo), se._stop_read_tokens_and_epoch(tp_idle, "cid_se"), se._stop_read_anchor_meta([repo], {}, "cid_se", default_turn=0))

        with contextlib.redirect_stdout(io.StringIO()) as buf_s1:
            se._handle_stop_evidence_cli(args_se, "cid_somega_1", {"content": "Status CONVERGED_OPTIMAL"}, False)
        out_s1 = json.loads(buf_s1.getvalue())["decision"]

        sgs.issue_session_grant(repo, "cid_q2", "a" * 64, "a" * 64, max_promotions=5, key_path=key_p)
        aq.save_queue_state(repo, {"queue_id": "q1", "conv_id": "cid_q2", "active_wave": "W5", "status": "RUNNING", "pending_lanes": ["lane_b"], "completed_lanes": []}, key_path=key_p)
        (hooks_d / "fastguard_cid_q2.json").write_text(json.dumps({"compaction_epoch": 1, "is_z3": False}), encoding="utf-8")
        decs_q: List[Dict[str, Any]] = []
        for _ in range(4):
            with contextlib.redirect_stdout(io.StringIO()) as b_q:
                se._handle_stop_evidence_cli(args_se, "cid_q2", {"content": "Wave step idle."}, False)
            decs_q.append(json.loads(b_q.getvalue()))

        (hooks_d / "fastguard_cid_cp.json").write_text(json.dumps({"is_z3": True}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as b_cp1:
            rc_cp1 = se._handle_stop_evidence_cli(args_se, "cid_cp", {"content": "100% PASS"}, False)
        r_cp1 = json.loads(b_cp1.getvalue())
        (hooks_d / "fastguard_cid_cp.json").unlink()
        aq.save_queue_state(repo, {"queue_id": "qc", "conv_id": "cid_cp", "status": "PAUSED_COMPACT", "pending_lanes": ["l1"]}, key_path=key_p)
        with contextlib.redirect_stdout(io.StringIO()) as b_cp2:
            rc_cp2 = se._handle_stop_evidence_cli(args_se, "cid_cp", {"content": "100% PASS"}, False)
        r_cp2 = json.loads(b_cp2.getvalue())

        with contextlib.redirect_stdout(io.StringIO()) as b_a6_1:
            se._handle_stop_evidence_cli(args_se, "cid_a6", {"content": "100% PASSED"}, False)
        r_a6_1 = json.loads(b_a6_1.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as b_a6_2:
            se._handle_stop_evidence_cli(args_se, "cid_a6", {"content": "100% PASSED"}, False)
        r_a6_2 = json.loads(b_a6_2.getvalue())

        warn_outs: List[Tuple[int, Dict[str, Any]]] = []
        sh_calls: List[str] = []
        for a_obj, rf_p, rd_fn in (
            (SimpleNamespace(shadow=False, enforce_stop=True, native_contract=False, event="Stop"), tmp_path / "rt1.json", lambda _p: {}),
            (SimpleNamespace(shadow=True, enforce_stop=True, native_contract=True, event="Stop"), tmp_path / "rt2.json", lambda _p: {}),
            (SimpleNamespace(shadow=False, enforce_stop=False, native_contract=True, event="Stop"), tmp_path / "rt3.json", lambda _p: {}),
        ):
            with contextlib.redirect_stdout(io.StringIO()) as b_w:
                rc_w = se._emit_stop_warn_or_retry(a_obj, rf_p, "h1", "warn", rd_fn, lambda *_a: None, lambda _p: False, lambda *_a: sh_calls.append("s"), "cid1")
            warn_outs.append((rc_w, json.loads(b_w.getvalue())))

        qf = tmp_path / "qc.json"
        writes_q: List[Dict[str, Any]] = []
        q_outs: List[Tuple[int, Dict[str, Any]]] = []
        for a_obj, st_q in (
            (SimpleNamespace(native_contract=True), {"waves": 2, "stalls": 0, "progress_sig": ""}),
            (SimpleNamespace(native_contract=True), {"waves": 2, "stalls": 0, "progress_sig": "x"}),
            (SimpleNamespace(native_contract=False), {"waves": 0, "stalls": 0, "progress_sig": "x"}),
        ):
            with contextlib.redirect_stdout(io.StringIO()) as b_qo:
                rc_qo = se._emit_queue_continuation_or_allow(a_obj, qf, "q_go", {"max_promotions": 2 if not st_q["progress_sig"] else 5}, lambda _p, d=st_q: d, lambda _p, d: writes_q.append(d), lambda _p: False)
            q_outs.append((rc_qo, json.loads(b_qo.getvalue())))

        mp.setattr(se, "_stop_is_verified_compaction", lambda r: bool(r.get("compact")))
        m_res1 = se._stop_scan_lines_for_metrics(b'{"compact": true}\n{"compact": true}\n{"actual_context_tokens": 42}\n', 0, 0, 1, False)
        m_res2 = se._stop_scan_lines_for_metrics(b'{"compact": true}\n', 5, 2, 1, True)

        lr.register_lane(repo, "s_fast", "cid_own", base_repo_seq=0)
        ns_cd = SimpleNamespace(shadow=False, target="", command="", content="", project_root=str(repo), native_contract=True)
        ok_stg = json.loads(cd._fast_staging_write_gate_resp(ns_cd, {"tool_name": "write_file", "tool_input": {"Path": str(repo / ".staging" / "lanes" / "s_fast" / "scripts" / "ok.py")}}, conv_id="cid_own") or "{}")
        den_stg = json.loads(cd._fast_staging_write_gate_resp(ns_cd, {"tool_name": "write_file", "tool_input": {"Path": str(repo / ".staging" / "lanes" / "s_fast" / "scripts" / "ok.py")}}, conv_id="cid_foreign") or "{}")
        lr.release_lane(repo, "s_fast", None, force=True)

        with contextlib.redirect_stdout(io.StringIO()) as b_ss:
            cd._handle_session_start(SimpleNamespace(project_root=str(repo), native_contract=False), "cid_z2_defer", {})
        ss_out = json.loads(b_ss.getvalue())

        rel_calls: List[Any] = []
        mp.setattr(ots, "release_orch_tree_mode", lambda *_a, **k: rel_calls.append(k.get("expected_mode")) or True)
        tw_pay = {"tool_name": "invoke_subagent", "tool_input": {"TypeName": "teamwork"}}
        cd._maybe_release_orch_on_posttooluse(SimpleNamespace(event="PreToolUse", project_root=str(repo)), "cid_ft", tw_pay)
        cd._maybe_release_orch_on_posttooluse(SimpleNamespace(event="PostToolUse", project_root=str(repo)), "cid_ft", {})
        cd._maybe_release_orch_on_posttooluse(SimpleNamespace(event="PostToolUse", project_root=str(repo)), "cid_ft", tw_pay)
        mp.setattr(cd, "_read_fasttrack_streak", lambda _c: 32)
        with contextlib.redirect_stdout(io.StringIO()) as b32:
            rc32 = cd._handle_fasttrack_cli(SimpleNamespace(native_contract=True, event="PreInvocation", shadow=False), "cid_ft", {})
        mp.setattr(cd, "_read_fasttrack_streak", lambda _c: 33)
        with contextlib.redirect_stdout(io.StringIO()) as b33:
            rc33 = cd._handle_fasttrack_cli(SimpleNamespace(native_contract=True, event="PreInvocation", shadow=False), "cid_ft", {})

        ns_sh = SimpleNamespace(subcommand="write-gate", event="PreToolUse", project_root=str(repo), shadow=True, native_contract=True, command="", target="", content="")
        pay_sh = {"tool_name": "run_command", "tool_input": {"CommandLine": "rm -rf scripts/"}}
        with contextlib.redirect_stdout(io.StringIO()) as b_sh:
            rc_sh = cd._emit_shadow_write_gate_resp(ns_sh, "c_w3", pay_sh, {"decision": "deny"})
        out_sh = json.loads(b_sh.getvalue())

        mp.delitem(vars(cd), "_handle_stop_evidence_cli", raising=False)
        fn_stop_lazy = cd._handle_stop_evidence_cli
        cd_attr_err = False
        try:
            getattr(cd, "__missing_w2d3_attr__")
        except AttributeError:
            cd_attr_err = True

    with pytest.MonkeyPatch.context() as mp:
        for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "TEMP", "TMP", "NK_CONVERSATION_ID", "NK_HOOK_DEBUG", *pf._PREGATE_EX06_ENV, *hg._FAST_EX06_ENV):
            mp.delenv(k, raising=False)
        for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "TEMP", "TMP"):
            mp.setenv(k, str(tmp_path / "env_pg"))
        sens_pf = tuple(m for m in pf._PREGATE_SENSITIVE if m != "appdata")
        sens_hg = tuple(m for m in hg._PREGATE_SENSITIVE if m != "appdata")
        sens_cd = tuple(m for m in cd._RO_SENSITIVE_MARKERS if m != "appdata")
        sens_f = tuple(m for m in hg._FAST_D4_MARKERS if m != "appdata")
        mp.setattr(pf, "_PREGATE_SENSITIVE", sens_pf)
        mp.setattr(hg, "_PREGATE_SENSITIVE", sens_hg)
        mp.setattr(cd, "_RO_SENSITIVE_MARKERS", sens_cd)
        mp.setattr(hg, "_FAST_D4_MARKERS", sens_f)
        mp.setattr(hg, "_PREGATE_SENSITIVE", sens_hg)

        ns_pg = hg._parse_hook_cli_args(["write-gate", "--event=PreToolUse", "--native-contract", "--project-root", str(repo)])
        mp.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": "read_file", "tool_input": {"path": "scripts/pkg/a.py"}})))
        with contextlib.redirect_stdout(io.StringIO()) as b_ro:
            rc_ro_hg = hg._try_pregate_ro_allow(ns_pg)
        out_ro_hg = json.loads(b_ro.getvalue())
        mp.setattr(sys, "stdin", io.StringIO('{"ok": 1}'))
        with contextlib.redirect_stdout(io.StringIO()):
            rc_probe = hg.main(["probe", "--event", "PostToolUse"])

        ep, ex_d = cd._ro_env_prefixes(), cd._ro_exact_dirs()
        args_cd = SimpleNamespace(project_root=str(repo), native_contract=True, shadow=False, target="", command="", content="")
        resp_cd_allow = json.loads(cd._eval_ro_deep_resp("read_file", {"path": "scripts/pkg/a.py"}, args_cd, {}, "cid_cd1"))
        resp_cd_deny = json.loads(cd._eval_ro_deep_resp("read_file", {"path": str(tmp_path / "env_pg" / "nk_hub" / "k.key")}, args_cd, {}, "cid_cd1"))
        resp_fast_allow = json.loads(cd._fast_readonly_write_gate_resp(args_cd, {"tool_name": "read_file", "tool_input": {"path": "scripts/a.py"}}, "") or "{}")
        resp_fast_deny = json.loads(cd._fast_readonly_write_gate_resp(args_cd, {"tool_name": "read_file", "tool_input": {"path": ".env"}}, "") or "{}")
        mp.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hk_cdh" / "nk_hooks"))
        cd._init_session_hmac_keys_safe()

        toks_inl = ["write-gate", "--event", "PreToolUse", "--native-contract", "--project-root", str(repo), "--ro-only"]
        ws_inl = hg._inline_safe_ws(str(repo), {})
        mp.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": "read_file", "tool_input": {"path": "scripts/a.py"}})))
        with contextlib.redirect_stdout(io.StringIO()) as b_inl1:
            rc_inl1 = hg._try_inline_ro_only(toks_inl)
        out_inl1 = json.loads(b_inl1.getvalue())
        mp.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": "read_file", "tool_input": {"path": ".env"}})))
        rc_inl2 = hg._try_inline_ro_only(toks_inl)
        inl_peek = sys.stdin.read()

        mp.setattr(sys, "stdin", io.StringIO("{}"))
        with contextlib.redirect_stdout(io.StringIO()) as b_preinv:
            rc_preinv = hg._try_inline_entrypoint(["pre-invocation", "--event", "PreInvocation"])
        out_preinv = b_preinv.getvalue().strip()

        mp.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": "read_file", "tool_input": {"path": "scripts/ok.py"}})))
        with contextlib.redirect_stdout(io.StringIO()) as b_pf_ro:
            pf_ro_rc = pf._try_pregate_ro_allow(ns_pg)
        pf_ro_out = json.loads(b_pf_ro.getvalue())

        hk_pf = tmp_path / "hk_pf_w3" / "nk_hooks"
        hk_pf.mkdir(parents=True)
        mp.setenv("NK_HOOKS_TEMP_DIR", str(hk_pf))
        ns_stop_pf = pf._parse_hook_cli_args(["stop-evidence", "--event", "Stop", "--native-contract", "--conversation-id", "cid_ok"])
        (hk_pf / "stop_retry_cid_ok.json").write_text("{}", encoding="utf-8")
        mp.setattr(sys, "stdin", io.StringIO(json.dumps({"terminationReason": "NO_TOOL_CALL", "content": "fatto"})))
        stop_pf_retry = pf._try_pregate_stop_fast(ns_stop_pf)
        (hk_pf / "stop_retry_cid_ok.json").unlink()
        mp.setattr(sys, "stdin", io.StringIO(json.dumps({"terminationReason": "ERROR", "content": ""})))
        with contextlib.redirect_stdout(io.StringIO()) as b_pf_st:
            stop_pf_rc = pf._try_pregate_stop_fast(ns_stop_pf)
        stop_pf_out = json.loads(b_pf_st.getvalue())

        mp.delenv("NK_AUTONOMOUS_QUEUE_PATH", raising=False)
        q_dir = tmp_path / "env_pg" / "nk_hub" / "queues"
        q_dir.mkdir(parents=True)
        q_empty = pf._stop_has_pending_queue_or_tp("cid_ok", False, "RUNNING", False, False, {})
        (q_dir / "q1.json").write_text("{}", encoding="utf-8")
        q_nonempty = pf._stop_has_pending_queue_or_tp("cid_ok", False, "RUNNING", False, False, {})
        (q_dir / "q1.json").unlink()
        no_tp_idle = pf._stop_has_pending_queue_or_tp("cid_ok", False, "NO_TOOL_CALL", False, False, {"transcriptPath": "x"})

        mp.setattr(pf.os.path, "islink", lambda _p: True)
        pf_is_rep = pf._pregate_is_reparse(str(repo))
        pf_cli_errs: List[bool] = []
        for bad_cli in (["--unknown-flag"], ["--event", "-h"], ["--event", "--help"], ["--event"], ["write-gate", "probe"]):
            try:
                pf._parse_hook_cli_args(bad_cli)
                pf_cli_errs.append(False)
            except SystemExit:
                pf_cli_errs.append(True)
        pf._pregate_restore_stdin('{"r":1}')
        pf_restored = sys.stdin.read()

        mp.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b'{"a":1}')))
        inl_stdin = hg._inline_read_stdin_raw()

        tp_low = os.path.realpath(str(tmp_path / "env_pg")).replace("\\", "/").lower().rstrip("/")
        mp.setattr(pf, "_active_sensitive_markers", lambda: ())
        pf_env_hits = (pf._pregate_hits_env_prefix(tp_low), pf._pregate_hits_env_prefix(tp_low + "/x"), pf._pregate_hits_env_prefix("z:/unrelated/safe.py"), pf._pregate_has_sensitive_text(tp_low), pf._pregate_has_sensitive_text("scripts/safe.py"))

    with pytest.MonkeyPatch.context() as mp:
        mp.delattr(hg, "_LAZY_EXPORT_MAP", raising=False)
        mp.delitem(vars(hg), "_PREGATE_SENSITIVE", raising=False)
        mp.delattr(hg, "CommandContext", raising=False)
        lazy_map = hg._LAZY_EXPORT_MAP
        sens_attr = hg._PREGATE_SENSITIVE is pf._PREGATE_SENSITIVE and "_PREGATE_SENSITIVE" not in vars(hg)
        ctx_cls = hg.CommandContext is not None and "CommandContext" in vars(hg)
        mp.setattr(pf, "_try_pregate_ro_allow", lambda _a: 7)
        post_inl_rc = hg._run_post_inline_cli(["probe"])

    stg_s, prod_s = tmp_path / "stg" / "scripts", tmp_path / "prod" / "scripts"
    nkc_d = stg_s / "_internal" / "nk_common"
    nkc_d.mkdir(parents=True)
    prod_s.mkdir(parents=True)
    saved_nkc = {k: sys.modules[k] for k in list(sys.modules) if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")}
    try:
        with pytest.MonkeyPatch.context() as mp:
            hg._evict_prod_nkc_mod(str(nkc_d))
            kept_pre = "_internal.nk_common" in sys.modules
            mp.setattr(int_pkg, "__path__", list(int_pkg.__path__))
            mp.setattr(nkc_pkg, "__path__", list(nkc_pkg.__path__))
            mp.setattr(hg, "_SCRIPT_DIR", str(stg_s))
            mp.setattr(hg, "_PROD_SCRIPTS_DIR", str(prod_s))
            mp.setattr(nkc_pkg, "init_nk_facade", lambda *_a, **_k: "")
            hg._legacy_facade_boot()
            path_prepended = os.path.normcase(int_pkg.__path__[0]) == os.path.normcase(str(stg_s / "_internal"))
            (nkc_d / "__init__.py").write_text("", encoding="utf-8")
            sys.modules["_internal.nk_common"] = SimpleNamespace(__file__=str(nkc_d / "__init__.py"))
            hg._evict_prod_nkc_mod(str(nkc_d))
            kept_stg = "_internal.nk_common" in sys.modules
            sys.modules["_internal.nk_common"] = saved_nkc["_internal.nk_common"]
            hg._evict_prod_nkc_mod(str(nkc_d))
            evicted_prod = "_internal.nk_common" not in sys.modules
            hg._evict_prod_nkc_mod(str(nkc_d))
    finally:
        _restore_nkc_sys_modules(saved_nkc)

    evicted_no_op: List[str] = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(hg, "_PROD_SCRIPTS_DIR", hg._SCRIPT_DIR)
        mp.setattr(hg, "_evict_prod_nkc_mod", lambda p: evicted_no_op.append(p))
        mp.setattr(nkc_pkg, "_prepend_pkg_overlay", lambda *_a: None)
        mp.setattr(nkc_pkg, "init_nk_facade", lambda *_a, **_k: None)
        hg._legacy_facade_boot()

    exp_scripts = os.path.realpath(str(Path(hg_init.__file__).resolve().parents[2]))
    custom_f = tmp_path / "cust" / "scripts" / "sub" / "a.py"
    custom_f.parent.mkdir(parents=True)
    custom_f.write_text("x = 1\n", encoding="utf-8")
    no_scr = tmp_path / "plain_dir" / "a.py"
    no_scr.parent.mkdir(parents=True)
    no_scr.write_text("x = 1\n", encoding="utf-8")
    res_eq = pf._parse_hook_cli_args(["stop-evidence", "--event=Stop"])

    got_sd_d, exp_sd_d = _run_stop_and_dispatch_deep_edges(se, cd, repo, tmp_path)
    got_pf_d, exp_pf_d = _run_pregate_and_facade_deep_edges(pf, hg, hg_init, repo, tmp_path)
    got = [
        se._stop_extract_tokens({"usage": {"input_tokens": 100, "cache_read_tokens": 50}}),
        se._stop_extract_tokens({"actual_context_tokens": 2000}),
        se._stop_extract_tokens({"usage": {"actual_context_tokens": 42}}),
        se._stop_extract_tokens({"usage": {"input_tokens": True, "cache_read_tokens": 10}}),
        se._stop_extract_tokens({"prompt_tokens": -5}),
        se._stop_is_verified_compaction({"source": "SYSTEM", "type": "COMPACTION"}),
        se._stop_is_verified_compaction({"source": "USER", "type": "COMPACTION"}),
        se._stop_read_tokens_and_epoch(tmp_path / "missing.jsonl", "cid1"),
        se._stop_read_tokens_and_epoch(part_tp, "c_m"),
        (se._stop_read_tokens_and_epoch(tp_se, "cid1")[0], se._stop_read_tokens_and_epoch(tp_se, "cid1")[2], se._stop_read_tokens_and_epoch(tp_se, "cid1")[1] >= 0),
        se._stop_parse_iso_ns({"timestamp_ns": 1700000000000000000}), se._stop_parse_iso_ns({"ts": 1700000000}),
        se._stop_parse_iso_ns({"timestamp": "2026-01-01T00:00:00Z"}) > 0, se._stop_parse_iso_ns({"timestamp": "not-a-date"}),
        anc_missing, anc_len, se._stop_read_tail_dicts(anc),
        se._stop_is_batch_mutex_or_wal_busy([tmp_path]), mtx_pair, sub_ckpt_exists, idle_ckpt_ok,
        pay_anchor,
        se._match_candidate_hub_root(tmp_path / "parent_ws") == hub_sub.resolve(),
        se._resolve_proj_root_path(None, {"workspacePaths": [str(tmp_path / "parent_ws")]}) == hub_sub.resolve(),
        se._resolve_proj_root_path("   ", {"cwd": str(repo)}) == repo.resolve(),
        se._resolve_proj_root_path(None, {"workspacePaths": [str(tmp_path / "no_dir")], "projectRoot": str(plain_dir)}) == plain_dir.resolve(),
        se._unlink_retry_file_safe(retry_f, lambda _p: False),
        se._verify_stop_evidence(None, "ok", "default_x", {"verifiedExitZero": False}, repo, lambda _p: False, lambda _p: "")[0],
        se._verify_stop_evidence(tmp_path / "missing_tp.jsonl", "ok", "default_x", {}, repo, lambda _p: False, lambda _p: "")[0],
        [se._is_fastguard_z3_active(tmp_path, c, f, repo) for c, f in (("c0", lambda _p: None), ("c1", lambda _p: {"is_z3": True}), ("c2", lambda _p: {"compaction_epoch": 2, "z3_pre_epoch": 2}), ("c3", lambda _p: {"last_actual_tokens": 500_000}), ("c4", lambda _p: {"steps": 300}), ("c5", lambda _p: {"last_actual_tokens": 10, "steps": 2}))],
        out_s1, [d["decision"] for d in decs_q], f"queue_stall cap={se._MAX_QUEUE_STALLS} reached" in decs_q[-1]["reason"],
        (rc_cp1, rc_cp2, r_cp1["decision"], "[S-OMEGA-COMPACT-PAUSE]" in r_cp1["reason"], r_cp2["decision"]),
        (r_a6_1["decision"], r_a6_2["decision"], "[UNVERIFIED_CLAIM_STOP_CAP_REACHED]" in r_a6_2["reason"], se._MAX_STOP_RETRIES),
        (warn_outs[0][0], warn_outs[0][1]["decision"], "ephemeralMessage" in warn_outs[0][1], warn_outs[1][1]["decision"], len(sh_calls), warn_outs[2][1]["decision"]),
        (q_outs[0][0], q_outs[0][1]["decision"], q_outs[1][0], "ephemeralMessage" not in q_outs[1][1], writes_q[0]["waves"], q_outs[2][0], q_outs[2][1]["ephemeralMessage"]),
        (se._parse_stop_bool("true", default=False), se._parse_stop_bool(0, default=True), se._extract_stop_flags({"continuationActive": True}), se._is_terminal_stop("MAX_STEPS", False)),
        (se._stop_vint(0), se._stop_vint(-1), se._stop_vint(True), m_res1, m_res2),
        (ok_stg, den_stg.get("decision"), ss_out["status"] == "OK" and "fast_stat" in ss_out, rel_calls, rc32, "Fast-Track streak" in b32.getvalue(), rc33, "Fast-Track streak" in b33.getvalue(), rc_sh, out_sh["decision"]),
        (cd._match_candidate_hub_root(repo) == repo, cd._format_write_gate_output({}, True), cd._extract_single_staging_target({"Path": "NK_Hub/.staging/lanes/a/x.py"}), cd._is_unsafe_staging_raw_path("~/.staging/lanes/a/x.py"), cd._is_unsafe_staging_raw_path("a.py:ads"), cd._resolve_verified_staging_lane(str(ok_f), repo), cd._check_shadow_hard_deny_override(ns_sh, pay_sh, "c_w3")["hard_deny"], callable(fn_stop_lazy), getattr(fn_stop_lazy, "__name__", ""), cd_attr_err),  # type: ignore[index]
        (cd._ro_subpath_hits_nk_hub((str(repo) + "/sub/nk_hub/f").replace("\\", "/").lower(), str(repo)), cd._ro_outside_root(str(ext_f).replace("\\", "/").lower(), str(repo)), cd._ro_val_needs_deep(["scripts/a.py", str(ext_f)], ep, ex_d, str(repo)), cd._ro_query_needs_deep({"Query": "~/.env secret"}, ep, ex_d, str(repo)), cd._ro_query_needs_deep({"query": "safe term"}, ep, ex_d, str(repo)), cd._verify_session_governance_lock(repo)),
        [cd._low_path_hits_sensitive(p, ("c:/envroot",), ("c:/exactdir",)) for p in ("c:/envroot", "c:/envroot/sub", "c:/exactdir", "scripts/safe.py")],
        (resp_cd_allow["decision"], resp_cd_deny["decision"], resp_fast_allow.get("decision"), resp_fast_deny.get("decision"), rc_ro_hg, out_ro_hg.get("decision"), rc_probe),
        (hg._pregate_normalize_raw_path("a\x00b"), hg._pregate_normalize_raw_path("scripts/pkg/a.py"), hg._pregate_is_safe_path("scripts/pkg/a.py", str(repo), os.path.normcase(os.path.realpath(str(repo)))), hg._pregate_parse_payload("{bad")),
        (hg._inline_hits_d4(".env"), hg._inline_hits_d4("sub/nk_hub/x", check_nk_hub=True), hg._inline_hits_d4("scripts/a.py"), ws_inl is not None, [hg._inline_safe_ro_path(c, ws_inl[0], ws_inl[1]) for c in ("scripts/a.py", ".env", "../out.py", "a\x00b")]),  # type: ignore[index]
        (hg._parse_flag_value(toks_inl, {"--event": "event", "--project-root": "project_root"}), hg._parse_flag_value(["write-gate", "--shadow"], {"--event": "event"}), hg._has_unsafe_inline_ro_fields({"CommandLine": "x"}), hg._has_unsafe_inline_ro_fields({"path": "scripts/a.py"}), rc_inl1, out_inl1, rc_inl2, ".env" in inl_peek),
        (hg._parse_preinv_idle_flags(["pre-invocation", "--conversation-id", "cid_1", "--event=PreInvocation"]), hg._is_valid_inline_cid("cid_1"), hg._is_valid_inline_cid("../bad"), hg._parse_inline_json_dict("{}"), hg._parse_inline_json_dict("{bad"), hg._should_idle_exit_preinv("{}", None, None, "PreInvocation"), rc_preinv, out_preinv, hg._inline_is_reparse(str(tmp_path / "nonexistent_f")), inl_stdin),
        (pf._stop_extract_meta({"fullyIdle": "false", "continuationActive": False}), pf._stop_extract_meta({"fullyIdle": "on", "continuationActive": True, "terminationReason": "max_steps"}), pf._stop_extract_meta({"fullyIdle": "maybe"}), pf._pregate_has_sensitive_text("C:/x/.gemini/k.json"), pf_is_rep, pf_ro_rc, pf_ro_out, stop_pf_retry, stop_pf_rc, stop_pf_out, pf._pregate_parse_payload(' {"a": [1, -2.5, true, false, null]} '), pf._pregate_parse_payload('{"a": 1} trailing'), pf._pregate_parse_payload("[1, 2]"), pf_restored, os.path.basename(pf._resolve_prod_scripts_dir()), q_empty, q_nonempty, pf._dir_has_any_entry(str(tmp_path / "missing_q")), no_tp_idle, pf_cli_errs, pf_env_hits, isinstance(res_eq, pf._HookCliArgs) and res_eq.subcommand == "stop-evidence" and res_eq.event == "Stop"),
        (isinstance(lazy_map, dict) and "_handle_write_gate" in lazy_map, sens_attr, ctx_cls, post_inl_rc, kept_pre, path_prepended, kept_stg, evicted_prod, evicted_no_op),
        (hg_init._resolve_scripts_dir_str(), hg_init._resolve_scripts_dir_str(str(custom_f)), hg_init._resolve_scripts_dir_str(str(no_scr)), hg_init._is_escaped_dquote_at('\\"', 0, 2), hg_init._is_escaped_dquote_at('\\"', 0, 1), hg_init._is_escaped_dquote_at('a"', 0, 2), hg_init._is_escaped_dquote_at("\\a", 0, 2), hg_init._step_single_q_dquote("a'", 1, 2), hg_init._step_single_q_dquote("''", 0, 2), hg_init._step_single_q_dquote("ab", 0, 2)),
        *got_sd_d, *got_pf_d,
    ]
    exp = [
        150, 2000, 42, None, None, True, False, (0, 0, 0), (0, 0, 0), (325, 0, True),
        1700000000000000000, 1700000000000000000, True, 0, [], 2, [], False, (True, False), False,
        (1, True, (50, 10), (150, 2, 1), ("NK-GEN-6.0", 2)), ("M-PAY", 1),
        True, True, True, True, True, False, False, [False, True, True, True, True, False],
        "continue", ["continue", "continue", "continue", "allow"], True,
        (0, 0, "allow", True, "allow"), ("continue", "allow", True, 1),
        (0, "continue", True, "allow", 1, "allow"), (0, "allow", 0, True, 3, 0, "q_go"),
        (True, False, ("NO_TOOL_CALL", True, True), True), (0, None, None, (42, 1, 3), (0, 0, 1)),
        ({"decision": "allow"}, "deny", True, ["R4_TEAMWORK"], 0, False, 0, True, 0, "deny"),
        (True, {"decision": "allow"}, "NK_Hub/.staging/lanes/a/x.py", True, True, "l_w3", True, True, "_handle_stop_evidence_cli", True),
        (True, True, True, True, False, (True, None)), [True, True, True, False],
        ("allow", "deny", "allow", "deny", 0, "allow", 0),
        (None, "scripts/pkg/a.py", True, None), (True, True, False, True, [True, False, False, False]),
        ((True, "PreToolUse", str(repo)), None, True, False, 0, {"decision": "allow"}, None, True),
        (("cid_1", None, "PreInvocation"), True, False, {}, None, True, 0, "{}", False, '{"a":1}'),
        (("NO_TOOL_CALL", False, False), ("MAX_STEPS", True, True), ("NO_TOOL_CALL", False, True), True, True, 0, {"decision": "allow"}, None, 0, {"decision": "allow"}, {"a": [1, -2.5, True, False, None]}, None, None, '{"r":1}', "scripts", False, True, False, False, [True] * 5, (True, True, False, True, False), True),
        (True, True, True, 7, True, True, True, True, []),
        (exp_scripts, os.path.realpath(str(tmp_path / "cust" / "scripts")), os.path.realpath(str(no_scr.parent)), True, False, False, False, (2, False), (2, True), (1, True)),
        *exp_sd_d, *exp_pf_d,
    ]
    return got, exp


def test_g2_fast_stop_evidence_and_cli_dispatch(tmp_path: Path) -> None:
    """[C-024][C-026][C-030][C-076][C-082][C-083] Verify stop_evidence, cli_dispatch, pregate_fast, and nk_hook_gate facade."""
    got, exp = _run_stop_evidence_and_cli_dispatch(tmp_path)
    assert got == exp
