# [ROLE]: NVMe lane ownership registry with off-path claim secret and HMAC persistence.
"""Registro NVMe ownership delle lane con Claim Secret >=128-bit off-path e
I/O HMAC (pure stdlib).
"""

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
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import ensure_report_signing_hmac_key
from _internal.nk_common.io import atomic_write_json, canonical_json_bytes, is_reparse_entry
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    ensure_nvme_local_dir,
    repo_path_hash12,
)
from _internal.nk_common.paths import _CID_CHARS, is_valid_owner_cid, validate_lane_id  # noqa: F401

_MAX_CLAIM_TTL_SEC = 120.0
_DEFAULT_LEASE_TTL_SEC = 7200.0
_MAX_LEASE_TTL_SEC = 14400.0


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
    return ensure_nvme_local_dir(
        Path(tempfile.gettempdir()) / "nk_parallel", "nk_parallel", create_dir=create_dir
    )


def resolve_lane_registry_path(repo_root: Union[str, Path], *, create_dir: bool = True) -> Path:
    """Restituisce il percorso NVMe sicuro per lane_registry.json del repository."""
    repo_dir = _parallel_root(create_dir=create_dir) / repo_path_hash12(Path(repo_root).resolve())
    if is_reparse_entry(repo_dir):
        raise OSError(f"Reparse point vietato su directory lane_registry: {repo_dir}")
    if create_dir:
        repo_dir.mkdir(parents=True, exist_ok=True)
    return repo_dir / "lane_registry.json"


def _registry_mutex(repo_root: Union[str, Path]) -> FailClosedNamedMutex:
    return FailClosedNamedMutex(
        f"Local\\NK_LaneRegistry_{repo_path_hash12(Path(repo_root).resolve())}", wait_ms=3000
    )


def _compute_registry_hmac(
    version: Any, lanes: Mapping[str, Any], *, repo_root: Optional[Union[str, Path]] = None
) -> str:
    """Calcola HMAC-SHA256 domain-separated sul contenuto canonico di lane_registry."""
    key_path = ensure_report_signing_hmac_key(repo_root=repo_root)
    if is_reparse_entry(key_path) or not key_path.is_file():
        raise PermissionError("Chiave HMAC lane_registry assente o non valida.")
    key_bytes = key_path.read_bytes().strip()
    if not key_bytes:
        raise PermissionError("Chiave HMAC lane_registry vuota.")
    msg = b"nk-lane-registry-v1:" + canonical_json_bytes(
        {"version": int(version or 1), "lanes": dict(lanes)}
    )
    return hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()


