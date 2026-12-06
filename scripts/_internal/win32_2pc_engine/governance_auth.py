#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Autenticazione crittografica HMAC-SHA256 esterna per override di governance 2PC."""

from __future__ import annotations

import hashlib, hmac, os, re, secrets, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, resolve_local_appdata_dir
from _internal.nk_common.staging_manifest import canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex

from .constants import TwoPhaseCommitError, validate_override_reason
from .io_and_paths import _win_long_path
from .nonce_store import is_nonce_replay_enforced, verify_or_consume_governance_nonce

_TOKEN_VERSION, _DEFAULT_TTL_SEC, _EPHEMERAL_MAX_TTL_SEC, _MAX_FUTURE_SKEW_SEC = "v1", 900, 60, 30
_SUPPORTED_TOKEN_VERSIONS = frozenset(("v1", "v2"))
_SUPPORTED_BOUND_TIERS = frozenset(("TIER_B", "TIER_C"))
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
_GOV_KEY_MUTEX_NAME = "Local\\NK_GovernanceHmacKey"
_CONV_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

def _is_hex_str(val: str) -> bool:
    """Verifica che val sia una stringa esadecimale non vuota."""
    return bool(val) and all(ch in _HEX_CHARS for ch in val)

def _validate_bound_conv_id(conv_id: Any) -> str:
    clean = str(conv_id or "").strip()
    if not _CONV_ID_RE.fullmatch(clean):
        raise TwoPhaseCommitError(f"conv_id non valido per token governance v2-bound: {conv_id!r}")
    return clean

def _validate_bound_ttl(ttl_sec: Any, cap: int = _EPHEMERAL_MAX_TTL_SEC) -> int:
    if isinstance(ttl_sec, bool) or not isinstance(ttl_sec, int) or ttl_sec <= 0 or ttl_sec > cap:
        raise TwoPhaseCommitError(f"TTL token v2-bound fuori range [1, {cap}]: {ttl_sec!r}")
    return int(ttl_sec)

def _normalize_bound_tier(tier: Optional[str]) -> str:
    eff = str(tier or "TIER_B").strip().upper()
    if eff not in _SUPPORTED_BOUND_TIERS:
        raise TwoPhaseCommitError(f"Tier non valido per token v2-bound: {tier!r}")
    return eff

def resolve_governance_hmac_key_path(key_path: Optional[Union[str, Path]] = None) -> Path:
    """Risolve il percorso esterno della chiave HMAC fuori dal repository con guardia reparse."""
    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (env_path := os.environ.get("NK_GOVERNANCE_HMAC_KEY_PATH", "").strip()):
        cand = Path(env_path).expanduser()
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "governance_hmac.key"
    if cand.is_symlink() or is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise TwoPhaseCommitError(f"Reparse point vietato su chiave HMAC governance: {cand}")
    return cand.resolve()

def _read_hmac_key_bytes(resolved_path: Path) -> bytes:
    """Legge la chiave HMAC fail-closed se assente, symlink/reparse o vuota."""
    if resolved_path.is_symlink() or is_reparse_entry(resolved_path) or not resolved_path.exists() or not resolved_path.is_file():
        raise TwoPhaseCommitError(f"Chiave HMAC governance assente o non valida: {resolved_path}")
    raw = resolved_path.read_bytes()
    if not raw.strip():
        raise TwoPhaseCommitError(f"Chiave HMAC governance vuota o non valida: {resolved_path}")
    return raw

def _create_gov_key_exclusive(resolved: Path) -> None:
    """Crea la chiave HMAC governance atomicamente con O_CREAT|O_EXCL e fsync."""
    _win_long_path(resolved.parent).mkdir(parents=True, exist_ok=True)
    if resolved.parent.is_symlink() or is_reparse_entry(resolved.parent) or is_reparse_entry(resolved):
        raise TwoPhaseCommitError(f"Reparse point vietato su directory chiave governance: {resolved.parent}")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(str(_win_long_path(resolved)), flags, 0o600)
    except FileExistsError:
        _read_hmac_key_bytes(resolved)
        return
    try:
        payload = secrets.token_hex(32).encode("ascii")
        view, written = memoryview(payload), 0
        while written < len(view):
            if (n_w := os.write(fd, view[written:])) <= 0:
                raise TwoPhaseCommitError("Short write su chiave HMAC governance.")
            written += n_w
        os.fsync(fd)
    finally:
        os.close(fd)

def _ensure_gov_key_under_lock(resolved: Path) -> Path:
    if resolved.exists():
        _read_hmac_key_bytes(resolved)
        return resolved
    _create_gov_key_exclusive(resolved)
    return resolved

