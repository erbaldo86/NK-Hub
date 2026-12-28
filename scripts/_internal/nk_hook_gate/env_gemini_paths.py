# [ROLE]: Pure-stdlib temp/env expansion, Gemini RO allowlist, and runtime temp dir guards.
"""Temp/env path expansion, Gemini RO subpath allowlists, and protected temp dir checks."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import List, Optional

_TEMP_ENV_RE = re.compile(
    r"%(TEMP|TMP|LOCALAPPDATA)%|\$\{env:(TEMP|TMP|LOCALAPPDATA)\}"
    r"|\$env:(TEMP|TMP|LOCALAPPDATA)\b",
    re.IGNORECASE,
)
_RO_GEMINI_ALLOWED_EXTS = frozenset((".json", ".md", ".txt"))
_TEAMWORK_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_BUILTIN_SKILL_FILE_RE = re.compile(
    r"^(?:(?:[a-z]:)?(?:/[^/\n\r;|&]+)*|~|%userprofile%|%home%|\$home)"
    r"/\.gemini/antigravity/builtin/skills/[a-z0-9_.-]+/[^\s;|&\"']+$",
    re.IGNORECASE,
)
_MCP_SCHEMA_FILE_RE = re.compile(
    r"^(?:(?:[a-z]:)?(?:/[^/\n\r;|&]+)*|~|%userprofile%|%home%|\$home)"
    r"/\.gemini/antigravity/mcp/[a-z0-9_.-]+/[^\s;|&\"']+\.(?:json|md)$",
    re.IGNORECASE,
)
_PLUGIN_SKILL_FILE_RE = re.compile(
    r"^(?:(?:[a-z]:)?(?:/[^/\n\r;|&]+)*|~|%userprofile%|%home%|\$home)"
    r"/\.gemini/config/plugins/[a-z0-9_.-]+/skills/"
    r"(?:[a-z0-9_.-]+/)*[^\s;|&\"']+\.(?:md|json|txt)$",
    re.IGNORECASE,
)
_ENV_EXPAND_RE = re.compile(
    r"%(USERPROFILE|LOCALAPPDATA|TEMP|TMP|WINDIR|SYSTEMROOT|PROGRAMFILES(?:\(X86\))?)%"
    r"|\$\{?env:(USERPROFILE|LOCALAPPDATA|TEMP|TMP|WINDIR|SYSTEMROOT|PROGRAMFILES(?:\(X86\))?)\}?"
    r"|\$HOME\b",
    re.IGNORECASE,
)


def _strip_outer_quotes(raw_s: str) -> str:
    s = raw_s.strip()
    return s[1:-1].strip() if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"') else s


def expand_temp_env_vars(raw_path: str) -> str:
    """Espande %TEMP%, %TMP%, $env:TEMP, $env:TMP e %LOCALAPPDATA% prima di risolvere il path."""
    if not raw_path or (
        "%" not in raw_path and "$env:" not in raw_path.lower() and "${env:" not in raw_path.lower()
    ):
        return raw_path
    temp_val = os.environ.get("TEMP", "").strip() or tempfile.gettempdir()
    tmp_val = os.environ.get("TMP", "").strip() or temp_val
    local_val = ""
    try:
        from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir

        local_val = str(resolve_local_appdata_dir())
    except (ImportError, OSError):
        local_val = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_val and temp_val.replace("\\", "/").rstrip("/").lower().endswith(
        "/appdata/local/temp"
    ):
        local_val = str(Path(temp_val).parent)
    mapping = {"temp": temp_val, "tmp": tmp_val, "localappdata": local_val}

    def _repl(match: re.Match[str]) -> str:
        val = mapping.get((match.group(1) or match.group(2) or match.group(3) or "").lower(), "")
        return val or match.group(0)

    return _TEMP_ENV_RE.sub(_repl, raw_path)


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
    if (
        not under_home
        or len(sub_parts) < 4
        or any(p == ".." for p in sub_parts)
        or any(p == ".." for p in cand_c.parts)
    ):
        return False
    return is_safe_teamwork_run_id(_extract_raw_teamwork_run_id(cand_c) or sub_parts[3])


def is_ro_gemini_allowlisted_str(norm: str) -> bool:
    """True se il path normalizzato punta esattamente a un file skill/mcp/plugin RO consentito."""
    if norm.lower().count(".gemini") != 1 or ".." in norm.split("/"):
        return False
    stripped = norm.strip()
    return bool(
        _BUILTIN_SKILL_FILE_RE.fullmatch(stripped)
        or _MCP_SCHEMA_FILE_RE.fullmatch(stripped)
        or _PLUGIN_SKILL_FILE_RE.fullmatch(stripped)
    )


def _is_brain_subpath_allowed(
    sub_parts: List[str], under_home: bool, conv_id: Optional[str]
) -> bool:
    """Consente lettura RO di ~/.gemini/antigravity/brain/<cid>[/<file>]."""
    if not under_home or len(sub_parts) < 3 or not sub_parts[2]:
        return False
    return not (conv_id is not None and (not conv_id or conv_id.startswith("default_")))


def _is_builtin_or_mcp_ro(sub_parts: List[str], cand_c: Path) -> bool:
    if sub_parts[:3] == ["antigravity", "builtin", "skills"]:
        return len(sub_parts) >= 5 and bool(sub_parts[3] and sub_parts[4])
    if sub_parts[:2] == ["antigravity", "mcp"]:
        return (
            len(sub_parts) >= 4
            and bool(sub_parts[2] and sub_parts[3])
            and cand_c.suffix.lower() in (".json", ".md")
        )
    return False


def _is_plugin_skill_ro(sub_parts: List[str], cand_c: Path) -> bool:
    is_plug = (
        sub_parts[:2] == ["config", "plugins"] and len(sub_parts) >= 5 and sub_parts[3] == "skills"
    )
    return bool(
        is_plug
        and sub_parts[2]
        and all(sub_parts[4:])
        and cand_c.suffix.lower() in _RO_GEMINI_ALLOWED_EXTS
    )


def _is_ro_skill_or_mcp_cand(sub_parts: List[str], under_home: bool, cand_c: Path) -> bool:
    return bool(
        under_home
        and not cand_c.is_dir()
        and (_is_builtin_or_mcp_ro(sub_parts, cand_c) or _is_plugin_skill_ro(sub_parts, cand_c))
    )


def is_allowed_gemini_ro_cand(
    sub_parts: List[str],
    under_home: bool,
    conv_id: Optional[str],
    allow_ro_gemini: bool,
    cand_c: Path,
) -> bool:
    """Consente lettura RO strict sotto ~/.gemini per brain, teamwork, skill, mcp e plugin."""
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
    return bool(set(lows[: lows.index("nk_mission_hub")]) & {".staging", "scripts", "_internal"})


def is_protected_temp_runtime_dir(cand_c: Path, raw_parts: tuple[str, ...]) -> bool:
    """True per directory di stato/registry runtime protette in %TEMP%."""
    cand_r = Path(os.path.realpath(os.path.expanduser(str(cand_c))))
    if _has_env_runtime_match(cand_r):
        return True
    norm_parts = {p.lower().rstrip(". ") for p in (*raw_parts, *cand_c.parts, *cand_r.parts)}
    if norm_parts & {"nk_hooks", "nk_parallel"}:
        return True
    exempt_all = (
        _has_exempt_before_hub(raw_parts)
        and _has_exempt_before_hub(cand_c.parts)
        and _has_exempt_before_hub(cand_r.parts)
    )
    if "nk_mission_hub" in norm_parts and not exempt_all:
        return any(cand_r == r or r in cand_r.parents for r in _temp_runtime_roots())
    return False


def _lookup_home_or_la(key: str) -> str:
    if key == "LOCALAPPDATA":
        try:
            from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir

            return str(resolve_local_appdata_dir())
        except (ImportError, OSError):
            return os.environ.get("LOCALAPPDATA") or str(
                Path(os.path.expanduser("~")) / "AppData" / "Local"
            )
    return os.environ.get("USERPROFILE") or os.environ.get("HOME") or os.path.expanduser("~")


def _lookup_env_placeholder(key: str) -> str:
    if key in ("USERPROFILE", "HOME", "LOCALAPPDATA"):
        return _lookup_home_or_la(key)
    if key in ("WINDIR", "SYSTEMROOT"):
        return os.environ.get(key) or os.environ.get("SystemRoot") or r"C:\Windows"
    if key.startswith("PROGRAMFILES"):
        fallback = r"C:\Program Files (x86)" if "X86" in key else r"C:\Program Files"
        return os.environ.get(key) or fallback
    return os.environ.get(key) or tempfile.gettempdir()


def _expand_sensitive_path(raw_s: str) -> str:
    """Espande ~, %USERPROFILE%, %LOCALAPPDATA%, %WINDIR%, %PROGRAMFILES% e %TEMP%/%TMP%."""
    cleaned = _strip_outer_quotes(raw_s)
    if cleaned == "~" or cleaned.startswith(("~/", "~\\")):
        cleaned = _lookup_home_or_la("HOME") + cleaned[1:]
    return _ENV_EXPAND_RE.sub(
        lambda m: _lookup_env_placeholder((m.group(1) or m.group(2) or "HOME").upper()), cleaned
    )


__all__ = [
    "_BUILTIN_SKILL_FILE_RE",
    "_ENV_EXPAND_RE",
    "_MCP_SCHEMA_FILE_RE",
    "_PLUGIN_SKILL_FILE_RE",
    "_RO_GEMINI_ALLOWED_EXTS",
    "_TEAMWORK_RUN_ID_RE",
    "_TEMP_ENV_RE",
    "_expand_sensitive_path",
    "_extract_raw_teamwork_run_id",
    "_has_env_runtime_match",
    "_has_exempt_before_hub",
    "_is_brain_subpath_allowed",
    "_is_builtin_or_mcp_ro",
    "_is_plugin_skill_ro",
    "_is_ro_skill_or_mcp_cand",
    "_is_teamwork_subpath_allowed",
    "_lookup_env_placeholder",
    "_lookup_home_or_la",
    "_temp_runtime_roots",
    "expand_temp_env_vars",
    "is_allowed_gemini_ro_cand",
    "is_protected_temp_runtime_dir",
    "is_ro_gemini_allowlisted_str",
    "is_safe_teamwork_run_id",
]
