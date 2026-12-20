# -*- coding: utf-8 -*-
"""Suite Fast Grid-7 G6 W-V5: Eval set Vibe 30 casi, copertura rami Vibe/Compiler/IDOR e dieta STE-100 .agents/."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from conftest import load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g6]

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _evaluate_single_vibe_case(case: Dict[str, Any], ws_root: Path, router: Any) -> str:
    from _internal.vibe_sprint_router import mission_intake as mi

    prompt = str(case["prompt"])
    stt_res = router.normalize_voice_stt_input(prompt)
    eff_prompt = str(stt_res["cleaned_prompt"]) if case.get("stt_use_cleaned_for_mission") else prompt
    mk, sig = mi.evaluate_mission_intake(
        eff_prompt, ux_mode="vibe", explicit_mode=None, rec_mode="mode_c",
        execution_lane="ORCHESTRATED", bypassed=False, workspace_root=ws_root,
    )
    if mk != case["expected_mission"]:
        return f"{case['id']}:mission:{mk}!={case['expected_mission']}"
    needs = bool(sig is not None and sig.get("status") == "NEEDS_REFINE")
    if needs != bool(case["expected_needs_refine"]):
        return f"{case['id']}:refine:{needs}!={case['expected_needs_refine']}"
    if (exp_iso := case.get("expected_isolation")) and (sig is None or sig.get("data_isolation") != exp_iso):
        return f"{case['id']}:iso:{sig.get('data_isolation') if sig else None}!={exp_iso}"
    if (sub := case.get("stt_expected_substr")) and sub not in stt_res["cleaned_prompt"]:
        return f"{case['id']}:stt_sub:{sub}"
    if (tag := case.get("stt_tag")) and tag not in stt_res["voice_corrections_applied"]:
        return f"{case['id']}:stt_tag:{tag}"
    return ""


def _run_vibe_eval_suite(cases: List[Dict[str, Any]], ws_root: Path) -> List[str]:
    from _internal.vibe_sprint_router.router_core import VibeSprintRouter

    router = VibeSprintRouter()
    return [err for c in cases if (err := _evaluate_single_vibe_case(c, ws_root, router))]


def test_wv5_vibe_mission_eval_set_30_cases(tmp_path: Path) -> None:
    """[W-V5] Verifica tutti i 30 casi di vibe_mission_eval_set.json (6 missioni, negazioni, STT)."""
    eval_path = _REPO_ROOT / "tests" / "fixtures" / "vibe_mission_eval_set.json"
    data = json.loads(eval_path.read_text(encoding="utf-8"))
    cases = data["cases"]
    ws = tmp_path / "eval_ws"
    ws.mkdir()
    mismatches = _run_vibe_eval_suite(cases, ws)
    assert data["schema_version"] == "v1"
    assert len(cases) == 30
    assert mismatches == []


def test_r2b_vibe_presenter_e2e_contracts() -> None:
    """Verifica contratti badge onesto, newline flattening e scelte attive di vibe_presenter."""
    from _internal.vibe_sprint_router import vibe_presenter as vp

    b_prog = vp.resolve_honest_badge("BYPASSED")
    md_bp = vp.render_vibe_l0_markdown({
        "fsm_state": "BYPASSED", "recommended_mode": "mode_c", "mission_kind": "M3_FIX_BUG",
        "conceptual_mirror": "Riga 1\nRiga 2\tfinale",
        "intake": {"status": "READY", "data_isolation": "multi_tenant", "answers": {"target_stack": "React\nVite"}},
    })
    assert b_prog == vp.VIBE_STATUS_BADGES["IN_PROGRESS"]
    assert "▶️ In corso" in md_bp
    assert "Riga 1 Riga 2" in md_bp
    assert "- **Scelte attive:**" in md_bp
    assert len(md_bp.splitlines()) <= 8


def test_r2b_mission_intake_and_defaults_contracts(tmp_path: Path) -> None:
    """Verifica contratti M3/DECISIONS tail/URL anchor e default catalago in mission_intake."""
    from _internal.vibe_sprint_router import mission_intake as mi, vibe_presenter as vp

    ws = tmp_path / "r2b_mi_ws"
    ws.mkdir()
    (ws / "DECISIONS.md").write_text(("x " * 9000) + "\nIsolation: single_user_local\n", encoding="utf-8")
    (ws / "nk_project.json").write_text(json.dumps({"data_isolation": "multi_tenant", "intake_spec": {"answers": {"auth_roles": "rbac"}}}), encoding="utf-8")
    cat = vp.load_vibe_intake_catalog()
    assert cat["missions"]["M3_FIX_BUG"]["requires_interview"] is True
    assert mi._should_hard_skip_intake("Bug login", "M3_FIX_BUG", "ORCHESTRATED", 0, catalog=cat) is False
    assert mi._has_prompt_path_anchor("Crea app https://stripe.com/docs con checkout") is False
    assert mi._read_latest_decisions_isolation(ws) == "single_user_local"
    assert "auth_roles" in mi._inspect_ws_covered_slots(ws)
    assert mi.apply_catalog_mission_defaults("M1_NEW_APP", explicit_mode=None, rec_mode="mode_c", execution_lane="ORCHESTRATED", catalog=cat, ux_mode="vibe", has_intake=True) == ("mode_a", "TIER_C")
    assert mi.apply_catalog_mission_defaults("M1_NEW_APP", explicit_mode=None, rec_mode="mode_c", execution_lane="ORCHESTRATED", catalog=cat, ux_mode="vibe", has_intake=False) == ("mode_c", None)


def test_wv5_vibe_presenter_edge_branches(tmp_path: Path) -> None:
    """[W-V5] Copre rami edge in vibe_presenter.py (catalogo/ux_mode/badge/troncamento/mode_d)."""
    from _internal.vibe_sprint_router import vibe_presenter as vp

    ws = tmp_path / "vp_edge"
    (ws / ".agents" / "skills").mkdir(parents=True)
    (ws / "nk_genome" / "configs").mkdir(parents=True)
    (ws / "nk_genome" / "configs" / "vibe_intake_catalog.json").write_text("{bad", encoding="utf-8")
    (ws / "nk_project.json").write_text("{bad", encoding="utf-8")
    ext_ws = tmp_path / "ext_vp"
    (ext_ws / "src").mkdir(parents=True)
    (ext_ws / "nk_project.json").write_text("{bad", encoding="utf-8")
    assert vp.load_vibe_intake_catalog(ws)["schema_version"] == "v1"
    assert vp.resolve_ux_mode(workspace_root=None, catalog={"defaults": {"ux_mode": "invalid"}}) == "pro"
    assert vp.resolve_ux_mode(workspace_root=ws, catalog={"defaults": {"ux_mode": "vibe"}}) == "pro"
    assert vp.resolve_ux_mode(workspace_root=ext_ws, catalog={"defaults": {"ux_mode": "vibe"}}) == "vibe"

    b_unv = vp.resolve_honest_badge("CUSTOM", unverified_probes=["appsec"])
    b_wait = vp.resolve_honest_badge("CUSTOM", unverified_probes=[])
    assert (b_unv, b_wait) == (vp.VIBE_STATUS_BADGES["PASS_WITH_UNVERIFIED"], vp.VIBE_STATUS_BADGES["WAITING"])

    md_reqs = vp.render_vibe_l0_markdown({"fsm_state": "BYPASSED", "recommended_mode": "mode_d", "requirements_r_ids": ["R1: Analisi RO"]})
    md_empty = vp.render_vibe_l0_markdown({"fsm_state": "UNKNOWN_STATE", "recommended_mode": "mode_c"})
    assert "Analisi RO" in md_reqs and "Eseguire la richiesta indicata" in md_empty

    s_early = vp._safe_truncate_slice('ab "molto lungo testo di prova che supera il limite', 24)
    s_late = vp._safe_truncate_slice("abcdef ghijklmno `codice aperto lungo", 28)
    tail_p = vp._prepend_unpaired_tail_delims('tail "open `tick')
    long_sum = vp._summarize_eval_text("Parola lunga " * 25 + "coda finale molto lunga da sintetizzare bene")
    oos_d, _, opt_d = vp._render_full_meta_prompt("mode_d", "NK-Oracle-Evaluator", "NK-RSI-Auditor", True, "L0_GATE_ONLY", "Analisi", ["R1"], "P1")
    oos_b, _, opt_b = vp._render_full_meta_prompt("mode_b", "NK-Builder", "NK-Builder-Agent", True, "READONLY_MODE_D_BYPASS", "Build", ["R1"], "P2")
    assert (len(s_early) <= 25, len(s_late) <= 29, tail_p.count('"') % 2, "..." in long_sum) == (True, True, 0, True)
    assert (len(oos_d), "Mode: mode_d" in opt_d, "READONLY_MODE_D_BYPASS" in opt_b) == (3, True, True)


def test_wv5_mission_intake_edge_branches(tmp_path: Path) -> None:
    """[W-V5] Copre rami edge in mission_intake.py (_iso_from_answers, cfg/decisions, b64, verify_prev)."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.vibe_sprint_router import mission_intake as mi

    ws = tmp_path / "mi_edge"
    (ws / "src").mkdir(parents=True)
    (ws / "nk_project.json").write_text("{bad", encoding="utf-8")
    (ws / "DECISIONS.md").write_text("Isolation: multi_tenant\n", encoding="utf-8")
    cov_a: set[str] = set()
    mi._add_project_cfg_slots(ws, cov_a)
    (ws / "nk_project.json").write_text("[]", encoding="utf-8")
    mi._add_project_cfg_slots(ws, cov_a)
    (ws / "nk_project.json").write_text(json.dumps({"data_isolation": "multi_tenant"}), encoding="utf-8")
    cov_ws = mi._inspect_ws_covered_slots(ws)
    assert ("data_isolation" in cov_ws, "target_stack" in cov_ws, mi._inspect_ws_covered_slots(tmp_path / "miss")) == (True, True, set())

    cat = {"defaults": {"data_isolation": "multi_user_rbac", "opt_out_single_user": "single_user_local", "saas_b2b_auto_promote": "multi_tenant"}}
    iso1 = mi._detect_data_isolation("", cat, {"data_isolation": "solo io locale"})
    iso2 = mi._detect_data_isolation("", cat, {"data_isolation": "clienti separati b2b"})
    iso3 = mi._detect_data_isolation("", cat, {"data_isolation": "standard"})
    invs = mi._build_derived_invariants("M1_NEW_APP", "multi_user_rbac", {"target_stack": "FastAPI"}, _REPO_ROOT)
    assert (iso1[0], iso2[0], iso3[0], "target_stack=FastAPI" in invs) == ("single_user_local", "multi_tenant", "multi_user_rbac", True)
    assert "data_isolation=multi_user_rbac" in invs

    too_many = base64.b64encode(json.dumps({f"k{i}": "v" for i in range(17)}).encode("utf-8")).decode("ascii")
    assert pytest.raises(ValueError, mi.decode_intake_answers_b64, "")
    assert pytest.raises(ValueError, mi.decode_intake_answers_b64, too_many)

    g_p = tmp_path / "l0_gate_miss.json"
    assert pytest.raises(ValueError, mi.verify_prev_refine_l0_gate, g_p, "orig", conv_id="c1", ws_root=ws)
    g_p.write_text(json.dumps({"fsm_state": "REFINE", "hmac_sha256": "0" * 64}), encoding="utf-8")
    assert pytest.raises(ValueError, mi.verify_prev_refine_l0_gate, g_p, "orig", conv_id="c1", ws_root=ws)
    bad_s = sgs.sign_l0_gate_payload({"fsm_state": "AWAIT_CONFIRM", "ts": 100.0}, repo_root=ws, conv_id="c1")
    g_p.write_text(json.dumps(bad_s), encoding="utf-8")
    assert pytest.raises(ValueError, mi.verify_prev_refine_l0_gate, g_p, "orig", conv_id="c1", ws_root=ws)
    exp_s = sgs.sign_l0_gate_payload({"fsm_state": "REFINE", "ts": 100.0, "ttl_seconds": 1}, repo_root=ws, conv_id="c1")
    g_p.write_text(json.dumps(exp_s), encoding="utf-8")
    assert pytest.raises(ValueError, mi.verify_prev_refine_l0_gate, g_p, "orig", conv_id="c1", ws_root=ws)


