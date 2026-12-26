# [ROLE]: Package root, core_env, leaf-subagent detection, CommandContext, and lazy export map for HookGateV2.
"""Submoduli interni, core_env, CommandContext e mappa export lazy per HookGateV2 (pure stdlib)."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


def _extend_subpkg_path(pkg_path: list[str], pkg_name: str) -> list[str]:
    """Estende __path__ del sottopacchetto usando os.path e sys.path senza pkgutil."""
    rel = os.path.join(*pkg_name.split("."))
    out = list(pkg_path)
    for entry in sys.path:
        if isinstance(entry, str) and os.path.isdir(entry):
            cand = os.path.join(entry, rel)
            if os.path.isdir(cand) and cand not in out:
                out.append(cand)
    return out


__path__ = _extend_subpkg_path(__path__, __name__)

from _internal.nk_hook_gate.env_gemini_paths import (
    _BUILTIN_SKILL_FILE_RE,
    _ENV_EXPAND_RE,
    _MCP_SCHEMA_FILE_RE,
    _PLUGIN_SKILL_FILE_RE,
    _RO_GEMINI_ALLOWED_EXTS,
    _TEAMWORK_RUN_ID_RE,
    _TEMP_ENV_RE,
    _expand_sensitive_path,
    _extract_raw_teamwork_run_id,
    _has_env_runtime_match,
    _has_exempt_before_hub,
    _is_brain_subpath_allowed,
    _is_builtin_or_mcp_ro,
    _is_plugin_skill_ro,
    _is_ro_skill_or_mcp_cand,
    _is_teamwork_subpath_allowed,
    _lookup_env_placeholder,
    _lookup_home_or_la,
    _temp_runtime_roots,
    expand_temp_env_vars,
    is_allowed_gemini_ro_cand,
    is_protected_temp_runtime_dir,
    is_ro_gemini_allowlisted_str,
    is_safe_teamwork_run_id,
)
from _internal.nk_hook_gate.ps_quote_scanner import (
    _ENV_KV_RE,
    _ENV_VAL_LONG_FLAGS,
    _ENV_VAL_SHORT_CHARS,
    _PY_ARG_FLAGS,
    _PY_C_FLAG_RE,
    _PY_VER_VERB_RE,
    _PY_VERBS,
    _QUOTE_HAZARD_TRIGGERS,
    _SHELL_HAZARD_CHARS,
    _TRAILING_BS_INTERPRETER_VERBS,
    _WIN32_TRAILING_BS_PATH_RE,
    _advance_dquote_hazard_step,
    _advance_inline_py_idx,
    _consume_py_c_flag,
    _consume_tbs_tok,
    _env_flag_takes_value,
    _has_any_ps_posix_quote_hazard,
    _has_ps_posix_ansic_squote_hazard,
    _has_ps_posix_dquote_hazard,
    _has_ps_posix_squote_hazard,
    _is_env_assign_tok,
    _is_escaped_dquote_at,
    _is_py_inline_verb,
    _is_shell_meta_tok,
    _norm_py_verb,
    _norm_wrap_verb,
    _ps_scan_trailing_bs_tokens,
    _scan_ansic_esc_squote,
    _skip_inline_env_flags,
    _step_quoted_haz_char,
    _step_single_q_dquote,
    _step_squote_hazard,
    _step_squote_hazard_diverged,
    _step_tbs_dquote,
    _step_tbs_squote,
    _strip_quotes,
    extract_python_inline_c_payloads,
)

_IS_WIN = (os.name == "nt") or (sys.platform == "win32")


def _resolve_scripts_dir_str(anchor: str = "") -> str:
    """Risolve la directory scripts risalendo dal file corrente con solo os.path."""
    cur = os.path.realpath(anchor or __file__)
    while True:
        parent = os.path.dirname(cur)
        if os.path.basename(cur) == "scripts":
            return cur
        if parent == cur:
            break
        cur = parent
    return os.path.dirname(os.path.realpath(anchor or __file__))


def _resolve_hub_root_from_scripts(scripts_dir: str) -> str:
    parent = os.path.dirname(scripts_dir)
    if os.path.basename(parent) == ".staging":
        return os.path.dirname(parent)
    grand = os.path.dirname(parent)
    if (
        os.path.basename(grand) == "lanes"
        and os.path.basename(os.path.dirname(grand)) == ".staging"
    ):
        return os.path.dirname(os.path.dirname(grand))
    return parent


_SCRIPT_DIR = _resolve_scripts_dir_str()
_HUB_ROOT = _resolve_hub_root_from_scripts(_SCRIPT_DIR)
_WORKSPACE_ROOT = _HUB_ROOT

_RETRY_WINERRORS = frozenset((5, 32, 33))
_REPARSE_ATTR_MASK = 0x0400
_DELEGATION_TOOLS = ("invoke_subagent", "define_subagent", "send_message", "swarm")
_READ_ONLY_TOOLS = tuple(
    (
        "read_file view_file view_file_outline view_code_item list_dir "
        "find_by_name grep_search list_resources read_resource"
    ).split()
)
_READ_ONLY_TOOLS_SET = frozenset(_READ_ONLY_TOOLS)
_STREAK_EXEMPT_TOOLS = _READ_ONLY_TOOLS_SET | frozenset(("ask_question", "manage_task"))
_SAFE_READONLY_UNSAFE_ARG_KEYS = frozenset(
    (
        "CommandLine command_line command cmd Content content CodeContent code_content "
        "Replacement replacement ReplacementContent replacement_content ReplacementChunks "
        "replacement_chunks new_string new_str ServerName server_name serverName ToolName "
        "mcp_tool_name mcpToolName"
    ).split()
)

_LEAF_CALLER_EXACT_LOW = frozenset(
    (
        "nk-arch-specifier nk-specifier-agent nk-builder-agent nk-security-dast-auditor "
        "nk-rsi-auditor nk-scribe-agent leaf subagent leaf_subagent"
    ).split()
)
_ORCHESTRATOR_CALLER_LOW = frozenset(
    "nk-orchestrator orchestrator-direct orchestrator main main_agent dom-01".split()
)
_LEAF_BOOL_KEYS = ("is_subagent", "isSubagent", "leaf_subagent", "leafSubagent")
_LEAF_NAME_KEYS = tuple(
    (
        "agent_name agentName subagent_name subagentName caller_agent callerAgent "
        "agent_role agentRole agent_type agentType caller_name callerName "
        "source_agent sourceAgent caller agent sender"
    ).split()
)
_LEAF_SCOPED_ROLE_KEYS = ("name", "Name", "role", "Role")
_LEAF_ROLE_CONTAINERS = frozenset(("agent", "caller", "subagent"))
_LEAF_NON_BOOL_FALSE = frozenset(("false", "0", "no", "none", "off", ""))
_LEAF_SCOPE_KEYS = ("context", "caller", "agent", "metadata", "toolCall", "tool_call", "subagent")
_LEAF_ID_KEYS = (
    "subagent_id",
    "subagentId",
    "parent_agent",
    "parentAgent",
    "parent_conversation_id",
    "parentConversationId",
)
_LEAF_DOMAINS = frozenset(("DOM-02", "DOM-03", "DOM-04", "DOM-05"))


def _has_leaf_marker_in_dict(d: Dict[str, Any]) -> bool:
    for b_key in _LEAF_BOOL_KEYS:
        b_val = d.get(b_key)
        if b_val is True or (isinstance(b_val, str) and b_val.strip().lower() == "true"):
            return True
    sub_val = d.get("subagent")
    if sub_val is True:
        return True
    if isinstance(sub_val, str):
        s_low = sub_val.strip().lower()
        return s_low not in _LEAF_NON_BOOL_FALSE and s_low not in _ORCHESTRATOR_CALLER_LOW
    return False


def _matches_leaf_name_str(n_val: Any) -> bool:
    if not isinstance(n_val, str):
        return False
    n_low = n_val.strip().lower()
    return n_low in _LEAF_CALLER_EXACT_LOW or (
        n_low.startswith("nk-") and n_low not in _ORCHESTRATOR_CALLER_LOW
    )


def _dict_indicates_leaf_subagent(d: Dict[str, Any], *, in_role_container: bool = False) -> bool:
    if _has_leaf_marker_in_dict(d):
        return True
    if any(isinstance(v := d.get(k), str) and bool(v.strip()) for k in _LEAF_ID_KEYS):
        return True
    dom_val = d.get("domain_id") or d.get("domainId")
    if isinstance(dom_val, str) and dom_val.strip().upper() in _LEAF_DOMAINS:
        return True
    name_keys = _LEAF_NAME_KEYS + (_LEAF_SCOPED_ROLE_KEYS if in_role_container else ())
    return any(_matches_leaf_name_str(d.get(k)) for k in name_keys)


def _collect_nested_scopes(
    root_payload: Dict[str, Any], max_depth: int = 3
) -> List[Tuple[Dict[str, Any], bool]]:
    queue: List[Tuple[Dict[str, Any], bool, int]] = [(root_payload, False, 0)]
    seen_ids: set[int] = set()
    out: List[Tuple[Dict[str, Any], bool]] = []
    while queue:
        cur, in_role, depth = queue.pop(0)
        if id(cur) in seen_ids:
            continue
        seen_ids.add(id(cur))
        out.append((cur, in_role))
        if depth >= max_depth:
            continue
        for key in _LEAF_SCOPE_KEYS:
            sub = cur.get(key)
            if isinstance(sub, dict):
                queue.append((sub, in_role or key in _LEAF_ROLE_CONTAINERS, depth + 1))
    return out


def is_leaf_subagent_payload(payload: Any) -> bool:
    """True se il payload hook indica un chiamante sub-agente foglia (enforcement [CRIT-01])."""
    if not isinstance(payload, dict):
        return False
    return any(
        _dict_indicates_leaf_subagent(d, in_role_container=in_role)
        for d, in_role in _collect_nested_scopes(payload)
    )


def _is_safe_conv_id(cid: object) -> bool:
    """Verifica che l'ID conversazione contenga 1-64 caratteri alfanumerici ASCII, '_' o '-'."""
    if not isinstance(cid, str) or not (1 <= len(cid) <= 64):
        return False
    return all(
        ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ("0" <= ch <= "9") or ch in ("_", "-")
        for ch in cid
    )


