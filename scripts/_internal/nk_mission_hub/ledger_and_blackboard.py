# -*- coding: utf-8 -*-
"""Dual-Ledger crittografico (HMAC-SHA256 + hash-chain) e Mission Blackboard in %TEMP%."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import time
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.io import atomic_write_bytes_strict
from _internal.nk_mission_hub.contracts import (
    BlackboardEntryV1, MissionBriefV1, ProgressEventV1, canonical_json_bytes, sha256_hex,
)
from _internal.nk_mission_hub.security_guards import (
    MIN_HMAC_KEY_BYTES, SecurityConfinementError, assert_no_reparse_chain, get_confined_base_dir,
    get_mission_hmac_key_dir, load_or_create_key_atomic, validate_confined_mission_path, validate_strict_mission_id,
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
    return load_or_create_key_atomic(get_mission_hmac_key_dir(), mission_lock)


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
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"\x00")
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
        "max_tokens": brief.budget.max_tokens, "spent_tokens": spent_tokens, "stall_count": stall_count,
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


def append_event(
    repo_root: Union[str, Path], mission_id: str, node_id: str, event_type: str, state_to: str,
    *, error_sig: str = "", tokens_delta: int = 0, detail: str = "",
) -> Tuple[ProgressEventV1, Dict[str, Any]]:
    """Appende un evento hash-chained + HMAC in O(1) al Dual-Ledger e aggiorna lo stato."""
    mission_dir, key = resolve_mission_dir(repo_root, mission_id), get_runtime_hmac_key()
    with mission_lock(mission_dir):
        brief, events = _load_brief_unlocked(mission_dir, key, mission_id), _load_events_unlocked(mission_dir, key, mission_id)
        state = reduce_mission_state(brief, events)
        state_from = state["nodes"][node_id]["status"] if node_id in state["nodes"] else ""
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
