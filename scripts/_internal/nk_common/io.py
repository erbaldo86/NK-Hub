# -*- coding: utf-8 -*-
# [ROLE]: Atomic Win32/POSIX file I/O, MoveFileExW replace, staging SHA-256, and reparse guards.
"""Operazioni atomiche I/O Win32/POSIX, MoveFileExW, hash manifest staging e reparse guard."""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import shutil
import stat
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Type, Union

_RETRY_WINERRORS = frozenset((5, 32, 33))
_RETRY_ERRNOS = frozenset((11, 13, 16))
_DEFAULT_IO_DELAYS: Tuple[float, ...] = (0.01, 0.02, 0.04, 0.08, 0.16)

MOVEFILE_REPLACE_EXISTING = 0x00000001
MOVEFILE_COPY_ALLOWED = 0x00000002
MOVEFILE_WRITE_THROUGH = 0x00000008

ERROR_ACCESS_DENIED = 5
ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33

_RETRY_WIN32_ERRORS = (ERROR_SHARING_VIOLATION, ERROR_ACCESS_DENIED, ERROR_LOCK_VIOLATION)
_KERNEL32_MOVE_CACHE: Any = None
_KERNEL32_UNSET: Any = object()

_MANIFEST_SKIP_SUFFIXES = frozenset({".pyc", ".pyo", ".tmp", ".bak"})
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
_NON_FAST_DIR_PARTS = frozenset({"evals", "stress", "holdout"})
_PYTESTMARK_ASSIGN_RE = re.compile(r"^\s*pytestmark\s*=\s*(\[[^\]]*\]|[^\n]+)", re.MULTILINE)
LANE_CONTAINER_DIRNAME = "lanes"
LANE_REGISTRY_FILENAME = "lane_registry.json"
_ASYNC_TEST_LINE_RE = re.compile(
    r"^\s*(?:async\s+def\s+test_|@pytest\.mark\.(?:asyncio|anyio)\b|@anyio\b)|\banyio_backend\b|pytestmark\s*=[^\n]*\b(?:asyncio|anyio)\b",
    re.MULTILINE,
)
_ASYNC_FILE_CACHE: Dict[Tuple[str, int, int], bool] = {}


def win_long_path(path: Union[str, Path]) -> Path:
    """Applica il prefisso esteso Win32 \\\\?\\ ai percorsi Windows lunghi (>= 240 char) senza
    resolve().
    """
    path_obj, raw_str = Path(path), str(Path(path))
    if os.name != "nt" or raw_str.startswith("\\\\?\\"):
        return path_obj
    resolved_str = os.path.abspath(raw_str)
    if resolved_str.startswith("\\\\?\\"):
        return Path(resolved_str)
    if len(resolved_str) >= 240 or len(raw_str) >= 240:
        if resolved_str.startswith("\\\\"):
            return Path("\\\\?\\UNC\\" + resolved_str.lstrip("\\"))
        return Path("\\\\?\\" + resolved_str)
    return path_obj


def _is_retryable_os_error(exc: OSError) -> bool:
    """Verifica se un OSError appartiene agli errori transienti Win32/POSIX ritentabili."""
    winerr = getattr(exc, "winerror", None)
    if winerr in _RETRY_WINERRORS:
        return True
    if winerr is None:
        return isinstance(exc, PermissionError) or getattr(exc, "errno", None) in _RETRY_ERRNOS
    return False


def unlink_with_retry(
    path: Union[str, Path],
    delays: Sequence[float] = (0.025, 0.025, 0.025, 0.025, 0.025),
    *,
    raise_on_error: bool = False,
) -> bool:
    """Elimina un file con retry su errori transienti Win32/POSIX."""
    target_lp = win_long_path(path)
    last_exc: Optional[OSError] = None
    for attempt in range(max(1, len(delays) + 1)):
        try:
            if not target_lp.exists() and not target_lp.is_symlink():
                return True
            target_lp.unlink(missing_ok=True)
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            last_exc = exc
            if not _is_retryable_os_error(exc) or attempt >= len(delays):
                break
            time.sleep(max(0.0, float(delays[attempt])))
    if not (target_lp.exists() or target_lp.is_symlink()):
        return True
    if raise_on_error and last_exc is not None:
        raise last_exc
    return False


