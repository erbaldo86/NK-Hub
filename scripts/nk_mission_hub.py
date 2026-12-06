#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Orchestratore Mission Hub TIER_B per validazione DAG, Dual-Ledger HMAC e Workflow Bridge.
Modulo: scripts/nk_mission_hub.py.
@domain_id: DOM-01
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
_PROD_SCRIPTS = (
    _SCRIPT_DIR.parent.parent.parent / "scripts"
    if _SCRIPT_DIR.parent.parent.name == "lanes"
    else (_SCRIPT_DIR.parent.parent / "scripts" if _SCRIPT_DIR.parent.name == ".staging" else _SCRIPT_DIR)
)
for _cand in (_SCRIPT_DIR, _PROD_SCRIPTS):
    if _cand.is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
if _SCRIPT_DIR != _PROD_SCRIPTS and (_SCRIPT_DIR / "_internal" / "nk_mission_hub").is_dir():
    import _internal as _stg_int

    _stg_int_dir = str(_SCRIPT_DIR / "_internal")
    _cur_path = list(getattr(_stg_int, "__path__", ()))
    _stg_int.__path__ = [_stg_int_dir] + [
        p for p in _cur_path if os.path.normcase(p) != os.path.normcase(_stg_int_dir)
    ]

from _internal.nk_mission_hub.compiler_validator import (  # noqa: E402
    MissionValidationError,
    build_wave_capsules,
    compute_dag_waves,
    validate_mission_brief,
)
from _internal.nk_mission_hub.contracts import (  # noqa: E402
    ContractValidationError,
    MissionBriefV1,
    WorkerReceiptV1,
)
from _internal.nk_mission_hub.ledger_and_blackboard import (  # noqa: E402
    LedgerTamperError,
    append_event,
    get_mission_state,
    init_mission,
    load_mission_brief,
    load_verified_events,
    publish_note,
    resolve_mission_dir,
)
from _internal.nk_mission_hub.security_guards import (  # noqa: E402
    SecurityConfinementError,
    validate_cli_input_path,
    validate_strict_mission_id,
)
from _internal.nk_mission_hub.stall_and_budget import (  # noqa: E402
    check_token_budget,
    compute_targeted_replan,
    detect_stall_or_cycle,
)
from _internal.nk_mission_hub.workflow_and_factory import (  # noqa: E402
    emit_wave_workflow_args,
    validate_dynamic_agent_spec,
)

_RECEIPT_EVENT_MAP: Dict[str, str] = {
    "VERIFIED_DONE": "NODE_VERIFIED",
    "FAILED": "NODE_FAILED",
    "IN_PROGRESS": "NODE_PROGRESS",
}


def reconfigure_streams(include_stdin: bool = False) -> None:
    """Riconfigura gli stream standard in UTF-8."""
    streams = (sys.stdout, sys.stderr, sys.stdin) if include_stdin else (sys.stdout, sys.stderr)
    for stream in streams:
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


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
        obj = json.loads(path.read_text(encoding="utf-8"))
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
    waves = compute_dag_waves(brief.nodes)
    nodes_state = state.get("nodes", {})
    for idx, wave in enumerate(waves):
        if any(nodes_state.get(n.node_id, {}).get("status") != "VERIFIED_DONE" for n in wave):
            return idx
    return 0


def _handle_validate(args: argparse.Namespace, repo_root: Path) -> Dict[str, Any]:
    payload = _load_input_payload(args.input)
    brief = _coerce_brief(payload, repo_root, args.mission_id)
    report = validate_mission_brief(brief)
    return {"action": "validate", "passed": report["valid"], "mission_id": brief.mission_id, **report}


