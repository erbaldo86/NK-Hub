# -*- coding: utf-8 -*-
"""Punto di ingresso CLI, helper Template 12, executive summary e reidratazione shard."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from _internal.nk_common import resolve_facade_attr, unpack_shard_intent_table as _unpack_shard_intents
from _internal.nk_common.epistemic_firewall_rules import T12_START, redact_pii_deterministic
from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.nvme_storage_guards import get_repo_batch_mutex_name as _win32_batch_mutex_name
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_session_handoff import _inspect_transcript_fast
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
    _run_registry_mode,
    _run_serialize_mode,
    generate_active_context_view,
    locate_transcript,
)
from _internal.nk_session_handoff.constants import (
    HANDOFF_VERSION,
    _SAFE_SESSION_CONV_ID_RE,
    _resolve_git_executable,
    _workspace_root,
    compile_template_11_prompt,
    compile_template_12_state_handoff,
    persist_intent_brief,
    resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.ecosystem_scanner import (
    _read_tail_lines,
    resolve_hub_and_project_roots,
)
from _internal.nk_session_handoff.handoff_engine import (  # noqa: F401
    build_handoff_manifest_v1,
    record_fsm_checkpoint,
    record_idle_checkpoint_anchor,
    record_wave_dispatch_anchor,
    record_wave_dispatch_from_raw,
    resume_from_anchor,
    serialize_handoff_v2,
    write_session_isolated_files,
)
from _internal.nk_session_handoff.registry_taxonomy import SKILL_PRIMARY_SCRIPTS
from _internal.nk_session_handoff.session_state import (  # noqa: F401
    SESSION_RETENTION_LIMIT,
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

try:
    from nk_transcript_tools import lint_prompt_text
except ImportError:
    from scripts.nk_transcript_tools import lint_prompt_text  # type: ignore[no-redef]

_CLEAN_STAGING_SHA = hashlib.sha256(b"CLEAN_STAGING").hexdigest()
_PARENT_MODS = ("_internal.nk_session_handoff.cli_helpers", "scripts._internal.nk_session_handoff.cli_helpers")
_ORIG_IS_REPARSE_ENTRY = is_reparse_entry
_ORIG_GENERATE_ACTIVE_CONTEXT_VIEW = generate_active_context_view
_ORIG_WIN32_NAMED_MUTEX = Win32NamedMutex


def _parent_attr(name: str, local_val: Any, orig_val: Any, *, check_facades: bool = False) -> Any:
    """Risolve un simbolo preservando monkeypatch su modulo corrente, cli_helpers o facciata."""
    if local_val is not orig_val:
        return local_val
    parent_val = resolve_facade_attr(_PARENT_MODS, name, orig_val)
    if parent_val is not orig_val:
        return parent_val
    return resolve_facade_attr(_FACADES, name, local_val) if check_facades else local_val


def _write_dual_files(
    effective_root: Path, dst_file: Path, sess_dir: Optional[Path], sess_name: str,
    payload: bytes, *, already_locked: bool = False,
) -> None:
    """Scrive atomicamente un artefatto handoff nella sessione isolata e nel puntatore condiviso."""
    write_session_isolated_files(effective_root, sess_dir, sess_name, payload, dst_file, already_locked=already_locked)
    if sess_dir is not None:
        prune_session_tracking_dirs(effective_root, active_conversation_id=sess_dir.name, max_sessions=SESSION_RETENTION_LIMIT)


_ORIG_WRITE_DUAL_FILES = _write_dual_files


def _read_json_dict_safe(cand: Path) -> Optional[Dict[str, Any]]:
    reparse_fn = _parent_attr("is_reparse_entry", is_reparse_entry, _ORIG_IS_REPARSE_ENTRY)
    if not cand.is_file() or reparse_fn(cand):
        return None
    try:
        data = json.loads(cand.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, UnicodeDecodeError, ValueError):
        return None

def _is_t12_json_active(data: Mapping[str, Any]) -> bool:
    return data.get("handoff_template") == "Template 12" or data.get("standby_mode") is True

def _is_t12_prompt_file(prompt_p: Path) -> bool:
    reparse_fn = _parent_attr("is_reparse_entry", is_reparse_entry, _ORIG_IS_REPARSE_ENTRY)
    if not prompt_p.is_file() or reparse_fn(prompt_p):
        return False
    try:
        txt = prompt_p.read_text(encoding="utf-8", errors="replace")
        return T12_START in txt or "PASSIVE_SESSION_STATE_HANDOFF" in txt
    except OSError:
        return False

def _sess_t12_status(sess_dir: Path) -> Optional[bool]:
    reparse_fn = _parent_attr("is_reparse_entry", is_reparse_entry, _ORIG_IS_REPARSE_ENTRY)
    sess_json = _read_json_dict_safe(sess_dir / "session_handoff_latest.json")
    sess_prompt = sess_dir / "next_session_prompt.md"
    has_prompt = sess_prompt.is_file() and not reparse_fn(sess_prompt)
    if sess_json is None and not has_prompt:
        return None
    return (sess_json is not None and _is_t12_json_active(sess_json)) or _is_t12_prompt_file(sess_prompt)

def _global_json_t12_status(project_root: Path, conv_id: Optional[str]) -> Optional[bool]:
    glob_json = _read_json_dict_safe(project_root / "nk_tracking" / "handoff" / "session_handoff_latest.json")
    if glob_json is None:
        return None
    rec_cid, clean_cid = str(glob_json.get("conversation_id") or "").strip(), str(conv_id or "").strip()
    if clean_cid and rec_cid and rec_cid != clean_cid:
        return False
    if _is_t12_json_active(glob_json):
        return True
    return False if (clean_cid and rec_cid == clean_cid) else None


def _has_active_template_12_state(project_root: Path, sess_dir: Optional[Path], *, conv_id: Optional[str] = None) -> bool:
    """True se e gia attivo un puntatore Template 12 della stessa sessione da preservare senza clobber."""
    if sess_dir is not None and (sess_status := _sess_t12_status(sess_dir)) is not None:
        return sess_status
    if (glob_status := _global_json_t12_status(project_root, conv_id)) is not None:
        return glob_status
    return _is_t12_prompt_file(project_root / "nk_tracking" / "handoff" / "next_session_prompt.md")


def _read_hard_denies_tail(conv_id: Optional[str], max_items: int = 10) -> List[Dict[str, Any]]:
    """Legge gli ultimi eventi da %TEMP%/nk_hooks/hard_denies_<cid>.jsonl se presente."""
    if not conv_id or not _SAFE_SESSION_CONV_ID_RE.fullmatch(conv_id):
        return []
    reparse_fn = _parent_attr("is_reparse_entry", is_reparse_entry, _ORIG_IS_REPARSE_ENTRY)
    events: List[Dict[str, Any]] = []
    for cand_dir in iter_hooks_temp_dir_candidates():
        hd_file = cand_dir / f"hard_denies_{conv_id}.jsonl"
        if not hd_file.is_file() or reparse_fn(hd_file):
            continue
        for ln in _read_tail_lines(hd_file, max_bytes=32768):
            try:
                rec = json.loads(ln)
                if isinstance(rec, dict):
                    events.append(rec)
            except ValueError:
                continue
        if events:
            break
    return events[-max_items:]


def _format_hard_deny_line(rec: Dict[str, Any]) -> str:
    ts = str(rec.get("timestamp") or rec.get("ts") or "-")[:32]
    code = str(rec.get("reason_code") or rec.get("code") or "DENY").strip()
    target = str(rec.get("target") or rec.get("tool_name") or "-").strip()
    reason_raw = str(rec.get("reason") or "Blocco automatico attivo.").strip()
    reason_clean, _ = redact_pii_deterministic(reason_raw)
    return f"* `[{ts}]` **{code}** su `{target}`: {reason_clean.replace(chr(13), ' ').replace(chr(10), ' ')[:140]}"


def _compile_executive_summary_md(
    safe_cid: str, ser_res: Dict[str, Any], hard_denies: List[Dict[str, Any]], preserved_t12: bool,
) -> str:
    """Compila executive_summary_<cid>.md sintetico in italiano conforme STE100."""
    env = ser_res["envelope"]
    lines = [
        f"# Executive Summary Checkpoint: `{safe_cid}`", "",
        f"* **Milestone:** `{env.get('milestone', 'Auto-Saved Milestone')}`",
        f"* **Turno FSM:** `{env.get('turn', 0)}` (`{env.get('turn_phase', 'IDLE_CHECKPOINT')}`)",
        f"* **Token Contesto:** `{env.get('tokens', 0)}` | **Step:** `{env.get('steps', 0)}`",
        f"* **Baseline Test:** `{env.get('baseline_tests', 0)}` (`{env.get('baseline_pass_rate_pct', 100.0):.1f}%`)",
        f"* **Template 12 Preservato:** `{'SI' if preserved_t12 else 'NO'}`",
        "", "## Hard-Deny Automatici (Coda Recente)",
    ]
    if hard_denies:
        lines.extend(_format_hard_deny_line(ev) for ev in hard_denies)
    else:
        lines.append("* Nessun hard-deny registrato nella sessione corrente.")
    return "\n".join(lines) + "\n"


def _write_compact_handoff_targets(
    project_root: Path, sess_dir: Optional[Path], out_dir: Path, safe_cid: str,
    ser_res: Dict[str, Any], preserve_t12: bool,
) -> str:
    write_fn = _parent_attr("_write_dual_files", _write_dual_files, _ORIG_WRITE_DUAL_FILES)
    if preserve_t12:
        cp_v2 = out_dir / f"compact_checkpoint_{safe_cid}.json"
        write_fn(project_root, cp_v2, sess_dir, f"compact_checkpoint_{safe_cid}.json", json.dumps(ser_res["envelope"], indent=2, ensure_ascii=False).encode("utf-8"), already_locked=True)
        return str(cp_v2)
    prompt_file, latest_file = out_dir / "next_session_prompt.md", out_dir / "session_handoff_latest.json"
    write_fn(project_root, prompt_file, sess_dir, "next_session_prompt.md", ser_res["compiled_markdown"].encode("utf-8"), already_locked=True)
    write_fn(project_root, latest_file, sess_dir, "session_handoff_latest.json", json.dumps(ser_res["envelope"], indent=2, ensure_ascii=False).encode("utf-8"), already_locked=True)
    return str(prompt_file)


def _render_compact_executive_summary(
    args: argparse.Namespace, project_root: Path, cid: Optional[str], safe_cid: str,
    ser_res: Dict[str, Any], preserve_t12: bool, sess_dir: Optional[Path], out_dir: Path,
) -> int:
    """Compila executive_summary_<cid>.md ed esegue persistenza sincronizzata del compact checkpoint."""
    hard_denies = _read_hard_denies_tail(cid)
    exec_sum_md = _compile_executive_summary_md(safe_cid, ser_res, hard_denies, preserve_t12)
    exec_sum_file = out_dir / f"executive_summary_{safe_cid}.md"
    if args.dry_run:
        print(json.dumps({"status": "DRY_RUN", "dry_run": True, "passed": True, "preserved_template_12": preserve_t12, "executive_summary_path": str(exec_sum_file), "hard_denies_count": len(hard_denies)}, indent=2, ensure_ascii=False))
        return 0
    mutex_cls = _parent_attr("Win32NamedMutex", Win32NamedMutex, _ORIG_WIN32_NAMED_MUTEX, check_facades=True)
    gen_ctx_fn = _parent_attr("generate_active_context_view", generate_active_context_view, _ORIG_GENERATE_ACTIVE_CONTEXT_VIEW)
    write_fn = _parent_attr("_write_dual_files", _write_dual_files, _ORIG_WRITE_DUAL_FILES)
    with mutex_cls(get_handoff_state_mutex_name(project_root.resolve()), timeout_ms=2000, is_path=False):
        v2_path = _write_compact_handoff_targets(project_root, sess_dir, out_dir, safe_cid, ser_res, preserve_t12)
        ctx_res = gen_ctx_fn(root=project_root, profile=str(args.profile or "generation"), dry_run=False, conversation_id=cid, state_sha256_override=ser_res["envelope"]["state_sha256"], lane_id=getattr(args, "lane_id", None), already_locked=True, session_only=True)
        write_fn(project_root, exec_sum_file, sess_dir, f"executive_summary_{safe_cid}.md", exec_sum_md.encode("utf-8"), already_locked=True)
    receipt = {
        "status": "COMPACT_CHECKPOINT_SAVED", "passed": bool(ctx_res.get("passed", True)),
        "project_root": str(project_root), "conversation_id": cid or "",
        "preserved_template_12": preserve_t12, "handoff_v2_path": v2_path,
        "active_context_path": str(ctx_res.get("output_path", project_root / "nk_tracking" / "active_context.md")),
        "executive_summary_path": str(exec_sum_file), "hard_denies_count": len(hard_denies),
    }
    print(json.dumps(receipt, indent=2, ensure_ascii=False))
    return 0 if receipt["passed"] else 1


def get_repo_batch_mutex_name(root: Union[str, Path]) -> str:
    """Restituisce il nome canonico Global\\NK_RepoBatchLock_<sha16> per compatibilita CLI."""
    return _win32_batch_mutex_name(root)


_MEM_BOOL_FLAGS: Tuple[Tuple[str, str], ...] = (
    ("--memory", "Attiva il motore di memoria episodica 3-Tier"), ("--recall", "Esegue ricerca ibrida RRF"),
    ("--append", "Aggiunge un episodio"), ("--tier1-sync", "Sincronizza tier1_active_capsule.json"), ("--consolidate", "Consolida episodi simili"),
)
_MEM_STR_FLAGS: Tuple[Tuple[str, str], ...] = (
    ("--base-dir", "Directory base memoria"), ("--domain", "Dominio NK o alias"), ("--query", "Query --recall"),
    ("--title", "Titolo episodio"), ("--content", "Contenuto episodio"), ("--tags", "Tag separati da virgola"), ("--output", "Output capsula Tier-1"),
)


def _build_handoff_cli_parser() -> argparse.ArgumentParser:
    parser = _build_parser()
    for flag, hlp in _MEM_BOOL_FLAGS:
        parser.add_argument(flag, action="store_true", help=hlp)
    for flag, hlp in _MEM_STR_FLAGS:
        parser.add_argument(flag, type=str, default=None, help=hlp)
    parser.add_argument("--threshold", type=float, default=None, help="Soglia coseno per --consolidate")
    return parser


def _run_memory_cli(args: Any) -> int:
    sub_argv: List[str] = []
    for attr, flag in (("base_dir", "--base-dir"), ("domain", "--domain"), ("query", "--query"), ("title", "--title"), ("content", "--content"), ("tags", "--tags"), ("output", "--output"), ("threshold", "--threshold")):
        if (val := getattr(args, attr, None)) is not None:
            sub_argv.extend([flag, str(val)])
    if (prof_val := getattr(args, "profile", None)) is not None and str(prof_val).strip():
        sub_argv.extend(["--profile", str(prof_val).strip()])
    for attr, flag in (("recall", "--recall"), ("append", "--append"), ("tier1_sync", "--tier1-sync"), ("consolidate", "--consolidate"), ("json", "--json")):
        if getattr(args, attr, False):
            sub_argv.append(flag)
    return int(importlib.import_module("_internal.memory_3tier_engine.engine_core").main(sub_argv))


def _run_release_zip_mode(hub_root: Path, out_zip_raw: str) -> int:
    from _internal.nk_common.release_packager import build_release_zip

    try:
        res = build_release_zip(hub_root, Path(out_zip_raw))
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "ERROR", "passed": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        return 1
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("passed") else 1


def _dispatch_early_cli_modes(args: Any, hub_root: Path, project_root: Path) -> Optional[int]:
    """Gestisce le modalita CLI anticipate memory, release zip, serialize, compact_checkpoint e registry."""
    if getattr(args, "build_release_zip", None):
        return _run_release_zip_mode(hub_root, str(args.build_release_zip))
    if getattr(args, "memory", False):
        return _run_memory_cli(args)
    if getattr(args, "sync_registry", False) or getattr(args, "verify_registry", False):
        return _run_registry_mode(args, project_root)
    if args.serialize:
        return _run_serialize_mode(args, hub_root, project_root)
    if getattr(args, "compact_checkpoint", False):
        return _run_compact_checkpoint_mode(args, hub_root, project_root)
    return None


def main(argv: Optional[List[str]] = None) -> int:
    """Genera metadati di handoff e prompt Template 11/12 o HANDOFF_V2."""
    args = _build_handoff_cli_parser().parse_args(argv)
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
        ctx_res = generate_active_context_view(root=effective_root, profile=str(args.profile or "generation"), dry_run=is_dry_run, conversation_id=eff_cid, state_sha256_override=shared_state_sha256, lane_id=getattr(args, "lane_id", None), session_only=True)
        print(json.dumps(ctx_res, indent=2, ensure_ascii=False))
        return 0 if ctx_res.get("passed") else 1

    transcript_path = _resolve_transcript_arg(args)
    output_dir = args.output_dir or str(effective_root / "nk_tracking" / "handoff")
    sess_dir = resolve_session_tracking_dir(effective_root, eff_cid) if not args.output_dir else None

    steps, total_chars, capsule, actual_tokens = _inspect_transcript_fast(transcript_path or "")
    estimated_tokens = _estimate_cli_tokens(total_chars)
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
            "[1] NK-Python-Async-Builder" if use_template_11 else "[0] NK-System-Architect",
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
        return _persist_auto_checkpoint_locked(args, effective_root, effective_milestone, shared_state_sha256, staging_state_sha256, eff_cid, fsm_cp_turn, latest_file, prompt_file, active_ctx_path, sess_dir, metadata, compiled_prompt, session_only=True)

    _write_dual_files(effective_root, latest_file, sess_dir, "session_handoff_latest.json", json.dumps(metadata, indent=2).encode("utf-8"))
    if want_prompt and compiled_prompt is not None:
        _write_dual_files(effective_root, prompt_file, sess_dir, "next_session_prompt.md", compiled_prompt.encode("utf-8"))
        if args.compile_handoff_prompt or args.compile_state_handoff or args.compile_template_11 or args.compile_task_prompt:
            print(compiled_prompt)
    return 0


def _estimate_cli_tokens(total_chars: int) -> int:
    return max(1, total_chars // 4) if total_chars > 0 else 0


def _resolve_fallback_shard_path(base_dir: Path, rel_p: str) -> Optional[Path]:
    if base_dir.parent.name == ".staging":
        return base_dir.parent.parent / "nk_genome" / rel_p
    if base_dir.parent.parent.name == "lanes" and base_dir.parent.parent.parent.name == ".staging":
        return base_dir.parents[3] / "nk_genome" / rel_p
    return None


def _load_shard_json(base_dir: Path, rel_p: str) -> Optional[Dict[str, Any]]:
    sf = base_dir / rel_p
    if not sf.is_file() and (alt := _resolve_fallback_shard_path(base_dir, rel_p)) is not None and alt.is_file():
        sf = alt
    if not sf.is_file():
        return None
    try:
        sdata = json.loads(sf.read_text(encoding="utf-8"))
        return sdata if isinstance(sdata, dict) else None
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def _apply_dom00_shard(sdata: Dict[str, Any], merged: Dict[str, Any]) -> None:
    if "global_hygiene_profile" in sdata:
        merged["global_hygiene_profile"] = sdata["global_hygiene_profile"]
    if "docs_and_setup_index" in sdata:
        merged["docs_and_setup_index"] = {k: {"name": k, **v} for k, v in sdata["docs_and_setup_index"].items() if isinstance(v, dict)}
    if sdata.get("milestone_anchor_id"):
        merged["milestone_anchor_id"] = sdata["milestone_anchor_id"]


def _apply_domain_shard_entry(
    sdata: Dict[str, Any], sid: str, slim_data: Dict[str, Any], dom_out: Dict[str, Any],
    sk_out: Dict[str, Any], sc_out: Dict[str, Any], ag_out: Dict[str, Any], disp_out: Dict[str, Any],
) -> None:
    unpacked = _unpack_shard_intents(sdata.get("intent_dispatch_table", {}))
    dom_obj = sdata.get("domain")
    if isinstance(dom_obj, dict):
        dom_id, dom_name, dom_pri = str(dom_obj.get("domain_id") or sid), str(dom_obj.get("name", "")), str(dom_obj.get("primary_skill", ""))
        dom_out[dom_id] = {**dom_obj, "keywords": list(dict.fromkeys(list(dom_obj.get("keywords", [])) + list(unpacked.keys())))}
    else:
        dom_id, dom_name, dom_pri = sid, str(slim_data.get("domains", {}).get(sid, {}).get("name", "")), ""
    for k, v in sdata.get("skills_index", {}).items():
        if isinstance(v, dict):
            sk_out[k] = {"name": k, "domain_id": dom_id, "domain_name": dom_name, "sector": v.get("sector", dom_name), "enable_mcp_tools": bool(v.get("enable_mcp_tools", False)), "path": v.get("path", f".agents/skills/{k}/SKILL.md"), "source_layer": v.get("source_layer", "production"), **v}
    for k, v in sdata.get("scripts_index", {}).items():
        if isinstance(v, dict):
            sc_out[k] = {"name": k, "domain_id": dom_id, "domain_name": dom_name, "cli_flags": v.get("cli_flags", []), "classes": v.get("classes", []), "path": f"scripts/{k}", "source_layer": v.get("source_layer", "production"), **v}
    for k, v in sdata.get("native_agents_index", {}).items():
        if isinstance(v, dict):
            ag_out[k] = {"name": k, "domain_id": dom_id, "domain_name": dom_name, "enable_write_tools": bool(v.get("enable_write_tools", False)), "enable_subagent_tools": bool(v.get("enable_subagent_tools", False)), "enable_mcp_tools": bool(v.get("enable_mcp_tools", False)), "path": v.get("path", f".agents/plugins/nk-gate/agents/{k}.md"), "source_layer": v.get("source_layer", "production"), **v}
    for kw, ent in unpacked.items():
        pa, rm = (str(ent[0]), str(ent[1])) if isinstance(ent, list) and len(ent) >= 2 else (dom_pri, str(ent))
        rec: Dict[str, Any] = dict(ent) if isinstance(ent, dict) else {"domain_id": dom_id, "domain_name": dom_name, "primary_agent": pa, "recommended_mode": rm}
        p_ag = str(rec.get("primary_agent", ""))
        if "scripts" not in rec and p_ag in SKILL_PRIMARY_SCRIPTS:
            rec["scripts"] = list(SKILL_PRIMARY_SCRIPTS[p_ag])
        disp_out[kw] = rec


def rehydrate_manifest_from_shards(manifest_path: Path, slim_data: Dict[str, Any]) -> Dict[str, Any]:
    """Ricompone in memoria il manifesto completo a partire dagli shard DOM-00..DOM-06."""
    shards_decl = slim_data.get("shards")
    if not isinstance(shards_decl, dict) or not shards_decl:
        return slim_data
    base_dir = manifest_path.parent
    merged: Dict[str, Any] = dict(slim_data)
    dom_out, sk_out, sc_out, ag_out, disp_out = {}, {}, {}, {}, {}
    for sid, rel_p in sorted(shards_decl.items()):
        sdata = _load_shard_json(base_dir, str(rel_p))
        if sdata is None:
            continue
        if sid == "DOM-00":
            _apply_dom00_shard(sdata, merged)
        elif sid == "DOM-06":
            merged["release_meta"] = sdata
        else:
            _apply_domain_shard_entry(sdata, sid, slim_data, dom_out, sk_out, sc_out, ag_out, disp_out)
    if dom_out:
        for dk, dv in slim_data.get("domains", {}).items():
            dom_out.setdefault(dk, dv)
        merged["domains"] = dom_out
    if sk_out:
        merged["skills_index"] = sk_out
    if sc_out:
        merged["scripts_index"] = sc_out
    if ag_out or "native_agents_index" not in merged:
        merged["native_agents_index"] = ag_out
    if disp_out:
        merged["intent_dispatch_table"] = disp_out
    return merged
