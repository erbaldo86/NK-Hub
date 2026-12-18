"""Canonicalizzazione percorsi, blocco NTFS ADS/reparse, Online/EX-06 lock, redirezioni e whitelist staging."""

from __future__ import annotations

import os
import re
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
_CABINA_EXEC_EXTS = (".py", ".ps1", ".bat", ".cmd", ".sh", ".exe", ".dll", ".vbs")

_is_nk_proget_online_target = is_nk_proget_online_path
_is_nk_proget_locale_target = is_nk_proget_locale_path
_cmd_mentions_nk_proget_online = cmd_mentions_nk_proget_online
_cmd_mentions_external_project = cmd_mentions_external_project

_TEMP_SANITIZE_RX = re.compile(
    r'"[^"\n\r;|&]*?(?:%temp%|%tmp%|\$env:temp|\$env:tmp|\$\{env:temp\}|\$\{env:tmp\}|/tmp/|appdata/local/temp|\.gemini/antigravity/brain/)[^"\n\r;|&]*"'
    r"|'[^'\n\r;|&]*?(?:%temp%|%tmp%|\$env:temp|\$env:tmp|\$\{env:temp\}|\$\{env:tmp\}|/tmp/|appdata/local/temp|\.gemini/antigravity/brain/)[^'\n\r;|&]*'"
    r"|(?:^|(?<=[\s\"'=,(\[]))[^\s\"';|&,)\]]*?(?:%temp%|%tmp%|\$env:temp|\$env:tmp|\$\{env:temp\}|\$\{env:tmp\}|/tmp/|appdata/local/temp|\.gemini/antigravity/brain/)[^\s\"';|&,)\]]*",
)


def _deny_online_readonly() -> Dict[str, Any]:
    """Restituisce il verdetto di blocco fail-closed per target o comandi in NK Proget/Online/."""
    return {"decision": "deny", "reason_code": "NK_PROGET_ONLINE_READONLY", "reason": "Direct write, mutation, or staging inside NK Proget/Online/ is forbidden (read-only production release mirror)."}


def _deny_local_appdata_nk() -> Dict[str, Any]:
    """Restituisce il verdetto di blocco fail-closed EX-06 per %LOCALAPPDATA%/nk_hub|nk_holdout/."""
    return {"decision": "deny", "reason_code": "PROTECTED_LOCALAPPDATA_NK_STATE", "reason": "Direct write or mutation targeting %LOCALAPPDATA%/nk_hub/ or nk_holdout/ (Commit Train, HMAC keys, holdout) is forbidden ([RULE-00] / EX-06)."}


def _is_cabina_workspace_root(project_root: Path) -> bool:
    """True se project_root contiene il marker statico non-reparse .cabina_control_plane."""
    root_c = _canonical_path(project_root)
    marker = root_c / _CABINA_MARKER
    return marker.is_file() and not _is_path_reparse_point(root_c) and not _is_path_reparse_point(marker)


def _is_cabina_data_subpath(cand: Path, cabina_root: Path) -> bool:
    """True se cand e un file dati non eseguibile sotto state/, lab/ o triage/ di cabina_root."""
    cand_c, root_c = _canonical_path(cand), _canonical_path(cabina_root)
    if root_c not in cand_c.parents:
        return False
    rel_low = [p.lower().rstrip(". ") for p in cand_c.relative_to(root_c).parts]
    base = rel_low[-1].split(":", 1)[0]
    return len(rel_low) >= 2 and rel_low[0] in _CABINA_DATA_DIRS and not base.endswith(_CABINA_EXEC_EXTS) and base not in _LOCK_NAMES_LOW and base not in _PROTECTED_ROOT_FILENAMES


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
    raw_s = str(p).strip()
    if raw_s.startswith(("\\\\?\\UNC\\", "//?/UNC/")):
        raw_s = "\\\\" + raw_s[8:]
    elif raw_s.startswith(("\\\\?\\", "//?/", "\\\\.\\", "//./")):
        raw_s = raw_s[4:]
    norm_s = os.path.normpath(raw_s.replace("/", os.sep).replace("\\", os.sep))
    try:
        return Path(os.path.normpath(os.path.realpath(norm_s)))
    except Exception:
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
    if (lex_p := _build_lexical_target_path(target_str, eff_root, proj_canon)) is None:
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


