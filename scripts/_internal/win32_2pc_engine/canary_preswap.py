# -*- coding: utf-8 -*-
"""Canary Pre-Swap python -I -S per moduli hook/guard prima dello swap atomico 2PC."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Sequence, Tuple

from _internal.nk_common.nvme_mirror_helpers import safe_rmtree
from _internal.nk_common.nvme_storage_guards import ensure_nvme_local_dir
from _internal.nk_common.staging_manifest import is_reparse_entry

from .constants import TwoPhaseCommitError

_HOOK_CANARY_EXACT: frozenset[str] = frozenset({
    "scripts/nk_hook_gate.py",
    "scripts/nk_acs_fastguard.py",
    ".agents/plugins/nk-gate/hooks.json",
})
_HOOK_CANARY_PREFIXES: Tuple[str, ...] = (
    "scripts/_internal/nk_hook_gate/",
    "scripts/_internal/nk_acs_fastguard/",
)
_CANARY_ENV_KEYS: Tuple[str, ...] = ("SYSTEMROOT", "TEMP", "TMP", "WINDIR")
_CANARY_PROBE = (
    "import importlib, json, sys; from pathlib import Path; "
    "r = Path(sys.argv[1]); sys.path.insert(0, str(r / 'scripts')); "
    "hg = importlib.import_module('nk_hook_gate'); "
    "importlib.import_module('nk_acs_fastguard'); "
    "assert 'pydantic' not in sys.modules, 'pydantic_leaked_into_S'; "
    "allow_dec = hg.evaluate_pre_tool_use({'tool_name':'write_file','tool_input':{'TargetFile':str(r / '.staging' / 'scripts' / 'ok.py')}}, project_root=r); "
    "assert str(allow_dec.get('decision','allow')).lower() == 'allow', allow_dec; "
    "deny_dec = hg.evaluate_pre_tool_use({'tool_name':'write_file','tool_input':{'TargetFile':str(r / 'scripts' / 'nk_hook_gate.py')}}, project_root=r); "
    "assert str(deny_dec.get('decision','')).lower() == 'deny', deny_dec; "
    "print(json.dumps({'ok': True}))"
)


def _normalize_canary_rel(raw_rel: Any) -> str:
    rel_s = Path(raw_rel).as_posix()
    while rel_s.startswith("./"):
        rel_s = rel_s[2:]
    return rel_s.lstrip("/").lower()


def _entries_touch_hook(entries: Sequence[Tuple[Any, ...]], idx: int) -> bool:
    for entry in entries:
        rel_s = _normalize_canary_rel(entry[idx])
        if rel_s in _HOOK_CANARY_EXACT or rel_s.startswith(_HOOK_CANARY_PREFIXES):
            return True
    return False


def _touches_hook_surface(
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]] = (),
) -> bool:
    return _entries_touch_hook(to_promote, 1) or _entries_touch_hook(validated_deletions, 0)


def _assert_safe_canary_path(path_obj: Path) -> None:
    if path_obj.is_symlink() or is_reparse_entry(path_obj):
        raise TwoPhaseCommitError(f"Symlink o reparse point vietato nel canary Pre-Swap: {path_obj}")


def _copy_tree_no_reparse(src_dir: Path, dst_dir: Path) -> None:
    _assert_safe_canary_path(src_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    with os.scandir(src_dir) as it:
        for entry in sorted(it, key=lambda e: e.name):
            if entry.name == "__pycache__" or entry.name.endswith(".pyc"):
                continue
            src_child = Path(entry.path)
            if entry.is_symlink() or is_reparse_entry(src_child):
                raise TwoPhaseCommitError(f"Symlink o reparse point vietato nel canary Pre-Swap: {src_child}")
            dst_child = dst_dir / entry.name
            if entry.is_dir(follow_symlinks=False):
                _copy_tree_no_reparse(src_child, dst_child)
            elif entry.is_file(follow_symlinks=False):
                dst_child.write_bytes(src_child.read_bytes())


def _safe_rel_under_mir(mir: Path, raw_rel: Any) -> Path:
    rel_p = Path(str(raw_rel))
    if rel_p.is_absolute() or ".." in rel_p.parts:
        raise TwoPhaseCommitError(f"Percorso canary non sicuro: {raw_rel}")
    cur = mir
    for part in rel_p.parts:
        cur = cur / part
        _assert_safe_canary_path(cur)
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
        dst.write_bytes(entry[3])


def _unlink_deleted_hook_files(mir: Path, validated_deletions: Sequence[Tuple[Any, ...]]) -> None:
    for del_entry in validated_deletions:
        del_dst = _safe_rel_under_mir(mir, del_entry[0])
        if del_dst.is_file():
            del_dst.unlink()


def _materialize_minimal_hook_mirror(
    root: Path,
    mir: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]] = (),
) -> None:
    _copy_hook_roots(root, mir)
    _write_staged_hook_files(mir, to_promote)
    _unlink_deleted_hook_files(mir, validated_deletions)


def _build_canary_env() -> Dict[str, str]:
    return {k: os.environ[k] for k in _CANARY_ENV_KEYS if k in os.environ}


def _should_run_hook_canary(
    root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]],
) -> bool:
    if not _touches_hook_surface(to_promote, validated_deletions):
        return False
    if (root / "scripts" / "nk_hook_gate.py").is_file():
        return True
    return any(_normalize_canary_rel(e[1]) == "scripts/nk_hook_gate.py" for e in to_promote)


def _assert_canary_proc_ok(proc: subprocess.CompletedProcess[str]) -> None:
    if proc.returncode != 0:
        raise TwoPhaseCommitError(
            f"Canary Pre-Swap python -S fallito (rc={proc.returncode}): {(proc.stderr or proc.stdout).strip()[:300]}"
        )
    parsed = json.loads((proc.stdout or "").strip())
    if parsed != {"ok": True}:
        raise TwoPhaseCommitError(f"Output Canary Pre-Swap non valido: {parsed!r}")


def run_hook_preswap_canary(
    root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]] = (),
) -> None:
    """Verifica in python -I -S -B -u su mirror NVMe i moduli hook staged prima del commit 2PC."""
    if not _should_run_hook_canary(root, to_promote, validated_deletions):
        return
    mir_parent = ensure_nvme_local_dir(Path(tempfile.gettempdir()) / "nk_canary_preswap", "mirror")
    mir = Path(tempfile.mkdtemp(prefix="canary_", dir=str(mir_parent))).resolve()
    try:
        _materialize_minimal_hook_mirror(root, mir, to_promote, validated_deletions)
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-u", "-c", _CANARY_PROBE, str(mir)],
            cwd=str(mir), env=_build_canary_env(),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        _assert_canary_proc_ok(proc)
    except TwoPhaseCommitError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        raise TwoPhaseCommitError(f"Errore esecuzione Canary Pre-Swap python -S: {exc}") from exc
    finally:
        safe_rmtree(mir)
