# [ROLE]: Pure-stdlib HMAC governance token minting, verification, and override auth.
"""Pure-stdlib (-I -S) governance HMAC token minting, verification, and override authorization."""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Tuple, Type, Union

from _internal.nk_common.governance_nonce_store import (
    _EPHEMERAL_MAX_TTL_SEC,
    GovernanceTokenError,
    _is_hex_str,
    _normalize_bound_tier,
    _validate_bound_conv_id,
    _validate_bound_ttl,
    _validate_nonce_and_ts,
    ensure_governance_hmac_key,
    flush_pending_batch_nonces,
    governance_batch_nonce_scope,
    is_nonce_replay_enforced,
    read_governance_hmac_key_bytes,
    resolve_governance_hmac_key_path,
    resolve_governance_nonce_store_path,
    validate_override_reason,
    verify_or_consume_governance_nonce,
)
from _internal.nk_common.io import canonical_json_bytes, is_valid_sha256_hex

_TOKEN_VERSION = "v1"
_DEFAULT_TTL_SEC = 900
_MAX_FUTURE_SKEW_SEC = 30
_SUPPORTED_TOKEN_VERSIONS = frozenset(("v1", "v2"))

_MINT_BOUND_OPT_KEYS: FrozenSet[str] = frozenset(("ts", "nonce", "exc_cls"))
_VERIFY_BOUND_OPT_KEYS: FrozenSet[str] = frozenset(
    ("max_ttl_sec", "consume_nonce", "store_path", "exc_cls")
)
_AUTH_OVERRIDE_OPT_KEYS: FrozenSet[str] = frozenset(
    ("ttl_sec", "consume_nonce", "conv_id", "allow_bound_ephemeral", "expected_tier")
)


def _check_allowed_opts(opts: Mapping[str, Any], allowed: FrozenSet[str], fn_name: str) -> None:
    extra = sorted(set(opts) - allowed)
    if extra:
        raise TypeError(f"{fn_name}() got unexpected keyword argument(s): {', '.join(extra)}")


def _normalize_token_version(token_version: str, exc_cls: Type[Exception]) -> str:
    ver = str(token_version or _TOKEN_VERSION).strip().lower()
    if ver not in _SUPPORTED_TOKEN_VERSIONS:
        raise exc_cls(f"Versione token governance non supportata: {ver}")
    return ver


def _build_token_payload(
    ver: str,
    ts_val: int,
    nonce_val: str,
    clean_reason: str,
    manifest_sha256: Optional[str],
    exc_cls: Type[Exception],
) -> bytes:
    if ver == "v1":
        return f"{ts_val}:{nonce_val}:{clean_reason}".encode("utf-8")
    if manifest_sha256:
        body = {
            "v": "v2",
            "ts": ts_val,
            "nonce": nonce_val,
            "reason": clean_reason,
            "manifest": manifest_sha256,
        }
        return b"v2-bound:" + canonical_json_bytes(body, exc_cls=exc_cls)
    body = {"v": "v2", "ts": ts_val, "nonce": nonce_val, "reason": clean_reason}
    return b"v2-unbound:" + canonical_json_bytes(body, exc_cls=exc_cls)


def _build_bound_ephemeral_payload(
    ts_val: int,
    ttl_val: int,
    nonce_val: str,
    conv_id: str,
    clean_reason: str,
    manifest_sha256: str,
    tier: str,
    exc_cls: Type[Exception],
) -> bytes:
    body: Dict[str, Any] = {
        "v": "v2-bound",
        "ts": ts_val,
        "ttl": ttl_val,
        "nonce": nonce_val,
        "conv_id": conv_id,
        "reason": clean_reason,
        "manifest": manifest_sha256,
    }
    if tier == "TIER_C":
        body["tier"] = "TIER_C"
    return b"v2-bound-ephemeral:" + canonical_json_bytes(body, exc_cls=exc_cls)


def _normalize_bound_manifest_sha(
    ver: str, staging_manifest_sha256: Optional[str], exc_cls: Type[Exception]
) -> Optional[str]:
    if staging_manifest_sha256 is None:
        return None
    if ver != "v2":
        raise exc_cls("Il binding staging_manifest_sha256 richiede token_version='v2'.")
    if not is_valid_sha256_hex(staging_manifest_sha256):
        raise exc_cls("staging_manifest_sha256 non valido per token governance v2.")
    return staging_manifest_sha256.strip().lower()