def test_wv5_intake_compiler_and_security_templates_edges(tmp_path: Path) -> None:
    """[W-V5] Copre rami edge di intake_compiler.py (node-ts, _clean_token, seal errors) e security_templates.py."""
    from _internal.external_project_scaffolder import security_templates as st
    from _internal.vibe_sprint_router import intake_compiler as ic

    assert pytest.raises(ValueError, st.build_idor_scaffold_files, "unknown_tpl", "multi_user_rbac")
    assert pytest.raises(ValueError, ic.compile_intake_spec, brief_id="bad id!", mission_kind="M1_NEW_APP")
    ts_res = ic.compile_intake_spec(brief_id="IB-20261213-TS0001", mission_kind="M1_NEW_APP", template="node-ts", answers={"scope": "API", "empty": "  "})
    assert (ts_res["target_tier"], "forbid_import" in [i["type"] for i in ts_res["adr_invariants"]]) == ("TIER_C", False)

    seal_miss = tmp_path / "absent_seal.json"
    bad_json_p = tmp_path / "bad_seal.json"
    bad_json_p.write_text("{bad", encoding="utf-8")
    wrong_kind_p = tmp_path / "wrong_kind.json"
    wrong_kind_p.write_text(json.dumps({"seal_kind": "other", "spec_sha256": "a" * 64}), encoding="utf-8")
    hk_dir, key_p = tmp_path / "hk_e", tmp_path / "k_e.key"
    valid_seal = ic.write_intake_seal(tmp_path, "cid_ts", "IB-20261213-TS0001", ts_res, hooks_dir=hk_dir, key_path=key_p)
    assert ic.verify_intake_seal(seal_miss, tmp_path, "cid_ts", key_path=key_p) is None
    assert ic.verify_intake_seal(bad_json_p, tmp_path, "cid_ts", key_path=key_p) is None
    assert ic.verify_intake_seal(wrong_kind_p, tmp_path, "cid_ts", key_path=key_p) is None
    assert ic.verify_intake_seal(valid_seal, tmp_path, "cid_ts", expected_brief_id="OTHER", key_path=key_p) is None
    assert ic.resolve_intake_template(None, {"target_stack": "React"}, prompt_text="FastAPI + React") == "node-ts"
    assert ic.resolve_intake_template(None, {"target_stack": "Decidi"}, prompt_text="Crea FastAPI + React") == "fullstack"
    comp_l0 = ic.compile_and_seal_intake_for_l0(_REPO_ROOT, "cid_ts", "IB-20261213-TS0002", {"mission_kind": "M1_NEW_APP", "data_isolation": "multi_tenant", "answers": {"target_stack": "React"}}, hooks_dir=hk_dir)
    assert isinstance(comp_l0, dict) and Path(str(comp_l0["seal_path"])).is_file()


