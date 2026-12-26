# [ROLE]: Filesystem confinement, sanitized env, package copier, C6 config, and ShadowSandbox.
"""Confinamento filesystem, ambiente sanitizzato, copia package, Browser C6 e ShadowSandbox."""

from __future__ import annotations

import os
import re
import shutil
import stat
import tempfile
import time
import uuid
import weakref
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from _internal.nk_common.isolated_test_runner import _is_reparse_entry
from _internal.nk_common.nvme_base_cache import unlink_cow_target

from _internal.dast_sandbox_runner import (
    DAST_MAX_OUTPUT_BYTES,
    _BLOCKED_ENV_KEYS,
    _BUILDER_STRIP_PATHS,
    _SENSITIVE_ENV_TOKENS,
    _facade_attr,
)


class SandboxConfig(BaseModel):
    """Opzioni di configurazione per l'esecuzione nella Shadow Sandbox."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    timeout_sec: float = Field(default=10.0, gt=0.0, le=300.0)
    poll_interval_sec: float = Field(default=0.025, gt=0.0, le=0.5)
    max_memory_mb: float = Field(default=512.0, gt=0.0)
    env_vars: Dict[str, str] = Field(default_factory=dict)
    trace_coverage: bool = Field(default=True)
    profile: str = Field(default="builder")


class CoverageTraceItem(BaseModel):
    """Singolo elemento di tracciamento dell'esecuzione per riga di codice."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    file_name: str
    line_number: int = Field(ge=1)
    execution_count: int = Field(ge=1)

    @property
    def statement_id(self) -> str:
        """Restituisce l'identificatore canonico nel formato file:riga."""
        return f"{self.file_name}:{self.line_number}"