def mint_governance_token(
    reason: str,
    key_path: Optional[Union[str, Path]] = None,
    ts: Optional[int] = None,
    nonce: Optional[str] = None,
    token_version: str = "v1",
    staging_manifest_sha256: Optional[str] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
    exc_cls: Type[Exception] = GovernanceTokenError,
) -> str:
    """Mint a signed <v1|v2>:<ts>:<nonce_hex>[:<manifest_sha256>]:<hmac_sha256_hex> token."""
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise exc_cls("Override reason mancante per mint token governance.")
    ver = _normalize_token_version(token_version, exc_cls)
    clean_manifest = _normalize_bound_manifest_sha(ver, staging_manifest_sha256, exc_cls)
    resolved = resolve_governance_hmac_key_path(key_path, repo_root=repo_root, exc_cls=exc_cls)
    if not resolved.exists():
        resolved = ensure_governance_hmac_key(resolved, repo_root=repo_root, exc_cls=exc_cls)
    eff_ts, eff_nonce = _validate_nonce_and_ts(ts, nonce, exc_cls)
    key_bytes = read_governance_hmac_key_bytes(resolved, exc_cls=exc_cls)
    payload = _build_token_payload(ver, eff_ts, eff_nonce, clean_reason, clean_manifest, exc_cls)
    sig = hmac.new(key_bytes, payload, hashlib.sha256).hexdigest()
    tail = f"{clean_manifest}:{sig}" if clean_manifest is not None else sig
    return f"{ver}:{eff_ts}:{eff_nonce}:{tail}"


def mint_bound_ephemeral_token(
    reason: str,
    conv_id: str,
    staging_manifest_sha256: str,
    *,
    ttl_sec: int = _EPHEMERAL_MAX_TTL_SEC,
    key_path: Optional[Union[str, Path]] = None,
    tier: str = "TIER_B",
    repo_root: Optional[Union[str, Path]] = None,
    **opts: Any,
) -> str:
    """Mint an ephemeral v2-bound token tied to manifest SHA-256, conv_id, nonce, tier, TTL<=60s."""
    _check_allowed_opts(opts, _MINT_BOUND_OPT_KEYS, "mint_bound_ephemeral_token")
    exc_cls: Type[Exception] = opts.get("exc_cls", GovernanceTokenError)
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise exc_cls("Override reason mancante per mint token v2-bound.")
    eff_tier = _normalize_bound_tier(tier, exc_cls)
    clean_cid = _validate_bound_conv_id(conv_id, exc_cls)
    clean_manifest = _normalize_bound_manifest_sha("v2", staging_manifest_sha256, exc_cls)
    if clean_manifest is None:
        raise exc_cls("staging_manifest_sha256 obbligatorio per token v2-bound.")
    eff_ttl = _validate_bound_ttl(ttl_sec, exc_cls)
    eff_ts, eff_nonce = _validate_nonce_and_ts(opts.get("ts"), opts.get("nonce"), exc_cls)
    resolved = resolve_governance_hmac_key_path(key_path, repo_root=repo_root, exc_cls=exc_cls)
    if not resolved.exists():
        resolved = ensure_governance_hmac_key(resolved, repo_root=repo_root, exc_cls=exc_cls)
    key_bytes = read_governance_hmac_key_bytes(resolved, exc_cls=exc_cls)
    payload = _build_bound_ephemeral_payload(
        eff_ts, eff_ttl, eff_nonce, clean_cid, clean_reason, clean_manifest, eff_tier, exc_cls
    )
    sig = hmac.new(key_bytes, payload, hashlib.sha256).hexdigest()
    prefix = f"v2-bound:{eff_ts}:{eff_ttl}:{eff_nonce}:{clean_cid}:{clean_manifest}"
    return f"{prefix}:TIER_C:{sig}" if eff_tier == "TIER_C" else f"{prefix}:{sig}"


def _assert_hex_token_parts(nonce_s: str, sig_s: str, exc_cls: Type[Exception]) -> None:
    if not _is_hex_str(nonce_s) or not is_valid_sha256_hex(sig_s):
        raise exc_cls("Token governance HMAC con nonce o firma non valida.")


