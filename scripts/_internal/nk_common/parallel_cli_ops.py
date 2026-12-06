# -*- coding: utf-8 -*-
"""Operazioni CLI pure-stdlib (zero pydantic top-level) per lane Tensor-RSI e preflight M4."""

from __future__ import annotations

import hashlib, json, os, tempfile, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from _internal.nk_common.io import read_json_safe
from _internal.nk_common.lane_leases import is_pid_lease_alive, list_active_leases
from _internal.nk_common.lane_paths import validate_lane_id
from _internal.nk_common.lane_registry import (_is_lane_expired, authorize_lane_child, claim_lane, list_active_lanes, refresh_lane_claim, register_lane, release_lane)
from _internal.nk_common.nvme_mirror_helpers import safe_rmtree
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.staging_manifest import is_reparse_entry


def _require_lane_id(lane_id: Optional[str], inp: Dict[str, Any]) -> str:
    raw = lane_id if lane_id is not None else inp.get("lane_id")
    if not raw or not str(raw).strip():
        raise ValueError("lane_id obbligatorio per questo step.")
    return validate_lane_id(str(raw))


def _first_str(data: Dict[str, Any], *keys: str) -> str:
    return next((str(data[k]).strip() for k in keys if data.get(k)), "")


def _handle_lane_register(root: Path, eff_lane: str, inp: Dict[str, Any]) -> Dict[str, Any]:
    raw_seq = inp.get("base_repo_seq")
    if isinstance(raw_seq, bool):
        raise ValueError("base_repo_seq non puo essere booleano.")
    ttl = float(inp["claim_ttl_sec"]) if inp.get("claim_ttl_sec") is not None else 30.0
    reg_kw: Dict[str, Any] = {
        "parent_cid": inp.get("parent_cid"),
        "authorized_cids": inp.get("authorized_cids") or (),
        "claim_ttl_sec": ttl,
        "base_repo_seq": int(raw_seq) if raw_seq is not None else -1,
        "declared_write_set": inp.get("declared_write_set") or (),
        "preserve_children": bool(inp.get("refresh", False)),
    }
    if inp.get("lease_ttl_sec") is not None:
        reg_kw["lease_ttl_sec"] = float(inp["lease_ttl_sec"])
    rec = register_lane(root, eff_lane, _first_str(inp, "owner_cid", "conversation_id", "parent_cid"), **reg_kw)
    secret = rec.pop("claim_secret", None)
    out: Dict[str, Any] = {"status": "OK", "step": "lane-register", "lane_id": rec["lane_id"], "record": rec}
    if secret:
        out["claim_secret"] = secret
    return out


def _build_claim_refresh_kwargs(inp: Dict[str, Any], secret: Any) -> Dict[str, Any]:
    ttl = float(inp["claim_ttl_sec"]) if inp.get("claim_ttl_sec") is not None else 30.0
    lease_kw: Dict[str, Any] = {"claim_ttl_sec": ttl, "claim_token": str(secret) if secret else None}
    if inp.get("lease_ttl_sec") is not None:
        lease_kw["lease_ttl_sec"] = float(inp["lease_ttl_sec"])
    return lease_kw


def _handle_lane_claim(root: Path, eff_lane: str, inp: Dict[str, Any], stdin_secret: Optional[str]) -> Dict[str, Any]:
    secret = stdin_secret or inp.get("claim_secret") or inp.get("claim_token")
    if bool(inp.get("refresh", False)) or not secret:
        cid = _first_str(inp, "conv_id", "conversation_id", "owner_cid", "child_cid")
        rec = refresh_lane_claim(root, eff_lane, cid, **_build_claim_refresh_kwargs(inp, secret))
    else:
        cid = _first_str(inp, "child_cid", "conv_id", "conversation_id")
        parent = inp.get("parent_cid")
        rec = claim_lane(root, eff_lane, cid, str(secret), parent_cid=str(parent) if parent else None)
    return {"status": "OK", "step": "lane-claim", "lane_id": rec.get("lane_id", eff_lane), "record": rec}


def run_tensor_lane_step(
    step: str, root: Path, lane_id: Optional[str], input_data: Dict[str, Any], stdin_secret: Optional[str] = None,
) -> Dict[str, Any]:
    """Esegue gli step CLI lane-* senza importare moduli Pydantic."""
    if step == "lane-list":
        lanes = list_active_lanes(root, redact_owner=True)
        return {"status": "OK", "step": step, "lanes": lanes, "count": len(lanes)}
    eff_lane = _require_lane_id(lane_id, input_data)
    if step == "lane-register":
        return _handle_lane_register(root, eff_lane, input_data)
    if step == "lane-claim":
        return _handle_lane_claim(root, eff_lane, input_data, stdin_secret)
    if step == "lane-authorize-child":
        rec = authorize_lane_child(root, eff_lane, _first_str(input_data, "owner_cid", "parent_cid", "conversation_id"), _first_str(input_data, "child_cid", "authorized_cid"))
        return {"status": "OK", "step": step, "lane_id": rec.get("lane_id", eff_lane), "record": rec}
    if step == "lane-release":
        cid = _first_str(input_data, "conv_id", "conversation_id", "owner_cid") or None
        released = release_lane(root, eff_lane, conv_id=cid, force=bool(input_data.get("force", False)))
        return {"status": "OK", "step": step, "lane_id": eff_lane, "released": bool(released)}
    raise ValueError(f"Step lane non supportato: {step!r}")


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
    from _internal.nk_common.preflight_conflict_predictor import predict_lane_conflicts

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
    from _internal.nk_common.dag_wave_scheduler import compute_parallel_waves
    from schemas.dual_ledgers_models import TaskDAGNode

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


