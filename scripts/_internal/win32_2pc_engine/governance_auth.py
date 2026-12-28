# [ROLE]: Win32 2PC governance HMAC auth facade delegating to nk_common plus session anchor audit.
"""Autenticazione crittografica HMAC-SHA256 esterna, store anti-replay nonce e audit anchor 2PC."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from _internal.nk_common.governance_nonce_store import (
    flush_pending_batch_nonces as _common_flush_pending_batch_nonces,
    governance_batch_nonce_scope,
    is_nonce_replay_enforced,
    resolve_governance_nonce_store_path as _common_resolve_nonce_store_path,
    validate_override_reason as _common_validate_override_reason,
    verify_or_consume_governance_nonce as _common_verify_or_consume_nonce,
)
from _internal.nk_common.governance_token import (
    authorize_governance_override as _common_authorize_override,
    ensure_governance_hmac_key as _common_ensure_hmac_key,
    mint_bound_ephemeral_token as _common_mint_bound_ephemeral_token,
    mint_governance_token as _common_mint_governance_token,
    read_governance_hmac_key_bytes as _common_read_hmac_key_bytes,
    resolve_governance_hmac_key_path as _common_resolve_hmac_key_path,
    verify_bound_ephemeral_token as _common_verify_bound_ephemeral_token,
    verify_governance_token as _common_verify_governance_token,
)

from .constants import TwoPhaseCommitError, _win_long_path, compute_sha256
from .mutex import Win32NamedMutex

_TOKEN_VERSION = "v1"
_DEFAULT_TTL_SEC = 900
_EPHEMERAL_MAX_TTL_SEC = 60
_MAX_FUTURE_SKEW_SEC = 30
_SUPPORTED_TOKEN_VERSIONS = frozenset(("v1", "v2"))
_SUPPORTED_BOUND_TIERS = frozenset(("TIER_B", "TIER_C"))
_GOV_KEY_MUTEX_NAME = "Local\\NK_GovernanceHmacKey"
_NONCE_CLOCK_SKEW_SEC = 60


def resolve_governance_nonce_store_path(
    store_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve in sicurezza il percorso dello store persistente dei nonce governance."""
    return _common_resolve_nonce_store_path(
        store_path, repo_root=repo_root, exc_cls=TwoPhaseCommitError
    )


def flush_pending_batch_nonces() -> int:
    """Consuma su disco i nonce differiti dello scope corrente subito prima dello swap FS."""
    return _common_flush_pending_batch_nonces(exc_cls=TwoPhaseCommitError)


def verify_or_consume_governance_nonce(
    nonce_hex: str,
    ts_int: int,
    ttl_sec: int,
    *,
    check_replay: bool = False,
    consume: bool = False,
    store_path: Optional[Union[str, Path]] = None,
    repo_root: Optional[Union[str, Path]] = None,
) -> bool:
    """Verifica o consuma (immediato o differito Goldilocks) il nonce anti-replay HMAC."""
    return _common_verify_or_consume_nonce(
        nonce_hex,
        ts_int,
        ttl_sec,
        check_replay=check_replay,
        consume=consume,
        store_path=store_path,
        repo_root=repo_root,
        exc_cls=TwoPhaseCommitError,
    )