def _extract_v2_manifest_part(
    parts: List[str], ver: str, exc_cls: Type[Exception]
) -> Optional[str]:
    if len(parts) != 5:
        return None
    if ver != "v2" or not is_valid_sha256_hex(parts[3]):
        raise exc_cls("Token governance HMAC v2 con binding manifest SHA-256 non valido.")
    return parts[3].lower()


def _parse_token_parts(
    token: Optional[str], exc_cls: Type[Exception]
) -> Tuple[str, int, str, Optional[str], str]:
    parts: List[str] = str(token or "").strip().split(":")
    ver = parts[0].lower() if parts else ""
    if len(parts) not in (4, 5) or ver not in _SUPPORTED_TOKEN_VERSIONS or not parts[1].isdigit():
        raise exc_cls("Token governance HMAC assente o malformato (--governance-token).")
    bound_manifest = _extract_v2_manifest_part(parts, ver, exc_cls)
    sig_s = parts[-1].lower()
    _assert_hex_token_parts(parts[2], sig_s, exc_cls)
    return ver, int(parts[1]), parts[2].lower(), bound_manifest, sig_s


def _verify_bound_manifest_match(
    bound_manifest: Optional[str],
    staging_manifest_sha256: Optional[str],
    *,
    token_version: str,
    exc_cls: Type[Exception],
) -> None:
    if bound_manifest is None:
        if token_version == "v2" and staging_manifest_sha256 is not None:
            raise exc_cls(
                "Token governance v2 privo di binding staging_manifest_sha256 obbligatorio."
            )
        return
    exp_m = str(staging_manifest_sha256 or "").strip().lower()
    if not is_valid_sha256_hex(exp_m) or not hmac.compare_digest(bound_manifest, exp_m):
        raise exc_cls("Token governance v2 vincolato a staging_manifest_sha256 diverso o assente.")


def _coerce_positive_ttl(raw_ttl: Any, exc_cls: Type[Exception]) -> int:
    if isinstance(raw_ttl, bool):
        raise exc_cls("TTL token governance non valido.")
    try:
        val = int(raw_ttl)
    except (TypeError, ValueError, OverflowError) as exc:
        raise exc_cls("TTL token governance non valido.") from exc
    if val <= 0:
        raise exc_cls("TTL token governance non valido.")
    return val


def _validate_token_window(ts_int: int, ttl_sec: int, exc_cls: Type[Exception]) -> None:
    eff_ttl = _coerce_positive_ttl(ttl_sec, exc_cls)
    now = int(time.time())
    if ts_int - now > _MAX_FUTURE_SKEW_SEC:
        raise exc_cls("Token governance HMAC nel futuro (> 30s).")
    if now - ts_int > eff_ttl:
        raise exc_cls("Token governance HMAC scaduto.")


def _parse_bound_ephemeral_parts(
    token: Optional[str],
    max_ttl_sec: int,
    expected_tier: Optional[str],
    exc_cls: Type[Exception],
) -> Tuple[int, int, str, str, str, str, str]:
    parts = str(token or "").strip().split(":")
    bad_hdr = (
        len(parts) not in (7, 8)
        or parts[0].lower() != "v2-bound"
        or not parts[1].isdigit()
        or not parts[2].isdigit()
    )
    if bad_hdr:
        raise exc_cls("Token v2-bound malformato.")
    if len(parts) == 8:
        if parts[6].upper() != "TIER_C":
            raise exc_cls("Token v2-bound malformato.")
        tok_tier, sig_hex = "TIER_C", parts[7].lower()
    else:
        tok_tier, sig_hex = "TIER_B", parts[6].lower()
    if expected_tier is not None and tok_tier != _normalize_bound_tier(expected_tier, exc_cls):
        raise exc_cls(f"Token v2-bound tier mismatch: atteso {expected_tier}, ricevuto {tok_tier}.")
    cap = min(_EPHEMERAL_MAX_TTL_SEC, int(max_ttl_sec))
    tok_ttl = _validate_bound_ttl(int(parts[2]), exc_cls, cap=cap)
    tok_cid = _validate_bound_conv_id(parts[4], exc_cls)
    return int(parts[1]), tok_ttl, parts[3].lower(), tok_cid, parts[5].lower(), tok_tier, sig_hex


