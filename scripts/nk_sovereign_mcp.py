#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Server MCP stdio JSON-RPC 2.0 fail-closed nk-sovereign-mcp (pure stdlib -I -S). @domain_id: DOM-01"""

from __future__ import annotations
__nk_domain__: str = "DOM-01"
import argparse, errno, hashlib, hmac, importlib.abc, importlib.machinery, json, os, stat, sys, tempfile, time
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional, Sequence

sys.dont_write_bytecode, sys.pycache_prefix = True, str(Path(tempfile.gettempdir()) / f"nk_nopyc_{os.urandom(8).hex()}")

_REQUIRED_LOCK_FILES = ("nk_sovereign_mcp.py", "_internal/nk_sovereign_mcp/__init__.py", "_internal/nk_sovereign_mcp/handlers_core.py", "_internal/nk_sovereign_mcp/handlers_exec.py", "_internal/nk_sovereign_mcp/token_broker.py")
_EXTRA_TCB_REPO_FILES = ("../.agents/AGENTS.md", "../.agents/plugins.json", "../.agents/skills.json", "../.agents/plugins/nk-gate/hooks.json", "../.agents/plugins/nk-gate/mcp_config.json", "../.agents/plugins/nk-gate/plugin.json", "../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md", "../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md", "../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md", "../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md", "../.agents/rules/rsi_and_sovereign_cli.md", "../.agents/rules/win32_io_and_testing.md", "../.agents/workflows/autopilot_runner.py", "../.agents/workflows/nk_wave_dispatch.py", "../.github/workflows/ci.yml", "../nk_genome/configs/tensor_rsi/test_grid_manifest.json", "../nk_genome/configs/vibe_intake_catalog.json", "../pytest.ini")
_FORBIDDEN_INLINE_HMAC = frozenset({"hmac_sha256", "hmac_required", "require_hmac"})
_SCAN_IGNORED_PARTS = frozenset({"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"})
_SCAN_IGNORED_SUFFIXES = frozenset({".zip", ".tmp", ".bak"})
_SCAN_IGNORED_NAMES = frozenset({".bootstrap_fast_cache.json", ".fast_stat_cache.json", ".session_state.json", "session_anchor.jsonl"})
_HEX_64_CHARS = frozenset("0123456789abcdefABCDEF")
_GOV_SEAL_HMAC_DOMAIN = b"nk-governance-seal-v1:"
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
        st = os.lstat(path)
        return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except FileNotFoundError:
        return False
    except OSError as exc:
        return getattr(exc, "errno", None) != errno.ENOENT

def _is_parent_verified(path_obj: Path, parts: tuple[str, ...], verified_dirs: Optional[frozenset[str]]) -> bool:
    return bool(verified_dirs and ".." not in parts and path_obj != path_obj.parent and os.path.normcase(str(path_obj.parent)) in verified_dirs)

def _walk_reparse_parts(cur: Path, parts: tuple[str, ...], verified_dirs: Optional[frozenset[str]]) -> bool:
    for part in parts:
        if part in ("", "."):
            continue
        cur = cur.parent if part == ".." else (cur / part)
        if verified_dirs and os.path.normcase(str(cur)) in verified_dirs:
            continue
        if _is_reparse(cur):
            return True
    return False

def _has_reparse_chain(path: Path, verified_dirs: Optional[frozenset[str]] = None) -> bool:
    """Verifica reparse/symlink su path e tutti i genitori prima di .resolve()."""
    try:
        raw_ps = getattr(path, "_raw_paths", None)
        if not str(path) or (isinstance(raw_ps, list) and all(not s for s in raw_ps)):
            return True
        path_obj = path if isinstance(path, Path) else Path(path)
        parts, is_abs = path_obj.parts, path_obj.is_absolute()
        if is_abs and not parts:
            return True
        if _is_parent_verified(path_obj, parts, verified_dirs):
            return _is_reparse(path_obj)
        cur = Path(parts[0]) if is_abs else Path.cwd()
        if _is_reparse(cur) or any(_is_reparse(anc) for anc in cur.parents):
            return True
        return _walk_reparse_parts(cur, parts[1 if is_abs else 0 :], verified_dirs)
    except OSError:
        return True

def _has_staging_part(p_val: Optional[Path]) -> bool:
    return p_val is not None and any(part.lower() == ".staging" for part in p_val.parts)

def _real_path_safe(raw_str: str) -> Optional[Path]:
    try:
        return Path(os.path.realpath(raw_str))
    except (OSError, ValueError):
        return None

