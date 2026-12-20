# -*- coding: utf-8 -*-
"""Routing cleanroom read-only per NK-Verify / TAS v7 e helper Write-Lite Phase 2."""

from __future__ import annotations

import ctypes
import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_verify_engine.handoff_contract import verify_handoff_sha256
from _internal.win32_2pc_engine.external_tier_rules import _is_ext_sensitive_subpath, _is_ext_tier_b
WRITE_LITE_HUB_MAX_FILES = 3
WRITE_LITE_HUB_MAX_LOC = 250
WRITE_LITE_EXTERNAL_MAX_FILES = 8
WRITE_LITE_EXTERNAL_MAX_LOC = 600
_MAX_HANDOFF_BYTES = 262_144
_HANDOFF_MAX_AGE_SEC = 72 * 3600.0
_HANDOFF_MAX_FUTURE_SKEW_SEC = 300.0
_MAX_DISK_LOC_BYTES = 262_144
_MAX_FAST_TRACK_PROMPT_LEN = 4000
_VALID_HANDOFF_VERDICTS = frozenset(("PASS", "PASS_WITH_WARNINGS", "FAIL"))
_VALID_FINDING_SEVS = frozenset(("P0", "P1", "P2"))
_VALID_FINDING_STATUSES = frozenset(("CONFIRMED_EXEC", "VERIFIED_STATIC"))
_TIER_NON_A_PREFIXES: Tuple[str, ...] = ("scripts/", ".agents/", "nk_genome/", "nk_tracking/", "schemas/", ".github/", "tests/", ".staging/", ".git/")
_TIER_NON_A_DIR_SEGS = frozenset(("scripts", ".agents", "nk_genome", "nk_tracking", "schemas", ".github", ".staging", ".git", "oracle_holdout", "commit_train", "tensor_sessions", "benchmark_suite", "evals", "holdout", "auth", "prisma", "migrations", "deploy", "security", "rbac", "middleware"))
_TIER_C_BASENAMES = frozenset({"decisions.md", "quality_baseline.json", "pytest.ini", "hooks.json", "mcp_config.json", "conftest.py", "oracle_lock.json", "governance_lock.json", "oracle_lock_holdout.json", "tensor_rsi_lock.json", "test_grid_manifest.json", "tests_holdout_lock.json", "active.json", "canary_v1.json", "setup.py", ".gitignore"})
_HUB_TIER_A_PREFIXES: Tuple[str, ...] = ("docs/", "nk_docs_and_setup/", "nk_tracking/reports/")
_HUB_TIER_A_EXACT = frozenset({"readme.md", "changelog.md", "patch_notes.md", "nk_genome/patch_notes.md"})
_EXT_TIER_A_PREFIXES: Tuple[str, ...] = ("src/", "src_app/", "app/", "components/", "lib/", "pages/", "public/", "docs/", "frontend/", "backend/", "static/", "assets/", "packages/", "apps/", "web/", "client/", "server/", "shared/", "styles/", "hooks/", "types/", "utils/")
_EXT_TIER_A_EXACT = frozenset({"readme.md", "changelog.md", "patch_notes.md"})
_WIN_SHORT_SEG_RE = re.compile(r"~[0-9]+(?:\.[A-Za-z0-9_~]{0,3})?$")
_AUDIT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_HANDOFF_PATH_RE = re.compile(r"(?:[A-Za-z]:[/\\])?(?:[^\s\"'`<>|*?/\\]+(?:\s+Proget)?[/\\])*nk_tracking[/\\]reports_and_briefs[/\\]audits[/\\]([A-Za-z0-9][A-Za-z0-9._-]{0,95})[/\\]fix_handoff\.json", re.IGNORECASE)
_PROMPT_PATH_CAND_RE = re.compile(
    r"(?<![A-Za-z0-9_.\-/\\])(?:(?:[A-Za-z]:)?[A-Za-z0-9_.\-\\/]*[/\\])?NK\s+Proget[/\\][A-Za-z0-9_.\-\\/]+(?::(?!\d+(?![A-Za-z0-9_.$:]))[A-Za-z0-9_.$:]+)?"
    r"|(?<![A-Za-z0-9_])[A-Za-z]:[/\\]?[A-Za-z0-9_.\-\\/]+(?::(?!\d+(?![A-Za-z0-9_.$:]))[A-Za-z0-9_.$:]+)?"
    r"|(?<![A-Za-z0-9_.\-/\\])(?:[A-Za-z]:)?(?:[/\\]{2}[A-Za-z0-9_.\-\\/]+|[/\\][A-Za-z0-9_.-]+[/\\][A-Za-z0-9_.\-\\/]*|[A-Za-z0-9_.-]+[/\\][A-Za-z0-9_.\-\\/]+)(?::(?!\d+(?![A-Za-z0-9_.$:]))[A-Za-z0-9_.$:]+)?"
    r"|(?:(?<![A-Za-z0-9_.\-/\\])[/\\]|\b)[A-Za-z0-9_.-]+\.(?:py|md|json|ini|toml|yaml|yml|ps1|sh|ts|tsx|js|jsx|mjs|cjs|mts|cts|sql|prisma|bat|cmd|psm1|wsf|txt|lock|lockb|cfg|conf|env|key|pem|crt|p12|pfx|go|rs|java|xml|html|css|vue|svelte|tf)(?::(?!\d+(?![A-Za-z0-9_.$:]))[A-Za-z0-9_.$:]+|\b)"
    r"|(?<![A-Za-z0-9_.\-/\\])[/\\]?(?:\.(?:env|npmrc|yarnrc|eslintrc|babelrc|coveragerc|staging|github|agents|git|gitignore|dockerignore)(?:[_.-][A-Za-z0-9_.-]*)?|(?:makefile|dockerfile|docker-compose)(?:[_.-][A-Za-z0-9_.-]*)?|requirements[_.-][A-Za-z0-9_.-]*|(?:wrangler|rbac|security|middleware|proxy)\.[A-Za-z0-9_.-]*)[/\\]?(?![A-Za-z0-9_\-/\\])"
    r"|(?<![A-Za-z0-9_.\-/\\])(?:[/\\](?:scripts|nk_hub|nk_genome|nk_tracking|schemas|auth|prisma|migrations|deploy|security|rbac|middleware|\.agents|\.github|\.staging|\.git|tests|etc|windows|system32)(?:[. ]{0,8}[/\\][A-Za-z0-9_.\-/\\]*|\.{0,8}(?![A-Za-z0-9_\-/\\]))|(?:scripts|nk_hub|nk_genome|nk_tracking|schemas|auth|prisma|migrations|deploy|security|rbac|middleware|\.agents|\.github|\.staging|\.git|tests)(?:[/\\]|[. ]{0,8}[/\\][A-Za-z0-9_.\-/\\]+|\.{1,8} ?[/\\]))",
    re.IGNORECASE,
)
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]")
_MAX_ROUTE_PROMPT_LEN = 2000
_TRIGGER_RE = re.compile(r"(?:(?:^|\s)/(?:validate|audit|verify)(?=$|[\s.,!?:])|(?<![a-z0-9_-])(?:avvia\s+audit|avvia\s+validazione|valida\s+codice|controllo\s+finale|audit\s+post-scrittura|verifica\s+codice|nk-verify|tas\s+v7)(?![a-z0-9_-]))", re.IGNORECASE)
_SHELL_META_TOKENS: Tuple[str, ...] = (";", "&&", "||", "|", "`", "$(", ">", "<", "&", "\n", "\r")
_DESTRUCTIVE_RE = re.compile(r"(?:[/\\]{2}[?.][/\\]|[/\\]\?\?[/\\]|[/\\](?:global\?\?|globalroot|device|dosdevices)[/\\]|(?<![A-Za-z0-9_.\-/\\])rmdir(?:\.exe)?\b|(?<![A-Za-z0-9_.\-/\\])(?:rm|rd|erase|unlink|cp|touch)(?:\.exe)?(?:\s+|/[A-Za-z?]|[\"'\\])|\b(?:remove-item|new-item|move-item|copy-item|add-content|clear-content)\b|(?<![A-Za-z0-9_.\-/\\])(?:mv|icacls|takeown|curl|wget|iwr|irm|iex|invoke-expression|set-content|out-file)(?:\.exe)?\s+|(?<![A-Za-z0-9_.\-/\\])(?:pwsh|powershell|bash|sh|cmd|python(?:\d?(?:\.\d+)?)?|node|perl|ruby|php)(?:\.exe)?(?:\s+|\b)|(?<![A-Za-z0-9_.\-/\\])del(?:\.exe(?:\s+|/[A-Za-z?]|[\"'\\])|/[A-Za-z?]|[\"'\\])|(?<![A-Za-z0-9_.\-/\\])del\s+(?:[\"'][^\"'\r\n]+|--?[A-Za-z]|[/\\][A-Za-z0-9_.*?\\/-]+|[a-z]:[/\\]|[^\s\"']*[*?][^\s\"']*|\.\.?(?:[/\\]|\s|$)|\.(?=[A-Za-z0-9_-])[A-Za-z0-9_.-]+|[A-Za-z0-9_.-]+[/\\][A-Za-z0-9_.\-/\\]+|[A-Za-z0-9_.-]+\.[A-Za-z0-9_]{1,10}\b)|\bchmod\b|\btruncate\b|\bdrop\s+(?:table|database)\b|\bdelete\s+from\b|\bgit(?:\.exe)?\b(?=[^\r\n]*(?:(?<=\s)(?:-c(?:\b|[A-Za-z])|--exec-path(?:\b|=))|\b(?:push|reset|checkout|clean|restore|rm|commit|rebase|merge|branch|stash|revert|cherry-pick|filter-branch|update-ref|config|mv|switch|pull|fetch|tag|apply|am|submodule|worktree|add|gc|prune|init|clone|reflog|replace|archive|bundle)\b))|\bformat\s+|(?<![a-z0-9_-])--promote-staging\b)", re.IGNORECASE)
_FAST_BYPASS_MULTI_REGIME_RE = re.compile(r"(?:/teamwork\b|\bteamwork\b|/swarm\b|\b(?:swarm|sciame|multi[- ]agente|parallelo)\b)", re.IGNORECASE)
_MODE_D_LABEL = "Mode D (Analytical Discovery & Benchmark - 100% Read-Only + MCP/Web)"
_CLEANROOM_READONLY_TOOLS: Tuple[str, ...] = ("read_file", "send_message")
def normalize_safe_text(raw: Any) -> str:
    return _ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", str(raw or "")))
