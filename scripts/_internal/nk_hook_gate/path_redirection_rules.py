# [ROLE]: Pure-stdlib redirection target safety, staged token sanitization, and violation rules.
"""Redirection target safety, staged token sanitization, and violation classification rules."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.paths import (
    cmd_mentions_nk_proget_online,
    is_nk_proget_locale_path,
    is_unsafe_lane_staged_token,
    is_valid_lane_plan_rel_parts,
    resolve_external_project_root,
)
from _internal.nk_hook_gate.constants import (
    _PROD_DIR_PREFIXES,
    _PROTECTED_PROJECT_SEGMENTS,
    _SAFE_DIR_COMPONENTS,
    _SAFE_ROOT_FILENAMES,
    _WORKSPACE_ROOT,
    _expand_sensitive_path,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.json_io import _is_path_reparse_point
from _internal.nk_hook_gate.path_primitives import (
    _LOCK_NAMES_LOW,
    _SAFE_TEMP_MARKERS,
    _SAFE_TEMP_PREFIXES,
    _TEMP_ENV_BASE_TOKENS,
    _TEMP_ENV_SLASH_PREFIXES,
    _canonical_path,
    _cmd_mentions_protected_local_appdata,
    _deny_cabina_control_plane_ro,
    _deny_local_appdata_nk,
    _deny_online_readonly,
    _has_ancestor_reparse_escape,
    _has_ntfs_ads_stream,
    _is_blocked_outside_staging,
    _is_cabina_data_subpath,
    _is_cabina_workspace_root,
    _is_hub_sibling_cabina_target,
    _is_nk_proget_locale_target,
    _is_nk_proget_online_target,
    _is_nt_device_namespace,
    _is_protected_local_appdata_nk_path,
    _is_safe_temp_marker_path,
    _is_valid_staging_path,
    _resolve_effective_hub_root,
    _resolve_target_path,
    _strip_nt_prefix,
)

_UNSAFE_SANITIZE_SUBSTRS = ("$(", "`", ";", "|", "&", "\n", "\r")
_DYNAMIC_REDIR_TOKENS = ("`", "$(", "\n", "\r", ";", "|", "&", ">", "<", '"')
_TEMP_TOKEN_CORE = (
    r"(?:%temp%|%tmp%|\$env:temp|\$env:tmp|\$\{env:temp\}|\$\{env:tmp\}|/tmp/"
    r"|appdata/local/temp|\.gemini/antigravity/brain/)"
)
_TEMP_SANITIZE_RX = re.compile(
    rf'"[^"\n\r;|&]*?{_TEMP_TOKEN_CORE}[^"\n\r;|&]*"'
    rf"|'[^'\n\r;|&]*?{_TEMP_TOKEN_CORE}[^'\n\r;|&]*'"
    rf"|(?:^|(?<=[\s\"'=,(\[]))[^\s\"';|&,)\]]*?{_TEMP_TOKEN_CORE}[^\s\"';|&,)\]]*",
)
_STAGED_SANITIZE_RX = re.compile(
    r'"[^"\n\r;|&]*?\.staging/[^"\n\r;|&]+"'
    r"|'[^'\n\r;|&]*?\.staging/[^'\n\r;|&]+'"
    r"|(?:^|(?<=[\s\"'=,(\[]))[^\s\"';|&,)\]]*?\.staging/[^\s\"';|&,)\]]+",
)


def _is_forbidden_staged_subpath(tok: str) -> bool:
    """True per riferimenti Online o sotto-percorsi .staging/lanes/ non consentiti."""
    return cmd_mentions_nk_proget_online(tok) or is_unsafe_lane_staged_token(tok)


def _has_dynamic_redir_chars(raw_target: str) -> bool:
    inner = _strip_wrapping_quotes(raw_target)
    return any(tok in raw_target for tok in ("`", "$(", "\n", "\r")) or any(
        tok in inner for tok in _DYNAMIC_REDIR_TOKENS
    )


def _has_forbidden_redir_prefix(cleaned: str, raw_target: str, low: str) -> bool:
    """Verifica blocchi preliminari su target di redirezione."""
    is_bad_lex = (
        not cleaned
        or cleaned == "__empty_redirect__"
        or "\x00" in raw_target
        or "\x00" in cleaned
        or _is_nt_device_namespace(cleaned)
        or _is_nt_device_namespace(raw_target)
    )
    if is_bad_lex or _has_dynamic_redir_chars(raw_target) or _has_ntfs_ads_stream(cleaned):
        return True
    if ".." in low or ".wal" in low:
        return True
    return cmd_mentions_nk_proget_online(low) or _cmd_mentions_protected_local_appdata(low)


def _is_unsafe_staged_token(tok: str) -> bool:
    """Identifica token .staging/ non sanitizzabili (traversal, .wal, lane malformate o Online)."""
    return ".." in tok or ".wal" in tok or _is_forbidden_staged_subpath(tok)


def _expand_temp_env_prefix(cleaned: str) -> Optional[Path]:
    slash = cleaned.replace("\\", "/")
    low = slash.lower()
    for pfx in _TEMP_ENV_SLASH_PREFIXES:
        if low.startswith(pfx):
            tail = slash[len(pfx) :].lstrip("/")
            return Path(os.path.normpath(os.path.join(tempfile.gettempdir(), tail)))
    return None


def _temp_brain_stop_roots(lex_p: Path) -> set[Path]:
    del lex_p
    temp_raw = Path(os.path.abspath(tempfile.gettempdir()))
    stops = {temp_raw, _canonical_path(temp_raw)}
    try:
        home_raw = Path(os.path.abspath(str(Path.home())))
        stops.update((home_raw, _canonical_path(home_raw)))
    except RuntimeError:
        pass
    return stops


def _has_reparse_inside_temp_or_brain(cleaned: str) -> bool:
    lex_p = _expand_temp_env_prefix(cleaned)
    if lex_p is None:
        slash_low = cleaned.replace("\\", "/").lower()
        if slash_low.startswith(("%", "$")):
            return True
        raw_s = _strip_nt_prefix(cleaned)
        if not os.path.isabs(raw_s):
            return False
        lex_p = Path(os.path.abspath(raw_s))
    stop_keys = {str(s).lower() for s in _temp_brain_stop_roots(lex_p)}
    for node in (lex_p, *lex_p.parents):
        if str(node).lower() in stop_keys or node.parent == node:
            break
        if _is_path_reparse_point(node):
            return True
    return False


def _is_safe_diagnostics_redir(low: str, cleaned: str, project_root: Path) -> Optional[bool]:
    if low.startswith(("nk_diagnostics/", "./nk_diagnostics/")):
        return not _resolve_reparse_escape_fn()(cleaned, project_root)
    if "/nk_diagnostics/" in low:
        prefix = low.split("/nk_diagnostics/", 1)[0]
        if any(bad in (prefix + "/") for bad in _PROD_DIR_PREFIXES):
            return False
        if prefix in _TEMP_ENV_BASE_TOKENS or prefix.startswith(
            (
                *_TEMP_ENV_SLASH_PREFIXES,
                "/tmp/",  # nosec B108 # POSIX temp prefix classifier (no temp I/O)
            )
        ):
            return not _has_reparse_inside_temp_or_brain(cleaned)
    return None


def _is_root_diagnostics_path(cand: Path, base_roots: Tuple[Path, ...]) -> bool:
    for base_r in base_roots:
        if cand.is_relative_to(base_r):
            rel_parts = [p.lower().rstrip(". ") for p in cand.relative_to(base_r).parts]
            if rel_parts and rel_parts[0] == "nk_diagnostics":
                return True
    return False


def _is_d4_secret_target(cand: Path) -> bool:
    name = cand.name.lower().split(":", 1)[0].rstrip(". ")
    parts = [p.lower().rstrip(". ") for p in cand.parts]
    if any(p in (".ssh", ".aws", ".gnupg") for p in parts) or any(
        t in name for t in ("id_rsa", "id_ed25519", "credentials.json", "nk_secret")
    ):
        return True
    is_secret_env = name == ".env" or (
        name.startswith(".env.") and name not in (".env.example", ".env.sample", ".env.template")
    )
    return is_secret_env or name.endswith((".key", ".pem"))


def _has_staging_lanes_pair(parts: Tuple[str, ...]) -> bool:
    lows = [p.lower().rstrip(". ") for p in parts]
    return any(lows[i] == ".staging" and lows[i + 1] == "lanes" for i in range(len(lows) - 1))


def _is_safe_resolved_redir_cand(cand: Path, cleaned: str, project_root: Path) -> bool:
    """Valuta un target di redirezione risolto dopo i controlli lessicali preliminari."""
    if _is_blocked_outside_staging(cand) or _is_d4_secret_target(cand):
        return False
    if _is_valid_staging_path(cand, project_root):
        return not _has_staging_lanes_pair(cand.parts)
    eff_root = _resolve_effective_hub_root(project_root)
    proj_canon = _canonical_path(project_root)
    ws_root = _canonical_path(_WORKSPACE_ROOT)
    if not any(cand == br or br in cand.parents for br in (eff_root, proj_canon, ws_root)):
        temp_root = _canonical_path(tempfile.gettempdir())
        return (
            cand == temp_root or temp_root in cand.parents
        ) and not _has_reparse_inside_temp_or_brain(cleaned)
    return _is_root_diagnostics_path(cand, (eff_root, proj_canon))


def _is_safe_redirection_target(raw_target: str, project_root: Path) -> bool:
    """Verifica se una destinazione di redirezione punta a un path temp, nullo o staged sicuro."""
    cleaned = _strip_wrapping_quotes(raw_target)
    low = cleaned.replace("\\", "/").lower()
    if (
        _has_forbidden_redir_prefix(cleaned, raw_target, low)
        or _is_d4_secret_target(Path(cleaned))
        or "/windows/system32/" in low
    ):
        return False
    is_null = low in ("nul", "/dev/null", "$null")
    if _is_cabina_workspace_root(project_root) or is_null:
        return is_null
    reparse_escape_fn = _resolve_reparse_escape_fn()
    if _is_safe_temp_marker_path(low) and ".gemini/antigravity/brain/" not in low:
        return not _has_reparse_inside_temp_or_brain(cleaned) and not reparse_escape_fn(
            cleaned, project_root
        )
    if (diag_safe := _is_safe_diagnostics_redir(low, cleaned, project_root)) is not None:
        return diag_safe
    if low.startswith(("%", "$")) or reparse_escape_fn(cleaned, project_root):
        return False
    return _is_safe_resolved_redir_cand(
        _resolve_target_path(cleaned, project_root), cleaned, project_root
    )


def _replace_safe_staged_token(match: re.Match[str]) -> str:
    tok = match.group(0)
    has_bad_pfx = any(bad in tok.split(".staging/", 1)[0] for bad in _PROD_DIR_PREFIXES)
    is_unsafe = (
        _is_nt_device_namespace(tok)
        or any(s in tok for s in _UNSAFE_SANITIZE_SUBSTRS)
        or _is_unsafe_staged_token(tok)
        or _cmd_mentions_protected_local_appdata(tok)
        or has_bad_pfx
    )
    return tok if is_unsafe else " __staged_safe__ "


def _is_safe_temp_sanitize_token(norm_tok: str) -> bool:
    if norm_tok.startswith(_SAFE_TEMP_PREFIXES):
        return True
    for marker in _SAFE_TEMP_MARKERS:
        if marker in norm_tok:
            before = norm_tok.split(marker, 1)[0]
            if (not before or before.endswith("/")) and not any(
                bad in before for bad in _PROD_DIR_PREFIXES
            ):
                return True
    return False


def _replace_safe_temp_token(match: re.Match[str]) -> str:
    tok = match.group(0)
    is_unsafe = (
        _is_nt_device_namespace(tok)
        or ".." in tok
        or any(s in tok for s in _UNSAFE_SANITIZE_SUBSTRS)
        or _cmd_mentions_protected_local_appdata(tok)
        or cmd_mentions_nk_proget_online(tok)
    )
    if is_unsafe:
        return tok
    norm_tok = tok.lstrip("\"'")
    if norm_tok.startswith("./"):
        norm_tok = norm_tok[2:]
    return " __temp_safe__ " if _is_safe_temp_sanitize_token(norm_tok) else tok


def _sanitize_staged_tokens_in_cmd(cmd_low: str) -> str:
    """Rimuove dal comando shell i soli token che puntano legittimamente a .staging/ o TEMP."""
    sanitized = _STAGED_SANITIZE_RX.sub(_replace_safe_staged_token, cmd_low.replace("\\", "/"))
    return _TEMP_SANITIZE_RX.sub(_replace_safe_temp_token, sanitized)


def _is_protected_redir_path(cand: Path, cand_parts_low: List[str]) -> bool:
    """Verifica se una redirezione colpisce directory protette o percorsi NK Proget/Locale/."""
    return _is_nk_proget_locale_target(cand) or any(
        p in ("nk_external_projects", *_PROTECTED_PROJECT_SEGMENTS) for p in cand_parts_low
    )


def _classify_gov_redir_artifact(
    cand: Path, cand_parts_low: List[str], cand_name_low: str
) -> Optional[Dict[str, Any]]:
    """Blocca redirezioni shell dirette verso file lock, tensor_sessions, baseline o checkpoint."""
    if cand_name_low in _LOCK_NAMES_LOW:
        return {
            "decision": "deny",
            "reason": (
                f"Direct write to {cand.name} outside .staging/ is forbidden ([RULE-ORACLE-LOCK])."
            ),
        }
    if "nk_tracking" in cand_parts_low and (
        "tensor_sessions" in cand_parts_low or cand_name_low == "active.json"
    ):
        return {
            "decision": "deny",
            "reason": (
                "Direct shell redirection to nk_tracking/tensor_sessions/ or ACTIVE.json "
                "outside .staging/ is forbidden."
            ),
        }
    if cand_name_low == "quality_baseline.json":
        return {
            "decision": "deny",
            "reason": "Direct shell write to quality_baseline.json outside .staging/ is forbidden.",
        }
    if cand_name_low.startswith("checkpoint_") and cand_name_low.endswith(".json"):
        return {
            "decision": "deny",
            "reason": (
                "Direct shell redirection to checkpoint_*.json outside .staging/ is forbidden."
            ),
        }
    return None


def _is_non_workspace_whitelisted(cand: Path, cand_norm_posix: str) -> bool:
    """Verifica whitelist per artefatti brain/ o tempdir fuori dai confini workspace."""
    if is_nk_proget_locale_path(cand) or _is_protected_local_appdata_nk_path(cand):
        return False
    if ".gemini/antigravity/brain/" in cand_norm_posix:
        return True
    temp_root = _canonical_path(tempfile.gettempdir())
    return cand == temp_root or temp_root in cand.parents


def _is_safe_root_or_cabina_rel(rel_parts: List[str], first: str) -> bool:
    """Valuta file radice sicuri e sottodirectory nk_docs_and_setup."""
    if len(rel_parts) == 1:
        return first in _SAFE_ROOT_FILENAMES
    return (
        len(rel_parts) == 2
        and first == "nk_docs_and_setup"
        and rel_parts[1] in _SAFE_ROOT_FILENAMES
    )


def _is_rel_parts_whitelisted(raw_parts: Tuple[str, ...]) -> bool:
    """Valuta la whitelist sui segmenti relativi a una root canonica."""
    rel_parts = [p.lower().rstrip(". ") for p in raw_parts]
    if not rel_parts:
        return False
    first = rel_parts[0]
    if (
        first in _SAFE_DIR_COMPONENTS
        or first.startswith("nk_sandbox_")
        or is_valid_lane_plan_rel_parts(raw_parts)
    ):
        return True
    safe_track = (
        ["nk_tracking", "reports_and_briefs"],
        ["nk_tracking", "anchor"],
        ["nk_tracking", "sessions"],
    )
    if len(rel_parts) >= 2 and rel_parts[:2] in safe_track:
        return True
    return _is_safe_root_or_cabina_rel(rel_parts, first)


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


def _is_whitelisted_outside_staging(
    cand: Path, project_root: Path, *, raw_target: str = ""
) -> bool:
    """Verifica se un target fuori da .staging/ appartiene alla whitelist sicura (no EX-06)."""
    if _is_nt_device_namespace(raw_target) or _is_nt_device_namespace(str(cand)):
        return False
    raw_cand = cand
    cand = _canonical_path(cand)
    if _is_blocked_outside_staging(cand):
        return False
    if _is_cabina_workspace_root(project_root):
        return _is_cabina_data_subpath(raw_cand, project_root, raw_target=raw_target)
    if _is_hub_sibling_cabina_target(cand, project_root, raw_cand=raw_cand, raw_target=raw_target):
        return True
    ws_root = _canonical_path(_WORKSPACE_ROOT)
    eff_root = _resolve_effective_hub_root(project_root)
    proj_canon = _canonical_path(project_root)
    ext_root = resolve_external_project_root(cand) or resolve_external_project_root(
        cand, anchor_root=project_root
    )
    base_roots = (eff_root, proj_canon, ws_root) + (
        (_canonical_path(ext_root),) if ext_root is not None else ()
    )
    outside = not any(cand == br or br in cand.parents for br in base_roots)
    if outside and _is_non_workspace_whitelisted(cand, cand.as_posix().lower()):
        return True
    return _matches_base_roots_whitelist(cand, base_roots)


def _deny_dynamic_redir(project_root: Path) -> Dict[str, Any]:
    if _is_cabina_workspace_root(project_root):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": (
                "Dynamic or multiline shell redirection target is forbidden "
                "in Cabina Control Plane workspace."
            ),
        }
    return {
        "decision": "deny",
        "reason": "Dynamic or multiline shell redirection target is forbidden.",
    }


def _deny_empty_redir(project_root: Path) -> Dict[str, Any]:
    if _is_cabina_workspace_root(project_root):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": (
                "Malformed or empty shell redirection target is forbidden "
                "in Cabina Control Plane workspace."
            ),
        }
    return {
        "decision": "deny",
        "reason": "Malformed or empty shell redirection target is forbidden.",
    }


_ORIG_REPARSE_ESCAPE_FN = _has_ancestor_reparse_escape


def _resolve_reparse_escape_fn() -> Any:
    if _has_ancestor_reparse_escape is not _ORIG_REPARSE_ESCAPE_FN:
        return _has_ancestor_reparse_escape
    for mod_name in (
        "_internal.nk_hook_gate.target_classifier",
        "_internal.nk_hook_gate.path_safety",
    ):
        mod = sys.modules.get(mod_name)
        fn = getattr(mod, "_has_ancestor_reparse_escape", None) if mod is not None else None
        if fn is not None and fn is not _ORIG_REPARSE_ESCAPE_FN:
            return fn
    return _ORIG_REPARSE_ESCAPE_FN


def _check_redir_lex_syntax(redir_target: str, project_root: Path) -> Optional[Dict[str, Any]]:
    if redir_target == "__empty_redirect__":
        return _deny_empty_redir(project_root)
    if "\x00" in redir_target or _is_nt_device_namespace(redir_target):
        return {
            "decision": "deny",
            "reason": (
                "NT device namespace paths (\\\\.\\, GLOBALROOT, \\\\?\\Device) "
                "or NUL bytes are forbidden in redirection targets."
            ),
        }
    if _has_dynamic_redir_chars(redir_target):
        return _deny_dynamic_redir(project_root)
    if _has_ntfs_ads_stream(redir_target):
        return {
            "decision": "deny",
            "reason": "NTFS Alternate Data Streams (:) are forbidden in redirection targets.",
        }
    return None


def _check_redir_lex_preconditions(
    redir_target: str, project_root: Path
) -> Optional[Dict[str, Any]]:
    """Esegue i controlli lessicali preliminari (vuoto, ADS, EX-06, reparse) su redir_target."""
    if syn_den := _check_redir_lex_syntax(redir_target, project_root):
        return syn_den
    if _cmd_mentions_protected_local_appdata(redir_target):
        return _deny_local_appdata_nk()
    if _resolve_reparse_escape_fn()(redir_target, project_root):
        return {
            "decision": "deny",
            "reason": (
                "Symlink or reparse point escape on redirection target is forbidden (anti-TOCTOU)."
            ),
        }
    return None


def _check_redir_base_blocks(
    cand: Path,
    project_root: Path,
    *,
    strict_external: bool = False,
    conv_id: str = "",
    raw_target: str = "",
) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.turbo_policy_guard import is_out_of_workspace_write_denied

    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if cab_den := _deny_cabina_control_plane_ro(cand, project_root, raw_target=raw_target):
        return cab_den
    return is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external)


def _classify_staged_redir_target(cand: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    if _has_staging_lanes_pair(cand.parts):
        from _internal.nk_hook_gate.write_gate import _check_direct_lane_write_access

        if lane_den := _check_direct_lane_write_access(cand, conv_id):
            return lane_den
    return None


def _classify_non_staged_redir_target(
    cand: Path, cand_parts_low: List[str], project_root: Path, expanded_target: str
) -> Optional[Dict[str, Any]]:
    cand_name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")
    if cand_name_low == "patch_notes.md":
        return {
            "decision": "deny",
            "reason": (
                "Destructive shell write to PATCH_NOTES.md is forbidden; "
                "use prepend-only edit_file."
            ),
        }
    if gov_res := _classify_gov_redir_artifact(cand, cand_parts_low, cand_name_low):
        return gov_res
    if _is_whitelisted_outside_staging(cand, project_root, raw_target=expanded_target):
        return None
    if _is_protected_redir_path(cand, cand_parts_low):
        return {
            "decision": "deny",
            "reason": (
                "Shell redirection to protected directories outside .staging/ is blocked; "
                "use win32_2pc_engine.py."
            ),
        }
    eff_root = _resolve_effective_hub_root(project_root)
    proj_canon = _canonical_path(project_root)
    ws_root = _canonical_path(_WORKSPACE_ROOT)
    if any(cand == br or br in cand.parents for br in (eff_root, proj_canon, ws_root)):
        return {
            "decision": "deny",
            "reason": (
                "Default-deny: shell redirection inside project root outside .staging/ "
                "is forbidden ([RULE-00])."
            ),
        }
    return None


def _classify_redirection_target_violation(
    redir_target: str, project_root: Path, *, strict_external: bool = False, conv_id: str = ""
) -> Optional[Dict[str, Any]]:
    """Blocca redirezioni dirette verso file protetti, Online, nk_hooks, ~/.gemini o EX-06."""
    if lex_denial := _check_redir_lex_preconditions(redir_target, project_root):
        return lex_denial
    expanded_target = _expand_sensitive_path(redir_target)
    cand = _resolve_target_path(expanded_target, project_root)
    base_den = _check_redir_base_blocks(
        cand,
        project_root,
        strict_external=strict_external,
        conv_id=conv_id,
        raw_target=expanded_target,
    )
    if base_den:
        return base_den
    if _is_d4_secret_target(cand):
        return {
            "decision": "deny",
            "reason_code": "D4_SECRET_WRITE_DENIED",
            "reason": "Shell write to secret/key/env artifact is forbidden (D-04).",
        }
    if _is_valid_staging_path(cand, project_root):
        return _classify_staged_redir_target(cand, conv_id)
    cand_parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    return _classify_non_staged_redir_target(cand, cand_parts_low, project_root, expanded_target)


__all__ = [
    "_DYNAMIC_REDIR_TOKENS",
    "_STAGED_SANITIZE_RX",
    "_TEMP_SANITIZE_RX",
    "_UNSAFE_SANITIZE_SUBSTRS",
    "_check_redir_base_blocks",
    "_check_redir_lex_preconditions",
    "_check_redir_lex_syntax",
    "_classify_gov_redir_artifact",
    "_classify_non_staged_redir_target",
    "_classify_redirection_target_violation",
    "_classify_staged_redir_target",
    "_deny_dynamic_redir",
    "_deny_empty_redir",
    "_expand_temp_env_prefix",
    "_has_dynamic_redir_chars",
    "_has_forbidden_redir_prefix",
    "_has_reparse_inside_temp_or_brain",
    "_has_staging_lanes_pair",
    "_is_d4_secret_target",
    "_is_forbidden_staged_subpath",
    "_is_non_workspace_whitelisted",
    "_is_protected_redir_path",
    "_is_rel_parts_whitelisted",
    "_is_root_diagnostics_path",
    "_is_safe_diagnostics_redir",
    "_is_safe_redirection_target",
    "_is_safe_resolved_redir_cand",
    "_is_safe_root_or_cabina_rel",
    "_is_safe_temp_sanitize_token",
    "_is_unsafe_staged_token",
    "_is_whitelisted_outside_staging",
    "_matches_base_roots_whitelist",
    "_replace_safe_staged_token",
    "_replace_safe_temp_token",
    "_resolve_reparse_escape_fn",
    "_sanitize_staged_tokens_in_cmd",
    "_temp_brain_stop_roots",
]
