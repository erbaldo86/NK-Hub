"""Canonicalizzazione percorsi, blocco NTFS ADS/reparse, Online/EX-06 lock, redirezioni e whitelist staging."""

from __future__ import annotations

import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common import NK_LOCK_FILENAMES
from _internal.nk_common.paths import (
    cmd_mentions_external_project, cmd_mentions_nk_proget_online, is_external_projects_staging_path,
    is_nk_proget_locale_path, is_nk_proget_online_path, is_unsafe_lane_staged_token,
    is_valid_lane_plan_rel_parts, is_valid_lane_subpath_no_reparse, resolve_external_project_root,
    strip_staging_rel_parts,
)
from _internal.nk_hook_gate.constants import (
    _PROD_DIR_PREFIXES, _PROTECTED_PROJECT_SEGMENTS, _PROTECTED_ROOT_FILENAMES, _SAFE_DIR_COMPONENTS,
    _SAFE_ROOT_FILENAMES, _WORKSPACE_ROOT, _expand_sensitive_path, _strip_wrapping_quotes,
)
from _internal.nk_hook_gate.json_io import _is_path_reparse_point

_SAFE_TEMP_PREFIXES = ("%temp%/", "%tmp%/", "$env:temp/", "$env:tmp/", "${env:temp}/", "${env:tmp}/", "/tmp/")
_SAFE_TEMP_MARKERS = ("appdata/local/temp/", ".gemini/antigravity/brain/")
_PS_ENV_PREFIX_RE = re.compile(r"^(?:\$env:[A-Za-z0-9_]+|\$\{env:[^}:/\\]+\})(?=$|[/\\])", re.IGNORECASE)
_LOCAL_APPDATA_NK_RE = re.compile(r"(?:%localappdata%|\$\{?env:localappdata\}?|appdata[/\\]+local|\.local[/\\]+share|\$\{?xdg_data_home\}?)[/\\]+nk_(?:hub|holdout)(?=$|[/\\;\"',\s)])", re.IGNORECASE)
_LOCK_NAMES_LOW = frozenset(name.lower() for name in NK_LOCK_FILENAMES)
_CABINA_MARKER = ".cabina_control_plane"
_CABINA_DATA_DIRS = frozenset(("state", "lab", "triage"))
_CABINA_DATA_EXTS = frozenset((".md", ".json", ".jsonl", ".ndjson", ".txt", ".csv", ".tsv", ".yaml", ".yml", ".log"))
_CABINA_BIN_DENY_EXTS = (
    ".exe", ".dll", ".msi", ".com", ".scr", ".reg", ".cpl", ".hta", ".sct", ".lnk", ".pyd",
    ".vbs", ".vbe", ".jse", ".wsf", ".wsh", ".pyz", ".pyzw", ".psd1", ".ps1xml",
)
_UNSAFE_SANITIZE_SUBSTRS = ("$(", "`", ";", "|", "&", "\n", "\r")
_TEMP_ENV_BASE_TOKENS = ("%temp%", "%tmp%", "$env:temp", "$env:tmp", "${env:temp}", "${env:tmp}", "/tmp")
_TEMP_ENV_SLASH_PREFIXES = tuple(f"{tok}/" for tok in _TEMP_ENV_BASE_TOKENS[:-1])
_CABINA_EXEC_EXTS = (
    ".py", ".ps1", ".bat", ".cmd", ".sh", ".exe", ".dll", ".vbs", ".js", ".mjs", ".cjs",
    ".ts", ".mts", ".cts", ".jsx", ".tsx", ".psm1", ".wsf",
    ".pyw", ".pyz", ".pyzw", ".pyd", ".psd1", ".ps1xml", ".vbe", ".jse", ".wsh", ".hta",
    ".sct", ".com", ".scr", ".msi", ".lnk", ".reg", ".cpl",
)

_is_nk_proget_online_target = is_nk_proget_online_path
_is_nk_proget_locale_target = is_nk_proget_locale_path
_cmd_mentions_nk_proget_online = cmd_mentions_nk_proget_online
_cmd_mentions_external_project = cmd_mentions_external_project

