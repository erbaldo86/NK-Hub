# -*- coding: utf-8 -*-
"""Guardia pure-stdlib (-S) per confidenzialita EX-06/holdout/.gemini, nk_hooks, provenienza brain e policy Turbo."""

from __future__ import annotations

import contextvars
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.host_adapter import (
    resolve_host_brain_dir,
    resolve_host_config_root,
    resolve_host_teamwork_dir,
)
from _internal.nk_hook_gate import _RETRY_WINERRORS, _WORKSPACE_ROOT, _env_flag_takes_value, _is_env_assign_tok, _is_safe_conv_id, _is_shell_meta_tok  # noqa: F401
from _internal.nk_hook_gate.constants import (  # noqa: F401
    _CMD_DELETE_VERBS, _CMD_WORD_WRITE_RE, _CRITICAL_WS_DELETE_DIRS, _CRITICAL_WS_DELETE_FILES, _D4_LOCK_NAMES, _D4_SENSITIVE_PARTS,
    _D4_SENSITIVE_PATH_RE, _DANGEROUS_GIT_CFG_KEYS, _DANGEROUS_GIT_CFG_PREFIXES, _DELETE_VERBS, _DEPLOY_VERBS,
    _DESTRUCTIVE_GIT_RE, _DYNAMIC_PS_EXEC_RE,
    _ENV_ASSIGN_RE, _ENV_EXPAND_RE, _ENV_WRAPPER_VAL_FLAGS, _EXFIL_VERBS, _FILTER_SENSITIVE_HINTS,
    _GEMINI_CONFIG_RE, _GIT_BLOCKED_GLOBAL_FLAGS, _GIT_BLOCKED_GLOBAL_PREFIXES, _GIT_CFG_MUT_FLAGS,
    _GIT_CFG_RO_FLAGS, _GIT_CFG_VAL_FLAGS, _GIT_VAL_FLAGS, _HOLDOUT_PATH_RE, _PS_CALL_WRITE_RE, _QUERY_PATH_HINT_RE,
    _RO_BUILTIN_SKILL_TOOLS, _RO_FILTER_KEYS, _RO_PATH_KEYS, _RO_QUERY_KEYS, _SYSTEM_WIN_TOP_DIRS,
    _expand_sensitive_path, _is_brain_subpath_allowed, _is_teamwork_subpath_allowed, _lookup_env_placeholder,
    _lookup_home_or_la, _strip_quotes, is_allowed_gemini_ro_cand, is_protected_temp_runtime_dir,
    is_ro_gemini_allowlisted_str,
)
from _internal.nk_hook_gate.json_io import _get_hooks_temp_dir_str, _is_path_reparse_point, _is_path_reparse_str, _log_shadow_decision, _resolve_conv_id  # noqa: F401
from _internal.nk_hook_gate.orch_tree_state import (  # noqa: F401
    _is_brain_logs_subpath, _is_valid_subagent_sender_line, _read_subagent_head_bytes, _verify_parent_brain_provenance,
)
from _internal.nk_hook_gate.path_safety import (  # noqa: F401
    _canonical_path, _cmd_mentions_protected_local_appdata, _is_protected_local_appdata_nk_path,
    _is_valid_staging_path, _resolve_effective_hub_root, _resolve_target_path,
)
from _internal.nk_hook_gate.ro_security_rules import (
    has_dangerous_exec_env_override, has_shell_csrf_bypass, has_shell_ls_addr_tamper,
    is_extended_env_dump_words, is_safe_ro_git_tag_args, matches_long_flag_prefix, strip_shell_redir_tokens,
)


def _record_hard_deny_event(*_args: Any, **_kwargs: Any) -> None:
    return None


_HARD_DENY_CTX: contextvars.ContextVar[Optional[tuple[str, str]]] = contextvars.ContextVar("nk_hard_deny_ctx", default=None)

