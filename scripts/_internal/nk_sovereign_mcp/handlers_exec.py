# -*- coding: utf-8 -*-
"""Esecutore Job Object Win32 (KILL_ON_CLOSE), sanitizzazione env, prove DAST/report e ricevute MCP (pure stdlib -S)."""

from __future__ import annotations

import ctypes, json, math, os, re, subprocess, sys, tempfile, threading, time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common.command_ledger import (
    append_ledger_entry, read_ledger_tail as _cl_read_ledger_tail,
    resolve_command_ledger_path, sign_report_payload, verify_command_ledger, verify_report_payload,  # noqa: F401
)
from _internal.nk_common.io import is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook, win_long_path  # noqa: F401
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12  # noqa: F401

_JOB_EXTENDED_LIMIT_INFO, _JOB_KILL_ON_CLOSE, _CREATE_SUSPENDED, _TH32CS_SNAPTHREAD, _THREAD_SUSPEND_RESUME = 9, 0x00002000, 0x00000004, 0x00000004, 0x0002
_K32_LOCK, _K32_SINGLETON, _K32_INITIALIZED = threading.Lock(), None, False
_CLEAN_ENV_KEEP_EXACT = (
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE",
    "HOMEDRIVE", "HOMEPATH", "APPDATA", "SYSTEMDRIVE", "PROGRAMDATA",
    "NK_GOVERNANCE_HMAC_KEY_PATH", "NK_GOVERNANCE_NONCE_STORE_PATH", "NK_TENSOR_RSI_HMAC_KEY_PATH",
    "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_COMMAND_LEDGER_PATH",
    "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_COMMIT_TRAIN_DIR", "NK_EVIDENCE_CACHE_DIR", "NK_MODEL_PROFILE",
    "NK_PARALLEL_DIR", "NK_HOOKS_TEMP_DIR", "NK_HOLDOUT_DIR", "NK_ROLLBACK_SNAPSHOTS_DIR", "NK_GIT_PUSH_LEDGER_PATH",
)
_CLEAN_ENV_KEEP_PREFIXES = ("NK_AUTONOMOUS_QUEUE_",)
_VALID_STATUSES = frozenset({"OK", "DENIED", "BLOCKED", "ERROR"})
_VALID_TIERS = frozenset({"TIER_A", "TIER_B", "TIER_C", "TIER_REDLINE"})
_MAX_STREAM_CHARS, _WIN32_NO_WINDOW = 65536, 0x08000200


class _BasicLimitInfo(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32), ("SchedulingClass", ctypes.c_uint32),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOp", "WriteOp", "OtherOp", "ReadXfer", "WriteXfer", "OtherXfer")]


class _ExtendedLimitInfo(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInfo), ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _ThreadEntry32(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32), ("th32ThreadID", ctypes.c_uint32),
        ("th32OwnerProcessID", ctypes.c_uint32), ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long), ("dwFlags", ctypes.c_uint32),
    ]


def _win32_kernel32() -> Any:
    """Restituisce il singleton ctypes kernel32 configurato su Win32 o None altrove."""
    global _K32_SINGLETON, _K32_INITIALIZED
    if sys.platform != "win32":
        return None
    if _K32_INITIALIZED:
        return _K32_SINGLETON
    with _K32_LOCK:
        if _K32_INITIALIZED:
            return _K32_SINGLETON
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        sigs = (
            ("CreateJobObjectW", [ctypes.c_void_p, ctypes.c_wchar_p], ctypes.c_void_p),
            ("SetInformationJobObject", [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32], ctypes.c_bool),
            ("AssignProcessToJobObject", [ctypes.c_void_p, ctypes.c_void_p], ctypes.c_bool),
            ("TerminateJobObject", [ctypes.c_void_p, ctypes.c_uint32], ctypes.c_bool),
            ("CloseHandle", [ctypes.c_void_p], ctypes.c_bool),
            ("CreateToolhelp32Snapshot", [ctypes.c_uint32, ctypes.c_uint32], ctypes.c_void_p),
            ("Thread32First", [ctypes.c_void_p, ctypes.POINTER(_ThreadEntry32)], ctypes.c_bool),
            ("Thread32Next", [ctypes.c_void_p, ctypes.POINTER(_ThreadEntry32)], ctypes.c_bool),
            ("OpenThread", [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32], ctypes.c_void_p),
            ("ResumeThread", [ctypes.c_void_p], ctypes.c_uint32),
        )
        for name, argt, rest in sigs:
            fn = getattr(k32, name)
            fn.argtypes, fn.restype = argt, rest
        _K32_SINGLETON, _K32_INITIALIZED = k32, True
        return _K32_SINGLETON


