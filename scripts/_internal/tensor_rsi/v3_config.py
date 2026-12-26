# [ROLE]: Tensor-RSI v3 default policy matrix, config loader, and ACS threshold helpers.
"""Configurazione di default Tensor-RSI v3, cache mtime, mapping profili/tier e helper ACS."""

from __future__ import annotations

import copy
import json
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

_CONFIG_REL = Path("nk_genome/configs/tensor_rsi/tensor_rsi_v3.json")
_DEFAULT_V3_CONFIG: Dict[str, Any] = {
    "profiles": {
        "vibe_sprint_micro_rsi": {
            "profile_id": "P1",
            "intent_track": "CODE_TRACK",
            "intent_category": "MICRO_VIBE",
        },
        "code_rsi": {
            "profile_id": "P2",
            "intent_track": "CODE_TRACK",
            "intent_category": "CODE_BUILD",
        },
        "spec_rsi": {
            "profile_id": "P3",
            "intent_track": "DOC_TRACK",
            "intent_category": "SPEC_DOC",
        },
        "ui_ux_rsi": {
            "profile_id": "P4",
            "intent_track": "CODE_TRACK",
            "intent_category": "CODE_BUILD",
        },
        "ste100_rsi": {
            "profile_id": "P5",
            "intent_track": "DOC_TRACK",
            "intent_category": "SPEC_DOC",
        },
        "refactor_rsi": {
            "profile_id": "P6",
            "intent_track": "CODE_TRACK",
            "intent_category": "CODE_BUILD",
        },
    },
    "intent_tracks": {
        "CODE_TRACK": {
            "secondary_epsilon": [0.015, 0.015, 0.04, 0.02],
            "min_effect": 0.005,
            "hard_floors": {
                "min_kill_rate": 0.8,
                "min_branch_coverage": 0.82,
                "min_diff_branch_coverage": 0.82,
                "min_global_branch_coverage": 0.82,
            },
        },
        "DOC_TRACK": {
            "secondary_epsilon": [0.01, 0.02, 0.03, 0.005],
            "min_effect": 0.005,
            "hard_floors": {
                "min_kill_rate": 0.0,
                "min_branch_coverage": 0.0,
                "min_diff_branch_coverage": 0.0,
                "min_global_branch_coverage": 0.0,
            },
        },
    },
    "classified_track_weights": {
        "IMPROVEMENT": {
            "intent_track": "CODE_TRACK",
            "intent_category": "CODE_BUILD",
            "weights": [0.35, 0.35, 0.2, 0.1],
            "read_only": False,
        },
        "OPTIMIZATION": {
            "intent_track": "CODE_TRACK",
            "intent_category": "CODE_BUILD",
            "weights": [0.2, 0.3, 0.4, 0.1],
            "read_only": False,
        },
        "DOC_SPEC": {
            "intent_track": "DOC_TRACK",
            "intent_category": "SPEC_DOC",
            "weights": [0.15, 0.3, 0.15, 0.4],
            "read_only": False,
        },
        "CONTROL": {
            "intent_track": "CODE_TRACK",
            "intent_category": "AUDIT_RO",
            "weights": [0.35, 0.35, 0.2, 0.1],
            "read_only": True,
        },
    },
    "model_tiers": {
        "NEON": {"profiles": ["neon"], "tier1_token_cap": 1200, "high_capacity": True},
        "CARBON_GEN": {
            "profiles": ["generation", "carbon", "argon", "carbon_gen"],
            "tier1_token_cap": 1200,
            "high_capacity": True,
        },
        "PRO": {"profiles": ["pro"], "tier1_token_cap": 1200, "high_capacity": True},
        "FLASH": {"profiles": ["flash"], "tier1_token_cap": 350, "high_capacity": False},
        "STANDARD": {"profiles": ["standard"], "tier1_token_cap": 350, "high_capacity": False},
    },
    "policy_matrix": {
        "Z0": {
            "NEON": {
                "max_in_context_branches": 3,
                "delegate_subagent_slices": False,
                "subagent_slice_token_cap": 1200,
                "max_subagent_fanout": 3,
                "max_rsi_iterations_code": 4,
                "max_rsi_iterations_micro": 2,
                "pytest_mode": "GRID_SELECTIVE",
                "recommend_compact": False,
                "halt_for_handoff": False,
            },
            "CARBON_GEN": {
                "max_in_context_branches": 3,
                "delegate_subagent_slices": False,
                "subagent_slice_token_cap": 1200,
                "max_subagent_fanout": 3,
                "max_rsi_iterations_code": 4,
                "max_rsi_iterations_micro": 2,
                "pytest_mode": "GRID_SELECTIVE",
                "recommend_compact": False,
                "halt_for_handoff": False,
            },
            "PRO": {
                "max_in_context_branches": 2,
                "delegate_subagent_slices": False,
                "subagent_slice_token_cap": 1200,
                "max_subagent_fanout": 2,
                "max_rsi_iterations_code": 3,
                "max_rsi_iterations_micro": 2,
                "pytest_mode": "GRID_SELECTIVE",
                "recommend_compact": False,
                "halt_for_handoff": False,
            },
            "FLASH": {
                "max_in_context_branches": 1,
                "delegate_subagent_slices": True,
                "subagent_slice_token_cap": 350,
                "max_subagent_fanout": 1,
                "max_rsi_iterations_code": 2,
                "max_rsi_iterations_micro": 1,
                "pytest_mode": "FAST_MARK_ISOLATED",
                "recommend_compact": False,
                "halt_for_handoff": False,
            },
            "STANDARD": {
                "max_in_context_branches": 2,
                "delegate_subagent_slices": False,
                "subagent_slice_token_cap": 350,
                "max_subagent_fanout": 1,
                "max_rsi_iterations_code": 2,
                "max_rsi_iterations_micro": 1,
                "pytest_mode": "FULL_ISOLATED_COV",
                "recommend_compact": False,
                "halt_for_handoff": False,
            },
        },
        "Z1": {
            "NEON": {
                "max_in_context_branches": 1,
                "delegate_subagent_slices": True,
                "subagent_slice_token_cap": 1200,
                "max_subagent_fanout": 2,
                "max_rsi_iterations_code": 2,
                "max_rsi_iterations_micro": 1,
                "pytest_mode": "TARGETED_SLICE",
                "recommend_compact": False,
                "halt_for_handoff": False,
            },
            "CARBON_GEN": {
                "max_in_context_branches": 1,
                "delegate_subagent_slices": True,
                "subagent_slice_token_cap": 1200,
                "max_subagent_fanout": 2,
                "max_rsi_iterations_code": 2,
                "max_rsi_iterations_micro": 1,
                "pytest_mode": "TARGETED_SLICE",
                "recommend_compact": False,
                "halt_for_handoff": False,
            },
            "PRO": {
                "max_in_context_branches": 1,
                "delegate_subagent_slices": True,
                "subagent_slice_token_cap": 1200,
                "max_subagent_fanout": 2,
                "max_rsi_iterations_code": 2,
                "max_rsi_iterations_micro": 1,
                "pytest_mode": "TARGETED_SLICE",
                "recommend_compact": False,
                "halt_for_handoff": False,
            },
            "FLASH": {
                "max_in_context_branches": 1,
                "delegate_subagent_slices": True,
                "subagent_slice_token_cap": 350,
                "max_subagent_fanout": 1,
                "max_rsi_iterations_code": 1,
                "max_rsi_iterations_micro": 1,
                "pytest_mode": "TARGETED_SLICE",
                "recommend_compact": True,
                "halt_for_handoff": False,
            },
            "STANDARD": {
                "max_in_context_branches": 1,
                "delegate_subagent_slices": True,
                "subagent_slice_token_cap": 350,
                "max_subagent_fanout": 1,
                "max_rsi_iterations_code": 1,
                "max_rsi_iterations_micro": 1,
                "pytest_mode": "TARGETED_SLICE",
                "recommend_compact": True,
                "halt_for_handoff": False,
            },
        },
        "Z2": {
            "DEFAULT": {
                "max_in_context_branches": 1,
                "delegate_subagent_slices": True,
                "subagent_slice_token_cap": 350,
                "max_subagent_fanout": 1,
                "max_rsi_iterations_code": 1,
                "max_rsi_iterations_micro": 0,
                "pytest_mode": "TARGETED_SLICE",
                "recommend_compact": True,
                "halt_for_handoff": False,
            }
        },
        "Z3": {
            "DEFAULT": {
                "max_in_context_branches": 0,
                "delegate_subagent_slices": False,
                "subagent_slice_token_cap": 350,
                "max_subagent_fanout": 0,
                "max_rsi_iterations_code": 0,
                "max_rsi_iterations_micro": 0,
                "pytest_mode": "SKIP_READONLY",
                "recommend_compact": True,
                "halt_for_handoff": True,
            }
        },
    },
    "macro_operators": [
        {"id": "O1", "name": "SURGICAL_LOCAL_PATCH", "tracks": ["CODE_TRACK"]},
        {"id": "O2", "name": "DECOMPOSITION_HELPER_EXTRACT", "tracks": ["CODE_TRACK"]},
        {
            "id": "O3",
            "name": "TEST_PORTFOLIO_OPTIMIZE",
            "tracks": ["CODE_TRACK"],
            "bandit_eligible": False,
            "rule_triggered": True,
        },
        {"id": "O3H", "name": "TEST_ORACLE_HARDENING", "tracks": ["CODE_TRACK"]},
        {"id": "O4", "name": "ISOLATED_SUBAGENT_SLICE", "tracks": ["CODE_TRACK"]},
        {"id": "OD", "name": "OP_DOC_ALIGN", "tracks": ["DOC_TRACK"]},
    ],
    "gate_rules": {
        "GATE_1_SCOPE": {"order": 1, "fail_closed": True},
        "GATE_2_CODE_GROUNDING": {"order": 2, "fail_closed": True},
        "GATE_3_BRIEF_GROUNDING": {"order": 3, "fail_closed": True},
        "GATE_4_PRESERVATION": {"order": 4, "fail_closed": True},
        "GATE_5_TRUTH_DAST": {"order": 5, "fail_closed": True},
        "GATE_6_RSI_CONVERGENCE": {"order": 6, "fail_closed": True},
    },
}


