# -*- coding: utf-8 -*-
"""Scheduler a onde parallele DAG Kahn, graph-coloring e predittore pre-flight conflitti M4."""

from __future__ import annotations

import ast, json, os, time
from pathlib import Path
from typing import Any, Collection, Dict, List, Literal, Mapping, Optional, Sequence, Set, Tuple, Union
from pydantic import BaseModel, ConfigDict, Field

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.lane_leases import list_active_leases
from _internal.nk_common.lane_registry import list_active_lanes
from _internal.nk_common.paths import normalize_rel_posix, strip_rel_dot_prefix, validate_lane_id
from schemas import TaskDAGNode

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
    ready_ids: Sequence[str], node_map: Dict[str, TaskDAGNode], blocked_writes: Set[WriteKey], *,
    wave_idx: int, max_lanes: int, prefix: str, max_ro_per_wave: Optional[int] = None, blocked_lanes: Collection[str] = (),
) -> Tuple[List[WaveTaskAssignment], List[str]]:
    """Impacchetta in ordine deterministico i task ready disgiunti fino a max_lanes writer."""
    assigned: List[WaveTaskAssignment] = []
    deferred: List[str] = []
    used_writes, used_lanes = set(blocked_writes), _init_used_lanes(blocked_lanes)
    writer_slots, ro_slots, slot_idx = 0, 0, 0
    for tid in sorted(ready_ids):
        item, slot_idx, is_ro = _try_pack_node(node_map[tid], prefix, wave_idx, slot_idx, ro_slots, max_ro_per_wave, writer_slots, max_lanes, used_writes, used_lanes)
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

def _collect_running_blocks(node_map: Dict[str, TaskDAGNode], run_set: Set[str]) -> Tuple[Set[WriteKey], Set[str], int, int]:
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
    nodes: Sequence[TaskDAGNode], *, parent_lane_prefix: str = "w", max_lanes: int = 8,
    max_ro_per_wave: Optional[int] = None, acs_zone: Optional[str] = None,
) -> ParallelWavePlan:
    """Calcola la sequenza di ondate parallele Kahn disgiunte per write-set e multi-repo."""
    if str(acs_zone or "").strip().upper() == "Z3":
        return ParallelWavePlan(waves=[], total_tasks=len(nodes), max_lanes=max(1, int(max_lanes)), halted_reason="HALT_Z3_HANDOFF")
    ro_cap = _validate_wave_limits(max_lanes, max_ro_per_wave)
    norm_prefix = validate_lane_id(parent_lane_prefix)
    node_map, adj, in_deg = _validate_dag_topology(nodes)
    ready = sorted(tid for tid, deg in in_deg.items() if deg == 0)
    waves: List[ParallelWave] = []
    wave_idx = 0
    while ready:
        wave_tasks, deferred = _pack_ready_batch(ready, node_map, set(), wave_idx=wave_idx, max_lanes=int(max_lanes), prefix=norm_prefix, max_ro_per_wave=ro_cap)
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
    nodes: Sequence[TaskDAGNode], completed_ids: Collection[str], running_ids: Collection[str], *,
    max_lanes: int = 4, parent_lane_prefix: str = "w", max_ro_per_wave: Optional[int] = None, acs_zone: Optional[str] = None,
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
    ready = [tid for tid, node in node_map.items() if tid not in done_set and tid not in run_set and all(pid in done_set for pid in node.parent_ids)]
    tasks, _deferred = _pack_ready_batch(ready, node_map, blocked_writes, wave_idx=0, max_lanes=rem_lanes, prefix=norm_prefix, max_ro_per_wave=rem_ro, blocked_lanes=blocked_lanes)
    return ParallelWave(wave_index=0, tasks=tasks)

ConflictSeverity = Literal["DISJOINT", "SEMANTIC_COUPLED", "HARD_CONFLICT"]

class ConflictPredictionReport(BaseModel):
    """Esito read-only del predittore pre-flight su write-set e accoppiamenti AST."""

    model_config = ConfigDict(strict=True, extra="forbid")

    severity: ConflictSeverity = Field(description="Livello massimo di conflitto rilevato")
    hard_conflicts: List[Dict[str, Any]] = Field(default_factory=list, description="Sovrapposizioni fisiche dei percorsi")
    semantic_couplings: List[Dict[str, Any]] = Field(default_factory=list, description="Accoppiamenti import/simboli AST")
    active_lanes_checked: List[str] = Field(default_factory=list, description="Lane attive ispezionate")
    active_leases_count: int = Field(default=0, ge=0, description="Numero di lease runtime attive")
    duration_ms: float = Field(default=0.0, ge=0.0, description="Durata analisi in millisecondi")

