# -*- coding: utf-8 -*-
"""Guardia pure-stdlib (-S) per confidenzialita EX-06/holdout/.gemini, nk_hooks e policy Turbo."""

from __future__ import annotations

import os, re, tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from _internal.nk_hook_gate.core_env import _WORKSPACE_ROOT
from _internal.nk_hook_gate.path_safety import (_canonical_path, _cmd_mentions_protected_local_appdata, _is_protected_local_appdata_nk_path, _is_valid_staging_path, _resolve_effective_hub_root, _resolve_target_path)

_RO_PATH_KEYS = ("TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path", "file_path", "filePath", "SearchPath", "search_path", "searchPath", "SearchDirectory", "search_directory", "searchDirectory", "DirectoryPath", "directory_path", "directoryPath", "file", "target")
_RO_FILTER_KEYS, _RO_QUERY_KEYS = ("Includes", "includes", "Pattern", "pattern", "Glob", "glob"), ("Query", "query")
_QUERY_PATH_HINT_RE = re.compile(r"(?:[/\\]|~|%localappdata%|%userprofile%|\$env:|\.gemini/|holdout)", re.IGNORECASE)
_GEMINI_CONFIG_RE = re.compile(r"(?:^|[/~\\])\.gemini(?=$|[\s\"';|&)]|[/\\](?!antigravity[/\\]brain[/\\][^/\\\s\"';|&]+(?:[/\\]|$)))", re.IGNORECASE)
_HOLDOUT_PATH_RE = re.compile(r"(?:^|[\s\"'/\\,;()\[\]=])(?:oracle_holdout|tests[/\\]+holdout|tests_holdout_lock\.json|oracle_lock_holdout\.json)(?:$|[\s\"'/\\,;()\[\]])", re.IGNORECASE)
_ENV_EXPAND_RE = re.compile(r"%(USERPROFILE|LOCALAPPDATA|TEMP|TMP|WINDIR|SYSTEMROOT|PROGRAMFILES(?:\(X86\))?)%|\$\{?env:(USERPROFILE|LOCALAPPDATA|TEMP|TMP|WINDIR|SYSTEMROOT|PROGRAMFILES(?:\(X86\))?)\}?|\$HOME\b", re.IGNORECASE)
_SYSTEM_WIN_TOP_DIRS, _DEPLOY_VERBS = frozenset(("windows", "program files", "program files (x86)")), frozenset(("gcloud",))
_EXFIL_VERBS = frozenset(("curl", "wget", "iwr", "irm", "invoke-webrequest", "invoke-restmethod", "start-bitstransfer", "certutil", "bitsadmin"))
_GIT_VAL_FLAGS, _CMD_DELETE_VERBS = frozenset(("-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--exec-path")), frozenset(("del", "erase", "rd", "rmdir"))
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_FILTER_SENSITIVE_HINTS = ("oracle_holdout", "tests/holdout", "holdout", ".gemini", "nk_holdout", "nk_hub", "localappdata", "tests_holdout_lock", "oracle_lock_holdout")


def _strip_quotes(raw_s: str) -> str:
    return raw_s.strip()[1:-1].strip() if len(s := raw_s.strip()) >= 2 and s[0] == s[-1] and s[0] in ("'", '"') else s


def _is_active_conv_id(conv_id: Optional[str]) -> bool:
    return bool(conv_id and not conv_id.startswith("default_"))


def _lookup_home_or_la(key: str) -> str:
    if key == "LOCALAPPDATA":
        return os.environ.get("LOCALAPPDATA") or str(Path(os.path.expanduser("~")) / "AppData" / "Local")
    return os.environ.get("USERPROFILE") or os.environ.get("HOME") or os.path.expanduser("~")


def _lookup_env_placeholder(key: str) -> str:
    if key in ("USERPROFILE", "HOME", "LOCALAPPDATA"):
        return _lookup_home_or_la(key)
    if key in ("WINDIR", "SYSTEMROOT"):
        return os.environ.get(key) or os.environ.get("SystemRoot") or r"C:\Windows"
    if key.startswith("PROGRAMFILES"):
        return os.environ.get(key) or (r"C:\Program Files (x86)" if "X86" in key else r"C:\Program Files")
    return os.environ.get(key) or tempfile.gettempdir()


def _expand_sensitive_path(raw_s: str) -> str:
    """Espande ~, %USERPROFILE%, %LOCALAPPDATA%, %WINDIR%, %PROGRAMFILES% e %TEMP%/%TMP%."""
    cleaned = _strip_quotes(raw_s)
    if cleaned == "~" or cleaned.startswith(("~/", "~\\")):
        cleaned = os.path.expanduser("~") + cleaned[1:]
    return _ENV_EXPAND_RE.sub(lambda m: _lookup_env_placeholder((m.group(1) or m.group(2) or "HOME").upper()), cleaned)


