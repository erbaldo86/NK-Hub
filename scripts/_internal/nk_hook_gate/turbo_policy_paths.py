# -*- coding: utf-8 -*-
"""Helper pure-stdlib (-S) per path confidenziali EX-06, holdout, ~/.gemini e provenienza brain."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from _internal.nk_hook_gate.core_env import _WORKSPACE_ROOT, _is_safe_conv_id
from _internal.nk_hook_gate.gemini_ro_allowlist import (
    _is_brain_subpath_allowed,
    is_allowed_gemini_ro_cand,
    is_protected_temp_runtime_dir,
    is_ro_gemini_allowlisted_str,
)
from _internal.nk_hook_gate.json_io import _is_path_reparse_point
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _cmd_mentions_protected_local_appdata,
    _is_protected_local_appdata_nk_path,
    _is_valid_staging_path,
    _resolve_effective_hub_root,
    _resolve_target_path,
)

_RO_PATH_KEYS = (
    "TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path",
    "file_path", "filePath", "SearchPath", "search_path", "searchPath",
    "SearchDirectory", "search_directory", "searchDirectory",
    "DirectoryPath", "directory_path", "directoryPath", "file", "target",
)
_RO_FILTER_KEYS = ("Includes", "includes", "Pattern", "pattern", "Glob", "glob")
_RO_QUERY_KEYS = ("Query", "query")
_QUERY_PATH_HINT_RE = re.compile(r"(?:[/\\]|~|%localappdata%|%userprofile%|\$env:|\.gemini/|holdout)", re.IGNORECASE)
_GEMINI_CONFIG_RE = re.compile(
    r"(?:^|[/~\\])\.gemini(?=$|[\s\"';|&)]|[/\\](?!"
    r"(?:antigravity[/\\]brain[/\\](?![^\s\"';|&)]*(?:^|[/\\])\.\.(?:[/\\\s\"';|&)]|$))[^/\\\s\"';|&]+(?:[/\\\s\"';|&)]|$)"
    r"|antigravity[/\\]scratch[/\\]teamwork[/\\](?![^\s\"';|&)]*(?:^|[/\\])\.\.?(?:[/\\\s\"';|&)]|$)|[^\s\"';|&)]*\.\.)[A-Za-z0-9._-]{1,128}(?:[/\\\s\"';|&)]|$))"
    r"))",
    re.IGNORECASE,
)
_HOLDOUT_PATH_RE = re.compile(
    r"(?:^|[\s\"'/\\,;()\[\]=])(?:oracle_holdout|tests[/\\]+holdout|tests_holdout_lock\.json|oracle_lock_holdout\.json)(?:$|[\s\"'/\\,;()\[\]])",
    re.IGNORECASE,
)
_ENV_EXPAND_RE = re.compile(
    r"%(USERPROFILE|LOCALAPPDATA|TEMP|TMP|WINDIR|SYSTEMROOT|PROGRAMFILES(?:\(X86\))?)%|\$\{?env:(USERPROFILE|LOCALAPPDATA|TEMP|TMP|WINDIR|SYSTEMROOT|PROGRAMFILES(?:\(X86\))?)\}?|\$HOME\b",
    re.IGNORECASE,
)
_SYSTEM_WIN_TOP_DIRS = frozenset(("windows", "program files", "program files (x86)"))
_FILTER_SENSITIVE_HINTS = (
    "oracle_holdout", "tests/holdout", "holdout", ".gemini", "nk_holdout",
    "appdata/local/nk_hub", "localappdata/nk_hub", "localappdata",
    "tests_holdout_lock", "oracle_lock_holdout",
)
_RO_BUILTIN_SKILL_TOOLS = frozenset(("read_file", "view_file"))


def _strip_quotes(raw_s: str) -> str:
    s = raw_s.strip()
    return s[1:-1].strip() if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"') else s


def _is_active_conv_id(conv_id: Optional[str]) -> bool:
    return bool(conv_id and not conv_id.startswith("default_"))


def _lookup_home_or_la(key: str) -> str:
    if key == "LOCALAPPDATA":
        return os.environ.get("LOCALAPPDATA") or str(Path(os.path.expanduser("~")) / "AppData" / "Local")
    return os.environ.get("USERPROFILE") or os.environ.get("HOME") or os.path.expanduser("~")


def _lookup_env_placeholder(key: str) -> str:
    if key in ("USERPROFILE", "HOME", "LOCALAPPDATA"):
        return _lookup_home_or_la(key)
    if key in ("WINDIR", "SYSTEMROOT"):
        return os.environ.get(key) or os.environ.get("SystemRoot") or r"C:\Windows"
    if key.startswith("PROGRAMFILES"):
        return os.environ.get(key) or (r"C:\Program Files (x86)" if "X86" in key else r"C:\Program Files")
    return os.environ.get(key) or tempfile.gettempdir()


def _expand_sensitive_path(raw_s: str) -> str:
    """Espande ~, %USERPROFILE%, %LOCALAPPDATA%, %WINDIR%, %PROGRAMFILES% e %TEMP%/%TMP%."""
    cleaned = _strip_quotes(raw_s)
    if cleaned == "~" or cleaned.startswith(("~/", "~\\")):
        cleaned = os.path.expanduser("~") + cleaned[1:]
    return _ENV_EXPAND_RE.sub(lambda m: _lookup_env_placeholder((m.group(1) or m.group(2) or "HOME").upper()), cleaned)


def _home_gemini_root() -> Path:
    return _canonical_path(Path(_lookup_env_placeholder("HOME")) / ".gemini")


def _home_brain_root() -> Path:
    return _canonical_path(Path(_lookup_env_placeholder("HOME")) / ".gemini" / "antigravity" / "brain")


def _home_teamwork_root() -> Path:
    return _canonical_path(Path(_lookup_env_placeholder("HOME")) / ".gemini" / "antigravity" / "scratch" / "teamwork")


def _has_reparse_in_gemini_path(cand: Path) -> bool:
    """True se cand o un suo antenato sotto ~/.gemini/ (inclusa .gemini) e un symlink o reparse point."""
    try:
        parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    except Exception:
        return True
    if ".gemini" not in parts_low:
        return False
    cur = cand
    for _ in range(len(parts_low) + 1):
        if (cur.exists() or cur.is_symlink()) and _is_path_reparse_point(cur):
            return True
        if cur.name.lower().rstrip(". ") == ".gemini" or cur.parent == cur:
            break
        cur = cur.parent
    return False


def _is_brain_subpath_denied(sub_parts: List[str], under_home: bool, conv_id: Optional[str]) -> bool:
    return not _is_brain_subpath_allowed(sub_parts, under_home, conv_id)


def _is_gemini_config_cand(cand: Path, conv_id: Optional[str] = None, *, allow_builtin_skills: bool = False) -> bool:
    if _has_reparse_in_gemini_path(cand):
        return True
    cand_c, home_gem = _canonical_path(cand), _home_gemini_root()
    parts_low = [p.lower().rstrip(". ") for p in cand_c.parts]
    if ".gemini" not in parts_low:
        return False
    sub_parts = parts_low[parts_low.index(".gemini") + 1 :]
    under_home = cand_c == home_gem or home_gem in cand_c.parents
    return not is_allowed_gemini_ro_cand(sub_parts, under_home, conv_id, allow_builtin_skills, cand_c)


def _is_sensitive_parent_dir(cand: Path, parts_low: List[str]) -> bool:
    if (parts_low and parts_low[-1] == "nk_tracking") or (len(parts_low) >= 2 and parts_low[-2:] == ["appdata", "local"]):
        return True
    return _canonical_path(cand) in (_canonical_path(_lookup_env_placeholder("HOME")), _canonical_path(_lookup_env_placeholder("LOCALAPPDATA")))


def _is_holdout_cand_parts(cand: Path, parts_low: List[str]) -> bool:
    name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")
    if "oracle_holdout" in parts_low or name_low in ("tests_holdout_lock.json", "oracle_lock_holdout.json"):
        return True
    return any(parts_low[i] == "tests" and parts_low[i + 1] == "holdout" for i in range(len(parts_low) - 1))


def _has_sensitive_read_text(raw_s: str, *, allow_builtin_skills: bool = False) -> bool:
    norm = raw_s.replace("\\", "/")
    if _cmd_mentions_protected_local_appdata(raw_s) or _HOLDOUT_PATH_RE.search(norm):
        return True
    if allow_builtin_skills and is_ro_gemini_allowlisted_str(norm):
        return False
    return bool(_GEMINI_CONFIG_RE.search(norm))


def is_sensitive_read_target(
    raw_path: str, project_root: Path, conv_id: Optional[str] = None, *, allow_builtin_skills: bool = False,
) -> bool:
    """True per EX-06, oracle_holdout/tests/holdout, dir padre sensibili o ~/.gemini fuori allowlist RO."""
    if not (raw_s := _strip_quotes(str(raw_path or ""))):
        return False
    if _has_sensitive_read_text(raw_s, allow_builtin_skills=allow_builtin_skills):
        return True
    cand = _resolve_target_path(_expand_sensitive_path(raw_s), project_root)
    if _is_protected_local_appdata_nk_path(cand) or _is_gemini_config_cand(cand, conv_id=conv_id, allow_builtin_skills=allow_builtin_skills):
        return True
    parts_low = [p.lower().rstrip(". ") for p in cand.parts]
    return _is_sensitive_parent_dir(cand, parts_low) or _is_holdout_cand_parts(cand, parts_low)


def _append_str_or_list(args: Dict[str, Any], keys: tuple[str, ...], dest: List[str]) -> None:
    for k in keys:
        val = args.get(k)
        if isinstance(val, str) and val.strip():
            dest.append(val)
        elif isinstance(val, list):
            dest.extend(str(x) for x in val if isinstance(x, str) and x.strip())


def _collect_ro_candidates(args: Dict[str, Any]) -> tuple[List[str], List[str]]:
    cands, filters = [], []
    _append_str_or_list(args, _RO_PATH_KEYS, cands)
    _append_str_or_list(args, _RO_FILTER_KEYS, filters)
    for k in _RO_QUERY_KEYS:
        if isinstance(qval := args.get(k), str) and qval.strip() and _QUERY_PATH_HINT_RE.search(qval):
            cands.append(qval)
    return cands, filters


def check_readonly_tool_confidentiality(
    tool_name: str, args: Dict[str, Any], project_root: Path, conv_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Blocca letture su target EX-06, holdout, dir padre o ~/.gemini fuori allowlist RO."""
    if not isinstance(args, dict):
        return None
    allow_bs = str(tool_name or "").strip().lower() in _RO_BUILTIN_SKILL_TOOLS
    cands, filters = _collect_ro_candidates(args)
    if any(is_sensitive_read_target(item, project_root, conv_id=conv_id, allow_builtin_skills=allow_bs) for item in cands):
        return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Read access to protected EX-06, holdout, or ~/.gemini config target is denied."}
    for flt in filters:
        flt_low = flt.replace("\\", "/").lower()
        if any(h in flt_low for h in _FILTER_SENSITIVE_HINTS) or is_sensitive_read_target(flt, project_root, conv_id=conv_id):
            return {"decision": "deny", "reason_code": "EX06_READ_DENIED", "reason": "Filter/pattern targeting protected EX-06, holdout, or ~/.gemini target is denied."}
    return None


