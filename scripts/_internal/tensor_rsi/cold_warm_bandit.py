# -*- coding: utf-8 -*-
"""Tensore Policy(Intent, ModelTier, ACSZone), CladeBandit HMAC, ParetoArchive, NoveltyGate e VoI."""

from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import random
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.io import safe_finite_float
from _internal.nk_common.isolated_test_runner import run_detached_pytest
from _internal.tensor_rsi import compute_hgm_cmp_score, derive_hmac_seed_int
from _internal.tensor_rsi.schemas import (
    ACSZoneLiteral,
    ClassifiedTrackLiteral,
    ColdWarmDecision,
    IntentCategoryLiteral,
    IntentTrackLiteral,
    MacroOperatorLiteral,
    ModelTierLiteral,
    PolicyCell,
    PytestModeLiteral,
    StatisticalRegimeLiteral,
    acs_spike_match,
    beta_quantile_bisect,
    get_bandit_config,
    get_model_tier_maps,
    load_tensor_v3_config,
    pareto_add_node,
    resolve_fg_numbers,
    select_cell_ops,
)
from _internal.vibe_sprint_router.intent_track_classifier import resolve_intent_category

_CONV_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DEFAULT_ACS: Dict[str, int] = {
    "z1_tokens": 250_000, "z2_tokens": 375_000, "z3_tokens": 480_000,
    "z1_steps": 150, "z2_steps": 200, "z3_steps": 250,
    "velocity_floor": 220_000, "velocity_step_floor": 120, "velocity_jump": 35_000,
}
_DEFAULT_CELLS: Dict[Tuple[ACSZoneLiteral, ModelTierLiteral], Dict[str, Any]] = {
    ("Z0", "NEON"): {"br": 3, "del": False, "fan": 3, "it_c": 4, "it_m": 2, "pm": "GRID_SELECTIVE", "cmp": False, "hlt": False},
    ("Z0", "CARBON_GEN"): {"br": 3, "del": False, "fan": 3, "it_c": 4, "it_m": 2, "pm": "GRID_SELECTIVE", "cmp": False, "hlt": False},
    ("Z0", "PRO"): {"br": 2, "del": False, "fan": 2, "it_c": 3, "it_m": 2, "pm": "GRID_SELECTIVE", "cmp": False, "hlt": False},
    ("Z0", "FLASH"): {"br": 1, "del": True, "fan": 1, "it_c": 2, "it_m": 1, "pm": "FAST_MARK_ISOLATED", "cmp": False, "hlt": False},
    ("Z0", "STANDARD"): {"br": 2, "del": False, "fan": 1, "it_c": 2, "it_m": 1, "pm": "FULL_ISOLATED_COV", "cmp": False, "hlt": False},
    ("Z1", "NEON"): {"br": 1, "del": True, "fan": 2, "it_c": 2, "it_m": 1, "pm": "TARGETED_SLICE", "cmp": False, "hlt": False},
    ("Z1", "CARBON_GEN"): {"br": 1, "del": True, "fan": 2, "it_c": 2, "it_m": 1, "pm": "TARGETED_SLICE", "cmp": False, "hlt": False},
    ("Z1", "PRO"): {"br": 1, "del": True, "fan": 2, "it_c": 2, "it_m": 1, "pm": "TARGETED_SLICE", "cmp": False, "hlt": False},
    ("Z1", "FLASH"): {"br": 1, "del": True, "fan": 1, "it_c": 1, "it_m": 1, "pm": "TARGETED_SLICE", "cmp": True, "hlt": False},
    ("Z1", "STANDARD"): {"br": 1, "del": True, "fan": 1, "it_c": 1, "it_m": 1, "pm": "TARGETED_SLICE", "cmp": True, "hlt": False},
}
_Z2_ROW = {"br": 1, "del": True, "fan": 1, "it_c": 1, "it_m": 0, "pm": "TARGETED_SLICE", "cmp": True, "hlt": False}
_Z3_ROW = {"br": 0, "del": False, "fan": 0, "it_c": 0, "it_m": 0, "pm": "SKIP_READONLY", "cmp": True, "hlt": True}

