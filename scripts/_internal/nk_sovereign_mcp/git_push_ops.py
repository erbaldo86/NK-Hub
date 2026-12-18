# -*- coding: utf-8 -*-
"""Operazioni git push confinate, 3-lock Hub, push hygiene External App e circuit breaker (pure stdlib -S)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import _read_report_key_bytes
from _internal.nk_common.io import canonical_json_bytes, atomic_write_json, is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook, win_long_path
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12, resolve_local_appdata_dir
from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest
from _internal.nk_common.paths import is_nk_proget_online_path
from _internal.nk_common.session_grant_store import ensure_session_grant_hmac_key, verify_session_grant
from _internal.nk_sovereign_mcp.handlers_exec import build_signed_mcp_receipt, exec_in_win32_job
from _internal.win32_2pc_engine.constants import get_repo_batch_mutex_name
from _internal.win32_2pc_engine.mutex import Win32NamedMutex
from _internal.win32_2pc_engine.tier_classifier import classify_repo_role

_CONV_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_REMOTE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,128}$")
_GIT_HASH_LINE_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_GIT_RAW_PATH_RE = re.compile(r"^:[0-7]{6} [0-7]{6} [0-9a-fA-F]{40,64} [0-9a-fA-F]{40,64} [A-Z][0-9]*\t(.+)$", re.MULTILINE)
_PROTECTED_FORCE_BRANCHES = frozenset(("main", "master", "production"))
_REF_NAMESPACE_PREFIXES = ("refs/", "heads/", "tags/", "remotes/")
_PUSH_BOOL_FLAGS = ("dry_run", "set_upstream", "force", "push_tags")
_PUSH_LEDGER_DOMAIN = b"nk-push-ledger-v1:"
_GIT_ENV_EXACT = frozenset({
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "TMPDIR", "LOCALAPPDATA", "USERPROFILE",
    "HOME", "XDG_DATA_HOME", "HOMEDRIVE", "HOMEPATH", "APPDATA", "SYSTEMDRIVE", "PROGRAMDATA", "SSH_AUTH_SOCK",
})
_PUSH_MANDATORY_LOCKS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("oracle_lock.json", ("tests",)), ("oracle_lock_holdout.json", ("nk_tracking", "oracle_holdout")), ("governance_lock.json", ("scripts",)),
)
_ENV_SAFE_BASENAMES = frozenset({".env.example", ".env.sample", ".env.template"})
_SECRET_EXACT_BASENAMES = frozenset({"id_rsa", "id_ed25519"})
_SECRET_MARKERS_BYTES: Tuple[bytes, ...] = (
    b"BEGIN PRIVATE KEY", b"BEGIN RSA PRIVATE KEY", b"BEGIN OPENSSH PRIVATE KEY",
    b"BEGIN EC PRIVATE KEY", b"BEGIN PGP PRIVATE KEY BLOCK", b"BEGIN DSA PRIVATE KEY", b"BEGIN ENCRYPTED PRIVATE KEY",
)
_SECRET_MARKERS_STR: Tuple[str, ...] = tuple(m.decode("ascii") for m in _SECRET_MARKERS_BYTES)
_TOKEN_PAT_STR = (
    r"(?:ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,}|AKIA[0-9A-Z]{16}|"
    r"AIza[0-9A-Za-z_-]{35}|sk-(?:live|test|proj)-[A-Za-z0-9_-]{16,}|xox[baprs]-[A-Za-z0-9-]{10,})"
)
_SECRET_TOKEN_RE_BYTES = re.compile(_TOKEN_PAT_STR.encode("ascii"))
_SECRET_TOKEN_RE_STR = re.compile(_TOKEN_PAT_STR)
_HUB_PATCH_EXEMPT_SUFFIXES = ("git_push_ops.py", "appsec_engine.py")
_WIN32_NO_WINDOW, _MAX_PUSH_PER_HOUR, _MAX_PUSH_PER_MIN = 0x08000200, 10, 3


def _pkg_attr(name: str, default: Any) -> Any:
    """Risolve eventuali monkeypatch applicati sul pacchetto facciata nk_sovereign_mcp."""
    for mod_name in ("_internal.nk_sovereign_mcp", "scripts._internal.nk_sovereign_mcp"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            val = getattr(mod, name)
            if val is not default:
                return val
    return default


def _build_git_env(*, env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    src_env = env if env is not None else os.environ
    return {k: v for k, v in src_env.items() if k in _GIT_ENV_EXACT}


def _parse_bool_flag(args: Mapping[str, Any], key: str) -> bool:
    val = args.get(key)
    if val is None or isinstance(val, bool):
        return bool(val) if val is not None else False
    raise ValueError(f"Invalid boolean flag '{key}'")


def _deny_push(repo_root: Path, cid: str, reason: str, *, details: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    mk_rcpt = _pkg_attr("build_signed_mcp_receipt", build_signed_mcp_receipt)
    return mk_rcpt(repo_root, tool_name="nk_git_push", status="DENIED", conv_id=cid or "mcp_anonymous", tier="TIER_B", exit_code=1, reason=reason, details=details)


def _validate_push_auth(repo_root: Path, cid: str, *, env: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, Any]]:
    eff_env = os.environ if env is None else env
    if not cid or cid.lower().startswith("default_") or not _CONV_ID_RE.fullmatch(cid):
        return _deny_push(repo_root, cid, "missing_or_invalid_conv_id")
    if is_nk_proget_online_path(repo_root) or classify_repo_role(repo_root) == "ONLINE_READONLY":
        return _deny_push(repo_root, cid, "GIT_PUSH_ONLINE_READONLY_DENIED")
    gr = _pkg_attr("verify_session_grant", verify_session_grant)(repo_root, cid)
    if not gr.get("valid"):
        return _deny_push(repo_root, cid, f"grant_invalid:{gr.get('reason')}")
    tier_s = str(gr.get("allowed_tier") or "")
    if tier_s == "TIER_B_AUTO_EXT":
        return _deny_push(repo_root, cid, "GIT_PUSH_TIER_B_AUTO_EXT_DENIED")
    is_night_env = (
        str(eff_env.get("NK_NIGHT_MODE") or "").strip().lower() in ("1", "true", "yes")
        or str(eff_env.get("NK_NIGHT_WORKER_ROLE") or "").strip().lower() == "night_worker"
        or str(eff_env.get("NK_NIGHT_MAX_CHILD_SPAWNS") or "").strip() == "0"
    )
    if tier_s == "TIER_B_OVERNIGHT" or is_night_env:
        return _deny_push(repo_root, cid, "GIT_PUSH_TIER_B_OVERNIGHT_DENIED")
    return None


def _resolve_current_branch(
    repo_root: Path, git_env: Dict[str, str], *, run_sub_fn: Any = None,
) -> Optional[str]:
    exec_fn = run_sub_fn or _pkg_attr("exec_in_win32_job", exec_in_win32_job)
    rc, timed_out, out_txt, _ = exec_fn(["git", "rev-parse", "--abbrev-ref", "HEAD"], str(repo_root), git_env, _WIN32_NO_WINDOW if sys.platform == "win32" else 0, 30.0)
    if timed_out or rc != 0:
        return None
    br = out_txt.strip()
    return None if (not br or br == "HEAD") else br


def _has_forbidden_ref_chars(val: str, extra: Tuple[str, ...]) -> bool:
    return any(ch in val for ch in extra) or any(ch.isspace() or ord(ch) < 32 for ch in val)


def _is_invalid_remote_name(remote: str) -> bool:
    return not remote or remote.startswith("-") or remote in (".", "..") or _has_forbidden_ref_chars(remote, ("/", "\\", ":", "@")) or not _REMOTE_RE.fullmatch(remote)


def _is_invalid_branch_name(branch: str) -> bool:
    low = branch.lower()
    if _has_forbidden_ref_chars(branch, (":", "+", "@", "\\")):
        return True
    return not branch or branch == "HEAD" or branch.startswith(("-", "/")) or branch.endswith("/") or ".." in branch or "//" in branch or low.endswith(".lock") or low.startswith(_REF_NAMESPACE_PREFIXES) or not _BRANCH_RE.fullmatch(branch)


def _validate_remote_and_branch(
    args: Mapping[str, Any], repo_root: Path, git_env: Dict[str, str], *, run_sub_fn: Any = None,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    remote = str(args.get("remote") or "origin").strip() or "origin"
    if _is_invalid_remote_name(remote):
        return None, None, "GIT_PUSH_INVALID_REMOTE"
    raw_branch = str(args.get("branch") or "").strip()
    branch = raw_branch if raw_branch else (_resolve_current_branch(repo_root, git_env, run_sub_fn=run_sub_fn) or "")
    return (None, None, "GIT_PUSH_INVALID_OR_DETACHED_BRANCH") if _is_invalid_branch_name(branch) else (remote, branch, None)


def _normalize_force_branch(low: str) -> Optional[str]:
    for pfx in ("refs/heads/", "heads/"):
        if low.startswith(pfx):
            return low[len(pfx):]
    return None if low.startswith(("refs/tags/", "tags/", "refs/remotes/", "remotes/", "refs/")) else low


def _is_force_protected_branch(branch: str) -> bool:
    norm = _normalize_force_branch(branch.strip().lower())
    return norm is None or norm in _PROTECTED_FORCE_BRANCHES or norm.startswith("release/")


def _verify_push_locks(repo_root: Path, *, verify_locks_fn: Any = None) -> Optional[str]:
    ver_fn = verify_locks_fn or _pkg_attr("verify_oracle_lock_manifest", verify_oracle_lock_manifest)
    for lk_name, target_parts in _PUSH_MANDATORY_LOCKS:
        lk_path, target_sub = repo_root / "nk_tracking" / lk_name, repo_root.joinpath(*target_parts)
        if is_reparse_entry(lk_path.parent) or is_reparse_entry(lk_path) or is_reparse_entry(target_sub):
            return "GIT_PUSH_LOCK_DRIFT_DENIED"
        if lk_path.is_file():
            if not ver_fn(lk_path, target_sub, require_hmac=(lk_name == "governance_lock.json")).get("passed"):
                return "GIT_PUSH_LOCK_DRIFT_DENIED"
        elif target_sub.is_dir() and any(target_sub.iterdir()):
            return "GIT_PUSH_LOCK_DRIFT_DENIED"
    return None


def _is_forbidden_secret_rel(rel_path: str) -> bool:
    base = str(rel_path or "").replace("\\", "/").strip().rsplit("/", 1)[-1].lower()
    if not base:
        return False
    if base in _SECRET_EXACT_BASENAMES or base.endswith((".pem", ".key")):
        return True
    return (base == ".env" or base.startswith(".env.")) and base not in _ENV_SAFE_BASENAMES


def _split_git_paths(raw: str) -> List[str]:
    parts = raw.split("\x00") if "\x00" in raw else raw.splitlines()
    return [s for seg in parts if (s := seg.strip())]


def _split_git_log_paths(raw: str) -> List[str]:
    out: List[str] = []
    for seg in (raw.split("\x00") if "\x00" in raw else raw.splitlines()):
        for line in seg.splitlines():
            if (s := line.strip()) and not _GIT_HASH_LINE_RE.fullmatch(s):
                out.append(s)
    return out


def _has_remote_tracking_ref(repo_root: Path, remote: str, branch: str) -> bool:
    git_dir = repo_root / ".git"
    if not git_dir.is_dir():
        return True
    return (git_dir / "refs" / "remotes" / remote / branch).is_file() or (git_dir / "packed-refs").is_file()


def _bytes_contain_secret(raw: bytes) -> bool:
    return any(m in raw for m in _SECRET_MARKERS_BYTES) or bool(_SECRET_TOKEN_RE_BYTES.search(raw))


def _text_contains_secret(text: str) -> bool:
    return any(m in text for m in _SECRET_MARKERS_STR) or bool(_SECRET_TOKEN_RE_STR.search(text))


def _file_contains_secret_marker(fp: Path) -> bool:
    tail = b""
    with fp.open("rb") as fh:
        while chunk := fh.read(65536):
            buf = tail + chunk
            if _bytes_contain_secret(buf):
                return True
            tail = buf[-256:]
    return False


def _is_hub_patch_line_secret(patch_text: str) -> bool:
    skip_file = False
    for line in patch_text.splitlines():
        if line.startswith("+++ "):
            cur_f = line[4:].strip()
            cur_f = cur_f[2:] if cur_f.startswith("b/") else cur_f
            skip_file = cur_f.startswith("tests/") or cur_f == ".gitignore" or cur_f.endswith(_HUB_PATCH_EXEMPT_SUFFIXES)
        elif not skip_file and line.startswith("+") and not line.startswith("+++"):
            if _text_contains_secret(line[1:]):
                return True
    return False


def _scan_git_log_patches(
    repo_root: Path, git_env: Dict[str, str], exec_fn: Any, flags: int, range_args: Sequence[str], *, hub_filter: bool, block_code: str,
) -> Tuple[int, Optional[str]]:
    rc_p, to_p, p_out, _ = exec_fn(["git", "log", "-p", *range_args], str(repo_root), git_env, flags, 30.0)
    if to_p or rc_p != 0:
        return rc_p, block_code
    if _is_hub_patch_line_secret(p_out) if hub_filter else _text_contains_secret(p_out):
        return rc_p, block_code
    return rc_p, None


def _scan_git_log_combined_fast(
    repo_root: Path, git_env: Dict[str, str], exec_fn: Any, flags: int,
    range_args: Sequence[str], *, hub_filter: bool, block_code: str,
) -> Tuple[int, Optional[str]]:
    cmd = ["git", "-c", "core.quotepath=false", "log", "--raw", "--no-renames", "-p", *range_args]
    rc_p, to_p, p_out, _ = exec_fn(cmd, str(repo_root), git_env, flags, 30.0)
    if to_p:
        return rc_p, block_code
    if rc_p != 0 or not p_out:
        return rc_p, None
    if any(_is_forbidden_secret_rel(m.group(1).strip().strip('"')) for m in _GIT_RAW_PATH_RE.finditer(p_out)):
        return rc_p, block_code
    if _is_hub_patch_line_secret(p_out) if hub_filter else _text_contains_secret(p_out):
        return rc_p, block_code
    return rc_p, None


def _scan_git_log_range(
    repo_root: Path, git_env: Dict[str, str], exec_fn: Any, flags: int,
    range_args: Sequence[str], *, hub_filter: bool = False,
) -> Tuple[int, Optional[str]]:
    block_code = "GIT_PUSH_HUB_SECRET_BLOCKED" if hub_filter else "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
    if exec_fn is exec_in_win32_job:
        return _scan_git_log_combined_fast(repo_root, git_env, exec_fn, flags, range_args, hub_filter=hub_filter, block_code=block_code)
    rc_u, to_u, u_names, _ = exec_fn(["git", "log", "-z", "--name-only", "--pretty=format:", *range_args], str(repo_root), git_env, flags, 30.0)
    if to_u:
        return rc_u, block_code
    if rc_u != 0:
        return rc_u, None
    if any(_is_forbidden_secret_rel(ln) for ln in _split_git_paths(u_names)):
        return rc_u, block_code
    return _scan_git_log_patches(repo_root, git_env, exec_fn, flags, range_args, hub_filter=hub_filter, block_code=block_code)


def _scan_git_range_fail_closed(repo_root: Path, git_env: Dict[str, str], exec_fn: Any, flags: int, range_args: List[str], *, hub_filter: bool, block_code: str) -> Optional[str]:
    rc_r, err_r = _scan_git_log_range(repo_root, git_env, exec_fn, flags, range_args, hub_filter=hub_filter)
    return (err_r or block_code) if (err_r or rc_r != 0) else None


def _scan_primary_unpushed_range(
    repo_root: Path, git_env: Dict[str, str], exec_fn: Any, flags: int, remote: str, branch: str, hub_filter: bool,
) -> Tuple[int, Optional[str]]:
    if exec_fn is exec_in_win32_job and branch != "HEAD" and not _has_remote_tracking_ref(repo_root, remote, branch):
        return 1, None
    primary = [f"{remote}/{branch}..{branch}"] if branch and branch != "HEAD" else ["@{u}..HEAD"]
    return _scan_git_log_range(repo_root, git_env, exec_fn, flags, primary, hub_filter=hub_filter)


def _scan_unpushed_commits(
    repo_root: Path, git_env: Dict[str, str], exec_fn: Any, flags: int, *,
    remote: str = "origin", branch: str = "HEAD", push_tags: bool = False, hub_filter: bool = False,
) -> Optional[str]:
    block_code = "GIT_PUSH_HUB_SECRET_BLOCKED" if hub_filter else "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
    rc_1, err_1 = _scan_primary_unpushed_range(repo_root, git_env, exec_fn, flags, remote, branch, hub_filter)
    if err_1:
        return err_1
    if rc_1 != 0:
        fb_ref = branch if (branch and branch != "HEAD") else "HEAD"
        if fb_err := _scan_git_range_fail_closed(repo_root, git_env, exec_fn, flags, [fb_ref, "--not", "--remotes"], hub_filter=hub_filter, block_code=block_code):
            return fb_err
    if push_tags:
        return _scan_git_range_fail_closed(repo_root, git_env, exec_fn, flags, ["--tags", "--not", "--remotes"], hub_filter=hub_filter, block_code=block_code)
    return None


def _tracked_file_has_secret(repo_root: Path, rel: str) -> bool:
    if _is_forbidden_secret_rel(rel):
        return True
    fp = repo_root / rel
    if not fp.is_file() or is_reparse_entry(fp):
        return False
    try:
        return _file_contains_secret_marker(fp)
    except OSError:
        return True


def _scan_external_tracked_and_diffs(
    repo_root: Path, git_env: Dict[str, str], exec_fn: Any, flags: int, *,
    remote: str = "origin", branch: str = "HEAD", push_tags: bool = False,
) -> Optional[str]:
    rc_ls, to_ls, ls_out, _ = exec_fn(["git", "ls-files", "-z"], str(repo_root), git_env, flags, 30.0)
    if to_ls or rc_ls != 0:
        return "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
    if any(_tracked_file_has_secret(repo_root, rel) for rel in _split_git_paths(ls_out)):
        return "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
    for diff_cmd in (["git", "diff"], ["git", "diff", "--cached"]):
        rc_d, to_d, d_out, _ = exec_fn(diff_cmd, str(repo_root), git_env, flags, 30.0)
        if to_d or (rc_d == 0 and _text_contains_secret(d_out)):
            return "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
    return _scan_unpushed_commits(repo_root, git_env, exec_fn, flags, remote=remote, branch=branch, push_tags=push_tags, hub_filter=False)


def _verify_hub_hygiene_concurrent(
    repo_root: Path, git_env: Dict[str, str], exec_fn: Any, flags: int, remote: str, branch: str, push_tags: bool,
) -> Optional[str]:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_ls = pool.submit(exec_fn, ["git", "ls-files", "-z"], str(repo_root), git_env, flags, 30.0)
        f_unp = pool.submit(_scan_unpushed_commits, repo_root, git_env, exec_fn, flags, remote=remote, branch=branch, push_tags=push_tags, hub_filter=True)
        rc_ls, to_ls, ls_out, _ls_err = f_ls.result()
        if to_ls or rc_ls != 0 or any(_is_forbidden_secret_rel(rel) for rel in _split_git_paths(ls_out)):
            return "GIT_PUSH_HUB_SECRET_BLOCKED"
        return f_unp.result()


def _verify_hub_secret_hygiene(
    repo_root: Path, git_env: Dict[str, str], exec_fn: Any, flags: int, *,
    remote: str = "origin", branch: str = "HEAD", push_tags: bool = False,
) -> Optional[str]:
    """Scansiona file tracciati e commit non ancora pushati su HUB_SOVEREIGN."""
    if exec_fn is exec_in_win32_job and (repo_root / ".git").exists():
        return _verify_hub_hygiene_concurrent(repo_root, git_env, exec_fn, flags, remote, branch, push_tags)
    rc_ls, to_ls, ls_out, ls_err = exec_fn(["git", "ls-files", "-z"], str(repo_root), git_env, flags, 30.0)
    if to_ls:
        return "GIT_PUSH_HUB_SECRET_BLOCKED"
    if rc_ls != 0:
        if "not a git repository" in (ls_err or "").lower() and not (repo_root / ".git").exists():
            return None
        return "GIT_PUSH_HUB_SECRET_BLOCKED"
    if any(_is_forbidden_secret_rel(rel) for rel in _split_git_paths(ls_out)):
        return "GIT_PUSH_HUB_SECRET_BLOCKED"
    return _scan_unpushed_commits(repo_root, git_env, exec_fn, flags, remote=remote, branch=branch, push_tags=push_tags, hub_filter=True)


def _check_ext_lock_drift(repo_root: Path, verify_locks_fn: Any) -> Optional[str]:
    lk_path, target_sub = repo_root / "nk_tracking" / "oracle_lock.json", repo_root / "tests"
    if not lk_path.is_file():
        return None
    if is_reparse_entry(lk_path.parent) or is_reparse_entry(lk_path) or is_reparse_entry(target_sub):
        return "GIT_PUSH_LOCK_DRIFT_DENIED"
    ver_fn = verify_locks_fn or _pkg_attr("verify_oracle_lock_manifest", verify_oracle_lock_manifest)
    return None if ver_fn(lk_path, target_sub, require_hmac=False).get("passed") else "GIT_PUSH_LOCK_DRIFT_DENIED"


def _verify_ext_hygiene_concurrent(
    repo_root: Path, env: Dict[str, str], exec_fn: Any, flags: int, verify_locks_fn: Any, remote: str, branch: str, push_tags: bool,
) -> Optional[str]:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_st = pool.submit(exec_fn, ["git", "status", "--porcelain"], str(repo_root), env, flags, 30.0)
        f_ls = pool.submit(exec_fn, ["git", "ls-files", "-z"], str(repo_root), env, flags, 30.0)
        f_unp = pool.submit(_scan_unpushed_commits, repo_root, env, exec_fn, flags, remote=remote, branch=branch, push_tags=push_tags, hub_filter=False)
        rc_st, to_st, st_out, _ = f_st.result()
        if to_st or rc_st != 0 or bool(st_out.strip()):
            return "GIT_PUSH_EXTERNAL_DIRTY_TREE"
        rc_ls, to_ls, ls_out, _ = f_ls.result()
        if to_ls or rc_ls != 0 or any(_tracked_file_has_secret(repo_root, rel) for rel in _split_git_paths(ls_out)):
            return "GIT_PUSH_EXTERNAL_SECRET_BLOCKED"
        if unp_err := f_unp.result():
            return unp_err
    return _check_ext_lock_drift(repo_root, verify_locks_fn)


def _verify_external_push_hygiene(
    repo_root: Path, git_env: Optional[Dict[str, str]] = None, *, run_sub_fn: Any = None, verify_locks_fn: Any = None,
    remote: str = "origin", branch: str = "HEAD", push_tags: bool = False,
) -> Optional[str]:
    """Verifica tree pulito, assenza segreti e oracle_lock opzionale per repo EXTERNAL_APP."""
    env = git_env if git_env is not None else _build_git_env()
    exec_fn = run_sub_fn or _pkg_attr("exec_in_win32_job", exec_in_win32_job)
    flags = _WIN32_NO_WINDOW if sys.platform == "win32" else 0
    if run_sub_fn is None and exec_fn is exec_in_win32_job:
        return _verify_ext_hygiene_concurrent(repo_root, env, exec_fn, flags, verify_locks_fn, remote, branch, push_tags)
    rc_st, to_st, st_out, _ = exec_fn(["git", "status", "--porcelain"], str(repo_root), env, flags, 30.0)
    if to_st or rc_st != 0 or bool(st_out.strip()):
        return "GIT_PUSH_EXTERNAL_DIRTY_TREE"
    if sec_err := _scan_external_tracked_and_diffs(repo_root, env, exec_fn, flags, remote=remote, branch=branch, push_tags=push_tags):
        return sec_err
    return _check_ext_lock_drift(repo_root, verify_locks_fn)


def _resolve_push_ledger_path(repo_h12: str, *, repo_root: Optional[Union[str, Path]] = None) -> Path:
    from _internal.nk_common.governance_seal import resolve_temp_only_env_override

    env_p = resolve_temp_only_env_override("NK_GIT_PUSH_LEDGER_PATH", repo_root=repo_root)
    cand = env_p if env_p is not None else (resolve_local_appdata_dir() / "nk_hub" / "push_ledger" / f"{repo_h12}.json")
    for p in (cand.parent.parent, cand.parent, cand):
        if p.is_symlink() or is_reparse_entry(p):
            raise OSError(f"Reparse point vietato su push_ledger: {p}")
    return cand.resolve()


def _compute_push_ledger_hmac(body: Mapping[str, Any], key_bytes: bytes) -> str:
    return hmac.new(key_bytes, _PUSH_LEDGER_DOMAIN + canonical_json_bytes({k: v for k, v in body.items() if k != "hmac_sha256"}), hashlib.sha256).hexdigest()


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
    if not isinstance(pushes := data.get("pushes"), list):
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


def _write_push_ledger_unlocked(repo_h12: str, ledger_path: Path, key_bytes: bytes, pushes: List[Dict[str, Any]], entry: Dict[str, Any]) -> None:
    cutoff = time.time() - 86400.0
    body: Dict[str, Any] = {"version": "v1", "repo_hash12": repo_h12, "pushes": [p for p in pushes if isinstance(p.get("ts"), (int, float)) and float(p["ts"]) >= cutoff] + [entry]}
    body["hmac_sha256"] = _compute_push_ledger_hmac(body, key_bytes)
    ok, err = atomic_write_json(ledger_path, body, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura push_ledger fallita: {err}")


def _reserve_push_ledger_slot(repo_h12: str, ledger_path: Path, key_bytes: bytes, entry: Dict[str, Any]) -> Optional[str]:
    with FailClosedNamedMutex(f"Local\\NK_PushLedger_{repo_h12}", wait_ms=5000):
        pushes = _load_push_ledger_unlocked(ledger_path, repo_h12, key_bytes)
        if _is_breaker_tripped(pushes, time.time()):
            return "GIT_PUSH_CIRCUIT_BREAKER_TRIPPED"
        _write_push_ledger_unlocked(repo_h12, ledger_path, key_bytes, pushes, entry)
    return None


def _build_git_push_flags(args: Mapping[str, Any], force: bool) -> List[str]:
    flags = [fl for k, fl in (("dry_run", "--dry-run"), ("set_upstream", "--set-upstream")) if _parse_bool_flag(args, k)]
    if force:
        flags.append("--force-with-lease")
    if _parse_bool_flag(args, "push_tags"):
        flags.append("--tags")
    return flags


def _acquire_push_slot_or_check(dry_run: bool, repo_h12: str, ledger_path: Path, key_bytes: bytes, cid: str, remote: str, branch: str, force: bool) -> Optional[str]:
    if dry_run:
        return _check_push_circuit_breaker(repo_h12, ledger_path, key_bytes)
    return _reserve_push_ledger_slot(repo_h12, ledger_path, key_bytes, {"ts": time.time(), "conv_id": cid, "remote": remote, "branch": branch, "force": force, "pre_registered": True})


def _verify_locked_push_preconditions(
    role: str, repo_root: Path, git_env: Dict[str, str], exec_fn: Any, flags: int,
    *, run_sub_fn: Any, verify_locks_fn: Any, remote: str, branch: str, push_tags: bool,
) -> Optional[str]:
    if role == "EXTERNAL_APP":
        return _verify_external_push_hygiene(repo_root, git_env, run_sub_fn=run_sub_fn, verify_locks_fn=verify_locks_fn, remote=remote, branch=branch, push_tags=push_tags)
    return _verify_push_locks(repo_root, verify_locks_fn=verify_locks_fn) or _verify_hub_secret_hygiene(repo_root, git_env, exec_fn, flags, remote=remote, branch=branch, push_tags=push_tags)


def _run_locked_git_push(
    args: Mapping[str, Any], repo_root: Path, cid: str, remote: str, branch: str, force: bool, git_env: Dict[str, str],
    *, run_sub_fn: Any = None, verify_locks_fn: Any = None,
) -> Dict[str, Any]:
    push_tags = _parse_bool_flag(args, "push_tags")
    if force and push_tags:
        return _deny_push(repo_root, cid, "GIT_PUSH_FORCE_WITH_TAGS_DENIED", details={"branch": branch})
    dry_run, repo_h12 = _parse_bool_flag(args, "dry_run"), repo_path_hash12(repo_root.resolve())
    role = classify_repo_role(repo_root)
    if role == "ONLINE_READONLY":
        return _deny_push(repo_root, cid, "GIT_PUSH_ONLINE_READONLY_DENIED")
    exec_fn = run_sub_fn or _pkg_attr("exec_in_win32_job", exec_in_win32_job)
    flags = _WIN32_NO_WINDOW if sys.platform == "win32" else 0
    with Win32NamedMutex(get_repo_batch_mutex_name(repo_root), timeout_ms=15000, is_path=False):
        if pre_err := _verify_locked_push_preconditions(role, repo_root, git_env, exec_fn, flags, run_sub_fn=run_sub_fn, verify_locks_fn=verify_locks_fn, remote=remote, branch=branch, push_tags=push_tags):
            return _deny_push(repo_root, cid, pre_err)
        key_fn = _pkg_attr("ensure_session_grant_hmac_key", ensure_session_grant_hmac_key)
        try:
            key_p = key_fn(repo_root=repo_root)
        except TypeError:
            key_p = key_fn()
        ledger_path, key_bytes = _resolve_push_ledger_path(repo_h12, repo_root=repo_root), _read_report_key_bytes(key_p)
        if cb_err := _acquire_push_slot_or_check(dry_run, repo_h12, ledger_path, key_bytes, cid, remote, branch, force):
            return _deny_push(repo_root, cid, cb_err)
        cmd = ["git", "push", *_build_git_push_flags(args, force), "--", remote, branch]
        rc, timed_out, out_txt, err_txt = exec_fn(cmd, str(repo_root), git_env, flags, 120.0)
        ok = rc == 0 and not timed_out
    det = {"remote": remote, "branch": branch, "dry_run": dry_run, "force": force, "stdout": out_txt[:4000], "stderr": err_txt[:4000], "timed_out": timed_out}
    reason = "ok" if ok else ("git_push_timeout" if timed_out else (err_txt.strip()[:240] or f"git_push_failed:{rc}"))
    mk_rcpt = _pkg_attr("build_signed_mcp_receipt", build_signed_mcp_receipt)
    return mk_rcpt(repo_root, tool_name="nk_git_push", status=("OK" if ok else "ERROR"), conv_id=cid, tier="TIER_B", exit_code=(124 if timed_out else rc), reason=reason, details=det)


def execute_nk_git_push(
    args: Mapping[str, Any], repo_root: Path, cid: str,
    *, env: Optional[Mapping[str, str]] = None, run_sub_fn: Any = None, verify_locks_fn: Any = None,
) -> Dict[str, Any]:
    """Valida grant, branch, lock/hygiene, circuit breaker ed esegue git push confinato sotto mutex."""
    if auth_den := _validate_push_auth(repo_root, cid, env=env):
        return auth_den
    for k in _PUSH_BOOL_FLAGS:
        try:
            _parse_bool_flag(args, k)
        except ValueError:
            return _deny_push(repo_root, cid, "GIT_PUSH_INVALID_FLAG", details={"flag": k})
    git_env = _build_git_env(env=env)
    remote, branch, rb_err = _validate_remote_and_branch(args, repo_root, git_env, run_sub_fn=run_sub_fn)
    if rb_err or not remote or not branch:
        return _deny_push(repo_root, cid, rb_err or "GIT_PUSH_INVALID_OR_DETACHED_BRANCH")
    force = _parse_bool_flag(args, "force")
    if force and _parse_bool_flag(args, "push_tags"):
        return _deny_push(repo_root, cid, "GIT_PUSH_FORCE_WITH_TAGS_DENIED", details={"branch": branch})
    if force and _is_force_protected_branch(branch):
        return _deny_push(repo_root, cid, "GIT_PUSH_FORCE_PROTECTED_BRANCH_DENIED", details={"branch": branch})
    try:
        return _run_locked_git_push(args, repo_root, cid, remote, branch, force, git_env, run_sub_fn=run_sub_fn, verify_locks_fn=verify_locks_fn)
    except (OSError, ValueError, TimeoutError) as exc:
        mk_rcpt = _pkg_attr("build_signed_mcp_receipt", build_signed_mcp_receipt)
        return mk_rcpt(repo_root, tool_name="nk_git_push", status="ERROR", conv_id=cid, tier="TIER_B", exit_code=1, reason=f"git_push_error:{exc}")