_CSRF_ENV_TOKEN_RE = re.compile(r"\bantigravity_csrf_token\b", re.IGNORECASE)
_RAW_CSRF_VAR_RE = re.compile(
    r"(?:%antigravity_csrf_token%|\$\{?antigravity_csrf_token\b|\benv:[^\s;|&\"']*csrf|\bgetenvironmentvariable(?:\s*\.\s*invoke)?\s*\([^)]*(?:csrf|\+))",
    re.IGNORECASE,
)
_LS_ADDR_PAT = r"ANTIGRAVITY_LS_ADDRESS"
_LS_ADDR_ENV_PROV = r"(?:(?<!\$)(?<!\$\{)\bEnv:|(?:Microsoft\.PowerShell\.Core[\\/])?Environment::)"
_LS_ADDR_PS_MUT = r"(?:(?:Set|New|Clear|Remove|Copy|Move|Rename)-Item(?:Property)?|(?:Set|Add|Clear)-Content|Out-File|si|ni|ri|cli|cpi|mi|sc|ac|del|rm|erase|rd)"
_LS_ADDR_TAMPER_RE = re.compile(
    rf"(?:\$\{{?env:{_LS_ADDR_PAT}\}}?\s*=|(?:^|[\s;|&({{\"']){_LS_ADDR_PAT}=\S*"
    rf"|\b(?:set(?![-])(?:\s+/[ap])?|export)\b[^\n\r;|&]*?(?:^|[\s\"']){_LS_ADDR_PAT}\s*="
    rf"|\b{_LS_ADDR_PS_MUT}\b(?=[^\n\r;|&}}]*\b{_LS_ADDR_PAT}\b)(?=[^\n\r;|&}}]*{_LS_ADDR_ENV_PROV})"
    rf"|\bSetEnvironmentVariable(?:\s*\.\s*Invoke)?\s*\([^\n\r;]*{_LS_ADDR_PAT}"
    rf"|\bsetx(?:\.exe)?\b[^\n\r;|&]*\b{_LS_ADDR_PAT}\b)",
    re.IGNORECASE,
)
_PS_GET_ALL_ENV_RE = re.compile(r"\bGetEnvironmentVariables(?:\s*\.\s*Invoke)?\s*\(", re.IGNORECASE)
_RO_EXT_GIT_SUBS = frozenset((
    "status", "log", "diff", "show", "ls-files", "ls-tree", "grep", "rev-parse", "rev-list",
    "describe", "shortlog", "blame", "cat-file", "diff-tree", "diff-index", "diff-files",
    "name-rev", "merge-base", "for-each-ref", "show-ref", "branch", "tag", "remote",
))
_RO_EXT_GIT_BRANCH_FLAGS = frozenset((
    "-a", "--all", "-r", "--remotes", "-l", "--list", "-v", "-vv", "--verbose",
    "--show-current", "--merged", "--no-merged", "--contains", "--no-contains",
    "--points-at", "--sort", "--format", "--color", "--no-color", "--abbrev", "--no-abbrev", "-q", "--quiet",
))
_RO_EXT_GIT_TAG_BAD_FLAGS = frozenset(("-d", "--delete", "-f", "--force", "-a", "--annotate", "-s", "--sign", "-m", "--message", "-u", "--local-user", "-F", "--file"))
_RO_EXT_GIT_BAD_SUB_FLAGS = frozenset(("--output", "--ext-diff", "--textconv", "--open-files-in-pager", "--exec", "--upload-pack", "--receive-pack"))
_RO_EXT_GIT_BAD_SUB_PREFIXES = ("--output=", "--ext-diff=", "--textconv=", "--open-files-in-pager=", "--exec=", "--upload-pack=", "--receive-pack=")
_RO_EXT_GIT_BAD_GLOBAL_FLAGS = frozenset(("--config-env", "--exec-path", "--upload-pack", "--html-path", "--man-path", "--info-path", "--git-dir", "--work-tree", "--attr-source"))
_RO_EXT_GIT_BAD_GLOBAL_PREFIXES = ("--config-env=", "--exec-path=", "--upload-pack=", "--config=", "--git-dir=", "--work-tree=", "--attr-source=")
_RO_EXT_PS_VERBS = frozenset((
    "get-childitem", "gci", "dir", "ls", "get-content", "gc", "cat", "type", "select-string", "sls",
    "select-object", "select", "where-object", "where", "?", "measure-object", "measure",
    "sort-object", "sort", "format-table", "ft", "format-list", "fl", "out-string",
    "get-item", "gi", "get-itemproperty", "gp", "test-path", "resolve-path", "rvpa",
    "split-path", "join-path", "get-filehash", "get-location", "gl", "pwd", "write-output", "echo",
    "rg", "ripgrep", "grep", "egrep", "fgrep", "findstr", "wc", "head", "tail", "sha256sum", "shasum",
))
_RO_EXT_FORBIDDEN_VERBS = frozenset(("foreach-object", "foreach", "%"))
_RO_EXT_MUT_CALL_SUBS = (
    ".delete(", ".moveto(", ".copyto(", ".openwrite(", ".create(", ".appendtext(", ".writeall",
    "writefilesync", "rmsync", "unlinksync",
)


def _is_active_conv_id(conv_id: Optional[str]) -> bool:
    return bool(conv_id and not conv_id.startswith("default_"))


def _home_gemini_root() -> Path:
    return _canonical_path(resolve_host_config_root())


def _home_brain_root() -> Path:
    return _canonical_path(resolve_host_brain_dir())


def _home_teamwork_root() -> Path:
    return _canonical_path(resolve_host_teamwork_dir())


def _has_reparse_in_gemini_path(cand: Path) -> bool:
    """True se cand o un suo antenato sotto ~/.gemini/ (inclusa .gemini) e un symlink o reparse point."""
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


def _is_brain_subpath_denied(sub_parts: List[str], under_home: bool, conv_id: Optional[str]) -> bool:
    return not _is_brain_subpath_allowed(sub_parts, under_home, conv_id)


def _is_gemini_config_cand(cand: Path, conv_id: Optional[str] = None, *, allow_builtin_skills: bool = False) -> bool:
    if _has_reparse_in_gemini_path(cand):
        return True
    cand_c, home_gem = _canonical_path(cand), _home_gemini_root()
    parts_low = [p.lower().rstrip(". ") for p in cand_c.parts]
    if ".gemini" not in parts_low:
        return False
    sub_parts = parts_low[parts_low.index(".gemini") + 1 :]
    return not is_allowed_gemini_ro_cand(sub_parts, (cand_c == home_gem or home_gem in cand_c.parents), conv_id, allow_builtin_skills, cand_c)


def _is_sensitive_parent_dir(cand: Path, parts_low: List[str]) -> bool:
    if (parts_low and parts_low[-1] == "nk_tracking") or (len(parts_low) >= 2 and parts_low[-2:] == ["appdata", "local"]):
        return True
    return _canonical_path(cand) in (_canonical_path(_lookup_env_placeholder("HOME")), _canonical_path(_lookup_env_placeholder("LOCALAPPDATA")))


