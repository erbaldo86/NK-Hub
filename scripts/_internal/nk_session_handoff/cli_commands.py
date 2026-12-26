# -*- coding: utf-8 -*-
# [ROLE]: Subcommand dispatch and shard rehydration helpers for nk_session_handoff CLI.
"""Helper modulari di dispatch CLI e reidratazione shard DOM-00..DOM-06 per nk_session_handoff."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from _internal.nk_common import unpack_shard_intent_table
from _internal.nk_session_handoff import _inspect_transcript_fast
from _internal.nk_session_handoff.cli_helpers import (
    _persist_auto_checkpoint_locked,
    _resolve_auto_t11_flag,
    _resolve_transcript_arg,
    generate_active_context_view,
)
from _internal.nk_session_handoff.constants import (
    HANDOFF_VERSION,
    _resolve_git_executable,
    compile_template_11_prompt,
    compile_template_12_state_handoff,
    persist_intent_brief,
    resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.ecosystem_scanner import resolve_hub_and_project_roots
from _internal.nk_session_handoff.handoff_engine import (
    build_handoff_manifest_v1,
    record_fsm_checkpoint,
    resume_from_anchor,
)
from _internal.nk_session_handoff.registry_taxonomy import SKILL_PRIMARY_SCRIPTS
from _internal.nk_session_handoff.session_state import (
    _check_git_dirty_fast,
    _compute_staging_state_sha256,
    _compute_workspace_state_sha256,
    _has_dirty_staging_inprocess,
    _parse_optional_turn,
    _read_baseline_pass_rate,
    _read_baseline_tests_count,
)

_CLEAN_STAGING_SHA = hashlib.sha256(b"CLEAN_STAGING").hexdigest()
_CLI_PATCH_MODS = (
    "_internal.nk_session_handoff.cli",
    "scripts._internal.nk_session_handoff.cli",
    "_internal.nk_session_handoff.cli_helpers",
    "scripts._internal.nk_session_handoff.cli_helpers",
)


def _cli_sym(name: str, default: Any) -> Any:
    for mod_name in _CLI_PATCH_MODS:
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            val = getattr(mod, name)
            if val is not default:
                return val
    return default


def estimate_cli_tokens(total_chars: int) -> int:
    """Stima i token dal conteggio caratteri del trascritto."""
    return max(1, total_chars // 4) if total_chars > 0 else 0


def resolve_cli_roots(args: argparse.Namespace, eff_ws_root: Path) -> Tuple[Path, Path]:
    """Risolve hub_root e project_root dagli argomenti CLI."""
    resolve_roots = _cli_sym("resolve_hub_and_project_roots", resolve_hub_and_project_roots)
    if args.root and args.project_root:
        hub_root, _ = resolve_roots(Path(args.root))
        _, project_root = resolve_roots(Path(args.project_root))
        return hub_root, project_root
    if args.root or args.project_root:
        return resolve_roots(Path(args.root or args.project_root))
    return eff_ws_root, eff_ws_root


def _compute_cli_staging_snapshot(
    args: argparse.Namespace,
    effective_root: Path,
    is_auto_checkpoint: bool,
    cli_turn: Optional[int],
) -> Tuple[bool, bool, Optional[str], bool, bool]:
    force_t11 = bool(args.compile_template_11 or args.compile_task_prompt)
    want_prompt = bool(
        is_auto_checkpoint
        or args.generate_prompt
        or args.compile_handoff_prompt
        or args.compile_state_handoff
        or force_t11
    )
    need_stg_sha = is_auto_checkpoint or args.checkpoint_turn is not None or cli_turn is not None
    if need_stg_sha:
        stg_sha_fn = _cli_sym("_compute_staging_state_sha256", _compute_staging_state_sha256)
        staging_sha: Optional[str] = stg_sha_fn(effective_root)
        staging_dirty = staging_sha != _CLEAN_STAGING_SHA
    else:
        staging_sha = None
        dirty_fn = _cli_sym("_has_dirty_staging_inprocess", _has_dirty_staging_inprocess)
        staging_dirty = dirty_fn(effective_root)
    t11_flag_fn = _cli_sym("_resolve_auto_t11_flag", _resolve_auto_t11_flag)
    use_t11 = t11_flag_fn(
        is_auto_checkpoint, force_t11, staging_dirty, cli_turn, args.checkpoint_turn
    )
    return force_t11, want_prompt, staging_sha, staging_dirty, use_t11


def _maybe_persist_cli_intent_brief(
    args: argparse.Namespace,
    effective_root: Path,
    is_dry_run: bool,
) -> Tuple[Optional[Path], Optional[str]]:
    if not args.persist_brief_id or is_dry_run:
        return None, None
    persist_ib_fn = _cli_sym("persist_intent_brief", persist_intent_brief)
    ib_path = persist_ib_fn(
        brief_id=args.persist_brief_id,
        prompt_text=args.prompt_text or "Intent Brief salvato da CLI.",
        project_root=str(effective_root),
    )
    return ib_path, hashlib.sha256(ib_path.read_bytes()).hexdigest()


def build_cli_handoff_context(
    args: argparse.Namespace,
    effective_root: Path,
    eff_cid: Optional[str],
    cli_turn: Optional[int],
) -> Dict[str, Any]:
    """Calcola stato staging, intent brief persistito e workspace SHA condiviso."""
    is_dry_run = bool(args.dry_run)
    is_auto_checkpoint = bool(args.auto_checkpoint)
    force_t11, want_prompt, staging_sha, staging_dirty, use_t11 = _compute_cli_staging_snapshot(
        args, effective_root, is_auto_checkpoint, cli_turn
    )
    ib_path, ib_sha = _maybe_persist_cli_intent_brief(args, effective_root, is_dry_run)
    need_shared_sha = any(
        (
            is_auto_checkpoint,
            args.checkpoint_turn is not None,
            want_prompt and not use_t11,
            ib_path is not None,
            bool(args.resume_from_anchor),
            bool(args.generate_active_context),
        )
    )
    ws_sha_fn = _cli_sym("_compute_workspace_state_sha256", _compute_workspace_state_sha256)
    shared_sha = ws_sha_fn(effective_root) if need_shared_sha else None
    return {
        "eff_cid": eff_cid,
        "cli_turn": cli_turn,
        "is_dry_run": is_dry_run,
        "is_auto_checkpoint": is_auto_checkpoint,
        "force_template_11": force_t11,
        "want_prompt": want_prompt,
        "staging_state_sha256": staging_sha,
        "staging_dirty_cached": staging_dirty,
        "use_template_11": use_t11,
        "persisted_ib_path": ib_path,
        "persisted_ib_sha256": ib_sha,
        "shared_state_sha256": shared_sha,
    }


def _build_dry_run_checkpoint_result(
    args: argparse.Namespace,
    effective_root: Path,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    parse_turn_fn = _cli_sym("_parse_optional_turn", _parse_optional_turn)
    cp_turn_check = parse_turn_fn(args.checkpoint_turn)
    if cp_turn_check is None or not (1 <= cp_turn_check <= 5):
        raise ValueError(f"Il turno FSM deve essere compreso tra 1 e 5: {args.checkpoint_turn}")
    return {
        "event": "fsm_checkpoint",
        "type": "fsm_checkpoint",
        "event_type": "fsm_checkpoint",
        "turn": cp_turn_check,
        "gate_status": str(args.gate_status or "PASS").strip(),
        "milestone_id": str(args.milestone_id or "Auto-Saved Milestone").strip(),
        "state_sha256": ctx["shared_state_sha256"],
        "staging_state_sha256": ctx["staging_state_sha256"],
        "status": "DRY_RUN",
        "dry_run": True,
        "passed": True,
        "anchor_path": str(effective_root / "nk_tracking" / "anchor" / "session_anchor.jsonl"),
    }


def _run_standalone_checkpoint_turn(
    args: argparse.Namespace,
    effective_root: Path,
    ctx: Dict[str, Any],
) -> Optional[int]:
    if args.checkpoint_turn is None:
        return None
    if ctx["is_dry_run"]:
        cp_res = _build_dry_run_checkpoint_result(args, effective_root, ctx)
    else:
        cp_fn = _cli_sym("record_fsm_checkpoint", record_fsm_checkpoint)
        cp_res = cp_fn(
            turn=int(args.checkpoint_turn),
            gate_status=str(args.gate_status or "PASS"),
            milestone_id=str(args.milestone_id or "Auto-Saved Milestone"),
            root=effective_root,
            state_sha256_override=ctx["shared_state_sha256"],
            staging_state_sha256=ctx["staging_state_sha256"],
            conversation_id=ctx["eff_cid"],
        )
    has_followup = any(
        (
            bool(args.resume_from_anchor),
            bool(args.generate_active_context),
            bool(ctx["want_prompt"]),
            ctx["persisted_ib_path"] is not None and not ctx["is_dry_run"],
        )
    )
    if has_followup:
        return None
    print(json.dumps(cp_res, indent=2, ensure_ascii=False))
    return 0


def dispatch_standalone_subcommands(
    args: argparse.Namespace,
    effective_root: Path,
    ctx: Dict[str, Any],
) -> Optional[int]:
    """Gestisce checkpoint-turn standalone, resume-from-anchor e generate-active-context."""
    if ctx["is_auto_checkpoint"]:
        return None
    if (cp_rc := _run_standalone_checkpoint_turn(args, effective_root, ctx)) is not None:
        return cp_rc
    eff_cid = ctx["eff_cid"]
    shared_sha = ctx["shared_state_sha256"]
    if args.resume_from_anchor:
        res_fn = _cli_sym("resume_from_anchor", resume_from_anchor)
        res_anchor = res_fn(
            root=effective_root,
            conversation_id=eff_cid,
            state_sha256_override=shared_sha,
        )
        print(json.dumps(res_anchor, indent=2, ensure_ascii=False))
        return 0 if res_anchor.get("passed") else 1
    if args.generate_active_context and not ctx["want_prompt"]:
        ctx_fn = _cli_sym("generate_active_context_view", generate_active_context_view)
        ctx_res = ctx_fn(
            root=effective_root,
            profile=str(args.profile or "generation"),
            dry_run=ctx["is_dry_run"],
            conversation_id=eff_cid,
            state_sha256_override=shared_sha,
            lane_id=getattr(args, "lane_id", None),
            session_only=True,
        )
        print(json.dumps(ctx_res, indent=2, ensure_ascii=False))
        return 0 if ctx_res.get("passed") else 1
    return None


def enrich_cli_runtime_state(
    args: argparse.Namespace,
    effective_root: Path,
    eff_ws_root: Path,
    ctx: Dict[str, Any],
) -> None:
    """Ispeziona transcript, opzionale git-stash e risolve percorsi output handoff."""
    transcript_fn = _cli_sym("_resolve_transcript_arg", _resolve_transcript_arg)
    transcript_path = transcript_fn(args)
    output_dir = args.output_dir or str(effective_root / "nk_tracking" / "handoff")
    sess_dir_fn = _cli_sym("resolve_session_tracking_dir", resolve_session_tracking_dir)
    sess_dir = sess_dir_fn(effective_root, ctx["eff_cid"]) if not args.output_dir else None
    inspect_fn = _cli_sym("_inspect_transcript_fast", _inspect_transcript_fast)
    steps, total_chars, capsule, actual_tokens = inspect_fn(transcript_path or "")
    est_tok_fn = _cli_sym("_estimate_cli_tokens", estimate_cli_tokens)
    estimated_tokens = est_tok_fn(total_chars)
    tokens = (
        actual_tokens if (actual_tokens is not None and actual_tokens > 0) else estimated_tokens
    )
    dirty_files = ctx["staging_dirty_cached"]
    project_dirty = dirty_files if effective_root != eff_ws_root else False
    stash_patch = None
    if args.git_stash and not ctx["is_dry_run"]:
        git_dirty_fn = _cli_sym("_check_git_dirty_fast", _check_git_dirty_fast)
        git_exe_fn = _cli_sym("_resolve_git_executable", _resolve_git_executable)
        dirty_files, stash_patch = git_dirty_fn(
            effective_root,
            git_exe_fn(),
            stash_output_dir=output_dir if args.output_dir else None,
        )
        if effective_root != eff_ws_root and effective_root.exists():
            project_dirty = dirty_files
    is_auto = ctx["is_auto_checkpoint"]
    base_force = ctx["force_template_11"] if is_auto else ctx["use_template_11"]
    t11_flag_fn = _cli_sym("_resolve_auto_t11_flag", _resolve_auto_t11_flag)
    use_t11 = t11_flag_fn(is_auto, base_force, dirty_files, ctx["cli_turn"], args.checkpoint_turn)
    ctx.update(
        {
            "output_dir": output_dir,
            "sess_dir": sess_dir,
            "steps": steps,
            "capsule": capsule,
            "actual_tokens": actual_tokens,
            "estimated_tokens": estimated_tokens,
            "tokens": tokens,
            "dirty_files": dirty_files,
            "project_dirty_files": project_dirty,
            "stash_patch": stash_patch,
            "use_template_11": use_t11,
            "effective_milestone": str(args.milestone_id or "Auto-Saved Milestone").strip(),
        }
    )


def _attach_auto_checkpoint_metadata(
    metadata: Dict[str, Any],
    hub_root: Path,
    effective_root: Path,
    ctx: Dict[str, Any],
) -> None:
    cli_turn = ctx["cli_turn"]
    use_t11 = ctx["use_template_11"]
    milestone = ctx["effective_milestone"]
    turn_phase = (
        f"TURN_{cli_turn}" if (cli_turn is not None and 1 <= cli_turn <= 5) else "IDLE_CHECKPOINT"
    )
    metadata["turn_phase"] = turn_phase
    manifest_fn = _cli_sym("build_handoff_manifest_v1", build_handoff_manifest_v1)
    metadata["manifest"] = manifest_fn(
        hub_root,
        effective_root,
        str(ctx["eff_cid"] or ""),
        milestone,
        "SESSION_HANDOFF" if use_t11 else "PASSIVE_STATE_HANDOFF",
        "MODE_A_SOVEREIGN" if use_t11 else "MODE_D_DISCOVERY",
        turn_phase if use_t11 else "BYPASSED",
        "[1] NK-Python-Async-Builder" if use_t11 else "[0] NK-System-Architect",
    )
    metadata["pending_actions"] = []
    metadata["last_failed_checks"] = []
    metadata["last_summary"] = f"Auto-checkpoint {metadata['handoff_template']} su {milestone}."


def build_handoff_metadata(
    hub_root: Path,
    effective_root: Path,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    """Costruisce il dizionario metadati session_handoff_latest.json."""
    use_t11 = ctx["use_template_11"]
    bl_tests_fn = _cli_sym("_read_baseline_tests_count", _read_baseline_tests_count)
    bl_pass_fn = _cli_sym("_read_baseline_pass_rate", _read_baseline_pass_rate)
    metadata: Dict[str, Any] = {
        "version": HANDOFF_VERSION,
        "steps": ctx["steps"],
        "tokens": ctx["tokens"],
        "dirty_files": ctx["dirty_files"],
        "project_root": str(effective_root),
        "project_dirty_files": ctx["project_dirty_files"],
        "stash_patch": ctx["stash_patch"],
        "baseline_tests": bl_tests_fn(effective_root),
        "baseline_pass_rate_pct": bl_pass_fn(effective_root),
        "milestone": ctx["effective_milestone"],
        "handoff_template": "Template 11" if use_t11 else "Template 12",
        "standby_mode": not use_t11,
        "unverified_claims": [],
    }
    if ctx["actual_tokens"] is not None:
        metadata["actual_tokens"] = ctx["actual_tokens"]
        metadata["estimated_tokens"] = ctx["estimated_tokens"]
    if ctx["eff_cid"]:
        metadata["conversation_id"] = ctx["eff_cid"]
    if ctx["cli_turn"] is not None:
        metadata["turn"] = ctx["cli_turn"]
    if ctx["shared_state_sha256"] is not None:
        metadata["state_sha256"] = ctx["shared_state_sha256"]
    if ctx["staging_state_sha256"] is not None:
        metadata["staging_state_sha256"] = ctx["staging_state_sha256"]
    if ctx["persisted_ib_path"] is not None and ctx["persisted_ib_sha256"] is not None:
        metadata["intent_brief_path"] = str(ctx["persisted_ib_path"])
        metadata["intent_brief_sha256"] = ctx["persisted_ib_sha256"]
    if ctx["is_auto_checkpoint"]:
        _attach_auto_checkpoint_metadata(metadata, hub_root, effective_root, ctx)
    return metadata


def compile_and_lint_handoff_prompt(
    effective_root: Path,
    ctx: Dict[str, Any],
    metadata: Dict[str, Any],
    lint_fn: Callable[..., Tuple[Dict[str, Any], int]],
) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[int]]:
    """Compila il prompt Template 11/12, esegue il linter e ritorna eventuale exit code errore."""
    if not ctx["want_prompt"]:
        return None, None, None
    use_t11 = ctx["use_template_11"]
    lint_mode = "auto" if use_t11 else "state-handoff"
    if use_t11:
        t11_fn = _cli_sym("compile_template_11_prompt", compile_template_11_prompt)
        compiled = t11_fn(str(effective_root), ctx["effective_milestone"], ctx["capsule"])
    else:
        t12_fn = _cli_sym("compile_template_12_state_handoff", compile_template_12_state_handoff)
        compiled = t12_fn(
            str(effective_root),
            ctx["effective_milestone"],
            ctx["capsule"],
            state_sha256_override=ctx["shared_state_sha256"],
        )
    lint_report, lint_rc = lint_fn(compiled, mode=lint_mode)
    metadata["prompt_lint"] = {
        "mode": lint_mode,
        "passed": bool(lint_report.get("passed", False)),
        "violations_count": int(lint_report.get("violations_count", 0)),
    }
    if lint_rc != 0 and ctx["is_auto_checkpoint"]:
        payload = {
            "status": "LINT_FAILED",
            "passed": False,
            "mode": lint_mode,
            "lint_report": lint_report,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return compiled, lint_report, 1
    return compiled, lint_report, None


def emit_dry_run_handoff(
    args: argparse.Namespace,
    effective_root: Path,
    ctx: Dict[str, Any],
    metadata: Dict[str, Any],
    compiled_prompt: Optional[str],
    lint_report: Optional[Dict[str, Any]],
) -> int:
    """Stampa l'anteprima JSON --dry-run senza scrivere alcun artefatto su disco."""
    out_dir = Path(ctx["output_dir"])
    sess_dir: Optional[Path] = ctx["sess_dir"]
    latest_file = out_dir / "session_handoff_latest.json"
    prompt_file = out_dir / "next_session_prompt.md"
    active_ctx_path = effective_root / "nk_tracking" / "active_context.md"
    anchor_path = effective_root / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    would_write = [str(latest_file)] + (
        [str(sess_dir / "session_handoff_latest.json")] if sess_dir else []
    )
    if ctx["want_prompt"]:
        would_write.extend(
            [str(prompt_file)] + ([str(sess_dir / "next_session_prompt.md")] if sess_dir else [])
        )
    ctx_preview: Optional[Dict[str, Any]] = None
    if ctx["is_auto_checkpoint"] or args.generate_active_context:
        ctx_fn = _cli_sym("generate_active_context_view", generate_active_context_view)
        ctx_preview = ctx_fn(
            root=effective_root,
            profile=str(args.profile or "generation"),
            dry_run=True,
            conversation_id=ctx["eff_cid"],
            state_sha256_override=ctx["shared_state_sha256"],
            lane_id=getattr(args, "lane_id", None),
        )
        would_write.extend(
            [str(active_ctx_path)] + ([str(sess_dir / "active_context.md")] if sess_dir else [])
        )
    if ctx["is_auto_checkpoint"]:
        would_write.extend(
            [str(anchor_path)] + ([str(sess_dir / "session_anchor.jsonl")] if sess_dir else [])
        )
    dry_payload: Dict[str, Any] = {
        "status": "DRY_RUN",
        "dry_run": True,
        "passed": True,
        "project_root": str(effective_root),
        "handoff_template": metadata["handoff_template"],
        "would_write": would_write,
        "metadata": metadata,
    }
    if lint_report is not None:
        dry_payload["lint_report"] = lint_report
    if ctx_preview is not None:
        dry_payload["active_context"] = ctx_preview
    if compiled_prompt is not None:
        dry_payload["compiled_prompt"] = compiled_prompt
    print(json.dumps(dry_payload, indent=2, ensure_ascii=False))
    return 0


