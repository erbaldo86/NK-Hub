#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gestione mutex canonico 2PC, bonifica/quarantena WAL e integrita session_anchor.jsonl."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from ..nk_common import nvme_storage_guards as _nk_mutex
from ..nk_common.io import atomic_write_text, is_reparse_entry, is_reparse_stat
from ..nk_common.nvme_base_cache import safe_rmtree
from ..nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    get_named_mutex_name,
    get_repo_batch_mutex_name,
)
from ..nk_common.transcript_guards import wal_bucket_hash
from . import constants as _consts

_WAL_JSON_EXC = (OSError, json.JSONDecodeError, ValueError, TypeError)
_MAX_TEMP_WAL_BUCKETS_SCAN: int = 256
_MAX_TEMP_WAL_SCAN_SEC: float = 0.35
_EMPTY_WAL_BUCKET_GRACE_SEC: float = 60.0


def _entry_is_reparse_fast(entry: os.DirEntry[str]) -> bool:
    """Rileva symlink/reparse da DirEntry.stat() senza una seconda lstat su path."""
    try:
        return is_reparse_stat(entry.stat(follow_symlinks=False))
    except OSError:
        return True


def _try_prune_empty_bucket(bucket_path: str, mtime: float, now: float, grace_sec: float) -> bool:
    """Rimuove un bucket WAL vuoto scaduto senza errori se occupato o non vuoto."""
    if (now - mtime) <= grace_sec:
        return False
    try:
        os.rmdir(bucket_path)
        return True
    except OSError:
        return False


def _dir_has_wal_entries(scan_dir: Path) -> bool:
    if is_reparse_entry(scan_dir) or not scan_dir.is_dir():
        return False
    try:
        with os.scandir(scan_dir) as it:
            for entry in it:
                if entry.name == "quarantine" and entry.is_dir(follow_symlinks=False):
                    continue
                if is_reparse_entry(Path(entry.path)):
                    continue
                if entry.is_file(follow_symlinks=False) and (
                    entry.name.endswith((".wal", ".wal_2pc.jsonl")) or ".wal_tmp" in entry.name
                ):
                    return True
    except OSError:
        return False
    return False


def has_actionable_wal_entries(self_obj: Any) -> bool:
    """Verifica rapidamente se .wal o %TEMP%/nk_2pc_wal/{ws_hash,scripts_hash} hanno voci WAL."""
    ws_resolved = self_obj.workspace_root.resolve()
    temp_wal_base = Path(tempfile.gettempdir()) / "nk_2pc_wal"
    scan_dirs = (
        self_obj.workspace_root / ".wal",
        temp_wal_base / wal_bucket_hash(ws_resolved),
        temp_wal_base / wal_bucket_hash(ws_resolved / "scripts"),
    )
    found = any(_dir_has_wal_entries(cand) for cand in scan_dirs)
    self_obj._wal_dir_exists = (self_obj.workspace_root / ".wal").is_dir()
    return found


_POSIX_2PC_HANDLES: Dict[int, FailClosedNamedMutex] = {}
_WIN32_2PC_NAMES: Dict[int, str] = {}


def _acquire_posix_2pc_nonblocking(global_name: str) -> Optional[int]:
    """Acquisisce in modo non bloccante il lock file POSIX canonico via FailClosedNamedMutex."""
    if _nk_mutex._fcntl is None:
        return -1
    mtx = FailClosedNamedMutex(global_name, wait_ms=0)
    try:
        mtx.acquire()
    except TimeoutError as exc:
        return None if (exc.__cause__ is None or isinstance(exc.__cause__, BlockingIOError)) else -1
    except OSError:
        return -1
    with _nk_mutex._POSIX_LOCKS_GUARD:
        _POSIX_2PC_HANDLES[hid := id(mtx)] = mtx
    return hid