def ensure_governance_hmac_key(key_path: Optional[Union[str, Path]] = None) -> Path:
    """Crea la chiave HMAC esterna sotto mutex con O_EXCL e verifica reparse."""
    resolved = resolve_governance_hmac_key_path(key_path)
    with FailClosedNamedMutex(_GOV_KEY_MUTEX_NAME, wait_ms=5000):
        return _ensure_gov_key_under_lock(resolved)

def _validate_nonce_and_ts(ts: Optional[int], nonce: Optional[str]) -> Tuple[int, str]:
    """Normalizza e valida timestamp intero e nonce esadecimale."""
    if ts is None:
        eff_ts = int(time.time())
    elif isinstance(ts, bool):
        raise TwoPhaseCommitError("Timestamp token governance non valido.")
    else:
        eff_ts = int(ts)
    eff_nonce = secrets.token_hex(16) if nonce is None else str(nonce).strip()
    if not _is_hex_str(eff_nonce):
        raise TwoPhaseCommitError("Nonce esadecimale token governance non valido.")
    return eff_ts, eff_nonce.lower()

def _normalize_token_version(token_version: str) -> str:
    """Valida e normalizza la versione del token governance (v1 o v2)."""
    ver = str(token_version or _TOKEN_VERSION).strip().lower()
    if ver not in _SUPPORTED_TOKEN_VERSIONS:
        raise TwoPhaseCommitError(f"Versione token governance non supportata: {ver}")
    return ver

def _build_token_payload(
    ver: str, ts_val: int, nonce_val: str, clean_reason: str, manifest_sha256: Optional[str] = None,
) -> bytes:
    """Costruisce il payload canonico da firmare con separazione di dominio v2-bound/v2-unbound."""
    if ver == "v1":
        return f"{ts_val}:{nonce_val}:{clean_reason}".encode("utf-8")
    if manifest_sha256:
        return b"v2-bound:" + canonical_json_bytes({"v": "v2", "ts": ts_val, "nonce": nonce_val, "reason": clean_reason, "manifest": manifest_sha256}, exc_cls=TwoPhaseCommitError)
    return b"v2-unbound:" + canonical_json_bytes({"v": "v2", "ts": ts_val, "nonce": nonce_val, "reason": clean_reason}, exc_cls=TwoPhaseCommitError)

def _build_bound_ephemeral_payload(
    ts_val: int, ttl_val: int, nonce_val: str, conv_id: str, clean_reason: str, manifest_sha256: str,
    *, tier: str = "TIER_B",
) -> bytes:
    body: Dict[str, Any] = {"v": "v2-bound", "ts": ts_val, "ttl": ttl_val, "nonce": nonce_val, "conv_id": conv_id, "reason": clean_reason, "manifest": manifest_sha256}
    if tier == "TIER_C":
        body["tier"] = "TIER_C"
    return b"v2-bound-ephemeral:" + canonical_json_bytes(body, exc_cls=TwoPhaseCommitError)

def _normalize_bound_manifest_sha(ver: str, staging_manifest_sha256: Optional[str]) -> Optional[str]:
    """Valida il binding staging_manifest_sha256 per token governance v2."""
    if staging_manifest_sha256 is None:
        return None
    if ver != "v2":
        raise TwoPhaseCommitError("Il binding staging_manifest_sha256 richiede token_version='v2'.")
    if not is_valid_sha256_hex(staging_manifest_sha256):
        raise TwoPhaseCommitError("staging_manifest_sha256 non valido per token governance v2.")
    return staging_manifest_sha256.strip().lower()

def mint_governance_token(
    reason: str, key_path: Optional[Union[str, Path]] = None, ts: Optional[int] = None,
    nonce: Optional[str] = None, token_version: str = "v1", staging_manifest_sha256: Optional[str] = None,
) -> str:
    """Genera un token firmato <v1|v2>:<ts>:<nonce_hex>[:<manifest_sha256>]:<hmac_sha256_hex>."""
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise TwoPhaseCommitError("Override reason mancante per mint token governance.")
    ver = _normalize_token_version(token_version)
    clean_manifest = _normalize_bound_manifest_sha(ver, staging_manifest_sha256)
    resolved = resolve_governance_hmac_key_path(key_path)
    if not resolved.exists():
        resolved = ensure_governance_hmac_key(resolved)
    eff_ts, eff_nonce = _validate_nonce_and_ts(ts, nonce)
    sig = hmac.new(_read_hmac_key_bytes(resolved), _build_token_payload(ver, eff_ts, eff_nonce, clean_reason, clean_manifest), hashlib.sha256).hexdigest()
    suffix = f"{clean_manifest}:{sig}" if clean_manifest is not None else sig
    return f"{ver}:{eff_ts}:{eff_nonce}:{suffix}"

