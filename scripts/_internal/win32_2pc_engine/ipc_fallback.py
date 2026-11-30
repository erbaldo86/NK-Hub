# -*- coding: utf-8 -*-
"""Contratti IPC fallback stdlib (-I/-S senza pydantic) per win32_2pc_engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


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
        from schemas.nk_ipc_contracts import IPCPointerReturn as p1, TwoPhaseCommitPrepare as p2, TwoPhaseCommitVerdict as p3
        return p1, p2, p3
    except (ImportError, ModuleNotFoundError):
        repo_parent = scripts_dir.parent
        root_scripts = repo_parent.parent / "scripts" if repo_parent.name == ".staging" else scripts_dir
        for cand in (scripts_dir, repo_parent, root_scripts, Path.cwd(), Path.cwd() / "scripts"):
            if str(cand) not in sys.path and cand.exists():
                sys.path.insert(0, str(cand))
        for mod_name in ("schemas.nk_ipc_contracts", "scripts.schemas.nk_ipc_contracts"):
            try:
                mod = __import__(mod_name, fromlist=["IPCPointerReturn", "TwoPhaseCommitPrepare", "TwoPhaseCommitVerdict"])
                return mod.IPCPointerReturn, mod.TwoPhaseCommitPrepare, mod.TwoPhaseCommitVerdict
            except (ImportError, ModuleNotFoundError):
                continue
    return _StdlibIPCPointerReturn, _StdlibTwoPhaseCommitPrepare, _StdlibTwoPhaseCommitVerdict