_PHANTOM_REMOVED_TOOLS = frozenset(
    ("post_message", "search_web", "read_board", "swarm_wait", "schedule")
)


def is_known_ro_or_delegation_tool(name: str) -> bool:
    """True se il nome tool corrisponde a un tool reale read-only, esente streak o delegazione."""
    if not isinstance(name, str):
        return False
    norm = name.strip().lower()
    if not norm or norm in _PHANTOM_REMOVED_TOOLS:
        return False
    return norm in _READ_ONLY_TOOLS_SET or norm in _STREAK_EXEMPT_TOOLS or norm in _DELEGATION_TOOLS


def _view_has_unbalanced_quotes(view: str) -> bool:
    """Verifica il bilanciamento quote per ogni segmento di una singola view."""
    if not view or not view.strip():
        return False
    from _internal.nk_hook_gate.shell_tokenize import (
        _split_shell_segments,
        _tokenize_shell_tokens,
    )

    segs = _split_shell_segments(view)
    if not segs or any(seg.strip() and _tokenize_shell_tokens(seg) is None for seg in segs):
        return True
    return _has_any_ps_posix_quote_hazard(view)


def _any_ctx_unbalanced_quotes(
    primary_views: Tuple[str, ...],
    all_views: Tuple[str, ...],
    all_segments: Tuple[str, ...],
    tok_fn: Any,
) -> bool:
    if any(_view_has_unbalanced_quotes(v) for v in primary_views):
        return True
    return any(_has_any_ps_posix_quote_hazard(v) for v in all_views) or any(
        tok_fn(seg) is None for seg in all_segments
    )