def _home_brain_root() -> Path:
    return _canonical_path(Path(_lookup_env_placeholder("HOME")) / ".gemini" / "antigravity" / "brain")


def _is_brain_subpath_denied(sub_parts: List[str], under_home: bool, conv_id: Optional[str]) -> bool:
    if not under_home:
        return True
    return (not _is_active_conv_id(conv_id) or sub_parts[2] != conv_id.lower()) if conv_id is not None else False


def _is_gemini_config_cand(cand: Path, conv_id: Optional[str] = None) -> bool:
    parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    if ".gemini" not in parts_low:
        return False
    sub_parts = parts_low[parts_low.index(".gemini") + 1 :]
    cand_c, home_gem = _canonical_path(cand), _canonical_path(Path(_lookup_env_placeholder("HOME")) / ".gemini")
    under_home = cand_c == home_gem or home_gem in cand_c.parents
    if sub_parts[:2] == ["antigravity", "brain"] and len(sub_parts) >= 3 and sub_parts[2]:
        return _is_brain_subpath_denied(sub_parts, under_home, conv_id)
    return True


def _is_sensitive_parent_dir(cand: Path, parts_low: List[str]) -> bool:
    if (parts_low and parts_low[-1] == "nk_tracking") or (len(parts_low) >= 2 and parts_low[-2:] == ["appdata", "local"]):
        return True
    return _canonical_path(cand) in (_canonical_path(_lookup_env_placeholder("HOME")), _canonical_path(_lookup_env_placeholder("LOCALAPPDATA")))


def _is_holdout_cand_parts(cand: Path, parts_low: List[str]) -> bool:
    name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")
    if "oracle_holdout" in parts_low or name_low in ("tests_holdout_lock.json", "oracle_lock_holdout.json"):
        return True
    return any(parts_low[i] == "tests" and parts_low[i + 1] == "holdout" for i in range(len(parts_low) - 1))


def is_sensitive_read_target(raw_path: str, project_root: Path, conv_id: Optional[str] = None) -> bool:
    """True per EX-06, oracle_holdout/tests/holdout, dir padre sensibili o ~/.gemini fuori brain/<conv_id>/."""
    if not (raw_s := _strip_quotes(str(raw_path or ""))):
        return False
    norm = raw_s.replace("\\", "/")
    if _cmd_mentions_protected_local_appdata(raw_s) or _GEMINI_CONFIG_RE.search(norm) or _HOLDOUT_PATH_RE.search(norm):
        return True
    cand = _resolve_target_path(_expand_sensitive_path(raw_s), project_root)
    if _is_protected_local_appdata_nk_path(cand) or _is_gemini_config_cand(cand, conv_id=conv_id):
        return True
    parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    return _is_sensitive_parent_dir(cand, parts_low) or _is_holdout_cand_parts(cand, parts_low)


def _append_str_or_list(args: Dict[str, Any], keys: tuple[str, ...], dest: List[str]) -> None:
    for k in keys:
        val = args.get(k)
        if isinstance(val, str) and val.strip():
            dest.append(val)
        elif isinstance(val, list):
            dest.extend(str(x) for x in val if isinstance(x, str) and x.strip())


def _collect_ro_candidates(args: Dict[str, Any]) -> tuple[List[str], List[str]]:
    cands, filters = [], []
    _append_str_or_list(args, _RO_PATH_KEYS, cands)
    _append_str_or_list(args, _RO_FILTER_KEYS, filters)
    for k in _RO_QUERY_KEYS:
        if isinstance(qval := args.get(k), str) and qval.strip() and _QUERY_PATH_HINT_RE.search(qval):
            cands.append(qval)
    return cands, filters


