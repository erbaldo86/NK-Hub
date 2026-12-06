"""Classificatori per target di redirezione, EX-06, variabili PS mutanti e payload python -c."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.constants import NK_LOCK_FILENAMES
from _internal.nk_hook_gate.constants import (
    _PROTECTED_FILE_EXTS,
    _PROTECTED_PROJECT_SEGMENTS,
    _PROTECTED_ROOT_FILENAMES,
    _WORKSPACE_ROOT,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _cmd_mentions_protected_local_appdata,
    _deny_local_appdata_nk,
    _deny_online_readonly,
    _has_ancestor_reparse_escape,
    _has_ntfs_ads_stream,
    _is_nk_proget_locale_target,
    _is_nk_proget_online_target,
    _is_protected_local_appdata_nk_path,
    _is_safe_redirection_target,
    _is_valid_staging_path,
    _is_whitelisted_outside_staging,
    _resolve_effective_hub_root,
    _resolve_target_path,
)
from _internal.nk_hook_gate.turbo_policy_guard import (
    _expand_sensitive_path,
    is_out_of_workspace_write_denied,
)

_CALL_PATH_TOKEN_RE = re.compile(
    r"(?:\b(?:open|fileio|streamwriter|filestream|fileinfo|writealltext|writeallbytes|appendalltext|"
    r"copyfile|copyfileobj|copy2|copytree|copy|move|rmtree|unpack_archive|extractall|"
    r"unlink|remove|rmdir|makedirs|mkdir|rename|replace|connect|join)|"
    r"\b(?:pure)?(?:posix|windows)?path)\s*\(",
    re.IGNORECASE,
)
_QUOTED_NOSPACE_LITERAL_RE = re.compile(r"""(['"])([^'"\n\r]{1,300})\1""")
_ASSIGNED_LITERAL_RE = re.compile(r"""=\s*(['"])([^'"\n\r]{1,300})\1""")
_VALUE_NEXT_FLAGS = frozenset(("-value", "--value", "--content", "--message", "--reason", "--prompt", "--prompt-text", "-pattern"))
_PATH_PREFIX_FLAGS = ("-path:", "-path=", "--path=", "-literalpath:", "-literalpath=", "-filepath:", "-filepath=")
_BARE_PROTECTED_NAMES = frozenset(("scripts", ".agents", "tests", "nk_genome", "nk_tracking", "schemas", ".wal", "src_app", "src", "app", "core"))
_LOCK_NAMES_LOW = frozenset(name.lower() for name in NK_LOCK_FILENAMES)
_PS_COPY_LIKE_SHUTIL = ("copy", "copy2", "copyfile", "copytree")


def _looks_like_write_path_candidate(tok: str) -> bool:
    """Determina se un token rappresenta un path o nome file rilevante per controllo B1."""
    cleaned = _strip_wrapping_quotes(tok).strip()
    if not cleaned or cleaned in ("__staged_safe__", "__temp_safe__", "__safe_si__", "__safe_prompt__", "__safe_search_pat__"):
        return False
    norm = cleaned.replace("\\", "/")
    low = norm.lower()
    if low.startswith(("http://", "https://", "[", "system.")) or "::" in low:
        return False
    if _cmd_mentions_protected_local_appdata(low):
        return True
    if "/" in norm:
        return True
    base = low.rstrip("/")
    if base in _PROTECTED_ROOT_FILENAMES or base in _BARE_PROTECTED_NAMES:
        return True
    _, ext = os.path.splitext(base)
    return ext in _PROTECTED_FILE_EXTS


def _allowed_py_script_idx(tokens: List[Tuple[str, str, bool]], project_root: Path) -> Optional[int]:
    """Restituisce l'indice dello script Python invocato solo se risiede in scripts/ produzione."""
    from _internal.nk_hook_gate.shell_ast_paths import _find_invoked_script_index
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb
    from _internal.nk_hook_gate.shell_write_detector import _is_allowed_script_parent

    words = [u for _, u, _ in tokens]
    first_idx = 1 if len(words) > 1 and words[0] == "&" else 0
    if first_idx >= len(words) or _norm_cmd_verb(words[first_idx]) not in ("python", "python3", "py", "pythonw", "pyw", "python3w"):
        return None
    s_idx = _find_invoked_script_index(words, first_idx, _norm_cmd_verb(words[first_idx]))
    if s_idx is not None and s_idx < len(words) and _is_allowed_script_parent(words[s_idx], project_root):
        return s_idx
    return None


def _extract_path_prefix_arg(unq_t: str) -> Optional[str]:
    low_t = unq_t.lower()
    for pref in _PATH_PREFIX_FLAGS:
        if low_t.startswith(pref):
            return unq_t[len(pref) :]
    return None


def _iter_safe_non_inline_tokens(
    tokens: List[Tuple[str, str, bool]], skip_c_indices: set[int], project_root: Path, add_fn: Any
) -> None:
    """Estrae argomenti target dai token non-inline saltando lo script Python in scripts/."""
    allowed_script_idx = _allowed_py_script_idx(tokens, project_root)
    skip_next = False
    for idx_t, (_, unq_t, was_q) in enumerate(tokens):
        if idx_t in skip_c_indices or idx_t == allowed_script_idx:
            skip_next = False
            continue
        if idx_t == 0 and not unq_t.startswith("-") and "/" not in unq_t and "\\" not in unq_t:
            continue
        if skip_next:
            skip_next = False
            continue
        if unq_t.lower() in _VALUE_NEXT_FLAGS:
            skip_next = True
            continue
        if (pref_val := _extract_path_prefix_arg(unq_t)) is not None:
            add_fn(pref_val)
            continue
        if not (unq_t.startswith("-") and not was_q):
            add_fn(unq_t)


def _collect_call_expr_targets(seg: str, _add: Any, _extract_balanced_parens: Any, _split_top_level_args: Any) -> None:
    """Estrae i target delle chiamate non-inline rispettando dst-only su shutil.copy*."""
    for m_call in _CALL_PATH_TOKEN_RE.finditer(seg):
        bal = _extract_balanced_parens(seg, m_call.end() - 1)
        if bal is None:
            continue
        inner = bal[0]
        call_name = m_call.group(0).rstrip(" (\t").lower()
        p_args = _split_top_level_args(inner)
        if call_name in _PS_COPY_LIKE_SHUTIL:
            for idx_a, arg in enumerate(p_args):
                if idx_a == 1 and "=" not in arg:
                    _add(arg)
                elif "=" in arg and arg.split("=", 1)[0].strip().lower() in ("dst", "target", "extract_dir"):
                    _add(arg.split("=", 1)[1].strip())
            continue
        for arg in p_args:
            rhs = arg.split("=", 1)[1].strip() if "=" in arg else arg
            _add(rhs)
        for m_lit in _QUOTED_NOSPACE_LITERAL_RE.finditer(inner):
            _add(m_lit.group(2))


def _seg_has_non_ro_write_activity(
    cmd_str: str, seg: str, seg_has_fn: Any, redir_fn: Any, out_fn: Any, arch_fn: Any,
) -> bool:
    from _internal.nk_hook_gate.shell_search_mask import _is_pure_ro_search_segment

    if _is_pure_ro_search_segment(seg):
        return False
    return (
        seg_has_fn(cmd_str, seg)
        or bool(redir_fn(seg))
        or bool(out_fn(seg))
        or bool(arch_fn(seg))
    )


def _extract_candidate_write_targets(cmd_str: str, project_root: Path = _WORKSPACE_ROOT) -> List[str]:
    """Estrae i token candidati di path dai segmenti mutanti escludendo cmdlet di ricerca RO puri."""
    from _internal.nk_hook_gate.ast_inline_guard import extract_python_inline_c_payloads
    from _internal.nk_hook_gate.shell_parser import (
        _deobfuscate_ps_backticks, _extract_archive_targets_segment, _extract_balanced_parens,
        _extract_output_flag_targets_segment, _extract_redirection_targets_single,
        _split_shell_segments, _split_top_level_args, _tokenize_shell_tokens, _unwrap_shell_subcommands,
    )
    from _internal.nk_hook_gate.shell_write_detector import _segment_has_write_indicator

    out: List[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        v = _strip_wrapping_quotes(val).strip()
        if v and v not in seen and _looks_like_write_path_candidate(v):
            seen.add(v)
            out.append(v)

    for raw_sub in (cmd_str, _deobfuscate_ps_backticks(cmd_str), *_unwrap_shell_subcommands(cmd_str)):
        for seg in (_split_shell_segments(raw_sub) or [raw_sub]):
            if not _seg_has_non_ro_write_activity(
                cmd_str, seg, _segment_has_write_indicator, _extract_redirection_targets_single,
                _extract_output_flag_targets_segment, _extract_archive_targets_segment,
            ):
                continue
            tokens = _tokenize_shell_tokens(seg)
            c_payloads, skip_c_indices = extract_python_inline_c_payloads(tokens) if tokens else ([], set())
            if not c_payloads:
                _collect_call_expr_targets(seg, _add, _extract_balanced_parens, _split_top_level_args)
                for m_ass in _ASSIGNED_LITERAL_RE.finditer(seg):
                    _add(m_ass.group(2))
            if tokens:
                _iter_safe_non_inline_tokens(tokens, skip_c_indices, project_root, _add)
    return out


def _is_protected_redir_path(cand: Path, cand_parts_low: List[str]) -> bool:
    """Verifica se una redirezione colpisce directory protette o percorsi NK Proget/Locale/."""
    return _is_nk_proget_locale_target(cand) or any(p in ("nk_external_projects", *_PROTECTED_PROJECT_SEGMENTS) for p in cand_parts_low)


def _classify_gov_redir_artifact(cand: Path, cand_parts_low: List[str], cand_name_low: str) -> Optional[Dict[str, Any]]:
    """Blocca redirezioni shell dirette verso file lock, tensor_sessions, baseline o checkpoint."""
    if cand_name_low in _LOCK_NAMES_LOW:
        return {"decision": "deny", "reason": f"Direct write to {cand.name} outside .staging/ is forbidden ([RULE-ORACLE-LOCK])."}
    if "nk_tracking" in cand_parts_low and ("tensor_sessions" in cand_parts_low or cand_name_low == "active.json"):
        return {"decision": "deny", "reason": "Direct shell redirection to nk_tracking/tensor_sessions/ or ACTIVE.json outside .staging/ is forbidden."}
    if cand_name_low == "quality_baseline.json":
        return {"decision": "deny", "reason": "Direct shell write to quality_baseline.json outside .staging/ is forbidden."}
    if cand_name_low.startswith("checkpoint_") and cand_name_low.endswith(".json"):
        return {"decision": "deny", "reason": "Direct shell redirection to checkpoint_*.json outside .staging/ is forbidden."}
    return None


def _check_redir_lex_preconditions(redir_target: str, project_root: Path) -> Optional[Dict[str, Any]]:
    """Esegue i controlli lessicali preliminari (vuoto, ADS, EX-06, reparse) su redir_target."""
    if redir_target == "__empty_redirect__":
        return {"decision": "deny", "reason": "Malformed or empty shell redirection target is forbidden."}
    if _has_ntfs_ads_stream(redir_target):
        return {"decision": "deny", "reason": "NTFS Alternate Data Streams (:) are forbidden in redirection targets."}
    if _cmd_mentions_protected_local_appdata(redir_target):
        return _deny_local_appdata_nk()
    tc_mod = sys.modules.get("_internal.nk_hook_gate.target_classifier")
    reparse_fn = getattr(tc_mod, "_has_ancestor_reparse_escape", _has_ancestor_reparse_escape) if tc_mod is not None else _has_ancestor_reparse_escape
    if reparse_fn(redir_target, project_root):
        return {"decision": "deny", "reason": "Symlink or reparse point escape on redirection target is forbidden (anti-TOCTOU)."}
    return None


def _check_redir_base_blocks(
    cand: Path, project_root: Path, *, strict_external: bool = False, conv_id: str = "",
) -> Optional[Dict[str, Any]]:
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    return is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external)


def _classify_redirection_target_violation(
    redir_target: str, project_root: Path, *, strict_external: bool = False, conv_id: str = "",
) -> Optional[Dict[str, Any]]:
    """Blocca redirezioni o target di scrittura diretti verso file protetti, Online, nk_hooks, ~/.gemini config o EX-06."""
    if lex_denial := _check_redir_lex_preconditions(redir_target, project_root):
        return lex_denial
    cand = _resolve_target_path(_expand_sensitive_path(redir_target), project_root)
    if base_den := _check_redir_base_blocks(cand, project_root, strict_external=strict_external, conv_id=conv_id):
        return base_den
    if _is_valid_staging_path(cand, project_root):
        return None
    cand_parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    cand_name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")
    if cand_name_low == "patch_notes.md":
        return {"decision": "deny", "reason": "Destructive shell write to PATCH_NOTES.md is forbidden; use prepend-only edit_file."}
    if gov_res := _classify_gov_redir_artifact(cand, cand_parts_low, cand_name_low):
        return gov_res
    if _is_whitelisted_outside_staging(cand, project_root):
        return None
    if _is_protected_redir_path(cand, cand_parts_low):
        return {"decision": "deny", "reason": "Shell redirection to protected directories outside .staging/ is blocked; use win32_2pc_engine.py."}
    eff_root, proj_canon, ws_root = _resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT)
    if any(cand == br or br in cand.parents for br in (eff_root, proj_canon, ws_root)):
        return {"decision": "deny", "reason": "Default-deny: shell redirection inside project root outside .staging/ is forbidden ([RULE-00])."}
    return None