@dataclass(frozen=True, slots=True)
class CommandContext:
    """Vista immutabile multi-stadio (raw, deobf, unwrapped, segments) di un comando shell."""

    raw: str
    deobf: str
    unwrapped: Tuple[str, ...]
    all_views: Tuple[str, ...]
    top_segments: Tuple[str, ...]
    all_segments: Tuple[str, ...]
    any_unbalanced_quotes: bool
    unwrap_depth_exceeded: bool


def _is_balanced_synthetic_view(view: str, split_fn: Any, tok_fn: Any) -> bool:
    segs = split_fn(view)
    return bool(segs) and all(tok_fn(s) is not None for s in segs if s.strip())


def _collect_ps_comment_views(raw: str) -> List[str]:
    if "#" not in raw:
        return []
    from _internal.nk_hook_gate.shell_tokenize import (
        _deobfuscate_ps_backticks,
        _split_shell_segments,
        _strip_ps_comments_pass,
        _tokenize_shell_tokens,
    )

    extra: List[str] = []
    for agg in (False, True):
        stripped = _strip_ps_comments_pass(raw, agg)
        if stripped == raw or not _is_balanced_synthetic_view(
            stripped, _split_shell_segments, _tokenize_shell_tokens
        ):
            continue
        for cand in (stripped, _deobfuscate_ps_backticks(stripped)):
            if cand and cand not in extra:
                extra.append(cand)
    return extra


