# [ROLE]: Pure I/O, scope, staging-drift, anchor-tail & V2 summary helpers for handoff_verify.
"""Helper puri I/O, scope, drift staging, tail anchor e riepilogo V2 per handoff_verify."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.paths import is_nk_proget_online_path, resolve_nk_proget_roots

__all__ = (
    "_DEFAULT_SKIP_DIRS",
    "_DEFAULT_SKIP_FILES",
    "_FASTSTAT_TTL_SEC",
    "_SAFE_CID_RE",
    "_V2_HINT_RE",
    "_build_allowed_repo_roots",
    "_build_v2_repo_specs",
    "_check_anchor_cid_drift",
    "_check_patch_notes_drift",
    "_extract_v2_ids",
    "_find_fallback_prompt_file",
    "_has_staging_drift",
    "_inspect_anchor_tail",
    "_is_repo_root_in_scope",
    "_is_under_external_root",
    "_process_meta_entry",
    "_read_anchor_tail_cid",
    "_read_handoff_input",
    "_read_text_safe",
    "_read_transcript_handoff",
    "_resolve_scope_candidate",
    "_sanitize_cid",
    "_spoof_res",
    "_staging_sigs",
    "_summarize_v2_res",
)

_FASTSTAT_TTL_SEC: float = 900.0
_DEFAULT_SKIP_DIRS: Tuple[str, ...] = (
    "nk_tracking/anchor",
    "nk_tracking/handoff",
    "nk_tracking/sessions",
    "handoff",
)
_DEFAULT_SKIP_FILES = frozenset(
    ("nk_tracking/active_context.md", "nk_tracking/anchor/session_anchor.jsonl")
)
_V2_HINT_RE = re.compile(
    r"\[NK-ANCHOR:(?:START|END):HANDOFF_V2:|# \[NK-HANDOFF-V2\]", re.IGNORECASE
)
_SAFE_CID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _sanitize_cid(cid: str) -> str:
    """Valida un conversation_id prevenendo path traversal e sentinel non validi."""
    clean = str(cid or "").strip()
    bad = (
        not clean
        or clean in (".", "..")
        or clean.lower() == "auto"
        or clean.startswith("default_")
        or ".." in clean
    )
    return "" if bad or not _SAFE_CID_RE.fullmatch(clean) else clean


def _process_meta_entry(
    entry: os.DirEntry[str],
    rel_dir: str,
    excl: Tuple[Any, Any, Any, Tuple[str, ...], Any],
    meta: Dict[str, List[int]],
    stack: List[Tuple[str, str]],
) -> None:
    """Elabora una singola voce file/directory escludendo path tracking."""
    ex_dirs, ex_files, skip_dirs, skip_prefixes, skip_files = excl
    name = entry.name
    sub_rel = f"{rel_dir}/{name}" if rel_dir else name
    if sub_rel.startswith(skip_prefixes):
        return
    try:
        if entry.is_dir(follow_symlinks=False):
            if name not in ex_dirs and sub_rel not in skip_dirs:
                stack.append((entry.path, sub_rel))
            return
        if (
            entry.is_file(follow_symlinks=False)
            and name not in ex_files
            and sub_rel not in skip_files
        ):
            st = entry.stat(follow_symlinks=False)
            meta[sub_rel] = [st.st_mtime_ns, st.st_size]
    except OSError:
        return


def _resolve_scope_candidate(repo_root: Any) -> Optional[Path]:
    """Risolve un percorso candidato rifiutando input non validi o NK Proget/Online."""
    try:
        cand_res = Path(repo_root).resolve()
    except (OSError, ValueError, RuntimeError):
        return None
    return None if is_nk_proget_online_path(cand_res) else cand_res


def _is_under_external_root(cand_res: Path, ext_roots: Sequence[Path]) -> bool:
    """Verifica che cand_res sia sottodirectory reale di almeno una root esterna autorizzata."""
    for ext_res in ext_roots:
        if cand_res != ext_res and cand_res.is_relative_to(ext_res):
            return True
    return False


def _is_repo_root_in_scope(repo_root: Any, allowed_roots: Sequence[Path]) -> bool:
    """Verifica che repo_root risolva a hub_root, project_root o dentro root esterne autorizzate."""
    cand_res = _resolve_scope_candidate(repo_root)
    if cand_res is None or len(allowed_roots) < 2:
        return False
    return cand_res in (allowed_roots[0], allowed_roots[1]) or _is_under_external_root(
        cand_res, allowed_roots[2:]
    )


def _read_anchor_tail_cid(cand: Path) -> Optional[Tuple[Optional[str], bool]]:
    """Legge conversation_id dall'ultimo record valido (backscan 64 KB) o segnala corruzione."""
    try:
        if (sz := cand.stat().st_size) <= 0:
            return None
        with open(cand, "rb") as fh:
            fh.seek(max(0, sz - 65536))
            raw_lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
        if not raw_lines:
            return None
        rec = json.loads(raw_lines[-1].decode("utf-8"))
        if not isinstance(rec, dict):
            return None, True
        return (str(rec.get("conversation_id") or "").strip() or None), False
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
        return None, True


