# -*- coding: utf-8 -*-
"""Helper stdlib per snapshot, lock fail-closed SHA-256 e coda autonoma HMAC-SHA256."""

from __future__ import annotations

import hashlib, hmac, json, math, os, re, sys, threading, time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common import NK_LOCK_FILENAMES
from _internal.nk_common.command_ledger import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.io import (
    atomic_write_json, atomic_write_text, canonical_json_bytes, is_reparse_entry,
    is_valid_sha256_hex, no_dup_pairs_hook, win_long_path,
)
from _internal.nk_common.nvme_storage_guards import (  # noqa: F401
    FailClosedNamedMutex, create_or_open_named_mutex, get_named_mutex_name,
    release_win32_mutex, repo_path_hash12, resolve_local_appdata_dir,
)

_SCAN_IGNORED_PARTS = frozenset({"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"})
_SCAN_IGNORED_SUFFIXES = frozenset({".zip", ".tmp", ".bak"})
_SCAN_IGNORED_NAMES = frozenset({*NK_LOCK_FILENAMES, ".bootstrap_fast_cache.json", ".fast_stat_cache.json", ".session_state.json", "session_anchor.jsonl", "DECISIONS.md"})
_LF_SHA256_CACHE: Dict[Tuple[str, int, int], str] = {}
_LF_SHA256_CACHE_LOCK = threading.Lock()
_LF_SHA256_CACHE_MAX = 4096
_GOV_LOCK_HMAC_DOMAIN = b"nk-governance-lock-v1:"
_GOV_LOCK_KEY_MUTEX = "Local\\NK_GovernanceHmacKey"

_QUEUE_DOMAIN = b"nk-queue-v1:"
_KEY_MUTEX, _WAIT_MS, _MAX_PROMO = "Local\\NK_SessionGrantHmacKey", 5000, 100
_STATUSES = frozenset(("IDLE", "RUNNING", "PAUSED_TIER_C", "PAUSED_COMPACT", "COMPLETED", "FAILED", "REVOKED"))
_TERMINAL_STATUSES = frozenset(("COMPLETED", "FAILED", "REVOKED"))
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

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

def _is_strict_hmac_required(data: Dict[str, Any], key_path: Optional[Union[str, Path]], require_hmac: bool) -> bool:
    return bool(require_hmac) or (key_path is not None) or bool(data.get("hmac_required") or data.get("require_hmac"))

def verify_governance_lock_hmac(data: Dict[str, Any], key_path: Optional[Union[str, Path]] = None, *, require_hmac: bool = False) -> Tuple[bool, str]:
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
    return (True, "ok") if hmac.compare_digest(compute_governance_lock_hmac(data, key_bytes), str(sig).lower()) else (False, "hmac_mismatch")

def _lock_mutex(target_root: Path) -> FailClosedNamedMutex:
    return FailClosedNamedMutex(get_named_mutex_name(target_root.resolve(), "Local\\NK_OracleLock", chars=12), wait_ms=5000)

def _acquire_lock_mutex_state(target_root: Path) -> Tuple[Optional[int], bool, Optional[str]]:
    """Acquisisce il Named Mutex Win32 per oracle_lock.json (compatibilita nk_transcript_tools)."""
    if sys.platform != "win32":
        return None, True, None
    handle, acquired, err = create_or_open_named_mutex(get_named_mutex_name(target_root.resolve(), "Local\\NK_OracleLock", chars=12), wait_ms=5000)
    return handle, bool(acquired), err

def _collect_sibling_hashes(resolved_target: Path, saved_files: Dict[str, Any], live_map: Dict[str, str]) -> List[str]:
    escape_errors: List[str] = []
    bound_root = resolved_target.parent.resolve()
    for raw_rel in saved_files:
        rel_str = str(raw_rel).replace("\\", "/")
        if not rel_str.startswith("../"):
            continue
        ext_raw = resolved_target / rel_str
        if is_reparse_entry(ext_raw):
            escape_errors.append(f"reparse:{rel_str}")
            continue
        ext_cand = ext_raw.resolve()
        if ext_cand != bound_root and bound_root not in ext_cand.parents:
            escape_errors.append(f"escaped:{rel_str}")
            continue
        if ext_cand.is_file():
            live_map[str(raw_rel)] = compute_lf_sha256(ext_cand)
    return escape_errors