def _read_json_safe(path: Path) -> Any:
    """Delega la lettura JSON sicura con guardia reparse a nk_common.io.read_json_safe."""
    return read_json_safe(path, reparse_check=is_reparse_entry)


def _has_active_registry_lane(reg_path: Path, now_ts: Optional[float] = None) -> bool:
    reg_data = _read_json_safe(reg_path)
    lanes = reg_data.get("lanes", {}) if isinstance(reg_data, dict) else {}
    eff_now = time.time() if now_ts is None else now_ts
    return isinstance(lanes, dict) and any(
        isinstance(r, dict) and r.get("active") is True and not _is_lane_expired(r, eff_now)
        for r in lanes.values()
    )


def _is_queue_item_active(it: Any, active_pids: Set[int]) -> bool:
    if not isinstance(it, dict):
        return False
    raw_pid = it.get("pid", 0)
    if raw_pid in (None, 0, ""):
        return False
    if isinstance(raw_pid, bool):
        return True
    try:
        pid = int(raw_pid)
        return pid > 0 and (pid in active_pids or is_pid_lease_alive(pid, it.get("process_create_time_epoch")))
    except (ValueError, TypeError):
        return True


def _has_active_queue_item(q_path: Path, active_pids: Set[int]) -> bool:
    q_data = _read_json_safe(q_path)
    items = q_data.get("items", []) if isinstance(q_data, dict) else []
    return isinstance(items, list) and any(_is_queue_item_active(it, active_pids) for it in items)


def _is_parallel_dir_active(
    sub_p: Path, active_tokens: Set[str], active_pids: Set[int], now_ts: Optional[float] = None
) -> bool:
    return (
        sub_p.name.lower() in active_tokens
        or _has_active_registry_lane(sub_p / "lane_registry.json", now_ts=now_ts)
        or _has_active_queue_item(sub_p / "commit_train_queue.json", active_pids)
    )


def _locked_remove_stale_parallel_dir(
    sub_p: Path, cutoff_ts: float, active_tokens: Set[str], active_pids: Set[int], now_ts: Optional[float] = None
) -> bool:
    reg_mtx = FailClosedNamedMutex(f"Local\\NK_LaneRegistry_{sub_p.name}", wait_ms=500)
    q_mtx = FailClosedNamedMutex(f"Local\\NK_CommitTrainQueue_{sub_p.name}", wait_ms=500)
    with reg_mtx, q_mtx:
        if is_reparse_entry(sub_p) or not sub_p.is_dir():
            return False
        if os.stat(sub_p, follow_symlinks=False).st_mtime > cutoff_ts or _is_parallel_dir_active(sub_p, active_tokens, active_pids, now_ts=now_ts):
            return False
        return bool(safe_rmtree(sub_p))


def _try_remove_stale_parallel_dir(
    entry: os.DirEntry[str], cutoff_ts: float, active_tokens: Set[str], active_pids: Set[int], now_ts: Optional[float] = None
) -> bool:
    sub_p = Path(entry.path)
    try:
        if is_reparse_entry(sub_p) or entry.stat(follow_symlinks=False).st_mtime > cutoff_ts or _is_parallel_dir_active(sub_p, active_tokens, active_pids, now_ts=now_ts):
            return False
        return _locked_remove_stale_parallel_dir(sub_p, cutoff_ts, active_tokens, active_pids, now_ts=now_ts)
    except (OSError, TimeoutError):
        return False


def gc_stale_nk_parallel_dirs(max_age_hours: float = 24.0) -> Dict[str, Any]:
    """Ripulisce sottocartelle stale di NK_PARALLEL_DIR o %TEMP%/nk_parallel saltando reparse e lane/PID attivi."""
    raw_env = os.environ.get("NK_PARALLEL_DIR", "").strip()
    base_dir = Path(raw_env).expanduser() if raw_env else (Path(tempfile.gettempdir()) / "nk_parallel")
    if not base_dir.is_dir() or is_reparse_entry(base_dir):
        return {"base_dir": str(base_dir), "removed": [], "skipped": [], "removed_count": 0}
    now_ts = time.time()
    cutoff_ts = now_ts - max(0.0, float(max_age_hours)) * 3600.0
    leases = list_active_leases(prune_dead=True)
    active_tokens = {str(r.get("lane_id") or "").strip().lower() for r in leases if r.get("lane_id")}
    active_tokens.update(hashlib.sha256(str(r["repo_root"]).encode("utf-8")).hexdigest()[:12] for r in leases if r.get("repo_root"))
    active_pids = {int(r["pid"]) for r in leases if r.get("pid")}
    removed, skipped = [], []
    with os.scandir(base_dir) as it:
        for entry in it:
            if entry.is_dir(follow_symlinks=False):
                (removed if _try_remove_stale_parallel_dir(entry, cutoff_ts, active_tokens, active_pids, now_ts=now_ts) else skipped).append(entry.name)
    return {"base_dir": str(base_dir), "removed": removed, "skipped": skipped, "removed_count": len(removed)}
