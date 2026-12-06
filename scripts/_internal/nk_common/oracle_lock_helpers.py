# -*- coding: utf-8 -*-
"""Helper di hashing LF-normalizzato, cache SHA-256, scansione directory e HMAC governance."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import threading
from typing import Any, Dict, Optional, Tuple, Union

from _internal.nk_common.constants import NK_LOCK_FILENAMES
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, resolve_local_appdata_dir
from _internal.nk_common.report_signing import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.staging_manifest import canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex

_SCAN_IGNORED_PARTS = frozenset({"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"})
_SCAN_IGNORED_SUFFIXES = frozenset({".zip", ".tmp", ".bak"})
_SCAN_IGNORED_NAMES = frozenset({
    *NK_LOCK_FILENAMES, ".bootstrap_fast_cache.json", ".fast_stat_cache.json",
    ".session_state.json", "session_anchor.jsonl",
})
_LF_SHA256_CACHE: Dict[Tuple[str, int, int], str] = {}
_LF_SHA256_CACHE_LOCK = threading.Lock()
_LF_SHA256_CACHE_MAX = 4096
_GOV_LOCK_HMAC_DOMAIN = b"nk-governance-lock-v1:"
_GOV_LOCK_KEY_MUTEX = "Local\\NK_GovernanceHmacKey"


def clear_lf_sha256_cache() -> None:
    """Svuota la cache memoizzata (path, mtime_ns, size) -> lf_sha256."""
    with _LF_SHA256_CACHE_LOCK:
        _LF_SHA256_CACHE.clear()


def _lookup_lf_cache(p_obj: Path) -> Tuple[Optional[Tuple[str, int, int]], Optional[str]]:
    try:
        st = p_obj.stat()
        key = (os.path.normcase(os.path.abspath(str(p_obj))), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None, None
    with _LF_SHA256_CACHE_LOCK:
        return key, _LF_SHA256_CACHE.get(key)


def _store_lf_cache(cache_key: Optional[Tuple[str, int, int]], digest: str) -> None:
    if cache_key is None:
        return
    with _LF_SHA256_CACHE_LOCK:
        if len(_LF_SHA256_CACHE) >= _LF_SHA256_CACHE_MAX:
            _LF_SHA256_CACHE.clear()
        _LF_SHA256_CACHE[cache_key] = digest


def compute_lf_sha256_bytes(raw_bytes: bytes) -> str:
    """Calcola lo SHA-256 da payload in memoria normalizzando CRLF in LF."""
    return hashlib.sha256(bytes(raw_bytes).replace(b"\r\n", b"\n")).hexdigest()


def compute_lf_sha256(file_path: Union[str, Path]) -> str:
    """Calcola lo SHA-256 del file normalizzando CRLF in LF con cache memoizzata su (path, mtime_ns, size)."""
    p_obj = Path(file_path)
    cache_key, cached = _lookup_lf_cache(p_obj)
    if cached is not None:
        return cached
    digest = compute_lf_sha256_bytes(p_obj.read_bytes())
    _store_lf_cache(cache_key, digest)
    return digest


def sha256_eol_matches(file_path: Union[str, Path], expected_sha: str) -> bool:
    """Verifica la corrispondenza SHA-256 tollerando differenze CRLF e LF."""
    if not is_valid_sha256_hex(expected_sha):
        return False
    exp_low, p_obj = expected_sha.lower(), Path(file_path)
    if is_reparse_entry(p_obj) or not p_obj.is_file():
        return False
    try:
        if compute_lf_sha256(p_obj) == exp_low:
            return True
        lf_bytes = p_obj.read_bytes().replace(b"\r\n", b"\n")
        return hashlib.sha256(lf_bytes.replace(b"\n", b"\r\n")).hexdigest() == exp_low
    except OSError:
        return False


def _assert_non_reparse_dir(target_dir: Path) -> Path:
    raw_target = Path(target_dir)
    if is_reparse_entry(raw_target):
        raise ValueError(f"Reparse point vietato su directory oracle_lock: {raw_target}")
    resolved_dir = raw_target.resolve()
    if is_reparse_entry(resolved_dir):
        raise ValueError(f"Reparse point vietato su directory oracle_lock: {resolved_dir}")
    return resolved_dir


def has_oracle_sibling_scope(ws_root: Union[str, Path]) -> bool:
    """True solo per workspace dotati di directory scripts/ non-reparse (es. NK_Hub)."""
    scripts_dir = Path(ws_root) / "scripts"
    return not is_reparse_entry(scripts_dir) and scripts_dir.is_dir()


def scan_directory_lf_hashes(target_dir: Path) -> Dict[str, str]:
    """Scansiona deterministicamente una directory rifiutando symlink/reparse point."""
    resolved_dir = _assert_non_reparse_dir(target_dir)
    if not resolved_dir.is_dir():
        return {}
    hashes: Dict[str, str] = {}
    for item in sorted(resolved_dir.rglob("*")):
        rel_obj = item.relative_to(resolved_dir)
        if any(part in _SCAN_IGNORED_PARTS for part in rel_obj.parts):
            continue
        if is_reparse_entry(item):
            raise ValueError(f"Symlink o reparse point vietato in oracle_lock scan: {rel_obj.as_posix()}")
        if not item.is_file() or item.name in _SCAN_IGNORED_NAMES or item.suffix.lower() in _SCAN_IGNORED_SUFFIXES:
            continue
        hashes[rel_obj.as_posix()] = compute_lf_sha256(item)
    return hashes


def compute_combined_sha256(files_map: Dict[str, str]) -> str:
    """Calcola l'impronta combinata deterministica della mappa file."""
    return hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()