@lru_cache(maxsize=8)
def _cached_read_v3(
    stg_str: str,
    stg_mtime: int,
    prod_str: str,
    prod_mtime: int,
    allow_staging_overlay: bool = False,
) -> Dict[str, Any]:
    merged: Dict[str, Any] = copy.deepcopy(_DEFAULT_V3_CONFIG)
    for p_str in (prod_str, stg_str) if allow_staging_overlay else (prod_str,):
        if not p_str:
            continue
        p = Path(p_str)
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    merged.update(raw)
            except (OSError, UnicodeDecodeError, ValueError):
                pass
    return merged


def load_tensor_v3_config(
    workspace_root: Optional[Union[str, Path]] = None, *, allow_staging_overlay: bool = False
) -> Dict[str, Any]:
    """Carica con cache mtime tensor_rsi_v3.json (solo produzione di default per policy)."""
    if workspace_root is None:
        return copy.deepcopy(_DEFAULT_V3_CONFIG)
    root = Path(workspace_root).resolve()
    prod = root / _CONFIG_REL
    prod_m = int(prod.stat().st_mtime_ns) if prod.is_file() else -1
    if allow_staging_overlay:
        stg = root / ".staging" / _CONFIG_REL
        stg_m = int(stg.stat().st_mtime_ns) if stg.is_file() else -1
        return copy.deepcopy(_cached_read_v3(str(stg), stg_m, str(prod), prod_m, True))
    return copy.deepcopy(_cached_read_v3("", -1, str(prod), prod_m, False))


