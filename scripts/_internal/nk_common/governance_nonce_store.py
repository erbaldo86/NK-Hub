# [ROLE]: Pure-stdlib anti-replay governance nonce store with named mutex and batch defer.
"""Persistent HMAC governance nonce anti-replay store (-I -S pure stdlib, zero 2PC deps)."""

from __future__ import annotations

import contextlib
import contextvars
import json
import math
import os
import re
import secrets
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Set, Tuple, Type, Union

from _internal.nk_common.governance_seal import (
    resolve_governance_hmac_key_path as _resolve_seal_key,
    resolve_temp_only_env_override,
)
from _internal.nk_common.io import (
    atomic_write_bytes,
    is_reparse_entry,
    no_dup_pairs_hook,
    win_long_path,
)
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    ensure_ex06_dir_permissions,
    get_named_mutex_name,
    resolve_local_appdata_dir,
)


class GovernanceTokenError(RuntimeError):
    """Raised when governance HMAC token or nonce verification fails closed."""


_NONCE_CLOCK_SKEW_SEC = 60
_NONCE_MUTEX_WAIT_MS = 5000
_GOV_KEY_MUTEX_NAME = "Local\\NK_GovernanceHmacKey"
_EPHEMERAL_MAX_TTL_SEC = 60
_SUPPORTED_BOUND_TIERS = frozenset(("TIER_B", "TIER_C"))
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
_CONV_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ACTIVE_BATCH_NONCES: contextvars.ContextVar[Optional[Set[str]]] = contextvars.ContextVar(
    "nk_gov_batch_nonces", default=None
)
_ACTIVE_NONCE_ENFORCE: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "nk_gov_nonce_enforce", default=False
)
_DEFER_BATCH_NONCE_COMMIT: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "nk_gov_defer_nonce", default=False
)
_PENDING_BATCH_NONCES: contextvars.ContextVar[Optional[Dict[str, Tuple[int, Path]]]] = (
    contextvars.ContextVar("nk_gov_pending_nonces", default=None)
)


def _nonce_mutex(resolved: Path) -> FailClosedNamedMutex:
    mutex_name = get_named_mutex_name(resolved, "Local\\NK_GovNonce", chars=12)
    return FailClosedNamedMutex(mutex_name, wait_ms=_NONCE_MUTEX_WAIT_MS)


def resolve_governance_nonce_store_path(
    store_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
    exc_cls: Type[Exception] = GovernanceTokenError,
) -> Path:
    """Resolve the persistent governance nonce store path with reparse guards."""
    try:
        if store_path is not None:
            cand = Path(store_path)
        elif (
            env_override := resolve_temp_only_env_override(
                "NK_GOVERNANCE_NONCE_STORE_PATH", repo_root=repo_root
            )
        ) is not None:
            cand = env_override
        else:
            cand = resolve_local_appdata_dir() / "nk_hub" / "governance_nonces.json"
        if cand.is_symlink() or is_reparse_entry(cand) or is_reparse_entry(cand.parent):
            raise exc_cls(f"Reparse point vietato su store nonce governance: {cand}")
        return cand.resolve()
    except exc_cls:
        raise
    except (OSError, ValueError) as exc:
        raise exc_cls(f"Percorso store nonce governance non valido: {exc}") from exc


def is_nonce_replay_enforced(
    *,
    token_version: str = "v1",
    consume_nonce: bool = False,
    active_session: bool = False,
) -> bool:
    """Return True when strict anti-replay enforcement must be applied for the nonce."""
    env_flag = os.environ.get("NK_GOVERNANCE_NONCE_ENFORCE", "").strip() == "1"
    ver = str(token_version or "v1").strip().lower()
    return bool(
        consume_nonce or ver == "v2" or active_session or _ACTIVE_NONCE_ENFORCE.get() or env_flag
    )


@contextlib.contextmanager
def governance_batch_nonce_scope(
    enforce: bool = False, *, defer_commit: bool = False
) -> Iterator[None]:
    """Allow controlled nonce reuse inside a 2PC batch with optional deferred commit."""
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


