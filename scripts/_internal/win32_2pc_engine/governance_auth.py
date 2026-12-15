#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Autenticazione crittografica HMAC-SHA256 esterna, store anti-replay nonce e audit anchor 2PC."""

from __future__ import annotations

import contextlib, contextvars, hashlib, hmac, json, math, os, re, secrets, sys, tempfile, time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple, Union

from _internal.nk_common.io import canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, ensure_ex06_dir_permissions, resolve_local_appdata_dir

from .constants import TwoPhaseCommitError, _replace_with_retry, _win_long_path, compute_sha256, validate_override_reason
from .mutex import Win32NamedMutex

_TOKEN_VERSION, _DEFAULT_TTL_SEC, _EPHEMERAL_MAX_TTL_SEC, _MAX_FUTURE_SKEW_SEC = "v1", 900, 60, 30
_SUPPORTED_TOKEN_VERSIONS = frozenset(("v1", "v2"))
_SUPPORTED_BOUND_TIERS = frozenset(("TIER_B", "TIER_C"))
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
_GOV_KEY_MUTEX_NAME = "Local\\NK_GovernanceHmacKey"
_CONV_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_NONCE_CLOCK_SKEW_SEC = 60
_ACTIVE_BATCH_NONCES: contextvars.ContextVar[Optional[Set[str]]] = contextvars.ContextVar("nk_gov_batch_nonces", default=None)
_ACTIVE_NONCE_ENFORCE: contextvars.ContextVar[bool] = contextvars.ContextVar("nk_gov_nonce_enforce", default=False)
_DEFER_BATCH_NONCE_COMMIT: contextvars.ContextVar[bool] = contextvars.ContextVar("nk_gov_defer_nonce", default=False)
_PENDING_BATCH_NONCES: contextvars.ContextVar[Optional[Dict[str, Tuple[int, Path]]]] = contextvars.ContextVar("nk_gov_pending_nonces", default=None)


