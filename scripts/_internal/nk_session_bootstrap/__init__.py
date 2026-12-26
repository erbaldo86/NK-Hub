#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pacchetto interno per Session Bootstrap Gate, igiene root/staging e cache Fast-Stat."""

from __future__ import annotations

import copy
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..nk_common import io as _nk_io
from ..nk_common import is_valid_finite_score as _finite_num
from ..nk_common.io import is_lane_container_entry, is_reparse_entry
from ..nk_common.nvme_storage_guards import has_scoped_active_wal, is_win32_handle_valid
from . import constants as _consts


def _mtime_matches(raw_val: Any, getter: Any) -> bool:
    if raw_val is None:
        return True
    num = _finite_num(raw_val)
    return num is not None and getter() == num


def atomic_write_json(target_path: Path, serialized: str) -> None:
    """Scrive un file JSON in modo atomico delegando a nk_common.io.atomic_write_text."""
    _nk_io.atomic_write_text(target_path, serialized, fsync_data=False)


def is_cache_entry_valid(
    self_obj: Any,
    data: Dict[str, Any],
    ws_key: str,
    now: Optional[float] = None,
) -> bool:
    """Verifica workspace, TTL 900s, root_mtime e staging_mtime senza mutare il record."""
    from . import constants as _consts

    fast_ttl = float(
        _consts._get_facade_attr("FAST_CACHE_TTL_SECONDS", _consts.FAST_CACHE_TTL_SECONDS)
    )
    cached_ws = data.get("workspace_root")
    if cached_ws is not None and cached_ws != ws_key:
        return False
    now_ts = time.time() if now is None else now
    cached_time = _finite_num(data.get("timestamp_epoch")) or 0.0
    if cached_time <= 0.0 or (now_ts - cached_time) > fast_ttl:
        return False
    if not _mtime_matches(data.get("root_mtime"), self_obj._get_root_mtime):
        return False
    return _mtime_matches(data.get("staging_mtime"), self_obj._get_staging_mtime)


def _load_disk_fast_cache(
    self_obj: Any, ws_key: str, mem_key: str, now_ts: float
) -> Optional[Dict[str, Any]]:
    """
    Legge la cache veloce da state_file canonico evitando stat/read ridondanti su fast_cache_file.
    """
    for candidate in (self_obj.state_file, self_obj.fast_cache_file):
        try:
            raw_text = candidate.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError):
            return None
        try:
            data = json.loads(raw_text)
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        try:
            is_valid = self_obj._is_cache_entry_valid(data, ws_key, now=now_ts)
        except (OSError, ValueError, TypeError, OverflowError):
            return None
        if is_valid:
            self_obj._MEMORY_CACHE[mem_key] = copy.deepcopy(data)
            return copy.deepcopy(data)
        return None
    return None


def _is_disk_cache_newer(self_obj: Any, mem_entry: Dict[str, Any]) -> bool:
    """
    Verifica su state_file canonico (e fallback legacy fast_cache_file) se il disco e piu recente.
    """
    mem_ts = _finite_num(mem_entry.get("timestamp_epoch"))
    for disk_cand in (self_obj.state_file, self_obj.fast_cache_file):
        try:
            disk_mt = os.stat(disk_cand).st_mtime
            return mem_ts is None or disk_mt > mem_ts + 0.05
        except OSError:
            continue
    return False


def load_fast_cache(self_obj: Any) -> Optional[Dict[str, Any]]:
    """Carica la cache veloce isolata per conversazione da _MEMORY_CACHE o disco."""
    from . import constants as _consts

    ws_key = str(self_obj.workspace_root)
    mem_key = getattr(self_obj, "_cache_mem_key", ws_key)
    now_ts = time.time()
    lock = _consts._get_facade_attr("_BOOTSTRAP_LOCK", _consts._BOOTSTRAP_LOCK)
    with lock:
        mem_entry = self_obj._MEMORY_CACHE.get(mem_key)
        if isinstance(mem_entry, dict):
            if not _is_disk_cache_newer(self_obj, mem_entry) and self_obj._is_cache_entry_valid(
                mem_entry, ws_key, now=now_ts
            ):
                return copy.deepcopy(mem_entry)
        return _load_disk_fast_cache(self_obj, ws_key, mem_key, now_ts)


