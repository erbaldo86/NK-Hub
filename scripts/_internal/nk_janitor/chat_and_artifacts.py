# [ROLE]: NK Janitor LS chat archival, Cabina scan roots, stale artifacts, and external report.
"""Chat archival via LS UpdateConversation, Cabina allowlist/sweep roots, and artifact scans."""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.nk_common.io import atomic_write_json, is_reparse_entry
from _internal.nk_common.ls_url import build_loopback_ls_base_url
from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir
from _internal.nk_common.paths import is_nk_proget_online_path

from .quarantine_and_gc import _has_ntfs_ads, _is_protected_archive_path

DEFAULT_ALLOWLIST: Tuple[str, ...] = (
    "benchmark_empirico_v7",
    "client_live_cache.json",
    "video/masters",
)
DEFAULT_EXTERNAL_REPORT_PATHS: Tuple[Path, ...] = (
    Path(r"C:\Antigravity\data\studio_crm.db"),
    Path(r"C:\Antigravity\NK_External_Projects"),
    Path(r"C:\Antigravity\_Archivio_Progetti"),
)
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
_PBTXT_ARCHIVED_RE = re.compile(r"\barchived\s*:\s*true\b", re.IGNORECASE)
_SKIP_PARTS = frozenset(
    (".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules", ".staging", ".wal")
)
_LS_METHOD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,63}$")


@dataclass(frozen=True)
class _ChatArchivalCtx:
    """Immutable runtime context for evaluating and archiving LS conversations."""

    base_url: str
    token: str
    cur_cid: str
    root_cid: str
    now_ts: float
    cutoff_ts: float
    apply_archive: bool
    deadline: float
    ls_map: Dict[str, Dict[str, Any]]
    disk_cids: Dict[str, float]


@dataclass(frozen=True)
class _AppRootIndex:
    """Precomputed tracked/import/log reference sets for a single scanned app root."""

    tracked: Set[Path]
    allowlist: Tuple[str, ...]
    cutoff_ts: float
    imports: Set[str]
    ref_txt: str


def _load_cabina_json_data(
    repo_root: Path, override_path: Optional[Path] = None
) -> Tuple[Optional[Path], Dict[str, Any]]:
    """Carica cabina.json sibling o override in modo fail-safe."""
    default_cab = repo_root.resolve().parent / "NK_Cabina" / "cabina.json"
    cand = Path(override_path).resolve() if override_path else default_cab
    if not cand.is_file() or is_reparse_entry(cand):
        return None, {}
    try:
        data = json.loads(cand.read_text(encoding="utf-8-sig"))
        return cand, data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return cand, {}


def load_cabina_allowlist(repo_root: Path, override_path: Optional[Path] = None) -> Tuple[str, ...]:
    """Carica sweep.false_positives_allowlist da sibling NK_Cabina/cabina.json."""
    _, data = _load_cabina_json_data(repo_root, override_path)
    sweep_sec = data.get("sweep") if isinstance(data, dict) else None
    raw = (
        (sweep_sec or {}).get("false_positives_allowlist", [])
        if isinstance(sweep_sec, dict)
        else []
    )
    items = tuple(str(x).strip().lower() for x in raw if str(x).strip())
    return items if items else DEFAULT_ALLOWLIST


def _is_allowlisted(path: Path, allowlist: Tuple[str, ...]) -> bool:
    norm = path.as_posix().lower()
    return (
        is_nk_proget_online_path(path)
        or _is_protected_archive_path(path)
        or any(a.lower() in norm for a in allowlist)
    )


def _git_tracked_set(repo_dir: Path, run_git_fn: Optional[Any] = None) -> Set[Path]:
    if not (repo_dir / ".git").exists():
        return set()
    if run_git_fn is not None:
        return set(run_git_fn(repo_dir))
    try:
        cmd = ["git", "-C", str(repo_dir), "ls-files", "-z"]
        res = subprocess.run(cmd, capture_output=True, timeout=8.0, check=False)
        if res.returncode != 0:
            return set()
        raw_out = res.stdout.decode("utf-8", errors="replace")
        return {(repo_dir / rel).resolve() for rel in raw_out.split("\0") if rel}
    except (OSError, subprocess.SubprocessError):
        return set()


