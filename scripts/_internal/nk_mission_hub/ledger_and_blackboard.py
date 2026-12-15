# -*- coding: utf-8 -*-
"""Dual-Ledger crittografico (HMAC-SHA256 + hash-chain), Mission Blackboard, stalli/cicli e budget."""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import time
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.io import atomic_write_bytes_strict
from _internal.nk_mission_hub.contracts import (
    BlackboardEntryV1, ContractValidationError, MIN_HMAC_KEY_BYTES, MissionBriefV1, ProgressEventV1,
    SecurityConfinementError, assert_no_reparse_chain, canonical_json_bytes,
    get_confined_base_dir, get_mission_hmac_key_dir, get_mission_hmac_key_path, load_or_create_key_atomic,  # noqa: F401
    sha256_hex, validate_confined_mission_path, validate_strict_mission_id,
)

HMAC_DOMAIN_PREFIX: bytes = b"nk-mission-v1:"
GENESIS_HASH: str = "0" * 64
_ALLOWED_TRANSITIONS: Dict[str, frozenset[str]] = {
    "": frozenset({"PENDING"}),
    "PENDING": frozenset({"PENDING", "IN_PROGRESS", "REPLANNED"}),
    "IN_PROGRESS": frozenset({"IN_PROGRESS", "VERIFIED_DONE", "FAILED", "REPLANNED"}),
    "FAILED": frozenset({"FAILED", "REPLANNED", "IN_PROGRESS"}),
    "REPLANNED": frozenset({"REPLANNED", "PENDING", "IN_PROGRESS"}),
    "VERIFIED_DONE": frozenset({"VERIFIED_DONE", "REPLANNED"}),
}


class LedgerTamperError(ValueError):
    """Errore fail-closed su manomissione HMAC, hash-chain o cross-mission swap."""


def compute_repo_hash12(repo_root: Union[str, Path]) -> str:
    """Calcola hash deterministico a 12 caratteri del percorso canonico repo_root."""
    return hashlib.sha256(os.path.normcase(os.path.realpath(str(repo_root))).encode("utf-8")).hexdigest()[:12]


def get_mission_base_dir() -> Path:
    """Restituisce %TEMP%/nk_mission_hub verificato contro EX-06 e reparse."""
    return get_confined_base_dir()


def resolve_mission_dir(repo_root: Union[str, Path], mission_id: str) -> Path:
    """Risolve %TEMP%/nk_mission_hub/<repo_hash12>/<mission_id>/ con confinement fail-closed."""
    safe_id = validate_strict_mission_id(mission_id)
    base = get_confined_base_dir()
    return validate_confined_mission_path(base, base / compute_repo_hash12(repo_root) / safe_id)


def get_runtime_hmac_key() -> bytes:
    """Recupera chiave HMAC (>=32B) da NK_MISSION_HMAC_KEY o keyfile atomico confinato."""
    env_key = os.environ.get("NK_MISSION_HMAC_KEY", "").strip()
    if env_key:
        raw = env_key.encode("utf-8")
        if len(raw) < MIN_HMAC_KEY_BYTES:
            raise SecurityConfinementError("NK_MISSION_HMAC_KEY must be >= 32 bytes")
        return raw
    key_path = get_mission_hmac_key_path()
    return load_or_create_key_atomic(key_path.parent, mission_lock, key_path=key_path)


def compute_domain_hmac(domain: str, payload_bytes: bytes, key: bytes, *, repo_hash12: str = "") -> str:
    """Calcola HMAC-SHA256 domain-separated con prefisso nk-mission-v1: e repo_hash12 opzionale."""
    tag = f"{domain}:{repo_hash12}:" if repo_hash12 else f"{domain}:"
    return hmac.new(key, HMAC_DOMAIN_PREFIX + tag.encode("ascii") + payload_bytes, hashlib.sha256).hexdigest()


def _flock_op(fd: int, unlock: bool) -> None:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN if unlock else (fcntl.LOCK_EX | fcntl.LOCK_NB))


