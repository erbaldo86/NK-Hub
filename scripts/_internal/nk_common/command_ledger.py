# -*- coding: utf-8 -*-
"""Firma HMAC-SHA256 report, chain anchor e command ledger JSONL append-only (pure stdlib -S)."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import secrets
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from _internal.nk_common.io import (
    atomic_write_json,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    win_long_path,
)
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    repo_path_hash12,
    resolve_local_appdata_dir,
)

GLOBAL_WORKER_CAP: int = 12
_BUDGET_MUTEX_NAME = "Local\\NK_WorkerBudget"
_SLOT_TTL_SEC = 360.0

REPORT_SIGNING_DOMAINS = frozenset({"dast", "sast", "cov", "mut", "rsi", "gt14", "mcp", "cache", "blind_panel"})
_REPORT_HMAC_KEY_MUTEX = "Local\\NK_ReportSigningHmacKey"
_KEY_MUTEX_WAIT_MS = 5000
_MAX_REPORT_TTL_SEC = 1800.0
_MAX_REPORT_SKEW_SEC = 30.0

_GENESIS_HASH = "0" * 64
_LEDGER_DOMAIN_PREFIX = b"nk-cmd-ledger-v1:"
_LEDGER_MUTEX_WAIT_MS = 5000


def resolve_report_signing_hmac_key_path(
    key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve il percorso esterno della chiave HMAC per i report su NVMe locale."""
    from _internal.nk_common.governance_seal import resolve_temp_only_env_override

    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (env_p := resolve_temp_only_env_override("NK_REPORT_SIGNING_HMAC_KEY_PATH", repo_root=repo_root)) is not None:
        cand = env_p
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "report_signing_hmac.key"
    if is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise OSError(f"Reparse point vietato su chiave HMAC report: {cand}")
    return cand.resolve()


def _read_report_key_bytes(resolved: Path, *, label: str = "report") -> bytes:
    if is_reparse_entry(resolved) or not resolved.is_file():
        raise ValueError(f"Chiave HMAC {label} assente o non valida: {resolved}")
    if not (raw := resolved.read_bytes().strip()):
        raise ValueError(f"Chiave HMAC {label} vuota: {resolved}")
    return raw


def _read_key_bytes(resolved: Path) -> bytes:
    return _read_report_key_bytes(resolved, label="ledger")


def _create_report_key_exclusive(resolved: Path) -> None:
    win_long_path(resolved.parent).mkdir(parents=True, exist_ok=True)
    if is_reparse_entry(resolved.parent) or is_reparse_entry(resolved):
        raise OSError(f"Reparse point vietato su directory chiave report: {resolved.parent}")
    try:
        fd = os.open(
            str(win_long_path(resolved)),
            os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
            0o600,
        )
    except FileExistsError:
        _read_report_key_bytes(resolved)
        return
    try:
        payload = secrets.token_hex(32).encode("ascii")
        view, written = memoryview(payload), 0
        while written < len(view):
            if (n_written := os.write(fd, view[written:])) <= 0:
                raise OSError("Short write su chiave HMAC report")
            written += n_written
        os.fsync(fd)
    finally:
        os.close(fd)


