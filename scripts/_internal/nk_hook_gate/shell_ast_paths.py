"""Analisi script Temp/scratch, python -m, contenuto .ps1 Temp e argomenti verso percorsi protetti (EX-03)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, List, Optional, Tuple

from _internal.nk_hook_gate.ast_sink_guard import expand_temp_env_vars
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
    _UNSTAGE_CODE_DIR_CMD_RE,
    _WORKSPACE_ROOT,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.guard_helpers_v4 import _PY_CM_FLAG_RE
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _cmd_mentions_nk_proget_online,
    _cmd_mentions_protected_local_appdata,
    _is_nk_proget_locale_target,
    _is_nk_proget_online_target,
    _is_protected_local_appdata_nk_path,
    _is_safe_redirection_target,
    _is_safe_temp_marker_path,
    _is_valid_staging_path,
    _resolve_target_path,
)
from _internal.nk_hook_gate.shell_parser import (
    _deobfuscate_ps_backticks,
    _norm_cmd_verb,
    _split_shell_segments,
    _tokenize_shell_tokens,
    _unwrap_shell_subcommands,
)

_INTERPRETER_VERBS = frozenset(("python", "python3", "py", "pythonw", "pyw", "python3w", "powershell", "pwsh", "cmd"))
_PYTHON_VERBS = frozenset(("python", "python3", "py", "pythonw", "pyw", "python3w"))
_SCRIPT_EXTS = frozenset((".py", ".ps1", ".bat", ".cmd", ".vbs", ".js"))
_PY_FLAGS_WITH_ARG = frozenset(("-w", "-x", "--check-hash-based-pycs"))
_PS_FLAGS_WITH_ARG = frozenset(
    ("-executionpolicy", "-ep", "-windowstyle", "-inputformat", "-outputformat")
)
_CORE_SCRIPT_BASENAMES = frozenset(
    (
        "win32_2pc_engine.py",
        "nk_hook_gate.py",
        "nk_acs_fastguard.py",
        "nk_session_bootstrap.py",
        "vibe_sprint_router.py",
        "ast_guard_validator.py",
        "nk_registry_indexer.py",
    )
)
_PY_DANGEROUS_M_MODULES = frozenset(
    (
        "win32_2pc_engine",
        "tensor_rsi",
        "nk_hook_gate",
        "nk_transcript_tools",
        "rsi_convergence_engine",
        "quality_baseline_manager",
        "dast_sandbox_runner",
        "platform_runner",
        "nk_sovereign_mcp",
        "zipfile",
        "tarfile",
        "shutil",
        "compileall",
        "pip",
        "ensurepip",
        "http.server",
    )
)
_PY_M_SPLIT_RE = re.compile(r"^-[bdeiopqrsuvx]*m(.*)$", re.IGNORECASE)
_PS_SCRIPT_PROTECTED_RE = re.compile(
    r"(?:scripts|\.agents|nk_genome|schemas|tests|src_app|oracle_lock|quality_baseline|patch_notes|commit_train|tensor_sessions|nk\s+proget|appdata[/\\]+local[/\\]+nk_(?:hub|holdout)|%localappdata%|env:localappdata)",
    re.IGNORECASE,
)


def _is_abs_temp_dir_path(expanded: str) -> bool:
    """True se expanded e un path assoluto sotto TEMP/TMP/TMPDIR di sistema."""
    try:
        import tempfile

        cand = Path(expanded)
        if not cand.is_absolute():
            return False
        temp_roots = [tempfile.gettempdir()] + [
            ev for env_k in ("TEMP", "TMP", "TMPDIR") if (ev := os.environ.get(env_k, "").strip())
        ]
        cand_c = _canonical_path(cand)
        return any((tc := _canonical_path(tr)) == cand_c or tc in cand_c.parents for tr in temp_roots)
    except Exception:
        return False


def _is_safe_rel_script_dir(low: str) -> bool:
    for safe_dir in ("scratch/", "nk_diagnostics/"):
        if low.startswith((safe_dir, f"./{safe_dir}")) or f"/{safe_dir}" in low:
            prefix = low.split(safe_dir, 1)[0]
            if not any(bad in prefix for bad in _PROD_DIR_PREFIXES):
                return True
    return False


def _is_temp_or_scratch_script_token(tok: str) -> bool:
    """Verifica se un argomento punta a uno script in Temp/scratch/nk_diagnostics fuori da .staging/."""
    cleaned = _strip_wrapping_quotes(tok).strip()
    if not cleaned:
        return False
    expanded = expand_temp_env_vars(cleaned)
    low = expanded.replace("\\", "/").lower()
    raw_low = cleaned.replace("\\", "/").lower()
    if ".staging/" in low and not any(bad in low.split(".staging/", 1)[0] for bad in _PROD_DIR_PREFIXES):
        return False
    if _is_safe_temp_marker_path(raw_low) or _is_safe_temp_marker_path(low):
        return True
    if _is_safe_rel_script_dir(low):
        return True
    return _is_abs_temp_dir_path(expanded)


def _is_online_or_unstaged_external_arg(val: str, low: str, project_root: Path) -> Optional[bool]:
    """Valuta un argomento verso NK Proget/Online, EX-06 o Locale; True=blocca, False=consenti."""
    cand = _resolve_target_path(val, project_root)
    if _cmd_mentions_nk_proget_online(low) or _is_nk_proget_online_target(cand):
        return True
    if _cmd_mentions_protected_local_appdata(low) or _is_protected_local_appdata_nk_path(cand):
        return True
    if ".staging/" in low and _is_valid_staging_path(cand, project_root):
        return False
    return True if _is_nk_proget_locale_target(cand) else None


def _arg_targets_protected_outside_staging(raw_arg: str, project_root: Path) -> bool:
    """Verifica se un argomento di script Temp punta a dir o file protetti fuori da .staging/."""
    val = _strip_wrapping_quotes(raw_arg)
    if not val:
        return False
    if "=" in val and not (len(val) > 2 and val[1] == ":"):
        val = _strip_wrapping_quotes(val.split("=", 1)[1])
    norm = val.replace("\\", "/")
    low = norm.lower()
    if not low or low.startswith("-"):
        return False
    ext_decision = _is_online_or_unstaged_external_arg(val, low, project_root)
    if ext_decision is not None:
        return ext_decision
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
    _, ext = os.path.splitext(base)
    return ext in _PROTECTED_FILE_EXTS and not _is_safe_redirection_target(val, project_root)


def _find_invoked_script_index(words: List[str], first_idx: int, v0: str) -> Optional[int]:
    """Individua l'indice dello script invocato dall'interprete ignorando i soli flag dell'interprete."""
    i = first_idx + 1
    n = len(words)
    if v0 in _PYTHON_VERBS:
        while i < n:
            wl = words[i].lower()
            if _PY_CM_FLAG_RE.match(wl):
                return None
            if wl in _PY_FLAGS_WITH_ARG:
                i += 2
                continue
            if wl.startswith("-"):
                i += 1
                continue
            return i
        return None
    if v0 in ("powershell", "pwsh"):
        while i < n:
            wl = words[i].lower()
            if wl in ("-c", "-command", "-encodedcommand", "-enc", "-ec"):
                return None
            if wl in ("-file", "-f"):
                return i + 1 if i + 1 < n else None
            if wl in _PS_FLAGS_WITH_ARG:
                i += 2
                continue
            if wl.startswith("-"):
                i += 1
                continue
            return i
        return None
    if v0 == "cmd":
        while i < n:
            wl = words[i].lower()
            if wl in ("/c", "/k", "/d", "/a", "/u", "/q", "/s", "/x", "/y", "/e:on", "/e:off"):
                i += 1
                continue
            if wl.startswith("/"):
                i += 1
                continue
            return i
    return None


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
            continue
        if wl.startswith("-"):
            i += 1
            continue
        return None
    return None


