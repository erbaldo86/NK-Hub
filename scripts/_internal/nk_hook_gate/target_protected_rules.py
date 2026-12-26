# [ROLE]: Protected shell rules for Online lock, oracle-lock, inline AST, pytest, and env tamper.
"""Regole protette per Online/EX-06, oracle-lock CLI, inline python -c AST, pytest ed env."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_hook_gate import CommandContext
from _internal.nk_hook_gate.constants import (
    _CD_SHELL_VERBS,
    _DESTRUCTIVE_GIT_RE,
    _DYNAMIC_PS_EXEC_RE,
    _ENCODED_CMD_RE,
    _GOV_ENV_VAR_PAT,
    _PS_ENV_ALIAS_START_PAT,
    _PS_ENV_MUT_CMDLETS,
    _PS_ENV_PROV_PAT,
    _PYTEST_CLOUD_DRIVE_MARKERS,
    _PYTEST_ISOLATED_SAFE_RUNNERS,
    _strip_wrapping_quotes,
    extract_cd_target,
    has_stdin_shell_exec,
)
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _cmd_mentions_nk_proget_online,
    _cmd_mentions_protected_local_appdata,
    _deny_local_appdata_nk,
    _deny_online_readonly,
    _is_cabina_workspace_root,
    _is_nk_proget_online_target,
    _is_temp_root_path,
    _resolve_effective_hub_root,
    _resolve_target_path,
)
from _internal.nk_hook_gate.shell_tokenize import (
    _split_ps_statements_and_pipes,
    _strip_ps_redirections,
)
from _internal.nk_hook_gate.target_staging_rules import (
    _CABINA_GIT_VAR_RE,
    _CD_INLINE_PREFIXES,
    _CD_SKIP_FLAGS,
    _LOCK_NAMES,
    _invoked_safe_runner_basename,
    _matches_cabina_git_env,
)

_PYTEST_DIRECT_CMD_RE = re.compile(
    r"(?:^|[;&|(\n\r]\s*|&&\s*|\|\|\s*)(?:[\"']?[^\s\"';|&]*[/\\])?pytest(?:\.exe)?(?=$|\s)"
    r"|(?:^|\s)-m\s+pytest(?=$|\s)",
    re.IGNORECASE,
)
_PLATFORM_CMD_PYTEST_RE = re.compile(
    r"--cmd(?:=|\s+)[\"']?[^\n\"']*?\bpytest(?:\.exe)?(?=$|\s)", re.IGNORECASE
)
_ONLINE_MUTATING_SCRIPT_RE = re.compile(
    r"\b(?:win32_2pc_engine(?:\.py)?|nk_session_bootstrap(?:\.py)?[^\n;|&]*--scaffold-external"
    r"|external_project_scaffolder(?:\.py)?)\b",
    re.IGNORECASE,
)
_ONLINE_ORACLE_WRITE_RE = re.compile(
    r"\boracle-lock\b[^\n;|&]*\b(?:freeze|create|seal-local)\b", re.IGNORECASE
)
_ORACLE_LOCK_FREEZE_RE = re.compile(
    r"\boracle-lock\b[^\n;|&]*?\b(?:freeze|create|seal-local)(?=$|\s)", re.IGNORECASE
)
_ORACLE_LOCK_VERIFY_RE = re.compile(r"\boracle-lock\b[^\n;|&]*?\bverify(?=$|\s)", re.IGNORECASE)
_PS_ENV_PROV_RE = re.compile(_PS_ENV_PROV_PAT, re.IGNORECASE)
_GOV_ENV_VAR_RE = re.compile(
    rf"(?:{_PS_ENV_PROV_PAT}[^\s\"';|&}}]*?\b{_GOV_ENV_VAR_PAT}\b"
    rf"|(?<![/\\.])(?<!\$env:)(?<!\$\{{env:)\b{_GOV_ENV_VAR_PAT}\b(?![/\\.]))",
    re.IGNORECASE,
)
_LS_ADDR_VAR_RE = re.compile(
    rf"(?:{_PS_ENV_PROV_PAT}[^\s\"';|&}}]*?\bANTIGRAVITY_LS_ADDRESS\b"
    rf"|(?<![/\\.])\bANTIGRAVITY_LS_ADDRESS\b(?![/\\.]))",
    re.IGNORECASE,
)
_PS_ENV_MUT_SEG_RE = re.compile(
    rf"(?:\b{_PS_ENV_MUT_CMDLETS}\b|{_PS_ENV_ALIAS_START_PAT})",
    re.IGNORECASE,
)
_SHELL_GOV_ARTIFACT_RULES: Tuple[Tuple[str, str], ...] = (
    (
        "commit_train",
        "Direct write to nk_tracking/commit_train/ outside .staging/ is forbidden.",
    ),
    (
        "quality_baseline.json",
        "Direct shell write to quality_baseline.json outside .staging/ is forbidden.",
    ),
    (
        "patch_notes.md",
        "Destructive shell write to PATCH_NOTES.md is forbidden; use prepend-only edit_file.",
    ),
)


def _is_seg_isolated_pytest_violation(
    cmd_str: str, seg: str, proj_is_temp: bool, proj_markers: set[str], temp_sys: str
) -> bool:
    """Valuta un singolo segmento shell contro [RULE-WIN32-ISOLATED-PYTEST] (solo cloud mount)."""
    from _internal.nk_hook_gate.shell_write_detector import (
        _mask_balanced_prompt_payloads,
        _strip_readonly_search_patterns,
    )

    seg_clean = _strip_readonly_search_patterns(_mask_balanced_prompt_payloads(cmd_str, seg))
    seg_low = seg_clean.replace("\\", "/").lower()
    is_pr_cmd = (
        "platform_runner.py" in seg_low
        and "--pytest-isolated" not in seg_low
        and bool(_PLATFORM_CMD_PYTEST_RE.search(seg_low))
    )
    if not (_PYTEST_DIRECT_CMD_RE.search(seg_low) or is_pr_cmd):
        return False
    invoked_runner = _invoked_safe_runner_basename(seg_clean)
    if (
        invoked_runner == "platform_runner.py" and "--pytest-isolated" in seg_low.split()
    ) or invoked_runner in _PYTEST_ISOLATED_SAFE_RUNNERS:
        return False
    _ = proj_is_temp, proj_markers, temp_sys
    return any(m in seg_low for m in _PYTEST_CLOUD_DRIVE_MARKERS)


def _classify_isolated_pytest_violation(
    cmd_str: str, cmd_deobf: str, project_root: Path
) -> Optional[Dict[str, Any]]:
    """Blocca pytest diretto su Drive FS o Hub fuori %TEMP% ([RULE-WIN32-ISOLATED-PYTEST])."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments, _unwrap_shell_subcommands

    proj_canon, eff_root = _canonical_path(project_root), _resolve_effective_hub_root(project_root)
    proj_is_temp = _is_temp_root_path(proj_canon) and _is_temp_root_path(eff_root)
    proj_markers = {
        proj_canon.as_posix().lower(),
        eff_root.as_posix().lower(),
        str(project_root).replace("\\", "/").lower(),
    } - {"", "/"}
    temp_sys = _canonical_path(tempfile.gettempdir()).as_posix().lower()
    for cand in [cmd_str, cmd_deobf, *_unwrap_shell_subcommands(cmd_str)]:
        for seg in _split_shell_segments(cand) or [cand]:
            if _is_seg_isolated_pytest_violation(
                cmd_str, seg, proj_is_temp, proj_markers, temp_sys
            ):
                return {
                    "decision": "deny",
                    "reason": (
                        "[RULE-WIN32-ISOLATED-PYTEST] Direct pytest execution on Drive FS / Hub "
                        "outside %TEMP% is blocked; use python -B -u scripts/platform_runner.py "
                        "--pytest-isolated --targets ..."
                    ),
                }
    return None