def _release_posix_2pc_handle(handle: int) -> None:
    """Rilascia e chiude l'handle POSIX mappato da _acquire_posix_2pc_nonblocking."""
    with _nk_mutex._POSIX_LOCKS_GUARD:
        mtx = _POSIX_2PC_HANDLES.pop(handle, None)
    if mtx is not None:
        mtx.release()


def try_acquire_2pc_mutex_nonblocking(root: Optional[Path] = None) -> Optional[int]:
    """Tenta acquisizione non bloccante del mutex Global\\NK_RepoBatchLock_<sha256[:16]>."""
    global_name = _consts.get_canonical_repo_batch_mutex_name(
        Path(root).resolve()
        if root is not None
        else _consts._get_facade_attr("HUB_ROOT", _consts.HUB_ROOT)
    )
    if sys.platform != "win32":
        return _acquire_posix_2pc_nonblocking(global_name)
    if (k32 := _consts._get_win32_k32()) is None:
        return -1
    hid = _nk_mutex.try_acquire_mutex_nonblocking(global_name, k32=k32)
    if hid is not None and hid > 0:
        _nk_mutex.register_held_mutex(global_name)
        with _nk_mutex._POSIX_LOCKS_GUARD:
            _WIN32_2PC_NAMES[hid] = global_name
    return hid


def release_2pc_mutex(handle: Optional[int]) -> None:
    """Rilascia e chiude l'handle del mutex 2PC Win32 o POSIX se acquisito."""
    if handle is None or handle <= 0:
        return
    if sys.platform != "win32":
        return _release_posix_2pc_handle(handle)
    with _nk_mutex._POSIX_LOCKS_GUARD:
        m_name = _WIN32_2PC_NAMES.pop(handle, None)
    if (k32 := _consts._get_win32_k32()) is not None:
        _nk_mutex.release_win32_mutex(handle, k32=k32)
    if m_name is not None:
        _nk_mutex.unregister_held_mutex(m_name)


def inspect_wal_state(wal_file: Path) -> str:
    """Classifica monotonicamente un file WAL come COMMITTED, VALID_PENDING o CORRUPTED."""
    try:
        raw_bytes = wal_file.read_bytes()
    except Exception:
        return "CORRUPTED"
    try:
        raw = raw_bytes.decode("utf-8").strip()
    except UnicodeDecodeError:
        return "CORRUPTED"
    if not raw:
        return "CORRUPTED"

    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            if str(parsed.get("state", "")).strip().upper() == "COMMITTED":
                return "COMMITTED"
            return "VALID_PENDING"
        return "CORRUPTED"
    except Exception:
        pass

    valid_dicts = 0
    last_state = ""
    for line in raw.splitlines():
        line_s = line.strip()
        if not line_s:
            continue
        try:
            rec = json.loads(line_s)
        except Exception:
            return "CORRUPTED"
        if not isinstance(rec, dict):
            return "CORRUPTED"
        valid_dicts += 1
        last_state = str(rec.get("state", "")).strip().upper()
    if valid_dicts == 0:
        return "CORRUPTED"
    return "COMMITTED" if last_state == "COMMITTED" else "VALID_PENDING"


def quarantine_corrupted_wal(self_obj: Any, wal_file: Path) -> Optional[Path]:
    """Sposta un file .wal corrotto in <workspace_root>/.wal/quarantine/ senza cancellarlo."""
    try:
        quarantine_dir = self_obj.workspace_root / ".wal" / "quarantine"
        quarantine_dir.mkdir(parents=True, exist_ok=True)
        dest = quarantine_dir / wal_file.name
        if dest.exists():
            dest = quarantine_dir / f"{wal_file.stem}.{int(time.time() * 1000)}{wal_file.suffix}"
        try:
            os.replace(str(wal_file), str(dest))
        except OSError:
            import shutil

            shutil.move(str(wal_file), str(dest))
        return dest
    except Exception:
        return None


