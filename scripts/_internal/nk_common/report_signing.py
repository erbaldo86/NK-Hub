# [ROLE]: Domain-separated HMAC-SHA256 report signing and live chain anchor hashing (pure stdlib).
"""Firma HMAC-SHA256 dei report e calcolo live chain anchor pure stdlib."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple, Union

from _internal.nk_common.io import (
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    win_long_path,
)
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    repo_path_hash12,
    resolve_local_appdata_dir,
)

REPORT_SIGNING_DOMAINS = frozenset(
    {"dast", "sast", "cov", "mut", "rsi", "gt14", "mcp", "cache", "blind_panel"}
)
_REPORT_HMAC_KEY_MUTEX = "Local\\NK_ReportSigningHmacKey"
_KEY_MUTEX_WAIT_MS = 5000
_MAX_REPORT_TTL_SEC = 1800.0
_MAX_REPORT_SKEW_SEC = 30.0


def resolve_report_signing_hmac_key_path(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve il percorso esterno della chiave HMAC per i report su NVMe locale."""
    from _internal.nk_common.governance_seal import resolve_temp_only_env_override

    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    elif (
        env_p := resolve_temp_only_env_override(
            "NK_REPORT_SIGNING_HMAC_KEY_PATH", repo_root=repo_root
        )
    ) is not None:
        cand = env_p
    else:
        cand = resolve_local_appdata_dir() / "nk_hub" / "report_signing_hmac.key"
    if is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise OSError(f"Reparse point vietato su chiave HMAC report: {cand}")
    return cand.resolve()


def _read_report_key_bytes(resolved: Path, *, label: str = "report") -> bytes:
    if is_reparse_entry(resolved) or not resolved.is_file():
        raise ValueError(f"Chiave HMAC {label} assente o non valida: {resolved}")
    if not (raw := resolved.read_bytes().strip()):
        raise ValueError(f"Chiave HMAC {label} vuota: {resolved}")
    return raw


def _read_key_bytes(resolved: Path) -> bytes:
    return _read_report_key_bytes(resolved, label="ledger")


def _create_report_key_exclusive(resolved: Path) -> None:
    win_long_path(resolved.parent).mkdir(parents=True, exist_ok=True)
    if is_reparse_entry(resolved.parent) or is_reparse_entry(resolved):
        raise OSError(f"Reparse point vietato su directory chiave report: {resolved.parent}")
    try:
        fd = os.open(
            str(win_long_path(resolved)),
            os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
            0o600,
        )
    except FileExistsError:
        _read_report_key_bytes(resolved)
        return
    try:
        payload = secrets.token_hex(32).encode("ascii")
        view, written = memoryview(payload), 0
        while written < len(view):
            if (n_written := os.write(fd, view[written:])) <= 0:
                raise OSError("Short write su chiave HMAC report")
            written += n_written
        os.fsync(fd)
    finally:
        os.close(fd)