def check_readonly_tool_confidentiality(tool_name: str, args: Dict[str, Any], project_root: Path, conv_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Blocca letture su target EX-06, holdout, dir padre o ~/.gemini fuori brain/<conv_id>/."""
    _ = tool_name
    if not isinstance(args, dict):
        return None
    cands, filters = _collect_ro_candidates(args)
    if any(is_sensitive_read_target(item, project_root, conv_id=conv_id) for item in cands):
        return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Read access to protected EX-06, holdout, or ~/.gemini config target is denied."}
    for flt in filters:
        flt_low = flt.replace("\\", "/").lower()
        if any(h in flt_low for h in _FILTER_SENSITIVE_HINTS) or is_sensitive_read_target(flt, project_root, conv_id=conv_id):
            return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Filter/pattern targeting protected EX-06, holdout, or ~/.gemini target is denied."}
    return None


def is_nk_hooks_write_target(cand: Path) -> bool:
    """True se cand punta alla directory di stato protetta nk_hooks."""
    cand_c = _canonical_path(cand)
    if any(p.lower().rstrip(". ") == "nk_hooks" for p in (*cand.parts, *cand_c.parts)):
        return True
    if env_hooks := os.environ.get("NK_HOOKS_TEMP_DIR", "").strip():
        h_canon = _canonical_path(env_hooks)
        return cand_c == h_canon or h_canon in cand_c.parents
    return False


def _is_always_denied_external_path(cand_c: Path, conv_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    parts_low = [p.lower().rstrip(". ") for p in cand_c.parts]
    if is_nk_hooks_write_target(cand_c):
        return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Direct write to nk_hooks state directory is forbidden."}
    is_brain_sub = _home_brain_root() in cand_c.parents
    if (not is_brain_sub and _is_gemini_config_cand(cand_c, conv_id=conv_id)) or any(seg in parts_low for seg in (".ssh", ".aws")):
        return {"decision": "deny", "reason_code": "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", "reason": "Direct write to ~/.gemini config, ~/.ssh, or ~/.aws is forbidden."}
    if len(parts_low) >= 2 and parts_low[1] in _SYSTEM_WIN_TOP_DIRS:
        return {"decision": "deny", "reason_code": "PROTECTED_SYSTEM_OR_CONFIG_WRITE_DENIED", "reason": "Direct write to Windows/ or Program Files/ is forbidden."}
    return None


def _check_home_brain_write(cand_c: Path, conv_id: str) -> tuple[bool, Optional[Dict[str, Any]]]:
    brain_root = _home_brain_root()
    if cand_c != brain_root and brain_root not in cand_c.parents:
        return False, None
    rel_parts = cand_c.relative_to(brain_root).parts if cand_c != brain_root else ()
    if _is_active_conv_id(conv_id) and rel_parts and rel_parts[0].lower() == conv_id.lower():
        return True, None
    return True, {"decision": "deny", "reason_code": "BRAIN_CONV_MISMATCH", "reason": f"External write to another conversation brain directory is denied ({conv_id!r})."}


def is_out_of_workspace_write_denied(cand: Path, project_root: Path, conv_id: str, strict_external: bool) -> Optional[Dict[str, Any]]:
    """Blocca scritture sistema/config sempre e confina i path esterni quando strict_external=True."""
    cand_c = _canonical_path(cand)
    if always_den := _is_always_denied_external_path(cand_c, conv_id=conv_id):
        return always_den
    if not strict_external:
        return None
    in_brain, brain_den = _check_home_brain_write(cand_c, conv_id)
    if in_brain:
        return brain_den
    if _is_temp_or_workspace_path(cand_c, project_root):
        return None
    return {"decision": "deny", "reason_code": "EXTERNAL_WRITE_DENIED", "reason": "Strict external write policy denies writes outside workspace, %TEMP%, brain/<conv_id>/, or Locale/*/.staging/."}


def _is_temp_or_workspace_path(cand_c: Path, project_root: Path) -> bool:
    from _internal.nk_hook_gate.target_classifier_helpers import _is_temp_root_path
    base_roots = (_resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT))
    return _is_temp_root_path(cand_c) or _is_valid_staging_path(cand_c, project_root) or any(cand_c == br or br in cand_c.parents for br in base_roots)


def _split_verb_rest(seg_clean: str) -> tuple[str, List[str]]:
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _tokenize_shell_tokens
    words, idx = [u for _, u, _ in (_tokenize_shell_tokens(seg_clean) or [])], 0
    while idx < len(words) and (words[idx] in ("&", "(", "env") or _ENV_ASSIGN_RE.match(words[idx])):
        idx += 1
    if idx >= len(words):
        return "", []
    verb = _norm_cmd_verb(words[idx])
    return (verb[:-4] if verb.endswith((".cmd", ".bat")) else verb), words[idx + 1 :]


def _find_git_subcmd(rest: List[str]) -> tuple[str, List[str]]:
    idx = 0
    while idx < len(rest):
        tok_low = rest[idx].lower()
        if tok_low in _GIT_VAL_FLAGS and idx + 1 < len(rest):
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


def _is_turbo_git_sub(sub: str, sub_rest: List[str], sub_flags: List[str], sub_flags_low: set[str]) -> bool:
    if sub == "branch":
        return _is_blocked_git_branch(sub_flags, sub_flags_low)
    if sub == "tag":
        return ("--delete" in sub_flags_low) or _has_short_flag(sub_flags, "d")
    if sub == "remote":
        return next((w.lower() for w in sub_rest if not w.startswith("-")), "") == "set-url"
    return sub == "config" and "--global" in sub_flags_low


def _is_turbo_git_cmd(verb: str, rest: List[str]) -> bool:
    if verb != "git":
        return False
    sub, sub_rest = _find_git_subcmd(rest)
    if not sub:
        return False
    if sub == "push":
        return True
    sub_flags = [w for w in sub_rest if w.startswith("-")]
    return _is_turbo_git_sub(sub, sub_rest, sub_flags, {w.lower() for w in sub_flags})


def _is_turbo_deploy_cmd(verb: str, rest: List[str]) -> bool:
    first_arg = next((w.lower() for w in rest if not w.startswith("-")), "")
    return verb in _DEPLOY_VERBS or (verb in ("firebase", "wrangler", "cf") and first_arg == "deploy") or (verb == "npm" and first_arg == "publish")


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


def _is_unsafe_delete_target(tgt: str, project_root: Path) -> bool:
    expanded = _expand_sensitive_path(tgt)
    if tgt in ("/", "~", "\\") or "%" in expanded or "$" in expanded:
        return True
    cand_c = _resolve_target_path(expanded, project_root)
    return _is_always_denied_external_path(cand_c) is not None or not _is_temp_or_workspace_path(cand_c, project_root)


def _is_out_of_ws_recursive_delete(seg_clean: str, project_root: Path) -> bool:
    verb, rest = _split_verb_rest(seg_clean)
    if not verb or not _is_recursive_delete_cmd(verb, [w.lower() for w in rest]):
        return False
    targets = [c.strip() for tok in rest if (c := _extract_delete_target_from_tok(tok, verb)) is not None and c.strip()]
    return (not targets) or any(_is_unsafe_delete_target(tgt, project_root) for tgt in targets)


def _check_turbo_seg_rules(seg_clean: str, project_root: Path) -> Optional[Dict[str, Any]]:
    verb, rest = _split_verb_rest(seg_clean)
    if _is_turbo_git_cmd(verb, rest):
        return {"decision": "deny", "reason_code": "TURBO_GIT_DENIED", "reason": "Turbo policy blocks git push, branch -D/--delete --force, tag -d, remote set-url, and config --global."}
    if verb in _EXFIL_VERBS:
        return {"decision": "deny", "reason_code": "TURBO_EXFIL_DENIED", "reason": "Turbo policy blocks outbound network/exfil tools (curl/wget/iwr/irm/certutil/bitsadmin)."}
    if _is_turbo_deploy_cmd(verb, rest):
        return {"decision": "deny", "reason_code": "TURBO_DEPLOY_DENIED", "reason": "Turbo policy blocks cloud/package deploy commands."}
    if _is_turbo_platform_cmd(verb, rest):
        return {"decision": "deny", "reason_code": "TURBO_PLATFORM_CMD_DENIED", "reason": "Arbitrary platform_runner.py --cmd is blocked; use --pytest-isolated or --help."}
    if _is_out_of_ws_recursive_delete(seg_clean, project_root):
        return {"decision": "deny", "reason_code": "TURBO_OOW_DELETE_DENIED", "reason": "Out-of-workspace recursive/system delete is blocked."}
    return None


def _eval_shell_seg_policy(seg_clean: str, project_root: Path, policy_mode: str, log_shadow_fn: Any, resolve_cid_fn: Any) -> Optional[Dict[str, Any]]:
    norm = seg_clean.replace("\\", "/")
    if _cmd_mentions_protected_local_appdata(seg_clean) or _HOLDOUT_PATH_RE.search(norm) or _GEMINI_CONFIG_RE.search(norm):
        return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Shell access to EX-06, holdout, or ~/.gemini config target is denied."}
    if policy_mode != "off" and (turbo_den := _check_turbo_seg_rules(seg_clean, project_root)):
        if policy_mode == "shadow":
            log_shadow_fn(resolve_cid_fn(None, {}), "turbo-policy", "PreToolUse", turbo_den)
            return None
        return turbo_den
    return None


def check_shell_confidentiality_and_turbo(cmd_deobf: str, project_root: Path) -> Optional[Dict[str, Any]]:
    """Applica confidenzialita read/shell (sempre attiva) e blocchi Turbo secondo NK_POLICY_MODE."""
    if not cmd_deobf or not cmd_deobf.strip():
        return None
    from _internal.nk_hook_gate.json_io import _log_shadow_decision, _resolve_conv_id
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments, _unwrap_shell_subcommands
    from _internal.nk_hook_gate.shell_redaction import _mask_balanced_prompt_payloads
    from _internal.nk_hook_gate.shell_search_mask import _strip_readonly_search_patterns

    policy_mode = os.environ.get("NK_POLICY_MODE", "enforce").strip().lower() or "enforce"
    for cand in (cmd_deobf, *_unwrap_shell_subcommands(cmd_deobf)):
        for seg in _split_shell_segments(cand) or [cand]:
            seg_clean = _strip_readonly_search_patterns(_mask_balanced_prompt_payloads(cmd_deobf, seg))
            if den := _eval_shell_seg_policy(seg_clean, project_root, policy_mode, _log_shadow_decision, _resolve_conv_id):
                return den
    return None