def persist_handoff_outputs(
    args: argparse.Namespace,
    effective_root: Path,
    ctx: Dict[str, Any],
    metadata: Dict[str, Any],
    compiled_prompt: Optional[str],
    write_dual_fn: Callable[..., None],
) -> int:
    """Persiste i file handoff/auto-checkpoint e stampa il prompt se richiesto."""
    out_dir = Path(ctx["output_dir"])
    latest_file = out_dir / "session_handoff_latest.json"
    prompt_file = out_dir / "next_session_prompt.md"
    active_ctx_path = effective_root / "nk_tracking" / "active_context.md"
    cli_turn = ctx["cli_turn"]
    is_auto = ctx["is_auto_checkpoint"]
    if args.checkpoint_turn is not None:
        fsm_cp_turn: Optional[int] = int(args.checkpoint_turn)
    elif is_auto and cli_turn is not None and 1 <= cli_turn <= 5:
        fsm_cp_turn = cli_turn
    else:
        fsm_cp_turn = None
    if is_auto:
        persist_fn = _cli_sym("_persist_auto_checkpoint_locked", _persist_auto_checkpoint_locked)
        return persist_fn(
            args,
            effective_root,
            ctx["effective_milestone"],
            ctx["shared_state_sha256"],
            ctx["staging_state_sha256"],
            ctx["eff_cid"],
            fsm_cp_turn,
            latest_file,
            prompt_file,
            active_ctx_path,
            ctx["sess_dir"],
            metadata,
            compiled_prompt,
            session_only=True,
        )
    write_dual_fn(
        effective_root,
        latest_file,
        ctx["sess_dir"],
        "session_handoff_latest.json",
        json.dumps(metadata, indent=2).encode("utf-8"),
    )
    if ctx["want_prompt"] and compiled_prompt is not None:
        write_dual_fn(
            effective_root,
            prompt_file,
            ctx["sess_dir"],
            "next_session_prompt.md",
            compiled_prompt.encode("utf-8"),
        )
        should_print = (
            args.compile_handoff_prompt
            or args.compile_state_handoff
            or args.compile_template_11
            or args.compile_task_prompt
        )
        if should_print:
            print(compiled_prompt)
    return 0