def mint_bound_ephemeral_token(
    reason: str, conv_id: str, staging_manifest_sha256: str, *,
    ttl_sec: int = _EPHEMERAL_MAX_TTL_SEC, key_path: Optional[Union[str, Path]] = None,
    ts: Optional[int] = None, nonce: Optional[str] = None, tier: str = "TIER_B",
) -> str:
    """Conia un token effimero v2-bound: legato a manifest SHA-256, conv_id, nonce, tier e TTL <= 60s."""
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise TwoPhaseCommitError("Override reason mancante per mint token v2-bound.")
    eff_tier = _normalize_bound_tier(tier)
    clean_cid, clean_manifest = _validate_bound_conv_id(conv_id), _normalize_bound_manifest_sha("v2", staging_manifest_sha256)
    if clean_manifest is None:
        raise TwoPhaseCommitError("staging_manifest_sha256 obbligatorio per token v2-bound.")
    eff_ttl, (eff_ts, eff_nonce) = _validate_bound_ttl(ttl_sec), _validate_nonce_and_ts(ts, nonce)
    resolved = resolve_governance_hmac_key_path(key_path)
    if not resolved.exists():
        resolved = ensure_governance_hmac_key(resolved)
    payload = _build_bound_ephemeral_payload(eff_ts, eff_ttl, eff_nonce, clean_cid, clean_reason, clean_manifest, tier=eff_tier)
    sig = hmac.new(_read_hmac_key_bytes(resolved), payload, hashlib.sha256).hexdigest()
    if eff_tier == "TIER_C":
        return f"v2-bound:{eff_ts}:{eff_ttl}:{eff_nonce}:{clean_cid}:{clean_manifest}:TIER_C:{sig}"
    return f"v2-bound:{eff_ts}:{eff_ttl}:{eff_nonce}:{clean_cid}:{clean_manifest}:{sig}"

def _assert_hex_token_parts(nonce_s: str, sig_s: str) -> None:
    """Valida formato esadecimale di nonce e firma HMAC a 64 caratteri."""
    if not _is_hex_str(nonce_s) or not is_valid_sha256_hex(sig_s):
        raise TwoPhaseCommitError("Token governance HMAC con nonce o firma non valida.")

def _extract_v2_manifest_part(parts: List[str], ver: str) -> Optional[str]:
    """Estrae e convalida l'eventuale quinto campo staging_manifest_sha256 su token v2."""
    if len(parts) != 5:
        return None
    if ver != "v2" or not is_valid_sha256_hex(parts[3]):
        raise TwoPhaseCommitError("Token governance HMAC v2 con binding manifest SHA-256 non valido.")
    return parts[3].lower()

def _parse_token_parts(token: Optional[str]) -> Tuple[str, int, str, Optional[str], str]:
    """Analizza il token <v1|v2>:<ts>:<nonce_hex>[:<manifest_sha256>]:<hmac_sha256_hex> in fail-closed."""
    parts: List[str] = str(token or "").strip().split(":")
    ver = parts[0].lower() if parts else ""
    if len(parts) not in (4, 5) or ver not in _SUPPORTED_TOKEN_VERSIONS or not parts[1].isdigit():
        raise TwoPhaseCommitError("Token governance HMAC assente o malformato (--governance-token).")
    bound_manifest, sig_s = _extract_v2_manifest_part(parts, ver), parts[-1].lower()
    _assert_hex_token_parts(parts[2], sig_s)
    return ver, int(parts[1]), parts[2].lower(), bound_manifest, sig_s

def _assert_unbound_v2_allowed(token_version: str, staging_manifest_sha256: Optional[str]) -> None:
    if token_version == "v2" and staging_manifest_sha256 is not None:
        raise TwoPhaseCommitError("Token governance v2 privo di binding staging_manifest_sha256 obbligatorio.")

def _verify_bound_manifest_match(
    bound_manifest: Optional[str], staging_manifest_sha256: Optional[str], *, token_version: str = "v1",
) -> None:
    """Verifica il binding manifest v2 rifiutando v2-unbound quando staging_manifest_sha256 e atteso."""
    if bound_manifest is None:
        _assert_unbound_v2_allowed(token_version, staging_manifest_sha256)
        return
    exp_m = str(staging_manifest_sha256 or "").strip().lower()
    if not is_valid_sha256_hex(exp_m) or not hmac.compare_digest(bound_manifest, exp_m):
        raise TwoPhaseCommitError("Token governance v2 vincolato a staging_manifest_sha256 diverso o assente.")