def _parse_ts(raw: Any) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        if raw >= 1e15:
            return float(raw) / 1e9
        return float(raw) / 1e3 if raw >= 1e12 else float(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def _validate_loopback_ls(addr: str) -> str:
    return build_loopback_ls_base_url(addr)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> Any:
        raise urllib.error.HTTPError(req.full_url, code, "Redirect blocked", headers, fp)


def _ls_post(base_url: str, token: str, method: str, body: Dict[str, Any]) -> Dict[str, Any]:
    if not _LS_METHOD_RE.fullmatch(str(method or "")):
        raise ValueError(f"Invalid LS method: {method!r}")
    safe_base = _validate_loopback_ls(base_url)
    hdrs = {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "x-antigravity-csrf-token": token,
    }
    url = f"{safe_base}/product.v1.ConversationService/{method}"
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers=hdrs, method="POST"
    )
    with urllib.request.build_opener(_NoRedirectHandler()).open(req, timeout=10.0) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def _scan_conv_dbs(conv_dir: Path, cutoff_ts: float, cids: Dict[str, float]) -> Tuple[int, int]:
    total_db, old_db = 0, 0
    if not conv_dir.is_dir() or is_reparse_entry(conv_dir):
        return total_db, old_db
    for dbp in conv_dir.glob("*.db"):
        total_db += 1
        mt = float(dbp.stat().st_mtime)
        if mt <= cutoff_ts:
            old_db += 1
        if _UUID_RE.fullmatch(dbp.stem):
            cids[dbp.stem] = min(cids.get(dbp.stem, mt), mt)
    return total_db, old_db


def _scan_brain_dirs(brain_dir: Path, cids: Dict[str, float]) -> None:
    if not brain_dir.is_dir() or is_reparse_entry(brain_dir):
        return
    for bd in brain_dir.iterdir():
        if bd.is_dir() and _UUID_RE.fullmatch(bd.name):
            mt = float(bd.stat().st_mtime)
            cids[bd.name] = min(cids.get(bd.name, mt), mt)


def _scan_disk_chat_uuids(ag_dir: Path, cutoff_ts: float) -> Tuple[Dict[str, float], int, int]:
    cids: Dict[str, float] = {}
    total_db, old_db = _scan_conv_dbs(ag_dir / "conversations", cutoff_ts, cids)
    _scan_brain_dirs(ag_dir / "brain", cids)
    return cids, total_db, old_db