def resolve_profile_for_track(
    classified_track: str, workspace_root: Optional[Union[str, Path]] = None
) -> str:
    """Risolve il profilo RSI coerente con profiles e classified_track_weights."""
    cfg = load_tensor_v3_config(workspace_root)
    if classified_track == "OPTIMIZATION" and "refactor_rsi" in cfg.get("profiles", {}):
        return "refactor_rsi"
    spec = cfg.get("classified_track_weights", {}).get(classified_track, {})
    target_track, target_cat = (
        str(spec.get("intent_track", "CODE_TRACK")),
        str(spec.get("intent_category", "CODE_BUILD")),
    )
    if classified_track == "DOC_SPEC" and "spec_rsi" in cfg.get("profiles", {}):
        return "spec_rsi"
    for prof_name, p_spec in cfg.get("profiles", {}).items():
        if (
            p_spec.get("intent_track") == target_track
            and p_spec.get("intent_category") == target_cat
            and prof_name != "ui_ux_rsi"
        ):
            return str(prof_name)
    return "spec_rsi" if target_track == "DOC_TRACK" else "code_rsi"


def get_model_tier_maps(
    workspace_root: Optional[Union[str, Path]] = None,
) -> Tuple[Dict[str, str], Dict[str, int]]:
    tiers, p_map, caps = load_tensor_v3_config(workspace_root).get("model_tiers", {}), {}, {}
    for tier_name, spec in tiers.items():
        if isinstance(spec, dict):
            caps[str(tier_name)] = int(spec.get("tier1_token_cap", 1200))
            for prof in spec.get("profiles", ()):
                p_map[str(prof).strip().lower()] = str(tier_name)
    return p_map, caps