def _is_staging_path(raw: Any) -> bool:
    return bool(raw) and (_has_staging_part(Path(str(raw))) or _has_staging_part(_real_path_safe(str(raw))))

def _is_bytecode_loc(loc: Any) -> bool:
    if not loc:
        return False
    low = str(loc).replace("\\", "/").lower()
    return low.endswith((".pyc", ".pyo")) or "/__pycache__/" in low or low.endswith("/__pycache__")

def _is_blocked_spec_loc(loc: Any) -> bool:
    if not loc or str(loc) in ("namespace", "frozen", "built-in"):
        return False
    return _is_bytecode_loc(loc) or _is_staging_path(loc) or _has_reparse_chain(Path(str(loc)))

def _spec_hits_blocked_or_dir(spec: Any, blocked_dir: Optional[Path] = None) -> bool:
    locs = ([spec.origin] if getattr(spec, "origin", None) else []) + list(getattr(spec, "submodule_search_locations", None) or ())
    if any(_is_blocked_spec_loc(loc) for loc in locs):
        return True
    if blocked_dir is None:
        return False
    res_dir = blocked_dir.resolve()
    for loc in locs:
        if not loc or str(loc) in ("namespace", "frozen", "built-in"):
            continue
        if (rp := _real_path_safe(str(loc))) is not None and (rp == res_dir or res_dir in rp.parents):
            return True
    return False

class _VerifiedSourceLoader(importlib.machinery.SourceFileLoader):
    """Compila ed esegue in RAM i soli byte gia verificati SHA-256 (anti-TOCTOU, zero .pyc, zero lettura disco)."""
    def __init__(self, fullname: str, origin: str, source_bytes: bytes) -> None:
        super().__init__(fullname, origin)
        self._source_bytes = source_bytes
    def path_stats(self, path: str) -> Dict[str, Any]:
        raise OSError("Bytecode cache disabilitata su loader TCB verificato")
    def get_data(self, path: str) -> bytes:
        if _is_bytecode_loc(path):
            raise OSError(f"Bytecode vietato su loader TCB verificato: {path}")
        if os.path.normcase(str(path)) != os.path.normcase(str(self.path)):
            raise OSError(f"Lettura non autorizzata fuori origin verificato: {path}")
        return self._source_bytes

class _VerifiedSourceFinder(importlib.abc.MetaPathFinder):
    """Risolve esclusivamente moduli TCB verificati in RAM e blocca moduli TCB non sigillati o .pyc."""
    def __init__(self, script_dir: Path, verified_bytes: Dict[str, bytes]) -> None:
        self._script_dir, self._verified_bytes = script_dir.resolve(), verified_bytes
    def _make_spec(self, fullname: str, rel: str, *, is_pkg: bool) -> Any:
        orig_p = str(self._script_dir / rel)
        spec = importlib.machinery.ModuleSpec(fullname, _VerifiedSourceLoader(fullname, orig_p, self._verified_bytes[rel]), origin=orig_p, is_package=is_pkg)
        spec.has_location = True
        if is_pkg:
            spec.submodule_search_locations = [str((self._script_dir / rel).parent)]
        return spec
    def _lookup_verified_rel(self, fullname: str) -> Optional[tuple[str, bool]]:
        if fullname == "scripts" and "__init__.py" in self._verified_bytes:
            return ("__init__.py", True)
        mod_path = (fullname[8:] if fullname.startswith("scripts.") else fullname).replace(".", "/")
        return next(((r, p) for r, p in ((f"{mod_path}/__init__.py", True), (f"{mod_path}.py", False)) if r in self._verified_bytes), None)
    def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> Any:
        if hit := self._lookup_verified_rel(fullname):
            return self._make_spec(fullname, hit[0], is_pkg=hit[1])
        probe = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if probe is not None and _spec_hits_blocked_or_dir(probe, self._script_dir):
            raise ImportError(f"Modulo TCB non verificato o bytecode/staging vietato: {fullname}")
        return None

class _AntiStagingFinder(importlib.abc.MetaPathFinder):
    """Impedisce qualsiasi caricamento moduli da .staging/, reparse o __pycache__/.pyc."""
    def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> Any:
        if any(_is_blocked_spec_loc(p) for p in (path or ())):
            raise ImportError(f"Import da .staging, reparse o bytecode vietato: {fullname}")
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if spec is not None and _spec_hits_blocked_or_dir(spec):
            raise ImportError(f"Origin da .staging, reparse o bytecode vietato: {fullname}")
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