def is_unsafe_fast_local_prompt(prompt_text: str) -> bool:
    return bool(prompt_text) and _has_unsafe_fast_track_prompt(prompt_text)
def is_validator_cleanroom_route(text_lower: str, has_write_intent: bool, has_negated_write: bool) -> bool:
    """True per richieste di validazione cleanroom RO senza scritture o comandi rischiosi."""
    _ = has_negated_write
    if has_write_intent or not isinstance(text_lower, str):
        return False
    clean = normalize_safe_text(text_lower).strip()
    if not clean or len(clean) > _MAX_ROUTE_PROMPT_LEN:
        return False
    if any(tok in clean for tok in _SHELL_META_TOKENS):
        return False
    return not _DESTRUCTIVE_RE.search(clean) and bool(_TRIGGER_RE.search(clean.lower()))
def build_validator_cleanroom_intent(prompt: str, total_loc: int = 0) -> Dict[str, Any]:
    """Costruisce l'intento Mode D read-only per il cleanroom NK-Verify / TAS v7."""
    loc = max(0, int(total_loc or 0))
    return {
        "recommended_mode": "mode_d", "mode": _MODE_D_LABEL, "mode_label": _MODE_D_LABEL,
        "is_discovery": True, "discovery_mode": True, "read_only": True, "audit_cleanroom": True,
        "fast_bypass_eligible": False, "domain_id": "DOM-04", "domain_name": "AUDIT_DAST_AND_RCA",
        "primary_skill": "NK-Security-Auditor", "primary_agent": "NK-Security-Auditor",
        "matched_skills": ["NK-Security-Auditor", "NK-Oracle-Evaluator"], "native_subagent": "NK-RSI-Auditor",
        "matched_keywords": ["/validate"], "changed_lines": loc, "phase_count": 0, "role_conflicts": [],
        "explicit_mode": None, "tools_allowed": list(_CLEANROOM_READONLY_TOOLS), "prompt": prompt,
        "reason": "NK-Verify cleanroom read-only validation route detected.",
    }
