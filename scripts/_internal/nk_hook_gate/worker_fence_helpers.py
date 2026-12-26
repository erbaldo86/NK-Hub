# -*- coding: utf-8 -*-
"""Low-level EX-06 key, path, reparse, glob, RO-cmd, and HMAC helpers for worker-fence/v1."""

from __future__ import annotations

import errno
import hashlib
import hmac
import json
import math
import os
import re
import shlex
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from _internal.nk_common.command_ledger import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.io import canonical_json_bytes, is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_common.oracle_lock import resolve_queue_hmac_key_path
from _internal.nk_common.paths import (
    get_hooks_temp_dir_common,
    is_nk_proget_online_path,
    iter_hooks_temp_dir_candidates,
)
from _internal.nk_hook_gate.worker_fence_ro_allowlist import (
    _BAD_GIT_PREFIXES as _BAD_GIT_PREFIXES,  # noqa: F401
    _BAD_PYTEST_EXACT as _BAD_PYTEST_EXACT,  # noqa: F401
    _RO_GIT_SUBCMDS as _RO_GIT_SUBCMDS,  # noqa: F401
    _RO_SIMPLE_VERBS as _RO_SIMPLE_VERBS,  # noqa: F401
    _SHELL_META_CHARS as _SHELL_META_CHARS,  # noqa: F401
    has_bad_pytest_flag_impl,
    is_cmd_safe_ro_impl,
)
from _internal.nk_hook_gate.worker_fence_ro_primitives import (
    SHELL_META_CHARS as SHELL_META_CHARS,  # noqa: F401
    has_raw_prefix_reparse,
)

SCHEMA = "worker-fence/v1"
HMAC_DOMAIN = b"worker-fence-v1:"
MAX_TTL_SEC = 7200.0
_MAX_PID_VAL = 0x7FFFFFFF
_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_STILL_ACTIVE = 259
_WIN_ERROR_INVALID_PARAMETER = 87
_WIN_KERNEL32: Any = None
WORKER_ENV_MARKERS = (
    "WORKER_FENCE_CONTEXT",
    "NK_IS_SUBAGENT",
    "ANTIGRAVITY_IS_SUBAGENT",
    "NK_NIGHT_WORKER_ROLE",
)
FORBIDDEN_CMD_TOKENS = (
    "nk_worker_fence",
    "worker_fence_state",
    "worker_fence_helpers",
    "fence-revoke",
    "fence-issue",
    "win32_2pc_engine",
)
PROTECTED_PATTERNS = (
    "conftest.py",
    "tests/conftest.py",
    "nk_tracking/governance_lock.json",
    "nk_tracking/oracle_lock.json",
    "nk_tracking/oracle_lock_holdout.json",
    "nk_tracking/tensor_rsi_lock.json",
    "tests/holdout/**",
    "nk_tracking/commit_train/**",
    ".agents/plugins/nk-gate/**",
)
_PROTECTED_BASES = (
    "conftest.py",
    "governance_lock.json",
    "oracle_lock.json",
    "oracle_lock_holdout.json",
    "tensor_rsi_lock.json",
    "hooks.json",
    "holdout",
    "commit_train",
)
_PY_INLINE_C_RE = re.compile(
    r"\b(?:python(?:\d+(?:\.\d+)*)?|py)(?:\.exe)?\b[^\n;|&]*\s-[A-Za-z]*c\b", re.IGNORECASE
)
_NON_PY_INLINE_RE = re.compile(
    r"\b(?:node(?:\.exe)?\b[^\n;|&]*\s-(?:e|p|-eval|-print)\b|(?:powershell|pwsh)(?:\.exe)?\b[^\n;|&]*\s-(?:c|co|com|comm|comma|comman|command|ec|en|enc|enco|encodedcommand)\b|(?:bash|sh|zsh|perl|ruby|php|deno|bun)(?:\.exe)?\b[^\n;|&]*\s-(?:c|e|r|-eval)\b)",
    re.IGNORECASE,
)
_PY_MUTATE_TOKENS = (
    "open(",
    ".write(",
    "write_text(",
    "write_bytes(",
    "unlink(",
    "remove(",
    "rmdir(",
    "rmtree(",
    "replace(",
    "rename(",
    "copy(",
    "copy2(",
    "copytree(",
    "move(",
    "os.system(",
    "subprocess.",
)
_REDIR_TARGET_RE = re.compile(r">+\s*[\"']?([^\s\"';|&]+)")
_LANE_PATH_TOK_RE = re.compile(
    r"[\"']?((?:[A-Za-z]:[/\\])?[^\s\"';|&]*\.staging[/\\]lanes[/\\][^\s\"';|&]+)[\"']?",
    re.IGNORECASE,
)
_MUTATE_SHELL_RE = re.compile(
    r"\b(?:set-content|add-content|out-file|copy-item|move-item|remove-item|new-item|ri|ac|sc|ni|cp|mv|rm|del|erase|mkdir|touch)\b|[>]",
    re.IGNORECASE,
)
_REL_TRAV_RE = re.compile(r"(?:^|[\s\"'=:,;])(\.\.(?:[/\\][^\s\"';|&<>]*)?)")
_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_FENCE_ID_RE = re.compile(r"^wf_[0-9a-f]{12}_[0-9a-f]{12}$")
_FENCE_FILE_RE = re.compile(r"^wf_[0-9a-f]{12}_[0-9a-f]{12}\.json$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:$")
_MUT_PATH_FLAGS = frozenset(("-path", "-literalpath", "-destination", "-dest", "-lp", "-filepath"))
_MUT_COLON_PREFIXES = ("-path:", "-literalpath:", "-destination:", "-dest:", "-lp:", "-filepath:")
_MUT_EQ_PREFIXES = ("-path=", "-literalpath=", "-destination=", "-dest=", "-lp=", "-filepath=")
_MUT_VALUE_PREV_FLAGS = frozenset(("-value", "-content", "-encoding", "-itemtype", "-type"))
HOOKS_MUTEX_PREFIX = r"Local\NK_WorkerFence_"


