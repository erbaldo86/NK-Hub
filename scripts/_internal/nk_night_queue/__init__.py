# -*- coding: utf-8 -*-
"""Orchestratore Night-Shift Queue Mode A/B, Z0 ConversationService, capsula EX-06 e Option A Bridge."""

from __future__ import annotations

import ctypes
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.command_ledger import _read_report_key_bytes
from _internal.nk_common.host_adapter import HOST_TRANSCRIPT_FILENAME, HOST_TRANSCRIPT_FULL_FILENAME, resolve_host_brain_dir
from _internal.nk_common.io import (
    atomic_write_json,
    atomic_write_text,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    win_long_path,
)
from _internal.nk_common.ls_url import build_loopback_ls_base_url
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_common.oracle_lock import (
    _TERMINAL_STATUSES,
    _ensure_hmac_key,
    advance_queue_lane,
    archive_queue_state,
    is_stop_queue_requested,
    load_queue_state,
    pause_queue_compact,
    pause_queue_ls_unreachable,
    pause_queue_tier_c,
    resolve_queue_path,
    save_queue_state,
    stop_queue,
)
from _internal.nk_common.paths import get_hooks_temp_dir_common, is_nk_proget_online_path, resolve_staging_dir
from _internal.nk_common.transcript_guards import is_subagent_transcript_head
from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

DEFAULT_JOB_TIMEOUT_S = 900
MAX_SPAWNS_PER_BATCH = 10
MODE_A_MAX_JOBS = 3
WORKER_ROLE = "night_worker"
WORKER_MAX_CHILD_SPAWNS = 0
_AP_CAPSULE_DOMAIN = b"nk-ap-capsule-v1:"
_AP_CAPSULE_MAX_TTL_SEC = 3600
_AP_CAPSULE_DEFAULT_TTL_SEC = 600
_AP_BRIDGE_ALLOWED_METHODS = frozenset(("CreateConversation", "GetConversation"))
_AP_CID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_AP_STAGE_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_AP_LEASE_NAME_RE = re.compile(r"^ap_capsule_[0-9a-f]{32}_[0-9a-f]{8,64}\.json$")
_AP_LEAF_AGENT_NAMES = frozenset((
    "nk-arch-specifier", "nk-specifier-agent", "nk-builder-agent",
    "nk-security-dast-auditor", "nk-rsi-auditor", "nk-scribe-agent", "leaf", "subagent", "leaf_subagent",
))
_NIGHT_BRANCH_RE = re.compile(r"^night/[A-Za-z0-9_-]{1,64}$")
_ACTIVE_ORCH_LOCK_GUARD = threading.Lock()
_ACTIVE_ORCH_LOCK_KEYS: set[str] = set()


class LSUnreachableError(RuntimeError):
    """Language Server ConversationService non raggiungibile o non autenticato (HTTP 401/403/5xx)."""


