"""Helper estratti per write_gate.py (argomenti, PATCH_NOTES.md e gate promote)."""

from __future__ import annotations

from pathlib import Path as _RuntimePath
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from _internal.nk_hook_gate.json_io import _extract_first_section, _extract_historical_headers
from _internal.nk_hook_gate.lane_write_guard import (
    _is_merge_only_consolidate_words, _resolve_and_verify_pair, verify_promote_targets_with_lanes,
)
from _internal.nk_hook_gate.orchestration_gate import extract_manage_task_send_input_cmd
from _internal.nk_hook_gate.path_safety import _canonical_path, _resolve_effective_hub_root, _resolve_target_path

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


def _list_staged_rel_paths(stg_dir: Path, excl_lanes: bool) -> List[str]:
    """Elenca i percorsi relativi attivi in staging senza importare broker_proofs."""
    from _internal.nk_common.lane_paths import is_lane_container_entry
    from _internal.nk_common.staging_manifest import is_reparse_entry
    from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest
    from _internal.win32_2pc_engine.constants import IGNORED_STAGING_SUFFIXES

    rels: List[str] = []
    for fp in sorted(stg_dir.rglob("*")):
        if not fp.is_file() or "__pycache__" in fp.parts:
            continue
        rel = fp.relative_to(stg_dir)
        if (excl_lanes and is_lane_container_entry(rel.parts)) or rel.as_posix() in (".gitkeep", ".deleted_files.json") or fp.suffix.lower() in IGNORED_STAGING_SUFFIXES:
            continue
        rels.append(rel.as_posix())
    del_man = stg_dir / ".deleted_files.json"
    if is_reparse_entry(del_man):
        raise ValueError(f"Reparse point vietato su .deleted_files.json: {del_man}")
    if del_man.is_file():
        rels.extend(parse_deleted_files_manifest(del_man))
    return rels


def _is_mcp_promote_tier_a(root_cand: Path, raw_lane: Optional[str], raw_stg: Optional[str]) -> bool:
    from _internal.nk_common.lane_paths import resolve_staging_dir
    from _internal.win32_2pc_engine.tier_classifier import _classify_single_path, _is_hub_repository_root, _normalize_clean_rel, classify_staging_tier

    stg_dir, eff_lane = resolve_staging_dir(root_cand, lane_id=raw_lane, staging_dir=raw_stg)
    rels = _list_staged_rel_paths(stg_dir, excl_lanes=(eff_lane is None and stg_dir.name == ".staging")) if stg_dir.is_dir() else []
    if not rels:
        return False
    is_hub = _is_hub_repository_root(root_cand)
    if any(_classify_single_path(*_normalize_clean_rel(r), set(), is_hub=is_hub)[0] != "TIER_A" for r in rels):
        return False
    return (not any(r.lower().endswith(".py") for r in rels)) if is_hub else (str(classify_staging_tier(root_cand, rels, staging_dir=stg_dir).get("effective_tier")) == "TIER_A")


def _verify_mcp_slot_if_needed(root_cand: Path, raw_lane: Optional[str], raw_stg: Optional[str]) -> None:
    if not _is_mcp_promote_tier_a(root_cand, raw_lane, raw_stg):
        _resolve_and_verify_pair(root_cand, raw_lane, raw_stg)


def _verify_mcp_sovereign_promote(mcp_args: Dict[str, Any], project_root: Path, conv_id: str) -> Dict[str, Any]:
    """Verifica Tensor-RSI slot (solo TIER_B+) e lane ownership per nk_promote_and_refreeze."""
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
        _verify_mcp_slot_if_needed(root_cand, raw_lane, raw_stg)
    except (TwoPhaseCommitError, ValueError, OSError) as exc:
        return {"decision": "deny", "reason_code": "ACTIVE_TENSOR_SESSION_UNAPPROVED", "reason": f"Promozione staging MCP bloccata: {exc}"}
    return {}


def _is_pure_consolidate_merge_only_cmd(cmd_deobf: str) -> bool:
    from _internal.nk_hook_gate.constants_patterns import has_win32_2pc_promote_tokens
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments, _tokenize_shell_tokens, _unwrap_shell_subcommands

    saw_merge_cons = False
    for cand in (cmd_deobf, *_unwrap_shell_subcommands(cmd_deobf)):
        for seg in _split_shell_segments(cand) or [cand]:
            toks = _tokenize_shell_tokens(seg)
            if toks is None:
                return False
            words = [u for _, u, _ in toks]
            if has_win32_2pc_promote_tokens(words):
                if not _is_merge_only_consolidate_words(words):
                    return False
                saw_merge_cons = True
    return saw_merge_cons


def _suppress_merge_only_cli_trigger(cmd_deobf: str, masked_low: str, has_cli: bool, has_inline: bool) -> bool:
    if has_cli and not has_inline and "--merge-only" in masked_low and _is_pure_consolidate_merge_only_cmd(cmd_deobf):
        return False
    return has_cli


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
    return _suppress_merge_only_cli_trigger(cmd_deobf, masked_low, has_cli, has_inline), has_inline


def _verify_direct_promote_cmd(
    cmd_deobf: str, cmd_low: str, project_root: Path, has_inline: bool, conv_id: str,
) -> Dict[str, Any]:
    if "win32_2pc_engine" in cmd_low and "--broker-promote-stdin" in cmd_low:
        return {"decision": "deny", "reason_code": "BROKER_PROMOTE_STDIN_FORBIDDEN", "reason": "Direct agent shell execution of --broker-promote-stdin is forbidden; use nk-sovereign-mcp nk_promote_and_refreeze."}
    return verify_promote_targets_with_lanes(cmd_deobf, project_root, has_inline, _extract_promote_root_candidates, conv_id=conv_id)


def _check_tensor_session_promote_gate(
    cmd_deobf: str, cmd_low: str, project_root: Path, conv_id: str = "",
    mcp_tool: str = "", mcp_args: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Blocca --promote-staging, --commit-train, --consolidate-sublanes, --broker-promote-stdin e promote inline/MCP."""
    if mcp_tool.lower() == "nk_promote_and_refreeze":
        return _verify_mcp_sovereign_promote(mcp_args or {}, project_root, conv_id)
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
    return str(cli_cmd or _first_nonempty_str(args, _CMD_KEYS) or extract_manage_task_send_input_cmd(tool_low, args, cli_cmd))


def _extract_write_inputs(args: Dict[str, Any], cli_target: str, cli_cmd: str, cli_content: str, tool_low: str = "") -> Tuple[str, str, List[Any], str]:
    target = str(cli_target or _first_nonempty_str(args, _TARGET_KEYS))
    cmd = _resolve_write_cmd(args, cli_cmd, tool_low)
    raw_chunks = args.get("ReplacementChunks") if isinstance(args.get("ReplacementChunks"), list) else args.get("replacement_chunks")
    chunks = raw_chunks if isinstance(raw_chunks, list) else []
    new_content = str(cli_content or _first_nonempty_str(args, _CONTENT_KEYS))
    if not new_content and chunks:
        new_content = "\n".join(_first_nonempty_str(c, _CHUNK_REP_KEYS) for c in chunks if isinstance(c, dict))
    return target, cmd, chunks, new_content