def _inspect_anchor_tail(repo_root: Path, current_cid: str) -> Tuple[Optional[str], bool]:
    """Legge l'ultimo record di session_anchor.jsonl restituendo (last_cid, corrupted)."""
    cands: List[Path] = []
    if safe_cid := _sanitize_cid(current_cid):
        sess_base = (repo_root / "nk_tracking" / "sessions").resolve()
        sess_cand = (sess_base / safe_cid / "session_anchor.jsonl").resolve()
        if sess_cand.is_relative_to(sess_base):
            cands.append(sess_cand)
    cands.append(repo_root / "nk_tracking" / "anchor" / "session_anchor.jsonl")
    for cand in cands:
        if cand.is_file() and (res := _read_anchor_tail_cid(cand)) is not None:
            return res
    return None, False


def _find_fallback_prompt_file(project_root: Path, hub_root: Optional[Path]) -> Optional[Path]:
    """Individua il file next_session_prompt.md in project_root o hub_root."""
    fb_cands = [Path(project_root) / "nk_tracking" / "handoff" / "next_session_prompt.md"]
    if hub_root is not None:
        try:
            diff_root = Path(hub_root).resolve() != Path(project_root).resolve()
        except OSError:
            diff_root = Path(hub_root) != Path(project_root)
        if diff_root:
            fb_cands.append(Path(hub_root) / "nk_tracking" / "handoff" / "next_session_prompt.md")
    return next((c for c in fb_cands if c.is_file()), None)


def _staging_sigs(entries: Sequence[Any]) -> Tuple[List[Tuple[str, str]], bool]:
    sigs: List[Tuple[str, str]] = []
    has_sha = False
    for item in entries:
        if isinstance(item, dict):
            sh = str(item.get("sha256") or "")
            has_sha = has_sha or bool(sh)
            sigs.append(
                (str(item.get("rel_path") or item.get("path") or "").replace("\\", "/"), sh)
            )
        else:
            sigs.append((str(item).replace("\\", "/"), ""))
    return sorted(sigs), has_sha


def _has_staging_drift(live_entries: Sequence[Any], snap: Dict[str, Any]) -> bool:
    """Verifica discrepanze tra stato .staging/ live e snapshot atteso."""
    if (len(live_entries) > 0) != bool(snap.get("staging_dirty", False)):
        return True
    snap_sigs, snap_has_sha = _staging_sigs(snap.get("staging_entries") or [])
    live_sigs, _ = _staging_sigs(live_entries)
    if not snap_sigs and not live_sigs:
        return False
    return (live_sigs if snap_has_sha else [(p, "") for p, _ in live_sigs]) != snap_sigs


def _check_patch_notes_drift(
    repo_root: Path, snap: Dict[str, Any], pn_fn: Any, drifts: List[str]
) -> str:
    """Verifica coerenza SHA-256 di PATCH_NOTES rispetto allo snapshot."""
    live_pn_res = pn_fn(repo_root)
    raw_head = live_pn_res.get("patch_notes_head")
    live_pn_sha = str(
        (raw_head if isinstance(raw_head, dict) else live_pn_res).get("patch_notes_sha256") or ""
    )
    snap_pn = snap.get("patch_notes_head") if isinstance(snap.get("patch_notes_head"), dict) else {}
    expected_pn = str(
        snap_pn.get("patch_notes_sha256") or snap.get("patch_notes_sha256") or ""
    ).strip()
    if expected_pn and live_pn_sha != expected_pn:
        drifts.append("SHA256_MISMATCH")
    return live_pn_sha


def _check_anchor_cid_drift(
    repo_root: Path,
    snap: Dict[str, Any],
    current_cid: str,
    exempt_cids: Sequence[str],
    drifts: List[str],
) -> None:
    """Verifica integrita tail session_anchor.jsonl e assenza di scrittori concorrenti."""
    live_cid, anchor_corrupt = _inspect_anchor_tail(repo_root, current_cid)
    if anchor_corrupt:
        drifts.append("ANCHOR_CORRUPTED")
    expected_cid = str(snap.get("tracking_last_conversation_id") or "").strip()
    allowed = ({expected_cid} if expected_cid else set()) | set(exempt_cids)
    if expected_cid and live_cid and live_cid not in allowed:
        drifts.append("CONCURRENT_SESSION_WRITE")


def _build_allowed_repo_roots(hub_res: Path, proj_res: Path) -> Tuple[Path, ...]:
    """Costruisce la tupla di root consentite includendo NK Proget/Locale quando esistente."""
    roots: List[Path] = [hub_res, proj_res, (hub_res.parent / "NK_External_Projects").resolve()]
    locale_root, _ = resolve_nk_proget_roots(hub_res)
    if locale_root is not None and locale_root.exists():
        roots.append(locale_root.resolve())
    return tuple(roots)


