# -*- coding: utf-8 -*-
# [ROLE]: Isolated python -I -S pre-swap/post-swap canaries, JSON validation, and cleanup.
"""Canary Pre-Swap/Post-Swap python -I -S, validazione JSON staging, cleanup e purge bytecode."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.code_shape_metrics import merge_policy_dicts
from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.nk_project_contract import (
    DEFAULT_BASELINE_REL,
    POLICY_REL,
    ProjectContract,
    is_legacy_v1_baseline,
    load_project_contract,
    normalize_safe_baseline_rel,
)
from _internal.nk_common.nvme_base_cache import safe_rmtree
from _internal.nk_common.nvme_storage_guards import ensure_nvme_local_dir

from .canary_mirror_helpers import (  # noqa: F401
    _CANARY_ENV_KEYS,
    _CANARY_PROBE,
    _CORE_CANARY_PREFIX,
    _CORE_VERIFIER_ENTRYPOINTS,
    _EXT_MIRROR_SKIP_DIRS,
    _GOLDEN_CORE_PROBE,
    _HOOK_CANARY_EXACT,
    _HOOK_CANARY_PREFIXES,
    _LIVE_CANARY_ENV_KEYS,
    _LIVE_CANARY_PROBE,
    _assert_safe_canary_path,
    _build_canary_env,
    _build_isolated_canary_env,
    _copy_hook_roots,
    _copy_tree_no_reparse,
    _entries_touch_hook,
    _is_scandir_reparse,
    _link_or_copy_file,
    _materialize_minimal_hook_mirror,
    _safe_rel_under_mir,
    _should_keep_canary_env_key,
    _touches_hook_surface,
    _unlink_deleted_hook_files,
    _write_clean_bytes,
    _write_staged_hook_files,
)
from .canary_staging_cleanup import (  # noqa: F401
    _cleanup_promoted_staging,
    _collect_touched_pycache_dirs,
    _purge_dir_bytecode,
    _purge_production_bytecode,
    _purge_residual_staging_files,
    _remove_pycache_dirs,
    _rmdir_empty_staging_dirs,
    _sync_staging_gitkeep,
    _unlink_promoted_targets,
    validate_staging_json_files,
)
from .constants import TwoPhaseCommitError, _is_reparse_point, _win_long_path
from .hooks_canary_validator import (  # noqa: F401
    _EXT_LIVE_PY_DIRS,
    _EXT_POST_SWAP_CONFIGS,
    _HOOKS_JSON_REL,
    _assert_hooks_json_preserves_pretooluse,
    _assert_item_no_ro_write_abuse,
    _assert_preinvocation_valid,
    _cmd_has_ro_only,
    _extract_ext_staged_entry,
    _has_pretooluse_hook_gate,
    _has_py_nk_hook_target,
    _has_ro_or_catchall_matcher,
    _has_valid_hook_tokens,
    _has_valid_item_cmd,
    _is_valid_preinvocation_cmd,
    _is_valid_pretooluse_cmd,
    _item_cmds,
    _item_has_ro_only_cmd,
    _item_has_valid_pretooluse,
    _item_has_valid_ro_pretooluse,
    _item_is_catchall_star,
    _normalize_canary_rel,
    _run_ext_pytest_collect_smoke,
    _run_ext_tsc_smoke,
    _tok_is_valid_hook_step,
    _validate_ext_staged_syntax,
)
from .tier_classifier import VERIFIER_ENTRYPOINTS, classify_repo_role


def _compute_required_verifiers(root: Path) -> Sequence[str]:
    if classify_repo_role(root) != "HUB_SOVEREIGN":
        return tuple()
    req, is_full_hub = list(_CORE_VERIFIER_ENTRYPOINTS), (root / ".agents" / "skills").is_dir()
    for rel in VERIFIER_ENTRYPOINTS:
        if rel not in req and (is_full_hub or (root / rel).is_file()):
            req.append(rel)
    return req


def _should_run_hook_canary(
    root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]],
) -> bool:
    if not _touches_hook_surface(to_promote, validated_deletions):
        return False
    return (root / "scripts" / "nk_hook_gate.py").is_file() or any(
        _normalize_canary_rel(e[1]) == "scripts/nk_hook_gate.py" for e in to_promote
    )


def _format_probe_err(proc: subprocess.CompletedProcess[str]) -> str:
    raw = (proc.stderr or proc.stdout).strip()
    return raw if len(raw) <= 300 else f"{raw[:90]} ... {raw[-210:]}"


def _assert_canary_proc_ok(proc: subprocess.CompletedProcess[str]) -> None:
    if proc.returncode != 0:
        raise TwoPhaseCommitError(
            f"Canary Pre-Swap python -S fallito (rc={proc.returncode}): {_format_probe_err(proc)}"
        )
    parsed = json.loads((proc.stdout or "").strip())
    if parsed != {"ok": True}:
        raise TwoPhaseCommitError(f"Output Canary Pre-Swap non valido: {parsed!r}")


def _run_canary_probe(
    target_dir: Path,
    probe_src: str,
    env_keys: Sequence[str],
    *,
    extra_args: Sequence[str] = (),
    run_sub_fn: Any = None,
) -> None:
    cmd = [sys.executable, "-I", "-S", "-B", "-u", "-c", probe_src, str(target_dir), *extra_args]
    with tempfile.TemporaryDirectory(prefix="nk_cprobe_") as probe_tmp:
        env = _build_isolated_canary_env(env_keys, Path(probe_tmp))
        if run_sub_fn is not None:
            proc = run_sub_fn(cmd, cwd=str(target_dir), env=env, timeout=15)
        else:
            proc = subprocess.run(
                cmd,
                cwd=str(target_dir),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
    _assert_canary_proc_ok(proc)


def run_hook_preswap_canary(
    root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]] = (),
    *,
    probe_fn: Any = None,
    run_sub_fn: Any = None,
) -> None:
    """Verifica in python -I -S -B -u su mirror NVMe i moduli hook staged prima del commit 2PC."""
    if not _should_run_hook_canary(root, to_promote, validated_deletions):
        return
    mir_parent = ensure_nvme_local_dir(Path(tempfile.gettempdir()) / "nk_canary_preswap", "mirror")
    mir = Path(tempfile.mkdtemp(prefix="canary_", dir=str(mir_parent))).resolve()
    try:
        _materialize_minimal_hook_mirror(root, mir, to_promote, validated_deletions)
        if probe_fn is not None:
            probe_fn(mir, _CANARY_PROBE, _CANARY_ENV_KEYS)
        else:
            _run_canary_probe(mir, _CANARY_PROBE, _CANARY_ENV_KEYS, run_sub_fn=run_sub_fn)
    except TwoPhaseCommitError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        raise TwoPhaseCommitError(f"Errore esecuzione Canary Pre-Swap python -S: {exc}") from exc
    finally:
        safe_rmtree(mir)


def _run_live_canary_checked(
    resolved_root: Path,
    req_verifiers: Sequence[str],
    err_prefix: str,
    *,
    probe_fn: Any = None,
    run_sub_fn: Any = None,
) -> None:
    try:
        if probe_fn is not None:
            probe_fn(
                resolved_root, _LIVE_CANARY_PROBE, _LIVE_CANARY_ENV_KEYS, extra_args=req_verifiers
            )
        else:
            _run_canary_probe(
                resolved_root,
                _LIVE_CANARY_PROBE,
                _LIVE_CANARY_ENV_KEYS,
                extra_args=req_verifiers,
                run_sub_fn=run_sub_fn,
            )
    except TwoPhaseCommitError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        raise TwoPhaseCommitError(f"{err_prefix}: {exc}") from exc


def _run_mirror_step2(
    resolved_root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]],
    req_verifiers: Sequence[str],
    *,
    probe_fn: Any = None,
    run_sub_fn: Any = None,
) -> Optional[BaseException]:
    mir_parent = ensure_nvme_local_dir(Path(tempfile.gettempdir()) / "nk_canary_preswap", "mirror")
    mir = Path(tempfile.mkdtemp(prefix="golden_", dir=str(mir_parent))).resolve()
    try:
        _materialize_minimal_hook_mirror(resolved_root, mir, to_promote, validated_deletions)
        if probe_fn is not None:
            probe_fn(mir, _GOLDEN_CORE_PROBE, _LIVE_CANARY_ENV_KEYS, extra_args=req_verifiers)
        else:
            _run_canary_probe(
                mir,
                _GOLDEN_CORE_PROBE,
                _LIVE_CANARY_ENV_KEYS,
                extra_args=req_verifiers,
                run_sub_fn=run_sub_fn,
            )
        return None
    except TwoPhaseCommitError as exc:
        return exc
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        return TwoPhaseCommitError(
            f"Errore esecuzione Golden Core Canary Pre-Swap python -S: {exc}"
        )
    finally:
        safe_rmtree(mir)


def _copy_ext_smoke_tree(src_dir: Path, dst_dir: Path) -> None:
    _assert_safe_canary_path(src_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    with os.scandir(src_dir) as it:
        for entry in sorted(it, key=lambda e: e.name):
            if entry.name in _EXT_MIRROR_SKIP_DIRS or entry.name.endswith((".pyc", ".pyo")):
                continue
            src_child = Path(entry.path)
            if _is_scandir_reparse(entry, src_child):
                continue
            dst_child = dst_dir / entry.name
            if entry.is_dir(follow_symlinks=False):
                _copy_ext_smoke_tree(src_child, dst_child)
            elif entry.is_file(follow_symlinks=False):
                _link_or_copy_file(src_child, dst_child)


def _needs_ext_tsc_smoke(staged_items: Sequence[Tuple[str, bytes]]) -> bool:
    return any(
        r.lower().endswith((".ts", ".tsx"))
        or r.lower().rsplit("/", 1)[-1] in ("package.json", "tsconfig.json")
        for r, _ in staged_items
    )


def _run_ext_mirror_smokes(
    resolved_root: Path,
    staged_items: Sequence[Tuple[str, bytes]],
    validated_deletions: Sequence[Tuple[Any, ...]],
    *,
    run_py: bool,
    run_tsc: bool,
) -> None:
    mir_parent = ensure_nvme_local_dir(Path(tempfile.gettempdir()) / "nk_canary_preswap", "mirror")
    mir = Path(tempfile.mkdtemp(prefix="ext_canary_", dir=str(mir_parent))).resolve()
    try:
        _copy_ext_smoke_tree(resolved_root, mir)
        for rel_s, raw in staged_items:
            dst = _safe_rel_under_mir(mir, rel_s)
            dst.parent.mkdir(parents=True, exist_ok=True)
            _write_clean_bytes(dst, raw)
        _unlink_deleted_hook_files(mir, validated_deletions)
        if run_py:
            _run_ext_pytest_collect_smoke(mir, _format_probe_err)
        if run_tsc:
            _run_ext_tsc_smoke(mir, _format_probe_err)
    finally:
        safe_rmtree(mir)


def run_external_tier_c_preswap_canary(
    root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]] = (),
) -> None:
    """
    Valida UTF-8, sintassi nativa e smoke test leggero per promozioni TIER_C su repo EXTERNAL_APP.
    """
    resolved_root = Path(root).resolve()
    if classify_repo_role(resolved_root) == "ONLINE_READONLY":
        raise TwoPhaseCommitError(f"ONLINE_READONLY_CANARY_DENIED: {resolved_root}")
    staged_items = [_extract_ext_staged_entry(e) for e in to_promote]
    for rel_s, raw in staged_items:
        _validate_ext_staged_syntax(rel_s, raw)
    del_rels = [_normalize_canary_rel(d[0]) for d in validated_deletions]
    py_touched = any(r.lower().endswith(".py") for r, _ in staged_items) or any(
        r.endswith(".py") for r in del_rels
    )
    run_py = py_touched and (
        (resolved_root / "tests").is_dir() or (resolved_root / "backend" / "tests").is_dir()
    )
    run_tsc = _needs_ext_tsc_smoke(staged_items)
    if run_py or run_tsc:
        _run_ext_mirror_smokes(
            resolved_root, staged_items, validated_deletions, run_py=run_py, run_tsc=run_tsc
        )


def _run_external_post_swap_canary(resolved_root: Path) -> None:
    for rel in _EXT_POST_SWAP_CONFIGS:
        fp = resolved_root / rel
        if fp.is_file() and not _is_reparse_point(fp):
            _validate_ext_staged_syntax(rel, fp.read_bytes())
    for sub in _EXT_LIVE_PY_DIRS:
        sd = resolved_root / sub
        if sd.is_dir() and not _is_reparse_point(sd):
            for py_f in sorted(sd.rglob("*.py")):
                if (
                    "__pycache__" not in py_f.parts
                    and py_f.is_file()
                    and not _is_reparse_point(py_f)
                ):
                    _validate_ext_staged_syntax(
                        py_f.relative_to(resolved_root).as_posix(), py_f.read_bytes()
                    )
    _run_ext_pytest_collect_smoke(resolved_root, _format_probe_err)


def run_golden_core_preswap_canary(
    root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]] = (),
    *,
    is_tier_c: bool = False,
    probe_fn: Any = None,
    run_sub_fn: Any = None,
) -> None:
    """Verifica Step 1 un-overlaid stretto su produzione e Step 2 su mirror candidato in parallelo
    python -I -S.
    """
    _assert_hooks_json_preserves_pretooluse(to_promote, validated_deletions)
    resolved_root = Path(root).resolve()
    role = classify_repo_role(resolved_root)
    if role == "ONLINE_READONLY":
        raise TwoPhaseCommitError(f"ONLINE_READONLY_CANARY_DENIED: {resolved_root}")
    if role == "EXTERNAL_APP":
        if is_tier_c or _touches_hook_surface(to_promote, validated_deletions):
            run_external_tier_c_preswap_canary(resolved_root, to_promote, validated_deletions)
        return
    if not (_touches_hook_surface(to_promote, validated_deletions) or is_tier_c):
        return
    req_verifiers = _compute_required_verifiers(resolved_root)
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut_step1 = pool.submit(
            _run_live_canary_checked,
            resolved_root,
            req_verifiers,
            "Errore Step 1 Golden Core Un-overlaid python -S",
            probe_fn=probe_fn,
            run_sub_fn=run_sub_fn,
        )
        step2_exc = _run_mirror_step2(
            resolved_root,
            to_promote,
            validated_deletions,
            req_verifiers,
            probe_fn=probe_fn,
            run_sub_fn=run_sub_fn,
        )
        fut_step1.result()
    if step2_exc is not None:
        raise step2_exc


def run_post_swap_live_canary(
    root: Path,
    *,
    is_tier_c: bool = False,
    probe_fn: Any = None,
    run_sub_fn: Any = None,
) -> None:
    """Verifica Post-Swap live su root per promozioni Tier C (Hub python -S o External nativo)."""
    if not is_tier_c:
        return
    resolved_root = Path(root).resolve()
    role = classify_repo_role(resolved_root)
    if role == "ONLINE_READONLY":
        raise TwoPhaseCommitError(f"ONLINE_READONLY_CANARY_DENIED: {resolved_root}")
    if role == "EXTERNAL_APP":
        _run_external_post_swap_canary(resolved_root)
        return
    _run_live_canary_checked(
        resolved_root,
        _compute_required_verifiers(resolved_root),
        "Errore esecuzione Post-Swap Live Canary python -S",
        probe_fn=probe_fn,
        run_sub_fn=run_sub_fn,
    )


_CODE_SHAPE_POLICY_REL = POLICY_REL
_ARCH_BASELINE_REL = DEFAULT_BASELINE_REL
_NK_PROJECT_REL = "nk_project.json"
_CONTROL_PLANE_PY_ROOTS: frozenset[str] = frozenset(
    {"scripts", "src", "mcp_app", "cabina_core", "tests"}
)
_APP_REPO_PY_ROOTS: frozenset[str] = frozenset({"src_app", "src", "app", "backend", "tests"})


def _is_platform_contract(c: ProjectContract) -> bool:
    return (
        c.governance_tier in ("hub-sovereign", "nk-platform")
        or c.floor in (2, 3, 4)
        or c.index_governance_tier == 1
    )


def _effective_cp_py_roots(contract: ProjectContract) -> frozenset[str]:
    extra = {d.split("/", 1)[0].lower() for d in contract.scan_dirs if d.strip()}
    return _CONTROL_PLANE_PY_ROOTS | extra


def _load_hub_ssot_policy() -> Optional[Dict[str, Any]]:
    this = Path(__file__).resolve()
    low = [part.lower() for part in this.parts]
    hub_root = (
        Path(*this.parts[: low.index(".staging")])
        if ".staging" in low and low.index(".staging") > 0
        else this.parents[3]
    )
    try:
        raw = _read_repo_file_no_reparse(hub_root, _CODE_SHAPE_POLICY_REL)
        doc = None if raw is None else json.loads(raw.decode("utf-8-sig"))
    except (TwoPhaseCommitError, UnicodeDecodeError, ValueError, TypeError):
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("profiles"), dict) else None


def _normalize_staged_rel_posix(raw_rel: Any) -> str:
    rel_posix = str(raw_rel or "").replace("\\", "/").strip()
    while rel_posix.startswith("./"):
        rel_posix = rel_posix[2:]
    return rel_posix.lstrip("/")


def _parse_code_shape_json_dict(raw_bytes: bytes, label: str) -> Dict[str, Any]:
    try:
        parsed = json.loads(raw_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, TypeError) as exc:
        raise TwoPhaseCommitError(f"CODE_SHAPE_RATCHET_INVALID_JSON: {label}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise TwoPhaseCommitError(f"CODE_SHAPE_RATCHET_INVALID_JSON: {label}: atteso oggetto JSON.")
    return parsed


def _read_repo_file_no_reparse(root: Path, rel_posix: str) -> Optional[bytes]:
    current = root
    for segment in rel_posix.split("/"):
        current = current / segment
        if current.is_symlink() or is_reparse_entry(current):
            raise TwoPhaseCommitError(f"CODE_SHAPE_RATCHET_REPARSE: {current}")
    if not current.is_file():
        return None
    try:
        if not current.resolve().is_relative_to(root.resolve()):
            raise TwoPhaseCommitError(f"CODE_SHAPE_RATCHET_REPARSE: {current}")
        return _win_long_path(current).read_bytes()
    except OSError as exc:
        raise TwoPhaseCommitError(f"CODE_SHAPE_RATCHET_IO_ERROR: {rel_posix}: {exc}") from exc


def _load_staged_or_disk_json(
    root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    rel_posix: str,
    *,
    skip_disk: bool = False,
) -> Optional[Dict[str, Any]]:
    target_lower = rel_posix.lower()
    raw = next(
        (bytes(e[3]) for e in to_promote if _normalize_canary_rel(e[1]) == target_lower), None
    )
    if raw is not None:
        return _parse_code_shape_json_dict(raw, rel_posix)
    if skip_disk:
        return None
    disk_bytes = _read_repo_file_no_reparse(root, rel_posix)
    return None if disk_bytes is None else _parse_code_shape_json_dict(disk_bytes, rel_posix)


def _collect_staged_py_targets(
    to_promote: Sequence[Tuple[Any, ...]], allowed_roots: frozenset[str]
) -> List[Tuple[str, bytes]]:
    targets: List[Tuple[str, bytes]] = []
    for entry in to_promote:
        rel_posix = _normalize_staged_rel_posix(entry[1])
        parts = [segment for segment in rel_posix.split("/") if segment]
        is_target = (
            len(parts) >= 2
            and parts[0].lower() in allowed_roots
            and parts[-1].lower().endswith(".py")
            and all(segment.lower() != "__pycache__" for segment in parts)
        )
        if is_target:
            targets.append((rel_posix, bytes(entry[3])))
    return targets


def _format_code_shape_regressions(regressions: Sequence[Dict[str, Any]]) -> str:
    formatted = [
        f"{item.get('file_path', '?')}:{item.get('rule_id', '?')}:{item.get('message', '')}"
        for item in regressions[:5]
    ]
    remaining = len(regressions) - len(formatted)
    suffix = f" (+{remaining} more)" if remaining > 0 else ""
    return "; ".join(formatted) + suffix


def _evaluate_staged_py_reports(
    py_targets: Sequence[Tuple[str, bytes]],
    merged_policy: Dict[str, Any],
    profile: str,
    evaluate_file_shape_fn: Any,
) -> List[Dict[str, Any]]:
    reports: List[Dict[str, Any]] = []
    for rel_posix, raw_bytes in py_targets:
        try:
            source_text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise TwoPhaseCommitError(
                f"CODE_SHAPE_RATCHET_REGRESSION: {rel_posix}:CS-UTF8-DECODE:{exc}"
            ) from exc
        report = evaluate_file_shape_fn(
            rel_posix, source_text, policy=merged_policy, profile=profile
        )
        report["bytes"] = len(raw_bytes)
        reports.append(report)
    return reports


def _resolve_codeshape_baseline_rel(nk_project: Optional[Dict[str, Any]]) -> str:
    cs_cfg = nk_project.get("code_shape") if isinstance(nk_project, dict) else None
    raw_bl = cs_cfg.get("baseline") if isinstance(cs_cfg, dict) else None
    if raw_bl is None or (isinstance(raw_bl, str) and not raw_bl.strip()):
        return _ARCH_BASELINE_REL
    safe_bl = normalize_safe_baseline_rel(raw_bl)
    if safe_bl is None:
        raise TwoPhaseCommitError(f"CODE_SHAPE_RATCHET_INVALID_BASELINE: {raw_bl!r}")
    return safe_bl


def _resolve_eff_ratchet_profile(
    contract: ProjectContract, is_platform: bool, has_policy: bool
) -> str:
    if is_platform or (contract.source == "fallback:default" and has_policy):
        return "control-plane"
    return contract.profile


def _load_preswap_ratchet_config(
    resolved_root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]],
) -> Optional[Tuple[Optional[Dict[str, Any]], ProjectContract, str, str]]:
    nk_proj_deleted = any(
        _normalize_canary_rel(item[0]) == _NK_PROJECT_REL for item in validated_deletions
    )
    raw_policy = _load_staged_or_disk_json(resolved_root, to_promote, _CODE_SHAPE_POLICY_REL)
    nk_project = _load_staged_or_disk_json(
        resolved_root, to_promote, _NK_PROJECT_REL, skip_disk=nk_proj_deleted
    )
    contract = load_project_contract(
        resolved_root, reparse_fn=is_reparse_entry, staged_project_data=nk_project
    )
    if contract.project_json_corrupt:
        err = f"CODE_SHAPE_RATCHET_INVALID_JSON: {_NK_PROJECT_REL}: {contract.source}"
        raise TwoPhaseCommitError(err)
    is_platform = _is_platform_contract(contract)
    eff_profile = _resolve_eff_ratchet_profile(contract, is_platform, raw_policy is not None)
    if contract.online_readonly or eff_profile == "generic":
        return None
    if raw_policy is None and not (is_platform or contract.is_codeshape_enforced_without_policy):
        return None
    raw_policy = _load_hub_ssot_policy() if (raw_policy is None and is_platform) else raw_policy
    _assert_valid_policy_profiles(raw_policy)
    if contract.baseline_invalid:
        _resolve_codeshape_baseline_rel(nk_project)
    bl_rel = (
        _resolve_codeshape_baseline_rel(nk_project)
        if nk_project is not None
        else (contract.baseline_rel or _ARCH_BASELINE_REL)
    )
    return raw_policy, contract, bl_rel, eff_profile


def _assert_valid_policy_profiles(raw_policy: Optional[Dict[str, Any]]) -> None:
    if raw_policy is not None and "profiles" in raw_policy:
        if not isinstance(raw_policy["profiles"], dict):
            msg = f"CODE_SHAPE_RATCHET_INVALID_JSON: {_CODE_SHAPE_POLICY_REL}: 'profiles' invalid."
            raise TwoPhaseCommitError(msg)


def _validate_staged_policy_only(
    resolved_root: Path, to_promote: Sequence[Tuple[Any, ...]]
) -> None:
    pol_low = _CODE_SHAPE_POLICY_REL.lower()
    if any(_normalize_canary_rel(e[1]) == pol_low for e in to_promote):
        _assert_valid_policy_profiles(
            _load_staged_or_disk_json(resolved_root, to_promote, _CODE_SHAPE_POLICY_REL)
        )


def _pre_resolve_ratchet_contract(
    resolved_root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]],
) -> ProjectContract:
    nk_proj_del = any(
        _normalize_canary_rel(item[0]) == _NK_PROJECT_REL for item in validated_deletions
    )
    staged_proj = next(
        (
            _parse_code_shape_json_dict(bytes(entry[3]), _NK_PROJECT_REL)
            for entry in to_promote
            if _normalize_canary_rel(entry[1]) == _NK_PROJECT_REL
        ),
        None,
    )
    return load_project_contract(
        resolved_root,
        reparse_fn=is_reparse_entry,
        staged_project_data=None if nk_proj_del else staged_proj,
    )


def _load_ratchet_baseline(
    resolved_root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]],
    contract: ProjectContract,
    baseline_rel: str,
) -> Dict[str, Any]:
    baseline_rel_low = baseline_rel.lower()
    baseline_deleted = any(
        _normalize_canary_rel(item[0]) == baseline_rel_low for item in validated_deletions
    )
    baseline = (
        _load_staged_or_disk_json(
            resolved_root, to_promote, baseline_rel, skip_disk=baseline_deleted
        )
        or {}
    )
    if "files" in baseline and not isinstance(baseline["files"], dict):
        raise TwoPhaseCommitError(
            f"CODE_SHAPE_RATCHET_INVALID_JSON: {baseline_rel}: 'files' non valido."
        )
    if contract.is_codeshape_enforced_without_policy and is_legacy_v1_baseline(baseline):
        return {}
    return baseline


def run_code_shape_preswap_ratchet(
    root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]] = (),
) -> None:
    """Applica il ratchet CodeShape Pre-Swap pure-stdlib sui file .py staged prima del commit."""
    resolved_root = Path(root).resolve()
    pre_contract = _pre_resolve_ratchet_contract(resolved_root, to_promote, validated_deletions)
    pol_low = _CODE_SHAPE_POLICY_REL.lower()
    has_pol = (
        any(_normalize_canary_rel(e[1]) == pol_low for e in to_promote)
        or (resolved_root / _CODE_SHAPE_POLICY_REL).is_file()
    )
    use_cp = (
        pre_contract.profile == "control-plane"
        or _is_platform_contract(pre_contract)
        or (pre_contract.source == "fallback:default" and has_pol)
    )
    cp_roots = _effective_cp_py_roots(pre_contract)
    allowed_roots = (
        (cp_roots | _APP_REPO_PY_ROOTS)
        if pre_contract.project_json_corrupt
        else (cp_roots if use_cp else _APP_REPO_PY_ROOTS)
    )
    py_targets = _collect_staged_py_targets(to_promote, allowed_roots)
    if not py_targets:
        _validate_staged_policy_only(resolved_root, to_promote)
        return
    cfg = _load_preswap_ratchet_config(resolved_root, to_promote, validated_deletions)
    if cfg is None:
        return
    raw_policy, contract, baseline_rel, eff_profile = cfg
    baseline = _load_ratchet_baseline(
        resolved_root, to_promote, validated_deletions, contract, baseline_rel
    )
    from _internal.nk_common.code_shape import (
        DEFAULT_POLICY,
        evaluate_baseline_ratchet,
        evaluate_file_shape,
    )

    default_copy = json.loads(json.dumps(DEFAULT_POLICY))
    merged_policy = (
        merge_policy_dicts(default_copy, raw_policy) if raw_policy is not None else default_copy
    )
    reports = _evaluate_staged_py_reports(
        py_targets, merged_policy, eff_profile, evaluate_file_shape
    )
    ratchet = evaluate_baseline_ratchet(reports, baseline, policy=merged_policy)
    if not ratchet.get("ok"):
        summary = _format_code_shape_regressions(ratchet.get("regressions") or ())
        raise TwoPhaseCommitError(f"CODE_SHAPE_RATCHET_REGRESSION: {summary}")


__all__ = [
    "run_code_shape_preswap_ratchet",
    "run_external_tier_c_preswap_canary",
    "run_golden_core_preswap_canary",
    "run_hook_preswap_canary",
    "run_post_swap_live_canary",
    "validate_staging_json_files",
]
