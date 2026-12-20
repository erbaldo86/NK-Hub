"""Ancora di sicurezza primaria _handle_write_gate per PreToolUse (EX-06, %TEMP% git, target non-redirezione)."""

from __future__ import annotations

import importlib
import json
import os
import re
from pathlib import Path as _RuntimePath
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from _internal.nk_hook_gate import _READ_ONLY_TOOLS_SET
from _internal.nk_hook_gate.constants import (
    _PROTECTED_FILE_EXTS, _PROTECTED_PROJECT_SEGMENTS, _PROTECTED_ROOT_FILENAMES, _UNSTAGE_CODE_DIR_CMD_RE,
    _WORKSPACE_ROOT, _expand_sensitive_path, _strip_wrapping_quotes, has_win32_2pc_promote_tokens, pre_command_gate,
)
from _internal.nk_hook_gate.json_io import _extract_args_dict, _extract_first_section, _extract_historical_headers, _extract_tool_identity, _has_unsafe_readonly_args
from _internal.nk_hook_gate.path_safety import (
    _canonical_path, _classify_redirection_target_violation, _cmd_mentions_external_project,
    _cmd_mentions_protected_local_appdata, _deny_local_appdata_nk, _deny_online_readonly,
    _is_cabina_data_subpath, _is_cabina_workspace_root, _is_nk_proget_locale_target, _is_nk_proget_online_target,
    _is_protected_local_appdata_nk_path, _is_safe_redirection_target, _is_valid_staging_path,
    _is_whitelisted_outside_staging, _resolve_effective_hub_root, _resolve_target_path, _sanitize_staged_tokens_in_cmd,
)
from _internal.nk_hook_gate.target_classifier import _classify_protected_target, _is_safe_temp_git_segment, _strip_verified_inline_py_c

if TYPE_CHECKING:
    from pathlib import Path
else:
    Path = Any

if False:  # pragma: no cover: specchio statico export lazy per ast_guard_validator
    from _internal.nk_hook_gate.lane_write_guard import (
        _is_mcp_promote_tier_a, _is_merge_only_consolidate_words, _list_staged_rel_paths,
        _verify_mcp_lane_ownership, _verify_mcp_sovereign_promote, check_cli_conv_id_and_lane_ownership,
        check_lane_plan_write_authorization, check_lane_write_authorization, check_shell_lane_write_authorization,
        verify_promote_targets_with_lanes,
    )
    from _internal.nk_hook_gate.orchestration_gate import extract_manage_task_send_input_cmd
    from _internal.nk_hook_gate.turbo_policy_guard import (
        _HARD_DENY_CTX, check_readonly_tool_confidentiality, is_nk_hooks_write_target, is_out_of_workspace_write_denied,
    )

_LAZY_WG_EXPORTS: Dict[str, str] = {
    "_is_mcp_promote_tier_a": "_internal.nk_hook_gate.lane_write_guard",
    "_is_merge_only_consolidate_words": "_internal.nk_hook_gate.lane_write_guard",
    "_list_staged_rel_paths": "_internal.nk_hook_gate.lane_write_guard",
    "_verify_mcp_lane_ownership": "_internal.nk_hook_gate.lane_write_guard",
    "_verify_mcp_sovereign_promote": "_internal.nk_hook_gate.lane_write_guard",
    "check_cli_conv_id_and_lane_ownership": "_internal.nk_hook_gate.lane_write_guard",
    "check_lane_plan_write_authorization": "_internal.nk_hook_gate.lane_write_guard",
    "check_lane_write_authorization": "_internal.nk_hook_gate.lane_write_guard",
    "check_shell_lane_write_authorization": "_internal.nk_hook_gate.lane_write_guard",
    "verify_promote_targets_with_lanes": "_internal.nk_hook_gate.lane_write_guard",
    "extract_manage_task_send_input_cmd": "_internal.nk_hook_gate.orchestration_gate",
    "_HARD_DENY_CTX": "_internal.nk_hook_gate.turbo_policy_guard",
    "check_readonly_tool_confidentiality": "_internal.nk_hook_gate.turbo_policy_guard",
    "is_nk_hooks_write_target": "_internal.nk_hook_gate.turbo_policy_guard",
    "is_out_of_workspace_write_denied": "_internal.nk_hook_gate.turbo_policy_guard",
}