def _handle_dispatch(args: argparse.Namespace, repo_root: Path) -> Dict[str, Any]:
    payload = _load_input_payload(args.input)
    if payload:
        brief = _coerce_brief(payload, repo_root, args.mission_id)
        validation = validate_mission_brief(brief)
        if not validation["valid"]:
            return {"action": "dispatch", "passed": False, "mission_id": brief.mission_id, **validation}
        state = init_mission(repo_root, brief)
    else:
        brief = load_mission_brief(repo_root, args.mission_id)
        state = get_mission_state(repo_root, args.mission_id)

    wave_idx = _select_active_wave_idx(brief, state, payload.get("wave_idx"))
    capsules = build_wave_capsules(brief, wave_idx, spent_tokens=state["spent_tokens"])
    emitted_capsules: List[Dict[str, Any]] = []
    for cap in capsules:
        node_info = state["nodes"][cap.node_id]
        if node_info["status"] in ("PENDING", "REPLANNED"):
            _, state = append_event(
                repo_root, brief.mission_id, cap.node_id, "NODE_STARTED", "IN_PROGRESS",
                detail=f"wave:{wave_idx};lane:{cap.lane_id}",
            )
        cap_dict = cap.to_dict()
        if node_info.get("effort") == "pro":
            cap_dict["effort"] = "pro"
        emitted_capsules.append(cap_dict)
    publish_note(
        repo_root, brief.mission_id, args.lane_id or "coordinator",
        "dispatch", f"Dispatched wave {wave_idx} ({len(emitted_capsules)} capsules)",
        refs=[c["node_id"] for c in emitted_capsules],
    )
    budget = check_token_budget(state["spent_tokens"], state["max_tokens"])
    return {
        "action": "dispatch", "passed": True, "mission_id": brief.mission_id,
        "lane_id": args.lane_id, "wave_idx": wave_idx,
        "mission_dir": str(resolve_mission_dir(repo_root, brief.mission_id)),
        "budget": budget, "capsules": emitted_capsules, "state": state,
    }


def _record_board_note(
    payload: Dict[str, Any], repo_root: Path, mission_id: str, lane_id: str
) -> Dict[str, Any]:
    note = publish_note(
        repo_root, mission_id, str(payload.get("author", lane_id or "coordinator")),
        str(payload["topic"]), str(payload["message"]), refs=payload.get("refs", ()),
    )
    state = get_mission_state(repo_root, mission_id)
    return {"action": "record", "passed": True, "mission_id": mission_id, "note": note.to_dict(), "state": state}


def _handle_record(args: argparse.Namespace, repo_root: Path) -> Dict[str, Any]:
    payload = _load_input_payload(args.input)
    mission_id = args.mission_id or str(payload.get("mission_id", ""))
    if "topic" in payload and "message" in payload and "node_id" not in payload:
        return _record_board_note(payload, repo_root, mission_id, args.lane_id)

    rec_dict = dict(payload)
    rec_dict.setdefault("mission_id", mission_id)
    if args.lane_id and not rec_dict.get("lane_id"):
        rec_dict["lane_id"] = args.lane_id
    receipt = WorkerReceiptV1.from_dict(rec_dict)
    ev, state = append_event(
        repo_root, receipt.mission_id, receipt.node_id, _RECEIPT_EVENT_MAP[receipt.status],
        receipt.status, error_sig=receipt.error_sig, tokens_delta=receipt.tokens_used, detail=receipt.summary,
    )
    publish_note(
        repo_root, receipt.mission_id, receipt.lane_id or receipt.node_id,
        f"receipt:{receipt.status}", receipt.summary or receipt.status, refs=receipt.files_touched,
    )
    return {
        "action": "record", "passed": True, "mission_id": receipt.mission_id,
        "event": ev.to_dict(), "budget": check_token_budget(state["spent_tokens"], state["max_tokens"]), "state": state,
    }


def _persist_stall_and_replan(
    repo_root: Path,
    mission_id: str,
    state: Dict[str, Any],
    stall: Dict[str, Any],
    replan: Optional[Dict[str, Any]],
    target_nid: str,
) -> Dict[str, Any]:
    if stall["stalled"]:
        anchor = target_nid if target_nid in state["nodes"] else next(iter(state["nodes"]))
        _, state = append_event(
            repo_root, mission_id, anchor, "STALL_DETECTED", state["nodes"][anchor]["status"],
            error_sig=",".join(stall["signals"]), detail=stall["action"],
        )
    if replan is not None:
        _, state = append_event(
            repo_root, mission_id, target_nid, "TARGETED_REPLAN", state["nodes"][target_nid]["status"],
            detail=",".join(replan["rewound_nodes"]),
        )
        if stall.get("action") == "ESCALATE_MODEL_PRO":
            _, state = append_event(
                repo_root, mission_id, target_nid, "ESCALATE_MODEL_PRO",
                state["nodes"][target_nid]["status"], detail="effort:pro",
            )
        for nid in replan["rewound_nodes"]:
            _, state = append_event(
                repo_root, mission_id, nid, "NODE_REPLANNED", "REPLANNED", detail=f"replan:{target_nid}",
            )
    return state