def _wal_targets_workspace(wal_path: Path, ws_real: Path) -> bool:
    """Verifica se un file WAL in temp appartiene a un target interno al workspace."""
    try:
        raw = wal_path.read_text(encoding="utf-8-sig")
        data = json.loads(raw)
        if not isinstance(data, dict):
            return False
        raw_tgt = str(data.get("target_path", "")).strip()
        if not raw_tgt:
            return False
        tgt_real = Path(os.path.realpath(raw_tgt))
        return tgt_real == ws_real or ws_real in tgt_real.parents
    except Exception:
        return False


def _is_scannable_temp_bucket(sub_entry: os.DirEntry[str], skip: Set[str]) -> bool:
    if not sub_entry.is_dir(follow_symlinks=False) or sub_entry.name.lower() == "quarantine":
        return False
    return sub_entry.name.lower() not in skip and not _entry_is_reparse_fast(sub_entry)


def _collect_temp_bucket_wals(
    temp_wal_base: Path,
    ws_real: Path,
    seen_wals: set[Path],
    discovered_wals: List[tuple[Path, float]],
    *,
    skip_names: Optional[Set[str]] = None,
    max_buckets: int = _MAX_TEMP_WAL_BUCKETS_SCAN,
    max_seconds: float = _MAX_TEMP_WAL_SCAN_SEC,
) -> int:
    if not temp_wal_base.is_dir() or is_reparse_entry(temp_wal_base):
        return 0
    deadline, now, skip, scanned = (
        time.perf_counter() + max(0.05, float(max_seconds)),
        time.time(),
        skip_names or set(),
        0,
    )
    try:
        with os.scandir(temp_wal_base) as sub_it:
            for sub_entry in sub_it:
                if not _is_scannable_temp_bucket(sub_entry, skip):
                    continue
                if scanned >= max_buckets or time.perf_counter() >= deadline:
                    break
                scanned += 1
                b_mt = float(sub_entry.stat(follow_symlinks=False).st_mtime)
                _scan_bucket_dir(
                    sub_entry.path, ws_real, seen_wals, discovered_wals, bucket_mtime=b_mt, now=now
                )
    except OSError:
        return scanned
    return scanned


def _collect_bucket_wal_entry(
    w_entry: os.DirEntry[str],
    ws_real: Path,
    seen_wals: set[Path],
    discovered_wals: List[tuple[Path, float]],
) -> None:
    if not w_entry.is_file(follow_symlinks=False) or not w_entry.name.endswith(
        (".wal", ".wal_2pc.jsonl")
    ):
        return
    wpath = Path(w_entry.path)
    if (
        not _entry_is_reparse_fast(w_entry)
        and wpath not in seen_wals
        and _wal_targets_workspace(wpath, ws_real)
    ):
        seen_wals.add(wpath)
        discovered_wals.append((wpath, w_entry.stat().st_mtime))


def _scan_bucket_dir(
    bucket_path: str,
    ws_real: Path,
    seen_wals: set[Path],
    discovered_wals: List[tuple[Path, float]],
    *,
    bucket_mtime: float = 0.0,
    now: float = 0.0,
) -> None:
    had_entry = False
    try:
        with os.scandir(bucket_path) as w_it:
            for w_entry in w_it:
                had_entry = True
                _collect_bucket_wal_entry(w_entry, ws_real, seen_wals, discovered_wals)
    except OSError:
        return
    if not had_entry and now > 0.0:
        _try_prune_empty_bucket(bucket_path, bucket_mtime, now, _EMPTY_WAL_BUCKET_GRACE_SEC)


def _scan_candidate_wal_dir(
    cdir: Path,
    quarantine_dir: Path,
    seen_wals: set[Path],
    discovered_wals: List[tuple[Path, float]],
) -> None:
    if is_reparse_entry(cdir):
        return
    try:
        with os.scandir(cdir) as it:
            for entry in it:
                if not entry.is_file(follow_symlinks=False):
                    continue
                fname = entry.name
                if not (fname.endswith((".wal", ".wal_2pc.jsonl")) or ".wal_tmp" in fname):
                    continue
                wpath = Path(entry.path)
                if is_reparse_entry(wpath) or wpath.parent.resolve() == quarantine_dir:
                    continue
                seen_wals.add(wpath)
                discovered_wals.append((wpath, entry.stat().st_mtime))
    except OSError:
        pass


