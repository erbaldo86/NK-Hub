# -*- coding: utf-8 -*-
"""Rilevazione stalli/cicli Magentic-One, budget token e replanning mirato."""

from __future__ import annotations

from collections import deque
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

from _internal.nk_mission_hub.contracts import ProgressEventV1

EventLike = Union[ProgressEventV1, Mapping[str, Any]]
_META_EVENT_TYPES = frozenset({"STALL_DETECTED", "TARGETED_REPLAN", "ESCALATE_MODEL_PRO", "NODE_REPLANNED"})


def _normalize_event(ev: EventLike) -> Dict[str, Any]:
    if isinstance(ev, ProgressEventV1):
        return ev.to_dict()
    return {
        "node_id": str(ev.get("node_id", "")),
        "event_type": str(ev.get("event_type", "")),
        "state_to": str(ev.get("state_to", "")),
        "error_sig": str(ev.get("error_sig", "")),
        "detail": str(ev.get("detail", "")),
    }


def _group_events_by_node(events: Sequence[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    by_node: Dict[str, List[Dict[str, Any]]] = {}
    for ev in events:
        nid = ev["node_id"]
        if nid:
            by_node.setdefault(nid, []).append(ev)
    return by_node


def _slice_after_last_verified(events: Sequence[Dict[str, Any]]) -> Sequence[Dict[str, Any]]:
    last_verified_idx = -1
    for idx, ev in enumerate(events):
        if ev["state_to"] == "VERIFIED_DONE" or ev["event_type"] in ("NODE_VERIFIED", "TARGETED_REPLAN", "NODE_REPLANNED"):
            last_verified_idx = idx
    return events[last_verified_idx + 1:]


def _node_repeated_failure_sig(n_evs: Sequence[Dict[str, Any]], win: int) -> Optional[str]:
    recent = _slice_after_last_verified(n_evs)
    failures = [e for e in recent if e["state_to"] == "FAILED" or e["event_type"] == "NODE_FAILED"]
    if len(failures) < win:
        return None
    sigs = {e["error_sig"].strip() for e in failures[-win:]}
    if len(sigs) != 1:
        return None
    sig = next(iter(sigs))
    return sig or None


def _find_repeated_failure_sig(events: Sequence[Dict[str, Any]], win: int) -> Optional[Tuple[str, str]]:
    for nid, n_evs in sorted(_group_events_by_node(events).items()):
        if (sig := _node_repeated_failure_sig(n_evs, win)) is not None:
            return sig, nid
    return None


def _is_initial_wave_start(ev: Dict[str, Any], started_nodes: Set[str]) -> bool:
    if ev["event_type"] != "NODE_STARTED":
        return False
    nid = ev["node_id"]
    if nid in started_nodes:
        return False
    started_nodes.add(nid)
    return True


def _is_active_non_initial_step(ev: Dict[str, Any], started_nodes: Set[str]) -> bool:
    ev_type = ev["event_type"]
    if ev_type in _META_EVENT_TYPES:
        if ev_type in ("NODE_REPLANNED", "TARGETED_REPLAN"):
            started_nodes.discard(ev["node_id"])
        return False
    return not _is_initial_wave_start(ev, started_nodes)


def _node_has_non_progressing_tail(n_evs: Sequence[Dict[str, Any]], win: int) -> bool:
    started_nodes: Set[str] = set()
    active_steps = [ev for ev in n_evs if _is_active_non_initial_step(ev, started_nodes)]
    if len(active_steps) < win:
        return False
    return not any(e["state_to"] == "VERIFIED_DONE" or e["event_type"] == "NODE_VERIFIED" for e in active_steps[-win:])


def _has_non_progressing_tail(events: Sequence[Dict[str, Any]], win: int) -> Optional[str]:
    return next((nid for nid, n_evs in sorted(_group_events_by_node(events).items()) if _node_has_non_progressing_tail(n_evs, win)), None)


def _find_oscillating_node(events: Sequence[Dict[str, Any]], win: int) -> Optional[str]:
    by_node: Dict[str, List[str]] = {}
    for ev in events:
        nid, st = ev["node_id"], ev["state_to"]
        if nid and st and ev["event_type"] not in _META_EVENT_TYPES:
            by_node.setdefault(nid, []).append(st)
    min_len = max(3, win)
    for nid, states in sorted(by_node.items()):
        if len(states) < min_len:
            continue
        tail = states[-min_len:]
        if len(set(tail)) == 2 and all(tail[i] != tail[i + 1] for i in range(len(tail) - 1)):
            return nid
    return None


def _count_prior_replans(events: Sequence[Dict[str, Any]], target_node: Optional[str]) -> int:
    count = 0
    for ev in events:
        if ev["event_type"] in ("TARGETED_REPLAN", "NODE_REPLANNED"):
            if not target_node or not ev["node_id"] or ev["node_id"] == target_node:
                count += 1
    return count


def _choose_stall_action(prior_replans: int, osc_node: Optional[str], target_node: Optional[str]) -> str:
    if prior_replans >= 1 or osc_node is not None:
        return "ESCALATE_MODEL_PRO"
    return "TARGETED_REPLAN" if target_node is not None else "STALL_DETECTED"


def detect_stall_or_cycle(
    events: Sequence[EventLike], window: int = 3
) -> Dict[str, Any]:
    """Rileva errori ripetuti, loop non progressivi e stati oscillanti ignorando avvii wave freschi."""
    win = max(2, int(window))
    node_events = [e for e in (_normalize_event(ev) for ev in events) if e["node_id"]]
    signals: List[str] = []
    target_node: Optional[str] = None

    if (rep := _find_repeated_failure_sig(node_events, win)) is not None:
        signals.append(f"REPEATED_FAILURE_SIG:{rep[0]}")
        target_node = rep[1]
    if (non_prog_nid := _has_non_progressing_tail(node_events, win)) is not None:
        signals.append(f"NON_PROGRESSING_{win}_STEPS")
        target_node = target_node or non_prog_nid
    if (osc_node := _find_oscillating_node(node_events, win)) is not None:
        signals.append(f"OSCILLATING_STATE:{osc_node}")
        target_node = osc_node

    if not signals:
        return {
            "stalled": False, "status": "OK", "action": "CONTINUE",
            "recommended_action": "CONTINUE", "signals": [], "target_node_id": None,
        }
    prior_replans = _count_prior_replans(node_events, target_node)
    action = _choose_stall_action(prior_replans, osc_node, target_node)
    return {
        "stalled": True, "status": "STALL_DETECTED", "action": action,
        "recommended_action": action, "signals": signals,
        "target_node_id": target_node, "prior_replans": prior_replans,
    }


def check_token_budget(spent: int, limit: int) -> Dict[str, Any]:
    """Valuta il consumo token rispetto alle soglie OK (<80%), WARN (>=80%), HALT (>=100%)."""
    safe_spent = max(0, int(spent))
    safe_limit = int(limit)
    if safe_limit <= 0:
        return {"status": "HALT", "spent": safe_spent, "limit": safe_limit, "remaining": 0, "ratio": 1.0}
    ratio = safe_spent / safe_limit
    status = "HALT" if ratio >= 1.0 else ("WARN" if ratio >= 0.80 else "OK")
    return {
        "status": status, "spent": safe_spent, "limit": safe_limit,
        "remaining": max(0, safe_limit - safe_spent), "ratio": round(ratio, 4),
    }


def _collect_downstream_nodes(
    nodes_map: Mapping[str, Mapping[str, Any]], failed_node_id: str
) -> Set[str]:
    children: Dict[str, List[str]] = {nid: [] for nid in nodes_map}
    for nid, info in nodes_map.items():
        for dep in info.get("depends_on", ()):
            if dep in children:
                children[dep].append(nid)
    affected: Set[str] = set()
    queue: deque[str] = deque([failed_node_id])
    while queue:
        cur = queue.popleft()
        if cur in affected:
            continue
        affected.add(cur)
        for child in children.get(cur, ()):
            if child not in affected:
                queue.append(child)
    return affected


def compute_targeted_replan(
    state: Mapping[str, Any], failed_node_id: str
) -> Dict[str, Any]:
    """Riavvolge solo il nodo fallito e i suoi dipendenti non completati preservando VERIFIED_DONE."""
    nodes_map = state.get("nodes", {})
    if failed_node_id not in nodes_map:
        raise KeyError(f"Unknown failed_node_id: {failed_node_id}")

    affected = _collect_downstream_nodes(nodes_map, failed_node_id)
    rewound: List[str] = []
    preserved: List[str] = []
    updated_nodes: Dict[str, Dict[str, Any]] = {}

    for nid, info in nodes_map.items():
        copy_info = dict(info)
        cur_status = str(copy_info.get("status", "PENDING"))
        if nid == failed_node_id or (nid in affected and cur_status != "VERIFIED_DONE"):
            copy_info["status"] = "REPLANNED"
            rewound.append(nid)
        elif cur_status == "VERIFIED_DONE":
            preserved.append(nid)
        updated_nodes[nid] = copy_info

    return {
        "failed_node_id": failed_node_id,
        "rewound_nodes": sorted(rewound),
        "preserved_nodes": sorted(preserved),
        "updated_nodes": updated_nodes,
    }
