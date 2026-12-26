# [ROLE]: Fail-closed oracle_lock and governance_lock manifest verifier and writer helpers.
"""Pure-stdlib (-I -S) manifest verification, seqlock retry, and atomic lock writer helpers."""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from _internal.nk_common.governance_seal import (
    build_governance_manifest_dict,
    collect_extra_governance_tcb_hashes,
    has_forbidden_inline_hmac,
    requires_governance_hmac,
    verify_governance_lock_seal,
    write_governance_lock_seal,
)
from _internal.nk_common.io import (
    atomic_write_text,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
)
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, get_named_mutex_name


@dataclass(frozen=True, slots=True)
class OracleVerifyOps:
    """Injected filesystem/hashing callbacks preserving parent-module monkeypatch compatibility."""

    reparse_fn: Callable[[Path], bool]
    compute_sha_fn: Callable[[Union[str, Path]], str]
    eol_match_fn: Callable[[Union[str, Path], str], bool]
    scan_dir_fn: Callable[[Path], Dict[str, str]]


@dataclass(frozen=True, slots=True)
class _OracleEntryCtx:
    """Immutable per-manifest verification context passed to entry validators."""

    resolved_target: Path
    parent_bound: Path
    target_is_file: bool
    pre_resolved: bool
    live_verified: bool
    ops: OracleVerifyOps


def compute_combined_sha256(files_map: Dict[str, str]) -> str:
    """Calcola l'impronta combinata deterministica della mappa file."""
    return hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()


def _lock_mutex(target_root: Path) -> FailClosedNamedMutex:
    mutex_name = get_named_mutex_name(target_root.resolve(), "Local\\NK_OracleLock", chars=12)
    return FailClosedNamedMutex(mutex_name, wait_ms=5000)


def _resolve_single_sibling_hash(
    resolved_target: Path,
    bound_root: Path,
    raw_rel: Any,
    live_map: Dict[str, str],
    ops: OracleVerifyOps,
) -> Optional[str]:
    if not isinstance(raw_rel, str) or "\x00" in raw_rel:
        return None
    rel_str = raw_rel.replace("\\", "/")
    if not rel_str.startswith("../") or rel_str in live_map:
        return None
    ext_raw = resolved_target / rel_str
    if ops.reparse_fn(ext_raw):
        return f"reparse:{rel_str}"
    try:
        ext_cand = ext_raw.resolve()
    except (OSError, ValueError):
        return f"escaped:{rel_str}"
    if ext_cand != bound_root and bound_root not in ext_cand.parents:
        return f"escaped:{rel_str}"
    if ext_cand.is_file():
        live_map[raw_rel] = ops.compute_sha_fn(ext_cand)
    return None


def _collect_sibling_hashes(
    resolved_target: Path,
    saved_files: Dict[str, Any],
    live_map: Dict[str, str],
    ops: OracleVerifyOps,
    *,
    is_governance_lock: bool = False,
) -> List[str]:
    escape_errors: List[str] = []
    bound_root = resolved_target.parent.resolve()
    if is_governance_lock:
        try:
            live_map.update(collect_extra_governance_tcb_hashes(bound_root))
        except ValueError as exc:
            escape_errors.append(str(exc))
    for raw_rel in saved_files:
        err = _resolve_single_sibling_hash(resolved_target, bound_root, raw_rel, live_map, ops)
        if err is not None:
            escape_errors.append(err)
    return escape_errors


def _collect_live_hash_map(
    resolved_target: Path,
    saved_files: Dict[str, Any],
    current_map: Optional[Dict[str, str]],
    ops: OracleVerifyOps,
    *,
    is_governance_lock: bool = False,
) -> Tuple[Dict[str, str], List[str]]:
    """Costruisce la mappa live corrente rilevando file aggiunti, reparse e sibling ../."""
    if current_map is not None:
        return dict(current_map), []
    if ops.reparse_fn(resolved_target):
        return {}, [f"reparse:{resolved_target.name}"]
    if resolved_target.is_file():
        return {resolved_target.name: ops.compute_sha_fn(resolved_target)}, []
    try:
        live_map = ops.scan_dir_fn(resolved_target)
    except ValueError as exc:
        return {}, [str(exc)]
    sib_errs = _collect_sibling_hashes(
        resolved_target, saved_files, live_map, ops, is_governance_lock=is_governance_lock
    )
    return live_map, sib_errs


