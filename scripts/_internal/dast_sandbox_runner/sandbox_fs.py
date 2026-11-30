"""Confinamento filesystem, ambiente sanitizzato e classe ShadowSandbox."""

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
from typing import Any, Dict, List, Optional

from _internal.nk_common.isolated_test_runner import _is_reparse_entry

from .constants import (
    DAST_MAX_OUTPUT_BYTES,
    _BLOCKED_ENV_KEYS,
    _BUILDER_STRIP_PATHS,
    _SENSITIVE_ENV_TOKENS,
    _facade_attr,
)
from .sandbox_fs_tree import (  # noqa: F401
    _SKIP_TREE_DIRS,
    _copy_flat_script_siblings,
    _copy_tree_to_sandbox,
    _find_enclosing_package_root,
    _is_sandbox_cycle_dir,
    _should_copy_child_pkg,
    copy_script_package_context,
)

_SANDBOX_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")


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


def _assert_sandbox_dir_confined(base_temp_dir: Path, sandbox_dir: Path) -> Path:
    """Verifica che sandbox_dir resti strettamente confinato sotto base_temp_dir."""
    base_resolved = base_temp_dir.resolve()
    if _is_reparse_entry(sandbox_dir):
        raise ValueError(f"Symlink o junction sandbox_dir non consentito: {sandbox_dir}")
    sb_resolved = sandbox_dir.resolve()
    if sb_resolved == base_resolved or not sb_resolved.is_relative_to(base_resolved):
        raise ValueError(
            f"Confinamento sandbox_dir violato: {sb_resolved} fuori da {base_resolved}"
        )
    return sb_resolved


def _assert_reparse_confined(curr: Path, sandbox_root: Path, rel_path: Path | str) -> None:
    """Verifica che un eventuale symlink/reparse point resti confinato o blocca junction."""
    if not _is_reparse_entry(curr):
        return
    resolved_target = curr.resolve()
    if not resolved_target.is_relative_to(sandbox_root) or not curr.is_symlink():
        raise ValueError(
            f"Symlink esterno o junction vietato nella sandbox: {rel_path!r}"
        )


def _resolve_confined_sandbox_path(sandbox_dir: Path, rel_path: Path | str) -> Path:
    """Risolve e confina un percorso relativo dentro sandbox_dir bloccando '..' e symlink/junction esterni."""
    raw_str = str(rel_path).strip()
    if not raw_str or "\x00" in raw_str:
        raise ValueError(f"Percorso sandbox vuoto o non valido: {rel_path!r}")
    rel_obj = Path(raw_str)
    has_win_drive = len(raw_str) >= 2 and raw_str[0].isalpha() and raw_str[1] == ":"
    if rel_obj.is_absolute() or rel_obj.drive or rel_obj.root or has_win_drive or ":" in raw_str or raw_str.startswith(("\\\\", "//")):
        raise ValueError(f"Percorso assoluto vietato nella sandbox: {rel_path!r}")
    norm_segments = [seg for seg in raw_str.replace("\\", "/").split("/") if seg]
    if ".." in norm_segments or ".." in rel_obj.parts:
        raise ValueError(f"Path traversal '..' vietato nella sandbox: {rel_path!r}")

    sandbox_root = sandbox_dir.resolve()
    curr = sandbox_dir
    for part in rel_obj.parts:
        curr = curr / part
        _assert_reparse_confined(curr, sandbox_root, rel_path)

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
            cand.unlink(missing_ok=True)
            removed.append(rel_p)
    return removed


def _is_sensitive_or_blocked_env_key(key: str) -> bool:
    """Verifica se una chiave ambiente viola i token sensibili o il blocco governance."""
    k_up = str(key).upper()
    return k_up in _BLOCKED_ENV_KEYS or any(tok in k_up for tok in _SENSITIVE_ENV_TOKENS)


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


def _cleanup_sandbox_dir_finalizer(base_temp_dir: Path, sandbox_dir: Path) -> None:
    """Finalizer weakref per pulire la directory sandbox residua su GC o uscita processo."""
    try:
        _assert_sandbox_dir_confined(base_temp_dir, sandbox_dir)
        if sandbox_dir.exists():
            shutil.rmtree(sandbox_dir, onerror=_handle_remove_readonly)
    except (OSError, ValueError) as exc:
        os.write(2, f"[DAST_SB_CLEANUP_WARN] {exc}\n".encode("utf-8", errors="replace"))


class ShadowSandbox:
    """Gestisce una cartella temporanea isolata dentro tempfile.gettempdir()."""

    def __init__(self, sandbox_id: Optional[str] = None) -> None:
        self.sandbox_id = _validate_sandbox_id(sandbox_id)
        self.base_temp_dir = Path(tempfile.gettempdir())
        self.sandbox_dir = self.base_temp_dir / self.sandbox_id
        _assert_sandbox_dir_confined(self.base_temp_dir, self.sandbox_dir)
        self._is_active = False
        self._finalizer: Optional[weakref.finalize] = None

    def create(self) -> Path:
        """Crea la cartella isolata della sandbox su disco con finalizer weakref."""
        _assert_sandbox_dir_confined(self.base_temp_dir, self.sandbox_dir)
        self.sandbox_dir.mkdir(parents=True, exist_ok=True)
        self._is_active = True
        if self._finalizer is None or not self._finalizer.alive:
            self._finalizer = weakref.finalize(
                self, _cleanup_sandbox_dir_finalizer, self.base_temp_dir, self.sandbox_dir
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

        target_path = _resolve_confined_sandbox_path(self.sandbox_dir, rel_path)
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
                dst_dir = _resolve_confined_sandbox_path(
                    self.sandbox_dir, dst_rel_path.rstrip("/\\")
                )
                dst_dir.mkdir(parents=True, exist_ok=True)
                dst = _resolve_confined_sandbox_path(
                    self.sandbox_dir, f"{dst_rel_path.rstrip('/\\')}/{src.name}"
                )
            else:
                cand = _resolve_confined_sandbox_path(self.sandbox_dir, dst_rel_path)
                if cand.is_dir():
                    dst = _resolve_confined_sandbox_path(
                        self.sandbox_dir, f"{dst_rel_path}/{src.name}"
                    )
                else:
                    cand.parent.mkdir(parents=True, exist_ok=True)
                    dst = cand
        else:
            dst = _resolve_confined_sandbox_path(self.sandbox_dir, src.name)

        shutil.copy2(src, dst)
        return dst

    def cleanup(self) -> None:
        """Rimuove la cartella temporanea dopo controllo confinamento gestendo lock Windows."""
        if self._finalizer is not None:
            self._finalizer.detach()
            self._finalizer = None
        _assert_sandbox_dir_confined(self.base_temp_dir, self.sandbox_dir)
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
