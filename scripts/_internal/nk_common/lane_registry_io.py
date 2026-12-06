# -*- coding: utf-8 -*-
"""Helper I/O, validazione e redazione pure-stdlib per lane_registry."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, ensure_nvme_local_dir
from _internal.nk_common.report_signing import ensure_report_signing_hmac_key
from _internal.nk_common.staging_manifest import canonical_json_bytes, is_reparse_entry
from _internal.nk_common.win32_mutex import repo_path_hash12

_CID_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
_MAX_CLAIM_TTL_SEC = 120.0
_DEFAULT_LEASE_TTL_SEC = 7200.0
_MAX_LEASE_TTL_SEC = 14400.0


def is_valid_owner_cid(cid: Optional[str]) -> bool:
    """Valida un conversation_id escludendo sentinelle default, default_* e auto (SEC-F1)."""
    if not isinstance(cid, str):
        return False
    clean = cid.strip()
    if not (1 <= len(clean) <= 64) or any(ch not in _CID_CHARS for ch in clean):
        return False
    low = clean.lower()
    return low not in ("auto", "default") and not low.startswith("default_")


def _parallel_root(*, create_dir: bool = True) -> Path:
    """Risolve la root NVMe parallela da NK_PARALLEL_DIR o %TEMP%/nk_parallel senza reparse."""
    if "NK_PARALLEL_DIR" in os.environ:
        raw = os.environ["NK_PARALLEL_DIR"].strip()
        if not raw or "\x00" in raw:
            raise ValueError("NK_PARALLEL_DIR non puo essere vuoto.")
        cand = Path(raw).expanduser()
        for anc in (cand, *cand.parents):
            if is_reparse_entry(anc):
                raise OSError(f"Reparse point vietato su NK_PARALLEL_DIR: {anc}")
        return ensure_nvme_local_dir(cand, "nk_parallel", create_dir=create_dir)
    return ensure_nvme_local_dir(Path(tempfile.gettempdir()) / "nk_parallel", "nk_parallel", create_dir=create_dir)


def resolve_lane_registry_path(repo_root: Union[str, Path], *, create_dir: bool = True) -> Path:
    """Restituisce il percorso NVMe sicuro per lane_registry.json del repository."""
    repo_dir = _parallel_root(create_dir=create_dir) / repo_path_hash12(Path(repo_root).resolve())
    if is_reparse_entry(repo_dir):
        raise OSError(f"Reparse point vietato su directory lane_registry: {repo_dir}")
    if create_dir:
        repo_dir.mkdir(parents=True, exist_ok=True)
    return repo_dir / "lane_registry.json"


def _registry_mutex(repo_root: Union[str, Path]) -> FailClosedNamedMutex:
    return FailClosedNamedMutex(f"Local\\NK_LaneRegistry_{repo_path_hash12(Path(repo_root).resolve())}", wait_ms=3000)


def _compute_registry_hmac(version: Any, lanes: Mapping[str, Any]) -> str:
    """Calcola HMAC-SHA256 domain-separated sul contenuto canonico di lane_registry."""
    key_path = ensure_report_signing_hmac_key()
    if is_reparse_entry(key_path) or not key_path.is_file():
        raise PermissionError("Chiave HMAC lane_registry assente o non valida.")
    key_bytes = key_path.read_bytes().strip()
    if not key_bytes:
        raise PermissionError("Chiave HMAC lane_registry vuota.")
    msg = b"nk-lane-registry-v1:" + canonical_json_bytes({"version": int(version or 1), "lanes": dict(lanes)})
    return hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()


def _verify_registry_hmac_if_needed(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Verifica HMAC fail-closed su qualsiasi lane_registry.json letto da disco."""
    lanes = raw["lanes"]
    sig = str(raw.get("registry_hmac") or "").strip().lower()
    exp = _compute_registry_hmac(raw.get("version", 1), lanes)
    if len(sig) != 64 or not hmac.compare_digest(sig, exp):
        raise PermissionError("Integrita HMAC lane_registry compromessa.")
    return raw


def _load_registry_unlocked(reg_path: Path) -> Dict[str, Any]:
    if is_reparse_entry(reg_path):
        raise OSError(f"Reparse point vietato su {reg_path}")
    if not reg_path.is_file():
        return {"version": 1, "lanes": {}}
    raw = json.loads(reg_path.read_text(encoding="utf-8"))
    if not (isinstance(raw, dict) and isinstance(raw.get("lanes"), dict)):
        raise PermissionError("Integrita HMAC lane_registry compromessa.")
    return _verify_registry_hmac_if_needed(raw)


def _save_registry_unlocked(reg_path: Path, data: Dict[str, Any]) -> None:
    payload: Dict[str, Any] = {
        "version": int(data.get("version") or 1),
        "lanes": dict(data.get("lanes") or {}),
    }
    payload["registry_hmac"] = _compute_registry_hmac(payload["version"], payload["lanes"])
    ok, err = atomic_write_json(
        reg_path, payload, indent=2, ensure_ascii=False, ensure_parent=True,
        fsync_data=True, reparse_check=is_reparse_entry,
    )
    if not ok:
        raise OSError(f"Salvataggio atomico lane_registry fallito: {err}")


