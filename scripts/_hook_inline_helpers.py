#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib (-I -S -B) inline fast-path helpers for nk_hook_gate staging and Stop hooks.
"""
Helper pure-stdlib per fast-path inline (-I -S -B) di nk_hook_gate.py (stdin pipe, JSON strict, Stop
idle, Win32 LocalAppData).
"""

from __future__ import annotations

import os
import stat
import sys

_HIH_DIR = os.path.dirname(os.path.realpath(__file__))
_HIH_P = os.path.dirname(_HIH_DIR)
_HIH_G = os.path.dirname(_HIH_P)
_HIH_IS_STAGED = os.path.basename(_HIH_P) == ".staging" or (
    os.path.basename(_HIH_G) == "lanes" and os.path.basename(os.path.dirname(_HIH_G)) == ".staging"
)
if _HIH_IS_STAGED and os.path.isdir(_HIH_DIR) and (not sys.path or sys.path[0] != _HIH_DIR):
    if _HIH_DIR in sys.path:
        sys.path.remove(_HIH_DIR)
    sys.path.insert(0, _HIH_DIR)

from _internal.nk_hook_gate.inline_io_primitives import (  # noqa: F401
    CID_CHARS as _CID_CHARS,
    CMD_CHECK_KEYS as _CMD_CHECK_KEYS,
    PATH_CANONICAL_NAMES as _PATH_CANONICAL_NAMES,
    STG_PATH_CANONICAL_NAMES as _STG_PATH_CANONICAL_NAMES,
    bad_json_const as _bad_json_const,
    finite_float as _finite_float,
    inline_abort as _inline_abort,
    inline_env_cid as _inline_env_cid,
    inline_extract_checked_paths as _inline_extract_checked_paths,
    inline_is_reparse as _inline_is_reparse,
    inline_json_fast as _inline_json_fast,
    inline_json_stdlib as _inline_json_stdlib,
    inline_no_dup as _inline_no_dup,
    inline_read_dict_file as _inline_read_dict_file,
    inline_read_stdin_raw as _inline_read_stdin_raw,
    inline_restore_stdin as _inline_restore_stdin,
    is_checked_path_key as _is_checked_path_key,
    is_valid_inline_cid as _is_valid_inline_cid,
    json_depth_ok as _json_depth_ok,
    parse_inline_json_dict as _parse_inline_json_dict,
    resolve_win32_localappdata as _resolve_win32_localappdata,
    validate_checked_path_val as _validate_checked_path_val,
    win32_pipe_empty as _win32_pipe_empty,
)

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Dict, Optional, Sequence, Tuple


def _has_unsafe_stg_seg(norm: str) -> bool:
    for raw_p in norm.split("/"):
        if not raw_p or raw_p == ".":
            continue
        stripped = raw_p.rstrip(". ")
        if not stripped or stripped in ("..", ".wal"):
            return True
    return False


def _inline_stg_target(
    args: Dict[str, Any],
    target_keys: Tuple[str, ...],
    sensitive_tokens: Tuple[str, ...],
) -> Optional[str]:
    found = _inline_extract_checked_paths(args, target_keys, staging_mode=True)
    if not found:
        return None
    raw_p = found[0]
    norm = raw_p.replace("\\", "/").lower()
    tail = norm[2:] if (len(norm) >= 2 and norm[0].isalpha() and norm[1] == ":") else norm
    if "/.staging/lanes/" not in norm or raw_p[0] in ("'", '"') or raw_p[-1] in ("'", '"'):
        return None
    if raw_p.startswith(("~", "%", "$")) or ":" in tail:
        return None
    if _has_unsafe_stg_seg(norm) or any(tok in norm for tok in sensitive_tokens):
        return None
    return raw_p


def _inline_resolve_lane_paths(ws_abs: str) -> Optional[Tuple[str, str]]:
    import hashlib
    import tempfile

    par_raw = os.environ.get("NK_PARALLEL_DIR", "").strip()
    if par_raw and "%" in par_raw:
        return None
    par_base = par_raw or os.path.join(tempfile.gettempdir(), "nk_parallel")
    la_base = _resolve_win32_localappdata()
    h12 = hashlib.sha256(
        os.path.realpath(ws_abs).lower().replace("/", "\\").rstrip("\\").encode("utf-8")
    ).hexdigest()[:12]
    reg_p = os.path.join(par_base, h12, "lane_registry.json")
    key_p = os.path.join(la_base, "nk_hub", "report_signing_hmac.key")
    if any(
        _inline_is_reparse(p)
        for p in (par_base, os.path.dirname(reg_p), os.path.dirname(key_p), key_p)
    ) or not os.path.isfile(key_p):
        return None
    return reg_p, key_p


