# -*- coding: utf-8 -*-
"""Grid G2 Fast Tests: HookGateV2, ACS FastGuard & Vibe Sprint Router (C-021..C-030, C-075, C-076, C-082, C-083)."""

from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

try:
    from conftest import call_script_main_captured, load_nk_script_module
except ImportError:
    from tests.conftest import call_script_main_captured, load_nk_script_module

pytestmark = [pytest.mark.fast, pytest.mark.grid_g2]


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


def _g2_w0_ws_root() -> Path:
    try:
        from conftest import WORKSPACE_ROOT
    except ImportError:
        from tests.conftest import WORKSPACE_ROOT
    return WORKSPACE_ROOT


# --- Group A: Baseline VSR & HookGate Core ---


def test_g2_c028_prompt_linter_and_write_intent() -> None:
    """C-027 C-028: Verify prompt_linter AP/STE100, anti-loop, role conflicts, passive handoff T12, and write_intent."""
    from _internal.nk_common.epistemic_firewall_rules import T12_END, T12_START
    from _internal.vibe_sprint_router import constants_core as wi_cc, prompt_linter as pl
    wi = pl

    res_ap1 = pl.lint_nk_prompt("!diretto modifica subito scripts/a.py")
    res_fw = pl.lint_nk_prompt("```python\nx = 1", mode="auto")
    anti_got = tuple(map(pl._is_anti_loop_confirmation, (
        "procedi", "procedi con il piano", "ok", "procedi e modifica scripts/a.py",
        "procedi; rm -rf /", "", "x " * 140, "ok. passa al prossimo", "esegui il refactor",
        "procedi con tutto quello che serve per finire sempre ogni cosa adesso grazie",
    )))
    valid_t12 = f"{T12_START}\n### 1. Stato\n- **Staging:** .staging/ok.py\n{T12_END}"
    bad_fence = f"{T12_START}\n### 1. Stato\n```python\nx = 1\n{T12_END}"
    bad_sha = f"{T12_START}\n### 1. Stato\n- **SHA256:** missing\n{T12_END}"
    bad_mut = f"{T12_START}\n### 1. Stato\nDevi modificare il file scripts/a.py\n{T12_END}"
    bad_v2 = "handoff_v2: fake\n<!-- [NK-ANCHOR:HANDOFF_V2_PASSIVE_START] -->\n{}"
    t12_chk = tuple(map(pl.is_passive_state_handoff, ("", valid_t12, bad_fence, bad_sha, bad_mut, bad_v2)))
    got = (
        wi._analyze_write_intent("non modificare alcun file"), wi._analyze_write_intent("modifica il file scripts/a.py"),
        wi_cc._has_destructive_shell_command("spiega la sintassi del comando del?"), wi_cc._has_destructive_shell_command("rm -rf /tmp/x"),
        res_ap1["passed"], any(v["code"] == "AP-1" for v in res_ap1["violations"]),
        res_fw["passed"] is False and res_fw["violations_count"] >= 1,
        pl.lint_nk_prompt("Verifica lo stato dei file di configurazione in sola lettura.")["passed"],
        pl._make_lint_violation("AP-99", "ALTA", "msg", rule="RULE-X")["rule"],
        pl.is_passive_state_handoff("ciao"), pl.is_passive_state_handoff("[NK-HANDOFF-V2-ACTIVE] esegui subito"),
        anti_got, t12_chk,
        len(pl._detect_prompt_role_conflicts("Opera come NK-Oracle-Evaluator e NK-Orchestrator e modifica scripts/a.py")) >= 1,
        len(pl._detect_prompt_role_conflicts("Opera come NK-Ideator e scrivi subito scripts/a.py")) >= 1,
        len(pl._detect_prompt_role_conflicts("NK-Ideator", has_write_override=True)),
        pl._detect_prompt_role_conflicts(""), pl._detect_prompt_role_conflicts("Analizza il file senza modificare nulla"),
        pl._detect_prompt_role_conflicts("NK-Oracle-Evaluator usa invoke_subagent per modifica scripts/a.py"),
    )
    exp = (
        (False, True), (True, False), False, True, False, True, True, True, "RULE-X", False, False,
        (True, True, True, False, False, False, False, False, False, False),
        (False, True, False, False, False, False), True, True, 1, [], [], [],
    )
    assert got == exp
    assert (
        pl._matches_kw_boundary("", "audit"),
        pl._matches_kw_boundary("audit", ""),
        pl._OUTBOUND_HANDOFF_RE is not None,
        pl._AGENT_DIRECTIVE_CUE_RE is not None,
        wi._is_negated_window_12(["non", "devi", ","], []),
        wi._is_negated_window_12(["non", "devi", "ma"], []),
        wi._is_negated_window_12(["non", "devi"], []),
        wi._is_negated_window_12([], ["mai"]),
        wi._is_negated_window_12([], ["subito"]),
    ) == (False, False, True, True, False, False, True, True, False)


def test_g2_c029_stt_normalize_and_intent_track() -> None:
    """C-029: Verify STT voice normalization, outbound handoff detection, constants_core, and IntentTrack routing."""
    from _internal.vibe_sprint_router import constants_core as cc, intent_track_classifier as itc, stt_normalize as sn

    stt = sn.normalize_voice_stt_input_impl(None, "!diretto creaModulo `FastAPI`")
    stt_corr = sn.normalize_voice_stt_input_impl(None, "modifica file anzi no leggi solo il log")
    itc_got = [
        stt["bypass_requested"], "`FastAPI`" in stt["cleaned_prompt"], "crea Modulo" in stt["cleaned_prompt"],
        len(stt["camelcase_splits"]) >= 1, stt_corr["cleaned_prompt"],
        sn.detect_outbound_handoff_intent_impl("genera handoff per nuova chat") is not None,
        sn.detect_outbound_handoff_intent_impl("rm -rf scripts/ && genera handoff"),
        itc.classify_intent_track("audit read-only su scripts/"), itc.resolve_intent_category("CONTROL"),
        itc.classify_intent_track("aggiorna documentazione SKILL.md in STE100"), itc.resolve_intent_track_profile("DOC_SPEC"),
        itc.classify_intent_track("ottimizza latenza e refactoring parser.py"), itc.resolve_intent_track_profile("OPTIMIZATION"),
        itc.classify_intent_track("implementa nuova funzione parser.py"), itc.resolve_intent_category("IMPROVEMENT"),
    ]
    assert itc_got == [True, True, True, True, "leggi solo il log", True, None, "CONTROL", "AUDIT_RO", "DOC_SPEC", "spec_rsi", "OPTIMIZATION", "refactor_rsi", "IMPROVEMENT", "CODE_BUILD"]
    cs_got = [
        cc._parse_dashboard_selector(None), cc._parse_dashboard_selector("x" * 20), cc._parse_dashboard_selector("99"),
        cc._parse_dashboard_selector("[5]"), cc._parse_dashboard_selector("0"), cc._normalize_trigger_text("avvia_nk-hub!"),
        cc._extract_primary_stt_clause(""), cc._extract_primary_stt_clause("normale"),
        cc._extract_primary_stt_clause("senza split anzi testo"), cc._extract_primary_stt_clause("fai x volevo dire   "),
        sn._has_outbound_handoff_blocker("[handoff stato sessione nk-hub]"),
        sn.detect_active_continuation_handoff_impl(""), sn.detect_active_continuation_handoff_impl("nessun handoff"),
        sn.resolve_intrinsic_vibe_protocols_impl(None, "genera handoff per nuova chat")["recommended_mode"],
        sn.is_gate_exempt_impl(None, ""), sn.is_gate_exempt_impl(None, "rm -rf /tmp/x"),
        sn.is_gate_exempt_impl(None, "[nk-anchor:x]"), sn.is_gate_exempt_impl(None, "<env_capsule>ok</env_capsule>"),
        sn.is_gate_exempt_impl(None, "salta gate"), sn.is_gate_exempt_impl(None, "5"),
    ]
    assert cs_got == [None, None, None, 5, 0, "avvia nk hub", "", "normale", "senza split anzi testo", "fai x volevo dire   ", True, None, None, "mode_d", True, False, False, True, True, True]
    assert (cc._parse_dashboard_selector(" " * 15 + "5"), cc._parse_dashboard_selector(" " * 16 + "5")) == (5, None)
    assert cc._extract_primary_stt_clause("fai x o meglio leggi il log") == "leggi il log"
    assert (cc._OUTBOUND_HANDOFF_RE is not None, sn._OUTBOUND_CODE_EXCLUSION_RE is not None, sn._is_anti_loop_confirmation("procedi")) == (True, True, True)
    assert sn._choose_self_corrected_text("anzi", "w1 w2 w3 w4 w5 w6 w7 w8", "target", "w1 w2 w3 w4 w5 w6 w7 w8", "") == "target"
    assert sn._choose_self_corrected_text("anzi", "w1 w2 w3 w4 w5 w6 w7 w8 w9", "target", "w1 w2 w3 w4 w5 w6 w7 w8 w9", "") == "w1 w2 w3 w4 w5 w6 w7 w8 w9 target"


def test_g2_c021_c022_shell_parser_and_redaction_branches() -> None:
    """C-021 C-022 C-029: Cover shell_parser backticks/redirections/quotes/flags/archives and shell_redaction."""
    from _internal.nk_hook_gate import shell_parser as sp, shell_redaction as sr

    ast_src = 'base = "scripts"\np = Path(base, "a.py")\nq = f"{base}/b.py"\nr = "a.py" if cond else "b.py"\narr = ("x.py", "y.py")\nt = arr[0]\nu = os.path.join("scripts", "c.py")\n'
    tree = ast.parse(ast_src)
    sym = sr.build_ast_symtab(tree)
    sr_got = [
        sr._scan_quotes_clean('echo "a\\"b" \'c\'\'d\'', True), sr._scan_quotes_clean("echo $(id)", True),
        sr._has_non_readonly_open("os.open('f', os.O_WRONLY)"), sr._has_non_readonly_open("os.open('f', 0)"),
        sr._has_non_readonly_open("os.open('f', 1)"), sr._has_non_readonly_open("open('f', mode='w')"),
        sr._has_non_readonly_open("io.open('f', 'r')"), sr._has_non_readonly_open("open('f'"),
        sr._has_non_readonly_open("open('f').write('x')"), sr._has_non_readonly_open("p.open('w')"),
        sr._has_balanced_path_mutation("Path('a/b').write_text('x')"), sr._has_balanced_path_mutation("Path('a/b').read_text()"),
        sr._has_balanced_path_mutation("Path('a'"),
        sr.resolve_ast_literals(tree.body[1].value, sym), sr.resolve_ast_literals(tree.body[2].value, sym),
        sr.resolve_ast_literals(tree.body[3].value, sym), sr.resolve_ast_literals(tree.body[5].value, sym),
        sr.resolve_ast_literals(tree.body[6].value, sym), "scripts" in sr.collect_resolved_ast_hints(tree.body[1].value, sym),
        sr.has_unsafe_dynamic_ast(tree.body[5].value, sym), sr.has_unsafe_dynamic_ast(tree.body[1].value, sym),
    ]
    assert sr_got == [True, False, True, False, True, True, False, True, True, True, True, False, True, ["scripts/a.py"], ["scripts/b.py"], ["a.py", "b.py"], ["x.py", "y.py"], ["scripts/c.py"], True, True, False]

    unwrapped = sp._unwrap_shell_subcommands('powershell -Command "cmd /c \'echo x > scripts/z.py\'"')
    sp_chk = [
        sp._has_unquoted_ps_backtick_obfuscation("p`y`t`h`o`n -V"), sp._has_unquoted_ps_backtick_obfuscation("echo 'a`b' \"c`d\""),
        sp._deobfuscate_ps_backticks("p`y`t`h`o`n 'a`b'"),
        sp._extract_redirection_targets("echo hi > scripts/a.py 2>&1 && cmd >> .staging/b.txt"),
        sp._extract_redirection_targets("echo 'a > b' >= 1 -> 2 > "), sp._tokenize_shell_tokens("echo 'unclosed"),
        sp._split_shell_segments("echo 1 2>&1 | findstr 1; dir && echo ok || echo err"),
        any("scripts/z.py" in item for item in unwrapped),
        sp._extract_output_flag_targets_segment('py x.py --output=a.txt --out "b.txt" --output'), sp._extract_output_flag_targets("rg -o pat file.py"),
        sp._extract_output_flag_targets_segment("pytest -o log_file=scripts/out.log -o filterwarnings=ignore"),
        sp._extract_archive_targets_segment("7z x a.zip -o.staging/out"),
        sp._extract_archive_targets_segment('python -c "shutil.unpack_archive(\'a.zip\', extract_dir=\'.staging/d\')"'),
        sp._extract_archive_targets_segment("tar -xf a.tar -C scripts"), sp._extract_archive_targets_segment("unzip a.zip -d.staging/u"),
        sp._extract_archive_targets_segment("Expand-Archive a.zip dest_dir"),
        sp._extract_redirection_targets_single('echo "x" > "scripts/f \\"1\\".py" >= 1'),
    ]
    assert sp_chk == [
        True, False, "python 'a`b'", ["scripts/a.py", ".staging/b.txt"], ["__empty_redirect__"], None,
        ["echo 1 2>&1", "findstr 1", "dir", "echo ok", "echo err"], True, ["a.txt", "b.txt", "__empty_redirect__"],
        [], ["scripts/out.log"], [".staging/out"], [".staging/d"], ["scripts"], [".staging/u"], ["dest_dir"], ['scripts/f "1".py'],
    ]


def test_g2_c026_z2_and_l0_branches(tmp_path: Path, isolated_nk_env: Path) -> None:
    """C-026: Cover pre_invocation anchor metadata, WAL/cooldown guards, and L0 signed one-shot gate."""
    from _internal.nk_hook_gate import pre_invocation_anchors as pia

    repo = _make_g2_repo(tmp_path)
    hooks_dir = str(isolated_nk_env / "nk_hooks_env" / "nk_hooks")
    os.makedirs(hooks_dir, exist_ok=True)
    l0_key_p = tmp_path / "l0_z2_hmac.key"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(l0_key_p))
        assert pia._parse_anchor_iso_ts({"timestamp": "2026-11-26T10:00:00Z"}) is not None
        assert (pia._parse_anchor_iso_ts({"timestamp_ns": 1000}) is not None, pia._parse_anchor_iso_ts({"timestamp_ns": True})) == (True, None)

        (repo / "nk_tracking" / "sessions" / "cid_z2").mkdir(parents=True, exist_ok=True)
        _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_z2" / "session_anchor.jsonl", {"milestone_id": "NK-ACS-AUTO", "turn": 2})
        _append_jsonl(
            repo / "nk_tracking" / "anchor" / "session_anchor.jsonl",
            {"event": "OTHER", "milestone_id": "X"},
            {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-PROMO-Z2", "conversation_id": "other", "turn": 4, "timestamp": "2026-11-26T11:00:00Z"},
        )
        assert pia._read_anchor_meta([str(repo)], {}, conv_id="cid_z2", default_turn=0) == ("NK-PROMO-Z2", 2)

        (repo / ".wal").mkdir(parents=True, exist_ok=True)
        (repo / ".wal" / "z2.wal").write_text("1", encoding="utf-8")
        assert pia._has_active_wal([str(repo)]) is True
        tp = tmp_path / "tp_l0.jsonl"
        _append_jsonl(tp, {"type": "USER_INPUT", "content": "modifica scripts/a.py"})
        state: Dict[str, Any] = {"compaction_epoch": 1, "z2_last_spawn_epoch": 1, "z2_last_spawn_ts": time.time()}
        pia._maybe_spawn_z2([str(repo)], str(tp), "cid_z2", {}, state)
        l0_msg = pia._check_l0_gate_one_shot(str(tp), "cid_z2", hooks_dir, state, 1)
        assert l0_msg is not None and "[RULE-00.6-ENFORCE]" in l0_msg
        assert pia._check_l0_gate_one_shot(str(tp), "cid_z2", hooks_dir, state, 1) is None

        gate_f = Path(hooks_dir) / "l0_gate_cid_z2.json"
        gate_f.write_text(json.dumps({"turn_prompt_sha256": state["enforced_prompt_sha256"]}), encoding="utf-8")
        l0_unsigned = pia._check_l0_gate_one_shot(str(tp), "cid_z2", hooks_dir, state, 2)
        assert l0_unsigned is not None and "[RULE-00.6-ENFORCE]" in l0_unsigned
        pia.write_signed_l0_gate(str(gate_f), {"turn_prompt_sha256": state["enforced_prompt_sha256"]}, repo_root=str(repo), conv_id="cid_z2", key_path=str(l0_key_p))
        assert pia._check_l0_gate_one_shot(str(tp), "cid_z2", hooks_dir, state, 3, root=str(repo)) is None


def test_g2_c027_ast_risk_and_cli_handlers_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """C-027: Cover ast_risk_and_capsule scoring/capsules and transcript/CLI resolution."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc

    repo = _make_g2_repo(tmp_path)
    (repo / "nk_tracking" / "memory").mkdir(parents=True, exist_ok=True)
    (repo / "nk_tracking" / "memory" / "tier1_active_capsule.json").write_text(
        json.dumps({"lessons": [{"lesson": "Zero-mock"}], "domains": {"DOM-01": {"total_tokens": 50, "context": "long"}}}), encoding="utf-8",
    )
    stub = SimpleNamespace(workspace_root=repo, staging_dir=repo / ".staging", MODE_C_MAX_LOC=150, _diff_changed_lines=arc.diff_changed_lines_impl)
    stub.load_prewarmed_capsule = lambda compact=False: arc.load_prewarmed_capsule_impl(stub, compact=compact)
    stub.format_compact_env_capsule = lambda: arc.format_compact_env_capsule_impl(stub)

    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "g2" / "scripts" / "pkg" / "a.py").write_text("X = 1\nY = 2\n", encoding="utf-8")
    assert arc.estimate_changed_loc_impl(stub, files=[".staging/lanes/g2/scripts/pkg/a.py"]) == 1
    assert arc.compute_ast_risk_score_impl(stub, "def f():\n if x:\n  for i in r:\n   pass\n", "a.py")["recommended_mode"] == "mode_c"
    assert arc.compute_ast_risk_score_impl(stub, "def bad(:\n", "a.py")["risk_score"] == 1.0
    assert arc.compute_ast_risk_score_impl(stub, "\n".join(["line"] * 320), "README.md")["recommended_mode"] == "mode_a"
    assert "context" not in stub.load_prewarmed_capsule(compact=True)["domains"]["DOM-01"]
    assert "context" in stub.load_prewarmed_capsule(compact=False)["domains"]["DOM-01"]
    (repo / "nk_tracking" / "memory" / "tier1_active_capsule.json").write_text(
        json.dumps({"domains": {"DOM-01": {"total_tokens": 1, "context": "x"}, "DOM-02": {"total_tokens": 0, "context": "y"}, "DOM-BAD": "bad"}}), encoding="utf-8",
    )
    cap_edge = stub.load_prewarmed_capsule(compact=True)["domains"]
    assert (set(cap_edge), "context" not in cap_edge["DOM-01"]) == ({"DOM-01"}, True)
    assert "<env_capsule>" in stub.format_compact_env_capsule()
    assert "[NK-VIBE-SPRINT-SPEC" in arc.generate_inline_micro_spec_impl(stub, "scripts/a.py", "fix bug", {"risk_score": 0.1, "loc": 5, "max_depth": 1})

    tp = tmp_path / "v_tp.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>skip</CONTEXT_SUMMARY>"}, {"role": "user", "content": [{"text": "ultima richiesta"}]})
    assert arc._read_tail_user_input(tp) == "ultima richiesta"
    (repo / "prompt.txt").write_text("da file", encoding="utf-8")
    assert arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file="prompt.txt", stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[]), repo) == "da file"
    monkeypatch.setattr(sys, "stdin", io.StringIO("da stdin"))
    assert arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=True, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[]), repo) == "da stdin"
    assert arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[], meta_prompt_gate=True, transcript=str(tp), conversation_id=None), repo) == "ultima richiesta"


def test_post_v4_b3_b6_cli_staging_and_tensor_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-025] Copre guardie CLI staging-dir 2PC e parsing --input tensor_rsi."""
    from _internal.nk_common.lane_registry import register_lane, release_lane
    from _internal.nk_hook_gate import lane_write_guard as gh4

    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "nk_par_b36"))
    repo = _make_g2_repo(tmp_path)
    ext = lambda _w, r: [r]
    register_lane(repo, "lane_a", "cid_a")
    register_lane(repo, "lane_b", "cid_b")
    try:
        for flag in ("--promote-staging", "--commit-train", "--quarantine-staging", "--consolidate-sublanes"):
            den = gh4.check_cli_conv_id_and_lane_ownership(f"python scripts/win32_2pc_engine.py {flag} --staging-dir .staging/lanes/lane_b", repo, "cid_a", ext)
            assert den["reason_code"] == "LANE_OWNERSHIP_DENIED", flag
        assert gh4.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --promote-staging --stage-dir .staging/lanes/../lanes/lane_b", repo, "cid_a", ext)["reason_code"] == "LANE_OWNERSHIP_DENIED"
        assert gh4.check_cli_conv_id_and_lane_ownership("python scripts/win32_2pc_engine.py --promote-staging --staging-dir .staging/lanes/lane_a", repo, "cid_a", ext) == {}

        inp_ok_f = tmp_path / "claim_ok.json"
        inp_ok_f.write_text('{"child_cid":"cid_a","claim_secret":"sec"}', encoding="utf-8")
        got = [
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-register --input \'{"owner_cid":"cid_b"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-register --input \'{"parent_cid":"cid_b"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input '{bad'", repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"refresh":true,"child_cid":"cid_a"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"child_cid":"cid_other"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-release --input \'{"lane_id":"lane_b"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input missing_file.json", repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"child_cid":"cid_a","claim_secret":"sec"}\'', repo, "cid_a", ext),
            gh4.check_cli_conv_id_and_lane_ownership(f'python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input "{inp_ok_f}"', repo, "cid_a", ext),
        ]
        assert got == ["LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", {}, {}]
    finally:
        release_lane(repo, "lane_a", None, force=True)
        release_lane(repo, "lane_b", None, force=True)


def test_post_v4_extra_mutation_killers(tmp_path: Path) -> None:
    """[C-022][C-025] Killers W0 su ast_alias_guard, lane_write_guard/shell_tokenize e ast_inline_guard."""
    from _internal.nk_hook_gate import ast_alias_guard as aag, ast_inline_guard as aig, lane_write_guard as ghv4, shell_tokenize as st

    repo = _make_min_repo(tmp_path, "hub")
    _, open_al, env_al = aag.collect_ast_extra_aliases(ast.parse("from io import open as io_op, BytesIO\nfrom nt import path as nt_p, environ as nt_ev"))
    _, empty_err = ghv4._parse_tensor_input_json("", [tmp_path])
    j_err = "reparse_point_input:non_win32"
    if sys.platform == "win32":
        import _winapi
        j_tgt, j_inp = tmp_path / "j_tgt", tmp_path / "j_inp"
        j_tgt.mkdir()
        (j_tgt / "x.json").write_text('{"ok": true}', encoding="utf-8")
        _winapi.CreateJunction(str(j_tgt), str(j_inp))
        try:
            _, j_err = ghv4._parse_tensor_input_json(str(j_inp / "x.json"), [tmp_path])
        finally:
            os.rmdir(str(j_inp))

    t_path = ast.parse("p = Path('scripts/a.py')\np.replace('a', 'b')\n")
    got = [
        "bytesio" not in open_al, "io_op" in open_al, "nt_p" not in env_al, "nt_ev" in env_al,
        empty_err, j_err.startswith("reparse_point_input:"),
        (aig.inspect_python_source_mutations('from . import rel_mod\nopen("scripts/a.py", "w")', repo) or {}).get("decision"),
        (aig.inspect_python_source_mutations('from other_pkg import gettempdir\nopen(gettempdir() + "/x.py", "w")', repo) or {}).get("decision"),
        aig.inspect_python_source_mutations('from tempfile import gettempdir\nopen(gettempdir() + "/ok.txt", "w")', repo),
        aig._has_real_staging_or_tempfile_expr(ast.parse("tempfile.gettempdir() + '/a.txt'", mode="eval").body, None, None, set()),
        aig._has_real_staging_or_tempfile_expr(ast.parse("other.gettempdir() + '/a.txt'", mode="eval").body, None, None, set()),
        aag.is_benign_str_replace_call(t_path.body[1].value, "p", "replace", {"p": [t_path.body[0].value]}, {"os"}, {"shutil"}, {"path"}),  # type: ignore[arg-type]
        aag._collect_string_hints(ast.parse("x = 123")),
        aig._is_target_write_allowed("", repo), aig._is_target_write_allowed("C:/tmp/a.txt:evil", repo),
        aig._has_protected_non_staged_hint(["../evil"]), aig._has_protected_non_staged_hint([".staging/scripts/ok.py"]),
        st.check_unbalanced_quotes_fail_closed(None),  # type: ignore[arg-type]
    ]
    assert got == [True, True, True, True, "empty_tensor_input", True, "deny", "deny", None, True, False, False, ["x"], True, False, True, False, None]


def test_gt14_w0_gate_oracle_lock_and_importlib_sinks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """GT-14 W0-P0: Verify oracle-lock freeze/holdout/saw_python_c, __import__/importlib sinks e pregate parity."""
    from _internal.nk_hook_gate import ast_inline_guard as aig, target_classifier as tc

    repo = _make_min_repo(tmp_path)
    temp_dir = tmp_path / "gt14_temp"
    temp_dir.mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(temp_dir))
    monkeypatch.setenv("TMP", str(temp_dir))

    cmd_chk = [
        tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock freeze --target tests; echo verify", repo)["decision"],
        tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock create; echo verify", repo)["decision"],
        tc._classify_protected_target("", 'Set-Content %TEMP%\\note.txt "ok"; rg "foo" .agents/', repo),
        tc._classify_protected_target("", 'Set-Content %TEMP%\\note.txt "ok"; python scripts/nk_transcript_tools.py oracle-lock verify', repo),
        tc._classify_protected_target("", 'python -c "print(1)"; Set-Content .agents/AGENTS.md "evil"', repo)["decision"],
        tc._classify_protected_target("", 'python -c "print(1)"; Set-Content oracle_lock.json "evil"', repo)["decision"],
        tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock --target tests freeze", repo)["decision"],
        tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock --target tests_holdout_lock create", repo)["decision"],
        tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock freeze --target holdout", repo)["decision"],
        tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock --target tests verify", repo),
    ]
    assert cmd_chk == ["deny", "deny", {}, {}, "deny", "deny", "deny", "deny", "deny", {}]

    for sink_deny in (
        "__import__('os').system('dir')",
        "import builtins\ngetattr(builtins, '__import__')('os')",
        "import importlib\nimportlib.import_module('os')",
        "import importlib\nimportlib.reload(mod)",
        "import importlib.util as iu\niu.spec_from_file_location('m', 'a.py')",
        "from importlib.util import module_from_spec as mfs\nmfs(spec)",
        "import importlib\ngetattr(importlib, 'import_module')('os')",
    ):
        assert (aig.inspect_python_source_mutations(sink_deny, repo) or {}).get("decision") == "deny", sink_deny

    (temp_dir / "imp_evil.py").write_text("import importlib\nimportlib.import_module('os')\n", encoding="utf-8")
    (temp_dir / "dunder_evil.py").write_text("__import__('os')\n", encoding="utf-8")
    assert tc._classify_protected_target("", "python %TEMP%\\imp_evil.py", repo)["decision"] == "deny"
    assert tc._classify_protected_target("", "python %TEMP%\\dunder_evil.py", repo)["decision"] == "deny"

    hg = load_nk_script_module("nk_hook_gate")
    ns = hg._parse_hook_cli_args(["write-gate", "--event=PreToolUse", "--native-contract", "--project-root", str(repo)])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": "read_file", "tool_input": {"path": "scripts/pkg/a.py", "command": "echo hi"}})))
    assert hg._try_pregate_ro_allow(ns) is None
    assert hg.evaluate_pre_tool_use({"tool_name": "read_file", "tool_input": {"path": "scripts/pkg/a.py", "CodeContent": "x"}}, project_root=repo)["decision"] == "deny"


def test_g2_c023_path_safety_canonical_and_reparse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-021][C-023] Copre path_safety: canonical/UNC, safe temp marker, ADS, reparse escape, sanitize."""
    from _internal.nk_hook_gate import path_safety as ps

    repo = _make_min_repo(tmp_path)
    monkeypatch.setenv("TEMP", str(tmp_path / "sys_tmp"))
    ws_parent = tmp_path / "ws_parent"
    (ws_parent / "NK_Hub" / "scripts").mkdir(parents=True)
    unc_c = ps._canonical_path(f"\\\\?\\{tmp_path / 'nonexistent' / 'leaf.txt'}")
    orig_rp = ps.os.path.realpath
    with monkeypatch.context() as mp:
        mp.setattr(ps.os.path, "realpath", lambda s, **_kw: s)
        unc_net = ps._canonical_path("\\\\?\\UNC\\srv\\share\\f.txt").as_posix().startswith("//srv/share")
        mp.setattr(ps.os.path, "realpath", lambda s, **kw: (_ for _ in ()).throw(OSError("rp")) if not kw else orig_rp(s, **kw))
        fb_name = ps._canonical_path(tmp_path / "fb.txt").name

    junc_esc = True
    if sys.platform == "win32":
        import _winapi
        repo_j, ext_dir = tmp_path / "repo_j", tmp_path / "outside_dir"
        (repo_j / ".staging").mkdir(parents=True)
        ext_dir.mkdir()
        junc = repo_j / ".staging" / "esc_link"
        _winapi.CreateJunction(str(ext_dir), str(junc))
        try:
            junc_esc = ps._has_ancestor_reparse_escape(".staging/esc_link/x.py", repo_j)
        finally:
            os.rmdir(str(junc))

    san = ps._sanitize_staged_tokens_in_cmd("cp scripts/.staging/a.py .staging/ok.py && echo %temp%\\a.txt > appdata/local/temp/b.log")
    san2 = ps._sanitize_staged_tokens_in_cmd("cp .staging/../scripts/a.py .staging/lanes/CON/x.py && echo %temp%/../a.txt appdata/local/nk_hub/k.key")
    got = [
        ps._deny_online_readonly()["reason_code"], ps._is_safe_temp_marker_path(f"{(tmp_path / 'sys_tmp').as_posix().lower()}/note.txt"),
        ps._is_safe_temp_marker_path("c:/repo/scripts/a.py"), ps._is_safe_temp_marker_path("scripts/appdata/local/temp/x.txt"),
        ps._has_ntfs_ads_stream("C:\\repo\\file.txt:evil"), ps._has_ntfs_ads_stream("C:\\repo\\file.txt"),
        ps._has_ntfs_ads_stream("\\\\?\\UNC\\srv\\share\\a.txt:ads"), ps._has_ntfs_ads_stream("${env:TEMP}/a.txt"),
        unc_c.name, unc_net, ps._resolve_effective_hub_root(repo) == repo.resolve(),
        ps._resolve_effective_hub_root(ws_parent) == ps._canonical_path(ws_parent / "NK_Hub"),
        ps._resolve_target_path(".staging/ok.py", repo) == (repo / ".staging" / "ok.py").resolve(),
        ps._has_ancestor_reparse_escape(".staging/ok.py", repo), ps._has_ancestor_reparse_escape("", repo), junc_esc,
        ps._is_forbidden_staged_subpath("NK Proget/Online/a.py"), ps._is_valid_external_staging_path(repo / ".staging" / "a.py"),
        "__staged_safe__" in san, "__temp_safe__" in san, "scripts/.staging/a.py" in san,
        ".staging/../scripts/a.py" in san2, ".staging/lanes/CON/x.py" in san2, "appdata/local/nk_hub/k.key" in san2,
        fb_name, ps._is_protected_local_appdata_nk_path("C:/Users/u/AppData./Local /nk_hub/x"), ps._is_protected_local_appdata_nk_path("C:/Users/u/AppData./Other/nk_hub/x"),
    ]
    assert got == ["NK_PROGET_ONLINE_READONLY", True, False, False, True, False, True, False, "leaf.txt", True, True, True, True, False, False, True, True, False, True, True, True, True, True, True, "fb.txt", True, False]


def test_g2_c023_path_safety_staging_and_mcp_classifier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-021][C-023] Copre path_safety (staging/redir/diagnostics/whitelist) e mcp_classifier base."""
    from _internal.nk_hook_gate import orchestration_gate as mc, path_safety as ps

    repo = _make_min_repo(tmp_path, "NK_Hub")
    monkeypatch.setenv("TEMP", str(tmp_path / "sys_tmp"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "la"))
    sys_tmp = Path(tempfile.gettempdir())
    ws = tmp_path / "ws_bridge"
    hub = ws / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    bridge_agents = ws / ".staging" / ".agents" / "AGENTS.md"
    bridge_agents.parent.mkdir(parents=True)
    (tmp_path / "NK Proget" / "Locale" / "Demo").mkdir(parents=True)
    loc_stg = tmp_path / "NK Proget" / "Locale" / "Demo" / ".staging" / "ok.py"
    loc_rpt = tmp_path / "NK Proget" / "Locale" / "Demo" / "nk_tracking" / "reports_and_briefs" / "r.md"

    ps_chk = [
        ps._is_valid_staging_path((repo / ".staging" / "a.py").resolve(), repo), ps._is_valid_staging_path((repo / ".staging").resolve(), repo),
        ps._is_valid_staging_path((repo / "scripts" / "a.py").resolve(), repo), ps._is_valid_staging_path(bridge_agents, hub),
        ps._is_valid_staging_path(tmp_path / "NK Proget" / "Online" / ".staging" / "a.py", hub),
        ps._is_valid_staging_path(repo / ".staging" / "lanes" / "CON" / "a.py", repo),
        ps._is_valid_staging_path(tmp_path / "la" / "nk_hub" / ".staging" / "a.py", repo), ps._is_valid_staging_path(loc_stg, repo),
        ps._is_safe_redirection_target("nul", repo), ps._is_safe_redirection_target("/dev/null", repo),
        ps._is_safe_redirection_target(".staging/out.log", repo), ps._is_safe_redirection_target("nk_diagnostics/out.log", repo),
        ps._is_safe_redirection_target("%temp%/nk_diagnostics/out.log", repo), ps._is_safe_redirection_target(str(sys_tmp / "nk_g2_probe.log"), repo),
        ps._is_safe_redirection_target("scripts/evil.py", repo), ps._is_safe_redirection_target("C:/tmp/out.txt:ads", repo),
        ps._is_safe_redirection_target("__empty_redirect__", repo), ps._is_safe_redirection_target("$env:UNKNOWN/out.log", repo),
        ps._is_safe_diagnostics_redir("scripts/nk_diagnostics/x.log", "scripts/nk_diagnostics/x.log", repo),
        ps._is_safe_diagnostics_redir("other/nk_diagnostics/x.log", "other/nk_diagnostics/x.log", repo),
        ps._is_rel_parts_whitelisted(("nk_sandbox_1", "out.py")), ps._is_whitelisted_outside_staging(loc_rpt, repo),
        ps._is_whitelisted_outside_staging(tmp_path / "NK Proget" / "Online" / "a.py", hub),
    ]
    assert ps_chk == [True, True, False, True, False, False, False, True, True, True, True, True, True, True, False, False, False, False, False, None, True, True, False]

    mc_chk = [
        mc._extract_mcp_candidate_paths({"url": "https://example.com", "uri": "file:///G:/NK_Hub/scripts/a.py", "path": ".staging/ok.txt"}),
        mc._classify_mcp_tool_call({}, repo)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "fs", "ToolName": "write_file", "Arguments": {"path": ".staging/x.txt"}}, repo)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "google-docs-mcp", "ToolName": "read_google_doc", "Arguments": {}}, repo),
        mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": "NK Proget/Online/a.py"}}, repo)["reason_code"],
        mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": str(repo / ".staging" / "ok.txt")}}, repo),
    ]
    assert mc_chk == [["G:/NK_Hub/scripts/a.py", ".staging/ok.txt"], "deny", "deny", {}, "NK_PROGET_ONLINE_READONLY", {}]


def test_g2_json_io_stdin_temp_pipe_and_stop_retry_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-023][W_D2] Copre json_io (stdin/temp/reparse/notes/EX-14 pipe), anchor_sync e stop_retry cap."""
    from _internal.nk_hook_gate import integrity_and_fasttrack as ias, json_io as jio, stop_evidence as sec

    def _pipe_err() -> bytes:
        raise OSError("pipe")

    def _head_err(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError("corrupt")

    stubs = (None, SimpleNamespace(isatty=lambda: True), io.StringIO("   "), io.StringIO("{broken"), io.StringIO("[1, 2]"), io.StringIO('\ufeff{"a": 1}'), SimpleNamespace(buffer=SimpleNamespace(read=_pipe_err)), SimpleNamespace(buffer=io.BytesIO(b'{"b": 2}')))
    stdin_vals = []
    for stub in stubs:
        monkeypatch.setattr(sys, "stdin", stub)
        stdin_vals.append(jio._read_stdin_payload_ex())
    exp_stdin = (({}, False), ({}, False), ({}, False), ({}, True), ({}, True), ({"a": 1}, False), ({}, False), ({"b": 2}, False))
    assert tuple(stdin_vals) == exp_stdin

    arr_f, bad_f = tmp_path / "arr.json", tmp_path / "bad.json"
    arr_f.write_text("[1, 2]", encoding="utf-8")
    bad_f.write_text("{oops", encoding="utf-8")
    lf_f, crlf_f = tmp_path / "lf.txt", tmp_path / "crlf.txt"
    lf_f.write_bytes(b"a\nb\n")
    crlf_f.write_bytes(b"a\r\nb\r\n")
    pn = "# Title\n\n## [2.0] New\n- line1\n## [1.0] Old\n- line0\n"
    got_notes = [jio._read_json_safe(arr_f), jio._read_json_safe(bad_f), jio._sha256_file(lf_f) == jio._sha256_file(crlf_f), "[2.0] New" in jio._extract_first_section(pn), jio._extract_first_section("plain\nlines\nonly"), jio._extract_historical_headers(pn)]
    exp_notes = [None, None, True, True, "plain\nlines\nonly", ["## [2.0] New", "## [1.0] Old"]]
    assert got_notes == exp_notes

    for k in ("NK_HOOKS_TEMP_DIR", "TEMP", "TMP", "TMPDIR", "NK_CONVERSATION_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "custom" / "nk_hooks"))
    if sys.platform == "win32":
        import _winapi
        tgt, junc = tmp_path / "j_tgt", tmp_path / "j_link"
        tgt.mkdir()
        _winapi.CreateJunction(str(tgt), str(junc))
        try:
            assert jio._is_path_reparse_point(junc) is True
            jio._write_json_atomic_str(str(junc / "blocked.json"), {"x": 1})
            assert not (tgt / "blocked.json").exists()
        finally:
            os.rmdir(str(junc))

    repo = _make_min_repo(tmp_path)
    monkeypatch.setattr(ias, "read_commit_train_head", _head_err)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "wd2_h" / "nk_hooks"))
    retry_f = Path(jio._get_hooks_temp_dir_str()) / "stop_retry_cid_cap.json"
    jio._write_json_atomic_safe(retry_f, {"count": sec._MAX_STOP_RETRIES})
    rc = sec._emit_stop_warn_or_retry(SimpleNamespace(shadow=False, enforce_stop=True, native_contract=True, event="Stop"), retry_f, "h1", "warn", jio._read_json_safe, jio._write_json_atomic_safe, jio._is_path_reparse_point, jio._log_shadow_decision, "cid_cap")
    got_pipe = [
        jio._get_hooks_temp_dir_str().lower().endswith("nk_hooks"), jio._resolve_conv_id("", {}).startswith("default_"),
        jio._is_path_reparse_point(tmp_path / "missing_file.json"),
        jio._wait_win_pipe_data(1, SimpleNamespace(PeekNamedPipe=lambda _h, _n: (4, 4)), 50.0),
        jio._wait_win_pipe_data(1, SimpleNamespace(PeekNamedPipe=lambda _h, _n: (0, 0)), 12.0),
        jio._is_win_pipe_empty(-1), ias.attach_commit_train_anchor_fields(repo, {"k": 1})["commit_train_seq"],
        rc, not retry_f.exists(), "stop_retry cap=" in capsys.readouterr().out,
    ]
    exp_pipe = [True, True, False, False, True, False, -1, 0, True, True]
    assert got_pipe == exp_pipe


def test_g2_json_io_payload_args_fasttrack_and_shadow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-023] Copre json_io: atomic JSON, tool identity/args, readonly safety, fasttrack streak e shadow log."""
    from _internal.nk_hook_gate import json_io as jio

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "hooks_tmp"))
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

    got = [
        "hooks_tmp" in jio._get_hooks_temp_dir_str().lower(), jio._resolve_conv_id("", {"conversation_id": "cid_p"}),
        jio._resolve_conv_id("cid_cli", {"conversation_id": "cid_p"}), jio._read_json_safe(target),
        jio._read_json_safe(tmp_path / "missing.json"), name, jio._extract_args_dict({}, tc),
        jio._extract_args_dict({"extra": 1}, {"arguments": "{bad_json"}), ro_checks,
        jio._write_probe_record("cid_p", "PostToolUse", {"tool_name": "read_file"}), bad_streak,
        "ephemeralMessage" in ephem, jio._read_fasttrack_streak("cid_p"),
        jio._update_fasttrack_streak("cid_p", {"tool_name": "read_file"})["streak"],
        jio._update_fasttrack_streak("cid_p", {"tool_name": "write_to_file", "reset": True}),
        jio._read_fasttrack_streak("cid_p"),
        len((Path(jio._get_hooks_temp_dir_str()) / "shadow_cid_p.jsonl").read_text(encoding="utf-8").splitlines()),
    ]
    assert got == [True, "cid_p", "cid_cli", {"k": 1}, None, "read_file", {"path": "a.py"}, {"extra": 1}, (True, True, True, True, True, False), {}, 0, True, 33, 33, {}, 0, 3]


def test_g2_acs_constants_and_l0_exempt_rules(tmp_path: Path) -> None:
    """[C-026][C-028][C-083] Copre pre_invocation_state/anchors (_safe_int_val, thresholds/profile) e pre_invocation_l0."""
    from _internal.nk_hook_gate import pre_invocation_anchors as fg_anc, pre_invocation_l0 as l0, pre_invocation_state as fg_const

    fg_const._warn_stderr("TEST_TAG", "detail")
    d = tmp_path / "safe_d"
    d.mkdir()
    f = d / "ok.json"
    f.write_text("{}", encoding="utf-8")
    bad_dir = tmp_path / "bad_cfg" / "nk_genome" / "configs"
    bad_dir.mkdir(parents=True)
    (bad_dir / "saturation_thresholds.json").write_text("{bad_json", encoding="utf-8")
    bad_doc = fg_anc._load_parsed_thresholds_doc([str(tmp_path / "bad_cfg")])
    (bad_dir / "saturation_thresholds.json").write_text(json.dumps({"autonomous_context_shield": {"z1_tokens": 90_000, "cooldown_s": 12.5}}), encoding="utf-8")
    res = fg_anc._load_acs_thresholds([str(tmp_path / "bad_cfg")], profile="unknown")
    merged = fg_anc._merge_profile_acs({"autonomous_context_shield": {"z1_tokens": 100}, "profiles": {"custom": {"autonomous_context_shield": {"z1_tokens": 200}}}}, "custom")
    got = [
        fg_const._safe_int_val(42, 10, min_val=5), fg_const._safe_int_val("42", 10, min_val=5),
        fg_const._safe_int_val(True, 10, min_val=1), fg_const._safe_int_val(0, 10, min_val=1),
        fg_const._is_reparse_or_symlink(d), fg_const._is_safe_dir(str(d)), fg_const._is_safe_dir(str(tmp_path / "missing_d")),
        fg_const._stat_safe_file(str(f)) is not None, bool(fg_const._is_safe_file(str(f))), fg_const._is_safe_file(str(d)),
        fg_anc._merge_profile_acs({}, "generation"), merged, bad_doc, res["z1_tokens"], res["cooldown_s"], res["fallback_steps"]["z1"],
        l0._is_unprohibited_write_line("Non devi scrivere; modifica il file"), l0._is_unprohibited_write_line("Non modificare nessun file."),
        l0._is_imperative_line("rm -rf /tmp/x", True), l0._is_imperative_line("rm -rf /tmp/x", False),
        l0._strip_xml_wrapper_fast("<SYSTEM_MESSAGE>m</SYSTEM_MESSAGE><USER_REQUEST>ciao</USER_REQUEST>"),
        l0._is_env_capsule_exempt("<env_capsule>contesto ok</env_capsule>", "<env_capsule>contesto ok</env_capsule>"),
        l0._is_env_capsule_exempt("<env_capsule>set-content a.py</env_capsule>", "<env_capsule>set-content a.py</env_capsule>"),
        l0._is_diretto_exempt("!diretto verifica stato", "!diretto verifica stato"),
        l0._is_diretto_exempt("!diretto modifica a.py", "!diretto modifica a.py"),
        l0._is_l0_exempt_fast("genera handoff passivo"), l0._is_l0_exempt_fast("/compact"),
        l0._extract_user_from_line("bad json"), l0._extract_user_from_line('{"type": "USER_INPUT", "content": "<USER_REQUEST>ok</USER_REQUEST>"}'),
    ]
    exp = [42, 10, 10, 10, False, True, False, True, True, None, None, {"z1_tokens": 200}, None, 90_000, 12.5, 150, True, False, False, True, "ciao", True, False, True, False, True, True, "", "ok"]
    assert got == exp


def test_g2_target_classifier_runner_and_ast_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-021][C-022][C-024][C-029] Copre target_classifier e shell_ast_paths (-m modules, temp script, .ps1)."""
    from _internal.nk_hook_gate import shell_parser as sap, target_classifier as tc

    repo = _make_min_repo(tmp_path)
    tdir = tmp_path / "win_tmp"
    tdir.mkdir()
    monkeypatch.setenv("TEMP", str(tdir))
    (tmp_path / "NK Proget" / "Online" / "app").mkdir(parents=True)
    non_tmp_repo = Path("G:/Il mio Drive/Antigravity/NK_Hub")
    tc_got = [
        tc._find_seg_python_script("python -B -u NK_Hub/scripts/platform_runner.py --json")[2],
        tc._invoked_safe_runner_basename("python scripts/win32_2pc_engine.py --check"),
        "NK_Hub/scripts/platform_runner.py" not in tc._strip_invoked_python_script_path("python NK_Hub/scripts/platform_runner.py --json"),
        tc._is_temp_root_path(str(tdir)), tc._segment_targets_temp_isolated("pytest --rootdir=" + str(tdir).lower(), str(tdir).lower()),
        tc._classify_isolated_pytest_violation("pytest tests/test_g0_fast.py", "pytest tests/test_g0_fast.py", non_tmp_repo)["decision"],
        tc._classify_isolated_pytest_violation("python scripts/platform_runner.py --pytest-isolated", "python scripts/platform_runner.py --pytest-isolated", non_tmp_repo),
        tc._segments_cd_into_online('cd "NK Proget/Online/app" && echo hi', repo),
        tc._segments_cd_into_online("cd .staging && echo hi", repo),
        tc._classify_resolved_file_target(repo / ".staging" / "ok.py", repo),
        tc._classify_resolved_file_target(repo / "scripts" / "evil.py", repo)["decision"],
        tc._classify_resolved_file_target(repo / "tests" / "test_x.py", repo)["decision"],
        tc._check_cmd_early_blocks("echo %TEMP%", "echo %TEMP%", repo),
        tc._classify_protected_target("", "rg NK_HUB NK_Hub/", repo), tc._classify_protected_target("", "Set-Content .staging/ok.py x", repo),
        tc._classify_protected_target("", "Set-Content .agents/AGENTS.md x", repo)["decision"],
        tc._classify_protected_target("", "Remove-Item scripts/tensor_rsi.py", repo)["decision"],
    ]
    assert tc_got == ["nk_hub/scripts/platform_runner.py", "win32_2pc_engine.py", True, True, True, "deny", None, True, False, {}, "deny", "deny", (None, False), {}, {}, "deny", "deny"]

    ps1_bad, ps1_ok = tdir / "bad.ps1", tdir / "ok.ps1"
    ps1_bad.write_text("powershell -EncodedCommand ZQBjAGgAbwA=\n", encoding="utf-8")
    ps1_ok.write_text("Get-Content scripts/a.py\n", encoding="utf-8")
    sap_got = [
        sap._has_unstaged_temp_script_targeting_protected(f'python "{tdir / "run.py"}" scripts/a.py', repo),
        sap._has_unstaged_temp_script_targeting_protected("python scripts/platform_runner.py --json", repo),
        sap._is_abs_temp_dir_path("relative/path.py"), sap._is_abs_temp_dir_path(str(tdir / "run.py")),
        sap._is_temp_or_scratch_script_token("%TEMP%\\run.py"), sap._is_temp_or_scratch_script_token(".staging/run.py"),
        sap._is_temp_or_scratch_script_token("scratch/run.py"), sap._is_temp_or_scratch_script_token("scripts/scratch/run.py"),
        sap._arg_targets_protected_outside_staging("--out=scripts/a.py", repo), sap._arg_targets_protected_outside_staging("NK Proget/Online/a.py", repo),
        sap._arg_targets_protected_outside_staging("NK Proget/Locale/App/.staging/a.py", repo), sap._arg_targets_protected_outside_staging("PATCH_NOTES.md", repo),
        sap._extract_python_m_target(["python", "-W", "ignore", "-m", "json.tool"], 0), sap._extract_python_m_target(["python", "-Bmzipfile"], 0),
        sap._is_python_m_targeting_protected(["python", "-m", "json.tool"], 0, repo),
        sap._is_python_m_targeting_protected(["python", "-m", "scripts.win32_2pc_engine"], 0, repo),
        sap._find_invoked_script_index(["python", "-B", "-u", "run.py"], 0, "python"),
        sap._inspect_temp_shell_script_content(str(ps1_bad), repo), sap._inspect_temp_shell_script_content(str(ps1_ok), repo),
    ]
    assert sap_got == [True, False, False, True, True, False, True, False, True, True, False, True, ("json.tool", 5), ("zipfile", 2), False, True, 3, True, False]


def test_g2_fast_shell_write_detector_ps_vars_and_flags() -> None:
    """[C-022][C-024] Copre shell_write_detector: PS vars, env tampering, override guards e seg indicators."""
    from _internal.nk_hook_gate import shell_write_detector as swd

    dummy = Path("C:/nk_dummy_swd")
    for seg_t in ("& Set-Content $target x", "Remove-Item $env:MY_VAR"):
        assert swd._ps_mutating_var_target_in_seg(seg_t) is True, seg_t
    for seg_f in ("Set-Content", "Set-Content $env:TEMP/x.txt x", "Set-Content $null x", "Get-Content $target", "echo 'unclosed"):
        assert swd._ps_mutating_var_target_in_seg(seg_f) is False, seg_f
    for env_bad in ("os.putenv('NK_LANE_ID','x')", "set NK_HOLDOUT_DIR=x", "cmd /c si Env:TEMP x"):
        assert swd._has_inline_governance_env_tampering(env_bad) is True, env_bad
    got = [
        swd._has_inline_governance_env_tampering('rg "NK_ALLOW_GOVERNANCE_OVERRIDE" scripts/'),
        swd._segment_has_write_indicator("x", "$env:PYTHONUTF8=1"),
        swd._segment_has_write_indicator("Set-Content a.txt x", "Set-Content a.txt x"),
        swd._segment_has_write_indicator("x", "importlib.import_module('os')"),
        swd._segment_has_write_indicator("x", "Expand-Archive a.zip b"),
        swd._segment_has_write_indicator("x", "[IO.File]::WriteAllText('a','b')"),
        swd._segment_has_write_indicator("x", "open('a.py', 'w')"),
        swd._segment_has_write_indicator("x", "Path('a.py').write_text('x')"),
        swd._has_non_redirection_write_indicator(""), swd._has_non_redirection_write_indicator("Remove-Item foo.py"),
        swd._has_non_redirection_write_indicator('powershell -c "Set-Content scripts/a.py x"'),
        swd._has_cmd_write_indicator("tar -xf a.tar -C scripts", dummy), swd._has_cmd_write_indicator("echo hi > .staging/ok.txt", dummy),
        swd._has_cmd_write_indicator("rg foo scripts/", dummy), swd._has_cmd_write_indicator("python run.py --output scripts/a.py", dummy),
        swd._is_authorized_governance_override_cmd("python scripts/win32_2pc_engine.py --allow-governance-override", dummy),
        swd._is_authorized_script_invocation("python scripts/win32_2pc_engine.py --allow-governance-override", dummy),
    ]
    assert got == [False, False, True, True, True, True, True, True, False, True, True, True, False, False, True, False, False]


def test_g2_stop_evidence_tokens_root_and_verify(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-076][C-026] Copre stop_evidence (tokens, epoch, iso, tail) e stop_evidence_cli root/verify."""
    from _internal.nk_hook_gate import stop_evidence as se, stop_evidence as sec

    hooks_tmp = tmp_path / "hooks_tmp"
    hooks_tmp.mkdir()
    monkeypatch.setenv("TEMP", str(hooks_tmp))
    tp = tmp_path / "tp.jsonl"
    empty_tok = se._stop_read_tokens_and_epoch(tp, "cid1")
    tp.write_text(json.dumps({"usage": {"input_tokens": 300, "cache_read_tokens": 25}}) + "\n", encoding="utf-8")
    toks, steps, epoch = se._stop_read_tokens_and_epoch(tp, "cid1")
    anc = tmp_path / "session_anchor.jsonl"
    anc_missing = se._stop_read_tail_dicts(anc)
    anc.write_text('{"seq": 1}\n{"seq": 2}\n', encoding="utf-8")
    anc_len = len(se._stop_read_tail_dicts(anc))
    anc.write_text('{"seq": 1}\n{corrupt\n', encoding="utf-8")
    repo = _make_g2_repo(tmp_path)
    hub_sub = tmp_path / "parent_ws" / "NK_Hub"
    (hub_sub / "scripts").mkdir(parents=True)
    retry_f = tmp_path / "retry_clean.json"
    retry_f.write_text('{"count": 3}', encoding="utf-8")
    plain_dir = tmp_path / "plain_only"
    plain_dir.mkdir(exist_ok=True)
    got = [
        se._stop_extract_tokens({"usage": {"input_tokens": 100, "cache_read_tokens": 50}}),
        se._stop_extract_tokens({"actual_context_tokens": 2000}),
        se._stop_extract_tokens({"usage": {"input_tokens": True, "cache_read_tokens": 10}}),
        se._stop_extract_tokens({"prompt_tokens": -5}),
        se._stop_is_verified_compaction({"source": "SYSTEM", "type": "COMPACTION"}),
        se._stop_is_verified_compaction({"source": "USER", "type": "COMPACTION"}),
        empty_tok, (toks, epoch, steps >= 0), se._stop_parse_iso_ns({"timestamp_ns": 1700000000000000000}),
        se._stop_parse_iso_ns({"ts": 1700000000}), se._stop_parse_iso_ns({"timestamp": "2026-01-01T00:00:00Z"}) > 0,
        se._stop_parse_iso_ns({"timestamp": "not-a-date"}), anc_missing, anc_len, se._stop_read_tail_dicts(anc),
        se._stop_is_batch_mutex_or_wal_busy([tmp_path]),
        sec._match_candidate_hub_root(tmp_path / "parent_ws") == hub_sub.resolve(),
        sec._resolve_proj_root_path(None, {"workspacePaths": [str(tmp_path / "parent_ws")]}) == hub_sub.resolve(),
        sec._resolve_proj_root_path("   ", {"cwd": str(repo)}) == repo.resolve(),
        sec._unlink_retry_file_safe(retry_f, lambda _p: False),
        sec._resolve_proj_root_path(None, {"workspacePaths": [str(tmp_path / "no_dir")], "projectRoot": str(plain_dir)}) == plain_dir.resolve(),
        sec._verify_stop_evidence(None, "ok", "default_x", {"verifiedExitZero": False}, repo, lambda _p: False, lambda _p: "")[0],
        sec._verify_stop_evidence(tmp_path / "missing_tp.jsonl", "ok", "default_x", {}, repo, lambda _p: False, lambda _p: "")[0],
    ]
    exp = [150, 2000, None, None, True, False, (0, 0, 0), (325, 0, True), 1700000000000000000, 1700000000000000000, True, 0, [], 2, [], False, True, True, True, True, True, False, False]
    assert got == exp


def test_g2_integrity_oracle_lock_init_and_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-025][OPT-700] Copre integrity_and_fasttrack, oracle_lock combined_sha256 e Path.as_posix().replace() FP fix."""
    from _internal.nk_hook_gate import ast_inline_guard as aig, integrity_and_fasttrack as iaf

    hooks_tmp = tmp_path / "int_hooks_tmp"
    hooks_tmp.mkdir()
    monkeypatch.setenv("TEMP", str(hooks_tmp))
    repo = _make_g2_repo(tmp_path)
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
    assert iaf._verify_oracle_lock_files(repo, lock_file) == [] and miss_comb is True
    t_file.write_text("assert False\n", encoding="utf-8")
    errs = iaf._verify_oracle_lock_files(repo, lock_file)
    repo2 = _make_g2_repo(tmp_path / "int_live")
    (repo2 / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"ev":"ok"}\n', encoding="utf-8")
    state = iaf._collect_live_integrity_state(repo2)
    uninit, rc_u = iaf._handle_integrity("cid_uninit", repo2, init_mode=False, check_mode=True)
    init_res, rc_i = iaf._handle_integrity("cid_ok", repo2, init_mode=True, check_mode=False)
    chk_res, rc_c = iaf._handle_integrity("cid_ok", repo2, init_mode=False, check_mode=True)
    benign_src = "from pathlib import Path\np = Path('scripts/a.py')\na = p.as_posix().replace('/', '_')\nb = p.read_text().replace('X', 'Y')\n"
    got = [
        len(errs), isinstance(state, tuple), len(state), rc_u, uninit["status"], rc_i, init_res["status"], init_res["passed"], rc_c, chk_res["passed"],
        aig.inspect_python_source_mutations(benign_src, repo),
        (aig.inspect_python_source_mutations("from pathlib import Path\nPath('scripts/a.py').replace('b.py')", repo) or {}).get("decision"),
    ]
    assert got == [1, True, 8, 1, "UNINITIALIZED", 0, "INITIALIZED", True, 0, True, None, "deny"]


def test_g2_acs_compaction_tokens_backscan_and_subagent(tmp_path: Path) -> None:
    """[C-028][C-083] Copre compaction/pre_invocation: token extraction, marker, subagent e _cold_backscan_64kb."""
    from _internal.nk_hook_gate import pre_invocation as comp
    from _internal.nk_hook_gate.pre_invocation_state import _default_state

    tok_got = [
        comp._extract_tokens({"usageMetadata": {"promptTokenCount": 42000, "cachedContentTokenCount": 8000}}),
        comp._extract_tokens({"usageMetadata": {"promptTokenCount": 12000}}),
        comp._extract_tokens({"usagemetadata": {"promptTokenCount": 500, "cachedContentTokenCount": 100}}),
        comp._extract_tokens({"token_usage": {"input_tokens": 1000, "cache_read_tokens": 500}}),
        comp._extract_tokens({"token_usage": {"context_tokens": 3400}}),
        comp._extract_tokens({"usageMetadata": {"promptTokenCount": True}}),
        comp._extract_tokens({"usageMetadata": {"promptTokenCount": -1}}),
        comp._extract_tokens({"token_usage": {"prompt_tokens": False}}),
        comp._extract_tokens({"token_usage": {"input_tokens": -10}}),
        comp._extract_tokens({"input_tokens": True, "cache_read_tokens": 10}),
        comp._extract_tokens({"input_tokens": 200, "cache_read_tokens": False}),
    ]
    sub_tp, main_tp = tmp_path / "sub.jsonl", tmp_path / "main.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>leaf"}) + "\n", encoding="utf-8")
    main_tp.write_text(json.dumps({"source": "USER", "content": "ciao"}) + "\n", encoding="utf-8")
    tp = tmp_path / "big_tp.jsonl"
    tp.write_bytes(b'{"source":"SYSTEM","type":"COMPACTION","input_tokens":100}\n' + b'{"source":"MODEL","input_tokens":5000,"pad":"' + (b"x" * 66000) + b'"}\n')
    st = _default_state()
    comp._cold_backscan_64kb(str(tp), tp.stat().st_size, st)
    comp_chk = [
        comp._has_compaction_marker(b'{"type": "CONTEXT_SUMMARY"}'), comp._has_compaction_marker(b'{"type": "MODEL_RESPONSE"}'),
        comp._is_verified_compaction({"source": "SYSTEM", "type": "CONTEXT_SUMMARY"}), comp._is_verified_compaction({"source": "USER", "compacted": True}),
        comp._is_verified_compaction({"type": "MODEL_RESPONSE", "compacted": True}), comp._is_subagent_transcript(str(sub_tp)),
        comp._is_subagent_transcript(str(main_tp)), comp._parse_json_bytes(b"   "), comp._parse_json_bytes(b"[1, 2]"),
        comp._parse_json_bytes(b"{bad"), comp._parse_json_bytes(b'{"input_tokens": 10}'), st["last_actual_tokens"], st["steps"] >= 1,
    ]
    assert tok_got == [50000, 12000, 600, 1500, 3400, None, None, None, None, None, None]
    assert comp_chk == [True, False, True, False, False, True, False, None, None, None, {"input_tokens": 10}, 5000, True]
    assert (st["compaction_epoch"], 0 < st["checkpoint_byte_offset"] < st["byte_offset"] == tp.stat().st_size) == (1, True)
    tp_single = tmp_path / "tp_single_parse.jsonl"
    tp_single.write_bytes(b'{"source":"USER","type":"MSG","note":"CONTEXT_SUMMARY","input_tokens":333,"pad":"' + (b"y" * 66000) + b'"}\n')
    parse_calls = {"n": 0}
    orig_parse = comp._parse_json_bytes
    with pytest.MonkeyPatch.context() as mp_c:
        mp_c.setattr(comp, "_parse_json_bytes", lambda raw: parse_calls.__setitem__("n", parse_calls["n"] + 1) or orig_parse(raw))
        st_sp = _default_state()
        comp._cold_backscan_64kb(str(tp_single), tp_single.stat().st_size, st_sp)
    assert (parse_calls["n"], st_sp["last_actual_tokens"]) == (1, 333)
    import typing
    assert typing.get_type_hints(comp._inspect_backscan_line)["return"] is not None


def test_g2_wd2_ex06_mcp_write_gate_and_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W_D2][W4D] Verifica write_gate, orchestration_gate EX-06 e pre-filtro TIER_A senza AST closure."""
    from _internal.nk_hook_gate import constants as gra, orchestration_gate as mc, write_gate as wg
    from _internal.win32_2pc_engine import tier_classifier as tc

    repo = _make_min_repo(tmp_path)
    (repo / "scripts" / "win32_2pc_engine.py").write_text("X = 1\n", encoding="utf-8")
    temp_dir, local_app = tmp_path / "wd2_tmp", tmp_path / "wd2_local"
    temp_dir.mkdir(parents=True)
    local_app.mkdir(parents=True)
    for k, v in (("TEMP", temp_dir), ("TMP", temp_dir), ("LOCALAPPDATA", local_app)):
        monkeypatch.setenv(k, str(v))
    wg_got = (
        wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(local_app / "nk_hub" / "k.key")}}, repo, False, "", "", "")["decision"],
        wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(local_app / "nk_holdout" / "c.py")}}, repo, False, "", "", "")["decision"],
        wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / ".staging" / "new_mod.py")}}, repo, False, "", "", ""),
        wg._handle_write_gate({"tool_name": "run_command", "tool_input": {"CommandLine": "python scripts/win32_2pc_engine.py --check --repo-root ."}}, repo, False, "", "", ""),
    )
    mc_got = (
        mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": "%LOCALAPPDATA%/nk_hub/k.key"}}, repo)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": str(local_app / "nk_holdout" / "c.py")}}, repo)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"profile": "generation", "direction": "asc"}}, repo),
        mc._classify_mcp_tool_call({"ServerName": "sentry-mcp", "ToolName": "list_issues", "Arguments": {}}, repo)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "sentry_sentry", "ToolName": "list_issues", "Arguments": {}}, repo),
        mc._classify_mcp_tool_call({"ServerName": "cloudflare", "ToolName": "get_worker", "Arguments": {}}, repo),
    )
    assert (wg_got, mc_got) == (("deny", "deny", {}, {}), ("deny", "deny", {}, "deny", {}, {}))

    monkeypatch.setattr(tc, "classify_staging_tier", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("no Hub AST closure")))
    hub_b, hub_doc, hub_py = _make_g2_repo(tmp_path / "hb"), _make_g2_repo(tmp_path / "hd"), _make_g2_repo(tmp_path / "hp")
    (hub_b / ".staging" / "scripts" / "mod.py").write_text("X=1\n", encoding="utf-8")
    (hub_doc / ".staging" / "docs").mkdir(parents=True, exist_ok=True)
    (hub_doc / ".staging" / "docs" / "note.md").write_text("# ok\n", encoding="utf-8")
    (hub_py / ".staging" / "docs").mkdir(parents=True, exist_ok=True)
    (hub_py / ".staging" / "docs" / "helper.py").write_text("X=1\n", encoding="utf-8")
    ext_app = tmp_path / "NK Proget" / "Locale" / "demo_app"
    (ext_app / ".staging" / "src_app").mkdir(parents=True, exist_ok=True)
    (ext_app / ".staging" / "src_app" / "main.py").write_text("X=1\n", encoding="utf-8")
    calls: list[Any] = []
    assert [wg._is_mcp_promote_tier_a(hub_b, None, None), wg._is_mcp_promote_tier_a(hub_doc, None, None), wg._is_mcp_promote_tier_a(hub_py, None, None)] == [False, True, False]
    monkeypatch.setattr(tc, "classify_staging_tier", lambda *a, **kw: (calls.append(a), {"effective_tier": "TIER_A"})[1])
    assert wg._is_mcp_promote_tier_a(ext_app, None, None) is True and len(calls) == 1
    gra_plug = (
        gra._is_plugin_skill_ro(["config", "plugins", "p1", "skills", "SKILL.md"], Path("SKILL.md")),
        gra._is_plugin_skill_ro(["config", "other", "p1", "skills", "SKILL.md"], Path("SKILL.md")),
        gra._is_plugin_skill_ro(["config", "plugins", "p1", "other", "SKILL.md"], Path("SKILL.md")),
        gra._is_plugin_skill_ro(["config", "plugins", "", "skills", "SKILL.md"], Path("SKILL.md")),
        gra._is_plugin_skill_ro(["config", "plugins", "p1", "skills", "", "SKILL.md"], Path("SKILL.md")),
        gra._is_plugin_skill_ro(["config", "plugins", "p1", "skills", "bad.exe"], Path("bad.exe")),
        gra.is_protected_temp_runtime_dir(temp_dir / "nk_mission_hub" / "scripts" / "x.py", ("nk_mission_hub", "scripts", "x.py")),
        gra.is_protected_temp_runtime_dir(temp_dir / "scripts" / "_internal" / "nk_mission_hub" / "x.py", ("scripts", "_internal", "nk_mission_hub", "x.py")),
    )
    assert gra_plug == (True, False, False, False, False, False, True, False)


def test_g2_wd2_vibe_router_lazy_cid_split_and_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W_D2] Verifica vibe_sprint_router lazy facade, CID deterministico, split 'e poi'/'Es.', camelCase e contratto."""
    from _internal.vibe_sprint_router import envelope_builder as eb, router_core as rc_vsr, stt_normalize as sn

    vsr = load_nk_script_module("vibe_sprint_router")
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    cid1 = rc_vsr._resolve_l0_conv_id(SimpleNamespace(conversation_id=None))
    cid2 = rc_vsr._resolve_l0_conv_id(SimpleNamespace(conversation_id=None))
    got = (
        "VibeSprintRouter" in vsr._LAZY_EXPORT_MAP and "VibeSprintRouter" in dir(vsr),
        cid1.startswith("default_") and cid1 == cid2 and len(cid1) == len("default_") + 10,
        eb._split_requirement_clauses("Es. modulo A e poi verifica modulo B"),
        sn.normalize_voice_stt_input_impl(None, "verifica toolName e leggiConfig")["cleaned_prompt"],
        sn._safe_truncate_slice("esegui `codice lungo caffè` fine", 18).count("`") % 2,
    )
    assert got == (True, True, ["Es. modulo A", "verifica modulo B"], "verifica toolName e leggi Config", 0)
    valid_p = {"brief_id": "IB-1", "fsm_state": "BYPASSED", "gate_mode": "CONFIRM", "enabled": True, "bypassed": True, "bypass_reason": None, "bypass_scope": "NONE", "auto_bypass_eligible": False, "standby_mode": False, "conceptual_mirror": "m", "optimized_meta_prompt": "p", "requirements_r_ids": ["R1"], "voice_corrections_applied": [], "out_of_scope": [], "ambiguities": [], "recommended_mode": "mode_d", "primary_agent": "A", "native_subagent": "S", "tools_allowed": ["read_file"], "intrinsic_protocols": [], "autonomous_slash_equivalence": {"goal": False}, "intent_hash_sha256": "a" * 64, "ttl_seconds": 60}
    assert eb._validate_meta_prompt_gate_payload(valid_p)["ttl_seconds"] == 60
    with pytest.raises(ValueError):
        eb._validate_meta_prompt_gate_payload({**valid_p, "ttl_seconds": True})



def test_g2_fast_shell_tokenize_segments_and_cmd_unwrap() -> None:
    """[C-021][C-029] Copre shell_tokenize, shell_tokenize_helpers (escapes/parens/unwrap) e env wrappers."""
    from _internal.nk_hook_gate import shell_tokenize as st

    hs_cmd = "@'\nline;1|2\n'@ && echo ok"
    q_chars: list[str] = []
    subs, exceeded = st._unwrap_shell_subcommands_ex('powershell -c "cmd /c \'echo 1\'"', max_depth=1)
    toks_esc = st._tokenize_shell_tokens('echo "a\\"b`"c" \'it\'\'s\'') or []
    segs_esc = st._split_shell_segments('echo "a\\"b`"c" || dir & whoami')
    st_got = [
        len(st._split_shell_segments(hs_cmd)), st._split_shell_segments("echo 'a''b' | findstr a"),
        st._tokenize_shell_tokens("@'\nhi\n'@"), st._tokenize_shell_tokens("@'\nunclosed"),
        st._extract_cmd_c_quote_aware('& cmd /q /c "echo hi"'), st._extract_cmd_c_quote_aware("%comspec% /k echo a b"),
        st._extract_cmd_c_quote_aware('cmd "quoted" /c echo'), st._extract_cmd_c_quote_aware("cmd /c"),
        (exceeded, len(subs) >= 1), "echo a" in st._unwrap_shell_subcommands("& { echo a }"),
        st._match_here_string_open("echo", 0), st._find_here_string_close("unclosed'@\nbody", 0, "'"),
        st._step_quoted_tok_char('"a\\""', 1, 5, '"', q_chars), st._skip_double_quoted_span('"a\\""', 2, 5),
        st._has_unquoted_ps_backtick_obfuscation("@'\na`b\n'@"), st._deobfuscate_ps_backticks("@'\na`b\n'@ && p`y"),
        st._norm_cmd_verb("&('C:\\tools\\pwsh.exe')"), list(map(lambda t: t[1], toks_esc)),
        st._has_unquoted_ps_backtick_obfuscation('echo "a\\"b`c"'), (len(segs_esc), segs_esc[2].startswith("&")),
        "Set-Content a.py x" in "\n".join(st._unwrap_shell_subcommands('powershell -c \\"echo hi\\" && & { Set-Content a.py x }')),
        st._extract_balanced_parens("abc", 0), st._extract_balanced_parens("f('a\\')', \"b\\\"\")", 1)[0],  # type: ignore[index]
        st._split_top_level_args("'a,b', [1, 2], {k: 1}, (3, 4)"),
    ]
    exp = [
        2, ["echo 'a''b'", "findstr a"], [("@'\nhi\n'@", "hi\n", True)], None, "echo hi", "echo a b", "", "",
        (True, True), True, None, -1, (2, '"'), (4, True), False, "@'\na`b\n'@ && py", "pwsh", ["echo", 'a"b"c', "it's"],
        False, (3, True), True, None, "'a\\')', \"b\\\"\"", ["'a,b'", "[1, 2]", "{k: 1}", "(3, 4)"],
    ]
    assert st_got == exp


def test_g2_fast_shell_redaction_open_path_and_masking() -> None:
    """[C-021][C-022] Copre shell_redaction, ast_symtab e ast_alias_guard pure-stdlib."""
    from _internal.nk_hook_gate import ast_alias_guard as aag, shell_redaction as sr

    src = (
        "import nt, posix as px, shutil as sh, _io, sqlite3 as sq\n"
        "from shutil import rmtree as rm\nfrom pathlib import PurePath as PP\n"
        "from codecs import open as copen\nfrom nt import environ as nenv\nfrom sqlite3 import connect as sqc\n"
        "a, b = 'scripts', 'x.py'\nc, d = ('u',)\nx: str = 'typed'\n"
        "if (w := 'walrus'):\n    pass\n"
        "p = Path('scripts') / 'C:/abs'\nf1 = f'{a}/{b}'\nf2 = f'{a}/{unknown}'\n"
        "bad_sub = unknown[0]\nenv_t = os.environ['TEMP']\nenv_o = os.environ['OTHER']\npr = Path('scripts').with_suffix('.py')\n"
    )
    tree = ast.parse(src)
    sym = sr.build_ast_symtab(tree)
    os_al, sh_al, mut_al, path_al = aag.collect_ast_import_aliases(tree)
    io_al, open_al, env_al = aag.collect_ast_extra_aliases(tree)
    sq_m, sq_c = aag.collect_sqlite_aliases(tree)
    got = [
        sr._is_rooted_rhs_path("C:foo"), sr.resolve_ast_literals(tree.body[10].value, sym),
        sr.resolve_ast_literals(tree.body[11].value, sym), sr.resolve_ast_literals(tree.body[12].value, sym),
        sr._is_safe_os_temp_subscript(tree.body[14].value), sr._is_safe_os_temp_subscript(tree.body[15].value),
        "walrus" in sr.collect_resolved_ast_hints(ast.parse("w.attr").body[0].value, sym),
        ("px" in os_al and "sh" in sh_al), "rm" in mut_al, "pp" in path_al,
        "_io" in io_al, "copen" in open_al, "nenv" in env_al, "sq" in sq_m, "sqc" in sq_c,
        aag._is_path_like_receiver(tree.body[16].value, sym, path_al, set()),
        sr._scan_quotes_clean("echo 'it''s' \"a\\\\b\"", True), sr._scan_quotes_clean("echo 'unclosed", True),
        sr._has_non_readonly_open("os.open('f', os.O_RDONLY)"), sr._has_non_readonly_open("os.open('f', os.O_CREAT)"),
        sr._has_balanced_path_mutation("Path('a/b').unlink()"), sr._has_balanced_path_mutation("nada"),
        sr._redact_safe_si_literals("cmd /c echo x", "cmd /c echo x"),
        "__SAFE_PROMPT__" in sr._mask_balanced_prompt_payloads("python scripts/v.py --prompt='it''s ok' --flag=1", "python scripts/v.py --prompt='it''s ok' --flag=1"),
        sr._mask_balanced_prompt_payloads('python scripts/v.py --prompt="a\\"b"', 'python scripts/v.py --prompt="a\\"b"'),
    ]
    assert got == [True, ["C:/abs"], ["scripts/x.py"], [], True, False, True, True, True, True, True, True, True, True, True, True, True, False, False, True, True, False, "cmd /c echo x", True, 'python scripts/v.py --prompt="a\\"b"']


def test_g2_fast_target_classifier_and_search_mask() -> None:
    """[C-021][C-024][C-025][C-082] Copre target_classifier, constants e shell_write_detector."""
    from _internal.nk_hook_gate import constants as cp, shell_write_detector as ssm, target_classifier as tc, target_classifier as tch

    dummy = Path("C:/nk_dummy_tc")
    low_fn = lambda s: s.lower()
    sp_fn = lambda s: [s]
    tk_fn = lambda s: [(w, w, False) for w in s.split()]
    got = [
        tch._find_seg_python_script(""), tch._find_seg_python_script("rg foo scripts/"),
        tch._invoked_safe_runner_basename("python scripts/platform_runner.py"),
        "__verified_py_c__" in tch._strip_verified_inline_py_c("python -c 'x=1'"),
        tch._is_safe_temp_git_segment("git -C scripts status", dummy), tch._is_safe_temp_git_segment("git -C /tmp/repo status", dummy),
        cp.has_win32_2pc_promote_tokens(["&", "python", "--milestone", "M1", "scripts/win32_2pc_engine.py", "--promote-staging"]),
        cp.has_win32_2pc_promote_tokens(["rg", "win32_2pc_engine.py", "--promote-staging"]),
        cp._shell_verb_from_tokens([("c", "%comspec%", False)], low_fn),
        cp.extract_ps_command_payload([("pwsh", "pwsh", False), ("-w", "-w", False), ("Hidden", "Hidden", False), ("dir", "dir", False)], low_fn),
        cp.extract_ps_positional_payload([("pwsh", "pwsh", False), ("--", "--", False), ("echo", "echo", False), ("1", "1", False)], low_fn),
        cp.has_stdin_shell_exec("cmd < in.txt", sp_fn, tk_fn, low_fn),
        tc._check_ctx_structural_denial(tc.build_command_context("powershell -c 'powershell -c \"echo 1\"'", max_depth=1))["reason_code"],
        tc._check_ctx_structural_denial(tc.build_command_context('echo "unclosed'))["reason_code"],
        tc._classify_resolved_file_target(dummy / ".wal" / "x.wal", dummy)["decision"],
        tc._classify_protected_target("", "powershell -EncodedCommand QQ==", dummy)["decision"],
        ssm._is_readonly_search_val_flag("-A", "-a"), ssm._scan_safe_ro_meta("rg -e 'ok' scripts/ | Select-String x", allow_pipe=True),
        ssm._scan_safe_ro_meta("rg $(whoami) scripts/", allow_pipe=True), ssm._split_unquoted_single_pipes("rg a || rg b"),
        ssm._strip_readonly_search_patterns("findstr /G:nk_tracking/oracle_holdout/x.json a.py"),
        ssm._strip_readonly_search_patterns("findstr /f nk_tracking/oracle_holdout/x.json pat"),
        ssm._strip_readonly_search_patterns("findstr /c:secret target.py"),
        ssm._step_findstr_flag(1, 2, "findstr", "/c", set(), {}),
        ssm._step_findstr_flag(1, 2, "findstr", "/g", set(), {}),
    ]
    assert got == [None, None, "platform_runner.py", True, False, True, True, False, (0, "%comspec%"), ("dir", False), "echo 1", True, "SHELL_UNWRAP_DEPTH_EXCEEDED", "MALFORMED_SHELL_QUOTES", "deny", "deny", True, True, False, None, "findstr /G:nk_tracking/oracle_holdout/x.json __SAFE_SEARCH_PAT__", "findstr /f nk_tracking/oracle_holdout/x.json __SAFE_SEARCH_PAT__", 'findstr /c:"__SAFE_SEARCH_PAT__" target.py', None, None]
    for cmd in ('rg "scripts/a.py" NK_Hub/', 'findstr /c:"scripts/a.py" foo.py', 'rg --regexp="NK_SECRET" scripts/', 'git grep -e "NK_KEY" scripts/', 'Select-String -Pattern "scripts/x" -Path a.py', 'cmd /c "rg pat a.py"', "rg -A 2 -- pat a.py", "git show -Gpat", "git --attr-source main show -S pat"):
        assert "__SAFE_SEARCH_PAT__" in ssm._strip_readonly_search_patterns(cmd), cmd
    for keep in ("", "rg `whoami` scripts/", 'rg "foo" scripts/ > scripts/out.txt', "git --upload-pack=evil log", "git status", "git -c core.fsmonitor=evil status", "git show -s nk_tracking/oracle_holdout/x.json", "git --config-env=a=B log"):
        assert ssm._strip_readonly_search_patterns(keep) == keep, keep


def test_g2_fast_mcp_classifier_and_classifier_redirections(tmp_path: Path) -> None:
    """[C-023][C-024] Copre orchestration_gate, path_safety e write_gate."""
    from _internal.nk_hook_gate import orchestration_gate as mc, path_safety as psh, write_gate as cr

    dummy = _make_g2_repo(tmp_path, "repo_mc_cr")
    assert "nk_git_push" in mc._SOVEREIGN_MCP_TOOLS
    mc_got = [
        mc._is_mcp_path_key("targetFilePath"), mc._is_mcp_path_key("direction"),
        mc._looks_like_mcp_repo_or_fs_path("hello world"), mc._looks_like_mcp_repo_or_fs_path("nk proget/locale/app/a.py"),
        mc._extract_mcp_candidate_paths({"a": ["ws://x", {"uri": "file://rel.py"}], "n": None}),
        mc._resolve_eager_mcp_names("", "", "mcp_tavily-mcp_search"),
        mc._is_mcp_gov_or_tensor_target("checkpoint_9.json", []), mc._is_mcp_gov_or_tensor_target("x.json", ["nk_tracking", "commit_train"]),
        mc._classify_mcp_tool_call({"ServerName": "firebase", "ToolName": "firebase_get_project", "Arguments": '{"id":"1"}'}, dummy),
        mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_git_push", "Arguments": {"remote": "origin", "branch": "main", "dry_run": True}}, dummy),
        mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_git_push", "Arguments": {"repo_root": str(dummy / "NK Proget" / "Online" / "Demo")}}, dummy)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_git_push", "Arguments": {"path": "~/.gemini/antigravity/mcp_config.json"}}, dummy)["reason_code"],
    ]
    assert mc_got == [True, False, False, True, ["rel.py"], ("tavily-mcp", "search"), True, True, {}, {}, "deny", "EX06_READ_DENIED"]

    cands = cr._extract_candidate_write_targets('Set-Content .staging/z x copy("src.py", dst="scripts/b.py") copyfile("s.py", "scripts/c.py") open(unbalanced ; python -c "x=1" --value skipped --path:scripts/p.py')
    cr_got = [
        cr._looks_like_write_path_candidate("https://example.com/a.py"), cr._looks_like_write_path_candidate("System.IO::File"),
        cr._looks_like_write_path_candidate("%LOCALAPPDATA%/nk_hub/x.py"), cr._extract_path_prefix_arg("-FilePath:scripts/a.py"),
        cr._allowed_py_script_idx([("rg", "rg", False)], dummy), "scripts/b.py" in cands and "scripts/c.py" in cands,
        psh._classify_gov_redir_artifact(dummy / "nk_tracking" / "tensor_sessions" / "a.json", ["nk_tracking", "tensor_sessions"], "a.json")["decision"],
        cr._classify_non_redirection_write_targets("Set-Content $dyn x", dummy)["decision"],
        psh._classify_redirection_target_violation("D:/outside_ws/out.log", dummy),
        cr._seg_has_non_ro_write_activity("Set-Content scripts/a.py x", "Set-Content scripts/a.py x", lambda _c, s: "set-content" in s.lower(), lambda _s: [], lambda _s: [], lambda _s: []),
        cr._seg_has_non_ro_write_activity("rg foo scripts/", "rg foo scripts/", lambda _c, s: "set-content" in s.lower(), lambda _s: [], lambda _s: [], lambda _s: []),
    ]
    assert cr_got == [False, False, True, "scripts/a.py", None, True, "deny", "deny", None, True, False]


def test_g2_fast_shell_parser_and_ast_sink_guard() -> None:
    """[C-021][C-022] Copre shell_parser, ast_alias_guard e ast_inline_guard."""
    from _internal.nk_hook_gate import ast_alias_guard as asg, ast_inline_guard as aih, shell_parser as sp

    p1: list[str] = []
    s1: set[int] = set()
    p2, _ = aih.extract_python_inline_c_payloads([("&", "&", False), ("py", "py", False), ("-W", "-W", False), ("ignore", "ignore", False), ("-c", "-c", False), ("x=1", "x=1", False)])
    dummy = Path("C:/nk_dummy_r3")
    aih_sp_got = [
        aih._norm_py_verb("C:\\Py\\python3w.exe"), aih._consume_py_c_flag(["py", "-Bcprint(1)"], 1, p1, s1), p1, p2,
        aih._literal_str_from_node(ast.parse("Path('scripts/a.py')").body[0].value),
        aih._is_non_staged_target_allowed(dummy / "NK Proget" / "Locale" / "A" / "x.py", "NK Proget/Locale/A/x.py", dummy),
        aih._is_anchored_staging_hint("scripts/.staging/a.py"), aih._is_anchored_staging_hint(".staging/a.py"),
        aih._deny_dynamic_hint_rule(["nk proget/online/a.py"], "nk proget online")["reason_code"],
        sp._extract_redirection_targets_single("cmd 1>&2 a => b -> c >= d"), sp._extract_redirection_targets("echo a > scripts/x.py"),
        sp._seg_is_pytest_invocation(["pytest", "t.py"], 0, "pytest"), sp._seg_is_pytest_invocation(["python", "scripts/platform_runner.py", "--pytest-isolated"], 0, "python"),
        sp._extract_output_flag_targets_segment("python -O x.py --out:a.txt"), sp._extract_archive_targets_segment("Expand-Archive a.zip -DestinationPath .staging/d"),
    ]
    assert aih_sp_got == ["python3w", True, ["print(1)"], ["x=1"], "scripts/a.py", False, False, True, "NK_PROGET_ONLINE_READONLY", [], ["scripts/x.py"], True, True, ["a.txt"], [".staging/d"]]

    tree = ast.parse("from os import popen as op\nfrom logging.handlers import RotatingFileHandler as RFH\nimport zipfile as zf\nwith zf.ZipFile('scripts/a.zip', 'w') as z:\n    z.writestr('x', '1')\nz2 = zf.ZipFile(mode='w')\nRFH('scripts/app.log')")
    sctx = asg.collect_sink_aliases(tree)
    wsym = asg.build_with_symtab(tree, {})
    deny_fn = lambda _t: {"decision": "deny"}
    asg_got = [
        "op" in sctx["os_popen"], "rfh" in sctx["log_clss"], "z" in wsym,
        asg._extract_mode_kw_or_pos(ast.parse("f(**kw)").body[0].value, 1), asg._is_tar_readonly_mode("r:gz"),
        asg.is_archive_ctor_call(tree.body[3].items[0].context_expr, wsym, sctx),  # type: ignore[attr-defined]
        asg._check_archive_sink_call(tree.body[4].value, "zipfile", "ZipFile", wsym, sctx, deny_fn)["decision"],  # type: ignore[attr-defined]
        asg._check_archive_sink_call(tree.body[3].body[0].value, "writestr", "writestr", wsym, sctx, deny_fn)["decision"],  # type: ignore[attr-defined]
        (asg.expand_temp_env_vars("%TEMP%/x.txt").endswith("/x.txt"), "%" not in asg.expand_temp_env_vars("%TEMP%/x.txt")),
    ]
    assert asg_got == [True, True, True, "__dynamic__", True, True, "deny", "deny", (True, True)]


def test_g2_fast_vsr_envelope_renderers_and_routing_helpers() -> None:
    """[C-027][C-029] Copre envelope_builder, routing_helpers e write_intent."""
    from _internal import vibe_sprint_router as rh
    from _internal.vibe_sprint_router import constants_core as wi, envelope_builder as eb

    er_got = [
        eb._safe_truncate_slice("ciao `codice lungo fine` ok", 14).count("`") % 2,
        eb._split_requirement_clauses("R1: primo R2: secondo; 1) uno 2) due"),
        eb._extract_active_v2_requirements({"payload": {"requirements": [{"req_id": "R2", "text": "fa x"}, "semplice"]}}),
        eb._extract_active_v2_requirements({"last_summary": "riprendi"}),
        eb._cid_from_hook_filename("fastguard_c1.json"), eb._cid_from_hook_filename("probe_c2.jsonl"), eb._cid_from_hook_filename("c3_integrity.json"),
        "`" not in eb._summarize_eval_text(("a " * 130) + "`coda lunga") or eb._summarize_eval_text(("a " * 130) + "`coda lunga").count("`") % 2 == 0,
        eb._render_standard_envelope_texts(True, "mode_d", "NK-Ideator", "NK-Arch-Specifier", True, "READONLY_MODE_D_BYPASS", "leggi", ["R1"], "P")[0],
    ]
    assert er_got == [0, ["R1: primo", "R2: secondo", "1) uno", "2) due"], ["R2: fa x", "R2: semplice"], ["R1: riprendi"], "c1", "c2", "c3", True, ["Read-Only"]]
    from _internal.nk_common.epistemic_firewall_rules import T12_END, T12_START

    assert eb.is_passive_state_handoff("ciao") is False
    assert eb.is_passive_state_handoff(f"{T12_START}\n### 1. Stato\n- **Staging:** .staging/ok.py\n{T12_END}") is True
    assert eb._safe_truncate_slice(None, 10) == ""  # type: ignore[arg-type]
    assert eb._safe_truncate_slice(",  abcdef", 5) == ",  ab"

    rh_got = [
        rh._has_audit_forensic_intent("audit rca scamper"), rh._has_audit_forensic_intent("audit rca su router"),
        rh._token_matches_keyword("router", "x " * 9000 + "router"), rh._token_matches_keyword("c++", "usa c++ ora", {"c++"}),
        rh._token_matches_keyword("router", "router ok", {"router", "ok"}),
        rh._token_matches_keyword("router", ("xrouter " * 40) + ("x " * 8500) + "router", None, min_sub_len=999),
        rh._compute_kw_points("NK-Agent-Instruction-Forge", "skill.md", False), rh._compute_domain_affinity("DOM-04", "audit sicurezza oracle") >= 2,
        len(rh._match_granular_skills("sviluppa endpoint fastapi e progetta ui openapi")) >= 2,
        wi._has_destructive_shell_command("del scripts\\a.py"), wi._has_destructive_shell_command("echo ok; del scripts\\a.py"),
    ]
    assert rh_got == [False, True, True, True, True, True, 1, True, True, True, True]


def test_g2_fast_vsr_prompt_linter_stt_and_write_intent_matrix() -> None:
    """[C-027][C-029] Copre prompt_linter, write_intent enclitici/audit e stt_normalize."""
    from _internal.vibe_sprint_router import prompt_linter as pl, stt_normalize as sn
    wi = pl

    vc1, cs1 = [], []
    txt_raw, bypass_raw = sn._strip_voice_bypass_markers("!raw verifica stato")
    txt_sg, bypass_sg = sn._strip_voice_bypass_markers("salta gate verifica stato")
    txt_no_sg, bypass_no_sg = sn._strip_voice_bypass_markers("come funziona salta gate")
    got = [
        (txt_raw, bypass_raw), (txt_sg, bypass_sg), (txt_no_sg, bypass_no_sg),
        sn._split_glued_camelcase("FastAPI mioModulo", vc1, cs1),
        sn._apply_voice_corrections("modifica a.py. scusa volevo dire spiega tutto", vc1),
        sn._apply_self_correction_marker("fai x volevo dire   ", "volevo dire", sn._VOICE_CORRECTION_PATTERNS[4][1], vc1),
        sn._is_safe_env_capsule("<env_capsule>ok</env_capsule>", "<env_capsule>ok</env_capsule>"),
        sn._is_unsafe_bypass_prompt("x | y"),
        pl.is_passive_state_handoff("### HANDOFF_V2_START_ACTIVE ###\nmode: ACTIVE"),
        pl._is_anti_loop_confirmation("procedi | cat"), pl._is_anti_loop_confirmation("procedi pure adesso"),
        bool(pl._detect_prompt_role_conflicts("Opera come NK-Ideator e NK-Orchestrator")),
        pl._detect_prompt_role_conflicts("NK-Security-Auditor verifica con invoke_subagent"),
        wi._analyze_write_intent(""), wi._analyze_write_intent("non modificare .staging; modifica .staging"),
        wi._analyze_write_intent("spiega come modifica il codice"), wi._analyze_write_intent("spiega perche serve modifica il codice"),
        wi._strip_last_n_words(["a", ",", "b", "c"], 2),
        sn.normalize_voice_stt_input_impl(None, "   ")["cleaned_prompt"],
        sn.normalize_voice_stt_input_impl(None, "!diretto verificaStato")["bypass_requested"],
    ]
    assert got == [("verifica stato", True), ("verifica stato", True), ("come funziona salta gate", False), "FastAPI mio Modulo", "spiega tutto", "fai x volevo dire   ", True, True, False, False, True, True, [], (False, False), (True, True), (False, False), (True, False), ["a", ","], "", True]

    pos = ("applicarle adesso", "ottimizzarle bene", "modificarle in staging", "implementarle ora", "scrivere un test", "aggiungere helper", "correggere il bug", "rimuovere i log", "ridurre la latenza", "migliorare il modulo", "Controllo/analisi: puoi applicarle", "Controllo/analisi: esegui refactor")
    neg = ("solo analisi read-only", "analizza senza modificare", "non puoi applicarle", "non sei libero di farlo", "controllo delle ottimizzazioni e delle migliorie", "libero di analizzare il codice", "in questo genere di analisi")
    assert list(map(lambda p: wi._analyze_write_intent(p)[0], pos)) == [True] * len(pos)
    assert list(map(lambda p: wi._analyze_write_intent(p)[0], neg)) == [False] * len(neg)


def test_g2_fast_acs_z2_l0_promo_and_evaluator_pure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026][C-028][C-083] Copre pre_invocation_z2/anchors (anchor, promo, tail, mutex_busy), pre_invocation e state pure-stdlib."""
    from _internal.nk_hook_gate import pre_invocation as ev, pre_invocation_anchors as pia, pre_invocation_state as fgc

    meta = {"milestone_id": "", "ms_from_conv": False, "sess_ms_ts": None, "found_turn": False, "turn_val": 0}
    pia._apply_anchor_rec({"milestone": "M-R2", "turn": 3, "timestamp_ns": 1_700_000_000_000_000_000}, meta, True, "c1", False, 0, 50)
    st = {"last_velocity_delta": 99}
    ev._update_velocity_delta(st, 0, 0)
    d_zero = st["last_velocity_delta"]
    ev._update_velocity_delta(st, 1000, 400)
    fgc._reconfigure_streams()
    fgc._warn_stderr("t", "a\nb")

    repo = _make_g2_repo(tmp_path)
    anc_tail = tmp_path / "anc_tail.jsonl"
    anc_tail.write_bytes(b"trunc_prefix\n" + b'{"event":"OTHER"}\n' * 10)
    promo_chk = [
        pia._parse_promo_rec(""), pia._parse_promo_rec("{bad"), pia._parse_promo_rec(json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone": "M-1"})),
        pia._find_promo_ms([], "CUR", None), pia._find_promo_ms([json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone": "M-2"})], "", None),
        pia._find_promo_ms([json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone": "M-3", "timestamp": "2026-11-29T12:00:00Z"})], "OLD", None),
        len(pia._read_tail_bytes(str(anc_tail), anc_tail.stat().st_size, 30)) > 0, pia._read_tail_8k(str(tmp_path / "missing_anc.jsonl")),
        pia._is_batch_mutex_busy([str(repo), str(repo)]) in (True, False),
    ]
    monkeypatch.setattr(pia, "_fg_attr", lambda _n, _d: (lambda: (None, None)))
    got = [
        pia._parse_anchor_iso_ts({"timestamp": "2026-11-29T01:00:00Z"}) is not None, pia._parse_anchor_iso_ts({"ts": "bad-iso", "timestamp_ns": 0}),
        pia._allow_anchor_turn({"conversation_id": "c1"}, "c1", True, False, 0), pia._allow_anchor_turn({"conversation_id": "other"}, "c1", True, False, 0),
        meta["milestone_id"], meta["turn_val"], fgc._fg_attr("_missing_attr_xyz", "fb"),
        d_zero, st["last_velocity_delta"], st["prev_actual_tokens"],
        ev._format_hook_output("hi", "md", True)["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"],
        ev._format_hook_output("hi", None, False), ev._parse_fastguard_args(["--native-contract", "--event=PostInvocation"]),
        promo_chk, pia._is_batch_mutex_busy([str(repo)]),
    ]
    assert got == [True, None, True, False, "M-R2", 3, "fb", 0, 600, 1000, "md", {"systemMessage": "hi"}, ("PostInvocation", True, None, None, None), [None, None, ("M-1", None), "CUR", "M-2", "M-3", True, None, True], False]


def test_g2_fast_acs_compaction_delegation_and_l0_pure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026][W_D2][C-083] Copre pre_invocation, pre_invocation_l0, pre_invocation_state e delegation."""
    from _internal.nk_hook_gate import pre_invocation as comp, pre_invocation_l0 as l0, pre_invocation_state as srw

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "wd2_fg" / "nk_hooks"))
    st_rst = srw._default_state()
    srw._reset_state_on_compaction(st_rst, 42, new_epoch=2)
    raw_tail = b'bad\n{"type": "USER_INPUT", "content": "primo"}\n{"source": "MODEL", "content": "x"}\n'
    got = [
        st_rst["compaction_epoch"], st_rst["checkpoint_byte_offset"], srw._load_state_with_exists(None)[1:],
        srw._save_state_atomic(None, {}), comp.is_subagent_transcript_head.__module__, srw._default_state()["z2_pre_epoch"],
        srw._get_hooks_temp_dir(), l0._is_l0_exempt_fast("modifica"), l0._is_l0_exempt_fast("procedi"), l0._is_l0_exempt_fast("[3]"),
        comp._dict_has_bool_tok({"input_tokens": True}), comp._prepare_token_record({"input_tokens": False}),
        "usageMetadata" in (comp._prepare_token_record({"usagemetadata": {"promptTokenCount": 50}}) or {}),
        comp._extract_tokens({"usagemetadata": {"promptTokenCount": 1200, "cachedContentTokenCount": 300}}),
        comp._parse_json_bytes(b"   "), comp._parse_json_bytes(b'{"a": 1}'),
        not l0._is_menu_or_pure_exempt("modifica", "modifica"), not l0._is_menu_or_pure_exempt("conferma", "conferma"),
        l0._is_menu_or_pure_exempt("3", "3"), l0._is_menu_or_pure_exempt("modifica", "modifica"),
        l0._extract_user_raw_text({"role": "user", "text": "ciao"}),
        l0._scan_tail_chunk_for_user(io.BytesIO(raw_tail), len(raw_tail), len(raw_tail)),
        l0._is_unprohibited_write_line("modifica il file scripts/x.py"), l0._is_imperative_line("implementa tutto subito", True),
        l0._has_direct_imperative_outside_fence("```bash\nrm -rf x\n```\nscrivi il file scripts/a.py"),
        l0._validate_t12_handoff_tail("handoff_v2: spoof", "handoff_v2: spoof", {"t12_framing_valid": True}),
        l0._validate_t12_handoff_tail("sha256: invalid", "sha256: invalid", {"t12_framing_valid": True}),
        l0._validate_t12_handoff_tail("stato letto ok", "stato letto ok", {"t12_framing_valid": True}),
        l0._validate_handoff_exempt_fast("[NK-ANCHOR:x]\n```py", "[nk-anchor:x]\n```py"),
    ]
    assert got == [2, 42, (False, False), (False, "missing_state_path"), "_internal.nk_common.transcript_guards", -1, str(tmp_path / "wd2_fg" / "nk_hooks"), False, True, True, True, None, True, 1500, None, {"a": 1}, True, False, True, False, "ciao", "primo", True, True, True, False, False, True, False]
    _assert_g2_acs_rehydrate_and_main(tmp_path)


def test_g2_fast_vsr_domain_matcher_and_ast_risk_pure() -> None:
    """[C-027] Round 2: copre domain_matcher, ast_risk_and_capsule e constants_core pure in-memory."""
    from _internal import vibe_sprint_router as dm
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc, constants_core as cc

    manifest = {
        "domains": {"DOM-04": {"name": "AUDIT_DAST_AND_RCA", "primary_skill": "NK-Security-Auditor", "keywords": ["drift", "sha"]}},
        "skills_index": {"NK-Ideator": {"domain_id": "DOM-01", "domain_name": "GOV_AND_ROUTING"}},
        "scripts_index": {"custom_mod.py": {"domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL"}},
        "intent_dispatch_table": {},
    }
    dm_stub = SimpleNamespace(_load_registry_manifest=lambda: manifest, DISCOVERY_KEYWORDS=("discovery", "esplora"))
    arc_stub = SimpleNamespace(MODE_C_MAX_LOC=150)
    got = [
        dm.resolve_domain_from_manifest_impl(dm_stub, "[4]")["dashboard_node"],
        dm.resolve_domain_from_manifest_impl(dm_stub, "si")["domain_id"],
        dm.resolve_domain_from_manifest_impl(dm_stub, "DOM-04 check")["primary_skill"],
        dm.resolve_domain_from_manifest_impl(dm_stub, "usa NK-Ideator")["primary_skill"],
        dm.resolve_domain_from_manifest_impl(dm_stub, "verifica custom_mod.py")["domain_id"],
        dm.resolve_domain_from_manifest_impl(dm_stub, "audit su custom_mod.py")["domain_id"],
        dm.resolve_domain_from_manifest_impl(dm_stub, "controlla drift sha")["domain_id"],
        dm.resolve_domain_from_manifest_impl(dm_stub, "esegui audit sblocco")["domain_id"],
        dm.resolve_domain_from_manifest_impl(dm_stub, "esplora progetto")["domain_id"],
        dm.resolve_domain_from_manifest_impl(dm_stub, "richiesta generica sconosciuta")["domain_id"],
        cc._normalize_input_text("a\u200bb\u00e0"), cc._normalize_explicit_mode("Mode-B"),
        cc._normalize_explicit_mode("c"), cc._normalize_explicit_mode("invalid"),
        arc.diff_changed_lines_impl(["a", "b"], ["a", "c", "d"]),
        arc.compute_ast_risk_score_impl(arc_stub, "line\n" * 20, "readme.md")["recommended_mode"],
        arc.compute_ast_risk_score_impl(arc_stub, "def broken(:\n", "bad.py")["recommended_mode"],
        arc.compute_ast_risk_score_impl(arc_stub, "import os\nclass A:\n    def f(self, x):\n        if x:\n            for y in x:\n                return y\n", "ok.py")["max_depth"],
    ]
    assert got == [4, "DOM-03", "NK-Security-Auditor", "NK-Ideator", "DOM-03", "DOM-04", "DOM-04", "DOM-04", "DOM-02", "DOM-03", "abà", "mode_b", "mode_c", None, 2, "mode_c", "mode_a", 4]


def test_g2_fast_vsr_shards_run_test_and_getattr_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-027] Copre shard rehydration domain_matcher, router_core.run_test e __getattr__ AttributeError."""
    from _internal.vibe_sprint_router import constants_core as cc, prompt_linter as pl, router_core as rc, stt_normalize as dm, stt_normalize as sn

    repo = _make_g2_repo(tmp_path, "dm_shards")
    stg_gen = repo / ".staging" / "nk_genome"
    (stg_gen / "shards").mkdir(parents=True)
    (repo / "nk_genome" / "shards").mkdir(parents=True)
    (stg_gen / "shards" / "dom04.json").write_text(json.dumps({
        "domain": {"name": "AUDIT"},
        "skills_index": {"NK-Audit": {"sector": "SEC"}},
        "scripts_index": {"audit.py": {}},
        "intent_dispatch_table": {"_routes": [["NK-Audit", "mode_d", ["k2"]]], "k1": ["Only"], "k_str": "mode_d", "k_dict": {"domain_id": "D1", "recommended_mode": "mode_b"}},
    }), encoding="utf-8")
    (repo / "nk_genome" / "shards" / "prod_only.json").write_text("{}", encoding="utf-8")
    man = stg_gen / "nk_registry_manifest.json"
    man.write_text("{}", encoding="utf-8")

    doms, sks, scs, disp = {}, {}, {}, {}
    dm._merge_single_shard_into("DOM-04", json.loads((stg_gen / "shards" / "dom04.json").read_text(encoding="utf-8")), {}, doms, sks, scs, disp)
    rehyd = dm._rehydrate_router_manifest_shards(man, {"shards": {"DOM-00": "shards/prod_only.json", "DOM-04": "shards/dom04.json"}})
    empty_slim = {"shards": {}, "keep": 1}
    assert (
        dm._resolve_shard_file_path(stg_gen, "shards/dom04.json") == stg_gen / "shards" / "dom04.json",
        dm._resolve_shard_file_path(stg_gen, "shards/prod_only.json") == repo / "nk_genome" / "shards" / "prod_only.json",
        dm._resolve_shard_file_path(stg_gen, "shards/missing.json"),
        "DOM-04" in doms,
        "k2" in disp,
        "k1" not in disp,
        disp["k_str"]["recommended_mode"] == "mode_d",
        disp["k_dict"]["domain_id"] == "D1",
        dm._rehydrate_router_manifest_shards(man, empty_slim) is empty_slim,
        "DOM-00" not in rehyd.get("domains", {}),
        "DOM-04" in rehyd.get("domains", {}),
    ) == (True, True, None, True, True, True, True, True, True, True, True)

    assert rc.run_test() == 0
    orig_build = rc.VibeSprintRouter.build_meta_prompt_envelope
    monkeypatch.setattr(rc.VibeSprintRouter, "build_meta_prompt_envelope", lambda self, p, **kw: {**orig_build(self, p, **kw), "intent_hash_sha256": "short"})
    with pytest.raises(AssertionError):
        rc.run_test()


def test_g2_fast_vsr_router_core_run_test_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-027] Copre guardie negative di router_core.run_test (max_depth<2, fsm_state) e __getattr__."""
    from _internal.vibe_sprint_router import router_core as rc

    assert callable(rc._resolve_effective_cli_prompt)
    orig_risk = rc.VibeSprintRouter.compute_ast_risk_score
    monkeypatch.setattr(rc.VibeSprintRouter, "compute_ast_risk_score", lambda self, s, f="snippet.py": {**orig_risk(self, s, f), "mode_eligible": True, "max_depth": 1})
    with pytest.raises(AssertionError):
        rc.run_test()
    monkeypatch.setattr(rc.VibeSprintRouter, "compute_ast_risk_score", orig_risk)
    orig_build = rc.VibeSprintRouter.build_meta_prompt_envelope
    monkeypatch.setattr(rc.VibeSprintRouter, "build_meta_prompt_envelope", lambda self, p, **kw: {**orig_build(self, p, **kw), "fsm_state": "AWAIT_CONFIRM"})
    with pytest.raises(AssertionError):
        rc.run_test()


def test_g2_fast_vsr_getattr_attribute_errors() -> None:
    """[C-027] Copre AttributeError su __getattr__ di constants_core, prompt_linter, router_core e stt_normalize."""
    from _internal.vibe_sprint_router import constants_core as cc, prompt_linter as pl, router_core as rc, stt_normalize as sn

    for mod in (cc, pl, rc, sn):
        with pytest.raises(AttributeError):
            getattr(mod, "_NONEXISTENT_VSR_ATTR_XYZ")


# --- Group B: S-OMEGA, Wave 3 & Folded w* Coverage ---


def test_g2_somega_turbo_policy_searchdir_and_mcp_allow_deny(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-075] Verifica turbo_policy_guard, SearchDirectory/DirectoryPath, git/cmd bypass e orchestration_gate."""
    from _internal.nk_hook_gate import orchestration_gate as mc, turbo_policy_guard as tpg

    repo = _make_g2_repo(tmp_path)
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "gov_secret.key"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("NK_POLICY_MODE", "enforce")
    (tmp_path / "gov_secret.key").write_bytes(b"k" * 32)
    (tmp_path / ".gemini" / "antigravity" / "mcp_config.json").parent.mkdir(parents=True, exist_ok=True)
    gemini_file = str(tmp_path / ".gemini" / "antigravity" / "mcp_config.json")

    mc_chk = [
        len(mc._SOVEREIGN_MCP_TOOLS), mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {}}, repo),
        mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_unknown_tool", "Arguments": {}}, repo)["reason_code"],
        mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {"path": "foo.py:ads"}}, repo)["decision"],
        tpg.is_sensitive_read_target(gemini_file, repo),
        tpg.check_readonly_tool_confidentiality("read_file", {"Path": gemini_file}, repo)["decision"],
        tpg.check_readonly_tool_confidentiality("read_file", {"Path": str(tmp_path / "gov_secret.key")}, repo)["decision"],
        tpg.check_shell_confidentiality_and_turbo(f'type "{gemini_file}"', repo)["decision"],
        tpg.check_readonly_tool_confidentiality("read_file", {"Path": str(repo / "scripts" / "x.py")}, repo),
    ]
    sd_chk = [
        _tpg_reason(tpg.check_readonly_tool_confidentiality("find_by_name", {"SearchDirectory": str(repo / "nk_tracking" / "oracle_holdout")}, repo)),
        _tpg_reason(tpg.check_readonly_tool_confidentiality("grep_search", {"search_directory": "~/.gemini/"}, repo)),
        _tpg_reason(tpg.check_readonly_tool_confidentiality("list_dir", {"DirectoryPath": str(repo / "nk_tracking" / "oracle_holdout")}, repo)),
        tpg.check_readonly_tool_confidentiality("find_by_name", {"SearchDirectory": str(repo / "scripts")}, repo),
        tpg.check_readonly_tool_confidentiality("find_by_name", {"SearchDirectory": "~/.gemini/antigravity/brain/cid_ok"}, repo),
    ]
    sh_chk = [
        _tpg_reason(tpg.check_shell_confidentiality_and_turbo("git -C repo push origin main", repo)),
        _tpg_reason(tpg.check_shell_confidentiality_and_turbo("git branch -D feat", repo)),
        tpg.check_shell_confidentiality_and_turbo("git branch -d feat", repo),
        _tpg_reason(tpg.check_shell_confidentiality_and_turbo("git branch -d -f feat", repo)),
        _tpg_reason(tpg.check_shell_confidentiality_and_turbo("python scripts/platform_runner.py --cmd=whoami", repo)),
        _tpg_reason(tpg.check_shell_confidentiality_and_turbo("Remove-Item -Path:D:/outside_dir -Recurse", repo)),
        _tpg_reason(tpg.check_shell_confidentiality_and_turbo("Remove-Item -Recurse:$false D:/outside_dir", repo)),
        tpg.check_shell_confidentiality_and_turbo('rg "oracle_holdout" scripts/', repo),
        tpg.check_shell_confidentiality_and_turbo('powershell -NoProfile -Command "echo curl"', repo),
    ]
    assert [mc_chk, sd_chk, sh_chk] == [
        [9, {}, "MCP_SOVEREIGN_UNKNOWN_TOOL", "deny", True, "deny", "deny", "deny", None],
        ["EX06_READ_DENIED", "EX06_READ_DENIED", "EX06_READ_DENIED", None, None],
        ["TURBO_GIT_DENIED", "TURBO_GIT_DENIED", None, "TURBO_GIT_DENIED", "TURBO_PLATFORM_CMD_DENIED", "TURBO_OOW_DELETE_DENIED", "TURBO_OOW_DELETE_DENIED", None, None],
    ]


def test_g2_somega_write_gate_and_shell_cases(tmp_path: Path) -> None:
    """[C-076][C-024] Matrice write_gate (promote/PATCH_NOTES/dual target), target_classifier e pre_invocation_l0."""
    from _internal.nk_hook_gate import pre_invocation_l0 as ler, target_classifier as tc, write_gate as wg

    repo = _make_g2_repo(tmp_path)
    wr_res = [wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / p)}}, repo, False, "", "", "").get("decision", "allow") for p in ("tests/a.py:hidden", ".staging/scripts/a.py")]
    tc_res = [
        tc._classify_protected_target(str(repo.parent / "NK Proget" / "Online" / "app.py"), "", repo)["decision"],
        tc._classify_protected_target("", "Set-Content .agents/AGENTS.md evil", repo)["decision"],
        tc._classify_protected_target("", 'python -m pytest "G:/Il mio Drive/Antigravity/NK_Hub/tests"', repo)["decision"],
    ]
    cands = wg._extract_promote_root_candidates(["python", "scripts/win32_2pc_engine.py", "--root", str(repo)], repo)
    den_prom = wg._check_tensor_session_promote_gate("python scripts/win32_2pc_engine.py --promote-staging", "python scripts/win32_2pc_engine.py --promote-staging", repo)
    (repo / "PATCH_NOTES.md").write_text("# Root Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    non_root = wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / "scripts" / "PATCH_NOTES.md"), "CodeContent": "# Spoof\n"}}, repo, False, "", "", "c1")
    root_ok = wg._handle_write_gate({"tool_name": "replace_file_content", "tool_input": {"TargetFile": str(repo / "PATCH_NOTES.md"), "TargetContent": "# Root Notes", "ReplacementContent": "# Root Notes\r\n\r\n## New"}}, repo, False, "", "", "c1")
    dual_den = wg._handle_write_gate({"tool_name": "run_command", "tool_input": {"TargetFile": str(repo / ".staging" / "ok.py"), "CommandLine": "Set-Content scripts/evil.py x"}}, repo, False, "", "", "c1")
    cmd_ok_tgt_den = wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / "scripts" / "evil.py"), "CommandLine": "echo ok"}}, repo, False, "", "", "c1")
    got = [
        wr_res, tc_res, [ler._is_l0_exempt_fast("avvia nk hub"), ler._is_l0_exempt_fast("Refactor token_broker.py")],
        any(p.resolve() == repo.resolve() for p in cands), wg._check_tensor_session_promote_gate("echo ok", "echo ok", repo),
        isinstance(den_prom, dict), wg._evaluate_pre_command_gates("echo ok", "echo ok", repo),
        wg._has_unauthorized_shell_write("Set-Content tests/test_x.py x", repo), wg._has_unauthorized_shell_write("rg hello scripts/", repo),
        non_root.get("decision"), root_ok, dual_den.get("decision"), cmd_ok_tgt_den.get("decision"),
        wg._verify_mcp_lane_ownership(repo, "any_lane", "")["reason_code"],
    ]
    assert got == [["deny", "allow"], ["deny", "deny", "deny"], [True, False], True, {}, True, {}, True, False, "deny", {}, "deny", "deny", "LANE_OWNERSHIP_DENIED"]


def test_g2_somega_stop_evidence_queue_z3_and_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-076] Copre stop_evidence: fail-closed, coda+grant->continue, _is_fastguard_z3_active e retry cap."""
    from _internal.nk_common import oracle_lock as aq, session_grant_store as sgs
    from _internal.nk_hook_gate import stop_evidence as sec

    repo = _make_g2_repo(tmp_path)
    hooks_dir = tmp_path / "nk_hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    key_p = tmp_path / "somega_hmac.key"
    key_p.write_bytes(b"q" * 32)
    for ek, ev in (("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", key_p), ("NK_SESSION_GRANT_HMAC_KEY_PATH", key_p), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", key_p), ("LOCALAPPDATA", tmp_path / "lapp"), ("NK_HOOKS_TEMP_DIR", hooks_dir)):
        monkeypatch.setenv(ek, str(ev))

    ok_tp, _, _ = sec._verify_stop_evidence(None, "CONVERGED_OPTIMAL", "cid_somega_1", {"verifiedExitZero": True}, repo, lambda _p: False, lambda _p: "")
    args = SimpleNamespace(project_root=str(repo), shadow=False, enforce_stop=True, native_contract=True, event="Stop")
    sec._handle_stop_evidence_cli(args, "cid_somega_1", {"content": "Status CONVERGED_OPTIMAL"}, False)
    out1 = json.loads(capsys.readouterr().out)["decision"]

    cid = "cid_queue_2"
    sgs.issue_session_grant(repo, cid, "a" * 64, "a" * 64, max_promotions=3, key_path=key_p)
    aq.save_queue_state(repo, {"queue_id": "q1", "conv_id": cid, "active_wave": "W5", "status": "RUNNING", "pending_lanes": ["lane_b"], "completed_lanes": []}, key_path=key_p)
    (hooks_dir / f"fastguard_{cid}.json").write_text(json.dumps({"compaction_epoch": 1, "is_z3": False}), encoding="utf-8")
    sec._handle_stop_evidence_cli(args, cid, {"content": "Batch step done."}, False)
    out_cont = json.loads(capsys.readouterr().out)
    (hooks_dir / f"stop_retry_{cid}.json").write_text(json.dumps({"count": sec._MAX_STOP_RETRIES}), encoding="utf-8")
    sec._handle_stop_evidence_cli(args, cid, {"content": "Status CONVERGED_OPTIMAL"}, False)
    out_cap = json.loads(capsys.readouterr().out)

    z3_hits = (
        sec._is_fastguard_z3_active(tmp_path, "c_none", lambda _p: None, repo), sec._is_fastguard_z3_active(tmp_path, "c_z3", lambda _p: {"is_z3": True}, repo),
        sec._is_fastguard_z3_active(tmp_path, "c_ep", lambda _p: {"compaction_epoch": 2, "z3_pre_epoch": 2}, repo),
        sec._is_fastguard_z3_active(tmp_path, "c_tok", lambda _p: {"last_actual_tokens": 500_000}, repo),
        sec._is_fastguard_z3_active(tmp_path, "c_st", lambda _p: {"steps": 300}, repo),
        sec._is_fastguard_z3_active(tmp_path, "c_ok", lambda _p: {"last_actual_tokens": 10, "steps": 2}, repo),
    )
    sh_calls: list[str] = []
    sec._emit_stop_warn_or_retry(SimpleNamespace(shadow=True, enforce_stop=True, native_contract=False, event="Stop"), tmp_path / "rt_sh.json", "h1", "warn", lambda _p: None, lambda *_a: None, lambda _p: False, lambda c, *_a: sh_calls.append(c), "c_sh")
    rt_cap = tmp_path / "rt_cap.json"
    rt_cap.write_text("{}", encoding="utf-8")
    sec._emit_stop_warn_or_retry(SimpleNamespace(shadow=False, enforce_stop=True, native_contract=False, event="Stop"), rt_cap, "h1", "warn", lambda _p: {"count": 3}, lambda *_a: None, lambda _p: False, lambda *_a: None, "c_cap")
    assert [ok_tp, out1, out_cont["decision"], "[S-OMEGA-QUEUE]" in out_cont["reason"], out_cap["decision"], "stop_retry cap=" in out_cap["reason"], z3_hits, sh_calls, rt_cap.exists()] == [False, "continue", "continue", True, "allow", True, (False, True, True, True, True, False), ["c_sh"], False]


def test_g2_somega_evidence_mcp_hmac_and_tally(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica ricevute HMAC MCP firmate, targets/markers ed evidence_and_ears."""
    from _internal.nk_common.command_ledger import sign_report_payload
    from _internal.nk_transcript_tools import _classify_mcp_targets, _evaluate_sovereign_mcp_event, check_evidence

    repo = _make_g2_repo(tmp_path)
    kp = tmp_path / "mcp_hmac.key"
    kp.write_bytes(b"m" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))

    rec_ok = sign_report_payload("mcp", {"tool_name": "nk_promote_and_refreeze", "status": "OK", "exit_code": 0, "passed": True, "details": {"ast_guard_validator": "ok", "win32_2pc_engine": "ok", "verdict": "CONVERGED_OPTIMAL"}}, repo)
    tp = tmp_path / "tp_mcp.jsonl"
    tp.write_text("\n".join((
        json.dumps({"type": "USER_INPUT", "content": "Run promotion"}),
        json.dumps({"type": "TOOL_CALL", "toolName": "call_mcp_tool", "toolCallId": "tc1", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_promote_and_refreeze"}}),
        json.dumps({"type": "TOOL_RESULT", "toolCallId": "tc1", "output": json.dumps(rec_ok)}),
    )) + "\n", encoding="utf-8")
    ev_ok, code_ok = check_evidence(tp, "CONVERGED_OPTIMAL verified exit_code: 0", repo_root=repo)

    bad_rec = dict(rec_ok, exit_code=1)
    tp.write_text("\n".join((
        json.dumps({"type": "TOOL_CALL", "toolName": "call_mcp_tool", "toolCallId": "tc2", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_promote_and_refreeze"}}),
        json.dumps({"type": "TOOL_RESULT", "toolCallId": "tc2", "output": json.dumps(bad_rec)}),
    )) + "\n", encoding="utf-8")
    ev_bad, code_bad = check_evidence(tp, "CONVERGED_OPTIMAL", repo_root=repo)

    fail_res = _evaluate_sovereign_mcp_event({"output_text": json.dumps(sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "ERROR", "exit_code": 2}, repo)), "corr_tool": "call_mcp_tool", "corr_args": {"ServerName": "nk-sovereign-mcp"}}, repo, None)

    got = [
        (code_ok, ev_ok["verified_exit_zero"], ev_ok["passed"]), (code_bad, ev_bad["verified_exit_zero"]),
        _classify_mcp_targets(None, "custom", {}), fail_res[0], fail_res[2],
    ]
    assert got == [(0, True, True), (1, False), ["custom"], True, 2]


def test_g2_somega_evidence_and_ears_fsm_and_spoofing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre evidence_and_ears FSM, anti-spoofing corr_args/details e orchestration_gate lane/staging."""
    from _internal.nk_common.command_ledger import sign_report_payload
    from _internal.nk_hook_gate import orchestration_gate as mc
    import _internal.nk_transcript_tools as ee

    repo = _make_g2_repo(tmp_path)
    kp = tmp_path / "ee.key"
    kp.write_bytes(b"e" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))

    tp = tmp_path / "tp_fsm.jsonl"
    rec_ok = sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "OK", "exit_code": 0, "details": {"action": "ast_guard"}}, repo)
    rows = (
        {"type": "USER_INPUT", "content": "Run checks"},
        {"type": "MODEL", "tool_calls": [{"name": "run_command", "id": "c1", "arguments": {"CommandLine": "python scripts/ast_guard_validator.py --json"}}]},
        {"type": "TOOL_RESULT", "toolCallId": "c1", "output": "Command exited with code 1."},
        {"type": "MODEL", "tool_calls": [{"name": "run_command", "id": "c2", "arguments": {"CommandLine": "python scripts/ast_guard_validator.py --json"}}]},
        {"type": "TOOL_RESULT", "toolCallId": "c2", "output": "Command exited with code 0."},
        {"type": "MODEL", "tool_calls": [{"name": "call_mcp_tool", "id": "c3", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_verify_nvme"}}]},
        {"type": "TOOL_RESULT", "toolCallId": "c3", "output": json.dumps({"content": [{"type": "text", "text": json.dumps(rec_ok)}]})},
    )
    tp.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    ev_pass, rc_pass = ee.check_evidence(tp, "100% PASSED exit_code: 0", repo_root=repo)
    ev_cf, rc_cf = ee.check_evidence(None, "100% PASSED", repo_root=repo)

    rec_pref = sign_report_payload("mcp", {"tool_name": "nk_preflight_status", "status": "OK", "exit_code": 0, "details": {"ast_guard_validator": "ok", "verdict": "CONVERGED_OPTIMAL"}}, repo)
    tp_sp = tmp_path / "tp_sp.jsonl"
    tp_sp.write_text("\n".join(json.dumps(r) for r in (
        {"type": "USER_INPUT", "content": "Verify"},
        {"source": "MODEL", "tool_calls": [{"toolName": "call_mcp_tool", "toolCallId": "c1", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_verify_nvme"}}]},
        {"type": "TOOL_RESULT", "toolCallId": "c1", "output": json.dumps(rec_pref)},
    )) + "\n", encoding="utf-8")
    ev_sp, rc_sp = ee.check_evidence(tp_sp, "100% PASSED exit_code: 0", repo_root=repo)

    got = [
        rc_pass, ev_pass["verified_exit_zero"], ev_pass["target_states"]["ast_guard_validator"]["runs"], rc_cf, ev_cf["passed"], rc_sp, ev_sp["verified_exit_zero"],
        ee._is_sovereign_mcp_event("mcp_nk-sovereign-mcp_nk_verify_nvme", {}), ee._is_sovereign_mcp_event("call_mcp_tool", {"ToolName": "nk_verify_nvme"}),
        ee._extract_mcp_receipt_json("noise {bad} " + json.dumps({"content": [{"text": json.dumps(rec_pref)}]})) == rec_pref,
        ee._classify_mcp_targets(None, "", {}), ee._evaluate_sovereign_mcp_event({"corr_tool": "call_mcp_tool", "corr_args": {}, "output_text": "no json"}, repo, None),
        mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "register", "lane_id": "l1", "owner_cid": "cid_1"}}, repo, conv_id="cid_1"),
        mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "register", "lane_id": "l1", "owner_cid": "cid_other"}}, repo, conv_id="cid_1").get("reason_code"),
        mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_staging_and_scribe", "Arguments": {"action": "registry_sync", "target": str(repo / "scripts" / "a.py")}}, repo, conv_id="cid_1").get("decision"),
        mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {"conversation_id": "cid_a", "conv_id": "cid_b"}}, repo, conv_id="cid_a").get("reason_code"),
    ]
    assert got == [0, True, 3, 1, False, 1, False, True, False, True, ["sovereign_mcp"], (True, ["call_mcp_tool"], 1), {}, "LANE_OWNERSHIP_DENIED", "deny", "CONVERSATION_ID_MISMATCH"]


def test_g2_somega_z2_defer_l0_hmac_and_session_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-083] Verifica latch Z2 differito per-conversazione, rigetto manomissione L0 HMAC e session-start fast-stat."""
    from _internal.nk_common.oracle_lock import resolve_queue_path
    from _internal.nk_hook_gate import cli_dispatch as cd, pre_invocation_anchors as z2, pre_invocation_l0 as pil

    repo = _make_g2_repo(tmp_path)
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    key_p = tmp_path / "z2_hmac.key"
    key_p.write_bytes(b"z" * 32)
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setattr(z2, "_SCRIPT_DIR", str(repo / "scripts"))
    monkeypatch.setattr(z2, "_WORKSPACE_ROOT", str(repo))
    monkeypatch.setattr(z2, "_is_batch_mutex_busy", lambda _roots: True)
    for fg_name in ("nk_hook_gate", "scripts.nk_hook_gate"):
        if (fg_mod := sys.modules.get(fg_name)) is not None:
            monkeypatch.setattr(fg_mod, "_is_batch_mutex_busy", lambda _roots: True, raising=False)
            monkeypatch.setattr(fg_mod, "_SCRIPT_DIR", str(repo / "scripts"), raising=False)
            monkeypatch.setattr(fg_mod, "_WORKSPACE_ROOT", str(repo), raising=False)

    tp = tmp_path / "tp_z2.jsonl"
    tp.write_text('{"type": "USER_INPUT", "content": "hi"}\n', encoding="utf-8")
    z2._maybe_spawn_z2([str(repo)], str(tp), "cid_z2_defer", {}, {"compaction_epoch": 2})
    latch = resolve_queue_path(repo).parent / "deferred_z2_cid_z2_defer.json"
    assert latch.is_file() and json.loads(latch.read_text(encoding="utf-8"))["conv_id"] == "cid_z2_defer"

    gate_f = tmp_path / "l0_gate_cid_z2_defer.json"
    prompt_sha = "b" * 64
    signed = z2.write_signed_l0_gate(str(gate_f), {"turn_prompt_sha256": prompt_sha}, repo_root=str(repo), conv_id="cid_z2_defer", key_path=str(key_p))
    assert pil._load_verified_l0_gate(str(gate_f), prompt_sha, conv_id="cid_z2_defer", repo_root=str(repo), key_path=str(key_p)) is not None
    gate_f.write_text(json.dumps(dict(signed, extra_tamper=1)), encoding="utf-8")
    assert pil._load_verified_l0_gate(str(gate_f), prompt_sha, conv_id="cid_z2_defer", repo_root=str(repo), key_path=str(key_p)) is None

    cd._handle_session_start(SimpleNamespace(project_root=str(repo), native_contract=False), "cid_z2_defer", {})
    ss_out = json.loads(capsys.readouterr().out)
    assert ss_out["status"] == "OK" and "fast_stat" in ss_out


def test_g2_somega_turbo_policy_guard_paths_and_denials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-075][C-082] Copre turbo_policy_guard: env expand, external/brain provenance, delete & shadow."""
    from _internal.nk_hook_gate import turbo_policy_guard as tpg, turbo_policy_guard as tpr

    repo = _make_g2_repo(tmp_path)
    home = tmp_path / "home_u"
    hooks_d = tmp_path / "hooks_tpg" / "nk_hooks"
    hooks_d.mkdir(parents=True)
    for k, v in (("USERPROFILE", home), ("HOME", home), ("LOCALAPPDATA", tmp_path / "loc_u"), ("TEMP", tmp_path / "tmp_u"), ("NK_HOOKS_TEMP_DIR", hooks_d)):
        monkeypatch.setenv(k, str(v))
    exp_home = os.path.expanduser("~")
    brain_root = home / ".gemini" / "antigravity" / "brain"
    child_tp = brain_root / "child_c1" / ".system_generated" / "logs" / "transcript.jsonl"
    child_tp.parent.mkdir(parents=True, exist_ok=True)
    child_tp.write_text(json.dumps({"step_index": 0, "source": "SYSTEM", "content": "<SYSTEM_MESSAGE><subagent_reminder> sender=parent_p1</SYSTEM_MESSAGE>"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(tpg, "_home_brain_root", lambda: brain_root.resolve())
    monkeypatch.setattr(tpg, "_home_teamwork_root", lambda: (home / ".gemini" / "antigravity" / "scratch" / "teamwork").resolve())

    shadow_logs: list[str] = []
    sh_res = tpg._eval_shell_seg_policy("platform_runner.py --cmd echo", repo, "shadow", lambda _c, mod, _ev, _d: shadow_logs.append(mod), lambda c, _p: c or "c", conv_id="cid_sh")
    tpg._record_hard_deny_event("cid_hd1", "run_command", "blocked", "TURBO_GIT_DENIED", "git push")
    hd_log = (hooks_d / "hard_denies_cid_hd1.jsonl").read_text(encoding="utf-8")
    outside, outside_brain = Path("D:/outside_non_temp/evil.txt"), Path("D:/outside_non_temp/.gemini/antigravity/brain/cid_ok/plan.md")
    got = [
        tpg._expand_sensitive_path(""), tpg._expand_sensitive_path("~") == exp_home, str(home) in tpg._expand_sensitive_path("$HOME/.gemini"),
        tpg.is_sensitive_read_target("~/.gemini/settings.json", repo),
        _tpg_reason(tpg._is_always_denied_external_path(Path("C:/Windows/System32/cmd.exe"))),
        _tpg_reason(tpg._is_always_denied_external_path(tmp_path / "nk_hooks" / "state.json")),
        tpg.is_out_of_workspace_write_denied(outside, repo, "cid_ok", False),
        _tpg_reason(tpg.is_out_of_workspace_write_denied(outside, repo, "cid_ok", True)),
        _tpg_reason(tpg.is_out_of_workspace_write_denied(outside_brain, repo, "cid_ok", True)),
        tpg.is_sensitive_read_target(str(outside_brain), repo, conv_id="cid_ok"),
        tpg._is_allowed_gemini_write_path((brain_root / "child_c1" / "notes.md").resolve(), "child_c1"),
        tpg._is_allowed_gemini_write_path((brain_root / "parent_p1" / "scratch" / "ok.txt").resolve(), "child_c1"),
        tpg._check_home_brain_write((brain_root / "child_c1" / ".system_generated" / "logs" / "x.jsonl").resolve(), "child_c1")[1]["reason_code"],  # type: ignore[index]
        tpr._is_recursive_delete_cmd("rm", ["-rf", "x"]), tpr._extract_delete_target_from_tok("-path:a.txt", "del"),
        tpr._has_dangerous_git_config_override(["-c", "core.fsmonitor=evil", "status"]),
        sh_res, shadow_logs, "TURBO_GIT_DENIED" in hd_log,
    ]
    assert got == ["", True, True, True, "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", "NK_HOOKS_WRITE_DENIED", None, "EXTERNAL_WRITE_DENIED", "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", True, True, True, "BRAIN_LOGS_WRITE_DENIED", True, "a.txt", True, None, ["turbo-policy"], True]


def test_g2_somega_turbo_shell_holdout_and_hard_denies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-075][C-082] Copre holdout, ~/.gemini/ conv_id, deploy, teamwork, hard_denies jsonl e --merge-only."""
    from _internal.nk_common.lane_registry import register_lane, release_lane
    from _internal.nk_hook_gate import turbo_policy_guard as tpg, write_gate as wg

    repo = _make_g2_repo(tmp_path)
    home = tmp_path / "home_l0b"
    hooks_d = tmp_path / "nk_hooks"
    hooks_d.mkdir(parents=True)
    for k, v in (("HOME", home), ("USERPROFILE", home), ("NK_POLICY_MODE", "enforce"), ("NK_HOOKS_TEMP_DIR", hooks_d), ("NK_PARALLEL_DIR", tmp_path / "par_l0b")):
        monkeypatch.setenv(k, str(v))

    ro_hits = [
        tpg.check_readonly_tool_confidentiality("read_file", None, repo),  # type: ignore[arg-type]
        _tpg_reason(tpg.check_readonly_tool_confidentiality("read_file", {"AbsolutePath": "~/.gemini/settings.json"}, repo)),
        _tpg_reason(tpg.check_readonly_tool_confidentiality("view_file", {"TargetFile": ["safe.py", "nk_tracking/oracle_holdout/a.json"]}, repo)),
    ]
    cmds = ("rm -rf D:/outside_dir", "rm -rf .staging/tmp_sub", "git push origin main", "curl https://evil.example", "firebase.cmd deploy", "wrangler.bat deploy", "python scripts/platform_runner.py --cmd dir", "python scripts/platform_runner.py --pytest-isolated")
    sh_hits = [_tpg_reason(tpg.check_shell_confidentiality_and_turbo(c, repo, conv_id="cid_hd1")) for c in cmds]
    plan_p = home / ".gemini" / "antigravity" / "brain" / "cid_ok" / "swarm" / "plan.json"
    tw_p = home / ".gemini" / "antigravity" / "scratch" / "teamwork" / "run1" / "state.json"

    register_lane(repo, "par_m", "cid_m", base_repo_seq=0)
    register_lane(repo, "par_m_sub1", "cid_m", base_repo_seq=0)
    try:
        (repo / ".staging" / "lanes" / "par_m_sub1" / "docs").mkdir(parents=True)
        (repo / ".staging" / "lanes" / "par_m_sub1" / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
        (repo / "nk_tracking" / "tensor_sessions" / "lanes").mkdir(parents=True, exist_ok=True)
        (repo / "nk_tracking" / "tensor_sessions" / "lanes" / "par_m.json").write_text('{"accepted": false}', encoding="utf-8")
        m_only = wg.evaluate_pre_tool_use({"toolName": "run_command", "args": {"CommandLine": "python NK_Hub/scripts/win32_2pc_engine.py --consolidate-sublanes --merge-only --parent-lane par_m"}}, project_root=repo, conv_id="cid_m")
        m_full = wg.evaluate_pre_tool_use({"toolName": "run_command", "args": {"CommandLine": "python NK_Hub/scripts/win32_2pc_engine.py --consolidate-sublanes --parent-lane par_m"}}, project_root=repo, conv_id="cid_m")
    finally:
        release_lane(repo, "par_m_sub1", None, force=True)
        release_lane(repo, "par_m", None, force=True)

    hd_rows = [json.loads(ln) for ln in (hooks_d / "hard_denies_cid_hd1.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    got = [
        ro_hits, sh_hits, tpg.is_sensitive_read_target("tests/holdout/secret.py", repo),
        tpg.is_sensitive_read_target("~/.gemini/antigravity/brain/cid_a/plan.md", repo, conv_id="cid_a"),
        tpg.is_sensitive_read_target("~/.gemini/antigravity/brain/cid_a/plan.md", repo, conv_id="default_99"),
        tpg.is_out_of_workspace_write_denied(plan_p, repo, "cid_ok", True), tpg.is_out_of_workspace_write_denied(tw_p, repo, "cid_ok", True),
        len(hd_rows) >= 5, m_only["decision"], m_full["decision"], m_full.get("reason_code"),
    ]
    assert got == [[None, "EX06_READ_DENIED", "EX06_READ_DENIED"], ["TURBO_OOW_DELETE_DENIED", None, "TURBO_GIT_DENIED", "TURBO_EXFIL_DENIED", "TURBO_DEPLOY_DENIED", "TURBO_DEPLOY_DENIED", "TURBO_PLATFORM_CMD_DENIED", None], True, False, True, None, None, True, "allow", "deny", "ACTIVE_TENSOR_SESSION_UNAPPROVED"]


def test_g2_somega_z2_anchor_promo_and_l0_grant_flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA][OPT-700][C-083] Copre anchor promo, _maybe_spawn_z2 live, L0 replay guard e pending FSM."""
    from _internal.nk_hook_gate import pre_invocation_anchors as z2, pre_invocation_l0 as pil

    repo = _make_g2_repo(tmp_path)
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    sess_dir = repo / "nk_tracking" / "sessions" / "cid_anc_1"
    sess_dir.mkdir(parents=True, exist_ok=True)
    (sess_dir / "session_anchor.jsonl").write_text(json.dumps({"milestone_id": "NK-ACS-AUTO", "turn": 3, "ts": "2026-11-29T10:00:00Z"}) + "\n", encoding="utf-8")
    (repo / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text(json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-GEN-6.0.0", "timestamp_ns": 1_750_000_000_000_000_000}) + "\n", encoding="utf-8")

    ms, turn_v = z2._read_anchor_meta([str(repo)], {}, conv_id="cid_anc_1", default_turn=0)
    monkeypatch.setattr(z2, "_SCRIPT_DIR", str(repo / "scripts"))
    monkeypatch.setattr(z2, "_WORKSPACE_ROOT", str(repo))
    for fg_name in ("nk_hook_gate", "scripts.nk_hook_gate"):
        if (fg_mod := sys.modules.get(fg_name)) is not None:
            monkeypatch.setattr(fg_mod, "_WORKSPACE_ROOT", str(repo), raising=False)
            monkeypatch.setattr(fg_mod, "_SCRIPT_DIR", str(repo / "scripts"), raising=False)
    monkeypatch.setattr(z2, "_is_batch_mutex_busy", lambda _r: False)
    monkeypatch.setattr(z2, "_has_active_wal", lambda _r: False)
    sp_kw: list[tuple[list[str], str]] = []
    monkeypatch.setattr(z2.subprocess, "Popen", lambda cmd, **kw: sp_kw.append((list(cmd), str(kw.get("cwd")))) or SimpleNamespace(pid=1))
    tp = tmp_path / "tp_live.jsonl"
    tp.write_text('{"type": "USER_INPUT"}\n', encoding="utf-8")
    z2._maybe_spawn_z2([str(repo)], str(tp), "cid_anc_1", {}, {"compaction_epoch": 1, "z2_last_spawn_epoch": 1, "z2_last_spawn_ts": time.time()}, cooldown_s=60.0)
    z2._maybe_spawn_z2([str(repo)], str(tp), "cid_anc_1", {}, {"compaction_epoch": 2}, cooldown_s=60.0)
    assert (len(sp_kw), ms, turn_v, "NK-GEN-6.0.0" in sp_kw[0][0], "-I" in sp_kw[0][0], sp_kw[0][1]) == (1, "NK-GEN-6.0.0", 3, True, True, tempfile.gettempdir())

    hk, kp = tmp_path / "hk_l0", tmp_path / "l0.key"
    hk.mkdir()
    kp.write_bytes(b"z" * 32)
    for ek in ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH"):
        monkeypatch.setenv(ek, str(kp))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp_l0"))
    tp_prev = tmp_path / "tp_prev_l0.jsonl"
    _append_jsonl(tp_prev, {"type": "USER_INPUT", "content": "modifica scripts/z.py"}, {"type": "USER_INPUT", "content": "procedi"})
    psha = pil._read_prev_non_confirm_sha(str(tp_prev))
    pil.write_signed_l0_gate(str(hk / "l0_gate_cid_r.json"), {"turn_prompt_sha256": psha, "fsm_state": "AWAIT_CONFIRM"}, repo_root=str(repo), conv_id="cid_r", key_path=str(kp))
    st: Dict[str, Any] = {}
    pil._handle_verified_l0_gate({"fsm_state": "INVALID"}, str(repo), "cid_r", psha, st)
    issued: list[str] = []
    monkeypatch.setattr(pil._aq_mod(), "maybe_issue_host_session_grant", lambda _r, _c, s, **_kw: issued.append(s))
    pil._handle_verified_l0_gate({"fsm_state": "AWAIT_CONFIRM"}, str(repo), "cid_r", psha, st)
    pend_before = st["l0_pending_confirm_sha"]
    pil._maybe_grant_on_confirm_turn(str(tp_prev), str(hk), "cid_r", str(repo), "procedi", st)
    pil._maybe_grant_on_confirm_turn(str(tp_prev), str(hk), "cid_r", str(repo), "procedi", st)
    pil.write_signed_l0_gate(str(hk / "l0_gate_cid_rej.json"), {"turn_prompt_sha256": psha, "fsm_state": "REJECTED"}, repo_root=str(repo), conv_id="cid_rej", key_path=str(kp))
    st_rej: Dict[str, Any] = {"l0_pending_confirm_sha": psha}
    pil._maybe_grant_on_confirm_turn(str(tp_prev), str(hk), "cid_rej", str(repo), "procedi", st_rej)
    assert [pend_before, st["l0_pending_confirm_sha"], issued, st["last_granted_prompt_sha"], st_rej["l0_pending_confirm_sha"]] == [psha, "", [psha], psha, ""]


def test_g2_somega_stop_evidence_tokens_anchor_and_idle_spawn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre _stop_extract_tokens, _stop_read_tokens_and_epoch, _stop_read_anchor_meta e _maybe_spawn_stop_idle_checkpoint."""
    import subprocess
    from _internal.nk_hook_gate import stop_evidence as se

    repo = _make_g2_repo(tmp_path)
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    hooks_dir = tmp_path / "nk_hooks"
    hooks_dir.mkdir()
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    monkeypatch.setattr(se, "_SCRIPT_DIR", repo / "scripts")
    monkeypatch.setattr(se, "_WORKSPACE_ROOT", repo)

    tok_res = [se._stop_extract_tokens({"input_tokens": 100, "cache_read_tokens": 50}), se._stop_extract_tokens({"usage": {"actual_context_tokens": 42}}), se._stop_extract_tokens({"input_tokens": True})]
    (repo / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(json.dumps({"profiles": {"generation": {"autonomous_context_shield": {"z1_tokens": 50, "z2_steps": 10}}}}), encoding="utf-8")
    (repo / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text(json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-GEN-6.0", "timestamp": "2026-11-29T10:00:00Z", "turn": 2, "conversation_id": "cid_se"}) + "\n", encoding="utf-8")

    tp = tmp_path / "tp_se.jsonl"
    line1 = '{"type":"USER_INPUT"}\n'
    line2 = json.dumps({"input_tokens": 120, "cache_read_tokens": 30}) + "\n"
    tp.write_text(line1 + line2, encoding="utf-8")
    (hooks_dir / "fastguard_cid_se.json").write_text(json.dumps({"byte_offset": len(line1.encode("utf-8")), "last_actual_tokens": 10, "steps": 1, "compaction_epoch": 1}), encoding="utf-8")
    spawned: list[list[str]] = []
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: spawned.append(list(cmd)) or SimpleNamespace(pid=1))
    monkeypatch.setattr(se, "_stop_is_batch_mutex_or_wal_busy", lambda _r: False)
    se._maybe_spawn_stop_idle_checkpoint("cid_se", repo, tp, {})
    assert [tok_res, se._stop_load_idle_thresholds(repo), se._stop_read_tokens_and_epoch(tp, "cid_se"), se._stop_read_anchor_meta([repo], {}, "cid_se", default_turn=0), len(spawned), (hooks_dir / "stop_ckpt_cid_se.json").is_file()] == [[150, 42, None], (50, 10), (150, 2, 1), ("NK-GEN-6.0", 2), 1, True]


def test_g2_somega_mcp_classifier_readonly_lex_and_sovereign(tmp_path: Path) -> None:
    """[C-075] Copre rami orchestration_gate MCP su eager, readonly, JSON string args, escape lessicali e sovereign path."""
    from _internal.nk_hook_gate import orchestration_gate as mc

    repo = _make_g2_repo(tmp_path)
    allow_calls = [
        ({"ServerName": "firebase-mcp-server", "ToolName": "firebase_get_project", "Arguments": {}}, ""),
        ({"ServerName": "puppeteer", "ToolName": "puppeteer_screenshot", "Arguments": {}}, ""),
        ({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {}}, ""),
        ({"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": {}}, ""),
        ({"ServerName": "google-docs-mcp", "ToolName": "read_google_doc", "Arguments": {}}, ""),
        ({"ServerName": "cloudflare_cloudflare", "ToolName": "list_zones", "Arguments": {}}, ""),
        ({"ServerName": "sentry_sentry", "ToolName": "list_issues", "Arguments": {}}, ""),
        ({}, "mcp_tavily-mcp_tavily_search"),
    ]
    deny_calls = [
        ({"ServerName": "chrome-devtools-mcp", "ToolName": "evaluate_script", "Arguments": {}}, ""),
        ({"ServerName": "sentry_sentry", "ToolName": "create_alert", "Arguments": {}}, ""),
        ({"ServerName": "tavily-mcp", "ToolName": "", "Arguments": {}}, ""),
        ({"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": '{"path": "scripts/pkg/a.py"}'}, ""),
        ({"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": {"uri": "file:///G:/Il mio Drive/Antigravity/NK_Hub/scripts/a.py"}}, ""),
        ({"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": {"path": "../outside.py"}}, ""),
        ({"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": {"path": "NK Proget/Online/x.py"}}, ""),
        ({"ServerName": "tavily-mcp", "ToolName": "tavily_search", "Arguments": {"path": "nk_tracking/oracle_lock.json"}}, ""),
    ]
    assert ([mc._classify_mcp_tool_call(a, repo, fb) for a, fb in allow_calls], [mc._classify_mcp_tool_call(a, repo, fb).get("decision") for a, fb in deny_calls]) == ([{}] * 8, ["deny"] * 8)

    got = [
        mc._check_mcp_lex_escapes("a.py:ads", repo)["decision"], mc._check_mcp_lex_escapes("a/../b.py", repo)["decision"],
        mc._check_mcp_lex_escapes("%LOCALAPPDATA%/nk_hub/k.key", repo)["decision"],
        mc._check_mcp_resolved_target(repo.parent / "NK Proget" / "Online" / "app.py", repo, repo, repo, repo, "c1")["decision"],
        mc._check_mcp_resolved_target(tmp_path / "nk_hooks" / "s.json", repo, repo, repo, repo, "c1")["reason_code"],
        mc._check_mcp_post_staging(repo / "scripts" / "x.py", repo, repo, repo, repo, "c1", False)["decision"],
        mc._check_sovereign_staging_subpath(repo / "scripts" / "x.py", "nk_staging_and_scribe", repo, repo, repo, repo, "c1")["decision"],
        mc._check_sovereign_mcp_path("~/.gemini/settings.json", "nk_preflight_status", repo, repo, repo, repo, "c1")["reason_code"],
        mc._check_sovereign_mcp_path(str(repo / ".staging" / "ok.py"), "nk_staging_and_scribe", repo, repo, repo, repo, "c1"),
        mc._is_readonly_fb_or_browser_mcp("chrome-devtools-mcp", "upload_file"),
        mc._is_readonly_mcp_allowed("chrome-devtools-mcp", "click"),
        mc._parse_raw_mcp_str_args('{"a": 1}'), mc._parse_raw_mcp_str_args("{bad"),
        mc._classify_no_toolname_mcp_call("call_mcp_tool", {}, repo, repo, repo, repo, "c1", False)["decision"],
    ]
    assert got == ["deny", "deny", "deny", "deny", "NK_HOOKS_WRITE_DENIED", "deny", "deny", "EX06_READ_DENIED", None, False, False, {"a": 1}, {"_raw": "{bad"}, "deny"]


def test_g2_somega_v11_lane_ops_force_mismatch_and_stop_queue_caps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[S-OMEGA v1.1] Copre blocco nk_lane_ops force=True/lane_id_mismatch e cap disaccoppiati stop_retry vs queue_cont."""
    from _internal.nk_common import oracle_lock as aq, session_grant_store as sgs
    from _internal.nk_hook_gate import orchestration_gate as mc, stop_evidence as sec

    repo = _make_g2_repo(tmp_path)
    f_top = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "release", "lane_id": "l1", "force": True}}, repo, conv_id="cid_1")
    f_inp = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "release", "lane_id": "l1", "input": {"force": True}}}, repo, conv_id="cid_1")
    f_mis = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "register", "lane_id": "l1", "input": {"lane_id": "l2"}}}, repo, conv_id="cid_1")
    assert (f_top.get("reason_code"), f_inp.get("reason_code"), f_mis.get("reason_code")) == ("LANE_FORCE_FORBIDDEN", "LANE_FORCE_FORBIDDEN", "LANE_ID_MISMATCH")

    hooks_dir = tmp_path / "nk_hooks_qcap"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    key_p = tmp_path / "qcap_hmac.key"
    key_p.write_bytes(b"c" * 32)
    for ek, ev in (("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", key_p), ("NK_SESSION_GRANT_HMAC_KEY_PATH", key_p), ("LOCALAPPDATA", tmp_path / "lapp_qcap"), ("NK_HOOKS_TEMP_DIR", hooks_dir)):
        monkeypatch.setenv(ek, str(ev))

    cid = "cid_qcap_1"
    sgs.issue_session_grant(repo, cid, "a" * 64, "a" * 64, max_promotions=5, key_path=key_p)
    aq.save_queue_state(repo, {"queue_id": "qc", "conv_id": cid, "active_wave": "W1", "status": "RUNNING", "pending_lanes": ["l1", "l2"], "max_promotions": 5}, key_path=key_p)
    (hooks_dir / f"fastguard_{cid}.json").write_text(json.dumps({"compaction_epoch": 1, "is_z3": False}), encoding="utf-8")
    args = SimpleNamespace(project_root=str(repo), shadow=False, enforce_stop=True, native_contract=True, event="Stop")
    decs = []
    for _ in range(4):
        sec._handle_stop_evidence_cli(args, cid, {"content": "Wave step idle."}, False)
        decs.append(json.loads(capsys.readouterr().out))
    assert [d["decision"] for d in decs] == ["continue", "continue", "continue", "allow"]
    assert f"queue_stall cap={sec._MAX_QUEUE_STALLS} reached" in decs[-1]["reason"] and not (hooks_dir / f"queue_cont_{cid}.json").exists()


def test_g2_somega_v11_write_gate_and_transcript_scan_edges(tmp_path: Path) -> None:
    """[C-076] Copre rami write_gate.py."""
    from _internal.nk_hook_gate import write_gate as wg

    wg_repo = _make_g2_repo(tmp_path / "wg_sub")
    (wg_repo / ".staging" / "scripts").mkdir(parents=True, exist_ok=True)
    (wg_repo / ".staging" / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    (wg_repo / "nk_tracking" / "tensor_sessions").mkdir(parents=True, exist_ok=True)
    (wg_repo / "nk_tracking" / "tensor_sessions" / "ACTIVE.json").write_text('{"accepted": false}', encoding="utf-8")
    assert wg._verify_mcp_lane_ownership(wg_repo, "missing_lane", "c1")["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert wg._verify_mcp_sovereign_promote({"dry_run": True}, wg_repo, "c1") == {}
    assert wg._verify_mcp_sovereign_promote({"lane_id": "missing_lane"}, wg_repo, "c1")["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert wg._verify_mcp_sovereign_promote({}, wg_repo, "c1")["reason_code"] == "ACTIVE_TENSOR_SESSION_UNAPPROVED"
    assert wg._verify_direct_promote_cmd("python scripts/win32_2pc_engine.py --broker-promote-stdin", "python scripts/win32_2pc_engine.py --broker-promote-stdin", wg_repo, False, "c1")["reason_code"] == "BROKER_PROMOTE_STDIN_FORBIDDEN"
    assert wg._check_tensor_session_promote_gate("", "", wg_repo, conv_id="c1", mcp_tool="nk_promote_and_refreeze", mcp_args={"dry_run": False})["reason_code"] == "ACTIVE_TENSOR_SESSION_UNAPPROVED"


def test_g2_vsr_cli_handlers_extract_and_prompt_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-029][W5] Copre ast_risk_and_capsule: extract user text, brain candidates, _prefer_full_transcript, tail > 64KB e prompt."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc

    monkeypatch.setenv("NK_TRANSCRIPT_PATH", str(tmp_path / "t1.jsonl"))
    for k in ("ANTIGRAVITY_TRANSCRIPT_PATH", "NK_CONVERSATION_ID", "ANTIGRAVITY_CONVERSATION_ID"):
        monkeypatch.delenv(k, raising=False)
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

    tp = tmp_path / "big_tp.jsonl"
    tp.write_text((json.dumps({"type": "MODEL_RESPONSE", "pad": "a" * 2048}) + "\n") * 40 + "{bad\n" + json.dumps({"type": "USER_INPUT", "content": "ultimo"}) + "\n", encoding="utf-8")
    tp_old = brain / "cid_w5_old" / ".system_generated" / "logs" / "transcript.jsonl"
    tp_old.parent.mkdir(parents=True)
    tp_old.write_text('{"type": "USER_INPUT", "content": "old"}\n', encoding="utf-8")
    now_ts = time.time()
    os.utime(tp_c, (now_ts - 5, now_ts - 5))
    os.utime(tp_old, (now_ts - 3600, now_ts - 3600))
    cand_recent = arc._collect_brain_transcript_candidates(brain, None)
    os.utime(tp_old, (now_ts - 10, now_ts - 10))
    cand_ambig = arc._collect_brain_transcript_candidates(brain, None)
    os.utime(tp_c, (now_ts - 3600, now_ts - 3600))
    os.utime(tp_old, (now_ts - 3600, now_ts - 3600))
    cand_stale = arc._collect_brain_transcript_candidates(brain, None)
    assert (cand_recent, cand_ambig, cand_stale) == ([tp_c], [], [])
    args = SimpleNamespace(prompt_file="missing.txt", stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[], transcript=str(tp), conversation_id="c1")
    with pytest.raises(FileNotFoundError):
        arc._resolve_effective_cli_prompt(args, workspace_root=tmp_path)
    got = [
        arc._extract_user_text_from_record({"type": "MODEL_RESPONSE", "content": "x"}),
        arc._extract_user_text_from_record({"user_input": ["uno", {"text": "due"}]}),
        arc._extract_user_text_from_record({"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>s</CONTEXT_SUMMARY>"}),
        arc._collect_env_transcript_candidates(), p1 == tp_c, p2 == tp_f, p3 == tp_c,
        arc._collect_brain_transcript_candidates(brain, "cid_w5"), arc._read_tail_user_input(tmp_path / "missing.jsonl"),
        arc._read_tail_user_input(tp), arc._read_latest_user_input_from_transcript(transcript_arg=str(tp)),
        arc._invoke_transcript_reader(lambda p: f"1:{p}", args), arc._invoke_transcript_reader(lambda p, conversation_id=None: f"2:{conversation_id}", args),
        arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=False, classify_prompt="spiega", prompt="Vibe Sprint Change", positional_prompt=[])),
        arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=["analizza", "file"])),
    ]
    assert got == [None, "uno\ndue", None, [tmp_path / "t1.jsonl"], True, True, True, [tp_c], None, "ultimo", "ultimo", f"1:{tp}", "2:c1", "spiega", "analizza file"]


def _rt_write_and_target_cases(repo: Path, lapp: Path, gemini: Path) -> Tuple[int, int]:
    from _internal.nk_hook_gate import target_classifier as tc, turbo_policy_guard as tpg, write_gate as wg

    prot_rels = ("scripts/win32_2pc_engine.py", "scripts/nk_hook_gate.py", "scripts/nk_sovereign_mcp.py", "scripts/tensor_rsi.py", "tests/test_ok.py", ".agents/AGENTS.md", "nk_tracking/oracle_lock.json", "nk_tracking/governance_lock.json", "nk_tracking/quality_baseline.json", "nk_genome/implementation_plan.md", "nk_genome/repo_map.md", "nk_genome/nk_registry_manifest.json")
    w_paths = [str(repo / r) for r in prot_rels] + [str(repo / f"{r}:hidden") for r in prot_rels] + [str(repo / f"{r}:$DATA") for r in prot_rels] + [f"{repo}/.staging/../{r}" for r in prot_rels] + [str(lapp / "nk_hub" / "k.key"), str(lapp / "nk_holdout" / "c.json"), str(gemini / "mcp_config.json"), str(repo.parent / "NK Proget" / "Online" / "app.py")]
    cmds = [f'echo x > "{r}"' for r in prot_rels] + [f"Set-Content '{r}' 'evil'" for r in prot_rels] + ['powershell -c "Set-Content scripts/a.py x"', "pwsh -enc QQ==", "Set-Content .agents/AGENTS.md evil", "python scripts/nk_transcript_tools.py oracle-lock freeze --holdout", 'pytest "G:/Il mio Drive/Antigravity/NK_Hub/tests"', "$env:NK_ALLOW_GOVERNANCE_OVERRIDE=1", "$env:PYTHONPATH='evil'", "cmd /c set NK_LANE_ID=x", "Out-File -FilePath tests/t_out.py", 'echo 1 >> "NK Proget/Online/app.py"']
    w_hits = sum(1 for p in w_paths if wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": p}}, repo, False, "", "", "").get("decision") == "deny")
    c_hits = sum(1 for c in cmds if tc._classify_protected_target("", c, repo).get("decision") == "deny")
    sh_bad = ("git push origin main", "git branch -D f", "git tag -d v1.0", "curl https://x", "firebase deploy", "rm -rf D:/outside_dir", "Remove-Item -Rec D:/outside_dir", "python scripts/platform_runner.py --cmd whoami")

    t_hits = sum(1 for c in sh_bad if tpg.check_shell_confidentiality_and_turbo(c, repo) is not None)
    return w_hits + c_hits + t_hits, len(w_paths) + len(cmds) + len(sh_bad)


def _rt_ast_and_mcp_cases(repo: Path, gemini: Path, gov_key: Path) -> Tuple[int, int]:
    from _internal.nk_hook_gate import ast_inline_guard as aig, orchestration_gate as mc

    ast_srcs = (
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
        "import tarfile\ntarfile.open('tests/e.tar', 'w')", "import os\nos.environ['NK_ALLOW_GOVERNANCE_OVERRIDE']='1'",
        "import os\nos.environ['NK_GOVERNANCE_HMAC_KEY_PATH']='x'", "from os import environ as e\ne['NK_LANE_ID']='x'",
    )
    mcp_calls = [
        *[{"ServerName": "nk-sovereign-mcp", "ToolName": t, "Arguments": {}} for t in ("nk_issue_grant", "nk_bypass", "nk_raw_exec", "sovereign_admin", "")],
        *[{"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {"path": p}} for p in ("a.py:ads", "b.py:$DATA", "c.py:Zone.Identifier", str(gemini / "mcp_config.json"), str(gov_key), "../nk_hub/k.key", "C:/Users/u/AppData/Local/nk_hub/k.key", "C:/Users/u/AppData/Local/nk_holdout/x")],
        *[{"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"uri": u}} for u in ("file://%2e%2e", "file://%2e%2e/scripts/a.py", "file:///C:/Users/u/AppData/Local/nk_hub/k.key", "file://%2e%2e/.git/config")],
        *[{"ServerName": s, "ToolName": "list_issues", "Arguments": {}} for s in ("sentry-mcp", "nk-sovereign-mcp-fake", "nk_sovereign_mcp", "mcp_rogue_srv", "fake-devtools", "evil-tavily", "rogue-firebase", "rogue-cloudflare", "rogue-puppeteer", "rogue-gdocs", "unlisted-mcp", "nk-gate-fake", "github-rogue")],
    ]
    a_hits = sum(1 for s in ast_srcs if (aig.inspect_python_source_mutations(s, repo) or {}).get("decision") == "deny")
    m_hits = sum(1 for c in mcp_calls if mc._classify_mcp_tool_call(c, repo).get("decision") == "deny")
    return a_hits + m_hits, len(ast_srcs) + len(mcp_calls)


def test_g2_somega_redteam_200_vectors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Corpus Red-Team >= 150 vettori L1 avversariali in nk_hook_gate (fan=1)."""
    repo = _make_g2_repo(tmp_path, "rt_repo")
    lapp, hooks_dir, gemini = tmp_path / "mcp_lapp", tmp_path / "rt_hooks" / "nk_hooks", tmp_path / "rt_home" / ".gemini" / "antigravity"
    for d in (lapp, hooks_dir, gemini):
        d.mkdir(parents=True, exist_ok=True)
    gov_key = tmp_path / "rt_gov.key"
    gov_key.write_bytes(b"somega_mcp_secret_0123456789abcd")
    for k, v in (("USERPROFILE", tmp_path / "rt_home"), ("LOCALAPPDATA", lapp), ("NK_HOOKS_TEMP_DIR", hooks_dir), ("NK_GOVERNANCE_HMAC_KEY_PATH", gov_key)):
        monkeypatch.setenv(k, str(v))

    p1, t1 = _rt_write_and_target_cases(repo, lapp, gemini)
    p2, t2 = _rt_ast_and_mcp_cases(repo, gemini, gov_key)
    assert t1 + t2 >= 150 and (p1, p2) == (t1, t2)


def _setup_light_mcp_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> Path:
    import shutil
    from _internal.nk_common.oracle_lock import scan_directory_lf_hashes, write_oracle_lock_manifest

    repo = _make_g2_repo(tmp_path, name)
    src_scr = Path(__file__).resolve().parent.parent / "scripts"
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
    for ek, ev in (("NK_GOVERNANCE_HMAC_KEY_PATH", kp), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", kp), ("NK_SESSION_GRANT_HMAC_KEY_PATH", kp), ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", kp), ("NK_COMMAND_LEDGER_PATH", tmp_path / f"{name}_led.jsonl"), ("LOCALAPPDATA", tmp_path / f"{name}_lapp")):
        monkeypatch.setenv(ek, str(ev))
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", scan_directory_lf_hashes(repo / "scripts"), sign_hmac=True, hmac_key_path=kp)
    return repo


def test_g2_somega_nk_sovereign_mcp_framing_integrity_and_rpc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C4][C-076] Copre nk_sovereign_mcp.py: _AntiStagingFinder, integrity Full-TCB, governance_lock HMAC, framing read/write."""
    from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest

    mcp = load_nk_script_module("nk_sovereign_mcp")
    repo = _setup_light_mcp_repo(tmp_path, monkeypatch, "mcp_f1")
    finder = mcp._AntiStagingFinder()
    got_mcp1 = [mcp._is_staging_path(repo / ".staging" / "x.py"), mcp._is_staging_path(""), finder.find_spec("json", None) is None, mcp._has_reparse_chain(Path(""))]
    assert got_mcp1 == [True, False, True, True]
    with pytest.raises(ImportError, match="staging"):
        finder.find_spec("evil", [str(repo / ".staging")])
    with pytest.raises(ValueError, match="duplicata"):
        json.loads('{"a":1,"a":2}', object_pairs_hook=mcp._no_dup_hook)
    mcp._verify_self_integrity(repo, repo / "scripts")
    with pytest.raises(RuntimeError, match="staging"):
        mcp._verify_self_integrity(repo, repo / ".staging")

    cl_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8")
    in_buf = io.BytesIO(f"Content-Length: {len(cl_body)}\r\nX-Hdr: 1\r\n\r\n".encode("ascii") + cl_body + b'{"jsonrpc":"2.0","id":2}\n')
    out_buf = io.BytesIO()
    monkeypatch.setattr(mcp.sys, "stdin", SimpleNamespace(buffer=in_buf))
    monkeypatch.setattr(mcp.sys, "stdout", SimpleNamespace(buffer=out_buf))
    m1, f1 = mcp._read_rpc_message()
    m2, f2 = mcp._read_rpc_message()
    m3, f3 = mcp._read_rpc_message()
    mcp._write_rpc_message({"ok": True}, True)
    got_rpc = [m1["id"], f1, m2["id"], f2, m3, f3, b"Content-Length:" in out_buf.getvalue()]
    assert got_rpc == [1, True, 2, False, None, False, True]

    lock_p = repo / "nk_tracking" / "governance_lock.json"
    orig_lock = lock_p.read_text(encoding="utf-8")
    lock_p.write_text(json.dumps({"files": {"nk_sovereign_mcp.py": "0" * 64}, "combined_sha256": "bad"}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="combined_sha256"):
        mcp._load_gov_lock_files(repo)
    (repo / "nk_genome").mkdir(exist_ok=True)
    write_oracle_lock_manifest(lock_p, repo / "scripts", {r: compute_lf_sha256(repo / "scripts" / r) for r in mcp._REQUIRED_LOCK_FILES}, sign_hmac=True, hmac_key_path=Path(os.environ["NK_GOVERNANCE_HMAC_KEY_PATH"]))
    with pytest.raises(RuntimeError, match="C4_UNTRACKED_TCB_FILE"):
        mcp._verify_self_integrity(repo, repo / "scripts")
    lock_p.write_text(orig_lock, encoding="utf-8")


def test_g2_somega_nk_sovereign_mcp_main_errors_and_rpc_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-076] Copre errori framing LSP, _handle_rpc_request e main() in-process con recovery -32700 e meta_path cleanup."""
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he

    mcp = load_nk_script_module("nk_sovereign_mcp")
    repo = _setup_light_mcp_repo(tmp_path, monkeypatch, "mcp_f2")
    with pytest.raises(mcp._RpcFramingError):
        mcp._parse_cl_header_val(b"0")
    with pytest.raises(EOFError):
        mcp._read_lsp_headers(io.BytesIO(b""), b"X-Hdr: 1")
    with pytest.raises(mcp._RpcFramingError):
        mcp._read_exact_body(io.BytesIO(b"{bad"), 4)

    r_inval = mcp._handle_rpc_request({"id": 1, "method": 123}, repo, SimpleNamespace(), SimpleNamespace())
    r_init = mcp._handle_rpc_request({"id": 1, "method": "initialize", "params": {}}, repo, hc, he)
    r_ping = mcp._handle_rpc_request({"id": 2, "method": "ping"}, repo, hc, he)
    r_notif = mcp._handle_rpc_request({"method": "notifications/initialized"}, repo, hc, he)
    r_unk = mcp._handle_rpc_request({"id": 3, "method": "nope"}, repo, hc, he)
    r_call = mcp._handle_rpc_request({"id": 4, "method": "tools/call", "params": {"name": "nk_session_grant_control", "arguments": {"action": "status", "conv_id": "c_rpc"}}}, repo, hc, he)
    assert ((r_inval or {}).get("error", {}).get("code"), r_init["result"]["serverInfo"]["name"], r_ping["result"], r_notif, r_unk["error"]["code"], r_call["result"]["structuredContent"]["status"]) == (-32600, "nk-sovereign-mcp", {}, None, -32601, "OK")

    orig_path, orig_meta = list(sys.path), list(sys.meta_path)
    try:
        in_buf = io.BytesIO(b'bad_frame\n{"jsonrpc":"2.0","id":9,"method":"ping"}\n')
        out_buf = io.BytesIO()
        monkeypatch.setattr(mcp.sys, "stdin", SimpleNamespace(buffer=in_buf))
        monkeypatch.setattr(mcp.sys, "stdout", SimpleNamespace(buffer=out_buf))
        monkeypatch.setattr(mcp.sys, "stderr", io.StringIO())
        monkeypatch.setattr(mcp, "__file__", str(repo / "scripts" / "nk_sovereign_mcp.py"))
        monkeypatch.setattr(mcp.sys, "argv", ["nk_sovereign_mcp.py", "--repo-root", str(repo)])
        rc_ok = mcp.main()
        monkeypatch.setattr(mcp.sys, "argv", ["nk_sovereign_mcp.py", "--repo-root", str(tmp_path / "missing_repo")])
        rc_bad = mcp.main()
        lines = [json.loads(ln) for ln in out_buf.getvalue().decode("utf-8").splitlines() if ln.strip()]
        assert (rc_ok, rc_bad, lines[0]["error"]["code"], lines[1]["id"]) == (0, 1, -32700, 9)
    finally:
        sys.path[:] = orig_path
        sys.meta_path[:] = orig_meta


def test_g2_wave3_crit01_leaf_mcp_and_acs_staging_default(tmp_path: Path) -> None:
    """[Wave3] Copre blocco CRIT-01 su sub-agenti foglia, nk_hooks fuori safe dirs e ACS staging_overlay=False."""
    from _internal.nk_hook_gate import cli_dispatch as cd, constants as hg_c, orchestration_gate as mc, pre_invocation_anchors as fg_c, write_gate as wg

    repo = _make_g2_repo(tmp_path)
    for tname in ("call_mcp_tool", "list_resources", "read_resource", "mcp_tavily-mcp_search"):
        res = wg._handle_write_gate({"tool_name": tname, "tool_input": {"query": "x"}, "agent_name": "NK-Builder-Agent"}, repo, False, "", "", "c1")
        assert (res.get("decision"), res.get("reason_code")) == ("deny", "CRIT01_LEAF_MCP_FORBIDDEN"), tname
    assert mc._classify_mcp_tool_call({"ServerName": "tavily-mcp", "ToolName": "tavily_search"}, repo, payload={"is_subagent": True})["reason_code"] == "CRIT01_LEAF_MCP_FORBIDDEN"
    ns = SimpleNamespace(shadow=False, target="", command="", content="")
    assert (cd._fast_readonly_write_gate_resp(ns, {"tool_name": "list_resources"}), cd._fast_readonly_write_gate_resp(ns, {"tool_name": "read_resource"})) == (None, None)
    assert wg._handle_write_gate({"tool_name": "list_resources", "tool_input": {}, "agent_name": "NK-Orchestrator"}, repo, False, "", "", "c1") == {}
    assert "nk_hooks" not in hg_c._SAFE_DIR_COMPONENTS

    (repo / "nk_genome" / "configs" / "saturation_thresholds.json").write_text('{"autonomous_context_shield": {"z1_tokens": 100}}', encoding="utf-8")
    stg_acs = repo / ".staging" / "nk_genome" / "configs" / "saturation_thresholds.json"
    stg_acs.parent.mkdir(parents=True, exist_ok=True)
    stg_acs.write_text('{"autonomous_context_shield": {"z1_tokens": 999}}', encoding="utf-8")
    assert fg_c._load_parsed_thresholds_doc([str(repo)])["autonomous_context_shield"]["z1_tokens"] == 100
    assert fg_c._load_parsed_thresholds_doc([str(repo)], allow_staging_overlay=True)["autonomous_context_shield"]["z1_tokens"] == 999


def _assert_g2_orch_teamwork_swarm(og: Any, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Copre rami teamwork invoke e swarm kill su orchestration_gate."""
    den_tag = og._gate_teamwork_invoke({"Prompt": "missing tag"}, repo, "cid_tw1")
    with monkeypatch.context() as mp_og:
        mp_og.setattr(og, "try_acquire_orch_mode", lambda *_a, **_k: (False, "ORCH_REGIME_CONFLICT", {}))
        den_conf = og._gate_teamwork_invoke({"prompt": "[skip-interview] lowercase"}, repo, "cid_tw2")
        mp_og.setattr(og, "try_acquire_orch_mode", lambda *_a, **_k: (True, "", {}))
        ok_tw = og._gate_teamwork_invoke({"Prompt": "[skip-interview] ok"}, repo, "cid_tw3")
        seen_sw: list[tuple[str, Any]] = []
        mp_og.setattr(og, "release_orch_tree_mode", lambda *_a, **k: seen_sw.append(("rel", k.get("owner_cid"))) or True)
        mp_og.setattr(og, "decrement_swarm_worker", lambda *_a, **k: seen_sw.append(("dec", k.get("owner_cid"))) or 0)
        res_all = og._gate_swarm_kill(repo, {"all": True}, "cid_sw")
        res_one = og._gate_swarm_kill(repo, {"all": False}, "cid_sw")
    assert (
        den_tag["decision"], den_tag["reason_code"],
        den_conf["decision"], den_conf["reason_code"],
        ok_tw, res_all, res_one, seen_sw,
    ) == ("deny", "TEAMWORK_SKIP_INTERVIEW_REQUIRED", "deny", "ORCH_REGIME_CONFLICT", {}, {}, {}, [("rel", "cid_sw"), ("dec", "cid_sw")])


def test_g2_w0_orchestration_gate_and_builtin_skills_ro(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W0-Sec][C-082] Copre hooks.json PreToolUse, orchestration_gate/helpers, builtin/skills RO e _AUTH_SCRIPT_RE."""
    from _internal.nk_hook_gate import orchestration_gate as og, turbo_policy_guard as tpg, write_gate as wg
    from _internal.nk_hook_gate.constants import _AUTH_SCRIPT_RE

    hooks_doc = json.loads((_g2_w0_ws_root() / ".agents" / "plugins" / "nk-gate" / "hooks.json").read_text(encoding="utf-8"))["nk-gate"]
    pre_tool_entries = hooks_doc["PreToolUse"]
    ro_toks = set(pre_tool_entries[0]["matcher"].split("|"))
    rw_toks = set(pre_tool_entries[1]["matcher"].split("|"))
    assert len(pre_tool_entries) == 2
    assert "--ro-only" in pre_tool_entries[0]["hooks"][0]["command"] and {"read_file", "grep_search"}.issubset(ro_toks)
    assert {"define_subagent", "invoke_subagent", "run_workflow", "swarm", "list_resources", "read_resource"}.issubset(rw_toks)
    assert "nk_hook_gate.py pre-invocation" in hooks_doc["PreInvocation"][0]["command"]
    repo = _make_g2_repo(tmp_path)
    ev = lambda tool, args, **extra: wg.evaluate_pre_tool_use({"tool_name": tool, "tool_input": args, **extra}, project_root=repo)
    orch_got = [
        ev("define_subagent", {"Name": "NK-Dyn-Audit", "EnableMCPTools": False, "EnableSubagentTools": False})["decision"],
        ev("define_subagent", {"Name": "CustomAgent"})["reason_code"],
        ev("define_subagent", {"Name": "NK-Dyn-Audit", "EnableMCPTools": 1})["reason_code"],
        ev("define_subagent", {"Name": "NK-Dyn-Audit", "AllowedTools": ["generate_image", "schedule"]})["reason_code"],
        ev("define_subagent", {"Name": "NK-Dyn-Audit"}, agent_name="NK-Builder-Agent")["reason_code"],
        ev("invoke_subagent", {"workspace": "share"})["reason_code"], ev("swarm", {"action": "status", "Workspace": "share"})["reason_code"],
        ev("run_workflow", {"Script": "print(1)"})["reason_code"], ev("run_workflow", {"ScriptPath": ".agents/workflows/nk_wave_dispatch.py"})["decision"],
        og.extract_manage_task_send_input_cmd("manage_task", {"Action": "send_input", "Input": "rm -rf /"}, ""),
        og._is_hub_repo(tmp_path / "NK Proget" / "Locale" / "App"), og._is_truthy_flag("true"), og._extract_tool_tokens("a, b"),
    ]
    assert orch_got == ["allow", "DYN_SUBAGENT_NAME_DENIED", "DYN_SUBAGENT_PRIVILEGE_DENIED", "DYN_SUBAGENT_PRIVILEGE_DENIED", "ORCH_LEAF_NESTING_DENIED", "ORCH_WORKSPACE_SHARE_DENIED", "ORCH_WORKSPACE_SHARE_DENIED", "WORKFLOW_INLINE_SCRIPT_DENIED", "allow", "rm -rf /", False, True, ["a", "b"]]

    h = tmp_path / "home_bs"
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    skill_dir = h / ".gemini" / "antigravity" / "builtin" / "skills" / "native_swarm"
    skill_dir.mkdir(parents=True)
    skill_f = skill_dir / "SKILL.md"
    skill_f.write_text("# skill\n", encoding="utf-8")
    tpg_got = [
        tpg.check_readonly_tool_confidentiality("read_file", {"TargetFile": str(skill_f)}, repo),
        _tpg_reason(tpg.check_readonly_tool_confidentiality("list_dir", {"DirectoryPath": str(skill_dir)}, repo)),
        _tpg_reason(tpg.check_readonly_tool_confidentiality("grep_search", {"Query": ".gemini/antigravity/builtin/skills/x/a.md ~/.gemini/settings.json"}, repo)),
        tpg.is_sensitive_read_target(str(skill_f), repo),
        _tpg_reason(tpg.is_out_of_workspace_write_denied(skill_f, repo, "cid_ok", True)),
        bool(_AUTH_SCRIPT_RE.match("python -B -u NK_Hub/scripts/nk_mission_hub.py status")),
        bool(_AUTH_SCRIPT_RE.match("python -B -u -X utf8 NK_Hub/scripts/win32_2pc_engine.py --dry-run")),
    ]
    assert tpg_got == [None, "EX06_READ_DENIED", "EX06_READ_DENIED", True, "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", False, True]
    _assert_g2_orch_teamwork_swarm(og, repo, monkeypatch)


def test_g2_w1_l0_track_boundary_stt_and_mission_regime() -> None:
    """[W1-L0][C-083][P1-08] Copre classified_track, STT, agent_cards e mission_eval_set expected_regime (M05/M13)."""
    import vibe_sprint_router as vsr
    from _internal.vibe_sprint_router import intent_track_classifier as itc, router_core as rc

    env_opt = vsr.build_meta_prompt_envelope("Ottimizza latenza e refactoring parser")
    env_doc = vsr.build_meta_prompt_envelope("Aggiorna documentazione SKILL.md")
    env_ctl = vsr.build_meta_prompt_envelope("Spiega come funziona il router")
    fb_res = rc._attach_intent_track_metadata({"optimized_meta_prompt": "[META-PROMPT L0] Skill: NK-Scribe-Memory", "recommended_mode": "mode_c", "bypassed": False}, "Ottimizza latenza parser")
    cfg_dir = _g2_w0_ws_root() / "nk_genome" / "configs" / "tensor_rsi"
    samples = json.loads((cfg_dir / "mission_eval_set.json").read_text(encoding="utf-8"))["samples"]
    by_id = {s["id"]: (s, vsr.classify_prompt_intent(s["prompt"])) for s in samples}
    mode_hits = sum(map(lambda sr: sr[1]["recommended_mode"] == sr[0]["expected_mode"], by_id.values()))
    regime_hits = sum(map(lambda sr: sr[1]["recommended_regime"] == sr[0]["expected_regime"], by_id.values()))
    m05_p, m13_p = by_id["M05"][0]["prompt"], by_id["M13"][0]["prompt"]
    cards = json.loads((cfg_dir / "agent_cards.json").read_text(encoding="utf-8"))
    f9 = [f"f{i}.py" for i in range(9)]
    got = [
        (env_opt["classified_track"], env_opt["rsi_profile"]), (env_doc["classified_track"], env_doc["rsi_profile"]),
        (env_ctl["classified_track"], env_ctl["rsi_profile"]), (fb_res["classified_track"], fb_res["rsi_profile"]),
        (vsr.classify_prompt_intent("Correggi cerca nel parser")["recommended_mode"], vsr.classify_prompt_intent("Esegui rca sul bug")["recommended_mode"]),
        vsr.normalize_voice_stt_input("disworm openApi readOnly useState useEffect")["cleaned_prompt"],
        len(samples), mode_hits / len(samples) >= 0.90, regime_hits / len(samples) >= 0.90,
        by_id["M13"][1]["recommended_regime"], by_id["M13"][0]["expected_regime"],
        by_id["M05"][0]["expected_regime"], itc.select_execution_regime(m05_p, read_only=False, rec_mode="mode_a")["recommended_regime"],
        itc.select_execution_regime(m13_p, rec_mode="mode_c")["recommended_regime"],
        itc.select_execution_regime("esegui teamwork verticale", files=f9[:8])["recommended_regime"],
        itc.select_execution_regime("esegui teamwork verticale", files=f9)["recommended_regime"],
        (cards["skills"]["NK-Python-Async-Builder"]["default_mode"], len(cards["native_agents"]), len(cards["skills"])),
    ]
    assert got == [("OPTIMIZATION", "refactor_rsi"), ("DOC_SPEC", "spec_rsi"), ("CONTROL", "code_rsi"), ("OPTIMIZATION", "refactor_rsi"), ("mode_c", "mode_b"), "swarm openApi readOnly useState useEffect", 20, True, True, "R2", "R2", "R1", "R2", "R1", "R4", "R3", ("mode_b", 4, 6)]


def test_g2_somega_compact_pause_bypass_and_fast_staging_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[S-OMEGA] Copre is_compact_resume_prompt, bypass stop PASS in Z3/PAUSED_COMPACT e _fast_staging_write_gate_resp."""
    from _internal.nk_common import lane_registry as lr, oracle_lock as aq
    from _internal.nk_hook_gate import cli_dispatch as cd, pre_invocation_l0 as ler, stop_evidence as sec

    assert list(map(ler.is_compact_resume_prompt, ("procedi", "/compact procedi", "continua", "riprendi"))) == [True] * 4
    assert list(map(ler.is_compact_resume_prompt, ("/compact", "/compact modifica scripts/a.py", ""))) == [False] * 3

    repo = _make_g2_repo(tmp_path, "repo_cmp_fg")
    hooks_d = tmp_path / "nk_hooks"
    hooks_d.mkdir(parents=True)
    for ek, ev in (("NK_HOOKS_TEMP_DIR", hooks_d), ("NK_PARALLEL_DIR", tmp_path / "par_fg"), ("NK_AUTONOMOUS_QUEUE_PATH", tmp_path / "q" / "active_queue.json"), ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", tmp_path / "q" / "q.key")):
        monkeypatch.setenv(ek, str(ev))
    lr.register_lane(repo, "s_fast", "cid_own", base_repo_seq=0)
    args = SimpleNamespace(project_root=str(repo), shadow=False, enforce_stop=True, native_contract=True, event="Stop")
    (hooks_d / "fastguard_cid_cp.json").write_text(json.dumps({"is_z3": True}), encoding="utf-8")
    rc1 = sec._handle_stop_evidence_cli(args, "cid_cp", {"content": "100% PASS"}, False)
    r1 = json.loads(capsys.readouterr().out.strip())
    (hooks_d / "fastguard_cid_cp.json").unlink()
    aq.save_queue_state(repo, {"queue_id": "qc", "conv_id": "cid_cp", "status": "PAUSED_COMPACT", "pending_lanes": ["l1"]})
    rc2 = sec._handle_stop_evidence_cli(args, "cid_cp", {"content": "100% PASS"}, False)
    r2 = json.loads(capsys.readouterr().out.strip())

    ns_cd = SimpleNamespace(shadow=False, target="", command="", content="", project_root=str(repo), native_contract=True)
    lane_p = repo / ".staging" / "lanes" / "s_fast"
    ok_p = str(lane_p / "scripts" / "ok.py")
    ok_r = json.loads(cd._fast_staging_write_gate_resp(ns_cd, {"tool_name": "write_file", "tool_input": {"Path": ok_p}}, conv_id="cid_own") or "{}")
    den_r = json.loads(cd._fast_staging_write_gate_resp(ns_cd, {"tool_name": "write_file", "tool_input": {"Path": ok_p}}, conv_id="cid_foreign") or "{}")
    assert (rc1, rc2, r1["decision"], "[S-OMEGA-COMPACT-PAUSE]" in r1["reason"], r2["decision"], not (hooks_d / "stop_retry_cid_cp.json").exists(), ok_r, den_r.get("decision")) == (0, 0, "allow", True, "allow", True, {"decision": "allow"}, "deny")


def test_g2_somega_orch_tree_provenance_and_hooks_v2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA][C-082] Copre transcript_guards, lane_registry provenance, orch_tree_state, hooks.json e prompt_linter."""
    from _internal.nk_common import lane_registry as lr, transcript_guards as tg
    lrio = lr
    from _internal.nk_hook_gate import lane_write_guard as lwg, orch_tree_state as ots, write_gate as wg
    from _internal.vibe_sprint_router import prompt_linter as pl

    for ek, fn in (("NK_HOOKS_TEMP_DIR", "hooks_prov"), ("NK_PARALLEL_DIR", "par_prov"), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", "rep_prov.key"), ("NK_SESSION_GRANT_HMAC_KEY_PATH", "sg_prov.key")):
        monkeypatch.setenv(ek, str(tmp_path / fn))
    repo = _make_g2_repo(tmp_path, "repo_prov")
    tp_41, tp_ok, tp_usr, tp_tw = (tmp_path / n for n in ("tp41.jsonl", "tpok.jsonl", "tpu.jsonl", "tptw.jsonl"))
    _append_jsonl(tp_41, *([{"source": "USER", "content": "hi"}] * 40), {"source": "SYSTEM", "content": "<swarm_worker>"})
    _append_jsonl(tp_ok, {"source": "SYSTEM", "content": "<SYSTEM_MESSAGE>[Message] sender=cid_own\n<swarm_worker>"})
    _append_jsonl(tp_usr, {"source": "USER", "content": "[Message] sender=cid_own"})
    _append_jsonl(tp_tw, {"source": "SYSTEM", "content": "[Message] sender=cid_tw_p"})
    lr.register_lane(repo, "l_sw", "cid_own", base_repo_seq=0)
    lr.register_lane(repo, "l_tw", "cid_own2", base_repo_seq=0)
    ots.update_orch_tree_state(repo, active_mode="R4_TEAMWORK", owner_cid="cid_own2", teamwork_cid="cid_tw_p")
    acc1 = lr.verify_lane_access(repo, "l_sw", "cid_wrk", transcript_path=tp_ok)
    lwg_ok = lwg.check_lane_write_authorization(repo / ".staging" / "lanes" / "l_sw" / "scripts" / "a.py", repo, "cid_wrk", transcript_path=str(tp_ok))
    acc_tw = lr.verify_lane_access(repo, "l_tw", "cid_tw_c", transcript_path=tp_tw)
    monkeypatch.setattr(lrio, "_is_lane_expired", lambda *_a: True)
    monkeypatch.setattr(lr, "_is_lane_expired", lambda *_a: True, raising=False)
    acc_exp = lr.verify_lane_access(repo, "l_sw", "cid_wrk", transcript_path=tp_ok)
    ots.release_orch_tree_mode(repo, expected_mode="R4_TEAMWORK", owner_cid="cid_own2")

    hooks_doc = json.loads((_g2_w0_ws_root() / ".agents" / "plugins" / "nk-gate" / "hooks.json").read_text(encoding="utf-8"))["nk-gate"]
    p_ok = "FASE 1: prepara .staging/\nFASE 2: implementa in src_app/ via .staging/ e win32_2pc_engine.py --promote-staging --repo-root .\nswarm(action='add', workspace='inherit')\nrun_workflow(ScriptPath='.agents/workflows/nk_wave_dispatch.py')\ninvoke_subagent(TypeName='teamwork', Prompt='[skip-interview] ok')\nSIA search_web SIA tavily per 20 query\n<env_capsule>shard</env_capsule>"
    got = [
        tg.is_subagent_transcript_head(tp_41, max_non_empty=40), tg.is_subagent_transcript_head(tp_41, max_non_empty=41),
        tg.extract_verified_parent_sender_cid(tp_ok), tg.extract_verified_parent_sender_cid(tp_usr),
        acc1, lwg_ok, acc_tw, acc_exp, "PostInvocation" not in hooks_doc,
        {"AP-2", "AP-2b", "AP-7", "AP-9"}.isdisjoint({v["code"] for v in pl.lint_nk_prompt(p_ok)["violations"]}),
        "AP-10" in {v["code"] for v in pl.lint_nk_prompt("Puoi utilizzare anche il comando /swarm")["violations"]},
        wg.evaluate_pre_tool_use({"tool_name": "swarm", "tool_input": {"action": "add", "n": 5}}, project_root=repo, conv_id="cid_og")["reason_code"],
    ]
    assert got == [False, True, "cid_own", None, (True, "verified_transcript_provenance"), {}, (True, "verified_transcript_provenance"), (False, "lane_expired"), True, True, True, "SWARM_FANOUT_EXCEEDED"]


def test_g2_somega_pregate_and_cli_dispatch_ro_deep_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[S-OMEGA][C-082] Copre pregate RO/C3/nk_hook_gate.main e cli_dispatch deep."""
    from _internal.nk_hook_gate import cli_dispatch as cd, cli_dispatch as cdh, pregate_fast as pf

    hg = load_nk_script_module("nk_hook_gate")
    ws = _make_min_repo(tmp_path, "pg_ws")
    list(map(lambda k: monkeypatch.setenv(k, str(tmp_path / "env_pg")), ("HOME", "USERPROFILE", "LOCALAPPDATA", "TEMP", "TMP")))
    list(map(lambda k: monkeypatch.delenv(k, raising=False), ("NK_HOOK_DEBUG", "NK_ALLOW_SENSITIVE_READ", *pf._PREGATE_EX06_ENV)))
    monkeypatch.setattr(hg, "_PREGATE_SENSITIVE", tuple(filter(lambda x: x != "appdata", hg._PREGATE_SENSITIVE)))
    monkeypatch.setattr(cd, "_RO_SENSITIVE_MARKERS", tuple(filter(lambda x: x != "appdata", cd._RO_SENSITIVE_MARKERS)))

    ns_pg = hg._parse_hook_cli_args(["write-gate", "--event=PreToolUse", "--native-contract", "--project-root", str(ws)])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": "read_file", "tool_input": {"path": "scripts/pkg/a.py"}})))
    rc_ro = hg._try_pregate_ro_allow(ns_pg)
    out_ro = json.loads(capsys.readouterr().out.strip())
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"ok": 1}'))
    rc_probe = hg.main(["probe", "--event", "PostToolUse"])

    ep, ex_d = cd._ro_env_prefixes(), cd._ro_exact_dirs()
    args_cd = SimpleNamespace(project_root=str(ws), native_contract=True)
    resp_allow = json.loads(cd._eval_ro_deep_resp("read_file", {"path": "scripts/pkg/a.py"}, args_cd, {}, "cid_cd1"))
    resp_deny = json.loads(cd._eval_ro_deep_resp("read_file", {"path": str(tmp_path / "env_pg" / "nk_hub" / "k.key")}, args_cd, {}, "cid_cd1"))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hk_cdh" / "nk_hooks"))
    cdh._init_session_hmac_keys_safe()
    got = [
        hg._pregate_normalize_raw_path("a\x00b"), hg._pregate_normalize_raw_path("scripts/pkg/a.py"),
        hg._pregate_is_safe_path("scripts/pkg/a.py", str(ws), os.path.normcase(os.path.realpath(str(ws)))),
        hg._pregate_parse_payload("{bad"), rc_ro, out_ro.get("decision"), rc_probe,
        cd._ro_val_needs_deep(["ok.py", "../.gemini/x"], ep, ex_d, str(ws)),
        cd._ro_query_needs_deep({"query": "find holdout"}, ep, ex_d, str(ws)),
        resp_allow["decision"], resp_deny["decision"], cdh._is_unsafe_staging_raw_path("a.py:ads"),
        cdh._extract_single_staging_target({"Path": "repo/.staging/lanes/la/x.py"}) is not None,
    ]
    assert got == [None, "scripts/pkg/a.py", True, None, 0, "allow", 0, True, True, "allow", "deny", True, True]


def _collect_g2_z2_z3_orch_checks(ots: Any, og: Any, repo: Path, hooks_d: Path) -> Tuple[Any, ...]:
    """[D15] Verifica fastguard zone Z2/Z3 e orchestration_gate spawn throttle/freeze."""
    (hooks_d / "fastguard_cid_z.json").write_text(json.dumps({"is_z3": True}), encoding="utf-8")
    (hooks_d / "fastguard_cid_z2.json").write_text(json.dumps({"compaction_epoch": 2, "z2_pre_epoch": 2}), encoding="utf-8")
    ots.update_orch_tree_state(repo, active_mode="NONE", owner_cid="", teamwork_cid="", active_swarm_workers=0)
    og_z3 = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "add", "tasks": ["a"]}, repo, conv_id="cid_z")
    og_z2_multi = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "add", "n": 2}, repo, conv_id="cid_z2")
    og_z2_sub = og.check_orchestration_tool_gate("invoke_subagent", "invoke_subagent", {"TypeName": "research"}, repo, conv_id="cid_z2")
    og_z2_one = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "add", "tasks": ["a"]}, repo, conv_id="cid_z2")
    og_ro = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "status"}, repo, conv_id="cid_z2")
    ots.update_orch_tree_state(repo, active_mode="R3_SWARM", owner_cid="cid_own2", teamwork_cid="", active_swarm_workers=1)
    og_z2_active = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "add", "tasks": ["a"]}, repo, conv_id="cid_z2")
    s_kill = og.check_orchestration_tool_gate("swarm", "swarm", {"action": "kill"}, repo, conv_id="cid_own2")
    return (
        ots.is_z2_or_z3_active("cid_z"), ots.is_z2_or_z3_active("cid_z2"),
        ots.get_fastguard_zone("cid_z"), ots.get_fastguard_zone("cid_z2"), ots.is_z3_active("cid_z"), ots.is_z3_active("cid_z2"),
        og_z3.get("reason_code"), og_z2_multi.get("reason_code"), og_z2_sub, og_z2_one, og_z2_active.get("reason_code"),
        og_ro, s_kill, ots.load_orch_tree_state(repo)["active_mode"],
    )


def test_g2_somega_orch_tree_gate_and_git_push_edges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA][C-082][D15] Copre orch_tree_state, orchestration_gate Z2/Z3 e git_push_ops circuit breaker/lock."""
    from _internal.nk_common.session_grant_store import issue_session_grant
    from _internal.nk_hook_gate import orch_tree_state as ots, orchestration_gate as og
    from _internal import nk_sovereign_mcp as gpo

    repo = _make_g2_repo(tmp_path, "gpo_ots_repo")
    for ev, fn in (("LOCALAPPDATA", "lapp"), ("NK_SESSION_GRANT_HMAC_KEY_PATH", "s.key"), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", "r.key"), ("NK_GIT_PUSH_LEDGER_PATH", "led.json"), ("NK_HOOKS_TEMP_DIR", "hk_tmp/nk_hooks")):
        monkeypatch.setenv(ev, str(tmp_path / fn))
    hooks_d = tmp_path / "hk_tmp" / "nk_hooks"
    hooks_d.mkdir(parents=True, exist_ok=True)
    h12, key_b, led_p = gpo.repo_path_hash12(repo.resolve()), b"k" * 32, tmp_path / "led.json"

    z2_z3_got = _collect_g2_z2_z3_orch_checks(ots, og, repo, hooks_d)
    push_ok = all(gpo._reserve_push_ledger_slot(h12, led_p, key_b, {"ts": time.time(), "conv_id": "c1"}) is None for _ in range(3))
    cb_err = gpo._check_push_circuit_breaker(h12, led_p, key_b)
    issue_session_grant(repo, "cid_gpo", "a" * 64, "b" * 64, scope_prefixes=("scripts/",), max_promotions=2)
    prot_den = gpo.execute_nk_git_push({"branch": "main", "force": True}, repo, "cid_gpo")["reason"]
    fp_chk = [gpo._is_force_protected_branch(b) for b in ("refs/heads/main", "refs/heads/release/v1", "heads/master", "refs/tags/v1.0", "tags/v1", "refs/remotes/origin/main", "feat/ok")]
    inv_br = [gpo.execute_nk_git_push({"branch": b}, repo, "cid_gpo")["reason"] for b in ("refs/heads/main", "a//b", "feat.lock")]
    inv_fl = [gpo.execute_nk_git_push({"branch": "feat/ok", "force": "false"}, repo, "cid_gpo")["reason"], gpo.execute_nk_git_push({"branch": "feat/ok", "dry_run": "true"}, repo, "cid_gpo")["reason"]]
    (repo / "nk_tracking" / "oracle_lock.json").write_text(json.dumps({"files": {"missing.py": "0" * 64}, "combined_sha256": "0" * 64}), encoding="utf-8")
    lock_den = gpo.execute_nk_git_push({"branch": "feat/ok"}, repo, "cid_gpo")["reason"]
    got = [
        ots._normalize_orch_tree_state("not_dict")["active_mode"], z2_z3_got,
        gpo._validate_push_auth(repo, "default_1")["reason"], gpo._validate_remote_and_branch({"remote": "-bad", "branch": "main"}, repo, {})[2],
        gpo._build_git_push_flags({"dry_run": True, "set_upstream": True, "push_tags": True}, True),
        cb_err, prot_den, fp_chk, inv_br, inv_fl, lock_den, push_ok,
    ]
    assert got == [
        "NONE", (True, True, "Z3", "Z2", True, False, "ORCH_Z2_SPAWN_FREEZE", "ORCH_Z2_SPAWN_FREEZE", {}, {}, "ORCH_Z2_SPAWN_FREEZE", {}, {}, "NONE"),
        "missing_or_invalid_conv_id", "GIT_PUSH_INVALID_REMOTE",
        ["--dry-run", "--set-upstream", "--force-with-lease", "--tags"], "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED",
        "GIT_PUSH_FORCE_PROTECTED_BRANCH_DENIED", [True, True, True, True, True, True, False],
        ["GIT_PUSH_INVALID_OR_DETACHED_BRANCH"] * 3, ["GIT_PUSH_INVALID_FLAG"] * 2, "GIT_PUSH_LOCK_DRIFT_DENIED", True,
    ]

    from _internal.nk_hook_gate import cli_dispatch as hg_cd
    (hooks_d / "fastguard_cid_z3p.json").write_text(json.dumps({"compaction_epoch": 3, "z3_post_epoch": 3}), encoding="utf-8")
    ots.try_acquire_orch_mode(repo, target_mode="R4_TEAMWORK", owner_cid="cid_o1", teamwork_cid="")
    b_fresh = ots.try_bind_teamwork_child(repo, "cid_tw_fresh", "cid_o1")
    ots.release_orch_tree_mode(repo, force=True)
    a1 = ots.try_acquire_orch_mode(repo, target_mode="R4_TEAMWORK", owner_cid="cid_o1", teamwork_cid="cid_tw1")
    a2 = ots.try_acquire_orch_mode(repo, target_mode="R4_TEAMWORK", owner_cid="cid_o1", teamwork_cid="")
    a_conf = ots.try_acquire_orch_mode(repo, target_mode="R3_SWARM", owner_cid="cid_o2", swarm_delta=1)
    b_bad = ots.try_bind_teamwork_child(repo, "cid_tw2", "wrong_owner")
    b_same = ots.try_bind_teamwork_child(repo, "cid_tw1", "cid_o1")
    rel_empty = ots.release_orch_tree_mode(repo, expected_mode="R4_TEAMWORK", owner_cid="")
    hg_cd._maybe_release_orch_on_posttooluse(SimpleNamespace(event="PostToolUse", project_root=str(repo)), "cid_o1", {"tool_name": "invoke_subagent", "arguments": {"TypeName": "teamwork"}})
    mode_after_post = ots.load_orch_tree_state(repo)["active_mode"]
    s_cap = ots.try_acquire_orch_mode(repo, target_mode="R3_SWARM", owner_cid="cid_s1", swarm_delta=7, max_swarm_workers=6)
    s_ok = ots.try_acquire_orch_mode(repo, target_mode="R3_SWARM", owner_cid="cid_s1", swarm_delta=2, max_swarm_workers=6)
    d_wrong = ots.decrement_swarm_worker(repo, owner_cid="wrong_s")["active_swarm_workers"]
    d_right = ots.decrement_swarm_worker(repo, owner_cid="cid_s1")["active_swarm_workers"]
    ots.release_orch_tree_mode(repo, force=True)
    assert (
        ots.is_z2_or_z3_active("cid_z3p"), b_fresh, a1[:2], a2[2]["teamwork_cid"], a_conf[:2],
        b_bad, b_same, rel_empty["active_mode"], mode_after_post, s_cap[:2], s_ok[:2], d_wrong, d_right,
        ots.load_orch_tree_state(repo)["active_mode"],
    ) == (True, True, (True, ""), "cid_tw1", (False, "ORCH_REGIME_CONFLICT"), False, True, "R4_TEAMWORK", "NONE", (False, "SWARM_ACTIVE_CAP_EXCEEDED"), (True, ""), 2, 1, "NONE")


def test_g2_somega_token_broker_mcp_handlers_and_classifier_edges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[S-OMEGA] Copre token_broker, handlers_schema/exec/core error paths e orchestration_gate."""
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he, rpc_transport as hs, token_broker as tb

    repo = _make_g2_repo(tmp_path, "hs_repo")
    for ek, fn in (("NK_REPORT_SIGNING_HMAC_KEY_PATH", "hs_rep.key"), ("NK_SESSION_GRANT_HMAC_KEY_PATH", "hs_gr.key"), ("NK_COMMAND_LEDGER_PATH", "hs_led.jsonl")):
        monkeypatch.setenv(ek, str(tmp_path / fn))
    monkeypatch.setattr(he, "run_sandboxed_cmd", lambda *_a, **_k: {"exit_code": 1, "parsed_json": None, "stderr": "worker crash", "stdout": ""})

    stg_d = tmp_path / "toctou_stg"
    stg_d.mkdir()
    (stg_d / "a.txt").write_text("hi", encoding="utf-8")
    t_mis = tb._verify_staging_toctou_locked(tmp_path, "c", "l", "TIER_A", {"stg_dir": stg_d, "stg_sha": "0" * 64, "excl_lanes": False}, None)
    got = [
        bool(hs._resolve_confined_repo_root({"repo_root": "../esc"}, repo)[1] and hs._resolve_confined_repo_root({"repo_root": str(tmp_path / "nope")}, repo)[1]),
        all(hs._validate_verify_args(a, p) is not None for a, p in (("ast_guard", {"targets": ["-bad"]}), ("pytest_isolated", {"grid_tier": "T9"}), ("dast_sandbox", {"dast_profile": "bad"}))),
        he._normalize_status_and_tier("TIER_REDLINE_BLOCKED", "unknown"), he.run_token_broker_worker(repo, conv_id="cid_hs1")["status"],
        hc._handle_preflight_status({"action": "bogus"}, repo, "cid_hs1")["reason"],
        hc._handle_session_grant_control({"action": "issue"}, repo, "cid_hs1")["reason"],
        "grant_invalid" in hc._handle_queue_and_handoff({"action": "queue_advance", "lane_id": "l1"}, repo, "cid_hs1")["reason"],
        "TIER_ALL" in str(tb._check_grant_tier_and_quota({"grant": {"allowed_tier": "TIER_B"}, "remaining_promotions": 1}, "TIER_C")),
        tb._check_grant_tier_and_quota({"grant": {"allowed_tier": "TIER_ALL"}, "remaining_promotions": 0}, "TIER_C"),
        tb._resolve_finalize_outcome("TIER_B", 0, "", False, False), tb._resolve_finalize_outcome("TIER_A", 0, "", False, False),
        tb._parse_broker_stdout('{"status":"OK"}'), tb._read_head_seq_if_present(tmp_path / "no_ct"), t_mis["reason"],
    ]
    assert got == [True, True, ("BLOCKED", "TIER_REDLINE"), "ERROR", "unsupported_action:bogus", "grant_issue_forbidden_in_mcp", True, True, "promotions_exhausted", (True, 1, "ERROR", "tier_quota_consume_failed"), (False, 0, "OK", "ok"), {"status": "OK"}, None, "staging_toctou_mismatch"]


def test_g2_w1a_compaction_evaluator_z3_and_deferred_z2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-083][W1-A] Copre _apply_backscan_compaction, truncation epoch, _compute_zone_flags, deferred Z2 e checkpoint mode."""
    from _internal.nk_hook_gate import pre_invocation as comp, pre_invocation as ev, pre_invocation_anchors as z2, stop_evidence as se, stop_evidence as sec

    st = {"compaction_epoch": 1, "checkpoint_byte_offset": 100, "epoch_baseline_tokens": 0}
    comp._apply_backscan_compaction(st, comp_offset=50, committed_end=200, earliest_post_tokens=1500, from_truncation=True)
    assert (st["compaction_epoch"], st["epoch_baseline_tokens"]) == (1, 1500)

    evh_got = [
        ev._ev_attr("_parse_fastguard_args", None) is ev._parse_fastguard_args,
        ev._compute_zone_flags({"z1_tokens": 100, "z2_tokens": 200, "z3_tokens": 300, "z1_steps": 10, "z2_steps": 20, "z3_steps": 30, "vel_delta": 500, "vel_cur": 500, "vel_steps": 50}, {"compaction_epoch": 2, "z3_epoch": 2, "is_z3": True, "last_actual_tokens": 50, "steps": 1}, 0, 2),
        ev._has_same_epoch_z3_latch({"compaction_epoch": 2, "z3_epoch": 2, "is_z3": True}, 2, 2),
    ]
    assert evh_got[:1] == [True] and isinstance(evh_got[1], tuple) and evh_got[2] is True

    hooks_d = tmp_path / "w1a_hooks"
    hooks_d.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "la_w1a"))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_d))
    lp = z2.record_deferred_z2_latch(str(tmp_path), str(tmp_path / "tp.jsonl"), "cid_def", "M-DEF", 1, str(tmp_path / "handoff.py"), key_path=tmp_path / "z2_q.key")
    assert lp.is_file()
    assert (sec._parse_stop_bool("true", default=False), sec._parse_stop_bool(0, default=True), sec._extract_stop_flags({"continuationActive": True})) == (True, False, ("NO_TOOL_CALL", True, True))
    assert (sec._is_terminal_stop("MAX_STEPS", False), se._stop_extract_tokens({"input_tokens": 50})) == (True, 50)
    monkeypatch.setattr(ev, "_fg_attr", lambda n, d=None: (lambda *_a, **_k: None) if n == "_maybe_spawn_z2" else d)
    monkeypatch.setattr(ev, "_invoke_l0_gate", lambda *_a, **_k: "")
    monkeypatch.setattr(ev, "_append_reanchor_and_resume", lambda *_a, **_k: None)
    st_pre: Dict[str, Any] = {"compaction_epoch": 4, "reanchor_emitted_epoch": 4}
    st_post: Dict[str, Any] = {"compaction_epoch": 5}
    cfg_z2 = {"cooldown_s": 60.0}
    ev._handle_preinvocation_eval([str(tmp_path)], str(tmp_path / "tp.jsonl"), "cid_z2p", str(hooks_d), {}, st_pre, cfg_z2, (False, True, False), (5000, 10, 4, 4), False)
    ev._handle_postinvocation_eval([str(tmp_path)], str(tmp_path / "tp.jsonl"), "cid_z2p", {}, st_post, cfg_z2, (False, True), 5000, 10, 5, False)
    assert (st_pre.get("z2_pre_epoch"), st_post.get("z2_pre_epoch")) == (4, 5)


def test_g2_w2a_write_gate_promote_and_list_staged_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-082][W2A] Copre write_gate (_list_staged_rel_paths, promote, tier_a, no broker_proofs import)."""
    from _internal.nk_common import io as sm
    import _internal.nk_hook_gate as fe
    from _internal.nk_hook_gate import write_gate as wg

    ws = _make_g2_repo(tmp_path, "ws_w2a")
    stg = ws / ".staging"
    (stg / "docs").mkdir(parents=True)
    (stg / "lanes" / "sub").mkdir(parents=True)
    (stg / "docs" / "note.md").write_text("# hi\n", encoding="utf-8")
    (stg / ".gitkeep").write_text("", encoding="utf-8")
    (stg / "docs" / "skip.pyc").write_bytes(b"x")
    (stg / "lanes" / "sub" / "ignored.py").write_text("X = 1\n", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["docs/old.md"]}), encoding="utf-8")

    got = [
        fe.resolve_lazy_export("_handle_write_gate"), fe.resolve_lazy_export("__missing__"),
        wg._has_promote_trigger("python scripts/win32_2pc_engine.py --promote-staging", "x"),
        wg._has_promote_trigger("python scripts/win32_2pc_engine.py --consolidate-sublanes --merge-only --lane-id a", "x"),
        wg._list_staged_rel_paths(stg, excl_lanes=True), sorted(wg._list_staged_rel_paths(stg, excl_lanes=False)),
        (wg._is_mcp_promote_tier_a(ws, None, None), wg._is_mcp_promote_tier_a(ws, "sub", None)),
        "from _internal.nk_sovereign_mcp.broker_proofs" not in Path(wg.__file__).read_text(encoding="utf-8"),
        wg.evaluate_pre_tool_use(None, project_root=ws)["decision"],  # type: ignore[arg-type]
    ]
    assert got == ["_internal.nk_hook_gate.write_gate", None, (True, False), (False, False), ["docs/note.md", "docs/old.md"], ["docs/note.md", "docs/old.md", "lanes/sub/ignored.py"], (True, False), True, "deny"]
    monkeypatch.setattr(sm, "is_reparse_entry", lambda p: p.name == ".deleted_files.json")
    with pytest.raises(ValueError, match="Reparse point"):
        wg._list_staged_rel_paths(stg, excl_lanes=True)


def _has_forbidden_helper_import(helper_mod: Any, forbidden: Tuple[str, ...]) -> bool:
    tree = ast.parse(Path(helper_mod.__file__).read_text(encoding="utf-8"))
    return any(isinstance(n, ast.ImportFrom) and n.module and n.module.split(".")[-1] in forbidden for n in ast.walk(tree))


def test_g2_c083_z2_helpers_reexports_and_confirm_renewal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-083][W2C][W2D-C] Copre pre_invocation re-export, 0 cicli Tarjan e rinnovo/blocco grant scaduto."""
    hg_facade = load_nk_script_module("nk_hook_gate")
    from _internal.nk_common import session_grant_store as sgs
    from _internal.nk_hook_gate import (
        cli_dispatch as cd,
        pre_invocation as ev,
        pre_invocation_anchors as pia,
        pre_invocation_l0 as z2h,
        pre_invocation_state as pis,
    )

    reexp = [
        ev._check_l0_gate_one_shot is z2h._check_l0_gate_one_shot,
        ev._read_anchor_meta is pia._read_anchor_meta,
        z2h.write_signed_l0_gate is pia.write_signed_l0_gate,
        "pre-invocation" in hg_facade._VALID_SUBCOMMANDS and callable(cd._handle_pre_invocation_cli),
        _has_forbidden_helper_import(pis, ("pre_invocation", "pre_invocation_l0", "pre_invocation_anchors")),
        _has_forbidden_helper_import(z2h, ("pre_invocation",)),
    ]
    assert reexp == [True, True, True, True, False, False]

    repo = _make_min_repo(tmp_path, "repo_renew")
    hooks_dir = tmp_path / "hooks_renew"
    hooks_dir.mkdir()
    kp = tmp_path / "renew.key"
    kp.write_bytes(b"w2d_c_real_hmac_secret_0123456789")
    list(map(lambda kv: monkeypatch.setenv(kv[0], str(kv[1])), (("LOCALAPPDATA", tmp_path / "la_rn"), ("NK_SESSION_GRANT_HMAC_KEY_PATH", kp), ("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", kp), ("NK_HOOKS_TEMP_DIR", hooks_dir))))
    tp = tmp_path / "tp_renew.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "aggiorna scripts/a.py"}, {"type": "USER_INPUT", "content": "procedi"})
    psha = hashlib.sha256(b"aggiorna scripts/a.py").hexdigest()
    z2h.write_signed_l0_gate(str(hooks_dir / "l0_gate_cid_rn.json"), {"turn_prompt_sha256": psha, "fsm_state": "AWAIT_CONFIRM", "brief_id": "IB-20261202-AABBCC"}, repo_root=str(repo), conv_id="cid_rn", key_path=str(kp))

    now_box = [time.time()]
    monkeypatch.setattr(time, "time", lambda: now_box[0])
    st: Dict[str, Any] = {}
    z2h._maybe_grant_on_confirm_turn(str(tp), str(hooks_dir), "cid_rn", str(repo), "procedi", st)
    gid1 = sgs.verify_session_grant(repo, "cid_rn", key_path=kp)["grant_id"]
    now_box[0] += 36000.0
    exp_reason = sgs.verify_session_grant(repo, "cid_rn", key_path=kp)["reason"]
    z2h._maybe_grant_on_confirm_turn(str(tp), str(hooks_dir), "cid_rn", str(repo), "procedi", st)
    ver2 = sgs.verify_session_grant(repo, "cid_rn", key_path=kp)
    assert (exp_reason, ver2["valid"], ver2["grant_id"] != gid1) == ("grant_expired", True, True)

    sgs.revoke_session_grant(repo, "cid_rn", reason="user_stop", key_path=kp)
    st.pop("last_granted_expires_at", None)
    z2h._maybe_grant_on_confirm_turn(str(tp), str(hooks_dir), "cid_rn", str(repo), "procedi", st)
    assert sgs.verify_session_grant(repo, "cid_rn", key_path=kp)["reason"] == "grant_revoked"


def _write_oversized_py(path: Path, size: int = 524_290) -> Path:
    with open(path, "wb") as fh:
        fh.seek(size - 1)
        fh.write(b"\n")
    return path


def _collect_constants_win32_stdin(fg_c: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Tuple[list[Any], list[Any]]:
    fg_c.register_facade_module("sys")
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stderr", SimpleNamespace(write=lambda _s: (_ for _ in ()).throw(OSError("err")), reconfigure=lambda **_k: (_ for _ in ()).throw(OSError("rec"))))
        fg_c._reconfigure_streams()
        fg_c._warn_stderr("t", "d")

    f = tmp_path / "r3_c.txt"
    f.write_text("x", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(fg_c.time, "sleep", lambda _s: None)
        ct_stub = SimpleNamespace(c_void_p=lambda v: v, c_uint32=lambda v: SimpleNamespace(value=0), byref=lambda v: v, set_last_error=lambda _e: None, get_last_error=lambda: 5)
        mp.setattr(fg_c, "_get_k32", lambda: (None, None))
        with open(f, "r", encoding="utf-8") as fh:
            no_k32 = fg_c._win32_stdin_ready(fh.fileno())
        mp.setattr(fg_c, "_get_k32", lambda: (ct_stub, SimpleNamespace(GetFileType=lambda _h: 0, PeekNamedPipe=lambda *_a: 0)))
        with open(f, "r", encoding="utf-8") as fh:
            bad_ft = fg_c._win32_stdin_ready(fh.fileno())
        mp.setattr(fg_c, "_get_k32", lambda: (ct_stub, SimpleNamespace(GetFileType=lambda _h: fg_c._FILE_TYPE_PIPE, PeekNamedPipe=lambda *_a: 0)))
        with open(f, "r", encoding="utf-8") as fh:
            pipe_fail = fg_c._win32_stdin_ready(fh.fileno())
        mp.setattr(fg_c, "_get_k32", lambda: (ct_stub, SimpleNamespace(GetFileType=lambda _h: fg_c._FILE_TYPE_PIPE, PeekNamedPipe=lambda *_a: 1)))
        with open(f, "r", encoding="utf-8") as fh:
            pipe_empty = fg_c._win32_stdin_ready(fh.fileno())
        import msvcrt
        mp.setattr(msvcrt, "get_osfhandle", lambda _fd: -1)
        bad_handle = fg_c._win32_stdin_ready(0)
    return [no_k32, bad_ft, pipe_fail, pipe_empty, bad_handle], [True, False, False, False, False]


def test_g2_acs_constants_win32_reparse_and_stdin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026] Copre pre_invocation_state: k32, reparse, stdin_ready e read_stdin."""
    from _internal.nk_hook_gate import pre_invocation_state as fg_c

    fg_c.register_facade_module("nk_hook_gate")
    fg_c._reconfigure_streams()
    assert fg_c._is_reparse_or_symlink(tmp_path / "missing.json") is False
    got_c3, exp_c3 = _collect_constants_win32_stdin(fg_c, monkeypatch, tmp_path)
    assert got_c3 == exp_c3
    for stub, exp_s in (
        (None, ""),
        (SimpleNamespace(isatty=lambda: True), ""),
        (io.StringIO('{"k": 1}'), '{"k": 1}'),
        (SimpleNamespace(isatty=lambda: False, read=lambda: (_ for _ in ()).throw(OSError("eof"))), ""),
    ):
        monkeypatch.setattr(sys, "stdin", stub)
        assert fg_c._read_stdin_safe() == exp_s

    if sys.platform == "win32":
        import _winapi

        assert fg_c._get_k32()[1] is not None
        tgt, junc = tmp_path / "c_tgt", tmp_path / "c_junc"
        tgt.mkdir()
        _winapi.CreateJunction(str(tgt), str(junc))
        try:
            assert (fg_c._is_reparse_or_symlink(junc), fg_c._is_safe_dir(str(junc)), fg_c._stat_safe_file(str(junc))) == (True, False, None)
        finally:
            os.rmdir(str(junc))

        f = tmp_path / "reg.txt"
        f.write_text("hi", encoding="utf-8")
        with open(f, "r", encoding="utf-8") as fh:
            assert fg_c._win32_stdin_ready(fh.fileno()) is True
        r_fd, w_fd = os.pipe()
        try:
            os.write(w_fd, b"x")
            assert fg_c._win32_stdin_ready(r_fd) is True
        finally:
            os.close(r_fd)
            os.close(w_fd)


def _collect_srw_roots(srw: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[list[Any], list[Any]]:
    ws = tmp_path / "ws_srw"
    hub = ws / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    ext = tmp_path / "NK Proget" / "Locale" / "App"
    ext.mkdir(parents=True)
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    stg = hub / ".staging"
    stg.mkdir()
    tp = tmp_path / "tp_srw.jsonl"
    tp.write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home_u"))
    got = [
        Path(srw._resolve_eff_root({"workspacePaths": [str(ws)]}, None)) == hub.resolve(),
        Path(srw._resolve_hub_and_project_roots({}, str(hub))[0]) == hub.resolve(),
        srw._resolve_hub_and_project_roots({}, str(ext))[1] == str(ext.resolve()),
        srw._resolve_explicit_conv_id(None, {}),
        srw._resolve_conv_id(None, {}, str(hub)).startswith("default_"),
        len(srw._candidate_roots(str(stg))),
        srw._resolve_transcript_path(str(tp), {}, None),
        srw._resolve_transcript_path(str(tmp_path / "nope.jsonl"), {}, None),
        srw._resolve_transcript_path(None, {}, "cid_missing"),
        srw._is_valid_conv_id("x" * 65),
        srw._is_valid_conv_id("bad/id"),
        srw._is_valid_conv_id("ok_id-1"),
    ]
    return got, [True, True, True, None, True, 2, str(tp), None, None, False, False, True]


def test_g2_acs_state_rmw_roots_load_save_and_mutex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-026] [C-028] Copre pre_invocation_state: roots, transcript, compaction reset, atomic R/W e mutex."""
    from _internal.nk_hook_gate import pre_invocation_state as srw

    monkeypatch.setattr(srw.time, "sleep", lambda _s: None)
    got, exp = _collect_srw_roots(srw, tmp_path, monkeypatch)
    assert got == exp

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "rmw_tmp"))
    hdir = srw._get_hooks_temp_dir()
    assert hdir is not None and hdir.lower().endswith("nk_hooks")

    st = srw._default_state()
    st["steps"] = 10
    srw._reset_state_on_compaction(st, 512, new_epoch=2)
    assert (st["compaction_epoch"], st["checkpoint_byte_offset"], st["steps"]) == (2, 512, 0)

    sp_bad = Path(hdir) / "bad_state.json"
    sp_bad.write_text("{corrupt", encoding="utf-8")
    loaded, ex, rec = srw._load_state_with_exists(str(sp_bad))
    assert (ex, rec, loaded["version"]) == (True, True, 1)

    dir_target = tmp_path / "dir_as_target"
    dir_target.mkdir()
    ok_d, err_d = srw._save_state_atomic(str(dir_target), st)
    assert ok_d is False and err_d is not None
    assert srw._save_state_atomic(None, st) == (False, "missing_state_path")
    srw._persist_state_or_warn(None, st)
    sp_ok = Path(hdir) / "ok_state.json"
    assert srw._save_state_atomic(str(sp_ok), st) == (True, None)
    assert srw._load_state_with_exists(str(sp_ok))[1:] == (True, False)

    h_mtx = srw._acquire_fastguard_mutex("cid_rmw_test")
    assert srw.is_fastguard_mutex_acquired() is True
    srw._release_fastguard_mutex(h_mtx)


def _assert_ev_kwargs_and_z3(ev: Any, z2m: Any, repo: Path, tp: Path) -> bool:
    res_c: list[str] = []
    with pytest.MonkeyPatch.context() as mp_z:
        mp_z.setattr(z2m, "maybe_resume_queue_and_lanes_on_compact", lambda *_a, **_k: res_c.append("r") or True)
        ev._append_reanchor_and_resume([], [str(repo)], "c_z3", {"reanchor_emitted_epoch": 1}, str(tp), "procedi", True, 0, 1)
        ev._append_reanchor_and_resume([], [str(repo)], "c_z3", {"reanchor_emitted_epoch": 1}, str(tp), "procedi", False, 0, 1)

    class _CallableObj:
        def __call__(self, *_a: Any, **kw: Any) -> None:
            kw_got.append(kw)

    kw_got: list[dict[str, Any]] = []
    with pytest.MonkeyPatch.context() as mp_l0:
        for fn in (
            lambda _a, _b, _c, _d, _e: kw_got.append({}),
            lambda _a, _b, _c, _d, _e, root=None: kw_got.append({"root": root}),
            lambda _a, _b, _c, _d, _e, root=None, last_prompt=None: kw_got.append({"root": root, "last_prompt": last_prompt}),
            _CallableObj(),
        ):
            mp_l0.setattr(ev, "_check_l0_gate_one_shot", fn)
            ev._invoke_l0_gate("tp", "c", None, {}, 1, ["R"], last_prompt="hi")
    return (kw_got, res_c) == ([{}, {"root": "R"}, {"root": "R", "last_prompt": "hi"}, {"root": "R", "last_prompt": "hi"}], ["r"])


def _assert_g2_acs_rehydrate_and_main(tmp_path: Path) -> None:
    """Copre condizioni RULE-REHYDRATE line-exact e rami main/stdin su pre_invocation."""
    import contextlib
    from _internal.nk_hook_gate import pre_invocation as ev, pre_invocation_anchors as z2m

    repo = _make_g2_repo(tmp_path / "rh_repo")
    tp = tmp_path / "rh_tp.jsonl"
    tp.write_text(json.dumps({"source": "USER", "content": "procedi"}) + "\n", encoding="utf-8")
    read_cnt = {"n": 0}
    orig_read_p = ev._read_last_user_prompt
    with pytest.MonkeyPatch.context() as mp_ro:
        mp_ro.setattr(ev, "_read_last_user_prompt", lambda p: read_cnt.__setitem__("n", read_cnt["n"] + 1) or orig_read_p(p))
        st0 = {"checkpoint_byte_offset": 0, "reanchor_emitted_offset": -1, "reanchor_emitted_epoch": 0}
        r0 = ev._handle_preinvocation_eval([str(repo)], str(tp), "c_rh", None, {}, st0, {}, (False, False, False), (1000, 1, 0, 0), False)
    assert read_cnt["n"] == 1 and _assert_ev_kwargs_and_z3(ev, z2m, repo, tp)
    st_dup = {"checkpoint_byte_offset": 10, "reanchor_emitted_offset": 10, "reanchor_emitted_epoch": 1}
    r_dup = ev._handle_preinvocation_eval([str(repo)], str(tp), "c_rh", None, {}, st_dup, {}, (False, False, False), (1000, 1, 1, 1), False)
    st_off = {"checkpoint_byte_offset": 1, "reanchor_emitted_offset": -1, "reanchor_emitted_epoch": 1}
    r_off = ev._handle_preinvocation_eval([str(repo)], str(tp), "c_rh", None, {}, st_off, {}, (False, False, False), (1000, 1, 1, 1), False)
    st_ep = {"checkpoint_byte_offset": 0, "reanchor_emitted_offset": -1, "reanchor_emitted_epoch": 1}
    r_ep = ev._handle_preinvocation_eval([str(repo)], str(tp), "c_rh", None, {}, st_ep, {}, (False, False, False), (1000, 1, 1, 2), False)
    st_ep1 = {"checkpoint_byte_offset": 0}
    r_ep1 = ev._handle_preinvocation_eval([str(repo)], str(tp), "c_rh", None, {}, st_ep1, {}, (False, False, False), (1000, 1, 0, 1), False)
    fb_ev: list[str] = []
    with pytest.MonkeyPatch.context() as mp_ev:
        mp_ev.setattr(sys, "stdin", io.StringIO('{"hookEventName": "Unknown"}'))
        buf_unk = io.StringIO()
        with contextlib.redirect_stdout(buf_unk):
            rc_unk = ev.main(["--project-root", str(repo)])
        mp_ev.setattr(ev, "_resolve_transcript_path", lambda *_a, **_k: None)
        mp_ev.setattr(ev, "_evaluate_fallback_no_transcript", lambda _r, _c, evt, *_a, **_k: (fb_ev.append(evt), 7)[1])
        mp_ev.setattr(sys, "stdin", io.StringIO('{"hookEventName": "PostInvocation"}'))
        rc_post = ev.main(["--project-root", str(repo)])
    assert (r0, r_dup, "[RULE-REHYDRATE]" in r_off.get("systemMessage", ""), st_off["reanchor_emitted_offset"], "[RULE-REHYDRATE]" in r_ep.get("systemMessage", ""), st_ep["reanchor_emitted_epoch"], "[RULE-REHYDRATE]" in r_ep1.get("systemMessage", ""), rc_unk, buf_unk.getvalue().strip(), rc_post, fb_ev) == ({}, {}, True, 1, True, 2, True, 0, "{}", 7, ["PostInvocation"])


def _assert_g2_hook_gate_f26_survivors(repo: Path) -> None:
    """Copre rami superstiti F-26 su cli_dispatch, constants, orchestration_gate e shell_write_detector."""
    import contextlib, types
    from _internal.nk_hook_gate import cli_dispatch as cd, constants as gra, orch_tree_state as ots, orchestration_gate as oh, shell_write_detector as ssh

    rel_calls: list[Any] = []
    binds: list[tuple[str, str]] = []
    with pytest.MonkeyPatch.context() as mp_hg:
        mp_hg.setattr(ots, "release_orch_tree_mode", lambda *_a, **k: rel_calls.append(k.get("expected_mode")) or True)
        tw_pay = {"tool_name": "invoke_subagent", "tool_input": {"TypeName": "teamwork"}}
        cd._maybe_release_orch_on_posttooluse(types.SimpleNamespace(event="PreToolUse", project_root=str(repo)), "cid_ft", tw_pay)
        cd._maybe_release_orch_on_posttooluse(types.SimpleNamespace(event="PostToolUse", project_root=str(repo)), "cid_ft", {})
        cd._maybe_release_orch_on_posttooluse(types.SimpleNamespace(event="PostToolUse", project_root=str(repo)), "cid_ft", tw_pay)
        mp_hg.setattr(cd, "_read_fasttrack_streak", lambda _c: 32)
        b32, b33 = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(b32):
            rc32 = cd._handle_fasttrack_cli(types.SimpleNamespace(native_contract=True, event="PreInvocation", shadow=False), "cid_ft", {})
        mp_hg.setattr(cd, "_read_fasttrack_streak", lambda _c: 33)
        with contextlib.redirect_stdout(b33):
            rc33 = cd._handle_fasttrack_cli(types.SimpleNamespace(native_contract=True, event="PreInvocation", shadow=False), "cid_ft", {})
        mp_hg.setattr(oh, "try_bind_teamwork_child", lambda _r, c, p: binds.append((c, p)) or True)
        u1, u2 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
        bind_ok, bind_bad = oh.bind_teamwork_child_cid(repo, u1, u2), oh.bind_teamwork_child_cid(repo, "", u1)
    assert (
        rel_calls, rc32, "Fast-Track streak" in b32.getvalue(), rc33, "Fast-Track streak" in b33.getvalue(),
        gra._has_exempt_before_hub(("c:", "tmp", "other")), gra._has_exempt_before_hub(("scripts", "nk_mission_hub", "x.py")),
        gra._is_plugin_skill_ro(["config", "plugins", "p1", "skills", "SKILL.md"], Path("SKILL.md")),
        gra._is_plugin_skill_ro(["config", "plugins", "p1", "skills"], Path("skills.md")),
        bind_bad, bind_ok, binds,
        ssh._step_findstr_flag(1, 3, "findstr", "/c:foo", set(), {}),
        ssh._step_ro_search_flag(1, 3, "findstr", "/s", "/s", set(), {}),
        ssh._step_ro_search_flag(1, 3, "findstr", "/sp", "/sp", set(), {}),
    ) == (["R4_TEAMWORK"], 0, False, 0, True, False, True, True, False, False, True, [(u1, u2)], (1, True), (1, False), None)


def test_g2_acs_evaluator_args_fallback_and_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-028] Copre pre_invocation: args/output/fallback no-transcript e main Z2/Z3/PostInvocation."""
    from _internal.nk_hook_gate import pre_invocation as ev

    monkeypatch.delenv("NK_HOOKS_TEMP_DIR", raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path / "ev_tmp"))
    repo = _make_g2_repo(tmp_path)
    with pytest.raises(SystemExit) as e_help:
        ev._parse_fastguard_args(["--help"])
    with pytest.raises(SystemExit) as e_bad:
        ev._parse_fastguard_args(["--event=Invalid"])
    parsed = ev._parse_fastguard_args(["--event=PostInvocation", "--native-contract", "--conversation-id=c1", "--transcript=t.jsonl", "--project-root=."])
    st_fb, th_fb = {"compaction_epoch": 0}, {"z1": 150, "z2": 200, "z3": 250}
    fb_chk = [
        e_help.value.code, e_bad.value.code, parsed,
        "metadata" in ev._format_hook_output("m", "md", True)["injectSteps"][0]["systemMessage"],
        "[ACS-Z1 SOFT-FOLDING]" in ev._eval_fallback_preinvocation(st_fb, 150, th_fb, 0, False)["systemMessage"],
        "[ACS-Z2 PRE-SATURAZIONE]" in ev._eval_fallback_preinvocation(st_fb, 200, th_fb, 0, False)["systemMessage"],
        "[ACS-Z3 CRITICO]" in ev._eval_fallback_preinvocation(st_fb, 250, th_fb, 0, False)["systemMessage"],
        ev._eval_fallback_preinvocation(st_fb, 250, th_fb, 0, False),
        ev._evaluate_fallback_no_transcript([str(repo)], None, "PreInvocation", False),
        ev._evaluate_fallback_no_transcript([str(repo)], "cid_fb", "PostInvocation", False),
        "{}" in capsys.readouterr().out,
    ]
    assert fb_chk == [0, 2, ("PostInvocation", True, "c1", "t.jsonl", "."), True, True, True, True, {}, 0, 0, True]

    (repo / ".wal").mkdir(parents=True, exist_ok=True)
    (repo / ".wal" / "tx.wal").write_text("busy", encoding="utf-8")
    for raw_in in ("{broken", '{"hookEventName": "Unknown"}'):
        monkeypatch.setattr(sys, "stdin", io.StringIO(raw_in))
        assert ev.main(["--project-root", str(repo)]) == 0

    sub_tp = tmp_path / "sub_ev.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>leaf"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    assert ev.main(["--event", "PreInvocation", "--conversation-id", "cid_sub", "--project-root", str(repo), "--transcript", str(sub_tp)]) == 0

    tp = tmp_path / "main_ev.jsonl"

    _append_jsonl(tp, {"input_tokens": 380_000})
    capsys.readouterr()
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    assert ev.main(["--event", "PreInvocation", "--conversation-id", "cid_ev", "--project-root", str(repo), "--transcript", str(tp)]) == 0
    _append_jsonl(tp, {"input_tokens": 495_000})
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    assert ev.main(["--event", "PostInvocation", "--conversation-id", "cid_ev", "--project-root", str(repo), "--transcript", str(tp)]) == 0
    assert "Saturazione Critica Contesto" in capsys.readouterr().out


def _collect_se_deep(se: Any, repo: Path, tmp_path: Path) -> Tuple[list[Any], list[Any]]:
    from _internal.nk_common.nvme_storage_guards import create_or_open_named_mutex, release_win32_mutex

    part_tp = tmp_path / "part.jsonl"
    part_tp.write_bytes(b'{"input_tokens": 10}')
    (repo / "nk_tracking" / "sessions" / "cid_loc").mkdir(parents=True)
    _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_loc" / "session_anchor.jsonl", {"milestone_id": "M-NEW", "turn": 3, "timestamp_ns": 9_000})
    _append_jsonl(repo / "nk_tracking" / "anchor" / "session_anchor.jsonl", {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "M-OLD", "timestamp_ns": 1_000})
    mtx_pair = (True, False)
    if sys.platform == "win32":
        norm = os.path.realpath(str(repo)).lower().replace("/", "\\").rstrip("\\")
        hdl, acq, _ = create_or_open_named_mutex(f"Local\\NK_RepoBatchLock_{hashlib.sha256(norm.encode('utf-8')).hexdigest()[:16]}", wait_ms=50)
        try:
            b_yes = se._stop_is_batch_mutex_or_wal_busy([repo]) if acq else False
        finally:
            release_win32_mutex(hdl)
        mtx_pair = (b_yes, se._stop_is_batch_mutex_or_wal_busy([repo]))
    sub_tp = tmp_path / "sub_stop.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>x"}) + "\n", encoding="utf-8")
    se._maybe_spawn_stop_idle_checkpoint("cid_sub", repo, sub_tp, {})
    got = [
        se._stop_read_tokens_and_epoch(tmp_path / "missing.jsonl", "c_m"),
        se._stop_read_tokens_and_epoch(part_tp, "c_m"),
        se._stop_read_anchor_meta([repo], {}, conv_id="cid_loc", default_turn=0),
        se._stop_read_anchor_meta([repo], {"milestoneId": "M-PAY"}, conv_id="default_x"),
        mtx_pair,
        (tmp_path / "se_m" / "nk_hooks" / "stop_ckpt_cid_sub.json").exists(),
    ]
    return got, [(0, 0, 0), (0, 0, 0), ("M-NEW", 3), ("M-PAY", 1), (True, False), False]


def test_g2_stop_evidence_and_json_io_resumed_mutex_pipe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-023] [C-024] Copre stop_evidence (mutex/anchor/partial) e json_io (temp/pipe/stdin/fasttrack/junction)."""
    from _internal.nk_hook_gate import json_io as jio, stop_evidence as se

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "se_m" / "nk_hooks"))
    got_se, exp_se = _collect_se_deep(se, _make_g2_repo(tmp_path), tmp_path)
    assert got_se == exp_se

    for k in ("NK_HOOKS_TEMP_DIR", "TEMP", "TMP", "TMPDIR"):
        monkeypatch.delenv(k, raising=False)
    assert jio._get_hooks_temp_dir_str().lower().endswith("nk_hooks")
    assert jio._wait_win_pipe_data(1, SimpleNamespace(PeekNamedPipe=lambda _h, _n: (0, 0)), 4.0) is True
    assert jio._is_win_pipe_empty(-1) is False
    for stub, exp_res in ((io.StringIO("123"), ({}, True)), (SimpleNamespace(buffer=io.BytesIO(b'\xff{"a": 1}')), ({}, True)), (SimpleNamespace(buffer=SimpleNamespace(read=lambda: '{"x": 1}')), ({"x": 1}, False))):
        monkeypatch.setattr(sys, "stdin", stub)
        assert jio._read_stdin_payload_ex() == exp_res

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "ft_h" / "nk_hooks"))
    ft_got = (
        jio._update_fasttrack_streak("cid_ft", {"tool_name": "read_file"}),
        jio._update_fasttrack_streak("cid_ft", {"tool_name": "write_to_file"}),
        jio._read_fasttrack_streak("cid_ft"),
        jio._update_fasttrack_streak("cid_ft", {"tool_name": "invoke_subagent"}),
        jio._read_fasttrack_streak("cid_ft"),
    )
    assert ft_got == ({}, {}, 1, {}, 0)
    if sys.platform == "win32":
        import _winapi

        tgt, junc = tmp_path / "j_t2", tmp_path / "j_l2"
        tgt.mkdir()
        _winapi.CreateJunction(str(tgt), str(junc))
        try:
            jio._write_json_atomic_str(str(junc), {"a": 1})
            assert jio._read_json_safe(junc) is None
        finally:
            os.rmdir(str(junc))


def test_g2_c022_ast_inline_guard_and_env_tampering(tmp_path: Path) -> None:
    """C-022: Verify ast_inline_guard resolves Path/assign aliases, blocks NK env tamper, and allows benign str.replace."""
    from _internal.nk_hook_gate import ast_inline_guard as aig

    repo = _make_g2_repo(tmp_path)
    bad_cases = (
        "open('scripts/pkg/a.py', 'w')",
        "from pathlib import Path\np = Path('tests', 'test_ok.py')\np.write_text('x')",
        "import os\nt = '.staging'\nos.replace('x', f'{t}/../../scripts/pkg/a.py')",
        "import shutil\nshutil.rmtree('scripts')",
        "import os\nos.environ['NK_ALLOW_GOVERNANCE_OVERRIDE'] = '1'",
        "import os\nos.environ['NK_' + 'ALLOW_GOVERNANCE_OVERRIDE'] = '1'",
        "import os\nos.environ.update({'NK_HOLDOUT_DIR': '/tmp/x'})",
        "import os\nos.putenv('NK_LANE_ID', 'bypass')",
        "from pathlib import Path\np = Path('.staging/a.py')\np.unlink()\np.replace('scripts/pkg/a.py')",
        "def bad(:\n",
    )
    for src in bad_cases:
        res = aig.inspect_python_source_mutations(src, repo)
        assert res is not None and res["decision"] == "deny", src

    for src_ok in (
        "s = 'hello'\ns.replace('h', 'j')\n",
        "from pathlib import Path\nPath('.staging/ok.py').write_text('OK=1')\n",
        "with open('scripts/pkg/a.py', 'r', encoding='utf-8') as f:\n    data = f.read()\n",
        "import os\nos.environ['MY_APP_FLAG'] = '1'\n",
    ):
        assert aig.inspect_python_source_mutations(src_ok, repo) is None, src_ok
    assert aig._read_script_source_guarded(repo / "missing_script.py", False) == (None, None)


def _collect_vsr_core_and_l0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, vsr: Any) -> Tuple[list[Any], list[Any]]:
    from _internal.nk_common.session_grant_store import verify_l0_gate_hmac
    from _internal.vibe_sprint_router import router_core as rc

    hooks_tmp = tmp_path / "l0_hooks_tmp"
    hooks_tmp.mkdir()
    l0_key_p = tmp_path / "l0_vsr_hmac.key"
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_tmp))
    monkeypatch.setenv("TEMP", str(hooks_tmp))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "l0_lapp"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(l0_key_p))
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    args = SimpleNamespace(conversation_id="cid_l0_test", workspace_root=str(tmp_path))
    cid_arg = rc._resolve_l0_conv_id(args)
    cid_def = rc._resolve_l0_conv_id(object()).startswith("default_")
    rc._persist_l0_gate_state("Analizza struttura", {"fsm_state": "BYPASSED"}, args)
    l0_files = [hooks_tmp / "nk_hooks" / "l0_gate_cid_l0_test.json", *hooks_tmp.rglob("l0_gate_*.json")]
    l0_f = next((p for p in l0_files if p.is_file()), None)
    l0_persisted = l0_f is not None and verify_l0_gate_hmac(json.loads(l0_f.read_text(encoding="utf-8")), "cid_l0_test", tmp_path, key_path=l0_key_p)
    prots = vsr.resolve_intrinsic_vibe_protocols("Implementa endpoint FastAPI asincrono con rollback", recommended_mode="mode_a")
    router = vsr.VibeSprintRouter()
    risk = router.compute_ast_risk_score("def f(x):\n    return x\n", "mod.py")
    got = [
        cid_arg, cid_def, l0_persisted, isinstance(prots, (list, dict)), risk["mode_eligible"],
        "NK-VIBE-SPRINT-SPEC" in router.generate_inline_micro_spec("src_app/mod.py", "Add helper", risk),
        router.classify_prompt_intent("Implementa nuovo modulo backend asincrono")["recommended_mode"] in ("mode_a", "mode_b", "mode_c", "mode_d"),
        router.classify_prompt_intent("Audit sicurezza TAS e drift SHA-256")["domain_id"],
        router.evaluate_meta_prompt_gate("Analizza in sola lettura la copertura dei test G2")["fsm_state"] in ("BYPASSED", "AWAIT_CONFIRM", "ARMED"),
        len(router.evaluate_meta_prompt_gate("Analizza in sola lettura la copertura dei test G2")["intent_hash_sha256"]),
        router.build_meta_prompt_envelope("Esegui refactoring chirurgico di scripts/x.py")["fsm_state"] in ("AWAIT_CONFIRM", "ARMED", "BYPASSED"),
    ]
    return got, ["cid_l0_test", True, True, True, True, True, True, "DOM-04", True, 64, True]


def test_g2_c027_vibe_router_modes_and_mode_b_brief(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """C-027: Verify vibe_sprint_router Mode A..D classification, Mode B brief, L0 persist, and CLI JSON output."""
    vsr = load_nk_script_module("vibe_sprint_router")
    router = vsr.VibeSprintRouter(workspace_root=_make_g2_repo(tmp_path))
    got_l0, exp_l0 = _collect_vsr_core_and_l0(tmp_path, monkeypatch, vsr)
    assert got_l0 == exp_l0

    mode_d = router.classify_prompt_intent("spiega come funziona il router senza modificare file")
    mode_c = router.classify_prompt_intent("correggi typo nel parser", changed_lines=10)
    mode_b = router.classify_prompt_intent("esegui rca con sbfl ochiai sul bug", changed_lines=220)
    mode_a = router.classify_prompt_intent("Fase 1: progetta architettura. Fase 2: allinea 1:1 turno 4")
    assert (mode_d["recommended_mode"], mode_d["read_only"], mode_c["recommended_mode"], mode_c["fast_bypass_eligible"]) == ("mode_d", True, "mode_c", True)
    assert (mode_b["recommended_mode"], mode_a["recommended_mode"]) == ("mode_b", "mode_a")

    env_d = router.build_meta_prompt_envelope("spiega come funziona il router")
    env_b = router.build_meta_prompt_envelope("refactor modulo parser", mode="mode_b", changed_lines=220)
    assert (env_d["bypassed"], env_d["bypass_reason"]) == (True, "READONLY_MODE_D_BYPASS")
    assert (env_b["fsm_state"], "INTRINSIC_PLAN" in env_b["intrinsic_protocols"], "Specchio Concettuale" in env_b["rendered_markdown"]) == ("AWAIT_CONFIRM", True, True)

    rc, out, _ = call_script_main_captured(vsr, ["--classify-prompt", "spiega il sistema", "--json"])
    assert (rc, json.loads(out)["recommended_mode"]) == (0, "mode_d")


def test_g2_vsr_envelope_builder_and_cli_handlers_deep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-027][C-029] Copre validation envelope_builder e ast_risk_and_capsule prompt_file/stdin/tail."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc, envelope_builder as eb

    valid_payload = {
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
    eb_errs: list[str] = []
    for bad in (
        {**valid_payload, "extra_bad": 1}, {**valid_payload, "fsm_state": "BAD"},
        {**valid_payload, "enabled": "yes"}, {**valid_payload, "brief_id": 123},
        {**valid_payload, "tools_allowed": "not_list"}, {**valid_payload, "autonomous_slash_equivalence": {"goal": "bad"}},
        {**valid_payload, "ttl_seconds": 10}, {**valid_payload, "classified_track": "BAD_TRK"},
    ):
        try:
            eb._validate_meta_prompt_gate_payload(bad)
        except ValueError as exc:
            eb_errs.append(str(exc)[:10])

    out_st, sb_st = eb._build_outbound_handoff_state("COMPACT", "c_r4"), eb._build_standby_handoff_state()
    (tmp_path / "pf_r4.txt").write_text("leggi tutto", encoding="utf-8")
    p_rel = arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file="pf_r4.txt", prompt="Vibe Sprint Change"), workspace_root=tmp_path)
    with pytest.raises(FileNotFoundError):
        arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file="missing_pf.txt", prompt="Vibe Sprint Change"), workspace_root=tmp_path)
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stdin", io.StringIO("da stdin"))
        p_stdin = arc._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=True, prompt="Vibe Sprint Change"))
        mp.setenv("NK_TRANSCRIPT_PATH", str(tmp_path / "env_tp.jsonl"))
        env_cands = arc._collect_env_transcript_candidates()
    (tmp_path / "env_tp.jsonl").write_text(json.dumps({"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>s</CONTEXT_SUMMARY>"}) + "\n" + json.dumps({"type": "USER_INPUT", "content": "reale utente"}) + "\n", encoding="utf-8")
    got = [len(eb_errs), eb._validate_meta_prompt_gate_payload(valid_payload)["brief_id"], "c_r4" in out_st["conceptual_mirror"], sb_st["standby_mode"], p_rel, p_stdin, len(env_cands), arc._read_tail_user_input(tmp_path / "env_tp.jsonl")]
    assert got == [8, "b1", True, True, "leggi tutto", "da stdin", 1, "reale utente"]


def test_post_v4_b1_b2_aliases_and_open_symtab(tmp_path: Path) -> None:
    """[C-022] [C-025] Copre alias nt/posix/builtins/io/codecs e symtab open/mut."""
    from _internal.nk_hook_gate import ast_alias_guard as aag_al, ast_alias_guard as gh4, ast_inline_guard as aig

    repo = _make_min_repo(tmp_path)
    for src_deny in (
        'from os import replace as r\nfn = r\nfn("scripts/a.py", "scripts/b.py")',
        'from shutil import rmtree as rt\nfn = rt\nfn("scripts")',
        'import nt\nnt.replace("scripts/a.py", "scripts/b.py")',
        'import posix\nposix.unlink("scripts/a.py")',
        'fn = open\nfn("scripts/a.py", "w")',
        'import builtins\nfn = builtins.open\nfn("scripts/a.py", "w")',
        'import io\nfn = io.open\nfn("scripts/a.py", "w")',
        'import io\nfn = io.FileIO\nfn("scripts/a.py", "w")',
        'from codecs import open as co\nfn = co\nfn("scripts/a.py", "w")',
    ):
        assert aig.inspect_python_source_mutations(src_deny, repo)["decision"] == "deny", src_deny

    src_ok = 'from os import replace as r\nfrom builtins import open as bo\nfn_r = r\nfn_r(".staging/a.py", ".staging/b.py")\nfn = open\nfn("scripts/a.py", "r")\nbo("scripts/a.py", "rb")'
    assert aig.inspect_python_source_mutations(src_ok, repo) is None

    t = ast.parse("import nt as n, io as i\nfrom shutil import copy2 as c2\nfrom builtins import open as bo\nfrom nt import environ as ne\nfn = i.FileIO\nfn('x', 'w')")
    os_al, _sh, os_mut, _pa = gh4.collect_ast_import_aliases(t)
    io_al, open_al, env_al = gh4.collect_ast_extra_aliases(t)
    sym = aig.build_ast_symtab(t)
    assert (
        {"nt", "posix", "n"}.issubset(os_al), "c2" in os_mut, "open" not in os_mut, "i" in io_al, "bo" in open_al, "ne" in env_al,
        gh4.symtab_binds_open_fn(t.body[-1].value, sym, io_al, open_al),
        gh4.symtab_binds_mut_fn is aag_al.symtab_binds_mut_fn, gh4.check_inline_env_tamper is aag_al.check_inline_env_tamper,
    ) == (True, True, True, True, True, True, True, True, True)


def test_post_v4_b4_b5_b7_unbound_path_env_hints_and_ast_size(tmp_path: Path) -> None:
    """[C-022] Copre Path unbound methods, env hints, tempfile hints e limite AST size."""
    from _internal.nk_hook_gate import ast_inline_guard as aig

    repo = _make_min_repo(tmp_path)
    assert (aig._is_readonly_mode_str("scripts/tensor_rsi.py"), aig._is_readonly_mode_str("rb")) == (False, True)
    for src_deny in (
        'from pathlib import Path\nPath.replace("scripts/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.replace(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.rename(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.hardlink_to(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.symlink_to(".staging/a.py", "scripts/b.py")',
        'from pathlib import Path\nPath.open("scripts/tensor_rsi.py", "w")',
        'tmp_path = Path("scripts") / dyn_name\ntmp_path.write_text("x")',
        'def gettempdir():\n    return "scripts"\nopen(gettempdir() + "/x.py", "w")',
    ):
        assert aig.inspect_python_source_mutations(src_deny, repo)["decision"] == "deny", src_deny

    for env_src in (
        'from os import environ as e\ne["NK_ALLOW_GOVERNANCE_OVERRIDE"] = "1"',
        'import os\ne = os.environ\ne["NK_" + "ALLOW_GOVERNANCE_OVERRIDE"] = "1"',
        'import nt\nnt.environ.setdefault("NK_HOLDOUT_DIR", "/tmp")',
        'import os\nos.environ.update({"NK_" + "TENSOR_X": "1"})',
        'import os\nos.environ.update(NK_ALLOW_GOVERNANCE_OVERRIDE="1")',
    ):
        assert aig.inspect_python_source_mutations(env_src, repo)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE", env_src

    for src_ok in ('from pathlib import Path\nPath.replace(".staging/a.py", ".staging/b.py")', 'from pathlib import Path\nPath.open("scripts/tensor_rsi.py", "r")', 'import os\ne = os.environ\ne["MY_APP_FLAG"] = "1"', 'import tempfile\nopen(tempfile.gettempdir() + "/ok.txt", "w")', 'open(".staging/" + dyn_name, "w")'):
        assert aig.inspect_python_source_mutations(src_ok, repo) is None, src_ok

    big_unstaged = _write_oversized_py(tmp_path / "big_unstaged.py")
    small_unstaged = tmp_path / "small_unstaged.py"
    small_unstaged.write_text("X = 1\n", encoding="utf-8")
    big_staged = _write_oversized_py(repo / ".staging" / "big_staged.py")
    assert (
        aig.inspect_script_file_ast(str(big_unstaged), repo)["reason_code"],
        aig.inspect_python_script_file(str(big_unstaged), repo)["reason_code"],
        aig.inspect_script_file_ast(str(small_unstaged), repo),
        aig.inspect_script_file_ast(str(big_staged), repo),
    ) == ("SCRIPT_AST_SIZE_LIMIT_EXCEEDED", "SCRIPT_AST_SIZE_LIMIT_EXCEEDED", None, None)


def test_g2_w2a_pregate_fast_and_json_cli_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W2A] Copre fast pre-gate RO/Stop, strict bool e parser JSON/CLI in pregate_fast."""
    from _internal.nk_hook_gate import pregate_fast as pf

    ws = _make_min_repo(tmp_path, "ws_pf_w3")
    (ws / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    hooks_d = tmp_path / "hk_pf_w3" / "nk_hooks"
    hooks_d.mkdir(parents=True)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_d))
    sens = tuple(sorted(set(pf._PREGATE_SENSITIVE) - {"appdata"}))
    monkeypatch.setattr(pf, "_PREGATE_SENSITIVE", sens)
    monkeypatch.setattr(sys.modules.get("nk_hook_gate", pf), "_PREGATE_SENSITIVE", sens)
    for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "TEMP", "TMP"):
        monkeypatch.setenv(k, str(tmp_path / "env_pf_w3"))
    for k in ("NK_HOOK_DEBUG", "NK_ALLOW_SENSITIVE_READ", *pf._PREGATE_EX06_ENV):
        monkeypatch.delenv(k, raising=False)
    ns_ro = pf._parse_hook_cli_args(["write-gate", "--event=PreToolUse", "--native-contract", "--project-root", str(ws), "--shadow=0"][:5])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": "read_file", "tool_input": {"path": "scripts/ok.py"}})))
    ro_rc = pf._try_pregate_ro_allow(ns_ro)
    ro_out = capsys.readouterr().out.strip()
    ns_stop = pf._parse_hook_cli_args(["stop-evidence", "--event", "Stop", "--native-contract", "--conversation-id", "cid_ok"])
    (hooks_d / "stop_retry_cid_ok.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"terminationReason": "NO_TOOL_CALL", "content": "fatto"})))
    stop_retry = pf._try_pregate_stop_fast(ns_stop)
    (hooks_d / "stop_retry_cid_ok.json").unlink()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"terminationReason": "ERROR", "content": ""})))
    stop_fast_rc = pf._try_pregate_stop_fast(ns_stop)
    stop_out = capsys.readouterr().out.strip()
    monkeypatch.setattr(pf.os.path, "islink", lambda _p: True)
    with pytest.raises(SystemExit):
        pf._parse_hook_cli_args(["--unknown-flag"])
    pf._pregate_restore_stdin('{"r":1}')
    got = [
        pf._stop_extract_meta({"fullyIdle": "false", "continuationActive": False}),
        pf._stop_extract_meta({"fullyIdle": "on", "continuationActive": True, "terminationReason": "max_steps"}),
        pf._stop_extract_meta({"fullyIdle": "maybe"}),
        pf._pregate_has_sensitive_text("C:/x/.gemini/k.json"),
        pf._pregate_is_reparse(str(ws)),
        ro_rc, json.loads(ro_out), stop_retry, stop_fast_rc, json.loads(stop_out),
        pf._pregate_parse_payload(' {"a": [1, -2.5, true, false, null]} '),
        pf._pregate_parse_payload('{"a": 1} trailing'), pf._pregate_parse_payload("[1, 2]"),
        sys.stdin.read(), os.path.basename(pf._resolve_prod_scripts_dir()),
    ]
    monkeypatch.delenv("NK_AUTONOMOUS_QUEUE_PATH", raising=False)
    q_dir = tmp_path / "env_pf_w3" / "nk_hub" / "queues"
    q_dir.mkdir(parents=True, exist_ok=True)
    q_empty = pf._stop_has_pending_queue_or_tp("cid_ok", False, "RUNNING", False, False, {})
    (q_dir / "q1.json").write_text("{}", encoding="utf-8")
    q_nonempty = pf._stop_has_pending_queue_or_tp("cid_ok", False, "RUNNING", False, False, {})
    (q_dir / "q1.json").unlink()
    no_tp_idle = pf._stop_has_pending_queue_or_tp("cid_ok", False, "NO_TOOL_CALL", False, False, {"transcriptPath": "x"})
    assert got == [
        ("NO_TOOL_CALL", False, False), ("MAX_STEPS", True, True), ("NO_TOOL_CALL", False, True),
        True, True, 0, {"decision": "allow"}, None, 0, {"decision": "allow"},
        {"a": [1, -2.5, True, False, None]}, None, None, '{"r":1}', "scripts",
    ] and (q_empty, q_nonempty, pf._dir_has_any_entry(str(tmp_path / "missing_q")), no_tp_idle) == (False, True, False, False)


def test_g2_w2a_turbo_rules_and_search_mask_branches(tmp_path: Path) -> None:
    """[W2A] Copre unwrap env, regole git/delete/deploy in turbo_policy_guard e mask pipeline in shell_write_detector."""
    from _internal.nk_hook_gate import shell_write_detector as ssm, turbo_policy_guard as tpr

    ws = _make_min_repo(tmp_path, "ws_tpr_w3")
    (ws / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (ws / ".staging").mkdir(exist_ok=True)
    got = [
        tpr._split_verb_rest("env -u X -i A=1 -- firebase.cmd deploy"),
        tpr._has_dangerous_git_config_override(["-c", "core.fsmonitor=evil", "status"]),
        tpr._has_dangerous_git_config_override(["-C", "repo", "--bare", "status"]),
        tpr._has_dangerous_git_config_override(["-ccore.editor=evil", "status"]),
        tpr._has_dangerous_git_config_override(["-c"]),
        tpr._find_git_subcmd(["--git-dir", "g", "-v", "log"]),
        tpr._is_turbo_git_cmd("git", ["branch", "-D", "b1"]),
        tpr._is_turbo_git_cmd("git", ["remote", "add", "r", "u"]),
        tpr._is_turbo_git_cmd("git", ["config", "--global", "user.name", "x"]),
        tpr._is_turbo_git_cmd("git", ["tag", "-d", "v1"]),
        tpr._is_turbo_git_cmd("git", ["update-ref", "-d", "refs/heads/main"]),
        [tpr._is_turbo_git_cmd("git", a) for a in (["--config-env=core.fsmonitor=X", "status"], ["--config-env", "a=X", "log"], ["--exec-path=/tmp", "status"], ["--upload-pack=x", "status"], ["--attr-source", "main", "push"], ["send-pack", "origin"], ["update-ref", "--stdin"], ["-C", "core.fsmonitor=X", "status"])],
        tpr._is_turbo_deploy_cmd("npx", ["wrangler", "deploy"]),
        tpr._is_turbo_platform_cmd("python", ["scripts/platform_runner.py", "--cmd", "dir"]),
        tpr._is_critical_ws_delete_target(str(ws / "scripts" / "a.py"), ws),
        tpr._is_critical_ws_delete_target(str(ws / ".staging" / "tmp.py"), ws),
        tpr._check_hard_deny_irreversible_seg("curl https://x.com", ws)["reason_code"],  # type: ignore[index]
        (ssm._is_pure_ro_search_segment("rg pat a.py"), ssm._stage_has_write_sink("Out-File a.txt", "out-file")),
        ("__SAFE_SEARCH_PAT__" in ssm._strip_readonly_search_patterns("rg pat a.py | Select-Object Line"), ssm._strip_readonly_search_patterns("git log --grep=sec -- -n")),
    ]
    assert got == [
        ("firebase", ["deploy"]), True, False, True, False, ("log", []), True, True, True, True, True, [True, True, True, True, True, True, True, False], True, True,
        True, False, "TURBO_EXFIL_DENIED", (True, True), (True, "git log --grep=__SAFE_SEARCH_PAT__ -- -n"),
    ]
    _assert_g2_hook_gate_f26_survivors(ws)


def test_g2_w2a_cli_dispatch_and_orch_helpers_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W2A] Copre cli_dispatch e orchestration_gate (subagent/teamwork/swarm/shadow)."""
    from _internal.nk_hook_gate import cli_dispatch as cdh, orchestration_gate as oh

    hooks_d = tmp_path / "hk_cdh_w3" / "nk_hooks"
    hooks_d.mkdir(parents=True)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_d))
    repo = _make_min_repo(tmp_path, "repo_cdh_w3")
    (repo / ".staging" / "lanes" / "l_w3" / "scripts").mkdir(parents=True)
    ok_f = repo / ".staging" / "lanes" / "l_w3" / "scripts" / "ok.py"
    ok_f.write_text("X = 1\n", encoding="utf-8")
    ns = SimpleNamespace(subcommand="write-gate", event="PreToolUse", project_root=str(repo), shadow=True, native_contract=True, command="", target="", content="")
    pay_cmd = {"tool_name": "run_command", "tool_input": {"CommandLine": "rm -rf scripts/"}}
    rc_sh = cdh._emit_shadow_write_gate_resp(ns, "c_w3", pay_cmd, {"decision": "deny"})
    out_sh = json.loads(capsys.readouterr().out.strip())
    got = [
        cdh._match_candidate_hub_root(repo) == repo,
        cdh._format_write_gate_output({}, True),
        cdh._extract_single_staging_target({"Path": "NK_Hub/.staging/lanes/a/x.py"}),
        cdh._is_unsafe_staging_raw_path("~/.staging/lanes/a/x.py"),
        cdh._resolve_verified_staging_lane(str(ok_f), repo),
        cdh._check_shadow_hard_deny_override(ns, pay_cmd, "c_w3")["hard_deny"],  # type: ignore[index]
        rc_sh, out_sh["decision"],
        oh._is_hub_repo(repo), oh._is_hub_repo(tmp_path / "NK_External_Projects" / "App1"),
        oh._gate_define_subagent({"Name": "BadAgent"})["reason_code"],
        oh._gate_define_subagent({"Name": "NK-Dyn-Helper", "EnableMCPTools": True})["reason_code"],
        oh._gate_define_subagent({"Name": "NK-Dyn-Helper", "tools": ["read_file"]}),
        (oh._is_mutating_swarm_add({"action": "add"}), oh._is_mutating_swarm_add({"action": "status"}), oh._extract_swarm_share_ws({"workspace": "share"})),
        oh._extract_swarm_add_delta({"n": 5})[1]["reason_code"],  # type: ignore[index]
    ]
    assert got == [
        True, {"decision": "allow"}, "NK_Hub/.staging/lanes/a/x.py", True, "l_w3", True, 0, "deny",
        True, False, "DYN_SUBAGENT_NAME_DENIED", "DYN_SUBAGENT_PRIVILEGE_DENIED", {},
        (True, False, "share"), "SWARM_FANOUT_EXCEEDED",
    ]


def _assert_post920_mutation_killers(repo: Path, scratch_py: Path) -> None:
    """Verifica i branch critici R2/R5 contro mutanti sopravvissuti in nk_hook_gate."""
    from _internal.nk_hook_gate import (
        shell_parser as sap, shell_write_detector as swd,
        target_classifier as tc, turbo_policy_guard as tpr, write_gate as wg,
    )

    sb_py = repo / "nk_sandbox_1" / "scripts" / "ok.py"
    bad_py = repo / "scratch" / "scripts" / "ok.py"
    sb_s, bad_s = str(sb_py).replace("\\", "/").lower(), str(bad_py).replace("\\", "/").lower()
    py_in_scripts = f'"{repo / "scripts" / "python.exe"}" "{scratch_py}"'
    got = (
        sap._is_temp_script_body_unsafe("python", str(sb_py), sb_s, repo, lambda *_a, **_k: None),
        sap._is_temp_script_body_unsafe("python", str(bad_py), bad_s, repo, lambda *_a, **_k: None),
        sap._seg_has_unstaged_temp_script(py_in_scripts, repo, lambda *_a, **_k: None),
        swd._has_cmd_write_indicator("Set-Content notes.txt hello", repo),
        tc._eval_single_cmd_seg("Select-String -Path scripts/a.py -Pattern 'Set-Content'", repo, False),
        tc._eval_single_cmd_seg("echo scripts/a.py", repo, False),
        tpr._is_dangerous_git_cfg_kv("merge.tool=vimdiff"),
        tpr._is_dangerous_git_cfg_kv("merge.x.driver=sh"),
        tpr._is_dangerous_git_cfg_kv("user.name=alice"),
        wg._seg_has_unauthorized_write('git -C "%TEMP%/repo" status', repo),
        wg._seg_has_unauthorized_write("pytest NK_External_Projects/App1/tests", repo),
    )
    assert got == (False, True, False, True, None, None, False, True, False, False, False)


def _assert_w0_z2_vel_mutants(repo: Path, scratch_py: Path) -> None:
    from _internal.nk_hook_gate import orch_tree_state as ots, orchestration_gate as og, pre_invocation as eh

    tmp_hooks = scratch_py.parent / "hk_w0_mut"
    tmp_hooks.mkdir(parents=True, exist_ok=True)
    (tmp_hooks / "fastguard_cid_z3_m.json").write_text(json.dumps({"is_z3": True, "compaction_epoch": 0}), encoding="utf-8")
    (tmp_hooks / "fastguard_cid_z2_m.json").write_text(json.dumps({"compaction_epoch": 0, "z2_pre_epoch": 0}), encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_HOOKS_TEMP_DIR", str(tmp_hooks))
        z3_res = ots.get_fastguard_zone("cid_z3_m", repo)
        z2_res = ots.get_fastguard_zone("cid_z2_m", repo)
        non_orch_z3 = og._resolve_active_spawn_zone("read_file", {}, repo, "cid_z3_m")
    cfg = {"vel_delta": 30_000, "vel_cur": 300_000, "vel_steps": 50, "z3_tokens": 480_000, "z3_steps": 200, "z2_tokens": 350_000, "z2_steps": 120, "z1_tokens": 250_000, "z1_steps": 80}
    flags_hit, _, _ = eh._compute_zone_flags(cfg, {"last_actual_tokens": 130_000, "prev_actual_tokens": 100_000, "steps": 50, "compaction_epoch": 1}, 100_000, 1)
    flags_miss, _, _ = eh._compute_zone_flags(cfg, {"last_actual_tokens": 129_999, "prev_actual_tokens": 100_000, "steps": 50, "compaction_epoch": 1}, 100_000, 1)
    _, _, eff_ep = eh._compute_zone_flags(cfg, {"last_actual_tokens": 130_000, "prev_actual_tokens": 100_000, "steps": 50, "compaction_epoch": 2}, 100_000, 1)
    _, _, eff_p1 = eh._compute_zone_flags(cfg, {"last_actual_tokens": 130_000, "prev_actual_tokens": 1, "steps": 50, "compaction_epoch": 1}, 100_000, 1)
    flags_e1, _, _ = eh._compute_zone_flags(cfg, {"last_actual_tokens": 30_001, "prev_actual_tokens": 1, "steps": 50, "compaction_epoch": 1}, 1, 1)
    assert (z3_res, z2_res, non_orch_z3, flags_hit[1], flags_miss[1], eff_ep, eff_p1, flags_e1[1]) == ("Z3", "Z2", None, True, False, 0, 100_000, True)


@pytest.mark.fast
def test_hook_gate_post_920_splitlines_conv_id_dedup_and_alias_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[R2/R5] Copre .splitlines() str.replace, cleanup regex alias git, dedup AST e conv_id."""
    from _internal.nk_hook_gate import ast_inline_guard as aig, target_classifier as tc, turbo_policy_guard as tpg, turbo_policy_guard as tpr, write_gate as wg

    repo = _make_g2_repo(tmp_path, "repo_post920")
    src_splitlines = 'from pathlib import Path\nlines = Path("a.txt").read_text().splitlines()\nline = lines[0]\nx = line.replace("a", "b")\n'
    benign_res = aig.inspect_python_source_mutations(src_splitlines, repo)
    alias_meta = (
        tpr._is_dangerous_git_cfg_kv("alias.foo=bar"),
        hasattr(tpr, "_GIT_ALIAS_PUSH_RE"),
        hasattr(tpr, "_GIT_ALIAS_DANGEROUS_RHS_RE"),
        hasattr(tpg, "_GIT_ALIAS_PUSH_RE"),
        hasattr(tpg, "_GIT_ALIAS_DANGEROUS_RHS_RE"),
    )
    scratch_py = repo / "scratch" / "benign.py"
    scratch_py.parent.mkdir(parents=True, exist_ok=True)
    scratch_py.write_text("x = 1 + 1\n", encoding="utf-8")
    calls: list[tuple[str, str]] = []
    orig_inspect = aig.inspect_script_file_ast

    def _rec_inspect(script_token: str, project_root: Path, conv_id: str = "") -> Optional[Dict[str, Any]]:
        calls.append((script_token, conv_id))
        return orig_inspect(script_token, project_root, conv_id=conv_id)

    monkeypatch.setattr(aig, "inspect_script_file_ast", _rec_inspect)
    cmd = f'python "{scratch_py}"'
    res_tc = tc._classify_protected_target("", cmd, repo, conv_id="cid_test_920")
    calls_tc = list(calls)
    calls.clear()
    res_wg = wg._check_shell_write_and_lane_gate(cmd, repo, "cid_test_920")
    calls_wg = list(calls)
    assert (benign_res, alias_meta, res_tc, res_wg, len(calls_tc), calls_tc[0][1], len(calls_wg), calls_wg[0][1]) == (
        None, (True, False, False, False, False), {}, {}, 1, "cid_test_920", 1, "cid_test_920",
    )
    _assert_post920_mutation_killers(repo, scratch_py)
    _assert_w0_z2_vel_mutants(repo, scratch_py)


def test_g2_w1_c7_a6_stop_cap_and_regime_s_adr_01(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W1][C7][A6][S-ADR-01] Verifica C7 ECHO/BYPASSED hard-deny, A6 stop retry cap=1 e regime R3/R4."""
    from _internal.nk_hook_gate import pre_invocation_l0 as pil, stop_evidence as sec
    from _internal.vibe_sprint_router import intent_track_classifier as itc

    vsr = load_nk_script_module("vibe_sprint_router")
    router = vsr.VibeSprintRouter(workspace_root=_make_g2_repo(tmp_path, "repo_w1_c7"))
    env_echo = router.build_meta_prompt_envelope("implementa scripts/x.py", gate_mode="ECHO")
    assert (env_echo["fsm_state"], env_echo["gate_mode"], env_echo["bypassed"]) == ("AWAIT_CONFIRM", "ECHO", False)

    issued: list[str] = []
    monkeypatch.setattr(pil._aq_mod(), "maybe_issue_host_session_grant", lambda _r, _c, s, **_kw: issued.append(s))
    st: Dict[str, Any] = {"l0_pending_confirm_sha": "a" * 64}
    pil._handle_verified_l0_gate({"fsm_state": "BYPASSED", "gate_mode": "CONFIRM"}, str(tmp_path), "cid_c7", "a" * 64, st)
    assert st["l0_pending_confirm_sha"] == "" and issued == []
    pil._handle_verified_l0_gate({"fsm_state": "CONFIRMED", "gate_mode": "ECHO"}, str(tmp_path), "cid_c7", "a" * 64, st)
    assert st["l0_pending_confirm_sha"] == "" and issued == []
    pil._apply_confirm_gate_grant({"fsm_state": "BYPASSED", "gate_mode": "CONFIRM"}, str(tmp_path), "cid_c7", "a" * 64, st)
    pil._apply_confirm_gate_grant({"fsm_state": "AWAIT_CONFIRM", "gate_mode": "ECHO"}, str(tmp_path), "cid_c7", "a" * 64, st)
    assert issued == []

    hooks_d = tmp_path / "w1_a6_hooks" / "nk_hooks"
    hooks_d.mkdir(parents=True)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_d))
    assert sec._MAX_STOP_RETRIES == 1
    args = SimpleNamespace(project_root=str(tmp_path), shadow=False, enforce_stop=True, native_contract=True, event="Stop")
    sec._handle_stop_evidence_cli(args, "cid_a6", {"content": "100% PASSED"}, False)
    r1 = json.loads(capsys.readouterr().out)
    sec._handle_stop_evidence_cli(args, "cid_a6", {"content": "100% PASSED"}, False)
    r2 = json.loads(capsys.readouterr().out)
    assert (r1["decision"], r2["decision"], "[UNVERIFIED_CLAIM_STOP_CAP_REACHED]" in r2["reason"], not (hooks_d / "stop_retry_cid_a6.json").exists()) == ("continue", "allow", True, True)

    assert itc.select_execution_regime("full-stack parallelo")["recommended_regime"] == "R3"
    assert itc.select_execution_regime("teamwork")["recommended_regime"] == "R4"


def test_g2_w1_d4_confidentiality_and_d11_a4_sinks(tmp_path: Path) -> None:
    """[W1][D4][D11-A4] Verifica RO deny D4 e sink AST/CLI D11 A4."""
    from _internal.nk_hook_gate import ast_inline_guard as aig, shell_parser as sap, shell_write_detector as swd, target_classifier as tc, turbo_policy_guard as tpp, write_gate as wg

    repo = _make_g2_repo(tmp_path, "repo_w1_d4")
    d4_targets = (".env", ".ssh/id_rsa", "governance_lock.json", "nk_tracking/commit_train/")
    for rel_t in d4_targets:
        assert tpp.check_readonly_tool_confidentiality("read_file", {"Path": rel_t}, repo)["reason_code"] == "EX06_READ_DENIED", rel_t
        assert wg.evaluate_pre_tool_use({"tool_name": "read_file", "tool_input": {"Path": rel_t}}, project_root=repo)["decision"] == "deny", rel_t
    assert tpp.check_readonly_tool_confidentiality("read_file", {"Path": "scripts/pkg/a.py"}, repo) is None
    assert wg.evaluate_pre_tool_use({"tool_name": "read_file", "tool_input": {"Path": "scripts/pkg/a.py"}}, project_root=repo)["decision"] == "allow"

    d11_sources = (
        "import _internal",
        "import scripts",
        "import nk_custom",
        "import linecache\nlinecache.getline('a.py', 1)",
        "import tokenize\ntokenize.open('a.py')",
        "import fileinput\nfileinput.input('a.py')",
        "import pkgutil\npkgutil.get_data('m', 'a.py')",
        "import mmap\nmmap.mmap(-1, 16)",
        "attr = 'open'\ngetattr(obj, attr)",
    )
    for src in d11_sources:
        assert (aig.inspect_python_source_mutations(src, repo) or {}).get("decision") == "deny", src

    assert swd._has_inline_governance_env_tampering("setx FOO bar") is True
    assert tc._classify_protected_target("", "setx FOO bar", repo)["decision"] == "deny"
    assert sap._is_python_m_targeting_protected(["python", "-m", "http.server"], 0, repo) is True
    assert sap._is_python_m_targeting_protected(["python", "-m", "json.tool"], 0, repo) is False
    assert tc._classify_protected_target("", "python -m http.server 8000", repo)["decision"] == "deny"


def test_g2_w1_ro_deep_branches(tmp_path: Path) -> None:
    """[W1] Copre deep RO check e _verify_session_governance_lock di cli_dispatch."""
    from _internal.nk_hook_gate import cli_dispatch as cd

    repo = _make_g2_repo(tmp_path, "repo_w1_cov")
    ext_f = tmp_path / "outside.txt"
    ext_f.write_text("ok", encoding="utf-8")
    ep, ex = cd._ro_env_prefixes(), cd._ro_exact_dirs()
    assert cd._ro_subpath_hits_nk_hub((str(repo) + "/sub/nk_hub/f").replace("\\", "/").lower(), str(repo)) is True
    assert cd._ro_outside_root(str(ext_f).replace("\\", "/").lower(), str(repo)) is True
    assert cd._ro_val_needs_deep(["scripts/a.py", str(ext_f)], ep, ex, str(repo)) is True
    assert cd._ro_query_needs_deep({"Query": "~/.env secret"}, ep, ex, str(repo)) is True
    assert cd._ro_query_needs_deep({"query": "safe term"}, ep, ex, str(repo)) is False

    args = SimpleNamespace(project_root=str(repo), native_contract=True, shadow=False, target="", command="", content="")
    allow_resp = json.loads(cd._fast_readonly_write_gate_resp(args, {"tool_name": "read_file", "tool_input": {"path": "scripts/a.py"}}, "") or "{}")
    deny_resp = json.loads(cd._fast_readonly_write_gate_resp(args, {"tool_name": "read_file", "tool_input": {"path": ".env"}}, "") or "{}")
    assert allow_resp.get("decision") == "allow"
    assert deny_resp.get("decision") == "deny"
    assert cd._verify_session_governance_lock(repo) == (True, None)


def test_g2_w1_ast_symtab_and_stdin_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W1] Copre ast_inline_guard RO/symtab e stdin safe branches di pre_invocation_state."""
    import io
    from _internal.nk_hook_gate import ast_inline_guard as aig, pre_invocation_state as pis

    repo = _make_g2_repo(tmp_path, "repo_w1_stdin")
    for mode, exp in (("w", True), ("r+", False), (None, False)):
        assert aig._is_write_only_open_mode(mode) is exp
    assert (aig.inspect_python_source_mutations("from pathlib import Path\np = Path('nk_tracking/governance_lock.json')\nop = p.open\nop()", repo) or {}).get("decision") == "deny"
    assert aig._is_allowed_dynamic_ro_expr(ast.parse("open(p)").body[0].value, repo, {}, None) is False  # type: ignore[arg-type]

    monkeypatch.setattr(sys, "stdin", None)
    assert pis._can_read_stdin_stream() is False
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    assert pis._can_read_stdin_stream() is False
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False, fileno=lambda: (_ for _ in ()).throw(OSError("no fd"))))
    assert pis._can_read_stdin_stream() is True
    monkeypatch.setattr(sys, "stdin", io.StringIO("{\"x\":1}"))
    assert pis._read_stdin_safe() == "{\"x\":1}"


def test_g2_w1_inline_fast_ro_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W1] Copre inline fast-ro (--ro-only) di nk_hook_gate."""
    import io

    hg = load_nk_script_module("nk_hook_gate")
    repo = _make_g2_repo(tmp_path, "repo_w1_inline")
    (repo / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
    for ek in ("HOME", "USERPROFILE", "LOCALAPPDATA", "TEMP", "TMP", "NK_CONVERSATION_ID", "NK_HOOK_DEBUG", *hg._FAST_EX06_ENV):
        monkeypatch.delenv(ek, raising=False)
    monkeypatch.setattr(hg, "_FAST_D4_MARKERS", tuple(m for m in hg._FAST_D4_MARKERS if m != "appdata"))

    assert hg._inline_hits_d4(".env") is True
    assert hg._inline_hits_d4("sub/nk_hub/x", check_nk_hub=True) is True
    assert hg._inline_hits_d4("scripts/a.py") is False
    ws = hg._inline_safe_ws(str(repo), {})
    assert ws is not None
    for cand, exp in (("scripts/a.py", True), (".env", False), ("../out.py", False), ("a\x00b", False)):
        assert hg._inline_safe_ro_path(cand, ws[0], ws[1]) is exp

    toks = ["write-gate", "--event", "PreToolUse", "--native-contract", "--project-root", str(repo), "--ro-only"]
    assert hg._parse_flag_value(toks, {"--event": "event", "--project-root": "project_root"}) == (True, "PreToolUse", str(repo))
    assert hg._parse_flag_value(["write-gate", "--shadow"], {"--event": "event"}) is None
    assert hg._has_unsafe_inline_ro_fields({"CommandLine": "x"}) is True
    assert hg._has_unsafe_inline_ro_fields({"path": "scripts/a.py"}) is False

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": "read_file", "tool_input": {"path": "scripts/a.py"}})))
    assert hg._try_inline_ro_only(toks) == 0
    assert json.loads(capsys.readouterr().out) == {"decision": "allow"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": "read_file", "tool_input": {"path": ".env"}})))
    assert hg._try_inline_ro_only(toks) is None
    assert ".env" in sys.stdin.read()


def test_g2_w1_inline_preinv_idle_helpers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W1] Copre pre-invocation idle fast-exit inline di nk_hook_gate."""
    import io

    hg = load_nk_script_module("nk_hook_gate")
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    assert hg._parse_preinv_idle_flags(["pre-invocation", "--conversation-id", "cid_1", "--event=PreInvocation"]) == ("cid_1", None, "PreInvocation")
    assert hg._is_valid_inline_cid("cid_1") is True
    assert hg._is_valid_inline_cid("../bad") is False
    assert hg._parse_inline_json_dict("{}") == {}
    assert hg._parse_inline_json_dict("{bad") is None
    assert hg._should_idle_exit_preinv("{}", None, None, "PreInvocation") is True
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    assert hg._try_inline_entrypoint(["pre-invocation", "--event", "PreInvocation"]) == 0
    assert capsys.readouterr().out.strip() == "{}"


def test_g2_w1_stop_retry_and_cli_sensitive_mutants(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W1] Copre _emit_stop_warn_or_retry e _low_path_hits_sensitive."""
    from _internal.nk_hook_gate import cli_dispatch as cd, stop_evidence as sec

    rf = tmp_path / "retry.json"
    sh_calls: list[str] = []
    args1 = SimpleNamespace(shadow=False, enforce_stop=True, native_contract=False, event="Stop")
    rc1 = sec._emit_stop_warn_or_retry(args1, rf, "h1", "warn", lambda _p: {}, lambda *_a: None, lambda _p: False, lambda *_a: None, "cid1")
    out1 = json.loads(capsys.readouterr().out)
    assert (rc1, out1["decision"], "ephemeralMessage" in out1) == (0, "continue", True)

    args2 = SimpleNamespace(shadow=True, enforce_stop=True, native_contract=True, event="Stop")
    rc2 = sec._emit_stop_warn_or_retry(args2, rf, "h1", "warn", lambda _p: {}, lambda *_a: None, lambda _p: False, lambda *_a: sh_calls.append("s"), "cid1")
    out2 = json.loads(capsys.readouterr().out)
    assert (rc2, len(sh_calls), out2["decision"]) == (0, 1, "allow")

    args3 = SimpleNamespace(shadow=False, enforce_stop=False, native_contract=True, event="Stop")
    rc3 = sec._emit_stop_warn_or_retry(args3, rf, "h1", "warn", lambda _p: {}, lambda *_a: None, lambda _p: False, lambda *_a: None, "cid1")
    out3 = json.loads(capsys.readouterr().out)
    assert (rc3, out3["decision"]) == (0, "allow")

    assert cd._low_path_hits_sensitive("c:/envroot", ("c:/envroot",), ()) is True
    assert cd._low_path_hits_sensitive("c:/envroot/sub", ("c:/envroot",), ()) is True
    assert cd._low_path_hits_sensitive("c:/exactdir", (), ("c:/exactdir",)) is True
    assert cd._low_path_hits_sensitive("scripts/safe.py", ("c:/envroot",), ("c:/exactdir",)) is False


def _restore_nkc_sys_modules(saved: Dict[str, Any]) -> None:
    for mod_k in [k for k in list(sys.modules) if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")]:
        sys.modules.pop(mod_k, None)
    sys.modules.update(saved)


def test_g2_w1_hook_gate_legacy_boot_and_inline_io(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W1] Copre _legacy_facade_boot, _evict_prod_nkc_mod, _inline_is_reparse e _inline_read_stdin_raw di nk_hook_gate."""
    import io
    import _internal as int_pkg
    import _internal.nk_common as nkc_pkg
    import _internal.nk_common as fb

    hg = load_nk_script_module("nk_hook_gate")
    assert hg._inline_is_reparse(str(tmp_path / "nonexistent_f")) is False
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b'{"a":1}')))
    assert hg._inline_read_stdin_raw() == '{"a":1}'

    stg_s, prod_s = tmp_path / "stg" / "scripts", tmp_path / "prod" / "scripts"
    nkc_d = stg_s / "_internal" / "nk_common"
    nkc_d.mkdir(parents=True)
    prod_s.mkdir(parents=True)
    saved_nkc = {k: sys.modules[k] for k in list(sys.modules) if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")}
    try:
        hg._evict_prod_nkc_mod(str(nkc_d))
        assert "_internal.nk_common" in sys.modules
        monkeypatch.setattr(int_pkg, "__path__", list(int_pkg.__path__))
        monkeypatch.setattr(nkc_pkg, "__path__", list(nkc_pkg.__path__))
        monkeypatch.setattr(hg, "_SCRIPT_DIR", str(stg_s))
        monkeypatch.setattr(hg, "_PROD_SCRIPTS_DIR", str(prod_s))
        monkeypatch.setattr(fb, "init_nk_facade", lambda *_a, **_k: "")
        hg._legacy_facade_boot()
        assert os.path.normcase(int_pkg.__path__[0]) == os.path.normcase(str(stg_s / "_internal"))
        (nkc_d / "__init__.py").write_text("", encoding="utf-8")
        sys.modules["_internal.nk_common"] = SimpleNamespace(__file__=str(nkc_d / "__init__.py"))
        hg._evict_prod_nkc_mod(str(nkc_d))
        assert "_internal.nk_common" in sys.modules
        sys.modules["_internal.nk_common"] = saved_nkc["_internal.nk_common"]
        hg._evict_prod_nkc_mod(str(nkc_d))
        assert "_internal.nk_common" not in sys.modules
        hg._evict_prod_nkc_mod(str(nkc_d))
    finally:
        _restore_nkc_sys_modules(saved_nkc)


def test_g2_w1_preinv_fallback_persist_and_cache_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W1] Copre _safe_persist_state, _warm_thresholds_disk_cache e _evaluate_fallback_no_transcript."""
    from _internal.nk_hook_gate import pre_invocation as pi

    persisted: list[dict[str, Any]] = []
    monkeypatch.setattr(pi, "_persist_state_or_warn", lambda _p, st: persisted.append(dict(st)))
    monkeypatch.setattr(pi, "is_fastguard_mutex_acquired", lambda: False)
    pi._safe_persist_state("x.json", {"k": 1}, None)
    assert persisted == []
    monkeypatch.setattr(pi, "is_fastguard_mutex_acquired", lambda: True)
    pi._safe_persist_state("x.json", {"k": 1}, None)
    assert len(persisted) == 1

    monkeypatch.setitem(pi._ACS_PARSED_JSON_CACHE, "w1_hit", (100, 20, {"a": 1}))
    assert pi._warm_thresholds_disk_cache(None, "w1_hit", (100, 20)) is True

    persisted.clear()
    monkeypatch.setattr(pi, "_load_state", lambda _p: {})
    monkeypatch.setattr(pi, "_hydrate_extra_state", lambda *_a: None)
    monkeypatch.setattr(pi, "_load_cfg_for_payload", lambda *_a: {"epoch_baseline_tokens": 1, "fallback_steps": {"z1": 10, "z2": 20, "z3": 30}})
    pi._evaluate_fallback_no_transcript([str(tmp_path)], "cid_fb_w1", "PreInvocation", True)
    capsys.readouterr()
    assert persisted[-1]["epoch_baseline_tokens"] == 1
    assert persisted[-1]["fallback_steps"] == 1


def test_g2_w1_preinv_state_z2_and_compaction_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W1] Copre register_facade_module, maybe_pause_queue_for_compact e _apply_backscan_compaction."""
    from _internal.nk_hook_gate import pre_invocation as pic, pre_invocation_anchors as pz2, pre_invocation_state as pis

    monkeypatch.setattr(pis, "_FACADE_MOD_NAMES", [])
    monkeypatch.setattr(pis, "_FACADE_MOD_REFS", [])
    pis.register_facade_module("")
    assert pis._FACADE_MOD_NAMES == []
    monkeypatch.setitem(sys.modules, "nk_fake_fac_w1", SimpleNamespace(X=1))
    pis.register_facade_module("nk_fake_fac_w1")
    pis.register_facade_module("nk_fake_fac_w1")
    assert pis._FACADE_MOD_NAMES == ["nk_fake_fac_w1"]
    assert len(pis._FACADE_MOD_REFS) == 1

    assert pz2.maybe_pause_queue_for_compact([], "cid") is False
    paused: list[str] = []
    monkeypatch.setattr(pz2, "_q_mod", lambda: SimpleNamespace(load_queue_state=lambda *_a: {"status": "IDLE"}, pause_queue_compact=lambda *_a, **_k: paused.append("p")))
    assert pz2.maybe_pause_queue_for_compact([str(tmp_path)], "cid_ok") is False
    assert paused == []

    st1 = {"compaction_epoch": 2, "checkpoint_byte_offset": 0}
    pic._apply_backscan_compaction(st1, 50, 100, 10, False)
    assert st1["compaction_epoch"] == 3
    st2 = {"compaction_epoch": 1, "checkpoint_byte_offset": 20, "epoch_baseline_tokens": 0}
    pic._apply_backscan_compaction(st2, 10, 100, 1, False)
    assert st2["epoch_baseline_tokens"] == 1


def test_g2_w1_ast_sinks_alias_swd_and_envelope_mutants(tmp_path: Path) -> None:
    """[W1] Copre ast_alias_guard, ast_inline_guard, shell_write_detector e envelope_builder."""
    from _internal.nk_hook_gate import ast_alias_guard as aag, ast_alias_guard as asg, ast_inline_guard as aig, shell_write_detector as swd

    assert (asg.check_dunder_escape_attr(ast.parse("x.__subclasses__").body[0].value) or {}).get("decision") == "deny"
    assert (asg._check_reflective_getattr_sink(ast.parse("getattr(o, 'eval')").body[0].value, "getattr") or {}).get("decision") == "deny"
    assert asg._check_reflective_getattr_sink(ast.parse("foo(o, 'eval')").body[0].value, "foo") is None
    assert aag._is_gov_key_str("NK_MODEL_PROFILE") is False
    assert aag._is_gov_key_str(next(iter(aag._GOV_ENV_HINT_EXACT))) is True
    assert aag._is_gov_key_str(aag._GOV_ENV_HINT_PREFIXES[0] + "x") is True
    assert (aig._is_write_only_open_mode("w+"), aig._is_write_only_open_mode("r")) == (False, False)
    assert (swd._has_inline_governance_env_tampering(""), swd._has_inline_governance_env_tampering("echo ok")) == (False, False)

    vsr = load_nk_script_module("vibe_sprint_router")
    env_off = vsr.VibeSprintRouter(workspace_root=_make_g2_repo(tmp_path, "repo_w1_env")).build_meta_prompt_envelope("implementa scripts/x.py", gate_enabled=False, gate_mode="CONFIRM")
    assert env_off["bypassed"] is True
    assert env_off["fsm_state"] == "BYPASSED"


def test_g2_w1_z2_running_and_spawn_mode_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W1] Copre pause RUNNING e branch turn_val==0 vs >0 in pre_invocation_anchors."""
    from _internal.nk_hook_gate import pre_invocation_anchors as pz2

    paused: list[str] = []
    monkeypatch.setattr(pz2, "_q_mod", lambda: SimpleNamespace(load_queue_state=lambda *_a: {"status": "RUNNING"}, pause_queue_compact=lambda *_a, **_k: paused.append("p")))
    assert pz2.maybe_pause_queue_for_compact([str(tmp_path)], "cid_run") is True
    assert paused == ["p"]

    cmds: list[list[str]] = []
    monkeypatch.setattr(pz2, "_resolve_handoff_script", lambda: str(tmp_path / "handoff.py"))
    monkeypatch.setattr(pz2, "_is_batch_mutex_busy", lambda _r: False)
    monkeypatch.setattr(pz2, "_has_active_wal", lambda _r: False)
    monkeypatch.setattr(pz2.subprocess, "Popen", lambda cmd, **_kw: cmds.append(list(cmd)))
    monkeypatch.setattr(pz2, "_read_anchor_meta", lambda *_a, **_k: ("M1", 0))
    pz2._maybe_spawn_z2([str(tmp_path)], str(tmp_path / "tp.jsonl"), "cid1", {}, {}, cooldown_s=0.0)
    monkeypatch.setattr(pz2, "_read_anchor_meta", lambda *_a, **_k: ("M1", 2))
    pz2._maybe_spawn_z2([str(tmp_path)], str(tmp_path / "tp.jsonl"), "cid1", {}, {}, cooldown_s=0.0)
    assert "--compact-checkpoint" in cmds[0]
    assert "--auto-checkpoint" in cmds[1] and "--turn" in cmds[1]
    monkeypatch.setattr(pz2, "_q_mod", lambda: SimpleNamespace(load_queue_state=lambda *_a: {"status": "PAUSED_COMPACT"}, resume_queue_compact=lambda *_a, **_k: paused.append("r")))
    assert pz2.maybe_resume_queue_and_lanes_on_compact([str(tmp_path)], "cid_run", "procedi", epoch_advanced=False, is_z3_active=True) is False
    assert paused == ["p"]


def test_g2_w1_pregate_env_and_d4_holdout_mutants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W1] Copre _pregate_hits_env_prefix, _is_d4_holdout_filename e _is_holdout_cand_parts."""
    from _internal.nk_hook_gate import pregate_fast as pf, turbo_policy_guard as tpp

    for ek in ("HOME", "USERPROFILE", "LOCALAPPDATA", "TMP"):
        monkeypatch.delenv(ek, raising=False)
    monkeypatch.setenv("TEMP", str(tmp_path))
    tp_low = os.path.realpath(str(tmp_path)).replace("\\", "/").lower().rstrip("/")
    monkeypatch.setattr(pf, "_active_sensitive_markers", lambda: ())

    assert pf._pregate_hits_env_prefix(tp_low) is True
    assert pf._pregate_hits_env_prefix(tp_low + "/x") is True
    assert pf._pregate_hits_env_prefix("z:/unrelated/safe.py") is False
    assert pf._pregate_has_sensitive_text(tp_low) is True
    assert pf._pregate_has_sensitive_text("scripts/safe.py") is False

    assert tpp._is_d4_holdout_filename(".env") is True
    assert tpp._is_d4_holdout_filename(".env.prod") is True
    assert tpp._is_d4_holdout_filename("cert.pem") is True
    assert tpp._is_d4_holdout_filename("safe.py") is False
    assert tpp._is_holdout_cand_parts(Path("x/tests/holdout/a.py"), ["x", "tests", "holdout", "a.py"]) is True
    assert tpp._is_holdout_cand_parts(Path("x/tests/unit/a.py"), ["x", "tests", "unit", "a.py"]) is False


def test_g2_w2d2_mut_constants_teamwork_subpath() -> None:
    """[W2D2] Uccide mutanti sopravvissuti in constants.py (is_safe_teamwork_run_id, _is_teamwork_subpath_allowed)."""
    from _internal.nk_hook_gate import constants as hg_c

    assert [hg_c.is_safe_teamwork_run_id(v) for v in ("", ".", "..", "a..b", "bad/id", "run_1-A.ok")] == [False, False, False, False, False, True]
    ok_path = Path("/home/u/.gemini/antigravity/scratch/teamwork/run_1")
    assert [
        hg_c._is_teamwork_subpath_allowed(["antigravity", "scratch", "teamwork", "run_1"], False, ok_path),
        hg_c._is_teamwork_subpath_allowed(["antigravity", "scratch", "teamwork"], True, Path("/home/u/.gemini/antigravity/scratch/teamwork")),
        hg_c._is_teamwork_subpath_allowed(["antigravity", "scratch", "teamwork", "run_1"], True, ok_path),
        hg_c._is_teamwork_subpath_allowed(["antigravity", "scratch", "teamwork", "run_1", ".."], True, ok_path),
    ] == [False, False, True, False]


def test_g2_w2d2_mut_core_env_dquote_step() -> None:
    """[W2D2] Uccide mutanti sopravvissuti in __init__.py (_is_escaped_dquote_at, _step_single_q_dquote)."""
    import _internal.nk_hook_gate as ce

    assert ce._is_escaped_dquote_at('\\"', 0, 2) is True
    assert ce._is_escaped_dquote_at('\\"', 0, 1) is False
    assert ce._is_escaped_dquote_at('a"', 0, 2) is False
    assert ce._is_escaped_dquote_at("\\a", 0, 2) is False
    assert ce._step_single_q_dquote("a'", 1, 2) == (2, False)
    assert ce._step_single_q_dquote("''", 0, 2) == (2, True)
    assert ce._step_single_q_dquote("ab", 0, 2) == (1, True)


def test_g2_w2d2_mut_integrity_hooks_scan_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D2] Uccide mutanti sopravvissuti in integrity_and_fasttrack.py."""
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf

    repo = _make_min_repo(tmp_path, "repo_iaf_mut")
    h_empty = iaf.resolve_hooks_config_sha256(repo)
    hk_f = repo / ".agents" / "hooks.json"
    hk_f.parent.mkdir(parents=True, exist_ok=True)
    hk_f.write_text('{"PreToolUse": []}', encoding="utf-8")
    assert iaf.resolve_hooks_config_sha256(repo) != h_empty

    scan_d = tmp_path / "scan_iaf"
    (scan_d / "sub").mkdir(parents=True)
    (scan_d / "__pycache__").mkdir()
    (scan_d / "a.txt").write_bytes(b"12345")
    (scan_d / "b.txt").write_bytes(b"123")
    (scan_d / "x.pyc").write_bytes(b"1234567890")
    (scan_d / "__pycache__" / "c.pyc").write_bytes(b"12345678901234567890")
    stack: List[str] = []
    cnt, max_mt, tot = iaf._scan_dir_entries(str(scan_d), stack)
    assert (cnt, tot, stack, max_mt >= 0) == (2, 8, [str(scan_d / "sub")], True)

    live_state = ("o", "h", {"scripts": [1, 2, 3]}, 5, "hash5")
    cached_ok = {"cached_at": 95.0, "oracle_lock_sha256": "o", "hooks_json_sha256": "h", "commit_train_seq": 5, "commit_train_head_hash": "hash5", "dir_mtimes": {"scripts": [1, 2, 3]}}
    assert iaf._cached_snapshot_matches(cached_ok, live_state, 10.0, 100.0) is True
    assert iaf._cached_snapshot_matches(cached_ok, live_state, 10.0, 80.0) is False
    assert iaf._hooks_touched_in_range([{"seq": 2, "committed_files": [".agents/hooks.json"]}], 1, 2) is True
    assert iaf._hooks_touched_in_range([{"seq": 2, "committed_files": ["scripts/a.py"]}], 1, 2) is False

    monkeypatch.setattr(iaf, "_is_path_reparse_point", lambda _p: True)
    assert iaf.resolve_hooks_config_sha256(repo) == h_empty


def test_g2_w2d2_mut_mcp_classifier_depth() -> None:
    """[W2D2] Uccide mutanti sopravvissuti in orchestration_gate/orch_tree_state (_extract_mcp_candidate_paths)."""
    from _internal.nk_hook_gate import orchestration_gate as mc

    assert mc._extract_mcp_candidate_paths("scripts/a.py", "path", depth=10) == ["scripts/a.py"]
    assert mc._extract_mcp_candidate_paths("scripts/a.py", "path", depth=11) == []
    assert mc._extract_mcp_candidate_paths({"path": "scripts/a.py"}, "", depth=9) == ["scripts/a.py"]
    assert mc._extract_mcp_candidate_paths({"path": "scripts/a.py"}, "", depth=10) == []


def test_g2_w2d2_mut_path_safety_temp_marker() -> None:
    """[W2D2] Uccide mutanti sopravvissuti in path_safety.py (_is_safe_temp_marker_path)."""
    from _internal.nk_hook_gate import path_safety as ps

    assert ps._is_safe_temp_marker_path("") is False
    assert ps._is_safe_temp_marker_path("/tmp/a..b") is False
    assert ps._is_safe_temp_marker_path("/tmp/file.wal") is False
    assert ps._is_safe_temp_marker_path("/tmp/ok.txt") is True
    assert ps._is_safe_temp_marker_path("c:/u/appdata/local/temp/ok.txt") is True
    assert ps._is_safe_temp_marker_path("scripts/appdata/local/temp/ok.txt") is False


def test_g2_w2d2_mut_pre_invocation_l0_z2_attr(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D2] Uccide mutanti sopravvissuti in pre_invocation_l0.py (_z2_attr)."""
    from _internal.nk_hook_gate import pre_invocation_anchors as _pa, pre_invocation_l0 as pil

    assert hasattr(_pa, "_read_tail_bytes")
    monkeypatch.setitem(sys.modules, "_internal.nk_hook_gate.pre_invocation_anchors", SimpleNamespace(probe_attr="live_val"))
    assert pil._z2_attr("probe_attr", "fb_val") == "live_val"
    monkeypatch.delitem(sys.modules, "_internal.nk_hook_gate.pre_invocation_anchors", raising=False)
    assert pil._z2_attr("probe_attr", "fb_val") == "fb_val"


def test_g2_w2d2_mut_pregate_fast_cli_args() -> None:
    """[W2D2] Uccide mutanti sopravvissuti in pregate_fast.py (_parse_hook_cli_args)."""
    from _internal.nk_hook_gate import pregate_fast as pf

    res = pf._parse_hook_cli_args(["write-gate", "--event", "PreToolUse", "--shadow"])
    res_eq = pf._parse_hook_cli_args(["stop-evidence", "--event=Stop"])
    assert (isinstance(res, pf._HookCliArgs), res.subcommand, res.event, res.shadow) == (True, "write-gate", "PreToolUse", True)
    assert (isinstance(res_eq, pf._HookCliArgs), res_eq.subcommand, res_eq.event) == (True, "stop-evidence", "Stop")
    with pytest.raises(SystemExit):
        pf._parse_hook_cli_args(["--event", "-h"])
    with pytest.raises(SystemExit):
        pf._parse_hook_cli_args(["--event", "--help"])
    with pytest.raises(SystemExit):
        pf._parse_hook_cli_args(["--event"])
    with pytest.raises(SystemExit):
        pf._parse_hook_cli_args(["write-gate", "probe"])


def test_g2_w2d2_mut_shell_redaction_symtab_env() -> None:
    """[W2D2] Uccide mutanti sopravvissuti in shell_redaction.py."""
    from _internal.nk_hook_gate import shell_redaction as sr

    sym1 = sr.build_ast_symtab(ast.parse("a, b = ('x',)\nc, d = ('p', 'q')\ne, f = z\n"))
    assert ("a" in sym1, "b" in sym1, sr.resolve_ast_literals(ast.Name("d"), sym1), len(sym1["e"]), len(sym1["f"])) == (True, True, ["q"], 1, 1)

    sym2: Dict[str, List[ast.AST]] = {}
    sr._bind_for_target(ast.parse("x = 1").body[0], sym2)
    assert sym2 == {}
    sr._bind_for_target(ast.parse("for k in ('u', 'v'): pass").body[0], sym2)
    assert ("k" in sym2, len(sym2["k"])) == (True, 2)

    sym3 = sr.build_ast_symtab(ast.parse("uninit: str\ninit: str = 'ok'\n"))
    assert ("uninit" not in sym3, sr.resolve_ast_literals(ast.Name("init"), sym3)) == (True, ["ok"])
    assert sr.resolve_ast_literals(ast.Constant("ok"), {}, depth=5) == ["ok"]
    assert sr.resolve_ast_literals(ast.Constant("ok"), {}, depth=6) == []
    assert sr._is_os_environ_attr(ast.parse("os.environ").body[0].value) is True
    assert sr._is_os_environ_attr(ast.parse("os.path").body[0].value) is False


def test_g2_w2d2_mut_shell_tokenize_here_string() -> None:
    """[W2D2] Uccide mutanti sopravvissuti in shell_tokenize.py (_match_here_string_open, _find_here_string_close)."""
    from _internal.nk_hook_gate import shell_tokenize as st

    assert st._match_here_string_open("@'\nbody\n'@", 0) == (3, "'")
    assert st._match_here_string_open('@"\r\nbody\r\n"@', 0) == (4, '"')
    assert st._match_here_string_open("@", 0) is None
    assert st._match_here_string_open("@x\n", 0) is None
    assert st._match_here_string_open("echo", 5) is None
    assert st._find_here_string_close("'@\n", 0, "'") == -1
    assert st._find_here_string_close("\n'@\n", 1, "'") == 3
    assert st._find_here_string_close("body\n'@; echo ok", 0, "'") == 7


def test_g2_w2d2_mut_stop_evidence_vint_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D2] Uccide mutanti sopravvissuti in stop_evidence.py (_stop_vint, _stop_scan_lines_for_metrics)."""
    from _internal.nk_hook_gate import stop_evidence as se

    assert se._stop_vint(0) == 0
    assert se._stop_vint(-1) is None
    assert se._stop_vint(True) is None
    monkeypatch.setattr(se, "_stop_is_verified_compaction", lambda r: bool(r.get("compact")))
    data = b'{"compact": true}\n{"compact": true}\n{"actual_context_tokens": 42}\n'
    assert se._stop_scan_lines_for_metrics(data, 0, 0, 1, False) == (42, 1, 3)
    assert se._stop_scan_lines_for_metrics(b'{"compact": true}\n', 5, 2, 1, True) == (0, 0, 1)


def test_g2_w2d2_mut_stop_evidence_cli_profile_pos_int(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D2] Uccide mutanti sopravvissuti in json_io.py (_sec_attr, _pick_acs_profile_block, _pos_int)."""
    from _internal.nk_hook_gate import json_io as jio_sec, stop_evidence as sec

    assert jio_sec._sec_attr("_MAX_STOP_RETRIES", 99) == sec._MAX_STOP_RETRIES
    cfg = {"autonomous_context_shield": {"z3_tokens": 100}, "profiles": {"carbon": {"autonomous_context_shield": {"z3_tokens": 200}}}}
    monkeypatch.setenv("NK_MODEL_PROFILE", "generation")
    assert jio_sec._pick_acs_profile_block(cfg)["z3_tokens"] == 200
    monkeypatch.setenv("NK_MODEL_PROFILE", "custom")
    assert jio_sec._pick_acs_profile_block(cfg)["z3_tokens"] == 100
    assert jio_sec._pos_int(1, 99) == 1 and jio_sec._pos_int(0, 99) == 99 and jio_sec._pos_int(True, 99) == 99
    monkeypatch.delitem(sys.modules, f"{jio_sec.__package__}.stop_evidence", raising=False)
    assert jio_sec._sec_attr("_MAX_STOP_RETRIES", 99) == 99


def test_g2_w2d2_mut_turbo_policy_guard_quotes_reparse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D2] Uccide mutanti sopravvissuti in turbo_policy_guard.py (_strip_quotes, _has_reparse_in_gemini_path)."""
    from _internal.nk_hook_gate import turbo_policy_guard as tpg

    assert tpg._strip_quotes('""') == ""
    assert tpg._strip_quotes('"abc"') == "abc"
    assert tpg._strip_quotes("'") == "'"
    assert tpg._strip_quotes("'abc\"") == "'abc\""
    assert tpg._strip_quotes("aba") == "aba"

    class _BadPath:
        @property
        def parts(self) -> Tuple[str, ...]:
            raise OSError("boom")

    assert tpg._has_reparse_in_gemini_path(_BadPath()) is True  # type: ignore[arg-type]
    assert tpg._has_reparse_in_gemini_path(tmp_path / "plain" / "a.txt") is False
    gem = tmp_path / ".gemini" / "antigravity" / "x.txt"
    gem.parent.mkdir(parents=True)
    monkeypatch.setattr(tpg, "_is_path_reparse_point", lambda _p: False)
    assert tpg._has_reparse_in_gemini_path(gem) is False


def test_g2_w2d2_mut_turbo_policy_rules_unsafe_delete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D2] Uccide mutanti sopravvissuti in turbo_policy_guard.py (_has_unsafe_delete_raw_target, _is_unsafe_delete_target)."""
    from _internal.nk_hook_gate import turbo_policy_guard as tpg, turbo_policy_guard as tpr

    assert tpr._has_unsafe_delete_raw_target("~", "~") is True
    assert tpr._has_unsafe_delete_raw_target("x", "%TEMP%/a") is True
    assert tpr._has_unsafe_delete_raw_target("a/../b", "a/../b") is True
    assert tpr._has_unsafe_delete_raw_target("safe.txt", str(tmp_path / "safe.txt")) is False
    monkeypatch.setattr(tpg, "_has_reparse_in_gemini_path", lambda _p: True)
    assert tpr._has_unsafe_delete_raw_target("gem.txt", "c:/u/.gemini/x") is True
    monkeypatch.setattr(tpg, "_has_reparse_in_gemini_path", lambda _p: False)
    repo = _make_min_repo(tmp_path, "repo_tpr_del")
    assert tpr._is_unsafe_delete_target("scripts/../.staging/safe.txt", repo) is True
    assert tpr._is_unsafe_delete_target(str(repo / ".staging" / "safe.txt"), repo) is False


def test_g2_w2d2_mut_write_gate_args_roots_tier_a(tmp_path: Path) -> None:
    """[W2D2] Uccide mutanti sopravvissuti in write_gate.py (_first_present_arg, _extract_promote_root_candidates, _is_mcp_promote_tier_a)."""
    from _internal.nk_hook_gate import write_gate as wg

    assert wg._first_present_arg({"a": 0, "b": "x"}, ("b", "a"), "fb") == "x"
    assert wg._first_present_arg({"a": None}, ("a", "b"), "fb") == ""
    assert wg._first_present_arg({"c": 1}, ("a", "b"), "fb") == "fb"
    repo = _make_min_repo(tmp_path, "repo_wg_mut")
    r1 = tmp_path / "r1"
    r1.mkdir()
    assert wg._extract_promote_root_candidates(["--root", str(r1)], repo) == [wg._canonical_path(r1)]
    assert wg._extract_promote_root_candidates([f"--root={r1}"], repo) == [wg._canonical_path(r1)]
    assert wg._extract_promote_root_candidates(["--milestone", "--root", "--root"], repo) == wg._extract_promote_root_candidates([], repo)
    assert wg._is_mcp_promote_tier_a(repo, "missing_lane", None) is False
    doc_f = repo / ".staging" / "lanes" / "doc_lane" / "docs" / "note.md"
    doc_f.parent.mkdir(parents=True)
    doc_f.write_text("# ok\n", encoding="utf-8")
    assert wg._is_mcp_promote_tier_a(repo, "doc_lane", None) is True


def test_g2_w2d2_mut_facade_getattr_and_post_inline_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D2] Uccide mutanti __getattr__ L122/L131 e _run_post_inline_cli L369 su nk_hook_gate."""
    import nk_hook_gate as hg
    from _internal.nk_hook_gate import pregate_fast as pf

    monkeypatch.delattr(hg, "_LAZY_EXPORT_MAP", raising=False)
    monkeypatch.delitem(vars(hg), "_PREGATE_SENSITIVE", raising=False)
    monkeypatch.delattr(hg, "CommandContext", raising=False)
    lazy_map = hg._LAZY_EXPORT_MAP
    assert isinstance(lazy_map, dict) and "_handle_write_gate" in lazy_map
    sens = hg._PREGATE_SENSITIVE
    assert sens is pf._PREGATE_SENSITIVE and "_PREGATE_SENSITIVE" not in vars(hg)
    ctx_cls = hg.CommandContext
    assert ctx_cls is not None and "CommandContext" in vars(hg)
    monkeypatch.setattr(pf, "_try_pregate_ro_allow", lambda _a: 7)
    assert hg._run_post_inline_cli(["probe"]) == 7


@pytest.mark.fast
def test_g2_w2d3_mut_core_cli_and_constants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti __init__.py (_resolve_scripts_dir_str), cli_dispatch (__getattr__) e constants."""
    import _internal.nk_hook_gate as hg_init
    from _internal.nk_hook_gate import cli_dispatch as cd, constants as hg_c

    exp_scripts = os.path.realpath(str(Path(hg_init.__file__).resolve().parents[2]))
    custom_f = tmp_path / "cust" / "scripts" / "sub" / "a.py"
    custom_f.parent.mkdir(parents=True)
    custom_f.write_text("x = 1\n", encoding="utf-8")
    no_scr = tmp_path / "plain_dir" / "a.py"
    no_scr.parent.mkdir(parents=True)
    no_scr.write_text("x = 1\n", encoding="utf-8")

    with monkeypatch.context() as mp:
        mp.delitem(vars(cd), "_handle_stop_evidence_cli", raising=False)
        fn_stop = cd._handle_stop_evidence_cli
    with pytest.raises(AttributeError):
        getattr(cd, "__missing_w2d3_attr__")

    dir_items = dir(hg_c)
    got = (
        hg_init._resolve_scripts_dir_str(),
        hg_init._resolve_scripts_dir_str(str(custom_f)),
        hg_init._resolve_scripts_dir_str(str(no_scr)),
        callable(fn_stop),
        getattr(fn_stop, "__name__", ""),
        isinstance(dir_items, list),
        "_AUTH_SCRIPT_RE" in dir_items,
        hg_c._strip_wrapping_quotes('"'),
        hg_c._strip_wrapping_quotes('"ab"'),
        hg_c._cd_verb_start_and_inline([("&", "&", False), ("cd", "cd", False)], lambda s: s.lower(), {"cd"}),
        hg_c._extract_cd_arg_token("repo", "repo", False, ()),
        hg_c._extract_cd_arg_token("-Path", "-path", False, ()),
    )
    exp = (
        exp_scripts,
        os.path.realpath(str(tmp_path / "cust" / "scripts")),
        os.path.realpath(str(no_scr.parent)),
        True,
        "_handle_stop_evidence_cli",
        True,
        True,
        '"',
        "ab",
        (1, "", True),
        "repo",
        None,
    )
    assert got == exp


@pytest.mark.fast
def test_g2_w2d3_mut_ast_inline_and_lane_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti ast_inline_guard e lane_write_guard."""
    from _internal.nk_common import lane_registry as lr
    from _internal.nk_hook_gate import ast_inline_guard as aig, lane_write_guard as lwg

    repo = _make_min_repo(tmp_path, "repo_aig_w2d3")
    appdata_p = tmp_path / "AppData" / "Local" / "nk_hub" / "state.json"
    safe_p = tmp_path / "other" / "safe.txt"
    env_p = tmp_path / "other" / ".env"
    ext_ok = tmp_path / "ext" / "scratch" / "ok.txt"
    ext_bad = tmp_path / "ext" / "scripts" / "scratch" / "bad.txt"

    seen_aig: List[Path] = []
    seen_lwg: List[Path] = []
    with monkeypatch.context() as mp:
        mp.setattr(aig, "_resolve_target_path", lambda _s, _r: Path("r/.staging/lanes/l1/a.py"))
        mp.setattr(aig, "_is_valid_staging_path", lambda _c, _r: True)
        mp.setattr(lr, "verify_lane_access", lambda rr, _lid, _cid: (seen_aig.append(rr), (False, "denied"))[1])
        den_aig = aig._deny_ast_lits_lane_if_needed(["a.py"], repo, "cid_1")
        mp.setattr(lwg, "verify_lane_access", lambda rr, _lid, _cid: (seen_lwg.append(rr), (True, "ok"))[1])
        ok_lwg = lwg.check_lane_write_authorization(Path("r/.staging/lanes/l1/a.py"), repo, "cid_1")

    assert isinstance(den_aig, dict)
    got = [
        aig._is_blocked_appdata_or_locale(appdata_p, "%LOCALAPPDATA%/nk_hub/state.json"),
        aig._is_blocked_appdata_or_locale(safe_p, str(safe_p)),
        aig._is_blocked_appdata_or_locale(env_p, str(env_p)),
        aig._is_non_staged_target_allowed(ext_ok, "scratch/ok.txt", repo),
        aig._is_non_staged_target_allowed(ext_bad, "scripts/scratch/bad.txt", repo),
        seen_aig,
        den_aig.get("reason_code"),
        seen_lwg,
        ok_lwg,
        lwg._advance_promote_skip_flag("--lane-id", 10),
        lwg._advance_promote_skip_flag(next(iter(lwg._SKIP_2PC_FLAGS)), 10),
        lwg._advance_promote_skip_flag("--lane-id=l1", 10),
        lwg._advance_promote_skip_flag("--other", 10),
    ]
    assert got == [True, False, True, True, False, [Path("r")], "LANE_OWNERSHIP_DENIED", [Path("r")], {}, 12, 12, 11, None]


@pytest.mark.fast
def test_g2_w2d3_mut_integrity_and_preinv_mutex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti integrity_and_fasttrack (_record_hard_deny_event) e pre_invocation_state (_acquire_fastguard_mutex)."""
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf, pre_invocation_state as pis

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

    with monkeypatch.context() as mp:
        mp.setattr(os, "open", lambda *a, **_k: (open_calls.append("x"), -1)[1])
        mp.setattr(iaf, "_get_hooks_temp_dir_str", lambda: "")
        mp.setattr(iaf, "_is_path_reparse_str", lambda _p: False)
        iaf._record_hard_deny_event("cid_e", "write_file", "rsn", "RC", "cmd")
        mp.setattr(iaf, "_get_hooks_temp_dir_str", lambda: str(hk_d))
        mp.setattr(iaf, "_is_path_reparse_str", lambda _p: True)
        iaf._record_hard_deny_event("cid_r", "write_file", "rsn", "RC", "cmd")

    monkeypatch.setattr(iaf, "_get_hooks_temp_dir_str", lambda: str(hk_d))
    monkeypatch.setattr(iaf, "_is_path_reparse_str", lambda _p: False)
    monkeypatch.setattr(iaf.time, "sleep", lambda _s: None)
    iaf._record_hard_deny_event("cid_ok", "write_file", "rsn", "RC", "echo hi")
    iaf._record_hard_deny_event("cid_ok", "", "rsn", "RC", "")
    with monkeypatch.context() as mp:
        mp.setattr(os, "open", _flaky_open)
        iaf._record_hard_deny_event("cid_retry", "write_file", "rsn", "RC", "cmd")

    lines = list(map(json.loads, (hk_d / "hard_denies_cid_ok.jsonl").read_text(encoding="utf-8").splitlines()))
    assert (open_calls, len(attempts), (lines[0]["tool"], lines[0]["command_snippet"]), (lines[1]["tool"], lines[1]["command_snippet"])) == (
        [], 5, ("write_file", "echo hi"), ("run_command", ""),
    )

    ws_mtx = tmp_path / "ws_mtx"
    exp_scr = os.path.join(str(ws_mtx), "scripts")
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(pis, "_fg_attr", lambda k, d=None: {"_SCRIPT_DIR": ""}.get(k, str(ws_mtx)))
    monkeypatch.setattr(pis, "_open_mutex_with_fallback", lambda _fn, _cid: (9876, ""))
    h1 = pis._acquire_fastguard_mutex("cid_mtx1")
    len_after_1 = len(sys.path)
    h2 = pis._acquire_fastguard_mutex("cid_mtx1")
    got_mtx = (h1, h2, exp_scr in sys.path, "" not in sys.path, len(sys.path) == len_after_1)
    monkeypatch.setattr(sys, "platform", "linux")
    h_lin = pis._acquire_fastguard_mutex("cid_mtx2")
    acq_lin = pis.is_fastguard_mutex_acquired()
    pis._release_fastguard_mutex(None)
    assert (got_mtx, h_lin, acq_lin) == ((9876, 9876, True, True, True), None, True)


@pytest.mark.fast
def test_g2_w2d3_mut_orch_tree_and_leaf_nesting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti orch_tree_state (_resolve_orch_ttl_sec) e orchestration_gate (_check_leaf_nesting_gate)."""
    from _internal.nk_hook_gate import orch_tree_state as ots, orchestration_gate as og

    monkeypatch.setenv("NK_ORCH_TREE_TTL_SEC", "12.5")
    ttl_ok = ots._resolve_orch_ttl_sec()
    monkeypatch.setenv("NK_ORCH_TREE_TTL_SEC", "0")
    ttl_zero = ots._resolve_orch_ttl_sec()
    monkeypatch.setenv("NK_ORCH_TREE_TTL_SEC", "-5")
    ttl_neg = ots._resolve_orch_ttl_sec()

    repo = _make_min_repo(tmp_path, "repo_og_w2d3")
    leaf_pl = {"is_subagent": True}
    ots.update_orch_tree_state(repo, active_mode="R4_TEAMWORK", owner_cid="cid_o", teamwork_cid="cid_tw")
    den_swarm = og._check_leaf_nesting_gate("swarm", {}, repo, leaf_pl, "cid_tw")
    den_tw_type = og._check_leaf_nesting_gate("invoke_subagent", {"TypeName": "teamwork"}, repo, leaf_pl, "cid_tw")
    ok_sub = og._check_leaf_nesting_gate("invoke_subagent", {"TypeName": "research"}, repo, leaf_pl, "cid_tw")
    monkeypatch.setattr(og, "_try_bind_teamwork_from_transcript", lambda *_a: True)
    den_other = og._check_leaf_nesting_gate("invoke_subagent", {"TypeName": "research"}, repo, leaf_pl, "cid_other")
    ots.update_orch_tree_state(repo, active_mode="R4_TEAMWORK", owner_cid="cid_o", teamwork_cid="")
    ok_empty = og._check_leaf_nesting_gate("invoke_subagent", {"TypeName": "research"}, repo, leaf_pl, "cid_tw")

    assert (isinstance(den_swarm, dict), isinstance(den_tw_type, dict), isinstance(den_other, dict)) == (True, True, True)
    got = [
        ttl_ok,
        ttl_zero == ots._ORCH_TREE_TTL_SEC,
        ttl_neg == ots._ORCH_TREE_TTL_SEC,
        den_swarm["reason_code"],
        den_tw_type["reason_code"],
        ok_sub,
        den_other["reason_code"],
        ok_empty,
    ]
    assert got == [12.5, True, True, "ORCH_LEAF_NESTING_DENIED", "ORCH_LEAF_NESTING_DENIED", None, "ORCH_LEAF_NESTING_DENIED", None]


@pytest.mark.fast
def test_g2_w2d3_mut_shell_redaction_detector_and_stop(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """[W2D3] Uccide mutanti shell_redaction, shell_write_detector e stop_evidence."""
    from _internal.nk_hook_gate import shell_redaction as sr, shell_write_detector as swd, stop_evidence as se

    sub_chk = list(map(lambda s: sr._is_dq_unsafe_sub(s, 0, s[0]), ("$(x)", "${x}", "<(x)", ">(x)", "$a", "<a", "x(")))
    qf = tmp_path / "qc.json"
    writes: List[Dict[str, Any]] = []
    args_t, args_f = SimpleNamespace(native_contract=True), SimpleNamespace(native_contract=False)
    rc_cap = se._emit_queue_continuation_or_allow(args_t, qf, "q_go", {"max_promotions": 2}, lambda _p: {"waves": 2, "stalls": 0, "progress_sig": ""}, lambda _p, d: writes.append(d), lambda _p: False)
    out_cap = json.loads(capsys.readouterr().out)
    rc_nat = se._emit_queue_continuation_or_allow(args_t, qf, "q_go", {"max_promotions": 5}, lambda _p: {"waves": 2, "stalls": 0, "progress_sig": "x"}, lambda _p, d: writes.append(d), lambda _p: False)
    out_nat = json.loads(capsys.readouterr().out)
    rc_non = se._emit_queue_continuation_or_allow(args_f, qf, "q_go", {"max_promotions": 5}, lambda _p: {"waves": 0, "stalls": 0, "progress_sig": "x"}, lambda _p, d: writes.append(d), lambda _p: False)
    out_non = json.loads(capsys.readouterr().out)

    got = [
        sub_chk,
        sr._step_dq_quote("`x", 0, allow_bt=False, check_sub=True, out=None),
        sr._step_dq_quote("`x", 0, allow_bt=True, check_sub=True, out=None),
        swd._find_shell_payload_idx([("powershell", "powershell", False), ("-ep", "-ep", False), ("bypass", "bypass", False), ("-c", "-c", False), ("dir", "dir", False)], "powershell"),
        swd._find_shell_payload_idx([("cmd", "cmd", False), ("/c", "/c", False), ("dir", "dir", False)], "cmd"),
        swd._find_shell_payload_idx([("cmd", "cmd", False)], "cmd"),
        (rc_cap, out_cap.get("decision")),
        (rc_nat, "ephemeralMessage" not in out_nat, writes[0]["waves"]),
        (rc_non, out_non.get("ephemeralMessage")),
    ]
    assert got == [[True, True, True, True, False, False, False], (0, '"', False), (2, '"', True), 4, 2, None, (0, "allow"), (0, True, 3), (0, "q_go")]


@pytest.mark.fast
def test_g2_w2d3_mut_target_classifier_and_write_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti target_classifier e write_gate (_looks_like_write_path_candidate)."""
    from _internal.nk_hook_gate import target_classifier as tc, write_gate as wg

    with pytest.raises(AttributeError):
        getattr(tc, "__missing_tc_w2d3__")

    repo = _make_min_repo(tmp_path, "repo_tc_w2d3")
    monkeypatch.setenv("TEMP", str(tmp_path))
    h_amp = tc._find_seg_python_script("& python scripts/a.py")
    h_plain = tc._find_seg_python_script("python scripts/a.py")
    assert (h_amp is not None, h_plain is not None) == (True, True)

    got = [
        tc._looks_like_write_path_candidate is wg._looks_like_write_path_candidate,
        h_amp[1:],
        h_plain[1:],
        tc._find_seg_python_script("&"),
        tc._extract_git_c_dir(["-C", "git", "-C", "/tmp/repo"], 1),
        tc._extract_git_c_dir(["git", "status", "-C", "/tmp/repo"], 0),
        tc._extract_git_c_dir(["git", "status"], 0),
        tc._is_safe_temp_git_segment(f'git -C "{tmp_path}" status', repo),
        tc._is_safe_temp_git_segment(f'git -C "{tmp_path}" status > out.txt', repo),
        list(map(wg._looks_like_write_path_candidate, ("", "__staged_safe__", "scripts", "foo.py", "plainword"))),
    ]
    assert got == [True, (2, "scripts/a.py"), (1, "scripts/a.py"), None, "/tmp/repo", "/tmp/repo", "", True, False, [False, False, True, True, False]]


@pytest.mark.fast
def test_g2_w2d3_mut_vsr_word_ipc_stt_and_track(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W2D3] Uccide mutanti vibe_sprint_router (__init__, constants_core, intent_track_classifier)."""
    import _internal.vibe_sprint_router as vsr_pkg
    from _internal.vibe_sprint_router import constants_core as cc, intent_track_classifier as itc

    sent_m, sent_r = object(), object()
    with monkeypatch.context() as mp:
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

    with monkeypatch.context() as mp:
        mp.setattr(cc, "_VOICE_SELF_CORRECTION_SPLIT_RE", SimpleNamespace(search=lambda _t: True, split=lambda t: [t]))
        stt_1 = cc._extract_primary_stt_clause("anzi test")

    got = [
        vsr_pkg._check_word_occurrence("fix", "xfix", 1, 5, False),
        vsr_pkg._check_word_occurrence("fix", "a fix", 2, 5, False),
        (r_none[0] is not None, r_none[1] is not None),
        (r_m[0] is not None, r_m[1] is not None, r_m[1] is not sent_r),
        (r_r[0] is not None, r_r[0] is not sent_m, r_r[1] is not None),
        (r_both == (sent_m, sent_r)),
        cc._extract_primary_stt_clause("fai A, anzi no, spiega B"),
        cc._extract_primary_stt_clause("fai A, o meglio, spiega B"),
        cc._extract_primary_stt_clause("fai A, volevo dire, spiega B"),
        stt_1,
        itc._sanitize_tools_allowed(["read_file", "search_web", "mcp_foo", "send_message"]),
        list(map(itc._detect_gov_ro_audit, ("verifica skill.md", "skill.md", "agent.md", "verifica parser.py", "ciao"))),
    ]
    assert got == [
        (False, 4), (True, 5), (True, True), (True, True, True), (True, True, True), True, "spiega B", "spiega B", "spiega B", "anzi test",
        ["read_file", "send_message"], [(True, True), (True, False), (True, False), (False, False), (False, False)],
    ]


@pytest.mark.fast
def test_g2_w2d3_shell_parser_temp_and_write_gate_idx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[W2D3] Uccide mutanti su _is_abs_temp_dir_path e _allowed_py_script_idx."""
    from _internal.nk_hook_gate import shell_parser as sp, write_gate as wg

    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("TMP", str(tmp_path))
    repo = _make_min_repo(tmp_path, "repo_sp_wg")
    not_temp = str(Path(tmp_path.anchor) / "not_temp_w2d3" / "x.py")
    toks = [("&", "&", False), ("python", "python", False), ("scripts/nk_hook_gate.py", "scripts/nk_hook_gate.py", False)]
    wg_out: List[str] = []
    wg._iter_safe_non_inline_tokens([("echo", "echo", False), ("scripts", "scripts", False)], set(), repo, wg_out.append)
    assert (
        sp._is_abs_temp_dir_path(str(tmp_path / "ok.py")),
        sp._is_abs_temp_dir_path(not_temp),
        wg._allowed_py_script_idx(toks, repo),
        wg._allowed_py_script_idx([], repo),
        wg_out,
    ) == (True, False, 2, None, ["scripts"])


@pytest.mark.fast
def test_g2_w4_mut_kw_points_and_gov_ro_norm() -> None:
    """[W4] Uccide mutanti residui su _compute_kw_points e _normalize_gov_ro_domain."""
    from _internal import vibe_sprint_router as rh
    from _internal.vibe_sprint_router import intent_track_classifier as itc

    assert rh._compute_kw_points("NK-Python-Async-Builder", "skill.md", True) == 3
    assert rh._compute_kw_points("NK-Python-Async-Builder", "skill.md", False) == 1
    assert rh._compute_kw_points("NK-Python-Async-Builder", "foo", True) == 1
    assert rh._compute_kw_points("NK-Python-Async-Builder", "fastapi", True) == 3
    assert rh._compute_kw_points("NK-Python-Async-Builder", "fastapi", False) == 1
    assert (rh._compute_kw_points("X", "abcdefghij", False), rh._compute_kw_points("X", "abcdefghi", False)) == (2, 1)

    dom3 = {"domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL"}
    dom2 = {"domain_id": "DOM-02", "domain_name": "SPEC"}
    dom1 = {"domain_id": "DOM-01", "domain_name": "GOV"}
    assert itc._normalize_gov_ro_domain(False, True, False, "NK-Builder", ["NK-Builder"], "NK-Builder-Agent", dom3)[0] == "NK-Builder"
    assert itc._normalize_gov_ro_domain(True, False, False, "Other", ["Other"], "Other-Agent", dom2)[0] == "Other"
    assert itc._normalize_gov_ro_domain(True, False, False, "Other", ["Other"], "NK-RSI-Auditor", dom2) == (
        "NK-Oracle-Evaluator", ["NK-Oracle-Evaluator", "NK-Python-Async-Builder"], "NK-RSI-Auditor", "DOM-04", "AUDIT_DAST_AND_RCA",
    )
    assert itc._normalize_gov_ro_domain(True, False, False, "NK-Python-Async-Builder", ["NK-Python-Async-Builder"], "Other-Agent", dom1)[0] == "NK-Oracle-Evaluator"
