"""Thin TCB-sealed Plane 1 workflow runner for Portable Control-Plane Autopilot v2.3."""
from __future__ import annotations
import asyncio, errno, hashlib, hmac, json, os, shutil, stat, subprocess, sys, tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Tuple
if TYPE_CHECKING:
    args: Dict[str, Any] = {}
    CONVERSATION_ID, STEP_INDEX = "", 0
    def agent(**kwargs: Any) -> Any: ...
CORE_ZIPAPP_SHA256, REQUIRED_PROTOCOL_VERSION = "b2ecbfd14b3d7f4d3df6f574e7bd10ea7320ad006677321407baad53c85cd209", "2.1"
DEFAULT_ZIPAPP_PATH, _HEX64 = Path(r"C:\Antigravity\autopilot-kit\autopilot_core.pyz"), frozenset("0123456789abcdefABCDEF")
_STAGE_AGENTS: Dict[str, str] = {"builder": "Autopilot-Builder", "fixer": "Autopilot-Builder", "auditor": "Autopilot-Auditor"}
_STAGE_SCHEMA: Dict[str, Any] = {"type": "object", "properties": {"status": {"type": "string"}, "verdict": {"type": "string"}, "summary": {"type": "string"}}, "required": ["status"]}
_REQ_KEYS = ("dry_run", "plan_ids", "completed_ids", "allow_external_deps", "summary_path", "owner_cid", "host_cid", "repo_path", "keep", "max_plans_per_window")
def _clean_env() -> Dict[str, str]:
    return {k: v for k, v in os.environ.items() if k.upper() != "ANTIGRAVITY_CSRF_TOKEN"}
def _is_reparse(path: Path) -> bool:
    try:
        st = os.lstat(path)
        return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except OSError as exc:
        return getattr(exc, "errno", None) != errno.ENOENT
def _has_reparse_chain(path: Path) -> bool:
    return _is_reparse(path) or any(_is_reparse(anc) for anc in path.parents)
def _verify_zipapp(zipapp_path: Path, expected_sha: str = CORE_ZIPAPP_SHA256) -> Path:
    if _has_reparse_chain(zipapp_path) or not zipapp_path.is_file():
        raise RuntimeError(f"AUTOPILOT_ZIPAPP_INVALID:{zipapp_path}")
    actual = hashlib.sha256(zipapp_path.read_bytes()).hexdigest()
    if not hmac.compare_digest(actual.lower(), expected_sha.strip().lower()):
        raise RuntimeError(f"AUTOPILOT_ZIPAPP_SHA256_MISMATCH:{actual}!={expected_sha}")
    return zipapp_path.resolve()
def _send_frame(proc: Any, payload: Dict[str, Any]) -> None:
    if proc.stdin is None:
        raise RuntimeError("SIDECAR_STDIN_CLOSED")
    proc.stdin.write(json.dumps(payload, ensure_ascii=True) + "\n")
    proc.stdin.flush()
def _read_frame(proc: Any) -> Dict[str, Any]:
    raw = proc.stdout.readline() if proc.stdout is not None else ""
    data = json.loads(raw) if raw else None
    if not isinstance(data, dict):
        raise RuntimeError("SIDECAR_INVALID_FRAME" if raw else "SIDECAR_STDOUT_EOF")
    return data
def _handshake(proc: Any) -> Tuple[str, str]:
    hello = _read_frame(proc)
    ver, tok = str(hello.get("protocol_version") or ""), str(hello.get("capability_token") or "")
    if hello.get("event") != "hello" or ver != REQUIRED_PROTOCOL_VERSION or len(tok) != 64 or not all(ch in _HEX64 for ch in tok):
        raise RuntimeError(f"SIDECAR_HANDSHAKE_INVALID:{hello.get('event')}:{ver}")
    _send_frame(proc, {"id": 1, "op": "handshake", "protocol_version": REQUIRED_PROTOCOL_VERSION, "token": tok})
    ack = _read_frame(proc)
    if ack.get("ok") is not True:
        raise RuntimeError(f"SIDECAR_HANDSHAKE_FAILED:{ack.get('error_code')}")
    return tok, str(hello.get("run_id") or "")
def _spawn_sidecar(zipapp_path: Path, workspace: Path, *, profile: str = "nk", mode: str = "normal", state_root: Optional[Path] = None, config_path: Optional[Path] = None, heartbeat_sec: float = 900.0) -> Tuple[subprocess.Popen[str], Path]:
    pyc_dir = Path(tempfile.mkdtemp(prefix="nk_ap_pyc_"))
    extra = (["--state-root", str(state_root.resolve())] if state_root is not None else []) + (["--config", str(config_path.resolve())] if config_path is not None else [])
    cmd = [sys.executable, "-I", "-B", "-u", "-X", f"pycache_prefix={pyc_dir}", str(zipapp_path), "serve", "--root", str(workspace.resolve()), "--profile", profile, "--mode", mode, "--heartbeat-sec", str(heartbeat_sec), *extra]
    with open(pyc_dir / "sidecar_stderr.log", "w", encoding="utf-8", errors="replace") as err_fh:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err_fh, env=_clean_env(), text=True, encoding="utf-8", bufsize=1)
    return proc, pyc_dir