def _is_d4_holdout_filename(name_low: str) -> bool:
    return name_low in _D4_LOCK_NAMES or name_low.startswith(".env.") or name_low.endswith((".key", ".pem"))


def _is_holdout_cand_parts(cand: Path, parts_low: List[str]) -> bool:
    name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")
    if "oracle_holdout" in parts_low or _is_d4_holdout_filename(name_low) or _D4_SENSITIVE_PARTS.intersection(parts_low):
        return True
    return any(parts_low[i] == "tests" and parts_low[i + 1] == "holdout" for i in range(len(parts_low) - 1))


def _has_sensitive_read_text(raw_s: str, *, allow_builtin_skills: bool = False) -> bool:
    norm = raw_s.replace("\\", "/")
    if _cmd_mentions_protected_local_appdata(raw_s) or _HOLDOUT_PATH_RE.search(norm) or _D4_SENSITIVE_PATH_RE.search(norm):
        return True
    return False if (allow_builtin_skills and is_ro_gemini_allowlisted_str(norm)) else bool(_GEMINI_CONFIG_RE.search(norm))


def is_sensitive_read_target(raw_path: str, project_root: Path, conv_id: Optional[str] = None, *, allow_builtin_skills: bool = False) -> bool:
    """True per EX-06, oracle_holdout/tests/holdout, dir padre sensibili, D4 o ~/.gemini fuori allowlist RO."""
    if not (raw_s := _strip_quotes(str(raw_path or ""))):
        return False
    if _has_sensitive_read_text(raw_s, allow_builtin_skills=allow_builtin_skills):
        return True
    cand = _resolve_target_path(_expand_sensitive_path(raw_s), project_root)
    if _D4_SENSITIVE_PATH_RE.search(cand.as_posix()) or _is_protected_local_appdata_nk_path(cand) or _is_gemini_config_cand(cand, conv_id=conv_id, allow_builtin_skills=allow_builtin_skills):
        return True
    parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    return _is_sensitive_parent_dir(cand, parts_low) or _is_holdout_cand_parts(cand, parts_low)


def _append_str_or_list(args: Dict[str, Any], keys: tuple[str, ...], dest: List[str]) -> None:
    for k in keys:
        val = args.get(k)
        if isinstance(val, str) and val.strip():
            dest.append(val)
        elif isinstance(val, list):
            dest.extend(str(x) for x in val if isinstance(x, str) and x.strip())


def _collect_ro_candidates(args: Dict[str, Any]) -> tuple[List[str], List[str]]:
    cands, filters = [], []
    _append_str_or_list(args, _RO_PATH_KEYS, cands)
    _append_str_or_list(args, _RO_FILTER_KEYS, filters)
    for k in _RO_QUERY_KEYS:
        if isinstance(qval := args.get(k), str) and qval.strip() and _QUERY_PATH_HINT_RE.search(qval):
            cands.append(qval)
    return cands, filters


