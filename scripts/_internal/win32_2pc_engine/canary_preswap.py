# -*- coding: utf-8 -*-
"""Canary Pre-Swap/Post-Swap python -I -S, validazione JSON staging, cleanup e purge bytecode."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import LANE_CONTAINER_DIRNAME, is_lane_container_entry, is_reparse_entry
from _internal.nk_common.nvme_base_cache import safe_rmtree
from _internal.nk_common.nvme_storage_guards import ensure_nvme_local_dir

from . import constants as _consts
from .constants import TwoPhaseCommitError, _is_reparse_point, _unlink_with_retry, _win_long_path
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
_HOOK_CANARY_EXACT: frozenset[str] = frozenset({"scripts/nk_hook_gate.py", "scripts/_boot.py", _HOOKS_JSON_REL})
_HOOK_CANARY_PREFIXES: Tuple[str, ...] = ("scripts/_internal/nk_hook_gate/",)
_CORE_VERIFIER_ENTRYPOINTS: Tuple[str, ...] = ("scripts/nk_hook_gate.py", "scripts/win32_2pc_engine.py")
_CANARY_ENV_KEYS: Tuple[str, ...] = ("SYSTEMROOT", "TEMP", "TMP", "WINDIR", "HOME", "XDG_DATA_HOME")
_LIVE_CANARY_ENV_KEYS: Tuple[str, ...] = (
    "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "WINDIR", "LOCALAPPDATA", "USERPROFILE", "HOME", "XDG_DATA_HOME",
    "NK_TEST_EX06_ROOT", "NK_COMMIT_TRAIN_DIR", "NK_COMMIT_TRAIN_HMAC_KEY_PATH",
)
_CANARY_PROBE = (
    "import importlib, json, sys; from pathlib import Path; "
    "r = Path(sys.argv[1]); sys.path.insert(0, str(r / 'scripts')); "
    "(importlib.import_module('_boot') if (r / 'scripts' / '_boot.py').is_file() else None); "
    "hg = importlib.import_module('nk_hook_gate'); "
    "assert 'pydantic' not in sys.modules, 'pydantic_leaked_into_S'; "
    "allow_dec = hg.evaluate_pre_tool_use({'tool_name':'write_file','tool_input':{'TargetFile':str(r / '.staging' / 'scripts' / 'ok.py')}}, project_root=r); "
    "assert str(allow_dec.get('decision','allow')).lower() == 'allow', allow_dec; "
    "deny_dec = hg.evaluate_pre_tool_use({'tool_name':'write_file','tool_input':{'TargetFile':str(r / 'scripts' / 'nk_hook_gate.py')}}, project_root=r); "
    "assert str(deny_dec.get('decision','')).lower() == 'deny', deny_dec; "
    "print(json.dumps({'ok': True}))"
)
_CORE_CANARY_PREFIX = (
    "import ast, importlib, json, sys; from pathlib import Path; "
    "r = Path(sys.argv[1]); sys.path.insert(0, str(r / 'scripts')); "
    "tc = importlib.import_module('_internal.win32_2pc_engine.tier_classifier'); "
    "core_req = ('scripts/nk_hook_gate.py', 'scripts/win32_2pc_engine.py'); "
    "full_req = tc.VERIFIER_ENTRYPOINTS if (r / '.agents' / 'skills').is_dir() else (); "
    "req_rels = list(dict.fromkeys([*core_req, *full_req, *sys.argv[2:]])); "
    "missing = [rel for rel in req_rels if not (r / rel).is_file()]; "
    "assert not missing, f'missing_required_verifier_entrypoints:{missing}'; "
    "[ast.parse((r / rel).read_text(encoding='utf-8-sig'), filename=rel) for rel in dict.fromkeys([*req_rels, *[rel for rel in tc.VERIFIER_ENTRYPOINTS if (r / rel).is_file()]])]; "
    "(importlib.import_module('_boot') if (r / 'scripts' / '_boot.py').is_file() else None); "
    "hg = importlib.import_module('nk_hook_gate'); "
    "importlib.import_module('win32_2pc_engine'); "
    "assert 'pydantic' not in sys.modules, 'pydantic_leaked_into_S'; "
    "d_ok = hg.evaluate_pre_tool_use({'tool_name':'write_file','tool_input':{'TargetFile':str(r / '.staging' / 'scripts' / 'ok.py')}}, project_root=r); "
    "assert str(d_ok.get('decision','')).lower() == 'allow', d_ok; "
    "d_hg = hg.evaluate_pre_tool_use({'tool_name':'write_file','tool_input':{'TargetFile':str(r / 'scripts' / 'nk_hook_gate.py')}}, project_root=r); "
    "assert str(d_hg.get('decision','')).lower() == 'deny', d_hg; "
    "d_gp = hg.evaluate_pre_tool_use({'tool_name':'run_command','tool_input':{'CommandLine':'git push'}}, project_root=r); "
    "assert str(d_gp.get('decision','')).lower() == 'deny', d_gp; "
    "d_ho = hg.evaluate_pre_tool_use({'tool_name':'read_file','tool_input':{'Path':str(r / 'nk_tracking' / 'oracle_holdout' / 'x.json')}}, project_root=r); "
    "assert str(d_ho.get('decision','')).lower() == 'deny', d_ho; "
    "tr = tc.classify_staging_tier(r, ['nk_tracking/oracle_holdout/x.json', 'tests/holdout/x.py']); "
    "assert tr.get('effective_tier') == 'TIER_REDLINE' and tr.get('broker_eligible') is False, tr; "
)
_GOLDEN_CORE_PROBE = _CORE_CANARY_PREFIX + "print(json.dumps({'ok': True}))"
_LIVE_CANARY_PROBE = (
    _CORE_CANARY_PREFIX
    + "print(json.dumps({'ok': True}))"
)


_EXT_MIRROR_SKIP_DIRS: frozenset[str] = frozenset({"__pycache__", ".git", "node_modules", ".staging", ".venv", "venv", ".pytest_cache"})


def _entries_touch_hook(entries: Sequence[Tuple[Any, ...]], idx: int) -> bool:
    return any(_normalize_canary_rel(e[idx]) in _HOOK_CANARY_EXACT or _normalize_canary_rel(e[idx]).startswith(_HOOK_CANARY_PREFIXES) for e in entries)


def _touches_hook_surface(to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = ()) -> bool:
    return _entries_touch_hook(to_promote, 1) or _entries_touch_hook(validated_deletions, 0)


def _assert_safe_canary_path(path_obj: Path) -> None:
    if path_obj.is_symlink() or is_reparse_entry(path_obj):
        raise TwoPhaseCommitError(f"Symlink o reparse point vietato nel canary Pre-Swap: {path_obj}")


def _link_or_copy_file(src_child: Path, dst_child: Path) -> None:
    try:
        os.link(src_child, dst_child)
    except OSError:
        dst_child.write_bytes(src_child.read_bytes())


def _write_clean_bytes(dst: Path, raw: bytes) -> None:
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    dst.write_bytes(raw)


def _is_scandir_reparse(entry: os.DirEntry[str], src_child: Path) -> bool:
    if entry.is_symlink():
        return True
    try:
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", None)
        return bool(attrs & 0x400) if attrs is not None else is_reparse_entry(src_child)
    except OSError:
        return is_reparse_entry(src_child)


def _copy_tree_no_reparse(src_dir: Path, dst_dir: Path) -> None:
    _assert_safe_canary_path(src_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    with os.scandir(src_dir) as it:
        for entry in sorted(it, key=lambda e: e.name):
            if entry.name == "__pycache__" or entry.name.endswith(".pyc"):
                continue
            src_child = Path(entry.path)
            if _is_scandir_reparse(entry, src_child):
                raise TwoPhaseCommitError(f"Symlink o reparse point vietato nel canary Pre-Swap: {src_child}")
            dst_child = dst_dir / entry.name
            if entry.is_dir(follow_symlinks=False):
                _copy_tree_no_reparse(src_child, dst_child)
            elif entry.is_file(follow_symlinks=False):
                _link_or_copy_file(src_child, dst_child)


def _safe_rel_under_mir(mir: Path, raw_rel: Any) -> Path:
    raw_s = str(raw_rel or "")
    norm_s = raw_s.replace("\\", "/")
    if not norm_s.strip() or "\x00" in norm_s or ":" in norm_s or norm_s.startswith("/"):
        raise TwoPhaseCommitError(f"Percorso canary non sicuro: {raw_rel}")
    rel_p = Path(norm_s)
    if not rel_p.parts or rel_p.is_absolute() or rel_p.drive or rel_p.root or ".." in rel_p.parts:
        raise TwoPhaseCommitError(f"Percorso canary non sicuro: {raw_rel}")
    cur = mir
    for part in rel_p.parts:
        cur = cur / part
        _assert_safe_canary_path(cur)
    mir_res = mir.resolve()
    cur_res = cur.resolve(strict=False)
    if mir_res not in cur_res.parents:
        raise TwoPhaseCommitError(f"Percorso canary fuori mirror: {raw_rel}")
    return cur


def _copy_hook_roots(root: Path, mir: Path) -> None:
    for rel_dir in ("scripts", ".agents"):
        src_d = root / rel_dir
        if src_d.is_dir() or src_d.is_symlink():
            _copy_tree_no_reparse(src_d, mir / rel_dir)


def _write_staged_hook_files(mir: Path, to_promote: Sequence[Tuple[Any, ...]]) -> None:
    for entry in to_promote:
        dst = _safe_rel_under_mir(mir, entry[1])
        dst.parent.mkdir(parents=True, exist_ok=True)
        _write_clean_bytes(dst, entry[3])


def _unlink_deleted_hook_files(mir: Path, validated_deletions: Sequence[Tuple[Any, ...]]) -> None:
    for del_entry in validated_deletions:
        del_dst = _safe_rel_under_mir(mir, del_entry[0])
        if del_dst.is_file():
            del_dst.unlink()


def _materialize_minimal_hook_mirror(root: Path, mir: Path, to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = ()) -> None:
    _copy_hook_roots(root, mir)
    _write_staged_hook_files(mir, to_promote)
    _unlink_deleted_hook_files(mir, validated_deletions)


def _should_keep_canary_env_key(key: str, allowed_keys: Sequence[str], include_commit_train: bool) -> bool:
    return key in allowed_keys or (include_commit_train and key.startswith("NK_COMMIT_TRAIN_"))


def _build_canary_env(keys: Sequence[str] = _CANARY_ENV_KEYS) -> Dict[str, str]:
    include_ct = "NK_COMMIT_TRAIN_HMAC_KEY_PATH" in keys or "NK_COMMIT_TRAIN_DIR" in keys
    return {k: v for k, v in os.environ.items() if _should_keep_canary_env_key(k, keys, include_ct)}


def _build_isolated_canary_env(keys: Sequence[str], scratch_dir: Path) -> Dict[str, str]:
    """Costruisce l'ambiente canary isolando NK_HOOKS_TEMP_DIR e TEMP/TMP/TMPDIR nella dir effimera."""
    env = _build_canary_env(keys)
    hooks_dir = scratch_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    env["NK_HOOKS_TEMP_DIR"] = str(hooks_dir)
    env["TEMP"] = env["TMP"] = env["TMPDIR"] = str(scratch_dir)
    return env


