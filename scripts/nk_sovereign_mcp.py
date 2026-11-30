#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Server MCP stdio JSON-RPC 2.0 fail-closed nk-sovereign-mcp (pure stdlib -I -S).
@domain_id: DOM-01
"""

from __future__ import annotations

__nk_domain__: str = "DOM-01"

import argparse, errno, hashlib, hmac, importlib.abc, importlib.machinery, json, os, stat, sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

_REQUIRED_LOCK_FILES = (
    "nk_sovereign_mcp.py",
    "_internal/nk_sovereign_mcp/__init__.py",
    "_internal/nk_sovereign_mcp/handlers_core.py",
    "_internal/nk_sovereign_mcp/handlers_exec.py",
    "_internal/nk_sovereign_mcp/token_broker.py",
)
_TRANSITIVE_LOCK_FILES = (
    "_internal/__init__.py",
    "_internal/nk_sovereign_mcp/handlers_schema.py",
    "_internal/nk_sovereign_mcp/win32_job.py",
    "_internal/nk_sovereign_mcp/broker_proofs.py",
    "_internal/nk_common/__init__.py",
    "_internal/nk_common/autonomous_queue.py",
    "_internal/nk_common/command_ledger.py",
    "_internal/nk_common/commit_train_crypto.py",
    "_internal/nk_common/commit_train_io.py",
    "_internal/nk_common/commit_train_store.py",
    "_internal/nk_common/constants.py",
    "_internal/nk_common/facade_boot.py",
    "_internal/nk_common/gt14_envelope.py",
    "_internal/nk_common/io.py",
    "_internal/nk_common/lane_paths.py",
    "_internal/nk_common/lane_registry.py",
    "_internal/nk_common/lane_registry_io.py",
    "_internal/nk_common/nvme_storage_guards.py",
    "_internal/nk_common/oracle_lock.py",
    "_internal/nk_common/paths.py",
    "_internal/nk_common/report_signing.py",
    "_internal/nk_common/session_grant_store.py",
    "_internal/nk_common/session_grant_validation.py",
    "_internal/nk_common/staging_manifest.py",
    "_internal/nk_common/tas_ssot_io.py",
    "_internal/nk_common/win32_mutex.py",
    "_internal/win32_2pc_engine/__init__.py",
    "_internal/win32_2pc_engine/constants.py",
    "_internal/win32_2pc_engine/governance_auth.py",
    "_internal/win32_2pc_engine/guards_ratchet.py",
    "_internal/win32_2pc_engine/io_and_paths.py",
    "_internal/win32_2pc_engine/ipc_fallback.py",
    "_internal/win32_2pc_engine/mutex.py",
    "_internal/win32_2pc_engine/nonce_store.py",
    "_internal/win32_2pc_engine/tensor_session_guard.py",
    "_internal/win32_2pc_engine/tensor_session_helpers.py",
    "_internal/win32_2pc_engine/tier_ast_closure.py",
    "_internal/win32_2pc_engine/tier_classifier.py",
)
_HEX_64_CHARS = frozenset("0123456789abcdefABCDEF")
_MAX_RPC_BODY_BYTES = 16 * 1024 * 1024
_MAX_RPC_HDR_BYTES = 16384
_MAX_RPC_HEADERS = 32


class _RpcFramingError(ValueError):
    """Errore JSON-RPC/framing che preserva la modalita Content-Length rilevata."""

    def __init__(self, message: str, *, use_cl: bool = False) -> None:
        super().__init__(message)
        self.use_cl = use_cl


def _is_reparse(path: Path) -> bool:
    try:
        if path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)()):
            return True
        return bool(getattr(os.lstat(path), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except FileNotFoundError:
        return False
    except OSError as exc:
        return getattr(exc, "errno", None) != errno.ENOENT


def _has_reparse_chain(path: Path) -> bool:
    """Verifica reparse/symlink su path e tutti i genitori prima di .resolve()."""
    try:
        parts = path.parts
        if not parts:
            return True
        cur = Path(parts[0]) if path.is_absolute() else Path.cwd()
        if _is_reparse(cur) or any(_is_reparse(anc) for anc in cur.parents):
            return True
        for part in parts[1 if path.is_absolute() else 0 :]:
            if part in ("", "."):
                continue
            cur = cur.parent if part == ".." else (cur / part)
            if _is_reparse(cur):
                return True
    except OSError:
        return True
    return False


def _has_staging_part(p_val: Optional[Path]) -> bool:
    return p_val is not None and any(part.lower() == ".staging" for part in p_val.parts)


def _real_path_safe(raw_str: str) -> Optional[Path]:
    try:
        return Path(os.path.realpath(raw_str))
    except OSError:
        return None


def _is_staging_path(raw: Any) -> bool:
    return bool(raw) and (_has_staging_part(Path(str(raw))) or _has_staging_part(_real_path_safe(str(raw))))


def _is_blocked_spec_loc(loc: Any) -> bool:
    if not loc or str(loc) in ("namespace", "frozen", "built-in"):
        return False
    return _is_staging_path(loc) or _has_reparse_chain(Path(str(loc)))


class _AntiStagingFinder(importlib.abc.MetaPathFinder):
    """Impedisce qualsiasi caricamento moduli o package da directory .staging/ o reparse."""

    def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> Any:
        if any(_is_blocked_spec_loc(p) for p in (path or ())):
            raise ImportError(f"Import da .staging o reparse vietato: {fullname}")
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if spec is not None and spec.origin and _is_blocked_spec_loc(spec.origin):
            raise ImportError(f"Origin da .staging o reparse vietato: {spec.origin}")
        if spec is not None and any(_is_blocked_spec_loc(loc) for loc in (spec.submodule_search_locations or ())):
            raise ImportError(f"Package da .staging o reparse vietato: {fullname}")
        return None


def _no_dup_hook(pairs: list[tuple[str, Any]]) -> Dict[str, Any]:
    obj: Dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f"Chiave JSON duplicata: {k!r}")
        obj[k] = v
    return obj


def _hash_matches_eol(file_path: Path, expected_hex: str) -> bool:
    if not isinstance(expected_hex, str) or len(expected_hex) != 64 or _is_reparse(file_path) or not file_path.is_file():
        return False
    exp, raw = expected_hex.lower(), file_path.read_bytes()
    lf = raw.replace(b"\r\n", b"\n")
    return any(hmac.compare_digest(hashlib.sha256(buf).hexdigest(), exp) for buf in (raw, lf, lf.replace(b"\n", b"\r\n")))


def _assert_valid_combined_sha(data: Dict[str, Any], files_map: Dict[str, Any]) -> None:
    comb = data.get("combined_sha256")
    if not isinstance(comb, str) or len(comb) != 64 or not all(c in _HEX_64_CHARS for c in comb):
        raise RuntimeError("governance_lock.json combined_sha256 assente o non valido.")
    exp_comb = hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()
    if not hmac.compare_digest(comb.lower(), exp_comb):
        raise RuntimeError("governance_lock.json combined_sha256 mismatch.")


def _load_gov_lock_files(repo_root: Path) -> Dict[str, Any]:
    lock_path = repo_root / "nk_tracking" / "governance_lock.json"
    if _has_reparse_chain(lock_path) or not lock_path.is_file():
        raise RuntimeError(f"governance_lock.json assente o non valido: {lock_path}")
    data = json.loads(lock_path.read_text(encoding="utf-8-sig"), object_pairs_hook=_no_dup_hook)
    files_map = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files_map, dict) or not files_map:
        raise RuntimeError("governance_lock.json privo di mappa 'files' valida.")
    _assert_valid_combined_sha(data, files_map)
    return files_map


def _verify_lock_entry(rel: str, script_dir: Path, resolved_dir: Path, expected_sha: str) -> None:
    raw_cand = script_dir / rel
    if _has_reparse_chain(raw_cand):
        raise RuntimeError(f"Reparse point vietato su: {rel}")
    cand = raw_cand.resolve()
    if resolved_dir not in cand.parents or not _hash_matches_eol(cand, expected_sha):
        raise RuntimeError(f"Integrita SHA-256 fallita per: {rel}")


def _verify_lock_files_map(files_map: Dict[str, Any], script_dir: Path, resolved_dir: Path, require_all_transitive: bool) -> None:
    req_list = (*_REQUIRED_LOCK_FILES, *_TRANSITIVE_LOCK_FILES) if require_all_transitive else _REQUIRED_LOCK_FILES
    for req_rel in req_list:
        if req_rel not in files_map:
            raise RuntimeError(f"File obbligatorio assente da governance_lock.json: {req_rel}")
    for rel in (*_REQUIRED_LOCK_FILES, *(r for r in _TRANSITIVE_LOCK_FILES if r in files_map)):
        _verify_lock_entry(rel, script_dir, resolved_dir, str(files_map[rel]))


def _verify_self_integrity(repo_root: Path, script_dir: Path) -> None:
    """Verifica fail-closed governance_lock.json su script MCP e moduli transitivi."""
    if any(_is_staging_path(p) or _has_reparse_chain(p) for p in (script_dir, repo_root)):
        raise RuntimeError("Percorso server o repo_root non sicuro (.staging o reparse).")
    resolved_dir = script_dir.resolve()
    if os.path.normcase(str(resolved_dir)) != os.path.normcase(str((repo_root / "scripts").resolve())):
        raise RuntimeError(f"script_dir non corrisponde a repo_root/scripts: {resolved_dir}")
    files_map = _load_gov_lock_files(repo_root)
    require_full = (repo_root / ".agents" / "skills").is_dir() or (repo_root / "nk_genome").is_dir() or (script_dir / "_internal" / "nk_sovereign_mcp").is_dir()
    _verify_lock_files_map(files_map, script_dir, resolved_dir, require_full)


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
        return json.loads(bytes(body).decode("utf-8"), object_pairs_hook=_no_dup_hook)
    except (ValueError, UnicodeDecodeError) as exc:
        raise _RpcFramingError(str(exc), use_cl=True) from exc


def _read_rpc_message() -> Tuple[Optional[Any], bool]:
    buf = sys.stdin.buffer
    while line := buf.readline(_MAX_RPC_BODY_BYTES + 1):
        if len(line) > _MAX_RPC_BODY_BYTES:
            raise _RpcFramingError("Riga JSON-RPC supera il limite massimo.", use_cl=False)
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith((b"{", b"[")):
            try:
                return json.loads(stripped.decode("utf-8"), object_pairs_hook=_no_dup_hook), False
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
        receipt = ex_mod.build_signed_mcp_receipt(repo_root, tool_name=t_name or "unknown", status="ERROR", conv_id="mcp_error", exit_code=1, reason=f"tool_dispatch_error:{exc}")
    return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(receipt, ensure_ascii=False)}], "structuredContent": receipt, "isError": receipt.get("status") != "OK"}}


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


def main() -> int:
    parser = argparse.ArgumentParser(description="nk-sovereign-mcp stdio JSON-RPC 2.0 server")
    parser.add_argument("--repo-root", type=str, default=None, help="Root del repository NK_Hub")
    args = parser.parse_args()
    raw_script = Path(__file__)
    raw_repo = Path(args.repo_root or os.environ.get("NK_SOVEREIGN_REPO_ROOT") or str(raw_script.parent.parent))
    if _has_reparse_chain(raw_script) or _has_reparse_chain(raw_repo):
        sys.stderr.write("[NK-SOVEREIGN-MCP-INTEGRITY-FAIL] Reparse point vietato su script o repo_root.\n")
        return 1
    script_dir, repo_root = raw_script.resolve().parent, raw_repo.resolve()
    try:
        _verify_self_integrity(repo_root, script_dir)
    except (OSError, ValueError, RuntimeError) as exc:
        sys.stderr.write(f"[NK-SOVEREIGN-MCP-INTEGRITY-FAIL] {exc}\n")
        return 1
    sys.path[:] = [str(script_dir)] + [
        p for p in sys.path
        if p and p != "." and p != str(script_dir) and not _is_staging_path(p) and not _has_reparse_chain(Path(p))
    ]
    sys.meta_path[:] = [_AntiStagingFinder()] + [f for f in sys.meta_path if not isinstance(f, _AntiStagingFinder)]
    from _internal.nk_sovereign_mcp import handlers_core as core, handlers_exec as ex_mod
    _dispatch_rpc_loop(repo_root, core, ex_mod)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