def verify_fix_handoff_payload(payload: Mapping[str, Any]) -> bool:
    """Verifica in tempo costante la firma JSON canonica SHA-256 (payload_sha256)."""
    return isinstance(payload, Mapping) and bool(verify_handoff_sha256(payload))
def _clean_slashes(raw: Any) -> str:
    return normalize_safe_text(raw).strip().strip("\"'`()[]{}").replace("\\", "/")
def _is_unc_or_extended_path(raw: Any) -> bool:
    s = _clean_slashes(raw)
    low = s.lower()
    if "\x00" in s or low.startswith(("//", "/??/", "/global??/", "/globalroot/", "/device/", "/dosdevices/")):
        return True
    if len(s) >= 2 and s[1] == ":" and s[0].isalpha():
        return len(s) == 2 or s[2] != "/" or ":" in s[2:]
    return ":" in s
def _strip_drive_prefix(s: str) -> str:
    return s[2:] if (len(s) >= 2 and s[1] == ":" and s[0].isalpha()) else s
def _is_rooted_or_drive_path(raw: Any) -> bool:
    s = _clean_slashes(raw)
    return s.startswith("/") or (len(s) >= 2 and s[1] == ":" and s[0].isalpha())
def _has_path_traversal(raw: Any) -> bool:
    if _is_unc_or_extended_path(raw):
        return True
    s = _strip_drive_prefix(_clean_slashes(raw))
    return any(seg not in ("", ".") and seg.rstrip(". ") in ("", "..") for seg in s.split("/"))

