# -*- coding: utf-8 -*-
"""Helper Template 12, hard-denies tail ed executive summary per nk_session_handoff CLI."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from _internal.nk_common.epistemic_firewall_rules import T12_START, redact_pii_deterministic
from _internal.nk_common.facade_boot import resolve_facade_attr
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_session_handoff.constants import _SAFE_SESSION_CONV_ID_RE
from _internal.nk_session_handoff.context_view import generate_active_context_view
from _internal.nk_session_handoff.ecosystem_helpers import _read_tail_lines
from _internal.nk_session_handoff.lane_isolation import write_session_isolated_files
from _internal.nk_session_handoff.session_state import (
    SESSION_RETENTION_LIMIT,
    Win32NamedMutex,
    get_handoff_state_mutex_name,
    prune_session_tracking_dirs,
)

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")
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
    if check_facades:
        return resolve_facade_attr(_FACADES, name, local_val)
    return local_val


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
    rec_cid = str(glob_json.get("conversation_id") or "").strip()
    clean_cid = str(conv_id or "").strip()
    if clean_cid and rec_cid and rec_cid != clean_cid:
        return False
    if _is_t12_json_active(glob_json):
        return True
    return False if (clean_cid and rec_cid == clean_cid) else None


def _has_active_template_12_state(
    project_root: Path, sess_dir: Optional[Path], *, conv_id: Optional[str] = None
) -> bool:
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
    reason_clean = reason_clean.replace("\r", " ").replace("\n", " ")[:140]
    return f"* `[{ts}]` **{code}** su `{target}`: {reason_clean}"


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
    args: argparse.Namespace,
    project_root: Path,
    cid: Optional[str],
    safe_cid: str,
    ser_res: Dict[str, Any],
    preserve_t12: bool,
    sess_dir: Optional[Path],
    out_dir: Path,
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
        ctx_res = gen_ctx_fn(root=project_root, profile=str(args.profile or "generation"), dry_run=False, conversation_id=cid, state_sha256_override=ser_res["envelope"]["state_sha256"], lane_id=getattr(args, "lane_id", None), already_locked=True)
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
