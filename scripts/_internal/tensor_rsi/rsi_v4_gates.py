# -*- coding: utf-8 -*-
"""Gate Tensor-RSI v4 (Pre-Wave, Intra-Wave, HGM CMP) e Reflexion IPC isolata su subprocess."""

from __future__ import annotations

import math
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.staging_manifest import is_reparse_entry, safe_finite_float
from _internal.tensor_rsi.config_loader import load_tensor_v3_config
from _internal.tensor_rsi.schemas import RSIV4GateVerdict

_DOMAIN_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_CTRL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

_DEFAULT_RSI_V4_CFG: Dict[str, Dict[str, Any]] = {
    "gate_1_pre_wave": {"enabled": True, "require_disjoint_write_sets": True, "max_fanout": 3, "halt_on_z3": True},
    "gate_2_intra_wave": {"enabled": True, "max_stall_count": 2, "escalate_model_on_stall": "pro", "require_novelty_gate": True},
    "gate_3_post_mission_hgm": {"enabled": True, "cmp_decay_alpha": 0.7, "min_cmp_graduation": 0.85, "min_graduation_successes": 3, "cmp_wilson_z": 1.0},
    "reflexion": {"enabled": True, "target_domain": "01_Bug_Diagnostics", "write_on_reject_or_stall": True, "subprocess_ipc": True},
}


def load_rsi_v4_config(workspace_root: Optional[Union[str, Path]] = None) -> Dict[str, Dict[str, Any]]:
    """Carica le soglie rsi_v4_gates da tensor_rsi_v3.json con fallback sicuro."""
    raw = load_tensor_v3_config(workspace_root).get("rsi_v4_gates")
    out = {k: dict(v) for k, v in _DEFAULT_RSI_V4_CFG.items()}
    if isinstance(raw, Mapping):
        for k, sub in raw.items():
            if k in out and isinstance(sub, Mapping):
                out[k].update(sub)
    return out


def _wilson_lcb(successes: float, trials: float, z: float = 1.96) -> float:
    if trials <= 0.0 or successes < 0.0:
        return 0.0
    p_hat, z2 = max(0.0, min(1.0, successes / trials)), z * z
    rad = z * math.sqrt((p_hat * (1.0 - p_hat) / trials) + (z2 / (4.0 * trials * trials)))
    return max(0.0, min(1.0, (p_hat + z2 / (2.0 * trials) - rad) / (1.0 + z2 / trials)))