def _read_transcript_handoff(transcript_path: Optional[Path], has_fb: bool) -> Optional[str]:
    """Legge l'ultimo input utente dal transcript se rilevante come handoff."""
    if transcript_path is None or not Path(transcript_path).is_file():
        return None
    from _internal.nk_common.transcript_guards import extract_last_user_input

    if (
        not (last_u := extract_last_user_input(transcript_path, max_bytes=262144))
        or not last_u.strip()
    ):
        return None
    last_up = last_u.upper()
    has_hint = bool(
        _V2_HINT_RE.search(last_u)
        or "PASSIVE_SESSION_STATE_HANDOFF" in last_up
        or "[NK-ANCHOR:" in last_up
    )
    return last_u if (has_hint or not has_fb) else None


def _read_text_safe(path_obj: Path) -> Optional[str]:
    try:
        return path_obj.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _read_handoff_input(
    project_root: Path,
    prompt_text: Optional[str],
    handoff_file: Optional[Path],
    transcript_path: Optional[Path],
    hub_root: Optional[Path] = None,
) -> Tuple[Optional[str], str]:
    if handoff_file is not None:
        hf = Path(handoff_file)
        if not hf.is_file():
            return None, "HANDOFF_FILE_NOT_FOUND"
        txt = _read_text_safe(hf)
        return (txt, "handoff_file") if txt is not None else (None, "HANDOFF_FILE_UNREADABLE")
    if prompt_text is not None:
        return (prompt_text, "prompt_text") if prompt_text.strip() else (None, "EMPTY_PROMPT_TEXT")
    fb_existing = _find_fallback_prompt_file(project_root, hub_root)
    if (tr_u := _read_transcript_handoff(transcript_path, fb_existing is not None)) is not None:
        return tr_u, "transcript"
    if fb_existing is not None:
        txt = _read_text_safe(fb_existing)
        return (
            (txt, "next_session_prompt") if txt is not None else (None, "HANDOFF_FILE_UNREADABLE")
        )
    return None, "EMPTY_OR_MISSING_HANDOFF"


def _spoof_res(
    t0: float,
    provenance: str,
    reason: str,
    source: str = "",
    violations: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "status": "HANDOFF_SPOOF_OR_INVALID",
        "passed": False,
        "provenance": provenance,
        "reason": reason,
        "repos": {},
        "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
    }
    return {
        **out,
        **({"source": source} if source else {}),
        **({"violations": violations} if violations else {}),
    }


def _build_v2_repo_specs(
    project_root: Path, v2_obj: Dict[str, Any], v2_pl: Dict[str, Any], discovered: Dict[str, Path]
) -> List[Tuple[str, Path, Dict[str, Any]]]:
    """Costruisce la lista (repo_id, repo_root, snapshot) dai metadati V2."""
    raw_repos = list(v2_pl.get("ecosystem_repos") or []) or [
        {
            "repo_id": project_root.name,
            "repo_root": str(project_root),
            "state_sha256": v2_obj.get("state_sha256", ""),
        }
    ]
    specs: List[Tuple[str, Path, Dict[str, Any]]] = []
    for s in raw_repos:
        if not isinstance(s, dict):
            continue
        rid = str(s.get("repo_id") or s.get("id") or project_root.name)
        raw_root = str(s.get("repo_root") or "").strip()
        specs.append((rid, Path(raw_root) if raw_root else discovered.get(rid, project_root), s))
    return specs


def _extract_v2_ids(
    v2_obj: Dict[str, Any], v2_man: Dict[str, Any], receiver_cid: Optional[str]
) -> Tuple[Tuple[str, ...], str, str, str]:
    """Estrae tuple CID esenti e identificativi sender/receiver dal payload V2."""
    sender_cid = _sanitize_cid(
        str(v2_obj.get("conversation_id") or v2_man.get("source_conversation_id") or "")
    )
    recv_clean = _sanitize_cid(str(receiver_cid or ""))
    return (
        tuple(dict.fromkeys(c for c in (sender_cid, recv_clean) if c)),
        (recv_clean or sender_cid),
        recv_clean,
        sender_cid,
    )


def _summarize_v2_res(
    t0: float, v2_mode: str, per_repo: Dict[str, Dict[str, Any]], source_kind: str
) -> Dict[str, Any]:
    """Compila il report finale aggregando drift e stato cache dei repository V2."""
    all_drifts = list(dict.fromkeys(d for r in per_repo.values() for d in r.get("drifts", [])))
    all_fast = bool(per_repo) and all(
        r.get("cache_mode") == "FAST_STAT_HIT" for r in per_repo.values()
    )
    return {
        "status": "HANDOFF_DRIFT_DETECTED" if all_drifts else "HANDOFF_VERIFY_OK",
        "passed": True,
        "handoff_format": "HANDOFF_V2",
        "provenance": "VERIFIED_V2_SHA256",
        "mode": v2_mode,
        "cache_mode": "FAST_STAT_HIT" if all_fast else "COLD_DEEP_HASH",
        "drift_reasons": all_drifts,
        "repos": per_repo,
        "source": source_kind,
        "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
    }