def _inline_compute_registry_sig(kb: bytes, data: Dict[str, Any], lanes: Dict[str, Any]) -> str:
    import hashlib
    import hmac
    import json

    payload = {"version": int(data.get("version") or 1), "lanes": lanes}
    msg = b"nk-lane-registry-v1:" + json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
    return hmac.new(kb, msg, hashlib.sha256).hexdigest()


def _inline_lane_record_authorizes(rec: Any, cid: str) -> bool:
    import time

    if not isinstance(rec, dict) or rec.get("active") is not True:
        return False
    exp = rec.get("expires_at")
    if (
        exp is None
        or isinstance(exp, bool)
        or not isinstance(exp, (int, float))
        or float(exp) <= time.time()
    ):
        return False
    return cid == rec.get("owner_cid") or cid in (rec.get("authorized_cids") or ())


def _inline_verify_lane_hmac(ws_abs: str, lane_id: str, cid: str) -> bool:
    import hmac

    if not (
        _is_valid_inline_cid(cid)
        and not cid.lower().startswith("default_")
        and _is_valid_inline_cid(lane_id)
    ):
        return False
    paths = _inline_resolve_lane_paths(ws_abs)
    if paths is None:
        return False
    reg_p, key_p = paths
    reg_ex, data = _inline_read_dict_file(reg_p)
    if not reg_ex or not isinstance(data, dict):
        return False
    lanes = data.get("lanes")
    sig = str(data.get("registry_hmac") or "").lower()
    if not isinstance(lanes, dict) or len(sig) != 64:
        return False
    try:
        with open(key_p, "rb") as kfh:
            kb = kfh.read().strip()
        if not kb or not hmac.compare_digest(_inline_compute_registry_sig(kb, data, lanes), sig):
            return False
        return _inline_lane_record_authorizes(lanes.get(lane_id), cid)
    except (OSError, ValueError, TypeError):
        return False


def _inline_stop_hdir() -> Optional[str]:
    env_h = os.environ.get("NK_HOOKS_TEMP_DIR", "").strip()
    base = (
        ""
        if "%" in env_h
        else (
            env_h
            or os.environ.get("TEMP", "").strip()
            or os.environ.get("TMP", "").strip()
            or os.environ.get("TMPDIR", "").strip()
        )
    )
    if not base or _inline_is_reparse(base):
        return None
    hdir = os.path.normpath(base)
    hdir = hdir if os.path.basename(hdir).lower() == "nk_hooks" else os.path.join(hdir, "nk_hooks")
    return None if _inline_is_reparse(hdir) else hdir


_NON_ACTIVE_INLINE_Q_STATUSES = frozenset(
    (
        "COMPLETED",
        "FAILED",
        "REVOKED",
        "IDLE",
        "PAUSED_TIER_C",
        "PAUSED_LS_UNREACHABLE",
        "STOPPED",
    )
)
_NON_QUEUE_META_NAMES = frozenset(("queue_archives", "STOP_QUEUE", "night_orchestrator.pid"))


def _inline_qdir_entry_busy(ent: Any, cid: str, depth: int) -> bool:
    nm = ent.name
    if nm in _NON_QUEUE_META_NAMES or nm.lower().startswith("morning_report_"):
        return False
    if ent.is_dir(follow_symlinks=False):
        return depth == 0 and _inline_qdir_busy(ent.path, cid, depth=1)
    if not nm.endswith(".json"):
        return True
    ok, doc = _inline_read_dict_file(ent.path)
    if not ok or doc is None:
        return True
    st = str(doc.get("status") or "").strip().upper()
    return not st or st not in _NON_ACTIVE_INLINE_Q_STATUSES


def _inline_qdir_busy(qd: str, cid: str, depth: int = 0) -> bool:
    if os.path.islink(qd) or not os.path.isdir(qd):
        return True
    if os.path.lexists(os.path.join(qd, f"deferred_z2_{cid}.json")):
        return True
    if os.path.lexists(os.path.join(qd, "STOP_QUEUE")):
        return False
    try:
        with os.scandir(qd) as it:
            return any(_inline_qdir_entry_busy(ent, cid, depth) for ent in it)
    except OSError:
        return True


def _inline_queue_dirs() -> list[str]:
    la = _resolve_win32_localappdata()
    home_q = (
        os.path.join(os.path.expanduser("~"), ".local", "share", "nk_hub", "queues")
        if os.environ.get("HOME") or os.environ.get("USERPROFILE")
        else ""
    )
    qdirs = [os.path.join(la, "nk_hub", "queues")] + ([home_q] if home_q else [])
    for ek, sub in (("NK_TEST_EX06_ROOT", ("queues",)), ("XDG_DATA_HOME", ("nk_hub", "queues"))):
        if ev := os.environ.get(ek, "").strip():
            qdirs.append(os.path.join(ev, *sub))
    return qdirs


