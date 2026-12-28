# [ROLE]: Pure-stdlib path canonicalization, ADS/reparse/EX-06/Cabina guards, and staging whitelist.
"""Path canonicalization, NTFS ADS/reparse checks, EX-06/Cabina guards, and staging whitelist."""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common import NK_LOCK_FILENAMES
from _internal.nk_common.paths import (
    cmd_mentions_external_project,
    cmd_mentions_nk_proget_online,
    is_external_projects_staging_path,
    is_nk_proget_locale_path,
    is_nk_proget_online_path,
    is_unsafe_lane_staged_token,
    is_valid_lane_subpath_no_reparse,
    strip_staging_rel_parts,
)
from _internal.nk_hook_gate.constants import (
    _PROD_DIR_PREFIXES,
    _PROTECTED_ROOT_FILENAMES,
    _WORKSPACE_ROOT,
    _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.json_io import _is_path_reparse_point

_SAFE_TEMP_PREFIXES = (
    "%temp%/",
    "%tmp%/",
    "$env:temp/",
    "$env:tmp/",
    "${env:temp}/",
    "${env:tmp}/",
    "/tmp/",  # nosec B108 # POSIX temp prefix classifier (no temp I/O)
)
_SAFE_TEMP_MARKERS = ("appdata/local/temp/", ".gemini/antigravity/brain/")
_PS_ENV_PREFIX_RE = re.compile(r"^(?:\$env:[A-Za-z0-9_]+|\$\{env:[^}:/\\]+\})(?=$|[/\\])", re.I)
_LOCAL_APPDATA_NK_RE = re.compile(
    r"(?:%localappdata%|\$\{?env:localappdata\}?|appdata[/\\]+local|\.local[/\\]+share"
    r"|\$\{?xdg_data_home\}?)[/\\]+nk_(?:hub|holdout)(?=$|[/\\;\"',\s)])",
    re.IGNORECASE,
)
_LOCK_NAMES_LOW = frozenset(name.lower() for name in NK_LOCK_FILENAMES)
_CABINA_MARKER = ".cabina_control_plane"
_CABINA_DATA_DIRS = frozenset(("state", "lab", "triage"))
_CABINA_DATA_EXTS = frozenset(".md .json .jsonl .ndjson .txt .csv .tsv .yaml .yml .log".split())
_CABINA_BIN_DENY_EXTS = tuple(
    (
        ".exe .dll .msi .com .scr .reg .cpl .hta .sct .lnk .pyd "
        ".vbs .vbe .jse .wsf .wsh .pyz .pyzw .psd1 .ps1xml"
    ).split()
)
_TEMP_ENV_BASE_TOKENS = (
    "%temp%",
    "%tmp%",
    "$env:temp",
    "$env:tmp",
    "${env:temp}",
    "${env:tmp}",
    "/tmp",  # nosec B108 # POSIX temp base token classifier (no temp I/O)
)
_TEMP_ENV_SLASH_PREFIXES = tuple(f"{tok}/" for tok in _TEMP_ENV_BASE_TOKENS[:-1])
_CABINA_EXEC_EXTS = tuple(
    (
        ".py .ps1 .bat .cmd .sh .exe .dll .vbs .js .mjs .cjs .ts .mts .cts .jsx .tsx "
        ".psm1 .wsf .pyw .pyz .pyzw .pyd .psd1 .ps1xml .vbe .jse .wsh .hta .sct .com "
        ".scr .msi .lnk .reg .cpl"
    ).split()
)

_is_nk_proget_online_target = is_nk_proget_online_path
_is_nk_proget_locale_target = is_nk_proget_locale_path
_cmd_mentions_nk_proget_online = cmd_mentions_nk_proget_online
_cmd_mentions_external_project = cmd_mentions_external_project


def _is_ascii_drive_prefix(rest: str) -> bool:
    return (
        len(rest) >= 3
        and ("a" <= rest[0].lower() <= "z")
        and rest[1] == ":"
        and rest[2] in ("\\", "/")
    )


def _is_nt_device_namespace(raw_s: str) -> bool:
    """True per namespace NT/device (\\\\.\\, GLOBALROOT, \\\\?\\Device/Volume/Pipe) o NUL byte."""
    raw = str(raw_s or "")
    if "\x00" in raw:
        return True
    s = _strip_wrapping_quotes(raw).strip().replace("\\", "/")
    low = s.lower()
    if low.startswith("//./") or "globalroot" in low.split("/"):
        return True
    if low.startswith(("//?/", "/??/")):
        rest = low[4:]
        return not (rest.startswith("unc/") or _is_ascii_drive_prefix(rest))
    return False


def _strip_nt_prefix(raw_s: str) -> str:
    low = raw_s.lower()
    if low.startswith(("\\\\?\\unc\\", "//?/unc/", "\\??\\unc\\", "/??/unc/")):
        return "\\\\" + raw_s[8:]
    if raw_s.startswith(("\\\\?\\", "//?/", "\\??\\", "/??/")):
        rest = raw_s[4:]
        if _is_ascii_drive_prefix(rest):
            return rest
    return raw_s


def _deny_online_readonly() -> Dict[str, Any]:
    """Restituisce il verdetto di blocco fail-closed per target o comandi in NK Proget/Online/."""
    return {
        "decision": "deny",
        "reason_code": "NK_PROGET_ONLINE_READONLY",
        "reason": (
            "Direct write, mutation, or staging inside NK Proget/Online/ is forbidden "
            "(read-only production release mirror)."
        ),
    }


def _deny_local_appdata_nk() -> Dict[str, Any]:
    """Restituisce il verdetto di blocco fail-closed EX-06 per %LOCALAPPDATA%/nk_hub|nk_holdout/."""
    return {
        "decision": "deny",
        "reason_code": "PROTECTED_LOCALAPPDATA_NK_STATE",
        "reason": (
            "Direct write or mutation targeting %LOCALAPPDATA%/nk_hub/ or nk_holdout/ "
            "(Commit Train, HMAC keys, holdout) is forbidden ([RULE-00] / EX-06)."
        ),
    }


def _has_cabina_marker_at(root_p: Path) -> bool:
    marker = root_p / _CABINA_MARKER
    return marker.is_file() and not _is_path_reparse_point(marker)


def _is_cabina_workspace_root(project_root: Path) -> bool:
    """True fail-closed se project_root (lessicale o canonico) punta a un control plane Cabina."""
    abs_p = Path(os.path.abspath(_strip_nt_prefix(str(project_root))))
    root_c = _canonical_path(project_root)
    return _has_cabina_marker_at(root_c) or (
        not _is_path_reparse_point(abs_p) and _has_cabina_marker_at(abs_p)
    )


def _has_hardlink(cand_c: Path) -> bool:
    from _internal.nk_common.io import win_long_path

    try:
        st = os.lstat(str(win_long_path(cand_c)))
        return (not stat.S_ISDIR(st.st_mode)) and st.st_nlink > 1
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _has_cabina_subpath_link_or_hardlink(
    cand: Path, cand_c: Path, root_c: Path, raw_target: str = ""
) -> bool:
    if raw_target and ".." in _strip_wrapping_quotes(raw_target).replace("\\", "/").split("/"):
        return True
    raw_s = _strip_nt_prefix(str(cand))
    if not raw_target and _has_unnorm_reparse_before_dotdot(raw_s, root_c):
        return True
    if raw_target:
        lex = _build_lexical_target_path(raw_target, root_c, root_c)
    else:
        lex = None if os.path.isabs(raw_s) else _build_lexical_target_path(raw_s, root_c, root_c)
    start = lex if lex is not None else Path(os.path.abspath(raw_s))
    for node in (start, *start.parents):
        if node == root_c or node.parent == node:
            break
        if _is_path_reparse_point(node):
            return True
    return _has_hardlink(cand_c)


def _is_allowed_cabina_rel(rel_low: List[str]) -> bool:
    if len(rel_low) < 2 or rel_low[0] not in _CABINA_DATA_DIRS:
        return False
    base = rel_low[-1].split(":", 1)[0]
    if os.path.splitext(base)[1] not in _CABINA_DATA_EXTS:
        return False
    return not (
        base.endswith(_CABINA_EXEC_EXTS)
        or base in _LOCK_NAMES_LOW
        or base in _PROTECTED_ROOT_FILENAMES
    )


def _is_cabina_data_subpath(cand: Path, cabina_root: Path, *, raw_target: str = "") -> bool:
    """True se cand e un file dati allowlisted sotto state/, lab/ o triage/ senza link/hardlink."""
    if "," in raw_target or "," in str(cand):
        return False
    cand_c, root_c = _canonical_path(cand), _canonical_path(cabina_root)
    if root_c not in cand_c.parents:
        return False
    rel_low = [p.lower().rstrip(". ") for p in cand_c.relative_to(root_c).parts]
    if not _is_allowed_cabina_rel(rel_low):
        return False
    return not _has_cabina_subpath_link_or_hardlink(cand, cand_c, root_c, raw_target=raw_target)


def _is_safe_temp_marker_path(norm_low: str) -> bool:
    """Verifica se un path normalizzato punta a temp/brain senza traversal ne prefissi prod."""
    if not norm_low or ".." in norm_low or ".wal" in norm_low:
        return False
    if norm_low.startswith(_SAFE_TEMP_PREFIXES):
        return True
    for marker in _SAFE_TEMP_MARKERS:
        if marker in norm_low and not any(
            bad in norm_low.split(marker, 1)[0] for bad in _PROD_DIR_PREFIXES
        ):
            return True
    return False


def _canonical_path(p: Path | str) -> Path:
    """Normalizza il percorso verificando realpath anche sul primo antenato esistente."""
    raw_orig = str(p).strip()
    if "\x00" in raw_orig or _is_nt_device_namespace(raw_orig):
        return Path(raw_orig)
    raw_s = _strip_nt_prefix(raw_orig)
    norm_s = os.path.normpath(raw_s.replace("/", os.sep).replace("\\", os.sep))
    try:
        return Path(os.path.normpath(os.path.realpath(norm_s)))
    except OSError:
        return Path(norm_s).resolve(strict=False)


def _safe_home_posix_share() -> Tuple[str, ...]:
    """Restituisce ~/.local/share se risolvibile senza sollevare RuntimeError in -I -S."""
    try:
        return (str(Path.home() / ".local" / "share"),)
    except RuntimeError:
        return ()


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


def _iter_protected_local_appdata_roots() -> List[Path]:
    """Restituisce le root canoniche protette EX-06 (%LOCALAPPDATA%/nk_hub, nk_holdout, env)."""
    roots: List[Path] = []
    la_bases: List[Path] = []
    try:
        from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir

        la_bases.append(resolve_local_appdata_dir())
    except (ImportError, OSError):
        pass
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_app:
        temp_s = os.environ.get("TEMP", "").strip()
        if temp_s.replace("\\", "/").rstrip("/").lower().endswith("/appdata/local/temp"):
            local_app = str(Path(temp_s).parent)
    if local_app:
        la_bases.append(Path(local_app))
    for la_path in la_bases:
        roots.extend((_canonical_path(la_path / "nk_hub"), _canonical_path(la_path / "nk_holdout")))
    xdg_bases = [ev for ev in (os.environ.get("XDG_DATA_HOME", "").strip(),) if ev]
    for posix_base in xdg_bases + list(_safe_home_posix_share()):
        pb_path = Path(posix_base).expanduser()
        roots.extend((_canonical_path(pb_path / "nk_hub"), _canonical_path(pb_path / "nk_holdout")))
    for env_k in _EX06_ENV_KEYS:
        if ev := os.environ.get(env_k, "").strip():
            roots.append(_canonical_path(ev))
    return roots


def _has_ex06_triplet_in_parts(cand_parts: List[str]) -> bool:
    for idx in range(len(cand_parts) - 2):
        triplet = (cand_parts[idx], cand_parts[idx + 1], cand_parts[idx + 2])
        if triplet[2] in ("nk_hub", "nk_holdout") and triplet[:2] in (
            ("appdata", "local"),
            (".local", "share"),
        ):
            return True
    return False


def _is_protected_local_appdata_nk_path(cand: Path | str) -> bool:
    """True se cand punta a %LOCALAPPDATA%/nk_hub/, nk_holdout/ o file protetti (EX-06)."""
    raw_s = str(cand or "").strip()
    if not raw_s:
        return False
    if _LOCAL_APPDATA_NK_RE.search(raw_s.replace("\\", "/").lower()):
        return True
    cand_c = _canonical_path(cand)
    cand_parts = [p.lower().rstrip(". ") for p in cand_c.parts]
    if _has_ex06_triplet_in_parts(cand_parts):
        return True
    return any(
        cand_c == prot or prot in cand_c.parents for prot in _iter_protected_local_appdata_roots()
    )


def _cmd_mentions_protected_local_appdata(raw: str) -> bool:
    """True se il comando contiene riferimenti lessicali EX-06 a LocalAppData/nk_hub|nk_holdout."""
    return bool(_LOCAL_APPDATA_NK_RE.search(str(raw or "").replace("\\", "/").lower()))


def _has_ntfs_ads_stream(raw_target: str) -> bool:
    """Rileva NTFS Alternate Data Streams (:) ignorando drive Windows e prefissi $env:."""
    s = _strip_nt_prefix(_strip_wrapping_quotes(raw_target))
    s = _PS_ENV_PREFIX_RE.sub("", s, count=1)
    if len(s) >= 2 and s[0].isalpha() and s[1] == ":":
        s = s[2:]
    return ":" in s


def _resolve_effective_hub_root(project_root: Path) -> Path:
    """Risolve la sottocartella NK_Hub quando project_root punta alla cartella padre."""
    root = _canonical_path(project_root)
    nk_hub_sub = root / "NK_Hub"
    has_sub_markers = (
        (nk_hub_sub / "nk_tracking").exists()
        or (nk_hub_sub / ".staging").exists()
        or (nk_hub_sub / "scripts").exists()
    )
    if nk_hub_sub.is_dir() and (
        (not (root / "scripts").is_dir() and (nk_hub_sub / "scripts").is_dir())
        or (not (root / "nk_tracking").exists() and has_sub_markers)
    ):
        return _canonical_path(nk_hub_sub)
    return root


def _is_reparse_escaping_target(
    curr: Path, eff_root: Path, proj_canon: Path, staging_canon: Path, in_lexical_staging: bool
) -> bool:
    """True se curr e un reparse point interno a .staging o con destinazione esterna a root."""
    if not _is_path_reparse_point(curr):
        return False
    if any(pt.lower().rstrip(". ") == ".staging" for pt in curr.parts):
        return True
    real_curr = Path(os.path.normpath(os.path.realpath(str(curr))))
    if in_lexical_staging and real_curr != staging_canon and staging_canon not in real_curr.parents:
        return True
    in_eff = real_curr == eff_root or eff_root in real_curr.parents
    in_proj = real_curr == proj_canon or proj_canon in real_curr.parents
    return not (in_eff or in_proj)


def _build_lexical_target_path(target_str: str, eff_root: Path, proj_canon: Path) -> Path | None:
    """Normalizza i prefissi UNC e risolve lessicalmente target_str rispetto alla root."""
    cleaned = _strip_nt_prefix(_strip_wrapping_quotes(target_str))
    if not cleaned:
        return None
    raw_p = Path(os.path.normpath(cleaned.replace("/", os.sep).replace("\\", os.sep)))
    if raw_p.is_absolute():
        return raw_p
    if raw_p.parts and raw_p.parts[0].lower() == "nk_hub":
        base = proj_canon.parent if proj_canon.name.lower() == "nk_hub" else proj_canon
        return Path(os.path.normpath(str(base / raw_p)))
    return Path(os.path.normpath(str(eff_root / raw_p)))


def _reparse_walk_base(parts: Tuple[str, ...], base_root: Path) -> Path:
    if parts and parts[0].lower() == "nk_hub" and base_root.name.lower() == "nk_hub":
        return base_root.parent
    return base_root


def _step_reparse_walk_part(cur: Path, part: str, idx: int, base_root: Path) -> Path:
    if idx == 0 and (Path(part).is_absolute() or part in ("\\", "/")):
        return (
            Path(base_root.drive + part)
            if (base_root.drive and part in ("\\", "/"))
            else Path(part)
        )
    return cur / part


def _has_unnorm_reparse_before_dotdot(raw_target: str, base_root: Path) -> bool:
    cleaned = _strip_nt_prefix(_strip_wrapping_quotes(raw_target)).replace("\\", "/")
    if ".." not in cleaned.split("/"):
        return False
    parts = Path(cleaned).parts
    cur = _reparse_walk_base(parts, base_root)
    for idx, part in enumerate(parts):
        if part == "..":
            cur = cur.parent
            continue
        cur = _step_reparse_walk_part(cur, part, idx, base_root)
        if (cur.exists() or cur.is_symlink()) and _is_path_reparse_point(cur):
            return True
    return False


def _check_dotdot_reparse_if_non_cabina(
    target_str: str, project_root: Path, eff_root: Path
) -> bool:
    return (not _is_cabina_workspace_root(project_root)) and _has_unnorm_reparse_before_dotdot(
        target_str, eff_root
    )


def _walk_reparse_ancestors(
    lex_p: Path, eff_root: Path, proj_canon: Path, staging_canon: Path, in_lexical_staging: bool
) -> bool:
    curr, visited = lex_p, set()
    while True:
        key = str(curr).lower()
        if key in visited or curr in (eff_root, proj_canon) or curr.parent == curr:
            break
        visited.add(key)
        if (curr.exists() or curr.is_symlink()) and _is_reparse_escaping_target(
            curr, eff_root, proj_canon, staging_canon, in_lexical_staging
        ):
            return True
        curr = curr.parent
    return False


def _has_ancestor_reparse_escape(target_str: str, project_root: Path) -> bool:
    """Verifica symlink o reparse point sugli antenati esistenti contro evasioni TOCTOU."""
    proj_canon = _canonical_path(project_root)
    eff_root = _resolve_effective_hub_root(proj_canon)
    if _check_dotdot_reparse_if_non_cabina(target_str, project_root, eff_root):
        return True
    if (lex_p := _build_lexical_target_path(target_str, eff_root, proj_canon)) is None:
        return False
    in_lexical_staging = ".staging" in [pt.lower().rstrip(". ") for pt in lex_p.parts]
    staging_canon = _canonical_path(eff_root / ".staging")
    return _walk_reparse_ancestors(lex_p, eff_root, proj_canon, staging_canon, in_lexical_staging)


def _resolve_target_path(target_str: str, project_root: Path) -> Path:
    """Risolve e normalizza segmenti '..' e prefissi UNC di un target rispetto a project_root."""
    cleaned = _strip_nt_prefix(_strip_wrapping_quotes(target_str))
    raw_p = Path(os.path.normpath(cleaned.replace("/", os.sep).replace("\\", os.sep)))
    if raw_p.is_absolute():
        return _canonical_path(raw_p)
    root = _canonical_path(project_root)
    hub_root = _resolve_effective_hub_root(root)
    if raw_p.parts and raw_p.parts[0].lower() == "nk_hub":
        base = root.parent if root.name.lower() == "nk_hub" else root
        return _canonical_path(base / raw_p)
    cand_direct = _canonical_path(root / raw_p)
    return (
        _canonical_path(hub_root / raw_p)
        if (hub_root != root and not cand_direct.exists())
        else cand_direct
    )


def _is_valid_external_staging_path(cand_res: Path) -> bool:
    """Valida path staging di progetti esterni bloccando sotto-percorsi lane malformati."""
    return is_external_projects_staging_path(cand_res) and not is_unsafe_lane_staged_token(
        cand_res.as_posix()
    )


def _is_valid_staging_path(cand: Path, project_root: Path) -> bool:
    """Verifica che il percorso canonico risieda sotto .staging/ di Hub, bridge o Locale."""
    if _is_nt_device_namespace(str(cand)):
        return False
    stg_idx, _rel, _lane = strip_staging_rel_parts(cand.parts)
    if stg_idx >= 0 and not is_valid_lane_subpath_no_reparse(
        cand, Path(*cand.parts[: stg_idx + 1])
    ):
        return False
    cand_res = _canonical_path(cand)
    if is_nk_proget_online_path(cand_res) or _is_protected_local_appdata_nk_path(cand_res):
        return False
    root_res = _canonical_path(project_root)
    hub_res, ws_res = _resolve_effective_hub_root(root_res), _canonical_path(_WORKSPACE_ROOT)
    for base_root in (root_res, hub_res, root_res / "NK_Hub", ws_res):
        staging_root = _canonical_path(base_root / ".staging")
        if cand_res == staging_root or staging_root in cand_res.parents:
            return is_valid_lane_subpath_no_reparse(cand_res, staging_root)
        if base_root.name.lower() == "nk_hub":
            bridge_stg = _canonical_path(base_root.parent / ".staging" / ".agents" / "AGENTS.md")
            if cand_res in (bridge_stg, bridge_stg.parent, bridge_stg.parent.parent):
                return True
    return _is_valid_external_staging_path(cand_res)


def _is_blocked_outside_staging(cand: Path) -> bool:
    """Esclude Online read-only, namespace NT/device e LocalAppData/AppData protetti."""
    return (
        _is_nt_device_namespace(str(cand))
        or is_nk_proget_online_path(cand)
        or _is_protected_local_appdata_nk_path(cand)
    )


def _is_real_hub_root(eff_hub: Path) -> bool:
    return eff_hub.name.lower() == "nk_hub" or (eff_hub / "scripts" / "adr_engine.py").is_file()


def _has_reparse_between(cand_c: Path, cab_dir: Path) -> bool:
    for node in (cand_c, *cand_c.parents):
        if node == cab_dir or node.parent == node:
            break
        if _is_path_reparse_point(node):
            return True
    return False


def _lex_targets_for_raw(raw_s: str, eff_root: Path, root_c: Path) -> List[Path]:
    if os.path.isabs(raw_s):
        return [Path(os.path.abspath(raw_s))]
    paths = [p for p in (_build_lexical_target_path(raw_s, eff_root, root_c),) if p is not None]
    if eff_root != root_c:
        alt = _build_lexical_target_path(raw_s, root_c, root_c)
        if alt is not None and alt not in paths:
            paths.append(alt)
    return paths


def _has_sibling_cabina_reparse(
    cand_c: Path,
    cab_dir: Path,
    raw_cab: Path,
    project_root: Path,
    raw_cand: Optional[Path],
    raw_target: str,
) -> bool:
    if _has_reparse_between(cand_c, cab_dir):
        return True
    root_c = _canonical_path(project_root)
    eff_root = _resolve_effective_hub_root(root_c)
    raw_s = raw_target or (_strip_nt_prefix(str(raw_cand)) if raw_cand is not None else "")
    if not raw_s:
        return False
    if _has_unnorm_reparse_before_dotdot(raw_s, root_c) or (
        eff_root != root_c and _has_unnorm_reparse_before_dotdot(raw_s, eff_root)
    ):
        return True
    return any(
        _has_reparse_between(lp, raw_cab) or _has_reparse_between(lp, cab_dir)
        for lp in _lex_targets_for_raw(raw_s, eff_root, root_c)
    )


def _is_hub_sibling_cabina_target(
    cand_c: Path, project_root: Path, *, raw_cand: Optional[Path] = None, raw_target: str = ""
) -> bool:
    """True se cand_c e un target sicuro sotto <parent_hub>/NK_Cabina dalla finestra NK Hub."""
    if (
        _is_cabina_workspace_root(project_root)
        or _has_ntfs_ads_stream(raw_target)
        or _has_ntfs_ads_stream(str(raw_cand or cand_c))
    ):
        return False
    eff_hub = _resolve_effective_hub_root(project_root)
    raw_cab = eff_hub.parent / "NK_Cabina"
    if not _is_real_hub_root(eff_hub) or _is_path_reparse_point(raw_cab):
        return False
    cab_dir = _canonical_path(raw_cab)
    outside_or_reparse = (
        cand_c != cab_dir and cab_dir not in cand_c.parents
    ) or _has_sibling_cabina_reparse(cand_c, cab_dir, raw_cab, project_root, raw_cand, raw_target)
    if outside_or_reparse or _has_hardlink(cand_c):
        return False
    rel_parts = [p.lower().rstrip(". ") for p in cand_c.relative_to(cab_dir).parts]
    if ".git" in rel_parts or (rel_parts and rel_parts[-1].endswith(_CABINA_BIN_DENY_EXTS)):
        return False
    return cand_c.name.lower().split(":", 1)[0].rstrip(". ") not in (
        _LOCK_NAMES_LOW | {_CABINA_MARKER}
    )


def _deny_cabina_control_plane_ro(
    cand: Path, project_root: Path, *, raw_target: str = ""
) -> Optional[Dict[str, Any]]:
    """Blocca scritture/redirezioni fuori da state/, lab/, triage/ nel workspace Cabina."""
    if not _is_cabina_workspace_root(project_root) or _is_cabina_data_subpath(
        cand, project_root, raw_target=raw_target
    ):
        return None
    return {
        "decision": "deny",
        "reason_code": "CABINA_CONTROL_PLANE_RO",
        "reason": (
            "Cabina Control Plane workspace allows writes only to state/, lab/, triage/ "
            "data files; delegate code edits to NK Hub."
        ),
    }


__all__ = [
    "_CABINA_BIN_DENY_EXTS",
    "_CABINA_DATA_DIRS",
    "_CABINA_DATA_EXTS",
    "_CABINA_EXEC_EXTS",
    "_CABINA_MARKER",
    "_LOCAL_APPDATA_NK_RE",
    "_LOCK_NAMES_LOW",
    "_PS_ENV_PREFIX_RE",
    "_SAFE_TEMP_MARKERS",
    "_SAFE_TEMP_PREFIXES",
    "_TEMP_ENV_BASE_TOKENS",
    "_TEMP_ENV_SLASH_PREFIXES",
    "_build_lexical_target_path",
    "_canonical_path",
    "_check_dotdot_reparse_if_non_cabina",
    "_cmd_mentions_external_project",
    "_cmd_mentions_nk_proget_online",
    "_cmd_mentions_protected_local_appdata",
    "_deny_cabina_control_plane_ro",
    "_deny_local_appdata_nk",
    "_deny_online_readonly",
    "_has_ancestor_reparse_escape",
    "_has_cabina_marker_at",
    "_has_cabina_subpath_link_or_hardlink",
    "_has_hardlink",
    "_has_ntfs_ads_stream",
    "_has_reparse_between",
    "_has_sibling_cabina_reparse",
    "_has_unnorm_reparse_before_dotdot",
    "_is_allowed_cabina_rel",
    "_is_ascii_drive_prefix",
    "_is_blocked_outside_staging",
    "_is_cabina_data_subpath",
    "_is_cabina_workspace_root",
    "_is_hub_sibling_cabina_target",
    "_is_nk_proget_locale_target",
    "_is_nk_proget_online_target",
    "_is_nt_device_namespace",
    "_is_protected_local_appdata_nk_path",
    "_is_real_hub_root",
    "_is_reparse_escaping_target",
    "_is_safe_temp_marker_path",
    "_is_valid_external_staging_path",
    "_is_valid_staging_path",
    "_iter_protected_local_appdata_roots",
    "_lex_targets_for_raw",
    "_reparse_walk_base",
    "_resolve_effective_hub_root",
    "_resolve_target_path",
    "_safe_home_posix_share",
    "_step_reparse_walk_part",
    "_strip_nt_prefix",
    "_walk_reparse_ancestors",
]