def _expand_win32_short_path(s: str) -> str:
    if os.name != "nt" or not any(_WIN_SHORT_SEG_RE.search(seg) for seg in s.split("/")):
        return s
    try:
        native = s.replace("/", "\\")
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        buf_len = k32.GetLongPathNameW(native, None, 0)
        if buf_len <= 0:
            return s
        buf = ctypes.create_unicode_buffer(buf_len + 1)
        written = k32.GetLongPathNameW(native, buf, buf_len + 1)
        return buf.value.replace("\\", "/") if 0 < written <= buf_len else s
    except (OSError, AttributeError, ValueError):
        return s

def _norm_posix_segments(raw: Any) -> Optional[Tuple[str, ...]]:
    s = _clean_slashes(raw)
    if not s or _is_unc_or_extended_path(s) or _has_path_traversal(s):
        return None
    s = _expand_win32_short_path(s)
    if _is_unc_or_extended_path(s) or _has_path_traversal(s):
        return None
    out: List[str] = []
    for raw_seg in _strip_drive_prefix(s).lower().split("/"):
        if raw_seg in ("", "."):
            continue
        seg = " ".join(raw_seg.rstrip(". ").split())
        if not seg or seg == ".." or _WIN_SHORT_SEG_RE.search(seg):
            return None
        out.append(seg)
    return tuple(out) if out else None
def _has_segment_seq(segs: Tuple[str, ...], seq: Tuple[str, ...]) -> bool:
    n = len(seq)
    return any(segs[i : i + n] == seq for i in range(len(segs) - n + 1))
def _is_online_segs(segs: Tuple[str, ...]) -> bool:
    return _has_segment_seq(segs, ("nk proget", "online"))
def _is_hub_segs(segs: Tuple[str, ...]) -> bool:
    return "nk_hub" in segs
def _locale_app_tail_segs(segs: Tuple[str, ...]) -> Optional[Tuple[str, ...]]:
    if _is_hub_segs(segs) or _is_online_segs(segs):
        return None
    for i in range(len(segs) - 2):
        if segs[i] == "nk proget" and segs[i + 1] == "locale":
            app = segs[i + 2]
            return segs[i + 2 :] if (app and app not in (".", "..", "nk_hub")) else None
    return None
def strip_locale_app_prefix(path_str: str) -> str:
    """Rimuove il prefisso NK Proget/Locale/<app>/ restituendo il path relativo al progetto."""
    segs = _norm_posix_segments(path_str)
    if segs is None:
        return path_str
    tail = _locale_app_tail_segs(segs)
    return "/".join(tail[1:]) if (tail is not None and len(tail) > 1) else path_str
def _strip_scope_segs(segs: Tuple[str, ...]) -> Optional[Tuple[str, ...]]:
    tail = _locale_app_tail_segs(segs)
    if tail is not None:
        return tail[1:] if len(tail) > 1 else None
    if segs and segs[0] == "nk_hub":
        return segs[1:] if len(segs) > 1 else None
    return segs
def _is_hub_tier_a_rel(p: str) -> bool:
    return p in _HUB_TIER_A_EXACT or (p.endswith(".md") and (p.startswith(_HUB_TIER_A_PREFIXES) or (p.startswith("nk_tracking/") and not any(s in p for s in ("oracle_holdout", "commit_train", "tensor_sessions", "benchmark_suite", "audits")))))

def classify_non_tier_a_path(raw_path: str, *, is_hub: bool = False) -> Optional[str]:
    """Restituisce 'TIER_C' o 'TIER_B' per path sensibili/test (inclusi annidati e tsconfig), altrimenti None."""
    segs = _norm_posix_segments(raw_path)
    if not segs or _is_online_segs(segs) or _is_hub_segs(segs):
        return "TIER_C"
    p, base = "/".join(segs), segs[-1]
    if base in _TIER_C_BASENAMES or (base.startswith("tsconfig") and base.endswith(".json")) or _is_ext_sensitive_subpath(p, base):
        return "TIER_C"
    non_a_strict = _TIER_NON_A_DIR_SEGS - frozenset(("nk_tracking", "nk_genome"))
    if any(s in non_a_strict for s in segs):
        return "TIER_C"
    if _is_ext_tier_b(p, base) or "tests" in segs:
        return "TIER_B"
    if is_hub and _is_hub_tier_a_rel(p):
        return None
    if any(s in _TIER_NON_A_DIR_SEGS for s in segs):
        return "TIER_C"
    if p.startswith(_TIER_NON_A_PREFIXES):
        return "TIER_C"
    if is_hub:
        return None if _is_hub_tier_a_rel(p) else "TIER_C"
    if p in _EXT_TIER_A_EXACT or p.startswith(_EXT_TIER_A_PREFIXES):
        return None
    return "TIER_C"