def _is_strict_tempdir_stdlib(path: Path) -> bool:
    try:
        if _has_reparse_chain(path):
            return False
        cand = path.resolve()
        if sys.platform == "win32":
            roots = [(_resolve_local_appdata_stdlib() / "Temp").resolve()]
        else:
            roots = [Path(p).resolve() for p in ("/tmp", "/var/tmp", "/private/tmp", "/private/var/folders") if Path(p).exists()]
        return any(cand != r and r in cand.parents for r in roots)
    except OSError:
        return False

def _resolve_posix_ex06_base_stdlib() -> Path:
    raw_xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    cand = Path(raw_xdg).expanduser() if raw_xdg else (Path.home() / ".local" / "share")
    if _has_reparse_chain(cand):
        raise RuntimeError(f"Reparse point vietato su base POSIX EX-06: {cand}")
    res = cand.resolve()
    if _is_cloud_mount_stdlib(res):
        raise RuntimeError(f"Base POSIX EX-06 su cloud-mount vietata: {res}")
    for tr in (Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve(), Path("/var/tmp").resolve()):
        if res == tr or tr in res.parents:
            raise RuntimeError(f"Base POSIX EX-06 in /tmp vietata: {res}")
    return res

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
    return _resolve_posix_ex06_base_stdlib()

def _resolve_ex06_root_stdlib(repo_root: Path) -> Path:
    if env_test := os.environ.get("NK_TEST_EX06_ROOT", "").strip():
        cand = Path(env_test).expanduser()
        if not _is_strict_tempdir_stdlib(cand):
            raise RuntimeError(f"NK_TEST_EX06_ROOT fuori tempdir o reparse vietato: {cand}")
        if _is_strict_tempdir_stdlib(repo_root):
            return cand.resolve()
    hub = _resolve_local_appdata_stdlib() / "nk_hub"
    if _has_reparse_chain(hub):
        raise RuntimeError(f"Reparse point vietato su EX-06 nk_hub: {hub}")
    return hub.resolve()

def _repo_h12_stdlib(repo_root: Path) -> str:
    canon = os.path.realpath(str(repo_root.resolve())).lower().replace("/", "\\").rstrip("\\")
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:12]

def _verify_gov_lock_seal_stdlib(repo_root: Path, raw_manifest_bytes: bytes, data: Dict[str, Any], *, require_hmac: bool = True) -> None:
    if any(k in data for k in _FORBIDDEN_INLINE_HMAC):
        raise RuntimeError("forbidden_inline_hmac_in_manifest")
    if not require_hmac:
        return
    ex06 = _resolve_ex06_root_stdlib(repo_root)
    h12 = _repo_h12_stdlib(repo_root)
    seal_p, key_p = ex06 / "seals" / f"governance_lock_{h12}.hmac.json", ex06 / "governance_hmac.key"
    if _has_reparse_chain(seal_p) or not seal_p.is_file():
        raise RuntimeError("Sigillo off-repo EX-06 assente per governance_lock.json (esegui install o oracle-lock seal-local).")
    seal = json.loads(seal_p.read_text(encoding="utf-8-sig"), object_pairs_hook=_no_dup_hook)
    man_sha = hashlib.sha256(raw_manifest_bytes.replace(b"\r\n", b"\n")).hexdigest()
    if not isinstance(seal, dict) or seal.get("schema_version") != "gov-seal-v1" or seal.get("repo_hash12") != h12:
        raise RuntimeError("Sigillo governance EX-06 schema o repo_hash12 non valido.")
    if str(seal.get("combined_sha256") or "").lower() != str(data.get("combined_sha256") or "").lower() or str(seal.get("manifest_sha256") or "").lower() != man_sha:
        raise RuntimeError("Sigillo governance EX-06 mismatch rispetto a governance_lock.json.")
    sig = seal.get("hmac_sha256")
    if not isinstance(sig, str) or len(sig) != 64 or not all(c in _HEX_64_CHARS for c in sig):
        raise RuntimeError("Sigillo governance EX-06 hmac_sha256 non valido.")
    if _has_reparse_chain(key_p) or not key_p.is_file():
        raise RuntimeError("Chiave HMAC governance EX-06 assente per verifica sigillo.")
    if not (key_bytes := key_p.read_bytes().strip()):
        raise RuntimeError("Chiave HMAC governance EX-06 vuota.")
    unsigned = {k: v for k, v in seal.items() if k != "hmac_sha256"}
    msg = _GOV_SEAL_HMAC_DOMAIN + json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    if not hmac.compare_digest(hmac.new(key_bytes, msg, hashlib.sha256).hexdigest(), sig.lower()):
        raise RuntimeError("Sigillo governance EX-06 hmac_sha256 mismatch.")

