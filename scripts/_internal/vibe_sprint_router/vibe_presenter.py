"""Livello di presentazione umana L0, loader catalogo Vibe Intake (TCB) e helper troncamento pure-stdlib."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.paths import strip_staging_rel_parts

__all__ = [
    "VIBE_PROGRESS_STAGES", "VIBE_STATUS_BADGES", "resolve_ux_mode", "resolve_human_stage",
    "resolve_honest_badge", "render_vibe_l0_markdown", "_safe_truncate_slice",
    "_prepend_unpaired_tail_delims", "_summarize_eval_text", "_render_full_meta_prompt",
    "_render_standard_envelope_texts", "load_vibe_intake_catalog", "is_vibe_flag_enabled",
]

VIBE_PROGRESS_STAGES: Tuple[str, ...] = ("1/4 Comprensione richiesta", "2/4 Progettazione piano", "3/4 Costruzione isolata", "4/4 Verifica indipendente")
VIBE_STATUS_BADGES: Dict[str, str] = {
    "PASS": "✅ Fatto e verificato",
    "PASS_WITH_UNVERIFIED": "🟡 Fatto, ma non tutto è verificato",
    "UNVERIFIED": "🟠 Verifica incompleta",
    "BLOCKED": "🔴 Bloccato",
    "WAITING": "⏸️ In attesa",
    "IN_PROGRESS": "▶️ In corso",
}

_VALID_UX_MODES = frozenset(("vibe", "pro"))
_UX_OVERRIDE_RE = re.compile(r"(?:^|\s)!(pro|vibe)(?=$|\s)", re.IGNORECASE)
_REQ_ID_PREFIX_RE = re.compile(r"^R\d+\s*:\s*", re.IGNORECASE)
_MIRROR_META_SUFFIX_RE = re.compile(r"\s*\((?:Modalita:|mode_[a-z]/).+$", re.IGNORECASE | re.DOTALL)
_HUB_MARKERS: Tuple[str, ...] = (".agents/skills", "nk_tracking/oracle_holdout", "scripts/tensor_rsi.py", "scripts/nk_hook_gate.py")
_EXT_MARKERS: Tuple[str, ...] = ("nk_project.json", "package.json", "src_app", "src", "app", "backend", "frontend", "web", "client", "packages", "apps")
_STAGE_BY_KEY: Dict[str, str] = {
    **{k: VIBE_PROGRESS_STAGES[0] for k in ("1", "L0", "IDLE", "REFINE", "AWAIT_CONFIRM", "BYPASSED")},
    **{k: VIBE_PROGRESS_STAGES[1] for k in ("2", "PLAN", "CONFIRMED", "ARCHITECT")},
    **{k: VIBE_PROGRESS_STAGES[2] for k in ("3", "BUILD", "STAGING", "IMPLEMENT")},
    **{k: VIBE_PROGRESS_STAGES[3] for k in ("4", "VERIFY", "AUDIT", "DONE", "PASS")},
}
_BADGE_DIRECT_MAP: Dict[str, str] = {
    **{k: VIBE_STATUS_BADGES["BLOCKED"] for k in ("FAIL", "FAILED", "ERROR", "DENIED", "BLOCKED")},
    **{k: VIBE_STATUS_BADGES["UNVERIFIED"] for k in ("UNVERIFIED", "TOOL_MISSING")},
    **{k: VIBE_STATUS_BADGES["WAITING"] for k in ("WAITING", "AWAIT_CONFIRM", "REFINE", "IDLE", "PAUSED", "STANDBY")},
    **{k: VIBE_STATUS_BADGES["IN_PROGRESS"] for k in ("IN_PROGRESS", "RUNNING", "BYPASSED", "CONFIRMED")},
}
_MODE_LABELS_IT: Dict[str, str] = {"mode_a": "Progettazione completa", "mode_b": "Sviluppo guidato", "mode_c": "Modifica mirata", "mode_d": "Analisi in sola lettura", "verify": "Controllo prima di pubblicare"}
_CATALOG_REL_PATH, _CATALOG_CACHE = Path("nk_genome") / "configs" / "vibe_intake_catalog.json", {}
_DEFAULT_CATALOG: Dict[str, Any] = {
    "schema_version": "v1", "missions": {},
    "flags": {"presenter_enabled": False, "intake_enabled": False, "compiler_enabled": False, "trace_enabled": False},
    "defaults": {"ux_mode": "pro", "data_isolation": "multi_user_rbac", "saas_b2b_auto_promote": "multi_tenant", "opt_out_single_user": "single_user_local", "saas_b2b_signals": [], "single_user_signals": []},
}


def _resolve_hub_base_for_catalog() -> Path:
    here = Path(__file__).resolve()
    parts = here.parts
    idx, _rel, _lane = strip_staging_rel_parts(parts)
    return Path(*parts[:idx]) if idx > 0 else here.parents[3]


def _resolve_catalog_candidate_paths(repo_root: Optional[Path]) -> List[Path]:
    cands: List[Path] = []
    here = Path(__file__).resolve()
    idx, _rel, lane = strip_staging_rel_parts(here.parts)
    if idx > 0:
        hub_root = Path(*here.parts[:idx])
        if lane:
            cands.append(hub_root / ".staging" / "lanes" / lane / _CATALOG_REL_PATH)
        cands.append(hub_root / ".staging" / _CATALOG_REL_PATH)
    cands.append(_resolve_hub_base_for_catalog() / _CATALOG_REL_PATH)
    if repo_root is not None:
        cands.append(Path(repo_root).resolve() / _CATALOG_REL_PATH)
    return cands


def load_vibe_intake_catalog(repo_root: Optional[Path] = None) -> Dict[str, Any]:
    """Carica il catalogo TCB nk_genome/configs/vibe_intake_catalog.json con cache per mtime_ns."""
    for cand in _resolve_catalog_candidate_paths(repo_root):
        try:
            if not cand.is_file() or cand.is_symlink():
                continue
            st_mtime_ns, ck = cand.stat().st_mtime_ns, str(cand)
            cached = _CATALOG_CACHE.get(ck)
            if cached is not None and cached[0] == st_mtime_ns:
                return dict(cached[1])
            parsed = json.loads(cand.read_text(encoding="utf-8-sig"))
            if isinstance(parsed, dict) and parsed.get("schema_version") == "v1":
                _CATALOG_CACHE[ck] = (st_mtime_ns, parsed)
                return dict(parsed)
        except (OSError, UnicodeDecodeError, ValueError):
            continue
    return dict(_DEFAULT_CATALOG)


def is_vibe_flag_enabled(flag_name: str, repo_root: Optional[Path] = None) -> bool:
    """Restituisce True solo se il feature flag specificato nel catalogo TCB e attivo."""
    flags = load_vibe_intake_catalog(repo_root=repo_root).get("flags")
    return isinstance(flags, dict) and flags.get(flag_name) is True


def _read_project_ux_mode(workspace_root: Path) -> Optional[str]:
    cfg_p = workspace_root / "nk_project.json"
    if not cfg_p.is_file() or cfg_p.is_symlink() or is_reparse_entry(cfg_p):
        return None
    try:
        data = json.loads(cfg_p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    raw = str(data.get("ux_mode") or "").strip().lower() if isinstance(data, dict) else ""
    return raw if raw in _VALID_UX_MODES else None


def _detect_workspace_ux_default(workspace_root: Path, cat_default: str) -> str:
    if any((workspace_root / m).exists() for m in _HUB_MARKERS):
        return "pro"
    return "vibe" if any((workspace_root / m).exists() for m in _EXT_MARKERS) else cat_default


def resolve_ux_mode(prompt: str = "", *, cli_ux_mode: Optional[str] = None, workspace_root: Optional[Path] = None, catalog: Optional[Dict[str, Any]] = None) -> str:
    """Risolve il profilo ux_mode rispettando !pro/!vibe > CLI > nk_project.json > default contesto."""
    if matches := list(_UX_OVERRIDE_RE.finditer(prompt or "")):
        return matches[-1].group(1).lower()
    if (cli_norm := str(cli_ux_mode or "").strip().lower()) in _VALID_UX_MODES:
        return cli_norm
    eff_cat = catalog if catalog is not None else load_vibe_intake_catalog(repo_root=workspace_root)
    raw_def = str((eff_cat.get("defaults") or {}).get("ux_mode") or "pro").strip().lower()
    cat_def = raw_def if raw_def in _VALID_UX_MODES else "pro"
    if workspace_root is None:
        return cat_def
    ws = Path(workspace_root)
    return _read_project_ux_mode(ws) or _detect_workspace_ux_default(ws, cat_def)


def resolve_human_stage(stage_or_state: str) -> str:
    """Mappa stati o fasi interne su una delle 4 fasi umane in italiano."""
    return _STAGE_BY_KEY.get(str(stage_or_state or "").strip().upper(), VIBE_PROGRESS_STAGES[0])


def resolve_honest_badge(status: str, *, unverified_probes: Sequence[str] = ()) -> str:
    """Restituisce uno dei 6 badge onesti in italiano senza mascherare probe non verificati."""
    st = str(status or "").strip().upper()
    if st in _BADGE_DIRECT_MAP:
        return _BADGE_DIRECT_MAP[st]
    has_unv = any(str(p).strip() for p in unverified_probes)
    if st == "PASS_WITH_UNVERIFIED" or (st in ("PASS", "OK", "VERIFIED") and has_unv):
        return VIBE_STATUS_BADGES["PASS_WITH_UNVERIFIED"]
    if st in ("PASS", "OK", "VERIFIED"):
        return VIBE_STATUS_BADGES["PASS"]
    return VIBE_STATUS_BADGES["PASS_WITH_UNVERIFIED"] if has_unv else VIBE_STATUS_BADGES["WAITING"]


def _collapse_vibe_inline(text: str) -> str:
    """Normalizza newline e tabs inline evitando leak multi-riga nei bullet Markdown L0."""
    return re.sub(r"[\r\n\t]+", " ", str(text or "")).strip()


def _extract_clean_vibe_goal(envelope: Mapping[str, Any]) -> str:
    stripped = _MIRROR_META_SUFFIX_RE.sub("", _collapse_vibe_inline(str(envelope.get("conceptual_mirror") or "")))
    stripped = stripped[len("Obiettivo: ") :] if stripped.startswith("Obiettivo: ") else stripped
    if stripped.strip(" ."):
        return _safe_truncate_slice(stripped.strip(" ."), 140)
    reqs = [_collapse_vibe_inline(str(r)) for r in (envelope.get("requirements_r_ids") or ()) if str(r).strip()]
    return _safe_truncate_slice(_REQ_ID_PREFIX_RE.sub("", reqs[0]).strip() if reqs else "Eseguire la richiesta indicata", 140)


def _format_vibe_steps_line(reqs: Sequence[Any]) -> str:
    cleaned = [_REQ_ID_PREFIX_RE.sub("", _collapse_vibe_inline(str(r))).strip() for r in reqs if str(r).strip()]
    return _safe_truncate_slice("; ".join(cleaned[:2]) if cleaned else "Analisi del contesto e verifica finale", 130)


def _resolve_vibe_mission_label(envelope: Mapping[str, Any], catalog: Mapping[str, Any], rec_mode: str) -> str:
    missions = catalog.get("missions")
    m_entry = missions.get(str(envelope.get("mission_kind") or "")) if isinstance(missions, Mapping) else None
    label = str(m_entry.get("label_it") or "") if isinstance(m_entry, Mapping) else ""
    return label or _MODE_LABELS_IT.get(rec_mode, "Modifica mirata")


def _format_vibe_next_step(fsm_state: str, rec_mode: str) -> str:
    if fsm_state == "REFINE":
        return "Rispondi alle domande di chiarimento prima che io inizi."
    if fsm_state == "AWAIT_CONFIRM":
        return "Conferma se vuoi procedere prima che io inizi."
    return "Procedo in sola lettura senza toccare file." if rec_mode == "mode_d" else "Procedo nell'area isolata di lavoro."


def _format_vibe_questions_line(envelope: Mapping[str, Any]) -> Optional[str]:
    intake = envelope.get("intake")
    qs = intake.get("questions") if isinstance(intake, Mapping) else None
    if not isinstance(qs, Sequence) or not qs:
        return None
    texts = [_collapse_vibe_inline(str(q.get("question") or "")) for q in qs if isinstance(q, Mapping) and str(q.get("question") or "").strip()]
    if not texts:
        return None
    return f"- **Domande ({len(qs)}):** {_safe_truncate_slice('; '.join(texts[:2]), 130)}"


def _format_vibe_intake_summary_line(envelope: Mapping[str, Any]) -> Optional[str]:
    intake = envelope.get("intake")
    if not isinstance(intake, Mapping):
        return None
    ans = intake.get("answers") if isinstance(intake.get("answers"), Mapping) else {}
    iso = str(intake.get("data_isolation") or "").strip()
    stk = str(ans.get("target_stack") or "").strip()
    parts = ([f"isolamento {iso}"] if iso else []) + ([f"stack {_collapse_vibe_inline(stk)}"] if stk else [])
    if not parts:
        return None
    return f"- **Scelte attive:** {_safe_truncate_slice('; '.join(parts), 130)}"


def _resolve_vibe_render_status(envelope: Mapping[str, Any], fsm_state: str) -> str:
    return str(envelope.get("status") or "").strip() or ("IN_PROGRESS" if fsm_state in ("BYPASSED", "CONFIRMED") else "WAITING")


def render_vibe_l0_markdown(envelope: Mapping[str, Any], *, catalog: Optional[Dict[str, Any]] = None, workspace_root: Optional[Path] = None) -> str:
    """Renderizza lo specchio umano Vibe compatto (max 8 righe) privo di gergo tecnico interno."""
    eff_cat = catalog if catalog is not None else load_vibe_intake_catalog(repo_root=workspace_root)
    fsm_state, rec_mode = str(envelope.get("fsm_state") or "AWAIT_CONFIRM"), str(envelope.get("recommended_mode") or "mode_c")
    mission_label = _resolve_vibe_mission_label(envelope, eff_cat, rec_mode)
    stage = resolve_human_stage("VERIFY" if (fsm_state == "BYPASSED" and rec_mode == "mode_d") else fsm_state)
    badge = resolve_honest_badge(_resolve_vibe_render_status(envelope, fsm_state))
    lines = [
        "### 🧭 Specchio della tua richiesta", f"- **Stato:** {badge} | **Fase:** {stage}",
        f"- **Attività:** {mission_label}", f"- **Cosa ho capito:** {_extract_clean_vibe_goal(envelope)}",
        f"- **Passi principali:** {_format_vibe_steps_line(list(envelope.get('requirements_r_ids') or ()))}",
    ]
    lines.extend(filter(None, (_format_vibe_questions_line(envelope), _format_vibe_intake_summary_line(envelope))))
    lines.append(f"- **Prossimo passo:** {_format_vibe_next_step(fsm_state, rec_mode)}")
    return "\n".join(lines)


def _safe_truncate_slice(text: str, max_len: int) -> str:
    """Tronca text entro max_len sui confini di parola chiudendo o pulendo quote/backtick aperti."""
    s = re.sub(r"[\r\n]+", " ", str(text or ""))
    if len(s) <= max_len:
        return s
    cut = s[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:") or s[:max_len]
    for delim in ("`", '"'):
        if cut.count(delim) % 2 == 1:
            last_i = cut.rfind(delim)
            cut = cut[:last_i].rstrip(" ,;:") if last_i > max_len // 3 else (cut + delim)
    return cut


def _prepend_unpaired_tail_delims(tail_part: str) -> str:
    """Bilancia eventuali backtick o virgolette aperte nella coda del sommario."""
    for delim in ("`", '"'):
        if tail_part.count(delim) % 2 == 1:
            tail_part = delim + tail_part
    return tail_part


def _summarize_eval_text(eval_text: str) -> str:
    """Genera il sommario mirror testuale troncato sui confini di parola senza spezzare quote/backtick."""
    if len(eval_text) <= 240:
        return eval_text
    head_part, tail_slice = _safe_truncate_slice(eval_text, 140), eval_text[-90:]
    tail_part = (tail_slice.split(" ", 1)[1] if " " in tail_slice and not tail_slice.startswith(" ") else tail_slice).lstrip(" ,;:") or tail_slice
    return f"{head_part} ... {_prepend_unpaired_tail_delims(tail_part)}"


def _render_full_meta_prompt(
    rec_mode: str, primary_ag: str, native_sub: str, bypassed: bool, bypass_reason: Optional[str],
    eval_text: str, requirements_r_ids: List[str], protocols_str: str,
) -> Tuple[List[str], str, str]:
    """Compone out_of_scope, conceptual_mirror e optimized_meta_prompt in profilo esteso."""
    if rec_mode == "mode_d":
        out_of_scope = ["Qualsiasi modifica ai file del repository (esecuzione 100% Read-Only)", "Esecuzione di commit transazionali 2PC"]
        nk_guidance = "Regolamento NK: opera in sola lettura (Mode D) e verifica le fonti."
    else:
        out_of_scope = ["Modifica diretta dei file di produzione fuori da .staging/", "Uso di MagicMock o stub sintetici vietati da RULE-01.2"]
        nk_guidance = "Regolamento NK: dopo la conferma L0, prepara Brief in nk_genome/ e implementation_plan.md confermato dall'utente (RequestFeedback: true) prima di delegare la scrittura codice ai Builder in .staging/, applica commit 2PC e convergenza RSI."
    if bypassed:
        out_of_scope.append("Bypass L0_GATE_ONLY: topologia 2-Tier (max 32 tool diretti) e .staging/ + 2PC restano obbligatori")
    scope_tag = " | Single-Gate: READONLY_MODE_D_BYPASS" if bypass_reason == "READONLY_MODE_D_BYPASS" else (" | BypassScope: L0_GATE_ONLY" if bypassed else "")
    header_line = f"[META-PROMPT L0 | Mode: {rec_mode}{scope_tag} | Skill: {primary_ag}]" if bypass_reason == "READONLY_MODE_D_BYPASS" else f"[META-PROMPT L0 | Mode: {rec_mode} | Skill: {primary_ag}{scope_tag}]"
    opt = f"{header_line}\nObiettivo ad alto livello: {eval_text}\nRequisiti: {'; '.join(requirements_r_ids)}\nProtocolli Intrinseci Auto-Attivati: {protocols_str}\n{nk_guidance}"
    mirror = f"Obiettivo: {_summarize_eval_text(eval_text)} (Modalita: {rec_mode}, Skill: {primary_ag}, Sub-Agente: {native_sub}, Protocolli: {protocols_str}). {nk_guidance}"
    return out_of_scope, mirror, opt


def _render_standard_envelope_texts(
    compact: bool, rec_mode: str, primary_ag: str, native_sub: str, bypassed: bool,
    bypass_reason: Optional[str], eval_text: str, requirements_r_ids: List[str], protocols_str: str,
) -> Tuple[List[str], str, str]:
    """Seleziona il rendering compatto o esteso per i testi L0 dell'envelope."""
    if compact:
        return (["Read-Only"] if rec_mode == "mode_d" else ["Solo .staging/"]), f"{_safe_truncate_slice(eval_text, 48)} ({rec_mode}/{primary_ag}).", f"[L0:{rec_mode}:{primary_ag}] {_safe_truncate_slice(eval_text, 64)} | {'; '.join(requirements_r_ids)}"
    return _render_full_meta_prompt(rec_mode, primary_ag, native_sub, bypassed, bypass_reason, eval_text, requirements_r_ids, protocols_str)
