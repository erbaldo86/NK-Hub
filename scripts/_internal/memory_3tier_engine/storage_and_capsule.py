# -*- coding: utf-8 -*-
# [ROLE]: Cold gzip/SQLite FTS5 WAL archive, Tier1CoreMemory capsule, and shadow cache.
"""Archivio cold gzip/SQLite FTS5 WAL, Tier1CoreMemory, shadow cache e consolidamento."""

from __future__ import annotations

import contextlib
import gzip
import json
import os
import re
import sqlite3
import time
import uuid
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pydantic import JsonValue

from _internal.memory_3tier_engine import (
    DenseEmbedder,
    MEMORY_SCHEMA_VERSION,
    MemoryEpisode,
    NK_DOMAINS,
    TIER1_TOKEN_CAP,
    TIER1_TOKEN_CAP_CARBON,
    Tier1DomainState,
    Tier1Item,
    _acquire_memory_file_mutex,
    _facade_attr,
    _has_opposite_polarity,
    _light_stem_token,
    _resolve_external_backup_dir,
    estimate_tokens,
    resolve_domain,
    rotate_circular_backups,
    win32_atomic_replace,
)
from _internal.nk_common import HIGH_CAPACITY_PROFILES
from _internal.nk_common.io import atomic_write_text
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12


def close_cold_fts_conn_ref(conn_ref: List[Optional[sqlite3.Connection]]) -> None:
    """Esegue wal_checkpoint(TRUNCATE) e chiude la connessione SQLite cold FTS5 persistente."""
    conn = conn_ref[0]
    if conn is None:
        return
    conn_ref[0] = None
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    except sqlite3.Error:
        pass
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


def _append_valid_episode_line(
    raw_line: str, episodes: List[MemoryEpisode], seen_ids: Optional[set[str]] = None
) -> None:
    stripped = raw_line.replace("\x00", "").strip()
    if not stripped:
        return
    try:
        ep = MemoryEpisode.model_validate_json(stripped)
    except (json.JSONDecodeError, ValueError, TypeError):
        return
    if seen_ids is None:
        episodes.append(ep)
    elif ep.episode_id not in seen_ids:
        episodes.append(ep)
        seen_ids.add(ep.episode_id)


def _recover_corrupt_cold_gzip(
    cold_file: Path, episodes: List[MemoryEpisode], seen_ids: set[str]
) -> None:
    try:
        raw_bytes = cold_file.read_bytes()
    except OSError:
        return
    pos = 0
    while pos < len(raw_bytes):
        idx = raw_bytes.find(b"\x1f\x8b\x08", pos)
        if idx < 0:
            break
        next_idx = raw_bytes.find(b"\x1f\x8b\x08", idx + 3)
        member = raw_bytes[idx:next_idx] if next_idx > idx else raw_bytes[idx:]
        decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
        chunks: List[bytes] = []
        for offset in range(0, len(member), 64):
            try:
                chunks.append(decomp.decompress(member[offset : offset + 64]))
            except zlib.error:
                break
        for raw_line in b"".join(chunks).decode("utf-8", errors="replace").splitlines():
            _append_valid_episode_line(raw_line, episodes, seen_ids)
        pos = next_idx if next_idx > idx else len(raw_bytes)


def read_cold_archive_impl(cold_file: Path) -> List[MemoryEpisode]:
    """Legge l'archivio compresso recuperando i record validi prima di troncamenti."""
    if not cold_file.exists():
        return []
    episodes: List[MemoryEpisode] = []
    seen_ids: set[str] = set()
    corrupted = False
    try:
        with gzip.open(cold_file, "rt", encoding="utf-8", errors="replace") as f:
            while True:
                try:
                    line = f.readline()
                except (EOFError, zlib.error, gzip.BadGzipFile, OSError):
                    corrupted = True
                    break
                if not line:
                    break
                _append_valid_episode_line(line, episodes, seen_ids)
    except (EOFError, zlib.error, gzip.BadGzipFile, OSError):
        corrupted = True
    if corrupted:
        _recover_corrupt_cold_gzip(cold_file, episodes, seen_ids)
    return episodes


