# -*- coding: utf-8 -*-
"""Guardia pure-stdlib (-S) per confidenzialita EX-06/holdout/.gemini, nk_hooks e policy Turbo."""

from __future__ import annotations

import contextvars
import json
import os
import re  # noqa: F401
import tempfile  # noqa: F401
import time
from pathlib import Path
from typing import Any, Dict, Optional

from _internal.nk_hook_gate.core_env import _RETRY_WINERRORS, _WORKSPACE_ROOT, _is_safe_conv_id  # noqa: F401
from _internal.nk_hook_gate.gemini_ro_allowlist import (  # noqa: F401
    _is_brain_subpath_allowed,
    _is_teamwork_subpath_allowed,
    is_allowed_gemini_ro_cand,
    is_protected_temp_runtime_dir,
    is_ro_gemini_allowlisted_str,
)
from _internal.nk_hook_gate.json_io import (  # noqa: F401
    _get_hooks_temp_dir_str,
    _is_path_reparse_point,
    _is_path_reparse_str,
    _log_shadow_decision,
    _resolve_conv_id,
)
from _internal.nk_hook_gate.path_safety import (  # noqa: F401
    _canonical_path,
    _cmd_mentions_protected_local_appdata,
    _is_protected_local_appdata_nk_path,
    _is_valid_staging_path,
    _resolve_effective_hub_root,
    _resolve_target_path,
)
from _internal.nk_hook_gate.turbo_policy_paths import (  # noqa: F401
    _ENV_EXPAND_RE,
    _FILTER_SENSITIVE_HINTS,
    _GEMINI_CONFIG_RE,
    _HOLDOUT_PATH_RE,
    _QUERY_PATH_HINT_RE,
    _RO_BUILTIN_SKILL_TOOLS,
    _RO_FILTER_KEYS,
    _RO_PATH_KEYS,
    _RO_QUERY_KEYS,
    _SYSTEM_WIN_TOP_DIRS,
    _append_str_or_list,
    _collect_ro_candidates,
    _expand_sensitive_path,
    _has_reparse_in_gemini_path,
    _has_sensitive_read_text,
    _home_brain_root,
    _home_gemini_root,
    _home_teamwork_root,
    _is_active_conv_id,
    _is_authorized_brain_rel_write,
    _is_brain_logs_subpath,
    _is_brain_subpath_denied,
    _is_gemini_config_cand,
    _is_holdout_cand_parts,
    _is_sensitive_parent_dir,
    _is_temp_or_workspace_path,
    _is_valid_subagent_sender_line,
    _lookup_env_placeholder,
    _lookup_home_or_la,
    _read_subagent_head_bytes,
    _strip_quotes,
    _verify_parent_brain_provenance,
    check_readonly_tool_confidentiality,
    is_nk_hooks_write_target,
    is_sensitive_read_target,
)
from _internal.nk_hook_gate.turbo_policy_rules import (  # noqa: F401
    _CMD_DELETE_VERBS,
    _CRITICAL_WS_DELETE_DIRS,
    _CRITICAL_WS_DELETE_FILES,
    _DANGEROUS_GIT_CFG_KEYS,
    _DANGEROUS_GIT_CFG_PREFIXES,
    _DELETE_VERBS,
    _DEPLOY_VERBS,
    _ENV_ASSIGN_RE,
    _ENV_WRAPPER_VAL_FLAGS,
    _EXFIL_VERBS,
    _GIT_ALIAS_DANGEROUS_RHS_RE,
    _GIT_ALIAS_PUSH_RE,
    _GIT_CFG_MUT_FLAGS,
    _GIT_CFG_RO_FLAGS,
    _GIT_CFG_VAL_FLAGS,
    _GIT_VAL_FLAGS,
    _advance_env_wrapper_idx,
    _check_hard_deny_irreversible_seg,
    _check_turbo_seg_rules,
    _extract_delete_target_from_tok,
    _find_git_subcmd,
    _has_dangerous_git_config_override,
    _has_short_flag,
    _has_unsafe_delete_raw_target,
    _is_blocked_git_branch,
    _is_blocked_git_config_sub,
    _is_blocked_git_update_ref,
    _is_critical_ws_delete,
    _is_critical_ws_delete_target,
    _is_dangerous_git_cfg_kv,
    _is_extended_deploy_cmd,
    _is_out_of_ws_delete,
    _is_out_of_ws_recursive_delete,
    _is_ps_recurse_flag,
    _is_recursive_delete_cmd,
    _is_turbo_deploy_cmd,
    _is_turbo_git_cmd,
    _is_turbo_git_sub,
    _is_turbo_platform_cmd,
    _is_unsafe_delete_target,
    _split_ps_flag_kv,
    _split_verb_rest,
)