def _create_kill_job(k32: Any) -> Optional[int]:
    """Crea un Job Object Win32 con terminazione automatica alla chiusura dell'handle."""
    if k32 is None or not (h_job := k32.CreateJobObjectW(None, None)):
        return None
    info = _ExtendedLimitInfo()
    info.BasicLimitInformation.LimitFlags = _JOB_KILL_ON_CLOSE
    if not k32.SetInformationJobObject(h_job, _JOB_EXTENDED_LIMIT_INFO, ctypes.byref(info), ctypes.sizeof(info)):
        k32.CloseHandle(h_job)
        return None
    return int(h_job)


def _close_job(k32: Any, h_job: Optional[int], terminate: bool = False) -> None:
    if k32 is None or not h_job:
        return
    if terminate:
        k32.TerminateJobObject(ctypes.c_void_p(h_job), 1)
    k32.CloseHandle(ctypes.c_void_p(h_job))


def _resume_single_thread(k32: Any, tid: int) -> bool:
    h_th = k32.OpenThread(_THREAD_SUSPEND_RESUME, False, tid)
    if not h_th:
        return False
    try:
        return k32.ResumeThread(ctypes.c_void_p(h_th)) != 0xFFFFFFFF
    finally:
        k32.CloseHandle(ctypes.c_void_p(h_th))


def _resume_process_threads(k32: Any, pid: int) -> bool:
    if k32 is None or pid <= 0:
        return False
    snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return False
    resumed = False
    try:
        te = _ThreadEntry32()
        te.dwSize = ctypes.sizeof(_ThreadEntry32)
        ok = bool(k32.Thread32First(ctypes.c_void_p(snap), ctypes.byref(te)))
        while ok:
            if te.th32OwnerProcessID == pid and _resume_single_thread(k32, int(te.th32ThreadID)):
                resumed = True
            ok = bool(k32.Thread32Next(ctypes.c_void_p(snap), ctypes.byref(te)))
    finally:
        k32.CloseHandle(ctypes.c_void_p(snap))
    return resumed


def _safe_kill_proc(proc: subprocess.Popen[str]) -> None:
    try:
        proc.kill()
    except OSError:
        return


def _close_proc_pipes(proc: subprocess.Popen[str]) -> None:
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


def _popen_sandboxed(cmd: Sequence[str], eff_cwd: str, env: Dict[str, str], cflags: int, stdin_text: Optional[str]) -> subprocess.Popen[str]:
    return subprocess.Popen(
        list(cmd), cwd=eff_cwd, env=env, stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", shell=False, creationflags=cflags,
    )


def _abort_unassigned_proc(proc: subprocess.Popen[str], msg: str) -> None:
    try:
        _safe_kill_proc(proc)
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass
    finally:
        _close_proc_pipes(proc)
    raise OSError(msg)


def _spawn_in_job(cmd: Sequence[str], eff_cwd: str, env: Dict[str, str], cflags: int, stdin_text: Optional[str], k32: Any, h_job: Optional[int]) -> subprocess.Popen[str]:
    if sys.platform != "win32":
        return _popen_sandboxed(cmd, eff_cwd, env, cflags, stdin_text)
    if k32 is None or not h_job:
        raise OSError("Win32 Job Object creation failed (fail-closed).")
    proc = _popen_sandboxed(cmd, eff_cwd, env, cflags | _CREATE_SUSPENDED, stdin_text)
    proc_h = getattr(proc, "_handle", None)
    if not (proc_h and k32.AssignProcessToJobObject(ctypes.c_void_p(h_job), ctypes.c_void_p(int(proc_h)))):
        _abort_unassigned_proc(proc, "AssignProcessToJobObject failed on suspended process (fail-closed).")
    if _resume_process_threads(k32, proc.pid):
        return proc
    try:
        _safe_kill_proc(proc)
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass
    finally:
        _close_proc_pipes(proc)
    fb_proc = _popen_sandboxed(cmd, eff_cwd, env, cflags, stdin_text)
    fb_h = getattr(fb_proc, "_handle", None)
    if not (fb_h and k32.AssignProcessToJobObject(ctypes.c_void_p(h_job), ctypes.c_void_p(int(fb_h)))):
        _abort_unassigned_proc(fb_proc, "AssignProcessToJobObject failed on fallback process (fail-closed).")
    return fb_proc