_TEMP_SANITIZE_RX = re.compile(
    r'"[^"\n\r;|&]*?(?:%temp%|%tmp%|\$env:temp|\$env:tmp|\$\{env:temp\}|\$\{env:tmp\}|/tmp/|appdata/local/temp|\.gemini/antigravity/brain/)[^"\n\r;|&]*"'
    r"|'[^'\n\r;|&]*?(?:%temp%|%tmp%|\$env:temp|\$env:tmp|\$\{env:temp\}|\$\{env:tmp\}|/tmp/|appdata/local/temp|\.gemini/antigravity/brain/)[^'\n\r;|&]*'"
    r"|(?:^|(?<=[\s\"'=,(\[]))[^\s\"';|&,)\]]*?(?:%temp%|%tmp%|\$env:temp|\$env:tmp|\$\{env:temp\}|\$\{env:tmp\}|/tmp/|appdata/local/temp|\.gemini/antigravity/brain/)[^\s\"';|&,)\]]*",
)


def _is_ascii_drive_prefix(rest: str) -> bool:
    return len(rest) >= 3 and ("a" <= rest[0].lower() <= "z") and rest[1] == ":" and rest[2] in ("\\", "/")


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
    return {"decision": "deny", "reason_code": "NK_PROGET_ONLINE_READONLY", "reason": "Direct write, mutation, or staging inside NK Proget/Online/ is forbidden (read-only production release mirror)."}


def _deny_local_appdata_nk() -> Dict[str, Any]:
    """Restituisce il verdetto di blocco fail-closed EX-06 per %LOCALAPPDATA%/nk_hub|nk_holdout/."""
    return {"decision": "deny", "reason_code": "PROTECTED_LOCALAPPDATA_NK_STATE", "reason": "Direct write or mutation targeting %LOCALAPPDATA%/nk_hub/ or nk_holdout/ (Commit Train, HMAC keys, holdout) is forbidden ([RULE-00] / EX-06)."}


def _has_cabina_marker_at(root_p: Path) -> bool:
    marker = root_p / _CABINA_MARKER
    return marker.is_file() and not _is_path_reparse_point(marker)


def _is_cabina_workspace_root(project_root: Path) -> bool:
    """True fail-closed se project_root (lessicale o canonico) punta a un control plane Cabina."""
    abs_p = Path(os.path.abspath(_strip_nt_prefix(str(project_root))))
    root_c = _canonical_path(project_root)
    return _has_cabina_marker_at(root_c) or (not _is_path_reparse_point(abs_p) and _has_cabina_marker_at(abs_p))


def _has_hardlink(cand_c: Path) -> bool:
    from _internal.nk_common.io import win_long_path

    try:
        st = os.lstat(str(win_long_path(cand_c)))
        return (not stat.S_ISDIR(st.st_mode)) and st.st_nlink > 1
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _has_cabina_subpath_link_or_hardlink(cand: Path, cand_c: Path, root_c: Path, raw_target: str = "") -> bool:
    if raw_target and ".." in _strip_wrapping_quotes(raw_target).replace("\\", "/").split("/"):
        return True
    raw_s = _strip_nt_prefix(str(cand))
    if not raw_target and _has_unnorm_reparse_before_dotdot(raw_s, root_c):
        return True
    lex = _build_lexical_target_path(raw_target, root_c, root_c) if raw_target else (None if os.path.isabs(raw_s) else _build_lexical_target_path(raw_s, root_c, root_c))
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
    return not (base.endswith(_CABINA_EXEC_EXTS) or base in _LOCK_NAMES_LOW or base in _PROTECTED_ROOT_FILENAMES)


def _is_cabina_data_subpath(cand: Path, cabina_root: Path, *, raw_target: str = "") -> bool:
    """True se cand e un file dati allowlisted sotto state/, lab/ o triage/ senza link o hardlink."""
    if "," in raw_target or "," in str(cand):
        return False
    cand_c, root_c = _canonical_path(cand), _canonical_path(cabina_root)
    if root_c not in cand_c.parents:
        return False
    if not _is_allowed_cabina_rel([p.lower().rstrip(". ") for p in cand_c.relative_to(root_c).parts]):
        return False
    return not _has_cabina_subpath_link_or_hardlink(cand, cand_c, root_c, raw_target=raw_target)


def _is_safe_temp_marker_path(norm_low: str) -> bool:
    """Verifica se un path normalizzato punta a temp/brain senza traversal ne prefissi produzione."""
    if not norm_low or ".." in norm_low or ".wal" in norm_low:
        return False
    if norm_low.startswith(_SAFE_TEMP_PREFIXES):
        return True
    for marker in _SAFE_TEMP_MARKERS:
        if marker in norm_low and not any(bad in norm_low.split(marker, 1)[0] for bad in _PROD_DIR_PREFIXES):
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
    """Restituisce ~/.local/share se risolvibile senza sollevare RuntimeError in env isolati python -I -S."""
    try:
        return (str(Path.home() / ".local" / "share"),)
    except RuntimeError:
        return ()


