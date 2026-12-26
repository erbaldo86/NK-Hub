# [ROLE]: Read-only external command, git subcommand, PS grouping, and Turbo deploy/git rules.
"""Regole RO external shell, git sub-args, PS grouping e blocchi Turbo git/deploy/platform."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_hook_gate import _is_env_assign_tok
from _internal.nk_hook_gate.constants import (
    _CMD_WORD_WRITE_RE,
    _DANGEROUS_GIT_CFG_KEYS,
    _DANGEROUS_GIT_CFG_PREFIXES,
    _DEPLOY_VERBS,
    _DESTRUCTIVE_GIT_RE,
    _DYNAMIC_PS_EXEC_RE,
    _GIT_BLOCKED_GLOBAL_FLAGS,
    _GIT_BLOCKED_GLOBAL_PREFIXES,
    _GIT_CFG_MUT_FLAGS,
    _GIT_CFG_RO_FLAGS,
    _GIT_CFG_VAL_FLAGS,
    _GIT_VAL_FLAGS,
    _PS_CALL_WRITE_RE,
)
from _internal.nk_hook_gate.ro_security_rules import (
    has_dangerous_exec_env_override,
    is_safe_ro_git_tag_args,
    matches_long_flag_prefix,
)
from _internal.nk_hook_gate.turbo_env_dump_guard import _is_env_wrap_verb, _split_verb_rest

_RO_EXT_GIT_SUBS = frozenset(
    (
        "status",
        "log",
        "diff",
        "show",
        "ls-files",
        "ls-tree",
        "grep",
        "rev-parse",
        "rev-list",
        "describe",
        "shortlog",
        "blame",
        "cat-file",
        "diff-tree",
        "diff-index",
        "diff-files",
        "name-rev",
        "merge-base",
        "for-each-ref",
        "show-ref",
        "branch",
        "tag",
        "remote",
    )
)
_RO_EXT_GIT_BRANCH_FLAGS = frozenset(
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
    )
)
_RO_EXT_GIT_TAG_BAD_FLAGS = frozenset(
    (
        "-d",
        "--delete",
        "-f",
        "--force",
        "-a",
        "--annotate",
        "-s",
        "--sign",
        "-m",
        "--message",
        "-u",
        "--local-user",
        "-F",
        "--file",
    )
)
_RO_EXT_GIT_BAD_SUB_FLAGS = frozenset(
    (
        "--output",
        "--ext-diff",
        "--textconv",
        "--open-files-in-pager",
        "--exec",
        "--upload-pack",
        "--receive-pack",
    )
)
_RO_EXT_GIT_BAD_SUB_PREFIXES = (
    "--output=",
    "--ext-diff=",
    "--textconv=",
    "--open-files-in-pager=",
    "--exec=",
    "--upload-pack=",
    "--receive-pack=",
)
_RO_EXT_GIT_BAD_GLOBAL_FLAGS = frozenset(
    (
        "--config-env",
        "--exec-path",
        "--upload-pack",
        "--html-path",
        "--man-path",
        "--info-path",
        "--git-dir",
        "--work-tree",
        "--attr-source",
    )
)
_RO_EXT_GIT_BAD_GLOBAL_PREFIXES = (
    "--config-env=",
    "--exec-path=",
    "--upload-pack=",
    "--config=",
    "--git-dir=",
    "--work-tree=",
    "--attr-source=",
)
_RO_EXT_PS_VERBS = frozenset(
    (
        "get-childitem",
        "gci",
        "dir",
        "ls",
        "get-content",
        "gc",
        "cat",
        "type",
        "select-string",
        "sls",
        "select-object",
        "select",
        "where-object",
        "where",
        "?",
        "measure-object",
        "measure",
        "sort-object",
        "sort",
        "format-table",
        "ft",
        "format-list",
        "fl",
        "out-string",
        "get-item",
        "gi",
        "get-itemproperty",
        "gp",
        "test-path",
        "resolve-path",
        "rvpa",
        "split-path",
        "join-path",
        "get-filehash",
        "get-location",
        "gl",
        "pwd",
        "write-output",
        "echo",
        "rg",
        "ripgrep",
        "grep",
        "egrep",
        "fgrep",
        "findstr",
        "wc",
        "head",
        "tail",
        "sha256sum",
        "shasum",
    )
)
_RO_EXT_FORBIDDEN_VERBS = frozenset(("foreach-object", "foreach", "%"))
_RO_EXT_MUT_CALL_SUBS = (
    ".delete(",
    ".moveto(",
    ".copyto(",
    ".openwrite(",
    ".create(",
    ".appendtext(",
    ".writeall",
    "writefilesync",
    "rmsync",
    "unlinksync",
)
_DANGEROUS_GIT_CFG_KEY_SUFFIXES = (
    ("merge.", (".driver",)),
    ("diff.", (".command", ".textconv")),
    ("man.", (".cmd", ".path")),
    ("browser.", (".cmd",)),
)


def _is_dangerous_git_cfg_kv(cfg_val: str) -> bool:
    key = cfg_val.split("=", 1)[0].strip().lower()
    if (
        key in _DANGEROUS_GIT_CFG_KEYS
        or key.startswith(_DANGEROUS_GIT_CFG_PREFIXES)
        or key.startswith("protocol.")
    ):
        return True
    return any(
        key.startswith(pfx) and key.endswith(sfxs) for pfx, sfxs in _DANGEROUS_GIT_CFG_KEY_SUFFIXES
    )


def _step_git_global_tok(rest: List[str], idx: int, n: int) -> Tuple[int, str, bool]:
    tok, tok_low = rest[idx], rest[idx].lower()
    if tok_low in _GIT_BLOCKED_GLOBAL_FLAGS or tok_low.startswith(_GIT_BLOCKED_GLOBAL_PREFIXES):
        return n, "", True
    if tok == "-c" and idx + 1 < n:
        return idx + 2, rest[idx + 1].strip(), False
    if tok.startswith("-c") and len(tok) > 2:
        return idx + 1, tok[2:].strip(), False
    if tok_low in _GIT_VAL_FLAGS and idx + 1 < n:
        return idx + 2, "", False
    return (idx + 1 if tok_low.startswith("-") else -1), "", False


def _has_dangerous_git_config_override(rest: List[str]) -> bool:
    idx, n = 0, len(rest)
    while 0 <= idx < n:
        idx, cfg_val, blocked = _step_git_global_tok(rest, idx, n)
        if blocked or (cfg_val and _is_dangerous_git_cfg_kv(cfg_val)):
            return True
        if idx < 0:
            break
    return False


def _find_git_subcmd(rest: List[str]) -> tuple[str, List[str]]:
    idx, n = 0, len(rest)
    while 0 <= idx < n:
        tok_low = rest[idx].lower()
        if tok_low in _GIT_VAL_FLAGS:
            idx += 2
        elif tok_low.startswith("-"):
            idx += 1
        else:
            return tok_low.rstrip(")}"), rest[idx + 1 :]
    return "", []


def _is_bad_ro_git_sub_tok(sub: str, w: str) -> bool:
    wl = w.lower()
    head = wl.split("=", 1)[0]
    is_bad_long = (
        wl in _RO_EXT_GIT_BAD_SUB_FLAGS
        or head in _RO_EXT_GIT_BAD_SUB_FLAGS
        or wl.startswith(_RO_EXT_GIT_BAD_SUB_PREFIXES)
        or matches_long_flag_prefix(head, _RO_EXT_GIT_BAD_SUB_FLAGS)
    )
    if is_bad_long:
        return True
    if w.startswith("-") and not w.startswith("--"):
        return "O" in w[1:] or ("o" in w[1:] and sub != "ls-files")
    return False


def _is_safe_ro_git_sub_args(sub: str, sub_rest: List[str]) -> bool:
    if any(_is_bad_ro_git_sub_tok(sub, w) for w in sub_rest):
        return False
    if sub == "branch":
        return all(
            w.startswith("-") and w.split("=", 1)[0] in _RO_EXT_GIT_BRANCH_FLAGS for w in sub_rest
        )
    if sub == "tag":
        return is_safe_ro_git_tag_args(sub_rest)
    if sub == "remote":
        non_flags = [w.lower() for w in sub_rest if not w.startswith("-")]
        return not non_flags or non_flags[0] in ("get-url", "show")
    return True


def _is_bad_ro_git_global_tok(g: str) -> bool:
    gl = g.lower()
    g_head = gl.split("=", 1)[0]
    return (
        g == "-c"
        or (g.startswith("-c") and len(g) > 2)
        or gl in _RO_EXT_GIT_BAD_GLOBAL_FLAGS
        or gl.startswith(_RO_EXT_GIT_BAD_GLOBAL_PREFIXES)
        or matches_long_flag_prefix(g_head, _RO_EXT_GIT_BAD_GLOBAL_FLAGS)
    )


def _is_safe_ro_git_seg(rest: List[str]) -> bool:
    if _has_dangerous_git_config_override(rest):
        return False
    sub, sub_rest = _find_git_subcmd(rest)
    if sub not in _RO_EXT_GIT_SUBS:
        return False
    global_toks = rest[: len(rest) - len(sub_rest) - 1]
    if any(_is_bad_ro_git_global_tok(g) for g in global_toks):
        return False
    return _is_safe_ro_git_sub_args(sub, sub_rest)


def _step_ps_grouping_in_quote(text: str, i: int, n: int, in_q: str) -> Tuple[int, str]:
    ch = text[i]
    if in_q == "'" and ch == "'" and i + 1 < n and text[i + 1] == "'":
        return i + 2, in_q
    if in_q == '"' and ch == "`" and i + 1 < n:
        return i + 2, in_q
    return i + 1, ("" if ch == in_q else in_q)


def _has_unquoted_ps_grouping(text: str) -> bool:
    """Rileva parentesi/graffe di raggruppamento PowerShell fuori da apici singoli o doppi."""
    in_q = ""
    i, n = 0, len(text)
    while i < n:
        if in_q:
            i, in_q = _step_ps_grouping_in_quote(text, i, n, in_q)
            continue
        ch = text[i]
        if ch in ("'", '"'):
            in_q = ch
        elif ch in ("(", ")", "{", "}"):
            return True
        i += 1
    return False


def _is_safe_ro_ext_verb(verb: str, rest: List[str], seg: str) -> bool:
    if not verb or verb in _RO_EXT_FORBIDDEN_VERBS:
        return False
    if verb == "git":
        return _is_safe_ro_git_seg(rest)
    if verb not in _RO_EXT_PS_VERBS:
        return False
    if verb in ("rg", "ripgrep") and any(
        w.lower() in ("--pre", "--hostname-bin")
        or w.lower().startswith(("--pre=", "--hostname-bin="))
        for w in rest
    ):
        return False
    seg_low = seg.replace("\\", "/").lower()
    return not (_CMD_WORD_WRITE_RE.search(seg_low) or _PS_CALL_WRITE_RE.search(seg_low))


def _is_safe_ro_ext_segment(seg: str) -> bool:
    from _internal.nk_hook_gate.shell_parser import (
        _extract_archive_targets_segment,
        _extract_output_flag_targets_segment,
        _norm_cmd_verb,
        _tokenize_shell_tokens,
    )

    if (
        has_dangerous_exec_env_override(seg)
        or _extract_output_flag_targets_segment(seg)
        or _extract_archive_targets_segment(seg)
    ):
        return False
    if not (toks := _tokenize_shell_tokens(seg)):
        return False
    words = [u for _, u, _ in toks]
    if _is_env_assign_tok(words[0]) or _is_env_wrap_verb(words[0], _norm_cmd_verb):
        return False
    if any(w.lower() in _RO_EXT_FORBIDDEN_VERBS for w in words):
        return False
    verb, rest = _split_verb_rest(seg)
    return _is_safe_ro_ext_verb(verb, rest, seg)


def _is_safe_ro_external_cmd(cmd: str) -> bool:
    """True solo se l'intera pipeline shell contiene solo comandi git/PS read-only sicuri."""
    if not cmd or not cmd.strip():
        return False
    from _internal.nk_hook_gate.shell_parser import (
        _extract_redirection_targets,
        _has_unquoted_ps_backtick_obfuscation,
        _split_shell_segments,
        _unwrap_shell_subcommands,
    )

    if (
        _has_unquoted_ps_backtick_obfuscation(cmd)
        or _DYNAMIC_PS_EXEC_RE.search(cmd)
        or _DESTRUCTIVE_GIT_RE.search(cmd)
    ):
        return False
    if (
        _has_unquoted_ps_grouping(cmd)
        or _extract_redirection_targets(cmd)
        or _unwrap_shell_subcommands(cmd)
    ):
        return False
    cmd_low = cmd.lower()
    if any(sub in cmd_low for sub in _RO_EXT_MUT_CALL_SUBS):
        return False
    segs = _split_shell_segments(cmd)
    return bool(segs) and all(_is_safe_ro_ext_segment(seg) for seg in segs if seg.strip())