def ensure_report_signing_hmac_key(
    key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Crea la chiave HMAC esterna per report sotto Named Mutex e O_EXCL."""
    resolved = resolve_report_signing_hmac_key_path(key_path, repo_root=repo_root)
    with FailClosedNamedMutex(_REPORT_HMAC_KEY_MUTEX, wait_ms=_KEY_MUTEX_WAIT_MS):
        _read_report_key_bytes(resolved) if resolved.exists() else _create_report_key_exclusive(resolved)
        return resolved


def _normalize_signing_domain(domain: str) -> str:
    clean = str(domain or "").strip().lower()
    if clean not in REPORT_SIGNING_DOMAINS:
        raise ValueError(f"Dominio firma report non supportato: {domain!r}")
    return clean


def _normalize_staging_sha(staging_manifest_sha256: str) -> str:
    clean = str(staging_manifest_sha256 or "").strip().lower()
    if clean and not is_valid_sha256_hex(clean):
        raise ValueError(f"staging_manifest_sha256 non valido per firma report: {staging_manifest_sha256!r}")
    return clean


def _parse_pos_finite(val: Any) -> Optional[float]:
    if isinstance(val, bool) or val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) and num > 0.0 else None


def _build_domain_message(
    domain: str, body: Mapping[str, Any], repo_h12: str, staging_sha: str, issued_at: float,
) -> bytes:
    canonical_envelope = {
        "version": "v1", "domain": domain, "repo_hash12": repo_h12,
        "staging_manifest_sha256": staging_sha, "issued_at": issued_at,
        "payload": {k: v for k, v in body.items() if k != "report_signature"},
    }
    return f"nk-report-v1:{domain}:".encode("ascii") + canonical_json_bytes(canonical_envelope)


def sign_report_payload(
    domain: str, payload: Mapping[str, Any], repo_root: Union[str, Path], staging_manifest_sha256: str = "",
    *, issued_at: Optional[float] = None, key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Restituisce una copia del report arricchita con report_signature HMAC domain-separated."""
    clean_domain = _normalize_signing_domain(domain)
    clean_stg = _normalize_staging_sha(staging_manifest_sha256)
    eff_issued = time.time() if issued_at is None else _parse_pos_finite(issued_at)
    if eff_issued is None:
        raise ValueError(f"issued_at non valido per firma report: {issued_at!r}")
    repo_h12 = repo_path_hash12(Path(repo_root).resolve())
    key_bytes = _read_report_key_bytes(ensure_report_signing_hmac_key(key_path, repo_root=repo_root))
    msg = _build_domain_message(clean_domain, payload, repo_h12, clean_stg, eff_issued)
    sig_hex = hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()
    out = {k: v for k, v in payload.items() if k != "report_signature"}
    out["report_signature"] = {
        "version": "v1", "domain": clean_domain, "repo_hash12": repo_h12,
        "staging_manifest_sha256": clean_stg, "issued_at": eff_issued, "hmac_sha256": sig_hex,
    }
    return out


def _verify_report_binding(
    sig_meta: Dict[str, Any], clean_domain: str, exp_h12: str, expected_staging_sha: Optional[str],
) -> Tuple[str, Optional[str]]:
    if sig_meta.get("version") != "v1":
        return "", "invalid_signature_version"
    if str(sig_meta.get("domain") or "").strip().lower() != clean_domain:
        return "", "domain_mismatch"
    if str(sig_meta.get("repo_hash12") or "").strip().lower() != exp_h12:
        return "", "repo_hash12_mismatch"
    sig_stg = str(sig_meta.get("staging_manifest_sha256") or "").strip().lower()
    if sig_stg and not is_valid_sha256_hex(sig_stg):
        return "", "invalid_staging_manifest_sha256"
    if expected_staging_sha is not None and not hmac.compare_digest(sig_stg, str(expected_staging_sha).strip().lower()):
        return "", "staging_manifest_mismatch"
    return sig_stg, None


def _verify_report_freshness(
    sig_meta: Mapping[str, Any], max_age_sec: float, now_ts: Optional[float]
) -> Tuple[float, Optional[str]]:
    issued_val = _parse_pos_finite(sig_meta.get("issued_at"))
    if issued_val is None:
        return 0.0, "invalid_issued_at"
    eff_now = time.time() if now_ts is None else _parse_pos_finite(now_ts)
    if eff_now is None:
        return 0.0, "invalid_now_ts"
    eff_max_age = _parse_pos_finite(max_age_sec)
    if eff_max_age is None:
        return 0.0, "invalid_max_age"
    if issued_val > eff_now + _MAX_REPORT_SKEW_SEC:
        return 0.0, "future_issued_at"
    return (0.0, "expired_report") if (eff_now - issued_val) > eff_max_age else (issued_val, None)


def verify_report_payload(
    domain: str, report: Mapping[str, Any], repo_root: Union[str, Path], expected_staging_manifest_sha256: Optional[str] = None,
    *, max_age_sec: float = _MAX_REPORT_TTL_SEC, now_ts: Optional[float] = None, key_path: Optional[Union[str, Path]] = None,
) -> Tuple[bool, str]:
    """Verifica firma HMAC, dominio, repo_hash12, manifest e freschezza in fail-closed."""
    try:
        clean_domain = _normalize_signing_domain(domain)
    except ValueError:
        return False, "invalid_domain"
    sig_meta = report.get("report_signature") if isinstance(report, Mapping) else None
    if not isinstance(sig_meta, dict):
        return False, "missing_report_signature"
    exp_h12 = repo_path_hash12(Path(repo_root).resolve())
    sig_stg, bind_err = _verify_report_binding(sig_meta, clean_domain, exp_h12, expected_staging_manifest_sha256)
    if bind_err is not None:
        return False, bind_err
    issued_val, fresh_err = _verify_report_freshness(sig_meta, max_age_sec, now_ts)
    if fresh_err is not None:
        return False, fresh_err
    sig_hex = sig_meta.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex):
        return False, "invalid_hmac_format"
    try:
        key_bytes = _read_report_key_bytes(resolve_report_signing_hmac_key_path(key_path, repo_root=repo_root))
        expected_msg = _build_domain_message(clean_domain, report, exp_h12, sig_stg, issued_val)
    except (OSError, ValueError):
        return False, "missing_hmac_key"
    expected_sig = hmac.new(key_bytes, expected_msg, hashlib.sha256).hexdigest()
    return (True, "ok") if hmac.compare_digest(expected_sig, str(sig_hex).lower()) else (False, "hmac_mismatch")