def _verify_tp_delta_window(
    tp: Optional[Path],
    t_stat: Optional[os.stat_result],
    cached: Dict[str, Any],
    now: float,
    tp_max_age: float,
    tail_limit: int,
) -> bool:
    """Verifica freshness e assenza di compaction/trigger/prompt nel delta del transcript."""
    if tp is None:
        return True
    if is_reparse_entry(tp):
        return False
    if t_stat is None:
        try:
            t_stat = tp.stat()
        except OSError:
            return False
    if (now - t_stat.st_mtime) > tp_max_age:
        return False
    t_size = t_stat.st_size
    prev_size = int(cached.get("last_transcript_size", 0))
    if t_size < prev_size or (t_size - prev_size) > tail_limit:
        return False
    if t_size == prev_size:
        return True
    with open(tp, "rb") as bf:
        bf.seek(prev_size)
        appended = bf.read(t_size - prev_size)
    from . import constants as _consts

    if _consts.has_compaction_candidate_bytes(appended):
        return False
    triggers = _consts._get_facade_attr("ONBOARDING_TRIGGERS", _consts.ONBOARDING_TRIGGERS)
    low_app = appended.lower()
    if any(trig.encode("utf-8") in low_app for trig in triggers):
        return False
    return not any(
        _consts.extract_user_prompt_from_line(ln) is not None for ln in appended.splitlines()
    )


def _prompt_matches_cache(self_obj: Any, cached: Dict[str, Any], strip_fn: Any) -> bool:
    """Verifica coerenza tra explicit_prompt e prompt registrato in cache."""
    if self_obj.explicit_prompt is None:
        return not bool(cached.get("explicit_prompt_used"))
    norm_explicit = strip_fn(str(self_obj.explicit_prompt)).strip() or None
    raw_cached_p = cached.get("latest_user_prompt", cached.get("cached_latest_user_prompt"))
    norm_cached_p = (
        str(raw_cached_p).strip()
        if isinstance(raw_cached_p, str) and raw_cached_p.strip()
        else None
    )
    return norm_explicit == norm_cached_p


def _resolve_fast_pass_tp(self_obj: Any, cached: Dict[str, Any]) -> Tuple[bool, Optional[Path]]:
    """Valida il binding conversazione/transcript e restituisce (ok, transcript_path)."""
    cached_conv = str(cached.get("conversation_id", "")).strip()
    last_tp = str(cached.get("last_transcript_path", ""))
    same_conv = bool(self_obj.conversation_id) and (cached_conv == self_obj.conversation_id)
    if (
        not same_conv
        and self_obj.explicit_transcript_path is None
        and (self_obj.conversation_id or cached_conv)
    ):
        return False, None
    if self_obj.explicit_transcript_path is not None:
        if last_tp != str(self_obj.explicit_transcript_path):
            return False, None
        return True, self_obj.explicit_transcript_path
    return True, (Path(last_tp) if (same_conv and last_tp) else None)


def _check_cache_mtimes(self_obj: Any, cached: Dict[str, Any]) -> bool:
    """Confronta root_mtime e staging_mtime live contro la cache."""
    curr_root_mtime = self_obj._get_root_mtime()
    self_obj._last_root_mtime = curr_root_mtime
    cached_root_mtime = cached.get("root_mtime")
    if cached_root_mtime is None or not _mtime_matches(cached_root_mtime, lambda: curr_root_mtime):
        return False
    return _mtime_matches(cached.get("staging_mtime"), self_obj._get_staging_mtime)