def _alloc_tmp_fd(
    t_obj: Path, parent_dir: Path, reparse_check: Optional[Callable[[Path], bool]]
) -> Tuple[Optional[int], Optional[Path], Optional[Path], Optional[str]]:
    open_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    for _ in range(4):
        cand_obj = (
            parent_dir / f".{t_obj.name}.tmp.{os.getpid()}.{time.time_ns()}.{uuid.uuid4().hex[:6]}"
        )
        if reparse_check is not None and reparse_check(cand_obj):
            return None, None, None, "reparse_guard"
        cand_lp = win_long_path(cand_obj)
        try:
            return os.open(str(cand_lp), open_flags, 0o600), cand_obj, cand_lp, None
        except FileExistsError:
            continue
        except OSError as exc:
            return None, None, None, f"open_tmp_error:{exc}"
    return None, None, None, "tmp_allocation_exhausted"


def _write_fd_payload(fd: int, payload: bytes, fsync_data: bool) -> None:
    try:
        view, written = memoryview(payload), 0
        while written < len(view):
            n_written = os.write(fd, view[written:])
            if n_written <= 0:
                raise OSError("Short write on temporary staging file")
            written += n_written
        if fsync_data:
            os.fsync(fd)
    finally:
        os.close(fd)


def _replace_tmp_with_retry(
    tmp_lp: Path,
    target_lp: Path,
    t_obj: Path,
    delays: Sequence[float],
    reparse_check: Optional[Callable[[Path], bool]],
) -> Tuple[bool, Optional[str]]:
    last_exc: Optional[OSError] = None
    for attempt in range(max(1, len(delays) + 1)):
        try:
            if reparse_check is not None and reparse_check(t_obj):
                return False, "reparse_guard"
            os.replace(str(tmp_lp), str(target_lp))
            return True, None
        except OSError as exc:
            last_exc = exc
            if _is_retryable_os_error(exc) and attempt < len(delays):
                time.sleep(max(0.0, float(delays[attempt])))
                continue
            if getattr(exc, "winerror", None) in _RETRY_WINERRORS:
                return False, f"winerror_exhausted:{exc}"
            return False, f"io_error:{exc}"
    return False, f"winerror_exhausted:{last_exc}"


def atomic_write_bytes(
    target_path: Union[str, Path],
    payload: bytes,
    *,
    ensure_parent: bool = True,
    fsync_data: bool = True,
    reparse_check: Optional[Callable[[Path], bool]] = None,
    delays: Sequence[float] = _DEFAULT_IO_DELAYS,
) -> Tuple[bool, Optional[str]]:
    """Scrive atomicamente byte su file tramite .tmp.<pid>.<ns> O_EXCL, fsync e os.replace."""
    t_obj = Path(target_path)
    parent_dir = t_obj.parent
    if reparse_check is not None and (
        (parent_dir and reparse_check(parent_dir)) or reparse_check(t_obj)
    ):
        return False, "reparse_guard"
    if ensure_parent:
        try:
            win_long_path(parent_dir).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return False, f"mkdir_error:{exc}"
        if reparse_check is not None and parent_dir and reparse_check(parent_dir):
            return False, "reparse_guard"
    fd, tmp_obj, tmp_lp, alloc_err = _alloc_tmp_fd(t_obj, parent_dir, reparse_check)
    if fd is None or tmp_obj is None or tmp_lp is None:
        return False, alloc_err or "tmp_allocation_exhausted"
    moved_ok = False
    try:
        _write_fd_payload(fd, payload, fsync_data)
        ok_rep, err_rep = _replace_tmp_with_retry(
            tmp_lp, win_long_path(t_obj), t_obj, delays, reparse_check
        )
        moved_ok = ok_rep
        return ok_rep, err_rep
    except OSError as exc:
        return False, f"io_error:{exc}"
    finally:
        if not moved_ok:
            try:
                if reparse_check is None or not reparse_check(tmp_obj):
                    os.unlink(str(tmp_lp))
            except OSError:
                pass


def atomic_write_text(
    target_path: Union[str, Path],
    content: str,
    *,
    encoding: str = "utf-8",
    ensure_parent: bool = True,
    fsync_data: bool = True,
    reparse_check: Optional[Callable[[Path], bool]] = None,
    delays: Sequence[float] = _DEFAULT_IO_DELAYS,
) -> Tuple[bool, Optional[str]]:
    """Codifica il testo e lo scrive atomicamente tramite atomic_write_bytes."""
    return atomic_write_bytes(
        target_path,
        content.encode(encoding),
        ensure_parent=ensure_parent,
        fsync_data=fsync_data,
        reparse_check=reparse_check,
        delays=delays,
    )


def atomic_write_bytes_strict(target_path: Union[str, Path], payload: bytes) -> None:
    """Scrive atomicamente byte su file sollevando OSError in caso di errore."""
    ok, err = atomic_write_bytes(target_path, payload)
    if not ok:
        raise OSError(err or f"Scrittura atomica byte fallita per {target_path}")


