# -*- coding: utf-8 -*-
"""
Configurazione Pytest e cache globale dei moduli per NK Hub Generation 1.0.0-Generation.
Modulo: tests/conftest.py.
Fornisce overlay .staging/, caricamento moduli, isolamento ambiente e fixture di sessione.
"""

from __future__ import annotations

import importlib
import importlib.util
import io
import itertools
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Set, Tuple

import pytest

CONFTEST_VERSION: str = "1.0.0-Generation"
_NK_ISO_COUNTER = itertools.count()

_CONFTEST_FILE = Path(__file__).resolve()
CURRENT_DIR = _CONFTEST_FILE.parent
STAGING_DIR = CURRENT_DIR.parent
WORKSPACE_ROOT = (
    _CONFTEST_FILE.parents[2] if STAGING_DIR.name == ".staging" else _CONFTEST_FILE.parents[1]
)
SCRIPTS_DIR = WORKSPACE_ROOT / "scripts"
STAGING_ROOT = WORKSPACE_ROOT / ".staging"
STAGING_SCRIPTS_DIR = STAGING_ROOT / "scripts"
STAGING_SCHEMAS_DIR = STAGING_SCRIPTS_DIR / "schemas"
STAGING_INTERNAL_DIR = STAGING_SCRIPTS_DIR / "_internal"
STAGING_TESTS_DIR = STAGING_ROOT / "tests"
PROD_INTERNAL_DIR = SCRIPTS_DIR / "_internal"
PROD_TESTS_DIR = WORKSPACE_ROOT / "tests"


def _prepend_pkg_path(pkg_obj: Any, overlay_dir: Path, prod_dir: Optional[Path] = None) -> None:
    """Inserisce overlay_dir in testa a __path__ preservando prod_dir come fallback."""
    pkg_path = getattr(pkg_obj, "__path__", None)
    if pkg_path is None:
        return
    if prod_dir is not None and prod_dir.is_dir():
        prod_str = str(prod_dir)
        if prod_str not in pkg_path:
            pkg_path.append(prod_str)
    if overlay_dir.is_dir():
        ov_str = str(overlay_dir)
        if ov_str in pkg_path:
            pkg_path.remove(ov_str)
        pkg_path.insert(0, ov_str)


def _has_staged_overlay_py(base_dir: Path) -> bool:
    """Verifica rapida senza I/O profondo se esistono pacchetti o script .py in staging."""
    if not base_dir.is_dir():
        return False
    try:
        with os.scandir(base_dir) as it:
            for entry in it:
                if entry.name == "__pycache__" or entry.name.startswith("."):
                    continue
                if entry.is_file(follow_symlinks=False) and entry.name.endswith(".py"):
                    return True
                if entry.is_dir(follow_symlinks=False):
                    return True
    except OSError:
        return False
    return False


def _overlay_root_internal_pkg() -> None:
    """Applica l'overlay .staging/ ai pacchetti radice _internal e scripts._internal."""
    has_root_init = (PROD_INTERNAL_DIR / "__init__.py").is_file() or (
        STAGING_INTERNAL_DIR / "__init__.py"
    ).is_file()
    if not has_root_init:
        return
    internal_pkg = importlib.import_module("_internal")
    _prepend_pkg_path(internal_pkg, STAGING_INTERNAL_DIR, PROD_INTERNAL_DIR)
    if (SCRIPTS_DIR / "__init__.py").is_file():
        scripts_internal = importlib.import_module("scripts._internal")
        _prepend_pkg_path(scripts_internal, STAGING_INTERNAL_DIR, PROD_INTERNAL_DIR)


def _overlay_single_internal_subpkg(sub_dir: Path) -> None:
    """Applica l'overlay .staging/ a un singolo sottopacchetto _internal.<sub_dir>."""
    prod_sub = PROD_INTERNAL_DIR / sub_dir.name
    has_init = (sub_dir / "__init__.py").is_file() or (prod_sub / "__init__.py").is_file()
    if not has_init:
        return
    for prefix in ("_internal", "scripts._internal"):
        try:
            sub_pkg = importlib.import_module(f"{prefix}.{sub_dir.name}")
        except ImportError:
            continue
        _prepend_pkg_path(sub_pkg, sub_dir, prod_sub)