def can_fast_pass(self_obj: Any, cached: Optional[Dict[str, Any]] = None) -> bool:
    """Verifica validita di TTL, root_mtime, staging_mtime, prompt esplicito e delta transcript."""
    if cached is None:
        cached = self_obj._load_fast_cache()
    if not cached:
        return False
    try:
        from . import constants as _consts

        fast_ttl = float(
            _consts._get_facade_attr("FAST_CACHE_TTL_SECONDS", _consts.FAST_CACHE_TTL_SECONDS)
        )
        state_ttl = float(
            _consts._get_facade_attr("STATE_CACHE_TTL_SECONDS", _consts.STATE_CACHE_TTL_SECONDS)
        )
        tp_max_age = float(
            _consts._get_facade_attr(
                "TRANSCRIPT_MAX_AGE_SECONDS", _consts.TRANSCRIPT_MAX_AGE_SECONDS
            )
        )
        tail_limit = int(
            _consts._get_facade_attr("TAIL_READ_BYTES_LIMIT", _consts.TAIL_READ_BYTES_LIMIT)
        )

        now = time.time()
        cached_time = _finite_num(cached.get("timestamp_epoch")) or 0.0
        if cached_time <= 0.0 or (now - cached_time) > min(fast_ttl, state_ttl):
            return False
        if cached.get("status") != "PASS" or cached.get("root_hygiene_violations"):
            return False
        if not _prompt_matches_cache(self_obj, cached, _consts.strip_antigravity_envelope):
            return False
        if not _check_cache_mtimes(self_obj, cached):
            return False
        tp_ok, tp = _resolve_fast_pass_tp(self_obj, cached)
        if not tp_ok:
            return False
        return _verify_tp_delta_window(tp, None, cached, now, tp_max_age, tail_limit)
    except (OSError, ValueError, TypeError, OverflowError):
        return False


def save_state(self_obj: Any, report: Dict[str, Any]) -> None:
    """Salva atomicamente una copia immutabile dello stato in memoria e in state_file."""
    try:
        from . import constants as _consts

        report_to_save = copy.deepcopy(report)
        report_to_save["timestamp_epoch"] = time.time()
        report_to_save["workspace_root"] = str(self_obj.workspace_root)
        report_to_save["conversation_id"] = self_obj.conversation_id
        report_to_save["active_profile"] = self_obj.model_profile
        self_obj._last_root_mtime = self_obj._get_root_mtime()
        report_to_save["root_mtime"] = self_obj._last_root_mtime
        report_to_save["staging_mtime"] = self_obj._get_staging_mtime()
        report_to_save["root_hygiene_violations"] = list(self_obj._last_root_violations)
        report_to_save["root_hygiene"] = copy.deepcopy(
            report.get("checks", {}).get("project_isolation", {})
        )
        report_to_save["cached_latest_user_prompt"] = self_obj._last_detected_user_prompt
        report_to_save["latest_user_prompt"] = self_obj._last_detected_user_prompt
        report_to_save["explicit_prompt_used"] = self_obj.explicit_prompt is not None

        staging_baseline = (
            self_obj.workspace_root / ".staging" / "nk_tracking" / "quality_baseline.json"
        )
        prod_baseline = self_obj.workspace_root / "nk_tracking" / "quality_baseline.json"
        for b_cand in (staging_baseline, prod_baseline):
            try:
                bst = os.stat(b_cand)
                report_to_save["baseline_stat"] = [str(b_cand), bst.st_mtime_ns, bst.st_size]
                break
            except OSError:
                continue

        cs_info = report.get("checks", {}).get("context_sentry", {})
        if isinstance(cs_info, dict):
            t_path = str(cs_info.get("last_transcript_path", ""))
            t_mtime = float(cs_info.get("transcript_mtime", 0.0))
            t_size = int(cs_info.get("transcript_size", 0))
            t_steps = int(cs_info.get("step_count", 0))
            report_to_save["last_transcript_path"] = t_path
            report_to_save["last_transcript_mtime"] = t_mtime
            report_to_save["last_transcript_size"] = t_size
            report_to_save["last_step_count"] = t_steps
            report_to_save["transcript_mtime"] = t_mtime
            report_to_save["transcript_size"] = t_size

        serialized = json.dumps(report_to_save, indent=2)
        lock = _consts._get_facade_attr("_BOOTSTRAP_LOCK", _consts._BOOTSTRAP_LOCK)
        mem_key = getattr(self_obj, "_cache_mem_key", str(self_obj.workspace_root))
        with lock:
            self_obj._MEMORY_CACHE[mem_key] = copy.deepcopy(report_to_save)
            self_obj._atomic_write_json(self_obj.state_file, serialized)
    except (OSError, ValueError, TypeError, RuntimeError):
        return