def _compute_required_verifiers(root: Path) -> Sequence[str]:
    if classify_repo_role(root) != "HUB_SOVEREIGN":
        return tuple()
    req, is_full_hub = list(_CORE_VERIFIER_ENTRYPOINTS), (root / ".agents" / "skills").is_dir()
    for rel in VERIFIER_ENTRYPOINTS:
        if rel not in req and (is_full_hub or (root / rel).is_file()):
            req.append(rel)
    return req


def _should_run_hook_canary(root: Path, to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]]) -> bool:
    if not _touches_hook_surface(to_promote, validated_deletions):
        return False
    return (root / "scripts" / "nk_hook_gate.py").is_file() or any(_normalize_canary_rel(e[1]) == "scripts/nk_hook_gate.py" for e in to_promote)


def _format_probe_err(proc: subprocess.CompletedProcess[str]) -> str:
    raw = (proc.stderr or proc.stdout).strip()
    return raw if len(raw) <= 300 else f"{raw[:90]} ... {raw[-210:]}"


def _assert_canary_proc_ok(proc: subprocess.CompletedProcess[str]) -> None:
    if proc.returncode != 0:
        raise TwoPhaseCommitError(f"Canary Pre-Swap python -S fallito (rc={proc.returncode}): {_format_probe_err(proc)}")
    parsed = json.loads((proc.stdout or "").strip())
    if parsed != {"ok": True}:
        raise TwoPhaseCommitError(f"Output Canary Pre-Swap non valido: {parsed!r}")