def _is_ct_seqlock_writing_stdlib(repo_root: Path) -> bool:
    try:
        res_root, h12 = repo_root.resolve(), _repo_h12_stdlib(repo_root)
        ct_env = os.environ.get("NK_COMMIT_TRAIN_DIR", "").strip()
        if ct_env:
            ct_cand = Path(ct_env).expanduser()
            if not _is_strict_tempdir_stdlib(ct_cand):
                raise RuntimeError(f"NK_COMMIT_TRAIN_DIR fuori tempdir o reparse vietato: {ct_cand}")
            nvme_base = ct_cand if _is_strict_tempdir_stdlib(res_root) else (_resolve_local_appdata_stdlib() / "nk_hub" / "commit_train")
        else:
            nvme_base = _resolve_local_appdata_stdlib() / "nk_hub" / "commit_train"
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

def _match_sha_with_cr(raw: bytes, exp: str) -> bool:
    lf = raw.replace(b"\r\n", b"\n")
    if hmac.compare_digest(hashlib.sha256(lf).hexdigest(), exp):
        return True
    if lf != raw and hmac.compare_digest(hashlib.sha256(raw).hexdigest(), exp):
        return True
    crlf = lf.replace(b"\n", b"\r\n")
    return crlf != raw and hmac.compare_digest(hashlib.sha256(crlf).hexdigest(), exp)

def _match_sha_no_cr(raw: bytes, exp: str) -> bool:
    return hmac.compare_digest(hashlib.sha256(raw).hexdigest(), exp) or (
        b"\n" in raw and hmac.compare_digest(hashlib.sha256(raw.replace(b"\n", b"\r\n")).hexdigest(), exp)
    )

def _bytes_match_sha_eol(raw: bytes, expected_hex: str) -> bool:
    if not isinstance(expected_hex, str) or len(expected_hex) != 64:
        return False
    return _match_sha_no_cr(raw, expected_hex.lower()) if b"\r" not in raw else _match_sha_with_cr(raw, expected_hex.lower())

def _assert_valid_combined_sha(data: Dict[str, Any], files_map: Dict[str, Any]) -> None:
    comb = data.get("combined_sha256")
    if not isinstance(comb, str) or len(comb) != 64 or not all(c in _HEX_64_CHARS for c in comb):
        raise RuntimeError("governance_lock.json combined_sha256 assente o non valido.")
    exp_comb = hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()
    if not hmac.compare_digest(comb.lower(), exp_comb):
        raise RuntimeError("governance_lock.json combined_sha256 mismatch.")

def _load_gov_lock_files(repo_root: Path, *, require_hmac: bool = True) -> Dict[str, Any]:
    lock_path = repo_root / "nk_tracking" / "governance_lock.json"
    if _has_reparse_chain(lock_path) or not lock_path.is_file():
        raise RuntimeError(f"governance_lock.json assente o non valido: {lock_path}")
    raw_bytes = lock_path.read_bytes()
    data = json.loads(raw_bytes.decode("utf-8-sig"), object_pairs_hook=_no_dup_hook)
    files_map = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files_map, dict) or not files_map:
        raise RuntimeError("governance_lock.json privo di mappa 'files' valida.")
    _assert_valid_combined_sha(data, files_map)
    _verify_gov_lock_seal_stdlib(repo_root, raw_bytes, data, require_hmac=require_hmac)
    return files_map

def _collect_verified_dirs(targets: Sequence[str], script_dir: Path, resolved_dir: Path, resolved_repo: Path, *, fail_on_reparse: bool = True) -> frozenset[str]:
    candidates: set[Path] = {script_dir, resolved_dir, resolved_repo}
    for rel in targets:
        parent = (script_dir / rel).parent
        if ".." not in parent.parts:
            candidates.add(parent)
    verified: set[str] = set()
    for cand in sorted(candidates, key=lambda d: len(d.parts)):
        cur_cache = frozenset(verified) if verified else None
        if _has_reparse_chain(cand, cur_cache):
            if fail_on_reparse:
                raise RuntimeError(f"Reparse point vietato su directory TCB: {cand}")
            continue
        verified.add(os.path.normcase(str(cand)))
    return frozenset(verified)

