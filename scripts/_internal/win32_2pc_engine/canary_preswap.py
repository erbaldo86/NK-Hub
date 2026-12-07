# -*- coding: utf-8 -*-
"""Canary Pre-Swap e Post-Swap python -I -S per moduli hook/guard e Golden Core 2PC."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.nvme_mirror_helpers import safe_rmtree
from _internal.nk_common.nvme_storage_guards import ensure_nvme_local_dir
from _internal.nk_common.staging_manifest import is_reparse_entry

from .constants import TwoPhaseCommitError
from .tier_classifier import VERIFIER_ENTRYPOINTS

_HOOKS_JSON_REL = ".agents/plugins/nk-gate/hooks.json"
_HOOK_CANARY_EXACT: frozenset[str] = frozenset({"scripts/nk_hook_gate.py", "scripts/nk_acs_fastguard.py", _HOOKS_JSON_REL})
_HOOK_CANARY_PREFIXES: Tuple[str, ...] = ("scripts/_internal/nk_hook_gate/", "scripts/_internal/nk_acs_fastguard/")
_CORE_VERIFIER_ENTRYPOINTS: Tuple[str, ...] = ("scripts/nk_hook_gate.py", "scripts/nk_acs_fastguard.py", "scripts/nk_sovereign_mcp.py", "scripts/win32_2pc_engine.py")
_CANARY_ENV_KEYS: Tuple[str, ...] = ("SYSTEMROOT", "TEMP", "TMP", "WINDIR")
_LIVE_CANARY_ENV_KEYS: Tuple[str, ...] = ("SYSTEMROOT", "TEMP", "TMP", "WINDIR", "LOCALAPPDATA", "USERPROFILE", "NK_GOVERNANCE_HMAC_KEY_PATH", "NK_COMMIT_TRAIN_DIR", "NK_COMMIT_TRAIN_HMAC_KEY_PATH")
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
_GOLDEN_CORE_PROBE = (
    "import ast, importlib, json, sys; from pathlib import Path; "
    "r = Path(sys.argv[1]); sys.path.insert(0, str(r / 'scripts')); "
    "tc = importlib.import_module('_internal.win32_2pc_engine.tier_classifier'); "
    "core_req = ('scripts/nk_hook_gate.py', 'scripts/nk_acs_fastguard.py', 'scripts/nk_sovereign_mcp.py', 'scripts/win32_2pc_engine.py'); "
    "full_req = tc.VERIFIER_ENTRYPOINTS if (r / '.agents' / 'skills').is_dir() else (); "
    "req_rels = list(dict.fromkeys([*core_req, *full_req, *sys.argv[2:]])); "
    "missing = [rel for rel in req_rels if not (r / rel).is_file()]; "
    "assert not missing, f'missing_required_verifier_entrypoints:{missing}'; "
    "[ast.parse((r / rel).read_text(encoding='utf-8-sig'), filename=rel) for rel in dict.fromkeys([*req_rels, *[rel for rel in tc.VERIFIER_ENTRYPOINTS if (r / rel).is_file()]])]; "
    "hg = importlib.import_module('nk_hook_gate'); "
    "importlib.import_module('nk_acs_fastguard'); "
    "importlib.import_module('nk_sovereign_mcp'); "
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
    "print(json.dumps({'ok': True}))"
)
_LIVE_CANARY_PROBE = (
    "import ast, importlib, json, sys; from pathlib import Path; "
    "r = Path(sys.argv[1]); sys.path.insert(0, str(r / 'scripts')); "
    "tc = importlib.import_module('_internal.win32_2pc_engine.tier_classifier'); "
    "core_req = ('scripts/nk_hook_gate.py', 'scripts/nk_acs_fastguard.py', 'scripts/nk_sovereign_mcp.py', 'scripts/win32_2pc_engine.py'); "
    "full_req = tc.VERIFIER_ENTRYPOINTS if (r / '.agents' / 'skills').is_dir() else (); "
    "req_rels = list(dict.fromkeys([*core_req, *full_req, *sys.argv[2:]])); "
    "missing = [rel for rel in req_rels if not (r / rel).is_file()]; "
    "assert not missing, f'missing_required_verifier_entrypoints:{missing}'; "
    "[ast.parse((r / rel).read_text(encoding='utf-8-sig'), filename=rel) for rel in dict.fromkeys([*req_rels, *[rel for rel in tc.VERIFIER_ENTRYPOINTS if (r / rel).is_file()]])]; "
    "hg = importlib.import_module('nk_hook_gate'); "
    "importlib.import_module('nk_acs_fastguard'); "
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
    "((sm._verify_self_integrity(r, r / 'scripts')) if ((r / 'nk_tracking' / 'governance_lock.json').is_file() and (r / 'scripts' / 'nk_sovereign_mcp.py').is_file()) else None); "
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

def _touches_hook_surface(to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = ()) -> bool:
    return _entries_touch_hook(to_promote, 1) or _entries_touch_hook(validated_deletions, 0)

def _has_valid_hook_tokens(low: List[str]) -> bool:
    for i, tok in enumerate(low):
        if tok == "--shadow" or tok.startswith("--shadow=") or ";" in tok or "|" in tok or "&" in tok:
            return False
        if tok == "--event" and (i + 1 >= len(low) or low[i + 1] != "pretooluse"):
            return False
        if tok.startswith("--event=") and tok.split("=", 1)[1] != "pretooluse":
            return False
    return True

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

def _is_valid_pretooluse_cmd(cmd: Any) -> bool:
    if not isinstance(cmd, str) or not cmd.strip():
        return False
    try:
        low = [t.strip("\"'").lower() for t in shlex.split(cmd, posix=False) if t.strip("\"'")]
    except ValueError:
        return False
    if not low or not _has_valid_hook_tokens(low):
        return False
    return Path(low[0].replace("\\", "/")).name == "nk_hook_gate.py" or _has_py_nk_hook_target(low)

def _item_has_valid_pretooluse(item: Any) -> bool:
    if not isinstance(item, dict) or item.get("enabled") is False:
        return False
    m = item["matcher"] if "matcher" in item else "*"
    if not isinstance(m, str) or not m.strip() or not ("*" in m or "write_file" in m or "run_command" in m):
        return False
    if _is_valid_pretooluse_cmd(item.get("command")):
        return True
    hooks = item.get("hooks")
    return isinstance(hooks, list) and any(isinstance(h, dict) and h.get("enabled") is not False and _is_valid_pretooluse_cmd(h.get("command")) for h in hooks)

def _has_pretooluse_hook_gate(ptu_list: Any) -> bool:
    return isinstance(ptu_list, list) and bool(ptu_list) and any(_item_has_valid_pretooluse(item) for item in ptu_list)

def _assert_hooks_json_preserves_pretooluse(to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = ()) -> None:
    """Rifiuta eliminazione di hooks.json o rimozione dell'hook PreToolUse su nk_hook_gate.py."""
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
        st = entry.stat(follow_symlinks=False)
        attrs = getattr(st, "st_file_attributes", None)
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

