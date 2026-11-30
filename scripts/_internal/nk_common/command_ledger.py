# -*- coding: utf-8 -*-
"""Ledger JSONL append-only firmato HMAC-SHA256 e hash-chained per comandi MCP (pure stdlib -S)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from _internal.nk_common.io import win_long_path
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, resolve_local_appdata_dir
from _internal.nk_common.report_signing import ensure_report_signing_hmac_key, resolve_report_signing_hmac_key_path
from _internal.nk_common.staging_manifest import (
    canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook,
)
from _internal.nk_common.win32_mutex import repo_path_hash12

_GENESIS_HASH = "0" * 64
_LEDGER_DOMAIN_PREFIX = b"nk-cmd-ledger-v1:"
_LEDGER_MUTEX_WAIT_MS = 5000


def _ledger_mutex_name(ledger_path: Path) -> str:
    return f"Local\\NK_CommandLedger_{repo_path_hash12(ledger_path)}"


def resolve_command_ledger_path(repo_root: Union[str, Path]) -> Path:
    """Risolve il percorso NVMe locale del ledger comandi verificando reparse point."""
    if (env_p := os.environ.get("NK_COMMAND_LEDGER_PATH", "").strip()):
        cand = Path(env_p).expanduser()
    else:
        repo_h12 = repo_path_hash12(Path(repo_root).resolve())
        cand = resolve_local_appdata_dir() / "nk_hub" / "ledgers" / repo_h12 / "command_ledger.jsonl"
    for p in (cand.parent.parent, cand.parent, cand):
        if is_reparse_entry(p):
            raise OSError(f"Reparse point vietato su command ledger: {p}")
    return cand.resolve()


def _read_key_bytes(resolved: Path) -> bytes:
    if is_reparse_entry(resolved) or not resolved.is_file():
        raise ValueError(f"Chiave HMAC ledger assente o non valida: {resolved}")
    if not (raw := resolved.read_bytes().strip()):
        raise ValueError(f"Chiave HMAC ledger vuota: {resolved}")
    return raw


def _compute_record_hash(entry: Mapping[str, Any]) -> str:
    body = {k: v for k, v in entry.items() if k not in ("record_hash", "hmac_sha256")}
    return hashlib.sha256(canonical_json_bytes(body)).hexdigest()


def _compute_entry_hmac(entry: Mapping[str, Any], key_bytes: bytes) -> str:
    body = {k: v for k, v in entry.items() if k != "hmac_sha256"}
    return hmac.new(key_bytes, _LEDGER_DOMAIN_PREFIX + canonical_json_bytes(body), hashlib.sha256).hexdigest()


def _validate_entry_ids_and_ec(item: Dict[str, Any], idx: int, repo_h12: str) -> Optional[str]:
    seq_val = item.get("seq")
    if isinstance(seq_val, bool) or not isinstance(seq_val, int) or seq_val != idx:
        return f"binding o seq non valido a riga {idx}: {seq_val!r}"
    if item.get("repo_hash12") != repo_h12:
        return f"binding o seq non valido a riga {idx}: {seq_val!r}"
    ec_val = item.get("exit_code")
    if isinstance(ec_val, bool) or not isinstance(ec_val, int):
        return f"exit_code non valido a seq={idx}: {ec_val!r}"
    return None


def _validate_single_entry(
    item: Any, idx: int, expected_prev: str, repo_h12: str, key_bytes: bytes
) -> Optional[str]:
    if not isinstance(item, dict):
        return f"entry non dict a seq={idx}"
    if (err := _validate_entry_ids_and_ec(item, idx, repo_h12)) is not None:
        return err
    if item.get("prev_hash") != expected_prev:
        return f"prev_hash interrotto a seq={idx}"
    if item.get("record_hash") != _compute_record_hash(item):
        return f"record_hash manomesso a seq={idx}"
    sig = item.get("hmac_sha256")
    if not is_valid_sha256_hex(sig) or not hmac.compare_digest(_compute_entry_hmac(item, key_bytes), str(sig).lower()):
        return f"hmac_sha256 non valido a seq={idx}"
    return None


def _scan_and_verify_ledger(
    ledger_path: Path, repo_h12: str, key_bytes: bytes, *, tail_limit: int = 0
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    errors: List[str] = []
    parsed_items: List[Dict[str, Any]] = []
    expected_prev, count = _GENESIS_HASH, 0
    try:
        if is_reparse_entry(ledger_path):
            raise OSError(f"Reparse point vietato su command ledger: {ledger_path}")
        raw_text = win_long_path(ledger_path).read_text(encoding="utf-8-sig")
        for line in raw_text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            count += 1
            try:
                item = json.loads(stripped, object_pairs_hook=no_dup_pairs_hook)
            except ValueError as exc:
                errors.append(f"json non valido a seq={count}: {exc}")
                expected_prev = ""
                continue
            if (err := _validate_single_entry(item, count, expected_prev, repo_h12, key_bytes)) is not None:
                errors.append(err)
            elif tail_limit > 0 and isinstance(item, dict):
                parsed_items.append(item)
            expected_prev = str(item.get("record_hash") or "") if isinstance(item, dict) else ""
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        errors.append(str(exc))
    state = {
        "valid": len(errors) == 0, "entries_count": count, "last_seq": count,
        "last_hash": expected_prev, "errors": errors, "ledger_path": str(ledger_path),
    }
    tail = parsed_items[-tail_limit:] if (tail_limit > 0 and not errors) else []
    return state, tail


def _verify_entries_unlocked(ledger_path: Path, repo_h12: str, key_bytes: bytes) -> Dict[str, Any]:
    state, _ = _scan_and_verify_ledger(ledger_path, repo_h12, key_bytes)
    return state


def _append_line_atomic(ledger_path: Path, line_bytes: bytes) -> None:
    win_long_path(ledger_path.parent).mkdir(parents=True, exist_ok=True)
    if is_reparse_entry(ledger_path.parent) or is_reparse_entry(ledger_path):
        raise OSError(f"Reparse point vietato prima di append su ledger: {ledger_path}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    fd = os.open(str(win_long_path(ledger_path)), flags, 0o600)
    try:
        written = 0
        while written < len(line_bytes):
            n_w = os.write(fd, line_bytes[written:])
            if n_w <= 0:
                raise OSError("Short write su command ledger")
            written += n_w
        os.fsync(fd)
    finally:
        os.close(fd)


def _validate_append_inputs(
    conv_id: str, tool_name: str, exit_code: int, staging_manifest_sha256: str,
) -> Tuple[str, str, str]:
    clean_cid, clean_tool = str(conv_id or "").strip(), str(tool_name or "").strip()
    if not clean_cid or not clean_tool:
        raise ValueError("conv_id e tool_name sono obbligatori per il command ledger")
    if isinstance(exit_code, bool) or not isinstance(exit_code, int):
        raise ValueError(f"exit_code non valido: {exit_code!r}")
    clean_stg = str(staging_manifest_sha256 or "").strip().lower()
    if clean_stg and not is_valid_sha256_hex(clean_stg):
        raise ValueError(f"staging_manifest_sha256 non valido: {staging_manifest_sha256!r}")
    return clean_cid, clean_tool, clean_stg


def _next_ledger_seq_and_hash(ledger_path: Path, repo_h12: str, key_bytes: bytes) -> Tuple[int, str]:
    if not ledger_path.exists():
        return 1, _GENESIS_HASH
    state = _verify_entries_unlocked(ledger_path, repo_h12, key_bytes)
    if not state["valid"]:
        raise ValueError(f"Command ledger corrotto: {state['errors']}")
    return int(state["last_seq"]) + 1, str(state["last_hash"])


def append_ledger_entry(
    repo_root: Union[str, Path], *, conv_id: str, tool_name: str, lane_id: str = "",
    exit_code: int = 0, staging_manifest_sha256: str = "", status: str = "OK",
    meta: Optional[Mapping[str, Any]] = None, key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Appende una voce HMAC-signed e hash-chained al command ledger sotto Named Mutex."""
    clean_cid, clean_tool, clean_stg = _validate_append_inputs(conv_id, tool_name, exit_code, staging_manifest_sha256)
    resolved_repo = Path(repo_root).resolve()
    repo_h12, ledger_path = repo_path_hash12(resolved_repo), resolve_command_ledger_path(resolved_repo)
    key_bytes = _read_key_bytes(ensure_report_signing_hmac_key(key_path))
    with FailClosedNamedMutex(_ledger_mutex_name(ledger_path), wait_ms=_LEDGER_MUTEX_WAIT_MS):
        seq, prev_hash = _next_ledger_seq_and_hash(ledger_path, repo_h12, key_bytes)
        entry: Dict[str, Any] = {
            "version": "v1", "seq": seq, "repo_hash12": repo_h12, "conv_id": clean_cid,
            "tool_name": clean_tool, "lane_id": str(lane_id or "").strip(),
            "exit_code": int(exit_code), "staging_manifest_sha256": clean_stg,
            "status": str(status or "OK").strip(),
            "meta": dict(meta) if isinstance(meta, Mapping) else {},
            "timestamp_utc": time.time(), "prev_hash": prev_hash,
        }
        entry["record_hash"] = _compute_record_hash(entry)
        entry["hmac_sha256"] = _compute_entry_hmac(entry, key_bytes)
        _append_line_atomic(ledger_path, canonical_json_bytes(entry) + b"\n")
        return entry