def _scope_matches_ws(segs: Tuple[str, ...], ws_is_locale: Optional[bool], ws_app: Optional[str]) -> bool:
    if ws_is_locale is True and _is_hub_segs(segs):
        return False
    if ws_is_locale is False and _has_segment_seq(segs, ("nk proget", "locale")):
        return False
    tail = _locale_app_tail_segs(segs)
    return not (ws_app and tail is not None and tail[0] != ws_app)
def _is_tier_a_finding_path(raw: Any, *, ws_is_locale: Optional[bool] = None, ws_app: Optional[str] = None) -> bool:
    if not isinstance(raw, str) or not raw.strip() or _is_unc_or_extended_path(raw) or _has_path_traversal(raw) or _is_rooted_or_drive_path(raw):
        return False
    segs = _norm_posix_segments(raw)
    if segs is None or _is_online_segs(segs) or ".staging" in segs or not _scope_matches_ws(segs, ws_is_locale, ws_app):
        return False
    rel_segs = _strip_scope_segs(segs)
    if rel_segs is None or not rel_segs:
        return False
    rel_p = "/".join(rel_segs)
    return classify_non_tier_a_path(rel_p, is_hub=(ws_is_locale is False)) is None

def _canon_tier_a_key(raw: str) -> str:
    segs = _norm_posix_segments(raw)
    rel_segs = _strip_scope_segs(segs) if segs else None
    return "/".join(rel_segs) if rel_segs else ""


def _external_file_app(raw: Any, ws_app: Optional[str]) -> Optional[str]:
    fs = str(raw or "").strip()
    if not fs or _is_unc_or_extended_path(fs) or _has_path_traversal(fs):
        return None
    f_segs = _norm_posix_segments(fs)
    if f_segs is None or _is_online_segs(f_segs) or _is_hub_segs(f_segs):
        return None
    tail = _locale_app_tail_segs(f_segs)
    if tail is not None:
        return tail[0] if (ws_app is None or tail[0] == ws_app) else None
    return ws_app if (not _is_rooted_or_drive_path(fs) and ws_app is not None) else None

def _is_cross_scope_segs(segs: Tuple[str, ...], ws_app: Optional[str], ws_is_hub: bool) -> bool:
    if _is_online_segs(segs):
        return True
    tail = _locale_app_tail_segs(segs)
    if ws_app is not None:
        return _is_hub_segs(segs) or (tail is not None and tail[0] != ws_app)
    return ws_is_hub and _has_segment_seq(segs, ("nk proget", "locale"))

def _has_rel_target_reparse(s: str, ws_res: Path) -> bool:
    parts = [p for p in s.split("/") if p not in ("", ".")]
    if not parts:
        return False
    if _has_reparse_in_chain(ws_res, ws_res.joinpath(*parts)):
        return True
    low = [" ".join(p.lower().rstrip(". ").split()) for p in parts]
    for i in range(len(low) - 3):
        if low[i] == "nk proget" and low[i + 1] == "locale":
            return _has_reparse_in_chain(ws_res, ws_res.joinpath(*parts[i + 3 :]))
    return False
def _is_rooted_outside_ws(raw: str, ws_res: Optional[Path]) -> bool:
    s = _clean_slashes(raw)
    if not _is_rooted_or_drive_path(s):
        return ws_res is not None and _has_rel_target_reparse(s, ws_res)
    if ws_res is None:
        return True
    try:
        cand = Path(s)
        if not cand.is_absolute():
            return True
        return (not cand.resolve().is_relative_to(ws_res)) or _has_ancestor_reparse(cand)
    except OSError:
        return True
def _has_mixed_scopes(segs_list: List[Tuple[str, ...]]) -> bool:
    apps = {t[0] for s in segs_list if (t := _locale_app_tail_segs(s)) is not None}
    return len(apps) > 1 or (bool(apps) and any(_is_hub_segs(s) for s in segs_list))
def has_unsafe_or_cross_scope_tier_paths(raw_paths: Sequence[str], workspace_root: Any = None) -> bool:
    """True se workspace_root o un path e unsafe (traversal/UNC/ADS/reparse/rooted) o attraversa Online/Hub/Locale."""
    ok, ws_app, ws_is_hub, ws_res = _inspect_ws_root(workspace_root)
    if not ok:
        return True
    segs_list: List[Tuple[str, ...]] = []
    for r in raw_paths:
        if _is_unc_or_extended_path(r) or _has_path_traversal(r) or _is_rooted_outside_ws(r, ws_res):
            return True
        segs = _norm_posix_segments(r)
        if segs is None or _is_cross_scope_segs(segs, ws_app, ws_is_hub):
            return True
        segs_list.append(segs)
    return _has_mixed_scopes(segs_list)
def _has_ancestor_reparse(ws_p: Path) -> bool:
    abs_p = Path(os.path.abspath(str(ws_p)))
    return any(c.is_symlink() or is_reparse_entry(c) for c in (abs_p, *abs_p.parents))