def _read_saturation_thresholds_doc(
    workspace_root: Path, allow_staging_overlay: bool
) -> Optional[Dict[str, Any]]:
    rels: Tuple[Tuple[str, ...], ...] = (
        (
            (".staging", "nk_genome", "configs", "saturation_thresholds.json"),
            ("nk_genome", "configs", "saturation_thresholds.json"),
        )
        if allow_staging_overlay
        else (("nk_genome", "configs", "saturation_thresholds.json"),)
    )
    for rel in rels:
        cand = Path(workspace_root).joinpath(*rel)
        if not cand.is_file():
            continue
        try:
            parsed = json.loads(cand.read_text(encoding="utf-8-sig"))
            if isinstance(parsed, dict):
                return parsed
        except (OSError, ValueError):
            continue
    return None


def _extract_merged_acs_section(doc: Dict[str, Any]) -> Dict[str, Any]:
    prof = (os.environ.get("NK_MODEL_PROFILE") or "generation").strip().lower() or "generation"
    aliases = doc.get("profile_aliases") if isinstance(doc.get("profile_aliases"), dict) else {}
    eff_prof = str(aliases.get(prof, prof)).strip().lower()
    profiles = doc.get("profiles") if isinstance(doc.get("profiles"), dict) else {}
    prof_entry = profiles.get(prof) or profiles.get(eff_prof)
    raw_acs = doc.get("autonomous_context_shield")
    acs = dict(raw_acs) if isinstance(raw_acs, dict) else {}
    if isinstance(prof_entry, dict) and isinstance(
        prof_entry.get("autonomous_context_shield"), dict
    ):
        acs.update(prof_entry["autonomous_context_shield"])
    return acs


def _is_nonneg_finite_num(val: Any) -> bool:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and math.isfinite(float(val))
        and val >= 0
    )


def _apply_nonneg_int_fields(
    cfg: Dict[str, Any], acs: Dict[str, Any], key_pairs: Tuple[Tuple[str, str], ...]
) -> None:
    for dst_k, src_k in key_pairs:
        val = acs.get(src_k)
        if _is_nonneg_finite_num(val):
            cfg[dst_k] = int(val)


def _resolve_acs_fallback_steps(cfg: Dict[str, Any], raw_fb: Any) -> Dict[str, int]:
    if isinstance(raw_fb, dict):
        return {k: int(raw_fb.get(k, cfg[f"{k}_steps"])) for k in ("z1", "z2", "z3")}
    return {"z1": cfg["z1_steps"], "z2": cfg["z2_steps"], "z3": cfg["z3_steps"]}


__all__ = [
    "_CONFIG_REL",
    "_DEFAULT_V3_CONFIG",
    "_apply_nonneg_int_fields",
    "_cached_read_v3",
    "_extract_merged_acs_section",
    "_is_nonneg_finite_num",
    "_read_saturation_thresholds_doc",
    "_resolve_acs_fallback_steps",
    "get_model_tier_maps",
    "load_tensor_v3_config",
    "resolve_profile_for_track",
]
