# -*- coding: utf-8 -*-
"""Punto di ingresso CLI per nk_session_handoff."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from _internal.nk_common.facade_boot import resolve_facade_attr
from _internal.nk_common.win32_mutex import get_repo_batch_mutex_name as _win32_batch_mutex_name
from _internal.nk_session_handoff.cli_helpers import (  # noqa: F401
    _FACADES,
    Win32LockError,
    Win32LockTimeoutError,
    _build_parser,
    _handle_record_wave_cli,
    _normalize_cli_conv_id,
    _persist_auto_checkpoint_locked,
    _resolve_auto_t11_flag,
    _resolve_transcript_arg,
    _run_compact_checkpoint_mode,
    _run_serialize_mode,
    _write_dual_files,
    locate_transcript,
)
from _internal.nk_session_handoff.constants import (
    HANDOFF_VERSION,
    _resolve_git_executable,
    _workspace_root,
    resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.context_view import generate_active_context_view
from _internal.nk_session_handoff.ecosystem_scanner import resolve_hub_and_project_roots
from _internal.nk_session_handoff.handoff_engine import (  # noqa: F401
    build_handoff_manifest_v1,
    record_fsm_checkpoint,
    record_idle_checkpoint_anchor,
    record_wave_dispatch_anchor,
    record_wave_dispatch_from_raw,
    resume_from_anchor,
    serialize_handoff_v2,
)
from _internal.nk_session_handoff.lane_isolation import write_session_isolated_files  # noqa: F401
from _internal.nk_session_handoff.session_state import (  # noqa: F401
    Win32NamedMutex,
    _check_git_dirty_fast,
    _compute_staging_state_sha256,
    _compute_workspace_state_sha256,
    _has_dirty_staging_inprocess,
    _parse_optional_turn,
    _read_baseline_pass_rate,
    _read_baseline_tests_count,
    get_handoff_state_mutex_name,
    prune_session_tracking_dirs,
    select_auto_checkpoint_template,
)
from _internal.nk_session_handoff.templates_compiler import (
    compile_template_11_prompt,
    compile_template_12_state_handoff,
    persist_intent_brief,
)
from _internal.nk_session_handoff.transcript_cursor import _inspect_transcript_fast

try:
    from nk_transcript_tools import lint_prompt_text
except ImportError:
    from scripts.nk_transcript_tools import lint_prompt_text  # type: ignore[no-redef]

_CLEAN_STAGING_SHA = hashlib.sha256(b"CLEAN_STAGING").hexdigest()


def get_repo_batch_mutex_name(root: Union[str, Path]) -> str:
    """Restituisce il nome canonico Global\\NK_RepoBatchLock_<sha16> per compatibilita CLI."""
    return _win32_batch_mutex_name(root)


def _dispatch_early_cli_modes(args: Any, hub_root: Path, project_root: Path) -> Optional[int]:
    """Gestisce le modalita CLI anticipate serialize e compact_checkpoint."""
    if args.serialize:
        return _run_serialize_mode(args, hub_root, project_root)
    if getattr(args, "compact_checkpoint", False):
        return _run_compact_checkpoint_mode(args, hub_root, project_root)
    return None


def main(argv: Optional[List[str]] = None) -> int:
    """Genera metadati di handoff e prompt Template 11/12 o HANDOFF_V2."""
    args = _build_parser().parse_args(argv)
    eff_ws_root = Path(resolve_facade_attr(_FACADES, "_workspace_root", _workspace_root)).resolve()
    if args.root and args.project_root:
        hub_root, _ = resolve_hub_and_project_roots(Path(args.root))
        _, project_root = resolve_hub_and_project_roots(Path(args.project_root))
    elif args.root or args.project_root:
        hub_root, project_root = resolve_hub_and_project_roots(Path(args.root or args.project_root))
    else:
        hub_root, project_root = eff_ws_root, eff_ws_root
    effective_root = project_root

    if (early_rc := _dispatch_early_cli_modes(args, hub_root, project_root)) is not None:
        return early_rc

    eff_cid = _normalize_cli_conv_id(args.conversation_id)
    is_dry_run, is_auto_checkpoint = bool(args.dry_run), bool(args.auto_checkpoint)
    try:
        cli_turn = _parse_optional_turn(args.turn)
    except ValueError as exc:
        print(json.dumps({"status": "ERROR", "passed": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        return 2

    if args.record_wave is not None:
        return _handle_record_wave_cli(args, effective_root, eff_cid)

    force_template_11 = bool(args.compile_template_11 or args.compile_task_prompt)
    want_prompt = bool(is_auto_checkpoint or args.generate_prompt or args.compile_handoff_prompt or args.compile_state_handoff or force_template_11)
    need_staging_sha = is_auto_checkpoint or args.checkpoint_turn is not None or cli_turn is not None
    if need_staging_sha:
        staging_state_sha256: Optional[str] = _compute_staging_state_sha256(effective_root)
        staging_dirty_cached = staging_state_sha256 != _CLEAN_STAGING_SHA
    else:
        staging_state_sha256 = None
        staging_dirty_cached = _has_dirty_staging_inprocess(effective_root)
    use_template_11 = _resolve_auto_t11_flag(is_auto_checkpoint, force_template_11, staging_dirty_cached, cli_turn, args.checkpoint_turn)

    persisted_ib_path: Optional[Path] = None
    persisted_ib_sha256: Optional[str] = None
    if args.persist_brief_id and not is_dry_run:
        persisted_ib_path = persist_intent_brief(brief_id=args.persist_brief_id, prompt_text=args.prompt_text or "Intent Brief salvato da CLI.", project_root=str(effective_root))
        persisted_ib_sha256 = hashlib.sha256(persisted_ib_path.read_bytes()).hexdigest()

    shared_state_sha256: Optional[str] = None
    if is_auto_checkpoint or args.checkpoint_turn is not None or (want_prompt and not use_template_11) or persisted_ib_path is not None or args.resume_from_anchor or args.generate_active_context:
        shared_state_sha256 = _compute_workspace_state_sha256(effective_root)

    if not is_auto_checkpoint and args.checkpoint_turn is not None:
        if is_dry_run:
            cp_turn_check = _parse_optional_turn(args.checkpoint_turn)
            if cp_turn_check is None or not (1 <= cp_turn_check <= 5):
                raise ValueError(f"Il turno FSM deve essere compreso tra 1 e 5: {args.checkpoint_turn}")
            cp_res: Dict[str, Any] = {
                "event": "fsm_checkpoint", "type": "fsm_checkpoint", "event_type": "fsm_checkpoint",
                "turn": cp_turn_check, "gate_status": str(args.gate_status or "PASS").strip(),
                "milestone_id": str(args.milestone_id or "Auto-Saved Milestone").strip(),
                "state_sha256": shared_state_sha256, "staging_state_sha256": staging_state_sha256,
                "status": "DRY_RUN", "dry_run": True, "passed": True,
                "anchor_path": str(effective_root / "nk_tracking" / "anchor" / "session_anchor.jsonl"),
            }
        else:
            cp_res = record_fsm_checkpoint(
                turn=int(args.checkpoint_turn), gate_status=str(args.gate_status or "PASS"),
                milestone_id=str(args.milestone_id or "Auto-Saved Milestone"), root=effective_root,
                state_sha256_override=shared_state_sha256, staging_state_sha256=staging_state_sha256, conversation_id=eff_cid,
            )
        if not args.resume_from_anchor and not args.generate_active_context and not want_prompt and (persisted_ib_path is None or is_dry_run):
            print(json.dumps(cp_res, indent=2, ensure_ascii=False))
            return 0

    if not is_auto_checkpoint and args.resume_from_anchor:
        res_anchor = resume_from_anchor(root=effective_root, conversation_id=eff_cid, state_sha256_override=shared_state_sha256)
        print(json.dumps(res_anchor, indent=2, ensure_ascii=False))
        return 0 if res_anchor.get("passed") else 1

    if not is_auto_checkpoint and args.generate_active_context and not want_prompt:
        ctx_res = generate_active_context_view(root=effective_root, profile=str(args.profile or "generation"), dry_run=is_dry_run, conversation_id=eff_cid, state_sha256_override=shared_state_sha256, lane_id=getattr(args, "lane_id", None))
        print(json.dumps(ctx_res, indent=2, ensure_ascii=False))
        return 0 if ctx_res.get("passed") else 1

    transcript_path = _resolve_transcript_arg(args)
    output_dir = args.output_dir or str(effective_root / "nk_tracking" / "handoff")
    sess_dir = resolve_session_tracking_dir(effective_root, eff_cid) if not args.output_dir else None

    steps, total_chars, capsule, actual_tokens = _inspect_transcript_fast(transcript_path or "")
    estimated_tokens = max(1, total_chars // 4)
    tokens = actual_tokens if (actual_tokens is not None and actual_tokens > 0) else estimated_tokens

    dirty_files = staging_dirty_cached
    project_dirty_files = dirty_files if effective_root != eff_ws_root else False
    stash_patch = None
    if args.git_stash and not is_dry_run:
        dirty_files, stash_patch = _check_git_dirty_fast(effective_root, _resolve_git_executable(), stash_output_dir=output_dir if args.output_dir else None)
        if effective_root != eff_ws_root and effective_root.exists():
            project_dirty_files = dirty_files

    use_template_11 = _resolve_auto_t11_flag(is_auto_checkpoint, use_template_11 if not is_auto_checkpoint else force_template_11, dirty_files, cli_turn, args.checkpoint_turn)

    effective_milestone = str(args.milestone_id or "Auto-Saved Milestone").strip()
    metadata: Dict[str, Any] = {
        "version": HANDOFF_VERSION, "steps": steps, "tokens": tokens, "dirty_files": dirty_files,
        "project_root": str(effective_root), "project_dirty_files": project_dirty_files, "stash_patch": stash_patch,
        "baseline_tests": _read_baseline_tests_count(effective_root), "baseline_pass_rate_pct": _read_baseline_pass_rate(effective_root),
        "milestone": effective_milestone, "handoff_template": "Template 11" if use_template_11 else "Template 12",
        "standby_mode": not use_template_11, "unverified_claims": [],
    }
    if actual_tokens is not None:
        metadata["actual_tokens"], metadata["estimated_tokens"] = actual_tokens, estimated_tokens
    if eff_cid:
        metadata["conversation_id"] = eff_cid
    if cli_turn is not None:
        metadata["turn"] = cli_turn
    if shared_state_sha256 is not None:
        metadata["state_sha256"] = shared_state_sha256
    if staging_state_sha256 is not None:
        metadata["staging_state_sha256"] = staging_state_sha256
    if persisted_ib_path is not None and persisted_ib_sha256 is not None:
        metadata["intent_brief_path"], metadata["intent_brief_sha256"] = str(persisted_ib_path), persisted_ib_sha256
    if is_auto_checkpoint:
        turn_phase = f"TURN_{cli_turn}" if (cli_turn is not None and 1 <= cli_turn <= 5) else "IDLE_CHECKPOINT"
        metadata["turn_phase"] = turn_phase
        metadata["manifest"] = build_handoff_manifest_v1(
            hub_root, effective_root, str(eff_cid or ""), effective_milestone,
            "SESSION_HANDOFF" if use_template_11 else "PASSIVE_STATE_HANDOFF",
            "MODE_A_SOVEREIGN" if use_template_11 else "MODE_D_DISCOVERY",
            turn_phase if use_template_11 else "BYPASSED",
            "[3] NK-Python-Async-Builder" if use_template_11 else "[4] NK-Delta-Architect",
        )
        metadata["pending_actions"], metadata["last_failed_checks"] = [], []
        metadata["last_summary"] = f"Auto-checkpoint {metadata['handoff_template']} su {effective_milestone}."

    compiled_prompt: Optional[str] = None
    lint_report: Optional[Dict[str, Any]] = None
    lint_mode = "auto" if use_template_11 else "state-handoff"
    if want_prompt:
        compiled_prompt = compile_template_11_prompt(str(effective_root), effective_milestone, capsule) if use_template_11 else compile_template_12_state_handoff(str(effective_root), effective_milestone, capsule, state_sha256_override=shared_state_sha256)
        lint_fn = resolve_facade_attr(_FACADES, "lint_prompt_text", lint_prompt_text)
        lint_report, lint_rc = lint_fn(compiled_prompt, mode=lint_mode)
        metadata["prompt_lint"] = {"mode": lint_mode, "passed": bool(lint_report.get("passed", False)), "violations_count": int(lint_report.get("violations_count", 0))}
        if lint_rc != 0 and is_auto_checkpoint:
            print(json.dumps({"status": "LINT_FAILED", "passed": False, "mode": lint_mode, "lint_report": lint_report}, indent=2, ensure_ascii=False))
            return 1

    latest_file, prompt_file = Path(output_dir) / "session_handoff_latest.json", Path(output_dir) / "next_session_prompt.md"
    active_ctx_path, anchor_file_path = effective_root / "nk_tracking" / "active_context.md", effective_root / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    fsm_cp_turn: Optional[int] = int(args.checkpoint_turn) if args.checkpoint_turn is not None else (cli_turn if is_auto_checkpoint and cli_turn is not None and 1 <= cli_turn <= 5 else None)

    if is_dry_run:
        would_write = [str(latest_file)] + ([str(sess_dir / "session_handoff_latest.json")] if sess_dir else [])
        if want_prompt:
            would_write.extend([str(prompt_file)] + ([str(sess_dir / "next_session_prompt.md")] if sess_dir else []))
        ctx_preview: Optional[Dict[str, Any]] = None
        if is_auto_checkpoint or args.generate_active_context:
            ctx_preview = generate_active_context_view(root=effective_root, profile=str(args.profile or "generation"), dry_run=True, conversation_id=eff_cid, state_sha256_override=shared_state_sha256, lane_id=getattr(args, "lane_id", None))
            would_write.extend([str(active_ctx_path)] + ([str(sess_dir / "active_context.md")] if sess_dir else []))
        if is_auto_checkpoint:
            would_write.extend([str(anchor_file_path)] + ([str(sess_dir / "session_anchor.jsonl")] if sess_dir else []))
        dry_payload: Dict[str, Any] = {"status": "DRY_RUN", "dry_run": True, "passed": True, "project_root": str(effective_root), "handoff_template": metadata["handoff_template"], "would_write": would_write, "metadata": metadata}
        if lint_report is not None:
            dry_payload["lint_report"] = lint_report
        if ctx_preview is not None:
            dry_payload["active_context"] = ctx_preview
        if compiled_prompt is not None:
            dry_payload["compiled_prompt"] = compiled_prompt
        print(json.dumps(dry_payload, indent=2, ensure_ascii=False))
        return 0

    if is_auto_checkpoint:
        return _persist_auto_checkpoint_locked(
            args, effective_root, effective_milestone, shared_state_sha256, staging_state_sha256,
            eff_cid, fsm_cp_turn, latest_file, prompt_file, active_ctx_path, sess_dir, metadata, compiled_prompt,
        )

    _write_dual_files(effective_root, latest_file, sess_dir, "session_handoff_latest.json", json.dumps(metadata, indent=2).encode("utf-8"))
    if want_prompt and compiled_prompt is not None:
        _write_dual_files(effective_root, prompt_file, sess_dir, "next_session_prompt.md", compiled_prompt.encode("utf-8"))
        if args.compile_handoff_prompt or args.compile_state_handoff or args.compile_template_11 or args.compile_task_prompt:
            print(compiled_prompt)
    return 0
