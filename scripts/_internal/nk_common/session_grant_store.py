# [ROLE]: HMAC-SHA256 NVMe session grant store facade (issue, verify, consume, revoke, host renew).
"""Archivio HMAC-SHA256 su NVMe locale per grant Tier B/All/AutoExt, record L0 e latch Z2 differito
(pure stdlib -S).
"""

from __future__ import annotations

import hmac
import math
import secrets
import subprocess  # noqa: F401
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import _read_report_key_bytes
from _internal.nk_common.io import is_valid_sha256_hex
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    repo_path_hash12,
    resolve_local_appdata_dir,  # noqa: F401
)
from _internal.nk_common.session_grant_crypto import (  # noqa: F401
    _ALLOWED_TIER,
    _ALLOWED_TIERS,
    _BRIEF_ID_RE,
    _DEFAULT_SCOPE_PREFIXES,
    _DEFAULT_TTL_SEC,
    _EXT_AUTO_MAX_PROMOTIONS,
    _EXT_AUTO_MAX_TTL_SEC,
    _GRANT_DOMAIN_PREFIX,
    _GRANT_KEY_MUTEX,
    _ID_RE,
    _L0_GATE_DOMAIN_PREFIX,
    _MAX_FUTURE_SKEW_SEC,
    _MAX_PROMOTIONS_CAP,
    _MAX_TTL_SEC,
    _MUTEX_WAIT_MS,
    _OVERNIGHT_MAX_PROMOTIONS,
    _OVERNIGHT_MAX_TTL_SEC,
    _USAGE_DOMAIN_PREFIX,
    _assert_no_reparse,
    _check_grant_brief_id,
    _check_grant_fields,
    _check_grant_ttl,
    _check_usage_state,
    _clean_opt_brief_id,
    _compute_grant_hmac,
    _compute_usage_hmac,
    _extract_valid_grant_times,
    _fail_res,
    _grant_covers_scopes,
    _has_valid_binding_and_tier,
    _is_pos_ts,
    _is_safe_scope_item,
    _l0_gate_msg,
    _merge_extra_scopes,
    _merge_scopes_preserving_existing,
    _normalize_opt_brief_id,
    _normalize_safe_scope_prefixes,
    _read_strict_json_dict,
    _resolve_tier_caps,
    _resolve_usage_path,
    _validate_allowed_tier,
    _validate_id,
    _validate_positive_cap,
    _verify_usage_hmac_valid,
    _write_json_checked,
    ensure_session_grant_hmac_key,
    resolve_grant_path,
    resolve_session_grant_hmac_key_path,
    sign_l0_gate_record,
    verify_l0_gate_record,
)
from _internal.nk_common.session_grant_z2 import (  # noqa: F401
    _DETACHED,
    _Z2_DOMAIN,
    _assert_no_active_revocation_for_reissue,
    _deferred_z2_path,
    _flush_candidates,
    _flush_single_deferred_z2,
    _load_verified_deferred_z2,
    _persist_grant_and_usage_locked,
    _pinned_handoff_script,
    _queue_mods,
    _revoke_grant_locked,
    _spawn_deferred_z2_proc,
    _verify_grant_hmac_for_revoke,
    _verify_l0_flat_hmac,
    _verify_l0_sig_obj,
    _write_grant_and_usage_unlocked,
    flush_deferred_z2,
    record_deferred_z2_latch,
    revoke_session_grant,
    sign_l0_gate_payload,
    verify_l0_gate_hmac,
)


def _build_signed_grant_and_usage(
    clean_cid: str,
    repo_h12: str,
    user_prompt_sha256: str,
    plan_sha256: str,
    clean_scopes: Sequence[str],
    eff_tier: str,
    eff_ttl: int,
    eff_max: int,
    clean_bid: Optional[str],
    key_bytes: bytes,
) -> Tuple[str, Dict[str, Any], Dict[str, Any]]:
    grant_id, now_ts = f"gr_{secrets.token_hex(12)}", time.time()
    grant: Dict[str, Any] = {
        "version": "v1",
        "grant_id": grant_id,
        "conv_id": clean_cid,
        "repo_hash12": repo_h12,
        "user_prompt_sha256": user_prompt_sha256.lower(),
        "plan_sha256": plan_sha256.lower(),
        "scope_prefixes": list(clean_scopes),
        "allowed_tier": eff_tier,
        "issued_at": now_ts,
        "ttl_sec": eff_ttl,
        "expires_at": now_ts + float(eff_ttl),
        "max_promotions": eff_max,
    }
    if clean_bid is not None:
        grant["l0_brief_id"] = clean_bid
    grant["hmac_sha256"] = _compute_grant_hmac(grant, key_bytes)
    usage_init: Dict[str, Any] = {
        "grant_id": grant_id,
        "conv_id": clean_cid,
        "repo_hash12": repo_h12,
        "used_promotions": 0,
        "revoked": False,
        "revoked_reason": None,
        "revoked_at": None,
        "last_batch_id": "",
    }
    usage_init["hmac_sha256"] = _compute_usage_hmac(usage_init, key_bytes)
    return grant_id, grant, usage_init


