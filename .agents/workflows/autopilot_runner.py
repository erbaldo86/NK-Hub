"""Thin TCB-sealed Plane 1 workflow runner for Portable Control-Plane Autopilot v2.2."""

from __future__ import annotations

import asyncio, errno, hashlib, hmac, json, os, shutil, stat, subprocess, sys, tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Tuple

if TYPE_CHECKING:
    args: Dict[str, Any] = {}
    CONVERSATION_ID, STEP_INDEX = "", 0
    def agent(**kwargs: Any) -> Any: ...

CORE_ZIPAPP_SHA256 = "fcabf53e31f39aa0823610332ee67397c606a3e076cdf34dc01e13711f61bed7"
REQUIRED_PROTOCOL_VERSION = "2.1"
DEFAULT_ZIPAPP_PATH = Path(r"C:\Antigravity\autopilot-kit\autopilot_core.pyz")
_HEX64 = frozenset("0123456789abcdefABCDEF")
_STAGE_AGENTS: Dict[str, str] = {"builder": "Autopilot-Builder", "fixer": "Autopilot-Builder", "auditor": "Autopilot-Auditor"}
_STAGE_SCHEMA: Dict[str, Any] = {"type": "object", "properties": {"status": {"type": "string"}, "verdict": {"type": "string"}, "summary": {"type": "string"}}, "required": ["status"]}


def _is_reparse(path: Path) -> bool:
    try:
        st = os.lstat(path)
        return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except FileNotFoundError:
        return False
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
    if proc.stdout is None or not (raw := proc.stdout.readline()):
        raise RuntimeError("SIDECAR_STDOUT_EOF")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise RuntimeError("SIDECAR_INVALID_FRAME")
    return data


def _handshake(proc: Any) -> Tuple[str, str]:
    hello = _read_frame(proc)
    if hello.get("event") != "hello":
        raise RuntimeError("SIDECAR_HELLO_MISSING")
    ver = str(hello.get("protocol_version") or "")
    if ver != REQUIRED_PROTOCOL_VERSION:
        raise RuntimeError(f"PROTOCOL_VERSION_MISMATCH:{ver}!={REQUIRED_PROTOCOL_VERSION}")
    tok = str(hello.get("capability_token") or "")
    if len(tok) != 64 or not all(ch in _HEX64 for ch in tok):
        raise RuntimeError("SIDECAR_TOKEN_INVALID")
    _send_frame(proc, {"id": 1, "op": "handshake", "protocol_version": REQUIRED_PROTOCOL_VERSION, "token": tok})
    ack = _read_frame(proc)
    if ack.get("ok") is not True:
        raise RuntimeError(f"SIDECAR_HANDSHAKE_FAILED:{ack.get('error_code')}")
    return tok, str(hello.get("run_id") or "")


def _spawn_sidecar(zipapp_path: Path, workspace: Path, *, profile: str = "nk", mode: str = "normal", state_root: Optional[Path] = None, config_path: Optional[Path] = None, heartbeat_sec: float = 900.0) -> Tuple[subprocess.Popen[str], Path]:
    pyc_dir = Path(tempfile.mkdtemp(prefix="nk_ap_pyc_"))
    cmd = [sys.executable, "-I", "-B", "-u", "-X", f"pycache_prefix={pyc_dir}", str(zipapp_path), "serve", "--root", str(workspace.resolve()), "--profile", profile, "--mode", mode, "--heartbeat-sec", str(heartbeat_sec)]
    if state_root is not None:
        cmd.extend(["--state-root", str(state_root.resolve())])
    if config_path is not None:
        cmd.extend(["--config", str(config_path.resolve())])
    with open(pyc_dir / "sidecar_stderr.log", "w", encoding="utf-8", errors="replace") as err_fh:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err_fh, text=True, encoding="utf-8", bufsize=1)
    return proc, pyc_dir


def _normalize_stage_res(raw: Any, conv_id: str, step_index: int, lane_id: str) -> Dict[str, Any]:
    out: Dict[str, Any] = dict(raw) if isinstance(raw, dict) else {"status": "OK", "summary": str(raw)}
    out.setdefault("status", "OK")
    out.setdefault("usage", {})
    out["conversation_id"], out["step_index"], out["lane_id"] = conv_id, step_index, lane_id
    return out