def _iter_protected_local_appdata_roots() -> List[Path]:
    """Restituisce le root canoniche protette EX-06 (%LOCALAPPDATA%/nk_hub, nk_holdout, env holdout/train/key)."""
    roots: List[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_app:
        temp_s = os.environ.get("TEMP", "").strip()
        if temp_s.replace("\\", "/").rstrip("/").lower().endswith("/appdata/local/temp"):
            local_app = str(Path(temp_s).parent)
    if local_app:
        la_path = Path(local_app)
        roots.extend((_canonical_path(la_path / "nk_hub"), _canonical_path(la_path / "nk_holdout")))
    for posix_base in [ev for ev in (os.environ.get("XDG_DATA_HOME", "").strip(),) if ev] + list(_safe_home_posix_share()):
        pb_path = Path(posix_base).expanduser()
        roots.extend((_canonical_path(pb_path / "nk_hub"), _canonical_path(pb_path / "nk_holdout")))
    for env_k in (
        "NK_HOLDOUT_DIR", "NK_COMMIT_TRAIN_DIR", "NK_TEST_EX06_ROOT", "NK_COMMIT_TRAIN_HMAC_KEY_PATH",
        "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_COMMAND_LEDGER_PATH",
    ):
        if ev := os.environ.get(env_k, "").strip():
            roots.append(_canonical_path(ev))
    return roots


def _is_protected_local_appdata_nk_path(cand: Path | str) -> bool:
    """True se cand punta a %LOCALAPPDATA%/nk_hub/, %LOCALAPPDATA%/nk_holdout/ o file protetti (EX-06)."""
    raw_s = str(cand or "").strip()
    if not raw_s:
        return False
    if _LOCAL_APPDATA_NK_RE.search(raw_s.replace("\\", "/").lower()):
        return True
    cand_c = _canonical_path(cand)
    cand_parts = [p.lower().rstrip(". ") for p in cand_c.parts]
    for idx in range(len(cand_parts) - 2):
        if cand_parts[idx] == "appdata" and cand_parts[idx + 1] == "local" and cand_parts[idx + 2] in ("nk_hub", "nk_holdout"):
            return True
        if cand_parts[idx] == ".local" and cand_parts[idx + 1] == "share" and cand_parts[idx + 2] in ("nk_hub", "nk_holdout"):
            return True
    return any(cand_c == prot or prot in cand_c.parents for prot in _iter_protected_local_appdata_roots())


def _is_temp_root_path(path: Path) -> bool:
    """Verifica se il percorso risiede sotto TEMP locale o directory pytest-of-* (mai EX-06)."""
    if _is_protected_local_appdata_nk_path(path):
        return False
    canon_str = _canonical_path(path).as_posix().lower().rstrip("/") + "/"
    if any(m in canon_str for m in ("/appdata/local/temp/", "/tmp/", "/pytest-of-")):
        return True
    temp_cands = [tempfile.gettempdir()] + [val for k in ("TEMP", "TMP", "TMPDIR") if (val := os.environ.get(k, "").strip())]
    if la := os.environ.get("LOCALAPPDATA", "").strip():
        temp_cands.append(os.path.join(la, "Temp"))
    p_canon = _canonical_path(path)
    return any((tc_c := _canonical_path(tc)) == p_canon or tc_c in p_canon.parents for tc in temp_cands)


def _cmd_mentions_protected_local_appdata(raw: str) -> bool:
    """True se il comando o stringa contiene riferimenti lessicali EX-06 a LocalAppData/nk_hub|nk_holdout."""
    return bool(_LOCAL_APPDATA_NK_RE.search(str(raw or "").replace("\\", "/").lower()))


def _has_ntfs_ads_stream(raw_target: str) -> bool:
    """Rileva NTFS Alternate Data Streams (:) ignorando drive Windows e prefissi PowerShell $env:."""
    s = _strip_nt_prefix(_strip_wrapping_quotes(raw_target))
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
        or (not (root / "nk_tracking").exists() and ((nk_hub_sub / "nk_tracking").exists() or (nk_hub_sub / ".staging").exists() or (nk_hub_sub / "scripts").exists()))
    ):
        return _canonical_path(nk_hub_sub)
    return root


def _is_reparse_escaping_target(curr: Path, eff_root: Path, proj_canon: Path, staging_canon: Path, in_lexical_staging: bool) -> bool:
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
        return Path(base_root.drive + part) if (base_root.drive and part in ("\\", "/")) else Path(part)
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