def _audit_agents_md_bundle() -> Dict[str, Any]:
    from _internal.rsi_convergence_engine.profiles import verify_ste100_compliance

    md_files = sorted((_REPO_ROOT / ".agents").rglob("*.md"))
    wf_files = sorted((_REPO_ROOT / ".agents" / "workflows").glob("*.md"))
    total_bytes = sum(p.stat().st_size for p in md_files)
    always_bytes = sum(p.stat().st_size for p in md_files if p.name == "AGENTS.md" or p.parent.name == "rules")
    crlf_files = [p.name for p in md_files if b"\r\n" in p.read_bytes()]
    ste_fails = [p.name for p in md_files if not verify_ste100_compliance(p.read_text(encoding="utf-8"), max_sentence_words=25)["passed"]]
    dom04_lines = {p.parent.name: len(p.read_text(encoding="utf-8").splitlines()) for p in md_files if p.name == "SKILL.md" and p.parent.name in ("NK-Security-Auditor", "NK-Oracle-Evaluator")}
    return {"count": len(md_files), "wf_count": len(wf_files), "total_bytes": total_bytes, "always_bytes": always_bytes, "crlf": crlf_files, "ste_fails": ste_fails, "dom04_lines": dom04_lines}


def test_wv5_agents_markdown_vibe_diet_and_drift() -> None:
    """[W-V5] Verifica file .agents, workflow, budget byte, LF, STE-100 <= 25 parole e righe DOM-04."""
    rep = _audit_agents_md_bundle()
    assert (rep["count"] >= 21, rep["wf_count"] >= 5, rep["total_bytes"] <= 26_000, rep["always_bytes"] <= 6_500, rep["crlf"], rep["ste_fails"]) == (True, True, True, True, [], [])
    assert max(rep["dom04_lines"].values()) <= 40