def _is_safe_live_rel(rel: Any) -> bool:
    if not isinstance(rel, str) or not rel or ":" in rel or "\x00" in rel:
        return False
    norm = rel.replace("\\", "/")
    return not norm.startswith("/") and ".." not in norm.split("/")


def _resolve_safe_entry_path(
    ctx: _OracleEntryCtx, rel: Any
) -> Tuple[Optional[Path], Optional[str]]:
    if ctx.target_is_file:
        return ctx.resolved_target, None
    rel_str = str(rel).replace("\\", "/")
    cand_raw = ctx.resolved_target / rel_str
    try:
        cand_path = cand_raw.resolve()
    except (OSError, ValueError):
        return None, f"escaped:{rel}"
    raw_b = ctx.parent_bound if rel_str.startswith("../") else ctx.resolved_target
    bound = raw_b if ctx.pre_resolved else raw_b.resolve()
    if cand_path != bound and bound not in cand_path.parents:
        return None, f"escaped:{rel}"
    if ctx.ops.reparse_fn(cand_raw) or ctx.ops.reparse_fn(cand_path):
        return None, f"reparse:{rel}"
    return cand_path, None


def _is_fast_verified_match(
    live_verified: bool, cur_sha: Optional[str], old_sha: Any, rel: Any
) -> bool:
    return (
        live_verified
        and cur_sha is not None
        and cur_sha.lower() == str(old_sha).lower()
        and _is_safe_live_rel(rel)
    )


def _record_oracle_sha_diff(
    rel: Any,
    cur_sha: Optional[str],
    old_sha: Any,
    cand_path: Path,
    effective_map: Dict[str, str],
    mismatches: List[str],
    eol_match_fn: Callable[[Union[str, Path], str], bool],
) -> None:
    if cur_sha is None:
        mismatches.append(f"deleted:{rel}")
    elif cur_sha.lower() != str(old_sha).lower():
        if eol_match_fn(cand_path, str(old_sha)):
            effective_map[rel] = str(old_sha)
        else:
            mismatches.append(f"modified:{rel}")


def _check_saved_oracle_entry(
    rel: Any,
    old_sha: Any,
    ctx: _OracleEntryCtx,
    live_map: Dict[str, str],
    effective_map: Dict[str, str],
    mismatches: List[str],
) -> None:
    if not isinstance(rel, str) or not rel.strip() or "\x00" in rel:
        mismatches.append(f"invalid_key:{rel!r}")
        return
    if not is_valid_sha256_hex(old_sha):
        mismatches.append(f"invalid_digest:{rel}")
        return
    cur_sha = live_map.get(rel)
    if _is_fast_verified_match(ctx.live_verified, cur_sha, old_sha, rel):
        return
    cand_path, err_tag = _resolve_safe_entry_path(ctx, rel)
    if err_tag is not None or cand_path is None:
        mismatches.append(err_tag or f"escaped:{rel}")
        return
    _record_oracle_sha_diff(
        rel, cur_sha, old_sha, cand_path, effective_map, mismatches, ctx.ops.eol_match_fn
    )