class NightForkBombError(RuntimeError):
    """Tentativo di spawn da parte di un worker night_worker con max_child_spawns=0."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Blocca ogni redirect HTTP sul client loopback ConversationService."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise LSUnreachableError("PAUSED_LS_UNREACHABLE: HTTP redirect forbidden on loopback LS")


def assert_not_night_worker(env: Optional[Mapping[str, str]] = None) -> None:
    """Impedisce ricorsione/fork-bomb se invocato dentro un worker night_worker."""
    eff_env = os.environ if env is None else env
    role = str(eff_env.get("NK_NIGHT_WORKER_ROLE") or "").strip().lower()
    max_sp = str(eff_env.get("NK_NIGHT_MAX_CHILD_SPAWNS") or "").strip()
    if role == WORKER_ROLE or max_sp == "0":
        raise NightForkBombError("FORK_BOMB_PREVENTED: night_worker (max_child_spawns=0) cannot run queue orchestrator")


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        k32.GetExitCodeProcess.restype = ctypes.c_bool
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = k32.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5
        try:
            code = ctypes.c_uint32(0)
            return bool(k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))) and int(code.value) == 259
        finally:
            k32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class OrchestratorPidLock:
    """Lock distribuito FailClosedNamedMutex + metadata PID contro esecuzioni parallele."""

    def __init__(self, repo_root: Path) -> None:
        res_root = Path(repo_root).resolve()
        qp = resolve_queue_path(res_root)
        self.lock_path = qp.parent / "night_orchestrator.pid"
        self._lock_key = repo_path_hash12(res_root)
        self._mutex = FailClosedNamedMutex(f"Local\\NK_NightOrch_{self._lock_key}", wait_ms=0)
        self._mutex_held = False
        self._acquired = False

    def __enter__(self) -> "OrchestratorPidLock":
        parent = self.lock_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        if is_reparse_entry(parent) or is_reparse_entry(self.lock_path):
            raise OSError(f"Reparse point vietato su orchestrator pid lock: {self.lock_path}")
        with _ACTIVE_ORCH_LOCK_GUARD:
            if self._lock_key in _ACTIVE_ORCH_LOCK_KEYS:
                raise RuntimeError("ORCHESTRATOR_LOCK_HELD: night_orchestrator.pid already active")
            _ACTIVE_ORCH_LOCK_KEYS.add(self._lock_key)
        try:
            self._mutex.acquire()
            self._mutex_held = True
        except (TimeoutError, OSError) as exc:
            with _ACTIVE_ORCH_LOCK_GUARD:
                _ACTIVE_ORCH_LOCK_KEYS.discard(self._lock_key)
            raise RuntimeError("ORCHESTRATOR_LOCK_HELD: orchestrator mutex held") from exc
        payload = json.dumps({"pid": os.getpid(), "started_at": time.time()}).encode("utf-8")
        try:
            self._try_clear_stale()
            fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, payload)
            finally:
                os.close(fd)
            self._acquired = True
            return self
        except FileExistsError:
            self._release_resources()
            raise RuntimeError("ORCHESTRATOR_LOCK_HELD: night_orchestrator.pid already active")
        except Exception:
            self._release_resources()
            raise

    def _try_clear_stale(self) -> bool:
        if not self.lock_path.exists():
            return False
        try:
            data = json.loads(self.lock_path.read_text(encoding="utf-8"))
            pid = int(data.get("pid") or 0) if isinstance(data, dict) else 0
        except (OSError, ValueError, TypeError):
            pid = 0
        if pid > 0 and _is_pid_alive(pid):
            return False
        self.lock_path.unlink(missing_ok=True)
        return True

    def _release_resources(self) -> None:
        if self._mutex_held:
            try:
                self._mutex.release()
            except OSError:
                pass
            self._mutex_held = False
        with _ACTIVE_ORCH_LOCK_GUARD:
            _ACTIVE_ORCH_LOCK_KEYS.discard(self._lock_key)

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        try:
            if self._acquired:
                try:
                    data = json.loads(self.lock_path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and int(data.get("pid") or 0) == os.getpid():
                        self.lock_path.unlink(missing_ok=True)
                except (OSError, ValueError, TypeError):
                    pass
                self._acquired = False
        finally:
            self._release_resources()


def select_queue_mode(queue_state: Mapping[str, Any], zone: str = "Z0") -> str:
    """Seleziona Mode A (<=3 job, <Z2) oppure Mode B (>3 job, >=Z2 o mode=B)."""
    mode_cfg = str(queue_state.get("mode") or "AUTO").strip().upper()
    if mode_cfg == "B" or str(zone).strip().upper() in ("Z2", "Z3"):
        return "B"
    pending = queue_state.get("pending_lanes") or ()
    return "B" if len(pending) > MODE_A_MAX_JOBS else "A"


def _default_handoff_runner(repo_root: Path, conv_id: str) -> Dict[str, Any]:
    scr = Path(repo_root).resolve() / "scripts" / "nk_session_handoff.py"
    if not scr.is_file():
        return {"spawned": False, "reason": "handoff_script_missing"}
    proc = subprocess.run(
        [sys.executable, "-B", "-u", str(scr), "--auto-checkpoint", "--project-root", str(repo_root), "--conversation-id", conv_id],
        cwd=str(repo_root), capture_output=True, text=True, timeout=30.0, check=False,
    )
    return {"spawned": True, "exit_code": int(proc.returncode)}


def handle_mode_a_step(
    repo_root: Path,
    conv_id: str,
    queue_state: Mapping[str, Any],
    *,
    zone: str = "Z0",
    handoff_fn: Optional[Callable[[Path, str], Dict[str, Any]]] = None,
    key_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Gestisce Mode A in-sessione con auto-escalation Mode A -> B su raggiungimento Z2."""
    if str(zone).strip().upper() in ("Z2", "Z3"):
        paused = pause_queue_compact(repo_root, reason="mode_a_to_b_z2_escalation", key_path=key_path)
        h_out = (handoff_fn or _default_handoff_runner)(repo_root, conv_id)
        updated = save_queue_state(repo_root, {**paused, "mode": "B"}, key_path=key_path, pause_reason="mode_a_to_b_z2_escalation")
        return {"status": "ESCALATED_A_TO_B", "stop_decision": "allow", "next_mode": "B", "queue_state": updated, "handoff": h_out}
    return {"status": "MODE_A_YIELD", "stop_decision": "continue", "mode": "A", "queue_state": dict(queue_state)}