def _handle_stall_check(args: argparse.Namespace, repo_root: Path) -> Dict[str, Any]:
    payload = _load_input_payload(args.input)
    mission_id = args.mission_id or str(payload.get("mission_id", ""))
    events = load_verified_events(repo_root, mission_id)
    state = get_mission_state(repo_root, mission_id)
    stall = detect_stall_or_cycle(events, window=int(payload.get("window", 3)))
    target_nid = str(payload.get("failed_node_id") or stall.get("target_node_id") or "")
    should_replan = target_nid in state["nodes"] and (stall["stalled"] or bool(payload.get("failed_node_id")))
    replan = compute_targeted_replan(state, target_nid) if should_replan else None
    if bool(payload.get("persist", True)) and (stall["stalled"] or replan is not None):
        state = _persist_stall_and_replan(repo_root, mission_id, state, stall, replan, target_nid)
    return {
        "action": "stall-check", "passed": True, "mission_id": mission_id,
        "stall": stall, "budget": check_token_budget(state["spent_tokens"], state["max_tokens"]),
        "replan": replan, "state": state,
    }


def _handle_emit_workflow(args: argparse.Namespace, repo_root: Path) -> Dict[str, Any]:
    payload = _load_input_payload(args.input)
    if "nodes" in payload or "brief" in payload:
        brief = _coerce_brief(payload, repo_root, args.mission_id)
        spent = 0
    else:
        brief = load_mission_brief(repo_root, args.mission_id)
        spent = get_mission_state(repo_root, args.mission_id)["spent_tokens"]
    wf = emit_wave_workflow_args(brief, int(payload.get("wave_idx", 0)), spent_tokens=spent)
    return {"action": "emit-workflow", "passed": True, "mission_id": brief.mission_id, "workflow": wf}


def _handle_factory_spec(args: argparse.Namespace, _repo_root: Path) -> Dict[str, Any]:
    payload = _load_input_payload(args.input)
    res = validate_dynamic_agent_spec(payload)
    return {"action": "factory-spec", "passed": res["valid"], **res}


_ACTION_HANDLERS = {
    "validate": _handle_validate,
    "dispatch": _handle_dispatch,
    "record": _handle_record,
    "stall-check": _handle_stall_check,
    "emit-workflow": _handle_emit_workflow,
    "factory-spec": _handle_factory_spec,
}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NK Mission Hub TIER_B Orchestrator")
    parser.add_argument("--action", required=True, choices=tuple(_ACTION_HANDLERS.keys()), help="Operazione")
    parser.add_argument("--repo-root", default=".", help="Root del repository")
    parser.add_argument("--lane-id", default="w2_mission_hub", help="ID lane attiva")
    parser.add_argument("--mission-id", default="", help="ID missione")
    parser.add_argument("--input", default="", help="Percorso file JSON o payload JSON inline")
    parser.add_argument("--json", action="store_true", help="Stampa output JSON strutturato")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Punto di ingresso CLI a <= 6 flag per NK Mission Hub."""
    reconfigure_streams()
    args = _build_parser().parse_args(argv)
    repo_root = Path(args.repo_root).resolve()
    try:
        if args.mission_id:
            validate_strict_mission_id(args.mission_id)
        result = _ACTION_HANDLERS[args.action](args, repo_root)
    except (
        ContractValidationError, MissionValidationError, LedgerTamperError,
        SecurityConfinementError, FileNotFoundError, ValueError, KeyError,
        TimeoutError, json.JSONDecodeError,
    ) as exc:
        result = {"action": args.action, "passed": False, "error": str(exc), "error_type": type(exc).__name__}

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        status = "OK" if result.get("passed") else f"FAIL ({result.get('error', 'invalid')})"
        print(f"[NK-MISSION-HUB] action={args.action} status={status}")
    return 0 if result.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
