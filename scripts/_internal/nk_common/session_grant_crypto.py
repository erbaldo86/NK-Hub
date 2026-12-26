# [ROLE]: Pure-stdlib HMAC crypto, key management, path resolvers, and session-grant validators.
"""Pure-stdlib (-I -S) crypto helpers, validators, and L0 record signing for session grants."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.governance_seal import resolve_temp_only_env_override
from _internal.nk_common.io import (
    atomic_write_json,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    win_long_path,
)
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    repo_path_hash12,
    resolve_local_appdata_dir,
)

_GRANT_KEY_MUTEX = "Local\\NK_SessionGrantHmacKey"
_MUTEX_WAIT_MS = 5000
_MAX_TTL_SEC = 43200
_DEFAULT_TTL_SEC = 28800
_MAX_PROMOTIONS_CAP = 100
_EXT_AUTO_MAX_TTL_SEC = 900
_EXT_AUTO_MAX_PROMOTIONS = 3
_OVERNIGHT_MAX_TTL_SEC = 50400
_OVERNIGHT_MAX_PROMOTIONS = 50
_MAX_FUTURE_SKEW_SEC = 30.0
_ALLOWED_TIER = "TIER_ALL"
_ALLOWED_TIERS = frozenset(("TIER_B_ONLY", "TIER_B_AUTO_EXT", "TIER_B_OVERNIGHT", "TIER_ALL"))
_GRANT_DOMAIN_PREFIX = b"nk-grant-v1:"
_USAGE_DOMAIN_PREFIX = b"nk-grant-usage-v1:"
_L0_GATE_DOMAIN_PREFIX = b"nk-l0-gate-v1:"
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_BRIEF_ID_RE = re.compile(r"^IB-[0-9]{8}-[A-F0-9]{6}$")
_DEFAULT_SCOPE_PREFIXES: Tuple[str, ...] = (
    "tests/",
    "scripts/",
    "nk_genome/",
    "nk_docs_and_setup/",
    ".agents/skills/",
    ".agents/rules/",
    ".agents/workflows/",
    "nk_tracking/quality_baseline.json",
    "nk_tracking/internal_integrity_index.json",
    "nk_tracking/active_context.md",
    "nk_tracking/reports_and_briefs/",
    "pytest.ini",
    "src/",
    "src_app/",
    "backend/",
    "frontend/",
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
    bad_part = any(not p or p in (".", "..") or p.endswith((".", " ")) for p in parts)
    return None if (not parts or bad_part) else norm


def _normalize_safe_scope_prefixes(
    raw_scopes: Any, *, require_list: bool = False
) -> Optional[List[str]]:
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
    clean = {k: v for k, v in body.items() if k != "hmac_sha256"}
    msg = _GRANT_DOMAIN_PREFIX + canonical_json_bytes(clean)
    return hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()


def _compute_usage_hmac(body: Mapping[str, Any], key_bytes: bytes) -> str:
    clean = {k: v for k, v in body.items() if k != "hmac_sha256"}
    msg = _USAGE_DOMAIN_PREFIX + canonical_json_bytes(clean)
    return hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()


def _read_strict_json_dict(path: Path) -> Optional[Dict[str, Any]]:
    _assert_no_reparse((path.parent, path))
    if not path.is_file():
        return None
    try:
        raw_text = win_long_path(path).read_text(encoding="utf-8-sig")
        data = json.loads(raw_text, object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _is_pos_ts(val: Any) -> bool:
    return (
        not isinstance(val, bool)
        and isinstance(val, (int, float))
        and math.isfinite(val)
        and val > 0.0
    )


def _extract_valid_grant_times(
    grant: Dict[str, Any], now_ts: Optional[float]
) -> Optional[Tuple[float, float, float]]:
    if now_ts is not None and not _is_pos_ts(now_ts):
        return None
    issued, expires = grant.get("issued_at"), grant.get("expires_at")
    eff_now = time.time() if now_ts is None else float(now_ts)
    valid_nums = _is_pos_ts(issued) and _is_pos_ts(expires) and _is_pos_ts(eff_now)
    if not valid_nums or float(expires) <= float(issued):
        return None
    return float(issued), float(expires), eff_now


def _check_grant_ttl(grant: Dict[str, Any], ttl: int, now_ts: Optional[float]) -> Optional[str]:
    times = _extract_valid_grant_times(grant, now_ts)
    if times is None:
        return "invalid_timestamps"
    issued_f, expires_f, eff_now = times
    expired = (
        issued_f > eff_now + _MAX_FUTURE_SKEW_SEC
        or eff_now > expires_f
        or (eff_now - issued_f) > float(ttl)
    )
    return "grant_expired" if expired else None


def _check_grant_brief_id(grant: Dict[str, Any], expected_brief_id: Optional[str]) -> Optional[str]:
    raw_bid = grant.get("l0_brief_id")
    if raw_bid is not None and (
        not isinstance(raw_bid, str) or not _BRIEF_ID_RE.fullmatch(raw_bid)
    ):
        return "invalid_l0_brief_id"
    if expected_brief_id is not None:
        exp_s = str(expected_brief_id).strip()
        if (
            not raw_bid
            or not _BRIEF_ID_RE.fullmatch(exp_s)
            or not hmac.compare_digest(raw_bid, exp_s)
        ):
            return "brief_id_mismatch"
    return None


def _check_grant_plan_sha(
    grant: Dict[str, Any], expected_plan_sha256: Optional[str]
) -> Optional[str]:
    if expected_plan_sha256 is None:
        return None
    stored = str(grant.get("plan_sha256") or "").lower()
    if not is_valid_sha256_hex(expected_plan_sha256) or not hmac.compare_digest(
        stored, expected_plan_sha256.lower()
    ):
        return "plan_sha256_mismatch"
    return None


def _has_valid_binding_and_tier(grant: Dict[str, Any], clean_cid: str, repo_h12: str) -> bool:
    binding_ok = (grant.get("version"), grant.get("conv_id"), grant.get("repo_hash12")) == (
        "v1",
        clean_cid,
        repo_h12,
    )
    return binding_ok and grant.get("allowed_tier") in _ALLOWED_TIERS


def _check_grant_fields(
    grant: Dict[str, Any],
    clean_cid: str,
    repo_h12: str,
    expected_plan_sha256: Optional[str],
    now_ts: Optional[float],
    expected_brief_id: Optional[str] = None,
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
    err = _check_grant_brief_id(grant, expected_brief_id) or _check_grant_plan_sha(
        grant, expected_plan_sha256
    )
    return err if err is not None else _check_grant_ttl(grant, ttl, now_ts)


def _verify_usage_hmac_valid(usage: Dict[str, Any], key_bytes: Optional[bytes]) -> bool:
    if key_bytes is None:
        return False
    u_sig = usage.get("hmac_sha256")
    return is_valid_sha256_hex(u_sig) and hmac.compare_digest(
        _compute_usage_hmac(usage, key_bytes), str(u_sig).lower()
    )


def _check_usage_state(
    usage: Optional[Dict[str, Any]],
    gid: str,
    clean_cid: str,
    repo_h12: str,
    max_p: int,
    key_bytes: Optional[bytes] = None,
) -> Optional[str]:
    if usage is None or (
        usage.get("grant_id"),
        usage.get("conv_id"),
        usage.get("repo_hash12"),
    ) != (gid, clean_cid, repo_h12):
        return "missing_or_invalid_usage"
    if not _verify_usage_hmac_valid(usage, key_bytes):
        return "usage_hmac_mismatch"
    if usage.get("revoked") is not False:
        return "grant_revoked"
    used = usage.get("used_promotions")
    exhausted = isinstance(used, bool) or not isinstance(used, int) or used < 0 or used >= max_p
    return "promotions_exhausted" if exhausted else None


def resolve_session_grant_hmac_key_path(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve il percorso esterno della chiave HMAC session grant su NVMe locale."""
    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (
        env_p := resolve_temp_only_env_override(
            "NK_SESSION_GRANT_HMAC_KEY_PATH", repo_root=repo_root
        )
    ) is not None:
        cand = env_p
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "session_grant_hmac.key"
    _assert_no_reparse((cand.parent, cand))
    return cand.resolve()