_HARD_DENY_CTX: contextvars.ContextVar[Optional[tuple[str, str]]] = contextvars.ContextVar("nk_hard_deny_ctx", default=None)


def _check_home_brain_write(cand_c: Path, conv_id: str) -> tuple[bool, Optional[Dict[str, Any]]]:
    brain_root = _home_brain_root()
    if cand_c != brain_root and brain_root not in cand_c.parents:
        return False, None
    rel_parts = cand_c.relative_to(brain_root).parts if cand_c != brain_root else ()
    if rel_parts and _is_brain_logs_subpath(rel_parts):
        return True, {"decision": "deny", "reason_code": "BRAIN_LOGS_WRITE_DENIED", "reason": "Direct write to .system_generated/logs/ inside brain directory is denied."}
    if _is_authorized_brain_rel_write(brain_root, conv_id, rel_parts):
        return True, None
    return True, {"decision": "deny", "reason_code": "BRAIN_CONV_MISMATCH", "reason": f"External write to another conversation brain directory is denied ({conv_id!r})."}


def _is_allowed_teamwork_write(cand_c: Path) -> bool:
    teamwork_root = _home_teamwork_root()
    if cand_c == teamwork_root or teamwork_root not in cand_c.parents:
        return False
    parts_low = [p.lower().rstrip(". ") for p in cand_c.parts]
    if ".gemini" not in parts_low:
        return False
    sub_parts = parts_low[parts_low.index(".gemini") + 1 :]
    return sub_parts[:3] == ["antigravity", "scratch", "teamwork"] and _is_teamwork_subpath_allowed(sub_parts, True, cand_c)


def _is_allowed_gemini_write_path(cand_c: Path, conv_id: str) -> bool:
    in_brain, brain_den = _check_home_brain_write(cand_c, str(conv_id or ""))
    if in_brain:
        return brain_den is None
    return _is_allowed_teamwork_write(cand_c)


