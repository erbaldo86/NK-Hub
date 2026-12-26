# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib SSOT primitives for TAS I/O and fail-closed HMAC evidence cache.
"""Primitive stdlib SSOT per I/O deterministico TAS e Evidence Cache HMAC fail-closed."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, FrozenSet, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common import command_ledger as _rs
from _internal.nk_common.io import (
    atomic_write_json,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    unlink_with_retry,
    win_long_path,
)
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    repo_path_hash12,
    resolve_local_appdata_dir,
)
from _internal.nk_common.tas_pytest_parse import (  # noqa: F401
    _ANSI_ESCAPE_RE,
    _DOT_PROGRESS_RE,
    _PYTEST_DUR_RE,
    _PYTEST_NO_TESTS_RE,
    _PYTEST_TOKEN_RE,
    _TOKEN_BUCKET,
    _accumulate_pytest_tokens,
    _decode_jsonl_dict,
    _match_pytest_summary_line,
    _parse_dot_progress_fallback,
    _read_tail_last_line,
    _safe_float_attr,
    _safe_int_attr,
    _scan_pytest_summary_lines,
    _sum_stdout_deselected_and_xfailed,
    _try_parse_junit_xml,
    extract_pytest_metrics_from_dict,
    parse_deleted_files_manifest,
    parse_deleted_files_manifest_bytes,
    parse_junit_xml_summary,
    parse_pytest_summary,
    read_last_jsonl_entry,
    reconfigure_stdio_utf8,
)
from _internal.nk_common.transcript_guards import (  # noqa: F401
    build_gt14_evidence_pack,
    build_gt14_exec_digest,
    default_gt14_diagnostics_dir,
    default_gt14_pointer_uri,
    estimate_compact_tokens,
    write_gt14_two_tier_envelope,
)

DEFAULT_CACHE_TTL_SEC: float = 300.0
MAX_CACHE_TTL_SEC: float = 300.0
MAX_CACHE_ENTRIES: int = 256
_CACHE_MUTEX_WAIT_MS: int = 3000
_RACY_MTIME_WINDOW_NS: int = 2_000_000_000
_PROD_FP_DIRS: Tuple[str, ...] = (
    "scripts",
    "tests",
    ".agents",
    "nk_genome",
    "src",
    "src_app",
    "app",
    "backend",
    "frontend",
)
_PROD_FP_ROOT_FILES: Tuple[str, ...] = ("pytest.ini", "pyproject.toml")
_PROD_FP_TRACKING_FILES: Tuple[str, ...] = (
    "oracle_lock.json",
    "governance_lock.json",
    "quality_baseline.json",
)
_PROD_FP_SKIP_DIRS: FrozenSet[str] = frozenset({"__pycache__", "node_modules", ".git"})
_PROD_FP_SKIP_SUFFIXES: FrozenSet[str] = frozenset({".pyc", ".pyo", ".tmp", ".bak"})


def hash_sequence(items: Sequence[str]) -> str:
    """Restituisce SHA-256 canonico di una sequenza ordinata di token testuali."""
    return hashlib.sha256(canonical_json_bytes([str(x) for x in items])).hexdigest()


def _walk_fp_subdir(sub_dir: Path, files: list[Path]) -> None:
    if not sub_dir.is_dir() or is_reparse_entry(sub_dir):
        return
    for cur_dir, dirs, fnames in os.walk(sub_dir, followlinks=False):
        cur_p = Path(cur_dir)
        dirs[:] = [
            d
            for d in sorted(dirs)
            if d not in _PROD_FP_SKIP_DIRS and not is_reparse_entry(cur_p / d)
        ]
        for fname in sorted(fnames):
            cand = cur_p / fname
            if (
                cand.suffix.lower() not in _PROD_FP_SKIP_SUFFIXES
                and not is_reparse_entry(cand)
                and cand.is_file()
            ):
                files.append(cand)


def _iter_prod_fp_files(root: Path) -> Sequence[Path]:
    files: list[Path] = []
    for sub in _PROD_FP_DIRS:
        _walk_fp_subdir(root / sub, files)
    for fname in _PROD_FP_ROOT_FILES:
        rf = root / fname
        if not is_reparse_entry(rf) and rf.is_file():
            files.append(rf)
    tracking_dir = root / "nk_tracking"
    if tracking_dir.is_dir() and not is_reparse_entry(tracking_dir):
        for tname in _PROD_FP_TRACKING_FILES:
            tf = tracking_dir / tname
            if not is_reparse_entry(tf) and tf.is_file():
                files.append(tf)
    return files


def _stat_prod_fp_record(root: Path, cand: Path, now_ns: int) -> list[Any]:
    rel = cand.relative_to(root).as_posix()
    try:
        cand_lp = win_long_path(cand)
        st = cand_lp.stat()
        size_b, mtime_ns = int(st.st_size), int(st.st_mtime_ns)
        if abs(now_ns - mtime_ns) < _RACY_MTIME_WINDOW_NS:
            return [rel, size_b, mtime_ns, hashlib.sha256(cand_lp.read_bytes()).hexdigest()]
        return [rel, size_b, mtime_ns]
    except OSError:
        return [rel, -1, -1]


def compute_prod_tree_fingerprint(repo_root: Union[str, Path]) -> str:
    """
    Calcola il fingerprint deterministico (path, size, mtime_ns, fallback SHA-256 racy-mtime) della
    produzione.
    """
    root = Path(repo_root).resolve()
    now_ns = time.time_ns()
    records = [_stat_prod_fp_record(root, cand, now_ns) for cand in _iter_prod_fp_files(root)]
    records.sort(key=lambda item: item[0])
    return hashlib.sha256(canonical_json_bytes(records)).hexdigest()


def build_evidence_cache_key(
    repo_hash12: str,
    lane_id: Optional[str],
    staging_manifest_sha256: str,
    command_kind: str,
    targets_hash: str,
    args_hash: str,
    python_version: Optional[str] = None,
    profile: str = "",
    prod_tree_fingerprint: str = "",
) -> str:
    """Costruisce la chiave deterministica SHA-256 a 9 componenti per evidence cache."""
    py_ver = (
        python_version
        or f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    )
    components = {
        "repo_hash12": str(repo_hash12 or "").strip().lower(),
        "lane_id": str(lane_id or "").strip().lower(),
        "staging_manifest_sha256": str(staging_manifest_sha256 or "").strip().lower(),
        "command_kind": str(command_kind or "").strip(),
        "targets_hash": str(targets_hash or "").strip().lower(),
        "args_hash": str(args_hash or "").strip().lower(),
        "python_version": str(py_ver).strip(),
        "profile": str(profile or "").strip().lower(),
        "prod_tree_fingerprint": str(prod_tree_fingerprint or "").strip().lower(),
    }
    return hashlib.sha256(canonical_json_bytes(components)).hexdigest()


def resolve_evidence_cache_dir(repo_root: Union[str, Path]) -> Tuple[Path, str]:
    """Risolve la directory cache su NVMe locale verificando i reparse point."""
    repo_h12 = repo_path_hash12(Path(repo_root).resolve())
    env_dir = os.environ.get("NK_EVIDENCE_CACHE_DIR", "").strip()
    base = (
        Path(env_dir).expanduser()
        if env_dir
        else (resolve_local_appdata_dir() / "nk_hub" / "evidence_cache")
    )
    if is_reparse_entry(base.parent) or is_reparse_entry(base):
        raise OSError(f"Reparse point vietato su directory evidence cache: {base}")
    repo_dir = base.resolve() / repo_h12
    if is_reparse_entry(repo_dir):
        raise OSError(f"Reparse point vietato su directory repo evidence cache: {repo_dir}")
    return repo_dir, repo_h12


def _normalize_ttl_sec(ttl_sec: float) -> float:
    if isinstance(ttl_sec, bool) or not math.isfinite(float(ttl_sec)) or float(ttl_sec) <= 0.0:
        return 0.0
    return min(MAX_CACHE_TTL_SEC, float(ttl_sec))


def _sign_cache_envelope(
    envelope: Dict[str, Any], repo_root: Path, clean_stg: str
) -> Dict[str, Any]:
    if "cache" in getattr(_rs, "REPORT_SIGNING_DOMAINS", ()):
        return _rs.sign_report_payload("cache", envelope, repo_root, clean_stg)
    eff_issued, repo_h12 = time.time(), repo_path_hash12(repo_root.resolve())
    key_bytes = _rs._read_report_key_bytes(_rs.ensure_report_signing_hmac_key(repo_root=repo_root))
    sig_hex = hmac.new(
        key_bytes,
        _rs._build_domain_message("cache", envelope, repo_h12, clean_stg, eff_issued),
        hashlib.sha256,
    ).hexdigest()
    return {
        **envelope,
        "report_signature": {
            "version": "v1",
            "domain": "cache",
            "repo_hash12": repo_h12,
            "staging_manifest_sha256": clean_stg,
            "issued_at": eff_issued,
            "hmac_sha256": sig_hex,
        },
    }


def _verify_cache_envelope(
    entry: Mapping[str, Any], repo_root: Path, clean_stg: str, eff_ttl: float
) -> Tuple[bool, str]:
    exp_stg = clean_stg if clean_stg else None
    if "cache" in getattr(_rs, "REPORT_SIGNING_DOMAINS", ()):
        return _rs.verify_report_payload(
            "cache", entry, repo_root, expected_staging_manifest_sha256=exp_stg, max_age_sec=eff_ttl
        )
    sig_meta = entry.get("report_signature")
    if not isinstance(sig_meta, dict):
        return False, "missing_report_signature"
    exp_h12 = repo_path_hash12(repo_root.resolve())
    sig_stg, bind_err = _rs._verify_report_binding(sig_meta, "cache", exp_h12, exp_stg)
    if bind_err is not None:
        return False, bind_err
    issued_val, fresh_err = _rs._verify_report_freshness(sig_meta, eff_ttl, None)
    if fresh_err is not None:
        return False, fresh_err
    if not is_valid_sha256_hex(sig_hex := sig_meta.get("hmac_sha256")):
        return False, "invalid_hmac_format"
    try:
        key_bytes = _rs._read_report_key_bytes(
            _rs.resolve_report_signing_hmac_key_path(repo_root=repo_root)
        )
        expected_msg = _rs._build_domain_message("cache", entry, exp_h12, sig_stg, issued_val)
    except (OSError, ValueError):
        return False, "missing_hmac_key"
    return (
        (True, "ok")
        if hmac.compare_digest(
            hmac.new(key_bytes, expected_msg, hashlib.sha256).hexdigest(), str(sig_hex).lower()
        )
        else (False, "hmac_mismatch")
    )


def _is_entry_expired_subsec(entry: Mapping[str, Any], eff_ttl: float) -> bool:
    sig_meta = entry.get("report_signature")
    issued = sig_meta.get("issued_at") if isinstance(sig_meta, dict) else None
    if (
        isinstance(issued, bool)
        or not isinstance(issued, (int, float))
        or not math.isfinite(float(issued))
    ):
        return True
    return (time.time() - float(issued)) > eff_ttl


def _evict_lru_entries(repo_dir: Path, max_keep: int) -> None:
    if not repo_dir.is_dir():
        return
    entries: list[Tuple[int, Path]] = []
    for cand in repo_dir.glob("*.json"):
        if is_reparse_entry(cand):
            unlink_with_retry(cand)
            continue
        try:
            entries.append((int(win_long_path(cand).stat().st_mtime_ns), cand))
        except OSError:
            unlink_with_retry(cand)
    if len(entries) <= max_keep:
        return
    entries.sort(key=lambda item: item[0])
    for _, old_path in entries[: len(entries) - max_keep]:
        unlink_with_retry(old_path)


def _read_cache_json_strict(entry_path: Path) -> Optional[Dict[str, Any]]:
    if (
        is_reparse_entry(entry_path.parent)
        or is_reparse_entry(entry_path)
        or not entry_path.is_file()
    ):
        return None
    try:
        raw = json.loads(
            win_long_path(entry_path).read_text(encoding="utf-8-sig"),
            object_pairs_hook=no_dup_pairs_hook,
        )
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _matches_cache_identity(
    entry: Dict[str, Any],
    cache_key: str,
    command_kind: str,
    clean_stg: str,
    root: Path,
    repo_hash12: str,
    lane_id: Optional[str],
) -> bool:
    exp_h12, exp_lane = (
        repo_hash12.strip().lower() or repo_path_hash12(root),
        str(lane_id or "").strip().lower(),
    )
    return (
        entry.get("cache_key") == cache_key
        and entry.get("command_kind") == command_kind
        and str(entry.get("repo_hash12") or "").strip().lower() == exp_h12
        and str(entry.get("lane_id") or "").strip().lower() == exp_lane
        and str(entry.get("staging_manifest_sha256") or "").lower() == clean_stg
    )


def _validate_cache_entry(
    entry: Any,
    cache_key: str,
    command_kind: str,
    clean_stg: str,
    root: Path,
    eff_ttl: float,
    *,
    repo_hash12: str = "",
    lane_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    if not isinstance(entry, dict) or not _matches_cache_identity(
        entry, cache_key, command_kind, clean_stg, root, repo_hash12, lane_id
    ):
        return None
    ok, _reason = _verify_cache_envelope(entry, root, clean_stg, eff_ttl)
    if not ok or _is_entry_expired_subsec(entry, eff_ttl):
        return None
    payload = entry.get("payload")
    return dict(payload) if isinstance(payload, dict) else None


def read_cached_evidence(
    repo_root: Union[str, Path],
    cache_key: str,
    *,
    command_kind: str,
    staging_manifest_sha256: str = "",
    lane_id: Optional[str] = None,
    ttl_sec: float = DEFAULT_CACHE_TTL_SEC,
    verify_holdout: bool = False,
    no_cache: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Legge e verifica fail-closed una entry cache firmata 'cache'; su holdout/no_cache ritorna None.
    """
    if (
        verify_holdout
        or no_cache
        or not is_valid_sha256_hex(cache_key)
        or (eff_ttl := _normalize_ttl_sec(ttl_sec)) <= 0.0
    ):
        return None
    clean_stg, root = str(staging_manifest_sha256 or "").strip().lower(), Path(repo_root).resolve()
    try:
        repo_dir, repo_h12 = resolve_evidence_cache_dir(root)
    except OSError:
        return None
    entry_path = repo_dir / f"{cache_key}.json"
    with FailClosedNamedMutex(f"Local\\NK_EvidenceCache_{repo_h12}", wait_ms=_CACHE_MUTEX_WAIT_MS):
        if is_reparse_entry(repo_dir) or is_reparse_entry(entry_path) or not entry_path.is_file():
            return None
        payload = _validate_cache_entry(
            _read_cache_json_strict(entry_path),
            cache_key,
            command_kind,
            clean_stg,
            root,
            eff_ttl,
            repo_hash12=repo_h12,
            lane_id=lane_id,
        )
        if payload is None:
            unlink_with_retry(entry_path)
            return None
        try:
            os.utime(win_long_path(entry_path), None)
        except OSError:
            pass
        return payload


