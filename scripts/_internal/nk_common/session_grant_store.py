# -*- coding: utf-8 -*-
"""Archivio HMAC-SHA256 su NVMe locale per grant Tier B/All/AutoExt, record L0 e latch Z2 differito (pure stdlib -S)."""

from __future__ import annotations

import hashlib, hmac, json, math, os, re, secrets, subprocess, sys, time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.io import (
    atomic_write_json, canonical_json_bytes, is_reparse_entry,
    is_valid_sha256_hex, no_dup_pairs_hook, win_long_path,
)
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12, resolve_local_appdata_dir

_GRANT_KEY_MUTEX, _MUTEX_WAIT_MS = "Local\\NK_SessionGrantHmacKey", 5000
_MAX_TTL_SEC, _DEFAULT_TTL_SEC, _MAX_PROMOTIONS_CAP = 43200, 28800, 100
_EXT_AUTO_MAX_TTL_SEC, _EXT_AUTO_MAX_PROMOTIONS = 900, 3
_OVERNIGHT_MAX_TTL_SEC, _OVERNIGHT_MAX_PROMOTIONS = 50400, 50
_MAX_FUTURE_SKEW_SEC, _ALLOWED_TIER = 30.0, "TIER_ALL"
_ALLOWED_TIERS = frozenset(("TIER_B_ONLY", "TIER_B_AUTO_EXT", "TIER_B_OVERNIGHT", "TIER_ALL"))
_GRANT_DOMAIN_PREFIX, _USAGE_DOMAIN_PREFIX, _L0_GATE_DOMAIN_PREFIX = b"nk-grant-v1:", b"nk-grant-usage-v1:", b"nk-l0-gate-v1:"
_Z2_DOMAIN, _DETACHED = b"nk-deferred-z2-v1:", 0x00000008 | 0x08000000 | 0x00000200
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_BRIEF_ID_RE = re.compile(r"^IB-[0-9]{8}-[A-F0-9]{6}$")
_DEFAULT_SCOPE_PREFIXES: Tuple[str, ...] = (
    "tests/", "scripts/", "nk_genome/", "nk_docs_and_setup/",
    ".agents/skills/", ".agents/rules/", ".agents/workflows/",
    "nk_tracking/quality_baseline.json", "nk_tracking/internal_integrity_index.json",
    "nk_tracking/active_context.md", "nk_tracking/reports_and_briefs/",
    "pytest.ini", "src/", "src_app/", "backend/", "frontend/",
)

def _validate_id(val: Any, label: str, *, reject_default: bool = False) -> str:
    if not isinstance(val, str) or val != val.strip() or not _ID_RE.fullmatch(val):
        raise ValueError(f"{label} non valido: {val!r}")
    if reject_default and val.lower().startswith("default_"):
        raise ValueError(f"{label} 'default_*' vietato per session grant: {val!r}")
    return val

def _assert_no_reparse(paths: Sequence[Path]) -> None:
    for cand in paths:
        if is_reparse_entry(cand):
            raise OSError(f"Reparse point vietato su archivio session grant: {cand}")

def _write_json_checked(path: Path, data: Any, err_label: str) -> None:
    ok, err = atomic_write_json(path, data, sort_keys=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"{err_label}: {err}")