def __getattr__(name: str) -> Any:
    if mod_path := _LAZY_WG_EXPORTS.get(name):
        val = getattr(importlib.import_module(mod_path), name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_RESOURCE_MCP_ROUTED_KEYS = ("ServerName", "server_name", "serverName", "Uri", "uri")
_TARGET_KEYS = ("TargetFile", "target_file", "Path", "path", "file_path", "filePath", "AbsolutePath", "absolute_path", "NotebookPath", "notebook_path", "file", "target")
_CMD_KEYS = ("CommandLine", "command_line", "command", "cmd")
_CONTENT_KEYS = ("Content", "content", "CodeContent", "code_content", "Replacement", "replacement", "ReplacementContent", "replacement_content", "new_string", "new_str")
_CHUNK_TARGET_KEYS, _CHUNK_REP_KEYS, _SINGLE_REP_KEYS = ("TargetContent", "Target", "old_string", "old_str"), ("ReplacementContent", "Replacement", "new_string", "new_str"), ("Replacement", "ReplacementContent", "new_string", "new_str")
_PROMOTE_VALUE_FLAGS = ("--milestone", "--staging-dir", "--override-reason", "--governance-token", "--sandbox-report", "--lane-id", "--parent-lane", "--base-seq")
_CALL_PATH_TOKEN_RE = re.compile(
    r"(?:\b(?:open|fileio|streamwriter|filestream|fileinfo|writealltext|writeallbytes|writealllines|appendalltext|appendalllines|"
    r"create|createtext|appendtext|delete|createsymboliclink|createhardlink|setattributes|openwrite|createdirectory|invoke|"
    r"copyfile|copyfileobj|copy2|copytree|copy|move|rmtree|unpack_archive|extractall|unlink|remove|rmdir|makedirs|mkdir|rename|replace|connect|join)|"
    r"\b(?:pure)?(?:posix|windows)?path)\s*\(",
    re.IGNORECASE,
)
_QUOTED_NOSPACE_LITERAL_RE = re.compile(r"""(['"])([^'"\n\r]{1,300})\1""")
_ASSIGNED_LITERAL_RE = re.compile(r"""=\s*(['"])([^'"\n\r]{1,300})\1""")
_VALUE_NEXT_FLAGS = frozenset(("-value", "--value", "--content", "--message", "--reason", "--prompt", "--prompt-text", "-pattern", "-itemtype", "-encoding", "-type", "-format"))
_PATH_PREFIX_FLAG_NAMES = frozenset((
    "p", "pa", "pat", "path", "lp", "lit", "literalpath", "filepath", "fp",
    "destination", "destinationpath", "dest", "target", "targetpath", "name",
    "newname", "infile", "in-file", "outfile", "out-file",
))
_PATH_FLAG_MIN_PREFIXES: Tuple[Tuple[str, int], ...] = (
    ("path", 1), ("literalpath", 1), ("filepath", 4), ("destinationpath", 2),
    ("targetpath", 2), ("name", 2), ("newname", 3), ("infile", 3), ("in-file", 3), ("outfile", 4), ("out-file", 4),
)
_CABINA_SAFE_SWITCH_FLAGS = frozenset(("force", "nonewline", "passthru"))
_NESTED_WRITE_LIST_KEYS = frozenset(("edits", "files", "targets", "changes", "operations", "patches", "replacementchunks"))


def _is_path_flag_name(flag_name: str) -> bool:
    fn = flag_name.lower()
    if fn in _PATH_PREFIX_FLAG_NAMES:
        return True
    return any(len(fn) >= min_len and full.startswith(fn) for full, min_len in _PATH_FLAG_MIN_PREFIXES)


_PS_FLAG_KV_RE = re.compile(r"^--?([a-z][a-z0-9_-]*)[:=](.+)$", re.IGNORECASE)
_REDIR_OP_TOKENS = frozenset((">", ">>", "1>", "1>>", "2>", "2>>", "*>", "2>&1", "1>&2", ">&2", "|"))
_SC_AC_VERBS = frozenset(("set-content", "add-content", "sc", "ac"))
_BARE_PROTECTED_NAMES = frozenset(("scripts", ".agents", "tests", "nk_genome", "nk_tracking", "schemas", ".wal", "src_app", "src", "app", "core"))
_PS_COPY_LIKE_SHUTIL = ("copy", "copy2", "copyfile", "copytree")


def _is_bare_write_target(base: str, strict_cabina: bool) -> bool:
    stem = base.split(":", 1)[0].rstrip("]. ")
    if stem in _PROTECTED_ROOT_FILENAMES or stem in _BARE_PROTECTED_NAMES or os.path.splitext(stem)[1] in _PROTECTED_FILE_EXTS:
        return True
    return strict_cabina and not base.startswith("-")


_DOTNET_IO_TYPE_NAMES = frozenset((
    "system.io.file", "io.file", "system.io.directory", "io.directory",
    "system.io.streamwriter", "io.streamwriter", "system.io.filestream", "io.filestream",
    "system.io.fileinfo", "io.fileinfo", "system.io.directoryinfo", "io.directoryinfo",
    "system.io.binarywriter", "io.binarywriter", "system.environment", "environment",
    "system.management.automation.scriptblock", "scriptblock", "type",
))
_DOTNET_SHORT_TYPES = frozenset(("file", "directory", "streamwriter", "filestream", "fileinfo", "directoryinfo", "binarywriter"))
_DOTNET_SHORT_MEMBERS = frozenset(("new", "create", "createtext", "writealltext", "writeallbytes", "writealllines", "appendalltext", "appendalllines", "appendtext", "openwrite", "copy", "move", "delete", "replace", "createdirectory"))


def _is_non_path_write_tok(low: str, norm: str) -> bool:
    if low.startswith(("http://", "https://")):
        return True
    head = low.split("(", 1)[0]
    if "/" in head or os.path.splitext(head)[1] in _PROTECTED_FILE_EXTS:
        return False
    if "]::" in head:
        left, right = head.split("]::", 1)
        return right in _DOTNET_SHORT_MEMBERS and ((left[1:].strip() in _DOTNET_IO_TYPE_NAMES) if left.startswith("[") else (left in _DOTNET_SHORT_TYPES))
    return head.startswith("[") and head.endswith("]") and head[1:-1].strip() in _DOTNET_IO_TYPE_NAMES


def _looks_like_write_path_candidate(tok: str, *, strict_cabina: bool = False) -> bool:
    """Determina se un token rappresenta un path o nome file rilevante per controllo B1."""
    cleaned = _strip_wrapping_quotes(tok).strip()
    if cleaned in ("", "__staged_safe__", "__temp_safe__", "__safe_si__", "__safe_prompt__", "__safe_search_pat__"):
        return False
    if cleaned in _REDIR_OP_TOKENS:
        return False
    norm = cleaned.replace("\\", "/")
    low = norm.lower()
    if _is_non_path_write_tok(low, norm):
        return False
    if _cmd_mentions_protected_local_appdata(low) or "/" in norm:
        return True
    return _is_bare_write_target(low.rstrip("/"), strict_cabina)


_CABINA_SAFE_KV_SKIP_FLAGS = frozenset(("value", "encoding", "nonewline", "force", "passthru"))


def _allowed_py_script_idx(tokens: List[Tuple[str, str, bool]], project_root: Path) -> Optional[int]:
    """Restituisce l'indice dello script Python invocato solo se risiede in scripts/ produzione."""
    from _internal.nk_hook_gate.shell_parser import _advance_shell_wrapper_idx, _find_invoked_script_index, _is_python_verb, _norm_exec_verb
    from _internal.nk_hook_gate.shell_write_detector import _is_allowed_script_parent

    words = [u for _, u, _ in tokens]
    first_idx = _advance_shell_wrapper_idx(words, 0)
    if first_idx >= len(words):
        return None
    v0 = _norm_exec_verb(words[first_idx])
    if not _is_python_verb(v0):
        return None
    s_idx = _find_invoked_script_index(words, first_idx, v0)
    return s_idx if (s_idx is not None and s_idx < len(words) and _is_allowed_script_parent(words[s_idx], project_root)) else None


def _extract_path_prefix_arg(unq_t: str) -> Optional[str]:
    m = _PS_FLAG_KV_RE.match(unq_t)
    if not m or not _is_path_flag_name(m.group(1)):
        return None
    return m.group(2)


def _is_bare_cmd_verb_tok(idx_t: int, unq_t: str) -> bool:
    return idx_t == 0 and not unq_t.startswith("-") and "/" not in unq_t and "\\" not in unq_t


def _should_skip_sc_ac_val(strict_cabina: bool, verb_low: str, pos_seen: int, saw_unknown_flag: bool = False) -> bool:
    return strict_cabina and (not saw_unknown_flag) and verb_low in _SC_AC_VERBS and pos_seen >= 1


def _is_bare_path_flag(unq_t: str, was_q: bool) -> bool:
    return not was_q and unq_t.startswith("-") and _is_path_flag_name(unq_t.lstrip("-"))


def _extract_effective_kv_target(unq_t: str, strict_cabina: bool) -> Optional[str]:
    if (pref_val := _extract_path_prefix_arg(unq_t)) is not None:
        return pref_val
    if not strict_cabina:
        return None
    m = _PS_FLAG_KV_RE.match(unq_t)
    return m.group(2) if (m and m.group(1).lower() not in _CABINA_SAFE_KV_SKIP_FLAGS) else None


def _handle_non_inline_flag(unq_t: str, was_q: bool, strict_cabina: bool, state: List[Any], add_fn: Any) -> bool:
    if unq_t.lower() in _VALUE_NEXT_FLAGS:
        state[0] = True
        return True
    if _is_bare_path_flag(unq_t, was_q):
        state[1] = True
        return True
    if (kv_val := _extract_effective_kv_target(unq_t, strict_cabina)) is not None:
        state[2] += 1
        add_fn(kv_val)
        return True
    if not was_q and unq_t.startswith("-") and unq_t.lstrip("-").lower() in _CABINA_SAFE_SWITCH_FLAGS:
        return True
    if unq_t.startswith("-") and not was_q:
        state[3] = True
        return True
    return False


def _step_non_inline_tok(unq_t: str, was_q: bool, verb_low: str, strict_cabina: bool, state: List[Any], add_fn: Any) -> None:
    if state[0]:
        state[0] = False
        if was_q or not unq_t.startswith("-"):
            return
    if state[1]:
        state[1], state[2] = False, state[2] + 1
        add_fn(unq_t)
        return
    if _handle_non_inline_flag(unq_t, was_q, strict_cabina, state, add_fn):
        return
    if not _should_skip_sc_ac_val(strict_cabina, verb_low, state[2], state[3]):
        state[2] += 1
        add_fn(unq_t)


def _iter_safe_non_inline_tokens(tokens: List[Tuple[str, str, bool]], skip_c_indices: set[int], project_root: Path, add_fn: Any, *, strict_cabina: bool = False) -> None:
    """Estrae argomenti target dai token non-inline saltando script autorizzati e valori sc/ac."""
    allowed_script_idx = _allowed_py_script_idx(tokens, project_root)
    verb_low, state = (tokens[0][1].lower() if tokens else ""), [False, False, 0, False]
    for idx_t, (_, unq_t, was_q) in enumerate(tokens):
        if idx_t in skip_c_indices or idx_t == allowed_script_idx:
            state[0], state[1] = False, False
            continue
        if _is_bare_cmd_verb_tok(idx_t, unq_t):
            continue
        _step_non_inline_tok(unq_t, was_q, verb_low, strict_cabina, state, add_fn)


def _collect_call_expr_targets(seg: str, _add: Any, _extract_balanced_parens: Any, _split_top_level_args: Any) -> None:
    """Estrae i target delle chiamate non-inline rispettando dst-only su shutil.copy*."""
    for m_call in _CALL_PATH_TOKEN_RE.finditer(seg):
        if (bal := _extract_balanced_parens(seg, m_call.end() - 1)) is None:
            continue
        inner, call_name = bal[0], m_call.group(0).rstrip(" (\t").lower()
        p_args = _split_top_level_args(inner)
        if call_name in _PS_COPY_LIKE_SHUTIL:
            for idx_a, arg in enumerate(p_args):
                if idx_a == 1 and "=" not in arg:
                    _add(arg)
                elif "=" in arg and arg.split("=", 1)[0].strip().lower() in ("dst", "target", "extract_dir"):
                    _add(arg.split("=", 1)[1].strip())
            continue
        for arg in p_args:
            _add(arg.split("=", 1)[1].strip() if "=" in arg else arg)
        for m_lit in _QUOTED_NOSPACE_LITERAL_RE.finditer(inner):
            _add(m_lit.group(2))


def _seg_has_non_ro_write_activity(cmd_str: str, seg: str, seg_has_fn: Any, redir_fn: Any, out_fn: Any, arch_fn: Any) -> bool:
    from _internal.nk_hook_gate.shell_write_detector import _is_pure_ro_search_segment
    return False if _is_pure_ro_search_segment(seg) else (seg_has_fn(cmd_str, seg) or bool(redir_fn(seg)) or bool(out_fn(seg)) or bool(arch_fn(seg)))


def _seg_strict_cabina(is_cab: bool, cmd_str: str, seg: str, seg_has_fn: Any, out_fn: Any, arch_fn: Any) -> bool:
    return is_cab and (seg_has_fn(cmd_str, seg) or bool(out_fn(seg)) or bool(arch_fn(seg)))


def _collect_seg_write_targets(seg: str, project_root: Path, strict_c: bool, add_raw: Any, extract_py_fn: Any, tok_fn: Any, bal_fn: Any, split_fn: Any) -> None:
    matched = False

    def _add_seg(val: str) -> None:
        nonlocal matched
        if add_raw(val, strict_c):
            matched = True

    tokens = tok_fn(seg)
    c_payloads, skip_c_indices = extract_py_fn(tokens) if tokens else ([], set())
    if not c_payloads:
        _collect_call_expr_targets(seg, _add_seg, bal_fn, split_fn)
        for m_ass in _ASSIGNED_LITERAL_RE.finditer(seg):
            _add_seg(m_ass.group(2))
    if tokens:
        _iter_safe_non_inline_tokens(tokens, skip_c_indices, project_root, _add_seg, strict_cabina=strict_c)
    if strict_c and not c_payloads and not matched:
        add_raw("__unresolved_cabina_write__", True)


def _extract_candidate_write_targets(cmd_str: str, project_root: Path = _WORKSPACE_ROOT) -> List[str]:
    """Estrae i token candidati di path dai segmenti mutanti escludendo cmdlet di ricerca RO puri."""
    from _internal.nk_hook_gate import extract_python_inline_c_payloads
    from _internal.nk_hook_gate.shell_parser import (
        _deobfuscate_ps_backticks, _extract_archive_targets_segment, _extract_balanced_parens,
        _extract_output_flag_targets_segment, _extract_redirection_targets_single,
        _split_shell_segments, _split_top_level_args, _tokenize_shell_tokens, _unwrap_shell_subcommands,
    )
    from _internal.nk_hook_gate.shell_write_detector import _segment_has_write_indicator

    is_cab = _is_cabina_workspace_root(project_root)
    out, seen = [], set()

    def _add(val: str, strict_flag: bool = False) -> bool:
        v = _strip_wrapping_quotes(val).strip()
        if not v or not _looks_like_write_path_candidate(v, strict_cabina=strict_flag):
            return False
        if v not in seen:
            seen.add(v)
            out.append(v)
        return True

    for raw_sub in (cmd_str, _deobfuscate_ps_backticks(cmd_str), *_unwrap_shell_subcommands(cmd_str)):
        for seg in (_split_shell_segments(raw_sub) or [raw_sub]):
            if not _seg_has_non_ro_write_activity(cmd_str, seg, _segment_has_write_indicator, _extract_redirection_targets_single, _extract_output_flag_targets_segment, _extract_archive_targets_segment):
                continue
            strict_c = _seg_strict_cabina(is_cab, cmd_str, seg, _segment_has_write_indicator, _extract_output_flag_targets_segment, _extract_archive_targets_segment)
            _collect_seg_write_targets(seg, project_root, strict_c, _add, extract_python_inline_c_payloads, _tokenize_shell_tokens, _extract_balanced_parens, _split_top_level_args)
    return out


def _classify_non_redirection_write_targets(cmd_str: str, project_root: Path, *, strict_external: bool = False, conv_id: str = "") -> Optional[Dict[str, Any]]:
    """Valida tutti i target di scrittura non-redirezione contro staging, EX-06, nk_hooks, variables PS e whitelist."""
    from _internal.nk_hook_gate.shell_write_detector import _ps_mutating_var_target_in_seg
    from _internal.nk_hook_gate.turbo_policy_guard import is_out_of_workspace_write_denied

    if _ps_mutating_var_target_in_seg(cmd_str):
        return {"decision": "deny", "reason": "Mutating PowerShell cmdlet with dynamic $var path outside %TEMP% is forbidden fail-closed."}
    for cand_tok in _extract_candidate_write_targets(cmd_str, project_root=project_root):
        exp_cand = _resolve_target_path(_expand_sensitive_path(cand_tok), project_root)
        if ext_den := is_out_of_workspace_write_denied(exp_cand, project_root, conv_id, strict_external):
            return ext_den
        if _is_safe_redirection_target(cand_tok, project_root):
            continue
        if (viol := _classify_redirection_target_violation(cand_tok, project_root, strict_external=strict_external, conv_id=conv_id)) is not None:
            return viol
    return None


def _first_nonempty_str(args: Dict[str, Any], keys: Tuple[str, ...]) -> str:
    for key in keys:
        if val := args.get(key):
            return str(val)
    return ""


def _first_present_arg(args: Dict[str, Any], keys: Tuple[str, ...], fallback: Any = "") -> Any:
    for key in keys:
        if key in args:
            val = args.get(key)
            return "" if val is None else val
    return fallback


def _extract_promote_root_candidates(words: List[str], project_root: Path) -> List[_RuntimePath]:
    """Estrae le root candidate da CLI --root/--repo-root evitando spoofing di valori di flag."""
    explicit_roots: List[_RuntimePath] = []
    idx, n_words = 0, len(words)
    while 0 <= idx < n_words:
        clean_tok = words[idx]
        if clean_tok in _PROMOTE_VALUE_FLAGS:
            idx += 2
            continue
        if clean_tok in ("--root", "--repo-root") and idx + 1 < n_words:
            explicit_roots.append(_canonical_path(_resolve_target_path(words[idx + 1], project_root)))
            idx += 2
            continue
        if clean_tok.startswith(("--root=", "--repo-root=")):
            explicit_roots.append(_canonical_path(_resolve_target_path(clean_tok.split("=", 1)[1], project_root)))
        idx += 1
    if explicit_roots:
        return list(dict.fromkeys(explicit_roots))
    return list(dict.fromkeys([_resolve_effective_hub_root(project_root), _canonical_path(project_root)]))


def _is_pure_consolidate_merge_only_cmd(cmd_deobf: str) -> bool:
    from _internal.nk_hook_gate.lane_write_guard import _is_merge_only_consolidate_words
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments, _tokenize_shell_tokens, _unwrap_shell_subcommands

    saw_merge_cons = False
    for cand in (cmd_deobf, *_unwrap_shell_subcommands(cmd_deobf)):
        for seg in _split_shell_segments(cand) or [cand]:
            if (toks := _tokenize_shell_tokens(seg)) is None:
                return False
            words = [u for _, u, _ in toks]
            if has_win32_2pc_promote_tokens(words):
                if not _is_merge_only_consolidate_words(words):
                    return False
                saw_merge_cons = True
    return saw_merge_cons


def _suppress_merge_only_cli_trigger(cmd_deobf: str, masked_low: str, has_cli: bool, has_inline: bool) -> bool:
    if has_cli and not has_inline and "--merge-only" in masked_low and _is_pure_consolidate_merge_only_cmd(cmd_deobf):
        return False
    return has_cli


def _has_promote_trigger(cmd_deobf: str, cmd_low: str) -> Tuple[bool, bool]:
    from _internal.nk_hook_gate.shell_redaction import _mask_balanced_prompt_payloads

    _ = cmd_low
    masked_low = _mask_balanced_prompt_payloads(cmd_deobf, cmd_deobf).replace("\\", "/").lower()
    has_cli = "win32_2pc_engine" in masked_low and any(fl in masked_low for fl in ("--promote-staging", "--commit-train", "--consolidate-sublanes", "--broker-promote-stdin"))
    has_mcp = ("nk-sovereign-mcp" in masked_low or "nk_sovereign_mcp" in masked_low) and "nk_promote_and_refreeze" in masked_low
    has_inline = has_mcp or any(
        fn in masked_low
        for fn in (
            "promote_staging_to_production", "run_commit_train_promote", "consolidate_sublanes_and_promote",
            "append_commit_train_entry", "consolidate_post_commit", "close_active_tensor_session_post_commit",
            "materialize_changelog_fragments", "release_lane", "update_baseline_metrics",
        )
    )
    return _suppress_merge_only_cli_trigger(cmd_deobf, masked_low, has_cli, has_inline), has_inline


def _verify_direct_promote_cmd(cmd_deobf: str, cmd_low: str, project_root: Path, has_inline: bool, conv_id: str) -> Dict[str, Any]:
    if "win32_2pc_engine" in cmd_low and "--broker-promote-stdin" in cmd_low:
        return {"decision": "deny", "reason_code": "BROKER_PROMOTE_STDIN_FORBIDDEN", "reason": "Direct agent shell execution of --broker-promote-stdin is forbidden; use nk-sovereign-mcp nk_promote_and_refreeze."}
    from _internal.nk_hook_gate.lane_write_guard import verify_promote_targets_with_lanes

    return verify_promote_targets_with_lanes(cmd_deobf, project_root, has_inline, _extract_promote_root_candidates, conv_id=conv_id)


def _check_tensor_session_promote_gate(cmd_deobf: str, cmd_low: str, project_root: Path, conv_id: str = "", mcp_tool: str = "", mcp_args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Blocca --promote-staging, --commit-train, --consolidate-sublanes, --broker-promote-stdin e promote inline/MCP."""
    if mcp_tool.lower() == "nk_promote_and_refreeze":
        from _internal.nk_hook_gate.lane_write_guard import _verify_mcp_sovereign_promote

        return _verify_mcp_sovereign_promote(mcp_args or {}, project_root, conv_id)
    has_cli, has_inline = _has_promote_trigger(cmd_deobf, cmd_low)
    return _verify_direct_promote_cmd(cmd_deobf, cmd_low, project_root, has_inline, conv_id) if (has_cli or has_inline) else {}


def _simulate_patch_notes_chunks(old_txt: str, chunks: List[Any]) -> str:
    sim_txt = old_txt
    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        t_c = _first_nonempty_str(chunk, _CHUNK_TARGET_KEYS).replace("\r\n", "\n").strip()
        r_c = str(_first_present_arg(chunk, _CHUNK_REP_KEYS, "")).replace("\r\n", "\n")
        if t_c and t_c in sim_txt:
            sim_txt = sim_txt.replace(t_c, r_c)
        elif not t_c:
            sim_txt = r_c
    return sim_txt


def _simulate_patch_notes_edit(old_txt: str, args: Dict[str, Any], chunks: List[Any], new_content: str) -> str:
    norm_new = str(new_content or "").replace("\r\n", "\n")
    if chunks:
        return _simulate_patch_notes_chunks(old_txt, chunks)
    if any(args.get(k) for k in _CHUNK_TARGET_KEYS):
        tgt_s = _first_nonempty_str(args, _CHUNK_TARGET_KEYS).replace("\r\n", "\n")
        rep_s = str(_first_present_arg(args, _SINGLE_REP_KEYS, norm_new)).replace("\r\n", "\n")
        return old_txt.replace(tgt_s, rep_s) if (tgt_s and tgt_s in old_txt) else rep_s
    return norm_new


def _check_patch_notes_prepend(cand: Path, args: Dict[str, Any], chunks: List[Any], new_content: str) -> Dict[str, Any]:
    """Verifica che le modifiche a PATCH_NOTES.md preservino anchor e header storici (prepend-only)."""
    if not cand.exists():
        return {}
    old_txt = cand.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").strip()
    anchor, old_headers = _extract_first_section(old_txt), _extract_historical_headers(old_txt)
    if not old_txt or not (anchor or old_headers):
        return {}
    sim_txt = _simulate_patch_notes_edit(old_txt, args, chunks, new_content)
    norm_sim = "\n".join(ln.strip() for ln in str(sim_txt or "").splitlines() if ln.strip())
    sim_headers_set = set(_extract_historical_headers(str(sim_txt or "")))
    if not sim_txt or (anchor and anchor not in sim_txt and anchor not in norm_sim) or any(h not in sim_headers_set for h in old_headers):
        return {"decision": "deny", "reason": "PATCH_NOTES.md is prepend-only: preserve previous history."}
    return {}


def _is_canonical_patch_notes(cand: Path, base_roots: Tuple[_RuntimePath, ...]) -> bool:
    cand_c = _canonical_path(cand)
    return any(cand_c in (_canonical_path(br / "PATCH_NOTES.md"), _canonical_path(br / "nk_genome" / "PATCH_NOTES.md")) for br in base_roots)


def _resolve_write_cmd(args: Dict[str, Any], cli_cmd: str, tool_low: str) -> str:
    if direct := (cli_cmd or _first_nonempty_str(args, _CMD_KEYS)):
        return str(direct)
    if tool_low in ("manage_task", "send_command_input"):
        from _internal.nk_hook_gate.orchestration_gate import extract_manage_task_send_input_cmd

        return str(extract_manage_task_send_input_cmd(tool_low, args, cli_cmd))
    return ""


_TARGET_KEY_NORMS = frozenset(("targetfile", "path", "filepath", "absolutepath", "notebookpath", "file"))


def _is_top_target_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    s = key.strip()
    return s == "target" or s.lower().replace("_", "").replace("-", "") in _TARGET_KEY_NORMS


def _collect_dict_write_targets(mapping: Dict[str, Any]) -> Tuple[List[str], bool]:
    vals: List[str] = []
    bad_type = False
    for k, v in mapping.items():
        if not _is_top_target_key(k) or v is None:
            continue
        if not isinstance(v, str):
            bad_type = True
        elif v.strip():
            vals.append(v.strip())
    return vals, bad_type


def _walk_nested_dict(mapping: Dict[str, Any], depth: int) -> Tuple[List[str], bool]:
    vals, bad = _collect_dict_write_targets(mapping)
    for sub_v in mapping.values():
        if isinstance(sub_v, (dict, list, tuple)):
            s_vals, s_bad = _walk_nested_write_value(sub_v, depth + 1)
            vals.extend(s_vals)
            bad = bad or s_bad
    return vals, bad


def _walk_nested_write_value(val: Any, depth: int = 0) -> Tuple[List[str], bool]:
    if depth > 8:
        return [], True
    if isinstance(val, dict):
        return _walk_nested_dict(val, depth)
    if not isinstance(val, (list, tuple)):
        return [], False
    vals, bad = [], False
    for item in val:
        s_vals, s_bad = _walk_nested_write_value(item, depth + 1)
        vals.extend(s_vals)
        bad = bad or s_bad
    return vals, bad


def _iter_nested_write_targets(raw_list: Any) -> Tuple[List[str], bool]:
    if raw_list is None:
        return [], False
    if not isinstance(raw_list, list):
        vals, _ = _walk_nested_write_value(raw_list, 1)
        return vals, True
    return _walk_nested_write_value(raw_list, 0)


def _collect_top_write_targets(args: Dict[str, Any], cli_target: str) -> Tuple[List[str], bool]:
    top_vals, bad_type = _collect_dict_write_targets(args)
    if cli_target and cli_target.strip():
        top_vals.insert(0, cli_target.strip())
    return top_vals, bad_type


def _extract_all_write_targets(args: Dict[str, Any], cli_target: str) -> Tuple[List[str], bool]:
    top_vals, bad_type = _collect_top_write_targets(args, cli_target)
    conflict = bad_type or len(set(top_vals)) > 1
    out = list(dict.fromkeys(top_vals))
    for list_k, list_v in args.items():
        if isinstance(list_k, str) and list_k.strip().lower().replace("_", "").replace("-", "") in _NESTED_WRITE_LIST_KEYS:
            n_vals, n_bad = _iter_nested_write_targets(list_v)
            out.extend(n_vals)
            conflict = conflict or n_bad
    return list(dict.fromkeys(out)), conflict


def _extract_write_inputs(args: Dict[str, Any], cli_target: str, cli_cmd: str, cli_content: str, tool_low: str = "") -> Tuple[str, str, List[Any], str]:
    target = str(cli_target or _first_nonempty_str(args, _TARGET_KEYS))
    cmd = _resolve_write_cmd(args, cli_cmd, tool_low)
    raw_chunks = args.get("ReplacementChunks") if isinstance(args.get("ReplacementChunks"), list) else args.get("replacement_chunks")
    chunks = raw_chunks if isinstance(raw_chunks, list) else []
    new_content = str(cli_content or _first_nonempty_str(args, _CONTENT_KEYS))
    if not new_content and chunks:
        new_content = "\n".join(_first_nonempty_str(c, _CHUNK_REP_KEYS) for c in chunks if isinstance(c, dict))
    return target, cmd, chunks, new_content


def _evaluate_pre_command_gates(cmd_deobf: str, cmd_low: str, project_root: Path, conv_id: str = "") -> Dict[str, Any]:
    """Esegue pre_command_gate, CLI conv_id/ownership e Tensor-RSI promote gate."""
    if hallucinated_res := pre_command_gate(cmd_deobf):
        return hallucinated_res
    from _internal.nk_hook_gate.lane_write_guard import check_cli_conv_id_and_lane_ownership

    if cli_res := check_cli_conv_id_and_lane_ownership(cmd_deobf, project_root, conv_id, _extract_promote_root_candidates):
        return cli_res
    return _check_tensor_session_promote_gate(cmd_deobf, cmd_low, project_root, conv_id=conv_id)


def _is_protected_unstaged_direct_target(cand: Path, cand_parts_low: List[str]) -> bool:
    """Identifica target protetti o percorsi NK Proget/Locale/ scritti fuori da .staging/."""
    return _is_nk_proget_locale_target(cand) or any(p in ("nk_external_projects", *_PROTECTED_PROJECT_SEGMENTS) for p in cand_parts_low)


def _seg_has_unauthorized_write(seg: str, project_root: Path, conv_id: str = "") -> bool:
    """Valuta un singolo segmento shell contro scritture non autorizzate fuori da .staging/."""
    from _internal.nk_hook_gate.shell_write_detector import _has_cmd_write_indicator, _has_unstaged_temp_script_targeting_protected, _is_authorized_script_invocation

    if _is_safe_temp_git_segment(seg, project_root):
        return False
    seg_low = seg.replace("\\", "/").lower()
    is_temp_writer = _has_unstaged_temp_script_targeting_protected(seg, project_root, conv_id=conv_id)
    sanitized_seg = _sanitize_staged_tokens_in_cmd(_strip_verified_inline_py_c(seg).replace("\\", "/").lower())
    has_write_ind = is_temp_writer or _has_cmd_write_indicator(seg, project_root, conv_id=conv_id, check_temp_scripts=False)
    is_pure_pytest = ("pytest" in seg_low) and not has_write_ind
    is_auth_script = _is_authorized_script_invocation(seg, project_root)
    ext_cmd_unstage = _cmd_mentions_external_project(sanitized_seg) and not is_auth_script and not is_pure_pytest and (has_write_ind or bool(_UNSTAGE_CODE_DIR_CMD_RE.search(sanitized_seg)))
    local_cmd_unstage = not is_auth_script and bool(_UNSTAGE_CODE_DIR_CMD_RE.search(sanitized_seg)) and has_write_ind
    return ext_cmd_unstage or local_cmd_unstage or (is_temp_writer and not is_auth_script)


def _has_unauthorized_shell_write(cmd: str, project_root: Path, conv_id: str = "") -> bool:
    """Valuta ogni segmento shell isolatamente consentendo cloni git isolati in %TEMP%."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments
    return any(_seg_has_unauthorized_write(seg, project_root, conv_id=conv_id) for seg in (_split_shell_segments(cmd) or [cmd]))


def _check_shell_write_and_lane_gate(cmd: str, project_root: Path, conv_id: str, cmd_deobf: str = "") -> Dict[str, Any]:
    """Verifica scritture shell non autorizzate e isolamento cross-lane verso .staging/lanes/."""
    if _has_unauthorized_shell_write(cmd, project_root, conv_id=conv_id):
        return {"decision": "deny", "reason": "Direct write to src_app/, app/, or tests/ outside .staging/ is blocked; stage and promote via win32_2pc_engine.py."}
    from _internal.nk_hook_gate.lane_write_guard import check_shell_lane_write_authorization

    return check_shell_lane_write_authorization(cmd_deobf or cmd, project_root, conv_id)


def _check_direct_write_preconditions(cand: Path, project_root: Path, conv_id: str, strict_external: bool, *, raw_target: str = "") -> Optional[Dict[str, Any]]:
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    from _internal.nk_hook_gate.turbo_policy_guard import is_nk_hooks_write_target, is_out_of_workspace_write_denied

    if is_nk_hooks_write_target(cand):
        return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Direct write to nk_hooks/nk_parallel/nk_mission_hub state directory is forbidden."}
    if _is_cabina_workspace_root(project_root) and not _is_cabina_data_subpath(cand, project_root, raw_target=raw_target):
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "Cabina Control Plane workspace allows writes only to state/, lab/, triage/ data files; delegate code edits to NK Hub."}
    if _is_valid_staging_path(cand, project_root):
        from _internal.nk_hook_gate.lane_write_guard import check_lane_write_authorization

        return check_lane_write_authorization(cand, project_root, conv_id)
    return is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external)


