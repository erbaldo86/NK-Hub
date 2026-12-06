# -*- coding: utf-8 -*-
"""Scheduler a onde parallele basato su DAG di Kahn e graph-coloring per write-set M4."""

from __future__ import annotations

from typing import Collection, Dict, List, Optional, Sequence, Set, Tuple
from pydantic import BaseModel, ConfigDict, Field

from _internal.nk_common.lane_paths import validate_lane_id
from _internal.nk_common.paths import strip_rel_dot_prefix
from schemas.dual_ledgers_models import TaskDAGNode

WriteKey = Tuple[str, str]


class WaveTaskAssignment(BaseModel):
    """Assegnazione di un task ad una wave parallela con write-set normalizzato."""

    model_config = ConfigDict(strict=True, extra="forbid")

    task_id: str = Field(description="Identificatore univoco del task")
    target_agent: str = Field(default="NK-Builder-Agent", description="Agente target assegnato al task")
    lane_id: Optional[str] = Field(default=None, description="Lane assegnata al writer o esplicita")
    target_repo_root: str = Field(default="", description="Root repository target normalizzata")
    declared_write_set: List[str] = Field(default_factory=list, description="Percorsi relativi dichiarati in scrittura")
    is_read_only: bool = Field(default=False, description="True se il nodo non dichiara scritture")


class ParallelWave(BaseModel):
    """Singola ondata di esecuzione parallela disgiunta."""

    model_config = ConfigDict(strict=True, extra="forbid")

    wave_index: int = Field(ge=0, description="Indice ordinale dell'ondata")
    tasks: List[WaveTaskAssignment] = Field(default_factory=list, description="Task pianificati nell'ondata")


class ParallelWavePlan(BaseModel):
    """Piano completo a ondate del DAG senza conflitti di scrittura."""

    model_config = ConfigDict(strict=True, extra="forbid")

    waves: List[ParallelWave] = Field(default_factory=list, description="Sequenza ordinata delle ondate")
    total_tasks: int = Field(ge=0, description="Numero totale dei task nel piano")
    max_lanes: int = Field(ge=1, description="Limite massimo di lane writer per ondata")
    halted_reason: Optional[str] = Field(default=None, description="Motivo halt deterministico pre-wave")


def _norm_repo_key(raw: Optional[str]) -> str:
    return (raw or "").strip().replace("\\", "/").rstrip("/").casefold()


def _norm_rel_key(raw: str) -> str:
    return strip_rel_dot_prefix(raw).casefold()


def _node_write_keys(node: TaskDAGNode) -> Set[WriteKey]:
    repo_k = _norm_repo_key(node.target_repo_root)
    return {(repo_k, rk) for item in node.declared_write_set if (rk := _norm_rel_key(item))}


def _paths_overlap(a: str, b: str) -> bool:
    na, nb = a.rstrip("/"), b.rstrip("/")
    return na == nb or na.startswith(nb + "/") or nb.startswith(na + "/")


def _write_keys_overlap(w_keys: Set[WriteKey], used_writes: Set[WriteKey]) -> bool:
    return any(r1 == r2 and _paths_overlap(p1, p2) for r1, p1 in w_keys for r2, p2 in used_writes)


def _validate_dag_topology(nodes: Sequence[TaskDAGNode]) -> Tuple[Dict[str, TaskDAGNode], Dict[str, List[str]], Dict[str, int]]:
    """Valida unicita ID, esistenza genitori e aciclicita tramite Kahn."""
    node_map: Dict[str, TaskDAGNode] = {}
    for node in nodes:
        if node.task_id in node_map:
            raise ValueError(f"Duplicate task_id in DAG: {node.task_id}")
        node_map[node.task_id] = node

    adj: Dict[str, List[str]] = {tid: [] for tid in node_map}
    in_deg: Dict[str, int] = {tid: 0 for tid in node_map}
    for tid, node in node_map.items():
        seen_parents: Set[str] = set()
        for pid in node.parent_ids:
            if pid not in node_map:
                raise ValueError(f"Missing parent task_id {pid!r} for task {tid!r}")
            if pid not in seen_parents:
                adj[pid].append(tid)
                in_deg[tid] += 1
                seen_parents.add(pid)

    check_deg = dict(in_deg)
    queue = [tid for tid, deg in check_deg.items() if deg == 0]
    visited = 0
    while queue:
        curr = queue.pop(0)
        visited += 1
        for child in adj[curr]:
            check_deg[child] -= 1
            if check_deg[child] == 0:
                queue.append(child)
    if visited != len(node_map):
        raise ValueError("DAG cycle detected during Kahn wave scheduling")
    return node_map, adj, in_deg