def _has_forbidden_redir_prefix(cleaned: str, raw_target: str, low: str) -> bool:
    """Verifica blocchi preliminari su target di redirezione (vuoto, backtick, ADS, .., .wal, Online, EX-06)."""
    if not cleaned or cleaned == "__empty_redirect__" or "`" in raw_target or _has_ntfs_ads_stream(cleaned) or ".." in low or ".wal" in low:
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
    """Valuta file radice sicuri, nk_docs_and_setup e sottopath non-lock di NK_Cabina."""
    if first == "nk_cabina":
        return rel_parts[-1].split(":", 1)[0] not in _LOCK_NAMES_LOW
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
    eff_root, proj_canon, ws_root = _resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT)
    if not any(cand == br or br in cand.parents for br in (eff_root, proj_canon, ws_root)):
        temp_root = _canonical_path(tempfile.gettempdir())
        return (cand == temp_root or temp_root in cand.parents) or ("nk_diagnostics" in [p.lower().rstrip(". ") for p in cand.parts])
    for base_r in (eff_root, proj_canon):
        if cand == base_r or base_r in cand.parents:
            try:
                rel_parts = [p.lower().rstrip(". ") for p in cand.relative_to(base_r).parts]
                if rel_parts and rel_parts[0] == "nk_diagnostics":
                    return True
            except ValueError:
                continue
    return False


def _sanitize_staged_tokens_in_cmd(cmd_low: str) -> str:
    """Rimuove dal comando shell i soli token che puntano legittimamente a .staging/ o %TEMP%/%TMP%."""
    def _repl(match: re.Match[str]) -> str:
        tok = match.group(0)
        if _is_unsafe_staged_token(tok) or any(bad in tok.split(".staging/", 1)[0] for bad in _PROD_DIR_PREFIXES):
            return tok
        return " __staged_safe__ "

    def _repl_temp(match: re.Match[str]) -> str:
        tok = match.group(0)
        if ".." in tok or _cmd_mentions_protected_local_appdata(tok):
            return tok
        norm_tok = tok.lstrip("./\"'")
        if norm_tok.startswith(_SAFE_TEMP_PREFIXES):
            return " __temp_safe__ "
        for marker in ("appdata/local/temp", ".gemini/antigravity/brain/"):
            if marker in norm_tok and not any(bad in norm_tok.split(marker, 1)[0] for bad in _PROD_DIR_PREFIXES):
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


def _is_hub_sibling_cabina_target(cand_c: Path, project_root: Path) -> bool:
    """True se cand_c e un target non-lock sotto <parent_hub>/NK_Cabina dalla finestra NK Hub."""
    if _is_cabina_workspace_root(project_root):
        return False
    eff_hub = _resolve_effective_hub_root(project_root)
    cab_dir = _canonical_path((eff_hub.parent if eff_hub.name.lower() == "nk_hub" else eff_hub) / "NK_Cabina")
    if cand_c != cab_dir and cab_dir not in cand_c.parents:
        return False
    return cand_c.name.lower().split(":", 1)[0].rstrip(". ") not in _LOCK_NAMES_LOW


def _is_cabina_whitelisted_target(cand: Path, project_root: Path) -> bool:
    """True se cand e ammesso fuori staging nel control plane Cabina o dalla finestra NK Hub."""
    if _is_cabina_workspace_root(project_root):
        return _is_cabina_data_subpath(cand, project_root)
    return _is_hub_sibling_cabina_target(cand, project_root)


def _is_whitelisted_outside_staging(cand: Path, project_root: Path) -> bool:
    """Verifica se un target fuori da .staging/ appartiene alla whitelist esplicita e sicura (escludendo EX-06)."""
    cand = _canonical_path(cand)
    if _is_blocked_outside_staging(cand):
        return False
    if _is_cabina_whitelisted_target(cand, project_root):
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