def _should_keep_canary_env_key(k: str, keys: Sequence[str], include_ct: bool) -> bool:
    return k in keys or (include_ct and k.startswith("NK_COMMIT_TRAIN_"))

def _build_canary_env(keys: Sequence[str] = _CANARY_ENV_KEYS) -> Dict[str, str]:
    include_ct = "NK_COMMIT_TRAIN_HMAC_KEY_PATH" in keys or "NK_COMMIT_TRAIN_DIR" in keys
    return {k: v for k, v in os.environ.items() if _should_keep_canary_env_key(k, keys, include_ct)}

def _compute_required_verifiers(root: Path) -> List[str]:
    req: List[str] = list(_CORE_VERIFIER_ENTRYPOINTS)
    is_full_hub = (root / ".agents" / "skills").is_dir()
    for rel in VERIFIER_ENTRYPOINTS:
        if rel not in req and (is_full_hub or (root / rel).is_file()):
            req.append(rel)
    return req

def _should_run_hook_canary(root: Path, to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]]) -> bool:
    if not _touches_hook_surface(to_promote, validated_deletions):
        return False
    return (root / "scripts" / "nk_hook_gate.py").is_file() or any(_normalize_canary_rel(e[1]) == "scripts/nk_hook_gate.py" for e in to_promote)

def _assert_canary_proc_ok(proc: subprocess.CompletedProcess[str]) -> None:
    if proc.returncode != 0:
        raise TwoPhaseCommitError(f"Canary Pre-Swap python -S fallito (rc={proc.returncode}): {(proc.stderr or proc.stdout).strip()[:300]}")
    parsed = json.loads((proc.stdout or "").strip())
    if parsed != {"ok": True}:
        raise TwoPhaseCommitError(f"Output Canary Pre-Swap non valido: {parsed!r}")

def _run_canary_probe(target_dir: Path, probe_src: str, env_keys: Sequence[str], *, extra_args: Sequence[str] = ()) -> None:
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", "-c", probe_src, str(target_dir), *extra_args],
                          cwd=str(target_dir), env=_build_canary_env(env_keys), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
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
