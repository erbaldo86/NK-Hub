# [ROLE]: Leaf helpers for CLI root resolution, staging fast-path, and RO confidentiality prefilter.
"""Helper foglia pure-stdlib per risoluzione root, fast-path staging e pre-check RO CLI."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any, Dict, Mapping, Optional

from _internal.nk_hook_gate.json_io import _is_path_reparse_point

if TYPE_CHECKING:
    from pathlib import Path
else:
    Path = Any

_STAGING_FAST_TOOLS = frozenset(
    (
        "write_file",
        "edit_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
    )
)
_STAGING_TARGET_KEYS = (
    "TargetFile",
    "target_file",
    "Path",
    "path",
    "AbsolutePath",
    "absolute_path",
    "file_path",
    "filePath",
    "NotebookPath",
    "notebook_path",
    "file",
    "target",
)
_STAGING_CMD_KEYS = ("CommandLine", "command_line", "command", "cmd")
_STAGING_SENSITIVE_TOKENS = (
    "nk_genome/plans",
    "patch_notes.md",
    "lock.json",
    "active.json",
    "oracle_holdout",
    "holdout",
    "nk proget/online",
    ".deleted_files.json",
    "nk_hooks",
    "nk_parallel",
    "nk_mission_hub",
    ".env",
    ".key",
    ".pem",
    ".ssh",
    ".aws",
    ".gnupg",
    "id_rsa",
    "id_ed25519",
    "credentials",
    "nk_secret",
)
_RO_FAST_PATH_KEYS = (
    "TargetFile",
    "target_file",
    "Path",
    "path",
    "AbsolutePath",
    "absolute_path",
    "file_path",
    "filePath",
    "SearchPath",
    "search_path",
    "searchPath",
    "SearchDirectory",
    "search_directory",
    "searchDirectory",
    "DirectoryPath",
    "directory_path",
    "directoryPath",
    "file",
    "target",
    "Includes",
    "includes",
    "Pattern",
    "pattern",
    "Glob",
    "glob",
)
_RO_SENSITIVE_MARKERS = (
    ".gemini/config",
    "holdout",
    "appdata",
    "nk_holdout",
    "nk_tracking",
    "~",
    "%",
    "$",
    "..",
    "oracle_lock",
    "governance_lock",
    "tensor_rsi_lock",
    "commit_train",
    "tensor_sessions",
    ".ssh",
    ".aws",
    ".gnupg",
    "id_rsa",
    "id_ed25519",
    "credentials",
    "nk_secret",
    ".env",
    ".key",
    ".pem",
)
_RO_QUERY_HINTS = (
    "/",
    "\\",
    "~",
    "%",
    "$",
    "gemini",
    "holdout",
    ".ssh",
    ".aws",
    "governance_lock",
    "tensor_rsi_lock",
    ".env",
)
_EX06_ENV_KEYS = (
    "NK_HOLDOUT_DIR",
    "NK_COMMIT_TRAIN_DIR",
    "NK_TEST_EX06_ROOT",
    "NK_COMMIT_TRAIN_HMAC_KEY_PATH",
    "NK_SESSION_GRANT_HMAC_KEY_PATH",
    "NK_REPORT_SIGNING_HMAC_KEY_PATH",
    "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH",
    "NK_COMMAND_LEDGER_PATH",
    "NK_JOURNAL_V3_HMAC_KEY_PATH",
    "NK_ROLLBACK_SNAPSHOTS_DIR",
    "NK_TENSOR_RSI_HMAC_KEY_PATH",
    "NK_HOLDOUT_HMAC_KEY_PATH",
    "NK_CANARY_HMAC_SECRET",
    "NK_GOVERNANCE_HMAC_KEY_PATH",
)
_STAGING_NESTED_WRITE_KEYS = frozenset(
    ("edits", "files", "targets", "changes", "operations", "patches", "replacementchunks")
)
_STAGING_TARGET_KEY_NORMS = frozenset(
    ("targetfile", "path", "filepath", "absolutepath", "notebookpath", "file")
)


def _strip_verified_hub_repo_rel(raw_path: str, hub_root: Any) -> str:
    clean = str(raw_path or "").replace("\\", "/")
    base = str(hub_root or "").replace("\\", "/").rstrip("/")
    if base and clean.lower().startswith(base.lower() + "/"):
        return clean[len(base) + 1 :].lstrip("/")
    return clean.lstrip("./")


def _match_candidate_hub_root(cand_p: Path) -> Optional[Path]:
    """Seleziona cand_p o cand_p/NK_Hub privilegiando scripts/ prima di .staging/."""
    nk_sub = cand_p / "NK_Hub"
    for marker in ("scripts", ".staging"):
        if (cand_p / marker).is_dir():
            return cand_p
        if (nk_sub / marker).is_dir():
            return nk_sub.resolve()
    return None


def _collect_proj_root_candidates(payload: Dict[str, Any]) -> list[str]:
    candidates: list[str] = []
    for ws_key in ("workspacePaths", "workspace_paths"):
        ws_paths = payload.get(ws_key)
        if isinstance(ws_paths, (list, tuple)):
            candidates.extend(
                item.strip() for item in ws_paths if isinstance(item, str) and item.strip()
            )
    for key in (
        "projectRoot",
        "project_root",
        "workspacePath",
        "workspace_path",
        "workspace_root",
        "cwd",
    ):
        if isinstance(val := payload.get(key), str) and val.strip():
            candidates.append(val.strip())
    return candidates


def _clean_raw_root(raw_root: Optional[str]) -> Optional[str]:
    cleaned = raw_root.strip() if isinstance(raw_root, str) else ""
    return cleaned if (cleaned and "\x00" not in cleaned) else None


def _resolve_existing_dir(raw_c: str) -> Optional[Path]:
    from pathlib import Path

    if "\x00" in raw_c:
        return None
    try:
        cand_p = Path(raw_c).resolve()
        return cand_p if cand_p.is_dir() else None
    except (OSError, ValueError):
        return None


def _resolve_cabina_cand_dir(raw_c: str) -> Optional[Path]:
    from pathlib import Path

    real_p = _resolve_existing_dir(raw_c)
    if real_p is None:
        return None
    marker = real_p / ".cabina_control_plane"
    if marker.is_file() and not _is_path_reparse_point(marker):
        return Path(os.path.abspath(raw_c))
    return None


def _find_payload_cabina_root(payload: Optional[Dict[str, Any]]) -> Optional[Path]:
    env_root = os.environ.get("NK_PROJECT_ROOT", "").strip()
    if env_root and (cab_env := _resolve_cabina_cand_dir(env_root)) is not None:
        return cab_env
    if not isinstance(payload, dict):
        return None
    for raw_c in _collect_proj_root_candidates(payload):
        if (cab_p := _resolve_cabina_cand_dir(raw_c)) is not None:
            return cab_p
    return None


def _resolve_cli_or_cabina_root(cleaned_raw: str, payload: Optional[Dict[str, Any]] = None) -> Path:
    from pathlib import Path

    return (
        _resolve_cabina_cand_dir(cleaned_raw)
        or _find_payload_cabina_root(payload)
        or Path(cleaned_raw).resolve()
    )


def _resolve_payload_root(payload: Dict[str, Any]) -> Optional[Path]:
    if (cab_p := _find_payload_cabina_root(payload)) is not None:
        return cab_p
    cands = _collect_proj_root_candidates(payload)
    existing_dirs: list[Path] = []
    for raw_c in cands:
        if (cand_p := _resolve_existing_dir(raw_c)) is None:
            continue
        existing_dirs.append(cand_p)
        if (matched := _match_candidate_hub_root(cand_p)) is not None:
            return matched
    return existing_dirs[0] if existing_dirs else None


def _format_write_gate_output(res: Dict[str, Any], native_contract: bool) -> Dict[str, Any]:
    """Normalizza la risposta write-gate secondo il contratto nativo ProtoJSON."""
    if not native_contract:
        return res
    if "decision" not in res:
        return {"decision": "allow"}
    return (
        {"decision": str(res["decision"]), "reason": str(res["reason"])}
        if res.get("reason")
        else {"decision": str(res["decision"])}
    )


def _is_staging_target_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    s = key.strip()
    return s == "target" or s.lower().replace("_", "").replace("-", "") in _STAGING_TARGET_KEY_NORMS


def _has_nested_write_key(tool_args: Dict[str, Any]) -> bool:
    return any(
        isinstance(k, str)
        and k.strip().lower().replace("_", "").replace("-", "") in _STAGING_NESTED_WRITE_KEYS
        for k in tool_args
    )


def _collect_staging_targets(tool_args: Dict[str, Any]) -> Optional[list[str]]:
    found: list[str] = []
    for key, val in tool_args.items():
        if not _is_staging_target_key(key) or val is None:
            continue
        if not isinstance(val, str) or (val and val != val.strip()):
            return None
        if val:
            found.append(val)
    return found


def _extract_single_staging_target(tool_args: Dict[str, Any]) -> Optional[str]:
    if not isinstance(tool_args, dict) or _has_nested_write_key(tool_args):
        return None
    if any(
        isinstance(tool_args.get(k), str) and tool_args.get(k, "").strip()
        for k in _STAGING_CMD_KEYS
    ):
        return None
    found = _collect_staging_targets(tool_args)
    if found is None or len(set(found)) != 1:
        return None
    raw_path = found[0]
    raw_low = raw_path.lower()
    return raw_path if ("/.staging/lanes/" in raw_low or "\\.staging\\lanes\\" in raw_low) else None


def _has_unsafe_stg_seg(norm_low: str) -> bool:
    for raw_p in norm_low.split("/"):
        if not raw_p or raw_p == ".":
            continue
        stripped = raw_p.rstrip(". ")
        if not stripped or stripped in ("..", ".wal"):
            return True
    return False


def _is_unsafe_staging_raw_path(raw_path: str) -> bool:
    if (
        not raw_path
        or "\x00" in raw_path
        or raw_path[0] in ("'", '"')
        or raw_path[-1] in ("'", '"')
        or raw_path.startswith(("~", "%", "$"))
    ):
        return True
    has_drive = len(raw_path) >= 2 and raw_path[0].isalpha() and raw_path[1] == ":"
    if ":" in (raw_path[2:] if has_drive else raw_path):
        return True
    norm_low = raw_path.replace("\\", "/").lower()
    return _has_unsafe_stg_seg(norm_low) or any(
        tok in norm_low for tok in _STAGING_SENSITIVE_TOKENS
    )


def _chain_has_reparse(path_str: str) -> bool:
    cur = os.path.normpath(path_str)
    for _ in range(len(cur) + 1):
        if not cur:
            break
        if os.path.lexists(cur) and _is_path_reparse_point(cur):
            return True
        parent = os.path.dirname(cur)
        if not parent or parent == cur:
            break
        cur = parent
    return False


def _resolve_verified_staging_lane(cand: str, hub_root: Path) -> Optional[str]:
    from _internal.nk_common.paths import extract_lane_id_from_path, validate_lane_id

    if (raw_lane := extract_lane_id_from_path(cand)) is None:
        return None
    try:
        lane_id = validate_lane_id(raw_lane)
    except ValueError:
        return None
    lane_real = os.path.realpath(os.path.join(str(hub_root), ".staging", "lanes", lane_id))
    cand_real = os.path.realpath(cand)
    if _chain_has_reparse(cand) or (
        os.path.normcase(cand_real) != os.path.normcase(os.path.normpath(cand))
        and _chain_has_reparse(cand_real)
    ):
        return None
    if os.path.normcase(cand_real) == os.path.normcase(lane_real):
        return None
    try:
        common = os.path.commonpath([lane_real, cand_real])
    except ValueError:
        return None
    return lane_id if os.path.normcase(common) == os.path.normcase(lane_real) else None


def _has_active_worker_fence() -> bool:
    """Bail out of staging fast-path when any wf_*.json marker exists."""
    from _internal.nk_common.paths import iter_hooks_temp_dir_candidates

    for hdir in iter_hooks_temp_dir_candidates():
        if _is_path_reparse_point(str(hdir)):
            return True
        if not hdir.is_dir():
            continue
        try:
            if any(
                e.name.lower().startswith("wf_") and e.name.lower().endswith(".json")
                for e in os.scandir(hdir)
            ):
                return True
        except OSError:
            return True
    return False


def _should_bail_fast_staging(
    hub_root: Path, conv_id: str, payload: Optional[Dict[str, Any]] = None
) -> bool:
    from _internal.nk_hook_gate.path_safety import _is_cabina_workspace_root

    _ = conv_id
    return (
        _is_cabina_workspace_root(hub_root)
        or _find_payload_cabina_root(payload) is not None
        or _has_active_worker_fence()
    )


def _ro_exact_dirs(*, env: Optional[Mapping[str, str]] = None) -> tuple[str, ...]:
    out: list[str] = []
    eff_env = os.environ if env is None else env
    for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_DATA_HOME"):
        if val := (eff_env.get(k) or "").strip():
            for p in (val, os.path.realpath(val)):
                if (norm := p.replace("\\", "/").lower().rstrip("/")) and norm not in out:
                    out.append(norm)
    return tuple(out)


_SAFE_GEMINI_RO_DENY = (
    "..",
    ".ssh",
    ".key",
    ".pem",
    ".env",
    "nk_holdout",
    ".gemini/config",
    "credentials",
    "nk_secret",
)


def _is_safe_gemini_brain_or_scratch(low_s: str) -> bool:
    """Consente /.gemini/antigravity/{brain,scratch}/ solo se privo di token sensibili."""
    if any(tok in low_s for tok in _SAFE_GEMINI_RO_DENY):
        return False
    return ("/.gemini/antigravity/brain/" in low_s) or ("/.gemini/antigravity/scratch/" in low_s)


def _low_path_hits_sensitive(
    low_s: str, env_prefixes: tuple[str, ...], exact_dirs: tuple[str, ...] = ()
) -> bool:
    if (
        any(mk in low_s for mk in _RO_SENSITIVE_MARKERS)
        or (bool(exact_dirs) and low_s.rstrip("/") in exact_dirs)
        or low_s.rstrip("/").endswith(("/appdata/local", "/.local/share"))
        or "local/nk_hub" in low_s
    ):
        return True
    if _is_safe_gemini_brain_or_scratch(low_s):
        return False
    return bool(env_prefixes) and any(low_s == p or low_s.startswith(p + "/") for p in env_prefixes)


def _ro_subpath_hits_nk_hub(norm: str, raw_root: Optional[str]) -> bool:
    if not raw_root:
        return False
    root_norm = raw_root.replace("\\", "/").lower().rstrip("/")
    if not norm.startswith(root_norm + "/"):
        return False
    stripped = _strip_verified_hub_repo_rel(norm[len(root_norm) + 1 :], raw_root)
    return "nk_hub" in stripped


def _ro_outside_root(norm: str, raw_root: Optional[str]) -> bool:
    if not raw_root or not os.path.isabs(norm):
        return False
    norm_abs, root_abs = (
        os.path.normpath(norm),
        os.path.normpath(raw_root.replace("\\", "/").lower()),
    )
    return norm_abs != root_abs and not norm_abs.startswith(root_abs.rstrip("/\\") + os.sep)


def _ro_path_has_reparse(raw_val: str, raw_root: Optional[str]) -> bool:
    cleaned = raw_val.strip().strip("\"'")
    if not cleaned:
        return False
    if "\x00" in cleaned:
        return True
    if os.path.isabs(cleaned):
        return _chain_has_reparse(cleaned)
    if not raw_root:
        return True
    return _chain_has_reparse(os.path.join(raw_root, cleaned))


def _ro_str_needs_deep_check(
    raw_val: str,
    env_prefixes: tuple[str, ...],
    exact_dirs: tuple[str, ...] = (),
    raw_root: Optional[str] = None,
) -> bool:
    norm = raw_val.strip().strip("\"'").replace("\\", "/").lower()
    if not norm:
        return False
    if _low_path_hits_sensitive(norm, env_prefixes, exact_dirs) or _ro_subpath_hits_nk_hub(
        norm, raw_root
    ):
        return True
    drive_tail = norm[2:] if (len(norm) >= 2 and norm[0].isalpha() and norm[1] == ":") else norm
    return (
        (":" in drive_tail)
        or _ro_outside_root(norm, raw_root)
        or _ro_path_has_reparse(raw_val, raw_root)
    )


def _env_vault_prefixes(
    key: str, suffix: str = "", *, env: Optional[Mapping[str, str]] = None
) -> tuple[str, ...]:
    eff_env = os.environ if env is None else env
    if not (raw := (eff_env.get(key) or "").strip()):
        return ()
    base = (
        os.path.realpath(os.path.join(raw, suffix) if suffix else raw)
        .replace("\\", "/")
        .lower()
        .rstrip("/")
    )
    return (base, f"{base}/nk_hub", f"{base}/nk_holdout")


def _ro_env_prefixes() -> tuple[str, ...]:
    return (
        _env_vault_prefixes("LOCALAPPDATA")
        + _env_vault_prefixes("XDG_DATA_HOME")
        + _env_vault_prefixes("HOME", ".local/share")
    )


def _ro_val_needs_deep(
    val: Any,
    ep_tuple: tuple[str, ...],
    exact_dirs: tuple[str, ...] = (),
    raw_root: Optional[str] = None,
) -> bool:
    if isinstance(val, str):
        return _ro_str_needs_deep_check(val, ep_tuple, exact_dirs, raw_root)
    return isinstance(val, list) and any(
        isinstance(x, str) and _ro_str_needs_deep_check(x, ep_tuple, exact_dirs, raw_root)
        for x in val
    )


def _ro_query_needs_deep(
    ro_args: Dict[str, Any],
    ep_tuple: tuple[str, ...],
    exact_dirs: tuple[str, ...] = (),
    raw_root: Optional[str] = None,
) -> bool:
    for qk in ("Query", "query"):
        qval = ro_args.get(qk)
        if (
            isinstance(qval, str)
            and any(h in qval.replace("\\", "/").lower() for h in _RO_QUERY_HINTS)
            and _ro_str_needs_deep_check(qval, ep_tuple, exact_dirs, raw_root)
        ):
            return True
    return False


def _ro_needs_deep_confidentiality_check(ro_args: Dict[str, Any], raw_root: Optional[str]) -> bool:
    if any(os.environ.get(k, "").strip() for k in _EX06_ENV_KEYS):
        return True
    ep_tuple, ex_dirs = _ro_env_prefixes(), _ro_exact_dirs()
    if isinstance(raw_root, str):
        root_base = raw_root if os.path.isabs(raw_root) else os.getcwd()
        if _ro_str_needs_deep_check(raw_root, ep_tuple, ex_dirs, root_base):
            return True
    return any(
        _ro_val_needs_deep(ro_args.get(k), ep_tuple, ex_dirs, raw_root) for k in _RO_FAST_PATH_KEYS
    ) or _ro_query_needs_deep(ro_args, ep_tuple, ex_dirs, raw_root)


def _first_nonempty_list_str(raw: Any) -> Optional[str]:
    if not isinstance(raw, (list, tuple)):
        return None
    return next((item.strip() for item in raw if isinstance(item, str) and item.strip()), None)


def _extract_raw_payload_root(payload: Any) -> Optional[str]:
    if not isinstance(payload, dict):
        return None
    for key in (
        "projectRoot",
        "project_root",
        "workspacePath",
        "workspace_path",
        "workspace_root",
        "cwd",
    ):
        if isinstance(val := payload.get(key), str) and val.strip():
            return val.strip()
    for list_key in ("workspacePaths", "workspace_paths"):
        if item := _first_nonempty_list_str(payload.get(list_key)):
            return item
    return None


__all__ = [
    "_EX06_ENV_KEYS",
    "_RO_FAST_PATH_KEYS",
    "_RO_QUERY_HINTS",
    "_RO_SENSITIVE_MARKERS",
    "_STAGING_CMD_KEYS",
    "_STAGING_FAST_TOOLS",
    "_STAGING_NESTED_WRITE_KEYS",
    "_STAGING_SENSITIVE_TOKENS",
    "_STAGING_TARGET_KEYS",
    "_STAGING_TARGET_KEY_NORMS",
    "_chain_has_reparse",
    "_clean_raw_root",
    "_collect_proj_root_candidates",
    "_collect_staging_targets",
    "_env_vault_prefixes",
    "_extract_raw_payload_root",
    "_extract_single_staging_target",
    "_find_payload_cabina_root",
    "_first_nonempty_list_str",
    "_format_write_gate_output",
    "_has_active_worker_fence",
    "_has_nested_write_key",
    "_has_unsafe_stg_seg",
    "_is_staging_target_key",
    "_is_unsafe_staging_raw_path",
    "_low_path_hits_sensitive",
    "_match_candidate_hub_root",
    "_resolve_cabina_cand_dir",
    "_resolve_cli_or_cabina_root",
    "_resolve_existing_dir",
    "_resolve_payload_root",
    "_resolve_verified_staging_lane",
    "_ro_env_prefixes",
    "_ro_exact_dirs",
    "_ro_needs_deep_confidentiality_check",
    "_ro_outside_root",
    "_ro_path_has_reparse",
    "_ro_query_needs_deep",
    "_ro_str_needs_deep_check",
    "_ro_subpath_hits_nk_hub",
    "_ro_val_needs_deep",
    "_should_bail_fast_staging",
    "_strip_verified_hub_repo_rel",
]