def verify_bound_ephemeral_token(
    token: Optional[str],
    reason: Optional[str],
    *,
    conv_id: Optional[str] = None,
    staging_manifest_sha256: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
    expected_tier: Optional[str] = None,
    repo_root: Optional[Union[str, Path]] = None,
    **opts: Any,
) -> Dict[str, Any]:
    """Verify a v2-bound token fail-closed across manifest SHA-256, conv_id, tier, TTL, nonce."""
    _check_allowed_opts(opts, _VERIFY_BOUND_OPT_KEYS, "verify_bound_ephemeral_token")
    exc_cls: Type[Exception] = opts.get("exc_cls", GovernanceTokenError)
    max_ttl_sec = opts.get("max_ttl_sec", _EPHEMERAL_MAX_TTL_SEC)
    consume_nonce = bool(opts.get("consume_nonce", True))
    store_path = opts.get("store_path")
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise exc_cls("Override reason mancante per verifica token v2-bound.")
    eff_max_ttl = _coerce_positive_ttl(max_ttl_sec, exc_cls)
    expected_cid = _validate_bound_conv_id(conv_id, exc_cls)
    parsed = _parse_bound_ephemeral_parts(token, eff_max_ttl, expected_tier, exc_cls)
    ts_int, tok_ttl, nonce_hex, tok_cid, tok_man, tok_tier, sig_hex = parsed
    if not is_valid_sha256_hex(tok_man):
        raise exc_cls("staging_manifest_sha256 non valido nel token v2-bound.")
    _assert_hex_token_parts(nonce_hex, sig_hex, exc_cls)
    if not hmac.compare_digest(tok_cid, expected_cid):
        raise exc_cls("Token v2-bound vincolato a conv_id diverso.")
    _verify_bound_manifest_match(
        tok_man, staging_manifest_sha256, token_version="v2", exc_cls=exc_cls
    )
    resolved = resolve_governance_hmac_key_path(key_path, repo_root=repo_root, exc_cls=exc_cls)
    _validate_token_window(ts_int, tok_ttl, exc_cls)
    payload = _build_bound_ephemeral_payload(
        ts_int, tok_ttl, nonce_hex, tok_cid, clean_reason, tok_man, tok_tier, exc_cls
    )
    expected_sig = hmac.new(
        read_governance_hmac_key_bytes(resolved, exc_cls=exc_cls), payload, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected_sig, sig_hex):
        raise exc_cls("Firma HMAC token v2-bound non valida.")
    verify_or_consume_governance_nonce(
        nonce_hex,
        ts_int,
        tok_ttl,
        check_replay=True,
        consume=consume_nonce,
        store_path=store_path,
        repo_root=repo_root,
        exc_cls=exc_cls,
    )
    return {
        "valid": True,
        "version": "v2-bound",
        "tier": tok_tier,
        "ts": ts_int,
        "ttl_sec": tok_ttl,
        "conv_id": tok_cid,
        "nonce": nonce_hex,
        "reason": clean_reason,
        "staging_manifest_sha256": tok_man,
        "key_path": str(resolved),
    }


def verify_governance_token(
    token: Optional[str],
    reason: Optional[str],
    key_path: Optional[Union[str, Path]] = None,
    ttl_sec: int = _DEFAULT_TTL_SEC,
    consume_nonce: bool = False,
    staging_manifest_sha256: Optional[str] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
    exc_cls: Type[Exception] = GovernanceTokenError,
) -> Dict[str, Any]:
    """Verify HMAC-SHA256 signature, TTL, manifest binding, and anti-replay nonce fail-closed."""
    eff_ttl = _coerce_positive_ttl(ttl_sec, exc_cls)
    if str(token or "").strip().lower().startswith("v2-bound:"):
        raise exc_cls(
            "Token v2-bound non consentito su verify_governance_token: "
            "richiesto flusso Broker Tier B."
        )
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise exc_cls("Override reason mancante per verifica token governance.")
    ver, ts_int, nonce_hex, bound_manifest, sig_hex = _parse_token_parts(token, exc_cls)
    resolved = resolve_governance_hmac_key_path(key_path, repo_root=repo_root, exc_cls=exc_cls)
    key_bytes = read_governance_hmac_key_bytes(resolved, exc_cls=exc_cls)
    _validate_token_window(ts_int, eff_ttl, exc_cls)
    payload = _build_token_payload(ver, ts_int, nonce_hex, clean_reason, bound_manifest, exc_cls)
    expected_sig = hmac.new(key_bytes, payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig, sig_hex):
        raise exc_cls("Firma HMAC token governance non valida.")
    _verify_bound_manifest_match(
        bound_manifest, staging_manifest_sha256, token_version=ver, exc_cls=exc_cls
    )
    check_replay = is_nonce_replay_enforced(token_version=ver, consume_nonce=consume_nonce)
    verify_or_consume_governance_nonce(
        nonce_hex,
        ts_int,
        eff_ttl,
        check_replay=check_replay,
        consume=bool(consume_nonce),
        repo_root=repo_root,
        exc_cls=exc_cls,
    )
    result: Dict[str, Any] = {
        "valid": True,
        "version": ver,
        "ts": ts_int,
        "nonce": nonce_hex,
        "reason": clean_reason,
        "key_path": str(resolved),
    }
    return (
        {**result, "staging_manifest_sha256": bound_manifest}
        if bound_manifest is not None
        else result
    )