def _classify_direct_file_write_target(target: str, project_root: Path, args: Dict[str, Any], chunks: List[Any], new_content: str, conv_id: str, strict_external: bool = False) -> Dict[str, Any]:
    cand = _resolve_target_path(target, project_root)
    if (pre_den := _check_direct_write_preconditions(cand, project_root, conv_id, strict_external, raw_target=target)) is not None:
        return pre_den
    cand_parts_low, cand_name_low = [p.lower().rstrip(". ") for p in cand.parts], cand.name.lower().split(":", 1)[0].rstrip(". ")
    base_roots = (_resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT))
    if cand_name_low == "patch_notes.md" and _is_canonical_patch_notes(cand, base_roots):
        return _check_patch_notes_prepend(cand, args, chunks, new_content)
    if _is_whitelisted_outside_staging(cand, project_root):
        from _internal.nk_hook_gate.lane_write_guard import check_lane_plan_write_authorization

        return check_lane_plan_write_authorization(cand, project_root, conv_id)
    if _is_protected_unstaged_direct_target(cand, cand_parts_low):
        return {"decision": "deny", "reason": "Direct write outside .staging/ to protected code or test directories is blocked; stage and promote via win32_2pc_engine.py."}
    if any(cand == base_r or base_r in cand.parents for base_r in base_roots):
        return {"decision": "deny", "reason": "Default-deny: direct write inside project root outside .staging/ is forbidden ([RULE-00])."}
    return {}