def _has_short_flag(sub_flags: List[str], ch: str) -> bool:
    return any(not w.startswith("--") and ch in w[1:] for w in sub_flags)


def _is_blocked_git_branch(sub_flags: List[str], sub_flags_low: set[str]) -> bool:
    has_del = any(
        matches_long_flag_prefix(w, ("--delete",)) for w in sub_flags_low
    ) or _has_short_flag(sub_flags, "d")
    has_frc = any(
        matches_long_flag_prefix(w, ("--force",)) for w in sub_flags_low
    ) or _has_short_flag(sub_flags, "f")
    return _has_short_flag(sub_flags, "D") or (has_del and has_frc)


def _is_blocked_git_update_ref(
    sub_rest: List[str], sub_flags: List[str], sub_flags_low: set[str]
) -> bool:
    if any(matches_long_flag_prefix(w, ("--stdin",)) for w in sub_flags_low):
        return True
    if not any(
        matches_long_flag_prefix(w, ("--delete",)) for w in sub_flags_low
    ) and not _has_short_flag(sub_flags, "d"):
        return False
    return any(
        w.lower().startswith(("refs/heads/", "refs/tags/"))
        for w in sub_rest
        if not w.startswith("-")
    )


def _is_git_cfg_mut_flags(sub_flags_low: set[str]) -> bool:
    return (
        bool(sub_flags_low & _GIT_CFG_MUT_FLAGS)
        or any(
            matches_long_flag_prefix(
                w, ("--unset", "--unset-all", "--replace-all", "--add", "--edit")
            )
            for w in sub_flags_low
        )
        or any(w.startswith("-") and not w.startswith("--") and "e" in w[1:] for w in sub_flags_low)
    )