def exec_in_win32_job(cmd: Sequence[str], eff_cwd: str, env: Dict[str, str], cflags: int, timeout_sec: float, stdin_text: Optional[str] = None) -> Tuple[int, bool, str, str]:
    """Esegue un sottoprocesso in Job Object Win32 con cleanup deterministico e fail-closed."""
    k32 = _win32_kernel32()
    h_job = _create_kill_job(k32)
    proc: Optional[subprocess.Popen[str]] = None
    try:
        if sys.platform == "win32" and (k32 is None or not h_job):
            raise OSError("Win32 Job Object unavailable (fail-closed).")
        proc = _spawn_in_job(cmd, eff_cwd, env, cflags, stdin_text, k32, h_job)
        out_raw, err_raw = proc.communicate(input=stdin_text, timeout=timeout_sec)
        return (1 if proc.returncode is None else int(proc.returncode)), False, out_raw or "", err_raw or ""
    except subprocess.TimeoutExpired:
        _close_job(k32, h_job, terminate=True)
        h_job = None
        if proc is None:
            return 124, True, "", "[TIMEOUT]"
        _safe_kill_proc(proc)
        try:
            rem_out, rem_err = proc.communicate(timeout=2.0)
        except subprocess.TimeoutExpired:
            _close_proc_pipes(proc)
            rem_out, rem_err = "", ""
        return 124, True, rem_out or "", f"{rem_err or ''}\n[TIMEOUT] Limite {timeout_sec}s superato.".strip()
    except OSError as exc:
        return 127, False, "", f"{type(exc).__name__}: {exc}"
    finally:
        _close_job(k32, h_job, terminate=False)


def _should_keep_env_var(key: str) -> bool:
    return key in _CLEAN_ENV_KEEP_EXACT or key.startswith(_CLEAN_ENV_KEEP_PREFIXES)


def build_clean_env(repo_root: Path) -> Dict[str, str]:
    """Costruisce ambiente sanitizzato UTF-8 senza percorsi staging in PYTHONPATH."""
    env = {k: v for k, v in os.environ.items() if _should_keep_env_var(k)}
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "PYTHONPATH": str((repo_root / "scripts").resolve())})
    return env


def _bound_text(raw: Optional[str]) -> str:
    txt = str(raw or "")
    return txt if len(txt) <= _MAX_STREAM_CHARS else txt[:_MAX_STREAM_CHARS] + "\n...[TRUNCATED]"


def _try_decode_json_dict(decoder: json.JSONDecoder, clean: str, idx: int) -> Optional[Dict[str, Any]]:
    try:
        obj, end = decoder.raw_decode(clean, idx)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) and not clean[end:].strip() else None


def _parse_stdout_json(stdout_txt: str) -> Optional[Dict[str, Any]]:
    clean = stdout_txt.strip()
    if not clean:
        return None
    decoder = json.JSONDecoder(object_pairs_hook=lambda p: no_dup_pairs_hook(p, exc_cls=ValueError))
    offsets = ([0] if clean.startswith("{") else []) + [m.start() + 1 for m in re.finditer(r"\n\{", clean)]
    return next((obj for idx in reversed(offsets) if (obj := _try_decode_json_dict(decoder, clean, idx)) is not None), None)


def run_sandboxed_cmd(cmd: Sequence[str], repo_root: Path, *, cwd: Optional[Path] = None, timeout_sec: float = 120.0, stdin_text: Optional[str] = None) -> Dict[str, Any]:
    """Esegue un comando shell=False in Job Object Win32 con timeout e stream limitati."""
    eff_timeout, eff_cwd = min(300.0, max(1.0, float(timeout_sec))), str(cwd or Path(tempfile.gettempdir()))
    cflags = _WIN32_NO_WINDOW if sys.platform == "win32" else 0
    rc, timed_out, out_raw, err_raw = exec_in_win32_job(cmd, eff_cwd, build_clean_env(repo_root), cflags, eff_timeout, stdin_text=stdin_text)
    return {"exit_code": rc, "timed_out": timed_out, "stdout": _bound_text(out_raw), "stderr": _bound_text(err_raw), "parsed_json": _parse_stdout_json(out_raw)}