def _is_ro_fast_gate_bypassed_args(tool_low: str, args: Dict[str, Any]) -> bool:
    if _has_unsafe_readonly_args(args):
        return True
    return tool_low in ("list_resources", "read_resource") and isinstance(args, dict) and any(k in args for k in _RESOURCE_MCP_ROUTED_KEYS)


def _check_readonly_fast_gate(tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path, cli_target: str, cli_cmd: str, cli_content: str, conv_id: str = "") -> Optional[Dict[str, Any]]:
    if tool_low not in _READ_ONLY_TOOLS_SET:
        return None
    from _internal.nk_hook_gate.turbo_policy_guard import check_readonly_tool_confidentiality

    if conf_den := check_readonly_tool_confidentiality(tool_name, args, project_root, conv_id=conv_id):
        return conf_den
    return {} if (not cli_target and not cli_cmd and not cli_content and not _is_ro_fast_gate_bypassed_args(tool_low, args)) else None


def _eval_write_target_and_cmd(target: str, cmd: str, cmd_deobf: str, cmd_low: str, project_root: Path, args: Dict[str, Any], chunks: List[Any], new_content: str, conv_id: str, strict_external: bool) -> Dict[str, Any]:
    all_targets, has_conflict = _extract_all_write_targets(args, target)
    if has_conflict:
        return {"decision": "deny", "reason_code": "DUAL_KEY_TARGET_SMUGGLING", "reason": "Conflicting target keys detected in tool payload (fail-closed)."}
    for t_item in all_targets:
        if prot_t := _classify_protected_target(t_item, "", project_root, strict_external=strict_external, conv_id=conv_id):
            return prot_t
        if tgt_res := _classify_direct_file_write_target(t_item, project_root, args, chunks, new_content, conv_id, strict_external=strict_external):
            return tgt_res
    if cmd_low:
        if prot_c := _classify_protected_target("", cmd, project_root, strict_external=strict_external, conv_id=conv_id):
            return prot_c
        return _check_shell_write_and_lane_gate(cmd, project_root, conv_id, cmd_deobf=cmd_deobf)
    return {}


