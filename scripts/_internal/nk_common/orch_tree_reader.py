# [ROLE]: Read-only HMAC verifier for orch_tree_<repo_hash12>.json and teamwork parent binding.
"""Pure-stdlib (-I -S) read-only loader and verifier for R3_SWARM/R4_TEAMWORK state."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple, Union

from _internal.nk_common.command_ledger import _read_report_key_bytes
from _internal.nk_common.governance_seal import resolve_temp_only_env_override
from _internal.nk_common.io import (
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    win_long_path,
)
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_common.paths import get_hooks_temp_dir_common
from _internal.nk_common.session_grant_store import resolve_session_grant_hmac_key_path

_VALID_MODES = frozenset(("NONE", "R3_SWARM", "R4_TEAMWORK"))
_ORCH_TREE_DOMAIN = b"nk-orch-tree-v1:"
_MUTEX_WAIT_MS = 5000
_ORCH_TREE_TTL_SEC = 1800.0
_SAFE_CID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _default_orch_tree_state() -> Dict[str, Any]:
    """Return the fail-closed default orchestration tree state."""
    return {
        "active_mode": "NONE",
        "owner_cid": "",
        "teamwork_cid": "",
        "active_swarm_workers": 0,
        "updated_at": 0.0,
    }


def _resolve_orch_ttl_sec() -> float:
    raw = os.environ.get("NK_ORCH_TREE_TTL_SEC", "").strip()
    if not raw:
        return _ORCH_TREE_TTL_SEC
    try:
        val = float(raw)
        if math.isfinite(val) and val > 0.0:
            return val
    except ValueError:
        return _ORCH_TREE_TTL_SEC
    return _ORCH_TREE_TTL_SEC


def is_orch_tree_expired(
    state: Mapping[str, Any],
    *,
    now: Optional[float] = None,
    ttl_sec: Optional[float] = None,
) -> bool:
    """Return True if an active R3_SWARM/R4_TEAMWORK lock has exceeded its TTL."""
    if state.get("active_mode") not in ("R3_SWARM", "R4_TEAMWORK"):
        return False
    updated = float(state.get("updated_at") or 0.0)
    eff_now = time.time() if now is None else float(now)
    eff_ttl = _resolve_orch_ttl_sec() if ttl_sec is None else float(ttl_sec)
    return updated <= 0.0 or (eff_now - updated) > eff_ttl


def _normalize_orch_tree_state(raw: Any) -> Dict[str, Any]:
    """Normalize state fields, rejecting out-of-domain or malformed values."""
    base = _default_orch_tree_state()
    if not isinstance(raw, Mapping):
        return base
    mode = str(raw.get("active_mode") or "NONE").strip().upper()
    base["active_mode"] = mode if mode in _VALID_MODES else "NONE"
    base["owner_cid"] = str(raw.get("owner_cid") or "").strip()
    base["teamwork_cid"] = str(raw.get("teamwork_cid") or "").strip()
    workers = raw.get("active_swarm_workers", 0)
    if isinstance(workers, int) and not isinstance(workers, bool):
        base["active_swarm_workers"] = max(0, workers)
    updated = raw.get("updated_at", 0.0)
    is_num = isinstance(updated, (int, float)) and not isinstance(updated, bool)
    if is_num and math.isfinite(float(updated)):
        base["updated_at"] = max(0.0, float(updated))
    return base


def _orch_tree_paths(
    project_root: Union[str, Path], *, create: bool = False
) -> Tuple[Path, Path, str]:
    hooks_dir = get_hooks_temp_dir_common(create=create)
    repo_h12 = repo_path_hash12(Path(project_root).resolve())
    return hooks_dir, hooks_dir / f"orch_tree_{repo_h12}.json", repo_h12


def _resolve_key_override(repo_root: Optional[Union[str, Path]] = None) -> Optional[Path]:
    if (
        resolve_temp_only_env_override("NK_SESSION_GRANT_HMAC_KEY_PATH", repo_root=repo_root)
        is not None
    ):
        return None
    return resolve_temp_only_env_override("NK_REPORT_SIGNING_HMAC_KEY_PATH", repo_root=repo_root)


def _try_read_hmac_key(repo_root: Optional[Union[str, Path]] = None) -> Optional[bytes]:
    try:
        key_path = resolve_session_grant_hmac_key_path(
            _resolve_key_override(repo_root), repo_root=repo_root
        )
        return _read_report_key_bytes(key_path)
    except (OSError, ValueError):
        return None


def _compute_orch_tree_hmac(state: Mapping[str, Any], repo_h12: str, key_bytes: bytes) -> str:
    payload = {"repo_hash12": repo_h12, **_normalize_orch_tree_state(state)}
    msg = _ORCH_TREE_DOMAIN + canonical_json_bytes(payload)
    return hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()


def _verify_orch_tree_hmac(raw: Mapping[str, Any], repo_h12: str, key_bytes: bytes) -> bool:
    sig_hex = raw.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex):
        return False
    expected = _compute_orch_tree_hmac(raw, repo_h12, key_bytes)
    return hmac.compare_digest(expected, str(sig_hex).lower())


def _read_json_dict_no_reparse(path: Path) -> Optional[Dict[str, Any]]:
    if is_reparse_entry(path.parent) or is_reparse_entry(path) or not path.is_file():
        return None
    try:
        raw_text = win_long_path(path).read_text(encoding="utf-8-sig")
        data = json.loads(raw_text, object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _read_verified_state_unlocked(
    state_path: Path,
    hooks_dir: Path,
    repo_h12: str,
    repo_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    if is_reparse_entry(hooks_dir) or is_reparse_entry(state_path):
        return _default_orch_tree_state()
    raw = _read_json_dict_no_reparse(state_path)
    if raw is None:
        return _default_orch_tree_state()
    key_bytes = _try_read_hmac_key(repo_root)
    if key_bytes is None or not _verify_orch_tree_hmac(raw, repo_h12, key_bytes):
        return _default_orch_tree_state()
    norm = _normalize_orch_tree_state(raw)
    return _default_orch_tree_state() if is_orch_tree_expired(norm) else norm


def load_orch_tree_state(project_root: Union[str, Path]) -> Dict[str, Any]:
    """Load and verify orch_tree_<repo_hash12>.json under Named Mutex with fail-closed HMAC."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=False)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        return _read_verified_state_unlocked(state_path, hooks_dir, repo_h12, project_root)