def _collect_live_hash_map(resolved_target: Path, saved_files: Dict[str, Any], current_map: Optional[Dict[str, str]]) -> Tuple[Dict[str, str], List[str]]:
    """Costruisce la mappa live corrente rilevando file aggiunti, reparse e sibling ../."""
    if current_map is not None:
        return dict(current_map), []
    if is_reparse_entry(resolved_target):
        return {}, [f"reparse:{resolved_target.name}"]
    if resolved_target.is_file():
        return {resolved_target.name: compute_lf_sha256(resolved_target)}, []
    try:
        live_map = scan_directory_lf_hashes(resolved_target)
    except ValueError as exc:
        return {}, [str(exc)]
    return live_map, _collect_sibling_hashes(resolved_target, saved_files, live_map)

def _resolve_safe_entry_path(resolved_target: Path, parent_bound: Path, rel: Any) -> Tuple[Optional[Path], Optional[str]]:
    if resolved_target.is_file():
        return resolved_target, None
    rel_str = str(rel).replace("\\", "/")
    cand_raw = resolved_target / rel_str
    cand_path = cand_raw.resolve()
    bound = parent_bound if rel_str.startswith("../") else resolved_target
    if cand_path != bound and bound not in cand_path.parents:
        return None, f"escaped:{rel}"
    if is_reparse_entry(cand_raw) or is_reparse_entry(cand_path):
        return None, f"reparse:{rel}"
    return cand_path, None

def _check_saved_oracle_entry(rel: Any, old_sha: Any, resolved_target: Path, parent_bound: Path, live_map: Dict[str, str], effective_map: Dict[str, str], mismatches: List[str]) -> None:
    if not is_valid_sha256_hex(old_sha):
        mismatches.append(f"invalid_digest:{rel}")
        return
    cand_path, err_tag = _resolve_safe_entry_path(resolved_target, parent_bound, rel)
    if err_tag is not None or cand_path is None:
        mismatches.append(err_tag or f"escaped:{rel}")
        return
    cur_sha = live_map.get(rel)
    if cur_sha is None:
        mismatches.append(f"deleted:{rel}")
    elif cur_sha.lower() != str(old_sha).lower():
        if sha256_eol_matches(cand_path, str(old_sha)):
            effective_map[rel] = str(old_sha)
        else:
            mismatches.append(f"modified:{rel}")

def _validate_oracle_entries_and_combined(resolved_target: Path, saved: Dict[str, Any], saved_files: Dict[str, Any], live_map: Dict[str, str], mismatches: List[str]) -> bool:
    """Confronta digest per ogni voce salvata, aggiunte inattese e combined_sha256."""
    effective_map, saved_combined = dict(live_map), saved.get("combined_sha256")
    if not is_valid_sha256_hex(saved_combined):
        mismatches.append("invalid_combined_sha256")
    parent_bound = resolved_target.parent.resolve()
    for rel, old_sha in saved_files.items():
        _check_saved_oracle_entry(rel, old_sha, resolved_target, parent_bound, live_map, effective_map, mismatches)
    for rel in live_map:
        if rel not in saved_files:
            mismatches.append(f"added:{rel}")
    return isinstance(saved_combined, str) and compute_combined_sha256(effective_map) != saved_combined.lower()

def _check_gov_lock_hmac_mismatch(lock_path: Path, saved: Dict[str, Any], mismatches: List[str], *, require_hmac: bool = False) -> None:
    strict_req = _is_strict_hmac_required(saved, None, require_hmac)
    if not (lock_path.name.lower() == "governance_lock.json" or strict_req or "hmac_sha256" in saved):
        return
    hmac_ok, hmac_reason = verify_governance_lock_hmac(saved, require_hmac=strict_req)
    if not hmac_ok:
        mismatches.append(f"governance_lock_hmac:{hmac_reason}")

