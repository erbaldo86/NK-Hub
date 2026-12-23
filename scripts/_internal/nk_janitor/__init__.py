# -*- coding: utf-8 -*-
"""NK Janitor: igiene ciclica 3-stadi, quarantena SHA-256, archiviazione chat LS e allowlist Cabina."""

from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from _internal.nk_common.io import atomic_write_json, is_reparse_entry
from _internal.nk_common.ls_url import build_loopback_ls_base_url
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.paths import is_nk_proget_online_path
from _internal.nk_session_bootstrap.temp_gc import gc_stale_temp_artifacts

DEFAULT_QUARANTINE_ROOT = Path(r"C:\Antigravity\.nk_quarantine")
DEFAULT_ALLOWLIST: Tuple[str, ...] = ("benchmark_empirico_v7", "client_live_cache.json", "video/masters")
DEFAULT_EXTERNAL_REPORT_PATHS: Tuple[Path, ...] = (
    Path(r"C:\Antigravity\data\studio_crm.db"),
    Path(r"C:\Antigravity\NK_External_Projects"),
    Path(r"C:\Antigravity\_Archivio_Progetti"),
)
HYGIENE_STAMP_REL = Path("nk_tracking") / "hygiene_stamp.json"
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_PBTXT_ARCHIVED_RE = re.compile(r"\barchived\s*:\s*true\b", re.IGNORECASE)
_SKIP_PARTS = frozenset((".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules", ".staging", ".wal"))
_PROTECTED_ARCHIVE_MARKERS = ("_archivio_progetti",)
_LS_METHOD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,63}$")
_D4_SAFE_ENV_NAMES = frozenset((".env.example", ".env.template", ".env.sample"))


def _has_ntfs_ads(path_str: str) -> bool:
    s = str(path_str or "").strip()
    rest = s[2:] if len(s) >= 2 and s[1] == ":" else s
    return ":" in rest


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _is_locked_oserror(exc: OSError) -> bool:
    return getattr(exc, "winerror", None) in (32, 33) or isinstance(exc, PermissionError)


def _move_with_retry(src: Path, dst: Path, *, move_fn: Any = shutil.move) -> str:
    dst.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(3):
        try:
            move_fn(str(src), str(dst))
            return "OK"
        except OSError as exc:
            if _is_locked_oserror(exc):
                if attempt < 2:
                    time.sleep(0.02)
                    continue
                return "SKIPPED_LOCKED"
            return f"SKIPPED_OSERROR:{exc.__class__.__name__}"


def _load_cabina_json_data(repo_root: Path, override_path: Optional[Path] = None) -> Tuple[Optional[Path], Dict[str, Any]]:
    """Carica cabina.json sibling o override in modo fail-safe."""
    cand = Path(override_path).resolve() if override_path else (repo_root.resolve().parent / "NK_Cabina" / "cabina.json")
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
    raw = (data.get("sweep") or {}).get("false_positives_allowlist", []) if isinstance(data, dict) else []
    items = tuple(str(x).strip().lower() for x in raw if str(x).strip())
    return items if items else DEFAULT_ALLOWLIST


def _is_protected_archive_path(path: Path) -> bool:
    norm = path.as_posix().lower()
    return any(m in norm for m in _PROTECTED_ARCHIVE_MARKERS)


def _is_allowlisted(path: Path, allowlist: Tuple[str, ...]) -> bool:
    norm = path.as_posix().lower()
    return is_nk_proget_online_path(path) or _is_protected_archive_path(path) or any(a.lower() in norm for a in allowlist)


def _git_tracked_set(repo_dir: Path, run_git_fn: Optional[Any] = None) -> Set[Path]:
    if not (repo_dir / ".git").exists():
        return set()
    if run_git_fn is not None:
        return set(run_git_fn(repo_dir))
    try:
        res = subprocess.run(["git", "-C", str(repo_dir), "ls-files", "-z"], capture_output=True, timeout=8.0, check=False)
        if res.returncode != 0:
            return set()
        return {(repo_dir / rel).resolve() for rel in res.stdout.decode("utf-8", errors="replace").split("\0") if rel}
    except (OSError, subprocess.SubprocessError):
        return set()


def _parse_ts(raw: Any) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw) / 1e9 if raw >= 1e15 else (float(raw) / 1e3 if raw >= 1e12 else float(raw))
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
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise urllib.error.HTTPError(req.full_url, code, "Redirect blocked", headers, fp)


