# -*- coding: utf-8 -*-
"""Grid G2 Fast Tests: Vibe Sprint Router, Shell Parser/Redaction, AST Inline Guard, Path Safety & Target Classifier (C-021..C-025, C-027..C-029, C-082, C-083)."""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import time
from collections.abc import Iterator
from operator import itemgetter
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

try:
    from conftest import WORKSPACE_ROOT, load_nk_script_module
except ImportError:
    from tests.conftest import WORKSPACE_ROOT, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g2]

_ALLOW_GOV_FLAG = "--allow-governance-" + "override"
_T12_S = "[NK-ANCHOR:START:PASSIVE_STATE_HANDOFF]"
_T12_E = "[NK-ANCHOR:END:PASSIVE_STATE_HANDOFF]"
_V2_ACT_OBJ: Dict[str, Any] = {
    "schema_version": "2.0.0", "handoff_id": "h1", "manifest": {"handoff_id": "h1", "handoff_type": "ACTIVE_CONTINUATION"},
    "state_sha256": "a" * 64, "external_live_calls_prohibited": True,
    "payload": {"handoff_mode": "ACTIVE_CONTINUATION", "failed_reasoning_included": False, "active_brief_id": "IB-20261212-ABC123", "requirements": ["R1"], "ecosystem_repos": [{"repo_id": "nk", "repo_root": ".", "state_sha256": "b" * 64}]},
}
_V2_ACT_OBJ["envelope_sha256"] = hashlib.sha256(json.dumps(_V2_ACT_OBJ, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
_V2_ACTIVE_WIRE = f"[NK-ANCHOR:START:HANDOFF_V2:ACTIVE_CONTINUATION]\n```json\n{json.dumps(_V2_ACT_OBJ)}\n```\n[NK-ANCHOR:END:HANDOFF_V2:ACTIVE_CONTINUATION]"
_LONG_REQ_STR = "R1: uno. R2: due. " + ". ".join([
    "clausola A", "clausola B", "clausola C", "clausola D", "clausola E",
] * 14)


def _make_g2_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    for rel in ("scripts/pkg", "tests", ".agents/skills/sk", "nk_tracking/anchor", "nk_tracking/tensor_sessions/lanes", "nk_genome/configs", "nk_genome/plans", ".staging/scripts"):
        (repo / rel).mkdir(parents=True, exist_ok=True)
    (repo / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    (repo / "nk_genome" / "PATCH_NOTES.md").write_text("# Patch Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    return repo


def _append_jsonl(path: Path, *records: Dict[str, Any]) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


@pytest.fixture
def path_safety_junc_ws(tmp_path: Path) -> Iterator[Tuple[Path, Path]]:
    """Prepara repo con junction fuori staging per path_safety reparse escape."""
    repo_j, ext_dir = tmp_path / "repo_j", tmp_path / "outside_dir"
    (repo_j / ".staging").mkdir(parents=True)
    ext_dir.mkdir()
    junc = repo_j / ".staging" / "esc_link"
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(ext_dir), str(junc))
    else:
        junc.symlink_to(ext_dir, target_is_directory=True)
    try:
        yield repo_j, junc
    finally:
        if junc.is_symlink() or junc.exists():
            if sys.platform == "win32":
                os.rmdir(str(junc))
            else:
                junc.unlink(missing_ok=True)


@pytest.fixture
def vsr_ast_ws(tmp_path: Path) -> Tuple[Path, Any, Path, Path, Path, Path, Path]:
    """Prepara workspace capsule, staging lane e transcript per test ast_risk_and_capsule."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc

    repo = _make_g2_repo(tmp_path, "vsr_ast")
    (repo / "nk_tracking" / "memory").mkdir(parents=True, exist_ok=True)
    stub = SimpleNamespace(workspace_root=repo, staging_dir=repo / ".staging", MODE_C_MAX_LOC=150, _diff_changed_lines=arc.diff_changed_lines_impl)
    stub.load_prewarmed_capsule = lambda compact=False: arc.load_prewarmed_capsule_impl(stub, compact=compact)
    stub.format_compact_env_capsule = lambda: arc.format_compact_env_capsule_impl(stub)
    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg" / "a.py").write_text("X = 1\nY = 2\n", encoding="utf-8")
    ext_f = tmp_path / "ext_src.py"
    ext_f.write_text("A = 1\nB = 2\n", encoding="utf-8")
    (repo / "prompt_v.txt").write_text("Verifica lo stato in sola lettura.", encoding="utf-8")
    (repo / "prompt.txt").write_text("da file", encoding="utf-8")
    brain = tmp_path / "brain"
    logs_dir = brain / "cid_w5" / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True)
    tp_c, tp_f = logs_dir / "transcript.jsonl", logs_dir / "transcript_full.jsonl"
    tp_c.write_text('{"type": "USER_INPUT", "content": "compact"}\n', encoding="utf-8")
    tp_old = brain / "cid_w5_old" / ".system_generated" / "logs" / "transcript.jsonl"
    tp_old.parent.mkdir(parents=True)
    tp_old.write_text('{"type": "USER_INPUT", "content": "old"}\n', encoding="utf-8")
    tp = tmp_path / "v_tp.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>skip</CONTEXT_SUMMARY>"}, {"role": "user", "content": [{"text": "ultima richiesta"}]})
    tp_big = tmp_path / "big_tp.jsonl"
    tp_big.write_text((json.dumps({"type": "MODEL_RESPONSE", "pad": "a" * 2048}) + "\n") * 40 + "{bad\n" + json.dumps({"type": "USER_INPUT", "content": "ultimo"}) + "\n", encoding="utf-8")
    return repo, stub, ext_f, brain, tp_c, tp_f, tp_big


@pytest.fixture(scope="module")
def vsr_ast_mod_ws(tmp_path_factory: pytest.TempPathFactory) -> Tuple[Path, Any, Path, Path, Path, Path, Path]:
    """Versione scope=module di vsr_ast_ws per i due test ast_risk_and_capsule disgiunti."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc

    tmp_path = tmp_path_factory.mktemp("vsr_ast")
    repo = _make_g2_repo(tmp_path, "vsr_ast")
    (repo / "nk_tracking" / "memory").mkdir(parents=True, exist_ok=True)
    stub = SimpleNamespace(workspace_root=repo, staging_dir=repo / ".staging", MODE_C_MAX_LOC=150, _diff_changed_lines=arc.diff_changed_lines_impl)
    stub.load_prewarmed_capsule = lambda compact=False: arc.load_prewarmed_capsule_impl(stub, compact=compact)
    stub.format_compact_env_capsule = lambda: arc.format_compact_env_capsule_impl(stub)
    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg" / "a.py").write_text("X = 1\nY = 2\n", encoding="utf-8")
    ext_f = tmp_path / "ext_src.py"
    ext_f.write_text("A = 1\nB = 2\n", encoding="utf-8")
    (repo / "prompt_v.txt").write_text("Verifica lo stato in sola lettura.", encoding="utf-8")
    (repo / "prompt.txt").write_text("da file", encoding="utf-8")
    brain = tmp_path / "brain"
    logs_dir = brain / "cid_w5" / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True)
    tp_c, tp_f = logs_dir / "transcript.jsonl", logs_dir / "transcript_full.jsonl"
    tp_c.write_text('{"type": "USER_INPUT", "content": "compact"}\n', encoding="utf-8")
    tp_old = brain / "cid_w5_old" / ".system_generated" / "logs" / "transcript.jsonl"
    tp_old.parent.mkdir(parents=True)
    tp_old.write_text('{"type": "USER_INPUT", "content": "old"}\n', encoding="utf-8")
    tp = tmp_path / "v_tp.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>skip</CONTEXT_SUMMARY>"}, {"role": "user", "content": [{"text": "ultima richiesta"}]})
    tp_big = tmp_path / "big_tp.jsonl"
    tp_big.write_text((json.dumps({"type": "MODEL_RESPONSE", "pad": "a" * 2048}) + "\n") * 40 + "{bad\n" + json.dumps({"type": "USER_INPUT", "content": "ultimo"}) + "\n", encoding="utf-8")
    return repo, stub, ext_f, brain, tp_c, tp_f, tp_big