def _resolve_pinned_mcp_entrypoint() -> Tuple[Path, Path]:
    hub_scripts = Path(__file__).resolve().parents[2]
    if any(part.lower() == ".staging" for part in hub_scripts.parts):
        raise ValueError(f"hub_scripts non puo risiedere in .staging: {hub_scripts}")
    if is_reparse_entry(hub_scripts):
        raise ValueError(f"Reparse point vietato su hub_scripts: {hub_scripts}")
    mcp_py = hub_scripts / "nk_sovereign_mcp.py"
    if is_reparse_entry(mcp_py) or not mcp_py.is_file():
        raise ValueError(f"nk_sovereign_mcp.py assente o reparse: {mcp_py}")
    return hub_scripts.parent, mcp_py


def _coerce_opt_report_arg(val: Any) -> Any:
    return str(val) if isinstance(val, Path) else val


def run_token_broker_worker(
    repo_root: Path, *, conv_id: str, lane_id: Optional[str] = None, milestone: Optional[str] = None,
    dast_report: Any = None, rsi_report: Any = None, dry_run: bool = False,
    reason: str = "Sovereign Broker Tier B attested promotion", git_sync: bool = False,
    verify_baseline: bool = False, keep_staging: bool = False, timeout_sec: float = 240.0,
) -> Dict[str, Any]:
    """Esegue TokenBroker.evaluate_and_promote in sottoprocesso -I -S -B -u fresco con _AntiStagingFinder."""
    hub_root, mcp_py = _resolve_pinned_mcp_entrypoint()
    cmd = [sys.executable, "-I", "-S", "-B", "-u", "-X", "utf8", str(mcp_py), "--repo-root", str(hub_root), "--broker-worker"]
    payload = {
        "repo_root": str(Path(repo_root).resolve()), "conv_id": conv_id, "lane_id": lane_id, "milestone": milestone,
        "dast_report": _coerce_opt_report_arg(dast_report), "rsi_report": _coerce_opt_report_arg(rsi_report),
        "dry_run": bool(dry_run), "reason": reason, "git_sync": bool(git_sync),
        "verify_baseline": bool(verify_baseline), "keep_staging": bool(keep_staging),
    }
    res = run_sandboxed_cmd(cmd, hub_root, timeout_sec=timeout_sec, stdin_text=json.dumps(payload, ensure_ascii=False))
    if isinstance(parsed := res.get("parsed_json"), dict):
        return parsed
    return {"status": "ERROR", "exit_code": int(res.get("exit_code") or 1), "reason": _clean_str(res.get("stderr") or res.get("stdout"), "broker_worker_invalid_output", 240)}


def read_ledger_tail(repo_root: Path, limit: int = 10) -> Dict[str, Any]:
    """Legge le ultime N voci del command ledger verificando la catena HMAC."""
    return _cl_read_ledger_tail(repo_root, tail_limit=limit)


def _normalize_status_and_tier(status: str, tier: str) -> Tuple[str, str]:
    up_st, up_tier = str(status or "ERROR").strip().upper(), str(tier or "TIER_A").strip().upper()
    if up_st == "TIER_REDLINE_BLOCKED":
        return "BLOCKED", "TIER_REDLINE"
    if up_st == "REQUIRES_HUMAN_TIER_C":
        up_st = "BLOCKED"
    return (up_st if up_st in _VALID_STATUSES else "ERROR"), (up_tier if up_tier in _VALID_TIERS else "TIER_A")


def _clean_str(val: Any, default: str = "", max_len: int = 0) -> str:
    txt = ("" if val is None else str(val)).strip()
    out = txt if txt else default
    return out[:max_len] if max_len > 0 else out


def _extract_ledger_seq_hash(led: Mapping[str, Any], details: Dict[str, Any]) -> Tuple[int, str, bool]:
    seq_v, rec_h = int(led.get("seq", 0)), _clean_str(led.get("record_hash"))
    if seq_v > 0 and rec_h:
        return seq_v, rec_h, True
    details["ledger_error"] = "ledger_entry_incomplete"
    return 0, "", False


def _try_append_ledger(repo_root: Path, eff_cid: str, eff_tool: str, eff_lane: str, exit_code: int, eff_stg: str, eff_st: str, eff_tier: str, reason: str, details: Dict[str, Any]) -> Tuple[int, str, bool]:
    try:
        led = append_ledger_entry(repo_root, conv_id=eff_cid, tool_name=eff_tool, lane_id=eff_lane, exit_code=exit_code, staging_manifest_sha256=eff_stg, status=eff_st, meta={"tier": eff_tier, "reason": _clean_str(reason, "ok", 120)})
    except (OSError, ValueError, TimeoutError) as exc:
        details["ledger_error"] = str(exc)
        return 0, "", False
    return _extract_ledger_seq_hash(led, details)


