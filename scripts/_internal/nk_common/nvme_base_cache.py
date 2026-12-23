# -*- coding: utf-8 -*-
"""Cache base NVMe RO, clone CoW os.link, mirror overlay .staging/ e cache AST thread-safe."""

from __future__ import annotations

import ast, hashlib, json, os, re, shutil, stat, sys, tempfile, threading, time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry, is_reparse_stat
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, is_temp_workspace, repo_path_hash12
from _internal.nk_common.paths import is_nk_proget_locale_path, normalize_rel_path, strip_staging_rel_parts

_is_reparse_entry = is_reparse_entry
_RACY_MTIME_WINDOW_NS = 2_000_000_000
_HEAD_LOCK_RELS: Tuple[Tuple[str, ...], ...] = (("nk_tracking", "governance_lock.json"), ("nk_tracking", "oracle_lock.json"))
_MIRROR_DIRS: Sequence[str] = (
    "scripts", "tests", ".agents", ".github", "docs", "nk_genome", "nk_docs_and_setup", "nk_tracking", "src", "src_app",
    "app", "backend", "config", "deploy", "static", "templates", "frontend", "migrations", "public", "pages", "components",
    "lib", "hooks", "styles", "e2e", "playwright", "packages", "apps", "client", "web", "server", "api", "shared", "prisma", "__tests__", "types", "utils", "assets",
)
_NUMBERED_BLUEPRINT_DIR_RE = re.compile(r"^\d{2}_[A-Za-z0-9_]+$")
_ROOT_FILES: Set[str] = {"pytest.ini", "pyproject.toml", "setup.cfg", "VERSION", "LICENSE", ".gitignore", "conftest.py", "nk_project.json"}
_ROOT_ALLOWED_SUFFIXES: Tuple[str, ...] = (".md", ".json", ".bat", ".cmd", ".sh", ".txt", ".ini", ".cfg", ".toml", ".yml", ".yaml", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".tsx", ".jsx", ".html", ".css", ".lock")
_ROOT_EXCLUDED_SUFFIXES: Tuple[str, ...] = (".db", ".sqlite", ".sqlite3", ".env", ".zip", ".wal", ".shm", ".key")
_MIRROR_EXCLUDED_SUFFIXES: Tuple[str, ...] = (".pyc", ".pyo", ".zip", ".key", ".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3")
_IGNORED: Set[str] = {"__pycache__", ".pytest_cache", ".git", ".venv", "venv", "node_modules", ".wal"}


def _chmod_file(path: Path, mode: int) -> None:
    try:
        if path.exists():
            os.chmod(path, mode)
    except OSError:
        pass


def unlink_cow_target(path: Path) -> None:
    """Rimuove un file o hardlink CoW anche se RO su Windows NTFS prima di copy2/delete."""
    if not (path.exists() or path.is_symlink()):
        return
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        _chmod_file(path, stat.S_IWRITE | stat.S_IREAD)
        path.unlink(missing_ok=True)


def _entry_safe_lstat(entry: os.DirEntry[str]) -> Optional[os.stat_result]:
    try:
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return None
    return None if is_reparse_stat(st) else st


def _walk_subdir_index(
    sub_root: Path, proj_root: Path, ignore_fn: Callable[[str, list[str]], set[str]], index: Dict[str, Tuple[Path, int, int]],
) -> None:
    """Scansiona una sottocartella workspace con os.scandir iterativo senza seguire reparse point."""
    stack = [str(sub_root)]
    while stack:
        cur_dir = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                entries = list(it)
        except OSError:
            continue
        ignored = ignore_fn(cur_dir, [e.name for e in entries])
        for entry in entries:
            if entry.name in ignored or (st := _entry_safe_lstat(entry)) is None:
                continue
            if stat.S_ISDIR(st.st_mode):
                stack.append(entry.path)
            elif stat.S_ISREG(st.st_mode):
                src_f = Path(entry.path)
                index[src_f.relative_to(proj_root).as_posix()] = (src_f, int(st.st_mtime_ns), int(st.st_size))


def _scan_root_entries(
    proj_root: Path, root_file_filter: Callable[[Path], bool], index: Dict[str, Tuple[Path, int, int]],
) -> None:
    try:
        with os.scandir(proj_root) as it:
            entries = list(it)
    except OSError:
        return
    for entry in entries:
        if (st := _entry_safe_lstat(entry)) is not None and stat.S_ISREG(st.st_mode) and root_file_filter(p := Path(entry.path)):
            index[entry.name] = (p, int(st.st_mtime_ns), int(st.st_size))