def _resolve_shard_domain_meta(
    sdata: Dict[str, Any],
    sid: str,
    slim_data: Dict[str, Any],
    unpacked: Dict[str, Any],
    dom_out: Dict[str, Any],
) -> Tuple[str, str, str]:
    dom_obj = sdata.get("domain")
    if isinstance(dom_obj, dict):
        dom_id = str(dom_obj.get("domain_id") or sid)
        dom_name = str(dom_obj.get("name", ""))
        dom_pri = str(dom_obj.get("primary_skill", ""))
        merged_kw = list(dict.fromkeys(list(dom_obj.get("keywords", [])) + list(unpacked.keys())))
        dom_out[dom_id] = {**dom_obj, "keywords": merged_kw}
        return dom_id, dom_name, dom_pri
    fallback_name = str(slim_data.get("domains", {}).get(sid, {}).get("name", ""))
    return sid, fallback_name, ""


def _merge_shard_skills_and_scripts(
    sdata: Dict[str, Any],
    dom_id: str,
    dom_name: str,
    sk_out: Dict[str, Any],
    sc_out: Dict[str, Any],
) -> None:
    for key, val in sdata.get("skills_index", {}).items():
        if isinstance(val, dict):
            sk_out[key] = {
                "name": key,
                "domain_id": dom_id,
                "domain_name": dom_name,
                "sector": val.get("sector", dom_name),
                "enable_mcp_tools": bool(val.get("enable_mcp_tools", False)),
                "path": val.get("path", f".agents/skills/{key}/SKILL.md"),
                "source_layer": val.get("source_layer", "production"),
                **val,
            }
    for key, val in sdata.get("scripts_index", {}).items():
        if isinstance(val, dict):
            sc_out[key] = {
                "name": key,
                "domain_id": dom_id,
                "domain_name": dom_name,
                "cli_flags": val.get("cli_flags", []),
                "classes": val.get("classes", []),
                "path": f"scripts/{key}",
                "source_layer": val.get("source_layer", "production"),
                **val,
            }


