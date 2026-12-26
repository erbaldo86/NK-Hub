# -*- coding: utf-8 -*-
# [ROLE]: Session handoff CLI entrypoint, Template 12 helpers, summary, and shard rehydration.
"""Punto di ingresso CLI, helper Template 12, executive summary e reidratazione shard."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from _internal.nk_common import resolve_facade_attr
from _internal.nk_common.epistemic_firewall_rules import T12_START, redact_pii_deterministic
from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.nvme_storage_guards import (
    get_repo_batch_mutex_name as _win32_batch_mutex_name,
)
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_session_handoff import _inspect_transcript_fast  # noqa: F401
from _internal.nk_session_handoff.cli_commands import (
    apply_domain_shard_entry,
    build_cli_handoff_context,
    build_handoff_metadata,
    compile_and_lint_handoff_prompt,
    dispatch_standalone_subcommands,
    emit_dry_run_handoff,
    enrich_cli_runtime_state,
    estimate_cli_tokens,
    finalize_rehydrated_manifest,
    persist_handoff_outputs,
    resolve_cli_roots,
)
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
from _internal.nk_session_handoff.constants import (  # noqa: F401
    HANDOFF_VERSION,
    _SAFE_SESSION_CONV_ID_RE,
    _resolve_git_executable,
    _workspace_root,
    compile_template_11_prompt,
    compile_template_12_state_handoff,
    persist_intent_brief,
    resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.ecosystem_scanner import (  # noqa: F401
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
from _internal.nk_session_handoff.registry_taxonomy import SKILL_PRIMARY_SCRIPTS  # noqa: F401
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
_PARENT_MODS = (
    "_internal.nk_session_handoff.cli_helpers",
    "scripts._internal.nk_session_handoff.cli_helpers",
)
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
    effective_root: Path,
    dst_file: Path,
    sess_dir: Optional[Path],
    sess_name: str,
    payload: bytes,
    *,
    already_locked: bool = False,
) -> None:
    """Scrive atomicamente un artefatto handoff nella sessione isolata e nel puntatore condiviso."""
    write_session_isolated_files(
        effective_root, sess_dir, sess_name, payload, dst_file, already_locked=already_locked
    )
    if sess_dir is not None:
        prune_session_tracking_dirs(
            effective_root,
            active_conversation_id=sess_dir.name,
            max_sessions=SESSION_RETENTION_LIMIT,
        )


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
    return (sess_json is not None and _is_t12_json_active(sess_json)) or _is_t12_prompt_file(
        sess_prompt
    )


def _global_json_t12_status(project_root: Path, conv_id: Optional[str]) -> Optional[bool]:
    glob_json = _read_json_dict_safe(
        project_root / "nk_tracking" / "handoff" / "session_handoff_latest.json"
    )
    if glob_json is None:
        return None
    rec_cid, clean_cid = (
        str(glob_json.get("conversation_id") or "").strip(),
        str(conv_id or "").strip(),
    )
    if clean_cid and rec_cid and rec_cid != clean_cid:
        return False
    if _is_t12_json_active(glob_json):
        return True
    return False if (clean_cid and rec_cid == clean_cid) else None


def _has_active_template_12_state(
    project_root: Path, sess_dir: Optional[Path], *, conv_id: Optional[str] = None
) -> bool:
    """
    True se e gia attivo un puntatore Template 12 della stessa sessione da preservare senza clobber.
    """
    if sess_dir is not None and (sess_status := _sess_t12_status(sess_dir)) is not None:
        return sess_status
    if (glob_status := _global_json_t12_status(project_root, conv_id)) is not None:
        return glob_status
    return _is_t12_prompt_file(project_root / "nk_tracking" / "handoff" / "next_session_prompt.md")


def _parse_hard_deny_file_lines(hd_file: Path) -> List[Dict[str, Any]]:
    parsed: List[Dict[str, Any]] = []
    for ln in _read_tail_lines(hd_file, max_bytes=32768):
        try:
            rec = json.loads(ln)
            if isinstance(rec, dict):
                parsed.append(rec)
        except ValueError:
            continue
    return parsed


def _read_hard_denies_tail(conv_id: Optional[str], max_items: int = 10) -> List[Dict[str, Any]]:
    """Legge gli ultimi eventi da %TEMP%/nk_hooks/hard_denies_<cid>.jsonl se presente."""
    if not conv_id or not _SAFE_SESSION_CONV_ID_RE.fullmatch(conv_id):
        return []
    reparse_fn = _parent_attr("is_reparse_entry", is_reparse_entry, _ORIG_IS_REPARSE_ENTRY)
    for cand_dir in iter_hooks_temp_dir_candidates():
        hd_file = cand_dir / f"hard_denies_{conv_id}.jsonl"
        if not hd_file.is_file() or reparse_fn(hd_file):
            continue
        events = _parse_hard_deny_file_lines(hd_file)
        if events:
            return events[-max_items:]
    return []


def _format_hard_deny_line(rec: Dict[str, Any]) -> str:
    ts = str(rec.get("timestamp") or rec.get("ts") or "-")[:32]
    code = str(rec.get("reason_code") or rec.get("code") or "DENY").strip()
    target = str(rec.get("target") or rec.get("tool_name") or "-").strip()
    reason_raw = str(rec.get("reason") or "Blocco automatico attivo.").strip()
    reason_clean, _ = redact_pii_deterministic(reason_raw)
    reason_oneline = reason_clean.replace(chr(13), " ").replace(chr(10), " ")[:140]
    return f"* `[{ts}]` **{code}** su `{target}`: {reason_oneline}"


def _compile_executive_summary_md(
    safe_cid: str,
    ser_res: Dict[str, Any],
    hard_denies: List[Dict[str, Any]],
    preserved_t12: bool,
) -> str:
    """Compila executive_summary_<cid>.md sintetico in italiano conforme STE100."""
    env = ser_res["envelope"]
    lines = [
        f"# Executive Summary Checkpoint: `{safe_cid}`",
        "",
        f"* **Milestone:** `{env.get('milestone', 'Auto-Saved Milestone')}`",
        f"* **Turno FSM:** `{env.get('turn', 0)}` (`{env.get('turn_phase', 'IDLE_CHECKPOINT')}`)",
        f"* **Token Contesto:** `{env.get('tokens', 0)}` | **Step:** `{env.get('steps', 0)}`",
        (
            f"* **Baseline Test:** `{env.get('baseline_tests', 0)}`"
            f" (`{env.get('baseline_pass_rate_pct', 100.0):.1f}%`)"
        ),
        f"* **Template 12 Preservato:** `{'SI' if preserved_t12 else 'NO'}`",
        "",
        "## Hard-Deny Automatici (Coda Recente)",
    ]
    if hard_denies:
        lines.extend(_format_hard_deny_line(ev) for ev in hard_denies)
    else:
        lines.append("* Nessun hard-deny registrato nella sessione corrente.")
    return "\n".join(lines) + "\n"


def _write_compact_handoff_targets(
    project_root: Path,
    sess_dir: Optional[Path],
    out_dir: Path,
    safe_cid: str,
    ser_res: Dict[str, Any],
    preserve_t12: bool,
) -> str:
    write_fn = _parent_attr("_write_dual_files", _write_dual_files, _ORIG_WRITE_DUAL_FILES)
    if preserve_t12:
        cp_v2 = out_dir / f"compact_checkpoint_{safe_cid}.json"
        write_fn(
            project_root,
            cp_v2,
            sess_dir,
            f"compact_checkpoint_{safe_cid}.json",
            json.dumps(ser_res["envelope"], indent=2, ensure_ascii=False).encode("utf-8"),
            already_locked=True,
        )
        return str(cp_v2)
    prompt_file, latest_file = (
        out_dir / "next_session_prompt.md",
        out_dir / "session_handoff_latest.json",
    )
    write_fn(
        project_root,
        prompt_file,
        sess_dir,
        "next_session_prompt.md",
        ser_res["compiled_markdown"].encode("utf-8"),
        already_locked=True,
    )
    write_fn(
        project_root,
        latest_file,
        sess_dir,
        "session_handoff_latest.json",
        json.dumps(ser_res["envelope"], indent=2, ensure_ascii=False).encode("utf-8"),
        already_locked=True,
    )
    return str(prompt_file)


def _render_compact_executive_summary(
    args: argparse.Namespace,
    project_root: Path,
    cid: Optional[str],
    safe_cid: str,
    ser_res: Dict[str, Any],
    preserve_t12: bool,
    sess_dir: Optional[Path],
    out_dir: Path,
) -> int:
    """
    Compila executive_summary_<cid>.md ed esegue persistenza sincronizzata del compact checkpoint.
    """
    hard_denies = _read_hard_denies_tail(cid)
    exec_sum_md = _compile_executive_summary_md(safe_cid, ser_res, hard_denies, preserve_t12)
    exec_sum_file = out_dir / f"executive_summary_{safe_cid}.md"
    if args.dry_run:
        print(
            json.dumps(
                {
                    "status": "DRY_RUN",
                    "dry_run": True,
                    "passed": True,
                    "preserved_template_12": preserve_t12,
                    "executive_summary_path": str(exec_sum_file),
                    "hard_denies_count": len(hard_denies),
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    mutex_cls = _parent_attr(
        "Win32NamedMutex", Win32NamedMutex, _ORIG_WIN32_NAMED_MUTEX, check_facades=True
    )
    gen_ctx_fn = _parent_attr(
        "generate_active_context_view",
        generate_active_context_view,
        _ORIG_GENERATE_ACTIVE_CONTEXT_VIEW,
    )
    write_fn = _parent_attr("_write_dual_files", _write_dual_files, _ORIG_WRITE_DUAL_FILES)
    with mutex_cls(
        get_handoff_state_mutex_name(project_root.resolve()), timeout_ms=2000, is_path=False
    ):
        v2_path = _write_compact_handoff_targets(
            project_root, sess_dir, out_dir, safe_cid, ser_res, preserve_t12
        )
        ctx_res = gen_ctx_fn(
            root=project_root,
            profile=str(args.profile or "generation"),
            dry_run=False,
            conversation_id=cid,
            state_sha256_override=ser_res["envelope"]["state_sha256"],
            lane_id=getattr(args, "lane_id", None),
            already_locked=True,
            session_only=True,
        )
        write_fn(
            project_root,
            exec_sum_file,
            sess_dir,
            f"executive_summary_{safe_cid}.md",
            exec_sum_md.encode("utf-8"),
            already_locked=True,
        )
    receipt = {
        "status": "COMPACT_CHECKPOINT_SAVED",
        "passed": bool(ctx_res.get("passed", True)),
        "project_root": str(project_root),
        "conversation_id": cid or "",
        "preserved_template_12": preserve_t12,
        "handoff_v2_path": v2_path,
        "active_context_path": str(
            ctx_res.get("output_path", project_root / "nk_tracking" / "active_context.md")
        ),
        "executive_summary_path": str(exec_sum_file),
        "hard_denies_count": len(hard_denies),
    }
    print(json.dumps(receipt, indent=2, ensure_ascii=False))
    return 0 if receipt["passed"] else 1


def get_repo_batch_mutex_name(root: Union[str, Path]) -> str:
    """Restituisce il nome canonico Global\\NK_RepoBatchLock_<sha16> per compatibilita CLI."""
    return _win32_batch_mutex_name(root)


_MEM_BOOL_FLAGS: Tuple[Tuple[str, str], ...] = (
    ("--memory", "Attiva il motore di memoria episodica 3-Tier"),
    ("--recall", "Esegue ricerca ibrida RRF"),
    ("--append", "Aggiunge un episodio"),
    ("--tier1-sync", "Sincronizza tier1_active_capsule.json"),
    ("--consolidate", "Consolida episodi simili"),
)
_MEM_STR_FLAGS: Tuple[Tuple[str, str], ...] = (
    ("--base-dir", "Directory base memoria"),
    ("--domain", "Dominio NK o alias"),
    ("--query", "Query --recall"),
    ("--title", "Titolo episodio"),
    ("--content", "Contenuto episodio"),
    ("--tags", "Tag separati da virgola"),
    ("--output", "Output capsula Tier-1"),
)


def _build_handoff_cli_parser() -> argparse.ArgumentParser:
    parser = _build_parser()
    for flag, hlp in _MEM_BOOL_FLAGS:
        parser.add_argument(flag, action="store_true", help=hlp)
    for flag, hlp in _MEM_STR_FLAGS:
        parser.add_argument(flag, type=str, default=None, help=hlp)
    parser.add_argument(
        "--threshold", type=float, default=None, help="Soglia coseno per --consolidate"
    )
    return parser


def _run_memory_cli(args: Any) -> int:
    sub_argv: List[str] = []
    for attr, flag in (
        ("base_dir", "--base-dir"),
        ("domain", "--domain"),
        ("query", "--query"),
        ("title", "--title"),
        ("content", "--content"),
        ("tags", "--tags"),
        ("output", "--output"),
        ("threshold", "--threshold"),
    ):
        if (val := getattr(args, attr, None)) is not None:
            sub_argv.extend([flag, str(val)])
    if (prof_val := getattr(args, "profile", None)) is not None and str(prof_val).strip():
        sub_argv.extend(["--profile", str(prof_val).strip()])
    for attr, flag in (
        ("recall", "--recall"),
        ("append", "--append"),
        ("tier1_sync", "--tier1-sync"),
        ("consolidate", "--consolidate"),
        ("json", "--json"),
    ):
        if getattr(args, attr, False):
            sub_argv.append(flag)
    return int(importlib.import_module("_internal.memory_3tier_engine.engine_core").main(sub_argv))


def _run_release_zip_mode(hub_root: Path, out_zip_raw: str) -> int:
    from _internal.nk_common.release_packager import build_release_zip

    try:
        res = build_release_zip(hub_root, Path(out_zip_raw))
    except (OSError, ValueError) as exc:
        print(
            json.dumps(
                {"status": "ERROR", "passed": False, "error": str(exc)},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 1
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("passed") else 1


def _dispatch_early_cli_modes(args: Any, hub_root: Path, project_root: Path) -> Optional[int]:
    """Gestisce le modalita CLI anticipate memory, release zip, serialize, compact_checkpoint e
    registry.
    """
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
    hub_root, project_root = resolve_cli_roots(args, eff_ws_root)
    if (early_rc := _dispatch_early_cli_modes(args, hub_root, project_root)) is not None:
        return early_rc
    eff_cid = _normalize_cli_conv_id(args.conversation_id)
    try:
        cli_turn = _parse_optional_turn(args.turn)
    except ValueError as exc:
        print(
            json.dumps(
                {"status": "ERROR", "passed": False, "error": str(exc)},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 2
    if args.record_wave is not None:
        return _handle_record_wave_cli(args, project_root, eff_cid)
    ctx = build_cli_handoff_context(args, project_root, eff_cid, cli_turn)
    if (sub_rc := dispatch_standalone_subcommands(args, project_root, ctx)) is not None:
        return sub_rc
    enrich_cli_runtime_state(args, project_root, eff_ws_root, ctx)
    metadata = build_handoff_metadata(hub_root, project_root, ctx)
    lint_fn = resolve_facade_attr(_FACADES, "lint_prompt_text", lint_prompt_text)
    compiled_prompt, lint_report, lint_err_rc = compile_and_lint_handoff_prompt(
        project_root, ctx, metadata, lint_fn
    )
    if lint_err_rc is not None:
        return lint_err_rc
    if ctx["is_dry_run"]:
        return emit_dry_run_handoff(args, project_root, ctx, metadata, compiled_prompt, lint_report)
    write_fn = _parent_attr("_write_dual_files", _write_dual_files, _ORIG_WRITE_DUAL_FILES)
    return persist_handoff_outputs(args, project_root, ctx, metadata, compiled_prompt, write_fn)


def _estimate_cli_tokens(total_chars: int) -> int:
    return estimate_cli_tokens(total_chars)


def _resolve_fallback_shard_path(base_dir: Path, rel_p: str) -> Optional[Path]:
    if base_dir.parent.name == ".staging":
        return base_dir.parent.parent / "nk_genome" / rel_p
    if base_dir.parent.parent.name == "lanes" and base_dir.parent.parent.parent.name == ".staging":
        return base_dir.parents[3] / "nk_genome" / rel_p
    return None


def _load_shard_json(base_dir: Path, rel_p: str) -> Optional[Dict[str, Any]]:
    sf = base_dir / rel_p
    if (
        not sf.is_file()
        and (alt := _resolve_fallback_shard_path(base_dir, rel_p)) is not None
        and alt.is_file()
    ):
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
        merged["docs_and_setup_index"] = {
            k: {"name": k, **v}
            for k, v in sdata["docs_and_setup_index"].items()
            if isinstance(v, dict)
        }
    if sdata.get("milestone_anchor_id"):
        merged["milestone_anchor_id"] = sdata["milestone_anchor_id"]


def _apply_domain_shard_entry(
    sdata: Dict[str, Any],
    sid: str,
    slim_data: Dict[str, Any],
    dom_out: Dict[str, Any],
    sk_out: Dict[str, Any],
    sc_out: Dict[str, Any],
    ag_out: Dict[str, Any],
    disp_out: Dict[str, Any],
) -> None:
    apply_domain_shard_entry(sdata, sid, slim_data, dom_out, sk_out, sc_out, ag_out, disp_out)


def _dispatch_single_shard(
    sid: str,
    sdata: Dict[str, Any],
    slim_data: Dict[str, Any],
    merged: Dict[str, Any],
    buckets: Dict[str, Dict[str, Any]],
) -> None:
    if sid == "DOM-00":
        _apply_dom00_shard(sdata, merged)
        return
    if sid == "DOM-06":
        merged["release_meta"] = sdata
        return
    _apply_domain_shard_entry(
        sdata,
        sid,
        slim_data,
        buckets["domains"],
        buckets["skills_index"],
        buckets["scripts_index"],
        buckets["native_agents_index"],
        buckets["intent_dispatch_table"],
    )


def rehydrate_manifest_from_shards(
    manifest_path: Path, slim_data: Dict[str, Any]
) -> Dict[str, Any]:
    """Ricompone in memoria il manifesto completo a partire dagli shard DOM-00..DOM-06."""
    shards_decl = slim_data.get("shards")
    if not isinstance(shards_decl, dict) or not shards_decl:
        return slim_data
    base_dir = manifest_path.parent
    merged: Dict[str, Any] = dict(slim_data)
    buckets: Dict[str, Dict[str, Any]] = {
        "domains": {},
        "skills_index": {},
        "scripts_index": {},
        "native_agents_index": {},
        "intent_dispatch_table": {},
    }
    for sid, rel_p in sorted(shards_decl.items()):
        if (sdata := _load_shard_json(base_dir, str(rel_p))) is not None:
            _dispatch_single_shard(sid, sdata, slim_data, merged, buckets)
    return finalize_rehydrated_manifest(slim_data, merged, buckets)


__all__ = [
    "HANDOFF_VERSION",
    "SKILL_PRIMARY_SCRIPTS",
    "Win32LockError",
    "Win32LockTimeoutError",
    "build_handoff_manifest_v1",
    "compile_template_11_prompt",
    "compile_template_12_state_handoff",
    "get_repo_batch_mutex_name",
    "locate_transcript",
    "main",
    "persist_intent_brief",
    "record_fsm_checkpoint",
    "record_idle_checkpoint_anchor",
    "record_wave_dispatch_anchor",
    "record_wave_dispatch_from_raw",
    "rehydrate_manifest_from_shards",
    "resolve_hub_and_project_roots",
    "resolve_session_tracking_dir",
    "resume_from_anchor",
    "select_auto_checkpoint_template",
    "serialize_handoff_v2",
]
