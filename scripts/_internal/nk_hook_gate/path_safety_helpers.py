"""Helper di canonicalizzazione, anti-reparse, ADS, EX-06 LocalAppData e whitelist per path_safety."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

from _internal.nk_common.lane_paths import (
    is_unsafe_lane_staged_token,
    is_valid_lane_plan_rel_parts,
)
from _internal.nk_common.paths import (
    cmd_mentions_external_project,
    cmd_mentions_nk_proget_online,
    is_external_projects_staging_path,
    is_nk_proget_locale_path,
    is_nk_proget_online_path,
)
from _internal.nk_hook_gate.constants import (
    _PROD_DIR_PREFIXES,
    _SAFE_DIR_COMPONENTS,
    _SAFE_ROOT_FILENAMES,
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
    "/tmp/",
)
_SAFE_TEMP_MARKERS = ("appdata/local/temp/", ".gemini/antigravity/brain/")
_PS_ENV_PREFIX_RE = re.compile(
    r"^(?:\$env:[A-Za-z0-9_]+|\$\{env:[^}:/\\]+\})(?=$|[/\\])",
    re.IGNORECASE,
)
_LOCAL_APPDATA_NK_RE = re.compile(
    r"(?:%localappdata%|\$\{?env:localappdata\}?|appdata[/\\]+local)[/\\]+nk_(?:hub|holdout)(?=$|[/\\;\"',\s)])",
    re.IGNORECASE,
)

_is_nk_proget_online_target = is_nk_proget_online_path
_is_nk_proget_locale_target = is_nk_proget_locale_path
_cmd_mentions_nk_proget_online = cmd_mentions_nk_proget_online
_cmd_mentions_external_project = cmd_mentions_external_project


def _deny_online_readonly() -> Dict[str, Any]:
    """Restituisce il verdetto di blocco fail-closed per target o comandi in NK Proget/Online/."""
    return {
        "decision": "deny",
        "reason_code": "NK_PROGET_ONLINE_READONLY",
        "reason": "Direct write, mutation, or staging inside NK Proget/Online/ is forbidden (read-only production release mirror).",
    }


def _deny_local_appdata_nk() -> Dict[str, Any]:
    """Restituisce il verdetto di blocco fail-closed EX-06 per %LOCALAPPDATA%/nk_hub|nk_holdout/."""
    return {
        "decision": "deny",
        "reason_code": "PROTECTED_LOCALAPPDATA_NK_STATE",
        "reason": "Direct write or mutation targeting %LOCALAPPDATA%/nk_hub/ or nk_holdout/ (Commit Train, HMAC keys, holdout) is forbidden ([RULE-00] / EX-06).",
    }


def _is_safe_temp_marker_path(norm_low: str) -> bool:
    """Verifica se un path normalizzato punta a temp/brain senza traversal ne prefissi produzione."""
    if not norm_low or ".." in norm_low or ".wal" in norm_low:
        return False
    if norm_low.startswith(_SAFE_TEMP_PREFIXES):
        return True
    for marker in _SAFE_TEMP_MARKERS:
        if marker in norm_low:
            prefix = norm_low.split(marker, 1)[0]
            if not any(bad in prefix for bad in _PROD_DIR_PREFIXES):
                return True
    return False


def _canonical_path(p: Path | str) -> Path:
    """Normalizza il percorso verificando realpath anche sul primo antenato esistente."""
    raw_s = str(p).strip()
    if raw_s.startswith(("\\\\?\\UNC\\", "//?/UNC/")):
        raw_s = "\\\\" + raw_s[8:]
    elif raw_s.startswith(("\\\\?\\", "//?/", "\\\\.\\", "//./")):
        raw_s = raw_s[4:]
    norm_s = os.path.normpath(raw_s.replace("/", os.sep).replace("\\", os.sep))
    try:
        curr = Path(norm_s)
        missing_parts: List[str] = []
        while not curr.exists() and not curr.is_symlink():
            parent = curr.parent
            if parent == curr:
                break
            missing_parts.append(curr.name)
            curr = parent
        real_anc = Path(os.path.normpath(os.path.realpath(str(curr))))
        for part in reversed(missing_parts):
            real_anc = real_anc / part
        return Path(os.path.normpath(os.path.realpath(str(real_anc))))
    except Exception:
        return Path(norm_s).resolve(strict=False)


def _iter_protected_local_appdata_roots() -> List[Path]:
    """Restituisce le root canoniche protette EX-06 (%LOCALAPPDATA%/nk_hub, nk_holdout, env holdout/train/key)."""
    roots: List[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_app:
        temp_s = os.environ.get("TEMP", "").strip()
        norm_t = temp_s.replace("\\", "/").rstrip("/")
        if norm_t.lower().endswith("/appdata/local/temp"):
            local_app = str(Path(temp_s).parent)
    if local_app:
        la_path = Path(local_app)
        roots.extend((_canonical_path(la_path / "nk_hub"), _canonical_path(la_path / "nk_holdout")))
    for env_k in ("NK_HOLDOUT_DIR", "NK_COMMIT_TRAIN_DIR"):
        if ev := os.environ.get(env_k, "").strip():
            roots.append(_canonical_path(ev))
    for env_f in (
        "NK_GOVERNANCE_HMAC_KEY_PATH",
        "NK_COMMIT_TRAIN_HMAC_KEY_PATH",
        "NK_SESSION_GRANT_HMAC_KEY_PATH",
        "NK_REPORT_SIGNING_HMAC_KEY_PATH",
        "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH",
        "NK_COMMAND_LEDGER_PATH",
    ):
        if ev := os.environ.get(env_f, "").strip():
            roots.append(_canonical_path(ev))
    return roots


def _is_protected_local_appdata_nk_path(cand: Path | str) -> bool:
    """True se cand punta a %LOCALAPPDATA%/nk_hub/, %LOCALAPPDATA%/nk_holdout/ o file protetti (EX-06)."""
    raw_s = str(cand or "").strip()
    if not raw_s:
        return False
    norm_low = raw_s.replace("\\", "/").lower()
    if _LOCAL_APPDATA_NK_RE.search(norm_low):
        return True
    cand_c = cand if isinstance(cand, Path) and cand.is_absolute() else _canonical_path(raw_s)
    cand_c = _canonical_path(cand_c)
    cand_parts = [p.lower().rstrip(". ") for p in cand_c.parts]
    for idx in range(len(cand_parts) - 2):
        if cand_parts[idx] == "appdata" and cand_parts[idx + 1] == "local" and cand_parts[idx + 2] in ("nk_hub", "nk_holdout"):
            return True
    for prot in _iter_protected_local_appdata_roots():
        if cand_c == prot or prot in cand_c.parents:
            return True
    return False


def _cmd_mentions_protected_local_appdata(raw: str) -> bool:
    """True se il comando o stringa contiene riferimenti lessicali EX-06 a LocalAppData/nk_hub|nk_holdout."""
    norm_low = str(raw or "").replace("\\", "/").lower()
    return bool(_LOCAL_APPDATA_NK_RE.search(norm_low))


def _has_ntfs_ads_stream(raw_target: str) -> bool:
    """Rileva NTFS Alternate Data Streams (:) ignorando drive Windows e prefissi PowerShell $env:."""
    s = _strip_wrapping_quotes(raw_target)
    if s.startswith(("\\\\?\\UNC\\", "//?/UNC/")):
        s = s[8:]
    elif s.startswith(("\\\\?\\", "//?/", "\\\\.\\", "//./")):
        s = s[4:]
    s = _PS_ENV_PREFIX_RE.sub("", s, count=1)
    if len(s) >= 2 and s[0].isalpha() and s[1] == ":":
        s = s[2:]
    return ":" in s


def _resolve_effective_hub_root(project_root: Path) -> Path:
    """Risolve la sottocartella NK_Hub quando project_root punta alla cartella padre."""
    root = _canonical_path(project_root)
    nk_hub_sub = root / "NK_Hub"
    if nk_hub_sub.is_dir() and (
        (not (root / "scripts").is_dir() and (nk_hub_sub / "scripts").is_dir())
        or (
            not (root / "nk_tracking").exists()
            and ((nk_hub_sub / "nk_tracking").exists() or (nk_hub_sub / ".staging").exists() or (nk_hub_sub / "scripts").exists())
        )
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
    return real_curr != eff_root and eff_root not in real_curr.parents and real_curr != proj_canon and proj_canon not in real_curr.parents


def _build_lexical_target_path(target_str: str, eff_root: Path, proj_canon: Path) -> Path | None:
    """Normalizza i prefissi UNC e risolve lessicalmente target_str rispetto alla root."""
    cleaned = _strip_wrapping_quotes(target_str)
    if not cleaned:
        return None
    if cleaned.startswith(("\\\\?\\UNC\\", "//?/UNC/")):
        cleaned = "\\\\" + cleaned[8:]
    elif cleaned.startswith(("\\\\?\\", "//?/", "\\\\.\\", "//./")):
        cleaned = cleaned[4:]
    raw_p = Path(os.path.normpath(cleaned.replace("/", os.sep).replace("\\", os.sep)))
    if raw_p.is_absolute():
        return raw_p
    if raw_p.parts and raw_p.parts[0].lower() == "nk_hub":
        base = proj_canon.parent if proj_canon.name.lower() == "nk_hub" else proj_canon
        return Path(os.path.normpath(str(base / raw_p)))
    return Path(os.path.normpath(str(eff_root / raw_p)))


def _has_ancestor_reparse_escape(target_str: str, project_root: Path) -> bool:
    """Verifica symlink o reparse point sugli antenati esistenti contro evasioni TOCTOU."""
    proj_canon = _canonical_path(project_root)
    eff_root = _resolve_effective_hub_root(proj_canon)
    lex_p = _build_lexical_target_path(target_str, eff_root, proj_canon)
    if lex_p is None:
        return False
    in_lexical_staging = ".staging" in [pt.lower().rstrip(". ") for pt in lex_p.parts]
    staging_canon = _canonical_path(eff_root / ".staging")
    curr, visited = lex_p, set()
    while True:
        key = str(curr).lower()
        if key in visited or curr in (eff_root, proj_canon) or curr.parent == curr:
            break
        visited.add(key)
        if (curr.exists() or curr.is_symlink()) and _is_reparse_escaping_target(curr, eff_root, proj_canon, staging_canon, in_lexical_staging):
            return True
        curr = curr.parent
    return False


def _resolve_target_path(target_str: str, project_root: Path) -> Path:
    """Risolve e normalizza i segmenti '..' e i prefissi UNC di un target rispetto a project_root."""
    cleaned = _strip_wrapping_quotes(target_str)
    if cleaned.startswith(("\\\\?\\UNC\\", "//?/UNC/")):
        cleaned = "\\\\" + cleaned[8:]
    elif cleaned.startswith(("\\\\?\\", "//?/", "\\\\.\\", "//./")):
        cleaned = cleaned[4:]
    cleaned = cleaned.replace("/", os.sep).replace("\\", os.sep)
    raw_p = Path(os.path.normpath(cleaned))
    if raw_p.is_absolute():
        return _canonical_path(raw_p)
    root = _canonical_path(project_root)
    hub_root = _resolve_effective_hub_root(root)
    if raw_p.parts and raw_p.parts[0].lower() == "nk_hub":
        base = root.parent if root.name.lower() == "nk_hub" else root
        return _canonical_path(base / raw_p)
    cand_direct = _canonical_path(root / raw_p)
    if hub_root != root and not cand_direct.exists():
        return _canonical_path(hub_root / raw_p)
    return cand_direct


def _is_valid_external_staging_path(cand_res: Path) -> bool:
    """Valida path staging di progetti esterni bloccando sotto-percorsi lane malformati."""
    return is_external_projects_staging_path(cand_res) and not is_unsafe_lane_staged_token(cand_res.as_posix())


def _is_forbidden_staged_subpath(tok: str) -> bool:
    """True per riferimenti Online o sotto-percorsi .staging/lanes/ non consentiti."""
    return cmd_mentions_nk_proget_online(tok) or is_unsafe_lane_staged_token(tok)


def _has_forbidden_redir_prefix(cleaned: str, raw_target: str, low: str) -> bool:
    """Verifica blocchi preliminari su target di redirezione (vuoto, backtick, ADS, .., .wal, Online, EX-06)."""
    if not cleaned or cleaned == "__empty_redirect__" or "`" in raw_target:
        return True
    if _has_ntfs_ads_stream(cleaned) or ".." in low or ".wal" in low:
        return True
    return cmd_mentions_nk_proget_online(low) or _cmd_mentions_protected_local_appdata(low)


def _is_unsafe_staged_token(tok: str) -> bool:
    """Identifica token .staging/ non sanitizzabili (traversal, .wal, lane malformate o Online)."""
    return ".." in tok or ".wal" in tok or _is_forbidden_staged_subpath(tok)


def _is_non_workspace_whitelisted(cand: Path, cand_norm_posix: str) -> bool:
    """Verifica whitelist per artefatti brain/ o tempdir fuori dai confini workspace (mai EX-06)."""
    if is_nk_proget_locale_path(cand) or _is_protected_local_appdata_nk_path(cand):
        return False
    if ".gemini/antigravity/brain/" in cand_norm_posix:
        return True
    import tempfile

    temp_root = _canonical_path(tempfile.gettempdir())
    return cand == temp_root or temp_root in cand.parents


def _is_rel_parts_whitelisted(raw_parts: Tuple[str, ...]) -> bool:
    """Valuta la whitelist sui segmenti relativi a una root canonica."""
    rel_parts = [p.lower().rstrip(". ") for p in raw_parts]
    if not rel_parts:
        return False
    first = rel_parts[0]
    if first in _SAFE_DIR_COMPONENTS or first.startswith("nk_sandbox_") or is_valid_lane_plan_rel_parts(raw_parts):
        return True
    if len(rel_parts) >= 2 and rel_parts[:2] in (
        ["nk_tracking", "reports_and_briefs"],
        ["nk_tracking", "anchor"],
        ["nk_tracking", "sessions"],
    ):
        return True
    if len(rel_parts) == 1 and first in _SAFE_ROOT_FILENAMES:
        return True
    return len(rel_parts) == 2 and first == "nk_docs_and_setup" and rel_parts[1] in _SAFE_ROOT_FILENAMES