def is_reparse_or_junc(path: Path) -> bool:
    is_j = getattr(os.path, "isjunction", None)
    try:
        return is_reparse_entry(path) or bool(callable(is_j) and is_j(str(path)))
    except OSError:
        return True


def has_reparse_chain(path: Path, stop_at: Optional[Path] = None) -> bool:
    if has_raw_prefix_reparse(path):
        return True
    cur = Path(os.path.abspath(str(path)))
    stop_res = os.path.normcase(os.path.abspath(str(stop_at))) if stop_at is not None else None
    while True:
        if is_reparse_or_junc(cur):
            return True
        if (
            stop_res is not None and os.path.normcase(os.path.abspath(str(cur))) == stop_res
        ) or cur.parent == cur:
            return False
        cur = cur.parent


def is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve(strict=False).relative_to(parent.resolve(strict=False))
        return True
    except ValueError:
        return False


def strip_dot_slash(raw: str) -> str:
    val = str(raw or "").replace("\\", "/")
    while val.startswith("./"):
        val = val[2:]
    return val


def has_unsafe_win_segment(raw_target: str) -> bool:
    """Reject NTFS ADS (':' after drive prefix) and trailing-dot/space path segments."""
    norm = str(raw_target or "").replace("\\", "/")
    for idx, seg in enumerate(norm.split("/")):
        if not seg or seg in (".", ".."):
            continue
        if ":" in seg and not (idx == 0 and _DRIVE_RE.fullmatch(seg)):
            return True
        if seg.endswith((".", " ")):
            return True
    return False


def _seg_glob_to_re(pat: str) -> re.Pattern[str]:
    parts = [p for p in strip_dot_slash(pat).lower().split("/") if p]
    rx_parts: List[str] = []
    for idx, p in enumerate(parts):
        if p == "**":
            rx_parts.append(r"(?:.+/)?" if idx < len(parts) - 1 else r".*")
        else:
            esc = re.escape(p).replace(r"\*", r"[^/]*").replace(r"\?", r"[^/]")
            rx_parts.append(esc + ("/" if idx < len(parts) - 1 else ""))
    return re.compile("^" + "".join(rx_parts) + "$")