def _collect_source_index(
    proj_root: Path, subdir_names: Sequence[str], ignore_fn: Callable[[str, list[str]], set[str]],
    root_file_filter: Callable[[Path], bool], is_safe_dir_fn: Callable[[Path, Path], bool],
) -> Dict[str, Tuple[Path, int, int]]:
    """Indicizza i file sorgente (rel_posix -> (src_path, mtime_ns, size))."""
    index: Dict[str, Tuple[Path, int, int]] = {}
    for rel_dir in subdir_names:
        if is_safe_dir_fn(sub_root := proj_root / rel_dir, proj_root):
            _walk_subdir_index(sub_root, proj_root, ignore_fn, index)
    _scan_root_entries(proj_root, root_file_filter, index)
    return index


def _prune_stale_base_files(base_dir: Path, keep_rels: Dict[str, Tuple[Path, int, int]]) -> None:
    """Rimuove dalla cache base NVMe i file non piu presenti senza seguire reparse point."""
    dirs_to_check: list[Path] = []
    stack: list[Path] = [base_dir]
    while stack:
        cur_p = stack.pop()
        if cur_p != base_dir:
            dirs_to_check.append(cur_p)
        try:
            with os.scandir(cur_p) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            if is_reparse_entry(entry) or (st := _entry_safe_lstat(entry)) is None:
                continue
            epath = Path(entry.path)
            if stat.S_ISDIR(st.st_mode):
                stack.append(epath)
            elif stat.S_ISREG(st.st_mode) and epath.relative_to(base_dir).as_posix() not in keep_rels:
                _chmod_file(epath, stat.S_IWRITE | stat.S_IREAD)
                epath.unlink(missing_ok=True)
    for dpath in reversed(dirs_to_check):
        try:
            with os.scandir(dpath) as it:
                if next(it, None) is None:
                    dpath.rmdir()
        except OSError:
            pass


def _is_cached_file_fresh(src_f: Path, dst_f: Path, src_mt: int, src_sz: int) -> bool:
    """Verifica mtime/size della cache NVMe con guardia racy-mtime (<2s) sui byte."""
    dst_st = dst_f.stat(follow_symlinks=False)
    if int(dst_st.st_mtime_ns) != src_mt or int(dst_st.st_size) != src_sz:
        return False
    return (src_f.read_bytes() == dst_f.read_bytes()) if abs(time.time_ns() - src_mt) < _RACY_MTIME_WINDOW_NS else True


def _sync_single_base_file(base_dir: Path, rel_k: str, meta: Tuple[Path, int, int]) -> None:
    """Sincronizza un singolo file nella base cache NVMe via unlink+copy2 lasciandolo RO."""
    src_f, src_mt, src_sz = meta
    dst_f = base_dir / rel_k
    if dst_f.is_file():
        try:
            if _is_cached_file_fresh(src_f, dst_f, src_mt, src_sz):
                return
        except OSError:
            pass
        _chmod_file(dst_f, stat.S_IWRITE | stat.S_IREAD)
        dst_f.unlink(missing_ok=True)
    dst_f.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_f, dst_f)
    _chmod_file(dst_f, stat.S_IREAD)


def _stat_head_path(path_obj: Path) -> Optional[list[int]]:
    try:
        st = os.lstat(path_obj)
    except OSError:
        return None
    return None if is_reparse_stat(st) else [int(st.st_mtime_ns), int(st.st_size)]


def _read_ct_head_fp(resolved: Path) -> Optional[Dict[str, Any]]:
    from _internal.nk_common.commit_train_store import read_commit_train_head

    try:
        head = read_commit_train_head(resolved, verify_hmac=False)
        return {"seq": int(head.get("seq", 0)), "last_record_hash": str(head.get("last_record_hash") or ""), "hmac_sha256": str(head.get("hmac_sha256") or "")}
    except (OSError, ValueError):
        return None


