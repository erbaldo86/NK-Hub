# [ROLE]: Leaf helpers for write-gate inputs, PATCH_NOTES prepend, lane/D4, and Cwd guards.
"""Helper foglia per input write-gate, simulazione PATCH_NOTES prepend, lane/D4 e guardie Cwd."""

from __future__ import annotations

from pathlib import Path as _RuntimePath
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from _internal.nk_hook_gate.json_io import _extract_first_section, _extract_historical_headers
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _is_nk_proget_online_target,
    _is_nt_device_namespace,
    _is_protected_local_appdata_nk_path,
    _resolve_target_path,
)
from _internal.nk_hook_gate.write_gate_targets import _NESTED_WRITE_LIST_KEYS

if TYPE_CHECKING:
    from pathlib import Path
else:
    Path = Any

_TARGET_KEYS = (
    "TargetFile",
    "target_file",
    "Path",
    "path",
    "file_path",
    "filePath",
    "AbsolutePath",
    "absolute_path",
    "NotebookPath",
    "notebook_path",
    "file",
    "target",
)
_CMD_KEYS = ("CommandLine", "command_line", "command", "cmd")
_CONTENT_KEYS = (
    "Content",
    "content",
    "CodeContent",
    "code_content",
    "Replacement",
    "replacement",
    "ReplacementContent",
    "replacement_content",
    "new_string",
    "new_str",
)
_CHUNK_TARGET_KEYS, _CHUNK_REP_KEYS, _SINGLE_REP_KEYS = (
    ("TargetContent", "Target", "old_string", "old_str"),
    ("ReplacementContent", "Replacement", "new_string", "new_str"),
    ("Replacement", "ReplacementContent", "new_string", "new_str"),
)
_TARGET_KEY_NORMS = frozenset(
    ("targetfile", "path", "filepath", "absolutepath", "notebookpath", "file")
)
_D4_SAFE_ENV_NAMES = frozenset((".env.example", ".env.template", ".env.sample"))
_D4_SECRET_DIR_PARTS = frozenset((".ssh", ".aws", ".gnupg", "nk_secret"))
_D4_SECRET_NAMES = frozenset(("id_rsa", "id_ed25519", "credentials.json"))
_SHELL_CWD_KEY_NORMS = frozenset(("cwd", "workingdirectory", "workdir"))
_SENSITIVE_CWD_PARTS = _D4_SECRET_DIR_PARTS | frozenset((".gemini", "nk_holdout", "oracle_holdout"))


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


def _is_pure_consolidate_merge_only_cmd(cmd_deobf: str) -> bool:
    _ = cmd_deobf
    return False


def _suppress_merge_only_cli_trigger(
    cmd_deobf: str, masked_low: str, has_cli: bool, has_inline: bool
) -> bool:
    if (
        has_cli
        and not has_inline
        and "--merge-only" in masked_low
        and _is_pure_consolidate_merge_only_cmd(cmd_deobf)
    ):
        return False
    return has_cli


def _has_promote_trigger(cmd_deobf: str, cmd_low: str) -> Tuple[bool, bool]:
    from _internal.nk_hook_gate.shell_redaction import _mask_balanced_prompt_payloads

    _ = cmd_low
    masked_low = _mask_balanced_prompt_payloads(cmd_deobf, cmd_deobf).replace("\\", "/").lower()
    has_cli = "win32_2pc_engine" in masked_low and any(
        fl in masked_low
        for fl in (
            "--promote-staging",
            "--commit-train",
            "--consolidate-sublanes",
            "--broker-promote-stdin",
        )
    )
    has_mcp = False
    has_inline = has_mcp or any(
        fn in masked_low
        for fn in (
            "promote_staging_to_production",
            "run_commit_train_promote",
            "consolidate_sublanes_and_promote",
            "append_commit_train_entry",
            "consolidate_post_commit",
            "close_active_tensor_session_post_commit",
            "materialize_changelog_fragments",
            "release_lane",
            "update_baseline_metrics",
        )
    )
    return _suppress_merge_only_cli_trigger(cmd_deobf, masked_low, has_cli, has_inline), has_inline


def _verify_direct_promote_cmd(
    cmd_deobf: str, cmd_low: str, project_root: Path, has_inline: bool, conv_id: str
) -> Dict[str, Any]:
    _ = cmd_deobf, project_root, has_inline, conv_id
    if "win32_2pc_engine" in cmd_low and "--broker-promote-stdin" in cmd_low:
        return {
            "decision": "deny",
            "reason_code": "BROKER_PROMOTE_STDIN_FORBIDDEN",
            "reason": "Direct agent shell execution of --broker-promote-stdin is forbidden.",
        }
    return {}