def _resolve_lane_for_task(
    node: TaskDAGNode, prefix: str, wave_idx: int, slot_idx: int, is_ro: bool, used_lanes: Set[str],
) -> Tuple[Optional[str], int, bool]:
    """Risolve lane_id evitando collisioni con used_lanes; restituisce (lane_val, next_slot_idx, collided)."""
    if node.lane_id is not None:
        explicit_lane = validate_lane_id(node.lane_id)
        if explicit_lane in used_lanes:
            return None, slot_idx, True
        used_lanes.add(explicit_lane)
        return explicit_lane, slot_idx, False
    if is_ro:
        return None, slot_idx, False
    clean_p = validate_lane_id(prefix)[:24]
    while True:
        cand = validate_lane_id(f"{clean_p}_{wave_idx}_{slot_idx}")
        slot_idx += 1
        if cand not in used_lanes:
            used_lanes.add(cand)
            return cand, slot_idx, False


def _should_defer_task(
    is_ro: bool, ro_slots: int, max_ro_per_wave: Optional[int],
    writer_slots: int, max_lanes: int, w_keys: Set[WriteKey], used_writes: Set[WriteKey],
) -> bool:
    if is_ro:
        return max_ro_per_wave is not None and ro_slots >= max_ro_per_wave
    return writer_slots >= max_lanes or _write_keys_overlap(w_keys, used_writes)


def _init_used_lanes(blocked_lanes: Collection[str]) -> Set[str]:
    return {validate_lane_id(lid) for lid in blocked_lanes if lid}


def _try_pack_node(
    node: TaskDAGNode, prefix: str, wave_idx: int, slot_idx: int, ro_slots: int, max_ro_per_wave: Optional[int],
    writer_slots: int, max_lanes: int, used_writes: Set[WriteKey], used_lanes: Set[str],
) -> Tuple[Optional[WaveTaskAssignment], int, bool]:
    w_keys = _node_write_keys(node)
    is_ro = len(w_keys) == 0
    if _should_defer_task(is_ro, ro_slots, max_ro_per_wave, writer_slots, max_lanes, w_keys, used_writes):
        return None, slot_idx, False
    lane_val, slot_idx, collided = _resolve_lane_for_task(node, prefix, wave_idx, slot_idx, is_ro, used_lanes)
    if collided:
        return None, slot_idx, False
    if not is_ro:
        used_writes.update(w_keys)
    return WaveTaskAssignment(
        task_id=node.task_id, target_agent=node.target_agent, lane_id=lane_val,
        target_repo_root=_norm_repo_key(node.target_repo_root),
        declared_write_set=sorted({rk for _repo, rk in w_keys}), is_read_only=is_ro,
    ), slot_idx, is_ro


def _pack_ready_batch(
    ready_ids: Sequence[str],
    node_map: Dict[str, TaskDAGNode],
    blocked_writes: Set[WriteKey],
    *,
    wave_idx: int,
    max_lanes: int,
    prefix: str,
    max_ro_per_wave: Optional[int] = None,
    blocked_lanes: Collection[str] = (),
) -> Tuple[List[WaveTaskAssignment], List[str]]:
    """Impacchetta in ordine deterministico i task ready disgiunti fino a max_lanes writer."""
    assigned: List[WaveTaskAssignment] = []
    deferred: List[str] = []
    used_writes, used_lanes = set(blocked_writes), _init_used_lanes(blocked_lanes)
    writer_slots, ro_slots, slot_idx = 0, 0, 0

    for tid in sorted(ready_ids):
        item, slot_idx, is_ro = _try_pack_node(
            node_map[tid], prefix, wave_idx, slot_idx, ro_slots, max_ro_per_wave, writer_slots, max_lanes, used_writes, used_lanes,
        )
        if item is None:
            deferred.append(tid)
            continue
        assigned.append(item)
        ro_slots += int(is_ro)
        writer_slots += int(not is_ro)
    return assigned, deferred


def _validate_wave_limits(max_lanes: int, max_ro_per_wave: Optional[int]) -> Optional[int]:
    if int(max_lanes) < 1:
        raise ValueError(f"max_lanes must be >= 1, got {max_lanes}")
    if max_ro_per_wave is None:
        return None
    if int(max_ro_per_wave) < 1:
        raise ValueError(f"max_ro_per_wave must be >= 1, got {max_ro_per_wave}")
    return int(max_ro_per_wave)


