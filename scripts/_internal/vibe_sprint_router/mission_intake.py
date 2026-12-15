"""Motore adattivo L0-REFINE, Delta-Subtraction, STT/intake B64 fail-closed e stato umano Vibe Coding (pure stdlib)."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.prompt_routing_rules import is_pure_qa_readonly_prompt
from _internal.vibe_sprint_router.vibe_presenter import is_vibe_flag_enabled, load_vibe_intake_catalog, resolve_honest_badge, resolve_human_stage

__all__ = [
    "classify_mission_kind", "evaluate_mission_intake", "decode_intake_answers_b64",
    "verify_prev_refine_l0_gate", "dispatch_human_status_cli", "apply_catalog_mission_defaults",
    "sync_mission_intake_to_state",
]

_MAX_B64_BYTES, _MAX_ANSWER_KEYS = 4096, 16
_DELEGATION_PHRASE_RE = re.compile(r"\b(?:fai\s+tu|scegli\s+tu|decidi\s+tu|senza\s+domande|pensa\s+a\s+tutto\s+tu)\b", re.IGNORECASE)
_STACKTRACE_RE = re.compile(r"(?:traceback\s*\(most\s+recent\s+call\s+last\)|file\s+\"[^\"]+\",\s+line\s+\d+|\bat\s+\S+\.(?:ts|tsx|js|jsx):\d+:\d+)", re.IGNORECASE)
_M4_GO_LIVE_RE = re.compile(r"\b(?:pront[ao]\s+per\s+(?:andare\s+online|il\s+deploy)|pre[- ]?go[- ]?live|go[- ]?live|audit\s+pre[- ]?pubblicazione)\b", re.IGNORECASE)
_M5_RESUME_RE = re.compile(r"\b(?:riprendi(?:\s+il\s+lavoro)?|continua\s+da\s+dove|stato\s+precedente|ripresa\s+handoff)\b", re.IGNORECASE)
_M3_BUG_RE = re.compile(r"\b(?:bug|errore|error|crash|exception|traceback|stacktrace|non\s+funziona|fallisce|correggi|fixa?|broken)\b", re.IGNORECASE)
_M1_NEW_APP_RE = re.compile(
    r"\b(?:da\s+zero|nuov[ao]\s+(?:app|applicazione|progetto|saas|piattaforma|web\s*app|sito\s+web|gestionale|portale|microservizio)|"
    r"scaffold|crea\s+(?:un['’]?|una\s+)?(?:nuov[ao]\s+)?(?:app|applicazione|saas|piattaforma|sito\s+web|gestionale|portale|microservizio))\b",
    re.IGNORECASE,
)
_M2_FEATURE_RE = re.compile(r"\b(?:aggiungi|integra|implementa|nuov[ao]\s+(?:funzion\w*|feature|pagina|sezione|endpoint)|supporto\s+per|crea\s+(?:una\s+)?(?:pagina|dashboard|tabella|form|vista|schermata))\b", re.IGNORECASE)
_STACK_COV_RE = re.compile(r"\b(?:next\.?js|react|vite|vue|fastapi|python|node\.?js|typescript|postgres\w*|sqlite|django|flask)\b", re.IGNORECASE)
_AUTH_COV_RE = re.compile(r"\b(?:login|oauth|jwt|rbac|ruoli|permessi|autenticazion\w*|senza\s+(?:login|auth\w*))\b", re.IGNORECASE)
_FLOW_COV_RE = re.compile(r"\b(?:checkout|pagament\w*|stripe|dashboard|report|upload|crud|profilo|fattur\w*)\b", re.IGNORECASE)
_SCOPE_COV_RE = re.compile(r"\b(?:pagina|dashboard|tabella|api|form|schermata|modulo|sezione|endpoint|webhook)\b", re.IGNORECASE)
_ACC_COV_RE = re.compile(r"\b(?:quando|deve|criteri\w*|solo\s+se|validazion\w*|restituisce|mostra\s+\w+)\b", re.IGNORECASE)
_DECISIONS_ISO_RE = re.compile(r"\b(?:multi_tenant|tenant_id|multi_user_rbac|single_user_local)\b", re.IGNORECASE)
_URL_STRIP_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_VALID_ISOLATIONS = ("single_user_local", "multi_user_rbac", "multi_tenant")
_VALID_REC_MODES = frozenset(("mode_a", "mode_b", "mode_c", "mode_d", "verify"))
_VALID_TIERS = frozenset(("TIER_A", "TIER_B", "TIER_C"))
_TIER_RANK: Dict[str, int] = {"TIER_A": 0, "TIER_B": 1, "TIER_C": 2, "TIER_REDLINE": 3}
_PROMPT_SLOT_RES: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("auth_roles", _AUTH_COV_RE), ("target_stack", _STACK_COV_RE), ("critical_flows", _FLOW_COV_RE),
    ("scope_area", _SCOPE_COV_RE), ("acceptance_criteria", _ACC_COV_RE), ("symptom_or_error", _M3_BUG_RE),
    ("repro_context", _STACKTRACE_RE), ("repro_context", _SCOPE_COV_RE),
)
_SLOT_QUESTIONS: Dict[str, Dict[str, Any]] = {
    "target_stack": {"id": "target_stack", "question": "Che stack tecnologico preferisci?", "options": ["Python + Next.js (Fullstack)", "Solo Python API", "Solo Node/TypeScript", "Decidi lo standard migliore"]},
    "data_isolation": {"id": "data_isolation", "question": "Chi usera questa applicazione?", "options": ["Piu utenti con ruoli (default)", "Piu aziende/clienti separati (SaaS B2B)", "Solo io in locale"]},
    "auth_roles": {"id": "auth_roles", "question": "Serve login e gestione ruoli utente?", "options": ["Si, login + ruoli base", "Solo login semplice", "No, accesso libero locale"]},
    "critical_flows": {"id": "critical_flows", "question": "Qual e il flusso principale da verificare?", "options": ["Dashboard + gestione dati", "Pagamenti o checkout", "Upload/analisi file"]},
    "scope_area": {"id": "scope_area", "question": "In quale area va aggiunta la novita?", "options": ["Frontend / UI", "Backend / API", "Entrambi (UI + API)"]},
    "acceptance_criteria": {"id": "acceptance_criteria", "question": "Come verifichiamo che sia pronta?", "options": ["Funziona da pagina browser + test", "Solo endpoint API testato", "Test automatici + report"]},
    "symptom_or_error": {"id": "symptom_or_error", "question": "Che errore o sintomo vedi esattamente?", "options": ["Errore su schermo / HTTP 500", "Comportamento sbagliato senza errori", "Blocco avvio o build"]},
    "repro_context": {"id": "repro_context", "question": "Dove succede il problema?", "options": ["Su una pagina specifica", "Chiamando una API", "Durante i test o avvio"]},
}


def classify_mission_kind(prompt: str, *, rec_mode: str = "mode_c", execution_lane: str = "ORCHESTRATED", is_qa_ro: bool = False) -> str:
    """Classifica la richiesta utente in una delle 6 Missioni Parlanti o UNKNOWN."""
    clean = (prompt or "").strip()
    if _M4_GO_LIVE_RE.search(clean) or rec_mode == "verify":
        return "M4_AUDIT_PRE_GO_LIVE"
    if _M5_RESUME_RE.search(clean):
        return "M5_RESUME"
    if is_qa_ro or execution_lane == "DIRECT_RO" or rec_mode == "mode_d":
        return "M6_EXPLAIN_RO"
    if _M3_BUG_RE.search(clean):
        return "M3_FIX_BUG"
    if _M1_NEW_APP_RE.search(clean) or (rec_mode == "mode_a" and bool(re.search(r"\b(?:crea|nuov[ao])\b", clean, re.IGNORECASE))):
        return "M1_NEW_APP"
    return "M2_ADD_FEATURE" if (_M2_FEATURE_RE.search(clean) or rec_mode in ("mode_b", "mode_c")) else "UNKNOWN"


def _has_prompt_path_anchor(prompt: str) -> bool:
    from _internal.vibe_sprint_router.intent_track_classifier import _PROMPT_PATH_CAND_RE

    no_urls = _URL_STRIP_RE.sub(" ", prompt or "")
    return bool(_PROMPT_PATH_CAND_RE.search(no_urls))


def _mission_requires_interview(mission_kind: str, catalog: Optional[Mapping[str, Any]]) -> bool:
    missions = catalog.get("missions") if isinstance(catalog, Mapping) else None
    m_entry = missions.get(mission_kind) if isinstance(missions, Mapping) else None
    if isinstance(m_entry, Mapping) and "requires_interview" in m_entry:
        return bool(m_entry.get("requires_interview"))
    return mission_kind in ("M1_NEW_APP", "M2_ADD_FEATURE", "M3_FIX_BUG")


def _should_hard_skip_intake(
    prompt: str, mission_kind: str, execution_lane: str, refine_round: int, catalog: Optional[Mapping[str, Any]] = None,
) -> bool:
    if refine_round >= 2 or execution_lane == "DIRECT_RO" or is_pure_qa_readonly_prompt(prompt):
        return True
    if not _mission_requires_interview(mission_kind, catalog):
        return True
    if _has_prompt_path_anchor(prompt) or _DELEGATION_PHRASE_RE.search(prompt or ""):
        return True
    return bool(mission_kind == "M3_FIX_BUG" and _STACKTRACE_RE.search(prompt or ""))


def _iso_from_answers(answers: Optional[Mapping[str, Any]], defs: Mapping[str, Any], def_iso: str) -> Optional[str]:
    if not isinstance(answers, Mapping):
        return None
    ans_iso = str(answers.get("data_isolation") or "").strip().lower()
    if not ans_iso:
        return None
    if any(tok in ans_iso for tok in ("single", "locale", "solo io", "personale")):
        return str(defs.get("opt_out_single_user") or "single_user_local")
    if any(tok in ans_iso for tok in ("tenant", "b2b", "aziend", "team", "clienti separati")):
        return str(defs.get("saas_b2b_auto_promote") or "multi_tenant")
    return def_iso


def _read_latest_decisions_isolation(ws: Path) -> Optional[str]:
    dec_p = ws / "DECISIONS.md"
    if not dec_p.is_file() or is_reparse_entry(dec_p):
        return None
    try:
        tail = dec_p.read_text(encoding="utf-8-sig", errors="replace")[-16384:]
    except OSError:
        return None
    matches = list(_DECISIONS_ISO_RE.finditer(tail))
    if not matches:
        return None
    tok = matches[-1].group(0).lower()
    return "multi_tenant" if tok in ("multi_tenant", "tenant_id") else tok


def _read_ws_data_isolation(ws_root: Optional[Path]) -> Optional[str]:
    if ws_root is None or not Path(ws_root).is_dir():
        return None
    ws = Path(ws_root)
    cfg_p = ws / "nk_project.json"
    if cfg_p.is_file() and not is_reparse_entry(cfg_p):
        try:
            cfg = json.loads(cfg_p.read_text(encoding="utf-8-sig"))
            val = str(cfg.get("data_isolation") or "").strip() if isinstance(cfg, dict) else ""
            if val in _VALID_ISOLATIONS:
                return val
        except (OSError, ValueError):
            pass
    return _read_latest_decisions_isolation(ws)


def _iso_from_prompt_signals(low: str, defs: Mapping[str, Any]) -> Optional[str]:
    single_sigs = [str(x).lower() for x in (defs.get("single_user_signals") or ())] + ["senza login", "senza auth"]
    if any(sig in low for sig in single_sigs):
        return str(defs.get("opt_out_single_user") or "single_user_local")
    if any(str(sig).lower() in low for sig in (defs.get("saas_b2b_signals") or ())):
        return str(defs.get("saas_b2b_auto_promote") or "multi_tenant")
    return None


def _detect_data_isolation(
    low: str, catalog: Mapping[str, Any], answers: Optional[Mapping[str, Any]], ws_root: Optional[Path] = None,
) -> Tuple[str, bool]:
    raw_defs = catalog.get("defaults")
    defs: Mapping[str, Any] = raw_defs if isinstance(raw_defs, Mapping) else {}
    def_iso = str(defs.get("data_isolation") or "multi_user_rbac")
    if ans_val := _iso_from_answers(answers, defs, def_iso):
        return ans_val, True
    if sig_val := _iso_from_prompt_signals(low, defs):
        return sig_val, True
    if ws_iso := _read_ws_data_isolation(ws_root):
        return ws_iso, True
    return def_iso, False


def _add_prior_spec_answer_slots(cfg: Dict[str, Any], covered: set[str]) -> None:
    prior_spec = cfg.get("intake_spec")
    prior_ans = prior_spec.get("answers") if isinstance(prior_spec, dict) else None
    if isinstance(prior_ans, dict):
        covered.update(str(k) for k, v in prior_ans.items() if k in _SLOT_QUESTIONS and str(v or "").strip())


def _add_project_cfg_slots(ws: Path, covered: set[str]) -> None:
    cfg_p = ws / "nk_project.json"
    if not cfg_p.is_file() or is_reparse_entry(cfg_p):
        return
    try:
        cfg = json.loads(cfg_p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return
    if not isinstance(cfg, dict):
        return
    if cfg.get("template") or cfg.get("backend_dir") or cfg.get("frontend_dir"):
        covered.add("target_stack")
    if str(cfg.get("data_isolation") or "").strip() in _VALID_ISOLATIONS:
        covered.add("data_isolation")
    _add_prior_spec_answer_slots(cfg, covered)


def _inspect_ws_covered_slots(ws_root: Optional[Path]) -> set[str]:
    covered: set[str] = set()
    if ws_root is None or not Path(ws_root).is_dir():
        return covered
    ws = Path(ws_root)
    _add_project_cfg_slots(ws, covered)
    if _read_latest_decisions_isolation(ws) is not None:
        covered.add("data_isolation")
    from _internal.nk_common.project_layout import resolve_project_layout

    lay = resolve_project_layout(ws)
    if lay.get("template") or lay.get("has_python_backend") or lay.get("has_frontend"):
        covered.add("target_stack")
    return covered


def _collect_covered_slots(prompt: str, iso_val: str, iso_explicit: bool, ws_root: Optional[Path]) -> set[str]:
    covered = _inspect_ws_covered_slots(ws_root)
    low = (prompt or "").lower()
    if iso_explicit:
        covered.add("data_isolation")
    if iso_val == "single_user_local":
        covered.add("auth_roles")
    for slot_name, pat in _PROMPT_SLOT_RES:
        if pat.search(low):
            covered.add(slot_name)
    return covered


def _build_derived_invariants(mission_kind: str, iso_val: str, answers: Mapping[str, Any], ws_root: Optional[Path] = None) -> List[str]:
    invs = [f"mission_kind={mission_kind}", f"data_isolation={iso_val}"]
    if stk := str(answers.get("target_stack") or "").strip():
        invs.append(f"target_stack={stk}")
    if is_vibe_flag_enabled("compiler_enabled", ws_root) and iso_val in ("multi_user_rbac", "multi_tenant"):
        invs.append("R-SEC-IDOR")
    return invs


def _build_intake_signal(mission_kind: str, status: str, iso_val: str, questions: List[Dict[str, Any]], clean_ans: Dict[str, Any], missing: List[str], ws_root: Optional[Path] = None) -> Dict[str, Any]:
    return {"schema_version": "v1", "mission_kind": mission_kind, "status": status, "data_isolation": iso_val, "questions": questions, "answers": clean_ans, "missing_slots": missing, "derived_invariants": _build_derived_invariants(mission_kind, iso_val, clean_ans, ws_root), "extra_scopes": []}


def _build_turn1_intake_signal(prompt: str, mission_kind: str, catalog: Mapping[str, Any], iso_val: str, iso_explicit: bool, ws_root: Optional[Path]) -> Dict[str, Any]:
    raw_missions = catalog.get("missions")
    m_obj = raw_missions.get(mission_kind) if isinstance(raw_missions, Mapping) else {}
    m_slots = [str(s) for s in (m_obj.get("slots") if isinstance(m_obj, Mapping) else ())]
    covered = _collect_covered_slots(prompt, iso_val, iso_explicit, ws_root)
    missing = [s for s in m_slots if s not in covered][: (4 if mission_kind == "M1_NEW_APP" else 3)]
    questions = [dict(_SLOT_QUESTIONS[s]) for s in missing if s in _SLOT_QUESTIONS]
    return _build_intake_signal(mission_kind, "NEEDS_REFINE" if questions else "READY", iso_val, questions, {}, missing, ws_root)


def _max_tier(current_tier: Optional[str], cat_tier: Optional[str]) -> Optional[str]:
    cur = str(current_tier or "").strip().upper()
    cat = str(cat_tier or "").strip().upper()
    if cat not in _VALID_TIERS:
        return cur if cur in _TIER_RANK else None
    if cur not in _TIER_RANK:
        return cat
    return cur if _TIER_RANK[cur] >= _TIER_RANK[cat] else cat


def _norm_valid_tier(tier: Optional[str]) -> Optional[str]:
    return tier if tier in _TIER_RANK else None


def apply_catalog_mission_defaults(
    mission_kind: str, *, explicit_mode: Optional[str], rec_mode: str, execution_lane: str,
    catalog: Optional[Mapping[str, Any]] = None, ux_mode: str = "pro", has_intake: bool = True,
    current_tier: Optional[str] = None,
) -> Tuple[str, Optional[str]]:
    """Applica default_mode e target_tier dal catalogo TCB su Vibe con intake attivo senza declassare il tier o mode_d."""
    norm_cur = _norm_valid_tier(current_tier)
    if not has_intake or ux_mode != "vibe" or explicit_mode is not None or execution_lane == "DIRECT_RO" or rec_mode == "mode_d":
        return rec_mode, norm_cur
    missions = catalog.get("missions") if isinstance(catalog, Mapping) else None
    m_entry = missions.get(mission_kind) if isinstance(missions, Mapping) else None
    if not isinstance(m_entry, Mapping):
        return rec_mode, norm_cur
    cat_mode = str(m_entry.get("default_mode") or "").strip()
    cat_tier = str(m_entry.get("target_tier") or "").strip()
    eff_mode = cat_mode if (cat_mode in _VALID_REC_MODES and mission_kind in ("M1_NEW_APP", "M2_ADD_FEATURE", "M3_FIX_BUG", "M4_AUDIT_PRE_GO_LIVE")) else rec_mode
    return eff_mode, _max_tier(norm_cur, cat_tier)


def sync_mission_intake_to_state(
    state: Dict[str, Any], eval_text: str, intent: Dict[str, Any], explicit_mode: Optional[str], eff_mode: str,
    *, res_ux: str, ws_path: Optional[Path], catalog: Optional[Mapping[str, Any]],
    intake_answers: Optional[Dict[str, Any]] = None, refine_round: int = 0,
) -> str:
    """Esegue intake L0, applica i default catalogo Vibe (max_tier) e aggiorna fsm_state/tools sullo state."""
    ex_lane = str(intent.get("execution_lane") or "ORCHESTRATED")
    mission_kind, intake_sig = evaluate_mission_intake(
        eval_text, ux_mode=res_ux, explicit_mode=explicit_mode, rec_mode=state["rec_mode"],
        execution_lane=ex_lane, bypassed=bool(state["bypassed"]), workspace_root=ws_path,
        intake_answers=intake_answers, refine_round=refine_round,
    )
    cat_mode, cat_tier = apply_catalog_mission_defaults(
        mission_kind, explicit_mode=explicit_mode, rec_mode=state["rec_mode"],
        execution_lane=ex_lane, catalog=catalog, ux_mode=res_ux, has_intake=(intake_sig is not None),
        current_tier=state.get("effective_tier"),
    )
    state["rec_mode"] = cat_mode
    if eff_tier := _max_tier(state.get("effective_tier"), cat_tier):
        state["effective_tier"] = eff_tier
    state["ux_mode"], state["mission_kind"], state["intake"] = res_ux, mission_kind, intake_sig
    if isinstance(intake_sig, dict) and intake_sig.get("status") == "NEEDS_REFINE":
        state["fsm_state"], state["bypassed"], state["tools_allowed"] = "REFINE", False, ["read_file", "ask_question"]
        return "CONFIRM"
    return eff_mode


def evaluate_mission_intake(
    prompt: str, *, ux_mode: str, explicit_mode: Optional[str], rec_mode: str,
    execution_lane: str, bypassed: bool, workspace_root: Optional[Path] = None,
    intake_answers: Optional[Dict[str, Any]] = None, refine_round: int = 0,
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Valuta missione e L0-REFINE in modo adattivo (gating esclusivo su ux_mode='vibe' senza explicit_mode)."""
    if not is_vibe_flag_enabled("intake_enabled", workspace_root):
        return "UNKNOWN", None
    mission_kind = classify_mission_kind(prompt, rec_mode=rec_mode, execution_lane=execution_lane, is_qa_ro=is_pure_qa_readonly_prompt(prompt))
    if ux_mode != "vibe" or explicit_mode is not None or bypassed:
        return mission_kind, None
    catalog = load_vibe_intake_catalog(workspace_root)
    has_ans = isinstance(intake_answers, Mapping) and bool(intake_answers)
    if not has_ans and _should_hard_skip_intake(prompt, mission_kind, execution_lane, refine_round, catalog=catalog):
        return mission_kind, None
    iso_val, iso_explicit = _detect_data_isolation((prompt or "").lower(), catalog, intake_answers, ws_root=workspace_root)
    if has_ans:
        clean_ans = {str(k): v for k, v in (intake_answers or {}).items() if str(k) != "extra_scopes"}
        return mission_kind, _build_intake_signal(mission_kind, "READY", iso_val, [], clean_ans, [], workspace_root)
    return mission_kind, _build_turn1_intake_signal(prompt, mission_kind, catalog, iso_val, iso_explicit, workspace_root)