def _validate_nonce_expiry_entry(
    key: Any, exp: Any, resolved: Path, exc_cls: Type[Exception]
) -> int:
    if not isinstance(key, str) or isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise exc_cls(f"Voce nonce governance non valida o corrotta ({resolved}): key={key!r}")
    try:
        exp_f = float(exp)
    except OverflowError as exc:
        raise exc_cls(f"Scadenza nonce fuori range ({resolved}): key={key!r}") from exc
    if not math.isfinite(exp_f):
        raise exc_cls(f"Scadenza nonce non finita ({resolved}): key={key!r}")
    return int(exp_f)


def _load_active_nonces(
    resolved: Path, now_ts: int, exc_cls: Type[Exception] = GovernanceTokenError
) -> Dict[str, int]:
    def _reject_const(raw_const: str) -> None:
        raise exc_cls(f"Costante JSON non valida nello store nonce governance: {raw_const!r}")

    try:
        lp = Path(win_long_path(resolved))
        if not lp.exists():
            return {}
        raw_text = lp.read_text(encoding="utf-8-sig")
        raw_obj = (
            json.loads(raw_text, parse_constant=_reject_const, object_pairs_hook=no_dup_pairs_hook)
            if raw_text.strip()
            else {}
        )
    except exc_cls:
        raise
    except (OSError, ValueError, OverflowError) as exc:
        raise exc_cls(f"Nonce store governance corrotto o illeggibile ({resolved}): {exc}") from exc
    if not isinstance(raw_obj, dict):
        raise exc_cls(
            f"Formato nonce store governance non valido ({resolved}): atteso oggetto JSON."
        )
    validated = (
        (k, _validate_nonce_expiry_entry(k, exp, resolved, exc_cls)) for k, exp in raw_obj.items()
    )
    return {k: exp_i for k, exp_i in validated if exp_i > now_ts}


def _atomic_write_nonces(
    resolved: Path, records: Dict[str, int], exc_cls: Type[Exception] = GovernanceTokenError
) -> None:
    payload = json.dumps(records, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )
    try:
        ok, err = atomic_write_bytes(
            resolved,
            payload,
            ensure_parent=True,
            fsync_data=True,
            reparse_check=is_reparse_entry,
        )
    except OSError as exc:
        raise exc_cls(
            f"Scrittura atomica store nonce governance fallita ({resolved}): {exc}"
        ) from exc
    if not ok:
        raise exc_cls(f"Scrittura atomica store nonce governance fallita ({resolved}): {err}")


def _flush_store_entries(
    resolved: Path, entries: Dict[str, int], now_ts: int, exc_cls: Type[Exception]
) -> int:
    burned = 0
    try:
        with _nonce_mutex(resolved):
            active = _load_active_nonces(resolved, now_ts, exc_cls)
            for clean_nonce, exp_ts in entries.items():
                if clean_nonce in active:
                    msg = (
                        "Replay rilevato per token governance "
                        f"(nonce {clean_nonce[:8]} gia consumato)."
                    )
                    raise exc_cls(msg)
                active[clean_nonce] = exp_ts
                burned += 1
            _atomic_write_nonces(resolved, active, exc_cls)
    except (TimeoutError, OSError) as exc:
        raise exc_cls(f"Mutex o I/O store nonce governance fallito ({resolved}): {exc}") from exc
    return burned


def flush_pending_batch_nonces(*, exc_cls: Type[Exception] = GovernanceTokenError) -> int:
    """Persist deferred batch nonces immediately before atomic filesystem swap."""
    pending = _PENDING_BATCH_NONCES.get()
    if not pending:
        return 0
    by_store: Dict[Path, Dict[str, int]] = {}
    for nonce_hex, (expiry_ts, store_p) in pending.items():
        by_store.setdefault(store_p, {})[nonce_hex] = int(expiry_ts)
    now_ts, burned = int(time.time()), 0
    for resolved, entries in by_store.items():
        burned += _flush_store_entries(resolved, entries, now_ts, exc_cls)
        for clean_nonce in entries:
            pending.pop(clean_nonce, None)
    return burned