def _resolve_tcb_cand(
    rel: str, raw_cand: Path, resolved_dir: Path, verified_dirs: Optional[frozenset[str]], is_extra: bool,
) -> Path:
    """Risolve il path TCB evitando .resolve() quando la directory padre e pre-verificata."""
    if not is_extra and _is_parent_verified(raw_cand, raw_cand.parts, verified_dirs) and ":" not in rel and not Path(rel).is_absolute():
        return resolved_dir / rel
    return raw_cand.resolve()

def _resolve_tcb_entry_path(rel: str, script_dir: Path, resolved_dir: Path, resolved_repo: Path, verified_dirs: Optional[frozenset[str]] = None) -> Path:
    raw_cand = script_dir / rel
    if _has_reparse_chain(raw_cand, verified_dirs):
        raise RuntimeError(f"Reparse point vietato su: {rel}")
    is_extra = rel in _EXTRA_TCB_REPO_FILES
    cand = _resolve_tcb_cand(rel, raw_cand, resolved_dir, verified_dirs, is_extra)
    bound = resolved_repo if is_extra else resolved_dir
    if bound not in cand.parents:
        raise RuntimeError(f"Integrita SHA-256 fallita per: {rel}")
    return cand

def _verify_lock_entry(rel: str, script_dir: Path, resolved_dir: Path, expected_sha: str, resolved_repo: Optional[Path] = None, verified_dirs: Optional[frozenset[str]] = None) -> bytes:
    eff_repo = resolved_repo if resolved_repo is not None else script_dir.parent.resolve()
    cand = _resolve_tcb_entry_path(rel, script_dir, resolved_dir, eff_repo, verified_dirs)
    if _is_reparse(cand) or not cand.is_file():
        raise RuntimeError(f"Integrita SHA-256 fallita per: {rel}")
    raw = cand.read_bytes()
    if not _bytes_match_sha_eol(raw, expected_sha):
        raise RuntimeError(f"Integrita SHA-256 fallita per: {rel}")
    return raw


_ORIG_VERIFY_LOCK_ENTRY = _verify_lock_entry
def _call_verify_lock_entry(rel: str, sdir: Path, rdir: Path, sha: str, repo: Optional[Path], vdirs: Optional[frozenset[str]]) -> bytes:
    return _verify_lock_entry(rel, sdir, rdir, sha, repo, vdirs) if _verify_lock_entry is _ORIG_VERIFY_LOCK_ENTRY else _verify_lock_entry(rel, sdir, rdir, sha)

def _scan_tcb_dir_entry(entry: os.DirEntry[str], prefix: str, stack: list[tuple[str, str]], disk: set[str]) -> None:
    rel, st = f"{prefix}{entry.name}", entry.stat(follow_symlinks=False)
    if _is_stat_reparse(entry, st):
        raise RuntimeError(f"Reparse point vietato in TCB scan: {rel}")
    if entry.name in _SCAN_IGNORED_PARTS:
        return
    if stat.S_ISDIR(st.st_mode):
        stack.append((entry.path, f"{rel}/"))
    elif _is_tracked_tcb_file(entry.name, st):
        disk.add(rel)

def _scan_scripts_disk_set(script_dir: Path, repo_root: Optional[Path] = None) -> set[str]:
    """Scansiona scripts/ + sibling TCB allowlist (hooks.json) via os.scandir."""
    disk: set[str] = set()
    stack: list[tuple[str, str]] = [(str(script_dir), "")]
    while stack:
        cur_dir, prefix = stack.pop()
        with os.scandir(cur_dir) as it:
            for entry in it:
                _scan_tcb_dir_entry(entry, prefix, stack, disk)
    res_repo = (repo_root or script_dir.parent).resolve()
    for extra_rel in _EXTRA_TCB_REPO_FILES:
        cand = script_dir / extra_rel
        if _has_reparse_chain(cand):
            raise RuntimeError(f"Reparse point vietato in TCB sibling scan: {extra_rel}")
        if cand.is_file() and cand.resolve().is_relative_to(res_repo):
            disk.add(extra_rel)
    return disk

def _resolve_full_tcb_targets(files_map: Dict[str, Any], script_dir: Path, repo_root: Path) -> list[str]:
    disk_set, lock_set = _scan_scripts_disk_set(script_dir, repo_root), {str(k).replace("\\", "/") for k in files_map}
    if extra := sorted(disk_set - lock_set):
        raise RuntimeError(f"C4_UNTRACKED_TCB_FILE: file su disco assente da governance_lock.json: {extra[:5]}")
    if missing := sorted(lock_set - disk_set):
        raise RuntimeError(f"C4_MISSING_TCB_FILE: file in governance_lock.json assente su disco: {missing[:5]}")
    return sorted(lock_set)

