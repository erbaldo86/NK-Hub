# -*- coding: utf-8 -*-
"""Archivio HMAC-SHA256 su NVMe locale per grant di sessione Tier B/All e record L0 (pure stdlib -S)."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import atomic_write_json, win_long_path  # noqa: F401
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, resolve_local_appdata_dir
from _internal.nk_common.report_signing import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.session_grant_validation import (
    _ALLOWED_TIER,
    _ALLOWED_TIERS,
    _BRIEF_ID_RE,
    _DEFAULT_SCOPE_PREFIXES,
    _DEFAULT_TTL_SEC,
    _GRANT_DOMAIN_PREFIX,  # noqa: F401
    _ID_RE,
    _L0_GATE_DOMAIN_PREFIX,
    _MAX_FUTURE_SKEW_SEC,  # noqa: F401
    _MAX_PROMOTIONS_CAP,
    _MAX_TTL_SEC,
    _USAGE_DOMAIN_PREFIX,  # noqa: F401
    _assert_no_reparse,
    _check_grant_fields,
    _check_grant_ttl,  # noqa: F401
    _check_usage_state,
    _compute_grant_hmac,
    _compute_usage_hmac,
    _extract_valid_grant_times,  # noqa: F401
    _is_pos_ts,  # noqa: F401
    _is_safe_scope_item,  # noqa: F401
    _normalize_safe_scope_prefixes,
    _read_strict_json_dict,
    _validate_id,
    _validate_positive_cap,
    _verify_usage_hmac_valid,  # noqa: F401
    _write_json_checked,
)
from _internal.nk_common.staging_manifest import (  # noqa: F401
    canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook,
)
from _internal.nk_common.win32_mutex import repo_path_hash12

_GRANT_KEY_MUTEX, _MUTEX_WAIT_MS = "Local\\NK_SessionGrantHmacKey", 5000


def resolve_session_grant_hmac_key_path(key_path: Optional[Union[str, Path]] = None) -> Path:
    """Risolve il percorso esterno della chiave HMAC session grant su NVMe locale."""
    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (env_p := os.environ.get("NK_SESSION_GRANT_HMAC_KEY_PATH", "").strip()):
        cand = Path(env_p).expanduser()
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "session_grant_hmac.key"
    _assert_no_reparse((cand.parent, cand))
    return cand.resolve()


def ensure_session_grant_hmac_key(key_path: Optional[Union[str, Path]] = None) -> Path:
    """Crea la chiave HMAC session grant sotto Named Mutex e O_EXCL."""
    resolved = resolve_session_grant_hmac_key_path(key_path)
    with FailClosedNamedMutex(_GRANT_KEY_MUTEX, wait_ms=_MUTEX_WAIT_MS):
        _read_report_key_bytes(resolved) if resolved.exists() else _create_report_key_exclusive(resolved)
        return resolved


def resolve_grant_path(repo_root: Union[str, Path], conv_id: str) -> Path:
    """Restituisce il percorso NVMe locale del session grant verificando conv_id e reparse."""
    clean_cid = _validate_id(conv_id, "conv_id", reject_default=True)
    hub_dir = resolve_local_appdata_dir() / "nk_hub"
    repo_dir = hub_dir / "grants" / repo_path_hash12(Path(repo_root).resolve())
    grant_path = repo_dir / f"{clean_cid}.json"
    _assert_no_reparse((hub_dir, repo_dir.parent, repo_dir, grant_path))
    return grant_path


def _resolve_usage_path(repo_root: Union[str, Path], grant_id: str) -> Path:
    repo_dir = resolve_local_appdata_dir() / "nk_hub" / "grants" / repo_path_hash12(Path(repo_root).resolve())
    usage_path = repo_dir / f"grant_usage_{_validate_id(grant_id, 'grant_id')}.json"
    _assert_no_reparse((repo_dir.parent, repo_dir, usage_path))
    return usage_path


def _assert_no_active_revocation_for_reissue(resolved_repo: Path, grant_path: Path, key_bytes: bytes) -> None:
    existing = _read_strict_json_dict(grant_path)
    if existing is None or not _ID_RE.fullmatch(str(existing.get("grant_id") or "")):
        return
    ex_usage = _read_strict_json_dict(_resolve_usage_path(resolved_repo, str(existing["grant_id"])))
    if ex_usage is None:
        return
    if ex_usage.get("revoked") is not False:
        raise ValueError("Grant gia revocato: impossibile riemettere senza allow_reissue_revoked=True")
    ex_sig = ex_usage.get("hmac_sha256")
    if not is_valid_sha256_hex(ex_sig) or not hmac.compare_digest(_compute_usage_hmac(ex_usage, key_bytes), str(ex_sig).lower()):
        raise ValueError("Stato grant usage corrotto o manomesso: impossibile sovrascrivere senza allow_reissue_revoked=True")


def _persist_grant_and_usage_locked(
    resolved_repo: Path, clean_cid: str, repo_h12: str, grant_id: str,
    grant: Dict[str, Any], usage_init: Dict[str, Any], key_bytes: bytes, allow_reissue_revoked: bool,
) -> None:
    with FailClosedNamedMutex(f"Local\\NK_GrantUsage_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        grant_path = resolve_grant_path(resolved_repo, clean_cid)
        if not allow_reissue_revoked:
            _assert_no_active_revocation_for_reissue(resolved_repo, grant_path, key_bytes)
        _write_json_checked(grant_path, grant, "Scrittura session grant fallita")
        _write_json_checked(_resolve_usage_path(resolved_repo, grant_id), usage_init, "Scrittura grant usage fallita")


def _normalize_opt_brief_id(l0_brief_id: Optional[str]) -> Optional[str]:
    if l0_brief_id is None or not str(l0_brief_id).strip():
        return None
    clean_bid = str(l0_brief_id).strip()
    if not _BRIEF_ID_RE.fullmatch(clean_bid):
        raise ValueError(f"l0_brief_id non valido: {l0_brief_id!r}")
    return clean_bid


def _validate_allowed_tier(allowed_tier: str) -> str:
    eff_tier = str(allowed_tier or "").strip()
    if eff_tier not in _ALLOWED_TIERS:
        raise ValueError(f"allowed_tier non valido: {allowed_tier!r}")
    return eff_tier


def _build_signed_grant_and_usage(
    clean_cid: str, repo_h12: str, user_prompt_sha256: str, plan_sha256: str,
    clean_scopes: Sequence[str], eff_tier: str, eff_ttl: int, eff_max: int,
    clean_bid: Optional[str], key_bytes: bytes,
) -> Tuple[str, Dict[str, Any], Dict[str, Any]]:
    grant_id, now_ts = f"gr_{secrets.token_hex(12)}", time.time()
    grant: Dict[str, Any] = {
        "version": "v1", "grant_id": grant_id, "conv_id": clean_cid, "repo_hash12": repo_h12,
        "user_prompt_sha256": user_prompt_sha256.lower(), "plan_sha256": plan_sha256.lower(),
        "scope_prefixes": list(clean_scopes), "allowed_tier": eff_tier,
        "issued_at": now_ts, "ttl_sec": eff_ttl, "expires_at": now_ts + float(eff_ttl), "max_promotions": eff_max,
    }
    if clean_bid is not None:
        grant["l0_brief_id"] = clean_bid
    grant["hmac_sha256"] = _compute_grant_hmac(grant, key_bytes)
    usage_init: Dict[str, Any] = {
        "grant_id": grant_id, "conv_id": clean_cid, "repo_hash12": repo_h12,
        "used_promotions": 0, "revoked": False, "revoked_reason": None, "revoked_at": None, "last_batch_id": "",
    }
    usage_init["hmac_sha256"] = _compute_usage_hmac(usage_init, key_bytes)
    return grant_id, grant, usage_init


def issue_session_grant(
    repo_root: Union[str, Path], conv_id: str, user_prompt_sha256: str, plan_sha256: str, *,
    scope_prefixes: Sequence[str] = _DEFAULT_SCOPE_PREFIXES, ttl_sec: int = _DEFAULT_TTL_SEC,
    max_promotions: int = _MAX_PROMOTIONS_CAP, key_path: Optional[Union[str, Path]] = None,
    allow_reissue_revoked: bool = False, l0_brief_id: Optional[str] = None,
    allowed_tier: str = _ALLOWED_TIER,
) -> Dict[str, Any]:
    """Emette e firma un SessionAuthGrantV1 su NVMe locale sotto mutex."""
    clean_cid = _validate_id(conv_id, "conv_id", reject_default=True)
    if not is_valid_sha256_hex(user_prompt_sha256) or not is_valid_sha256_hex(plan_sha256):
        raise ValueError("user_prompt_sha256 e plan_sha256 devono essere SHA-256 validi")
    eff_ttl, eff_max = _validate_positive_cap(ttl_sec, _MAX_TTL_SEC, "ttl_sec"), _validate_positive_cap(max_promotions, _MAX_PROMOTIONS_CAP, "max_promotions")
    eff_tier, clean_scopes = _validate_allowed_tier(allowed_tier), _normalize_safe_scope_prefixes(scope_prefixes)
    if clean_scopes is None:
        raise ValueError("scope_prefixes non puo essere vuoto o non sicuro")
    resolved_repo = Path(repo_root).resolve()
    repo_h12, key_bytes = repo_path_hash12(resolved_repo), _read_report_key_bytes(ensure_session_grant_hmac_key(key_path))
    grant_id, grant, usage_init = _build_signed_grant_and_usage(
        clean_cid, repo_h12, user_prompt_sha256, plan_sha256, clean_scopes, eff_tier, eff_ttl, eff_max, _normalize_opt_brief_id(l0_brief_id), key_bytes,
    )
    _persist_grant_and_usage_locked(resolved_repo, clean_cid, repo_h12, grant_id, grant, usage_init, key_bytes, allow_reissue_revoked)
    return grant


def _fail_res(reason: str, conv_id: str, grant_id: str = "") -> Tuple[Dict[str, Any], None, None]:
    return ({"valid": False, "reason": reason, "conv_id": conv_id, **({"grant_id": grant_id} if grant_id else {})}, None, None)


def _verify_grant_sig_and_usage(
    resolved_repo: Path, clean_cid: str, repo_h12: str, grant: Dict[str, Any], key_path: Optional[Union[str, Path]],
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], Optional[Path]]:
    sig_hex = grant.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex):
        return _fail_res("invalid_hmac_format", clean_cid)
    try:
        key_bytes = _read_report_key_bytes(resolve_session_grant_hmac_key_path(key_path))
        usage_path = _resolve_usage_path(resolved_repo, str(grant["grant_id"]))
        usage = _read_strict_json_dict(usage_path)
    except (OSError, ValueError):
        return _fail_res("key_or_reparse_error", clean_cid)
    if not hmac.compare_digest(_compute_grant_hmac(grant, key_bytes), str(sig_hex).lower()):
        return _fail_res("hmac_mismatch", clean_cid)
    gid, max_p = str(grant["grant_id"]), int(grant["max_promotions"])
    if (u_err := _check_usage_state(usage, gid, clean_cid, repo_h12, max_p, key_bytes=key_bytes)) is not None:
        return _fail_res(u_err, clean_cid, gid if u_err in ("grant_revoked", "promotions_exhausted") else "")
    used = int(usage["used_promotions"])  # type: ignore[index]
    return {
        "valid": True, "reason": "ok", "grant_id": gid, "conv_id": clean_cid, "repo_hash12": repo_h12,
        "allowed_tier": str(grant["allowed_tier"]), "used_promotions": used, "max_promotions": max_p,
        "remaining_promotions": max_p - used, "grant": grant,
    }, usage, usage_path


def _verify_grant_unlocked(
    resolved_repo: Path, clean_cid: str, repo_h12: str, *, key_path: Optional[Union[str, Path]] = None,
    now_ts: Optional[float] = None, expected_plan_sha256: Optional[str] = None, expected_brief_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], Optional[Path]]:
    try:
        grant = _read_strict_json_dict(resolve_grant_path(resolved_repo, clean_cid))
    except OSError:
        return _fail_res("reparse_guard", clean_cid)
    if grant is None:
        return _fail_res("missing_or_invalid_grant", clean_cid)
    if (err := _check_grant_fields(grant, clean_cid, repo_h12, expected_plan_sha256, now_ts, expected_brief_id=expected_brief_id)) is not None:
        return _fail_res(err, clean_cid)
    return _verify_grant_sig_and_usage(resolved_repo, clean_cid, repo_h12, grant, key_path)


def verify_session_grant(
    repo_root: Union[str, Path], conv_id: str, *, key_path: Optional[Union[str, Path]] = None,
    now_ts: Optional[float] = None, expected_plan_sha256: Optional[str] = None, expected_brief_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Verifica fail-closed firma HMAC, binding, TTL, revoca e quota promozioni."""
    try:
        clean_cid = _validate_id(conv_id, "conv_id", reject_default=True)
    except ValueError:
        return {"valid": False, "reason": "invalid_conv_id", "conv_id": str(conv_id)}
    resolved_repo, repo_h12 = Path(repo_root).resolve(), repo_path_hash12(Path(repo_root).resolve())
    with FailClosedNamedMutex(f"Local\\NK_GrantUsage_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        return _verify_grant_unlocked(
            resolved_repo, clean_cid, repo_h12, key_path=key_path, now_ts=now_ts,
            expected_plan_sha256=expected_plan_sha256, expected_brief_id=expected_brief_id,
        )[0]