def issue_session_grant(
    repo_root: Union[str, Path],
    conv_id: str,
    user_prompt_sha256: str,
    plan_sha256: str,
    *,
    scope_prefixes: Sequence[str] = _DEFAULT_SCOPE_PREFIXES,
    ttl_sec: int = _DEFAULT_TTL_SEC,
    max_promotions: int = _MAX_PROMOTIONS_CAP,
    key_path: Optional[Union[str, Path]] = None,
    allow_reissue_revoked: bool = False,
    l0_brief_id: Optional[str] = None,
    allowed_tier: str = _ALLOWED_TIER,
) -> Dict[str, Any]:
    """Emette e firma un SessionAuthGrantV1 su NVMe locale sotto mutex."""
    clean_cid = _validate_id(conv_id, "conv_id", reject_default=True)
    if not is_valid_sha256_hex(user_prompt_sha256) or not is_valid_sha256_hex(plan_sha256):
        raise ValueError("user_prompt_sha256 e plan_sha256 devono essere SHA-256 validi")
    eff_tier = _validate_allowed_tier(allowed_tier)
    ttl_cap, max_cap = _resolve_tier_caps(eff_tier)
    eff_ttl = _validate_positive_cap(ttl_sec, ttl_cap, "ttl_sec")
    eff_max = _validate_positive_cap(max_promotions, max_cap, "max_promotions")
    clean_scopes = _normalize_safe_scope_prefixes(scope_prefixes)
    if clean_scopes is None:
        raise ValueError("scope_prefixes non puo essere vuoto o non sicuro")
    resolved_repo = Path(repo_root).resolve()
    repo_h12 = repo_path_hash12(resolved_repo)
    key_bytes = _read_report_key_bytes(
        ensure_session_grant_hmac_key(key_path, repo_root=resolved_repo)
    )
    grant_id, grant, usage_init = _build_signed_grant_and_usage(
        clean_cid,
        repo_h12,
        user_prompt_sha256,
        plan_sha256,
        clean_scopes,
        eff_tier,
        eff_ttl,
        eff_max,
        _normalize_opt_brief_id(l0_brief_id),
        key_bytes,
    )
    _persist_grant_and_usage_locked(
        resolved_repo,
        clean_cid,
        repo_h12,
        grant_id,
        grant,
        usage_init,
        key_bytes,
        allow_reissue_revoked,
    )
    return grant


def _verify_grant_sig_and_usage(
    resolved_repo: Path,
    clean_cid: str,
    repo_h12: str,
    grant: Dict[str, Any],
    key_path: Optional[Union[str, Path]],
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], Optional[Path]]:
    sig_hex = grant.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex):
        return _fail_res("invalid_hmac_format", clean_cid)
    try:
        key_bytes = _read_report_key_bytes(
            resolve_session_grant_hmac_key_path(key_path, repo_root=resolved_repo)
        )
        usage_path = _resolve_usage_path(resolved_repo, str(grant["grant_id"]))
        usage = _read_strict_json_dict(usage_path)
    except (OSError, ValueError):
        return _fail_res("key_or_reparse_error", clean_cid)
    if not hmac.compare_digest(_compute_grant_hmac(grant, key_bytes), str(sig_hex).lower()):
        return _fail_res("hmac_mismatch", clean_cid)
    gid, max_p = str(grant["grant_id"]), int(grant["max_promotions"])
    u_err = _check_usage_state(usage, gid, clean_cid, repo_h12, max_p, key_bytes=key_bytes)
    if u_err is not None:
        return _fail_res(
            u_err, clean_cid, gid if u_err in ("grant_revoked", "promotions_exhausted") else ""
        )
    used = int(usage["used_promotions"])  # type: ignore[index]
    return (
        {
            "valid": True,
            "reason": "ok",
            "grant_id": gid,
            "conv_id": clean_cid,
            "repo_hash12": repo_h12,
            "allowed_tier": str(grant["allowed_tier"]),
            "used_promotions": used,
            "max_promotions": max_p,
            "remaining_promotions": max_p - used,
            "grant": grant,
        },
        usage,
        usage_path,
    )


