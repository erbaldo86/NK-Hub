# -*- coding: utf-8 -*-
"""Low-level EX-06 key, path, reparse, glob, and HMAC verification helpers for worker-fence/v1."""
from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.command_ledger import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.io import canonical_json_bytes, is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.oracle_lock import resolve_queue_hmac_key_path
from _internal.nk_common.paths import get_hooks_temp_dir_common, iter_hooks_temp_dir_candidates

SCHEMA = "worker-fence/v1"
HMAC_DOMAIN = b"worker-fence-v1:"
MAX_TTL_SEC = 3600.0
WORKER_ENV_MARKERS = ("WORKER_FENCE_CONTEXT", "NK_IS_SUBAGENT", "ANTIGRAVITY_IS_SUBAGENT", "NK_NIGHT_WORKER_ROLE")
FORBIDDEN_CMD_TOKENS = ("nk_worker_fence", "fence-revoke", "fence-issue", "win32_2pc_engine")
RO_FORBIDDEN_CMD_TOKENS = ("rm ", "del ", "remove-item", "set-content", "out-file", "copy-item", "move-item", "git commit", "git push", ">", ">>")
PROTECTED_PATTERNS = (
    "conftest.py",
    "tests/conftest.py",
    "nk_tracking/governance_lock.json",
    "nk_tracking/oracle_lock.json",
    "nk_tracking/oracle_lock_holdout.json",
    ".agents/plugins/nk-gate/**",
)
_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_FENCE_ID_RE = re.compile(r"^wf_[0-9a-f]{12}_[0-9a-f]{12}$")
_FENCE_FILE_RE = re.compile(r"^wf_[0-9a-f]{12}_[0-9a-f]{12}\.json$")
HOOKS_MUTEX_PREFIX = r"Local\NK_WorkerFence_"


def is_reparse_or_junc(path: Path) -> bool:
    is_j = getattr(os.path, "isjunction", None)
    try:
        return is_reparse_entry(path) or bool(callable(is_j) and is_j(str(path)))
    except OSError:
        return True


def has_reparse_chain(path: Path, stop_at: Optional[Path] = None) -> bool:
    cur = Path(os.path.abspath(str(path)))
    stop_res = os.path.normcase(os.path.abspath(str(stop_at))) if stop_at is not None else None
    while True:
        if is_reparse_or_junc(cur):
            return True
        if (stop_res is not None and os.path.normcase(os.path.abspath(str(cur))) == stop_res) or cur.parent == cur:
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


def matches_any(rel_posix: str, patterns: Sequence[str]) -> bool:
    low = strip_dot_slash(rel_posix).lower()
    base = low.rsplit("/", 1)[-1]
    for pat in patterns:
        p = strip_dot_slash(pat).lower()
        if not p:
            continue
        if p in ("*", "**") or (p.endswith("/**") and low.startswith(p[:-2])):
            return True
        if fnmatch.fnmatch(low, p) or ("/" not in p and fnmatch.fnmatch(base, p)):
            return True
    return False


def matches_protected(rel_posix: str) -> bool:
    return rel_posix.rsplit("/", 1)[-1].lower() == "conftest.py" or matches_any(rel_posix, PROTECTED_PATTERNS)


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


def verify_fence_file(fp: Path, root: Optional[Path], key_file: str, req_exp_key: bool) -> Tuple[Dict[str, Any], str]:
    if is_reparse_or_junc(fp):
        return {}, "FENCE_HMAC_INVALID"
    try:
        doc = json.loads(fp.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
            return {}, "FENCE_HMAC_INVALID"
        key = load_fence_key(root, key_file, require_explicit=req_exp_key)
    except PermissionError:
        return {}, "FENCE_REVOKE_UNAUTHORIZED"
    except Exception:
        return {}, "FENCE_HMAC_INVALID"
    got = str(doc.get("hmac_sha256") or "")
    if not got or not hmac.compare_digest(sign_fence(key, doc), got):
        return {}, "FENCE_HMAC_INVALID"
    exp = doc.get("expires_at")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or not math.isfinite(float(exp)) or float(exp) <= time.time():
        return doc, "FENCE_EXPIRED"
    return doc, "OK"


def load_active_fences(
    repo_root: Optional[Path] = None,
    *,
    hooks_dir: Optional[Path] = None,
    key_file: str = "",
    require_explicit_key: bool = False,
) -> Tuple[List[Tuple[Path, Dict[str, Any], str]], bool]:
    """Load and verify wf_*.json fences (filtered by repo_h12 if repo_root is provided)."""
    want_h = repo_path_hash12(Path(repo_root).resolve()) if repo_root is not None else ""
    out: List[Tuple[Path, Dict[str, Any], str]] = []
    bad = False
    for hdir in iter_hooks_dirs(hooks_dir):
        if is_reparse_or_junc(hdir):
            return out, True
        if not hdir.is_dir():
            continue
        try:
            names = sorted(e.name for e in os.scandir(hdir) if e.name.startswith("wf_") and e.name.endswith(".json"))
        except OSError:
            return out, True
        for name in names:
            if not _FENCE_FILE_RE.fullmatch(name):
                bad = True
                continue
            if want_h and not name.startswith(f"wf_{want_h}_"):
                continue
            fp = hdir / name
            doc, st = verify_fence_file(fp, repo_root, key_file, require_explicit_key)
            out.append((fp, doc, st))
    return out, bad


def validate_issue_req(req: Mapping[str, Any]) -> Optional[Tuple[str, str, str, str, List[str], float]]:
    lane_id = str(req.get("lane_id") or "").strip()
    mode = str(req.get("mode") or "lane_write").strip()
    conv_id = str(req.get("conv_id") or "").strip()
    dropbox_dir = str(req.get("dropbox_dir") or "").strip()
    raw_allow, raw_ttl = req.get("write_allow"), req.get("ttl_sec")
    try:
        ttl = float(raw_ttl if raw_ttl is not None else 600.0)
    except (TypeError, ValueError):
        return None
    if (
        not _SLUG_RE.match(lane_id)
        or lane_id in (".", "..")
        or ".." in lane_id
        or mode not in ("lane_write", "readonly")
        or (conv_id and not _SLUG_RE.match(conv_id))
        or isinstance(raw_ttl, bool)
        or not math.isfinite(ttl)
        or ttl <= 0
        or ttl > MAX_TTL_SEC
        or (raw_allow is not None and not (isinstance(raw_allow, list) and all(isinstance(x, str) for x in raw_allow)))
        or (dropbox_dir and has_reparse_chain(Path(dropbox_dir)))
    ):
        return None
    return lane_id, mode, conv_id, dropbox_dir, list(raw_allow or []), ttl


def check_single_write(root: Path, state: Mapping[str, Any], raw_target: str) -> Tuple[Dict[str, Any], int]:
    t_path = Path(raw_target) if Path(raw_target).is_absolute() else root / raw_target
    res = t_path.resolve(strict=False)
    segs = raw_target.replace("\\", "/").split("/")
    db_raw = str(state.get("dropbox_dir") or "").strip()
    if db_raw and is_within(res, Path(db_raw).resolve(strict=False)) and ".." not in segs and not has_reparse_chain(t_path, Path(db_raw)):
        return {"ok": True, "decision": "ALLOW", "zone": "dropbox"}, 0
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