def _verify_lock_entry_scanned(rel: str, script_dir: Path, resolved_dir: Path, resolved_repo: Path, expected_sha: str, verified_dirs: Optional[frozenset[str]] = None) -> tuple[str, bytes]:
    cand = _resolve_tcb_entry_path(rel, script_dir, resolved_dir, resolved_repo, verified_dirs)
    raw = cand.read_bytes()
    if not _bytes_match_sha_eol(raw, expected_sha):
        raise RuntimeError(f"Integrita SHA-256 fallita per: {rel}")
    return rel, raw

def _verify_lock_files_map(files_map: Dict[str, Any], script_dir: Path, resolved_dir: Path, require_all_transitive: bool, resolved_repo: Optional[Path] = None) -> Dict[str, bytes]:
    eff_repo = resolved_repo if resolved_repo is not None else script_dir.parent.resolve()
    for req_rel in _REQUIRED_LOCK_FILES:
        if req_rel not in files_map:
            raise RuntimeError(f"File obbligatorio assente da governance_lock.json: {req_rel}")
    verified_bytes: Dict[str, bytes] = {}
    if require_all_transitive:
        from concurrent.futures import ThreadPoolExecutor

        targets = _resolve_full_tcb_targets(files_map, script_dir, eff_repo)
        verified_dirs = _collect_verified_dirs(targets, script_dir, resolved_dir, eff_repo, fail_on_reparse=True)
        with ThreadPoolExecutor() as ex:
            for rel, raw in ex.map(lambda r: _verify_lock_entry_scanned(r, script_dir, resolved_dir, eff_repo, str(files_map[r]), verified_dirs), targets):
                if rel.endswith(".py"):
                    verified_bytes[rel] = raw
        return verified_bytes
    ordered = (*_REQUIRED_LOCK_FILES, *(r for r in sorted(files_map) if r not in _REQUIRED_LOCK_FILES))
    verified_dirs = _collect_verified_dirs(ordered, script_dir, resolved_dir, eff_repo, fail_on_reparse=True)
    for rel in ordered:
        raw = _call_verify_lock_entry(rel, script_dir, resolved_dir, str(files_map[rel]), eff_repo, verified_dirs)
        if rel.endswith(".py"):
            verified_bytes[rel] = raw
    return verified_bytes

def _is_full_hub_ctx(repo_root: Path, script_dir: Path) -> bool:
    return (repo_root / ".agents" / "skills").is_dir() or (repo_root / "nk_genome").is_dir() or (script_dir / "_internal" / "nk_sovereign_mcp").is_dir()

def _run_with_seqlock_retry(repo_root: Path, fn: Callable[[], Any]) -> Any:
    for attempt in range(4):
        if attempt < 3 and _is_ct_seqlock_writing_stdlib(repo_root):
            time.sleep(0.05)
            continue
        try:
            return fn()
        except (OSError, ValueError, RuntimeError):
            if attempt >= 3 or not _is_ct_seqlock_writing_stdlib(repo_root):
                raise
            time.sleep(0.05)

def _validate_gov_diag_paths(script_dir: Path, repo_root: Path) -> tuple[Path, Path]:
    if any(_is_staging_path(p) or _has_reparse_chain(p) for p in (script_dir, repo_root)):
        raise RuntimeError("Percorso server o repo_root non sicuro (.staging o reparse).")
    resolved_dir, resolved_repo = script_dir.resolve(), repo_root.resolve()
    if os.path.normcase(str(resolved_dir)) != os.path.normcase(str((resolved_repo / "scripts").resolve())):
        raise RuntimeError(f"script_dir non corrisponde a repo_root/scripts: {resolved_dir}")
    return resolved_dir, resolved_repo

def _verify_self_integrity(repo_root: Path, script_dir: Path) -> Dict[str, bytes]:
    """Verifica fail-closed governance_lock.json + sigillo EX-06 e restituisce bytes .py verificati (anti-TOCTOU)."""
    resolved_dir, resolved_repo = _validate_gov_diag_paths(script_dir, repo_root)
    require_full = _is_full_hub_ctx(repo_root, script_dir)
    return _run_with_seqlock_retry(repo_root, lambda: _verify_lock_files_map(_load_gov_lock_files(repo_root, require_hmac=True), script_dir, resolved_dir, require_full, resolved_repo))