def _check_dotdot_reparse_if_non_cabina(target_str: str, project_root: Path, eff_root: Path) -> bool:
    return (not _is_cabina_workspace_root(project_root)) and _has_unnorm_reparse_before_dotdot(target_str, eff_root)


def _walk_reparse_ancestors(lex_p: Path, eff_root: Path, proj_canon: Path, staging_canon: Path, in_lexical_staging: bool) -> bool:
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


def _has_ancestor_reparse_escape(target_str: str, project_root: Path) -> bool:
    """Verifica symlink o reparse point sugli antenati esistenti contro evasioni TOCTOU."""
    proj_canon = _canonical_path(project_root)
    eff_root = _resolve_effective_hub_root(proj_canon)
    if _check_dotdot_reparse_if_non_cabina(target_str, project_root, eff_root):
        return True
    if (lex_p := _build_lexical_target_path(target_str, eff_root, proj_canon)) is None:
        return False
    in_lexical_staging = ".staging" in [pt.lower().rstrip(". ") for pt in lex_p.parts]
    return _walk_reparse_ancestors(lex_p, eff_root, proj_canon, _canonical_path(eff_root / ".staging"), in_lexical_staging)


def _resolve_target_path(target_str: str, project_root: Path) -> Path:
    """Risolve e normalizza i segmenti '..' e i prefissi UNC di un target rispetto a project_root."""
    cleaned = _strip_nt_prefix(_strip_wrapping_quotes(target_str))
    raw_p = Path(os.path.normpath(cleaned.replace("/", os.sep).replace("\\", os.sep)))
    if raw_p.is_absolute():
        return _canonical_path(raw_p)
    root = _canonical_path(project_root)
    hub_root = _resolve_effective_hub_root(root)
    if raw_p.parts and raw_p.parts[0].lower() == "nk_hub":
        return _canonical_path((root.parent if root.name.lower() == "nk_hub" else root) / raw_p)
    cand_direct = _canonical_path(root / raw_p)
    return _canonical_path(hub_root / raw_p) if (hub_root != root and not cand_direct.exists()) else cand_direct


def _is_valid_external_staging_path(cand_res: Path) -> bool:
    """Valida path staging di progetti esterni bloccando sotto-percorsi lane malformati."""
    return is_external_projects_staging_path(cand_res) and not is_unsafe_lane_staged_token(cand_res.as_posix())


def _is_forbidden_staged_subpath(tok: str) -> bool:
    """True per riferimenti Online o sotto-percorsi .staging/lanes/ non consentiti."""
    return cmd_mentions_nk_proget_online(tok) or is_unsafe_lane_staged_token(tok)


_DYNAMIC_REDIR_TOKENS = ("`", "$(", "\n", "\r", ";", "|", "&", ">", "<", '"')


def _has_dynamic_redir_chars(raw_target: str) -> bool:
    inner = _strip_wrapping_quotes(raw_target)
    return any(tok in raw_target for tok in ("`", "$(", "\n", "\r")) or any(tok in inner for tok in _DYNAMIC_REDIR_TOKENS)


def _has_forbidden_redir_prefix(cleaned: str, raw_target: str, low: str) -> bool:
    """Verifica blocchi preliminari su target di redirezione (vuoto, NUL, NT device, backtick/$(/newline, ADS, .., .wal, Online, EX-06)."""
    if not cleaned or cleaned == "__empty_redirect__" or "\x00" in raw_target or "\x00" in cleaned or _is_nt_device_namespace(cleaned) or _is_nt_device_namespace(raw_target) or _has_dynamic_redir_chars(raw_target) or _has_ntfs_ads_stream(cleaned) or ".." in low or ".wal" in low:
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
    temp_root = _canonical_path(tempfile.gettempdir())
    return cand == temp_root or temp_root in cand.parents


def _is_safe_root_or_cabina_rel(rel_parts: List[str], first: str) -> bool:
    """Valuta file radice sicuri e sottodirectory nk_docs_and_setup."""
    if len(rel_parts) == 1:
        return first in _SAFE_ROOT_FILENAMES
    return len(rel_parts) == 2 and first == "nk_docs_and_setup" and rel_parts[1] in _SAFE_ROOT_FILENAMES


