"""Classificazione principale dei target protetti, CommandContext v5, pytest isolato, Online/EX-06 e AST inline."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common import NK_LOCK_FILENAMES
from _internal.nk_hook_gate import CommandContext, build_command_context, expand_temp_env_vars
from _internal.nk_hook_gate.constants import (
    _CD_SHELL_VERBS, _DESTRUCTIVE_GIT_RE, _DYNAMIC_PS_EXEC_RE, _ENCODED_CMD_RE, _FS_PATH_PREFIX_RE,
    _GOV_ENV_VAR_PAT, _PROTECTED_DIR_CMD_RE, _PS_COMMAND_WRAPPER_RE, _PS_ENV_ALIAS_START_PAT,
    _PS_ENV_MUT_CMDLETS, _PS_ENV_PROV_PAT, _PS_ENV_PSDRIVE_PAT, _PYTEST_CLOUD_DRIVE_MARKERS,
    _PYTEST_ISOLATED_SAFE_RUNNERS, _PYTEST_TEMP_SAFE_MARKERS, _SHELL_CMD_START_RE, _WORKSPACE_ROOT,
    _strip_wrapping_quotes, extract_cd_target, has_stdin_shell_exec,
)
from _internal.nk_hook_gate.path_safety import (
    _canonical_path, _classify_redirection_target_violation, _cmd_mentions_nk_proget_online,
    _cmd_mentions_protected_local_appdata, _deny_cabina_control_plane_ro, _deny_leaf_cabina_write,
    _deny_local_appdata_nk, _deny_online_readonly, _has_ancestor_reparse_escape, _has_ntfs_ads_stream,
    _is_cabina_workspace_root, _is_nk_proget_online_target, _is_protected_local_appdata_nk_path,
    _is_safe_redirection_target, _is_temp_root_path, _is_valid_staging_path, _is_whitelisted_outside_staging,
    _resolve_effective_hub_root, _resolve_target_path, _sanitize_staged_tokens_in_cmd,
)
from _internal.nk_hook_gate.shell_tokenize import _short_env_split_pos, _split_ps_statements_and_pipes, _strip_ps_redirections, check_unbalanced_quotes_fail_closed
from _internal.nk_hook_gate.turbo_policy_guard import (
    check_shell_confidentiality_and_turbo, is_nk_hooks_write_target, is_out_of_workspace_write_denied,
)

_PYTEST_DIRECT_CMD_RE = re.compile(
    r"(?:^|[;&|(\n\r]\s*|&&\s*|\|\|\s*)(?:[\"']?[^\s\"';|&]*[/\\])?pytest(?:\.exe)?(?=$|\s)|(?:^|\s)-m\s+pytest(?=$|\s)",
    re.IGNORECASE,
)
_PLATFORM_CMD_PYTEST_RE = re.compile(r"--cmd(?:=|\s+)[\"']?[^\n\"']*?\bpytest(?:\.exe)?(?=$|\s)", re.IGNORECASE)
_ONLINE_MUTATING_SCRIPT_RE = re.compile(r"\b(?:win32_2pc_engine(?:\.py)?|nk_session_bootstrap(?:\.py)?[^\n;|&]*--scaffold-external|external_project_scaffolder(?:\.py)?)\b", re.IGNORECASE)
_ONLINE_ORACLE_WRITE_RE = re.compile(r"\boracle-lock\b[^\n;|&]*\b(?:freeze|create|seal-local)\b", re.IGNORECASE)
_ORACLE_LOCK_FREEZE_RE = re.compile(r"\boracle-lock\b[^\n;|&]*?\b(?:freeze|create|seal-local)(?=$|\s)", re.IGNORECASE)
_ORACLE_LOCK_VERIFY_RE = re.compile(r"\boracle-lock\b[^\n;|&]*?\bverify(?=$|\s)", re.IGNORECASE)
_LOCK_NAMES = tuple(name.lower() for name in NK_LOCK_FILENAMES)
_CD_SKIP_FLAGS = frozenset(("/d", "-path", "-literalpath", "-lp", "-p"))
_CD_INLINE_PREFIXES = ("-path:", "-literalpath:", "-lp:", "-path=", "-literalpath=", "-lp=")
_PY_VERBS_SET = ("python", "python3", "py", "pythonw", "pyw", "python3w")
_CABINA_RO_GIT_SUBS = frozenset(("status", "log", "diff", "show", "ls-files", "grep", "rev-parse", "branch"))
_CABINA_GIT_RO_BRANCH_FLAGS = frozenset((
    "-a", "--all", "-r", "--remotes", "-l", "--list", "-v", "-vv", "--verbose",
    "--show-current", "--merged", "--no-merged", "--contains", "--no-contains",
    "--points-at", "--sort", "--format", "--color", "--no-color", "--abbrev",
    "--no-abbrev", "-q", "--quiet", "--column", "--no-column",
))
_CABINA_GIT_UNSAFE_RO_LONG_FLAGS = ("--output", "--open-files-in-pager", "--ext-diff", "--textconv")
_CABINA_BLOCKED_ARCHIVE_VERBS = frozenset(("tar", "unzip", "7z", "7za", "expand-archive", "compress-archive"))
_CABINA_BLOCKED_EXT_VERBS = frozenset((
    "node", "bun", "deno", "bash", "sh", "zsh", "dash", "ksh", "ash",
    "perl", "ruby", "php", "lua", "awk", "gawk", "sed",
    "wsl", "cscript", "wscript", "mshta", "rundll32", "regsvr32",
    "ln", "mklink", "fsutil", ".",
))
_CABINA_SAFE_NEW_ITEM_TYPES = frozenset(("file", "directory"))
_CABINA_GIT_VAR_PAT = r"git_[a-z0-9_]+"
_CABINA_PS_ENV_ORDER_LA = rf"(?=[^\n\r;|&}}]*\b{_CABINA_GIT_VAR_PAT}\b)(?=[^\n\r;|&}}]*{_PS_ENV_PROV_PAT})"
_CABINA_GIT_ENV_RE = re.compile(
    rf"(?:\$\{{?env:\s*{_CABINA_GIT_VAR_PAT}\b|\b(?:set(?![-])(?:\s+/[ap])?|export)\b[^\n\r;|&]*?(?:^|[\s\"']){_CABINA_GIT_VAR_PAT}\b"
    rf"|\b{_PS_ENV_MUT_CMDLETS}\b{_CABINA_PS_ENV_ORDER_LA}"
    rf"|{_PS_ENV_ALIAS_START_PAT}{_CABINA_PS_ENV_ORDER_LA}"
    rf"|\b(?:cd|chdir|sl|set-location|pushd|push-location)\b[^\n\r;|&}}]*{_PS_ENV_PROV_PAT}"
    rf"|{_PS_ENV_PSDRIVE_PAT})"
    r"|::\s*(?:setenvironmentvariable|currentdirectory|setcurrentdirectory)\b"
    r"|\bgetmethod\s*\([^\n\r)]*(?:setenvironmentvariable|currentdirectory|setcurrentdirectory)",
    re.IGNORECASE,
)
_PS_ENV_PROV_RE = re.compile(_PS_ENV_PROV_PAT, re.IGNORECASE)
_GOV_ENV_VAR_RE = re.compile(rf"(?:{_PS_ENV_PROV_PAT}[^\s\"';|&}}]*?\b{_GOV_ENV_VAR_PAT}\b|(?<![/\\.])(?<!\$env:)(?<!\$\{{env:)\b{_GOV_ENV_VAR_PAT}\b(?![/\\.]))", re.IGNORECASE)
_LS_ADDR_VAR_RE = re.compile(rf"(?:{_PS_ENV_PROV_PAT}[^\s\"';|&}}]*?\bANTIGRAVITY_LS_ADDRESS\b|(?<![/\\.])\bANTIGRAVITY_LS_ADDRESS\b(?![/\\.]))", re.IGNORECASE)
_CABINA_GIT_VAR_RE = re.compile(rf"(?:{_PS_ENV_PROV_PAT}[^\s\"';|&}}]*?\b{_CABINA_GIT_VAR_PAT}\b|(?<![/\\.])(?<!\$env:)(?<!\$\{{env:)\b{_CABINA_GIT_VAR_PAT}\b(?![/\\.]))", re.IGNORECASE)
_PS_ENV_MUT_SEG_RE = re.compile(
    rf"(?:\b{_PS_ENV_MUT_CMDLETS}\b|{_PS_ENV_ALIAS_START_PAT})",
    re.IGNORECASE,
)
_WG_FORWARD_EXPORTS = frozenset(("_classify_non_redirection_write_targets", "_extract_candidate_write_targets", "_looks_like_write_path_candidate"))
def __getattr__(name: str) -> Any:
    if name in _WG_FORWARD_EXPORTS:
        from _internal.nk_hook_gate import write_gate as _wg
        return getattr(_wg, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _find_seg_python_script(seg: str) -> Optional[tuple[List[tuple[str, str, bool]], int, str]]:
    """Individua token, indice e path normalizzato dello script Python invocato nel segmento."""
    from _internal.nk_hook_gate.shell_parser import _find_invoked_script_index, _norm_cmd_verb, _tokenize_shell_tokens

    if not (tokens := _tokenize_shell_tokens(seg)):
        return None
    words = [u for _, u, _ in tokens]
    first_idx = 1 if words and words[0] == "&" else 0
    v0 = _norm_cmd_verb(words[first_idx]) if first_idx < len(words) else ""
    if v0 not in _PY_VERBS_SET:
        return None
    s_idx = _find_invoked_script_index(words, first_idx, v0)
    return (tokens, s_idx, _strip_wrapping_quotes(words[s_idx]).replace("\\", "/").lower()) if (s_idx is not None and s_idx < len(tokens)) else None


def _invoked_safe_runner_basename(seg: str) -> str:
    """Restituisce il basename esatto dello script sicuro invocato, escludendo argomenti o path Temp."""
    if (hit := _find_seg_python_script(seg)) is None:
        return ""
    _, _, sc_norm = hit
    if not sc_norm.endswith(".py") or any(bad in sc_norm for bad in ("..", "scratch/", "%temp%", "%tmp%", "$env:temp", "$env:tmp", "/tmp/", "appdata/local/temp", "nk_sandbox_")):
        return ""
    import os
    return "" if ("/" in sc_norm and not (sc_norm.startswith("scripts/") or "/scripts/" in sc_norm)) else os.path.basename(sc_norm)


def _strip_invoked_python_script_path(cmd_text: str) -> str:
    """Esclude il path dello script Python invocato sotto scripts/ prima del controllo dir protette."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments

    if not (segs := _split_shell_segments(cmd_text)):
        return cmd_text
    cleaned_segs: List[str] = []
    for seg in segs:
        hit = _find_seg_python_script(seg)
        if hit is not None:
            tokens, s_idx, sc_norm = hit
            if sc_norm.endswith(".py") and ".." not in sc_norm and "scratch/" not in sc_norm and (sc_norm.startswith("scripts/") or "/scripts/" in sc_norm):
                raw_toks = [raw for raw, _, _ in tokens]
                raw_toks[s_idx] = "__invoked_py_script__"
                cleaned_segs.append(" ".join(raw_toks))
                continue
        cleaned_segs.append(seg)
    return " ; ".join(cleaned_segs)