def consume_grant_promotion(
    repo_root: Union[str, Path], conv_id: str, grant_id: str, batch_id: str = "", *, key_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Consuma atomicamente 1 promozione sul grant verificato sotto Named Mutex."""
    clean_cid, clean_gid = _validate_id(conv_id, "conv_id", reject_default=True), _validate_id(grant_id, "grant_id")
    resolved_repo, repo_h12 = Path(repo_root).resolve(), repo_path_hash12(Path(repo_root).resolve())
    with FailClosedNamedMutex(f"Local\\NK_GrantUsage_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        res, usage, usage_path = _verify_grant_unlocked(resolved_repo, clean_cid, repo_h12, key_path=key_path)
        if not res.get("valid") or usage is None or usage_path is None:
            return {"consumed": False, "reason": str(res.get("reason") or "invalid_grant"), "grant_id": clean_gid}
        if res["grant_id"] != clean_gid:
            return {"consumed": False, "reason": "grant_id_mismatch", "grant_id": clean_gid}
        key_bytes = _read_report_key_bytes(resolve_session_grant_hmac_key_path(key_path))
        new_used, max_p = int(usage["used_promotions"]) + 1, int(res["max_promotions"])
        updated = {**usage, "used_promotions": new_used, "last_batch_id": str(batch_id or ""), "last_consumed_at": time.time()}
        updated["hmac_sha256"] = _compute_usage_hmac(updated, key_bytes)
        _write_json_checked(usage_path, updated, "Aggiornamento grant usage fallito")
        return {
            "consumed": True, "reason": "ok", "grant_id": clean_gid, "conv_id": clean_cid,
            "used_promotions": new_used, "max_promotions": max_p, "remaining_promotions": max_p - new_used,
            "batch_id": updated["last_batch_id"],
        }


def _verify_grant_hmac_for_revoke(grant: Dict[str, Any], clean_cid: str, repo_h12: str, key_path: Optional[Union[str, Path]]) -> Tuple[Optional[bytes], Optional[str]]:
    if (grant.get("version"), grant.get("conv_id"), grant.get("repo_hash12")) != ("v1", clean_cid, repo_h12) or grant.get("allowed_tier") not in _ALLOWED_TIERS:
        return None, "binding_or_tier_mismatch"
    sig_hex = grant.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex):
        return None, "invalid_hmac_format"
    try:
        key_bytes = _read_report_key_bytes(resolve_session_grant_hmac_key_path(key_path))
    except (OSError, ValueError):
        return None, "key_or_reparse_error"
    if not hmac.compare_digest(_compute_grant_hmac(grant, key_bytes), str(sig_hex).lower()):
        return None, "hmac_mismatch"
    return key_bytes, None


def _revoke_grant_locked(
    resolved_repo: Path, clean_cid: str, repo_h12: str, grant_path: Path,
    reason: str, key_path: Optional[Union[str, Path]],
) -> Dict[str, Any]:
    grant = _read_strict_json_dict(grant_path)
    if grant is None or not _ID_RE.fullmatch(str(grant.get("grant_id") or "")):
        return {"revoked": False, "reason": "missing_or_invalid_grant", "conv_id": clean_cid}
    key_bytes, auth_err = _verify_grant_hmac_for_revoke(grant, clean_cid, repo_h12, key_path)
    if auth_err is not None or key_bytes is None:
        return {"revoked": False, "reason": auth_err or "hmac_mismatch", "conv_id": clean_cid}
    gid = str(grant["grant_id"])
    usage_path = _resolve_usage_path(resolved_repo, gid)
    usage = _read_strict_json_dict(usage_path) or {"grant_id": gid, "conv_id": clean_cid, "repo_hash12": repo_h12, "used_promotions": 0, "last_batch_id": ""}
    clean_reason = str(reason or "user_revoked").strip() or "user_revoked"
    usage.update({"revoked": True, "revoked_reason": clean_reason, "revoked_at": time.time()})
    usage["hmac_sha256"] = _compute_usage_hmac(usage, key_bytes)
    _write_json_checked(usage_path, usage, "Revoca grant usage fallita")
    return {"revoked": True, "grant_id": gid, "conv_id": clean_cid, "reason": clean_reason}


def revoke_session_grant(repo_root: Union[str, Path], conv_id: str, reason: str = "user_revoked", *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Verifica HMAC grant e marca il session grant come revocato atomicamente sotto Named Mutex."""
    clean_cid, resolved_repo = _validate_id(conv_id, "conv_id", reject_default=True), Path(repo_root).resolve()
    repo_h12, grant_path = repo_path_hash12(resolved_repo), resolve_grant_path(resolved_repo, clean_cid)
    with FailClosedNamedMutex(f"Local\\NK_GrantUsage_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        return _revoke_grant_locked(resolved_repo, clean_cid, repo_h12, grant_path, reason, key_path)


def _l0_gate_msg(clean_cid: str, repo_h12: str, record: Mapping[str, Any]) -> Tuple[Dict[str, Any], bytes]:
    clean_rec = {k: v for k, v in record.items() if k != "l0_signature"}
    return clean_rec, _L0_GATE_DOMAIN_PREFIX + canonical_json_bytes({"conv_id": clean_cid, "repo_hash12": repo_h12, "record": clean_rec})


def sign_l0_gate_record(record: Dict[str, Any], repo_root: Union[str, Path], conv_id: str, *, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Restituisce una copia di l0_gate_<cid>.json firmata HMAC-SHA256 in pure stdlib -S."""
    clean_cid, repo_h12 = _validate_id(conv_id, "conv_id"), repo_path_hash12(Path(repo_root).resolve())
    clean_rec, msg = _l0_gate_msg(clean_cid, repo_h12, record)
    key_bytes = _read_report_key_bytes(ensure_session_grant_hmac_key(key_path))
    return {**clean_rec, "l0_signature": {"version": "v1", "conv_id": clean_cid, "repo_hash12": repo_h12, "hmac_sha256": hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()}}


def verify_l0_gate_record(record: Dict[str, Any], repo_root: Union[str, Path], conv_id: str, *, key_path: Optional[Union[str, Path]] = None) -> bool:
    """Verifica fail-closed la firma HMAC-SHA256 di l0_gate_<cid>.json in pure stdlib -S."""
    if not isinstance(record, Mapping):
        return False
    try:
        clean_cid, key_bytes = _validate_id(conv_id, "conv_id"), _read_report_key_bytes(resolve_session_grant_hmac_key_path(key_path))
    except (OSError, ValueError):
        return False
    sig, repo_h12 = record.get("l0_signature"), repo_path_hash12(Path(repo_root).resolve())
    if not isinstance(sig, Mapping) or sig.get("version") != "v1" or sig.get("conv_id") != clean_cid or sig.get("repo_hash12") != repo_h12 or not is_valid_sha256_hex(sig.get("hmac_sha256")):
        return False
    _, msg = _l0_gate_msg(clean_cid, repo_h12, record)
    return hmac.compare_digest(hmac.new(key_bytes, msg, hashlib.sha256).hexdigest(), str(sig["hmac_sha256"]).lower())