def check_readonly_tool_confidentiality(tool_name: str, args: Dict[str, Any], project_root: Path, conv_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Blocca letture su target EX-06, holdout, dir padre, D4 o ~/.gemini fuori allowlist RO."""
    if not isinstance(args, dict):
        return None
    allow_bs = str(tool_name or "").strip().lower() in _RO_BUILTIN_SKILL_TOOLS
    cands, filters = _collect_ro_candidates(args)
    if any(is_sensitive_read_target(item, project_root, conv_id=conv_id, allow_builtin_skills=allow_bs) for item in cands):
        return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Read access to protected EX-06, holdout, or ~/.gemini config target is denied."}
    for flt in filters:
        flt_low = flt.replace("\\", "/").lower()
        if any(h in flt_low for h in _FILTER_SENSITIVE_HINTS) or is_sensitive_read_target(flt, project_root, conv_id=conv_id):
            return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Filter/pattern targeting protected EX-06, holdout, or ~/.gemini target is denied."}
    return None


def is_nk_hooks_write_target(cand: Path) -> bool:
    """True se cand punta a nk_hooks, nk_parallel o nk_mission_hub in %TEMP%."""
    return is_protected_temp_runtime_dir(_canonical_path(cand), cand.parts)


def _is_authorized_brain_rel_write(brain_root: Path, conv_id: str, rel_parts: tuple[str, ...]) -> bool:
    if not _is_active_conv_id(conv_id) or not rel_parts:
        return False
    if rel_parts[0].lower() == conv_id.lower():
        return True
    return len(rel_parts) >= 2 and rel_parts[1].lower() == "scratch" and _verify_parent_brain_provenance(brain_root, conv_id, rel_parts[0])


def _is_temp_or_workspace_path(cand_c: Path, project_root: Path, *, raw_cand: Optional[Path] = None) -> bool:
    from _internal.nk_hook_gate.path_safety import _is_hub_sibling_cabina_target, _is_temp_root_path

    base_roots = (_resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT))
    return _is_temp_root_path(cand_c) or _is_valid_staging_path(cand_c, project_root) or _is_hub_sibling_cabina_target(cand_c, project_root, raw_cand=raw_cand) or any(cand_c == br or br in cand_c.parents for br in base_roots)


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
    return (brain_den is None) if in_brain else _is_allowed_teamwork_write(cand_c)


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


def _is_allowed_external_root_or_gemini(cand_c: Path, project_root: Path, conv_id: str, *, raw_cand: Optional[Path] = None) -> bool:
    return _is_temp_or_workspace_path(cand_c, project_root, raw_cand=raw_cand) or _is_allowed_gemini_write_path(cand_c, conv_id)


def is_out_of_workspace_write_denied(cand: Path, project_root: Path, conv_id: str, strict_external: bool) -> Optional[Dict[str, Any]]:
    """Blocca scritture sistema/config/brain sempre e confina i path esterni quando strict_external=True."""
    cand_c = _canonical_path(cand)
    if always_den := _check_external_write_always_denied(cand, cand_c, conv_id):
        return always_den
    if not strict_external or _is_allowed_external_root_or_gemini(cand_c, project_root, conv_id, raw_cand=cand):
        return None
    return {"decision": "deny", "reason_code": "EXTERNAL_WRITE_DENIED", "reason": "Strict external write policy denies writes outside workspace, %TEMP%, brain/<conv_id>/, scratch/teamwork/<run_id>/, or Locale/*/.staging/."}


def _is_shell_ex06_target(seg_clean: str) -> bool:
    norm = seg_clean.replace("\\", "/")
    return bool(_cmd_mentions_protected_local_appdata(seg_clean) or _HOLDOUT_PATH_RE.search(norm) or _GEMINI_CONFIG_RE.search(norm))


def _is_shell_env_dump_seg(seg_clean: str) -> bool:
    """Blocca dump completi env/printenv/set/export/declare/compgen/awk ENVIRON preservando Get-ChildItem Env:."""
    if _PS_GET_ALL_ENV_RE.search(seg_clean):
        return True
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _tokenize_shell_tokens

    raw_words = [u for _, u, _ in (_tokenize_shell_tokens(seg_clean) or [])]
    words = strip_shell_redir_tokens(raw_words)
    if not words:
        return False
    lead_i = 0
    while lead_i < len(words) and (_is_shell_meta_tok(words[lead_i]) or _is_env_assign_tok(words[lead_i])):
        lead_i += 1
    if lead_i < len(words) and _is_env_wrap_verb(words[lead_i], _norm_cmd_verb):
        if _advance_env_wrapper_idx(words, lead_i, _norm_cmd_verb) >= len(words):
            return True
    adv_i = _advance_env_wrapper_idx(words, 0, _norm_cmd_verb)
    verb = _norm_cmd_verb(words[adv_i]) if adv_i < len(words) else ""
    verb = verb[:-4] if verb.endswith((".cmd", ".bat")) else verb
    rest = words[adv_i + 1 :] if adv_i < len(words) else []
    if verb == "printenv":
        return True
    if verb == "export":
        return (not rest) or any(w.startswith("-") and "p" in w[1:] for w in rest)
    if is_extended_env_dump_words(verb, rest, seg_clean):
        return True
    if verb == "set":
        return (not rest) or (len(rest) == 1 and "=" not in rest[0] and not rest[0].startswith("-"))
    return False


def _check_shell_secret_or_env_dump(seg_clean: str) -> Optional[Dict[str, Any]]:
    """Blocca tamper LS_ADDRESS, accesso CSRF token, env git/rg pericolosi e dump env (preserva Get-ChildItem Env:)."""
    if _LS_ADDR_TAMPER_RE.search(seg_clean) or has_shell_ls_addr_tamper(seg_clean):
        return {"decision": "deny", "reason_code": "LS_ADDRESS_TAMPER_DENIED", "reason": "Hard-deny blocks tampering with ANTIGRAVITY_LS_ADDRESS.", "hard_deny": True}
    if _CSRF_ENV_TOKEN_RE.search(seg_clean) or _RAW_CSRF_VAR_RE.search(seg_clean) or has_shell_csrf_bypass(seg_clean):
        return {"decision": "deny", "reason_code": "CSRF_TOKEN_ACCESS_DENIED", "reason": "Hard-deny blocks reading or writing ANTIGRAVITY_CSRF_TOKEN.", "hard_deny": True}
    if has_dangerous_exec_env_override(seg_clean):
        return {"decision": "deny", "reason_code": "TURBO_GIT_DENIED", "reason": "Hard-deny blocks dangerous Git/ripgrep execution environment overrides.", "hard_deny": True}
    if _is_shell_env_dump_seg(seg_clean):
        return {"decision": "deny", "reason_code": "ENV_DUMP_DENIED", "reason": "Hard-deny blocks full environment dumps (env/printenv/set/export/declare/compgen/GetEnvironmentVariables).", "hard_deny": True}
    return None


def _eval_shell_seg_policy(seg_clean: str, project_root: Path, policy_mode: str, log_shadow_fn: Any, resolve_cid_fn: Any, conv_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if sec_den := _check_shell_secret_or_env_dump(seg_clean):
        return sec_den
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
    return _resolve_conv_id(eff_cid, {}), eff_tool, (os.environ.get("NK_POLICY_MODE", "enforce").strip().lower() or "enforce")


def _maybe_record_hard_deny(den: Dict[str, Any], resolved_cid: str, eff_tool: str, cmd_deobf: str) -> Dict[str, Any]:
    if den.get("hard_deny"):
        _record_hard_deny_event(resolved_cid, eff_tool, den["reason"], str(den.get("reason_code") or ""), cmd_deobf)
    return den


def _check_raw_csrf_env_seg(seg: str) -> Optional[Dict[str, Any]]:
    if _LS_ADDR_TAMPER_RE.search(seg) or has_shell_ls_addr_tamper(seg):
        return {"decision": "deny", "reason_code": "LS_ADDRESS_TAMPER_DENIED", "reason": "Hard-deny blocks tampering with ANTIGRAVITY_LS_ADDRESS.", "hard_deny": True}
    if _RAW_CSRF_VAR_RE.search(seg) or has_shell_csrf_bypass(seg):
        return {"decision": "deny", "reason_code": "CSRF_TOKEN_ACCESS_DENIED", "reason": "Hard-deny blocks reading or writing ANTIGRAVITY_CSRF_TOKEN.", "hard_deny": True}
    seg_low = seg.lower()
    if ("env:" in seg_low or "environment::" in seg_low) and _CSRF_ENV_TOKEN_RE.search(seg):
        return {"decision": "deny", "reason_code": "CSRF_TOKEN_ACCESS_DENIED", "reason": "Hard-deny blocks reading or writing ANTIGRAVITY_CSRF_TOKEN.", "hard_deny": True}
    return None


def check_shell_confidentiality_and_turbo(cmd_deobf: str, project_root: Path, *, conv_id: Optional[str] = None, tool_name: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Applica confidenzialita read/shell, CSRF/LS_ADDRESS/env-dump, hard-deny irreversibili e blocchi Turbo."""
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
            seg_clean = _strip_readonly_search_patterns(_mask_balanced_prompt_payloads(cmd_deobf, seg))
            if den := _eval_shell_seg_policy(seg_clean, project_root, policy_mode, _log_shadow_decision, _resolve_conv_id, conv_id=resolved_cid):
                return _maybe_record_hard_deny(den, resolved_cid, eff_tool, cmd_deobf)
    return None


def _is_env_wrap_verb(tok: str, norm_fn: Any) -> bool:
    v = norm_fn(tok)
    return (v[:-4] if v.endswith((".cmd", ".bat")) else v) == "env"


def _advance_env_wrapper_idx(words: List[str], idx: int, norm_fn: Any) -> int:
    n = len(words)
    while 0 <= idx < n and (_is_shell_meta_tok(words[idx]) or _is_env_wrap_verb(words[idx], norm_fn) or _is_env_assign_tok(words[idx])):
        if _is_env_wrap_verb(words[idx], norm_fn):
            idx += 1
            while 0 <= idx < n:
                wl = words[idx].lower()
                if wl == "--":
                    idx += 1
                    break
                if _env_flag_takes_value(wl):
                    idx += 2
                    continue
                if wl.startswith("-") or _is_env_assign_tok(words[idx]):
                    idx += 1
                    continue
                break
            continue
        idx += 1
    return idx


def _split_verb_rest(seg_clean: str) -> tuple[str, List[str]]:
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _tokenize_shell_tokens

    words = [u for _, u, _ in (_tokenize_shell_tokens(seg_clean) or [])]
    idx = _advance_env_wrapper_idx(words, 0, _norm_cmd_verb)
    if idx >= len(words):
        return "", []
    verb = _norm_cmd_verb(words[idx])
    return (verb[:-4] if verb.endswith((".cmd", ".bat")) else verb), words[idx + 1 :]


_DANGEROUS_GIT_CFG_KEY_SUFFIXES = (("merge.", (".driver",)), ("diff.", (".command", ".textconv")), ("man.", (".cmd", ".path")), ("browser.", (".cmd",)))


def _is_dangerous_git_cfg_kv(cfg_val: str) -> bool:
    key = cfg_val.split("=", 1)[0].strip().lower()
    if key in _DANGEROUS_GIT_CFG_KEYS or key.startswith(_DANGEROUS_GIT_CFG_PREFIXES) or key.startswith("protocol."):
        return True
    return any(key.startswith(pfx) and key.endswith(sfxs) for pfx, sfxs in _DANGEROUS_GIT_CFG_KEY_SUFFIXES)


def _step_git_global_tok(rest: List[str], idx: int, n: int) -> Tuple[int, str, bool]:
    tok, tok_low = rest[idx], rest[idx].lower()
    if tok_low in _GIT_BLOCKED_GLOBAL_FLAGS or tok_low.startswith(_GIT_BLOCKED_GLOBAL_PREFIXES):
        return n, "", True
    if tok == "-c" and idx + 1 < n:
        return idx + 2, rest[idx + 1].strip(), False
    if tok.startswith("-c") and len(tok) > 2:
        return idx + 1, tok[2:].strip(), False
    if tok_low in _GIT_VAL_FLAGS and idx + 1 < n:
        return idx + 2, "", False
    return (idx + 1 if tok_low.startswith("-") else -1), "", False


def _has_dangerous_git_config_override(rest: List[str]) -> bool:
    idx, n = 0, len(rest)
    while 0 <= idx < n:
        idx, cfg_val, blocked = _step_git_global_tok(rest, idx, n)
        if blocked or (cfg_val and _is_dangerous_git_cfg_kv(cfg_val)):
            return True
        if idx < 0:
            break
    return False


def _find_git_subcmd(rest: List[str]) -> tuple[str, List[str]]:
    idx, n = 0, len(rest)
    while 0 <= idx < n:
        tok_low = rest[idx].lower()
        if tok_low in _GIT_VAL_FLAGS:
            idx += 2
        elif tok_low.startswith("-"):
            idx += 1
        else:
            return tok_low.rstrip(")}"), rest[idx + 1 :]
    return "", []


def _is_safe_ro_git_sub_args(sub: str, sub_rest: List[str]) -> bool:
    for w in sub_rest:
        wl = w.lower()
        head = wl.split("=", 1)[0]
        if wl in _RO_EXT_GIT_BAD_SUB_FLAGS or head in _RO_EXT_GIT_BAD_SUB_FLAGS or wl.startswith(_RO_EXT_GIT_BAD_SUB_PREFIXES) or matches_long_flag_prefix(head, _RO_EXT_GIT_BAD_SUB_FLAGS):
            return False
        if w.startswith("-") and not w.startswith("--"):
            if "O" in w[1:] or ("o" in w[1:] and sub != "ls-files"):
                return False
    if sub == "branch":
        return all(w.startswith("-") and w.split("=", 1)[0] in _RO_EXT_GIT_BRANCH_FLAGS for w in sub_rest)
    if sub == "tag":
        return is_safe_ro_git_tag_args(sub_rest)
    if sub == "remote":
        non_flags = [w.lower() for w in sub_rest if not w.startswith("-")]
        return not non_flags or non_flags[0] in ("get-url", "show")
    return True


def _is_safe_ro_git_seg(rest: List[str]) -> bool:
    if _has_dangerous_git_config_override(rest):
        return False
    sub, sub_rest = _find_git_subcmd(rest)
    if sub not in _RO_EXT_GIT_SUBS:
        return False
    global_toks = rest[: len(rest) - len(sub_rest) - 1]
    for g in global_toks:
        gl = g.lower()
        g_head = gl.split("=", 1)[0]
        if g == "-c" or (g.startswith("-c") and len(g) > 2) or gl in _RO_EXT_GIT_BAD_GLOBAL_FLAGS or gl.startswith(_RO_EXT_GIT_BAD_GLOBAL_PREFIXES) or matches_long_flag_prefix(g_head, _RO_EXT_GIT_BAD_GLOBAL_FLAGS):
            return False
    return _is_safe_ro_git_sub_args(sub, sub_rest)


def _has_unquoted_ps_grouping(text: str) -> bool:
    in_q = ""
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if in_q:
            if in_q == "'" and ch == "'" and i + 1 < n and text[i + 1] == "'":
                i += 2
                continue
            if in_q == '"' and ch == "`" and i + 1 < n:
                i += 2
                continue
            if ch == in_q:
                in_q = ""
        elif ch in ("'", '"'):
            in_q = ch
        elif ch in ("(", ")", "{", "}"):
            return True
        i += 1
    return False


def _is_safe_ro_ext_segment(seg: str) -> bool:
    from _internal.nk_hook_gate.shell_parser import _extract_archive_targets_segment, _extract_output_flag_targets_segment, _norm_cmd_verb, _tokenize_shell_tokens

    if has_dangerous_exec_env_override(seg) or _extract_output_flag_targets_segment(seg) or _extract_archive_targets_segment(seg):
        return False
    if not (toks := _tokenize_shell_tokens(seg)):
        return False
    words = [u for _, u, _ in toks]
    if _is_env_assign_tok(words[0]) or _is_env_wrap_verb(words[0], _norm_cmd_verb):
        return False
    if any(w.lower() in _RO_EXT_FORBIDDEN_VERBS for w in words):
        return False
    verb, rest = _split_verb_rest(seg)
    if not verb or verb in _RO_EXT_FORBIDDEN_VERBS:
        return False
    if verb == "git":
        return _is_safe_ro_git_seg(rest)
    if verb not in _RO_EXT_PS_VERBS:
        return False
    if verb in ("rg", "ripgrep") and any(w.lower() in ("--pre", "--hostname-bin") or w.lower().startswith(("--pre=", "--hostname-bin=")) for w in rest):
        return False
    seg_low = seg.replace("\\", "/").lower()
    return not (_CMD_WORD_WRITE_RE.search(seg_low) or _PS_CALL_WRITE_RE.search(seg_low))


def _is_safe_ro_external_cmd(cmd: str) -> bool:
    """True solo se l'intera pipeline shell contiene esclusivamente comandi git/PS read-only sicuri."""
    if not cmd or not cmd.strip():
        return False
    from _internal.nk_hook_gate.shell_parser import _extract_redirection_targets, _has_unquoted_ps_backtick_obfuscation, _split_shell_segments, _unwrap_shell_subcommands

    if _has_unquoted_ps_backtick_obfuscation(cmd) or _DYNAMIC_PS_EXEC_RE.search(cmd) or _DESTRUCTIVE_GIT_RE.search(cmd):
        return False
    if _has_unquoted_ps_grouping(cmd) or _extract_redirection_targets(cmd) or _unwrap_shell_subcommands(cmd):
        return False
    cmd_low = cmd.lower()
    if any(sub in cmd_low for sub in _RO_EXT_MUT_CALL_SUBS):
        return False
    segs = _split_shell_segments(cmd)
    return bool(segs) and all(_is_safe_ro_ext_segment(seg) for seg in segs if seg.strip())


def _has_short_flag(sub_flags: List[str], ch: str) -> bool:
    return any(not w.startswith("--") and ch in w[1:] for w in sub_flags)


def _is_blocked_git_branch(sub_flags: List[str], sub_flags_low: set[str]) -> bool:
    has_del = any(matches_long_flag_prefix(w, ("--delete",)) for w in sub_flags_low) or _has_short_flag(sub_flags, "d")
    has_frc = any(matches_long_flag_prefix(w, ("--force",)) for w in sub_flags_low) or _has_short_flag(sub_flags, "f")
    return _has_short_flag(sub_flags, "D") or (has_del and has_frc)


def _is_blocked_git_update_ref(sub_rest: List[str], sub_flags: List[str], sub_flags_low: set[str]) -> bool:
    if any(matches_long_flag_prefix(w, ("--stdin",)) for w in sub_flags_low):
        return True
    if not any(matches_long_flag_prefix(w, ("--delete",)) for w in sub_flags_low) and not _has_short_flag(sub_flags, "d"):
        return False
    return any(w.lower().startswith(("refs/heads/", "refs/tags/")) for w in sub_rest if not w.startswith("-"))


def _is_git_cfg_mut_flags(sub_flags_low: set[str]) -> bool:
    return bool(sub_flags_low & _GIT_CFG_MUT_FLAGS) or any(matches_long_flag_prefix(w, ("--unset", "--unset-all", "--replace-all", "--add", "--edit")) for w in sub_flags_low) or any(w.startswith("-") and not w.startswith("--") and "e" in w[1:] for w in sub_flags_low)


def _is_blocked_git_config_sub(sub_rest: List[str], sub_flags_low: set[str]) -> bool:
    if any(matches_long_flag_prefix(w, ("--global", "--system")) for w in sub_flags_low):
        return True
    is_mut = _is_git_cfg_mut_flags(sub_flags_low)
    if bool(sub_flags_low & _GIT_CFG_RO_FLAGS) and not is_mut:
        return False
    pos: List[str] = []
    i, n = 0, len(sub_rest)
    while 0 <= i < n:
        wl = sub_rest[i].lower()
        if wl in _GIT_CFG_VAL_FLAGS:
            i += 2
            continue
        if not wl.startswith("-"):
            pos.append(wl)
        i += 1
    if is_mut or len(pos) >= 2:
        return True
    return any(p in _DANGEROUS_GIT_CFG_KEYS or p.startswith(_DANGEROUS_GIT_CFG_PREFIXES) or p.startswith("protocol.") for p in pos) and "=" in "".join(pos)


def _is_turbo_git_sub(sub: str, sub_rest: List[str], sub_flags: List[str], sub_flags_low: set[str]) -> bool:
    if sub == "branch":
        return _is_blocked_git_branch(sub_flags, sub_flags_low)
    if sub == "tag":
        return any(matches_long_flag_prefix(w, ("--delete",)) for w in sub_flags_low) or _has_short_flag(sub_flags, "d")
    if sub == "update-ref":
        return _is_blocked_git_update_ref(sub_rest, sub_flags, sub_flags_low)
    if sub == "remote":
        return next((w.lower() for w in sub_rest if not w.startswith("-")), "") in ("add", "set-url", "remove", "rm", "rename")
    return _is_blocked_git_config_sub(sub_rest, sub_flags_low) if sub == "config" else False


def _is_turbo_git_cmd(verb: str, rest: List[str]) -> bool:
    if verb != "git":
        return False
    if _has_dangerous_git_config_override(rest):
        return True
    sub, sub_rest = _find_git_subcmd(rest)
    if not sub:
        return False
    if sub in ("push", "send-pack"):
        return True
    sub_flags = [w for w in sub_rest if w.startswith("-")]
    return _is_turbo_git_sub(sub, sub_rest, sub_flags, {w.lower() for w in sub_flags})


def _is_extended_deploy_cmd(verb: str, first_arg: str, args_low: List[str]) -> bool:
    if verb in ("npx", "pnpm", "bunx") and any(a in ("wrangler", "firebase") for a in args_low[:2]) and "deploy" in args_low[:4]:
        return True
    return (verb == "docker" and first_arg == "push") or ("twine" in (verb, first_arg) and "upload" in args_low[:4])


def _is_turbo_deploy_cmd(verb: str, rest: List[str]) -> bool:
    args_low = [w.lower() for w in rest if not w.startswith("-")]
    first_arg = args_low[0] if args_low else ""
    if verb in _DEPLOY_VERBS or (verb in ("firebase", "wrangler", "cf") and first_arg == "deploy") or (verb == "npm" and first_arg == "publish"):
        return True
    return _is_extended_deploy_cmd(verb, first_arg, args_low)


def _is_turbo_platform_cmd(verb: str, rest: List[str]) -> bool:
    is_runner = any((b := os.path.basename(w.replace("\\", "/")).lower()) in ("platform_runner.py", "platform_runner") or b.endswith(".platform_runner") for w in (verb, *rest))
    return is_runner and any(wl == "--cmd" or wl.startswith("--cmd=") for wl in (r.lower() for r in rest))


def _split_ps_flag_kv(w_low: str) -> tuple[str, str, str]:
    colon, eq = w_low.find(":"), w_low.find("=")
    if colon == -1 and eq == -1:
        return w_low, "", ""
    sep = ":" if (colon != -1 and (eq == -1 or colon < eq)) else "="
    return w_low.partition(sep)


def _is_ps_recurse_flag(w_low: str) -> bool:
    flag_nm, sep, flag_val = _split_ps_flag_kv(w_low)
    if flag_nm == "-r" or (flag_nm.startswith("-rec") and "-recurse".startswith(flag_nm)):
        return (flag_val not in ("$false", "false", "0")) if sep else True
    return False


def _is_ps_del_path_flag(flag_nm: str) -> bool:
    return flag_nm in ("-p", "-lp") or (flag_nm.startswith("-p") and "-path".startswith(flag_nm)) or (flag_nm.startswith("-l") and "-literalpath".startswith(flag_nm))


def _is_recursive_delete_cmd(verb: str, rest_low: List[str]) -> bool:
    if verb == "rm":
        return any(w.startswith("-") and ("r" in w or w == "--recursive") for w in rest_low)
    return any(_is_ps_recurse_flag(w) for w in rest_low) if verb in ("remove-item", "ri") else verb in _CMD_DELETE_VERBS


def _extract_delete_target_from_tok(tok: str, verb: str) -> Optional[str]:
    tl = tok.lower()
    flag_nm, sep, _ = _split_ps_flag_kv(tl)
    if sep and _is_ps_del_path_flag(flag_nm):
        return tok.partition(sep)[2]
    if tok.startswith("-") or (verb in _CMD_DELETE_VERBS and len(tok) >= 2 and tok.startswith("/") and tok[1:].split(":", 1)[0].isalpha() and len(tok) <= 4):
        return None
    return tok


def _has_unsafe_delete_raw_target(tgt: str, expanded: str) -> bool:
    if tgt in ("/", "~", "\\") or "%" in expanded or "$" in expanded:
        return True
    return ".." in expanded.replace("\\", "/").split("/") or _has_reparse_in_gemini_path(Path(expanded))


def _is_unsafe_delete_target(tgt: str, project_root: Path, conv_id: Optional[str] = None) -> bool:
    expanded = _expand_sensitive_path(tgt)
    if _has_unsafe_delete_raw_target(tgt, expanded):
        return True
    cand_c = _resolve_target_path(expanded, project_root)
    return _is_always_denied_external_path(cand_c, conv_id=conv_id) is not None or not _is_allowed_external_root_or_gemini(cand_c, project_root, str(conv_id or ""))


def _is_critical_ws_delete_target(tgt: str, project_root: Path) -> bool:
    cand_c = _canonical_path(_resolve_target_path(_expand_sensitive_path(tgt), project_root))
    if _is_valid_staging_path(cand_c, project_root):
        return False
    for br in (_resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT)):
        if cand_c == br:
            return True
        if br in cand_c.parents:
            rel_low = [p.lower().rstrip(". ") for p in cand_c.relative_to(br).parts]
            if any(p in _CRITICAL_WS_DELETE_DIRS for p in rel_low) or cand_c.name.lower().split(":", 1)[0].rstrip(". ") in _CRITICAL_WS_DELETE_FILES:
                return True
    return False