def _cd_enters_online(seg: str, cd_arg: str, cwd: Path) -> Tuple[Path, bool]:
    new_cwd = _resolve_target_path(cd_arg, cwd)
    return new_cwd, (_is_nk_proget_online_target(new_cwd) or _cmd_mentions_nk_proget_online(seg))


def _segments_cd_into_online(cand: str, project_root: Path) -> bool:
    """Traccia cd/cd/d/Set-Location nei segmenti per rilevare ingressi in NK Proget/Online/."""
    from _internal.nk_hook_gate.shell_parser import (
        _norm_cmd_verb,
        _split_shell_segments,
        _tokenize_shell_tokens,
    )

    cwd = project_root
    for seg in _split_shell_segments(cand) or [cand]:
        if (toks := _tokenize_shell_tokens(seg)) is None:
            if "online" in seg.lower():
                return True
            continue
        cd_arg = (
            extract_cd_target(
                toks, _norm_cmd_verb, _CD_SHELL_VERBS, _CD_SKIP_FLAGS, _CD_INLINE_PREFIXES
            )
            if toks
            else ""
        )
        if cd_arg:
            cwd, entered = _cd_enters_online(seg, cd_arg, cwd)
            if entered:
                return True
    return False


def _has_online_mut_trigger(cand_clean: str, has_mut: bool) -> bool:
    """Verifica trigger di scrittura su Online per segmento ripulito (allowlist RO per git)."""
    if (
        has_mut
        or _ONLINE_MUTATING_SCRIPT_RE.search(cand_clean)
        or _ONLINE_ORACLE_WRITE_RE.search(cand_clean)
    ):
        return True
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_git_seg, _split_verb_rest

    verb, rest = _split_verb_rest(cand_clean)
    return verb == "git" and not _is_safe_ro_git_seg(rest)