def sha256_lf_file(fp: Path) -> str:
    """Calcola SHA-256 normalizzando CRLF in LF."""
    return hashlib.sha256(fp.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def hash_tree_manifest(base_dir: Path, root: Path, suffixes: Tuple[str, ...]) -> str:
    """Calcola SHA-256 deterministico della mappa path->sha256 LF dei file sotto base_dir."""
    entries: Dict[str, str] = {}
    if base_dir.is_dir():
        for fp in sorted(base_dir.rglob("*")):
            if fp.is_file() and fp.suffix.lower() in suffixes and "__pycache__" not in fp.parts and ".pytest_cache" not in fp.parts:
                entries[fp.relative_to(root).as_posix()] = sha256_lf_file(fp)
    return hashlib.sha256(json.dumps(entries, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()


def read_last_nonempty_line(fp: Path, chunk_size: int = 4096) -> str:
    """Legge da EOF l'ultima riga non vuota a chunk (>4KB safe)."""
    if not fp.is_file():
        return ""
    try:
        with open(win_long_path(fp), "rb") as tf:
            tf.seek(0, os.SEEK_END)
            if (pos := tf.tell()) <= 0:
                return ""
            tail = b""
            while pos > 0:
                read_sz = min(chunk_size, pos)
                pos -= read_sz
                tf.seek(pos, os.SEEK_SET)
                tail = tf.read(read_sz) + tail
                if not (stripped := tail.rstrip(b"\r\n \t")):
                    tail = b""
                    continue
                if (nl_idx := stripped.rfind(b"\n")) >= 0:
                    return stripped[nl_idx + 1 :].decode("utf-8", errors="replace").strip()
            stripped = tail.rstrip(b"\r\n \t")
            return stripped.decode("utf-8", errors="replace").strip() if stripped else ""
    except OSError:
        return ""


def compute_live_chain_anchor_parts(root: Path) -> Tuple[Path, str, str, str, str, str]:
    """Calcola (oracle_lock_file, oracle_sha, tests_sha, scripts_sha, agents_sha, chain_anchor)."""
    res_root = Path(root).resolve()
    oracle_p = res_root / "nk_tracking" / "oracle_lock.json"
    if not oracle_p.is_file() and (res_root / "oracle_lock.json").is_file():
        oracle_p = res_root / "oracle_lock.json"
    oracle_sha = sha256_lf_file(oracle_p) if oracle_p.is_file() else hashlib.sha256(b"").hexdigest()
    tests_sha = hash_tree_manifest(res_root / "tests", res_root, (".py", ".json"))
    scripts_sha = hash_tree_manifest(res_root / "scripts", res_root, (".py",))
    agents_sha = hash_tree_manifest(res_root / ".agents", res_root, (".py", ".md", ".json"))
    last_tel = read_last_nonempty_line(res_root / "nk_tracking" / "rsi_telemetry.jsonl")
    chain_anchor = hashlib.sha256(f"{oracle_sha}|{tests_sha}|{scripts_sha}|{agents_sha}|{last_tel}".encode("utf-8")).hexdigest()
    return oracle_p, oracle_sha, tests_sha, scripts_sha, agents_sha, chain_anchor


def compute_live_chain_anchor_sha256(root: Path) -> str:
    """Calcola chain_anchor_sha256 condiviso tra nk_hook_gate e win32_2pc_engine."""
    return compute_live_chain_anchor_parts(root)[-1]


def _ledger_mutex_name(ledger_path: Path) -> str:
    return f"Local\\NK_CommandLedger_{repo_path_hash12(ledger_path)}"


def resolve_command_ledger_path(repo_root: Union[str, Path]) -> Path:
    """Risolve il percorso NVMe locale del ledger comandi verificando reparse point."""
    from _internal.nk_common.governance_seal import resolve_temp_only_env_override

    if (env_p := resolve_temp_only_env_override("NK_COMMAND_LEDGER_PATH", repo_root=repo_root)) is not None:
        cand = env_p
    else:
        repo_h12 = repo_path_hash12(Path(repo_root).resolve())
        cand = resolve_local_appdata_dir() / "nk_hub" / "ledgers" / repo_h12 / "command_ledger.jsonl"
    for p in (cand.parent.parent, cand.parent, cand):
        if is_reparse_entry(p):
            raise OSError(f"Reparse point vietato su command ledger: {p}")
    return cand.resolve()


def _compute_record_hash(entry: Mapping[str, Any]) -> str:
    body = {k: v for k, v in entry.items() if k not in ("record_hash", "hmac_sha256")}
    return hashlib.sha256(canonical_json_bytes(body)).hexdigest()


def _compute_entry_hmac(entry: Mapping[str, Any], key_bytes: bytes) -> str:
    body = {k: v for k, v in entry.items() if k != "hmac_sha256"}
    return hmac.new(key_bytes, _LEDGER_DOMAIN_PREFIX + canonical_json_bytes(body), hashlib.sha256).hexdigest()


def _validate_entry_ids_and_ec(item: Dict[str, Any], idx: int, repo_h12: str) -> Optional[str]:
    seq_val = item.get("seq")
    if isinstance(seq_val, bool) or not isinstance(seq_val, int) or seq_val != idx or item.get("repo_hash12") != repo_h12:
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
    errors, parsed_items, expected_prev, count = [], [], _GENESIS_HASH, 0
    try:
        if is_reparse_entry(ledger_path):
            raise OSError(f"Reparse point vietato su command ledger: {ledger_path}")
        for line in win_long_path(ledger_path).read_text(encoding="utf-8-sig").splitlines():
            if not (stripped := line.strip()):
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
    state = {"valid": len(errors) == 0, "entries_count": count, "last_seq": count, "last_hash": expected_prev, "errors": errors, "ledger_path": str(ledger_path)}
    return state, (parsed_items[-tail_limit:] if (tail_limit > 0 and not errors) else [])


def _verify_entries_unlocked(ledger_path: Path, repo_h12: str, key_bytes: bytes) -> Dict[str, Any]:
    return _scan_and_verify_ledger(ledger_path, repo_h12, key_bytes)[0]


def _append_line_atomic(ledger_path: Path, line_bytes: bytes) -> None:
    win_long_path(ledger_path.parent).mkdir(parents=True, exist_ok=True)
    if is_reparse_entry(ledger_path.parent) or is_reparse_entry(ledger_path):
        raise OSError(f"Reparse point vietato prima di append su ledger: {ledger_path}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    fd = os.open(str(win_long_path(ledger_path)), flags, 0o600)
    try:
        written = 0
        while written < len(line_bytes):
            if (n_w := os.write(fd, line_bytes[written:])) <= 0:
                raise OSError("Short write su command ledger")
            written += n_w
        os.fsync(fd)
    finally:
        os.close(fd)


def _validate_append_inputs(conv_id: str, tool_name: str, exit_code: int, staging_manifest_sha256: str) -> Tuple[str, str, str]:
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
    key_bytes = _read_key_bytes(ensure_report_signing_hmac_key(key_path, repo_root=resolved_repo))
    with FailClosedNamedMutex(_ledger_mutex_name(ledger_path), wait_ms=_LEDGER_MUTEX_WAIT_MS):
        seq, prev_hash = _next_ledger_seq_and_hash(ledger_path, repo_h12, key_bytes)
        entry: Dict[str, Any] = {
            "version": "v1", "seq": seq, "repo_hash12": repo_h12, "conv_id": clean_cid,
            "tool_name": clean_tool, "lane_id": str(lane_id or "").strip(),
            "exit_code": int(exit_code), "staging_manifest_sha256": clean_stg,
            "status": str(status or "OK").strip(), "meta": dict(meta) if isinstance(meta, Mapping) else {},
            "timestamp_utc": time.time(), "prev_hash": prev_hash,
        }
        entry["record_hash"] = _compute_record_hash(entry)
        entry["hmac_sha256"] = _compute_entry_hmac(entry, key_bytes)
        _append_line_atomic(ledger_path, canonical_json_bytes(entry) + b"\n")
        return entry


def verify_command_ledger(repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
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
            key_bytes = _read_key_bytes(resolve_report_signing_hmac_key_path(key_path, repo_root=resolved_repo))
        except (OSError, ValueError) as exc:
            return {"valid": False, "entries_count": 0, "last_seq": 0, "last_hash": _GENESIS_HASH, "errors": [str(exc)], "ledger_path": str(ledger_path)}
        return _verify_entries_unlocked(ledger_path, repo_h12, key_bytes)


def read_ledger_tail(
    repo_root: Union[str, Path], tail_limit: int = 20, key_path: Optional[Union[str, Path]] = None,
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
            key_bytes = _read_key_bytes(resolve_report_signing_hmac_key_path(key_path, repo_root=resolved_repo))
        except (OSError, ValueError) as exc:
            return {"valid": False, "entries_count": 0, "last_seq": 0, "last_hash": _GENESIS_HASH, "errors": [str(exc)], "entries": [], "ledger_path": str(ledger_path)}
        state, tail = _scan_and_verify_ledger(ledger_path, repo_h12, key_bytes, tail_limit=eff_limit)
        return {**state, "entries": tail}


def _resolve_budget_path(budget_path: Optional[Union[Path, str]] = None) -> Path:
    cand = Path(budget_path) if budget_path is not None else (resolve_local_appdata_dir() / "nk_hub" / "worker_budget.json")
    if is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise OSError(f"Reparse point vietato su worker_budget: {cand}")
    return cand.resolve()


def _resolve_global_cap() -> int:
    if raw := os.environ.get("NK_GLOBAL_WORKER_CAP", "").strip():
        try:
            return max(2, min(GLOBAL_WORKER_CAP, int(raw)))
        except ValueError:
            pass
    return GLOBAL_WORKER_CAP


def compute_fair_worker_budget(requested: int, active_slots: int, cap: int = GLOBAL_WORKER_CAP) -> int:
    """Calcola la quota equa di worker in [1..cap] dato il numero di esecutori attivi."""
    eff_cap, req = max(2, int(cap)), max(1, int(requested))
    if req == 1:
        return 1
    return min(req, eff_cap, max(1, eff_cap // max(1, int(active_slots))))


def _load_slots(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {"version": 1, "slots": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and isinstance(data.get("slots"), dict):
            return data
    except (OSError, ValueError, UnicodeDecodeError):
        pass
    return {"version": 1, "slots": {}}


def _prune_dead_slots(slots: Dict[str, Any], now_ts: float) -> None:
    from _internal.nk_common.lane_leases import is_pid_lease_alive

    for sid in list(slots.keys()):
        rec = slots.get(sid)
        if not isinstance(rec, dict):
            slots.pop(sid, None)
            continue
        ts, pid = float(rec.get("updated_at", 0.0) or 0.0), int(rec.get("pid", 0) or 0)
        if (now_ts - ts) > _SLOT_TTL_SEC or not is_pid_lease_alive(pid, rec.get("process_create_time_epoch")):
            slots.pop(sid, None)


def _write_budget_or_raise(path: Path, data: Dict[str, Any], label: str) -> None:
    ok, err = atomic_write_json(path, data, indent=2, ensure_parent=True, fsync_data=False, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(err or f"Impossibile {label} worker_budget in {path}")


class WorkerBudgetSlot:
    """Context manager che coordina la concorrenza tra piu run pytest su NVMe."""

    def __init__(self, requested: int, *, budget_path: Optional[Union[Path, str]] = None) -> None:
        self.requested = max(1, int(requested))
        self.budget_path = _resolve_budget_path(budget_path)
        self._mutex_name = f"Local\\NK_WorkerBudget_{repo_path_hash12(self.budget_path)}" if budget_path is not None else _BUDGET_MUTEX_NAME
        self.slot_id = f"wb_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        self.workers: int = self.requested
        self._entered = False

    def __enter__(self) -> "WorkerBudgetSlot":
        from _internal.nk_common.lane_leases import get_process_create_time_epoch

        now_ts, cap = time.time(), _resolve_global_cap()
        if self.requested == 1:
            self.workers, self._entered = 1, True
            return self
        with FailClosedNamedMutex(self._mutex_name, wait_ms=2000):
            data = _load_slots(self.budget_path)
            _prune_dead_slots(data["slots"], now_ts)
            pid = os.getpid()
            data["slots"][self.slot_id] = {"pid": pid, "process_create_time_epoch": get_process_create_time_epoch(pid), "requested": self.requested, "updated_at": now_ts}
            self.workers = compute_fair_worker_budget(self.requested, len(data["slots"]), cap=cap)
            _write_budget_or_raise(self.budget_path, data, "salvare")
        self._entered = True
        return self

    def _release_slot_locked(self) -> None:
        with FailClosedNamedMutex(self._mutex_name, wait_ms=2000):
            data = _load_slots(self.budget_path)
            if self.slot_id in data["slots"]:
                data["slots"].pop(self.slot_id, None)
                _write_budget_or_raise(self.budget_path, data, "aggiornare")

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if not self._entered or self.requested == 1:
            self._entered = False
            return
        try:
            self._release_slot_locked()
        except (OSError, TimeoutError):
            return None
        finally:
            self._entered = False