def _validate_oracle_entries_and_combined(
    resolved_target: Path,
    saved: Dict[str, Any],
    live_map: Dict[str, str],
    mismatches: List[str],
    ops: OracleVerifyOps,
    *,
    live_verified: bool = False,
    allow_pinned_subset: bool = False,
) -> bool:
    """Compare digests for saved entries, unexpected additions (unless pinned_subset), combined."""
    saved_files: Dict[str, Any] = saved["files"]
    mode_low = str(saved.get("mode") or "").strip().lower()
    is_pinned_subset = allow_pinned_subset and mode_low == "pinned_subset"
    effective_map = (
        {k: v for k, v in live_map.items() if k in saved_files}
        if is_pinned_subset
        else dict(live_map)
    )
    saved_combined = saved.get("combined_sha256")
    if not is_valid_sha256_hex(saved_combined):
        mismatches.append("invalid_combined_sha256")
    res_target = resolved_target.resolve()
    ctx = _OracleEntryCtx(
        resolved_target=res_target,
        parent_bound=res_target.parent.resolve(),
        target_is_file=res_target.is_file(),
        pre_resolved=True,
        live_verified=live_verified,
        ops=ops,
    )
    for rel, old_sha in saved_files.items():
        _check_saved_oracle_entry(rel, old_sha, ctx, live_map, effective_map, mismatches)
    if not is_pinned_subset:
        for rel in live_map:
            if rel not in saved_files:
                mismatches.append(f"added:{rel}")
    return (
        isinstance(saved_combined, str)
        and compute_combined_sha256(effective_map) != saved_combined.lower()
    )


def _resolve_gov_repo_root(lock_path: Path, resolved_target: Path) -> Path:
    res_lock = lock_path.resolve()
    if res_lock.parent.name == "nk_tracking":
        return res_lock.parent.parent
    return resolved_target.parent


def _check_gov_lock_hmac_mismatch(
    lock_path: Path,
    resolved_target: Path,
    saved: Dict[str, Any],
    mismatches: List[str],
    *,
    require_hmac: Optional[bool] = None,
    key_path: Optional[Union[str, Path]] = None,
) -> Tuple[bool, str]:
    is_gov = lock_path.name.lower() == "governance_lock.json"
    if not (is_gov or bool(require_hmac) or has_forbidden_inline_hmac(saved)):
        return False, "NOT_APPLICABLE"
    repo_root = _resolve_gov_repo_root(lock_path, resolved_target)
    strict_req = (
        requires_governance_hmac(repo_root, lock_path)
        if require_hmac is None
        else bool(require_hmac)
    )
    seal_ok, seal_reason = verify_governance_lock_seal(
        repo_root, saved, lock_path, key_path=key_path, require_seal=strict_req
    )
    if not seal_ok:
        mismatches.append(f"governance_lock_hmac:{seal_reason}")
        return False, "FAILED"
    return strict_req, ("VERIFIED" if strict_req else "UNVERIFIED_MANIFEST_ONLY")


