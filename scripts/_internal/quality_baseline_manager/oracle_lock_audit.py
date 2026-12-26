# -*- coding: utf-8 -*-
# [ROLE]: Fail-closed oracle_lock.json and mandatory Hub lock manifest verification.
"""Audit fail-closed di oracle_lock.json, combined_sha256, file non tracciati e lock Hub."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common import NK_MANDATORY_HUB_LOCKS
from _internal.nk_common.io import is_valid_sha256_hex
from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest
from _internal.quality_baseline_manager import _resolve_workspace_root_from_baseline

_is_hex_sha256 = is_valid_sha256_hex
_MANDATORY_SUB_LOCK_TARGETS: Dict[str, Tuple[str, ...]] = {
    "oracle_lock_holdout.json": ("nk_tracking", "oracle_holdout"),
    "governance_lock.json": ("scripts",),
}
_MIRROR_LOCK_SUFFIXES: Tuple[str, ...] = (
    "nk_tracking/oracle_holdout",
    "nk_genome/configs/tensor_rsi",
    "scripts/_internal/tensor_rsi",
    "tests",
    "scripts",
)


def _oracle_anom(
    baseline_val: Any, current_val: Any, message: str, field: Optional[str] = None
) -> Dict[str, Any]:
    anom: Dict[str, Any] = {
        "metric": "oracle_lock_integrity",
        "baseline_value": baseline_val,
        "current_value": current_val,
        "direction": "higher_is_better",
        "message": message,
    }
    if field is not None:
        anom["field"] = field
    return anom


def _resolve_locked_target_file(
    ws_root: Path, lock_target: Optional[Path], rel_entry: str
) -> Optional[Path]:
    """Risolve il path fisico bloccato sul disco di produzione senza fallback verso .staging/."""
    cands = ([(lock_target / rel_entry).resolve()] if lock_target is not None else []) + [
        (ws_root / "tests" / rel_entry).resolve(),
        (ws_root / rel_entry).resolve(),
    ]
    return next(
        (cand for cand in cands if (cand == ws_root or ws_root in cand.parents) and cand.is_file()),
        None,
    )


def _check_single_oracle_entry(
    ws_root: Path,
    lock_target: Optional[Path],
    rel_entry: str,
    expected_sha: Any,
    raw_files: Any,
    raw_locked: Any,
    cur_effective_map: Dict[str, str],
) -> Optional[Dict[str, Any]]:
    target_file = _resolve_locked_target_file(ws_root, lock_target, rel_entry)
    if target_file is None:
        return _oracle_anom(
            "PRESENT",
            "MISSING",
            f"File registrato in oracle_lock.json mancante su disco: {rel_entry}",
        )
    in_files_dict = isinstance(raw_files, dict) and rel_entry in raw_files
    in_locked_dict = isinstance(raw_locked, dict) and rel_entry in raw_locked
    if expected_sha is None and not in_files_dict and not in_locked_dict:
        return _oracle_anom(
            "VALID_64HEX_SHA256",
            "MISSING_DIGEST",
            f"Voce oracle_lock.json priva di digest SHA-256 per {rel_entry}",
        )
    if not _is_hex_sha256(expected_sha):
        return _oracle_anom(
            "VALID_64HEX_SHA256",
            repr(expected_sha),
            f"Digest SHA-256 non valido in oracle_lock.json per {rel_entry}",
        )
    lf_bytes = target_file.read_bytes().replace(b"\r\n", b"\n")
    lf_sha, crlf_sha = (
        hashlib.sha256(lf_bytes).hexdigest(),
        hashlib.sha256(lf_bytes.replace(b"\n", b"\r\n")).hexdigest(),
    )
    if str(expected_sha).lower() not in (lf_sha, crlf_sha):
        return _oracle_anom(
            str(expected_sha).lower(),
            lf_sha,
            f"Mismatch SHA-256 in oracle_lock.json per {rel_entry}",
        )
    if in_files_dict:
        cur_effective_map[rel_entry] = str(expected_sha)
    return None


def _collect_lock_items(lock_data: Dict[str, Any]) -> List[Tuple[str, Any]]:
    items: List[Tuple[str, Any]] = []
    for key in ("locked_files", "files"):
        if isinstance(raw := lock_data.get(key), dict):
            items.extend((str(k), v) for k, v in raw.items())
        elif isinstance(raw, list):
            items.extend((str(item), None) for item in raw)
    return items


def _check_combined_lock_sha(
    lock_data: Dict[str, Any],
    raw_files: Any,
    cur_effective_map: Dict[str, str],
    had_file_issue: bool,
) -> Optional[Dict[str, Any]]:
    if not (isinstance(raw_files, dict) and len(raw_files) > 0 and not had_file_issue):
        return None
    saved = lock_data.get("combined_sha256")
    if not isinstance(saved, str) or not _is_hex_sha256(saved):
        return _oracle_anom(
            "VALID_64HEX_SHA256",
            repr(saved),
            "Campo combined_sha256 mancante o non valido in oracle_lock.json",
            field="combined_sha256",
        )
    if len(cur_effective_map) != len(raw_files):
        return _oracle_anom(
            len(raw_files),
            len(cur_effective_map),
            "Copertura mappa SHA-256 incompleta in oracle_lock.json",
            field="combined_sha256",
        )
    computed = hashlib.sha256(
        json.dumps(cur_effective_map, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return (
        _oracle_anom(saved.lower(), computed, "Mismatch combined_sha256 in oracle_lock.json")
        if computed != saved.lower()
        else None
    )


def _match_mirror_lock_target(ws_root: Path, raw_target: str) -> Optional[Path]:
    """Risolve un suffisso noto di mirror cross-path entro ws_root se esistente."""
    raw_low = raw_target.replace("\\", "/").rstrip("/").lower()
    for suf in _MIRROR_LOCK_SUFFIXES:
        if raw_low.endswith(f"/{suf}") or raw_low == suf:
            cand_mirror = (ws_root / suf).resolve()
            if cand_mirror.exists():
                return cand_mirror
    return None


def _resolve_lock_target_for_ws(
    lock_name: str, ws_root: Path, raw_target: Any, default_sub: Optional[Path] = None
) -> Optional[Path]:
    """Risolve la directory target del lock entro ws_root tollerando mirror cross-path."""
    if isinstance(raw_target, str) and (stripped := raw_target.strip()):
        raw_p = Path(stripped)
        cand_lt = (raw_p if raw_p.is_absolute() else (ws_root / "nk_tracking" / raw_p)).resolve()
        if (cand_lt == ws_root or ws_root in cand_lt.parents) and cand_lt.exists():
            return cand_lt
        if (mirrored := _match_mirror_lock_target(ws_root, raw_target)) is not None:
            return mirrored
    sub_parts = _MANDATORY_SUB_LOCK_TARGETS.get(lock_name)
    return ws_root.joinpath(*sub_parts).resolve() if sub_parts is not None else default_sub


def _is_full_hub_for_locks(ws_root: Path) -> bool:
    """Riconosce il repo Hub completo per verificare tutti gli NK_MANDATORY_HUB_LOCKS."""
    return (
        (ws_root / ".agents" / "skills").is_dir()
        and (ws_root / "nk_genome").is_dir()
        and (ws_root / "scripts" / "tensor_rsi.py").is_file()
    )


def _read_lock_target_field(lk_path: Path) -> Any:
    """Legge in modo fail-safe il campo opzionale target da un file lock JSON."""
    try:
        raw_obj = json.loads(lk_path.read_text(encoding="utf-8-sig"))
        return raw_obj.get("target") if isinstance(raw_obj, dict) else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _check_mandatory_extra_hub_locks(ws_root: Path) -> List[Dict[str, Any]]:
    """
    Verifica i manifest aggiuntivi in NK_MANDATORY_HUB_LOCKS tramite verify_oracle_lock_manifest.
    """
    anoms: List[Dict[str, Any]] = []
    for lock_name in NK_MANDATORY_HUB_LOCKS:
        if lock_name == "oracle_lock.json":
            continue
        lk_path = ws_root / "nk_tracking" / lock_name
        if not lk_path.is_file():
            anoms.append(
                _oracle_anom(
                    "PRESENT",
                    "MISSING",
                    f"File {lock_name} obbligatorio mancante.",
                    field=lock_name,
                )
            )
            continue
        eff_target = (
            _resolve_lock_target_for_ws(
                lock_name, ws_root, _read_lock_target_field(lk_path), default_sub=ws_root
            )
            or ws_root
        )
        if not (
            res := verify_oracle_lock_manifest(
                lk_path, eff_target, require_hmac=(lock_name == "governance_lock.json")
            )
        ).get("passed"):
            mism = "; ".join(str(x) for x in (res.get("mismatches") or [])[:5])
            anoms.append(
                _oracle_anom(
                    "VERIFIED",
                    str(res.get("status") or "FAIL"),
                    f"Integrita {lock_name} fallita: {mism}",
                    field=lock_name,
                )
            )
    return anoms


def _check_untracked_oracle_files(
    lock_file: Path, lock_data: Dict[str, Any], ws_root: Path, lock_target: Optional[Path]
) -> List[Dict[str, Any]]:
    """Rileva file non tracciati (added:) o escape nel target di oracle_lock.json (saltato in
    mode=pinned_subset).
    """
    if str(lock_data.get("mode") or "").strip().lower() == "pinned_subset":
        return []
    raw_files = lock_data.get("files")
    if not isinstance(raw_files, dict) or not raw_files:
        return []
    eff_target = lock_target or ((ws_root / "tests") if (ws_root / "tests").is_dir() else ws_root)
    mf_res = verify_oracle_lock_manifest(lock_file, eff_target)
    if mf_res.get("passed"):
        return []
    mism = [
        str(x)
        for x in (mf_res.get("mismatches") or [])
        if str(x).startswith(("added:", "escaped:"))
    ]
    return (
        [
            _oracle_anom(
                "NO_UNTRACKED_FILES",
                mism[0],
                f"File non tracciati o escape in oracle_lock.json: {', '.join(mism[:5])}",
            )
        ]
        if mism
        else []
    )


def _collect_missing_lock_anomalies(
    ws_root: Path, b_file: Path, require_lock: Optional[bool], is_full_hub: bool
) -> List[Dict[str, Any]]:
    """Segnala l'assenza di oracle_lock.json e dei lock Hub obbligatori se applicabile."""
    _ = b_file
    must_exist = (
        require_lock
        if require_lock is not None
        else (
            (
                (ws_root / ".agents" / "AGENTS.md").is_file()
                or (ws_root / ".agents" / "skills").is_dir()
            )
            and (ws_root / "tests").is_dir()
        )
    )
    anoms = (
        [
            _oracle_anom(
                "PRESENT", "MISSING", "File oracle_lock.json mancante nel workspace sovrano."
            )
        ]
        if must_exist
        else []
    )
    return anoms + (_check_mandatory_extra_hub_locks(ws_root) if is_full_hub else [])