def _check_redir_lex_preconditions(redir_target: str, project_root: Path) -> Optional[Dict[str, Any]]:
    """Esegue i controlli lessicali preliminari (vuoto, ADS, EX-06, reparse) su redir_target."""
    if redir_target == "__empty_redirect__":
        return {"decision": "deny", "reason": "Malformed or empty shell redirection target is forbidden."}
    if _has_ntfs_ads_stream(redir_target):
        return {"decision": "deny", "reason": "NTFS Alternate Data Streams (:) are forbidden in redirection targets."}
    if _cmd_mentions_protected_local_appdata(redir_target):
        return _deny_local_appdata_nk()
    tc_mod = sys.modules.get("_internal.nk_hook_gate.target_classifier")
    reparse_fn = getattr(tc_mod, "_has_ancestor_reparse_escape", _has_ancestor_reparse_escape) if tc_mod is not None else _has_ancestor_reparse_escape
    if reparse_fn(redir_target, project_root):
        return {"decision": "deny", "reason": "Symlink or reparse point escape on redirection target is forbidden (anti-TOCTOU)."}
    return None


def _deny_cabina_control_plane_ro(cand: Path, project_root: Path) -> Optional[Dict[str, Any]]:
    """Blocca scritture/redirezioni fuori da state/, lab/, triage/ o TEMP esterno nel workspace Cabina."""
    if not _is_cabina_workspace_root(project_root) or _is_cabina_data_subpath(cand, project_root):
        return None
    cand_c, root_c = _canonical_path(cand), _canonical_path(project_root)
    if cand_c != root_c and root_c not in cand_c.parents and _is_temp_root_path(cand):
        return None
    return {"decision": "deny", "reason_code": "CABINA_CONTROL_PLANE_RO", "reason": "Cabina Control Plane workspace allows writes only to state/, lab/, triage/ data files; delegate code edits to NK Hub."}


def _check_redir_base_blocks(cand: Path, project_root: Path, *, strict_external: bool = False, conv_id: str = "") -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.turbo_policy_guard import is_out_of_workspace_write_denied
    if _is_nk_proget_online_target(cand):
        return _deny_online_readonly()
    if _is_protected_local_appdata_nk_path(cand):
        return _deny_local_appdata_nk()
    if cab_den := _deny_cabina_control_plane_ro(cand, project_root):
        return cab_den
    return is_out_of_workspace_write_denied(cand, project_root, conv_id, strict_external)


def _classify_redirection_target_violation(redir_target: str, project_root: Path, *, strict_external: bool = False, conv_id: str = "") -> Optional[Dict[str, Any]]:
    """Blocca redirezioni o target di scrittura diretti verso file protetti, Online, nk_hooks, ~/.gemini config o EX-06."""
    if lex_denial := _check_redir_lex_preconditions(redir_target, project_root):
        return lex_denial
    cand = _resolve_target_path(_expand_sensitive_path(redir_target), project_root)
    if base_den := _check_redir_base_blocks(cand, project_root, strict_external=strict_external, conv_id=conv_id):
        return base_den
    if _is_valid_staging_path(cand, project_root):
        return None
    cand_parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    cand_name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")
    if cand_name_low == "patch_notes.md":
        return {"decision": "deny", "reason": "Destructive shell write to PATCH_NOTES.md is forbidden; use prepend-only edit_file."}
    if gov_res := _classify_gov_redir_artifact(cand, cand_parts_low, cand_name_low):
        return gov_res
    if _is_whitelisted_outside_staging(cand, project_root):
        return None
    if _is_protected_redir_path(cand, cand_parts_low):
        return {"decision": "deny", "reason": "Shell redirection to protected directories outside .staging/ is blocked; use win32_2pc_engine.py."}
    eff_root, proj_canon, ws_root = _resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT)
    if any(cand == br or br in cand.parents for br in (eff_root, proj_canon, ws_root)):
        return {"decision": "deny", "reason": "Default-deny: shell redirection inside project root outside .staging/ is forbidden ([RULE-00])."}
    return None