def _ls_post(base_url: str, token: str, method: str, body: Dict[str, Any]) -> Dict[str, Any]:
    if not _LS_METHOD_RE.fullmatch(str(method or "")):
        raise ValueError(f"Invalid LS method: {method!r}")
    safe_base = _validate_loopback_ls(base_url)
    req = urllib.request.Request(
        f"{safe_base}/product.v1.ConversationService/{method}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connect-Protocol-Version": "1", "x-antigravity-csrf-token": token},
        method="POST",
    )
    with urllib.request.build_opener(_NoRedirectHandler()).open(req, timeout=10.0) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def _scan_disk_chat_uuids(ag_dir: Path, cutoff_ts: float) -> Tuple[Dict[str, float], int, int]:
    cids: Dict[str, float] = {}
    conv_dir, brain_dir = ag_dir / "conversations", ag_dir / "brain"
    total_db, old_db = 0, 0
    if conv_dir.is_dir() and not is_reparse_entry(conv_dir):
        for dbp in conv_dir.glob("*.db"):
            total_db += 1
            mt = float(dbp.stat().st_mtime)
            if mt <= cutoff_ts:
                old_db += 1
            if _UUID_RE.fullmatch(dbp.stem):
                cids[dbp.stem] = min(cids.get(dbp.stem, mt), mt)
    if brain_dir.is_dir() and not is_reparse_entry(brain_dir):
        for bd in brain_dir.iterdir():
            if bd.is_dir() and _UUID_RE.fullmatch(bd.name):
                mt = float(bd.stat().st_mtime)
                cids[bd.name] = min(cids.get(bd.name, mt), mt)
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


def _chat_skip_reason(cid: str, conv: Dict[str, Any], cur_cid: str, root_cid: str, now_ts: float, cutoff_ts: float, disk_mt: float) -> Tuple[Optional[str], float]:
    if cur_cid and cid == cur_cid:
        return "CURRENT_SESSION", now_ts
    meta = conv.get("metadata") if isinstance(conv.get("metadata"), dict) else {}
    ann = conv.get("annotations") if isinstance(conv.get("annotations"), dict) else {}
    st = conv.get("state") if isinstance(conv.get("state"), dict) else {}
    if root_cid and cid == root_cid:
        return "ROOT_SESSION", now_ts
    if st.get("runState") == "RUN_STATE_RUNNING":
        return "RUNNING", now_ts
    if ann.get("archived") is True:
        return "ALREADY_ARCHIVED", now_ts
    if ann.get("pinned") is True or ann.get("starred") is True:
        return "PINNED_OR_STARRED", now_ts
    summary = f"{st.get('summary', '')} {meta.get('title', '')}".lower()
    if "keep" in summary:
        return "MARKED_KEEP", now_ts
    ts = _parse_ts(st.get("updateTime") or meta.get("updateTime") or meta.get("createTime")) or disk_mt
    return ("TOO_RECENT", ts) if ts > cutoff_ts else (None, ts)


def _read_pbtxt_archived_cids(ag_dir: Path) -> Set[str]:
    """Legge da annotations/*.pbtxt gli UUID gia archiviati localmente."""
    out: Set[str] = set()
    ann_dir = ag_dir / "annotations"
    if not ann_dir.is_dir() or is_reparse_entry(ann_dir):
        return out
    for pb in ann_dir.glob("*.pbtxt"):
        if not _UUID_RE.fullmatch(pb.stem) or is_reparse_entry(pb):
            continue
        try:
            if pb.stat(follow_symlinks=False).st_size > 65536:
                continue
            txt = pb.read_text(encoding="utf-8", errors="ignore")
            if _PBTXT_ARCHIVED_RE.search(txt):
                out.add(pb.stem)
        except OSError:
            continue
    return out


def _resolve_archived_cache_path(
    ag_dir: Optional[Path], eff_ag: Path, *, archived_cache_path: Optional[Path] = None, local_appdata_root: Optional[Path] = None,
) -> Path:
    if archived_cache_path is not None:
        return Path(archived_cache_path)
    if local_appdata_root is not None:
        return Path(local_appdata_root) / "janitor_archived_cache.json"
    if ag_dir is None:
        la = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return la / "nk_hub" / "janitor_archived_cache.json"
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
    atomic_write_json(
        cache_path,
        {"schema_version": 1, "updated_utc": datetime.now(timezone.utc).isoformat(), "archived_cids": sorted(cids)},
        ensure_parent=True,
        fsync_data=False,
    )


