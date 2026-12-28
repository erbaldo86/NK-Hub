# [ROLE]: Facade for path safety, Cabina leaf write guard (ADR-0064), and redirection rules.
"""
Canonicalizzazione percorsi, blocco NTFS ADS/reparse, Online/EX-06 lock, redirezioni e whitelist.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

from _internal.nk_common import NK_LOCK_FILENAMES
from _internal.nk_common.paths import (
    cmd_mentions_external_project,
    cmd_mentions_nk_proget_online,
    is_external_projects_staging_path,
    is_nk_proget_locale_path,
    is_nk_proget_online_path,
    is_unsafe_lane_staged_token,
    is_valid_lane_plan_rel_parts,
    is_valid_lane_subpath_no_reparse,
    resolve_external_project_root,
    strip_staging_rel_parts,
)
from _internal.nk_hook_gate.constants import (
    _PROD_DIR_PREFIXES,
    _PROTECTED_PROJECT_SEGMENTS,
    _PROTECTED_ROOT_FILENAMES,
    _SAFE_DIR_COMPONENTS,
    _SAFE_ROOT_FILENAMES,
    _WORKSPACE_ROOT,
    _expand_sensitive_path,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.json_io import _is_path_reparse_point
from _internal.nk_hook_gate.path_primitives import (
    _CABINA_BIN_DENY_EXTS,
    _CABINA_DATA_DIRS,
    _CABINA_DATA_EXTS,
    _CABINA_EXEC_EXTS,
    _CABINA_MARKER,
    _LOCAL_APPDATA_NK_RE,
    _LOCK_NAMES_LOW,
    _PS_ENV_PREFIX_RE,
    _SAFE_TEMP_MARKERS,
    _SAFE_TEMP_PREFIXES,
    _TEMP_ENV_BASE_TOKENS,
    _TEMP_ENV_SLASH_PREFIXES,
    _build_lexical_target_path,
    _canonical_path,
    _check_dotdot_reparse_if_non_cabina,
    _cmd_mentions_external_project,
    _cmd_mentions_nk_proget_online,
    _cmd_mentions_protected_local_appdata,
    _deny_cabina_control_plane_ro,
    _deny_local_appdata_nk,
    _deny_online_readonly,
    _has_ancestor_reparse_escape,
    _has_cabina_marker_at,
    _has_cabina_subpath_link_or_hardlink,
    _has_hardlink,
    _has_ntfs_ads_stream,
    _has_reparse_between,
    _has_sibling_cabina_reparse,
    _has_unnorm_reparse_before_dotdot,
    _is_allowed_cabina_rel,
    _is_ascii_drive_prefix,
    _is_blocked_outside_staging,
    _is_cabina_data_subpath,
    _is_cabina_workspace_root,
    _is_hub_sibling_cabina_target,
    _is_nk_proget_locale_target,
    _is_nk_proget_online_target,
    _is_nt_device_namespace,
    _is_protected_local_appdata_nk_path,
    _is_real_hub_root,
    _is_reparse_escaping_target,
    _is_safe_temp_marker_path,
    _is_valid_external_staging_path,
    _is_valid_staging_path,
    _iter_protected_local_appdata_roots,
    _lex_targets_for_raw,
    _reparse_walk_base,
    _resolve_effective_hub_root,
    _resolve_target_path,
    _safe_home_posix_share,
    _step_reparse_walk_part,
    _strip_nt_prefix,
    _walk_reparse_ancestors,
)
from _internal.nk_hook_gate.path_redirection_rules import (
    _DYNAMIC_REDIR_TOKENS,
    _TEMP_SANITIZE_RX,
    _UNSAFE_SANITIZE_SUBSTRS,
    _check_redir_base_blocks,
    _check_redir_lex_preconditions,
    _classify_gov_redir_artifact,
    _classify_redirection_target_violation,
    _deny_dynamic_redir,
    _expand_temp_env_prefix,
    _has_dynamic_redir_chars,
    _has_forbidden_redir_prefix,
    _has_reparse_inside_temp_or_brain,
    _is_d4_secret_target,
    _is_forbidden_staged_subpath,
    _is_non_workspace_whitelisted,
    _is_protected_redir_path,
    _is_rel_parts_whitelisted,
    _is_root_diagnostics_path,
    _is_safe_diagnostics_redir,
    _is_safe_redirection_target,
    _is_safe_root_or_cabina_rel,
    _is_unsafe_staged_token,
    _is_whitelisted_outside_staging,
    _matches_base_roots_whitelist,
    _sanitize_staged_tokens_in_cmd,
    _temp_brain_stop_roots,
)


def _is_temp_root_path(path: Path) -> bool:
    """Verifica se il percorso risiede sotto TEMP locale o directory pytest-of-* (mai EX-06)."""
    if _is_protected_local_appdata_nk_path(path):
        return False
    canon_str = _canonical_path(path).as_posix().lower().rstrip("/") + "/"
    temp_markers = (
        "/appdata/local/temp/",
        "/tmp/",  # nosec B108 # path-classification literal (no temp I/O)
        "/pytest-of-",
    )
    if any(m in canon_str for m in temp_markers):
        return True
    temp_cands = [tempfile.gettempdir()] + [
        val for k in ("TEMP", "TMP", "TMPDIR") if (val := os.environ.get(k, "").strip())
    ]
    try:
        from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir

        temp_cands.append(str(resolve_local_appdata_dir() / "Temp"))
    except (ImportError, OSError):
        if la := os.environ.get("LOCALAPPDATA", "").strip():
            temp_cands.append(os.path.join(la, "Temp"))
    p_canon = _canonical_path(path)
    return any(
        (tc_c := _canonical_path(tc)) == p_canon or tc_c in p_canon.parents for tc in temp_cands
    )


def _is_any_cabina_path(cand: Path, project_root: Path) -> bool:
    """True se cand ricade in NK_Cabina (workspace Cabina o sibling <parent_hub>/NK_Cabina)."""
    cand_c = _canonical_path(cand)
    if _is_cabina_workspace_root(project_root):
        root_c = _canonical_path(project_root)
        if cand_c == root_c or root_c in cand_c.parents:
            return True
    cab_dir = _canonical_path(_resolve_effective_hub_root(project_root).parent / "NK_Cabina")
    if cand_c == cab_dir or cab_dir in cand_c.parents:
        return True
    return any(p.lower().rstrip(". ") == "nk_cabina" for p in cand_c.parts)


def _deny_leaf_cabina_write(
    cand: Path, project_root: Path, *, is_leaf: bool = False
) -> Optional[Dict[str, Any]]:
    """Blocca scritture su NK_Cabina/* esclusivamente quando is_leaf=True (sub-agenti foglia)."""
    if is_leaf and _is_any_cabina_path(cand, project_root):
        return {
            "decision": "deny",
            "reason_code": "LEAF_CABINA_WRITE_DENIED",
            "reason": (
                "Leaf subagents cannot write to NK_Cabina/*; "
                "control-plane mutations belong to top-level orchestrator."
            ),
        }
    return None


__all__ = [
    "NK_LOCK_FILENAMES",
    "_CABINA_BIN_DENY_EXTS",
    "_CABINA_DATA_DIRS",
    "_CABINA_DATA_EXTS",
    "_CABINA_EXEC_EXTS",
    "_CABINA_MARKER",
    "_DYNAMIC_REDIR_TOKENS",
    "_LOCAL_APPDATA_NK_RE",
    "_LOCK_NAMES_LOW",
    "_PROD_DIR_PREFIXES",
    "_PROTECTED_PROJECT_SEGMENTS",
    "_PROTECTED_ROOT_FILENAMES",
    "_PS_ENV_PREFIX_RE",
    "_SAFE_DIR_COMPONENTS",
    "_SAFE_ROOT_FILENAMES",
    "_SAFE_TEMP_MARKERS",
    "_SAFE_TEMP_PREFIXES",
    "_TEMP_ENV_BASE_TOKENS",
    "_TEMP_ENV_SLASH_PREFIXES",
    "_TEMP_SANITIZE_RX",
    "_UNSAFE_SANITIZE_SUBSTRS",
    "_WORKSPACE_ROOT",
    "_build_lexical_target_path",
    "_canonical_path",
    "_check_dotdot_reparse_if_non_cabina",
    "_check_redir_base_blocks",
    "_check_redir_lex_preconditions",
    "_classify_gov_redir_artifact",
    "_classify_redirection_target_violation",
    "_cmd_mentions_external_project",
    "_cmd_mentions_nk_proget_online",
    "_cmd_mentions_protected_local_appdata",
    "_deny_cabina_control_plane_ro",
    "_deny_dynamic_redir",
    "_deny_leaf_cabina_write",
    "_deny_local_appdata_nk",
    "_deny_online_readonly",
    "_expand_sensitive_path",
    "_expand_temp_env_prefix",
    "_has_ancestor_reparse_escape",
    "_has_cabina_marker_at",
    "_has_cabina_subpath_link_or_hardlink",
    "_has_dynamic_redir_chars",
    "_has_forbidden_redir_prefix",
    "_has_hardlink",
    "_has_ntfs_ads_stream",
    "_has_reparse_between",
    "_has_reparse_inside_temp_or_brain",
    "_has_sibling_cabina_reparse",
    "_has_unnorm_reparse_before_dotdot",
    "_is_allowed_cabina_rel",
    "_is_any_cabina_path",
    "_is_ascii_drive_prefix",
    "_is_blocked_outside_staging",
    "_is_cabina_data_subpath",
    "_is_cabina_workspace_root",
    "_is_d4_secret_target",
    "_is_forbidden_staged_subpath",
    "_is_hub_sibling_cabina_target",
    "_is_nk_proget_locale_target",
    "_is_nk_proget_online_target",
    "_is_non_workspace_whitelisted",
    "_is_nt_device_namespace",
    "_is_path_reparse_point",
    "_is_protected_local_appdata_nk_path",
    "_is_protected_redir_path",
    "_is_real_hub_root",
    "_is_rel_parts_whitelisted",
    "_is_reparse_escaping_target",
    "_is_root_diagnostics_path",
    "_is_safe_diagnostics_redir",
    "_is_safe_redirection_target",
    "_is_safe_root_or_cabina_rel",
    "_is_safe_temp_marker_path",
    "_is_temp_root_path",
    "_is_unsafe_staged_token",
    "_is_valid_external_staging_path",
    "_is_valid_staging_path",
    "_is_whitelisted_outside_staging",
    "_iter_protected_local_appdata_roots",
    "_lex_targets_for_raw",
    "_matches_base_roots_whitelist",
    "_reparse_walk_base",
    "_resolve_effective_hub_root",
    "_resolve_target_path",
    "_safe_home_posix_share",
    "_sanitize_staged_tokens_in_cmd",
    "_step_reparse_walk_part",
    "_strip_nt_prefix",
    "_strip_wrapping_quotes",
    "_temp_brain_stop_roots",
    "_walk_reparse_ancestors",
    "cmd_mentions_external_project",
    "cmd_mentions_nk_proget_online",
    "is_external_projects_staging_path",
    "is_nk_proget_locale_path",
    "is_nk_proget_online_path",
    "is_unsafe_lane_staged_token",
    "is_valid_lane_plan_rel_parts",
    "is_valid_lane_subpath_no_reparse",
    "resolve_external_project_root",
    "strip_staging_rel_parts",
]