class SandboxTelemetryReport(BaseModel):
    """Rapporto telemetrico deterministico per l'esecuzione DAST."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    sandbox_id: str
    sandbox_dir: str
    command: List[str]
    exit_code: int
    duration_sec: float = Field(ge=0.0)
    peak_memory_bytes: int = Field(ge=0)
    timed_out: bool
    memory_exceeded: bool
    stdout: str
    stderr: str
    executed_statements: List[str] = Field(default_factory=list)
    statement_traces: List[CoverageTraceItem] = Field(default_factory=list)
    success: bool


_SANDBOX_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
_SKIP_TREE_DIRS = frozenset(
    {
        "__pycache__",
        ".git",
        ".venv",
        "venv",
        "node_modules",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".staging",
        ".wal",
    }
)


def _truncate_utf8_bytes(raw: bytes | str, max_bytes: int = DAST_MAX_OUTPUT_BYTES) -> str:
    """Tronca stdout/stderr agli ultimi max_bytes UTF-8 validi senza superare il limite."""
    limit = max(0, int(max_bytes))
    if limit == 0:
        return ""
    data = raw.encode("utf-8", errors="replace") if isinstance(raw, str) else bytes(raw)
    if len(data) <= limit:
        return data.decode("utf-8", errors="replace")
    tail = data[-limit:]
    idx = 0
    while idx < len(tail) and idx < 3 and (tail[idx] & 0xC0) == 0x80:
        idx += 1
    text = tail[idx:].decode("utf-8", errors="replace")
    while len(text.encode("utf-8")) > limit and text:
        text = text[1:]
    return text


def _validate_sandbox_id(sandbox_id: Optional[str]) -> str:
    """Valida il formato sicuro di sandbox_id prevenendo path traversal."""
    if sandbox_id is None:
        return f"nk_sandbox_{uuid.uuid4().hex}"
    if not isinstance(sandbox_id, str) or not _SANDBOX_ID_RE.fullmatch(sandbox_id):
        raise ValueError(
            f"sandbox_id non valido (attesi 1..80 caratteri [a-zA-Z0-9_-]): {sandbox_id!r}"
        )
    return sandbox_id


def _assert_sandbox_dir_confined(
    base_temp_dir: Path,
    sandbox_dir: Path,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Path:
    """Verifica che sandbox_dir resti strettamente confinato sotto base_temp_dir."""
    is_rep = reparse_check or _is_reparse_entry
    base_resolved = base_temp_dir.resolve()
    if is_rep(sandbox_dir):
        raise ValueError(f"Symlink o junction sandbox_dir non consentito: {sandbox_dir}")
    sb_resolved = sandbox_dir.resolve()
    if sb_resolved == base_resolved or not sb_resolved.is_relative_to(base_resolved):
        raise ValueError(
            f"Confinamento sandbox_dir violato: {sb_resolved} fuori da {base_resolved}"
        )
    return sb_resolved


def _assert_reparse_confined(
    curr: Path,
    sandbox_root: Path,
    rel_path: Path | str,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> None:
    """Verifica che un eventuale symlink/reparse point resti confinato o blocca junction."""
    if not (reparse_check or _is_reparse_entry)(curr):
        return
    resolved_target = curr.resolve()
    if not resolved_target.is_relative_to(sandbox_root) or not curr.is_symlink():
        raise ValueError(f"Symlink esterno o junction vietato nella sandbox: {rel_path!r}")


def _resolve_confined_sandbox_path(
    sandbox_dir: Path,
    rel_path: Path | str,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Path:
    """Risolve e confina un percorso relativo dentro sandbox_dir bloccando '..' e symlink/junction
    esterni.
    """
    raw_str = str(rel_path).strip()
    if not raw_str or "\x00" in raw_str:
        raise ValueError(f"Percorso sandbox vuoto o non valido: {rel_path!r}")
    rel_obj = Path(raw_str)
    has_win_drive = len(raw_str) >= 2 and raw_str[0].isalpha() and raw_str[1] == ":"
    if (
        rel_obj.is_absolute()
        or rel_obj.drive
        or rel_obj.root
        or has_win_drive
        or ":" in raw_str
        or raw_str.startswith(("\\\\", "//"))
    ):
        raise ValueError(f"Percorso assoluto vietato nella sandbox: {rel_path!r}")
    norm_segments = [seg for seg in raw_str.replace("\\", "/").split("/") if seg]
    if ".." in norm_segments or ".." in rel_obj.parts:
        raise ValueError(f"Path traversal '..' vietato nella sandbox: {rel_path!r}")

    sandbox_root = sandbox_dir.resolve()
    curr = sandbox_dir
    for part in rel_obj.parts:
        curr = curr / part
        _assert_reparse_confined(curr, sandbox_root, rel_path, reparse_check=reparse_check)

    target = (sandbox_dir / rel_obj).resolve()
    if not target.is_relative_to(sandbox_root) or target == sandbox_root:
        raise ValueError(f"Confinamento sandbox violato per: {rel_path!r}")
    return target


def _handle_remove_readonly(func: Any, path: str, _exc_info: Any) -> None:
    """Rimuove readonly e propaga eventuali errori così rmtree retries restano attivi."""
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    func(path)


def _strip_builder_holdouts_from_sandbox(sandbox_dir: Path) -> List[str]:
    """Rimuove dalla sandbox i file e le cartelle riservate all'oracolo in profilo builder."""
    shutil_mod = _facade_attr("shutil", shutil)
    removed: List[str] = []
    for rel_p in _BUILDER_STRIP_PATHS:
        cand = sandbox_dir / rel_p
        if cand.is_dir():
            shutil_mod.rmtree(cand, onerror=_handle_remove_readonly)
            removed.append(rel_p)
        elif cand.exists():
            unlink_cow_target(cand)
            removed.append(rel_p)
    return removed


def _is_sensitive_or_blocked_env_key(key: str) -> bool:
    """Verifica se una chiave ambiente viola i token sensibili o il blocco governance."""
    k_up = str(key).upper()
    return (
        k_up in _BLOCKED_ENV_KEYS
        or k_up.startswith("ANTIGRAVITY_")
        or any(tok in k_up for tok in _SENSITIVE_ENV_TOKENS)
    )