def _is_python_m_targeting_protected(words: List[str], first_idx: int, project_root: Path) -> bool:
    """Blocca `python -m` pericolosi (zipfile/tarfile/win32_2pc_engine/pip/http.server) o con argomenti protetti."""
    m_hit = _extract_python_m_target(words, first_idx)
    if m_hit is None:
        return False
    mod_name, arg_start = m_hit
    base_mod = mod_name[len("scripts.") :] if mod_name.startswith("scripts.") else mod_name
    if any(base_mod == dm or base_mod.startswith(dm + ".") for dm in _PY_DANGEROUS_M_MODULES):
        return True
    if any(_arg_targets_protected_outside_staging(words[idx_w], project_root) for idx_w in range(arg_start, len(words))):
        return True
    return False


def _inspect_temp_shell_script_content(cleaned_tok: str, project_root: Path) -> bool:
    """Ispeziona il contenuto di script .ps1/.bat/.cmd in Temp/scratch in fail-closed se protetti (EX-03)."""
    from _internal.nk_hook_gate.shell_write_detector import _has_inline_governance_env_tampering
    try:
        cand = _resolve_target_path(expand_temp_env_vars(_strip_wrapping_quotes(cleaned_tok)), project_root)
        if _is_valid_staging_path(cand, project_root) or (not cand.exists() and not cand.is_symlink()):
            return False
        if not cand.is_file() or cand.stat().st_size > 524_288:
            return True
        text = cand.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    low = text.replace("\\", "/").lower()
    if _ENCODED_CMD_RE.search(text) or _DYNAMIC_PS_EXEC_RE.search(text) or _has_inline_governance_env_tampering(text):
        return True
    has_mut = any(ind in low for ind in _CMD_WRITE_INDICATORS) or bool(_CMD_WORD_WRITE_RE.search(low)) or ">" in text
    return bool(has_mut and _PS_SCRIPT_PROTECTED_RE.search(low))