def _expand_delete_targets(rest: List[str], verb: str) -> List[str]:
    out: List[str] = []
    for tok in rest:
        if (c := _extract_delete_target_from_tok(tok, verb)) is not None and c.strip():
            parts = [p.strip() for p in c.split(",") if p.strip()] if (verb in ("remove-item", "ri") and "," in c) else [c.strip()]
            out.extend(parts)
    return out


def _is_out_of_ws_delete(seg_clean: str, project_root: Path, conv_id: Optional[str] = None) -> bool:
    verb, rest = _split_verb_rest(seg_clean)
    if not verb or verb not in _DELETE_VERBS:
        return False
    targets = _expand_delete_targets(rest, verb)
    return (not targets) or any(_is_unsafe_delete_target(tgt, project_root, conv_id=conv_id) for tgt in targets)


def _is_critical_ws_delete(seg_clean: str, project_root: Path) -> bool:
    verb, rest = _split_verb_rest(seg_clean)
    if not verb or verb not in _DELETE_VERBS:
        return False
    targets = _expand_delete_targets(rest, verb)
    return any(_is_critical_ws_delete_target(tgt, project_root) for tgt in targets)


def _check_hard_deny_irreversible_seg(seg_clean: str, project_root: Path, conv_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Blocca comandi irreversibili (git push/config/remote/delete/alias, exfil, deploy, delete critici) prima di --shadow."""
    verb, rest = _split_verb_rest(seg_clean)
    if _is_turbo_git_cmd(verb, rest):
        return {"decision": "deny", "reason_code": "TURBO_GIT_DENIED", "reason": "Hard-deny blocks git push, branch -D/--delete --force, tag -d, update-ref -d, -c/config tampering, and remote add/set-url.", "hard_deny": True}
    if verb in _EXFIL_VERBS:
        return {"decision": "deny", "reason_code": "TURBO_EXFIL_DENIED", "reason": "Hard-deny blocks outbound network/exfil tools (curl/wget/iwr/irm/certutil/bitsadmin/gh/nc/sftp/rsync/aws/az/gsutil/nslookup).", "hard_deny": True}
    if _is_turbo_deploy_cmd(verb, rest):
        return {"decision": "deny", "reason_code": "TURBO_DEPLOY_DENIED", "reason": "Hard-deny blocks cloud/package deploy commands.", "hard_deny": True}
    if _is_out_of_ws_delete(seg_clean, project_root, conv_id=conv_id):
        return {"decision": "deny", "reason_code": "TURBO_OOW_DELETE_DENIED", "reason": "Hard-deny blocks out-of-workspace/system delete.", "hard_deny": True}
    if _is_critical_ws_delete(seg_clean, project_root):
        return {"decision": "deny", "reason_code": "TURBO_WS_DELETE_DENIED", "reason": "Hard-deny blocks deletion of critical workspace paths (scripts/, .agents/, nk_genome/, nk_tracking/).", "hard_deny": True}
    return None


def _check_turbo_seg_rules(seg_clean: str, project_root: Path) -> Optional[Dict[str, Any]]:
    verb, rest = _split_verb_rest(seg_clean)
    if _is_turbo_platform_cmd(verb, rest):
        return {"decision": "deny", "reason_code": "TURBO_PLATFORM_CMD_DENIED", "reason": "Arbitrary platform_runner.py --cmd is blocked; use --pytest-isolated or --help."}
    return None
