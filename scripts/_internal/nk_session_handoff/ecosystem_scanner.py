# -*- coding: utf-8 -*-
"""Scanner multi-repo dell'ecosistema, ownership .staging/ fail-closed e PATCH_NOTES head."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common import resolve_facade_attr
from _internal.nk_common.epistemic_firewall_rules import redact_pii_deterministic
from _internal.nk_common.lane_registry import list_active_lanes, verify_lane_access
from _internal.nk_common.paths import is_nk_proget_locale_path, is_nk_proget_online_path, resolve_nk_proget_roots, strip_staging_rel_parts
from _internal.nk_session_handoff.constants import (
    _NK_REPO_MARKERS, _SAFE_SESSION_CONV_ID_RE, _parse_ts_ns_value, _workspace_root, resolve_session_tracking_dir,
)
from _internal.nk_session_handoff.session_state import (
    _collect_orch_tree_active_cids, _compute_workspace_state_sha256, _hash_file_cached, resolve_baseline_verification_source,
)

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")
_PARENT_MODS = ("_internal.nk_session_handoff.session_state", "scripts._internal.nk_session_handoff.session_state")
_ORIG_RESOLVE_SESSION_TRACKING_DIR = resolve_session_tracking_dir
_PATCH_SECTION_RE = re.compile(r"^##\s+`?\[")
_STAGING_IGNORED_NAMES = frozenset((".gitkeep", "__pycache__", ".pytest_cache"))
_STAGING_IGNORED_EXTS = (".pyc", ".pyo", ".tmp")
_AP14_TOK_ALT = "|".join((
    r'"step_index"\s*:', r'"status"\s*:\s*"RUNNING"', r"\battendo\s+il\s+completamento\b", r"Showing lines \d+-\d+ of \d+",
    r'"?(?:tool_calls|toolCalls|tool_results|toolResults|tool_call_id|function_call|plannerResponse|planner_response|thinkingProcess|thinking_process|reasoning_content)"?\s*:',
    r'"(?:transcript_raw_jsonl_included|failed_reasoning_included)"\s*:\s*true\b', r"\.system_generated[/\\]logs[/\\]transcript\.jsonl", r"The command exited with code -?\d+",
    r"\b(?:USER_INPUT|PLANNER_RESPONSE|SYSTEM_SDK|TOOL_RESULT|failed_reasoning|raw_transcript|transcript_jsonl|transcript_raw_jsonl|thought_signature|transient_task)\b",
    r"</?SYSTEM_MESSAGE>|<ADDITIONAL_METADATA>|</?USER_REQUEST>|<CONTEXT_SUMMARY>|<subagent_reminder>|<task_boundary>|<strict_boundaries>|<user_information>",
    r"Traceback \(most recent call last\):", r"\btask-\d+\b[^\n]{0,80}\b(?:RUNNING|WORKING|PENDING)\b",
))
_AP14_FREE_TEXT_RE = re.compile(_AP14_TOK_ALT, re.IGNORECASE)
_T12_HEAD_SMUGGLE_RE = re.compile(r"(?:(?:^|\s)!(?:diretto|raw)\b|<directive>|<env_capsule>|^\s*#{1,4}\s*(?:FASE|PHASE|MACRO[- ]?FASE|LIVELLO)\s*[1-9]\d*|\b(?:PASSIVE_SESSION_STATE_HANDOFF|SYSTEM_INSTRUCTION|INTRINSIC_GOAL|INTRINSIC_PLAN|INTRINSIC_BOOST|invoke_subagent|define_subagent|ask_question)\b)", re.IGNORECASE | re.MULTILINE)


def _clean_str(val: Any) -> str:
    return str(val or "").strip()


def _parent_attr(name: str, local_val: Any, orig_val: Any) -> Any:
    """Risolve un simbolo consentendo monkeypatch sia locale sia su session_state."""
    return local_val if local_val is not orig_val else resolve_facade_attr(_PARENT_MODS, name, local_val)


def _load_json_dict(raw_ln: str) -> Optional[Dict[str, Any]]:
    try:
        parsed = json.loads(raw_ln)
    except (ValueError, TypeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _first_rec_ts_ns(rec: Any, keys: Tuple[str, ...]) -> int:
    return next((_parse_ts_ns(v) for k in keys if (v := rec.get(k))), 0) if isinstance(rec, dict) else 0


def _is_concurrent_ts(rec_ns: int, session_start_ns: int) -> bool:
    return session_start_ns <= 0 or rec_ns <= 0 or rec_ns >= session_start_ns


def _scrub_handoff_free_text(text: str, *, include_t12: bool = False) -> str:
    """Rimuove marker AP-14/T12 da estratti testuali e diff per prevenire auto-blocco."""
    if not text:
        return ""
    cleaned = _AP14_FREE_TEXT_RE.sub("[FILTERED]", text)
    if include_t12:
        cleaned = _T12_HEAD_SMUGGLE_RE.sub("[FILTERED]", cleaned)
    return re.sub(r"\[nk-anchor:", "(nk-anchor:", cleaned, flags=re.IGNORECASE)


def _trim_excerpt_clean(text: str, max_chars: int) -> str:
    """Taglia un estratto Markdown su confine di riga/parola entro max_chars."""
    cap = max(0, int(max_chars))
    if cap == 0 or len(text) <= cap:
        return "" if cap == 0 else text
    budget = max(1, cap - 3) if cap >= 16 else cap
    cut = text[:budget]
    if (last_ws := max(cut.rfind("\n"), cut.rfind(" "))) >= budget // 2:
        cut = cut[:last_ws]
    cut = cut.rstrip(" ,;:-")
    return (cut + "...") if (cap >= 16 and cut) else text[:cap].rstrip()


def _parse_ts_ns(raw_val: Any) -> int:
    """Converte un timestamp numerico o ISO-8601 UTC in nanosecondi epoch."""
    return _parse_ts_ns_value(raw_val)


def _read_tail_lines(file_path: Path, max_bytes: int = 32768) -> List[str]:
    """Legge le righe finali di un file testuale in O(1) RAM."""
    if not file_path.is_file():
        return []
    try:
        sz = file_path.stat().st_size
        with open(file_path, "rb") as fh:
            if sz > max_bytes:
                fh.seek(sz - max_bytes)
            raw = fh.read(max_bytes) if sz > max_bytes else fh.read()
        if sz > max_bytes and (nl := raw.find(b"\n")) != -1:
            raw = raw[nl + 1 :]
        return [ln.strip() for ln in raw.decode("utf-8", errors="replace").splitlines() if ln.strip()]
    except OSError:
        return []


def _build_exempt_cid_set(cid_clean: str, exempt_cids: Optional[Sequence[str]] = None) -> Set[str]:
    """Normalizza i CID esenti filtrando vuoti, default_* e auto."""
    valid_exempt = {s for raw in (exempt_cids or ()) if isinstance(raw, str) and (s := raw.strip()) and not s.startswith("default_") and s.lower() != "auto"}
    return ({cid_clean} if (cid_clean and cid_clean.lower() != "auto") else set()) | valid_exempt


def _inspect_latest_handoff_writer(repo_root: Path, exempt_set: Set[str], session_start_ns: int) -> Tuple[Optional[str], Optional[str], str]:
    latest_p = repo_root / "nk_tracking" / "handoff" / "session_handoff_latest.json"
    if not latest_p.is_file():
        return None, None, ""
    try:
        l_data, mtime_ns = json.loads(latest_p.read_text(encoding="utf-8")), latest_p.stat().st_mtime_ns
    except (OSError, ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError):
        return None, None, ""
    if not isinstance(l_data, dict):
        return None, None, ""
    l_cid, rec_sha = _clean_str(l_data.get("conversation_id")), _clean_str(l_data.get("state_sha256"))
    if not l_cid or l_cid in exempt_set:
        return None, l_cid or None, rec_sha
    rec_ns = _first_rec_ts_ns(l_data, ("timestamp",)) or _first_rec_ts_ns(l_data.get("manifest"), ("timestamp",)) or mtime_ns
    return (l_cid if _is_concurrent_ts(rec_ns, session_start_ns) else None), l_cid, rec_sha


def _inspect_anchor_tail_writers(repo_root: Path, exempt_set: Set[str], session_start_ns: int) -> Tuple[List[str], bool, Optional[str], str]:
    anc_cids: List[str] = []
    corrupt, last_cid, rec_sha = False, None, ""
    for ln in _read_tail_lines(repo_root / "nk_tracking" / "anchor" / "session_anchor.jsonl"):
        if (rec := _load_json_dict(ln)) is None:
            corrupt = True
            continue
        a_cid = _clean_str(rec.get("conversation_id"))
        last_cid, rec_sha = a_cid or last_cid, _clean_str(rec.get("state_sha256")) or rec_sha
        if a_cid and a_cid not in exempt_set and _is_concurrent_ts(_first_rec_ts_ns(rec, ("timestamp_ns", "timestamp", "ts")), session_start_ns):
            anc_cids.append(a_cid)
    return anc_cids, corrupt, last_cid, rec_sha


def _inspect_tracking_state(repo_root: Path, cid_clean: str, session_start_ns: int, exempt_cids: Optional[Sequence[str]] = None) -> Tuple[bool, List[str], Optional[str], Optional[str], str]:
    """Ispeziona session_handoff_latest.json e coda session_anchor.jsonl per scrittori concorrenti."""
    exempt_set = _build_exempt_cid_set(cid_clean, exempt_cids)
    l_conc, l_last, l_sha = _inspect_latest_handoff_writer(repo_root, exempt_set, session_start_ns)
    anc_cids, corrupt, a_last, a_sha = _inspect_anchor_tail_writers(repo_root, exempt_set, session_start_ns)
    dedup_cids, dedup_anc = list(dict.fromkeys(([l_conc] if l_conc else []) + anc_cids)), list(dict.fromkeys(anc_cids))
    warn: Optional[str] = "CORRUPT_ANCHOR_TAIL" if corrupt else (f"CONCURRENT_ANCHOR_CID:{','.join(dedup_anc)}" if dedup_anc else None)
    return bool(dedup_cids), dedup_cids, warn, (a_last or l_last), (a_sha or l_sha)


def _scandir_safe(cur_dir: Path) -> List[os.DirEntry[str]]:
    try:
        with os.scandir(cur_dir) as it:
            return list(it)
    except OSError:
        return []


def _entry_stat_item(entry: os.DirEntry[str], staging_dir: Path) -> Optional[Tuple[str, Path, int, int]]:
    try:
        ep, st = Path(entry.path), entry.stat(follow_symlinks=False)
        return (ep.relative_to(staging_dir).as_posix(), ep, int(st.st_size), int(st.st_mtime_ns))
    except OSError:
        return None


def _collect_staging_raw_items(staging_dir: Path) -> List[Tuple[str, Path, int, int]]:
    raw_items: List[Tuple[str, Path, int, int]] = []
    stack: List[Path] = [staging_dir]
    while stack:
        for entry in _scandir_safe(stack.pop()):
            if entry.name in _STAGING_IGNORED_NAMES or entry.name.endswith(_STAGING_IGNORED_EXTS):
                continue
            if entry.is_dir(follow_symlinks=False):
                stack.append(Path(entry.path))
            elif entry.is_file(follow_symlinks=False) and (item := _entry_stat_item(entry, staging_dir)) is not None:
                raw_items.append(item)
    return raw_items


def _pick_existing_hub(candidates: Sequence[Path], eff_ws_root: Path) -> Path:
    """Seleziona il primo candidato NK_Hub esistente o usa eff_ws_root."""
    for sib in candidates:
        if (sib / "scripts").is_dir() or sib.is_dir():
            return sib.resolve()
    return eff_ws_root


def _resolve_external_project_hub(cand: Path, eff_ws_root: Path) -> Optional[Path]:
    """Risolve NK_Hub per progetti in NK_External_Projects o NK Proget/Locale."""
    if cand.parent.name == "NK_External_Projects":
        return _pick_existing_hub((cand.parent.parent / "NK_Hub",), eff_ws_root)
    if is_nk_proget_locale_path(cand) and cand.parent.name.lower() == "locale":
        base = cand.parent.parent.parent
        return _pick_existing_hub((base / "Antigravity" / "NK_Hub", base / "NK_Hub"), eff_ws_root)
    return None


def resolve_hub_and_project_roots(raw_root: Path) -> Tuple[Path, Path]:
    """Risolve (hub_root, project_root) preservando parent_ws -> NK_Hub e repo esterni."""
    eff_ws_root = Path(resolve_facade_attr(_FACADES, "_workspace_root", _workspace_root)).resolve()
    cand = Path(raw_root).resolve()
    if (ext_hub := _resolve_external_project_hub(cand, eff_ws_root)) is not None:
        return ext_hub, cand
    if not (cand / "scripts").is_dir() and (cand / "NK_Hub" / "scripts").is_dir():
        hub_root = (cand / "NK_Hub").resolve()
        return hub_root, hub_root
    return cand, cand


def _iter_ext_dirs(ext_root: Path) -> List[Path]:
    return sorted((p for p in ext_root.iterdir() if p.is_dir() and not p.name.startswith(".") and not p.is_symlink()), key=lambda p: p.name.lower()) if ext_root.is_dir() else []


def _iter_all_ecosystem_ext_dirs(hub_res: Path) -> List[Path]:
    """Raccoglie le directory esterne in NK_External_Projects e NK Proget/Locale escludendo Online."""
    roots: List[Path] = [hub_res.parent / "NK_External_Projects"]
    locale_root, _ = resolve_nk_proget_roots(hub_res)
    if locale_root is not None:
        roots.append(locale_root)
    found: List[Path] = []
    seen: Set[Path] = set()
    for ext_root in roots:
        for ext_p in _iter_ext_dirs(ext_root):
            res_p = ext_p.resolve()
            if res_p in seen or is_nk_proget_online_path(res_p):
                continue
            seen.add(res_p)
            found.append(ext_p)
    return found


def discover_ecosystem_repos_detailed(hub_root: Path, primary_root: Optional[Path] = None, ecosystem_scan: bool = True) -> Tuple[List[Path], List[str]]:
    """Scopre i repo NK dell'ecosistema restituendo anche le cartelle non-NK escluse."""
    hub_res = Path(hub_root).resolve()
    proj_res = Path(primary_root).resolve() if primary_root is not None else hub_res
    if not ecosystem_scan:
        return [proj_res], []
    repos, seen, ignored_non_nk = [hub_res], {hub_res}, []
    for ext_p in _iter_all_ecosystem_ext_dirs(hub_res):
        res_p = ext_p.resolve()
        if res_p not in (proj_res, hub_res) and not any((ext_p / m).exists() for m in _NK_REPO_MARKERS):
            ignored_non_nk.append(ext_p.name)
            continue
        if res_p not in seen:
            repos.append(res_p)
            seen.add(res_p)
    if proj_res not in seen:
        repos.append(proj_res)
    return repos, sorted(ignored_non_nk, key=lambda s: (s.lower(), s))


