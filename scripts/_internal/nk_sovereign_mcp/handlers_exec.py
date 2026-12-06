# -*- coding: utf-8 -*-
"""Esecutore Job Object Win32, sanitizzazione env e ricevute MCP firmate (pure stdlib -S)."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.command_ledger import (
    append_ledger_entry,
    read_ledger_tail as _cl_read_ledger_tail,
    resolve_command_ledger_path,  # noqa: F401
    verify_command_ledger,  # noqa: F401
)
from _internal.nk_common.io import win_long_path  # noqa: F401
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex  # noqa: F401
from _internal.nk_common.report_signing import sign_report_payload
from _internal.nk_common.staging_manifest import is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook  # noqa: F401
from _internal.nk_common.win32_mutex import repo_path_hash12  # noqa: F401
from _internal.nk_sovereign_mcp.win32_job import (  # noqa: F401
    _close_job,
    _create_kill_job,
    _resume_process_threads,
    _win32_kernel32,
    exec_in_win32_job,
)

_CLEAN_ENV_KEEP_EXACT = (
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE",
    "HOMEDRIVE", "HOMEPATH", "APPDATA", "SYSTEMDRIVE", "PROGRAMDATA",
    "NK_GOVERNANCE_HMAC_KEY_PATH", "NK_GOVERNANCE_NONCE_STORE_PATH",
    "NK_TENSOR_RSI_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH",
    "NK_COMMAND_LEDGER_PATH", "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_COMMIT_TRAIN_DIR",
    "NK_EVIDENCE_CACHE_DIR", "NK_MODEL_PROFILE", "NK_PARALLEL_DIR", "NK_HOOKS_TEMP_DIR", "NK_HOLDOUT_DIR",
    "NK_ROLLBACK_SNAPSHOTS_DIR", "NK_GIT_PUSH_LEDGER_PATH",
)
_CLEAN_ENV_KEEP_PREFIXES = ("NK_AUTONOMOUS_QUEUE_",)
_VALID_STATUSES = frozenset({"OK", "DENIED", "BLOCKED", "ERROR"})
_VALID_TIERS = frozenset({"TIER_A", "TIER_B", "TIER_C", "TIER_REDLINE"})
_MAX_STREAM_CHARS = 65536
_WIN32_NO_WINDOW = 0x08000200


def _should_keep_env_var(key: str) -> bool:
    return key in _CLEAN_ENV_KEEP_EXACT or key.startswith(_CLEAN_ENV_KEEP_PREFIXES)


def build_clean_env(repo_root: Path) -> Dict[str, str]:
    """Costruisce ambiente sanitizzato UTF-8 senza percorsi staging in PYTHONPATH."""
    env = {k: v for k, v in os.environ.items() if _should_keep_env_var(k)}
    env.update({
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1", "PYTHONPATH": str((repo_root / "scripts").resolve()),
    })
    return env


def _bound_text(raw: Optional[str]) -> str:
    txt = str(raw or "")
    return txt if len(txt) <= _MAX_STREAM_CHARS else txt[:_MAX_STREAM_CHARS] + "\n...[TRUNCATED]"


def _try_decode_json_dict(decoder: json.JSONDecoder, clean: str, idx: int) -> Optional[Dict[str, Any]]:
    try:
        obj, end = decoder.raw_decode(clean, idx)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) and not clean[end:].strip() else None


def _parse_stdout_json(stdout_txt: str) -> Optional[Dict[str, Any]]:
    clean = stdout_txt.strip()
    if not clean:
        return None
    decoder = json.JSONDecoder(object_pairs_hook=lambda p: no_dup_pairs_hook(p, exc_cls=ValueError))
    offsets = ([0] if clean.startswith("{") else []) + [m.start() + 1 for m in re.finditer(r"\n\{", clean)]
    return next((obj for idx in reversed(offsets) if (obj := _try_decode_json_dict(decoder, clean, idx)) is not None), None)


def run_sandboxed_cmd(
    cmd: Sequence[str], repo_root: Path, *, cwd: Optional[Path] = None, timeout_sec: float = 120.0, stdin_text: Optional[str] = None,
) -> Dict[str, Any]:
    """Esegue un comando shell=False in Job Object Win32 con timeout e stream limitati."""
    eff_timeout = min(300.0, max(1.0, float(timeout_sec)))
    eff_cwd = str(cwd or Path(tempfile.gettempdir()))
    cflags = _WIN32_NO_WINDOW if sys.platform == "win32" else 0
    rc, timed_out, out_raw, err_raw = exec_in_win32_job(
        cmd, eff_cwd, build_clean_env(repo_root), cflags, eff_timeout, stdin_text=stdin_text,
    )
    return {
        "exit_code": rc,
        "timed_out": timed_out,
        "stdout": _bound_text(out_raw),
        "stderr": _bound_text(err_raw),
        "parsed_json": _parse_stdout_json(out_raw),
    }


def _resolve_pinned_mcp_entrypoint() -> Tuple[Path, Path]:
    hub_scripts = Path(__file__).resolve().parents[2]
    if any(part.lower() == ".staging" for part in hub_scripts.parts):
        raise ValueError(f"hub_scripts non puo risiedere in .staging: {hub_scripts}")
    if is_reparse_entry(hub_scripts):
        raise ValueError(f"Reparse point vietato su hub_scripts: {hub_scripts}")
    mcp_py = hub_scripts / "nk_sovereign_mcp.py"
    if is_reparse_entry(mcp_py) or not mcp_py.is_file():
        raise ValueError(f"nk_sovereign_mcp.py assente o reparse: {mcp_py}")
    return hub_scripts.parent, mcp_py


def _coerce_opt_report_arg(val: Any) -> Any:
    return str(val) if isinstance(val, Path) else val


def run_token_broker_worker(
    repo_root: Path,
    *,
    conv_id: str,
    lane_id: Optional[str] = None,
    milestone: Optional[str] = None,
    dast_report: Any = None,
    rsi_report: Any = None,
    dry_run: bool = False,
    reason: str = "Sovereign Broker Tier B attested promotion",
    git_sync: bool = False,
    verify_baseline: bool = False,
    keep_staging: bool = False,
    timeout_sec: float = 240.0,
) -> Dict[str, Any]:
    """Esegue TokenBroker.evaluate_and_promote in sottoprocesso -I -S -B -u fresco con _AntiStagingFinder."""
    hub_root, mcp_py = _resolve_pinned_mcp_entrypoint()
    cmd = [sys.executable, "-I", "-S", "-B", "-u", "-X", "utf8", str(mcp_py), "--repo-root", str(hub_root), "--broker-worker"]
    payload = {
        "repo_root": str(Path(repo_root).resolve()),
        "conv_id": conv_id,
        "lane_id": lane_id,
        "milestone": milestone,
        "dast_report": _coerce_opt_report_arg(dast_report),
        "rsi_report": _coerce_opt_report_arg(rsi_report),
        "dry_run": bool(dry_run),
        "reason": reason,
        "git_sync": bool(git_sync),
        "verify_baseline": bool(verify_baseline),
        "keep_staging": bool(keep_staging),
    }
    res = run_sandboxed_cmd(cmd, hub_root, timeout_sec=timeout_sec, stdin_text=json.dumps(payload, ensure_ascii=False))
    parsed = res.get("parsed_json")
    if isinstance(parsed, dict):
        return parsed
    return {
        "status": "ERROR",
        "exit_code": int(res.get("exit_code") or 1),
        "reason": _clean_str(res.get("stderr") or res.get("stdout"), "broker_worker_invalid_output", 240),
    }


def read_ledger_tail(repo_root: Path, limit: int = 10) -> Dict[str, Any]:
    """Legge le ultime N voci del command ledger verificando la catena HMAC."""
    return _cl_read_ledger_tail(repo_root, tail_limit=limit)


def _normalize_status_and_tier(status: str, tier: str) -> Tuple[str, str]:
    up_st = str(status or "ERROR").strip().upper()
    up_tier = str(tier or "TIER_A").strip().upper()
    if up_st == "TIER_REDLINE_BLOCKED":
        return "BLOCKED", "TIER_REDLINE"
    if up_st == "REQUIRES_HUMAN_TIER_C":
        up_st = "BLOCKED"
    return (up_st if up_st in _VALID_STATUSES else "ERROR"), (up_tier if up_tier in _VALID_TIERS else "TIER_A")


def _clean_str(val: Any, default: str = "", max_len: int = 0) -> str:
    txt = ("" if val is None else str(val)).strip()
    out = txt if txt else default
    return out[:max_len] if max_len > 0 else out


def _extract_ledger_seq_hash(led: Mapping[str, Any], details: Dict[str, Any]) -> Tuple[int, str, bool]:
    seq_v, rec_h = int(led.get("seq", 0)), _clean_str(led.get("record_hash"))
    if seq_v > 0 and rec_h:
        return seq_v, rec_h, True
    details["ledger_error"] = "ledger_entry_incomplete"
    return 0, "", False


def _try_append_ledger(
    repo_root: Path, eff_cid: str, eff_tool: str, eff_lane: str,
    exit_code: int, eff_stg: str, eff_st: str, eff_tier: str, reason: str, details: Dict[str, Any],
) -> Tuple[int, str, bool]:
    try:
        led = append_ledger_entry(
            repo_root, conv_id=eff_cid, tool_name=eff_tool, lane_id=eff_lane, exit_code=exit_code,
            staging_manifest_sha256=eff_stg, status=eff_st, meta={"tier": eff_tier, "reason": _clean_str(reason, "ok", 120)},
        )
    except (OSError, ValueError, TimeoutError) as exc:
        details["ledger_error"] = str(exc)
        return 0, "", False
    return _extract_ledger_seq_hash(led, details)


def _apply_receipt_ledger(
    repo_root: Path, eff_cid: str, eff_tool: str, eff_lane: str,
    eff_rc: int, eff_stg: str, eff_st: str, eff_tier: str, eff_reason: str, eff_details: Dict[str, Any],
) -> Tuple[int, str, str, int, str]:
    seq_num, rec_hash, led_ok = _try_append_ledger(repo_root, eff_cid, eff_tool, eff_lane, eff_rc, eff_stg, eff_st, eff_tier, eff_reason, eff_details)
    if led_ok or eff_st != "OK":
        return seq_num, rec_hash, eff_st, eff_rc, eff_reason
    return seq_num, rec_hash, "ERROR", (eff_rc if eff_rc != 0 else 1), f"ledger_append_failed:{eff_details.get('ledger_error', 'unknown')}"


def build_signed_mcp_receipt(
    repo_root: Path, *, tool_name: str, status: str, conv_id: str, lane_id: str = "", tier: str = "TIER_A",
    exit_code: int = 0, reason: str = "ok", staging_manifest_sha256: str = "",
    details: Optional[Mapping[str, Any]] = None, log_ledger: bool = True,
    ledger_seq: Optional[int] = None, ledger_hash: str = "",
) -> Dict[str, Any]:
    """Costruisce, registra nel ledger e firma HMAC-SHA256 una ricevuta SovereignMCPReceiptV1."""
    eff_st, eff_tier = _normalize_status_and_tier(status, tier)
    eff_tool, eff_cid, eff_lane = _clean_str(tool_name, "unknown", 64), _clean_str(conv_id, "mcp_anonymous", 64), _clean_str(lane_id)
    raw_stg = _clean_str(staging_manifest_sha256).lower()
    eff_stg = raw_stg if (raw_stg and is_valid_sha256_hex(raw_stg)) else ""
    eff_details, eff_rc, eff_reason = (dict(details) if isinstance(details, Mapping) else {}), int(exit_code), _clean_str(reason, "ok")
    seq_num = max(0, int(ledger_seq)) if ledger_seq is not None else 0
    rec_hash = _clean_str(ledger_hash)
    if log_ledger and ledger_seq is None:
        seq_num, rec_hash, eff_st, eff_rc, eff_reason = _apply_receipt_ledger(
            repo_root, eff_cid, eff_tool, eff_lane, eff_rc, eff_stg, eff_st, eff_tier, eff_reason, eff_details,
        )
    body: Dict[str, Any] = {
        "schema_version": "v1", "tool_name": eff_tool, "status": eff_st, "conv_id": eff_cid,
        "lane_id": eff_lane, "tier": eff_tier, "exit_code": eff_rc,
        "reason": eff_reason, "ledger_seq": seq_num, "ledger_record_hash": rec_hash,
        "staging_manifest_sha256": eff_stg, "details": eff_details, "timestamp_utc": time.time(),
    }
    return sign_report_payload("mcp", body, repo_root, eff_stg)


def _coerce_broker_details(raw_det: Any) -> Dict[str, Any]:
    eff_det = dict(raw_det) if isinstance(raw_det, Mapping) else {}
    eff_det.setdefault("action", "dry_run" if eff_det.get("dry_run") else "promote")
    return eff_det


def _adapt_blocked_broker_receipt(
    repo_root: Path, broker_res: Mapping[str, Any], raw_status: str, stg_sha: str, conv_id: str, lane_id: str,
) -> Dict[str, Any]:
    raw_tier = _clean_str(broker_res.get("tier"), "TIER_C").upper()
    eff_tier = "TIER_REDLINE" if (raw_status == "TIER_REDLINE_BLOCKED" or raw_tier == "TIER_REDLINE") else "TIER_C"
    det = {k: v for k, v in broker_res.items() if k != "report_signature"}
    det.setdefault("action", "promote")
    return build_signed_mcp_receipt(
        repo_root, tool_name="nk_promote_and_refreeze", status="BLOCKED", conv_id=conv_id,
        lane_id=lane_id, tier=eff_tier, exit_code=2, reason=_clean_str(broker_res.get("reason"), raw_status),
        staging_manifest_sha256=stg_sha, details=det, log_ledger=True,
    )


def adapt_broker_receipt(
    repo_root: Path, broker_res: Mapping[str, Any], *, conv_id: str, lane_id: str = "",
) -> Dict[str, Any]:
    """Normalizza l'esito di TokenBroker in ricevuta MCP firmata (mappando Tier C / Redline su BLOCKED)."""
    raw_status, stg_sha = _clean_str(broker_res.get("status"), "ERROR").upper(), _clean_str(broker_res.get("staging_manifest_sha256"))
    if raw_status in ("REQUIRES_HUMAN_TIER_C", "TIER_REDLINE_BLOCKED"):
        return _adapt_blocked_broker_receipt(repo_root, broker_res, raw_status, stg_sha, conv_id, lane_id)
    raw_seq = broker_res.get("ledger_seq")
    seq_val = int(raw_seq) if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) else 0
    raw_rc = broker_res.get("exit_code")
    eff_det = _coerce_broker_details(broker_res.get("details"))
    return build_signed_mcp_receipt(
        repo_root, tool_name="nk_promote_and_refreeze", status=raw_status, conv_id=conv_id,
        lane_id=_clean_str(broker_res.get("lane_id"), lane_id), tier=_clean_str(broker_res.get("tier"), "TIER_B"),
        exit_code=int(raw_rc) if isinstance(raw_rc, int) and not isinstance(raw_rc, bool) else 0,
        reason=_clean_str(broker_res.get("reason"), "ok"), staging_manifest_sha256=stg_sha,
        details=eff_det, log_ledger=(seq_val == 0),
        ledger_seq=seq_val if seq_val > 0 else None, ledger_hash=_clean_str(broker_res.get("ledger_record_hash")),
    )
