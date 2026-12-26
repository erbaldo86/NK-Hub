# -*- coding: utf-8 -*-
# [ROLE]: CLI argument parser and standalone/serialize/compact mode runners for nk_session_handoff.
"""Parser CLI argparse e runner di modalita serialize, compact-checkpoint, wave e registry."""

from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
from typing import Any, Dict, Optional

from _internal.nk_common import resolve_facade_attr
from _internal.nk_session_handoff.constants import (
    _discover_default_transcript,
    persist_intent_brief,
    resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.handoff_engine import (
    record_wave_dispatch_from_raw,
    serialize_handoff_v2,
)
from _internal.nk_session_handoff.session_state import (
    Win32NamedMutex,
    _parse_optional_turn,
    get_handoff_state_mutex_name,
    select_auto_checkpoint_template,
)

try:
    from nk_transcript_tools import locate_transcript
except ImportError:
    from scripts.nk_transcript_tools import locate_transcript  # type: ignore[no-redef]

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")
_T12_MODS = (
    "_internal.nk_session_handoff.cli_helpers",
    "scripts._internal.nk_session_handoff.cli_helpers",
    "_internal.nk_session_handoff.cli",
    "scripts._internal.nk_session_handoff.cli",
)


def _resolve_t12_helper(name: str) -> Any:
    cli_mod = importlib.import_module("_internal.nk_session_handoff.cli")
    return resolve_facade_attr(_T12_MODS, name, getattr(cli_mod, name))


def _normalize_cli_conv_id(raw_cid: Optional[str]) -> Optional[str]:
    """Normalizza conversation_id CLI scartando valori vuoti o 'auto'."""
    clean = str(raw_cid or "").strip()
    return None if (not clean or clean.lower() == "auto") else clean


def _resolve_auto_t11_flag(
    is_auto_checkpoint: bool,
    force_template_11: bool,
    dirty: bool,
    cli_turn: Optional[int],
    cp_turn: Optional[int],
) -> bool:
    """
    Seleziona Template 11/12 forzando Template 12 su idle checkpoint per coerenza --handoff-verify.
    """
    if not is_auto_checkpoint:
        return force_template_11
    if force_template_11:
        return True
    if cp_turn is None and (cli_turn is None or cli_turn == 0):
        return False
    return select_auto_checkpoint_template(dirty, cli_turn) == "Template 11"


def _handle_record_wave_cli(
    args: argparse.Namespace,
    effective_root: Path,
    eff_cid: Optional[str],
    *,
    stdin_stream: Any = None,
) -> int:
    """Esegue --record-wave validando JSON/indice e registrando wave_dispatch nell'anchor."""
    try:
        raw_wave = str(args.record_wave)
        if raw_wave == "-" and stdin_stream is not None:
            raw_wave = str(stdin_stream.read() or "")
        res = record_wave_dispatch_from_raw(
            raw_wave,
            milestone_id=str(args.milestone_id or "Auto-Saved Milestone"),
            gate_status=str(args.gate_status or "DISPATCHED"),
            root=effective_root,
            conversation_id=eff_cid,
            dry_run=bool(args.dry_run),
        )
    except (ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        print(
            json.dumps(
                {"status": "ERROR", "passed": False, "error": str(exc)},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 2
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("passed") else 1


def _run_registry_mode(args: argparse.Namespace, effective_root: Path) -> int:
    """Esegue --sync-registry e/o --verify-registry tramite NKRegistryIndexer."""
    from _internal.nk_session_handoff.registry_core import NKRegistryIndexer

    idx = NKRegistryIndexer(workspace_root=effective_root, lane_id=getattr(args, "lane_id", None))
    if getattr(args, "sync_registry", False):
        res = idx.sync(
            sync_staging=bool(getattr(args, "sync_staging", False)),
            allow_ratchet_down=bool(getattr(args, "allow_ratchet_down", False)),
        )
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
    parser = argparse.ArgumentParser(
        description=(
            "NK Hub Generation Session Handoff & Template 11/12 Prompt Compiler 1.0.0-Generation"
        )
    )
    parser.add_argument(
        "--transcript", required=False, default=None, help="Percorso al file transcript.jsonl"
    )
    parser.add_argument(
        "--output-dir", required=False, default=None, help="Directory di destinazione handoff"
    )
    parser.add_argument(
        "--project-root", required=False, default=None, help="Percorso radice del progetto"
    )
    parser.add_argument(
        "--generate-prompt", action="store_true", help="Genera next_session_prompt.md (Template 12)"
    )
    parser.add_argument("--compile-handoff-prompt", action="store_true", help="Genera Template 12")
    parser.add_argument("--compile-state-handoff", action="store_true", help="Alias Template 12")
    parser.add_argument("--compile-template-11", action="store_true", help="Genera Template 11")
    parser.add_argument("--compile-task-prompt", action="store_true", help="Compila Template 11")
    parser.add_argument(
        "--persist-brief-id", required=False, default=None, help="ID dell'Intent Brief"
    )
    parser.add_argument("--prompt-text", required=False, default="", help="Testo dell'Intent Brief")
    parser.add_argument("--root", required=False, default=None, help="Percorso radice workspace")
    parser.add_argument(
        "--checkpoint-turn", type=int, required=False, default=None, help="Turno FSM (1..5)"
    )
    parser.add_argument(
        "--gate-status", type=str, required=False, default="PASS", help="Stato del gate FSM"
    )
    parser.add_argument(
        "--milestone-id", type=str, required=False, default="", help="Milestone Anchor ID"
    )
    parser.add_argument(
        "--resume-from-anchor", action="store_true", help="Ripristina ultimo checkpoint FSM"
    )
    parser.add_argument(
        "--generate-active-context", action="store_true", help="Genera active_context.md"
    )
    parser.add_argument(
        "--profile", type=str, required=False, default="generation", help="Profilo budget token"
    )
    parser.add_argument(
        "--git-stash", action="store_true", help="Controlla git diff generando stash_patch"
    )
    parser.add_argument(
        "--auto-checkpoint", action="store_true", help="Esegue checkpoint atomico unificato"
    )
    parser.add_argument(
        "--compact-checkpoint",
        action="store_true",
        help="Materializza sincronamente HANDOFF_V2, active_context.md ed executive_summary",
    )
    parser.add_argument(
        "--serialize", action="store_true", help="Serializza envelope HANDOFF_V2 deterministico"
    )
    parser.add_argument(
        "--ecosystem-scan", action="store_true", help="Include NK_Hub e NK_External_Projects/*"
    )
    parser.add_argument(
        "--mode",
        choices=("PASSIVE_STANDBY", "ACTIVE_CONTINUATION"),
        default="PASSIVE_STANDBY",
        help="Modalita handoff v2",
    )
    parser.add_argument(
        "--target-repos",
        type=str,
        required=False,
        default=None,
        help="Repository target separati da virgola",
    )
    parser.add_argument("--json", action="store_true", help="Stampa output JSON strutturato")
    parser.add_argument("--dry-run", action="store_true", help="Simula senza scrivere su disco")
    parser.add_argument(
        "--conversation-id", type=str, required=False, default=None, help="ID conversazione"
    )
    parser.add_argument(
        "--turn", type=str, required=False, default=None, help="Turno FSM corrente (0..5)"
    )
    parser.add_argument(
        "--lane-id",
        type=str,
        required=False,
        default=None,
        help="Lane di staging isolata (.staging/lanes/<id>/)",
    )
    parser.add_argument(
        "--record-wave",
        type=str,
        required=False,
        default=None,
        help="Registra wave_dispatch JSON nell'anchor",
    )
    parser.add_argument(
        "--sync-registry",
        action="store_true",
        help="Rigenera nk_registry_manifest.json, SKILL_INDEX.md e shard DOM-00..06",
    )
    parser.add_argument(
        "--verify-registry",
        action="store_true",
        help="Verifica SHA-256 del registro, shard e guardie GT-14/CRIT-01",
    )
    parser.add_argument(
        "--sync-staging",
        action="store_true",
        help="Scrive il registro sincronizzato dentro staging/lane",
    )
    parser.add_argument(
        "--allow-ratchet-down",
        action="store_true",
        help="Consente riduzione controllata di skill o script nel manifesto",
    )
    parser.add_argument(
        "--build-release-zip",
        type=str,
        required=False,
        default=None,
        help="Costruisce in modo deterministico NK_Hub_OneClick_Package.zip senza segreti EX-06",
    )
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
    out_dir = (
        Path(args.output_dir) if args.output_dir else (project_root / "nk_tracking" / "handoff")
    )
    latest_file, prompt_file = (
        out_dir / "session_handoff_latest.json",
        out_dir / "next_session_prompt.md",
    )
    ser_res["handoff_path"], ser_res["latest_json_path"] = str(prompt_file), str(latest_file)
    if args.dry_run:
        return
    sess_dir = resolve_session_tracking_dir(project_root, cid) if not args.output_dir else None
    mutex_cls = resolve_facade_attr(_FACADES, "Win32NamedMutex", Win32NamedMutex)
    write_dual = _resolve_t12_helper("_write_dual_files")
    with mutex_cls(
        get_handoff_state_mutex_name(project_root.resolve()), timeout_ms=2000, is_path=False
    ):
        write_dual(
            project_root,
            prompt_file,
            sess_dir,
            "next_session_prompt.md",
            ser_res["compiled_markdown"].encode("utf-8"),
            already_locked=True,
        )
        write_dual(
            project_root,
            latest_file,
            sess_dir,
            "session_handoff_latest.json",
            json.dumps(ser_res["envelope"], indent=2, ensure_ascii=False).encode("utf-8"),
            already_locked=True,
        )


def _prepare_serialize_inputs(
    args: argparse.Namespace, project_root: Path, *, stdin_stream: Any = None
) -> Dict[str, Any]:
    cli_turn = _parse_optional_turn(getattr(args, "turn", None))
    cli_ms = (getattr(args, "milestone_id", "") or "").strip() or None
    tp = _resolve_transcript_arg(args)
    target_repos = (
        [r.strip() for r in args.target_repos.split(",") if r.strip()]
        if args.target_repos
        else None
    )
    prompt_txt = getattr(args, "prompt_text", "") or ""
    if stdin_stream is not None and (not prompt_txt or prompt_txt == "-"):
        prompt_txt = str(stdin_stream.read() or "").strip()
        args.prompt_text = prompt_txt
    if args.persist_brief_id and not args.dry_run and prompt_txt:
        persist_intent_brief(
            brief_id=args.persist_brief_id, prompt_text=prompt_txt, project_root=str(project_root)
        )
    return {"cli_turn": cli_turn, "cli_ms": cli_ms, "tp": tp, "target_repos": target_repos}


def _serialize_and_check_lint(
    args: argparse.Namespace,
    hub_root: Path,
    project_root: Path,
    cid: Optional[str],
    ctx: Dict[str, Any],
    ser_mode: str,
) -> Optional[Dict[str, Any]]:
    ser_res = serialize_handoff_v2(
        hub_root=hub_root,
        project_root=project_root,
        mode=ser_mode,
        ecosystem_scan=bool(args.ecosystem_scan),
        conversation_id=cid,
        transcript_path=Path(ctx["tp"]) if ctx["tp"] else None,
        active_brief_id=args.persist_brief_id,
        target_repo_ids=ctx["target_repos"],
        prompt_text=args.prompt_text or None,
        milestone_id=ctx["cli_ms"],
        turn=ctx["cli_turn"],
    )
    lint_res = ser_res["lint_result"]
    if not bool(lint_res.get("passed", False)) or int(lint_res.get("return_code", 0)) != 0:
        print(
            json.dumps(
                {"status": "LINT_FAILED", "passed": False, "lint_result": lint_res},
                indent=2,
                ensure_ascii=False,
            )
        )
        return None
    return ser_res


def _run_serialize_mode(
    args: argparse.Namespace, hub_root: Path, project_root: Path, *, stdin_stream: Any = None
) -> int:
    cid = _normalize_cli_conv_id(getattr(args, "conversation_id", None))
    try:
        ctx = _prepare_serialize_inputs(args, project_root, stdin_stream=stdin_stream)
    except ValueError as exc:
        print(
            json.dumps(
                {"status": "ERROR", "passed": False, "error": str(exc)},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 2

    ser_res = _serialize_and_check_lint(
        args, hub_root, project_root, cid, ctx, str(args.mode or "PASSIVE_STANDBY")
    )
    if ser_res is None:
        return 1

    _persist_serialized_handoff_outputs(args, project_root, cid, ser_res)
    if args.json:
        print(json.dumps(ser_res, indent=2, ensure_ascii=False))
    else:
        md_out = ser_res["compiled_markdown"]
        print(md_out, end="" if md_out.endswith("\n") else "\n")
    return 0


def _run_compact_checkpoint_mode(
    args: argparse.Namespace, hub_root: Path, project_root: Path, *, stdin_stream: Any = None
) -> int:
    """Materializza sincronamente HANDOFF_V2, active_context.md ed executive_summary_<cid>.md."""
    cid = _normalize_cli_conv_id(getattr(args, "conversation_id", None))
    safe_cid = cid or "default"
    try:
        ctx = _prepare_serialize_inputs(args, project_root, stdin_stream=stdin_stream)
    except ValueError as exc:
        print(
            json.dumps(
                {"status": "ERROR", "passed": False, "error": str(exc)},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 2
    out_dir = (
        Path(args.output_dir) if args.output_dir else (project_root / "nk_tracking" / "handoff")
    )
    sess_dir = resolve_session_tracking_dir(project_root, cid) if not args.output_dir else None
    has_t12 = _resolve_t12_helper("_has_active_template_12_state")
    render_sum = _resolve_t12_helper("_render_compact_executive_summary")
    preserve_t12 = has_t12(project_root, sess_dir, conv_id=cid)
    ser_mode = "PASSIVE_STANDBY" if preserve_t12 else str(args.mode or "PASSIVE_STANDBY")
    ser_res = _serialize_and_check_lint(args, hub_root, project_root, cid, ctx, ser_mode)
    if ser_res is None:
        return 1
    return render_sum(args, project_root, cid, safe_cid, ser_res, preserve_t12, sess_dir, out_dir)


__all__ = [
    "_build_parser",
    "_handle_record_wave_cli",
    "_normalize_cli_conv_id",
    "_persist_serialized_handoff_outputs",
    "_prepare_serialize_inputs",
    "_resolve_auto_t11_flag",
    "_resolve_transcript_arg",
    "_run_compact_checkpoint_mode",
    "_run_registry_mode",
    "_run_serialize_mode",
    "_serialize_and_check_lint",
]