def init_cold_fts_schema_impl(conn: sqlite3.Connection) -> None:
    """Inizializza WAL, pragma anti-lock, metadati e tabelle FTS5 per cache cold."""
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS cold_archive_meta ("
        "gz_path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, "
        "file_size INTEGER NOT NULL, episode_count INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS cold_episodes ("
        "gz_path TEXT NOT NULL, seq_idx INTEGER NOT NULL, "
        "episode_id TEXT NOT NULL, episode_json TEXT NOT NULL, PRIMARY KEY (gz_path, seq_idx))"
    )
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS cold_episodes_fts USING fts5("
        "gz_path UNINDEXED, episode_id UNINDEXED, episode_json UNINDEXED, title, content, tags)"
    )


def sync_cold_fts5_index_impl(engine: Any, cold_file: Path, conn: sqlite3.Connection) -> None:
    """Sincronizza la cache SQLite FTS5 solo quando mtime_ns o size cambiano."""
    st = cold_file.stat()
    gz_key = os.path.realpath(str(cold_file)).lower()
    engine._init_cold_fts_schema(conn)
    row = conn.execute(
        "SELECT mtime_ns, file_size FROM cold_archive_meta WHERE gz_path = ?", (gz_key,)
    ).fetchone()
    if row is not None and int(row[0]) == st.st_mtime_ns and int(row[1]) == st.st_size:
        return
    episodes = engine._read_cold_archive(cold_file)
    ep_rows: List[Tuple[str, int, str, str]] = []
    fts_rows: List[Tuple[str, str, str, str, str, str]] = []
    for idx, ep in enumerate(episodes):
        ep_json = ep.model_dump_json()
        ep_rows.append((gz_key, idx, ep.episode_id, ep_json))
        fts_rows.append((gz_key, ep.episode_id, ep_json, ep.title, ep.content, " ".join(ep.tags)))
    with conn:
        conn.execute("DELETE FROM cold_episodes WHERE gz_path = ?", (gz_key,))
        conn.execute("DELETE FROM cold_episodes_fts WHERE gz_path = ?", (gz_key,))
        if ep_rows:
            conn.executemany(
                "INSERT INTO cold_episodes (gz_path, seq_idx, episode_id, episode_json) "
                "VALUES (?, ?, ?, ?)",
                ep_rows,
            )
            conn.executemany(
                "INSERT INTO cold_episodes_fts "
                "(gz_path, episode_id, episode_json, title, content, tags) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                fts_rows,
            )
        conn.execute(
            "INSERT OR REPLACE INTO cold_archive_meta "
            "(gz_path, mtime_ns, file_size, episode_count) VALUES (?, ?, ?, ?)",
            (gz_key, st.st_mtime_ns, st.st_size, len(episodes)),
        )


def _cold_fts_mutex(db_path: Any) -> FailClosedNamedMutex:
    return FailClosedNamedMutex(f"Local\\NK_ColdFTS5_{repo_path_hash12(db_path)}", wait_ms=5000)


@contextlib.contextmanager
def _open_or_reuse_cold_conn(engine: Any, sql_mod: Any):
    """Restituisce la connessione SQLite WAL persistente dell'engine (riconnettendo se path/mod
    cambia).
    """
    conn_ref = getattr(engine, "_cold_conn_ref", None)
    conn_meta = getattr(engine, "_cold_conn_meta", None)
    db_key = str(engine._cold_fts_db_path)
    if conn_ref is None or conn_meta is None or bool(getattr(engine, "_closed", False)):
        with contextlib.closing(
            sql_mod.connect(db_key, timeout=5.0, check_same_thread=False)
        ) as conn:
            yield conn
        return
    if conn_ref[0] is not None and (conn_meta[0] != db_key or conn_meta[1] is not sql_mod):
        close_cold_fts_conn_ref(conn_ref)
    if conn_ref[0] is None:
        conn_ref[0] = sql_mod.connect(db_key, timeout=5.0, check_same_thread=False)
        conn_meta[0] = db_key
        conn_meta[1] = sql_mod
    yield conn_ref[0]