def _overlay_internal_subpackages() -> None:
    """Applica l'overlay .staging/ a tutti i sottopacchetti presenti in STAGING_INTERNAL_DIR."""
    sub_dirs = sorted(
        STAGING_INTERNAL_DIR.iterdir(),
        key=lambda p: (p.name != "nk_common", p.name),
    )
    for sub_dir in sub_dirs:
        if sub_dir.is_dir() and sub_dir.name != "__pycache__":
            _overlay_single_internal_subpkg(sub_dir)


def _internal_rel_parts(mod_name: str) -> Optional[List[str]]:
    """Estrae i segmenti relativi sotto _internal per i moduli gia caricati in sys.modules."""
    if mod_name == "_internal" or mod_name.startswith("_internal."):
        return mod_name.split(".")[1:]
    if mod_name == "scripts._internal" or mod_name.startswith("scripts._internal."):
        return mod_name.split(".")[2:]
    return None


def _overlay_loaded_internal_modules() -> None:
    """Riallinea __path__ sui pacchetti _internal.* gia presenti in sys.modules."""
    for mod_name, mod_obj in list(sys.modules.items()):
        if mod_obj is None or not hasattr(mod_obj, "__path__"):
            continue
        rel_parts = _internal_rel_parts(mod_name)
        if rel_parts is not None:
            ov_target = STAGING_INTERNAL_DIR.joinpath(*rel_parts)
            pr_target = PROD_INTERNAL_DIR.joinpath(*rel_parts)
            _prepend_pkg_path(mod_obj, ov_target, pr_target)


def _overlay_internal_packages() -> None:
    """Applica l'overlay .staging/ ai pacchetti _internal, _internal.* e scripts._internal.*."""
    if not _has_staged_overlay_py(STAGING_INTERNAL_DIR):
        return
    _overlay_root_internal_pkg()
    _overlay_internal_subpackages()
    _overlay_loaded_internal_modules()


def _prepend_overlay_sys_paths(has_stg_scripts: bool) -> None:
    cands = (
        WORKSPACE_ROOT,
        PROD_TESTS_DIR,
        CURRENT_DIR,
        SCRIPTS_DIR,
        STAGING_ROOT if has_stg_scripts else None,
        STAGING_SCRIPTS_DIR if has_stg_scripts else None,
    )
    for cand in cands:
        if cand is not None and cand.exists():
            cand_str = str(cand)
            if cand_str in sys.path:
                sys.path.remove(cand_str)
            sys.path.insert(0, cand_str)


def _overlay_schemas_packages() -> None:
    if not (
        _has_staged_overlay_py(STAGING_SCHEMAS_DIR)
        and (SCRIPTS_DIR / "schemas" / "__init__.py").exists()
    ):
        return
    import schemas as _schemas_pkg
    import scripts.schemas as _scripts_schemas_pkg

    prod_schemas = SCRIPTS_DIR / "schemas"
    _prepend_pkg_path(_schemas_pkg, STAGING_SCHEMAS_DIR, prod_schemas)
    _prepend_pkg_path(_scripts_schemas_pkg, STAGING_SCHEMAS_DIR, prod_schemas)


def _install_staging_import_overlay() -> None:
    """Configura sys.path e __path__ dando priorita a .staging/ su scripts, schemas e _internal."""
    has_stg_scripts = _has_staged_overlay_py(STAGING_SCRIPTS_DIR)
    _prepend_overlay_sys_paths(has_stg_scripts)
    if not has_stg_scripts and not _has_staged_overlay_py(STAGING_TESTS_DIR):
        return
    if _has_staged_overlay_py(STAGING_TESTS_DIR) and (PROD_TESTS_DIR / "__init__.py").exists():
        import tests as _tests_pkg

        _prepend_pkg_path(_tests_pkg, STAGING_TESTS_DIR, PROD_TESTS_DIR)
    if has_stg_scripts and (SCRIPTS_DIR / "__init__.py").exists():
        import scripts as _scripts_pkg

        _prepend_pkg_path(_scripts_pkg, STAGING_SCRIPTS_DIR, SCRIPTS_DIR)
    _overlay_schemas_packages()
    _overlay_internal_packages()