def _collect_recursive_dir_stats(resolved: Path, subdir_names: Sequence[str]) -> Dict[str, Optional[list[int]]]:
    dirs: Dict[str, Optional[list[int]]] = {".": _stat_head_path(resolved)}
    for rel_dir in subdir_names:
        sub_p = resolved / rel_dir
        dirs[rel_dir] = _stat_head_path(sub_p) if sub_p.exists() else None
        if dirs[rel_dir] is None or not sub_p.is_dir():
            continue
        stack = [str(sub_p)]
        while stack:
            try:
                with os.scandir(stack.pop()) as it:
                    entries = sorted(it, key=lambda e: e.name)
            except OSError:
                continue
            for entry in entries:
                if entry.name not in _IGNORED and (st := _entry_safe_lstat(entry)) is not None and stat.S_ISDIR(st.st_mode):
                    dirs[Path(entry.path).relative_to(resolved).as_posix()] = [int(st.st_mtime_ns), int(st.st_size)]
                    stack.append(entry.path)
    return dirs


def _compute_base_head_fingerprint(resolved: Path, subdir_names: Sequence[str]) -> Optional[Dict[str, Any]]:
    """Calcola il fingerprint veloce off-repo Commit Train + mtime ricorsivi delle sottodirectory."""
    gov_lock = resolved / "nk_tracking" / "governance_lock.json"
    if not gov_lock.is_file() or is_reparse_entry(gov_lock):
        return None
    locks = {"/".join(parts): _stat_head_path(resolved.joinpath(*parts)) for parts in _HEAD_LOCK_RELS}
    return {"subdirs": list(subdir_names), "locks": locks, "commit_train": _read_ct_head_fp(resolved), "dirs": _collect_recursive_dir_stats(resolved, subdir_names)}


