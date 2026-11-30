# -*- coding: utf-8 -*-
"""Registro NVMe ownership delle lane con Claim Secret >=128-bit off-path (pure stdlib)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import atomic_write_json  # noqa: F401
from _internal.nk_common.lane_paths import validate_lane_id
from _internal.nk_common.nvme_storage_guards import (  # noqa: F401
    FailClosedNamedMutex,
    ensure_nvme_local_dir,
)
from _internal.nk_common.staging_manifest import is_reparse_entry  # noqa: F401
from _internal.nk_common.win32_mutex import repo_path_hash12  # noqa: F401
from _internal.nk_common.lane_registry_io import (  # noqa: F401
    _CID_CHARS,
    _DEFAULT_LEASE_TTL_SEC,
    _MAX_CLAIM_TTL_SEC,
    _MAX_LEASE_TTL_SEC,
    _append_authorized_child,
    _assert_no_active_foreign_owner,
    _evaluate_lane_access,
    _is_cid_authorized,
    _is_claim_expired,
    _is_lane_expired,
    _load_registry_unlocked,
    _parallel_root,
    _redact_lane_record,
    _registry_mutex,
    _resolve_base_repo_seq,
    _resolve_existing_registry_path,
    _save_or_prune_registry,
    _save_registry_unlocked,
    _validate_authorized_cids,
    _validate_claim_ttl,
    _validate_lease_ttl,
    _verify_claim_preconditions,
    is_valid_owner_cid,
    resolve_lane_registry_path,
)


def register_lane(
    repo_root: Union[str, Path],
    lane_id: str,
    owner_cid: str,
    *,
    parent_cid: Optional[str] = None,
    authorized_cids: Sequence[str] = (),
    claim_ttl_sec: float = _MAX_CLAIM_TTL_SEC,
    lease_ttl_sec: float = _DEFAULT_LEASE_TTL_SEC,
    base_repo_seq: int = -1,
    declared_write_set: Sequence[str] = (),
) -> Dict[str, Any]:
    """Registra una lane con owner_cid, claim TTL breve (<=30s) e lease operativo (>=1800s)."""
    norm_lane = validate_lane_id(lane_id)
    if not is_valid_owner_cid(owner_cid):
        raise ValueError(f"owner_cid non valido o default_* vietato: {owner_cid!r}")
    owner = owner_cid.strip()
    eff_parent = owner if parent_cid is None else parent_cid.strip()
    if not is_valid_owner_cid(eff_parent):
        raise ValueError(f"parent_cid non valido o default_* vietato: {parent_cid!r}")
    ttl = _validate_claim_ttl(claim_ttl_sec)
    lease_ttl = _validate_lease_ttl(lease_ttl_sec)
    auth_cids = _validate_authorized_cids(authorized_cids, owner)
    resolved_seq = _resolve_base_repo_seq(repo_root, base_repo_seq)
    claim_secret = secrets.token_hex(16)
    secret_sha = hashlib.sha256(claim_secret.encode("ascii")).hexdigest()
    reg_path = resolve_lane_registry_path(repo_root)
    with _registry_mutex(repo_root):
        data = _load_registry_unlocked(reg_path)
        now_ts = time.time()
        _assert_no_active_foreign_owner(data["lanes"].get(norm_lane), owner, norm_lane, now_ts=now_ts)
        record: Dict[str, Any] = {
            "lane_id": norm_lane, "owner_cid": owner, "parent_cid": eff_parent,
            "authorized_cids": auth_cids, "child_cids": [c for c in auth_cids if c != owner],
            "claimed_by": None, "claim_secret_sha256": secret_sha,
            "claim_expires_at": now_ts + ttl,
            "lease_expires_at": now_ts + lease_ttl,
            "expires_at": now_ts + lease_ttl,
            "heartbeat_at": now_ts,
            "base_repo_seq": resolved_seq,
            "declared_write_set": sorted({str(p) for p in declared_write_set if str(p).strip()}),
            "active": True, "created_at": now_ts,
        }
        data["lanes"][norm_lane] = record
        _save_registry_unlocked(reg_path, data)
    return {**record, "claim_secret": claim_secret}


def claim_lane(
    repo_root: Union[str, Path],
    lane_id: str,
    child_cid: str,
    claim_secret: str,
    *,
    parent_cid: Optional[str] = None,
) -> Dict[str, Any]:
    """Riscatta atomicamente il possesso sub-agente bruciando il Claim Secret monouso."""
    norm_lane = validate_lane_id(lane_id)
    if not is_valid_owner_cid(child_cid):
        raise ValueError(f"child_cid non valido o default_* vietato: {child_cid!r}")
    if not isinstance(claim_secret, str) or not claim_secret.strip():
        raise ValueError("claim_secret obbligatorio per il claim sub-agente.")
    clean_child = child_cid.strip()
    reg_path = resolve_lane_registry_path(repo_root)
    with _registry_mutex(repo_root):
        data = _load_registry_unlocked(reg_path)
        rec = data["lanes"].get(norm_lane)
        _verify_claim_preconditions(rec, norm_lane, parent_cid, claim_secret.strip())
        _append_authorized_child(rec, clean_child)
        rec["claimed_by"], rec["claim_secret_sha256"], rec["claimed_at"] = clean_child, "", time.time()
        _save_registry_unlocked(reg_path, data)
        return dict(rec)


def authorize_lane_child(
    repo_root: Union[str, Path], lane_id: str, owner_cid: str, child_cid: str
) -> Dict[str, Any]:
    """Autorizza un child_cid sulla lane attiva previa verifica dell'owner_cid."""
    norm_lane = validate_lane_id(lane_id)
    if not is_valid_owner_cid(owner_cid):
        raise ValueError(f"owner_cid non valido o default_* vietato: {owner_cid!r}")
    if not is_valid_owner_cid(child_cid):
        raise ValueError(f"child_cid non valido o default_* vietato: {child_cid!r}")
    clean_owner, clean_child = owner_cid.strip(), child_cid.strip()
    reg_path = resolve_lane_registry_path(repo_root)
    with _registry_mutex(repo_root):
        data = _load_registry_unlocked(reg_path)
        rec = data["lanes"].get(norm_lane)
        if not isinstance(rec, dict) or rec.get("active") is not True:
            raise PermissionError(f"Lane '{norm_lane}' non registrata o inattiva.")
        if rec.get("owner_cid") != clean_owner:
            raise PermissionError(f"CID '{clean_owner}' non possiede la lane '{norm_lane}'.")
        if _is_lane_expired(rec, time.time()):
            raise TimeoutError(f"Lease TTL scaduto per lane '{norm_lane}'.")
        _append_authorized_child(rec, clean_child)
        _save_registry_unlocked(reg_path, data)
        return dict(rec)