_PRIOR_TABLES: Dict[str, Dict[MacroOperatorLiteral, float]] = {
    "sast_or_test_local": {"SURGICAL_LOCAL_PATCH": 0.85, "ISOLATED_SUBAGENT_SLICE": 0.70, "TEST_ORACLE_HARDENING": 0.55, "TEST_PORTFOLIO_OPTIMIZE": 0.0, "DECOMPOSITION_HELPER_EXTRACT": 0.45},
    "complexity_or_loc": {"DECOMPOSITION_HELPER_EXTRACT": 0.85, "SURGICAL_LOCAL_PATCH": 0.65, "ISOLATED_SUBAGENT_SLICE": 0.60, "TEST_ORACLE_HARDENING": 0.45, "TEST_PORTFOLIO_OPTIMIZE": 0.0},
    "coverage_or_mutation": {"TEST_ORACLE_HARDENING": 0.85, "TEST_PORTFOLIO_OPTIMIZE": 0.0, "SURGICAL_LOCAL_PATCH": 0.65, "DECOMPOSITION_HELPER_EXTRACT": 0.55, "ISOLATED_SUBAGENT_SLICE": 0.50},
    "high_context_or_multifile": {"ISOLATED_SUBAGENT_SLICE": 0.88, "SURGICAL_LOCAL_PATCH": 0.70, "TEST_ORACLE_HARDENING": 0.50, "TEST_PORTFOLIO_OPTIMIZE": 0.0, "DECOMPOSITION_HELPER_EXTRACT": 0.40},
    "doc_track": {"OP_DOC_ALIGN": 0.90},
}


def resolve_model_tier(tier_hint: Optional[str] = None, workspace_root: Optional[Union[str, Path]] = None) -> ModelTierLiteral:
    """Risolve deterministicamente ModelTier da config v3 o env profilo."""
    profile_map, _ = get_model_tier_maps(workspace_root)
    raw = str(tier_hint or os.environ.get("NK_MODEL_TIER", "") or os.environ.get("NK_MODEL_PROFILE", "") or "generation").strip().lower()
    return profile_map.get(raw, "STANDARD")  # type: ignore[return-value]


def _load_json_overlay(workspace_root: Path, rel_path: str, *, allow_staging_overlay: bool = False) -> Dict[str, Any]:
    cands = (workspace_root / ".staging" / rel_path, workspace_root / rel_path) if allow_staging_overlay else (workspace_root / rel_path,)
    for cand in cands:
        if cand.is_file():
            try:
                data = json.loads(cand.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict):
                    return data
            except (OSError, UnicodeDecodeError, ValueError):
                continue
    return {}


def resolve_conversation_id(conversation_id: Optional[str], workspace_root: Optional[Union[str, Path]] = None) -> str:
    """Valida e risolve conversation_id allineato a nk_acs_fastguard."""
    if conversation_id is not None and str(conversation_id).strip():
        cid = str(conversation_id).strip()
        if not _CONV_ID_RE.fullmatch(cid):
            raise ValueError(f"conversation_id non valido: {conversation_id!r}")
        return cid
    for env_k in ("NK_CONVERSATION_ID", "ANTIGRAVITY_CONVERSATION_ID"):
        env_v = os.environ.get(env_k, "").strip()
        if env_v and _CONV_ID_RE.fullmatch(env_v):
            return env_v
    seed = str(Path(workspace_root).resolve()).lower() if workspace_root else "nk_default"
    return f"default_{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:10]}"


def _find_fastguard_state_path(conversation_id: Optional[str], workspace_root: Optional[Union[str, Path]] = None) -> Optional[Path]:
    cid = resolve_conversation_id(conversation_id, workspace_root)
    env_hooks = os.environ.get("NK_HOOKS_TEMP_DIR", "").strip()
    if env_hooks:
        roots = [Path(env_hooks)]
    else:
        base = os.environ.get("TEMP", "").strip() or os.environ.get("TMP", "").strip() or tempfile.gettempdir()
        roots = [Path(base), Path(tempfile.gettempdir())]
    for d_root in roots:
        cand = d_root / "nk_hooks" / f"fastguard_{cid}.json"
        if cand.is_file():
            return cand
    return None


