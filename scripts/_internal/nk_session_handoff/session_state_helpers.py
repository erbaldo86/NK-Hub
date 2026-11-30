# -*- coding: utf-8 -*-
"""Helper di stato sessione, baseline, retention, hash staging e fastguard per session_state."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.facade_boot import resolve_facade_attr
from _internal.nk_common.lane_leases import get_active_leased_conversation_ids
from _internal.nk_common.win32_mutex import get_named_mutex_name
from _internal.nk_session_handoff.constants import (
    _BASELINE_LOCK,
    _BASELINE_MEMO,
    _FILE_HASH_LOCK,
    _FILE_HASH_MEMO,
    _SAFE_SESSION_CONV_ID_RE,
    _parse_optional_turn,
    _parse_ts_ns_value,
    _scan_session_dir_candidate,
    _select_retained_session_names,
    _workspace_root,
    resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.lane_isolation import is_session_dir_protected

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")
_METRIC_TEST_KEYS = ("unit_tests_total", "total_golden_tests", "tests_total", "tests_passed")
_FLAT_TEST_KEYS = ("total_tests", "golden_tests_count", "unit_tests_total", "tests_total", "passed_tests", "tests_passed")
SESSION_RETENTION_LIMIT: int = 5


def get_handoff_state_mutex_name(target_path: Path) -> str:
    """Restituisce il nome mutex dedicato a handoff/anchor isolato da NK_RepoBatchLock."""
    return get_named_mutex_name(target_path, "Global\\NK_HandoffState", chars=16)


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _extract_pass_rate_from_baseline(metrics: Dict[str, Any], data: Dict[str, Any]) -> float:
    rp = metrics.get("unit_tests_pass_pct")
    if isinstance(rp, dict):
        pv = rp.get("value")
    elif _is_num(rp):
        pv = rp
    else:
        pv = next((data[k] for k in ("pass_rate_pct", "pass_rate") if data.get(k) is not None), 100.0)
    return float(pv) if _is_num(pv) else 100.0


def _extract_baseline_pair(data: Dict[str, Any]) -> Tuple[Optional[int], float]:
    """Estrae (tests_count, pass_rate_pct) da un dizionario quality_baseline.json."""
    if not data:
        return None, 100.0
    metrics = data.get("metrics", {}) if isinstance(data.get("metrics"), dict) else {}
    tot_v: Any = next(((rt.get("value") if isinstance(rt, dict) else rt) for k in _METRIC_TEST_KEYS if (rt := metrics.get(k)) is not None), None)
    if tot_v is None:
        tot_v = next((data.get(k) for k in _FLAT_TEST_KEYS if data.get(k) is not None), None)
    tot_i = int(tot_v) if (_is_num(tot_v) and int(tot_v) >= 0) else None
    return tot_i, _extract_pass_rate_from_baseline(metrics, data)


def _read_baseline_data(root_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Carica quality_baseline.json con memoizzazione breve protetta da lock."""
    eff_ws_root = Path(resolve_facade_attr(_FACADES, "_workspace_root", _workspace_root))
    base = (root_dir or eff_ws_root).resolve()
    key, now = str(base), time.time()
    with _BASELINE_LOCK:
        cached = _BASELINE_MEMO.get(key)
        if cached is not None and (now - cached[0]) < 1.0:
            return cached[1]
    rel_p = Path("nk_tracking") / "quality_baseline.json"
    for cand in (base / ".staging" / rel_p, base / rel_p, eff_ws_root / ".staging" / rel_p, eff_ws_root / rel_p):
        if not cand.is_file():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            continue
        if isinstance(data, dict):
            with _BASELINE_LOCK:
                _BASELINE_MEMO[key] = (now, data)
            return data
    return {}


def _read_baseline_tests_count(root_dir: Optional[Path] = None) -> int:
    """Legge il numero totale di Golden Tests da quality_baseline.json senza fallback obsoleti."""
    tot, _ = _extract_baseline_pair(_read_baseline_data(root_dir))
    return tot if tot is not None else 0


def _read_baseline_pass_rate(root_dir: Optional[Path] = None) -> float:
    """Estrae il pass rate da quality_baseline.json."""
    return _extract_baseline_pair(_read_baseline_data(root_dir))[1]


def _is_session_dir_removable(
    resolved_root: Path, name: str, dir_path: Path, keep_names: set[str]
) -> bool:
    """True se la directory di sessione non e protetta da retention, lease o lane."""
    return name not in keep_names and not is_session_dir_protected(resolved_root, name, dir_path)


def prune_session_tracking_dirs(
    target_root: Path,
    active_conversation_id: Optional[str] = None,
    max_sessions: int = SESSION_RETENTION_LIMIT,
) -> List[str]:
    """Mantiene fino a max_sessions directory preservando sessione attiva, lease vivi e lane protette."""
    if max_sessions < 1:
        return []
    resolved_root = Path(target_root).resolve()
    sessions_dir = (resolved_root / "nk_tracking" / "sessions").resolve()
    if not sessions_dir.is_dir() or sessions_dir.is_symlink():
        return []
    try:
        with os.scandir(sessions_dir) as it:
            entries = list(it)
    except OSError:
        return []
    candidates = [cand for entry in entries if (cand := _scan_session_dir_candidate(entry, sessions_dir)) is not None]
    if len(candidates) <= max_sessions:
        return []
    candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
    keep_names = _select_retained_session_names(candidates, active_conversation_id, max_sessions)
    keep_names.update(get_active_leased_conversation_ids(resolved_root))
    removed: List[str] = []
    for _, name, dir_path in candidates:
        if _is_session_dir_removable(resolved_root, name, dir_path, keep_names):
            shutil.rmtree(dir_path, ignore_errors=True)
            if not dir_path.exists():
                removed.append(name)
    return removed