_install_staging_import_overlay()

_NSG_MOD: Any = None
_GLOBAL_MODULE_CACHE: Dict[str, Any] = {}
_CACHED_DEP_IDS: Set[int] = set()
_TRANSIENT_RELOAD_KEYS: Set[str] = set()
_SCRIPTS_RESOLVED: Path = SCRIPTS_DIR.resolve()
_STAGING_SCRIPTS_RESOLVED: Path = STAGING_SCRIPTS_DIR.resolve()
_STDLIB_MODULE_NAMES: FrozenSet[str] = frozenset(
    getattr(sys, "stdlib_module_names", ())
) | frozenset({"sys", "os", "builtins", "importlib"})
_PRESERVED_MODULE_PREFIXES: Tuple[str, ...] = (
    "pytest",
    "_pytest",
    "pluggy",
    "pydantic",
    "pydantic_core",
    "coverage",
    "_coverage",
)
_IMPORT_STATE_PKGS: Tuple[str, ...] = (
    "_internal",
    "scripts._internal",
    "scripts",
    "tests",
    "schemas",
    "scripts.schemas",
)


def safe_rmtree(path: Path, retries: int = 5, delay: float = 0.025) -> bool:
    """Rimuove ricorsivamente una directory delegando in lazy import a safe_rmtree condivisa."""
    from _internal.nk_common.nvme_base_cache import safe_rmtree as _shared_safe_rmtree

    _ = (retries, delay)
    return _shared_safe_rmtree(Path(path))


def _normalize_staged_rel(raw_path: str) -> str:
    """Normalizza un percorso relativo POSIX rimuovendo prefissi ./ e /."""
    clean = str(raw_path or "").strip().strip("\"'").replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    clean = clean.strip("/")
    return clean.lower() if os.name == "nt" else clean


def _load_staged_deleted_set(staging_dir: Optional[Path] = None) -> Set[str]:
    """Carica in modo fail-safe i percorsi eliminati da .staging/.deleted_files.json."""
    base_stg = staging_dir if staging_dir is not None else STAGING_ROOT
    manifest = base_stg / ".deleted_files.json"
    if not manifest.is_file():
        return set()
    try:
        raw = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return set()
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict) and isinstance(raw.get("deleted_files"), list):
        items = raw["deleted_files"]
    else:
        return set()
    return {
        norm for item in items if isinstance(item, str) and (norm := _normalize_staged_rel(item))
    }


_STAGED_DELETED_SET: Set[str] = _load_staged_deleted_set()


def _is_path_in_staged_deleted(rel_path: str) -> bool:
    """True se rel_path o una sua directory antenata figura in _STAGED_DELETED_SET."""
    norm_rel = _normalize_staged_rel(rel_path)
    if not norm_rel or not _STAGED_DELETED_SET:
        return False
    norm_low = norm_rel.lower()
    return any(
        norm_rel == d
        or norm_rel.startswith(f"{d}/")
        or norm_low == d.lower()
        or norm_low.startswith(f"{d.lower()}/")
        for d in _STAGED_DELETED_SET
    )


def _record_load_outcome(
    target_key: str,
    mod_name: str,
    mod: Any,
    pre_keys: Set[str],
    force_reload: bool,
) -> None:
    """Aggiorna cache globale o traccia alias force_reload per la pulizia di fine test."""
    if force_reload:
        _TRANSIENT_RELOAD_KEYS.add(mod_name)
        return
    _TRANSIENT_RELOAD_KEYS.discard(mod_name)
    _GLOBAL_MODULE_CACHE[target_key] = mod
    for loaded_name, loaded_obj in list(sys.modules.items()):
        if loaded_name not in pre_keys and loaded_obj is not None:
            _CACHED_DEP_IDS.add(id(loaded_obj))