def _is_write_cache_disabled(
    cache_key: str, payload: Any, verify_holdout: bool, no_cache: bool, max_entries: int
) -> bool:
    if (
        verify_holdout
        or no_cache
        or not is_valid_sha256_hex(cache_key)
        or not isinstance(payload, Mapping)
    ):
        return True
    return isinstance(max_entries, bool) or int(max_entries) <= 0


def _write_cache_entry_locked(
    repo_dir: Path,
    entry_path: Path,
    envelope: Dict[str, Any],
    root: Path,
    clean_stg: str,
    max_entries: int,
) -> bool:
    if is_reparse_entry(repo_dir) or is_reparse_entry(entry_path):
        return False
    win_long_path(repo_dir).mkdir(parents=True, exist_ok=True)
    if not entry_path.exists():
        _evict_lru_entries(repo_dir, max(0, min(MAX_CACHE_ENTRIES, int(max_entries)) - 1))
    ok, _err = atomic_write_json(
        entry_path,
        _sign_cache_envelope(envelope, root, clean_stg),
        indent=2,
        ensure_ascii=False,
        reparse_check=is_reparse_entry,
    )
    return ok


def write_cached_evidence(
    repo_root: Union[str, Path],
    cache_key: str,
    payload: Mapping[str, Any],
    *,
    command_kind: str,
    staging_manifest_sha256: str = "",
    lane_id: Optional[str] = None,
    verify_holdout: bool = False,
    no_cache: bool = False,
    max_entries: int = MAX_CACHE_ENTRIES,
) -> bool:
    """Scrive atomicamente sotto Named Mutex una entry firmata 'cache'; rifiuta sempre
    holdout/no_cache.
    """
    if _is_write_cache_disabled(cache_key, payload, verify_holdout, no_cache, max_entries):
        return False
    clean_stg, root = str(staging_manifest_sha256 or "").strip().lower(), Path(repo_root).resolve()
    try:
        repo_dir, repo_h12 = resolve_evidence_cache_dir(root)
    except OSError:
        return False
    envelope: Dict[str, Any] = {
        "cache_key": cache_key,
        "command_kind": str(command_kind or "").strip(),
        "repo_hash12": repo_h12,
        "lane_id": str(lane_id or "").strip().lower(),
        "staging_manifest_sha256": clean_stg,
        "payload": dict(payload),
    }
    with FailClosedNamedMutex(f"Local\\NK_EvidenceCache_{repo_h12}", wait_ms=_CACHE_MUTEX_WAIT_MS):
        return _write_cache_entry_locked(
            repo_dir, repo_dir / f"{cache_key}.json", envelope, root, clean_stg, max_entries
        )


__all__ = [
    "DEFAULT_CACHE_TTL_SEC",
    "MAX_CACHE_ENTRIES",
    "MAX_CACHE_TTL_SEC",
    "build_evidence_cache_key",
    "build_gt14_evidence_pack",
    "build_gt14_exec_digest",
    "compute_prod_tree_fingerprint",
    "default_gt14_diagnostics_dir",
    "default_gt14_pointer_uri",
    "estimate_compact_tokens",
    "extract_pytest_metrics_from_dict",
    "hash_sequence",
    "parse_deleted_files_manifest",
    "parse_deleted_files_manifest_bytes",
    "parse_junit_xml_summary",
    "parse_pytest_summary",
    "read_cached_evidence",
    "read_last_jsonl_entry",
    "reconfigure_stdio_utf8",
    "resolve_evidence_cache_dir",
    "write_cached_evidence",
    "write_gt14_two_tier_envelope",
]
