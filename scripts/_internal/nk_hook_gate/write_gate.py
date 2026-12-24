"""Ancora di sicurezza primaria _handle_write_gate per PreToolUse (EX-06, %TEMP% git, target non-redirezione)."""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path as _RuntimePath
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from _internal.nk_hook_gate import _READ_ONLY_TOOLS_SET, is_leaf_subagent_payload
from _internal.nk_hook_gate.constants import (
    _PROTECTED_PROJECT_SEGMENTS, _UNSTAGE_CODE_DIR_CMD_RE,
    _WORKSPACE_ROOT, has_win32_2pc_promote_tokens, pre_command_gate,  # noqa: F401
)
from _internal.nk_hook_gate.json_io import _extract_args_dict, _extract_first_section, _extract_historical_headers, _extract_tool_identity, _has_unsafe_readonly_args
from _internal.nk_hook_gate.path_safety import (
    _canonical_path, _cmd_mentions_external_project,
    _deny_leaf_cabina_write, _deny_local_appdata_nk, _deny_online_readonly,
    _is_any_cabina_path, _is_cabina_data_subpath, _is_cabina_workspace_root, _is_nk_proget_locale_target, _is_nk_proget_online_target,
    _is_nt_device_namespace, _is_protected_local_appdata_nk_path, _is_valid_staging_path,
    _is_whitelisted_outside_staging, _resolve_effective_hub_root, _resolve_target_path, _sanitize_staged_tokens_in_cmd,
)
from _internal.nk_hook_gate.target_classifier import _classify_protected_target, _is_safe_temp_git_segment, _strip_verified_inline_py_c
from _internal.nk_hook_gate.write_gate_targets import (  # noqa: F401
    _ASSIGNED_LITERAL_RE, _BARE_PROTECTED_NAMES, _CABINA_SAFE_KV_SKIP_FLAGS, _CABINA_SAFE_SWITCH_FLAGS,
    _CALL_PATH_TOKEN_RE, _DOTNET_IO_TYPE_NAMES, _DOTNET_SHORT_MEMBERS, _DOTNET_SHORT_TYPES,
    _NESTED_WRITE_LIST_KEYS, _PATH_FLAG_MIN_PREFIXES, _PATH_PREFIX_FLAG_NAMES, _PS_COPY_LIKE_SHUTIL,
    _PS_FLAG_KV_RE, _QUOTED_NOSPACE_LITERAL_RE, _REDIR_OP_TOKENS, _SC_AC_VERBS, _VALUE_NEXT_FLAGS,
    _allowed_py_script_idx, _classify_non_redirection_write_targets, _collect_call_expr_targets,
    _collect_seg_write_targets, _extract_candidate_write_targets, _extract_effective_kv_target,
    _extract_path_prefix_arg, _handle_non_inline_flag, _is_bare_cmd_verb_tok, _is_bare_path_flag,
    _is_bare_write_target, _is_non_path_write_tok, _is_path_flag_name, _iter_safe_non_inline_tokens,
    _looks_like_write_path_candidate, _seg_has_non_ro_write_activity, _seg_strict_cabina,
    _should_skip_sc_ac_val, _step_non_inline_tok,
)

if TYPE_CHECKING:
    from pathlib import Path
else:
    Path = Any

if False:  # pragma: no cover: specchio statico export lazy per ast_guard_validator
    from _internal.nk_hook_gate.turbo_policy_guard import (
        _HARD_DENY_CTX, _is_safe_ro_external_cmd, check_readonly_tool_confidentiality,
        is_nk_hooks_write_target, is_out_of_workspace_write_denied,
    )

_LAZY_WG_EXPORTS: Dict[str, str] = {
    "_HARD_DENY_CTX": "_internal.nk_hook_gate.turbo_policy_guard",
    "_is_safe_ro_external_cmd": "_internal.nk_hook_gate.turbo_policy_guard",
    "check_readonly_tool_confidentiality": "_internal.nk_hook_gate.turbo_policy_guard",
    "is_nk_hooks_write_target": "_internal.nk_hook_gate.turbo_policy_guard",
    "is_out_of_workspace_write_denied": "_internal.nk_hook_gate.turbo_policy_guard",
}


