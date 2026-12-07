# -*- coding: utf-8 -*-
"""Regole hard-deny e policy Turbo pure-stdlib (-S) per comandi git, exfil, deploy, delete e platform_runner."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_hook_gate.core_env import _WORKSPACE_ROOT
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _is_valid_staging_path,
    _resolve_effective_hub_root,
    _resolve_target_path,
)
from _internal.nk_hook_gate.turbo_policy_paths import _expand_sensitive_path, _has_reparse_in_gemini_path

_DEPLOY_VERBS = frozenset(("gcloud",))
_EXFIL_VERBS = frozenset((
    "curl", "wget", "iwr", "irm", "invoke-webrequest", "invoke-restmethod",
    "start-bitstransfer", "certutil", "bitsadmin", "ssh", "scp",
    "gh", "nc", "ncat", "sftp", "ftp", "rsync", "rclone", "aws", "az", "gsutil", "nslookup",
))
_GIT_VAL_FLAGS = frozenset(("-c", "--config-env", "--attr-source", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--exec-path"))
_GIT_BLOCKED_GLOBAL_FLAGS = frozenset(("--config-env", "--exec-path", "--upload-pack"))
_GIT_BLOCKED_GLOBAL_PREFIXES = ("--config-env=", "--exec-path=", "--upload-pack=")
_GIT_CFG_VAL_FLAGS = frozenset(("-f", "--file", "--blob", "--type", "--default"))
_GIT_CFG_RO_FLAGS = frozenset(("--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l"))
_GIT_CFG_MUT_FLAGS = frozenset(("--add", "--replace-all", "--unset", "--unset-all", "--remove-section", "--rename-section"))
_DANGEROUS_GIT_CFG_KEYS = frozenset((
    "core.fsmonitor", "core.hookspath", "core.sshcommand", "core.askpass", "core.pager",
    "core.editor", "credential.helper", "uploadpack.packobjectshook", "diff.external", "safe.directory",
))
_DANGEROUS_GIT_CFG_PREFIXES = ("alias.", "fsmonitor.", "remote.", "url.", "http.", "submodule.")
_CMD_DELETE_VERBS = frozenset(("del", "erase", "rd", "rmdir"))
_DELETE_VERBS = _CMD_DELETE_VERBS | frozenset(("rm", "remove-item", "ri"))
_CRITICAL_WS_DELETE_DIRS = frozenset(("scripts", ".agents", "nk_genome", "nk_tracking", "schemas", "tests", "oracle_holdout", "benchmark_suite", ".wal"))
_CRITICAL_WS_DELETE_FILES = frozenset((
    "agents.md", "gemini.md", "claude.md", "pytest.ini", "pyproject.toml",
    "oracle_lock.json", "tests_holdout_lock.json", "oracle_lock_holdout.json",
    "quality_baseline.json", "active.json", "patch_notes.md", ".gitignore", ".env",
))
_ENV_WRAPPER_VAL_FLAGS = frozenset(("-u", "--unset", "-c", "--chdir", "-a", "--argv0", "-s", "--split-string"))
_GIT_ALIAS_PUSH_RE = re.compile(r"^alias\.[^=]+\s*=\s*(.+)$", re.IGNORECASE)
_GIT_ALIAS_DANGEROUS_RHS_RE = re.compile(r"(?:^|[\s!;\"'])push(?=$|[\s\"';])", re.IGNORECASE)
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _advance_env_wrapper_idx(words: List[str], idx: int, norm_fn: Any) -> int:
    n = len(words)
    while 0 <= idx < n and (words[idx] in ("&", "(") or norm_fn(words[idx]) == "env" or _ENV_ASSIGN_RE.match(words[idx])):
        if norm_fn(words[idx]) == "env":
            idx += 1
            while 0 <= idx < n:
                wl = words[idx].lower()
                if wl == "--":
                    idx += 1
                    break
                if wl in _ENV_WRAPPER_VAL_FLAGS:
                    idx += 2
                    continue
                if wl.startswith("-") or _ENV_ASSIGN_RE.match(words[idx]):
                    idx += 1
                    continue
                break
            continue
        idx += 1
    return idx


def _split_verb_rest(seg_clean: str) -> tuple[str, List[str]]:
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _tokenize_shell_tokens
    words = [u for _, u, _ in (_tokenize_shell_tokens(seg_clean) or [])]
    idx = _advance_env_wrapper_idx(words, 0, _norm_cmd_verb)
    if idx >= len(words):
        return "", []
    verb = _norm_cmd_verb(words[idx])
    return (verb[:-4] if verb.endswith((".cmd", ".bat")) else verb), words[idx + 1 :]


def _is_dangerous_git_cfg_kv(cfg_val: str) -> bool:
    key = cfg_val.split("=", 1)[0].strip().lower()
    if key in _DANGEROUS_GIT_CFG_KEYS or key.startswith(("fsmonitor.", "url.")) or (key.startswith("merge.") and key.endswith(".driver")):
        return True
    if key.startswith("alias."):
        rhs = cfg_val.split("=", 1)[1].strip() if "=" in cfg_val else ""
        return rhs.startswith("!") or bool(_GIT_ALIAS_DANGEROUS_RHS_RE.search(rhs)) or True
    return False


def _step_git_global_tok(rest: List[str], idx: int, n: int) -> Tuple[int, str, bool]:
    tok = rest[idx]
    tok_low = tok.lower()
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
        if tok_low in _GIT_VAL_FLAGS and idx + 1 < n:
            idx += 2
        elif tok_low.startswith("-"):
            idx += 1
        else:
            return tok_low, rest[idx + 1 :]
    return "", []


def _has_short_flag(sub_flags: List[str], ch: str) -> bool:
    return any(not w.startswith("--") and ch in w[1:] for w in sub_flags)


def _is_blocked_git_branch(sub_flags: List[str], sub_flags_low: set[str]) -> bool:
    if _has_short_flag(sub_flags, "D"):
        return True
    return ("--delete" in sub_flags_low or _has_short_flag(sub_flags, "d")) and ("--force" in sub_flags_low or _has_short_flag(sub_flags, "f"))


def _is_blocked_git_update_ref(sub_rest: List[str], sub_flags: List[str], sub_flags_low: set[str]) -> bool:
    if "--stdin" in sub_flags_low:
        return True
    if "--delete" not in sub_flags_low and not _has_short_flag(sub_flags, "d"):
        return False
    return any(w.lower().startswith(("refs/heads/", "refs/tags/")) for w in sub_rest if not w.startswith("-"))


def _is_blocked_git_config_sub(sub_rest: List[str], sub_flags_low: set[str]) -> bool:
    if "--global" in sub_flags_low or "--system" in sub_flags_low:
        return True
    is_mut = bool(sub_flags_low & _GIT_CFG_MUT_FLAGS)
    is_ro = bool(sub_flags_low & _GIT_CFG_RO_FLAGS) and not is_mut
    if is_ro:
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
    return any(p in _DANGEROUS_GIT_CFG_KEYS or p.startswith(_DANGEROUS_GIT_CFG_PREFIXES) for p in pos) and "=" in "".join(pos)


def _is_turbo_git_sub(sub: str, sub_rest: List[str], sub_flags: List[str], sub_flags_low: set[str]) -> bool:
    if sub == "branch":
        return _is_blocked_git_branch(sub_flags, sub_flags_low)
    if sub == "tag":
        return ("--delete" in sub_flags_low) or _has_short_flag(sub_flags, "d")
    if sub == "update-ref":
        return _is_blocked_git_update_ref(sub_rest, sub_flags, sub_flags_low)
    if sub == "remote":
        return next((w.lower() for w in sub_rest if not w.startswith("-")), "") in ("add", "set-url", "remove", "rm", "rename")
    if sub == "config":
        return _is_blocked_git_config_sub(sub_rest, sub_flags_low)
    return False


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
    if verb in ("npx", "pnpm", "bunx") and any(a in ("wrangler", "firebase") for a in args_low[:2]) and "deploy" in args_low[:4]:
        return True
    return (verb == "docker" and first_arg == "push") or ("twine" in (verb, first_arg) and "upload" in args_low[:4])


def _is_turbo_deploy_cmd(verb: str, rest: List[str]) -> bool:
    args_low = [w.lower() for w in rest if not w.startswith("-")]
    first_arg = args_low[0] if args_low else ""
    if verb in _DEPLOY_VERBS or (verb in ("firebase", "wrangler", "cf") and first_arg == "deploy") or (verb == "npm" and first_arg == "publish"):
        return True
    return _is_extended_deploy_cmd(verb, first_arg, args_low)


def _is_turbo_platform_cmd(verb: str, rest: List[str]) -> bool:
    is_runner = any((b := os.path.basename(w.replace("\\", "/")).lower()) in ("platform_runner.py", "platform_runner") or b.endswith(".platform_runner") for w in (verb, *rest))
    return is_runner and any(wl == "--cmd" or wl.startswith("--cmd=") for wl in (r.lower() for r in rest))


def _split_ps_flag_kv(w_low: str) -> tuple[str, str, str]:
    sep = ":" if ":" in w_low else ("=" if "=" in w_low else "")
    return w_low.partition(sep) if sep else (w_low, "", "")


def _is_ps_recurse_flag(w_low: str) -> bool:
    flag_nm, sep, flag_val = _split_ps_flag_kv(w_low)
    if flag_nm == "-r" or (flag_nm.startswith("-rec") and "-recurse".startswith(flag_nm)):
        return (flag_val not in ("$false", "false", "0")) if sep else True
    return False


def _is_recursive_delete_cmd(verb: str, rest_low: List[str]) -> bool:
    if verb == "rm":
        return any(w.startswith("-") and ("r" in w or w == "--recursive") for w in rest_low)
    if verb in ("remove-item", "ri"):
        return any(_is_ps_recurse_flag(w) for w in rest_low)
    return verb in _CMD_DELETE_VERBS


def _extract_delete_target_from_tok(tok: str, verb: str) -> Optional[str]:
    tl = tok.lower()
    if tl.startswith(("-path:", "-path=", "-literalpath:", "-literalpath=")):
        return tok.split(":", 1)[1] if ":" in tok and tl.startswith(("-path:", "-literalpath:")) else tok.split("=", 1)[1]
    if tok.startswith("-"):
        return None
    if verb in _CMD_DELETE_VERBS and len(tok) >= 2 and tok.startswith("/") and tok[1:].split(":", 1)[0].isalpha() and len(tok) <= 4:
        return None
    return tok


def _has_unsafe_delete_raw_target(tgt: str, expanded: str) -> bool:
    if tgt in ("/", "~", "\\") or "%" in expanded or "$" in expanded:
        return True
    return ".." in expanded.replace("\\", "/").split("/") or _has_reparse_in_gemini_path(Path(expanded))


def _is_unsafe_delete_target(tgt: str, project_root: Path, conv_id: Optional[str] = None) -> bool:
    from _internal.nk_hook_gate.turbo_policy_guard import _is_allowed_external_root_or_gemini, _is_always_denied_external_path
    expanded = _expand_sensitive_path(tgt)
    if _has_unsafe_delete_raw_target(tgt, expanded):
        return True
    cand_c = _resolve_target_path(expanded, project_root)
    return _is_always_denied_external_path(cand_c, conv_id=conv_id) is not None or not _is_allowed_external_root_or_gemini(cand_c, project_root, str(conv_id or ""))


def _is_critical_ws_delete_target(tgt: str, project_root: Path) -> bool:
    cand_c = _canonical_path(_resolve_target_path(_expand_sensitive_path(tgt), project_root))
    if _is_valid_staging_path(cand_c, project_root):
        return False
    base_roots = (_resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT))
    for br in base_roots:
        if cand_c == br:
            return True
        if br in cand_c.parents:
            rel_low = [p.lower().rstrip(". ") for p in cand_c.relative_to(br).parts]
            if any(p in _CRITICAL_WS_DELETE_DIRS for p in rel_low):
                return True
            if cand_c.name.lower().split(":", 1)[0].rstrip(". ") in _CRITICAL_WS_DELETE_FILES:
                return True
    return False


def _is_out_of_ws_delete(seg_clean: str, project_root: Path, conv_id: Optional[str] = None) -> bool:
    verb, rest = _split_verb_rest(seg_clean)
    if not verb or verb not in _DELETE_VERBS:
        return False
    targets = [c.strip() for tok in rest if (c := _extract_delete_target_from_tok(tok, verb)) is not None and c.strip()]
    return (not targets) or any(_is_unsafe_delete_target(tgt, project_root, conv_id=conv_id) for tgt in targets)


def _is_critical_ws_delete(seg_clean: str, project_root: Path) -> bool:
    verb, rest = _split_verb_rest(seg_clean)
    if not verb or verb not in _DELETE_VERBS:
        return False
    targets = [c.strip() for tok in rest if (c := _extract_delete_target_from_tok(tok, verb)) is not None and c.strip()]
    return any(_is_critical_ws_delete_target(tgt, project_root) for tgt in targets)


def _is_out_of_ws_recursive_delete(seg_clean: str, project_root: Path, conv_id: Optional[str] = None) -> bool:
    return _is_out_of_ws_delete(seg_clean, project_root, conv_id=conv_id)


def _check_hard_deny_irreversible_seg(seg_clean: str, project_root: Path, conv_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Blocca comandi irreversibili (git push/config/remote/delete/alias, exfil, deploy, delete critici) prima di --shadow."""
    verb, rest = _split_verb_rest(seg_clean)
    if _is_turbo_git_cmd(verb, rest):
        return {"decision": "deny", "reason_code": "TURBO_GIT_DENIED", "reason": "Hard-deny blocks git push, branch -D/--delete --force, tag -d, update-ref -d, -c/config tampering, and remote add/set-url.", "hard_deny": True}
    if verb in _EXFIL_VERBS:
        return {"decision": "deny", "reason_code": "TURBO_EXFIL_DENIED", "reason": "Hard-deny blocks outbound network/exfil tools (curl/wget/iwr/irm/certutil/bitsadmin/gh/nc/sftp/rsync/aws/az/gsutil/nslookup).", "hard_deny": True}
    if _is_turbo_deploy_cmd(verb, rest):
        return {"decision": "deny", "reason_code": "TURBO_DEPLOY_DENIED", "reason": "Hard-deny blocks cloud/package deploy commands.", "hard_deny": True}
    if _is_out_of_ws_delete(seg_clean, project_root, conv_id=conv_id):
        return {"decision": "deny", "reason_code": "TURBO_OOW_DELETE_DENIED", "reason": "Hard-deny blocks out-of-workspace/system delete.", "hard_deny": True}
    if _is_critical_ws_delete(seg_clean, project_root):
        return {"decision": "deny", "reason_code": "TURBO_WS_DELETE_DENIED", "reason": "Hard-deny blocks deletion of critical workspace paths (scripts/, .agents/, nk_genome/, nk_tracking/).", "hard_deny": True}
    return None


def _check_turbo_seg_rules(seg_clean: str, project_root: Path) -> Optional[Dict[str, Any]]:
    verb, rest = _split_verb_rest(seg_clean)
    if _is_turbo_platform_cmd(verb, rest):
        return {"decision": "deny", "reason_code": "TURBO_PLATFORM_CMD_DENIED", "reason": "Arbitrary platform_runner.py --cmd is blocked; use --pytest-isolated or --help."}
    return None
