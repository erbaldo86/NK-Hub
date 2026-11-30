"""Canonicalizzazione percorsi, blocco NTFS ADS/reparse, Online/EX-06 lock e whitelist staging."""

from __future__ import annotations

import os  # noqa: F401
import re
from pathlib import Path
from typing import Optional, Tuple

from _internal.nk_common.lane_paths import (
    is_unsafe_lane_staged_token,  # noqa: F401
    is_valid_lane_plan_rel_parts,  # noqa: F401
    is_valid_lane_subpath_no_reparse,
    strip_staging_rel_parts,
)
from _internal.nk_common.paths import (
    cmd_mentions_external_project,  # noqa: F401
    cmd_mentions_nk_proget_online,  # noqa: F401
    is_external_projects_staging_path,  # noqa: F401
    is_nk_proget_locale_path,  # noqa: F401
    is_nk_proget_online_path,
    resolve_external_project_root,
)
from _internal.nk_hook_gate.constants import (
    _PROD_DIR_PREFIXES,
    _WORKSPACE_ROOT,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.path_safety_helpers import (  # noqa: F401
    _PS_ENV_PREFIX_RE,
    _SAFE_TEMP_MARKERS,
    _SAFE_TEMP_PREFIXES,
    _canonical_path,
    _cmd_mentions_external_project,
    _cmd_mentions_nk_proget_online,
    _cmd_mentions_protected_local_appdata,
    _deny_local_appdata_nk,
    _deny_online_readonly,
    _has_ancestor_reparse_escape,
    _has_forbidden_redir_prefix,
    _has_ntfs_ads_stream,
    _is_forbidden_staged_subpath,
    _is_nk_proget_locale_target,
    _is_nk_proget_online_target,
    _is_non_workspace_whitelisted,
    _is_protected_local_appdata_nk_path,
    _is_rel_parts_whitelisted,
    _is_reparse_escaping_target,
    _is_safe_temp_marker_path,
    _is_unsafe_staged_token,
    _is_valid_external_staging_path,
    _resolve_effective_hub_root,
    _resolve_target_path,
)

_TEMP_SANITIZE_RX = re.compile(
    r'"[^"\n\r;|&]*?(?:%temp%|%tmp%|\$env:temp|\$env:tmp|\$\{env:temp\}|\$\{env:tmp\}|/tmp/|appdata/local/temp|\.gemini/antigravity/brain/)[^"\n\r;|&]*"'
    r"|'[^'\n\r;|&]*?(?:%temp%|%tmp%|\$env:temp|\$env:tmp|\$\{env:temp\}|\$\{env:tmp\}|/tmp/|appdata/local/temp|\.gemini/antigravity/brain/)[^'\n\r;|&]*'"
    r"|(?:^|(?<=[\s\"'=,(\[]))[^\s\"';|&,)\]]*?(?:%temp%|%tmp%|\$env:temp|\$env:tmp|\$\{env:temp\}|\$\{env:tmp\}|/tmp/|appdata/local/temp|\.gemini/antigravity/brain/)[^\s\"';|&,)\]]*",
)


def _is_valid_staging_path(cand: Path, project_root: Path) -> bool:
    """Verifica che il percorso canonico risieda realmente sotto .staging/ di Hub, bridge o Locale."""
    stg_idx, _rel, _lane = strip_staging_rel_parts(cand.parts)
    if stg_idx >= 0:
        raw_stg = Path(*cand.parts[: stg_idx + 1])
        if not is_valid_lane_subpath_no_reparse(cand, raw_stg):
            return False
    cand_res = _canonical_path(cand)
    if is_nk_proget_online_path(cand_res) or _is_protected_local_appdata_nk_path(cand_res):
        return False
    root_res = _canonical_path(project_root)
    hub_res = _resolve_effective_hub_root(root_res)
    ws_res = _canonical_path(_WORKSPACE_ROOT)
    for base_root in (root_res, hub_res, root_res / "NK_Hub", ws_res):
        staging_root = _canonical_path(base_root / ".staging")
        if cand_res == staging_root or staging_root in cand_res.parents:
            return is_valid_lane_subpath_no_reparse(cand_res, staging_root)
        if base_root.name.lower() == "nk_hub":
            parent_bridge_stg = _canonical_path(
                base_root.parent / ".staging" / ".agents" / "AGENTS.md"
            )
            parent_bridge_dir = parent_bridge_stg.parent
            if cand_res in (
                parent_bridge_stg,
                parent_bridge_dir,
                parent_bridge_dir.parent,
            ):
                return True
    return _is_valid_external_staging_path(cand_res)


def _is_safe_diagnostics_redir(low: str, cleaned: str, project_root: Path) -> Optional[bool]:
    if low.startswith(("nk_diagnostics/", "./nk_diagnostics/")):
        return not _has_ancestor_reparse_escape(cleaned, project_root)
    if "/nk_diagnostics/" in low:
        prefix = low.split("/nk_diagnostics/", 1)[0]
        if any(bad in (prefix + "/") for bad in _PROD_DIR_PREFIXES):
            return False
        if prefix.startswith(("%temp%", "%tmp%", "$env:temp", "$env:tmp", "${env:temp}", "${env:tmp}", "/tmp")):
            return True
    return None


def _is_safe_redirection_target(raw_target: str, project_root: Path) -> bool:
    """Verifica se una destinazione di redirezione o output punta a un path temporaneo, nullo o staged sicuro."""
    cleaned = _strip_wrapping_quotes(raw_target)
    low = cleaned.replace("\\", "/").lower()
    if _has_forbidden_redir_prefix(cleaned, raw_target, low):
        return False
    if low in ("nul", "/dev/null", "$null") or _is_safe_temp_marker_path(low):
        return True
    if (diag_safe := _is_safe_diagnostics_redir(low, cleaned, project_root)) is not None:
        return diag_safe
    if low.startswith(("%", "$")) or _has_ancestor_reparse_escape(cleaned, project_root):
        return False
    cand = _resolve_target_path(cleaned, project_root)
    if _is_blocked_outside_staging(cand):
        return False
    if _is_valid_staging_path(cand, project_root):
        return True
    eff_root = _resolve_effective_hub_root(project_root)
    proj_canon = _canonical_path(project_root)
    ws_root = _canonical_path(_WORKSPACE_ROOT)
    in_repo = any(
        cand == br or br in cand.parents for br in (eff_root, proj_canon, ws_root)
    )
    if not in_repo:
        import tempfile

        temp_root = _canonical_path(tempfile.gettempdir())
        if cand == temp_root or temp_root in cand.parents:
            return True
        if "nk_diagnostics" in [p.lower().rstrip(". ") for p in cand.parts]:
            return True
        return False
    for base_r in (eff_root, proj_canon):
        if cand == base_r or base_r in cand.parents:
            try:
                rel_parts = [
                    p.lower().rstrip(". ") for p in cand.relative_to(base_r).parts
                ]
                if rel_parts and rel_parts[0] == "nk_diagnostics":
                    return True
            except ValueError:
                continue
    return False


def _sanitize_staged_tokens_in_cmd(cmd_low: str) -> str:
    """Rimuove dal comando shell i soli token che puntano legittimamente a .staging/ o %TEMP%/%TMP%."""

    def _repl(match: re.Match[str]) -> str:
        tok = match.group(0)
        if _is_unsafe_staged_token(tok):
            return tok
        prefix = tok.split(".staging/", 1)[0]
        if any(bad in prefix for bad in _PROD_DIR_PREFIXES):
            return tok
        return " __staged_safe__ "

    def _repl_temp(match: re.Match[str]) -> str:
        tok = match.group(0)
        if ".." in tok or _cmd_mentions_protected_local_appdata(tok):
            return tok
        norm_tok = tok.lstrip("./\"'")
        if norm_tok.startswith(("%temp%", "%tmp%", "$env:temp", "$env:tmp", "${env:temp}", "${env:tmp}", "/tmp/")):
            return " __temp_safe__ "
        for marker in ("appdata/local/temp", ".gemini/antigravity/brain/"):
            if marker in norm_tok:
                prefix = norm_tok.split(marker, 1)[0]
                if not any(bad in prefix for bad in _PROD_DIR_PREFIXES):
                    return " __temp_safe__ "
        return tok

    norm_cmd = cmd_low.replace("\\", "/")
    sanitized = re.sub(
        r'"[^"\n\r;|&]*?\.staging/[^"\n\r;|&]+"'
        r"|'[^'\n\r;|&]*?\.staging/[^'\n\r;|&]+'"
        r"|(?:^|(?<=[\s\"'=,(\[]))[^\s\"';|&,)\]]*?\.staging/[^\s\"';|&,)\]]+",
        _repl,
        norm_cmd,
    )
    return _TEMP_SANITIZE_RX.sub(_repl_temp, sanitized)


def _is_blocked_outside_staging(cand: Path) -> bool:
    """Esclude Online read-only e LocalAppData/AppData protetti dalla whitelist."""
    return is_nk_proget_online_path(cand) or _is_protected_local_appdata_nk_path(cand)


def _matches_base_roots_whitelist(cand: Path, base_roots: Tuple[Path, ...]) -> bool:
    for base_r in base_roots:
        if cand == base_r or base_r in cand.parents:
            try:
                raw_parts = cand.relative_to(base_r).parts
            except ValueError:
                continue
            if _is_rel_parts_whitelisted(raw_parts):
                return True
    return False


def _is_whitelisted_outside_staging(cand: Path, project_root: Path) -> bool:
    """Verifica se un target fuori da .staging/ appartiene alla whitelist esplicita e sicura (escludendo EX-06)."""
    cand = _canonical_path(cand)
    if _is_blocked_outside_staging(cand):
        return False
    cand_norm_posix = cand.as_posix().lower()
    ws_root = _canonical_path(_WORKSPACE_ROOT)
    eff_root = _resolve_effective_hub_root(project_root)
    proj_canon = _canonical_path(project_root)
    ext_root = resolve_external_project_root(cand) or resolve_external_project_root(cand, anchor_root=project_root)
    ext_canon = _canonical_path(ext_root) if ext_root is not None else None
    base_roots = (eff_root, proj_canon, ws_root) + ((ext_canon,) if ext_canon is not None else ())
    if not any(cand == br or br in cand.parents for br in base_roots):
        if _is_non_workspace_whitelisted(cand, cand_norm_posix):
            return True
    return _matches_base_roots_whitelist(cand, base_roots)
