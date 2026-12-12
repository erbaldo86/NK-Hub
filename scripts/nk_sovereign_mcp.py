#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Server MCP stdio JSON-RPC 2.0 fail-closed nk-sovereign-mcp (pure stdlib -I -S). @domain_id: DOM-01"""

from __future__ import annotations

__nk_domain__: str = "DOM-01"

import argparse, errno, hashlib, hmac, importlib.abc, importlib.machinery, json, os, stat, sys, tempfile, time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

_REQUIRED_LOCK_FILES = ("nk_sovereign_mcp.py", "_internal/nk_sovereign_mcp/__init__.py", "_internal/nk_sovereign_mcp/handlers_core.py", "_internal/nk_sovereign_mcp/handlers_exec.py", "_internal/nk_sovereign_mcp/token_broker.py")
_SCAN_IGNORED_PARTS = frozenset({"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"})
_SCAN_IGNORED_SUFFIXES = frozenset({".zip", ".tmp", ".bak"})
_SCAN_IGNORED_NAMES = frozenset({".bootstrap_fast_cache.json", ".fast_stat_cache.json", ".session_state.json", "session_anchor.jsonl"})
_HEX_64_CHARS = frozenset("0123456789abcdefABCDEF")
_GOV_LOCK_HMAC_DOMAIN = b"nk-governance-lock-v1:"
_CLOUD_SEGS_LOW = frozenset({"il mio drive", "my drive", "google drive", "googledrive", "onedrive", "dropbox", "icloud", "iclouddrive"})
_LAZY_EXPORT_MAP: Dict[str, str] = {"_MAX_RPC_BODY_BYTES": "_internal.nk_sovereign_mcp.rpc_transport", "_MAX_RPC_HDR_BYTES": "_internal.nk_sovereign_mcp.rpc_transport", "_MAX_RPC_HEADERS": "_internal.nk_sovereign_mcp.rpc_transport", "_RpcFramingError": "_internal.nk_sovereign_mcp.rpc_transport", "_parse_cl_header_val": "_internal.nk_sovereign_mcp.rpc_transport", "_next_lsp_header_line": "_internal.nk_sovereign_mcp.rpc_transport", "_read_lsp_headers": "_internal.nk_sovereign_mcp.rpc_transport", "_read_exact_body": "_internal.nk_sovereign_mcp.rpc_transport", "_read_rpc_message": "_internal.nk_sovereign_mcp.rpc_transport", "_write_rpc_message": "_internal.nk_sovereign_mcp.rpc_transport", "_dispatch_rpc_tools_call": "_internal.nk_sovereign_mcp.rpc_transport", "_handle_rpc_request": "_internal.nk_sovereign_mcp.rpc_transport", "_dispatch_rpc_loop": "_internal.nk_sovereign_mcp.rpc_transport"}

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
        if not (parts := path.parts):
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
    low_norm = str(cand).replace("\\", "/").lower()
    return any(p.lower().strip() in _CLOUD_SEGS_LOW for p in cand.parts if p) or "google/drivefs" in low_norm or "onedrive -" in low_norm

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

def _is_stat_reparse(entry: os.DirEntry[str], st: os.stat_result) -> bool:
    """Verifica da stat locale senza seguire link se entry e symlink o reparse point."""
    rep_flag = bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    return any((entry.is_symlink(), stat.S_ISLNK(st.st_mode), rep_flag))

def _is_tracked_tcb_file(name: str, st: os.stat_result) -> bool:
    """Restituisce True per file regolari tracciati da C4 Full-TCB."""
    return stat.S_ISREG(st.st_mode) and name not in _SCAN_IGNORED_NAMES and os.path.splitext(name)[1].lower() not in _SCAN_IGNORED_SUFFIXES

def _hash_file_eol(file_path: Path, expected_hex: str) -> bool:
    """Verifica SHA-256 (LF-first) su file regolare gia validato reparse-free."""
    exp, raw = expected_hex.lower(), file_path.read_bytes()
    lf = raw.replace(b"\r\n", b"\n")
    return any(hmac.compare_digest(hashlib.sha256(buf).hexdigest(), exp) for buf in (lf, raw, lf.replace(b"\n", b"\r\n")))

def _hash_matches_eol(file_path: Path, expected_hex: str) -> bool:
    if not isinstance(expected_hex, str) or len(expected_hex) != 64 or _is_reparse(file_path) or not file_path.is_file():
        return False
    return _hash_file_eol(file_path, expected_hex)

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