def _check_tensor_session_promote_gate(
    cmd_deobf: str,
    cmd_low: str,
    project_root: Path,
    conv_id: str = "",
    mcp_tool: str = "",
    mcp_args: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    _ = mcp_tool, mcp_args
    has_cli, has_inline = _has_promote_trigger(cmd_deobf, cmd_low)
    return (
        _verify_direct_promote_cmd(cmd_deobf, cmd_low, project_root, has_inline, conv_id)
        if (has_cli or has_inline)
        else {}
    )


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


def _simulate_patch_notes_edit(
    old_txt: str, args: Dict[str, Any], chunks: List[Any], new_content: str
) -> str:
    norm_new = str(new_content or "").replace("\r\n", "\n")
    if chunks:
        return _simulate_patch_notes_chunks(old_txt, chunks)
    if any(args.get(k) for k in _CHUNK_TARGET_KEYS):
        tgt_s = _first_nonempty_str(args, _CHUNK_TARGET_KEYS).replace("\r\n", "\n")
        rep_s = str(_first_present_arg(args, _SINGLE_REP_KEYS, norm_new)).replace("\r\n", "\n")
        return old_txt.replace(tgt_s, rep_s) if (tgt_s and tgt_s in old_txt) else rep_s
    return norm_new


def _check_patch_notes_prepend(
    cand: Path, args: Dict[str, Any], chunks: List[Any], new_content: str
) -> Dict[str, Any]:
    """
    Verifica che le modifiche a PATCH_NOTES.md preservino anchor e header storici (prepend-only).
    """
    if not cand.exists():
        return {}
    old_txt = cand.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").strip()
    anchor, old_headers = _extract_first_section(old_txt), _extract_historical_headers(old_txt)
    if not old_txt or not (anchor or old_headers):
        return {}
    sim_txt = _simulate_patch_notes_edit(old_txt, args, chunks, new_content)
    norm_sim = "\n".join(ln.strip() for ln in str(sim_txt or "").splitlines() if ln.strip())
    sim_headers_set = set(_extract_historical_headers(str(sim_txt or "")))
    if (
        not sim_txt
        or (anchor and anchor not in sim_txt and anchor not in norm_sim)
        or any(h not in sim_headers_set for h in old_headers)
    ):
        return {
            "decision": "deny",
            "reason": "PATCH_NOTES.md is prepend-only: preserve previous history.",
        }
    return {}


def _is_canonical_patch_notes(cand: Path, base_roots: Tuple[_RuntimePath, ...]) -> bool:
    cand_c = _canonical_path(cand)
    return any(
        cand_c
        in (
            _canonical_path(br / "PATCH_NOTES.md"),
            _canonical_path(br / "nk_genome" / "PATCH_NOTES.md"),
        )
        for br in base_roots
    )


def _resolve_write_cmd(args: Dict[str, Any], cli_cmd: str, tool_low: str) -> str:
    if direct := (cli_cmd or _first_nonempty_str(args, _CMD_KEYS)):
        return str(direct)
    if tool_low in ("manage_task", "send_command_input"):
        return str((args.get("Input") or args.get("input") or "") if isinstance(args, dict) else "")
    return ""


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
        if (
            isinstance(list_k, str)
            and list_k.strip().lower().replace("_", "").replace("-", "") in _NESTED_WRITE_LIST_KEYS
        ):
            n_vals, n_bad = _iter_nested_write_targets(list_v)
            out.extend(n_vals)
            conflict = conflict or n_bad
    return list(dict.fromkeys(out)), conflict


def _extract_write_inputs(
    args: Dict[str, Any], cli_target: str, cli_cmd: str, cli_content: str, tool_low: str = ""
) -> Tuple[str, str, List[Any], str]:
    target = str(cli_target or _first_nonempty_str(args, _TARGET_KEYS))
    cmd = _resolve_write_cmd(args, cli_cmd, tool_low)
    raw_chunks = (
        args.get("ReplacementChunks")
        if isinstance(args.get("ReplacementChunks"), list)
        else args.get("replacement_chunks")
    )
    chunks = raw_chunks if isinstance(raw_chunks, list) else []
    new_content = str(cli_content or _first_nonempty_str(args, _CONTENT_KEYS))
    if not new_content and chunks:
        new_content = "\n".join(
            _first_nonempty_str(c, _CHUNK_REP_KEYS) for c in chunks if isinstance(c, dict)
        )
    return target, cmd, chunks, new_content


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
                return {
                    "decision": "deny",
                    "reason_code": "LANE_ACCESS_DENIED",
                    "reason": f"Direct lane write denied ({type(exc).__name__}).",
                }
            if not ok:
                return {
                    "decision": "deny",
                    "reason_code": "LANE_ACCESS_DENIED",
                    "reason": f"Direct lane write denied ({code}).",
                }
            break
    return None


def _is_sensitive_cwd_dir(cwd_path: Path) -> bool:
    parts_low = [p.lower().rstrip(". ") for p in cwd_path.parts]
    if any(part in _SENSITIVE_CWD_PARTS for part in parts_low):
        return True
    norm = str(cwd_path).replace("\\", "/").lower().rstrip("/")
    return norm.endswith("/tests/holdout") or "/tests/holdout/" in norm


def _iter_shell_cwd_raw(args: Dict[str, Any]) -> List[str]:
    vals: List[str] = []
    for key, val in args.items():
        if not isinstance(key, str) or not val:
            continue
        if key.strip().lower().replace("_", "").replace("-", "") not in _SHELL_CWD_KEY_NORMS:
            continue
        if clean := str(val).strip():
            vals.append(clean)
    return vals


def _iter_shell_cwd_paths(args: Dict[str, Any], project_root: Path) -> List[Path]:
    return [
        _resolve_target_path(raw_cwd, project_root)
        for raw_cwd in _iter_shell_cwd_raw(args)
        if "\x00" not in raw_cwd and not _is_nt_device_namespace(raw_cwd)
    ]


def _check_single_protected_cwd(raw_cwd: str, cmd_deobf: str, project_root: Path) -> Dict[str, Any]:
    if "\x00" in raw_cwd or _is_nt_device_namespace(raw_cwd):
        return {
            "decision": "deny",
            "reason_code": "INVALID_CWD",
            "reason": "NUL byte or NT device namespace in command Cwd is forbidden.",
        }
    cwd_path = _resolve_target_path(raw_cwd, project_root)
    from _internal.nk_hook_gate.turbo_policy_guard import is_nk_hooks_write_target

    if (
        _is_protected_local_appdata_nk_path(cwd_path)
        or is_nk_hooks_write_target(cwd_path)
        or _is_sensitive_cwd_dir(cwd_path)
    ):
        return {
            "decision": "deny",
            "reason_code": "EX06_CWD_DENIED",
            "reason": "Shell command with Cwd inside protected EX-06 / nk_hooks dir is forbidden.",
        }
    if _is_nk_proget_online_target(cwd_path):
        from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_external_cmd

        if _is_safe_ro_external_cmd(cmd_deobf):
            return {}
        return {
            "decision": "deny",
            "reason_code": "NK_PROGET_ONLINE_READONLY",
            "reason": (
                "Mutating shell command with Cwd inside NK Proget/Online/ is forbidden "
                "(read-only production mirror)."
            ),
        }
    return {}


def _check_protected_cwd_shell_gate(
    args: Dict[str, Any], cmd_deobf: str, project_root: Path
) -> Dict[str, Any]:
    """Blocca shell mutanti con Cwd in Online/ e qualsiasi Cwd in EX-06 / nk_hooks / holdout."""
    for raw_cwd in _iter_shell_cwd_raw(args):
        if den := _check_single_protected_cwd(raw_cwd, cmd_deobf, project_root):
            return den
    return {}


__all__ = [
    "_CHUNK_REP_KEYS",
    "_CHUNK_TARGET_KEYS",
    "_CMD_KEYS",
    "_CONTENT_KEYS",
    "_D4_SAFE_ENV_NAMES",
    "_D4_SECRET_DIR_PARTS",
    "_D4_SECRET_NAMES",
    "_SENSITIVE_CWD_PARTS",
    "_SHELL_CWD_KEY_NORMS",
    "_SINGLE_REP_KEYS",
    "_TARGET_KEYS",
    "_TARGET_KEY_NORMS",
    "_check_direct_lane_write_access",
    "_check_patch_notes_prepend",
    "_check_protected_cwd_shell_gate",
    "_check_single_protected_cwd",
    "_check_tensor_session_promote_gate",
    "_collect_dict_write_targets",
    "_collect_top_write_targets",
    "_extract_all_write_targets",
    "_extract_write_inputs",
    "_first_nonempty_str",
    "_first_present_arg",
    "_has_promote_trigger",
    "_is_canonical_patch_notes",
    "_is_d4_secret_write_target",
    "_is_pure_consolidate_merge_only_cmd",
    "_is_sensitive_cwd_dir",
    "_is_top_target_key",
    "_iter_nested_write_targets",
    "_iter_shell_cwd_paths",
    "_iter_shell_cwd_raw",
    "_resolve_write_cmd",
    "_simulate_patch_notes_chunks",
    "_simulate_patch_notes_edit",
    "_suppress_merge_only_cli_trigger",
    "_verify_direct_promote_cmd",
    "_walk_nested_dict",
    "_walk_nested_write_value",
]
