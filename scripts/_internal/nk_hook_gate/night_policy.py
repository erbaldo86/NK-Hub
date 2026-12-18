# -*- coding: utf-8 -*-
"""Policy PreToolUse Night-Shift & anti-fork-bomb in pure stdlib (-S)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.paths import is_nk_proget_online_path
from _internal.nk_common.session_grant_store import verify_session_grant
from _internal.nk_hook_gate.pregate_fast import has_stop_queue_sentinel

_NIGHT_BRANCH_RE = re.compile(r"^night/[A-Za-z0-9_-]{1,64}$")
_PURGE_FLAG_RE = re.compile(r"(?:^|[\s\"'(=,;])--purge(?=$|[\s\"')=,;])", re.IGNORECASE)
_MAIN_BRANCH_CMD_RE = re.compile(
    r"(?:\bgit(?:\.exe)?\b[^\n;|&]*\b(?:checkout|switch|merge|rebase|reset|push)\b[^\n;|&]*\b(?:main|master)\b"
    r"|\bgit(?:\.exe)?\b[^\n;|&]*\breset\s+--hard\b)",
    re.IGNORECASE,
)
_PROMOTE_CLI_RE = re.compile(
    r"win32_2pc_engine(?:\.py)?[^\n;|&]*--(?:promote-staging|commit-train|broker-promote-stdin)\b",
    re.IGNORECASE,
)
_WORKER_FORK_CMD_RE = re.compile(
    r"(?:CreateConversation|nk_night_queue(?:\.py)?[^\n;|&]*--run\b)",
    re.IGNORECASE,
)


def _deny_night(reason_code: str, reason: str) -> Dict[str, Any]:
    return {"decision": "deny", "reason_code": reason_code, "reason": reason, "hard_deny": True}


def _read_git_head_branch(root: Path) -> Optional[str]:
    git_entry = root / ".git"
    head_p = git_entry / "HEAD" if git_entry.is_dir() else None
    if git_entry.is_file():
        try:
            raw = git_entry.read_text(encoding="utf-8", errors="ignore").strip()
            if raw.lower().startswith("gitdir:"):
                gd = Path(raw.split(":", 1)[1].strip())
                head_p = (gd if gd.is_absolute() else (root / gd)) / "HEAD"
        except OSError:
            return None
    if head_p is None or not head_p.is_file() or is_reparse_entry(head_p):
        return None
    try:
        head_txt = head_p.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return None
    return head_txt[16:].strip() if head_txt.startswith("ref: refs/heads/") else None


def _normalize_night_cmd(cmd: str) -> str:
    """Deoffusca backtick PowerShell, concatenazioni banali e quote ridondanti per match sicuri."""
    from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks

    deobf = _deobfuscate_ps_backticks(cmd)
    # Rimuove quote singolo/doppio che spezzano token CLI come "--purge" o git '-C'
    return re.sub(r"[\"']", " ", deobf)


def _load_night_worker_registry_hit(project_root: Path, conv_id: str) -> Tuple[bool, bool]:
    """Verifica se conv_id appartiene ai worker registrati nell'envelope HMAC active_queue.json."""
    if not conv_id or conv_id.lower().startswith("default_"):
        return False, False
    try:
        from _internal.nk_common.oracle_lock import load_queue_state

        q_st = load_queue_state(project_root)
    except (ImportError, OSError, ValueError):
        return False, False
    if not isinstance(q_st, dict):
        return False, False
    workers = q_st.get("worker_cids") or {}
    in_workers = isinstance(workers, dict) and conv_id in workers
    night_active = bool(q_st.get("night_mode_active")) or in_workers
    return (night_active and in_workers), in_workers


def resolve_night_context(
    project_root: Path, conv_id: str, env: Optional[Mapping[str, str]] = None,
) -> Tuple[bool, bool, str]:
    """Restituisce (is_night, is_worker, allowed_tier) da env, worker registry HMAC e session grant."""
    eff_env = os.environ if env is None else env
    role = str(eff_env.get("NK_NIGHT_WORKER_ROLE") or "").strip().lower()
    max_sp = str(eff_env.get("NK_NIGHT_MAX_CHILD_SPAWNS") or "").strip()
    is_worker = role == "night_worker" or max_sp == "0"
    is_night = is_worker or str(eff_env.get("NK_NIGHT_MODE") or "").strip().lower() in ("1", "true", "yes")
    reg_night, reg_worker = _load_night_worker_registry_hit(project_root, conv_id)
    if reg_worker:
        is_worker = True
    if reg_night:
        is_night = True
    allowed_tier = ""
    if conv_id and not conv_id.lower().startswith("default_"):
        try:
            gr = verify_session_grant(project_root, conv_id)
            if gr.get("valid"):
                allowed_tier = str(gr.get("allowed_tier") or "")
                if allowed_tier == "TIER_B_OVERNIGHT":
                    is_night = True
        except (OSError, ValueError, TypeError):
            pass
    return is_night, is_worker, allowed_tier


