"""Thin TCB-sealed Plane 1 workflow runner for Portable Control-Plane Autopilot v2.3."""
from __future__ import annotations
import asyncio, errno, hashlib, hmac, json, math, os, shutil, stat, subprocess, sys, tempfile
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Tuple
if TYPE_CHECKING:
    args, CONVERSATION_ID, STEP_INDEX = {}, "", 0  # type: ignore[var-annotated]
    def agent(**kwargs: Any) -> Any:
        ...
CORE_ZIPAPP_SHA256, REQUIRED_PROTOCOL_VERSION, DEFAULT_ZIPAPP_PATH, _HEX64 = "b2ecbfd14b3d7f4d3df6f574e7bd10ea7320ad006677321407baad53c85cd209", "2.1", Path(r"C:\Antigravity\autopilot-kit\autopilot_core.pyz"), frozenset("0123456789abcdefABCDEF")
_STAGE_AGENTS, _STAGE_SCHEMA, _REQ_KEYS, _USAGE_MAP = {"builder": "Autopilot-Builder", "fixer": "Autopilot-Builder", "auditor": "Autopilot-Auditor"}, {"type": "object", "properties": {"status": {"type": "string"}, "verdict": {"type": "string"}, "summary": {"type": "string"}}, "required": ["status"]}, ("dry_run", "plan_ids", "completed_ids", "allow_external_deps", "summary_path", "owner_cid", "host_cid", "repo_path", "keep", "max_plans_per_window"), (("input_tokens", "promptTokenCount"), ("cache_read_tokens", "cachedContentTokenCount"), ("output_tokens", "candidatesTokenCount"))
def _clean_env() -> Dict[str, str]:
    return {k: v for k, v in os.environ.items() if k.upper() != "ANTIGRAVITY_CSRF_TOKEN"}
def _has_reparse_chain(path: Path) -> bool:
    for p in (path, *path.parents):
        try:
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
                return True
        except OSError as exc:
            if getattr(exc, "errno", None) != errno.ENOENT:
                return True
    return False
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
    try:
        with open(pyc_dir / "sidecar_stderr.log", "w", encoding="utf-8", errors="replace") as err_fh:
            return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err_fh, env=_clean_env(), text=True, encoding="utf-8", bufsize=1), pyc_dir
    except BaseException:
        shutil.rmtree(pyc_dir, ignore_errors=True)
        raise
def _capsule_lease_op(flag: str, payload: Dict[str, Any], workspace: Optional[Path] = None) -> Dict[str, Any]:
    nq_scr = next((c for c in (p / "scripts" / "nk_night_queue.py" for p in Path(__file__).resolve().parents[2:4]) if c.is_file() and not _has_reparse_chain(c)), None)
    if nq_scr is None:
        raise RuntimeError("CAPSULE_LEASE_SCRIPT_MISSING")
    res = subprocess.run([sys.executable, "-B", "-u", str(nq_scr), "--root", str((workspace or nq_scr.parents[1]).resolve()), flag, "--json"], input=json.dumps(payload, ensure_ascii=True), capture_output=True, text=True, env=_clean_env(), timeout=15.0, check=False)
    if flag == "--ap-issue-capsule-lease" and res.returncode != 0:
        raise RuntimeError(f"CAPSULE_LEASE_ISSUE_FAILED:{res.returncode}")
    try:
        out = json.loads(res.stdout) if res.stdout.strip().startswith("{") else {}
    except ValueError as exc:
        if flag == "--ap-issue-capsule-lease":
            raise RuntimeError("CAPSULE_LEASE_BAD_JSON") from exc
        return {}
    return out if isinstance(out, dict) else {}
def _parse_usage_line(ln: str) -> Dict[str, int]:
    with suppress(ValueError):
        rec = json.loads(ln) if ln.strip().startswith("{") else None
        if isinstance(rec, dict) and rec.get("type") == "PLANNER_RESPONSE":
            blk = next((c for c in (rec.get("usage"), rec.get("token_usage"), rec.get("usageMetadata")) if isinstance(c, dict) and c), rec)
            d = {sk: v for sk, gk in _USAGE_MAP if isinstance((v := (blk.get(sk) if isinstance(blk.get(sk), int) and not isinstance(blk.get(sk), bool) else blk.get(gk))), int) and not isinstance(v, bool) and v > 0}
            if not (isinstance(blk.get("input_tokens"), int) and not isinstance(blk.get("input_tokens"), bool)) and "input_tokens" in d and "cache_read_tokens" in d:
                d["input_tokens"] = max(0, d["input_tokens"] - d["cache_read_tokens"])
            return d
    return {}