def _record_nonce_consumption(
    clean_nonce: str,
    expiry_ts: int,
    resolved: Path,
    active: Dict[str, int],
    batch_seen: Optional[Set[str]],
    exc_cls: Type[Exception] = GovernanceTokenError,
) -> None:
    pending = _PENDING_BATCH_NONCES.get()
    if _DEFER_BATCH_NONCE_COMMIT.get() and pending is not None:
        pending[clean_nonce] = (expiry_ts, resolved)
    else:
        active[clean_nonce] = expiry_ts
        _atomic_write_nonces(resolved, active, exc_cls)
    if batch_seen is not None:
        batch_seen.add(clean_nonce)


def verify_or_consume_governance_nonce(
    nonce_hex: str,
    ts_int: int,
    ttl_sec: int,
    *,
    check_replay: bool = False,
    consume: bool = False,
    store_path: Optional[Union[str, Path]] = None,
    repo_root: Optional[Union[str, Path]] = None,
    exc_cls: Type[Exception] = GovernanceTokenError,
) -> bool:
    """Verify or consume an HMAC anti-replay nonce (immediate or deferred batch scope)."""
    if not check_replay and not consume:
        return True
    clean_nonce = str(nonce_hex or "").strip().lower()
    if not clean_nonce:
        raise exc_cls("Nonce governance vuoto durante controllo anti-replay.")
    batch_seen = _ACTIVE_BATCH_NONCES.get()
    if batch_seen is not None and clean_nonce in batch_seen:
        return True
    resolved = resolve_governance_nonce_store_path(store_path, repo_root=repo_root, exc_cls=exc_cls)
    now_ts = int(time.time())
    expiry_ts = max(now_ts + 1, int(ts_int) + max(1, int(ttl_sec)) + _NONCE_CLOCK_SKEW_SEC)
    try:
        with _nonce_mutex(resolved):
            active = _load_active_nonces(resolved, now_ts, exc_cls)
            if clean_nonce in active:
                msg = (
                    f"Replay rilevato per token governance (nonce {clean_nonce[:8]} gia consumato)."
                )
                raise exc_cls(msg)
            if consume:
                _record_nonce_consumption(
                    clean_nonce, expiry_ts, resolved, active, batch_seen, exc_cls
                )
    except (TimeoutError, OSError) as exc:
        raise exc_cls(f"Mutex o I/O store nonce governance fallito ({resolved}): {exc}") from exc
    return True


def validate_override_reason(
    reason: Optional[str],
    context_path: str,
    *,
    exc_cls: Type[Exception] = GovernanceTokenError,
) -> str:
    """Require a non-empty reason (>= 8 chars) for every governance override."""
    if not isinstance(reason, str) or len(reason.strip()) < 8:
        raise exc_cls(
            f"Override di governance bloccato per {context_path}: "
            "richiesto --override-reason (>= 8 caratteri)."
        )
    return reason.strip()


def resolve_governance_hmac_key_path(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
    exc_cls: Type[Exception] = GovernanceTokenError,
) -> Path:
    """Resolve the external EX-06 governance HMAC key path without arbitrary env overrides."""
    try:
        return _resolve_seal_key(key_path, repo_root=repo_root)
    except OSError as exc:
        raise exc_cls(str(exc)) from exc


def read_governance_hmac_key_bytes(
    resolved_path: Path, *, exc_cls: Type[Exception] = GovernanceTokenError
) -> bytes:
    """Read the governance HMAC key fail-closed if missing, reparse/symlink, or empty."""
    invalid = (
        resolved_path.is_symlink()
        or is_reparse_entry(resolved_path)
        or not resolved_path.exists()
        or not resolved_path.is_file()
    )
    if invalid:
        raise exc_cls(f"Chiave HMAC governance assente o non valida: {resolved_path}")
    raw = resolved_path.read_bytes().strip()
    if not raw:
        raise exc_cls(f"Chiave HMAC governance vuota o non valida: {resolved_path}")
    return raw