def _scan_tcb_dir_entry(entry: os.DirEntry[str], prefix: str, stack: list[tuple[str, str]], disk: set[str]) -> None:
    """Classifica una singola entry os.scandir verificando reparse point e tracciamento TCB."""
    if entry.name in _SCAN_IGNORED_PARTS:
        return
    rel, st = f"{prefix}{entry.name}", entry.stat(follow_symlinks=False)
    if _is_stat_reparse(entry, st):
        raise RuntimeError(f"Reparse point vietato in TCB scan: {rel}")
    if stat.S_ISDIR(st.st_mode):
        stack.append((entry.path, f"{rel}/"))
    elif _is_tracked_tcb_file(entry.name, st):
        disk.add(rel)

def _scan_scripts_disk_set(script_dir: Path) -> set[str]:
    """Scansiona dinamicamente tutta scripts/ via os.scandir per verifica TCB C4 disk_set == lock_set."""
    disk: set[str] = set()
    stack: list[tuple[str, str]] = [(str(script_dir), "")]
    while stack:
        cur_dir, prefix = stack.pop()
        with os.scandir(cur_dir) as it:
            for entry in it:
                _scan_tcb_dir_entry(entry, prefix, stack, disk)
    return disk

def _resolve_full_tcb_targets(files_map: Dict[str, Any], script_dir: Path) -> list[str]:
    disk_set, lock_set = _scan_scripts_disk_set(script_dir), {str(k).replace("\\", "/") for k in files_map}
    if extra := sorted(disk_set - lock_set):
        raise RuntimeError(f"C4_UNTRACKED_TCB_FILE: file su disco assente da governance_lock.json: {extra[:5]}")
    if missing := sorted(lock_set - disk_set):
        raise RuntimeError(f"C4_MISSING_TCB_FILE: file in governance_lock.json assente su disco: {missing[:5]}")
    return sorted(lock_set)

def _select_tcb_targets(files_map: Dict[str, Any], script_dir: Path, require_all_transitive: bool) -> list[str]:
    return _resolve_full_tcb_targets(files_map, script_dir) if require_all_transitive else [*_REQUIRED_LOCK_FILES, *(r for r in sorted(files_map) if r not in _REQUIRED_LOCK_FILES)]

def _verify_lock_entry_scanned(rel: str, script_dir: Path, expected_sha: str) -> None:
    """Verifica SHA-256 per singola entry TCB gia validata da os.scandir."""
    if not _hash_file_eol(script_dir / rel, expected_sha):
        raise RuntimeError(f"Integrita SHA-256 fallita per: {rel}")

