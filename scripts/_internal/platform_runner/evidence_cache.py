# [ROLE]: Holdout detection, preview detection, and HMAC evidence-cached isolated pytest runner.
"""Helper isolati per holdout detection, preview mirror e evidence cache HMAC di platform_runner."""

from __future__ import annotations

import inspect
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from _internal.nk_common.io import compute_staging_manifest_sha256, is_reparse_entry
from _internal.nk_common.nvme_storage_guards import (
    is_cloud_mount_path,
    is_temp_workspace,
    repo_path_hash12,
    resolve_local_appdata_dir,
)
from _internal.nk_common.paths import resolve_staging_dir
from _internal.nk_common.project_layout import resolve_project_layout
from _internal.nk_common.tas_ssot_io import (
    build_evidence_cache_key,
    compute_prod_tree_fingerprint,
    hash_sequence,
    read_cached_evidence,
    write_cached_evidence,
)

_HOLDOUT_TOKENS: Tuple[str, ...] = (
    "holdout",
    "oracle_holdout",
    "evals",
    "benchmark_suite",
    "canary",
    "skill_golden_eval_set",
)
_PREVIEW_MIRROR_PREFIXES: Tuple[str, ...] = ("nk_ap_preview_", "nk_preview_", "ap_preview_")


def _temp_relative_parts(resolved: Path) -> Tuple[str, ...]:
    roots = [Path(tempfile.gettempdir()).resolve()] + [
        Path(v).resolve() for k in ("TEMP", "TMP", "TMPDIR") if (v := os.environ.get(k, "").strip())
    ]
    if env_la := os.environ.get("LOCALAPPDATA", "").strip():
        roots.append((Path(env_la) / "Temp").resolve())
    try:
        roots.append((resolve_local_appdata_dir() / "Temp").resolve())
    except OSError:
        pass
    matched = [r for r in roots if resolved.is_relative_to(r)]
    if not matched:
        return ()
    deepest = max(matched, key=lambda r: len(r.parts))
    return resolved.relative_to(deepest).parts


def _is_preview_temp_mirror(ws_root: Path) -> bool:
    """True se ws_root e un preview mirror effimero in TEMP (MINOR-R3-02)."""
    resolved = Path(ws_root).resolve()
    if not is_temp_workspace(resolved) or is_cloud_mount_path(resolved):
        return False
    return any(
        (low := part.lower()).startswith(pfx) and len(low) > len(pfx)
        for part in _temp_relative_parts(resolved)
        for pfx in _PREVIEW_MIRROR_PREFIXES
    )


def _resolve_default_pytest_targets(
    raw_targets: Tuple[str, ...],
    ws_root: Path,
    *,
    staging_dir: Optional[Path] = None,
) -> Tuple[str, ...]:
    if raw_targets == ("tests",):
        if py_tests_dir := resolve_project_layout(ws_root, staging_dir=staging_dir).get(
            "python_tests_dir"
        ):
            return (py_tests_dir,)
    return raw_targets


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
        for name in files:
            if not name.endswith(".py"):
                continue
            item_p = cur_p / name
            if not is_reparse_entry(item_p) and _has_holdout_token(
                item_p.relative_to(base_root).as_posix().lower()
            ):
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


def _any_expanded_target_holdout(
    targets: Sequence[str], ws_root: Path, lane_id: Optional[str]
) -> bool:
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
        sha = (
            compute_staging_manifest_sha256(stg_dir, exclude_lanes=excl) if stg_dir.exists() else ""
        )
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
    cache_key = _build_runner_cache_key(
        ws_root, targets_tup, extra_args, coverage, apply_overlay, lane_id, stg_sha
    )
    return False, holdout_blocked, stg_sha, cache_key


def _invoke_detached_pytest(
    run_fn: Callable[..., Dict[str, Any]],
    base_kw: Dict[str, Any],
    *,
    cov_json_out: Optional[Path],
    skip_mirror: bool,
) -> Dict[str, Any]:
    """Inoltra cov_json_out e skip_mirror solo se accettati da run_fn (retrocompatibilita stub)."""
    eff_kw = dict(base_kw)
    try:
        params = inspect.signature(run_fn).parameters
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        params, has_varkw = {}, False
    if cov_json_out is not None and (has_varkw or "cov_json_out" in params):
        eff_kw["cov_json_out"] = cov_json_out
    if skip_mirror and (has_varkw or "skip_mirror" in params):
        eff_kw["skip_mirror"] = True
    return run_fn(**eff_kw)


