# -*- coding: utf-8 -*-
"""Helper stdlib di validazione, scope, TTL e HMAC per session_grant_store (pure stdlib -S)."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.io import atomic_write_json, win_long_path
from _internal.nk_common.staging_manifest import canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook

_MAX_TTL_SEC, _DEFAULT_TTL_SEC, _MAX_PROMOTIONS_CAP = 43200, 28800, 100
_MAX_FUTURE_SKEW_SEC, _ALLOWED_TIER = 30.0, "TIER_ALL"
_ALLOWED_TIERS = frozenset(("TIER_B_ONLY", "TIER_ALL"))
_GRANT_DOMAIN_PREFIX, _USAGE_DOMAIN_PREFIX, _L0_GATE_DOMAIN_PREFIX = b"nk-grant-v1:", b"nk-grant-usage-v1:", b"nk-l0-gate-v1:"
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_BRIEF_ID_RE = re.compile(r"^IB-[0-9]{8}-[A-F0-9]{6}$")
_DEFAULT_SCOPE_PREFIXES: Tuple[str, ...] = (
    "tests/", "nk_tracking/quality_baseline.json", "nk_tracking/internal_integrity_index.json",
    "scripts/", ".agents/", ".agents/skills/", "nk_genome/", "nk_tracking/",
    "docs/", "nk_docs_and_setup/", "NK Proget/Locale/",
    "pytest.ini", "README.md", "PATCH_NOTES.md", "CHANGELOG.md",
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
    if not (_is_pos_ts(issued) and _is_pos_ts(expires) and _is_pos_ts(eff_now)):
        return None
    if float(expires) <= float(issued):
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
        ttl = _validate_positive_cap(grant.get("ttl_sec"), _MAX_TTL_SEC, "ttl_sec")
        _validate_positive_cap(grant.get("max_promotions"), _MAX_PROMOTIONS_CAP, "max_promotions")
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


def _check_usage_state(
    usage: Optional[Dict[str, Any]], gid: str, clean_cid: str, repo_h12: str, max_p: int,
    key_bytes: Optional[bytes] = None,
) -> Optional[str]:
    if usage is None or (usage.get("grant_id"), usage.get("conv_id"), usage.get("repo_hash12")) != (gid, clean_cid, repo_h12):
        return "missing_or_invalid_usage"
    if not _verify_usage_hmac_valid(usage, key_bytes):
        return "usage_hmac_mismatch"
    if usage.get("revoked") is not False:
        return "grant_revoked"
    used = usage.get("used_promotions")
    if isinstance(used, bool) or not isinstance(used, int) or used < 0 or used >= max_p:
        return "promotions_exhausted"
    return None