def __getattr__(name: str) -> Any:
    if mod_path := _LAZY_WG_EXPORTS.get(name):
        val = getattr(importlib.import_module(mod_path), name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_RESOURCE_MCP_ROUTED_KEYS = ("ServerName", "server_name", "serverName", "Uri", "uri")
_TARGET_KEYS = ("TargetFile", "target_file", "Path", "path", "file_path", "filePath", "AbsolutePath", "absolute_path", "NotebookPath", "notebook_path", "file", "target")
_CMD_KEYS = ("CommandLine", "command_line", "command", "cmd")
_CONTENT_KEYS = ("Content", "content", "CodeContent", "code_content", "Replacement", "replacement", "ReplacementContent", "replacement_content", "new_string", "new_str")
_CHUNK_TARGET_KEYS, _CHUNK_REP_KEYS, _SINGLE_REP_KEYS = ("TargetContent", "Target", "old_string", "old_str"), ("ReplacementContent", "Replacement", "new_string", "new_str"), ("Replacement", "ReplacementContent", "new_string", "new_str")
_PROMOTE_VALUE_FLAGS = ("--milestone", "--staging-dir", "--override-reason", "--governance-token", "--sandbox-report", "--lane-id", "--parent-lane", "--base-seq")
_WORKER_FENCE_CLI_RE = re.compile(r"(?:^|[\s\"'/\\=:,;(])(?:nk_worker_fence|worker_fence_state|worker_fence_helpers|issue_worker_fence|revoke_worker_fence|fence-issue|fence-revoke)(?:\.py)?(?=$|[\s\"';|&),:])", re.IGNORECASE)
_WORKER_FENCE_JOINED_RE = re.compile(r"(?:nk_worker_fence|worker_fence_state|worker_fence_helpers|issue_worker_fence|revoke_worker_fence|fence-issue|fence-revoke)", re.IGNORECASE)
_WF_BAD_PY_FLAGS = frozenset(("-c", "-m", "-e", "-enc", "-encodedcommand", "-command"))
_WORKER_FENCE_RO_VERBS = frozenset(("get-filehash", "get-content", "gc", "cat", "type", "select-string", "sls", "findstr", "rg", "grep", "get-item", "gi", "get-childitem", "gci", "dir", "ls", "test-path", "sha256sum", "shasum"))
_WF_RO_GIT_SUBS = frozenset(("diff", "show", "status", "log", "blame", "ls-files", "grep", "cat-file", "rev-parse"))
_WF_BAD_GIT_FLAGS = ("--ext-diff", "--textconv", "--output", "--exec", "core.pager", "core.fsmonitor", "core.sshcommand", "diff.external")
_WORKER_FENCE_DENY_RES: Dict[str, Any] = {"decision": "deny", "reason_code": "WORKER_FENCE_CLI_DENIED", "reason": "Direct LLM invocation of nk_worker_fence fence-issue/fence-revoke is forbidden."}
_LEAF_CABINA_DENY_RES: Dict[str, Any] = {"decision": "deny", "reason_code": "LEAF_CABINA_WRITE_DENIED", "reason": "Leaf subagents cannot write to NK_Cabina/*; control-plane mutations belong to top-level orchestrator."}
_PY_EXEC_VERBS = frozenset(("python", "python3", "py", "pythonw", "pyw", "python3w"))
_D4_SAFE_ENV_NAMES = frozenset((".env.example", ".env.template", ".env.sample"))
_D4_SECRET_DIR_PARTS = frozenset((".ssh", ".aws", ".gnupg", "nk_secret"))
_D4_SECRET_NAMES = frozenset(("id_rsa", "id_ed25519", "credentials.json"))
_LEAF_ALT_CD_RE = re.compile(r"(?:^|\s)(?:-WorkingDirectory|--chdir|env\s+-C)(?:\s+|=|:)[\"']?([^\"'\s;|&\)]+)", re.IGNORECASE)


def _first_nonempty_str(args: Dict[str, Any], keys: Tuple[str, ...]) -> str:
    for key in keys:
        if val := args.get(key):
            return str(val)
    return ""


def _first_present_arg(args: Dict[str, Any], keys: Tuple[str, ...], fallback: Any = "") -> Any:
    for key in keys:
        if key in args:
            val = args.get(key)
            return "" if val is None else val
    return fallback


def _extract_promote_root_candidates(words: List[str], project_root: Path) -> List[_RuntimePath]:
    """Estrae le root candidate da CLI --root/--repo-root evitando spoofing di valori di flag."""
    explicit_roots: List[_RuntimePath] = []
    idx, n_words = 0, len(words)
    while 0 <= idx < n_words:
        clean_tok = words[idx]
        if clean_tok in _PROMOTE_VALUE_FLAGS:
            idx += 2
            continue
        if clean_tok in ("--root", "--repo-root") and idx + 1 < n_words:
            explicit_roots.append(_canonical_path(_resolve_target_path(words[idx + 1], project_root)))
            idx += 2
            continue
        if clean_tok.startswith(("--root=", "--repo-root=")):
            explicit_roots.append(_canonical_path(_resolve_target_path(clean_tok.split("=", 1)[1], project_root)))
        idx += 1
    if explicit_roots:
        return list(dict.fromkeys(explicit_roots))
    return list(dict.fromkeys([_resolve_effective_hub_root(project_root), _canonical_path(project_root)]))


def _is_wf_ro_git(low: List[str]) -> bool:
    bad_pfx = ("--ext-d", "--textc", "--outp", "--exec", "--open-files-in-p", "--git-dir", "--work-tree")
    i = 0
    while i < len(low):
        tok = low[i]
        if tok == "-c" or (tok.startswith("-c") and len(tok) > 2) or tok.startswith(bad_pfx) or any(bad in tok for bad in _WF_BAD_GIT_FLAGS):
            return False
        if tok.startswith("--"):
            i += 1
            continue
        return tok in _WF_RO_GIT_SUBS and not any(w.startswith(bad_pfx) or any(bad in w for bad in _WF_BAD_GIT_FLAGS) for w in low[i + 1 :])
    return False


def _is_wf_ro_linter(verb: str, low: List[str]) -> bool:
    if verb == "ruff":
        return bool(low) and low[0] == "check" and not any(w in ("--fix", "--unsafe-fixes", "--config", "-c", "-o", "--output-file") or w.startswith(("--config=", "-c=", "--output-file=")) for w in low[1:])
    if verb == "mypy":
        return not any(w in ("--config-file", "--python-executable", "--cache-dir", "--junit-xml") or w.startswith(("--config-file=", "--python-executable=", "--junit-xml=")) or w.endswith("-report") or "-report=" in w for w in low)
    return verb == "bandit" and not any(w in ("-o", "--output", "-c", "--configfile", "--ini") or w.startswith(("--output=", "--configfile=", "--ini=")) for w in low)


def _is_wf_canonical_script(script_arg: str, rel_suffix: str, project_root: Optional[Path] = None) -> bool:
    norm = script_arg.replace("\\", "/")
    if ".." in norm.split("/"):
        return False
    if norm == rel_suffix:
        return True
    p = _RuntimePath(script_arg)
    if not p.is_absolute():
        return False
    pr = p.resolve(strict=False)
    roots = [r for r in (_resolve_effective_hub_root(project_root) if project_root else None, _canonical_path(project_root) if project_root else None, _canonical_path(_WORKSPACE_ROOT) / "NK_Hub") if r is not None]
    return any(pr == (r / rel_suffix).resolve(strict=False) for r in roots)


def _is_ro_worker_fence_seg(seg: str, project_root: Optional[Path] = None) -> bool:
    from _internal.nk_hook_gate.shell_parser import _tokenize_shell_tokens
    from _internal.nk_hook_gate.shell_ps_posix import _norm_cmd_verb
    if any(ch in seg for ch in (">", "(", "+", "$", "`", "%", "^")) or not (toks := _tokenize_shell_tokens(seg)):
        return False
    words = [u for _, u, _ in toks]
    if not words or words[0] == "&":
        return False
    verb, low = _norm_cmd_verb(words[0]), [w.lower() for w in words[1:]]
    if verb == "rg" and any(w in ("--pre", "--hostname-bin") or w.startswith(("--pre=", "--hostname-bin=")) for w in low):
        return False
    if verb in _WORKER_FENCE_RO_VERBS:
        return True
    if verb == "git":
        return _is_wf_ro_git(low)
    if verb in ("ruff", "mypy", "bandit"):
        return _is_wf_ro_linter(verb, low)
    if verb not in _PY_EXEC_VERBS or any(a in _WF_BAD_PY_FLAGS for a in low):
        return False
    pos: List[str] = []
    k = 0
    while k < len(low):
        if low[k] in ("-b", "-u", "-i", "-s", "-e"):
            k += 1
            continue
        if low[k] in ("-x", "-w") and k + 1 < len(low):
            k += 2
            continue
        pos = low[k:]
        break
    if not pos:
        return False
    if _is_wf_canonical_script(pos[0], "scripts/nk_verify_engine.py", project_root):
        return ("--run-deterministic" in pos[1:] or "--doctor" in pos[1:]) and "--run-prover" not in pos[1:]
    if _is_wf_canonical_script(pos[0], "scripts/ast_guard_validator.py", project_root):
        return not any(f.startswith(("--output", "--snapshot-out")) for f in pos[1:])
    if len(pos) < 2 or not _is_wf_canonical_script(pos[0], "scripts/nk_worker_fence.py", project_root):
        return False
    if pos[1] in ("-h", "--help"):
        return len(pos) == 2
    return pos[1] == "fence-status" and (pos[2:] == [] or (len(pos[2:]) == 2 and pos[2] == "--root" and bool(pos[3])))


def _check_worker_fence_cli_deny(cmd_deobf: str, project_root: Optional[Path] = None) -> Dict[str, Any]:
    """Blocca invocazioni shell LLM dirette o offuscate di nk_worker_fence e moduli interni."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments, _unwrap_shell_subcommands
    for cand in (cmd_deobf, *_unwrap_shell_subcommands(cmd_deobf)):
        decaret = cand.replace("^", "")
        segs = _split_shell_segments(decaret) or [decaret]
        for seg in segs:
            if (_WORKER_FENCE_CLI_RE.search(seg) or _WORKER_FENCE_JOINED_RE.search(re.sub(r"['\"+\s^]", "", seg))) and not _is_ro_worker_fence_seg(seg, project_root):
                return dict(_WORKER_FENCE_DENY_RES)
        flat = re.sub(r"(?:\$\{?(?:[A-Za-z0-9_]+:)?[A-Za-z0-9_]+\}?\s*=)|\bset\s+[\"']?[A-Za-z0-9_]+\s*=|\b[A-Za-z_][A-Za-z0-9_]*\s*=|['\"+\s^;&{}]", "", decaret, flags=re.IGNORECASE)
        if _WORKER_FENCE_JOINED_RE.search(flat) and not all(_is_ro_worker_fence_seg(s, project_root) or not re.search(r"worker|fence|revoke|issue", s, re.IGNORECASE) for s in segs):
            return dict(_WORKER_FENCE_DENY_RES)
    return {}


def _seg_executes_cabina_script(seg: str, cur_dir: Path, project_root: Path) -> bool:
    from _internal.nk_hook_gate import _advance_inline_py_idx, _is_py_inline_verb
    from _internal.nk_hook_gate.shell_parser import _tokenize_shell_tokens
    if not (toks := _tokenize_shell_tokens(seg)):
        return False
    words = [u for _, u, _ in toks]
    idx = _advance_inline_py_idx(words)
    if idx >= len(words):
        return False
    cands = words[idx + 1 :] if _is_py_inline_verb(words[idx]) else [words[idx]]
    for tok in cands:
        low = tok.replace("\\", "/").lower()
        if low.endswith((".py", ".ps1", ".bat", ".cmd")) and ("nk_cabina" in low or _is_any_cabina_path(_resolve_target_path(tok, cur_dir), project_root)):
            return True
    return False


def _check_leaf_shell_cabina_write(cmd: str, project_root: Path, conv_id: str, *, is_leaf: bool = False) -> Dict[str, Any]:
    """Blocca scritture shell, git non-RO o script su NK_Cabina/* solo per sub-agenti foglia."""
    if not is_leaf:
        return {}
    from _internal.nk_hook_gate.constants import _CD_SHELL_VERBS, extract_cd_target
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _split_shell_segments, _tokenize_shell_tokens, _unwrap_shell_subcommands
    from _internal.nk_hook_gate.shell_write_detector import _has_cmd_write_indicator
    from _internal.nk_hook_gate.target_classifier import _CD_INLINE_PREFIXES, _CD_SKIP_FLAGS
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_git_seg, _split_verb_rest
    base_dir = _resolve_target_path(alt_m.group(1), project_root) if (alt_m := _LEAF_ALT_CD_RE.search(cmd)) else project_root
    for cand in (cmd, *_unwrap_shell_subcommands(cmd)):
        cur_dir = base_dir
        for seg in _split_shell_segments(cand) or [cand]:
            if (toks := _tokenize_shell_tokens(seg)) and (cd_arg := extract_cd_target(toks, _norm_cmd_verb, _CD_SHELL_VERBS, _CD_SKIP_FLAGS, _CD_INLINE_PREFIXES)):
                cur_dir = _resolve_target_path(cd_arg, cur_dir)
            for t_cand in _extract_candidate_write_targets(seg, cur_dir):
                if den := _deny_leaf_cabina_write(_resolve_target_path(t_cand, cur_dir), cur_dir, is_leaf=True):
                    return den
            touches_cab = "nk_cabina" in seg.replace("\\", "/").lower() or _is_any_cabina_path(cur_dir, project_root)
            v_cab, r_cab = _split_verb_rest(seg) if touches_cab else ("", [])
            if touches_cab and ((v_cab == "git" and not _is_safe_ro_git_seg(r_cab)) or _has_cmd_write_indicator(seg, cur_dir, conv_id=conv_id, check_temp_scripts=False) or _seg_executes_cabina_script(seg, cur_dir, project_root)):
                return dict(_LEAF_CABINA_DENY_RES)
    return {}


def _is_pure_consolidate_merge_only_cmd(cmd_deobf: str) -> bool:
    _ = cmd_deobf
    return False


def _suppress_merge_only_cli_trigger(cmd_deobf: str, masked_low: str, has_cli: bool, has_inline: bool) -> bool:
    if has_cli and not has_inline and "--merge-only" in masked_low and _is_pure_consolidate_merge_only_cmd(cmd_deobf):
        return False
    return has_cli


def _has_promote_trigger(cmd_deobf: str, cmd_low: str) -> Tuple[bool, bool]:
    from _internal.nk_hook_gate.shell_redaction import _mask_balanced_prompt_payloads

    _ = cmd_low
    masked_low = _mask_balanced_prompt_payloads(cmd_deobf, cmd_deobf).replace("\\", "/").lower()
    has_cli = "win32_2pc_engine" in masked_low and any(fl in masked_low for fl in ("--promote-staging", "--commit-train", "--consolidate-sublanes", "--broker-promote-stdin"))
    has_mcp = False
    has_inline = has_mcp or any(
        fn in masked_low
        for fn in (
            "promote_staging_to_production", "run_commit_train_promote", "consolidate_sublanes_and_promote",
            "append_commit_train_entry", "consolidate_post_commit", "close_active_tensor_session_post_commit",
            "materialize_changelog_fragments", "release_lane", "update_baseline_metrics",
        )
    )
    return _suppress_merge_only_cli_trigger(cmd_deobf, masked_low, has_cli, has_inline), has_inline


def _verify_direct_promote_cmd(cmd_deobf: str, cmd_low: str, project_root: Path, has_inline: bool, conv_id: str) -> Dict[str, Any]:
    _ = cmd_deobf, project_root, has_inline, conv_id
    if "win32_2pc_engine" in cmd_low and "--broker-promote-stdin" in cmd_low:
        return {"decision": "deny", "reason_code": "BROKER_PROMOTE_STDIN_FORBIDDEN", "reason": "Direct agent shell execution of --broker-promote-stdin is forbidden."}
    return {}


def _check_tensor_session_promote_gate(cmd_deobf: str, cmd_low: str, project_root: Path, conv_id: str = "", mcp_tool: str = "", mcp_args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    _ = mcp_tool, mcp_args
    has_cli, has_inline = _has_promote_trigger(cmd_deobf, cmd_low)
    return _verify_direct_promote_cmd(cmd_deobf, cmd_low, project_root, has_inline, conv_id) if (has_cli or has_inline) else {}


def _simulate_patch_notes_chunks(old_txt: str, chunks: List[Any]) -> str:
    sim_txt = old_txt
    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        t_c = _first_nonempty_str(chunk, _CHUNK_TARGET_KEYS).replace("\r\n", "\n").strip()
        r_c = str(_first_present_arg(chunk, _CHUNK_REP_KEYS, "")).replace("\r\n", "\n")
        if t_c and t_c in sim_txt:
            sim_txt = sim_txt.replace(t_c, r_c)
        elif not t_c:
            sim_txt = r_c
    return sim_txt


def _simulate_patch_notes_edit(old_txt: str, args: Dict[str, Any], chunks: List[Any], new_content: str) -> str:
    norm_new = str(new_content or "").replace("\r\n", "\n")
    if chunks:
        return _simulate_patch_notes_chunks(old_txt, chunks)
    if any(args.get(k) for k in _CHUNK_TARGET_KEYS):
        tgt_s = _first_nonempty_str(args, _CHUNK_TARGET_KEYS).replace("\r\n", "\n")
        rep_s = str(_first_present_arg(args, _SINGLE_REP_KEYS, norm_new)).replace("\r\n", "\n")
        return old_txt.replace(tgt_s, rep_s) if (tgt_s and tgt_s in old_txt) else rep_s
    return norm_new


def _check_patch_notes_prepend(cand: Path, args: Dict[str, Any], chunks: List[Any], new_content: str) -> Dict[str, Any]:
    """Verifica che le modifiche a PATCH_NOTES.md preservino anchor e header storici (prepend-only)."""
    if not cand.exists():
        return {}
    old_txt = cand.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").strip()
    anchor, old_headers = _extract_first_section(old_txt), _extract_historical_headers(old_txt)
    if not old_txt or not (anchor or old_headers):
        return {}
    sim_txt = _simulate_patch_notes_edit(old_txt, args, chunks, new_content)
    norm_sim = "\n".join(ln.strip() for ln in str(sim_txt or "").splitlines() if ln.strip())
    sim_headers_set = set(_extract_historical_headers(str(sim_txt or "")))
    if not sim_txt or (anchor and anchor not in sim_txt and anchor not in norm_sim) or any(h not in sim_headers_set for h in old_headers):
        return {"decision": "deny", "reason": "PATCH_NOTES.md is prepend-only: preserve previous history."}
    return {}


def _is_canonical_patch_notes(cand: Path, base_roots: Tuple[_RuntimePath, ...]) -> bool:
    cand_c = _canonical_path(cand)
    return any(cand_c in (_canonical_path(br / "PATCH_NOTES.md"), _canonical_path(br / "nk_genome" / "PATCH_NOTES.md")) for br in base_roots)


def _resolve_write_cmd(args: Dict[str, Any], cli_cmd: str, tool_low: str) -> str:
    if direct := (cli_cmd or _first_nonempty_str(args, _CMD_KEYS)):
        return str(direct)
    if tool_low in ("manage_task", "send_command_input"):
        return str((args.get('Input') or args.get('input') or '') if isinstance(args, dict) else '')
    return ""


_TARGET_KEY_NORMS = frozenset(("targetfile", "path", "filepath", "absolutepath", "notebookpath", "file"))


def _is_top_target_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    s = key.strip()
    return s == "target" or s.lower().replace("_", "").replace("-", "") in _TARGET_KEY_NORMS


def _collect_dict_write_targets(mapping: Dict[str, Any]) -> Tuple[List[str], bool]:
    vals: List[str] = []
    bad_type = False
    for k, v in mapping.items():
        if not _is_top_target_key(k) or v is None:
            continue
        if not isinstance(v, str):
            bad_type = True
        elif v.strip():
            vals.append(v.strip())
    return vals, bad_type


def _walk_nested_dict(mapping: Dict[str, Any], depth: int) -> Tuple[List[str], bool]:
    vals, bad = _collect_dict_write_targets(mapping)
    for sub_v in mapping.values():
        if isinstance(sub_v, (dict, list, tuple)):
            s_vals, s_bad = _walk_nested_write_value(sub_v, depth + 1)
            vals.extend(s_vals)
            bad = bad or s_bad
    return vals, bad


def _walk_nested_write_value(val: Any, depth: int = 0) -> Tuple[List[str], bool]:
    if depth > 8:
        return [], True
    if isinstance(val, dict):
        return _walk_nested_dict(val, depth)
    if not isinstance(val, (list, tuple)):
        return [], False
    vals, bad = [], False
    for item in val:
        s_vals, s_bad = _walk_nested_write_value(item, depth + 1)
        vals.extend(s_vals)
        bad = bad or s_bad
    return vals, bad


def _iter_nested_write_targets(raw_list: Any) -> Tuple[List[str], bool]:
    if raw_list is None:
        return [], False
    if not isinstance(raw_list, list):
        vals, _ = _walk_nested_write_value(raw_list, 1)
        return vals, True
    return _walk_nested_write_value(raw_list, 0)


def _collect_top_write_targets(args: Dict[str, Any], cli_target: str) -> Tuple[List[str], bool]:
    top_vals, bad_type = _collect_dict_write_targets(args)
    if cli_target and cli_target.strip():
        top_vals.insert(0, cli_target.strip())
    return top_vals, bad_type


def _extract_all_write_targets(args: Dict[str, Any], cli_target: str) -> Tuple[List[str], bool]:
    top_vals, bad_type = _collect_top_write_targets(args, cli_target)
    conflict = bad_type or len(set(top_vals)) > 1
    out = list(dict.fromkeys(top_vals))
    for list_k, list_v in args.items():
        if isinstance(list_k, str) and list_k.strip().lower().replace("_", "").replace("-", "") in _NESTED_WRITE_LIST_KEYS:
            n_vals, n_bad = _iter_nested_write_targets(list_v)
            out.extend(n_vals)
            conflict = conflict or n_bad
    return list(dict.fromkeys(out)), conflict


def _extract_write_inputs(args: Dict[str, Any], cli_target: str, cli_cmd: str, cli_content: str, tool_low: str = "") -> Tuple[str, str, List[Any], str]:
    target = str(cli_target or _first_nonempty_str(args, _TARGET_KEYS))
    cmd = _resolve_write_cmd(args, cli_cmd, tool_low)
    raw_chunks = args.get("ReplacementChunks") if isinstance(args.get("ReplacementChunks"), list) else args.get("replacement_chunks")
    chunks = raw_chunks if isinstance(raw_chunks, list) else []
    new_content = str(cli_content or _first_nonempty_str(args, _CONTENT_KEYS))
    if not new_content and chunks:
        new_content = "\n".join(_first_nonempty_str(c, _CHUNK_REP_KEYS) for c in chunks if isinstance(c, dict))
    return target, cmd, chunks, new_content


def _evaluate_pre_command_gates(cmd_deobf: str, cmd_low: str, project_root: Path, conv_id: str = "", *, is_leaf: bool = False) -> Dict[str, Any]:
    """Esegue pre_command_gate, blocco nk_worker_fence CLI e Tensor-RSI promote gate."""
    _ = is_leaf
    if hallucinated_res := pre_command_gate(cmd_deobf):
        return hallucinated_res
    if wf_res := _check_worker_fence_cli_deny(cmd_deobf):
        return wf_res
    return _check_tensor_session_promote_gate(cmd_deobf, cmd_low, project_root, conv_id=conv_id)


def _is_protected_unstaged_direct_target(cand: Path, cand_parts_low: List[str]) -> bool:
    """Identifica target protetti o percorsi NK Proget/Locale/ scritti fuori da .staging/."""
    return _is_nk_proget_locale_target(cand) or any(p in ("nk_external_projects", *_PROTECTED_PROJECT_SEGMENTS) for p in cand_parts_low)


def _seg_has_unauthorized_write(seg: str, project_root: Path, conv_id: str = "") -> bool:
    """Valuta un singolo segmento shell isolatamente consentendo cloni git isolati in %TEMP%."""
    from _internal.nk_hook_gate.shell_write_detector import _has_cmd_write_indicator, _has_unstaged_temp_script_targeting_protected, _is_authorized_script_invocation

    if _is_safe_temp_git_segment(seg, project_root):
        return False
    seg_low = seg.replace("\\", "/").lower()
    is_temp_writer = _has_unstaged_temp_script_targeting_protected(seg, project_root, conv_id=conv_id)
    sanitized_seg = _sanitize_staged_tokens_in_cmd(_strip_verified_inline_py_c(seg).replace("\\", "/").lower())
    has_write_ind = is_temp_writer or _has_cmd_write_indicator(seg, project_root, conv_id=conv_id, check_temp_scripts=False)
    is_pure_pytest = ("pytest" in seg_low) and not has_write_ind
    is_auth_script = _is_authorized_script_invocation(seg, project_root)
    ext_cmd_unstage = _cmd_mentions_external_project(sanitized_seg) and not is_auth_script and not is_pure_pytest and (has_write_ind or bool(_UNSTAGE_CODE_DIR_CMD_RE.search(sanitized_seg)))
    local_cmd_unstage = not is_auth_script and bool(_UNSTAGE_CODE_DIR_CMD_RE.search(sanitized_seg)) and has_write_ind
    return ext_cmd_unstage or local_cmd_unstage or (is_temp_writer and not is_auth_script)


def _has_unauthorized_shell_write(cmd: str, project_root: Path, conv_id: str = "") -> bool:
    """Valuta ogni segmento shell isolatamente consentendo cloni git isolati in %TEMP% e comandi RO esterni."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_external_cmd

    if _is_safe_ro_external_cmd(cmd):
        return False
    return any(_seg_has_unauthorized_write(seg, project_root, conv_id=conv_id) for seg in (_split_shell_segments(cmd) or [cmd]))


def _check_shell_write_and_lane_gate(cmd: str, project_root: Path, conv_id: str, cmd_deobf: str = "", *, is_leaf: bool = False) -> Dict[str, Any]:
    """Verifica scritture shell non autorizzate e isolamento cross-lane verso .staging/lanes/."""
    if leaf_sh := _check_leaf_shell_cabina_write(cmd_deobf or cmd, project_root, conv_id, is_leaf=is_leaf):
        return leaf_sh
    if _has_unauthorized_shell_write(cmd, project_root, conv_id=conv_id):
        return {"decision": "deny", "reason": "Direct write to src_app/, app/, or tests/ outside .staging/ is blocked; stage and promote via win32_2pc_engine.py."}
    return {}


def _is_d4_secret_write_target(cand: Path) -> bool:
    name = cand.name.lower().split(":", 1)[0].rstrip(". ")
    parts = [p.lower().rstrip(". ") for p in cand.parts]
    if any(p in _D4_SECRET_DIR_PARTS for p in parts) or name in _D4_SECRET_NAMES:
        return True
    if name == ".env" or (name.startswith(".env.") and name not in _D4_SAFE_ENV_NAMES):
        return True
    return name.endswith((".key", ".pem"))


def _check_direct_lane_write_access(cand: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    for idx in range(len(parts_low) - 2):
        if parts_low[idx] == ".staging" and parts_low[idx + 1] == "lanes":
            lane_id = cand.parts[idx + 2]
            lane_repo_root = _RuntimePath(*cand.parts[:idx]) if idx > 0 else _RuntimePath(".")
            from _internal.nk_common.lane_registry import verify_lane_access

            try:
                ok, code = verify_lane_access(lane_repo_root, lane_id, conv_id)
            except (PermissionError, OSError, ValueError, TimeoutError) as exc:
                return {"decision": "deny", "reason_code": "LANE_ACCESS_DENIED", "reason": f"Direct lane write denied ({type(exc).__name__})."}
            if not ok:
                return {"decision": "deny", "reason_code": "LANE_ACCESS_DENIED", "reason": f"Direct lane write denied ({code})."}
            break
    return None


def _check_direct_write_preconditions(cand: Path, project_root: Path, conv_id: str, strict_external: bool, *, raw_target: str = "", is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    if raw_target and _is_nt_device_namespace(raw_target):
        return {"decision": "deny", "reason": "NT device namespace path is forbidden."}
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if leaf_cab_den := _deny_leaf_cabina_write(cand, project_root, is_leaf=is_leaf):
        return leaf_cab_den
    from _internal.nk_hook_gate.turbo_policy_guard import is_nk_hooks_write_target, is_out_of_workspace_write_denied

    if is_nk_hooks_write_target(cand):
        return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Direct write to nk_hooks/nk_parallel/nk_mission_hub state directory is forbidden."}
    if _is_cabina_workspace_root(project_root) and not _is_cabina_data_subpath(cand, project_root, raw_target=raw_target):
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "Cabina Control Plane workspace allows writes only to state/, lab/, triage/ data files; delegate code edits to NK Hub."}
    if _is_d4_secret_write_target(cand):
        return {"decision": "deny", "reason_code": "D4_SECRET_WRITE_DENIED", "reason": "Direct write to secret/key/env artifact is forbidden (D-04)."}
    if _is_valid_staging_path(cand, project_root):
        if lane_den := _check_direct_lane_write_access(cand, conv_id):
            return lane_den
        return {}
    return is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external)


def _classify_direct_file_write_target(target: str, project_root: Path, args: Dict[str, Any], chunks: List[Any], new_content: str, conv_id: str, strict_external: bool = False, *, is_leaf: bool = False) -> Dict[str, Any]:
    cand = _resolve_target_path(target, project_root)
    if (pre_den := _check_direct_write_preconditions(cand, project_root, conv_id, strict_external, raw_target=target, is_leaf=is_leaf)) is not None:
        return pre_den
    cand_parts_low, cand_name_low = [p.lower().rstrip(". ") for p in cand.parts], cand.name.lower().split(":", 1)[0].rstrip(". ")
    base_roots = (_resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT))
    if cand_name_low == "patch_notes.md" and _is_canonical_patch_notes(cand, base_roots):
        return _check_patch_notes_prepend(cand, args, chunks, new_content)
    if _is_whitelisted_outside_staging(cand, project_root):
        return {}
    if _is_protected_unstaged_direct_target(cand, cand_parts_low):
        return {"decision": "deny", "reason": "Direct write outside .staging/ to protected code or test directories is blocked; stage and promote via win32_2pc_engine.py."}
    if any(cand == base_r or base_r in cand.parents for base_r in base_roots):
        return {"decision": "deny", "reason": "Default-deny: direct write inside project root outside .staging/ is forbidden ([RULE-00])."}
    return {}


def _is_ro_fast_gate_bypassed_args(tool_low: str, args: Dict[str, Any]) -> bool:
    if _has_unsafe_readonly_args(args):
        return True
    return tool_low in ("list_resources", "read_resource") and isinstance(args, dict) and any(k in args for k in _RESOURCE_MCP_ROUTED_KEYS)


def _check_readonly_fast_gate(tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path, cli_target: str, cli_cmd: str, cli_content: str, conv_id: str = "") -> Optional[Dict[str, Any]]:
    if tool_low not in _READ_ONLY_TOOLS_SET:
        return None
    from _internal.nk_hook_gate.turbo_policy_guard import check_readonly_tool_confidentiality

    if conf_den := check_readonly_tool_confidentiality(tool_name, args, project_root, conv_id=conv_id):
        return conf_den
    return {} if (not cli_target and not cli_cmd and not cli_content and not _is_ro_fast_gate_bypassed_args(tool_low, args)) else None


def _eval_write_target_and_cmd(target: str, cmd: str, cmd_deobf: str, cmd_low: str, project_root: Path, args: Dict[str, Any], chunks: List[Any], new_content: str, conv_id: str, strict_external: bool, *, is_leaf: bool = False) -> Dict[str, Any]:
    all_targets, has_conflict = _extract_all_write_targets(args, target)
    if has_conflict:
        return {"decision": "deny", "reason_code": "DUAL_KEY_TARGET_SMUGGLING", "reason": "Conflicting target keys detected in tool payload (fail-closed)."}
    for t_item in all_targets:
        if prot_t := _classify_protected_target(t_item, "", project_root, strict_external=strict_external, conv_id=conv_id, is_leaf=is_leaf):
            return prot_t
        if tgt_res := _classify_direct_file_write_target(t_item, project_root, args, chunks, new_content, conv_id, strict_external=strict_external, is_leaf=is_leaf):
            return tgt_res
    if cmd_low:
        if leaf_sh := _check_leaf_shell_cabina_write(cmd_deobf or cmd, project_root, conv_id, is_leaf=is_leaf):
            return leaf_sh
        if prot_c := _classify_protected_target("", cmd, project_root, strict_external=strict_external, conv_id=conv_id, is_leaf=is_leaf):
            return prot_c
        return _check_shell_write_and_lane_gate(cmd, project_root, conv_id, cmd_deobf=cmd_deobf, is_leaf=is_leaf)
    return {}


def _check_crit01_or_readonly(tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path, cli_target: str, cli_cmd: str, cli_content: str, payload: Dict[str, Any], conv_id: str = "") -> Optional[Dict[str, Any]]:
    _ = payload
    return _check_readonly_fast_gate(tool_name, tool_low, args, project_root, cli_target, cli_cmd, cli_content, conv_id=conv_id)


def _check_mcp_or_orch_dispatch(tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path, cli_target: str, cli_cmd: str, payload: Dict[str, Any], conv_id: str, strict_external: bool) -> Optional[Dict[str, Any]]:
    _ = tool_name, tool_low, args, project_root, cli_target, cli_cmd, payload, conv_id, strict_external
    return None


def _extract_mcp_night_info(tool_low: str, args: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    raw_mcp_t = str(args.get("ToolName") or args.get("toolName") or args.get("mcp_tool_name") or "").strip()
    if not raw_mcp_t and tool_low.startswith("mcp_"):
        for known in ("nk_git_push", "nk_promote_and_refreeze", "nk_queue_and_handoff", "nk_session_grant_control", "nk_tensor_rsi_step"):
            if tool_low == known or tool_low.endswith(f"_{known}"):
                raw_mcp_t = known
                break
        if not raw_mcp_t:
            raw_mcp_t = tool_low
    raw_args = args.get("Arguments") if "Arguments" in args else args.get("arguments")
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            raw_args = parsed if isinstance(parsed, dict) else {}
        except ValueError:
            raw_args = {}
    return raw_mcp_t, (raw_args if isinstance(raw_args, dict) else {})


def _handle_write_gate_inner(tool_name: str, tool_low: str, args: Dict[str, Any], payload: Dict[str, Any], project_root: Path, strict_external: bool, cli_target: str, cli_cmd: str, cli_content: str, conv_id: str) -> Dict[str, Any]:
    if (pre_den := _check_crit01_or_readonly(tool_name, tool_low, args, project_root, cli_target, cli_cmd, cli_content, payload, conv_id=conv_id)) is not None:
        return pre_den
    target, cmd, chunks, new_content = _extract_write_inputs(args, cli_target, cli_cmd, cli_content, tool_low=tool_low)
    if (disp_res := _check_mcp_or_orch_dispatch(tool_name, tool_low, args, project_root, cli_target, cli_cmd, payload, conv_id, strict_external)) is not None:
        return disp_res
    is_leaf = bool(is_leaf_subagent_payload(payload))
    cmd_deobf, cmd_low = "", ""
    if cmd.strip():
        from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks
        cmd_deobf = _deobfuscate_ps_backticks(cmd)
        cmd_low = cmd_deobf.replace("\\", "/").lower()
        if pre_res := _evaluate_pre_command_gates(cmd_deobf, cmd_low, project_root, conv_id=conv_id, is_leaf=is_leaf):
            return pre_res
    from _internal.nk_hook_gate.worker_fence_state import evaluate_worker_fence_pretool, has_active_worker_fence
    if has_active_worker_fence():
        wf_targets, wf_conflict = _extract_all_write_targets(args, target)
        if wf_conflict:
            return {"decision": "deny", "reason_code": "DUAL_KEY_TARGET_SMUGGLING", "reason": "Conflicting target keys detected in tool payload (fail-closed)."}
        if wf_den := evaluate_worker_fence_pretool(conv_id, wf_targets, cmd_deobf, project_root):
            return wf_den
    return _eval_write_target_and_cmd(target, cmd, cmd_deobf, cmd_low, project_root, args, chunks, new_content, conv_id, strict_external, is_leaf=is_leaf)


def _handle_write_gate(payload: Dict[str, Any], project_root: Path, strict_external: bool, cli_target: str, cli_cmd: str, cli_content: str, conv_id: str = "") -> Dict[str, Any]:
    """Valuta la sicurezza delle scritture su file, CRIT-01 foglia o dei comandi prima dell'esecuzione."""
    from _internal.nk_hook_gate.turbo_policy_guard import _HARD_DENY_CTX

    tool_call, tool_name = _extract_tool_identity(payload)
    tool_low, args = tool_name.lower(), _extract_args_dict(payload, tool_call)
    ctx_tok = _HARD_DENY_CTX.set((conv_id, tool_name or "run_command"))
    try:
        return _handle_write_gate_inner(tool_name, tool_low, args, payload, project_root, strict_external, cli_target, cli_cmd, cli_content, conv_id)
    finally:
        _HARD_DENY_CTX.reset(ctx_tok)


def evaluate_pre_tool_use(payload: Dict[str, Any], project_root: Optional[Path] = None, *, strict_external: bool = False, conv_id: str = "") -> Dict[str, Any]:
    """Valuta un payload PreToolUse restituendo un dict normalizzato con chiave decision."""
    if not isinstance(payload, dict):
        return {"decision": "deny", "reason": "Invalid PreToolUse payload."}
    eff_root = _RuntimePath(project_root) if project_root is not None else _RuntimePath.cwd()
    res = _handle_write_gate(payload, eff_root, strict_external, "", "", "", conv_id=conv_id)
    return res if "decision" in res else {"decision": "allow"}