def _parse_episode_rows(rows: Sequence[Tuple[str, ...]]) -> List[MemoryEpisode]:
    out: List[MemoryEpisode] = []
    for (raw_json,) in rows:
        try:
            out.append(MemoryEpisode.model_validate_json(raw_json))
        except (json.JSONDecodeError, ValueError, TypeError):
            continue
    return out


def get_cached_cold_episodes_impl(engine: Any, cold_file: Path) -> List[MemoryEpisode]:
    """
    Recupera gli episodi cold dalla cache SQLite WAL persistente senza decomprimere file invariati.
    """
    if not cold_file.exists():
        return []
    gz_key = os.path.realpath(str(cold_file)).lower()
    sql_mod = _facade_attr("sqlite3", sqlite3)
    try:
        with (
            engine._lock,
            _cold_fts_mutex(engine._cold_fts_db_path),
            _open_or_reuse_cold_conn(engine, sql_mod) as conn,
        ):
            engine._sync_cold_fts5_index(cold_file, conn)
            rows = conn.execute(
                "SELECT episode_json FROM cold_episodes WHERE gz_path = ? ORDER BY seq_idx ASC",
                (gz_key,),
            ).fetchall()
        return _parse_episode_rows(rows)
    except (sqlite3.Error, OSError, TimeoutError):
        return engine._read_cold_archive(cold_file)


def search_cold_fts5_impl(
    engine: Any, cold_file: Path, query: str, limit: int = 64
) -> List[MemoryEpisode]:
    """Interroga l'archivio cold via indice FTS5 persistente evitando decompressioni ripetute."""
    if not cold_file.exists() or not query or not query.strip():
        return []
    raw_toks = re.findall(r"\b\w{2,}\b", query.lower())
    if not raw_toks:
        return []
    fts_terms: List[str] = []
    for tok in raw_toks:
        fts_terms.append(tok)
        stem = _light_stem_token(tok)
        if len(stem) >= 3 and stem != tok:
            fts_terms.append(stem)
        if len(tok) >= 5:
            fts_terms.append(tok[:5])
    fts_expr = " OR ".join(f'"{t}"*' for t in list(dict.fromkeys(fts_terms))[:24])
    gz_key = os.path.realpath(str(cold_file)).lower()
    sql_mod = _facade_attr("sqlite3", sqlite3)
    try:
        with (
            engine._lock,
            _cold_fts_mutex(engine._cold_fts_db_path),
            _open_or_reuse_cold_conn(engine, sql_mod) as conn,
        ):
            engine._sync_cold_fts5_index(cold_file, conn)
            rows = conn.execute(
                "SELECT episode_json FROM cold_episodes_fts "
                "WHERE gz_path = ? AND cold_episodes_fts MATCH ? ORDER BY rank LIMIT ?",
                (gz_key, fts_expr, max(1, int(limit))),
            ).fetchall()
        return _parse_episode_rows(rows)
    except (sqlite3.Error, OSError, TimeoutError):
        return engine._read_cold_archive(cold_file)


def _write_gzip_fsync(raw_f: Any, payload: bytes) -> None:
    with gzip.GzipFile(fileobj=raw_f, mode="ab") as gz_f:
        gz_f.write(payload)
    raw_f.flush()
    os.fsync(raw_f.fileno())