def refresh_lane_claim(
    repo_root: Union[str, Path],
    lane_id: str,
    conv_id: str,
    *,
    claim_ttl_sec: float = _MAX_CLAIM_TTL_SEC,
    lease_ttl_sec: float = _DEFAULT_LEASE_TTL_SEC,
    claim_secret: Optional[str] = None,
    claim_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Estende claim_expires_at, lease_expires_at e aggiorna heartbeat finche il lease e attivo."""
    norm_lane = validate_lane_id(lane_id)
    if not is_valid_owner_cid(conv_id):
        raise ValueError(f"conv_id non valido o default_* vietato: {conv_id!r}")
    ttl = _validate_claim_ttl(claim_ttl_sec)
    lease_ttl = _validate_lease_ttl(lease_ttl_sec)
    clean_cid = conv_id.strip()
    raw_token = claim_token if claim_token is not None else claim_secret
    reg_path = resolve_lane_registry_path(repo_root)
    with _registry_mutex(repo_root):
        data = _load_registry_unlocked(reg_path)
        rec = data["lanes"].get(norm_lane)
        if not isinstance(rec, dict) or rec.get("active") is not True:
            raise PermissionError(f"Lane '{norm_lane}' non registrata o inattiva.")
        now_ts = time.time()
        if _is_lane_expired(rec, now_ts):
            raise TimeoutError(f"Lease TTL scaduto per lane '{norm_lane}'.")
        is_auth, stored_hash = _is_cid_authorized(rec, clean_cid), str(rec.get("claim_secret_sha256") or "")
        if raw_token is not None:
            clean_tok = str(raw_token).strip()
            if not clean_tok:
                raise ValueError("claim_token vuoto non consentito.")
            if len(stored_hash) == 64:
                if not hmac.compare_digest(stored_hash, hashlib.sha256(clean_tok.encode("utf-8")).hexdigest()):
                    raise PermissionError(f"Claim token non valido per lane '{norm_lane}'.")
            elif not is_auth:
                raise PermissionError(f"Claim token non verificabile per lane '{norm_lane}'.")
        elif not is_auth:
            raise PermissionError(f"CID '{clean_cid}' non autorizzato su lane '{norm_lane}'.")
        rec["claim_expires_at"] = now_ts + ttl
        rec["lease_expires_at"] = rec["expires_at"] = now_ts + lease_ttl
        rec["heartbeat_at"], rec["last_heartbeat_by"] = now_ts, clean_cid
        _save_registry_unlocked(reg_path, data)
        return dict(rec)


def verify_lane_access(
    repo_root: Union[str, Path], lane_id: str, conv_id: Optional[str]
) -> Tuple[bool, str]:
    """Verifica fail-closed se conv_id possiede o e autorizzato su lane_id."""
    try:
        norm_lane = validate_lane_id(lane_id)
    except ValueError:
        return False, "invalid_lane_id"
    if not is_valid_owner_cid(conv_id):
        return False, "invalid_or_default_cid"
    clean_cid = str(conv_id).strip()
    if (reg_path := _resolve_existing_registry_path(repo_root)) is None:
        return False, "lane_not_registered"
    with _registry_mutex(repo_root):
        return _evaluate_lane_access(_load_registry_unlocked(reg_path)["lanes"].get(norm_lane), clean_cid)


def release_lane(
    repo_root: Union[str, Path], lane_id: str, conv_id: Optional[str], *, force: bool = False
) -> bool:
    """Chiude e rimuove il record della lane se autorizzato o force=True."""
    norm_lane = validate_lane_id(lane_id)
    if (reg_path := _resolve_existing_registry_path(repo_root)) is None:
        return False
    with _registry_mutex(repo_root):
        if not reg_path.is_file():
            return False
        data = _load_registry_unlocked(reg_path)
        rec = data["lanes"].get(norm_lane)
        if not isinstance(rec, dict):
            return False
        if not force:
            if not is_valid_owner_cid(conv_id):
                raise PermissionError("release_lane rifiutata per CID non valido o default_*.")
            clean_cid = str(conv_id).strip()
            if clean_cid != rec.get("parent_cid") and not _is_cid_authorized(rec, clean_cid):
                raise PermissionError(f"CID estraneo non puo rilasciare lane '{norm_lane}'.")
        data["lanes"].pop(norm_lane, None)
        _save_or_prune_registry(reg_path, data)
        return True


def get_lane_record(
    root: Union[str, Path], lane_id: str, *, redact_owner: bool = True
) -> Optional[Dict[str, Any]]:
    """Restituisce il record attivo di una singola lane rispettando TTL senza copiare le altre."""
    norm_lane = validate_lane_id(lane_id)
    if (reg_path := _resolve_existing_registry_path(root)) is None:
        return None
    now_ts = time.time()
    with _registry_mutex(root):
        rec = _load_registry_unlocked(reg_path).get("lanes", {}).get(norm_lane)
        if not isinstance(rec, dict) or rec.get("active") is not True or _is_lane_expired(rec, now_ts):
            return None
        return _redact_lane_record(rec) if redact_owner else dict(rec)


def list_active_lanes(
    repo_root: Union[str, Path], *, redact_owner: bool = True
) -> Dict[str, Dict[str, Any]]:
    """Restituisce mappa delle lane attive redigendo owner_cid di default."""
    if (reg_path := _resolve_existing_registry_path(repo_root)) is None:
        return {}
    now_ts = time.time()
    with _registry_mutex(repo_root):
        lanes = _load_registry_unlocked(reg_path).get("lanes", {})
        return {
            k: (_redact_lane_record(v) if redact_owner else dict(v))
            for k, v in lanes.items()
            if isinstance(v, dict) and v.get("active") is True and not _is_lane_expired(v, now_ts)
        }