def _classify_non_redirection_write_targets(
    cmd_str: str, project_root: Path, *, strict_external: bool = False, conv_id: str = "",
) -> Optional[Dict[str, Any]]:
    """Valida tutti i target di scrittura non-redirezione contro staging, EX-06, nk_hooks, variables PS e whitelist."""
    from _internal.nk_hook_gate.shell_write_detector import _ps_mutating_var_target_in_seg
    if _ps_mutating_var_target_in_seg(cmd_str):
        return {"decision": "deny", "reason": "Mutating PowerShell cmdlet with dynamic $var path outside %TEMP% is forbidden fail-closed."}
    for cand_tok in _extract_candidate_write_targets(cmd_str, project_root=project_root):
        exp_cand = _resolve_target_path(_expand_sensitive_path(cand_tok), project_root)
        if ext_den := is_out_of_workspace_write_denied(exp_cand, project_root, conv_id, strict_external):
            return ext_den
        if _is_safe_redirection_target(cand_tok, project_root):
            continue
        viol = _classify_redirection_target_violation(cand_tok, project_root, strict_external=strict_external, conv_id=conv_id)
        if viol is not None:
            return viol
    return None


def _inspect_seg_python_c(
    seg: str, project_root: Path, conv_id: str,
    split_tok_fn: Any, extract_py_fn: Any, inspect_src_fn: Any,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Tokenizza un segmento e valida eventuali payload inline python -c."""
    tokens = split_tok_fn(seg)
    if tokens is None:
        return {"decision": "deny", "reason_code": "MALFORMED_SHELL_QUOTES", "reason": "Malformed/unbalanced shell quotes are blocked fail-closed."}, False
    if not tokens:
        return None, False
    payloads, _ = extract_py_fn(tokens)
    if not payloads:
        return None, False
    for code_str in payloads:
        if "\n" in code_str or "\r" in code_str:
            return {"decision": "deny", "reason": "Multi-line python -c one-liner is forbidden ([RULE-01]); write a script in scratch/ or %TEMP%\\nk_diagnostics\\."}, True
        denial = inspect_src_fn(code_str, project_root, conv_id=conv_id)
        if denial is not None:
            return denial, True
    return None, True


def _check_inline_python_ast_blocks(
    cmd_str: str, cmd_deobf: str, project_root: Path, conv_id: str = ""
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Verifica con ast.parse gli inline python -c; restituisce (denial, saw_python_c)."""
    from _internal.nk_hook_gate.ast_inline_guard import extract_python_inline_c_payloads, inspect_python_source_mutations
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments, _tokenize_shell_tokens, _unwrap_shell_subcommands

    saw_python_c = False
    for raw_sub in (cmd_str, cmd_deobf, *_unwrap_shell_subcommands(cmd_str)):
        for seg in (_split_shell_segments(raw_sub) or [raw_sub]):
            den, saw_seg = _inspect_seg_python_c(
                seg, project_root, conv_id, _tokenize_shell_tokens, extract_python_inline_c_payloads, inspect_python_source_mutations,
            )
            saw_python_c = saw_python_c or saw_seg
            if den is not None:
                return den, saw_python_c
    return None, saw_python_c
