# -*- coding: utf-8 -*-
# [ROLE]: Ecosystem repo root discovery, text scrubbing, and PATCH_NOTES head extraction.
"""Scoperta repo dell'ecosistema, scrub AP-14/T12 ed estrazione testa PATCH_NOTES.md."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.nk_common import resolve_facade_attr
from _internal.nk_common.epistemic_firewall_rules import redact_pii_deterministic
from _internal.nk_common.paths import (
    is_nk_proget_locale_path,
    is_nk_proget_online_path,
    resolve_nk_proget_roots,
)
from _internal.nk_session_handoff.constants import _NK_REPO_MARKERS, _workspace_root

_FACADES = ("nk_session_handoff", "scripts.nk_session_handoff")
_PATCH_SECTION_RE = re.compile(r"^##\s+`?\[")
_AP14_TOK_ALT = "|".join(
    (
        r'"step_index"\s*:',
        r'"status"\s*:\s*"RUNNING"',
        r"\battendo\s+il\s+completamento\b",
        r"Showing lines \d+-\d+ of \d+",
        r'"?(?:tool_calls|toolCalls|tool_results|toolResults|tool_call_id|function_call'
        r"|plannerResponse|planner_response|thinkingProcess|thinking_process"
        r'|reasoning_content)"?\s*:',
        r'"(?:transcript_raw_jsonl_included|failed_reasoning_included)"\s*:\s*true\b',
        r"\.system_generated[/\\]logs[/\\]transcript\.jsonl",
        r"The command exited with code -?\d+",
        r"\b(?:USER_INPUT|PLANNER_RESPONSE|SYSTEM_SDK|TOOL_RESULT|failed_reasoning"
        r"|raw_transcript|transcript_jsonl|transcript_raw_jsonl"
        r"|thought_signature|transient_task)\b",
        r"</?SYSTEM_MESSAGE>|<ADDITIONAL_METADATA>|</?USER_REQUEST>|<CONTEXT_SUMMARY>"
        r"|<subagent_reminder>|<task_boundary>|<strict_boundaries>|<user_information>",
        r"Traceback \(most recent call last\):",
        r"\btask-\d+\b[^\n]{0,80}\b(?:RUNNING|WORKING|PENDING)\b",
    )
)
_AP14_FREE_TEXT_RE = re.compile(_AP14_TOK_ALT, re.IGNORECASE)
_T12_HEAD_SMUGGLE_RE = re.compile(
    r"(?:(?:^|\s)!(?:diretto|raw)\b|<directive>|<env_capsule>"
    r"|^\s*#{1,4}\s*(?:FASE|PHASE|MACRO[- ]?FASE|LIVELLO)\s*[1-9]\d*"
    r"|\b(?:PASSIVE_SESSION_STATE_HANDOFF|SYSTEM_INSTRUCTION|INTRINSIC_GOAL"
    r"|INTRINSIC_PLAN|INTRINSIC_BOOST|invoke_subagent|define_subagent|ask_question)\b)",
    re.IGNORECASE | re.MULTILINE,
)


def _scrub_handoff_free_text(text: str, *, include_t12: bool = False) -> str:
    """Rimuove marker AP-14/T12 da estratti testuali e diff per prevenire auto-blocco."""
    if not text:
        return ""
    cleaned = _AP14_FREE_TEXT_RE.sub("[FILTERED]", text)
    if include_t12:
        cleaned = _T12_HEAD_SMUGGLE_RE.sub("[FILTERED]", cleaned)
    return re.sub(r"\[nk-anchor:", "(nk-anchor:", cleaned, flags=re.IGNORECASE)


def _trim_excerpt_clean(text: str, max_chars: int) -> str:
    """Taglia un estratto Markdown su confine di riga/parola entro max_chars."""
    cap = max(0, int(max_chars))
    if cap == 0 or len(text) <= cap:
        return "" if cap == 0 else text
    budget = max(1, cap - 3) if cap >= 16 else cap
    cut = text[:budget]
    if (last_ws := max(cut.rfind("\n"), cut.rfind(" "))) >= budget // 2:
        cut = cut[:last_ws]
    cut = cut.rstrip(" ,;:-")
    return (cut + "...") if (cap >= 16 and cut) else text[:cap].rstrip()


def _pick_existing_hub(candidates: Sequence[Path], eff_ws_root: Path) -> Path:
    """Seleziona il primo candidato NK_Hub esistente o usa eff_ws_root."""
    for sib in candidates:
        if (sib / "scripts").is_dir() or sib.is_dir():
            return sib.resolve()
    return eff_ws_root


def _resolve_external_project_hub(cand: Path, eff_ws_root: Path) -> Optional[Path]:
    """Risolve NK_Hub per progetti in NK_External_Projects o NK Proget/Locale."""
    if cand.parent.name == "NK_External_Projects":
        return _pick_existing_hub((cand.parent.parent / "NK_Hub",), eff_ws_root)
    if is_nk_proget_locale_path(cand) and cand.parent.name.lower() == "locale":
        base = cand.parent.parent.parent
        return _pick_existing_hub((base / "Antigravity" / "NK_Hub", base / "NK_Hub"), eff_ws_root)
    return None


def resolve_hub_and_project_roots(raw_root: Path) -> Tuple[Path, Path]:
    """Risolve (hub_root, project_root) preservando parent_ws -> NK_Hub e repo esterni."""
    eff_ws_root = Path(resolve_facade_attr(_FACADES, "_workspace_root", _workspace_root)).resolve()
    cand = Path(raw_root).resolve()
    if (ext_hub := _resolve_external_project_hub(cand, eff_ws_root)) is not None:
        return ext_hub, cand
    if not (cand / "scripts").is_dir() and (cand / "NK_Hub" / "scripts").is_dir():
        hub_root = (cand / "NK_Hub").resolve()
        return hub_root, hub_root
    return cand, cand


def _iter_ext_dirs(ext_root: Path) -> List[Path]:
    return (
        sorted(
            (
                p
                for p in ext_root.iterdir()
                if p.is_dir() and not p.name.startswith(".") and not p.is_symlink()
            ),
            key=lambda p: p.name.lower(),
        )
        if ext_root.is_dir()
        else []
    )


def _iter_all_ecosystem_ext_dirs(hub_res: Path) -> List[Path]:
    """Raccoglie le dir esterne in NK_External_Projects e NK Proget/Locale (no Online)."""
    roots: List[Path] = [hub_res.parent / "NK_External_Projects"]
    locale_root, _ = resolve_nk_proget_roots(hub_res)
    if locale_root is not None:
        roots.append(locale_root)
    found: List[Path] = []
    seen: Set[Path] = set()
    for ext_root in roots:
        for ext_p in _iter_ext_dirs(ext_root):
            res_p = ext_p.resolve()
            if res_p in seen or is_nk_proget_online_path(res_p):
                continue
            seen.add(res_p)
            found.append(ext_p)
    return found


def discover_ecosystem_repos_detailed(
    hub_root: Path, primary_root: Optional[Path] = None, ecosystem_scan: bool = True
) -> Tuple[List[Path], List[str]]:
    """Scopre i repo NK dell'ecosistema restituendo anche le cartelle non-NK escluse."""
    hub_res = Path(hub_root).resolve()
    proj_res = Path(primary_root).resolve() if primary_root is not None else hub_res
    if not ecosystem_scan:
        return [proj_res], []
    repos, seen, ignored_non_nk = [hub_res], {hub_res}, []
    for ext_p in _iter_all_ecosystem_ext_dirs(hub_res):
        res_p = ext_p.resolve()
        if res_p not in (proj_res, hub_res) and not any(
            (ext_p / m).exists() for m in _NK_REPO_MARKERS
        ):
            ignored_non_nk.append(ext_p.name)
            continue
        if res_p not in seen:
            repos.append(res_p)
            seen.add(res_p)
    if proj_res not in seen:
        repos.append(proj_res)
    return repos, sorted(ignored_non_nk, key=lambda s: (s.lower(), s))


