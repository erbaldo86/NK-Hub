# -*- coding: utf-8 -*-
"""Allowlist RO strict per ~/.gemini (brain, scratch/teamwork, builtin/skills, mcp/, config/plugins/) pure-stdlib (-S)."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import List, Optional

_RO_GEMINI_ALLOWED_EXTS = frozenset((".json", ".md", ".txt"))
_TEAMWORK_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_BUILTIN_SKILL_FILE_RE = re.compile(
    r"^(?:[a-z]:(?:/[^/\n\r;|&]+)*|/|~|%userprofile%|%home%|\$home)"
    r"/\.gemini/antigravity/builtin/skills/[a-z0-9_.-]+/[^\s;|&\"']+$",
    re.IGNORECASE,
)
_MCP_SCHEMA_FILE_RE = re.compile(
    r"^(?:[a-z]:(?:/[^/\n\r;|&]+)*|/|~|%userprofile%|%home%|\$home)"
    r"/\.gemini/antigravity/mcp/[a-z0-9_.-]+/[^\s;|&\"']+\.(?:json|md)$",
    re.IGNORECASE,
)
_PLUGIN_SKILL_FILE_RE = re.compile(
    r"^(?:[a-z]:(?:/[^/\n\r;|&]+)*|/|~|%userprofile%|%home%|\$home)"
    r"/\.gemini/config/plugins/[a-z0-9_.-]+/skills/(?:[a-z0-9_.-]+/)*[^\s;|&\"']+\.(?:md|json|txt)$",
    re.IGNORECASE,
)


def is_safe_teamwork_run_id(run_id: str) -> bool:
    """Verifica che run_id rispetti ^[A-Za-z0-9._-]{1,128}$ senza '.' o '..'."""
    return bool(
        run_id
        and run_id not in (".", "..")
        and ".." not in run_id
        and _TEAMWORK_RUN_ID_RE.fullmatch(run_id)
    )


def _extract_raw_teamwork_run_id(cand_c: Path) -> str:
    parts = cand_c.parts
    for idx, part in enumerate(parts):
        if part.lower().rstrip(". ") == ".gemini":
            return parts[idx + 4] if idx + 4 < len(parts) else ""
    return ""


def _is_teamwork_subpath_allowed(sub_parts: List[str], under_home: bool, cand_c: Path) -> bool:
    """Consente accesso RO/write sotto ~/.gemini/antigravity/scratch/teamwork/<safe_run_id>/."""
    if not under_home or len(sub_parts) < 4:
        return False
    if any(p == ".." for p in sub_parts) or any(p == ".." for p in cand_c.parts):
        return False
    raw_run_id = _extract_raw_teamwork_run_id(cand_c) or sub_parts[3]
    return is_safe_teamwork_run_id(raw_run_id)


def is_ro_gemini_allowlisted_str(norm: str) -> bool:
    """True se il path normalizzato punta esattamente a un file skill/mcp/plugin consentito in RO."""
    if norm.lower().count(".gemini") != 1 or ".." in norm.split("/"):
        return False
    stripped = norm.strip()
    return bool(
        _BUILTIN_SKILL_FILE_RE.fullmatch(stripped)
        or _MCP_SCHEMA_FILE_RE.fullmatch(stripped)
        or _PLUGIN_SKILL_FILE_RE.fullmatch(stripped)
    )


def _is_brain_subpath_allowed(sub_parts: List[str], under_home: bool, conv_id: Optional[str]) -> bool:
    """Consente lettura RO di ~/.gemini/antigravity/brain/<cid>[/<file>] (incluso cross-conversation)."""
    if not under_home or len(sub_parts) < 3 or not sub_parts[2]:
        return False
    if conv_id is not None and (not conv_id or conv_id.startswith("default_")):
        return False
    return True


def _is_builtin_or_mcp_ro(sub_parts: List[str], cand_c: Path) -> bool:
    if sub_parts[:3] == ["antigravity", "builtin", "skills"]:
        return len(sub_parts) >= 5 and bool(sub_parts[3] and sub_parts[4])
    if sub_parts[:2] == ["antigravity", "mcp"]:
        return len(sub_parts) >= 4 and bool(sub_parts[2] and sub_parts[3]) and cand_c.suffix.lower() in (".json", ".md")
    return False


def _is_plugin_skill_ro(sub_parts: List[str], cand_c: Path) -> bool:
    is_plug = sub_parts[:2] == ["config", "plugins"] and len(sub_parts) >= 5 and sub_parts[3] == "skills"
    return bool(is_plug and sub_parts[2] and all(sub_parts[4:]) and cand_c.suffix.lower() in _RO_GEMINI_ALLOWED_EXTS)


def _is_ro_skill_or_mcp_cand(sub_parts: List[str], under_home: bool, cand_c: Path) -> bool:
    if not under_home or cand_c.is_dir():
        return False
    return _is_builtin_or_mcp_ro(sub_parts, cand_c) or _is_plugin_skill_ro(sub_parts, cand_c)


def is_allowed_gemini_ro_cand(
    sub_parts: List[str], under_home: bool, conv_id: Optional[str], allow_ro_gemini: bool, cand_c: Path,
) -> bool:
    """Consente lettura RO strict sotto ~/.gemini per brain/, scratch/teamwork/, builtin/skills/, mcp/ e config/plugins/*/skills/."""
    if sub_parts[:2] == ["antigravity", "brain"]:
        return _is_brain_subpath_allowed(sub_parts, under_home, conv_id)
    if sub_parts[:3] == ["antigravity", "scratch", "teamwork"]:
        return _is_teamwork_subpath_allowed(sub_parts, under_home, cand_c)
    return bool(allow_ro_gemini) and _is_ro_skill_or_mcp_cand(sub_parts, under_home, cand_c)


def _temp_runtime_roots() -> tuple[Path, ...]:
    cands = [v.strip() for k in ("TEMP", "TMP", "TMPDIR") if (v := os.environ.get(k, "").strip())]
    if not cands:
        cands = [tempfile.gettempdir()]
    return tuple(Path(os.path.realpath(os.path.expanduser(c))) for c in cands)


def _is_under_temp_runtime(cand_c: Path) -> bool:
    return any(cand_c == r or r in cand_c.parents for r in _temp_runtime_roots())


def _has_env_runtime_match(cand_c: Path) -> bool:
    for env_key in ("NK_HOOKS_TEMP_DIR", "NK_PARALLEL_DIR", "NK_MISSION_HUB_DIR"):
        if env_val := os.environ.get(env_key, "").strip():
            canon = Path(os.path.realpath(os.path.expanduser(env_val)))
            if cand_c == canon or canon in cand_c.parents:
                return True
    return False


def _has_exempt_before_hub(parts: tuple[str, ...]) -> bool:
    lows = [p.lower().rstrip(". ") for p in parts]
    if "nk_mission_hub" not in lows:
        return False
    idx = lows.index("nk_mission_hub")
    return bool(set(lows[:idx]) & {".staging", "scripts", "_internal"})


def is_protected_temp_runtime_dir(cand_c: Path, raw_parts: tuple[str, ...]) -> bool:
    """True per directory di stato/registry runtime protette in %TEMP% (nk_hooks, nk_parallel, nk_mission_hub)."""
    if _has_env_runtime_match(cand_c):
        return True
    norm_parts = {p.lower().rstrip(". ") for p in (*raw_parts, *cand_c.parts)}
    if norm_parts & {"nk_hooks", "nk_parallel"}:
        return True
    if "nk_mission_hub" in norm_parts and not (_has_exempt_before_hub(raw_parts) and _has_exempt_before_hub(cand_c.parts)):
        return _is_under_temp_runtime(cand_c)
    return False