def _strip_verified_inline_py_c(seg: str) -> str:
    """Sostituisce i token payload python -c gia verificati via AST prima della scansione dir protette."""
    from _internal.nk_hook_gate import extract_python_inline_c_payloads
    from _internal.nk_hook_gate.shell_parser import _tokenize_shell_tokens

    tokens = _tokenize_shell_tokens(seg)
    if not tokens:
        return seg
    payloads, skip_c_indices = extract_python_inline_c_payloads(tokens)
    if not payloads or not skip_c_indices:
        return seg
    return " ".join("__verified_py_c__" if idx in skip_c_indices else raw for idx, (raw, _, _) in enumerate(tokens))


def _extract_git_c_dir(words: List[str], start_idx: int) -> str:
    """Estrae l'argomento -C <dir> da una lista di token git."""
    i = start_idx + 1
    while i < len(words):
        w = words[i]
        if w == "-C" and i + 1 < len(words):
            return words[i + 1]
        if w.startswith("-C") and len(w) > 2:
            return w[2:]
        i += 1
    return ""


def _is_safe_temp_git_segment(seg: str, project_root: Path) -> bool:
    """True per comandi git isolati su cloni in %TEMP% che non toccano directory protette Hub/Online/EX-06."""
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _tokenize_shell_tokens

    if _DESTRUCTIVE_GIT_RE.search(seg) or ">" in seg or _cmd_mentions_nk_proget_online(seg) or _cmd_mentions_protected_local_appdata(seg):
        return False
    if not (toks := _tokenize_shell_tokens(seg)):
        return False
    words = [u for _, u, _ in toks]
    idx = 1 if len(words) > 1 and words[0] == "&" else 0
    if idx >= len(words) or _norm_cmd_verb(words[idx]) != "git" or not (git_c_dir := _extract_git_c_dir(words, idx)):
        return False
    if not _is_temp_root_path(_resolve_target_path(expand_temp_env_vars(git_c_dir), project_root)):
        return False
    return not _PROTECTED_DIR_CMD_RE.search(_sanitize_staged_tokens_in_cmd(seg.replace("\\", "/").lower()))


