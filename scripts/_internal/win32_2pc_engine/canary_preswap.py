# -*- coding: utf-8 -*-
"""Canary Pre-Swap/Post-Swap python -I -S, validazione JSON staging, cleanup e purge bytecode."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import shlex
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
from .tier_classifier import VERIFIER_ENTRYPOINTS

_HOOKS_JSON_REL = ".agents/plugins/nk-gate/hooks.json"
_HOOK_CANARY_EXACT: frozenset[str] = frozenset({"scripts/nk_hook_gate.py", "scripts/_boot.py", _HOOKS_JSON_REL})
_HOOK_CANARY_PREFIXES: Tuple[str, ...] = ("scripts/_internal/nk_hook_gate/",)
_CORE_VERIFIER_ENTRYPOINTS: Tuple[str, ...] = ("scripts/nk_hook_gate.py", "scripts/nk_sovereign_mcp.py", "scripts/win32_2pc_engine.py")
_CANARY_ENV_KEYS: Tuple[str, ...] = ("SYSTEMROOT", "TEMP", "TMP", "WINDIR")
_LIVE_CANARY_ENV_KEYS: Tuple[str, ...] = (
    "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "LOCALAPPDATA", "USERPROFILE",
    "NK_GOVERNANCE_HMAC_KEY_PATH", "NK_COMMIT_TRAIN_DIR", "NK_COMMIT_TRAIN_HMAC_KEY_PATH",
)
_CANARY_PROBE = (
    "import importlib, json, sys; from pathlib import Path; "
    "r = Path(sys.argv[1]); sys.path.insert(0, str(r / 'scripts')); "
    "(importlib.import_module('_boot') if (r / 'scripts' / '_boot.py').is_file() else None); "
    "hg = importlib.import_module('nk_hook_gate'); "
    "(importlib.import_module('_internal.nk_hook_gate.pre_invocation') if (r / 'scripts' / '_internal' / 'nk_hook_gate' / 'pre_invocation.py').is_file() else None); "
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
    "core_req = ('scripts/nk_hook_gate.py', 'scripts/nk_sovereign_mcp.py', 'scripts/win32_2pc_engine.py'); "
    "full_req = tc.VERIFIER_ENTRYPOINTS if (r / '.agents' / 'skills').is_dir() else (); "
    "req_rels = list(dict.fromkeys([*core_req, *full_req, *sys.argv[2:]])); "
    "missing = [rel for rel in req_rels if not (r / rel).is_file()]; "
    "assert not missing, f'missing_required_verifier_entrypoints:{missing}'; "
    "[ast.parse((r / rel).read_text(encoding='utf-8-sig'), filename=rel) for rel in dict.fromkeys([*req_rels, *[rel for rel in tc.VERIFIER_ENTRYPOINTS if (r / rel).is_file()]])]; "
    "(importlib.import_module('_boot') if (r / 'scripts' / '_boot.py').is_file() else None); "
    "hg = importlib.import_module('nk_hook_gate'); "
    "(importlib.import_module('_internal.nk_hook_gate.pre_invocation') if (r / 'scripts' / '_internal' / 'nk_hook_gate' / 'pre_invocation.py').is_file() else None); "
    "sm = importlib.import_module('nk_sovereign_mcp'); "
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
    + "((sm._verify_self_integrity(r, r / 'scripts')) if ((r / 'nk_tracking' / 'governance_lock.json').is_file() and (r / 'scripts' / 'nk_sovereign_mcp.py').is_file()) else None); "
    "print(json.dumps({'ok': True}))"
)


def _normalize_canary_rel(raw_rel: Any) -> str:
    rel_s = Path(raw_rel).as_posix()
    while rel_s.startswith("./"):
        rel_s = rel_s[2:]
    return rel_s.lstrip("/").lower()


def _entries_touch_hook(entries: Sequence[Tuple[Any, ...]], idx: int) -> bool:
    return any(_normalize_canary_rel(e[idx]) in _HOOK_CANARY_EXACT or _normalize_canary_rel(e[idx]).startswith(_HOOK_CANARY_PREFIXES) for e in entries)


def _touches_hook_surface(to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = ()) -> bool:
    return _entries_touch_hook(to_promote, 1) or _entries_touch_hook(validated_deletions, 0)


def _tok_is_valid_hook_step(i: int, low: List[str], expected_event: str, forbid_ro_only: bool) -> bool:
    tok = low[i]
    if tok == "--shadow" or tok.startswith("--shadow=") or any(ch in tok for ch in (";", "|", "&")):
        return False
    if forbid_ro_only and tok == "--ro-only":
        return False
    if tok == "--event":
        return i + 1 < len(low) and low[i + 1] == expected_event
    if tok.startswith("--event="):
        return tok.split("=", 1)[1] == expected_event
    return True


def _has_valid_hook_tokens(low: List[str], expected_event: str = "pretooluse", *, forbid_ro_only: bool = True) -> bool:
    return all(_tok_is_valid_hook_step(i, low, expected_event, forbid_ro_only) for i in range(len(low)))


def _has_py_nk_hook_target(low: List[str]) -> bool:
    stem = Path(low[0].replace("\\", "/")).name.removesuffix(".exe")
    if stem not in {"python", "python3", "py"} and not (stem.startswith("python3.") and stem[8:].replace(".", "").isdigit()):
        return False
    idx = 1
    while idx < len(low) and low[idx].startswith("-") and low[idx] != "--":
        f = low[idx]
        if f.startswith(("-c", "-m", "--command")) or (not f.startswith(("--", "-x", "-w")) and ("c" in f[1:] or "m" in f[1:])):
            return False
        idx += 1
    idx += 1 if idx < len(low) and low[idx] == "--" else 0
    return idx < len(low) and Path(low[idx].replace("\\", "/")).name == "nk_hook_gate.py"


def _is_valid_pretooluse_cmd(cmd: Any, *, allow_ro_only: bool = False) -> bool:
    if not isinstance(cmd, str) or not cmd.strip():
        return False
    try:
        low = [t.strip("\"'").lower() for t in shlex.split(cmd, posix=False) if t.strip("\"'")]
    except ValueError:
        return False
    if not low or not _has_valid_hook_tokens(low, "pretooluse", forbid_ro_only=not allow_ro_only):
        return False
    return Path(low[0].replace("\\", "/")).name == "nk_hook_gate.py" or _has_py_nk_hook_target(low)


def _cmd_has_ro_only(cmd: Any) -> bool:
    if not isinstance(cmd, str):
        return False
    try:
        return "--ro-only" in [t.strip("\"'").lower() for t in shlex.split(cmd, posix=False)]
    except ValueError:
        return True


def _item_cmds(item: Dict[str, Any]) -> List[Any]:
    cmds: List[Any] = [item.get("command")] if "command" in item else []
    hooks = item.get("hooks")
    if isinstance(hooks, list):
        cmds.extend(h.get("command") for h in hooks if isinstance(h, dict) and h.get("enabled") is not False)
    return cmds


def _assert_item_no_ro_write_abuse(item: Dict[str, Any], matcher: str) -> None:
    if any(tok in matcher for tok in ("*", "write_file", "run_command")) and any(_cmd_has_ro_only(c) for c in _item_cmds(item)):
        raise TwoPhaseCommitError("TIER_REDLINE_PRETOOLUSE_REMOVED: --ro-only vietato su matcher write_file/run_command/*.")


def _has_valid_item_cmd(item: Dict[str, Any]) -> bool:
    if _is_valid_pretooluse_cmd(item.get("command")):
        return True
    hooks = item.get("hooks")
    return isinstance(hooks, list) and any(isinstance(h, dict) and h.get("enabled") is not False and _is_valid_pretooluse_cmd(h.get("command")) for h in hooks)


def _item_has_ro_only_cmd(item: Dict[str, Any]) -> bool:
    return any(_is_valid_pretooluse_cmd(c, allow_ro_only=True) and _cmd_has_ro_only(c) for c in _item_cmds(item))


def _item_has_valid_pretooluse(item: Any) -> bool:
    if not isinstance(item, dict) or item.get("enabled") is False:
        return False
    m = item["matcher"] if "matcher" in item else "*"
    if not isinstance(m, str) or not m.strip():
        return False
    _assert_item_no_ro_write_abuse(item, m)
    if not ("*" in m or "write_file" in m or "run_command" in m):
        return False
    return _has_valid_item_cmd(item)


def _item_has_valid_ro_pretooluse(item: Any) -> bool:
    if not isinstance(item, dict) or item.get("enabled") is False:
        return False
    m = item.get("matcher", "")
    if not isinstance(m, str) or not m.strip():
        return False
    if m.strip() == "*":
        return _has_valid_item_cmd(item)
    return "read_file" in m and "grep_search" in m and (_item_has_ro_only_cmd(item) or _has_valid_item_cmd(item))


def _item_is_catchall_star(item: Any) -> bool:
    return isinstance(item, dict) and item.get("enabled") is not False and str(item.get("matcher", "*")) == "*" and _has_valid_item_cmd(item)


def _has_ro_or_catchall_matcher(ptu_list: List[Any]) -> bool:
    return any(_item_is_catchall_star(i) or _item_has_valid_ro_pretooluse(i) for i in ptu_list)


def _has_pretooluse_hook_gate(ptu_list: Any) -> bool:
    if not isinstance(ptu_list, list) or not ptu_list:
        return False
    return _has_ro_or_catchall_matcher(ptu_list) if any(_item_has_valid_pretooluse(i) for i in ptu_list) else False


def _is_valid_preinvocation_cmd(cmd: Any) -> bool:
    if not isinstance(cmd, str) or not cmd.strip() or "nk_acs_fastguard" in cmd.lower():
        return False
    try:
        low = [t.strip("\"'").lower() for t in shlex.split(cmd, posix=False) if t.strip("\"'")]
    except ValueError:
        return False
    return bool(low) and _has_valid_hook_tokens(low, "preinvocation") and ("pre-invocation" in low) and (Path(low[0].replace("\\", "/")).name == "nk_hook_gate.py" or _has_py_nk_hook_target(low))


def _assert_preinvocation_valid(preinv_list: Any) -> None:
    if preinv_list is None:
        return
    if not isinstance(preinv_list, list) or not preinv_list:
        raise TwoPhaseCommitError("TIER_REDLINE_PREINVOCATION_INVALID: PreInvocation vuoto o non valido.")
    if not any(isinstance(item, dict) and item.get("enabled") is not False and _is_valid_preinvocation_cmd(item.get("command")) for item in preinv_list):
        raise TwoPhaseCommitError("TIER_REDLINE_PREINVOCATION_INVALID: PreInvocation su nk_hook_gate.py pre-invocation mancante.")


def _assert_hooks_json_preserves_pretooluse(to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = ()) -> None:
    for del_entry in validated_deletions:
        if _normalize_canary_rel(del_entry[0]) == _HOOKS_JSON_REL:
            raise TwoPhaseCommitError(f"TIER_REDLINE_PRETOOLUSE_REMOVED: eliminazione {_HOOKS_JSON_REL} vietata.")
    for entry in to_promote:
        if _normalize_canary_rel(entry[1]) != _HOOKS_JSON_REL:
            continue
        try:
            data = json.loads(bytes(entry[3]).decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError, TypeError) as exc:
            raise TwoPhaseCommitError(f"TIER_REDLINE_PRETOOLUSE_REMOVED: hooks.json JSON non valido: {exc}") from exc
        gate_obj = data.get("nk-gate") if isinstance(data, dict) and isinstance(data.get("nk-gate"), dict) else data
        if not isinstance(gate_obj, dict) or gate_obj.get("enabled") is False or not _has_pretooluse_hook_gate(gate_obj.get("PreToolUse")):
            raise TwoPhaseCommitError("TIER_REDLINE_PRETOOLUSE_REMOVED: PreToolUse su nk_hook_gate.py mancante o disabilitato.")
        _assert_preinvocation_valid(gate_obj.get("PreInvocation"))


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


def _compute_required_verifiers(root: Path) -> List[str]:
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


def _run_canary_probe(target_dir: Path, probe_src: str, env_keys: Sequence[str], *, extra_args: Sequence[str] = ()) -> None:
    with tempfile.TemporaryDirectory(prefix="nk_cprobe_") as probe_tmp:
        proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", "-c", probe_src, str(target_dir), *extra_args], cwd=str(target_dir), env=_build_isolated_canary_env(env_keys, Path(probe_tmp)), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    _assert_canary_proc_ok(proc)


def run_hook_preswap_canary(root: Path, to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = ()) -> None:
    """Verifica in python -I -S -B -u su mirror NVMe i moduli hook staged prima del commit 2PC."""
    if not _should_run_hook_canary(root, to_promote, validated_deletions):
        return
    mir_parent = ensure_nvme_local_dir(Path(tempfile.gettempdir()) / "nk_canary_preswap", "mirror")
    mir = Path(tempfile.mkdtemp(prefix="canary_", dir=str(mir_parent))).resolve()
    try:
        _materialize_minimal_hook_mirror(root, mir, to_promote, validated_deletions)
        _run_canary_probe(mir, _CANARY_PROBE, _CANARY_ENV_KEYS)
    except TwoPhaseCommitError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        raise TwoPhaseCommitError(f"Errore esecuzione Canary Pre-Swap python -S: {exc}") from exc
    finally:
        safe_rmtree(mir)


def _run_live_canary_checked(resolved_root: Path, req_verifiers: List[str], err_prefix: str) -> None:
    try:
        _run_canary_probe(resolved_root, _LIVE_CANARY_PROBE, _LIVE_CANARY_ENV_KEYS, extra_args=req_verifiers)
    except TwoPhaseCommitError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        raise TwoPhaseCommitError(f"{err_prefix}: {exc}") from exc


def _run_mirror_step2(resolved_root: Path, to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]], req_verifiers: List[str]) -> Optional[BaseException]:
    mir_parent = ensure_nvme_local_dir(Path(tempfile.gettempdir()) / "nk_canary_preswap", "mirror")
    mir = Path(tempfile.mkdtemp(prefix="golden_", dir=str(mir_parent))).resolve()
    try:
        _materialize_minimal_hook_mirror(resolved_root, mir, to_promote, validated_deletions)
        _run_canary_probe(mir, _GOLDEN_CORE_PROBE, _LIVE_CANARY_ENV_KEYS, extra_args=req_verifiers)
        return None
    except TwoPhaseCommitError as exc:
        return exc
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        return TwoPhaseCommitError(f"Errore esecuzione Golden Core Canary Pre-Swap python -S: {exc}")
    finally:
        safe_rmtree(mir)


def run_golden_core_preswap_canary(root: Path, to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = (), *, is_tier_c: bool = False) -> None:
    """Verifica Step 1 un-overlaid stretto su produzione e Step 2 su mirror candidato in parallelo python -I -S."""
    _assert_hooks_json_preserves_pretooluse(to_promote, validated_deletions)
    if not (_touches_hook_surface(to_promote, validated_deletions) or is_tier_c):
        return
    resolved_root = Path(root).resolve()
    req_verifiers = _compute_required_verifiers(resolved_root)
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut_step1 = pool.submit(_run_live_canary_checked, resolved_root, req_verifiers, "Errore Step 1 Golden Core Un-overlaid python -S")
        step2_exc = _run_mirror_step2(resolved_root, to_promote, validated_deletions, req_verifiers)
        fut_step1.result()
    if step2_exc is not None:
        raise step2_exc


def run_post_swap_live_canary(root: Path, *, is_tier_c: bool = False) -> None:
    """Verifica Post-Swap live su root in python -I -S -B -u per promozioni Tier C."""
    if is_tier_c:
        resolved_root = Path(root).resolve()
        _run_live_canary_checked(resolved_root, _compute_required_verifiers(resolved_root), "Errore esecuzione Post-Swap Live Canary python -S")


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


def _remove_pycache_dirs(pycache_dirs: List[Path]) -> None:
    for pc_dir in sorted(pycache_dirs, key=lambda p: len(p.parts), reverse=True):
        for attempt in range(_consts.RETRY_ATTEMPTS_IO):
            pc_lp = _win_long_path(pc_dir)
            if not pc_lp.exists():
                break
            shutil.rmtree(pc_lp, ignore_errors=True)
            if pc_lp.exists() and attempt + 1 < _consts.RETRY_ATTEMPTS_IO:
                time.sleep(_consts.RETRY_DELAY_SEC_IO)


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
    """Rimuove bytecode .pyc/.pyo in scripts/ e tests/, limitando la scansione ai moduli toccati."""
    if touched_rel_paths is not None:
        _remove_pycache_dirs(_collect_touched_pycache_dirs(root, touched_rel_paths))
        return
    for rel_dir in ("scripts", "tests"):
        _purge_dir_bytecode(root / rel_dir)