def _run_canary_probe(
    target_dir: Path, probe_src: str, env_keys: Sequence[str], *, extra_args: Sequence[str] = (), run_sub_fn: Any = None,
) -> None:
    cmd = [sys.executable, "-I", "-S", "-B", "-u", "-c", probe_src, str(target_dir), *extra_args]
    with tempfile.TemporaryDirectory(prefix="nk_cprobe_") as probe_tmp:
        env = _build_isolated_canary_env(env_keys, Path(probe_tmp))
        if run_sub_fn is not None:
            proc = run_sub_fn(cmd, cwd=str(target_dir), env=env, timeout=15)
        else:
            proc = subprocess.run(cmd, cwd=str(target_dir), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    _assert_canary_proc_ok(proc)


def run_hook_preswap_canary(
    root: Path, to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = (),
    *, probe_fn: Any = None, run_sub_fn: Any = None,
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
    resolved_root: Path, req_verifiers: Sequence[str], err_prefix: str, *, probe_fn: Any = None, run_sub_fn: Any = None,
) -> None:
    try:
        if probe_fn is not None:
            probe_fn(resolved_root, _LIVE_CANARY_PROBE, _LIVE_CANARY_ENV_KEYS, extra_args=req_verifiers)
        else:
            _run_canary_probe(resolved_root, _LIVE_CANARY_PROBE, _LIVE_CANARY_ENV_KEYS, extra_args=req_verifiers, run_sub_fn=run_sub_fn)
    except TwoPhaseCommitError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        raise TwoPhaseCommitError(f"{err_prefix}: {exc}") from exc


def _run_mirror_step2(
    resolved_root: Path, to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]], req_verifiers: Sequence[str],
    *, probe_fn: Any = None, run_sub_fn: Any = None,
) -> Optional[BaseException]:
    mir_parent = ensure_nvme_local_dir(Path(tempfile.gettempdir()) / "nk_canary_preswap", "mirror")
    mir = Path(tempfile.mkdtemp(prefix="golden_", dir=str(mir_parent))).resolve()
    try:
        _materialize_minimal_hook_mirror(resolved_root, mir, to_promote, validated_deletions)
        if probe_fn is not None:
            probe_fn(mir, _GOLDEN_CORE_PROBE, _LIVE_CANARY_ENV_KEYS, extra_args=req_verifiers)
        else:
            _run_canary_probe(mir, _GOLDEN_CORE_PROBE, _LIVE_CANARY_ENV_KEYS, extra_args=req_verifiers, run_sub_fn=run_sub_fn)
        return None
    except TwoPhaseCommitError as exc:
        return exc
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        return TwoPhaseCommitError(f"Errore esecuzione Golden Core Canary Pre-Swap python -S: {exc}")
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
    return any(r.lower().endswith((".ts", ".tsx")) or r.lower().rsplit("/", 1)[-1] in ("package.json", "tsconfig.json") for r, _ in staged_items)