def _verify_registry_hmac_if_needed(
    raw: Dict[str, Any], *, repo_root: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Verifica HMAC fail-closed su qualsiasi lane_registry.json letto da disco."""
    lanes = raw["lanes"]
    sig = str(raw.get("registry_hmac") or "").strip().lower()
    exp = _compute_registry_hmac(raw.get("version", 1), lanes, repo_root=repo_root)
    if len(sig) != 64 or not hmac.compare_digest(sig, exp):
        raise PermissionError("Integrita HMAC lane_registry compromessa.")
    return raw


def _load_registry_unlocked(
    reg_path: Path, *, repo_root: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    if is_reparse_entry(reg_path):
        raise OSError(f"Reparse point vietato su {reg_path}")
    if not reg_path.is_file():
        return {"version": 1, "lanes": {}}
    raw = json.loads(reg_path.read_text(encoding="utf-8"))
    if not (isinstance(raw, dict) and isinstance(raw.get("lanes"), dict)):
        raise PermissionError("Integrita HMAC lane_registry compromessa.")
    return _verify_registry_hmac_if_needed(raw, repo_root=repo_root)


def _save_registry_unlocked(
    reg_path: Path, data: Dict[str, Any], *, repo_root: Optional[Union[str, Path]] = None
) -> None:
    payload: Dict[str, Any] = {
        "version": int(data.get("version") or 1),
        "lanes": dict(data.get("lanes") or {}),
    }
    payload["registry_hmac"] = _compute_registry_hmac(
        payload["version"], payload["lanes"], repo_root=repo_root
    )
    ok, err = atomic_write_json(
        reg_path,
        payload,
        indent=2,
        ensure_ascii=False,
        ensure_parent=True,
        fsync_data=True,
        reparse_check=is_reparse_entry,
    )
    if not ok:
        raise OSError(f"Salvataggio atomico lane_registry fallito: {err}")


def _resolve_existing_registry_path(repo_root: Union[str, Path]) -> Optional[Path]:
    reg_path = resolve_lane_registry_path(repo_root, create_dir=False)
    if is_reparse_entry(reg_path):
        raise OSError(f"Reparse point vietato su {reg_path}")
    return reg_path if reg_path.is_file() else None


def _save_or_prune_registry(
    reg_path: Path, data: Dict[str, Any], *, repo_root: Optional[Union[str, Path]] = None
) -> None:
    if not data["lanes"]:
        try:
            reg_path.unlink(missing_ok=True)
            reg_path.parent.rmdir()
        except OSError:
            pass
    else:
        _save_registry_unlocked(reg_path, data, repo_root=repo_root)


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
    if (
        isinstance(existing, dict)
        and existing.get("active") is True
        and not _is_lane_expired(existing, eff_now)
        and existing.get("owner_cid") != owner
    ):
        raise PermissionError(
            f"Lane '{norm_lane}' gia attiva per owner diverso: {existing.get('owner_cid')}"
        )


def _resolve_claim_now_ts(now_ts: Optional[float]) -> float:
    return time.time() if now_ts is None else now_ts


def _verify_claim_preconditions(
    rec: Any,
    norm_lane: str,
    parent_cid: Optional[str],
    claim_secret: str,
    *,
    now_ts: Optional[float] = None,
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
    if _is_claim_expired(rec, _resolve_claim_now_ts(now_ts)):
        raise TimeoutError(f"Claim TTL scaduto per lane '{norm_lane}'.")
    if not hmac.compare_digest(
        stored_hash, hashlib.sha256(claim_secret.encode("utf-8")).hexdigest()
    ):
        raise PermissionError(f"Claim secret non valido per lane '{norm_lane}'.")


def _evaluate_lane_access(
    rec: Any, clean_cid: str, now_ts: Optional[float] = None
) -> Tuple[bool, str]:
    if not isinstance(rec, dict) or rec.get("active") is not True:
        return False, "lane_not_registered"
    eff_now = time.time() if now_ts is None else now_ts
    if _is_lane_expired(rec, eff_now):
        return False, "lane_expired"
    if rec.get("owner_cid") == clean_cid:
        return True, "owner"
    if clean_cid in (rec.get("authorized_cids") or ()) or clean_cid in (
        rec.get("child_cids") or ()
    ):
        return True, "authorized_child"
    return False, "foreign_cid_denied"


def _redact_lane_record(rec: Mapping[str, Any]) -> Dict[str, Any]:
    """Redige tutti gli identificativi sessione e segreti da un record lane."""
    out = dict(rec)
    out["owner_cid"] = "<redacted>"
    for k in ("parent_cid", "last_heartbeat_by", "claimed_by", "claim_secret_sha256"):
        if out.get(k):
            out[k] = "<redacted>"
    for k in ("authorized_cids", "child_cids"):
        if isinstance(out.get(k), list):
            out[k] = ["<redacted>" for _ in out[k]]
    out.pop("claim_secret", None)
    return out


def _merge_preserved_children(
    existing: Any, owner: str, auth_cids: List[str], preserve_children: bool
) -> List[str]:
    merged = list(auth_cids)
    if (
        not preserve_children
        or not isinstance(existing, dict)
        or existing.get("owner_cid") != owner
    ):
        return merged
    for raw_cid in existing.get("authorized_cids") or ():
        clean_cid = str(raw_cid or "").strip()
        if is_valid_owner_cid(clean_cid) and clean_cid not in merged:
            merged.append(clean_cid)
    return merged


def _build_lane_record(
    norm_lane: str,
    owner: str,
    eff_parent: str,
    eff_auth: List[str],
    secret_sha: str,
    now_ts: float,
    ttl: float,
    lease_ttl: float,
    resolved_seq: int,
    declared_write_set: Sequence[str],
) -> Dict[str, Any]:
    return {
        "lane_id": norm_lane,
        "owner_cid": owner,
        "parent_cid": eff_parent,
        "authorized_cids": eff_auth,
        "child_cids": [c for c in eff_auth if c != owner],
        "claimed_by": None,
        "claim_secret_sha256": secret_sha,
        "claim_expires_at": now_ts + ttl,
        "lease_expires_at": now_ts + lease_ttl,
        "expires_at": now_ts + lease_ttl,
        "heartbeat_at": now_ts,
        "base_repo_seq": resolved_seq,
        "declared_write_set": sorted({str(p) for p in declared_write_set if str(p).strip()}),
        "active": True,
        "created_at": now_ts,
    }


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
    preserve_children: bool = False,
    clock_fn: Optional[Callable[[], float]] = None,
) -> Dict[str, Any]:
    """Registra una lane con owner_cid, claim TTL breve (<=120s) e lease operativo."""
    norm_lane = validate_lane_id(lane_id)
    if not is_valid_owner_cid(owner_cid):
        raise ValueError(f"owner_cid non valido o default_* vietato: {owner_cid!r}")
    owner = owner_cid.strip()
    eff_parent = owner if parent_cid is None else parent_cid.strip()
    if not is_valid_owner_cid(eff_parent):
        raise ValueError(f"parent_cid non valido o default_* vietato: {parent_cid!r}")
    ttl, lease_ttl = _validate_claim_ttl(claim_ttl_sec), _validate_lease_ttl(lease_ttl_sec)
    auth_cids = _validate_authorized_cids(authorized_cids, owner)
    resolved_seq = _resolve_base_repo_seq(repo_root, base_repo_seq)
    claim_secret = secrets.token_hex(16)
    secret_sha = hashlib.sha256(claim_secret.encode("ascii")).hexdigest()
    reg_path = resolve_lane_registry_path(repo_root)
    with _registry_mutex(repo_root):
        data, now_ts = (
            _load_registry_unlocked(reg_path, repo_root=repo_root),
            (clock_fn or time.time)(),
        )
        existing = data["lanes"].get(norm_lane)
        _assert_no_active_foreign_owner(existing, owner, norm_lane, now_ts=now_ts)
        eff_auth = _merge_preserved_children(existing, owner, auth_cids, preserve_children)
        record = _build_lane_record(
            norm_lane,
            owner,
            eff_parent,
            eff_auth,
            secret_sha,
            now_ts,
            ttl,
            lease_ttl,
            resolved_seq,
            declared_write_set,
        )
        data["lanes"][norm_lane] = record
        _save_registry_unlocked(reg_path, data, repo_root=repo_root)
    return {**record, "claim_secret": claim_secret}


def refresh_owner_lanes_lease(
    repo_root: Union[str, Path],
    owner_cid: str,
    *,
    lease_ttl_sec: float = _DEFAULT_LEASE_TTL_SEC,
    clock_fn: Optional[Callable[[], float]] = None,
) -> int:
    """Estende lease_expires_at su tutte le lane attive di owner_cid o parent_cid preservando
    child_cids.
    """
    if not is_valid_owner_cid(owner_cid):
        raise ValueError(f"owner_cid non valido o default_* vietato: {owner_cid!r}")
    clean_owner, ttl = owner_cid.strip(), _validate_lease_ttl(lease_ttl_sec)
    if (reg_path := _resolve_existing_registry_path(repo_root)) is None:
        return 0
    with _registry_mutex(repo_root):
        data, now_ts = (
            _load_registry_unlocked(reg_path, repo_root=repo_root),
            (clock_fn or time.time)(),
        )
        new_exp, refreshed = now_ts + ttl, 0
        for rec in data.get("lanes", {}).values():
            if (
                isinstance(rec, dict)
                and rec.get("active") is True
                and clean_owner in (rec.get("owner_cid"), rec.get("parent_cid"))
            ):
                rec["lease_expires_at"] = rec["expires_at"] = new_exp
                rec["heartbeat_at"] = now_ts
                refreshed += 1
        if refreshed > 0:
            _save_registry_unlocked(reg_path, data, repo_root=repo_root)
        return refreshed


def claim_lane(
    repo_root: Union[str, Path],
    lane_id: str,
    child_cid: str,
    claim_secret: str,
    *,
    parent_cid: Optional[str] = None,
    clock_fn: Optional[Callable[[], float]] = None,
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
        data = _load_registry_unlocked(reg_path, repo_root=repo_root)
        rec = data["lanes"].get(norm_lane)
        now_ts = (clock_fn or time.time)()
        _verify_claim_preconditions(rec, norm_lane, parent_cid, claim_secret.strip(), now_ts=now_ts)
        _append_authorized_child(rec, clean_child)
        rec["claimed_by"], rec["claim_secret_sha256"], rec["claimed_at"] = clean_child, "", now_ts
        _save_registry_unlocked(reg_path, data, repo_root=repo_root)
        return dict(rec)


def authorize_lane_child(
    repo_root: Union[str, Path],
    lane_id: str,
    owner_cid: str,
    child_cid: str,
    *,
    clock_fn: Optional[Callable[[], float]] = None,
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
        data = _load_registry_unlocked(reg_path, repo_root=repo_root)
        rec = data["lanes"].get(norm_lane)
        if not isinstance(rec, dict) or rec.get("active") is not True:
            raise PermissionError(f"Lane '{norm_lane}' non registrata o inattiva.")
        if rec.get("owner_cid") != clean_owner:
            raise PermissionError(f"CID '{clean_owner}' non possiede la lane '{norm_lane}'.")
        if _is_lane_expired(rec, (clock_fn or time.time)()):
            raise TimeoutError(f"Lease TTL scaduto per lane '{norm_lane}'.")
        _append_authorized_child(rec, clean_child)
        _save_registry_unlocked(reg_path, data, repo_root=repo_root)
        return dict(rec)


def _authorize_claim_refresh(
    rec: Mapping[str, Any], norm_lane: str, clean_cid: str, raw_token: Optional[str]
) -> None:
    is_auth, stored_hash = (
        _is_cid_authorized(rec, clean_cid),
        str(rec.get("claim_secret_sha256") or ""),
    )
    if raw_token is not None:
        clean_tok = str(raw_token).strip()
        if not clean_tok:
            raise ValueError("claim_token vuoto non consentito.")
        if len(stored_hash) != 64:
            raise PermissionError(f"Claim token non verificabile per lane '{norm_lane}'.")
        if not hmac.compare_digest(
            stored_hash, hashlib.sha256(clean_tok.encode("utf-8")).hexdigest()
        ):
            raise PermissionError(f"Claim token non valido per lane '{norm_lane}'.")
    elif not is_auth:
        raise PermissionError(f"CID '{clean_cid}' non autorizzato su lane '{norm_lane}'.")


def refresh_lane_claim(
    repo_root: Union[str, Path],
    lane_id: str,
    conv_id: str,
    *,
    claim_ttl_sec: float = _MAX_CLAIM_TTL_SEC,
    lease_ttl_sec: float = _DEFAULT_LEASE_TTL_SEC,
    claim_secret: Optional[str] = None,
    claim_token: Optional[str] = None,
    clock_fn: Optional[Callable[[], float]] = None,
) -> Dict[str, Any]:
    """Estende claim_expires_at, lease_expires_at e aggiorna heartbeat finche il lease e attivo."""
    norm_lane, clean_cid = validate_lane_id(lane_id), str(conv_id or "").strip()
    if not clean_cid or not is_valid_owner_cid(clean_cid):
        raise ValueError(f"conv_id non valido o default_* vietato: {conv_id!r}")
    ttl, lease_ttl = _validate_claim_ttl(claim_ttl_sec), _validate_lease_ttl(lease_ttl_sec)
    raw_token = claim_token if claim_token is not None else claim_secret
    reg_path = resolve_lane_registry_path(repo_root)
    with _registry_mutex(repo_root):
        data = _load_registry_unlocked(reg_path, repo_root=repo_root)
        rec = data["lanes"].get(norm_lane)
        if not isinstance(rec, dict) or rec.get("active") is not True:
            raise PermissionError(f"Lane '{norm_lane}' non registrata o inattiva.")
        now_ts = (clock_fn or time.time)()
        if _is_lane_expired(rec, now_ts):
            raise TimeoutError(f"Lease TTL scaduto per lane '{norm_lane}'.")
        _authorize_claim_refresh(rec, norm_lane, clean_cid, raw_token)
        rec["claim_expires_at"] = now_ts + ttl
        rec["lease_expires_at"] = rec["expires_at"] = now_ts + lease_ttl
        rec["heartbeat_at"], rec["last_heartbeat_by"] = now_ts, clean_cid
        _save_registry_unlocked(reg_path, data, repo_root=repo_root)
        return dict(rec)


def _has_verified_transcript_provenance(
    repo_root: Union[str, Path], owner_cid: str, transcript_path: Union[str, Path]
) -> bool:
    if not owner_cid:
        return False
    from _internal.nk_common.transcript_guards import extract_verified_parent_sender_cid

    parent_cid = extract_verified_parent_sender_cid(transcript_path)
    if not parent_cid:
        return False
    if parent_cid == owner_cid:
        return True
    from _internal.nk_common.orch_tree_reader import is_verified_teamwork_parent

    return is_verified_teamwork_parent(repo_root, parent_cid, owner_cid)


def _maybe_verify_transcript_provenance(
    repo_root: Union[str, Path],
    rec: Any,
    ok: bool,
    code: str,
    transcript_path: Optional[Union[str, Path]],
) -> Tuple[bool, str]:
    if (
        ok
        or code != "foreign_cid_denied"
        or transcript_path is None
        or not str(transcript_path).strip()
    ):
        return ok, code
    owner_cid = str(rec.get("owner_cid") or "") if isinstance(rec, dict) else ""
    if _has_verified_transcript_provenance(repo_root, owner_cid, transcript_path):
        return True, "verified_transcript_provenance"
    return ok, code


def verify_lane_access(
    repo_root: Union[str, Path],
    lane_id: str,
    conv_id: Optional[str],
    *,
    transcript_path: Optional[Union[str, Path]] = None,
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
        rec = _load_registry_unlocked(reg_path, repo_root=repo_root)["lanes"].get(norm_lane)
        ok, code = _evaluate_lane_access(rec, clean_cid)
    return _maybe_verify_transcript_provenance(repo_root, rec, ok, code, transcript_path)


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
        data = _load_registry_unlocked(reg_path, repo_root=repo_root)
        rec = data["lanes"].get(norm_lane)
        if not isinstance(rec, dict):
            return False
        if not force:
            if not conv_id or not is_valid_owner_cid(conv_id):
                raise PermissionError("release_lane rifiutata per CID non valido o default_*.")
            clean_cid = str(conv_id).strip()
            if clean_cid != rec.get("parent_cid") and not _is_cid_authorized(rec, clean_cid):
                raise PermissionError(f"CID estraneo non puo rilasciare lane '{norm_lane}'.")
        data["lanes"].pop(norm_lane, None)
        _save_or_prune_registry(reg_path, data, repo_root=repo_root)
        return True


def get_lane_record(
    root: Union[str, Path],
    lane_id: str,
    *,
    redact_owner: bool = True,
    clock_fn: Optional[Callable[[], float]] = None,
) -> Optional[Dict[str, Any]]:
    """Restituisce il record attivo di una singola lane rispettando TTL senza copiare le altre."""
    norm_lane = validate_lane_id(lane_id)
    if (reg_path := _resolve_existing_registry_path(root)) is None:
        return None
    now_ts = (clock_fn or time.time)()
    with _registry_mutex(root):
        rec = _load_registry_unlocked(reg_path, repo_root=root).get("lanes", {}).get(norm_lane)
        if (
            not isinstance(rec, dict)
            or rec.get("active") is not True
            or _is_lane_expired(rec, now_ts)
        ):
            return None
        return _redact_lane_record(rec) if redact_owner else dict(rec)


def list_active_lanes(
    repo_root: Union[str, Path],
    *,
    redact_owner: bool = True,
    clock_fn: Optional[Callable[[], float]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Restituisce mappa delle lane attive redigendo owner_cid di default."""
    if (reg_path := _resolve_existing_registry_path(repo_root)) is None:
        return {}
    now_ts = (clock_fn or time.time)()
    with _registry_mutex(repo_root):
        lanes = _load_registry_unlocked(reg_path, repo_root=repo_root).get("lanes", {})
        return {
            k: (_redact_lane_record(v) if redact_owner else dict(v))
            for k, v in lanes.items()
            if isinstance(v, dict) and v.get("active") is True and not _is_lane_expired(v, now_ts)
        }


__all__ = [
    "authorize_lane_child",
    "claim_lane",
    "get_lane_record",
    "list_active_lanes",
    "refresh_lane_claim",
    "refresh_owner_lanes_lease",
    "register_lane",
    "release_lane",
    "resolve_lane_registry_path",
    "verify_lane_access",
]