def _is_unsafe_cabina_git_flag(w: str) -> bool:
    head = w.split("=", 1)[0].lower()
    if w.startswith("-") and not w.startswith("--") and "O" in w[1:]:
        return True
    return head.startswith("--") and len(head) >= 3 and any(flag.startswith(head) for flag in _CABINA_GIT_UNSAFE_RO_LONG_FLAGS)


def _has_env_split_string(words: List[str], stop_idx: int) -> bool:
    for w in words[:stop_idx]:
        low = w.lower()
        head = low.split("=", 1)[0]
        if _short_env_split_pos(low) != -1 or (head.startswith("--s") and "--split-string".startswith(head)):
            return True
    return False


def _is_unsafe_cabina_git_global(tok: str) -> bool:
    tl = tok.lower()
    return tok.startswith("-C") or tl in ("--git-dir", "--work-tree") or tl.startswith(("--git-dir=", "--work-tree="))


def _is_cabina_ro_git_seg(words: List[str], first_idx: int) -> bool:
    from _internal.nk_hook_gate.turbo_policy_guard import _find_git_subcmd

    rest = words[first_idx + 1 :]
    sub, sub_rest = _find_git_subcmd(rest)
    global_toks = rest[: len(rest) - len(sub_rest) - (1 if sub else 0)]
    if sub not in _CABINA_RO_GIT_SUBS or any(_is_unsafe_cabina_git_global(w) for w in global_toks) or any(_is_unsafe_cabina_git_flag(w) for w in sub_rest):
        return False
    if sub == "branch":
        return all(w.startswith("-") and w.split("=", 1)[0] in _CABINA_GIT_RO_BRANCH_FLAGS for w in sub_rest)
    return True


def _has_short_env_chdir(low: str) -> bool:
    if low.startswith("--") or not low.startswith("-"):
        return False
    for ch in low[1:]:
        if ch == "c":
            return True
        if ch in ("u", "a", "s"):
            return False
    return False


def _has_cabina_unsafe_env_prefix(words: List[str], stop_idx: int) -> bool:
    for w in words[:stop_idx]:
        w_clean = w.lstrip("&({$@")
        low = w_clean.lower()
        head = low.split("=", 1)[0]
        if (w_clean.upper().startswith("GIT_") and "=" in w_clean) or _has_short_env_chdir(low) or (head.startswith("--c") and "--chdir".startswith(head)):
            return True
    return False


def _is_ps_itemtype_flag(head: str) -> bool:
    if not head.startswith(("-", "/")):
        return False
    name = head[1:]
    return (len(name) >= 1 and "itemtype".startswith(name)) or (len(name) >= 2 and "type".startswith(name))


def _itemtype_val_at(args: List[str], i: int) -> Optional[str]:
    w = args[i]
    if ":" in w or "=" in w:
        sep = ":" if ":" in w else "="
        head, val = w.split(sep, 1)
        return val if _is_ps_itemtype_flag(head.lower()) else None
    if _is_ps_itemtype_flag(w.lower()):
        return args[i + 1] if i + 1 < len(args) else ""
    return None


def _is_cabina_new_item_link(v0: str, words: List[str], first_idx: int) -> bool:
    if v0 not in ("new-item", "ni"):
        return False
    args = words[first_idx + 1 :]
    for i in range(len(args)):
        it_val = _itemtype_val_at(args, i)
        if it_val is not None and it_val.strip(" \t\"'(){}$@").lower() not in _CABINA_SAFE_NEW_ITEM_TYPES:
            return True
    return False


def _has_cabina_ps_wd_flag(v0: str, words: List[str], first_idx: int) -> bool:
    if v0 not in ("powershell", "pwsh"):
        return False
    for w in words[first_idx + 1 :]:
        head = w.split(":", 1)[0].split("=", 1)[0].lower()
        if head in ("-c", "-co", "-com", "-comm", "-comma", "-comman", "-command", "/c", "/command"):
            break
        if len(head) >= 3 and head[0] in ("-", "/") and (head[1:] == "wd" or "workingdirectory".startswith(head[1:])):
            return True
    return False


def _is_cabina_dir_change(v0: str, toks: List[Tuple[str, str, bool]], words: List[str], first_idx: int) -> bool:
    if v0 in _CD_SHELL_VERBS or _has_cabina_ps_wd_flag(v0, words, first_idx):
        return True
    from _internal.nk_hook_gate.shell_parser import _norm_exec_verb

    return bool(extract_cd_target(toks, _norm_exec_verb, _CD_SHELL_VERBS, _CD_SKIP_FLAGS, _CD_INLINE_PREFIXES))


def _matches_cabina_git_env(seg: str) -> bool:
    if _CABINA_GIT_ENV_RE.search(seg):
        return True
    return ">" in seg and any(_CABINA_GIT_ENV_RE.search(_strip_ps_redirections(seg, aggressive_hash=agg)) for agg in ((False, True) if "#" in seg else (False,)))


def _deny_cabina_unsafe_cmd_seg(seg: str, project_root: Path) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_parser import _advance_shell_wrapper_idx, _norm_exec_verb, _tokenize_shell_tokens

    if not _is_cabina_workspace_root(project_root):
        return None
    if not (toks := _tokenize_shell_tokens(seg)):
        return None
    words = [u for _, u, _ in toks]
    first_idx = _advance_shell_wrapper_idx(words, 0)
    if _has_env_split_string(words, first_idx) or _has_cabina_unsafe_env_prefix(words, first_idx) or _matches_cabina_git_env(seg):
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "env -S/-C or GIT_* override is blocked in Cabina Control Plane workspace."}
    v0 = _norm_exec_verb(words[first_idx]) if first_idx < len(words) else ""
    if _is_cabina_dir_change(v0, toks, words, first_idx):
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "Directory change command is blocked in Cabina Control Plane workspace."}
    if v0 in _CABINA_BLOCKED_ARCHIVE_VERBS or v0 in _CABINA_BLOCKED_EXT_VERBS or _is_cabina_new_item_link(v0, words, first_idx):
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": f"Command '{v0}' is blocked in Cabina Control Plane workspace."}
    if v0 == "git" and not _is_cabina_ro_git_seg(words, first_idx):
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "Mutating git command is blocked in Cabina Control Plane workspace."}
    return None


def _deny_unstaged_script(project_root: Path) -> Dict[str, Any]:
    if _is_cabina_workspace_root(project_root):
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "Unsafe interpreter or unstaged script execution is blocked in Cabina Control Plane workspace."}
    return {"decision": "deny", "reason": "Execution of unstaged Temp/scratch script targeting protected paths outside .staging/ is blocked."}


