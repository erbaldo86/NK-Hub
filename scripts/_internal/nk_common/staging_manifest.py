# -*- coding: utf-8 -*-
"""Helper canonici SSOT per hash manifest staging, JSON strict, finitezza e reparse guard."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence, Tuple, Type

from _internal.nk_common.io import win_long_path

_MANIFEST_SKIP_SUFFIXES = frozenset({".pyc", ".pyo", ".tmp", ".bak"})
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
_NON_FAST_DIR_PARTS = frozenset({"evals", "stress", "holdout"})
_PYTESTMARK_ASSIGN_RE = re.compile(
    r"^\s*pytestmark\s*=\s*(\[[^\]]*\]|[^\n]+)", re.MULTILINE
)
LANE_CONTAINER_DIRNAME = "lanes"
LANE_REGISTRY_FILENAME = "lane_registry.json"
_ASYNC_TEST_LINE_RE = re.compile(
    r"^\s*(?:async\s+def\s+test_|@pytest\.mark\.(?:asyncio|anyio)\b|@anyio\b)|\banyio_backend\b|pytestmark\s*=[^\n]*\b(?:asyncio|anyio)\b",
    re.MULTILINE,
)
_ASYNC_FILE_CACHE: Dict[Tuple[str, int, int], bool] = {}


def is_lane_container_entry(rel_parts: Sequence[str]) -> bool:
    """True se il primo segmento relativo a .staging/ appartiene al contenitore lanes/."""
    if not rel_parts:
        return False
    return str(rel_parts[0]).lower() in (LANE_CONTAINER_DIRNAME, LANE_REGISTRY_FILENAME)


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
    rel_parts = {p.lower() for p in Path(str(rel_f).replace("\\", "/")).parts}
    if rel_parts & _NON_FAST_DIR_PARTS:
        return False
    try:
        txt = (m_res / rel_f).read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return True
    pm_match = _PYTESTMARK_ASSIGN_RE.search(txt)
    if pm_match is not None and "fast" not in pm_match.group(1):
        return False
    return "mark.fast" in txt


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
    return bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def is_reparse_entry(p: Path) -> bool:
    """Rileva symlink, junction o reparse point Win32 con una singola lstat."""
    try:
        return is_reparse_stat(os.lstat(win_long_path(p)))
    except OSError:
        return False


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


def canonical_json_bytes(
    payload: Any, *, exc_cls: Type[Exception] = ValueError
) -> bytes:
    """Serializza payload in JSON UTF-8 canonico deterministico vietando NaN e Inf."""
    try:
        raw = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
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
        name = Path(norm).name
        parts = Path(norm).parts
        if (
            not norm
            or name == ".gitkeep"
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
    return cand.name == ".gitkeep" or "__pycache__" in rel.parts or cand.suffix.lower() in _MANIFEST_SKIP_SUFFIXES


def _assert_manifest_entry_safe(cand: Path, reject_symlinks: bool) -> bool:
    """Rifiuta symlink/reparse o restituisce False se non leggibile."""
    if is_reparse_entry(cand):
        if reject_symlinks:
            raise ValueError(f"Symlink/reparse point vietato in staging: {cand}")
        return False
    return cand.is_file()


def compute_staging_manifest_sha256(
    staging_dir: Path, *, reject_symlinks: bool = True, exclude_lanes: bool = True
) -> str:
    """Calcola lo SHA-256 canonico di .staging/ usando win_long_path e controllo reparse."""
    payloads: Dict[str, bytes] = {}
    stg = Path(staging_dir)
    if stg.exists():
        if reject_symlinks and is_reparse_entry(stg):
            raise ValueError(f"Reparse point vietato nella root staging: {stg}")
        for cand in sorted(stg.rglob("*"), key=lambda p: p.as_posix()):
            rel = cand.relative_to(stg)
            if _should_skip_manifest_file(cand, rel, exclude_lanes):
                continue
            if _assert_manifest_entry_safe(cand, reject_symlinks):
                payloads[rel.as_posix()] = win_long_path(cand).read_bytes()
    return compute_payloads_manifest_sha256(payloads, exclude_lanes=exclude_lanes)
