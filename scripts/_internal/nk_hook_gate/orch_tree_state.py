# -*- coding: utf-8 -*-
"""Stato firmato HMAC-SHA256 dell'albero di orchestrazione R3_SWARM/R4_TEAMWORK con TTL e fail-closed."""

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

from _internal.nk_common.io import atomic_write_json, win_long_path
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.paths import get_hooks_temp_dir_common
from _internal.nk_common.report_signing import _read_report_key_bytes
from _internal.nk_common.session_grant_store import (
    ensure_session_grant_hmac_key,
    resolve_session_grant_hmac_key_path,
)
from _internal.nk_common.staging_manifest import (
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
)
from _internal.nk_common.win32_mutex import repo_path_hash12

_VALID_MODES = frozenset(("NONE", "R3_SWARM", "R4_TEAMWORK"))
_ORCH_TREE_DOMAIN = b"nk-orch-tree-v1:"
_MUTEX_WAIT_MS = 5000
_ORCH_TREE_TTL_SEC = 1800.0
_SAFE_CID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _default_orch_tree_state() -> Dict[str, Any]:
    """Restituisce lo stato iniziale sicuro dell'albero di orchestrazione."""
    return {"active_mode": "NONE", "owner_cid": "", "teamwork_cid": "", "active_swarm_workers": 0, "updated_at": 0.0}


def _resolve_orch_ttl_sec() -> float:
    raw = os.environ.get("NK_ORCH_TREE_TTL_SEC", "").strip()
    if raw:
        try:
            val = float(raw)
            if math.isfinite(val) and val > 0.0:
                return val
        except ValueError:
            pass
    return _ORCH_TREE_TTL_SEC


def is_orch_tree_expired(
    state: Mapping[str, Any], *, now: Optional[float] = None, ttl_sec: Optional[float] = None,
) -> bool:
    """True se un lock R3_SWARM/R4_TEAMWORK ha superato il TTL di sicurezza."""
    if state.get("active_mode") not in ("R3_SWARM", "R4_TEAMWORK"):
        return False
    updated = float(state.get("updated_at") or 0.0)
    eff_now = time.time() if now is None else float(now)
    eff_ttl = _resolve_orch_ttl_sec() if ttl_sec is None else float(ttl_sec)
    return updated <= 0.0 or (eff_now - updated) > eff_ttl


def _normalize_orch_tree_state(raw: Any) -> Dict[str, Any]:
    """Normalizza i campi dello stato rifiutando valori fuori dominio o tipi non validi."""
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
    if isinstance(updated, (int, float)) and not isinstance(updated, bool) and math.isfinite(float(updated)):
        base["updated_at"] = max(0.0, float(updated))
    return base


def _orch_tree_paths(project_root: Union[str, Path], *, create: bool = True) -> Tuple[Path, Path, str]:
    hooks_dir = get_hooks_temp_dir_common(create=create)
    repo_h12 = repo_path_hash12(Path(project_root).resolve())
    return hooks_dir, hooks_dir / f"orch_tree_{repo_h12}.json", repo_h12


def _resolve_key_override() -> Optional[str]:
    if os.environ.get("NK_SESSION_GRANT_HMAC_KEY_PATH", "").strip():
        return None
    rep = os.environ.get("NK_REPORT_SIGNING_HMAC_KEY_PATH", "").strip()
    return rep or None


def _try_read_hmac_key() -> Optional[bytes]:
    try:
        key_p = resolve_session_grant_hmac_key_path(_resolve_key_override())
        return _read_report_key_bytes(key_p)
    except (OSError, ValueError):
        return None