def _resolve_existing_registry_path(repo_root: Union[str, Path]) -> Optional[Path]:
    reg_path = resolve_lane_registry_path(repo_root, create_dir=False)
    if is_reparse_entry(reg_path):
        raise OSError(f"Reparse point vietato su {reg_path}")
    return reg_path if reg_path.is_file() else None


def _save_or_prune_registry(reg_path: Path, data: Dict[str, Any]) -> None:
    if not data["lanes"]:
        try:
            reg_path.unlink(missing_ok=True)
            reg_path.parent.rmdir()
        except OSError:
            pass
    else:
        _save_registry_unlocked(reg_path, data)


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


def _validate_lease_ttl(lease_ttl_sec: float) -> float:
    if isinstance(lease_ttl_sec, bool):
        raise ValueError(f"lease_ttl_sec non valido: {lease_ttl_sec!r}")
    ttl = float(lease_ttl_sec)
    if not math.isfinite(ttl) or ttl <= 0.0 or ttl > _MAX_LEASE_TTL_SEC:
        raise ValueError(f"lease_ttl_sec fuori range (0, {_MAX_LEASE_TTL_SEC}]: {lease_ttl_sec!r}")
    return ttl


def _first_finite_timestamp(rec: Mapping[str, Any], keys: Sequence[str]) -> Optional[float]:
    for key in keys:
        raw = rec.get(key)
        if raw is not None and not isinstance(raw, bool):
            try:
                num = float(raw)
                if math.isfinite(num):
                    return num
            except (TypeError, ValueError):
                pass
    return None


def _is_claim_expired(rec: Mapping[str, Any], now_ts: float) -> bool:
    exp = _first_finite_timestamp(rec, ("claim_expires_at", "expires_at"))
    return True if exp is None else (now_ts > exp)


def _is_lane_expired(rec: Mapping[str, Any], now_ts: float) -> bool:
    exp = _first_finite_timestamp(rec, ("lease_expires_at", "expires_at", "claim_expires_at"))
    return True if exp is None else (now_ts > exp)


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

        return int(read_commit_train_head(repo_root, verify_hmac=True).get("seq", 0))
    seq = int(base_repo_seq)
    if seq < -1:
        raise ValueError(f"base_repo_seq non valido: {base_repo_seq!r}")
    return seq


def _assert_no_active_foreign_owner(
    existing: Any, owner: str, norm_lane: str, now_ts: Optional[float] = None
) -> None:
    eff_now = time.time() if now_ts is None else now_ts
    if isinstance(existing, dict) and existing.get("active") is True and not _is_lane_expired(existing, eff_now) and existing.get("owner_cid") != owner:
        raise PermissionError(f"Lane '{norm_lane}' gia attiva per owner diverso: {existing.get('owner_cid')}")


def _verify_claim_preconditions(rec: Any, norm_lane: str, parent_cid: Optional[str], claim_secret: str) -> None:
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
    if _is_claim_expired(rec, time.time()):
        raise TimeoutError(f"Claim TTL scaduto per lane '{norm_lane}'.")
    if not hmac.compare_digest(stored_hash, hashlib.sha256(claim_secret.encode("utf-8")).hexdigest()):
        raise PermissionError(f"Claim secret non valido per lane '{norm_lane}'.")


def _evaluate_lane_access(rec: Any, clean_cid: str, now_ts: Optional[float] = None) -> Tuple[bool, str]:
    if not isinstance(rec, dict) or rec.get("active") is not True:
        return False, "lane_not_registered"
    eff_now = time.time() if now_ts is None else now_ts
    if _is_lane_expired(rec, eff_now):
        return False, "lane_expired"
    if rec.get("owner_cid") == clean_cid:
        return True, "owner"
    if clean_cid in (rec.get("authorized_cids") or ()) or clean_cid in (rec.get("child_cids") or ()):
        return True, "authorized_child"
    return False, "foreign_cid_denied"


def _redact_lane_record(rec: Mapping[str, Any]) -> Dict[str, Any]:
    """Redige tutti gli identificativi sessione e segreti da un record lane."""
    out = dict(rec)
    out["owner_cid"] = "<redacted>"
    if out.get("parent_cid"):
        out["parent_cid"] = "<redacted>"
    if out.get("last_heartbeat_by"):
        out["last_heartbeat_by"] = "<redacted>"
    if out.get("claimed_by"):
        out["claimed_by"] = "<redacted>"
    if isinstance(out.get("authorized_cids"), list):
        out["authorized_cids"] = ["<redacted>" for _ in out["authorized_cids"]]
    if isinstance(out.get("child_cids"), list):
        out["child_cids"] = ["<redacted>" for _ in out["child_cids"]]
    out.pop("claim_secret", None)
    if out.get("claim_secret_sha256"):
        out["claim_secret_sha256"] = "<redacted>"
    return out
