# [ROLE]: Confidentiality, EX-06/holdout/.gemini, external write, and Turbo policy guard facade.
"""Guardia pure-stdlib (-S) per confidenzialita EX-06/holdout/.gemini, nk_hooks, brain e Turbo."""

from __future__ import annotations

import contextvars
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from _internal.nk_common.host_adapter import (
    resolve_host_brain_dir,
    resolve_host_config_root,
    resolve_host_teamwork_dir,
)
from _internal.nk_hook_gate import (
    _RETRY_WINERRORS,  # noqa: F401
    _WORKSPACE_ROOT,
    _env_flag_takes_value,  # noqa: F401
    _is_env_assign_tok,  # noqa: F401
    _is_safe_conv_id,  # noqa: F401
    _is_shell_meta_tok,  # noqa: F401
)
from _internal.nk_hook_gate.constants import (  # noqa: F401
    _CMD_DELETE_VERBS,
    _CMD_WORD_WRITE_RE,
    _CRITICAL_WS_DELETE_DIRS,
    _CRITICAL_WS_DELETE_FILES,
    _D4_LOCK_NAMES,
    _D4_SENSITIVE_PARTS,
    _D4_SENSITIVE_PATH_RE,
    _DANGEROUS_GIT_CFG_KEYS,
    _DANGEROUS_GIT_CFG_PREFIXES,
    _DELETE_VERBS,
    _DEPLOY_VERBS,
    _DESTRUCTIVE_GIT_RE,
    _DYNAMIC_PS_EXEC_RE,
    _ENV_ASSIGN_RE,
    _ENV_EXPAND_RE,
    _ENV_WRAPPER_VAL_FLAGS,
    _EXFIL_VERBS,
    _FILTER_SENSITIVE_HINTS,
    _GEMINI_CONFIG_RE,
    _GIT_BLOCKED_GLOBAL_FLAGS,
    _GIT_BLOCKED_GLOBAL_PREFIXES,
    _GIT_CFG_MUT_FLAGS,
    _GIT_CFG_RO_FLAGS,
    _GIT_CFG_VAL_FLAGS,
    _GIT_VAL_FLAGS,
    _HOLDOUT_PATH_RE,
    _PS_CALL_WRITE_RE,
    _QUERY_PATH_HINT_RE,
    _RO_BUILTIN_SKILL_TOOLS,
    _RO_FILTER_KEYS,
    _RO_PATH_KEYS,
    _RO_QUERY_KEYS,
    _SYSTEM_WIN_TOP_DIRS,
    _expand_sensitive_path,
    _is_brain_subpath_allowed,
    _is_teamwork_subpath_allowed,
    _lookup_env_placeholder,
    _lookup_home_or_la,
    _strip_quotes,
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
from _internal.nk_hook_gate.orch_tree_state import (  # noqa: F401
    _is_brain_logs_subpath,
    _is_valid_subagent_sender_line,
    _read_subagent_head_bytes,
    _verify_parent_brain_provenance,
)
from _internal.nk_hook_gate.path_safety import (  # noqa: F401
    _canonical_path,
    _cmd_mentions_protected_local_appdata,
    _is_protected_local_appdata_nk_path,
    _is_valid_staging_path,
    _resolve_effective_hub_root,
    _resolve_target_path,
)
from _internal.nk_hook_gate.ro_security_rules import (  # noqa: F401
    has_dangerous_exec_env_override,
    has_shell_csrf_bypass,
    has_shell_ls_addr_tamper,
    is_extended_env_dump_words,
    is_safe_ro_git_tag_args,
    matches_long_flag_prefix,
    strip_shell_redir_tokens,
)
from _internal.nk_hook_gate.turbo_env_dump_guard import (
    _CSRF_ENV_TOKEN_RE,
    _LS_ADDR_ENV_PROV,
    _LS_ADDR_PAT,
    _LS_ADDR_PS_MUT,
    _LS_ADDR_TAMPER_RE,
    _PS_GET_ALL_ENV_RE,
    _RAW_CSRF_VAR_RE,
    _advance_env_wrapper_idx,
    _append_str_or_list,
    _check_raw_csrf_env_seg,
    _check_shell_secret_or_env_dump,
    _collect_ro_candidates,
    _expand_delete_targets,
    _extract_delete_target_from_tok,
    _is_active_conv_id,
    _is_d4_holdout_filename,
    _is_env_wrap_verb,
    _is_holdout_cand_parts,
    _is_ps_del_path_flag,
    _is_shell_env_dump_seg,
    _split_ps_flag_kv,
    _split_verb_rest,
)
from _internal.nk_hook_gate.turbo_ro_external_rules import (
    _DANGEROUS_GIT_CFG_KEY_SUFFIXES,
    _RO_EXT_FORBIDDEN_VERBS,
    _RO_EXT_GIT_BAD_GLOBAL_FLAGS,
    _RO_EXT_GIT_BAD_GLOBAL_PREFIXES,
    _RO_EXT_GIT_BAD_SUB_FLAGS,
    _RO_EXT_GIT_BAD_SUB_PREFIXES,
    _RO_EXT_GIT_BRANCH_FLAGS,
    _RO_EXT_GIT_SUBS,
    _RO_EXT_GIT_TAG_BAD_FLAGS,
    _RO_EXT_MUT_CALL_SUBS,
    _RO_EXT_PS_VERBS,
    _check_turbo_seg_rules,
    _find_git_subcmd,
    _has_dangerous_git_config_override,
    _has_short_flag,
    _has_unquoted_ps_grouping,
    _is_blocked_git_branch,
    _is_blocked_git_config_sub,
    _is_blocked_git_update_ref,
    _is_dangerous_git_cfg_kv,
    _is_extended_deploy_cmd,
    _is_git_cfg_mut_flags,
    _is_safe_ro_ext_segment,
    _is_safe_ro_external_cmd,
    _is_safe_ro_git_seg,
    _is_safe_ro_git_sub_args,
    _is_turbo_deploy_cmd,
    _is_turbo_git_cmd,
    _is_turbo_git_sub,
    _is_turbo_platform_cmd,
    _step_git_global_tok,
)


def _record_hard_deny_event(*_args: Any, **_kwargs: Any) -> None:
    return None


_HARD_DENY_CTX: contextvars.ContextVar[Optional[tuple[str, str]]] = contextvars.ContextVar(
    "nk_hard_deny_ctx", default=None
)


def _home_gemini_root() -> Path:
    return _canonical_path(resolve_host_config_root())


def _home_brain_root() -> Path:
    return _canonical_path(resolve_host_brain_dir())


def _home_teamwork_root() -> Path:
    return _canonical_path(resolve_host_teamwork_dir())


def _has_reparse_in_gemini_path(cand: Path) -> bool:
    """
    True se cand o un suo antenato sotto ~/.gemini/ (inclusa .gemini) e un symlink o reparse point.
    """
    try:
        parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    except Exception:
        return True
    if ".gemini" not in parts_low:
        return False
    cur = cand
    for _ in range(len(parts_low) + 1):
        if (cur.exists() or cur.is_symlink()) and _is_path_reparse_point(cur):
            return True
        if cur.name.lower().rstrip(". ") == ".gemini" or cur.parent == cur:
            break
        cur = cur.parent
    return False


def _is_gemini_config_cand(
    cand: Path, conv_id: Optional[str] = None, *, allow_builtin_skills: bool = False
) -> bool:
    if _has_reparse_in_gemini_path(cand):
        return True
    cand_c, home_gem = _canonical_path(cand), _home_gemini_root()
    parts_low = [p.lower().rstrip(". ") for p in cand_c.parts]
    if ".gemini" not in parts_low:
        return False
    sub_parts = parts_low[parts_low.index(".gemini") + 1 :]
    return not is_allowed_gemini_ro_cand(
        sub_parts,
        (cand_c == home_gem or home_gem in cand_c.parents),
        conv_id,
        allow_builtin_skills,
        cand_c,
    )


def _is_sensitive_parent_dir(cand: Path, parts_low: List[str]) -> bool:
    if (parts_low and parts_low[-1] == "nk_tracking") or (
        len(parts_low) >= 2 and parts_low[-2:] == ["appdata", "local"]
    ):
        return True
    return _canonical_path(cand) in (
        _canonical_path(_lookup_env_placeholder("HOME")),
        _canonical_path(_lookup_env_placeholder("LOCALAPPDATA")),
    )


def _has_sensitive_read_text(raw_s: str, *, allow_builtin_skills: bool = False) -> bool:
    norm = raw_s.replace("\\", "/")
    if (
        _cmd_mentions_protected_local_appdata(raw_s)
        or _HOLDOUT_PATH_RE.search(norm)
        or _D4_SENSITIVE_PATH_RE.search(norm)
    ):
        return True
    if allow_builtin_skills and is_ro_gemini_allowlisted_str(norm):
        return False
    return bool(_GEMINI_CONFIG_RE.search(norm))


def is_sensitive_read_target(
    raw_path: str,
    project_root: Path,
    conv_id: Optional[str] = None,
    *,
    allow_builtin_skills: bool = False,
) -> bool:
    """True per EX-06, oracle_holdout/tests/holdout, dir padre sensibili, D4 o ~/.gemini fuori
    allowlist RO.
    """
    if not (raw_s := _strip_quotes(str(raw_path or ""))):
        return False
    if _has_sensitive_read_text(raw_s, allow_builtin_skills=allow_builtin_skills):
        return True
    cand = _resolve_target_path(_expand_sensitive_path(raw_s), project_root)
    if (
        _D4_SENSITIVE_PATH_RE.search(cand.as_posix())
        or _is_protected_local_appdata_nk_path(cand)
        or _is_gemini_config_cand(cand, conv_id=conv_id, allow_builtin_skills=allow_builtin_skills)
    ):
        return True
    parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    return _is_sensitive_parent_dir(cand, parts_low) or _is_holdout_cand_parts(cand, parts_low)


def check_readonly_tool_confidentiality(
    tool_name: str, args: Dict[str, Any], project_root: Path, conv_id: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Blocca letture su target EX-06, holdout, dir padre, D4 o ~/.gemini fuori allowlist RO."""
    if not isinstance(args, dict):
        return None
    allow_bs = str(tool_name or "").strip().lower() in _RO_BUILTIN_SKILL_TOOLS
    cands, filters = _collect_ro_candidates(args)
    if any(
        is_sensitive_read_target(item, project_root, conv_id=conv_id, allow_builtin_skills=allow_bs)
        for item in cands
    ):
        return {
            "decision": "deny",
            "reason_code": "EX06_READ_DENIED",
            "reason": (
                "Read access to protected EX-06, holdout, or ~/.gemini config target is denied."
            ),
        }
    for flt in filters:
        flt_low = flt.replace("\\", "/").lower()
        if any(h in flt_low for h in _FILTER_SENSITIVE_HINTS) or is_sensitive_read_target(
            flt, project_root, conv_id=conv_id
        ):
            return {
                "decision": "deny",
                "reason_code": "EX06_READ_DENIED",
                "reason": (
                    "Filter/pattern targeting protected EX-06, holdout, or ~/.gemini target is "
                    "denied."
                ),
            }
    return None


def is_nk_hooks_write_target(cand: Path) -> bool:
    """True se cand punta a nk_hooks, nk_parallel o nk_mission_hub in %TEMP%."""
    return is_protected_temp_runtime_dir(_canonical_path(cand), cand.parts)


def _is_authorized_brain_rel_write(
    brain_root: Path, conv_id: str, rel_parts: tuple[str, ...]
) -> bool:
    if not _is_active_conv_id(conv_id) or not rel_parts:
        return False
    if rel_parts[0].lower() == conv_id.lower():
        return True
    return (
        len(rel_parts) >= 2
        and rel_parts[1].lower() == "scratch"
        and _verify_parent_brain_provenance(brain_root, conv_id, rel_parts[0])
    )


def _is_temp_or_workspace_path(
    cand_c: Path, project_root: Path, *, raw_cand: Optional[Path] = None
) -> bool:
    from _internal.nk_hook_gate.path_safety import _is_hub_sibling_cabina_target, _is_temp_root_path

    base_roots = (
        _resolve_effective_hub_root(project_root),
        _canonical_path(project_root),
        _canonical_path(_WORKSPACE_ROOT),
    )
    return (
        _is_temp_root_path(cand_c)
        or _is_valid_staging_path(cand_c, project_root)
        or _is_hub_sibling_cabina_target(cand_c, project_root, raw_cand=raw_cand)
        or any(cand_c == br or br in cand_c.parents for br in base_roots)
    )


def _check_home_brain_write(cand_c: Path, conv_id: str) -> tuple[bool, Optional[Dict[str, Any]]]:
    brain_root = _home_brain_root()
    if cand_c != brain_root and brain_root not in cand_c.parents:
        return False, None
    rel_parts = cand_c.relative_to(brain_root).parts if cand_c != brain_root else ()
    if rel_parts and _is_brain_logs_subpath(rel_parts):
        return True, {
            "decision": "deny",
            "reason_code": "BRAIN_LOGS_WRITE_DENIED",
            "reason": "Direct write to .system_generated/logs/ inside brain directory is denied.",
        }
    if _is_authorized_brain_rel_write(brain_root, conv_id, rel_parts):
        return True, None
    return True, {
        "decision": "deny",
        "reason_code": "BRAIN_CONV_MISMATCH",
        "reason": (
            f"External write to another conversation brain directory is denied ({conv_id!r})."
        ),
    }


def _is_allowed_teamwork_write(cand_c: Path) -> bool:
    teamwork_root = _home_teamwork_root()
    if cand_c == teamwork_root or teamwork_root not in cand_c.parents:
        return False
    parts_low = [p.lower().rstrip(". ") for p in cand_c.parts]
    if ".gemini" not in parts_low:
        return False
    sub_parts = parts_low[parts_low.index(".gemini") + 1 :]
    return sub_parts[:3] == ["antigravity", "scratch", "teamwork"] and _is_teamwork_subpath_allowed(
        sub_parts, True, cand_c
    )


def _is_allowed_gemini_write_path(cand_c: Path, conv_id: str) -> bool:
    in_brain, brain_den = _check_home_brain_write(cand_c, str(conv_id or ""))
    return (brain_den is None) if in_brain else _is_allowed_teamwork_write(cand_c)


def _is_always_denied_external_path(
    cand_c: Path, conv_id: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    parts_low = [p.lower().rstrip(". ") for p in cand_c.parts]
    if is_nk_hooks_write_target(cand_c):
        return {
            "decision": "deny",
            "reason_code": "NK_HOOKS_WRITE_DENIED",
            "reason": (
                "Direct write to nk_hooks/nk_parallel/nk_mission_hub state directory is forbidden."
            ),
        }
    in_brain, brain_den = _check_home_brain_write(cand_c, str(conv_id or ""))
    if in_brain:
        return brain_den
    if _is_gemini_config_cand(cand_c, conv_id=conv_id) or any(
        seg in parts_low for seg in (".ssh", ".aws")
    ):
        return {
            "decision": "deny",
            "reason_code": "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED",
            "reason": "Direct write to ~/.gemini config, ~/.ssh, or ~/.aws is forbidden.",
        }
    if len(parts_low) >= 2 and parts_low[1] in _SYSTEM_WIN_TOP_DIRS:
        return {
            "decision": "deny",
            "reason_code": "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED",
            "reason": "Direct write to Windows/ or Program Files/ is forbidden.",
        }
    return None


def _check_external_write_always_denied(
    cand: Path, cand_c: Path, conv_id: str
) -> Optional[Dict[str, Any]]:
    if ".." in str(cand).replace("\\", "/").split("/") or _has_reparse_in_gemini_path(cand):
        return {
            "decision": "deny",
            "reason_code": "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED",
            "reason": (
                "Path traversal or reparse point inside external ~/.gemini target is forbidden."
            ),
        }
    return _is_always_denied_external_path(cand_c, conv_id=conv_id)


def _is_allowed_external_root_or_gemini(
    cand_c: Path, project_root: Path, conv_id: str, *, raw_cand: Optional[Path] = None
) -> bool:
    return _is_temp_or_workspace_path(
        cand_c, project_root, raw_cand=raw_cand
    ) or _is_allowed_gemini_write_path(cand_c, conv_id)


def is_out_of_workspace_write_denied(
    cand: Path, project_root: Path, conv_id: str, strict_external: bool
) -> Optional[Dict[str, Any]]:
    """Blocca scritture sistema/config/brain sempre e confina i path esterni quando
    strict_external=True.
    """
    cand_c = _canonical_path(cand)
    if always_den := _check_external_write_always_denied(cand, cand_c, conv_id):
        return always_den
    if not strict_external or _is_allowed_external_root_or_gemini(
        cand_c, project_root, conv_id, raw_cand=cand
    ):
        return None
    return {
        "decision": "deny",
        "reason_code": "EXTERNAL_WRITE_DENIED",
        "reason": (
            "Strict external write policy denies writes outside workspace, %TEMP%, brain/"
            "<conv_id>/, scratch/teamwork/<run_id>/, or Locale/*/.staging/."
        ),
    }


def _is_shell_ex06_target(seg_clean: str) -> bool:
    norm = seg_clean.replace("\\", "/")
    return bool(
        _cmd_mentions_protected_local_appdata(seg_clean)
        or _HOLDOUT_PATH_RE.search(norm)
        or _GEMINI_CONFIG_RE.search(norm)
    )


def _eval_shell_seg_policy(
    seg_clean: str,
    project_root: Path,
    policy_mode: str,
    log_shadow_fn: Any,
    resolve_cid_fn: Any,
    conv_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    if sec_den := _check_shell_secret_or_env_dump(seg_clean):
        return sec_den
    if _is_shell_ex06_target(seg_clean):
        return {
            "decision": "deny",
            "reason_code": "EX06_READ_DENIED",
            "reason": "Shell access to EX-06, holdout, or ~/.gemini config target is denied.",
            "hard_deny": True,
        }
    if hard_den := _check_hard_deny_irreversible_seg(seg_clean, project_root, conv_id=conv_id):
        return hard_den
    if policy_mode != "off" and (turbo_den := _check_turbo_seg_rules(seg_clean, project_root)):
        if policy_mode == "shadow":
            log_shadow_fn(resolve_cid_fn(conv_id, {}), "turbo-policy", "PreToolUse", turbo_den)
            return None
        return turbo_den
    return None


def _resolve_shell_policy_ctx(
    conv_id: Optional[str], tool_name: Optional[str]
) -> tuple[str, str, str]:
    ctx_pair = _HARD_DENY_CTX.get()
    eff_cid = conv_id if conv_id is not None else (ctx_pair[0] if ctx_pair else None)
    eff_tool = tool_name if tool_name is not None else (ctx_pair[1] if ctx_pair else "run_command")
    policy_mode = os.environ.get("NK_POLICY_MODE", "enforce").strip().lower() or "enforce"
    return _resolve_conv_id(eff_cid, {}), eff_tool, policy_mode


def _maybe_record_hard_deny(
    den: Dict[str, Any], resolved_cid: str, eff_tool: str, cmd_deobf: str
) -> Dict[str, Any]:
    if den.get("hard_deny"):
        _record_hard_deny_event(
            resolved_cid, eff_tool, den["reason"], str(den.get("reason_code") or ""), cmd_deobf
        )
    return den


def check_shell_confidentiality_and_turbo(
    cmd_deobf: str,
    project_root: Path,
    *,
    conv_id: Optional[str] = None,
    tool_name: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Applica confidenzialita read/shell, CSRF/LS_ADDRESS/env-dump, hard-deny irreversibili e blocchi
    Turbo.
    """
    if not cmd_deobf or not cmd_deobf.strip():
        return None
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments, _unwrap_shell_subcommands
    from _internal.nk_hook_gate.shell_redaction import _mask_balanced_prompt_payloads
    from _internal.nk_hook_gate.shell_write_detector import _strip_readonly_search_patterns

    resolved_cid, eff_tool, policy_mode = _resolve_shell_policy_ctx(conv_id, tool_name)
    for cand in (cmd_deobf, *_unwrap_shell_subcommands(cmd_deobf)):
        for seg in _split_shell_segments(cand) or [cand]:
            if raw_den := _check_raw_csrf_env_seg(seg):
                return _maybe_record_hard_deny(raw_den, resolved_cid, eff_tool, cmd_deobf)
            seg_clean = _strip_readonly_search_patterns(
                _mask_balanced_prompt_payloads(cmd_deobf, seg)
            )
            if den := _eval_shell_seg_policy(
                seg_clean,
                project_root,
                policy_mode,
                _log_shadow_decision,
                _resolve_conv_id,
                conv_id=resolved_cid,
            ):
                return _maybe_record_hard_deny(den, resolved_cid, eff_tool, cmd_deobf)
    return None


def _has_unsafe_delete_raw_target(tgt: str, expanded: str) -> bool:
    if tgt in ("/", "~", "\\") or "%" in expanded or "$" in expanded:
        return True
    return ".." in expanded.replace("\\", "/").split("/") or _has_reparse_in_gemini_path(
        Path(expanded)
    )


def _is_unsafe_delete_target(tgt: str, project_root: Path, conv_id: Optional[str] = None) -> bool:
    expanded = _expand_sensitive_path(tgt)
    if _has_unsafe_delete_raw_target(tgt, expanded):
        return True
    cand_c = _resolve_target_path(expanded, project_root)
    return _is_always_denied_external_path(
        cand_c, conv_id=conv_id
    ) is not None or not _is_allowed_external_root_or_gemini(
        cand_c, project_root, str(conv_id or "")
    )


def _is_critical_ws_delete_target(tgt: str, project_root: Path) -> bool:
    cand_c = _canonical_path(_resolve_target_path(_expand_sensitive_path(tgt), project_root))
    if _is_valid_staging_path(cand_c, project_root):
        return False
    for br in (
        _resolve_effective_hub_root(project_root),
        _canonical_path(project_root),
        _canonical_path(_WORKSPACE_ROOT),
    ):
        if cand_c == br:
            return True
        if br in cand_c.parents:
            rel_low = [p.lower().rstrip(". ") for p in cand_c.relative_to(br).parts]
            if (
                any(p in _CRITICAL_WS_DELETE_DIRS for p in rel_low)
                or cand_c.name.lower().split(":", 1)[0].rstrip(". ") in _CRITICAL_WS_DELETE_FILES
            ):
                return True
    return False


def _is_out_of_ws_delete(seg_clean: str, project_root: Path, conv_id: Optional[str] = None) -> bool:
    verb, rest = _split_verb_rest(seg_clean)
    if not verb or verb not in _DELETE_VERBS:
        return False
    targets = _expand_delete_targets(rest, verb)
    return (not targets) or any(
        _is_unsafe_delete_target(tgt, project_root, conv_id=conv_id) for tgt in targets
    )


def _is_critical_ws_delete(seg_clean: str, project_root: Path) -> bool:
    verb, rest = _split_verb_rest(seg_clean)
    if not verb or verb not in _DELETE_VERBS:
        return False
    targets = _expand_delete_targets(rest, verb)
    return any(_is_critical_ws_delete_target(tgt, project_root) for tgt in targets)


def _check_hard_deny_irreversible_seg(
    seg_clean: str, project_root: Path, conv_id: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Blocca comandi irreversibili (git push/config/remote/delete/alias, exfil, deploy, delete
    critici) prima di --shadow.
    """
    verb, rest = _split_verb_rest(seg_clean)
    if _is_turbo_git_cmd(verb, rest):
        return {
            "decision": "deny",
            "reason_code": "TURBO_GIT_DENIED",
            "reason": (
                "Hard-deny blocks git push, branch -D/--delete --force, tag -d, update-ref -d, "
                "-c/config tampering, and remote add/set-url."
            ),
            "hard_deny": True,
        }
    if verb in _EXFIL_VERBS:
        return {
            "decision": "deny",
            "reason_code": "TURBO_EXFIL_DENIED",
            "reason": (
                "Hard-deny blocks outbound network/exfil tools (curl/wget/iwr/irm/certutil/"
                "bitsadmin/gh/nc/sftp/rsync/aws/az/gsutil/nslookup)."
            ),
            "hard_deny": True,
        }
    if _is_turbo_deploy_cmd(verb, rest):
        return {
            "decision": "deny",
            "reason_code": "TURBO_DEPLOY_DENIED",
            "reason": "Hard-deny blocks cloud/package deploy commands.",
            "hard_deny": True,
        }
    if _is_out_of_ws_delete(seg_clean, project_root, conv_id=conv_id):
        return {
            "decision": "deny",
            "reason_code": "TURBO_OOW_DELETE_DENIED",
            "reason": "Hard-deny blocks out-of-workspace/system delete.",
            "hard_deny": True,
        }
    if _is_critical_ws_delete(seg_clean, project_root):
        return {
            "decision": "deny",
            "reason_code": "TURBO_WS_DELETE_DENIED",
            "reason": (
                "Hard-deny blocks deletion of critical workspace paths (scripts/, .agents/, "
                "nk_genome/, nk_tracking/)."
            ),
            "hard_deny": True,
        }
    return None


__all__ = [
    "_CSRF_ENV_TOKEN_RE",
    "_DANGEROUS_GIT_CFG_KEY_SUFFIXES",
    "_HARD_DENY_CTX",
    "_LS_ADDR_ENV_PROV",
    "_LS_ADDR_PAT",
    "_LS_ADDR_PS_MUT",
    "_LS_ADDR_TAMPER_RE",
    "_PS_GET_ALL_ENV_RE",
    "_RAW_CSRF_VAR_RE",
    "_RO_EXT_FORBIDDEN_VERBS",
    "_RO_EXT_GIT_BAD_GLOBAL_FLAGS",
    "_RO_EXT_GIT_BAD_GLOBAL_PREFIXES",
    "_RO_EXT_GIT_BAD_SUB_FLAGS",
    "_RO_EXT_GIT_BAD_SUB_PREFIXES",
    "_RO_EXT_GIT_BRANCH_FLAGS",
    "_RO_EXT_GIT_SUBS",
    "_RO_EXT_GIT_TAG_BAD_FLAGS",
    "_RO_EXT_MUT_CALL_SUBS",
    "_RO_EXT_PS_VERBS",
    "_advance_env_wrapper_idx",
    "_append_str_or_list",
    "_check_external_write_always_denied",
    "_check_hard_deny_irreversible_seg",
    "_check_home_brain_write",
    "_check_raw_csrf_env_seg",
    "_check_shell_secret_or_env_dump",
    "_check_turbo_seg_rules",
    "_collect_ro_candidates",
    "_eval_shell_seg_policy",
    "_expand_delete_targets",
    "_extract_delete_target_from_tok",
    "_find_git_subcmd",
    "_has_dangerous_git_config_override",
    "_has_reparse_in_gemini_path",
    "_has_sensitive_read_text",
    "_has_short_flag",
    "_has_unquoted_ps_grouping",
    "_has_unsafe_delete_raw_target",
    "_home_brain_root",
    "_home_gemini_root",
    "_home_teamwork_root",
    "_is_active_conv_id",
    "_is_allowed_external_root_or_gemini",
    "_is_allowed_gemini_write_path",
    "_is_allowed_teamwork_write",
    "_is_always_denied_external_path",
    "_is_authorized_brain_rel_write",
    "_is_blocked_git_branch",
    "_is_blocked_git_config_sub",
    "_is_blocked_git_update_ref",
    "_is_critical_ws_delete",
    "_is_critical_ws_delete_target",
    "_is_d4_holdout_filename",
    "_is_dangerous_git_cfg_kv",
    "_is_env_wrap_verb",
    "_is_extended_deploy_cmd",
    "_is_gemini_config_cand",
    "_is_git_cfg_mut_flags",
    "_is_holdout_cand_parts",
    "_is_out_of_ws_delete",
    "_is_ps_del_path_flag",
    "_is_safe_ro_ext_segment",
    "_is_safe_ro_external_cmd",
    "_is_safe_ro_git_seg",
    "_is_safe_ro_git_sub_args",
    "_is_sensitive_parent_dir",
    "_is_shell_env_dump_seg",
    "_is_shell_ex06_target",
    "_is_temp_or_workspace_path",
    "_is_turbo_deploy_cmd",
    "_is_turbo_git_cmd",
    "_is_turbo_git_sub",
    "_is_turbo_platform_cmd",
    "_is_unsafe_delete_target",
    "_maybe_record_hard_deny",
    "_record_hard_deny_event",
    "_resolve_shell_policy_ctx",
    "_split_ps_flag_kv",
    "_split_verb_rest",
    "_step_git_global_tok",
    "check_readonly_tool_confidentiality",
    "check_shell_confidentiality_and_turbo",
    "is_nk_hooks_write_target",
    "is_out_of_workspace_write_denied",
    "is_sensitive_read_target",
]