def verify_command_ledger(
    repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Verifica fail-closed seq, prev_hash, record_hash e hmac_sha256 del command ledger."""
    resolved_repo = Path(repo_root).resolve()
    repo_h12 = repo_path_hash12(resolved_repo)
    try:
        ledger_path = resolve_command_ledger_path(resolved_repo)
    except OSError as exc:
        return {"valid": False, "entries_count": 0, "last_seq": 0, "last_hash": _GENESIS_HASH, "errors": [str(exc)], "ledger_path": ""}
    with FailClosedNamedMutex(_ledger_mutex_name(ledger_path), wait_ms=_LEDGER_MUTEX_WAIT_MS):
        if not ledger_path.exists():
            return {"valid": True, "entries_count": 0, "last_seq": 0, "last_hash": _GENESIS_HASH, "errors": [], "ledger_path": str(ledger_path)}
        try:
            key_bytes = _read_key_bytes(resolve_report_signing_hmac_key_path(key_path))
        except (OSError, ValueError) as exc:
            return {"valid": False, "entries_count": 0, "last_seq": 0, "last_hash": _GENESIS_HASH, "errors": [str(exc)], "ledger_path": str(ledger_path)}
        return _verify_entries_unlocked(ledger_path, repo_h12, key_bytes)


def read_ledger_tail(
    repo_root: Union[str, Path],
    tail_limit: int = 20,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Verifica e legge atomicamente le ultime N voci del command ledger sotto singolo Named Mutex."""
    if isinstance(tail_limit, bool) or not isinstance(tail_limit, int):
        raise ValueError(f"tail_limit non valido: {tail_limit!r}")
    eff_limit = min(200, max(1, int(tail_limit)))
    resolved_repo = Path(repo_root).resolve()
    repo_h12 = repo_path_hash12(resolved_repo)
    try:
        ledger_path = resolve_command_ledger_path(resolved_repo)
    except OSError as exc:
        return {"valid": False, "entries_count": 0, "last_seq": 0, "last_hash": _GENESIS_HASH, "errors": [str(exc)], "entries": [], "ledger_path": ""}
    with FailClosedNamedMutex(_ledger_mutex_name(ledger_path), wait_ms=_LEDGER_MUTEX_WAIT_MS):
        if not ledger_path.exists():
            return {"valid": True, "entries_count": 0, "last_seq": 0, "last_hash": _GENESIS_HASH, "errors": [], "entries": [], "ledger_path": str(ledger_path)}
        try:
            key_bytes = _read_key_bytes(resolve_report_signing_hmac_key_path(key_path))
        except (OSError, ValueError) as exc:
            return {"valid": False, "entries_count": 0, "last_seq": 0, "last_hash": _GENESIS_HASH, "errors": [str(exc)], "entries": [], "ledger_path": str(ledger_path)}
        state, tail = _scan_and_verify_ledger(ledger_path, repo_h12, key_bytes, tail_limit=eff_limit)
        return {**state, "entries": tail}