def _unlink_if_stale_temp_entry(entry: os.DirEntry[str], now_ts: float, ttl_seconds: float) -> int:
    """Elimina un singolo file .tmp/.bak piu vecchio di ttl_seconds restituendo 1 o 0."""
    if not entry.is_file(follow_symlinks=False) or not entry.name.endswith((".tmp", ".bak")):
        return 0
    try:
        if (now_ts - entry.stat().st_mtime) > ttl_seconds:
            Path(entry.path).unlink(missing_ok=True)
            return 1
    except OSError:
        pass
    return 0


def cleanup_orphan_root_temp_files(self_obj: Any, ttl_seconds: float = 60.0) -> int:
    """Bonifica .tmp/.bak orfani nella root solo senza WAL attivi e con mutex L1 non-bloccante."""
    from .wal_hygiene import release_2pc_mutex, try_acquire_2pc_mutex_nonblocking

    repo_root = Path(getattr(self_obj, "repo_root", self_obj.workspace_root)).resolve()
    if has_scoped_active_wal([repo_root]):
        return 0
    acq_fn = getattr(
        self_obj, "_try_acquire_2pc_mutex_nonblocking", try_acquire_2pc_mutex_nonblocking
    )
    rel_fn = getattr(self_obj, "_release_2pc_mutex", release_2pc_mutex)
    mutex_handle = acq_fn(repo_root)
    if mutex_handle is None or not is_win32_handle_valid(mutex_handle):
        return 0
    removed = 0
    now_ts = time.time()
    try:
        with os.scandir(repo_root) as it:
            for entry in it:
                removed += _unlink_if_stale_temp_entry(entry, now_ts, ttl_seconds)
    except OSError:
        pass
    finally:
        rel_fn(mutex_handle)
    return removed


def get_staging_mtime(self_obj: Any) -> float:
    """Restituisce il timestamp st_mtime di .staging/ in O(1) con memoizzazione per turno."""
    if self_obj._cached_staging_mtime is not None:
        return self_obj._cached_staging_mtime
    staging_dir = self_obj.workspace_root / ".staging"
    try:
        self_obj._cached_staging_mtime = float(os.stat(staging_dir).st_mtime)
    except OSError:
        self_obj._cached_staging_mtime = 0.0
    return self_obj._cached_staging_mtime


def _scan_dir_entry_has_payload(cur_dir: str, stg_str: str, stack: List[str]) -> bool:
    """Ispeziona una directory in .staging/ e accoda sottodirectory saltando lanes/ top-level."""
    is_top = cur_dir == stg_str
    try:
        with os.scandir(cur_dir) as it:
            entries = list(it)
    except OSError:
        return False
    for entry in entries:
        if is_top and is_lane_container_entry((entry.name,)):
            continue
        if entry.is_file(follow_symlinks=False) and entry.name != ".gitkeep":
            return True
        if entry.is_dir(follow_symlinks=False):
            stack.append(entry.path)
    return False