@pytest.fixture(scope="module")
def mission_eval_cfg() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Carica mission_eval_set da configs tensor_rsi per test VSR."""
    cfg_dir = WORKSPACE_ROOT / "nk_genome" / "configs" / "tensor_rsi"
    samples = json.loads((cfg_dir / "mission_eval_set.json").read_text(encoding="utf-8"))["samples"]
    return samples, {}


def test_g2_fast_vsr_write_intent_analysis() -> None:
    """[C-027][C-028][C-082] Verify prompt_linter _analyze_write_intent positive, negated, and nominal patterns."""
    from _internal.vibe_sprint_router import prompt_linter as pl

    for text, exp in (
        ("non modificare alcun file", (False, True)),
        ("modifica il file scripts/a.py", (True, False)),
        ("", (False, False)),
        ("non modificare .staging; modifica .staging", (True, True)),
        ("spiega come modifica il codice", (False, False)),
        ("spiega perche serve modifica il codice", (True, False)),
    ):
        assert pl._analyze_write_intent(text) == exp
    for text in ("applicarle adesso", "ottimizzarle bene", "modificarle in staging", "implementarle ora", "scrivere un test", "aggiungere helper"):
        assert pl._analyze_write_intent(text) == (True, False)
    for text in ("correggere il bug", "rimuovere i log", "ridurre la latenza", "migliorare il modulo", "Controllo/analisi: puoi applicarle", "Controllo/analisi: esegui refactor"):
        assert pl._analyze_write_intent(text) == (True, False)
    for text, exp in (
        ("solo analisi read-only", (False, False)),
        ("analizza senza modificare", (False, True)),
        ("non puoi applicarle", (False, True)),
        ("non sei libero di farlo", (False, True)),
        ("controllo delle ottimizzazioni e delle migliorie", (False, False)),
        ("libero di analizzare il codice", (False, False)),
    ):
        assert pl._analyze_write_intent(text) == exp
    assert pl._analyze_write_intent("in questo genere di analisi") == (False, False)
    assert pl._analyze_write_intent("devi modificare la config ora") == (True, False)
    assert pl._analyze_write_intent("puoi creare il modulo") == (True, False)
    assert pl._analyze_write_intent("aggiorna documentazione") == (True, False)


def test_g2_fast_vsr_anti_loop_and_passive_handoff() -> None:
    """[C-027][C-028] Verify anti-loop confirmation detection and T12 passive state handoff validation."""
    from _internal.vibe_sprint_router import prompt_linter as pl

    for text, exp in (("procedi", True), ("procedi con il piano", True), ("ok", True), ("procedi e modifica scripts/a.py", False), ("procedi; rm -rf /", False), ("", False)):
        assert pl._is_anti_loop_confirmation(text) is exp
    for text, exp in (("x " * 140, False), ("ok. passa al prossimo", False), ("esegui il refactor", False), ("procedi con tutto quello che serve per finire sempre ogni cosa adesso grazie", False), ("procedi | cat", False), ("procedi pure adesso", True)):
        assert pl._is_anti_loop_confirmation(text) is exp
    for text, exp in (
        ("", False),
        (f"{_T12_S}\n### 1. Stato\n- **Staging:** .staging/ok.py\n{_T12_E}", True),
        (f"{_T12_S}\n### 1. Stato\n```python\nx = 1\n{_T12_E}", False),
        (f"{_T12_S}\n### 1. Stato\n- **SHA256:** missing\n{_T12_E}", False),
        (f"{_T12_S}\n### 1. Stato\nDevi modificare il file scripts/a.py\n{_T12_E}", False),
        ("handoff_v2: fake\n<!-- [NK-ANCHOR:HANDOFF_V2_PASSIVE_START] -->\n{}", False),
    ):
        assert pl.is_passive_state_handoff(text) is exp
    assert pl.is_passive_state_handoff("### HANDOFF_V2_START_ACTIVE ###\nmode: ACTIVE") is False
    assert pl.is_passive_state_handoff(f"{_T12_S}\n### 1. Stato\n- **Stato:** crea il file scripts/x.py subito\n{_T12_E}") is False
    assert pl.is_passive_state_handoff(f"{_T12_S}\n### 1. Stato\n- **Staging:** `.staging/x.py`\n- **Note:** nota senza comandi\n{_T12_E}") is True
    assert pl.lint_nk_prompt("[NK-ANCHOR:START:PASSIVE_STATE_HANDOFF]\nrm -rf /\n", mode="state-handoff")["valid"] is False


def test_g2_fast_vsr_prompt_linter_ap_rules_and_cues() -> None:
    """[C-027][C-028][C-082] Verify prompt_linter AP rules, role conflicts, and negation windows."""
    from _internal.vibe_sprint_router import prompt_linter as pl

    with pytest.raises(AttributeError):
        getattr(pl, "_NONEXISTENT_VSR_ATTR_XYZ")
    res_ap1 = pl.lint_nk_prompt("!diretto modifica subito scripts/a.py")
    res_fw = pl.lint_nk_prompt("```python\nx = 1", mode="auto")
    p_ok = "FASE 1: prepara .staging/\nFASE 2: implementa in src_app/ via .staging/ e win32_2pc_engine.py --promote-staging --repo-root .\nswarm(action='add', workspace='inherit')\nrun_workflow(ScriptPath='.agents/workflows/nk_wave_dispatch.py')\ninvoke_subagent(TypeName='teamwork', Prompt='NK Proget/Locale/Demo ok')\nSIA search_web SIA tavily per 20 query\n<env_capsule>shard</env_capsule>"
    assert (res_ap1["passed"], "AP-1" in set(map(itemgetter("code"), res_ap1["violations"])), res_fw["passed"], res_fw["violations_count"] >= 1, pl.lint_nk_prompt("Verifica lo stato dei file di configurazione in sola lettura.")["passed"]) == (False, True, False, True, True)
    assert {"AP-2", "AP-2b", "AP-7", "AP-9"}.isdisjoint(set(map(itemgetter("code"), pl.lint_nk_prompt(p_ok)["violations"])))
    assert "AP-10" in set(map(itemgetter("code"), pl.lint_nk_prompt("Puoi utilizzare anche il comando /goal")["violations"]))
    assert "AP-10" not in set(map(itemgetter("code"), pl.lint_nk_prompt("Puoi usare /swarm o /teamwork o /adr o /rsi")["violations"]))


def test_g2_fast_vsr_prompt_linter_role_conflicts() -> None:
    """[C-027][C-028][C-082] Verify prompt_linter role conflicts, shell heuristic, and helper utils."""
    from _internal.vibe_sprint_router import constants_core as wi_cc, prompt_linter as pl

    assert (pl._strip_last_n_words(["a", ",", "b", "c"], 2), pl._make_lint_violation("AP-99", "ALTA", "msg", rule="RULE-X")["rule"], pl.strip_zero_width_chars("a\u200bb")) == (["a", ","], "RULE-X", "ab")
    assert list(map(wi_cc._has_destructive_shell_command, ("spiega la sintassi del comando del?", "rm -rf /tmp/x"))) == [False, True]
    assert (len(pl._detect_prompt_role_conflicts("Opera come NK-Oracle-Evaluator e NK-Orchestrator e modifica scripts/a.py")) >= 1, len(pl._detect_prompt_role_conflicts("NK-Ideator", has_write_override=True)), pl._detect_prompt_role_conflicts(""), pl._detect_prompt_role_conflicts("Analizza il file senza modificare nulla")) == (True, 1, [], [])


def test_g2_fast_vsr_prompt_linter_negation_and_firewall() -> None:
    """[C-027][C-028][C-082] Verify prompt_linter negation windows, cues, determiner, and firewall."""
    from _internal.vibe_sprint_router import prompt_linter as pl

    for prev_w, post_w, exp in ((["non", "devi", ","], [], False), (["non", "devi"], [], True), ([], ["mai"], True), ([], ["subito"], False)):
        assert pl._is_negated_window_12(prev_w, post_w) is exp
    assert (pl._has_exec_or_permissive_cue([]), pl._has_exec_or_permissive_cue(["e"])) == (False, True)
    assert (pl._scan_staging_write_intent("non toccare .staging; modifica .staging"), pl._scan_staging_write_intent("non toccare .staging")) == ((True, True), (None, True))
    assert (pl._is_nominal_or_det_prefix("analisi delle modificazione", "modificazione", 14, False, False), pl._is_nominal_or_det_prefix("analisi delle modifica", "modifica", 14, False, False)) == (True, True)
    for a, b, exp in ((["non", "esegui", "la"], ["non", "esegui", "la"], (None, True)), (["esegui", "la"], ["esegui", "la"], (True, False)), (["x"], ["x"], (None, False))):
        assert pl._eval_determiner_light_exec(a, b, [], False) == exp
    for kw, text, exp in (("", "abc", False), ("fix", "xyz", False), ("fix", "fix bug", True)):
        assert pl._matches_kw_boundary(kw, text) is exp
    assert (isinstance(pl.check_passive_v2_tiered_content({"summary": "ok"}), list), isinstance(pl.evaluate_epistemic_firewall_rules("Analisi OK.", mode="auto"), tuple)) == (True, True)


def _check_r2b_presenter_ok(repo: Path, tmp_path: Path) -> bool:
    from _internal.vibe_sprint_router import vibe_presenter as vp

    ext_n = tmp_path / "r2b_ext_node"
    (ext_n / "frontend").mkdir(parents=True, exist_ok=True)
    (ext_n / "frontend" / "package.json").write_text("{}", encoding="utf-8")
    q_line = vp._format_vibe_questions_line({"intake": {"questions": [{"question": "Q1?"}, {"question": ""}]}})
    q_none = vp._format_vibe_questions_line({"intake": {"questions": []}})
    s_both = vp._format_vibe_intake_summary_line({"intake": {"data_isolation": "multi_tenant", "answers": {"target_stack": "React"}}})
    s_stk = vp._format_vibe_intake_summary_line({"intake": {"data_isolation": "", "answers": {"target_stack": "Python"}}})
    md_bp = vp.render_vibe_l0_markdown({"fsm_state": "BYPASSED", "mission_kind": "M3_FIX_BUG", "intake": {"questions": [{"question": "Dove?"}], "answers": {"target_stack": "Py"}}}, workspace_root=WORKSPACE_ROOT)
    return (
        vp.resolve_ux_mode(workspace_root=None, catalog={"defaults": {"ux_mode": "vibe"}}) == "vibe"
        and vp.resolve_ux_mode("crea !pro", cli_ux_mode="vibe", workspace_root=ext_n) == "pro"
        and vp.resolve_ux_mode("", cli_ux_mode="bad", workspace_root=ext_n) == "vibe"
        and vp.resolve_ux_mode("", workspace_root=WORKSPACE_ROOT) == "pro"
        and q_line == "- **Domande (2):** Q1?" and q_none is None
        and s_both == "- **Scelte attive:** isolamento multi_tenant; stack React" and s_stk == "- **Scelte attive:** stack Python"
        and "▶️ In corso" in md_bp
    )


def test_g2_fast_vsr_stt_exempt_and_voice_bypass(tmp_path: Path) -> None:
    """[C-027][C-029] Verify STT gate exemption, voice bypass stripping, and correction prefix."""
    from _internal.vibe_sprint_router import constants_core as cc, router_core as rc, stt_normalize as sn

    for mod in (sn, cc, rc):
        with pytest.raises(AttributeError):
            getattr(mod, "_NONEXISTENT_VSR_ATTR_XYZ")
    for text, exp in (("", True), ("rm -rf /tmp/x", False), ("[nk-anchor:x]", False), ("<env_capsule>ok</env_capsule>", True), ("salta gate", True), ("4", True)):
        assert sn.is_gate_exempt_impl(None, text) is exp
    assert (sn.is_gate_exempt_impl(None, _V2_ACTIVE_WIRE), sn._is_handoff_or_selector_exempt(_V2_ACTIVE_WIRE, _V2_ACTIVE_WIRE.lower())) == (False, False)
    for text, exp in (("!raw verifica stato", ("verifica stato", True)), ("come funziona salta gate", ("come funziona salta gate", False)), ("!raw salta gate implementa", ("implementa", True))):
        assert sn._strip_voice_bypass_markers(text) == exp
    for pfx, h1, h2, tail, exp in (("", False, False, "leggi", "leggi"), ("modifica tutto", True, True, "leggi log", "leggi log"), ("ciao", False, False, "mondo", "ciao mondo"), ("", False, False, "b", "b"), ("modifica.", True, True, "spiega", "spiega")):
        assert sn._resolve_prefix_after_correction(pfx, h1, h2, tail) == exp
    assert _check_r2b_presenter_ok(tmp_path, tmp_path) is True


def test_g2_fast_vsr_stt_camelcase_and_handoff_detect() -> None:
    """[C-027][C-029] Verify STT camelCase normalization, handoff detection, and IPC contracts."""
    from _internal.vibe_sprint_router import constants_core as cc, stt_normalize as sn

    stt = sn.normalize_voice_stt_input_impl(None, "!diretto creaModulo `FastAPI`")
    stt_corr = sn.normalize_voice_stt_input_impl(None, "modifica file anzi no leggi solo il log")
    vc1, cs1, ipc_pair = [], [], cc._get_ipc_contracts()
    act_h = sn.detect_active_continuation_handoff_impl(_V2_ACTIVE_WIRE)
    assert (stt["bypass_requested"], all(map(stt["cleaned_prompt"].__contains__, ("`FastAPI`", "crea Modulo"))), len(stt["camelcase_splits"]) >= 1) == (True, True, True)
    assert (stt_corr["cleaned_prompt"], sn._split_glued_camelcase("FastAPI mioModulo", vc1, cs1)) == ("leggi solo il log", "FastAPI mio Modulo")
    assert (all(map(lambda x: x is not None, ipc_pair)), (act_h or {}).get("handoff_id"), sn.detect_active_continuation_handoff_impl("ciao")) == (True, "h1", None)
    assert list(map(sn._has_outbound_handoff_blocker, ("[handoff stato sessione nk-hub]", "rm -rf /"))) == [True, True]
    assert list(map(lambda s: sn.detect_outbound_handoff_intent_impl(s) is not None, ("genera handoff per nuova chat", "rm -rf scripts/ && genera handoff"))) == [True, False]
    assert (sn.resolve_intrinsic_vibe_protocols_impl(None, "genera handoff per nuova chat")["recommended_mode"], sn._apply_voice_corrections("modifica a.py. scusa volevo dire spiega tutto", [])) == ("mode_d", "spiega tutto")
    assert (sn._is_safe_env_capsule("<env_capsule>ok</env_capsule>", "<env_capsule>ok</env_capsule>"), sn._is_unsafe_bypass_prompt("x | y"), sn._safe_truncate_slice("esegui `codice lungo caffè` fine", 18).count("`") % 2) == (True, True, 0)


def test_g2_fast_vsr_constants_core_and_clauses() -> None:
    """[C-027][C-029] Verify constants_core selectors, STT truncation/markdown, and word occurrence helpers."""
    import _internal.vibe_sprint_router as vsr_pkg
    from _internal.vibe_sprint_router import constants_core as cc, envelope_builder as eb, stt_normalize as sn

    for sel, exp in ((None, None), ("x" * 20, None), ("99", None), ("[4]", 4), ("0", 0), (" " * 15 + "4", 4)):
        assert cc._parse_dashboard_selector(sel) == exp
    assert list(map(cc._parse_dashboard_selector, (" " * 16 + "4", "[5]"))) == [None, None]
    for txt, exp in (("", ""), ("normale", "normale"), ("senza split anzi testo", "senza split anzi testo"), ("fai x volevo dire   ", "fai x volevo dire   "), ("fai x o meglio leggi il log", "leggi il log"), ("fai A, anzi no, spiega B", "spiega B")):
        assert cc._extract_primary_stt_clause(txt) == exp
    for fn, args, exp in (
        (cc._normalize_trigger_text, ("avvia_nk-hub!",), "avvia nk hub"),
        (eb._split_requirement_clauses, ("Es. modulo A e poi verifica modulo B",), ["Es. modulo A", "verifica modulo B"]),
        (vsr_pkg._check_word_occurrence, ("fix", "xfix", 1, 5, False), (False, 4)),
        (vsr_pkg._check_word_occurrence, ("fix", "a fix", 2, 5, False), (True, 5)),
        (sn.__getattr__("_safe_truncate_slice"), ("abc", 2), "ab"),
    ):
        assert fn(*args) == exp
    assert (sn.__getattr__("_is_anti_loop_confirmation")("ok"), sn._mask_code_spans("`a` b")[1]) == (True, ["`a`"])
    assert list(map(lambda a: sn._apply_self_correction_marker(*a), (("scrivi", "anzi", getattr(sn, "_EXPLICIT_NEG_SELF_CORR_RE", sn._SENT_SPLIT_RE), []), ("scrivi. ", "m", sn._SENT_SPLIT_RE, [])))) == ["scrivi", "scrivi. "]
    assert (sn._choose_self_corrected_text("anzi", "modifica a.py", "spiega", "modifica a.py", ""), sn._apply_phonetic_replacements("nessuna parola", [])) == ("modifica a.py spiega", "nessuna parola")
    assert (sn._resolve_markdown_protocols({"standby_mode": True}), sn._resolve_markdown_protocols({"bypass_reason": "EXECUTE_HANDOFF_SERIALIZE"}), sn._join_envelope_list({"out_of_scope": ["A", "B"]}, "out_of_scope", "N")) == ("NONE (STATE_HANDOFF_STANDBY)", "NONE (EXECUTE_HANDOFF_SERIALIZE)", "A; B")
    assert ("Lane Operativa" in sn._format_bypassed_l0_markdown("b1", "BYPASSED", "0" * 64, "m", ["R1"], "mode_d", "A", "S", "P", "O", "N", execution_lane="FAST_LOCAL", adr_mode="ADR_LITE", effective_tier="TIER_A", adr_context_passive="ctx"), len(sn._format_regime_lines("R2", "MED", "rat", execution_lane="ORCHESTRATED", adr_mode="ADR_STRICT", effective_tier="TIER_B")), "Stop Pre-Esecuzione" in sn._format_full_l0_markdown("b1", "AWAIT_CONFIRM", "0" * 64, "m", ["R1"], "N", "mode_b", "A", "S", "P", "O", "N", adr_context_passive="ctx")) == (True, 2, True)


def test_g2_fast_vsr_intent_track_and_tier() -> None:
    """[C-027][C-029][C-083][C-096] Verify IntentTrack classification, effective tier estimation, and execution regime selection."""
    from _internal.vibe_sprint_router import intent_track_classifier as itc

    for txt, exp in (("audit read-only su scripts/", "CONTROL"), ("aggiorna documentazione SKILL.md in STE100", "DOC_SPEC"), ("ottimizza la query", "OPTIMIZATION"), ("come funziona?", "CONTROL"), ("", "CONTROL")):
        assert itc.classify_intent_track(txt) == exp
    for files, rmode, ro, ph, exp in (
        (["scripts/nk_hook_gate.py"], "mode_a", True, 3, "TIER_C"),
        (["scripts/nk_hook_gate.py"], "mode_c", False, 1, "TIER_C"),
        (["tests/test_g2_fast.py"], "mode_c", False, 1, "TIER_B"),
        (["README.md"], "mode_c", False, 1, "TIER_A"),
        (None, "mode_c", False, 2, "TIER_B"),
        (None, "mode_c", False, 1, "TIER_A"),
    ):
        assert itc._estimate_effective_tier(files, rec_mode=rmode, read_only=ro, phase_count=ph) == exp
    for txt, exp in (("verifica skill.md", (True, True)), ("agent.md", (True, False)), ("ciao", (False, False))):
        assert itc._detect_gov_ro_audit(txt) == exp
    assert itc.resolve_intent_category("CONTROL") == "AUDIT_RO"
    assert itc.resolve_intent_category("IMPROVEMENT", is_micro=True) == "MICRO_VIBE"
    assert itc.resolve_intent_track_profile("OPTIMIZATION") == "refactor_rsi"
    assert itc._sanitize_tools_allowed(["read_file", "search_web", "mcp_foo", "send_message"]) == ["read_file", "send_message"]
    assert itc._normalize_gov_ro_domain(True, False, False, "Other", ["Other"], "NK-RSI-Auditor", {"domain_id": "DOM-02", "domain_name": "SPEC"}) == ("NK-Oracle-Evaluator", ["NK-Oracle-Evaluator", "NK-Python-Async-Builder"], "NK-RSI-Auditor", "DOM-04", "AUDIT_DAST_AND_RCA")
    assert itc.select_execution_regime("full-stack parallelo")["recommended_regime"] == "R3"
    assert itc.select_execution_regime("teamwork")["recommended_regime"] == "R4"
    assert itc.select_execution_regime("implementa", changed_lines=300)["recommended_regime"] == "R2"
    assert itc._normalize_tier_path("./nk_hub/.staging/lanes/l1/scripts/a.py") == "scripts/a.py"
    assert itc.resolve_lane_and_adr_mode("R1", read_only=False, file_count=1, changed_lines=10, effective_tier="TIER_A")["execution_lane"] == "FAST_LOCAL"


def test_g2_fast_vsr_domain_queries_and_cc_norms() -> None:
    """[C-027][C-029][C-083] Verify domain matcher manifest resolution, kw points, and constants_core normalization."""
    import _internal.vibe_sprint_router as rh
    from _internal.vibe_sprint_router import constants_core as cc

    manifest = {"domains": {"DOM-04": {"name": "AUDIT_DAST_AND_RCA", "primary_skill": "NK-Security-Auditor", "keywords": ["drift", "sha"]}}, "skills_index": {"NK-Ideator": {"domain_id": "DOM-01", "domain_name": "GOV_AND_ROUTING"}}, "scripts_index": {"custom_mod.py": {"domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL"}}, "intent_dispatch_table": {}}
    dm_stub = SimpleNamespace(_load_registry_manifest=lambda: manifest, DISCOVERY_KEYWORDS=("discovery", "esplora"))
    for q, key, exp in (("[4]", "dashboard_node", 4), ("si", "domain_id", "DOM-03"), ("DOM-04 check", "primary_skill", "NK-Security-Auditor"), ("usa NK-Ideator", "primary_skill", "NK-Ideator")):
        assert rh.resolve_domain_from_manifest_impl(dm_stub, q)[key] == exp
    for q, key, exp in (("verifica custom_mod.py", "domain_id", "DOM-03"), ("controlla drift sha", "domain_id", "DOM-04"), ("esplora progetto", "domain_id", "DOM-02"), ("richiesta generica sconosciuta", "domain_id", "DOM-03")):
        assert rh.resolve_domain_from_manifest_impl(dm_stub, q)[key] == exp
    assert rh._has_audit_forensic_intent("audit rca su router") is True
    assert rh._token_matches_keyword("c++", "usa c++ ora", {"c++"}) is True
    assert rh._compute_kw_points("NK-Python-Async-Builder", "fastapi", True) == 3
    assert rh._compute_domain_affinity("DOM-04", "audit sicurezza oracle") >= 2
    assert len(rh._match_granular_skills("sviluppa endpoint fastapi e progetta ui openapi")) >= 2
    for cmd_t, scr_t, exp_ro in (
        ("echo ok; del scripts\\a.py", "other", True),
        ("", "other", False),
        ("del a.py", "other", True),
    ):
        assert cc._has_destructive_shell_command(cmd_t) is exp_ro
    for norm_in, norm_exp in (("a\u200bb\u00e0", "abà"), ("caff\u00e8\u200b", "caffè")):
        assert cc._normalize_input_text(norm_in) == norm_exp
    assert (cc._strip_zero_width_chars("a\u200bb"), cc._strip_zero_width_chars("")) == ("ab", "")
    assert (cc._normalize_explicit_mode("Mode-B"), cc._normalize_explicit_mode("invalid"), cc._normalize_explicit_mode("b")) == ("mode_b", None, "mode_b")


def _check_r2b_intake_compiler_ok(tmp_path: Path) -> bool:
    from _internal.vibe_sprint_router import intake_compiler as ic, mission_intake as mi

    ext_n, ext_cfg = tmp_path / "r2b_ic_node", tmp_path / "r2b_ic_cfg"
    (ext_n / "frontend").mkdir(parents=True)
    (ext_n / "frontend" / "package.json").write_text("{}", encoding="utf-8")
    ext_cfg.mkdir()
    (ext_cfg / "nk_project.json").write_text(json.dumps({"template": "node-ts"}), encoding="utf-8")
    cat_on = {"flags": {"intake_enabled": True}, "missions": {"M3_FIX_BUG": {"requires_interview": False}, "M1_NEW_APP": {"requires_interview": True}}}
    tpl_ok = (
        ic.resolve_intake_template(ext_cfg, {}) == "node-ts" and ic.resolve_intake_template(ext_n, {}) == "node-ts"
        and ic.resolve_intake_template(None, {"target_stack": "React"}) == "node-ts" and ic.resolve_intake_template(None, {"target_stack": "Decidi"}, "FastAPI + React") == "fullstack"
        and ic.resolve_intake_template(None, {}, "Solo FastAPI") == "python"
    )
    mi_ok = (
        mi._has_prompt_path_anchor("Usa https://example.com/a/b.py") is False and mi._has_prompt_path_anchor("Modifica src/app.py") is True
        and mi._mission_requires_interview("M3_FIX_BUG", cat_on) is False and mi._mission_requires_interview("M1_NEW_APP", None) is True
        and mi._should_hard_skip_intake("Bug", "M3_FIX_BUG", "ORCHESTRATED", 2) is True and mi._should_hard_skip_intake("Bug", "M3_FIX_BUG", "ORCHESTRATED", 0, catalog=cat_on) is True
        and mi._should_hard_skip_intake("Bug", "M3_FIX_BUG", "ORCHESTRATED", 0) is False
    )
    return tpl_ok and mi_ok


def test_g2_fast_vsr_manifest_shards_rehydration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-027][C-029][C-083] Verify manifest shard merging, staged shard path resolution, and broken JSON handling."""
    from _internal.vibe_sprint_router import stt_normalize as dm

    repo = _make_g2_repo(tmp_path, "dm_shards")
    stg_gen = repo / ".staging" / "nk_genome"
    (stg_gen / "shards").mkdir(parents=True)
    (repo / "nk_genome" / "shards").mkdir(parents=True)
    shard_doc = {"domain": {"name": "AUDIT"}, "skills_index": {"NK-Audit": {"sector": "SEC"}}, "scripts_index": {"audit.py": {}}, "intent_dispatch_table": {"_routes": [["NK-Audit", "mode_d", ["k2"]]], "k1": ["Only"], "k_str": "mode_d", "k_dict": {"domain_id": "D1", "recommended_mode": "mode_b"}}}
    (stg_gen / "shards" / "dom04.json").write_text(json.dumps(shard_doc), encoding="utf-8")
    (repo / "nk_genome" / "shards" / "prod_only.json").write_text("{}", encoding="utf-8")
    man = stg_gen / "nk_registry_manifest.json"
    man.write_text("{}", encoding="utf-8")
    doms, sks, scs, disp = {}, {}, {}, {}
    dm._merge_single_shard_into("DOM-04", shard_doc, {}, doms, sks, scs, disp)
    rehyd = dm._rehydrate_router_manifest_shards(man, {"shards": {"DOM-00": "shards/prod_only.json", "DOM-04": "shards/dom04.json"}})
    monkeypatch.setattr(dm, "_DEFAULT_WORKSPACE_ROOT", tmp_path)
    (tmp_path / "nk_genome").mkdir(exist_ok=True)
    (tmp_path / "nk_genome" / "nk_registry_manifest.json").write_text("{broken", encoding="utf-8")
    bad_load = dm.load_registry_manifest_impl(SimpleNamespace(staging_dir=tmp_path / ".staging", workspace_root=tmp_path))
    assert dm._resolve_shard_file_path(stg_gen, "shards/dom04.json") == stg_gen / "shards" / "dom04.json"
    assert dm._resolve_shard_file_path(stg_gen, "shards/missing.json") is None
    assert "DOM-04" in doms and "k2" in disp and disp["k_str"]["recommended_mode"] == "mode_d"
    assert "DOM-00" not in rehyd.get("domains", {})
    assert "DOM-04" in rehyd.get("domains", {})
    assert dm._rehydrate_router_manifest_shards(Path("m.json"), {"shards": "bad"}) == {"shards": "bad"}
    assert bad_load == {}
    assert _check_r2b_intake_compiler_ok(tmp_path) is True