async def _run_agent_guarded(agent_fn: Callable[..., Any], stage_req: Dict[str, Any], *, conv_id: str = "", step_index: int = 0) -> Dict[str, Any]:
    stage, lane_id, timeout_s = str(stage_req.get("stage") or "builder").strip().lower(), str(stage_req.get("lane_id") or ""), float(stage_req.get("timeout_sec") or 300.0)
    a = agent_fn(type_name=_STAGE_AGENTS.get(stage, "Autopilot-Builder"), role=f"Autopilot {stage.title()} ({lane_id or 'plan'})", prompt=str(stage_req.get("prompt_capsule") or ""), schema=_STAGE_SCHEMA, model="inherit", workspace="inherit")
    try:
        raw = await asyncio.wait_for(a, timeout=timeout_s)
        return _normalize_stage_res(raw, str(getattr(a, "conversation_id", None) or conv_id), step_index, lane_id)
    except asyncio.TimeoutError:
        return {"status": "AGENT_TIMEOUT", "error": f"AGENT_TIMEOUT:{timeout_s}s", "conversation_id": str(getattr(a, "conversation_id", None) or conv_id), "step_index": step_index, "lane_id": lane_id, "usage": {}}
    except Exception as exc:
        return {"status": "ERROR", "error": f"{type(exc).__name__}:{str(exc)[:200]}", "conversation_id": str(getattr(a, "conversation_id", None) or conv_id), "step_index": step_index, "lane_id": lane_id, "usage": {}}


def _build_sidecar_request(raw_args: Dict[str, Any], tok: str, host_cid: str = "") -> Dict[str, Any]:
    req: Dict[str, Any] = {"id": 2, "op": str(raw_args.get("op") or "run_dag").strip(), "token": tok}
    for key in ("dry_run", "plan_ids", "completed_ids", "allow_external_deps", "summary_path", "owner_cid", "host_cid", "repo_path", "keep"):
        if key in raw_args:
            req[key] = raw_args[key]
    if host_cid and "host_cid" not in req:
        req["host_cid"] = host_cid
    return req


def _cleanup_sidecar(proc: Any, pyc_dir: Path) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
    shutil.rmtree(pyc_dir, ignore_errors=True)


async def _drive_sidecar_loop(proc: Any, tok: str, raw_args: Dict[str, Any], agent_fn: Optional[Callable[..., Any]], eff_cid: str, step_idx: int) -> Dict[str, Any]:
    _send_frame(proc, _build_sidecar_request(raw_args, tok, host_cid=eff_cid))
    while True:
        msg = _read_frame(proc)
        if msg.get("event") != "stage_request":
            return msg
        step_idx += 1
        res = await _run_agent_guarded(agent_fn, msg, conv_id=eff_cid, step_index=step_idx) if agent_fn is not None else {"status": "NO_STAGE_HANDLER", "conversation_id": eff_cid, "step_index": step_idx, "lane_id": str(msg.get("lane_id") or ""), "usage": {}}
        _send_frame(proc, {"id": 100 + step_idx, "op": "stage_result", "token": tok, "call_id": msg.get("call_id"), "result": res})


async def run_autopilot(raw_args: Dict[str, Any], *, agent_fn: Optional[Callable[..., Any]] = None, conv_id: str = "", step_index: int = 0, _zipapp_path: Optional[Path] = None, _expected_sha256: Optional[str] = None) -> Dict[str, Any]:
    zipapp = _verify_zipapp(_zipapp_path if _zipapp_path is not None else DEFAULT_ZIPAPP_PATH, _expected_sha256 if _expected_sha256 is not None else CORE_ZIPAPP_SHA256)
    sr = Path(str(raw_args["state_root"])) if raw_args.get("state_root") else None
    cfg = Path(str(raw_args["config_path"])) if raw_args.get("config_path") else None
    proc, pyc_dir = _spawn_sidecar(zipapp, Path(str(raw_args.get("workspace") or Path.cwd())), profile=str(raw_args.get("profile") or "nk"), mode=str(raw_args.get("mode") or "normal"), state_root=sr, config_path=cfg, heartbeat_sec=float(raw_args.get("heartbeat_sec") or 900.0))
    try:
        tok, _run_id = _handshake(proc)
        return await _drive_sidecar_loop(proc, tok, raw_args, agent_fn, (conv_id or str(raw_args.get("conversation_id") or "")), (step_index or int(raw_args.get("step_index") or 0)))
    finally:
        _cleanup_sidecar(proc, pyc_dir)


if "args" in dir() and "agent" in dir():
    _cid = str(CONVERSATION_ID) if "CONVERSATION_ID" in dir() else ""  # type: ignore[name-defined]  # noqa: F821
    _sidx = int(STEP_INDEX) if "STEP_INDEX" in dir() else 0  # type: ignore[name-defined]  # noqa: F821
    print(json.dumps(await run_autopilot(dict(args), agent_fn=agent, conv_id=_cid, step_index=_sidx), ensure_ascii=True))  # type: ignore[top-level-await]  # noqa: F704, F821, PLE1142
