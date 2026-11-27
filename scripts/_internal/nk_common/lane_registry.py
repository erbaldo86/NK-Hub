# -*- coding: utf-8 -*-
"""Registro NVMe ownership delle lane con Claim Secret >=128-bit off-path (pure stdlib)."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.lane_paths import validate_lane_id
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, ensure_nvme_local_dir
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.win32_mutex import repo_path_hash12

_CID_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
_MAX_CLAIM_TTL_SEC = 30.0


def is_valid_owner_cid(cid: Optional[str]) -> bool:
    """Valida un conversation_id escludendo sentinelle default, default_* e auto (SEC-F1)."""
    if not isinstance(cid, str):
        return False
    clean = cid.strip()
    if not (1 <= len(clean) <= 64) or any(ch not in _CID_CHARS for ch in clean):
        return False
    low = clean.lower()
    return low not in ("auto", "default") and not low.startswith("default_")


def _parallel_root() -> Path:
    """Risolve la root NVMe parallela da NK_PARALLEL_DIR o %TEMP%/nk_parallel senza reparse."""
    if "NK_PARALLEL_DIR" in os.environ:
        raw = os.environ["NK_PARALLEL_DIR"].strip()
        if not raw or "\x00" in raw:
            raise ValueError("NK_PARALLEL_DIR non puo essere vuoto.")
        cand = Path(raw).expanduser()
        for anc in (cand, *cand.parents):
            if is_reparse_entry(anc):
                raise OSError(f"Reparse point vietato su NK_PARALLEL_DIR: {anc}")
        return ensure_nvme_local_dir(cand, "nk_parallel")
    return ensure_nvme_local_dir(Path(tempfile.gettempdir()) / "nk_parallel", "nk_parallel")


def resolve_lane_registry_path(repo_root: Union[str, Path]) -> Path:
    """Restituisce il percorso NVMe sicuro per lane_registry.json del repository."""
    repo_dir = _parallel_root() / repo_path_hash12(Path(repo_root).resolve())
    if is_reparse_entry(repo_dir):
        raise OSError(f"Reparse point vietato su directory lane_registry: {repo_dir}")
    repo_dir.mkdir(parents=True, exist_ok=True)
    return repo_dir / "lane_registry.json"


def _registry_mutex(repo_root: Union[str, Path]) -> FailClosedNamedMutex:
    return FailClosedNamedMutex(f"Local\\NK_LaneRegistry_{repo_path_hash12(Path(repo_root).resolve())}", wait_ms=3000)


def _load_registry_unlocked(reg_path: Path) -> Dict[str, Any]:
    if is_reparse_entry(reg_path):
        raise OSError(f"Reparse point vietato su {reg_path}")
    if not reg_path.is_file():
        return {"version": 1, "lanes": {}}
    raw = json.loads(reg_path.read_text(encoding="utf-8"))
    return raw if (isinstance(raw, dict) and isinstance(raw.get("lanes"), dict)) else {"version": 1, "lanes": {}}


def _save_registry_unlocked(reg_path: Path, data: Dict[str, Any]) -> None:
    ok, err = atomic_write_json(
        reg_path, data, indent=2, ensure_ascii=False, ensure_parent=True,
        fsync_data=True, reparse_check=is_reparse_entry,
    )
    if not ok:
        raise OSError(f"Salvataggio atomico lane_registry fallito: {err}")


def _validate_authorized_cids(cids: Sequence[str], owner: str) -> list[str]:
    out = [owner]
    for raw in cids:
        cand = str(raw or "").strip()
        if not is_valid_owner_cid(cand):
            raise ValueError(f"authorized_cid non valido o default_* vietato: {raw!r}")
        if cand not in out:
            out.append(cand)
    return out


def _validate_claim_ttl(claim_ttl_sec: float) -> float:
    if isinstance(claim_ttl_sec, bool):
        raise ValueError(f"claim_ttl_sec non valido: {claim_ttl_sec!r}")
    ttl = float(claim_ttl_sec)
    if not math.isfinite(ttl) or ttl <= 0.0 or ttl > _MAX_CLAIM_TTL_SEC:
        raise ValueError(f"claim_ttl_sec fuori range (0, {_MAX_CLAIM_TTL_SEC}]: {claim_ttl_sec!r}")
    return ttl


def _is_lane_expired(rec: Mapping[str, Any], now_ts: float) -> bool:
    vals = []
    for key in ("expires_at", "claim_expires_at"):
        raw = rec.get(key)
        if raw is not None and not isinstance(raw, bool):
            try:
                num = float(raw)
                if math.isfinite(num):
                    vals.append(num)
            except (TypeError, ValueError):
                pass
    return now_ts > (min(vals) if vals else 0.0)


def _is_cid_authorized(rec: Mapping[str, Any], clean_cid: str) -> bool:
    return (
        rec.get("owner_cid") == clean_cid
        or clean_cid in (rec.get("authorized_cids") or ())
        or clean_cid in (rec.get("child_cids") or ())
    )


def _append_authorized_child(rec: Dict[str, Any], clean_child: str) -> None:
    auth_list = list(rec.get("authorized_cids") or [])
    if clean_child not in auth_list:
        auth_list.append(clean_child)
    rec["authorized_cids"] = auth_list
    child_list = list(rec.get("child_cids") or [])
    if clean_child != rec.get("owner_cid") and clean_child not in child_list:
        child_list.append(clean_child)
    rec["child_cids"] = child_list


def _resolve_base_repo_seq(repo_root: Union[str, Path], base_repo_seq: Any) -> int:
    """Risolve base_repo_seq da commit_train_store PRIMA di acquisire NK_LaneRegistry."""
    if isinstance(base_repo_seq, bool):
        raise ValueError(f"base_repo_seq non valido: {base_repo_seq!r}")
    if base_repo_seq is None or int(base_repo_seq) == -1:
        from _internal.nk_common.commit_train_store import read_commit_train_head

        return int(read_commit_train_head(repo_root, verify_hmac=False).get("seq", 0))
    seq = int(base_repo_seq)
    if seq < -1:
        raise ValueError(f"base_repo_seq non valido: {base_repo_seq!r}")
    return seq


def _assert_no_active_foreign_owner(existing: Any, owner: str, norm_lane: str) -> None:
    if isinstance(existing, dict) and existing.get("active") is True and existing.get("owner_cid") != owner:
        raise PermissionError(f"Lane '{norm_lane}' gia attiva per owner diverso: {existing.get('owner_cid')}")


def register_lane(
    repo_root: Union[str, Path],
    lane_id: str,
    owner_cid: str,
    *,
    parent_cid: Optional[str] = None,
    authorized_cids: Sequence[str] = (),
    claim_ttl_sec: float = _MAX_CLAIM_TTL_SEC,
    base_repo_seq: int = -1,
    declared_write_set: Sequence[str] = (),
) -> Dict[str, Any]:
    """Registra una lane con owner_cid, parent_cid, auto-bind seq e Claim Secret >=128-bit."""
    norm_lane = validate_lane_id(lane_id)
    if not is_valid_owner_cid(owner_cid):
        raise ValueError(f"owner_cid non valido o default_* vietato: {owner_cid!r}")
    owner = owner_cid.strip()
    eff_parent = owner if parent_cid is None else parent_cid.strip()
    if not is_valid_owner_cid(eff_parent):
        raise ValueError(f"parent_cid non valido o default_* vietato: {parent_cid!r}")
    ttl, auth_cids = _validate_claim_ttl(claim_ttl_sec), _validate_authorized_cids(authorized_cids, owner)
    resolved_seq = _resolve_base_repo_seq(repo_root, base_repo_seq)
    claim_secret = secrets.token_hex(16)
    secret_sha = hashlib.sha256(claim_secret.encode("ascii")).hexdigest()
    reg_path = resolve_lane_registry_path(repo_root)
    with _registry_mutex(repo_root):
        data = _load_registry_unlocked(reg_path)
        now_ts = time.time()
        _assert_no_active_foreign_owner(data["lanes"].get(norm_lane), owner, norm_lane)
        record: Dict[str, Any] = {
            "lane_id": norm_lane, "owner_cid": owner, "parent_cid": eff_parent,
            "authorized_cids": auth_cids, "child_cids": [c for c in auth_cids if c != owner],
            "claimed_by": None, "claim_secret_sha256": secret_sha,
            "claim_expires_at": now_ts + ttl, "expires_at": now_ts + ttl, "heartbeat_at": now_ts,
            "base_repo_seq": resolved_seq,
            "declared_write_set": sorted({str(p) for p in declared_write_set if str(p).strip()}),
            "active": True, "created_at": now_ts,
        }
        data["lanes"][norm_lane] = record
        _save_registry_unlocked(reg_path, data)
    return {**record, "claim_secret": claim_secret}


def _verify_claim_preconditions(
    rec: Any, norm_lane: str, parent_cid: Optional[str], claim_secret: str
) -> None:
    if not isinstance(rec, dict) or rec.get("active") is not True:
        raise PermissionError(f"Lane '{norm_lane}' non registrata o inattiva.")
    stored_parent = rec.get("parent_cid")
    if not is_valid_owner_cid(stored_parent):
        raise PermissionError(f"Record lane '{norm_lane}' privo di parent_cid valido.")
    if parent_cid is not None and parent_cid.strip() != stored_parent:
        raise PermissionError(f"parent_cid mismatch su lane '{norm_lane}'.")
    stored_hash = str(rec.get("claim_secret_sha256") or "")
    if len(stored_hash) != 64 or rec.get("claimed_by"):
        raise PermissionError(f"Claim secret gia consumato o non valido per lane '{norm_lane}'.")
    if _is_lane_expired(rec, time.time()):
        raise TimeoutError(f"Claim TTL scaduto per lane '{norm_lane}'.")
    cand_hash = hashlib.sha256(claim_secret.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(stored_hash, cand_hash):
        raise PermissionError(f"Claim secret non valido per lane '{norm_lane}'.")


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
        rec["claimed_by"] = clean_child
        rec["claim_secret_sha256"] = ""
        rec["claimed_at"] = time.time()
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
            raise TimeoutError(f"Claim TTL scaduto per lane '{norm_lane}'.")
        _append_authorized_child(rec, clean_child)
        _save_registry_unlocked(reg_path, data)
        return dict(rec)


def refresh_lane_claim(
    repo_root: Union[str, Path],
    lane_id: str,
    conv_id: str,
    *,
    claim_ttl_sec: float = _MAX_CLAIM_TTL_SEC,
    claim_secret: Optional[str] = None,
    claim_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Estende expires_at e aggiorna heartbeat per owner, child autorizzato o token valido."""
    norm_lane = validate_lane_id(lane_id)
    if not is_valid_owner_cid(conv_id):
        raise ValueError(f"conv_id non valido o default_* vietato: {conv_id!r}")
    ttl, clean_cid = _validate_claim_ttl(claim_ttl_sec), conv_id.strip()
    raw_token = claim_token if claim_token is not None else claim_secret
    reg_path = resolve_lane_registry_path(repo_root)
    with _registry_mutex(repo_root):
        data = _load_registry_unlocked(reg_path)
        rec = data["lanes"].get(norm_lane)
        if not isinstance(rec, dict) or rec.get("active") is not True:
            raise PermissionError(f"Lane '{norm_lane}' non registrata o inattiva.")
        now_ts = time.time()
        if _is_lane_expired(rec, now_ts):
            raise TimeoutError(f"Claim TTL scaduto per lane '{norm_lane}'.")
        is_auth = _is_cid_authorized(rec, clean_cid)
        stored_hash = str(rec.get("claim_secret_sha256") or "")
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
        rec["claim_expires_at"] = rec["expires_at"] = now_ts + ttl
        rec["heartbeat_at"] = now_ts
        rec["last_heartbeat_by"] = clean_cid
        _save_registry_unlocked(reg_path, data)
        return dict(rec)