def _unlink_stale_wal_file(wal_file: Path, temp_wal_base: Path) -> int:
    wal_file.unlink(missing_ok=True)
    if temp_wal_base in wal_file.parents:
        _try_prune_empty_bucket(str(wal_file.parent), 0.0, 1.0, 0.0)
    return 1


def _handle_single_wal_entry(
    self_obj: Any,
    wal_file: Path,
    age: float,
    temp_wal_base: Path,
    ttl_seconds: float,
) -> Tuple[int, Optional[str]]:
    """Valuta un singolo file WAL: restituisce (purged_delta, quarantined_path_or_none)."""
    if ".wal_tmp" in wal_file.name:
        if age > ttl_seconds:
            return _unlink_stale_wal_file(wal_file, temp_wal_base), None
        return 0, None
    w_state = self_obj._inspect_wal_state(wal_file)
    if w_state == "CORRUPTED":
        q_dest = self_obj._quarantine_corrupted_wal(wal_file)
        return 0, (str(q_dest) if q_dest is not None else None)
    if w_state == "COMMITTED" or age <= ttl_seconds:
        return 0, None
    return _unlink_stale_wal_file(wal_file, temp_wal_base), None


def _process_discovered_wals(
    self_obj: Any,
    discovered_wals: List[tuple[Path, float]],
    temp_wal_base: Path,
    ttl_seconds: float,
) -> Tuple[int, int, List[str]]:
    purged = 0
    quarantined = 0
    quarantined_paths: List[str] = []
    now = time.time()
    for wal_file, mtime in discovered_wals:
        if not wal_file.exists():
            continue
        p_delta, q_path = _handle_single_wal_entry(
            self_obj, wal_file, now - mtime, temp_wal_base, ttl_seconds
        )
        purged += p_delta
        if q_path is not None:
            quarantined += 1
            quarantined_paths.append(q_path)
    return purged, quarantined, quarantined_paths


def purge_stale_wal_files(self_obj: Any, ttl_seconds: float = 60.0) -> Dict[str, Any]:
    """Bonifica i file WAL scaduti e sposta i .wal corrotti in .wal/quarantine/ sotto mutex 2PC."""
    ws_resolved = self_obj.workspace_root.resolve()
    ws_real = Path(os.path.realpath(str(ws_resolved)))
    temp_wal_base = Path(tempfile.gettempdir()) / "nk_2pc_wal"
    quarantine_dir = ws_resolved / ".wal" / "quarantine"
    ws_bucket, scripts_bucket = (
        wal_bucket_hash(ws_resolved),
        wal_bucket_hash(ws_resolved / "scripts"),
    )
    candidate_dirs = (
        self_obj.workspace_root,
        self_obj.workspace_root / ".staging",
        self_obj.workspace_root / ".wal",
        self_obj.workspace_root / "scripts" / ".wal",
        self_obj.workspace_root / "nk_tracking",
        self_obj.workspace_root / "nk_tracking" / ".wal",
        temp_wal_base / ws_bucket,
        temp_wal_base / scripts_bucket,
    )
    discovered_wals: List[tuple[Path, float]] = []
    seen_wals: set[Path] = set()
    for cdir in candidate_dirs:
        _scan_candidate_wal_dir(cdir, quarantine_dir, seen_wals, discovered_wals)
    _collect_temp_bucket_wals(
        temp_wal_base,
        ws_real,
        seen_wals,
        discovered_wals,
        skip_names={ws_bucket.lower(), scripts_bucket.lower()},
    )

    if not discovered_wals:
        return {
            "passed": True,
            "status": "PASS",
            "stale_wals_purged": 0,
            "corrupted_wals_quarantined": 0,
        }

    mutex_handle = self_obj._try_acquire_2pc_mutex_nonblocking(self_obj.workspace_root)
    if mutex_handle is None or not _nk_mutex.is_win32_handle_valid(mutex_handle):
        is_busy = mutex_handle is None
        return {
            "passed": True,
            "status": "PASS",
            "stale_wals_purged": 0,
            "corrupted_wals_quarantined": 0,
            "mutex_busy": is_busy,
            "mutex_error": not is_busy,
            "details": (
                "2PC mutex active; WAL purge deferred."
                if is_busy
                else "2PC mutex unavailable on Win32; WAL purge skipped fail-closed."
            ),
        }

    try:
        purged, quarantined, quarantined_paths = _process_discovered_wals(
            self_obj, discovered_wals, temp_wal_base, ttl_seconds
        )
    finally:
        self_obj._release_2pc_mutex(mutex_handle)

    if purged > 0 or quarantined > 0:
        self_obj._cached_root_mtime = None
    res: Dict[str, Any] = {
        "passed": True,
        "status": "PASS",
        "stale_wals_purged": purged,
        "corrupted_wals_quarantined": quarantined,
    }
    if quarantined_paths:
        res["quarantined_files"] = quarantined_paths
    return res