def test_g2_fast_vsr_ast_risk_and_capsules(vsr_ast_mod_ws: Tuple[Path, Any, Path, Path, Path, Path, Path], tmp_path: Path) -> None:
    """[C-027][C-029] Verify ast_risk_and_capsule scoring, capsule loading, and changed LOC estimation."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc

    repo, stub, ext_f, _, _, _, _ = vsr_ast_mod_ws
    assert stub.load_prewarmed_capsule()["status"] == "EMPTY"
    (repo / "nk_tracking" / "memory" / "tier1_active_capsule.json").write_text(json.dumps({"lessons": [{"lesson": "Zero-mock"}], "domains": {"DOM-01": {"total_tokens": 50, "context": "long"}, "DOM-02": {"total_tokens": 0, "context": "y"}, "DOM-BAD": "bad"}}), encoding="utf-8")
    assert "context" not in stub.load_prewarmed_capsule(compact=True)["domains"]["DOM-01"]
    assert "context" in stub.load_prewarmed_capsule(compact=False)["domains"]["DOM-01"]
    assert "<env_capsule>" in stub.format_compact_env_capsule()
    new_f = repo / ".staging" / "new_arc2.py"
    new_f.parent.mkdir(parents=True, exist_ok=True)
    new_f.write_text("a\nb\nc\n", encoding="utf-8")
    (tmp_path / "ext_arc2.py").write_text("1\n2\n", encoding="utf-8")
    for kwargs, exp in (
        ({"files": [".staging/lanes/g2/scripts/pkg/a.py"]}, 1),
        ({"changed_lines": 42}, 42),
        ({"files": [str(ext_f), str(tmp_path / "none.py")]}, 2),
        ({"files": []}, 0),
        ({"files": [str(tmp_path / "ext_arc2.py")]}, 2),
        ({"files": [".staging/new_arc2.py"]}, 3),
    ):
        assert arc.estimate_changed_loc_impl(stub, **kwargs) == exp
    assert arc.validate_generated_prompt_impl(stub, "prompt_v.txt")["passed"] is True
    assert arc.diff_changed_lines_impl(["a", "b"], ["a", "c", "d"]) == 2
    assert arc.compute_ast_risk_score_impl(stub, "def f():\n if x:\n  for i in r:\n   pass\n", "a.py")["recommended_mode"] == "mode_c"
    assert arc.compute_ast_risk_score_impl(stub, "def bad(:\n", "a.py")["risk_score"] == 1.0
    assert arc.compute_ast_risk_score_impl(stub, "\n".join(["line"] * 320), "README.md")["recommended_mode"] == "mode_a"
    assert arc.compute_ast_risk_score_impl(stub, "\n".join(["x"] * 200), "doc.md")["recommended_mode"] == "mode_b"
    assert arc.compute_ast_risk_score_impl(stub, "import os\nclass A:\n    def f(self, x):\n        if x:\n            for y in x:\n                return y\n", "ok.py")["max_depth"] == 4
    assert arc.compute_ast_risk_score_impl(stub, "a\nb\n", "note.md")["loc"] == 2
    assert "[NK-VIBE-SPRINT-SPEC" in arc.generate_inline_micro_spec_impl(stub, "scripts/a.py", "fix bug", {"risk_score": 0.1, "loc": 5, "max_depth": 1})



def test_g2_fast_vsr_transcript_and_cli_prompt(
    vsr_ast_mod_ws: Tuple[Path, Any, Path, Path, Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-027][C-029] Verify transcript extraction, brain log candidates, capsule fallbacks, and CLI prompt resolution."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc

    repo, _, _, brain, tp_c, tp_f, tp_big = vsr_ast_mod_ws
    assert arc._prefer_full_transcript(tp_c.parent) == tp_c
    tp_f.write_text('{"type": "USER_INPUT", "content": "full"}\n', encoding="utf-8")
    assert arc._prefer_full_transcript(tp_c.parent) == tp_f
    tp_f.unlink()
    tp_old = brain / "cid_w5_old" / ".system_generated" / "logs" / "transcript.jsonl"
    now_ts = time.time()
    os.utime(tp_c, (now_ts - 5, now_ts - 5))
    os.utime(tp_old, (now_ts - 3600, now_ts - 3600))
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    assert arc._collect_brain_transcript_candidates(brain, None) == [tp_c]
    os.utime(tp_old, (now_ts - 10, now_ts - 10))
    assert arc._collect_brain_transcript_candidates(brain, None) == []
    assert arc._collect_brain_transcript_candidates(brain, "cid_w5") == [tp_c]
    assert arc._collect_brain_transcript_candidates(tmp_path / "no_brain", None) == []
    with pytest.raises(FileNotFoundError):
        arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file="missing.txt", stdin=False, classify_prompt=None, prompt="V", positional_prompt=[]), workspace_root=tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO("da stdin"))
    assert arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=True, classify_prompt=None, prompt="V", positional_prompt=[]), repo) == "da stdin"
    assert arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file="prompt.txt", stdin=False, classify_prompt=None, prompt="V", positional_prompt=[]), repo) == "da file"
    assert arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=False, classify_prompt="spiega", prompt="Vibe Sprint Change", positional_prompt=[]), repo) == "spiega"
    assert arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=["spiega", "tutto"], meta_prompt_gate=False, no_gate=False, transcript=None), repo) == "spiega tutto"
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_hook_gate import pre_invocation as pi, pre_invocation_l0 as pl0
    (tmp_path / "ext_app").mkdir()
    (tmp_path / "ext_app" / "nk_project.json").write_text("{}", encoding="utf-8")
    m3_sc = pl0._derive_server_extra_scopes(str(tmp_path / "ext_app"), "M3_FIX_BUG")
    p_sha, l0_ttl = "a" * 64, tmp_path / "l0_gate_ttl.json"
    l0_ttl.write_text(json.dumps(sgs.sign_l0_gate_payload({"turn_prompt_sha256": p_sha, "ts": time.time() - 500.0, "ttl_seconds": 60}, repo_root=repo, conv_id="cid_ttl")), encoding="utf-8")
    st_p, st_d = tmp_path / "fg_hyd.json", {}
    st_p.write_text(json.dumps({"last_granted_extra_scopes": ["app/", "  ", 123], "last_granted_expires_at": 1234.5}), encoding="utf-8")
    pi._hydrate_extra_state(str(st_p), st_d)
    assert all((pl0._extract_user_raw_text({"role": "user", "content": [{"type": "text", "text": "fix bug"}]}) == "fix bug", "app/" in m3_sc, "Dockerfile" not in m3_sc, "package.json" not in m3_sc, pl0._load_verified_l0_gate(str(l0_ttl), p_sha, conv_id="cid_ttl", repo_root=repo) is None, st_d == {"last_granted_extra_scopes": ["app/"], "last_granted_expires_at": 1234.5}))


def test_g2_fast_vsr_transcript_tail_and_capsule_edges(tmp_path: Path) -> None:
    """[C-027][C-029] Verify transcript tail/list readers, staged/prod pairs, and invalid capsule status."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc

    repo = _make_g2_repo(tmp_path, "arc_edges")
    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "big_tp_arc.jsonl").write_text("x" * 140000 + '\n{"type":"USER_INPUT","content":"tail_big"}\n', encoding="utf-8")
    (tmp_path / "rel_p_arc.txt").write_text("ok_rel", encoding="utf-8")
    (tmp_path / "tr_cli_arc.jsonl").write_text('{"type":"USER_INPUT","content":"ciao_cli"}\n', encoding="utf-8")
    (tmp_path / "ext_arc3.py").write_text("1\n2\n", encoding="utf-8")
    (tmp_path / "bad_cap_arc" / "nk_tracking" / "memory").mkdir(parents=True)
    (tmp_path / "bad_cap_arc" / "nk_tracking" / "memory" / "tier1_active_capsule.json").write_text("{bad", encoding="utf-8")
    args_tr = SimpleNamespace(prompt_file=None, stdin=False, classify_prompt=None, prompt="V", positional_prompt=[], meta_prompt_gate=True, transcript=str(tmp_path / "tr_cli_arc.jsonl"), conversation_id="c1")
    for got, exp in (
        (arc._extract_user_text_from_record({"user_input": ["uno", {"text": "due"}]}), "uno\ndue"),
        (arc._extract_user_text_from_record({"type": "USER_INPUT", "content": [{"text": "ciao"}]}), "ciao"),
        (arc._extract_user_text_from_record({"type": "USER_INPUT"}), None),
        (arc._read_tail_user_input(tmp_path / "missing.jsonl"), None),
        (arc._read_tail_user_input(tmp_path / "big_tp_arc.jsonl"), "tail_big"),
        (arc._read_latest_user_input_from_transcript(transcript_arg=str(tmp_path / "tr_cli_arc.jsonl")), "ciao_cli"),
    ):
        assert got == exp
    assert arc._invoke_transcript_reader(lambda p: f"1:{p}", args_tr) == f"1:{args_tr.transcript}"
    assert arc._invoke_transcript_reader(lambda p, conversation_id=None: f"2:{conversation_id}", args_tr) == "2:c1"
    assert arc._read_cli_prompt_file("rel_p_arc.txt", tmp_path) == "ok_rel"
    assert arc._resolve_staged_and_prod_pair(".staging/lanes/g2/scripts/pkg/a.py", repo, repo / ".staging")[0].exists()
    assert arc._resolve_staged_and_prod_pair(str(repo / ".staging" / "lanes" / "l1" / "scripts" / "a.py"), repo, repo / ".staging")[1] == repo / "scripts" / "a.py"
    assert arc._resolve_staged_and_prod_pair(str(tmp_path / "ext_arc3.py"), repo, repo / ".staging")[2] == 2
    assert arc._resolve_staged_and_prod_pair(str(tmp_path / "miss_ext_arc3.py"), repo, repo / ".staging")[2] == 0
    assert (arc._clean_user_text_candidate(""), arc._extract_text_from_list_val(["uno", {"text": "due"}]), arc._extract_text_from_list_val([123, {"text": ""}])) == (None, "uno\ndue", None)
    assert arc.load_prewarmed_capsule_impl(SimpleNamespace(workspace_root=tmp_path / "bad_cap_arc", staging_dir=tmp_path / "bad_cap_arc" / ".staging"))["status"] == "EMPTY"
    assert isinstance(arc._collect_env_transcript_candidates(), list)
    assert arc._resolve_transcript_cli_prompt(SimpleNamespace(meta_prompt_gate=False, no_gate=False, transcript=None)) is None
    assert arc._resolve_transcript_cli_prompt(args_tr) == "ciao_cli"


def _check_r2b_eb_stt_and_l0_seal_ok(repo: Path, tmp_path: Path) -> bool:
    from _internal.nk_hook_gate import pre_invocation_l0 as pl0
    from _internal.vibe_sprint_router import envelope_builder as eb, stt_normalize as sn

    ext_v = tmp_path / "r2b_vibe_app"
    (ext_v / "src").mkdir(parents=True, exist_ok=True)
    st_eb: Dict[str, Any] = {"rec_mode": "mode_c", "fsm_state": "AWAIT_CONFIRM", "bypassed": False, "tools_allowed": ["read_file"], "effective_tier": "TIER_A"}
    eff_eb = eb._apply_mission_intake_to_state(SimpleNamespace(workspace_root=ext_v), st_eb, "Crea app gestionale ordini", {"execution_lane": "ORCHESTRATED"}, None, "CONFIRM", norm_prompt="")
    st_pro: Dict[str, Any] = {"rec_mode": "mode_c", "fsm_state": "AWAIT_CONFIRM", "bypassed": False, "tools_allowed": ["read_file"], "effective_tier": "TIER_A"}
    eb._apply_mission_intake_to_state(SimpleNamespace(workspace_root=ext_v), st_pro, "Crea app !pro", {"execution_lane": "ORCHESTRATED"}, None, "CONFIRM", norm_prompt="")
    md_v = sn.format_meta_prompt_markdown_impl(SimpleNamespace(workspace_root=WORKSPACE_ROOT), {"ux_mode": "vibe", "fsm_state": "BYPASSED", "mission_kind": "M3_FIX_BUG"})
    md_bp = sn.format_meta_prompt_markdown_impl(SimpleNamespace(workspace_root=WORKSPACE_ROOT), {"ux_mode": "pro", "fsm_state": "BYPASSED", "brief_id": "B1", "intent_hash_sha256": "a" * 64})
    md_ac = sn.format_meta_prompt_markdown_impl(SimpleNamespace(workspace_root=WORKSPACE_ROOT), {"ux_mode": "pro", "fsm_state": "AWAIT_CONFIRM", "brief_id": "B1", "intent_hash_sha256": "a" * 64})
    hk_s = tmp_path / "r2b_hk_seal"
    hk_s.mkdir(exist_ok=True)
    comp = __import__("_internal.vibe_sprint_router.intake_compiler", fromlist=["write_intake_seal", "compile_intake_spec"])
    comp.write_intake_seal(repo, "cid_s1", "IB-SEAL1", comp.compile_intake_spec(brief_id="IB-SEAL1", mission_kind="M1_NEW_APP", data_isolation="multi_tenant"), hooks_dir=hk_s)
    st_ok, st_bad = {}, {}
    pl0._handle_verified_l0_gate({"fsm_state": "AWAIT_CONFIRM", "gate_mode": "CONFIRM", "brief_id": "IB-SEAL1", "intake_sealed": True, "ux_mode": "vibe"}, str(repo), "cid_s1", "sha_s1", st_ok, hooks_dir=str(hk_s))
    pl0._handle_verified_l0_gate({"fsm_state": "AWAIT_CONFIRM", "gate_mode": "CONFIRM", "brief_id": "IB-MISS", "intake_sealed": True}, str(repo), "cid_s1", "sha_s2", st_bad, hooks_dir=str(hk_s))
    return (
        eff_eb == "CONFIRM" and st_eb["fsm_state"] == "REFINE" and st_eb["rec_mode"] == "mode_a" and st_eb["effective_tier"] == "TIER_C"
        and st_pro["ux_mode"] == "pro"
        and "Risolvi bug" in md_v and "Stato FSM:" in md_bp and "Intent Hash SHA-256:" in md_ac
        and pl0._verify_sealed_intake_if_required({"intake_sealed": True, "brief_id": ""}, str(repo), "cid_s1", {}) is False
        and pl0._verify_sealed_intake_if_required({"intake_sealed": True, "brief_id": "IB-1"}, str(repo), "", {}) is False
        and st_ok["l0_pending_confirm_sha"] == "sha_s1" and st_ok["active_ux_mode"] == "vibe" and len(st_ok["active_intake_spec_sha256"]) == 64 and st_bad["l0_pending_confirm_sha"] == ""
    )


def _check_r2b_router_l0_and_seal_ok(rc: Any, repo: Path, tmp_path: Path, monkeypatch: Any) -> str:
    for env_k in ("NK_CONVERSATION_ID", "ANTIGRAVITY_CONVERSATION_ID", "NK_HOOKS_TEMP_DIR"):
        monkeypatch.delenv(env_k, raising=False)
    c1 = rc._resolve_l0_conv_id(SimpleNamespace(conversation_id="", workspace_root=str(repo)))
    c2 = rc._resolve_l0_conv_id(SimpleNamespace(conversation_id="", workspace_root=str(tmp_path / "other_r2b")))
    p_ref: Dict[str, Any] = {}
    rc._attach_intake_l0_fields(p_ref, {"fsm_state": "REFINE", "mission_kind": "M1_NEW_APP", "ux_mode": "  "}, None, None, intake_sealed=True)
    p_rnd: Dict[str, Any] = {}
    rc._attach_intake_l0_fields(p_rnd, {"fsm_state": "AWAIT_CONFIRM", "ux_mode": "vibe"}, "a" * 64, 3, intake_sealed=False)
    ws_mono, hk_m = tmp_path / "r2b_mono_ws", tmp_path / "r2b_mono_hk"
    ws_mono.mkdir(exist_ok=True)
    hk_m.mkdir(exist_ok=True)
    (ws_mono / "nk_project.json").write_text(json.dumps({"intake_spec": {"requirements": [{"id": "R-SEC-IDOR", "mandatory": True}]}}), encoding="utf-8")
    err_hit = False
    try:
        rc._maybe_seal_compiled_intake({"brief_id": "IB-MONO", "adr_mode": "ADR_LITE", "intake": {"status": "READY", "mission_kind": "M2_ADD_FEATURE", "data_isolation": "single_user_local", "answers": {}}}, hk_m, ws_mono, "cid_m")
    except ValueError:
        err_hit = True
    sealed_ok = rc._maybe_seal_compiled_intake({"brief_id": "IB-OKR", "adr_mode": "ADR_NONE", "intake": {"status": "READY", "mission_kind": "M2_ADD_FEATURE", "data_isolation": "multi_user_rbac", "answers": {"scope_area": "API"}}}, hk_m, WORKSPACE_ROOT, "cid_m")
    sealed_no = rc._maybe_seal_compiled_intake({"intake": {"status": "NEEDS_REFINE"}}, hk_m, WORKSPACE_ROOT, "cid_m")
    ok_persist = rc._persist_l0_gate_state("p", {"fsm_state": "AWAIT_CONFIRM"}, SimpleNamespace(conversation_id="cid_p_ok", workspace_root=str(repo)))
    err_persist = rc._persist_l0_gate_state("p", {"fsm_state": "AWAIT_CONFIRM", "ttl_seconds": "bad_int"}, SimpleNamespace(conversation_id="cid_p_ok", workspace_root=str(repo)))
    checks = {
        "cid": (c1.startswith("default_") and c2.startswith("default_") and c1 != c2),
        "p_ref": ("ux_mode" not in p_ref and p_ref.get("refine_round") == 1 and p_ref.get("intake_sealed") is True),
        "p_rnd": (p_rnd.get("ux_mode") == "vibe" and p_rnd.get("refine_round") == 3 and "intake_sealed" not in p_rnd),
        "err_hit": err_hit, "sealed_ok": sealed_ok is True, "sealed_no": sealed_no is False,
        "ok_persist": ok_persist is True, "err_persist": err_persist is False,
    }
    bad = [k for k, v in checks.items() if not v]
    return "OK" if not bad else f"BAD:{bad}"


def test_g2_fast_vsr_envelope_validation_and_bypass(tmp_path: Path) -> None:
    """[C-027][C-029][C-083] Verify envelope_builder payload schema validation, standard state, and bypass rules."""
    from _internal.vibe_sprint_router import envelope_builder as eb

    repo = _make_g2_repo(tmp_path, "vsr_eb_val")
    valid_p = {"brief_id": "b1", "fsm_state": "BYPASSED", "gate_mode": "BYPASS", "enabled": True, "bypassed": True, "bypass_reason": "OK", "bypass_scope": "NONE", "auto_bypass_eligible": False, "standby_mode": False, "conceptual_mirror": "m", "optimized_meta_prompt": "p", "requirements_r_ids": ["R1"], "voice_corrections_applied": [], "out_of_scope": [], "ambiguities": [], "recommended_mode": "mode_d", "primary_agent": "NK-Ideator", "native_subagent": "NK-Arch-Specifier", "tools_allowed": ["read_file"], "intrinsic_protocols": [], "autonomous_slash_equivalence": {"goal": False, "boost": False, "plan": False, "implementation": False}, "intent_hash_sha256": "0" * 64, "ttl_seconds": 60, "classified_track": "CONTROL"}
    for key, val in (("extra_bad", 1), ("fsm_state", "BAD"), ("enabled", "yes"), ("ttl_seconds", 10), ("classified_track", "BAD_TRK"), ("matched_skills", "not_list")):
        with pytest.raises(ValueError):
            eb._validate_meta_prompt_gate_payload({**valid_p, key: val})
    with pytest.raises(ValueError):
        eb._validate_meta_prompt_gate_payload({**valid_p, "rsi_profile": 123})
    with pytest.raises(ValueError):
        eb._check_opt_enum({"recommended_regime": "BAD"}, "recommended_regime", {"R0"})
    stub_r = SimpleNamespace(workspace_root=repo, is_gate_exempt=lambda p: p.startswith("!diretto"), resolve_intrinsic_vibe_protocols=lambda *_a, **_kw: {"intrinsic_protocols": [], "autonomous_slash_equivalence": {"plan": False, "implementation": False}}, classify_prompt_intent=lambda *_a, **_kw: {"recommended_mode": "mode_c", "primary_agent": "NK-Python-Async-Builder", "native_subagent": "NK-Builder-Agent", "classified_track": "IMPROVEMENT"})
    std_state, eff_mode = eb._build_standard_envelope_state(stub_r, "aggiorna test", "aggiorna test", {}, {"requirements": ["R1"]}, True, "ON", None, None, None, None, True, True)
    assert eb._validate_meta_prompt_gate_payload(valid_p)["brief_id"] == "b1"
    assert eb._check_opt_enum({}, "recommended_regime", {"R0"}) is None
    assert eff_mode == "CONFIRM" and std_state["intent_track"] == "IMPROVEMENT"
    assert eb._build_outbound_handoff_state("COMPACT", "c_r4")["conceptual_mirror"].find("c_r4") >= 0
    assert eb._build_standby_handoff_state()["standby_mode"] is True
    assert eb._is_prompt_gate_exempt_for_envelope(stub_r, "spiega", "spiega", {"bypass_requested": True}) is True
    assert eb._is_prompt_gate_exempt_for_envelope(stub_r, "verifica", "verifica", {"bypass_requested": False}) is False
    assert eb._is_auto_bypass_eligible("mode_d", "mode_d", {"read_only": True}, ["a.py"], None, "leggi") is False
    assert eb._is_auto_bypass_eligible("mode_c", "mode_c", {}, None, None, "x") is False
    assert eb._is_auto_bypass_eligible("mode_d", "mode_d", {"read_only": True}, None, None, "spiega") is True
    for args, exp in (
        (("mode_c", {"execution_lane": "FAST_LOCAL", "effective_tier": "TIER_A"}, ["README.md"], 10, "aggiorna doc"), True),
        (("mode_d", {}, None, None, "x"), False),
        (("mode_c", {"execution_lane": "FAST_LOCAL", "effective_tier": "TIER_A"}, [], None, "x"), False),
        (("mode_c", {"execution_lane": "FAST_LOCAL", "effective_tier": "TIER_A"}, ["a.md"], True, "x"), False),
        (("mode_c", {"execution_lane": "FAST_LOCAL", "effective_tier": "TIER_A", "role_conflicts": ["r"]}, ["a.md"], 10, "x"), False),
    ):
        assert eb._is_fast_local_tier_a_bypass_eligible(*args) is exp


def test_g2_fast_vsr_envelope_handoff_and_reqs(tmp_path: Path) -> None:
    """[C-027][C-029] Verify envelope_builder hook cid scan, clause splitting, ADR context, and V2 fallback helpers."""
    import adr_engine as _adr_e
    from _internal.vibe_sprint_router import envelope_builder as eb

    repo = _make_g2_repo(tmp_path, "vsr_eb_reqs")
    hk_scan = tmp_path / "hk_scan"
    hk_scan.mkdir()
    (hk_scan / "fastguard_cid_recent.json").write_text("{}", encoding="utf-8")
    (hk_scan / "probe_default_bad.jsonl").write_text("", encoding="utf-8")
    stub_r = SimpleNamespace(workspace_root=repo, is_gate_exempt=lambda _p: True, normalize_voice_stt_input=lambda p: {"raw_prompt": p}, detect_outbound_handoff_intent=lambda _p: None)
    assert (eb._scan_hooks_dir_for_cid(hk_scan), eb._scan_hooks_dir_for_cid(tmp_path / "no_hk_eb"), len(eb._split_requirement_clauses(_LONG_REQ_STR)), len(eb._summarize_eval_text(("`code` " + "parola " * 45 + '"tail').strip())) > 20) == ("cid_recent", "", 64, True)
    assert eb._extract_active_v2_requirements({"payload": {"requirements": [{"req_id": "R2", "text": "fix"}], "summary": "s"}}) == ["R2: fix"]
    assert ({eb._build_adr_context_passive(stub_r, "ADR_LITE"), eb._build_adr_context_passive(SimpleNamespace(workspace_root=None), "ADR_LITE")}, eb._build_adr_context_passive(stub_r, "NONE")) == ({""}, "")
    (repo / "DECISIONS.md").write_text("# ADR\n", encoding="utf-8")
    raw_dec = eb._build_adr_context_passive(stub_r, "ADR_LITE")
    c_txt = ""
    for idx in range(1, 13):
        sec, _ = _adr_e.build_adr_entry_markdown(c_txt, title=f"D{idx}", decision="Body " + ("z" * 180), date="2026-12-13")
        c_txt = f"{c_txt}\n{sec}".strip()
    (repo / "DECISIONS.md").write_text(c_txt, encoding="utf-8")
    full_ctx = eb._build_adr_context_passive(stub_r, "ADR_LITE")
    assert (bool(raw_dec), full_ctx.index("ADR-0012:") < full_ctx.index("ADR-0008:") and "ADR-0001:" not in full_ctx) == (True, True)
    assert (eb._first_nonempty_str({}, ("a",), "def"), eb._active_v2_fallback_text({"last_summary": "ls"}, {}, "d"), eb._cid_from_hook_filename("cid_a_integrity.json")) == ("def", "ls", "cid_a")
    assert (len(eb._split_single_clause_segment("- uno - due")) >= 1, eb._resolve_stt_and_outbound(stub_r, "p", "p", True, None)[0]["raw_prompt"], eb._prepare_eval_text_and_reqs({"payload": {"requirements": ["R1: x"]}}, "c")[1]) == (True, "p", ["R1: x"])


