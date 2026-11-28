# -*- coding: utf-8 -*-
"""Helper SQLite WAL e path NVMe per deterministic_api_cache."""

from __future__ import annotations

import atexit
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from _internal.nk_common.nvme_storage_guards import (
    ensure_nvme_local_dir,
    is_cloud_mount_path,
)
from _internal.nk_common.win32_mutex import repo_path_hash12

_SAFE_SCOPE_RE = re.compile(r"[^A-Za-z0-9_-]+")
SQLITE_MAX_RETRIES: int = 5
SQLITE_BASE_DELAY_SEC: float = 0.025


def _resolve_scoped_db_path(
    db_path: Optional[Path], scope: Optional[str]
) -> Optional[Path]:
    """Risolve il percorso DB isolato per scope in %TEMP%/nk_cache quando db_path e None."""
    if db_path is not None or not scope:
        return db_path
    safe_scope = _SAFE_SCOPE_RE.sub("_", str(scope).strip()).strip("_-")
    if not safe_scope:
        return None
    return Path(tempfile.gettempdir()) / "nk_cache" / f"{safe_scope}_deterministic_api_cache.db"


def resolve_cache_db_path(db_path: Optional[Path]) -> Path:
    """Risolve db_path su NVMe locale evitando mount cloud Drive FS."""
    if db_path is None:
        cache_dir = Path(tempfile.gettempdir()) / "nk_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        return cache_dir / "deterministic_api_cache.db"
    cand = Path(db_path)
    if is_cloud_mount_path(cand):
        safe_dir = ensure_nvme_local_dir(cand.parent, f"api_cache_{repo_path_hash12(cand)}")
        return safe_dir / cand.name
    cand.parent.mkdir(parents=True, exist_ok=True)
    return cand


def _unregister_atexit_close(close_fn: Any) -> None:
    """Deregistra in sicurezza la callback atexit evitando accumulo di riferimenti."""
    try:
        atexit.unregister(close_fn)
    except Exception as exc:
        sys.stderr.write(f"[NK_WARN] atexit unregister skipped: {exc}\n")


def open_wal_sqlite_connection(
    db_path: Path,
    max_retries: int = SQLITE_MAX_RETRIES,
    base_delay_sec: float = SQLITE_BASE_DELAY_SEC,
) -> sqlite3.Connection:
    """Apre una connessione SQLite persistente configurata in modalita WAL con retry."""
    conn = sqlite3.connect(str(db_path), timeout=10.0, check_same_thread=False)
    try:
        conn.execute("PRAGMA busy_timeout = 10000;")
        for attempt in range(max_retries):
            try:
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA synchronous = NORMAL;")
                conn.execute("PRAGMA wal_autocheckpoint = 1000;")
                break
            except sqlite3.OperationalError:
                if attempt + 1 >= max_retries:
                    raise
                time.sleep(base_delay_sec * (attempt + 1))
    except Exception:
        conn.close()
        raise
    return conn


def init_api_cache_schema(conn: sqlite3.Connection) -> None:
    """Inizializza tabella e indice api_cache su connessione SQLite aperta."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS api_cache (
            request_hash TEXT PRIMARY KEY,
            endpoint TEXT NOT NULL,
            method TEXT NOT NULL,
            status_code INTEGER NOT NULL,
            response_body TEXT NOT NULL,
            response_headers TEXT,
            created_at REAL NOT NULL,
            hit_count INTEGER DEFAULT 1
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_endpoint ON api_cache(endpoint);")


def close_wal_connection(conn: Optional[sqlite3.Connection]) -> None:
    """Esegue checkpoint WAL TRUNCATE e chiude la connessione SQLite in sicurezza."""
    if conn is None:
        return
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    except sqlite3.Error as exc:
        sys.stderr.write(f"[NK_WARN] wal_checkpoint skipped: {exc}\n")
    finally:
        try:
            conn.close()
        except sqlite3.Error as exc:
            sys.stderr.write(f"[NK_WARN] sqlite close skipped: {exc}\n")