def _create_gov_key_exclusive(resolved: Path, exc_cls: Type[Exception]) -> None:
    ensure_ex06_dir_permissions(resolved.parent)
    bad_dir = (
        resolved.parent.is_symlink()
        or is_reparse_entry(resolved.parent)
        or is_reparse_entry(resolved)
    )
    if bad_dir:
        raise exc_cls(f"Reparse point vietato su directory chiave governance: {resolved.parent}")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(str(win_long_path(resolved)), flags, 0o600)
    except FileExistsError:
        read_governance_hmac_key_bytes(resolved, exc_cls=exc_cls)
        return
    try:
        payload = secrets.token_hex(32).encode("ascii")
        view, written = memoryview(payload), 0
        while written < len(view):
            if (n_w := os.write(fd, view[written:])) <= 0:
                raise exc_cls("Short write su chiave HMAC governance.")
            written += n_w
        os.fsync(fd)
    finally:
        os.close(fd)
    if sys.platform != "win32" and resolved.is_file():
        os.chmod(resolved, 0o600)


def _ensure_gov_key_under_lock(resolved: Path, exc_cls: Type[Exception]) -> Path:
    if resolved.exists():
        read_governance_hmac_key_bytes(resolved, exc_cls=exc_cls)
        return resolved
    _create_gov_key_exclusive(resolved, exc_cls)
    return resolved


def ensure_governance_hmac_key(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
    exc_cls: Type[Exception] = GovernanceTokenError,
) -> Path:
    """Create the external governance HMAC key under mutex with O_EXCL and reparse checks."""
    resolved = resolve_governance_hmac_key_path(key_path, repo_root=repo_root, exc_cls=exc_cls)
    with FailClosedNamedMutex(_GOV_KEY_MUTEX_NAME, wait_ms=_NONCE_MUTEX_WAIT_MS):
        return _ensure_gov_key_under_lock(resolved, exc_cls)


def _is_hex_str(val: str) -> bool:
    return bool(val) and all(ch in _HEX_CHARS for ch in val)


def _validate_bound_conv_id(conv_id: Any, exc_cls: Type[Exception]) -> str:
    clean = str(conv_id or "").strip()
    if not _CONV_ID_RE.fullmatch(clean):
        raise exc_cls(f"conv_id non valido per token governance v2-bound: {conv_id!r}")
    return clean


def _validate_bound_ttl(
    ttl_sec: Any, exc_cls: Type[Exception], cap: int = _EPHEMERAL_MAX_TTL_SEC
) -> int:
    if isinstance(ttl_sec, bool) or not isinstance(ttl_sec, int) or ttl_sec <= 0 or ttl_sec > cap:
        raise exc_cls(f"TTL token v2-bound fuori range [1, {cap}]: {ttl_sec!r}")
    return int(ttl_sec)


def _normalize_bound_tier(tier: Optional[str], exc_cls: Type[Exception]) -> str:
    eff = str(tier or "TIER_B").strip().upper()
    if eff not in _SUPPORTED_BOUND_TIERS:
        raise exc_cls(f"Tier non valido per token v2-bound: {tier!r}")
    return eff


def _validate_nonce_and_ts(
    ts: Optional[int], nonce: Optional[str], exc_cls: Type[Exception]
) -> Tuple[int, str]:
    if ts is None:
        eff_ts = int(time.time())
    elif isinstance(ts, bool):
        raise exc_cls("Timestamp token governance non valido.")
    else:
        eff_ts = int(ts)
    eff_nonce = secrets.token_hex(16) if nonce is None else str(nonce).strip()
    if not _is_hex_str(eff_nonce):
        raise exc_cls("Nonce esadecimale token governance non valido.")
    return eff_ts, eff_nonce.lower()


__all__ = [
    "GovernanceTokenError",
    "ensure_governance_hmac_key",
    "flush_pending_batch_nonces",
    "governance_batch_nonce_scope",
    "is_nonce_replay_enforced",
    "read_governance_hmac_key_bytes",
    "resolve_governance_hmac_key_path",
    "resolve_governance_nonce_store_path",
    "validate_override_reason",
    "verify_or_consume_governance_nonce",
]