def resolve_governance_nonce_store_path(
    store_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve in sicurezza il percorso dello store persistente dei nonce governance."""
    from _internal.nk_common.governance_seal import resolve_temp_only_env_override

    if store_path is not None:
        cand = Path(store_path)
    elif (env_override := resolve_temp_only_env_override("NK_GOVERNANCE_NONCE_STORE_PATH", repo_root=repo_root)) is not None:
        cand = env_override
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "governance_nonces.json"
    if cand.is_symlink() or is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise TwoPhaseCommitError(f"Reparse point vietato su store nonce governance: {cand}")
    return cand.resolve()


def is_nonce_replay_enforced(*, token_version: str = "v1", consume_nonce: bool = False, active_session: bool = False) -> bool:
    """True se il controllo anti-replay sul nonce deve essere applicato in modo strict."""
    env_flag = os.environ.get("NK_GOVERNANCE_NONCE_ENFORCE", "").strip() == "1"
    ver = str(token_version or "v1").strip().lower()
    return bool(consume_nonce or ver == "v2" or active_session or _ACTIVE_NONCE_ENFORCE.get() or env_flag)


@contextlib.contextmanager
def governance_batch_nonce_scope(enforce: bool = False, *, defer_commit: bool = False) -> Iterator[None]:
    """Consente riutilizzo controllato nel batch 2PC con commit differito Goldilocks opzionale."""
    tok_nonces = _ACTIVE_BATCH_NONCES.set(set())
    tok_enforce = _ACTIVE_NONCE_ENFORCE.set(bool(enforce) or _ACTIVE_NONCE_ENFORCE.get())
    tok_defer = _DEFER_BATCH_NONCE_COMMIT.set(bool(defer_commit))
    tok_pending = _PENDING_BATCH_NONCES.set({})
    try:
        yield
    finally:
        _PENDING_BATCH_NONCES.reset(tok_pending)
        _DEFER_BATCH_NONCE_COMMIT.reset(tok_defer)
        _ACTIVE_NONCE_ENFORCE.reset(tok_enforce)
        _ACTIVE_BATCH_NONCES.reset(tok_nonces)


def _reject_nonce_json_constant(raw_const: str) -> None:
    raise TwoPhaseCommitError(f"Costante JSON non valida nello store nonce governance: {raw_const!r}")


def _validate_nonce_expiry_entry(k: Any, exp: Any, resolved: Path) -> int:
    if not isinstance(k, str) or isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise TwoPhaseCommitError(f"Voce nonce governance non valida o corrotta ({resolved}): key={k!r}")
    exp_f = float(exp)
    if not math.isfinite(exp_f):
        raise TwoPhaseCommitError(f"Scadenza nonce non finita ({resolved}): key={k!r}")
    return int(exp_f)


def _load_active_nonces(resolved: Path, now_ts: int) -> Dict[str, int]:
    if not resolved.exists():
        return {}
    try:
        raw_text = resolved.read_text(encoding="utf-8-sig")
        raw_obj = json.loads(raw_text, parse_constant=_reject_nonce_json_constant) if raw_text.strip() else {}
    except TwoPhaseCommitError:
        raise
    except (OSError, ValueError, OverflowError) as exc:
        raise TwoPhaseCommitError(f"Nonce store governance corrotto o illeggibile ({resolved}): {exc}") from exc
    if not isinstance(raw_obj, dict):
        raise TwoPhaseCommitError(f"Formato nonce store governance non valido ({resolved}): atteso oggetto JSON.")
    validated = ((k, _validate_nonce_expiry_entry(k, exp, resolved)) for k, exp in raw_obj.items())
    return {k: exp_i for k, exp_i in validated if exp_i > now_ts}


def _atomic_write_nonces(resolved: Path, records: Dict[str, int]) -> None:
    resolved.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(records, sort_keys=True, separators=(",", ":"), allow_nan=False)
    fd, tmp_name = tempfile.mkstemp(prefix=".nonce_", suffix=".tmp", dir=str(resolved.parent), text=True)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(tmp_path, resolved)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def flush_pending_batch_nonces() -> int:
    """Consuma su disco i nonce differiti dello scope corrente subito prima dello swap FS."""
    pending = _PENDING_BATCH_NONCES.get()
    if not pending:
        return 0
    by_store: Dict[Path, Dict[str, int]] = {}
    for nonce_hex, (expiry_ts, store_p) in pending.items():
        by_store.setdefault(store_p, {})[nonce_hex] = int(expiry_ts)
    now_ts, burned = int(time.time()), 0
    for resolved, entries in by_store.items():
        with Win32NamedMutex(resolved, timeout_ms=5000, is_path=True):
            active = _load_active_nonces(resolved, now_ts)
            for clean_nonce, exp_ts in entries.items():
                if clean_nonce in active:
                    raise TwoPhaseCommitError(f"Replay rilevato per token governance (nonce {clean_nonce[:8]} gia consumato).")
                active[clean_nonce] = exp_ts
                burned += 1
            _atomic_write_nonces(resolved, active)
    pending.clear()
    return burned


def _record_nonce_consumption(clean_nonce: str, expiry_ts: int, resolved: Path, active: Dict[str, int], batch_seen: Optional[Set[str]]) -> None:
    pending = _PENDING_BATCH_NONCES.get()
    if _DEFER_BATCH_NONCE_COMMIT.get() and pending is not None:
        pending[clean_nonce] = (expiry_ts, resolved)
    else:
        active[clean_nonce] = expiry_ts
        _atomic_write_nonces(resolved, active)
    if batch_seen is not None:
        batch_seen.add(clean_nonce)


def verify_or_consume_governance_nonce(
    nonce_hex: str, ts_int: int, ttl_sec: int, *, check_replay: bool = False,
    consume: bool = False, store_path: Optional[Union[str, Path]] = None, repo_root: Optional[Union[str, Path]] = None,
) -> bool:
    """Verifica o consuma (immediato o differito Goldilocks) il nonce anti-replay HMAC."""
    if not check_replay and not consume:
        return True
    clean_nonce = str(nonce_hex or "").strip().lower()
    if not clean_nonce:
        raise TwoPhaseCommitError("Nonce governance vuoto durante controllo anti-replay.")
    batch_seen = _ACTIVE_BATCH_NONCES.get()
    if batch_seen is not None and clean_nonce in batch_seen:
        return True
    resolved, now_ts = resolve_governance_nonce_store_path(store_path, repo_root=repo_root), int(time.time())
    expiry_ts = max(now_ts + 1, int(ts_int) + max(1, int(ttl_sec)) + _NONCE_CLOCK_SKEW_SEC)
    with Win32NamedMutex(resolved, timeout_ms=5000, is_path=True):
        active = _load_active_nonces(resolved, now_ts)
        if clean_nonce in active:
            raise TwoPhaseCommitError(f"Replay rilevato per token governance (nonce {clean_nonce[:8]} gia consumato).")
        if consume:
            _record_nonce_consumption(clean_nonce, expiry_ts, resolved, active, batch_seen)
    return True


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


def resolve_governance_hmac_key_path(
    key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve il percorso esterno della chiave HMAC EX-06 delegando a governance_seal (no env override arbitrario)."""
    from _internal.nk_common.governance_seal import resolve_governance_hmac_key_path as _resolve_seal_key

    try:
        return _resolve_seal_key(key_path, repo_root=repo_root)
    except OSError as exc:
        raise TwoPhaseCommitError(str(exc)) from exc


def _read_hmac_key_bytes(resolved_path: Path) -> bytes:
    """Legge la chiave HMAC fail-closed se assente, symlink/reparse o vuota."""
    if resolved_path.is_symlink() or is_reparse_entry(resolved_path) or not resolved_path.exists() or not resolved_path.is_file():
        raise TwoPhaseCommitError(f"Chiave HMAC governance assente o non valida: {resolved_path}")
    raw = resolved_path.read_bytes().strip()
    if not raw:
        raise TwoPhaseCommitError(f"Chiave HMAC governance vuota o non valida: {resolved_path}")
    return raw


def _create_gov_key_exclusive(resolved: Path) -> None:
    """Crea la chiave HMAC governance atomicamente con O_CREAT|O_EXCL e fsync."""
    ensure_ex06_dir_permissions(resolved.parent)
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
    if sys.platform != "win32" and resolved.is_file():
        os.chmod(resolved, 0o600)


def _ensure_gov_key_under_lock(resolved: Path) -> Path:
    if resolved.exists():
        _read_hmac_key_bytes(resolved)
        return resolved
    _create_gov_key_exclusive(resolved)
    return resolved


def ensure_governance_hmac_key(
    key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Crea la chiave HMAC esterna sotto mutex con O_EXCL e verifica reparse."""
    resolved = resolve_governance_hmac_key_path(key_path, repo_root=repo_root)
    with FailClosedNamedMutex(_GOV_KEY_MUTEX_NAME, wait_ms=5000):
        return _ensure_gov_key_under_lock(resolved)


def _validate_nonce_and_ts(ts: Optional[int], nonce: Optional[str]) -> Tuple[int, str]:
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
    ver = str(token_version or _TOKEN_VERSION).strip().lower()
    if ver not in _SUPPORTED_TOKEN_VERSIONS:
        raise TwoPhaseCommitError(f"Versione token governance non supportata: {ver}")
    return ver


def _build_token_payload(ver: str, ts_val: int, nonce_val: str, clean_reason: str, manifest_sha256: Optional[str] = None) -> bytes:
    if ver == "v1":
        return f"{ts_val}:{nonce_val}:{clean_reason}".encode("utf-8")
    if manifest_sha256:
        return b"v2-bound:" + canonical_json_bytes({"v": "v2", "ts": ts_val, "nonce": nonce_val, "reason": clean_reason, "manifest": manifest_sha256}, exc_cls=TwoPhaseCommitError)
    return b"v2-unbound:" + canonical_json_bytes({"v": "v2", "ts": ts_val, "nonce": nonce_val, "reason": clean_reason}, exc_cls=TwoPhaseCommitError)


def _build_bound_ephemeral_payload(ts_val: int, ttl_val: int, nonce_val: str, conv_id: str, clean_reason: str, manifest_sha256: str, *, tier: str = "TIER_B") -> bytes:
    body: Dict[str, Any] = {"v": "v2-bound", "ts": ts_val, "ttl": ttl_val, "nonce": nonce_val, "conv_id": conv_id, "reason": clean_reason, "manifest": manifest_sha256}
    if tier == "TIER_C":
        body["tier"] = "TIER_C"
    return b"v2-bound-ephemeral:" + canonical_json_bytes(body, exc_cls=TwoPhaseCommitError)


def _normalize_bound_manifest_sha(ver: str, staging_manifest_sha256: Optional[str]) -> Optional[str]:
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
    *, repo_root: Optional[Union[str, Path]] = None,
) -> str:
    """Genera un token firmato <v1|v2>:<ts>:<nonce_hex>[:<manifest_sha256>]:<hmac_sha256_hex>."""
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise TwoPhaseCommitError("Override reason mancante per mint token governance.")
    ver = _normalize_token_version(token_version)
    clean_manifest = _normalize_bound_manifest_sha(ver, staging_manifest_sha256)
    resolved = resolve_governance_hmac_key_path(key_path, repo_root=repo_root)
    if not resolved.exists():
        resolved = ensure_governance_hmac_key(resolved, repo_root=repo_root)
    eff_ts, eff_nonce = _validate_nonce_and_ts(ts, nonce)
    sig = hmac.new(_read_hmac_key_bytes(resolved), _build_token_payload(ver, eff_ts, eff_nonce, clean_reason, clean_manifest), hashlib.sha256).hexdigest()
    return f"{ver}:{eff_ts}:{eff_nonce}:{f'{clean_manifest}:{sig}' if clean_manifest is not None else sig}"


def mint_bound_ephemeral_token(
    reason: str, conv_id: str, staging_manifest_sha256: str, *,
    ttl_sec: int = _EPHEMERAL_MAX_TTL_SEC, key_path: Optional[Union[str, Path]] = None,
    ts: Optional[int] = None, nonce: Optional[str] = None, tier: str = "TIER_B",
    repo_root: Optional[Union[str, Path]] = None,
) -> str:
    """Conia un token effimero v2-bound: legato a manifest SHA-256, conv_id, nonce, tier e TTL <= 60s."""
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise TwoPhaseCommitError("Override reason mancante per mint token v2-bound.")
    eff_tier, clean_cid = _normalize_bound_tier(tier), _validate_bound_conv_id(conv_id)
    clean_manifest = _normalize_bound_manifest_sha("v2", staging_manifest_sha256)
    if clean_manifest is None:
        raise TwoPhaseCommitError("staging_manifest_sha256 obbligatorio per token v2-bound.")
    eff_ttl, (eff_ts, eff_nonce) = _validate_bound_ttl(ttl_sec), _validate_nonce_and_ts(ts, nonce)
    resolved = resolve_governance_hmac_key_path(key_path, repo_root=repo_root)
    if not resolved.exists():
        resolved = ensure_governance_hmac_key(resolved, repo_root=repo_root)
    sig = hmac.new(_read_hmac_key_bytes(resolved), _build_bound_ephemeral_payload(eff_ts, eff_ttl, eff_nonce, clean_cid, clean_reason, clean_manifest, tier=eff_tier), hashlib.sha256).hexdigest()
    return f"v2-bound:{eff_ts}:{eff_ttl}:{eff_nonce}:{clean_cid}:{clean_manifest}:TIER_C:{sig}" if eff_tier == "TIER_C" else f"v2-bound:{eff_ts}:{eff_ttl}:{eff_nonce}:{clean_cid}:{clean_manifest}:{sig}"


def _assert_hex_token_parts(nonce_s: str, sig_s: str) -> None:
    if not _is_hex_str(nonce_s) or not is_valid_sha256_hex(sig_s):
        raise TwoPhaseCommitError("Token governance HMAC con nonce o firma non valida.")


def _extract_v2_manifest_part(parts: List[str], ver: str) -> Optional[str]:
    if len(parts) != 5:
        return None
    if ver != "v2" or not is_valid_sha256_hex(parts[3]):
        raise TwoPhaseCommitError("Token governance HMAC v2 con binding manifest SHA-256 non valido.")
    return parts[3].lower()


def _parse_token_parts(token: Optional[str]) -> Tuple[str, int, str, Optional[str], str]:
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


def _verify_bound_manifest_match(bound_manifest: Optional[str], staging_manifest_sha256: Optional[str], *, token_version: str = "v1") -> None:
    if bound_manifest is None:
        _assert_unbound_v2_allowed(token_version, staging_manifest_sha256)
        return
    exp_m = str(staging_manifest_sha256 or "").strip().lower()
    if not is_valid_sha256_hex(exp_m) or not hmac.compare_digest(bound_manifest, exp_m):
        raise TwoPhaseCommitError("Token governance v2 vincolato a staging_manifest_sha256 diverso o assente.")


def _validate_token_window(ts_int: int, ttl_sec: int) -> None:
    if isinstance(ttl_sec, bool) or int(ttl_sec) <= 0:
        raise TwoPhaseCommitError("TTL token governance non valido.")
    now = int(time.time())
    if ts_int - now > _MAX_FUTURE_SKEW_SEC:
        raise TwoPhaseCommitError("Token governance HMAC nel futuro (> 30s).")
    if now - ts_int > int(ttl_sec):
        raise TwoPhaseCommitError("Token governance HMAC scaduto.")


def _parse_bound_ephemeral_parts(token: Optional[str], max_ttl_sec: int, expected_tier: Optional[str]) -> Tuple[int, int, str, str, str, str, str]:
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
    max_ttl_sec: int = _EPHEMERAL_MAX_TTL_SEC, consume_nonce: bool = True, expected_tier: Optional[str] = None,
    repo_root: Optional[Union[str, Path]] = None,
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
    resolved = resolve_governance_hmac_key_path(key_path, repo_root=repo_root)
    _validate_token_window(ts_int, tok_ttl)
    payload = _build_bound_ephemeral_payload(ts_int, tok_ttl, nonce_hex, tok_cid, clean_reason, tok_man, tier=tok_tier)
    if not hmac.compare_digest(hmac.new(_read_hmac_key_bytes(resolved), payload, hashlib.sha256).hexdigest(), sig_hex):
        raise TwoPhaseCommitError("Firma HMAC token v2-bound non valida.")
    verify_or_consume_governance_nonce(nonce_hex, ts_int, tok_ttl, check_replay=True, consume=bool(consume_nonce), repo_root=repo_root)
    return {"valid": True, "version": "v2-bound", "tier": tok_tier, "ts": ts_int, "ttl_sec": tok_ttl, "conv_id": tok_cid, "nonce": nonce_hex, "reason": clean_reason, "staging_manifest_sha256": tok_man, "key_path": str(resolved)}


def _verify_governance_token_impl(
    token: Optional[str], reason: Optional[str], key_path: Optional[Union[str, Path]] = None,
    ttl_sec: int = _DEFAULT_TTL_SEC, consume_nonce: bool = False, staging_manifest_sha256: Optional[str] = None,
    *, repo_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    if isinstance(ttl_sec, bool) or int(ttl_sec) <= 0:
        raise TwoPhaseCommitError("TTL token governance non valido.")
    if str(token or "").strip().lower().startswith("v2-bound:"):
        raise TwoPhaseCommitError("Token v2-bound non consentito su verify_governance_token: richiesto flusso Broker Tier B.")
    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise TwoPhaseCommitError("Override reason mancante per verifica token governance.")
    ver, ts_int, nonce_hex, bound_manifest, sig_hex = _parse_token_parts(token)
    resolved = resolve_governance_hmac_key_path(key_path, repo_root=repo_root)
    key_bytes = _read_hmac_key_bytes(resolved)
    _validate_token_window(ts_int, ttl_sec)
    if not hmac.compare_digest(hmac.new(key_bytes, _build_token_payload(ver, ts_int, nonce_hex, clean_reason, bound_manifest), hashlib.sha256).hexdigest(), sig_hex):
        raise TwoPhaseCommitError("Firma HMAC token governance non valida.")
    _verify_bound_manifest_match(bound_manifest, staging_manifest_sha256, token_version=ver)
    check_replay = is_nonce_replay_enforced(token_version=ver, consume_nonce=consume_nonce)
    verify_or_consume_governance_nonce(nonce_hex, ts_int, ttl_sec, check_replay=check_replay, consume=bool(consume_nonce), repo_root=repo_root)
    result: Dict[str, Any] = {"valid": True, "version": ver, "ts": ts_int, "nonce": nonce_hex, "reason": clean_reason, "key_path": str(resolved)}
    return {**result, "staging_manifest_sha256": bound_manifest} if bound_manifest is not None else result


def verify_governance_token(
    token: Optional[str], reason: Optional[str], key_path: Optional[Union[str, Path]] = None,
    ttl_sec: int = _DEFAULT_TTL_SEC, consume_nonce: bool = False, staging_manifest_sha256: Optional[str] = None,
    *, repo_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Verifica in fail-closed firma HMAC-SHA256, TTL, binding manifest SHA-256 e anti-replay nonce."""
    return _verify_governance_token_impl(token, reason, key_path, ttl_sec, consume_nonce, staging_manifest_sha256, repo_root=repo_root)


def _authorize_bound_override(
    eff_token: Optional[str], clean_reason: str, conv_id: Optional[str],
    staging_manifest_sha256: Optional[str], key_path: Optional[Union[str, Path]],
    ttl_sec: int, allow_bound_ephemeral: bool, expected_tier: Optional[str] = None,
    repo_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    if not allow_bound_ephemeral:
        raise TwoPhaseCommitError("Token v2-bound vietato quando attested_tier_b=False (richiesto flusso Broker Tier B).")
    return verify_bound_ephemeral_token(eff_token, clean_reason, conv_id=conv_id, staging_manifest_sha256=staging_manifest_sha256, key_path=key_path, max_ttl_sec=min(_EPHEMERAL_MAX_TTL_SEC, int(ttl_sec)), consume_nonce=True, expected_tier=expected_tier, repo_root=repo_root)


def authorize_governance_override(
    reason: Optional[str], token: Optional[str], context_path: str,
    key_path: Optional[Union[str, Path]] = None, ttl_sec: int = _DEFAULT_TTL_SEC,
    consume_nonce: bool = False, staging_manifest_sha256: Optional[str] = None,
    *, conv_id: Optional[str] = None, allow_bound_ephemeral: bool = False, expected_tier: Optional[str] = None,
    repo_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Valida motivo >= 8 char e token v2/v2-bound (rifiuta v1 in produzione) con anti-replay."""
    clean_reason = validate_override_reason(reason, context_path)
    eff_token = os.environ.get("NK_GOVERNANCE_TOKEN") if token is None else token
    tok_ver = str(eff_token or "").strip().split(":", 1)[0].lower()
    if tok_ver == "v1":
        raise TwoPhaseCommitError("Token governance v1 rifiutato in produzione: richiesto v2 o v2-bound.")
    if tok_ver == "v2-bound":
        return _authorize_bound_override(eff_token, clean_reason, conv_id, staging_manifest_sha256, key_path, ttl_sec, allow_bound_ephemeral, expected_tier=expected_tier, repo_root=repo_root)
    return verify_governance_token(eff_token, clean_reason, key_path=key_path, ttl_sec=ttl_sec, consume_nonce=is_nonce_replay_enforced(token_version=tok_ver, consume_nonce=consume_nonce), staging_manifest_sha256=staging_manifest_sha256, repo_root=repo_root)


def _append_anchor_jsonl(repo_root: Union[str, Path], payload: Dict[str, Any]) -> None:
    anchor_dir = Path(repo_root).resolve() / "nk_tracking" / "anchor"
    anchor_dir.mkdir(parents=True, exist_ok=True)
    anchor_file = anchor_dir / "session_anchor.jsonl"
    with Win32NamedMutex(anchor_file, timeout_ms=5000):
        with open(_win_long_path(anchor_file), "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())


def record_session_anchor_commit(
    repo_root: Union[str, Path], milestone_id: str, committed_files: List[Dict[str, Any]], deleted_files: Optional[List[str]] = None,
) -> None:
    """Registra una voce di commit ufficiale in session_anchor.jsonl sotto Win32NamedMutex."""
    committed_names, del_list, eff_ms = [f["relative_path"] for f in committed_files], list(deleted_files or []), milestone_id or "2PC_PROMOTE"
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    _append_anchor_jsonl(repo_root, {
        "timestamp": now_iso, "ts": now_iso, "event": "2PC_ATOMIC_PROMOTION", "act": "SYNC",
        "milestone": eff_ms, "milestone_id": eff_ms, "target": eff_ms, "node": "NK-Orchestrator", "skill": "NK-Orchestrator",
        "promoted_files_count": len(committed_files), "committed_files": committed_names, "deleted_files": del_list,
        "summary": f"Win32 2PC Atomic Promotion ({eff_ms}): {len(committed_files)} files promoted.",
        "detail": f"Atomic 2PC promotion to production. {len(committed_files)} files committed, {len(del_list)} deleted.", "status": "OK",
    })


def record_governance_override_audit(
    repo_root: Union[str, Path], milestone_id: str, reason: str, overridden_paths: List[str],
) -> Dict[str, Any]:
    """Registra una voce firmata SHA-256 per ogni override di governance in session_anchor.jsonl."""
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    payload: Dict[str, Any] = {
        "timestamp": now_iso, "ts": now_iso, "event": "GOVERNANCE_OVERRIDE", "act": "OVERRIDE_AUDIT",
        "milestone_id": milestone_id or "2PC_PROMOTE", "override_reason": str(reason).strip(),
        "overridden_paths": sorted(set(overridden_paths)), "pid": os.getpid(),
    }
    payload["audit_sha256"] = compute_sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    _append_anchor_jsonl(repo_root, payload)
    return payload