def _diagnose_entry_ok(rel: str, script_dir: Path, resolved_dir: Path, resolved_repo: Path, expected_sha: str, scanned_ok: bool, verified_dirs: Optional[frozenset[str]] = None) -> bool:
    try:
        cand = _resolve_tcb_entry_path(rel, script_dir, resolved_dir, resolved_repo, verified_dirs) if not scanned_ok else (script_dir / rel)
        return cand.is_file() and _bytes_match_sha_eol(cand.read_bytes(), expected_sha)
    except (OSError, RuntimeError):
        return False

def _diagnose_mismatches(script_dir: Path, repo_root: Path, files_map: Dict[str, Any], lock_set: set[str], disk_set: set[str], require_full: bool) -> list[str]:
    from concurrent.futures import ThreadPoolExecutor

    resolved_dir, resolved_repo, keys_sorted = script_dir.resolve(), repo_root.resolve(), sorted(lock_set)
    verified_dirs = _collect_verified_dirs(keys_sorted, script_dir, resolved_dir, resolved_repo, fail_on_reparse=False)
    with ThreadPoolExecutor() as ex:
        ok_flags = list(ex.map(lambda r: _diagnose_entry_ok(r, script_dir, resolved_dir, resolved_repo, str(files_map[r]), require_full and r in disk_set, verified_dirs), keys_sorted))
    return [r for r, ok in zip(keys_sorted, ok_flags) if not ok]

def _diagnose_gov_lock(repo_root: Path, script_dir: Path) -> tuple[int, Dict[str, Any]]:
    """Diagnostica sola lettura C4 + EX-06 gov-seal-v1 (DEGRADED_RECOVERY_MODE) senza scritture o RPC."""
    require_full = _is_full_hub_ctx(repo_root, script_dir)
    report: Dict[str, Any] = {"status": "OK", "require_full": require_full, "hmac_ok": False, "untracked": [], "missing": [], "mismatches": [], "error": ""}
    try:
        _validate_gov_diag_paths(script_dir, repo_root)
        files_map = _load_gov_lock_files(repo_root, require_hmac=True)
        report["hmac_ok"] = True
        lock_set = {str(k).replace("\\", "/") for k in files_map}
        disk_set: set[str] = _scan_scripts_disk_set(script_dir, repo_root) if require_full else set()
        if require_full:
            report["untracked"], report["missing"] = sorted(disk_set - lock_set), sorted(lock_set - disk_set)
        report["mismatches"] = _diagnose_mismatches(script_dir, repo_root, files_map, lock_set, disk_set, require_full)
    except (OSError, ValueError, RuntimeError) as exc:
        report["status"], report["error"] = "DEGRADED_RECOVERY_MODE", str(exc)
        return 1, report
    if report["untracked"] or report["missing"] or report["mismatches"]:
        report["status"] = "DEGRADED_RECOVERY_MODE"
        return 1, report
    return 0, report

def _install_antistaging_imports(script_dir: Path, verified_bytes: Optional[Dict[str, bytes]] = None) -> None:
    sys.dont_write_bytecode, sys.pycache_prefix = True, str(Path(tempfile.gettempdir()) / f"nk_nopyc_{os.urandom(8).hex()}")
    sys.path[:] = [str(script_dir)] + [p for p in sys.path if p and p != "." and p != str(script_dir) and not _is_staging_path(p) and not _has_reparse_chain(Path(p))]
    finders: list[Any] = [_VerifiedSourceFinder(script_dir, verified_bytes)] if verified_bytes else []
    finders.append(_AntiStagingFinder())
    sys.meta_path[:] = finders + [f for f in sys.meta_path if not isinstance(f, (_AntiStagingFinder, _VerifiedSourceFinder))]

def _has_gov_markers(root: Path) -> bool:
    return (root / "nk_tracking" / "governance_lock.json").is_file() or (root / ".agents" / "skills").is_dir()

def _resolve_worker_gov_ctx(repo_root: Path, script_dir: Optional[Path]) -> Optional[tuple[Path, Optional[Path], bool]]:
    s_parent = script_dir.parent if script_dir is not None else None
    gov_root = s_parent if (s_parent is not None and _has_gov_markers(s_parent)) else repo_root
    if not _has_gov_markers(gov_root):
        return None
    same_dir = script_dir if (script_dir is not None and os.path.normcase(str((gov_root / "scripts").resolve())) == os.path.normcase(str(script_dir.resolve()))) else None
    return gov_root, same_dir, bool(same_dir is not None and (same_dir / "nk_sovereign_mcp.py").is_file())