def _inline_stop_has_queues(hdir: str, cid: str) -> bool:
    if any(
        os.path.lexists(os.path.join(hdir, f"{p}_{cid}.json"))
        for p in ("stop_retry", "queue_cont", "deferred_z2")
    ):
        return True
    return any(_inline_qdir_busy(qd, cid) for qd in _inline_queue_dirs() if os.path.lexists(qd))


def _inline_env_stop_queue_present() -> bool:
    env_q = os.environ.get("NK_AUTONOMOUS_QUEUE_PATH", "").strip()
    if not env_q:
        return False
    q_par = env_q if os.path.isdir(env_q) else os.path.dirname(env_q)
    return bool(q_par and os.path.lexists(os.path.join(q_par, "STOP_QUEUE")))


def _inline_active_queue_has_worker(aq_path: str, cid: str) -> bool:
    if not cid or not os.path.lexists(aq_path):
        return False
    ok, doc = _inline_read_dict_file(aq_path)
    if not ok or doc is None:
        return True
    st = str(doc.get("status") or "").strip().upper()
    workers = doc.get("worker_cids")
    return st not in _NON_ACTIVE_INLINE_Q_STATUSES and isinstance(workers, dict) and cid in workers


def _inline_has_stop_queue_or_night(ws_root: str, cid: str) -> bool:
    """True se STOP_QUEUE o una coda notturna attiva per cid richiede routing al gate lento."""
    if os.path.lexists(os.path.join(ws_root, "STOP_QUEUE")) or _inline_env_stop_queue_present():
        return True
    import hashlib

    h12 = hashlib.sha256(
        os.path.realpath(ws_root).lower().replace("/", "\\").rstrip("\\").encode("utf-8")
    ).hexdigest()[:12]
    for qd in _inline_queue_dirs():
        sub = os.path.join(qd, h12)
        if os.path.lexists(os.path.join(qd, "STOP_QUEUE")) or os.path.lexists(
            os.path.join(sub, "STOP_QUEUE")
        ):
            return True
        if _inline_active_queue_has_worker(os.path.join(sub, "active_queue.json"), cid):
            return True
    return False


def _inline_pos_int(raw: Any, default: int) -> int:
    return raw if (isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1) else default


def _inline_acs_from_doc(doc: Any, prof: str, is_std: bool) -> Any:
    if not isinstance(doc, dict):
        return None
    if isinstance(profs := doc.get("profiles"), dict):
        blk = profs.get("standard" if is_std else prof) or (
            None if is_std else profs.get("generation")
        )
        return blk.get("autonomous_context_shield") if isinstance(blk, dict) else None
    return doc.get("autonomous_context_shield")


def _inline_stop_thresholds(hdir: Optional[str]) -> Tuple[int, int]:
    prof = os.environ.get("NK_MODEL_PROFILE", "generation").strip().lower() or "generation"
    is_std = prof in ("standard", "flash")
    def_tok, def_steps = (80_000, 85) if is_std else (250_000, 150)
    c_res = (
        _inline_read_dict_file(os.path.join(hdir, "acs_thresholds_cache.json"))
        if hdir
        else (False, None)
    )
    doc = c_res[1].get("doc") if isinstance(c_res[1], dict) else None
    acs = _inline_acs_from_doc(doc, prof, is_std)
    return (
        (
            _inline_pos_int(acs.get("z1_tokens"), def_tok),
            _inline_pos_int(acs.get("z2_steps"), def_steps),
        )
        if isinstance(acs, dict)
        else (def_tok, def_steps)
    )


def _inline_stop_z0_ok(
    fg: Optional[Dict[str, Any]], hdir: Optional[str] = None
) -> Tuple[bool, int]:
    if fg is None or fg.get("is_z3") is True:
        return False, -1
    ep = fg.get("compaction_epoch")
    if (
        isinstance(ep, bool)
        or not isinstance(ep, int)
        or ep < 0
        or any(fg.get(k) == ep for k in ("z2_pre_epoch", "z3_pre_epoch", "z3_post_epoch"))
    ):
        return False, -1
    max_tok, max_steps = _inline_stop_thresholds(hdir)
    toks, steps = fg.get("last_actual_tokens", 0), fg.get("steps", 0)
    ok_num = (
        isinstance(toks, int)
        and not isinstance(toks, bool)
        and toks < max_tok
        and isinstance(steps, int)
        and not isinstance(steps, bool)
        and steps < max_steps
    )
    return (True, ep) if ok_num else (False, -1)