def _is_always_denied_external_path(cand_c: Path, conv_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    parts_low = [p.lower().rstrip(". ") for p in cand_c.parts]
    if is_nk_hooks_write_target(cand_c):
        return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Direct write to nk_hooks/nk_parallel/nk_mission_hub state directory is forbidden."}
    in_brain, brain_den = _check_home_brain_write(cand_c, str(conv_id or ""))
    if in_brain:
        return brain_den
    if _is_gemini_config_cand(cand_c, conv_id=conv_id) or any(seg in parts_low for seg in (".ssh", ".aws")):
        return {"decision": "deny", "reason_code": "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", "reason": "Direct write to ~/.gemini config, ~/.ssh, or ~/.aws is forbidden."}
    if len(parts_low) >= 2 and parts_low[1] in _SYSTEM_WIN_TOP_DIRS:
        return {"decision": "deny", "reason_code": "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", "reason": "Direct write to Windows/ or Program Files/ is forbidden."}
    return None


def _check_external_write_always_denied(cand: Path, cand_c: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    if ".." in str(cand).replace("\\", "/").split("/") or _has_reparse_in_gemini_path(cand):
        return {"decision": "deny", "reason_code": "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", "reason": "Path traversal or reparse point inside external ~/.gemini target is forbidden."}
    return _is_always_denied_external_path(cand_c, conv_id=conv_id)


def _is_allowed_external_root_or_gemini(cand_c: Path, project_root: Path, conv_id: str) -> bool:
    return _is_temp_or_workspace_path(cand_c, project_root) or _is_allowed_gemini_write_path(cand_c, conv_id)


def is_out_of_workspace_write_denied(cand: Path, project_root: Path, conv_id: str, strict_external: bool) -> Optional[Dict[str, Any]]:
    """Blocca scritture sistema/config/brain sempre e confina i path esterni quando strict_external=True."""
    cand_c = _canonical_path(cand)
    if always_den := _check_external_write_always_denied(cand, cand_c, conv_id):
        return always_den
    if not strict_external or _is_allowed_external_root_or_gemini(cand_c, project_root, conv_id):
        return None
    return {"decision": "deny", "reason_code": "EXTERNAL_WRITE_DENIED", "reason": "Strict external write policy denies writes outside workspace, %TEMP%, brain/<conv_id>/, scratch/teamwork/<run_id>/, or Locale/*/.staging/."}


def _record_hard_deny_event(conv_id: str, tool_name: str, reason: str, reason_code: str, cmd_snippet: str) -> None:
    """Appende atomicamente un evento hard-deny in %TEMP%/nk_hooks/hard_denies_<conv_id>.jsonl."""
    try:
        safe_cid = _resolve_conv_id(conv_id, {})
        hooks_dir = _get_hooks_temp_dir_str()
        if not hooks_dir or _is_path_reparse_str(hooks_dir):
            return
        log_path = os.path.join(hooks_dir, f"hard_denies_{safe_cid}.jsonl")
        if os.path.exists(log_path) and _is_path_reparse_str(log_path):
            return
        payload = {
            "timestamp": time.time(),
            "tool": str(tool_name or "run_command"),
            "reason_code": str(reason_code),
            "reason": str(reason),
            "command_snippet": str(cmd_snippet or "")[:240],
        }
        line_bytes = (json.dumps(payload, ensure_ascii=True) + "\n").encode("utf-8")
        for attempt, delay in enumerate((0.01, 0.02, 0.04, 0.08, 0.16)):
            try:
                fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                try:
                    os.write(fd, line_bytes)
                finally:
                    os.close(fd)
                return
            except OSError as exc:
                if getattr(exc, "winerror", None) in _RETRY_WINERRORS and attempt < 4:
                    time.sleep(delay)
                    continue
                return
    except Exception:
        return


def _is_shell_ex06_target(seg_clean: str) -> bool:
    norm = seg_clean.replace("\\", "/")
    return bool(_cmd_mentions_protected_local_appdata(seg_clean) or _HOLDOUT_PATH_RE.search(norm) or _GEMINI_CONFIG_RE.search(norm))


def _eval_shell_seg_policy(
    seg_clean: str, project_root: Path, policy_mode: str, log_shadow_fn: Any, resolve_cid_fn: Any,
    conv_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    if _is_shell_ex06_target(seg_clean):
        return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Shell access to EX-06, holdout, or ~/.gemini config target is denied.", "hard_deny": True}
    if hard_den := _check_hard_deny_irreversible_seg(seg_clean, project_root, conv_id=conv_id):
        return hard_den
    if policy_mode != "off" and (turbo_den := _check_turbo_seg_rules(seg_clean, project_root)):
        if policy_mode == "shadow":
            log_shadow_fn(resolve_cid_fn(conv_id, {}), "turbo-policy", "PreToolUse", turbo_den)
            return None
        return turbo_den
    return None


def _resolve_shell_policy_ctx(conv_id: Optional[str], tool_name: Optional[str]) -> tuple[str, str, str]:
    ctx_pair = _HARD_DENY_CTX.get()
    eff_cid = conv_id if conv_id is not None else (ctx_pair[0] if ctx_pair else None)
    eff_tool = tool_name if tool_name is not None else (ctx_pair[1] if ctx_pair else "run_command")
    resolved_cid = _resolve_conv_id(eff_cid, {})
    policy_mode = os.environ.get("NK_POLICY_MODE", "enforce").strip().lower() or "enforce"
    return resolved_cid, eff_tool, policy_mode


def _maybe_record_hard_deny(den: Dict[str, Any], resolved_cid: str, eff_tool: str, cmd_deobf: str) -> Dict[str, Any]:
    if den.get("hard_deny"):
        _record_hard_deny_event(resolved_cid, eff_tool, den["reason"], str(den.get("reason_code") or ""), cmd_deobf)
    return den


def check_shell_confidentiality_and_turbo(
    cmd_deobf: str, project_root: Path, *, conv_id: Optional[str] = None, tool_name: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Applica confidenzialita read/shell, hard-deny irreversibili (sempre attivi) e blocchi Turbo secondo NK_POLICY_MODE."""
    if not cmd_deobf or not cmd_deobf.strip():
        return None
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments, _unwrap_shell_subcommands
    from _internal.nk_hook_gate.shell_redaction import _mask_balanced_prompt_payloads
    from _internal.nk_hook_gate.shell_search_mask import _strip_readonly_search_patterns

    resolved_cid, eff_tool, policy_mode = _resolve_shell_policy_ctx(conv_id, tool_name)
    for cand in (cmd_deobf, *_unwrap_shell_subcommands(cmd_deobf)):
        for seg in _split_shell_segments(cand) or [cand]:
            seg_clean = _strip_readonly_search_patterns(_mask_balanced_prompt_payloads(cmd_deobf, seg))
            if den := _eval_shell_seg_policy(seg_clean, project_root, policy_mode, _log_shadow_decision, _resolve_conv_id, conv_id=resolved_cid):
                return _maybe_record_hard_deny(den, resolved_cid, eff_tool, cmd_deobf)
    return None