def _verify_worker_map_entries(gov_root: Path, same_dir: Optional[Path]) -> Dict[str, bytes]:
    full_hub = _is_full_hub_ctx(gov_root, same_dir or (gov_root / "scripts"))
    files_map = _load_gov_lock_files(gov_root, require_hmac=True)
    verified_bytes: Dict[str, bytes] = {}
    if same_dir is not None:
        res_dir, res_repo = same_dir.resolve(), gov_root.resolve()
        targets = _resolve_full_tcb_targets(files_map, same_dir, res_repo) if full_hub else list(files_map)
        verified_dirs = _collect_verified_dirs(targets, same_dir, res_dir, res_repo, fail_on_reparse=True)
        for rel in targets:
            raw = _call_verify_lock_entry(str(rel), same_dir, res_dir, str(files_map[rel]), res_repo, verified_dirs)
            if str(rel).endswith(".py") and raw is not None:
                verified_bytes[str(rel)] = raw
    return verified_bytes

def _verify_worker_gov_lock_header(repo_root: Path, script_dir: Optional[Path] = None) -> Dict[str, bytes]:
    if (ctx := _resolve_worker_gov_ctx(repo_root, script_dir)) is None:
        return {}
    gov_root, same_dir, is_self = ctx
    if is_self and same_dir is not None:
        return _verify_self_integrity(gov_root, same_dir)
    return _run_with_seqlock_retry(gov_root, lambda: _verify_worker_map_entries(gov_root, same_dir))

def _write_and_exit(stream: Any, payload: str, code: int = 1, *, flush: bool = False) -> int:
    stream.write(payload)
    if flush:
        stream.flush()
    return code

def _run_broker_worker(repo_root: Path, script_dir: Path, *, in_stream: Any = None, out_stream: Any = None) -> int:
    out = out_stream or sys.stdout
    if any(_is_staging_path(p) or _has_reparse_chain(p) for p in (script_dir, repo_root)):
        return _write_and_exit(out, json.dumps({"status": "ERROR", "exit_code": 1, "reason": "worker_unsafe_path"}) + "\n")
    try:
        _install_antistaging_imports(script_dir, _verify_worker_gov_lock_header(repo_root, script_dir))
        from _internal.nk_sovereign_mcp.rpc_transport import run_broker_worker_dispatch
        return run_broker_worker_dispatch(in_stream=in_stream, out_stream=out)
    except Exception as exc:
        return _write_and_exit(out, json.dumps({"status": "ERROR", "exit_code": 1, "reason": f"broker_worker_error:{exc}"}, ensure_ascii=False) + "\n", flush=True)

def main(argv: Optional[Sequence[str]] = None, *, in_stream: Any = None, out_stream: Any = None, err_stream: Any = None, env: Optional[Mapping[str, str]] = None) -> int:
    out, err, eff_env = out_stream or sys.stdout, err_stream or sys.stderr, (env if env is not None else os.environ)
    parser = argparse.ArgumentParser(description="nk-sovereign-mcp stdio JSON-RPC 2.0 server")
    parser.add_argument("--repo-root", type=str, default=None, help="Root del repository NK_Hub")
    parser.add_argument("--diagnose-lock", action="store_true", help="Diagnostica RO di governance_lock.json C4 + EX-06")
    parser.add_argument("--broker-worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    raw_script = Path(__file__)
    raw_repo = Path(args.repo_root or eff_env.get("NK_SOVEREIGN_REPO_ROOT") or str(raw_script.parent.parent))
    if _has_reparse_chain(raw_script) or _has_reparse_chain(raw_repo):
        return _write_and_exit(err, "[NK-SOVEREIGN-MCP-INTEGRITY-FAIL] Reparse point vietato su script o repo_root.\n")
    script_dir, repo_root = raw_script.resolve().parent, raw_repo.resolve()
    if args.diagnose_lock:
        rc, diag = _diagnose_gov_lock(repo_root, script_dir)
        return _write_and_exit(out, json.dumps(diag, ensure_ascii=False) + "\n", code=rc, flush=True)
    if args.broker_worker:
        return _run_broker_worker(repo_root, script_dir, in_stream=in_stream, out_stream=out)
    try:
        verified_bytes = _verify_self_integrity(repo_root, script_dir)
    except (OSError, ValueError, RuntimeError) as exc:
        return _write_and_exit(err, f"[NK-SOVEREIGN-MCP-INTEGRITY-FAIL] {exc}\n")
    _install_antistaging_imports(script_dir, verified_bytes)
    from _internal.nk_sovereign_mcp import rpc_transport
    rpc_transport._dispatch_rpc_loop(repo_root, None, None, in_stream=in_stream, out_stream=out)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