def _hash_file_cached(file_path: Path) -> str:
    """Calcola SHA-256 con memoizzazione thread-safe in-process (mtime_ns, fsize)."""
    abs_key = str(file_path)
    try:
        st = file_path.stat()
    except OSError:
        return ""
    with _FILE_HASH_LOCK:
        hit = _FILE_HASH_MEMO.get(abs_key)
    if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    try:
        digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
    except OSError:
        return ""
    with _FILE_HASH_LOCK:
        _FILE_HASH_MEMO[abs_key] = (st.st_mtime_ns, st.st_size, digest)
    return digest


def _scan_staging_dir_entries(cur_dir: Path, staging_dir: Path, stack: List[Path], rel_entries: List[Tuple[str, Path]]) -> None:
    try:
        with os.scandir(cur_dir) as it:
            entries = list(it)
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if name in (".gitkeep", "__pycache__") or name.endswith((".pyc", ".pyo")):
            continue
        if entry.is_dir(follow_symlinks=False):
            stack.append(Path(entry.path))
        elif entry.is_file(follow_symlinks=False):
            ep = Path(entry.path)
            rel_entries.append((ep.relative_to(staging_dir).as_posix(), ep))


def _compute_staging_state_sha256(target_root: Path) -> str:
    """Calcola SHA-256 deterministico dei file correnti in .staging/."""
    staging_dir = target_root / ".staging"
    if not staging_dir.is_dir():
        return hashlib.sha256(b"CLEAN_STAGING").hexdigest()
    rel_entries: List[Tuple[str, Path]] = []
    stack: List[Path] = [staging_dir]
    while stack:
        _scan_staging_dir_entries(stack.pop(), staging_dir, stack, rel_entries)
    if not rel_entries:
        return hashlib.sha256(b"CLEAN_STAGING").hexdigest()
    hasher = hashlib.sha256()
    for rel_str, ep in sorted(rel_entries, key=lambda item: item[0]):
        hasher.update(f"{rel_str}\x00{_hash_file_cached(ep)}\n".encode("utf-8"))
    return hasher.hexdigest()


def select_auto_checkpoint_template(dirty_staging: bool, turn: Optional[int] = None) -> str:
    """Seleziona Template 11 su dirty_staging o 1<=turn<=4, altrimenti Template 12."""
    turn_val = _parse_optional_turn(turn)
    return "Template 11" if (bool(dirty_staging) or (turn_val is not None and 1 <= turn_val <= 4)) else "Template 12"


def _scan_dirty_dir(cur_dir: Path, stack: List[Path]) -> bool:
    try:
        with os.scandir(cur_dir) as it:
            entries = list(it)
    except OSError:
        return False
    for entry in entries:
        if entry.name == ".gitkeep":
            continue
        if entry.is_file(follow_symlinks=False):
            return True
        if entry.is_dir(follow_symlinks=False):
            stack.append(Path(entry.path))
    return False


def _has_dirty_staging_inprocess(repo_dir: Path) -> bool:
    """Rileva in-process eventuali artefatti non promossi in .staging."""
    staging_dir = repo_dir / ".staging"
    if not staging_dir.is_dir():
        return False
    stack: List[Path] = [staging_dir]
    while stack:
        if _scan_dirty_dir(stack.pop(), stack):
            return True
    return False


def _read_fastguard_ts_from_file(fg_p: Path) -> int:
    if not fg_p.is_file():
        return 0
    try:
        data = json.loads(fg_p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return 0
    if not isinstance(data, dict):
        return 0
    raw_ns = data.get("session_start_ns")
    if isinstance(raw_ns, int) and not isinstance(raw_ns, bool) and raw_ns > 0:
        return raw_ns
    for ts_key in ("created_at", "updated_at"):
        if (ts_ns := _parse_ts_ns_value(data.get(ts_key))) > 0:
            return ts_ns
    return 0


def _read_fastguard_session_start_ns(root: Path, cid: str) -> int:
    """Sonda i 4 percorsi fastguard_<cid>.json e restituisce il primo timestamp positivo."""
    clean_cid = cid.strip() if isinstance(cid, str) else ""
    if not clean_cid or clean_cid.lower() == "auto" or clean_cid.startswith("default_") or not _SAFE_SESSION_CONV_ID_RE.fullmatch(clean_cid):
        return 0
    env_hooks = os.environ.get("NK_HOOKS_TEMP_DIR", "").strip()
    cands: List[Path] = ([Path(env_hooks) / f"fastguard_{clean_cid}.json", Path(env_hooks) / "nk_hooks" / f"fastguard_{clean_cid}.json"] if env_hooks else []) + [
        Path(tempfile.gettempdir()) / "nk_hooks" / f"fastguard_{clean_cid}.json"
    ]
    if (sess_dir := resolve_session_tracking_dir(Path(root), clean_cid)) is not None:
        cands.append(sess_dir / f"fastguard_{clean_cid}.json")
    for fg_p in cands:
        if (ts_ns := _read_fastguard_ts_from_file(fg_p)) > 0:
            return ts_ns
    return 0