def _verify_full_tcb_entries(targets: list[str], files_map: Dict[str, Any], script_dir: Path) -> None:
    """Verifica in parallelo tutti i digest TCB sotto ThreadPoolExecutor stdlib."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor() as ex:
        for _ in ex.map(lambda rel: _verify_lock_entry_scanned(rel, script_dir, str(files_map[rel])), targets):
            pass

def _verify_lock_files_map(files_map: Dict[str, Any], script_dir: Path, resolved_dir: Path, require_all_transitive: bool) -> None:
    for req_rel in _REQUIRED_LOCK_FILES:
        if req_rel not in files_map:
            raise RuntimeError(f"File obbligatorio assente da governance_lock.json: {req_rel}")
    targets = _select_tcb_targets(files_map, script_dir, require_all_transitive)
    if require_all_transitive:
        _verify_full_tcb_entries(targets, files_map, script_dir)
        return
    for rel in targets:
        _verify_lock_entry(rel, script_dir, resolved_dir, str(files_map[rel]))

def _is_full_hub_ctx(repo_root: Path, script_dir: Path) -> bool:
    return (repo_root / ".agents" / "skills").is_dir() or (repo_root / "nk_genome").is_dir() or (script_dir / "_internal" / "nk_sovereign_mcp").is_dir()

def _run_with_seqlock_retry(repo_root: Path, fn: Callable[[], Any]) -> Any:
    for attempt in range(4):
        if attempt < 3 and _is_ct_seqlock_writing_stdlib(repo_root):
            time.sleep(0.05); continue
        try:
            return fn()
        except (OSError, ValueError, RuntimeError):
            if attempt < 3 and _is_ct_seqlock_writing_stdlib(repo_root):
                time.sleep(0.05); continue
            raise

def _verify_self_integrity(repo_root: Path, script_dir: Path) -> None:
    """Verifica fail-closed governance_lock.json su tutto il TCB (disk_set == lock_set + HMAC)."""
    if any(_is_staging_path(p) or _has_reparse_chain(p) for p in (script_dir, repo_root)):
        raise RuntimeError("Percorso server o repo_root non sicuro (.staging o reparse).")
    resolved_dir = script_dir.resolve()
    if os.path.normcase(str(resolved_dir)) != os.path.normcase(str((repo_root / "scripts").resolve())):
        raise RuntimeError(f"script_dir non corrisponde a repo_root/scripts: {resolved_dir}")
    require_full = _is_full_hub_ctx(repo_root, script_dir)
    _run_with_seqlock_retry(repo_root, lambda: _verify_lock_files_map(_load_gov_lock_files(repo_root, require_hmac=require_full), script_dir, resolved_dir, require_full))

def _diagnose_entry_ok(rel: str, script_dir: Path, resolved_dir: Path, expected_sha: str, scanned_ok: bool) -> bool:
    """Valuta integrita singola entry in _diagnose_gov_lock sfruttando lo scan se disponibile."""
    if scanned_ok:
        return _hash_file_eol(script_dir / rel, expected_sha)
    c = (script_dir / rel).resolve()
    return resolved_dir in c.parents and c.is_file() and _hash_matches_eol(c, expected_sha)

def _diagnose_mismatches(
    script_dir: Path, files_map: Dict[str, Any], lock_set: set[str], disk_set: set[str], require_full: bool,
) -> list[str]:
    """Calcola in parallelo le entry TCB corrotte o assenti per _diagnose_gov_lock."""
    from concurrent.futures import ThreadPoolExecutor

    resolved_dir, keys_sorted = script_dir.resolve(), sorted(lock_set)
    with ThreadPoolExecutor() as ex:
        ok_flags = list(ex.map(lambda r: _diagnose_entry_ok(r, script_dir, resolved_dir, str(files_map[r]), require_full and r in disk_set), keys_sorted))
    return [r for r, ok in zip(keys_sorted, ok_flags) if not ok]

def _diagnose_gov_lock(repo_root: Path, script_dir: Path) -> tuple[int, Dict[str, Any]]:
    """Diagnostica sola lettura C4 + EX-06 HMAC (DEGRADED_RECOVERY_MODE) senza scritture o RPC."""
    require_full = _is_full_hub_ctx(repo_root, script_dir)
    report: Dict[str, Any] = {"status": "OK", "require_full": require_full, "hmac_ok": False, "untracked": [], "missing": [], "mismatches": [], "error": ""}
    try:
        if any(_is_staging_path(p) or _has_reparse_chain(p) for p in (script_dir, repo_root)):
            raise RuntimeError("Percorso server o repo_root non sicuro (.staging o reparse).")
        files_map = _load_gov_lock_files(repo_root, require_hmac=require_full)
        report["hmac_ok"] = True
        lock_set = {str(k).replace("\\", "/") for k in files_map}
        disk_set: set[str] = _scan_scripts_disk_set(script_dir) if require_full else set()
        if require_full:
            report["untracked"], report["missing"] = sorted(disk_set - lock_set), sorted(lock_set - disk_set)
        report["mismatches"] = _diagnose_mismatches(script_dir, files_map, lock_set, disk_set, require_full)
    except (OSError, ValueError, RuntimeError) as exc:
        report["status"], report["error"] = "DEGRADED_RECOVERY_MODE", str(exc)
        return 1, report
    if report["untracked"] or report["missing"] or report["mismatches"]:
        report["status"] = "DEGRADED_RECOVERY_MODE"
        return 1, report
    return 0, report

def _install_antistaging_imports(script_dir: Path) -> None:
    sys.path[:] = [str(script_dir)] + [p for p in sys.path if p and p != "." and p != str(script_dir) and not _is_staging_path(p) and not _has_reparse_chain(Path(p))]
    sys.meta_path[:] = [_AntiStagingFinder()] + [f for f in sys.meta_path if not isinstance(f, _AntiStagingFinder)]

def _has_gov_markers(root: Path) -> bool:
    return (root / "nk_tracking" / "governance_lock.json").is_file() or (root / ".agents" / "skills").is_dir()

def _resolve_worker_gov_ctx(repo_root: Path, script_dir: Optional[Path]) -> Optional[tuple[Path, Optional[Path], bool]]:
    s_parent = script_dir.parent if script_dir is not None else None
    gov_root = s_parent if (s_parent is not None and _has_gov_markers(s_parent)) else repo_root
    if not _has_gov_markers(gov_root):
        return None
    same = script_dir is not None and os.path.normcase(str((gov_root / "scripts").resolve())) == os.path.normcase(str(script_dir.resolve()))
    same_dir = script_dir if same else None
    return gov_root, same_dir, bool(same_dir is not None and (same_dir / "nk_sovereign_mcp.py").is_file())

def _verify_worker_map_entries(gov_root: Path, same_dir: Optional[Path]) -> None:
    req_hmac = _is_full_hub_ctx(gov_root, same_dir or (gov_root / "scripts"))
    files_map = _load_gov_lock_files(gov_root, require_hmac=req_hmac)
    if same_dir is not None:
        res_dir = same_dir.resolve()
        for rel, sha in files_map.items():
            _verify_lock_entry(str(rel), same_dir, res_dir, str(sha))

def _verify_worker_gov_lock_header(repo_root: Path, script_dir: Optional[Path] = None) -> None:
    if (ctx := _resolve_worker_gov_ctx(repo_root, script_dir)) is None:
        return
    gov_root, same_dir, is_self = ctx
    if is_self and same_dir is not None:
        _verify_self_integrity(gov_root, same_dir); return
    _run_with_seqlock_retry(gov_root, lambda: _verify_worker_map_entries(gov_root, same_dir))

def _run_broker_worker(repo_root: Path, script_dir: Path) -> int:
    if any(_is_staging_path(p) or _has_reparse_chain(p) for p in (script_dir, repo_root)):
        sys.stdout.write(json.dumps({"status": "ERROR", "exit_code": 1, "reason": "worker_unsafe_path"}) + "\n")
        return 1
    try:
        _verify_worker_gov_lock_header(repo_root, script_dir)
        _install_antistaging_imports(script_dir)
        from _internal.nk_sovereign_mcp.rpc_transport import run_broker_worker_dispatch; return run_broker_worker_dispatch()
    except Exception as exc:
        sys.stdout.write(json.dumps({"status": "ERROR", "exit_code": 1, "reason": f"broker_worker_error:{exc}"}, ensure_ascii=False) + "\n")
        sys.stdout.flush(); return 1

def main() -> int:
    parser = argparse.ArgumentParser(description="nk-sovereign-mcp stdio JSON-RPC 2.0 server")
    parser.add_argument("--repo-root", type=str, default=None, help="Root del repository NK_Hub")
    parser.add_argument("--diagnose-lock", action="store_true", help="Diagnostica RO di governance_lock.json C4 + HMAC")
    parser.add_argument("--broker-worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    raw_script = Path(__file__)
    raw_repo = Path(args.repo_root or os.environ.get("NK_SOVEREIGN_REPO_ROOT") or str(raw_script.parent.parent))
    if _has_reparse_chain(raw_script) or _has_reparse_chain(raw_repo):
        sys.stderr.write("[NK-SOVEREIGN-MCP-INTEGRITY-FAIL] Reparse point vietato su script o repo_root.\n"); return 1
    script_dir, repo_root = raw_script.resolve().parent, raw_repo.resolve()
    if args.diagnose_lock:
        rc, diag = _diagnose_gov_lock(repo_root, script_dir)
        sys.stdout.write(json.dumps(diag, ensure_ascii=False) + "\n"); sys.stdout.flush(); return rc
    if args.broker_worker:
        return _run_broker_worker(repo_root, script_dir)
    try:
        _verify_self_integrity(repo_root, script_dir)
    except (OSError, ValueError, RuntimeError) as exc:
        sys.stderr.write(f"[NK-SOVEREIGN-MCP-INTEGRITY-FAIL] {exc}\n"); return 1
    _install_antistaging_imports(script_dir)
    from _internal.nk_sovereign_mcp import handlers_core as core, handlers_exec as ex_mod, rpc_transport
    rpc_transport._dispatch_rpc_loop(repo_root, core, ex_mod)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
