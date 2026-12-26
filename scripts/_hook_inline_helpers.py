#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Helper pure-stdlib per fast-path inline (-I -S -B) di nk_hook_gate.py (stdin pipe, JSON strict, Stop idle, Win32 LocalAppData)."""

from __future__ import annotations

import errno
import math
import os
import stat
import sys

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Dict, Optional, Sequence, Tuple

_CID_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
_PATH_CANONICAL_NAMES = frozenset({
    "targetfile", "path", "absolutepath", "filepath", "notebookpath", "file", "target",
    "searchpath", "searchdirectory", "directorypath",
})
_STG_PATH_CANONICAL_NAMES = frozenset({
    "targetfile", "path", "absolutepath", "filepath", "notebookpath", "file", "target",
})
_CMD_CHECK_KEYS = (
    "CommandLine", "command_line", "command", "cmd",
    "Content", "content", "CodeContent", "code_content",
    "Replacement", "replacement", "ReplacementContent", "replacement_content",
    "ReplacementChunks", "replacement_chunks", "new_string", "new_str",
    "ServerName", "server_name", "serverName", "ToolName", "mcp_tool_name", "mcpToolName",
)


def _inline_is_reparse(path_str: str) -> bool:
    try:
        st = os.lstat(path_str)
        return stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x0400) != 0
    except OSError as exc:
        return getattr(exc, "errno", None) != errno.ENOENT


def _is_valid_inline_cid(raw: Any) -> bool:
    return isinstance(raw, str) and 1 <= len(raw) <= 64 and all(ch in _CID_CHARS for ch in raw)


def _inline_env_cid() -> Optional[str]:
    return os.environ.get("NK_CONVERSATION_ID") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID")


def _win32_pipe_empty(fd: int, deadline_ms: float = 50.0) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import _winapi
        import msvcrt
        import time

        handle = msvcrt.get_osfhandle(fd)
        avail, _ = _winapi.PeekNamedPipe(handle, 0)
        if avail > 0:
            return False
        deadline = time.monotonic() + (max(1.0, float(deadline_ms)) / 1000.0)
        while time.monotonic() < deadline:
            time.sleep(0.002)
            avail, _ = _winapi.PeekNamedPipe(handle, 0)
            if avail > 0:
                return False
        return True
    except (ImportError, OSError):
        return False


def _inline_read_stdin_raw() -> Optional[str]:
    stream = sys.stdin
    if stream is None:
        return ""
    if sys.platform == "win32" and hasattr(stream, "fileno"):
        try:
            fd = stream.fileno()
            if (os.fstat(fd).st_mode & 0xF000) == 0x1000 and _win32_pipe_empty(fd):
                return ""
        except (OSError, ValueError):
            pass
    try:
        if (buf := getattr(stream, "buffer", None)) is not None:
            raw_b = buf.read()
            return raw_b.decode("utf-8", errors="replace") if isinstance(raw_b, (bytes, bytearray)) else str(raw_b or "")
        return stream.read()
    except OSError:
        return None


def _inline_restore_stdin(raw_stdin: str) -> None:
    import io

    sys.stdin = io.StringIO(raw_stdin)


def _inline_abort(raw_stdin: str) -> None:
    _inline_restore_stdin(raw_stdin)
    return None