def _load_saved_oracle_lock(
    lock_path: Path, ops: OracleVerifyOps
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    if ops.reparse_fn(lock_path) or not lock_path.is_file():
        err = {
            "status": "FAIL: oracle_lock missing",
            "passed": False,
            "mismatches": ["Lock file not found"],
        }
        return None, err
    try:
        saved = json.loads(
            lock_path.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook
        )
    except Exception as exc:
        err = {
            "status": "FAIL: oracle_lock corrupt",
            "passed": False,
            "mismatches": [f"Corrupt lock file: {exc}"],
        }
        return None, err
    if not isinstance(saved, dict) or not isinstance(saved.get("files"), dict):
        err = {
            "status": "FAIL: oracle_lock invalid",
            "passed": False,
            "mismatches": ["Invalid lock schema"],
        }
        return None, err
    if not saved["files"]:
        err = {
            "status": "FAIL: oracle_lock empty",
            "passed": False,
            "mismatches": ["Empty oracle_lock files map"],
        }
        return None, err
    return saved, None


def _verify_oracle_lock_unlocked(
    lock_path: Path,
    resolved_target: Path,
    current_map: Optional[Dict[str, str]],
    ops: OracleVerifyOps,
    *,
    require_hmac: Optional[bool] = None,
) -> Dict[str, Any]:
    """Legge e verifica oracle_lock.json assumendo mutex Local\\NK_OracleLock gia acquisito."""
    saved, err_res = _load_saved_oracle_lock(lock_path, ops)
    if err_res is not None or saved is None:
        return err_res or {"status": "FAIL: oracle_lock invalid", "passed": False, "mismatches": []}
    is_gov = lock_path.name.lower() == "governance_lock.json"
    live_map, mismatches = _collect_live_hash_map(
        resolved_target, saved["files"], current_map, ops, is_governance_lock=is_gov
    )
    combined_mismatch = _validate_oracle_entries_and_combined(
        resolved_target,
        saved,
        live_map,
        mismatches,
        ops,
        live_verified=(current_map is None),
        allow_pinned_subset=(lock_path.name.lower() == "oracle_lock.json"),
    )
    seal_verified, hmac_status = _check_gov_lock_hmac_mismatch(
        lock_path, resolved_target, saved, mismatches, require_hmac=require_hmac
    )
    if mismatches or combined_mismatch:
        return {
            "status": "FAIL: oracle_lock mismatch",
            "passed": False,
            "hmac_status": hmac_status,
            "seal_verified": False,
            "mismatches": mismatches or ["combined_sha256_mismatch"],
        }
    out: Dict[str, Any] = {
        "status": "VERIFIED",
        "passed": True,
        "files_count": len(live_map),
        "mismatches": [],
    }
    if is_gov:
        out["hmac_status"] = hmac_status
        out["seal_verified"] = seal_verified
    return out


def _run_under_oracle_mutex(
    resolved_target: Path, action_fn: Callable[[], Dict[str, Any]], *, verify_mode: bool
) -> Dict[str, Any]:
    try:
        with _lock_mutex(resolved_target):
            return action_fn()
    except (TimeoutError, OSError) as exc:
        if verify_mode:
            return {
                "status": "FAIL: oracle_lock mutex",
                "passed": False,
                "mismatches": [f"mutex_acquire_failed:{exc}"],
            }
        return {"status": "ERROR", "passed": False, "error": f"mutex_acquire_failed:{exc}"}


def _is_commit_train_seqlock_writing(repo_root: Path) -> bool:
    """True se il Commit Train di repo_root riporta seqlock_writing=True."""
    try:
        from _internal.nk_common.commit_train_store import (
            has_commit_train_store,
            read_commit_train_head,
        )

        if not has_commit_train_store(repo_root):
            return False
        head = read_commit_train_head(repo_root, verify_hmac=False)
        sl_seq = head.get("seqlock_seq")
        odd_seq = isinstance(sl_seq, int) and not isinstance(sl_seq, bool) and sl_seq % 2 == 1
        return bool(head.get("seqlock_writing")) or odd_seq
    except (OSError, ValueError, TypeError, TimeoutError):
        return False


def _should_retry_seqlock(
    attempt: int, current_map: Optional[Dict[str, str]], repo_root: Optional[Path]
) -> bool:
    return (
        attempt < 3
        and current_map is None
        and repo_root is not None
        and _is_commit_train_seqlock_writing(repo_root)
    )


def verify_oracle_lock_with_ops(
    lock_path: Path,
    resolved_target: Path,
    current_map: Optional[Dict[str, str]],
    ops: OracleVerifyOps,
    *,
    require_hmac: Optional[bool] = None,
) -> Dict[str, Any]:
    """Verify an oracle/governance lock manifest with Commit-Train seqlock retry."""
    res_lp = lock_path.resolve()
    repo_root = res_lp.parent.parent if res_lp.parent.name == "nk_tracking" else None
    res: Dict[str, Any] = {"status": "FAIL: oracle_lock", "passed": False, "mismatches": []}
    for attempt in range(4):
        if _should_retry_seqlock(attempt, current_map, repo_root):
            time.sleep(0.05)
            continue
        res = _run_under_oracle_mutex(
            resolved_target,
            lambda: _verify_oracle_lock_unlocked(
                lock_path, resolved_target, current_map, ops, require_hmac=require_hmac
            ),
            verify_mode=True,
        )
        if res.get("passed") or not _should_retry_seqlock(attempt, current_map, repo_root):
            return res
        time.sleep(0.05)
    return res


def _relative_oracle_target(resolved_target: Path, lock_path: Path) -> str:
    """Restituisce il percorso target relativo alla directory del lock file."""
    try:
        return os.path.relpath(resolved_target, lock_path.parent.resolve()).replace("\\", "/")
    except ValueError:
        return resolved_target.as_posix()


def build_oracle_lock_payload_dict(
    lock_file: Union[str, Path],
    target_root: Union[str, Path],
    files_map: Dict[str, str],
    *,
    sign_hmac: bool = False,
    hmac_key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Costruisce in RAM il dict manifest (gov-manifest-v2 per governance_lock.json)."""
    _ = sign_hmac, hmac_key_path
    lock_path, resolved_target = Path(lock_file), Path(target_root).resolve()
    if lock_path.name.lower() == "governance_lock.json":
        return build_governance_manifest_dict(lock_path, resolved_target, files_map)
    return {
        "target": _relative_oracle_target(resolved_target, lock_path),
        "files": files_map,
        "combined_sha256": compute_combined_sha256(files_map),
    }


def _write_lock_and_seal_unlocked(
    lock_path: Path,
    resolved_target: Path,
    payload: Dict[str, Any],
    files_count: int,
    ops: OracleVerifyOps,
    *,
    sign_hmac: bool,
    hmac_key_path: Optional[Union[str, Path]],
) -> Dict[str, Any]:
    raw_json = json.dumps(payload, indent=2, ensure_ascii=False)
    ok, err = atomic_write_text(lock_path, raw_json, reparse_check=ops.reparse_fn)
    if not ok:
        return {"status": "ERROR", "passed": False, "error": str(err or "write_failed")}
    combined = str(payload["combined_sha256"])
    if sign_hmac and lock_path.name.lower() == "governance_lock.json":
        seal_res = write_governance_lock_seal(
            _resolve_gov_repo_root(lock_path, resolved_target), lock_path, key_path=hmac_key_path
        )
        if not seal_res.get("passed"):
            err_msg = str(seal_res.get("error") or "seal_write_failed")
            return {"status": "ERROR", "passed": False, "error": err_msg}
        return {
            "status": "LOCKED",
            "passed": True,
            "files_count": files_count,
            "combined_sha256": combined,
            "hmac_status": "VERIFIED",
            "seal_path": seal_res.get("seal_path"),
        }
    return {
        "status": "LOCKED",
        "passed": True,
        "files_count": files_count,
        "combined_sha256": combined,
    }


def write_oracle_lock_with_ops(
    lock_file: Union[str, Path],
    target_root: Union[str, Path],
    files_map: Dict[str, str],
    ops: OracleVerifyOps,
    *,
    sign_hmac: bool = False,
    hmac_key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Write oracle_lock.json atomically and optional EX-06 gov-seal-v1 under lock mutex."""
    if not files_map:
        return {"status": "ERROR", "passed": False, "error": "empty_files_map"}
    raw_target = Path(target_root)
    if ops.reparse_fn(raw_target):
        return {
            "status": "ERROR",
            "passed": False,
            "error": f"reparse_point_target_root:{raw_target}",
        }
    lock_path, resolved_target = Path(lock_file), raw_target.resolve()
    payload = build_oracle_lock_payload_dict(lock_path, resolved_target, files_map)

    def _do_write() -> Dict[str, Any]:
        return _write_lock_and_seal_unlocked(
            lock_path,
            resolved_target,
            payload,
            len(files_map),
            ops,
            sign_hmac=sign_hmac,
            hmac_key_path=hmac_key_path,
        )

    return _run_under_oracle_mutex(resolved_target, _do_write, verify_mode=False)


__all__ = [
    "OracleVerifyOps",
    "build_oracle_lock_payload_dict",
    "compute_combined_sha256",
    "verify_oracle_lock_with_ops",
    "write_oracle_lock_with_ops",
]
