# -*- coding: utf-8 -*-
"""Helper CLI, parser argparse, persistenza checkpoint, compact-checkpoint e serialize."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Dict, Optional

from _internal.nk_common.epistemic_firewall_rules import redact_pii_deterministic  # noqa: F401
from _internal.nk_common.facade_boot import resolve_facade_attr
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates  # noqa: F401
from _internal.nk_common.staging_manifest import is_reparse_entry  # noqa: F401
from _internal.nk_session_handoff.cli_t12_helpers import (  # noqa: F401
    _compile_executive_summary_md,
    _format_hard_deny_line,
    _global_json_t12_status,
    _has_active_template_12_state,
    _is_t12_json_active,
    _is_t12_prompt_file,
    _read_hard_denies_tail,
    _read_json_dict_safe,
    _render_compact_executive_summary,
    _sess_t12_status,
    _write_compact_handoff_targets,
    _write_dual_files,
)
from _internal.nk_session_handoff.constants import (
    _discover_default_transcript,
    resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.context_view import generate_active_context_view
from _internal.nk_session_handoff.handoff_engine import (
    record_fsm_checkpoint,
    record_idle_checkpoint_anchor,
    record_wave_dispatch_from_raw,
    serialize_handoff_v2,
)
from _internal.nk_session_handoff.lane_isolation import write_session_isolated_files  # noqa: F401
from _internal.nk_session_handoff.session_state import (
    Win32NamedMutex,
    _parse_optional_turn,
    get_handoff_state_mutex_name,
    prune_session_tracking_dirs,  # noqa: F401
    select_auto_checkpoint_template,
)
from _internal.nk_session_handoff.templates_compiler import persist_intent_brief

try:
    from nk_transcript_tools import locate_transcript
except ImportError:
    from scripts.nk_transcript_tools import locate_transcript  # type: ignore[no-redef]

try:
    from win32_2pc_engine import Win32LockError, Win32LockTimeoutError
except ImportError:
    from scripts.win32_2pc_engine import Win32LockError, Win32LockTimeoutError  # type: ignore[no-redef]

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")


def _persist_auto_checkpoint_locked(
    args: argparse.Namespace, effective_root: Path, effective_milestone: str,
    shared_state_sha256: Optional[str], staging_state_sha256: Optional[str],
    eff_cid: Optional[str], fsm_cp_turn: Optional[int], latest_file: Path,
    prompt_file: Path, active_ctx_path: Path, sess_dir: Optional[Path],
    metadata: Dict[str, Any], compiled_prompt: Optional[str],
) -> int:
    repo_hash16 = hashlib.sha256(os.path.realpath(str(effective_root)).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:16]
    mutex_cls = resolve_facade_attr(_FACADES, "Win32NamedMutex", Win32NamedMutex)
    try:
        with ExitStack() as stack:
            stack.enter_context(mutex_cls(f"Global\\NK_HandoffWorker_{repo_hash16}", timeout_ms=0, is_path=False))
            stack.enter_context(mutex_cls(get_handoff_state_mutex_name(effective_root.resolve()), timeout_ms=2000, is_path=False))
            gate_st = str(args.gate_status or "PASS")
            anchor_res = (
                record_fsm_checkpoint(turn=fsm_cp_turn, gate_status=gate_st, milestone_id=effective_milestone, root=effective_root, state_sha256_override=shared_state_sha256, staging_state_sha256=staging_state_sha256, conversation_id=eff_cid, already_locked=True)
                if fsm_cp_turn is not None
                else record_idle_checkpoint_anchor(gate_status=gate_st, milestone_id=effective_milestone, root=effective_root, state_sha256_override=shared_state_sha256, staging_state_sha256=staging_state_sha256, conversation_id=eff_cid, handoff_template=metadata["handoff_template"], already_locked=True)
            )
            _write_dual_files(effective_root, latest_file, sess_dir, "session_handoff_latest.json", json.dumps(metadata, indent=2, ensure_ascii=False).encode("utf-8"), already_locked=True)
            ctx_res = generate_active_context_view(root=effective_root, profile=str(args.profile or "generation"), dry_run=False, conversation_id=eff_cid, state_sha256_override=shared_state_sha256, lane_id=getattr(args, "lane_id", None), already_locked=True)
            if compiled_prompt is not None:
                _write_dual_files(effective_root, prompt_file, sess_dir, "next_session_prompt.md", compiled_prompt.encode("utf-8"), already_locked=True)
    except (Win32LockTimeoutError, Win32LockError) as lock_exc:
        print(json.dumps({"status": "SKIPPED_LOCK_BUSY", "passed": True, "skipped": True, "reason": str(lock_exc), "project_root": str(effective_root)}, indent=2, ensure_ascii=False))
        return 0
    cp_receipt: Dict[str, Any] = {
        "status": "CHECKPOINT_SAVED", "passed": bool(ctx_res.get("passed", True)), "project_root": str(effective_root),
        "handoff_template": metadata["handoff_template"], "latest_path": str(latest_file), "prompt_path": str(prompt_file),
        "active_context_path": str(ctx_res.get("output_path", active_ctx_path)), "anchor_recorded": anchor_res is not None, "metadata": metadata,
    }
    print(json.dumps(cp_receipt, indent=2, ensure_ascii=False))
    return 0 if cp_receipt["passed"] else 1


def _normalize_cli_conv_id(raw_cid: Optional[str]) -> Optional[str]:
    """Normalizza conversation_id CLI scartando valori vuoti o 'auto'."""
    clean = str(raw_cid or "").strip()
    return None if (not clean or clean.lower() == "auto") else clean


def _resolve_auto_t11_flag(
    is_auto_checkpoint: bool, force_template_11: bool, dirty: bool, cli_turn: Optional[int], cp_turn: Optional[int]
) -> bool:
    """Seleziona Template 11/12 forzando Template 12 su idle checkpoint per coerenza --handoff-verify."""
    if not is_auto_checkpoint:
        return force_template_11
    if force_template_11:
        return True
    if cp_turn is None and (cli_turn is None or cli_turn == 0):
        return False
    return select_auto_checkpoint_template(dirty, cli_turn) == "Template 11"


def _handle_record_wave_cli(
    args: argparse.Namespace, effective_root: Path, eff_cid: Optional[str]
) -> int:
    """Esegue --record-wave validando JSON/indice e registrando wave_dispatch nell'anchor."""
    try:
        res = record_wave_dispatch_from_raw(
            str(args.record_wave), milestone_id=str(args.milestone_id or "Auto-Saved Milestone"),
            gate_status=str(args.gate_status or "DISPATCHED"), root=effective_root,
            conversation_id=eff_cid, dry_run=bool(args.dry_run),
        )
    except (ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "ERROR", "passed": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        return 2
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("passed") else 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NK Hub Generation Session Handoff & Template 11/12 Prompt Compiler 1.0.0-Generation")
    parser.add_argument("--transcript", required=False, default=None, help="Percorso al file transcript.jsonl")
    parser.add_argument("--output-dir", required=False, default=None, help="Directory di destinazione handoff")
    parser.add_argument("--project-root", required=False, default=None, help="Percorso radice del progetto")
    parser.add_argument("--generate-prompt", action="store_true", help="Genera next_session_prompt.md (Template 12)")
    parser.add_argument("--compile-handoff-prompt", action="store_true", help="Genera Template 12")
    parser.add_argument("--compile-state-handoff", action="store_true", help="Alias Template 12")
    parser.add_argument("--compile-template-11", action="store_true", help="Genera Template 11")
    parser.add_argument("--compile-task-prompt", action="store_true", help="Compila Template 11")
    parser.add_argument("--persist-brief-id", required=False, default=None, help="ID dell'Intent Brief")
    parser.add_argument("--prompt-text", required=False, default="", help="Testo dell'Intent Brief")
    parser.add_argument("--root", required=False, default=None, help="Percorso radice workspace")
    parser.add_argument("--checkpoint-turn", type=int, required=False, default=None, help="Turno FSM (1..5)")
    parser.add_argument("--gate-status", type=str, required=False, default="PASS", help="Stato del gate FSM")
    parser.add_argument("--milestone-id", type=str, required=False, default="", help="Milestone Anchor ID")
    parser.add_argument("--resume-from-anchor", action="store_true", help="Ripristina ultimo checkpoint FSM")
    parser.add_argument("--generate-active-context", action="store_true", help="Genera active_context.md")
    parser.add_argument("--profile", type=str, required=False, default="generation", help="Profilo budget token")
    parser.add_argument("--git-stash", action="store_true", help="Controlla git diff generando stash_patch")
    parser.add_argument("--auto-checkpoint", action="store_true", help="Esegue checkpoint atomico unificato")
    parser.add_argument("--compact-checkpoint", action="store_true", help="Materializza sincronamente HANDOFF_V2, active_context.md ed executive_summary")
    parser.add_argument("--serialize", action="store_true", help="Serializza envelope HANDOFF_V2 deterministico")
    parser.add_argument("--ecosystem-scan", action="store_true", help="Include NK_Hub e NK_External_Projects/*")
    parser.add_argument("--mode", choices=("PASSIVE_STANDBY", "ACTIVE_CONTINUATION"), default="PASSIVE_STANDBY", help="Modalita handoff v2")
    parser.add_argument("--target-repos", type=str, required=False, default=None, help="Repository target separati da virgola")
    parser.add_argument("--json", action="store_true", help="Stampa output JSON strutturato")
    parser.add_argument("--dry-run", action="store_true", help="Simula senza scrivere su disco")
    parser.add_argument("--conversation-id", type=str, required=False, default=None, help="ID conversazione")
    parser.add_argument("--turn", type=str, required=False, default=None, help="Turno FSM corrente (0..5)")
    parser.add_argument("--lane-id", type=str, required=False, default=None, help="Lane di staging isolata (.staging/lanes/<id>/)")
    parser.add_argument("--record-wave", type=str, required=False, default=None, help="Registra wave_dispatch JSON nell'anchor")
    return parser


def _resolve_transcript_arg(args: argparse.Namespace) -> Optional[str]:
    loc_fn = resolve_facade_attr(_FACADES, "locate_transcript", locate_transcript)
    tp, cid = args.transcript, _normalize_cli_conv_id(getattr(args, "conversation_id", None))
    if not tp and cid:
        try:
            tp = str(loc_fn(conversation_id=cid)[0].get("transcript_path") or "") or None
        except Exception:
            tp = None
    return _discover_default_transcript() if (not tp and not cid) else tp


def _persist_serialized_handoff_outputs(
    args: argparse.Namespace, project_root: Path, cid: Optional[str], ser_res: Dict[str, Any]
) -> None:
    out_dir = Path(args.output_dir) if args.output_dir else (project_root / "nk_tracking" / "handoff")
    latest_file, prompt_file = out_dir / "session_handoff_latest.json", out_dir / "next_session_prompt.md"
    ser_res["handoff_path"], ser_res["latest_json_path"] = str(prompt_file), str(latest_file)
    if args.dry_run:
        return
    sess_dir = resolve_session_tracking_dir(project_root, cid) if not args.output_dir else None
    mutex_cls = resolve_facade_attr(_FACADES, "Win32NamedMutex", Win32NamedMutex)
    with mutex_cls(get_handoff_state_mutex_name(project_root.resolve()), timeout_ms=2000, is_path=False):
        _write_dual_files(project_root, prompt_file, sess_dir, "next_session_prompt.md", ser_res["compiled_markdown"].encode("utf-8"), already_locked=True)
        _write_dual_files(project_root, latest_file, sess_dir, "session_handoff_latest.json", json.dumps(ser_res["envelope"], indent=2, ensure_ascii=False).encode("utf-8"), already_locked=True)


def _prepare_serialize_inputs(args: argparse.Namespace, project_root: Path) -> Dict[str, Any]:
    cli_turn = _parse_optional_turn(getattr(args, "turn", None))
    cli_ms = (getattr(args, "milestone_id", "") or "").strip() or None
    tp = _resolve_transcript_arg(args)
    target_repos = [r.strip() for r in args.target_repos.split(",") if r.strip()] if args.target_repos else None
    if args.persist_brief_id and not args.dry_run and args.prompt_text:
        persist_intent_brief(brief_id=args.persist_brief_id, prompt_text=args.prompt_text, project_root=str(project_root))
    return {"cli_turn": cli_turn, "cli_ms": cli_ms, "tp": tp, "target_repos": target_repos}


def _serialize_and_check_lint(
    args: argparse.Namespace, hub_root: Path, project_root: Path,
    cid: Optional[str], ctx: Dict[str, Any], ser_mode: str,
) -> Optional[Dict[str, Any]]:
    ser_res = serialize_handoff_v2(
        hub_root=hub_root, project_root=project_root, mode=ser_mode,
        ecosystem_scan=bool(args.ecosystem_scan), conversation_id=cid,
        transcript_path=Path(ctx["tp"]) if ctx["tp"] else None, active_brief_id=args.persist_brief_id,
        target_repo_ids=ctx["target_repos"], prompt_text=args.prompt_text or None,
        milestone_id=ctx["cli_ms"], turn=ctx["cli_turn"],
    )
    lint_res = ser_res["lint_result"]
    if not bool(lint_res.get("passed", False)) or int(lint_res.get("return_code", 0)) != 0:
        print(json.dumps({"status": "LINT_FAILED", "passed": False, "lint_result": lint_res}, indent=2, ensure_ascii=False))
        return None
    return ser_res


def _run_serialize_mode(args: argparse.Namespace, hub_root: Path, project_root: Path) -> int:
    cid = _normalize_cli_conv_id(getattr(args, "conversation_id", None))
    try:
        ctx = _prepare_serialize_inputs(args, project_root)
    except ValueError as exc:
        print(json.dumps({"status": "ERROR", "passed": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        return 2

    ser_res = _serialize_and_check_lint(args, hub_root, project_root, cid, ctx, str(args.mode or "PASSIVE_STANDBY"))
    if ser_res is None:
        return 1

    _persist_serialized_handoff_outputs(args, project_root, cid, ser_res)
    if args.json:
        print(json.dumps(ser_res, indent=2, ensure_ascii=False))
    else:
        md_out = ser_res["compiled_markdown"]
        print(md_out, end="" if md_out.endswith("\n") else "\n")
    return 0


def _run_compact_checkpoint_mode(args: argparse.Namespace, hub_root: Path, project_root: Path) -> int:
    """Materializza sincronamente HANDOFF_V2, active_context.md ed executive_summary_<cid>.md."""
    cid = _normalize_cli_conv_id(getattr(args, "conversation_id", None))
    safe_cid = cid or "default"
    try:
        ctx = _prepare_serialize_inputs(args, project_root)
    except ValueError as exc:
        print(json.dumps({"status": "ERROR", "passed": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        return 2
    out_dir = Path(args.output_dir) if args.output_dir else (project_root / "nk_tracking" / "handoff")
    sess_dir = resolve_session_tracking_dir(project_root, cid) if not args.output_dir else None
    preserve_t12 = _has_active_template_12_state(project_root, sess_dir, conv_id=cid)
    ser_mode = "PASSIVE_STANDBY" if preserve_t12 else str(args.mode or "PASSIVE_STANDBY")
    ser_res = _serialize_and_check_lint(args, hub_root, project_root, cid, ctx, ser_mode)
    if ser_res is None:
        return 1
    return _render_compact_executive_summary(args, project_root, cid, safe_cid, ser_res, preserve_t12, sess_dir, out_dir)