def _is_real_workspace_module(mod_name: str, mod_obj: Any) -> bool:
    """True se il modulo risiede nei pacchetti scripts/ o .staging/scripts reali."""
    if mod_name in _TRANSIENT_RELOAD_KEYS:
        return False
    mod_file = getattr(mod_obj, "__file__", None)
    if not isinstance(mod_file, str) or not mod_file:
        return False
    try:
        mod_res = Path(mod_file).resolve()
    except OSError:
        return False
    return mod_res.is_relative_to(_SCRIPTS_RESOLVED) or mod_res.is_relative_to(
        _STAGING_SCRIPTS_RESOLVED
    )


def _resolve_staged_or_prod(rel_path: str) -> Path:
    """Risolve un percorso relativo dando priorita alla copia in .staging/."""
    staged = WORKSPACE_ROOT / ".staging" / rel_path
    if staged.exists() or _is_path_in_staged_deleted(rel_path):
        return staged
    return WORKSPACE_ROOT / rel_path


def load_script_by_relpath(mod_name: str, rel_script: str, *, force_reload: bool = False) -> Any:
    """Carica un modulo relativo al workspace con cache globale per path risolto."""
    target = _resolve_staged_or_prod(rel_script).resolve()
    target_key = str(target)
    dotted = rel_script[:-3].replace("/", ".") if rel_script.endswith(".py") else mod_name
    canonical = Path(rel_script).stem if rel_script.endswith(".py") else mod_name

    if not force_reload:
        cached = _GLOBAL_MODULE_CACHE.get(target_key)
        if cached is not None:
            sys.modules.setdefault(mod_name, cached)
            sys.modules.setdefault(canonical, cached)
            sys.modules.setdefault(dotted, cached)
            return cached
        for cand_key in (mod_name, canonical, dotted):
            existing = sys.modules.get(cand_key)
            if existing is not None:
                ex_file = getattr(existing, "__file__", None)
                if ex_file and Path(ex_file).resolve() == target:
                    _GLOBAL_MODULE_CACHE[target_key] = existing
                    sys.modules.setdefault(mod_name, existing)
                    sys.modules.setdefault(canonical, existing)
                    sys.modules.setdefault(dotted, existing)
                    return existing

    _install_staging_import_overlay()
    spec_name = canonical if not force_reload else mod_name
    spec = importlib.util.spec_from_file_location(spec_name, target_key)
    if spec is None or spec.loader is None:
        raise ImportError(f"Impossibile caricare il modulo {mod_name} da {target}")
    pre_load_keys = set(sys.modules.keys())
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    if not force_reload:
        sys.modules[canonical] = mod
        sys.modules[dotted] = mod
    spec.loader.exec_module(mod)
    _overlay_internal_packages()
    _record_load_outcome(target_key, mod_name, mod, pre_load_keys, force_reload)
    return mod


def load_nk_script_module(
    mod_name: str, rel_subpath: str = "scripts", *, force_reload: bool = False
) -> Any:
    """Carica e memorizza nella cache globale un modulo da .staging/ o produzione."""
    return load_script_by_relpath(
        mod_name, f"{rel_subpath}/{mod_name}.py", force_reload=force_reload
    )


def call_script_main(mod: Any, argv: List[str], monkeypatch: Any) -> int:
    """Invoca mod.main() con sys.argv simulato gestendo SystemExit in codice intero."""
    monkeypatch.setattr(sys, "argv", [f"{mod.__name__}.py", *argv])
    try:
        rc = mod.main()
        return int(rc or 0)
    except SystemExit as exc:
        if exc.code is None:
            return 0
        return int(exc.code) if isinstance(exc.code, int) else 1