def _check_crit01_or_readonly(tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path, cli_target: str, cli_cmd: str, cli_content: str, payload: Dict[str, Any], conv_id: str = "") -> Optional[Dict[str, Any]]:
    if tool_low in ("call_mcp_tool", "list_resources", "read_resource") or tool_low.startswith("mcp_"):
        from _internal.nk_hook_gate.orchestration_gate import _check_leaf_subagent_mcp_crit01
        if (crit01_den := _check_leaf_subagent_mcp_crit01(tool_name, payload)) is not None:
            return crit01_den
    return _check_readonly_fast_gate(tool_name, tool_low, args, project_root, cli_target, cli_cmd, cli_content, conv_id=conv_id)


def _check_mcp_or_orch_dispatch(tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path, cli_target: str, cli_cmd: str, payload: Dict[str, Any], conv_id: str, strict_external: bool) -> Optional[Dict[str, Any]]:
    has_mcp = (
        tool_low in ("call_mcp_tool", "list_resources", "read_resource")
        or tool_low.startswith("mcp_")
        or (not cli_cmd and not cli_target and any(k in args for k in ("ServerName", "server_name", "serverName", "mcp_tool_name", "mcpToolName")))
    )
    if has_mcp:
        from _internal.nk_hook_gate.orchestration_gate import _classify_mcp_tool_call
        return _classify_mcp_tool_call(args, project_root, fallback_tool_name=tool_name, conv_id=conv_id, strict_external=strict_external, payload=payload)
    if tool_low in ("define_subagent", "invoke_subagent", "run_workflow", "swarm"):
        from _internal.nk_hook_gate.orchestration_gate import check_orchestration_tool_gate
        return check_orchestration_tool_gate(tool_name, tool_low, args, project_root, payload=payload, conv_id=conv_id)
    if tool_low in ("browser_subagent", "open_browser_url"):
        from _internal.nk_hook_gate.orchestration_gate import check_browser_tool_gate
        return check_browser_tool_gate(tool_name, args, project_root, conv_id, payload=payload)
    return None


