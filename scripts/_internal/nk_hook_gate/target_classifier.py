"""Classificazione principale dei target protetti, guardie Online e comandi shell."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from _internal.nk_hook_gate.classifier_redirections import (
    _check_inline_python_ast_blocks,
    _classify_non_redirection_write_targets,
    _classify_redirection_target_violation,
    _extract_candidate_write_targets,  # noqa: F401
    _looks_like_write_path_candidate,  # noqa: F401
)
from _internal.nk_hook_gate.constants import (
    _DESTRUCTIVE_GIT_RE,
    _DYNAMIC_PS_EXEC_RE,
    _ENCODED_CMD_RE,
    _FS_PATH_PREFIX_RE,
    _PROTECTED_DIR_CMD_RE,
    _PS_COMMAND_WRAPPER_RE,
    _SHELL_CMD_START_RE,
    _WORKSPACE_ROOT,
    _strip_wrapping_quotes,
    extract_cd_target,  # noqa: F401
)
from _internal.nk_hook_gate.constants_patterns import has_stdin_shell_exec
from _internal.nk_hook_gate.guard_helpers_v4 import check_unbalanced_quotes_fail_closed  # noqa: F401
from _internal.nk_hook_gate.path_safety import (
    _deny_online_readonly,
    _has_ancestor_reparse_escape,
    _has_ntfs_ads_stream,
    _is_nk_proget_online_target,
    _is_safe_redirection_target,
    _is_valid_staging_path,
    _is_whitelisted_outside_staging,
    _resolve_target_path,
    _sanitize_staged_tokens_in_cmd,
)
from _internal.nk_hook_gate.target_classifier_helpers import (  # noqa: F401
    _CD_INLINE_PREFIXES,
    _CD_SKIP_FLAGS,
    _LOCK_NAMES,
    _ONLINE_GIT_WRITE_RE,
    _ONLINE_MUTATING_SCRIPT_RE,
    _ONLINE_ORACLE_WRITE_RE,
    _ORACLE_LOCK_FREEZE_RE,
    _ORACLE_LOCK_VERIFY_RE,
    _PLATFORM_CMD_PYTEST_RE,
    _PYTEST_DIRECT_CMD_RE,
    _check_cmd_online_mutation,
    _check_online_or_malformed_quotes,
    _classify_gov_target_artifact,
    _classify_isolated_pytest_violation,
    _classify_oracle_lock_cli_cmd,
    _classify_oracle_lock_seg,
    _classify_shell_gov_artifact_write,
    _find_seg_python_script,
    _has_online_mut_trigger,
    _invoked_safe_runner_basename,
    _is_temp_root_path,
    _pick_oracle_lock_verdict,
    _segment_targets_temp_isolated,
    _segments_cd_into_online,
    _strip_invoked_python_script_path,
)


def _check_cmd_early_blocks(cmd_str: str, cmd_deobf: str, project_root: Path, conv_id: str = "") -> Tuple[Optional[Dict[str, Any]], bool]:
    """Esegue i controlli prioritari Online lock, quote fail-closed, stdin shell, AST inline e pytest isolato su cmd_str."""
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _split_shell_segments, _tokenize_shell_tokens, _unwrap_shell_subcommands
    if (online_denial := _check_online_or_malformed_quotes(cmd_str, cmd_deobf, project_root)) is not None:
        return online_denial, False
    if any(has_stdin_shell_exec(c, _split_shell_segments, _tokenize_shell_tokens, _norm_cmd_verb) for c in (cmd_str, cmd_deobf, *_unwrap_shell_subcommands(cmd_str))):
        return {"decision": "deny", "reason": "Piped or stdin shell execution (| powershell / | pwsh / | cmd / -Command -) is forbidden in run_command."}, False
    inline_py_denial, saw_python_c = _check_inline_python_ast_blocks(cmd_str, cmd_deobf, project_root, conv_id=conv_id)
    if inline_py_denial is not None:
        return inline_py_denial, saw_python_c
    return _classify_isolated_pytest_violation(cmd_str, cmd_deobf, project_root), saw_python_c


def _classify_resolved_file_target(cand: Path, project_root: Path) -> Optional[Dict[str, Any]]:
    """Classifica un percorso risolto rispetto a Online lock, .wal, staging, lock e dir protette."""
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    cand_parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    cand_name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")

    if ".wal" in cand_parts_low:
        return {"decision": "deny", "reason": "Direct write to .wal/ transaction logs is forbidden."}
    if _is_valid_staging_path(cand, project_root):
        return {}
    if gov_res := _classify_gov_target_artifact(cand, cand_parts_low, cand_name_low):
        return gov_res
    if cand_name_low == "patch_notes.md" or _is_whitelisted_outside_staging(cand, project_root):
        return {}
    if any(p in ("scripts", ".agents", "nk_genome", "schemas", "tests", "oracle_holdout", "benchmark_suite") for p in cand_parts_low):
        return {"decision": "deny", "reason": "Direct write to protected governance/code directories outside .staging/ is blocked; stage in .staging/ and promote via win32_2pc_engine.py."}
    return None


def _classify_cmd_lock_and_gov_write(
    cmd_low: str, sanitized_cmd: str, has_write_ind: bool, saw_python_c: bool = False
) -> Optional[Dict[str, Any]]:
    """Valuta comandi shell relativi a oracle-lock CLI e scritture su artifact di governance."""
    _ = saw_python_c
    if (cli_res := _classify_oracle_lock_cli_cmd(cmd_low, has_write_ind)) is not None:
        return cli_res
    if not has_write_ind:
        return None
    return _classify_shell_gov_artifact_write(sanitized_cmd)


def _classify_cmd_segments(cmd_deobf: str, project_root: Path, saw_python_c: bool) -> Optional[Dict[str, Any]]:
    """Valuta indicatori di scrittura, governance e directory protette per singolo segmento shell."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments
    from _internal.nk_hook_gate.shell_write_detector import _has_cmd_write_indicator, _is_authorized_script_invocation

    pending_ask: Optional[Dict[str, Any]] = None
    for seg in _split_shell_segments(cmd_deobf) or [cmd_deobf]:
        seg_low = seg.replace("\\", "/").lower()
        seg_has_write = _has_cmd_write_indicator(seg, project_root)
        sanitized_seg = _sanitize_staged_tokens_in_cmd(seg_low)
        if (cmd_gov_res := _classify_cmd_lock_and_gov_write(seg_low, sanitized_seg, seg_has_write, saw_python_c)) is not None:
            if cmd_gov_res.get("decision") == "deny":
                return cmd_gov_res
            if cmd_gov_res.get("decision") == "ask":
                pending_ask = pending_ask or cmd_gov_res
                continue
            if cmd_gov_res == {}:
                continue
        if not _is_authorized_script_invocation(seg, project_root) and seg_has_write:
            protected_scan_seg = _strip_invoked_python_script_path(sanitized_seg)
            if _PROTECTED_DIR_CMD_RE.search(protected_scan_seg):
                return {"decision": "deny", "reason": "Direct shell write to scripts/, .agents/, or nk_genome/ outside .staging/ is blocked; stage in .staging/ and promote via win32_2pc_engine.py."}
            if (b1_viol := _classify_non_redirection_write_targets(seg, project_root)) is not None:
                return b1_viol
    return pending_ask


