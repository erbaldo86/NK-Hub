#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Live V2/T12 handoff envelope verification, Fast-Stat metadata, and tail anchors.
"""Verifica live V2/T12, I/O metadati Fast-Stat, scope e tail anchor per handoff_verify."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.io import atomic_write_text
from _internal.nk_common.paths import (  # noqa: F401
    is_nk_proget_online_path,
    resolve_nk_proget_roots,
)
from _internal.nk_session_bootstrap.handoff_verify_io import (
    _DEFAULT_SKIP_DIRS,
    _DEFAULT_SKIP_FILES,
    _FASTSTAT_TTL_SEC,
    _SAFE_CID_RE,  # noqa: F401
    _V2_HINT_RE,
    _build_allowed_repo_roots,
    _build_v2_repo_specs,
    _check_anchor_cid_drift,
    _check_patch_notes_drift,
    _extract_v2_ids,
    _find_fallback_prompt_file,  # noqa: F401
    _has_staging_drift,
    _inspect_anchor_tail,  # noqa: F401
    _is_repo_root_in_scope,
    _is_under_external_root,  # noqa: F401
    _process_meta_entry,
    _read_anchor_tail_cid,  # noqa: F401
    _read_handoff_input,
    _read_text_safe,  # noqa: F401
    _read_transcript_handoff,  # noqa: F401
    _resolve_scope_candidate,  # noqa: F401
    _sanitize_cid,  # noqa: F401
    _spoof_res,
    _staging_sigs,  # noqa: F401
    _summarize_v2_res,
)


def _resolve_overlay_hub_root(scripts_dir: Path) -> Optional[Path]:
    if scripts_dir.parent.name == ".staging":
        return scripts_dir.parent.parent
    parents = scripts_dir.parents
    if len(parents) >= 4 and parents[1].name == "lanes" and parents[2].name == ".staging":
        return parents[3]
    return None


def _ensure_handoff_staging_overlay() -> None:
    """Garantisce la precedenza di .staging/[lanes/<id>/]scripts/_internal/nk_session_handoff se
    eseguito da staging.
    """
    try:
        scripts_dir = Path(__file__).resolve().parents[2]
        if (hub_root := _resolve_overlay_hub_root(scripts_dir)) is None:
            return
        from _internal.nk_common import _prepend_pkg_overlay

        _prepend_pkg_overlay(
            "_internal.nk_session_handoff",
            str(scripts_dir / "_internal" / "nk_session_handoff"),
            str(hub_root / "scripts" / "_internal" / "nk_session_handoff"),
        )
    except (ImportError, OSError, IndexError, AttributeError):
        return


def _get_state_exclusions() -> Tuple[Any, Any, Any, Tuple[str, ...], Any]:
    """Carica i set canonici di esclusione stato da nk_session_handoff.constants."""
    _ensure_handoff_staging_overlay()
    from _internal.nk_session_handoff import constants as ho_consts

    skip_dirs = frozenset(
        str(d).rstrip("/") for d in getattr(ho_consts, "_SKIP_STATE_REL_DIRS", _DEFAULT_SKIP_DIRS)
    )
    skip_prefixes = tuple(f"{d}/" for d in skip_dirs)
    return (
        ho_consts._EXCLUDED_STATE_DIRS,
        ho_consts._EXCLUDED_STATE_FILENAMES,
        skip_dirs,
        skip_prefixes,
        frozenset(getattr(ho_consts, "_SKIP_STATE_REL_FILES", _DEFAULT_SKIP_FILES)),
    )


def _scan_tracked_metadata(repo_root: Path) -> Dict[str, List[int]]:
    """Scansiona i metadati (mtime_ns, size) di tutto l'albero repo senza leggere contenuto."""
    excl = _get_state_exclusions()
    meta: Dict[str, List[int]] = {}
    resolved = repo_root.resolve()
    if not resolved.is_dir():
        return meta
    stack: List[Tuple[str, str]] = [(str(resolved), "")]
    while stack:
        cur_dir, rel_dir = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            _process_meta_entry(entry, rel_dir, excl, meta, stack)
    return meta