def _merge_shard_agents_and_intents(
    sdata: Dict[str, Any],
    dom_meta: Tuple[str, str, str],
    unpacked: Dict[str, Any],
    ag_out: Dict[str, Any],
    disp_out: Dict[str, Any],
) -> None:
    dom_id, dom_name, dom_pri = dom_meta
    for key, val in sdata.get("native_agents_index", {}).items():
        if isinstance(val, dict):
            ag_out[key] = {
                "name": key,
                "domain_id": dom_id,
                "domain_name": dom_name,
                "enable_write_tools": bool(val.get("enable_write_tools", False)),
                "enable_subagent_tools": bool(val.get("enable_subagent_tools", False)),
                "enable_mcp_tools": bool(val.get("enable_mcp_tools", False)),
                "path": val.get("path", f".agents/plugins/nk-gate/agents/{key}.md"),
                "source_layer": val.get("source_layer", "production"),
                **val,
            }
    for kw, ent in unpacked.items():
        if isinstance(ent, dict):
            rec: Dict[str, Any] = dict(ent)
        else:
            has_pair = isinstance(ent, list) and len(ent) >= 2
            pa, rm = (str(ent[0]), str(ent[1])) if has_pair else (dom_pri, str(ent))
            rec = {
                "domain_id": dom_id,
                "domain_name": dom_name,
                "primary_agent": pa,
                "recommended_mode": rm,
            }
        p_ag = str(rec.get("primary_agent", ""))
        if "scripts" not in rec and p_ag in SKILL_PRIMARY_SCRIPTS:
            rec["scripts"] = list(SKILL_PRIMARY_SCRIPTS[p_ag])
        disp_out[kw] = rec


