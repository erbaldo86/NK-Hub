# [ROLE]: Pure-stdlib Tensor lane CLI step handlers and epistemic conflict path resolution.
"""Dispatcher CLI per gli step lane-* e risoluzione percorsi epistemic conflict (pure stdlib)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from _internal.nk_common.lane_registry import (
    _MAX_CLAIM_TTL_SEC,
    authorize_lane_child,
    claim_lane,
    list_active_lanes,
    refresh_lane_claim,
    register_lane,
    release_lane,
)
from _internal.nk_common.paths import validate_lane_id


def resolve_epistemic_conflict_paths(root: Path, lane_id: Optional[str] = None) -> List[Path]:
    """Restituisce i percorsi di epistemic conflict isolati per lane o legacy."""
    base = Path(root)
    if lane_id is not None and str(lane_id).strip():
        norm = validate_lane_id(lane_id)
        fname = f"lane_{norm}.json"
        return [
            base / ".staging" / "lanes" / norm / "nk_tracking" / "epistemic_conflicts" / fname,
            base / "nk_tracking" / "epistemic_conflicts" / fname,
        ]
    return [
        base / ".staging" / "nk_tracking" / "epistemic_conflict_report.json",
        base / "nk_tracking" / "epistemic_conflict_report.json",
    ]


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
    ttl = (
        float(inp["claim_ttl_sec"]) if inp.get("claim_ttl_sec") is not None else _MAX_CLAIM_TTL_SEC
    )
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
    rec = register_lane(
        root, eff_lane, _first_str(inp, "owner_cid", "conversation_id", "parent_cid"), **reg_kw
    )
    secret = rec.pop("claim_secret", None)
    out: Dict[str, Any] = {
        "status": "OK",
        "step": "lane-register",
        "lane_id": rec["lane_id"],
        "record": rec,
    }
    if secret:
        out["claim_secret"] = secret
    return out


def _build_claim_refresh_kwargs(inp: Dict[str, Any], secret: Any) -> Dict[str, Any]:
    ttl = (
        float(inp["claim_ttl_sec"]) if inp.get("claim_ttl_sec") is not None else _MAX_CLAIM_TTL_SEC
    )
    lease_kw: Dict[str, Any] = {
        "claim_ttl_sec": ttl,
        "claim_token": str(secret) if secret else None,
    }
    if inp.get("lease_ttl_sec") is not None:
        lease_kw["lease_ttl_sec"] = float(inp["lease_ttl_sec"])
    return lease_kw


def _handle_lane_claim(
    root: Path, eff_lane: str, inp: Dict[str, Any], stdin_secret: Optional[str]
) -> Dict[str, Any]:
    secret = stdin_secret or inp.get("claim_secret") or inp.get("claim_token")
    if bool(inp.get("refresh", False)) or not secret:
        cid = _first_str(inp, "conv_id", "conversation_id", "owner_cid", "child_cid")
        rec = refresh_lane_claim(root, eff_lane, cid, **_build_claim_refresh_kwargs(inp, secret))
    else:
        cid = _first_str(inp, "child_cid", "conv_id", "conversation_id")
        parent = inp.get("parent_cid")
        rec = claim_lane(
            root, eff_lane, cid, str(secret), parent_cid=str(parent) if parent else None
        )
    return {
        "status": "OK",
        "step": "lane-claim",
        "lane_id": rec.get("lane_id", eff_lane),
        "record": rec,
    }


def run_tensor_lane_step(
    step: str,
    root: Path,
    lane_id: Optional[str],
    input_data: Dict[str, Any],
    stdin_secret: Optional[str] = None,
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
        rec = authorize_lane_child(
            root,
            eff_lane,
            _first_str(input_data, "owner_cid", "parent_cid", "conversation_id"),
            _first_str(input_data, "child_cid", "authorized_cid"),
        )
        return {
            "status": "OK",
            "step": step,
            "lane_id": rec.get("lane_id", eff_lane),
            "record": rec,
        }
    if step == "lane-release":
        cid = _first_str(input_data, "conv_id", "conversation_id", "owner_cid") or None
        released = release_lane(
            root, eff_lane, conv_id=cid, force=bool(input_data.get("force", False))
        )
        return {"status": "OK", "step": step, "lane_id": eff_lane, "released": bool(released)}
    raise ValueError(f"Step lane non supportato: {step!r}")


__all__ = [
    "_build_claim_refresh_kwargs",
    "_first_str",
    "_handle_lane_claim",
    "_handle_lane_register",
    "_require_lane_id",
    "resolve_epistemic_conflict_paths",
    "run_tensor_lane_step",
]