def _evaluate_lane_access(rec: Any, clean_cid: str) -> Tuple[bool, str]:
    if not isinstance(rec, dict) or rec.get("active") is not True:
        return False, "lane_not_registered"
    if rec.get("owner_cid") == clean_cid:
        return True, "owner"
    if clean_cid in (rec.get("authorized_cids") or ()) or clean_cid in (rec.get("child_cids") or ()):
        return True, "authorized_child"
    return False, "foreign_cid_denied"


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
    reg_path = resolve_lane_registry_path(repo_root)
    with _registry_mutex(repo_root):
        data = _load_registry_unlocked(reg_path)
        return _evaluate_lane_access(data["lanes"].get(norm_lane), clean_cid)


def release_lane(
    repo_root: Union[str, Path], lane_id: str, conv_id: Optional[str], *, force: bool = False
) -> bool:
    """Chiude e rimuove il record della lane se autorizzato o force=True."""
    norm_lane = validate_lane_id(lane_id)
    reg_path = resolve_lane_registry_path(repo_root)
    with _registry_mutex(repo_root):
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
        _save_registry_unlocked(reg_path, data)
        return True


def _redact_lane_record(rec: Mapping[str, Any]) -> Dict[str, Any]:
    out = dict(rec)
    orig_owner = str(out.get("owner_cid") or "")
    out["owner_cid"] = "<redacted>"
    if out.get("parent_cid") == orig_owner and orig_owner:
        out["parent_cid"] = "<redacted>"
    if isinstance(out.get("authorized_cids"), list):
        out["authorized_cids"] = ["<redacted>" if c == orig_owner else c for c in out["authorized_cids"]]
    if out.get("last_heartbeat_by") == orig_owner and orig_owner:
        out["last_heartbeat_by"] = "<redacted>"
    return out


def list_active_lanes(
    repo_root: Union[str, Path], *, redact_owner: bool = True
) -> Dict[str, Dict[str, Any]]:
    """Restituisce mappa delle lane attive redigendo owner_cid di default."""
    reg_path = resolve_lane_registry_path(repo_root)
    with _registry_mutex(repo_root):
        data = _load_registry_unlocked(reg_path)
        return {
            k: (_redact_lane_record(v) if redact_owner else dict(v))
            for k, v in data.get("lanes", {}).items()
            if isinstance(v, dict) and v.get("active") is True
        }