def apply_domain_shard_entry(
    sdata: Dict[str, Any],
    sid: str,
    slim_data: Dict[str, Any],
    dom_out: Dict[str, Any],
    sk_out: Dict[str, Any],
    sc_out: Dict[str, Any],
    ag_out: Dict[str, Any],
    disp_out: Dict[str, Any],
) -> None:
    """Fonde uno shard dominio DOM-01..DOM-05 nei bucket di reidratazione del manifesto."""
    unpacked = unpack_shard_intent_table(sdata.get("intent_dispatch_table", {}))
    dom_meta = _resolve_shard_domain_meta(sdata, sid, slim_data, unpacked, dom_out)
    _merge_shard_skills_and_scripts(sdata, dom_meta[0], dom_meta[1], sk_out, sc_out)
    _merge_shard_agents_and_intents(sdata, dom_meta, unpacked, ag_out, disp_out)


def finalize_rehydrated_manifest(
    slim_data: Dict[str, Any],
    merged: Dict[str, Any],
    buckets: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """Applica i bucket reidratati sul dizionario manifesto preservando i default slim."""
    dom_out = buckets["domains"]
    if dom_out:
        for dk, dv in slim_data.get("domains", {}).items():
            dom_out.setdefault(dk, dv)
        merged["domains"] = dom_out
    for key in ("skills_index", "scripts_index", "intent_dispatch_table"):
        if buckets[key]:
            merged[key] = buckets[key]
    ag_out = buckets["native_agents_index"]
    if ag_out or "native_agents_index" not in merged:
        merged["native_agents_index"] = ag_out
    return merged


__all__ = [
    "apply_domain_shard_entry",
    "build_cli_handoff_context",
    "build_handoff_metadata",
    "compile_and_lint_handoff_prompt",
    "dispatch_standalone_subcommands",
    "emit_dry_run_handoff",
    "enrich_cli_runtime_state",
    "estimate_cli_tokens",
    "finalize_rehydrated_manifest",
    "persist_handoff_outputs",
    "resolve_cli_roots",
]
