# [ROLE]: Staging, lane, external, Cabina workspace, and redirection file-target classifiers.
"""Classificazione target file (staging/lane/external/gov), redirezioni, temp-git e Cabina RO."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common import NK_LOCK_FILENAMES
from _internal.nk_hook_gate import CommandContext, expand_temp_env_vars
from _internal.nk_hook_gate.constants import (
    _CD_SHELL_VERBS,
    _PS_ENV_ALIAS_START_PAT,
    _PS_ENV_MUT_CMDLETS,
    _PS_ENV_PROV_PAT,
    _PS_ENV_PSDRIVE_PAT,
    _strip_wrapping_quotes,
    extract_cd_target,
)
from _internal.nk_hook_gate.path_safety import (
    _classify_redirection_target_violation,
    _deny_cabina_control_plane_ro,
    _deny_leaf_cabina_write,
    _deny_local_appdata_nk,
    _deny_online_readonly,
    _is_cabina_workspace_root,
    _is_nk_proget_online_target,
    _is_protected_local_appdata_nk_path,
    _is_safe_redirection_target,
    _is_valid_staging_path,
    _is_whitelisted_outside_staging,
    _resolve_target_path,
)
from _internal.nk_hook_gate.shell_tokenize import _short_env_split_pos, _strip_ps_redirections
from _internal.nk_hook_gate.turbo_policy_guard import (
    is_nk_hooks_write_target,
    is_out_of_workspace_write_denied,
)

_LOCK_NAMES = tuple(name.lower() for name in NK_LOCK_FILENAMES)
_CD_SKIP_FLAGS = frozenset(("/d", "-path", "-literalpath", "-lp", "-p"))
_CD_INLINE_PREFIXES = (
    "-path:",
    "-literalpath:",
    "-lp:",
    "-path=",
    "-literalpath=",
    "-lp=",
)
_PY_VERBS_SET = ("python", "python3", "py", "pythonw", "pyw", "python3w")
_CABINA_RO_GIT_SUBS = frozenset(
    ("status", "log", "diff", "show", "ls-files", "grep", "rev-parse", "branch")
)
_CABINA_GIT_RO_BRANCH_FLAGS = frozenset(
    (
        "-a",
        "--all",
        "-r",
        "--remotes",
        "-l",
        "--list",
        "-v",
        "-vv",
        "--verbose",
        "--show-current",
        "--merged",
        "--no-merged",
        "--contains",
        "--no-contains",
        "--points-at",
        "--sort",
        "--format",
        "--color",
        "--no-color",
        "--abbrev",
        "--no-abbrev",
        "-q",
        "--quiet",
        "--column",
        "--no-column",
    )
)
_CABINA_GIT_UNSAFE_RO_LONG_FLAGS = (
    "--output",
    "--open-files-in-pager",
    "--ext-diff",
    "--textconv",
)
_CABINA_BLOCKED_ARCHIVE_VERBS = frozenset(
    ("tar", "unzip", "7z", "7za", "expand-archive", "compress-archive")
)
_CABINA_BLOCKED_EXT_VERBS = frozenset(
    (
        "node",
        "bun",
        "deno",
        "bash",
        "sh",
        "zsh",
        "dash",
        "ksh",
        "ash",
        "perl",
        "ruby",
        "php",
        "lua",
        "awk",
        "gawk",
        "sed",
        "wsl",
        "cscript",
        "wscript",
        "mshta",
        "rundll32",
        "regsvr32",
        "ln",
        "mklink",
        "fsutil",
        ".",
    )
)
_CABINA_SAFE_NEW_ITEM_TYPES = frozenset(("file", "directory"))
_CABINA_GIT_VAR_PAT = r"git_[a-z0-9_]+"
_CABINA_PS_ENV_ORDER_LA = (
    rf"(?=[^\n\r;|&}}]*\b{_CABINA_GIT_VAR_PAT}\b)(?=[^\n\r;|&}}]*{_PS_ENV_PROV_PAT})"
)
_CABINA_GIT_ENV_RE = re.compile(
    rf"(?:\$\{{?env:\s*{_CABINA_GIT_VAR_PAT}\b"
    rf"|\b(?:set(?![-])(?:\s+/[ap])?|export)\b[^\n\r;|&]*?(?:^|[\s\"']){_CABINA_GIT_VAR_PAT}\b"
    rf"|\b{_PS_ENV_MUT_CMDLETS}\b{_CABINA_PS_ENV_ORDER_LA}"
    rf"|{_PS_ENV_ALIAS_START_PAT}{_CABINA_PS_ENV_ORDER_LA}"
    rf"|\b(?:cd|chdir|sl|set-location|pushd|push-location)\b[^\n\r;|&}}]*{_PS_ENV_PROV_PAT}"
    rf"|{_PS_ENV_PSDRIVE_PAT})"
    r"|::\s*(?:setenvironmentvariable|currentdirectory|setcurrentdirectory)\b"
    r"|\bgetmethod\s*\([^\n\r)]*(?:setenvironmentvariable|currentdirectory|setcurrentdirectory)",
    re.IGNORECASE,
)
_CABINA_GIT_VAR_RE = re.compile(
    rf"(?:{_PS_ENV_PROV_PAT}[^\s\"';|&}}]*?\b{_CABINA_GIT_VAR_PAT}\b"
    rf"|(?<![/\\.])(?<!\$env:)(?<!\$\{{env:)\b{_CABINA_GIT_VAR_PAT}\b(?![/\\.]))",
    re.IGNORECASE,
)
_PROTECTED_NON_STAGED_DIRS = frozenset(
    ("scripts", ".agents", "nk_genome", "schemas", "tests", "oracle_holdout", "benchmark_suite")
)
_BAD_SAFE_RUNNER_MARKERS = (
    "..",
    "scratch/",
    "%temp%",
    "%tmp%",
    "$env:temp",
    "$env:tmp",
    "/tmp/",  # nosec B108 # runner denylist marker (no temp I/O)
    "appdata/local/temp",
    "nk_sandbox_",
)


def _find_seg_python_script(seg: str) -> Optional[tuple[List[tuple[str, str, bool]], int, str]]:
    """Individua token, indice e path normalizzato dello script Python invocato nel segmento."""
    from _internal.nk_hook_gate.shell_parser import (
        _find_invoked_script_index,
        _norm_cmd_verb,
        _tokenize_shell_tokens,
    )

    if not (tokens := _tokenize_shell_tokens(seg)):
        return None
    words = [u for _, u, _ in tokens]
    first_idx = 1 if words and words[0] == "&" else 0
    v0 = _norm_cmd_verb(words[first_idx]) if first_idx < len(words) else ""
    if v0 not in _PY_VERBS_SET:
        return None
    s_idx = _find_invoked_script_index(words, first_idx, v0)
    if s_idx is None or s_idx >= len(tokens):
        return None
    return tokens, s_idx, _strip_wrapping_quotes(words[s_idx]).replace("\\", "/").lower()


def _invoked_safe_runner_basename(seg: str) -> str:
    """Restituisce il basename esatto dello script sicuro invocato, escludendo argomenti o Temp."""
    if (hit := _find_seg_python_script(seg)) is None:
        return ""
    _, _, sc_norm = hit
    if not sc_norm.endswith(".py") or any(bad in sc_norm for bad in _BAD_SAFE_RUNNER_MARKERS):
        return ""
    if "/" in sc_norm and not (sc_norm.startswith("scripts/") or "/scripts/" in sc_norm):
        return ""
    return os.path.basename(sc_norm)


def _is_unsafe_cabina_git_flag(w: str) -> bool:
    head = w.split("=", 1)[0].lower()
    if w.startswith("-") and not w.startswith("--") and "O" in w[1:]:
        return True
    return (
        head.startswith("--")
        and len(head) >= 3
        and any(flag.startswith(head) for flag in _CABINA_GIT_UNSAFE_RO_LONG_FLAGS)
    )


def _has_env_split_string(words: List[str], stop_idx: int) -> bool:
    for w in words[:stop_idx]:
        low = w.lower()
        head = low.split("=", 1)[0]
        if _short_env_split_pos(low) != -1 or (
            head.startswith("--s") and "--split-string".startswith(head)
        ):
            return True
    return False


def _is_unsafe_cabina_git_global(tok: str) -> bool:
    tl = tok.lower()
    return (
        tok.startswith("-C")
        or tl in ("--git-dir", "--work-tree")
        or tl.startswith(("--git-dir=", "--work-tree="))
    )


def _is_cabina_ro_git_seg(words: List[str], first_idx: int) -> bool:
    from _internal.nk_hook_gate.turbo_policy_guard import _find_git_subcmd

    rest = words[first_idx + 1 :]
    sub, sub_rest = _find_git_subcmd(rest)
    global_toks = rest[: len(rest) - len(sub_rest) - (1 if sub else 0)]
    if (
        sub not in _CABINA_RO_GIT_SUBS
        or any(_is_unsafe_cabina_git_global(w) for w in global_toks)
        or any(_is_unsafe_cabina_git_flag(w) for w in sub_rest)
    ):
        return False
    if sub == "branch":
        return all(
            w.startswith("-") and w.split("=", 1)[0] in _CABINA_GIT_RO_BRANCH_FLAGS
            for w in sub_rest
        )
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
        if (
            (w_clean.upper().startswith("GIT_") and "=" in w_clean)
            or _has_short_env_chdir(low)
            or (head.startswith("--c") and "--chdir".startswith(head))
        ):
            return True
    return False


def _is_ps_itemtype_flag(head: str) -> bool:
    if not head.startswith(("-", "/")):
        return False
    name = head[1:]
    return (len(name) >= 1 and "itemtype".startswith(name)) or (
        len(name) >= 2 and "type".startswith(name)
    )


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
        if (
            it_val is not None
            and it_val.strip(" \t\"'(){}$@").lower() not in _CABINA_SAFE_NEW_ITEM_TYPES
        ):
            return True
    return False


def _has_cabina_ps_wd_flag(v0: str, words: List[str], first_idx: int) -> bool:
    if v0 not in ("powershell", "pwsh"):
        return False
    for w in words[first_idx + 1 :]:
        head = w.split(":", 1)[0].split("=", 1)[0].lower()
        if head in (
            "-c",
            "-co",
            "-com",
            "-comm",
            "-comma",
            "-comman",
            "-command",
            "/c",
            "/command",
        ):
            break
        if (
            len(head) >= 3
            and head[0] in ("-", "/")
            and (head[1:] == "wd" or "workingdirectory".startswith(head[1:]))
        ):
            return True
    return False


def _is_cabina_dir_change(
    v0: str, toks: List[Tuple[str, str, bool]], words: List[str], first_idx: int
) -> bool:
    if v0 in _CD_SHELL_VERBS or _has_cabina_ps_wd_flag(v0, words, first_idx):
        return True
    from _internal.nk_hook_gate.shell_parser import _norm_exec_verb

    return bool(
        extract_cd_target(
            toks, _norm_exec_verb, _CD_SHELL_VERBS, _CD_SKIP_FLAGS, _CD_INLINE_PREFIXES
        )
    )


def _matches_cabina_git_env(seg: str) -> bool:
    if _CABINA_GIT_ENV_RE.search(seg):
        return True
    if ">" not in seg:
        return False
    aggs = (False, True) if "#" in seg else (False,)
    return any(
        _CABINA_GIT_ENV_RE.search(_strip_ps_redirections(seg, aggressive_hash=a)) for a in aggs
    )


def _deny_cabina_verb_or_git(
    v0: str, toks: List[Tuple[str, str, bool]], words: List[str], first_idx: int
) -> Optional[Dict[str, Any]]:
    if _is_cabina_dir_change(v0, toks, words, first_idx):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": "Directory change command is blocked in Cabina Control Plane workspace.",
        }
    if (
        v0 in _CABINA_BLOCKED_ARCHIVE_VERBS
        or v0 in _CABINA_BLOCKED_EXT_VERBS
        or _is_cabina_new_item_link(v0, words, first_idx)
    ):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": f"Command '{v0}' is blocked in Cabina Control Plane workspace.",
        }
    if v0 == "git" and not _is_cabina_ro_git_seg(words, first_idx):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": "Mutating git command is blocked in Cabina Control Plane workspace.",
        }
    return None


def _deny_cabina_unsafe_cmd_seg(seg: str, project_root: Path) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_parser import (
        _advance_shell_wrapper_idx,
        _norm_exec_verb,
        _tokenize_shell_tokens,
    )

    if not _is_cabina_workspace_root(project_root):
        return None
    if not (toks := _tokenize_shell_tokens(seg)):
        return None
    words = [u for _, u, _ in toks]
    first_idx = _advance_shell_wrapper_idx(words, 0)
    if (
        _has_env_split_string(words, first_idx)
        or _has_cabina_unsafe_env_prefix(words, first_idx)
        or _matches_cabina_git_env(seg)
    ):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": "env -S/-C or GIT_* override is blocked in Cabina Control Plane workspace.",
        }
    v0 = _norm_exec_verb(words[first_idx]) if first_idx < len(words) else ""
    return _deny_cabina_verb_or_git(v0, toks, words, first_idx)


def _classify_nk_tracking_gov_target(
    cand_parts_low: List[str], cand_name_low: str
) -> Optional[Dict[str, Any]]:
    if "nk_tracking" not in cand_parts_low:
        return None
    if "tensor_sessions" in cand_parts_low or cand_name_low == "active.json":
        return {
            "decision": "deny",
            "reason": (
                "Direct write to nk_tracking/tensor_sessions/ or ACTIVE.json "
                "outside .staging/ is forbidden."
            ),
        }
    if "commit_train" in cand_parts_low:
        return {
            "decision": "deny",
            "reason": "Direct write to nk_tracking/commit_train/ outside .staging/ is forbidden.",
        }
    return None


def _classify_gov_target_artifact(
    cand: Path, cand_parts_low: List[str], cand_name_low: str
) -> Optional[Dict[str, Any]]:
    """Blocca scritture dirette fuori .staging/ verso lock, EX-06, tracking, baseline, ckpt."""
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if cand_name_low in _LOCK_NAMES:
        return {
            "decision": "deny",
            "reason": (
                f"Direct write to {cand.name} outside .staging/ is forbidden ([RULE-ORACLE-LOCK])."
            ),
        }
    if tracking_res := _classify_nk_tracking_gov_target(cand_parts_low, cand_name_low):
        return tracking_res
    if cand_name_low == "quality_baseline.json":
        return {
            "decision": "deny",
            "reason": "Direct write to quality_baseline.json outside .staging/ is forbidden.",
        }
    if cand_name_low.startswith("checkpoint_") and cand_name_low.endswith(".json"):
        return {
            "decision": "deny",
            "reason": (
                "Direct write or creation of checkpoint_*.json outside .staging/ "
                "is forbidden (D-02)."
            ),
        }
    return None


def _check_online_or_local_appdata_cand(cand: Path) -> Optional[Dict[str, Any]]:
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if is_nk_hooks_write_target(cand):
        return {
            "decision": "deny",
            "reason_code": "NK_HOOKS_WRITE_DENIED",
            "reason": "Direct write to nk_hooks state directory is forbidden.",
        }
    return None


def _check_non_staged_file_target(
    cand: Path,
    cand_parts_low: list[str],
    cand_name_low: str,
    project_root: Path,
    strict_external: bool,
    conv_id: str,
) -> Optional[Dict[str, Any]]:
    if gov_res := _classify_gov_target_artifact(cand, cand_parts_low, cand_name_low):
        return gov_res
    if ext_den := is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external):
        return ext_den
    if cand_name_low == "patch_notes.md" or _is_whitelisted_outside_staging(cand, project_root):
        return {}
    if any(p in _PROTECTED_NON_STAGED_DIRS for p in cand_parts_low):
        return {
            "decision": "deny",
            "reason": (
                "Direct write to protected governance/code directories outside .staging/ "
                "is blocked; stage in .staging/ and promote via win32_2pc_engine.py."
            ),
        }
    return None


def _check_early_resolved_target_guards(
    cand: Path, project_root: Path, *, raw_target: str = "", is_leaf: bool = False
) -> Optional[Dict[str, Any]]:
    if (early := _check_online_or_local_appdata_cand(cand)) is not None:
        return early
    if (
        is_leaf
        and (leaf_den := _deny_leaf_cabina_write(cand, project_root, is_leaf=True)) is not None
    ):
        return leaf_den
    return _deny_cabina_control_plane_ro(cand, project_root, raw_target=raw_target)


def _check_staged_lane_write_target(
    cand: Path, cand_parts_low: List[str], conv_id: str
) -> Dict[str, Any]:
    is_lane_path = any(
        cand_parts_low[i] == ".staging" and cand_parts_low[i + 1] == "lanes"
        for i in range(len(cand_parts_low) - 1)
    )
    if is_lane_path:
        from _internal.nk_hook_gate.write_gate import _check_direct_lane_write_access

        if lane_den := _check_direct_lane_write_access(cand, conv_id):
            return lane_den
    return {}


def _classify_resolved_file_target(
    cand: Path,
    project_root: Path,
    *,
    strict_external: bool = False,
    conv_id: str = "",
    raw_target: str = "",
    is_leaf: bool = False,
) -> Optional[Dict[str, Any]]:
    """Classifica un percorso risolto rispetto a Online, EX-06, Cabina RO, .wal, staging, lock."""
    early = _check_early_resolved_target_guards(
        cand, project_root, raw_target=raw_target, is_leaf=is_leaf
    )
    if early is not None:
        return early
    cand_parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    cand_name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")
    if ".wal" in cand_parts_low:
        return {
            "decision": "deny",
            "reason": "Direct write to .wal/ transaction logs is forbidden.",
        }
    from _internal.nk_hook_gate.path_safety import _is_d4_secret_target

    if _is_d4_secret_target(cand):
        return {
            "decision": "deny",
            "reason_code": "D4_SECRET_WRITE_DENIED",
            "reason": "Direct write to secret/key/env artifact is forbidden (D-04).",
        }
    if _is_valid_staging_path(cand, project_root):
        return _check_staged_lane_write_target(cand, cand_parts_low, conv_id)
    return _check_non_staged_file_target(
        cand, cand_parts_low, cand_name_low, project_root, strict_external, conv_id
    )


def _check_single_ctx_redir(
    rt: str, project_root: Path, strict_external: bool, conv_id: str, *, is_leaf: bool = False
) -> Optional[Dict[str, Any]]:
    if rt != "__empty_redirect__" and rt.strip().lower() not in ("nul", "/dev/null", "$null"):
        cand_rt = _resolve_target_path(expand_temp_env_vars(rt), project_root)
        if (
            is_leaf
            and (leaf_den := _deny_leaf_cabina_write(cand_rt, project_root, is_leaf=True))
            is not None
        ):
            return leaf_den
        if is_nk_hooks_write_target(cand_rt):
            return {
                "decision": "deny",
                "reason_code": "NK_HOOKS_WRITE_DENIED",
                "reason": "Shell redirection to nk_hooks state directory is forbidden.",
            }
        if (
            strict_external
            and not _is_cabina_workspace_root(project_root)
            and (
                ext_den := is_out_of_workspace_write_denied(
                    cand_rt, project_root, conv_id, strict_external
                )
            )
        ):
            return ext_den
    if _is_safe_redirection_target(rt, project_root):
        return None
    return _classify_redirection_target_violation(
        rt, project_root, strict_external=strict_external, conv_id=conv_id
    )


def _check_ctx_redirection_targets(
    ctx: CommandContext,
    project_root: Path,
    *,
    strict_external: bool = False,
    conv_id: str = "",
    is_leaf: bool = False,
) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_parser import (
        _extract_archive_targets,
        _extract_output_flag_targets,
        _extract_redirection_targets,
    )

    all_rts = (
        _extract_redirection_targets(ctx.raw)
        + _extract_output_flag_targets(ctx.raw)
        + _extract_archive_targets(ctx.raw)
    )
    for rt in all_rts:
        viol = _check_single_ctx_redir(rt, project_root, strict_external, conv_id, is_leaf=is_leaf)
        if viol is not None:
            return viol
    return None


__all__ = [
    "_CABINA_BLOCKED_ARCHIVE_VERBS",
    "_CABINA_BLOCKED_EXT_VERBS",
    "_CABINA_GIT_ENV_RE",
    "_CABINA_GIT_RO_BRANCH_FLAGS",
    "_CABINA_GIT_UNSAFE_RO_LONG_FLAGS",
    "_CABINA_GIT_VAR_PAT",
    "_CABINA_GIT_VAR_RE",
    "_CABINA_PS_ENV_ORDER_LA",
    "_CABINA_RO_GIT_SUBS",
    "_CABINA_SAFE_NEW_ITEM_TYPES",
    "_CD_INLINE_PREFIXES",
    "_CD_SKIP_FLAGS",
    "_LOCK_NAMES",
    "_PY_VERBS_SET",
    "_check_ctx_redirection_targets",
    "_check_non_staged_file_target",
    "_check_online_or_local_appdata_cand",
    "_check_single_ctx_redir",
    "_classify_gov_target_artifact",
    "_classify_nk_tracking_gov_target",
    "_classify_resolved_file_target",
    "_deny_cabina_unsafe_cmd_seg",
    "_find_seg_python_script",
    "_has_cabina_ps_wd_flag",
    "_has_cabina_unsafe_env_prefix",
    "_has_env_split_string",
    "_has_short_env_chdir",
    "_invoked_safe_runner_basename",
    "_is_cabina_dir_change",
    "_is_cabina_new_item_link",
    "_is_cabina_ro_git_seg",
    "_is_ps_itemtype_flag",
    "_is_unsafe_cabina_git_flag",
    "_is_unsafe_cabina_git_global",
    "_itemtype_val_at",
    "_matches_cabina_git_env",
]