def _seg_mutates_online(cmd_str: str, seg: str, cd_online: bool) -> bool:
    from _internal.nk_hook_gate.shell_parser import (
        _extract_archive_targets,
        _extract_output_flag_targets,
        _extract_redirection_targets,
        _norm_cmd_verb,
        _split_shell_segments,
        _tokenize_shell_tokens,
    )
    from _internal.nk_hook_gate.shell_write_detector import (
        _has_non_redirection_write_indicator,
        _mask_balanced_prompt_payloads,
        _strip_readonly_search_patterns,
    )

    seg_rt = (
        _extract_redirection_targets(seg)
        + _extract_output_flag_targets(seg)
        + _extract_archive_targets(seg)
    )
    has_non_null_redir = any(
        _strip_wrapping_quotes(rt).replace("\\", "/").lower() not in ("nul", "/dev/null", "$null")
        for rt in seg_rt
    )
    seg_mut = (
        _has_non_redirection_write_indicator(seg)
        or has_non_null_redir
        or has_stdin_shell_exec(seg, _split_shell_segments, _tokenize_shell_tokens, _norm_cmd_verb)
    )
    seg_clean = _strip_readonly_search_patterns(_mask_balanced_prompt_payloads(cmd_str, seg))
    return (_cmd_mentions_nk_proget_online(seg_clean) or cd_online) and _has_online_mut_trigger(
        seg_clean, seg_mut
    )


def _check_cmd_online_mutation(
    cmd_str: str, cmd_deobf: str, project_root: Path
) -> Optional[Dict[str, Any]]:
    """Blocca mutazioni shell per-segmento verso Online/ (senza falsi positivi cross-segmento)."""
    from _internal.nk_hook_gate.shell_parser import (
        _extract_archive_targets,
        _extract_output_flag_targets,
        _extract_redirection_targets,
        _split_shell_segments,
        _unwrap_shell_subcommands,
    )

    cands = (cmd_str, cmd_deobf, *_unwrap_shell_subcommands(cmd_str))
    for cand in cands:
        all_rts = (
            _extract_redirection_targets(cand)
            + _extract_output_flag_targets(cand)
            + _extract_archive_targets(cand)
        )
        if any(
            _cmd_mentions_nk_proget_online(rt)
            or _is_nk_proget_online_target(_resolve_target_path(rt, project_root))
            for rt in all_rts
        ):
            return _deny_online_readonly()
    for cand in cands:
        cd_online = _segments_cd_into_online(cand, project_root)
        if any(
            _seg_mutates_online(cmd_str, seg, cd_online)
            for seg in (_split_shell_segments(cand) or [cand])
        ):
            return _deny_online_readonly()
    return None