def _is_usable_cid(cid: Any) -> bool:
    return (
        isinstance(cid, str)
        and bool(_SAFE_CID_RE.fullmatch(cid))
        and not cid.lower().startswith("default_")
    )


def _is_distinct_usable_pair(cid_a: str, cid_b: str) -> bool:
    return _is_usable_cid(cid_a) and _is_usable_cid(cid_b) and cid_a != cid_b


def is_verified_teamwork_parent(
    project_root: Union[str, Path], conv_id: str, owner_cid: str
) -> bool:
    """Verify without wildcards that (conv_id, owner_cid) matches the bound R4_TEAMWORK pod."""
    clean_cid, clean_owner = str(conv_id or "").strip(), str(owner_cid or "").strip()
    if not _is_distinct_usable_pair(clean_cid, clean_owner):
        return False
    state = load_orch_tree_state(project_root)
    active_ok = state.get("active_mode") == "R4_TEAMWORK"
    owner_ok = str(state.get("owner_cid") or "").strip() == clean_owner
    if not (active_ok and owner_ok):
        return False
    tw_cid = str(state.get("teamwork_cid") or "").strip()
    return bool(tw_cid) and tw_cid == clean_cid


__all__ = [
    "is_orch_tree_expired",
    "is_verified_teamwork_parent",
    "load_orch_tree_state",
]