def _collect_views_and_segments(
    raw: str, deobf: str, unwrapped: Tuple[str, ...]
) -> Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]:
    """Costruisce tuple deduplicate di viste e segmenti shell per CommandContext."""
    from _internal.nk_hook_gate.shell_tokenize import _split_shell_segments

    views_list: List[str] = [raw]
    for cand in (deobf, *unwrapped, *_collect_ps_comment_views(raw)):
        if cand not in views_list:
            views_list.append(cand)
    all_views = tuple(views_list)
    top_segs = tuple(
        s for s in (_split_shell_segments(deobf) or ([deobf] if deobf.strip() else [])) if s.strip()
    )
    all_segs_list: List[str] = []
    seen_segs: set[str] = set()
    for view in all_views:
        for seg in _split_shell_segments(view) or ([view] if view.strip() else []):
            if seg.strip() and seg not in seen_segs:
                seen_segs.add(seg)
                all_segs_list.append(seg)
    return all_views, top_segs, tuple(all_segs_list)


def build_command_context(raw_cmd: str, max_depth: int = 4) -> CommandContext:
    """Costruisce CommandContext dopo eventuale promozione target->cmd tracciando quote e depth."""
    from _internal.nk_hook_gate.shell_tokenize import (
        _deobfuscate_ps_backticks,
        _tokenize_shell_tokens,
        _unwrap_shell_subcommands_ex,
    )

    raw = str(raw_cmd or "")
    deobf = _deobfuscate_ps_backticks(raw)
    unwrapped_list, depth_exceeded = _unwrap_shell_subcommands_ex(raw, max_depth=max_depth)
    unwrapped = tuple(unwrapped_list)
    all_views, top_segs, all_segments = _collect_views_and_segments(raw, deobf, unwrapped)
    primary_views = (raw, deobf, *unwrapped)
    any_unbal = _any_ctx_unbalanced_quotes(
        primary_views, all_views, all_segments, _tokenize_shell_tokens
    )
    return CommandContext(
        raw=raw,
        deobf=deobf,
        unwrapped=unwrapped,
        all_views=all_views,
        top_segments=top_segs,
        all_segments=all_segments,
        any_unbalanced_quotes=any_unbal,
        unwrap_depth_exceeded=depth_exceeded,
    )