def resolve_governance_lock_hmac_key_path(key_path: Optional[Union[str, Path]] = None) -> Path:
    """Risolve la chiave HMAC EX-06 per governance_lock.json senza importare win32_2pc_engine."""
    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (env_path := os.environ.get("NK_GOVERNANCE_HMAC_KEY_PATH", "").strip()):
        cand = Path(env_path).expanduser()
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "governance_hmac.key"
    if cand.is_symlink() or is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise OSError(f"Reparse point vietato su chiave HMAC governance: {cand}")
    return cand.resolve()


def ensure_governance_lock_hmac_key(key_path: Optional[Union[str, Path]] = None) -> Path:
    """Crea o verifica la chiave HMAC EX-06 per governance_lock.json sotto Named Mutex."""
    resolved = resolve_governance_lock_hmac_key_path(key_path)
    with FailClosedNamedMutex(_GOV_LOCK_KEY_MUTEX, wait_ms=5000):
        _read_report_key_bytes(resolved) if resolved.exists() else _create_report_key_exclusive(resolved)
        return resolved


def compute_governance_lock_hmac(payload: Dict[str, Any], key_bytes: bytes) -> str:
    """Calcola hmac_sha256 canonico di governance_lock.json escludendo hmac_sha256."""
    unsigned = {k: v for k, v in payload.items() if k != "hmac_sha256"}
    return hmac.new(key_bytes, _GOV_LOCK_HMAC_DOMAIN + canonical_json_bytes(unsigned), hashlib.sha256).hexdigest()


def _is_strict_hmac_required(
    data: Dict[str, Any], key_path: Optional[Union[str, Path]], require_hmac: bool,
) -> bool:
    return bool(require_hmac) or (key_path is not None) or bool(data.get("hmac_required") or data.get("require_hmac"))


def verify_governance_lock_hmac(
    data: Dict[str, Any], key_path: Optional[Union[str, Path]] = None,
    *, require_hmac: bool = False,
) -> Tuple[bool, str]:
    """Verifica hmac_sha256 su lock JSON; fail-closed su firma assente se richiesta o key_path esplicito."""
    if "hmac_sha256" not in data:
        return (False, "missing_hmac") if _is_strict_hmac_required(data, key_path, require_hmac) else (True, "absent")
    sig = data.get("hmac_sha256")
    if not is_valid_sha256_hex(sig):
        return False, "invalid_hmac_format"
    try:
        key_bytes = _read_report_key_bytes(resolve_governance_lock_hmac_key_path(key_path))
    except (OSError, ValueError):
        return False, "missing_hmac_key"
    expected = compute_governance_lock_hmac(data, key_bytes)
    return (True, "ok") if hmac.compare_digest(expected, str(sig).lower()) else (False, "hmac_mismatch")