def _authorize_bound_override(
    eff_token: Optional[str],
    clean_reason: str,
    key_path: Optional[Union[str, Path]],
    staging_manifest_sha256: Optional[str],
    repo_root: Optional[Union[str, Path]],
    exc_cls: Type[Exception],
    opts: Mapping[str, Any],
) -> Dict[str, Any]:
    if not bool(opts.get("allow_bound_ephemeral", False)):
        raise exc_cls(
            "Token v2-bound vietato quando attested_tier_b=False (richiesto flusso Broker Tier B)."
        )
    ttl_sec = _coerce_positive_ttl(opts.get("ttl_sec", _DEFAULT_TTL_SEC), exc_cls)
    return verify_bound_ephemeral_token(
        eff_token,
        clean_reason,
        conv_id=opts.get("conv_id"),
        staging_manifest_sha256=staging_manifest_sha256,
        key_path=key_path,
        expected_tier=opts.get("expected_tier"),
        repo_root=repo_root,
        max_ttl_sec=min(_EPHEMERAL_MAX_TTL_SEC, ttl_sec),
        consume_nonce=True,
        exc_cls=exc_cls,
    )


def authorize_governance_override(
    reason: Optional[str],
    token: Optional[str],
    context_path: str,
    *,
    key_path: Optional[Union[str, Path]] = None,
    staging_manifest_sha256: Optional[str] = None,
    repo_root: Optional[Union[str, Path]] = None,
    exc_cls: Type[Exception] = GovernanceTokenError,
    **opts: Any,
) -> Dict[str, Any]:
    """Validate reason (>= 8 chars) and v2/v2-bound token (rejecting v1 in production)."""
    _check_allowed_opts(opts, _AUTH_OVERRIDE_OPT_KEYS, "authorize_governance_override")
    clean_reason = validate_override_reason(reason, context_path, exc_cls=exc_cls)
    eff_token = os.environ.get("NK_GOVERNANCE_TOKEN") if token is None else token
    tok_ver = str(eff_token or "").strip().split(":", 1)[0].lower()
    if tok_ver == "v1":
        raise exc_cls("Token governance v1 rifiutato in produzione: richiesto v2 o v2-bound.")
    if tok_ver == "v2-bound":
        return _authorize_bound_override(
            eff_token,
            clean_reason,
            key_path,
            staging_manifest_sha256,
            repo_root,
            exc_cls,
            opts,
        )
    ttl_sec = opts.get("ttl_sec", _DEFAULT_TTL_SEC)
    consume = is_nonce_replay_enforced(
        token_version=tok_ver, consume_nonce=bool(opts.get("consume_nonce", False))
    )
    return verify_governance_token(
        eff_token,
        clean_reason,
        key_path=key_path,
        ttl_sec=ttl_sec,
        consume_nonce=consume,
        staging_manifest_sha256=staging_manifest_sha256,
        repo_root=repo_root,
        exc_cls=exc_cls,
    )


__all__ = [
    "GovernanceTokenError",
    "authorize_governance_override",
    "ensure_governance_hmac_key",
    "flush_pending_batch_nonces",
    "governance_batch_nonce_scope",
    "is_nonce_replay_enforced",
    "mint_bound_ephemeral_token",
    "mint_governance_token",
    "read_governance_hmac_key_bytes",
    "resolve_governance_hmac_key_path",
    "resolve_governance_nonce_store_path",
    "validate_override_reason",
    "verify_bound_ephemeral_token",
    "verify_governance_token",
    "verify_or_consume_governance_nonce",
]
