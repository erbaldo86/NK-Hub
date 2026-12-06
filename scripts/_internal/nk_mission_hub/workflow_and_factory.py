# -*- coding: utf-8 -*-
"""Bridge deterministico verso .agents/workflows/nk_wave_dispatch.py e Factory NK-Dyn-*."""

from __future__ import annotations

from typing import Any, Dict, Mapping, Union

from _internal.nk_mission_hub.compiler_validator import (
    MissionValidationError,
    assert_valid_mission_brief,
    build_wave_capsules,
)
from _internal.nk_mission_hub.contracts import (
    WORKFLOW_LEAF_AGENTS,
    DynamicAgentSpecV1,
    MissionBriefV1,
    TaskCapsuleV1,
)
from _internal.nk_mission_hub.security_guards import validate_dynamic_spec_mapping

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