def _verify_grant_unlocked(
    resolved_repo: Path,
    clean_cid: str,
    repo_h12: str,
    *,
    key_path: Optional[Union[str, Path]] = None,
    now_ts: Optional[float] = None,
    expected_plan_sha256: Optional[str] = None,
    expected_brief_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], Optional[Path]]:
    try:
        grant = _read_strict_json_dict(resolve_grant_path(resolved_repo, clean_cid))
    except OSError:
        return _fail_res("reparse_guard", clean_cid)
    if grant is None:
        return _fail_res("missing_or_invalid_grant", clean_cid)
    err = _check_grant_fields(
        grant,
        clean_cid,
        repo_h12,
        expected_plan_sha256,
        now_ts,
        expected_brief_id=expected_brief_id,
    )
    if err is not None:
        return _fail_res(err, clean_cid)
    return _verify_grant_sig_and_usage(resolved_repo, clean_cid, repo_h12, grant, key_path)


def verify_session_grant(
    repo_root: Union[str, Path],
    conv_id: str,
    *,
    key_path: Optional[Union[str, Path]] = None,
    now_ts: Optional[float] = None,
    expected_plan_sha256: Optional[str] = None,
    expected_brief_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Verifica fail-closed firma HMAC, binding, TTL, revoca e quota promozioni."""
    try:
        clean_cid = _validate_id(conv_id, "conv_id", reject_default=True)
    except ValueError:
        return {"valid": False, "reason": "invalid_conv_id", "conv_id": str(conv_id)}
    resolved_repo = Path(repo_root).resolve()
    repo_h12 = repo_path_hash12(resolved_repo)
    with FailClosedNamedMutex(f"Local\\NK_GrantUsage_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        return _verify_grant_unlocked(
            resolved_repo,
            clean_cid,
            repo_h12,
            key_path=key_path,
            now_ts=now_ts,
            expected_plan_sha256=expected_plan_sha256,
            expected_brief_id=expected_brief_id,
        )[0]


def consume_grant_promotion(
    repo_root: Union[str, Path],
    conv_id: str,
    grant_id: str,
    batch_id: str = "",
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Consuma atomicamente 1 promozione sul grant verificato sotto Named Mutex."""
    clean_cid = _validate_id(conv_id, "conv_id", reject_default=True)
    clean_gid = _validate_id(grant_id, "grant_id")
    resolved_repo = Path(repo_root).resolve()
    repo_h12 = repo_path_hash12(resolved_repo)
    with FailClosedNamedMutex(f"Local\\NK_GrantUsage_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        res, usage, usage_path = _verify_grant_unlocked(
            resolved_repo, clean_cid, repo_h12, key_path=key_path
        )
        if not res.get("valid") or usage is None or usage_path is None:
            return {
                "consumed": False,
                "reason": str(res.get("reason") or "invalid_grant"),
                "grant_id": clean_gid,
            }
        if res["grant_id"] != clean_gid:
            return {"consumed": False, "reason": "grant_id_mismatch", "grant_id": clean_gid}
        key_bytes = _read_report_key_bytes(
            resolve_session_grant_hmac_key_path(key_path, repo_root=resolved_repo)
        )
        new_used, max_p = int(usage["used_promotions"]) + 1, int(res["max_promotions"])
        updated = {
            **usage,
            "used_promotions": new_used,
            "last_batch_id": str(batch_id or ""),
            "last_consumed_at": time.time(),
        }
        updated["hmac_sha256"] = _compute_usage_hmac(updated, key_bytes)
        _write_json_checked(usage_path, updated, "Aggiornamento grant usage fallito")
        return {
            "consumed": True,
            "reason": "ok",
            "grant_id": clean_gid,
            "conv_id": clean_cid,
            "used_promotions": new_used,
            "max_promotions": max_p,
            "remaining_promotions": max_p - new_used,
            "batch_id": updated["last_batch_id"],
        }


def _build_reissue_kwargs(
    res: Mapping[str, Any],
    clean_bid: Optional[str],
    key_path: Optional[Union[str, Path]],
    extra_scopes: Optional[Sequence[str]],
    eff_scopes: Tuple[str, ...],
) -> Dict[str, Any]:
    _ = extra_scopes
    grant_d = res.get("grant") if isinstance(res.get("grant"), Mapping) else {}
    eff_tier = grant_d.get("allowed_tier") or res.get("allowed_tier") or _ALLOWED_TIER
    ttl_cap, max_cap = _resolve_tier_caps(str(eff_tier))
    rem_cap, raw_exp = res.get("remaining_promotions"), grant_d.get("expires_at")
    valid_rem = isinstance(rem_cap, int) and not isinstance(rem_cap, bool) and rem_cap >= 1
    eff_max = min(max_cap, max(1, int(rem_cap))) if valid_rem else max_cap
    if (
        isinstance(raw_exp, (int, float))
        and not isinstance(raw_exp, bool)
        and math.isfinite(float(raw_exp))
    ):
        rem_ttl = int(float(raw_exp) - time.time())
        if rem_ttl <= 0:
            raise ValueError("grant_expired")
        eff_ttl = min(ttl_cap, rem_ttl)
    else:
        raw_ttl = grant_d.get("ttl_sec")
        valid_ttl = isinstance(raw_ttl, int) and not isinstance(raw_ttl, bool) and raw_ttl >= 1
        eff_ttl = (
            min(ttl_cap, max(1, int(raw_ttl))) if valid_ttl else min(_DEFAULT_TTL_SEC, ttl_cap)
        )
    return {
        "max_promotions": eff_max,
        "ttl_sec": eff_ttl,
        "key_path": key_path,
        "l0_brief_id": clean_bid,
        "allowed_tier": eff_tier,
        "scope_prefixes": eff_scopes,
    }


def _issue_session_grant_unlocked(
    resolved_repo: Path,
    clean_cid: str,
    repo_h12: str,
    user_prompt_sha256: str,
    plan_sha256: str,
    *,
    scope_prefixes: Sequence[str] = _DEFAULT_SCOPE_PREFIXES,
    ttl_sec: int = _DEFAULT_TTL_SEC,
    max_promotions: int = _MAX_PROMOTIONS_CAP,
    key_path: Optional[Union[str, Path]] = None,
    allow_reissue_revoked: bool = False,
    l0_brief_id: Optional[str] = None,
    allowed_tier: str = _ALLOWED_TIER,
) -> Dict[str, Any]:
    eff_tier = _validate_allowed_tier(allowed_tier)
    ttl_cap, max_cap = _resolve_tier_caps(eff_tier)
    eff_ttl = _validate_positive_cap(ttl_sec, ttl_cap, "ttl_sec")
    eff_max = _validate_positive_cap(max_promotions, max_cap, "max_promotions")
    clean_scopes = _normalize_safe_scope_prefixes(scope_prefixes)
    if clean_scopes is None:
        raise ValueError("scope_prefixes non puo essere vuoto o non sicuro")
    key_bytes = _read_report_key_bytes(
        ensure_session_grant_hmac_key(key_path, repo_root=resolved_repo)
    )
    grant_id, grant, usage_init = _build_signed_grant_and_usage(
        clean_cid,
        repo_h12,
        user_prompt_sha256,
        plan_sha256,
        clean_scopes,
        eff_tier,
        eff_ttl,
        eff_max,
        _normalize_opt_brief_id(l0_brief_id),
        key_bytes,
    )
    _write_grant_and_usage_unlocked(
        resolved_repo, clean_cid, grant_id, grant, usage_init, key_bytes, allow_reissue_revoked
    )
    return grant


def _resolve_valid_grant_or_reissue(
    resolved_repo: Path,
    clean_cid: str,
    repo_h12: str,
    prompt_sha: str,
    res: Dict[str, Any],
    clean_bid: Optional[str],
    key_path: Optional[Union[str, Path]],
    extra_scopes: Optional[Sequence[str]] = None,
) -> Optional[Dict[str, Any]]:
    grant_d = res.get("grant") if isinstance(res.get("grant"), Mapping) else {}
    cur_bid = str(grant_d.get("l0_brief_id") or "").strip() or None
    eff_scopes = _merge_scopes_preserving_existing(grant_d.get("scope_prefixes"), extra_scopes)
    if (clean_bid is None or cur_bid == clean_bid) and (
        not extra_scopes or _grant_covers_scopes(res, eff_scopes)
    ):
        return res
    try:
        kw = _build_reissue_kwargs(
            res, clean_bid if clean_bid is not None else cur_bid, key_path, extra_scopes, eff_scopes
        )
    except ValueError:
        return None
    return _issue_session_grant_unlocked(
        resolved_repo, clean_cid, repo_h12, prompt_sha, prompt_sha, **kw
    )


def _try_renew_expired_l0_grant(
    resolved_repo: Path,
    clean_cid: str,
    repo_h12: str,
    prompt_sha: str,
    clean_bid: Optional[str],
    key_path: Optional[Union[str, Path]],
    extra_scopes: Optional[Sequence[str]],
) -> Optional[Dict[str, Any]]:
    grant = _read_strict_json_dict(resolve_grant_path(resolved_repo, clean_cid))
    if not isinstance(grant, dict) or grant.get("allowed_tier") != _ALLOWED_TIER:
        return None
    raw_iat = grant.get("issued_at")
    if isinstance(raw_iat, bool) or not isinstance(raw_iat, (int, float)):
        return None
    if _check_grant_fields(grant, clean_cid, repo_h12, None, now_ts=float(raw_iat)) is not None:
        return None
    sig_res, _, _ = _verify_grant_sig_and_usage(resolved_repo, clean_cid, repo_h12, grant, key_path)
    rem = sig_res.get("remaining_promotions")
    if not sig_res.get("valid") or isinstance(rem, bool) or not isinstance(rem, int) or rem < 1:
        return None
    eff_scopes = _merge_scopes_preserving_existing(grant.get("scope_prefixes"), extra_scopes)
    eff_bid = (
        clean_bid
        if clean_bid is not None
        else (str(grant.get("l0_brief_id") or "").strip() or None)
    )
    return _issue_session_grant_unlocked(
        resolved_repo,
        clean_cid,
        repo_h12,
        prompt_sha,
        prompt_sha,
        scope_prefixes=eff_scopes,
        max_promotions=rem,
        key_path=key_path,
        l0_brief_id=eff_bid,
    )


def maybe_issue_host_session_grant(
    repo_root: Optional[Union[str, Path]],
    conv_id: str,
    prompt_sha: str,
    *,
    key_path: Optional[Union[str, Path]] = None,
    l0_brief_id: Optional[str] = None,
    extra_scopes: Optional[Sequence[str]] = None,
    allow_expired_reissue: bool = False,
) -> Optional[Dict[str, Any]]:
    """Emette o aggiorna SessionAuthGrantV1 sotto mutex senza promuovere grant
    scaduti o esauriti.
    """
    invalid_in = (
        not repo_root
        or not conv_id
        or conv_id.lower().startswith("default_")
        or not _ID_RE.fullmatch(conv_id)
        or not is_valid_sha256_hex(prompt_sha)
    )
    if invalid_in:
        return None
    resolved_repo = Path(repo_root).resolve()
    clean_cid, repo_h12 = conv_id.strip(), repo_path_hash12(resolved_repo)
    clean_bid = _clean_opt_brief_id(l0_brief_id)
    try:
        ensure_session_grant_hmac_key(key_path, repo_root=resolved_repo)
    except (OSError, ValueError):
        return None
    with FailClosedNamedMutex(f"Local\\NK_GrantUsage_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        res, _, _ = _verify_grant_unlocked(resolved_repo, clean_cid, repo_h12, key_path=key_path)
        if res.get("valid"):
            return _resolve_valid_grant_or_reissue(
                resolved_repo,
                clean_cid,
                repo_h12,
                prompt_sha,
                res,
                clean_bid,
                key_path,
                extra_scopes=extra_scopes,
            )
        if allow_expired_reissue and res.get("reason") == "grant_expired":
            return _try_renew_expired_l0_grant(
                resolved_repo, clean_cid, repo_h12, prompt_sha, clean_bid, key_path, extra_scopes
            )
        try:
            grant_exists = resolve_grant_path(resolved_repo, clean_cid).exists()
        except OSError:
            return None
        if grant_exists or res.get("reason") != "missing_or_invalid_grant":
            return None
        eff_scopes = _merge_extra_scopes(extra_scopes)
        return _issue_session_grant_unlocked(
            resolved_repo,
            clean_cid,
            repo_h12,
            prompt_sha,
            prompt_sha,
            scope_prefixes=eff_scopes,
            key_path=key_path,
            l0_brief_id=clean_bid,
        )


__all__ = [
    "consume_grant_promotion",
    "ensure_session_grant_hmac_key",
    "flush_deferred_z2",
    "issue_session_grant",
    "maybe_issue_host_session_grant",
    "record_deferred_z2_latch",
    "resolve_grant_path",
    "resolve_session_grant_hmac_key_path",
    "revoke_session_grant",
    "sign_l0_gate_payload",
    "sign_l0_gate_record",
    "verify_l0_gate_hmac",
    "verify_l0_gate_record",
    "verify_session_grant",
]