def _is_rel_parts_whitelisted(raw_parts: Tuple[str, ...]) -> bool:
    """Valuta la whitelist sui segmenti relativi a una root canonica."""
    rel_parts = [p.lower().rstrip(". ") for p in raw_parts]
    if not rel_parts:
        return False
    first = rel_parts[0]
    if first in _SAFE_DIR_COMPONENTS or first.startswith("nk_sandbox_") or is_valid_lane_plan_rel_parts(raw_parts):
        return True
    if len(rel_parts) >= 2 and rel_parts[:2] in (["nk_tracking", "reports_and_briefs"], ["nk_tracking", "anchor"], ["nk_tracking", "sessions"]):
        return True
    return _is_safe_root_or_cabina_rel(rel_parts, first)


def _is_valid_staging_path(cand: Path, project_root: Path) -> bool:
    """Verifica che il percorso canonico risieda realmente sotto .staging/ di Hub, bridge o Locale."""
    if _is_nt_device_namespace(str(cand)):
        return False
    stg_idx, _rel, _lane = strip_staging_rel_parts(cand.parts)
    if stg_idx >= 0 and not is_valid_lane_subpath_no_reparse(cand, Path(*cand.parts[: stg_idx + 1])):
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
            parent_bridge_stg = _canonical_path(base_root.parent / ".staging" / ".agents" / "AGENTS.md")
            if cand_res in (parent_bridge_stg, parent_bridge_stg.parent, parent_bridge_stg.parent.parent):
                return True
    return _is_valid_external_staging_path(cand_res)


def _expand_temp_env_prefix(cleaned: str) -> Optional[Path]:
    slash = cleaned.replace("\\", "/")
    low = slash.lower()
    for pfx in _TEMP_ENV_SLASH_PREFIXES:
        if low.startswith(pfx):
            tail = slash[len(pfx):].lstrip("/")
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
        return not _has_ancestor_reparse_escape(cleaned, project_root)
    if "/nk_diagnostics/" in low:
        prefix = low.split("/nk_diagnostics/", 1)[0]
        if any(bad in (prefix + "/") for bad in _PROD_DIR_PREFIXES):
            return False
        if prefix in _TEMP_ENV_BASE_TOKENS or prefix.startswith((*_TEMP_ENV_SLASH_PREFIXES, "/tmp/")):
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
    name, parts = cand.name.lower().split(":", 1)[0].rstrip(". "), [p.lower().rstrip(". ") for p in cand.parts]
    if any(p in (".ssh", ".aws", ".gnupg") for p in parts) or any(t in name for t in ("id_rsa", "id_ed25519", "credentials.json", "nk_secret")):
        return True
    return name == ".env" or (name.startswith(".env.") and name not in (".env.example", ".env.sample", ".env.template")) or name.endswith((".key", ".pem"))


def _is_safe_redirection_target(raw_target: str, project_root: Path) -> bool:
    """Verifica se una destinazione di redirezione o output punta a un path temporaneo, nullo o staged sicuro."""
    cleaned = _strip_wrapping_quotes(raw_target)
    low = cleaned.replace("\\", "/").lower()
    if _has_forbidden_redir_prefix(cleaned, raw_target, low):
        return False
    if _is_cabina_workspace_root(project_root):
        return low in ("nul", "/dev/null", "$null")
    if low in ("nul", "/dev/null", "$null"):
        return True
    if _is_safe_temp_marker_path(low):
        return not _has_reparse_inside_temp_or_brain(cleaned) and not _has_ancestor_reparse_escape(cleaned, project_root)
    if (diag_safe := _is_safe_diagnostics_redir(low, cleaned, project_root)) is not None:
        return diag_safe
    if low.startswith(("%", "$")) or _has_ancestor_reparse_escape(cleaned, project_root):
        return False
    cand = _resolve_target_path(cleaned, project_root)
    if _is_blocked_outside_staging(cand):
        return False
    if _is_d4_secret_target(cand):
        return False
    if _is_valid_staging_path(cand, project_root):
        return not any(cand.parts[i].lower().rstrip(". ") == ".staging" and cand.parts[i + 1].lower().rstrip(". ") == "lanes" for i in range(len(cand.parts) - 1))
    eff_root, proj_canon, ws_root = _resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT)
    if not any(cand == br or br in cand.parents for br in (eff_root, proj_canon, ws_root)):
        temp_root = _canonical_path(tempfile.gettempdir())
        return (cand == temp_root or temp_root in cand.parents) and not _has_reparse_inside_temp_or_brain(cleaned)
    return _is_root_diagnostics_path(cand, (eff_root, proj_canon))