def _classify_oracle_lock_seg(seg_low: str, seg_has_write_ind: bool) -> Optional[Dict[str, Any]]:
    """Valuta un singolo segmento shell per nk_transcript_tools.py oracle-lock."""
    if "nk_transcript_tools.py" not in seg_low or "oracle-lock" not in seg_low:
        return None
    if m_freeze := _ORACLE_LOCK_FREEZE_RE.search(seg_low):
        if "seal-local" in m_freeze.group(0):
            return {
                "decision": "deny",
                "reason": (
                    "Re-sealing EX-06 governance lock via CLI is forbidden; "
                    "operator-only outside agent session ([RULE-ORACLE-LOCK])."
                ),
            }
        if "holdout" in seg_low or "tests_holdout_lock" in seg_low:
            return {
                "decision": "deny",
                "reason": "Mutating holdout oracle lock via CLI is forbidden ([RULE-ORACLE-LOCK]).",
            }
        return {
            "decision": "deny",
            "reason": (
                "Re-freezing oracle_lock.json via CLI is forbidden; "
                "refreeze happens only inside 2PC L1 ([RULE-ORACLE-LOCK])."
            ),
        }
    return (
        ({} if not seg_has_write_ind else None) if _ORACLE_LOCK_VERIFY_RE.search(seg_low) else None
    )