def resolve_governance_hmac_key_path(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve il percorso esterno della chiave HMAC EX-06 delegando a governance_seal."""
    return _common_resolve_hmac_key_path(key_path, repo_root=repo_root, exc_cls=TwoPhaseCommitError)


def _read_hmac_key_bytes(resolved_path: Path) -> bytes:
    """Legge la chiave HMAC fail-closed se assente, symlink/reparse o vuota."""
    return _common_read_hmac_key_bytes(resolved_path, exc_cls=TwoPhaseCommitError)


def ensure_governance_hmac_key(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Crea la chiave HMAC esterna sotto mutex con O_EXCL e verifica reparse."""
    return _common_ensure_hmac_key(key_path, repo_root=repo_root, exc_cls=TwoPhaseCommitError)


def mint_governance_token(
    reason: str,
    key_path: Optional[Union[str, Path]] = None,
    ts: Optional[int] = None,
    nonce: Optional[str] = None,
    token_version: str = "v1",
    staging_manifest_sha256: Optional[str] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> str:
    """Genera un token firmato <v1|v2>:<ts>:<nonce_hex>[:<manifest_sha256>]:<hmac_sha256_hex>."""
    return _common_mint_governance_token(
        reason,
        key_path=key_path,
        ts=ts,
        nonce=nonce,
        token_version=token_version,
        staging_manifest_sha256=staging_manifest_sha256,
        repo_root=repo_root,
        exc_cls=TwoPhaseCommitError,
    )


def mint_bound_ephemeral_token(
    reason: str,
    conv_id: str,
    staging_manifest_sha256: str,
    *,
    ttl_sec: int = _EPHEMERAL_MAX_TTL_SEC,
    key_path: Optional[Union[str, Path]] = None,
    ts: Optional[int] = None,
    nonce: Optional[str] = None,
    tier: str = "TIER_B",
    repo_root: Optional[Union[str, Path]] = None,
) -> str:
    """Conia token effimero v2-bound legato a manifest SHA-256, conv_id, nonce, tier, TTL<=60s."""
    return _common_mint_bound_ephemeral_token(
        reason,
        conv_id,
        staging_manifest_sha256,
        ttl_sec=ttl_sec,
        key_path=key_path,
        tier=tier,
        repo_root=repo_root,
        ts=ts,
        nonce=nonce,
        exc_cls=TwoPhaseCommitError,
    )


def verify_bound_ephemeral_token(
    token: Optional[str],
    reason: Optional[str],
    *,
    conv_id: Optional[str] = None,
    staging_manifest_sha256: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
    max_ttl_sec: int = _EPHEMERAL_MAX_TTL_SEC,
    consume_nonce: bool = True,
    expected_tier: Optional[str] = None,
    **opts: Any,
) -> Dict[str, Any]:
    """Verifica fail-closed token v2-bound: manifest SHA-256, conv_id, tier, TTL <= 60s e nonce."""
    unknown = sorted(set(opts) - {"repo_root", "store_path"})
    if unknown:
        raise TypeError(f"verify_bound_ephemeral_token() unexpected keyword arguments: {unknown}")
    return _common_verify_bound_ephemeral_token(
        token,
        reason,
        conv_id=conv_id,
        staging_manifest_sha256=staging_manifest_sha256,
        key_path=key_path,
        expected_tier=expected_tier,
        repo_root=opts.get("repo_root"),
        max_ttl_sec=max_ttl_sec,
        consume_nonce=consume_nonce,
        store_path=opts.get("store_path"),
        exc_cls=TwoPhaseCommitError,
    )


def validate_override_reason(reason: Optional[str], context_path: str) -> str:
    """Valida motivazione governance override sollevando TwoPhaseCommitError se invalida."""
    return _common_validate_override_reason(reason, context_path, exc_cls=TwoPhaseCommitError)


def verify_governance_token(
    token: Optional[str],
    reason: Optional[str],
    key_path: Optional[Union[str, Path]] = None,
    ttl_sec: int = _DEFAULT_TTL_SEC,
    consume_nonce: bool = False,
    staging_manifest_sha256: Optional[str] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Verifica fail-closed firma HMAC-SHA256, TTL, binding manifest SHA-256 e anti-replay."""
    return _common_verify_governance_token(
        token,
        reason,
        key_path=key_path,
        ttl_sec=ttl_sec,
        consume_nonce=consume_nonce,
        staging_manifest_sha256=staging_manifest_sha256,
        repo_root=repo_root,
        exc_cls=TwoPhaseCommitError,
    )


def authorize_governance_override(
    reason: Optional[str],
    token: Optional[str],
    context_path: str,
    key_path: Optional[Union[str, Path]] = None,
    ttl_sec: int = _DEFAULT_TTL_SEC,
    consume_nonce: bool = False,
    staging_manifest_sha256: Optional[str] = None,
    *,
    conv_id: Optional[str] = None,
    allow_bound_ephemeral: bool = False,
    expected_tier: Optional[str] = None,
    repo_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Valida motivo >= 8 char e token v2/v2-bound (rifiuta v1 in produzione) con anti-replay."""
    return _common_authorize_override(
        reason,
        token,
        context_path,
        key_path=key_path,
        staging_manifest_sha256=staging_manifest_sha256,
        repo_root=repo_root,
        exc_cls=TwoPhaseCommitError,
        ttl_sec=ttl_sec,
        consume_nonce=consume_nonce,
        conv_id=conv_id,
        allow_bound_ephemeral=allow_bound_ephemeral,
        expected_tier=expected_tier,
    )


def _append_anchor_jsonl(repo_root: Union[str, Path], payload: Dict[str, Any]) -> None:
    anchor_dir = Path(repo_root).resolve() / "nk_tracking" / "anchor"
    anchor_dir.mkdir(parents=True, exist_ok=True)
    anchor_file = anchor_dir / "session_anchor.jsonl"
    with Win32NamedMutex(anchor_file, timeout_ms=5000):
        with open(_win_long_path(anchor_file), "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


def record_session_anchor_commit(
    repo_root: Union[str, Path],
    milestone_id: str,
    committed_files: List[Dict[str, Any]],
    deleted_files: Optional[List[str]] = None,
) -> None:
    """Registra una voce di commit ufficiale in session_anchor.jsonl sotto Win32NamedMutex."""
    committed_names = [f["relative_path"] for f in committed_files]
    del_list = list(deleted_files or [])
    eff_ms = milestone_id or "2PC_PROMOTE"
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    _append_anchor_jsonl(
        repo_root,
        {
            "timestamp": now_iso,
            "ts": now_iso,
            "event": "2PC_ATOMIC_PROMOTION",
            "act": "SYNC",
            "milestone": eff_ms,
            "milestone_id": eff_ms,
            "target": eff_ms,
            "node": "NK-Orchestrator",
            "skill": "NK-Orchestrator",
            "promoted_files_count": len(committed_files),
            "committed_files": committed_names,
            "deleted_files": del_list,
            "summary": (
                f"Win32 2PC Atomic Promotion ({eff_ms}): {len(committed_files)} files promoted."
            ),
            "detail": (
                f"Atomic 2PC promotion to production. {len(committed_files)} files committed, "
                f"{len(del_list)} deleted."
            ),
            "status": "OK",
        },
    )


def record_governance_override_audit(
    repo_root: Union[str, Path],
    milestone_id: str,
    reason: str,
    overridden_paths: List[str],
) -> Dict[str, Any]:
    """Registra una voce firmata SHA-256 per ogni override di governance in session_anchor.jsonl."""
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    payload: Dict[str, Any] = {
        "timestamp": now_iso,
        "ts": now_iso,
        "event": "GOVERNANCE_OVERRIDE",
        "act": "OVERRIDE_AUDIT",
        "milestone_id": milestone_id or "2PC_PROMOTE",
        "override_reason": str(reason).strip(),
        "overridden_paths": sorted(set(overridden_paths)),
        "pid": os.getpid(),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    payload["audit_sha256"] = compute_sha256(canonical)
    _append_anchor_jsonl(repo_root, payload)
    return payload


__all__ = [
    "TwoPhaseCommitError",
    "authorize_governance_override",
    "ensure_governance_hmac_key",
    "flush_pending_batch_nonces",
    "governance_batch_nonce_scope",
    "is_nonce_replay_enforced",
    "mint_bound_ephemeral_token",
    "mint_governance_token",
    "record_governance_override_audit",
    "record_session_anchor_commit",
    "resolve_governance_hmac_key_path",
    "resolve_governance_nonce_store_path",
    "validate_override_reason",
    "verify_bound_ephemeral_token",
    "verify_governance_token",
    "verify_or_consume_governance_nonce",
]