def _validate_positive_cap(val: Any, cap: int, label: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val <= 0 or val > cap:
        raise ValueError(f"{label} fuori range [1, {cap}]: {val!r}")
    return int(val)

def _resolve_tier_caps(eff_tier: str) -> Tuple[int, int]:
    if eff_tier == "TIER_B_AUTO_EXT":
        return _EXT_AUTO_MAX_TTL_SEC, _EXT_AUTO_MAX_PROMOTIONS
    if eff_tier == "TIER_B_OVERNIGHT":
        return _OVERNIGHT_MAX_TTL_SEC, _OVERNIGHT_MAX_PROMOTIONS
    return _MAX_TTL_SEC, _MAX_PROMOTIONS_CAP

def _is_safe_scope_item(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    norm = raw.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm or norm.startswith("/") or ":" in norm or "\x00" in norm:
        return None
    check_str = norm[:-1] if norm.endswith("/") else norm
    parts = check_str.split("/")
    if not parts or any(not p or p in (".", "..") or p.endswith((".", " ")) for p in parts):
        return None
    return norm

def _normalize_safe_scope_prefixes(raw_scopes: Any, *, require_list: bool = False) -> Optional[List[str]]:
    if require_list and not isinstance(raw_scopes, list):
        return None
    if not isinstance(raw_scopes, (list, tuple)) or not raw_scopes:
        return None
    out: List[str] = []
    for item in raw_scopes:
        norm = _is_safe_scope_item(item)
        if norm is None:
            return None
        out.append(norm)
    return out

def _compute_grant_hmac(body: Mapping[str, Any], key_bytes: bytes) -> str:
    return hmac.new(key_bytes, _GRANT_DOMAIN_PREFIX + canonical_json_bytes({k: v for k, v in body.items() if k != "hmac_sha256"}), hashlib.sha256).hexdigest()

def _compute_usage_hmac(body: Mapping[str, Any], key_bytes: bytes) -> str:
    return hmac.new(key_bytes, _USAGE_DOMAIN_PREFIX + canonical_json_bytes({k: v for k, v in body.items() if k != "hmac_sha256"}), hashlib.sha256).hexdigest()

def _read_strict_json_dict(path: Path) -> Optional[Dict[str, Any]]:
    _assert_no_reparse((path.parent, path))
    if not path.is_file():
        return None
    try:
        data = json.loads(win_long_path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None

def _is_pos_ts(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(val) and val > 0.0

def _extract_valid_grant_times(grant: Dict[str, Any], now_ts: Optional[float]) -> Optional[Tuple[float, float, float]]:
    if now_ts is not None and not _is_pos_ts(now_ts):
        return None
    issued, expires = grant.get("issued_at"), grant.get("expires_at")
    eff_now = time.time() if now_ts is None else float(now_ts)
    if not (_is_pos_ts(issued) and _is_pos_ts(expires) and _is_pos_ts(eff_now)) or float(expires) <= float(issued):
        return None
    return float(issued), float(expires), eff_now

def _check_grant_ttl(grant: Dict[str, Any], ttl: int, now_ts: Optional[float]) -> Optional[str]:
    times = _extract_valid_grant_times(grant, now_ts)
    if times is None:
        return "invalid_timestamps"
    issued_f, expires_f, eff_now = times
    if issued_f > eff_now + _MAX_FUTURE_SKEW_SEC or eff_now > expires_f or (eff_now - issued_f) > float(ttl):
        return "grant_expired"
    return None

def _check_grant_brief_id(grant: Dict[str, Any], expected_brief_id: Optional[str]) -> Optional[str]:
    raw_bid = grant.get("l0_brief_id")
    if raw_bid is not None and (not isinstance(raw_bid, str) or not _BRIEF_ID_RE.fullmatch(raw_bid)):
        return "invalid_l0_brief_id"
    if expected_brief_id is not None:
        exp_s = str(expected_brief_id).strip()
        if not raw_bid or not _BRIEF_ID_RE.fullmatch(exp_s) or not hmac.compare_digest(raw_bid, exp_s):
            return "brief_id_mismatch"
    return None

def _has_valid_binding_and_tier(grant: Dict[str, Any], clean_cid: str, repo_h12: str) -> bool:
    return (grant.get("version"), grant.get("conv_id"), grant.get("repo_hash12")) == ("v1", clean_cid, repo_h12) and grant.get("allowed_tier") in _ALLOWED_TIERS

def _check_grant_fields(
    grant: Dict[str, Any], clean_cid: str, repo_h12: str, expected_plan_sha256: Optional[str],
    now_ts: Optional[float], expected_brief_id: Optional[str] = None,
) -> Optional[str]:
    if not _has_valid_binding_and_tier(grant, clean_cid, repo_h12):
        return "binding_or_tier_mismatch"
    try:
        _validate_id(grant.get("grant_id"), "grant_id")
        ttl_cap, max_cap = _resolve_tier_caps(str(grant["allowed_tier"]))
        ttl = _validate_positive_cap(grant.get("ttl_sec"), ttl_cap, "ttl_sec")
        _validate_positive_cap(grant.get("max_promotions"), max_cap, "max_promotions")
    except ValueError:
        return "invalid_grant_bounds"
    raw_scopes = grant.get("scope_prefixes")
    norm_scopes = _normalize_safe_scope_prefixes(raw_scopes, require_list=True)
    if norm_scopes is None or norm_scopes != raw_scopes:
        return "invalid_scope_prefixes"
    if (bid_err := _check_grant_brief_id(grant, expected_brief_id)) is not None:
        return bid_err
    if expected_plan_sha256 is not None:
        if not is_valid_sha256_hex(expected_plan_sha256) or not hmac.compare_digest(str(grant.get("plan_sha256") or "").lower(), expected_plan_sha256.lower()):
            return "plan_sha256_mismatch"
    return _check_grant_ttl(grant, ttl, now_ts)

def _verify_usage_hmac_valid(usage: Dict[str, Any], key_bytes: Optional[bytes]) -> bool:
    if key_bytes is None:
        return False
    u_sig = usage.get("hmac_sha256")
    return is_valid_sha256_hex(u_sig) and hmac.compare_digest(_compute_usage_hmac(usage, key_bytes), str(u_sig).lower())

def _check_usage_state(usage: Optional[Dict[str, Any]], gid: str, clean_cid: str, repo_h12: str, max_p: int, key_bytes: Optional[bytes] = None) -> Optional[str]:
    if usage is None or (usage.get("grant_id"), usage.get("conv_id"), usage.get("repo_hash12")) != (gid, clean_cid, repo_h12):
        return "missing_or_invalid_usage"
    if not _verify_usage_hmac_valid(usage, key_bytes):
        return "usage_hmac_mismatch"
    if usage.get("revoked") is not False:
        return "grant_revoked"
    used = usage.get("used_promotions")
    return "promotions_exhausted" if (isinstance(used, bool) or not isinstance(used, int) or used < 0 or used >= max_p) else None

def resolve_session_grant_hmac_key_path(key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None) -> Path:
    """Risolve il percorso esterno della chiave HMAC session grant su NVMe locale."""
    from _internal.nk_common.governance_seal import resolve_temp_only_env_override

    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (env_p := resolve_temp_only_env_override("NK_SESSION_GRANT_HMAC_KEY_PATH", repo_root=repo_root)) is not None:
        cand = env_p
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "session_grant_hmac.key"
    _assert_no_reparse((cand.parent, cand))
    return cand.resolve()

def ensure_session_grant_hmac_key(key_path: Optional[Union[str, Path]] = None, *, repo_root: Optional[Union[str, Path]] = None) -> Path:
    """Crea la chiave HMAC session grant sotto Named Mutex e O_EXCL."""
    resolved = resolve_session_grant_hmac_key_path(key_path, repo_root=repo_root)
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
        raise ValueError("Stato grant usage mancante per grant esistente: impossibile riemettere senza allow_reissue_revoked=True")
    if ex_usage.get("revoked") is not False:
        raise ValueError("Grant gia revocato: impossibile riemettere senza allow_reissue_revoked=True")
    ex_sig = ex_usage.get("hmac_sha256")
    if not is_valid_sha256_hex(ex_sig) or not hmac.compare_digest(_compute_usage_hmac(ex_usage, key_bytes), str(ex_sig).lower()):
        raise ValueError("Stato grant usage corrotto o manomesso: impossibile sovrascrivere senza allow_reissue_revoked=True")

def _write_grant_and_usage_unlocked(
    resolved_repo: Path, clean_cid: str, grant_id: str, grant: Dict[str, Any], usage_init: Dict[str, Any], key_bytes: bytes, allow_reissue_revoked: bool,
) -> None:
    grant_path = resolve_grant_path(resolved_repo, clean_cid)
    if not allow_reissue_revoked:
        _assert_no_active_revocation_for_reissue(resolved_repo, grant_path, key_bytes)
    _write_json_checked(grant_path, grant, "Scrittura session grant fallita")
    _write_json_checked(_resolve_usage_path(resolved_repo, grant_id), usage_init, "Scrittura grant usage fallita")


def _persist_grant_and_usage_locked(resolved_repo: Path, clean_cid: str, repo_h12: str, grant_id: str, grant: Dict[str, Any], usage_init: Dict[str, Any], key_bytes: bytes, allow_reissue_revoked: bool) -> None:
    with FailClosedNamedMutex(f"Local\\NK_GrantUsage_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        _write_grant_and_usage_unlocked(resolved_repo, clean_cid, grant_id, grant, usage_init, key_bytes, allow_reissue_revoked)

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
    clean_scopes: Sequence[str], eff_tier: str, eff_ttl: int, eff_max: int, clean_bid: Optional[str], key_bytes: bytes,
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
    allow_reissue_revoked: bool = False, l0_brief_id: Optional[str] = None, allowed_tier: str = _ALLOWED_TIER,
) -> Dict[str, Any]:
    """Emette e firma un SessionAuthGrantV1 su NVMe locale sotto mutex."""
    clean_cid = _validate_id(conv_id, "conv_id", reject_default=True)
    if not is_valid_sha256_hex(user_prompt_sha256) or not is_valid_sha256_hex(plan_sha256):
        raise ValueError("user_prompt_sha256 e plan_sha256 devono essere SHA-256 validi")
    eff_tier = _validate_allowed_tier(allowed_tier)
    ttl_cap, max_cap = _resolve_tier_caps(eff_tier)
    eff_ttl, eff_max = _validate_positive_cap(ttl_sec, ttl_cap, "ttl_sec"), _validate_positive_cap(max_promotions, max_cap, "max_promotions")
    clean_scopes = _normalize_safe_scope_prefixes(scope_prefixes)
    if clean_scopes is None:
        raise ValueError("scope_prefixes non puo essere vuoto o non sicuro")
    resolved_repo = Path(repo_root).resolve()
    repo_h12, key_bytes = repo_path_hash12(resolved_repo), _read_report_key_bytes(ensure_session_grant_hmac_key(key_path, repo_root=resolved_repo))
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
        key_bytes = _read_report_key_bytes(resolve_session_grant_hmac_key_path(key_path, repo_root=resolved_repo))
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
        key_bytes = _read_report_key_bytes(resolve_session_grant_hmac_key_path(key_path, repo_root=resolved_repo))
        new_used, max_p = int(usage["used_promotions"]) + 1, int(res["max_promotions"])
        updated = {**usage, "used_promotions": new_used, "last_batch_id": str(batch_id or ""), "last_consumed_at": time.time()}
        updated["hmac_sha256"] = _compute_usage_hmac(updated, key_bytes)
        _write_json_checked(usage_path, updated, "Aggiornamento grant usage fallito")
        return {"consumed": True, "reason": "ok", "grant_id": clean_gid, "conv_id": clean_cid, "used_promotions": new_used, "max_promotions": max_p, "remaining_promotions": max_p - new_used, "batch_id": updated["last_batch_id"]}

def _verify_grant_hmac_for_revoke(grant: Dict[str, Any], clean_cid: str, repo_h12: str, key_path: Optional[Union[str, Path]], *, repo_root: Optional[Union[str, Path]] = None) -> Tuple[Optional[bytes], Optional[str]]:
    if (grant.get("version"), grant.get("conv_id"), grant.get("repo_hash12")) != ("v1", clean_cid, repo_h12) or grant.get("allowed_tier") not in _ALLOWED_TIERS:
        return None, "binding_or_tier_mismatch"
    sig_hex = grant.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex):
        return None, "invalid_hmac_format"
    try:
        key_bytes = _read_report_key_bytes(resolve_session_grant_hmac_key_path(key_path, repo_root=repo_root))
    except (OSError, ValueError):
        return None, "key_or_reparse_error"
    if not hmac.compare_digest(_compute_grant_hmac(grant, key_bytes), str(sig_hex).lower()):
        return None, "hmac_mismatch"
    return key_bytes, None

def _revoke_grant_locked(
    resolved_repo: Path, clean_cid: str, repo_h12: str, grant_path: Path, reason: str, key_path: Optional[Union[str, Path]],
) -> Dict[str, Any]:
    grant = _read_strict_json_dict(grant_path)
    if grant is None or not _ID_RE.fullmatch(str(grant.get("grant_id") or "")):
        return {"revoked": False, "reason": "missing_or_invalid_grant", "conv_id": clean_cid}
    key_bytes, auth_err = _verify_grant_hmac_for_revoke(grant, clean_cid, repo_h12, key_path, repo_root=resolved_repo)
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
    key_bytes = _read_report_key_bytes(ensure_session_grant_hmac_key(key_path, repo_root=repo_root))
    return {**clean_rec, "l0_signature": {"version": "v1", "conv_id": clean_cid, "repo_hash12": repo_h12, "hmac_sha256": hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()}}

def verify_l0_gate_record(record: Dict[str, Any], repo_root: Union[str, Path], conv_id: str, *, key_path: Optional[Union[str, Path]] = None) -> bool:
    """Verifica fail-closed la firma HMAC-SHA256 di l0_gate_<cid>.json in pure stdlib -S."""
    if not isinstance(record, Mapping):
        return False
    try:
        clean_cid, key_bytes = _validate_id(conv_id, "conv_id"), _read_report_key_bytes(resolve_session_grant_hmac_key_path(key_path, repo_root=repo_root))
    except (OSError, ValueError):
        return False
    sig, repo_h12 = record.get("l0_signature"), repo_path_hash12(Path(repo_root).resolve())
    if not isinstance(sig, Mapping) or sig.get("version") != "v1" or sig.get("conv_id") != clean_cid or sig.get("repo_hash12") != repo_h12 or not is_valid_sha256_hex(sig.get("hmac_sha256")):
        return False
    _, msg = _l0_gate_msg(clean_cid, repo_h12, record)
    return hmac.compare_digest(hmac.new(key_bytes, msg, hashlib.sha256).hexdigest(), str(sig["hmac_sha256"]).lower())

def _queue_mods():
    from _internal.nk_common.oracle_lock import _ensure_hmac_key, _queue_ctx, resolve_queue_hmac_key_path, resolve_queue_path
    return _ensure_hmac_key, _queue_ctx, resolve_queue_hmac_key_path, resolve_queue_path

def sign_l0_gate_payload(record: Mapping[str, Any], *, repo_root: Optional[Union[str, Path]] = None, conv_id: Optional[str] = None, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Restituisce copia di l0_gate_<cid>.json firmata HMAC-SHA256 EX-06."""
    ensure_q_key, _, _, _ = _queue_mods()
    clean = {k: v for k, v in record.items() if k not in ("hmac_sha256", "l0_signature")}
    if conv_id and "conv_id" not in clean:
        clean["conv_id"] = str(conv_id).strip()
    if repo_root is not None and "repo_hash12" not in clean:
        clean["repo_hash12"] = repo_path_hash12(Path(repo_root).resolve())
    clean["hmac_sha256"] = hmac.new(_read_report_key_bytes(ensure_q_key(key_path, repo_root=repo_root)), _L0_GATE_DOMAIN_PREFIX + canonical_json_bytes(clean), hashlib.sha256).hexdigest()
    return clean

def _verify_l0_sig_obj(gdata: Mapping[str, Any], kb: bytes, conv_id: str, exp_h12: str) -> bool:
    sig = gdata.get("l0_signature")
    if not isinstance(sig, Mapping) or sig.get("version") != "v1" or not is_valid_sha256_hex(sig.get("hmac_sha256")):
        return False
    if (conv_id and sig.get("conv_id") != conv_id) or (exp_h12 and sig.get("repo_hash12") != exp_h12):
        return False
    msg = _L0_GATE_DOMAIN_PREFIX + canonical_json_bytes({"conv_id": sig.get("conv_id"), "repo_hash12": sig.get("repo_hash12"), "record": {k: v for k, v in gdata.items() if k != "l0_signature"}})
    return hmac.compare_digest(hmac.new(kb, msg, hashlib.sha256).hexdigest(), str(sig["hmac_sha256"]).lower())

def _verify_l0_flat_hmac(gdata: Mapping[str, Any], kb: bytes, conv_id: str, exp_h12: str) -> bool:
    sig_hex = gdata.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex) or (conv_id and str(gdata.get("conv_id") or "") != conv_id) or (exp_h12 and str(gdata.get("repo_hash12") or "") != exp_h12):
        return False
    msg = _L0_GATE_DOMAIN_PREFIX + canonical_json_bytes({k: v for k, v in gdata.items() if k != "hmac_sha256"})
    return hmac.compare_digest(hmac.new(kb, msg, hashlib.sha256).hexdigest(), str(sig_hex).lower())

def verify_l0_gate_hmac(gdata: Mapping[str, Any], conv_id: str = "", repo_root: Optional[Union[str, Path]] = None, *, key_path: Optional[Union[str, Path]] = None) -> bool:
    """Verifica EX-06 HMAC fail-closed in l0_gate_<cid>.json con binding conv_id/repo_hash12."""
    if not isinstance(gdata, Mapping) or ("l0_signature" not in gdata and "hmac_sha256" not in gdata):
        return False
    _, _, res_q_key, _ = _queue_mods()
    try:
        kb = _read_report_key_bytes(res_q_key(key_path, repo_root=repo_root))
    except (OSError, ValueError):
        return False
    exp_h12 = repo_path_hash12(Path(repo_root).resolve()) if repo_root is not None else ""
    return _verify_l0_sig_obj(gdata, kb, conv_id, exp_h12) if "l0_signature" in gdata else _verify_l0_flat_hmac(gdata, kb, conv_id, exp_h12)

def _deferred_z2_path(repo_root: Union[str, Path], conv_id: str) -> Path:
    cid = str(conv_id or "").strip()
    if not _ID_RE.fullmatch(cid):
        raise ValueError(f"conv_id non valido per deferred_z2: {conv_id!r}")
    _, _, _, res_q_path = _queue_mods()
    return res_q_path(repo_root).parent / f"deferred_z2_{cid}.json"

def _pinned_handoff_script(repo_root: Union[str, Path]) -> str:
    return str(Path(repo_root).resolve() / "scripts" / "nk_session_handoff.py")

def record_deferred_z2_latch(repo_root: Union[str, Path], tp_path: str, conv_id: str, milestone_id: str, turn_val: int, script_path: str, *, key_path: Optional[Union[str, Path]] = None) -> Path:
    """Registra e firma HMAC-SHA256 un latch Z2 per-conversazione su NVMe."""
    _ = script_path
    ensure_q_key, q_ctx, _, _ = _queue_mods()
    h12, m_name = q_ctx(repo_root)
    lp, pinned_scr = _deferred_z2_path(repo_root, conv_id), _pinned_handoff_script(repo_root)
    _assert_no_reparse((lp.parent, lp))
    payload = {"repo_root": str(Path(repo_root).resolve()), "repo_hash12": h12, "tp_path": str(tp_path), "conv_id": str(conv_id).strip(), "milestone_id": str(milestone_id), "turn_val": int(turn_val), "script_path": pinned_scr, "recorded_at": time.time()}
    kb = _read_report_key_bytes(ensure_q_key(key_path, repo_root=repo_root))
    payload["z2_hmac"] = hmac.new(kb, _Z2_DOMAIN + canonical_json_bytes(payload), hashlib.sha256).hexdigest()
    with FailClosedNamedMutex(m_name, wait_ms=2000):
        ok, err = atomic_write_json(lp, payload, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
        if not ok:
            raise OSError(f"Scrittura deferred_z2 latch fallita: {err}")
    return lp

def _load_verified_deferred_z2(lp: Path, repo_root: Union[str, Path], h12: str, key_path: Optional[Union[str, Path]]) -> Optional[Tuple[str, str, str, str, int, str]]:
    _, _, res_q_key, _ = _queue_mods()
    try:
        rec = json.loads(win_long_path(lp).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        kb = _read_report_key_bytes(res_q_key(key_path, repo_root=repo_root))
        z2_hmac = rec.get("z2_hmac") if isinstance(rec, dict) else None
        if not isinstance(rec, dict) or rec.get("repo_hash12") != h12 or not is_valid_sha256_hex(z2_hmac):
            return None
        expected = hmac.new(kb, _Z2_DOMAIN + canonical_json_bytes({k: v for k, v in rec.items() if k != "z2_hmac"}), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, str(z2_hmac).lower()):
            return None
        tp, cid, scr = str(rec["tp_path"]), str(rec["conv_id"]), _pinned_handoff_script(repo_root)
        ms, tv, rr = str(rec.get("milestone_id") or "NK-ACS-AUTO"), int(rec.get("turn_val", 0)), str(Path(repo_root).resolve())
        return (tp, cid, scr, ms, tv, rr) if (_ID_RE.fullmatch(cid) and str(rec.get("script_path") or "") == scr) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None

def _spawn_deferred_z2_proc(cmd: List[str], rr: str) -> None:
    if sys.platform == "win32":
        subprocess.Popen(cmd, cwd=rr, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, creationflags=_DETACHED)
    else:
        subprocess.Popen(cmd, cwd=rr, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)

def _flush_single_deferred_z2(lp: Path, repo_root: Union[str, Path], h12: str, key_path: Optional[Union[str, Path]]) -> bool:
    _assert_no_reparse((lp.parent, lp))
    if not lp.is_file():
        return False
    parsed = _load_verified_deferred_z2(lp, repo_root, h12, key_path)
    if parsed is None:
        lp.unlink(missing_ok=True)
        return False
    tp, cid, scr, ms, tv, rr = parsed
    if not Path(scr).is_file() or is_reparse_entry(Path(scr)) or not Path(tp).is_file() or is_reparse_entry(Path(tp)):
        lp.unlink(missing_ok=True)
        return False
    base_args = ["--project-root", rr, "--transcript", tp, "--conversation-id", cid, "--milestone-id", ms]
    mode_args = ["--compact-checkpoint", *base_args] if tv <= 0 else ["--auto-checkpoint", *base_args, "--turn", str(tv)]
    _spawn_deferred_z2_proc([sys.executable, "-B", "-u", scr, *mode_args], rr)
    lp.unlink(missing_ok=True)
    return True

def _flush_candidates(cands: Sequence[Path], repo_root: Union[str, Path], h12: str, key_path: Optional[Union[str, Path]]) -> bool:
    return any([_flush_single_deferred_z2(cand, repo_root, h12, key_path) for cand in cands])

def flush_deferred_z2(repo_root: Union[str, Path], conv_id: Optional[str] = None, *, key_path: Optional[Union[str, Path]] = None) -> bool:
    """Avvia in background eventuali checkpoint Z2 differiti firmati HMAC e rimuove il latch."""
    _, q_ctx, _, res_q_path = _queue_mods()
    h12, m_name = q_ctx(repo_root)
    q_dir = res_q_path(repo_root).parent
    _assert_no_reparse((q_dir,))
    with FailClosedNamedMutex(m_name, wait_ms=2000):
        cands = [_deferred_z2_path(repo_root, conv_id)] if conv_id else sorted(q_dir.glob("deferred_z2_*.json"))
        return _flush_candidates(cands, repo_root, h12, key_path)

def _merge_extra_scopes(extra_scopes: Optional[Sequence[str]]) -> Tuple[str, ...]:
    if not extra_scopes:
        return _DEFAULT_SCOPE_PREFIXES
    norm_ext = _normalize_safe_scope_prefixes(list(extra_scopes))
    if norm_ext is None:
        raise ValueError("extra_scopes non valido o non sicuro")
    return tuple(dict.fromkeys((*_DEFAULT_SCOPE_PREFIXES, *norm_ext)))

def _grant_covers_scopes(res: Mapping[str, Any], target_scopes: Sequence[str]) -> bool:
    cur = set((res.get("grant") or {}).get("scope_prefixes") or ()) if isinstance(res.get("grant"), Mapping) else set()
    return set(target_scopes).issubset(cur)

def _clean_opt_brief_id(l0_brief_id: Optional[str]) -> Optional[str]:
    return l0_brief_id.strip() if isinstance(l0_brief_id, str) and l0_brief_id.strip() else None

def _merge_scopes_preserving_existing(cur_raw: Any, extra_scopes: Optional[Sequence[str]]) -> Tuple[str, ...]:
    cur_clean = _normalize_safe_scope_prefixes(cur_raw, require_list=True) or list(_DEFAULT_SCOPE_PREFIXES)
    if not extra_scopes:
        return tuple(cur_clean)
    norm_ext = _normalize_safe_scope_prefixes(list(extra_scopes))
    if norm_ext is None:
        raise ValueError("extra_scopes non valido o non sicuro")
    return tuple(dict.fromkeys((*cur_clean, *norm_ext)))


def _build_reissue_kwargs(res: Mapping[str, Any], clean_bid: Optional[str], key_path: Optional[Union[str, Path]], extra_scopes: Optional[Sequence[str]], eff_scopes: Tuple[str, ...]) -> Dict[str, Any]:
    grant_d = res.get("grant") if isinstance(res.get("grant"), Mapping) else {}
    eff_tier = grant_d.get("allowed_tier") or res.get("allowed_tier") or _ALLOWED_TIER
    ttl_cap, max_cap = _resolve_tier_caps(str(eff_tier))
    rem_cap, raw_exp = res.get("remaining_promotions"), grant_d.get("expires_at")
    eff_max = min(max_cap, max(1, int(rem_cap))) if (isinstance(rem_cap, int) and not isinstance(rem_cap, bool) and rem_cap >= 1) else max_cap
    if isinstance(raw_exp, (int, float)) and not isinstance(raw_exp, bool) and math.isfinite(float(raw_exp)):
        rem_ttl = int(float(raw_exp) - time.time())
        if rem_ttl <= 0:
            raise ValueError("grant_expired")
        eff_ttl = min(ttl_cap, rem_ttl)
    else:
        raw_ttl = grant_d.get("ttl_sec")
        eff_ttl = min(ttl_cap, max(1, int(raw_ttl))) if (isinstance(raw_ttl, int) and not isinstance(raw_ttl, bool) and raw_ttl >= 1) else min(_DEFAULT_TTL_SEC, ttl_cap)
    return {
        "max_promotions": eff_max, "ttl_sec": eff_ttl, "key_path": key_path, "l0_brief_id": clean_bid,
        "allowed_tier": eff_tier, "scope_prefixes": eff_scopes,
    }


def _issue_session_grant_unlocked(
    resolved_repo: Path, clean_cid: str, repo_h12: str, user_prompt_sha256: str, plan_sha256: str, *,
    scope_prefixes: Sequence[str] = _DEFAULT_SCOPE_PREFIXES, ttl_sec: int = _DEFAULT_TTL_SEC,
    max_promotions: int = _MAX_PROMOTIONS_CAP, key_path: Optional[Union[str, Path]] = None,
    allow_reissue_revoked: bool = False, l0_brief_id: Optional[str] = None, allowed_tier: str = _ALLOWED_TIER,
) -> Dict[str, Any]:
    eff_tier = _validate_allowed_tier(allowed_tier)
    ttl_cap, max_cap = _resolve_tier_caps(eff_tier)
    eff_ttl, eff_max = _validate_positive_cap(ttl_sec, ttl_cap, "ttl_sec"), _validate_positive_cap(max_promotions, max_cap, "max_promotions")
    clean_scopes = _normalize_safe_scope_prefixes(scope_prefixes)
    if clean_scopes is None:
        raise ValueError("scope_prefixes non puo essere vuoto o non sicuro")
    key_bytes = _read_report_key_bytes(ensure_session_grant_hmac_key(key_path, repo_root=resolved_repo))
    grant_id, grant, usage_init = _build_signed_grant_and_usage(
        clean_cid, repo_h12, user_prompt_sha256, plan_sha256, clean_scopes, eff_tier, eff_ttl, eff_max, _normalize_opt_brief_id(l0_brief_id), key_bytes,
    )
    _write_grant_and_usage_unlocked(resolved_repo, clean_cid, grant_id, grant, usage_init, key_bytes, allow_reissue_revoked)
    return grant


def _resolve_valid_grant_or_reissue(resolved_repo: Path, clean_cid: str, repo_h12: str, prompt_sha: str, res: Dict[str, Any], clean_bid: Optional[str], key_path: Optional[Union[str, Path]], extra_scopes: Optional[Sequence[str]] = None) -> Optional[Dict[str, Any]]:
    grant_d = res.get("grant") if isinstance(res.get("grant"), Mapping) else {}
    cur_bid = str(grant_d.get("l0_brief_id") or "").strip() or None
    eff_scopes = _merge_scopes_preserving_existing(grant_d.get("scope_prefixes"), extra_scopes)
    if (clean_bid is None or cur_bid == clean_bid) and (not extra_scopes or _grant_covers_scopes(res, eff_scopes)):
        return res
    try:
        kw = _build_reissue_kwargs(res, clean_bid if clean_bid is not None else cur_bid, key_path, extra_scopes, eff_scopes)
    except ValueError:
        return None
    return _issue_session_grant_unlocked(resolved_repo, clean_cid, repo_h12, prompt_sha, prompt_sha, **kw)


def _try_renew_expired_l0_grant(
    resolved_repo: Path, clean_cid: str, repo_h12: str, prompt_sha: str,
    clean_bid: Optional[str], key_path: Optional[Union[str, Path]], extra_scopes: Optional[Sequence[str]],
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
    eff_bid = clean_bid if clean_bid is not None else (str(grant.get("l0_brief_id") or "").strip() or None)
    return _issue_session_grant_unlocked(
        resolved_repo, clean_cid, repo_h12, prompt_sha, prompt_sha,
        scope_prefixes=eff_scopes, max_promotions=rem, key_path=key_path, l0_brief_id=eff_bid,
    )


def maybe_issue_host_session_grant(
    repo_root: Optional[Union[str, Path]], conv_id: str, prompt_sha: str, *,
    key_path: Optional[Union[str, Path]] = None, l0_brief_id: Optional[str] = None,
    extra_scopes: Optional[Sequence[str]] = None, allow_expired_reissue: bool = False,
) -> Optional[Dict[str, Any]]:
    """Emette o aggiorna SessionAuthGrantV1 sotto mutex, senza mai auto-promuovere grant ristretti scaduti o esauriti."""
    if not repo_root or not conv_id or conv_id.lower().startswith("default_") or not _ID_RE.fullmatch(conv_id) or not is_valid_sha256_hex(prompt_sha):
        return None
    resolved_repo = Path(repo_root).resolve()
    clean_cid, repo_h12, clean_bid = conv_id.strip(), repo_path_hash12(resolved_repo), _clean_opt_brief_id(l0_brief_id)
    try:
        ensure_session_grant_hmac_key(key_path, repo_root=resolved_repo)
    except (OSError, ValueError):
        return None
    with FailClosedNamedMutex(f"Local\\NK_GrantUsage_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        res, _, _ = _verify_grant_unlocked(resolved_repo, clean_cid, repo_h12, key_path=key_path)
        if res.get("valid"):
            return _resolve_valid_grant_or_reissue(resolved_repo, clean_cid, repo_h12, prompt_sha, res, clean_bid, key_path, extra_scopes=extra_scopes)
        if allow_expired_reissue and res.get("reason") == "grant_expired":
            return _try_renew_expired_l0_grant(resolved_repo, clean_cid, repo_h12, prompt_sha, clean_bid, key_path, extra_scopes)
        try:
            grant_exists = resolve_grant_path(resolved_repo, clean_cid).exists()
        except OSError:
            return None
        if grant_exists or res.get("reason") != "missing_or_invalid_grant":
            return None
        eff_scopes = _merge_extra_scopes(extra_scopes)
        return _issue_session_grant_unlocked(resolved_repo, clean_cid, repo_h12, prompt_sha, prompt_sha, scope_prefixes=eff_scopes, key_path=key_path, l0_brief_id=clean_bid)