def _pick_oracle_lock_verdict(results: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for dec in ("deny", "ask"):
        if (hit := next((r for r in results if r.get("decision") == dec), None)) is not None:
            return hit
    return {} if any(r == {} for r in results) else None


def _classify_oracle_lock_cli_cmd(cmd_low: str, has_write_ind: bool) -> Optional[Dict[str, Any]]:
    """Gestisce il gate CLI nk_transcript_tools.py oracle-lock (verify/freeze/create)."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments

    verdicts = [
        res
        for seg in (_split_shell_segments(cmd_low) or [cmd_low])
        if (res := _classify_oracle_lock_seg(seg, has_write_ind)) is not None
    ]
    return _pick_oracle_lock_verdict(verdicts)


def _classify_shell_gov_artifact_write(sanitized_cmd: str) -> Optional[Dict[str, Any]]:
    """Blocca scritture shell dirette su lock, EX-06, tracking, quality_baseline e PATCH_NOTES."""
    if _cmd_mentions_protected_local_appdata(sanitized_cmd):
        return _deny_local_appdata_nk()
    if any(lf in sanitized_cmd for lf in _LOCK_NAMES):
        return {
            "decision": "deny",
            "reason": (
                "Direct write to oracle_lock.json outside .staging/ "
                "is forbidden ([RULE-ORACLE-LOCK])."
            ),
        }
    if "tensor_sessions" in sanitized_cmd or (
        "nk_tracking" in sanitized_cmd and "active.json" in sanitized_cmd
    ):
        return {
            "decision": "deny",
            "reason": (
                "Direct write to nk_tracking/tensor_sessions/ or ACTIVE.json "
                "outside .staging/ is forbidden."
            ),
        }
    for marker, reason in _SHELL_GOV_ARTIFACT_RULES:
        if marker in sanitized_cmd:
            return {"decision": "deny", "reason": reason}
    return None


def _classify_cmd_lock_and_gov_write(
    cmd_low: str, sanitized_cmd: str, has_write_ind: bool, saw_python_c: bool = False
) -> Optional[Dict[str, Any]]:
    """Valuta comandi shell relativi a oracle-lock CLI e scritture su artifact di governance."""
    _ = saw_python_c
    if (cli_res := _classify_oracle_lock_cli_cmd(cmd_low, has_write_ind)) is not None:
        return cli_res
    return _classify_shell_gov_artifact_write(sanitized_cmd) if has_write_ind else None


def _inspect_seg_python_c(
    seg: str,
    project_root: Path,
    conv_id: str,
    split_tok_fn: Any,
    extract_py_fn: Any,
    inspect_src_fn: Any,
    *,
    is_leaf: bool = False,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Tokenizza un segmento e valida eventuali payload inline python -c."""
    if (tokens := split_tok_fn(seg)) is None:
        return {
            "decision": "deny",
            "reason_code": "MALFORMED_SHELL_QUOTES",
            "reason": "Malformed/unbalanced shell quotes are blocked fail-closed.",
        }, False
    if not tokens or not (payloads := extract_py_fn(tokens)[0]):
        return None, False
    for code_str in payloads:
        if "\n" in code_str or "\r" in code_str:
            return {
                "decision": "deny",
                "reason": (
                    "Multi-line python -c one-liner is forbidden ([RULE-01]); "
                    "write a script in scratch/ or %TEMP%\\nk_diagnostics\\."
                ),
            }, True
        if (
            denial := inspect_src_fn(code_str, project_root, conv_id=conv_id, is_leaf=is_leaf)
        ) is not None:
            return denial, True
    return None, True


def _check_inline_python_ast_blocks(
    cmd_str: str,
    cmd_deobf: str,
    project_root: Path,
    conv_id: str = "",
    extra_views: Tuple[str, ...] = (),
    *,
    is_leaf: bool = False,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Verifica con ast.parse gli inline python -c; restituisce (denial, saw_python_c)."""
    from _internal.nk_hook_gate.ast_inline_guard import (
        extract_python_inline_c_payloads,
        inspect_python_source_mutations,
    )
    from _internal.nk_hook_gate.shell_parser import (
        _split_shell_segments,
        _tokenize_shell_tokens,
        _unwrap_shell_subcommands,
    )

    saw_python_c = False
    views = dict.fromkeys((cmd_str, cmd_deobf, *extra_views, *_unwrap_shell_subcommands(cmd_str)))
    for raw_sub in views:
        for seg in _split_shell_segments(raw_sub) or [raw_sub]:
            den, saw_seg = _inspect_seg_python_c(
                seg,
                project_root,
                conv_id,
                _tokenize_shell_tokens,
                extract_python_inline_c_payloads,
                inspect_python_source_mutations,
                is_leaf=is_leaf,
            )
            saw_python_c = saw_python_c or saw_seg
            if den is not None:
                return den, saw_python_c
    return None, saw_python_c


def _seg_cleaned_for_env_scan(raw_cmd: str, seg: str, aggressive_hash: bool = False) -> str:
    from _internal.nk_hook_gate.shell_write_detector import (
        _mask_balanced_prompt_payloads,
        _strip_readonly_search_patterns,
    )

    masked = _strip_readonly_search_patterns(_mask_balanced_prompt_payloads(raw_cmd, seg))
    return _strip_ps_redirections(masked, aggressive_hash=aggressive_hash)


def _pipe_has_env_tamper(
    raw_cmd: str, stages: List[str], var_re: re.Pattern[str], aggressive_hash: bool = False
) -> bool:
    clean = [_seg_cleaned_for_env_scan(raw_cmd, s, aggressive_hash=aggressive_hash) for s in stages]
    seen_prov, seen_var_since_prov = False, False
    for seg_c in clean:
        has_var = bool(var_re.search(seg_c))
        if seen_prov and (seen_var_since_prov or has_var) and _PS_ENV_MUT_SEG_RE.search(seg_c):
            return True
        if _PS_ENV_PROV_RE.search(seg_c):
            seen_prov = True
            seen_var_since_prov = seen_var_since_prov or has_var
        elif seen_prov and has_var:
            seen_var_since_prov = True
    return False


def _has_cross_seg_ps_env_tamper(ctx: CommandContext, var_re: re.Pattern[str]) -> bool:
    return any(
        _pipe_has_env_tamper(ctx.raw, pipe, var_re, aggressive_hash=agg)
        for v in (ctx.all_views or (ctx.deobf,))
        for agg in ((False, True) if "#" in v else (False,))
        for pipe in _split_ps_statements_and_pipes(v, aggressive_hash=agg)
    )


def _check_stripped_gov_override(
    ctx: CommandContext, project_root: Path, check_fn: Any
) -> Optional[Dict[str, Any]]:
    for v in ctx.all_views or (ctx.deobf,):
        if v not in (ctx.raw, ctx.deobf) and (den := check_fn(v, v, project_root)) is not None:
            return den
        if ">" not in v:
            continue
        for agg in (False, True) if "#" in v else (False,):
            vs = _strip_ps_redirections(v, aggressive_hash=agg)
            if vs != v and (den := check_fn(vs, vs, project_root)) is not None:
                return den
    return None


def _check_env_tamper_hard_denials(
    ctx: CommandContext, project_root: Path
) -> Optional[Dict[str, Any]]:
    if _has_cross_seg_ps_env_tamper(ctx, _GOV_ENV_VAR_RE):
        return {
            "decision": "deny",
            "reason_code": "UNAUTHORIZED_GOVERNANCE_OVERRIDE",
            "reason": "Inline governance environment tampering is forbidden ([RULE-00]).",
        }
    if _has_cross_seg_ps_env_tamper(ctx, _LS_ADDR_VAR_RE):
        return {
            "decision": "deny",
            "reason_code": "LS_ADDRESS_TAMPER_DENIED",
            "reason": "Hard-deny blocks tampering with ANTIGRAVITY_LS_ADDRESS.",
            "hard_deny": True,
        }
    from _internal.nk_hook_gate.ro_security_rules import has_dangerous_exec_env_override

    views = ctx.all_views or (ctx.deobf,)
    if any(has_dangerous_exec_env_override(v) for v in views):
        return {
            "decision": "deny",
            "reason_code": "TURBO_GIT_DENIED",
            "reason": "Hard-deny blocks dangerous Git/ripgrep execution environment overrides.",
            "hard_deny": True,
        }
    if _is_cabina_workspace_root(project_root) and (
        _has_cross_seg_ps_env_tamper(ctx, _CABINA_GIT_VAR_RE)
        or any(_matches_cabina_git_env(v) for v in views)
    ):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": "Cabina Control Plane workspace forbids mutating Git environment variables.",
        }
    return None


def _check_gov_and_env_override_denial(
    ctx: CommandContext, project_root: Path
) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_write_detector import _check_governance_override_denial

    if (
        gov_denial := _check_governance_override_denial(ctx.raw, ctx.deobf, project_root)
    ) is not None:
        return gov_denial
    if (
        gov_s := _check_stripped_gov_override(ctx, project_root, _check_governance_override_denial)
    ) is not None:
        return gov_s
    return _check_env_tamper_hard_denials(ctx, project_root)


def _any_unquoted_ps_backtick_obf(views: Tuple[str, ...], check_fn: Any) -> bool:
    return any(check_fn(v) for v in views)


def _check_cmd_obf_and_destructive(ctx: CommandContext) -> Optional[Dict[str, Any]]:
    """Blocca offuscazione PowerShell backtick/-EncodedCommand/iex e git distruttivo."""
    from _internal.nk_hook_gate.shell_parser import _has_unquoted_ps_backtick_obfuscation

    if _any_unquoted_ps_backtick_obf(ctx.all_views, _has_unquoted_ps_backtick_obfuscation):
        return {
            "decision": "deny",
            "reason": (
                "Obfuscated PowerShell backtick command execution is forbidden in run_command."
            ),
            "hard_deny": True,
        }
    for candidate_cmd in ctx.all_views:
        if _ENCODED_CMD_RE.search(candidate_cmd) or _DYNAMIC_PS_EXEC_RE.search(candidate_cmd):
            return {
                "decision": "deny",
                "reason": (
                    "Obfuscated PowerShell -EncodedCommand / Invoke-Expression (iex/icm) / "
                    "dynamic & call is forbidden in run_command."
                ),
                "hard_deny": True,
            }
        if _DESTRUCTIVE_GIT_RE.search(candidate_cmd):
            return {
                "decision": "deny",
                "reason": (
                    "Destructive git command (checkout/restore/reset --hard/clean -f) is forbidden."
                ),
                "hard_deny": True,
            }
    return None


__all__ = [
    "_GOV_ENV_VAR_RE",
    "_LS_ADDR_VAR_RE",
    "_ONLINE_MUTATING_SCRIPT_RE",
    "_ONLINE_ORACLE_WRITE_RE",
    "_ORACLE_LOCK_FREEZE_RE",
    "_ORACLE_LOCK_VERIFY_RE",
    "_PLATFORM_CMD_PYTEST_RE",
    "_PS_ENV_MUT_SEG_RE",
    "_PS_ENV_PROV_RE",
    "_PYTEST_DIRECT_CMD_RE",
    "_any_unquoted_ps_backtick_obf",
    "_cd_enters_online",
    "_check_cmd_obf_and_destructive",
    "_check_cmd_online_mutation",
    "_check_gov_and_env_override_denial",
    "_check_inline_python_ast_blocks",
    "_check_stripped_gov_override",
    "_classify_cmd_lock_and_gov_write",
    "_classify_isolated_pytest_violation",
    "_classify_oracle_lock_cli_cmd",
    "_classify_oracle_lock_seg",
    "_classify_shell_gov_artifact_write",
    "_has_cross_seg_ps_env_tamper",
    "_has_online_mut_trigger",
    "_inspect_seg_python_c",
    "_is_seg_isolated_pytest_violation",
    "_pick_oracle_lock_verdict",
    "_pipe_has_env_tamper",
    "_seg_cleaned_for_env_scan",
    "_seg_mutates_online",
    "_segments_cd_into_online",
]