def safe_remove_dir(dir_path: Path) -> bool:
    """Rimuove un albero di directory scollegando prima junction e reparse point."""
    return safe_rmtree(dir_path)


def safe_remove_file(file_path: Path) -> bool:
    """Rimuove un singolo file gestendo gli attributi readonly su Windows."""
    if not file_path.exists():
        return True
    try:
        os.chmod(file_path, stat.S_IWRITE)
        file_path.unlink()
        return True
    except OSError:
        return not file_path.exists()


def canonical_wal_directories(workspace_root: Path) -> Tuple[Path, ...]:
    """Restituisce l'elenco chiuso delle directory .wal canoniche."""
    return (
        workspace_root / ".wal",
        workspace_root / "scripts" / ".wal",
        workspace_root / "scripts" / "schemas" / ".wal",
        workspace_root / "tests" / ".wal",
        workspace_root / "nk_genome" / ".wal",
        workspace_root / "nk_tracking" / ".wal",
        workspace_root / ".agents" / ".wal",
        workspace_root / ".staging" / ".wal",
    )


def is_wal_filename(fname: str) -> bool:
    """True se il nome appartiene a un file WAL."""
    return fname.endswith(".wal") or fname.endswith(".wal_2pc.jsonl") or ".wal_tmp" in fname


def is_committed_wal(wal_file: Path) -> bool:
    """True solo se l'ultimo record valido del file WAL e COMMITTED."""
    try:
        raw = wal_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return False
    if not raw:
        return False
    try:
        obj = json.loads(raw)
        return isinstance(obj, dict) and str(obj.get("state", "")).strip().upper() == "COMMITTED"
    except _WAL_JSON_EXC:
        obj = None
    for ln in reversed(raw.splitlines()):
        if not (ln_s := ln.strip()):
            continue
        try:
            rec = json.loads(ln_s)
        except _WAL_JSON_EXC:
            return False
        return isinstance(rec, dict) and str(rec.get("state", "")).strip().upper() == "COMMITTED"
    return False


def _collect_dir_wal_files(
    checker: Any,
    target_dir: Path,
    quarantine_dir: Optional[Path],
    seen: Set[Path],
    out: List[Path],
) -> None:
    try:
        with os.scandir(target_dir) as it:
            for entry in it:
                fpath = Path(entry.path)
                if entry.is_dir(follow_symlinks=False) or not entry.is_file(follow_symlinks=False):
                    continue
                if not checker._is_wal_filename(entry.name) or is_reparse_entry(fpath):
                    continue
                if quarantine_dir is not None and fpath.parent.resolve() == quarantine_dir:
                    continue
                if fpath not in seen:
                    seen.add(fpath)
                    out.append(fpath)
    except OSError:
        return