def _sanitize_staged_tokens_in_cmd(cmd_low: str) -> str:
    """Rimuove dal comando shell i soli token che puntano legittimamente a .staging/ o %TEMP%/%TMP%."""
    def _repl(match: re.Match[str]) -> str:
        tok = match.group(0)
        if _is_nt_device_namespace(tok) or any(s in tok for s in _UNSAFE_SANITIZE_SUBSTRS) or _is_unsafe_staged_token(tok) or _cmd_mentions_protected_local_appdata(tok) or any(bad in tok.split(".staging/", 1)[0] for bad in _PROD_DIR_PREFIXES):
            return tok
        return " __staged_safe__ "

    def _repl_temp(match: re.Match[str]) -> str:
        tok = match.group(0)
        if _is_nt_device_namespace(tok) or ".." in tok or any(s in tok for s in _UNSAFE_SANITIZE_SUBSTRS) or _cmd_mentions_protected_local_appdata(tok) or cmd_mentions_nk_proget_online(tok):
            return tok
        norm_tok = tok.lstrip("\"'")
        if norm_tok.startswith("./"):
            norm_tok = norm_tok[2:]
        if norm_tok.startswith(_SAFE_TEMP_PREFIXES):
            return " __temp_safe__ "
        for marker in _SAFE_TEMP_MARKERS:
            if marker in norm_tok:
                before = norm_tok.split(marker, 1)[0]
                if (not before or before.endswith("/")) and not any(bad in before for bad in _PROD_DIR_PREFIXES):
                    return " __temp_safe__ "
        return tok

    norm_cmd = cmd_low.replace("\\", "/")
    sanitized = re.sub(
        r'"[^"\n\r;|&]*?\.staging/[^"\n\r;|&]+"'
        r"|'[^'\n\r;|&]*?\.staging/[^'\n\r;|&]+'"
        r"|(?:^|(?<=[\s\"'=,(\[]))[^\s\"';|&,)\]]*?\.staging/[^\s\"';|&,)\]]+",
        _repl, norm_cmd,
    )
    return _TEMP_SANITIZE_RX.sub(_repl_temp, sanitized)


def _is_blocked_outside_staging(cand: Path) -> bool:
    """Esclude Online read-only, namespace NT/device e LocalAppData/AppData protetti dalla whitelist."""
    return _is_nt_device_namespace(str(cand)) or is_nk_proget_online_path(cand) or _is_protected_local_appdata_nk_path(cand)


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
    if eff_root != root_c and (alt := _build_lexical_target_path(raw_s, root_c, root_c)) is not None and alt not in paths:
        paths.append(alt)
    return paths


def _has_sibling_cabina_reparse(
    cand_c: Path, cab_dir: Path, raw_cab: Path, project_root: Path, raw_cand: Optional[Path], raw_target: str,
) -> bool:
    if _has_reparse_between(cand_c, cab_dir):
        return True
    root_c = _canonical_path(project_root)
    eff_root = _resolve_effective_hub_root(root_c)
    raw_s = raw_target if raw_target else (_strip_nt_prefix(str(raw_cand)) if raw_cand is not None else "")
    if not raw_s:
        return False
    if _has_unnorm_reparse_before_dotdot(raw_s, root_c) or (eff_root != root_c and _has_unnorm_reparse_before_dotdot(raw_s, eff_root)):
        return True
    return any(_has_reparse_between(lp, raw_cab) or _has_reparse_between(lp, cab_dir) for lp in _lex_targets_for_raw(raw_s, eff_root, root_c))


def _is_hub_sibling_cabina_target(cand_c: Path, project_root: Path, *, raw_cand: Optional[Path] = None, raw_target: str = "") -> bool:
    """True se cand_c e un target sicuro sotto <parent_hub>/NK_Cabina dalla finestra NK Hub reale."""
    if _is_cabina_workspace_root(project_root):
        return False
    if _has_ntfs_ads_stream(raw_target) or _has_ntfs_ads_stream(str(raw_cand or cand_c)):
        return False
    eff_hub = _resolve_effective_hub_root(project_root)
    if not _is_real_hub_root(eff_hub):
        return False
    raw_cab = eff_hub.parent / "NK_Cabina"
    if _is_path_reparse_point(raw_cab):
        return False
    cab_dir = _canonical_path(raw_cab)
    if (cand_c != cab_dir and cab_dir not in cand_c.parents) or _has_sibling_cabina_reparse(cand_c, cab_dir, raw_cab, project_root, raw_cand, raw_target):
        return False
    if _has_hardlink(cand_c):
        return False
    rel_parts = [p.lower().rstrip(". ") for p in cand_c.relative_to(cab_dir).parts]
    if ".git" in rel_parts or (rel_parts and rel_parts[-1].endswith(_CABINA_BIN_DENY_EXTS)):
        return False
    return cand_c.name.lower().split(":", 1)[0].rstrip(". ") not in (_LOCK_NAMES_LOW | {_CABINA_MARKER})