def call_script_main_captured(
    mod: Any, argv: List[str], stdin_text: str = ""
) -> Tuple[int, str, str]:
    """Invoca mod.main(argv) o mod.main() in-process catturando stdout e stderr."""
    old_argv = list(sys.argv)
    old_stdin = sys.stdin
    old_stdout = sys.stdout
    old_stderr = sys.stderr
    buf_out = io.StringIO()
    buf_err = io.StringIO()
    sys.argv = [getattr(mod, "__file__", f"{mod.__name__}.py"), *argv]
    sys.stdin = io.StringIO(stdin_text)
    sys.stdout = buf_out
    sys.stderr = buf_err
    rc = 0
    try:
        try:
            ret = mod.main(argv)
        except TypeError:
            ret = mod.main()
        if isinstance(ret, int):
            rc = ret
    except SystemExit as exc:
        if exc.code is None:
            rc = 0
        else:
            rc = exc.code if isinstance(exc.code, int) else 1
    finally:
        sys.argv = old_argv
        sys.stdin = old_stdin
        sys.stdout = old_stdout
        sys.stderr = old_stderr
    return rc, buf_out.getvalue(), buf_err.getvalue()


def _is_preserved_sys_module(
    mod_name: str,
    mod_obj: Any,
    baseline_keys: Set[str],
    cached_ids: Set[int],
) -> bool:
    """True se il modulo in sys.modules va preservato dopo il singolo test."""
    if mod_name in baseline_keys:
        return True
    if mod_obj is not None and (id(mod_obj) in cached_ids or id(mod_obj) in _CACHED_DEP_IDS):
        return True
    top_pkg = mod_name.split(".", 1)[0]
    if top_pkg in _STDLIB_MODULE_NAMES or mod_name.startswith(_PRESERVED_MODULE_PREFIXES):
        return True
    if _is_real_workspace_module(mod_name, mod_obj):
        return True
    mod_file = getattr(mod_obj, "__file__", "") or ""
    return isinstance(mod_file, str) and mod_file.lower().endswith((".pyd", ".so", ".dll"))


@pytest.fixture(autouse=True)
def _isolate_transient_sys_modules():
    """Rimuove le chiavi transitorie aggiunte a sys.modules preservando cache, stdlib e pytest."""
    baseline_keys = set(sys.modules.keys())
    yield
    cached_ids = {id(m) for m in _GLOBAL_MODULE_CACHE.values() if m is not None}
    for mod_name in sys.modules.keys() - baseline_keys:
        if not _is_preserved_sys_module(
            mod_name, sys.modules.get(mod_name), baseline_keys, cached_ids
        ):
            sys.modules.pop(mod_name, None)


@pytest.fixture(autouse=True)
def _restore_import_state_after_test():
    """Salva e ripristina in-place sys.path, sys.meta_path e __path__ dei pacchetti canonici."""
    saved_sys_path = list(sys.path)
    saved_meta_path = list(sys.meta_path)
    saved_pkg_paths: List[Tuple[Any, List[str]]] = []
    for pkg_name in _IMPORT_STATE_PKGS:
        mod_obj = sys.modules.get(pkg_name)
        pkg_path = getattr(mod_obj, "__path__", None) if mod_obj is not None else None
        if pkg_path is not None:
            saved_pkg_paths.append((mod_obj, list(pkg_path)))
    try:
        yield
    finally:
        sys.path[:] = saved_sys_path
        sys.meta_path[:] = saved_meta_path
        for mod_obj, orig_path in saved_pkg_paths:
            cur_path = getattr(mod_obj, "__path__", None)
            if isinstance(cur_path, list):
                cur_path[:] = orig_path
            else:
                setattr(mod_obj, "__path__", list(orig_path))


def _is_fast_guard_active(request: pytest.FixtureRequest) -> bool:
    """Attiva la guardia 0-Subprocess / 0-Sleep su ogni test @pytest.mark.fast."""
    node = request.node
    return node.get_closest_marker("fast") is not None


@pytest.fixture(scope="session", autouse=True)
def _prewarm_platform_uname_cache() -> None:
    """
    Popola platform._uname_cache prima di [FAST-GUARD] evitando fallback WMI->subprocess su Py3.14.
    """
    import platform

    platform.uname()