def _read_fastguard_dict(conversation_id: Optional[str], workspace_root: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Carica il dizionario fastguard_<cid>.json se presente e valido."""
    fg_path = _find_fastguard_state_path(conversation_id, workspace_root)
    if fg_path is None:
        return {}
    try:
        loaded = json.loads(fg_path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, UnicodeDecodeError, ValueError):
        return {}


def _is_acs_velocity_spike(cur_tok: int, prev_tok: int, steps: int, acs: Dict[str, Any], fg_data: Dict[str, Any]) -> bool:
    """Verifica lo spike Z3 via last_velocity_delta, delta diretto o epoca Z3."""
    return acs_spike_match(cur_tok, prev_tok, steps, acs, fg_data)


def _resolve_acs_zone(cur_tok: int, prev_tok: int, steps: int, acs: Dict[str, Any], fg_data: Dict[str, Any]) -> ACSZoneLiteral:
    """Classifica la zona Z0..Z3 da token, step, velocity spike ed epoca Z3."""
    if _is_acs_velocity_spike(cur_tok, prev_tok, steps, acs, fg_data):
        return "Z3"
    thresholds: Tuple[Tuple[ACSZoneLiteral, str, str], ...] = (("Z3", "z3_tokens", "z3_steps"), ("Z2", "z2_tokens", "z2_steps"), ("Z1", "z1_tokens", "z1_steps"))
    for zone, tok_k, step_k in thresholds:
        if cur_tok >= int(acs[tok_k]) or steps >= int(acs[step_k]):
            return zone
    return "Z0"


def _load_opt_fg(conversation_id: Optional[str], tokens_override: Optional[int], workspace_root: Union[str, Path]) -> Dict[str, Any]:
    return {} if (tokens_override is not None and conversation_id is None) else _read_fastguard_dict(conversation_id, workspace_root)


def _select_acs_zone(
    zone_override: Optional[ACSZoneLiteral], cur_tok: int, prev_tok: int, steps: int,
    acs: Dict[str, Any], fg_data: Dict[str, Any], tokens_override: Optional[int],
) -> ACSZoneLiteral:
    if zone_override in ("Z0", "Z1", "Z2", "Z3"):
        return zone_override  # type: ignore[return-value]
    return _resolve_acs_zone(cur_tok, prev_tok, steps, acs, fg_data if tokens_override is None else {})


def _merge_acs_profile(cfg_json: Dict[str, Any], active_profile: str) -> Dict[str, Any]:
    """Fonde le soglie ACS top-level con il profilo attivo (supporta profile_aliases)."""
    merged: Dict[str, Any] = {**_DEFAULT_ACS}
    top_acs = cfg_json.get("autonomous_context_shield")
    if isinstance(top_acs, dict):
        merged.update(top_acs)
    profiles_map, aliases = cfg_json.get("profiles"), cfg_json.get("profile_aliases")
    eff_prof = str(aliases.get(active_profile, active_profile)).strip().lower() if isinstance(aliases, dict) else active_profile
    prof_entry = (profiles_map.get(active_profile) or profiles_map.get(eff_prof)) if isinstance(profiles_map, dict) else None
    if isinstance(prof_entry, dict) and isinstance(prof_entry.get("autonomous_context_shield"), dict):
        merged.update(prof_entry["autonomous_context_shield"])
    return merged


def read_acs_state(
    workspace_root: Union[str, Path], conversation_id: Optional[str] = None, *,
    tokens_override: Optional[int] = None, steps_override: Optional[int] = None,
    zone_override: Optional[ACSZoneLiteral] = None, allow_staging_overlay: bool = False,
) -> Tuple[ACSZoneLiteral, int, int]:
    """Legge fastguard_<cid>.json e soglie ACS per profilo restituendo (ACSZone, tokens, steps)."""
    active_profile = (os.environ.get("NK_MODEL_PROFILE", "generation") or "generation").strip().lower() or "generation"
    cfg_json = _load_json_overlay(Path(workspace_root), "nk_genome/configs/saturation_thresholds.json", allow_staging_overlay=allow_staging_overlay)
    acs = _merge_acs_profile(cfg_json, active_profile)
    fg_data = _load_opt_fg(conversation_id, tokens_override, workspace_root)
    cur_tok, prev_tok, steps = resolve_fg_numbers(tokens_override, steps_override, fg_data)
    zone = _select_acs_zone(zone_override, cur_tok, prev_tok, steps, acs, fg_data, tokens_override)
    return zone, cur_tok, steps


def _lookup_matrix_row(cfg_v3: Dict[str, Any], zone: ACSZoneLiteral, tier: ModelTierLiteral, tier_cap: int) -> Dict[str, Any]:
    matrix = cfg_v3.get("policy_matrix")
    if isinstance(matrix, dict) and isinstance(matrix.get(zone), dict):
        entry = matrix[zone].get(tier) or matrix[zone].get("DEFAULT")
        if isinstance(entry, dict):
            return {
                "br": int(entry.get("max_in_context_branches", 1)), "del": bool(entry.get("delegate_subagent_slices", True)),
                "fan": int(entry.get("max_subagent_fanout", 1)), "cap": int(entry.get("subagent_slice_token_cap", tier_cap)),
                "it_c": int(entry.get("max_rsi_iterations_code", 1)), "it_m": int(entry.get("max_rsi_iterations_micro", 0)),
                "pm": str(entry.get("pytest_mode", "TARGETED_SLICE")), "cmp": bool(entry.get("recommend_compact", False)),
                "hlt": bool(entry.get("halt_for_handoff", False)),
            }
    base = dict(_Z3_ROW) if zone == "Z3" else (dict(_Z2_ROW) if zone == "Z2" else dict(_DEFAULT_CELLS[(zone, tier)]))
    base["cap"] = tier_cap
    return base


def build_policy_cell(
    workspace_root: Union[str, Path], classified_track: ClassifiedTrackLiteral, *,
    model_tier: Optional[str] = None, acs_zone: Optional[ACSZoneLiteral] = None,
    conversation_id: Optional[str] = None, is_micro: bool = False,
    tokens_override: Optional[int] = None, steps_override: Optional[int] = None, allow_staging_overlay: bool = False,
) -> PolicyCell:
    """Calcola la PolicyCell deterministica per (Intent, ModelTier, ACSZone)."""
    root = Path(workspace_root)
    cfg_v3 = load_tensor_v3_config(root, allow_staging_overlay=True) if allow_staging_overlay else load_tensor_v3_config(root)
    _, tier_caps = get_model_tier_maps(root)
    eff_tier = resolve_model_tier(model_tier, root)
    eff_zone, _, _ = read_acs_state(root, conversation_id=conversation_id, tokens_override=tokens_override, steps_override=steps_override, zone_override=acs_zone, allow_staging_overlay=allow_staging_overlay)
    ctw = cfg_v3.get("classified_track_weights", {}).get(classified_track, {})
    intent_track: IntentTrackLiteral = str(ctw.get("intent_track", "DOC_TRACK" if classified_track == "DOC_SPEC" else "CODE_TRACK"))  # type: ignore[assignment]
    intent_cat: IntentCategoryLiteral = resolve_intent_category(classified_track, is_micro=is_micro)
    row = _lookup_matrix_row(cfg_v3, eff_zone, eff_tier, int(tier_caps.get(eff_tier, 1200)))
    max_iter = row["it_m"] if intent_cat == "MICRO_VIBE" else row["it_c"]
    max_br, del_slices, fanout = row["br"], bool(row["del"]), row["fan"]
    pytest_mode: PytestModeLiteral = row["pm"]
    if intent_cat == "AUDIT_RO":
        max_iter, del_slices, fanout, pytest_mode, max_br = 0, False, 0, "SKIP_READONLY", (0 if eff_zone == "Z3" else min(1, max_br))
    if eff_zone in ("Z1", "Z2"):
        max_br = min(1, max_br)
    if eff_zone == "Z3":
        max_br, max_iter, fanout, del_slices, pytest_mode = 0, 0, 0, False, "SKIP_READONLY"
    raw_fields: Dict[str, Any] = {
        "intent": intent_cat, "intent_track": intent_track, "classified_track": classified_track,
        "model_tier": eff_tier, "acs_zone": eff_zone, "max_rsi_iterations": max(0, min(4, max_iter)),
        "max_in_context_branches": max(0, min(3, max_br)), "delegate_subagent_slices": del_slices,
        "subagent_slice_token_cap": max(128, min(1200, int(row["cap"]))), "max_subagent_fanout": max(0, min(3, fanout)),
        "pytest_mode": pytest_mode, "recommend_compact": bool(row["cmp"]), "halt_for_handoff": bool(eff_zone == "Z3" or row["hlt"]),
    }
    cell_hash = hashlib.sha256(json.dumps(raw_fields, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return PolicyCell(**raw_fields, policy_cell_hash=cell_hash)


def _is_bandit_eligible_track_op(entry: Any, intent_track: IntentTrackLiteral) -> bool:
    if not isinstance(entry, dict) or intent_track not in (entry.get("tracks") or ()):
        return False
    return entry.get("bandit_eligible") is not False


def _track_ops_from_cfg(intent_track: IntentTrackLiteral, workspace_root: Optional[Union[str, Path]]) -> Tuple[str, ...]:
    ops_cfg = load_tensor_v3_config(workspace_root).get("macro_operators", ())
    return tuple(str(o["name"]) for o in ops_cfg if _is_bandit_eligible_track_op(o, intent_track))


def allowed_operators_for_cell(
    cell: PolicyCell, *, file_count: int = 1, workspace_root: Optional[Union[str, Path]] = None,
) -> Tuple[MacroOperatorLiteral, ...]:
    """Maschera i macro-operatori ammissibili rispetto alla PolicyCell e a macro_operators."""
    return select_cell_ops(cell.acs_zone, cell.intent, cell.intent_track, file_count, _track_ops_from_cfg(cell.intent_track, workspace_root))  # type: ignore[return-value]


def compute_structural_ast_hash(source: str, rel_path: str = "") -> str:
    """Calcola hash strutturale AST (<10ms) ignorando whitespace/commenti sui .py."""
    if rel_path.endswith(".py") or not rel_path:
        try:
            return hashlib.sha256(ast.dump(ast.parse(source), include_attributes=False).encode("utf-8")).hexdigest()
        except SyntaxError:
            pass
    return hashlib.sha256(source.replace("\r\n", "\n").encode("utf-8")).hexdigest()


class NoveltyGate:
    """Filtro AST/hash sub-10ms che scarta patch duplicate prima della suite C1/C2."""
    def __init__(self, initial_hashes: Optional[Sequence[str]] = None) -> None:
        self._seen: Set[str] = set(initial_hashes or ())

    def fingerprint(self, files_map: Dict[str, str]) -> str:
        raw = "|".join(f"{k}:{compute_structural_ast_hash(txt, k)}" for k, txt in sorted(files_map.items()))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def is_novel(self, files_map: Dict[str, str], *, register: bool = True) -> Tuple[bool, str]:
        fp = self.fingerprint(files_map)
        if fp in self._seen:
            return False, fp
        if register:
            self._seen.add(fp)
        return True, fp


def _secondary_vals(sec: Any) -> Tuple[float, ...]:
    if isinstance(sec, dict):
        return tuple(safe_finite_float(v, 0.0) for _, v in sorted(sec.items()))
    return tuple(safe_finite_float(v, 0.0) for v in sec) if isinstance(sec, (list, tuple)) else (0.0,)


def _dominates(va: Tuple[float, ...], vb: Tuple[float, ...]) -> bool:
    return len(va) == len(vb) and all(a >= b - 1e-12 for a, b in zip(va, vb)) and any(a > b + 1e-12 for a, b in zip(va, vb))


class ParetoArchive:
    """Archivio Pareto non-dominato limitato per nicchia (footprint x delta_cc)."""
    def __init__(self, max_size: int = 0, workspace_root: Optional[Union[str, Path]] = None) -> None:
        cfg_max = int(get_bandit_config(workspace_root).get("pareto_archive_max", 12))
        self.max_size = max(1, min(12, int(max_size if max_size > 0 else cfg_max)))
        self.entries: List[Dict[str, Any]] = []

    @staticmethod
    def niche_key(file_count: int, delta_cc: int) -> Tuple[int, int]:
        return (min(4, max(0, file_count) // 2), min(4, max(0, delta_cc) // 3))

    def _evict_crowded(self) -> None:
        counts: Dict[Tuple[int, int], int] = {}
        for e in self.entries:
            counts[e["niche"]] = counts.get(e["niche"], 0) + 1
        self.entries.remove(min(self.entries, key=lambda e: (-counts[e["niche"]], e["score"])))

    def add_feasible(self, entry: Dict[str, Any]) -> bool:
        updated = pareto_add_node(self.entries, entry, self.max_size, self.niche_key, _secondary_vals, _dominates, safe_finite_float)
        if updated is None:
            return False
        self.entries = updated
        if len(self.entries) > self.max_size:
            self._evict_crowded()
        return True


def wilson_lcb_95(successes: float, trials: float, z: float = 1.96) -> float:
    """Restituisce Wilson LCB onesto (0.0 quando trials <= 0 o non finito)."""
    s, n = safe_finite_float(successes, -1.0), safe_finite_float(trials, -1.0)
    if n <= 0.0 or s < 0.0:
        return 0.0
    p_hat, z2 = max(0.0, min(1.0, s / n)), z * z
    rad = z * math.sqrt((p_hat * (1.0 - p_hat) / n) + (z2 / (4.0 * n * n)))
    return round(max(0.0, min(1.0, (p_hat + z2 / (2.0 * n) - rad) / (1.0 + z2 / n))), 6)


def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    d_den = 1.0 - qab * x / qap
    d = 1e30 if abs(d_den) < 1e-30 else 1.0 / d_den
    c, h = 1.0, d
    for m in range(1, 160):
        m2 = 2 * m
        for aa in (m * (b - m) * x / ((qam + m2) * (a + m2)), -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))):
            d_den = 1.0 + aa * d
            d = 1e30 if abs(d_den) < 1e-30 else 1.0 / d_den
            c = 1e-30 if abs(1.0 + aa / c) < 1e-30 else (1.0 + aa / c)
            h *= d * c
            if aa < 0 and abs(d * c - 1.0) < 1e-12:
                return h
    return h


def _betainc(a: float, b: float, x: float) -> float:
    if x <= 0.0 or x >= 1.0:
        return 0.0 if x <= 0.0 else 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x))
    return (bt * _betacf(a, b, x) / a) if x < (a + 1.0) / (a + b + 2.0) else (1.0 - bt * _betacf(b, a, 1.0 - x) / b)


def jeffreys_lcb_90_stochastic(successes: float, trials: float) -> float:
    """Quantile esatto Beta(s+0.5, n-s+0.5) al 10% in stdlib (zero scipy)."""
    return beta_quantile_bisect(_betainc, successes, trials, safe_finite_float, 0.10)


def select_prior_signature(
    *, sast_critical: int = 0, tests_failed: int = 0, cc_or_loc_issue: bool = False,
    k_mut: float = 1.0, c_branch: float = 1.0, acs_zone: ACSZoneLiteral = "Z0", file_count: int = 1, is_doc_track: bool = False,
) -> str:
    """Seleziona deterministicamente la firma di prior Pi_0."""
    if is_doc_track:
        return "doc_track"
    if acs_zone in ("Z1", "Z2") or file_count >= 3:
        return "high_context_or_multifile"
    if sast_critical > 0 or tests_failed > 0:
        return "sast_or_test_local"
    return "complexity_or_loc" if cc_or_loc_issue else ("coverage_or_mutation" if (k_mut < 0.85 or c_branch < 0.82) else "sast_or_test_local")


def _compute_operator_posteriors(
    history: Sequence[Dict[str, Any]], allowed_ops: Sequence[MacroOperatorLiteral],
    prior_sig: str, gamma: float = 0.92, m0: float = 4.0,
) -> Dict[MacroOperatorLiteral, Dict[str, float]]:
    prior_map = _PRIOR_TABLES.get(prior_sig, _PRIOR_TABLES["sast_or_test_local"])
    stats: Dict[MacroOperatorLiteral, Dict[str, float]] = {}
    n_hist = len(history)
    for op in allowed_ops:
        p0 = float(prior_map.get(op, 0.5))
        d_rew = d_acc = d_n = raw_s = raw_n = 0.0
        for idx, rec in enumerate(history):
            if rec.get("operator") != op:
                continue
            acc_v = 1.0 if rec.get("accepted") else 0.0
            rew_v = max(0.0, min(1.0, safe_finite_float(rec.get("reward"), acc_v)))
            w = gamma ** max(0, (n_hist - 1) - idx)
            d_rew, d_acc, d_n, raw_s, raw_n = d_rew + w * rew_v, d_acc + w * acc_v, d_n + w, raw_s + acc_v, raw_n + 1.0
        stats[op] = {"p0": p0, "alpha": m0 * p0 + d_rew, "beta": m0 * (1.0 - p0) + max(0.0, d_n - d_rew), "alpha_acc": m0 * p0 + d_acc, "beta_acc": m0 * (1.0 - p0) + max(0.0, d_n - d_acc), "raw_s": raw_s, "raw_n": raw_n}
    return stats


def _compute_calibration_metrics(history: Sequence[Dict[str, Any]], brier_cap: float = 0.25, mae_cap: float = 0.35) -> Tuple[Optional[float], Optional[float], bool]:
    recent = [r for r in history[-50:] if r.get("predicted_accept_prob") is not None]
    if len(recent) < 12:
        return None, None, False
    probs = [max(0.0, min(1.0, safe_finite_float(r.get("predicted_accept_prob"), 0.5))) for r in recent]
    ys = [1.0 if r.get("accepted") else 0.0 for r in recent]
    brier = sum((p - y) ** 2 for p, y in zip(probs, ys)) / len(recent)
    mae = sum(abs(p - y) for p, y in zip(probs, ys)) / len(recent)
    return round(brier, 6), round(mae, 6), (brier > brier_cap or mae > mae_cap)


def compute_voi_stop(
    *, n_samples: int, g_hard: int, iteration: int, q_star: float, expected_improvement_k: float,
    elapsed_s: float = 0.0, time_budget_s: float = 120.0, max_iters: int = 4, warm_max_n: int = 30,
) -> Tuple[Optional[float], bool]:
    """VoI normalizzato su (100 - Q* + eps) attivo SOLO con N>=warm_max_n, g_hard==1, k>=2."""
    if n_samples < warm_max_n or g_hard != 1 or iteration < 2:
        return None, False
    gap = max(1e-6, 100.0 - max(0.0, min(100.0, safe_finite_float(q_star, 0.0))))
    voi_norm = max(0.0, safe_finite_float(expected_improvement_k, 0.0)) / gap
    delta_b = max(max(0.0, safe_finite_float(elapsed_s, 0.0)) / max(1.0, float(time_budget_s)), 1.0 / max(1, int(max_iters)))
    return round(voi_norm, 6), bool(voi_norm < delta_b)


def _opt_cmp_fields(verified: Sequence[Dict[str, Any]], include_hgm_cmp: bool) -> Dict[str, Any]:
    if not include_hgm_cmp:
        return {}
    cmp_val, _succ, grad_ok = compute_hgm_cmp_score(verified)
    return {"clade_cmp_score": cmp_val, "graduation_eligible": grad_ok}


def select_operator_cold_warm(
    history: Sequence[Dict[str, Any]], allowed_ops: Sequence[MacroOperatorLiteral], *,
    prior_sig: str, session_id: str, step_seq: int, iteration: int, ledger_tail_hash: str,
    g_hard: int = 1, q_star: float = 0.0, expected_improvement_k: float = 5.0,
    elapsed_s: float = 0.0, max_iters: int = 4, key_path: Optional[Path] = None,
    workspace_root: Optional[Union[str, Path]] = None, include_hgm_cmp: bool = False,
) -> ColdWarmDecision:
    """Seleziona il macro-operatore rispettando il gate progressivo COLD / WARM / CALIBRATED."""
    b_cfg = get_bandit_config(workspace_root)
    cold_max, warm_max = int(b_cfg.get("cold_max_n", 12)), int(b_cfg.get("warm_max_n", 30))
    gamma, m0, c_ucb = float(b_cfg.get("decay_gamma", 0.92)), float(b_cfg.get("prior_strength_m0", 4.0)), float(b_cfg.get("ucb_cold_c", 0.25))
    verified = [r for r in history if int(bool(r.get("dry_run", 0))) == 0 and int(r.get("deception_gaming_count", r.get("gaming", 0))) == 0]
    n_samples = len(verified)
    regime: StatisticalRegimeLiteral = "COLD" if n_samples < cold_max else ("WARM_BANDIT" if n_samples < warm_max else "CALIBRATED_VOI")
    stats = _compute_operator_posteriors(verified, allowed_ops, prior_sig, gamma=gamma, m0=m0)
    ucb_scores = {op: ((m0 * st["p0"] + st["raw_n"] * ((st["raw_s"] / st["raw_n"]) if st["raw_n"] > 0 else 0.0)) / (m0 + st["raw_n"])) + c_ucb * math.sqrt(math.log(n_samples + 2.0) / (st["raw_n"] + 1.0)) for op, st in stats.items()}
    brier, mae, cal_degraded = _compute_calibration_metrics(verified, float(b_cfg.get("brier_circuit_breaker", 0.25)), float(b_cfg.get("mae_circuit_breaker", 0.35))) if regime == "CALIBRATED_VOI" else (None, None, False)
    seed_digest: Optional[str] = None
    if regime == "COLD":
        best_op = max(allowed_ops, key=lambda op: (ucb_scores[op], stats[op]["p0"]))
    else:
        seed = derive_hmac_seed_int(f"thompson:{session_id}:{iteration}:{step_seq}:{ledger_tail_hash}", key_path=key_path, repo_root=workspace_root)
        seed_digest = hashlib.sha256(str(seed).encode("ascii")).hexdigest()
        rng = random.Random(seed)
        draws = {op: rng.betavariate(max(1e-3, float(stats[op]["alpha"])), max(1e-3, float(stats[op]["beta"]))) for op in allowed_ops}
        if cal_degraded:
            draws = {op: 0.5 * draws[op] + 0.5 * ucb_scores[op] for op in allowed_ops}
        best_op = max(allowed_ops, key=lambda op: (draws[op], ucb_scores[op]))
    st_b = stats[best_op]
    voi_ratio, voi_stop = compute_voi_stop(n_samples=n_samples, g_hard=g_hard, iteration=iteration, q_star=q_star, expected_improvement_k=expected_improvement_k, elapsed_s=elapsed_s, max_iters=max_iters, warm_max_n=warm_max)
    return ColdWarmDecision(
        regime=regime, n_samples=n_samples, selected_operator=best_op, allowed_operators=tuple(allowed_ops),
        predicted_accept_prob=round(st_b["alpha_acc"] / max(1e-9, st_b["alpha_acc"] + st_b["beta_acc"]), 6),
        wilson_lcb_95=wilson_lcb_95(st_b["raw_s"], st_b["raw_n"]), lcb_90_stochastic=jeffreys_lcb_90_stochastic(st_b["raw_s"], st_b["raw_n"]),
        ucb_score=round(ucb_scores[best_op], 6), thompson_seed_digest=seed_digest, brier_score=brier, mae_score=mae,
        calibration_degraded=cal_degraded, voi_ratio=voi_ratio, voi_should_stop=voi_stop, **_opt_cmp_fields(verified, include_hgm_cmp),
    )


def select_test_portfolio_action(
    grid_id: str, tests_count: int, contracts_count: int, *, cap_per_grid: Optional[int] = None,
    green_max: int = 90, amber_t4_trigger: int = 105, red_audit_trigger: int = 120, max_rho: float = 3.0,
) -> Dict[str, Any]:
    """Governatore deterministico 3-Zone e vincolo rho_g <= max_rho per O3 TEST_PORTFOLIO_OPTIMIZE."""
    n, c = max(0, int(tests_count)), max(0, int(contracts_count))
    rho = round((float(n) / float(c)) if c > 0 else (float("inf") if n > 0 else 0.0), 4)
    rho_exceeded = (rho > float(max_rho))
    cap_hit = (cap_per_grid is not None and n >= cap_per_grid)
    if n >= red_audit_trigger or cap_hit or rho_exceeded:
        zone, sub_op = "RED", "O3c_SET_COVER_COMPACT"
    elif n > green_max:
        zone, sub_op = "AMBER", ("O3b_REPLACE_DOMINATED" if n < amber_t4_trigger else "O3c_SET_COVER_COMPACT")
    else:
        zone, sub_op = "GREEN", "O3a_STRENGTHEN"
    return {
        "grid_id": str(grid_id), "operator": "TEST_PORTFOLIO_OPTIMIZE", "sub_operator": sub_op,
        "zone": zone, "tests_count": n, "contracts_count": c, "rho_g": rho,
        "rho_exceeded": rho_exceeded, "cap_blocked": bool(cap_hit or rho_exceeded),
        "t4_set_cover_recommended": bool(n >= amber_t4_trigger or rho_exceeded),
    }


def _conservation_keys_for_counts(base_counts: Dict[str, int], curr_counts: Dict[str, int]) -> Tuple[str, ...]:
    compaction_ok = (
        "contracts_covered" in curr_counts
        and int(curr_counts.get("contracts_covered", 0)) >= int(base_counts.get("contracts_covered", 0))
        and int(curr_counts.get("tests_total", 0)) >= 35
    )
    return ("doc_link_count", "skill_count") if compaction_ok else ("tests_total", "assert_count", "doc_link_count", "skill_count")


def check_conservation_invariants(base_counts: Dict[str, int], curr_counts: Dict[str, int], *, approved_reduction: bool = False) -> Tuple[bool, Tuple[str, ...]]:
    """Verifica gli invarianti di conservazione (tests_total, assert_count, doc_link_count, skill_count)."""
    if approved_reduction:
        return True, ()
    keys = _conservation_keys_for_counts(base_counts, curr_counts)
    dropped = [f"{k}:{base_counts.get(k, 0)}->{curr_counts.get(k, 0)}" for k in keys if int(curr_counts.get(k, 0)) < int(base_counts.get(k, 0))]
    return (not dropped), tuple(dropped)


def _format_junit_nodeid(cls_n: str, name: str) -> str:
    if not cls_n:
        return name
    parts = cls_n.split(".")
    return f"{'/'.join(parts[:-1])}.py::{parts[-1]}::{name}" if (len(parts) > 1 and parts[-1][:1].isupper()) else f"{'/'.join(parts)}.py::{name}"


def extract_failed_nodeids_from_junit(xml_path: Path) -> List[str]:
    """Estrae i nodeid falliti da JUnit XML rifiutando <!ENTITY fail-closed."""
    if not xml_path.is_file():
        return []
    txt = xml_path.read_text(encoding="utf-8-sig")
    if "<!ENTITY" in txt.upper():
        raise ValueError(f"Dichiarazione XML ENTITY non consentita: {xml_path}")
    failed: List[str] = []
    for tc in ET.fromstring(txt).iter("testcase"):
        if tc.find("failure") is not None or tc.find("error") is not None:
            nodeid = _format_junit_nodeid(tc.attrib.get("classname", ""), tc.attrib.get("name", ""))
            if nodeid and nodeid not in failed:
                failed.append(nodeid)
    return failed


def classify_flaky_nodeids(
    failed_nodeids: Sequence[str], rerun_fn: Optional[Callable[[str], bool]] = None, *, reruns: int = 0, cwd: Optional[Path] = None,
) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """Riesegue in NVMe isolato i nodeid falliti; marca flaky se passes > 0."""
    eff_r = max(1, int(reruns if reruns > 0 else int(get_bandit_config(cwd).get("flaky_rerun_count", 3))))
    root_w = Path(cwd).resolve() if cwd else Path.cwd().resolve()
    runner = rerun_fn or (lambda nid: bool(run_detached_pytest(root_w, targets=(nid,), extra_args=("-q", "--tb=short"), timeout_sec=60.0, apply_overlay=True).get("success", False)))
    flaky, consistent = [], []
    for nid in failed_nodeids:
        (flaky if sum(1 for _ in range(eff_r) if runner(nid)) > 0 else consistent).append(nid)
    return tuple(flaky), tuple(consistent)