def _build_sanitized_sandbox_env(extra_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Filtra os.environ ed extra_env escludendo segreti e override e forza bytecode zero."""
    sanitized: Dict[str, str] = {}
    for k, v in os.environ.items():
        if _is_sensitive_or_blocked_env_key(k):
            continue
        sanitized[k] = v
    if extra_env:
        for k, v in extra_env.items():
            if _is_sensitive_or_blocked_env_key(k):
                continue
            sanitized[k] = v
    sanitized["PYTHONUNBUFFERED"] = "1"
    sanitized["PYTHONDONTWRITEBYTECODE"] = "1"
    return sanitized


def _cleanup_sandbox_dir_finalizer(
    base_temp_dir: Path,
    sandbox_dir: Path,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> None:
    """Finalizer weakref per pulire la directory sandbox residua su GC o uscita processo."""
    try:
        _assert_sandbox_dir_confined(base_temp_dir, sandbox_dir, reparse_check=reparse_check)
        if sandbox_dir.exists():
            shutil.rmtree(sandbox_dir, onerror=_handle_remove_readonly)
    except (OSError, ValueError) as exc:
        os.write(2, f"[DAST_SB_CLEANUP_WARN] {exc}\n".encode("utf-8", errors="replace"))


class ShadowSandbox:
    """Gestisce una cartella temporanea isolata dentro tempfile.gettempdir()."""

    def __init__(
        self,
        sandbox_id: Optional[str] = None,
        *,
        reparse_check: Optional[Callable[[Path], bool]] = None,
    ) -> None:
        self.sandbox_id = _validate_sandbox_id(sandbox_id)
        self._reparse_check = reparse_check
        self.base_temp_dir = Path(tempfile.gettempdir())
        self.sandbox_dir = self.base_temp_dir / self.sandbox_id
        _assert_sandbox_dir_confined(
            self.base_temp_dir, self.sandbox_dir, reparse_check=reparse_check
        )
        self._is_active = False
        self._finalizer: Optional[weakref.finalize] = None

    def create(self) -> Path:
        """Crea la cartella isolata della sandbox su disco con finalizer weakref."""
        _assert_sandbox_dir_confined(
            self.base_temp_dir, self.sandbox_dir, reparse_check=self._reparse_check
        )
        self.sandbox_dir.mkdir(parents=True, exist_ok=True)
        self._is_active = True
        if self._finalizer is None or not self._finalizer.alive:
            self._finalizer = weakref.finalize(
                self,
                _cleanup_sandbox_dir_finalizer,
                self.base_temp_dir,
                self.sandbox_dir,
                self._reparse_check,
            )
        return self.sandbox_dir

    def write_file(
        self,
        rel_path: str,
        content: str | bytes,
        encoding: str = "utf-8",
    ) -> Path:
        """Scrive un file confinato nella sandbox bloccando traversal e symlink esterni."""
        if not self._is_active:
            self.create()

        target_path = _resolve_confined_sandbox_path(
            self.sandbox_dir, rel_path, reparse_check=self._reparse_check
        )
        target_path.parent.mkdir(parents=True, exist_ok=True)

        if isinstance(content, bytes):
            target_path.write_bytes(content)
        else:
            target_path.write_text(content, encoding=encoding)

        return target_path

    def copy_file(self, src_path: Path | str, dst_rel_path: str = "") -> Path:
        """Copia un file sorgente dentro la sandbox verificando il confinamento."""
        if not self._is_active:
            self.create()

        src = Path(src_path)
        if not src.exists():
            raise FileNotFoundError(f"Source file not found: {src}")

        if dst_rel_path:
            if dst_rel_path.endswith(("/", "\\")):
                clean_dst_dir = dst_rel_path.rstrip("/\\")
                dst_dir = _resolve_confined_sandbox_path(
                    self.sandbox_dir, clean_dst_dir, reparse_check=self._reparse_check
                )
                dst_dir.mkdir(parents=True, exist_ok=True)
                dst = _resolve_confined_sandbox_path(
                    self.sandbox_dir,
                    f"{clean_dst_dir}/{src.name}",
                    reparse_check=self._reparse_check,
                )
            else:
                cand = _resolve_confined_sandbox_path(
                    self.sandbox_dir, dst_rel_path, reparse_check=self._reparse_check
                )
                if cand.is_dir():
                    dst = _resolve_confined_sandbox_path(
                        self.sandbox_dir,
                        f"{dst_rel_path}/{src.name}",
                        reparse_check=self._reparse_check,
                    )
                else:
                    cand.parent.mkdir(parents=True, exist_ok=True)
                    dst = cand
        else:
            dst = _resolve_confined_sandbox_path(
                self.sandbox_dir, src.name, reparse_check=self._reparse_check
            )

        shutil.copy2(src, dst)
        return dst

    def cleanup(self) -> None:
        """Rimuove la cartella temporanea dopo controllo confinamento gestendo lock Windows."""
        if self._finalizer is not None:
            self._finalizer.detach()
            self._finalizer = None
        _assert_sandbox_dir_confined(
            self.base_temp_dir, self.sandbox_dir, reparse_check=self._reparse_check
        )
        if not self.sandbox_dir.exists():
            self._is_active = False
            return

        shutil_mod = _facade_attr("shutil", shutil)
        time_mod = _facade_attr("time", time)
        for attempt in range(5):
            try:
                shutil_mod.rmtree(self.sandbox_dir, onerror=_handle_remove_readonly)
                break
            except Exception:
                time_mod.sleep(0.05 * (attempt + 1))

        self._is_active = False

    def __enter__(self) -> ShadowSandbox:
        self.create()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.cleanup()

    async def __aenter__(self) -> ShadowSandbox:
        self.create()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.cleanup()


def _is_sandbox_cycle_dir(
    cand: Path, sb_res: Optional[Path] = None, temp_res: Optional[Path] = None
) -> bool:
    """Esclude directory sandbox, TEMP di sistema o antenati/discendenti ciclici."""
    if cand.name.startswith("nk_sandbox_"):
        return True
    t_res = temp_res if temp_res is not None else Path(tempfile.gettempdir()).resolve()
    try:
        d_res = cand.resolve()
    except OSError:
        return True
    if d_res == t_res:
        return True
    if sb_res is None:
        return False
    return d_res == sb_res or d_res in sb_res.parents or sb_res in d_res.parents


def _copy_tree_to_sandbox(
    sb: ShadowSandbox,
    src_dir: Path,
    dst_rel_dir: str,
    overwrite: bool = True,
    max_files: int = 2000,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> int:
    """Copia un albero package dentro la sandbox saltando cache e reparse point esterni."""
    is_rep = reparse_check or getattr(sb, "_reparse_check", None) or _is_reparse_entry
    src_resolved, sb_res, temp_res = (
        src_dir.resolve(),
        sb.sandbox_dir.resolve(),
        Path(tempfile.gettempdir()).resolve(),
    )
    if _is_sandbox_cycle_dir(src_resolved, sb_res, temp_res):
        return 0
    copied = 0
    for walk_root, dirs, files in os.walk(src_resolved, followlinks=False):
        root_p = Path(walk_root)
        dirs[:] = [
            d
            for d in sorted(dirs)
            if d not in _SKIP_TREE_DIRS
            and not is_rep(root_p / d)
            and not _is_sandbox_cycle_dir(root_p / d, sb_res, temp_res)
        ]
        rel_dir = root_p.relative_to(src_resolved)
        for fname in sorted(files):
            if fname.endswith((".pyc", ".pyo")):
                continue
            fpath = root_p / fname
            if is_rep(fpath) or not fpath.is_file():
                continue
            dst = _resolve_confined_sandbox_path(
                sb.sandbox_dir,
                (Path(dst_rel_dir) / rel_dir / fname).as_posix(),
                reparse_check=is_rep,
            )
            if not overwrite and dst.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fpath, dst)
            copied += 1
            if copied >= max_files:
                return copied
    return copied


def _find_enclosing_package_root(script_dir: Path) -> Optional[Path]:
    """Risale le directory con __init__.py per individuare la radice del pacchetto Python."""
    pkg_root: Optional[Path] = None
    cur = script_dir.resolve()
    temp_root = Path(tempfile.gettempdir()).resolve()
    while cur != cur.parent and cur != temp_root and (cur / "__init__.py").is_file():
        pkg_root = cur
        cur = cur.parent
    return pkg_root


def _should_copy_child_pkg(
    sub: Path,
    sb_res: Optional[Path] = None,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> bool:
    """Determina se una sottodirectory contiene un pacchetto Python o moduli importabili."""
    is_rep = reparse_check or _is_reparse_entry
    if not sub.is_dir() or sub.name.startswith(".") or sub.name in _SKIP_TREE_DIRS:
        return False
    if (
        sub.name in ("tests", "nk_tracking", "data")
        or is_rep(sub)
        or _is_sandbox_cycle_dir(sub, sb_res)
    ):
        return False
    if (sub / "nk_tracking").exists() or (sub / ".staging").exists():
        return False
    if (sub / "__init__.py").is_file() or sub.name in (
        "_internal",
        "schemas",
        "scripts",
        "src",
        "src_app",
        "app",
    ):
        return True
    return any(True for _ in sub.rglob("*.py"))


def _copy_flat_script_siblings(
    sb: ShadowSandbox,
    script_dir: Path,
    script_res: Path,
    overwrite: bool,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> None:
    """Copia fino a 50 moduli Python fratelli non reparse dalla directory dello script."""
    is_rep = reparse_check or getattr(sb, "_reparse_check", None) or _is_reparse_entry
    sibling_py = [
        p
        for p in sorted(script_dir.glob("*.py"))
        if p.is_file() and p.resolve() != script_res and not is_rep(p)
    ]
    if len(sibling_py) > 50:
        return
    for sib in sibling_py:
        sib_dst = _resolve_confined_sandbox_path(sb.sandbox_dir, sib.name, reparse_check=is_rep)
        if overwrite or not sib_dst.exists():
            sb.copy_file(sib)


def copy_script_package_context(
    sb: ShadowSandbox,
    src_script: Path,
    overwrite: bool = True,
    *,
    reparse_check: Optional[Callable[[Path], bool]] = None,
) -> Tuple[str, List[str]]:
    """
    Copia uno script con l'intero albero package nella sandbox e restituisce (rel_entry, py_roots).
    """
    is_rep = reparse_check or getattr(sb, "_reparse_check", None)
    script_res = src_script.resolve()
    script_dir, sb_res, temp_res = (
        script_res.parent,
        sb.sandbox_dir.resolve(),
        Path(tempfile.gettempdir()).resolve(),
    )
    pkg_root = _find_enclosing_package_root(script_dir)
    if pkg_root is not None and not _is_sandbox_cycle_dir(pkg_root, sb_res, temp_res):
        _copy_tree_to_sandbox(
            sb, pkg_root, pkg_root.name, overwrite=overwrite, reparse_check=is_rep
        )
        target_rel = script_res.relative_to(pkg_root.parent).as_posix()
        return target_rel, [str(sb.sandbox_dir), str((sb.sandbox_dir / target_rel).parent)]

    target_dst = _resolve_confined_sandbox_path(
        sb.sandbox_dir, script_res.name, reparse_check=is_rep
    )
    if overwrite or not target_dst.exists():
        sb.copy_file(script_res)
    if script_dir != temp_res:
        _copy_flat_script_siblings(sb, script_dir, script_res, overwrite, reparse_check=is_rep)
        for sub in sorted(script_dir.iterdir()):
            if _should_copy_child_pkg(sub, sb_res, reparse_check=is_rep):
                _copy_tree_to_sandbox(sb, sub, sub.name, overwrite=overwrite, reparse_check=is_rep)
    return script_res.name, [str(sb.sandbox_dir)]


def _assert_interactive_e2e_triple_lock(
    *, conv_id: str = "", grant: Any = None, port_lease_ok: bool = False
) -> None:
    if os.environ.get("NK_E2E_INTERACTIVE_OPTIN", "").strip().lower() not in ("1", "true", "yes"):
        return
    clean_cid = str(conv_id or "").strip()
    is_human_grant = (
        isinstance(grant, Mapping)
        and grant.get("valid") is True
        and str(grant.get("allowed_tier") or "") in ("TIER_C", "TIER_ALL")
        and grant.get("auto_granted") is not True
        and (not grant.get("conv_id") or str(grant.get("conv_id")) == clean_cid)
    )
    if not (clean_cid and port_lease_ok is True and is_human_grant):
        raise PermissionError(
            (
                "NK_E2E_INTERACTIVE_OPTIN_DENIED: richiede triple-lock (env + grant umano "
                "non-auto + lease porta conv_id)."
            )
        )


_FALLBACK_FORBIDDEN_PORTS = frozenset(
    {
        5387,
        9222,
        9223,
        9229,
        9230,
        5432,
        3306,
        33060,
        6379,
        27017,
        1433,
        1521,
        5984,
        9200,
        9300,
        2375,
        2376,
        6443,
        11211,
        5672,
    }
)


def _get_forbidden_loopback_ports() -> frozenset[int]:
    try:
        from _internal.nk_hook_gate.browser_loopback_state import FORBIDDEN_LOOPBACK_PORTS

        return FORBIDDEN_LOOPBACK_PORTS
    except ImportError:
        return _FALLBACK_FORBIDDEN_PORTS


def _is_valid_c6_port(leased_port: Any) -> bool:
    return (
        not isinstance(leased_port, bool)
        and isinstance(leased_port, int)
        and 1024 <= leased_port <= 65535
        and leased_port not in _get_forbidden_loopback_ports()
    )


def build_playwright_c6_launch_config(
    leased_port: int,
    *,
    conv_id: str = "",
    grant: Optional[Mapping[str, Any]] = None,
    port_lease_ok: bool = False,
) -> Dict[str, Any]:
    """
    Restituisce configurazione Playwright C6 con block ServiceWorker, loopback pinning e triple-lock
    opt-in.
    """
    _assert_interactive_e2e_triple_lock(conv_id=conv_id, grant=grant, port_lease_ok=port_lease_ok)
    if not _is_valid_c6_port(leased_port):
        raise ValueError(f"leased_port Playwright non valido o proibito: {leased_port!r}")
    return {
        "service_workers": "block",
        "chromium_args": ["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
        "allowed_origin": f"http://127.0.0.1:{leased_port}",
        "allowed_ws_origin": f"ws://127.0.0.1:{leased_port}",
    }


def _is_loopback_port_match(parsed: Any, leased_port: int) -> bool:
    try:
        return (parsed.hostname or "") == "127.0.0.1" and parsed.port == leased_port
    except ValueError:
        return False


def is_loopback_pinned_url(url: str, leased_port: int) -> bool:
    """True SOLO per URL http/ws confinati su 127.0.0.1:<leased_port> senza userinfo/@."""
    if not _is_valid_c6_port(leased_port):
        return False
    try:
        parsed = urlsplit(str(url or "").strip())
    except ValueError:
        return False
    if (
        parsed.scheme.lower() not in ("http", "ws")
        or "@" in parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
    ):
        return False
    return _is_loopback_port_match(parsed, leased_port)


def _handle_c6_http_route(route: Any, leased_port: int) -> None:
    req = getattr(route, "request", None)
    url = getattr(req, "url", "") if req is not None else ""
    route.continue_() if is_loopback_pinned_url(str(url), leased_port) else route.abort(
        "blockedbyclient"
    )


def _handle_c6_ws_route(ws: Any, leased_port: int) -> None:
    url = getattr(ws, "url", "")
    if is_loopback_pinned_url(str(url), leased_port):
        if callable(conn := getattr(ws, "connect_to_server", None)):
            conn()
    elif callable(close_fn := getattr(ws, "close", None)):
        close_fn()


def configure_playwright_c6_context(
    context: Any,
    leased_port: int,
    *,
    conv_id: str = "",
    grant: Optional[Mapping[str, Any]] = None,
    port_lease_ok: bool = False,
) -> Dict[str, Any]:
    """Applica route HTTP e WebSocket pinning su 127.0.0.1:<leased_port> per browser C6."""
    cfg = build_playwright_c6_launch_config(
        leased_port,
        conv_id=conv_id,
        grant=grant,
        port_lease_ok=port_lease_ok,
    )
    context.route("**/*", lambda route: _handle_c6_http_route(route, leased_port))
    context.route_web_socket("**/*", lambda ws: _handle_c6_ws_route(ws, leased_port))
    return cfg


__all__ = [
    "CoverageTraceItem",
    "SandboxConfig",
    "SandboxTelemetryReport",
    "ShadowSandbox",
    "build_playwright_c6_launch_config",
    "configure_playwright_c6_context",
    "copy_script_package_context",
    "is_loopback_pinned_url",
]
