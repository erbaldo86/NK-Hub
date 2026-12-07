# -*- coding: utf-8 -*-
"""Esecutore protetto nk_git_push con lock verify, circuit breaker e push ledger HMAC (pure stdlib -S)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.io import atomic_write_json, win_long_path
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, resolve_local_appdata_dir
from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest
from _internal.nk_common.paths import is_nk_proget_online_path
from _internal.nk_common.report_signing import _read_report_key_bytes
from _internal.nk_common.session_grant_store import ensure_session_grant_hmac_key, verify_session_grant
from _internal.nk_common.staging_manifest import canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook
from _internal.nk_common.win32_mutex import repo_path_hash12
from _internal.nk_sovereign_mcp.handlers_exec import build_signed_mcp_receipt
from _internal.nk_sovereign_mcp.win32_job import exec_in_win32_job
from _internal.win32_2pc_engine.io_and_paths import get_repo_batch_mutex_name
from _internal.win32_2pc_engine.mutex import Win32NamedMutex

_CONV_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_REMOTE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,128}$")
_PROTECTED_FORCE_BRANCHES = frozenset(("main", "master", "production"))
_REF_NAMESPACE_PREFIXES = ("refs/", "heads/", "tags/", "remotes/")
_PUSH_BOOL_FLAGS = ("dry_run", "set_upstream", "force", "push_tags")
_PUSH_LEDGER_DOMAIN = b"nk-push-ledger-v1:"
_GIT_ENV_EXACT = frozenset({
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP",
    "LOCALAPPDATA", "USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH",
    "APPDATA", "SYSTEMDRIVE", "PROGRAMDATA", "SSH_AUTH_SOCK",
})
_PUSH_MANDATORY_LOCKS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("oracle_lock.json", ("tests",)),
    ("oracle_lock_holdout.json", ("nk_tracking", "oracle_holdout")),
    ("governance_lock.json", ("scripts",)),
    ("tensor_rsi_lock.json", ("nk_genome", "configs", "tensor_rsi")),
)
_WIN32_NO_WINDOW = 0x08000200
_MAX_PUSH_PER_HOUR = 10
_MAX_PUSH_PER_MIN = 3


def _build_git_env() -> Dict[str, str]:
    """Applica una allowlist stretta al subprocesso git eliminando variabili GIT_* iniettate."""
    return {k: v for k, v in os.environ.items() if k in _GIT_ENV_EXACT}


def _parse_bool_flag(args: Mapping[str, Any], key: str) -> bool:
    """Valida strict un flag booleano accettando solo None (False) o bool."""
    val = args.get(key)
    if val is None:
        return False
    if isinstance(val, bool):
        return val
    raise ValueError(f"Invalid boolean flag '{key}'")


def _deny_push(repo_root: Path, cid: str, reason: str, *, details: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    return build_signed_mcp_receipt(
        repo_root, tool_name="nk_git_push", status="DENIED", conv_id=cid or "mcp_anonymous",
        tier="TIER_B", exit_code=1, reason=reason, details=details,
    )


def _validate_push_auth(repo_root: Path, cid: str) -> Optional[Dict[str, Any]]:
    if not cid or cid.lower().startswith("default_") or not _CONV_ID_RE.fullmatch(cid):
        return _deny_push(repo_root, cid, "missing_or_invalid_conv_id")
    if is_nk_proget_online_path(repo_root):
        return _deny_push(repo_root, cid, "GIT_PUSH_ONLINE_READONLY_DENIED")
    gr = verify_session_grant(repo_root, cid)
    if not gr.get("valid"):
        return _deny_push(repo_root, cid, f"grant_invalid:{gr.get('reason')}")
    return None


def _resolve_current_branch(repo_root: Path, git_env: Dict[str, str]) -> Optional[str]:
    cflags = _WIN32_NO_WINDOW if sys.platform == "win32" else 0
    rc, timed_out, out_txt, _ = exec_in_win32_job(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"], str(repo_root), git_env, cflags, 30.0,
    )
    if timed_out or rc != 0:
        return None
    br = out_txt.strip()
    return None if (not br or br == "HEAD") else br


def _is_invalid_branch_name(branch: str) -> bool:
    low = branch.lower()
    return (
        not branch or branch == "HEAD" or branch.startswith(("-", "/")) or branch.endswith("/")
        or ".." in branch or "//" in branch or low.endswith(".lock")
        or low.startswith(_REF_NAMESPACE_PREFIXES) or not _BRANCH_RE.fullmatch(branch)
    )


def _validate_remote_and_branch(args: Mapping[str, Any], repo_root: Path, git_env: Dict[str, str]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    remote = str(args.get("remote") or "origin").strip() or "origin"
    if remote.startswith("-") or not _REMOTE_RE.fullmatch(remote) or remote in (".", ".."):
        return None, None, "GIT_PUSH_INVALID_REMOTE"
    raw_branch = str(args.get("branch") or "").strip()
    branch = raw_branch if raw_branch else (_resolve_current_branch(repo_root, git_env) or "")
    if _is_invalid_branch_name(branch):
        return None, None, "GIT_PUSH_INVALID_OR_DETACHED_BRANCH"
    return remote, branch, None


def _normalize_force_branch(low: str) -> Optional[str]:
    if low.startswith("refs/heads/"):
        return low[len("refs/heads/"):]
    if low.startswith("heads/"):
        return low[len("heads/"):]
    if low.startswith(("refs/tags/", "tags/", "refs/remotes/", "remotes/", "refs/")):
        return None
    return low


def _is_protected_branch_norm(norm: Optional[str]) -> bool:
    return norm is None or norm in _PROTECTED_FORCE_BRANCHES or norm.startswith("release/")


def _is_force_protected_branch(branch: str) -> bool:
    return _is_protected_branch_norm(_normalize_force_branch(branch.strip().lower()))


def _verify_push_locks(repo_root: Path) -> Optional[str]:
    """Verifica fail-closed tutti i 4 lock canonici del hub prima di git push."""
    for lk_name, target_parts in _PUSH_MANDATORY_LOCKS:
        lk_path = repo_root / "nk_tracking" / lk_name
        target_sub = repo_root.joinpath(*target_parts)
        if is_reparse_entry(lk_path.parent) or is_reparse_entry(lk_path) or is_reparse_entry(target_sub):
            return "GIT_PUSH_LOCK_DRIFT_DENIED"
        if lk_path.is_file():
            res = verify_oracle_lock_manifest(lk_path, target_sub)
            if not res.get("passed"):
                return "GIT_PUSH_LOCK_DRIFT_DENIED"
        elif target_sub.is_dir() and any(target_sub.iterdir()):
            return "GIT_PUSH_LOCK_DRIFT_DENIED"
    return None


def _resolve_push_ledger_path(repo_h12: str) -> Path:
    if env_p := os.environ.get("NK_GIT_PUSH_LEDGER_PATH", "").strip():
        cand = Path(env_p).expanduser()
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "push_ledger" / f"{repo_h12}.json"
    for p in (cand.parent.parent, cand.parent, cand):
        if p.is_symlink() or is_reparse_entry(p):
            raise OSError(f"Reparse point vietato su push_ledger: {p}")
    return cand.resolve()


def _compute_push_ledger_hmac(body: Mapping[str, Any], key_bytes: bytes) -> str:
    clean = {k: v for k, v in body.items() if k != "hmac_sha256"}
    return hmac.new(key_bytes, _PUSH_LEDGER_DOMAIN + canonical_json_bytes(clean), hashlib.sha256).hexdigest()


def _load_push_ledger_unlocked(ledger_path: Path, repo_h12: str, key_bytes: bytes) -> List[Dict[str, Any]]:
    if is_reparse_entry(ledger_path):
        raise OSError(f"Reparse point vietato su push_ledger: {ledger_path}")
    if not ledger_path.is_file():
        return []
    data = json.loads(win_long_path(ledger_path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    if not isinstance(data, dict) or data.get("repo_hash12") != repo_h12 or not is_valid_sha256_hex(data.get("hmac_sha256")):
        raise ValueError("push_ledger.json non valido o binding mismatch")
    if not hmac.compare_digest(_compute_push_ledger_hmac(data, key_bytes), str(data["hmac_sha256"]).lower()):
        raise ValueError("push_ledger.json HMAC non valido")
    pushes = data.get("pushes")
    if not isinstance(pushes, list):
        raise ValueError("push_ledger.json campo pushes non valido")
    return [dict(p) for p in pushes if isinstance(p, dict)]


def _is_breaker_tripped(pushes: List[Dict[str, Any]], now_ts: float) -> bool:
    recent_hr = sum(1 for p in pushes if isinstance(p.get("ts"), (int, float)) and (now_ts - float(p["ts"])) <= 3600.0)
    recent_min = sum(1 for p in pushes if isinstance(p.get("ts"), (int, float)) and (now_ts - float(p["ts"])) <= 60.0)
    return recent_hr >= _MAX_PUSH_PER_HOUR or recent_min >= _MAX_PUSH_PER_MIN


def _check_push_circuit_breaker(repo_h12: str, ledger_path: Path, key_bytes: bytes) -> Optional[str]:
    with FailClosedNamedMutex(f"Local\\NK_PushLedger_{repo_h12}", wait_ms=5000):
        pushes = _load_push_ledger_unlocked(ledger_path, repo_h12, key_bytes)
    return "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED" if _is_breaker_tripped(pushes, time.time()) else None


def _write_push_ledger_unlocked(
    repo_h12: str, ledger_path: Path, key_bytes: bytes, pushes: List[Dict[str, Any]], entry: Dict[str, Any],
) -> None:
    cutoff = time.time() - 86400.0
    kept = [p for p in pushes if isinstance(p.get("ts"), (int, float)) and float(p["ts"]) >= cutoff]
    kept.append(entry)
    body: Dict[str, Any] = {"version": "v1", "repo_hash12": repo_h12, "pushes": kept}
    body["hmac_sha256"] = _compute_push_ledger_hmac(body, key_bytes)
    ok, err = atomic_write_json(ledger_path, body, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura push_ledger fallita: {err}")


def _reserve_push_ledger_slot(
    repo_h12: str, ledger_path: Path, key_bytes: bytes, entry: Dict[str, Any],
) -> Optional[str]:
    """Verifica il circuit breaker e pre-registra atomicamente lo slot PRIMA di lanciare git push."""
    with FailClosedNamedMutex(f"Local\\NK_PushLedger_{repo_h12}", wait_ms=5000):
        pushes = _load_push_ledger_unlocked(ledger_path, repo_h12, key_bytes)
        if _is_breaker_tripped(pushes, time.time()):
            return "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED"
        _write_push_ledger_unlocked(repo_h12, ledger_path, key_bytes, pushes, entry)
    return None


def _build_git_push_flags(args: Mapping[str, Any], force: bool) -> List[str]:
    flags: List[str] = []
    if _parse_bool_flag(args, "dry_run"):
        flags.append("--dry-run")
    if _parse_bool_flag(args, "set_upstream"):
        flags.append("--set-upstream")
    if force:
        flags.append("--force-with-lease")
    if _parse_bool_flag(args, "push_tags"):
        flags.append("--tags")
    return flags


def _acquire_push_slot_or_check(
    dry_run: bool, repo_h12: str, ledger_path: Path, key_bytes: bytes,
    cid: str, remote: str, branch: str, force: bool,
) -> Optional[str]:
    if dry_run:
        return _check_push_circuit_breaker(repo_h12, ledger_path, key_bytes)
    slot_entry = {"ts": time.time(), "conv_id": cid, "remote": remote, "branch": branch, "force": force, "pre_registered": True}
    return _reserve_push_ledger_slot(repo_h12, ledger_path, key_bytes, slot_entry)


def _validate_force_push_policy(
    args: Mapping[str, Any], repo_root: Path, cid: str, branch: str,
) -> Optional[Dict[str, Any]]:
    force = _parse_bool_flag(args, "force")
    if force and _parse_bool_flag(args, "push_tags"):
        return _deny_push(repo_root, cid, "GIT_PUSH_FORCE_WITH_TAGS_DENIED", details={"branch": branch})
    if force and _is_force_protected_branch(branch):
        return _deny_push(repo_root, cid, "GIT_PUSH_FORCE_PROTECTED_BRANCH_DENIED", details={"branch": branch})
    return None


def _run_locked_git_push(
    args: Mapping[str, Any], repo_root: Path, cid: str, remote: str, branch: str, force: bool, git_env: Dict[str, str],
) -> Dict[str, Any]:
    if force and _parse_bool_flag(args, "push_tags"):
        return _deny_push(repo_root, cid, "GIT_PUSH_FORCE_WITH_TAGS_DENIED", details={"branch": branch})
    dry_run = _parse_bool_flag(args, "dry_run")
    repo_h12 = repo_path_hash12(repo_root.resolve())
    with Win32NamedMutex(get_repo_batch_mutex_name(repo_root), timeout_ms=15000, is_path=False):
        if lock_err := _verify_push_locks(repo_root):
            return _deny_push(repo_root, cid, lock_err)
        ledger_path = _resolve_push_ledger_path(repo_h12)
        key_bytes = _read_report_key_bytes(ensure_session_grant_hmac_key())
        if cb_err := _acquire_push_slot_or_check(dry_run, repo_h12, ledger_path, key_bytes, cid, remote, branch, force):
            return _deny_push(repo_root, cid, cb_err)
        cmd = ["git", "push", *_build_git_push_flags(args, force), "--", remote, branch]
        cflags = _WIN32_NO_WINDOW if sys.platform == "win32" else 0
        rc, timed_out, out_txt, err_txt = exec_in_win32_job(cmd, str(repo_root), git_env, cflags, 120.0)
        ok = rc == 0 and not timed_out
    det = {"remote": remote, "branch": branch, "dry_run": dry_run, "force": force, "stdout": out_txt[:4000], "stderr": err_txt[:4000], "timed_out": timed_out}
    reason = "ok" if ok else ("git_push_timeout" if timed_out else (err_txt.strip()[:240] or f"git_push_failed:{rc}"))
    return build_signed_mcp_receipt(
        repo_root, tool_name="nk_git_push", status=("OK" if ok else "ERROR"), conv_id=cid,
        tier="TIER_B", exit_code=(124 if timed_out else rc), reason=reason, details=det,
    )


def _validate_push_bool_flags(args: Mapping[str, Any], repo_root: Path, cid: str) -> Optional[Dict[str, Any]]:
    for k in _PUSH_BOOL_FLAGS:
        try:
            _parse_bool_flag(args, k)
        except ValueError:
            return _deny_push(repo_root, cid, "GIT_PUSH_INVALID_FLAG", details={"flag": k})
    return None


def execute_nk_git_push(args: Mapping[str, Any], repo_root: Path, cid: str) -> Dict[str, Any]:
    """Valida grant, branch, lock, circuit breaker ed esegue git push confinato sotto mutex."""
    if auth_den := _validate_push_auth(repo_root, cid):
        return auth_den
    if flag_den := _validate_push_bool_flags(args, repo_root, cid):
        return flag_den
    git_env = _build_git_env()
    remote, branch, rb_err = _validate_remote_and_branch(args, repo_root, git_env)
    if rb_err or not remote or not branch:
        return _deny_push(repo_root, cid, rb_err or "GIT_PUSH_INVALID_OR_DETACHED_BRANCH")
    if force_den := _validate_force_push_policy(args, repo_root, cid, branch):
        return force_den
    try:
        return _run_locked_git_push(args, repo_root, cid, remote, branch, _parse_bool_flag(args, "force"), git_env)
    except (OSError, ValueError, TimeoutError) as exc:
        return build_signed_mcp_receipt(
            repo_root, tool_name="nk_git_push", status="ERROR", conv_id=cid,
            tier="TIER_B", exit_code=1, reason=f"git_push_error:{exc}",
        )