def test_g2_fast_vsr_router_cli_dispatch(tmp_path: Path) -> None:
    """[C-027][C-029][C-083] Verify router_core CLI dispatch outputs, L0 HMAC persistence, and mode_d/dashboard routing."""
    from _internal.nk_common import session_grant_store as sgs
    from _internal.vibe_sprint_router import intent_track_classifier as itc, router_core as rc

    repo = _make_g2_repo(tmp_path, "vsr_cli")
    rc._persist_l0_gate_state("Analizza struttura", {"fsm_state": "BYPASSED"}, SimpleNamespace(conversation_id="cid_l0_test", workspace_root=str(repo)))
    l0_file = next(Path(os.environ["NK_HOOKS_TEMP_DIR"]).rglob("l0_gate_cid_l0_test.json"))
    ns_base = dict(test=False, lane_id=None, validate_generated_prompt=None, mode=None, json=False, meta_prompt_gate=False, no_gate=False, files=None, compact=False, force_gate=False, changed_lines=None, conversation_id="cid_cli_d", workspace_root=str(repo), prompt="Vibe Sprint Change", classify_prompt=None, discovery_check=False, prompt_file=None, stdin=False, capsule=False)
    cli_outs, buf_o = [], io.StringIO()
    with contextlib.redirect_stdout(buf_o), contextlib.redirect_stderr(io.StringIO()):
        for ov in ({"test": True}, {"validate_generated_prompt": "```python\nx = 1", "json": False}, {"meta_prompt_gate": True, "classify_prompt": "Analizza stato", "compact": True}, {"meta_prompt_gate": True, "classify_prompt": "Analizza stato", "compact": False}, {"files": ["scripts/pkg/a.py"], "changed_lines": 200, "capsule": True, "json": True}, {"files": ["scripts/pkg/a.py"], "changed_lines": 10, "mode": "mode_c", "json": False}):
            buf_o.seek(0)
            buf_o.truncate(0)
            cli_outs.append((rc.dispatch_router_cli(SimpleNamespace(**{**ns_base, **ov})), buf_o.getvalue()))
        for ov in ({"prompt_file": str(tmp_path / "missing_prompt.txt")}, {"capsule": True}, {}):
            buf_o.seek(0)
            buf_o.truncate(0)
            cli_outs.append((rc.dispatch_router_cli(SimpleNamespace(**{**ns_base, **ov})), buf_o.getvalue()))
    rc_list = list(map(itemgetter(0), cli_outs))
    assert rc_list[:5] == [0, 1, 0, 0, 0]
    assert rc_list[5:] == [0, 1, 0, 0]
    assert ("NK-PROMPT-LINTER" in cli_outs[1][1], "[L0-COMPACT]" in cli_outs[2][1], "[META-PROMPT-GATE]" in cli_outs[3][1]) == (True, True, True)
    assert "tier1_capsule" in json.loads(cli_outs[4][1])
    assert ("NK-VIBE-SPRINT-SPEC" in cli_outs[5][1], "VibeSprintRouter CLI ready" in cli_outs[8][1]) == (True, True)
    assert sgs.verify_l0_gate_hmac(json.loads(l0_file.read_text(encoding="utf-8")), "cid_l0_test", repo) is True
    assert rc._resolve_l0_conv_id(SimpleNamespace(conversation_id="cid_l0_test", workspace_root=str(repo))) == "cid_l0_test"
    assert itc._build_dashboard_selector_intent("[0]", 0, "mode_d")["read_only"] is True
    assert itc._resolve_mode_d_routing({"domain_id": "DOM-03", "domain_name": "B"}, False, True)[0] == "NK-Oracle-Evaluator"
    assert _check_r2b_eb_stt_and_l0_seal_ok(repo, tmp_path) is True


def test_g2_fast_vsr_router_cli_flags_and_l0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-027][C-029] Verify router_core CLI l0 flag variants, skip_bypass_overwrite, and facade attribute fallback."""
    from _internal.vibe_sprint_router import router_core as rc

    repo = _make_g2_repo(tmp_path, "vsr_cli_flags")
    bad_l0, oth_l0 = tmp_path / "bad_l0_rc.json", tmp_path / "oth_l0_rc.json"
    bad_l0.write_text("{bad", encoding="utf-8")
    oth_l0.write_text('{"fsm_state":"OTHER"}', encoding="utf-8")
    base = dict(test=False, workspace_root=str(repo), lane_id=None, prompt_file=None, stdin=False, classify_prompt=None, prompt="spiega", positional_prompt=[], validate_generated_prompt=None, meta_prompt_gate=True, no_gate=False, force_gate=False, files=[], changed_lines=None, mode=None, discovery_check=False, capsule=True, compact=True, json=False, transcript=None, conversation_id="cid_rc_d", force_l0_bypass=False, l0_fsm_state="BYPASSED", l0_gate_mode="BYPASS", l0_brief_id="b1")
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for ov, exp in (
            ({}, 0),
            ({"prompt": "modifica scripts/a.py", "meta_prompt_gate": False, "files": [".staging/a.py"], "changed_lines": 200, "json": True}, 0),
            ({"prompt": "Vibe Sprint Change", "meta_prompt_gate": False, "compact": False}, 0),
            ({"prompt_file": "missing_rc_xyz.txt", "meta_prompt_gate": False, "capsule": False}, 1),
            ({"prompt": "Verifica file in sola lettura", "validate_generated_prompt": "__USE_PROMPT__", "meta_prompt_gate": False, "capsule": False, "json": True}, 0),
            ({"classify_prompt": "spiega", "prompt": "Vibe Sprint Change", "meta_prompt_gate": False}, 0),
        ):
            assert rc.dispatch_router_cli(SimpleNamespace(**{**base, **ov})) == exp
        assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "prompt": "modifica scripts/a.py", "meta_prompt_gate": False, "files": [".staging/a.py"], "changed_lines": 500, "capsule": False, "compact": False, "json": True})) == 0
        assert rc.dispatch_router_cli(SimpleNamespace(**{**base, "meta_prompt_gate": True, "no_gate": True, "capsule": False, "json": True})) == 0
    assert isinstance(rc._resolve_l0_conv_id(SimpleNamespace(conversation_id="", workspace_root=str(repo))), str)
    assert isinstance(rc._resolve_l0_conv_id(SimpleNamespace(conversation_id="../bad")), str)
    assert rc._should_skip_bypass_overwrite(bad_l0, {"fsm_state": "BYPASSED", "bypass_reason": "READONLY_MODE_D_BYPASS"}) is False
    assert rc._should_skip_bypass_overwrite(oth_l0, {"fsm_state": "BYPASSED", "bypass_reason": "READONLY_MODE_D_BYPASS"}) is False
    assert rc._build_router_for_cli(SimpleNamespace(lane_id="l1"), lambda _n, d: d).lane_id == "l1"
    assert rc._facade_attr("NON_EXISTENT_XYZ_G2", 42) == 42
    rc._write_l0_gate_record("modifica a.py", {"fsm_state": "AWAIT_CONFIRM", "gate_mode": "CONFIRM", "ttl_seconds": 900, "brief_id": "IB-1"}, SimpleNamespace(conversation_id="cid_sk_bp2", workspace_root=str(repo)))
    rc._write_l0_gate_record("spiega", {"fsm_state": "BYPASSED", "bypass_reason": "READONLY_MODE_D_BYPASS"}, SimpleNamespace(conversation_id="cid_sk_bp2", workspace_root=str(repo)))
    rec_sk = json.loads((Path(os.environ["NK_HOOKS_TEMP_DIR"]) / "l0_gate_cid_sk_bp2.json").read_text(encoding="utf-8"))
    assert all((rec_sk["fsm_state"] == "AWAIT_CONFIRM", rec_sk["gate_mode"] == "CONFIRM", rec_sk["ttl_seconds"] == 900, rec_sk["brief_id"] == "IB-1", rec_sk.get("lane_id") is None, rec_sk["execution_lane"] == ""))
    with pytest.raises(ValueError, match="origin_prompt_required"):
        rc._resolve_dual_hash_turn2(None, SimpleNamespace(intake_answers_b64="eyJ0YXJnZXRfc3RhY2siOiAiUHl0aG9uIn0=", origin_prompt=""), "p")
    rc._write_l0_gate_record("Crea app", {"fsm_state": "REFINE", "refine_round": 1}, SimpleNamespace(conversation_id="cid_t2", workspace_root=str(repo)))
    res_t2 = rc._resolve_dual_hash_turn2(None, SimpleNamespace(intake_answers_b64="eyJ0YXJnZXRfc3RhY2siOiAiUHl0aG9uIn0=", origin_prompt="Crea app", conversation_id="cid_t2", workspace_root=str(repo)), "p2")
    assert (res_t2[3], _check_r2b_router_l0_and_seal_ok(rc, repo, tmp_path, monkeypatch)) == (2, "OK")



def test_g2_fast_vsr_router_modes_and_envelopes(tmp_path: Path) -> None:
    """[C-027][C-029][C-083] Verify VibeSprintRouter run_test, Mode A..D envelopes, and ECHO/bypass."""
    from _internal.vibe_sprint_router import router_core as rc

    vsr = load_nk_script_module("vibe_sprint_router")
    repo = _make_g2_repo(tmp_path, "vsr_modes")
    router = vsr.VibeSprintRouter(workspace_root=repo)
    env_d = router.build_meta_prompt_envelope("spiega come funziona il router")
    env_b = router.build_meta_prompt_envelope("refactor modulo parser", mode="mode_b", changed_lines=220)
    env_echo = router.build_meta_prompt_envelope("implementa scripts/x.py", gate_mode="ECHO")
    env_off = router.build_meta_prompt_envelope("implementa scripts/x.py", gate_enabled=False, gate_mode="CONFIRM")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_cli = vsr.main(["--classify-prompt", "spiega il sistema", "--json"])
    assert ("VibeSprintRouter" in vsr._LAZY_EXPORT_MAP, rc.run_test()) == (True, 0)
    assert router.compute_ast_risk_score("def f(x):\n    return x\n", "mod.py")["mode_eligible"] is True
    assert router.classify_prompt_intent("Audit sicurezza TAS e drift SHA-256")["domain_id"] == "DOM-04"
    assert len(router.evaluate_meta_prompt_gate("Analizza in sola lettura la copertura dei test G2")["intent_hash_sha256"]) == 64
    assert (rc_cli, json.loads(buf.getvalue())["recommended_mode"]) == (0, "mode_d")
    assert (env_d["bypassed"], env_d["bypass_reason"], env_b["fsm_state"], "INTRINSIC_PLAN" in env_b["intrinsic_protocols"]) == (True, "READONLY_MODE_D_BYPASS", "AWAIT_CONFIRM", True)
    assert (env_echo["fsm_state"], env_echo["gate_mode"], env_off["bypassed"], env_off["fsm_state"]) == ("AWAIT_CONFIRM", "ECHO", True, "BYPASSED")


def test_g2_fast_vsr_mission_eval_and_track_fallback(
    tmp_path: Path, mission_eval_cfg: Tuple[List[Dict[str, Any]], Dict[str, Any]],
) -> None:
    """[C-027][C-029][C-083] Verify mission_eval_set accuracy, RSI profile, regime R3/R4, and track fallback."""
    from _internal.vibe_sprint_router import intent_track_classifier as itc, router_core as rc

    vsr = load_nk_script_module("vibe_sprint_router")
    repo = _make_g2_repo(tmp_path, "vsr_eval_m")
    samples, _cards = mission_eval_cfg
    mode_hits = sum(map(lambda s: vsr.classify_prompt_intent(s["prompt"])["recommended_mode"] == s["expected_mode"], samples))
    regime_hits = sum(map(lambda s: vsr.classify_prompt_intent(s["prompt"])["recommended_regime"] == s["expected_regime"], samples))
    f9 = [f"f{i}.py" for i in range(9)]
    assert list(map(lambda p: vsr.build_meta_prompt_envelope(p)["rsi_profile"], ("Ottimizza latenza e refactoring parser", "Aggiorna documentazione SKILL.md"))) == ["refactor_rsi", "spec_rsi"]
    assert vsr.normalize_voice_stt_input("disworm openApi readOnly useState useEffect")["cleaned_prompt"] == "swarm openApi readOnly useState useEffect"
    assert (len(samples), mode_hits / len(samples) >= 0.90, regime_hits / len(samples) >= 0.90) == (20, True, True)
    assert (itc.select_execution_regime("esegui teamwork verticale", files=f9[:8])["recommended_regime"], itc.select_execution_regime("esegui teamwork verticale", files=f9)["recommended_regime"]) == ("R4", "R4")
    assert itc.select_execution_regime("esegui /swarm su 2 file", files=f9[:2])["recommended_regime"] == "R3"
    assert (rc._resolve_fallback_track({"recommended_mode": "mode_d", "bypassed": True}, "ciao"), rc._resolve_fallback_track({"recommended_mode": "mode_c", "bypassed": False}, "implementa modulo"), rc._attach_intent_track_metadata({"classified_track": "CONTROL"}, "audit")["rsi_profile"]) == ("CONTROL", "IMPROVEMENT", "code_rsi")
    assert (rc._should_skip_bypass_overwrite(repo / "no_l0.json", {"fsm_state": "BYPASSED", "bypass_reason": "READONLY_MODE_D_BYPASS"}), rc._should_skip_bypass_overwrite(repo / "no_l0.json", {"fsm_state": "AWAIT_CONFIRM"})) == (False, False)


def test_g2_fast_vsr_router_facade_wrappers(tmp_path: Path) -> None:
    """[C-027][C-029] Verify router_core public wrapper functions and *_impl facade delegations."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc, envelope_builder as eb, intent_track_classifier as itc, router_core as rc, stt_normalize as sn

    repo = _make_g2_repo(tmp_path, "vsr_facade")
    r = rc.VibeSprintRouter(workspace_root=repo)
    for got, exp in (
        (rc.resolve_domain_from_manifest("Audit sicurezza TAS", repo)["domain_id"], "DOM-04"),
        (isinstance(rc.resolve_intrinsic_vibe_protocols("esegui piano", "mode_b", repo), dict), True),
        (rc.classify_prompt_intent("spiega", workspace_root=repo)["recommended_mode"], "mode_d"),
        (rc.normalize_voice_stt_input("disworm", repo)["cleaned_prompt"], "swarm"),
        (rc.is_gate_exempt("ok", repo), True),
        (rc.build_meta_prompt_envelope("spiega", workspace_root=repo)["recommended_mode"], "mode_d"),
    ):
        assert got == exp
    for got, exp in (
        (rc.evaluate_meta_prompt_gate("spiega", workspace_root=repo)["bypassed"], True),
        (len(rc.format_meta_prompt_markdown(r.build_meta_prompt_envelope("implementa scripts/a.py"), repo)) > 10, True),
        (rc.validate_generated_prompt("Verifica file in sola lettura", repo)["passed"], True),
        (isinstance(rc.load_prewarmed_capsule(repo, compact=True), dict), True),
        ("<env_capsule>" in rc.format_compact_env_capsule(repo), True),
        ("<env_capsule>" in rc.generate_env_capsule(repo), True),
    ):
        assert got == exp
    for got, exp in (
        (arc.diff_changed_lines_impl(["a"], ["a", "b"]), 1),
        (arc.estimate_changed_loc_impl(r, changed_lines=7), 7),
        (arc.validate_generated_prompt_impl(r, "Verifica file in sola lettura", mode="auto")["passed"], True),
        (arc.compute_ast_risk_score_impl(r, "x = 1\n", "a.py")["mode_eligible"], True),
        (isinstance(arc.generate_inline_micro_spec_impl(r, "a.py", "fix", {"risk_score": 0, "ast_loc": 1}), str), True),
        (isinstance(arc.load_prewarmed_capsule_impl(r, compact=True), dict), True),
    ):
        assert got == exp
    for got, exp in (
        ("<env_capsule>" in arc.format_compact_env_capsule_impl(r), True),
        ("<env_capsule>" in arc.generate_env_capsule_impl(r), True),
        ("version" in sn.load_registry_manifest_impl(r), True),
        (eb.evaluate_meta_prompt_gate_impl(r, "spiega")["bypassed"], True),
        (eb.build_meta_prompt_envelope_impl(r, "spiega")["recommended_mode"], "mode_d"),
        (itc.classify_prompt_intent_impl(r, "spiega")["recommended_mode"], "mode_d"),
    ):
        assert got == exp
    assert sn.is_passive_state_handoff_impl(r, "") is False
    assert isinstance(sn.resolve_intrinsic_vibe_protocols_impl(r, "piano", "mode_b"), dict)
    assert sn.normalize_voice_stt_input_impl(r, "disworm")["cleaned_prompt"] == "swarm"
    assert sn.is_gate_exempt_impl(r, "ok") is True
    assert r.generate_env_capsule().startswith("<env_capsule>")
    assert "Brief ID:" in r.format_meta_prompt_markdown(rc.build_meta_prompt_envelope("implementa scripts/a.py", workspace_root=repo))
    assert "Brief" in sn.format_meta_prompt_markdown_impl(r, rc.build_meta_prompt_envelope("implementa scripts/a.py", workspace_root=repo))


def test_g2_fast_shell_tokenize_here_and_quotes() -> None:
    """[C-021][C-022][C-029] Verify shell_tokenize here-strings, quotes, balanced parens, and segment splitting."""
    from _internal.nk_hook_gate import shell_tokenize as st

    q_chars: List[str] = []
    toks_esc = st._tokenize_shell_tokens('echo "a\\"b`"c" \'it\'\'s\'')
    assert list(map(itemgetter(1), toks_esc)) == ["echo", 'a"b"c', "it's"]
    for fn, args, exp in (
        (st._step_quoted_tok_char, ('"a\\""', 1, 5, '"', q_chars), (2, '"')),
        (st._step_single_q, ("a''b", 1, 4), (3, True)),
        (st._apply_arg_depth, ("[", 0, 0, 0), (0, 1, 0)),
        (st._extract_balanced_parens, ("x", 5), None),
        (st._extract_cmd_c_quote_aware, ('& cmd /q /c "echo hi"',), "echo hi"),
        (st._clean_wrapped_inner, ("{dir}",), "dir"),
    ):
        assert fn(*args) == exp
    assert len(st._split_shell_segments("@'\nline;1|2\n'@ && echo ok")) == 2
    assert st._split_top_level_args("'a,b', [1, 2], {k: 1}, (3, 4)") == ["'a,b'", "[1, 2]", "{k: 1}", "(3, 4)"]
    assert st._split_top_level_args("a, (b, c), 'x\\',y'") == ["a", "(b, c)", "'x\\',y'"]
    assert list(map(lambda t: st._match_here_string_open(t, 0), ("@'x", "@'\nhi\n'@", '@"\nhi\n"@'))) == [None, (3, "'"), (3, '"')]
    assert list(map(lambda p: st._find_here_string_close(p[0], 0, p[1]), (("hi\n'@", "'"), ("no close", "'"), ('hi\n"@', '"')))) == [5, -1, 5]
    assert list(map(lambda t: st._consume_here_string_raw(t, 0, len(t)), ("x", "@'x", "@'\nhi\n'@"))) == [None, None, 8]
    assert (st._consume_single_shell_tok("@'\nhi\n'@", 0, 8)[1][1], st._consume_single_shell_tok("@'\nhi", 0, 5)) == ("hi\n", None)
    for fn, arg, exp in (
        (st._deobfuscate_ps_backticks, "@'\na`b\n'@", "@'\na`b\n'@"),
        (st._deobfuscate_ps_backticks, "'a`b'", "'a`b'"),
        (st._extract_leading_quoted, '"a\\"b" & echo', 'a\\"b'),
        (st._extract_leading_quoted, "'unclosed", ""),
        (st._extract_leading_quoted, "plain", ""),
        (st._clean_wrapped_inner, '\\"echo hi\\"', "echo hi"),
    ):
        assert fn(arg) == exp
    assert (st._has_unquoted_ps_backtick_obfuscation('echo "a`b"'), st._has_unquoted_ps_backtick_obfuscation("ec`ho hi")) == (False, True)


def test_g2_fast_shell_tokenize_unwrap_and_ps_env() -> None:
    """[C-021][C-022][C-029] Verify shell_tokenize subcommand unwrapping and safe PS env assignments."""
    from _internal.nk_hook_gate import shell_tokenize as st

    subs, exceeded = st._unwrap_shell_subcommands_ex('powershell -c "cmd /c \'echo 1\'"', max_depth=1)
    assert exceeded is True and len(subs) >= 1
    for cmd in (
        'powershell -Command "cmd /c \'echo x > scripts/z.py\'"',
        "env -i FOO=1 -- bash -c 'echo 1'",
        'env -u BAR -S "sh -c \'echo 2\'" arg1',
        'env --split-string="python -V"',
    ):
        assert len(st._unwrap_shell_subcommands(cmd)) >= 1
    for cmd in ('bash -o errexit -lc "echo 3"', 'sh -x --command "echo 5"', "& { echo 6 }", 'cmd /c "echo 7" extra'):
        assert len(st._unwrap_shell_subcommands(cmd)) >= 1
    for seg, exp in (
        ("$env:PYTHONUTF8 = '1'", True),
        ("$env:PYTHONUTF8 = '1'; rm -rf /", False),
        ("$env:PYTHONUTF8 = $(whoami)", False),
        ("$env:NK_MODEL_PROFILE = unquoted_safe_1", True),
        ("$env:ROGUE_VAR = '1'", False),
        ("$env:PYTHONUTF8 = ", False),
    ):
        assert st.is_safe_ps_env_assignment_seg(seg) is exp


