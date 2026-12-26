# [ROLE]: Win32 2PC constants, exceptions, pure-stdlib IPC contracts, and reparse-safe I/O helpers.
"""Costanti Win32, eccezioni, contratti IPC stdlib (-I/-S), I/O long-path e sicurezza reparse."""

from __future__ import annotations

import ctypes
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple, Union

from _internal.nk_common import (
    NK_LOCK_FILENAMES,
    register_facade_ref,
    resolve_facade_attr,  # noqa: F401
    resolve_registered_facade_attr,
)
from _internal.nk_common.governance_seal import GOV_LOCK_EXTRA_REPO_FILES
from _internal.nk_common.governance_token import GovernanceTokenError
from _internal.nk_common.io import (
    atomic_write_bytes_strict as _common_atomic_write_bytes_strict,
    unlink_with_retry as _common_unlink_with_retry,
    win_long_path as _common_win_long_path,
)
from _internal.nk_common.nvme_storage_guards import (
    get_repo_batch_mutex_name as _common_get_repo_batch_mutex_name,
    get_win32_last_error as _common_get_win32_last_error,
    repo_path_hash as _common_repo_path_hash,
)
from _internal.nk_common.paths import resolve_scripts_dir, resolve_workspace_root
from .tier_classifier import (  # noqa: F401
    TIER_C_BASENAMES,
    TIER_C_EXACT,
    TIER_C_PREFIXES,
    VERIFIER_ENTRYPOINTS,
)

try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None

_UNSET: Any = object()
IPCPointerReturn: Any = _UNSET
TwoPhaseCommitPrepare: Any = _UNSET
TwoPhaseCommitVerdict: Any = _UNSET
_IPC_LOAD_LOCK = threading.Lock()
_FACADE_MODULES: List[Any] = []


