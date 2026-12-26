# [ROLE]: Pure-stdlib L0 gate HMAC verification and deferred Z2 handoff latch persistence/flush.
"""Pure-stdlib (-I -S) EX-06 L0 gate payload signing/verification and deferred Z2 latch flush."""

from __future__ import annotations

import hashlib
import hmac
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import _read_report_key_bytes
from _internal.nk_common.io import (
    atomic_write_json,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    win_long_path,
)
from _internal.nk_common.night_queue_store import (
    _ensure_hmac_key,
    _queue_ctx,
    resolve_queue_hmac_key_path,
    resolve_queue_path,
)
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_common.session_grant_crypto import (
    _ID_RE,
    _L0_GATE_DOMAIN_PREFIX,
    _MUTEX_WAIT_MS,
    _assert_no_reparse,
    _compute_grant_hmac,
    _compute_usage_hmac,
    _has_valid_binding_and_tier,
    _read_strict_json_dict,
    _resolve_usage_path,
    _validate_id,
    _write_json_checked,
    resolve_grant_path,
    resolve_session_grant_hmac_key_path,
)

_Z2_DOMAIN = b"nk-deferred-z2-v1:"
_DETACHED = 0x00000008 | 0x08000000 | 0x00000200


def _queue_mods() -> Tuple[Any, Any, Any, Any]:
    return _ensure_hmac_key, _queue_ctx, resolve_queue_hmac_key_path, resolve_queue_path