def _capsule_lease_op(flag: str, payload: Dict[str, Any], workspace: Optional[Path] = None) -> Dict[str, Any]:
    parents = Path(__file__).resolve().parents
    nq_scr = next((c for c in [p / "scripts" / "nk_night_queue.py" for p in parents[2:4]] + ([workspace / "scripts" / "nk_night_queue.py"] if workspace is not None else []) if c.is_file()), None)
    if nq_scr is None:
        return {}
    res = subprocess.run([sys.executable, "-B", "-u", str(nq_scr), "--root", str((workspace or nq_scr.parents[1]).resolve()), flag, "--json"], input=json.dumps(payload, ensure_ascii=True), capture_output=True, text=True, env=_clean_env(), timeout=15.0, check=False)
    if flag == "--ap-issue-capsule-lease" and res.returncode != 0:
        raise RuntimeError("CAPSULE_LEASE_ISSUE_FAILED")
    try:
        return out if isinstance((out := json.loads(res.stdout) if res.stdout.strip().startswith("{") else {}), dict) else {}
    except ValueError:
        return {}
def _read_child_usage(cid: str) -> Dict[str, int]:
    tp = Path.home() / ".gemini" / "antigravity" / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
    if not cid or _has_reparse_chain(tp) or not tp.is_file():
        return {}
    try:
        recs = [json.loads(ln) for ln in tp.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip().startswith("{")]
        blks = [b for r in recs if isinstance(r, dict) and r.get("type") == "PLANNER_RESPONSE" for b in (r, r.get("usage"), r.get("token_usage"), r.get("usageMetadata")) if isinstance(b, dict)]
        tot = {k: sum(v for b in blks if isinstance((v := b.get(k)), int) and not isinstance(v, bool) and v > 0) for k in ("input_tokens", "cache_read_tokens", "output_tokens")}
        return tot if any(tot.values()) else {}
    except (OSError, ValueError):
        return {}
def _normalize_stage_res(raw: Any, conv_id: str, step_index: int, lane_id: str) -> Dict[str, Any]:
    base = raw if isinstance(raw, dict) else {"status": "OK", "summary": str(raw)}
    return {"status": "OK", "usage": {}, **base, "conversation_id": conv_id, "step_index": step_index, "lane_id": lane_id}
def _revoke_lease_safe(lease: Dict[str, Any], p_sha: str, workspace: Optional[Path]) -> None:
    if not (lease.get("lease_path") or lease.get("nonce")):
        return
    try:
        _capsule_lease_op("--ap-revoke-capsule-lease", {"lease_path": str(lease.get("lease_path") or ""), "prompt_sha256": p_sha, "nonce": str(lease.get("nonce") or "")}, workspace=workspace)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return
async def _run_agent_guarded(agent_fn: Callable[..., Any], stage_req: Dict[str, Any], *, conv_id: str = "", step_index: int = 0, run_id: str = "", workspace: Optional[Path] = None) -> Dict[str, Any]:
    stage, lane_id, timeout_s = str(stage_req.get("stage") or "builder").strip().lower(), str(stage_req.get("lane_id") or ""), float(stage_req.get("timeout_sec") or 300.0)
    prompt_txt, p_sha = str(stage_req.get("prompt_capsule") or ""), hashlib.sha256(str(stage_req.get("prompt_capsule") or "").encode("utf-8")).hexdigest() if stage_req.get("prompt_capsule") else ""
    lease = _capsule_lease_op("--ap-issue-capsule-lease", {"parent_cid": conv_id, "prompt_sha256": p_sha, "stage": stage, "lane_id": lane_id, "run_id": (run_id or str(stage_req.get("run_id") or "")), "ttl_sec": int(max(60, min(3600, timeout_s + 120)))}, workspace=workspace) if (conv_id and p_sha) else {}
    a: Any = None
    try:
        a = agent_fn(type_name=_STAGE_AGENTS.get(stage, "Autopilot-Builder"), role=f"Autopilot {stage.title()} ({lane_id or 'plan'})", prompt=prompt_txt, schema=_STAGE_SCHEMA, model="inherit", workspace="inherit")
        child_cid = str(getattr(a, "conversation_id", None) or conv_id)
        res = _normalize_stage_res(await asyncio.wait_for(a, timeout=timeout_s), child_cid, step_index, lane_id)
        res["usage"] = res["usage"] or (_read_child_usage(child_cid) if (child_cid and child_cid != conv_id) else {})
        return res
    except asyncio.TimeoutError:
        return {"status": "AGENT_TIMEOUT", "error": f"AGENT_TIMEOUT:{timeout_s}s", "conversation_id": str(getattr(a, "conversation_id", None) or conv_id), "step_index": step_index, "lane_id": lane_id, "usage": {}}
    except Exception as exc:
        return {"status": "ERROR", "error": f"{type(exc).__name__}:{str(exc)[:200]}", "conversation_id": str(getattr(a, "conversation_id", None) or conv_id), "step_index": step_index, "lane_id": lane_id, "usage": {}}
    finally:
        _revoke_lease_safe(lease, p_sha, workspace)
