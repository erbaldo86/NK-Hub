# -*- coding: utf-8 -*-
"""Helper pure-stdlib per evidence cache HMAC su --pytest-isolated di platform_runner."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from _internal.nk_common.evidence_cache import (
    build_evidence_cache_key,
    compute_prod_tree_fingerprint,
    hash_sequence,
    read_cached_evidence,
    write_cached_evidence,
)
from _internal.nk_common.lane_paths import resolve_staging_dir
from _internal.nk_common.staging_manifest import compute_staging_manifest_sha256, is_reparse_entry
from _internal.nk_common.win32_mutex import repo_path_hash12

_HOLDOUT_TOKENS: Tuple[str, ...] = (
    "holdout",
    "oracle_holdout",
    "evals",
    "benchmark_suite",
    "canary",
    "skill_golden_eval_set",
)


def _has_holdout_token(norm_path: str) -> bool:
    return any(tok in norm_path for tok in _HOLDOUT_TOKENS)


def _tree_has_holdout_path(base_root: Path, cand: Path) -> bool:
    if is_reparse_entry(cand):
        return False
    if cand.is_file():
        return _has_holdout_token(cand.relative_to(base_root).as_posix().lower())
    if not cand.is_dir():
        return False
    for cur_dir, dirs, files in os.walk(cand, followlinks=False):
        cur_p = Path(cur_dir)
        dirs[:] = [d for d in dirs if d != "__pycache__" and not is_reparse_entry(cur_p / d)]
        for name in (*dirs, *files):
            item_p = cur_p / name
            if not is_reparse_entry(item_p) and _has_holdout_token(item_p.relative_to(base_root).as_posix().lower()):
                return True
    return False


def _resolve_safe_stg_dir(ws_root: Path, lane_id: Optional[str]) -> Optional[Path]:
    try:
        stg_dir, _ = resolve_staging_dir(ws_root, lane_id=lane_id)
        return stg_dir
    except (OSError, ValueError):
        return None


def _target_matches_holdout_on_disk(raw_t: str, roots: Tuple[Path, ...]) -> bool:
    clean_t = str(raw_t or "").split("::", 1)[0].strip()
    if not clean_t:
        return False
    for base in roots:
        cand = (base / clean_t).resolve()
        if (cand == base or cand.is_relative_to(base)) and _tree_has_holdout_path(base, cand):
            return True
    return False


def _any_expanded_target_holdout(targets: Sequence[str], ws_root: Path, lane_id: Optional[str]) -> bool:
    root_res = Path(ws_root).resolve()
    stg_dir = _resolve_safe_stg_dir(root_res, lane_id)
    roots: Tuple[Path, ...] = (root_res, stg_dir) if stg_dir is not None else (root_res,)
    return any(_target_matches_holdout_on_disk(raw_t, roots) for raw_t in targets)


def is_holdout_target(
    targets: Sequence[str],
    extra_args: Sequence[str] = (),
    *,
    ws_root: Optional[Path] = None,
    lane_id: Optional[str] = None,
) -> bool:
    """True se almeno un target (o path espanso su disco) o argomento richiama holdout/evals."""
    for item in (*targets, *extra_args):
        if _has_holdout_token(str(item or "").replace("\\", "/").lower()):
            return True
    return ws_root is not None and _any_expanded_target_holdout(targets, ws_root, lane_id)


def _compute_runner_staging_sha(
    ws_root: Path, apply_overlay: bool, lane_id: Optional[str]
) -> Tuple[str, bool]:
    _ = apply_overlay
    try:
        stg_dir, norm_lane = resolve_staging_dir(ws_root, lane_id=lane_id)
        excl = norm_lane is None and stg_dir.name == ".staging"
        sha = compute_staging_manifest_sha256(stg_dir, exclude_lanes=excl) if stg_dir.exists() else ""
        return sha, True
    except (OSError, ValueError):
        return "", False


def _build_runner_cache_key(
    ws_root: Path,
    targets_tup: Tuple[str, ...],
    extra_args: Tuple[str, ...],
    coverage: bool,
    apply_overlay: bool,
    lane_id: Optional[str],
    stg_sha: str,
) -> str:
    args_tokens = [
        *extra_args,
        f"cov={bool(coverage)}",
        f"overlay={bool(apply_overlay)}",
        f"addopts={os.environ.get('PYTEST_ADDOPTS', '')}",
        f"workers={os.environ.get('NK_PYTEST_WORKERS', '')}",
        f"model_profile={os.environ.get('NK_MODEL_PROFILE', '')}",
    ]
    return build_evidence_cache_key(
        repo_hash12=repo_path_hash12(ws_root),
        lane_id=lane_id,
        staging_manifest_sha256=stg_sha,
        command_kind="pytest_isolated",
        targets_hash=hash_sequence(targets_tup),
        args_hash=hash_sequence(args_tokens),
        profile="pytest",
        prod_tree_fingerprint=compute_prod_tree_fingerprint(ws_root),
    )


def _resolve_runner_cache_ctx(
    args: object,
    ws_root: Path,
    targets_tup: Tuple[str, ...],
    extra_args: Tuple[str, ...],
    coverage: bool,
    apply_overlay: bool,
    lane_id: Optional[str],
) -> Tuple[bool, bool, str, str]:
    use_cache = bool(getattr(args, "use_evidence_cache", False))
    holdout_blocked = bool(getattr(args, "verify_holdout", False)) or is_holdout_target(
        targets_tup, extra_args, ws_root=ws_root, lane_id=lane_id
    )
    no_cache = bool(getattr(args, "no_cache", False)) or holdout_blocked or not use_cache
    if no_cache:
        return True, holdout_blocked, "", ""
    stg_sha, hash_ok = _compute_runner_staging_sha(ws_root, apply_overlay, lane_id)
    if not hash_ok:
        return True, holdout_blocked, "", ""
    cache_key = _build_runner_cache_key(ws_root, targets_tup, extra_args, coverage, apply_overlay, lane_id, stg_sha)
    return False, holdout_blocked, stg_sha, cache_key


def run_pytest_isolated_with_cache(
    args: object,
    ws_root: Path,
    targets_tup: Tuple[str, ...],
    extra_args: Tuple[str, ...],
    run_fn: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    """Esegue run_detached_pytest usando evidence cache HMAC solo se opt-in, no holdout e exit_code==0."""
    timeout_val = getattr(args, "timeout", None)
    coverage = bool(getattr(args, "coverage", False))
    eff_timeout = float(timeout_val) if timeout_val is not None else (300.0 if coverage else 180.0)
    apply_overlay = bool(getattr(args, "overlay_staging", False))
    lane_id = getattr(args, "lane_id", None)
    no_cache, holdout_blocked, stg_sha, cache_key = _resolve_runner_cache_ctx(
        args, ws_root, targets_tup, extra_args, coverage, apply_overlay, lane_id
    )
    if not no_cache:
        cached = read_cached_evidence(
            ws_root, cache_key, command_kind="pytest_isolated",
            staging_manifest_sha256=stg_sha, lane_id=lane_id, verify_holdout=holdout_blocked, no_cache=no_cache,
        )
        if isinstance(cached, dict) and int(cached.get("exit_code", 1)) == 0 and bool(cached.get("success", False)):
            out = dict(cached)
            out["cache_hit"] = True
            return out

    res = run_fn(
        workspace_root=ws_root, targets=targets_tup, extra_args=extra_args,
        timeout_sec=eff_timeout, coverage=coverage, apply_overlay=apply_overlay, lane_id=lane_id,
    )
    if not no_cache and int(res.get("exit_code", 1)) == 0 and bool(res.get("success", False)):
        write_cached_evidence(
            ws_root, cache_key, res, command_kind="pytest_isolated",
            staging_manifest_sha256=stg_sha, lane_id=lane_id, verify_holdout=holdout_blocked, no_cache=no_cache,
        )
    return res