def _write_tmp_fsync_and_replace(tmp_file: Path, dst_file: Path, payload: str, rep_fn: Any) -> None:
    try:
        with open(tmp_file, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        rep_fn(tmp_file, dst_file)
    finally:
        if tmp_file.exists():
            try:
                tmp_file.unlink(missing_ok=True)
            except OSError:
                pass


def archive_to_tier3_impl(base_dir: Path, domain: str, surplus: Sequence[MemoryEpisode]) -> None:
    """Appende in gzip gli episodi eccedenti con flush + fsync sotto Named Mutex cross-processo."""
    if not surplus:
        return
    cold_file = base_dir / domain / "archive.cold.jsonl.gz"
    cold_file.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(ep.model_dump_json() + "\n" for ep in surplus).encode("utf-8")
    with _acquire_memory_file_mutex(cold_file), open(cold_file, "ab") as raw_f:
        _write_gzip_fsync(raw_f, payload)


def _read_tier2_jsonl_file(jsonl_path: Path) -> List[MemoryEpisode]:
    episodes: List[MemoryEpisode] = []
    try:
        with open(jsonl_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                _append_valid_episode_line(line, episodes)
    except OSError:
        return []
    return episodes


def load_tier2_raw_impl(path: Path, backup_dir: Optional[Path] = None) -> List[MemoryEpisode]:
    """Carica episodes.jsonl recuperando dai backup circolari se il file primario e corrotto."""
    if not path.exists():
        return []
    episodes = _read_tier2_jsonl_file(path)
    if episodes:
        return episodes
    bak_candidates = [path.with_name(f"{path.name}.bak_1"), path.with_name(f"{path.name}.bak_2")]
    if backup_dir is not None:
        bkp = Path(backup_dir)
        bak_candidates.extend([bkp / f"{path.name}.bak_1", bkp / f"{path.name}.bak_2"])
    if (ext_bkp := _resolve_external_backup_dir(path)) is not None:
        bak_candidates.extend([ext_bkp / f"{path.name}.bak_1", ext_bkp / f"{path.name}.bak_2"])
    for bak_path in bak_candidates:
        if not bak_path.exists() or bak_path.stat().st_size == 0:
            continue
        if recovered := _read_tier2_jsonl_file(bak_path):
            return recovered
    return []


class Tier1CoreMemory:
    """Gestisce la memoria core di Livello 1 con budget massimo di token."""

    def __init__(self, token_cap: int = TIER1_TOKEN_CAP, profile: Optional[str] = None) -> None:
        norm_prof = profile.strip().lower() if isinstance(profile, str) else ""
        if norm_prof in HIGH_CAPACITY_PROFILES and token_cap == TIER1_TOKEN_CAP:
            self.token_cap = TIER1_TOKEN_CAP_CARBON
        else:
            self.token_cap = token_cap
        self._domains: Dict[str, Tier1DomainState] = {
            d: Tier1DomainState(domain=d) for d in NK_DOMAINS
        }

    def set_item(self, domain: str, key: str, value: str, priority: int = 1) -> None:
        """Inserisce o aggiorna una voce nel dominio e applica il budget token."""
        canon = resolve_domain(domain)
        d_state = self._domains[canon]
        tok = estimate_tokens(f"{key}: {value}")
        d_state.items[key] = Tier1Item(
            key=key, value=value, priority=priority, estimated_tokens=tok
        )
        self._enforce_budget(canon)

    def get_token_usage(self, domain: str) -> int:
        """Restituisce il totale dei token usati nel dominio."""
        try:
            canon = resolve_domain(domain)
        except ValueError:
            return 0
        return self._domains[canon].total_tokens if canon in self._domains else 0

    def get_context_string(self, domain: str) -> str:
        """Formatta le voci del dominio ordinate per priorita decrescente."""
        try:
            canon = resolve_domain(domain)
        except ValueError:
            return ""
        items = sorted(self._domains[canon].items.values(), key=lambda x: x.priority, reverse=True)
        return "\n".join(f"[{i.key}] {i.value}" for i in items)

    def _enforce_budget(self, domain: str) -> None:
        d_state = self._domains[domain]
        items = sorted(d_state.items.values(), key=lambda x: (x.priority, -x.estimated_tokens))
        current_tokens = sum(x.estimated_tokens for x in items)
        while current_tokens > self.token_cap and items:
            evicted = items.pop(0)
            del d_state.items[evicted.key]
            current_tokens -= evicted.estimated_tokens
        d_state.total_tokens = sum(x.estimated_tokens for x in d_state.items.values())


def _normalize_tier1_profile(profile: Optional[str]) -> Optional[str]:
    if not isinstance(profile, str) or not profile.strip():
        return None
    norm = profile.strip().lower()
    return "standard" if norm == "flash" else norm


def _sync_tier1_profile_and_items(engine: Any, profile: Optional[str]) -> str:
    """Allinea token cap Tier-1 (inclusa mappa flash -> standard) e promuove gli ultimi episodi dal
    Tier-2.
    """
    norm_prof = _normalize_tier1_profile(profile)
    if norm_prof in HIGH_CAPACITY_PROFILES and engine.tier1.token_cap == TIER1_TOKEN_CAP:
        engine.tier1.token_cap = TIER1_TOKEN_CAP_CARBON
    elif (
        norm_prof == "standard"
        and profile is not None
        and engine.tier1.token_cap == TIER1_TOKEN_CAP_CARBON
    ):
        engine.tier1.token_cap = TIER1_TOKEN_CAP
    for dom in NK_DOMAINS:
        for idx, ep in enumerate(engine.get_tier2_episodes(dom)[-5:], start=1):
            existing = engine.tier1._domains[dom].items.get(ep.episode_id)
            eff_prio = max(existing.priority if existing else 0, min(10, idx + 2))
            engine.tier1.set_item(
                domain=dom, key=ep.episode_id, value=f"{ep.title}: {ep.content}", priority=eff_prio
            )
    return norm_prof or (
        "generation" if engine.tier1.token_cap == TIER1_TOKEN_CAP_CARBON else "standard"
    )


def sync_engine_tier1_capsule_impl(
    engine: Any,
    output_path: Optional[Path | str] = None,
    profile: Optional[str] = None,
) -> Dict[str, Any]:
    """Sincronizza e persiste su disco il file tier1_active_capsule.json."""
    active_profile = _sync_tier1_profile_and_items(engine, profile)
    domains_payload: Dict[str, Any] = {}
    lessons_list: List[Dict[str, Any]] = []
    for dom in NK_DOMAINS:
        d_state = engine.tier1._domains[dom]
        domains_payload[dom] = {
            "total_tokens": d_state.total_tokens,
            "context": engine.tier1.get_context_string(dom),
            "items": [it.model_dump() for it in d_state.items.values()],
        }
        for it in d_state.items.values():
            lessons_list.append(
                {
                    "domain": dom,
                    "key": it.key,
                    "lesson": f"[{it.key}] {it.value}",
                    "priority": it.priority,
                    "estimated_tokens": it.estimated_tokens,
                }
            )
    capsule_data: Dict[str, Any] = {
        "schema_version": MEMORY_SCHEMA_VERSION,
        "updated_at": time.time(),
        "profile": active_profile,
        "token_cap": engine.tier1.token_cap,
        "domains": domains_payload,
        "lessons": lessons_list,
    }
    is_nk_t2 = (
        output_path is None
        and engine.base_dir.name == "memory_3tier"
        and engine.base_dir.parent.name == "nk_tracking"
    )
    target_file = (
        Path(output_path).resolve()
        if output_path
        else (
            (engine.base_dir.parent / "handoff" / "handoff_capsule.json").resolve()
            if is_nk_t2
            else (engine.base_dir / "tier1_active_capsule.json").resolve()
        )
    )
    target_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_capsule = target_file.parent / f"tier1_capsule_{uuid.uuid4().hex[:8]}.tmp"
    rep_fn = _facade_attr("win32_atomic_replace", win32_atomic_replace)
    _write_tmp_fsync_and_replace(
        tmp_capsule, target_file, json.dumps(capsule_data, indent=2, ensure_ascii=False), rep_fn
    )
    return capsule_data


def read_shadow_cache_impl(
    cache_dir: Path, project_cache_id: str, base_dir: Path, domain: str
) -> Optional[List[MemoryEpisode]]:
    """Legge la shadow cache JSON del Livello 2 se size e mtime corrispondono."""
    meta_file = cache_dir / f"{project_cache_id}_{domain}_meta.json"
    data_file = cache_dir / f"{project_cache_id}_{domain}_data.json"
    src_file = base_dir / domain / "episodes.jsonl"
    if not meta_file.exists() or not data_file.exists() or not src_file.exists():
        return None
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        st = src_file.stat()
        if meta.get("size") != st.st_size:
            return None
        if "mtime_ns" in meta:
            if meta.get("mtime_ns") != st.st_mtime_ns:
                return None
        elif meta.get("mtime") != st.st_mtime:
            return None
        items = json.loads(data_file.read_text(encoding="utf-8"))
        return [MemoryEpisode.model_validate(x) for x in items]
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None


def _write_shadow_cache_payload(
    cache_dir: Path,
    project_cache_id: str,
    base_dir: Path,
    domain: str,
    episodes: Sequence[MemoryEpisode],
) -> None:
    src_file = base_dir / domain / "episodes.jsonl"
    st = src_file.stat() if src_file.exists() else None
    meta_file = cache_dir / f"{project_cache_id}_{domain}_meta.json"
    data_file = cache_dir / f"{project_cache_id}_{domain}_data.json"
    ok_data, _ = atomic_write_text(
        data_file,
        json.dumps([e.model_dump() for e in episodes]),
        encoding="utf-8",
        fsync_data=False,
    )
    if not ok_data:
        return
    atomic_write_text(
        meta_file,
        json.dumps(
            {
                "mtime": st.st_mtime if st is not None else time.time(),
                "mtime_ns": st.st_mtime_ns if st is not None else time.time_ns(),
                "size": st.st_size if st is not None else 0,
                "domain": domain,
            }
        ),
        encoding="utf-8",
        fsync_data=False,
    )


def update_shadow_cache_impl(
    cache_dir: Path,
    project_cache_id: str,
    base_dir: Path,
    domain: str,
    episodes: Sequence[MemoryEpisode],
) -> None:
    """Aggiorna atomicamente data poi meta per prevenire letture strappate in parallelo."""
    try:
        _write_shadow_cache_payload(cache_dir, project_cache_id, base_dir, domain, episodes)
    except (OSError, ValueError, TypeError):
        return


def _find_matching_episode_idx(
    engine: Any,
    ep_vec: List[float],
    ep_text: str,
    kept_vecs: List[List[float]],
    kept_texts: List[str],
    eff_threshold: float,
) -> int:
    for idx, (k_vec, k_text) in enumerate(zip(kept_vecs, kept_texts)):
        if _has_opposite_polarity(ep_text, k_text):
            continue
        sim = max(
            DenseEmbedder.cosine_similarity(ep_vec, k_vec),
            engine._char_trigram_cosine(ep_text, k_text),
        )
        if sim >= eff_threshold:
            return idx
    return -1


def _merge_consolidated_episode(
    dom: str, base_ep: MemoryEpisode, ep: MemoryEpisode, ep_vec: List[float]
) -> MemoryEpisode:
    merged_tags = list(dict.fromkeys(list(base_ep.tags) + list(ep.tags)))
    merged_meta = dict(ep.metadata)
    merged_meta.update(base_ep.metadata)
    for prov_key in ("source_url", "evidence_quote"):
        if not merged_meta.get(prov_key) and ep.metadata.get(prov_key):
            merged_meta[prov_key] = ep.metadata[prov_key]
    prev_cons = merged_meta.get("consolidated_ids")
    cons_list: List[JsonValue] = list(prev_cons) if isinstance(prev_cons, list) else []
    cons_list.append(ep.episode_id)
    merged_meta["consolidated_ids"] = cons_list
    return MemoryEpisode(
        episode_id=base_ep.episode_id,
        domain=dom,
        timestamp=max(base_ep.timestamp, ep.timestamp),
        title=base_ep.title,
        content=base_ep.content if len(base_ep.content) >= len(ep.content) else ep.content,
        tags=merged_tags,
        vector=base_ep.vector or ep_vec,
        metadata=merged_meta,
    )


def _consolidate_domain_episodes(
    engine: Any,
    dom: str,
    episodes: List[MemoryEpisode],
    eff_threshold: float,
    rep_fn: Any,
) -> Tuple[int, int]:
    kept: List[MemoryEpisode] = []
    kept_vecs: List[List[float]] = []
    kept_texts: List[str] = []
    dom_merged = 0
    for ep in episodes:
        ep_text = f"{ep.title} {ep.content}".strip()
        ep_vec = ep.vector or DenseEmbedder.vector_from_text(ep_text)
        matched_idx = _find_matching_episode_idx(
            engine, ep_vec, ep_text, kept_vecs, kept_texts, eff_threshold
        )
        if matched_idx >= 0:
            dom_merged += 1
            kept[matched_idx] = _merge_consolidated_episode(dom, kept[matched_idx], ep, ep_vec)
        else:
            kept.append(ep)
            kept_vecs.append(ep_vec)
            kept_texts.append(ep_text)
    if dom_merged > 0:
        d_dir = engine.base_dir / dom
        t2_file = d_dir / "episodes.jsonl"
        rotate_circular_backups(t2_file, backup_dir=getattr(engine, "backup_dir", None))
        tmp_file = d_dir / f"episodes_cons_{uuid.uuid4().hex[:8]}.tmp"
        body = "".join(kep.model_dump_json() + "\n" for kep in kept)
        _write_tmp_fsync_and_replace(tmp_file, t2_file, body, rep_fn)
        engine._update_shadow_cache(dom, kept)
    return dom_merged, len(kept)


def consolidate_episodes_impl(
    engine: Any,
    domain: Optional[str] = None,
    threshold: float = 0.92,
) -> Dict[str, Any]:
    """Consolida in modo deterministico Zero-LLM gli episodi con similarita >= threshold."""
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        raise ValueError(f"Soglia threshold non valida: {threshold}")
    eff_threshold = float(threshold)
    if not (0.0 < eff_threshold <= 1.0):
        raise ValueError(f"Soglia threshold fuori intervallo (0.0, 1.0]: {threshold}")
    target_domains = [resolve_domain(domain)] if domain else list(NK_DOMAINS)
    total_merged = 0
    total_remaining = 0
    rep_fn = _facade_attr("win32_atomic_replace", win32_atomic_replace)
    for dom in target_domains:
        t2_file = engine.base_dir / dom / "episodes.jsonl"
        with engine._lock, _acquire_memory_file_mutex(t2_file):
            if not t2_file.exists():
                continue
            episodes = engine._load_tier2_raw(t2_file)
            if len(episodes) <= 1:
                total_remaining += len(episodes)
                continue
            dom_merged, dom_kept = _consolidate_domain_episodes(
                engine, dom, episodes, eff_threshold, rep_fn
            )
            total_merged += dom_merged
            total_remaining += dom_kept
    return {
        "status": "CONSOLIDATED",
        "passed": True,
        "merged_count": total_merged,
        "remaining_count": total_remaining,
        "threshold": float(threshold),
    }


__all__ = [
    "Tier1CoreMemory",
    "archive_to_tier3_impl",
    "close_cold_fts_conn_ref",
    "consolidate_episodes_impl",
    "get_cached_cold_episodes_impl",
    "init_cold_fts_schema_impl",
    "load_tier2_raw_impl",
    "read_cold_archive_impl",
    "read_shadow_cache_impl",
    "search_cold_fts5_impl",
    "sync_cold_fts5_index_impl",
    "sync_engine_tier1_capsule_impl",
    "update_shadow_cache_impl",
]