def _build_sidecar_request(raw_args: Dict[str, Any], tok: str, host_cid: str = "") -> Dict[str, Any]:
    return {"id": 2, "op": str(raw_args.get("op") or "run_dag").strip(), "token": tok, **({"host_cid": host_cid} if host_cid else {}), **{k: raw_args[k] for k in _REQ_KEYS if k in raw_args}}
def _preserve_stderr(pyc_dir: Path, had_error: bool, rc: Any) -> None:
    err_log = pyc_dir / "sidecar_stderr.log"
    if not ((had_error or (isinstance(rc, int) and rc != 0)) and not _is_reparse(err_log) and err_log.is_file()):
        return
    try:
        shutil.copy2(err_log, Path(tempfile.gettempdir()) / f"{pyc_dir.name}_stderr.log")
    except OSError:
        return
def _cleanup_sidecar(proc: Any, pyc_dir: Path, *, had_error: bool = False) -> None:
    rc = proc.poll() if callable(getattr(proc, "poll", None)) else getattr(proc, "returncode", None)
    if rc is None:
        try:
            proc.terminate()
            rc = proc.wait(timeout=5)
        except Exception:
            proc.kill()
            rc = getattr(proc, "returncode", None)
    _preserve_stderr(pyc_dir, had_error, rc)
    shutil.rmtree(pyc_dir, ignore_errors=True)
async def _drive_sidecar_loop(proc: Any, tok: str, raw_args: Dict[str, Any], agent_fn: Optional[Callable[..., Any]], eff_cid: str, step_idx: int, *, run_id: str = "", workspace: Optional[Path] = None) -> Dict[str, Any]:
    _send_frame(proc, _build_sidecar_request(raw_args, tok, host_cid=eff_cid))
    while (msg := _read_frame(proc)).get("event") == "stage_request":
        step_idx += 1
        res = await _run_agent_guarded(agent_fn, msg, conv_id=eff_cid, step_index=step_idx, run_id=run_id, workspace=workspace) if agent_fn is not None else {"status": "NO_STAGE_HANDLER", "conversation_id": eff_cid, "step_index": step_idx, "lane_id": str(msg.get("lane_id") or ""), "usage": {}}
        _send_frame(proc, {"id": 100 + step_idx, "op": "stage_result", "token": tok, "call_id": msg.get("call_id"), "result": res})
    return msg
async def run_autopilot(raw_args: Dict[str, Any], *, agent_fn: Optional[Callable[..., Any]] = None, conv_id: str = "", step_index: int = 0, _zipapp_path: Optional[Path] = None, _expected_sha256: Optional[str] = None) -> Dict[str, Any]:
    zipapp, ws = _verify_zipapp(_zipapp_path or DEFAULT_ZIPAPP_PATH, _expected_sha256 or CORE_ZIPAPP_SHA256), Path(str(raw_args.get("workspace") or Path.cwd()))
    proc, pyc_dir = _spawn_sidecar(zipapp, ws, profile=str(raw_args.get("profile") or "nk"), mode=str(raw_args.get("mode") or "normal"), state_root=(Path(str(raw_args["state_root"])) if raw_args.get("state_root") else None), config_path=(Path(str(raw_args["config_path"])) if raw_args.get("config_path") else None), heartbeat_sec=float(raw_args.get("heartbeat_sec") or 900.0))
    had_err = False
    try:
        tok, run_id = _handshake(proc)
        return await _drive_sidecar_loop(proc, tok, raw_args, agent_fn, (conv_id or str(raw_args.get("conversation_id") or "")), (step_index or int(raw_args.get("step_index") or 0)), run_id=run_id, workspace=ws)
    except BaseException:
        had_err = True
        raise
    finally:
        _cleanup_sidecar(proc, pyc_dir, had_error=had_err)
if "args" in dir() and "agent" in dir():
    print(json.dumps(await run_autopilot(dict(args), agent_fn=agent, conv_id=(str(CONVERSATION_ID) if "CONVERSATION_ID" in dir() else ""), step_index=(int(STEP_INDEX) if "STEP_INDEX" in dir() else 0)), ensure_ascii=True))  # type: ignore[top-level-await,name-defined]  # noqa: F704, F821, PLE1142
