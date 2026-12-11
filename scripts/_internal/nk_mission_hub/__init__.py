# -*- coding: utf-8 -*-
"""Sottosistema NK Mission Hub per orchestrazione multi-wave TIER_B, Kahn DAG planner e Workflow Bridge."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_mission_hub.contracts import (
    ALLOWLISTED_ROLES, ALLOWLISTED_SKILLS, BlackboardEntryV1, ContractValidationError,
    DAGNodeV1, DynamicAgentSpecV1, EFFORT_LEVELS, EFFORT_REGIMES, EVENT_TYPES,
    FORBIDDEN_DYNAMIC_TOOLS, MAX_CAPSULE_SUMMARY_CHARS, MissionBriefV1, MissionBudgetV1,
    NODE_STATES, ProgressEventV1, RECEIPT_STATUSES, SecurityConfinementError,
    TaskCapsuleV1, WORKFLOW_LEAF_AGENTS, WorkerReceiptV1, assert_no_reparse_chain,
    canonical_json_bytes, canonical_json_str, is_reparse_point, is_valid_dynamic_agent_name,
    sha256_hex, validate_cli_input_path, validate_dynamic_spec_mapping, validate_strict_mission_id,
)
from _internal.nk_mission_hub.ledger_and_blackboard import (
    LedgerTamperError, append_event, check_token_budget, compute_domain_hmac,
    compute_repo_hash12, compute_targeted_replan, detect_stall_or_cycle, get_mission_state,
    init_mission, load_mission_brief, load_verified_events, publish_note, read_board,
    reduce_mission_state, resolve_mission_dir,
)

__all__ = [
    "ALLOWLISTED_ROLES", "ALLOWLISTED_SKILLS", "BlackboardEntryV1", "ContractValidationError",
    "DAGNodeV1", "DynamicAgentSpecV1", "EFFORT_LEVELS", "EFFORT_REGIMES", "EVENT_TYPES",
    "FORBIDDEN_DYNAMIC_TOOLS", "LedgerTamperError", "MissionBriefV1", "MissionBudgetV1",
    "MissionValidationError", "NODE_STATES", "ProgressEventV1", "RECEIPT_STATUSES",
    "SecurityConfinementError", "TaskCapsuleV1", "WORKFLOW_LEAF_AGENTS", "WorkerReceiptV1",
    "append_event", "assert_no_reparse_chain", "assert_valid_mission_brief",
    "build_task_capsule", "build_wave_capsules", "canonical_json_bytes", "canonical_json_str",
    "check_token_budget", "compute_dag_waves", "compute_domain_hmac", "compute_repo_hash12",
    "compute_targeted_replan", "detect_stall_or_cycle", "emit_swarm_plan", "emit_teamwork_spec",
    "emit_wave_workflow_args", "get_mission_state", "init_mission", "is_reparse_point",
    "is_valid_dynamic_agent_name", "load_mission_brief", "load_verified_events",
    "publish_note", "read_board", "reduce_mission_state", "resolve_mission_dir",
    "run_mission_cli_args", "sha256_hex", "validate_cli_input_path",
    "validate_dynamic_agent_spec", "validate_mission_brief", "validate_strict_mission_id",
]


class MissionValidationError(ValueError):
    """Errore fail-closed durante la validazione strutturale di MissionBriefV1."""


def _has_invalid_segment(parts: Sequence[str]) -> bool:
    return not parts or any(p in (".", "..") or p.endswith((".", " ")) for p in parts)


def _normalize_rel_write_path(raw: str) -> Tuple[str, bool]:
    text = str(raw or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if not text or text.startswith("/") or ":" in text or "\x00" in text:
        return text, False
    parts = [p for p in text.split("/") if p]
    return (text, False) if _has_invalid_segment(parts) else ("/".join(parts), True)


def _paths_overlap(path_a: str, path_b: str) -> bool:
    a, b = path_a.casefold(), path_b.casefold()
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _build_dag_graph(
    nodes: Sequence[DAGNodeV1],
) -> Tuple[Dict[str, DAGNodeV1], Dict[str, int], Dict[str, List[str]], List[str]]:
    errors: List[str] = []
    by_id: Dict[str, DAGNodeV1] = {}
    for node in nodes:
        if node.node_id in by_id:
            errors.append(f"Duplicate node_id: {node.node_id}")
        by_id[node.node_id] = node

    in_deg: Dict[str, int] = {nid: 0 for nid in by_id}
    dependents: Dict[str, List[str]] = {nid: [] for nid in by_id}
    for node in nodes:
        seen_deps = set()
        for dep in node.depends_on:
            if dep not in by_id:
                errors.append(f"Node {node.node_id} depends on unknown node {dep}")
                continue
            if dep == node.node_id:
                errors.append(f"Node {node.node_id} has self-dependency")
                continue
            if dep not in seen_deps:
                seen_deps.add(dep)
                in_deg[node.node_id] += 1
                dependents[dep].append(node.node_id)
    return by_id, in_deg, dependents, errors


def compute_dag_waves(nodes: Sequence[DAGNodeV1]) -> List[List[DAGNodeV1]]:
    """Esegue ordinamento topologico di Kahn raggruppando i nodi per wave parallele."""
    by_id, in_deg, dependents, errors = _build_dag_graph(nodes)
    if errors:
        raise MissionValidationError("; ".join(errors))

    queue = sorted(nid for nid, deg in in_deg.items() if deg == 0)
    waves: List[List[DAGNodeV1]] = []
    processed = 0
    while queue:
        waves.append([by_id[nid] for nid in queue])
        processed += len(queue)
        next_queue: List[str] = []
        for nid in queue:
            for child in dependents[nid]:
                in_deg[child] -= 1
                if in_deg[child] == 0:
                    next_queue.append(child)
        queue = sorted(next_queue)

    if processed != len(by_id):
        raise MissionValidationError("Cycle detected in mission DAG")
    return waves


def _validate_node_fields(node: DAGNodeV1, errors: List[str]) -> None:
    if node.agent_role not in ALLOWLISTED_ROLES:
        errors.append(f"Node {node.node_id}: disallowed agent_role {node.agent_role!r}")
    if node.skill not in ALLOWLISTED_SKILLS:
        errors.append(f"Node {node.node_id}: disallowed or multi-value skill {node.skill!r}")
    if node.read_only and node.declared_write_set:
        errors.append(f"Node {node.node_id}: read_only node cannot declare write paths")
    for raw_p in node.declared_write_set:
        _, ok = _normalize_rel_write_path(raw_p)
        if not ok:
            errors.append(f"Node {node.node_id}: invalid write path {raw_p!r}")
    if len(node.summary) > MAX_CAPSULE_SUMMARY_CHARS:
        errors.append(f"Node {node.node_id}: summary exceeds {MAX_CAPSULE_SUMMARY_CHARS} chars")


def _validate_wave_disjoint_writes(
    wave_idx: int, wave: Sequence[DAGNodeV1], errors: List[str]
) -> None:
    claimed: List[Tuple[str, str]] = []
    for node in wave:
        for raw_p in node.declared_write_set:
            norm_p, ok = _normalize_rel_write_path(raw_p)
            if not ok:
                continue
            for prev_nid, prev_p in claimed:
                if prev_nid != node.node_id and _paths_overlap(norm_p, prev_p):
                    errors.append(
                        f"Wave {wave_idx}: write conflict on {norm_p!r} vs {prev_p!r} "
                        f"({node.node_id} vs {prev_nid})"
                    )
            claimed.append((node.node_id, norm_p))


def _validate_regime_limits(
    brief: MissionBriefV1, waves: Sequence[Sequence[DAGNodeV1]], errors: List[str]
) -> None:
    max_fan = max((len(w) for w in waves), default=0)
    if brief.effort_regime in ("R0", "R1"):
        allowed_fan = 1
    elif brief.effort_regime in ("R2", "R3", "R4"):
        allowed_fan = min(3, brief.budget.max_fanout)
    else:
        allowed_fan = 1
        errors.append(f"Unsupported effort_regime: {brief.effort_regime!r}")
    if max_fan > allowed_fan:
        errors.append(
            f"Wave fanout {max_fan} exceeds regime {brief.effort_regime} cap {allowed_fan}"
        )
    if len(waves) > brief.budget.max_waves:
        errors.append(f"Wave count {len(waves)} exceeds max_waves {brief.budget.max_waves}")
    if brief.effort_regime == "R0":
        if len(brief.nodes) > 1 or any(not n.read_only for n in brief.nodes):
            errors.append("Regime R0 requires single read_only node")


def validate_mission_brief(brief: MissionBriefV1) -> Dict[str, Any]:
    """Valida MissionBriefV1 su DAG Kahn, disgiunzione scritture, fanout e allowlist."""
    errors: List[str] = []
    for node in brief.nodes:
        _validate_node_fields(node, errors)

    waves: List[List[DAGNodeV1]] = []
    try:
        waves = compute_dag_waves(brief.nodes)
    except MissionValidationError as exc:
        errors.append(str(exc))

    if waves:
        _validate_regime_limits(brief, waves, errors)
        for idx, wave in enumerate(waves):
            _validate_wave_disjoint_writes(idx, wave, errors)

    wave_ids = [[n.node_id for n in w] for w in waves]
    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "waves": wave_ids,
        "wave_count": len(wave_ids),
        "max_fanout": max((len(w) for w in wave_ids), default=0),
        "effort_regime": brief.effort_regime,
    }


def assert_valid_mission_brief(brief: MissionBriefV1) -> List[List[DAGNodeV1]]:
    """Valida il brief in fail-closed e restituisce le wave topologiche."""
    report = validate_mission_brief(brief)
    if not report["valid"]:
        raise MissionValidationError("; ".join(report["errors"]))
    return compute_dag_waves(brief.nodes)


def _build_capsule_summary(brief: MissionBriefV1, node: DAGNodeV1) -> str:
    raw = node.summary or f"[{brief.mission_id}/{node.node_id}] {node.title} | Goal: {brief.goal}"
    if len(raw) <= MAX_CAPSULE_SUMMARY_CHARS:
        return raw
    return raw[: MAX_CAPSULE_SUMMARY_CHARS - 3].rstrip() + "..."


def build_task_capsule(
    brief: MissionBriefV1,
    node: DAGNodeV1,
    wave_idx: int,
    *,
    spent_tokens: int = 0,
) -> TaskCapsuleV1:
    """Costruisce TaskCapsuleV1 a singola skill e summary < 1800 caratteri."""
    lane = node.lane_id or f"{brief.mission_id}_{node.node_id}"
    remaining = max(0, int(brief.budget.max_tokens) - max(0, int(spent_tokens)))
    return TaskCapsuleV1(
        mission_id=brief.mission_id,
        node_id=node.node_id,
        wave_idx=wave_idx,
        agent_role=node.agent_role,
        skill=node.skill,
        lane_id=lane,
        read_only=node.read_only,
        declared_write_set=node.declared_write_set,
        effort=node.effort,
        summary=_build_capsule_summary(brief, node),
        acceptance_criteria=node.acceptance_criteria,
        budget_remaining=remaining,
    )


def build_wave_capsules(
    brief: MissionBriefV1, wave_idx: int, *, spent_tokens: int = 0
) -> List[TaskCapsuleV1]:
    """Valida il brief e genera le capsule per la wave richiesta."""
    waves = assert_valid_mission_brief(brief)
    if wave_idx < 0 or wave_idx >= len(waves):
        raise MissionValidationError(
            f"wave_idx {wave_idx} out of range [0, {max(0, len(waves) - 1)}]"
        )
    return [
        build_task_capsule(brief, node, wave_idx, spent_tokens=spent_tokens)
        for node in waves[wave_idx]
    ]


WORKFLOW_SCRIPT_REL: str = ".agents/workflows/nk_wave_dispatch.py"
_WORKFLOW_MODELS = frozenset({"inherit", "flash_lite", "flash", "pro"})
_DEFAULT_RECEIPT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {"type": "string"},
        "lane_id": {"type": "string"},
        "files_touched": {"type": "array", "items": {"type": "string"}},
        "checks_passed": {"type": "array", "items": {"type": "string"}},
        "residual_risks": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": ["status", "summary"],
}


def _build_task_prompt(cap: TaskCapsuleV1) -> str:
    criteria = "; ".join(cap.acceptance_criteria) if cap.acceptance_criteria else "verify_all_checks"
    write_scope = "read-only" if cap.read_only else f"write_set={list(cap.declared_write_set)}"
    return f"[{cap.mission_id}/{cap.node_id}] skill={cap.skill} lane={cap.lane_id} {write_scope} :: {cap.summary} | criteria={criteria}"


def _capsule_to_task_spec(
    cap: TaskCapsuleV1, wave_id: str, idx: int, *, include_schema: bool = True
) -> Dict[str, Any]:
    if cap.agent_role not in WORKFLOW_LEAF_AGENTS:
        raise MissionValidationError(
            f"Node {cap.node_id}: role {cap.agent_role!r} is not an allowed workflow leaf agent"
        )
    model = cap.effort if cap.effort in _WORKFLOW_MODELS else "inherit"
    spec: Dict[str, Any] = {
        "type_name": cap.agent_role,
        "prompt": _build_task_prompt(cap),
        "role": f"{wave_id}:{cap.agent_role}:{idx}",
        "model": model,
        "node_id": cap.node_id,
        "workspace": "inherit",
        "lane_id": cap.lane_id,
        "skill": cap.skill,
        "read_only": cap.read_only,
        "declared_write_set": list(cap.declared_write_set),
        "capsule": cap.to_dict(),
    }
    if include_schema:
        spec["schema"] = dict(_DEFAULT_RECEIPT_SCHEMA)
    return spec


def emit_wave_workflow_args(
    brief: MissionBriefV1, wave_idx: int, *, spent_tokens: int = 0
) -> Dict[str, Any]:
    """Emette gli argomenti strict per nk_wave_dispatch.py (workspace='inherit', tasks<=3)."""
    capsules = build_wave_capsules(brief, wave_idx, spent_tokens=spent_tokens)
    if len(capsules) > 3:
        raise MissionValidationError(f"Wave {wave_idx} exceeds max 3 tasks ({len(capsules)})")
    wave_id = f"wave-{wave_idx}"
    tasks = [_capsule_to_task_spec(cap, wave_id, idx) for idx, cap in enumerate(capsules, start=1)]
    return {
        "workflow_script": WORKFLOW_SCRIPT_REL,
        "workspace": "inherit",
        "mission_id": brief.mission_id,
        "wave_id": wave_id,
        "wave_idx": wave_idx,
        "tasks": tasks,
    }


def emit_swarm_plan(
    brief: MissionBriefV1, wave_idx: int, *, spent_tokens: int = 0
) -> Dict[str, Any]:
    """Emette specifiche governate /swarm per una wave (workspace='inherit', max_writers <= 3)."""
    capsules = build_wave_capsules(brief, wave_idx, spent_tokens=spent_tokens)
    writers = sum(1 for cap in capsules if not cap.read_only)
    if writers > 3:
        raise MissionValidationError(f"Wave {wave_idx} exceeds max 3 writers ({writers})")
    wave_id = f"wave-{wave_idx}"
    workers = [
        _capsule_to_task_spec(cap, wave_id, idx, include_schema=False)
        for idx, cap in enumerate(capsules, start=1)
    ]
    return {
        "action": "add",
        "workspace": "inherit",
        "mission_id": brief.mission_id,
        "wave_id": wave_id,
        "wave_idx": wave_idx,
        "max_writers": 3,
        "writer_count": writers,
        "workers": workers,
        "capsules": [cap.to_dict() for cap in capsules],
    }


def emit_teamwork_spec(brief: MissionBriefV1, *, spent_tokens: int = 0) -> Dict[str, Any]:
    """Emette specifica governata /teamwork con skip_interview=True e workspace='inherit'."""
    waves = assert_valid_mission_brief(brief)
    remaining = max(0, int(brief.budget.max_tokens) - max(0, int(spent_tokens)))
    return {
        "type_name": "teamwork",
        "skip_interview": True,
        "prompt": f"[skip-interview] [{brief.mission_id}] {brief.goal} | waves={len(waves)} | budget_remaining={remaining}",
        "workspace": "inherit",
        "mission_id": brief.mission_id,
        "effort_regime": brief.effort_regime,
        "budget_remaining": remaining,
        "wave_count": len(waves),
    }


def validate_dynamic_agent_spec(
    spec: Union[DynamicAgentSpecV1, Mapping[str, Any]],
) -> Dict[str, Any]:
    """Valida DynamicAgentSpecV1 fail-closed su nome, flag snake/camel/PascalCase e tool vietati."""
    raw_map: Mapping[str, Any] = spec.to_dict() if isinstance(spec, DynamicAgentSpecV1) else spec
    errors = validate_dynamic_spec_mapping(raw_map)
    normalized_dict: Dict[str, Any]
    if errors:
        normalized_dict = dict(raw_map)
    else:
        obj = spec if isinstance(spec, DynamicAgentSpecV1) else DynamicAgentSpecV1.from_dict(raw_map)
        if obj.EnableMCPTools is not False or obj.EnableSubagentTools is not False:
            errors.append("EnableMCPTools and EnableSubagentTools must be strictly False")
        normalized_dict = obj.to_dict()
    return {
        "valid": len(errors) == 0,
        "name": str(raw_map.get("name", "")).strip(),
        "errors": errors,
        "spec": normalized_dict,
    }


_RECEIPT_EVENT_MAP: Dict[str, str] = {"VERIFIED_DONE": "NODE_VERIFIED", "FAILED": "NODE_FAILED", "IN_PROGRESS": "NODE_PROGRESS"}


def _load_input_payload(raw_input: Optional[str]) -> Dict[str, Any]:
    if not raw_input or not raw_input.strip():
        return {}
    text = raw_input.strip()
    if text.startswith("{"):
        obj = json.loads(text)
    else:
        path = validate_cli_input_path(Path(text))
        if not path.is_file():
            raise FileNotFoundError(f"Input JSON file not found: {path}")
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError("--input JSON must be an object")
    return obj


def _coerce_brief(payload: Dict[str, Any], repo_root: Path, mission_id: str) -> MissionBriefV1:
    data = dict(payload.get("brief", payload))
    if mission_id and not data.get("mission_id"):
        data["mission_id"] = mission_id
    if not data.get("repo_root"):
        data["repo_root"] = str(repo_root)
    return MissionBriefV1.from_dict(data)


def _select_active_wave_idx(brief: MissionBriefV1, state: Dict[str, Any], explicit_idx: Any) -> int:
    if explicit_idx is not None:
        return int(explicit_idx)
    nodes_state = state.get("nodes", {})
    for idx, wave in enumerate(compute_dag_waves(brief.nodes)):
        if any(nodes_state.get(n.node_id, {}).get("status") != "VERIFIED_DONE" for n in wave):
            return idx
    return 0


def _handle_validate(args: Any, repo_root: Path) -> Dict[str, Any]:
    brief = _coerce_brief(_load_input_payload(args.input), repo_root, args.mission_id)
    report = validate_mission_brief(brief)
    return {"action": "validate", "passed": report["valid"], "mission_id": brief.mission_id, **report}


def _handle_dispatch(args: Any, repo_root: Path) -> Dict[str, Any]:
    payload = _load_input_payload(args.input)
    if payload:
        brief = _coerce_brief(payload, repo_root, args.mission_id)
        if not (val := validate_mission_brief(brief))["valid"]:
            return {"action": "dispatch", "passed": False, "mission_id": brief.mission_id, **val}
        state = init_mission(repo_root, brief)
    else:
        brief, state = load_mission_brief(repo_root, args.mission_id), get_mission_state(repo_root, args.mission_id)
    wave_idx = _select_active_wave_idx(brief, state, payload.get("wave_idx"))
    emitted: List[Dict[str, Any]] = []
    for cap in build_wave_capsules(brief, wave_idx, spent_tokens=state["spent_tokens"]):
        node_info = state["nodes"][cap.node_id]
        if node_info["status"] in ("PENDING", "REPLANNED"):
            _, state = append_event(repo_root, brief.mission_id, cap.node_id, "NODE_STARTED", "IN_PROGRESS", detail=f"wave:{wave_idx};lane:{cap.lane_id}")
        cap_d = cap.to_dict()
        if node_info.get("effort") == "pro":
            cap_d["effort"] = "pro"
        emitted.append(cap_d)
    publish_note(repo_root, brief.mission_id, args.lane_id or "coordinator", "dispatch", f"Dispatched wave {wave_idx} ({len(emitted)} capsules)", refs=[c["node_id"] for c in emitted])
    return {"action": "dispatch", "passed": True, "mission_id": brief.mission_id, "lane_id": args.lane_id, "wave_idx": wave_idx, "mission_dir": str(resolve_mission_dir(repo_root, brief.mission_id)), "budget": check_token_budget(state["spent_tokens"], state["max_tokens"]), "capsules": emitted, "state": state}


def _handle_record(args: Any, repo_root: Path) -> Dict[str, Any]:
    payload = _load_input_payload(args.input)
    mid = args.mission_id or str(payload.get("mission_id", ""))
    if "topic" in payload and "message" in payload and "node_id" not in payload:
        note = publish_note(repo_root, mid, str(payload.get("author", args.lane_id or "coordinator")), str(payload["topic"]), str(payload["message"]), refs=payload.get("refs", ()))
        return {"action": "record", "passed": True, "mission_id": mid, "note": note.to_dict(), "state": get_mission_state(repo_root, mid)}
    rec_d = {**payload, "mission_id": payload.get("mission_id") or mid, **({"lane_id": args.lane_id} if (args.lane_id and not payload.get("lane_id")) else {})}
    rec = WorkerReceiptV1.from_dict(rec_d)
    ev, state = append_event(repo_root, rec.mission_id, rec.node_id, _RECEIPT_EVENT_MAP[rec.status], rec.status, error_sig=rec.error_sig, tokens_delta=rec.tokens_used, detail=rec.summary)
    publish_note(repo_root, rec.mission_id, rec.lane_id or rec.node_id, f"receipt:{rec.status}", rec.summary or rec.status, refs=rec.files_touched)
    return {"action": "record", "passed": True, "mission_id": rec.mission_id, "event": ev.to_dict(), "budget": check_token_budget(state["spent_tokens"], state["max_tokens"]), "state": state}


def _persist_stall_and_replan(repo_root: Path, mission_id: str, state: Dict[str, Any], stall: Dict[str, Any], replan: Optional[Dict[str, Any]], target_nid: str) -> Dict[str, Any]:
    if stall["stalled"]:
        anchor = target_nid if target_nid in state["nodes"] else next(iter(state["nodes"]))
        _, state = append_event(repo_root, mission_id, anchor, "STALL_DETECTED", state["nodes"][anchor]["status"], error_sig=",".join(stall["signals"]), detail=stall["action"])
    if replan is not None:
        _, state = append_event(repo_root, mission_id, target_nid, "TARGETED_REPLAN", state["nodes"][target_nid]["status"], detail=",".join(replan["rewound_nodes"]))
        if stall.get("action") == "ESCALATE_MODEL_PRO":
            _, state = append_event(repo_root, mission_id, target_nid, "ESCALATE_MODEL_PRO", state["nodes"][target_nid]["status"], detail="effort:pro")
        for nid in replan["rewound_nodes"]:
            _, state = append_event(repo_root, mission_id, nid, "NODE_REPLANNED", "REPLANNED", detail=f"replan:{target_nid}")
    return state


def _handle_stall_check(args: Any, repo_root: Path) -> Dict[str, Any]:
    payload = _load_input_payload(args.input)
    mid = args.mission_id or str(payload.get("mission_id", ""))
    stall = detect_stall_or_cycle(load_verified_events(repo_root, mid), window=int(payload.get("window", 3)))
    state = get_mission_state(repo_root, mid)
    target_nid = str(payload.get("failed_node_id") or stall.get("target_node_id") or "")
    replan = compute_targeted_replan(state, target_nid) if (target_nid in state["nodes"] and (stall["stalled"] or bool(payload.get("failed_node_id")))) else None
    if bool(payload.get("persist", True)) and (stall["stalled"] or replan is not None):
        state = _persist_stall_and_replan(repo_root, mid, state, stall, replan, target_nid)
    return {"action": "stall-check", "passed": True, "mission_id": mid, "stall": stall, "budget": check_token_budget(state["spent_tokens"], state["max_tokens"]), "replan": replan, "state": state}


def _handle_emit_workflow(args: Any, repo_root: Path) -> Dict[str, Any]:
    payload = _load_input_payload(args.input)
    if "nodes" in payload or "brief" in payload:
        brief, spent = _coerce_brief(payload, repo_root, args.mission_id), 0
    else:
        brief, spent = load_mission_brief(repo_root, args.mission_id), get_mission_state(repo_root, args.mission_id)["spent_tokens"]
    return {"action": "emit-workflow", "passed": True, "mission_id": brief.mission_id, "workflow": emit_wave_workflow_args(brief, int(payload.get("wave_idx", 0)), spent_tokens=spent)}


def _handle_factory_spec(args: Any, _repo_root: Path) -> Dict[str, Any]:
    res = validate_dynamic_agent_spec(_load_input_payload(args.input))
    return {"action": "factory-spec", "passed": res["valid"], **res}


_ACTION_HANDLERS = {"validate": _handle_validate, "dispatch": _handle_dispatch, "record": _handle_record, "stall-check": _handle_stall_check, "emit-workflow": _handle_emit_workflow, "factory-spec": _handle_factory_spec}


def run_mission_cli_args(args: Any) -> int:
    """Esegue un'azione NK Mission Hub (--mission) ricevendo il Namespace parsato."""
    from types import SimpleNamespace

    raw_rr = getattr(args, "repo_root", None)
    eff_root = Path(raw_rr if (raw_rr and raw_rr != ".") else (getattr(args, "root", None) or ".")).resolve()
    eff_args = SimpleNamespace(
        action=args.action, repo_root=str(eff_root),
        lane_id=getattr(args, "lane_id", None) or "w2_mission_hub",
        mission_id=getattr(args, "mission_id", None) or "",
        input=getattr(args, "input", None) or "", json=bool(getattr(args, "json", False)),
    )
    try:
        if eff_args.mission_id:
            validate_strict_mission_id(eff_args.mission_id)
        result = _ACTION_HANDLERS[eff_args.action](eff_args, eff_root)
    except (ContractValidationError, MissionValidationError, LedgerTamperError, SecurityConfinementError, FileNotFoundError, ValueError, KeyError, TimeoutError, json.JSONDecodeError) as exc:
        result = {"action": eff_args.action, "passed": False, "error": str(exc), "error_type": type(exc).__name__}
    if eff_args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        err_txt = result.get("error", "invalid")
        status_txt = "OK" if result.get("passed") else f"FAIL ({err_txt})"
        print(f"[NK-MISSION-HUB] action={eff_args.action} status={status_txt}")
    return 0 if result.get("passed") else 1
