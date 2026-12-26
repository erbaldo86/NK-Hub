# [ROLE]: Non-redirection write target extraction and EX-06/Cabina RO target classification.
"""
Estrazione e classificazione dei target di scrittura non-redirezione per write_gate (EX-06, Cabina
RO, shutil dst-only).
"""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from _internal.nk_hook_gate.constants import (
    _PROTECTED_FILE_EXTS,
    _PROTECTED_ROOT_FILENAMES,
    _WORKSPACE_ROOT,
    _expand_sensitive_path,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.path_safety import (
    _classify_redirection_target_violation,
    _cmd_mentions_protected_local_appdata,
    _is_cabina_workspace_root,
    _is_safe_redirection_target,
    _resolve_target_path,
)

if TYPE_CHECKING:
    from pathlib import Path
else:
    Path = Any

_CALL_PATH_TOKEN_RE = re.compile(
    r"(?:\b(?:open|fileio|streamwriter|filestream|fileinfo|writealltext|writeallbytes|writealllines|appendalltext|appendalllines|"
    r"create|createtext|appendtext|delete|createsymboliclink|createhardlink|setattributes|openwrite|createdirectory|invoke|"
    r"copyfile|copyfileobj|copy2|copytree|copy|move|rmtree|unpack_archive|extractall|unlink|remove|rmdir|makedirs|mkdir|rename|replace|connect|join)|"
    r"\b(?:pure)?(?:posix|windows)?path)\s*\(",
    re.IGNORECASE,
)
_QUOTED_NOSPACE_LITERAL_RE = re.compile(r"""(['"])([^'"\n\r]{1,300})\1""")
_ASSIGNED_LITERAL_RE = re.compile(r"""=\s*(['"])([^'"\n\r]{1,300})\1""")
_VALUE_NEXT_FLAGS = frozenset(
    (
        "-value",
        "--value",
        "--content",
        "--message",
        "--reason",
        "--prompt",
        "--prompt-text",
        "-pattern",
        "-itemtype",
        "-encoding",
        "-type",
        "-format",
    )
)
_PATH_PREFIX_FLAG_NAMES = frozenset(
    (
        "p",
        "pa",
        "pat",
        "path",
        "lp",
        "lit",
        "literalpath",
        "filepath",
        "fp",
        "destination",
        "destinationpath",
        "dest",
        "target",
        "targetpath",
        "name",
        "newname",
        "infile",
        "in-file",
        "outfile",
        "out-file",
    )
)
_PATH_FLAG_MIN_PREFIXES: Tuple[Tuple[str, int], ...] = (
    ("path", 1),
    ("literalpath", 1),
    ("filepath", 4),
    ("destinationpath", 2),
    ("targetpath", 2),
    ("name", 2),
    ("newname", 3),
    ("infile", 3),
    ("in-file", 3),
    ("outfile", 4),
    ("out-file", 4),
)
_CABINA_SAFE_SWITCH_FLAGS = frozenset(("force", "nonewline", "passthru"))
_NESTED_WRITE_LIST_KEYS = frozenset(
    ("edits", "files", "targets", "changes", "operations", "patches", "replacementchunks")
)
_PS_FLAG_KV_RE = re.compile(r"^--?([a-z][a-z0-9_-]*)[:=](.+)$", re.IGNORECASE)
_REDIR_OP_TOKENS = frozenset(
    (">", ">>", "1>", "1>>", "2>", "2>>", "*>", "2>&1", "1>&2", ">&2", "|")
)
_SC_AC_VERBS = frozenset(("set-content", "add-content", "sc", "ac"))
_BARE_PROTECTED_NAMES = frozenset(
    (
        "scripts",
        ".agents",
        "tests",
        "nk_genome",
        "nk_tracking",
        "schemas",
        ".wal",
        "src_app",
        "src",
        "app",
        "core",
    )
)
_PS_COPY_LIKE_SHUTIL = ("copy", "copy2", "copyfile", "copytree")
_DOTNET_IO_TYPE_NAMES = frozenset(
    (
        "system.io.file",
        "io.file",
        "system.io.directory",
        "io.directory",
        "system.io.streamwriter",
        "io.streamwriter",
        "system.io.filestream",
        "io.filestream",
        "system.io.fileinfo",
        "io.fileinfo",
        "system.io.directoryinfo",
        "io.directoryinfo",
        "system.io.binarywriter",
        "io.binarywriter",
        "system.environment",
        "environment",
        "system.management.automation.scriptblock",
        "scriptblock",
        "type",
    )
)
_DOTNET_SHORT_TYPES = frozenset(
    ("file", "directory", "streamwriter", "filestream", "fileinfo", "directoryinfo", "binarywriter")
)
_DOTNET_SHORT_MEMBERS = frozenset(
    (
        "new",
        "create",
        "createtext",
        "writealltext",
        "writeallbytes",
        "writealllines",
        "appendalltext",
        "appendalllines",
        "appendtext",
        "openwrite",
        "copy",
        "move",
        "delete",
        "replace",
        "createdirectory",
    )
)
_CABINA_SAFE_KV_SKIP_FLAGS = frozenset(("value", "encoding", "nonewline", "force", "passthru"))


def _is_path_flag_name(flag_name: str) -> bool:
    fn = flag_name.lower()
    if fn in _PATH_PREFIX_FLAG_NAMES:
        return True
    return any(
        len(fn) >= min_len and full.startswith(fn) for full, min_len in _PATH_FLAG_MIN_PREFIXES
    )


def _is_bare_write_target(base: str, strict_cabina: bool) -> bool:
    stem = base.split(":", 1)[0].rstrip("]. ")
    if (
        stem in _PROTECTED_ROOT_FILENAMES
        or stem in _BARE_PROTECTED_NAMES
        or os.path.splitext(stem)[1] in _PROTECTED_FILE_EXTS
    ):
        return True
    return strict_cabina and not base.startswith("-")


def _is_non_path_write_tok(low: str, norm: str) -> bool:
    _ = norm
    if low.startswith(("http://", "https://")):
        return True
    head = low.split("(", 1)[0]
    if "/" in head or os.path.splitext(head)[1] in _PROTECTED_FILE_EXTS:
        return False
    if "]::" in head:
        left, right = head.split("]::", 1)
        return right in _DOTNET_SHORT_MEMBERS and (
            (left[1:].strip() in _DOTNET_IO_TYPE_NAMES)
            if left.startswith("[")
            else (left in _DOTNET_SHORT_TYPES)
        )
    return (
        head.startswith("[") and head.endswith("]") and head[1:-1].strip() in _DOTNET_IO_TYPE_NAMES
    )


def _looks_like_write_path_candidate(tok: str, *, strict_cabina: bool = False) -> bool:
    """Determina se un token rappresenta un path o nome file rilevante per controllo B1."""
    cleaned = _strip_wrapping_quotes(tok).strip()
    if cleaned in (
        "",
        "__staged_safe__",
        "__temp_safe__",
        "__safe_si__",
        "__safe_prompt__",
        "__safe_search_pat__",
    ):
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


def _allowed_py_script_idx(
    tokens: List[Tuple[str, str, bool]], project_root: Path
) -> Optional[int]:
    """Restituisce l'indice dello script Python invocato solo se risiede in scripts/ produzione."""
    from _internal.nk_hook_gate.shell_parser import (
        _advance_shell_wrapper_idx,
        _find_invoked_script_index,
        _is_python_verb,
        _norm_exec_verb,
    )
    from _internal.nk_hook_gate.shell_write_detector import _is_allowed_script_parent

    words = [u for _, u, _ in tokens]
    first_idx = _advance_shell_wrapper_idx(words, 0)
    if first_idx >= len(words):
        return None
    v0 = _norm_exec_verb(words[first_idx])
    if not _is_python_verb(v0):
        return None
    s_idx = _find_invoked_script_index(words, first_idx, v0)
    return (
        s_idx
        if (
            s_idx is not None
            and s_idx < len(words)
            and _is_allowed_script_parent(words[s_idx], project_root)
        )
        else None
    )


def _extract_path_prefix_arg(unq_t: str) -> Optional[str]:
    m = _PS_FLAG_KV_RE.match(unq_t)
    if not m or not _is_path_flag_name(m.group(1)):
        return None
    return m.group(2)


def _is_bare_cmd_verb_tok(idx_t: int, unq_t: str) -> bool:
    return idx_t == 0 and not unq_t.startswith("-") and "/" not in unq_t and "\\" not in unq_t


def _should_skip_sc_ac_val(
    strict_cabina: bool, verb_low: str, pos_seen: int, saw_unknown_flag: bool = False
) -> bool:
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


def _handle_non_inline_flag(
    unq_t: str, was_q: bool, strict_cabina: bool, state: List[Any], add_fn: Any
) -> bool:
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
    if (
        not was_q
        and unq_t.startswith("-")
        and unq_t.lstrip("-").lower() in _CABINA_SAFE_SWITCH_FLAGS
    ):
        return True
    if unq_t.startswith("-") and not was_q:
        state[3] = True
        return True
    return False


def _step_non_inline_tok(
    unq_t: str, was_q: bool, verb_low: str, strict_cabina: bool, state: List[Any], add_fn: Any
) -> None:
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


def _iter_safe_non_inline_tokens(
    tokens: List[Tuple[str, str, bool]],
    skip_c_indices: set[int],
    project_root: Path,
    add_fn: Any,
    *,
    strict_cabina: bool = False,
) -> None:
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


def _collect_call_expr_targets(
    seg: str, _add: Any, _extract_balanced_parens: Any, _split_top_level_args: Any
) -> None:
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
                elif "=" in arg and arg.split("=", 1)[0].strip().lower() in (
                    "dst",
                    "target",
                    "extract_dir",
                ):
                    _add(arg.split("=", 1)[1].strip())
            continue
        for arg in p_args:
            _add(arg.split("=", 1)[1].strip() if "=" in arg else arg)
        for m_lit in _QUOTED_NOSPACE_LITERAL_RE.finditer(inner):
            _add(m_lit.group(2))


def _seg_has_non_ro_write_activity(
    cmd_str: str, seg: str, seg_has_fn: Any, redir_fn: Any, out_fn: Any, arch_fn: Any
) -> bool:
    from _internal.nk_hook_gate.shell_write_detector import _is_pure_ro_search_segment

    return (
        False
        if _is_pure_ro_search_segment(seg)
        else (
            seg_has_fn(cmd_str, seg)
            or bool(redir_fn(seg))
            or bool(out_fn(seg))
            or bool(arch_fn(seg))
        )
    )


def _seg_strict_cabina(
    is_cab: bool, cmd_str: str, seg: str, seg_has_fn: Any, out_fn: Any, arch_fn: Any
) -> bool:
    return is_cab and (seg_has_fn(cmd_str, seg) or bool(out_fn(seg)) or bool(arch_fn(seg)))


def _collect_seg_write_targets(
    seg: str,
    project_root: Path,
    strict_c: bool,
    add_raw: Any,
    extract_py_fn: Any,
    tok_fn: Any,
    bal_fn: Any,
    split_fn: Any,
) -> None:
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
        _iter_safe_non_inline_tokens(
            tokens, skip_c_indices, project_root, _add_seg, strict_cabina=strict_c
        )
    if strict_c and not c_payloads and not matched:
        add_raw("__unresolved_cabina_write__", True)


def _extract_candidate_write_targets(
    cmd_str: str, project_root: Path = _WORKSPACE_ROOT
) -> List[str]:
    """
    Estrae i token candidati di path dai segmenti mutanti escludendo cmdlet di ricerca RO puri.
    """
    from _internal.nk_hook_gate import extract_python_inline_c_payloads
    from _internal.nk_hook_gate.shell_parser import (
        _deobfuscate_ps_backticks,
        _extract_archive_targets_segment,
        _extract_balanced_parens,
        _extract_output_flag_targets_segment,
        _extract_redirection_targets_single,
        _split_shell_segments,
        _split_top_level_args,
        _tokenize_shell_tokens,
        _unwrap_shell_subcommands,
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

    for raw_sub in (
        cmd_str,
        _deobfuscate_ps_backticks(cmd_str),
        *_unwrap_shell_subcommands(cmd_str),
    ):
        for seg in _split_shell_segments(raw_sub) or [raw_sub]:
            if not _seg_has_non_ro_write_activity(
                cmd_str,
                seg,
                _segment_has_write_indicator,
                _extract_redirection_targets_single,
                _extract_output_flag_targets_segment,
                _extract_archive_targets_segment,
            ):
                continue
            strict_c = _seg_strict_cabina(
                is_cab,
                cmd_str,
                seg,
                _segment_has_write_indicator,
                _extract_output_flag_targets_segment,
                _extract_archive_targets_segment,
            )
            _collect_seg_write_targets(
                seg,
                project_root,
                strict_c,
                _add,
                extract_python_inline_c_payloads,
                _tokenize_shell_tokens,
                _extract_balanced_parens,
                _split_top_level_args,
            )
    return out


def _classify_non_redirection_write_targets(
    cmd_str: str, project_root: Path, *, strict_external: bool = False, conv_id: str = ""
) -> Optional[Dict[str, Any]]:
    """
    Valida tutti i target di scrittura non-redirezione contro staging, EX-06, nk_hooks, variables PS
    e whitelist.
    """
    from _internal.nk_hook_gate.shell_write_detector import _ps_mutating_var_target_in_seg
    from _internal.nk_hook_gate.turbo_policy_guard import is_out_of_workspace_write_denied

    if _ps_mutating_var_target_in_seg(cmd_str):
        return {
            "decision": "deny",
            "reason": (
                "Mutating PowerShell cmdlet with dynamic $var path outside %TEMP% is forbidden "
                "fail-closed."
            ),
        }
    for cand_tok in _extract_candidate_write_targets(cmd_str, project_root=project_root):
        exp_cand = _resolve_target_path(_expand_sensitive_path(cand_tok), project_root)
        if ext_den := is_out_of_workspace_write_denied(
            exp_cand, project_root, conv_id, strict_external
        ):
            return ext_den
        if _is_safe_redirection_target(cand_tok, project_root):
            continue
        if (
            viol := _classify_redirection_target_violation(
                cand_tok, project_root, strict_external=strict_external, conv_id=conv_id
            )
        ) is not None:
            return viol
    return None


__all__: list[str] = []