def _verify_oracle_lock_coherence(baseline_path: str, require_lock: Optional[bool] = None) -> list:
    """Verifica fail-closed esistenza fisica, digest SHA-256, added files e lock obbligatori Hub."""
    b_file = Path(baseline_path).resolve()
    ws_root = (
        _resolve_workspace_root_from_baseline(baseline_path)
        if b_file.parent.name == "nk_tracking"
        else b_file.parent
    )
    is_full_hub = _is_full_hub_for_locks(ws_root)
    lock_file = next(
        (
            c
            for c in (
                ws_root / "nk_tracking" / "oracle_lock.json",
                b_file.parent / "oracle_lock.json",
            )
            if c.is_file()
        ),
        None,
    )
    if lock_file is None:
        return _collect_missing_lock_anomalies(ws_root, b_file, require_lock, is_full_hub)
    try:
        if not isinstance(lock_data := json.loads(lock_file.read_text(encoding="utf-8-sig")), dict):
            return [
                _oracle_anom(
                    "VALID_DICT",
                    "INVALID_ROOT",
                    "Il file oracle_lock.json non contiene un dizionario valido.",
                )
            ]
        if not (locked_items := _collect_lock_items(lock_data)):
            return [
                _oracle_anom(
                    "NON_EMPTY_LOCK",
                    "EMPTY",
                    "Il file oracle_lock.json non contiene file protetti.",
                )
            ]
        lock_target = _resolve_lock_target_for_ws(
            "oracle_lock.json", ws_root, lock_data.get("target")
        )
        cur_effective_map: Dict[str, str] = {}
        anomalies = [
            a
            for rel_e, exp_s in locked_items
            if (
                a := _check_single_oracle_entry(
                    ws_root,
                    lock_target,
                    rel_e,
                    exp_s,
                    lock_data.get("files"),
                    lock_data.get("locked_files"),
                    cur_effective_map,
                )
            )
            is not None
        ]
        if (
            comb_anom := _check_combined_lock_sha(
                lock_data, lock_data.get("files"), cur_effective_map, bool(anomalies)
            )
        ) is not None:
            anomalies.append(comb_anom)
        if not anomalies:
            anomalies.extend(
                _check_untracked_oracle_files(lock_file, lock_data, ws_root, lock_target)
            )
        if is_full_hub:
            anomalies.extend(_check_mandatory_extra_hub_locks(ws_root))
        return anomalies
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return [
            _oracle_anom(
                "VALID_JSON",
                f"ERROR: {exc}",
                f"Errore lettura o validazione oracle_lock.json: {exc}",
            )
        ]


__all__ = [
    "_MANDATORY_SUB_LOCK_TARGETS",
    "_check_combined_lock_sha",
    "_check_mandatory_extra_hub_locks",
    "_check_single_oracle_entry",
    "_check_untracked_oracle_files",
    "_collect_lock_items",
    "_collect_missing_lock_anomalies",
    "_is_full_hub_for_locks",
    "_is_hex_sha256",
    "_oracle_anom",
    "_read_lock_target_field",
    "_resolve_lock_target_for_ws",
    "_resolve_locked_target_file",
    "_verify_oracle_lock_coherence",
]