def _list_ls_conversations(base_url: str, token: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    page_token = ""
    for _ in range(25):
        payload: Dict[str, Any] = {"pageSize": 100, "includeArchived": False}
        if page_token:
            payload["pageToken"] = page_token
        res = _ls_post(base_url, token, "ListConversations", payload)
        convs = res.get("conversations") or []
        if isinstance(convs, list):
            items.extend(c for c in convs if isinstance(c, dict))
        page_token = str(res.get("nextPageToken") or "")
        if not page_token:
            break
    return items


def _static_chat_skip_reason(
    cid: str,
    meta: Dict[str, Any],
    ann: Dict[str, Any],
    st: Dict[str, Any],
    cur_cid: str,
    root_cid: str,
) -> Optional[str]:
    summary = f"{st.get('summary', '')} {meta.get('title', '')}".lower()
    checks = (
        (bool(cur_cid and cid == cur_cid), "CURRENT_SESSION"),
        (bool(root_cid and cid == root_cid), "ROOT_SESSION"),
        (st.get("runState") == "RUN_STATE_RUNNING", "RUNNING"),
        (ann.get("archived") is True, "ALREADY_ARCHIVED"),
        (ann.get("pinned") is True or ann.get("starred") is True, "PINNED_OR_STARRED"),
        ("keep" in summary, "MARKED_KEEP"),
    )
    return next((reason for cond, reason in checks if cond), None)


def _chat_skip_reason(
    cid: str,
    conv: Dict[str, Any],
    cur_cid: str,
    root_cid: str,
    now_ts: float,
    cutoff_ts: float,
    disk_mt: float,
) -> Tuple[Optional[str], float]:
    meta = conv.get("metadata") if isinstance(conv.get("metadata"), dict) else {}
    ann = conv.get("annotations") if isinstance(conv.get("annotations"), dict) else {}
    st = conv.get("state") if isinstance(conv.get("state"), dict) else {}
    reason = _static_chat_skip_reason(cid, meta, ann, st, cur_cid, root_cid)
    if reason is not None:
        return reason, now_ts
    raw_ts = st.get("updateTime") or meta.get("updateTime") or meta.get("createTime")
    ts = _parse_ts(raw_ts) or disk_mt
    return ("TOO_RECENT", ts) if ts > cutoff_ts else (None, ts)


def _is_pbtxt_archived(pb: Path) -> bool:
    if not _UUID_RE.fullmatch(pb.stem) or is_reparse_entry(pb):
        return False
    try:
        if pb.stat(follow_symlinks=False).st_size > 65536:
            return False
        return bool(_PBTXT_ARCHIVED_RE.search(pb.read_text(encoding="utf-8", errors="ignore")))
    except OSError:
        return False


def _read_pbtxt_archived_cids(ag_dir: Path) -> Set[str]:
    """Legge da annotations/*.pbtxt gli UUID gia archiviati localmente."""
    ann_dir = ag_dir / "annotations"
    if not ann_dir.is_dir() or is_reparse_entry(ann_dir):
        return set()
    return {pb.stem for pb in ann_dir.glob("*.pbtxt") if _is_pbtxt_archived(pb)}


def _resolve_archived_cache_path(
    ag_dir: Optional[Path],
    eff_ag: Path,
    *,
    archived_cache_path: Optional[Path] = None,
    local_appdata_root: Optional[Path] = None,
) -> Path:
    if archived_cache_path is not None:
        return Path(archived_cache_path)
    if local_appdata_root is not None:
        return Path(local_appdata_root) / "janitor_archived_cache.json"
    if ag_dir is None:
        return resolve_local_appdata_dir() / "nk_hub" / "janitor_archived_cache.json"
    return eff_ag / ".janitor_archived_cache.json"


def _load_archived_cache(cache_path: Path) -> Set[str]:
    if not cache_path.is_file() or is_reparse_entry(cache_path):
        return set()
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8-sig"))
        raw = data.get("archived_cids", []) if isinstance(data, dict) else []
        return {str(c).strip() for c in raw if _UUID_RE.fullmatch(str(c).strip())}
    except (OSError, ValueError, TypeError):
        return set()


def _save_archived_cache(cache_path: Path, cids: Set[str]) -> None:
    if is_reparse_entry(cache_path):
        return
    payload = {
        "schema_version": 1,
        "updated_utc": datetime.now(timezone.utc).isoformat(),
        "archived_cids": sorted(cids),
    }
    atomic_write_json(cache_path, payload, ensure_parent=True, fsync_data=False)


def _index_ls_conversations(
    ls_convs: Sequence[Dict[str, Any]],
    cur_cid: str,
    pbtxt_archived: Set[str],
    cached_archived: Set[str],
) -> Tuple[Dict[str, Dict[str, Any]], str, Set[str]]:
    ls_map: Dict[str, Dict[str, Any]] = {}
    ls_archived: Set[str] = set()
    for conv in ls_convs:
        cid = str(conv.get("id") or conv.get("conversationId") or "")
        if not cid:
            continue
        ls_map[cid] = conv
        ann = conv.get("annotations")
        if isinstance(ann, dict) and ann.get("archived") is True:
            ls_archived.add(cid)
    cur_meta = (ls_map.get(cur_cid, {}).get("metadata") or {}) if cur_cid else {}
    root_cid = str(cur_meta.get("rootConversationId") or "")
    return ls_map, root_cid, pbtxt_archived | cached_archived | ls_archived


def _build_chat_candidates(
    ls_map: Dict[str, Dict[str, Any]],
    disk_cids: Dict[str, float],
    already_archived: Set[str],
    cutoff_ts: float,
    max_unlisted_probes: int,
) -> Tuple[List[str], int]:
    unlisted = [
        cid
        for cid, mt in disk_cids.items()
        if cid not in ls_map and cid not in already_archived and mt <= cutoff_ts
    ]
    probe = set(unlisted[:max_unlisted_probes] if max_unlisted_probes > 0 else unlisted)
    candidates = sorted((set(ls_map) - already_archived) | probe)
    return candidates, max(0, len(unlisted) - len(probe))


def _fetch_ls_conversation_detail(ctx: _ChatArchivalCtx, cid: str) -> Optional[Dict[str, Any]]:
    try:
        detail = _ls_post(ctx.base_url, ctx.token, "GetConversation", {"conversationId": cid})
        return (
            detail.get("conversation", detail)
            if isinstance(detail, dict)
            else ctx.ls_map.get(cid, {})
        )
    except (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError):
        return ctx.ls_map.get(cid) or None


def _process_single_chat_candidate(
    ctx: _ChatArchivalCtx, cid: str, base_res: Dict[str, Any], newly_seen_archived: Set[str]
) -> None:
    if time.perf_counter() >= ctx.deadline:
        base_res["skipped"][cid] = "TIME_BUDGET_DEFERRED"
        return
    conv = _fetch_ls_conversation_detail(ctx, cid)
    if conv is None:
        base_res["skipped"][cid] = "LS_NOT_LISTED"
        return
    disk_mt = ctx.disk_cids.get(cid, ctx.now_ts)
    reason, ts = _chat_skip_reason(
        cid, conv, ctx.cur_cid, ctx.root_cid, ctx.now_ts, ctx.cutoff_ts, disk_mt
    )
    if reason is not None:
        base_res["skipped"][cid] = reason
        if reason == "ALREADY_ARCHIVED":
            newly_seen_archived.add(cid)
        return
    age_days = round((ctx.now_ts - ts) / 86400.0, 1)
    base_res["eligible"].append({"conversation_id": cid, "age_days": age_days})
    if not ctx.apply_archive:
        return
    try:
        body = {"conversationId": cid, "annotations": {"archived": True}}
        _ls_post(ctx.base_url, ctx.token, "UpdateConversation", body)
        base_res["archived"].append(cid)
        newly_seen_archived.add(cid)
    except (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError):
        base_res["skipped"][cid] = "UPDATE_FAILED"


def run_chat_archival(
    *,
    ag_dir: Optional[Path] = None,
    max_age_days: float = 15.0,
    apply_archive: bool = False,
    max_unlisted_probes: int = 50,
    chat_budget_sec: float = 20.0,
    env: Optional[Dict[str, str]] = None,
    archived_cache_path: Optional[Path] = None,
    local_appdata_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Scansiona LS ListConversations + disk .db/.brain e archivia via UpdateConversation."""
    now_ts = time.time()
    cutoff_ts = now_ts - max(0.0, float(max_age_days)) * 86400.0
    eff_ag = Path(ag_dir) if ag_dir else (Path.home() / ".gemini" / "antigravity")
    eff_env = os.environ if env is None else env
    disk_cids, total_db, old_db = _scan_disk_chat_uuids(eff_ag, cutoff_ts)
    pbtxt_arch = _read_pbtxt_archived_cids(eff_ag)
    cache_p = _resolve_archived_cache_path(
        ag_dir,
        eff_ag,
        archived_cache_path=archived_cache_path,
        local_appdata_root=local_appdata_root,
    )
    cached_arch = _load_archived_cache(cache_p)
    base_res: Dict[str, Any] = {
        "disk_db_total": total_db,
        "disk_db_older": old_db,
        "max_age_days": max_age_days,
        "pbtxt_pre_filtered": len(pbtxt_arch),
        "cache_pre_filtered": len(cached_arch),
        "eligible": [],
        "archived": [],
        "skipped": {},
    }
    addr = (eff_env.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    token = (eff_env.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    cur_cid = (eff_env.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not addr or not token:
        return {**base_res, "chat_status": "DEGRADED_LS_UNAVAILABLE", "reason": "missing_ls_env"}
    try:
        base_url = _validate_loopback_ls(addr)
        ls_convs = _list_ls_conversations(base_url, token)
    except (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError) as exc:
        return {**base_res, "chat_status": "DEGRADED_LS_UNAVAILABLE", "reason": str(exc)[:160]}
    ls_map, root_cid, already = _index_ls_conversations(ls_convs, cur_cid, pbtxt_arch, cached_arch)
    cands, deferred = _build_chat_candidates(
        ls_map, disk_cids, already, cutoff_ts, max_unlisted_probes
    )
    if deferred > 0:
        base_res["disk_unlisted_older_deferred"] = deferred
    deadline = time.perf_counter() + max(0.5, float(chat_budget_sec))
    ctx = _ChatArchivalCtx(
        base_url,
        token,
        cur_cid,
        root_cid,
        now_ts,
        cutoff_ts,
        apply_archive,
        deadline,
        ls_map,
        disk_cids,
    )
    newly_seen: Set[str] = set()
    for cid in cands:
        _process_single_chat_candidate(ctx, cid, base_res, newly_seen)
    if apply_archive and newly_seen:
        _save_archived_cache(cache_p, cached_arch | pbtxt_arch | newly_seen)
    base_res["chat_status"] = "OK"
    return base_res


def _extract_py_import_stems(pyf: Path) -> Set[str]:
    refs: Set[str] = set()
    try:
        tree = ast.parse(pyf.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, SyntaxError):
        return refs
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            refs.update(n.name.split(".")[-1] for n in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            refs.add(node.module.split(".")[-1])
    return refs


def _collect_static_import_stems(repo_dir: Path) -> Set[str]:
    refs: Set[str] = set()
    for pyf in repo_dir.rglob("*.py"):
        if any(pt in _SKIP_PARTS for pt in pyf.parts) or is_reparse_entry(pyf):
            continue
        refs.update(_extract_py_import_stems(pyf))
    return refs


def _collect_log_refs_text(repo_dir: Path) -> str:
    parts: List[str] = []
    exts = (".py", ".json", ".yml", ".yaml", ".md")
    for p in repo_dir.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in exts:
            continue
        if any(pt in _SKIP_PARTS for pt in p.parts):
            continue
        try:
            parts.append(p.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass
    return "\n".join(parts)


def _append_unique_dir(roots: List[Path], seen: Set[Path], cand_dir: Path) -> None:
    rp = cand_dir.resolve()
    if rp.is_dir() and rp not in seen:
        seen.add(rp)
        roots.append(rp)


def _collect_cabina_json_roots(
    repo_root: Path, cabina_json: Optional[Path], roots: List[Path], seen: Set[Path]
) -> None:
    cab_path, cab_data = _load_cabina_json_data(repo_root, cabina_json)
    if cab_path is None:
        return
    cab_dir = cab_path.parent
    for key in ("repos", "non_git_refs"):
        entries = cab_data.get(key, [])
        if not isinstance(entries, list):
            continue
        for entry in entries:
            raw_p = entry.get("path", "") if isinstance(entry, dict) else ""
            if raw_p:
                _append_unique_dir(roots, seen, cab_dir / str(raw_p))


def _collect_cabina_scan_roots(
    repo_root: Path, sweep_data: Dict[str, Any], cabina_json: Optional[Path]
) -> List[Path]:
    roots: List[Path] = []
    seen: Set[Path] = set()
    for prop in sweep_data.get("l2_proposals", []):
        if isinstance(prop, dict) and prop.get("repo_path"):
            _append_unique_dir(roots, seen, Path(str(prop["repo_path"])))
    _collect_cabina_json_roots(repo_root, cabina_json, roots, seen)
    return roots


def _classify_stale_file_kind(cand: Path, idx: _AppRootIndex) -> Optional[Dict[str, Any]]:
    suf = cand.suffix.lower()
    if suf == ".py" and cand.name != "__init__.py" and cand.stem not in idx.imports:
        return {"path": str(cand), "kind": "zero_import_py", "size_bytes": cand.stat().st_size}
    if suf in (".log", ".jsonl") and cand.name not in idx.ref_txt:
        return {"path": str(cand), "kind": "unreferenced_log", "size_bytes": cand.stat().st_size}
    return None


def _classify_stale_candidate(
    cand: Path, idx: _AppRootIndex
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, str]]]:
    if any(pt in _SKIP_PARTS for pt in cand.parts):
        return None, None
    if _has_ntfs_ads(str(cand)):
        return None, {"path": str(cand), "reason": "SKIPPED_ADS"}
    if is_reparse_entry(cand):
        return None, {"path": str(cand), "reason": "SKIPPED_REPARSE"}
    ignored_file = (
        not cand.is_file()
        or cand.resolve() in idx.tracked
        or _is_allowlisted(cand, idx.allowlist)
        or float(cand.stat(follow_symlinks=False).st_mtime) > idx.cutoff_ts
    )
    if ignored_file:
        return None, None
    return _classify_stale_file_kind(cand, idx), None


def _scan_single_app_root(
    r_dir: Path,
    allowlist: Tuple[str, ...],
    cutoff_ts: float,
    run_git_fn: Optional[Any],
    cands: List[Dict[str, Any]],
    skipped: List[Dict[str, str]],
) -> None:
    idx = _AppRootIndex(
        tracked=_git_tracked_set(r_dir, run_git_fn=run_git_fn),
        allowlist=allowlist,
        cutoff_ts=cutoff_ts,
        imports=_collect_static_import_stems(r_dir),
        ref_txt=_collect_log_refs_text(r_dir),
    )
    for cand in sorted(r_dir.rglob("*")):
        found, skip_rec = _classify_stale_candidate(cand, idx)
        if found is not None:
            cands.append(found)
        elif skip_rec is not None:
            skipped.append(skip_rec)


def scan_stale_app_artifacts(
    repo_root: Path,
    *,
    sweep_data: Dict[str, Any],
    allowlist: Tuple[str, ...],
    max_age_days: float = 30.0,
    scan_dirs: Optional[Sequence[Path]] = None,
    cabina_json: Optional[Path] = None,
    run_git_fn: Optional[Any] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """Individua candidati untracked >30g (zero import o log non referenziati) fuori allowlist."""
    cutoff_ts = time.time() - max(0.0, float(max_age_days)) * 86400.0
    roots: List[Path] = (
        list(scan_dirs)
        if scan_dirs is not None
        else _collect_cabina_scan_roots(repo_root, sweep_data, cabina_json)
    )
    cands: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for r_dir in roots:
        skip_root = (
            is_reparse_entry(r_dir)
            or is_nk_proget_online_path(r_dir)
            or _is_protected_archive_path(r_dir)
            or not r_dir.is_dir()
        )
        if not skip_root:
            _scan_single_app_root(r_dir, allowlist, cutoff_ts, run_git_fn, cands, skipped)
    return cands, skipped


def _count_non_reparse_files(dir_path: Path) -> int:
    count = 0
    for root_d, dirs, files in os.walk(dir_path, followlinks=False):
        rd_p = Path(root_d)
        dirs[:] = [d for d in dirs if d not in _SKIP_PARTS and not is_reparse_entry(rd_p / d)]
        count += sum(1 for fn in files if not is_reparse_entry(rd_p / fn))
    return count


def inspect_external_assets_report_only(paths: Sequence[Path]) -> List[Dict[str, Any]]:
    """Ispeziona asset esterni (es. studio_crm.db, NK_External_Projects) in sola lettura."""
    report: List[Dict[str, Any]] = []
    for raw_p in paths:
        p = Path(raw_p)
        if is_reparse_entry(p) or not p.exists():
            continue
        if p.is_file():
            entry = {"path": str(p), "kind": "file", "size_bytes": p.stat().st_size}
            report.append({**entry, "action": "REPORT_ONLY"})
        elif p.is_dir():
            entry = {"path": str(p), "kind": "dir", "file_count": _count_non_reparse_files(p)}
            report.append({**entry, "action": "REPORT_ONLY"})
    return report


__all__ = [
    "DEFAULT_ALLOWLIST",
    "DEFAULT_EXTERNAL_REPORT_PATHS",
    "_LS_METHOD_RE",
    "_NoRedirectHandler",
    "_PBTXT_ARCHIVED_RE",
    "_SKIP_PARTS",
    "_UUID_RE",
    "_chat_skip_reason",
    "_collect_cabina_scan_roots",
    "_collect_log_refs_text",
    "_collect_static_import_stems",
    "_git_tracked_set",
    "_is_allowlisted",
    "_list_ls_conversations",
    "_load_archived_cache",
    "_load_cabina_json_data",
    "_ls_post",
    "_parse_ts",
    "_read_pbtxt_archived_cids",
    "_resolve_archived_cache_path",
    "_save_archived_cache",
    "_scan_disk_chat_uuids",
    "_validate_loopback_ls",
    "inspect_external_assets_report_only",
    "load_cabina_allowlist",
    "run_chat_archival",
    "scan_stale_app_artifacts",
]
