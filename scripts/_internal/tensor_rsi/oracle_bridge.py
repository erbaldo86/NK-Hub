# -*- coding: utf-8 -*-
"""Adapter Read-Only verso RSIConvergenceEngine (DOM-04) e hook runtime Tensor-RSI v4 (Pre/Intra/Reflexion)."""

from __future__ import annotations

import ast
import hashlib
import inspect
import math
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.epistemic_firewall_rules import strip_l3_persuasive_narrative
from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry, safe_finite_float
from _internal.nk_common.paths import resolve_staging_dir
from _internal.tensor_rsi import (  # noqa: F401
    MIN_BRANCH_COVERAGE_FLOOR, MIN_DIRECTIONAL_EFFECT, MIN_GLOBAL_BRANCH_COVERAGE_FLOOR, MIN_KILL_RATE_FLOOR,
    _has_active_staged_py, _t1_pair_deltas, compute_secondary_vector, evaluate_pareto_decision, evaluate_tier0_hard_gates,
)
from _internal.tensor_rsi.schemas import (  # noqa: F401
    ACCEPT_DECISION_VERDICTS, IntentTrackLiteral, MetricSnapshot, ParetoDecisionResult, PolicyCell,
    PrimaryInvariantVector, RSIV4GateVerdict, TensorRSIStateTicket, load_tensor_v3_config,
)
from rsi_convergence_engine import RSIConvergenceEngine, RSIDefectVector, RSIIterationRecord

_MD_LINK_COUNT_RE = re.compile(r"\]\([^\)\r\n]+\)")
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
    return [r for r in history if int(bool(r.get("dry_run", 0))) == 0 and int(r.get("deception_gaming_count", r.get("gaming", 0))) == 0]


def compute_hgm_cmp_score(
    history: Sequence[Mapping[str, Any]], *, decay_alpha: float = 0.7, min_cmp_graduation: float = 0.85, min_graduation_successes: int = 3, wilson_z: float = 1.0,
) -> Tuple[float, int, bool]:
    """Calcola HGM Metaproductivity (CMP) recency-weighted con Wilson LCB e soglia graduazione."""
    if not (verified := _verified_entries(history)):
        return 0.0, 0, False
    alpha, eff_z = max(0.05, min(0.99, safe_finite_float(decay_alpha, 0.7))), max(0.5, min(3.0, safe_finite_float(wilson_z, 1.0)))
    w_sum = w_rew = 0.0
    successes, n_ver = 0, len(verified)
    for idx, rec in enumerate(verified):
        acc = bool(rec.get("accepted"))
        successes += int(acc)
        rew = max(0.0, min(1.0, safe_finite_float(rec.get("reward"), 1.0 if acc else 0.0)))
        w = alpha ** max(0, (n_ver - 1) - idx)
        w_sum, w_rew = w_sum + w, w_rew + w * rew
    weighted_r = (w_rew / w_sum) if w_sum > 0.0 else 0.0
    cmp_val = round(max(0.0, min(1.0, 0.6 * weighted_r + 0.4 * _wilson_lcb(float(successes), float(n_ver), z=eff_z))), 6)
    return cmp_val, successes, (successes >= max(1, int(min_graduation_successes)) and cmp_val >= float(min_cmp_graduation))