def _is_blocked_git_config_sub(sub_rest: List[str], sub_flags_low: set[str]) -> bool:
    if any(matches_long_flag_prefix(w, ("--global", "--system")) for w in sub_flags_low):
        return True
    is_mut = _is_git_cfg_mut_flags(sub_flags_low)
    if bool(sub_flags_low & _GIT_CFG_RO_FLAGS) and not is_mut:
        return False
    pos: List[str] = []
    i, n = 0, len(sub_rest)
    while 0 <= i < n:
        wl = sub_rest[i].lower()
        if wl in _GIT_CFG_VAL_FLAGS:
            i += 2
            continue
        if not wl.startswith("-"):
            pos.append(wl)
        i += 1
    if is_mut or len(pos) >= 2:
        return True
    return any(
        p in _DANGEROUS_GIT_CFG_KEYS
        or p.startswith(_DANGEROUS_GIT_CFG_PREFIXES)
        or p.startswith("protocol.")
        for p in pos
    ) and "=" in "".join(pos)


def _is_turbo_git_sub(
    sub: str, sub_rest: List[str], sub_flags: List[str], sub_flags_low: set[str]
) -> bool:
    if sub == "branch":
        return _is_blocked_git_branch(sub_flags, sub_flags_low)
    if sub == "tag":
        return any(
            matches_long_flag_prefix(w, ("--delete",)) for w in sub_flags_low
        ) or _has_short_flag(sub_flags, "d")
    if sub == "update-ref":
        return _is_blocked_git_update_ref(sub_rest, sub_flags, sub_flags_low)
    if sub == "remote":
        first_pos = next((w.lower() for w in sub_rest if not w.startswith("-")), "")
        return first_pos in ("add", "set-url", "remove", "rm", "rename")
    return _is_blocked_git_config_sub(sub_rest, sub_flags_low) if sub == "config" else False