@contextmanager
def mission_lock(lock_dir: Path, timeout_sec: float = 5.0) -> Iterator[None]:
    """Acquisisce un lock esclusivo Win32/POSIX verificando assenza reparse point."""
    assert_no_reparse_chain(lock_dir)
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / ".mission.lock"
    assert_no_reparse_chain(lock_path)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600)
    try:
        deadline = time.monotonic() + max(0.1, float(timeout_sec))
        while True:
            try:
                _flock_op(fd, unlock=False)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Mission lock timeout: {lock_path}") from exc
                time.sleep(0.02)
        try:
            if os.fstat(fd).st_size == 0:
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, b"\x00")
            yield
        finally:
            _flock_op(fd, unlock=True)
    finally:
        os.close(fd)


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    assert_no_reparse_chain(target)
    atomic_write_bytes_strict(target, data)


def _append_jsonl_line_atomic(path: Path, line_bytes: bytes) -> None:
    """Appende in O(1) una riga JSONL sotto mission_lock con fsync e guardia anti-reparse."""
    assert_no_reparse_chain(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = line_bytes if line_bytes.endswith(b"\n") else (line_bytes + b"\n")
    with open(path, "ab") as fh:
        view, written = memoryview(payload), 0
        while written < len(view):
            written += fh.write(view[written:])
        fh.flush()
        os.fsync(fh.fileno())


def _verify_event_record(
    raw_obj: Mapping[str, Any], expected_seq: int, expected_prev: str, expected_mission: str, key: bytes, repo_hash12: str = "",
) -> ProgressEventV1:
    try:
        ev = ProgressEventV1.from_dict(raw_obj)
    except (KeyError, TypeError, ValueError) as exc:
        raise LedgerTamperError(f"Malformed event record: {exc}") from exc
    if ev.mission_id != expected_mission:
        raise LedgerTamperError(f"Cross-mission event swap at seq {ev.seq}: {ev.mission_id!r} != {expected_mission!r}")
    if ev.seq != expected_seq or ev.prev_hash != expected_prev:
        raise LedgerTamperError(f"Chain/seq mismatch at seq {ev.seq} (expected {expected_seq})")
    if not hmac.compare_digest(ev.event_hash, sha256_hex(canonical_json_bytes(ev.core_dict()))):
        raise LedgerTamperError(f"Event hash tamper at seq {ev.seq}")
    signed = canonical_json_bytes({**ev.core_dict(), "event_hash": ev.event_hash})
    if not hmac.compare_digest(ev.hmac_sig, compute_domain_hmac("event", signed, key, repo_hash12=repo_hash12)):
        raise LedgerTamperError(f"Event HMAC tamper at seq {ev.seq}")
    return ev


def _iter_jsonl_objects(path: Path, label: str) -> List[Tuple[int, Mapping[str, Any]]]:
    assert_no_reparse_chain(path)
    if not path.is_file():
        return []
    out: List[Tuple[int, Mapping[str, Any]]] = []
    for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            raise LedgerTamperError(f"Empty/corrupted line at {label}:{idx}")
        try:
            out.append((idx, json.loads(line)))
        except json.JSONDecodeError as exc:
            raise LedgerTamperError(f"Invalid JSON in {label}:{idx}") from exc
    return out


def _load_events_unlocked(mission_dir: Path, key: bytes, expected_mission: str) -> List[ProgressEventV1]:
    events, expected_prev, repo_hash12 = [], GENESIS_HASH, mission_dir.parent.name
    for idx, raw_obj in _iter_jsonl_objects(mission_dir / "events.jsonl", "events.jsonl"):
        ev = _verify_event_record(raw_obj, idx, expected_prev, expected_mission, key, repo_hash12)
        events.append(ev)
        expected_prev = ev.event_hash
    return events


def _load_brief_unlocked(mission_dir: Path, key: bytes, expected_mission: str) -> MissionBriefV1:
    brief_path = mission_dir / "brief.json"
    assert_no_reparse_chain(brief_path)
    if not brief_path.is_file():
        raise FileNotFoundError(f"Mission brief not found: {brief_path}")
    try:
        envelope = json.loads(brief_path.read_text(encoding="utf-8"))
        brief_dict, sig = envelope["brief"], str(envelope["hmac_sig"])
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise LedgerTamperError(f"Malformed brief envelope: {exc}") from exc
    if not hmac.compare_digest(sig, compute_domain_hmac("brief", canonical_json_bytes(brief_dict), key, repo_hash12=mission_dir.parent.name)):
        raise LedgerTamperError("Mission brief HMAC verification failed")
    brief = MissionBriefV1.from_dict(brief_dict)
    if brief.mission_id != expected_mission:
        raise LedgerTamperError(f"Cross-mission brief swap: {brief.mission_id!r} != {expected_mission!r}")
    return brief


def reduce_mission_state(brief: MissionBriefV1, events: Sequence[ProgressEventV1]) -> Dict[str, Any]:
    """Riduce deterministicamente lo stato di tutti i nodi dalla catena eventi verificata."""
    nodes_state: Dict[str, Dict[str, Any]] = {
        n.node_id: {
            "node_id": n.node_id, "status": "PENDING", "depends_on": list(n.depends_on),
            "effort": n.effort, "attempts": 0, "prior_replans": 0, "last_error": "", "tokens": 0,
        }
        for n in brief.nodes
    }
    spent_tokens, stall_count, prior_replans = 0, 0, 0
    for ev in events:
        spent_tokens += max(0, int(ev.tokens_delta))
        stall_count += int(ev.event_type in ("STALL_DETECTED", "TARGETED_REPLAN", "ESCALATE_MODEL_PRO"))
        prior_replans += int(ev.event_type == "TARGETED_REPLAN")
        if ev.node_id in nodes_state:
            ns = nodes_state[ev.node_id]
            if ev.state_to not in _ALLOWED_TRANSITIONS.get(ns["status"], frozenset()):
                raise LedgerTamperError(f"Invalid transition for {ev.node_id}: {ns['status']} -> {ev.state_to}")
            ns["status"] = ev.state_to
            ns["tokens"] += max(0, int(ev.tokens_delta))
            ns["attempts"] += int(ev.event_type == "NODE_STARTED")
            ns["prior_replans"] += int(ev.event_type in ("TARGETED_REPLAN", "NODE_REPLANNED"))
            if ev.event_type == "ESCALATE_MODEL_PRO":
                ns["effort"] = "pro"
            if ev.error_sig:
                ns["last_error"] = ev.error_sig
    return {
        "schema_version": "v1", "mission_id": brief.mission_id, "effort_regime": brief.effort_regime,
        "max_tokens": brief.budget.max_tokens, "warn_ratio": brief.budget.warn_ratio,
        "spent_tokens": spent_tokens, "stall_count": stall_count,
        "prior_replans": prior_replans, "last_seq": events[-1].seq if events else 0,
        "last_event_hash": events[-1].event_hash if events else GENESIS_HASH, "nodes": nodes_state,
    }


def _write_state_envelope(mission_dir: Path, state: Dict[str, Any], key: bytes) -> Dict[str, Any]:
    envelope = {"state": state, "hmac_sig": compute_domain_hmac("state", canonical_json_bytes(state), key, repo_hash12=mission_dir.parent.name)}
    _atomic_write_bytes(mission_dir / "state.json", canonical_json_bytes(envelope) + b"\n")
    return state


def _write_events_and_state(mission_dir: Path, brief: MissionBriefV1, events: Sequence[ProgressEventV1], key: bytes) -> Dict[str, Any]:
    state = reduce_mission_state(brief, events)
    lines = "\n".join(json.dumps(ev.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False) for ev in events)
    _atomic_write_bytes(mission_dir / "events.jsonl", ((lines + "\n") if lines else "").encode("utf-8"))
    return _write_state_envelope(mission_dir, state, key)


def init_mission(repo_root: Union[str, Path], brief: MissionBriefV1) -> Dict[str, Any]:
    """Inizializza brief firmato, ledger genesis e stato iniziale in %TEMP%."""
    mission_dir, key = resolve_mission_dir(repo_root, brief.mission_id), get_runtime_hmac_key()
    with mission_lock(mission_dir):
        if (mission_dir / "brief.json").is_file():
            return reduce_mission_state(_load_brief_unlocked(mission_dir, key, brief.mission_id), _load_events_unlocked(mission_dir, key, brief.mission_id))
        brief_dict = brief.to_dict()
        brief_env = {"brief": brief_dict, "hmac_sig": compute_domain_hmac("brief", canonical_json_bytes(brief_dict), key, repo_hash12=mission_dir.parent.name)}
        _atomic_write_bytes(mission_dir / "brief.json", canonical_json_bytes(brief_env) + b"\n")
        return _write_events_and_state(mission_dir, brief, (), key)


def load_mission_brief(repo_root: Union[str, Path], mission_id: str) -> MissionBriefV1:
    """Carica e verifica HMAC e binding mission_id di brief.json in fail-closed."""
    mission_dir, key = resolve_mission_dir(repo_root, mission_id), get_runtime_hmac_key()
    with mission_lock(mission_dir):
        return _load_brief_unlocked(mission_dir, key, mission_id)


def load_verified_events(repo_root: Union[str, Path], mission_id: str) -> List[ProgressEventV1]:
    """Carica e verifica catena hash, HMAC e binding mission_id di events.jsonl."""
    mission_dir, key = resolve_mission_dir(repo_root, mission_id), get_runtime_hmac_key()
    with mission_lock(mission_dir):
        return _load_events_unlocked(mission_dir, key, mission_id)


def get_mission_state(repo_root: Union[str, Path], mission_id: str) -> Dict[str, Any]:
    """Verifica ledger e ricalcola lo stato deterministico della missione."""
    mission_dir, key = resolve_mission_dir(repo_root, mission_id), get_runtime_hmac_key()
    with mission_lock(mission_dir):
        return reduce_mission_state(_load_brief_unlocked(mission_dir, key, mission_id), _load_events_unlocked(mission_dir, key, mission_id))


def _assert_known_mission_node(state: Mapping[str, Any], node_id: str, mission_id: str) -> str:
    nodes_map = state["nodes"]
    if node_id not in nodes_map:
        raise ContractValidationError(f"Unknown node_id {node_id!r} for mission {mission_id!r}")
    return str(nodes_map[node_id]["status"])


def append_event(
    repo_root: Union[str, Path], mission_id: str, node_id: str, event_type: str, state_to: str,
    *, error_sig: str = "", tokens_delta: int = 0, detail: str = "",
) -> Tuple[ProgressEventV1, Dict[str, Any]]:
    """Appende un evento hash-chained + HMAC in O(1) al Dual-Ledger e aggiorna lo stato."""
    mission_dir, key = resolve_mission_dir(repo_root, mission_id), get_runtime_hmac_key()
    with mission_lock(mission_dir):
        brief, events = _load_brief_unlocked(mission_dir, key, mission_id), _load_events_unlocked(mission_dir, key, mission_id)
        state_from = _assert_known_mission_node(reduce_mission_state(brief, events), node_id, mission_id)
        draft = ProgressEventV1(
            seq=(events[-1].seq + 1) if events else 1, mission_id=brief.mission_id, node_id=node_id,
            event_type=event_type, state_from=state_from, state_to=state_to, error_sig=error_sig,
            tokens_delta=max(0, int(tokens_delta)), detail=detail, prev_hash=events[-1].event_hash if events else GENESIS_HASH,
        )
        ev_hash = sha256_hex(canonical_json_bytes(draft.core_dict()))
        sig = compute_domain_hmac("event", canonical_json_bytes({**draft.core_dict(), "event_hash": ev_hash}), key, repo_hash12=mission_dir.parent.name)
        signed_ev = ProgressEventV1(**{**draft.core_dict(), "event_hash": ev_hash, "hmac_sig": sig})
        next_state = reduce_mission_state(brief, [*events, signed_ev])
        _append_jsonl_line_atomic(mission_dir / "events.jsonl", canonical_json_bytes(signed_ev.to_dict()) + b"\n")
        return signed_ev, _write_state_envelope(mission_dir, next_state, key)


def _verify_board_entry(raw_obj: Mapping[str, Any], expected_seq: int, expected_prev: str, expected_mission: str, key: bytes, repo_hash12: str = "") -> BlackboardEntryV1:
    try:
        entry = BlackboardEntryV1.from_dict(raw_obj)
    except (KeyError, TypeError, ValueError) as exc:
        raise LedgerTamperError(f"Malformed board entry: {exc}") from exc
    if entry.mission_id != expected_mission or entry.seq != expected_seq or entry.prev_hash != expected_prev:
        raise LedgerTamperError(f"Board chain/mission mismatch at seq {entry.seq}")
    if not hmac.compare_digest(entry.entry_hash, sha256_hex(canonical_json_bytes(entry.core_dict()))):
        raise LedgerTamperError(f"Board entry_hash tamper at seq {entry.seq}")
    signed = canonical_json_bytes({**entry.core_dict(), "entry_hash": entry.entry_hash})
    if not hmac.compare_digest(entry.hmac_sig, compute_domain_hmac("board", signed, key, repo_hash12=repo_hash12)):
        raise LedgerTamperError(f"Board HMAC tamper at seq {entry.seq}")
    return entry


def _load_board_unlocked(mission_dir: Path, key: bytes, expected_mission: str) -> List[BlackboardEntryV1]:
    entries, expected_prev, repo_hash12 = [], GENESIS_HASH, mission_dir.parent.name
    for idx, raw_obj in _iter_jsonl_objects(mission_dir / "board.jsonl", "board.jsonl"):
        entry = _verify_board_entry(raw_obj, idx, expected_prev, expected_mission, key, repo_hash12)
        entries.append(entry)
        expected_prev = entry.entry_hash
    return entries


def publish_note(
    repo_root: Union[str, Path], mission_id: str, author: str, topic: str, message: str, refs: Sequence[str] = ()
) -> BlackboardEntryV1:
    """Pubblica una nota hash-chained e firmata HMAC in O(1) sulla Mission Blackboard."""
    safe_id = validate_strict_mission_id(mission_id)
    mission_dir, key = resolve_mission_dir(repo_root, safe_id), get_runtime_hmac_key()
    with mission_lock(mission_dir):
        entries = _load_board_unlocked(mission_dir, key, safe_id)
        draft = BlackboardEntryV1(
            seq=(entries[-1].seq + 1) if entries else 1, mission_id=safe_id,
            author=author, topic=topic, message=message, refs=tuple(refs),
            prev_hash=entries[-1].entry_hash if entries else GENESIS_HASH,
        )
        entry_hash = sha256_hex(canonical_json_bytes(draft.core_dict()))
        sig = compute_domain_hmac("board", canonical_json_bytes({**draft.core_dict(), "entry_hash": entry_hash}), key, repo_hash12=mission_dir.parent.name)
        signed = BlackboardEntryV1(**{**draft.core_dict(), "entry_hash": entry_hash, "hmac_sig": sig})
        _append_jsonl_line_atomic(mission_dir / "board.jsonl", canonical_json_bytes(signed.to_dict()) + b"\n")
        return signed


def read_board(
    repo_root: Union[str, Path], mission_id: str, *, since_seq: int = 0, topic: Optional[str] = None
) -> List[BlackboardEntryV1]:
    """Legge e verifica hash-chain, HMAC e binding della Mission Blackboard."""
    safe_id = validate_strict_mission_id(mission_id)
    mission_dir, key = resolve_mission_dir(repo_root, safe_id), get_runtime_hmac_key()
    with mission_lock(mission_dir):
        entries = _load_board_unlocked(mission_dir, key, safe_id)
    return [e for e in entries if e.seq > since_seq and (topic is None or e.topic == topic)]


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


def _select_stall_action_with_adr(prior_replans: int, osc_node: Optional[str], target_node: Optional[str], signals: Sequence[str]) -> str:
    for sig in signals:
        if "ADR-INVARIANT" in sig or "ADR_INVARIANT" in sig:
            return "ADR_AMENDMENT_REQUIRED"
    return _choose_stall_action(prior_replans, osc_node, target_node)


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
    action = _select_stall_action_with_adr(prior_replans, osc_node, target_node, signals)
    return {
        "stalled": True, "status": "STALL_DETECTED", "action": action,
        "recommended_action": action, "signals": signals,
        "target_node_id": target_node, "prior_replans": prior_replans,
    }


def _normalize_warn_ratio(warn_ratio: Any) -> float:
    if isinstance(warn_ratio, bool):
        return 0.80
    try:
        val = float(warn_ratio)
    except (TypeError, ValueError):
        return 0.80
    return val if (math.isfinite(val) and 0.0 < val < 1.0) else 0.80


def check_token_budget(spent: int, limit: int, *, warn_ratio: float = 0.80) -> Dict[str, Any]:
    """Valuta il consumo token rispetto alle soglie OK (<warn_ratio), WARN (>=warn_ratio), HALT (>=100%)."""
    safe_spent = max(0, int(spent))
    safe_limit = int(limit)
    eff_warn = _normalize_warn_ratio(warn_ratio)
    if safe_limit <= 0:
        return {"status": "HALT", "spent": safe_spent, "limit": safe_limit, "remaining": 0, "ratio": 1.0, "warn_ratio": eff_warn}
    ratio = safe_spent / safe_limit
    status = "HALT" if ratio >= 1.0 else ("WARN" if ratio >= eff_warn else "OK")
    return {
        "status": status, "spent": safe_spent, "limit": safe_limit,
        "remaining": max(0, safe_limit - safe_spent), "ratio": round(ratio, 4), "warn_ratio": eff_warn,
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