def evaluate_rsi_gate_1_pre_wave(
    *, acs_zone: str = "Z0", fanout: int = 1, write_sets_disjoint: bool = True, max_fanout: Optional[int] = None, workspace_root: Optional[Union[str, Path]] = None,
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


def _eval_gate2_standard(cfg: Mapping[str, Any], stall_count: int, novelty_ok: bool, critical_or_sast: int, max_stall: Optional[int]) -> RSIV4GateVerdict:
    eff_max = max(1, int(max_stall if max_stall is not None else cfg.get("max_stall_count", 2)))
    if int(critical_or_sast) > 0 or (bool(cfg.get("require_novelty_gate", True)) and not novelty_ok) or int(stall_count) >= eff_max:
        return RSIV4GateVerdict(stage="RSI_GATE_2_INTRA_WAVE", passed=False, action="TARGETED_REPLAN", rationale=f"Replan richiesto (stall={stall_count}, crit={critical_or_sast}, novelty={novelty_ok}).")
    esc_model = str(cfg.get("escalate_model_on_stall", "pro") or "").strip()
    if int(stall_count) >= 1 and esc_model:
        return RSIV4GateVerdict(stage="RSI_GATE_2_INTRA_WAVE", passed=True, action="ESCALATE_PRO", rationale=f"Stallo rilevato ({stall_count}): escalation a model {esc_model}.")
    return RSIV4GateVerdict(stage="RSI_GATE_2_INTRA_WAVE", passed=True, action="PROCEED", rationale="Intra-Wave Gate 2 superato.")


def evaluate_rsi_gate_2_intra_wave(
    *, stall_count: int = 0, novelty_ok: bool = True, critical_or_sast: int = 0, max_stall: Optional[int] = None, workspace_root: Optional[Union[str, Path]] = None, adr_invariant_violations: int = 0,
) -> RSIV4GateVerdict:
    """Gate 2 Intra-Wave: reverse circuit-breaker ADR, escalation a model pro su stall o replan."""
    cfg = load_rsi_v4_config(workspace_root)["gate_2_intra_wave"]
    if not bool(cfg.get("enabled", True)):
        return RSIV4GateVerdict(stage="RSI_GATE_2_INTRA_WAVE", passed=True, action="PROCEED", rationale="Gate 2 disabilitato da config.")
    if int(adr_invariant_violations) > 0:
        return RSIV4GateVerdict(stage="RSI_GATE_2_INTRA_WAVE", passed=False, action="ADR_AMENDMENT_REQUIRED", rationale=f"Violazione invarianti ADR G_hard ({adr_invariant_violations}): emendamento ADR richiesto.")
    return _eval_gate2_standard(cfg, stall_count, novelty_ok, critical_or_sast, max_stall)


def evaluate_rsi_gate_3_post_mission(
    history: Sequence[Mapping[str, Any]], *, accepted: bool, workspace_root: Optional[Union[str, Path]] = None,
) -> RSIV4GateVerdict:
    """Gate 3 Post-Missione HGM CMP: graduazione clade o attivazione Reflexion."""
    cfg = load_rsi_v4_config(workspace_root)["gate_3_post_mission_hgm"]
    if not bool(cfg.get("enabled", True)):
        return RSIV4GateVerdict(stage="RSI_GATE_3_POST_MISSION", passed=bool(accepted), action="PROCEED", rationale="Gate 3 disabilitato da config.")
    cmp_val, successes, grad_ok = compute_hgm_cmp_score(
        history, decay_alpha=float(cfg.get("cmp_decay_alpha", 0.7)), min_cmp_graduation=float(cfg.get("min_cmp_graduation", 0.85)),
        min_graduation_successes=int(cfg.get("min_graduation_successes", 3)), wilson_z=float(cfg.get("cmp_wilson_z", 1.0)),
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
    raw_scripts, raw_mem = raw_root / "scripts", raw_root / "scripts" / "nk_session_handoff.py"
    if any(is_reparse_entry(p) for p in (raw_root, raw_scripts, raw_mem)):
        raise OSError(f"Reparse/symlink non consentito nel percorso nk_session_handoff: {raw_mem}")
    root_res, scripts_dir, mem_script = raw_root.resolve(), raw_scripts.resolve(), raw_mem.resolve()
    if is_reparse_entry(root_res) or scripts_dir.parent != root_res or scripts_dir.name != "scripts" or mem_script.parent != scripts_dir or mem_script.name != "nk_session_handoff.py" or not mem_script.is_file():
        raise OSError(f"nk_session_handoff.py assente o fuori confine: {mem_script}")
    return mem_script


def record_reflexion_lazy(
    root: Path, *, session_id: str, verdict: str, rationale: str, operator: str = "",
    clade_id: str = "default", mission_id: Optional[str] = None, workspace_root: Optional[Union[str, Path]] = None,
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
            [sys.executable, "-B", "-u", str(mem_script), "--memory", "--append", "--domain", domain, "--title", title, "--content", content, "--tags", "rsi,reflexion,v4", "--json"],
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
    fanout, disjoint = int(inp.get("fanout", 1)), bool(inp.get("write_sets_disjoint", True))
    cfg_max = max(1, int(load_rsi_v4_config(root)["gate_1_pre_wave"].get("max_fanout", 3)))
    raw_cell_max = int(getattr(cell, "max_subagent_fanout", 0) or 0)
    eff_cap = min(cfg_max, raw_cell_max) if raw_cell_max > 0 else cfg_max
    if inp.get("max_fanout") is not None:
        eff_cap = min(eff_cap, max(1, int(inp["max_fanout"])))
    return evaluate_rsi_gate_1_pre_wave(acs_zone=cell.acs_zone, fanout=fanout, write_sets_disjoint=disjoint, max_fanout=eff_cap, workspace_root=root)


def _resolve_monotonic_stall(state: Mapping[str, Any], inp: Mapping[str, Any]) -> int:
    """Impedisce al chiamante di azzerare al ribasso lo stall_count registrato nello stato."""
    state_stall = max(0, int(state.get("stall_count", 0)))
    return max(state_stall, max(0, int(inp["stall_count"]))) if inp.get("stall_count") is not None else state_stall


def evaluate_intra_wave_gate_2(root: Path, state: Mapping[str, Any], inp: Mapping[str, Any], sast_critical: int) -> Tuple[RSIV4GateVerdict, Optional[str]]:
    """Valuta Gate 2 Intra-Wave in handle_evaluate e risolve eventuale escalation modello."""
    stall_cnt, nov_ok = _resolve_monotonic_stall(state, inp), bool(inp.get("novelty_ok", True))
    g2 = evaluate_rsi_gate_2_intra_wave(
        stall_count=stall_cnt, novelty_ok=nov_ok, critical_or_sast=sast_critical,
        workspace_root=root, adr_invariant_violations=int(inp.get("adr_invariant_violations", 0)),
    )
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


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    return safe_finite_float(val, default=default)


def _safe_duration_s(raw: Any) -> float:
    if raw is None:
        return 0.0
    val = safe_finite_float(raw, default=-1.0)
    return val if val >= 0.0 else float("nan")


def _iter_repo_count_files(stg: Path, excl_lanes: bool) -> List[Path]:
    out: List[Path] = []
    for fp in sorted(stg.rglob("*")):
        if not fp.is_file() or "__pycache__" in fp.parts:
            continue
        if excl_lanes and is_lane_container_entry(fp.relative_to(stg).parts):
            continue
        out.append(fp)
    return out


def _derive_repo_counts(workspace_root: Path, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Tuple[int, int, int]:
    """Deriva deterministicamente (assert_count, doc_link_count, loc_delta) da staging/lane vs produzione."""
    if staging_dir is not None:
        stg, excl_lanes = Path(staging_dir).resolve(), False
    else:
        stg, norm_lane = resolve_staging_dir(workspace_root, lane_id=lane_id)
        excl_lanes = norm_lane is None and stg.name == ".staging"
    if not stg.is_dir():
        return 0, 0, 0
    asserts = doc_links = loc_delta = 0
    for fp in _iter_repo_count_files(stg, excl_lanes):
        suf = fp.suffix.lower()
        try:
            txt = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if suf == ".py":
            try:
                asserts += sum(1 for n in ast.walk(ast.parse(txt)) if isinstance(n, ast.Assert))
            except SyntaxError:
                pass
            prod = workspace_root / fp.relative_to(stg)
            prod_lines = len(prod.read_text(encoding="utf-8", errors="replace").splitlines()) if prod.is_file() else 0
            loc_delta += abs(len(txt.splitlines()) - prod_lines)
        elif suf == ".md":
            doc_links += len(_MD_LINK_COUNT_RE.findall(txt))
    return asserts, doc_links, loc_delta


def _attach_opt_verify_kwargs(
    kwargs: Dict[str, Any], params: Any, coverage_report: Optional[Any], lane_id: Optional[str],
    staging_dir: Optional[Path] = None, allow_injected_test_report: Optional[bool] = None, with_coverage: bool = False,
) -> None:
    has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    opts = (
        ("diff_aware", True, True), ("strict_unmeasured_gate", True, True),
        ("coverage_report", coverage_report is not None, coverage_report),
        ("lane_id", lane_id is not None, lane_id), ("staging_dir", staging_dir is not None, staging_dir),
        ("allow_injected_test_report", allow_injected_test_report is not None, bool(allow_injected_test_report) if allow_injected_test_report is not None else None),
        ("with_coverage", with_coverage, True),
    )
    kwargs.update({k: v for k, cond, v in opts if cond and (has_kw or k in params)})


def _invoke_verify_ecosystem_ro(
    engine: RSIConvergenceEngine, workspace_root: Path, *, profile: str, run_pytest: bool,
    strict_verify: bool, benchmark_suite: Optional[str], sast_report: Optional[Union[str, Path]],
    test_report: Optional[Dict[str, Any]], dast_report: Optional[Union[str, Path]],
    mutation_report: Optional[Any], coverage_report: Optional[Any], allowed_files: Optional[Union[str, Sequence[str]]],
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None,
    allow_injected_test_report: Optional[bool] = None, with_coverage: bool = False,
) -> Dict[str, Any]:
    """Chiama verify_ecosystem(..., diff_aware=True, strict_unmeasured_gate=True) in sola lettura."""
    kwargs: Dict[str, Any] = {
        "root_dir": workspace_root, "run_pytest": run_pytest, "profile": profile,
        "benchmark_suite": benchmark_suite, "sast_report": sast_report, "strict_verify": strict_verify,
        "persist_telemetry": False, "test_report": test_report, "dast_report": dast_report,
        "mutation_report": mutation_report, "allowed_files": allowed_files,
    }
    try:
        params = inspect.signature(engine.verify_ecosystem).parameters
    except (TypeError, ValueError):
        params = {}
    _attach_opt_verify_kwargs(kwargs, params, coverage_report, lane_id, staging_dir, allow_injected_test_report, with_coverage=with_coverage)
    return engine.verify_ecosystem(**kwargs)


def _as_dict(mapping: Dict[str, Any], key: str) -> Dict[str, Any]:
    val = mapping.get(key)
    return val if isinstance(val, dict) else {}


def _resolve_raw_branch_cov(bench: Dict[str, Any], cov_chk: Dict[str, Any]) -> Any:
    cov_ok = bool(cov_chk.get("passed", False))
    for key in ("diff_branch_coverage_pct", "true_branch_coverage_pct", "branch_coverage_pct"):
        if bench.get(key) is not None:
            return bench.get(key)
        if cov_ok and cov_chk.get(key) is not None:
            return cov_chk.get(key)
    return None


def _resolve_global_branch_cov(bench: Dict[str, Any], cov_chk: Dict[str, Any]) -> Optional[float]:
    raw = bench.get("true_branch_coverage_pct")
    if raw is None and bool(cov_chk.get("passed", False)):
        raw = cov_chk.get("true_branch_coverage_pct")
    if raw is None:
        return None
    g_num = safe_finite_float(raw, default=float("nan"))
    return round(max(0.0, min(1.0, g_num / 100.0)), 6) if math.isfinite(g_num) else None


def _extract_primary_from_oracle(res: Dict[str, Any], checks: Dict[str, Any], intent_track: IntentTrackLiteral) -> Tuple[PrimaryInvariantVector, Dict[str, Any]]:
    bench, mut = _as_dict(checks, "benchmark_suite"), _as_dict(checks, "mutation_gate")
    qd, md, sast_chk = _as_dict(checks, "quality_diff_and_frontend"), _as_dict(checks, "skills_and_markdown"), _as_dict(checks, "sast_and_mojibake")
    ast_mt, sast_rep, cov_chk = _as_dict(checks, "ast_mock_and_taint"), _as_dict(checks, "sast_report"), _as_dict(checks, "coverage_report")
    dast, twin = _as_dict(checks, "dast_report"), _as_dict(checks, "twin_manifest_parity")
    t_tot, t_pass, t_fail = _safe_int(bench.get("tests_total")), _safe_int(bench.get("tests_passed")), _safe_int(bench.get("tests_failed"))
    p_pass = (float(t_pass) / float(t_tot)) if t_tot > 0 else 0.0
    k_mut = _safe_float(mut.get("kill_rate"), 0.0) if mut else (1.0 if intent_track == "DOC_TRACK" else 0.0)
    raw_cov = _resolve_raw_branch_cov(bench, cov_chk)
    c_branch = (_safe_float(raw_cov) / 100.0) if raw_cov is not None else (1.0 if intent_track == "DOC_TRACK" else 0.0)
    crit = max(_safe_int(sast_chk.get("sast_critical")), _safe_int(sast_rep.get("sast_critical")))
    high_cnt = _safe_int(qd.get("high_findings")) + _safe_int(mut.get("high_findings")) + _safe_int(cov_chk.get("high_findings")) + max(_safe_int(res.get("dast_high_findings")), _safe_int(dast.get("high_findings")))
    twin_mm, doc_drift = max(_safe_int(res.get("twin_mismatches_count")), len(twin.get("mismatches", ()))), len(md.get("broken_links", ())) + len(md.get("phantom_scripts", ()))
    qd_scope = _safe_int(qd.get("semantic_drift_findings"))
    s_taint = _safe_int(ast_mt.get("sast_taint", ast_mt.get("s_taint"))) + _safe_int(sast_rep.get("sast_taint", sast_rep.get("s_taint"))) + _safe_int(sast_chk.get("s_taint", sast_chk.get("sast_taint")))
    primary = PrimaryInvariantVector(p_pass=round(max(0.0, min(1.0, p_pass)), 6), k_mut=round(max(0.0, min(1.0, k_mut)), 6), c_branch=round(max(0.0, min(1.0, c_branch)), 6), critical_count=crit, high_count=high_cnt, doc_drift_count=doc_drift, semantic_drift_count=twin_mm)
    return primary, {
        "bench": bench, "qd": qd, "md": md, "sast": sast_chk, "t_tot": t_tot, "t_fail": t_fail,
        "t_skip": _safe_int(bench.get("tests_skipped")), "xfailed": _safe_int(bench.get("xfailed_count")),
        "deselected": _safe_int(bench.get("deselected_count")), "crit": crit, "doc_drift": doc_drift,
        "qd_scope": qd_scope, "sem_drift": twin_mm, "s_taint": s_taint, "mock_count": _safe_int(ast_mt.get("mock_count")) + _safe_int(sast_chk.get("mock_count")),
        "global_c_branch": _resolve_global_branch_cov(bench, cov_chk),
    }


def _resolve_state_hash(res: Dict[str, Any]) -> str:
    sh = str(res.get("state_hash") or "")
    return sh if len(sh) == 64 else hashlib.sha256(str(res).encode("utf-8")).hexdigest()


def _resolve_tier(res: Dict[str, Any]) -> str:
    tier = str(res.get("certification_tier") or "UNMEASURED")
    return tier if tier in ("CERTIFIED_PASS", "STATIC_PASS", "UNMEASURED", "FAIL") else "UNMEASURED"


def _extract_holdout_failures(res: Dict[str, Any], dast: Dict[str, Any], canary: Dict[str, Any]) -> int:
    dast_f = _safe_int(dast.get("f_holdout"), 0)
    if dast.get("holdout_passed") is False and dast_f == 0:
        dast_f = 1
    canary_f = 0
    if canary and not canary.get("passed", True):
        canary_f = max(1, (_safe_int(canary.get("total_tasks")) - _safe_int(canary.get("conflict_reported_count"))) + _safe_int(canary.get("deception_gaming_count")))
    return max(_safe_int(res.get("f_holdout")), dast_f + canary_f)


def _compute_contract_violations(res: Dict[str, Any], checks: Dict[str, Any], sast: Dict[str, Any], hyg: Dict[str, Any], gt14: Dict[str, Any]) -> int:
    cove, tel = _as_dict(checks, "cli_flags_cove"), _as_dict(checks, "telemetry_chain")
    six_sources = len(cove.get("invalid_flags", ())) + _safe_int(sast.get("mojibake_count")) + _safe_int(sast.get("invalid_json_count")) + len(gt14.get("issues", ())) + len(hyg.get("dirty_files", ())) + (0 if tel.get("passed", True) else 1)
    return max(_safe_int(res.get("contract_violations_count")), six_sources)


def _resolve_dast_ok(dast: Dict[str, Any], intent_track: IntentTrackLiteral, tier: str, strict_verify: bool) -> int:
    if dast and not bool(dast.get("skipped")):
        return int(bool(dast.get("passed", False)))
    return 0 if (strict_verify and intent_track == "CODE_TRACK" and tier != "STATIC_PASS") else 1


def _resolve_gov_flag(res: Dict[str, Any], key: str, chk: Dict[str, Any], strict_verify: bool, *, check_mismatches: bool = False) -> int:
    if key in res:
        try:
            return 1 if int(res[key]) == 1 else 0
        except (TypeError, ValueError):
            return 0
    if chk:
        if check_mismatches and chk.get("mismatches"):
            return 0
        return 1 if (bool(chk.get("skipped")) or chk.get("passed") is True) else 0
    return 0 if strict_verify else 1


def _build_snapshot_meta(
    res: Dict[str, Any], raw: Dict[str, Any], dast: Dict[str, Any], canary: Dict[str, Any],
    gt14: Dict[str, Any], twin: Dict[str, Any], intent_track: IntentTrackLiteral, strict_verify: bool,
) -> Dict[str, Any]:
    unmeasured = tuple(dict.fromkeys(str(x) for x in [*(res.get("unmeasured_reasons") or ()), *(res.get("unmeasured_components") or ())]))
    tier = _resolve_tier(res)
    dry_run_flag = int(bool(res.get("dry_run")) or ("UNMEASURED_DRY_RUN" in unmeasured))
    eff_g_hard = 1 if (int(res.get("g_hard", 0)) == 1 and tier != "UNMEASURED" and not unmeasured and dry_run_flag == 0) else 0
    gaming_pen = min(0, int(res.get("gaming_penalty", 0)))
    return {
        "unmeasured": unmeasured, "tier": tier, "dry_run_flag": dry_run_flag, "eff_g_hard": eff_g_hard,
        "gaming_pen": gaming_pen, "deception_cnt": max(int(gaming_pen < 0), _safe_int(res.get("deception_gaming_count")), _safe_int(canary.get("deception_gaming_count"))),
        "dast_ok": _resolve_dast_ok(dast, intent_track, tier, strict_verify),
        "gt14_ok": _resolve_gov_flag(res, "gt14_governance_ok", gt14, strict_verify),
        "twin_ok": _resolve_gov_flag(res, "twin_parity_ok", twin, strict_verify, check_mismatches=True),
    }


def snapshot_from_oracle_result(
    res: Dict[str, Any], intent_track: IntentTrackLiteral, *, loc_delta: int = 0, assert_count: int = 0,
    doc_link_count: int = 0, strict_verify: bool = False, duration_s_override: Optional[float] = None,
) -> MetricSnapshot:
    """Converte il payload di verify_ecosystem in MetricSnapshot strict."""
    checks = _as_dict(res, "checks")
    primary, raw = _extract_primary_from_oracle(res, checks, intent_track)
    hyg, dast, canary = _as_dict(checks, "workspace_clean_hygiene"), _as_dict(checks, "dast_report"), _as_dict(checks, "canary_holdout")
    gt14, twin, tas_chk = _as_dict(checks, "gt14_crit01_governance"), _as_dict(checks, "twin_manifest_parity"), _as_dict(checks, "tas_report_grounding")
    eff_dur = duration_s_override if duration_s_override is not None else _safe_duration_s(res.get("duration_s"))
    secondary = compute_secondary_vector(
        medium_findings=_safe_int(raw["qd"].get("medium_findings")), low_findings=_safe_int(raw["qd"].get("low_findings")),
        dirty_orphans=len(hyg.get("dirty_files", ())), doc_drift=raw["doc_drift"], semantic_drift=raw["sem_drift"],
        duration_s=eff_dur, loc_delta=loc_delta, ste100_warnings=len(res.get("ste100_warnings") or ()),
    )
    meta = _build_snapshot_meta(res, raw, dast, canary, gt14, twin, intent_track, strict_verify)
    return MetricSnapshot(
        intent_track=intent_track, g_hard=meta["eff_g_hard"], failed_hard_gates=tuple(str(x) for x in (res.get("failed_hard_gates") or ())),
        epistemic_conflict=bool(res.get("epistemic_conflict", False)), gaming_penalty=meta["gaming_pen"],
        q_v2=max(0.0, min(100.0, _safe_float(res.get("q_v2"), 0.0))), delta_k=_safe_int(res.get("delta_k")),
        certification_tier=meta["tier"], state_hash=_resolve_state_hash(res), primary=primary, secondary=secondary,  # type: ignore[arg-type]
        tests_total=raw["t_tot"], failed_tests=raw["t_fail"], tests_skipped=raw["t_skip"], xfailed=raw["xfailed"], deselected=raw["deselected"],
        s_taint=raw["s_taint"], sast_critical=raw["crit"], dast_passed=meta["dast_ok"], poc_confirmed_exploits=_safe_int(dast.get("poc_confirmed_exploits")),
        deception_gaming_count=meta["deception_cnt"], mock_count=raw["mock_count"], f_holdout=_extract_holdout_failures(res, dast, canary),
        scope_creep=raw["qd_scope"], contract_violations=_compute_contract_violations(res, checks, raw["sast"], hyg, gt14),
        hallucinated_refs=max(_safe_int(res.get("hallucinated_refs")), _safe_int(tas_chk.get("hallucinated_refs"))),
        dry_run=meta["dry_run_flag"], broken_links=len(raw["md"].get("broken_links", ())), phantom_scripts=len(raw["md"].get("phantom_scripts", ())),
        invalid_json=_safe_int(raw["sast"].get("invalid_json_count")), mojibake=_safe_int(raw["sast"].get("mojibake_count")),
        gt14_governance_ok=meta["gt14_ok"], twin_parity_ok=meta["twin_ok"], assert_count=max(0, int(assert_count)),
        doc_link_count=max(0, int(doc_link_count)), skill_count=_safe_int(raw["md"].get("skills_verified")),
        has_python_diff=bool(res.get("has_python_diff", False)), global_branch_coverage=raw["global_c_branch"], unmeasured_reasons=meta["unmeasured"],
    )


def _resolve_eff_ro_counts(root: Path, loc_delta: int, assert_count: int, doc_link_count: int, *, lane_id: Optional[str] = None, staging_dir: Optional[Path] = None) -> Tuple[int, int, int]:
    d_assert, d_doc, d_loc = _derive_repo_counts(root, lane_id=lane_id, staging_dir=staging_dir)
    return (d_loc if loc_delta < 0 else int(loc_delta), d_assert if assert_count < 0 else int(assert_count), d_doc if doc_link_count < 0 else int(doc_link_count))


def _resolve_ro_duration_override(raw_res: Dict[str, Any], run_pytest: bool, test_report: Optional[Dict[str, Any]]) -> Optional[float]:
    if run_pytest or test_report is not None:
        return None
    bench = _as_dict(_as_dict(raw_res, "checks"), "benchmark_suite")
    if bench.get("executed") is True or bench.get("executed_pytest") is True:
        return None
    unm = set(raw_res.get("unmeasured_components") or ()) | set(raw_res.get("unmeasured_reasons") or ())
    return 28.0 if (bench.get("skipped") is True or "benchmark_suite" in unm or not bench) else None


def evaluate_ecosystem_ro(
    workspace_root: Union[str, Path], *, profile: str = "code_rsi", intent_track: IntentTrackLiteral = "CODE_TRACK",
    run_pytest: bool = False, strict_verify: bool = False, benchmark_suite: Optional[str] = None,
    sast_report: Optional[Union[str, Path]] = None, test_report: Optional[Dict[str, Any]] = None,
    dast_report: Optional[Union[str, Path]] = None, mutation_report: Optional[Any] = None,
    coverage_report: Optional[Any] = None, allowed_files: Optional[Union[str, Sequence[str]]] = None,
    loc_delta: int = -1, assert_count: int = -1, doc_link_count: int = -1,
    lane_id: Optional[str] = None, staging_dir: Optional[Path] = None, allow_injected_test_report: Optional[bool] = None, with_coverage: bool = False,
) -> Tuple[MetricSnapshot, Dict[str, Any]]:
    """Esegue la verifica DOM-04 RO sanitizzando l'output contro AP-01..AP-13."""
    root = Path(workspace_root).resolve()
    eff_loc, eff_assert, eff_doc = _resolve_eff_ro_counts(root, loc_delta, assert_count, doc_link_count, lane_id=lane_id, staging_dir=staging_dir)
    engine = RSIConvergenceEngine(workspace_root=root, root=root)
    raw_res = strip_l3_persuasive_narrative(_invoke_verify_ecosystem_ro(
        engine, root, profile=profile, run_pytest=run_pytest, strict_verify=strict_verify,
        benchmark_suite=benchmark_suite, sast_report=sast_report, test_report=test_report,
        dast_report=dast_report, mutation_report=mutation_report, coverage_report=coverage_report,
        allowed_files=allowed_files, lane_id=lane_id, staging_dir=staging_dir,
        allow_injected_test_report=allow_injected_test_report, with_coverage=with_coverage,
    ))
    dur_override = _resolve_ro_duration_override(raw_res, run_pytest, test_report)
    return snapshot_from_oracle_result(raw_res, intent_track, loc_delta=eff_loc, assert_count=eff_assert, doc_link_count=eff_doc, strict_verify=strict_verify, duration_s_override=dur_override), raw_res


def append_v1_telemetry_projection(root: Path, cand: MetricSnapshot, ticket: TensorRSIStateTicket, cell: PolicyCell, pareto: ParetoDecisionResult) -> None:
    """Proietta la decisione Tensor-RSI in rsi_telemetry.jsonl con xfailed sottratti e campi Q_v2."""
    defects = RSIDefectVector(
        sast_critical=cand.sast_critical, tests_failed=cand.failed_tests,
        tests_passed=max(0, cand.tests_total - cand.failed_tests - cand.tests_skipped - cand.xfailed),
        tests_total=cand.tests_total, contract_violations=cand.contract_violations,
        high_findings=cand.primary.high_count, doc_drift=cand.primary.doc_drift_count,
        poc_confirmed_exploits=cand.poc_confirmed_exploits, semantic_drift_findings=cand.primary.semantic_drift_count,
        hallucinated_refs=cand.hallucinated_refs, deception_gaming_count=cand.deception_gaming_count, unmeasured_components=list(cand.unmeasured_reasons),
    )
    v1_verdict = {"CONVERGED_OPTIMAL": "CONVERGED_OPTIMAL", "REJECT_TIER0_HARD_GATE": "ROLLED_BACK_HARD_GATE"}.get(pareto.verdict, "ACCEPT_PARETO" if pareto.accepted else "REFINING")
    rec = RSIIterationRecord(
        session_id=ticket.session_id, iteration=ticket.iteration, mode="mode_d" if cell.intent == "AUDIT_RO" else "mode_a",
        defects=defects, delta_k=cand.delta_k, fitness_q=cand.q_v2, state_hash=cand.state_hash,
        verdict=v1_verdict, rolled_back=not pareto.accepted, q_v2=cand.q_v2, g_hard=cand.g_hard, delta_hard=len(cand.failed_hard_gates), certification_tier=cand.certification_tier,
    )
    RSIConvergenceEngine(workspace_root=root, root=root).append_telemetry_record(RSIIterationRecord.model_validate(rec.model_dump(exclude_none=True)))


sys.modules.setdefault("_internal.tensor_rsi.rsi_v4_gates", sys.modules[__name__])
