# [ROLE]: Shell target parser facade, Temp/scratch script inspector, and python -m analyzer.
"""
Estrazione target redirezione, flag output, archivi e analisi script Temp/scratch/python -m (EX-03).
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any, List, Optional, Tuple

from _internal.nk_hook_gate import expand_temp_env_vars
from _internal.nk_hook_gate.constants import (
    _CMD_WORD_WRITE_RE,
    _CMD_WRITE_INDICATORS,
    _DYNAMIC_PS_EXEC_RE,
    _ENCODED_CMD_RE,
    _HUB_ROOT,
    _PROD_DIR_PREFIXES,
    _PROTECTED_DIR_CMD_RE,
    _PROTECTED_FILE_EXTS,
    _PROTECTED_ROOT_FILENAMES,
    _PS_FLAGS_WITH_ARG,
    _PY_CM_FLAG_RE,
    _UNSTAGE_CODE_DIR_CMD_RE,
    _WORKSPACE_ROOT,
    _is_cmd_switch_tok,
    _is_ps_flag_tok,
    _is_ps_value_flag,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _cmd_mentions_nk_proget_online,
    _cmd_mentions_protected_local_appdata,
    _is_cabina_workspace_root,
    _is_nk_proget_locale_target,
    _is_nk_proget_online_target,
    _is_protected_local_appdata_nk_path,
    _is_safe_redirection_target,
    _is_safe_temp_marker_path,
    _is_valid_staging_path,
    _resolve_target_path,
)
from _internal.nk_hook_gate.ro_security_rules import is_allowed_py_m_args_unsafe
from _internal.nk_hook_gate.shell_archive_targets import (
    _ARCHIVE_VERBS,
    _RO_SEARCH_ARCHIVE_EXEMPT,
    _extract_archive_targets,
    _extract_archive_targets_segment,
    _extract_unpack_archive_calls,
)
from _internal.nk_hook_gate.shell_output_flags import (
    _GIT_LOCAL_VAL_FLAGS,
    _ONLY_MATCHING_O_VERBS,
    _PY_VER_VERB_RE,
    _PY_VERBS_SET,
    _PYTHON_VERBS,
    _REDIR_DUP_RE,
    _SKIP_PFX_FLAGS_OUTPUT,
    _SKIP_VAL_FLAGS_OUTPUT,
    _advance_shell_wrapper_idx,
    _collect_redir_targets_all_modes,
    _extract_output_flag_targets,
    _extract_output_flag_targets_segment,
    _extract_ps_redirection_targets_single,
    _extract_redirection_targets,
    _extract_redirection_targets_single,
    _find_git_subcmd_idx,
    _handle_lower_o_flag,
    _handle_lower_o_or_git_ls,
    _is_git_ls_files_o_exempt,
    _is_python_verb,
    _looks_like_path_token,
    _match_redir_op_and_target_start,
    _maybe_advance_ps_subexpr,
    _norm_exec_verb,
    _parse_flag_eq_or_colon,
    _read_ps_leading_redir_tok,
    _read_redir_target_token,
    _search_flag_skip_step,
    _seg_is_pytest_invocation,
    _skip_env_flags,
    _step_redir_dquote_tok,
    _step_redir_in_double,
    _step_redir_plain_tok,
    _step_redir_quote_or_hs,
    _step_redir_quoted_tok,
)
from _internal.nk_hook_gate.shell_tokenize import (
    _deobfuscate_ps_backticks,
    _extract_balanced_parens,
    _has_unquoted_ps_backtick_obfuscation,
    _norm_cmd_verb,
    _split_shell_segments,
    _split_top_level_args,
    _tokenize_shell_tokens,
    _unwrap_shell_subcommands,
    _unwrap_shell_subcommands_ex,
)

_INTERPRETER_VERBS = _PY_VERBS_SET | frozenset(("powershell", "pwsh", "cmd"))
_SCRIPT_EXTS = frozenset((".py", ".ps1", ".bat", ".cmd", ".vbs", ".js"))
_PY_FLAGS_WITH_ARG = frozenset(("-w", "-x", "--check-hash-based-pycs"))
_CORE_SCRIPT_BASENAMES = frozenset(
    (
        "win32_2pc_engine.py",
        "nk_hook_gate.py",
        "nk_session_bootstrap.py",
        "ast_guard_validator.py",
        "nk_session_handoff.py",
    )
)
_CABINA_SAFE_CORE_SCRIPTS = frozenset(
    ("cabina.py", "cabina_sweep.py", "cabina_l0.py", "cabina_l0_lint.py")
)
_PY_ALLOWED_M_MODULES = frozenset(("pytest", "ruff", "mypy", "json.tool", "py_compile", "venv"))
_PY_M_SPLIT_RE = re.compile(r"^-[bdeiopqrsuvx]*m(.*)$", re.IGNORECASE)
_PS_SCRIPT_PROTECTED_RE = re.compile(
    r"(?:scripts|\.agents|nk_genome|schemas|tests|src_app|oracle_lock|quality_baseline|"
    r"patch_notes|commit_train|tensor_sessions|nk\s+proget|"
    r"appdata[/\\]+local[/\\]+nk_(?:hub|holdout)|%localappdata%|env:localappdata)",
    re.IGNORECASE,
)


def _is_abs_temp_dir_path(expanded: str) -> bool:
    """True se expanded e un path assoluto sotto TEMP/TMP/TMPDIR di sistema."""
    try:
        cand = Path(expanded)
        if not cand.is_absolute():
            return False
        temp_roots = [tempfile.gettempdir()] + [
            ev for k in ("TEMP", "TMP", "TMPDIR") if (ev := os.environ.get(k, "").strip())
        ]
        cand_c = _canonical_path(cand)
        return any(
            (tc := _canonical_path(tr)) == cand_c or tc in cand_c.parents for tr in temp_roots
        )
    except Exception:
        return False


def _is_safe_rel_script_dir(low: str) -> bool:
    for safe_dir in ("scratch/", "nk_diagnostics/"):
        if low.startswith((safe_dir, f"./{safe_dir}")) or f"/{safe_dir}" in low:
            if not any(bad in low.split(safe_dir, 1)[0] for bad in _PROD_DIR_PREFIXES):
                return True
    return False


def _is_temp_or_scratch_script_token(tok: str) -> bool:
    """
    Verifica se un argomento punta a uno script in Temp/scratch/nk_diagnostics fuori da .staging/.
    """
    if not (cleaned := _strip_wrapping_quotes(tok).strip()):
        return False
    expanded = expand_temp_env_vars(cleaned)
    low, raw_low = expanded.replace("\\", "/").lower(), cleaned.replace("\\", "/").lower()
    if ".staging/" in low and not any(
        bad in low.split(".staging/", 1)[0] for bad in _PROD_DIR_PREFIXES
    ):
        return False
    return (
        _is_safe_temp_marker_path(raw_low)
        or _is_safe_temp_marker_path(low)
        or _is_safe_rel_script_dir(low)
        or _is_abs_temp_dir_path(expanded)
    )


def _is_online_or_unstaged_external_arg(val: str, low: str, project_root: Path) -> Optional[bool]:
    """Valuta un argomento verso NK Proget/Online, EX-06 o Locale; True=blocca, False=consenti."""
    cand = _resolve_target_path(val, project_root)
    if (
        _cmd_mentions_nk_proget_online(low)
        or _is_nk_proget_online_target(cand)
        or _cmd_mentions_protected_local_appdata(low)
        or _is_protected_local_appdata_nk_path(cand)
    ):
        return True
    if ".staging/" in low and _is_valid_staging_path(cand, project_root):
        return False
    return True if _is_nk_proget_locale_target(cand) else None


def _arg_targets_protected_outside_staging(raw_arg: str, project_root: Path) -> bool:
    """Verifica se un argomento di script Temp punta a dir o file protetti fuori da .staging/."""
    if not (val := _strip_wrapping_quotes(raw_arg)):
        return False
    if "=" in val and not (len(val) > 2 and val[1] == ":"):
        val = _strip_wrapping_quotes(val.split("=", 1)[1])
    low = val.replace("\\", "/").lower()
    if not low or low.startswith("-"):
        return False
    if (ext_dec := _is_online_or_unstaged_external_arg(val, low, project_root)) is not None:
        return ext_dec
    if _is_safe_temp_marker_path(low):
        return False
    if (
        _PROTECTED_DIR_CMD_RE.search(f" {low} ")
        or _UNSTAGE_CODE_DIR_CMD_RE.search(f" {low} ")
        or "nk_tracking" in low
        or "oracle_lock.json" in low
    ):
        return True
    base = os.path.basename(low.rstrip("/"))
    if base in _PROTECTED_ROOT_FILENAMES:
        return True
    return os.path.splitext(base)[1] in _PROTECTED_FILE_EXTS and not _is_safe_redirection_target(
        val, project_root
    )


def _find_py_script_idx(words: List[str], i: int, n: int) -> Optional[int]:
    while i < n:
        wl = words[i].lower()
        if _PY_CM_FLAG_RE.match(wl):
            return None
        if wl in _PY_FLAGS_WITH_ARG:
            i += 2
        elif wl.startswith("-"):
            i += 1
        else:
            return i
    return None


def _is_ps_file_flag_name(flag_low: str) -> bool:
    return (
        len(flag_low) >= 2 and flag_low[0] in ("-", "/") and "-file".startswith("-" + flag_low[1:])
    )


def _extract_ps_inline_file_tok(word: str) -> Optional[str]:
    wl = word.lower()
    for sep in (":", "="):
        if sep in wl:
            head = wl.split(sep, 1)[0]
            if _is_ps_file_flag_name(head):
                return word.split(sep, 1)[1]
    return None


def _script_tok_at(words: List[str], s_idx: int, v0: str) -> str:
    tok = words[s_idx]
    if v0 in ("powershell", "pwsh") and (inline_f := _extract_ps_inline_file_tok(tok)) is not None:
        return inline_f
    return tok


def _is_ps_cmd_or_enc_flag(wl: str) -> bool:
    return wl in ("-c", "-command", "-encodedcommand", "-enc", "-ec") or wl.startswith(
        ("-c:", "-command:", "/c:", "/command:")
    )


def _find_ps_script_idx(words: List[str], i: int, n: int) -> Optional[int]:
    while i < n:
        wl = words[i].lower()
        if wl == "-" or _is_ps_cmd_or_enc_flag(wl):
            return None
        if _extract_ps_inline_file_tok(words[i]) is not None:
            return i
        if _is_ps_file_flag_name(wl):
            return i + 1 if i + 1 < n else None
        if _is_ps_value_flag(wl):
            i += 2
        elif _is_ps_flag_tok(wl):
            i += 1
        else:
            return i
    return None


def _find_cmd_script_idx(words: List[str], i: int, n: int) -> Optional[int]:
    while i < n:
        if _is_cmd_switch_tok(words[i].lower()):
            i += 1
        else:
            return i
    return None


def _find_invoked_script_index(words: List[str], first_idx: int, v0: str) -> Optional[int]:
    """
    Individua l'indice dello script invocato dall'interprete ignorando i soli flag dell'interprete.
    """
    i, n = first_idx + 1, len(words)
    if _is_python_verb(v0):
        return _find_py_script_idx(words, i, n)
    if v0 in ("powershell", "pwsh"):
        return _find_ps_script_idx(words, i, n)
    return _find_cmd_script_idx(words, i, n) if v0 == "cmd" else None


def _extract_python_m_target(words: List[str], first_idx: int) -> Optional[tuple[str, int]]:
    """Estrae (module_name, next_arg_idx) per invocazioni `python -m <mod>` (incluso -Bm)."""
    i, n = first_idx + 1, len(words)
    while i < n:
        wl = words[i].lower()
        if m_m := _PY_M_SPLIT_RE.match(wl):
            tail = m_m.group(1)
            if tail:
                return tail.lower(), i + 1
            return (words[i + 1].lower(), i + 2) if i + 1 < n else ("", n)
        if wl in _PY_FLAGS_WITH_ARG:
            i += 2
        elif wl.startswith("-"):
            i += 1
        else:
            return None
    return None


def _is_python_m_targeting_protected(words: List[str], first_idx: int, project_root: Path) -> bool:
    """Consente `python -m` solo per _PY_ALLOWED_M_MODULES senza flag/output protetti (D11)."""
    if (m_hit := _extract_python_m_target(words, first_idx)) is None:
        return False
    mod_name, arg_start = m_hit
    return mod_name not in _PY_ALLOWED_M_MODULES or is_allowed_py_m_args_unsafe(
        mod_name,
        words[arg_start:],
        lambda w: _arg_targets_protected_outside_staging(w, project_root),
    )


def _is_cabina_core_script_tok(tok: str, project_root: Path) -> bool:
    cand = _resolve_target_path(
        expand_temp_env_vars(_strip_wrapping_quotes(tok).strip()), project_root
    )
    return (
        cand.parent == _canonical_path(project_root)
        and cand.name.lower() in _CABINA_SAFE_CORE_SCRIPTS
    )


def _is_cabina_unsafe_interpreter_seg(
    words: List[str], first_idx: int, v0: str, project_root: Path
) -> bool:
    if not _is_cabina_workspace_root(project_root):
        return False
    if _is_python_verb(v0) and _extract_python_m_target(words, first_idx) is not None:
        return True
    s_idx = _find_invoked_script_index(words, first_idx, v0)
    if s_idx is None or s_idx >= len(words):
        return False
    return not (_is_python_verb(v0) and _is_cabina_core_script_tok(words[s_idx], project_root))


def _inspect_temp_shell_script_content(cleaned_tok: str, project_root: Path) -> bool:
    """Ispeziona il contenuto di script .ps1/.bat/.cmd in Temp/scratch in fail-closed se protetti
    (EX-03).
    """
    from _internal.nk_hook_gate.shell_write_detector import _has_inline_governance_env_tampering

    try:
        cand = _resolve_target_path(
            expand_temp_env_vars(_strip_wrapping_quotes(cleaned_tok)), project_root
        )
        if _is_valid_staging_path(cand, project_root) or (
            not cand.exists() and not cand.is_symlink()
        ):
            return False
        if not cand.is_file() or cand.stat().st_size > 524_288:
            return True
        text = cand.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    low = text.replace("\\", "/").lower()
    if (
        _ENCODED_CMD_RE.search(text)
        or _DYNAMIC_PS_EXEC_RE.search(text)
        or _has_inline_governance_env_tampering(text)
    ):
        return True
    has_mut = (
        any(ind in low for ind in _CMD_WRITE_INDICATORS)
        or bool(_CMD_WORD_WRITE_RE.search(low))
        or ">" in text
    )
    return bool(has_mut and _PS_SCRIPT_PROTECTED_RE.search(low))


def _is_temp_script_body_unsafe(
    v0: str,
    cleaned_tok: str,
    tok_low: str,
    project_root: Path,
    inspect_py_fn: Any,
    conv_id: str = "",
    *,
    is_leaf: bool = False,
) -> bool:
    if "/nk_sandbox_" not in tok_low and (
        "/scripts/" in tok_low
        or os.path.basename(tok_low) in _CORE_SCRIPT_BASENAMES
        or (_HUB_ROOT / "scripts" / os.path.basename(tok_low)).is_file()
    ):
        return True
    if _is_python_verb(v0):
        res = (
            inspect_py_fn(cleaned_tok, project_root, conv_id=conv_id, is_leaf=is_leaf)
            if conv_id
            else inspect_py_fn(cleaned_tok, project_root, is_leaf=is_leaf)
        )
        return res is not None
    return os.path.splitext(tok_low)[1] in (".ps1", ".bat", ".cmd") and (
        _inspect_temp_shell_script_content(cleaned_tok, project_root)
    )


def _resolve_interpreter_seg(seg: str) -> Optional[Tuple[List[str], int, str]]:
    tokens = _tokenize_shell_tokens(seg)
    if not tokens or len(tokens) < 2:
        return None
    words = [u for _, u, _ in tokens]
    first_idx = _advance_shell_wrapper_idx(words, 0)
    if first_idx >= len(words):
        return None
    v0 = _norm_exec_verb(words[first_idx])
    if v0 == ".":
        return (words, first_idx, "powershell")
    return (words, first_idx, v0) if (v0 in _INTERPRETER_VERBS or _is_python_verb(v0)) else None


def _is_seg_unsafe_script_or_m(
    words: List[str], first_idx: int, v0: str, project_root: Path
) -> bool:
    if _is_cabina_unsafe_interpreter_seg(words, first_idx, v0, project_root):
        return True
    return _is_python_verb(v0) and _is_python_m_targeting_protected(words, first_idx, project_root)


def _resolve_temp_script_tok(words: List[str], script_idx: Optional[int], v0: str) -> Optional[str]:
    if script_idx is None or script_idx >= len(words):
        return None
    raw_tok = _script_tok_at(words, script_idx, v0)
    return raw_tok if _is_temp_or_scratch_script_token(raw_tok) else None


def _seg_has_unstaged_temp_script(
    seg: str,
    project_root: Path,
    inspect_py_fn: Any,
    conv_id: str = "",
    *,
    is_leaf: bool = False,
) -> bool:
    if (resolved := _resolve_interpreter_seg(seg)) is None:
        return False
    words, first_idx, v0 = resolved
    if _is_seg_unsafe_script_or_m(words, first_idx, v0, project_root):
        return True
    script_idx = _find_invoked_script_index(words, first_idx, v0)
    if (raw_script_tok := _resolve_temp_script_tok(words, script_idx, v0)) is None:
        return False
    cleaned_tok = expand_temp_env_vars(_strip_wrapping_quotes(raw_script_tok).strip())
    tok_low = cleaned_tok.replace("\\", "/").lower()
    if _is_temp_script_body_unsafe(
        v0, cleaned_tok, tok_low, project_root, inspect_py_fn, conv_id=conv_id, is_leaf=is_leaf
    ):
        return True
    ext = os.path.splitext(tok_low)[1]
    if not _is_python_verb(v0) and ext and ext not in _SCRIPT_EXTS:
        return False
    return any(
        _arg_targets_protected_outside_staging(words[idx_w], project_root)
        for idx_w in range(first_idx + 1, len(words))
        if idx_w != script_idx
    )


def _has_unstaged_temp_script_targeting_protected(
    cmd_str: str, project_root: Path = _WORKSPACE_ROOT, *, conv_id: str = "", is_leaf: bool = False
) -> bool:
    """Rileva script Temp/scratch (Python, PS1, python -m) che mutano percorsi protetti (EX-03)."""
    if not cmd_str:
        return False
    from _internal.nk_hook_gate.ast_inline_guard import inspect_script_file_ast

    seen_segs: set[str] = set()
    for raw_sub in dict.fromkeys(
        (cmd_str, _deobfuscate_ps_backticks(cmd_str), *_unwrap_shell_subcommands(cmd_str))
    ):
        for seg in _split_shell_segments(raw_sub):
            if seg not in seen_segs:
                seen_segs.add(seg)
                if _seg_has_unstaged_temp_script(
                    seg, project_root, inspect_script_file_ast, conv_id=conv_id, is_leaf=is_leaf
                ):
                    return True
    return False


__all__ = [
    "_ARCHIVE_VERBS",
    "_GIT_LOCAL_VAL_FLAGS",
    "_INTERPRETER_VERBS",
    "_ONLY_MATCHING_O_VERBS",
    "_PS_FLAGS_WITH_ARG",
    "_PYTHON_VERBS",
    "_PY_VERBS_SET",
    "_PY_VER_VERB_RE",
    "_REDIR_DUP_RE",
    "_RO_SEARCH_ARCHIVE_EXEMPT",
    "_SKIP_PFX_FLAGS_OUTPUT",
    "_SKIP_VAL_FLAGS_OUTPUT",
    "_advance_shell_wrapper_idx",
    "_arg_targets_protected_outside_staging",
    "_collect_redir_targets_all_modes",
    "_deobfuscate_ps_backticks",
    "_extract_archive_targets",
    "_extract_archive_targets_segment",
    "_extract_balanced_parens",
    "_extract_output_flag_targets",
    "_extract_output_flag_targets_segment",
    "_extract_ps_redirection_targets_single",
    "_extract_redirection_targets",
    "_extract_redirection_targets_single",
    "_extract_unpack_archive_calls",
    "_find_git_subcmd_idx",
    "_find_invoked_script_index",
    "_handle_lower_o_flag",
    "_handle_lower_o_or_git_ls",
    "_has_unquoted_ps_backtick_obfuscation",
    "_has_unstaged_temp_script_targeting_protected",
    "_is_git_ls_files_o_exempt",
    "_is_python_verb",
    "_is_temp_or_scratch_script_token",
    "_looks_like_path_token",
    "_match_redir_op_and_target_start",
    "_maybe_advance_ps_subexpr",
    "_norm_cmd_verb",
    "_norm_exec_verb",
    "_parse_flag_eq_or_colon",
    "_read_ps_leading_redir_tok",
    "_read_redir_target_token",
    "_search_flag_skip_step",
    "_seg_is_pytest_invocation",
    "_skip_env_flags",
    "_split_shell_segments",
    "_split_top_level_args",
    "_step_redir_dquote_tok",
    "_step_redir_in_double",
    "_step_redir_plain_tok",
    "_step_redir_quote_or_hs",
    "_step_redir_quoted_tok",
    "_tokenize_shell_tokens",
    "_unwrap_shell_subcommands",
    "_unwrap_shell_subcommands_ex",
]