def is_nk_hooks_write_target(cand: Path) -> bool:
    """True se cand punta a nk_hooks, nk_parallel o nk_mission_hub in %TEMP%."""
    return is_protected_temp_runtime_dir(_canonical_path(cand), cand.parts)


def _is_brain_logs_subpath(rel_parts: tuple[str, ...]) -> bool:
    return len(rel_parts) >= 3 and rel_parts[1].lower() == ".system_generated" and rel_parts[2].lower() == "logs"


def _read_subagent_head_bytes(child_tp: Path) -> bytes:
    if _has_reparse_in_gemini_path(child_tp) or not child_tp.is_file():
        return b""
    try:
        with open(child_tp, "rb") as fh:
            return fh.read(16384)
    except OSError:
        return b""


def _is_valid_subagent_sender_line(raw_ln: bytes, sender_pat: re.Pattern[str], spoof_sets: tuple[Any, ...], marker_fn: Any) -> bool:
    spoof_srcs, spoof_types, spoof_roles = spoof_sets
    try:
        data = json.loads(raw_ln.decode("utf-8", errors="replace"))
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    if (
        str(data.get("source") or "").strip().upper() in spoof_srcs
        or str(data.get("type") or "").strip().upper() in spoof_types
        or str(data.get("role") or "").strip().lower() in spoof_roles
    ):
        return False
    raw_idx = data.get("step_index")
    step_idx = 1 if raw_idx is None else raw_idx
    if isinstance(step_idx, bool) or not isinstance(step_idx, int) or not (0 <= step_idx <= 2):
        return False
    content = str(data.get("content") or "")
    return marker_fn(content) and bool(sender_pat.search(content))