def _apply_receipt_ledger(repo_root: Path, eff_cid: str, eff_tool: str, eff_lane: str, eff_rc: int, eff_stg: str, eff_st: str, eff_tier: str, eff_reason: str, eff_details: Dict[str, Any]) -> Tuple[int, str, str, int, str]:
    seq_num, rec_hash, led_ok = _try_append_ledger(repo_root, eff_cid, eff_tool, eff_lane, eff_rc, eff_stg, eff_st, eff_tier, eff_reason, eff_details)
    if led_ok or eff_st != "OK":
        return seq_num, rec_hash, eff_st, eff_rc, eff_reason
    return seq_num, rec_hash, "ERROR", (eff_rc if eff_rc != 0 else 1), f"ledger_append_failed:{eff_details.get('ledger_error', 'unknown')}"


def build_signed_mcp_receipt(
    repo_root: Path, *, tool_name: str, status: str, conv_id: str, lane_id: str = "", tier: str = "TIER_A",
    exit_code: int = 0, reason: str = "ok", staging_manifest_sha256: str = "",
    details: Optional[Mapping[str, Any]] = None, log_ledger: bool = True, ledger_seq: Optional[int] = None, ledger_hash: str = "",
) -> Dict[str, Any]:
    """Costruisce, registra nel ledger e firma HMAC-SHA256 una ricevuta SovereignMCPReceiptV1."""
    eff_st, eff_tier = _normalize_status_and_tier(status, tier)
    eff_tool, eff_cid, eff_lane = _clean_str(tool_name, "unknown", 64), _clean_str(conv_id, "mcp_anonymous", 64), _clean_str(lane_id)
    raw_stg = _clean_str(staging_manifest_sha256).lower()
    eff_stg = raw_stg if (raw_stg and is_valid_sha256_hex(raw_stg)) else ""
    eff_details, eff_rc, eff_reason = (dict(details) if isinstance(details, Mapping) else {}), int(exit_code), _clean_str(reason, "ok")
    seq_num, rec_hash = (max(0, int(ledger_seq)) if ledger_seq is not None else 0), _clean_str(ledger_hash)
    if log_ledger and ledger_seq is None:
        seq_num, rec_hash, eff_st, eff_rc, eff_reason = _apply_receipt_ledger(repo_root, eff_cid, eff_tool, eff_lane, eff_rc, eff_stg, eff_st, eff_tier, eff_reason, eff_details)
    body: Dict[str, Any] = {
        "schema_version": "v1", "tool_name": eff_tool, "status": eff_st, "conv_id": eff_cid, "lane_id": eff_lane,
        "tier": eff_tier, "exit_code": eff_rc, "reason": eff_reason, "ledger_seq": seq_num, "ledger_record_hash": rec_hash,
        "staging_manifest_sha256": eff_stg, "details": eff_details, "timestamp_utc": time.time(),
    }
    return sign_report_payload("mcp", body, repo_root, eff_stg)


def _coerce_broker_details(raw_det: Any) -> Dict[str, Any]:
    eff_det = dict(raw_det) if isinstance(raw_det, Mapping) else {}
    eff_det.setdefault("action", "dry_run" if eff_det.get("dry_run") else "promote")
    return eff_det


def _adapt_blocked_broker_receipt(repo_root: Path, broker_res: Mapping[str, Any], raw_status: str, stg_sha: str, conv_id: str, lane_id: str) -> Dict[str, Any]:
    raw_tier = _clean_str(broker_res.get("tier"), "TIER_C").upper()
    eff_tier = "TIER_REDLINE" if (raw_status == "TIER_REDLINE_BLOCKED" or raw_tier == "TIER_REDLINE") else "TIER_C"
    det = {k: v for k, v in broker_res.items() if k != "report_signature"}
    det.setdefault("action", "promote")
    return build_signed_mcp_receipt(
        repo_root, tool_name="nk_promote_and_refreeze", status="BLOCKED", conv_id=conv_id, lane_id=lane_id,
        tier=eff_tier, exit_code=2, reason=_clean_str(broker_res.get("reason"), raw_status), staging_manifest_sha256=stg_sha, details=det, log_ledger=True,
    )


