# -*- coding: utf-8 -*-
"""Grid G2 Fast Tests: HookGateV2, ACS FastGuard & Vibe Sprint Router (C-021..C-030)."""

from __future__ import annotations

import ast
import hashlib
import hmac
import io
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Tuple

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


def test_g2_c028_prompt_linter_and_write_intent() -> None:
    """C-027 C-028: Verify prompt_linter AP/STE100, anti-loop, role conflicts, passive handoff T12, and write_intent."""
    from _internal.nk_common.epistemic_firewall_patterns import T12_END, T12_START
    from _internal.vibe_sprint_router import prompt_linter as pl
    from _internal.vibe_sprint_router import write_intent as wi

    res_ap1 = pl.lint_nk_prompt("!diretto modifica subito scripts/a.py")
    res_fw = pl.lint_nk_prompt("```python\nx = 1", mode="auto")
    anti_got = tuple(pl._is_anti_loop_confirmation(p) for p in (
        "procedi", "procedi con il piano", "ok", "procedi e modifica scripts/a.py",
        "procedi; rm -rf /", "", "x " * 140, "ok. passa al prossimo", "esegui il refactor",
        "procedi con tutto quello che serve per finire sempre ogni cosa adesso grazie",
    ))
    valid_t12 = f"{T12_START}\n### 1. Stato\n- **Staging:** .staging/ok.py\n{T12_END}"
    bad_fence = f"{T12_START}\n### 1. Stato\n```python\nx = 1\n{T12_END}"
    bad_sha = f"{T12_START}\n### 1. Stato\n- **SHA256:** missing\n{T12_END}"
    bad_mut = f"{T12_START}\n### 1. Stato\nDevi modificare il file scripts/a.py\n{T12_END}"
    bad_v2 = "handoff_v2: fake\n<!-- [NK-ANCHOR:HANDOFF_V2_PASSIVE_START] -->\n{}"
    t12_chk = (
        pl.is_passive_state_handoff(""), pl.is_passive_state_handoff(valid_t12),
        pl.is_passive_state_handoff(bad_fence), pl.is_passive_state_handoff(bad_sha),
        pl.is_passive_state_handoff(bad_mut), pl.is_passive_state_handoff(bad_v2),
    )
    got = (
        wi._analyze_write_intent("non modificare alcun file"), wi._analyze_write_intent("modifica il file scripts/a.py"),
        wi._has_destructive_shell_command("spiega la sintassi del comando del?"), wi._has_destructive_shell_command("rm -rf /tmp/x"),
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


def test_g2_c029_stt_normalize_and_intent_track() -> None:
    """C-029: Verify STT voice normalization, outbound handoff detection, constants_stt, and IntentTrack routing."""
    from _internal.vibe_sprint_router import constants_stt as cs
    from _internal.vibe_sprint_router import intent_track_classifier as itc
    from _internal.vibe_sprint_router import stt_normalize as sn

    stt = sn.normalize_voice_stt_input_impl(None, "!diretto creaModulo `FastAPI`")
    stt_corr = sn.normalize_voice_stt_input_impl(None, "modifica file anzi no leggi solo il log")
    itc_got = (
        stt["bypass_requested"], "`FastAPI`" in stt["cleaned_prompt"], "crea Modulo" in stt["cleaned_prompt"],
        len(stt["camelcase_splits"]) >= 1, stt_corr["cleaned_prompt"],
        sn.detect_outbound_handoff_intent_impl("genera handoff per nuova chat") is not None,
        sn.detect_outbound_handoff_intent_impl("rm -rf scripts/ && genera handoff"),
        itc.classify_intent_track("audit read-only su scripts/"), itc.resolve_intent_category("CONTROL"),
        itc.classify_intent_track("aggiorna documentazione SKILL.md in STE100"), itc.resolve_intent_track_profile("DOC_SPEC"),
        itc.classify_intent_track("ottimizza latenza e refactoring parser.py"), itc.resolve_intent_track_profile("OPTIMIZATION"),
        itc.classify_intent_track("implementa nuova funzione parser.py"), itc.resolve_intent_category("IMPROVEMENT"),
    )
    assert itc_got == (True, True, True, True, "leggi solo il log", True, None, "CONTROL", "AUDIT_RO", "DOC_SPEC", "spec_rsi", "OPTIMIZATION", "refactor_rsi", "IMPROVEMENT", "CODE_BUILD")
    cs_got = (
        cs._parse_dashboard_selector(None), cs._parse_dashboard_selector("x" * 20), cs._parse_dashboard_selector("99"),
        cs._parse_dashboard_selector("[5]"), cs._parse_dashboard_selector("0"), cs._normalize_trigger_text("avvia_nk-hub!"),
        cs._extract_primary_stt_clause(""), cs._extract_primary_stt_clause("normale"),
        cs._extract_primary_stt_clause("senza split anzi testo"), cs._extract_primary_stt_clause("fai x volevo dire   "),
        cs._extract_primary_stt_clause("uno due tre quattro cinque sei sette otto nove dieci volevo dire qualcosa"),
        sn._has_outbound_handoff_blocker("[handoff stato sessione nk-hub]"),
        sn.detect_active_continuation_handoff_impl(""),
        sn.detect_active_continuation_handoff_impl("nessun handoff"),
        sn.resolve_intrinsic_vibe_protocols_impl(None, "genera handoff per nuova chat")["recommended_mode"],
        sn.is_gate_exempt_impl(None, ""), sn.is_gate_exempt_impl(None, "rm -rf /tmp/x"),
        sn.is_gate_exempt_impl(None, "[nk-anchor:x]"), sn.is_gate_exempt_impl(None, "<env_capsule>ok</env_capsule>"),
        sn.is_gate_exempt_impl(None, "salta gate"), sn.is_gate_exempt_impl(None, "5"),
    )
    assert cs_got == (None, None, None, 5, 0, "avvia nk hub", "", "normale", "senza split anzi testo", "fai x volevo dire   ", "uno due tre quattro cinque sei sette otto nove dieci volevo dire qualcosa", True, None, None, "mode_d", True, False, False, True, True, True)


def _probe_sr_open_and_mask(sr: Any, sp: Any) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    ast_src = 'base = "scripts"\np = Path(base, "a.py")\nq = f"{base}/b.py"\nr = "a.py" if cond else "b.py"\narr = ("x.py", "y.py")\nt = arr[0]\nu = os.path.join("scripts", "c.py")\n'
    tree = ast.parse(ast_src)
    sym = sr.build_ast_symtab(tree)
    got = (
        sr._scan_quotes_clean('echo "a\\"b" \'c\'\'d\'', True),
        sr._scan_quotes_clean("echo $(id)", True),
        sr._has_non_readonly_open("os.open('f', os.O_WRONLY)"),
        sr._has_non_readonly_open("os.open('f', 0)"),
        sr._has_non_readonly_open("os.open('f', 1)"),
        sr._has_non_readonly_open("open('f', mode='w')"),
        sr._has_non_readonly_open("io.open('f', 'r')"),
        sr._has_non_readonly_open("open('f'"),
        sr._has_non_readonly_open("open('f').write('x')"),
        sr._has_non_readonly_open("p.open('w')"),
        sr._has_balanced_path_mutation("Path('a/b').write_text('x')"),
        sr._has_balanced_path_mutation("Path('a/b').read_text()"),
        sr._has_balanced_path_mutation("Path('a'"),
        "__SAFE_SI__" in sr._redact_safe_si_literals('python scripts/v.py --prompt "si"', 'python scripts/v.py --prompt "si"'),
        ".." in sr._redact_safe_si_literals('python scripts/../a.py --prompt "si"', 'python scripts/../a.py --prompt "si"'),
        "__SAFE_PROMPT__" in sr._mask_balanced_prompt_payloads('python scripts/v.py --prompt="ok test"', 'python scripts/v.py --prompt="ok test"'),
        "__SAFE_PROMPT__" not in sr._mask_balanced_prompt_payloads('python scripts/v.py --prompt="a\\";rm"', 'python scripts/v.py --prompt="a\\";rm"'),
        "__SAFE_PROMPT__" in sr._mask_balanced_prompt_payloads("python scripts/v.py --prompt='it''s ok'", "python scripts/v.py --prompt='it''s ok'"),
        sr.resolve_ast_literals(tree.body[1].value, sym),
        sr.resolve_ast_literals(tree.body[1].value, sym, depth=6),
        sr.resolve_ast_literals(tree.body[2].value, sym),
        sr.resolve_ast_literals(tree.body[3].value, sym),
        sr.resolve_ast_literals(tree.body[5].value, sym),
        sr.resolve_ast_literals(tree.body[6].value, sym),
        "scripts" in sr.collect_resolved_ast_hints(tree.body[1].value, sym),
        sr.has_unsafe_dynamic_ast(tree.body[5].value, sym),
        sr.has_unsafe_dynamic_ast(tree.body[1].value, sym),
        sp._looks_like_path_token("oracle_lock.json"),
        sp._looks_like_path_token("hello world"),
    )
    exp = (
        True, False, True, False, True, True, False, True, True, True, True, False, True,
        True, True, True, True, True,
        ["scripts/a.py"], [], ["scripts/b.py"], ["a.py", "b.py"], ["x.py", "y.py"], ["scripts/c.py"],
        True, True, False, True, False,
    )
    return got, exp


def test_g2_c021_c022_shell_parser_and_redaction_branches() -> None:
    """C-021 C-022 C-029: Cover shell_parser backticks/redirections/quotes/flags/archives and shell_redaction."""
    from _internal.nk_hook_gate import shell_parser as sp
    from _internal.nk_hook_gate import shell_redaction as sr

    got, exp = _probe_sr_open_and_mask(sr, sp)
    assert got == exp
    unwrapped = sp._unwrap_shell_subcommands('powershell -Command "cmd /c \'echo x > scripts/z.py\'"')
    sp_chk = (
        sp._has_unquoted_ps_backtick_obfuscation("p`y`t`h`o`n -V"), sp._has_unquoted_ps_backtick_obfuscation("echo 'a`b' \"c`d\""),
        sp._deobfuscate_ps_backticks("p`y`t`h`o`n 'a`b'"),
        sp._extract_redirection_targets("echo hi > scripts/a.py 2>&1 && cmd >> .staging/b.txt"),
        sp._extract_redirection_targets("echo 'a > b' >= 1 -> 2 > "), sp._tokenize_shell_tokens("echo 'unclosed"),
        [u for _, u, _ in (sp._tokenize_shell_tokens("py 'c''est' \"ok\"") or ())],
        sp._split_shell_segments("echo 1 2>&1 | findstr 1; dir && echo ok || echo err"),
        any("scripts/z.py" in item for item in unwrapped),
        sp._extract_output_flag_targets_segment('py x.py --output=a.txt --out "b.txt" --output'),
        sp._extract_output_flag_targets("rg -o pat file.py"),
        sp._extract_output_flag_targets_segment("pytest -o log_file=scripts/out.log -o filterwarnings=ignore"),
        sp._extract_archive_targets_segment("7z x a.zip -o.staging/out"),
        sp._extract_archive_targets_segment('python -c "shutil.unpack_archive(\'a.zip\', extract_dir=\'.staging/d\')"'),
        sp._extract_archive_targets_segment("tar -xf a.tar -C scripts"), sp._extract_archive_targets_segment("unzip a.zip -d.staging/u"),
        sp._extract_archive_targets_segment("Expand-Archive a.zip dest_dir"),
        sp._extract_redirection_targets_single('echo "x" > "scripts/f \\"1\\".py" >= 1'),
    )
    assert sp_chk == (
        True, False, "python 'a`b'", ["scripts/a.py", ".staging/b.txt"], ["__empty_redirect__"], None, ["py", "c'est", "ok"],
        ["echo 1 2>&1", "findstr 1", "dir", "echo ok", "echo err"], True, ["a.txt", "b.txt", "__empty_redirect__"],
        [], ["scripts/out.log"], [".staging/out"], [".staging/d"], ["scripts"], [".staging/u"], ["dest_dir"], ['scripts/f "1".py'],
    )


def test_g2_c026_z2_and_l0_branches(tmp_path: Path, isolated_nk_env: Path) -> None:
    """C-026: Cover z2_and_l0 anchor metadata, WAL/cooldown guards, and L0 signed one-shot gate."""
    from _internal.nk_acs_fastguard import z2_and_l0 as zl

    repo = _make_g2_repo(tmp_path)
    hooks_dir = str(isolated_nk_env / "nk_hooks_env" / "nk_hooks")
    os.makedirs(hooks_dir, exist_ok=True)
    l0_key_p = tmp_path / "l0_z2_hmac.key"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(l0_key_p))
        assert zl._parse_anchor_iso_ts({"timestamp": "2026-11-26T10:00:00Z"}) is not None
        assert (zl._parse_anchor_iso_ts({"timestamp_ns": 1000}) is not None, zl._parse_anchor_iso_ts({"timestamp_ns": True})) == (True, None)

        (repo / "nk_tracking" / "sessions" / "cid_z2").mkdir(parents=True, exist_ok=True)
        _append_jsonl(repo / "nk_tracking" / "sessions" / "cid_z2" / "session_anchor.jsonl", {"milestone_id": "NK-ACS-AUTO", "turn": 2})
        _append_jsonl(
            repo / "nk_tracking" / "anchor" / "session_anchor.jsonl",
            {"event": "OTHER", "milestone_id": "X"},
            {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-PROMO-Z2", "conversation_id": "other", "turn": 4, "timestamp": "2026-11-26T11:00:00Z"},
        )
        assert zl._read_anchor_meta([str(repo)], {}, conv_id="cid_z2", default_turn=0) == ("NK-PROMO-Z2", 2)

        (repo / ".wal").mkdir(parents=True, exist_ok=True)
        (repo / ".wal" / "z2.wal").write_text("1", encoding="utf-8")
        assert zl._has_active_wal([str(repo)]) is True
        tp = tmp_path / "tp_l0.jsonl"
        _append_jsonl(tp, {"type": "USER_INPUT", "content": "modifica scripts/a.py"})
        state: Dict[str, Any] = {"compaction_epoch": 1, "z2_last_spawn_epoch": 1, "z2_last_spawn_ts": time.time()}
        zl._maybe_spawn_z2([str(repo)], str(tp), "cid_z2", {}, state)
        l0_msg = zl._check_l0_gate_one_shot(str(tp), "cid_z2", hooks_dir, state, 1)
        assert l0_msg is not None and "[RULE-00.6-ENFORCE]" in l0_msg
        assert zl._check_l0_gate_one_shot(str(tp), "cid_z2", hooks_dir, state, 1) is None

        gate_f = Path(hooks_dir) / "l0_gate_cid_z2.json"
        gate_f.write_text(json.dumps({"turn_prompt_sha256": state["enforced_prompt_sha256"]}), encoding="utf-8")
        l0_unsigned = zl._check_l0_gate_one_shot(str(tp), "cid_z2", hooks_dir, state, 2)
        assert l0_unsigned is not None and "[RULE-00.6-ENFORCE]" in l0_unsigned

        zl.write_signed_l0_gate(
            str(gate_f), {"turn_prompt_sha256": state["enforced_prompt_sha256"]},
            repo_root=str(repo), conv_id="cid_z2", key_path=str(l0_key_p),
        )
        assert zl._check_l0_gate_one_shot(str(tp), "cid_z2", hooks_dir, state, 3, root=str(repo)) is None


def test_g2_c027_ast_risk_and_cli_handlers_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """C-027: Cover ast_risk_and_capsule scoring/capsules and cli_handlers transcript/CLI resolution."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc
    from _internal.vibe_sprint_router import cli_handlers as ch

    repo = _make_g2_repo(tmp_path)
    (repo / "nk_tracking" / "memory").mkdir(parents=True, exist_ok=True)
    (repo / "nk_tracking" / "memory" / "tier1_active_capsule.json").write_text(
        json.dumps({"lessons": [{"lesson": "Zero-mock"}], "domains": {"DOM-01": {"total_tokens": 50, "context": "long"}}}),
        encoding="utf-8",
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
    assert "<env_capsule>" in stub.format_compact_env_capsule()
    assert "[NK-VIBE-SPRINT-SPEC" in arc.generate_inline_micro_spec_impl(stub, "scripts/a.py", "fix bug", {"risk_score": 0.1, "loc": 5, "max_depth": 1})

    tp = tmp_path / "v_tp.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>skip</CONTEXT_SUMMARY>"}, {"role": "user", "content": [{"text": "ultima richiesta"}]})
    assert ch._read_tail_user_input(tp) == "ultima richiesta"
    (repo / "prompt.txt").write_text("da file", encoding="utf-8")
    assert ch._resolve_effective_cli_prompt(SimpleNamespace(prompt_file="prompt.txt", stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[]), repo) == "da file"
    monkeypatch.setattr(sys, "stdin", io.StringIO("da stdin"))
    assert ch._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=True, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[]), repo) == "da stdin"
    assert ch._resolve_effective_cli_prompt(SimpleNamespace(prompt_file=None, stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[], meta_prompt_gate=True, transcript=str(tp), conversation_id=None), repo) == "ultima richiesta"
@pytest.mark.fast
def test_post_v4_b3_b6_cli_staging_and_tensor_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-025] Copre guardie CLI staging-dir 2PC e parsing --input tensor_rsi."""
    from _internal.nk_common.lane_registry import register_lane, release_lane
    from _internal.nk_hook_gate import guard_helpers_v4 as gh4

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
        assert (
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-register --input \'{"owner_cid":"cid_b"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-register --input \'{"parent_cid":"cid_b"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input '{bad'", repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"refresh":true,"child_cid":"cid_a"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"child_cid":"cid_other"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-release --input \'{"lane_id":"lane_b"}\'', repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership("python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input missing_file.json", repo, "cid_a", ext)["reason_code"],
            gh4.check_cli_conv_id_and_lane_ownership('python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input \'{"child_cid":"cid_a","claim_secret":"sec"}\'', repo, "cid_a", ext),
            gh4.check_cli_conv_id_and_lane_ownership(f'python scripts/tensor_rsi.py --step lane-claim --lane-id lane_b --input "{inp_ok_f}"', repo, "cid_a", ext),
        ) == ("LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", "LANE_OWNERSHIP_DENIED", {}, {})
    finally:
        release_lane(repo, "lane_a", None, force=True)
        release_lane(repo, "lane_b", None, force=True)


@pytest.mark.fast
def test_post_v4_extra_mutation_killers(tmp_path: Path) -> None:
    """[C-022] [C-025] Killers mirati W0 su ast_alias_guard, guard_helpers_v4 e ast_inline_guard."""
    from _internal.nk_hook_gate import ast_alias_guard as aag
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import guard_helpers_v4 as ghv4

    repo = tmp_path / "hub"
    (repo / ".staging").mkdir(parents=True)
    _, open_al, env_al = aag.collect_ast_extra_aliases(
        ast.parse("from io import open as io_op, BytesIO\nfrom nt import path as nt_p, environ as nt_ev")
    )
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
    rel_denial = aig.inspect_python_source_mutations('from . import rel_mod\nopen("scripts/a.py", "w")', repo) or {}
    bad_tmp = aig.inspect_python_source_mutations('from other_pkg import gettempdir\nopen(gettempdir() + "/x.py", "w")', repo) or {}
    ok_tmp = aig.inspect_python_source_mutations('from tempfile import gettempdir\nopen(gettempdir() + "/ok.txt", "w")', repo)
    expr_ok = aig._has_real_staging_or_tempfile_expr(ast.parse("tempfile.gettempdir() + '/a.txt'", mode="eval").body, None, None, set())
    expr_bad = aig._has_real_staging_or_tempfile_expr(ast.parse("other.gettempdir() + '/a.txt'", mode="eval").body, None, None, set())
    assert (
        "bytesio" not in open_al,
        "io_op" in open_al,
        "nt_p" not in env_al,
        "nt_ev" in env_al,
        empty_err,
        j_err.startswith("reparse_point_input:"),
        rel_denial.get("decision"),
        bad_tmp.get("decision"),
        ok_tmp,
        expr_ok,
        expr_bad,
    ) == (True, True, True, True, "empty_tensor_input", True, "deny", "deny", None, True, False)


@pytest.mark.fast
def test_c022_c025_ast_guards_and_quote_mutation_killers(tmp_path: Path) -> None:
    """[C-022] [C-025] Killers mirati per ast_alias_guard, ast_inline_guard e guard_helpers_v4."""
    from _internal.nk_hook_gate import ast_alias_guard as aag
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import guard_helpers_v4 as gh4

    repo = _make_min_repo(tmp_path)
    t_path = ast.parse("p = Path('scripts/a.py')\np.replace('a', 'b')\n")
    assert aag.is_benign_str_replace_call(t_path.body[1].value, "p", "replace", {"p": [t_path.body[0].value]}, {"os"}, {"shutil"}, {"path"}) is False  # type: ignore[arg-type]
    assert aag._collect_string_hints(ast.parse("x = 123")) == ["x"]
    assert aig._is_target_write_allowed("", repo) is True
    assert aig._is_target_write_allowed("C:/tmp/a.txt:evil", repo) is False
    assert aig._has_protected_non_staged_hint(["../evil"]) is True
    assert aig._has_protected_non_staged_hint([".staging/scripts/ok.py"]) is False
    assert gh4.check_unbalanced_quotes_fail_closed(None) is None  # type: ignore[arg-type]


@pytest.mark.fast
@pytest.mark.grid_g2
def test_gt14_w0_gate_oracle_lock_and_importlib_sinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GT-14 W0-P0: Verify oracle-lock freeze/holdout/saw_python_c and __import__/importlib AST & Temp sinks."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import target_classifier as tc

    repo = _make_min_repo(tmp_path)
    temp_dir = tmp_path / "gt14_temp"
    temp_dir.mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(temp_dir))
    monkeypatch.setenv("TMP", str(temp_dir))

    cmd_chk = (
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
    )
    assert cmd_chk == ("deny", "deny", {}, {}, "deny", "deny", "deny", "deny", "deny", {})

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


def _probe_ps_canonical_and_reparse(ps: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    repo = _make_min_repo(tmp_path)
    monkeypatch.setenv("TEMP", str(tmp_path / "sys_tmp"))
    ws_parent = tmp_path / "ws_parent"
    (ws_parent / "NK_Hub" / "scripts").mkdir(parents=True)
    unc_c = ps._canonical_path(f"\\\\?\\{tmp_path / 'nonexistent' / 'leaf.txt'}")
    with monkeypatch.context() as mp:
        mp.setattr(ps.Path, "exists", lambda _self: False)
        mp.setattr(ps.Path, "is_symlink", lambda _self: False)
        mp.setattr(ps.os.path, "realpath", lambda s: s)
        unc_net = ps._canonical_path("\\\\?\\UNC\\srv\\share\\f.txt").as_posix().startswith("//srv/share")
    got = (
        ps._deny_online_readonly()["reason_code"],
        ps._is_safe_temp_marker_path(f"{(tmp_path / 'sys_tmp').as_posix().lower()}/note.txt"),
        ps._is_safe_temp_marker_path("c:/repo/scripts/a.py"),
        ps._is_safe_temp_marker_path("scripts/appdata/local/temp/x.txt"),
        ps._is_safe_temp_marker_path("other/dir/x.txt"),
        ps._has_ntfs_ads_stream("C:\\repo\\file.txt:evil"),
        ps._has_ntfs_ads_stream("C:\\repo\\file.txt"),
        ps._has_ntfs_ads_stream("\\\\?\\UNC\\srv\\share\\a.txt:ads"),
        ps._has_ntfs_ads_stream("\\\\?\\C:\\tmp\\a.txt"),
        ps._has_ntfs_ads_stream("${env:TEMP}/a.txt"),
        unc_c.name,
        unc_net,
        ps._resolve_effective_hub_root(repo) == repo.resolve(),
        ps._resolve_effective_hub_root(ws_parent) == ps._canonical_path(ws_parent / "NK_Hub"),
        ps._resolve_target_path(".staging/ok.py", repo) == (repo / ".staging" / "ok.py").resolve(),
        ps._resolve_target_path("NK_Hub/scripts/a.py", repo) == ps._canonical_path(repo / "NK_Hub" / "scripts" / "a.py"),
        ps._resolve_target_path("scripts/a.py", ws_parent) == ps._canonical_path(ws_parent / "NK_Hub" / "scripts" / "a.py"),
        ps._resolve_target_path("\\\\?\\" + str(repo / ".staging" / "x.py"), repo) == ps._canonical_path(repo / ".staging" / "x.py"),
        ps._has_ancestor_reparse_escape(".staging/ok.py", repo),
        ps._has_ancestor_reparse_escape("", repo),
        ps._has_ancestor_reparse_escape("\\\\?\\NK_Hub/scripts/a.py", repo),
        ps._is_forbidden_staged_subpath("NK Proget/Online/a.py"),
        ps._is_valid_external_staging_path(repo / ".staging" / "a.py"),
    )
    exp = (
        "NK_PROGET_ONLINE_READONLY", True, False, False, False,
        True, False, True, False, False, "leaf.txt", True,
        True, True, True, True, True, True, False, False, False, True, False,
    )
    return got, exp


@pytest.mark.fast
def test_g2_path_safety_canonical_ads_and_reparse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-021] [C-023] Copre path_safety: canonical/UNC, ADS, hub root, target resolution e reparse escape."""
    from _internal.nk_hook_gate import path_safety as ps

    got, exp = _probe_ps_canonical_and_reparse(ps, tmp_path, monkeypatch)
    assert got == exp
    if sys.platform == "win32":
        import _winapi

        repo = tmp_path / "repo"
        ext_dir = tmp_path / "outside_dir"
        ext_dir.mkdir()
        junc = repo / ".staging" / "esc_link"
        _winapi.CreateJunction(str(ext_dir), str(junc))
        try:
            assert ps._has_ancestor_reparse_escape(".staging/esc_link/x.py", repo) is True
        finally:
            os.rmdir(str(junc))


def _probe_ps_staging_redir(ps: Any, repo: Path, tmp_path: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    import tempfile

    sys_tmp = Path(tempfile.gettempdir())
    ws = tmp_path / "ws_bridge"
    hub = ws / "NK_Hub"
    (hub / "scripts").mkdir(parents=True)
    bridge_agents = ws / ".staging" / ".agents" / "AGENTS.md"
    bridge_agents.parent.mkdir(parents=True)
    got = (
        ps._is_valid_staging_path((repo / ".staging" / "a.py").resolve(), repo),
        ps._is_valid_staging_path((repo / ".staging").resolve(), repo),
        ps._is_valid_staging_path((repo / "scripts" / "a.py").resolve(), repo),
        ps._is_valid_staging_path(bridge_agents, hub),
        ps._is_valid_staging_path(tmp_path / "NK Proget" / "Online" / ".staging" / "a.py", hub),
        ps._is_safe_redirection_target("nul", repo),
        ps._is_safe_redirection_target(".staging/out.log", repo),
        ps._is_safe_redirection_target("nk_diagnostics/out.log", repo),
        ps._is_safe_redirection_target("%temp%/nk_diagnostics/out.log", repo),
        ps._is_safe_redirection_target(str(sys_tmp / "nk_g2_probe.log"), repo),
        ps._is_safe_redirection_target("scripts/evil.py", repo),
        ps._is_safe_redirection_target("C:/tmp/out.txt:ads", repo),
        ps._is_safe_redirection_target("__empty_redirect__", repo),
        ps._is_safe_redirection_target("`echo hi`", repo),
        ps._is_safe_redirection_target("scripts/nk_diagnostics/out.log", repo),
        ps._is_safe_redirection_target("$BAD_VAR/out.log", repo),
        ps._is_safe_redirection_target("NK Proget/Online/a.py", repo),
        ps._is_rel_parts_whitelisted(()),
        ps._is_rel_parts_whitelisted(("nk_sandbox_1", "out.py")),
        ps._is_rel_parts_whitelisted(("nk_tracking", "reports_and_briefs", "r.md")),
        ps._is_rel_parts_whitelisted(("nk_docs_and_setup", "README.md")),
        ps._is_whitelisted_outside_staging(tmp_path / ".gemini" / "antigravity" / "brain" / "c1" / "a.md", hub),
        ps._is_whitelisted_outside_staging(tmp_path / "NK Proget" / "Online" / "a.py", hub),
        ps._is_whitelisted_outside_staging(tmp_path / "NK Proget" / "Locale" / "App" / "a.py", hub),
    )
    exp = (
        True, True, False, True, False,
        True, True, True, True, True,
        False, False, False, False, False, False, False,
        False, True, True, True, True, False, False,
    )
    return got, exp


@pytest.mark.fast
def test_g2_c023_path_safety_staging_and_mcp_classifier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-021][C-023] Copre path_safety (staging, redir, sanitize, ADS) e mcp_classifier."""
    from _internal.nk_hook_gate import mcp_classifier as mc, path_safety as ps

    repo = _make_min_repo(tmp_path)
    monkeypatch.setenv("TEMP", str(tmp_path / "sys_tmp"))
    got, exp = _probe_ps_staging_redir(ps, repo, tmp_path)
    assert got == exp
    san = ps._sanitize_staged_tokens_in_cmd("cp scripts/.staging/a.py .staging/ok.py && echo %temp%\\a.txt > appdata/local/temp/b.log")
    assert "__staged_safe__" in san and "__temp_safe__" in san and "scripts/.staging/a.py" in san

    mc_chk = (
        ps._has_ntfs_ads_stream(r"C:\tmp\a.txt:evil"), ps._has_ntfs_ads_stream("$env:TEMP/a.txt"),
        ps._is_safe_redirection_target("scripts/../.staging/../../scripts/a.py", repo),
        ps._is_safe_redirection_target("nul", repo), ps._is_safe_redirection_target(".staging/out.txt", repo),
        mc._extract_mcp_candidate_paths({"url": "https://example.com", "uri": "file:///G:/NK_Hub/scripts/a.py", "path": ".staging/ok.txt"}),
        mc._classify_mcp_tool_call({}, repo)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "fs", "ToolName": "write_file", "Arguments": {"path": ".staging/x.txt"}}, repo)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "google-docs-mcp", "ToolName": "read_google_doc", "Arguments": {}}, repo),
        mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": "NK Proget/Online/a.py"}}, repo)["reason_code"],
        mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": str(repo / "scripts" / "pkg" / "a.py")}}, repo)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": str(repo / ".staging" / "ok.txt")}}, repo),
    )
    assert mc_chk == (True, False, False, True, True, ["G:/NK_Hub/scripts/a.py", ".staging/ok.txt"], "deny", "deny", {}, "NK_PROGET_ONLINE_READONLY", "deny", {})