def test_wv5_agents_markdown_rule_tokens_and_scripts() -> None:
    """[W-V5] Verifica token chiave dentro AGENTS.md, SKILL.md DOM-04, NK-Scribe-Agent e nk_appsec_doctor."""
    rsi_rule = (_REPO_ROOT / ".agents" / "rules" / "rsi_and_sovereign_cli.md").read_text(encoding="utf-8")
    scribe_ag = (_REPO_ROOT / ".agents" / "plugins" / "nk-gate" / "agents" / "NK-Scribe-Agent.md").read_text(encoding="utf-8")
    agents_md = (_REPO_ROOT / ".agents" / "AGENTS.md").read_text(encoding="utf-8")
    sec_md = (_REPO_ROOT / ".agents" / "skills" / "NK-Security-Auditor" / "SKILL.md").read_text(encoding="utf-8")
    ora_md = (_REPO_ROOT / ".agents" / "skills" / "NK-Oracle-Evaluator" / "SKILL.md").read_text(encoding="utf-8")
    assert ("v4.3" in rsi_rule, "QBM v4.3" in scribe_ag, "nk_appsec_doctor.py" in sec_md, "--intake-trace" in ora_md) == (True, True, True, True)
    assert all(tok in agents_md for tok in ("L0-REFINE", "[RULE-PLAIN-IT]", "/swarm", "/teamwork", "/adr", "/rsi"))
    assert load_nk_script_module("nk_appsec_doctor").__nk_domain__ == "DOM-04"