def discover_ecosystem_repos(hub_root: Path, project_root: Path, ecosystem_scan: bool) -> List[Path]:
    """Scopre i repository target dell'ecosistema ordinati deterministicamente."""
    return discover_ecosystem_repos_detailed(hub_root, project_root, ecosystem_scan)[0]


def _read_fastguard_ts_from_file(fg_p: Path) -> int:
    if not fg_p.is_file():
        return 0
    try:
        data = json.loads(fg_p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return 0
    if not isinstance(data, dict):
        return 0
    raw_ns = data.get("session_start_ns")
    if isinstance(raw_ns, int) and not isinstance(raw_ns, bool) and raw_ns > 0:
        return raw_ns
    for ts_key in ("created_at", "updated_at"):
        if (ts_ns := _parse_ts_ns_value(data.get(ts_key))) > 0:
            return ts_ns
    return 0


_ORIG_READ_FASTGUARD_TS_FROM_FILE = _read_fastguard_ts_from_file


def _read_fastguard_session_start_ns(root: Path, cid: str) -> int:
    """Sonda i 4 percorsi fastguard_<cid>.json e restituisce il primo timestamp positivo."""
    clean_cid = cid.strip() if isinstance(cid, str) else ""
    if not clean_cid or clean_cid.lower() == "auto" or clean_cid.startswith("default_") or not _SAFE_SESSION_CONV_ID_RE.fullmatch(clean_cid):
        return 0
    env_hooks = os.environ.get("NK_HOOKS_TEMP_DIR", "").strip()
    cands: List[Path] = ([Path(env_hooks) / f"fastguard_{clean_cid}.json", Path(env_hooks) / "nk_hooks" / f"fastguard_{clean_cid}.json"] if env_hooks else []) + [
        Path(tempfile.gettempdir()) / "nk_hooks" / f"fastguard_{clean_cid}.json"
    ]
    sess_fn = _parent_attr("resolve_session_tracking_dir", resolve_session_tracking_dir, _ORIG_RESOLVE_SESSION_TRACKING_DIR)
    if (sess_dir := sess_fn(Path(root), clean_cid)) is not None:
        cands.append(sess_dir / f"fastguard_{clean_cid}.json")
    ts_fn = _parent_attr("_read_fastguard_ts_from_file", _read_fastguard_ts_from_file, _ORIG_READ_FASTGUARD_TS_FROM_FILE)
    for fg_p in cands:
        if (ts_ns := ts_fn(fg_p)) > 0:
            return ts_ns
    return 0


def _read_transcript_start_ns(transcript_path: Path) -> int:
    try:
        with open(transcript_path, "r", encoding="utf-8", errors="replace") as tf:
            non_empty = [s for _ in range(24) if (ln := tf.readline()) and (s := ln.strip())][:12]
    except OSError:
        return 0
    for line in non_empty:
        if (rec := _load_json_dict(line)) is not None and (ts_ns := _first_rec_ts_ns(rec, ("timestamp_ns", "created_at_ns", "created_at", "timestamp", "ts"))) > 0:
            return ts_ns
    return 0


def _read_anchor_start_ns(hub_res: Path, cid: str) -> int:
    sess_dir = resolve_session_tracking_dir(hub_res, cid)
    for anc_p in ([sess_dir / "session_anchor.jsonl"] if sess_dir else []) + [hub_res / "nk_tracking" / "anchor" / "session_anchor.jsonl"]:
        for ln in _read_tail_lines(anc_p):
            if (rec := _load_json_dict(ln)) is None:
                continue
            rcid = _clean_str(rec.get("conversation_id"))
            if cid and (rcid != cid if rcid else anc_p.parent.name != cid):
                continue
            if (ts_ns := _first_rec_ts_ns(rec, ("timestamp_ns", "timestamp", "ts"))) > 0:
                return ts_ns
    return 0


def resolve_session_start_ns(hub_root: Path, conversation_id: str, transcript_path: Optional[Path] = None) -> int:
    """Risolve deterministicamente session_start_ns da fastguard, transcript o session_anchor."""
    hub_res, cid = Path(hub_root).resolve(), _clean_str(conversation_id)
    if (fg_ns := _read_fastguard_session_start_ns(hub_res, cid)) > 0:
        return fg_ns
    if transcript_path is not None and Path(transcript_path).is_file() and (tr_ns := _read_transcript_start_ns(Path(transcript_path))) > 0:
        return tr_ns
    return _read_anchor_start_ns(hub_res, cid)


def _read_file_sha256(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _lane_record_cids(rec: Mapping[str, Any]) -> Set[str]:
    cids = {str(rec.get(k) or "").strip() for k in ("owner_cid", "parent_cid", "claimed_by")}
    for lk in ("authorized_cids", "child_cids"):
        cids.update(str(v or "").strip() for v in (rec.get(lk) or ()))
    return {c for c in cids if c and not c.startswith("default_") and c.lower() != "auto"}


def _collect_verified_swarm_cids(repo_root: Optional[Path], seed_cids: Set[str]) -> Set[str]:
    """Restituisce i CID sibling verificati su lane attive o orch_tree_*.json condivisi."""
    if repo_root is None or not seed_cids:
        return set()
    repo_res = Path(repo_root).resolve()
    cohort = set(seed_cids) | _collect_orch_tree_active_cids(repo_res, filter_cids=seed_cids)
    try:
        lanes = list_active_lanes(repo_res, redact_owner=False)
    except (OSError, ValueError, TimeoutError):
        return cohort
    active_recs = [r for r in lanes.values() if isinstance(r, dict) and r.get("active") is True]
    parents = {str(r.get("parent_cid") or "").strip() for r in active_recs if _lane_record_cids(r) & cohort}
    parents.discard("")
    for rec in active_recs:
        rec_cids = _lane_record_cids(rec)
        if (rec_cids & cohort) or (str(rec.get("parent_cid") or "").strip() in parents):
            cohort.update(rec_cids)
    return cohort


def _collect_swarm_exempt_cids(repo_res: Path, cid_clean: str, exempt_cids: Optional[Sequence[str]]) -> Tuple[Set[str], Optional[Sequence[str]]]:
    """Raccoglie i CID sibling verificati e la relativa lista ordinata di esenzione."""
    base_own = {c for c in _build_exempt_cid_set(cid_clean, exempt_cids) if not c.startswith("default_")}
    own_cids = _collect_verified_swarm_cids(repo_res, base_own) if base_own else set()
    return own_cids, (sorted(own_cids) if own_cids else exempt_cids)


def classify_lane_staging_rel(
    repo_root: Union[str, Path], rel_sub: str, own_cids: Iterable[str]
) -> Optional[str]:
    """Classifica percorsi .staging/lanes/<id>/... senza degradarli per scrittori concorrenti."""
    norm = str(rel_sub or "").replace("\\", "/").lstrip("/")
    if norm.lower().startswith(".staging/"):
        norm = norm[len(".staging/") :]
    parts = [p for p in norm.split("/") if p]
    if not parts or parts[0].lower() != "lanes":
        return None
    if len(parts) < 3:
        return "EXTERNAL_CONCURRENT"
    lane_id, root_res = parts[1], Path(repo_root).resolve()
    for cid in own_cids:
        try:
            if verify_lane_access(root_res, lane_id, cid)[0]:
                return "OWN_SESSION"
        except (OSError, ValueError, PermissionError, TimeoutError):
            continue
    return "EXTERNAL_CONCURRENT"


def resolve_lane_prod_counterpart(repo_root: Union[str, Path], rel_sub: str) -> Path:
    """Risolve il file di produzione reale rimuovendo eventuale prefisso lanes/<id>/."""
    base = Path(repo_root).resolve()
    raw_parts = tuple(p for p in Path(str(rel_sub or "").replace("\\", "/").lstrip("/")).parts if p not in ("", "."))
    probe_parts = raw_parts if (raw_parts and raw_parts[0].lower() == ".staging") else (".staging", *raw_parts)
    _, clean_parts, _ = strip_staging_rel_parts(probe_parts)
    if not clean_parts or ".." in clean_parts:
        return base
    cand = (base.joinpath(*clean_parts)).resolve()
    return cand if cand.is_relative_to(base) else base


def _classify_staging_ownership(
    rel_sub: str, mtime_ns: int, cond_repo: bool, conc_detected: bool, own_cids: Set[str], session_start_ns: int, repo_root: Optional[Path] = None,
) -> str:
    eff_own = _collect_verified_swarm_cids(repo_root, own_cids)
    if repo_root is not None and (lane_own := classify_lane_staging_rel(repo_root, rel_sub, eff_own)) is not None:
        return lane_own
    if not cond_repo or conc_detected:
        return "EXTERNAL_CONCURRENT"
    is_own_sess = any(rel_sub.startswith(f"sessions/{c}/") or f"/sessions/{c}/" in f"/{rel_sub}" for c in eff_own)
    return "OWN_SESSION" if (is_own_sess or (session_start_ns > 0 and mtime_ns >= session_start_ns)) else "EXTERNAL_CONCURRENT"


def _walk_staging_with_tracking(repo_root: Path, current_cid: str, target_repo_ids: Sequence[str], session_start_ns: int, exempt_cids: Optional[Sequence[str]] = None) -> Tuple[List[Dict[str, Any]], bool, List[str], Optional[str], Optional[str], str]:
    """Esegue walk .staging/ e ispezione tracking in una singola passata."""
    repo_res, cid_clean = Path(repo_root).resolve(), _clean_str(current_cid)
    own_cids, eff_exempt = _collect_swarm_exempt_cids(repo_res, cid_clean, exempt_cids)
    conc_det, conc_cids, anc_warn, last_cid, rec_sha = _inspect_tracking_state(
        repo_res, cid_clean, session_start_ns, exempt_cids=eff_exempt,
    )
    staging_dir = repo_res / ".staging"
    if not staging_dir.is_dir() or staging_dir.is_symlink():
        return [], conc_det, conc_cids, anc_warn, last_cid, rec_sha
    cond_repo = repo_res.name in {str(r).strip() for r in target_repo_ids if str(r).strip()}
    entries: List[Dict[str, Any]] = []
    for rel_sub, ep, fsize, mtime_ns in sorted(_collect_staging_raw_items(staging_dir), key=lambda x: x[0]):
        if not (sha := _hash_file_cached(ep) or _read_file_sha256(ep)):
            continue
        own = _classify_staging_ownership(rel_sub, mtime_ns, cond_repo, conc_det, own_cids, session_start_ns, repo_root=repo_res)
        entries.append({"rel_path": f".staging/{rel_sub}", "sha256": sha, "size_bytes": fsize, "mtime_ns": mtime_ns, "ownership": own})
    return entries, conc_det, conc_cids, anc_warn, last_cid, rec_sha


def walk_staging_entries_recursive(repo_root: Path, current_cid: str, target_repo_ids: Sequence[str], session_start_ns: int, exempt_cids: Optional[Sequence[str]] = None) -> Tuple[List[Dict[str, Any]], bool, List[str], Optional[str]]:
    """Walk ricorsivo iterativo su .staging/ con attribuzione ownership fail-closed a 3 condizioni."""
    entries, conc_det, conc_cids, anc_warn, _, _ = _walk_staging_with_tracking(repo_root, current_cid, target_repo_ids, session_start_ns, exempt_cids=exempt_cids)
    return entries, conc_det, conc_cids, anc_warn


def _extract_first_patch_section(lines: List[str]) -> Tuple[str, List[str]]:
    title_raw, sec_lines, in_sec = "", [], False
    for ln in lines:
        if _PATCH_SECTION_RE.match(ln.strip()):
            if not in_sec:
                in_sec, title_raw = True, ln.strip().lstrip("#").strip()
                continue
            break
        if in_sec:
            sec_lines.append(ln)
    if not in_sec:
        sec_lines = [ln for ln in lines if ln.strip()]
    return title_raw, sec_lines


def extract_patch_notes_head(repo_root: Path, max_excerpt_chars: int = 280) -> Dict[str, Any]:
    """Estrae la prima sezione ## [ di PATCH_NOTES.md con redazione PII e scrub AP-14."""
    repo_res = Path(repo_root).resolve()
    empty = {"patch_notes_head": {"present_on_disk": False, "rel_path": None, "patch_notes_sha256": None, "first_section_title": "", "first_section_excerpt": ""}, "redactions_count": 0}
    target_p, rel_p = next(((repo_res / r, r) for r in ("nk_genome/PATCH_NOTES.md", "PATCH_NOTES.md") if (repo_res / r).is_file()), (None, None))
    if target_p is None:
        return empty
    try:
        raw_bytes = target_p.read_bytes()
        sha, lines = hashlib.sha256(raw_bytes).hexdigest(), raw_bytes.decode("utf-8", errors="replace").splitlines()
    except OSError:
        return empty
    title_raw, sec_lines = _extract_first_patch_section(lines)
    title_clean, red_t = redact_pii_deterministic(title_raw)
    exc_clean, red_e = redact_pii_deterministic("\n".join([ln.rstrip() for ln in sec_lines if ln.strip()][:6]).strip())
    return {
        "patch_notes_head": {
            "present_on_disk": True, "rel_path": rel_p, "patch_notes_sha256": sha,
            "first_section_title": _scrub_handoff_free_text(title_clean, include_t12=True),
            "first_section_excerpt": _trim_excerpt_clean(_scrub_handoff_free_text(exc_clean, include_t12=True), max_excerpt_chars),
        },
        "redactions_count": red_t + red_e,
    }


def _scan_single_repo_snapshot(repo_root: Path, hub_root: Path, conversation_id: str, target_repo_ids: Sequence[str], session_start_ns: int) -> Tuple[Dict[str, Any], int]:
    """Esegue la scansione completa dello stato di un singolo repository."""
    repo_res, cid_clean = Path(repo_root).resolve(), _clean_str(conversation_id)
    state_sha = _compute_workspace_state_sha256(repo_res)
    lock_p = repo_res / "nk_tracking" / "oracle_lock.json"
    lock_sha = _read_file_sha256(lock_p) if lock_p.is_file() else None
    staging_entries, conc_det, conc_cids, anc_warn, last_cid, rec_sha = _walk_staging_with_tracking(repo_res, cid_clean, target_repo_ids, session_start_ns)
    base_cnt, _, verified_sess, ver_src = resolve_baseline_verification_source(repo_res, cid_clean, session_start_ns=session_start_ns)
    pn_res = extract_patch_notes_head(repo_res)
    has_ext = any(ent["ownership"] == "EXTERNAL_CONCURRENT" for ent in staging_entries)
    snap = {
        "repo_id": repo_res.name, "repo_root": str(repo_res), "is_external": repo_res != Path(hub_root).resolve(),
        "state_sha256": state_sha, "oracle_lock_status": "PRESENT" if lock_sha else "ABSENT_ON_DISK",
        "oracle_lock_sha256": lock_sha, "staging_dirty": len(staging_entries) > 0, "staging_entries": staging_entries,
        "concurrent_writer_detected": conc_det, "concurrent_writer_cids": conc_cids, "anchor_tail_warning": anc_warn,
        "tracking_drift_detected": bool(conc_det or anc_warn is not None or (rec_sha and rec_sha != state_sha)),
        "tracking_last_conversation_id": last_cid, "tests_baseline_count": int(base_cnt),
        "tests_verified_in_session": bool(verified_sess), "verification_source": ver_src, "patch_notes_head": pn_res["patch_notes_head"],
        "action_policy_hint": "DO_NOT_TOUCH_OR_PROMOTE" if (conc_det or has_ext) else "SAFE",
    }
    return snap, int(pn_res["redactions_count"])


def _scan_ecosystem_snapshots_detailed(hub_root: Path, project_root: Path, ecosystem_scan: bool, conversation_id: str, target_repo_ids: Sequence[str], transcript_path: Optional[Path] = None) -> Tuple[List[Dict[str, Any]], int, List[str]]:
    """Scansiona i repository target restituendo snapshots, redazioni e dir escluse."""
    hub_res, proj_res = Path(hub_root).resolve(), Path(project_root).resolve()
    repos, ignored_non_nk = discover_ecosystem_repos_detailed(hub_res, proj_res, ecosystem_scan)
    sess_start_ns = resolve_session_start_ns(hub_res, conversation_id, transcript_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda r: _scan_single_repo_snapshot(r, hub_res, conversation_id, target_repo_ids, sess_start_ns), repos))
    return [snap for snap, _ in results], sum(cnt for _, cnt in results), ignored_non_nk


def scan_ecosystem_snapshots(hub_root: Path, project_root: Path, ecosystem_scan: bool, conversation_id: str, target_repo_ids: Sequence[str], transcript_path: Optional[Path] = None) -> Tuple[List[Dict[str, Any]], int]:
    """Scansiona in parallelo (ThreadPoolExecutor max_workers=4) tutti i repository target."""
    snaps, red_cnt, _ = _scan_ecosystem_snapshots_detailed(hub_root, project_root, ecosystem_scan, conversation_id, target_repo_ids, transcript_path)
    return snaps, red_cnt


def build_staging_diffs_for_continuation(repo_snapshots: Sequence[Dict[str, Any]], max_diff_chars: int = 4000) -> Tuple[List[Dict[str, Any]], int]:
    """Costruisce i diff di continuazione rispettando il blocco fail-closed EXTERNAL_CONCURRENT."""
    diffs: List[Dict[str, Any]] = []
    total_red = 0
    for snap in repo_snapshots:
        repo_id, repo_root = str(snap["repo_id"]), Path(str(snap["repo_root"]))
        for entry in snap.get("staging_entries", []):
            rel_p, own = str(entry["rel_path"]), str(entry["ownership"])
            if own == "EXTERNAL_CONCURRENT":
                diffs.append({"repo_id": repo_id, "rel_path": rel_p, "sha256": str(entry["sha256"]), "ownership": own, "action_policy": "DO_NOT_TOUCH_OR_PROMOTE", "diff_patch": None})
                continue
            sub_rel = rel_p[len(".staging/") :] if rel_p.startswith(".staging/") else rel_p
            stg_f = repo_root / ".staging" / sub_rel
            prod_f = resolve_lane_prod_counterpart(repo_root, sub_rel)
            patch_val = None
            try:
                prod_ln = prod_f.read_text(encoding="utf-8", errors="replace").splitlines() if prod_f.is_file() else []
                stg_ln = stg_f.read_text(encoding="utf-8", errors="replace").splitlines()
                raw_d = "\n".join(difflib.unified_diff(prod_ln, stg_ln, fromfile=f"prod/{sub_rel}", tofile=f"staging/{sub_rel}", lineterm=""))
                red_d, r_cnt = redact_pii_deterministic(raw_d[:max_diff_chars])
                total_red += r_cnt
                patch_val = _scrub_handoff_free_text(red_d)
            except OSError:
                pass
            diffs.append({"repo_id": repo_id, "rel_path": rel_p, "sha256": str(entry["sha256"]), "ownership": "OWN_SESSION", "action_policy": "INCLUDE_FOR_CONTINUATION", "diff_patch": patch_val})
    return diffs, total_red