def ensure_session_grant_hmac_key(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Crea la chiave HMAC session grant sotto Named Mutex e O_EXCL."""
    resolved = resolve_session_grant_hmac_key_path(key_path, repo_root=repo_root)
    with FailClosedNamedMutex(_GRANT_KEY_MUTEX, wait_ms=_MUTEX_WAIT_MS):
        if resolved.exists():
            _read_report_key_bytes(resolved)
        else:
            _create_report_key_exclusive(resolved)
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
    repo_dir = (
        resolve_local_appdata_dir()
        / "nk_hub"
        / "grants"
        / repo_path_hash12(Path(repo_root).resolve())
    )
    usage_path = repo_dir / f"grant_usage_{_validate_id(grant_id, 'grant_id')}.json"
    _assert_no_reparse((repo_dir.parent, repo_dir, usage_path))
    return usage_path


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


def _fail_res(reason: str, conv_id: str, grant_id: str = "") -> Tuple[Dict[str, Any], None, None]:
    extra = {"grant_id": grant_id} if grant_id else {}
    return {"valid": False, "reason": reason, "conv_id": conv_id, **extra}, None, None


def _l0_gate_msg(
    clean_cid: str, repo_h12: str, record: Mapping[str, Any]
) -> Tuple[Dict[str, Any], bytes]:
    clean_rec = {k: v for k, v in record.items() if k != "l0_signature"}
    msg = _L0_GATE_DOMAIN_PREFIX + canonical_json_bytes(
        {"conv_id": clean_cid, "repo_hash12": repo_h12, "record": clean_rec}
    )
    return clean_rec, msg


def sign_l0_gate_record(
    record: Dict[str, Any],
    repo_root: Union[str, Path],
    conv_id: str,
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Restituisce una copia di l0_gate_<cid>.json firmata HMAC-SHA256 in pure stdlib -S."""
    clean_cid = _validate_id(conv_id, "conv_id")
    repo_h12 = repo_path_hash12(Path(repo_root).resolve())
    clean_rec, msg = _l0_gate_msg(clean_cid, repo_h12, record)
    key_bytes = _read_report_key_bytes(ensure_session_grant_hmac_key(key_path, repo_root=repo_root))
    sig_hex = hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()
    return {
        **clean_rec,
        "l0_signature": {
            "version": "v1",
            "conv_id": clean_cid,
            "repo_hash12": repo_h12,
            "hmac_sha256": sig_hex,
        },
    }


def verify_l0_gate_record(
    record: Dict[str, Any],
    repo_root: Union[str, Path],
    conv_id: str,
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> bool:
    """Verifica fail-closed la firma HMAC-SHA256 di l0_gate_<cid>.json in pure stdlib -S."""
    if not isinstance(record, Mapping):
        return False
    try:
        clean_cid = _validate_id(conv_id, "conv_id")
        resolved_key = resolve_session_grant_hmac_key_path(key_path, repo_root=repo_root)
        key_bytes = _read_report_key_bytes(resolved_key)
    except (OSError, ValueError):
        return False
    sig, repo_h12 = record.get("l0_signature"), repo_path_hash12(Path(repo_root).resolve())
    bad_sig = (
        not isinstance(sig, Mapping)
        or sig.get("version") != "v1"
        or sig.get("conv_id") != clean_cid
        or sig.get("repo_hash12") != repo_h12
        or not is_valid_sha256_hex(sig.get("hmac_sha256"))
    )
    if bad_sig:
        return False
    _, msg = _l0_gate_msg(clean_cid, repo_h12, record)
    expected = hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, str(sig["hmac_sha256"]).lower())


def _merge_extra_scopes(extra_scopes: Optional[Sequence[str]]) -> Tuple[str, ...]:
    if not extra_scopes:
        return _DEFAULT_SCOPE_PREFIXES
    norm_ext = _normalize_safe_scope_prefixes(list(extra_scopes))
    if norm_ext is None:
        raise ValueError("extra_scopes non valido o non sicuro")
    return tuple(dict.fromkeys((*_DEFAULT_SCOPE_PREFIXES, *norm_ext)))


def _grant_covers_scopes(res: Mapping[str, Any], target_scopes: Sequence[str]) -> bool:
    grant_obj = res.get("grant")
    cur = set(grant_obj.get("scope_prefixes") or ()) if isinstance(grant_obj, Mapping) else set()
    return set(target_scopes).issubset(cur)


def _clean_opt_brief_id(l0_brief_id: Optional[str]) -> Optional[str]:
    return l0_brief_id.strip() if isinstance(l0_brief_id, str) and l0_brief_id.strip() else None


def _merge_scopes_preserving_existing(
    cur_raw: Any, extra_scopes: Optional[Sequence[str]]
) -> Tuple[str, ...]:
    cur_clean = _normalize_safe_scope_prefixes(cur_raw, require_list=True) or list(
        _DEFAULT_SCOPE_PREFIXES
    )
    if not extra_scopes:
        return tuple(cur_clean)
    norm_ext = _normalize_safe_scope_prefixes(list(extra_scopes))
    if norm_ext is None:
        raise ValueError("extra_scopes non valido o non sicuro")
    return tuple(dict.fromkeys((*cur_clean, *norm_ext)))


__all__ = [
    "ensure_session_grant_hmac_key",
    "resolve_grant_path",
    "resolve_session_grant_hmac_key_path",
    "sign_l0_gate_record",
    "verify_l0_gate_record",
]
