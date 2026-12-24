# -*- coding: utf-8 -*-
"""Domain-agnostic worker-fence/v1 public API & PreToolUse integration (pure stdlib -I -S)."""
from __future__ import annotations

import hmac
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_hook_gate.worker_fence_helpers import (
    FORBIDDEN_CMD_TOKENS, HOOKS_MUTEX_PREFIX, SCHEMA, WORKER_ENV_MARKERS, _FENCE_ID_RE,
    check_single_write, cmd_lane_write_violation, extract_rel_cmd_paths, has_reparse_chain, is_cmd_safe_ro, is_reparse_or_junc,
    iter_hooks_dirs, load_active_fences, load_fence_key, resolve_hooks_dir, sign_fence,
    validate_issue_req, verify_fence_file,
)

_CMD_PATH_RE = re.compile(r"(?:[A-Za-z]:[/\\][^\s\"';|&<>]+|(?<![A-Za-z0-9_.:])/[^\s\"';|&<>]+)")


def is_worker_caller_env(env: Optional[Mapping[str, str]] = None) -> bool:
    src = os.environ if env is None else env
    return any(str(src.get(k, "")).strip() not in ("", "0", "false", "False") for k in WORKER_ENV_MARKERS)


def has_active_worker_fence(hooks_dir: Optional[Path] = None) -> bool:
    """Fast scan for any wf_*.json marker in hooks dirs (fail-closed True on reparse/OSError)."""
    for hdir in iter_hooks_dirs(hooks_dir):
        if is_reparse_or_junc(hdir):
            return True
        if not hdir.is_dir():
            continue
        try:
            if any(e.name.lower().startswith("wf_") and e.name.lower().endswith(".json") for e in os.scandir(hdir)):
                return True
        except OSError:
            return True
    return False