def _dir_has_non_gitkeep_files(staging_dir: Path) -> bool:
    """Scansiona .staging/ saltando .gitkeep e il contenitore lanes/ top-level."""
    stg_str = str(staging_dir)
    stack: List[str] = [stg_str]
    while stack:
        if _scan_dir_entry_has_payload(stack.pop(), stg_str, stack):
            return True
    return False


def is_staging_dirty(self_obj: Any, cached: Optional[Dict[str, Any]] = None) -> bool:
    """Restituisce True se .staging/ contiene almeno un file oltre a .gitkeep e lanes/."""
    curr_stg_mtime = self_obj._get_staging_mtime()
    if curr_stg_mtime <= 0.0:
        return False
    if (
        cached is not None
        and cached.get("staging_mtime") is not None
        and float(cached["staging_mtime"]) == curr_stg_mtime
        and "staging_dirty_warning" in cached
    ):
        return bool(cached["staging_dirty_warning"])
    return _dir_has_non_gitkeep_files(self_obj.workspace_root / ".staging")


def get_root_mtime(self_obj: Any) -> float:
    """Restituisce il timestamp massimo di modifica tra radice e percorsi critici del workspace."""
    if self_obj._cached_root_mtime is not None:
        return self_obj._cached_root_mtime
    from . import constants as _consts

    max_mtime = 0.0
    hub_root = _consts._get_facade_attr("HUB_ROOT", _consts.HUB_ROOT)
    is_hub = self_obj.workspace_root == hub_root
    wal_cand = self_obj.workspace_root / ".wal"
    try:
        mt_wal = float(os.stat(wal_cand).st_mtime)
        self_obj._wal_dir_exists = True
        max_mtime = max(max_mtime, mt_wal)
    except OSError:
        self_obj._wal_dir_exists = False

    for b_cand in (
        self_obj.workspace_root / ".staging" / "nk_tracking" / "quality_baseline.json",
        self_obj.workspace_root / "nk_tracking" / "quality_baseline.json",
    ):
        try:
            bst = os.stat(b_cand)
            if self_obj._cached_baseline_stat is None:
                self_obj._cached_baseline_stat = (b_cand, bst)
            max_mtime = max(max_mtime, float(bst.st_mtime))
            if is_hub:
                break
        except OSError:
            continue

    extra_cands = (
        (
            self_obj.workspace_root,
            self_obj.workspace_root / "scripts",
            self_obj.workspace_root / ".agents",
        )
        if is_hub
        else (
            self_obj.workspace_root,
            self_obj.workspace_root / "scripts",
            self_obj.workspace_root / ".agents",
            self_obj.workspace_root / "src_app",
        )
    )
    for path_cand in extra_cands:
        try:
            max_mtime = max(max_mtime, float(os.stat(path_cand).st_mtime))
        except OSError:
            continue
    self_obj._cached_root_mtime = max_mtime
    return max_mtime


def _is_root_stray_file(fname: str, is_hub_root: bool) -> bool:
    if fname.startswith(".") or fname.startswith("quality_baseline.json."):
        return False
    if fname.endswith((".tmp", ".bak")):
        return True
    return fname.endswith(".py") and (is_hub_root or fname not in ("conftest.py", "setup.py"))


def has_root_file_pollution_quick(self_obj: Any, is_hub_root: bool) -> bool:
    """Verifica rapidamente la presenza di file .py, .tmp o .bak estranei nella root."""
    try:
        with os.scandir(self_obj.workspace_root) as it:
            return any(
                entry.is_file(follow_symlinks=False)
                and _is_root_stray_file(entry.name, is_hub_root)
                for entry in it
            )
    except OSError:
        return False