def _assert_finite_float(val: Any, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
        raise ValueError(f"{name} non valido o non finito: {val!r}")
    return float(val)


@dataclass(frozen=True, slots=True)
class _StdlibIPCPointerReturn:
    """Fallback stdlib (-I/-S senza pydantic) per IPCPointerReturn."""

    pointer_uri: str
    sha256: str
    crc32: int
    byte_size: int
    status: str = "OK"
    mime_type: str = "application/octet-stream"

    def __post_init__(self) -> None:
        if self.status not in ("OK", "ERROR"):
            raise ValueError(f"status non valido: {self.status!r}")

    def model_dump(self) -> Dict[str, Any]:
        return asdict(self)

    def model_dump_json(self, indent: Optional[int] = None) -> str:
        return json.dumps(asdict(self), indent=indent)


@dataclass(frozen=True, slots=True)
class _StdlibTwoPhaseCommitPrepare:
    """Fallback stdlib (-I/-S senza pydantic) per TwoPhaseCommitPrepare."""

    transaction_id: str
    target_path: str
    staging_path: str
    expected_sha256: str
    crc32: int
    timestamp_utc: float
    timeout_ms: int = 5000

    def __post_init__(self) -> None:
        _assert_finite_float(self.timestamp_utc, "timestamp_utc")
        if isinstance(self.timeout_ms, bool) or not isinstance(self.timeout_ms, int):
            raise ValueError(f"timeout_ms non valido: {self.timeout_ms!r}")

    def model_dump(self) -> Dict[str, Any]:
        return asdict(self)

    def model_dump_json(self, indent: Optional[int] = None) -> str:
        return json.dumps(asdict(self), indent=indent)


@dataclass(frozen=True, slots=True)
class _StdlibTwoPhaseCommitVerdict:
    """Fallback stdlib (-I/-S senza pydantic) per TwoPhaseCommitVerdict."""

    transaction_id: str
    verdict: str
    reason: Optional[str] = None
    committed_path: Optional[str] = None
    execution_time_ms: float = 0.0

    def __post_init__(self) -> None:
        if self.verdict not in ("COMMIT", "ABORT"):
            raise ValueError(f"verdict non valido: {self.verdict!r}")
        _assert_finite_float(self.execution_time_ms, "execution_time_ms")

    def model_dump(self) -> Dict[str, Any]:
        return asdict(self)

    def model_dump_json(self, indent: Optional[int] = None) -> str:
        return json.dumps(asdict(self), indent=indent)


def load_ipc_contract_classes_for_dir(scripts_dir: Path) -> Tuple[Any, Any, Any]:
    """Carica i contratti IPC da schemas.nk_ipc_contracts con fallback stdlib."""
    try:
        from schemas.nk_ipc_contracts import (
            IPCPointerReturn as p1,
            TwoPhaseCommitPrepare as p2,
            TwoPhaseCommitVerdict as p3,
        )

        return p1, p2, p3
    except (ImportError, ModuleNotFoundError):
        repo_parent = scripts_dir.parent
        root_scripts = (
            repo_parent.parent / "scripts" if repo_parent.name == ".staging" else scripts_dir
        )
        for cand in (scripts_dir, repo_parent, root_scripts, Path.cwd(), Path.cwd() / "scripts"):
            if str(cand) not in sys.path and cand.exists():
                sys.path.insert(0, str(cand))
        for mod_name in ("schemas.nk_ipc_contracts", "scripts.schemas.nk_ipc_contracts"):
            try:
                mod = __import__(
                    mod_name,
                    fromlist=["IPCPointerReturn", "TwoPhaseCommitPrepare", "TwoPhaseCommitVerdict"],
                )
                return mod.IPCPointerReturn, mod.TwoPhaseCommitPrepare, mod.TwoPhaseCommitVerdict
            except (ImportError, ModuleNotFoundError):
                continue
    return _StdlibIPCPointerReturn, _StdlibTwoPhaseCommitPrepare, _StdlibTwoPhaseCommitVerdict


def _resolve_scripts_dir() -> Path:
    """Risale gli antenati fino alla directory canonicale scripts tramite nk_common.paths."""
    return Path(resolve_scripts_dir(__file__))


def _register_facade_module(mod: Any) -> None:
    """Registra dinamicamente il modulo facade per preservare compatibilita monkeypatch."""
    register_facade_ref(_FACADE_MODULES, mod)


def _get_facade_attr(name: str, default: Any = None) -> Any:
    """Risolve un attributo sul modulo facade registrato (o via registry)."""
    return resolve_registered_facade_attr(
        ("scripts.win32_2pc_engine", "win32_2pc_engine"),
        name,
        default,
        registry=list(reversed(_FACADE_MODULES)),
    )


def _load_ipc_contract_classes() -> Tuple[Any, Any, Any]:
    return load_ipc_contract_classes_for_dir(_resolve_scripts_dir())


def _sync_ipc_facade_attrs() -> None:
    attrs = (
        ("IPCPointerReturn", IPCPointerReturn),
        ("TwoPhaseCommitPrepare", TwoPhaseCommitPrepare),
        ("TwoPhaseCommitVerdict", TwoPhaseCommitVerdict),
    )
    for mod in _FACADE_MODULES:
        for attr, val in attrs:
            if hasattr(mod, attr):
                setattr(mod, attr, val)


def _ensure_ipc_contracts_loaded() -> None:
    """
    Carica pigramente i contratti IPC da schemas.nk_ipc_contracts con fallback stdlib sotto -I/-S.
    """
    global IPCPointerReturn, TwoPhaseCommitPrepare, TwoPhaseCommitVerdict
    if (
        IPCPointerReturn is not _UNSET
        and TwoPhaseCommitPrepare is not _UNSET
        and TwoPhaseCommitVerdict is not _UNSET
    ):
        return
    with _IPC_LOAD_LOCK:
        if (
            IPCPointerReturn is _UNSET
            or TwoPhaseCommitPrepare is _UNSET
            or TwoPhaseCommitVerdict is _UNSET
        ):
            _ipc_ptr, _tpc_prep, _tpc_verd = _load_ipc_contract_classes()
            IPCPointerReturn = _ipc_ptr if IPCPointerReturn is _UNSET else IPCPointerReturn
            TwoPhaseCommitPrepare = (
                _tpc_prep if TwoPhaseCommitPrepare is _UNSET else TwoPhaseCommitPrepare
            )
            TwoPhaseCommitVerdict = (
                _tpc_verd if TwoPhaseCommitVerdict is _UNSET else TwoPhaseCommitVerdict
            )
            _sync_ipc_facade_attrs()


WAIT_OBJECT_0, WAIT_ABANDONED_0, WAIT_TIMEOUT = 0x00000000, 0x00000080, 0x00000102
INFINITE = 0xFFFFFFFF
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
MOVEFILE_REPLACE_EXISTING, MOVEFILE_COPY_ALLOWED, MOVEFILE_WRITE_THROUGH = (
    0x00000001,
    0x00000002,
    0x00000008,
)
INVALID_FILE_ATTRIBUTES, FILE_ATTRIBUTE_REPARSE_POINT = 0xFFFFFFFF, 0x00000400
ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION = 5, 32, 33
RETRY_ATTEMPTS_IO, RETRY_DELAY_SEC_IO = 5, 0.025
IGNORED_STAGING_SUFFIXES: Tuple[str, ...] = (".pyc", ".pyo", ".tmp", ".bak")
_PATCH_NOTES_HEADER_RE = re.compile(r"^\s*##\s+`?\[[^\]]+\].*$", re.MULTILINE)

_LOCK_DENY_ENTRIES: Tuple[str, ...] = tuple(
    item for name in NK_LOCK_FILENAMES for item in (f"nk_tracking/{name.lower()}", name.lower())
)
_LOCK_BASES: Tuple[str, ...] = tuple(name.lower() for name in NK_LOCK_FILENAMES)
_EXTRA_GOV_TCB_REL_LOW: FrozenSet[str] = frozenset(
    rel[3:].lower() for rel in GOV_LOCK_EXTRA_REPO_FILES if rel.startswith("../")
)
_HUB_ONLY_BASELINE_EXACT: Tuple[str, ...] = ("nk_tracking/arch_baseline.json", "arch_baseline.json")
_COMMON_GOV_DENYLIST: Tuple[str, ...] = tuple(
    dict.fromkeys(
        (
            *_LOCK_DENY_ENTRIES,
            "nk_tracking/quality_baseline.json",
            "quality_baseline.json",
            "nk_tracking/tensor_sessions/active.json",
            "nk_tracking/tensor_sessions",
            "nk_tracking/commit_train",
            "active.json",
            "hooks.json",
            "mcp_config.json",
            *(p for p in TIER_C_EXACT if p not in _HUB_ONLY_BASELINE_EXACT),
            *VERIFIER_ENTRYPOINTS,
        )
    )
)
PROTECTED_GOVERNANCE_DENYLIST: Tuple[str, ...] = tuple(
    dict.fromkeys(
        (
            *_COMMON_GOV_DENYLIST,
            *_HUB_ONLY_BASELINE_EXACT,
            "tests",
        )
    )
)
_COMMON_GOV_PREFIXES: Tuple[str, ...] = TIER_C_PREFIXES
PROTECTED_GOVERNANCE_PREFIXES: Tuple[str, ...] = _COMMON_GOV_PREFIXES + ("tests/",)


def is_hub_repository_root(repo_root: Optional[Path]) -> bool:
    """True per NK_Hub sovrano o repo non-app; False solo per repo app esterne
    (src_app/src/app/Proget).
    """
    if repo_root is None:
        return True
    rp = Path(repo_root)
    parts_low = [p.lower() for p in rp.parts]
    if "nk_external_projects" in parts_low or ("nk proget" in parts_low and "locale" in parts_low):
        return False
    if (
        ((rp / ".agents" / "skills").is_dir() and (rp / "scripts" / "tensor_rsi.py").is_file())
        or (rp / "nk_tracking" / "oracle_holdout").is_dir()
        or (rp / "tests" / "evals").is_dir()
    ):
        return True
    return not any((rp / d).is_dir() for d in ("src_app", "src", "app"))


def _normalize_rel_gov_path(rel_norm: str) -> str:
    """Normalizza separatori e prefissi './' preservando i dotfile (.deleted_files.json)."""
    norm = str(rel_norm).replace("\\", "/").strip().lower()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def is_protected_governance_path(rel_norm: str, repo_root: Optional[Path] = None) -> bool:
    """Verifica se rel_norm appartiene a percorsi protetti distinguendo Hub vs app esterne."""
    norm = _normalize_rel_gov_path(rel_norm)
    base = Path(norm).name
    hub_strict = is_hub_repository_root(repo_root)
    if hub_strict and norm in _EXTRA_GOV_TCB_REL_LOW:
        return True
    denylist = PROTECTED_GOVERNANCE_DENYLIST if hub_strict else _COMMON_GOV_DENYLIST
    prefixes = PROTECTED_GOVERNANCE_PREFIXES if hub_strict else _COMMON_GOV_PREFIXES
    return (
        norm in denylist
        or norm.startswith(prefixes)
        or base
        in (
            *_LOCK_BASES,
            "active.json",
            ".deleted_files.json",
            "hooks.json",
            "mcp_config.json",
            "conftest.py",
        )
    )


if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    _kernel32.CreateMutexW.restype = ctypes.c_void_p
    _kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    _kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
    _kernel32.ReleaseMutex.restype = ctypes.c_bool
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.CloseHandle.restype = ctypes.c_bool
    _kernel32.MoveFileExW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
    _kernel32.MoveFileExW.restype = ctypes.c_bool
    _kernel32.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
    _kernel32.GetFileAttributesW.restype = ctypes.c_uint32
    _kernel32.GetLastError.argtypes = []
    _kernel32.GetLastError.restype = ctypes.c_uint32
    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = ctypes.c_uint32
else:
    _kernel32 = None

_POSIX_HELD_LOCKS = threading.local()


def _get_active_kernel32() -> Any:
    """Risolve dinamicamente _kernel32 supportando monkeypatch su qualsiasi modulo facade."""
    for mod in reversed(_FACADE_MODULES):
        if (
            mod is not None
            and hasattr(mod, "_kernel32")
            and getattr(mod, "_kernel32") is not _kernel32
        ):
            return getattr(mod, "_kernel32")
    for mod_name in ("scripts.win32_2pc_engine", "win32_2pc_engine"):
        m = sys.modules.get(mod_name)
        if m is not None and hasattr(m, "_kernel32") and getattr(m, "_kernel32") is not _kernel32:
            return getattr(m, "_kernel32")
    return _kernel32


def _get_win32_last_error(*, k32: Any = None) -> int:
    """Recupera l'ultimo codice di errore Win32 thread-local."""
    eff_k32 = k32 if k32 is not None else _get_active_kernel32()
    if eff_k32 is None:
        return 0
    err = _common_get_win32_last_error() if k32 is None else 0
    return int(err) & 0xFFFFFFFF if err else int(eff_k32.GetLastError()) & 0xFFFFFFFF


class Win32LockError(RuntimeError):
    """Sollevata quando il mutex Win32 incontra un errore di sistema."""


class Win32LockTimeoutError(TimeoutError):
    """Sollevata quando l'acquisizione del mutex Win32 supera il timeout."""


class TwoPhaseCommitError(GovernanceTokenError):
    """Sollevata quando il commit atomico 2PC fallisce i controlli di integrita."""


def validate_override_reason(reason: Optional[str], context_path: str) -> str:
    """Richiede una motivazione non vuota (>= 8 char) per ogni override di governance."""
    if not isinstance(reason, str) or len(reason.strip()) < 8:
        raise TwoPhaseCommitError(
            f"Override di governance bloccato per {context_path}: "
            "richiesto --override-reason (>= 8 caratteri)."
        )
    return reason.strip()


def compute_sha256(data: Union[bytes, str]) -> str:
    """Calcola il digest esadecimale SHA-256 deterministico."""
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def compute_crc32(data: Union[bytes, str]) -> int:
    """Calcola il checksum CRC32 senza segno a 32 bit."""
    import zlib

    return zlib.crc32(data.encode("utf-8") if isinstance(data, str) else data) & 0xFFFFFFFF


def _win_long_path(p: Union[str, Path]) -> Path:
    """Applica il prefisso esteso Win32 \\\\?\\ tramite nk_common.io."""
    return _common_win_long_path(p)


def _replace_with_retry(
    src: Path,
    dst: Path,
    retries: int = RETRY_ATTEMPTS_IO,
    delay_sec: float = RETRY_DELAY_SEC_IO,
    *,
    replace_fn: Any = None,
    sleep_fn: Any = None,
) -> None:
    """Esegue os.replace con retry e backoff progressivo su errori WinError (5, 32, 33)."""
    src_lp, dst_lp = _win_long_path(src), _win_long_path(dst)
    last_exc: Optional[BaseException] = None
    attempts, base_delay = max(1, int(retries)), max(0.0, float(delay_sec))
    max_backoff = max(base_delay, 1.5)
    do_replace, do_sleep = (replace_fn or os.replace), (sleep_fn or time.sleep)
    for attempt in range(attempts):
        try:
            do_replace(src_lp, dst_lp)
            return
        except OSError as exc:
            last_exc = exc
            winerr = getattr(exc, "winerror", None)
            is_retryable = (winerr in (5, 32, 33)) or (
                winerr is None
                and (
                    isinstance(exc, PermissionError) or getattr(exc, "errno", None) in (11, 13, 16)
                )
            )
            if not is_retryable:
                raise
            if attempt + 1 < attempts:
                do_sleep(min(max_backoff, base_delay * (2**attempt)))
    if last_exc is not None:
        raise last_exc


def _unlink_with_retry(
    target: Path, retries: int = RETRY_ATTEMPTS_IO, delay_sec: float = RETRY_DELAY_SEC_IO
) -> None:
    """Elimina un file con retry deterministico delegando a nk_common.io."""
    attempts = max(1, int(retries))
    delays = [max(0.0, float(delay_sec))] * max(0, attempts - 1)
    _common_unlink_with_retry(target, delays=delays, raise_on_error=True)


def _atomic_write_bytes(target_path: Path, data: bytes) -> None:
    """Scrive atomicamente i byte sul target tramite nk_common.io.atomic_write_bytes_strict."""
    _common_atomic_write_bytes_strict(target_path, data)


def _get_repo_hash16(root: Union[str, Path]) -> str:
    """Calcola il prefisso SHA-256 a 16 caratteri della root canonica delegando a win32_mutex."""
    return _common_repo_path_hash(root, chars=16)


def get_mutex_name_for_path(file_path: Union[str, Path]) -> str:
    """Deriva il nome deterministico del mutex Win32 dal percorso file canonico."""
    norm_path = os.path.realpath(str(file_path)).lower().replace("/", "\\")
    return f"Global\\NK_FileLock_{hashlib.sha256(norm_path.encode('utf-8')).hexdigest()}"


def get_repo_batch_mutex_name(root: Union[str, Path]) -> str:
    """Deriva il nome deterministico del mutex batch di repository dalla root canonica."""
    return _common_get_repo_batch_mutex_name(root)


def _is_reparse_point(path_obj: Path, *, k32: Any = None) -> bool:
    """Rileva symlink o Win32 junction/reparse point (FILE_ATTRIBUTE_REPARSE_POINT 0x400)."""
    try:
        if path_obj.is_symlink():
            return True
    except OSError:
        pass
    lp_str, eff_k32 = (
        str(_win_long_path(path_obj)),
        (k32 if k32 is not None else _get_active_kernel32()),
    )
    if eff_k32 is not None:
        attrs = eff_k32.GetFileAttributesW(lp_str)
        if attrs != INVALID_FILE_ATTRIBUTES and (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0:
            return True
    try:
        if (getattr(os.lstat(lp_str), "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT) != 0:
            return True
    except OSError:
        pass
    return False


def _assert_no_external_reparse(
    path_obj: Path,
    real_root: Path,
    stop_at: Optional[Path] = None,
    *,
    k32: Any = None,
) -> None:
    """Rifiuta symlink o junction che puntino fuori dalla root canonica del repository."""
    curr, stop_resolved, visited = (
        Path(path_obj),
        (Path(stop_at) if stop_at is not None else real_root),
        set(),
    )
    while True:
        curr_key = str(curr)
        if curr_key in visited:
            break
        visited.add(curr_key)
        if _is_reparse_point(curr, k32=k32):
            real_target = Path(os.path.realpath(str(curr)))
            if real_target != real_root and real_root not in real_target.parents:
                raise TwoPhaseCommitError(
                    f"Reparse point o junction esterna a root rilevata ({curr} -> {real_target})"
                )
        if curr == stop_resolved or curr.parent == curr:
            break
        curr = curr.parent


def _validate_win32_canonical_rel_path(rel_raw: Union[str, Path]) -> str:
    """Rifiuta ADS (:), traversal (..), componenti .git e punti o spazi finali Win32."""
    raw_str = str(rel_raw)
    if not raw_str or "\x00" in raw_str:
        raise TwoPhaseCommitError(f"Percorso relativo vuoto o null-byte rilevato: {rel_raw!r}")
    if ":" in raw_str:
        raise TwoPhaseCommitError(
            f"Alternate Data Stream (ADS) o ':' vietato nel percorso: {rel_raw!r}"
        )
    cleaned: List[str] = []
    for comp in raw_str.replace("\\", "/").split("/"):
        if comp in ("", "."):
            continue
        if comp == "..":
            raise TwoPhaseCommitError(f"Path traversal '..' vietato nel percorso: {rel_raw!r}")
        if comp.lower().rstrip(". ") == ".git":
            raise TwoPhaseCommitError(f"Componente '.git' vietato nel percorso: {rel_raw!r}")
        if comp != comp.rstrip(". "):
            raise TwoPhaseCommitError(
                f"Componente percorso Win32 con punto o spazio finale vietato "
                f"({comp!r} in {rel_raw!r})"
            )
        cleaned.append(comp)
    if not cleaned:
        raise TwoPhaseCommitError(f"Percorso relativo privo di componenti validi: {rel_raw!r}")
    return "/".join(cleaned)


def _extract_patch_notes_headers(text: str) -> List[str]:
    """Estrae tutte le intestazioni storiche ## [...] dal contenuto di PATCH_NOTES.md."""
    return [m.strip() for m in _PATCH_NOTES_HEADER_RE.findall(text)]


def _resolve_repo_root(repo_root: Optional[Union[str, Path]] = None) -> Path:
    """Risolve in modo deterministico la radice del repository tramite nk_common.paths."""
    return (
        Path(repo_root).resolve() if repo_root else Path(resolve_workspace_root(__file__)).resolve()
    )


sys.modules.setdefault("_internal.win32_2pc_engine.io_and_paths", sys.modules[__name__])

__all__ = [
    "ERROR_ACCESS_DENIED",
    "ERROR_LOCK_VIOLATION",
    "ERROR_SHARING_VIOLATION",
    "FILE_ATTRIBUTE_REPARSE_POINT",
    "GovernanceTokenError",
    "IGNORED_STAGING_SUFFIXES",
    "INFINITE",
    "INVALID_FILE_ATTRIBUTES",
    "INVALID_HANDLE_VALUE",
    "IPCPointerReturn",
    "MOVEFILE_COPY_ALLOWED",
    "MOVEFILE_REPLACE_EXISTING",
    "MOVEFILE_WRITE_THROUGH",
    "PROTECTED_GOVERNANCE_DENYLIST",
    "PROTECTED_GOVERNANCE_PREFIXES",
    "RETRY_ATTEMPTS_IO",
    "RETRY_DELAY_SEC_IO",
    "TIER_C_BASENAMES",
    "TIER_C_EXACT",
    "TIER_C_PREFIXES",
    "TwoPhaseCommitError",
    "TwoPhaseCommitPrepare",
    "TwoPhaseCommitVerdict",
    "VERIFIER_ENTRYPOINTS",
    "WAIT_ABANDONED_0",
    "WAIT_OBJECT_0",
    "WAIT_TIMEOUT",
    "Win32LockError",
    "Win32LockTimeoutError",
    "compute_crc32",
    "compute_sha256",
    "get_mutex_name_for_path",
    "get_repo_batch_mutex_name",
    "is_hub_repository_root",
    "is_protected_governance_path",
    "load_ipc_contract_classes_for_dir",
    "validate_override_reason",
]