def _verified_entries(history: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    return [
        r for r in history
        if int(bool(r.get("dry_run", 0))) == 0 and int(r.get("deception_gaming_count", r.get("gaming", 0))) == 0
    ]


def compute_hgm_cmp_score(
    history: Sequence[Mapping[str, Any]],
    *,
    decay_alpha: float = 0.7,
    min_cmp_graduation: float = 0.85,
    min_graduation_successes: int = 3,
    wilson_z: float = 1.0,
) -> Tuple[float, int, bool]:
    """Calcola HGM Metaproductivity (CMP) recency-weighted con Wilson LCB e soglia graduazione."""
    verified = _verified_entries(history)
    if not verified:
        return 0.0, 0, False
    alpha = max(0.05, min(0.99, safe_finite_float(decay_alpha, 0.7)))
    eff_z = max(0.5, min(3.0, safe_finite_float(wilson_z, 1.0)))
    w_sum, w_rew, successes, n_ver = 0.0, 0.0, 0, len(verified)
    for idx, rec in enumerate(verified):
        acc = bool(rec.get("accepted"))
        successes += int(acc)
        rew = max(0.0, min(1.0, safe_finite_float(rec.get("reward"), 1.0 if acc else 0.0)))
        w = alpha ** max(0, (n_ver - 1) - idx)
        w_sum += w
        w_rew += w * rew
    weighted_r = (w_rew / w_sum) if w_sum > 0.0 else 0.0
    lcb = _wilson_lcb(float(successes), float(n_ver), z=eff_z)
    cmp_val = round(max(0.0, min(1.0, 0.6 * weighted_r + 0.4 * lcb)), 6)
    grad_ok = successes >= max(1, int(min_graduation_successes)) and cmp_val >= float(min_cmp_graduation)
    return cmp_val, successes, grad_ok


def evaluate_rsi_gate_1_pre_wave(
    *,
    acs_zone: str = "Z0",
    fanout: int = 1,
    write_sets_disjoint: bool = True,
    max_fanout: Optional[int] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> RSIV4GateVerdict:
    """Gate 1 Pre-Wave: verifica Z3, disjointness write-set e limite fanout."""
    cfg = load_rsi_v4_config(workspace_root)["gate_1_pre_wave"]
    if not bool(cfg.get("enabled", True)):
        return RSIV4GateVerdict(stage="RSI_GATE_1_PRE_WAVE", passed=True, action="PROCEED", rationale="Gate 1 disabilitato da config.")
    eff_max = max(1, int(max_fanout if max_fanout is not None else cfg.get("max_fanout", 3)))
    if bool(cfg.get("halt_on_z3", True)) and str(acs_zone or "").strip().upper() == "Z3":
        return RSIV4GateVerdict(stage="RSI_GATE_1_PRE_WAVE", passed=False, action="HALT_Z3_HANDOFF", rationale="Zona ACS Z3: arresto per handoff prima della wave.")
    if bool(cfg.get("require_disjoint_write_sets", True)) and not write_sets_disjoint:
        return RSIV4GateVerdict(stage="RSI_GATE_1_PRE_WAVE", passed=False, action="TARGETED_REPLAN", rationale="Write-set non disgiunti nella wave pianificata.")
    if int(fanout) > eff_max:
        return RSIV4GateVerdict(stage="RSI_GATE_1_PRE_WAVE", passed=False, action="TARGETED_REPLAN", rationale=f"Fanout {fanout} supera limite {eff_max}.")
    return RSIV4GateVerdict(stage="RSI_GATE_1_PRE_WAVE", passed=True, action="PROCEED", rationale="Pre-Wave Gate 1 superato.")


def evaluate_rsi_gate_2_intra_wave(
    *,
    stall_count: int = 0,
    novelty_ok: bool = True,
    critical_or_sast: int = 0,
    max_stall: Optional[int] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> RSIV4GateVerdict:
    """Gate 2 Intra-Wave: escalation a model pro su stall o replan su criticita/stallo."""
    cfg = load_rsi_v4_config(workspace_root)["gate_2_intra_wave"]
    if not bool(cfg.get("enabled", True)):
        return RSIV4GateVerdict(stage="RSI_GATE_2_INTRA_WAVE", passed=True, action="PROCEED", rationale="Gate 2 disabilitato da config.")
    eff_max = max(1, int(max_stall if max_stall is not None else cfg.get("max_stall_count", 2)))
    if int(critical_or_sast) > 0 or (bool(cfg.get("require_novelty_gate", True)) and not novelty_ok) or int(stall_count) >= eff_max:
        return RSIV4GateVerdict(stage="RSI_GATE_2_INTRA_WAVE", passed=False, action="TARGETED_REPLAN", rationale=f"Replan richiesto (stall={stall_count}, crit={critical_or_sast}, novelty={novelty_ok}).")
    esc_model = str(cfg.get("escalate_model_on_stall", "pro") or "").strip()
    if int(stall_count) >= 1 and esc_model:
        return RSIV4GateVerdict(stage="RSI_GATE_2_INTRA_WAVE", passed=True, action="ESCALATE_PRO", rationale=f"Stallo rilevato ({stall_count}): escalation a model {esc_model}.")
    return RSIV4GateVerdict(stage="RSI_GATE_2_INTRA_WAVE", passed=True, action="PROCEED", rationale="Intra-Wave Gate 2 superato.")


def evaluate_rsi_gate_3_post_mission(
    history: Sequence[Mapping[str, Any]],
    *,
    accepted: bool,
    workspace_root: Optional[Union[str, Path]] = None,
) -> RSIV4GateVerdict:
    """Gate 3 Post-Missione HGM CMP: graduazione clade o attivazione Reflexion."""
    cfg = load_rsi_v4_config(workspace_root)["gate_3_post_mission_hgm"]
    if not bool(cfg.get("enabled", True)):
        return RSIV4GateVerdict(stage="RSI_GATE_3_POST_MISSION", passed=bool(accepted), action="PROCEED", rationale="Gate 3 disabilitato da config.")
    cmp_val, successes, grad_ok = compute_hgm_cmp_score(
        history,
        decay_alpha=float(cfg.get("cmp_decay_alpha", 0.7)),
        min_cmp_graduation=float(cfg.get("min_cmp_graduation", 0.85)),
        min_graduation_successes=int(cfg.get("min_graduation_successes", 3)),
        wilson_z=float(cfg.get("cmp_wilson_z", 1.0)),
    )
    if not accepted:
        return RSIV4GateVerdict(stage="RSI_GATE_3_POST_MISSION", passed=False, action="RECORD_REFLEXION", cmp_score=cmp_val, rationale=f"Episodio respinto (CMP={cmp_val}): registra Reflexion.")
    if grad_ok:
        return RSIV4GateVerdict(stage="RSI_GATE_3_POST_MISSION", passed=True, action="GRADUATE_CLADE", cmp_score=cmp_val, rationale=f"Clade idonea alla graduazione (CMP={cmp_val}, ok={successes}).")
    return RSIV4GateVerdict(stage="RSI_GATE_3_POST_MISSION", passed=True, action="PROCEED", cmp_score=cmp_val, rationale=f"Post-Mission Gate 3 superato (CMP={cmp_val}, ok={successes}).")


def _sanitize_cli_arg(value: str, max_len: int) -> str:
    cleaned = _CTRL_CHAR_RE.sub(" ", str(value or "")).strip()[:max_len]
    return ("r_" + cleaned) if cleaned.startswith("-") else (cleaned or "na")


def _resolve_memory_script(root: Path) -> Path:
    raw_root = Path(root)
    raw_scripts = raw_root / "scripts"
    raw_mem = raw_scripts / "memory_3tier_engine.py"
    if any(is_reparse_entry(p) for p in (raw_root, raw_scripts, raw_mem)):
        raise OSError(f"Reparse/symlink non consentito nel percorso memory_3tier_engine: {raw_mem}")
    root_res, scripts_dir, mem_script = raw_root.resolve(), raw_scripts.resolve(), raw_mem.resolve()
    if (
        is_reparse_entry(root_res) or scripts_dir.parent != root_res or scripts_dir.name != "scripts"
        or mem_script.parent != scripts_dir or mem_script.name != "memory_3tier_engine.py" or not mem_script.is_file()
    ):
        raise OSError(f"memory_3tier_engine.py assente o fuori confine: {mem_script}")
    return mem_script


def record_reflexion_lazy(
    root: Path,
    *,
    session_id: str,
    verdict: str,
    rationale: str,
    operator: str = "",
    clade_id: str = "default",
    mission_id: Optional[str] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Registra una lezione Reflexion via subprocess IPC (zero import verso memory_3tier_engine)."""
    cfg = load_rsi_v4_config(workspace_root or root)["reflexion"]
    domain = str(cfg.get("target_domain") or "01_Bug_Diagnostics").strip()
    if not _DOMAIN_RE.fullmatch(domain):
        return {"recorded": False, "domain": "invalid", "error": "invalid_reflexion_domain"}
    if not bool(cfg.get("enabled", True)):
        return {"recorded": False, "domain": domain, "disabled": True}
    try:
        mem_script = _resolve_memory_script(root)
        title = _sanitize_cli_arg(f"RSI Reflexion {mission_id or session_id} [{verdict}]", 120)
        content = _sanitize_cli_arg(f"Clade={clade_id} Op={operator or 'NA'} Verdict={verdict}: {rationale}", 400)
        proc = subprocess.run(
            [sys.executable, "-B", "-u", str(mem_script), "--append", "--domain", domain, "--title", title, "--content", content, "--tags", "rsi,reflexion,v4", "--json"],
            cwd=str(Path(root).resolve()), shell=False, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        return {"recorded": proc.returncode == 0, "domain": domain, "exit_code": int(proc.returncode)}
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"recorded": False, "domain": domain, "error": str(exc)[:160]}


def should_record_reflexion_v4(root: Path, state: Mapping[str, Any], accepted: bool) -> bool:
    """Determina se registrare Reflexion su episodio respinto (default config write_on_reject_or_stall)."""
    if accepted:
        return False
    if state.get("record_reflexion") is not None:
        return bool(state["record_reflexion"])
    cfg = load_rsi_v4_config(root)["reflexion"]
    return bool(cfg.get("enabled", True) and cfg.get("write_on_reject_or_stall", True))


def evaluate_intake_gate_1(root: Path, cell: Any, inp: Mapping[str, Any]) -> RSIV4GateVerdict:
    """Valuta Gate 1 Pre-Wave in handle_intake rispettando fanout e write_sets_disjoint."""
    fanout = int(inp.get("fanout", 1))
    disjoint = bool(inp.get("write_sets_disjoint", True))
    cfg_max = max(1, int(load_rsi_v4_config(root)["gate_1_pre_wave"].get("max_fanout", 3)))
    raw_cell_max = int(getattr(cell, "max_subagent_fanout", 0) or 0)
    eff_cap = min(cfg_max, raw_cell_max) if raw_cell_max > 0 else cfg_max
    if inp.get("max_fanout") is not None:
        eff_cap = min(eff_cap, max(1, int(inp["max_fanout"])))
    return evaluate_rsi_gate_1_pre_wave(
        acs_zone=cell.acs_zone, fanout=fanout, write_sets_disjoint=disjoint, max_fanout=eff_cap, workspace_root=root,
    )


def _resolve_monotonic_stall(state: Mapping[str, Any], inp: Mapping[str, Any]) -> int:
    """Impedisce al chiamante di azzerare al ribasso lo stall_count registrato nello stato."""
    state_stall = max(0, int(state.get("stall_count", 0)))
    return max(state_stall, max(0, int(inp["stall_count"]))) if inp.get("stall_count") is not None else state_stall


def evaluate_intra_wave_gate_2(
    root: Path, state: Mapping[str, Any], inp: Mapping[str, Any], sast_critical: int,
) -> Tuple[RSIV4GateVerdict, Optional[str]]:
    """Valuta Gate 2 Intra-Wave in handle_evaluate e risolve eventuale escalation modello."""
    stall_cnt = _resolve_monotonic_stall(state, inp)
    nov_ok = bool(inp.get("novelty_ok", True))
    g2 = evaluate_rsi_gate_2_intra_wave(stall_count=stall_cnt, novelty_ok=nov_ok, critical_or_sast=sast_critical, workspace_root=root)
    esc_model = str(load_rsi_v4_config(root)["gate_2_intra_wave"].get("escalate_model_on_stall", "pro") or "").strip()
    return g2, (esc_model if g2.action == "ESCALATE_PRO" and esc_model else None)


def extract_conv_id_from_input(inp: Mapping[str, Any]) -> Optional[str]:
    """Estrae conversation_id/conv_id normalizzato da input step."""
    return str(inp.get("conversation_id") or inp.get("conv_id") or "").strip() or None


def compute_intake_halt_and_reason(cell: Any, g1: RSIV4GateVerdict) -> Tuple[bool, str]:
    """Determina halt flag e reason canonico per handle_intake."""
    halted = bool(cell.halt_for_handoff or cell.intent == "AUDIT_RO" or cell.max_rsi_iterations == 0 or not g1.passed)
    if halted and cell.max_rsi_iterations == 0 and cell.intent != "AUDIT_RO":
        return True, "HALT_CONTEXT_BUDGET"
    if not g1.passed:
        return True, g1.action
    return halted, "OK"


def compute_next_stall_count(state: Mapping[str, Any], accepted: bool) -> int:
    """Calcola il contatore stall post-decide (reset su accepted, incremento altrimenti)."""
    return 0 if accepted else int(state.get("stall_count", 0)) + 1