def test_mcp_tensor_step_conv_id_autopropagation() -> None:
    """[R4/R5-fix] Verifica auto-propagazione fail-safe di conv_id solo su step intake in handlers_core."""
    from _internal.nk_sovereign_mcp import handlers_core as mcp_hc

    s_dict = mcp_hc._sanitize_tensor_step_input({"prompt": "x", "approved_reduction": True}, conv_id="cid_auto_1", step="intake")
    s_none = mcp_hc._sanitize_tensor_step_input(None, conv_id="cid_auto_1", step="intake")
    s_keep = mcp_hc._sanitize_tensor_step_input('{"conv_id": "cid_exp", "approved_reduction": true}', conv_id="cid_auto_1", step="intake")
    s_rec = mcp_hc._sanitize_tensor_step_input(None, conv_id="cid_auto_1", step="record")
    s_diag_dict = mcp_hc._sanitize_tensor_step_input({"hypotheses": ["h1"], "approved_reduction": True}, conv_id="cid_auto_1", step="diagnose")
    s_diag_str = mcp_hc._sanitize_tensor_step_input('{"hypotheses": ["h1"], "approved_reduction": true}', conv_id="cid_auto_1", step="diagnose")
    assert (isinstance(s_dict, str), isinstance(s_none, str), isinstance(s_keep, str), s_rec) == (True, True, True, None)
    assert json.loads(str(s_dict)) == {"prompt": "x", "conv_id": "cid_auto_1"}
    assert json.loads(str(s_none)) == {"conv_id": "cid_auto_1"}
    assert json.loads(str(s_keep)) == {"conv_id": "cid_exp"}
    assert json.loads(str(s_diag_dict)) == {"hypotheses": ["h1"]}
    assert json.loads(str(s_diag_str)) == {"hypotheses": ["h1"]}
