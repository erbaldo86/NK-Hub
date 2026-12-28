# [ROLE]: Pure-stdlib wave dispatcher with fanout governance, workspace modes, and lease checks.
"""NK wave dispatcher (pure-stdlib, disjoint write-sets, workspace modes, coord_leases)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple, Union

if TYPE_CHECKING:
    args: Dict[str, Any] = {}

    def phase(name: str) -> None:
        pass

    def log(*values: Any) -> None:
        pass

    def agent(**kwargs: Any) -> Any:
        pass

    def parallel(items: Any, fn: Any) -> Any:
        pass


_ALLOWED_LEAF_AGENTS = frozenset(
    f"NK-{x}" for x in "Builder-Agent Specifier-Agent RSI-Auditor Scribe-Agent".split()
)
_WRITER_AGENTS = frozenset(("NK-Builder-Agent", "NK-Scribe-Agent", "NK-Specifier-Agent"))
_DYN_AGENT_RE = re.compile(r"^NK-Dyn-[A-Za-z0-9][A-Za-z0-9_-]{1,39}$")
_ALLOWED_MODELS = frozenset("inherit flash_lite flash pro".split())
_ALLOWED_WORKSPACES = frozenset(("inherit", "branch", "share"))
DEFAULT_MAX_FANOUT = 3
HARD_MAX_FANOUT = 6
_MAX_WAVE_TASKS = DEFAULT_MAX_FANOUT
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_INACTIVE_LEASE_STATUSES = frozenset(("released", "closed", "expired", "revoked"))
_S = {"type": "string"}
_DEFAULT_RECEIPT_SCHEMA = {
    "type": "object",
    "properties": {
        **{k: _S for k in ("mission_id", "node_id", "status", "lane_id", "error_sig", "summary")},
        **{
            k: {"type": "array", "items": _S}
            for k in ("files_touched", "checks_passed", "residual_risks")
        },
        "tokens_used": {"type": "integer"},
    },
    "required": ["status", "summary"],
}


def _chk(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


def _bad_write_path_root(s: str) -> bool:
    return any(ch in s for ch in ("\x00", ":")) or s.startswith("/")


def _bad_write_seg(p: str) -> bool:
    return p in (".", "..") or len(p) != len(p.rstrip(". "))


def _normalize_write_path(raw: str) -> str:
    s = str(raw).strip().replace("\\", "/") if raw is not None else ""
    _chk(not _bad_write_path_root(s), f"path:{raw!r}")
    while s.startswith("./"):
        s = s[2:]
    segs = list(filter(None, s.split("/")))
    _chk(bool(segs) and not any(map(_bad_write_seg, segs)), f"path:{raw!r}")
    return "/".join(segs)


def _paths_overlap(path_a: str, path_b: str) -> bool:
    a, b = path_a.casefold(), path_b.casefold()
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _is_writer_task(it: Dict[str, Any]) -> bool:
    tn = str(it.get("type_name") or "").strip()
    if it.get("read_only") is True:
        return False
    return tn in _WRITER_AGENTS or bool(_DYN_AGENT_RE.fullmatch(tn))


def _task_write_set(it: Dict[str, Any]) -> Any:
    ws = it.get("declared_write_set")
    if ws is None and isinstance(it.get("capsule"), dict):
        return it["capsule"].get("declared_write_set")
    return ws


def _ws_required_missing(it: Dict[str, Any], any_ws: bool) -> bool:
    return _is_writer_task(it) and (
        it.get("read_only") is False or any_ws or isinstance(it.get("capsule"), dict)
    )


def _claim_task_ws(
    i: int,
    it: Dict[str, Any],
    claimed: List[Tuple[int, str]],
    any_ws: bool,
) -> None:
    ws = _task_write_set(it)
    if ws is None:
        _chk(not _ws_required_missing(it, any_ws), f"ws_req#{i}")
        return
    _chk(isinstance(ws, list), f"ws#{i}")
    _chk(not _is_writer_task(it) or len(ws) > 0, f"ws_empty#{i}")
    for r in ws:
        np = _normalize_write_path(str(r))
        _chk(
            not any(pi != i and _paths_overlap(np, pp) for pi, pp in claimed),
            f"Conflitto write_set #{i}",
        )
        claimed.append((i, np))


def _validate_disjoint_write_sets(tasks: List[Any]) -> None:
    claimed: List[Tuple[int, str]] = []
    any_ws = any(_task_write_set(t) is not None for t in tasks if isinstance(t, dict))
    for i, it in enumerate(tasks, 1):
        if isinstance(it, dict):
            _claim_task_ws(i, it, claimed, any_ws)


def _is_allowed_agent_type(type_name: str) -> bool:
    return type_name in _ALLOWED_LEAF_AGENTS or bool(_DYN_AGENT_RE.fullmatch(type_name))


def _is_reparse_entry(path: Path) -> bool:
    try:
        st = os.lstat(path)
        return stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400) != 0
    except OSError:
        return True


def _verify_coord_leases_hmac(
    doc: Dict[str, Any],
    *,
    expected_hmac_key: Optional[bytes],
    require_hmac: bool,
) -> Optional[str]:
    sig_field = "hmac_sha256" if "hmac_sha256" in doc else "signature"
    raw_sig = str(doc.get(sig_field) or "").strip().lower()
    if not require_hmac and expected_hmac_key is None:
        return None
    if expected_hmac_key is None or not expected_hmac_key:
        return "coord_leases_hmac_key_missing"
    if not _HEX64_RE.fullmatch(raw_sig):
        return "coord_leases_hmac_missing_or_invalid"
    unsigned = {k: v for k, v in doc.items() if k not in ("hmac_sha256", "signature")}
    canonical = json.dumps(
        unsigned, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    digest = hmac.new(expected_hmac_key, canonical, hashlib.sha256).hexdigest()
    return None if hmac.compare_digest(raw_sig, digest) else "coord_leases_hmac_mismatch"


def _check_single_lease_overlap(idx: int, lease: Any, norm_claimed: Sequence[str]) -> List[str]:
    if not isinstance(lease, dict):
        return [f"coord_lease_invalid#{idx}"]
    status = str(lease.get("status") or "active").strip().lower()
    if status in _INACTIVE_LEASE_STATUSES:
        return []
    owner = str(lease.get("owner") or lease.get("holder") or f"lease#{idx}")
    ws_val = lease.get("write_set") or lease.get("declared_write_set") or lease.get("paths")
    ws_items = [ws_val] if isinstance(ws_val, str) else (ws_val if isinstance(ws_val, list) else [])
    out: List[str] = []
    for raw_p in ws_items:
        try:
            lease_path = _normalize_write_path(str(raw_p))
        except ValueError:
            out.append(f"coord_lease_bad_path:{owner}:{raw_p!r}")
            continue
        out.extend(
            f"coord_lease_overlap:{owner}:{claimed_p}<->{lease_path}"
            for claimed_p in norm_claimed
            if _paths_overlap(claimed_p, lease_path)
        )
    return out


def check_coord_leases_overlap(
    leases_path: Union[str, Path],
    claimed_write_sets: Sequence[str],
    *,
    expected_hmac_key: Optional[bytes] = None,
    require_hmac: bool = False,
) -> Tuple[bool, List[str]]:
    """Cross-check opzionale pure-stdlib di overlap e HMAC su coord_leases.json."""
    lp = Path(leases_path)
    if not lp.exists():
        return True, []
    if _is_reparse_entry(lp) or not lp.is_file():
        return False, [f"coord_leases_reparse_or_invalid:{lp}"]
    try:
        doc = json.loads(lp.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return False, [f"coord_leases_json_error:{exc}"]
    if not isinstance(doc, dict):
        return False, ["coord_leases_not_dict"]
    errors: List[str] = []
    hmac_err = _verify_coord_leases_hmac(
        doc, expected_hmac_key=expected_hmac_key, require_hmac=require_hmac
    )
    if hmac_err is not None:
        errors.append(hmac_err)
    raw_leases = doc.get("leases") or doc.get("active_leases") or []
    if not isinstance(raw_leases, list):
        return False, [*errors, "coord_leases_invalid_list"]
    norm_claimed = [_normalize_write_path(p) for p in claimed_write_sets]
    for idx, lease in enumerate(raw_leases, start=1):
        errors.extend(_check_single_lease_overlap(idx, lease, norm_claimed))
    return len(errors) == 0, errors


def _validate_single_task(idx: int, item: Any, wave_id: str) -> Dict[str, Any]:
    """Valida e normalizza il descrittore di un singolo task della wave."""
    _chk(isinstance(item, dict), f"T#{idx}")
    raw_ws = item.get("workspace")
    ws_mode = "inherit" if raw_ws is None else str(raw_ws).strip().lower()
    _chk(ws_mode in _ALLOWED_WORKSPACES, f"ws_mode#{idx}")
    tn = str(item.get("type_name") or "").strip()
    pr = str(item.get("prompt") or "").strip()
    md = str(item.get("model") or "inherit").strip()
    _chk(_is_allowed_agent_type(tn) and bool(pr) and md in _ALLOWED_MODELS, f"T#{idx}")
    sc = item.get("schema")
    _chk(sc is None or isinstance(sc, dict), f"sc#{idx}")
    role = str(item.get("role") or f"{wave_id}:{tn}:{idx}").strip()
    return {
        "type_name": tn,
        "prompt": pr,
        "role": role,
        "model": md,
        "workspace": ws_mode,
        "schema": sc if sc is not None else _DEFAULT_RECEIPT_SCHEMA,
    }


def _collect_all_declared_write_paths(tasks: Sequence[Any]) -> List[str]:
    paths: List[str] = []
    for item in tasks:
        if not isinstance(item, dict):
            continue
        ws = _task_write_set(item)
        if isinstance(ws, list):
            paths.extend(_normalize_write_path(str(p)) for p in ws)
    return paths


def _validate_dispatch_args(raw_args: Dict[str, Any]) -> Tuple[str, str, List[Dict[str, Any]]]:
    """Valida parametri di missione, wave_id, fanout, workspace e confini di scrittura."""
    mid = str(raw_args.get("mission_id") or "").strip()
    wid = str(raw_args.get("wave_id") or "").strip()
    _chk(bool(mid) and bool(wid), "mid/wid")
    tasks = raw_args.get("tasks")
    user_override = raw_args.get("user_override") is True
    max_fanout = HARD_MAX_FANOUT if user_override else DEFAULT_MAX_FANOUT
    _chk(isinstance(tasks, list) and 1 <= len(tasks) <= max_fanout, "tasks")
    _validate_disjoint_write_sets(tasks)
    leases_path = raw_args.get("coord_leases_path")
    if leases_path:
        ok, lease_errs = check_coord_leases_overlap(
            str(leases_path),
            _collect_all_declared_write_paths(tasks),
            require_hmac=bool(raw_args.get("require_lease_hmac", False)),
        )
        _chk(ok, f"coord_leases:{';'.join(lease_errs[:4])}")
    return mid, wid, [_validate_single_task(i, it, wid) for i, it in enumerate(tasks, 1)]


async def _run_task_safe(t: Dict[str, Any]) -> Any:
    try:
        payload = dict(t)
        ws_mode = str(payload.pop("workspace", "inherit")).strip().lower()
        _chk(ws_mode in _ALLOWED_WORKSPACES, f"ws_mode:{ws_mode!r}")
        return await agent(**payload, workspace=ws_mode)
    except Exception as exc:
        return {"status": "ERROR", "summary": str(exc)[:240], "error_sig": type(exc).__name__}


__all__ = [
    "DEFAULT_MAX_FANOUT",
    "HARD_MAX_FANOUT",
    "_MAX_WAVE_TASKS",
    "_validate_dispatch_args",
    "_validate_single_task",
    "check_coord_leases_overlap",
]


mission_id, wave_id, validated_tasks = _validate_dispatch_args(
    args if isinstance(args, dict) else {}
)
phase(f"{mission_id}::{wave_id}")
log(f"wave {mission_id}/{wave_id} n={len(validated_tasks)}")
wave_results = await parallel(validated_tasks, _run_task_safe)
log(f"ok={len(wave_results)}")
print(
    json.dumps(
        {"mission_id": mission_id, "wave_id": wave_id, "results": wave_results},
        ensure_ascii=False,
    )
)