def _validate_token_window(ts_int: int, ttl_sec: int) -> None:
    """Verifica finestra temporale TTL e tolleranza clock skew futuro (<= 30s)."""
    if isinstance(ttl_sec, bool) or int(ttl_sec) <= 0:
        raise TwoPhaseCommitError("TTL token governance non valido.")
    now = int(time.time())
    if ts_int - now > _MAX_FUTURE_SKEW_SEC:
        raise TwoPhaseCommitError("Token governance HMAC nel futuro (> 30s).")
    if now - ts_int > int(ttl_sec):
        raise TwoPhaseCommitError("Token governance HMAC scaduto.")

def _parse_bound_ephemeral_parts(
    token: Optional[str], max_ttl_sec: int, expected_tier: Optional[str],
) -> Tuple[int, int, str, str, str, str, str]:
    parts = str(token or "").strip().split(":")
    if len(parts) not in (7, 8) or parts[0].lower() != "v2-bound" or not parts[1].isdigit() or not parts[2].isdigit():
        raise TwoPhaseCommitError("Token v2-bound malformato.")
    if len(parts) == 8:
        if parts[6].upper() != "TIER_C":
            raise TwoPhaseCommitError("Token v2-bound malformato.")
        tok_tier, sig_hex = "TIER_C", parts[7].lower()
    else:
        tok_tier, sig_hex = "TIER_B", parts[6].lower()
    if expected_tier is not None and tok_tier != _normalize_bound_tier(expected_tier):
        raise TwoPhaseCommitError(f"Token v2-bound tier mismatch: atteso {expected_tier}, ricevuto {tok_tier}.")
    tok_ttl = _validate_bound_ttl(int(parts[2]), cap=min(_EPHEMERAL_MAX_TTL_SEC, int(max_ttl_sec)))
    return int(parts[1]), tok_ttl, parts[3].lower(), _validate_bound_conv_id(parts[4]), parts[5].lower(), tok_tier, sig_hex

def verify_bound_ephemeral_token(
    token: Optional[str], reason: Optional[str], *, conv_id: Optional[str] = None,
    staging_manifest_sha256: Optional[str] = None, key_path: Optional[Union[str, Path]] = None,
    max_ttl_sec: int = _EPHEMERAL_MAX_TTL_SEC, consume_nonce: bool = True,
    expected_tier: Optional[str] = None,
) -> Dict[str, Any]:
    """Verifica fail-closed token v2-bound: manifest SHA-256, conv_id, tier, TTL <= 60s e nonce monouso."""
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise TwoPhaseCommitError("Override reason mancante per verifica token v2-bound.")
    if isinstance(max_ttl_sec, bool) or int(max_ttl_sec) <= 0:
        raise TwoPhaseCommitError("TTL token governance non valido.")
    expected_cid = _validate_bound_conv_id(conv_id)
    ts_int, tok_ttl, nonce_hex, tok_cid, tok_man, tok_tier, sig_hex = _parse_bound_ephemeral_parts(token, max_ttl_sec, expected_tier)
    if not is_valid_sha256_hex(tok_man):
        raise TwoPhaseCommitError("staging_manifest_sha256 non valido nel token v2-bound.")
    _assert_hex_token_parts(nonce_hex, sig_hex)
    if not hmac.compare_digest(tok_cid, expected_cid):
        raise TwoPhaseCommitError("Token v2-bound vincolato a conv_id diverso.")
    _verify_bound_manifest_match(tok_man, staging_manifest_sha256, token_version="v2")
    resolved = resolve_governance_hmac_key_path(key_path)
    _validate_token_window(ts_int, tok_ttl)
    payload = _build_bound_ephemeral_payload(ts_int, tok_ttl, nonce_hex, tok_cid, clean_reason, tok_man, tier=tok_tier)
    if not hmac.compare_digest(hmac.new(_read_hmac_key_bytes(resolved), payload, hashlib.sha256).hexdigest(), sig_hex):
        raise TwoPhaseCommitError("Firma HMAC token v2-bound non valida.")
    verify_or_consume_governance_nonce(nonce_hex, ts_int, tok_ttl, check_replay=True, consume=bool(consume_nonce))
    return {"valid": True, "version": "v2-bound", "tier": tok_tier, "ts": ts_int, "ttl_sec": tok_ttl, "conv_id": tok_cid, "nonce": nonce_hex, "reason": clean_reason, "staging_manifest_sha256": tok_man, "key_path": str(resolved)}

