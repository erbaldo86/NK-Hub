#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Server MCP stdio JSON-RPC 2.0 fail-closed nk-sovereign-mcp (pure stdlib -I -S).
@domain_id: DOM-01
"""

from __future__ import annotations

__nk_domain__: str = "DOM-01"

import argparse, errno, hashlib, hmac, importlib.abc, importlib.machinery, json, os, stat, sys, tempfile, time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

_REQUIRED_LOCK_FILES = (
    "nk_sovereign_mcp.py", "_internal/nk_sovereign_mcp/__init__.py",
    "_internal/nk_sovereign_mcp/handlers_core.py", "_internal/nk_sovereign_mcp/handlers_exec.py",
    "_internal/nk_sovereign_mcp/token_broker.py",
)
_TRANSITIVE_LOCK_FILES = (
    "_internal/__init__.py", "_internal/nk_sovereign_mcp/batch_verify_helper.py", "_internal/nk_sovereign_mcp/broker_proofs.py",
    "_internal/nk_sovereign_mcp/broker_proofs_helpers.py", "_internal/nk_sovereign_mcp/git_push_ops.py", "_internal/nk_sovereign_mcp/handlers_core_helpers.py",
    "_internal/nk_sovereign_mcp/handlers_schema.py", "_internal/nk_sovereign_mcp/rpc_transport.py", "_internal/nk_sovereign_mcp/token_broker_helpers.py",
    "_internal/nk_sovereign_mcp/win32_job.py", "_internal/nk_common/__init__.py", "_internal/nk_common/autonomous_queue.py",
    "_internal/nk_common/command_ledger.py", "_internal/nk_common/commit_train_crypto.py", "_internal/nk_common/commit_train_io.py", "_internal/nk_common/commit_train_store.py",
    "_internal/nk_common/constants.py", "_internal/nk_common/facade_boot.py", "_internal/nk_common/gt14_envelope.py", "_internal/nk_common/io.py",
    "_internal/nk_common/lane_paths.py", "_internal/nk_common/lane_registry.py", "_internal/nk_common/lane_registry_io.py", "_internal/nk_common/nvme_base_cache.py",
    "_internal/nk_common/nvme_mirror_helpers.py", "_internal/nk_common/nvme_storage_guards.py", "_internal/nk_common/oracle_lock.py", "_internal/nk_common/oracle_lock_helpers.py",
    "_internal/nk_common/paths.py", "_internal/nk_common/paths_helpers.py", "_internal/nk_common/report_signing.py", "_internal/nk_common/session_grant_store.py",
    "_internal/nk_common/session_grant_validation.py", "_internal/nk_common/staging_manifest.py", "_internal/nk_common/tas_ssot_io.py", "_internal/nk_common/transcript_guards.py",
    "_internal/nk_common/win32_mutex.py", "_internal/nk_transcript_tools/__init__.py", "_internal/nk_transcript_tools/constants.py", "_internal/nk_transcript_tools/oracle_and_grounding.py",
    "_internal/win32_2pc_engine/__init__.py", "_internal/win32_2pc_engine/canary_preswap.py", "_internal/win32_2pc_engine/constants.py", "_internal/win32_2pc_engine/governance_auth.py",
    "_internal/win32_2pc_engine/guards_ratchet.py", "_internal/win32_2pc_engine/guards_sandbox.py", "_internal/win32_2pc_engine/io_and_paths.py", "_internal/win32_2pc_engine/ipc_fallback.py",
    "_internal/win32_2pc_engine/lock_refreeze.py", "_internal/win32_2pc_engine/lock_refreeze_helpers.py", "_internal/win32_2pc_engine/mutex.py", "_internal/win32_2pc_engine/nonce_store.py",
    "_internal/win32_2pc_engine/rollback_snapshots.py", "_internal/win32_2pc_engine/staging_guards.py", "_internal/win32_2pc_engine/tensor_session_guard.py", "_internal/win32_2pc_engine/tensor_session_helpers.py",
    "_internal/win32_2pc_engine/tier_ast_closure.py", "_internal/win32_2pc_engine/tier_classifier.py",
)
_CONDITIONAL_LOCK_FILES = (
    "quality_baseline_manager.py", "win32_2pc_engine.py", "_internal/quality_baseline_manager/__init__.py", "_internal/quality_baseline_manager/benchmark_helpers.py",
    "_internal/quality_baseline_manager/benchmark_runner.py", "_internal/quality_baseline_manager/cas_guard.py", "_internal/quality_baseline_manager/cli.py", "_internal/quality_baseline_manager/constants.py",
    "_internal/quality_baseline_manager/ratchet_core.py", "_internal/quality_baseline_manager/ratchet_helpers.py", "_internal/quality_baseline_manager/recalibrate_helpers.py",
    "schemas/__init__.py", "schemas/dual_ledgers.py", "schemas/dual_ledgers_models.py", "schemas/handoff_contracts.py",
    "schemas/nk_catalog_contracts.py", "schemas/nk_ipc_contracts.py", "schemas/nk_sovereign_contracts.py", "schemas/test_grid_contracts.py",
)
_HEX_64_CHARS = frozenset("0123456789abcdefABCDEF")
_GOV_LOCK_HMAC_DOMAIN = b"nk-governance-lock-v1:"
_CLOUD_SEGS_LOW = frozenset({"il mio drive", "my drive", "google drive", "googledrive", "onedrive", "dropbox", "icloud", "iclouddrive"})
_LAZY_EXPORT_MAP: Dict[str, str] = {
    "_MAX_RPC_BODY_BYTES": "_internal.nk_sovereign_mcp.rpc_transport", "_MAX_RPC_HDR_BYTES": "_internal.nk_sovereign_mcp.rpc_transport", "_MAX_RPC_HEADERS": "_internal.nk_sovereign_mcp.rpc_transport",
    "_RpcFramingError": "_internal.nk_sovereign_mcp.rpc_transport", "_parse_cl_header_val": "_internal.nk_sovereign_mcp.rpc_transport", "_next_lsp_header_line": "_internal.nk_sovereign_mcp.rpc_transport",
    "_read_lsp_headers": "_internal.nk_sovereign_mcp.rpc_transport", "_read_exact_body": "_internal.nk_sovereign_mcp.rpc_transport", "_read_rpc_message": "_internal.nk_sovereign_mcp.rpc_transport",
    "_write_rpc_message": "_internal.nk_sovereign_mcp.rpc_transport", "_dispatch_rpc_tools_call": "_internal.nk_sovereign_mcp.rpc_transport", "_handle_rpc_request": "_internal.nk_sovereign_mcp.rpc_transport", "_dispatch_rpc_loop": "_internal.nk_sovereign_mcp.rpc_transport",
}

def __getattr__(name: str) -> Any:
    if name in _LAZY_EXPORT_MAP:
        from _internal.nk_sovereign_mcp import rpc_transport
        return getattr(rpc_transport, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))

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

def _is_cloud_mount_stdlib(cand: Path) -> bool:
    parts_low = [p.lower().strip() for p in cand.parts if p]
    low_norm = str(cand).replace("\\", "/").lower()
    return any(s in _CLOUD_SEGS_LOW for s in parts_low) or "google/drivefs" in low_norm or "onedrive -" in low_norm

def _resolve_local_appdata_stdlib() -> Path:
    if sys.platform == "win32":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            if ctypes.WinDLL("shell32", use_last_error=True).SHGetFolderPathW(None, 0x001C, None, 0, buf) == 0 and buf.value.strip():
                cand = Path(buf.value.strip()).resolve()
                if not _is_cloud_mount_stdlib(cand):
                    return cand
        except (OSError, AttributeError, ValueError):
            pass
    if env_la := os.environ.get("LOCALAPPDATA", "").strip():
        cand = Path(env_la).expanduser().resolve()
        if not _is_cloud_mount_stdlib(cand):
            return cand
    return Path(tempfile.gettempdir()).resolve()

def _resolve_gov_hmac_key_stdlib() -> Path:
    env_p = os.environ.get("NK_GOVERNANCE_HMAC_KEY_PATH", "").strip()
    cand = Path(env_p).expanduser() if env_p else (_resolve_local_appdata_stdlib() / "nk_hub" / "governance_hmac.key")
    if _has_reparse_chain(cand):
        raise RuntimeError(f"Reparse point vietato su chiave HMAC governance: {cand}")
    return cand.resolve()

def _check_absent_gov_hmac(data: Dict[str, Any], require_hmac: bool) -> bool:
    if "hmac_sha256" in data:
        return False
    if require_hmac or bool(data.get("hmac_required") or data.get("require_hmac")):
        raise RuntimeError("governance_lock.json hmac_sha256 assente.")
    return True

def _verify_gov_lock_hmac_if_present(data: Dict[str, Any], *, require_hmac: bool = False) -> None:
    if _check_absent_gov_hmac(data, require_hmac):
        return
    sig = data.get("hmac_sha256")
    if not isinstance(sig, str) or len(sig) != 64 or not all(c in _HEX_64_CHARS for c in sig):
        raise RuntimeError("governance_lock.json hmac_sha256 non valido.")
    key_path = _resolve_gov_hmac_key_stdlib()
    if _has_reparse_chain(key_path) or not key_path.is_file():
        raise RuntimeError("Chiave HMAC governance EX-06 assente per verifica governance_lock.json.")
    key_bytes = key_path.read_bytes().strip()
    if not key_bytes:
        raise RuntimeError("Chiave HMAC governance EX-06 vuota.")
    unsigned = {k: v for k, v in data.items() if k != "hmac_sha256"}
    msg = _GOV_LOCK_HMAC_DOMAIN + json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    if not hmac.compare_digest(hmac.new(key_bytes, msg, hashlib.sha256).hexdigest(), sig.lower()):
        raise RuntimeError("governance_lock.json hmac_sha256 mismatch.")

def _is_ct_seqlock_writing_stdlib(repo_root: Path) -> bool:
    try:
        res_root = repo_root.resolve()
        h12 = hashlib.sha256(os.path.realpath(str(res_root)).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:12]
        ct_env = os.environ.get("NK_COMMIT_TRAIN_DIR", "").strip()
        nvme_base = Path(ct_env).expanduser() if ct_env else (_resolve_local_appdata_stdlib() / "nk_hub" / "commit_train")
        for head_p in (nvme_base.resolve() / h12 / "head.json", res_root / "nk_tracking" / "commit_train" / "head.json"):
            if _has_reparse_chain(head_p) or not head_p.is_file():
                continue
            head = json.loads(head_p.read_text(encoding="utf-8-sig"))
            sl_seq = head.get("seqlock_seq")
            if bool(head.get("seqlock_writing")) or (isinstance(sl_seq, int) and not isinstance(sl_seq, bool) and sl_seq % 2 == 1):
                return True
    except (OSError, ValueError, TypeError):
        return False
    return False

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

def _load_gov_lock_files(repo_root: Path, *, require_hmac: bool = False) -> Dict[str, Any]:
    lock_path = repo_root / "nk_tracking" / "governance_lock.json"
    if _has_reparse_chain(lock_path) or not lock_path.is_file():
        raise RuntimeError(f"governance_lock.json assente o non valido: {lock_path}")
    data = json.loads(lock_path.read_text(encoding="utf-8-sig"), object_pairs_hook=_no_dup_hook)
    files_map = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files_map, dict) or not files_map:
        raise RuntimeError("governance_lock.json privo di mappa 'files' valida.")
    _assert_valid_combined_sha(data, files_map)
    _verify_gov_lock_hmac_if_present(data, require_hmac=require_hmac)
    return files_map

def _verify_lock_entry(rel: str, script_dir: Path, resolved_dir: Path, expected_sha: str) -> None:
    raw_cand = script_dir / rel
    if _has_reparse_chain(raw_cand):
        raise RuntimeError(f"Reparse point vietato su: {rel}")
    cand = raw_cand.resolve()
    if resolved_dir not in cand.parents or not _hash_matches_eol(cand, expected_sha):
        raise RuntimeError(f"Integrita SHA-256 fallita per: {rel}")

def _select_lock_targets(require_all: bool) -> tuple[str, ...]:
    if require_all:
        return (*_REQUIRED_LOCK_FILES, *_TRANSITIVE_LOCK_FILES)
    return _REQUIRED_LOCK_FILES

def _collect_cond_rels(files_map: Dict[str, Any], script_dir: Path, require_all: bool) -> Tuple[str, ...]:
    return tuple(r for r in _CONDITIONAL_LOCK_FILES if r in files_map or (require_all and (script_dir / r).is_file()))

def _verify_lock_files_map(files_map: Dict[str, Any], script_dir: Path, resolved_dir: Path, require_all_transitive: bool) -> None:
    cond_rels = _collect_cond_rels(files_map, script_dir, require_all_transitive)
    for req_rel in (*_select_lock_targets(require_all_transitive), *cond_rels):
        if req_rel not in files_map:
            raise RuntimeError(f"File obbligatorio assente da governance_lock.json: {req_rel}")
    for rel in (*_REQUIRED_LOCK_FILES, *(r for r in _TRANSITIVE_LOCK_FILES if r in files_map), *cond_rels):
        _verify_lock_entry(rel, script_dir, resolved_dir, str(files_map[rel]))

def _run_with_seqlock_retry(repo_root: Path, fn: Callable[[], Any]) -> Any:
    for attempt in range(4):
        if attempt < 3 and _is_ct_seqlock_writing_stdlib(repo_root):
            time.sleep(0.05)
            continue
        try:
            return fn()
        except (OSError, ValueError, RuntimeError):
            if attempt < 3 and _is_ct_seqlock_writing_stdlib(repo_root):
                time.sleep(0.05)
                continue
            raise

def _verify_self_integrity(repo_root: Path, script_dir: Path) -> None:
    """Verifica fail-closed governance_lock.json su script MCP e moduli transitivi."""
    if any(_is_staging_path(p) or _has_reparse_chain(p) for p in (script_dir, repo_root)):
        raise RuntimeError("Percorso server o repo_root non sicuro (.staging o reparse).")
    resolved_dir = script_dir.resolve()
    if os.path.normcase(str(resolved_dir)) != os.path.normcase(str((repo_root / "scripts").resolve())):
        raise RuntimeError(f"script_dir non corrisponde a repo_root/scripts: {resolved_dir}")
    require_full = (repo_root / ".agents" / "skills").is_dir() or (repo_root / "nk_genome").is_dir() or (script_dir / "_internal" / "nk_sovereign_mcp").is_dir()
    _run_with_seqlock_retry(repo_root, lambda: _verify_lock_files_map(_load_gov_lock_files(repo_root), script_dir, resolved_dir, require_full))

def _install_antistaging_imports(script_dir: Path) -> None:
    sys.path[:] = [str(script_dir)] + [
        p for p in sys.path if p and p != "." and p != str(script_dir) and not _is_staging_path(p) and not _has_reparse_chain(Path(p))
    ]
    sys.meta_path[:] = [_AntiStagingFinder()] + [f for f in sys.meta_path if not isinstance(f, _AntiStagingFinder)]

def _has_gov_markers(root: Path) -> bool:
    return (root / "nk_tracking" / "governance_lock.json").is_file() or (root / ".agents" / "skills").is_dir()

def _resolve_worker_gov_ctx(repo_root: Path, script_dir: Optional[Path]) -> Optional[Tuple[Path, Optional[Path], bool]]:
    s_parent = script_dir.parent if script_dir is not None else None
    gov_root = s_parent if (s_parent is not None and _has_gov_markers(s_parent)) else repo_root
    if not _has_gov_markers(gov_root):
        return None
    same = script_dir is not None and os.path.normcase(str((gov_root / "scripts").resolve())) == os.path.normcase(str(script_dir.resolve()))
    same_dir = script_dir if same else None
    return gov_root, same_dir, bool(same_dir is not None and (same_dir / "nk_sovereign_mcp.py").is_file())

def _verify_worker_map_entries(gov_root: Path, same_dir: Optional[Path]) -> None:
    files_map = _load_gov_lock_files(gov_root)
    if same_dir is not None:
        res_dir = same_dir.resolve()
        for rel, sha in files_map.items():
            _verify_lock_entry(str(rel), same_dir, res_dir, str(sha))

def _verify_worker_gov_lock_header(repo_root: Path, script_dir: Optional[Path] = None) -> None:
    if (ctx := _resolve_worker_gov_ctx(repo_root, script_dir)) is None:
        return
    gov_root, same_dir, is_self = ctx
    if is_self and same_dir is not None:
        _verify_self_integrity(gov_root, same_dir)
        return
    _run_with_seqlock_retry(gov_root, lambda: _verify_worker_map_entries(gov_root, same_dir))

def _run_broker_worker(repo_root: Path, script_dir: Path) -> int:
    if any(_is_staging_path(p) or _has_reparse_chain(p) for p in (script_dir, repo_root)):
        sys.stdout.write(json.dumps({"status": "ERROR", "exit_code": 1, "reason": "worker_unsafe_path"}) + "\n")
        return 1
    try:
        _verify_worker_gov_lock_header(repo_root, script_dir)
        _install_antistaging_imports(script_dir)
        from _internal.nk_sovereign_mcp.rpc_transport import run_broker_worker_dispatch

        return run_broker_worker_dispatch()
    except Exception as exc:
        sys.stdout.write(json.dumps({"status": "ERROR", "exit_code": 1, "reason": f"broker_worker_error:{exc}"}, ensure_ascii=False) + "\n")
        sys.stdout.flush()
        return 1

def main() -> int:
    parser = argparse.ArgumentParser(description="nk-sovereign-mcp stdio JSON-RPC 2.0 server")
    parser.add_argument("--repo-root", type=str, default=None, help="Root del repository NK_Hub")
    parser.add_argument("--broker-worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    raw_script = Path(__file__)
    raw_repo = Path(args.repo_root or os.environ.get("NK_SOVEREIGN_REPO_ROOT") or str(raw_script.parent.parent))
    if _has_reparse_chain(raw_script) or _has_reparse_chain(raw_repo):
        sys.stderr.write("[NK-SOVEREIGN-MCP-INTEGRITY-FAIL] Reparse point vietato su script o repo_root.\n")
        return 1
    script_dir, repo_root = raw_script.resolve().parent, raw_repo.resolve()
    if args.broker_worker:
        return _run_broker_worker(repo_root, script_dir)
    try:
        _verify_self_integrity(repo_root, script_dir)
    except (OSError, ValueError, RuntimeError) as exc:
        sys.stderr.write(f"[NK-SOVEREIGN-MCP-INTEGRITY-FAIL] {exc}\n")
        return 1
    _install_antistaging_imports(script_dir)
    from _internal.nk_sovereign_mcp import handlers_core as core, handlers_exec as ex_mod, rpc_transport
    rpc_transport._dispatch_rpc_loop(repo_root, core, ex_mod)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