def _is_turbo_git_cmd(verb: str, rest: List[str]) -> bool:
    if verb != "git":
        return False
    if _has_dangerous_git_config_override(rest):
        return True
    sub, sub_rest = _find_git_subcmd(rest)
    if not sub:
        return False
    if sub in ("push", "send-pack"):
        return True
    sub_flags = [w for w in sub_rest if w.startswith("-")]
    return _is_turbo_git_sub(sub, sub_rest, sub_flags, {w.lower() for w in sub_flags})


def _is_extended_deploy_cmd(verb: str, first_arg: str, args_low: List[str]) -> bool:
    if (
        verb in ("npx", "pnpm", "bunx")
        and any(a in ("wrangler", "firebase") for a in args_low[:2])
        and "deploy" in args_low[:4]
    ):
        return True
    return (verb == "docker" and first_arg == "push") or (
        "twine" in (verb, first_arg) and "upload" in args_low[:4]
    )


def _is_turbo_deploy_cmd(verb: str, rest: List[str]) -> bool:
    args_low = [w.lower() for w in rest if not w.startswith("-")]
    first_arg = args_low[0] if args_low else ""
    if (
        verb in _DEPLOY_VERBS
        or (verb in ("firebase", "wrangler", "cf") and first_arg == "deploy")
        or (verb == "npm" and first_arg == "publish")
    ):
        return True
    return _is_extended_deploy_cmd(verb, first_arg, args_low)