def test_g2_fast_shell_parser_output_archive_and_redir() -> None:
    """[C-021][C-022][C-029] Verify shell_parser output flags, redirections, archive targets, and backticks."""
    from _internal.nk_hook_gate import shell_parser as sp

    for seg, exp in (
        ("sls -Pattern x a.py", []),
        ("rg -o pat a.py", []),
        ("rg -Path scripts/ -e x a.py", []),
        ("pytest -o log_file=scripts/a.log", ["scripts/a.log"]),
        ("pytest -o log_cli=true", []),
        ("pytest -o", []),
    ):
        assert sp._extract_output_flag_targets_segment(seg) == exp
    for seg, exp in (
        ("python -O a.py", []),
        ("curl -o scripts/out.txt https://x", ["scripts/out.txt"]),
        ("curl -o", ["__empty_redirect__"]),
        ("7z -o.staging/out", [".staging/out"]),
        ('py x.py --output=a.txt --out "b.txt" --output', ["a.txt", "b.txt", "__empty_redirect__"]),
    ):
        assert sp._extract_output_flag_targets_segment(seg) == exp
    for seg, exp in (
        ("echo 'a>b' \"c\\\">d\" `e > f", ["f"]),
        ("cmd --a>=1 -x>=2 > ", ["__empty_redirect__"]),
        ('echo "x" > "scripts/f \\"1\\".py" >= 1', ['scripts/f "1".py']),
        ('cmd "a\\"b `c" > "f\\"1.txt" 2>&1', ['f"1.txt']),
        ("a--=b a>=b", []),
        ("@'\nit's\n'@ > scripts/target.py", ["scripts/target.py"]),
    ):
        assert sp._extract_redirection_targets_single(seg) == exp
    assert all(map(lambda p: sp._extract_archive_targets_segment(p[0]) == p[1], (
        ("echo hello", []),
        ("rg unpack_archive( a.py", []),
        ('python -c "shutil.unpack_archive(\'a.zip\', \'scripts/out\')"', ["scripts/out"]),
        ('python -c "shutil.unpack_archive(\'a.zip\', extract_dir=\'.staging/out\')"', [".staging/out"]),
        ("tar -xf a.tar --directory=scripts/out", ["scripts/out"]),
        ("tar -xf a.tar -Cscripts", ["scripts"]),
        ("unzip a.zip -d.staging/u", [".staging/u"]),
        ("7z x a.zip -o .staging/out", [".staging/out"]),
        ("Expand-Archive a.zip scripts/dest", ["scripts/dest"]),
        ("tar -xf a.tar", ["."]),
        ("tar -xf 'unclosed", ["."]),
        ("unzip a.zip -d .staging/u", [".staging/u"]),
        ("tar -xf a.tar --directory .staging/t", [".staging/t"]),
        ("7z x a.zip -o.staging/7", [".staging/7"]),
        ("Expand-Archive a.zip -DestinationPath .staging/ea", [".staging/ea"]),
    )))
    assert sp._extract_redirection_targets("echo hi > scripts/a.py 2>&1 && cmd >> .staging/b.txt") == ["scripts/a.py", ".staging/b.txt"]
    assert list(map(sp._has_unquoted_ps_backtick_obfuscation, ("p`y`t`h`o`n -V", "echo 'a`b' \"c`d\""))) == [True, False]
    assert sp._deobfuscate_ps_backticks("p`y`t`h`o`n 'a`b'") == "python 'a`b'"
    assert sp._tokenize_shell_tokens("echo 'unclosed") is None
    assert sp._split_shell_segments("echo 1 2>&1 | findstr 1; dir && echo ok || echo err") == ["echo 1 2>&1", "findstr 1", "dir", "echo ok", "echo err"]
    assert sp._seg_is_pytest_invocation(["python", "scripts/platform_runner.py", "--pytest-isolated"], 0, "python") is True


def test_g2_fast_shell_parser_token_and_index_helpers(tmp_path: Path) -> None:
    """[C-021][C-022][C-029] Verify shell_parser path token heuristics and python/pwsh/cmd script indices."""
    from _internal.nk_hook_gate import shell_parser as sp, target_classifier as tc, write_gate as wg

    repo = _make_g2_repo(tmp_path, "repo_sp_tok")

    for tok, exp in (("hello world", False), ("C:/My Dir/a.py", True), ("pytest.ini", True), ("foo.py", True), ("abc", False)):
        assert sp._looks_like_path_token(tok) is exp
    for toks, s_i, n, exp in ((["powershell", "-File", "a.ps1"], 1, 3, 2), (["pwsh", "-Enc", "QQ=="], 1, 3, None), (["pwsh", "-NoProfile", "a.ps1"], 1, 3, 2), (["pwsh", "-Command"], 1, 2, None)):
        assert sp._find_ps_script_idx(toks, s_i, n) == exp
    for toks, exp in ((["python", "-W", "ignore", "-m", "json.tool"], ("json.tool", 5)), (["python", "-Bm", "pytest"], ("pytest", 3)), (["python", "-W", "ignore", "-mpytest"], ("pytest", 4)), (["python", "-B", "run.py"], None)):
        assert sp._extract_python_m_target(toks, 0) == exp
    assert sp._find_cmd_script_idx(["cmd", "/c", "a.bat"], 2, 3) == 2
    assert sp._find_py_script_idx(["python", "-m", "pytest"], 1, 3) is None
    assert sp._find_py_script_idx(["python", "-W", "ignore", "a.py"], 1, 4) == 3
    assert sp._find_invoked_script_index(["pwsh", "a.ps1"], 0, "pwsh") == 1
    assert sp._find_invoked_script_index(["cmd", "/c", "a.bat"], 0, "cmd") == 2
    assert sp._is_python_m_targeting_protected(["python", "-m", "scripts.win32_2pc_engine"], 0, WORKSPACE_ROOT) is True
    assert sp._is_python_m_targeting_protected(["python", "-m", "pytest", ".staging/test_a.py"], 0, WORKSPACE_ROOT) is False
    assert sp._is_python_m_targeting_protected(["python", "-m", "json.tool", "scripts/a.py"], 0, WORKSPACE_ROOT) is True
    assert all((tc._classify_protected_target("", "@'\nit's\n'@ | python -B -", repo)["decision"] == "deny", wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "@'\nit's\n'@ > scripts/target.py"}}, project_root=repo)["decision"] == "deny", sp._extract_redirection_targets_single("> out.txt") == ["out.txt"], sp._extract_redirection_targets_single("cmd 'a''>b' > ok.txt") == ["ok.txt"], sp._extract_redirection_targets_single("a->b a=>c > f.txt") == ["f.txt"], sp._extract_redirection_targets_single("echo 'a>'") == [], sp._extract_redirection_targets_single("->out") == [], sp._extract_redirection_targets_single("> out-") == ["out-"]))