def sign_l0_gate_payload(
    record: Mapping[str, Any],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    conv_id: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Restituisce copia di l0_gate_<cid>.json firmata HMAC-SHA256 EX-06."""
    ensure_q_key, _, _, _ = _queue_mods()
    clean = {k: v for k, v in record.items() if k not in ("hmac_sha256", "l0_signature")}
    if conv_id and "conv_id" not in clean:
        clean["conv_id"] = str(conv_id).strip()
    if repo_root is not None and "repo_hash12" not in clean:
        clean["repo_hash12"] = repo_path_hash12(Path(repo_root).resolve())
    kb = _read_report_key_bytes(ensure_q_key(key_path, repo_root=repo_root))
    msg = _L0_GATE_DOMAIN_PREFIX + canonical_json_bytes(clean)
    clean["hmac_sha256"] = hmac.new(kb, msg, hashlib.sha256).hexdigest()
    return clean


def _verify_l0_sig_obj(gdata: Mapping[str, Any], kb: bytes, conv_id: str, exp_h12: str) -> bool:
    sig = gdata.get("l0_signature")
    bad_sig = (
        not isinstance(sig, Mapping)
        or sig.get("version") != "v1"
        or not is_valid_sha256_hex(sig.get("hmac_sha256"))
    )
    if bad_sig:
        return False
    if (conv_id and sig.get("conv_id") != conv_id) or (
        exp_h12 and sig.get("repo_hash12") != exp_h12
    ):
        return False
    body = {
        "conv_id": sig.get("conv_id"),
        "repo_hash12": sig.get("repo_hash12"),
        "record": {k: v for k, v in gdata.items() if k != "l0_signature"},
    }
    msg = _L0_GATE_DOMAIN_PREFIX + canonical_json_bytes(body)
    expected = hmac.new(kb, msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, str(sig["hmac_sha256"]).lower())


def _verify_l0_flat_hmac(gdata: Mapping[str, Any], kb: bytes, conv_id: str, exp_h12: str) -> bool:
    sig_hex = gdata.get("hmac_sha256")
    mismatch = (
        not is_valid_sha256_hex(sig_hex)
        or (conv_id and str(gdata.get("conv_id") or "") != conv_id)
        or (exp_h12 and str(gdata.get("repo_hash12") or "") != exp_h12)
    )
    if mismatch:
        return False
    clean = {k: v for k, v in gdata.items() if k != "hmac_sha256"}
    msg = _L0_GATE_DOMAIN_PREFIX + canonical_json_bytes(clean)
    expected = hmac.new(kb, msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, str(sig_hex).lower())


def verify_l0_gate_hmac(
    gdata: Mapping[str, Any],
    conv_id: str = "",
    repo_root: Optional[Union[str, Path]] = None,
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> bool:
    """Verifica EX-06 HMAC fail-closed in l0_gate_<cid>.json con binding conv_id/repo_hash12."""
    if not isinstance(gdata, Mapping) or (
        "l0_signature" not in gdata and "hmac_sha256" not in gdata
    ):
        return False
    exp_h12 = repo_path_hash12(Path(repo_root).resolve()) if repo_root is not None else ""
    if "l0_signature" in gdata:
        try:
            kb = _read_report_key_bytes(
                resolve_session_grant_hmac_key_path(key_path, repo_root=repo_root)
            )
        except (OSError, ValueError):
            return False
        return _verify_l0_sig_obj(gdata, kb, conv_id, exp_h12)
    _, _, res_q_key, _ = _queue_mods()
    try:
        kb = _read_report_key_bytes(res_q_key(key_path, repo_root=repo_root))
    except (OSError, ValueError):
        return False
    return _verify_l0_flat_hmac(gdata, kb, conv_id, exp_h12)


def _deferred_z2_path(repo_root: Union[str, Path], conv_id: str) -> Path:
    cid = str(conv_id or "").strip()
    if not _ID_RE.fullmatch(cid):
        raise ValueError(f"conv_id non valido per deferred_z2: {conv_id!r}")
    _, _, _, res_q_path = _queue_mods()
    return res_q_path(repo_root).parent / f"deferred_z2_{cid}.json"


def _pinned_handoff_script(repo_root: Union[str, Path]) -> str:
    return str(Path(repo_root).resolve() / "scripts" / "nk_session_handoff.py")


def record_deferred_z2_latch(
    repo_root: Union[str, Path],
    tp_path: str,
    conv_id: str,
    milestone_id: str,
    turn_val: int,
    script_path: str,
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Path:
    """Registra e firma HMAC-SHA256 un latch Z2 per-conversazione su NVMe."""
    _ = script_path
    ensure_q_key, q_ctx, _, _ = _queue_mods()
    h12, m_name = q_ctx(repo_root)
    lp = _deferred_z2_path(repo_root, conv_id)
    pinned_scr = _pinned_handoff_script(repo_root)
    _assert_no_reparse((lp.parent, lp))
    payload: Dict[str, Any] = {
        "repo_root": str(Path(repo_root).resolve()),
        "repo_hash12": h12,
        "tp_path": str(tp_path),
        "conv_id": str(conv_id).strip(),
        "milestone_id": str(milestone_id),
        "turn_val": int(turn_val),
        "script_path": pinned_scr,
        "recorded_at": time.time(),
    }
    kb = _read_report_key_bytes(ensure_q_key(key_path, repo_root=repo_root))
    msg = _Z2_DOMAIN + canonical_json_bytes(payload)
    payload["z2_hmac"] = hmac.new(kb, msg, hashlib.sha256).hexdigest()
    with FailClosedNamedMutex(m_name, wait_ms=2000):
        ok, err = atomic_write_json(
            lp,
            payload,
            sort_keys=True,
            ensure_parent=True,
            fsync_data=True,
            reparse_check=is_reparse_entry,
        )
        if not ok:
            raise OSError(f"Scrittura deferred_z2 latch fallita: {err}")
    return lp


def _load_verified_deferred_z2(
    lp: Path,
    repo_root: Union[str, Path],
    h12: str,
    key_path: Optional[Union[str, Path]],
) -> Optional[Tuple[str, str, str, str, int, str]]:
    _, _, res_q_key, _ = _queue_mods()
    try:
        raw_text = win_long_path(lp).read_text(encoding="utf-8-sig")
        rec = json.loads(raw_text, object_pairs_hook=no_dup_pairs_hook)
        kb = _read_report_key_bytes(res_q_key(key_path, repo_root=repo_root))
        z2_hmac = rec.get("z2_hmac") if isinstance(rec, dict) else None
        if (
            not isinstance(rec, dict)
            or rec.get("repo_hash12") != h12
            or not is_valid_sha256_hex(z2_hmac)
        ):
            return None
        clean = {k: v for k, v in rec.items() if k != "z2_hmac"}
        expected = hmac.new(
            kb, _Z2_DOMAIN + canonical_json_bytes(clean), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, str(z2_hmac).lower()):
            return None
        tp, cid = str(rec["tp_path"]), str(rec["conv_id"])
        scr = _pinned_handoff_script(repo_root)
        ms = str(rec.get("milestone_id") or "NK-ACS-AUTO")
        tv = int(rec.get("turn_val", 0))
        rr = str(Path(repo_root).resolve())
        valid = bool(_ID_RE.fullmatch(cid)) and str(rec.get("script_path") or "") == scr
        return (tp, cid, scr, ms, tv, rr) if valid else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _spawn_deferred_z2_proc(cmd: List[str], rr: str) -> None:
    if sys.platform == "win32":
        subprocess.Popen(
            cmd,
            cwd=rr,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=_DETACHED,
            shell=False,
        )
    else:
        subprocess.Popen(
            cmd,
            cwd=rr,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
            shell=False,
        )


def _flush_single_deferred_z2(
    lp: Path,
    repo_root: Union[str, Path],
    h12: str,
    key_path: Optional[Union[str, Path]],
) -> bool:
    _assert_no_reparse((lp.parent, lp))
    if not lp.is_file():
        return False
    parsed = _load_verified_deferred_z2(lp, repo_root, h12, key_path)
    if parsed is None:
        lp.unlink(missing_ok=True)
        return False
    tp, cid, scr, ms, tv, rr = parsed
    bad_files = (
        not Path(scr).is_file()
        or is_reparse_entry(Path(scr))
        or not Path(tp).is_file()
        or is_reparse_entry(Path(tp))
    )
    if bad_files:
        lp.unlink(missing_ok=True)
        return False
    base_args = [
        "--project-root",
        rr,
        "--transcript",
        tp,
        "--conversation-id",
        cid,
        "--milestone-id",
        ms,
    ]
    mode_args = (
        ["--compact-checkpoint", *base_args]
        if tv <= 0
        else ["--auto-checkpoint", *base_args, "--turn", str(tv)]
    )
    _spawn_deferred_z2_proc([sys.executable, "-B", "-u", scr, *mode_args], rr)
    lp.unlink(missing_ok=True)
    return True


def _flush_candidates(
    cands: Sequence[Path],
    repo_root: Union[str, Path],
    h12: str,
    key_path: Optional[Union[str, Path]],
) -> bool:
    return any([_flush_single_deferred_z2(cand, repo_root, h12, key_path) for cand in cands])


def flush_deferred_z2(
    repo_root: Union[str, Path],
    conv_id: Optional[str] = None,
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> bool:
    """Avvia in background eventuali checkpoint Z2 differiti firmati HMAC e rimuove il latch."""
    _, q_ctx, _, res_q_path = _queue_mods()
    h12, m_name = q_ctx(repo_root)
    q_dir = res_q_path(repo_root).parent
    _assert_no_reparse((q_dir,))
    with FailClosedNamedMutex(m_name, wait_ms=2000):
        cands = (
            [_deferred_z2_path(repo_root, conv_id)]
            if conv_id
            else sorted(q_dir.glob("deferred_z2_*.json"))
        )
        return _flush_candidates(cands, repo_root, h12, key_path)


def _assert_no_active_revocation_for_reissue(
    resolved_repo: Path, grant_path: Path, key_bytes: bytes
) -> None:
    if not grant_path.exists():
        return
    existing = _read_strict_json_dict(grant_path)
    if existing is None or not _ID_RE.fullmatch(str(existing.get("grant_id") or "")):
        raise ValueError(
            "Grant esistente corrotto o grant_id invalido: "
            "impossibile riemettere senza allow_reissue_revoked=True"
        )
    ex_usage = _read_strict_json_dict(_resolve_usage_path(resolved_repo, str(existing["grant_id"])))
    if ex_usage is None:
        raise ValueError(
            "Stato grant usage mancante per grant esistente: "
            "impossibile riemettere senza allow_reissue_revoked=True"
        )
    if ex_usage.get("revoked") is not False:
        raise ValueError(
            "Grant gia revocato: impossibile riemettere senza allow_reissue_revoked=True"
        )
    ex_sig = ex_usage.get("hmac_sha256")
    if not is_valid_sha256_hex(ex_sig) or not hmac.compare_digest(
        _compute_usage_hmac(ex_usage, key_bytes), str(ex_sig).lower()
    ):
        raise ValueError(
            "Stato grant usage corrotto o manomesso: "
            "impossibile sovrascrivere senza allow_reissue_revoked=True"
        )


def _write_grant_and_usage_unlocked(
    resolved_repo: Path,
    clean_cid: str,
    grant_id: str,
    grant: Dict[str, Any],
    usage_init: Dict[str, Any],
    key_bytes: bytes,
    allow_reissue_revoked: bool,
) -> None:
    grant_path = resolve_grant_path(resolved_repo, clean_cid)
    if not allow_reissue_revoked:
        _assert_no_active_revocation_for_reissue(resolved_repo, grant_path, key_bytes)
    _write_json_checked(grant_path, grant, "Scrittura session grant fallita")
    _write_json_checked(
        _resolve_usage_path(resolved_repo, grant_id), usage_init, "Scrittura grant usage fallita"
    )


def _persist_grant_and_usage_locked(
    resolved_repo: Path,
    clean_cid: str,
    repo_h12: str,
    grant_id: str,
    grant: Dict[str, Any],
    usage_init: Dict[str, Any],
    key_bytes: bytes,
    allow_reissue_revoked: bool,
) -> None:
    with FailClosedNamedMutex(f"Local\\NK_GrantUsage_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        _write_grant_and_usage_unlocked(
            resolved_repo,
            clean_cid,
            grant_id,
            grant,
            usage_init,
            key_bytes,
            allow_reissue_revoked,
        )


def _verify_grant_hmac_for_revoke(
    grant: Dict[str, Any],
    clean_cid: str,
    repo_h12: str,
    key_path: Optional[Union[str, Path]],
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Tuple[Optional[bytes], Optional[str]]:
    if not _has_valid_binding_and_tier(grant, clean_cid, repo_h12):
        return None, "binding_or_tier_mismatch"
    sig_hex = grant.get("hmac_sha256")
    if not is_valid_sha256_hex(sig_hex):
        return None, "invalid_hmac_format"
    try:
        key_bytes = _read_report_key_bytes(
            resolve_session_grant_hmac_key_path(key_path, repo_root=repo_root)
        )
    except (OSError, ValueError):
        return None, "key_or_reparse_error"
    if not hmac.compare_digest(_compute_grant_hmac(grant, key_bytes), str(sig_hex).lower()):
        return None, "hmac_mismatch"
    return key_bytes, None


def _revoke_grant_locked(
    resolved_repo: Path,
    clean_cid: str,
    repo_h12: str,
    grant_path: Path,
    reason: str,
    key_path: Optional[Union[str, Path]],
) -> Dict[str, Any]:
    grant = _read_strict_json_dict(grant_path)
    if grant is None or not _ID_RE.fullmatch(str(grant.get("grant_id") or "")):
        return {"revoked": False, "reason": "missing_or_invalid_grant", "conv_id": clean_cid}
    key_bytes, auth_err = _verify_grant_hmac_for_revoke(
        grant, clean_cid, repo_h12, key_path, repo_root=resolved_repo
    )
    if auth_err is not None or key_bytes is None:
        return {"revoked": False, "reason": auth_err or "hmac_mismatch", "conv_id": clean_cid}
    gid = str(grant["grant_id"])
    usage_path = _resolve_usage_path(resolved_repo, gid)
    usage = _read_strict_json_dict(usage_path) or {
        "grant_id": gid,
        "conv_id": clean_cid,
        "repo_hash12": repo_h12,
        "used_promotions": 0,
        "last_batch_id": "",
    }
    clean_reason = str(reason or "user_revoked").strip() or "user_revoked"
    usage.update({"revoked": True, "revoked_reason": clean_reason, "revoked_at": time.time()})
    usage["hmac_sha256"] = _compute_usage_hmac(usage, key_bytes)
    _write_json_checked(usage_path, usage, "Revoca grant usage fallita")
    return {"revoked": True, "grant_id": gid, "conv_id": clean_cid, "reason": clean_reason}


def revoke_session_grant(
    repo_root: Union[str, Path],
    conv_id: str,
    reason: str = "user_revoked",
    *,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Verifica HMAC grant e marca il session grant come revocato atomicamente sotto Named Mutex."""
    clean_cid = _validate_id(conv_id, "conv_id", reject_default=True)
    resolved_repo = Path(repo_root).resolve()
    repo_h12 = repo_path_hash12(resolved_repo)
    grant_path = resolve_grant_path(resolved_repo, clean_cid)
    with FailClosedNamedMutex(f"Local\\NK_GrantUsage_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        return _revoke_grant_locked(
            resolved_repo, clean_cid, repo_h12, grant_path, reason, key_path
        )


__all__ = [
    "flush_deferred_z2",
    "record_deferred_z2_latch",
    "revoke_session_grant",
    "sign_l0_gate_payload",
    "verify_l0_gate_hmac",
]