def atomic_write_text_strict(
    target_path: Union[str, Path], content: str, *, encoding: str = "utf-8"
) -> None:
    """Scrive atomicamente testo su file sollevando OSError in caso di errore."""
    ok, err = atomic_write_text(target_path, content, encoding=encoding)
    if not ok:
        raise OSError(err or f"Scrittura atomica testo fallita per {target_path}")


def read_json_safe(
    path_obj: Union[str, Path],
    *,
    require_dict: bool = False,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Any:
    """Legge un JSON locale rifiutando file non regolari e reparse point su path e parent."""
    cand = Path(path_obj)
    try:
        if reparse_check is not None and (
            reparse_check(cand) or (cand.parent and reparse_check(cand.parent))
        ):
            return None
        if not cand.is_file():
            return None
        data = json.loads(win_long_path(cand).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return None if (require_dict and not isinstance(data, dict)) else data


def atomic_write_json(
    target_path: Union[str, Path],
    payload: Any,
    *,
    indent: Optional[int] = 2,
    ensure_ascii: bool = False,
    sort_keys: bool = False,
    separators: Optional[Tuple[str, str]] = None,
    ensure_parent: bool = True,
    fsync_data: bool = True,
    reparse_check: Optional[Callable[[Path], bool]] = None,
    delays: Sequence[float] = _DEFAULT_IO_DELAYS,
) -> Tuple[bool, Optional[str]]:
    """Serializza il payload in JSON UTF-8 e lo scrive atomicamente su disco."""
    serialized = json.dumps(
        payload,
        indent=indent,
        ensure_ascii=ensure_ascii,
        sort_keys=sort_keys,
        separators=separators,
    )
    return atomic_write_text(
        target_path,
        serialized,
        encoding="utf-8",
        ensure_parent=ensure_parent,
        fsync_data=fsync_data,
        reparse_check=reparse_check,
        delays=delays,
    )


def _get_kernel32_move() -> Any:
    """Inizializza pigramente kernel32 con MoveFileExW e GetLastError su Windows."""
    global _KERNEL32_MOVE_CACHE
    if os.name != "nt":
        return None
    if _KERNEL32_MOVE_CACHE is not None:
        return _KERNEL32_MOVE_CACHE
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.MoveFileExW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
    k32.MoveFileExW.restype = ctypes.c_bool
    k32.GetLastError.argtypes = []
    k32.GetLastError.restype = ctypes.c_uint32
    _KERNEL32_MOVE_CACHE = k32
    return _KERNEL32_MOVE_CACHE


def _move_file_ex_with_retry(
    src_str: str,
    dst_str: str,
    retries: int,
    os_mod: Any,
    time_mod: Any,
    k32: Any,
    get_last_error_fn: Any = None,
) -> bool:
    """Tenta MoveFileExW con fallback os.replace e exponential backoff."""
    import ctypes

    flags = MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH | MOVEFILE_COPY_ALLOWED
    for attempt in range(retries):
        if k32.MoveFileExW(src_str, dst_str, flags):
            return True
        if get_last_error_fn is not None:
            err = get_last_error_fn()
        else:
            err = (ctypes.get_last_error() if hasattr(ctypes, "get_last_error") else 0) or (
                k32.GetLastError() if hasattr(k32, "GetLastError") else 0
            )
        if err not in _RETRY_WIN32_ERRORS:
            try:
                os_mod.replace(src_str, dst_str)
                return True
            except OSError:
                pass
        time_mod.sleep(random.uniform(0.010, min(0.080 * (1.6**attempt), 1.500)))
    return False


def _replace_shadow_with_rollback(
    os_mod: Any,
    shadow_tmp: Path,
    old_tmp: Path,
    dst_str: str,
    moved_old: bool,
) -> None:
    try:
        os_mod.replace(str(shadow_tmp), dst_str)
    except OSError:
        if moved_old:
            try:
                os_mod.replace(str(old_tmp), dst_str)
            except OSError:
                pass
        raise


def _shadow_swap_replace(
    src: Path,
    dst: Path,
    dst_str: str,
    retries: int,
    os_mod: Any,
    time_mod: Any,
) -> bool:
    """Fallback shadow-swap su file bloccati in lettura/scansione su Windows."""
    ts_tag = f"{os_mod.getpid()}_{int(time_mod.time() * 1000)}.tmp"
    shadow_tmp = dst.parent / f".shadow_{dst.name}_{ts_tag}"
    old_tmp = dst.parent / f".old_{dst.name}_{ts_tag}"
    for _ in range(retries):
        try:
            shutil.copy2(src, shadow_tmp)
            moved_old = False
            if dst.exists():
                try:
                    os_mod.replace(dst_str, str(old_tmp))
                    moved_old = True
                except OSError:
                    pass
            _replace_shadow_with_rollback(os_mod, shadow_tmp, old_tmp, dst_str, moved_old)
            for stale_p in (old_tmp, src):
                try:
                    stale_p.unlink(missing_ok=True)
                except OSError:
                    pass
            return True
        except OSError:
            time_mod.sleep(random.uniform(0.010, 0.080))
    return False


def win32_atomic_replace_file(
    src_path: Path,
    dst_path: Path,
    *,
    max_retries: int = 8,
    os_mod: Any = None,
    time_mod: Any = None,
    kernel32: Any = _KERNEL32_UNSET,
    get_last_error_fn: Any = None,
) -> None:
    """Sostituisce dst_path con src_path usando MoveFileExW, shadow-swap e fallback os.replace."""
    src, dst = Path(src_path), Path(dst_path)
    src_lp = win_long_path(os.path.abspath(str(src)))
    dst_lp = win_long_path(os.path.abspath(str(dst)))
    src_str, dst_str = str(src_lp), str(dst_lp)
    eff_os = os_mod if os_mod is not None else os
    eff_time = time_mod if time_mod is not None else time
    retries = max(1, int(max_retries))
    if eff_os.name == "nt":
        eff_k32 = _get_kernel32_move() if kernel32 is _KERNEL32_UNSET else kernel32
        if eff_k32 is not None:
            if _move_file_ex_with_retry(
                src_str,
                dst_str,
                retries,
                eff_os,
                eff_time,
                eff_k32,
                get_last_error_fn=get_last_error_fn,
            ):
                return
            if _shadow_swap_replace(src_lp, dst_lp, dst_str, retries, eff_os, eff_time):
                return
    eff_os.replace(src_str, dst_str)


def is_lane_container_entry(rel_parts: Sequence[str]) -> bool:
    """True se il primo segmento relativo a .staging/ appartiene al contenitore lanes/."""
    return bool(rel_parts) and str(rel_parts[0]).lower() in (
        LANE_CONTAINER_DIRNAME,
        LANE_REGISTRY_FILENAME,
    )


def file_has_async_marker(fp: Path) -> bool:
    """Controlla rapidamente (con cache valida su mtime+size) se il test usa async/anyio."""
    try:
        st = fp.stat()
    except OSError:
        return False
    key = (str(fp), int(st.st_mtime_ns), int(st.st_size))
    if key in _ASYNC_FILE_CACHE:
        return _ASYNC_FILE_CACHE[key]
    try:
        txt = fp.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return False
    hit = ("async" in txt or "anyio" in txt) and bool(_ASYNC_TEST_LINE_RE.search(txt))
    _ASYNC_FILE_CACHE[key] = hit
    return hit


def _is_fast_marker_file(rel_f: str, m_res: Path) -> bool:
    """True se il file test appartiene al profilo '-m fast' (esclude evals/stress/holdout)."""
    if {p.lower() for p in Path(str(rel_f).replace("\\", "/")).parts} & _NON_FAST_DIR_PARTS:
        return False
    try:
        txt = (m_res / rel_f).read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return True
    pm_match = _PYTESTMARK_ASSIGN_RE.search(txt)
    return (
        False
        if (pm_match is not None and "fast" not in pm_match.group(1))
        else ("mark.fast" in txt)
    )


def filter_fast_marker_files(discovered: Sequence[str], profile: str, m_res: Path) -> List[str]:
    """Esclude file non-fast (evals/stress/holdout o privi di mark.fast) sul profilo '-m fast'."""
    items = list(discovered)
    if profile != "fast":
        return items
    kept = [rel_f for rel_f in items if _is_fast_marker_file(rel_f, m_res)]
    return kept if len(kept) >= 4 else items


def is_reparse_stat(st: os.stat_result) -> bool:
    """Rileva symlink o reparse point Win32 da uno stat_result lstat gia acquisito."""
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(
        getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def is_reparse_entry(p: Path) -> bool:
    """Rileva symlink, junction o reparse point Win32 con una singola lstat (fail-closed)."""
    try:
        return is_reparse_stat(os.lstat(win_long_path(p)))
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True


def safe_finite_float(val: Any, default: float = 0.0) -> float:
    """Converte val in float finito rifiutando bool, NaN e +/-Inf (fail-closed)."""
    if val is None or isinstance(val, bool):
        return default
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def is_valid_sha256_hex(val: Any) -> bool:
    """Verifica che val sia una stringa SHA-256 esadecimale esattamente di 64 caratteri."""
    return isinstance(val, str) and len(val) == 64 and all(ch in _HEX_CHARS for ch in val)


def no_dup_pairs_hook(
    pairs: List[Tuple[str, Any]], *, exc_cls: Type[Exception] = ValueError
) -> Dict[str, Any]:
    """Rifiuta chiavi duplicate durante json.loads strict."""
    obj: Dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise exc_cls(f"Chiave JSON duplicata vietata: {key!r}")
        obj[key] = value
    return obj


def canonical_json_bytes(payload: Any, *, exc_cls: Type[Exception] = ValueError) -> bytes:
    """Serializza payload in JSON UTF-8 canonico deterministico vietando NaN e Inf."""
    try:
        raw = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        return raw.encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise exc_cls(f"Serializzazione JSON canonica fallita: {exc}") from exc


def compute_payloads_manifest_sha256(
    payloads: Mapping[str, bytes], *, exclude_lanes: bool = True
) -> str:
    """Calcola lo SHA-256 canonico a partire dai byte in memoria dei payload staged."""
    manifest: Dict[str, str] = {}
    for rel_key in sorted(payloads.keys()):
        norm = str(rel_key).replace("\\", "/").lstrip("/")
        parts = Path(norm).parts
        if (
            not norm
            or Path(norm).name == ".gitkeep"
            or "__pycache__" in parts
            or Path(norm).suffix.lower() in _MANIFEST_SKIP_SUFFIXES
            or (exclude_lanes and is_lane_container_entry(parts))
        ):
            continue
        manifest[norm] = hashlib.sha256(payloads[rel_key]).hexdigest()
    return hashlib.sha256(canonical_json_bytes(manifest)).hexdigest()


def _should_skip_manifest_file(cand: Path, rel: Path, exclude_lanes: bool) -> bool:
    """True se il file va ignorato dal manifest SHA-256 dello staging."""
    if exclude_lanes and is_lane_container_entry(rel.parts):
        return True
    return (
        cand.name == ".gitkeep"
        or "__pycache__" in rel.parts
        or cand.suffix.lower() in _MANIFEST_SKIP_SUFFIXES
    )


def _assert_manifest_entry_safe(cand: Path, reject_symlinks: bool) -> bool:
    """Rifiuta symlink/reparse o restituisce False se non leggibile."""
    if is_reparse_entry(cand):
        if reject_symlinks:
            raise ValueError(f"Symlink/reparse point vietato in staging: {cand}")
        return False
    return cand.is_file()


def compute_staging_manifest_sha256(
    staging_dir: Path,
    *,
    reject_symlinks: bool = True,
    exclude_lanes: bool = True,
) -> str:
    """Calcola lo SHA-256 canonico di .staging/ usando win_long_path e controllo reparse."""
    payloads: Dict[str, bytes] = {}
    stg = Path(staging_dir)
    if stg.exists():
        if reject_symlinks and is_reparse_entry(stg):
            raise ValueError(f"Reparse point vietato nella root staging: {stg}")
        for cand in sorted(stg.rglob("*"), key=lambda p: p.as_posix()):
            rel = cand.relative_to(stg)
            if not _should_skip_manifest_file(
                cand, rel, exclude_lanes
            ) and _assert_manifest_entry_safe(cand, reject_symlinks):
                payloads[rel.as_posix()] = win_long_path(cand).read_bytes()
    return compute_payloads_manifest_sha256(payloads, exclude_lanes=exclude_lanes)


__all__ = [
    "ERROR_ACCESS_DENIED",
    "ERROR_LOCK_VIOLATION",
    "ERROR_SHARING_VIOLATION",
    "LANE_CONTAINER_DIRNAME",
    "LANE_REGISTRY_FILENAME",
    "MOVEFILE_COPY_ALLOWED",
    "MOVEFILE_REPLACE_EXISTING",
    "MOVEFILE_WRITE_THROUGH",
    "atomic_write_bytes",
    "atomic_write_bytes_strict",
    "atomic_write_json",
    "atomic_write_text",
    "atomic_write_text_strict",
    "canonical_json_bytes",
    "compute_payloads_manifest_sha256",
    "compute_staging_manifest_sha256",
    "file_has_async_marker",
    "filter_fast_marker_files",
    "is_lane_container_entry",
    "is_reparse_entry",
    "is_reparse_stat",
    "is_valid_sha256_hex",
    "no_dup_pairs_hook",
    "read_json_safe",
    "safe_finite_float",
    "unlink_with_retry",
    "win32_atomic_replace_file",
    "win_long_path",
]