def _verify_governance_token_impl(
    token: Optional[str], reason: Optional[str], key_path: Optional[Union[str, Path]],
    ttl_sec: int, consume_nonce: bool, staging_manifest_sha256: Optional[str],
) -> Dict[str, Any]:
    if isinstance(ttl_sec, bool) or int(ttl_sec) <= 0:
        raise TwoPhaseCommitError("TTL token governance non valido.")
    if str(token or "").strip().lower().startswith("v2-bound:"):
        raise TwoPhaseCommitError("Token v2-bound non consentito su verify_governance_token: richiesto flusso Broker Tier B.")
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise TwoPhaseCommitError("Override reason mancante per verifica token governance.")
    ver, ts_int, nonce_hex, bound_manifest, sig_hex = _parse_token_parts(token)
    resolved = resolve_governance_hmac_key_path(key_path)
    key_bytes = _read_hmac_key_bytes(resolved)
    _validate_token_window(ts_int, ttl_sec)
    expected_sig = hmac.new(key_bytes, _build_token_payload(ver, ts_int, nonce_hex, clean_reason, bound_manifest), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig, sig_hex):
        raise TwoPhaseCommitError("Firma HMAC token governance non valida.")
    _verify_bound_manifest_match(bound_manifest, staging_manifest_sha256, token_version=ver)
    check_replay = is_nonce_replay_enforced(token_version=ver, consume_nonce=consume_nonce)
    verify_or_consume_governance_nonce(nonce_hex, ts_int, ttl_sec, check_replay=check_replay, consume=bool(consume_nonce))
    result: Dict[str, Any] = {"valid": True, "version": ver, "ts": ts_int, "nonce": nonce_hex, "reason": clean_reason, "key_path": str(resolved)}
    return {**result, "staging_manifest_sha256": bound_manifest} if bound_manifest is not None else result

def verify_governance_token(
    token: Optional[str], reason: Optional[str], key_path: Optional[Union[str, Path]] = None,
    ttl_sec: int = _DEFAULT_TTL_SEC, consume_nonce: bool = False, staging_manifest_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """Verifica in fail-closed firma HMAC-SHA256, TTL, binding manifest SHA-256 e anti-replay nonce."""
    return _verify_governance_token_impl(token, reason, key_path, ttl_sec, consume_nonce, staging_manifest_sha256)

def _authorize_bound_override(
    eff_token: Optional[str], clean_reason: str, conv_id: Optional[str],
    staging_manifest_sha256: Optional[str], key_path: Optional[Union[str, Path]],
    ttl_sec: int, allow_bound_ephemeral: bool, expected_tier: Optional[str] = None,
) -> Dict[str, Any]:
    if not allow_bound_ephemeral:
        raise TwoPhaseCommitError("Token v2-bound vietato quando attested_tier_b=False (richiesto flusso Broker Tier B).")
    return verify_bound_ephemeral_token(
        eff_token, clean_reason, conv_id=conv_id, staging_manifest_sha256=staging_manifest_sha256,
        key_path=key_path, max_ttl_sec=min(_EPHEMERAL_MAX_TTL_SEC, int(ttl_sec)), consume_nonce=True,
        expected_tier=expected_tier,
    )

def authorize_governance_override(
    reason: Optional[str], token: Optional[str], context_path: str,
    key_path: Optional[Union[str, Path]] = None, ttl_sec: int = _DEFAULT_TTL_SEC,
    consume_nonce: bool = False, staging_manifest_sha256: Optional[str] = None,
    *, conv_id: Optional[str] = None, allow_bound_ephemeral: bool = False,
    expected_tier: Optional[str] = None,
) -> Dict[str, Any]:
    """Valida motivo >= 8 char e token v2/v2-bound (rifiuta v1 in produzione) con anti-replay."""
    clean_reason = validate_override_reason(reason, context_path)
    eff_token = os.environ.get("NK_GOVERNANCE_TOKEN") if token is None else token
    tok_ver = str(eff_token or "").strip().split(":", 1)[0].lower()
    if tok_ver == "v1":
        raise TwoPhaseCommitError("Token governance v1 rifiutato in produzione: richiesto v2 o v2-bound.")
    if tok_ver == "v2-bound":
        return _authorize_bound_override(eff_token, clean_reason, conv_id, staging_manifest_sha256, key_path, ttl_sec, allow_bound_ephemeral, expected_tier=expected_tier)
    return verify_governance_token(
        eff_token, clean_reason, key_path=key_path, ttl_sec=ttl_sec,
        consume_nonce=is_nonce_replay_enforced(token_version=tok_ver, consume_nonce=consume_nonce),
        staging_manifest_sha256=staging_manifest_sha256,
    )