def _try_ensure_hmac_key() -> Optional[bytes]:
    try:
        key_p = ensure_session_grant_hmac_key(_resolve_key_override())
        return _read_report_key_bytes(key_p)
    except (OSError, ValueError, TimeoutError):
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
        data = json.loads(win_long_path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _read_verified_state_unlocked(state_path: Path, hooks_dir: Path, repo_h12: str) -> Dict[str, Any]:
    if is_reparse_entry(hooks_dir) or is_reparse_entry(state_path):
        return _default_orch_tree_state()
    raw = _read_json_dict_no_reparse(state_path)
    if raw is None:
        return _default_orch_tree_state()
    key_bytes = _try_read_hmac_key()
    if key_bytes is None or not _verify_orch_tree_hmac(raw, repo_h12, key_bytes):
        return _default_orch_tree_state()
    norm = _normalize_orch_tree_state(raw)
    return _default_orch_tree_state() if is_orch_tree_expired(norm) else norm


def load_orch_tree_state(project_root: Union[str, Path]) -> Dict[str, Any]:
    """Carica e verifica lo stato orch_tree_<repo_hash12>.json sotto Named Mutex con TTL e HMAC fail-closed."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        return _read_verified_state_unlocked(state_path, hooks_dir, repo_h12)


def _apply_mode_and_ids(
    nxt: Dict[str, Any], active_mode: Optional[str], owner_cid: Optional[str], teamwork_cid: Optional[str]
) -> None:
    if active_mode is not None:
        mode_u = str(active_mode).strip().upper()
        if mode_u not in _VALID_MODES:
            raise ValueError(f"active_mode non valido: {active_mode!r}")
        nxt["active_mode"] = mode_u
    if owner_cid is not None:
        nxt["owner_cid"] = str(owner_cid).strip()
    if teamwork_cid is not None:
        nxt["teamwork_cid"] = str(teamwork_cid).strip()


def _apply_orch_tree_updates(
    cur: Dict[str, Any], active_mode: Optional[str], owner_cid: Optional[str],
    teamwork_cid: Optional[str], active_swarm_workers: Optional[int], swarm_delta: int, reset: bool,
) -> Dict[str, Any]:
    nxt = _default_orch_tree_state() if reset else dict(cur)
    _apply_mode_and_ids(nxt, active_mode, owner_cid, teamwork_cid)
    if active_swarm_workers is not None:
        if isinstance(active_swarm_workers, bool) or not isinstance(active_swarm_workers, int):
            raise ValueError(f"active_swarm_workers non valido: {active_swarm_workers!r}")
        nxt["active_swarm_workers"] = max(0, active_swarm_workers)
    if swarm_delta:
        nxt["active_swarm_workers"] = max(0, int(nxt["active_swarm_workers"]) + int(swarm_delta))
    if nxt["active_mode"] == "R3_SWARM" and nxt["active_swarm_workers"] <= 0 and active_mode is None:
        nxt["active_mode"], nxt["owner_cid"] = "NONE", ""
    if nxt["active_mode"] == "NONE":
        nxt["active_swarm_workers"] = 0
        nxt["owner_cid"] = "" if owner_cid is None else nxt["owner_cid"]
        nxt["teamwork_cid"] = "" if teamwork_cid is None else nxt["teamwork_cid"]
    nxt["updated_at"] = time.time()
    return _normalize_orch_tree_state(nxt)


def _write_signed_orch_state(state_path: Path, repo_h12: str, nxt: Dict[str, Any]) -> None:
    key_bytes = _try_ensure_hmac_key()
    if key_bytes is None:
        raise OSError("Chiave HMAC orch_tree non disponibile (fail-closed).")
    disk_payload: Dict[str, Any] = dict(nxt)
    disk_payload["hmac_sha256"] = _compute_orch_tree_hmac(nxt, repo_h12, key_bytes)
    ok, err = atomic_write_json(state_path, disk_payload, sort_keys=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura orch_tree fallita: {err}")


def update_orch_tree_state(
    project_root: Union[str, Path], active_mode: Optional[str] = None, owner_cid: Optional[str] = None,
    teamwork_cid: Optional[str] = None, active_swarm_workers: Optional[int] = None,
    swarm_delta: int = 0, reset: bool = False,
) -> Dict[str, Any]:
    """Aggiorna atomicamente orch_tree_<repo_hash12>.json con firma HMAC-SHA256 obbligatoria."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        cur = _read_verified_state_unlocked(state_path, hooks_dir, repo_h12)
        nxt = _apply_orch_tree_updates(cur, active_mode, owner_cid, teamwork_cid, active_swarm_workers, swarm_delta, reset)
        _write_signed_orch_state(state_path, repo_h12, nxt)
        return nxt


def try_acquire_orch_mode(
    project_root: Union[str, Path], *, target_mode: str, owner_cid: str = "",
    teamwork_cid: str = "", swarm_delta: int = 0, max_swarm_workers: int = 6,
) -> Tuple[bool, str, Dict[str, Any]]:
    """Acquisisce R3_SWARM/R4_TEAMWORK atomicamente sotto singolo Named Mutex evitando race TOCTOU."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        cur = _read_verified_state_unlocked(state_path, hooks_dir, repo_h12)
        cur_mode = cur.get("active_mode", "NONE")
        if target_mode == "R4_TEAMWORK" and cur_mode == "R3_SWARM":
            return False, "ORCH_REGIME_CONFLICT", cur
        if target_mode == "R3_SWARM":
            if cur_mode == "R4_TEAMWORK":
                return False, "ORCH_REGIME_CONFLICT", cur
            if int(cur.get("active_swarm_workers") or 0) + int(swarm_delta) > max_swarm_workers:
                return False, "SWARM_ACTIVE_CAP_EXCEEDED", cur
        eff_tw = teamwork_cid or (str(cur.get("teamwork_cid") or "") if cur_mode == "R4_TEAMWORK" else "")
        nxt = _apply_orch_tree_updates(cur, target_mode, owner_cid, eff_tw if target_mode == "R4_TEAMWORK" else None, None, swarm_delta, False)
        _write_signed_orch_state(state_path, repo_h12, nxt)
        return True, "", nxt


def try_bind_teamwork_child(project_root: Union[str, Path], child_cid: str, parent_sender_cid: str) -> bool:
    """Lega atomicamente child_cid a R4_TEAMWORK attivo verificando owner sotto singolo Named Mutex."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        cur = _read_verified_state_unlocked(state_path, hooks_dir, repo_h12)
        if cur.get("active_mode") != "R4_TEAMWORK" or str(cur.get("owner_cid") or "").strip() != parent_sender_cid:
            return False
        if existing := str(cur.get("teamwork_cid") or "").strip():
            return existing == child_cid
        nxt = _apply_orch_tree_updates(cur, None, None, child_cid, None, 0, False)
        _write_signed_orch_state(state_path, repo_h12, nxt)
        return True


def decrement_swarm_worker(project_root: Union[str, Path], *, owner_cid: str = "") -> Dict[str, Any]:
    """Decrementa active_swarm_workers sotto Named Mutex verificando owner_cid se impostato."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        cur = _read_verified_state_unlocked(state_path, hooks_dir, repo_h12)
        cur_owner, req_owner = str(cur.get("owner_cid") or "").strip(), str(owner_cid or "").strip()
        if cur.get("active_mode") != "R3_SWARM" or (cur_owner and cur_owner != req_owner):
            return cur
        nxt = _apply_orch_tree_updates(cur, None, None, None, None, -1, False)
        _write_signed_orch_state(state_path, repo_h12, nxt)
        return nxt


def release_orch_tree_mode(
    project_root: Union[str, Path], *, expected_mode: Optional[str] = None,
    owner_cid: Optional[str] = None, force: bool = False,
) -> Dict[str, Any]:
    """Rilascia in modo pulito e firmato il lock R3_SWARM/R4_TEAMWORK evitando deadlock permanenti."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        cur = _read_verified_state_unlocked(state_path, hooks_dir, repo_h12)
        if cur.get("active_mode") == "NONE":
            return cur
        if expected_mode is not None and cur.get("active_mode") != str(expected_mode).strip().upper():
            return cur
        cur_owner, req_owner = str(cur.get("owner_cid") or "").strip(), str(owner_cid or "").strip()
        if not force and cur_owner and cur_owner != req_owner:
            return cur
        nxt = _default_orch_tree_state()
        _write_signed_orch_state(state_path, repo_h12, nxt)
        return nxt


def _is_usable_cid(cid: Any) -> bool:
    return isinstance(cid, str) and bool(_SAFE_CID_RE.fullmatch(cid)) and not cid.lower().startswith("default_")


def _is_distinct_usable_pair(cid_a: str, cid_b: str) -> bool:
    return _is_usable_cid(cid_a) and _is_usable_cid(cid_b) and cid_a != cid_b


def is_verified_teamwork_parent(project_root: Union[str, Path], conv_id: str, owner_cid: str) -> bool:
    """Verifica senza wildcard che (conv_id, owner_cid) corrisponda al pod teamwork legato esplicitamente."""
    clean_cid, clean_owner = str(conv_id or "").strip(), str(owner_cid or "").strip()
    if not _is_distinct_usable_pair(clean_cid, clean_owner):
        return False
    state = load_orch_tree_state(project_root)
    if state.get("active_mode") != "R4_TEAMWORK" or str(state.get("owner_cid") or "").strip() != clean_owner:
        return False
    tw_cid = str(state.get("teamwork_cid") or "").strip()
    return bool(tw_cid) and tw_cid == clean_cid


def is_z2_or_z3_active(conv_id: str, project_root: Optional[Union[str, Path]] = None) -> bool:
    """Verifica da fastguard_<conv_id>.json se Z2 o Z3 risulta attivo in modo deterministico."""
    _ = project_root
    clean_cid = str(conv_id or "").strip()
    if not clean_cid or not _SAFE_CID_RE.fullmatch(clean_cid):
        return False
    try:
        hooks_dir = get_hooks_temp_dir_common(create=False)
    except ValueError:
        return False
    fg = _read_json_dict_no_reparse(hooks_dir / f"fastguard_{clean_cid}.json")
    if fg is None:
        return False
    if fg.get("is_z3") is True:
        return True
    epoch = fg.get("compaction_epoch")
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 0:
        return False
    return any(isinstance((zv := fg.get(k)), int) and not isinstance(zv, bool) and zv == epoch for k in ("z2_pre_epoch", "z3_pre_epoch", "z3_post_epoch"))