def scan_workspace_once(checker: Any) -> Tuple[List[Path], List[Path], List[Path]]:
    """Scansiona con os.scandir piatto solo le directory .wal canoniche."""
    if checker._cached_walk is not None:
        return checker._cached_walk
    wal_files: List[Path] = []
    wal_dirs: List[Path] = []
    seen: Set[Path] = set()
    quarantine_dir = (checker.workspace_root / ".wal" / "quarantine").resolve()
    for wdir in checker._canonical_wal_directories():
        if wdir.exists() and wdir.is_dir() and not is_reparse_entry(wdir):
            wal_dirs.append(wdir)
            _collect_dir_wal_files(checker, wdir, quarantine_dir, seen, wal_files)
    for shallow_dir in (
        checker.workspace_root,
        checker.workspace_root / ".staging",
        checker.tracking_dir,
    ):
        if shallow_dir.exists() and shallow_dir.is_dir() and not is_reparse_entry(shallow_dir):
            _collect_dir_wal_files(checker, shallow_dir, None, seen, wal_files)
    checker._cached_walk = ([], wal_files, wal_dirs)
    return checker._cached_walk


def _is_stale_uncommitted_wal(
    checker: Any, f_path: Path, quarantine_dir: Path, now: float, ttl_seconds: float
) -> bool:
    try:
        if (
            is_reparse_entry(f_path)
            or f_path.parent.resolve() == quarantine_dir
            or not f_path.exists()
        ):
            return False
        return (now - f_path.stat().st_mtime) > ttl_seconds and not checker._is_committed_wal(
            f_path
        )
    except OSError:
        return False


def _quarantine_or_remove_wal(
    wf: Path, quarantine_dir: Path, can_q: bool, stamp_ns: int, idx: int
) -> Tuple[bool, bool]:
    if can_q:
        try:
            dest = quarantine_dir / f"{wf.name}.{stamp_ns}_{idx}.quarantine"
            while dest.exists():
                idx += 1
                dest = quarantine_dir / f"{wf.name}.{stamp_ns}_{idx}.quarantine"
            os.replace(wf, dest)
            return True, True
        except OSError:
            pass
    return safe_remove_file(wf), False


def _ensure_wal_quarantine(root_wal_dir: Path, quarantine_dir: Path, has_stale: bool) -> bool:
    if not has_stale or is_reparse_entry(root_wal_dir) or is_reparse_entry(quarantine_dir):
        return False
    try:
        quarantine_dir.mkdir(parents=True, exist_ok=True)
        return quarantine_dir.is_dir() and not is_reparse_entry(quarantine_dir)
    except OSError:
        return False


def _purge_stale_wal_batch(
    checker: Any,
    root_wal_dir: Path,
    quarantine_dir: Path,
    stale: List[Path],
    stale_wal_dirs: List[Path],
) -> Tuple[int, int]:
    purged, quarantined = 0, 0
    with FailClosedNamedMutex(get_repo_batch_mutex_name(checker.workspace_root), wait_ms=3000):
        can_q = _ensure_wal_quarantine(root_wal_dir, quarantine_dir, bool(stale))
        stamp_ns = time.time_ns()
        for idx, wf in enumerate(stale):
            ok, did_q = _quarantine_or_remove_wal(wf, quarantine_dir, can_q, stamp_ns, idx)
            purged += int(ok)
            quarantined += int(ok and did_q)
        for wd in stale_wal_dirs:
            try:
                if (
                    not is_reparse_entry(wd)
                    and wd.resolve() != root_wal_dir
                    and wd.exists()
                    and not any(wd.iterdir())
                ):
                    safe_remove_dir(wd)
            except OSError:
                continue
    return purged, quarantined


