# -*- coding: utf-8 -*-
"""Helper CLI, parser argparse, persistenza checkpoint, compact-checkpoint, serialize e vista active_context."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common import HIGH_CAPACITY_PROFILES, SUPPORTED_MODEL_PROFILES, resolve_facade_attr
from _internal.nk_common.epistemic_firewall_rules import redact_pii_deterministic  # noqa: F401
from _internal.nk_common.io import is_reparse_entry  # noqa: F401
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates, resolve_staging_dir  # noqa: F401
from _internal.nk_session_handoff.constants import (
    DEFAULT_MILESTONE_ID,
    HANDOFF_VERSION,
    _discover_default_transcript,
    _workspace_root,
    persist_intent_brief,
    resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.ecosystem_scanner import extract_patch_notes_head
from _internal.nk_session_handoff.handoff_engine import (
    _is_meaningful_milestone,
    _prefer_newer_promo,
    _resolve_milestone_from_promo_or_pn,
    record_fsm_checkpoint,
    record_idle_checkpoint_anchor,
    record_wave_dispatch_from_raw,
    resume_from_anchor,
    serialize_handoff_v2,
    write_session_isolated_files,  # noqa: F401
)
from _internal.nk_session_handoff.session_state import (
    Win32NamedMutex,
    _atomic_commit_bytes,
    _parse_optional_turn,
    _read_baseline_pass_rate,
    _read_baseline_tests_count,
    _sanitize_ste100_inline,
    get_handoff_state_mutex_name,
    prune_session_tracking_dirs,  # noqa: F401
    select_auto_checkpoint_template,
)

try:
    from nk_transcript_tools import locate_transcript
except ImportError:
    from scripts.nk_transcript_tools import locate_transcript  # type: ignore[no-redef]

try:
    from win32_2pc_engine import Win32LockError, Win32LockTimeoutError
except ImportError:
    from scripts.win32_2pc_engine import Win32LockError, Win32LockTimeoutError  # type: ignore[no-redef]

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")
_T12_CLI_EXPORTS = frozenset((
    "_compile_executive_summary_md",
    "_format_hard_deny_line",
    "_global_json_t12_status",
    "_has_active_template_12_state",
    "_is_t12_json_active",
    "_is_t12_prompt_file",
    "_read_hard_denies_tail",
    "_read_json_dict_safe",
    "_render_compact_executive_summary",
    "_sess_t12_status",
    "_write_compact_handoff_targets",
    "_write_dual_files",
))


def _resolve_t12_cli_attr(name: str) -> Any:
    return getattr(importlib.import_module(__name__), name)


def __getattr__(name: str) -> Any:
    """Delega in modo pigro gli helper Template 12 spostati in cli.py per backward-compat."""
    if name in _T12_CLI_EXPORTS:
        return getattr(importlib.import_module("_internal.nk_session_handoff.cli"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _resolve_staging_scan_dir(target_root: Path, lane_id: Optional[str]) -> Optional[Path]:
    """Risolve la directory di staging (globale o di lane) se esistente."""
    try:
        staging_dir = resolve_staging_dir(target_root, lane_id=lane_id)[0] if lane_id else (target_root / ".staging")
    except (OSError, ValueError):
        return None
    return staging_dir if staging_dir.is_dir() else None


def _normalize_optional_lane(target_root: Path, lane_id: Optional[str]) -> Optional[str]:
    """Normalizza e valida opzionalmente lane_id senza alterare la complessita del chiamante."""
    if lane_id and str(lane_id).strip():
        return resolve_staging_dir(target_root, lane_id=lane_id)[1]
    return None


def _append_lane_context_line(try_append_fn: Any, lane_id: Optional[str]) -> None:
    """Appende la riga Lane Attiva solo quando lane_id e valorizzato."""
    if lane_id:
        try_append_fn(f"- **Lane Attiva:** `{lane_id}`.")


def _scan_staging_subdir(cur: Path, target_root: Path, stack: List[Path], found: List[str]) -> None:
    try:
        with os.scandir(cur) as it:
            entries = list(it)
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if name in (".gitkeep", "__pycache__", ".pytest_cache") or name.endswith((".pyc", ".pyo")):
            continue
        if entry.is_dir(follow_symlinks=False):
            stack.append(Path(entry.path))
        elif entry.is_file(follow_symlinks=False):
            try:
                found.append(Path(entry.path).relative_to(target_root).as_posix())
            except ValueError:
                found.append(f".staging/{name}")


def _collect_staging_relative_files(
    target_root: Path, limit: int = 15, lane_id: Optional[str] = None
) -> Tuple[List[str], int]:
    """Enumera i file modificati in .staging/ relativi a target_root."""
    staging_dir = _resolve_staging_scan_dir(target_root, lane_id)
    if staging_dir is None:
        return [], 0
    found: List[str] = []
    stack: List[Path] = [staging_dir]
    while stack:
        _scan_staging_subdir(stack.pop(), target_root, stack, found)
    found.sort()
    return found[:limit], len(found)


def _read_latest_handoff_state(
    target_root: Path, sess_dir: Optional[Path], out_file: Path
) -> Dict[str, Any]:
    """Carica session_handoff_latest.json dalla sessione o dalla directory handoff."""
    candidates: List[Path] = ([sess_dir / "session_handoff_latest.json"] if sess_dir is not None else []) + [
        target_root / "nk_tracking" / "handoff" / "session_handoff_latest.json",
        out_file.parent / "session_handoff_latest.json",
    ]
    for cand in candidates:
        try:
            if cand.is_file() and isinstance(data := json.loads(cand.read_text(encoding="utf-8")), dict):
                return data
        except Exception:
            continue
    return {}


def _format_handoff_list_field(raw_val: Any, max_items: int = 3) -> str:
    """Normalizza campi lista o stringa per il riepilogo operativo STE100."""
    _ = max_items
    if isinstance(raw_val, list):
        items = [_sanitize_ste100_inline(str(x), "") for x in raw_val if str(x).strip()]
        return "; ".join(it for it in items if it)[:140]
    if isinstance(raw_val, str) and raw_val.strip():
        return _sanitize_ste100_inline(raw_val, "")
    return ""


def _extract_delta_fields(
    anchor_state: Dict[str, Any], latest_data: Dict[str, Any]
) -> Tuple[Any, Any, Any]:
    raw_pending = anchor_state.get("pending_actions")
    if raw_pending is None:
        raw_pending = latest_data.get("pending_actions")
    raw_summary = anchor_state.get("last_summary") or (
        latest_data.get("last_summary") or latest_data.get("completed_summary") or latest_data.get("summary")
    )
    raw_failed = anchor_state.get("last_failed_checks")
    if raw_failed is None:
        raw_failed = latest_data.get("last_failed_checks") or latest_data.get("failed_checks")
    return raw_summary, raw_pending, raw_failed


def _append_staging_file_list(try_append_fn: Any, staged_top: List[str], total_staged: int) -> None:
    if not staged_top:
        try_append_fn("- **File in .staging/:** nessuno.")
        return
    try_append_fn(f"- **File in .staging/ ({total_staged}):**")
    added_files = 0
    for rel_p in staged_top:
        clean_p = rel_p.replace(" - ", "_").replace("\u2014", "_").replace("\u2013", "_")
        if not try_append_fn(f"  - `{clean_p}`"):
            break
        added_files += 1
    if (remaining := total_staged - added_files) > 0:
        try_append_fn(f"  - *(+{remaining} altri file in .staging/)*")


def _build_active_context_delta_lines(
    target_root: Path, sess_dir: Optional[Path], out_file: Path,
    anchor_state: Dict[str, Any], base_char_len: int, max_tokens: int,
    lane_id: Optional[str] = None,
) -> List[str]:
    """Costruisce la sezione Delta e Stato Operativo Corrente entro il budget token."""
    max_chars, item_cap = max_tokens * 4, (120 if max_tokens >= 1200 else 72)
    latest_data = _read_latest_handoff_state(target_root, sess_dir, out_file)
    staged_top, total_staged = _collect_staging_relative_files(target_root, limit=15, lane_id=lane_id)
    raw_summary, raw_pending, raw_failed = _extract_delta_fields(anchor_state, latest_data)

    delta_lines: List[str] = ["", "## Delta & Stato Operativo Corrente"]
    used_chars = base_char_len + sum(len(ln) + 1 for ln in delta_lines) + 2

    def _try_append(line: str) -> bool:
        nonlocal used_chars
        if used_chars + len(line) + 1 > max_chars:
            return False
        delta_lines.append(line)
        used_chars += len(line) + 1
        return True

    _append_lane_context_line(_try_append, lane_id)
    if summary_txt := _format_handoff_list_field(raw_summary, max_items=1):
        if s_body := summary_txt[:item_cap].rstrip("."):
            _try_append(f"- **Ultimo Riepilogo:** {s_body}.")
    if pending_txt := _format_handoff_list_field(raw_pending, max_items=3):
        _try_append(f"- **Azioni Pendenti:** {pending_txt[:item_cap]}.")
    if failed_txt := _format_handoff_list_field(raw_failed, max_items=3):
        _try_append(f"- **Controlli Falliti:** {failed_txt[:item_cap]}.")
    _append_staging_file_list(_try_append, staged_top, total_staged)
    return delta_lines


def _resolve_active_context_milestone(
    target_root: Path,
    sess_dir: Optional[Path],
    anchor_state: Dict[str, Any],
    latest_data: Dict[str, Any],
) -> str:
    """Risolve il milestone attivo confrontando anchor, 2PC, latest handoff e PATCH_NOTES."""
    own_sess_anchor = sess_dir is not None and (sess_dir / "session_anchor.jsonl").is_file()
    anc_ms = str(anchor_state.get("milestone_id") or "").strip()
    if _is_meaningful_milestone(anc_ms) and (own_sess_anchor or anchor_state.get("status") == "RESUMED"):
        return _prefer_newer_promo(target_root, anc_ms, int(anchor_state.get("milestone_ts_ns") or 0))
    pn_head = extract_patch_notes_head(target_root).get("patch_notes_head", {})
    primary_snap = {"patch_notes_head": pn_head if isinstance(pn_head, dict) else {}}
    return _resolve_milestone_from_promo_or_pn(target_root, primary_snap, latest_data)


def _resolve_context_output_targets(
    target_root: Path, output_path: Optional[Path], conversation_id: Optional[str]
) -> Tuple[Path, Optional[Path]]:
    if output_path is not None:
        raw_out = Path(output_path)
        out_file = raw_out.resolve() if raw_out.is_absolute() else (target_root / raw_out).resolve()
        sess_dir: Optional[Path] = None
    else:
        out_file = (target_root / "nk_tracking" / "active_context.md").resolve()
        sess_dir = resolve_session_tracking_dir(target_root, conversation_id)
    if not out_file.resolve().is_relative_to(target_root.resolve()):
        raise ValueError(f"Percorso output_path fuori da target_root vietato: {out_file}")
    return out_file, sess_dir


def _normalize_turn_and_gate(
    anchor_state: Dict[str, Any], latest_data: Dict[str, Any]
) -> Tuple[int, str, str]:
    last_turn = int(anchor_state.get("turn", 0))
    default_phase = "IDLE_CHECKPOINT" if last_turn == 0 else f"TURN_{last_turn}"
    turn_phase = _sanitize_ste100_inline(
        str(anchor_state.get("turn_phase") or latest_data.get("turn_phase") or default_phase),
        "IDLE_CHECKPOINT",
    )
    raw_gate = str(anchor_state.get("gate_status") or "READY").strip()
    if last_turn == 0 and raw_gate == "MISSING":
        raw_gate = "READY"
    return last_turn, turn_phase, _sanitize_ste100_inline(raw_gate, "READY")


def generate_active_context_view(
    root: Optional[Path] = None, output_path: Optional[Path] = None, profile: str = "generation",
    dry_run: bool = False, conversation_id: Optional[str] = None, state_sha256_override: Optional[str] = None,
    lane_id: Optional[str] = None, *, already_locked: bool = False, session_only: bool = False,
) -> Dict[str, Any]:
    """Genera nk_tracking/active_context.md in standard ASD-STE100."""
    eff_ws_root = Path(resolve_facade_attr(_FACADES, "_workspace_root", _workspace_root)).resolve()
    target_root = Path(root).resolve() if root is not None else eff_ws_root
    norm_lane = _normalize_optional_lane(target_root, lane_id)
    out_file, sess_dir = _resolve_context_output_targets(target_root, output_path, conversation_id)
    raw_prof = str(profile).strip().lower()
    norm_profile = raw_prof if raw_prof in SUPPORTED_MODEL_PROFILES else "generation"
    max_tokens = 1200 if norm_profile in HIGH_CAPACITY_PROFILES else 350

    anchor_state = resume_from_anchor(root=target_root, conversation_id=conversation_id, state_sha256_override=state_sha256_override)
    latest_data = _read_latest_handoff_state(target_root, sess_dir, out_file)
    last_turn, turn_phase, last_gate = _normalize_turn_and_gate(anchor_state, latest_data)
    raw_ms = _resolve_active_context_milestone(target_root, sess_dir, anchor_state, latest_data)
    ms_id = _sanitize_ste100_inline(raw_ms or DEFAULT_MILESTONE_ID, DEFAULT_MILESTONE_ID)
    total_tests, pass_rate = _read_baseline_tests_count(target_root), _read_baseline_pass_rate(target_root)

    lines = [
        "# Contesto Operativo Attivo NK Hub Generation", "",
        "## Stato Corrente della Sessione",
        f"1. **Versione Attiva:** `{HANDOFF_VERSION}`.",
        f"2. **Profilo Modello:** `{norm_profile}`.",
        f"3. **Milestone Attivo:** `{ms_id}`.",
        f"4. **Ultimo Turno FSM:** `{last_turn}` (`{turn_phase}`) con stato `{last_gate}`.",
        f"5. **Baseline Test:** `{total_tests}` test con pass rate `{pass_rate:.1f}%`.", "",
        "## Regole Operative Prioritarie",
        "1. Esegui tutte le modifiche esclusivamente nella directory `.staging/`.",
        "2. Valida ogni modifica con `ast_guard_validator.py` prima della promozione.",
        "3. Verifica la convergenza matematica con `rsi_convergence_engine.py`.",
        "4. Promuovi i file in produzione tramite `win32_2pc_engine.py`.",
    ]
    base_len = sum(len(ln) + 1 for ln in lines)
    lines.extend(_build_active_context_delta_lines(target_root, sess_dir, out_file, anchor_state, base_len, max_tokens, lane_id=norm_lane))
    content = "\n".join(lines) + "\n"
    out_written = out_file
    if not dry_run:
        encoded = content.encode("utf-8")
        if session_only and sess_dir is not None:
            written = write_session_isolated_files(target_root, sess_dir, "active_context.md", encoded, latest_file=None, already_locked=already_locked)
            out_written = written or (sess_dir / "active_context.md").resolve()
        else:
            _atomic_commit_bytes(target_root, out_file, encoded, already_locked=already_locked)
            if sess_dir is not None:
                _atomic_commit_bytes(target_root, (sess_dir / "active_context.md").resolve(), encoded, already_locked=already_locked)

    estimated_tokens = max(1, len(content) // 4)
    return {
        "status": "DRY_RUN" if dry_run else "GENERATED", "dry_run": bool(dry_run),
        "passed": estimated_tokens <= max_tokens, "output_path": str(out_written),
        "profile": norm_profile, "max_tokens": max_tokens,
        "estimated_tokens": estimated_tokens, "char_count": len(content),
        "lane_id": norm_lane, "content": content,
    }


def _persist_auto_checkpoint_locked(
    args: argparse.Namespace, effective_root: Path, effective_milestone: str,
    shared_state_sha256: Optional[str], staging_state_sha256: Optional[str],
    eff_cid: Optional[str], fsm_cp_turn: Optional[int], latest_file: Path,
    prompt_file: Path, active_ctx_path: Path, sess_dir: Optional[Path],
    metadata: Dict[str, Any], compiled_prompt: Optional[str],
    *, session_only: bool = True,
) -> int:
    repo_hash16 = hashlib.sha256(os.path.realpath(str(effective_root)).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:16]
    mutex_cls = resolve_facade_attr(_FACADES, "Win32NamedMutex", Win32NamedMutex)
    write_dual = _resolve_t12_cli_attr("_write_dual_files")
    iso_only = bool(session_only and sess_dir is not None)
    eff_latest = None if iso_only else latest_file
    eff_prompt = None if iso_only else prompt_file
    try:
        with ExitStack() as stack:
            stack.enter_context(mutex_cls(f"Global\\NK_HandoffWorker_{repo_hash16}", timeout_ms=0, is_path=False))
            stack.enter_context(mutex_cls(get_handoff_state_mutex_name(effective_root.resolve()), timeout_ms=2000, is_path=False))
            gate_st = str(args.gate_status or "PASS")
            anchor_res = (
                record_fsm_checkpoint(turn=fsm_cp_turn, gate_status=gate_st, milestone_id=effective_milestone, root=effective_root, state_sha256_override=shared_state_sha256, staging_state_sha256=staging_state_sha256, conversation_id=eff_cid, already_locked=True, session_only=iso_only)
                if fsm_cp_turn is not None
                else record_idle_checkpoint_anchor(gate_status=gate_st, milestone_id=effective_milestone, root=effective_root, state_sha256_override=shared_state_sha256, staging_state_sha256=staging_state_sha256, conversation_id=eff_cid, handoff_template=metadata["handoff_template"], already_locked=True, session_only=iso_only)
            )
            write_dual(effective_root, eff_latest, sess_dir, "session_handoff_latest.json", json.dumps(metadata, indent=2, ensure_ascii=False).encode("utf-8"), already_locked=True)
            ctx_res = generate_active_context_view(root=effective_root, profile=str(args.profile or "generation"), dry_run=False, conversation_id=eff_cid, state_sha256_override=shared_state_sha256, lane_id=getattr(args, "lane_id", None), already_locked=True, session_only=iso_only)
            if compiled_prompt is not None:
                write_dual(effective_root, eff_prompt, sess_dir, "next_session_prompt.md", compiled_prompt.encode("utf-8"), already_locked=True)
    except (Win32LockTimeoutError, Win32LockError) as lock_exc:
        print(json.dumps({"status": "SKIPPED_LOCK_BUSY", "passed": True, "skipped": True, "reason": str(lock_exc), "project_root": str(effective_root)}, indent=2, ensure_ascii=False))
        return 0
    cp_receipt: Dict[str, Any] = {
        "status": "CHECKPOINT_SAVED", "passed": bool(ctx_res.get("passed", True)), "project_root": str(effective_root),
        "handoff_template": metadata["handoff_template"],
        "latest_path": str((sess_dir / "session_handoff_latest.json") if iso_only and sess_dir is not None else latest_file),
        "prompt_path": str((sess_dir / "next_session_prompt.md") if iso_only and sess_dir is not None else prompt_file),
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
    args: argparse.Namespace, effective_root: Path, eff_cid: Optional[str], *, stdin_stream: Any = None,
) -> int:
    """Esegue --record-wave validando JSON/indice e registrando wave_dispatch nell'anchor."""
    try:
        raw_wave = str(args.record_wave)
        if raw_wave == "-" and stdin_stream is not None:
            raw_wave = str(stdin_stream.read() or "")
        res = record_wave_dispatch_from_raw(
            raw_wave, milestone_id=str(args.milestone_id or "Auto-Saved Milestone"),
            gate_status=str(args.gate_status or "DISPATCHED"), root=effective_root,
            conversation_id=eff_cid, dry_run=bool(args.dry_run),
        )
    except (ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "ERROR", "passed": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        return 2
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("passed") else 1


def _run_registry_mode(args: argparse.Namespace, effective_root: Path) -> int:
    """Esegue --sync-registry e/o --verify-registry tramite NKRegistryIndexer."""
    from _internal.nk_session_handoff.registry_core import NKRegistryIndexer

    idx = NKRegistryIndexer(workspace_root=effective_root, lane_id=getattr(args, "lane_id", None))
    if getattr(args, "sync_registry", False):
        res = idx.sync(sync_staging=bool(getattr(args, "sync_staging", False)), allow_ratchet_down=bool(getattr(args, "allow_ratchet_down", False)))
        if getattr(args, "verify_registry", False) and res.get("passed", True):
            v_res = idx.verify()
            res["verify"], res["verify_status"] = v_res, v_res.get("status", "UNKNOWN")
            res["passed"] = bool(v_res.get("passed", False))
            if not res["passed"]:
                res["status"] = "DRIFT_DETECTED"
    else:
        res = idx.verify()
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("passed", False) else 1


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
    parser.add_argument("--sync-registry", action="store_true", help="Rigenera nk_registry_manifest.json, SKILL_INDEX.md e shard DOM-00..06")
    parser.add_argument("--verify-registry", action="store_true", help="Verifica SHA-256 del registro, shard e guardie GT-14/CRIT-01")
    parser.add_argument("--sync-staging", action="store_true", help="Scrive il registro sincronizzato dentro staging/lane")
    parser.add_argument("--allow-ratchet-down", action="store_true", help="Consente riduzione controllata di skill o script nel manifesto")
    parser.add_argument("--build-release-zip", type=str, required=False, default=None, help="Costruisce in modo deterministico NK_Hub_OneClick_Package.zip senza segreti EX-06")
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
    write_dual = _resolve_t12_cli_attr("_write_dual_files")
    with mutex_cls(get_handoff_state_mutex_name(project_root.resolve()), timeout_ms=2000, is_path=False):
        write_dual(project_root, prompt_file, sess_dir, "next_session_prompt.md", ser_res["compiled_markdown"].encode("utf-8"), already_locked=True)
        write_dual(project_root, latest_file, sess_dir, "session_handoff_latest.json", json.dumps(ser_res["envelope"], indent=2, ensure_ascii=False).encode("utf-8"), already_locked=True)


def _prepare_serialize_inputs(args: argparse.Namespace, project_root: Path, *, stdin_stream: Any = None) -> Dict[str, Any]:
    cli_turn = _parse_optional_turn(getattr(args, "turn", None))
    cli_ms = (getattr(args, "milestone_id", "") or "").strip() or None
    tp = _resolve_transcript_arg(args)
    target_repos = [r.strip() for r in args.target_repos.split(",") if r.strip()] if args.target_repos else None
    prompt_txt = getattr(args, "prompt_text", "") or ""
    if stdin_stream is not None and (not prompt_txt or prompt_txt == "-"):
        prompt_txt = str(stdin_stream.read() or "").strip()
        args.prompt_text = prompt_txt
    if args.persist_brief_id and not args.dry_run and prompt_txt:
        persist_intent_brief(brief_id=args.persist_brief_id, prompt_text=prompt_txt, project_root=str(project_root))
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


def _run_serialize_mode(args: argparse.Namespace, hub_root: Path, project_root: Path, *, stdin_stream: Any = None) -> int:
    cid = _normalize_cli_conv_id(getattr(args, "conversation_id", None))
    try:
        ctx = _prepare_serialize_inputs(args, project_root, stdin_stream=stdin_stream)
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


def _run_compact_checkpoint_mode(args: argparse.Namespace, hub_root: Path, project_root: Path, *, stdin_stream: Any = None) -> int:
    """Materializza sincronamente HANDOFF_V2, active_context.md ed executive_summary_<cid>.md."""
    cid = _normalize_cli_conv_id(getattr(args, "conversation_id", None))
    safe_cid = cid or "default"
    try:
        ctx = _prepare_serialize_inputs(args, project_root, stdin_stream=stdin_stream)
    except ValueError as exc:
        print(json.dumps({"status": "ERROR", "passed": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        return 2
    out_dir = Path(args.output_dir) if args.output_dir else (project_root / "nk_tracking" / "handoff")
    sess_dir = resolve_session_tracking_dir(project_root, cid) if not args.output_dir else None
    has_t12 = _resolve_t12_cli_attr("_has_active_template_12_state")
    render_sum = _resolve_t12_cli_attr("_render_compact_executive_summary")
    preserve_t12 = has_t12(project_root, sess_dir, conv_id=cid)
    ser_mode = "PASSIVE_STANDBY" if preserve_t12 else str(args.mode or "PASSIVE_STANDBY")
    ser_res = _serialize_and_check_lint(args, hub_root, project_root, cid, ctx, ser_mode)
    if ser_res is None:
        return 1
    return render_sum(args, project_root, cid, safe_cid, ser_res, preserve_t12, sess_dir, out_dir)