def _segs_to_ws_scope(segs: Optional[Tuple[str, ...]]) -> Tuple[bool, Optional[str], bool]:
    if segs is None or _is_online_segs(segs):
        return (False, None, False)
    if _is_hub_segs(segs):
        return (True, None, True)
    tail = _locale_app_tail_segs(segs)
    return (True, tail[0] if tail is not None else None, False)
def _inspect_ws_root(workspace_root: Any) -> Tuple[bool, Optional[str], bool, Optional[Path]]:
    ws_str = str(workspace_root or "").strip()
    if not ws_str:
        return (True, None, False, None)
    if _is_unc_or_extended_path(ws_str) or _has_path_traversal(ws_str):
        return (False, None, False, None)
    ok_raw, app_raw, hub_raw = _segs_to_ws_scope(_norm_posix_segments(ws_str))
    if not ok_raw:
        return (False, None, False, None)
    ws_p = Path(ws_str)
    try:
        if _has_ancestor_reparse(ws_p):
            return (False, None, False, None)
        if ws_p.is_absolute() or ws_p.exists():
            res_p = ws_p.resolve()
            ok_res, app_res, hub_res = _segs_to_ws_scope(_norm_posix_segments(str(res_p)))
            return (ok_res, app_res, hub_res, res_p if ok_res else None)
    except OSError:
        return (False, None, False, None)
    return (True, app_raw, hub_raw, None)
def _check_ws_root_locale(workspace_root: Any) -> Tuple[bool, Optional[str]]:
    """Restituisce (ws_ok, ws_app) escludendo NK_Hub, Online, UNC/traversal e symlink/reparse antenati."""
    ok, app, is_hub, _ = _inspect_ws_root(workspace_root)
    return (False, None) if (not ok or is_hub) else (True, app)
def is_external_local_app_scope(workspace_root: Any = None, files: Optional[Sequence[str]] = None) -> bool:
    """True solo quando workspace_root/files ricadono esclusivamente in un'unica app NK Proget/Locale/<app>/."""
    ws_ok, ws_app, ws_is_hub, ws_res = _inspect_ws_root(workspace_root)
    if not ws_ok or ws_is_hub or ws_res is None:
        return False
    file_list = [f for f in (files or ()) if f is not None and str(f).strip()]
    if not file_list:
        return ws_app is not None
    apps = [_external_file_app(f, ws_app) for f in file_list]
    return all(apps) and len(set(apps)) == 1 and not any(_is_rooted_outside_ws(str(f), ws_res) for f in file_list)

def resolve_fast_local_limits(workspace_root: Any = None, files: Optional[Sequence[str]] = None) -> Tuple[int, int]:
    """Restituisce (max_files, max_loc) per la lane FAST_LOCAL in base al perimetro."""
    if is_external_local_app_scope(workspace_root, files):
        return (WRITE_LITE_EXTERNAL_MAX_FILES, WRITE_LITE_EXTERNAL_MAX_LOC)
    return (WRITE_LITE_HUB_MAX_FILES, WRITE_LITE_HUB_MAX_LOC)

def _has_unsafe_fast_track_prompt(prompt_text: str) -> bool:
    if not isinstance(prompt_text, str):
        return True
    clean = normalize_safe_text(prompt_text).strip()
    if not clean or len(clean) > _MAX_FAST_TRACK_PROMPT_LEN:
        return True
    if any(tok in clean for tok in _SHELL_META_TOKENS):
        return True
    return bool(_DESTRUCTIVE_RE.search(clean) or _FAST_BYPASS_MULTI_REGIME_RE.search(clean))

def _has_reparse_in_chain(root: Path, target: Path) -> bool:
    if root.is_symlink() or is_reparse_entry(root):
        return True
    cur = root
    for part in target.relative_to(root).parts:
        cur = cur / part
        if cur.is_symlink() or is_reparse_entry(cur):
            return True
    return False

def _match_points_to_target(raw_match: str, target: Path) -> bool:
    low = raw_match.replace("\\", "/").lower()
    idx = low.find("nk_tracking/")
    if idx < 0:
        return False
    prefix = raw_match[:idx].strip()
    if not prefix:
        return True
    try:
        return Path(raw_match).resolve() == target.resolve()
    except OSError:
        return False

def _read_bounded_handoff_json(target: Path) -> Optional[Dict[str, Any]]:
    try:
        with target.open("rb") as fh:
            raw = fh.read(_MAX_HANDOFF_BYTES + 1)
        if len(raw) > _MAX_HANDOFF_BYTES:
            return None
        payload = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None