def _is_non_temp_pytest_token(tok: str, prev_tok: Optional[str], markers: Tuple[str, ...]) -> Optional[bool]:
    """Valuta un singolo token pytest: False=fuori temp, True=temp confermato, None=neutro."""
    if tok.startswith("--rootdir="):
        return any(m in tok.split("=", 1)[1].strip("\"'") for m in markers)
    if tok.startswith("-") or tok in ("pytest", "pytest.exe", "python", "python.exe", "python3", "py"):
        return None
    if prev_tok in ("-m", "-p", "-o", "-k", "--basetemp", "--cov", "--cov-report") or tok.startswith("basetemp="):
        return None
    return any(m in tok for m in markers) if ("tests" in tok or tok.endswith(".py") or ".py::" in tok or "/" in tok) else None


def _segment_targets_temp_isolated(seg_low: str, temp_sys: str) -> bool:
    """Verifica che tutti i target di pytest nel segmento siano confinati in TEMP/sandbox."""
    tokens = [tok.strip("\"'()[]{}") for tok in re.findall(r'"[^"]*"|\'[^\']*\'|\S+', seg_low) if tok.strip("\"'()[]{}")]
    markers = _PYTEST_TEMP_SAFE_MARKERS + ((temp_sys,) if len(temp_sys) > 3 else ())
    has_temp_target = False
    for idx, tok in enumerate(tokens):
        verdict = _is_non_temp_pytest_token(tok, tokens[idx - 1] if idx > 0 else None, markers)
        if verdict is False:
            return False
        if verdict is True:
            has_temp_target = True
    return has_temp_target


def _is_seg_isolated_pytest_violation(cmd_str: str, seg: str, proj_is_temp: bool, proj_markers: set[str], temp_sys: str) -> bool:
    """Valuta un singolo segmento shell contro [RULE-WIN32-ISOLATED-PYTEST] (solo cloud mount)."""
    from _internal.nk_hook_gate.shell_write_detector import _mask_balanced_prompt_payloads, _strip_readonly_search_patterns

    seg_clean = _strip_readonly_search_patterns(_mask_balanced_prompt_payloads(cmd_str, seg))
    seg_low = seg_clean.replace("\\", "/").lower()
    is_pr_cmd = "platform_runner.py" in seg_low and "--pytest-isolated" not in seg_low and bool(_PLATFORM_CMD_PYTEST_RE.search(seg_low))
    if not (_PYTEST_DIRECT_CMD_RE.search(seg_low) or is_pr_cmd):
        return False
    invoked_runner = _invoked_safe_runner_basename(seg_clean)
    if (invoked_runner == "platform_runner.py" and "--pytest-isolated" in seg_low.split()) or invoked_runner in _PYTEST_ISOLATED_SAFE_RUNNERS:
        return False
    _ = proj_is_temp, proj_markers, temp_sys
    return any(m in seg_low for m in _PYTEST_CLOUD_DRIVE_MARKERS)