def _read_matching_head_manifest(head_path: Path, expected_fp: Dict[str, Any]) -> bool:
    """True se head.json esiste fuori da base_dir ed e identico al fingerprint attuale."""
    if is_reparse_entry(head_path) or not head_path.is_file():
        return False
    try:
        data = json.loads(head_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    return isinstance(data, dict) and data == expected_fp


def _write_head_manifest_atomic(head_path: Path, fp: Optional[Dict[str, Any]]) -> None:
    if fp is None or is_reparse_entry(head_path):
        return
    tmp_p = head_path.parent / f".{head_path.name}.{os.getpid()}.{time.monotonic_ns()}.tmp"
    try:
        tmp_p.write_text(json.dumps(fp, sort_keys=True), encoding="utf-8")
        os.replace(tmp_p, head_path)
    except OSError:
        tmp_p.unlink(missing_ok=True)


def _resolve_safe_base_cache_dirs(cache_root: Optional[Path], h12: str) -> Tuple[Path, Path, Path, Path]:
    """Risolve e verifica reparse point su path lessicali e canonici della cache NVMe."""
    raw_root = cache_root if cache_root is not None else (Path(tempfile.gettempdir()) / "nk_nvme_base_cache")
    raw_dir = raw_root / h12
    if is_reparse_entry(raw_root) or is_reparse_entry(raw_dir):
        raise OSError(f"Reparse point vietato nella base cache NVMe: {raw_dir}")
    res_root = raw_root.resolve()
    return raw_root, raw_dir, res_root, res_root / h12


def _assert_no_reparse_pair(p1: Path, p2: Path, label: str) -> None:
    if is_reparse_entry(p1) or is_reparse_entry(p2):
        raise OSError(f"Reparse point vietato su {label}: {p1}")


def _assert_base_dirs_non_reparse(paths: Sequence[Path], base_dir: Path) -> None:
    for p in paths:
        if is_reparse_entry(p):
            raise OSError(f"Reparse point vietato nella base cache NVMe: {base_dir}")


def sync_nvme_base_cache(
    proj_root: Path, subdir_names: Sequence[str], ignore_fn: Callable[[str, list[str]], set[str]],
    root_file_filter: Callable[[Path], bool], is_safe_dir_fn: Callable[[Path, Path], bool], *, cache_root: Optional[Path] = None,
) -> Path:
    """Sincronizza la base cache NVMe usando head.json fast-manifest e fallback incrementale."""
    resolved = Path(proj_root).resolve()
    h12 = repo_path_hash12(resolved)
    raw_root, raw_dir, base_root, base_dir = _resolve_safe_base_cache_dirs(cache_root, h12)
    head_path = base_root / f"{h12}.head.json"
    with FailClosedNamedMutex(f"Local\\NK_NvmeBaseCache_{h12}", wait_ms=20000):
        _assert_base_dirs_non_reparse((raw_root, raw_dir, base_root, base_dir), base_dir)
        head_fp = _compute_base_head_fingerprint(resolved, subdir_names)
        if head_fp is not None and base_dir.is_dir() and _read_matching_head_manifest(head_path, head_fp):
            return base_dir
        src_index = _collect_source_index(resolved, subdir_names, ignore_fn, root_file_filter, is_safe_dir_fn)
        base_dir.mkdir(parents=True, exist_ok=True)
        _prune_stale_base_files(base_dir, src_index)
        for rel_k, meta in src_index.items():
            _sync_single_base_file(base_dir, rel_k, meta)
        _write_head_manifest_atomic(head_path, head_fp)
    return base_dir


def _cow_link_or_copy(src: str, dst: str) -> str:
    """Crea un hardlink CoW su dir RO con fallback shutil.copyfile su OSError."""
    try:
        os.link(src, dst)
        return dst
    except OSError:
        return shutil.copyfile(src, dst)


def clone_nvme_base_to_mirror(base_cache_dir: Path, mirror_dir: Path, *, repo_root_hint: Optional[Path] = None) -> None:
    """Clona da cache base NVMe RO a mirror_dir tramite hardlink CoW os.link con fallback."""
    m_path = Path(mirror_dir)
    _assert_no_reparse_pair(m_path, m_path.parent, "mirror_dir")
    h12 = repo_path_hash12(repo_root_hint) if repo_root_hint is not None else base_cache_dir.name
    with FailClosedNamedMutex(f"Local\\NK_NvmeBaseCache_{h12}", wait_ms=20000):
        _assert_no_reparse_pair(m_path, m_path.parent, "mirror_dir")
        shutil.copytree(base_cache_dir, m_path, copy_function=_cow_link_or_copy, dirs_exist_ok=True)


class RepoSnapshotCache:
    """Memorizza lettura testo e ast.parse() evitando passate duplicate sui medesimi sorgenti."""

    def __init__(self, max_entries: int = 4096) -> None:
        self._max_entries = max(64, int(max_entries))
        self._lock = threading.Lock()
        self._file_cache: OrderedDict[Tuple[str, int, int], Tuple[str, Optional[ast.AST], Optional[SyntaxError]]] = OrderedDict()
        self._source_cache: OrderedDict[Tuple[str, int], Tuple[Optional[ast.AST], Optional[SyntaxError]]] = OrderedDict()
        self._stats: Dict[str, int] = {"file_hits": 0, "file_misses": 0, "source_hits": 0, "source_misses": 0, "total_parses": 0}

    def _evict_if_full(self, store: OrderedDict[Any, Any], incoming_key: Any = None) -> None:
        if incoming_key is not None and incoming_key in store:
            return
        while len(store) >= self._max_entries:
            store.popitem(last=False)

    @staticmethod
    def _full_sha256(code: str) -> str:
        """Calcola il digest SHA-256 completo a 64 caratteri esadecimali."""
        return hashlib.sha256(code.encode("utf-8", errors="replace")).hexdigest()

    def _compile_ast(self, code: str, filename: str) -> Tuple[Optional[ast.AST], Optional[SyntaxError]]:
        try:
            return ast.parse(code, filename=filename, type_comments=True), None
        except (SyntaxError, ValueError) as exc:
            return None, (exc if isinstance(exc, SyntaxError) else SyntaxError(str(exc)))

    def get_text_and_ast(self, file_path: Path) -> Tuple[str, Optional[ast.AST], Optional[SyntaxError]]:
        """Restituisce (text, ast_tree, syntax_error) da cache mtime_ns+size o disco."""
        resolved = Path(file_path).resolve()
        st = resolved.stat()
        key = (resolved.as_posix(), int(st.st_mtime_ns), int(st.st_size))
        with self._lock:
            if (cached := self._file_cache.get(key)) is not None:
                self._file_cache.move_to_end(key)
                self._stats["file_hits"] += 1
                return cached
        text = resolved.read_text(encoding="utf-8-sig", errors="replace")
        tree, syn_err, parsed_count = (None, None, 0)
        if resolved.suffix.lower() == ".py":
            tree, syn_err = self._compile_ast(text, str(resolved))
            parsed_count, src_key = 1, (self._full_sha256(text), len(text))
            with self._lock:
                self._evict_if_full(self._source_cache, src_key)
                self._source_cache[src_key] = (tree, syn_err)
        entry = (text, tree, syn_err)
        with self._lock:
            self._evict_if_full(self._file_cache, key)
            self._file_cache[key] = entry
            self._stats["file_misses"] += 1
            self._stats["total_parses"] += parsed_count
        return entry

    def get_text(self, file_path: Path) -> str:
        """Restituisce il testo del file sfruttando la cache condivisa."""
        return self.get_text_and_ast(file_path)[0]

    def parse_source_cached(self, code: str, filename: str = "<string>") -> Tuple[Optional[ast.AST], Optional[SyntaxError]]:
        """Esegue ast.parse() su sorgente in memoria con cache per SHA-256 64-char/lunghezza."""
        key = (self._full_sha256(code), len(code))
        with self._lock:
            if (cached := self._source_cache.get(key)) is not None:
                self._source_cache.move_to_end(key)
                self._stats["source_hits"] += 1
                return cached
        tree, syn_err = self._compile_ast(code, filename)
        with self._lock:
            self._evict_if_full(self._source_cache, key)
            self._source_cache[key] = (tree, syn_err)
            self._stats["source_misses"] += 1
            self._stats["total_parses"] += 1
        return tree, syn_err

    def stats(self) -> Dict[str, int]:
        """Restituisce copia thread-safe delle statistiche hit/miss della cache."""
        with self._lock:
            return {**self._stats, "file_entries": len(self._file_cache), "source_entries": len(self._source_cache)}

    def clear(self) -> None:
        """Svuota in modo thread-safe le cache AST/file e azzera i contatori telemetrici."""
        with self._lock:
            self._file_cache.clear()
            self._source_cache.clear()
            for key in self._stats:
                self._stats[key] = 0


_GLOBAL_REPO_SNAPSHOT_CACHE = RepoSnapshotCache()


def get_repo_snapshot_cache() -> RepoSnapshotCache:
    """Restituisce l'istanza singleton condivisa di RepoSnapshotCache."""
    return _GLOBAL_REPO_SNAPSHOT_CACHE


def _handle_rm_readonly(func: Any, path: str, _exc: Any) -> None:
    """Rimuove il bit sola lettura su Windows durante la pulizia."""
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        pass


def _unlink_reparse_only(path: Path) -> bool:
    """Rimuove esclusivamente una junction NTFS o symlink senza scendere nella target."""
    if not (_is_reparse_entry(path) or path.is_symlink()):
        return False
    try:
        os.rmdir(path)
    except OSError:
        os.unlink(path)
    return True


def _prepare_rmtree_target(target_dir: Path) -> bool:
    """Scollega eventuali junction/reparse point; True se target_dir e gia assente o scollegata."""
    if not (target_dir.exists() or target_dir.is_symlink() or _is_reparse_entry(target_dir)):
        return True
    if _unlink_reparse_only(target_dir):
        return not target_dir.exists()
    walk_root = _win32_long_rmdir_path(target_dir)
    for w_root, dirs, files in os.walk(walk_root, topdown=True, followlinks=False):
        w_p = Path(w_root)
        dirs[:] = [d for d in dirs if not _unlink_reparse_only(w_p / d)]
        for fn in files:
            _unlink_reparse_only(w_p / fn)
    return False


def _win32_long_rmdir_path(target_dir: Path) -> Union[Path, str]:
    if sys.platform != "win32":
        return target_dir
    s = os.path.abspath(str(target_dir))
    if s.startswith("\\\\?\\"):
        return s
    return ("\\\\?\\UNC\\" + s[2:]) if s.startswith("\\\\") else ("\\\\?\\" + s)


def safe_rmtree(target_dir: Path) -> bool:
    """Elimina ricorsivamente una cartella scollegando prima eventuali junction/reparse point (Win32 \\\\?\\)."""
    if _prepare_rmtree_target(target_dir):
        return True
    kw: Dict[str, Any] = {"onexc": _handle_rm_readonly} if sys.version_info >= (3, 12) else {"onerror": _handle_rm_readonly}
    rm_target = _win32_long_rmdir_path(target_dir)
    for attempt in range(5):
        try:
            shutil.rmtree(rm_target, **kw)
            return True
        except OSError:
            time.sleep(0.04 * (attempt + 1))
    return not target_dir.exists()


def _load_deleted_set(staging_dir: Path) -> Set[str]:
    """Carica i percorsi relativi marcati per rimozione in .deleted_files.json tramite SSOT."""
    from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest

    try:
        items = parse_deleted_files_manifest(staging_dir / ".deleted_files.json")
    except (OSError, ValueError):
        return set()
    return {norm for raw in items if (norm := normalize_rel_path(raw))}


def _is_safe_local_dir(cand: Path, parent_dir: Path) -> bool:
    """Verifica che cand sia sottocartella reale diretta di parent_dir senza escape."""
    try:
        if ".." in [seg for seg in cand.parts if seg not in ("\\", "/")] or _is_reparse_entry(cand) or not cand.exists() or not cand.is_dir():
            return False
        p_res, c_res = Path(parent_dir).resolve(), Path(cand).resolve()
        return c_res != p_res and c_res.parent == p_res and c_res.is_relative_to(p_res)
    except OSError:
        return False


def _is_mirror_ignored_name(name: str, src_p: Path, in_trk: bool) -> bool:
    """Verifica se un nome entry deve essere escluso dal mirror NVMe."""
    low = name.lower()
    return (
        name in _IGNORED or low.endswith(_MIRROR_EXCLUDED_SUFFIXES) or low == ".env"
        or low.startswith((".env.", ".coverage")) or (in_trk and name == "sessions")
        or (in_trk and name == "audits" and src_p.name == "reports_and_briefs")
        or _is_reparse_entry(src_p / name)
    )


def _build_mirror_ignore(ws_root: Path, *, exclude_lanes: bool = False, stg_dir: Optional[Path] = None) -> Callable[[str, List[str]], Set[str]]:
    """Esclude cache, .git, zip/segreti/db, reparse point e opzionalmente lanes/ al depth 0."""
    trk_root, stg_root = (ws_root / "nk_tracking").resolve(), (stg_dir.resolve() if stg_dir is not None else None)

    def _ignore(src_dir: str, names: List[str]) -> Set[str]:
        src_p = Path(src_dir).resolve()
        in_trk = src_p == trk_root or trk_root in src_p.parents
        at_stg_top = exclude_lanes and stg_root is not None and src_p == stg_root
        return {n for n in names if _is_mirror_ignored_name(n, src_p, in_trk) or (at_stg_top and is_lane_container_entry((n,)))}

    return _ignore


def _copy_tree_overlay(src_dir: Path, dst_dir: Path, ignore_fn: Callable[[str, List[str]], Set[str]]) -> None:
    """Copia ricorsivamente i file da src_dir a dst_dir eseguendo unlink-before-write CoW."""
    for root, dirs, files in os.walk(src_dir, followlinks=False):
        rel_root, ignored = Path(root).relative_to(src_dir), ignore_fn(root, list(dirs) + list(files))
        dirs[:] = [d for d in dirs if d not in ignored and not _is_reparse_entry(Path(root) / d)]
        for fname in files:
            if fname in ignored or fname in (".gitkeep", ".deleted_files.json") or _is_reparse_entry(Path(root) / fname):
                continue
            dst_f = dst_dir / rel_root / fname
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            unlink_cow_target(dst_f)
            shutil.copy2(Path(root) / fname, dst_f)


def _apply_staging_overlay_to_mirror(mirror_dir: Path, stg_dir: Path, ws_root: Path, *, exclude_lanes: bool = False) -> None:
    """Sovrappone i file staged sul mirror e applica i tombstone da .deleted_files.json."""
    _copy_tree_overlay(stg_dir, mirror_dir, _build_mirror_ignore(ws_root, exclude_lanes=exclude_lanes, stg_dir=stg_dir))
    m_res = mirror_dir.resolve()
    for rel_del in _load_deleted_set(stg_dir):
        cand = (mirror_dir / rel_del).resolve()
        if cand != m_res and cand.is_relative_to(m_res) and (cand.exists() or cand.is_symlink()):
            safe_rmtree(cand) if cand.is_dir() else unlink_cow_target(cand)


def _sync_staging_tests_for_pytest(mirror_dir: Path, ws_root: Path) -> None:
    """Allinea mirror_dir/tests con .staging/tests evitando conflitti ImportPathMismatch."""
    stg_dir = mirror_dir / ".staging"
    if (stg_tests := stg_dir / "tests").is_dir():
        _copy_tree_overlay(stg_tests, mirror_dir / "tests", _build_mirror_ignore(ws_root))
    t_res = (mirror_dir / "tests").resolve()
    for rel_del in _load_deleted_set(stg_dir):
        if rel_del.startswith("tests/"):
            cand = (mirror_dir / rel_del).resolve()
            if cand != t_res and cand.is_relative_to(t_res) and cand.exists():
                unlink_cow_target(cand) if cand.is_file() else safe_rmtree(cand)


def _iter_mirror_subdir_names(proj_root: Path) -> List[str]:
    """Restituisce le sottodirectory da copiare includendo eventuali blueprint numerati."""
    names, seen = list(_MIRROR_DIRS), set(_MIRROR_DIRS)
    try:
        entries = sorted(proj_root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return names
    for entry in entries:
        if entry.name not in seen and not _is_reparse_entry(entry) and entry.is_dir() and _NUMBERED_BLUEPRINT_DIR_RE.match(entry.name):
            names.append(entry.name)
            seen.add(entry.name)
    return names


def _is_sibling_projects_parent(parent_dir: Path) -> bool:
    """Identifica i contenitori di progetti fratelli (NK_External_Projects o NK Proget/Locale)."""
    return parent_dir.name == "NK_External_Projects" or (parent_dir.name.lower() == "locale" and is_nk_proget_locale_path(parent_dir))


def _is_mirror_root_file(entry: Path) -> bool:
    """True per i file radice sicuri autorizzati nel mirror NVMe."""
    low = entry.name.lower()
    return not entry.name.startswith((".coverage", ".env")) and not low.endswith(_ROOT_EXCLUDED_SUFFIXES) and (entry.name in _ROOT_FILES or entry.suffix.lower() in _ROOT_ALLOWED_SUFFIXES)


def _try_clone_via_base_cache(proj_root: Path, dst_dir: Path, subdir_names: List[str], ignore_fn: Callable[[str, List[str]], Set[str]]) -> bool:
    if is_temp_workspace(proj_root):
        return False
    try:
        clone_nvme_base_to_mirror(sync_nvme_base_cache(proj_root, subdir_names, ignore_fn, _is_mirror_root_file, _is_safe_local_dir), dst_dir, repo_root_hint=proj_root)
        return True
    except OSError as exc:
        if any(tok in str(exc).lower() for tok in ("reparse", "symlink", "junction")):
            raise
    return False


def _mirror_project_base(proj_root: Path, dst_dir: Path) -> None:
    """Copia base progetto tramite NVMe Base Cache RO + hardlink CoW os.link (unlink su overlay)."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    ignore_fn, subdir_names = _build_mirror_ignore(proj_root), _iter_mirror_subdir_names(proj_root)
    if _try_clone_via_base_cache(proj_root, dst_dir, subdir_names, ignore_fn):
        return
    for rel_dir in subdir_names:
        if _is_safe_local_dir(src_sub := proj_root / rel_dir, proj_root):
            shutil.copytree(src_sub, dst_dir / rel_dir, ignore=ignore_fn, dirs_exist_ok=True)
    for entry in proj_root.iterdir():
        if not _is_reparse_entry(entry) and entry.is_file() and _is_mirror_root_file(entry):
            dst_root_f = dst_dir / entry.name
            unlink_cow_target(dst_root_f)
            shutil.copy2(entry, dst_root_f)


def _resolve_mirror_targets(mirror_dir: Path, ws_root: Path, targets: Sequence[str]) -> List[str]:
    """Normalizza i target pytest relativi a mirror_dir rimuovendo prefissi .staging/[lanes/<id>/]."""
    ws_prefix, resolved = ws_root.as_posix().rstrip("/") + "/", []
    for raw_t in (list(targets) if targets else ["tests"]):
        if not (norm := str(raw_t).strip().replace("\\", "/")) or not norm.lstrip("./"):
            continue
        if norm.lower().startswith(ws_prefix.lower()):
            norm = norm[len(ws_prefix) :].lstrip("/")
        else:
            while norm.startswith("./"):
                norm = norm[2:]
            if norm.startswith(f"{mirror_dir.name}/"):
                norm = norm[len(mirror_dir.name) + 1 :]
        idx, rel_parts, _lane = strip_staging_rel_parts(Path(norm).parts)
        if idx >= 0 and rel_parts and rel_parts[0] == "tests":
            norm = "/".join(rel_parts)
        elif idx >= 0 and _lane is not None and rel_parts:
            norm = ".staging/" + "/".join(rel_parts)
        resolved.append(norm)
    return resolved or ["tests"]