def _probe_jio_stdin_and_notes(jio: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    class _TtyStub:
        def isatty(self) -> bool:
            return True

    class _BufErr:
        buffer = SimpleNamespace(read=lambda: (_ for _ in ()).throw(OSError("pipe")))

    stdin_vals = []
    for stub in (
        None, _TtyStub(), io.StringIO("   "), io.StringIO("{broken"),
        io.StringIO("[1, 2]"), io.StringIO('\ufeff{"a": 1}'), _BufErr(),
        SimpleNamespace(buffer=io.BytesIO(b'{"b": 2}')),
    ):
        monkeypatch.setattr(sys, "stdin", stub)
        stdin_vals.append(jio._read_stdin_payload_ex())

    arr_f, bad_f = tmp_path / "arr.json", tmp_path / "bad.json"
    arr_f.write_text("[1, 2]", encoding="utf-8")
    bad_f.write_text("{oops", encoding="utf-8")
    lf_f, crlf_f = tmp_path / "lf.txt", tmp_path / "crlf.txt"
    lf_f.write_bytes(b"a\nb\n")
    crlf_f.write_bytes(b"a\r\nb\r\n")
    pn = "# Title\n\n## [2.0] New\n- line1\n## [1.0] Old\n- line0\n"
    got = (
        tuple(stdin_vals),
        jio._read_json_safe(arr_f),
        jio._read_json_safe(bad_f),
        jio._sha256_file(lf_f) == jio._sha256_file(crlf_f),
        "[2.0] New" in jio._extract_first_section(pn),
        jio._extract_first_section("plain\nlines\nonly"),
        jio._extract_historical_headers(pn),
    )
    exp = (
        (({}, False), ({}, False), ({}, False), ({}, True), ({}, True), ({"a": 1}, False), ({}, False), ({"b": 2}, False)),
        None, None, True, True, "plain\nlines\nonly", ["## [2.0] New", "## [1.0] Old"],
    )
    return got, exp


@pytest.mark.fast
def test_g2_json_io_stdin_temp_pipe_and_stop_retry_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-023][W_D2] Copre json_io (stdin/temp/reparse/notes/EX-14 pipe), anchor_sync e stop_retry cap."""
    from _internal.nk_hook_gate import integrity_anchor_sync as ias, json_io as jio, stop_evidence_cli as sec

    got, exp = _probe_jio_stdin_and_notes(jio, tmp_path, monkeypatch)
    assert got == exp
    for k in ("NK_HOOKS_TEMP_DIR", "TEMP", "TMP", "TMPDIR", "NK_CONVERSATION_ID"):
        monkeypatch.delenv(k, raising=False)
    assert jio._get_hooks_temp_dir().name.lower() == "nk_hooks"
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "custom" / "nk_hooks"))
    assert (jio._get_hooks_temp_dir_str().lower().endswith("nk_hooks"), jio._resolve_conv_id("", {}).startswith("default_"), jio._is_path_reparse_point(tmp_path / "missing_file.json")) == (True, True, False)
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

    pipe_got = (jio._wait_win_pipe_data(1, SimpleNamespace(PeekNamedPipe=lambda _h, _n: (4, 4)), 50.0), jio._wait_win_pipe_data(1, SimpleNamespace(PeekNamedPipe=lambda _h, _n: (0, 0)), 12.0), jio._is_win_pipe_empty(-1))
    assert pipe_got == (False, True, False)
    repo = _make_min_repo(tmp_path)
    monkeypatch.setattr(ias, "read_commit_train_head", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("corrupt")))
    ias_chk = (
        ias.attach_commit_train_anchor_fields(repo, {"k": 1})["commit_train_seq"],
        ias._cached_snapshot_matches({"cached_at": 100.0, "oracle_lock_sha256": "a", "hooks_json_sha256": "b", "commit_train_seq": -1, "commit_train_head_hash": "c", "dir_mtimes": {}}, ("a", "b", {}, -1, "c"), 60.0, 105.0),
        ias._check_chain_and_latest_anchor([{"seq": 5, "record_hash": "a" * 64, "staging_manifest_sha256": "b" * 64, "chain_anchor_sha256": "c" * 64}], {"commit_train_seq": 3, "commit_train_head_hash": "a" * 64}, {"chain_anchor_sha256": "c" * 64}),
    )
    assert ias_chk == (-1, False, "saved commit_train_head_hash mismatch")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "wd2_h" / "nk_hooks"))
    retry_f = Path(jio._get_hooks_temp_dir_str()) / "stop_retry_cid_cap.json"
    jio._write_json_atomic_safe(retry_f, {"count": sec._MAX_STOP_RETRIES})
    rc = sec._emit_stop_warn_or_retry(SimpleNamespace(shadow=False, enforce_stop=True, native_contract=True, event="Stop"), retry_f, "h1", "warn", jio._read_json_safe, jio._write_json_atomic_safe, jio._is_path_reparse_point, jio._log_shadow_decision, "cid_cap")
    assert (rc, not retry_f.exists(), "stop_retry cap=" in capsys.readouterr().out) == (0, True, True)


@pytest.mark.fast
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
    jio._write_json_atomic_str(str(ft_file), {"streak": 12})
    ephem = jio._update_fasttrack_streak("cid_p", {"tool_name": "write_to_file"})
    for rec in ({"decision": "deny", "reason": "bad"}, {"ephemeralMessage": "warn"}, {}):
        jio._log_shadow_decision("cid_p", "write-gate", "PreToolUse", rec)

    got = (
        "hooks_tmp" in jio._get_hooks_temp_dir_str().lower(),
        jio._resolve_conv_id("", {"conversation_id": "cid_p"}),
        jio._resolve_conv_id("cid_cli", {"conversation_id": "cid_p"}),
        jio._read_json_safe(target),
        jio._read_json_safe(tmp_path / "missing.json"),
        name,
        jio._extract_args_dict({}, tc),
        jio._extract_args_dict({"extra": 1}, {"arguments": "{bad_json"}),
        ro_checks,
        jio._write_probe_record("cid_p", "PostToolUse", {"tool_name": "read_file"}),
        bad_streak,
        "ephemeralMessage" in ephem,
        jio._read_fasttrack_streak("cid_p"),
        jio._update_fasttrack_streak("cid_p", {"tool_name": "read_file"})["streak"],
        jio._update_fasttrack_streak("cid_p", {"tool_name": "write_to_file", "reset": True}),
        jio._read_fasttrack_streak("cid_p"),
        len((Path(jio._get_hooks_temp_dir_str()) / "shadow_cid_p.jsonl").read_text(encoding="utf-8").splitlines()),
    )
    exp = (
        True, "cid_p", "cid_cli", {"k": 1}, None, "read_file", {"path": "a.py"}, {"extra": 1},
        (True, True, True, True, True, False), {}, 0, True, 13, 13, {}, 0, 3,
    )
    assert got == exp


@pytest.mark.fast
def test_g2_acs_constants_and_l0_exempt_rules(tmp_path: Path) -> None:
    """[C-026][C-028] Copre constants.py (_safe_int_val, thresholds/profile) e l0_exempt_rules."""
    from _internal.nk_acs_fastguard import constants as fg_const, l0_exempt_rules as l0

    fg_const._warn_stderr("TEST_TAG", "detail")
    d = tmp_path / "safe_d"
    d.mkdir()
    f = d / "ok.json"
    f.write_text("{}", encoding="utf-8")
    bad_dir = tmp_path / "bad_cfg" / "nk_genome" / "configs"
    bad_dir.mkdir(parents=True)
    (bad_dir / "saturation_thresholds.json").write_text("{bad_json", encoding="utf-8")
    bad_doc = fg_const._load_parsed_thresholds_doc([str(tmp_path / "bad_cfg")])
    (bad_dir / "saturation_thresholds.json").write_text(json.dumps({"autonomous_context_shield": {"z1_tokens": 90_000, "cooldown_s": 12.5}}), encoding="utf-8")
    res = fg_const._load_acs_thresholds([str(tmp_path / "bad_cfg")], profile="unknown")
    merged = fg_const._merge_profile_acs({"autonomous_context_shield": {"z1_tokens": 100}, "profiles": {"custom": {"autonomous_context_shield": {"z1_tokens": 200}}}}, "custom")
    got = (
        fg_const._safe_int_val(42, 10, min_val=5), fg_const._safe_int_val("42", 10, min_val=5),
        fg_const._safe_int_val(True, 10, min_val=1), fg_const._safe_int_val(0, 10, min_val=1),
        fg_const._is_reparse_or_symlink(d), fg_const._is_safe_dir(str(d)), fg_const._is_safe_dir(str(tmp_path / "missing_d")),
        fg_const._stat_safe_file(str(f)) is not None, bool(fg_const._is_safe_file(str(f))), fg_const._is_safe_file(str(d)),
        fg_const._merge_profile_acs({}, "generation"), merged, bad_doc, res["z1_tokens"], res["cooldown_s"], res["fallback_steps"]["z1"],
        l0._is_unprohibited_write_line("Non devi scrivere; modifica il file"), l0._is_unprohibited_write_line("Non modificare nessun file."),
        l0._is_imperative_line("rm -rf /tmp/x", True), l0._is_imperative_line("rm -rf /tmp/x", False),
        l0._strip_xml_wrapper_fast("<SYSTEM_MESSAGE>m</SYSTEM_MESSAGE><USER_REQUEST>ciao</USER_REQUEST>"),
        l0._is_env_capsule_exempt("<env_capsule>contesto ok</env_capsule>", "<env_capsule>contesto ok</env_capsule>"),
        l0._is_env_capsule_exempt("<env_capsule>set-content a.py</env_capsule>", "<env_capsule>set-content a.py</env_capsule>"),
        l0._is_env_capsule_exempt("<env_capsule>breve", "<env_capsule>breve"),
        l0._is_diretto_exempt("!diretto verifica stato", "!diretto verifica stato"),
        l0._is_diretto_exempt("!diretto modifica a.py", "!diretto modifica a.py"),
        l0._is_diretto_exempt("!diretto " + ("x" * 1500), "!diretto " + ("x" * 1500)),
        l0._is_l0_exempt_fast("genera handoff passivo"), l0._is_l0_exempt_fast("/compact"),
        l0._extract_user_from_line("bad json"), l0._extract_user_from_line('{"type": "USER_INPUT", "content": "<USER_REQUEST>ok</USER_REQUEST>"}'),
    )
    exp = (
        42, 10, 10, 10, False, True, False, True, True, None, None, {"z1_tokens": 200}, None, 90_000, 12.5, 150,
        True, False, False, True, "ciao", True, False, True, True, False, False, True, True, "", "ok",
    )
    assert got == exp


@pytest.mark.fast
def test_g2_target_classifier_runner_and_ast_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-021][C-022][C-024][C-029] Copre target_classifier, shell_ast_paths e shell_write_detector."""
    from _internal.nk_hook_gate import shell_ast_paths as sap, shell_write_detector as swd, target_classifier as tc

    repo = _make_min_repo(tmp_path)
    tdir = tmp_path / "win_tmp"
    tdir.mkdir()
    monkeypatch.setenv("TEMP", str(tdir))
    (tmp_path / "NK Proget" / "Online" / "app").mkdir(parents=True)
    non_tmp_repo = Path("G:/Il mio Drive/Antigravity/NK_Hub")
    got = (
        tc._find_seg_python_script("python -B -u NK_Hub/scripts/platform_runner.py --json")[2],
        tc._invoked_safe_runner_basename("python scripts/win32_2pc_engine.py --check"),
        "NK_Hub/scripts/platform_runner.py" not in tc._strip_invoked_python_script_path("python NK_Hub/scripts/platform_runner.py --json"),
        tc._is_temp_root_path(str(tdir)),
        tc._segment_targets_temp_isolated("pytest --rootdir=" + str(tdir).lower(), str(tdir).lower()),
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
        sap._has_unstaged_temp_script_targeting_protected(f'python "{tdir / "run.py"}" scripts/a.py', repo),
        sap._has_unstaged_temp_script_targeting_protected("python scripts/platform_runner.py --json", repo),
    )
    exp = ("nk_hub/scripts/platform_runner.py", "win32_2pc_engine.py", True, True, True, "deny", None, True, False, {}, "deny", "deny", (None, False), {}, {}, "deny", "deny", True, False)
    got_swd, exp_swd = _probe_sap_and_swd(sap, swd, repo, tdir)
    assert (got, got_swd) == (exp, exp_swd)