def matches_any(rel_posix: str, patterns: Sequence[str]) -> bool:
    low = strip_dot_slash(rel_posix).lower()
    base = low.rsplit("/", 1)[-1]
    for pat in patterns:
        p = strip_dot_slash(pat).lower()
        if not p:
            continue
        if p in ("*", "**"):
            return True
        if p.endswith("/**") and low.startswith(p[:-2]):
            return True
        if _seg_glob_to_re(p).fullmatch(low):
            return True
        if "/" not in p and _seg_glob_to_re(p).fullmatch(base):
            return True
    return False


def matches_protected(rel_posix: str) -> bool:
    clean = strip_dot_slash(rel_posix).lower()
    return clean.rsplit("/", 1)[-1] == "conftest.py" or matches_any(clean, PROTECTED_PATTERNS)


def _has_bad_pytest_flag(low_args: Sequence[str], root: Optional[Path] = None) -> bool:
    return has_bad_pytest_flag_impl(low_args, root=root)


def is_cmd_safe_ro(cmd: str, root: Optional[Path] = None) -> bool:
    """Fail-closed allowlist of single pure read-only commands for readonly fences."""
    return is_cmd_safe_ro_impl(cmd, root=root)


def cmd_mutates_protected(cmd: str) -> bool:
    raw = str(cmd or "")
    if is_cmd_safe_ro(raw):
        return False
    low = raw.lower()
    if _MUTATE_SHELL_RE.search(raw) and any(base in low for base in _PROTECTED_BASES):
        return True
    if _PY_INLINE_C_RE.search(raw) and (
        any(base in low for base in _PROTECTED_BASES)
        or any(tok in low for tok in _PY_MUTATE_TOKENS)
    ):
        return True
    return False


def _extract_mut_arg_target(args: List[str], idx: int) -> Optional[str]:
    tok = args[idx]
    tl = tok.lower()
    if tl in _MUT_PATH_FLAGS:
        return args[idx + 1] if idx + 1 < len(args) else None
    if tl.startswith(_MUT_COLON_PREFIXES):
        return tok.split(":", 1)[1].strip("\"'")
    if tl.startswith(_MUT_EQ_PREFIXES):
        return tok.split("=", 1)[1].strip("\"'")
    if tok.startswith("-") or tok in ("|", "&", ";") or tok.isdigit():
        return None
    if idx > 0 and args[idx - 1].lower() in _MUT_VALUE_PREV_FLAGS:
        return None
    return tok


def _extract_mut_cmd_targets(raw: str) -> List[str]:
    targets = list(_REDIR_TARGET_RE.findall(raw))
    try:
        toks = shlex.split(raw, posix=False)
    except ValueError:
        return []
    args = [t.strip("\"'") for t in toks[1:]]
    for idx in range(len(args)):
        if (cand := _extract_mut_arg_target(args, idx)) is not None:
            targets.append(cand)
    return list(dict.fromkeys(targets or list(_LANE_PATH_TOK_RE.findall(raw))))


def extract_rel_cmd_paths(cmd_deobf: str, proj_res: Path) -> List[Path]:
    return [
        (proj_res / m.strip("\"'")).resolve(strict=False)
        for m in _REL_TRAV_RE.findall(cmd_deobf or "")
    ]


def _check_mut_cmd_targets_violation(root: Path, doc: Mapping[str, Any], raw: str) -> Optional[str]:
    targets = _extract_mut_cmd_targets(raw)
    if not targets:
        return "FENCE_WRITE_OUTSIDE_LANE"
    for tgt in targets:
        res, rc = check_single_write(root, doc, tgt)
        if rc != 0:
            return str(res.get("error_code") or "FENCE_SCOPE_DENIED")
    return None


def cmd_lane_write_violation(root: Path, doc: Mapping[str, Any], cmd: str) -> Optional[str]:
    if is_cmd_safe_ro(cmd, root=root):
        return None
    if cmd_mutates_protected(cmd):
        return "FENCE_PROTECTED_FILE"
    raw = str(cmd or "")
    if _PY_INLINE_C_RE.search(raw):
        return "FENCE_WRITE_OUTSIDE_LANE"
    if _NON_PY_INLINE_RE.search(raw):
        return "FENCE_CMD_FORBIDDEN"
    if not _MUTATE_SHELL_RE.search(raw):
        return None
    return _check_mut_cmd_targets_violation(root, doc, raw)