def run_chat_archival(
    *, ag_dir: Optional[Path] = None, max_age_days: float = 15.0, apply_archive: bool = False,
    max_unlisted_probes: int = 50, chat_budget_sec: float = 20.0, env: Optional[Dict[str, str]] = None,
    archived_cache_path: Optional[Path] = None, local_appdata_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Scansiona LS ListConversations + disk .db/.brain e archivia via UpdateConversation (mai DeleteConversation)."""
    now_ts = time.time()
    cutoff_ts = now_ts - max(0.0, float(max_age_days)) * 86400.0
    eff_ag = Path(ag_dir) if ag_dir else (Path.home() / ".gemini" / "antigravity")
    eff_env = os.environ if env is None else env
    disk_cids, total_db, old_db = _scan_disk_chat_uuids(eff_ag, cutoff_ts)
    pbtxt_archived = _read_pbtxt_archived_cids(eff_ag)
    cache_p = _resolve_archived_cache_path(ag_dir, eff_ag, archived_cache_path=archived_cache_path, local_appdata_root=local_appdata_root)
    cached_archived = _load_archived_cache(cache_p)
    addr, token = (eff_env.get("ANTIGRAVITY_LS_ADDRESS") or "").strip(), (eff_env.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    cur_cid = (eff_env.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    base_res: Dict[str, Any] = {
        "disk_db_total": total_db, "disk_db_older": old_db, "max_age_days": max_age_days,
        "pbtxt_pre_filtered": len(pbtxt_archived), "cache_pre_filtered": len(cached_archived),
        "eligible": [], "archived": [], "skipped": {},
    }
    if not addr or not token:
        return {**base_res, "chat_status": "DEGRADED_LS_UNAVAILABLE", "reason": "missing_ls_env"}
    try:
        base_url = _validate_loopback_ls(addr)
        ls_convs = _list_ls_conversations(base_url, token)
    except (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError) as exc:
        return {**base_res, "chat_status": "DEGRADED_LS_UNAVAILABLE", "reason": str(exc)[:160]}
    ls_map = {str(c.get("id") or c.get("conversationId") or ""): c for c in ls_convs if (c.get("id") or c.get("conversationId"))}
    root_cid = str((ls_map.get(cur_cid, {}).get("metadata") or {}).get("rootConversationId") or "") if cur_cid else ""
    already_archived = pbtxt_archived | cached_archived | {
        cid for cid, conv in ls_map.items() if isinstance(conv.get("annotations"), dict) and conv["annotations"].get("archived") is True
    }
    unlisted_old = [cid for cid, mt in disk_cids.items() if cid not in ls_map and cid not in already_archived and mt <= cutoff_ts]
    probe_unlisted = set(unlisted_old[:max_unlisted_probes] if max_unlisted_probes > 0 else unlisted_old)
    candidates = sorted((set(ls_map) - already_archived) | probe_unlisted)
    if len(unlisted_old) > len(probe_unlisted):
        base_res["disk_unlisted_older_deferred"] = len(unlisted_old) - len(probe_unlisted)
    deadline = time.perf_counter() + max(0.5, float(chat_budget_sec))
    newly_seen_archived: Set[str] = set()
    for cid in candidates:
        if time.perf_counter() >= deadline:
            base_res["skipped"][cid] = "TIME_BUDGET_DEFERRED"
            continue
        try:
            detail = _ls_post(base_url, token, "GetConversation", {"conversationId": cid})
            conv = detail.get("conversation", detail) if isinstance(detail, dict) else ls_map.get(cid, {})
        except (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError):
            conv = ls_map.get(cid, {})
            if not conv:
                base_res["skipped"][cid] = "LS_NOT_LISTED"
                continue
        reason, ts = _chat_skip_reason(cid, conv, cur_cid, root_cid, now_ts, cutoff_ts, disk_cids.get(cid, now_ts))
        if reason is not None:
            base_res["skipped"][cid] = reason
            if reason == "ALREADY_ARCHIVED":
                newly_seen_archived.add(cid)
            continue
        base_res["eligible"].append({"conversation_id": cid, "age_days": round((now_ts - ts) / 86400.0, 1)})
        if apply_archive:
            try:
                _ls_post(base_url, token, "UpdateConversation", {"conversationId": cid, "annotations": {"archived": True}})
                base_res["archived"].append(cid)
                newly_seen_archived.add(cid)
            except (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError):
                base_res["skipped"][cid] = "UPDATE_FAILED"
    if apply_archive and newly_seen_archived:
        _save_archived_cache(cache_p, cached_archived | pbtxt_archived | newly_seen_archived)
    base_res["chat_status"] = "OK"
    return base_res


def _load_cabina_sweep_data(repo_root: Path, sweep_json_path: Optional[Path] = None) -> Dict[str, Any]:
    if sweep_json_path is not None:
        try:
            return json.loads(sweep_json_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, TypeError) as exc:
            return {"l1_actions": [], "l2_proposals": [], "clean": False, "error": f"sweep_json_error:{exc}"}
    cab_sweep = repo_root.resolve().parent / "NK_Cabina" / "cabina_sweep.py"
    if cab_sweep.is_file():
        try:
            res = subprocess.run([sys.executable, "-B", str(cab_sweep), "--check-only", "--json"], capture_output=True, text=True, encoding="utf-8", timeout=15.0, check=False)
            if res.returncode == 0 and res.stdout.strip():
                return json.loads(res.stdout)
            return {"l1_actions": [], "l2_proposals": [], "clean": False, "error": f"cabina_sweep_rc_{res.returncode}"}
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return {"l1_actions": [], "l2_proposals": [], "clean": False, "error": f"cabina_sweep_exc:{exc}"}
    return {"l1_actions": [], "l2_proposals": [], "clean": True, "sweep_available": False}


def _collect_static_import_stems(repo_dir: Path) -> Set[str]:
    refs: Set[str] = set()
    for pyf in repo_dir.rglob("*.py"):
        if any(pt in _SKIP_PARTS for pt in pyf.parts) or is_reparse_entry(pyf):
            continue
        try:
            tree = ast.parse(pyf.read_text(encoding="utf-8-sig", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                refs.update(n.name.split(".")[-1] for n in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                refs.add(node.module.split(".")[-1])
    return refs


def _collect_log_refs_text(repo_dir: Path) -> str:
    parts: List[str] = []
    for p in repo_dir.rglob("*"):
        if p.is_file() and p.suffix.lower() in (".py", ".json", ".yml", ".yaml", ".md") and not any(pt in _SKIP_PARTS for pt in p.parts):
            try:
                parts.append(p.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                pass
    return "\n".join(parts)


def _collect_cabina_scan_roots(repo_root: Path, sweep_data: Dict[str, Any], cabina_json: Optional[Path]) -> List[Path]:
    roots: List[Path] = []
    seen: Set[Path] = set()
    for p in sweep_data.get("l2_proposals", []):
        if isinstance(p, dict) and p.get("repo_path"):
            rp = Path(str(p["repo_path"])).resolve()
            if rp.is_dir() and rp not in seen:
                seen.add(rp)
                roots.append(rp)
    cab_path, cab_data = _load_cabina_json_data(repo_root, cabina_json)
    if cab_path is not None:
        cab_dir = cab_path.parent
        for key in ("repos", "non_git_refs"):
            for entry in cab_data.get(key, []) if isinstance(cab_data.get(key), list) else []:
                raw_p = entry.get("path", "") if isinstance(entry, dict) else ""
                if raw_p:
                    rp = (cab_dir / str(raw_p)).resolve()
                    if rp.is_dir() and rp not in seen:
                        seen.add(rp)
                        roots.append(rp)
    return roots


def scan_stale_app_artifacts(
    repo_root: Path, *, sweep_data: Dict[str, Any], allowlist: Tuple[str, ...], max_age_days: float = 30.0,
    scan_dirs: Optional[Sequence[Path]] = None, cabina_json: Optional[Path] = None,
    run_git_fn: Optional[Any] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """Individua candidati untracked >30g (zero import o log non referenziati) fuori allowlist/Online/."""
    cutoff_ts = time.time() - max(0.0, float(max_age_days)) * 86400.0
    roots: List[Path] = list(scan_dirs) if scan_dirs is not None else _collect_cabina_scan_roots(repo_root, sweep_data, cabina_json)
    cands: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for r_dir in roots:
        if is_reparse_entry(r_dir) or is_nk_proget_online_path(r_dir) or _is_protected_archive_path(r_dir) or not r_dir.is_dir():
            continue
        tracked, imports, ref_txt = _git_tracked_set(r_dir, run_git_fn=run_git_fn), _collect_static_import_stems(r_dir), _collect_log_refs_text(r_dir)
        for cand in sorted(r_dir.rglob("*")):
            if any(pt in _SKIP_PARTS for pt in cand.parts):
                continue
            if _has_ntfs_ads(str(cand)):
                skipped.append({"path": str(cand), "reason": "SKIPPED_ADS"})
                continue
            if is_reparse_entry(cand):
                skipped.append({"path": str(cand), "reason": "SKIPPED_REPARSE"})
                continue
            if not cand.is_file() or cand.resolve() in tracked or _is_allowlisted(cand, allowlist):
                continue
            if float(cand.stat(follow_symlinks=False).st_mtime) > cutoff_ts:
                continue
            suf = cand.suffix.lower()
            if suf == ".py" and cand.name != "__init__.py" and cand.stem not in imports:
                cands.append({"path": str(cand), "kind": "zero_import_py", "size_bytes": cand.stat().st_size})
            elif suf in (".log", ".jsonl") and cand.name not in ref_txt:
                cands.append({"path": str(cand), "kind": "unreferenced_log", "size_bytes": cand.stat().st_size})
    return cands, skipped


def inspect_external_assets_report_only(paths: Sequence[Path]) -> List[Dict[str, Any]]:
    """Ispeziona asset esterni (es. studio_crm.db, NK_External_Projects) in sola lettura."""
    report: List[Dict[str, Any]] = []
    for raw_p in paths:
        p = Path(raw_p)
        if is_reparse_entry(p) or not p.exists():
            continue
        if p.is_file():
            report.append({"path": str(p), "kind": "file", "size_bytes": p.stat().st_size, "action": "REPORT_ONLY"})
        elif p.is_dir():
            count = 0
            for root_d, dirs, files in os.walk(p, followlinks=False):
                rd_p = Path(root_d)
                dirs[:] = [d for d in dirs if d not in _SKIP_PARTS and not is_reparse_entry(rd_p / d)]
                for fn in files:
                    if not is_reparse_entry(rd_p / fn):
                        count += 1
            report.append({"path": str(p), "kind": "dir", "file_count": count, "action": "REPORT_ONLY"})
    return report


def is_hygiene_due(repo_root: Path, *, min_interval_hours: float = 72.0) -> Dict[str, Any]:
    """Verifica se nk_tracking/hygiene_stamp.json manca o ha superato >=72h."""
    stamp_p = Path(repo_root).resolve() / HYGIENE_STAMP_REL
    if not stamp_p.is_file():
        return {"due": True, "reason": "missing_stamp", "stamp_path": str(stamp_p)}
    try:
        data = json.loads(stamp_p.read_text(encoding="utf-8-sig"))
        age_h = (time.time() - float(data.get("ts", 0.0))) / 3600.0
    except (OSError, ValueError, TypeError):
        return {"due": True, "reason": "invalid_stamp", "stamp_path": str(stamp_p)}
    return {"due": age_h >= float(min_interval_hours), "age_hours": round(age_h, 2), "min_interval_hours": min_interval_hours, "stamp_path": str(stamp_p)}


def _has_ancestor_reparse(path: Path) -> bool:
    cur = path
    while True:
        if is_reparse_entry(cur):
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def _subtree_latest_mtime(dir_path: Path) -> float:
    latest = float(dir_path.stat(follow_symlinks=False).st_mtime)
    for root_d, _dirs, files in os.walk(dir_path, followlinks=False):
        for fn in files:
            try:
                mt = float(os.lstat(os.path.join(root_d, fn)).st_mtime)
                if mt > latest:
                    latest = mt
            except OSError:
                return float("inf")
    return latest


def _has_running_queue_file(q_dir: Path) -> bool:
    aq = q_dir / "active_queue.json"
    if not aq.is_file() or is_reparse_entry(aq):
        return False
    try:
        doc = json.loads(aq.read_text(encoding="utf-8-sig"))
        return str((doc or {}).get("status") or "").strip().upper() == "RUNNING"
    except (OSError, ValueError, TypeError):
        return True


def _prune_expired_grants(
    grants_dir: Path, prot_hashes: Set[str], now_ts: float, cutoff_orphan: float, dry_run: bool, out: Dict[str, Any],
) -> None:
    if not grants_dir.is_dir() or is_reparse_entry(grants_dir):
        return
    exp_cutoff = now_ts - 86400.0
    for sub in sorted(grants_dir.iterdir()):
        if not sub.is_dir() or is_reparse_entry(sub) or sub.suffix.lower() == ".key":
            continue
        try:
            if sub.name not in prot_hashes and _subtree_latest_mtime(sub) <= cutoff_orphan:
                if not dry_run:
                    shutil.rmtree(sub)
                out["orphan_state_dirs_removed"].append(f"grants/{sub.name}")
                continue
            for jf in sorted(sub.glob("*.json")):
                if is_reparse_entry(jf):
                    continue
                doc = json.loads(jf.read_text(encoding="utf-8-sig"))
                exp = doc.get("expires_at") if isinstance(doc, dict) else None
                if isinstance(exp, (int, float)) and not isinstance(exp, bool) and math.isfinite(float(exp)) and float(exp) < exp_cutoff:
                    if not dry_run:
                        jf.unlink()
                    out["expired_grants_removed"].append(f"grants/{sub.name}/{jf.name}")
        except (OSError, ValueError, TypeError):
            out["skipped_locked"].append(str(sub))


def _prune_orphan_state_dirs(
    base: Path, prot_hashes: Set[str], cutoff_orphan: float, dry_run: bool, out: Dict[str, Any],
) -> None:
    for sub_name in ("ledgers", "commit_train", "queues"):
        sub_root = base / sub_name
        if not sub_root.is_dir() or is_reparse_entry(sub_root):
            continue
        for entry in sorted(sub_root.iterdir()):
            if not entry.is_dir() or is_reparse_entry(entry) or entry.name in prot_hashes:
                continue
            try:
                if sub_name == "queues" and _has_running_queue_file(entry):
                    continue
                if _subtree_latest_mtime(entry) > cutoff_orphan:
                    continue
                if not dry_run:
                    shutil.rmtree(entry)
                out["orphan_state_dirs_removed"].append(f"{sub_name}/{entry.name}")
            except OSError:
                out["skipped_locked"].append(str(entry))


def gc_localappdata_nk_hub(
    *, local_appdata_root: Optional[Path] = None, max_age_hours: float = 24.0, dry_run: bool = True,
    protected_repo_hashes: Optional[Set[str]] = None, orphan_state_max_age_days: float = 7.0,
) -> Dict[str, Any]:
    """Pulisce m1_test_*, cache/rollback, grant scaduti >24h e dir orfane >7g in %LOCALAPPDATA%\\nk_hub."""
    base = Path(local_appdata_root) if local_appdata_root else (
        Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "nk_hub"
    )
    out: Dict[str, Any] = {
        "root": str(base), "dry_run": dry_run, "m1_test_removed": [], "cache_files_removed": [],
        "expired_grants_removed": [], "orphan_state_dirs_removed": [], "skipped_locked": [],
    }
    if not base.is_dir() or is_reparse_entry(base):
        return out
    now_ts = time.time()
    age_h = max(1.0, float(max_age_hours))
    cutoff_m1 = now_ts - age_h * 3600.0
    cutoff_cache = now_ts - age_h * 3600.0
    cutoff_orphan = now_ts - max(1.0, float(orphan_state_max_age_days)) * 86400.0
    prot = set(protected_repo_hashes or ())
    for entry in sorted(base.iterdir()):
        if not entry.is_dir() or is_reparse_entry(entry) or not entry.name.startswith("m1_test_"):
            continue
        try:
            if float(entry.stat(follow_symlinks=False).st_mtime) > cutoff_m1:
                continue
            if not dry_run:
                shutil.rmtree(entry)
            out["m1_test_removed"].append(entry.name)
        except OSError:
            out["skipped_locked"].append(str(entry))
    for sub_name in ("evidence_cache", "rollback_snapshots"):
        sub_dir = base / sub_name
        if not sub_dir.is_dir() or is_reparse_entry(sub_dir):
            continue
        for item in sorted(sub_dir.iterdir()):
            if is_reparse_entry(item) or item.suffix.lower() == ".key":
                continue
            try:
                if float(item.stat(follow_symlinks=False).st_mtime) > cutoff_cache:
                    continue
                if not dry_run:
                    shutil.rmtree(item) if item.is_dir() else item.unlink()
                out["cache_files_removed"].append(f"{sub_name}/{item.name}")
            except OSError:
                out["skipped_locked"].append(str(item))
    _prune_expired_grants(base / "grants", prot, now_ts, cutoff_orphan, dry_run, out)
    _prune_orphan_state_dirs(base, prot, cutoff_orphan, dry_run, out)
    return out


def _apply_quarantine(
    candidates: List[Dict[str, Any]], q_root: Path, *, retention_days: float = 14.0,
) -> Tuple[str, Optional[Path], List[Dict[str, Any]], List[Dict[str, str]]]:
    qid = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    q_dir = q_root / qid
    moved: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for idx, item in enumerate(candidates):
        src = Path(item["path"])
        if is_reparse_entry(src) or not src.is_file():
            skipped.append({"path": str(src), "reason": "SKIPPED_MISSING_OR_REPARSE"})
            continue
        try:
            sha = _sha256_file(src)
        except OSError as exc:
            skipped.append({"path": str(src), "reason": "SKIPPED_LOCKED" if _is_locked_oserror(exc) else f"SKIPPED_OSERROR:{exc.__class__.__name__}"})
            continue
        dst = q_dir / "payload" / f"{idx:04d}_{src.name}"
        status = _move_with_retry(src, dst)
        if status != "OK":
            skipped.append({"path": str(src), "reason": status})
            continue
        moved.append({"src": str(src.resolve()), "dst": str(dst.resolve()), "sha256": sha, "size_bytes": item["size_bytes"], "kind": item["kind"]})
    manifest_p: Optional[Path] = None
    if moved:
        manifest_p = q_dir / "restore_manifest.json"
        ok_m, err_m = atomic_write_json(
            manifest_p,
            {"id": qid, "created_utc": datetime.now(timezone.utc).isoformat(), "created_ts": time.time(), "retention_days": float(retention_days), "items": moved},
            ensure_parent=True,
            fsync_data=False,
        )
        if not ok_m:
            raise OSError(err_m or f"Impossibile scrivere restore_manifest.json su {manifest_p}")
    return qid, manifest_p, moved, skipped


def _is_forbidden_restore_target(src: Path) -> bool:
    norm, name = src.as_posix().lower(), src.name.lower().split(":", 1)[0].rstrip(". ")
    parts = {p.lower().rstrip(". ") for p in src.parts}
    if is_nk_proget_online_path(src) or _is_protected_archive_path(src):
        return True
    if any(m in norm for m in ("appdata/local/nk_hub", "appdata/local/nk_holdout", "oracle_holdout", "/.agents/", "oracle_lock", "governance_lock", "quality_baseline")):
        return True
    if name in ("decisions.md", "id_rsa", "id_ed25519", "credentials.json") or name.endswith((".key", ".pem")):
        return True
    return bool(parts & {".ssh", ".aws", ".gnupg", ".agents", "nk_secret"}) or name == ".env" or (name.startswith(".env.") and name not in _D4_SAFE_ENV_NAMES)


def restore_quarantine(quarantine_id: str, quarantine_root: Path = DEFAULT_QUARANTINE_ROOT) -> Dict[str, Any]:
    """Ripristina bit-a-bit un batch di quarantena validando confinement, reparse e SHA-256."""
    if not quarantine_id or "/" in quarantine_id or "\\" in quarantine_id or ".." in quarantine_id or _has_ntfs_ads(quarantine_id):
        raise ValueError(f"Invalid quarantine_id: {quarantine_id!r}")
    q_root = Path(quarantine_root).resolve()
    q_dir = (q_root / quarantine_id).resolve()
    if q_dir.parent != q_root:
        raise ValueError(f"Quarantine path escape rejected: {quarantine_id!r}")
    man_p = q_dir / "restore_manifest.json"
    if is_reparse_entry(q_root) or is_reparse_entry(q_dir) or is_reparse_entry(man_p) or not man_p.is_file():
        return {"status": "ERROR", "passed": False, "error": f"Manifest missing: {man_p}"}
    data = json.loads(man_p.read_text(encoding="utf-8-sig"))
    items = data.get("items") or []
    payload_root = (q_dir / "payload").resolve()
    verified_pairs: List[Tuple[Path, Path]] = []
    for it in items:
        raw_src, raw_dst = str(it.get("src") or ""), str(it.get("dst") or "")
        if _has_ntfs_ads(raw_src) or _has_ntfs_ads(raw_dst):
            return {"status": "ERROR", "passed": False, "error": "NTFS ADS path rejected"}
        dst = Path(raw_dst).resolve()
        src = Path(raw_src).resolve()
        if _is_forbidden_restore_target(src) or _has_ancestor_reparse(src) or _has_ancestor_reparse(dst):
            return {"status": "ERROR", "passed": False, "error": f"Forbidden or reparse restore path: {src}"}
        if payload_root not in dst.parents or not dst.is_file():
            return {"status": "ERROR", "passed": False, "error": f"Invalid quarantine item path: {dst}"}
        try:
            if _sha256_file(dst) != str(it.get("sha256", "")).lower():
                return {"status": "ERROR", "passed": False, "error": f"SHA-256 verification failed: {dst}"}
        except OSError as exc:
            return {"status": "ERROR", "passed": False, "error": f"Read error during restore: {exc}"}
        verified_pairs.append((src, dst))
    restored: List[str] = []
    for src, dst in verified_pairs:
        src.parent.mkdir(parents=True, exist_ok=True)
        st_mv = _move_with_retry(dst, src)
        if st_mv != "OK":
            return {"status": "ERROR", "passed": False, "error": f"Restore move failed ({st_mv}): {src}"}
        restored.append(str(src))
    shutil.rmtree(q_dir, ignore_errors=True)
    return {"status": "RESTORED", "passed": True, "quarantine_id": quarantine_id, "restored_count": len(restored), "restored_files": restored}


def purge_quarantine(
    quarantine_root: Path = DEFAULT_QUARANTINE_ROOT, *, confirm: bool = False, retention_days: float = 14.0, env: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, Any], int]:
    """Elimina batch in quarantena > retention_days solo con --confirm e mai in NIGHT_MODE."""
    eff_env = os.environ if env is None else env
    if (
        str(eff_env.get("NK_NIGHT_MODE") or "").strip().lower() in ("1", "true", "yes")
        or str(eff_env.get("NK_NIGHT_WORKER_ROLE") or "").strip().lower() == "night_worker"
        or str(eff_env.get("NK_NIGHT_MAX_CHILD_SPAWNS") or "").strip() == "0"
    ):
        return {"status": "DENIED", "passed": False, "reason_code": "NIGHT_PURGE_DENIED"}, 2
    if not confirm:
        return {"status": "DENIED", "passed": False, "reason_code": "PURGE_CONFIRM_REQUIRED"}, 2
    q_root = Path(quarantine_root).resolve()
    if not q_root.is_dir() or is_reparse_entry(q_root):
        return {"status": "PURGED", "passed": True, "purged_ids": [], "retained_ids": []}, 0
    cutoff = time.time() - max(0.0, float(retention_days)) * 86400.0
    purged, retained = [], []
    for entry in sorted(q_root.iterdir()):
        if not entry.is_dir() or is_reparse_entry(entry):
            continue
        man_p = entry / "restore_manifest.json"
        created_ts = float(entry.stat().st_mtime)
        if man_p.is_file():
            try:
                created_ts = float(json.loads(man_p.read_text(encoding="utf-8-sig")).get("created_ts", created_ts))
            except (OSError, ValueError, TypeError):
                pass
        if created_ts <= cutoff:
            shutil.rmtree(entry, ignore_errors=True)
            purged.append(entry.name)
        else:
            retained.append(entry.name)
    return {"status": "PURGED", "passed": True, "purged_ids": purged, "retained_ids": retained}, 0


def run_janitor_cycle(
    repo_root: Path, *, mode: str = "dry_run", quarantine_root: Optional[Path] = None,
    antigravity_dir: Optional[Path] = None, cabina_json: Optional[Path] = None,
    cabina_sweep_json: Optional[Path] = None, app_scan_dirs: Optional[Sequence[Path]] = None,
    external_paths: Optional[Sequence[Path]] = None, chat_max_age_days: float = 15.0,
    app_max_age_days: float = 30.0, retention_days: float = 14.0,
    max_unlisted_probes: int = 50, chat_budget_sec: float = 20.0,
    write_stamp: bool = False, temp_root: Optional[Path] = None,
    local_appdata_root: Optional[Path] = None, archived_cache_path: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Esegue il ciclo completo di igiene NK Janitor (--dry-run o --quarantine)."""
    root = Path(repo_root).resolve()
    eff_env = os.environ if env is None else env
    q_root = Path(quarantine_root or eff_env.get("NK_QUARANTINE_ROOT", "") or DEFAULT_QUARANTINE_ROOT)
    dry_run = mode != "quarantine"
    allowlist = load_cabina_allowlist(root, cabina_json)
    temp_res = gc_stale_temp_artifacts(root, max_age_hours=24.0, time_budget_sec=2.0, temp_root=temp_root, dry_run=dry_run)
    sweep_data = _load_cabina_sweep_data(root, cabina_sweep_json)
    prot_roots = [root, *_collect_cabina_scan_roots(root, sweep_data, cabina_json)]
    prot_hashes = {repo_path_hash12(p) for p in prot_roots}
    test_isolated = local_appdata_root is None and (
        temp_root is not None or app_scan_dirs is not None or antigravity_dir is not None or cabina_sweep_json is not None
    )
    la_dry = True if test_isolated else dry_run
    localappdata_res = (
        {"dry_run": True, "skipped": "ISOLATED_TEST_MODE"}
        if test_isolated
        else gc_localappdata_nk_hub(local_appdata_root=local_appdata_root, max_age_hours=24.0, dry_run=la_dry, protected_repo_hashes=prot_hashes)
    )
    app_cands, app_skipped = scan_stale_app_artifacts(
        root, sweep_data=sweep_data, allowlist=allowlist, max_age_days=app_max_age_days, scan_dirs=app_scan_dirs, cabina_json=cabina_json,
    )
    chat_res = run_chat_archival(
        ag_dir=antigravity_dir, max_age_days=chat_max_age_days, apply_archive=(not dry_run),
        max_unlisted_probes=max_unlisted_probes, chat_budget_sec=chat_budget_sec, env=eff_env,
        archived_cache_path=archived_cache_path, local_appdata_root=local_appdata_root,
    )
    eff_ext_paths = external_paths if external_paths is not None else (() if test_isolated else DEFAULT_EXTERNAL_REPORT_PATHS)
    ext_report = inspect_external_assets_report_only(eff_ext_paths)
    out: Dict[str, Any] = {
        "status": "DRY_RUN" if dry_run else "QUARANTINED", "passed": True, "dry_run": dry_run,
        "allowlist": list(allowlist), "temp_gc": temp_res, "localappdata_gc": localappdata_res,
        "cabina_sweep_clean": bool(sweep_data.get("clean", False)),
        "quarantine_candidates": app_cands, "skipped_items": app_skipped, "chats": chat_res,
        "external_assets_report_only": ext_report, "quarantine_id": None, "manifest_path": None, "moved_count": 0,
    }
    if not dry_run:
        qid, man_p, moved, q_skip = _apply_quarantine(app_cands, q_root, retention_days=retention_days)
        out.update({"quarantine_id": qid if moved else None, "manifest_path": str(man_p) if man_p else None, "moved_count": len(moved), "moved_items": moved, "skipped_items": app_skipped + q_skip})
    if not dry_run or write_stamp:
        stamp_p = root / HYGIENE_STAMP_REL
        ok_s, err_s = atomic_write_json(stamp_p, {"ts": time.time(), "utc": datetime.now(timezone.utc).isoformat(), "mode": mode, "moved_count": out["moved_count"]}, ensure_parent=True, fsync_data=False)
        if not ok_s:
            raise OSError(err_s or f"Scrittura hygiene_stamp.json fallita su {stamp_p}")
        out["hygiene_stamp_path"] = str(stamp_p)
    return out