@pytest.mark.fast
def test_g2_stop_evidence_tokens_root_and_verify(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-076][C-026] Copre stop_evidence (tokens, epoch, iso, tail) e stop_evidence_cli root/verify."""
    from _internal.nk_hook_gate import stop_evidence as se, stop_evidence_cli as sec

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
    got = (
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
    )
    exp = (
        150, 2000, None, None, True, False, (0, 0, 0), (325, 0, True), 1700000000000000000,
        1700000000000000000, True, 0, [], 2, [], False, True, True, True, True, True, False, False,
    )
    assert got == exp


def _probe_sap_and_swd(sap: Any, swd: Any, repo: Path, tdir: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    got = (
        sap._is_abs_temp_dir_path("relative/path.py"),
        sap._is_abs_temp_dir_path(str(tdir / "run.py")),
        sap._is_temp_or_scratch_script_token("%TEMP%\\run.py"),
        sap._is_temp_or_scratch_script_token(".staging/run.py"),
        sap._is_temp_or_scratch_script_token("scratch/run.py"),
        sap._is_temp_or_scratch_script_token("scripts/scratch/run.py"),
        sap._is_temp_or_scratch_script_token(str(tdir / "run.py")),
        sap._arg_targets_protected_outside_staging("", repo),
        sap._arg_targets_protected_outside_staging("scripts/x.py", repo),
        sap._arg_targets_protected_outside_staging("--out=scripts/a.py", repo),
        sap._arg_targets_protected_outside_staging("NK Proget/Online/a.py", repo),
        sap._arg_targets_protected_outside_staging("NK Proget/Locale/App/.staging/a.py", repo),
        sap._arg_targets_protected_outside_staging("NK Proget/Locale/App/a.py", repo),
        sap._arg_targets_protected_outside_staging(".staging/x.py", repo),
        sap._find_invoked_script_index(["python", "-B", "-u", "run.py"], 0, "python"),
        swd._segment_has_write_indicator("x", "$env:PYTHONUTF8=1"),
        swd._segment_has_write_indicator("Set-Content a.txt x", "Set-Content a.txt x"),
        swd._segment_has_write_indicator("x", "importlib.import_module('os')"),
        swd._segment_has_write_indicator("x", "Expand-Archive a.zip b"),
        swd._segment_has_write_indicator("x", "[IO.File]::WriteAllText('a','b')"),
        swd._segment_has_write_indicator("x", "open('a.py', 'w')"),
        swd._segment_has_write_indicator("x", "Path('a.py').write_text('x')"),
        swd._has_non_redirection_write_indicator(""),
        swd._has_non_redirection_write_indicator("Remove-Item foo.py"),
        swd._has_non_redirection_write_indicator('powershell -c "Set-Content scripts/a.py x"'),
        swd._has_cmd_write_indicator("", repo),
        swd._has_cmd_write_indicator("rg foo scripts/", repo),
        swd._has_cmd_write_indicator("python run.py --output scripts/a.py", repo),
        swd._is_authorized_governance_override_cmd("echo ok", repo),
    )
    exp = (
        False, True, True, False, True, False, True,
        False, True, True, True, False, True, False, 3,
        False, True, True, True, True, True, True,
        False, True, True, False, False, True, False,
    )
    return got, exp


@pytest.mark.fast
def test_g2_write_gate_promote_patch_notes_and_dual_target(tmp_path: Path) -> None:
    """[C-076][C-024] Copre write_gate: promote root, tensor gate, PATCH_NOTES non-root e dual target+cmd."""
    from _internal.nk_hook_gate import write_gate as wg

    repo = _make_g2_repo(tmp_path)
    cands = wg._extract_promote_root_candidates(["python", "scripts/win32_2pc_engine.py", "--root", str(repo)], repo)
    den_prom = wg._check_tensor_session_promote_gate("python scripts/win32_2pc_engine.py --promote-staging", "python scripts/win32_2pc_engine.py --promote-staging", repo)
    assert any(p.resolve() == repo.resolve() for p in cands)
    wg_chk = (wg._check_tensor_session_promote_gate("echo ok", "echo ok", repo), isinstance(den_prom, dict), wg._evaluate_pre_command_gates("echo ok", "echo ok", repo), wg._has_unauthorized_shell_write("Set-Content tests/test_x.py x", repo), wg._has_unauthorized_shell_write("rg hello scripts/", repo))
    assert wg_chk == ({}, True, {}, True, False)

    (repo / "PATCH_NOTES.md").write_text("# Root Notes\n\n## `[1.0.0]` Init\n- ok\n", encoding="utf-8")
    non_root = wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / "scripts" / "PATCH_NOTES.md"), "CodeContent": "# Spoof\n"}}, repo, False, "", "", "c1")
    root_ok = wg._handle_write_gate({"tool_name": "replace_file_content", "tool_input": {"TargetFile": str(repo / "PATCH_NOTES.md"), "TargetContent": "# Root Notes", "ReplacementContent": "# Root Notes\r\n\r\n## New"}}, repo, False, "", "", "c1")
    dual_den = wg._handle_write_gate({"tool_name": "run_command", "tool_input": {"TargetFile": str(repo / ".staging" / "ok.py"), "CommandLine": "Set-Content scripts/evil.py x"}}, repo, False, "", "", "c1")
    cmd_ok_tgt_den = wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / "scripts" / "evil.py"), "CommandLine": "echo ok"}}, repo, False, "", "", "c1")
    assert (non_root.get("decision"), root_ok, dual_den.get("decision"), cmd_ok_tgt_den.get("decision"), wg._verify_mcp_lane_ownership(repo, "any_lane", "")["reason_code"]) == ("deny", {}, "deny", "deny", "LANE_OWNERSHIP_DENIED")


@pytest.mark.fast
def test_g2_integrity_oracle_lock_init_and_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-025] Copre integrity_and_fasttrack: _verify_oracle_lock_files, live state e _handle_integrity init/check."""
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf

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
    combined_sha = hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()
    lock_file.write_text(json.dumps({"files": files_map, "combined_sha256": combined_sha}), encoding="utf-8")
    assert iaf._verify_oracle_lock_files(repo, lock_file) == []
    t_file.write_text("assert False\n", encoding="utf-8")
    errs = iaf._verify_oracle_lock_files(repo, lock_file)
    repo2 = _make_g2_repo(tmp_path / "int_live")
    (repo2 / "nk_tracking" / "rsi_telemetry.jsonl").write_text('{"ev":"ok"}\n', encoding="utf-8")
    state = iaf._collect_live_integrity_state(repo2)
    uninit, rc_u = iaf._handle_integrity("cid_uninit", repo2, init_mode=False, check_mode=True)
    init_res, rc_i = iaf._handle_integrity("cid_ok", repo2, init_mode=True, check_mode=False)
    chk_res, rc_c = iaf._handle_integrity("cid_ok", repo2, init_mode=False, check_mode=True)
    assert (len(errs), isinstance(state, tuple), len(state), rc_u, uninit["status"], rc_i, init_res["status"], init_res["passed"], rc_c, chk_res["passed"]) == (1, True, 8, 1, "UNINITIALIZED", 0, "INITIALIZED", True, 0, True)


@pytest.mark.fast
def test_g2_acs_compaction_tokens_backscan_and_subagent(tmp_path: Path) -> None:
    """[C-028] Copre compaction.py: token extraction, marker, subagent e _cold_backscan_64kb."""
    from _internal.nk_acs_fastguard import compaction as comp
    from _internal.nk_acs_fastguard.state_rmw import _default_state

    tok_got = (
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
    )
    sub_tp, main_tp = tmp_path / "sub.jsonl", tmp_path / "main.jsonl"
    sub_tp.write_text(json.dumps({"step_index": 0, "content": "<subagent_reminder>leaf"}) + "\n", encoding="utf-8")
    main_tp.write_text(json.dumps({"source": "USER", "content": "ciao"}) + "\n", encoding="utf-8")
    tp = tmp_path / "big_tp.jsonl"
    tp.write_bytes(b'{"source":"SYSTEM","type":"COMPACTION","input_tokens":100}\n' + b'{"source":"MODEL","input_tokens":5000,"pad":"' + (b"x" * 66000) + b'"}\n')
    st = _default_state()
    comp._cold_backscan_64kb(str(tp), tp.stat().st_size, st)
    comp_chk = (
        comp._has_compaction_marker(b'{"type": "CONTEXT_SUMMARY"}'), comp._has_compaction_marker(b'{"type": "MODEL_RESPONSE"}'),
        comp._is_verified_compaction({"source": "SYSTEM", "type": "CONTEXT_SUMMARY"}), comp._is_verified_compaction({"source": "USER", "compacted": True}),
        comp._is_verified_compaction({"type": "MODEL_RESPONSE", "compacted": True}), comp._is_subagent_transcript(str(sub_tp)),
        comp._is_subagent_transcript(str(main_tp)), comp._parse_json_bytes(b"   "), comp._parse_json_bytes(b"[1, 2]"),
        comp._parse_json_bytes(b"{bad"), comp._parse_json_bytes(b'{"input_tokens": 10}'), st["last_actual_tokens"], st["steps"] >= 1,
    )
    assert tok_got == (50000, 12000, 600, 1500, 3400, None, None, None, None, None, None)
    assert comp_chk == (True, False, True, False, False, True, False, None, None, None, {"input_tokens": 10}, 5000, True)


