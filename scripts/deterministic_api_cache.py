#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cache locale deterministica Tier-0 in SQLite WAL per NK Hub Generation 1.0.0-Generation.
Mantiene una connessione persistente per istanza per evitare il churn dei file WAL.
"""

from __future__ import annotations

import argparse
import atexit
from contextlib import contextmanager
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Tuple

_scripts_dir = Path(__file__).resolve().parent
_workspace_root = (
    _scripts_dir.parent.parent
    if _scripts_dir.parent.name == ".staging"
    else _scripts_dir.parent
)
if _scripts_dir.name == ".staging":
    _workspace_root = _scripts_dir.parent
if str(_workspace_root) not in sys.path:
    sys.path.insert(0, str(_workspace_root))
if str(_scripts_dir) not in sys.path:
    sys.path.insert(0, str(_scripts_dir))

try:
    from platform_runner import reconfigure_streams
except ImportError:
    from scripts.platform_runner import reconfigure_streams

from _internal.nk_common.nvme_storage_guards import (
    ensure_nvme_local_dir,
    is_cloud_mount_path,
)
from _internal.nk_common.win32_mutex import repo_path_hash12

_SAFE_SCOPE_RE = re.compile(r"[^A-Za-z0-9_-]+")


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


def _unregister_atexit_close(close_fn: Any) -> None:
    """Deregistra in sicurezza la callback atexit evitando accumulo di riferimenti."""
    try:
        atexit.unregister(close_fn)
    except Exception as exc:
        sys.stderr.write(f"[NK_WARN] atexit unregister skipped: {exc}\n")


class DeterministicApiCache:
    """Cache SQLite in modalita WAL con connessione persistente per chiamate di rete."""

    @staticmethod
    def _resolve_cache_db_path(db_path: Optional[Path]) -> Path:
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

    def __init__(
        self,
        db_path: Optional[Path] = None,
        ttl_seconds: float = 86400.0,
        scope: Optional[str] = None,
    ) -> None:
        reconfigure_streams()
        self.scope = scope
        self.db_path = self._resolve_cache_db_path(_resolve_scoped_db_path(db_path, scope))

        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
        self._conn: Optional[sqlite3.Connection] = None
        self._open_persistent_connection()
        self._init_db()
        atexit.register(self.close)

    _SQLITE_MAX_RETRIES = 5
    _SQLITE_BASE_DELAY_SEC = 0.025

    def _open_persistent_connection(self) -> sqlite3.Connection:
        """Apre o restituisce la connessione SQLite WAL persistente dell'istanza."""
        if self._conn is None:
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=10.0,
                check_same_thread=False,
            )
            try:
                conn.execute("PRAGMA busy_timeout = 10000;")
                for attempt in range(self._SQLITE_MAX_RETRIES):
                    try:
                        conn.execute("PRAGMA journal_mode = WAL;")
                        conn.execute("PRAGMA synchronous = NORMAL;")
                        conn.execute("PRAGMA wal_autocheckpoint = 1000;")
                        break
                    except sqlite3.OperationalError:
                        if attempt + 1 >= self._SQLITE_MAX_RETRIES:
                            raise
                        time.sleep(self._SQLITE_BASE_DELAY_SEC * (attempt + 1))
            except Exception:
                conn.close()
                raise
            self._conn = conn
        return self._conn

    def _run_with_sqlite_retry(self, op_fn: Any) -> Any:
        """Esegue un'operazione SQLite con retry automatico su sqlite3.OperationalError."""
        for attempt in range(self._SQLITE_MAX_RETRIES):
            try:
                with self._connection() as conn:
                    return op_fn(conn)
            except sqlite3.OperationalError:
                if attempt + 1 >= self._SQLITE_MAX_RETRIES:
                    raise
                time.sleep(self._SQLITE_BASE_DELAY_SEC * (attempt + 1))
        return None

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Fornisce accesso transazionale thread-safe alla connessione persistente."""
        with self._lock:
            conn = self._open_persistent_connection()
            with conn:
                yield conn

    def close(self) -> None:
        """Chiude esplicitamente la connessione SQLite persistente eseguendo checkpoint WAL."""
        _unregister_atexit_close(self.close)
        with self._lock:
            conn = self._conn
            self._conn = None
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

    def __enter__(self) -> "DeterministicApiCache":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def _init_db(self) -> None:
        """Inizializza la tabella e l'indice della cache SQLite."""
        def _op(conn: sqlite3.Connection) -> None:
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
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_endpoint ON api_cache(endpoint);"
            )

        self._run_with_sqlite_retry(_op)

    @staticmethod
    def compute_hash(
        endpoint: str,
        method: str = "GET",
        params: Optional[Dict[str, Any]] = None,
        body: Optional[str] = None,
    ) -> str:
        """Calcola la firma SHA-256 deterministica per una richiesta HTTP."""
        normalized_params = json.dumps(params or {}, sort_keys=True)
        raw_key = f"{method.upper()}|{endpoint}|{normalized_params}|{body or ''}"
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    def get(
        self,
        endpoint: str,
        method: str = "GET",
        params: Optional[Dict[str, Any]] = None,
        body: Optional[str] = None,
        force_refresh: bool = False,
    ) -> Optional[Tuple[int, str, Dict[str, str]]]:
        """Recupera la risposta salvata in sola lettura su cache hit, purgando solo record scaduti."""
        if force_refresh or os.environ.get("NK_FORCE_NETWORK_REFRESH") == "1":
            return None

        req_hash = self.compute_hash(endpoint, method, params, body)
        now = time.time()

        def _op(conn: sqlite3.Connection) -> Optional[Tuple[int, str, Dict[str, str]]]:
            cur = conn.execute(
                """
                SELECT status_code, response_body, response_headers, created_at
                FROM api_cache WHERE request_hash = ?
                """,
                (req_hash,),
            )
            row = cur.fetchone()
            if not row:
                return None

            status_code, resp_body, headers_json, created_at = row
            if now - created_at > self.ttl_seconds:
                conn.execute(
                    "DELETE FROM api_cache WHERE request_hash = ?",
                    (req_hash,),
                )
                return None

            headers = json.loads(headers_json) if headers_json else {}
            return (status_code, resp_body, headers)

        return self._run_with_sqlite_retry(_op)

    def set(
        self,
        endpoint: str,
        status_code: int,
        response_body: str,
        method: str = "GET",
        params: Optional[Dict[str, Any]] = None,
        body: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> str:
        """Salva nella cache una risposta HTTP reale."""
        req_hash = self.compute_hash(endpoint, method, params, body)
        headers_json = json.dumps(headers or {})
        now = time.time()

        def _op(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO api_cache (
                    request_hash, endpoint, method, status_code,
                    response_body, response_headers, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(request_hash) DO UPDATE SET
                    status_code = excluded.status_code,
                    response_body = excluded.response_body,
                    response_headers = excluded.response_headers,
                    created_at = excluded.created_at,
                    hit_count = hit_count + 1
                """,
                (
                    req_hash,
                    endpoint,
                    method.upper(),
                    status_code,
                    response_body,
                    headers_json,
                    now,
                ),
            )

        self._run_with_sqlite_retry(_op)
        return req_hash

    def health_check(self) -> bool:
        """Verifica l'accessibilita del database e lo stato della modalita WAL."""
        try:
            def _op(conn: sqlite3.Connection) -> bool:
                cur = conn.execute("PRAGMA journal_mode;")
                mode = cur.fetchone()[0]
                return str(mode).lower() == "wal"

            return bool(self._run_with_sqlite_retry(_op))
        except Exception:
            return False

    def clear(self) -> int:
        """Svuota tutte le voci presenti nella cache."""
        def _op(conn: sqlite3.Connection) -> int:
            cur = conn.execute("DELETE FROM api_cache;")
            return int(cur.rowcount)

        return int(self._run_with_sqlite_retry(_op) or 0)

    def get_stats(self) -> Dict[str, Any]:
        """Restituisce le statistiche correnti della cache SQLite WAL."""
        def _op(conn: sqlite3.Connection) -> Tuple[int, int]:
            cur = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(hit_count), 0) FROM api_cache;"
            )
            row = cur.fetchone()
            entries_cnt = int(row[0]) if row else 0
            hits_cnt = int(row[1]) if row else 0
            return entries_cnt, hits_cnt

        entries, total_hits = self._run_with_sqlite_retry(_op)
        return {
            "entries": entries,
            "total_hits": total_hits,
            "db_path": str(self.db_path),
            "wal_healthy": self.health_check(),
        }


def main() -> int:
    """Interfaccia CLI per la cache deterministica Tier-0."""
    reconfigure_streams()
    parser = argparse.ArgumentParser(
        description="NK Hub Generation 1.0.0-Generation Tier-0 Deterministic Local API Cache"
    )
    parser.add_argument("--health", action="store_true", help="Verifica stato WAL")
    parser.add_argument("--clear", action="store_true", help="Svuota la cache")
    parser.add_argument(
        "--stats",
        action="store_true",
        help="Stampa le statistiche della cache in formato JSON",
    )
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="Invalida la cache forzando il refresh di rete",
    )
    parser.add_argument(
        "--scope",
        type=str,
        default=None,
        help="Scope opzionale per isolare il file DB della cache",
    )

    args = parser.parse_args()
    cache = DeterministicApiCache(scope=args.scope)
    try:
        if args.force_refresh:
            os.environ["NK_FORCE_NETWORK_REFRESH"] = "1"
            count = cache.clear()
            print(f"[API-CACHE] Refresh forzato attivo. Voci rimosse: {count}")
            return 0
        if args.stats:
            print(json.dumps(cache.get_stats(), indent=2))
            return 0
        if args.health:
            healthy = cache.health_check()
            print(f"[API-CACHE] WAL Health: {healthy}")
            return 0 if healthy else 1
        if args.clear:
            count = cache.clear()
            print(f"[API-CACHE] Voci rimosse: {count}")
            return 0
        parser.print_help()
        return 0
    finally:
        cache.close()


if __name__ == "__main__":
    sys.exit(main())