def discover_ecosystem_repos(
    hub_root: Path, project_root: Path, ecosystem_scan: bool
) -> List[Path]:
    """Scopre i repository target dell'ecosistema ordinati deterministicamente."""
    return discover_ecosystem_repos_detailed(hub_root, project_root, ecosystem_scan)[0]


def _extract_first_patch_section(lines: List[str]) -> Tuple[str, List[str]]:
    title_raw, sec_lines, in_sec = "", [], False
    for ln in lines:
        if _PATCH_SECTION_RE.match(ln.strip()):
            if not in_sec:
                in_sec, title_raw = True, ln.strip().lstrip("#").strip()
                continue
            break
        if in_sec:
            sec_lines.append(ln)
    if not in_sec:
        sec_lines = [ln for ln in lines if ln.strip()]
    return title_raw, sec_lines


def extract_patch_notes_head(repo_root: Path, max_excerpt_chars: int = 280) -> Dict[str, Any]:
    """Estrae la prima sezione ## [ di PATCH_NOTES.md con redazione PII e scrub AP-14."""
    repo_res = Path(repo_root).resolve()
    empty = {
        "patch_notes_head": {
            "present_on_disk": False,
            "rel_path": None,
            "patch_notes_sha256": None,
            "first_section_title": "",
            "first_section_excerpt": "",
        },
        "redactions_count": 0,
    }
    target_p, rel_p = next(
        (
            (repo_res / r, r)
            for r in ("nk_genome/PATCH_NOTES.md", "PATCH_NOTES.md")
            if (repo_res / r).is_file()
        ),
        (None, None),
    )
    if target_p is None:
        return empty
    try:
        raw_bytes = target_p.read_bytes()
        sha, lines = (
            hashlib.sha256(raw_bytes).hexdigest(),
            raw_bytes.decode("utf-8", errors="replace").splitlines(),
        )
    except OSError:
        return empty
    title_raw, sec_lines = _extract_first_patch_section(lines)
    title_clean, red_t = redact_pii_deterministic(title_raw)
    exc_clean, red_e = redact_pii_deterministic(
        "\n".join([ln.rstrip() for ln in sec_lines if ln.strip()][:6]).strip()
    )
    return {
        "patch_notes_head": {
            "present_on_disk": True,
            "rel_path": rel_p,
            "patch_notes_sha256": sha,
            "first_section_title": _scrub_handoff_free_text(title_clean, include_t12=True),
            "first_section_excerpt": _trim_excerpt_clean(
                _scrub_handoff_free_text(exc_clean, include_t12=True), max_excerpt_chars
            ),
        },
        "redactions_count": red_t + red_e,
    }


__all__ = [
    "_extract_first_patch_section",
    "_iter_all_ecosystem_ext_dirs",
    "_iter_ext_dirs",
    "_pick_existing_hub",
    "_resolve_external_project_hub",
    "_scrub_handoff_free_text",
    "_trim_excerpt_clean",
    "discover_ecosystem_repos",
    "discover_ecosystem_repos_detailed",
    "extract_patch_notes_head",
    "resolve_hub_and_project_roots",
]