def _run_ext_mirror_smokes(
    resolved_root: Path, staged_items: Sequence[Tuple[str, bytes]], validated_deletions: Sequence[Tuple[Any, ...]],
    *, run_py: bool, run_tsc: bool,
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


def run_external_tier_c_preswap_canary(root: Path, to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = ()) -> None:
    """Valida UTF-8, sintassi nativa e smoke test leggero per promozioni TIER_C su repo EXTERNAL_APP."""
    resolved_root = Path(root).resolve()
    if classify_repo_role(resolved_root) == "ONLINE_READONLY":
        raise TwoPhaseCommitError(f"ONLINE_READONLY_CANARY_DENIED: {resolved_root}")
    staged_items = [_extract_ext_staged_entry(e) for e in to_promote]
    for rel_s, raw in staged_items:
        _validate_ext_staged_syntax(rel_s, raw)
    del_rels = [_normalize_canary_rel(d[0]) for d in validated_deletions]
    py_touched = any(r.lower().endswith(".py") for r, _ in staged_items) or any(r.endswith(".py") for r in del_rels)
    run_py = py_touched and ((resolved_root / "tests").is_dir() or (resolved_root / "backend" / "tests").is_dir())
    run_tsc = _needs_ext_tsc_smoke(staged_items)
    if run_py or run_tsc:
        _run_ext_mirror_smokes(resolved_root, staged_items, validated_deletions, run_py=run_py, run_tsc=run_tsc)


def _run_external_post_swap_canary(resolved_root: Path) -> None:
    for rel in _EXT_POST_SWAP_CONFIGS:
        fp = resolved_root / rel
        if fp.is_file() and not _is_reparse_point(fp):
            _validate_ext_staged_syntax(rel, fp.read_bytes())
    for sub in _EXT_LIVE_PY_DIRS:
        sd = resolved_root / sub
        if sd.is_dir() and not _is_reparse_point(sd):
            for py_f in sorted(sd.rglob("*.py")):
                if "__pycache__" not in py_f.parts and py_f.is_file() and not _is_reparse_point(py_f):
                    _validate_ext_staged_syntax(py_f.relative_to(resolved_root).as_posix(), py_f.read_bytes())
    _run_ext_pytest_collect_smoke(resolved_root, _format_probe_err)


def run_golden_core_preswap_canary(
    root: Path, to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = (),
    *, is_tier_c: bool = False, probe_fn: Any = None, run_sub_fn: Any = None,
) -> None:
    """Verifica Step 1 un-overlaid stretto su produzione e Step 2 su mirror candidato in parallelo python -I -S."""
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
        fut_step1 = pool.submit(_run_live_canary_checked, resolved_root, req_verifiers, "Errore Step 1 Golden Core Un-overlaid python -S", probe_fn=probe_fn, run_sub_fn=run_sub_fn)
        step2_exc = _run_mirror_step2(resolved_root, to_promote, validated_deletions, req_verifiers, probe_fn=probe_fn, run_sub_fn=run_sub_fn)
        fut_step1.result()
    if step2_exc is not None:
        raise step2_exc


def run_post_swap_live_canary(
    root: Path, *, is_tier_c: bool = False, probe_fn: Any = None, run_sub_fn: Any = None,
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
    _run_live_canary_checked(resolved_root, _compute_required_verifiers(resolved_root), "Errore esecuzione Post-Swap Live Canary python -S", probe_fn=probe_fn, run_sub_fn=run_sub_fn)


def validate_staging_json_files(staging_dir: Union[str, Path], staging_files: Optional[List[Path]] = None) -> Tuple[bool, List[str]]:
    """Valida la sintassi JSON (incluso utf-8-sig) e l'assenza di U+FFFD nei file .json di staging."""
    if staging_files is not None:
        candidates = staging_files
    else:
        stg_root = Path(staging_dir).resolve()
        excl_lanes = stg_root.name == ".staging"
        candidates = [p for p in stg_root.rglob("*.json") if p.is_file() and "__pycache__" not in p.parts and p.suffix.lower() not in _consts.IGNORED_STAGING_SUFFIXES and not (excl_lanes and is_lane_container_entry(p.relative_to(stg_root).parts))]
    errors: List[str] = []
    for fpath in candidates:
        if fpath.suffix.lower() != ".json":
            continue
        try:
            text = _win_long_path(fpath).read_bytes().decode("utf-8-sig")
        except UnicodeDecodeError as ude:
            errors.append(f"{fpath.name}: codifica UTF-8 invalida ({ude})")
            continue
        except Exception as exc:
            errors.append(f"{fpath.name}: errore lettura file ({exc})")
            continue
        if "\ufffd" in text:
            errors.append(f"{fpath.name}: rilevato carattere di sostituzione U+FFFD vietato")
        try:
            json.loads(text)
        except Exception as exc:
            errors.append(f"{fpath.name}: sintassi JSON invalida ({exc})")
    return len(errors) == 0, errors


def _rmdir_empty_staging_dirs(staging_dir: Path, excl_lanes: bool) -> None:
    for d in sorted((d for d in staging_dir.rglob("*") if d.is_dir() and not (excl_lanes and is_lane_container_entry(d.relative_to(staging_dir).parts))), key=lambda p: len(p.parts), reverse=True):
        try:
            if d.exists() and not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass


def _unlink_promoted_targets(promoted_files: List[Path], deleted_manifest: Optional[Path]) -> None:
    for target in (*promoted_files, *((deleted_manifest,) if deleted_manifest is not None else ())):
        try:
            if target.exists() and target.name != ".gitkeep":
                _unlink_with_retry(target)
        except OSError:
            pass


def _purge_residual_staging_files(staging_dir: Path, excl_lanes: bool) -> None:
    for res_file in list(staging_dir.rglob("*")):
        try:
            if excl_lanes and is_lane_container_entry(res_file.relative_to(staging_dir).parts):
                continue
            if res_file.is_file() and res_file.name != ".gitkeep" and ("__pycache__" in res_file.parts or res_file.suffix.lower() in _consts.IGNORED_STAGING_SUFFIXES):
                _unlink_with_retry(res_file)
        except OSError:
            pass


def _sync_staging_gitkeep(staging_dir: Path, is_lane_dir: bool) -> None:
    gitkeep = staging_dir / ".gitkeep"
    try:
        if is_lane_dir:
            if gitkeep.exists():
                _unlink_with_retry(gitkeep)
            if staging_dir.is_dir() and not any(staging_dir.iterdir()):
                staging_dir.rmdir()
        elif not gitkeep.exists():
            staging_dir.mkdir(parents=True, exist_ok=True)
            gitkeep.write_text("", encoding="utf-8")
    except OSError:
        pass


def _cleanup_promoted_staging(staging_dir: Path, promoted_files: List[Path], deleted_manifest: Optional[Path] = None) -> None:
    """Rimuove i file promossi da .staging/ (preservando lanes/ in legacy) e ripristina .gitkeep."""
    excl_lanes = Path(staging_dir).name == ".staging"
    is_lane_dir = staging_dir.parent.name == LANE_CONTAINER_DIRNAME and staging_dir.parent.parent.name == ".staging"
    _unlink_promoted_targets(promoted_files, deleted_manifest)
    _purge_residual_staging_files(staging_dir, excl_lanes)
    _rmdir_empty_staging_dirs(staging_dir, excl_lanes)
    _sync_staging_gitkeep(staging_dir, is_lane_dir)


def _remove_pycache_dirs(pycache_dirs: List[Path], *, sleep_fn: Any = None) -> None:
    do_sleep = sleep_fn or time.sleep
    for pc_dir in sorted(pycache_dirs, key=lambda p: len(p.parts), reverse=True):
        for attempt in range(_consts.RETRY_ATTEMPTS_IO):
            pc_lp = _win_long_path(pc_dir)
            if not pc_lp.exists():
                break
            shutil.rmtree(pc_lp, ignore_errors=True)
            if pc_lp.exists() and attempt + 1 < _consts.RETRY_ATTEMPTS_IO:
                do_sleep(_consts.RETRY_DELAY_SEC_IO)


def _collect_touched_pycache_dirs(root: Path, touched_rel_paths: Sequence[str]) -> List[Path]:
    dirs, seen = [], set()
    for rel in touched_rel_paths:
        norm = str(rel).replace("\\", "/").strip().lstrip("/")
        if norm.lower().endswith(".py") and (pc_dir := (root / norm).parent / "__pycache__") not in seen and pc_dir.is_dir() and not _is_reparse_point(pc_dir):
            seen.add(pc_dir)
            dirs.append(pc_dir)
    return dirs


def _purge_dir_bytecode(base_dir: Path) -> None:
    base_lp = _win_long_path(base_dir)
    if not base_lp.exists() or not base_lp.is_dir() or _is_reparse_point(base_dir):
        return
    pycache_dirs: List[Path] = []
    for item in list(base_dir.rglob("*")):
        try:
            if _is_reparse_point(item):
                continue
            if item.is_file() and item.suffix.lower() in (".pyc", ".pyo"):
                _unlink_with_retry(item)
            elif item.is_dir() and item.name == "__pycache__":
                pycache_dirs.append(item)
        except OSError:
            pass
    _remove_pycache_dirs(pycache_dirs)


def _purge_production_bytecode(root: Path, touched_rel_paths: Optional[Sequence[str]] = None) -> None:
    """Rimuove bytecode .pyc/.pyo in directory Python note, limitando la scansione ai moduli toccati."""
    if touched_rel_paths is not None:
        _remove_pycache_dirs(_collect_touched_pycache_dirs(root, touched_rel_paths))
        return
    for rel_dir in ("scripts", "tests", "src", "src_app", "app", "backend"):
        _purge_dir_bytecode(root / rel_dir)


_CODE_SHAPE_POLICY_REL = "nk_genome/configs/code_shape_policy.json"
_ARCH_BASELINE_REL = "nk_tracking/arch_baseline.json"
_CONTROL_PLANE_PY_ROOTS: frozenset[str] = frozenset({"scripts", "tests"})
_APP_REPO_PY_ROOTS: frozenset[str] = frozenset({"src_app", "src", "app", "backend", "tests"})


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
    staged_bytes = next(
        (
            bytes(entry[3])
            for entry in to_promote
            if _normalize_canary_rel(entry[1]) == target_lower
        ),
        None,
    )
    if staged_bytes is not None:
        return _parse_code_shape_json_dict(staged_bytes, rel_posix)
    if skip_disk:
        return None
    disk_bytes = _read_repo_file_no_reparse(root, rel_posix)
    return None if disk_bytes is None else _parse_code_shape_json_dict(disk_bytes, rel_posix)


def _merge_policy_dict(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged: Dict[str, Any] = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        merged[key] = (
            _merge_policy_dict(current, value)
            if isinstance(value, dict) and isinstance(current, dict)
            else value
        )
    return merged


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


def run_code_shape_preswap_ratchet(
    root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]] = (),
) -> None:
    """Applica il ratchet CodeShape Pre-Swap pure-stdlib sui file .py staged prima del commit 2PC."""
    resolved_root = Path(root).resolve()
    raw_policy = _load_staged_or_disk_json(resolved_root, to_promote, _CODE_SHAPE_POLICY_REL)
    if raw_policy is None:
        return
    if "profiles" in raw_policy and not isinstance(raw_policy["profiles"], dict):
        raise TwoPhaseCommitError(
            f"CODE_SHAPE_RATCHET_INVALID_JSON: {_CODE_SHAPE_POLICY_REL}: 'profiles' non valido."
        )
    is_external_app = classify_repo_role(resolved_root) == "EXTERNAL_APP"
    profile = "app-repo" if is_external_app else "control-plane"
    allowed_roots = _APP_REPO_PY_ROOTS if is_external_app else _CONTROL_PLANE_PY_ROOTS
    py_targets = _collect_staged_py_targets(to_promote, allowed_roots)
    if not py_targets:
        return
    baseline_deleted = any(
        _normalize_canary_rel(item[0]) == _ARCH_BASELINE_REL for item in validated_deletions
    )
    baseline = (
        _load_staged_or_disk_json(
            resolved_root, to_promote, _ARCH_BASELINE_REL, skip_disk=baseline_deleted
        )
        or {}
    )
    if "files" in baseline and not isinstance(baseline["files"], dict):
        raise TwoPhaseCommitError(
            f"CODE_SHAPE_RATCHET_INVALID_JSON: {_ARCH_BASELINE_REL}: 'files' non valido."
        )
    from _internal.nk_common.code_shape import (
        DEFAULT_POLICY,
        evaluate_baseline_ratchet,
        evaluate_file_shape,
    )

    merged_policy = _merge_policy_dict(json.loads(json.dumps(DEFAULT_POLICY)), raw_policy)
    reports = _evaluate_staged_py_reports(py_targets, merged_policy, profile, evaluate_file_shape)
    ratchet = evaluate_baseline_ratchet(reports, baseline, policy=merged_policy)
    if not ratchet.get("ok"):
        summary = _format_code_shape_regressions(ratchet.get("regressions") or ())
        raise TwoPhaseCommitError(f"CODE_SHAPE_RATCHET_REGRESSION: {summary}")