def _classify_isolated_pytest_violation(cmd_str: str, cmd_deobf: str, project_root: Path) -> Optional[Dict[str, Any]]:
    """Blocca pytest diretto su Drive FS o Hub fuori %TEMP% ([RULE-WIN32-ISOLATED-PYTEST])."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments, _unwrap_shell_subcommands

    proj_canon, eff_root = _canonical_path(project_root), _resolve_effective_hub_root(project_root)
    proj_is_temp = _is_temp_root_path(proj_canon) and _is_temp_root_path(eff_root)
    proj_markers = {proj_canon.as_posix().lower(), eff_root.as_posix().lower(), str(project_root).replace("\\", "/").lower()} - {"", "/"}
    temp_sys = _canonical_path(tempfile.gettempdir()).as_posix().lower()
    for cand in [cmd_str, cmd_deobf, *_unwrap_shell_subcommands(cmd_str)]:
        for seg in _split_shell_segments(cand) or [cand]:
            if _is_seg_isolated_pytest_violation(cmd_str, seg, proj_is_temp, proj_markers, temp_sys):
                return {"decision": "deny", "reason": "[RULE-WIN32-ISOLATED-PYTEST] Direct pytest execution on Drive FS / Hub outside %TEMP% is blocked; use python -B -u scripts/platform_runner.py --pytest-isolated --targets ..."}
    return None


def _cd_enters_online(seg: str, cd_arg: str, cwd: Path) -> Tuple[Path, bool]:
    new_cwd = _resolve_target_path(cd_arg, cwd)
    return new_cwd, (_is_nk_proget_online_target(new_cwd) or _cmd_mentions_nk_proget_online(seg))


def _segments_cd_into_online(cand: str, project_root: Path) -> bool:
    """Traccia cd/cd/d/Set-Location nei segmenti per rilevare ingressi relativi in NK Proget/Online/."""
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _split_shell_segments, _tokenize_shell_tokens

    cwd = project_root
    for seg in _split_shell_segments(cand) or [cand]:
        if (toks := _tokenize_shell_tokens(seg)) is None:
            if "online" in seg.lower():
                return True
            continue
        if toks and (cd_arg := extract_cd_target(toks, _norm_cmd_verb, _CD_SHELL_VERBS, _CD_SKIP_FLAGS, _CD_INLINE_PREFIXES)):
            cwd, entered = _cd_enters_online(seg, cd_arg, cwd)
            if entered:
                return True
    return False


def _has_online_mut_trigger(cand_clean: str, has_mut: bool) -> bool:
    """Verifica trigger di scrittura su Online per segmento gia ripulito (allowlist RO per git)."""
    if has_mut or _ONLINE_MUTATING_SCRIPT_RE.search(cand_clean) or _ONLINE_ORACLE_WRITE_RE.search(cand_clean):
        return True
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_git_seg, _split_verb_rest
    verb, rest = _split_verb_rest(cand_clean)
    return verb == "git" and not _is_safe_ro_git_seg(rest)


def _seg_mutates_online(cmd_str: str, seg: str, cd_online: bool) -> bool:
    from _internal.nk_hook_gate.shell_parser import _extract_archive_targets, _extract_output_flag_targets, _extract_redirection_targets, _norm_cmd_verb, _split_shell_segments, _tokenize_shell_tokens
    from _internal.nk_hook_gate.shell_write_detector import _has_non_redirection_write_indicator, _mask_balanced_prompt_payloads, _strip_readonly_search_patterns

    seg_rt = _extract_redirection_targets(seg) + _extract_output_flag_targets(seg) + _extract_archive_targets(seg)
    has_non_null_redir = any(_strip_wrapping_quotes(rt).replace("\\", "/").lower() not in ("nul", "/dev/null", "$null") for rt in seg_rt)
    seg_mut = _has_non_redirection_write_indicator(seg) or has_non_null_redir or has_stdin_shell_exec(seg, _split_shell_segments, _tokenize_shell_tokens, _norm_cmd_verb)
    seg_clean = _strip_readonly_search_patterns(_mask_balanced_prompt_payloads(cmd_str, seg))
    return (_cmd_mentions_nk_proget_online(seg_clean) or cd_online) and _has_online_mut_trigger(seg_clean, seg_mut)


def _check_cmd_online_mutation(cmd_str: str, cmd_deobf: str, project_root: Path) -> Optional[Dict[str, Any]]:
    """Blocca mutazioni shell per-segmento verso Online/ (senza falsi positivi cross-segmento)."""
    from _internal.nk_hook_gate.shell_parser import _extract_archive_targets, _extract_output_flag_targets, _extract_redirection_targets, _split_shell_segments, _unwrap_shell_subcommands

    cands = (cmd_str, cmd_deobf, *_unwrap_shell_subcommands(cmd_str))
    for rt in (rt for cand in cands for rt in (_extract_redirection_targets(cand) + _extract_output_flag_targets(cand) + _extract_archive_targets(cand))):
        if _cmd_mentions_nk_proget_online(rt) or _is_nk_proget_online_target(_resolve_target_path(rt, project_root)):
            return _deny_online_readonly()
    for cand in cands:
        cd_online = _segments_cd_into_online(cand, project_root)
        if any(_seg_mutates_online(cmd_str, seg, cd_online) for seg in (_split_shell_segments(cand) or [cand])):
            return _deny_online_readonly()
    return None


def _classify_nk_tracking_gov_target(cand_parts_low: List[str], cand_name_low: str) -> Optional[Dict[str, Any]]:
    if "nk_tracking" not in cand_parts_low:
        return None
    if "tensor_sessions" in cand_parts_low or cand_name_low == "active.json":
        return {"decision": "deny", "reason": "Direct write to nk_tracking/tensor_sessions/ or ACTIVE.json outside .staging/ is forbidden."}
    return {"decision": "deny", "reason": "Direct write to nk_tracking/commit_train/ outside .staging/ is forbidden."} if "commit_train" in cand_parts_low else None


def _classify_gov_target_artifact(cand: Path, cand_parts_low: List[str], cand_name_low: str) -> Optional[Dict[str, Any]]:
    """Blocca scritture dirette fuori .staging/ verso lock, EX-06, tensor_sessions, commit_train, baseline e checkpoint."""
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if cand_name_low in _LOCK_NAMES:
        return {"decision": "deny", "reason": f"Direct write to {cand.name} outside .staging/ is forbidden ([RULE-ORACLE-LOCK])."}
    if tracking_res := _classify_nk_tracking_gov_target(cand_parts_low, cand_name_low):
        return tracking_res
    if cand_name_low == "quality_baseline.json":
        return {"decision": "deny", "reason": "Direct write to quality_baseline.json outside .staging/ is forbidden."}
    if cand_name_low.startswith("checkpoint_") and cand_name_low.endswith(".json"):
        return {"decision": "deny", "reason": "Direct write or creation of checkpoint_*.json outside .staging/ is forbidden (D-02)."}
    return None


def _classify_oracle_lock_seg(seg_low: str, seg_has_write_ind: bool) -> Optional[Dict[str, Any]]:
    """Valuta un singolo segmento shell per nk_transcript_tools.py oracle-lock."""
    if "nk_transcript_tools.py" not in seg_low or "oracle-lock" not in seg_low:
        return None
    if m_freeze := _ORACLE_LOCK_FREEZE_RE.search(seg_low):
        if "seal-local" in m_freeze.group(0):
            return {"decision": "deny", "reason": "Re-sealing EX-06 governance lock via CLI is forbidden; operator-only outside agent session ([RULE-ORACLE-LOCK])."}
        if "holdout" in seg_low or "tests_holdout_lock" in seg_low:
            return {"decision": "deny", "reason": "Mutating holdout oracle lock via CLI is forbidden ([RULE-ORACLE-LOCK])."}
        return {"decision": "deny", "reason": "Re-freezing oracle_lock.json via CLI is forbidden; refreeze happens only inside 2PC L1 ([RULE-ORACLE-LOCK])."}
    return ({} if not seg_has_write_ind else None) if _ORACLE_LOCK_VERIFY_RE.search(seg_low) else None


def _pick_oracle_lock_verdict(results: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for dec in ("deny", "ask"):
        if (hit := next((r for r in results if r.get("decision") == dec), None)) is not None:
            return hit
    return {} if any(r == {} for r in results) else None


def _classify_oracle_lock_cli_cmd(cmd_low: str, has_write_ind: bool) -> Optional[Dict[str, Any]]:
    """Gestisce il gate CLI nk_transcript_tools.py oracle-lock (verify/freeze/create) per segmento."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments

    return _pick_oracle_lock_verdict([res for seg in (_split_shell_segments(cmd_low) or [cmd_low]) if (res := _classify_oracle_lock_seg(seg, has_write_ind)) is not None])


def _classify_shell_gov_artifact_write(sanitized_cmd: str) -> Optional[Dict[str, Any]]:
    """Blocca scritture shell dirette su lock, EX-06, tensor_sessions, commit_train, quality_baseline e PATCH_NOTES."""
    if _cmd_mentions_protected_local_appdata(sanitized_cmd):
        return _deny_local_appdata_nk()
    if any(lf in sanitized_cmd for lf in _LOCK_NAMES):
        return {"decision": "deny", "reason": "Direct write to oracle_lock.json outside .staging/ is forbidden ([RULE-ORACLE-LOCK])."}
    if "tensor_sessions" in sanitized_cmd or ("nk_tracking" in sanitized_cmd and "active.json" in sanitized_cmd):
        return {"decision": "deny", "reason": "Direct write to nk_tracking/tensor_sessions/ or ACTIVE.json outside .staging/ is forbidden."}
    if "commit_train" in sanitized_cmd:
        return {"decision": "deny", "reason": "Direct write to nk_tracking/commit_train/ outside .staging/ is forbidden."}
    if "quality_baseline.json" in sanitized_cmd:
        return {"decision": "deny", "reason": "Direct shell write to quality_baseline.json outside .staging/ is forbidden."}
    if "patch_notes.md" in sanitized_cmd:
        return {"decision": "deny", "reason": "Destructive shell write to PATCH_NOTES.md is forbidden; use prepend-only edit_file."}
    return None