def _extract_mcp_night_info(tool_low: str, args: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    raw_mcp_t = str(args.get("ToolName") or args.get("toolName") or args.get("mcp_tool_name") or "").strip()
    if not raw_mcp_t and tool_low.startswith("mcp_"):
        for known in ("nk_git_push", "nk_promote_and_refreeze", "nk_queue_and_handoff", "nk_session_grant_control", "nk_tensor_rsi_step"):
            if tool_low == known or tool_low.endswith(f"_{known}"):
                raw_mcp_t = known
                break
        if not raw_mcp_t:
            raw_mcp_t = tool_low
    raw_args = args.get("Arguments") if "Arguments" in args else args.get("arguments")
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            raw_args = parsed if isinstance(parsed, dict) else {}
        except ValueError:
            raw_args = {}
    return raw_mcp_t, (raw_args if isinstance(raw_args, dict) else {})


def _handle_write_gate_inner(tool_name: str, tool_low: str, args: Dict[str, Any], payload: Dict[str, Any], project_root: Path, strict_external: bool, cli_target: str, cli_cmd: str, cli_content: str, conv_id: str) -> Dict[str, Any]:
    if (pre_den := _check_crit01_or_readonly(tool_name, tool_low, args, project_root, cli_target, cli_cmd, cli_content, payload, conv_id=conv_id)) is not None:
        return pre_den
    target, cmd, chunks, new_content = _extract_write_inputs(args, cli_target, cli_cmd, cli_content, tool_low=tool_low)
    mcp_tool, mcp_args = _extract_mcp_night_info(tool_low, args)
    from _internal.nk_hook_gate.night_policy import check_night_pretooluse_hard_deny

    if night_den := check_night_pretooluse_hard_deny(tool_low, cmd, project_root, conv_id, target=target, mcp_tool=mcp_tool, mcp_args=mcp_args):
        return night_den
    if (disp_res := _check_mcp_or_orch_dispatch(tool_name, tool_low, args, project_root, cli_target, cli_cmd, payload, conv_id, strict_external)) is not None:
        return disp_res
    cmd_deobf, cmd_low = "", ""
    if cmd.strip():
        from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks
        cmd_deobf = _deobfuscate_ps_backticks(cmd)
        cmd_low = cmd_deobf.replace("\\", "/").lower()
        if pre_res := _evaluate_pre_command_gates(cmd_deobf, cmd_low, project_root, conv_id=conv_id):
            return pre_res
    return _eval_write_target_and_cmd(target, cmd, cmd_deobf, cmd_low, project_root, args, chunks, new_content, conv_id, strict_external)


def _handle_write_gate(payload: Dict[str, Any], project_root: Path, strict_external: bool, cli_target: str, cli_cmd: str, cli_content: str, conv_id: str = "") -> Dict[str, Any]:
    """Valuta la sicurezza delle scritture su file, CRIT-01 foglia o dei comandi prima dell'esecuzione."""
    from _internal.nk_hook_gate.turbo_policy_guard import _HARD_DENY_CTX

    tool_call, tool_name = _extract_tool_identity(payload)
    tool_low, args = tool_name.lower(), _extract_args_dict(payload, tool_call)
    ctx_tok = _HARD_DENY_CTX.set((conv_id, tool_name or "run_command"))
    try:
        return _handle_write_gate_inner(tool_name, tool_low, args, payload, project_root, strict_external, cli_target, cli_cmd, cli_content, conv_id)
    finally:
        _HARD_DENY_CTX.reset(ctx_tok)


def evaluate_pre_tool_use(payload: Dict[str, Any], project_root: Optional[Path] = None, *, strict_external: bool = False, conv_id: str = "") -> Dict[str, Any]:
    """Valuta un payload PreToolUse restituendo un dict normalizzato con chiave decision."""
    if not isinstance(payload, dict):
        return {"decision": "deny", "reason": "Invalid PreToolUse payload."}
    eff_root = _RuntimePath(project_root) if project_root is not None else _RuntimePath.cwd()
    res = _handle_write_gate(payload, eff_root, strict_external, "", "", "", conv_id=conv_id)
    return res if "decision" in res else {"decision": "allow"}
