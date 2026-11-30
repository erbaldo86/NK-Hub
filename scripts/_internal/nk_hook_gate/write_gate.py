"""Ancora di sicurezza primaria _handle_write_gate per PreToolUse (EX-06 & %TEMP% git)."""

from __future__ import annotations

from pathlib import Path as _RuntimePath
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from _internal.nk_hook_gate.constants import _PROTECTED_PROJECT_SEGMENTS, _UNSTAGE_CODE_DIR_CMD_RE, _WORKSPACE_ROOT, pre_command_gate
from _internal.nk_hook_gate.core_env import _READ_ONLY_TOOLS_SET
from _internal.nk_hook_gate.guard_helpers_v4 import check_cli_conv_id_and_lane_ownership
from _internal.nk_hook_gate.json_io import _extract_args_dict, _extract_first_section, _extract_historical_headers, _extract_tool_identity, _has_unsafe_readonly_args
from _internal.nk_hook_gate.lane_write_guard import (
    _resolve_and_verify_pair, check_lane_plan_write_authorization, check_lane_write_authorization,
    check_shell_lane_write_authorization, verify_promote_targets_with_lanes,
)
from _internal.nk_hook_gate.path_safety import (
    _canonical_path, _cmd_mentions_external_project, _deny_local_appdata_nk, _deny_online_readonly,
    _is_nk_proget_locale_target, _is_nk_proget_online_target, _is_protected_local_appdata_nk_path,
    _is_valid_staging_path, _is_whitelisted_outside_staging, _resolve_effective_hub_root,
    _resolve_target_path, _sanitize_staged_tokens_in_cmd,
)
from _internal.nk_hook_gate.target_classifier import _classify_protected_target
from _internal.nk_hook_gate.target_classifier_helpers import _is_safe_temp_git_segment, _strip_verified_inline_py_c
from _internal.nk_hook_gate.turbo_policy_guard import check_readonly_tool_confidentiality, is_nk_hooks_write_target, is_out_of_workspace_write_denied

if TYPE_CHECKING:
    from pathlib import Path
else:
    Path = Any

_TARGET_KEYS = ("TargetFile", "target_file", "Path", "path", "file_path", "filePath", "AbsolutePath", "absolute_path", "NotebookPath", "notebook_path", "file", "target")
_CMD_KEYS = ("CommandLine", "command_line", "command", "cmd")
_CONTENT_KEYS = ("Content", "content", "CodeContent", "code_content", "Replacement", "replacement", "ReplacementContent", "replacement_content", "new_string", "new_str")
_CHUNK_TARGET_KEYS = ("TargetContent", "Target", "old_string", "old_str")
_CHUNK_REP_KEYS = ("ReplacementContent", "Replacement", "new_string", "new_str")
_SINGLE_REP_KEYS = ("Replacement", "ReplacementContent", "new_string", "new_str")
_PROMOTE_VALUE_FLAGS = ("--milestone", "--staging-dir", "--override-reason", "--governance-token", "--sandbox-report", "--lane-id", "--parent-lane", "--base-seq")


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
    idx = 0
    while idx < len(words):
        clean_tok = words[idx]
        if clean_tok in _PROMOTE_VALUE_FLAGS:
            idx += 2
            continue
        if clean_tok in ("--root", "--repo-root") and idx + 1 < len(words):
            explicit_roots.append(_canonical_path(_resolve_target_path(words[idx + 1], project_root)))
            idx += 2
            continue
        if clean_tok.startswith(("--root=", "--repo-root=")):
            explicit_roots.append(_canonical_path(_resolve_target_path(clean_tok.split("=", 1)[1], project_root)))
        idx += 1
    if explicit_roots:
        return list(dict.fromkeys(explicit_roots))
    return list(dict.fromkeys([_resolve_effective_hub_root(project_root), _canonical_path(project_root)]))