def _get_win_kernel32() -> Any:
    global _WIN_KERNEL32
    if _WIN_KERNEL32 is not None:
        return _WIN_KERNEL32
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    k32.GetExitCodeProcess.restype = ctypes.c_bool
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_bool
    _WIN_KERNEL32 = k32
    return k32


def _is_pid_alive_win32(pid: int) -> bool:
    import ctypes

    k32 = _get_win_kernel32()
    invalid_h = ctypes.c_void_p(-1).value
    handle = k32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle or handle == invalid_h:
        return ctypes.get_last_error() != _WIN_ERROR_INVALID_PARAMETER
    try:
        exit_code = ctypes.c_ulong(0)
        if not k32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return True
        return exit_code.value == _WIN_STILL_ACTIVE
    finally:
        k32.CloseHandle(handle)


def _is_pid_alive_posix(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno != errno.ESRCH


def is_valid_owner_pid(val: Any) -> bool:
    """Return True iff val is a strictly positive 32-bit integer PID (excluding bool)."""
    return not isinstance(val, bool) and isinstance(val, int) and 0 < val <= _MAX_PID_VAL


def is_pid_alive(pid: Any) -> bool:
    """Return True if pid is alive or indeterminate (fail-safe: never mark live PID dead)."""
    if not is_valid_owner_pid(pid):
        return False
    try:
        return _is_pid_alive_win32(int(pid)) if os.name == "nt" else _is_pid_alive_posix(int(pid))
    except OSError:
        return True


def parse_owner_pid(raw_pid: Any, *, default_pid: Optional[int] = None) -> Optional[int]:
    """Validate optional owner_pid; return fallback PID when omitted/None, or None if invalid."""
    if raw_pid is None:
        eff = os.getpid() if default_pid is None else default_pid
        return int(eff) if is_valid_owner_pid(eff) else None
    return int(raw_pid) if is_valid_owner_pid(raw_pid) else None


def resolve_cli_owner_pid(explicit_pid: Any = None) -> int:
    """Resolve CLI owner_pid: explicit -> live parent PID -> current process PID."""
    if explicit_pid is not None:
        return int(explicit_pid)
    ppid = os.getppid()
    if is_valid_owner_pid(ppid) and is_pid_alive(ppid):
        return int(ppid)
    return int(os.getpid())


def _is_valid_lane_slug(lane_id: str) -> bool:
    return bool(_SLUG_RE.match(lane_id)) and lane_id not in (".", "..") and ".." not in lane_id


def _can_prune_fence_path(fp: Path, doc: Mapping[str, Any], hdir: Path) -> Optional[str]:
    owner_pid = doc.get("owner_pid")
    if not is_valid_owner_pid(owner_pid) or is_pid_alive(owner_pid):
        return None
    repo_h, fence_id = str(doc.get("repo_h12") or ""), str(doc.get("fence_id") or "")
    if not repo_h or fence_id != fp.stem or not _FENCE_FILE_RE.fullmatch(fp.name):
        return None
    if is_reparse_or_junc(hdir) or is_reparse_or_junc(fp) or has_reparse_chain(fp, hdir):
        return None
    return repo_h if is_within(fp, hdir) else None


def prune_dead_owner_fence(fp: Path, doc: Mapping[str, Any], hdir: Path) -> bool:
    """Deterministically unlink a verified fence with dead owner_pid; keep missing/live/reparse."""
    repo_h = _can_prune_fence_path(fp, doc, hdir)
    if repo_h is None:
        return False
    try:
        with FailClosedNamedMutex(f"{HOOKS_MUTEX_PREFIX}{repo_h}", wait_ms=5000):
            if not os.path.lexists(fp):
                return True
            if is_reparse_or_junc(hdir) or is_reparse_or_junc(fp) or has_reparse_chain(fp, hdir):
                return False
            fp.unlink(missing_ok=True)
            return not os.path.lexists(fp)
    except (OSError, TimeoutError):
        return False


def _collect_mut_targets_in_root(
    seg: str, cur_dir: Path, eff_root: Path, seg_paths: Sequence[Path]
) -> Tuple[List[str], bool]:
    in_root: List[str] = []
    for raw_t in _extract_mut_cmd_targets(seg):
        if has_unsafe_win_segment(raw_t):
            return [], True
        tp = Path(raw_t) if Path(raw_t).is_absolute() else (cur_dir / raw_t)
        if is_within(tp, eff_root):
            in_root.append(str(tp))
    for sp in seg_paths:
        if is_within(sp, eff_root):
            in_root.append(str(sp))
    return list(dict.fromkeys(in_root)), False


def cmd_sibling_lane_write_violation(
    eff_root: Path, doc: Mapping[str, Any], seg: str, cur_dir: Path, seg_paths: Sequence[Path]
) -> Optional[str]:
    """Fail-closed validation of a non-RO shell segment touching a sibling lane_write fence."""
    raw = str(seg or "")
    if cmd_mutates_protected(raw):
        return "FENCE_PROTECTED_FILE"
    if _PY_INLINE_C_RE.search(raw):
        return "FENCE_WRITE_OUTSIDE_LANE"
    if _NON_PY_INLINE_RE.search(raw) or not _MUTATE_SHELL_RE.search(raw):
        return "FENCE_CMD_FORBIDDEN"
    targets_in_root, bad_seg = _collect_mut_targets_in_root(raw, cur_dir, eff_root, seg_paths)
    if bad_seg or not targets_in_root:
        return "FENCE_PATH_ESCAPE" if bad_seg else "FENCE_WRITE_OUTSIDE_LANE"
    for tgt in targets_in_root:
        res, rc = check_single_write(eff_root, doc, tgt)
        if rc != 0:
            return str(res.get("error_code") or "FENCE_SCOPE_DENIED")
    return None


def sign_fence(key: bytes, doc: Mapping[str, Any]) -> str:
    body = {k: v for k, v in doc.items() if k != "hmac_sha256"}
    return hmac.new(key, HMAC_DOMAIN + canonical_json_bytes(body), hashlib.sha256).hexdigest()


def resolve_hooks_dir(hooks_dir: Optional[Path]) -> Path:
    eff = Path(hooks_dir) if hooks_dir is not None else get_hooks_temp_dir_common()
    if has_reparse_chain(eff):
        raise OSError(f"Reparse point forbidden on hooks dir: {eff}")
    return eff


def iter_hooks_dirs(hooks_dir: Optional[Path]) -> List[Path]:
    return [Path(hooks_dir)] if hooks_dir is not None else list(iter_hooks_temp_dir_candidates())


def load_fence_key(
    root: Optional[Path],
    key_file: str = "",
    *,
    require_explicit: bool = False,
    allow_create: bool = False,
) -> bytes:
    clean_kf = str(key_file or "").strip()
    if require_explicit and not clean_kf:
        raise PermissionError("EXPLICIT_KEY_REQUIRED")
    kp = Path(clean_kf).expanduser() if clean_kf else resolve_queue_hmac_key_path(repo_root=root)
    if has_reparse_chain(kp):
        raise OSError("FENCE_KEY_REPARSE")
    if not clean_kf and not kp.exists() and allow_create:
        _create_report_key_exclusive(kp)
    raw = _read_report_key_bytes(kp.resolve() if clean_kf else kp, label="worker_fence")
    if len(raw) < 16:
        raise ValueError("FENCE_KEY_INVALID")
    return raw


def _fence_meta_valid(doc: Mapping[str, Any], fp: Path, root: Optional[Path]) -> bool:
    stem = fp.stem
    parts = stem.split("_")
    raw_pid = doc.get("owner_pid")
    if len(parts) != 3 or (raw_pid is not None and not is_valid_owner_pid(raw_pid)):
        return False
    repo_h = str(doc.get("repo_h12") or "")
    if str(doc.get("fence_id") or "") != stem or repo_h != parts[1]:
        return False
    if str(doc.get("mode") or "") not in ("lane_write", "readonly"):
        return False
    if not _is_valid_lane_slug(str(doc.get("lane_id") or "")):
        return False
    return root is None or repo_h == repo_path_hash12(Path(root).resolve())


def verify_fence_file(
    fp: Path,
    root: Optional[Path],
    key_file: str,
    req_exp_key: bool,
    *,
    key_root: Optional[Path] = None,
) -> Tuple[Dict[str, Any], str]:
    if is_reparse_or_junc(fp):
        return {}, "FENCE_HMAC_INVALID"
    try:
        doc = json.loads(fp.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
            return {}, "FENCE_HMAC_INVALID"
        key = load_fence_key(
            key_root if key_root is not None else root, key_file, require_explicit=req_exp_key
        )
    except PermissionError:
        return {}, "FENCE_REVOKE_UNAUTHORIZED"
    except Exception:
        return {}, "FENCE_HMAC_INVALID"
    got = str(doc.get("hmac_sha256") or "")
    if not got or not hmac.compare_digest(sign_fence(key, doc), got):
        return {}, "FENCE_HMAC_INVALID"
    if not _fence_meta_valid(doc, fp, root):
        return {}, "FENCE_HMAC_INVALID"
    exp = doc.get("expires_at")
    if (
        isinstance(exp, bool)
        or not isinstance(exp, (int, float))
        or not math.isfinite(float(exp))
        or float(exp) <= time.time()
    ):
        return doc, "FENCE_EXPIRED"
    return doc, "OK"


def _load_dir_fences(
    hdir: Path,
    eff_hashes: Optional[Set[str]],
    verify_root: Optional[Path],
    key_cfg: Tuple[str, bool, Optional[Path]],
    out: List[Tuple[Path, Dict[str, Any], str]],
) -> bool:
    try:
        names = sorted(
            e.name
            for e in os.scandir(hdir)
            if e.name.lower().startswith("wf_") and e.name.lower().endswith(".json")
        )
    except OSError:
        return True
    key_file, req_exp, key_root = key_cfg
    bad = False
    for name in names:
        if not _FENCE_FILE_RE.fullmatch(name):
            bad = True
            continue
        if eff_hashes is not None and name.split("_")[1] not in eff_hashes:
            continue
        fp = hdir / name
        doc, st = verify_fence_file(fp, verify_root, key_file, req_exp, key_root=key_root)
        if st in ("OK", "FENCE_EXPIRED") and prune_dead_owner_fence(fp, doc, hdir):
            continue
        out.append((fp, doc, st))
    return bad


def load_active_fences(
    repo_root: Optional[Path] = None,
    *,
    hooks_dir: Optional[Path] = None,
    key_file: str = "",
    require_explicit_key: bool = False,
    want_hashes: Optional[Set[str]] = None,
    key_root: Optional[Path] = None,
) -> Tuple[List[Tuple[Path, Dict[str, Any], str]], bool]:
    """Load and verify wf_*.json fences (filtered by repo_h12 or want_hashes when provided)."""
    eff_hashes = (
        want_hashes
        if want_hashes is not None
        else ({repo_path_hash12(Path(repo_root).resolve())} if repo_root is not None else None)
    )
    verify_root = repo_root if (repo_root is not None and want_hashes is None) else None
    out: List[Tuple[Path, Dict[str, Any], str]] = []
    bad = False
    for hdir in iter_hooks_dirs(hooks_dir):
        if is_reparse_or_junc(hdir):
            return out, True
        if not hdir.is_dir():
            continue
        if _load_dir_fences(
            hdir, eff_hashes, verify_root, (key_file, require_explicit_key, key_root), out
        ):
            bad = True
    return out, bad


def _dropbox_is_safe(dropbox_dir: str, repo_root: Optional[Path]) -> bool:
    if is_nk_proget_online_path(dropbox_dir):
        return False
    db_path = Path(dropbox_dir)
    if has_reparse_chain(db_path):
        return False
    db_res = db_path.resolve(strict=False)
    if is_nk_proget_online_path(db_res):
        return False
    if repo_root is not None:
        rr_res = Path(repo_root).resolve(strict=False)
        if is_within(db_res, rr_res) or is_within(rr_res, db_res):
            return False
    return True


def _parse_valid_ttl(raw_ttl: Any) -> Optional[float]:
    if isinstance(raw_ttl, bool):
        return None
    try:
        ttl = float(raw_ttl if raw_ttl is not None else 600.0)
    except (TypeError, ValueError):
        return None
    return ttl if (math.isfinite(ttl) and 0 < ttl <= MAX_TTL_SEC) else None


def _req_str(req: Mapping[str, Any], key: str, default: str = "") -> str:
    return str(req.get(key) or default).strip()


def _is_valid_write_allow(raw_allow: Any) -> bool:
    return raw_allow is None or (
        isinstance(raw_allow, list) and all(isinstance(x, str) for x in raw_allow)
    )


def validate_issue_req(
    req: Mapping[str, Any], *, repo_root: Optional[Path] = None
) -> Optional[Tuple[str, str, str, str, List[str], float]]:
    lane_id = _req_str(req, "lane_id")
    mode = _req_str(req, "mode", "lane_write")
    conv_id = _req_str(req, "conv_id")
    dropbox_dir = _req_str(req, "dropbox_dir")
    raw_allow = req.get("write_allow")
    ttl = _parse_valid_ttl(req.get("ttl_sec"))
    if ttl is None or not _is_valid_lane_slug(lane_id) or mode not in ("lane_write", "readonly"):
        return None
    if (conv_id and not _SLUG_RE.match(conv_id)) or parse_owner_pid(req.get("owner_pid")) is None:
        return None
    if not _is_valid_write_allow(raw_allow) or (
        dropbox_dir and not _dropbox_is_safe(dropbox_dir, repo_root)
    ):
        return None
    return lane_id, mode, conv_id, dropbox_dir, list(raw_allow or []), ttl


def _check_dropbox_write(
    root: Path,
    state: Mapping[str, Any],
    t_path: Path,
    res: Path,
    segs: List[str],
) -> Optional[Tuple[Dict[str, Any], int]]:
    db_raw = str(state.get("dropbox_dir") or "").strip()
    if not db_raw or ".." in segs:
        return None
    db_res = Path(db_raw).resolve(strict=False)
    if not is_within(res, db_res) or res == db_res or has_reparse_chain(t_path):
        return None
    if not _dropbox_is_safe(db_raw, root):
        return {"ok": False, "error_code": "FENCE_PROTECTED_FILE"}, 2
    rel_db = res.relative_to(db_res).as_posix()
    if matches_protected(rel_db):
        return {"ok": False, "error_code": "FENCE_PROTECTED_FILE"}, 2
    if state.get("mode") != "readonly" or rel_db.lower().endswith(".json"):
        return {"ok": True, "decision": "ALLOW", "zone": "dropbox"}, 0
    return {"ok": False, "error_code": "FENCE_READONLY_VIOLATION"}, 2


def _check_lane_write(
    root: Path,
    state: Mapping[str, Any],
    t_path: Path,
    res: Path,
    segs: List[str],
) -> Tuple[Dict[str, Any], int]:
    lane_dir = (root / ".staging" / "lanes" / str(state.get("lane_id") or "")).resolve(strict=False)
    if (".." in segs and not is_within(res, lane_dir)) or has_reparse_chain(t_path, root):
        return {"ok": False, "error_code": "FENCE_PATH_ESCAPE"}, 2
    if state.get("mode") == "readonly":
        return {"ok": False, "error_code": "FENCE_READONLY_VIOLATION"}, 2
    if not is_within(res, lane_dir) or res == lane_dir:
        return {"ok": False, "error_code": "FENCE_WRITE_OUTSIDE_LANE"}, 2
    rel = res.relative_to(lane_dir).as_posix()
    if matches_protected(rel):
        return {"ok": False, "error_code": "FENCE_PROTECTED_FILE"}, 2
    allow = [str(x) for x in (state.get("write_allow") or []) if str(x).strip()]
    if not allow or not matches_any(rel, allow):
        return {"ok": False, "error_code": "FENCE_SCOPE_DENIED"}, 2
    return {"ok": True, "decision": "ALLOW", "zone": "lane"}, 0


def check_single_write(
    root: Path, state: Mapping[str, Any], raw_target: str
) -> Tuple[Dict[str, Any], int]:
    raw_s = str(raw_target or "")
    if not raw_s.strip() or has_unsafe_win_segment(raw_s):
        return {"ok": False, "error_code": "FENCE_PATH_ESCAPE"}, 2
    t_path = Path(raw_s) if Path(raw_s).is_absolute() else root / raw_s
    res = t_path.resolve(strict=False)
    segs = raw_s.replace("\\", "/").split("/")
    if (db_verdict := _check_dropbox_write(root, state, t_path, res, segs)) is not None:
        return db_verdict
    return _check_lane_write(root, state, t_path, res, segs)