def adapt_broker_receipt(repo_root: Path, broker_res: Mapping[str, Any], *, conv_id: str, lane_id: str = "") -> Dict[str, Any]:
    """Normalizza l'esito di TokenBroker in ricevuta MCP firmata (mappando Tier C / Redline su BLOCKED)."""
    raw_status, stg_sha = _clean_str(broker_res.get("status"), "ERROR").upper(), _clean_str(broker_res.get("staging_manifest_sha256"))
    if raw_status in ("REQUIRES_HUMAN_TIER_C", "TIER_REDLINE_BLOCKED"):
        return _adapt_blocked_broker_receipt(repo_root, broker_res, raw_status, stg_sha, conv_id, lane_id)
    raw_seq, raw_rc = broker_res.get("ledger_seq"), broker_res.get("exit_code")
    seq_val = int(raw_seq) if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) else 0
    return build_signed_mcp_receipt(
        repo_root, tool_name="nk_promote_and_refreeze", status=raw_status, conv_id=conv_id,
        lane_id=_clean_str(broker_res.get("lane_id"), lane_id), tier=_clean_str(broker_res.get("tier"), "TIER_B"),
        exit_code=int(raw_rc) if isinstance(raw_rc, int) and not isinstance(raw_rc, bool) else 0,
        reason=_clean_str(broker_res.get("reason"), "ok"), staging_manifest_sha256=stg_sha,
        details=_coerce_broker_details(broker_res.get("details")), log_ledger=(seq_val == 0),
        ledger_seq=seq_val if seq_val > 0 else None, ledger_hash=_clean_str(broker_res.get("ledger_record_hash")),
    )


def _has_ancestor_reparse(path_obj: Path) -> bool:
    return any(is_reparse_entry(anc) for anc in (path_obj, *path_obj.parents))


def _is_confined_report_path(rp: Path, root: Optional[Path]) -> bool:
    try:
        cand = Path(os.path.realpath(str(rp)))
    except OSError:
        return False
    allowed_roots = [Path(os.path.realpath(tempfile.gettempdir()))] + ([Path(os.path.realpath(str(root)))] if root is not None else [])
    return any(cand == base or base in cand.parents for base in allowed_roots)