def _verify_mcp_lane_ownership(root_cand: Path, raw_lane: Optional[str], conv_id: str) -> Dict[str, Any]:
    if not raw_lane:
        return {}
    if not conv_id:
        return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato alla lane '{raw_lane}' (conversation_id mancante)."}
    from _internal.nk_common.lane_registry import verify_lane_access
    try:
        ok, code = verify_lane_access(root_cand, raw_lane, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        ok, code = False, str(exc)
    if ok:
        return {}
    return {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato alla lane '{raw_lane}' ({code})."}


def _verify_mcp_sovereign_promote(mcp_args: Dict[str, Any], project_root: Path, conv_id: str) -> Dict[str, Any]:
    """Verifica Tensor-RSI slot e lane ownership per chiamate MCP nk_promote_and_refreeze."""
    if mcp_args.get("dry_run") is True:
        return {}
    from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
    raw_root = str(mcp_args.get("repo_root") or mcp_args.get("root") or "").strip()
    raw_lane = str(mcp_args.get("lane_id") or mcp_args.get("parent_lane") or "").strip() or None
    raw_stg = str(mcp_args.get("staging_dir") or mcp_args.get("stage_dir") or "").strip() or None
    root_cand = _canonical_path(_resolve_target_path(raw_root, project_root)) if raw_root else _resolve_effective_hub_root(project_root)
    if lane_den := _verify_mcp_lane_ownership(root_cand, raw_lane, conv_id):
        return lane_den
    try:
        _resolve_and_verify_pair(root_cand, raw_lane, raw_stg)
    except (TwoPhaseCommitError, ValueError, OSError) as exc:
        return {"decision": "deny", "reason_code": "ACTIVE_TENSOR_SESSION_UNAPPROVED", "reason": f"Promozione staging MCP bloccata: {exc}"}
    return {}


def _has_promote_trigger(cmd_deobf: str, cmd_low: str) -> Tuple[bool, bool]:
    from _internal.nk_hook_gate.shell_redaction import _mask_balanced_prompt_payloads
    _ = cmd_low
    masked_low = _mask_balanced_prompt_payloads(cmd_deobf, cmd_deobf).replace("\\", "/").lower()
    has_cli = "win32_2pc_engine" in masked_low and any(
        fl in masked_low for fl in ("--promote-staging", "--commit-train", "--consolidate-sublanes", "--broker-promote-stdin")
    )
    has_mcp = ("nk-sovereign-mcp" in masked_low or "nk_sovereign_mcp" in masked_low) and "nk_promote_and_refreeze" in masked_low
    has_inline = has_mcp or any(
        fn in masked_low
        for fn in (
            "promote_staging_to_production", "run_commit_train_promote", "consolidate_sublanes_and_promote",
            "append_commit_train_entry", "consolidate_post_commit", "close_active_tensor_session_post_commit",
            "materialize_changelog_fragments", "release_lane", "update_baseline_metrics",
        )
    )
    return has_cli, has_inline


def _verify_direct_promote_cmd(
    cmd_deobf: str, cmd_low: str, project_root: Path, has_inline: bool, conv_id: str,
) -> Dict[str, Any]:
    if "win32_2pc_engine" in cmd_low and "--broker-promote-stdin" in cmd_low:
        return {
            "decision": "deny",
            "reason_code": "BROKER_PROMOTE_STDIN_FORBIDDEN",
            "reason": "Direct agent shell execution of --broker-promote-stdin is forbidden; use nk-sovereign-mcp nk_promote_and_refreeze.",
        }
    return verify_promote_targets_with_lanes(cmd_deobf, project_root, has_inline, _extract_promote_root_candidates, conv_id=conv_id)


def _check_tensor_session_promote_gate(
    cmd_deobf: str, cmd_low: str, project_root: Path, conv_id: str = "",
    mcp_tool: str = "", mcp_args: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Blocca --promote-staging, --commit-train, --consolidate-sublanes, --broker-promote-stdin e promote inline/MCP."""
    if mcp_tool.lower() == "nk_promote_and_refreeze":
        return _verify_mcp_sovereign_promote(mcp_args or {}, project_root, conv_id)
    has_cli, has_inline = _has_promote_trigger(cmd_deobf, cmd_low)
    if not has_cli and not has_inline:
        return {}
    return _verify_direct_promote_cmd(cmd_deobf, cmd_low, project_root, has_inline, conv_id)


def _evaluate_pre_command_gates(cmd_deobf: str, cmd_low: str, project_root: Path, conv_id: str = "") -> Dict[str, Any]:
    """Esegue pre_command_gate, CLI conv_id/ownership e Tensor-RSI promote gate."""
    if hallucinated_res := pre_command_gate(cmd_deobf):
        return hallucinated_res
    if cli_res := check_cli_conv_id_and_lane_ownership(cmd_deobf, project_root, conv_id, _extract_promote_root_candidates):
        return cli_res
    return _check_tensor_session_promote_gate(cmd_deobf, cmd_low, project_root, conv_id=conv_id)


def _is_protected_unstaged_direct_target(cand: Path, cand_parts_low: List[str]) -> bool:
    """Identifica target protetti o percorsi NK Proget/Locale/ scritti fuori da .staging/."""
    return _is_nk_proget_locale_target(cand) or any(p in ("nk_external_projects", *_PROTECTED_PROJECT_SEGMENTS) for p in cand_parts_low)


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


def _extract_write_inputs(args: Dict[str, Any], cli_target: str, cli_cmd: str, cli_content: str) -> Tuple[str, str, List[Any], str]:
    target = str(cli_target or _first_nonempty_str(args, _TARGET_KEYS))
    cmd = str(cli_cmd or _first_nonempty_str(args, _CMD_KEYS))
    raw_chunks = args.get("ReplacementChunks") if isinstance(args.get("ReplacementChunks"), list) else args.get("replacement_chunks")
    chunks = raw_chunks if isinstance(raw_chunks, list) else []
    new_content = str(cli_content or _first_nonempty_str(args, _CONTENT_KEYS))
    if not new_content and chunks:
        new_content = "\n".join(_first_nonempty_str(c, _CHUNK_REP_KEYS) for c in chunks if isinstance(c, dict))
    return target, cmd, chunks, new_content


def _seg_has_unauthorized_write(seg: str, project_root: Path) -> bool:
    """Valuta un singolo segmento shell contro scritture non autorizzate fuori da .staging/."""
    from _internal.nk_hook_gate.shell_write_detector import _has_cmd_write_indicator, _has_unstaged_temp_script_targeting_protected, _is_authorized_script_invocation
    if _is_safe_temp_git_segment(seg, project_root):
        return False
    seg_low = seg.replace("\\", "/").lower()
    is_temp_writer = _has_unstaged_temp_script_targeting_protected(seg, project_root)
    sanitized_seg = _sanitize_staged_tokens_in_cmd(_strip_verified_inline_py_c(seg).replace("\\", "/").lower())
    has_write_ind = is_temp_writer or _has_cmd_write_indicator(seg, project_root)
    is_pure_pytest = ("pytest" in seg_low) and not has_write_ind
    is_auth_script = _is_authorized_script_invocation(seg, project_root)
    ext_cmd_unstage = _cmd_mentions_external_project(sanitized_seg) and not is_auth_script and not is_pure_pytest and (has_write_ind or bool(_UNSTAGE_CODE_DIR_CMD_RE.search(sanitized_seg)))
    local_cmd_unstage = not is_auth_script and bool(_UNSTAGE_CODE_DIR_CMD_RE.search(sanitized_seg)) and has_write_ind
    return ext_cmd_unstage or local_cmd_unstage or (is_temp_writer and not is_auth_script)


def _has_unauthorized_shell_write(cmd: str, project_root: Path) -> bool:
    """Valuta ogni segmento shell isolatamente consentendo cloni git isolati in %TEMP%."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments
    return any(_seg_has_unauthorized_write(seg, project_root) for seg in (_split_shell_segments(cmd) or [cmd]))


def _check_shell_write_and_lane_gate(cmd: str, project_root: Path, conv_id: str, cmd_deobf: str = "") -> Dict[str, Any]:
    """Verifica scritture shell non autorizzate e isolamento cross-lane verso .staging/lanes/."""
    if _has_unauthorized_shell_write(cmd, project_root):
        return {"decision": "deny", "reason": "Direct write to src_app/, app/, or tests/ outside .staging/ is blocked; stage and promote via win32_2pc_engine.py."}
    return check_shell_lane_write_authorization(cmd_deobf or cmd, project_root, conv_id)


def _check_direct_write_preconditions(cand: Path, project_root: Path, conv_id: str, strict_external: bool) -> Optional[Dict[str, Any]]:
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if is_nk_hooks_write_target(cand):
        return {"decision": "deny", "reason_code": "NK_HOOKS_WRITE_DENIED", "reason": "Direct write to nk_hooks state directory is forbidden."}
    if _is_valid_staging_path(cand, project_root):
        return check_lane_write_authorization(cand, project_root, conv_id)
    return is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external)


def _is_canonical_patch_notes(cand: Path, base_roots: Tuple[_RuntimePath, ...]) -> bool:
    cand_c = _canonical_path(cand)
    return any(cand_c in (_canonical_path(br / "PATCH_NOTES.md"), _canonical_path(br / "nk_genome" / "PATCH_NOTES.md")) for br in base_roots)


def _classify_direct_file_write_target(
    target: str, project_root: Path, args: Dict[str, Any], chunks: List[Any], new_content: str, conv_id: str, strict_external: bool = False,
) -> Dict[str, Any]:
    cand = _resolve_target_path(target, project_root)
    if (pre_den := _check_direct_write_preconditions(cand, project_root, conv_id, strict_external)) is not None:
        return pre_den
    cand_parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    cand_name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")
    base_roots = (_resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT))
    if cand_name_low == "patch_notes.md" and _is_canonical_patch_notes(cand, base_roots):
        return _check_patch_notes_prepend(cand, args, chunks, new_content)
    if _is_whitelisted_outside_staging(cand, project_root):
        return check_lane_plan_write_authorization(cand, project_root, conv_id)
    if _is_protected_unstaged_direct_target(cand, cand_parts_low):
        return {"decision": "deny", "reason": "Direct write outside .staging/ to protected code or test directories is blocked; stage and promote via win32_2pc_engine.py."}
    if any(cand == base_r or base_r in cand.parents for base_r in base_roots):
        return {"decision": "deny", "reason": "Default-deny: direct write inside project root outside .staging/ is forbidden ([RULE-00])."}
    return {}


def _check_readonly_fast_gate(
    tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path,
    cli_target: str, cli_cmd: str, cli_content: str, conv_id: str = "",
) -> Optional[Dict[str, Any]]:
    if tool_low not in _READ_ONLY_TOOLS_SET:
        return None
    if conf_den := check_readonly_tool_confidentiality(tool_name, args, project_root, conv_id=conv_id):
        return conf_den
    if not cli_target and not cli_cmd and not cli_content and not _has_unsafe_readonly_args(args):
        return {}
    return None


def _eval_write_target_and_cmd(target: str, cmd: str, cmd_deobf: str, cmd_low: str, project_root: Path, args: Dict[str, Any], chunks: List[Any], new_content: str, conv_id: str, strict_external: bool) -> Dict[str, Any]:
    if target.strip():
        if prot_t := _classify_protected_target(target, "", project_root, strict_external=strict_external, conv_id=conv_id):
            return prot_t
        if tgt_res := _classify_direct_file_write_target(target, project_root, args, chunks, new_content, conv_id, strict_external=strict_external):
            return tgt_res
    if cmd_low:
        if prot_c := _classify_protected_target("", cmd, project_root, strict_external=strict_external, conv_id=conv_id):
            return prot_c
        return _check_shell_write_and_lane_gate(cmd, project_root, conv_id, cmd_deobf=cmd_deobf)
    return {}


def _check_crit01_or_readonly(tool_name: str, tool_low: str, args: Dict[str, Any], project_root: Path, cli_target: str, cli_cmd: str, cli_content: str, payload: Dict[str, Any], conv_id: str = "") -> Optional[Dict[str, Any]]:
    if tool_low in ("call_mcp_tool", "list_resources", "read_resource") or tool_low.startswith("mcp_"):
        from _internal.nk_hook_gate.mcp_classifier import _check_leaf_subagent_mcp_crit01
        if (crit01_den := _check_leaf_subagent_mcp_crit01(tool_name, payload)) is not None:
            return crit01_den
    return _check_readonly_fast_gate(tool_name, tool_low, args, project_root, cli_target, cli_cmd, cli_content, conv_id=conv_id)


def _handle_write_gate(payload: Dict[str, Any], project_root: Path, strict_external: bool, cli_target: str, cli_cmd: str, cli_content: str, conv_id: str = "") -> Dict[str, Any]:
    """Valuta la sicurezza delle scritture su file, CRIT-01 foglia o dei comandi prima dell'esecuzione."""
    tool_call, tool_name = _extract_tool_identity(payload)
    tool_low, args = tool_name.lower(), _extract_args_dict(payload, tool_call)
    if (pre_den := _check_crit01_or_readonly(tool_name, tool_low, args, project_root, cli_target, cli_cmd, cli_content, payload, conv_id=conv_id)) is not None:
        return pre_den
    has_mcp_payload = tool_low == "call_mcp_tool" or tool_low.startswith("mcp_") or (not cli_cmd and not cli_target and any(k in args for k in ("ServerName", "server_name", "serverName", "mcp_tool_name", "mcpToolName")))
    if has_mcp_payload:
        from _internal.nk_hook_gate.mcp_classifier import _classify_mcp_tool_call
        return _classify_mcp_tool_call(args, project_root, fallback_tool_name=tool_name, conv_id=conv_id, strict_external=strict_external, payload=payload)
    target, cmd, chunks, new_content = _extract_write_inputs(args, cli_target, cli_cmd, cli_content)
    cmd_deobf, cmd_low = "", ""
    if cmd.strip():
        from _internal.nk_hook_gate.shell_parser import _deobfuscate_ps_backticks
        cmd_deobf = _deobfuscate_ps_backticks(cmd)
        cmd_low = cmd_deobf.replace("\\", "/").lower()
        if pre_res := _evaluate_pre_command_gates(cmd_deobf, cmd_low, project_root, conv_id=conv_id):
            return pre_res
    return _eval_write_target_and_cmd(target, cmd, cmd_deobf, cmd_low, project_root, args, chunks, new_content, conv_id, strict_external)


def evaluate_pre_tool_use(payload: Dict[str, Any], project_root: Optional[Path] = None, *, strict_external: bool = False, conv_id: str = "") -> Dict[str, Any]:
    """Valuta un payload PreToolUse restituendo un dict normalizzato con chiave decision."""
    eff_root = _RuntimePath(project_root).resolve() if project_root is not None else _RuntimePath.cwd().resolve()
    res = _handle_write_gate(payload, eff_root, strict_external, "", "", "", conv_id=conv_id)
    return res if "decision" in res else {"decision": "allow"}