def _read_child_usage(cid: str) -> Dict[str, int]:
    if not (cid and len(cid) <= 64 and all(ch.isalnum() or ch in "_-" for ch in cid)):
        return {}
    logs = Path.home() / ".gemini" / "antigravity" / "brain" / cid / ".system_generated" / "logs"
    tp = next((c for c in (logs / "transcript_full.jsonl", logs / "transcript.jsonl") if not _has_reparse_chain(c) and c.is_file()), None)
    with suppress(OSError):
        blks = [_parse_usage_line(ln) for ln in (tp.read_text(encoding="utf-8", errors="replace").splitlines() if tp is not None else ())]
        tot = {sk: sum(b.get(sk, 0) for b in blks) for sk, _ in _USAGE_MAP}
        return tot if any(tot.values()) else {}
    return {}
async def _run_agent_guarded(agent_fn: Callable[..., Any], stage_req: Dict[str, Any], *, conv_id: str = "", step_index: int = 0, run_id: str = "", workspace: Optional[Path] = None) -> Dict[str, Any]:
    stage, lane_id, prompt_txt = str(stage_req.get("stage") or "builder").strip().lower(), str(stage_req.get("lane_id") or ""), str(stage_req.get("prompt_capsule") or "")
    p_sha, lease, a, timed_out, done, real_child, timeout_s = (hashlib.sha256(prompt_txt.strip().encode("utf-8")).hexdigest() if prompt_txt.strip() else ""), {}, None, False, False, "", 300.0
    try:
        timeout_s = -1.0 if isinstance(stage_req.get("timeout_sec"), bool) else (300.0 if stage_req.get("timeout_sec") in (None, "") else float(stage_req.get("timeout_sec")))
        if not math.isfinite(timeout_s) or timeout_s <= 0.0:
            raise ValueError(f"INVALID_TIMEOUT_SEC:{stage_req.get('timeout_sec')!r}")
        if not conv_id or not p_sha:
            raise RuntimeError("CAPSULE_LEASE_INPUT_MISSING")
        lease = _capsule_lease_op("--ap-issue-capsule-lease", {"parent_cid": conv_id, "prompt_sha256": p_sha, "stage": stage, "lane_id": lane_id, "run_id": (run_id or str(stage_req.get("run_id") or "")), "ttl_sec": int(max(60, min(3600, timeout_s + 120)))}, workspace=workspace)
        a = agent_fn(type_name=_STAGE_AGENTS.get(stage, "Autopilot-Builder"), role=f"Autopilot {stage.title()} ({lane_id or 'plan'})", prompt=prompt_txt, schema=_STAGE_SCHEMA, model="inherit", workspace="inherit")
        raw = await asyncio.wait_for(a, timeout=timeout_s)
        real_child, done = str(getattr(a, "conversation_id", None) or (raw.get("conversation_id") if isinstance(raw, dict) else None) or ""), True
        res = {"status": "OK", "usage": {}, **(raw if isinstance(raw, dict) else {"status": "OK", "summary": str(raw)}), "conversation_id": real_child or conv_id, "step_index": step_index, "lane_id": lane_id}
        return {**res, "usage": res["usage"] or (_read_child_usage(real_child) if (real_child and real_child != conv_id) else {})}
    except Exception as exc:
        timed_out, done, real_child = isinstance(exc, asyncio.TimeoutError), True, str(getattr(a, "conversation_id", None) or "")
        st, err = ("AGENT_TIMEOUT", f"AGENT_TIMEOUT:{timeout_s}s") if timed_out else ("ERROR", f"{type(exc).__name__}:{str(exc)[:200]}")
        return {"status": st, "error": err, "conversation_id": real_child or conv_id, "step_index": step_index, "lane_id": lane_id, "usage": {}}
    finally:
        if lease.get("lease_path") or lease.get("nonce"):
            with suppress(OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                _capsule_lease_op("--ap-revoke-capsule-lease", {"lease_path": str(lease.get("lease_path") or ""), "prompt_sha256": p_sha, "nonce": str(lease.get("nonce") or ""), "timed_out": (timed_out or (a is not None and not done)), "child_cid": ("" if (ec := (real_child or str(getattr(a, "conversation_id", None) or ""))) == conv_id else ec), "parent_cid": conv_id, "stage": stage}, workspace=workspace)
def _build_sidecar_request(raw_args: Dict[str, Any], tok: str, host_cid: str = "") -> Dict[str, Any]:
    return {"id": 2, "op": str(raw_args.get("op") or "run_dag").strip(), "token": tok, **({"host_cid": host_cid} if host_cid else {}), **{k: raw_args[k] for k in _REQ_KEYS if k in raw_args}}
def _cleanup_sidecar(proc: Any, pyc_dir: Path, *, had_error: bool = False, tok: str = "") -> None:
    rc = proc.poll() if callable(getattr(proc, "poll", None)) else getattr(proc, "returncode", None)
    steps = ([(lambda: _send_frame(proc, {"id": 999, "op": "shutdown", "token": tok}), 3)] if tok else []) + [(proc.terminate, 5), (proc.kill, 5)]
    for fn, wait_s in steps:
        if rc is not None:
            break
        try:
            fn()
            rc = proc.wait(timeout=wait_s)
        except Exception:
            rc = proc.poll() if callable(getattr(proc, "poll", None)) else getattr(proc, "returncode", None)
    for st in (s for s in (getattr(proc, "stdin", None), getattr(proc, "stdout", None)) if s is not None):
        with suppress(OSError):
            st.close()
    if (had_error or (isinstance(rc, int) and rc != 0)) and not _has_reparse_chain(err_log := pyc_dir / "sidecar_stderr.log") and err_log.is_file():
        with suppress(OSError):
            shutil.copy2(err_log, Path(tempfile.gettempdir()) / f"{pyc_dir.name}_stderr.log")
    shutil.rmtree(pyc_dir, ignore_errors=True)
async def _drive_sidecar_loop(proc: Any, tok: str, raw_args: Dict[str, Any], agent_fn: Optional[Callable[..., Any]], eff_cid: str, step_idx: int, *, run_id: str = "", workspace: Optional[Path] = None) -> Dict[str, Any]:
    _send_frame(proc, _build_sidecar_request(raw_args, tok, host_cid=eff_cid))
    while (msg := _read_frame(proc)).get("event") == "stage_request":
        step_idx += 1
        res = await _run_agent_guarded(agent_fn, msg, conv_id=eff_cid, step_index=step_idx, run_id=run_id, workspace=workspace) if agent_fn is not None else {"status": "NO_STAGE_HANDLER", "conversation_id": eff_cid, "step_index": step_idx, "lane_id": str(msg.get("lane_id") or ""), "usage": {}}
        _send_frame(proc, {"id": 100 + step_idx, "op": "stage_result", "token": tok, "call_id": msg.get("call_id"), "result": res})
    return msg
async def run_autopilot(raw_args: Dict[str, Any], *, agent_fn: Optional[Callable[..., Any]] = None, conv_id: str = "", step_index: int = 0, _zipapp_path: Optional[Path] = None, _expected_sha256: Optional[str] = None) -> Dict[str, Any]:
    zipapp, ws, had_err, tok = _verify_zipapp(_zipapp_path or DEFAULT_ZIPAPP_PATH, _expected_sha256 or CORE_ZIPAPP_SHA256), Path(str(raw_args.get("workspace") or Path.cwd())), False, ""
    proc, pyc_dir = _spawn_sidecar(zipapp, ws, profile=str(raw_args.get("profile") or "nk"), mode=str(raw_args.get("mode") or "normal"), state_root=(Path(str(raw_args["state_root"])) if raw_args.get("state_root") else None), config_path=(Path(str(raw_args["config_path"])) if raw_args.get("config_path") else None), heartbeat_sec=float(raw_args.get("heartbeat_sec") or 900.0))
    try:
        tok, run_id = _handshake(proc)
        return await _drive_sidecar_loop(proc, tok, raw_args, agent_fn, (conv_id or str(raw_args.get("conversation_id") or "")), (step_index or int(raw_args.get("step_index") or 0)), run_id=run_id, workspace=ws)
    except BaseException:
        had_err = True
        raise
    finally:
        _cleanup_sidecar(proc, pyc_dir, had_error=had_err, tok=tok)
if "args" in dir() and "agent" in dir():
    print(json.dumps(await run_autopilot(dict(args), agent_fn=agent, conv_id=(str(CONVERSATION_ID) if "CONVERSATION_ID" in dir() else ""), step_index=(int(STEP_INDEX) if "STEP_INDEX" in dir() else 0)), ensure_ascii=True))  # type: ignore[top-level-await,name-defined]  # noqa: F704, F821, PLE1142