def ensure_report_signing_hmac_key(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Crea la chiave HMAC esterna per report sotto Named Mutex e O_EXCL."""
    resolved = resolve_report_signing_hmac_key_path(key_path, repo_root=repo_root)
    with FailClosedNamedMutex(_REPORT_HMAC_KEY_MUTEX, wait_ms=_KEY_MUTEX_WAIT_MS):
        _read_report_key_bytes(resolved) if resolved.exists() else _create_report_key_exclusive(
            resolved
        )
        return resolved


def _normalize_signing_domain(domain: str) -> str:
    clean = str(domain or "").strip().lower()
    if clean not in REPORT_SIGNING_DOMAINS:
        raise ValueError(f"Dominio firma report non supportato: {domain!r}")
    return clean


def _normalize_staging_sha(staging_manifest_sha256: str) -> str:
    clean = str(staging_manifest_sha256 or "").strip().lower()
    if clean and not is_valid_sha256_hex(clean):
        raise ValueError(
            f"staging_manifest_sha256 non valido per firma report: {staging_manifest_sha256!r}"
        )
    return clean


def _parse_pos_finite(val: Any) -> Optional[float]:
    if isinstance(val, bool) or val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) and num > 0.0 else None


def _build_domain_message(
    domain: str,
    body: Mapping[str, Any],
    repo_h12: str,
    staging_sha: str,
    issued_at: float,
) -> bytes:
    canonical_envelope = {
        "version": "v1",
        "domain": domain,
        "repo_hash12": repo_h12,
        "staging_manifest_sha256": staging_sha,
        "issued_at": issued_at,
        "payload": {k: v for k, v in body.items() if k != "report_signature"},
    }
    return f"nk-report-v1:{domain}:".encode("ascii") + canonical_json_bytes(canonical_envelope)


def sign_report_payload(
    domain: str,
    payload: Mapping[str, Any],
    repo_root: Union[str, Path],
    staging_manifest_sha256: str = "",
    *,
    issued_at: Optional[float] = None,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Restituisce una copia del report arricchita con report_signature HMAC domain-separated."""
    clean_domain = _normalize_signing_domain(domain)
    clean_stg = _normalize_staging_sha(staging_manifest_sha256)
    eff_issued = time.time() if issued_at is None else _parse_pos_finite(issued_at)
    if eff_issued is None:
        raise ValueError(f"issued_at non valido per firma report: {issued_at!r}")
    repo_h12 = repo_path_hash12(Path(repo_root).resolve())
    key_bytes = _read_report_key_bytes(
        ensure_report_signing_hmac_key(key_path, repo_root=repo_root)
    )
    msg = _build_domain_message(clean_domain, payload, repo_h12, clean_stg, eff_issued)
    sig_hex = hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()
    out = {k: v for k, v in payload.items() if k != "report_signature"}
    out["report_signature"] = {
        "version": "v1",
        "domain": clean_domain,
        "repo_hash12": repo_h12,
        "staging_manifest_sha256": clean_stg,
        "issued_at": eff_issued,
        "hmac_sha256": sig_hex,
    }
    return out


def _verify_report_binding(
    sig_meta: Dict[str, Any],
    clean_domain: str,
    exp_h12: str,
    expected_staging_sha: Optional[str],
) -> Tuple[str, Optional[str]]:
    if sig_meta.get("version") != "v1":
        return "", "invalid_signature_version"
    if str(sig_meta.get("domain") or "").strip().lower() != clean_domain:
        return "", "domain_mismatch"
    if str(sig_meta.get("repo_hash12") or "").strip().lower() != exp_h12:
        return "", "repo_hash12_mismatch"
    sig_stg = str(sig_meta.get("staging_manifest_sha256") or "").strip().lower()
    if sig_stg and not is_valid_sha256_hex(sig_stg):
        return "", "invalid_staging_manifest_sha256"
    if expected_staging_sha is not None and not hmac.compare_digest(
        sig_stg, str(expected_staging_sha).strip().lower()
    ):
        return "", "staging_manifest_mismatch"
    return sig_stg, None


def _verify_report_freshness(
    sig_meta: Mapping[str, Any], max_age_sec: float, now_ts: Optional[float]
) -> Tuple[float, Optional[str]]:
    issued_val = _parse_pos_finite(sig_meta.get("issued_at"))
    if issued_val is None:
        return 0.0, "invalid_issued_at"
    eff_now = time.time() if now_ts is None else _parse_pos_finite(now_ts)
    if eff_now is None:
        return 0.0, "invalid_now_ts"
    eff_max_age = _parse_pos_finite(max_age_sec)
    if eff_max_age is None:
        return 0.0, "invalid_max_age"
    if issued_val > eff_now + _MAX_REPORT_SKEW_SEC:
        return 0.0, "future_issued_at"
    return (0.0, "expired_report") if (eff_now - issued_val) > eff_max_age else (issued_val, None)


def _verify_report_hmac_digest(
    clean_domain: str,
    report: Mapping[str, Any],
    binding: Tuple[str, str, float],
    sig_hex: Any,
    key_path: Optional[Union[str, Path]],
    repo_root: Union[str, Path],
) -> Tuple[bool, str]:
    exp_h12, sig_stg, issued_val = binding
    if not is_valid_sha256_hex(sig_hex):
        return False, "invalid_hmac_format"
    try:
        key_bytes = _read_report_key_bytes(
            resolve_report_signing_hmac_key_path(key_path, repo_root=repo_root)
        )
        expected_msg = _build_domain_message(clean_domain, report, exp_h12, sig_stg, issued_val)
    except (OSError, ValueError):
        return False, "missing_hmac_key"
    expected_sig = hmac.new(key_bytes, expected_msg, hashlib.sha256).hexdigest()
    return (
        (True, "ok")
        if hmac.compare_digest(expected_sig, str(sig_hex).lower())
        else (False, "hmac_mismatch")
    )


def verify_report_payload(
    domain: str,
    report: Mapping[str, Any],
    repo_root: Union[str, Path],
    expected_staging_manifest_sha256: Optional[str] = None,
    *,
    max_age_sec: float = _MAX_REPORT_TTL_SEC,
    now_ts: Optional[float] = None,
    key_path: Optional[Union[str, Path]] = None,
) -> Tuple[bool, str]:
    """Verifica firma HMAC, dominio, repo_hash12, manifest e freschezza in fail-closed."""
    try:
        clean_domain = _normalize_signing_domain(domain)
    except ValueError:
        return False, "invalid_domain"
    sig_meta = report.get("report_signature") if isinstance(report, Mapping) else None
    if not isinstance(sig_meta, dict):
        return False, "missing_report_signature"
    exp_h12 = repo_path_hash12(Path(repo_root).resolve())
    sig_stg, bind_err = _verify_report_binding(
        sig_meta, clean_domain, exp_h12, expected_staging_manifest_sha256
    )
    if bind_err is not None:
        return False, bind_err
    issued_val, fresh_err = _verify_report_freshness(sig_meta, max_age_sec, now_ts)
    if fresh_err is not None:
        return False, fresh_err
    return _verify_report_hmac_digest(
        clean_domain,
        report,
        (exp_h12, sig_stg, issued_val),
        sig_meta.get("hmac_sha256"),
        key_path,
        repo_root,
    )


def sha256_lf_file(fp: Path) -> str:
    """Calcola SHA-256 normalizzando CRLF in LF."""
    return hashlib.sha256(fp.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def hash_tree_manifest(base_dir: Path, root: Path, suffixes: Tuple[str, ...]) -> str:
    """Calcola SHA-256 deterministico della mappa path->sha256 LF dei file sotto base_dir."""
    entries: Dict[str, str] = {}
    if base_dir.is_dir():
        for fp in sorted(base_dir.rglob("*")):
            if (
                fp.is_file()
                and fp.suffix.lower() in suffixes
                and "__pycache__" not in fp.parts
                and ".pytest_cache" not in fp.parts
            ):
                entries[fp.relative_to(root).as_posix()] = sha256_lf_file(fp)
    return hashlib.sha256(
        json.dumps(entries, sort_keys=True, ensure_ascii=True).encode("utf-8")
    ).hexdigest()


def read_last_nonempty_line(fp: Path, chunk_size: int = 4096) -> str:
    """Legge da EOF l'ultima riga non vuota a chunk (>4KB safe)."""
    if not fp.is_file():
        return ""
    try:
        with open(win_long_path(fp), "rb") as tf:
            tf.seek(0, os.SEEK_END)
            if (pos := tf.tell()) <= 0:
                return ""
            tail = b""
            while pos > 0:
                read_sz = min(chunk_size, pos)
                pos -= read_sz
                tf.seek(pos, os.SEEK_SET)
                tail = tf.read(read_sz) + tail
                if not (stripped := tail.rstrip(b"\r\n \t")):
                    tail = b""
                    continue
                if (nl_idx := stripped.rfind(b"\n")) >= 0:
                    return stripped[nl_idx + 1 :].decode("utf-8", errors="replace").strip()
            stripped = tail.rstrip(b"\r\n \t")
            return stripped.decode("utf-8", errors="replace").strip() if stripped else ""
    except OSError:
        return ""


def compute_live_chain_anchor_parts(root: Path) -> Tuple[Path, str, str, str, str, str]:
    """Calcola (oracle_lock_file, oracle_sha, tests_sha, scripts_sha, agents_sha, chain_anchor)."""
    res_root = Path(root).resolve()
    oracle_p = res_root / "nk_tracking" / "oracle_lock.json"
    if not oracle_p.is_file() and (res_root / "oracle_lock.json").is_file():
        oracle_p = res_root / "oracle_lock.json"
    oracle_sha = sha256_lf_file(oracle_p) if oracle_p.is_file() else hashlib.sha256(b"").hexdigest()
    tests_sha = hash_tree_manifest(res_root / "tests", res_root, (".py", ".json"))
    scripts_sha = hash_tree_manifest(res_root / "scripts", res_root, (".py",))
    agents_sha = hash_tree_manifest(res_root / ".agents", res_root, (".py", ".md", ".json"))
    last_tel = read_last_nonempty_line(res_root / "nk_tracking" / "rsi_telemetry.jsonl")
    chain_anchor = hashlib.sha256(
        f"{oracle_sha}|{tests_sha}|{scripts_sha}|{agents_sha}|{last_tel}".encode("utf-8")
    ).hexdigest()
    return oracle_p, oracle_sha, tests_sha, scripts_sha, agents_sha, chain_anchor


def compute_live_chain_anchor_sha256(root: Path) -> str:
    """Calcola chain_anchor_sha256 condiviso tra nk_hook_gate e win32_2pc_engine."""
    return compute_live_chain_anchor_parts(root)[-1]


__all__ = [
    "REPORT_SIGNING_DOMAINS",
    "_KEY_MUTEX_WAIT_MS",
    "_MAX_REPORT_SKEW_SEC",
    "_MAX_REPORT_TTL_SEC",
    "_REPORT_HMAC_KEY_MUTEX",
    "_build_domain_message",
    "_create_report_key_exclusive",
    "_normalize_signing_domain",
    "_normalize_staging_sha",
    "_parse_pos_finite",
    "_read_key_bytes",
    "_read_report_key_bytes",
    "_verify_report_binding",
    "_verify_report_freshness",
    "compute_live_chain_anchor_parts",
    "compute_live_chain_anchor_sha256",
    "ensure_report_signing_hmac_key",
    "hash_tree_manifest",
    "read_last_nonempty_line",
    "resolve_report_signing_hmac_key_path",
    "sha256_lf_file",
    "sign_report_payload",
    "verify_report_payload",
]