def _cached_root_hygiene_result(
    self_obj: Any,
    cached: Optional[Dict[str, Any]],
    curr_mtime: float,
    fast_ttl: float,
    staging_dirty: bool,
) -> Optional[Dict[str, Any]]:
    if cached is None:
        cached = self_obj._load_fast_cache()
    if (
        cached is None
        or cached.get("root_mtime") != curr_mtime
        or (time.time() - float(cached.get("timestamp_epoch", 0.0))) > fast_ttl
    ):
        return None
    detected_cached = list(cached.get("root_hygiene_violations", []))
    self_obj._last_root_mtime = curr_mtime
    self_obj._last_root_violations = detected_cached
    passed_cached = len(detected_cached) == 0
    return {
        "passed": passed_cached,
        "status": "PASS" if passed_cached else "FAIL",
        "root_mtime": curr_mtime,
        "staging_dirty_warning": staging_dirty,
        "violations": detected_cached,
        "details": "Workspace root isolated."
        if passed_cached
        else f"Pollution detected in: {detected_cached}",
    }


def _scan_forbidden_root_dirs(dir_check_root: Path, forbidden_dirs: tuple[str, ...]) -> List[str]:
    detected: List[str] = []
    try:
        with os.scandir(dir_check_root) as it:
            for entry in it:
                if (
                    entry.is_dir(follow_symlinks=False)
                    and entry.name in forbidden_dirs
                    and any(Path(entry.path).iterdir())
                ):
                    detected.append(entry.name)
        return detected
    except OSError:
        return [
            d
            for d in forbidden_dirs
            if (dir_check_root / d).exists() and any((dir_check_root / d).iterdir())
        ]


def _scan_root_stray_files(workspace_root: Path, is_hub_root: bool) -> List[str]:
    detected: List[str] = []
    try:
        with os.scandir(workspace_root) as it:
            for entry in it:
                if entry.is_file(follow_symlinks=False) and _is_root_stray_file(
                    entry.name, is_hub_root
                ):
                    detected.append(entry.name)
        return detected
    except OSError:
        for ext_pat in ("*.py", "*.tmp", "*.bak"):
            for root_f in workspace_root.glob(ext_pat):
                if _is_root_stray_file(root_f.name, is_hub_root):
                    detected.append(root_f.name)
        return detected


def check_root_hygiene(
    self_obj: Any,
    use_fast_cache: bool = False,
    cached: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Verifica l'assenza di cartelle applicative o file .py, .tmp, .bak estranei nella radice."""
    hub_root = _consts._get_facade_attr("HUB_ROOT", _consts.HUB_ROOT)
    fast_ttl = float(
        _consts._get_facade_attr("FAST_CACHE_TTL_SECONDS", _consts.FAST_CACHE_TTL_SECONDS)
    )
    is_hub_root = self_obj.workspace_root.resolve() == hub_root
    staging_dirty = self_obj._is_staging_dirty(cached=cached if use_fast_cache else None)
    curr_mtime = (
        self_obj._last_root_mtime
        if (use_fast_cache and self_obj._last_root_mtime > 0.0)
        else self_obj._get_root_mtime()
    )
    if use_fast_cache and not self_obj._has_root_file_pollution_quick(is_hub_root):
        if (
            hit := _cached_root_hygiene_result(
                self_obj, cached, curr_mtime, fast_ttl, staging_dirty
            )
        ) is not None:
            return hit
    forbidden_dirs = ("src_app", "app", "src")
    dir_check_root = self_obj.workspace_root if is_hub_root else hub_root
    detected_dirs = _scan_forbidden_root_dirs(dir_check_root, forbidden_dirs)
    detected_files = _scan_root_stray_files(self_obj.workspace_root, is_hub_root)
    detected = [d for d in forbidden_dirs if d in detected_dirs] + sorted(detected_files)
    self_obj._last_root_mtime = curr_mtime
    self_obj._last_root_violations = detected
    passed = len(detected) == 0
    return {
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "root_mtime": curr_mtime,
        "is_external_project": not is_hub_root,
        "staging_dirty_warning": staging_dirty,
        "violations": detected,
        "details": "Workspace root isolated." if passed else f"Pollution detected in: {detected}",
    }