def test_g2_fast_shell_parser_temp_and_protected_scripts(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-021][C-022][C-029] Verify shell_parser temp/scratch scripts and protected target rules."""
    from _internal.nk_hook_gate import shell_parser as sp

    del isolated_nk_env
    repo, tdir = _make_g2_repo(tmp_path, "repo_sp"), Path(os.environ["TEMP"])
    ps1_bad, ps1_ok, big_ps1 = tdir / "bad.ps1", tdir / "ok.ps1", tdir / "big_sp.ps1"
    ps1_bad.write_text("powershell -EncodedCommand ZQBjAGgAbwA=\n", encoding="utf-8")
    ps1_ok.write_text("Get-Content scripts/a.py\n", encoding="utf-8")
    big_ps1.write_bytes(b"a" * 525_000)
    bad_py, scratch_py = repo / "scratch" / "scripts" / "ok.py", repo / "scratch" / "benign.py"
    scratch_py.parent.mkdir(parents=True)
    scratch_py.write_text("x = 1 + 1\n", encoding="utf-8")
    for arg, exp in (("--out=scripts/a.py", True), ("NK Proget/Online/a.py", True), ("NK Proget/Locale/App/.staging/a.py", False), ("", False), ("--path=scripts/a.py", True), ("--flag", False)):
        assert sp._arg_targets_protected_outside_staging(arg, repo) is exp
    assert sp._arg_targets_protected_outside_staging("PATCH_NOTES.md", repo) is True
    for cmd, exp in ((f'python "{tdir / "run.py"}" scripts/a.py', True), ("", False), ("& python -m http.server", True), ("echo x && echo y", False)):
        assert sp._has_unstaged_temp_script_targeting_protected(cmd, repo) is exp
    for fn, args, exp in (
        (sp._inspect_temp_shell_script_content, (str(ps1_bad), repo), True),
        (sp._inspect_temp_shell_script_content, (str(ps1_ok), repo), False),
        (sp._inspect_temp_shell_script_content, (str(big_ps1), repo), True),
        (sp._inspect_temp_shell_script_content, (".staging/x.ps1", repo), False),
        (sp._is_abs_temp_dir_path, (str(tdir / "run.py"),), True),
        (sp._is_abs_temp_dir_path, ("relative/a.py",), False),
    ):
        assert fn(*args) is exp
    for tok, exp in (("%TEMP%\\run.py", True), (".staging/run.py", False), ("", False)):
        assert sp._is_temp_or_scratch_script_token(tok) is exp
    assert sp._is_online_or_unstaged_external_arg("NK Proget/Online/a.py", "nk proget/online/a.py", repo) is True
    assert sp._is_online_or_unstaged_external_arg(".staging/a.py", ".staging/a.py", repo) is False
    assert (sp._is_safe_rel_script_dir("./scratch/a.py"), sp._is_safe_rel_script_dir("scripts/scratch/a.py")) == (True, False)
    assert sp._is_temp_script_body_unsafe("python", str(bad_py), str(bad_py).replace("\\", "/").lower(), repo, lambda *_a, **_k: None) is True
    assert sp._seg_has_unstaged_temp_script(f'"{repo / "scripts" / "python.exe"}" "{scratch_py}"', repo, lambda *_a, **_k: None) is False



def test_g2_fast_swd_ro_search_masking_and_git() -> None:
    """[C-021][C-022][C-024] Verify shell_write_detector RO search pattern masking, git steppers, and segment checks."""
    from _internal.nk_hook_gate import shell_write_detector as swd

    for cmd_s in ('rg "scripts/a.py" NK_Hub/', 'findstr /c:"scripts/a.py" foo.py', 'findstr /c "secret" /g list.txt a.py', 'findstr /g:list.txt /i /n pat a.py', 'rg --regexp="NK_SECRET" scripts/', 'Select-String -Pattern "scripts/x" -Path a.py'):
        assert "__SAFE_SEARCH_PAT__" in swd._strip_readonly_search_patterns(cmd_s)
    for cmd_s in ("git show -Gpat", "git grep -e 'pat' -- a.py", "git grep -ePat -- a.py", "git grep pat -- a.py", 'git log -S "secret" -- a.py', 'git log --grep="sec" -- a.py'):
        assert "__SAFE_SEARCH_PAT__" in swd._strip_readonly_search_patterns(cmd_s)
    for cmd_s in ('cmd /c "rg secret a.py"', 'powershell -NoProfile -Command "rg secret a.py"', "rg -- pat a.py", "rg pat a.py | Select-Object Line", "git log -S secret -- a.py", "git log --grep=secret -- a.py"):
        assert "__SAFE_SEARCH_PAT__" in swd._strip_readonly_search_patterns(cmd_s)
    for cmd_s, should_hit in (("", False), ("rg `whoami` scripts/", False), ('rg "foo" scripts/ > scripts/out.txt', False), ("git --upload-pack=evil log", False), ("git status", False), ("git -c core.fsmonitor=evil status", False)):
        assert ("__SAFE_SEARCH_PAT__" in swd._strip_readonly_search_patterns(cmd_s)) is should_hit
    assert "__SAFE_SEARCH_PAT__" not in swd._strip_readonly_search_patterns('powershell -NoProfile -Command "rg a a.py; echo b"')
    assert swd._strip_readonly_search_patterns("findstr /c:secret target.py") == 'findstr /c:"__SAFE_SEARCH_PAT__" target.py'
    assert (swd._strip_readonly_search_patterns("rg a | unknown_write > out"), swd._strip_readonly_search_patterns("echo a | cat")) == ("rg a | unknown_write > out", "echo a | cat")
    assert list(map(swd._is_pure_ro_search_segment, ("", "$var foo", "rg --pre=evil pat a.py", "python x.py", "rg a > out.txt"))) == [False] * 5
    assert swd._scan_safe_ro_meta("rg -e 'ok' scripts/ | Select-String x", allow_pipe=True) is True
    assert (swd._step_git_log_diff_show(0, 2, "-s", "-S", set(), {}), swd._step_git_log_diff_show(0, 1, "--grep=x", "--grep=x", set(), {}), swd._step_git_grep(0, 2, "-e", "-e", [False, False], set(), {}), swd._step_git_grep(0, 1, "pat", "pat", [False, False], set(), {}), swd._step_git_grep(0, 1, "-i", "-i", [False, False], set(), {})) == (2, 1, 2, 1, 1)


def test_g2_fast_swd_gov_baseline_and_writes() -> None:
    """[C-021][C-022][C-024] Verify shell_write_detector governance overrides, baseline flags, and write sinks."""
    from _internal.nk_hook_gate import shell_write_detector as swd

    dummy = Path("C:/nk_dummy_swd")
    assert [swd._ps_mutating_var_target_in_seg(x) for x in ("& Set-Content $target x", "Remove-Item $env:MY_VAR", "Set-Content $env:TEMP/x.txt x", "Get-Content $target")] == [True, True, False, False]
    assert [swd._has_inline_governance_env_tampering(x) for x in ("os.putenv('NK_LANE_ID','x')", "set NK_HOLDOUT_DIR=x", "setx FOO bar", 'rg "NK_ALLOW_GOVERNANCE_OVERRIDE" scripts/')] == [True, True, True, False]
    for cmd, scr, exp in (
        ("python scripts/quality_baseline_manager.py --check-only --lane-id=l1", "scripts/quality_baseline_manager.py", True),
        ("python scripts/quality_baseline_manager.py --json", "scripts/quality_baseline_manager.py", False),
        ("python scripts/a.py", "scripts/a.py", True),
        ("python scripts/quality_baseline_manager.py --unclosed '", "scripts/quality_baseline_manager.py", False),
        ("python scripts/quality_baseline_manager.py --bad-flag", "scripts/quality_baseline_manager.py", False),
        ("python scripts/quality_baseline_manager.py reset", "scripts/quality_baseline_manager.py", False),
    ):
        assert swd._is_readonly_quality_baseline_cmd(cmd, scr) is exp
    assert swd._is_readonly_quality_baseline_cmd("python scripts/quality_baseline_manager.py --lane-id l1 --check-only", "scripts/quality_baseline_manager.py") is True
    assert swd._is_readonly_quality_baseline_cmd("python scripts/other.py", "scripts/quality_baseline_manager.py") is False
    for cmd in (f"python scripts/win32_2pc_engine.py {_ALLOW_GOV_FLAG}", "echo a; rm -rf /", "python scripts/other.py", "echo hi"):
        assert swd._is_authorized_governance_override_cmd(cmd, dummy) is False
    assert swd._has_non_redirection_write_indicator("Remove-Item foo.py") is True
    assert swd._has_cmd_write_indicator("tar -xf a.tar -C scripts", dummy) is True
    assert swd._has_cmd_write_indicator("rg foo scripts/", dummy) is False
    assert swd._is_authorized_script_invocation("echo a | cat", dummy) is False
    assert swd._stage_has_write_sink("Set-Content a.py x", "set-content") is True
    assert swd._is_allowed_script_parent("scratch/a.py", dummy) is False
    assert swd._extract_cli_flag_value([("--lane-id=l1", "--lane-id=l1", False)], "--lane-id") == "l1"
    assert swd._extract_cli_flag_value([("--root", "--root", False), ("repo", "repo", False)], "--root") == "repo"
    assert swd._has_valid_reason_and_token(None) is None


def test_g2_fast_sr_quotes_open_pipes_and_prompts() -> None:
    """[C-021][C-022][C-024] Verify shell_redaction quote scanners, open modes, pipes, and prompt masking."""
    from _internal.nk_hook_gate import shell_redaction as sr

    for cmd, exp in (('echo "a\\"b" \'c\'\'d\'', True), ("echo $(id)", False), ("$(rm)", False), ("'unclosed", False), ('echo "a', False)):
        assert sr._scan_quotes_clean(cmd, True) is exp
    for expr, exp in (("os.open('f', os.O_WRONLY)", True), ("os.open('f', 0)", False), ("os.open('f', 2)", True), ("open('f').write('x')", True), ("open('f', mode='w')", True), ("open('f', mode='r')", False)):
        assert sr._has_non_readonly_open(expr) is exp
    for expr, exp in (("p.open('w')", True), ("p.open('r')", False), ("open('unbalanced'", True), ("os.open('f', os.O_RDONLY)", False), ("codecs.open('f', 'w')", True), ("open('f', 'rb')", False)):
        assert sr._has_non_readonly_open(expr) is exp
    assert list(map(sr._has_non_readonly_open, ("open('a'", "open('a').write('x')", "obj.open('a', 'w')"))) == [True, True, True]
    assert (sr._step_in_quote("'a''b'", 2, 6, "'", True), list(map(lambda idx: sr._step_sq_quote("'a''b'", idx, []), (1, 2)))) == ((4, "'"), [(2, "'"), (4, "'")])
    for s, idx, esc, dq, exp in (('"a\\"b"', 2, True, True, (4, '"', True)), ('"a`b"', 2, False, True, (2, '"', False)), ('"$(x)"', 1, True, True, (1, '"', False)), ('"a"b', 2, True, True, (3, '', True))):
        assert sr._step_dq_quote(s, idx, esc, dq, []) == exp
    assert list(map(lambda args: sr._is_safe_unquoted_ro_ch(*args), (("a;b", 1, ";", True), ("a||b", 1, "|", True), ("$(x)", 0, "$", True)))) == [False, False, False]
    assert list(map(sr._scan_safe_ro_meta, ("echo 'a'\necho b", 'echo "$(x)"'))) == [False, False]
    assert list(map(sr._has_balanced_path_mutation, ("Path('a/b').write_text('x')", "Path('a/b').read_text()", "Path('a'.join('x'", "no_call", "Path('a/b').mkdir()", "p.read_bytes()"))) == [True, False, True, False, True, False]
    assert list(map(sr._split_unquoted_single_pipes, ("a 'b|c' | d", "echo a; echo b", "echo 'a|b' | cat", "echo a | "))) == [["a 'b|c'", "d"], None, ["echo 'a|b'", "cat"], None]
    assert list(map(lambda x: sr._is_dq_unsafe_sub(x, 0, x[0]), ("$(x)", "${x}", "$a", "x("))) == [True, True, False, False]
    assert "__SAFE_PROMPT__" in sr._mask_balanced_prompt_payloads("python scripts/v.py --prompt='it''s ok' --flag=1", "python scripts/v.py --prompt='it''s ok' --flag=1")
    assert list(map(lambda p: sr._mask_balanced_prompt_payloads(p[0], p[1]), (("python scripts/v.py -e $bad", "x"), ('python scripts/v.py --prompt "unclosed', 'python scripts/v.py --prompt "unclosed'), ('python scripts/v.py --prompt="a\\"b"', 'python scripts/v.py --prompt="a\\"b"')))) == ["x", 'python scripts/v.py --prompt "unclosed', 'python scripts/v.py --prompt="a\\"b"']
    assert list(map(lambda p: sr._redact_safe_si_literals(p[0], p[1]) != p[1], (('python scripts/v.py --prompt "si"', 'python scripts/v.py --prompt "si"'), ("", "x"), ("python -e a", "python -e a"), ("python ../a.py --prompt 'si'", "python ../a.py --prompt 'si'")))) == [True, False, False, False]


def test_g2_fast_sr_ast_symtab_and_temp_calls() -> None:
    """[C-021][C-022][C-024] Verify shell_redaction AST symtab, literal resolution, depth guards, and os temp calls."""
    from _internal.nk_hook_gate import shell_redaction as sr

    t1 = ast.parse('base = "scripts"\np = Path(base, "a.py")\nq = f"{base}/b.py"\nr = "a.py" if cond else "b.py"\narr = ("x.py", "y.py")\nt = arr[0]\nu = os.path.join("scripts", "c.py")\nfor d in ("d1", "d2"):\n    v = Path(d)\n')
    s1 = sr.build_ast_symtab(t1)
    t2 = ast.parse("a, b = 'scripts', 'x.py'\nenv_t = os.environ['TEMP']\nenv_o = os.environ['OTHER']\np = Path('scripts') / 'C:/abs'\ne2 = os.getenv('TMP')\n")
    for idx, exp in ((1, ["scripts/a.py"]), (2, ["scripts/b.py"]), (3, ["a.py", "b.py"]), (5, ["x.py", "y.py"]), (6, ["scripts/c.py"])):
        assert sr.resolve_ast_literals(t1.body[idx].value, s1) == exp
    for expr, sym_d, dep, exp in (
        ("x", {}, 6, []),
        ("f'a{x}'", {}, 0, []),
        ("'a' if c else 'b'", {}, 0, ["a", "b"]),
        ("arr[0]", {"arr": [ast.parse("('a', 'b')", mode="eval").body]}, 0, ["a", "b"]),
        ("arr[0]", {}, 0, []),
    ):
        assert sr.resolve_ast_literals(ast.parse(expr, mode="eval").body, sym_d, depth=dep) == exp
    for expr, exp in (("os.getenv('TEMP')", True), ("os.environ.get('TMP')", True), ("os.getenv('HOME')", False)):
        assert sr._is_safe_os_temp_call(ast.parse(expr, mode="eval").body) is exp
    assert ("scripts" in sr.collect_resolved_ast_hints(t1.body[1].value, s1), sr.has_unsafe_dynamic_ast(t1.body[5].value, s1)) == (True, True)
    assert (sr._is_safe_os_temp_subscript(t2.body[1].value), sr._is_safe_os_temp_subscript(t2.body[2].value), sr._is_safe_os_temp_call(t2.body[4].value)) == (True, False, True)
    assert sorted(sr.build_ast_symtab(ast.parse("for x, y in [(1, 2)]: pass\nz: int = 1\nif (w := 2): pass")).keys()) == ["w", "x", "y", "z"]
    assert (sr.collect_resolved_ast_hints(ast.parse("x", mode="eval").body, {}, depth=6), sr.has_unsafe_dynamic_ast(ast.parse("x", mode="eval").body, {}, depth=6)) == ([], False)
    assert (sr._is_unsafe_ast_subnode(ast.parse("os.environ['TEMP']", mode="eval").body), sr._is_unsafe_ast_subnode(ast.parse("evil()", mode="eval").body), sr._combine_ast_str_pairs(["C:/a"], ["/b"], True)) == (False, True, ["/b"])


def test_g2_fast_aag_aliases_and_path_receivers() -> None:
    """[C-021][C-022][C-025] Verify ast_alias_guard aliases, str/path receivers, and mutation symtab binding."""
    from _internal.nk_hook_gate import ast_alias_guard as aag, ast_inline_guard as aig

    t_alias = ast.parse("import nt as n, io as i\nfrom shutil import copy2 as c2\nfrom builtins import open as bo\nfrom nt import environ as ne\nfn = i.FileIO\nfn('x', 'w')")
    os_al, _, os_mut, _ = aag.collect_ast_import_aliases(t_alias)
    io_al2, open_al2, env_al2 = aag.collect_ast_extra_aliases(t_alias)
    sym2 = aig.build_ast_symtab(t_alias)
    t_path = ast.parse("p = Path('scripts/a.py')\np.replace('a', 'b')\n")
    assert ({"nt", "n"}.issubset(os_al), "c2" in os_mut, "bo" in open_al2, "ne" in env_al2, aag.symtab_binds_open_fn(t_alias.body[-1].value, sym2, io_al2, open_al2)) == (True, True, True, True, True)
    assert list(map(lambda item: aag.is_benign_str_replace_call(*item), ((t_path.body[1].value, "p", "replace", {"p": [t_path.body[0].value]}, {"os"}, {"shutil"}, {"path"}), (ast.parse("Path('a').replace('x', 'y')", mode="eval").body, "Path", "replace", {}, {"os"}, {"shutil"}, {"path"}), (ast.parse("s.replace('a', 'b', kw=1)", mode="eval").body, "s", "replace", {}, {"os"}, {"shutil"}, {"path"})))) == [False, False, False]
    assert aag._call_fn_lower(ast.parse("f()", mode="eval").body) == "f"
    for expr, exp in (("p.as_posix()", True), ("p.name", True), ("f'{x}'", True), ("str(x)", True), ("123", False)):
        assert aag._is_known_str_expr(ast.parse(expr, mode="eval").body) is exp
    for expr, exp in (("Path('a') / 'b'", True), ("p.with_name('b')", True), ("123", False), ("open('a')", False)):
        assert aag._is_path_like_receiver(ast.parse(expr, mode="eval").body, {}, {"path"}, set()) is exp
    assert list(map(lambda al: aag._expr_references_alias(ast.parse("os.path", mode="eval").body, {}, {al}, set()), ("os", "other"))) == [True, False]
    assert list(map(lambda item: aag.symtab_binds_mut_fn(*item), (("fn", {"fn": [ast.parse("shutil.copy", mode="eval").body]}, {"os"}, {"shutil"}, ("unlink",), ("copy",), set()), ("fn", {"fn": [ast.parse("os.unlink", mode="eval").body]}, {"os"}, {"shutil"}, ("unlink",), ("copy",), set()), ("miss", {"miss": []}, {"os"}, {"shutil"}, ("unlink",), ("copy",), set())))) == [True, True, False]
    assert len(aag.resolve_call_mutation_targets_v4(ast.parse("os.open('a', 1)", mode="eval").body, "os", "open", {}, ["os"], ["shutil"], [], ["path"], ["unlink"], ["copy"], lambda n, *_a: list(n.args), lambda n, _m: [n])) == 2


def test_g2_fast_aag_archive_dunder_and_net_sinks() -> None:
    """[C-021][C-022][C-025] Verify ast_alias_guard archive sinks, dunder escapes, and D11/net sinks."""
    from _internal.nk_hook_gate import ast_alias_guard as aag, ast_inline_guard as aig

    t_arc = ast.parse("from os import popen as op\nfrom logging.handlers import RotatingFileHandler as RFH\nimport zipfile as zf\nimport sqlite3 as sq\nwith zf.ZipFile('scripts/a.zip', 'w') as z:\n    z.writestr('x', '1')\nz2 = zf.ZipFile(mode='w')\nRFH('scripts/app.log')\nsq.connect('scripts/d.db')")
    sctx, deny_fn = aag.collect_sink_aliases(t_arc), (lambda _t: {"decision": "deny"})
    wsym = aag.build_with_symtab(t_arc, {})
    empty_sinks = {"dyn_exec": set(), "builtins": set(), "os_popen": set(), "sub_fns": set(), "sub_mods": set(), "implib_fns": set(), "implib_mods": set(), "os_startfile": set(), "ctypes_mods": set(), "ctypes_fns": set(), "runpy_fns": set(), "runpy_mods": set(), "d11_fns": set(), "d11_mods": set(), "d11_tok_mods": set(), "net_fns": set(), "net_mods": set(), "log_clss": set(), "log_mods": set()}
    assert aag._is_environ_expr(ast.parse("os.environ", mode="eval").body, {"os"}, {"environ"}, {}, set()) is True
    assert list(map(lambda e: aag._is_gov_env_call(ast.parse(e, mode="eval").body, {"os"}, {"environ"}, {}, aig.resolve_ast_literals), ("os.environ.clear()", "os.environ.update(NK_TEST='1')"))) == [True, True]
    assert ("op" in sctx["os_popen"], "rfh" in sctx["log_clss"], "sq" in aag.collect_sqlite_aliases(t_arc)[0]) == (True, True, True)
    assert list(map(lambda item: aag.is_archive_ctor_call(*item), ((t_arc.body[4].items[0].context_expr, wsym, sctx), (ast.parse("ZipFile('a.zip', 'r')", mode="eval").body, {}, aag.collect_sink_aliases(ast.parse("import zipfile\n")))))) == [True, False]
    assert list(map(lambda item: aag._check_archive_sink_call(*item), ((t_arc.body[5].value, "zipfile", "ZipFile", wsym, sctx, deny_fn), (t_arc.body[4].body[0].value, "writestr", "writestr", wsym, sctx, deny_fn), (ast.parse("ZipFile(mode='w')", mode="eval").body, "zipfile", "ZipFile", {}, aag.collect_sink_aliases(ast.parse("from zipfile import ZipFile\n")), lambda _t: None), (ast.parse("z.extractall()", mode="eval").body, "extractall", "extractall", {}, aag.collect_sink_aliases(ast.parse("import zipfile\n")), lambda _t: {"d": 1}))))[3] == {"d": 1}
    assert (aag.expand_temp_env_vars("%TEMP%/x.txt").endswith("/x.txt"), aag._is_gov_key_str("NK_MODEL_PROFILE"), aag._is_tar_readonly_mode("r:gz")) == (True, False, True)
    assert list(map(lambda expr: aag.check_dunder_escape_attr(ast.parse(expr, mode="eval").body) is not None, ("x.__subclasses__", "x.foo", "o.__globals__"))) == [True, False, True]
    assert (aag._check_reflective_getattr_sink(ast.parse("getattr(o, 'eval')").body[0].value, "getattr") or {}).get("decision") == "deny"
    for res_sk in (
        aag._check_d11_and_net_sinks(ast.parse("requests.get('http://x')", mode="eval").body, "get", {}, {**empty_sinks, "net_mods": {"requests"}}),
        aag._check_d11_and_net_sinks(ast.parse("linecache.getline('a.py', 1)", mode="eval").body, "getline", {"linecache"}, {**empty_sinks, "d11_mods": {"linecache"}}),
        aag._check_extended_exec_sinks(ast.parse("os.startfile('a')", mode="eval").body, "os", "startfile", {}, {"os"}, empty_sinks),
        aag._check_extended_exec_sinks(ast.parse("runpy.run_path('a.py')", mode="eval").body, "runpy", "run_path", {}, {"os"}, {**empty_sinks, "runpy_mods": {"runpy"}}),
        aag.check_dangerous_sink_call(ast.parse("FileHandler()", mode="eval").body, "FileHandler", "", {}, ["os"], {**empty_sinks, "log_clss": {"filehandler"}}, lambda _t: None),
    ):
        assert res_sk["reason_code"] == "DANGEROUS_PYTHON_SINK"


def test_g2_fast_aig_inline_deny_sources(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-021][C-022][C-025] Verify ast_inline_guard denies relative imports, aliased/net/D11 sinks, and gov env overrides."""
    from _internal.nk_hook_gate import ast_inline_guard as aig

    del isolated_nk_env
    repo = _make_g2_repo(tmp_path, "aig_deny_1")
    for src in (
        'from . import rel_mod\nopen("scripts/a.py", "w")',
        'from other_pkg import gettempdir\nopen(gettempdir() + "/x.py", "w")',
        'from os import replace as r\nfn = r\nfn("scripts/a.py", "scripts/b.py")',
        'import nt\nnt.replace("scripts/a.py", "scripts/b.py")',
        'import io\nfn = io.FileIO\nfn("scripts/a.py", "w")',
        "from pathlib import Path\np = Path('nk_tracking/governance_lock.json')\nop = p.open\nop()",
    ):
        assert aig.inspect_python_source_mutations(src, repo)["decision"] == "deny"
    for src in ("__import__('os').system('dir')", "import importlib\nimportlib.import_module('os')", "import importlib.util as iu\niu.spec_from_file_location('m', 'a.py')", "from pathlib import Path\nPath('scripts/a.py').replace('b.py')", "open('scripts/pkg/a.py', 'w')", "import shutil\nshutil.rmtree('scripts')"):
        assert aig.inspect_python_source_mutations(src, repo)["decision"] == "deny"
    for src in ("import os\nos.environ['NK_ALLOW_GOVERNANCE_OVERRIDE'] = '1'", "import os\nos.environ['NK_' + 'ALLOW_GOVERNANCE_OVERRIDE'] = '1'", "import os\nos.environ.update({'NK_HOLDOUT_DIR': '/tmp/x'})", "import os\nos.putenv('NK_LANE_ID', 'bypass')", 'from os import environ as e\ne["NK_ALLOW_GOVERNANCE_OVERRIDE"] = "1"', "import os\nos.environ['NK_GOVERNANCE_HMAC_KEY_PATH']='x'"):
        assert aig.inspect_python_source_mutations(src, repo)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    assert all(map(lambda s: aig.inspect_python_source_mutations(s, repo)["decision"] == "deny", (
        "def bad(:\n", 'from pathlib import Path\nPath.replace(".staging/a.py", "scripts/b.py")', 'tmp_path = Path("scripts") / dyn_name\ntmp_path.write_text("x")',
        "import _internal", "import linecache\nlinecache.getline('a.py', 1)", "import mmap\nmmap.mmap(-1, 16)",
        "eval('1+1')", "exec('x=1')", "import subprocess\nsubprocess.run(['dir'])",
        "import zipfile\nzipfile.ZipFile('scripts/e.zip', 'w')", "import sqlite3\nsqlite3.connect('scripts/db.sqlite')", "from pathlib import Path\np = Path('scripts/a.py')\np.open('w')",
        "from pathlib import Path\nPath('scripts/a.py').open('w')", "import os\ns = os.getenv('SECRET')\nopen(s, 'r')", "open('scripts/' + dyn_var, 'r')",
        "from pathlib import Path\np = Path('scripts/a.py')\nw = p.write_text\nw('evil')", "from pathlib import Path\np = Path('scripts/a.py')\no = p.open\no('w')", "import shutil\nshutil.copytree('.staging/d', 'scripts/d')",
        "import shutil\nshutil.unpack_archive('a.zip', extract_dir='scripts/out')", "import os\nos.makedirs('scripts/new_d')",
        "from pathlib import Path\np = Path('nk_tracking/oracle_holdout')\nr = p.read_text\nr()", "from pathlib import Path\nPath('nk_tracking/oracle_holdout').read_bytes()", "with open('.gemini/settings.json') as f:\n    f.read()",
        "import os\nos.popen('dir')", "import os\nos.startfile('a')", "import ctypes\nctypes.CDLL('kernel32')", "import runpy\nrunpy.run_path('a.py')", "import urllib.request\nurllib.request.urlopen('http://x')",
    )))
    assert aig.inspect_python_source_mutations("from os import environ as e\ne['NK_LANE_ID']='x'", repo)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"