def _check_promote_night_constraints(
    root_cand: Path, lane_id: Optional[str], staging_dir: Optional[str],
) -> Optional[Dict[str, Any]]:
    from _internal.nk_common.paths import resolve_staging_dir
    from _internal.nk_hook_gate.lane_write_guard import _list_staged_rel_paths
    from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

    if is_nk_proget_online_path(root_cand):
        return _deny_night("NIGHT_ONLINE_READONLY_DENIED", "Night-Shift cannot promote into NK Proget/Online.")
    branch = _read_git_head_branch(root_cand)
    if not branch or not _NIGHT_BRANCH_RE.fullmatch(branch):
        return _deny_night("NIGHT_BRANCH_REQUIRED", f"Night-Shift promote requires branch matching night/<queue_id> (found {branch!r}).")
    stg_dir, eff_lane = resolve_staging_dir(root_cand, lane_id=lane_id, staging_dir=staging_dir)
    if stg_dir.is_dir():
        excl = eff_lane is None and stg_dir.name == ".staging"
        rels = _list_staged_rel_paths(stg_dir, excl_lanes=excl)
        if rels:
            tier_res = classify_staging_tier(root_cand, rels, staging_dir=stg_dir)
            if str(tier_res.get("effective_tier") or "") in ("TIER_C", "TIER_REDLINE"):
                return _deny_night("NIGHT_TIER_C_PARKED", "Night-Shift parked TIER_C/TIER_REDLINE changes in .staging/lanes/; human approval required.")
    return None


def _check_cmd_night_hard_deny(cmd: str, is_worker: bool, project_root: Path) -> Optional[Dict[str, Any]]:
    norm_cmd = _normalize_night_cmd(cmd)
    for cand in (cmd, norm_cmd):
        if _PURGE_FLAG_RE.search(cand):
            return _deny_night("NIGHT_PURGE_FORBIDDEN", "Night-Shift --purge is forbidden in unattended mode.")
        if is_worker and _WORKER_FORK_CMD_RE.search(cand):
            return _deny_night("NIGHT_WORKER_FORK_FORBIDDEN", "Night worker (max_child_spawns=0) cannot spawn child workers or start night orchestrator.")
        if _MAIN_BRANCH_CMD_RE.search(cand):
            return _deny_night("NIGHT_MAIN_BRANCH_DENIED", "Night-Shift cannot operate on main/master; use branch night/<queue_id>.")
        if _PROMOTE_CLI_RE.search(cand):
            return _check_promote_night_constraints(project_root, None, None)
    return None


def check_night_pretooluse_hard_deny(
    tool_low: str,
    cmd: str,
    project_root: Path,
    conv_id: str,
    *,
    target: str = "",
    mcp_tool: str = "",
    mcp_args: Optional[Dict[str, Any]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[Dict[str, Any]]:
    """Applica il doppio blocco fisico PreToolUse in Night-Shift e su worker con max_child_spawns=0."""
    is_night, is_worker, _ = resolve_night_context(project_root, conv_id, env=env)
    if is_worker and tool_low in ("define_subagent", "invoke_subagent", "run_workflow", "swarm"):
        return _deny_night("NIGHT_WORKER_FORK_FORBIDDEN", f"Night worker (max_child_spawns=0) cannot invoke '{tool_low}'.")
    if not is_night:
        return None
    if has_stop_queue_sentinel(str(project_root), env=env):
        return _deny_night("NIGHT_STOP_QUEUE_ACTIVE", "STOP_QUEUE sentinel active; Night-Shift operations are halted.")
    if target and is_nk_proget_online_path(target):
        return _deny_night("NIGHT_ONLINE_READONLY_DENIED", "Night-Shift cannot target NK Proget/Online.")
    mcp_low = mcp_tool.lower()
    if mcp_low == "nk_git_push":
        return _deny_night("NIGHT_GIT_PUSH_DENIED", "Night-Shift hard-deny blocks nk_git_push.")
    if cmd and (cmd_den := _check_cmd_night_hard_deny(cmd, is_worker, project_root)) is not None:
        return cmd_den
    if mcp_low == "nk_promote_and_refreeze" and not (mcp_args or {}).get("dry_run"):
        args_d = mcp_args or {}
        raw_rr = str(args_d.get("repo_root") or args_d.get("root") or "").strip()
        root_cand = Path(raw_rr).resolve() if raw_rr else project_root
        lane = str(args_d.get("lane_id") or args_d.get("parent_lane") or "").strip() or None
        stg = str(args_d.get("staging_dir") or args_d.get("stage_dir") or "").strip() or None
        return _check_promote_night_constraints(root_cand, lane, stg)
    return None
