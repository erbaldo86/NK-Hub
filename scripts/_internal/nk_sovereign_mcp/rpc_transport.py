# -*- coding: utf-8 -*-
"""Framing stdio JSON-RPC 2.0, dispatch tool e worker broker post-verifica per nk-sovereign-mcp (pure stdlib -S)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from _internal.nk_common.staging_manifest import no_dup_pairs_hook

_MAX_RPC_BODY_BYTES = 16 * 1024 * 1024
_MAX_RPC_HDR_BYTES = 16384
_MAX_RPC_HEADERS = 32


class _RpcFramingError(ValueError):
    """Errore JSON-RPC/framing che preserva la modalita Content-Length rilevata."""

    def __init__(self, message: str, *, use_cl: bool = False) -> None:
        super().__init__(message)
        self.use_cl = use_cl


def _parse_cl_header_val(raw_val: bytes) -> int:
    try:
        length = int(raw_val.strip())
    except ValueError as exc:
        raise _RpcFramingError("Header Content-Length non intero.", use_cl=True) from exc
    if length <= 0 or length > _MAX_RPC_BODY_BYTES:
        raise _RpcFramingError(f"Content-Length fuori limiti: {length}", use_cl=True)
    return length


def _next_lsp_header_line(buf: Any, seen_cl: bool) -> bytes:
    nxt = buf.readline(_MAX_RPC_HDR_BYTES + 1)
    if nxt == b"":
        raise EOFError("EOF inatteso negli header Content-Length.")
    if len(nxt) > _MAX_RPC_HDR_BYTES:
        raise _RpcFramingError("Header LSP oltre il limite.", use_cl=seen_cl)
    return nxt.strip()


def _read_lsp_headers(buf: Any, first_stripped: bytes) -> int:
    length: Optional[int] = None
    cur: Optional[bytes] = first_stripped
    seen_cl, saw_blank = False, False
    for _ in range(_MAX_RPC_HEADERS):
        cur_line = cur if cur is not None else _next_lsp_header_line(buf, seen_cl)
        cur = None
        if not cur_line:
            saw_blank = True
            break
        if b":" not in cur_line:
            raise _RpcFramingError("Framing JSON-RPC non riconosciuto.", use_cl=seen_cl)
        name_b, val_b = cur_line.split(b":", 1)
        if name_b.strip().lower() == b"content-length":
            if length is not None:
                raise _RpcFramingError("Header Content-Length duplicato.", use_cl=True)
            seen_cl, length = True, _parse_cl_header_val(val_b)
    if not saw_blank or length is None:
        raise _RpcFramingError("Header Content-Length mancante o terminatore blank-line assente.", use_cl=seen_cl)
    return length


def _read_exact_body(buf: Any, length: int) -> Any:
    body = bytearray()
    while len(body) < length:
        if not (chunk := buf.read(length - len(body))):
            raise EOFError("EOF inatteso nel payload Content-Length.")
        body.extend(chunk)
    try:
        return json.loads(bytes(body).decode("utf-8"), object_pairs_hook=no_dup_pairs_hook)
    except (ValueError, UnicodeDecodeError) as exc:
        raise _RpcFramingError(str(exc), use_cl=True) from exc


def _drain_oversized_line(buf: Any, line: bytes) -> None:
    cur = line
    while not cur.endswith(b"\n"):
        cur = buf.readline(65536)
        if not cur:
            break


def _read_rpc_message() -> Tuple[Optional[Any], bool]:
    buf = sys.stdin.buffer
    while line := buf.readline(_MAX_RPC_BODY_BYTES + 1):
        if len(line) > _MAX_RPC_BODY_BYTES:
            _drain_oversized_line(buf, line)
            raise _RpcFramingError("Riga JSON-RPC supera il limite massimo.", use_cl=False)
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith((b"{", b"[")):
            try:
                return json.loads(stripped.decode("utf-8"), object_pairs_hook=no_dup_pairs_hook), False
            except (ValueError, UnicodeDecodeError) as exc:
                raise _RpcFramingError(str(exc), use_cl=False) from exc
        length = _read_lsp_headers(buf, stripped)
        return _read_exact_body(buf, length), True
    return None, False


def _write_rpc_message(payload: Dict[str, Any], use_cl: bool) -> None:
    raw, out = json.dumps(payload, ensure_ascii=False).encode("utf-8"), sys.stdout.buffer
    out.write((f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw) if use_cl else (raw + b"\n"))
    out.flush()


def _dispatch_rpc_tools_call(req_id: Any, params: Dict[str, Any], repo_root: Path, core: Any, ex_mod: Any) -> Dict[str, Any]:
    t_name = str(params.get("name") or "")
    try:
        receipt = core.dispatch_tool_call(t_name, params.get("arguments") or {}, repo_root)
    except Exception as exc:
        receipt = ex_mod.build_signed_mcp_receipt(
            repo_root, tool_name=t_name or "unknown", status="ERROR", conv_id="mcp_error",
            exit_code=1, reason=f"tool_dispatch_error:{exc}",
        )
    return {
        "jsonrpc": "2.0", "id": req_id,
        "result": {"content": [{"type": "text", "text": json.dumps(receipt, ensure_ascii=False)}], "structuredContent": receipt, "isError": receipt.get("status") != "OK"},
    }


def _handle_rpc_request(req: Dict[str, Any], repo_root: Path, core: Any, ex_mod: Any) -> Optional[Dict[str, Any]]:
    req_id, raw_method = req.get("id"), req.get("method")
    if req_id is None or raw_method == "notifications/initialized":
        return None
    if not isinstance(raw_method, str) or not raw_method:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Invalid Request: missing method."}}
    params = req.get("params") if isinstance(req.get("params"), dict) else {}
    if raw_method == "initialize":
        proto = str(params.get("protocolVersion") or "2024-11-05")
        return {"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": proto, "capabilities": {"tools": {}}, "serverInfo": {"name": "nk-sovereign-mcp", "version": "1.0.0"}}}
    if raw_method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if raw_method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": core.TOOL_DEFINITIONS}}
    if raw_method == "tools/call":
        return _dispatch_rpc_tools_call(req_id, params, repo_root, core, ex_mod)
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {raw_method}"}}


def _dispatch_rpc_loop(repo_root: Path, core: Any, ex_mod: Any) -> None:
    while True:
        try:
            req, use_cl = _read_rpc_message()
        except (ValueError, UnicodeDecodeError, EOFError) as exc:
            err_cl = bool(getattr(exc, "use_cl", False))
            _write_rpc_message({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}, err_cl)
            if isinstance(exc, EOFError):
                break
            continue
        if req is None:
            break
        if not isinstance(req, dict):
            _write_rpc_message({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: batch arrays and non-object requests are not supported."}}, use_cl)
            continue
        if (resp := _handle_rpc_request(req, repo_root, core, ex_mod)) is not None:
            _write_rpc_message(resp, use_cl)


def run_broker_worker_dispatch() -> int:
    """Esegue TokenBroker.evaluate_and_promote da stdin dopo verifica lock e anti-staging."""
    payload = json.loads(sys.stdin.read() or "{}", object_pairs_hook=no_dup_pairs_hook)
    if not isinstance(payload, dict):
        raise ValueError("Payload worker non valido.")
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker

    res = TokenBroker.evaluate_and_promote(
        payload["repo_root"], str(payload.get("conv_id") or ""),
        lane_id=payload.get("lane_id"), milestone=payload.get("milestone"),
        dast_report=payload.get("dast_report"), rsi_report=payload.get("rsi_report"),
        dry_run=bool(payload.get("dry_run", False)),
        reason=str(payload.get("reason") or "Sovereign Broker Tier B attested promotion"),
        git_sync=bool(payload.get("git_sync", False)),
        verify_baseline=bool(payload.get("verify_baseline", False)),
        keep_staging=bool(payload.get("keep_staging", False)),
    )
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0