def _is_whitelisted_outside_staging(cand: Path, project_root: Path, *, raw_target: str = "") -> bool:
    """Verifica se un target fuori da .staging/ appartiene alla whitelist esplicita e sicura (escludendo EX-06)."""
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
    ws_root, eff_root, proj_canon = _canonical_path(_WORKSPACE_ROOT), _resolve_effective_hub_root(project_root), _canonical_path(project_root)
    ext_root = resolve_external_project_root(cand) or resolve_external_project_root(cand, anchor_root=project_root)
    base_roots = (eff_root, proj_canon, ws_root) + ((_canonical_path(ext_root),) if ext_root is not None else ())
    if not any(cand == br or br in cand.parents for br in base_roots) and _is_non_workspace_whitelisted(cand, cand.as_posix().lower()):
        return True
    return _matches_base_roots_whitelist(cand, base_roots)


def _is_protected_redir_path(cand: Path, cand_parts_low: List[str]) -> bool:
    """Verifica se una redirezione colpisce directory protette o percorsi NK Proget/Locale/."""
    return _is_nk_proget_locale_target(cand) or any(p in ("nk_external_projects", *_PROTECTED_PROJECT_SEGMENTS) for p in cand_parts_low)


def _classify_gov_redir_artifact(cand: Path, cand_parts_low: List[str], cand_name_low: str) -> Optional[Dict[str, Any]]:
    """Blocca redirezioni shell dirette verso file lock, tensor_sessions, baseline o checkpoint."""
    if cand_name_low in _LOCK_NAMES_LOW:
        return {"decision": "deny", "reason": f"Direct write to {cand.name} outside .staging/ is forbidden ([RULE-ORACLE-LOCK])."}
    if "nk_tracking" in cand_parts_low and ("tensor_sessions" in cand_parts_low or cand_name_low == "active.json"):
        return {"decision": "deny", "reason": "Direct shell redirection to nk_tracking/tensor_sessions/ or ACTIVE.json outside .staging/ is forbidden."}
    if cand_name_low == "quality_baseline.json":
        return {"decision": "deny", "reason": "Direct shell write to quality_baseline.json outside .staging/ is forbidden."}
    if cand_name_low.startswith("checkpoint_") and cand_name_low.endswith(".json"):
        return {"decision": "deny", "reason": "Direct shell redirection to checkpoint_*.json outside .staging/ is forbidden."}
    return None


def _deny_dynamic_redir(project_root: Path) -> Dict[str, Any]:
    if _is_cabina_workspace_root(project_root):
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "Dynamic or multiline shell redirection target is forbidden in Cabina Control Plane workspace."}
    return {"decision": "deny", "reason": "Dynamic or multiline shell redirection target is forbidden."}


def _check_redir_lex_preconditions(redir_target: str, project_root: Path) -> Optional[Dict[str, Any]]:
    """Esegue i controlli lessicali preliminari (vuoto, ADS, EX-06, reparse) su redir_target."""
    if redir_target == "__empty_redirect__":
        return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "Malformed or empty shell redirection target is forbidden in Cabina Control Plane workspace."} if _is_cabina_workspace_root(project_root) else {"decision": "deny", "reason": "Malformed or empty shell redirection target is forbidden."}
    if "\x00" in redir_target or _is_nt_device_namespace(redir_target):
        return {"decision": "deny", "reason": "NT device namespace paths (\\\\.\\, GLOBALROOT, \\\\?\\Device) or NUL bytes are forbidden in redirection targets."}
    if _has_dynamic_redir_chars(redir_target):
        return _deny_dynamic_redir(project_root)
    if _has_ntfs_ads_stream(redir_target):
        return {"decision": "deny", "reason": "NTFS Alternate Data Streams (:) are forbidden in redirection targets."}
    if _cmd_mentions_protected_local_appdata(redir_target):
        return _deny_local_appdata_nk()
    tc_mod = sys.modules.get("_internal.nk_hook_gate.target_classifier")
    reparse_fn = getattr(tc_mod, "_has_ancestor_reparse_escape", _has_ancestor_reparse_escape) if tc_mod is not None else _has_ancestor_reparse_escape
    if reparse_fn(redir_target, project_root):
        return {"decision": "deny", "reason": "Symlink or reparse point escape on redirection target is forbidden (anti-TOCTOU)."}
    return None