def _is_turbo_platform_cmd(verb: str, rest: List[str]) -> bool:
    is_runner = any(
        (b := os.path.basename(w.replace("\\", "/")).lower())
        in ("platform_runner.py", "platform_runner")
        or b.endswith(".platform_runner")
        for w in (verb, *rest)
    )
    return is_runner and any(
        wl == "--cmd" or wl.startswith("--cmd=") for wl in (r.lower() for r in rest)
    )


def _check_turbo_seg_rules(seg_clean: str, project_root: Path) -> Optional[Dict[str, Any]]:
    _ = project_root
    verb, rest = _split_verb_rest(seg_clean)
    if _is_turbo_platform_cmd(verb, rest):
        return {
            "decision": "deny",
            "reason_code": "TURBO_PLATFORM_CMD_DENIED",
            "reason": (
                "Arbitrary platform_runner.py --cmd is blocked; use --pytest-isolated or --help."
            ),
        }
    return None


__all__ = [
    "_DANGEROUS_GIT_CFG_KEY_SUFFIXES",
    "_RO_EXT_FORBIDDEN_VERBS",
    "_RO_EXT_GIT_BAD_GLOBAL_FLAGS",
    "_RO_EXT_GIT_BAD_GLOBAL_PREFIXES",
    "_RO_EXT_GIT_BAD_SUB_FLAGS",
    "_RO_EXT_GIT_BAD_SUB_PREFIXES",
    "_RO_EXT_GIT_BRANCH_FLAGS",
    "_RO_EXT_GIT_SUBS",
    "_RO_EXT_GIT_TAG_BAD_FLAGS",
    "_RO_EXT_MUT_CALL_SUBS",
    "_RO_EXT_PS_VERBS",
    "_check_turbo_seg_rules",
    "_find_git_subcmd",
    "_has_dangerous_git_config_override",
    "_has_short_flag",
    "_has_unquoted_ps_grouping",
    "_is_blocked_git_branch",
    "_is_blocked_git_config_sub",
    "_is_blocked_git_update_ref",
    "_is_dangerous_git_cfg_kv",
    "_is_extended_deploy_cmd",
    "_is_git_cfg_mut_flags",
    "_is_safe_ro_ext_segment",
    "_is_safe_ro_external_cmd",
    "_is_safe_ro_git_seg",
    "_is_safe_ro_git_sub_args",
    "_is_turbo_deploy_cmd",
    "_is_turbo_git_cmd",
    "_is_turbo_git_sub",
    "_is_turbo_platform_cmd",
    "_step_git_global_tok",
]