_EXPORT_GROUPS: Dict[str, Tuple[str, ...]] = {
    "_internal.nk_common": ("init_nk_facade",),
    "_internal.nk_hook_gate": tuple(
        "CommandContext build_command_context _IS_WIN _HUB_ROOT _is_safe_conv_id "
        "_READ_ONLY_TOOLS_SET".split()
    ),
    "_internal.nk_hook_gate.shell_redaction": ("build_ast_symtab",),
    "_internal.nk_hook_gate.cli_dispatch": ("dispatch_hook_cli",),
    "_internal.nk_hook_gate.constants": tuple(
        (
            "HALLUCINATED_SCRIPT_DENYLIST _AUTH_PY_TOK_RE _AUTH_SCRIPT_RE _AUTH_SCRIPT_TOK_RE "
            "_CERT_RE _CHAINED_FILE_WRITE_RE _CMD_C_WRAPPER_RE _CMD_WORD_WRITE_RE "
            "_CMD_WRITE_INDICATORS _DELEGATION_TOOLS _DESTRUCTIVE_GIT_RE _DYNAMIC_PS_EXEC_RE "
            "_ENCODED_CMD_RE _FENCED_CODE_BLOCK_RE _FS_PATH_PREFIX_RE _MCP_CHROME_DEVTOOLS_TOOLS "
            "_MCP_MUTATING_TOOL_RE _MCP_PATH_KEY_SUBSTRINGS _OPEN_TOKEN_RE _PATH_CTOR_TOKEN_RE "
            "_PATH_MUTATION_METHOD_RE _PROD_DIR_PREFIXES _PROMPT_FLAG_SCAN_RE "
            "_PROMPT_SHELL_HAZARD_RE _PROTECTED_DIR_CMD_RE _PROTECTED_PROJECT_SEGMENTS "
            "_PS_CALL_WRITE_RE _PS_COMMAND_WRAPPER_RE _PY_EXE_TOK_RE _READONLY_OPEN_TAIL_RE "
            "_READ_ONLY_TOOLS _REPARSE_ATTR_MASK _RETRY_WINERRORS _SAFE_CONV_ID_RE "
            "_SAFE_DIR_COMPONENTS _SAFE_ROOT_FILENAMES _SAFE_SI_CMD_START_RE "
            "_SAFE_SI_FORBIDDEN_RE _SAFE_SI_QUOTED_ARG_RE _SCRIPTS_PY_TOK_RE _SHELL_CMD_START_RE "
            "_STOP_SPOOF_ROLES _STOP_SPOOF_SOURCES _STOP_SPOOF_TYPES _UNSTAGE_CODE_DIR_CMD_RE "
            "_WORKSPACE_ROOT _strip_markdown_code_spans _strip_wrapping_quotes pre_command_gate "
            "_ARCHIVE_EXTRACT_RE _DYN_IMPORT_REFLECT_RE"
        ).split()
    ),
    "_internal.nk_hook_gate.json_io": tuple(
        (
            "_extract_first_section _extract_historical_headers _get_hooks_temp_dir "
            "_is_path_reparse_point _log_shadow_decision _read_json_safe _read_stdin_payload_ex "
            "_resolve_conv_id _sha256_file _write_json_atomic_safe"
        ).split()
    ),
    "_internal.nk_hook_gate.path_safety": tuple(
        (
            "_canonical_path _has_ancestor_reparse_escape _has_ntfs_ads_stream "
            "_is_safe_redirection_target _is_valid_staging_path _is_whitelisted_outside_staging "
            "_resolve_effective_hub_root _resolve_target_path _sanitize_staged_tokens_in_cmd"
        ).split()
    ),
    "_internal.nk_hook_gate.shell_parser": tuple(
        (
            "_deobfuscate_ps_backticks _extract_balanced_parens _extract_redirection_targets "
            "_extract_redirection_targets_single _has_unquoted_ps_backtick_obfuscation "
            "_split_top_level_args _unwrap_shell_subcommands _extract_output_flag_targets "
            "_extract_archive_targets"
        ).split()
    ),
    "_internal.nk_hook_gate.shell_write_detector": tuple(
        (
            "_has_balanced_path_mutation _has_cmd_write_indicator _has_non_readonly_open "
            "_has_non_redirection_write_indicator _is_authorized_script_invocation "
            "_mask_balanced_prompt_payloads _redact_safe_si_literals _scan_quotes_clean "
            "_strip_readonly_search_patterns"
        ).split()
    ),
    "_internal.nk_hook_gate.target_classifier": tuple(
        (
            "_classify_protected_target _classify_redirection_target_violation "
            "_classify_non_redirection_write_targets"
        ).split()
    ),
    "_internal.nk_hook_gate.write_gate": ("_handle_write_gate", "evaluate_pre_tool_use"),
    "_internal.nk_hook_gate.ast_inline_guard": (
        "extract_python_inline_c_payloads",
        "inspect_python_source_mutations",
        "inspect_script_file_ast",
    ),
}
_LAZY_EXPORT_MAP: Dict[str, str] = {
    sym: mod for mod, syms in _EXPORT_GROUPS.items() for sym in syms
}


def resolve_lazy_export(name: str) -> Optional[str]:
    """Restituisce il nome del modulo per un simbolo esportato o None."""
    return _LAZY_EXPORT_MAP.get(name) if name else None


def get_lazy_export_map() -> Dict[str, str]:
    """Restituisce una copia della mappa di export lazy di nk_hook_gate."""
    return dict(_LAZY_EXPORT_MAP)