def decode_intake_answers_b64(raw_b64: str) -> Dict[str, Any]:
    """Decodifica fail-closed il JSON base64 delle risposte L0-REFINE (<=4096 B, zero extra_scopes)."""
    if not isinstance(raw_b64, str) or not raw_b64.strip():
        raise ValueError("intake_answers_b64_empty")
    try:
        raw_bytes = base64.b64decode(raw_b64.strip(), validate=True)
    except Exception as exc:
        raise ValueError(f"intake_answers_b64_invalid:{exc}") from exc
    if len(raw_bytes) > _MAX_B64_BYTES:
        raise ValueError("intake_answers_b64_exceeds_4096")
    parsed = json.loads(raw_bytes.decode("utf-8"), object_pairs_hook=no_dup_pairs_hook)
    if not isinstance(parsed, dict) or len(parsed) > _MAX_ANSWER_KEYS:
        raise ValueError("intake_answers_must_be_bounded_dict")
    if "extra_scopes" in parsed or not all(isinstance(k, str) and bool(k.strip()) for k in parsed):
        raise ValueError("extra_scopes_or_key_invalid_in_intake_answers")
    return dict(parsed)


def verify_prev_refine_l0_gate(gate_file: Path, origin_prompt: str, *, conv_id: str, ws_root: Any) -> Dict[str, Any]:
    """Valida fail-closed il precedente l0_gate_<cid>.json REFINE (HMAC, TTL e SHA256 origin_prompt)."""
    import hmac
    from _internal.nk_common.session_grant_store import verify_l0_gate_hmac
    from _internal.nk_common.transcript_guards import normalize_prompt_for_hash

    if is_reparse_entry(gate_file) or not gate_file.is_file():
        raise ValueError("prev_refine_l0_gate_missing")
    prev = json.loads(gate_file.read_text(encoding="utf-8"), object_pairs_hook=no_dup_pairs_hook)
    if not isinstance(prev, dict) or not verify_l0_gate_hmac(prev, conv_id=conv_id, repo_root=ws_root):
        raise ValueError("prev_refine_l0_hmac_invalid")
    if str(prev.get("fsm_state") or "").strip().upper() != "REFINE":
        raise ValueError("prev_l0_gate_not_in_refine_state")
    ts, ttl = prev.get("ts"), prev.get("ttl_seconds", 1800)
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or isinstance(ttl, bool) or not isinstance(ttl, (int, float)):
        raise ValueError("prev_refine_l0_timestamp_invalid")
    age = time.time() - float(ts)
    if age < -30.0 or age > float(ttl):
        raise ValueError("prev_refine_l0_expired")
    origin_sha = hashlib.sha256(normalize_prompt_for_hash(origin_prompt).encode("utf-8")).hexdigest()
    if not hmac.compare_digest(str(prev.get("turn_prompt_sha256") or "").lower(), origin_sha):
        raise ValueError("origin_prompt_hash_mismatch")
    return prev


def dispatch_human_status_cli(router: Any, args: Any) -> int:
    """Short-circuit --human-status senza risolvere prompt: stampa fase e badge onesto."""
    _ = router
    raw_st = str(getattr(args, "mode", None) or "WAITING").strip().upper()
    stage = resolve_human_stage(raw_st if raw_st in ("1", "2", "3", "4", "PLAN", "BUILD", "VERIFY", "AWAIT_CONFIRM", "IN_PROGRESS", "RUNNING", "CONFIRMED", "BYPASSED", "REFINE") else "AWAIT_CONFIRM")
    badge = resolve_honest_badge(raw_st)
    print(json.dumps({"status": raw_st, "stage": stage, "badge": badge}, indent=2, ensure_ascii=False) if getattr(args, "json", False) else f"{badge} | {stage}")
    return 0