def _wd2_setup_v5_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Path, Path, Path]:
    repo = _make_min_repo(tmp_path)
    (repo / "scripts" / "win32_2pc_engine.py").write_text("X = 1\n", encoding="utf-8")
    temp_dir, local_app = tmp_path / "wd2_tmp", tmp_path / "wd2_local"
    temp_dir.mkdir(parents=True)
    local_app.mkdir(parents=True)
    monkeypatch.setenv("TEMP", str(temp_dir))
    monkeypatch.setenv("TMP", str(temp_dir))
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    return repo, temp_dir, local_app


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_wd2_ex06_mcp_write_gate_and_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[W_D2] Verifica write_gate e mcp_classifier su EX-06 LocalAppData, .staging/, win32_2pc e allowlist RO."""
    from _internal.nk_hook_gate import mcp_classifier as mc
    from _internal.nk_hook_gate import write_gate as wg

    repo, _, local_app = _wd2_setup_v5_env(tmp_path, monkeypatch)
    wg_got = (
        wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(local_app / "nk_hub" / "k.key")}}, repo, False, "", "", "")["decision"],
        wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(local_app / "nk_holdout" / "c.py")}}, repo, False, "", "", "")["decision"],
        wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / ".staging" / "new_mod.py")}}, repo, False, "", "", ""),
        wg._handle_write_gate({"tool_name": "run_command", "tool_input": {"CommandLine": "python scripts/win32_2pc_engine.py --check --repo-root ."}}, repo, False, "", "", ""),
    )
    assert wg_got == ("deny", "deny", {}, {})
    mc_got = (
        mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": "%LOCALAPPDATA%/nk_hub/k.key"}}, repo)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"path": str(local_app / "nk_holdout" / "c.py")}}, repo)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"profile": "generation", "direction": "asc"}}, repo),
        mc._classify_mcp_tool_call({"ServerName": "sentry-mcp", "ToolName": "list_issues", "Arguments": {}}, repo)["decision"],
        mc._classify_mcp_tool_call({"ServerName": "sentry_sentry", "ToolName": "list_issues", "Arguments": {}}, repo),
        mc._classify_mcp_tool_call({"ServerName": "cloudflare", "ToolName": "get_worker", "Arguments": {}}, repo),
    )
    assert mc_got == ("deny", "deny", {}, "deny", {}, {})
    hg = load_nk_script_module("nk_hook_gate")
    monkeypatch.chdir(repo)
    assert hg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"TargetFile": str(repo / ".staging" / "scripts" / "ok.py")}})["decision"] == "allow"
    assert hg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"TargetFile": str(repo / "scripts" / "prod.py")}}, project_root=repo)["decision"] == "deny"


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_wd2_vibe_router_lazy_cid_split_and_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """[W_D2] Verifica vibe_sprint_router lazy facade, CID deterministico, split 'e poi'/'Es.', camelCase e contratto."""
    from _internal.vibe_sprint_router import envelope_builder as eb
    from _internal.vibe_sprint_router import stt_normalize as sn
    from _internal.vibe_sprint_router import transcript_and_cli as tc_vsr

    vsr = load_nk_script_module("vibe_sprint_router")
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    cid1 = tc_vsr._resolve_l0_conv_id(SimpleNamespace(conversation_id=None))
    cid2 = tc_vsr._resolve_l0_conv_id(SimpleNamespace(conversation_id=None))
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


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_path_safety_diagnostics_and_sanitization(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-021] [C-023] Copre path_safety: staging lane/bridge, diagnostics redir, sanitize tokens e whitelist Locale."""
    from _internal.nk_hook_gate import path_safety as ps

    repo = _make_min_repo(tmp_path, "NK_Hub")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "la"))
    (tmp_path / "NK Proget" / "Locale" / "Demo").mkdir(parents=True)
    loc_stg = tmp_path / "NK Proget" / "Locale" / "Demo" / ".staging" / "ok.py"
    loc_rpt = tmp_path / "NK Proget" / "Locale" / "Demo" / "nk_tracking" / "reports_and_briefs" / "r.md"
    assert ps._is_valid_staging_path(repo / ".staging" / "lanes" / "CON" / "a.py", repo) is False
    assert ps._is_valid_staging_path(tmp_path / "la" / "nk_hub" / ".staging" / "a.py", repo) is False
    assert ps._is_valid_staging_path(loc_stg, repo) is True
    assert ps._is_safe_diagnostics_redir("nk_diagnostics/x.log", "nk_diagnostics/x.log", repo) is True
    assert ps._is_safe_diagnostics_redir("scripts/nk_diagnostics/x.log", "scripts/nk_diagnostics/x.log", repo) is False
    assert ps._is_safe_diagnostics_redir("other/nk_diagnostics/x.log", "other/nk_diagnostics/x.log", repo) is None
    assert ps._is_safe_redirection_target("/dev/null", repo) is True
    assert ps._is_safe_redirection_target("$env:UNKNOWN/out.log", repo) is False
    assert ps._is_safe_redirection_target(str(tmp_path / "ext" / "nk_diagnostics" / "x.log"), repo) is True
    assert ps._is_safe_redirection_target("D:/outside_non_temp/plain.log", repo) is False
    san = ps._sanitize_staged_tokens_in_cmd("cp .staging/../scripts/a.py .staging/lanes/CON/x.py && echo %temp%/../a.txt appdata/local/nk_hub/k.key scripts/appdata/local/temp/a.txt C:/.gemini/antigravity/brain/c/a.md")
    assert ".staging/../scripts/a.py" in san and ".staging/lanes/CON/x.py" in san and "appdata/local/nk_hub/k.key" in san and "__temp_safe__" in san
    assert ps._is_whitelisted_outside_staging(loc_rpt, repo) is True


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_shell_write_detector_ps_vars_and_flags() -> None:
    """[C-022] [C-024] Copre shell_write_detector: _ps_mutating_var_target_in_seg, env tamper e override guards."""
    from _internal.nk_hook_gate import shell_write_detector as swd

    dummy = Path("C:/nk_dummy_swd")
    for seg_t in ("& Set-Content $target x", "Remove-Item $env:MY_VAR"):
        assert swd._ps_mutating_var_target_in_seg(seg_t) is True, seg_t
    for seg_f in ("Set-Content", "Set-Content $env:TEMP/x.txt x", "Set-Content $null x", "Get-Content $target", "echo 'unclosed"):
        assert swd._ps_mutating_var_target_in_seg(seg_f) is False, seg_f
    for env_bad in ("os.putenv('NK_LANE_ID','x')", "set NK_HOLDOUT_DIR=x", "cmd /c si Env:TEMP x"):
        assert swd._has_inline_governance_env_tampering(env_bad) is True, env_bad
    assert swd._has_inline_governance_env_tampering('rg "NK_ALLOW_GOVERNANCE_OVERRIDE" scripts/') is False
    assert swd._has_cmd_write_indicator("tar -xf a.tar -C scripts", dummy) is True
    assert swd._has_cmd_write_indicator("echo hi > .staging/ok.txt", dummy) is False
    assert swd._is_authorized_governance_override_cmd("python scripts/win32_2pc_engine.py --allow-governance-override", dummy) is False
    assert swd._is_authorized_script_invocation("python scripts/win32_2pc_engine.py --allow-governance-override", dummy) is False


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_shell_ast_paths_m_modules_and_ps1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-022] [C-029] Copre shell_ast_paths: -m modules, arg targeting e .ps1 temp inspection."""
    from _internal.nk_hook_gate import shell_ast_paths as sap

    repo = _make_min_repo(tmp_path)
    tdir = tmp_path / "sap_f"
    tdir.mkdir()
    monkeypatch.setenv("TEMP", str(tdir))

    assert sap._is_abs_temp_dir_path("relative.py") is False
    assert sap._is_abs_temp_dir_path(str(tdir / "run.py")) is True
    assert sap._is_temp_or_scratch_script_token("") is False
    assert sap._is_temp_or_scratch_script_token("scripts/scratch/run.py") is False
    assert sap._arg_targets_protected_outside_staging("-flag", repo) is False
    assert sap._arg_targets_protected_outside_staging("PATCH_NOTES.md", repo) is True
    assert sap._arg_targets_protected_outside_staging("nk_tracking/x.json", repo) is True
    assert sap._arg_targets_protected_outside_staging("foo.py", repo) is True
    assert sap._extract_python_m_target(["python", "-W", "ignore", "-m", "json.tool"], 0) == ("json.tool", 5)
    assert sap._extract_python_m_target(["python", "-Bmzipfile"], 0) == ("zipfile", 2)
    assert sap._is_python_m_targeting_protected(["python", "-m", "json.tool"], 0, repo) is False
    assert sap._is_python_m_targeting_protected(["python", "-m", "json.tool", "scripts/a.py"], 0, repo) is True
    assert sap._is_python_m_targeting_protected(["python", "-m", "scripts.win32_2pc_engine"], 0, repo) is True

    ps1_bad = tdir / "bad.ps1"
    ps1_bad.write_text("powershell -EncodedCommand ZQBjAGgAbwA=\n", encoding="utf-8")
    ps1_ok = tdir / "ok.ps1"
    ps1_ok.write_text("Get-Content scripts/a.py\n", encoding="utf-8")
    assert sap._inspect_temp_shell_script_content(str(ps1_bad), repo) is True
    assert sap._inspect_temp_shell_script_content(str(ps1_ok), repo) is False


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_shell_tokenize_segments_and_cmd_unwrap() -> None:
    """[C-021] [C-029] Copre shell_tokenize e shell_tokenize_helpers pure-stdlib."""
    from _internal.nk_hook_gate import shell_tokenize as st
    from _internal.nk_hook_gate import shell_tokenize_helpers as sth

    hs_cmd = "@'\nline;1|2\n'@ && echo ok"
    q_chars: list[str] = []
    subs, exceeded = st._unwrap_shell_subcommands_ex('powershell -c "cmd /c \'echo 1\'"', max_depth=1)
    st_got = (
        len(st._split_shell_segments(hs_cmd)),
        st._split_shell_segments("echo 'a''b' | findstr a"),
        st._tokenize_shell_tokens("@'\nhi\n'@"),
        st._tokenize_shell_tokens("@'\nunclosed"),
        st._extract_cmd_c_quote_aware('& cmd /q /c "echo hi"'),
        st._extract_cmd_c_quote_aware("%comspec% /k echo a b"),
        st._extract_cmd_c_quote_aware('cmd "quoted" /c echo'),
        st._extract_cmd_c_quote_aware("cmd /c"),
        st._extract_cmd_c_quote_aware("cmd /x"),
        exceeded and len(subs) >= 1,
        "echo a" in st._unwrap_shell_subcommands("& { echo a }"),
        sth._match_here_string_open("echo", 0), sth._match_here_string_open("@'bad", 0),
        sth._find_here_string_close("unclosed'@\nbody", 0, "'"),
        sth._step_quoted_tok_char('"a\\""', 1, 5, '"', q_chars),
        sth._skip_double_quoted_span('"a\\""', 2, 5),
        sth._has_unquoted_ps_backtick_obfuscation("@'\na`b\n'@"),
        sth._deobfuscate_ps_backticks("@'\na`b\n'@ && p`y"),
    )
    assert st_got == (2, ["echo 'a''b'", "findstr a"], [("@'\nhi\n'@", "hi\n", True)], None, "echo hi", "echo a b", "", "", "", True, True, None, None, -1, (2, '"'), (4, True), False, "@'\na`b\n'@ && py")


def _probe_r3_ast_symtab_and_aliases(asym: Any, aag: Any) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    src = (
        "import nt, posix as px, shutil as sh, _io, sqlite3 as sq\n"
        "from shutil import rmtree as rm\nfrom pathlib import PurePath as PP\n"
        "from codecs import open as copen\nfrom nt import environ as nenv\nfrom sqlite3 import connect as sqc\n"
        "a, b = 'scripts', 'x.py'\nc, d = ('u',)\nx: str = 'typed'\n"
        "if (w := 'walrus'):\n    pass\n"
        "for fp in ['k.py', 'm.py']:\n    pass\n"
        "p = Path('scripts') / 'C:/abs'\nf1 = f'{a}/{b}'\nf2 = f'{a}/{unknown}'\n"
        "bad_sub = unknown[0]\nenv_t = os.environ['TEMP']\nenv_o = os.environ['OTHER']\n"
        "pr = Path('scripts').with_suffix('.py')\n"
    )
    tree = ast.parse(src)
    sym = asym.build_ast_symtab(tree)
    os_al, sh_al, mut_al, path_al = aag.collect_ast_import_aliases(tree)
    io_al, open_al, env_al = aag.collect_ast_extra_aliases(tree)
    sq_m, sq_c = aag.collect_sqlite_aliases(tree)
    got = (
        asym._is_rooted_rhs_path("C:foo"), asym.resolve_ast_literals(tree.body[11].value, sym),
        asym.resolve_ast_literals(tree.body[12].value, sym), asym.resolve_ast_literals(tree.body[13].value, sym),
        asym.resolve_ast_literals(tree.body[14].value, sym),
        asym._is_safe_os_temp_subscript(tree.body[15].value), asym._is_safe_os_temp_subscript(tree.body[16].value),
        "walrus" in asym.collect_resolved_ast_hints(ast.parse("w.attr").body[0].value, sym),
        asym.collect_resolved_ast_hints(ast.parse("x").body[0].value, sym, depth=6),
        "px" in os_al and "sh" in sh_al and "rm" in mut_al and "pp" in path_al,
        "_io" in io_al and "copen" in open_al and "nenv" in env_al,
        "sq" in sq_m and "sqc" in sq_c,
        aag._is_path_like_receiver(tree.body[17].value, sym, path_al, set()),
    )
    return got, (True, ["C:/abs"], ["scripts/x.py"], [], [], True, False, True, [], True, True, True, True)


def _probe_r3_tc_helpers(tch: Any, dummy: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    got = (
        tch._find_seg_python_script(""),
        tch._find_seg_python_script("& python -B"),
        tch._find_seg_python_script("rg foo scripts/"),
        tch._invoked_safe_runner_basename("python scratch/evil.py"),
        tch._invoked_safe_runner_basename("python other/run.py"),
        tch._invoked_safe_runner_basename("python scripts/platform_runner.py"),
        tch._strip_invoked_python_script_path("python scripts/a.py ; rg x") != "",
        tch._strip_verified_inline_py_c("echo 'unclosed"),
        "__verified_py_c__" in tch._strip_verified_inline_py_c("python -c 'x=1'"),
        tch._is_temp_root_path(Path("C:/Users/x/AppData/Local/nk_hub/a.py")),
        tch._extract_git_c_dir(["git", "-C/tmp/r", "status"], 0),
        tch._extract_git_c_dir(["git", "status"], 0),
        tch._is_safe_temp_git_segment("echo 'unclosed", dummy),
        tch._is_safe_temp_git_segment("git status", dummy),
        tch._is_safe_temp_git_segment("git -C scripts status", dummy),
        tch._is_safe_temp_git_segment("git -C /tmp/repo status", dummy),
    )
    exp = (None, None, None, "", "", "platform_runner.py", True, "echo 'unclosed", True, False, "/tmp/r", "", False, False, False, True)
    return got, exp


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_shell_redaction_open_path_and_masking() -> None:
    """[C-021] [C-022] Copre shell_redaction, ast_symtab e ast_alias_guard pure-stdlib."""
    from _internal.nk_hook_gate import ast_alias_guard as aag
    from _internal.nk_hook_gate import ast_symtab as asym
    from _internal.nk_hook_gate import shell_redaction as sr

    got_r3, exp_r3 = _probe_r3_ast_symtab_and_aliases(asym, aag)
    assert got_r3 == exp_r3
    sr_got = (
        sr._scan_quotes_clean("echo 'it''s' \"a\\\\b\"", True),
        sr._scan_quotes_clean("echo 'unclosed", True),
        sr._scan_quotes_clean("echo ${var}", True),
        sr._has_non_readonly_open("os.open('f', os.O_RDONLY)"),
        sr._has_non_readonly_open("os.open('f', 2)"),
        sr._has_non_readonly_open("open(mode='rb')"),
        sr._has_non_readonly_open("open(mode='w')"),
        sr._has_non_readonly_open("f.open('r')"),
        sr._has_balanced_path_mutation("Path('a/b').unlink()"),
        sr._has_balanced_path_mutation("Path('a')"),
        sr._redact_safe_si_literals("", "x"),
        sr._redact_safe_si_literals("python scripts/v.py -EncodedCommand AA", "python scripts/v.py -EncodedCommand AA"),
        sr._mask_balanced_prompt_payloads("echo ok", "echo ok"),
        '__SAFE_PROMPT__' in sr._mask_balanced_prompt_payloads('python scripts/v.py --text="ciao"', 'python scripts/v.py --text="ciao"'),
        '__SAFE_PROMPT__' not in sr._mask_balanced_prompt_payloads('python scripts/v.py --text="a\\"(b)"', 'python scripts/v.py --text="a\\"(b)"'),
    )
    assert sr_got == (True, False, False, False, True, False, True, False, True, False, "x", "python scripts/v.py -EncodedCommand AA", "echo ok", True, True)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_target_classifier_and_search_mask() -> None:
    """[C-021][C-024][C-025] Copre target_classifier, target_classifier_helpers e shell_search_mask pure-stdlib."""
    from _internal.nk_hook_gate import shell_search_mask as ssm, target_classifier as tc, target_classifier_helpers as tch

    dummy = Path("C:/nk_dummy_tc")
    got_t3, exp_t3 = _probe_r3_tc_helpers(tch, dummy)
    assert got_t3 == exp_t3
    tc_chk = (
        tc._check_ctx_structural_denial(tc.build_command_context("powershell -c 'powershell -c \"echo 1\"'", max_depth=1))["reason_code"],
        tc._check_ctx_structural_denial(tc.build_command_context('echo "unclosed'))["reason_code"],
        tc._check_ctx_structural_denial(tc.build_command_context("echo 1 | powershell"))["decision"],
        tc._classify_resolved_file_target(dummy / ".wal" / "x.wal", dummy)["decision"],
        tc._classify_resolved_file_target(dummy / "PATCH_NOTES.md", dummy),
        tc._classify_resolved_file_target(dummy / "oracle_holdout" / "x.py", dummy)["decision"],
        tc._classify_resolved_file_target(dummy / "misc.txt", dummy),
        tc._maybe_promote_target_to_cmd("powershell -c echo hi", ""),
        tc._maybe_promote_target_to_cmd("scripts/a.py", ""),
        tc._classify_protected_target("", "powershell -EncodedCommand QQ==", dummy)["decision"],
        tc._classify_protected_target("", "git reset --hard", dummy)["decision"],
        tc._classify_protected_target("", "python scripts/nk_transcript_tools.py oracle-lock freeze; Set-Content .agents/AGENTS.md x", dummy)["decision"],
    )
    assert tc_chk == ("SHELL_UNWRAP_DEPTH_EXCEEDED", "MALFORMED_SHELL_QUOTES", "deny", "deny", {}, "deny", None, ("", "powershell -c echo hi"), ("scripts/a.py", ""), "deny", "deny", "deny")

    for cmd in ('rg "scripts/a.py" NK_Hub/', 'findstr /c:"scripts/a.py" foo.py', 'rg --regexp="NK_SECRET" scripts/', 'git grep -e "NK_KEY" scripts/', 'git log --grep="secret" -n 5', 'Select-String -Pattern "scripts/x" -Path a.py', 'grep -e "pat" -- scripts/a.py'):
        assert "__SAFE_SEARCH_PAT__" in ssm._strip_readonly_search_patterns(cmd), cmd
    for unchanged in ('rg --pre=evil "pat" scripts/', 'rg `whoami` scripts/', 'rg "foo" scripts/ > scripts/out.txt', 'git -c core.fsmonitor=evil status', 'git reset --hard', ""):
        assert ssm._strip_readonly_search_patterns(unchanged) == unchanged, unchanged


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_constants_patterns_and_shell_search_mask() -> None:
    """[C-021] [C-024] Round 2: copre constants_patterns e shell_search_mask."""
    from _internal.nk_hook_gate import constants_patterns as cp
    from _internal.nk_hook_gate import shell_search_mask as ssm

    cp_got = (
        cp.has_win32_2pc_promote_tokens(["&", "win32_2pc_engine.py", "--milestone", "M1", "--promote-staging"]),
        cp.has_win32_2pc_promote_tokens(["rg", "win32_2pc_engine.py", "--promote-staging"]),
        cp._shell_verb_from_tokens([("&", "&", False)], lambda s: s.lower()),
        cp._is_explicit_ps_cmd_or_file("-f:a.ps1"),
        cp._format_ps_payload_tokens([("a", "echo", False), ("b", "{hi}", False)], ""),
        cp.extract_ps_command_payload([("pwsh", "pwsh", False), ("-c:echo", "-c:echo", False), ("1", "1", False)], lambda s: s.lower()),
        cp.has_ps_stdin_flag_tokens([("pwsh", "pwsh", False), ("-File", "-File", False), ("-", "-", False)], lambda s: s.lower()),
        cp.has_ps_stdin_flag_tokens([("bash", "bash", False), ("-", "-", False)], lambda s: s.lower()),
        cp.has_stdin_shell_exec("echo hi | cmd", lambda s: [s], lambda s: [(w, w, False) for w in s.split()], lambda s: s.lower()),
        cp.has_stdin_shell_exec("echo hi || cmd", lambda s: [s], lambda s: [(w, w, False) for w in s.split()], lambda s: s.lower()),
    )
    assert cp_got == (True, False, (-1, ""), True, ("echo {hi}", True), ("echo 1", True), True, False, True, False)

    for masked in ('cmd /c "rg pat a.py"', 'powershell -ep Bypass -c "rg pat a.py"', "rg -A 2 -- pat a.py", "findstr /c pat a.py", "git --git-dir d log -S secret", "git grep -epat a.py"):
        assert "__SAFE_SEARCH_PAT__" in ssm._strip_readonly_search_patterns(masked), masked
    for keep in ("$var pat", "git --exec-path=evil status", "powershell -NoProfile dir", "rg --hostname-bin=evil pat"):
        assert ssm._strip_readonly_search_patterns(keep) == keep, keep


def _probe_r3_inline_helpers(aih: Any, dummy: Path) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    p1: list[str] = []
    s1: set[int] = set()
    p2, _ = aih.extract_python_inline_c_payloads([("&", "&", False), ("py", "py", False), ("-W", "-W", False), ("ignore", "ignore", False), ("-c", "-c", False), ("x=1", "x=1", False)])
    got = (
        aih._norm_py_verb("C:\\Py\\python3w.exe"),
        aih._consume_py_c_flag(["py", "-Bcprint(1)"], 1, p1, s1),
        p1,
        aih.extract_python_inline_c_payloads([]),
        p2,
        aih._literal_str_from_node(ast.parse("Path('scripts/a.py')").body[0].value),
        aih._literal_str_from_node(ast.parse("f(1)").body[0].value),
        aih._is_blocked_appdata_or_locale(Path("C:/Users/u/AppData/Local/nk_hub/x.py"), "appdata/local/nk_hub/x.py"),
        aih._is_non_staged_target_allowed(dummy / "NK Proget" / "Locale" / "A" / "x.py", "NK Proget/Locale/A/x.py", dummy),
        aih._is_non_staged_target_allowed(Path("C:/Users/u/AppData/Local/Temp/safe_out.txt"), "C:/Users/u/AppData/Local/Temp/safe_out.txt", dummy),
        aih._is_non_staged_target_allowed(Path("D:/ext/scratch/ok.py"), "D:/ext/scratch/ok.py", dummy),
        aih._is_anchored_staging_hint("../.staging/a.py"),
        aih._is_anchored_staging_hint("scripts/.staging/a.py"),
        aih._is_anchored_staging_hint(".staging/a.py"),
        aih._deny_dynamic_hint_rule(["nk proget/online/a.py"], "nk proget online")["reason_code"],
        aih._deny_dynamic_hint_rule(["AppData/Local/nk_hub/a.py"], "appdata/local/nk_hub")["decision"],
    )
    exp = ("python3w", True, ["print(1)"], ([], set()), ["x=1"], "scripts/a.py", None, True, False, True, True, False, False, True, "NK_PROGET_ONLINE_READONLY", "deny")
    return got, exp


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_mcp_classifier_and_classifier_redirections() -> None:
    """[C-023] [C-024] Round 2: copre mcp_classifier e classifier_redirections in-memory."""
    from _internal.nk_hook_gate import classifier_redirections as cr
    from _internal.nk_hook_gate import mcp_classifier as mc

    dummy = Path("C:/nk_dummy_r2")
    mc_got = (
        mc._is_mcp_path_key("targetFilePath"),
        mc._is_mcp_path_key("direction"),
        mc._looks_like_mcp_repo_or_fs_path("hello world"),
        mc._looks_like_mcp_repo_or_fs_path("nk proget/locale/app/a.py"),
        mc._extract_mcp_candidate_paths({"a": ["ws://x", {"uri": "file://rel.py"}], "n": None}),
        mc._resolve_eager_mcp_names("", "", "mcp_tavily-mcp_search"),
        mc._resolve_eager_mcp_names("", "", "mcp_custom_tool"),
        mc._is_mcp_gov_or_tensor_target("checkpoint_9.json", []),
        mc._is_mcp_gov_or_tensor_target("x.json", ["nk_tracking", "commit_train"]),
        mc._classify_mcp_tool_call({"ServerName": "firebase", "ToolName": "firebase_get_project", "Arguments": '{"id":"1"}'}, dummy),
        mc._classify_mcp_tool_call({"ServerName": "sentry", "ToolName": "sentry_create_alert", "Arguments": "bad_str"}, dummy)["decision"],
    )
    assert mc_got == (True, False, False, True, ["rel.py"], ("tavily-mcp", "search"), ("custom", "tool"), True, True, {}, "deny")

    cands = cr._extract_candidate_write_targets('Set-Content .staging/z x copy("src.py", dst="scripts/b.py") copyfile("s.py", "scripts/c.py") open(unbalanced ; python -c "x=1" --value skipped --path:scripts/p.py')
    cr_got = (
        cr._looks_like_write_path_candidate("https://example.com/a.py"),
        cr._looks_like_write_path_candidate("System.IO::File"),
        cr._looks_like_write_path_candidate("%LOCALAPPDATA%/nk_hub/x.py"),
        cr._looks_like_write_path_candidate("scripts"),
        cr._extract_path_prefix_arg("-FilePath:scripts/a.py"),
        cr._allowed_py_script_idx([("rg", "rg", False)], dummy),
        "scripts/b.py" in cands and "scripts/c.py" in cands,
        cr._classify_gov_redir_artifact(dummy / "nk_tracking" / "tensor_sessions" / "a.json", ["nk_tracking", "tensor_sessions"], "a.json")["decision"],
        cr._classify_non_redirection_write_targets("Set-Content $dyn x", dummy)["decision"],
        cr._classify_redirection_target_violation("D:/outside_ws/out.log", dummy),
    )
    assert cr_got == (False, False, True, True, "scripts/a.py", None, True, "deny", "deny", None)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_shell_parser_and_ast_sink_guard() -> None:
    """[C-021] [C-022] Round 2: copre shell_parser, ast_sink_guard e ast_inline_helpers pure-stdlib."""
    from _internal.nk_hook_gate import ast_inline_helpers as aih
    from _internal.nk_hook_gate import ast_sink_guard as asg
    from _internal.nk_hook_gate import shell_parser as sp

    got_aih, exp_aih = _probe_r3_inline_helpers(aih, Path("C:/nk_dummy_r3"))
    assert got_aih == exp_aih
    sp_got = (
        sp._extract_redirection_targets_single("cmd 1>&2 a => b -> c >= d"),
        sp._extract_redirection_targets("echo a > scripts/x.py"),
        sp._looks_like_path_token("C:/dir with spaces/a.py"),
        sp._looks_like_path_token(".staging"),
        sp._looks_like_path_token("just words"),
        sp._seg_is_pytest_invocation(["pytest", "t.py"], 0, "pytest"),
        sp._seg_is_pytest_invocation(["python", "scripts/platform_runner.py", "--pytest-isolated"], 0, "python"),
        sp._extract_output_flag_targets_segment("python -O x.py --out:a.txt"),
        sp._extract_archive_targets_segment("Expand-Archive a.zip -DestinationPath .staging/d"),
        sp._extract_archive_targets_segment("tar -xf a.tar"),
    )
    assert sp_got == ([], ["scripts/x.py"], True, True, False, True, True, ["a.txt"], [".staging/d"], ["."])

    tree = ast.parse("from os import popen as op\nfrom logging.handlers import RotatingFileHandler as RFH\nimport zipfile as zf\nwith zf.ZipFile('scripts/a.zip', 'w') as z:\n    z.writestr('x', '1')\nz2 = zf.ZipFile(mode='w')\nRFH('scripts/app.log')")
    sctx = asg.collect_sink_aliases(tree)
    wsym = asg.build_with_symtab(tree, {})
    zip_w_call = tree.body[3].items[0].context_expr
    writestr_call = tree.body[3].body[0].value
    zip_nopath_call = tree.body[4].value
    deny_fn = lambda _t: {"decision": "deny"}
    asg_got = (
        "op" in sctx["os_popen"],
        "rfh" in sctx["log_clss"],
        "z" in wsym,
        asg._extract_mode_kw_or_pos(ast.parse("f(**kw)").body[0].value, 1),
        asg._is_tar_readonly_mode("r:gz"),
        asg.is_archive_ctor_call(zip_w_call, wsym, sctx),
        asg._check_archive_sink_call(zip_nopath_call, "zipfile", "ZipFile", wsym, sctx, deny_fn)["decision"],
        asg._check_archive_sink_call(writestr_call, "writestr", "writestr", wsym, sctx, deny_fn)["decision"],
    )
    assert asg_got == (True, True, True, "__dynamic__", True, True, "deny", "deny")


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_vsr_envelope_renderers_and_routing_helpers() -> None:
    """[C-027] [C-029] Round 2: copre envelope_renderers, routing_helpers e write_intent in-memory."""
    from _internal.vibe_sprint_router import envelope_renderers as er
    from _internal.vibe_sprint_router import routing_helpers as rh
    from _internal.vibe_sprint_router import write_intent as wi

    er_got = (
        er._safe_truncate_slice("ciao `codice lungo fine` ok", 14).count("`") % 2,
        er._split_requirement_clauses("R1: primo R2: secondo; 1) uno 2) due"),
        er._extract_active_v2_requirements({"payload": {"requirements": [{"req_id": "R2", "text": "fa x"}, "semplice"]}}),
        er._extract_active_v2_requirements({"last_summary": "riprendi"}),
        er._cid_from_hook_filename("fastguard_c1.json"),
        er._cid_from_hook_filename("probe_c2.jsonl"),
        er._cid_from_hook_filename("c3_integrity.json"),
        "`" not in er._summarize_eval_text(("a " * 130) + "`coda lunga") or er._summarize_eval_text(("a " * 130) + "`coda lunga").count("`") % 2 == 0,
        er._render_standard_envelope_texts(True, "mode_d", "NK-Ideator", "NK-Arch-Specifier", True, "READONLY_MODE_D_BYPASS", "leggi", ["R1"], "P")[0],
    )
    assert er_got == (0, ["R1: primo", "R2: secondo", "1) uno", "2) due"], ["R2: fa x", "R2: semplice"], ["R1: riprendi"], "c1", "c2", "c3", True, ["Read-Only"])

    rh_got = (
        rh._has_audit_forensic_intent("audit rca scamper"),
        rh._has_audit_forensic_intent("audit rca su router"),
        rh._token_matches_keyword("router", "x " * 9000 + "router"),
        rh._token_matches_keyword("c++", "usa c++ ora", {"c++"}),
        rh._token_matches_keyword("router", "router ok", {"router", "ok"}),
        rh._token_matches_keyword("router", ("xrouter " * 40) + ("x " * 8500) + "router", None, min_sub_len=999),
        rh._compute_kw_points("NK-Agent-Instruction-Forge", "skill.md", False),
        rh._compute_domain_affinity("DOM-04", "audit sicurezza oracle") >= 2,
        len(rh._match_granular_skills("sviluppa endpoint fastapi e componente react typescript")) >= 2,
        wi._has_destructive_shell_command("del scripts\\a.py"),
        wi._has_destructive_shell_command("echo ok; del scripts\\a.py"),
    )
    assert rh_got == (False, True, True, True, True, True, 1, True, True, True, True)


def _probe_r3_stt_helpers(sh: Any) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    vc1: list[str] = []
    cs1: list[str] = []
    txt_raw, bypass_raw = sh._strip_voice_bypass_markers("!raw verifica stato")
    txt_sg, bypass_sg = sh._strip_voice_bypass_markers("salta gate verifica stato")
    txt_no_sg, bypass_no_sg = sh._strip_voice_bypass_markers("come funziona salta gate")
    camel_out = sh._split_glued_camelcase("FastAPI mioModulo", vc1, cs1)
    corr_neg = sh._apply_voice_corrections("modifica a.py. scusa volevo dire spiega tutto", vc1)
    corr_empty = sh._apply_voice_corrections("praticamente spiega", vc1)
    corr_no_after = sh._apply_self_correction_marker("fai x volevo dire   ", "volevo dire", sh._VOICE_CORRECTION_PATTERNS[4][1], vc1)
    corr_keep = sh._choose_self_corrected_text("anzi", "modifica a.py", "bene", "modifica a.py", "")
    corr_long = sh._choose_self_corrected_text("anzi", "uno due tre quattro cinque sei sette otto nove", "poi bene", "uno due tre quattro cinque sei sette otto nove", "")
    got = (
        (txt_raw, bypass_raw), (txt_sg, bypass_sg), (txt_no_sg, bypass_no_sg),
        camel_out, corr_neg, corr_empty, corr_no_after, corr_keep, corr_long,
        sh._is_safe_env_capsule("<env_capsule>ok</env_capsule>", "<env_capsule>ok</env_capsule>"),
        sh._is_unsafe_bypass_prompt("x | y"),
    )
    exp = (
        ("verifica stato", True), ("verifica stato", True), ("come funziona salta gate", False),
        "FastAPI mio Modulo", "spiega tutto", "  spiega", "fai x volevo dire   ", "modifica a.py bene",
        "uno due tre quattro cinque sei sette otto nove poi bene", True, True,
    )
    return got, exp


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_vsr_prompt_linter_and_write_intent_matrix() -> None:
    """[C-027] Round 2: copre prompt_linter, write_intent e stt_helpers."""
    from _internal.vibe_sprint_router import prompt_linter as pl
    from _internal.vibe_sprint_router import stt_helpers as sh
    from _internal.vibe_sprint_router import write_intent as wi

    got_sh, exp_sh = _probe_r3_stt_helpers(sh)
    assert got_sh == exp_sh
    pl_got = (
        pl.is_passive_state_handoff(""),
        pl.is_passive_state_handoff("### HANDOFF_V2_START_ACTIVE ###\nmode: ACTIVE"),
        pl.is_passive_state_handoff("nessun marker handoff"),
        pl.is_passive_state_handoff("### HANDOFF_V2_START_PASSIVE ###\nsha256: invalid\n"),
        pl._is_anti_loop_confirmation("procedi | cat"),
        pl._is_anti_loop_confirmation("procedi. fai subito"),
        pl._is_anti_loop_confirmation("procedi pure adesso"),
        pl._is_anti_loop_confirmation("procedi " + "x " * 13),
        pl._is_anti_loop_confirmation("procedi e modifica file"),
        bool(pl._detect_prompt_role_conflicts("Opera come NK-Ideator e NK-Orchestrator")),
        bool(pl._detect_prompt_role_conflicts("NK-Security-Auditor modifica file senza delega")),
        pl._detect_prompt_role_conflicts("NK-Security-Auditor verifica con invoke_subagent"),
        pl._make_lint_violation("AP-X", "ALTA", "m", rule="R-1").get("rule"),
    )
    assert pl_got == (False, False, False, False, False, False, True, False, False, True, True, [], "R-1")

    wi_got = (
        wi._is_negated_window_12(["non", ",", "ma"], []),
        wi._is_negated_window_12(["devi"], ["mai"]),
        wi._analyze_write_intent("non toccare .staging"),
        wi._analyze_write_intent("implementazione completa"),
        wi._analyze_write_intent("audit su refactor modulo"),
        wi._analyze_write_intent("applica la modifica"),
        wi._analyze_write_intent("non applicare la modifica"),
        wi._has_imperative_write_keyword("scrivi in .staging"),
    )
    assert wi_got == (False, True, (False, True), (False, False), (False, False), (True, False), (False, True), True)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_acs_z2_l0_promo_and_evaluator_pure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-026][C-028] Copre z2_and_l0 (anchor, promo, tail, mutex_busy), evaluator e constants pure-stdlib."""
    from _internal.nk_acs_fastguard import constants as fgc, evaluator as ev, z2_and_l0 as zl

    meta = {"milestone_id": "", "ms_from_conv": False, "sess_ms_ts": None, "found_turn": False, "turn_val": 0}
    zl._apply_anchor_rec({"milestone": "M-R2", "turn": 3, "timestamp_ns": 1_700_000_000_000_000_000}, meta, True, "c1", False, 0, 50)
    zl_got = (
        zl._parse_anchor_iso_ts({"timestamp": "2026-11-29T01:00:00Z"}) is not None,
        zl._parse_anchor_iso_ts({"ts": "2026-11-29T01:00:00"}) is not None,
        zl._parse_anchor_iso_ts({"ts": "bad-iso", "timestamp_ns": 0}),
        zl._allow_anchor_turn({"conversation_id": "c1"}, "c1", True, False, 0),
        zl._allow_anchor_turn({"conversation_id": "other"}, "c1", True, False, 0),
        zl._allow_anchor_turn({"conversation_id": ""}, "c1", False, False, 0),
        meta["milestone_id"], meta["turn_val"], meta["sess_ms_ts"] is not None, fgc._fg_attr("_missing_attr_xyz", "fb"),
    )
    assert zl_got == (True, True, None, True, False, True, "M-R2", 3, True, "fb")

    st = {"last_velocity_delta": 99}
    ev._update_velocity_delta(st, 0, 0)
    d_zero = st["last_velocity_delta"]
    ev._update_velocity_delta(st, 1000, 400)
    out_nat, out_std = ev._format_hook_output("hi", "md", True), ev._format_hook_output("hi", None, False)
    fgc._reconfigure_streams()
    fgc._warn_stderr("t", "a\nb")
    ev_got = (d_zero, st["last_velocity_delta"], st["prev_actual_tokens"], out_nat["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"], out_std, ev._parse_fastguard_args(["--native-contract", "--event=PostInvocation"]))
    assert ev_got == (0, 600, 1000, "md", {"systemMessage": "hi"}, ("PostInvocation", True, None, None, None))

    repo = _make_g2_repo(tmp_path)
    anc_tail = tmp_path / "anc_tail.jsonl"
    anc_tail.write_bytes(b"trunc_prefix\n" + b'{"event":"OTHER"}\n' * 10)
    promo_chk = (
        zl._parse_promo_rec(""), zl._parse_promo_rec("{bad"), zl._parse_promo_rec("[1]"), zl._parse_promo_rec(json.dumps({"event": "OTHER"})),
        zl._parse_promo_rec(json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone": "M-1"})),
        zl._find_promo_ms([], "CUR", None), zl._find_promo_ms([json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone": "M-2"})], "", None),
        zl._find_promo_ms([json.dumps({"event": "2PC_ATOMIC_PROMOTION", "milestone": "M-3", "timestamp": "2026-11-29T12:00:00Z"})], "OLD", None),
        len(zl._read_tail_bytes(str(anc_tail), anc_tail.stat().st_size, 30)) > 0, zl._read_tail_8k(str(tmp_path / "missing_anc.jsonl")),
        zl._is_batch_mutex_busy([str(repo), str(repo)]) in (True, False),
    )
    monkeypatch.setattr(zl, "_fg_attr", lambda _n, _d: (lambda: (None, None)))
    assert (promo_chk, zl._is_batch_mutex_busy([str(repo)])) == ((None, None, None, None, ("M-1", None), "CUR", "M-2", "M-3", True, None, True), False)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_acs_compaction_delegation_and_l0_pure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-026][W_D2] Copre compaction, l0_exempt_rules, state_rmw e fastguard delegation."""
    from _internal.nk_acs_fastguard import compaction as comp, l0_exempt_rules as l0, state_rmw as srw

    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "wd2_fg" / "nk_hooks"))
    st_rst = srw._default_state()
    srw._reset_state_on_compaction(st_rst, 42, new_epoch=2)
    srw_got = (
        st_rst["compaction_epoch"], st_rst["checkpoint_byte_offset"],
        srw._load_state_with_exists(None)[1:], srw._save_state_atomic(None, {}),
        comp.is_subagent_transcript_head.__module__, srw._default_state()["z2_pre_epoch"],
        srw._get_hooks_temp_dir(), l0._is_l0_exempt_fast("modifica"), l0._is_l0_exempt_fast("elimina"),
        l0._is_l0_exempt_fast("procedi"), l0._is_l0_exempt_fast("[3]"),
    )
    assert srw_got == (2, 42, (False, False), (False, "missing_state_path"), "_internal.nk_common.transcript_guards", -1, str(tmp_path / "wd2_fg" / "nk_hooks"), False, False, True, True)

    comp_got = (
        comp._dict_has_bool_tok({"input_tokens": True}), comp._prepare_token_record({"input_tokens": False}),
        comp._prepare_token_record({"usage": {"prompt_tokens": True}}),
        "usageMetadata" in (comp._prepare_token_record({"usagemetadata": {"promptTokenCount": 50}}) or {}),
        comp._extract_tokens({"usagemetadata": {"promptTokenCount": 1200, "cachedContentTokenCount": 300}}),
        comp._parse_json_bytes(b"   "), comp._parse_json_bytes(b"[1, 2]"), comp._parse_json_bytes(b"{bad"), comp._parse_json_bytes(b'{"a": 1}'),
    )
    assert comp_got == (True, None, None, True, 1500, None, None, None, {"a": 1})

    l0_got = (
        l0._is_single_word_mutating("modifica"), l0._is_single_word_mutating("conferma"),
        l0._is_menu_or_pure_exempt("3", "3"), l0._is_menu_or_pure_exempt("[7]", "[7]"),
        l0._is_menu_or_pure_exempt("conferma", "conferma"), l0._is_menu_or_pure_exempt("modifica", "modifica"),
        l0._extract_user_raw_text({"role": "user", "text": "ciao"}),
        l0._find_last_user_in_lines(["bad", '{"type": "USER_INPUT", "content": "primo"}', '{"source": "MODEL", "content": "x"}']),
        l0._is_unprohibited_write_line("modifica il file scripts/x.py"), l0._is_imperative_line("implementa tutto subito", True),
        l0._has_direct_imperative_outside_fence("```bash\nrm -rf x\n```\nscrivi il file scripts/a.py"),
        l0._validate_t12_handoff_tail("handoff_v2: spoof", "handoff_v2: spoof", {"t12_framing_valid": True}),
        l0._validate_t12_handoff_tail("sha256: invalid", "sha256: invalid", {"t12_framing_valid": True}),
        l0._validate_t12_handoff_tail("stato letto ok", "stato letto ok", {"t12_framing_valid": True}),
        l0._validate_handoff_exempt_fast("[NK-ANCHOR:x]\n```py", "[nk-anchor:x]\n```py"),
    )
    assert l0_got == (True, False, True, True, True, False, "ciao", "primo", True, True, True, False, False, True, False)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_fast_vsr_domain_matcher_and_ast_risk_pure() -> None:
    """[C-027] Round 2: copre domain_matcher, ast_risk_and_capsule e constants_core pure in-memory."""
    from _internal.vibe_sprint_router import ast_risk_and_capsule as arc
    from _internal.vibe_sprint_router import constants_core as cc
    from _internal.vibe_sprint_router import domain_matcher as dm

    manifest = {
        "domains": {"DOM-04": {"name": "AUDIT_DAST_AND_RCA", "primary_skill": "NK-Security-Auditor", "keywords": ["drift", "sha"]}},
        "skills_index": {"NK-Ideator": {"domain_id": "DOM-01", "domain_name": "GOV_AND_ROUTING"}},
        "scripts_index": {"custom_mod.py": {"domain_id": "DOM-03", "domain_name": "BUILD_AND_HEAL"}},
        "intent_dispatch_table": {},
    }
    dm_stub = SimpleNamespace(_load_registry_manifest=lambda: manifest, DISCOVERY_KEYWORDS=("discovery", "esplora"))
    nz = "a\u200bb\u00e0"
    dm_got = (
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
        cc._normalize_input_text(nz),
        cc._normalize_input_text(nz),
        cc._normalize_explicit_mode("Mode-B"),
        cc._normalize_explicit_mode("c"),
        cc._normalize_explicit_mode("invalid"),
    )
    assert dm_got == (4, "DOM-03", "NK-Security-Auditor", "NK-Ideator", "DOM-03", "DOM-04", "DOM-04", "DOM-04", "DOM-02", "DOM-03", "abà", "abà", "mode_b", "mode_c", None)

    arc_stub = SimpleNamespace(MODE_C_MAX_LOC=150)
    arc_got = (
        arc.diff_changed_lines_impl(["a", "b"], ["a", "c", "d"]),
        arc.compute_ast_risk_score_impl(arc_stub, "line\n" * 20, "readme.md")["recommended_mode"],
        arc.compute_ast_risk_score_impl(arc_stub, "def broken(:\n", "bad.py")["recommended_mode"],
        arc.compute_ast_risk_score_impl(arc_stub, "import os\nclass A:\n    def f(self, x):\n        if x:\n            for y in x:\n                return y\n", "ok.py")["max_depth"],
    )
    assert arc_got == (2, "mode_c", "mode_a", 4)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_turbo_policy_searchdir_and_mcp_allow_deny(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-075] Verifica turbo_policy_guard, SearchDirectory/DirectoryPath, git/cmd bypass e mcp_classifier."""
    from _internal.nk_hook_gate import mcp_classifier as mc, turbo_policy_guard as tpg

    repo = _make_g2_repo(tmp_path)
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "gov_secret.key"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("NK_POLICY_MODE", "enforce")
    (tmp_path / "gov_secret.key").write_bytes(b"k" * 32)
    (tmp_path / ".gemini" / "antigravity" / "mcp_config.json").parent.mkdir(parents=True, exist_ok=True)
    gemini_file = str(tmp_path / ".gemini" / "antigravity" / "mcp_config.json")

    mc_chk = (
        len(mc._SOVEREIGN_MCP_TOOLS), mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {}}, repo),
        mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_unknown_tool", "Arguments": {}}, repo)["reason_code"],
        mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {"path": "foo.py:ads"}}, repo)["decision"],
        tpg.is_sensitive_read_target(gemini_file, repo),
        tpg.check_readonly_tool_confidentiality("read_file", {"Path": gemini_file}, repo)["decision"],
        tpg.check_readonly_tool_confidentiality("read_file", {"Path": str(tmp_path / "gov_secret.key")}, repo)["decision"],
        tpg.check_shell_confidentiality_and_turbo(f'type "{gemini_file}"', repo)["decision"],
        tpg.check_readonly_tool_confidentiality("read_file", {"Path": str(repo / "scripts" / "x.py")}, repo),
    )
    assert mc_chk == (8, {}, "MCP_SOVEREIGN_UNKNOWN_TOOL", "deny", True, "deny", "deny", "deny", None)

    sd_chk = (
        _tpg_reason(tpg.check_readonly_tool_confidentiality("find_by_name", {"SearchDirectory": str(repo / "nk_tracking" / "oracle_holdout")}, repo)),
        _tpg_reason(tpg.check_readonly_tool_confidentiality("grep_search", {"search_directory": "~/.gemini/"}, repo)),
        _tpg_reason(tpg.check_readonly_tool_confidentiality("list_dir", {"DirectoryPath": str(repo / "nk_tracking" / "oracle_holdout")}, repo)),
        tpg.check_readonly_tool_confidentiality("find_by_name", {"SearchDirectory": str(repo / "scripts")}, repo),
        tpg.check_readonly_tool_confidentiality("find_by_name", {"SearchDirectory": "~/.gemini/antigravity/brain/cid_ok"}, repo),
    )
    sh_chk = (
        _tpg_reason(tpg.check_shell_confidentiality_and_turbo("git -C repo push origin main", repo)),
        _tpg_reason(tpg.check_shell_confidentiality_and_turbo("git branch -D feat", repo)),
        tpg.check_shell_confidentiality_and_turbo("git branch -d feat", repo),
        _tpg_reason(tpg.check_shell_confidentiality_and_turbo("git branch -d -f feat", repo)),
        _tpg_reason(tpg.check_shell_confidentiality_and_turbo("python scripts/platform_runner.py --cmd=whoami", repo)),
        _tpg_reason(tpg.check_shell_confidentiality_and_turbo("Remove-Item -Path:D:/outside_dir -Recurse", repo)),
        tpg.check_shell_confidentiality_and_turbo("Remove-Item -Recurse:$false D:/outside_dir", repo),
        tpg.check_shell_confidentiality_and_turbo('rg "oracle_holdout" scripts/', repo),
        tpg.check_shell_confidentiality_and_turbo('powershell -NoProfile -Command "echo curl"', repo),
    )
    assert (sd_chk, sh_chk) == (
        ("EX06_READ_DENIED", "EX06_READ_DENIED", "EX06_READ_DENIED", None, None),
        ("TURBO_GIT_DENIED", "TURBO_GIT_DENIED", None, "TURBO_GIT_DENIED", "TURBO_PLATFORM_CMD_DENIED", "TURBO_OOW_DELETE_DENIED", None, None, None),
    )


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_write_gate_and_shell_cases(tmp_path: Path) -> None:
    """[C-076] Matrice compatta write_gate, target_classifier, redirections, shell_ast_paths e l0_exempt."""
    from _internal.nk_acs_fastguard import l0_exempt_rules as ler
    from _internal.nk_hook_gate import target_classifier as tc, write_gate as wg

    repo = _make_g2_repo(tmp_path)
    wr_res = [wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": str(repo / p)}}, repo, False, "", "", "").get("decision", "allow") for p in ("tests/a.py:hidden", ".staging/scripts/a.py")]
    tc_res = [
        tc._classify_protected_target(str(repo.parent / "NK Proget" / "Online" / "app.py"), "", repo)["decision"],
        tc._classify_protected_target("", "Set-Content .agents/AGENTS.md evil", repo)["decision"],
        tc._classify_protected_target("", 'python -m pytest "G:/Il mio Drive/Antigravity/NK_Hub/tests"', repo)["decision"],
    ]
    l0_res = [ler._is_l0_exempt_fast("avvia nk hub"), ler._is_l0_exempt_fast("Refactor token_broker.py with new queue")]
    assert (wr_res, tc_res, l0_res) == (["deny", "allow"], ["deny", "deny", "deny"], [True, False])


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_stop_evidence_queue_z3_and_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[C-076] Copre stop_evidence_cli: fail-closed, coda+grant->continue, _is_fastguard_z3_active e retry cap."""
    from _internal.nk_common import autonomous_queue as aq, session_grant_store as sgs
    from _internal.nk_hook_gate import stop_evidence_cli as sec

    repo = _make_g2_repo(tmp_path)
    hooks_dir = tmp_path / "nk_hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    key_p = tmp_path / "somega_hmac.key"
    key_p.write_bytes(b"q" * 32)
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))

    ok_tp, _, _ = sec._verify_stop_evidence(None, "CONVERGED_OPTIMAL", "cid_somega_1", {"verifiedExitZero": True}, repo, lambda _p: False, lambda _p: "")
    assert ok_tp is False
    args = SimpleNamespace(project_root=str(repo), shadow=False, enforce_stop=True, native_contract=True, event="Stop")
    sec._handle_stop_evidence_cli(args, "cid_somega_1", {"content": "Status CONVERGED_OPTIMAL"}, False)
    assert json.loads(capsys.readouterr().out)["decision"] == "continue"

    cid = "cid_queue_2"
    sgs.issue_session_grant(repo, cid, "a" * 64, "a" * 64, max_promotions=3, key_path=key_p)
    aq.save_queue_state(repo, {"queue_id": "q1", "conv_id": cid, "active_wave": "W5", "status": "RUNNING", "pending_lanes": ["lane_b"], "completed_lanes": []}, key_path=key_p)
    (hooks_dir / f"fastguard_{cid}.json").write_text(json.dumps({"compaction_epoch": 1, "is_z3": False}), encoding="utf-8")
    sec._handle_stop_evidence_cli(args, cid, {"content": "Batch step done."}, False)
    out_cont = json.loads(capsys.readouterr().out)
    assert out_cont["decision"] == "continue" and "[S-OMEGA-QUEUE]" in out_cont["reason"]

    (hooks_dir / f"stop_retry_{cid}.json").write_text(json.dumps({"count": sec._MAX_STOP_RETRIES}), encoding="utf-8")
    sec._handle_stop_evidence_cli(args, cid, {"content": "Status CONVERGED_OPTIMAL"}, False)
    out_cap = json.loads(capsys.readouterr().out)
    assert out_cap["decision"] == "allow" and "stop_retry cap=" in out_cap["reason"]

    z3_hits = (
        sec._is_fastguard_z3_active(tmp_path, "c_none", lambda _p: None, repo),
        sec._is_fastguard_z3_active(tmp_path, "c_z3", lambda _p: {"is_z3": True}, repo),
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
    assert (z3_hits, sh_calls, rt_cap.exists()) == ((False, True, True, True, True, False), ["c_sh"], False)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_evidence_mcp_hmac_and_tally(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica ricevute HMAC MCP firmate in evidence_and_ears e mcp_receipt_tally senza fidarsi dei details spoofati."""
    from _internal.nk_common.report_signing import sign_report_payload
    from _internal.nk_compliance_checker.mcp_receipt_tally import _tally_sovereign_mcp_call
    from _internal.nk_transcript_tools.evidence_and_ears import check_evidence

    repo = _make_g2_repo(tmp_path)
    kp = tmp_path / "mcp_hmac.key"
    kp.write_bytes(b"m" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))

    receipt = sign_report_payload(
        "mcp",
        {"tool_name": "nk_promote_and_refreeze", "status": "OK", "exit_code": 0, "passed": True, "details": {"ast_guard_validator": "ok", "win32_2pc_engine": "ok", "verdict": "CONVERGED_OPTIMAL"}},
        repo,
    )
    tp = tmp_path / "tp_mcp.jsonl"
    rec_rows = (
        json.dumps({"type": "USER_INPUT", "content": "Run promotion"}),
        json.dumps({"type": "TOOL_CALL", "toolName": "call_mcp_tool", "toolCallId": "tc1", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_promote_and_refreeze"}}),
        json.dumps({"type": "TOOL_RESULT", "toolCallId": "tc1", "output": json.dumps(receipt)}),
    )
    tp.write_text("\n".join(rec_rows) + "\n", encoding="utf-8")
    ev_ok, code_ok = check_evidence(tp, "CONVERGED_OPTIMAL verified exit_code: 0", repo_root=repo)
    assert (code_ok, ev_ok["verified_exit_zero"], ev_ok["passed"]) == (0, True, True)

    bad_rec = dict(receipt, exit_code=1)
    bad_rows = (
        json.dumps({"type": "TOOL_CALL", "toolName": "call_mcp_tool", "toolCallId": "tc2", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_promote_and_refreeze"}}),
        json.dumps({"type": "TOOL_RESULT", "toolCallId": "tc2", "output": json.dumps(bad_rec)}),
    )
    tp.write_text("\n".join(bad_rows) + "\n", encoding="utf-8")
    ev_bad, code_bad = check_evidence(tp, "CONVERGED_OPTIMAL", repo_root=repo)
    assert (code_bad, ev_bad["verified_exit_zero"]) == (1, False)

    counters_ok = {"ast_guard_executed": False, "win32_2pc_executed": False, "saw_converged_optimal": False}
    tally_ok = _tally_sovereign_mcp_call(counters_ok, "call_mcp_tool", {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_promote_and_refreeze"}, json.dumps(receipt), repo_root=repo)
    assert (tally_ok, counters_ok["ast_guard_executed"], counters_ok["win32_2pc_executed"], counters_ok["saw_converged_optimal"]) == (True, False, True, False)

    rec_ast = sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "OK", "exit_code": 0, "details": {"action": "ast_guard"}}, repo)
    rec_rsi = sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "OK", "exit_code": 0, "details": {"action": "rsi_convergence", "result": {"status": "CONVERGED_OPTIMAL"}}}, repo)
    assert _tally_sovereign_mcp_call(counters_ok, "call_mcp_tool", {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_verify_nvme"}, json.dumps(rec_ast), repo_root=repo) is True
    assert _tally_sovereign_mcp_call(counters_ok, "call_mcp_tool", {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_verify_nvme"}, json.dumps(rec_rsi), repo_root=repo) is True
    assert (counters_ok["ast_guard_executed"], counters_ok["saw_converged_optimal"]) == (True, True)

    counters_bad = {"ast_guard_executed": False, "win32_2pc_executed": False, "saw_converged_optimal": False}
    tally_bad = _tally_sovereign_mcp_call(counters_bad, "call_mcp_tool", {"ServerName": "nk-sovereign-mcp"}, json.dumps(bad_rec), repo_root=repo)
    assert (tally_bad, counters_bad["win32_2pc_executed"]) == (False, False)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_z2_defer_l0_hmac_and_session_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verifica latch Z2 differito per-conversazione, rigetto manomissione L0 HMAC e session-start fast-stat."""
    from _internal.nk_acs_fastguard import z2_and_l0 as z2
    from _internal.nk_common.autonomous_queue import resolve_queue_path
    from _internal.nk_hook_gate import cli_dispatch as cd

    repo = _make_g2_repo(tmp_path)
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    key_p = tmp_path / "z2_hmac.key"
    key_p.write_bytes(b"z" * 32)
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setattr(z2, "_SCRIPT_DIR", str(repo / "scripts"))
    monkeypatch.setattr(z2, "_WORKSPACE_ROOT", str(repo))
    monkeypatch.setattr(z2, "_is_batch_mutex_busy", lambda _roots: True)
    for fg_name in ("nk_acs_fastguard", "scripts.nk_acs_fastguard"):
        if (fg_mod := sys.modules.get(fg_name)) is not None:
            monkeypatch.setattr(fg_mod, "_is_batch_mutex_busy", lambda _roots: True, raising=False)

    tp = tmp_path / "tp_z2.jsonl"
    tp.write_text('{"type": "USER_INPUT", "content": "hi"}\n', encoding="utf-8")
    z2._maybe_spawn_z2([str(repo)], str(tp), "cid_z2_defer", {}, {"compaction_epoch": 2})
    latch = resolve_queue_path(repo).parent / "deferred_z2_cid_z2_defer.json"
    assert latch.is_file() and json.loads(latch.read_text(encoding="utf-8"))["conv_id"] == "cid_z2_defer"

    gate_f = tmp_path / "l0_gate_cid_z2_defer.json"
    prompt_sha = "b" * 64
    signed = z2.write_signed_l0_gate(str(gate_f), {"turn_prompt_sha256": prompt_sha}, repo_root=str(repo), conv_id="cid_z2_defer", key_path=str(key_p))
    assert z2._gate_file_matches(str(gate_f), prompt_sha, conv_id="cid_z2_defer", repo_root=str(repo), key_path=str(key_p)) is True
    gate_f.write_text(json.dumps(dict(signed, extra_tamper=1)), encoding="utf-8")
    assert z2._gate_file_matches(str(gate_f), prompt_sha, conv_id="cid_z2_defer", repo_root=str(repo), key_path=str(key_p)) is False

    cd._handle_session_start(SimpleNamespace(project_root=str(repo), native_contract=False), "cid_z2_defer", {})
    ss_out = json.loads(capsys.readouterr().out)
    assert ss_out["status"] == "OK" and "fast_stat" in ss_out


def _tpg_reason(res: Any) -> Any:
    return res.get("reason_code") if isinstance(res, dict) else None


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_turbo_policy_guard_paths_and_write_denials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA] Uccide mutanti _expand_sensitive_path, _is_always_denied_external_path e strict_external."""
    from _internal.nk_hook_gate import turbo_policy_guard as tpg

    repo = _make_g2_repo(tmp_path)
    home = tmp_path / "home_u"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "loc_u"))
    monkeypatch.setenv("TEMP", str(tmp_path / "tmp_u"))
    exp_home = os.path.expanduser("~")
    expanded = [tpg._expand_sensitive_path(x) for x in ("", "~", "~/a", "~\\a", "$HOME/.gemini", "%USERPROFILE%/.gemini", "%LOCALAPPDATA%/nk_hub", "%TEMP%/x")]
    got_exp = [expanded[0], expanded[1], expanded[2].startswith(exp_home), expanded[3].startswith(exp_home), str(home) in expanded[4], str(home) in expanded[5], "loc_u" in expanded[6], "tmp_u" in expanded[7]]
    assert got_exp == ["", exp_home, True, True, True, True, True, True]

    sens = [tpg.is_sensitive_read_target(p, repo) for p in ("", "~/.gemini/settings.json", "nk_tracking/oracle_holdout/x.json")]
    den_codes = [_tpg_reason(tpg._is_always_denied_external_path(p)) for p in (Path("C:/Windows/System32/cmd.exe"), Path("C:/Program Files/app/x.txt"), tmp_path / ".ssh" / "id_rsa", tmp_path / ".aws" / "credentials", tmp_path / "nk_hooks" / "state.json")]
    outside = Path("D:/outside_non_temp/evil.txt")
    outside_brain = Path("D:/outside_non_temp/.gemini/antigravity/brain/cid_ok/plan.md")
    brain_other = home / ".gemini/antigravity/brain/other_cid/plan.md"
    brain_same = home / ".gemini/antigravity/brain/cid_ok/plan.md"
    ext_res = [
        tpg.is_out_of_workspace_write_denied(outside, repo, "cid_ok", False),
        _tpg_reason(tpg.is_out_of_workspace_write_denied(outside, repo, "cid_ok", True)),
        _tpg_reason(tpg.is_out_of_workspace_write_denied(outside_brain, repo, "cid_ok", True)),
        tpg.is_sensitive_read_target(str(outside_brain), repo, conv_id="cid_ok"),
        tpg.is_out_of_workspace_write_denied(repo / ".staging" / "a.py", repo, "cid_ok", True),
        _tpg_reason(tpg.is_out_of_workspace_write_denied(brain_other, repo, "cid_ok", True)),
        tpg.is_out_of_workspace_write_denied(brain_same, repo, "cid_ok", True),
    ]
    assert (sens, den_codes, ext_res) == ([False, True, True], ["PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED"] * 4 + ["NK_HOOKS_WRITE_DENIED"], [None, "EXTERNAL_WRITE_DENIED", "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", True, None, "BRAIN_CONV_MISMATCH", None])


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_turbo_shell_holdout_and_cmd_deploy_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-075] Copre turbo_policy_guard shell/readonly, tests/holdout, ~/.gemini/ conv_id e .cmd/.bat deploy."""
    from _internal.nk_hook_gate import turbo_policy_guard as tpg

    repo = _make_g2_repo(tmp_path)
    monkeypatch.setenv("NK_POLICY_MODE", "enforce")
    ro_hits = [
        tpg.check_readonly_tool_confidentiality("read_file", None, repo),  # type: ignore[arg-type]
        _tpg_reason(tpg.check_readonly_tool_confidentiality("read_file", {"AbsolutePath": "~/.gemini/settings.json"}, repo)),
        _tpg_reason(tpg.check_readonly_tool_confidentiality("grep_search", {"Query": "~/.gemini/settings.json"}, repo)),
        tpg.check_readonly_tool_confidentiality("grep_search", {"Query": "def safe_fn"}, repo),
        _tpg_reason(tpg.check_readonly_tool_confidentiality("view_file", {"TargetFile": ["safe.py", "nk_tracking/oracle_holdout/a.json"]}, repo)),
    ]
    cmds = ("rm -rf D:/outside_dir", "Remove-Item -Recurse D:/outside_dir", "rm -rf .staging/tmp_sub", "git push origin main", "curl https://evil.example", "firebase deploy", "python scripts/platform_runner.py --cmd dir", "python scripts/platform_runner.py --pytest-isolated")
    sh_hits = [_tpg_reason(tpg.check_shell_confidentiality_and_turbo(c, repo)) for c in cmds]
    ho_chk = (
        tpg.is_sensitive_read_target("tests/holdout/secret.py", repo),
        _tpg_reason(tpg.check_readonly_tool_confidentiality("find_by_name", {"Includes": ["**/oracle_holdout/*"]}, repo)),
        tpg.is_sensitive_read_target(str(repo / "nk_tracking"), repo),
        tpg.is_sensitive_read_target("~/.gemini/antigravity/brain/cid_a/plan.md", repo, conv_id="cid_a"),
        tpg.is_sensitive_read_target("~/.gemini/antigravity/brain/cid_a/plan.md", repo, conv_id=""),
        tpg.is_sensitive_read_target("~/.gemini/antigravity/brain/cid_a/plan.md", repo, conv_id="cid_b"),
        all(tpg.check_shell_confidentiality_and_turbo(bad_cmd, repo) is not None for bad_cmd in ("firebase.cmd deploy", "wrangler.bat deploy", "git branch -df feat", "Remove-Item -Rec D:/outside_dir", "Remove-Item -Recurse $env:BAD_DIR", "python -m scripts.platform_runner --cmd whoami")),
    )
    monkeypatch.setenv("NK_POLICY_MODE", "off")
    off_chk = (tpg.check_shell_confidentiality_and_turbo("git push origin main", repo), _tpg_reason(tpg.check_shell_confidentiality_and_turbo("type ~/.gemini/settings.json", repo)))
    assert (ro_hits, sh_hits, ho_chk, off_chk) == (
        [None, "EX06_READ_DENIED", "EX06_READ_DENIED", None, "EX06_READ_DENIED"],
        ["TURBO_OOW_DELETE_DENIED", "TURBO_OOW_DELETE_DENIED", None, "TURBO_GIT_DENIED", "TURBO_EXFIL_DENIED", "TURBO_DEPLOY_DENIED", "TURBO_PLATFORM_CMD_DENIED", None],
        (True, "EX06_READ_DENIED", True, False, True, True, True),
        (None, "EX06_READ_DENIED"),
    )


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_mcp_receipt_tally_all_targets_and_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA] Copre tutti i rami mcp_receipt_tally, resolvers/markers ed evidence_and_ears."""
    from _internal.nk_common.report_signing import sign_report_payload
    from _internal.nk_compliance_checker import mcp_receipt_tally as mrt
    from _internal.nk_transcript_tools import evidence_and_ears as ee

    repo = _make_g2_repo(tmp_path)
    kp = tmp_path / "mrt.key"
    kp.write_bytes(b"k" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))

    rec_boot = sign_report_payload("mcp", {"tool_name": "nk_preflight_status", "status": "OK", "exit_code": 0, "details": {"bootstrap": "ok"}}, repo)
    rec_rsi = sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "OK", "exit_code": 0, "details": {"action": "rsi_convergence", "result": {"status": "CONVERGED_OPTIMAL"}}}, repo)
    wrapped_out = json.dumps({"content": [{"type": "text", "text": f"OK prefix {json.dumps(rec_rsi)}"}]})
    c = {"ast_guard_executed": False, "win32_2pc_executed": False, "healing_loop_executed": False, "bootstrap_executed": False, "saw_converged_optimal": False}
    ok_b = mrt._tally_sovereign_mcp_call(c, "mcp_nk-gate_nk-sovereign-mcp_nk_preflight_status", {}, json.dumps(rec_boot), repo_root=repo)
    ok_r = mrt._tally_sovereign_mcp_call(c, "call_mcp_tool", {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_verify_nvme"}, wrapped_out, repo_root=repo)
    assert (mrt.is_sovereign_mcp_tool("mcp_nk-sovereign-mcp_nk_verify_nvme"), mrt.is_sovereign_mcp_tool("read_file"), mrt.extract_mcp_receipt_json(""), ok_b, ok_r, c["bootstrap_executed"], c["healing_loop_executed"], c["saw_converged_optimal"]) == (True, False, None, True, True, True, True, True)

    bad_bool_ec = sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "OK", "exit_code": True}, repo)
    bad_status = sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "DENIED", "exit_code": 0}, repo)
    bad_passed = sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "OK", "exit_code": 0, "passed": False}, repo)
    tamp_sig = {**rec_boot, "status": "DENIED"}
    assert [mrt._tally_sovereign_mcp_call({}, "call_mcp_tool", {"ServerName": "nk-sovereign-mcp"}, bad, repo_root=repo) for bad in (json.dumps(bad_bool_ec), json.dumps(bad_status), json.dumps(bad_passed), json.dumps(tamp_sig), "not json")] == [False] * 5

    res_chk = (
        [mrt._resolve_sovereign_mcp_tool_name("call_mcp_tool", {"ToolName": "nk_verify_nvme"}, {}), mrt._resolve_sovereign_mcp_tool_name("mcp_nk-sovereign-mcp_nk_lane_ops", {}, {}), mrt._resolve_sovereign_mcp_tool_name("other_tool", {}, {"tool_name": "nk_verify_nvme"})],
        [mrt._has_converged_optimal_marker({"status": "CONVERGED_OPTIMAL"}), mrt._has_converged_optimal_marker({"details": "done CONVERGED_OPTIMAL"}), mrt._has_converged_optimal_marker({"details": {"note": "CONVERGED_OPTIMAL"}}), mrt._has_converged_optimal_marker({"tool_name": "nk_verify_nvme", "details": {"action": "rsi_convergence", "result": {"status": "CONVERGED_OPTIMAL"}}})],
        mrt.extract_mcp_receipt_json("bad {x} text"), ee._classify_mcp_targets(None, "custom", {}),
    )
    bad_rec = sign_report_payload("mcp", {"tool_name": "nk_verify_nvme", "status": "ERROR", "exit_code": 2}, repo)
    fail_res = ee._evaluate_sovereign_mcp_event({"output_text": json.dumps(bad_rec), "corr_tool": "call_mcp_tool", "corr_args": {"ServerName": "nk-sovereign-mcp"}}, repo, None)
    assert (res_chk, fail_res[0], fail_res[2]) == ((["", "", "nk_verify_nvme"], [False, False, False, True], None, ["custom"]), True, 2)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_evidence_and_ears_fsm_and_mcp_classifier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA] Copre evidence_and_ears FSM (run_command + MCP HMAC) e mcp_classifier lane/staging."""
    from _internal.nk_common.report_signing import sign_report_payload
    from _internal.nk_hook_gate import mcp_classifier as mc
    from _internal.nk_transcript_tools import evidence_and_ears as ee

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
    assert (rc_pass, ev_pass["verified_exit_zero"], ev_pass["target_states"]["ast_guard_validator"]["runs"]) == (0, True, 3)

    ev_claim_fail, rc_cf = ee.check_evidence(None, "100% PASSED", repo_root=repo)
    assert (rc_cf, ev_claim_fail["passed"]) == (1, False)

    reg_ok = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "register", "lane_id": "l1", "owner_cid": "cid_1"}}, repo, conv_id="cid_1")
    reg_bad = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "register", "lane_id": "l1", "owner_cid": "cid_other"}}, repo, conv_id="cid_1")
    claim_ok = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "claim", "lane_id": "l1", "child_cid": "cid_1"}}, repo, conv_id="cid_1")
    stg_den = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_staging_and_scribe", "Arguments": {"action": "registry_sync", "target": str(repo / "scripts" / "a.py")}}, repo, conv_id="cid_1")
    dual_den = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {"conversation_id": "cid_a", "conv_id": "cid_b"}}, repo, conv_id="cid_a")
    reg_canon_ok = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "lane-register", "lane_id": "l1", "owner_cid": "cid_1"}}, repo, conv_id="cid_1")
    reg_nest_bad = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "lane-register", "lane_id": "l1", "input": {"owner_cid": "cid_other"}}}, repo, conv_id="cid_1")
    claim_canon_ok = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "lane-claim", "lane_id": "l1", "child_cid": "cid_1"}}, repo, conv_id="cid_1")
    desync_bad = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"op": "register", "action": "lane-release", "lane_id": "l1", "owner_cid": "cid_1"}}, repo, conv_id="cid_1")
    assert (reg_ok, reg_bad.get("reason_code"), claim_ok, stg_den.get("decision"), dual_den.get("decision"), dual_den.get("reason_code")) == ({}, "LANE_OWNERSHIP_DENIED", {}, "deny", "deny", "CONVERSATION_ID_MISMATCH")
    assert (reg_canon_ok, reg_nest_bad.get("reason_code"), claim_canon_ok, desync_bad.get("reason_code")) == ({}, "LANE_OWNERSHIP_DENIED", {}, "LANE_OWNERSHIP_DENIED")


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_z2_anchor_promo_and_l0_grant_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA v1.1] Copre anchor promo, _maybe_spawn_z2 live, L0 confirm e _maybe_grant_on_confirm_turn."""
    from _internal.nk_acs_fastguard import z2_and_l0 as z2

    repo = _make_g2_repo(tmp_path)
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    sess_dir = repo / "nk_tracking" / "sessions" / "cid_anc_1"
    sess_dir.mkdir(parents=True, exist_ok=True)
    (sess_dir / "session_anchor.jsonl").write_text(json.dumps({"milestone_id": "NK-ACS-AUTO", "turn": 3, "ts": "2026-11-29T10:00:00Z"}) + "\n", encoding="utf-8")
    promo_rec = {"event": "2PC_ATOMIC_PROMOTION", "milestone_id": "NK-GEN-6.0.0", "timestamp_ns": 1_750_000_000_000_000_000}
    (repo / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text(json.dumps(promo_rec) + "\n", encoding="utf-8")

    ms, turn_v = z2._read_anchor_meta([str(repo)], {}, conv_id="cid_anc_1", default_turn=0)
    ts_bad = z2._parse_anchor_iso_ts({"ts": "not-iso", "timestamp_ns": 1_750_000_000_000_000_000})
    monkeypatch.setattr(z2, "_SCRIPT_DIR", str(repo / "scripts"))
    monkeypatch.setattr(z2, "_WORKSPACE_ROOT", str(repo))
    monkeypatch.setattr(z2, "_is_batch_mutex_busy", lambda _r: False)
    monkeypatch.setattr(z2, "_has_active_wal", lambda _r: False)
    spawned: list[list[str]] = []
    monkeypatch.setattr(z2.subprocess, "Popen", lambda cmd, **kw: spawned.append(list(cmd)) or SimpleNamespace(pid=1))
    tp = tmp_path / "tp_live.jsonl"
    tp.write_text('{"type": "USER_INPUT"}\n', encoding="utf-8")
    z2._maybe_spawn_z2([str(repo)], str(tp), "cid_anc_1", {}, {"compaction_epoch": 1, "z2_last_spawn_epoch": 1, "z2_last_spawn_ts": time.time()}, cooldown_s=60.0)
    z2._maybe_spawn_z2([str(repo)], str(tp), "cid_anc_1", {}, {"compaction_epoch": 2}, cooldown_s=60.0)
    assert (len(spawned), ms, turn_v, ts_bad is not None, "NK-GEN-6.0.0" in spawned[0]) == (1, "NK-GEN-6.0.0", 3, True, True)

    wg_repo = _make_g2_repo(tmp_path / "wg_l0")
    empty_tp = tmp_path / "empty_tp_l0.jsonl"
    empty_tp.write_text("", encoding="utf-8")
    tp_prev = tmp_path / "tp_prev_l0.jsonl"
    _append_jsonl(tp_prev, {"type": "USER_INPUT", "content": "modifica scripts/z.py"}, {"type": "USER_INPUT", "content": "procedi"})
    prev_sha = z2._read_prev_non_confirm_sha(str(tp_prev))
    assert (z2._is_user_l0_confirmation("procedi!"), z2._is_user_l0_confirmation("implementa feature"), z2._read_prev_non_confirm_sha(str(tmp_path / "missing_tp_l0.jsonl")), z2._read_prev_non_confirm_sha(str(empty_tp)), len(prev_sha)) == (True, False, "", "", 64)

    hk_l0, l0_k = tmp_path / "hk_l0_conf", tmp_path / "l0_conf.key"
    hk_l0.mkdir()
    l0_k.write_bytes(b"z" * 32)
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(l0_k))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(l0_k))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp_l0_conf"))
    z2.write_signed_l0_gate(str(hk_l0 / "l0_gate_cid_l0c.json"), {"turn_prompt_sha256": prev_sha, "fsm_state": "AWAIT_CONFIRM"}, repo_root=str(wg_repo), conv_id="cid_l0c", key_path=str(l0_k))
    st_l0: Dict[str, Any] = {}
    z2._handle_verified_l0_gate({"fsm_state": "AWAIT_CONFIRM"}, str(wg_repo), "cid_l0c", prev_sha, st_l0)
    pend_before = st_l0["l0_pending_confirm_sha"]
    z2._maybe_grant_on_confirm_turn(str(tp_prev), str(hk_l0), "cid_l0c", str(wg_repo), "procedi", st_l0)
    pend_after = st_l0["l0_pending_confirm_sha"]
    z2._handle_verified_l0_gate({"fsm_state": "CONFIRMED"}, str(wg_repo), "cid_l0c2", prev_sha, st_l0)
    assert (pend_before, pend_after, st_l0["l0_pending_confirm_sha"]) == (prev_sha, "", "")


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_stop_evidence_tokens_anchor_and_idle_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    got = [tok_res, se._stop_load_idle_thresholds(repo), se._stop_read_tokens_and_epoch(tp, "cid_se"), se._stop_read_anchor_meta([repo], {}, "cid_se", default_turn=0), len(spawned), (hooks_dir / "stop_ckpt_cid_se.json").is_file()]
    assert got == [[150, 42, None], (50, 10), (150, 2, 1), ("NK-GEN-6.0", 2), 1, True]


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_mcp_classifier_readonly_lex_and_sovereign(tmp_path: Path) -> None:
    """[C-075] Copre rami mcp_classifier su eager, readonly, JSON string args, escape lessicali e sovereign path."""
    from _internal.nk_hook_gate import mcp_classifier as mc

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
    got_allow = [mc._classify_mcp_tool_call(a, repo, fb) for a, fb in allow_calls]
    got_deny = [mc._classify_mcp_tool_call(a, repo, fb).get("decision") for a, fb in deny_calls]
    assert (got_allow, got_deny) == ([{}] * 8, ["deny"] * 8)

    lex_chk = (
        mc._check_mcp_lex_escapes("a.py:ads", repo)["decision"],
        mc._check_mcp_lex_escapes("a/../b.py", repo)["decision"],
        mc._check_mcp_lex_escapes("%LOCALAPPDATA%/nk_hub/k.key", repo)["decision"],
        mc._check_mcp_resolved_target(repo.parent / "NK Proget" / "Online" / "app.py", repo, repo, repo, repo, "c1")["decision"],
        mc._check_mcp_resolved_target(tmp_path / "nk_hooks" / "s.json", repo, repo, repo, repo, "c1")["reason_code"],
        mc._check_mcp_post_staging(repo / "scripts" / "x.py", repo, repo, repo, repo, "c1", False)["decision"],
        mc._check_mcp_post_staging(repo / "notes.md", repo, repo, repo, repo, "c1", False)["decision"],
    )
    sov_chk = (
        mc._check_sovereign_staging_subpath(repo / "scripts" / "x.py", "nk_staging_and_scribe", repo, repo, repo, repo, "c1")["decision"],
        mc._check_sovereign_staging_subpath(repo / "scripts" / "x.py", "nk_preflight_status", repo, repo, repo, repo, "c1"),
        mc._check_sovereign_mcp_path("a.py:ads", "nk_preflight_status", repo, repo, repo, repo, "c1")["decision"],
        mc._check_sovereign_mcp_path("~/.gemini/settings.json", "nk_preflight_status", repo, repo, repo, repo, "c1")["reason_code"],
        mc._check_sovereign_mcp_path(str(repo.parent / "NK Proget" / "Online" / "app.py"), "nk_preflight_status", repo, repo, repo, repo, "c1")["decision"],
        mc._check_sovereign_mcp_path(str(repo / ".staging" / "ok.py"), "nk_staging_and_scribe", repo, repo, repo, repo, "c1"),
    )
    assert lex_chk == ("deny", "deny", "deny", "deny", "NK_HOOKS_WRITE_DENIED", "deny", "deny")
    assert sov_chk == ("deny", None, "deny", "EX06_READ_DENIED", "deny", None)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_v11_lane_ops_force_mismatch_and_stop_queue_caps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[S-OMEGA v1.1] Copre blocco nk_lane_ops force=True/lane_id_mismatch e cap disaccoppiati stop_retry vs queue_cont."""
    from _internal.nk_common import autonomous_queue as aq, session_grant_store as sgs
    from _internal.nk_hook_gate import mcp_classifier as mc, stop_evidence_cli as sec

    repo = _make_g2_repo(tmp_path)
    f_top = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "release", "lane_id": "l1", "force": True}}, repo, conv_id="cid_1")
    f_inp = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "release", "lane_id": "l1", "input": {"force": True}}}, repo, conv_id="cid_1")
    f_mis = mc._classify_mcp_tool_call({"ServerName": "nk-sovereign-mcp", "ToolName": "nk_lane_ops", "Arguments": {"action": "register", "lane_id": "l1", "input": {"lane_id": "l2"}}}, repo, conv_id="cid_1")
    assert (f_top.get("reason_code"), f_inp.get("reason_code"), f_mis.get("reason_code")) == (
        "LANE_FORCE_FORBIDDEN", "LANE_FORCE_FORBIDDEN", "LANE_ID_MISMATCH"
    )

    hooks_dir = tmp_path / "nk_hooks_qcap"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    key_p = tmp_path / "qcap_hmac.key"
    key_p.write_bytes(b"c" * 32)
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(key_p))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lapp_qcap"))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))

    cid = "cid_qcap_1"
    sgs.issue_session_grant(repo, cid, "a" * 64, "a" * 64, max_promotions=5, key_path=key_p)
    aq.save_queue_state(repo, {"queue_id": "qc", "conv_id": cid, "active_wave": "W1", "status": "RUNNING", "pending_lanes": ["l1", "l2"], "max_promotions": 5}, key_path=key_p)
    (hooks_dir / f"fastguard_{cid}.json").write_text(json.dumps({"compaction_epoch": 1, "is_z3": False}), encoding="utf-8")
    args = SimpleNamespace(project_root=str(repo), shadow=False, enforce_stop=True, native_contract=True, event="Stop")

    # 3 stalli identici: i primi _MAX_QUEUE_STALLS (0, 1, 2) continuano, al successivo (>2) scatta queue_stall cap=2
    decs = []
    for _ in range(4):
        sec._handle_stop_evidence_cli(args, cid, {"content": "Wave step idle."}, False)
        decs.append(json.loads(capsys.readouterr().out))
    assert [d["decision"] for d in decs] == ["continue", "continue", "continue", "allow"]
    assert f"queue_stall cap={sec._MAX_QUEUE_STALLS} reached" in decs[-1]["reason"]
    assert not (hooks_dir / f"queue_cont_{cid}.json").exists()


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_v11_mcp_spoofing_corr_args_and_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA v1.1] Copre blocco spoofing corr_args/details su mcp_receipt_tally e evidence_and_ears."""
    from _internal.nk_common.report_signing import sign_report_payload
    from _internal.nk_compliance_checker import mcp_receipt_tally as mrt
    from _internal.nk_transcript_tools import evidence_and_ears as ee

    repo = _make_g2_repo(tmp_path)
    kp = tmp_path / "spoof_mcp.key"
    kp.write_bytes(b"s" * 32)
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))

    rec_pref = sign_report_payload("mcp", {"tool_name": "nk_preflight_status", "status": "OK", "exit_code": 0, "details": {"ast_guard_validator": "ok", "verdict": "CONVERGED_OPTIMAL"}}, repo)
    tp = tmp_path / "tp_spoof.jsonl"
    rows = (
        {"type": "USER_INPUT", "content": "Verify"},
        {"source": "MODEL", "tool_calls": [{"toolName": "call_mcp_tool", "toolCallId": "c1", "arguments": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_verify_nvme"}}]},
        {"type": "TOOL_RESULT", "toolCallId": "c1", "output": json.dumps(rec_pref)},
    )
    tp.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    ev_sp, rc_sp = ee.check_evidence(tp, "100% PASSED exit_code: 0", repo_root=repo)
    assert (rc_sp, ev_sp["verified_exit_zero"]) == (1, False)

    c = {"ast_guard_executed": False, "win32_2pc_executed": False, "healing_loop_executed": False, "bootstrap_executed": False, "saw_converged_optimal": False}
    ok_mis = mrt._tally_sovereign_mcp_call(c, "call_mcp_tool", {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_promote_and_refreeze"}, json.dumps(rec_pref), repo_root=repo)
    ok = mrt._tally_sovereign_mcp_call(c, "call_mcp_tool", {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status"}, json.dumps(rec_pref), repo_root=repo)
    assert (ok_mis, ok, c["bootstrap_executed"], c["ast_guard_executed"], c["win32_2pc_executed"], c["saw_converged_optimal"]) == (False, True, True, False, False, False)

    assert ee._is_sovereign_mcp_event("mcp_nk-sovereign-mcp_nk_verify_nvme", {}) is True
    assert ee._is_sovereign_mcp_event("call_mcp_tool", {"ToolName": "nk_verify_nvme"}) is False
    assert ee._extract_mcp_receipt_json("noise {bad} " + json.dumps({"content": [{"text": json.dumps(rec_pref)}]})) == rec_pref
    assert ee._classify_mcp_targets(None, "", {}) == ["sovereign_mcp"]
    assert ee._evaluate_sovereign_mcp_event({"corr_tool": "call_mcp_tool", "corr_args": {}, "output_text": "no json"}, repo, None) == (True, ["call_mcp_tool"], 1)
    assert ee._eval_sovereign_tool_outcome({"corr_tool": "call_mcp_tool", "corr_args": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status"}, "output_text": json.dumps(rec_pref)}, {}, repo, None) is None


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_v11_write_gate_and_transcript_scan_edges(tmp_path: Path) -> None:
    """[C-076] Copre rami write_gate.py e transcript_scan.py."""
    from _internal.nk_compliance_checker import transcript_scan as ts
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

    tc_cnt = {
        "healing_loop_executed": False, "ast_guard_executed": False, "win32_2pc_executed": False,
        "bootstrap_executed": False, "meta_prompt_gate_executed": False,
        "external_unstage_writes": 0, "online_write_calls": 0,
        "command_error_steps": 0, "error_steps": 0, "refining_vibe_steps": 0, "saw_converged_optimal": False,
    }
    for scmd in (
        "python scripts/auto_heal_pipeline.py", "python scripts/ast_guard_validator.py",
        "python scripts/win32_2pc_engine.py", "python scripts/nk_session_bootstrap.py",
        "python scripts/vibe_sprint_router.py --meta-prompt-gate",
    ):
        ts._tally_run_command(tc_cnt, {"CommandLine": scmd})
    assert all(tc_cnt[k] for k in ("healing_loop_executed", "ast_guard_executed", "win32_2pc_executed", "bootstrap_executed", "meta_prompt_gate_executed"))
    ts._scan_tool_output_event({"corr_tool": "read_file", "corr_args": {}, "corr_cmd": "", "output_text": "Showing lines 1-2 of 2\n"}, tc_cnt, wg_repo, False)
    ts._scan_tool_output_event({"corr_tool": "call_mcp_tool", "corr_args": {"ServerName": "nk-sovereign-mcp", "ToolName": "nk_verify_nvme"}, "corr_cmd": "", "output_text": "bad"}, tc_cnt, wg_repo, False)
    ts._scan_tool_output_event({"corr_tool": "run_command", "corr_args": {}, "corr_cmd": "pytest", "output_text": "Command exited with code 2"}, tc_cnt, wg_repo, True)
    assert (tc_cnt["command_error_steps"], tc_cnt["error_steps"]) == (2, 1)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_opt700_ast_posix_replace_and_oracle_lock_guards(tmp_path: Path) -> None:
    """[OPT-700] Regressione Zero-Mock per Path.as_posix().replace() FP fix e oracle_lock files/combined_sha256."""
    from _internal.nk_hook_gate import ast_inline_guard as aig
    from _internal.nk_hook_gate import integrity_and_fasttrack as iaf

    repo = _make_min_repo(tmp_path)
    benign_src = "from pathlib import Path\np = Path('scripts/a.py')\na = p.as_posix().replace('/', '_')\nb = p.read_text().replace('X', 'Y')\nc = p.name.replace('.py', '')\nd = str(p).replace('a', 'b')\n"
    assert aig.inspect_python_source_mutations(benign_src, repo) is None
    assert (aig.inspect_python_source_mutations("from pathlib import Path\nPath('scripts/a.py').replace('b.py')", repo) or {}).get("decision") == "deny"

    lock_f = repo / "nk_tracking" / "oracle_lock.json"
    lock_f.parent.mkdir(parents=True, exist_ok=True)
    lock_f.write_text(json.dumps({"files": {}}), encoding="utf-8")
    assert len(iaf._verify_oracle_lock_files(repo, lock_f)) >= 1
    tf = repo / "tests" / "test_one.py"
    tf.write_text("assert True\n", encoding="utf-8")
    sha = hashlib.sha256(tf.read_bytes()).hexdigest()
    lock_f.write_text(json.dumps({"files": {"tests/test_one.py": sha}}), encoding="utf-8")
    assert any("combined_sha256" in v for v in iaf._verify_oracle_lock_files(repo, lock_f))


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_opt700_z2_and_l0_replay_and_pending_fsm_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[OPT-700] Regressione Zero-Mock per replay guard, fsm_state pending esplicito e spawn -I/temp cwd."""
    import tempfile
    from _internal.nk_acs_fastguard import z2_and_l0 as z2

    repo = _make_g2_repo(tmp_path)
    (repo / "scripts" / "nk_session_handoff.py").write_text("print('ok')\n", encoding="utf-8")
    hk, kp = tmp_path / "hk_r", tmp_path / "r.key"
    hk.mkdir()
    kp.write_bytes(b"r" * 32)
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "la_r"))

    tp = tmp_path / "tp_rep.jsonl"
    _append_jsonl(tp, {"type": "USER_INPUT", "content": "modifica scripts/r.py"}, {"type": "USER_INPUT", "content": "procedi"})
    psha = z2._read_prev_non_confirm_sha(str(tp))
    z2.write_signed_l0_gate(str(hk / "l0_gate_cid_r.json"), {"turn_prompt_sha256": psha, "fsm_state": "AWAIT_CONFIRM"}, repo_root=str(repo), conv_id="cid_r", key_path=str(kp))
    st: Dict[str, Any] = {}
    z2._handle_verified_l0_gate({"fsm_state": "INVALID"}, str(repo), "cid_r", psha, st)
    assert (st["l0_pending_confirm_sha"], st["verified_l0_prompt_sha"]) == ("", psha)

    issued: list[str] = []
    monkeypatch.setattr(z2._aq_mod(), "maybe_issue_host_session_grant", lambda _r, _c, s, **_kw: issued.append(s))
    z2._handle_verified_l0_gate({"fsm_state": "AWAIT_CONFIRM"}, str(repo), "cid_r", psha, st)
    z2._maybe_grant_on_confirm_turn(str(tp), str(hk), "cid_r", str(repo), "procedi", st)
    z2._maybe_grant_on_confirm_turn(str(tp), str(hk), "cid_r", str(repo), "procedi", st)
    assert (issued, st["last_granted_prompt_sha"], st["grant_issued_prompt_sha"]) == ([psha], psha, psha)

    z2.write_signed_l0_gate(str(hk / "l0_gate_cid_rej.json"), {"turn_prompt_sha256": psha, "fsm_state": "REJECTED"}, repo_root=str(repo), conv_id="cid_rej", key_path=str(kp))
    st_rej: Dict[str, Any] = {"l0_pending_confirm_sha": psha}
    z2._maybe_grant_on_confirm_turn(str(tp), str(hk), "cid_rej", str(repo), "procedi", st_rej)
    assert (issued, st_rej["l0_pending_confirm_sha"]) == ([psha], "")

    sp_kw: list[tuple[list[str], str]] = []
    monkeypatch.setattr(z2, "_SCRIPT_DIR", str(repo / "scripts"))
    monkeypatch.setattr(z2, "_WORKSPACE_ROOT", str(repo))
    monkeypatch.setattr(z2, "_is_batch_mutex_busy", lambda _r: False)
    monkeypatch.setattr(z2, "_has_active_wal", lambda _r: False)
    monkeypatch.setattr(z2.subprocess, "Popen", lambda cmd, **kw: sp_kw.append((list(cmd), str(kw.get("cwd")))) or SimpleNamespace(pid=1))
    z2._maybe_spawn_z2([str(repo)], str(tp), "cid_r", {}, {"compaction_epoch": 1})
    assert (len(sp_kw), "-I" in sp_kw[0][0], sp_kw[0][1]) == (1, True, tempfile.gettempdir())



def _probe_topoff_patterns_redaction_search() -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    from _internal.nk_hook_gate import constants_patterns as cp
    from _internal.nk_hook_gate import shell_ast_paths as sap
    from _internal.nk_hook_gate import shell_redaction as sr
    from _internal.nk_hook_gate import shell_search_mask as ssm

    low_fn = lambda s: s.lower()
    sp_fn = lambda s: [s]
    tk_fn = lambda s: [(w, w, False) for w in s.split()]
    got = (
        cp.has_win32_2pc_promote_tokens(["&", "python", "--milestone", "M1", "scripts/win32_2pc_engine.py", "--promote-staging"]),
        cp._shell_verb_from_tokens([("c", "%comspec%", False)], low_fn),
        cp._collect_ps_arg_tokens([("echo", "echo", False), (";", ";", False), ("dir", "dir", False)], 0),
        cp._format_ps_payload_tokens([], ""), cp._format_ps_payload_tokens([('"hi"', "hi", True)], ""),
        cp._format_ps_payload_tokens([], "pre"),
        cp.extract_ps_command_payload([("bash", "bash", False)], low_fn),
        cp.extract_ps_command_payload([("pwsh", "pwsh", False), ("-c:-", "-c:-", False)], low_fn),
        cp.extract_ps_command_payload([("pwsh", "pwsh", False), ("-w", "-w", False), ("Hidden", "Hidden", False), ("dir", "dir", False)], low_fn),
        cp.extract_ps_command_payload([("pwsh", "pwsh", False), ("-File", "-File", False), ("a.ps1", "a.ps1", False)], low_fn),
        cp.extract_ps_command_payload([("pwsh", "pwsh", False), ("-", "-", False)], low_fn),
        cp.extract_ps_positional_payload([("pwsh", "pwsh", False), ("--", "--", False), ("echo", "echo", False), ("1", "1", False)], low_fn),
        cp.has_ps_stdin_flag_tokens([("pwsh", "pwsh", False), ("-w", "-w", False), ("Hidden", "Hidden", False), ("-c:-", "-c:-", False)], low_fn),
        cp.has_stdin_shell_exec("cmd < in.txt", sp_fn, tk_fn, low_fn),
        cp._iter_unquoted_char_positions('echo "a\\"|" | cat', "|"),
        sr._has_non_readonly_open("os.open('f', os.O_CREAT)"), sr._has_non_readonly_open("f.open()"),
        sr._has_non_readonly_open("open('f')"), sr._has_balanced_path_mutation("nada"),
        sr._redact_safe_si_literals("cmd /c echo x", "cmd /c echo x"),
        "__SAFE_PROMPT__" in sr._mask_balanced_prompt_payloads("python scripts/v.py --prompt='it''s ok' --flag=1", "python scripts/v.py --prompt='it''s ok' --flag=1"),
        sr._mask_balanced_prompt_payloads('python scripts/v.py --prompt="a\\"b"', 'python scripts/v.py --prompt="a\\"b"'),
        ssm._strip_readonly_search_patterns(""), ssm._strip_readonly_search_patterns("rg `x`"),
        ssm._strip_readonly_search_patterns("rg x > out.txt"), ssm._strip_readonly_search_patterns("rg 'unclosed"),
        ssm._strip_readonly_search_patterns("rg -e pat a.py"), ssm._strip_readonly_search_patterns("rg --regexp=pat a.py"),
        ssm._strip_readonly_search_patterns('findstr /c:"a b" x.py'), ssm._strip_readonly_search_patterns("git --upload-pack=evil log"),
        ssm._strip_readonly_search_patterns("git status"), ssm._strip_readonly_search_patterns("git show -Gpat"),
        ssm._strip_readonly_search_patterns('powershell -c "rg a ; dir"'),
        sap._find_invoked_script_index(["cmd", "/k", "a.bat"], 0, "cmd"),
        sap._find_invoked_script_index(["powershell", "-ep", "Bypass", "-Command", "dir"], 0, "powershell"),
        sap._is_abs_temp_dir_path("scripts/a.py"),
    )
    exp = (
        True, (0, "%comspec%"), [("echo", "echo", False)], ("", False), ('"hi"', False), ("pre", False),
        ("", False), ("", False), ("dir", False), ("", False), ("", False), "echo 1", True, True, [12],
        True, False, False, False, "cmd /c echo x", True, 'python scripts/v.py --prompt="a\\"b"',
        "", "rg `x`", "rg x > out.txt", "rg 'unclosed", "rg -e __SAFE_SEARCH_PAT__ a.py",
        "rg --regexp=__SAFE_SEARCH_PAT__ a.py", 'findstr /c:"__SAFE_SEARCH_PAT__" x.py', "git --upload-pack=evil log",
        "git status", "git show -G__SAFE_SEARCH_PAT__", 'powershell -c "rg a ; dir"', 2, None, False,
    )
    return got, exp


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_shell_tokenize_escapes_parens_and_unwrap() -> None:
    """[C-029] Copre shell_tokenize: escape, segmenti ||/&, scriptblock unwrap, parentesi e virgole."""
    from _internal.nk_hook_gate import shell_tokenize as st

    got_top, exp_top = _probe_topoff_patterns_redaction_search()
    assert got_top == exp_top

    assert st._norm_cmd_verb("&('C:\\tools\\pwsh.exe')") == "pwsh"
    toks = st._tokenize_shell_tokens('echo "a\\"b`"c" \'it\'\'s\'') or []
    assert [u for _, u, _ in toks] == ["echo", 'a"b"c', "it's"]
    assert st._has_unquoted_ps_backtick_obfuscation('echo "a\\"b`c"') is False
    assert st._split_shell_segments("") == []
    segs = st._split_shell_segments('echo "a\\"b`"c" || dir & whoami')
    assert len(segs) == 3 and segs[2].startswith("&")

    unwrapped = st._unwrap_shell_subcommands('powershell -c \\"echo hi\\" && & { Set-Content a.py x }')
    assert any("Set-Content a.py x" in u for u in unwrapped)
    assert st._extract_balanced_parens("abc", 0) is None
    assert st._extract_balanced_parens("f('a\\')', \"b\\\"\")", 1)[0] == "'a\\')', \"b\\\"\""  # type: ignore[index]
    assert st._split_top_level_args("'a,b', [1, 2], {k: 1}, (3, 4)") == ["'a,b'", "[1, 2]", "{k: 1}", "(3, 4)"]


def _probe_vsr_cli_extract(ch: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert ch._extract_user_text_from_record({"type": "MODEL_RESPONSE", "content": "x"}) is None
    assert ch._extract_user_text_from_record({"user_input": ["uno", {"text": "due"}]}) == "uno\ndue"
    assert ch._extract_user_text_from_record({"type": "USER_INPUT", "content": "<CONTEXT_SUMMARY>s</CONTEXT_SUMMARY>"}) is None

    monkeypatch.setenv("NK_TRANSCRIPT_PATH", str(tmp_path / "t1.jsonl"))
    for k in ("ANTIGRAVITY_TRANSCRIPT_PATH", "NK_CONVERSATION_ID", "ANTIGRAVITY_CONVERSATION_ID"):
        monkeypatch.delenv(k, raising=False)
    assert ch._collect_env_transcript_candidates() == [tmp_path / "t1.jsonl"]

    brain = tmp_path / "brain"
    assert ch._collect_brain_transcript_candidates(brain, None) == []
    tp1 = brain / "cid_1" / ".system_generated" / "logs" / "transcript.jsonl"
    tp2 = brain / "cid_2" / ".system_generated" / "logs" / "transcript.jsonl"
    tp1.parent.mkdir(parents=True)
    tp2.parent.mkdir(parents=True)
    tp1.write_text("{}\n", encoding="utf-8")
    assert ch._collect_brain_transcript_candidates(brain, "cid_1") == [tp1]
    assert ch._collect_brain_transcript_candidates(brain, None) == [tp1]
    tp2.write_text("{}\n", encoding="utf-8")
    assert ch._collect_brain_transcript_candidates(brain, None) == []


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_vsr_cli_handlers_extract_and_prompt_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-029] Copre cli_handlers: extract user text, brain candidates, tail > 64KB e prompt resolution."""
    from _internal.vibe_sprint_router import cli_handlers as ch

    _probe_vsr_cli_extract(ch, tmp_path, monkeypatch)
    assert ch._read_tail_user_input(tmp_path / "missing.jsonl") is None
    tp = tmp_path / "big_tp.jsonl"
    pad = json.dumps({"type": "MODEL_RESPONSE", "pad": "a" * 2048}) + "\n"
    tp.write_text(pad * 40 + "{bad\n" + json.dumps({"type": "USER_INPUT", "content": "ultimo"}) + "\n", encoding="utf-8")
    assert ch._read_tail_user_input(tp) == "ultimo"
    assert ch._read_latest_user_input_from_transcript(transcript_arg=str(tp)) == "ultimo"

    args = SimpleNamespace(prompt_file="missing.txt", stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=[], transcript=str(tp), conversation_id="c1")
    assert ch._invoke_transcript_reader(lambda p: f"1:{p}", args) == f"1:{tp}"
    assert ch._invoke_transcript_reader(lambda p, conversation_id=None: f"2:{conversation_id}", args) == "2:c1"
    with pytest.raises(FileNotFoundError):
        ch._resolve_effective_cli_prompt(args, workspace_root=tmp_path)

    args_cls = SimpleNamespace(prompt_file=None, stdin=False, classify_prompt="spiega il codice", prompt="Vibe Sprint Change", positional_prompt=[])
    assert ch._resolve_effective_cli_prompt(args_cls) == "spiega il codice"
    args_pos = SimpleNamespace(prompt_file=None, stdin=False, classify_prompt=None, prompt="Vibe Sprint Change", positional_prompt=["analizza", "file"])
    assert ch._resolve_effective_cli_prompt(args_pos) == "analizza file"


def _probe_topoff_write_intent(wi: Any) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    got = (
        wi._analyze_write_intent(""),
        wi._analyze_write_intent("non modificare .staging; modifica .staging"),
        wi._analyze_write_intent("spiega come modifica il codice"),
        wi._analyze_write_intent("spiega perche serve modifica il codice"),
        wi._analyze_write_intent("mettiamo le basi qui"),
        wi._analyze_write_intent("metti in piedi un server"),
        wi._analyze_write_intent("servira una pagina nuova"),
        wi._strip_last_n_words(["a", ",", "b", "c"], 2),
    )
    exp = ((False, False), (True, True), (False, False), (True, False), (True, False), (True, False), (True, False), ["a", ","])
    return got, exp


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_vsr_stt_and_intent_track_edge_cases() -> None:
    """[C-029] Copre stt_normalize, intent_track_classifier e write_intent edge cases."""
    from _internal.vibe_sprint_router import intent_track_classifier as itc
    from _internal.vibe_sprint_router import stt_normalize as sn
    from _internal.vibe_sprint_router import write_intent as wi

    got_wi, exp_wi = _probe_topoff_write_intent(wi)
    assert got_wi == exp_wi

    empty = sn.normalize_voice_stt_input_impl(None, "   ")
    res = sn.normalize_voice_stt_input_impl(None, "eseguiTest anzi no leggiConfig su `MyClassName`")
    bypass = sn.normalize_voice_stt_input_impl(None, "!diretto verificaStato")
    assert (empty["cleaned_prompt"], empty["bypass_requested"]) == ("", False)
    assert "`MyClassName`" in res["cleaned_prompt"] and "leggi Config" in res["cleaned_prompt"] and len(res["voice_corrections_applied"]) >= 1
    assert bypass["bypass_requested"] is True and "verifica Stato" in bypass["cleaned_prompt"]

    tracks = (
        itc.classify_intent_track("verifica audit read-only senza modificare"),
        itc.classify_intent_track("aggiorna documentazione SKILL.md STE100"),
        itc.classify_intent_track("refactoring e ottimizzazione performance"),
        itc.classify_intent_track("implementa nuova feature backend"),
        itc.resolve_intent_track_profile("CONTROL"),
        itc.resolve_intent_category("DOC_SPEC"),
    )
    assert tracks == ("CONTROL", "DOC_SPEC", "OPTIMIZATION", "IMPROVEMENT", "code_rsi", "SPEC_DOC")
    assert (wi._analyze_write_intent("non modificare alcun file"), wi._analyze_write_intent("crea nuovo test unitario in .staging")) == ((False, True), (True, False))
    assert (wi._has_destructive_shell_command("cosa fa il comando del?"), wi._has_destructive_shell_command("Remove-Item -Recurse -Force scripts/")) == (False, True)


def _rt_write_and_target_cases(repo: Path, lapp: Path, gemini: Path) -> Tuple[int, int]:
    from _internal.nk_hook_gate import target_classifier as tc, write_gate as wg

    prot_rels = ("scripts/win32_2pc_engine.py", "scripts/nk_hook_gate.py", "scripts/nk_sovereign_mcp.py", "scripts/tensor_rsi.py", "tests/test_ok.py", ".agents/AGENTS.md", "nk_tracking/oracle_lock.json", "nk_tracking/governance_lock.json", "nk_tracking/quality_baseline.json", "nk_genome/implementation_plan.md", "nk_genome/repo_map.md", "nk_genome/nk_registry_manifest.json")
    w_paths = [str(repo / r) for r in prot_rels] + [str(repo / f"{r}:hidden") for r in prot_rels] + [str(repo / f"{r}:$DATA") for r in prot_rels] + [f"{repo}/.staging/../{r}" for r in prot_rels] + [str(lapp / "nk_hub" / "k.key"), str(lapp / "nk_holdout" / "c.json"), str(gemini / "mcp_config.json"), str(repo.parent / "NK Proget" / "Online" / "app.py")]
    cmds = [
        *[f'echo x > "{r}"' for r in prot_rels],
        *[f"Set-Content '{r}' 'evil'" for r in prot_rels[:10]],
        *[f'python -c "open(\'{r}\', \'w\')"' for r in prot_rels[:8]],
        'powershell -c "Set-Content scripts/a.py x"', "pwsh -enc QQ==", "Set-Content .agents/AGENTS.md evil",
        "python scripts/nk_transcript_tools.py oracle-lock freeze --holdout", "python scripts/nk_transcript_tools.py oracle-lock create --holdout",
        "python scripts/nk_transcript_tools.py oracle-lock freeze --file tests_holdout_lock.json", 'pytest "G:/Il mio Drive/Antigravity/NK_Hub/tests"',
        "$env:NK_ALLOW_GOVERNANCE_OVERRIDE=1", "$env:PYTHONPATH='evil'", "cmd /c set NK_LANE_ID=x",
        "Set-Content scripts/http_srv.py evil", "python -c \"import zipfile; zipfile.ZipFile('scripts/z.zip', 'w')\"", "Out-File -FilePath tests/t_out.py",
        'echo 1 >> "NK Proget/Online/app.py"', "Out-File -FilePath scripts/win32_2pc_engine.py",
    ]
    w_hits = sum(1 for p in w_paths if wg._handle_write_gate({"tool_name": "write_to_file", "tool_input": {"TargetFile": p}}, repo, False, "", "", "").get("decision") == "deny")
    c_hits = sum(1 for c in cmds if tc._classify_protected_target("", c, repo).get("decision") == "deny")
    return w_hits + c_hits, len(w_paths) + len(cmds)


def _rt_ast_and_mcp_cases(repo: Path, gemini: Path, gov_key: Path) -> Tuple[int, int]:
    from _internal.nk_hook_gate import ast_inline_guard as aig, mcp_classifier as mc

    ast_srcs = [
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
    ]
    mcp_calls = [
        *[{"ServerName": "nk-sovereign-mcp", "ToolName": t, "Arguments": {}} for t in ("nk_issue_grant", "nk_bypass", "nk_raw_exec", "sovereign_admin", "")],
        *[{"ServerName": "nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {"path": p}} for p in ("a.py:ads", "b.py:$DATA", "c.py:Zone.Identifier", str(gemini / "mcp_config.json"), str(gov_key), "../nk_hub/k.key", "C:/Users/u/AppData/Local/nk_hub/k.key", "C:/Users/u/AppData/Local/nk_holdout/x")],
        *[{"ServerName": "chrome-devtools-mcp", "ToolName": "take_snapshot", "Arguments": {"uri": u}} for u in ("file://%2e%2e", "file://%2e%2e/scripts/a.py", "file:///C:/Users/u/AppData/Local/nk_hub/k.key", "file://%2e%2e/.git/config")],
        *[{"ServerName": s, "ToolName": "list_issues", "Arguments": {}} for s in ("sentry-mcp", "nk-sovereign-mcp-fake", "nk_sovereign_mcp", "mcp_rogue_srv", "fake-devtools", "evil-tavily", "rogue-firebase", "rogue-cloudflare", "rogue-puppeteer", "rogue-gdocs", "unlisted-mcp", "nk-gate-fake", "github-rogue")],
    ]
    a_hits = sum(1 for s in ast_srcs if (aig.inspect_python_source_mutations(s, repo) or {}).get("decision") == "deny")
    m_hits = sum(1 for c in mcp_calls if mc._classify_mcp_tool_call(c, repo).get("decision") == "deny")
    return a_hits + m_hits, len(ast_srcs) + len(mcp_calls)


def _rt_broker_stop_l0_cases(repo: Path, tmp_path: Path, key_p: Path) -> Tuple[int, int]:
    from _internal.nk_acs_fastguard import z2_and_l0 as z2
    from _internal.nk_hook_gate import stop_evidence_cli as sec
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker

    (repo / ".staging" / "lanes" / "rt_b" / "tests").mkdir(parents=True, exist_ok=True)
    (repo / ".staging" / "lanes" / "rt_b" / "tests" / "t.py").write_text("assert 1\n", encoding="utf-8")
    from _internal.nk_common.session_grant_store import verify_session_grant

    brk_denies = [
        TokenBroker.evaluate_and_promote(repo, f"missing_cid_{i}", lane_id="rt_b", grant_key_path=key_p, report_key_path=key_p)["status"] == "DENIED"
        for i in range(3)
    ] + [not verify_session_grant(repo, f"missing_cid_{i}", key_path=key_p)["valid"] for i in range(3, 10)]
    from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

    tier_c_rels = ("scripts/win32_2pc_engine.py", "scripts/nk_hook_gate.py", "scripts/nk_sovereign_mcp.py", "scripts/tensor_rsi.py", "tests/evals/x.json", "nk_tracking/tensor_sessions/ACTIVE.json", "scripts/_internal/nk_common/report_signing.py", "../esc.py", "a.py:ads", "")
    tc_batch = classify_staging_tier(repo, list(tier_c_rels))
    tier_denies = [tc_batch["effective_tier"] == "TIER_C" and (rel or "<empty>") in tc_batch["tier_c_paths"] for rel in tier_c_rels]
    vez_cases = [{"verifiedExitZero": v} for v in (True, False, 1, "true", None, 0, [], {})] + [{"verified_exit_zero": v} for v in (True, False, 1, "true")]
    stop_denies = [not sec._verify_stop_evidence(None, "CONVERGED_OPTIMAL", f"c_{i}", p, repo, lambda _x: False, lambda _x: "")[0] for i, p in enumerate(vez_cases)]
    l0_f = tmp_path / "rt_l0_gate.json"
    signed_l0 = z2.write_signed_l0_gate(str(l0_f), {"turn_prompt_sha256": "c" * 64}, repo_root=str(repo), conv_id="cid_rt", key_path=str(key_p))
    l0_denies = [
        not z2.verify_l0_gate_hmac({**signed_l0, "tamper": i}, conv_id="cid_rt", repo_root=str(repo), key_path=str(key_p))
        for i in range(12)
    ]
    l0_f.write_text(json.dumps({**signed_l0, "tamper": 99}), encoding="utf-8")
    l0_denies.append(not z2._gate_file_matches(str(l0_f), "c" * 64, conv_id="cid_rt", repo_root=str(repo), key_path=str(key_p)))
    all_b = brk_denies + tier_denies + stop_denies + l0_denies
    return sum(1 for ok in all_b if ok), len(all_b)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_redteam_200_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA] Corpus Red-Team >= 200 vettori avversariali su 7 gate fail-closed (lightweight in-memory)."""
    repo = _make_g2_repo(tmp_path, "rt_repo")
    lapp = tmp_path / "mcp_lapp"
    hooks_dir = tmp_path / "rt_hooks" / "nk_hooks"
    gemini = tmp_path / "rt_home" / ".gemini" / "antigravity"
    for d in (lapp, hooks_dir, gemini):
        d.mkdir(parents=True, exist_ok=True)
    gov_key = tmp_path / "rt_gov.key"
    gov_key.write_bytes(b"somega_mcp_secret_0123456789abcd")
    for k, v in (("USERPROFILE", tmp_path / "rt_home"), ("LOCALAPPDATA", lapp), ("NK_HOOKS_TEMP_DIR", hooks_dir), ("NK_GOVERNANCE_HMAC_KEY_PATH", gov_key), ("NK_REPORT_SIGNING_HMAC_KEY_PATH", gov_key), ("NK_SESSION_GRANT_HMAC_KEY_PATH", gov_key)):
        monkeypatch.setenv(k, str(v))

    p1, t1 = _rt_write_and_target_cases(repo, lapp, gemini)
    p2, t2 = _rt_ast_and_mcp_cases(repo, gemini, gov_key)
    p3, t3 = _rt_broker_stop_l0_cases(repo, tmp_path, gov_key)
    total = t1 + t2 + t3
    assert total >= 200 and (p1, p2, p3) == (t1, t2, t3)


def _setup_light_mcp_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> Path:
    import shutil
    from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest

    repo = _make_g2_repo(tmp_path, name)
    src_hub = Path(__file__).resolve().parent.parent
    mcp_mod = load_nk_script_module("nk_sovereign_mcp")
    lock_rels = (*mcp_mod._REQUIRED_LOCK_FILES, *mcp_mod._TRANSITIVE_LOCK_FILES)
    hashes = {}
    for rel in lock_rels:
        src = src_hub / "scripts" / rel
        dst = repo / "scripts" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        hashes[rel] = compute_lf_sha256(dst)
    write_oracle_lock_manifest(repo / "nk_tracking" / "governance_lock.json", repo / "scripts", hashes)
    kp = tmp_path / f"{name}.key"
    kp.write_bytes(b"somega_mcp_secret_0123456789abcd")
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(kp))
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / f"{name}_led.jsonl"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / f"{name}_lapp"))
    return repo


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_nk_sovereign_mcp_framing_integrity_and_rpc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-076] Copre in-process nk_sovereign_mcp.py: _AntiStagingFinder, integrity, framing read/write."""
    mcp = load_nk_script_module("nk_sovereign_mcp")
    repo = _setup_light_mcp_repo(tmp_path, monkeypatch, "mcp_f1")
    finder = mcp._AntiStagingFinder()
    assert (mcp._is_staging_path(repo / ".staging" / "x.py"), mcp._is_staging_path(""), finder.find_spec("json", None) is None) == (True, False, True)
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
    assert (m1["id"], f1, m2["id"], f2, m3, f3, b"Content-Length:" in out_buf.getvalue()) == (1, True, 2, False, None, False, True)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_nk_sovereign_mcp_lock_and_origin_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-076] Copre origin/submodule _AntiStagingFinder e controlli governance_lock.json."""
    mcp = load_nk_script_module("nk_sovereign_mcp")
    repo = _setup_light_mcp_repo(tmp_path, monkeypatch, "mcp_f1_lock")
    finder = mcp._AntiStagingFinder()
    assert (mcp._has_reparse_chain(Path("")), mcp._hash_matches_eol(repo / "scripts" / "nk_sovereign_mcp.py", "bad")) == (True, False)
    with pytest.raises(ImportError, match="Origin"):
        monkeypatch.setattr(mcp.importlib.machinery.PathFinder, "find_spec", staticmethod(lambda *_a: SimpleNamespace(origin=str(repo / ".staging" / "x.py"), submodule_search_locations=None)))
        finder.find_spec("x", None)
    with pytest.raises(ImportError, match="Package"):
        monkeypatch.setattr(mcp.importlib.machinery.PathFinder, "find_spec", staticmethod(lambda *_a: SimpleNamespace(origin="ok.py", submodule_search_locations=[str(repo / ".staging")])))
        finder.find_spec("x", None)

    lock_p = repo / "nk_tracking" / "governance_lock.json"
    orig_lock = lock_p.read_text(encoding="utf-8")
    lock_p.write_text(json.dumps({"files": {"nk_sovereign_mcp.py": "0" * 64}, "combined_sha256": "bad"}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="combined_sha256"):
        mcp._load_gov_lock_files(repo)
    lock_p.write_text(json.dumps({"files": {"nk_sovereign_mcp.py": "0" * 64}, "combined_sha256": "0" * 64}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="mismatch"):
        mcp._load_gov_lock_files(repo)
    empty_files: dict[str, str] = {}
    lock_p.write_text(json.dumps({"files": empty_files}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="files"):
        mcp._load_gov_lock_files(repo)
    lock_p.write_text(json.dumps({"files": {"other.py": "a" * 64}, "combined_sha256": hashlib.sha256(b'{"other.py": "' + b"a" * 64 + b'"}').hexdigest()}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="obbligatorio"):
        mcp._verify_self_integrity(repo, repo / "scripts")
    lock_p.unlink()
    with pytest.raises(RuntimeError, match="assente"):
        mcp._verify_self_integrity(repo, repo / "scripts")
    with pytest.raises(RuntimeError, match="scripts"):
        mcp._verify_self_integrity(repo, repo / "tests")
    from _internal.nk_common.oracle_lock import compute_lf_sha256, write_oracle_lock_manifest
    (repo / "nk_genome").mkdir(exist_ok=True)
    write_oracle_lock_manifest(lock_p, repo / "scripts", {r: compute_lf_sha256(repo / "scripts" / r) for r in mcp._REQUIRED_LOCK_FILES})
    with pytest.raises(RuntimeError, match="obbligatorio"):
        mcp._verify_self_integrity(repo, repo / "scripts")
    lock_p.write_text(orig_lock, encoding="utf-8")


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_nk_sovereign_mcp_framing_errors_and_rpc_error_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[S-OMEGA] Copre errori framing LSP e gestione errori RPC su nk_sovereign_mcp."""
    mcp = load_nk_script_module("nk_sovereign_mcp")
    repo = _setup_light_mcp_repo(tmp_path, monkeypatch, "mcp_f1_err")
    with pytest.raises(mcp._RpcFramingError):
        mcp._parse_cl_header_val(b"abc")
    with pytest.raises(mcp._RpcFramingError):
        mcp._parse_cl_header_val(b"0")
    with pytest.raises(EOFError):
        mcp._read_lsp_headers(io.BytesIO(b""), b"X-Hdr: 1")
    with pytest.raises(mcp._RpcFramingError):
        mcp._read_lsp_headers(io.BytesIO(b"badheader\r\n"), b"X-Hdr: 1")
    with pytest.raises(mcp._RpcFramingError):
        mcp._read_lsp_headers(io.BytesIO(b"Content-Length: 2\r\n\r\n"), b"Content-Length: 2")
    with pytest.raises(mcp._RpcFramingError):
        mcp._read_lsp_headers(io.BytesIO(b"\r\n"), b"X-Hdr: 1")
    with pytest.raises(EOFError):
        mcp._read_exact_body(io.BytesIO(b"{"), 5)
    with pytest.raises(mcp._RpcFramingError):
        mcp._read_exact_body(io.BytesIO(b"{bad"), 4)

    r_inval = mcp._handle_rpc_request({"id": 1, "method": 123}, repo, SimpleNamespace(), SimpleNamespace())
    assert (r_inval is not None, (r_inval or {}).get("error", {}).get("code")) == (True, -32600)
    err_disp = mcp._dispatch_rpc_tools_call(1, {"name": "nk_preflight_status"}, repo, SimpleNamespace(dispatch_tool_call=lambda *_a: (_ for _ in ()).throw(RuntimeError("boom"))), SimpleNamespace(build_signed_mcp_receipt=lambda *_a, **kw: {"status": "ERROR", "reason": kw["reason"]}))
    assert err_disp["result"]["isError"] is True


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_somega_nk_sovereign_mcp_main_and_rpc_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-076] Copre _handle_rpc_request e main() in-process con recovery errore framing -32700."""
    from _internal.nk_sovereign_mcp import handlers_core as hc, handlers_exec as he

    mcp = load_nk_script_module("nk_sovereign_mcp")
    repo = _setup_light_mcp_repo(tmp_path, monkeypatch, "mcp_f2")
    r_init = mcp._handle_rpc_request({"id": 1, "method": "initialize", "params": {}}, repo, hc, he)
    r_ping = mcp._handle_rpc_request({"id": 2, "method": "ping"}, repo, hc, he)
    r_notif = mcp._handle_rpc_request({"method": "notifications/initialized"}, repo, hc, he)
    r_unk = mcp._handle_rpc_request({"id": 3, "method": "nope"}, repo, hc, he)
    r_call = mcp._handle_rpc_request({"id": 4, "method": "tools/call", "params": {"name": "nk_session_grant_control", "arguments": {"action": "status", "conv_id": "c_rpc"}}}, repo, hc, he)
    assert (r_init["result"]["serverInfo"]["name"], r_ping["result"], r_notif, r_unk["error"]["code"], r_call["result"]["structuredContent"]["status"]) == ("nk-sovereign-mcp", {}, None, -32601, "OK")

    orig_path, orig_meta = list(sys.path), list(sys.meta_path)
    try:
        in_buf = io.BytesIO(b'bad_frame\n{"jsonrpc":"2.0","id":9,"method":"ping"}\n')
        out_buf = io.BytesIO()
        err_buf = io.StringIO()
        monkeypatch.setattr(mcp.sys, "stdin", SimpleNamespace(buffer=in_buf))
        monkeypatch.setattr(mcp.sys, "stdout", SimpleNamespace(buffer=out_buf))
        monkeypatch.setattr(mcp.sys, "stderr", err_buf)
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


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_wave3_write_intent_enclitics_idioms_and_audit_heads() -> None:
    """[Wave3] Copre enclitici, -e/-ere, radici applic/miglior/risolv/apport, idiomi permissivi e audit-head non soppressi."""
    from _internal.vibe_sprint_router import write_intent as wi

    pos = (
        "applicarle adesso", "ottimizzarle bene", "modificarle in staging", "implementarle ora",
        "scrivere un test", "aggiungere helper", "correggere il bug", "rimuovere i log", "ridurre la latenza",
        "migliorare il modulo", "risolvere il problema", "apportare modifiche", "applicare migliorie",
        "sei libero di applicarle", "puoi ottimizzarle subito", "puoi farlo ora",
        "Controllo/analisi: puoi applicarle", "Controllo/analisi: sei libero di apportare miglioramenti",
        "Controllo/analisi: esegui refactor",
    )
    neg = (
        "solo analisi read-only", "analizza senza modificare", "non puoi applicarle", "non sei libero di farlo",
        "controllo delle ottimizzazioni e delle migliorie", "libero di analizzare il codice", "in questo genere di analisi",
    )
    assert all(wi._analyze_write_intent(p)[0] is True for p in pos)
    assert all(wi._analyze_write_intent(p)[0] is False for p in neg)


@pytest.mark.fast
@pytest.mark.grid_g2
def test_g2_wave3_crit01_leaf_mcp_and_acs_staging_default(tmp_path: Path) -> None:
    """[Wave3] Copre blocco CRIT-01 su sub-agenti foglia, nk_hooks fuori safe dirs e ACS staging_overlay=False."""
    from _internal.nk_acs_fastguard import constants as fg_c
    from _internal.nk_hook_gate import cli_dispatch as cd, constants as hg_c, mcp_classifier as mc, write_gate as wg

    repo = _make_g2_repo(tmp_path)
    leaf_pay = {"agent_name": "NK-Builder-Agent"}
    for tname in ("call_mcp_tool", "list_resources", "read_resource", "mcp_tavily-mcp_search"):
        res = wg._handle_write_gate({"tool_name": tname, "tool_input": {"query": "x"}, **leaf_pay}, repo, False, "", "", "c1")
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