def _verify_parent_brain_provenance(brain_root: Path, child_conv_id: str, parent_cid: str) -> bool:
    """Verifica via transcript_guards TV-03 che il child transcript attesti sender=<parent_cid>."""
    if not (_is_active_conv_id(child_conv_id) and _is_active_conv_id(parent_cid) and _is_safe_conv_id(child_conv_id) and _is_safe_conv_id(parent_cid)):
        return False
    head_bytes = _read_subagent_head_bytes(brain_root / child_conv_id / ".system_generated" / "logs" / "transcript.jsonl")
    if not head_bytes:
        return False
    from _internal.nk_common.transcript_guards import (
        SPOOF_ROLES, SPOOF_SOURCES, SPOOF_TYPES, _content_has_subagent_marker, is_subagent_head_bytes,
    )
    if not is_subagent_head_bytes(head_bytes, max_non_empty=5):
        return False
    sender_pat = re.compile(rf"(?<![A-Za-z0-9_-])sender\s*=\s*{re.escape(parent_cid)}(?=$|[\s\"'<>\],;])", re.IGNORECASE)
    non_empty_lines = [ln for raw_ln in head_bytes.splitlines() if (ln := raw_ln.strip())][:5]
    spoof_sets = (SPOOF_SOURCES, SPOOF_TYPES, SPOOF_ROLES)
    return any(_is_valid_subagent_sender_line(ln, sender_pat, spoof_sets, _content_has_subagent_marker) for ln in non_empty_lines)


def _is_authorized_brain_rel_write(brain_root: Path, conv_id: str, rel_parts: tuple[str, ...]) -> bool:
    if not _is_active_conv_id(conv_id) or not rel_parts:
        return False
    if rel_parts[0].lower() == conv_id.lower():
        return True
    return len(rel_parts) >= 2 and rel_parts[1].lower() == "scratch" and _verify_parent_brain_provenance(brain_root, conv_id, rel_parts[0])


def _is_temp_or_workspace_path(cand_c: Path, project_root: Path) -> bool:
    from _internal.nk_hook_gate.target_classifier_helpers import _is_temp_root_path
    base_roots = (_resolve_effective_hub_root(project_root), _canonical_path(project_root), _canonical_path(_WORKSPACE_ROOT))
    return _is_temp_root_path(cand_c) or _is_valid_staging_path(cand_c, project_root) or any(cand_c == br or br in cand_c.parents for br in base_roots)