def test_g2_fast_aig_ok_file_ast_and_hints(tmp_path: Path) -> None:
    """[C-021][C-022][C-025] Verify ast_inline_guard safe Python snippets, script size limits, and sensitive hints."""
    from _internal.nk_hook_gate import ast_inline_guard as aig

    repo, dummy = _make_g2_repo(tmp_path, "repo_aig"), Path("C:/nk_dummy_r3")
    big_u, small_u, big_s = tmp_path / "big_u.py", tmp_path / "small_u.py", repo / ".staging" / "big_s.py"
    big_u.write_bytes(b"\n" * 524_290)
    big_s.write_bytes(b"\n" * 524_290)
    small_u.write_text("X = 1\n", encoding="utf-8")
    for src in ("from pathlib import Path\np = Path('scripts/a.py')\na = p.as_posix().replace('/', '_')\n", "from pathlib import Path\nPath('.staging/ok.py').write_text('OK=1')\n", "with open('scripts/pkg/a.py', 'r', encoding='utf-8') as f:\n    data = f.read()\n", "import os\nos.environ['MY_APP_FLAG'] = '1'\n", 'import tempfile\nopen(tempfile.gettempdir() + "/ok.txt", "w")', "from pathlib import Path\np = Path('scripts/a.py')\np.open('r')"):
        assert aig.inspect_python_source_mutations(src, repo) is None
    for src in ("import os\nopen(os.path.join('scripts', 'a.py'), 'r')", 'from os import replace as r\nfrom builtins import open as bo\nr(".staging/a.py", ".staging/b.py")\nbo("scripts/a.py", "rb")', 'from tempfile import gettempdir\nopen(gettempdir() + "/ok.txt", "w")'):
        assert aig.inspect_python_source_mutations(src, repo) is None
    for path_arg, exp in ((str(big_u), "SCRIPT_AST_SIZE_LIMIT_EXCEEDED"), (str(tmp_path), "SCRIPT_AST_UNREADABLE")):
        assert aig.inspect_script_file_ast(path_arg, repo)["reason_code"] == exp
    assert aig.inspect_python_script_file(str(big_u), repo)["reason_code"] == "SCRIPT_AST_SIZE_LIMIT_EXCEEDED"
    assert (aig.inspect_script_file_ast(str(small_u), repo), aig.inspect_script_file_ast(str(big_s), repo), aig.inspect_script_file_ast("   ", repo)) == (None, None, None)
    assert aig._read_script_source_guarded(repo / "missing.py", False) == (None, None)
    assert aig._norm_py_verb("C:\\Py\\python3w.exe") == "python3w"
    assert aig.extract_python_inline_c_payloads([("&", "&", False), ("py", "py", False), ("-W", "-W", False), ("ignore", "ignore", False), ("-c", "-c", False), ("x=1", "x=1", False)])[0] == ["x=1"]
    assert aig._deny_ast_lits_lane_if_needed([".staging/lanes/l1/a.py"], repo, "cid_1")["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert aig._deny_dynamic_hint_rule(["nk proget/online/a.py"], "nk proget online")["reason_code"] == "NK_PROGET_ONLINE_READONLY"
    assert aig._deny_dynamic_hint_rule(["%localappdata%/nk_hub/x"], "%localappdata%/nk_hub/x")["decision"] == "deny"
    for hints, exp in ((["localappdata/nk_hub/x"], True), ([".gemini/settings.json"], True), (["oracle_holdout/x"], True), (["scripts/ok.py"], False)):
        assert aig._joined_hints_sensitive(hints, repo) is exp
    assert aig._is_non_staged_target_allowed(dummy / "NK Proget" / "Locale" / "A" / "x.py", "NK Proget/Locale/A/x.py", dummy) is False


def test_g2_fast_aig_open_modes_and_env_ast(tmp_path: Path) -> None:
    """[C-021][C-022][C-025] Verify ast_inline_guard open modes, restricted modules, and os.environ AST."""
    from _internal.nk_hook_gate import ast_inline_guard as aig

    assert (aig._is_readonly_mode_str("rb"), aig._is_anchored_staging_hint(".staging/a.py"), aig._is_blocked_appdata_or_locale(tmp_path / "AppData" / "Local" / "nk_hub" / "state.json", "%LOCALAPPDATA%/nk_hub/state.json")) == (True, True, True)
    assert list(map(aig._is_write_only_open_mode, ("w", "r+", None, "r"))) == [True, False, False, False]
    assert (aig._has_protected_non_staged_hint([".staging/scripts/ok.py"]), aig._has_real_staging_or_tempfile_expr(ast.parse("tempfile.gettempdir() + '/a.txt'", mode="eval").body, None, None, set())) == (False, True)
    assert list(map(lambda e: aig._literal_str_from_node(ast.parse(e, mode="eval").body), ("b'abc'", "'abc'", "'a' + 'b'", "123"))) == [None, "abc", None, None]
    for fn, expr, exp in ((aig._is_os_environ_subscript, "os.environ['TEMP']", True), (aig._is_os_environ_subscript, "os.environ['PATH']", False), (aig._is_os_environ_subscript, "other['TEMP']", False), (aig._is_os_environ_subscript, "x[0]", False), (aig._is_os_getenv_or_environ_get, "os.getenv('TMP')", True), (aig._is_os_getenv_or_environ_get, "os.environ.get('TEMP')", True)):
        assert fn(ast.parse(expr, mode="eval").body) is exp
    assert aig._is_os_getenv_or_environ_get(ast.parse("f('TEMP')", mode="eval").body) is False
    assert list(map(aig._is_restricted_module_name, ("scripts.foo", "_internal.foo", "json"))) == [True, True, False]
    assert list(map(lambda e: aig._open_mode_from_call(ast.parse(e, mode="eval").body, 1), ("open('a', mode='w')", "open('a', **kw)", "open('a', dyn)"))) == ["w", "__dynamic__", "__dynamic__"]
    assert list(map(lambda args: aig._is_2pc_call_match(ast.parse(args[0], mode="eval").body, args[1], args[2]), (("getattr(o, 'win32_atomic_replace')", "getattr", ""), ("engine.commit()", "engine", "commit")))) == [True, True]


def test_g2_fast_aig_path_ro_and_2pc_targets(tmp_path: Path) -> None:
    """[C-021][C-022][C-025] Verify ast_inline_guard Path/2PC targets and RO checks."""
    from _internal.nk_hook_gate import ast_inline_guard as aig

    repo = _make_g2_repo(tmp_path, "repo_aig_targets")
    assert list(map(lambda e: len(aig._unbound_path_open_targets(ast.parse(e, mode="eval").body)) > 0, ("Path.open('scripts/a.py', 'r')", "Path.open('scripts/a.py', 'w')"))) == [False, True]
    assert len(aig._unbound_path_method_targets(ast.parse("Path.write_text('scripts/a.py', 'x')", mode="eval").body, "write_text")) > 0
    assert list(map(lambda item: len(aig._path_method_targets(ast.parse(item[0], mode="eval").body, item[1], {"path"}, {})) > 0, (("Path('a').write_text('x')", "write_text"), ("p.replace('b')", "replace")))) == [True, True]
    assert len(aig._path_open_targets(ast.parse("Path('scripts/a.py').open('w')", mode="eval").body, {"path"}, {})) > 0
    assert list(map(lambda t: aig._is_target_write_allowed(t, repo), ("C:/tmp/a.txt:evil", "", "   ", ".staging/ok.py", ".staging/ok.py:ads"))) == [False, True, True, True, False]
    assert list(map(lambda item: aig._is_non_staged_target_allowed(item[0], item[1], repo), ((Path("C:/outside_ext/scratch/a.py"), "scratch/a.py"), (Path("C:/outside_ext/other.py"), "other.py")))) == [True, False]
    assert (aig._is_unshadowed_temp_call(ast.parse("1", mode="eval").body, set(), set(), set()), aig._resolve_bound_path_method_targets(ast.parse("f()", mode="eval").body, {}, {"path"}), aig._symtab_attr_readonly_targets(ast.parse("f()", mode="eval").body, {})) == (False, None, [])
    assert list(map(lambda e: aig._check_readonly_ast_target(ast.parse(e, mode="eval").body, repo, {}, None)["reason_code"], ("dyn_ro", "'.env'"))) == ["EX06_READ_DENIED", "EX06_READ_DENIED"]
    assert list(map(lambda item: len(aig._extract_call_readonly_targets(ast.parse(item[0], mode="eval").body, item[1], "read_text", {}, {"os"}, {"path"}, {"io"}, {"open"})), (("Path.read_text('scripts/a.py')", "Path"), ("p.read_text()", "p")))) == [1, 1]
    assert list(map(lambda e: aig._is_allowed_dynamic_ro_expr(ast.parse(e, mode="eval").body, repo, {}, None), ("tempfile.gettempdir() + '/x'", "os.environ['HOME'] + '/x'"))) == [True, False]
    assert (aig._check_inline_pre_ast(ast.parse("import _internal.x\n"), ("os",), {}, ("environ",))["reason_code"], aig._check_import_from_node_restricted(ast.parse("from foo import win32_atomic_replace").body[0])["reason_code"]) == ("INLINE_2PC_FORBIDDEN", "INLINE_2PC_FORBIDDEN")
    assert len(aag_or_aig := aig._extract_call_mutation_targets(ast.parse("open('scripts/a.py', 'w')", mode="eval").body, "open", "", {}, ("os",), ("shutil",), (), ("path",), ("io",), ("open",))) > 0


def test_g2_fast_path_safety_canonical_and_reparse(
    path_safety_junc_ws: Tuple[Path, Path], isolated_nk_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-021][C-023][C-024] Verify path_safety canonical/UNC, reparse escape, staging sanitize, and localappdata."""
    from _internal.nk_hook_gate import path_safety as ps

    repo_j, junc = path_safety_junc_ws
    repo = _make_g2_repo(isolated_nk_env, "NK_Hub")
    ws_parent = tmp_path / "ws_parent"
    (ws_parent / "NK_Hub" / "scripts").mkdir(parents=True)
    sys_tmp = Path(os.environ["TEMP"])
    san = ps._sanitize_staged_tokens_in_cmd("cp scripts/.staging/a.py .staging/ok.py && echo %temp%\\a.txt > appdata/local/temp/b.log")
    san2 = ps._sanitize_staged_tokens_in_cmd("cp .staging/../scripts/a.py .staging/lanes/CON/x.py && echo %temp%/../a.txt appdata/local/nk_hub/k.key")
    monkeypatch.setattr(ps.os.path, "realpath", lambda s: s)
    unc_canon = ps._canonical_path("\\\\?\\UNC\\srv\\share\\f.txt").as_posix().startswith("//srv/share")
    monkeypatch.undo()
    assert (unc_canon, ps._deny_online_readonly()["reason_code"]) == (True, "NK_PROGET_ONLINE_READONLY")
    for p_str, exp in ((f"{sys_tmp.as_posix().lower()}/note.txt", True), ("c:/repo/scripts/a.py", False), ("/tmp/file.wal", False), ("/tmp/ok.txt", True)):
        assert ps._is_safe_temp_marker_path(p_str) is exp
    for p_str, exp in (("C:\\repo\\file.txt:evil", True), ("C:\\repo\\file.txt", False), ("\\\\?\\UNC\\srv\\share\\f.txt", False), ("$env:TEMP/f.txt", False)):
        assert ps._has_ntfs_ads_stream(p_str) is exp
    assert ps._canonical_path(f"\\\\?\\{tmp_path / 'nonexistent' / 'leaf.txt'}").name == "leaf.txt"
    assert list(map(ps._resolve_effective_hub_root, (repo, ws_parent))) == [repo.resolve(), ps._canonical_path(ws_parent / "NK_Hub")]
    assert ps._resolve_target_path(".staging/ok.py", repo) == (repo / ".staging" / "ok.py").resolve()
    assert list(map(lambda p: ps._resolve_target_path(p, repo) is not None, ("\\\\?\\UNC\\localhost\\sh\\f", "\\\\?\\C:\\x\\a"))) == [True, True]
    assert list(map(lambda item: ps._has_ancestor_reparse_escape(item[0], item[1]), ((".staging/ok.py", repo), (".staging/esc_link/x.py", repo_j)))) == [False, True]
    assert list(map(lambda item: ps._is_reparse_escaping_target(*item), ((junc, repo_j.resolve(), repo_j.resolve(), (repo_j / ".staging").resolve(), False), (Path("C:/x"), Path("C:/x"), Path("C:/x"), Path("C:/x/.staging"), False)))) == [True, False]
    assert (all(map(san.__contains__, ("__staged_safe__", "__temp_safe__", "scripts/.staging/a.py"))), all(map(san2.__contains__, (".staging/../scripts/a.py", "appdata/local/nk_hub/k.key")))) == (True, True)
    assert ps._sanitize_staged_tokens_in_cmd("echo .staging/a.py .staging/../bad %temp%/x %temp%/../y") == "echo  __staged_safe__  .staging/../bad  __temp_safe__  %temp%/../y"
    exp_unc = (Path("\\\\srv\\sh\\f"), Path("//srv/sh/f"))[sys.platform != "win32"]
    exp_drv = (Path("C:\\x\\a"), repo / "C:/x/a")[sys.platform != "win32"]
    for p_in, exp_p in (("", None), ("\\\\?\\UNC\\srv\\sh\\f", exp_unc), ("\\\\?\\C:\\x\\a", exp_drv)):
        assert ps._build_lexical_target_path(p_in, repo, repo) == exp_p


def test_g2_fast_path_safety_staging_and_redirections(isolated_nk_env: Path, tmp_path: Path) -> None:
    """[C-021][C-023][C-024] Verify path_safety staging allowlist and redirection safety."""
    from _internal.nk_hook_gate import path_safety as ps

    repo = _make_g2_repo(isolated_nk_env, "NK_Hub_ps")
    ws_b = tmp_path / "ws_bridge"
    hub_b = ws_b / "NK_Hub"
    (hub_b / "scripts").mkdir(parents=True)
    bridge_agents = ws_b / ".staging" / ".agents" / "AGENTS.md"
    bridge_agents.parent.mkdir(parents=True)
    (tmp_path / "NK Proget" / "Locale" / "Demo").mkdir(parents=True)
    loc_stg = tmp_path / "NK Proget" / "Locale" / "Demo" / ".staging" / "ok.py"
    sys_tmp = Path(os.environ["TEMP"])
    for cand, r_arg, exp in (((repo / ".staging" / "a.py").resolve(), repo, True), ((repo / ".staging").resolve(), repo, True), ((repo / "scripts" / "a.py").resolve(), repo, False), (bridge_agents, hub_b, True), (tmp_path / "NK Proget" / "Online" / ".staging" / "a.py", hub_b, False), (repo / ".staging" / "lanes" / "CON" / "a.py", repo, False)):
        assert ps._is_valid_staging_path(cand, r_arg) is exp
    assert ps._is_valid_staging_path(loc_stg, repo) is True
    for tgt_r, exp in (("nul", True), ("/dev/null", True), (".staging/out.log", True), ("%temp%/nk_diagnostics/out.log", True), (str(sys_tmp / "nk_g2_probe.log"), True), ("scripts/evil.py", False)):
        assert ps._is_safe_redirection_target(tgt_r, repo) is exp
    assert list(map(lambda t: ps._is_safe_redirection_target(t, repo), ("C:/tmp/out.txt:ads", ""))) == [False, False]
    assert list(map(lambda s: ps._is_safe_diagnostics_redir(s, s, repo), ("scripts/nk_diagnostics/x.log", "%temp%/nk_diagnostics/x.log", "nk_diagnostics/out.log"))) == [False, True, True]
    assert list(map(ps._is_rel_parts_whitelisted, (("nk_sandbox_1", "out.py"), (), ("README.md",), ("nk_docs_and_setup", "README.md")))) == [True, False, True, True]


def test_g2_fast_path_safety_whitelists_and_gov_redir(isolated_nk_env: Path, tmp_path: Path) -> None:
    """[C-021][C-023][C-024] Verify path_safety localappdata, whitelists, and gov redirections."""
    from _internal.nk_hook_gate import path_safety as ps

    repo = _make_g2_repo(isolated_nk_env, "NK_Hub_ps2")
    (tmp_path / "NK Proget" / "Locale" / "Demo").mkdir(parents=True)
    loc_rpt = tmp_path / "NK Proget" / "Locale" / "Demo" / "nk_tracking" / "reports_and_briefs" / "r.md"
    assert list(map(lambda p: ps._is_whitelisted_outside_staging(p, repo), (loc_rpt, repo / "nk_docs_and_setup" / "README.md", Path("C:/u/.gemini/antigravity/brain/b1/a.md") if sys.platform == "win32" else Path("/u/.gemini/antigravity/brain/b1/a.md")))) == [True, True, True]
    assert list(map(ps._is_protected_local_appdata_nk_path, ("C:/Users/u/AppData./Local /nk_hub/x", "C:/Users/u/AppData/Local/nk_holdout/x", "", "C:/u/.local/share/nk_hub/x"))) == [True, True, False, True]
    la_base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".local" / "share"))
    assert (len(ps._iter_protected_local_appdata_roots()) >= 1, ps._is_temp_root_path(la_base / "nk_hub" / "x")) == (True, False)
    assert list(map(lambda item: ps._is_non_workspace_whitelisted(item[0], item[1]), ((Path("C:/u/.gemini/antigravity/brain/b1/a.md"), "c:/u/.gemini/antigravity/brain/b1/a.md"), (Path("C:/u/NK Proget/Locale/app/x.py"), "c:/u/nk proget/locale/app/x.py"), (Path(os.environ["TEMP"]) / "x.txt", (Path(os.environ["TEMP"]) / "x.txt").as_posix().lower())))) == [True, False, True]
    for sub, parts, leaf in ((repo / "nk_tracking" / "tensor_sessions" / "a.json", ["nk_tracking", "tensor_sessions"], "a.json"), (repo / "oracle_lock.json", ["oracle_lock.json"], "oracle_lock.json"), (repo / "nk_tracking" / "ACTIVE.json", ["nk_tracking", "active.json"], "active.json"), (repo / "quality_baseline.json", ["quality_baseline.json"], "quality_baseline.json"), (repo / "checkpoint_1.json", ["checkpoint_1.json"], "checkpoint_1.json")):
        assert ps._classify_gov_redir_artifact(sub, parts, leaf)["decision"] == "deny"
    assert (ps._classify_redirection_target_violation(str(repo / "PATCH_NOTES.md"), repo)["decision"], ps._classify_redirection_target_violation(str(repo.parent / "NK Proget" / "Online" / "x.py"), repo)["reason_code"], ps._classify_redirection_target_violation(str(repo / ".staging" / "ok.txt"), repo)) == ("deny", "NK_PROGET_ONLINE_READONLY", None)
    assert (list(map(ps._is_forbidden_staged_subpath, ("NK Proget/Online/a.py", "nk proget/online/a.py"))), list(map(ps._is_valid_external_staging_path, (repo / ".staging" / "a.py", Path("C:/x/NK_External_Projects/app/.staging/a.py"))))) == ([True, True], [False, True])
    assert (ps._is_unsafe_staged_token("../bad"), all(map(lambda p: ps._has_forbidden_redir_prefix(p, p, p), ("", "a`b"))), ps._is_protected_redir_path(Path("C:/r/NK Proget/Locale/app/x.py"), ["c:", "r", "nk proget", "locale", "app", "x.py"])) == (True, True, True)
    assert list(map(lambda tok: ps._check_redir_lex_preconditions(tok, repo)["decision"], ("__empty_redirect__", "a.py:ads"))) == ["deny", "deny"]


def test_g2_fast_target_classifier_cmd_and_files(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-021][C-022][C-024][C-025] Verify target_classifier command allow/deny classification across staging and gov files."""
    from _internal.nk_hook_gate import target_classifier as tc

    del isolated_nk_env
    repo, tdir = _make_g2_repo(tmp_path, "repo_tc"), Path(os.environ["TEMP"])
    (tmp_path / "NK Proget" / "Online" / "app").mkdir(parents=True)
    (tdir / "imp_evil.py").write_text("import importlib\nimportlib.import_module('os')\n", encoding="utf-8")
    (tdir / "ok_tmp.txt").write_text("print('ok')\n", encoding="utf-8")
    (tdir / "evil_la.txt").write_text("exec('open(\"scripts/pkg/a.py\", \"w\")')\n", encoding="utf-8")
    scratch_py = repo / "scratch" / "benign.py"
    scratch_py.parent.mkdir(parents=True)
    scratch_py.write_text("x = 1 + 1\n", encoding="utf-8")
    with pytest.raises(AttributeError):
        getattr(tc, "__missing_tc_w2d3__")
    for cmd_t, exp_d in (("python scripts/nk_transcript_tools.py oracle-lock freeze --target tests; echo verify", "deny"), ('Set-Content %TEMP%\\note.txt "ok"; python scripts/nk_transcript_tools.py oracle-lock verify', "allow"), ("python scripts/nk_transcript_tools.py oracle-lock freeze --target holdout", "deny"), ("python %TEMP%\\imp_evil.py", "deny"), ("python %TEMP%\\ok_tmp.txt", "allow"), ("python %TEMP%\\evil_la.txt", "deny")):
        assert tc._classify_protected_target("", cmd_t, repo).get("decision", "allow") == exp_d
    for cmd_t, exp_d in (("setx FOO bar", "deny"), ("python -m http.server 8000", "deny"), ("Set-Content .staging/ok.py x", "allow"), ("Set-Content .agents/AGENTS.md x", "deny"), ("powershell -EncodedCommand QQ==", "deny"), ('python -m pytest "G:/Il mio Drive/Antigravity/NK_Hub/tests"', "deny")):
        assert tc._classify_protected_target("", cmd_t, repo).get("decision", "allow") == exp_d
    for cmd_t, exp_d in (("Set-Content nk_tracking/oracle_lock.json x", "deny"), ("python -c 'open(\"scripts/a.py\", \"w\")'", "deny"), ("python -c 'print(1)'", "allow"), ("Set-Content nk_tracking/commit_train/head.json x", "deny"), ("Set-Content nk_tracking/tensor_sessions/ACTIVE.json x", "deny"), ("Set-Content quality_baseline.json x", "deny")):
        assert tc._classify_protected_target("", cmd_t, repo).get("decision", "allow") == exp_d
    for cmd_t, exp_d in (("Set-Content PATCH_NOTES.md x", "deny"), ("Set-Content checkpoint_1.json x", "deny"), ("python scripts/nk_transcript_tools.py oracle-lock verify", "allow"), ("python -B -u NK_Hub/scripts/platform_runner.py --pytest-isolated", "allow")):
        assert tc._classify_protected_target("", cmd_t, repo).get("decision", "allow") == exp_d
    assert tc._classify_protected_target("", f'python "{scratch_py}"', repo, conv_id="cid_920") == {}
    assert tc._classify_protected_target(str(repo.parent / "NK Proget" / "Online" / "app.py"), "", repo)["decision"] == "deny"


def test_g2_fast_target_classifier_oracle_gov_and_blocks(tmp_path: Path) -> None:
    """[C-021][C-022][C-024][C-025] Verify target_classifier script finders, temp git, and oracle-lock segments."""
    from _internal.nk_hook_gate import target_classifier as tc

    repo, tdir = _make_g2_repo(tmp_path, "repo_tc2"), Path(tempfile.gettempdir())
    non_tmp_repo = Path("G:/Il mio Drive/Antigravity/NK_Hub") if sys.platform == "win32" else Path("/opt/NK_Hub")
    (tmp_path / "NK Proget" / "Online" / "app").mkdir(parents=True)
    assert tc._find_seg_python_script("python -B -u NK_Hub/scripts/platform_runner.py --json")[2] == "nk_hub/scripts/platform_runner.py"
    assert tc._invoked_safe_runner_basename("python scripts/win32_2pc_engine.py --check") == "win32_2pc_engine.py"
    assert ("__verified_py_c__" in tc._strip_verified_inline_py_c("python -c 'x=1'"), tc._strip_invoked_python_script_path("python NK_Hub/scripts/platform_runner.py --json").endswith("--json")) == (True, True)
    assert (tc._is_temp_root_path(str(tdir)), tc._segments_cd_into_online('cd "NK Proget/Online/app" && echo hi', repo), tc._segments_cd_into_online('echo "unclosed online', repo)) == (True, True, True)
    assert tc._classify_isolated_pytest_violation("pytest tests/test_g0_fast.py", "pytest tests/test_g0_fast.py", non_tmp_repo)["decision"] == "deny"
    assert tc._classify_resolved_file_target(repo / ".staging" / "ok.py", repo) == {}
    for p in (repo / "scripts" / "evil.py", repo / ".wal" / "t.log", repo / "scripts" / "a.py"):
        assert tc._classify_resolved_file_target(p, repo)["decision"] == "deny"
    assert list(map(lambda s: tc._is_safe_temp_git_segment(s, repo), (f'git -C "{tdir}" status', "git -C /tmp status > out.txt", "echo hi"))) == [True, False, False]
    assert list(map(lambda args: tc._extract_git_c_dir(args, 0), (["git", "-C", "repo_d", "status"], ["git", "-Crepo_d2", "status"], ["git", "status"]))) == ["repo_d", "repo_d2", ""]
    assert list(map(lambda item: tc._is_non_temp_pytest_token(item[0], item[1], ("/tmp/",)), (("--rootdir=/tmp/t", None), ("-k", None), ("foo", "-k"), ("tests/a.py", None)))) == [True, None, None, False]
    assert tc._segment_targets_temp_isolated("pytest /tmp/tests/a.py", "/tmp") is True


def test_g2_fast_target_classifier_gov_artifacts_and_hard_denies(tmp_path: Path) -> None:
    """[C-021][C-022][C-024][C-025] Verify target_classifier gov artifacts, hard denies, and structural blocks."""
    from _internal.nk_hook_gate import target_classifier as tc

    repo, tdir = _make_g2_repo(tmp_path, "repo_tc3"), Path(tempfile.gettempdir())
    assert tc._classify_nk_tracking_gov_target(["other"], "a.json") is None
    assert list(map(itemgetter("decision"), (tc._classify_nk_tracking_gov_target(["nk_tracking", "commit_train"], "head.json"), tc._classify_gov_target_artifact(repo / "checkpoint_9.json", ["checkpoint_9.json"], "checkpoint_9.json")))) == ["deny", "deny"]
    assert list(map(lambda seg: (tc._classify_oracle_lock_seg(seg, False) or {}).get("decision"), ("python scripts/nk_transcript_tools.py oracle-lock freeze --holdout", "python scripts/nk_transcript_tools.py oracle-lock freeze", "python scripts/nk_transcript_tools.py oracle-lock verify"))) == ["deny", "deny", None]
    assert (tc._pick_oracle_lock_verdict([{"decision": "ask"}])["decision"], tc._pick_oracle_lock_verdict([])) == ("ask", None)
    for cmd in ("set-content quality_baseline.json x", "echo nk_tracking/commit_train/h.json", "echo appdata/local/nk_hub/k.key"):
        assert tc._classify_shell_gov_artifact_write(cmd)["decision"] == "deny"
    assert tc._inspect_seg_python_c("python -c 'a\nb'", repo, "", lambda _s: [("python", "python", False), ("-c", "-c", False), ("'a\nb'", "a\nb", True)], lambda _t: (["a\nb"], set()), lambda *_a, **_k: None)[0]["decision"] == "deny"
    assert list(map(lambda item: tc._classify_protected_target(item[0], item[1], repo)["hard_deny"], (("powershell -EncodedCommand ZQ==", ""), ("", "echo hi`there"), ("", "git reset --hard")))) == [True, True, True]
    assert (tc._classify_protected_target("a.py:ads", "", repo)["decision"], tc._classify_protected_target("", "python -c 'x=1' | dir", repo), tc._classify_protected_target("", "echo x > ", repo)["decision"]) == ("deny", {}, "deny")
    assert tc._check_single_ctx_redir("nul", repo, False, "c1") is None
    assert list(map(itemgetter("reason_code"), (tc._check_single_ctx_redir(str(tdir / "nk_hooks" / "s.json"), repo, False, "c1"), tc._check_online_or_local_appdata_cand(tdir / "nk_hooks" / "x.json")))) == ["NK_HOOKS_WRITE_DENIED", "NK_HOOKS_WRITE_DENIED"]
    for cmd, key, exp in (('echo "unclosed', "reason_code", "MALFORMED_SHELL_QUOTES"), ("cmd /c cmd /c cmd /c cmd /c cmd /c echo hi", "reason_code", "SHELL_UNWRAP_DEPTH_EXCEEDED"), ("echo hi | pwsh", "decision", "deny")):
        assert tc._check_ctx_structural_denial(tc.build_command_context(cmd))[key] == exp
    assert tc._check_cmd_early_blocks(tc.build_command_context("echo hi"), repo) == (None, False)


def test_g2_fast_hook_constants_ps_cd_and_markdown() -> None:
    """[C-021][C-022][C-082] Verify hook constants helpers for 2PC tokens, cd/pwsh payloads, teamwork, and markdown strips."""
    from _internal.nk_hook_gate import constants as hc

    tdir = Path(tempfile.gettempdir())
    low_fn, sp_fn, tk_fn = (lambda s: s.lower()), (lambda s: [s]), (lambda s: [(w, w, False) for w in s.split()])
    ok_tw = Path("/home/u/.gemini/antigravity/scratch/teamwork/run_1")
    assert list(map(hc.has_win32_2pc_promote_tokens, (["&", "python", "--milestone", "M1", "scripts/win32_2pc_engine.py", "--promote-staging"], ["rg", "win32_2pc_engine.py", "--promote-staging"]))) == [True, False]
    assert hc._shell_verb_from_tokens([("c", "%comspec%", False)], low_fn) == (0, "%comspec%")
    for toks_cd, exp_cd in (([], (-1, "", False)), ([("cd/dC:/t", "cd/dC:/t", False)], (0, "C:/t", True)), ([("cd..\\x", "cd..\\x", False)], (0, "..\\x", True))):
        assert hc._cd_verb_start_and_inline(toks_cd, low_fn, {"cd"}) == exp_cd
    for toks_t, kw_t, exp_t in (
        ([("cd", "cd", False), ("/dC:/a", "/dC:/a", False)], (), "C:/a"),
        ([("cd", "cd", False), ("-Path=repo", "-Path=repo", False)], ("-path=",), "repo"),
        ([("echo", "echo", False)], (), ""),
    ):
        assert hc.extract_cd_target(toks_t, low_fn, {"cd"}, set(), kw_t) == exp_t
    for toks, exp in (
        ([("pwsh", "pwsh", False), ("-w", "-w", False), ("Hidden", "Hidden", False), ("dir", "dir", False)], ("dir", False)),
        ([("pwsh", "pwsh", False), ("-c:echo", "-c:echo", False)], ("echo", False)),
        ([("pwsh", "pwsh", False), ("-c", "-c", False), ("-", "-", False)], ("", False)),
        ([("pwsh", "pwsh", False), ("{a", "{a", False), ("b}", "b}", False)], ("a b", True)),
        ([("pwsh", "pwsh", False), ("-c:echo", "-c:echo", False), ("hi", "hi", False)], ("echo hi", True)),
        ([("pwsh", "pwsh", False), ("-c:-", "-c:-", False)], ("", False)),
    ):
        assert hc.extract_ps_command_payload(toks, low_fn) == exp
    assert hc.extract_ps_command_payload([("pwsh", "pwsh", False), ("-File", "-File", False)], low_fn) == ("", False)
    assert hc.extract_ps_positional_payload([("pwsh", "pwsh", False), ("-NoProfile", "-NoProfile", False), ('"dir"', "dir", True)], low_fn) == '"dir"'
    assert list(map(lambda t: hc.has_ps_stdin_flag_tokens(t, low_fn), ([("pwsh", "pwsh", False), ("-c", "-c", False), ("-", "-", False)], [("echo", "echo", False)], [("pwsh", "pwsh", False), ("dir", "dir", False)], [("pwsh", "pwsh", False), ("-c:-", "-c:-", False)], [("pwsh", "pwsh", False), ("-File", "-File", False), ("-", "-", False)], [("pwsh", "pwsh", False), ("-NoProfile", "-NoProfile", False), ("--", "--", False)]))) == [True, False, False, True, True, False]
    assert list(map(lambda cmd: hc.has_stdin_shell_exec(cmd, sp_fn, tk_fn, low_fn), ("cmd < in.txt", "echo hi | cmd", "@'\nit's\n'@ | python -B -", "python -B -", "python -B run.py"))) == [True, True, True, True, False]
    assert hc._iter_unquoted_char_positions('echo "a\\"b|c" | cat', "|") == [14]
    assert hc.is_protected_temp_runtime_dir(tdir / "nk_mission_hub" / "scripts" / "x.py", ("nk_mission_hub", "scripts", "x.py")) is True
    assert list(map(hc.is_safe_teamwork_run_id, ("", "a..b", "bad/id", "run_1-A.ok"))) == [False, False, False, True]
    assert (hc._is_teamwork_subpath_allowed(["antigravity", "scratch", "teamwork", "run_1"], True, ok_tw), "_AUTH_SCRIPT_RE" in dir(hc)) == (True, True)
    assert all(("x" in hc._strip_markdown_code_spans("ok `x` end"), "x" in hc._strip_markdown_code_spans("> x"), "x" not in hc._strip_markdown_code_spans("head\n```py\nx\n```\ntail"), hc._match_here_string_open("@'", 0) is None, hc._match_here_string_open("'@'", 1) is None, hc._match_here_string_open("x", 0) is None, hc._match_here_string_open("@", 0) is None, hc.has_py_stdin_flag_tokens([("echo", "echo", False)], low_fn) is False, hc._find_here_string_close("'@", 0, "'") == -1, hc._find_here_string_close("\n'@", 0, "'") == 3, hc._find_here_string_close("'@\n", 0, "'") == -1))


def test_g2_fast_swd_search_masking_and_git_subcommands() -> None:
    """[C-022] Verify shell_write_detector search masking, shell payload idx, and git subcommands."""
    from _internal.nk_hook_gate import shell_write_detector as swd

    assert swd._find_shell_payload_idx(swd._tokenize_shell_tokens('powershell -ExecutionPolicy Bypass -Command "rg foo"'), "powershell") == 4
    assert swd._find_shell_payload_idx(swd._tokenize_shell_tokens("powershell -NoProfile"), "powershell") is None
    assert swd._find_git_inspect_sub(swd._tokenize_shell_tokens("git --git-dir .git --no-pager log -n 5")) == ("log", 5)
    assert swd._find_git_inspect_sub(swd._tokenize_shell_tokens("git -C repo_d")) == (None, 3)
    assert swd._strip_readonly_search_patterns("git log -n 5") == "git log -n 5"
    assert swd._strip_readonly_search_patterns('powershell -Command "echo hello"') == 'powershell -Command "echo hello"'
    assert swd._strip_readonly_search_patterns("rg --pre=cat foo") == "rg --pre=cat foo"
    assert swd._strip_single_readonly_search("rg 'unclosed") == "rg 'unclosed"
    assert swd._strip_readonly_search_patterns("rg foo | 'unclosed") == "rg foo | 'unclosed"
    assert swd._strip_readonly_search_patterns("rg foo | rm a.py") == "rg foo | rm a.py"


def test_g2_fast_swd_write_indicators_and_gov_override(tmp_path: Path, isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-022] Verify shell_write_detector write indicators, archive sinks, RO segments, and HMAC override checks."""
    from _internal.nk_common.io import compute_staging_manifest_sha256
    from _internal.nk_hook_gate import shell_write_detector as swd
    from _internal.win32_2pc_engine.governance_auth import mint_governance_token

    del isolated_nk_env
    repo = _make_g2_repo(tmp_path, "swd_ind")
    (tmp_path / "ext_bad.py").write_text("open('scripts/pkg/a.py', 'w')\n", encoding="utf-8")
    assert swd._segment_has_write_indicator("$env:FOO='bar'", "$env:FOO='bar'") is False
    assert swd._segment_has_write_indicator("del a.py", "del a.py") is True
    assert swd._has_non_redirection_write_indicator("") is False
    assert swd._has_cmd_write_indicator("", repo) is False
    assert swd._has_cmd_write_indicator(f'python "{tmp_path / "ext_bad.py"}"', repo) is True
    assert swd._has_inline_governance_env_tampering("") is False
    assert swd._stage_has_write_sink("tar -xf out.tar", "tar") is True
    assert swd._is_pure_ro_search_segment("rg 'unclosed") is False
    assert swd._is_pure_ro_search_segment("rg foo $(id)") is False
    assert swd._is_pure_ro_search_segment("rg foo") is True
    (repo / "scripts" / "win32_2pc_engine.py").write_text("# stub\n", encoding="utf-8")
    (repo / ".staging" / "lanes" / "l1").mkdir(parents=True)
    monkeypatch.setenv("NK_ALLOW_GOVERNANCE_OVERRIDE", "1")
    bad_cmds = (
        "NK_LANE_ID=x python scripts/win32_2pc_engine.py",
        "python scripts/win32_2pc_engine.py; echo 1",
        "python scripts/other.py",
        "python scripts/platform_runner.py",
        "python .staging/scripts/win32_2pc_engine.py",
        "python scripts/win32_2pc_engine.py --override-reason short",
        "python scripts/win32_2pc_engine.py --override-reason 'valid reason 123' --governance-token badtok",
    )
    assert list(map(lambda c: swd._is_authorized_governance_override_cmd(c, repo), bad_cmds)) == [False] * 7
    assert swd._is_authorized_script_invocation(f"python scripts/platform_runner.py {_ALLOW_GOV_FLAG}", repo) is False
    sha = compute_staging_manifest_sha256(repo / ".staging" / "lanes" / "l1", reject_symlinks=True, exclude_lanes=False)
    tok = mint_governance_token("valid reason 123", token_version="v2", staging_manifest_sha256=sha, repo_root=repo)
    cmd_ok = f'python scripts/win32_2pc_engine.py {_ALLOW_GOV_FLAG} --lane-id l1 --staging-dir .staging --override-reason "valid reason 123" --governance-token {tok}'
    assert swd._check_governance_override_denial(cmd_ok, cmd_ok, repo) is None


def test_g2_fast_aig_hints_literals_and_2pc(tmp_path: Path) -> None:
    """[C-023] Verify ast_inline_guard literal hints, temp safety, denials, 2PC match, and lane ownership."""
    from _internal.nk_common.lane_registry import register_lane
    from _internal.nk_hook_gate import ast_inline_guard as aig

    repo = _make_g2_repo(tmp_path, "aig_1")
    assert [aig._literal_str_from_node(ast.parse(s, mode="eval").body) for s in ("Path('a.txt')", "foo('a.txt')")] == ["a.txt", None]
    assert aig._is_non_staged_target_allowed(Path(tempfile.gettempdir()) / "ok.txt", f"{tempfile.gettempdir()}/ok.txt", repo) is True
    online_ws = tmp_path / "NK Proget" / "Online" / "app"
    online_ws.mkdir(parents=True)
    assert aig._is_target_write_allowed("a.py", online_ws) is False
    assert aig._has_protected_non_staged_hint(["../scripts/a.py"]) is True
    assert aig._deny_dynamic_hint_rule([".staging/lanes/"], ".staging/lanes/")["reason_code"] == "LANE_OWNERSHIP_DENIED"
    _, _, shad = aig._collect_tempfile_ctx(ast.parse("def gettempdir():\n    return '/x'\n"), {})
    assert "gettempdir" in shad
    assert aig._is_unshadowed_temp_call(ast.parse("os.environ['TEMP']", mode="eval").body, {"tempfile"}, {"gettempdir"}, set()) is True
    sym = {"d": [ast.parse("tempfile.gettempdir()", mode="eval").body], "u": [ast.parse("unknown_var", mode="eval").body]}
    assert [aig._has_real_staging_or_tempfile_expr(ast.parse(e, mode="eval").body, sym, None, set()) for e in ("d + '/x'", "u + '/x'")] == [True, False]
    assert aig._deny_disallowed_ast_literal("NK Proget/Online/a.py", repo)["reason_code"] == "NK_PROGET_ONLINE_READONLY"
    assert aig._deny_disallowed_ast_literal("%LOCALAPPDATA%/nk_hub/a.py", repo)["decision"] == "deny"
    assert aig._resolve_ast_base_cand(ast.parse("'a.py'", mode="eval").body, None) == ["a.py"]
    assert aig._check_inline_2pc_call(ast.parse("obj.atomic_write('x')", mode="eval").body, "obj", "atomic_write")["reason_code"] == "INLINE_2PC_FORBIDDEN"
    register_lane(repo, "l_ok", "cid_owner", base_repo_seq=0)
    assert aig._deny_ast_lits_lane_if_needed([".staging/lanes/l_ok/a.py"], repo, "cid_owner") is None


def test_g2_fast_aig_path_io_ro_and_sinks(tmp_path: Path) -> None:
    """[C-023] Verify ast_inline_guard Path.open, bound methods, strict I/O, and archive/2PC sinks."""
    from _internal.nk_hook_gate import ast_inline_guard as aig

    repo = _make_g2_repo(tmp_path, "aig_3")
    assert len(aig._path_open_targets(ast.parse("Path.open('scripts/a.py', 'w')", mode="eval").body, {"path"}, {})) == 1
    assert aig._resolve_bound_path_method_targets(ast.parse("w()", mode="eval").body, {}, {"path"}, {"w"}) is None
    assert aig._resolve_bound_path_method_targets(ast.parse("w('r')", mode="eval").body, {"w": [ast.parse("p.read_text", mode="eval").body, ast.parse("p.open", mode="eval").body]}, {"path"}) is None
    assert aig._is_strict_io_kind(ast.parse("1", mode="eval").body, {}, set()) is False
    assert aig._extract_attr_fallback_targets(ast.parse("s.replace('a', 'b')", mode="eval").body, "s", "replace", {}, ("os",), ("shutil",), {"path"}) == []
    assert len(aig._extract_sqlite_or_shutil_targets(ast.parse("copyfile('a', 'b')", mode="eval").body, "", "copyfile", "", (frozenset(), frozenset()))) == 2
    assert aig._joined_hints_sensitive([".gemini/config/settings"], repo) is True
    assert aig._check_readonly_ast_target(ast.parse("tempfile.gettempdir() + '/ok.txt'", mode="eval").body, repo, {}) is None
    assert aig.inspect_python_source_mutations("win32_atomic_replace('a', 'b')", repo)["reason_code"] == "INLINE_2PC_FORBIDDEN"
    assert aig.inspect_python_source_mutations("import zipfile\nzipfile.ZipFile('.staging/a.zip', 'r')", repo) is None
    assert aig.inspect_python_source_mutations("   ", repo) is None


def test_g2_fast_json_io_temp_pipe_and_reparse(path_safety_junc_ws: Tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-024][C-021][C-022] Verify json_io env temp fallback, PeekNamedPipe timeout, stdin=None, reparse guard, and protected temp runtime canonicalization."""
    from _internal.nk_hook_gate import constants as hc, json_io

    _, junc = path_safety_junc_ws
    for k in ("TEMP", "TMP", "TMPDIR"):
        monkeypatch.setenv(k, "")
    assert json_io._first_env_temp() == ""
    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "t_env"))
    assert Path(json_io._get_hooks_temp_dir_str()).name == "nk_hooks"
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", "%NK_UNEXPANDED_XYZ_VAR%")
    assert Path(json_io._get_hooks_temp_dir_str()).name == "nk_hooks"
    calls = [0, 8]
    fake_api = SimpleNamespace(PeekNamedPipe=lambda _h, _n: (calls.pop(0), 0))
    assert json_io._wait_win_pipe_data(1, fake_api, 25.0) is False
    monkeypatch.setattr(json_io.sys, "stdin", None)
    assert json_io._read_stdin_payload_ex() == ({}, False)
    assert json_io._is_path_reparse_str(str(junc)) is True
    json_io._write_json_atomic_str(str(junc), {"a": 1})
    assert junc.is_dir()
    ft, fa, env_hub = tmp_path / "t_env", tmp_path / "alias_dir", tmp_path / "custom_mh_env"
    sc = ft / "scripts"
    for d in (ft, fa, sc, env_hub):
        d.mkdir(exist_ok=True)
    monkeypatch.delenv("NK_MISSION_HUB_DIR", raising=False)
    monkeypatch.delenv("NK_PARALLEL_DIR", raising=False)
    exempt_p = sc / "_internal" / "nk_mission_hub" / "ok.py"
    for cand, parts, exp in (
        (fa / os.pardir / ft.name / "nk_mission_hub" / "scripts" / "x.py", ("nk_mission_hub", "scripts", "x.py"), True),
        (sc / os.pardir / "nk_mission_hub" / "x.py", ("scripts", os.pardir, "nk_mission_hub", "x.py"), True),
        (exempt_p, exempt_p.parts, False),
        (exempt_p, ("nk_mission_hub", "ok.py"), True),
        (ft / "nk_mission_hub" / "x.py", ("scripts", "nk_mission_hub", "x.py"), True),
        (ft, ("nk_mission_hub",), True),
    ):
        assert hc.is_protected_temp_runtime_dir(cand, parts) is exp
    assert hc.is_protected_temp_runtime_dir(ft / "safe_file.txt", ("safe_file.txt",)) is False
    assert hc.is_protected_temp_runtime_dir(tmp_path / "outside_dir" / "nk_mission_hub" / "x.py", ("nk_mission_hub", "x.py")) is False
    monkeypatch.setenv("NK_MISSION_HUB_DIR", str(env_hub))
    assert hc.is_protected_temp_runtime_dir(fa / os.pardir / env_hub.name / "state.json", ("state.json",)) is True