def _inline_stop_tp(pay: Dict[str, Any], cid: str, is_def: bool) -> str:
    if (
        isinstance(raw_tp := pay.get("transcriptPath") or pay.get("transcript_path"), str)
        and raw_tp.strip()
    ):
        return raw_tp.strip()
    if is_def:
        return ""
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or os.path.expanduser("~")
    cand = os.path.join(
        os.path.realpath(os.path.expanduser(home)),
        ".gemini",
        "antigravity",
        "brain",
        cid,
        ".system_generated",
        "logs",
        "transcript.jsonl",
    )
    return cand if os.path.lexists(cand) else ""


def _inline_stop_idle_ok(hdir: str, cid: str, is_def: bool, pay: Dict[str, Any]) -> bool:
    fg_ex, fg_d = _inline_read_dict_file(os.path.join(hdir, f"fastguard_{cid}.json"))
    if fg_ex and not _inline_stop_z0_ok(fg_d, hdir)[0]:
        return False
    if not (tp := _inline_stop_tp(pay, cid, is_def)):
        return True
    try:
        st = os.lstat(tp)
    except OSError:
        return False
    if (
        stat.S_ISLNK(st.st_mode)
        or (getattr(st, "st_file_attributes", 0) & 0x400) != 0
        or not stat.S_ISREG(st.st_mode)
    ):
        return False
    ck_ex, ck = _inline_read_dict_file(os.path.join(hdir, f"stop_ckpt_{cid}.json"))
    z0_ok, ep = _inline_stop_z0_ok(fg_d, hdir)
    if (
        not z0_ok
        or not ck_ex
        or ck is None
        or ck.get("epoch") != ep
        or ck.get("size") != st.st_size
        or ck.get("mtime_ns") != st.st_mtime_ns
    ):
        return False
    return ck.get("spawned") is not False or ck.get("z0_idle") is True


def _inline_stop_cid(
    cid_arg: Optional[str], pay: Dict[str, Any], prod_scripts_dir: str
) -> Tuple[str, bool]:
    cid = next(
        (
            str(c)
            for c in (
                cid_arg,
                pay.get("conversationId"),
                pay.get("conversation_id"),
                _inline_env_cid(),
            )
            if _is_valid_inline_cid(c)
        ),
        None,
    )
    if cid is not None:
        return cid, cid.startswith("default_")
    import hashlib

    root_b = os.path.realpath(os.path.dirname(prod_scripts_dir)).lower().encode("utf-8")
    return f"default_{hashlib.sha256(root_b).hexdigest()[:10]}", True


def _inline_stop_term_reason(pay: Dict[str, Any]) -> str:
    raw = (
        pay.get("terminationReason")
        if "terminationReason" in pay
        else pay.get("termination_reason", "NO_TOOL_CALL")
    )
    return str(raw or "NO_TOOL_CALL").strip().upper() or "NO_TOOL_CALL"


def _inline_stop_is_early(pay: Dict[str, Any]) -> bool:
    cont = (
        pay.get("continuationActive")
        if "continuationActive" in pay
        else pay.get("continuation_active", False)
    ) is True
    tr = _inline_stop_term_reason(pay)
    return (
        cont
        or tr in ("ERROR", "USER_CANCELED", "INJECTED_RESPONSE")
        or tr.startswith(("MAX_", "TERMINAL_"))
    )


def _inline_stop_is_clean_idle(pay: Dict[str, Any]) -> bool:
    if _inline_stop_term_reason(pay) != "NO_TOOL_CALL" or any(
        pay.get(k)
        for k in (
            "content",
            "message",
            "response",
            "last_assistant_message",
            "lastAssistantMessage",
        )
    ):
        return False
    raw_idle = pay.get("fullyIdle") if "fullyIdle" in pay else pay.get("fully_idle", True)
    return (
        (raw_idle.strip().lower() in ("true", "1", "yes", "on"))
        if isinstance(raw_idle, str)
        else (bool(raw_idle) if isinstance(raw_idle, (bool, int)) else True)
    )


def _inline_stop_can_allow(pay: Dict[str, Any], hdir: str, cid: str, is_def: bool) -> bool:
    return (
        True
        if _inline_stop_is_early(pay)
        else (_inline_stop_is_clean_idle(pay) and _inline_stop_idle_ok(hdir, cid, is_def, pay))
    )


def _inline_stop_eligible(tokens: Sequence[str]) -> bool:
    return (
        bool(tokens)
        and tokens[0] == "stop-evidence"
        and not any(f.split("=", 1)[0] in ("-h", "--help", "--shadow") for f in tokens)
        and not os.environ.get("NK_HOOK_DEBUG", "").strip()
        and not os.environ.get("NK_AUTONOMOUS_QUEUE_PATH", "").strip()
    )


__all__ = []