def _inspect_seg_python_c(seg: str, project_root: Path, conv_id: str, split_tok_fn: Any, extract_py_fn: Any, inspect_src_fn: Any, *, is_leaf: bool = False) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Tokenizza un segmento e valida eventuali payload inline python -c."""
    if (tokens := split_tok_fn(seg)) is None:
        return {"decision": "deny", "reason_code": "MALFORMED_SHELL_QUOTES", "reason": "Malformed/unbalanced shell quotes are blocked fail-closed."}, False
    if not tokens or not (payloads := extract_py_fn(tokens)[0]):
        return None, False
    for code_str in payloads:
        if "\n" in code_str or "\r" in code_str:
            return {"decision": "deny", "reason": "Multi-line python -c one-liner is forbidden ([RULE-01]); write a script in scratch/ or %TEMP%\\nk_diagnostics\\."}, True
        if (denial := inspect_src_fn(code_str, project_root, conv_id=conv_id, is_leaf=is_leaf)) is not None:
            return denial, True
    return None, True


def _check_inline_python_ast_blocks(cmd_str: str, cmd_deobf: str, project_root: Path, conv_id: str = "", extra_views: Tuple[str, ...] = (), *, is_leaf: bool = False) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Verifica con ast.parse gli inline python -c; restituisce (denial, saw_python_c)."""
    from _internal.nk_hook_gate.ast_inline_guard import extract_python_inline_c_payloads, inspect_python_source_mutations
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments, _tokenize_shell_tokens, _unwrap_shell_subcommands

    saw_python_c = False
    for raw_sub in dict.fromkeys((cmd_str, cmd_deobf, *extra_views, *_unwrap_shell_subcommands(cmd_str))):
        for seg in (_split_shell_segments(raw_sub) or [raw_sub]):
            den, saw_seg = _inspect_seg_python_c(seg, project_root, conv_id, _tokenize_shell_tokens, extract_python_inline_c_payloads, inspect_python_source_mutations, is_leaf=is_leaf)
            saw_python_c = saw_python_c or saw_seg
            if den is not None:
                return den, saw_python_c
    return None, saw_python_c


def _check_ctx_structural_denial(ctx: CommandContext) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _split_shell_segments, _tokenize_shell_tokens

    if ctx.unwrap_depth_exceeded:
        return {"decision": "deny", "reason_code": "SHELL_UNWRAP_DEPTH_EXCEEDED", "reason": "Nested shell unwrap depth limit (>4) exceeded fail-closed."}
    if ctx.any_unbalanced_quotes:
        return check_unbalanced_quotes_fail_closed(ctx.deobf) or {"decision": "deny", "reason_code": "MALFORMED_SHELL_QUOTES", "reason": "Malformed/unbalanced shell quotes are blocked fail-closed."}
    if any(has_stdin_shell_exec(c, _split_shell_segments, _tokenize_shell_tokens, _norm_cmd_verb) for c in ctx.all_views):
        return {"decision": "deny", "reason": "Piped or stdin shell execution (| powershell / | pwsh / | cmd / -Command -) is forbidden in run_command."}
    return None


def _coerce_cmd_ctx_and_root(ctx_or_cmd: Any, arg2: Any, project_root: Optional[Path]) -> Tuple[CommandContext, Path]:
    if isinstance(ctx_or_cmd, CommandContext):
        return ctx_or_cmd, (project_root if project_root is not None else arg2)
    return build_command_context(str(ctx_or_cmd or "")), (project_root if project_root is not None else _WORKSPACE_ROOT)