def _verify_oracle_lock_unlocked(lock_path: Path, resolved_target: Path, current_map: Optional[Dict[str, str]], *, require_hmac: bool = False) -> Dict[str, Any]:
    """Legge e verifica oracle_lock.json assumendo mutex Local\\NK_OracleLock gia' acquisito."""
    if is_reparse_entry(lock_path) or not lock_path.is_file():
        return {"status": "FAIL: oracle_lock missing", "passed": False, "mismatches": ["Lock file not found"]}
    try:
        saved = json.loads(lock_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {"status": "FAIL: oracle_lock corrupt", "passed": False, "mismatches": [f"Corrupt lock file: {exc}"]}
    if not isinstance(saved, dict) or not isinstance(saved.get("files"), dict):
        return {"status": "FAIL: oracle_lock invalid", "passed": False, "mismatches": ["Invalid lock schema"]}
    saved_files: Dict[str, Any] = saved["files"]
    if not saved_files:
        return {"status": "FAIL: oracle_lock empty", "passed": False, "mismatches": ["Empty oracle_lock files map"]}
    live_map, mismatches = _collect_live_hash_map(resolved_target, saved_files, current_map)
    combined_mismatch = _validate_oracle_entries_and_combined(resolved_target, saved, saved_files, live_map, mismatches)
    _check_gov_lock_hmac_mismatch(lock_path, saved, mismatches, require_hmac=require_hmac)
    if mismatches or combined_mismatch:
        return {"status": "FAIL: oracle_lock mismatch", "passed": False, "mismatches": mismatches or ["combined_sha256_mismatch"]}
    return {"status": "VERIFIED", "passed": True, "files_count": len(live_map), "mismatches": []}

def _run_under_oracle_mutex(resolved_target: Path, action_fn: Callable[[], Dict[str, Any]], *, verify_mode: bool) -> Dict[str, Any]:
    try:
        with _lock_mutex(resolved_target):
            return action_fn()
    except (TimeoutError, OSError) as exc:
        if verify_mode:
            return {"status": "FAIL: oracle_lock mutex", "passed": False, "mismatches": [f"mutex_acquire_failed:{exc}"]}
        return {"status": "ERROR", "passed": False, "error": f"mutex_acquire_failed:{exc}"}

def _is_commit_train_seqlock_writing(repo_root: Path) -> bool:
    """True se il Commit Train di repo_root riporta seqlock_writing=True."""
    try:
        from _internal.nk_common.commit_train_store import has_commit_train_store, read_commit_train_head

        if not has_commit_train_store(repo_root):
            return False
        head = read_commit_train_head(repo_root, verify_hmac=False)
        sl_seq = head.get("seqlock_seq")
        return bool(head.get("seqlock_writing")) or (
            isinstance(sl_seq, int) and not isinstance(sl_seq, bool) and sl_seq % 2 == 1
        )
    except (OSError, ValueError, TypeError, TimeoutError):
        return False

def _should_retry_seqlock(attempt: int, current_map: Optional[Dict[str, str]], repo_root: Optional[Path]) -> bool:
    return attempt < 3 and current_map is None and repo_root is not None and _is_commit_train_seqlock_writing(repo_root)

def _verify_oracle_lock_with_seqlock_retry(lock_path: Path, resolved_target: Path, current_map: Optional[Dict[str, str]], *, require_hmac: bool = False) -> Dict[str, Any]:
    repo_root = lock_path.parent.parent if lock_path.parent.name == "nk_tracking" else None
    res: Dict[str, Any] = {"status": "FAIL: oracle_lock", "passed": False, "mismatches": []}
    for attempt in range(4):
        if _should_retry_seqlock(attempt, current_map, repo_root):
            time.sleep(0.05)
            continue
        res = _run_under_oracle_mutex(resolved_target, lambda: _verify_oracle_lock_unlocked(lock_path, resolved_target, current_map, require_hmac=require_hmac), verify_mode=True)
        if res.get("passed") or not _should_retry_seqlock(attempt, current_map, repo_root):
            return res
        time.sleep(0.05)
    return res

def verify_oracle_lock_manifest(lock_file: Union[str, Path], target_root: Union[str, Path], current_map: Optional[Dict[str, str]] = None, *, require_hmac: bool = False) -> Dict[str, Any]:
    """Verifica integrita fail-closed di oracle_lock.json sotto mutex Win32/POSIX."""
    return _verify_oracle_lock_with_seqlock_retry(Path(lock_file), Path(target_root).resolve(), current_map, require_hmac=require_hmac)

def _relative_oracle_target(resolved_target: Path, lock_path: Path) -> str:
    """Restituisce il percorso target relativo alla directory del lock file."""
    try:
        return os.path.relpath(resolved_target, lock_path.parent.resolve()).replace("\\", "/")
    except ValueError:
        return resolved_target.as_posix()

def build_oracle_lock_payload_dict(lock_file: Union[str, Path], target_root: Union[str, Path], files_map: Dict[str, str], *, sign_hmac: bool = False, hmac_key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Costruisce in RAM il dict manifest di un lock refreezabile con eventuale HMAC governance."""
    lock_path, resolved_target = Path(lock_file), Path(target_root).resolve()
    payload: Dict[str, Any] = {"target": _relative_oracle_target(resolved_target, lock_path), "files": files_map, "combined_sha256": compute_combined_sha256(files_map)}
    if sign_hmac and lock_path.name.lower() == "governance_lock.json":
        key_bytes = _read_report_key_bytes(ensure_governance_lock_hmac_key(hmac_key_path))
        payload["hmac_required"] = True
        payload["hmac_sha256"] = compute_governance_lock_hmac(payload, key_bytes)
    return payload

def write_oracle_lock_manifest(lock_file: Union[str, Path], target_root: Union[str, Path], files_map: Dict[str, str], *, sign_hmac: bool = False, hmac_key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Scrive atomicamente oracle_lock.json sotto Named Mutex Win32/POSIX fail-closed."""
    if not files_map:
        return {"status": "ERROR", "passed": False, "error": "empty_files_map"}
    lock_path, resolved_target = Path(lock_file), Path(target_root).resolve()
    payload = build_oracle_lock_payload_dict(lock_path, resolved_target, files_map, sign_hmac=sign_hmac, hmac_key_path=hmac_key_path)
    combined, raw_json = str(payload["combined_sha256"]), json.dumps(payload, indent=2, ensure_ascii=False)
    res = _run_under_oracle_mutex(resolved_target, lambda: (lambda ok_err: {"passed": ok_err[0], "error": ok_err[1]})(atomic_write_text(lock_path, raw_json, reparse_check=is_reparse_entry)), verify_mode=False)
    if not res.get("passed"):
        return {"status": "ERROR", "passed": False, "error": str(res.get("error") or "write_failed")}
    return {"status": "LOCKED", "passed": True, "files_count": len(files_map), "combined_sha256": combined}

def _assert_no_reparse(paths: Sequence[Path]) -> None:
    for cand in paths:
        if is_reparse_entry(cand):
            raise OSError(f"Reparse point vietato: {cand}")

def _queue_ctx(repo_root: Union[str, Path]) -> Tuple[str, str]:
    h12 = repo_path_hash12(Path(repo_root).resolve())
    return h12, f"Local\\NK_QueueLock_{h12}"

def resolve_queue_path(repo_root: Union[str, Path]) -> Path:
    """Risolve active_queue.json su NVMe con override env e guardia reparse."""
    if env_p := os.environ.get("NK_AUTONOMOUS_QUEUE_PATH", "").strip():
        cand = Path(env_p).expanduser()
        _assert_no_reparse((cand.parent, cand))
        return (res / "active_queue.json") if (res := cand.resolve()).is_dir() else res
    hub = resolve_local_appdata_dir() / "nk_hub"
    r_dir = hub / "queues" / repo_path_hash12(Path(repo_root).resolve())
    qp = r_dir / "active_queue.json"
    _assert_no_reparse((hub, r_dir.parent, r_dir, qp))
    return qp

def resolve_queue_hmac_key_path(key_path: Optional[Union[str, Path]] = None) -> Path:
    """Risolve la chiave HMAC condivisa su NVMe locale (pure stdlib -S)."""
    raw = str(key_path).strip() if key_path is not None and str(key_path).strip() else (os.environ.get("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "").strip() or os.environ.get("NK_SESSION_GRANT_HMAC_KEY_PATH", "").strip())
    cand = Path(raw).expanduser() if raw else (resolve_local_appdata_dir() / "nk_hub" / "session_grant_hmac.key")
    _assert_no_reparse((cand.parent, cand))
    return cand.resolve()

def _ensure_hmac_key(key_path: Optional[Union[str, Path]] = None) -> Path:
    resolved = resolve_queue_hmac_key_path(key_path)
    with FailClosedNamedMutex(_KEY_MUTEX, wait_ms=_WAIT_MS):
        _read_report_key_bytes(resolved) if resolved.exists() else _create_report_key_exclusive(resolved)
        return resolved

def _check_int(val: Any, lo: int, hi: int, label: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < lo or val > hi:
        raise ValueError(f"{label} fuori range [{lo}, {hi}]: {val!r}")
    return int(val)

def _check_ts(rts: Any) -> float:
    if rts is None:
        return time.time()
    if isinstance(rts, bool) or not isinstance(rts, (int, float)) or not math.isfinite(float(rts)) or float(rts) <= 0.0:
        raise ValueError(f"updated_at non valido: {rts!r}")
    return float(rts)

def _norm_lanes(raw: Any, label: str) -> List[str]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{label} deve essere list/tuple")
    out: List[str] = []
    for item in raw:
        if not isinstance(item, str) or not (clean := item.strip()):
            raise ValueError(f"Lane non valida in {label}: {item!r}")
        if clean not in out:
            out.append(clean)
    return out

def _validate_queue_promo_bounds(raw: Mapping[str, Any]) -> Tuple[int, int]:
    used_p, max_p = _check_int(raw.get("used_promotions", 0), 0, _MAX_PROMO, "used_promotions"), _check_int(raw.get("max_promotions", _MAX_PROMO), 1, _MAX_PROMO, "max_promotions")
    if used_p > max_p:
        raise ValueError(f"used_promotions ({used_p}) > max_promotions ({max_p})")
    return used_p, max_p

def _normalize_queue_state(raw: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw, Mapping) or str(raw.get("schema_version") or "v1") != "v1":
        raise ValueError("schema_version coda deve essere 'v1'")
    qid, cid = str(raw.get("queue_id") or "").strip(), str(raw.get("conv_id") or "").strip()
    wave, status = str(raw.get("active_wave") or "W1").strip() or "W1", str(raw.get("status") or "IDLE").strip().upper()
    if not (1 <= len(qid) <= 64) or not _ID_RE.fullmatch(cid) or len(wave) > 32 or status not in _STATUSES:
        raise ValueError(f"Metadati coda non validi: qid={qid!r}, cid={cid!r}, status={status!r}")
    used_p, max_p = _validate_queue_promo_bounds(raw)
    return {
        "schema_version": "v1", "queue_id": qid, "conv_id": cid, "active_wave": wave, "status": status,
        "pending_lanes": _norm_lanes(raw.get("pending_lanes"), "pending_lanes"), "completed_lanes": _norm_lanes(raw.get("completed_lanes"), "completed_lanes"),
        "failed_lanes": _norm_lanes(raw.get("failed_lanes"), "failed_lanes"), "used_promotions": used_p, "max_promotions": max_p, "updated_at": _check_ts(raw.get("updated_at")),
    }

def _queue_hmac(env: Mapping[str, Any], key_bytes: bytes) -> str:
    return hmac.new(key_bytes, _QUEUE_DOMAIN + canonical_json_bytes({k: v for k, v in env.items() if k != "queue_hmac"}), hashlib.sha256).hexdigest()

def _write_env_unlocked(qp: Path, h12: str, st: Dict[str, Any], retries: Dict[str, int], reason: str, kp: Optional[Union[str, Path]]) -> Dict[str, Any]:
    kb = _read_report_key_bytes(_ensure_hmac_key(kp))
    env = {**st, "repo_hash12": h12, "lane_retries": dict(retries), "pause_reason": str(reason or "")}
    env["queue_hmac"] = _queue_hmac(env, kb)
    ok, err = atomic_write_json(qp, env, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura active_queue fallita: {err}")
    return dict(st)

def _read_env_unlocked(qp: Path, h12: str, kp: Optional[Union[str, Path]]) -> Optional[Tuple[Dict[str, Any], Dict[str, int], str]]:
    _assert_no_reparse((qp.parent, qp))
    if not qp.is_file():
        return None
    try:
        raw = json.loads(win_long_path(qp).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"active_queue.json corrotto: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("repo_hash12") != h12 or not is_valid_sha256_hex(raw.get("queue_hmac")):
        raise ValueError("Envelope active_queue non valido o manomesso")
    kb = _read_report_key_bytes(resolve_queue_hmac_key_path(kp))
    if not hmac.compare_digest(_queue_hmac(raw, kb), str(raw["queue_hmac"]).lower()):
        raise ValueError("Firma HMAC active_queue non valida (fail-closed)")
    raw_ret = raw.get("lane_retries") or {}
    if not isinstance(raw_ret, dict):
        raise ValueError("lane_retries non valido")
    retries = {str(k): int(v) for k, v in raw_ret.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}
    return _normalize_queue_state(raw), retries, str(raw.get("pause_reason") or "")

def save_queue_state(repo_root: Union[str, Path], state: Mapping[str, Any], *, key_path: Optional[Union[str, Path]] = None, lane_retries: Optional[Mapping[str, int]] = None, pause_reason: str = "") -> Dict[str, Any]:
    """Salva e firma HMAC-SHA256 lo stato AutonomousQueueStateV1 sotto Named Mutex."""
    norm = _normalize_queue_state(state)
    retries = {str(k): int(v) for k, v in (lane_retries or {}).items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}
    h12, m_name = _queue_ctx(repo_root)
    with FailClosedNamedMutex(m_name, wait_ms=_WAIT_MS):
        return _write_env_unlocked(resolve_queue_path(repo_root), h12, norm, retries, pause_reason, key_path)

def load_queue_state(repo_root: Union[str, Path], conv_id: Optional[str] = None, *, key_path: Optional[Union[str, Path]] = None) -> Optional[Dict[str, Any]]:
    """Carica e verifica HMAC active_queue.json (None se assente, ValueError se manomesso)."""
    h12, m_name = _queue_ctx(repo_root)
    with FailClosedNamedMutex(m_name, wait_ms=_WAIT_MS):
        parsed = _read_env_unlocked(resolve_queue_path(repo_root), h12, key_path)
    if parsed is None or (conv_id is not None and parsed[0]["conv_id"] != str(conv_id).strip()):
        return None
    return parsed[0]

def read_queue_status(repo_root: Union[str, Path], conv_id: Optional[str] = None) -> Dict[str, Any]:
    """Restituisce lo stato coda corrente o IDLE sicuro per nk-sovereign-mcp."""
    return {**st, "available": True} if (st := load_queue_state(repo_root, conv_id)) is not None else {"available": False, "status": "IDLE"}

def _next_queue_status(pend: List[str], fail: List[str]) -> str:
    if pend:
        return "RUNNING"
    return "FAILED" if fail else "COMPLETED"

def _apply_outcome(st: Dict[str, Any], retries: Dict[str, int], lane: str, out_s: str, max_ret: int, inc_p: bool) -> None:
    pend, comp, fail = list(st["pending_lanes"]), list(st["completed_lanes"]), list(st["failed_lanes"])
    if lane not in pend:
        raise ValueError(f"Lane non in pending_lanes: {lane!r}")
    if out_s in ("completed", "ok", "success"):
        pend.remove(lane)
        if lane not in comp:
            comp.append(lane)
        retries.pop(lane, None)
        if inc_p:
            if int(st["used_promotions"]) >= int(st["max_promotions"]):
                raise ValueError("Quota max_promotions esaurita")
            st["used_promotions"] = int(st["used_promotions"]) + 1
        st["status"] = _next_queue_status(pend, fail)
    elif out_s in ("failed", "retry", "error"):
        retries[lane] = retries.get(lane, 0) + 1
        if retries[lane] > max(0, int(max_ret)):
            pend.remove(lane)
            if lane not in fail:
                fail.append(lane)
        st["status"] = _next_queue_status(pend, fail)
    else:
        raise ValueError(f"Outcome non valido: {out_s!r}")
    st["pending_lanes"], st["completed_lanes"], st["failed_lanes"], st["updated_at"] = pend, comp, fail, time.time()

def _with_verified_queue(repo_root: Union[str, Path], key_path: Optional[Union[str, Path]], fn: Callable[[Dict[str, Any], Dict[str, int], str], Tuple[Dict[str, Any], Dict[str, int], str]]) -> Dict[str, Any]:
    h12, m_name, qp = *_queue_ctx(repo_root), resolve_queue_path(repo_root)
    with FailClosedNamedMutex(m_name, wait_ms=_WAIT_MS):
        if (parsed := _read_env_unlocked(qp, h12, key_path)) is None:
            raise ValueError("Coda autonoma assente")
        return _write_env_unlocked(qp, h12, *fn(*parsed), key_path)

def advance_queue_lane(repo_root: Union[str, Path], lane_id: str, outcome: str = "completed", *, max_retries: int = 2, increment_promotion: bool = False, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Avanza o gestisce retry limitati (<=max_retries) su una lane della coda verificata."""
    if not (clean_lane := str(lane_id or "").strip()):
        raise ValueError("lane_id obbligatorio")
    def _step(st: Dict[str, Any], retries: Dict[str, int], reason: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] != "RUNNING":
            raise ValueError(f"Coda non avanzabile in stato {st['status']}")
        _apply_outcome(st, retries, clean_lane, str(outcome or "completed").strip().lower(), max_retries, increment_promotion)
        return st, retries, reason
    return _with_verified_queue(repo_root, key_path, _step)

def _pause_queue(repo_root: Union[str, Path], target_status: str, reason: str, default_reason: str, key_path: Optional[Union[str, Path]]) -> Dict[str, Any]:
    def _step(st: Dict[str, Any], ret: Dict[str, int], _old: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] in _TERMINAL_STATUSES:
            raise ValueError(f"Stato terminale immutabile: {st['status']}")
        return {**st, "status": target_status, "updated_at": time.time()}, ret, str(reason or default_reason).strip()
    return _with_verified_queue(repo_root, key_path, _step)

def pause_queue_tier_c(repo_root: Union[str, Path], reason: str = "tier_c_approval_required", *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Sospende la coda in PAUSED_TIER_C firmando atomicamente sotto mutex."""
    return _pause_queue(repo_root, "PAUSED_TIER_C", reason, "tier_c_approval_required", key_path)

def pause_queue_compact(repo_root: Union[str, Path], reason: str = "context_saturation_compact", *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Sospende la coda in PAUSED_COMPACT per compattazione contesto firmando atomicamente."""
    return _pause_queue(repo_root, "PAUSED_COMPACT", reason, "context_saturation_compact", key_path)

def resume_queue_compact(repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Riprende la coda solo da PAUSED_COMPACT a RUNNING o COMPLETED azzerando pause_reason."""
    def _resume_step(st: Dict[str, Any], ret: Dict[str, int], _old: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
        if st["status"] != "PAUSED_COMPACT":
            raise ValueError(f"Impossibile riprendere da stato {st['status']} (richiesto PAUSED_COMPACT)")
        return {**st, "status": "RUNNING" if st.get("pending_lanes") else "COMPLETED", "updated_at": time.time()}, ret, ""
    return _with_verified_queue(repo_root, key_path, _resume_step)

def flush_queue_sync(repo_root: Union[str, Path], *, key_path: Optional[Union[str, Path]] = None) -> bool:
    """Esegue swap atomico con fsync sincrono sullo stato coda corrente (<400ms)."""
    h12, m_name, qp = *_queue_ctx(repo_root), resolve_queue_path(repo_root)
    with FailClosedNamedMutex(m_name, wait_ms=_WAIT_MS):
        if (parsed := _read_env_unlocked(qp, h12, key_path)) is None:
            return False
        _write_env_unlocked(qp, h12, *parsed, key_path)
        return True

read_queue_state = load_queue_state