def _load_report_obj(report: Optional[Union[str, Path, Mapping[str, Any]]], label: str, *, root: Optional[Path] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if report is None:
        return None, f"{label} report mancante"
    if isinstance(report, (str, Path)):
        rp = Path(report)
        if rp.is_symlink() or _has_ancestor_reparse(rp) or not rp.is_file():
            return None, f"{label} report assente o reparse: {rp}"
        if not _is_confined_report_path(rp, root):
            return None, f"{label} report fuori perimetro consentito: {rp}"
        try:
            obj = json.loads(rp.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            return None, f"{label} report JSON non valido: {exc}"
        return (obj, None) if isinstance(obj, dict) else (None, f"{label} report non e dict JSON")
    return (dict(report), None) if isinstance(report, Mapping) else (None, f"{label} report tipo non supportato")


def _is_zero_finite_number(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val)) and float(val) == 0.0


def _mapping_has_dry_run(obj: Mapping[str, Any]) -> bool:
    if obj.get("dry_run") or obj.get("is_dry_run") or obj.get("dry_run", False) is not False or obj.get("is_dry_run", False) is not False:
        return True
    if "DRY_RUN" in str(obj.get("status") or "").upper() or "DRY_RUN" in str(obj.get("outcome") or "").upper():
        return True
    return str(obj.get("mode") or "").strip().lower() == "dry_run"


def _has_nested_dry_run_flag(obj: Any) -> bool:
    if isinstance(obj, Mapping):
        return _mapping_has_dry_run(obj) or any(_has_nested_dry_run_flag(v) for v in obj.values())
    return isinstance(obj, (list, tuple)) and any(_has_nested_dry_run_flag(v) for v in obj)


def _has_bad_holdout_extra_counts(dast_d: Dict[str, Any]) -> bool:
    return any(dast_d.get(k) is not None and not _is_zero_finite_number(dast_d[k]) for k in ("holdout_failed", "holdout_failures"))


def _is_dast_holdout_bad(dast_d: Dict[str, Any]) -> bool:
    f_ho, ho_chk = dast_d.get("f_holdout"), dast_d.get("holdout_verification")
    if dast_d.get("holdout_passed") is not True or not _is_zero_finite_number(f_ho) or _has_bad_holdout_extra_counts(dast_d):
        return True
    if not isinstance(ho_chk, dict) or ho_chk.get("executed") is not True or ho_chk.get("passed") is not True:
        return True
    return bool(ho_chk.get("mismatches")) or bool(ho_chk.get("errors")) or _has_nested_dry_run_flag(ho_chk)


def _has_dast_holdout_or_evaluator(dast_d: Dict[str, Any]) -> bool:
    ho_chk = dast_d.get("holdout_verification")
    return str(dast_d.get("profile") or "").strip().lower() == "evaluator" and dast_d.get("holdout_passed") is True and isinstance(ho_chk, dict) and ho_chk.get("executed") is True and ho_chk.get("passed") is True


def _validate_dast_subreport_block(name: str, sub: Any) -> Optional[str]:
    if not isinstance(sub, dict) or not sub:
        return f"dast sotto-report {name} mancante o non valido"
    if _has_nested_dry_run_flag(sub):
        return f"dast sotto-report {name} in dry-run parziale"
    if sub.get("executed") is not True or sub.get("passed") is not True:
        return f"dast sotto-report {name} non eseguito o fallito"
    if name == "ast_guard" and "violations" in sub and sub["violations"] is not None:
        if isinstance(sub["violations"], bool) or not isinstance(sub["violations"], int) or sub["violations"] != 0:
            return f"dast ast_guard violations != 0 ({sub['violations']!r})"
    return None


def _check_dast_runtime_flags(dast_d: Dict[str, Any]) -> Optional[str]:
    if "sandbox_cleaned" in dast_d and dast_d.get("sandbox_cleaned") is not True:
        return "dast sandbox_cleaned != True"
    if dast_d.get("timed_out") is True or dast_d.get("memory_exceeded") is True:
        return "dast timed_out o memory_exceeded attivo"
    if "exit_code" in dast_d and dast_d["exit_code"] is not None:
        rc = dast_d["exit_code"]
        if isinstance(rc, bool) or not isinstance(rc, int) or rc != 0:
            return f"dast exit_code != 0 ({rc!r})"
    return None


def _validate_dast_subreports(dast_d: Dict[str, Any]) -> Optional[str]:
    if err := _check_dast_runtime_flags(dast_d):
        return err
    for pos_k in ("dast_passed", "success"):
        if pos_k in dast_d and dast_d[pos_k] is not True:
            return f"dast {pos_k} != True"
    for sub_k in ("ast_guard", "pytest"):
        if sub_k in dast_d and (sub_err := _validate_dast_subreport_block(sub_k, dast_d[sub_k])):
            return sub_err
    return None


def _validate_dast_claims(dast_d: Dict[str, Any]) -> Optional[str]:
    status_up = str(dast_d.get("status") or "").strip().upper()
    if _has_nested_dry_run_flag(dast_d) or status_up != "PASS" or dast_d.get("passed") is not True:
        return f"dast report non PASS o dry-run (status={status_up or 'MISSING'})"
    if not _has_dast_holdout_or_evaluator(dast_d):
        return "dast richiede profile=='evaluator' e holdout_verification esplicito"
    if _is_dast_holdout_bad(dast_d):
        return "dast f_holdout != 0"
    return _validate_dast_subreports(dast_d)


def _load_and_verify_signed_report(root: Path, stg_sha: str, report: Optional[Union[str, Path, Mapping[str, Any]]], label: str, report_key_path: Optional[Union[str, Path]]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    rep_d, load_err = _load_report_obj(report, label, root=root)
    if load_err or rep_d is None:
        return None, load_err or f"{label} report mancante"
    ok, reason = verify_report_payload(label, rep_d, root, stg_sha, key_path=report_key_path)
    return (rep_d, None) if ok else (None, f"{label} hmac non valido: {reason}")


def _verify_dast_proof(root: Path, stg_sha: str, dast_report: Optional[Union[str, Path, Mapping[str, Any]]], report_key_path: Optional[Union[str, Path]]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    dast_d, err = _load_and_verify_signed_report(root, stg_sha, dast_report, "dast", report_key_path)
    if err or dast_d is None:
        return None, err or "dast report mancante"
    if claim_err := _validate_dast_claims(dast_d):
        return None, claim_err
    return dast_d, None