def check_and_purge_stale_wals(
    checker: Any, auto_fix: bool, ttl_seconds: float = 60.0
) -> Dict[str, Any]:
    """Scansiona le directory .wal canoniche e mette in quarantena i WAL scaduti sotto mutex L1."""
    now = time.time()
    root_wal_dir = (checker.workspace_root / ".wal").resolve()
    quarantine_dir = (root_wal_dir / "quarantine").resolve()
    _, wal_candidates, stale_wal_dirs = checker._scan_workspace_once()
    stale = [
        fp
        for fp in wal_candidates
        if _is_stale_uncommitted_wal(checker, fp, quarantine_dir, now, ttl_seconds)
    ]
    purged, quarantined = (0, 0)
    if auto_fix and (stale or stale_wal_dirs):
        purged, quarantined = _purge_stale_wal_batch(
            checker, root_wal_dir, quarantine_dir, stale, stale_wal_dirs
        )
    return {
        "passed": True if auto_fix else (len(stale) == 0),
        "ttl_seconds": ttl_seconds,
        "stale_wals_detected": len(stale),
        "purged_count": purged,
        "quarantined_count": quarantined,
    }


def _write_anchor_atomic(anchor_path: Path, text: str, workspace_root: Path) -> None:
    h_mtx = get_named_mutex_name(workspace_root.resolve(), "Global\\NK_HandoffState", chars=16)
    f_mtx = get_named_mutex_name(anchor_path.resolve(), "Global\\NK_FileLock", chars=64)
    with FailClosedNamedMutex(h_mtx, wait_ms=2000), FailClosedNamedMutex(f_mtx, wait_ms=2000):
        ok, err = atomic_write_text(anchor_path, text)
        if not ok:
            raise OSError(err or f"Atomic write failed for {anchor_path}")


def _validate_anchor_jsonl(checker: Any, auto_fix: bool) -> Tuple[bool, List[str]]:
    valid: List[str] = []
    seen: Set[str] = set()
    had_invalid = False
    try:
        lines = checker.anchor_file.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        return False, [f"Error reading session_anchor.jsonl: {exc}"]
    for line in lines:
        s = line.strip()
        if not s or s in seen:
            had_invalid = True
            continue
        try:
            json.loads(s)
            seen.add(s)
            valid.append(s)
        except json.JSONDecodeError:
            had_invalid = True
    if not had_invalid:
        return True, []
    if auto_fix and valid:
        _write_anchor_atomic(checker.anchor_file, "\n".join(valid) + "\n", checker.workspace_root)
        return True, ["Sanitized session_anchor.jsonl."]
    msg = (
        "session_anchor.jsonl contains corrupted JSONL."
        if not valid
        else "session_anchor.jsonl contains corrupted or duplicate JSONL entries."
    )
    return False, [msg]


def check_ssot_anchor(checker: Any, auto_fix: bool) -> Dict[str, Any]:
    """Verifica esistenza e validita JSONL di session_anchor.jsonl."""
    passed, details = True, []
    if not checker.anchor_file.exists():
        if auto_fix:
            checker.anchor_file.parent.mkdir(parents=True, exist_ok=True)
            entry = {
                "event": "PREFLIGHT_HEALTH_CHECK_INITIALIZED",
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "status": "INITIALIZED",
            }
            _write_anchor_atomic(
                checker.anchor_file, json.dumps(entry) + "\n", checker.workspace_root
            )
            details.append("Created canonical session_anchor.jsonl.")
        else:
            passed, details = False, ["Canonical session_anchor.jsonl is missing."]
    else:
        passed, d_lines = _validate_anchor_jsonl(checker, auto_fix)
        details.extend(d_lines)
    rogue = checker.workspace_root / "session_anchor.jsonl"
    if rogue.exists():
        if auto_fix:
            safe_remove_file(rogue)
            details.append("Removed duplicate session_anchor.jsonl from workspace root.")
        else:
            passed = False
            details.append("Rogue session_anchor.jsonl found in workspace root.")
    return {"passed": passed, "canonical_path": str(checker.anchor_file), "details": details}