def test_g2_fast_json_io_args_streak_and_queue(tmp_path: Path, isolated_nk_env: Path) -> None:
    """[C-024] Verify json_io arg coercion, fasttrack streak recovery, ACS profile, and queue eval."""
    from _internal.nk_hook_gate import json_io

    assert json_io._extract_args_dict({"args": "[1, 2]"}, {}) == {"args": "[1, 2]"}
    assert json_io._has_unsafe_readonly_args({"CommandLine": []}) is False
    assert json_io._has_unsafe_readonly_args({"Content": 123}) is True
    hooks_sub = isolated_nk_env / "nk_hooks_env" / "nk_hooks"
    hooks_sub.mkdir(parents=True, exist_ok=True)
    (hooks_sub / "fasttrack_cid_bad.json").write_text('{"streak": "bad"}', encoding="utf-8")
    assert json_io._update_fasttrack_streak("cid_bad", {"toolName": "read_file"}) == {}
    assert json_io._read_fasttrack_streak("cid_bad") == 0
    (hooks_sub / "fasttrack_cid_bad2.json").write_text('{"streak": "bad"}', encoding="utf-8")
    assert json_io._update_fasttrack_streak("cid_bad2", {"toolName": "write_to_file"}) == {}
    assert json_io._read_fasttrack_streak("cid_bad2") == 1
    assert json_io._pick_acs_profile_block({"autonomous_context_shield": {"z3_tokens": 5}, "profiles": {"generation": "bad"}}) == {"z3_tokens": 5}
    assert json_io._resolve_stop_msg_and_tp(None, "", "cid_miss", lambda _p: False, lambda _p: "") == (None, "")
    repo = _make_g2_repo(tmp_path, "jio_q")
    assert json_io._eval_autonomous_queue_continuation(repo, "cid_no_q", isolated_nk_env / "nk_hooks_env", json_io._read_json_safe) is None