def issue_worker_fence(
    repo_root: Path,
    req: Mapping[str, Any],
    *,
    hooks_dir: Optional[Path] = None,
    key_file: str = "",
    require_key_match: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[Dict[str, Any], int]:
    """Issue an EX-06 HMAC-signed worker-fence/v1 file (fail-closed on write error or reparse)."""
    if is_worker_caller_env(env):
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_CALLER_DENIED"}, 2
    parsed = validate_issue_req(req, repo_root=repo_root)
    if parsed is None:
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_BAD_REQUEST"}, 2
    raw_root = Path(repo_root)
    if has_reparse_chain(raw_root):
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_PATH_ESCAPE"}, 2
    lane_id, mode, conv_id, dropbox_dir, write_allow, ttl = parsed
    root = raw_root.resolve()
    try:
        eff_hooks = resolve_hooks_dir(hooks_dir)
        key = load_fence_key(root, key_file, require_explicit=require_key_match, allow_create=not key_file)
    except PermissionError:
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_REVOKE_UNAUTHORIZED"}, 2
    except Exception:
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_KEY_INVALID"}, 2
    repo_h, now = repo_path_hash12(root), time.time()
    fence_id = f"wf_{repo_h}_{secrets.token_hex(6)}"
    doc: Dict[str, Any] = {
        "schema": SCHEMA,
        "fence_id": fence_id,
        "repo_h12": repo_h,
        "lane_id": lane_id,
        "mode": mode,
        "conv_id": conv_id,
        "write_allow": write_allow,
        "dropbox_dir": dropbox_dir,
        "issued_at": now,
        "expires_at": now + ttl,
    }
    doc["hmac_sha256"] = sign_fence(key, doc)
    eff_hooks.mkdir(parents=True, exist_ok=True)
    with FailClosedNamedMutex(f"{HOOKS_MUTEX_PREFIX}{repo_h}", wait_ms=5000):
        ok_w, _err_w = atomic_write_json(eff_hooks / f"{fence_id}.json", doc, reparse_check=is_reparse_or_junc)
    if not ok_w:
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_WRITE_FAILED"}, 2
    return {"ok": True, "schema": SCHEMA, "fence_id": fence_id, "mode": mode, "expires_at": doc["expires_at"]}, 0


def _matching_fences(repo_root: Path, conv_id: str, hooks_dir: Optional[Path], key_file: str) -> Tuple[List[Tuple[Path, Dict[str, Any], str]], bool]:
    entries, bad = load_active_fences(repo_root, hooks_dir=hooks_dir, key_file=key_file)
    matched = [(fp, doc, st) for fp, doc, st in entries if st != "OK" or not doc.get("conv_id") or not conv_id or doc.get("conv_id") == conv_id]
    return matched, bad


def check_worker_fence_write(repo_root: Path, target_path: str, *, conv_id: str = "", hooks_dir: Optional[Path] = None, key_file: str = "") -> Tuple[Dict[str, Any], int]:
    """Validate a target write path against all active fences for repo_root."""
    root = Path(repo_root).resolve()
    hits, bad = _matching_fences(root, conv_id, hooks_dir, key_file)
    if bad:
        return {"ok": False, "error_code": "FENCE_HMAC_INVALID"}, 2
    if not hits:
        return {"ok": True, "decision": "ALLOW", "note": "FENCE_INACTIVE"}, 0
    last: Tuple[Dict[str, Any], int] = ({"ok": True, "decision": "ALLOW"}, 0)
    for _, doc, st in hits:
        if st != "OK":
            return {"ok": False, "error_code": st}, 2
        if (chk := check_single_write(root, doc, str(target_path or "")))[1] != 0:
            return chk
        last = chk
    return last


def check_worker_fence_cmd(repo_root: Path, cmd: str, *, conv_id: str = "", hooks_dir: Optional[Path] = None, key_file: str = "") -> Tuple[Dict[str, Any], int]:
    """Validate a shell command against all active fences for repo_root."""
    root = Path(repo_root).resolve()
    hits, bad = _matching_fences(root, conv_id, hooks_dir, key_file)
    if bad:
        return {"ok": False, "error_code": "FENCE_HMAC_INVALID"}, 2
    if not hits:
        return {"ok": True, "decision": "ALLOW", "note": "FENCE_INACTIVE"}, 0
    return _eval_cmd_against_docs(cmd, [d for _, d, s in hits if s == "OK"], next((s for _, _, s in hits if s != "OK"), "OK"), default_root=root)


def _eval_cmd_against_docs(
    cmd: str,
    docs: Sequence[Mapping[str, Any]],
    bad_st: str,
    *,
    root_by_h: Optional[Mapping[str, Path]] = None,
    default_root: Optional[Path] = None,
) -> Tuple[Dict[str, Any], int]:
    if bad_st != "OK":
        return {"ok": False, "error_code": bad_st}, 2
    cmd_low = str(cmd or "").lower()
    for doc in docs:
        if any(tok in cmd_low for tok in FORBIDDEN_CMD_TOKENS):
            return {"ok": False, "error_code": "FENCE_CMD_FORBIDDEN"}, 2
        if doc.get("mode") == "readonly" and not is_cmd_safe_ro(cmd, root=(root_by_h.get(str(doc.get("repo_h12") or ""), default_root) if root_by_h is not None else default_root)):
            return {"ok": False, "error_code": "FENCE_CMD_FORBIDDEN"}, 2
        if doc.get("mode") == "lane_write":
            eff_root = root_by_h.get(str(doc.get("repo_h12") or ""), default_root) if root_by_h is not None else default_root
            if eff_root is not None and (viol := cmd_lane_write_violation(eff_root, doc, cmd)):
                return {"ok": False, "error_code": viol}, 2
    return {"ok": True, "decision": "ALLOW"}, 0


def revoke_worker_fence(
    repo_root: Path,
    req: Mapping[str, Any],
    *,
    hooks_dir: Optional[Path] = None,
    key_file: str = "",
    require_key_match: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[Dict[str, Any], int]:
    """Revoke one fence by exact repo-scoped fence_id under mutex with sovereign key verification."""
    if is_worker_caller_env(env):
        return {"ok": False, "error_code": "FENCE_CALLER_DENIED"}, 2
    raw_root = Path(repo_root)
    if has_reparse_chain(raw_root):
        return {"ok": False, "error_code": "FENCE_PATH_ESCAPE"}, 2
    req_fid = str(req.get("fence_id") or "").strip()
    root = raw_root.resolve()
    repo_h = repo_path_hash12(root)
    if not _FENCE_ID_RE.fullmatch(req_fid) or not req_fid.startswith(f"wf_{repo_h}_"):
        return {"ok": False, "error_code": "FENCE_ID_MISMATCH"}, 2
    try:
        load_fence_key(root, key_file, require_explicit=require_key_match)
        eff_hooks = resolve_hooks_dir(hooks_dir)
    except Exception:
        return {"ok": False, "error_code": "FENCE_REVOKE_UNAUTHORIZED"}, 2
    fp = eff_hooks / f"{req_fid}.json"
    with FailClosedNamedMutex(f"{HOOKS_MUTEX_PREFIX}{repo_h}", wait_ms=5000):
        if not os.path.lexists(fp):
            return {"ok": True, "removed": False}, 0
        if is_reparse_or_junc(fp):
            return {"ok": False, "error_code": "FENCE_REVOKE_UNAUTHORIZED"}, 2
        doc, st = verify_fence_file(fp, root, key_file, require_key_match)
        if st in ("FENCE_HMAC_INVALID", "FENCE_REVOKE_UNAUTHORIZED"):
            return {"ok": False, "error_code": "FENCE_REVOKE_UNAUTHORIZED"}, 2
        if str(doc.get("repo_h12") or "") != repo_h or not hmac.compare_digest(req_fid, str(doc.get("fence_id") or "")):
            return {"ok": False, "error_code": "FENCE_ID_MISMATCH"}, 2
        fp.unlink(missing_ok=True)
    return {"ok": True, "removed": True, "fence_id": req_fid}, 0


def status_worker_fence(repo_root: Path, *, hooks_dir: Optional[Path] = None, key_file: str = "") -> Dict[str, Any]:
    entries, bad = load_active_fences(Path(repo_root).resolve(), hooks_dir=hooks_dir, key_file=key_file)
    fences = [{"fence_id": d.get("fence_id", ""), "lane_id": d.get("lane_id", ""), "mode": d.get("mode", ""), "status": st} for _, d, st in entries]
    return {"ok": not bad, "active": bool(entries), "count": len(entries), "fences": fences}


def evaluate_worker_fence_pretool(conv_id: str, targets: Sequence[str], cmd_deobf: str, project_root: Path, *, hooks_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """In-band PreToolUse enforcement covering project_root AND cross-repo fences bound to conv_id or target ancestors."""
    proj_res = Path(project_root).resolve()
    entries, bad = load_active_fences(repo_root=None, hooks_dir=hooks_dir, key_root=proj_res)
    if bad:
        return {"decision": "deny", "reason_code": "FENCE_HMAC_INVALID", "reason": "worker-fence/v1 corrupt/reparse marker"}
    roots_by_h: Dict[str, Path] = {repo_path_hash12(proj_res): proj_res}
    for t in targets:
        tp = Path(t) if Path(t).is_absolute() else proj_res / t
        for anc in (tp, *tp.parents):
            roots_by_h.setdefault(repo_path_hash12(anc.resolve(strict=False)), anc.resolve(strict=False))
    if cmd_deobf:
        for cp in ([Path(r.strip("\"'")) for r in _CMD_PATH_RE.findall(cmd_deobf)] + extract_rel_cmd_paths(cmd_deobf, proj_res)):
            for anc in (cp, *cp.parents):
                roots_by_h.setdefault(repo_path_hash12(anc.resolve(strict=False)), anc.resolve(strict=False))
    matched = [(doc, st) for _, doc, st in entries if (st != "OK" and st != "FENCE_EXPIRED") or (doc.get("conv_id") and conv_id and doc.get("conv_id") == conv_id) or (doc.get("repo_h12") in roots_by_h and (not doc.get("conv_id") or not conv_id))]
    if not matched:
        return None
    if (bad_st := next((st for _, st in matched if st != "OK"), "OK")) != "OK":
        return {"decision": "deny", "reason_code": bad_st, "reason": f"worker-fence/v1 denied: {bad_st}"}
    for doc, _ in matched:
        eff_root = roots_by_h.get(str(doc.get("repo_h12") or ""), proj_res)
        for t in targets:
            res, rc = check_single_write(eff_root, doc, t)
            if rc != 0:
                return {"decision": "deny", "reason_code": res["error_code"], "reason": f"worker-fence/v1 denied write: {res['error_code']}"}
    if cmd_deobf.strip():
        res_c, rc_c = _eval_cmd_against_docs(cmd_deobf, [d for d, _ in matched], "OK", root_by_h=roots_by_h, default_root=proj_res)
        if rc_c != 0:
            return {"decision": "deny", "reason_code": res_c["error_code"], "reason": f"worker-fence/v1 denied cmd: {res_c['error_code']}"}
    return None