__all__ = [
    "CommandContext",
    "_BUILTIN_SKILL_FILE_RE",
    "_DELEGATION_TOOLS",
    "_ENV_EXPAND_RE",
    "_ENV_KV_RE",
    "_ENV_VAL_LONG_FLAGS",
    "_ENV_VAL_SHORT_CHARS",
    "_EXPORT_GROUPS",
    "_HUB_ROOT",
    "_IS_WIN",
    "_LAZY_EXPORT_MAP",
    "_LEAF_BOOL_KEYS",
    "_LEAF_CALLER_EXACT_LOW",
    "_LEAF_DOMAINS",
    "_LEAF_ID_KEYS",
    "_LEAF_NAME_KEYS",
    "_LEAF_NON_BOOL_FALSE",
    "_LEAF_ROLE_CONTAINERS",
    "_LEAF_SCOPED_ROLE_KEYS",
    "_LEAF_SCOPE_KEYS",
    "_MCP_SCHEMA_FILE_RE",
    "_ORCHESTRATOR_CALLER_LOW",
    "_PHANTOM_REMOVED_TOOLS",
    "_PLUGIN_SKILL_FILE_RE",
    "_PY_ARG_FLAGS",
    "_PY_C_FLAG_RE",
    "_PY_VERBS",
    "_PY_VER_VERB_RE",
    "_QUOTE_HAZARD_TRIGGERS",
    "_READ_ONLY_TOOLS",
    "_READ_ONLY_TOOLS_SET",
    "_REPARSE_ATTR_MASK",
    "_RETRY_WINERRORS",
    "_RO_GEMINI_ALLOWED_EXTS",
    "_SAFE_READONLY_UNSAFE_ARG_KEYS",
    "_SCRIPT_DIR",
    "_SHELL_HAZARD_CHARS",
    "_STREAK_EXEMPT_TOOLS",
    "_TEAMWORK_RUN_ID_RE",
    "_TEMP_ENV_RE",
    "_TRAILING_BS_INTERPRETER_VERBS",
    "_WIN32_TRAILING_BS_PATH_RE",
    "_WORKSPACE_ROOT",
    "_advance_dquote_hazard_step",
    "_advance_inline_py_idx",
    "_any_ctx_unbalanced_quotes",
    "_collect_nested_scopes",
    "_collect_ps_comment_views",
    "_collect_views_and_segments",
    "_consume_py_c_flag",
    "_consume_tbs_tok",
    "_dict_indicates_leaf_subagent",
    "_env_flag_takes_value",
    "_expand_sensitive_path",
    "_extend_subpkg_path",
    "_extract_raw_teamwork_run_id",
    "_has_any_ps_posix_quote_hazard",
    "_has_env_runtime_match",
    "_has_exempt_before_hub",
    "_has_leaf_marker_in_dict",
    "_has_ps_posix_ansic_squote_hazard",
    "_has_ps_posix_dquote_hazard",
    "_has_ps_posix_squote_hazard",
    "_is_balanced_synthetic_view",
    "_is_brain_subpath_allowed",
    "_is_builtin_or_mcp_ro",
    "_is_env_assign_tok",
    "_is_escaped_dquote_at",
    "_is_plugin_skill_ro",
    "_is_py_inline_verb",
    "_is_ro_skill_or_mcp_cand",
    "_is_safe_conv_id",
    "_is_shell_meta_tok",
    "_is_teamwork_subpath_allowed",
    "_lookup_env_placeholder",
    "_lookup_home_or_la",
    "_matches_leaf_name_str",
    "_norm_py_verb",
    "_norm_wrap_verb",
    "_ps_scan_trailing_bs_tokens",
    "_resolve_hub_root_from_scripts",
    "_resolve_scripts_dir_str",
    "_scan_ansic_esc_squote",
    "_skip_inline_env_flags",
    "_step_quoted_haz_char",
    "_step_single_q_dquote",
    "_step_squote_hazard",
    "_step_squote_hazard_diverged",
    "_step_tbs_dquote",
    "_step_tbs_squote",
    "_strip_quotes",
    "_temp_runtime_roots",
    "_view_has_unbalanced_quotes",
    "build_command_context",
    "expand_temp_env_vars",
    "extract_python_inline_c_payloads",
    "get_lazy_export_map",
    "is_allowed_gemini_ro_cand",
    "is_known_ro_or_delegation_tool",
    "is_leaf_subagent_payload",
    "is_protected_temp_runtime_dir",
    "is_ro_gemini_allowlisted_str",
    "is_safe_teamwork_run_id",
    "resolve_lazy_export",
]
