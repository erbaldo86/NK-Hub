# [ROLE]: Shell write indicator, RO search masking, env tamper, and governance override detector.
"""Rilevazione indicatori shell, env tamper, mascheramento search RO, variabili PS mutanti e autorizzazione script."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_hook_gate.constants import (
    _ARCHIVE_EXTRACT_RE,
    _AUTH_SCRIPT_RE,
    _AUTH_SCRIPT_TOK_RE,
    _CMD_WORD_WRITE_RE,
    _CMD_WRITE_INDICATORS,
    _DESTRUCTIVE_GIT_RE,
    _DYN_IMPORT_REFLECT_RE,
    _DYNAMIC_PS_EXEC_RE,
    _GIT_BLOCKED_INSPECT_FLAGS,
    _GIT_BLOCKED_INSPECT_PREFIXES,
    _GIT_SAFE_GLOBAL_VAL_FLAGS,
    _GIT_SAFE_INSPECT_SUBS,
    _GOV_ENV_TAMPER_RE,
    _HUB_ROOT,
    _PIPE_WRITE_OR_EXEC_VERBS,
    _PS_CALL_WRITE_RE,
    _PS_FLAGS_WITH_ARG,
    _PS_MUTATING_VAR_CMDLETS,
    _PS_RO_SEARCH_VERBS,
    _QBM_MUTATING_VERBS,
    _QBM_READONLY_FLAGS,
    _QBM_VALUE_FLAGS,
    _READONLY_SEARCH_CASE_VAL_FLAGS,
    _READONLY_SEARCH_VAL_FLAGS,
    _READONLY_SEARCH_VERBS,
    _SAFE_PS_VAR_MARKERS,
    _WIN_ENV_PERSIST_RE,
    _WORKSPACE_ROOT,
    _is_cmd_switch_tok,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _is_safe_redirection_target,
    _resolve_effective_hub_root,
    _resolve_target_path,
)
from _internal.nk_hook_gate.shell_parser import (
    _arg_targets_protected_outside_staging,  # noqa: F401
    _deobfuscate_ps_backticks,
    _extract_archive_targets,
    _extract_archive_targets_segment,
    _extract_output_flag_targets,
    _extract_output_flag_targets_segment,
    _extract_redirection_targets,
    _extract_redirection_targets_single,
    _find_invoked_script_index,  # noqa: F401
    _has_unstaged_temp_script_targeting_protected,
    _is_temp_or_scratch_script_token,  # noqa: F401
    _norm_cmd_verb,
    _split_shell_segments,
    _tokenize_shell_tokens,
    _unwrap_shell_subcommands,
)
from _internal.nk_hook_gate.shell_redaction import (  # noqa: F401
    _has_balanced_path_mutation,
    _has_non_readonly_open,
    _mask_balanced_prompt_payloads,
    _redact_safe_si_literals,
    _scan_quotes_clean,
    _scan_safe_ro_meta,
    _split_unquoted_single_pipes,
)
from _internal.nk_hook_gate.shell_tokenize import is_safe_ps_env_assignment_seg

_AUTH_SCRIPT_TOKEN_RE = re.compile(_AUTH_SCRIPT_TOK_RE, re.IGNORECASE)


def _is_readonly_search_val_flag(unq_t: str, tl: str) -> bool:
    return unq_t in _READONLY_SEARCH_CASE_VAL_FLAGS or tl in _READONLY_SEARCH_VAL_FLAGS


def _find_shell_payload_idx(tokens: list[tuple[str, str, bool]], v0: str) -> int | None:
    i, n = 1, len(tokens)
    while 0 <= i < n:
        tl = tokens[i][1].lower()
        if (v0 == "cmd" and tl == "/c") or (
            v0 in ("powershell", "pwsh") and tl in ("-c", "-command")
        ):
            return i + 1
        if v0 in ("powershell", "pwsh") and tl in _PS_FLAGS_WITH_ARG:
            i += 2
            continue
        if tl.startswith("-") or (v0 == "cmd" and _is_cmd_switch_tok(tl)):
            i += 1
            continue
        return None
    return None


def _render_masked_tokens(
    tokens: list[tuple[str, str, bool]],
    mask_indices: Set[int],
    pref_masks: Dict[int, str],
    subcmd: str,
) -> str:
    if not mask_indices and not pref_masks:
        return subcmd
    return " ".join(
        pref_masks[i]
        if i in pref_masks
        else ("__SAFE_SEARCH_PAT__" if i in mask_indices else raw_t)
        for i, (raw_t, _, _) in enumerate(tokens)
    )


def _step_findstr_flag(
    i: int,
    n: int,
    v0: str,
    tl: str,
    mask_indices: Set[int],
    pref_masks: Dict[int, str],
) -> Optional[Tuple[int, bool]]:
    if v0 != "findstr":
        return None
    if tl.startswith("/c:"):
        pref_masks[i] = '/c:"__SAFE_SEARCH_PAT__"'
        return 1, True
    if tl == "/c" and i + 1 < n:
        mask_indices.add(i + 1)
        return 2, True
    if tl.startswith(("/g:", "/f:", "/d:")):
        return 1, False
    if tl in ("/g", "/f", "/d") and i + 1 < n:
        return 2, False
    return None


def _is_blocked_git_inspect_flag(i: int, n: int, tl: str) -> bool:
    return (
        (tl == "-c" and i + 1 < n)
        or tl in _GIT_BLOCKED_INSPECT_FLAGS
        or tl.startswith(_GIT_BLOCKED_INSPECT_PREFIXES)
    )


def _step_ro_search_flag(
    i: int,
    n: int,
    v0: str,
    unq_t: str,
    tl: str,
    mask_indices: Set[int],
    pref_masks: Dict[int, str],
) -> Optional[Tuple[int, bool]]:
    if tl in ("-e", "--regexp", "-pattern") and i + 1 < n:
        mask_indices.add(i + 1)
        return 2, True
    if tl.startswith(("--regexp=", "-pattern=", "-pattern:", "-e=")):
        sep = "=" if "=" in unq_t else ":"
        pref_masks[i] = unq_t.split(sep, 1)[0] + sep + "__SAFE_SEARCH_PAT__"
        return 1, True
    if (fs_res := _step_findstr_flag(i, n, v0, tl, mask_indices, pref_masks)) is not None:
        return fs_res
    if _is_readonly_search_val_flag(unq_t, tl):
        return 2, False
    if tl.startswith("-") or (v0 == "findstr" and len(tl) == 2 and tl.startswith("/")):
        return 1, False
    return None


def _find_git_inspect_sub(tokens: list[tuple[str, str, bool]]) -> Tuple[Optional[str], int]:
    i, n = 1, len(tokens)
    while 0 <= i < n:
        _, unq_t, _ = tokens[i]
        tl = unq_t.lower()
        if _is_blocked_git_inspect_flag(i, n, tl):
            return None, n
        if tl in _GIT_SAFE_GLOBAL_VAL_FLAGS or unq_t == "-C":
            i += 2
        elif tl.startswith(("-c=", "-C", "--git-dir=", "--work-tree=", "--attr-source=", "-")):
            i += 1
        else:
            return (tl if tl in _GIT_SAFE_INSPECT_SUBS else None), i + 1
    return None, n


def _step_git_log_diff_show(
    i: int,
    n: int,
    tl: str,
    unq_t: str,
    mask_indices: Set[int],
    pref_masks: Dict[int, str],
) -> int:
    if (unq_t in ("-S", "-G") or tl == "--grep") and i + 1 < n:
        mask_indices.add(i + 1)
        return 2
    if tl.startswith("--grep=") or (len(unq_t) > 2 and unq_t[:2] in ("-S", "-G")):
        pref_masks[i] = (
            "--grep=__SAFE_SEARCH_PAT__"
            if tl.startswith("--grep=")
            else unq_t[:2] + "__SAFE_SEARCH_PAT__"
        )
    return 1


def _step_git_grep(
    i: int,
    n: int,
    tl: str,
    unq_t: str,
    flags: List[bool],
    mask_indices: Set[int],
    pref_masks: Dict[int, str],
) -> int:
    if tl in ("-e", "--regexp") and i + 1 < n:
        mask_indices.add(i + 1)
        flags[0] = True
        return 2
    if tl.startswith(("--regexp=", "-e=")) or (len(unq_t) > 2 and tl.startswith("-e")):
        pref_masks[i] = "-e__SAFE_SEARCH_PAT__"
        flags[0] = True
    elif not tl.startswith("-") and not flags[0] and not flags[1]:
        mask_indices.add(i)
        flags[1] = True
    return 1


def _mask_shell_wrapped_search(tokens: list[tuple[str, str, bool]], v0: str, subcmd: str) -> str:
    n = len(tokens)
    payload_idx = _find_shell_payload_idx(tokens, v0)
    if payload_idx is None or payload_idx >= n:
        return subcmd
    inner_cmd = (
        tokens[payload_idx][1]
        if payload_idx == n - 1
        else " ".join(raw for raw, _, _ in tokens[payload_idx:])
    )
    inner_segs = _split_shell_segments(inner_cmd)
    if len(inner_segs) != 1:
        return subcmd
    masked_inner = _strip_readonly_search_patterns(inner_segs[0])
    if masked_inner == inner_segs[0]:
        return subcmd
    prefix = " ".join(raw for raw, _, _ in tokens[:payload_idx])
    return f"{prefix} {masked_inner}".strip()


def _mask_ro_search_tokens(tokens: list[tuple[str, str, bool]], v0: str, subcmd: str) -> str:
    if any(
        u.lower() in ("--pre", "--hostname-bin")
        or u.lower().startswith(("--pre=", "--hostname-bin="))
        for _, u, _ in tokens[1:]
    ):
        return subcmd
    mask_indices: Set[int] = set()
    pref_masks: Dict[int, str] = {}
    i, n, has_explicit_pat, pos_masked, after_dd = 1, len(tokens), False, False, False
    while 0 <= i < n:
        _, unq_t, _ = tokens[i]
        tl = unq_t.lower()
        if not after_dd and unq_t == "--":
            after_dd, i = True, i + 1
            continue
        if (
            not after_dd
            and (step_res := _step_ro_search_flag(i, n, v0, unq_t, tl, mask_indices, pref_masks))
            is not None
        ):
            step, is_exp = step_res
            has_explicit_pat = has_explicit_pat or is_exp
            i += step
            continue
        if not has_explicit_pat and not pos_masked:
            mask_indices.add(i)
            pos_masked = True
        i += 1
    return _render_masked_tokens(tokens, mask_indices, pref_masks, subcmd)


def _mask_git_inspect_tokens(tokens: list[tuple[str, str, bool]], subcmd: str) -> str:
    git_sub, i = _find_git_inspect_sub(tokens)
    if git_sub is None:
        return subcmd
    mask_indices: Set[int] = set()
    pref_masks: Dict[int, str] = {}
    n, after_dd, flags = len(tokens), False, [False, False]
    while 0 <= i < n:
        _, unq_t, _ = tokens[i]
        tl = unq_t.lower()
        if not after_dd and unq_t == "--":
            after_dd, i = True, i + 1
            continue
        if not after_dd and git_sub in ("log", "diff", "show"):
            i += _step_git_log_diff_show(i, n, tl, unq_t, mask_indices, pref_masks)
        elif not after_dd and git_sub == "grep":
            i += _step_git_grep(i, n, tl, unq_t, flags, mask_indices, pref_masks)
        else:
            i += 1
    return _render_masked_tokens(tokens, mask_indices, pref_masks, subcmd)


def _strip_single_readonly_search(subcmd: str) -> str:
    if (
        not subcmd
        or not subcmd.strip()
        or _DESTRUCTIVE_GIT_RE.search(subcmd)
        or _extract_redirection_targets_single(subcmd)
    ):
        return subcmd
    tokens = _tokenize_shell_tokens(subcmd)
    if not tokens:
        return subcmd
    _, unq0, _ = tokens[0]
    if unq0.startswith(("$", "&", ".")):
        return subcmd
    v0 = _norm_cmd_verb(unq0)
    if not _scan_safe_ro_meta(
        subcmd, allow_pipe=False, allow_quoted_backtick=(v0 in _PS_RO_SEARCH_VERBS)
    ):
        return subcmd
    if v0 in _READONLY_SEARCH_VERBS:
        return _mask_ro_search_tokens(tokens, v0, subcmd)
    if v0 == "git":
        return _mask_git_inspect_tokens(tokens, subcmd)
    if v0 in ("powershell", "pwsh", "cmd"):
        return _mask_shell_wrapped_search(tokens, v0, subcmd)
    return subcmd


def _mask_pipeline_stage(st: str) -> Tuple[Optional[str], bool]:
    if _extract_redirection_targets_single(st) or _DESTRUCTIVE_GIT_RE.search(st):
        return None, False
    toks = _tokenize_shell_tokens(st)
    if not toks:
        return None, False
    v0 = _norm_cmd_verb(toks[0][1])
    if v0 in _READONLY_SEARCH_VERBS or v0 == "git":
        masked_st = _strip_single_readonly_search(st)
        is_ro = v0 in _READONLY_SEARCH_VERBS and (masked_st != st or _is_pure_ro_search_segment(st))
        return masked_st, is_ro
    if _stage_has_write_sink(st, v0) or not _scan_safe_ro_meta(
        st, allow_pipe=False, allow_quoted_backtick=False
    ):
        return None, False
    return st, False


def _strip_readonly_search_patterns(subcmd: str) -> str:
    """Maschera i pattern read-only in un segmento singolo o in ogni segmento di pipeline RO attorno a '|'."""
    if not subcmd or not subcmd.strip() or _DESTRUCTIVE_GIT_RE.search(subcmd):
        return subcmd
    stages = _split_unquoted_single_pipes(subcmd)
    if stages is None:
        return subcmd
    if len(stages) == 1:
        return _strip_single_readonly_search(subcmd)
    masked_stages: List[str] = []
    saw_search = False
    for st in stages:
        masked_st, is_ro = _mask_pipeline_stage(st)
        if masked_st is None:
            return subcmd
        saw_search = saw_search or is_ro
        masked_stages.append(masked_st)
    return " | ".join(masked_stages) if saw_search else subcmd


def _ps_mutating_var_target_in_seg(seg: str) -> bool:
    """True se un cmdlet PowerShell mutante usa una variabile $var non-TEMP come target percorso."""
    toks = _tokenize_shell_tokens(seg)
    if not toks or len(toks) < 2:
        return False
    idx = 1 if toks[0][1] in ("&", "(", "{") else 0
    if idx >= len(toks) or _norm_cmd_verb(toks[idx][1]) not in _PS_MUTATING_VAR_CMDLETS:
        return False
    for _, unq, _ in toks[idx + 1 :]:
        ul = unq.replace("\\", "/").lower()
        if ul.startswith("$") and not any(
            ul == sv or ul.startswith(sv + "/") for sv in _SAFE_PS_VAR_MARKERS
        ):
            return True
    return False


def _segment_has_write_indicator(raw_cmd: str, seg: str) -> bool:
    """Valuta gli indicatori di scrittura su un singolo segmento applicando FP-mask."""
    if is_safe_ps_env_assignment_seg(seg):
        return False
    cand_prompt = _mask_balanced_prompt_payloads(raw_cmd, _redact_safe_si_literals(raw_cmd, seg))
    seg_clean = _strip_readonly_search_patterns(cand_prompt)
    cand_low = seg_clean.replace("\\", "/").lower()
    if any(ind in cand_low for ind in _CMD_WRITE_INDICATORS):
        return True
    if _DYN_IMPORT_REFLECT_RE.search(seg_clean) or _ARCHIVE_EXTRACT_RE.search(seg_clean):
        return True
    if _CMD_WORD_WRITE_RE.search(cand_low) or _PS_CALL_WRITE_RE.search(cand_low):
        return True
    if _has_non_readonly_open(seg_clean) or _has_balanced_path_mutation(seg_clean):
        return True
    return _ps_mutating_var_target_in_seg(seg_clean)


def _has_non_redirection_write_indicator(cmd_str: str) -> bool:
    """Verifica indicatori di scrittura escludendo le redirezioni analizzate separatamente."""
    if not cmd_str:
        return False
    for cand_s in (
        cmd_str,
        _deobfuscate_ps_backticks(cmd_str),
        *_unwrap_shell_subcommands(cmd_str),
    ):
        for seg in _split_shell_segments(cand_s) or [cand_s]:
            if _segment_has_write_indicator(cmd_str, seg):
                return True
    return False


def _has_cmd_write_indicator(
    cmd_str: str,
    project_root: Path = _WORKSPACE_ROOT,
    *,
    conv_id: str = "",
    check_temp_scripts: bool = True,
) -> bool:
    """Rileva scritture shell consentendo redirezioni verso destinazioni temporanee/staged sicure."""
    if not cmd_str:
        return False
    if _has_non_redirection_write_indicator(cmd_str):
        return True
    if check_temp_scripts and _has_unstaged_temp_script_targeting_protected(
        cmd_str, project_root, conv_id=conv_id
    ):
        return True
    all_targets = (
        _extract_redirection_targets(cmd_str)
        + _extract_output_flag_targets(cmd_str)
        + _extract_archive_targets(cmd_str)
    )
    return bool(all_targets) and any(
        not _is_safe_redirection_target(rt, project_root) for rt in all_targets
    )


def _is_allowed_script_parent(raw_script_tok: str, project_root: Path) -> bool:
    """Verifica che il token script risieda sotto scripts/ di produzione (blocco .staging/scripts SEC-F3)."""
    if not raw_script_tok or "scratch/" in raw_script_tok.lower():
        return False
    eff_root = _resolve_effective_hub_root(project_root)
    hub_canon = _canonical_path(_HUB_ROOT)
    cand = _resolve_target_path(raw_script_tok, eff_root)
    return any(
        cand.parent == _canonical_path(ar) for ar in (eff_root / "scripts", hub_canon / "scripts")
    )


def _has_inline_governance_env_tampering(cmd_str: str) -> bool:
    """Blocca tentativi inline/persistenti di manipolare NK_* (eccetto NK_MODEL_PROFILE), setx o reg Environment."""
    if not cmd_str:
        return False
    for cand in (cmd_str, _deobfuscate_ps_backticks(cmd_str), *_unwrap_shell_subcommands(cmd_str)):
        for seg in _split_shell_segments(cand) or [cand]:
            seg_clean = _strip_readonly_search_patterns(
                _mask_balanced_prompt_payloads(cmd_str, seg)
            )
            if _GOV_ENV_TAMPER_RE.search(seg_clean) or _WIN_ENV_PERSIST_RE.search(seg_clean):
                return True
    return False


def _extract_cli_flag_value(tokens: List[Tuple[str, str, bool]], flag_name: str) -> str:
    """Estrae il valore di un flag CLI (--flag val o --flag=val) dai token shell."""
    target_low = flag_name.lower()
    prefix = target_low + "="
    for idx, (_, unq, _) in enumerate(tokens):
        low = unq.lower()
        if low.startswith(prefix):
            return unq.split("=", 1)[1].strip()
        if low == target_low and (idx + 1) < len(tokens):
            return tokens[idx + 1][1].strip()
    return ""


def _resolve_override_staging_sha(tokens: List[Tuple[str, str, bool]], project_root: Path) -> str:
    """Calcola lo SHA-256 dello staging/lane bersaglio per verifica token governance v2 (SEC-F4)."""
    from _internal.nk_common.io import compute_staging_manifest_sha256
    from _internal.nk_common.paths import resolve_staging_dir

    raw_root = _extract_cli_flag_value(tokens, "--repo-root") or _extract_cli_flag_value(
        tokens, "--root"
    )
    eff_root = (
        _canonical_path(_resolve_target_path(raw_root, project_root))
        if raw_root
        else _resolve_effective_hub_root(project_root)
    )
    raw_lane = _extract_cli_flag_value(tokens, "--lane-id") or None
    raw_stg = _extract_cli_flag_value(tokens, "--staging-dir") or None
    if raw_lane is not None and raw_stg == ".staging":
        raw_stg = None
    eff_stg, norm_lane = resolve_staging_dir(eff_root, lane_id=raw_lane, staging_dir=raw_stg)
    excl_lanes = norm_lane is None and eff_stg.name == ".staging"
    return compute_staging_manifest_sha256(eff_stg, reject_symlinks=True, exclude_lanes=excl_lanes)


def _has_valid_reason_and_token(
    tokens: Optional[List[Tuple[str, str, bool]]],
) -> Optional[Tuple[str, str]]:
    """Estrae (reason, token) se i token sono validi e i requisiti minimi risultano soddisfatti."""
    if tokens is None:
        return None
    reason = _extract_cli_flag_value(tokens, "--override-reason")
    token = (
        _extract_cli_flag_value(tokens, "--governance-token")
        or os.environ.get("NK_GOVERNANCE_TOKEN", "").strip()
    )
    return (reason, token) if (len(reason.strip()) >= 8 and token) else None


def _is_authorized_governance_override_cmd(
    cmd_str: str, project_root: Path = _WORKSPACE_ROOT
) -> bool:
    """Autorizza --allow-governance-override solo su win32_2pc_engine con HMAC valido."""
    if os.environ.get("NK_ALLOW_GOVERNANCE_OVERRIDE", "").strip() != "1":
        return False
    if _has_inline_governance_env_tampering(cmd_str):
        return False
    norm = cmd_str.replace("\\", "/").strip()
    if "`" in norm or any(sep in norm for sep in (";", "|", "&", "\n", "\r")):
        return False
    if not _AUTH_SCRIPT_RE.match(norm):
        return False
    m_tok = _AUTH_SCRIPT_TOKEN_RE.search(norm)
    if not m_tok:
        return False
    raw_script_tok = _strip_wrapping_quotes(m_tok.group(0)).strip()
    if os.path.basename(raw_script_tok).lower() != "win32_2pc_engine.py":
        return False
    if not _is_allowed_script_parent(raw_script_tok, project_root):
        return False
    tokens = _tokenize_shell_tokens(cmd_str)
    parsed = _has_valid_reason_and_token(tokens)
    if parsed is None:
        return False
    reason, token = parsed
    try:
        from _internal.nk_common.governance_token import verify_governance_token

        stg_sha = _resolve_override_staging_sha(tokens, project_root)
        verify_governance_token(
            token, reason, staging_manifest_sha256=stg_sha, repo_root=project_root
        )
        return True
    except (ImportError, RuntimeError, ValueError, OSError):
        return False


def _check_governance_override_denial(
    cmd_str: str, cmd_deobf: str, project_root: Path
) -> Optional[Dict[str, Any]]:
    """Valida in fail-closed flag --allow-governance-override e manipolazioni env inline."""
    if _has_inline_governance_env_tampering(cmd_str):
        return {
            "decision": "deny",
            "reason_code": "UNAUTHORIZED_GOVERNANCE_OVERRIDE",
            "reason": "Inline governance environment tampering is forbidden ([RULE-00]).",
        }
    if "--allow-governance-override" not in cmd_deobf.replace("\\", "/").lower():
        return None
    if _is_authorized_governance_override_cmd(cmd_str, project_root):
        return None
    return {
        "decision": "deny",
        "reason_code": "UNAUTHORIZED_GOVERNANCE_OVERRIDE",
        "reason": "Flag --allow-governance-override requires NK_ALLOW_GOVERNANCE_OVERRIDE=1, --override-reason, and valid HMAC --governance-token ([RULE-00] / EXAM-06).",
    }


def _is_readonly_quality_baseline_cmd(cmd_str: str, raw_script_tok: str) -> bool:
    """Consente quality_baseline_manager.py solo con --check-only e flag/verbi in allowlist read-only strict."""
    if os.path.basename(raw_script_tok.replace("\\", "/")).lower() != "quality_baseline_manager.py":
        return True
    tokens = _tokenize_shell_tokens(cmd_str)
    if tokens is None:
        return False
    arg_tokens: List[str] = []
    seen_script = False
    for _, unq, _ in tokens:
        if not seen_script:
            if os.path.basename(unq.replace("\\", "/")).lower() == "quality_baseline_manager.py":
                seen_script = True
            continue
        arg_tokens.append(unq.strip())
    if not seen_script:
        return False
    has_check_only, expect_val = False, False
    for tok in arg_tokens:
        low = tok.lower()
        if expect_val:
            expect_val = False
            continue
        if low.startswith("-"):
            opt_name = low.split("=", 1)[0]
            if opt_name not in _QBM_READONLY_FLAGS:
                return False
            if opt_name in _QBM_VALUE_FLAGS and "=" not in low:
                expect_val = True
            if opt_name == "--check-only":
                has_check_only = True
        elif any(low == v or v.startswith(low) for v in _QBM_MUTATING_VERBS):
            return False
    return has_check_only


def _is_authorized_script_invocation(cmd_str: str, project_root: Path = _WORKSPACE_ROOT) -> bool:
    """Verifica che il comando invochi realmente uno script ancorato a HUB_ROOT senza concatenazioni."""
    norm = cmd_str.replace("\\", "/").strip()
    norm_low = norm.lower()
    if "`" in norm or any(sep in norm_low for sep in (";", "|", "&", "\n", "\r")):
        return False
    if "--allow-governance-override" in norm_low and not _is_authorized_governance_override_cmd(
        cmd_str, project_root
    ):
        return False
    if not _AUTH_SCRIPT_RE.match(norm) or _has_cmd_write_indicator(norm, project_root):
        return False
    m_tok = _AUTH_SCRIPT_TOKEN_RE.search(norm)
    if not m_tok:
        return False
    raw_script = _strip_wrapping_quotes(m_tok.group(0)).strip()
    return _is_allowed_script_parent(
        raw_script, project_root
    ) and _is_readonly_quality_baseline_cmd(cmd_str, raw_script)


def _stage_has_write_sink(stage: str, v0: str) -> bool:
    if (
        v0 in _PIPE_WRITE_OR_EXEC_VERBS
        or _extract_redirection_targets_single(stage)
        or _DESTRUCTIVE_GIT_RE.search(stage)
    ):
        return True
    if _extract_output_flag_targets_segment(stage) or _extract_archive_targets_segment(stage):
        return True
    low = stage.replace("\\", "/").lower()
    return bool(
        _CMD_WORD_WRITE_RE.search(low)
        or _PS_CALL_WRITE_RE.search(low)
        or _DYNAMIC_PS_EXEC_RE.search(stage)
        or _ARCHIVE_EXTRACT_RE.search(stage)
    )


def _is_pure_ro_search_segment(seg: str) -> bool:
    """True se seg e un singolo cmdlet/tool di ricerca RO privo di redirezioni, output flag o sink."""
    if (
        not seg
        or not seg.strip()
        or _DESTRUCTIVE_GIT_RE.search(seg)
        or _extract_redirection_targets_single(seg)
    ):
        return False
    tokens = _tokenize_shell_tokens(seg)
    if not tokens:
        return False
    first_idx = 1 if len(tokens) > 1 and tokens[0][1] == "&" else 0
    _, unq0, _ = tokens[first_idx]
    if unq0.startswith(("$", ".")):
        return False
    v0 = _norm_cmd_verb(unq0)
    if v0 not in _READONLY_SEARCH_VERBS:
        return False
    if any(
        u.lower() in ("--pre", "--hostname-bin")
        or u.lower().startswith(("--pre=", "--hostname-bin="))
        for _, u, _ in tokens[first_idx + 1 :]
    ):
        return False
    if not _scan_safe_ro_meta(
        seg, allow_pipe=False, allow_quoted_backtick=(v0 in _PS_RO_SEARCH_VERBS)
    ):
        return False
    return not _extract_output_flag_targets_segment(seg) and not _extract_archive_targets_segment(
        seg
    )


__all__ = [
    "_AUTH_SCRIPT_TOKEN_RE",
    "_arg_targets_protected_outside_staging",
    "_check_governance_override_denial",
    "_extract_cli_flag_value",
    "_find_git_inspect_sub",
    "_find_invoked_script_index",
    "_find_shell_payload_idx",
    "_has_balanced_path_mutation",
    "_has_cmd_write_indicator",
    "_has_inline_governance_env_tampering",
    "_has_non_readonly_open",
    "_has_non_redirection_write_indicator",
    "_has_valid_reason_and_token",
    "_is_allowed_script_parent",
    "_is_authorized_governance_override_cmd",
    "_is_authorized_script_invocation",
    "_is_blocked_git_inspect_flag",
    "_is_pure_ro_search_segment",
    "_is_readonly_quality_baseline_cmd",
    "_is_readonly_search_val_flag",
    "_is_temp_or_scratch_script_token",
    "_mask_balanced_prompt_payloads",
    "_mask_git_inspect_tokens",
    "_mask_pipeline_stage",
    "_mask_ro_search_tokens",
    "_mask_shell_wrapped_search",
    "_ps_mutating_var_target_in_seg",
    "_redact_safe_si_literals",
    "_render_masked_tokens",
    "_resolve_override_staging_sha",
    "_scan_quotes_clean",
    "_scan_safe_ro_meta",
    "_segment_has_write_indicator",
    "_split_unquoted_single_pipes",
    "_stage_has_write_sink",
    "_step_findstr_flag",
    "_step_git_grep",
    "_step_git_log_diff_show",
    "_step_ro_search_flag",
    "_strip_readonly_search_patterns",
    "_strip_single_readonly_search",
]
