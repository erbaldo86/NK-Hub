#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cache locale deterministica Tier-0 in SQLite WAL per NK Hub Generation 1.0.0-Generation.
Mantiene una connessione persistente per istanza per evitare il churn dei file WAL.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import pkgutil
import sqlite3
import sys
import threading
import time
import weakref
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

_scripts_dir = Path(__file__).resolve().parent
_prod_scripts = (
    _scripts_dir.parent.parent / "scripts"
    if _scripts_dir.parent.name == ".staging"
    else (
        _scripts_dir.parent.parent.parent.parent / "scripts"
        if _scripts_dir.parent.parent.name == "lanes" and _scripts_dir.parent.parent.parent.name == ".staging"
        else _scripts_dir
    )
)
_workspace_root = _prod_scripts.parent
for _p in (str(_workspace_root), str(_prod_scripts), str(_scripts_dir)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
if _scripts_dir != _prod_scripts and (_scripts_dir / "_internal" / "nk_common").is_dir():
    import _internal as _stg_int, _internal.nk_common as _stg_nkc

    _stg_int.__path__ = pkgutil.extend_path(_stg_int.__path__, "_internal")
    _stg_nkc.__path__ = pkgutil.extend_path(_stg_nkc.__path__, "_internal.nk_common")

from _internal.nk_common.facade_boot import init_nk_facade  # noqa: E402

init_nk_facade(__file__)

from _internal.nk_common.api_cache_helpers import (  # noqa: E402, F401
    SQLITE_BASE_DELAY_SEC,
    SQLITE_MAX_RETRIES,
    _SAFE_SCOPE_RE,
    _resolve_scoped_db_path,
    close_wal_connection,
    init_api_cache_schema,
    open_wal_sqlite_connection,
    resolve_cache_db_path,
)
from _internal.nk_common.nvme_storage_guards import (  # noqa: E402, F401
    FailClosedNamedMutex,
    ensure_nvme_local_dir,
    is_cloud_mount_path,
)
from _internal.nk_common.paths import reconfigure_streams  # noqa: E402
from _internal.nk_common.win32_mutex import repo_path_hash12  # noqa: E402, F401


def _close_conn_ref(conn_ref: List[Optional[sqlite3.Connection]]) -> None:
    """Chiude in sicurezza una connessione SQLite via riferimento weakref senza tenere in vita self."""
    conn = conn_ref[0]
    if conn is not None:
        conn_ref[0] = None
        close_wal_connection(conn)


def _parse_cached_headers(headers_json: Optional[str]) -> Dict[str, str]:
    """Deserializza in sicurezza gli header JSON della cache tollerando JSON corrotto."""
    if not headers_json:
        return {}
    try:
        parsed_hdr = json.loads(headers_json)
    except (json.JSONDecodeError, ValueError, TypeError):
        return {}
    return {str(k): str(v) for k, v in parsed_hdr.items()} if isinstance(parsed_hdr, dict) else {}


class DeterministicApiCache:
    """Cache SQLite in modalita WAL con connessione persistente per chiamate di rete."""

    _SQLITE_MAX_RETRIES = SQLITE_MAX_RETRIES
    _SQLITE_BASE_DELAY_SEC = SQLITE_BASE_DELAY_SEC

    @staticmethod
    def _resolve_cache_db_path(db_path: Optional[Path]) -> Path:
        """Risolve db_path su NVMe locale evitando mount cloud Drive FS."""
        return resolve_cache_db_path(db_path)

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
        self._conn_ref: List[Optional[sqlite3.Connection]] = [None]
        self._open_persistent_connection()
        self._init_db()
        self._finalizer = weakref.finalize(self, _close_conn_ref, self._conn_ref)

    def _open_persistent_connection(self) -> sqlite3.Connection:
        """Apre o restituisce la connessione SQLite WAL persistente dell'istanza."""
        if self._conn is None:
            self._conn = open_wal_sqlite_connection(
                self.db_path,
                max_retries=self._SQLITE_MAX_RETRIES,
                base_delay_sec=self._SQLITE_BASE_DELAY_SEC,
            )
            self._conn_ref[0] = self._conn
        return self._conn

    def _run_locked_sqlite_op(self, mutex_name: str, op_fn: Any) -> Any:
        """Esegue op_fn sotto FailClosedNamedMutex e connessione transazionale."""
        with FailClosedNamedMutex(mutex_name, wait_ms=10000):
            with self._connection() as conn:
                return op_fn(conn)

    def _run_with_sqlite_retry(self, op_fn: Any) -> Any:
        """Esegue un'operazione SQLite con mutex cross-process e retry su OperationalError."""
        mutex_name = f"Local\\NK_ApiCache_{repo_path_hash12(self.db_path)}"
        for attempt in range(self._SQLITE_MAX_RETRIES):
            try:
                return self._run_locked_sqlite_op(mutex_name, op_fn)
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
        if getattr(self, "_finalizer", None) is not None:
            self._finalizer.detach()
        with self._lock:
            conn = self._conn
            self._conn = None
            self._conn_ref[0] = None
            close_wal_connection(conn)

    def __enter__(self) -> "DeterministicApiCache":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def _init_db(self) -> None:
        """Inizializza la tabella e l'indice della cache SQLite."""
        self._run_with_sqlite_retry(init_api_cache_schema)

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
        """Recupera la risposta salvata incrementando hit_count su hit e tollerando header corrotti."""
        if force_refresh or os.environ.get("NK_FORCE_NETWORK_REFRESH") == "1":
            return None

        req_hash = self.compute_hash(endpoint, method, params, body)
        now = time.time()

        def _op(conn: sqlite3.Connection) -> Optional[Tuple[int, str, Dict[str, str]]]:
            cur = conn.execute(
                "SELECT status_code, response_body, response_headers, created_at FROM api_cache WHERE request_hash = ?",
                (req_hash,),
            )
            row = cur.fetchone()
            if not row:
                return None

            status_code, resp_body, headers_json, created_at = row
            if now - created_at > self.ttl_seconds:
                conn.execute("DELETE FROM api_cache WHERE request_hash = ?", (req_hash,))
                return None

            conn.execute("UPDATE api_cache SET hit_count = hit_count + 1 WHERE request_hash = ?", (req_hash,))
            return (status_code, resp_body, _parse_cached_headers(headers_json))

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
                (req_hash, endpoint, method.upper(), status_code, response_body, headers_json, now),
            )

        self._run_with_sqlite_retry(_op)
        return req_hash

    def health_check(self) -> bool:
        """Verifica l'accessibilita del database e lo stato della modalita WAL."""
        try:
            def _op(conn: sqlite3.Connection) -> bool:
                mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
                return str(mode).lower() == "wal"

            return bool(self._run_with_sqlite_retry(_op))
        except Exception:
            return False

    def clear(self) -> int:
        """Svuota tutte le voci presenti nella cache."""
        def _op(conn: sqlite3.Connection) -> int:
            return int(conn.execute("DELETE FROM api_cache;").rowcount)

        return int(self._run_with_sqlite_retry(_op) or 0)

    def get_stats(self) -> Dict[str, Any]:
        """Restituisce le statistiche correnti della cache SQLite WAL."""
        def _op(conn: sqlite3.Connection) -> Tuple[int, int]:
            row = conn.execute("SELECT COUNT(*), COALESCE(SUM(hit_count), 0) FROM api_cache;").fetchone()
            return (int(row[0]), int(row[1])) if row else (0, 0)

        entries, total_hits = self._run_with_sqlite_retry(_op)
        return {"entries": entries, "total_hits": total_hits, "db_path": str(self.db_path), "wal_healthy": self.health_check()}


def main() -> int:
    """Interfaccia CLI per la cache deterministica Tier-0."""
    reconfigure_streams()
    parser = argparse.ArgumentParser(description="NK Hub Generation 1.0.0-Generation Tier-0 Deterministic Local API Cache")
    parser.add_argument("--health", action="store_true", help="Verifica stato WAL")
    parser.add_argument("--clear", action="store_true", help="Svuota la cache")
    parser.add_argument("--stats", action="store_true", help="Stampa le statistiche della cache in formato JSON")
    parser.add_argument("--force-refresh", action="store_true", help="Invalida la cache forzando il refresh di rete")
    parser.add_argument("--scope", type=str, default=None, help="Scope opzionale per isolare il file DB della cache")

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