def _norm_rel(raw: str) -> str:
    return normalize_rel_posix(raw, casefold=True)

def extract_python_imported_targets(source_code: str, *, file_rel: str = "") -> Dict[str, Any]:
    """Estrae moduli importati e simboli definiti via AST senza esecuzione."""
    from _internal.ast_guard_validator.signature_collector import SignatureCollector

    try:
        tree = ast.parse(source_code)
    except SyntaxError as exc:
        return {"file_rel": file_rel, "imported_modules": [], "imported_names": [], "defined_symbols": [], "parse_error": str(exc)}
    collector = SignatureCollector()
    collector.skip_unparse = True
    collector.visit(tree)
    imported_modules: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name.casefold() for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module.casefold())
    defined_syms = set(collector.signatures.keys()) | set(collector.classes) | set(collector.defined_globals)
    return {
        "file_rel": file_rel,
        "imported_modules": sorted(imported_modules),
        "imported_names": sorted(n.casefold() for n in collector.imported_names),
        "defined_symbols": sorted(s.casefold() for s in defined_syms),
        "parse_error": "",
    }

def _collect_lane_files(root: Path, lane_id: str, rec: Mapping[str, Any]) -> Tuple[Set[str], Dict[str, Path]]:
    """Raccoglie i percorsi dichiarati e i file reali staged della lane."""
    rel_map: Dict[str, Path] = {}
    declared: Set[str] = set()
    for raw in rec.get("declared_write_set") or ():
        if (norm := _norm_rel(str(raw))):
            declared.add(norm)
            cand = root / norm
            if cand.is_file() and not is_reparse_entry(cand):
                rel_map[norm] = cand
    lane_dir = root / ".staging" / "lanes" / lane_id
    if lane_dir.is_dir() and not is_reparse_entry(lane_dir):
        for w_root, dirs, files in os.walk(lane_dir, followlinks=False):
            w_p = Path(w_root)
            dirs[:] = [d for d in dirs if not is_reparse_entry(w_p / d)]
            for fn in files:
                if fn in (".gitkeep", ".deleted_files.json"):
                    continue
                fp = w_p / fn
                if is_reparse_entry(fp):
                    continue
                norm = fp.relative_to(lane_dir).as_posix().casefold()
                declared.add(norm)
                rel_map[norm] = fp
    return declared, rel_map

def _module_tokens_for_rel(rel_posix: str) -> Set[str]:
    parts = [p for p in rel_posix.removesuffix(".py").replace("/", ".").split(".") if p and p != "__init__"]
    tokens: Set[str] = {".".join(parts[idx:]) for idx in range(len(parts))}
    if parts:
        tokens.add(parts[-1])
    return tokens

def _inspect_py_ast(fp: Path, rel_posix: str) -> Optional[Dict[str, Any]]:
    if not rel_posix.endswith(".py") or not fp.is_file() or is_reparse_entry(fp):
        return None
    try:
        src = fp.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    meta = extract_python_imported_targets(src, file_rel=rel_posix)
    meta["module_tokens"] = _module_tokens_for_rel(rel_posix)
    return meta

def _check_semantic_pair(cand_meta: Dict[str, Any], lane_meta: Dict[str, Any], lane_id: str) -> Optional[Dict[str, Any]]:
    c_mods, l_mods = set(cand_meta["imported_modules"]), set(lane_meta["imported_modules"])
    c_toks, l_toks = set(cand_meta["module_tokens"]), set(lane_meta["module_tokens"])
    c_defs, l_defs = set(cand_meta["defined_symbols"]), set(lane_meta["defined_symbols"])
    c_imps, l_imps = set(cand_meta["imported_names"]), set(lane_meta["imported_names"])
    reason = ""
    if c_mods & l_toks:
        reason = f"candidate_imports_lane_module:{sorted(c_mods & l_toks)[0]}"
    elif l_mods & c_toks:
        reason = f"lane_imports_candidate_module:{sorted(l_mods & c_toks)[0]}"
    elif (c_imps & l_defs) and any(m.endswith(t) for m in c_mods for t in l_toks):
        reason = "symbol_contract_dependency"
    elif (l_imps & c_defs) and any(m.endswith(t) for m in l_mods for t in c_toks):
        reason = "reverse_symbol_dependency"
    if not reason:
        return None
    return {"lane_id": lane_id, "candidate_file": cand_meta["file_rel"], "lane_file": lane_meta["file_rel"], "reason": reason}