def _is_temp_script_body_unsafe(v0: str, cleaned_tok: str, tok_low: str, project_root: Path, inspect_py_fn: Any, conv_id: str = "") -> bool:
    if "/nk_sandbox_" not in tok_low and ("/scripts/" in tok_low or os.path.basename(tok_low) in _CORE_SCRIPT_BASENAMES or (_HUB_ROOT / "scripts" / os.path.basename(tok_low)).is_file()):
        return True
    if v0 in _PYTHON_VERBS:
        res = inspect_py_fn(cleaned_tok, project_root, conv_id=conv_id) if conv_id else inspect_py_fn(cleaned_tok, project_root)
        return res is not None
    _, ext = os.path.splitext(tok_low)
    return ext in (".ps1", ".bat", ".cmd") and _inspect_temp_shell_script_content(cleaned_tok, project_root)


def _resolve_interpreter_seg(seg: str) -> Optional[Tuple[List[str], int, str]]:
    tokens = _tokenize_shell_tokens(seg)
    if not tokens or len(tokens) < 2:
        return None
    words = [u for _, u, _ in tokens]
    first_idx = 1 if len(words) > 1 and words[0] == "&" else 0
    if first_idx >= len(words):
        return None
    v0 = _norm_cmd_verb(words[first_idx])
    return (words, first_idx, v0) if v0 in _INTERPRETER_VERBS else None


def _seg_has_unstaged_temp_script(seg: str, project_root: Path, inspect_py_fn: Any, conv_id: str = "") -> bool:
    resolved = _resolve_interpreter_seg(seg)
    if resolved is None:
        return False
    words, first_idx, v0 = resolved
    if v0 in _PYTHON_VERBS and _is_python_m_targeting_protected(words, first_idx, project_root):
        return True
    script_idx = _find_invoked_script_index(words, first_idx, v0)
    if script_idx is None or script_idx >= len(words) or not _is_temp_or_scratch_script_token(words[script_idx]):
        return False
    cleaned_tok = expand_temp_env_vars(_strip_wrapping_quotes(words[script_idx]).strip())
    tok_low = cleaned_tok.replace("\\", "/").lower()
    if _is_temp_script_body_unsafe(v0, cleaned_tok, tok_low, project_root, inspect_py_fn, conv_id=conv_id):
        return True
    _, ext = os.path.splitext(tok_low)
    if v0 not in _PYTHON_VERBS and ext and ext not in _SCRIPT_EXTS:
        return False
    return any(_arg_targets_protected_outside_staging(words[idx_w], project_root) for idx_w in range(first_idx + 1, len(words)) if idx_w != script_idx)


def _has_unstaged_temp_script_targeting_protected(cmd_str: str, project_root: Path = _WORKSPACE_ROOT, *, conv_id: str = "") -> bool:
    """Rileva script Temp/scratch (Python, PS1, python -m) che mutano percorsi protetti (EX-03)."""
    if not cmd_str:
        return False
    from _internal.nk_hook_gate.ast_inline_guard import inspect_script_file_ast

    seen_segs: set[str] = set()
    for raw_sub in dict.fromkeys((cmd_str, _deobfuscate_ps_backticks(cmd_str), *_unwrap_shell_subcommands(cmd_str))):
        for seg in _split_shell_segments(raw_sub):
            if seg not in seen_segs:
                seen_segs.add(seg)
                if _seg_has_unstaged_temp_script(seg, project_root, inspect_script_file_ast, conv_id=conv_id):
                    return True
    return False