def _check_turbo_all_views(ctx: CommandContext, eff_root: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    soft_denial: Optional[Dict[str, Any]] = None
    for view in ctx.all_views or (ctx.deobf,):
        den = check_shell_confidentiality_and_turbo(view, eff_root, conv_id=conv_id or None)
        if den is None:
            continue
        if den.get("hard_deny"):
            return den
        soft_denial = soft_denial or den
    return soft_denial


def _run_turbo_or_post_pytest(ctx: CommandContext, eff_root: Path, conv_id: str, *, is_leaf: bool = False) -> Tuple[Optional[Dict[str, Any]], bool]:
    turbo_denial = _check_turbo_all_views(ctx, eff_root, conv_id)
    if turbo_denial is not None and turbo_denial.get("hard_deny"):
        return turbo_denial, False
    inline_py_denial, saw_python_c = _check_inline_python_ast_blocks(ctx.raw, ctx.deobf, eff_root, conv_id=conv_id, extra_views=ctx.all_views, is_leaf=is_leaf)
    if inline_py_denial is not None:
        return inline_py_denial, saw_python_c
    if (iso_denial := _classify_isolated_pytest_violation(ctx.raw, ctx.deobf, eff_root)) is not None:
        return iso_denial, saw_python_c
    return turbo_denial, saw_python_c


def _check_cmd_early_blocks(ctx_or_cmd: Any, arg2: Any, project_root: Optional[Path] = None, conv_id: str = "", *, is_leaf: bool = False) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Esegue Online lock, unwrap depth, quote multi-view fail-closed, stdin shell, Turbo/hard-deny, AST inline e pytest isolato."""
    ctx, eff_root = _coerce_cmd_ctx_and_root(ctx_or_cmd, arg2, project_root)
    if (online_denial := _check_cmd_online_mutation(ctx.raw, ctx.deobf, eff_root)) is not None:
        return online_denial, False
    if (struct_denial := _check_ctx_structural_denial(ctx)) is not None:
        return struct_denial, False
    return _run_turbo_or_post_pytest(ctx, eff_root, conv_id, is_leaf=is_leaf)


def _check_online_or_local_appdata_cand(cand: Path) -> Optional[Dict[str, Any]]:
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Direct write to nk_hooks state directory is forbidden."} if is_nk_hooks_write_target(cand) else None


def _check_non_staged_file_target(cand: Path, cand_parts_low: list[str], cand_name_low: str, project_root: Path, strict_external: bool, conv_id: str) -> Optional[Dict[str, Any]]:
    if gov_res := _classify_gov_target_artifact(cand, cand_parts_low, cand_name_low):
        return gov_res
    if ext_den := is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external):
        return ext_den
    if cand_name_low == "patch_notes.md" or _is_whitelisted_outside_staging(cand, project_root):
        return {}
    if any(p in ("scripts", ".agents", "nk_genome", "schemas", "tests", "oracle_holdout", "benchmark_suite") for p in cand_parts_low):
        return {"decision": "deny", "reason": "Direct write to protected governance/code directories outside .staging/ is blocked; stage in .staging/ and promote via win32_2pc_engine.py."}
    return None


def _classify_resolved_file_target(cand: Path, project_root: Path, *, strict_external: bool = False, conv_id: str = "", raw_target: str = "", is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    """Classifica un percorso risolto rispetto a Online lock, EX-06, nk_hooks, Cabina RO, leaf, .wal, staging, lock e dir protette."""
    if (early := _check_online_or_local_appdata_cand(cand)) is not None:
        return early
    if is_leaf and (leaf_den := _deny_leaf_cabina_write(cand, project_root, is_leaf=True)) is not None:
        return leaf_den
    if (cab_den := _deny_cabina_control_plane_ro(cand, project_root, raw_target=raw_target)) is not None:
        return cab_den
    cand_parts_low, cand_name_low = [p.lower().rstrip(". ") for p in cand.parts], cand.name.lower().split(":", 1)[0].rstrip(". ")
    if ".wal" in cand_parts_low:
        return {"decision": "deny", "reason": "Direct write to .wal/ transaction logs is forbidden."}
    from _internal.nk_hook_gate.path_safety import _is_d4_secret_target

    if _is_d4_secret_target(cand):
        return {"decision": "deny", "reason_code": "D4_SECRET_WRITE_DENIED", "reason": "Direct write to secret/key/env artifact is forbidden (D-04)."}
    if _is_valid_staging_path(cand, project_root):
        if any(cand_parts_low[i] == ".staging" and cand_parts_low[i + 1] == "lanes" for i in range(len(cand_parts_low) - 1)):
            from _internal.nk_hook_gate.write_gate import _check_direct_lane_write_access

            if lane_den := _check_direct_lane_write_access(cand, conv_id):
                return lane_den
        return {}
    return _check_non_staged_file_target(cand, cand_parts_low, cand_name_low, project_root, strict_external, conv_id)


def _classify_cmd_lock_and_gov_write(cmd_low: str, sanitized_cmd: str, has_write_ind: bool, saw_python_c: bool = False) -> Optional[Dict[str, Any]]:
    """Valuta comandi shell relativi a oracle-lock CLI e scritture su artifact di governance."""
    _ = saw_python_c
    if (cli_res := _classify_oracle_lock_cli_cmd(cmd_low, has_write_ind)) is not None:
        return cli_res
    return _classify_shell_gov_artifact_write(sanitized_cmd) if has_write_ind else None


def _eval_single_cmd_seg(seg: str, project_root: Path, saw_python_c: bool, *, strict_external: bool = False, conv_id: str = "", temp_scripts_checked: bool = False, is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    """Valuta un singolo segmento shell escludendo cmdlet di ricerca RO puri privi di sink reali."""
    from _internal.nk_hook_gate.shell_write_detector import _has_cmd_write_indicator, _is_authorized_script_invocation, _is_pure_ro_search_segment
    from _internal.nk_hook_gate.write_gate import _classify_non_redirection_write_targets

    if (cab_cmd_den := _deny_cabina_unsafe_cmd_seg(seg, project_root)) is not None:
        return cab_cmd_den
    if _is_pure_ro_search_segment(seg) or _is_safe_temp_git_segment(seg, project_root):
        return None
    seg_low = seg.replace("\\", "/").lower()
    seg_has_write = _has_cmd_write_indicator(seg, project_root, conv_id=conv_id, check_temp_scripts=not temp_scripts_checked)
    if (cmd_gov_res := _classify_cmd_lock_and_gov_write(seg_low, _sanitize_staged_tokens_in_cmd(seg_low), seg_has_write, saw_python_c)) is not None:
        return None if cmd_gov_res == {} else cmd_gov_res
    if seg_has_write and not _is_authorized_script_invocation(seg, project_root):
        no_c_san = _sanitize_staged_tokens_in_cmd(_strip_verified_inline_py_c(seg).replace("\\", "/").lower())
        if _PROTECTED_DIR_CMD_RE.search(_strip_invoked_python_script_path(no_c_san)):
            return {"decision": "deny", "reason": "Direct shell write to scripts/, .agents/, or nk_genome/ outside .staging/ is blocked; stage in .staging/ and promote via win32_2pc_engine.py."}
        if (b1_viol := _classify_non_redirection_write_targets(seg, project_root, strict_external=strict_external, conv_id=conv_id)) is not None:
            return b1_viol
    return None


def _classify_cmd_segments(ctx: CommandContext, project_root: Path, saw_python_c: bool, *, strict_external: bool = False, conv_id: str = "", temp_scripts_checked: bool = False, is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    """Valuta indicatori di scrittura, governance e directory protette per singolo segmento shell."""
    pending_ask: Optional[Dict[str, Any]] = None
    for seg in ctx.all_segments or (ctx.deobf,):
        if (res := _eval_single_cmd_seg(seg, project_root, saw_python_c, strict_external=strict_external, conv_id=conv_id, temp_scripts_checked=temp_scripts_checked, is_leaf=is_leaf)) is None:
            continue
        if res.get("decision") == "ask":
            pending_ask = pending_ask or res
            continue
        return res
    return pending_ask


def _maybe_promote_target_to_cmd(target: str, cmd: str) -> Tuple[str, str]:
    target_str = str(target or "").strip()
    if not cmd and target_str:
        from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks

        target_deobf = _deobfuscate_ps_backticks(target_str)
        if "-encodedcommand" in target_deobf.lower() or _ENCODED_CMD_RE.search(target_deobf) or _PS_COMMAND_WRAPPER_RE.search(target_deobf) or (not _FS_PATH_PREFIX_RE.match(_strip_wrapping_quotes(target_str)) and _SHELL_CMD_START_RE.match(target_deobf)):
            return "", target
    return target, cmd


def _check_single_ctx_redir(rt: str, project_root: Path, strict_external: bool, conv_id: str, *, is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    if rt != "__empty_redirect__" and rt.strip().lower() not in ("nul", "/dev/null", "$null"):
        cand_rt = _resolve_target_path(expand_temp_env_vars(rt), project_root)
        if is_leaf and (leaf_den := _deny_leaf_cabina_write(cand_rt, project_root, is_leaf=True)) is not None:
            return leaf_den
        if is_nk_hooks_write_target(cand_rt):
            return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Shell redirection to nk_hooks state directory is forbidden."}
        if strict_external and not _is_cabina_workspace_root(project_root) and (ext_den := is_out_of_workspace_write_denied(cand_rt, project_root, conv_id, strict_external)):
            return ext_den
    return None if _is_safe_redirection_target(rt, project_root) else _classify_redirection_target_violation(rt, project_root, strict_external=strict_external, conv_id=conv_id)


def _check_ctx_redirection_targets(ctx: CommandContext, project_root: Path, *, strict_external: bool = False, conv_id: str = "", is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_parser import _extract_archive_targets, _extract_output_flag_targets, _extract_redirection_targets

    for rt in _extract_redirection_targets(ctx.raw) + _extract_output_flag_targets(ctx.raw) + _extract_archive_targets(ctx.raw):
        if (viol := _check_single_ctx_redir(rt, project_root, strict_external, conv_id, is_leaf=is_leaf)) is not None:
            return viol
    return None


def _seg_cleaned_for_env_scan(raw_cmd: str, seg: str, aggressive_hash: bool = False) -> str:
    from _internal.nk_hook_gate.shell_write_detector import _mask_balanced_prompt_payloads, _strip_readonly_search_patterns

    return _strip_ps_redirections(_strip_readonly_search_patterns(_mask_balanced_prompt_payloads(raw_cmd, seg)), aggressive_hash=aggressive_hash)


def _pipe_has_env_tamper(raw_cmd: str, stages: List[str], var_re: re.Pattern[str], aggressive_hash: bool = False) -> bool:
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


def _check_stripped_gov_override(ctx: CommandContext, project_root: Path, check_fn: Any) -> Optional[Dict[str, Any]]:
    for v in (ctx.all_views or (ctx.deobf,)):
        if v not in (ctx.raw, ctx.deobf) and (den := check_fn(v, v, project_root)) is not None:
            return den
        if ">" not in v:
            continue
        for agg in ((False, True) if "#" in v else (False,)):
            if (vs := _strip_ps_redirections(v, aggressive_hash=agg)) != v and (den := check_fn(vs, vs, project_root)) is not None:
                return den
    return None


def _check_gov_and_env_override_denial(ctx: CommandContext, project_root: Path) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_write_detector import _check_governance_override_denial

    if (gov_denial := _check_governance_override_denial(ctx.raw, ctx.deobf, project_root)) is not None:
        return gov_denial
    if (gov_s := _check_stripped_gov_override(ctx, project_root, _check_governance_override_denial)) is not None:
        return gov_s
    if _has_cross_seg_ps_env_tamper(ctx, _GOV_ENV_VAR_RE):
        return {"decision": "deny", "reason_code": "UNAUTHORIZED_GOVERNANCE_OVERRIDE", "reason": "Inline governance environment tampering is forbidden ([RULE-00])."}
    if _has_cross_seg_ps_env_tamper(ctx, _LS_ADDR_VAR_RE):
        return {"decision": "deny", "reason_code": "LS_ADDRESS_TAMPER_DENIED", "reason": "Hard-deny blocks tampering with ANTIGRAVITY_LS_ADDRESS.", "hard_deny": True}
    from _internal.nk_hook_gate.ro_security_rules import has_dangerous_exec_env_override
    if any(has_dangerous_exec_env_override(v) for v in (ctx.all_views or (ctx.deobf,))):
        return {"decision": "deny", "reason_code": "TURBO_GIT_DENIED", "reason": "Hard-deny blocks dangerous Git/ripgrep execution environment overrides.", "hard_deny": True}
    if _is_cabina_workspace_root(project_root) and (
        _has_cross_seg_ps_env_tamper(ctx, _CABINA_GIT_VAR_RE)
        or any(_matches_cabina_git_env(v) for v in (ctx.all_views or (ctx.deobf,)))
    ):
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "Cabina Control Plane workspace forbids mutating Git environment variables."}
    return None


def _any_unquoted_ps_backtick_obf(views: Tuple[str, ...], check_fn: Any) -> bool:
    return any(check_fn(v) for v in views)


def _classify_protected_target(target: str, cmd: str = "", project_root: Path = _WORKSPACE_ROOT, strict_external: bool = False, conv_id: str = "", *, is_leaf: bool = False) -> Dict[str, Any]:
    """Classifica i target protetti, CommandContext multi-view, flag override, leaf e comandi shell."""
    target, cmd = _maybe_promote_target_to_cmd(target, cmd)
    cmd_str, ctx, saw_python_c = str(cmd or ""), None, False
    if cmd_str:
        from _internal.nk_hook_gate.shell_parser import _has_unquoted_ps_backtick_obfuscation
        from _internal.nk_hook_gate.shell_write_detector import _has_unstaged_temp_script_targeting_protected

        ctx = build_command_context(cmd_str)
        if (gov_denial := _check_gov_and_env_override_denial(ctx, project_root)) is not None:
            return gov_denial
        if _any_unquoted_ps_backtick_obf(ctx.all_views, _has_unquoted_ps_backtick_obfuscation):
            return {"decision": "deny", "reason": "Obfuscated PowerShell backtick command execution is forbidden in run_command.", "hard_deny": True}
        for candidate_cmd in ctx.all_views:
            if _ENCODED_CMD_RE.search(candidate_cmd) or _DYNAMIC_PS_EXEC_RE.search(candidate_cmd):
                return {"decision": "deny", "reason": "Obfuscated PowerShell -EncodedCommand / Invoke-Expression (iex/icm) / dynamic & call is forbidden in run_command.", "hard_deny": True}
            if _DESTRUCTIVE_GIT_RE.search(candidate_cmd):
                return {"decision": "deny", "reason": "Destructive git command (checkout/restore/reset --hard/clean -f) is forbidden.", "hard_deny": True}
        early_denial, saw_python_c = _check_cmd_early_blocks(ctx, project_root, conv_id=conv_id, is_leaf=is_leaf)
        if early_denial is not None:
            return early_denial
    if target and target.strip():
        if _has_ntfs_ads_stream(target):
            return {"decision": "deny", "reason": "NTFS Alternate Data Streams (:) are forbidden in file targets."}
        if _has_ancestor_reparse_escape(target, project_root):
            return {"decision": "deny", "reason": "Symlink or reparse point escape on target or ancestor path is forbidden (anti-TOCTOU)."}
        if (target_res := _classify_resolved_file_target(_resolve_target_path(target, project_root), project_root, strict_external=strict_external, conv_id=conv_id, raw_target=target, is_leaf=is_leaf)) is not None:
            return target_res
    if ctx is not None:
        if (redir_viol := _check_ctx_redirection_targets(ctx, project_root, strict_external=strict_external, conv_id=conv_id, is_leaf=is_leaf)) is not None:
            return redir_viol
        if _has_unstaged_temp_script_targeting_protected(ctx.raw, project_root, conv_id=conv_id, is_leaf=is_leaf):
            return _deny_unstaged_script(project_root)
        if (seg_res := _classify_cmd_segments(ctx, project_root, saw_python_c, strict_external=strict_external, conv_id=conv_id, temp_scripts_checked=True, is_leaf=is_leaf)) is not None:
            return seg_res
    return {}
