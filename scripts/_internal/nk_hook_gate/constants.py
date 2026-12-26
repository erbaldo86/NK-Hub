# [ROLE]: Backward-compatible facade for HookGateV2 constants, regexes, and shell helpers.
"""Costanti, pattern regex compilati, risolutori root e helper shell/cd per HookGateV2."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Optional

from _internal.nk_common import HALLUCINATED_SCRIPT_DENYLIST, NK_LOCK_FILENAMES
from _internal.nk_common.paths import resolve_scripts_dir
from _internal.nk_hook_gate import (
    _DELEGATION_TOOLS,
    _ENV_EXPAND_RE,
    _IS_WIN,
    _READ_ONLY_TOOLS,
    _REPARSE_ATTR_MASK,
    _RETRY_WINERRORS,
    _env_flag_takes_value,
    _expand_sensitive_path,
    _has_exempt_before_hub,
    _is_brain_subpath_allowed,
    _is_env_assign_tok,
    _is_plugin_skill_ro,
    _is_safe_conv_id,
    _is_shell_meta_tok,
    _is_teamwork_subpath_allowed,
    _lookup_env_placeholder,
    _lookup_home_or_la,
    _strip_quotes,
    is_allowed_gemini_ro_cand,
    is_protected_temp_runtime_dir,
    is_ro_gemini_allowlisted_str,
    is_safe_teamwork_run_id,
)
from _internal.nk_hook_gate import (
    _HUB_ROOT as _CORE_HUB_ROOT,
    _SCRIPT_DIR as _CORE_SCRIPT_DIR,
    _WORKSPACE_ROOT as _CORE_WORKSPACE_ROOT,
)
from _internal.nk_hook_gate.constants_patterns import (
    _ACTION_2PC_EQ,
    _ACTION_2PC_FLAGS,
    _ARCHIVE_EXTRACT_RE,
    _AUTH_PY_TOK_RE,
    _AUTH_SCRIPT_NAMES,
    _AUTH_SCRIPT_RE,
    _AUTH_SCRIPT_TOK_RE,
    _CERT_RE,
    _CHAINED_FILE_WRITE_RE,
    _CLI_QUOTE_GUARD_MARKERS,
    _CMD_C_WRAPPER_RE,
    _CMD_DELETE_VERBS,
    _CMD_WORD_WRITE_RE,
    _CMD_WRITE_INDICATORS,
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
    _DYN_IMPORT_REFLECT_RE,
    _DYNAMIC_PS_EXEC_RE,
    _ENCODED_CMD_RE,
    _ENV_ASSIGN_RE,
    _ENV_WRAPPER_VAL_FLAGS,
    _EXFIL_VERBS,
    _FENCED_CODE_BLOCK_RE,
    _FILTER_SENSITIVE_HINTS,
    _FS_PATH_PREFIX_RE,
    _GEMINI_CONFIG_RE,
    _GIT_BLOCKED_GLOBAL_FLAGS,
    _GIT_BLOCKED_GLOBAL_PREFIXES,
    _GIT_BLOCKED_INSPECT_FLAGS,
    _GIT_BLOCKED_INSPECT_PREFIXES,
    _GIT_CFG_MUT_FLAGS,
    _GIT_CFG_RO_FLAGS,
    _GIT_CFG_VAL_FLAGS,
    _GIT_SAFE_GLOBAL_VAL_FLAGS,
    _GIT_SAFE_INSPECT_SUBS,
    _GIT_VAL_FLAGS,
    _GOV_ENV_TAMPER_RE,
    _GOV_ENV_VAR_PAT,
    _HOLDOUT_PATH_RE,
    _IGNORED_CLI_VERBS,
    _MCP_CHROME_DEVTOOLS_TOOLS,
    _MCP_MUTATING_TOOL_RE,
    _MCP_PATH_KEY_SUBSTRINGS,
    _OPEN_TOKEN_RE,
    _OTHER_PROMOTE_EQ,
    _OTHER_PROMOTE_FLAGS,
    _OUTPUT_FLAG_NAMES,
    _PATH_CTOR_TOKEN_RE,
    _PATH_MUTATION_METHOD_RE,
    _PIPE_WRITE_OR_EXEC_VERBS,
    _PROD_DIR_PREFIXES,
    _PROMPT_FLAG_EQ_SCAN_RE,
    _PROMPT_FLAG_SCAN_RE,
    _PROMPT_SHELL_HAZARD_RE,
    _PROTECTED_DIR_CMD_RE,
    _PROTECTED_FILE_EXTS,
    _PROTECTED_PROJECT_SEGMENTS,
    _PROTECTED_ROOT_FILENAMES,
    _PS_CALL_WRITE_RE,
    _PS_COMMAND_WRAPPER_RE,
    _PS_ENV_ALIAS_START_PAT,
    _PS_ENV_MUT_ALIASES,
    _PS_ENV_MUT_CMDLETS,
    _PS_ENV_ORDER_LA,
    _PS_ENV_PROV_PAT,
    _PS_ENV_PSDRIVE_PAT,
    _PS_MUTATING_VAR_CMDLETS,
    _PS_RO_SEARCH_VERBS,
    _PS_SIMPLE_LIT_RE,
    _PY_CM_FLAG_RE,
    _PY_EXE_TOK_RE,
    _PYTEST_CLOUD_DRIVE_MARKERS,
    _PYTEST_ISOLATED_SAFE_RUNNERS,
    _PYTEST_TEMP_SAFE_MARKERS,
    _QBM_MUTATING_VERBS,
    _QBM_READONLY_FLAGS,
    _QBM_VALUE_FLAGS,
    _QUERY_PATH_HINT_RE,
    _READONLY_OPEN_TAIL_RE,
    _READONLY_SEARCH_CASE_VAL_FLAGS,
    _READONLY_SEARCH_VAL_FLAGS,
    _READONLY_SEARCH_VERBS,
    _RO_BUILTIN_SKILL_TOOLS,
    _RO_FILTER_KEYS,
    _RO_PATH_KEYS,
    _RO_QUERY_KEYS,
    _SAFE_CONV_ID_RE,
    _SAFE_DIR_COMPONENTS,
    _SAFE_PS_ENV_ALLOWLIST,
    _SAFE_PS_ENV_ASSIGN_RE,
    _SAFE_PS_VAR_MARKERS,
    _SAFE_ROOT_FILENAMES,
    _SAFE_SI_CMD_START_RE,
    _SAFE_SI_FORBIDDEN_RE,
    _SAFE_SI_QUOTED_ARG_RE,
    _SCRIPTS_PY_TOK_RE,
    _SHELL_CMD_START_RE,
    _SKIP_2PC_FLAGS,
    _STOP_SPOOF_ROLES,
    _STOP_SPOOF_SOURCES,
    _STOP_SPOOF_TYPES,
    _SYSTEM_WIN_TOP_DIRS,
    _TENSOR_LANE_STEPS,
    _TENSOR_RSI_CMD_RE,
    _UNSTAGE_CODE_DIR_CMD_RE,
    _WIN_ENV_PERSIST_RE,
)
from _internal.nk_hook_gate.constants_shell_helpers import (
    _CD_SHELL_VERBS,
    _HERE_STRING_START_RE,
    _PS_CMD_FLAG_RE,
    _PS_CMD_STDIN_RE,
    _PS_COLON_CMD_RE,
    _PS_FILE_FLAG_RE,
    _PS_FLAGS_WITH_ARG,
    _PS_HS_COMMENT_PREV,
    _PS_PATH_VALUE_FLAGS,
    _PS_VALUE_FLAG_ALIASES,
    _PS_VALUE_FLAG_PREFIXES,
    _PS_VALUE_FLAGS,
    _PY_STDIN_CM_FLAG_RE,
    _PY_STDIN_VALUE_FLAGS,
    _PY_STDIN_VERBS,
    _SHELL_SEP_TOKENS,
    _STDIN_SHELL_VERBS,
    _advance_hs_single_q,
    _advance_ps_payload_start,
    _classify_ps_flag_step,
    _collect_ps_arg_tokens,
    _consume_here_string_raw,
    _find_dq_here_string_close,
    _find_here_string_close,
    _find_sq_here_string_close,
    _format_ps_payload_tokens,
    _is_cmd_switch_tok,
    _is_dq_hs_close,
    _is_explicit_ps_cmd_or_file,
    _is_ps_flag_tok,
    _is_ps_value_flag,
    _iter_unquoted_char_positions,
    _iter_unquoted_char_positions_single,
    _iter_unquoted_pipe_rhs,
    _match_here_string_open,
    _rhs_triggers_stdin_verb,
    _seg_has_stdin_exec,
    _shell_verb_from_tokens,
    _skip_env_tok_prefix,
    _skip_ps_hs_comment,
    _skip_shell_verb_prefixes,
    _step_dq_hs_nested_open,
    _step_dq_hs_paren,
    _step_dq_hs_str,
    _step_quoted_scan,
    _step_unquoted_scan,
    _strip_ps_comments_raw,
    _strip_wrapping_quotes,
    extract_ps_command_payload,
    extract_ps_positional_payload,
    has_ps_stdin_flag_tokens,
    has_py_stdin_flag_tokens,
    has_stdin_shell_exec,
)


def __dir__() -> list[str]:
    return sorted(globals())


def __getattr__(name: str) -> Any:
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_SCRIPT_DIR = Path(_CORE_SCRIPT_DIR)
_HUB_ROOT = Path(_CORE_HUB_ROOT)
_WORKSPACE_ROOT = Path(_CORE_WORKSPACE_ROOT)


def pre_command_gate(cmd: str) -> Dict[str, Any]:
    """Blocca qualsiasi comando che invochi uno degli script allucinati nella denylist."""
    cmd_low = (cmd or "").replace("\\", "/").lower()
    for h_script in HALLUCINATED_SCRIPT_DENYLIST:
        if h_script.lower() in cmd_low:
            return {
                "decision": "deny",
                "reason_code": "HALLUCINATED_SCRIPT_BLOCKED",
                "reason": f"Blocked hallucinated script invocation: {h_script}",
            }
    return {}


_WIN32_2PC_CMD_RE = re.compile(r"(?:^|[/\\.])win32_2pc_engine(?:\.py)?$", re.IGNORECASE)
_PROMOTE_VALUE_FLAGS = frozenset(
    (
        "--milestone --repo-root --staging-dir --override-reason --governance-token "
        "--sandbox-report --root --lane-id --parent-lane --base-seq"
    ).split()
)
_PROMOTE_VALUE_EQ = tuple(f + "=" for f in _PROMOTE_VALUE_FLAGS)
_PROMOTE_ACTION_FLAGS = frozenset(
    "--promote-staging --commit-train --consolidate-sublanes --broker-promote-stdin".split()
)
_PROMOTE_ACTION_EQ = (
    "--promote-staging=",
    "--commit-train=",
    "--consolidate-sublanes=",
    "--broker-promote-stdin=",
)
_PROMOTE_IGNORED_VERBS = frozenset(
    "rg ripgrep grep egrep fgrep select-string echo write-output printf".split()
)


def _strip_markdown_code_spans(text: str) -> str:
    """Rimuove blocchi di codice fenced prima della verifica claim."""
    return _FENCED_CODE_BLOCK_RE.sub(" ", text or "")


def _cd_verb_start_and_inline(
    tokens: list[tuple[str, str, bool]], norm_verb_fn: Any, cd_verbs: Any
) -> tuple[int, str, bool]:
    """Individua l'indice comando cd/chdir/Set-Location e l'eventuale path incollato."""
    idx = 0
    while idx < len(tokens) and _is_shell_meta_tok(tokens[idx][1]):
        idx += 1
    if idx >= len(tokens):
        return -1, "", False
    raw_t0 = tokens[idx][1].lstrip("&({$@")
    low_r = raw_t0.lower()
    if low_r.startswith(("cd/d", "chdir/d")):
        cut = 4 if low_r.startswith("cd/d") else 7
        return idx, _strip_wrapping_quotes(raw_t0[cut:].rstrip(")}")), True
    inline_pfxs = ("cd.", "cd\\", 'cd"', "cd'", "chdir.", "chdir\\", 'chdir"', "chdir'")
    if low_r.startswith(inline_pfxs):
        cut = 2 if low_r.startswith("cd") else 5
        return idx, _strip_wrapping_quotes(raw_t0[cut:].rstrip(")}")), True
    matched = norm_verb_fn(_strip_wrapping_quotes(raw_t0).strip("\"'")) in cd_verbs
    return (idx, "", True) if matched else (-1, "", False)


def _extract_cd_arg_token(
    clean_u: str, low: str, was_q: bool, inline_prefixes: tuple[str, ...]
) -> Optional[str]:
    for pfx in inline_prefixes:
        if low.startswith(pfx):
            return _strip_wrapping_quotes(clean_u[len(pfx) :])
    if was_q or not low.startswith("-"):
        trimmed = (
            clean_u[2:] if low.startswith("/d") and not was_q and len(clean_u) > 2 else clean_u
        )
        return _strip_wrapping_quotes(trimmed)
    return None


def extract_cd_target(
    tokens: list[tuple[str, str, bool]],
    norm_verb_fn: Any,
    cd_verbs: Any,
    skip_flags: Any,
    inline_prefixes: tuple[str, ...],
) -> str:
    """Estrae il path target da cd/cd/d/chdir/Set-Location inclusi prefissi incollati."""
    idx, inline_tgt, matched = _cd_verb_start_and_inline(tokens, norm_verb_fn, cd_verbs)
    if not matched or inline_tgt:
        return inline_tgt if matched else ""
    for _, unq, was_q in tokens[idx + 1 :]:
        clean_u = unq if was_q else unq.rstrip(")}")
        low = clean_u.lower()
        if clean_u and (was_q or low not in skip_flags):
            if (found := _extract_cd_arg_token(clean_u, low, was_q, inline_prefixes)) is not None:
                return found
    return ""


def has_win32_2pc_promote_tokens(words: list[str]) -> bool:
    """Riconosce invocazioni reali di win32_2pc_engine con flag di promozione."""
    idx = 1 if len(words) > 1 and words[0] == "&" else 0
    if idx >= len(words):
        return False
    first_verb = words[idx].replace("\\", "/").rsplit("/", 1)[-1].lower()
    if first_verb in _PROMOTE_IGNORED_VERBS:
        return False
    saw_eng, saw_prom, skip_next = False, False, False
    for tok in words[idx:]:
        if skip_next:
            skip_next = False
            continue
        low = tok.replace("\\", "/").lower()
        if low in _PROMOTE_VALUE_FLAGS:
            skip_next = True
            continue
        if not low.startswith(_PROMOTE_VALUE_EQ):
            saw_eng = saw_eng or bool(_WIN32_2PC_CMD_RE.search(low))
            saw_prom = (
                saw_prom or low in _PROMOTE_ACTION_FLAGS or low.startswith(_PROMOTE_ACTION_EQ)
            )
    return saw_eng and saw_prom


__all__ = [
    "HALLUCINATED_SCRIPT_DENYLIST",
    "NK_LOCK_FILENAMES",
    "_ACTION_2PC_EQ",
    "_ACTION_2PC_FLAGS",
    "_ARCHIVE_EXTRACT_RE",
    "_AUTH_PY_TOK_RE",
    "_AUTH_SCRIPT_NAMES",
    "_AUTH_SCRIPT_RE",
    "_AUTH_SCRIPT_TOK_RE",
    "_CD_SHELL_VERBS",
    "_CERT_RE",
    "_CHAINED_FILE_WRITE_RE",
    "_CLI_QUOTE_GUARD_MARKERS",
    "_CMD_C_WRAPPER_RE",
    "_CMD_DELETE_VERBS",
    "_CMD_WORD_WRITE_RE",
    "_CMD_WRITE_INDICATORS",
    "_CRITICAL_WS_DELETE_DIRS",
    "_CRITICAL_WS_DELETE_FILES",
    "_D4_LOCK_NAMES",
    "_D4_SENSITIVE_PARTS",
    "_D4_SENSITIVE_PATH_RE",
    "_DANGEROUS_GIT_CFG_KEYS",
    "_DANGEROUS_GIT_CFG_PREFIXES",
    "_DELEGATION_TOOLS",
    "_DELETE_VERBS",
    "_DEPLOY_VERBS",
    "_DESTRUCTIVE_GIT_RE",
    "_DYNAMIC_PS_EXEC_RE",
    "_DYN_IMPORT_REFLECT_RE",
    "_ENCODED_CMD_RE",
    "_ENV_ASSIGN_RE",
    "_ENV_EXPAND_RE",
    "_ENV_WRAPPER_VAL_FLAGS",
    "_EXFIL_VERBS",
    "_FENCED_CODE_BLOCK_RE",
    "_FILTER_SENSITIVE_HINTS",
    "_FS_PATH_PREFIX_RE",
    "_GEMINI_CONFIG_RE",
    "_GIT_BLOCKED_GLOBAL_FLAGS",
    "_GIT_BLOCKED_GLOBAL_PREFIXES",
    "_GIT_BLOCKED_INSPECT_FLAGS",
    "_GIT_BLOCKED_INSPECT_PREFIXES",
    "_GIT_CFG_MUT_FLAGS",
    "_GIT_CFG_RO_FLAGS",
    "_GIT_CFG_VAL_FLAGS",
    "_GIT_SAFE_GLOBAL_VAL_FLAGS",
    "_GIT_SAFE_INSPECT_SUBS",
    "_GIT_VAL_FLAGS",
    "_GOV_ENV_TAMPER_RE",
    "_GOV_ENV_VAR_PAT",
    "_HERE_STRING_START_RE",
    "_HOLDOUT_PATH_RE",
    "_HUB_ROOT",
    "_IGNORED_CLI_VERBS",
    "_IS_WIN",
    "_MCP_CHROME_DEVTOOLS_TOOLS",
    "_MCP_MUTATING_TOOL_RE",
    "_MCP_PATH_KEY_SUBSTRINGS",
    "_OPEN_TOKEN_RE",
    "_OTHER_PROMOTE_EQ",
    "_OTHER_PROMOTE_FLAGS",
    "_OUTPUT_FLAG_NAMES",
    "_PATH_CTOR_TOKEN_RE",
    "_PATH_MUTATION_METHOD_RE",
    "_PIPE_WRITE_OR_EXEC_VERBS",
    "_PROD_DIR_PREFIXES",
    "_PROMOTE_ACTION_EQ",
    "_PROMOTE_ACTION_FLAGS",
    "_PROMOTE_IGNORED_VERBS",
    "_PROMOTE_VALUE_EQ",
    "_PROMOTE_VALUE_FLAGS",
    "_PROMPT_FLAG_EQ_SCAN_RE",
    "_PROMPT_FLAG_SCAN_RE",
    "_PROMPT_SHELL_HAZARD_RE",
    "_PROTECTED_DIR_CMD_RE",
    "_PROTECTED_FILE_EXTS",
    "_PROTECTED_PROJECT_SEGMENTS",
    "_PROTECTED_ROOT_FILENAMES",
    "_PS_CALL_WRITE_RE",
    "_PS_CMD_FLAG_RE",
    "_PS_CMD_STDIN_RE",
    "_PS_COLON_CMD_RE",
    "_PS_COMMAND_WRAPPER_RE",
    "_PS_ENV_ALIAS_START_PAT",
    "_PS_ENV_MUT_ALIASES",
    "_PS_ENV_MUT_CMDLETS",
    "_PS_ENV_ORDER_LA",
    "_PS_ENV_PROV_PAT",
    "_PS_ENV_PSDRIVE_PAT",
    "_PS_FILE_FLAG_RE",
    "_PS_FLAGS_WITH_ARG",
    "_PS_HS_COMMENT_PREV",
    "_PS_MUTATING_VAR_CMDLETS",
    "_PS_PATH_VALUE_FLAGS",
    "_PS_RO_SEARCH_VERBS",
    "_PS_SIMPLE_LIT_RE",
    "_PS_VALUE_FLAGS",
    "_PS_VALUE_FLAG_ALIASES",
    "_PS_VALUE_FLAG_PREFIXES",
    "_PYTEST_CLOUD_DRIVE_MARKERS",
    "_PYTEST_ISOLATED_SAFE_RUNNERS",
    "_PYTEST_TEMP_SAFE_MARKERS",
    "_PY_CM_FLAG_RE",
    "_PY_EXE_TOK_RE",
    "_PY_STDIN_CM_FLAG_RE",
    "_PY_STDIN_VALUE_FLAGS",
    "_PY_STDIN_VERBS",
    "_QBM_MUTATING_VERBS",
    "_QBM_READONLY_FLAGS",
    "_QBM_VALUE_FLAGS",
    "_QUERY_PATH_HINT_RE",
    "_READONLY_OPEN_TAIL_RE",
    "_READONLY_SEARCH_CASE_VAL_FLAGS",
    "_READONLY_SEARCH_VAL_FLAGS",
    "_READONLY_SEARCH_VERBS",
    "_READ_ONLY_TOOLS",
    "_REPARSE_ATTR_MASK",
    "_RETRY_WINERRORS",
    "_RO_BUILTIN_SKILL_TOOLS",
    "_RO_FILTER_KEYS",
    "_RO_PATH_KEYS",
    "_RO_QUERY_KEYS",
    "_SAFE_CONV_ID_RE",
    "_SAFE_DIR_COMPONENTS",
    "_SAFE_PS_ENV_ALLOWLIST",
    "_SAFE_PS_ENV_ASSIGN_RE",
    "_SAFE_PS_VAR_MARKERS",
    "_SAFE_ROOT_FILENAMES",
    "_SAFE_SI_CMD_START_RE",
    "_SAFE_SI_FORBIDDEN_RE",
    "_SAFE_SI_QUOTED_ARG_RE",
    "_SCRIPTS_PY_TOK_RE",
    "_SCRIPT_DIR",
    "_SHELL_CMD_START_RE",
    "_SHELL_SEP_TOKENS",
    "_SKIP_2PC_FLAGS",
    "_STDIN_SHELL_VERBS",
    "_STOP_SPOOF_ROLES",
    "_STOP_SPOOF_SOURCES",
    "_STOP_SPOOF_TYPES",
    "_SYSTEM_WIN_TOP_DIRS",
    "_TENSOR_LANE_STEPS",
    "_TENSOR_RSI_CMD_RE",
    "_UNSTAGE_CODE_DIR_CMD_RE",
    "_WIN32_2PC_CMD_RE",
    "_WIN_ENV_PERSIST_RE",
    "_WORKSPACE_ROOT",
    "_advance_hs_single_q",
    "_advance_ps_payload_start",
    "_cd_verb_start_and_inline",
    "_classify_ps_flag_step",
    "_collect_ps_arg_tokens",
    "_consume_here_string_raw",
    "_env_flag_takes_value",
    "_expand_sensitive_path",
    "_extract_cd_arg_token",
    "_find_dq_here_string_close",
    "_find_here_string_close",
    "_find_sq_here_string_close",
    "_format_ps_payload_tokens",
    "_has_exempt_before_hub",
    "_is_brain_subpath_allowed",
    "_is_cmd_switch_tok",
    "_is_dq_hs_close",
    "_is_env_assign_tok",
    "_is_explicit_ps_cmd_or_file",
    "_is_plugin_skill_ro",
    "_is_ps_flag_tok",
    "_is_ps_value_flag",
    "_is_safe_conv_id",
    "_is_shell_meta_tok",
    "_is_teamwork_subpath_allowed",
    "_iter_unquoted_char_positions",
    "_iter_unquoted_char_positions_single",
    "_iter_unquoted_pipe_rhs",
    "_lookup_env_placeholder",
    "_lookup_home_or_la",
    "_match_here_string_open",
    "_rhs_triggers_stdin_verb",
    "_seg_has_stdin_exec",
    "_shell_verb_from_tokens",
    "_skip_env_tok_prefix",
    "_skip_ps_hs_comment",
    "_skip_shell_verb_prefixes",
    "_step_dq_hs_nested_open",
    "_step_dq_hs_paren",
    "_step_dq_hs_str",
    "_step_quoted_scan",
    "_step_unquoted_scan",
    "_strip_markdown_code_spans",
    "_strip_ps_comments_raw",
    "_strip_quotes",
    "_strip_wrapping_quotes",
    "extract_cd_target",
    "extract_ps_command_payload",
    "extract_ps_positional_payload",
    "has_ps_stdin_flag_tokens",
    "has_py_stdin_flag_tokens",
    "has_stdin_shell_exec",
    "has_win32_2pc_promote_tokens",
    "is_allowed_gemini_ro_cand",
    "is_protected_temp_runtime_dir",
    "is_ro_gemini_allowlisted_str",
    "is_safe_teamwork_run_id",
    "pre_command_gate",
    "resolve_scripts_dir",
]