def _is_handoff_fresh(payload: Mapping[str, Any]) -> bool:
    raw_ts = payload.get("generated_at")
    if not isinstance(raw_ts, str) or not raw_ts.strip():
        return False
    norm_ts = raw_ts.strip()
    if norm_ts.endswith("Z"):
        norm_ts = norm_ts[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(norm_ts)
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds()
    return -_HANDOFF_MAX_FUTURE_SKEW_SEC <= age <= _HANDOFF_MAX_AGE_SEC

def _is_valid_handoff_envelope(payload: Mapping[str, Any], audit_id: str) -> bool:
    if payload.get("schema_version") != "nk_verify_handoff.v1":
        return False
    if str(payload.get("audit_id") or "").strip() != audit_id:
        return False
    if str(payload.get("verdict") or "").strip().upper() not in _VALID_HANDOFF_VERDICTS:
        return False
    return _is_handoff_fresh(payload) and verify_fix_handoff_payload(payload)

def _resolve_clean_root(workspace_root: Any) -> Optional[Path]:
    ws_str = str(workspace_root or "").strip()
    if not ws_str or _is_unc_or_extended_path(ws_str) or _has_path_traversal(ws_str):
        return None
    raw_ws = Path(ws_str)
    if _has_ancestor_reparse(raw_ws):
        return None
    root = raw_ws.resolve()
    res_segs = _norm_posix_segments(str(root))
    return root if (root.is_dir() and res_segs is not None and not _is_online_segs(res_segs)) else None

def _resolve_verified_target(workspace_root: Any, audit_id: str, raw_match: str) -> Optional[Path]:
    if not _AUDIT_ID_RE.fullmatch(audit_id):
        return None
    try:
        root = _resolve_clean_root(workspace_root)
        if root is None:
            return None
        target = root / "nk_tracking" / "reports_and_briefs" / "audits" / audit_id / "fix_handoff.json"
        if _has_reparse_in_chain(root, target) or not _match_points_to_target(raw_match, target):
            return None
        return target if (target.is_file() and target.resolve().is_relative_to(root)) else None
    except OSError:
        return None

def _load_verified_handoff_file(workspace_root: Any, audit_id: str, raw_match: str) -> Optional[Dict[str, Any]]:
    target = _resolve_verified_target(workspace_root, audit_id, raw_match)
    if target is None:
        return None
    payload = _read_bounded_handoff_json(target)
    return payload if (payload is not None and _is_valid_handoff_envelope(payload, audit_id)) else None


def _validate_finding_item(item: Any, *, ws_is_locale: Optional[bool] = None, ws_app: Optional[str] = None) -> Optional[Tuple[str, str]]:
    if not isinstance(item, Mapping):
        return None
    sev, status, fpath = str(item.get("severity") or "").strip().upper(), str(item.get("status") or "").strip().upper(), item.get("file")
    if sev not in _VALID_FINDING_SEVS or status not in _VALID_FINDING_STATUSES:
        return None
    return (str(fpath).strip(), _canon_tier_a_key(str(fpath))) if _is_tier_a_finding_path(fpath, ws_is_locale=ws_is_locale, ws_app=ws_app) else None

def _explicit_files_subset_ok(files: Optional[Sequence[str]], finding_keys: Tuple[str, ...], *, ws_is_locale: Optional[bool] = None, ws_app: Optional[str] = None) -> bool:
    for raw_f in (files or ()):
        fs = str(raw_f).strip() if raw_f is not None else ""
        if fs and (not _is_tier_a_finding_path(fs, ws_is_locale=ws_is_locale, ws_app=ws_app) or _canon_tier_a_key(fs) not in finding_keys):
            return False
    return True

def _extract_tier_a_handoff_files(
    payload: Mapping[str, Any], files: Optional[Sequence[str]], *, ws_is_locale: Optional[bool] = None, ws_app: Optional[str] = None,
) -> Optional[Tuple[Tuple[str, ...], Tuple[str, ...]]]:
    findings = payload.get("verified_findings")
    if not isinstance(findings, list) or not findings:
        return None
    raw_list, keys = [], []
    for item in findings:
        pair = _validate_finding_item(item, ws_is_locale=ws_is_locale, ws_app=ws_app)
        if pair is None:
            return None
        raw_list.append(pair[0])
        keys.append(pair[1])
    finding_keys = tuple(dict.fromkeys(keys))
    if not finding_keys or not _explicit_files_subset_ok(files, finding_keys, ws_is_locale=ws_is_locale, ws_app=ws_app):
        return None
    return (tuple(dict.fromkeys(raw_list)), finding_keys)

def _prompt_extra_paths_valid(prompt_text: str, match: re.Match[str], finding_keys: Tuple[str, ...], *, ws_is_locale: Optional[bool] = None, ws_app: Optional[str] = None, ws_res: Optional[Path] = None) -> bool:
    rest = f"{prompt_text[:match.start()]} {prompt_text[match.end():]}"
    for raw_cand in _PROMPT_PATH_CAND_RE.findall(rest):
        cand = raw_cand.rstrip(".,;:!?\"'`()[]{}").lstrip(",;:!?\"'`()[]{}")
        if cand and (not _is_tier_a_finding_path(cand, ws_is_locale=ws_is_locale, ws_app=ws_app) or _canon_tier_a_key(cand) not in finding_keys or (ws_res is not None and _is_rooted_outside_ws(cand, ws_res))):
            return False
    return True

def _valid_fast_track_loc(changed_lines: Optional[int]) -> bool:
    return changed_lines is None or (not isinstance(changed_lines, bool) and isinstance(changed_lines, int) and changed_lines >= 0)

def _estimate_disk_loc(workspace_root: Any, raw_files: Tuple[str, ...]) -> int:
    root = _resolve_clean_root(workspace_root)
    if root is None:
        return _MAX_DISK_LOC_BYTES
    total = 0
    for rf in raw_files:
        segs = _norm_posix_segments(rf)
        rel = _strip_scope_segs(segs) if segs else None
        if not rel:
            return _MAX_DISK_LOC_BYTES
        cand = root.joinpath(*rel)
        try:
            if _has_reparse_in_chain(root, cand):
                return _MAX_DISK_LOC_BYTES
            if not cand.is_file():
                continue
            with cand.open("rb") as fh:
                chunk = fh.read(_MAX_DISK_LOC_BYTES + 1)
            if len(chunk) > _MAX_DISK_LOC_BYTES:
                return _MAX_DISK_LOC_BYTES
            total += len(chunk.splitlines())
        except OSError:
            return _MAX_DISK_LOC_BYTES
    return total

def _fast_track_within_limits(workspace_root: Any, raw_files: Tuple[str, ...], finding_keys: Tuple[str, ...], changed_lines: Optional[int]) -> bool:
    max_files, max_loc = resolve_fast_local_limits(workspace_root, raw_files)
    if len(finding_keys) > max_files:
        return False
    eff_loc = _estimate_disk_loc(workspace_root, raw_files) if changed_lines is None else changed_lines
    return eff_loc <= max_loc
def _targets_safe_within_limits(workspace_root: Any, extracted: Tuple[Tuple[str, ...], Tuple[str, ...]], files: Optional[Sequence[str]], changed_lines: Optional[int]) -> bool:
    all_targets = (*extracted[0], *(str(f) for f in (files or ()) if f))
    return not has_unsafe_or_cross_scope_tier_paths(all_targets, workspace_root=workspace_root) and _fast_track_within_limits(workspace_root, extracted[0], extracted[1], changed_lines)
def is_verified_fix_handoff_fast_track_eligible(
    prompt_text: str, *, workspace_root: Any = None, files: Optional[Sequence[str]] = None,
    changed_lines: Optional[int] = None, rec_mode: str = "mode_c",
    role_conflicts: Sequence[str] = (), has_destructive: bool = False,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """True solo per fix_handoff.json verificato SHA-256 con soli target TIER_A nei limiti Write-Lite."""
    if rec_mode != "mode_c" or has_destructive or role_conflicts or not _valid_fast_track_loc(changed_lines) or _has_unsafe_fast_track_prompt(prompt_text):
        return (False, None)
    prompt_text = normalize_safe_text(prompt_text)
    match = _HANDOFF_PATH_RE.search(prompt_text)
    if not match or _has_path_traversal(match.group(0)):
        return (False, None)
    ws_ok, ws_app, _, ws_res = _inspect_ws_root(workspace_root)
    ws_is_locale = ws_ok and ws_app is not None
    payload = _load_verified_handoff_file(workspace_root, match.group(1), match.group(0))
    extracted = _extract_tier_a_handoff_files(payload, files, ws_is_locale=ws_is_locale, ws_app=ws_app) if payload is not None else None
    if not ws_ok or payload is None or extracted is None or not _prompt_extra_paths_valid(prompt_text, match, extracted[1], ws_is_locale=ws_is_locale, ws_app=ws_app, ws_res=ws_res):
        return (False, None)
    return (True, payload) if _targets_safe_within_limits(workspace_root, extracted, files, changed_lines) else (False, None)


__all__ = [
    "WRITE_LITE_EXTERNAL_MAX_FILES", "WRITE_LITE_EXTERNAL_MAX_LOC", "WRITE_LITE_HUB_MAX_FILES", "WRITE_LITE_HUB_MAX_LOC",
    "build_validator_cleanroom_intent", "classify_non_tier_a_path", "is_external_local_app_scope",
    "is_validator_cleanroom_route", "is_verified_fix_handoff_fast_track_eligible", "normalize_safe_text",
    "resolve_fast_local_limits", "strip_locale_app_prefix", "verify_fix_handoff_payload",
]
