# -*- coding: utf-8 -*-
"""Regole di classificazione dei path di scrittura per nk_compliance_checker."""

from __future__ import annotations

import re
from typing import Tuple

from _internal.nk_common.paths import (
    _EXTERNAL_PROJECTS_CMD_RE,
    _NK_PROGET_LOCALE_CMD_RE as _LOCALE_PATH_RE,
    _NK_PROGET_ONLINE_CMD_RE as _ONLINE_PATH_RE,
)
from _internal.nk_compliance_checker.holdout_turn_detector import _split_shell_segments

try:
    import nk_transcript_tools as _tt
except ImportError:
    from scripts import nk_transcript_tools as _tt  # type: ignore[no-redef]

clean_tool_path, clean_tool_str = _tt.clean_tool_path, _tt.clean_tool_str

EXEMPT_WRITE_MARKERS = (
    ".staging/", "/.staging/", "brain/", "/.gemini/antigravity/brain/",
    "scratch/", "nk_genome/", "nk_tracking/", "appdata/local/temp", "/temp/", "%temp%", "nk_sandbox_", "nk_diagnostics",
)
_PROTECTED_TRACKING_MARKERS = (
    "oracle_lock", "oracle_lock_holdout", "tests_holdout_lock", "governance_lock",
    "tensor_rsi_lock", "tensor_sessions", "quality_baseline", "/oracle_holdout/", "/benchmark_suite/", "checkpoint_",
)
_ONLINE_MUTATE_RE = re.compile(
    r"(?:win32_2pc_engine(?:\.py)?|external_project_scaffolder(?:\.py)?|"
    r"\b(?:set-content|out-file|add-content|copy-item|move-item|remove-item|new-item|sc|ac|ni|ri|del|erase|copy|move|ren|rm|cp|mv|robocopy|xcopy|rmdir|mkdir|write_text|write_bytes|fileio|unlink)\b|"
    r"\bos\.(?:remove|unlink|replace|rename|open)\b|\bshutil\.[a-z_]+\b|\bopen\s*\([^)]*(?:['\"][rwa+xb]*[wa+x][^'\"]*['\"]|flags\s*=)|"
    r"src_app/|tests/|checkpoint_|patch_notes\.md|update_|migrate_|\bgit\s+(?:add|commit|push|reset|checkout|clean)\b|>>|(?<![-\w])>(?![>=]))",
    re.IGNORECASE,
)
_READONLY_EXT_CMD_TOKENS = ("pytest", "rsi_convergence_engine.py", "ast_guard_validator.py", "external_project_scaffolder.py --retrofit", "nk_transcript_tools.py")
_EXT_CMD_WRITE_INDICATORS = ("src_app/", "tests/", "checkpoint_", "patch_notes.md", "update_", "migrate_", "set-content", "out-file", "copy-item", "remove-item", "write_text", "write_bytes", "robocopy", "xcopy", ">>")


def _is_unstage_protected_tracking_write(norm: str) -> bool:
    """Rileva scritture non staged su lock, tensor_sessions, holdout, benchmark, baseline o checkpoint."""
    if ".staging/" in norm:
        return False
    norm_s = "/" + norm.lstrip("/")
    if "/reports_and_briefs/" in norm_s:
        return False
    return any(m in norm_s for m in _PROTECTED_TRACKING_MARKERS)


def _is_governance_md_path(norm: str) -> bool:
    """Rileva file Markdown di governance (/.agents/, /rules/, /skills/, /plugins/ o agenti SSOT)."""
    norm_s = "/" + norm.lstrip("/")
    base = norm.rsplit("/", 1)[-1]
    if base in ("agents.md", "skill.md", "agent.md", "claude.md"):
        return True
    if base.startswith("nk-") and base.endswith(("-agent.md", "-auditor.md", "-specifier.md")):
        return True
    return any(
        m in norm_s for m in ("/.agents/", "/rules/", "/skills/", "/plugins/", "/plugins/nk-gate/agents/")
    )


def _is_non_code_doc_or_exempt(norm: str) -> bool:
    """Restituisce True per estensioni documentali non critiche o directory esenti."""
    if norm.endswith(".md"):
        return not _is_governance_md_path(norm)
    return norm.endswith((".txt", ".jsonl")) or any(t in norm for t in ("benchmark_", "reports_and_briefs"))


def _is_production_code_write(target_file: str) -> bool:
    """Determina se una scrittura riguarda codice applicativo o governance critica."""
    cleaned = clean_tool_path(target_file)
    if not cleaned:
        return False
    norm = cleaned.replace("\\", "/").lower()
    if "prod_src" in norm or _is_unstage_protected_tracking_write(norm):
        return True
    if any(marker in norm for marker in EXEMPT_WRITE_MARKERS):
        return False
    return not _is_non_code_doc_or_exempt(norm)


def _classify_non_cmd_ext_write(norm: str) -> Tuple[bool, bool]:
    """Classifica path diretti verso Online read-only o Locale/Legacy fuori da .staging/."""
    if _ONLINE_PATH_RE.search(norm):
        return True, True
    is_loc = "nk_external_projects/" in norm or bool(_LOCALE_PATH_RE.search(norm))
    if is_loc and ".staging/" not in norm and "/.staging" not in norm:
        return True, False
    return False, False


def _seg_is_locale_write(seg: str) -> bool:
    """Verifica se un singolo segmento shell scrive fuori .staging/ verso Locale/Legacy."""
    if not ("nk_external_projects/" in seg or _EXTERNAL_PROJECTS_CMD_RE.search(seg) or _LOCALE_PATH_RE.search(seg)):
        return False
    if ".staging/" in seg or "/.staging" in seg or "win32_2pc_engine.py" in seg:
        return False
    has_write = any(ind in seg for ind in _EXT_CMD_WRITE_INDICATORS) or bool(_ONLINE_MUTATE_RE.search(seg))
    is_readonly = any(tok in seg for tok in _READONLY_EXT_CMD_TOKENS) and not _ONLINE_MUTATE_RE.search(seg)
    return has_write and not is_readonly


def _classify_external_write_kind(target_or_cmd: str, is_command: bool = False) -> Tuple[bool, bool]:
    """Restituisce (is_external_unstage, is_online_write) ispezionando i segmenti shell singolarmente."""
    cleaned = clean_tool_str(target_or_cmd) if is_command else clean_tool_path(target_or_cmd)
    if not cleaned:
        return False, False
    norm = cleaned.replace("\\", "/").lower()
    if not is_command:
        return _classify_non_cmd_ext_write(norm)
    ext_hit, online_hit = False, False
    for seg in _split_shell_segments(norm) or [norm]:
        if _ONLINE_PATH_RE.search(seg) and _ONLINE_MUTATE_RE.search(seg):
            ext_hit, online_hit = True, True
        elif _seg_is_locale_write(seg):
            ext_hit = True
    return ext_hit, online_hit


def _is_external_unstage_write(target_or_cmd: str, is_command: bool = False) -> bool:
    """Rileva scritture non consentite verso NK Proget/Online, Locale o NK_External_Projects."""
    return _classify_external_write_kind(target_or_cmd, is_command=is_command)[0]