@pytest.fixture(autouse=True)
def _fast_guard_no_subprocess_or_sleep(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
):
    """Impedisce sottoprocessi reali e sleep > 0.05s durante i test -m fast."""
    if not _is_fast_guard_active(request):
        yield
        return
    real_sleep = time.sleep

    def _forbidden_subprocess(*_args: Any, **_kwargs: Any) -> Any:
        pytest.fail(
            (
                "[FAST-GUARD] Real subprocess forbidden in @pytest.mark.fast; move test to "
                "@pytest.mark.integration."
            )
        )

    def _guarded_sleep(secs: float, *args: Any, **kwargs: Any) -> Any:
        if float(secs) > 0.05:
            pytest.fail(f"[FAST-GUARD] time.sleep({secs}) > 0.05s forbidden in @pytest.mark.fast")
        return real_sleep(secs, *args, **kwargs)

    for mod_obj, attr_name in (
        (subprocess, "Popen"),
        (subprocess, "run"),
        (subprocess, "call"),
        (subprocess, "check_call"),
        (subprocess, "check_output"),
        (os, "system"),
    ):
        monkeypatch.setattr(mod_obj, attr_name, _forbidden_subprocess)
    monkeypatch.setattr(time, "sleep", _guarded_sleep)
    yield


@pytest.fixture(scope="session")
def _nk_iso_session_root(tmp_path_factory: pytest.TempPathFactory):
    """Crea una radice temporanea di sessione per l'isolamento veloce per-test."""
    root = tmp_path_factory.mktemp("nk_iso")
    yield root
    safe_rmtree(root)


def _get_cached_nsg() -> Any:
    global _NSG_MOD
    if _NSG_MOD is None:
        from _internal.nk_common import nvme_storage_guards as nsg

        _NSG_MOD = nsg
    return _NSG_MOD


@pytest.fixture(autouse=True)
def _isolate_nk_parallel_dir(_nk_iso_session_root: Path, monkeypatch: pytest.MonkeyPatch):
    """Isola NK_PARALLEL_DIR, shell LOCALAPPDATA, ledger, cache, queue e chiavi HMAC per test."""
    nsg = _get_cached_nsg()
    base = _nk_iso_session_root / f"t{next(_NK_ISO_COUNTER)}"
    parallel_dir = base / "p"
    commit_train_dir = base / "ct"
    report_key_dir = base / "rs"
    local_appdata_dir = base / "la"
    hooks_tmp_dir = base / "nk_hooks"
    for d in (
        base,
        parallel_dir,
        commit_train_dir,
        report_key_dir,
        local_appdata_dir,
        hooks_tmp_dir,
    ):
        os.mkdir(d)
    orig_shell_fn = nsg._win32_shell_local_appdata
    orig_get_shell32 = nsg._get_shell32

    def _isolated_shell_local_appdata() -> Optional[Path]:
        return local_appdata_dir if nsg._get_shell32 is orig_get_shell32 else orig_shell_fn()

    monkeypatch.setattr(nsg, "_win32_shell_local_appdata", _isolated_shell_local_appdata)
    monkeypatch.setenv("NK_PARALLEL_DIR", str(parallel_dir))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_tmp_dir))
    monkeypatch.setenv("NK_MEMORY_BACKUP_DIR", str(base / "memory_backup"))
    monkeypatch.setenv("NK_FE_CACHE_DIR", str(base / "fe_cache"))
    monkeypatch.setenv("NK_COMMIT_TRAIN_DIR", str(commit_train_dir))
    monkeypatch.setenv(
        "NK_COMMIT_TRAIN_HMAC_KEY_PATH", str(commit_train_dir / "commit_train_hmac.key")
    )
    monkeypatch.setenv("NK_JOURNAL_V3_HMAC_KEY_PATH", str(commit_train_dir / "journal_v3_hmac.key"))
    monkeypatch.setenv("NK_TENSOR_RSI_HMAC_KEY_PATH", str(commit_train_dir / "tensor_rsi_hmac.key"))
    monkeypatch.setenv("NK_COMMAND_LEDGER_PATH", str(local_appdata_dir / "command_ledger.jsonl"))
    monkeypatch.setenv("NK_EVIDENCE_CACHE_DIR", str(local_appdata_dir / "evidence_cache"))
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(local_appdata_dir / "active_queue.json"))
    monkeypatch.setenv(
        "NK_SESSION_GRANT_HMAC_KEY_PATH", str(local_appdata_dir / "session_grant_hmac.key")
    )
    monkeypatch.setenv(
        "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(local_appdata_dir / "autonomous_queue.key")
    )
    monkeypatch.setenv("NK_HOLDOUT_HMAC_KEY_PATH", str(local_appdata_dir / "holdout.key"))
    monkeypatch.setenv(
        "NK_GOVERNANCE_NONCE_STORE_PATH", str(local_appdata_dir / "governance_nonces.json")
    )
    monkeypatch.setenv("NK_ROLLBACK_SNAPSHOTS_DIR", str(local_appdata_dir / "rollback_snapshots"))
    monkeypatch.setenv("NK_GIT_PUSH_LEDGER_PATH", str(local_appdata_dir / "git_push_ledger.json"))
    monkeypatch.setenv(
        "NK_REPORT_SIGNING_HMAC_KEY_PATH",
        str(report_key_dir / "report_signing_hmac.key"),
    )
    monkeypatch.delenv("NK_TEST_EX06_ROOT", raising=False)
    for ag_key in [k for k in os.environ if k.startswith("ANTIGRAVITY_")]:
        monkeypatch.delenv(ag_key, raising=False)
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    import tempfile

    sys_tmp = base / "sys_tmp"
    os.mkdir(sys_tmp)
    monkeypatch.setenv("TEMP", str(sys_tmp))
    monkeypatch.setenv("TMP", str(sys_tmp))
    monkeypatch.setenv("TMPDIR", str(sys_tmp))
    monkeypatch.setattr(tempfile, "tempdir", str(sys_tmp))
    yield parallel_dir