def _resolve_live_state_sha256(repo_root: Path, compute_sha_fn: Any) -> Tuple[str, str]:
    """Restituisce (state_sha256, cache_mode) usando cache Fast-Stat NVMe con TTL 900s."""
    norm = os.path.realpath(str(repo_root)).lower().replace("/", "\\").rstrip("\\")
    sha16 = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    cache_path = Path(tempfile.gettempdir()) / "nk_diagnostics" / f"handoff_faststat_{sha16}.json"
    meta_map = _scan_tracked_metadata(repo_root)
    meta_digest = hashlib.sha256(
        json.dumps(meta_map, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    now = time.time()
    if cache_path.is_file():
        try:
            c = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(c, dict)
                and c.get("repo_root") == norm
                and (now - float(c.get("timestamp_epoch", 0.0))) <= _FASTSTAT_TTL_SEC
                and c.get("meta_digest") == meta_digest
                and isinstance(c.get("state_sha256"), str)
                and len(c["state_sha256"]) == 64
            ):
                return c["state_sha256"], "FAST_STAT_HIT"
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
            c = None
    live_sha = compute_sha_fn(repo_root)
    payload_json = json.dumps(
        {
            "repo_root": norm,
            "timestamp_epoch": now,
            "meta_digest": meta_digest,
            "file_count": len(meta_map),
            "state_sha256": live_sha,
        },
        separators=(",", ":"),
    )
    atomic_write_text(cache_path, payload_json, encoding="utf-8", fsync_data=False)
    return live_sha, "COLD_DEEP_HASH"


def _check_staging_and_conc_drifts(
    repo_root: Path,
    snap: Dict[str, Any],
    current_cid: str,
    target_repo_ids: Sequence[str],
    session_start_ns: int,
    walk_fn: Any,
    exempt_cids: Sequence[str],
    drifts: List[str],
) -> Tuple[bool, int, List[str]]:
    """Esegue la scansione live di .staging/ e registra drift di staging, anchor o scrittori."""
    import inspect

    try:
        walk_kw = (
            {"exempt_cids": exempt_cids}
            if "exempt_cids" in inspect.signature(walk_fn).parameters
            else {}
        )
    except (TypeError, ValueError):
        walk_kw = {}
    live_entries, conc_det, conc_cids, anc_warn = walk_fn(
        repo_root, current_cid, target_repo_ids, session_start_ns, **walk_kw
    )
    if _has_staging_drift(live_entries, snap):
        drifts.append("STAGING_DRIFT")
    if conc_det or conc_cids:
        drifts.append("CONCURRENT_SESSION_WRITE")
    if anc_warn:
        drifts.append(
            "ANCHOR_CORRUPTED" if anc_warn == "CORRUPT_ANCHOR_TAIL" else "CONCURRENT_SESSION_WRITE"
        )
    return len(live_entries) > 0, len(live_entries), list(conc_cids or [])


def _verify_single_repo(
    repo_id: str,
    repo_root: Path,
    snap: Dict[str, Any],
    current_cid: str,
    target_repo_ids: Sequence[str],
    session_start_ns: int,
    deps: Tuple[Any, Any, Any],
    exempt_cids: Sequence[str] = (),
    allowed_roots: Optional[Sequence[Path]] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Verifica contenimento scope, SHA-256, .staging/ non cachato, PATCH_NOTES e anchor."""
    if allowed_roots is not None and not _is_repo_root_in_scope(repo_root, allowed_roots):
        return repo_id, {
            "repo_id": repo_id,
            "repo_root": str(repo_root),
            "status": "DRIFT",
            "cache_mode": "OUT_OF_SCOPE",
            "drifts": ["REPO_OUT_OF_SCOPE"],
        }
    walk_fn, pn_fn, compute_sha_fn = deps
    if not repo_root.is_dir():
        return repo_id, {
            "repo_id": repo_id,
            "repo_root": str(repo_root),
            "status": "DRIFT",
            "cache_mode": "MISSING",
            "drifts": ["REPO_MISSING", "SHA256_MISMATCH"],
        }
    drifts: List[str] = []
    live_dirty, stg_cnt, conc_list = _check_staging_and_conc_drifts(
        repo_root,
        snap,
        current_cid,
        target_repo_ids,
        session_start_ns,
        walk_fn,
        exempt_cids,
        drifts,
    )
    live_state_sha, cache_mode = _resolve_live_state_sha256(repo_root, compute_sha_fn)
    expected_sha = str(snap.get("state_sha256") or "").strip()
    if expected_sha and live_state_sha != expected_sha:
        drifts.append("SHA256_MISMATCH")
    live_pn_sha = _check_patch_notes_drift(repo_root, snap, pn_fn, drifts)
    _check_anchor_cid_drift(repo_root, snap, current_cid, exempt_cids, drifts)
    u_drifts = list(dict.fromkeys(drifts))
    return repo_id, {
        "repo_id": repo_id,
        "repo_root": str(repo_root),
        "status": "DRIFT" if u_drifts else "OK",
        "cache_mode": cache_mode,
        "live_state_sha256": live_state_sha,
        "expected_state_sha256": expected_sha,
        "staging_dirty": live_dirty,
        "staging_count": stg_cnt,
        "patch_notes_sha256": live_pn_sha,
        "concurrent_writer_cids": conc_list,
        "drifts": u_drifts,
    }


def _verify_legacy_t12(
    t0: float, clean: str, source_kind: str, check_t12_fn: Any, eval_fw_fn: Any
) -> Dict[str, Any]:
    """Verifica un handoff legacy T12 rispetto a framing, SHA-256, firewall e AP rules."""
    if (
        _V2_HINT_RE.search(clean)
        or "handoff_v2_start_active" in clean.lower()
        or "active_resume" in clean.lower()
    ):
        return _spoof_res(
            t0, "INVALID_SIGNATURE", "INVALID_OR_SPOOFED_V2_ENVELOPE", source=source_kind
        )
    t12_ok, t12_reason = check_t12_fn(clean)
    low = clean.lower()
    bad_sha = ("sha-256" in low or "sha256" in low) and not re.search(r"\b[0-9a-fA-F]{64}\b", clean)
    if not t12_ok or bad_sha:
        return _spoof_res(
            t0,
            "INVALID_FRAMING",
            t12_reason if not t12_ok else "MALFORMED_SHA256",
            source=source_kind,
        )
    if fw_viols := eval_fw_fn(clean, mode="state-handoff", is_state_handoff=True)[0]:
        return _spoof_res(
            t0, "FIREWALL_REJECTED", "FIREWALL_VIOLATION", source=source_kind, violations=fw_viols
        )
    from _internal.nk_common.prompt_linter_core import evaluate_ap_rules

    ap_res = evaluate_ap_rules(clean, mode="state-handoff")
    if not ap_res.get("passed", False):
        return _spoof_res(
            t0,
            "FIREWALL_REJECTED",
            "T12_IMPERATIVE_OR_AP_VIOLATION",
            source=source_kind,
            violations=ap_res.get("violations"),
        )
    return {
        "status": "HANDOFF_VERIFY_OK",
        "passed": True,
        "handoff_format": "LEGACY_T12",
        "provenance": "PROVENANCE_UNVERIFIED",
        "mode": "PASSIVE_STANDBY",
        "source": source_kind,
        "repos": {},
        "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
    }


def _run_repo_pool(
    repo_specs: List[Tuple[str, Path, Dict[str, Any]]],
    cid_for_start: str,
    target_repo_ids: Sequence[str],
    session_start_ns: int,
    deps: Tuple[Any, Any, Any],
    exempt_cids: Tuple[str, ...],
    allowed_roots: Sequence[Path],
) -> Dict[str, Dict[str, Any]]:
    """Esegue la verifica live parallela sui repository e segnala ID duplicati."""
    from concurrent.futures import ThreadPoolExecutor

    per_repo: Dict[str, Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=min(4, max(1, len(repo_specs)))) as pool:
        for fut in [
            pool.submit(
                _verify_single_repo,
                rid,
                rroot,
                snap,
                cid_for_start,
                target_repo_ids,
                session_start_ns,
                deps,
                exempt_cids,
                allowed_roots,
            )
            for rid, rroot, snap in repo_specs
        ]:
            rid, rres = fut.result()
            if rid not in per_repo:
                per_repo[rid] = rres
                continue
            prev = per_repo[rid]
            prev["drifts"] = list(
                dict.fromkeys(
                    list(prev.get("drifts") or [])
                    + list(rres.get("drifts") or [])
                    + ["DUPLICATE_REPO_ID"]
                )
            )
            prev["status"] = "DRIFT"
            if rres.get("cache_mode") != "FAST_STAT_HIT":
                prev["cache_mode"] = rres.get("cache_mode", prev.get("cache_mode"))
    return per_repo


def _resolve_session_start(
    hub_root: Path,
    recv_clean: str,
    sender_cid: str,
    cid_for_start: str,
    transcript_path: Optional[Path],
    v2_man: Dict[str, Any],
    ss_mod: Any,
    parse_ts_fn: Any,
    res_start_fn: Any,
) -> int:
    """Ricava il timestamp nanosecondi di inizio sessione da fastguard o ancora."""
    for cid_cand in (recv_clean, sender_cid):
        if cid_cand and (ns := ss_mod._read_fastguard_session_start_ns(hub_root, cid_cand)) > 0:
            return ns
    return parse_ts_fn(v2_man.get("timestamp")) or res_start_fn(
        hub_root, cid_for_start, transcript_path
    )


def _check_v2_firewall(
    t0: float, clean: str, v2_mode: str, source_kind: str, eval_fw_fn: Any, check_tier_fn: Any
) -> Optional[Dict[str, Any]]:
    """Valida il payload V2 contro il firewall epistemico e le regole tiered passive."""
    fw_viols, fw_meta = eval_fw_fn(
        clean, mode="handoff-v2", is_state_handoff=(v2_mode == "PASSIVE_STANDBY")
    )
    if fw_viols:
        return _spoof_res(
            t0, "FIREWALL_REJECTED", "FIREWALL_VIOLATION", source=source_kind, violations=fw_viols
        )
    if fw_meta.get("v2_verified") and str(fw_meta.get("v2_mode") or "").upper() in (
        "PASSIVE_STANDBY",
        "ACTIVE_CONTINUATION",
    ):
        if tiered_viols := check_tier_fn(fw_meta):
            return _spoof_res(
                t0,
                "FIREWALL_REJECTED",
                "V2_PASSIVE_CONTENT_VIOLATION",
                source=source_kind,
                violations=tiered_viols,
            )
    return None


def _verify_v2_envelope(
    t0: float,
    clean: str,
    v2_obj: Dict[str, Any],
    hub_root: Path,
    project_root: Path,
    transcript_path: Optional[Path],
    receiver_cid: Optional[str],
    source_kind: str,
    eval_fw_fn: Any,
    check_tier_fn: Any,
) -> Dict[str, Any]:
    """Esegue verifica firewall e scansione live multi-repo per un envelope HANDOFF_V2."""
    v2_pl = v2_obj.get("payload") if isinstance(v2_obj.get("payload"), dict) else {}
    v2_mode = str(v2_pl.get("handoff_mode") or "PASSIVE_STANDBY").upper()
    if fw_err := _check_v2_firewall(t0, clean, v2_mode, source_kind, eval_fw_fn, check_tier_fn):
        return fw_err
    _ensure_handoff_staging_overlay()
    from _internal.nk_session_handoff import session_state as ss_mod
    from _internal.nk_session_handoff.ecosystem_scanner import (
        _parse_ts_ns,
        discover_ecosystem_repos,
        extract_patch_notes_head,
        resolve_session_start_ns,
        walk_staging_entries_recursive,
    )

    v2_man = v2_obj.get("manifest") if isinstance(v2_obj.get("manifest"), dict) else {}
    exempt_cids, cid_start, recv_clean, sender_cid = _extract_v2_ids(v2_obj, v2_man, receiver_cid)
    sess_ns = _resolve_session_start(
        hub_root,
        recv_clean,
        sender_cid,
        cid_start,
        transcript_path,
        v2_man,
        ss_mod,
        _parse_ts_ns,
        resolve_session_start_ns,
    )
    hub_res, proj_res = Path(hub_root).resolve(), Path(project_root).resolve()
    allowed_roots = _build_allowed_repo_roots(hub_res, proj_res)
    target_ids = [str(x) for x in (v2_pl.get("target_repo_ids") or []) if str(x).strip()]
    discovered = {p.name: p for p in discover_ecosystem_repos(hub_root, project_root, True)}
    deps = (
        walk_staging_entries_recursive,
        extract_patch_notes_head,
        ss_mod._compute_workspace_state_sha256,
    )
    per_repo = _run_repo_pool(
        _build_v2_repo_specs(project_root, v2_obj, v2_pl, discovered),
        cid_start,
        target_ids,
        sess_ns,
        deps,
        exempt_cids,
        allowed_roots,
    )
    return _summarize_v2_res(t0, v2_mode, per_repo, source_kind)


def verify_handoff_envelope_live(
    hub_root: Path,
    project_root: Path,
    prompt_text: Optional[str] = None,
    handoff_file: Optional[Path] = None,
    transcript_path: Optional[Path] = None,
    receiver_cid: Optional[str] = None,
) -> Dict[str, Any]:
    """Verifica live integrita, firewall, staging non cachato e SHA-256 dell'handoff."""
    t0 = time.perf_counter()
    from _internal.nk_common.epistemic_firewall_rules import (
        check_legacy_t12_framing,
        check_passive_v2_tiered_content,
        evaluate_epistemic_firewall_rules,
        parse_verified_handoff_v2_wire,
        strip_zero_width_chars,
    )

    raw_text, source_kind = _read_handoff_input(
        project_root, prompt_text, handoff_file, transcript_path, hub_root=hub_root
    )
    if not raw_text or not raw_text.strip():
        return _spoof_res(t0, "INVALID_OR_MISSING", source_kind)
    clean = strip_zero_width_chars(raw_text).strip()
    if (v2_obj := parse_verified_handoff_v2_wire(clean)) is None:
        return _verify_legacy_t12(
            t0, clean, source_kind, check_legacy_t12_framing, evaluate_epistemic_firewall_rules
        )
    return _verify_v2_envelope(
        t0,
        clean,
        v2_obj,
        hub_root,
        project_root,
        transcript_path,
        receiver_cid,
        source_kind,
        evaluate_epistemic_firewall_rules,
        check_passive_v2_tiered_content,
    )


__all__ = [
    "is_nk_proget_online_path",
    "resolve_nk_proget_roots",
    "verify_handoff_envelope_live",
]