def _deny_cabina_control_plane_ro(cand: Path, project_root: Path, *, raw_target: str = "") -> Optional[Dict[str, Any]]:
    """Blocca scritture/redirezioni fuori da state/, lab/, triage/ nel workspace Cabina."""
    if not _is_cabina_workspace_root(project_root) or _is_cabina_data_subpath(cand, project_root, raw_target=raw_target):
        return None
    return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "Cabina Control Plane workspace allows writes only to state/, lab/, triage/ data files; delegate code edits to NK Hub."}


def _is_any_cabina_path(cand: Path, project_root: Path) -> bool:
    """True se cand ricade in NK_Cabina (workspace Cabina corrente o sibling <parent_hub>/NK_Cabina)."""
    cand_c = _canonical_path(cand)
    if _is_cabina_workspace_root(project_root):
        root_c = _canonical_path(project_root)
        if cand_c == root_c or root_c in cand_c.parents:
            return True
    cab_dir = _canonical_path(_resolve_effective_hub_root(project_root).parent / "NK_Cabina")
    if cand_c == cab_dir or cab_dir in cand_c.parents:
        return True
    return any(p.lower().rstrip(". ") == "nk_cabina" for p in cand_c.parts)


def _deny_leaf_cabina_write(cand: Path, project_root: Path, *, is_leaf: bool = False) -> Optional[Dict[str, Any]]:
    """Blocca scritture su NK_Cabina/* esclusivamente quando is_leaf=True (sub-agenti foglia)."""
    if is_leaf and _is_any_cabina_path(cand, project_root):
        return {
            "decision": "deny",
            "reason_code": "LEAF_CABINA_WRITE_DENIED",
            "reason": "Leaf subagents cannot write to NK_Cabina/*; control-plane mutations belong to top-level orchestrator or Autopilot Plane 2.",
        }
    return None


def _check_redir_base_blocks(cand: Path, project_root: Path, *, strict_external: bool = False, conv_id: str = "", raw_target: str = "") -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.turbo_policy_guard import is_out_of_workspace_write_denied
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if cab_den := _deny_cabina_control_plane_ro(cand, project_root, raw_target=raw_target):
        return cab_den
    return is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external)


def _classify_redirection_target_violation(redir_target: str, project_root: Path, *, strict_external: bool = False, conv_id: str = "") -> Optional[Dict[str, Any]]:
    """Blocca redirezioni o target di scrittura diretti verso file protetti, Online, nk_hooks, ~/.gemini config o EX-06."""
    if lex_denial := _check_redir_lex_preconditions(redir_target, project_root):
        return lex_denial
    expanded_target = _expand_sensitive_path(redir_target)
    cand = _resolve_target_path(expanded_target, project_root)
    if base_den := _check_redir_base_blocks(cand, project_root, strict_external=strict_external, conv_id=conv_id, raw_target=expanded_target):
        return base_den
    if _is_d4_secret_target(cand):
        return {"decision": "deny", "reason_code": "D4_SECRET_WRITE_DENIED", "reason": "Shell write to secret/key/env artifact is forbidden (D-04)."}
    cand_parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    if _is_valid_staging_path(cand, project_root):
        if any(cand_parts_low[i] == ".staging" and cand_parts_low[i + 1] == "lanes" for i in range(len(cand_parts_low) - 1)):
            from _internal.nk_hook_gate.write_gate import _check_direct_lane_write_access
            if lane_den := _check_direct_lane_write_access(cand, conv_id):
                return lane_den
        return None
    cand_name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")
    if cand_name_low == "patch_notes.md":
        return {"decision": "deny", "reason": "Destructive shell write to PATCH_NOTES.md is forbidden; use prepend-only edit_file."}
    if gov_res := _classify_gov_redir_artifact(cand, cand_parts_low, cand_name_low):
        return gov_res
    if _is_whitelisted_outside_staging(cand, project_root, raw_target=expanded_target):
        return None
    if _is_protected_redir_path(cand, cand_parts_low):
        return {"decision": "deny", "reason": "Shell redirection to protected directories outside .staging/ is blocked; use win32_2pc_engine.py."}
    eff_root, proj_canon, ws_root = _resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT)
    if any(cand == br or br in cand.parents for br in (eff_root, proj_canon, ws_root)):
        return {"decision": "deny", "reason": "Default-deny: shell redirection inside project root outside .staging/ is forbidden ([RULE-00])."}
    return None