def _collect_running_blocks(
    node_map: Dict[str, TaskDAGNode], run_set: Set[str],
) -> Tuple[Set[WriteKey], Set[str], int, int]:
    blocked_writes: Set[WriteKey] = set()
    blocked_lanes: Set[str] = set()
    running_writers, running_ro = 0, 0
    for r_id in run_set:
        if r_id not in node_map:
            continue
        r_node = node_map[r_id]
        r_writes = _node_write_keys(r_node)
        if r_writes:
            blocked_writes.update(r_writes)
            running_writers += 1
        else:
            running_ro += 1
        if r_node.lane_id is not None:
            blocked_lanes.add(validate_lane_id(r_node.lane_id))
    return blocked_writes, blocked_lanes, running_writers, running_ro


def compute_parallel_waves(
    nodes: Sequence[TaskDAGNode],
    *,
    parent_lane_prefix: str = "w",
    max_lanes: int = 8,
    max_ro_per_wave: Optional[int] = None,
    acs_zone: Optional[str] = None,
) -> ParallelWavePlan:
    """Calcola la sequenza di ondate parallele Kahn disgiunte per write-set e multi-repo."""
    if str(acs_zone or "").strip().upper() == "Z3":
        return ParallelWavePlan(
            waves=[], total_tasks=len(nodes), max_lanes=max(1, int(max_lanes)), halted_reason="HALT_Z3_HANDOFF"
        )
    ro_cap = _validate_wave_limits(max_lanes, max_ro_per_wave)
    norm_prefix = validate_lane_id(parent_lane_prefix)
    node_map, adj, in_deg = _validate_dag_topology(nodes)

    ready = sorted(tid for tid, deg in in_deg.items() if deg == 0)
    waves: List[ParallelWave] = []
    wave_idx = 0
    while ready:
        wave_tasks, deferred = _pack_ready_batch(
            ready, node_map, set(), wave_idx=wave_idx, max_lanes=int(max_lanes),
            prefix=norm_prefix, max_ro_per_wave=ro_cap,
        )
        if not wave_tasks:
            raise ValueError("Unable to pack any ready task within max_lanes constraint")
        waves.append(ParallelWave(wave_index=wave_idx, tasks=wave_tasks))
        next_ready = list(deferred)
        for item in wave_tasks:
            for child in adj[item.task_id]:
                in_deg[child] -= 1
                if in_deg[child] == 0:
                    next_ready.append(child)
        ready = sorted(next_ready)
        wave_idx += 1

    return ParallelWavePlan(waves=waves, total_tasks=len(node_map), max_lanes=int(max_lanes))


def get_ready_wave(
    nodes: Sequence[TaskDAGNode],
    completed_ids: Collection[str],
    running_ids: Collection[str],
    *,
    max_lanes: int = 4,
    parent_lane_prefix: str = "w",
    max_ro_per_wave: Optional[int] = None,
    acs_zone: Optional[str] = None,
) -> ParallelWave:
    """Restituisce la prossima ondata eseguibile escludendo conflitti e capacita dei task running."""
    if str(acs_zone or "").strip().upper() == "Z3":
        return ParallelWave(wave_index=0, tasks=[])
    ro_cap = _validate_wave_limits(max_lanes, max_ro_per_wave)
    norm_prefix = validate_lane_id(parent_lane_prefix)
    node_map, _adj, _deg = _validate_dag_topology(nodes)
    done_set, run_set = set(completed_ids), set(running_ids)
    blocked_writes, blocked_lanes, running_writers, running_ro = _collect_running_blocks(node_map, run_set)
    rem_lanes = max(0, int(max_lanes) - running_writers)
    rem_ro = None if ro_cap is None else max(0, ro_cap - running_ro)

    ready = [
        tid
        for tid, node in node_map.items()
        if tid not in done_set and tid not in run_set and all(pid in done_set for pid in node.parent_ids)
    ]
    tasks, _deferred = _pack_ready_batch(
        ready, node_map, blocked_writes, wave_idx=0, max_lanes=rem_lanes,
        prefix=norm_prefix, max_ro_per_wave=rem_ro, blocked_lanes=blocked_lanes,
    )
    return ParallelWave(wave_index=0, tasks=tasks)