def _json_depth_ok(val: Any, limit: int = 32) -> bool:
    stack: list[tuple[Any, int]] = [(val, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > limit:
            return False
        if isinstance(cur, dict):
            stack.extend((v, depth + 1) for v in cur.values())
        elif isinstance(cur, list):
            stack.extend((v, depth + 1) for v in cur)
    return True


def _inline_no_dup(pairs: list[tuple[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("dup")
        out[k] = v
    return out


def _finite_float(tok: str) -> float:
    val = float(tok)
    if not math.isfinite(val):
        raise ValueError("non_finite_float")
    return val


def _bad_json_const(tok: str) -> Any:
    raise ValueError(tok)


def _inline_json_stdlib(cleaned: str) -> Optional[Dict[str, Any]]:
    import json

    try:
        payload = json.loads(
            cleaned,
            object_pairs_hook=_inline_no_dup,
            parse_float=_finite_float,
            parse_constant=_bad_json_const,
        )
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None
    if not isinstance(payload, dict) or not _json_depth_ok(payload, 32):
        return None
    return payload


def _inline_json_fast(cleaned: str) -> Optional[Dict[str, Any]]:
    try:
        import _json
    except ImportError:
        return _inline_json_stdlib(cleaned)
    ctx = type(
        "_JCtx",
        (),
        {
            "object_hook": None,
            "parse_float": staticmethod(_finite_float),
            "parse_int": int,
            "parse_constant": staticmethod(_bad_json_const),
            "strict": True,
            "object_pairs_hook": staticmethod(_inline_no_dup),
        },
    )()
    try:
        payload, end_i = _json.make_scanner(ctx)(cleaned, 0)
    except Exception:
        return None
    if end_i != len(cleaned) or not isinstance(payload, dict) or not _json_depth_ok(payload, 32):
        return None
    return payload


def _parse_inline_json_dict(raw_stdin: str) -> Optional[Dict[str, Any]]:
    cleaned = raw_stdin.lstrip("\ufeff").strip()
    if not cleaned or cleaned == "{}":
        return {}
    return _inline_json_fast(cleaned)


def _resolve_win32_localappdata(env: Optional[Dict[str, str]] = None) -> str:
    import tempfile

    eff_env = os.environ if env is None else env
    raw_env = (eff_env.get("LOCALAPPDATA") or "").strip()
    if sys.platform != "win32":
        return raw_env or os.path.expanduser("~/.local/share")
    sh_path = ""
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(260)
        if ctypes.WinDLL("shell32", use_last_error=True).SHGetFolderPathW(None, 0x001C, None, 0, buf) == 0:
            sh_path = buf.value.strip()
    except (ImportError, OSError, AttributeError):
        sh_path = ""
    if raw_env:
        try:
            env_real = os.path.normcase(os.path.realpath(raw_env))
            tmp_roots = [os.path.realpath(tempfile.gettempdir())]
            if sh_path:
                tmp_roots.append(os.path.realpath(os.path.join(sh_path, "Temp")))
            if any(env_real.startswith(os.path.normcase(tr).rstrip(os.sep) + os.sep) for tr in tmp_roots):
                return raw_env
        except OSError:
            pass
    return sh_path or raw_env or os.path.join(os.path.expanduser("~"), "AppData", "Local")


def _is_checked_path_key(key: Any, key_tuple: Tuple[str, ...], canonical_set: frozenset[str]) -> bool:
    if not isinstance(key, str):
        return False
    return key in key_tuple or key.strip().lower().replace("_", "") in canonical_set


def _validate_checked_path_val(val: Any) -> Tuple[bool, Optional[str]]:
    if val is None or val == "":
        return True, None
    if isinstance(val, bool) or not isinstance(val, str) or "\x00" in val:
        return False, None
    if val != val.strip() or val != val.rstrip(". "):
        return False, None
    return True, val


def _inline_extract_checked_paths(
    args: Dict[str, Any], key_tuple: Tuple[str, ...], *, staging_mode: bool = False,
) -> Optional[list[str]]:
    if staging_mode and any(args.get(k) not in (None, "", []) for k in _CMD_CHECK_KEYS):
        return None
    canonical_set = _STG_PATH_CANONICAL_NAMES if staging_mode else _PATH_CANONICAL_NAMES
    found: list[str] = []
    for k, val in args.items():
        if not _is_checked_path_key(k, key_tuple, canonical_set):
            continue
        ok, clean_val = _validate_checked_path_val(val)
        if not ok:
            return None
        if clean_val is not None:
            found.append(clean_val)
    if staging_mode and len(set(found)) != 1:
        return None
    return found


def _has_unsafe_stg_seg(norm: str) -> bool:
    for raw_p in norm.split("/"):
        if not raw_p or raw_p == ".":
            continue
        stripped = raw_p.rstrip(". ")
        if not stripped or stripped in ("..", ".wal"):
            return True
    return False


def _inline_stg_target(
    args: Dict[str, Any], target_keys: Tuple[str, ...], sensitive_tokens: Tuple[str, ...],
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


def _inline_read_dict_file(path_str: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    if not os.path.lexists(path_str):
        return False, None
    if _inline_is_reparse(path_str) or not os.path.isfile(path_str):
        return True, None
    try:
        with open(path_str, "r", encoding="utf-8") as fh:
            return True, _parse_inline_json_dict(fh.read())
    except OSError:
        return True, None


def _inline_resolve_lane_paths(ws_abs: str) -> Optional[Tuple[str, str]]:
    import hashlib
    import tempfile

    par_raw = os.environ.get("NK_PARALLEL_DIR", "").strip()
    if par_raw and "%" in par_raw:
        return None
    par_base = par_raw or os.path.join(tempfile.gettempdir(), "nk_parallel")
    la_base = _resolve_win32_localappdata()
    h12 = hashlib.sha256(os.path.realpath(ws_abs).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:12]
    reg_p = os.path.join(par_base, h12, "lane_registry.json")
    key_p = os.path.join(la_base, "nk_hub", "report_signing_hmac.key")
    if any(_inline_is_reparse(p) for p in (par_base, os.path.dirname(reg_p), os.path.dirname(key_p), key_p)) or not os.path.isfile(key_p):
        return None
    return reg_p, key_p


def _inline_compute_registry_sig(kb: bytes, data: Dict[str, Any], lanes: Dict[str, Any]) -> str:
    import hashlib
    import hmac
    import json

    payload = {"version": int(data.get("version") or 1), "lanes": lanes}
    msg = b"nk-lane-registry-v1:" + json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hmac.new(kb, msg, hashlib.sha256).hexdigest()


def _inline_lane_record_authorizes(rec: Any, cid: str) -> bool:
    import time

    if not isinstance(rec, dict) or rec.get("active") is not True:
        return False
    exp = rec.get("expires_at")
    if exp is None or isinstance(exp, bool) or not isinstance(exp, (int, float)) or float(exp) <= time.time():
        return False
    return cid == rec.get("owner_cid") or cid in (rec.get("authorized_cids") or ())


def _inline_verify_lane_hmac(ws_abs: str, lane_id: str, cid: str) -> bool:
    import hmac

    if not (_is_valid_inline_cid(cid) and not cid.lower().startswith("default_") and _is_valid_inline_cid(lane_id)):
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
    base = "" if "%" in env_h else (env_h or os.environ.get("TEMP", "").strip() or os.environ.get("TMP", "").strip() or os.environ.get("TMPDIR", "").strip())
    if not base or _inline_is_reparse(base):
        return None
    hdir = os.path.normpath(base)
    hdir = hdir if os.path.basename(hdir).lower() == "nk_hooks" else os.path.join(hdir, "nk_hooks")
    return None if _inline_is_reparse(hdir) else hdir


_NON_ACTIVE_INLINE_Q_STATUSES = frozenset((
    "COMPLETED", "FAILED", "REVOKED", "IDLE", "PAUSED_TIER_C", "PAUSED_LS_UNREACHABLE", "STOPPED",
))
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
    home_q = os.path.join(os.path.expanduser("~"), ".local", "share", "nk_hub", "queues") if os.environ.get("HOME") or os.environ.get("USERPROFILE") else ""
    qdirs = [os.path.join(la, "nk_hub", "queues")] + ([home_q] if home_q else [])
    for ek, sub in (("NK_TEST_EX06_ROOT", ("queues",)), ("XDG_DATA_HOME", ("nk_hub", "queues"))):
        if ev := os.environ.get(ek, "").strip():
            qdirs.append(os.path.join(ev, *sub))
    return qdirs


def _inline_stop_has_queues(hdir: str, cid: str) -> bool:
    if any(os.path.lexists(os.path.join(hdir, f"{p}_{cid}.json")) for p in ("stop_retry", "queue_cont", "deferred_z2")):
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

    h12 = hashlib.sha256(os.path.realpath(ws_root).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:12]
    for qd in _inline_queue_dirs():
        sub = os.path.join(qd, h12)
        if os.path.lexists(os.path.join(qd, "STOP_QUEUE")) or os.path.lexists(os.path.join(sub, "STOP_QUEUE")):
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
        blk = profs.get("standard" if is_std else prof) or (None if is_std else profs.get("generation"))
        return blk.get("autonomous_context_shield") if isinstance(blk, dict) else None
    return doc.get("autonomous_context_shield")


def _inline_stop_thresholds(hdir: Optional[str]) -> Tuple[int, int]:
    prof = os.environ.get("NK_MODEL_PROFILE", "generation").strip().lower() or "generation"
    is_std = prof in ("standard", "flash")
    def_tok, def_steps = (80_000, 85) if is_std else (250_000, 150)
    c_res = _inline_read_dict_file(os.path.join(hdir, "acs_thresholds_cache.json")) if hdir else (False, None)
    doc = c_res[1].get("doc") if isinstance(c_res[1], dict) else None
    acs = _inline_acs_from_doc(doc, prof, is_std)
    return (_inline_pos_int(acs.get("z1_tokens"), def_tok), _inline_pos_int(acs.get("z2_steps"), def_steps)) if isinstance(acs, dict) else (def_tok, def_steps)


def _inline_stop_z0_ok(fg: Optional[Dict[str, Any]], hdir: Optional[str] = None) -> Tuple[bool, int]:
    if fg is None or fg.get("is_z3") is True:
        return False, -1
    ep = fg.get("compaction_epoch")
    if isinstance(ep, bool) or not isinstance(ep, int) or ep < 0 or any(fg.get(k) == ep for k in ("z2_pre_epoch", "z3_pre_epoch", "z3_post_epoch")):
        return False, -1
    max_tok, max_steps = _inline_stop_thresholds(hdir)
    toks, steps = fg.get("last_actual_tokens", 0), fg.get("steps", 0)
    ok_num = isinstance(toks, int) and not isinstance(toks, bool) and toks < max_tok and isinstance(steps, int) and not isinstance(steps, bool) and steps < max_steps
    return (True, ep) if ok_num else (False, -1)


def _inline_stop_tp(pay: Dict[str, Any], cid: str, is_def: bool) -> str:
    if isinstance(raw_tp := pay.get("transcriptPath") or pay.get("transcript_path"), str) and raw_tp.strip():
        return raw_tp.strip()
    if is_def:
        return ""
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or os.path.expanduser("~")
    cand = os.path.join(os.path.realpath(os.path.expanduser(home)), ".gemini", "antigravity", "brain", cid, ".system_generated", "logs", "transcript.jsonl")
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
    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400) != 0 or not stat.S_ISREG(st.st_mode):
        return False
    ck_ex, ck = _inline_read_dict_file(os.path.join(hdir, f"stop_ckpt_{cid}.json"))
    z0_ok, ep = _inline_stop_z0_ok(fg_d, hdir)
    if not z0_ok or not ck_ex or ck is None or ck.get("epoch") != ep or ck.get("size") != st.st_size or ck.get("mtime_ns") != st.st_mtime_ns:
        return False
    return ck.get("spawned") is not False or ck.get("z0_idle") is True


def _inline_stop_cid(cid_arg: Optional[str], pay: Dict[str, Any], prod_scripts_dir: str) -> Tuple[str, bool]:
    cid = next((str(c) for c in (cid_arg, pay.get("conversationId"), pay.get("conversation_id"), _inline_env_cid()) if _is_valid_inline_cid(c)), None)
    if cid is not None:
        return cid, cid.startswith("default_")
    import hashlib

    return f"default_{hashlib.sha256(os.path.realpath(os.path.dirname(prod_scripts_dir)).lower().encode('utf-8')).hexdigest()[:10]}", True


def _inline_stop_term_reason(pay: Dict[str, Any]) -> str:
    raw = pay.get("terminationReason") if "terminationReason" in pay else pay.get("termination_reason", "NO_TOOL_CALL")
    return str(raw or "NO_TOOL_CALL").strip().upper() or "NO_TOOL_CALL"


def _inline_stop_is_early(pay: Dict[str, Any]) -> bool:
    cont = (pay.get("continuationActive") if "continuationActive" in pay else pay.get("continuation_active", False)) is True
    tr = _inline_stop_term_reason(pay)
    return cont or tr in ("ERROR", "USER_CANCELED", "INJECTED_RESPONSE") or tr.startswith(("MAX_", "TERMINAL_"))


def _inline_stop_is_clean_idle(pay: Dict[str, Any]) -> bool:
    if _inline_stop_term_reason(pay) != "NO_TOOL_CALL" or any(pay.get(k) for k in ("content", "message", "response", "last_assistant_message", "lastAssistantMessage")):
        return False
    raw_idle = pay.get("fullyIdle") if "fullyIdle" in pay else pay.get("fully_idle", True)
    return (raw_idle.strip().lower() in ("true", "1", "yes", "on")) if isinstance(raw_idle, str) else (bool(raw_idle) if isinstance(raw_idle, (bool, int)) else True)


def _inline_stop_can_allow(pay: Dict[str, Any], hdir: str, cid: str, is_def: bool) -> bool:
    return True if _inline_stop_is_early(pay) else (_inline_stop_is_clean_idle(pay) and _inline_stop_idle_ok(hdir, cid, is_def, pay))


def _inline_stop_eligible(tokens: Sequence[str]) -> bool:
    return (
        bool(tokens)
        and tokens[0] == "stop-evidence"
        and not any(f.split("=", 1)[0] in ("-h", "--help", "--shadow") for f in tokens)
        and not os.environ.get("NK_HOOK_DEBUG", "").strip()
        and not os.environ.get("NK_AUTONOMOUS_QUEUE_PATH", "").strip()
    )
