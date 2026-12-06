# -*- coding: utf-8 -*-
"""Helper di I/O su disco per baseline, hashing staging e fastguard di session_state."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.facade_boot import resolve_facade_attr
from _internal.nk_session_handoff.constants import (
    _BASELINE_LOCK,
    _BASELINE_MEMO,
    _FILE_HASH_LOCK,
    _FILE_HASH_MEMO,
    _SAFE_SESSION_CONV_ID_RE,
    _parse_ts_ns_value,
    _workspace_root,
    resolve_session_tracking_dir,
)

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")
_PARENT_MODS = (
    "_internal.nk_session_handoff.session_state_helpers",
    "scripts._internal.nk_session_handoff.session_state_helpers",
)
_METRIC_TEST_KEYS = ("unit_tests_total", "total_golden_tests", "tests_total", "tests_passed")
_FLAT_TEST_KEYS = ("total_tests", "golden_tests_count", "unit_tests_total", "tests_total", "passed_tests", "tests_passed")
_ORIG_WORKSPACE_ROOT = _workspace_root
_ORIG_RESOLVE_SESSION_TRACKING_DIR = resolve_session_tracking_dir


def _parent_attr(name: str, local_val: Any, orig_val: Any) -> Any:
    """Risolve un simbolo consentendo monkeypatch sia su session_state_io sia su session_state_helpers."""
    if local_val is not orig_val:
        return local_val
    return resolve_facade_attr(_PARENT_MODS, name, local_val)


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


_ORIG_EXTRACT_BASELINE_PAIR = _extract_baseline_pair


def _read_baseline_data(root_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Carica quality_baseline.json con memoizzazione breve protetta da lock."""
    ws_fallback = _parent_attr("_workspace_root", _workspace_root, _ORIG_WORKSPACE_ROOT)
    eff_ws_root = Path(resolve_facade_attr(_FACADES, "_workspace_root", ws_fallback))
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


_ORIG_READ_BASELINE_DATA = _read_baseline_data


def _read_baseline_tests_count(root_dir: Optional[Path] = None) -> int:
    """Legge il numero totale di Golden Tests da quality_baseline.json senza fallback obsoleti."""
    read_fn = _parent_attr("_read_baseline_data", _read_baseline_data, _ORIG_READ_BASELINE_DATA)
    pair_fn = _parent_attr("_extract_baseline_pair", _extract_baseline_pair, _ORIG_EXTRACT_BASELINE_PAIR)
    tot, _ = pair_fn(read_fn(root_dir))
    return tot if tot is not None else 0


def _read_baseline_pass_rate(root_dir: Optional[Path] = None) -> float:
    """Estrae il pass rate da quality_baseline.json."""
    read_fn = _parent_attr("_read_baseline_data", _read_baseline_data, _ORIG_READ_BASELINE_DATA)
    pair_fn = _parent_attr("_extract_baseline_pair", _extract_baseline_pair, _ORIG_EXTRACT_BASELINE_PAIR)
    return pair_fn(read_fn(root_dir))[1]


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


_ORIG_HASH_FILE_CACHED = _hash_file_cached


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
    hash_fn = _parent_attr("_hash_file_cached", _hash_file_cached, _ORIG_HASH_FILE_CACHED)
    hasher = hashlib.sha256()
    for rel_str, ep in sorted(rel_entries, key=lambda item: item[0]):
        hasher.update(f"{rel_str}\x00{hash_fn(ep)}\n".encode("utf-8"))
    return hasher.hexdigest()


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


_ORIG_READ_FASTGUARD_TS_FROM_FILE = _read_fastguard_ts_from_file


def _read_fastguard_session_start_ns(root: Path, cid: str) -> int:
    """Sonda i 4 percorsi fastguard_<cid>.json e restituisce il primo timestamp positivo."""
    clean_cid = cid.strip() if isinstance(cid, str) else ""
    if not clean_cid or clean_cid.lower() == "auto" or clean_cid.startswith("default_") or not _SAFE_SESSION_CONV_ID_RE.fullmatch(clean_cid):
        return 0
    env_hooks = os.environ.get("NK_HOOKS_TEMP_DIR", "").strip()
    cands: List[Path] = ([Path(env_hooks) / f"fastguard_{clean_cid}.json", Path(env_hooks) / "nk_hooks" / f"fastguard_{clean_cid}.json"] if env_hooks else []) + [
        Path(tempfile.gettempdir()) / "nk_hooks" / f"fastguard_{clean_cid}.json"
    ]
    sess_fn = _parent_attr("resolve_session_tracking_dir", resolve_session_tracking_dir, _ORIG_RESOLVE_SESSION_TRACKING_DIR)
    if (sess_dir := sess_fn(Path(root), clean_cid)) is not None:
        cands.append(sess_dir / f"fastguard_{clean_cid}.json")
    ts_fn = _parent_attr("_read_fastguard_ts_from_file", _read_fastguard_ts_from_file, _ORIG_READ_FASTGUARD_TS_FROM_FILE)
    for fg_p in cands:
        if (ts_ns := ts_fn(fg_p)) > 0:
            return ts_ns
    return 0
