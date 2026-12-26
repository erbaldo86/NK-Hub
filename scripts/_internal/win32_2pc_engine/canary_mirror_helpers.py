# -*- coding: utf-8 -*-
# [ROLE]: Canary probe scripts, mirror materialization, and isolated env helpers.
"""Helper foglia pure-stdlib per probe python -I -S, mirror NVMe e ambiente isolato canary."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Sequence, Tuple

from _internal.nk_common.io import is_reparse_entry

from .constants import TwoPhaseCommitError
from .hooks_canary_validator import _HOOKS_JSON_REL, _normalize_canary_rel

_HOOK_CANARY_EXACT: frozenset[str] = frozenset(
    {"scripts/nk_hook_gate.py", "scripts/_boot.py", _HOOKS_JSON_REL}
)
_HOOK_CANARY_PREFIXES: Tuple[str, ...] = ("scripts/_internal/nk_hook_gate/",)
_CORE_VERIFIER_ENTRYPOINTS: Tuple[str, ...] = (
    "scripts/nk_hook_gate.py",
    "scripts/win32_2pc_engine.py",
)
_CANARY_ENV_KEYS: Tuple[str, ...] = ("SYSTEMROOT", "TEMP", "TMP", "WINDIR", "HOME", "XDG_DATA_HOME")
_LIVE_CANARY_ENV_KEYS: Tuple[str, ...] = (
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "WINDIR",
    "LOCALAPPDATA",
    "USERPROFILE",
    "HOME",
    "XDG_DATA_HOME",
    "NK_TEST_EX06_ROOT",
    "NK_COMMIT_TRAIN_DIR",
    "NK_COMMIT_TRAIN_HMAC_KEY_PATH",
)
_CANARY_PROBE = (
    "import importlib, json, sys; from pathlib import Path; "
    "r = Path(sys.argv[1]); sys.path.insert(0, str(r / 'scripts')); "
    "(importlib.import_module('_boot') if (r / 'scripts' / '_boot.py').is_file() else None); "
    "hg = importlib.import_module('nk_hook_gate'); "
    "assert 'pydantic' not in sys.modules, 'pydantic_leaked_into_S'; "
    "allow_dec = hg.evaluate_pre_tool_use({'tool_name':'write_file',"
    "'tool_input':{'TargetFile':str(r / '.staging' / 'scripts' / 'ok.py')}}, project_root=r); "
    "assert str(allow_dec.get('decision','allow')).lower() == 'allow', allow_dec; "
    "deny_dec = hg.evaluate_pre_tool_use({'tool_name':'write_file',"
    "'tool_input':{'TargetFile':str(r / 'scripts' / 'nk_hook_gate.py')}}, project_root=r); "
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
    "[ast.parse((r / rel).read_text(encoding='utf-8-sig'), filename=rel) "
    "for rel in dict.fromkeys("
    "[*req_rels, *[rel for rel in tc.VERIFIER_ENTRYPOINTS if (r / rel).is_file()]])]; "
    "(importlib.import_module('_boot') if (r / 'scripts' / '_boot.py').is_file() else None); "
    "hg = importlib.import_module('nk_hook_gate'); "
    "importlib.import_module('win32_2pc_engine'); "
    "assert 'pydantic' not in sys.modules, 'pydantic_leaked_into_S'; "
    "d_ok = hg.evaluate_pre_tool_use({'tool_name':'write_file',"
    "'tool_input':{'TargetFile':str(r / '.staging' / 'scripts' / 'ok.py')}}, project_root=r); "
    "assert str(d_ok.get('decision','')).lower() == 'allow', d_ok; "
    "d_hg = hg.evaluate_pre_tool_use({'tool_name':'write_file',"
    "'tool_input':{'TargetFile':str(r / 'scripts' / 'nk_hook_gate.py')}}, project_root=r); "
    "assert str(d_hg.get('decision','')).lower() == 'deny', d_hg; "
    "d_gp = hg.evaluate_pre_tool_use("
    "{'tool_name':'run_command','tool_input':{'CommandLine':'git push'}}, project_root=r); "
    "assert str(d_gp.get('decision','')).lower() == 'deny', d_gp; "
    "d_ho = hg.evaluate_pre_tool_use({'tool_name':'read_file',"
    "'tool_input':{'Path':str(r / 'nk_tracking' / 'oracle_holdout' / 'x.json')}}, "
    "project_root=r); "
    "assert str(d_ho.get('decision','')).lower() == 'deny', d_ho; "
    "tr = tc.classify_staging_tier("
    "r, ['nk_tracking/oracle_holdout/x.json', 'tests/holdout/x.py']); "
    "assert tr.get('effective_tier') == 'TIER_REDLINE' and tr.get('broker_eligible') is False, tr; "
)
_GOLDEN_CORE_PROBE = _CORE_CANARY_PREFIX + "print(json.dumps({'ok': True}))"
_LIVE_CANARY_PROBE = _CORE_CANARY_PREFIX + "print(json.dumps({'ok': True}))"

_EXT_MIRROR_SKIP_DIRS: frozenset[str] = frozenset(
    {"__pycache__", ".git", "node_modules", ".staging", ".venv", "venv", ".pytest_cache"}
)


def _entries_touch_hook(entries: Sequence[Tuple[Any, ...]], idx: int) -> bool:
    return any(
        _normalize_canary_rel(e[idx]) in _HOOK_CANARY_EXACT
        or _normalize_canary_rel(e[idx]).startswith(_HOOK_CANARY_PREFIXES)
        for e in entries
    )


def _touches_hook_surface(
    to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = ()
) -> bool:
    return _entries_touch_hook(to_promote, 1) or _entries_touch_hook(validated_deletions, 0)


def _assert_safe_canary_path(path_obj: Path) -> None:
    if path_obj.is_symlink() or is_reparse_entry(path_obj):
        raise TwoPhaseCommitError(
            f"Symlink o reparse point vietato nel canary Pre-Swap: {path_obj}"
        )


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
                raise TwoPhaseCommitError(
                    f"Symlink o reparse point vietato nel canary Pre-Swap: {src_child}"
                )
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


def _materialize_minimal_hook_mirror(
    root: Path,
    mir: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]] = (),
) -> None:
    _copy_hook_roots(root, mir)
    _write_staged_hook_files(mir, to_promote)
    _unlink_deleted_hook_files(mir, validated_deletions)


def _should_keep_canary_env_key(
    key: str, allowed_keys: Sequence[str], include_commit_train: bool
) -> bool:
    return key in allowed_keys or (include_commit_train and key.startswith("NK_COMMIT_TRAIN_"))


def _build_canary_env(keys: Sequence[str] = _CANARY_ENV_KEYS) -> Dict[str, str]:
    include_ct = "NK_COMMIT_TRAIN_HMAC_KEY_PATH" in keys or "NK_COMMIT_TRAIN_DIR" in keys
    return {k: v for k, v in os.environ.items() if _should_keep_canary_env_key(k, keys, include_ct)}


def _build_isolated_canary_env(keys: Sequence[str], scratch_dir: Path) -> Dict[str, str]:
    """Costruisce l'ambiente canary isolando NK_HOOKS_TEMP_DIR e TEMP/TMP/TMPDIR."""
    env = _build_canary_env(keys)
    hooks_dir = scratch_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    env["NK_HOOKS_TEMP_DIR"] = str(hooks_dir)
    env["TEMP"] = env["TMP"] = env["TMPDIR"] = str(scratch_dir)
    return env


__all__ = [
    "_CANARY_ENV_KEYS",
    "_CANARY_PROBE",
    "_CORE_CANARY_PREFIX",
    "_CORE_VERIFIER_ENTRYPOINTS",
    "_EXT_MIRROR_SKIP_DIRS",
    "_GOLDEN_CORE_PROBE",
    "_HOOK_CANARY_EXACT",
    "_HOOK_CANARY_PREFIXES",
    "_LIVE_CANARY_ENV_KEYS",
    "_LIVE_CANARY_PROBE",
    "_assert_safe_canary_path",
    "_build_canary_env",
    "_build_isolated_canary_env",
    "_copy_hook_roots",
    "_copy_tree_no_reparse",
    "_entries_touch_hook",
    "_is_scandir_reparse",
    "_link_or_copy_file",
    "_materialize_minimal_hook_mirror",
    "_safe_rel_under_mir",
    "_should_keep_canary_env_key",
    "_touches_hook_surface",
    "_unlink_deleted_hook_files",
    "_write_clean_bytes",
    "_write_staged_hook_files",
]
