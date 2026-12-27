"""NK wave dispatcher."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Dict, List, Tuple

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
_MAX_WAVE_TASKS = 3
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


def _validate_single_task(idx: int, item: Any, wave_id: str) -> Dict[str, Any]:
    """Valida e normalizza il descrittore di un singolo task della wave."""
    _chk(isinstance(item, dict), f"T#{idx}")
    if "workspace" in item and item["workspace"] is not None:
        _chk(str(item["workspace"]).strip().lower() == "inherit", f"ws_mode#{idx}")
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
        "schema": sc if sc is not None else _DEFAULT_RECEIPT_SCHEMA,
    }


def _validate_dispatch_args(raw_args: Dict[str, Any]) -> Tuple[str, str, List[Dict[str, Any]]]:
    """Valida parametri di missione, wave_id, lista task e confini di scrittura."""
    mid = str(raw_args.get("mission_id") or "").strip()
    wid = str(raw_args.get("wave_id") or "").strip()
    _chk(bool(mid) and bool(wid), "mid/wid")
    tasks = raw_args.get("tasks")
    _chk(isinstance(tasks, list) and 1 <= len(tasks) <= _MAX_WAVE_TASKS, "tasks")
    _validate_disjoint_write_sets(tasks)
    return mid, wid, [_validate_single_task(i, it, wid) for i, it in enumerate(tasks, 1)]


async def _run_task_safe(t: Dict[str, Any]) -> Any:
    try:
        return await agent(**t, workspace="inherit")
    except Exception as exc:
        return {"status": "ERROR", "summary": str(exc)[:240], "error_sig": type(exc).__name__}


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