def _classify_protected_target(target: str, cmd: str = "", project_root: Path = _WORKSPACE_ROOT, strict_external: bool = False, conv_id: str = "") -> Dict[str, Any]:
    """Classifica i target protetti, i flag di override e i comandi shell malevoli."""
    target_str = str(target or "").strip()
    if not cmd and target_str:
        from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks

        target_deobf = _deobfuscate_ps_backticks(target_str)
        target_low = target_deobf.lower()
        if "-encodedcommand" in target_low or _ENCODED_CMD_RE.search(target_deobf) or _PS_COMMAND_WRAPPER_RE.search(target_deobf) or (not _FS_PATH_PREFIX_RE.match(_strip_wrapping_quotes(target_str)) and _SHELL_CMD_START_RE.match(target_deobf)):
            cmd, target = target, ""
    cmd_str = str(cmd or "")
    if cmd_str:
        from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks, _extract_archive_targets, _extract_output_flag_targets, _extract_redirection_targets, _has_unquoted_ps_backtick_obfuscation, _unwrap_shell_subcommands
        from _internal.nk_hook_gate.shell_write_detector import _check_governance_override_denial, _has_unstaged_temp_script_targeting_protected
        cmd_deobf = _deobfuscate_ps_backticks(cmd_str)
        if (gov_denial := _check_governance_override_denial(cmd_str, cmd_deobf, project_root)) is not None:
            return gov_denial
        if ("\n" in cmd_str or "\r" in cmd_str) and re.search(r"\b(?:python(?:3)?|py)(?:\.exe)?\b[^\n\r]*\s-c\b", cmd_deobf, re.IGNORECASE):
            return {"decision": "deny", "reason": "Multi-line python -c one-liner is forbidden ([RULE-01]); write a script in scratch/ or %TEMP%\\nk_diagnostics\\."}
        if _has_unquoted_ps_backtick_obfuscation(cmd_str):
            return {"decision": "deny", "reason": "Obfuscated PowerShell backtick command execution is forbidden in run_command."}
        for candidate_cmd in (cmd_str, cmd_deobf, *_unwrap_shell_subcommands(cmd_str)):
            if _ENCODED_CMD_RE.search(candidate_cmd) or _DYNAMIC_PS_EXEC_RE.search(candidate_cmd):
                return {"decision": "deny", "reason": "Obfuscated PowerShell -EncodedCommand / Invoke-Expression (iex) / dynamic & call is forbidden in run_command."}
            if _DESTRUCTIVE_GIT_RE.search(candidate_cmd):
                return {"decision": "deny", "reason": "Destructive git command (checkout/restore/reset --hard/clean -f) is forbidden."}
        early_denial, saw_python_c = _check_cmd_early_blocks(cmd_str, cmd_deobf, project_root, conv_id=conv_id)
        if early_denial is not None:
            return early_denial
    else:
        cmd_deobf, saw_python_c = "", False
    if target and target.strip():
        if _has_ntfs_ads_stream(target):
            return {"decision": "deny", "reason": "NTFS Alternate Data Streams (:) are forbidden in file targets."}
        if _has_ancestor_reparse_escape(target, project_root):
            return {"decision": "deny", "reason": "Symlink or reparse point escape on target or ancestor path is forbidden (anti-TOCTOU)."}
        if (target_res := _classify_resolved_file_target(_resolve_target_path(target, project_root), project_root)) is not None:
            return target_res
    if cmd_deobf:
        all_redir_and_out = _extract_redirection_targets(cmd_str) + _extract_output_flag_targets(cmd_str) + _extract_archive_targets(cmd_str)
        for rt in all_redir_and_out:
            if not _is_safe_redirection_target(rt, project_root) and (viol := _classify_redirection_target_violation(rt, project_root)) is not None:
                return viol
        if _has_unstaged_temp_script_targeting_protected(cmd_str, project_root):
            return {"decision": "deny", "reason": "Execution of unstaged Temp/scratch script targeting protected paths outside .staging/ is blocked."}
        if (seg_res := _classify_cmd_segments(cmd_deobf, project_root, saw_python_c)) is not None:
            return seg_res
    return {}


__all__ = [
    "_check_inline_python_ast_blocks", "_classify_isolated_pytest_violation", "_classify_non_redirection_write_targets",
    "_classify_protected_target", "_classify_redirection_target_violation", "_extract_candidate_write_targets", "_looks_like_write_path_candidate",
]