def _read_ls_credentials(env: Optional[Mapping[str, str]]) -> Tuple[str, str, str]:
    eff_env = os.environ if env is None else env
    addr = str(eff_env.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = str(eff_env.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    proj_id = str(eff_env.get("ANTIGRAVITY_PROJECT_ID") or "").strip()
    if not addr or not csrf:
        raise LSUnreachableError("PAUSED_LS_UNREACHABLE: missing loopback LS address or auth token")
    try:
        base_url = build_loopback_ls_base_url(addr)
    except ValueError as exc:
        raise LSUnreachableError(f"PAUSED_LS_UNREACHABLE: {exc}") from exc
    return base_url, csrf, proj_id


def _ls_post_json(method: str, body: Mapping[str, Any], *, env: Optional[Mapping[str, str]] = None, timeout_s: float = 15.0) -> Dict[str, Any]:
    if str(method or "").strip().lower() == "deleteconversation":
        raise ValueError("DELETE_CONVERSATION_FORBIDDEN")
    base_url, csrf, _ = _read_ls_credentials(env)
    url = f"{base_url}/product.v1.ConversationService/{method}"
    req = urllib.request.Request(
        url, data=json.dumps(dict(body)).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Connect-Protocol-Version": "1", "x-antigravity-csrf-token": csrf},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            if int(getattr(resp, "status", 200)) >= 400:
                raise LSUnreachableError(f"PAUSED_LS_UNREACHABLE: HTTP {resp.status} on {method}")
            parsed = json.loads(resp.read().decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
    except LSUnreachableError:
        raise
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
        raise LSUnreachableError(f"PAUSED_LS_UNREACHABLE: {type(exc).__name__}") from exc


def _ap_bridge_ls_post(method: str, body: Mapping[str, Any], *, env: Optional[Mapping[str, str]] = None, timeout_s: float = 15.0) -> Dict[str, Any]:
    """Consente esclusivamente CreateConversation e GetConversation RO sul bridge Autopilot."""
    if method not in _AP_BRIDGE_ALLOWED_METHODS:
        raise ValueError(f"AP_BRIDGE_METHOD_FORBIDDEN:{method}")
    return _ls_post_json(method, body, env=env, timeout_s=timeout_s)


def ls_create_conversation_ex(
    prompt_text: str, *, title: str, model: str = "flash", tags: Sequence[str] = ("night_shift",),
    project_id: str = "", environment_id: str = "", env: Optional[Mapping[str, str]] = None, timeout_s: float = 15.0,
) -> Tuple[str, str]:
    """Crea una nuova conversazione Z0 via CreateConversation restituendo (conv_id, initial_run_state)."""
    _, _, env_proj_id = _read_ls_credentials(env)
    eff_proj = str(project_id or env_proj_id or "").strip()
    eff_env_id = str(environment_id or "").strip()
    body: Dict[str, Any] = {"title": title, "model": model, "tags": list(tags), "prompt": [{"text": prompt_text}]}
    if eff_proj:
        body["projectId"] = eff_proj
    if eff_env_id:
        body["environmentId"] = eff_env_id
    resp = _ls_post_json("CreateConversation", body, env=env, timeout_s=timeout_s)
    conv = resp.get("conversation") if isinstance(resp.get("conversation"), dict) else resp
    cid = str(conv.get("id") or conv.get("conversationId") or "").strip() if isinstance(conv, dict) else ""
    if not cid:
        raise LSUnreachableError("PAUSED_LS_UNREACHABLE: empty conversation id from CreateConversation")
    st_blk = conv.get("state") if isinstance(conv, dict) and isinstance(conv.get("state"), dict) else {}
    init_state = str(st_blk.get("runState") or (conv.get("runState") if isinstance(conv, dict) else "") or "").strip().upper()
    return cid, init_state


def ls_create_conversation(
    prompt_text: str, *, title: str, model: str = "flash", tags: Sequence[str] = ("night_shift",),
    project_id: str = "", environment_id: str = "", env: Optional[Mapping[str, str]] = None, timeout_s: float = 15.0,
) -> str:
    """Crea una nuova conversazione Z0 via ConversationService.CreateConversation."""
    return ls_create_conversation_ex(
        prompt_text, title=title, model=model, tags=tags, project_id=project_id,
        environment_id=environment_id, env=env, timeout_s=timeout_s,
    )[0]


def _has_reparse_chain(path: Path) -> bool:
    return is_reparse_entry(path) or any(is_reparse_entry(anc) for anc in path.parents)


def _resolve_safe_hooks_dir(hooks_dir: Optional[Path] = None, *, create: bool = True) -> Path:
    eff = Path(hooks_dir) if hooks_dir is not None else get_hooks_temp_dir_common(create=create)
    if create:
        eff.mkdir(parents=True, exist_ok=True)
    if _has_reparse_chain(eff):
        raise OSError(f"Reparse point vietato su hooks_dir: {eff}")
    return eff


def _validate_capsule_lease_inputs(payload: Mapping[str, Any]) -> Tuple[str, str, str, int]:
    parent_cid = str(payload.get("parent_cid") or "").strip()
    if not _AP_CID_RE.fullmatch(parent_cid) or parent_cid.lower().startswith("default_"):
        raise ValueError("parent_cid non valido per lease capsula")
    p_sha = str(payload.get("prompt_sha256") or "").strip().lower()
    if not is_valid_sha256_hex(p_sha):
        raise ValueError("prompt_sha256 non valido (richiesti 64 hex)")
    stage = str(payload.get("stage") or "builder").strip().lower()
    if not _AP_STAGE_RE.fullmatch(stage):
        raise ValueError(f"stage non valido: {stage!r}")
    raw_ttl = payload.get("ttl_sec", _AP_CAPSULE_DEFAULT_TTL_SEC)
    if isinstance(raw_ttl, bool) or not isinstance(raw_ttl, (int, float)) or not math.isfinite(float(raw_ttl)):
        raise ValueError("ttl_sec non valido")
    return parent_cid, p_sha, stage, int(max(1, min(_AP_CAPSULE_MAX_TTL_SEC, int(raw_ttl))))


def issue_ap_capsule_lease(
    repo_root: Path, payload: Mapping[str, Any], *, hooks_dir: Optional[Path] = None, key_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Emette un lease capsula Autopilot v2.3 firmato HMAC-SHA256 EX-06 (domain=b'nk-ap-capsule-v1:')."""
    parent_cid, p_sha, stage, ttl_sec = _validate_capsule_lease_inputs(payload)
    eff_hooks = _resolve_safe_hooks_dir(hooks_dir, create=True)
    nonce = secrets.token_hex(12)
    lease_path = eff_hooks / f"ap_capsule_{p_sha[:32]}_{nonce}.json"
    if is_reparse_entry(lease_path):
        raise OSError(f"Reparse point vietato su lease capsula: {lease_path}")
    now_ts = time.time()
    exp_ts = now_ts + float(ttl_sec)
    body: Dict[str, Any] = {
        "version": "v1", "parent_cid": parent_cid, "prompt_sha256": p_sha, "stage": stage,
        "lane_id": str(payload.get("lane_id") or "").strip()[:64],
        "run_id": str(payload.get("run_id") or "").strip()[:64],
        "nonce": nonce, "issued_at": now_ts, "expires_at": exp_ts, "ttl_sec": ttl_sec,
    }
    kb = _read_report_key_bytes(_ensure_hmac_key(key_path, repo_root=repo_root))
    body["hmac_sha256"] = hmac.new(kb, _AP_CAPSULE_DOMAIN + canonical_json_bytes(body), hashlib.sha256).hexdigest()
    ok, err = atomic_write_json(lease_path, body, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura lease capsula fallita: {err}")
    return {"status": "OK", "action": "ap_issue_capsule_lease", "lease_path": str(lease_path), "nonce": nonce, "prompt_sha256": p_sha, "expires_at": exp_ts}


def revoke_ap_capsule_lease(payload: Mapping[str, Any], *, hooks_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Rimuove il lease capsula e il relativo marker atomico .bound rifiutando path traversal/reparse."""
    eff_hooks = _resolve_safe_hooks_dir(hooks_dir, create=False)
    raw_lp = str(payload.get("lease_path") or "").strip()
    if raw_lp:
        fname = Path(raw_lp).name
    else:
        p_sha = str(payload.get("prompt_sha256") or "").strip().lower()
        nonce = str(payload.get("nonce") or "").strip().lower()
        if not is_valid_sha256_hex(p_sha) or not re.fullmatch(r"^[0-9a-f]{8,64}$", nonce):
            raise ValueError("lease_path o coppia (prompt_sha256, nonce) obbligatori")
        fname = f"ap_capsule_{p_sha[:32]}_{nonce}.json"
    if not _AP_LEASE_NAME_RE.fullmatch(fname):
        raise ValueError(f"Nome file lease non valido: {fname!r}")
    lease_path, bound_path = eff_hooks / fname, (eff_hooks / fname).with_suffix(".bound")
    if is_reparse_entry(lease_path) or is_reparse_entry(bound_path):
        raise OSError("Reparse point vietato durante revoca lease capsula")
    rem_lease, rem_bound = lease_path.exists(), bound_path.exists()
    lease_path.unlink(missing_ok=True)
    bound_path.unlink(missing_ok=True)
    return {"status": "OK", "action": "ap_revoke_capsule_lease", "removed_lease": rem_lease, "removed_bound": rem_bound}


def _is_leaf_caller_env(env: Optional[Mapping[str, str]], conv_id: str, brain_dir: Optional[Path] = None) -> bool:
    eff_env = os.environ if env is None else env
    if any(str(eff_env.get(k) or "").strip().lower() in ("1", "true", "yes") for k in ("NK_IS_SUBAGENT", "ANTIGRAVITY_IS_SUBAGENT", "NK_SUBAGENT_LEAF")):
        return True
    if any(str(eff_env.get(k) or "").strip() for k in ("ANTIGRAVITY_PARENT_CONVERSATION_ID", "NK_SUBAGENT_ID")):
        return True
    caller = str(eff_env.get("NK_CALLER_AGENT") or "").strip().lower()
    if caller and (caller in _AP_LEAF_AGENT_NAMES or caller.startswith("autopilot-")):
        return True
    eff_brain = Path(brain_dir) if brain_dir is not None else resolve_host_brain_dir()
    tp = eff_brain / conv_id / ".system_generated" / "logs" / HOST_TRANSCRIPT_FILENAME
    return bool(tp.is_file() and not _has_reparse_chain(tp) and is_subagent_transcript_head(str(tp), max_non_empty=5))


def _extract_concrete_model_from_record(rec: Any) -> Optional[str]:
    if not isinstance(rec, dict) or str(rec.get("type") or "").strip().upper() != "PLANNER_RESPONSE":
        return None
    for key in ("model", "modelName"):
        val = str(rec.get(key) or "").strip()
        if val and val.lower() != "auto":
            return val
    return None


def _read_last_concrete_model_from_jsonl(tp_path: Path) -> Optional[str]:
    if not tp_path.is_file() or _has_reparse_chain(tp_path):
        return None
    try:
        lines = win_long_path(tp_path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for raw_ln in reversed(lines):
        s = raw_ln.strip()
        if not s.startswith("{"):
            continue
        try:
            rec = json.loads(s)
        except ValueError:
            continue
        if (model := _extract_concrete_model_from_record(rec)) is not None:
            return model
    return None


def _resolve_parent_concrete_model(conv_id: str, hooks_dir: Path, *, brain_dir: Optional[Path] = None) -> Optional[str]:
    """Risolve modello concreto non-'auto': transcript_full parent -> fastguard modelName -> None (mai 'flash')."""
    eff_brain = Path(brain_dir) if brain_dir is not None else resolve_host_brain_dir()
    logs_dir = eff_brain / conv_id / ".system_generated" / "logs"
    for fname in (HOST_TRANSCRIPT_FULL_FILENAME, HOST_TRANSCRIPT_FILENAME):
        if (m := _read_last_concrete_model_from_jsonl(logs_dir / fname)) is not None:
            return m
    fg_path = hooks_dir / f"fastguard_{conv_id}.json"
    if fg_path.is_file() and not _has_reparse_chain(fg_path):
        try:
            fg = json.loads(win_long_path(fg_path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
            if isinstance(fg, dict):
                return next((v for k in ("modelName", "model_name") if (v := str(fg.get(k) or "").strip()) and v.lower() != "auto"), None)
        except (OSError, UnicodeDecodeError, ValueError):
            return None
    return None


def _deny_rotate(code: str, reason: str) -> Dict[str, Any]:
    return {"status": "DENIED", "passed": False, "reason_code": code, "reason": reason}


def _load_rotate_window_handoff(handoff_json_path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    hp = Path(handoff_json_path)
    if _has_reparse_chain(hp) or not hp.is_file():
        return None, _deny_rotate("HANDOFF_JSON_INVALID", "Handoff JSON missing or reparse point")
    try:
        doc = json.loads(win_long_path(hp).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return None, _deny_rotate("HANDOFF_JSON_INVALID", str(exc)[:160])
    if not isinstance(doc, dict):
        return None, _deny_rotate("HANDOFF_JSON_INVALID", "Handoff JSON must be an object")
    wh = doc.get("window_handoff") if isinstance(doc.get("window_handoff"), dict) else doc
    if str(wh.get("recommended_action") or "").strip().upper() != "ROTATE_WINDOW":
        return None, _deny_rotate("HANDOFF_NOT_ROTATE_WINDOW", "recommended_action must be ROTATE_WINDOW")
    rem = wh.get("remaining_plan_ids")
    if not isinstance(rem, list) or not rem or not all(isinstance(x, str) and x.strip() for x in rem):
        return None, _deny_rotate("HANDOFF_EMPTY_REMAINING", "remaining_plan_ids must be a non-empty list")
    return wh, None


def _build_rotate_conv_body(wh: Mapping[str, Any], model: str, project_id: str, environment_id: str, env: Optional[Mapping[str, str]]) -> Tuple[Dict[str, Any], List[str]]:
    rem_plans = [str(x).strip() for x in wh["remaining_plan_ids"]]
    nxt_args = wh.get("next_window_args") if isinstance(wh.get("next_window_args"), dict) else {}
    prompt_txt = str(wh.get("next_window_prompt") or "").strip()
    if not prompt_txt:
        prompt_txt = f"Continua Autopilot v2.3 da finestra pulita per plan_ids={rem_plans} args={json.dumps(nxt_args, ensure_ascii=True)}."
    _, _, env_proj_id = _read_ls_credentials(env)
    eff_proj, eff_env_id = str(project_id or env_proj_id or "").strip(), str(environment_id or "").strip()
    body: Dict[str, Any] = {"title": f"Autopilot v2.3 {rem_plans[0]}", "model": model, "tags": ["autopilot_v23", "window_rotation"], "prompt": [{"text": prompt_txt}]}
    if eff_proj:
        body["projectId"] = eff_proj
    if eff_env_id:
        body["environmentId"] = eff_env_id
    return body, rem_plans


def _extract_created_conv_info(resp: Mapping[str, Any]) -> Tuple[str, str]:
    conv = resp.get("conversation") if isinstance(resp.get("conversation"), dict) else resp
    new_cid = str(conv.get("id") or conv.get("conversationId") or "").strip() if isinstance(conv, dict) else ""
    if not new_cid:
        raise LSUnreachableError("PAUSED_LS_UNREACHABLE: empty conversation id from CreateConversation")
    st_blk = conv.get("state") if isinstance(conv, dict) and isinstance(conv.get("state"), dict) else {}
    init_state = str(st_blk.get("runState") or (conv.get("runState") if isinstance(conv, dict) else "") or "").strip().upper()
    return new_cid, init_state


def rotate_autopilot_window(
    repo_root: Path, conv_id: str, handoff_json_path: Path, *,
    env: Optional[Mapping[str, str]] = None, hooks_dir: Optional[Path] = None,
    brain_dir: Optional[Path] = None, project_id: str = "", environment_id: str = "",
) -> Dict[str, Any]:
    """Option A Bridge TCB (ADR-0007.4): ruota la finestra solo da orchestratore top-level con modello concreto."""
    _ = repo_root
    assert_not_night_worker(env)
    clean_cid = str(conv_id or "").strip()
    if not _AP_CID_RE.fullmatch(clean_cid) or clean_cid.lower().startswith("default_"):
        return _deny_rotate("ROTATE_WINDOW_INVALID_CID", "Valid top-level conversation id required")
    if _is_leaf_caller_env(env, clean_cid, brain_dir=brain_dir):
        return _deny_rotate("ROTATE_WINDOW_LEAF_DENIED", "Leaf subagents cannot rotate Autopilot windows")
    eff_hooks = _resolve_safe_hooks_dir(hooks_dir, create=False)
    from _internal.nk_hook_gate.ap_capsule_state import is_active_capsule_conv

    if is_active_capsule_conv(clean_cid, eff_hooks):
        return _deny_rotate("ROTATE_WINDOW_CAPSULE_DENIED", "Active Autopilot capsule cannot rotate windows")
    wh, h_err = _load_rotate_window_handoff(handoff_json_path)
    if h_err is not None or wh is None:
        return h_err or _deny_rotate("HANDOFF_JSON_INVALID", "Invalid handoff payload")
    model = _resolve_parent_concrete_model(clean_cid, eff_hooks, brain_dir=brain_dir)
    if not model:
        return _deny_rotate("MODEL_INHERIT_UNRESOLVED", "Concrete non-auto parent model unresolved; refusing fallback to flash.")
    body, rem_plans = _build_rotate_conv_body(wh, model, project_id, environment_id, env)
    new_cid, init_state = _extract_created_conv_info(_ap_bridge_ls_post("CreateConversation", body, env=env))
    return {"status": "OK", "passed": True, "action": "ap_rotate_window", "parent_cid": clean_cid, "new_conv_id": new_cid, "model": model, "remaining_plan_ids": rem_plans, "initial_run_state": init_state}


def _ls_cancel_worker(conversation_id: str, *, env: Optional[Mapping[str, str]] = None) -> None:
    """Tenta in best-effort di fermare/archiviare un worker su timeout o STOP_QUEUE."""
    for method, body in (
        ("CancelConversation", {"conversationId": conversation_id}),
        ("UpdateConversation", {"conversationId": conversation_id, "annotations": {"cancelled": True}}),
    ):
        try:
            _ls_post_json(method, body, env=env, timeout_s=5.0)
            return
        except LSUnreachableError:
            continue


def authorize_overnight_grant(
    repo_root: Path, conv_id: str, *, ttl_sec: int = 50400, max_promotions: int = 50, key_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Emette esplicitamente un grant TIER_B_OVERNIGHT firmato HMAC per host/worker Night-Shift."""
    from _internal.nk_common.session_grant_store import issue_session_grant

    p_sha = hashlib.sha256(f"night:{conv_id}:{Path(repo_root).resolve()}".encode("utf-8")).hexdigest()
    return issue_session_grant(
        repo_root, conv_id, p_sha, p_sha,
        ttl_sec=ttl_sec, max_promotions=max_promotions, allowed_tier="TIER_B_OVERNIGHT", key_path=key_path,
    )


def ensure_night_branch_checkout(repo_root: Path, branch: str) -> str:
    """Verifica branch night/<queue_id> e lo attiva in repo_root se esiste un repo git."""
    if not _NIGHT_BRANCH_RE.fullmatch(branch):
        raise ValueError(f"Branch night non valido: {branch!r}")
    if is_nk_proget_online_path(repo_root):
        raise ValueError("Checkout vietato su NK Proget/Online readonly")
    res = subprocess.run(
        ["git", "checkout", "-B", branch], cwd=str(Path(repo_root).resolve()),
        capture_output=True, text=True, timeout=15.0, check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git checkout -B {branch} fallito: {(res.stderr or res.stdout).strip()[:200]}")
    return branch


def _ensure_night_branch_ready(
    root: Path, branch: str, *, checkout_fn: Optional[Callable[[Path, str], str]] = None,
) -> None:
    head_p = root / ".git" / "HEAD"
    if not head_p.is_file():
        return
    head_txt = head_p.read_text(encoding="utf-8", errors="replace").strip()
    if head_txt == f"ref: refs/heads/{branch}":
        return
    if (root / ".git" / "objects").is_dir():
        (checkout_fn or ensure_night_branch_checkout)(root, branch)
        return
    if head_txt.startswith("ref: refs/heads/") and not head_txt.startswith("ref: refs/heads/night/"):
        raise RuntimeError(f"Branch corrente non night/*: {head_txt}")


def ls_get_conversation(conversation_id: str, *, env: Optional[Mapping[str, str]] = None, timeout_s: float = 15.0) -> Dict[str, Any]:
    """Interroga ConversationService.GetConversation restituendo l'oggetto conversazione."""
    resp = _ls_post_json("GetConversation", {"conversationId": conversation_id}, env=env, timeout_s=timeout_s)
    conv = resp.get("conversation") if isinstance(resp.get("conversation"), dict) else resp
    return conv if isinstance(conv, dict) else {}


def build_night_worker_prompt(queue_id: str, job: Mapping[str, Any], branch: str) -> str:
    """Costruisce il prompt vincolato per un worker Z0 night_worker con max_child_spawns=0."""
    lane_id = str(job.get("lane_id") or "")
    task_txt = str(job.get("prompt") or f"Execute lane {lane_id} safely on branch {branch}.")
    return (
        f"[NIGHT_SHIFT_WORKER] queue_id={queue_id} job_id={job.get('job_id')} lane_id={lane_id} "
        f"role={WORKER_ROLE} max_child_spawns={WORKER_MAX_CHILD_SPAWNS} branch={branch} "
        f"job_timeout_s={int(job.get('job_timeout_s') or DEFAULT_JOB_TIMEOUT_S)}\n"
        f"Env constraints: NK_NIGHT_MODE=1, NK_NIGHT_WORKER_ROLE={WORKER_ROLE}, NK_NIGHT_MAX_CHILD_SPAWNS=0.\n"
        "Forbidden: git push, deploy commands, --purge, NK Proget/Online/, main branch edits, TIER_C promotion.\n"
        f"Task: {task_txt}"
    )


def _check_lane_staging_tier(root: Path, lane_id: str) -> str:
    stg_dir, _ = resolve_staging_dir(root, lane_id=lane_id)
    if not stg_dir.is_dir():
        return "TIER_A"
    rels = [fp.relative_to(stg_dir).as_posix() for fp in sorted(stg_dir.rglob("*")) if fp.is_file() and "__pycache__" not in fp.parts]
    if not rels:
        return "TIER_A"
    return str(classify_staging_tier(root, rels, staging_dir=stg_dir).get("effective_tier") or "TIER_B")


def write_morning_report(
    repo_root: Path, queue_state: Mapping[str, Any], *, report_dir: Optional[Path] = None, extra_notes: str = "",
) -> Path:
    """Scrive MORNING_REPORT_<YYYYMMDD>_<queue_id>.md riepilogativo della sessione Night-Shift."""
    day_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
    out_dir = Path(report_dir) if report_dir is not None else (Path(repo_root) / "nk_tracking" / "reports_and_briefs")
    qid = str(queue_state.get("queue_id") or "unknown")
    safe_qid = re.sub(r"[^A-Za-z0-9_-]", "_", qid)[:48] or "unknown"
    out_path = out_dir / f"MORNING_REPORT_{day_tag}_{safe_qid}.md"
    comp = ", ".join(queue_state.get("completed_lanes") or ()) or "none"
    fail = ", ".join(queue_state.get("failed_lanes") or ()) or "none"
    pend = ", ".join(queue_state.get("pending_lanes") or ()) or "none"
    branch_val = str(queue_state.get("branch") or f"night/{qid}")
    body = (
        f"# NK Night-Shift Morning Report ({day_tag} / {safe_qid})\n\n"
        f"- **Queue ID:** `{qid}`\n"
        f"- **Final Status:** `{queue_state.get('status', 'UNKNOWN')}`\n"
        f"- **Branch:** `{branch_val}`\n"
        f"- **Spawns Used:** `{queue_state.get('spawn_count', 0)}` / `{queue_state.get('max_spawns_per_batch', MAX_SPAWNS_PER_BATCH)}`\n"
        f"- **Completed Lanes:** {comp}\n"
        f"- **Failed/Skipped Lanes:** {fail}\n"
        f"- **Remaining Pending Lanes:** {pend}\n"
        + (f"- **Notes:** {extra_notes}\n" if extra_notes else "")
    )
    ok, err = atomic_write_text(out_path, body, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura Morning Report fallita: {err}")
    return out_path


def _poll_worker_until_done(
    repo_root: Path, worker_cid: str, job_timeout_s: int, poll_interval_s: float,
    *, env: Optional[Mapping[str, str]], sleep_fn: Callable[[float], None], clock_fn: Callable[[], float],
    initial_run_state: str = "",
) -> str:
    start_t = clock_fn()
    seen_running = initial_run_state in ("RUN_STATE_RUNNING", "RUNNING")
    idle_before_run = 0
    while True:
        if is_stop_queue_requested(repo_root):
            _ls_cancel_worker(worker_cid, env=env)
            return "STOP_QUEUE"
        conv = ls_get_conversation(worker_cid, env=env)
        state_blk = conv.get("state") if isinstance(conv.get("state"), dict) else {}
        run_state = str(state_blk.get("runState") or conv.get("runState") or "").strip().upper()
        if run_state == "RUN_STATE_RUNNING":
            seen_running = True
        elif run_state == "RUN_STATE_IDLE":
            has_work = bool(conv.get("messages") or state_blk.get("stepCount"))
            if seen_running or has_work or idle_before_run >= 1:
                return "IDLE"
            idle_before_run += 1
        elif run_state == "RUN_STATE_CANCELLING":
            return "CANCELLING"
        if (clock_fn() - start_t) >= float(job_timeout_s):
            _ls_cancel_worker(worker_cid, env=env)
            return "TIMEOUT"
        sleep_fn(poll_interval_s)


def _jobs_for_state(q_st: Mapping[str, Any]) -> List[Dict[str, Any]]:
    raw_jobs = q_st.get("jobs")
    if isinstance(raw_jobs, list) and raw_jobs:
        return [dict(j) for j in raw_jobs if isinstance(j, dict)]
    to_s = int(q_st.get("job_timeout_s") or DEFAULT_JOB_TIMEOUT_S)
    return [{"job_id": ln, "lane_id": ln, "job_timeout_s": to_s, "max_retries": 2, "status": "PENDING"} for ln in (q_st.get("pending_lanes") or ())]


def _register_spawned_worker_state(
    root: Path, q_st: Dict[str, Any], w_cid: str, lane: str, branch: str, spawns: int, parent_cid: str,
    *, key_path: Optional[Path] = None, eff_job_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Registra w_cid su queue HMAC, grant TIER_B_OVERNIGHT scoped e lane_registry."""
    workers = dict(q_st.get("worker_cids") or {})
    w_entry: Dict[str, Any] = {
        "lane_id": lane, "branch": branch, "queue_id": q_st["queue_id"],
        "role": WORKER_ROLE, "max_child_spawns": WORKER_MAX_CHILD_SPAWNS, "spawned_at": time.time(),
    }
    target_root = eff_job_root if eff_job_root is not None else root
    try:
        authorize_overnight_grant(target_root, w_cid)
        w_entry["grant_status"] = "OK"
    except (OSError, ValueError) as exc:
        w_entry["grant_status"] = f"ERROR:{exc.__class__.__name__}"
        sys.stderr.write(f"[NIGHT-QUEUE-GRANT-WARN] worker={w_cid} err={exc}\n")
    try:
        from _internal.nk_common.lane_registry import register_lane

        if re.fullmatch(r"^[A-Za-z0-9_-]{1,64}$", w_cid):
            register_lane(target_root, lane, w_cid, parent_cid=parent_cid or w_cid, authorized_cids=(w_cid,))
            w_entry["lane_status"] = "OK"
        else:
            w_entry["lane_status"] = "SKIPPED_INVALID_CID"
    except (ImportError, OSError, ValueError, TimeoutError) as exc:
        w_entry["lane_status"] = f"ERROR:{exc.__class__.__name__}"
        sys.stderr.write(f"[NIGHT-QUEUE-LANE-WARN] worker={w_cid} err={exc}\n")
    workers[w_cid] = w_entry
    return save_queue_state(
        root, {**q_st, "spawn_count": spawns, "night_mode_active": True, "worker_cids": workers, "updated_at": time.time()},
        key_path=key_path,
    )


def _resolve_eff_job_root(root: Path, job: Mapping[str, Any]) -> Tuple[Path, Optional[str]]:
    j_root = str(job.get("repo_root") or "").strip()
    if not j_root:
        return root, None
    if is_nk_proget_online_path(j_root):
        return root, "ONLINE_READONLY"
    cand = Path(j_root).resolve()
    return (cand if cand.is_dir() else root), None


def run_mode_b_batch(
    repo_root: Path,
    conv_id: str,
    *,
    model: str = "flash",
    project_id: str = "",
    environment_id: str = "",
    poll_interval_s: float = 5.0,
    report_dir: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    key_path: Optional[Path] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
    checkout_branch_fn: Optional[Callable[[Path, str], str]] = None,
) -> Dict[str, Any]:
    """Esegue il batch Mode B tramite ConversationService Z0 con guardia anti-fork-bomb e STOP_QUEUE."""
    assert_not_night_worker(env)
    root = Path(repo_root).resolve()
    with OrchestratorPidLock(root):
        q_st = load_queue_state(root, conv_id, key_path=key_path)
        if q_st is None:
            raise ValueError("Coda autonoma assente per Mode B")
        if is_stop_queue_requested(root):
            stopped = stop_queue(root, reason="stop_queue_before_batch", key_path=key_path)
            rpt = write_morning_report(root, stopped, report_dir=report_dir, extra_notes="Halted by STOP_QUEUE before batch")
            archive_queue_state(root, key_path=key_path)
            return {"status": "STOPPED", "queue_state": stopped, "report_path": str(rpt)}
        branch = str(q_st.get("branch") or f"night/{q_st['queue_id']}").strip()
        if not _NIGHT_BRANCH_RE.fullmatch(branch):
            raise ValueError(f"Branch night non valido: {branch!r}")
        _ensure_night_branch_ready(root, branch, checkout_fn=checkout_branch_fn)
        q_st = save_queue_state(root, {**q_st, "night_mode_active": True, "updated_at": time.time()}, key_path=key_path)
        spawns = int(q_st.get("spawn_count") or 0)
        max_sp = min(int(q_st.get("max_spawns_per_batch") or MAX_SPAWNS_PER_BATCH), MAX_SPAWNS_PER_BATCH)
        for job in _jobs_for_state(q_st):
            lane = str(job["lane_id"])
            if lane not in (q_st.get("pending_lanes") or ()):
                continue
            if is_stop_queue_requested(root):
                q_st = stop_queue(root, reason="stop_queue_before_spawn", key_path=key_path)
                break
            if spawns >= max_sp:
                break
            eff_job_root, root_err = _resolve_eff_job_root(root, job)
            if root_err is not None:
                q_st = advance_queue_lane(root, lane, "failed", max_retries=0, key_path=key_path)
                continue
            job_retries = max(0, int(job.get("max_retries", 2))) if not isinstance(job.get("max_retries"), bool) else 2
            spawns += 1
            try:
                w_cid, init_st = ls_create_conversation_ex(
                    build_night_worker_prompt(q_st["queue_id"], job, branch),
                    title=f"NK Night {q_st['queue_id']}:{lane}", model=model,
                    project_id=project_id, environment_id=environment_id, env=env,
                )
                q_st = _register_spawned_worker_state(root, q_st, w_cid, lane, branch, spawns, conv_id, key_path=key_path, eff_job_root=eff_job_root)
                outcome = _poll_worker_until_done(
                    root, w_cid, int(job.get("job_timeout_s") or q_st.get("job_timeout_s") or DEFAULT_JOB_TIMEOUT_S),
                    poll_interval_s, env=env, sleep_fn=sleep_fn, clock_fn=clock_fn, initial_run_state=init_st,
                )
            except LSUnreachableError as exc:
                q_st = save_queue_state(root, {**q_st, "spawn_count": spawns, "updated_at": time.time()}, key_path=key_path)
                q_st = pause_queue_ls_unreachable(root, reason=str(exc), key_path=key_path)
                rpt = write_morning_report(root, q_st, report_dir=report_dir, extra_notes=str(exc))
                return {"status": "PAUSED_LS_UNREACHABLE", "queue_state": q_st, "report_path": str(rpt), "spawns": spawns}
            if outcome == "STOP_QUEUE":
                q_st = stop_queue(root, reason="stop_queue_during_poll", key_path=key_path)
                break
            if outcome != "IDLE":
                eff_ret = 0 if outcome == "TIMEOUT" else job_retries
                q_st = advance_queue_lane(root, lane, "failed", max_retries=eff_ret, key_path=key_path)
                continue
            eff_tier = _check_lane_staging_tier(eff_job_root, lane)
            if eff_tier in ("TIER_C", "TIER_REDLINE"):
                q_st = pause_queue_tier_c(root, reason=f"tier_c_parked:{lane}:{eff_tier}", key_path=key_path)
                rpt = write_morning_report(root, q_st, report_dir=report_dir, extra_notes=f"Lane {lane} parked as {eff_tier}")
                return {"status": "PAUSED_TIER_C", "queue_state": q_st, "report_path": str(rpt), "spawns": spawns}
            q_st = advance_queue_lane(root, lane, "completed", increment_promotion=True, key_path=key_path)
        rpt = write_morning_report(root, q_st, report_dir=report_dir)
        archived_to: Optional[Path] = None
        if q_st.get("status") in _TERMINAL_STATUSES:
            archived_to = archive_queue_state(root, key_path=key_path)
        return {
            "status": str(q_st.get("status") or "RUNNING"), "queue_state": q_st,
            "report_path": str(rpt), "archive_path": str(archived_to) if archived_to else "", "spawns": spawns,
        }