def _analyze_single_lane(root: Path, norm_lid: str, rec: Mapping[str, Any], cand_set: Set[str], cand_ast_cache: Dict[str, Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """Analizza conflitti fisici e semantici AST tra candidate_write_set e una singola lane attiva."""
    lane_rels, lane_files = _collect_lane_files(root, norm_lid, rec)
    overlap = sorted(cand_set & lane_rels)
    if overlap:
        return {"lane_id": norm_lid, "overlapping_paths": overlap}, []
    couplings: List[Dict[str, Any]] = []
    for l_rel, l_fp in sorted(lane_files.items()):
        if (l_meta := _inspect_py_ast(l_fp, l_rel)) is None:
            continue
        for c_meta in cand_ast_cache.values():
            if (coupling := _check_semantic_pair(c_meta, l_meta, norm_lid)) is not None:
                couplings.append(coupling)
    return None, couplings

def predict_lane_conflicts(
    repo_root: Union[str, Path], candidate_write_set: Sequence[str], *,
    exclude_lane_id: Optional[str] = None, active_lanes_override: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> ConflictPredictionReport:
    """Predice conflitti fisici e accoppiamenti AST in sola lettura rispetto alle lane attive."""
    t0, root = time.perf_counter(), Path(repo_root).resolve()
    excl = validate_lane_id(exclude_lane_id) if exclude_lane_id else None
    cand_set = {norm for raw in candidate_write_set if (norm := _norm_rel(str(raw)))}
    lanes_map = dict(active_lanes_override) if active_lanes_override is not None else list_active_lanes(root)
    leases = list_active_leases(root, prune_dead=False)
    checked, hard_conflicts, semantic_couplings, cand_ast_cache = [], [], [], {}
    for rel in sorted(cand_set):
        if (meta := _inspect_py_ast(root / rel, rel)) is not None:
            cand_ast_cache[rel] = meta
    for raw_lid, rec in sorted(lanes_map.items()):
        norm_lid = validate_lane_id(raw_lid)
        if excl is not None and norm_lid == excl:
            continue
        checked.append(norm_lid)
        hard, couplings = _analyze_single_lane(root, norm_lid, rec, cand_set, cand_ast_cache)
        if hard is not None:
            hard_conflicts.append(hard)
        else:
            semantic_couplings.extend(couplings)
    severity: ConflictSeverity = "HARD_CONFLICT" if hard_conflicts else ("SEMANTIC_COUPLED" if semantic_couplings else "DISJOINT")
    return ConflictPredictionReport(
        severity=severity, hard_conflicts=hard_conflicts, semantic_couplings=semantic_couplings,
        active_lanes_checked=checked, active_leases_count=len(leases), duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
    )

def _load_plans_payload(plans_json: Optional[str], root: Path) -> Any:
    if plans_json is None or not str(plans_json).strip():
        return None
    raw = str(plans_json).strip()
    if raw.startswith(("{", "[")):
        return json.loads(raw)
    cand = Path(raw)
    cand = (root / cand) if (not cand.is_absolute() and (root / cand).is_file()) else cand
    return json.loads(cand.read_text(encoding="utf-8-sig"))

def _discover_staged_lanes_write_sets(root: Path) -> Dict[str, List[str]]:
    write_sets = {lid: list(rec.get("declared_write_set") or ()) for lid, rec in list_active_lanes(root, redact_owner=True).items()}
    lanes_root = root / ".staging" / "lanes"
    if not lanes_root.is_dir() or is_reparse_entry(lanes_root):
        return write_sets
    for entry in sorted(lanes_root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or is_reparse_entry(entry):
            continue
        try:
            lid = validate_lane_id(entry.name)
        except ValueError:
            continue
        rels = [fp.relative_to(entry).as_posix() for fp in entry.rglob("*") if fp.is_file() and not is_reparse_entry(fp) and fp.name not in (".gitkeep", ".deleted_files.json") and "__pycache__" not in fp.parts]
        write_sets[lid] = sorted(set(write_sets.get(lid, ())) | set(rels))
    return write_sets

def _scan_lane_map_conflicts(root: Path, lane_map: Dict[str, Any], predict_fn: Any) -> Dict[str, Any]:
    override = {lid: {"declared_write_set": list(ws)} for lid, ws in lane_map.items() if isinstance(ws, (list, tuple, set))}
    if not override:
        return {"status": "PASS", "mode": "conflicts", **predict_fn(root, ()).model_dump()}
    hard_all, sem_all, checked, leases_n = [], [], [], 0
    for lid, rec in sorted(override.items()):
        rep = predict_fn(root, rec["declared_write_set"], exclude_lane_id=lid, active_lanes_override=override)
        checked.append(lid)
        leases_n = max(leases_n, rep.active_leases_count)
        hard_all.extend({"source_lane": lid, **h} for h in rep.hard_conflicts)
        sem_all.extend({"source_lane": lid, **s} for s in rep.semantic_couplings)
    sev = "HARD_CONFLICT" if hard_all else ("SEMANTIC_COUPLED" if sem_all else "DISJOINT")
    return {"status": "FAIL" if sev == "HARD_CONFLICT" else "PASS", "mode": "conflicts", "severity": sev, "hard_conflicts": hard_all, "semantic_couplings": sem_all, "active_lanes_checked": checked, "active_leases_count": leases_n}

def _run_conflicts_mode(root: Path, parsed: Any) -> Dict[str, Any]:
    if isinstance(parsed, dict) and "candidate_write_set" in parsed:
        rep = predict_lane_conflicts(root, parsed["candidate_write_set"], exclude_lane_id=parsed.get("exclude_lane_id"), active_lanes_override=parsed.get("active_lanes_override"))
        return {"status": "FAIL" if rep.severity == "HARD_CONFLICT" else "PASS", "mode": "conflicts", **rep.model_dump()}
    if isinstance(parsed, list) and all(isinstance(x, str) for x in parsed):
        rep = predict_lane_conflicts(root, parsed)
        return {"status": "FAIL" if rep.severity == "HARD_CONFLICT" else "PASS", "mode": "conflicts", **rep.model_dump()}
    return _scan_lane_map_conflicts(root, parsed if isinstance(parsed, dict) else _discover_staged_lanes_write_sets(root), predict_lane_conflicts)

def _extract_wave_kwargs(parsed: Any) -> Dict[str, Any]:
    if not isinstance(parsed, dict):
        return {}
    kw: Dict[str, Any] = {}
    for k in ("max_lanes", "max_ro_per_wave"):
        if k in parsed and parsed[k] is not None:
            kw[k] = int(parsed[k])
    for k in ("parent_lane_prefix", "acs_zone"):
        if k in parsed and parsed[k] is not None:
            kw[k] = str(parsed[k])
    return kw

def _run_waves_mode(root: Path, parsed: Any) -> Dict[str, Any]:
    items = parsed.get("tasks", parsed.get("nodes", [])) if isinstance(parsed, dict) else parsed
    if items is None:
        items = [{"task_id": lid, "action": "lane_task", "target_agent": "NK-Builder-Agent", "lane_id": lid, "declared_write_set": ws, "target_repo_root": str(root)} for lid, ws in sorted(_discover_staged_lanes_write_sets(root).items())]
    nodes = [
        TaskDAGNode.model_validate(it) if ("node_hash" in it and "payload_hash" in it) else TaskDAGNode.create(
            it["task_id"], str(it.get("action") or "edit"), str(it.get("target_agent") or "NK-Builder-Agent"),
            parent_ids=it.get("parent_ids") or (), lane_id=it.get("lane_id"),
            declared_write_set=it.get("declared_write_set") or (), target_repo_root=it.get("target_repo_root"),
        ) for it in items
    ]
    return {"status": "PASS", "mode": "waves", **compute_parallel_waves(nodes, **_extract_wave_kwargs(parsed)).model_dump()}

def run_preflight_conflicts_or_waves(mode: str, root: Path, plans_json: Optional[str] = None) -> Dict[str, Any]:
    """Esegue preflight conflicts o waves da plans_json o da .staging/lanes/*."""
    parsed = _load_plans_payload(plans_json, root)
    if mode == "conflicts":
        return _run_conflicts_mode(root, parsed)
    if mode == "waves":
        return _run_waves_mode(root, parsed)
    raise ValueError(f"Modalita preflight non valida: {mode!r}")
