# -*- coding: utf-8 -*-
"""Stage 2 Neuro-Symbolic L0 validator, Kahn DAG wave planner e TaskCapsuleV1 builder."""

from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

from _internal.nk_mission_hub.contracts import (
    ALLOWLISTED_ROLES,
    ALLOWLISTED_SKILLS,
    MAX_CAPSULE_SUMMARY_CHARS,
    DAGNodeV1,
    MissionBriefV1,
    TaskCapsuleV1,
)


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