def _resolve_preview_and_cov_opts(
    args: object,
    ws_root: Path,
    apply_overlay: bool,
    lane_id: Optional[str],
) -> Tuple[Optional[Path], bool, bool]:
    raw_cov_out = getattr(args, "cov_json_out", None)
    cov_json_out = Path(raw_cov_out) if raw_cov_out else None
    is_temp_preview = _is_preview_temp_mirror(ws_root) and not apply_overlay and not lane_id
    eff_skip_mirror = bool(getattr(args, "skip_mirror", False)) or is_temp_preview
    force_no_cache = eff_skip_mirror or (cov_json_out is not None)
    return cov_json_out, eff_skip_mirror, force_no_cache


def _maybe_add_backend_pythonpath(
    ws_root: Path, eff_targets: Tuple[str, ...], extra_args: Tuple[str, ...]
) -> Tuple[str, ...]:
    if (
        (ws_root / "backend").is_dir()
        and any(str(t).startswith("backend") for t in eff_targets)
        and not any("pythonpath" in str(a) for a in extra_args)
    ):
        return (*extra_args, "-o", "pythonpath=backend")
    return extra_args


def run_pytest_isolated_with_cache(
    args: object,
    ws_root: Path,
    targets_tup: Tuple[str, ...],
    extra_args: Tuple[str, ...],
    run_fn: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Esegue run_detached_pytest usando evidence cache HMAC solo se opt-in, no holdout e exit_code==0.
    """
    timeout_val = getattr(args, "timeout", None)
    coverage = bool(getattr(args, "coverage", False))
    eff_timeout = float(timeout_val) if timeout_val is not None else (300.0 if coverage else 180.0)
    apply_overlay = bool(getattr(args, "overlay_staging", False))
    lane_id = getattr(args, "lane_id", None)
    cov_json_out, eff_skip_mirror, force_no_cache = _resolve_preview_and_cov_opts(
        args, ws_root, apply_overlay, lane_id
    )
    stg_dir = _resolve_safe_stg_dir(ws_root, lane_id) if (apply_overlay or lane_id) else None
    eff_targets = _resolve_default_pytest_targets(tuple(targets_tup), ws_root, staging_dir=stg_dir)
    eff_extra = _maybe_add_backend_pythonpath(ws_root, eff_targets, extra_args)
    no_cache, holdout_blocked, stg_sha, cache_key = _resolve_runner_cache_ctx(
        args, ws_root, eff_targets, eff_extra, coverage, apply_overlay, lane_id
    )
    no_cache = no_cache or force_no_cache
    if not no_cache:
        cached = read_cached_evidence(
            ws_root,
            cache_key,
            command_kind="pytest_isolated",
            staging_manifest_sha256=stg_sha,
            lane_id=lane_id,
            verify_holdout=holdout_blocked,
            no_cache=no_cache,
        )
        if (
            isinstance(cached, dict)
            and int(cached.get("exit_code", 1)) == 0
            and bool(cached.get("success", False))
        ):
            out = dict(cached)
            out["cache_hit"] = True
            return out

    res = _invoke_detached_pytest(
        run_fn,
        {
            "workspace_root": ws_root,
            "targets": eff_targets,
            "extra_args": eff_extra,
            "timeout_sec": eff_timeout,
            "coverage": coverage,
            "apply_overlay": apply_overlay,
            "lane_id": lane_id,
        },
        cov_json_out=cov_json_out,
        skip_mirror=eff_skip_mirror,
    )
    if not no_cache and int(res.get("exit_code", 1)) == 0 and bool(res.get("success", False)):
        write_cached_evidence(
            ws_root,
            cache_key,
            res,
            command_kind="pytest_isolated",
            staging_manifest_sha256=stg_sha,
            lane_id=lane_id,
            verify_holdout=holdout_blocked,
            no_cache=no_cache,
        )
    return res


__all__ = (
    "_HOLDOUT_TOKENS",
    "_PREVIEW_MIRROR_PREFIXES",
    "_any_expanded_target_holdout",
    "_build_runner_cache_key",
    "_compute_runner_staging_sha",
    "_has_holdout_token",
    "_invoke_detached_pytest",
    "_is_preview_temp_mirror",
    "_maybe_add_backend_pythonpath",
    "_resolve_default_pytest_targets",
    "_resolve_preview_and_cov_opts",
    "_resolve_runner_cache_ctx",
    "_resolve_safe_stg_dir",
    "_target_matches_holdout_on_disk",
    "_temp_relative_parts",
    "_tree_has_holdout_path",
    "is_holdout_target",
    "run_pytest_isolated_with_cache",
)