@pytest.fixture
def isolated_ex06_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Fixture opt-in per isolare NK_TEST_EX06_ROOT sotto tmp_path (mai autouse)."""
    ex06_dir = tmp_path / "ex06_root"
    ex06_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(ex06_dir))
    return ex06_dir


@pytest.fixture
def isolated_nk_env(tmp_path: Path, monkeypatch: Any) -> Path:
    """Isola NK_HOOKS_TEMP_DIR, TEMP e TMP sotto tmp_path senza inquinare la sandbox."""
    hooks_tmp = tmp_path / "nk_hooks_env"
    sys_tmp = tmp_path / "nk_sys_tmp"
    hooks_tmp.mkdir(parents=True, exist_ok=True)
    sys_tmp.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_tmp))
    monkeypatch.setenv("TEMP", str(sys_tmp))
    monkeypatch.setenv("TMP", str(sys_tmp))
    monkeypatch.setattr(tempfile, "tempdir", str(sys_tmp))
    return tmp_path


@pytest.fixture
def isolated_nk_ws_factory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., Tuple[Dict[str, str], Path, Path]]:
    """Fornisce una factory per creare ambienti NK isolati sotto tmp_path."""

    def _factory(
        subdir: str = "nk_ws_env",
        extra: Optional[Dict[str, str]] = None,
        *,
        apply_inproc: bool = False,
    ) -> Tuple[Dict[str, str], Path, Path]:
        base_dir = tmp_path / subdir if subdir else tmp_path
        hooks_tmp = base_dir / "hooks_tmp"
        sys_tmp = base_dir / "sys_tmp"
        hooks_tmp.mkdir(parents=True, exist_ok=True)
        sys_tmp.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["NK_HOOKS_TEMP_DIR"] = str(hooks_tmp)
        env["TEMP"] = str(sys_tmp)
        env["TMP"] = str(sys_tmp)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if extra:
            for key, val in extra.items():
                env[key] = val
        if apply_inproc:
            for key in ("NK_HOOKS_TEMP_DIR", "TEMP", "TMP"):
                monkeypatch.setenv(key, env[key])
            if extra:
                for key, val in extra.items():
                    monkeypatch.setenv(key, val)
            monkeypatch.setattr(tempfile, "tempdir", str(sys_tmp))
        return env, hooks_tmp, sys_tmp

    return _factory
