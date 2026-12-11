# -*- coding: utf-8 -*-
"""Pacchetto interno, costanti, modelli Pydantic, mutex Win32, BM25, Signed Feature Hashing e RRF."""

from __future__ import annotations

import contextlib
import hashlib
import math
import os
import pkgutil
import re
import shutil
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from _internal.nk_common import (
    VERSION,
    iter_registered_facades,
    resolve_facade_attr,  # noqa: F401
    resolve_registered_facade_attr,
    sync_facade_attr,
)
from _internal.nk_common.io import (
    _get_kernel32_move,
    win32_atomic_replace_file,
)
from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir
from _internal.nk_common.transcript_guards import (
    estimate_tokens as _shared_estimate_tokens,
)

__path__ = pkgutil.extend_path(__path__, __name__)

_INTERNAL_PKG_DIR = Path(__file__).resolve().parent
_scripts_dir = _INTERNAL_PKG_DIR.parent.parent
_workspace_root = (
    _scripts_dir.parent.parent if _scripts_dir.parent.name == ".staging" else _scripts_dir.parent
)

_FACADE_MOD_NAMES: Tuple[str, ...] = ("memory_3tier_engine", "scripts.memory_3tier_engine")
_MEMORY_THREAD_LOCK = threading.RLock()
_UNSET: Any = object()
_Win32NamedMutex: Any = _UNSET
_win32_2pc_atomic_replace: Any = _UNSET
_kernel32: Any = _UNSET

NK_DOMAINS: Tuple[str, ...] = (
    "01_Bug_Diagnostics",
    "02_Development_Patterns",
    "03_Ideation_and_Decisions",
    "04_Governance_and_Rules",
)

DOMAIN_ALIAS_MAP: Dict[str, str] = {
    "OPS": "01_Bug_Diagnostics",
    "ARCH": "02_Development_Patterns",
    "DEVX": "03_Ideation_and_Decisions",
    "SEC": "04_Governance_and_Rules",
    "01_Bug_Diagnostics": "01_Bug_Diagnostics",
    "02_Development_Patterns": "02_Development_Patterns",
    "03_Ideation_and_Decisions": "03_Ideation_and_Decisions",
    "04_Governance_and_Rules": "04_Governance_and_Rules",
}

MEMORY_SCHEMA_VERSION: str = VERSION
TIER1_TOKEN_CAP: int = 350
TIER1_TOKEN_CAP_ARGON: int = 1200
TIER1_TOKEN_CAP_CARBON: int = 1200
TIER1_TOKEN_CAP_GENERATION: int = 1200
TIER2_SLIDING_WINDOW_MAX: int = 200
RRF_K_CONSTANT: float = 60.0
BACKUP_DEPTH: int = 2
MAX_BACKUP_DEPTH: int = BACKUP_DEPTH

MOVEFILE_REPLACE_EXISTING = 0x00000001
MOVEFILE_WRITE_THROUGH = 0x00000008
MOVEFILE_COPY_ALLOWED = 0x00000002

ERROR_ACCESS_DENIED = 5
ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33


def _registered_facades_extra() -> List[Any]:
    return [
        fac
        for fac in tuple(sys.modules.values())
        if fac is not None and getattr(fac, "__nk_facade__", None) == "memory_3tier_engine"
    ]


def _iter_facades() -> List[Any]:
    """Restituisce tutte le istanze attive della facciata memory_3tier_engine in sys.modules."""
    return iter_registered_facades(_FACADE_MOD_NAMES, registry=_registered_facades_extra())


def _facade_attr(attr_name: str, default: Any) -> Any:
    """Delega la risoluzione facciata a nk_common.facade_boot.resolve_registered_facade_attr."""
    return resolve_registered_facade_attr(
        _FACADE_MOD_NAMES, attr_name, default, registry=_registered_facades_extra()
    )


def _sync_facade_attr(attr_name: str, value: Any) -> None:
    """Delega la propagazione facciata a nk_common.facade_boot.sync_facade_attr."""
    sync_facade_attr(_FACADE_MOD_NAMES, attr_name, value, registry=_registered_facades_extra())


def _import_win32_2pc_pair() -> Tuple[Any, Any]:
    """Importa Win32NamedMutex e win32_atomic_replace dai moduli 2PC disponibili."""
    try:
        from win32_2pc_engine import Win32NamedMutex as mod_mutex, win32_atomic_replace as mod_replace
        return mod_mutex, mod_replace
    except ImportError:
        try:
            from scripts.win32_2pc_engine import Win32NamedMutex as mod_mutex, win32_atomic_replace as mod_replace
            return mod_mutex, mod_replace
        except ImportError:
            return None, None


def _sync_staging_internal_paths(scripts_dir: Path) -> None:
    """Propaga i path staged _internal/* se eseguiti da .staging/."""
    stg_int_root = scripts_dir / "_internal"
    if scripts_dir.parent.name != ".staging" or not stg_int_root.is_dir():
        return
    import importlib as _il
    int_pkg = _il.import_module("_internal")
    if hasattr(int_pkg, "__path__") and str(stg_int_root) not in int_pkg.__path__:
        int_pkg.__path__.insert(0, str(stg_int_root))
    for sub_d in stg_int_root.iterdir():
        if not sub_d.is_dir() or sub_d.name == "__pycache__":
            continue
        try:
            sp = _il.import_module(f"_internal.{sub_d.name}")
            if hasattr(sp, "__path__") and str(sub_d) not in sp.__path__:
                sp.__path__.insert(0, str(sub_d))
        except ImportError:
            pass


def _ensure_win32_2pc_loaded() -> None:
    """Carica pigramente win32_2pc_engine preservando eventuali override a None."""
    global _Win32NamedMutex, _win32_2pc_atomic_replace
    if _facade_attr("_Win32NamedMutex", _Win32NamedMutex) is not _UNSET and _facade_attr(
        "_win32_2pc_atomic_replace", _win32_2pc_atomic_replace
    ) is not _UNSET:
        return
    with _MEMORY_THREAD_LOCK:
        cur_mx = _facade_attr("_Win32NamedMutex", _Win32NamedMutex)
        cur_rp = _facade_attr("_win32_2pc_atomic_replace", _win32_2pc_atomic_replace)
        if cur_mx is not _UNSET and cur_rp is not _UNSET:
            return
        mod_mutex, mod_replace = _import_win32_2pc_pair()
        _sync_staging_internal_paths(_scripts_dir)
        if cur_mx is _UNSET:
            _Win32NamedMutex = mod_mutex
            _sync_facade_attr("_Win32NamedMutex", mod_mutex)
        if cur_rp is _UNSET:
            _win32_2pc_atomic_replace = mod_replace
            _sync_facade_attr("_win32_2pc_atomic_replace", mod_replace)


def _acquire_memory_file_mutex(target_file: Path) -> Any:
    """Acquisisce il mutex Win32 nominato sul file target se disponibile."""
    _ensure_win32_2pc_loaded()
    mx_cls = _facade_attr("_Win32NamedMutex", _Win32NamedMutex)
    if mx_cls is not None and mx_cls is not _UNSET:
        return mx_cls(target_file, timeout_ms=10000)
    return contextlib.nullcontext()


def _get_kernel32() -> Any:
    """Delega il caricamento kernel32.dll a nk_common.win32_atomic_replace._get_kernel32_move."""
    global _kernel32
    cur_k32 = _facade_attr("_kernel32", _kernel32)
    if cur_k32 is not _UNSET:
        return cur_k32
    os_mod = _facade_attr("os", os)
    with _MEMORY_THREAD_LOCK:
        cur_k32 = _facade_attr("_kernel32", _kernel32)
        if cur_k32 is not _UNSET:
            return cur_k32
        _kernel32 = _get_kernel32_move() if os_mod.name == "nt" else None
        _sync_facade_attr("_kernel32", _kernel32)
    return _kernel32


def resolve_domain(domain: str) -> str:
    """Risolve un alias breve o un nome completo nel dominio canonico NK."""
    cleaned = domain.strip()
    if cleaned in DOMAIN_ALIAS_MAP:
        return DOMAIN_ALIAS_MAP[cleaned]
    if cleaned.upper() in DOMAIN_ALIAS_MAP:
        return DOMAIN_ALIAS_MAP[cleaned.upper()]
    raise ValueError(f"Invalid or unknown domain: {domain}")


def win32_atomic_replace(src_path: Path, dst_path: Path, max_retries: int = 8) -> None:
    """Sostituisce un file in modo atomico usando win32_2pc_engine o fallback locale."""
    _ensure_win32_2pc_loaded()
    rep_fn = _facade_attr("_win32_2pc_atomic_replace", _win32_2pc_atomic_replace)
    if rep_fn is not None and rep_fn is not _UNSET:
        rep_fn(src_path, dst_path, max_retries=max_retries)
        return
    os_mod = _facade_attr("os", os)
    win32_atomic_replace_file(
        src_path,
        dst_path,
        max_retries=max_retries,
        os_mod=os_mod,
        time_mod=_facade_attr("time", time),
        kernel32=_get_kernel32() if os_mod.name == "nt" else None,
    )


def _resolve_external_backup_dir(target_path: Path) -> Optional[Path]:
    """Risolve la cartella di backup esterna per nk_tracking isolando i workspace di test."""
    resolved = target_path.resolve()
    if "nk_tracking" not in [p.lower() for p in resolved.parts]:
        return None
    env_bkp = os.environ.get("NK_MEMORY_BACKUP_DIR", "").strip()
    if env_bkp:
        return Path(env_bkp) / resolved.parent.name
    base_root = resolve_local_appdata_dir() / "nk_backups" / "memory_3tier"
    ws_root = Path(_facade_attr("_workspace_root", _workspace_root))
    prod_tracking = (ws_root / "nk_tracking").resolve()
    if prod_tracking == resolved or prod_tracking in resolved.parents:
        return base_root / resolved.parent.name
    ws_ns = hashlib.sha256(str(resolved.parent.parent).lower().encode("utf-8")).hexdigest()[:12]
    return base_root / f"ws_{ws_ns}" / resolved.parent.name


def rotate_circular_backups(
    target_file: Path,
    depth: int = MAX_BACKUP_DEPTH,
    backup_dir: Optional[Path] = None,
) -> None:
    """Ruota i file di backup circolari (.bak_1, .bak_2) con sostituzione atomica."""
    target_file = Path(target_file)
    if not target_file.exists() or target_file.stat().st_size == 0:
        return

    resolved_bkp_dir: Optional[Path] = None
    if backup_dir is not None:
        resolved_bkp_dir = Path(backup_dir)
        resolved_bkp_dir.mkdir(parents=True, exist_ok=True)
    else:
        ext_bkp = _resolve_external_backup_dir(target_file)
        if ext_bkp is not None:
            ext_bkp.mkdir(parents=True, exist_ok=True)
            resolved_bkp_dir = ext_bkp

    def _bak_file(idx: int) -> Path:
        if resolved_bkp_dir is not None:
            return resolved_bkp_dir / f"{target_file.name}.bak_{idx}"
        return target_file.with_name(f"{target_file.name}.bak_{idx}")

    for i in range(depth, 1, -1):
        prev_bak, curr_bak = _bak_file(i - 1), _bak_file(i)
        if prev_bak.exists():
            os.replace(prev_bak, curr_bak)

    first_bak = _bak_file(1)
    tmp_bak = first_bak.parent / f".{first_bak.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    try:
        shutil.copy2(target_file, tmp_bak)
        os.replace(tmp_bak, first_bak)
    finally:
        if tmp_bak.exists():
            tmp_bak.unlink(missing_ok=True)


def estimate_tokens(text: str) -> int:
    """Stima rapida dei token lessicali tramite nk_common.transcript_guards."""
    return _shared_estimate_tokens(text)


class MemoryEpisode(BaseModel):
    """Singolo episodio archiviato nel motore di memoria a 3 livelli."""

    model_config = ConfigDict(strict=True, extra="forbid")
    episode_id: str = Field(description="Identificatore univoco dell'episodio")
    domain: str = Field(description="Uno dei 4 domini NK o alias breve")
    timestamp: float = Field(default_factory=time.time)
    title: str = Field(description="Titolo sintetico dell'episodio")
    content: str = Field(description="Contenuto completo dell'episodio")
    tags: List[str] = Field(default_factory=list)
    vector: Optional[List[float]] = Field(default=None)
    metadata: Dict[str, JsonValue] = Field(default_factory=dict)


class Tier1Item(BaseModel):
    """Voce singola nella memoria in-context di Livello 1."""

    model_config = ConfigDict(strict=True, extra="forbid")
    key: str
    value: str
    priority: int = Field(default=1, ge=1, le=10)
    estimated_tokens: int = Field(default=0)


class Tier1DomainState(BaseModel):
    """Stato della memoria di Livello 1 per un singolo dominio."""

    model_config = ConfigDict(strict=True, extra="forbid")
    domain: str
    items: Dict[str, Tier1Item] = Field(default_factory=dict)
    total_tokens: int = Field(default=0)


_LEXICAL_STOPWORDS: frozenset[str] = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "con", "per", "che", "del", "una", "uno", "gli", "dei", "nel", "sul",
})
_POLARITY_AFFIRMATIVE_TOKENS: frozenset[str] = frozenset(
    {"sempre", "always", "must", "obbligatorio", "obbligatoria", "mandatory"}
)
_POLARITY_NEGATIVE_TOKENS: frozenset[str] = frozenset(
    {"mai", "never", "non", "not", "vietato", "vietata", "forbid", "forbidden"}
)


class PureBM25:
    """Motore di rilevanza lessicale BM25 scritto in puro Python."""

    def __init__(self, corpus: Sequence[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.corpus_size = len(corpus)
        self.doc_lengths: List[int] = []
        self.doc_token_counts: List[Dict[str, int]] = []
        self.df: Dict[str, int] = {}
        total_length = 0
        for doc in corpus:
            tokens = self._tokenize(doc)
            length = len(tokens)
            self.doc_lengths.append(length)
            total_length += length
            counts: Dict[str, int] = {}
            for t in tokens:
                counts[t] = counts.get(t, 0) + 1
            self.doc_token_counts.append(counts)
            for t in counts:
                self.df[t] = self.df.get(t, 0) + 1
        self.avg_doc_len = (total_length / self.corpus_size) if self.corpus_size > 0 else 1.0

    def _tokenize(self, text: str) -> List[str]:
        return re.findall(r"\b\w{2,}\b", text.lower())

    def score(self, query: str) -> List[float]:
        """Calcola i punteggi BM25 per la query specificata."""
        q_tokens = self._tokenize(query)
        scores = [0.0] * self.corpus_size
        for term in q_tokens:
            if term not in self.df:
                continue
            df_t = self.df[term]
            idf = math.log(1.0 + (self.corpus_size - df_t + 0.5) / (df_t + 0.5))
            for i, counts in enumerate(self.doc_token_counts):
                tf = counts.get(term, 0)
                if tf > 0:
                    doc_len = self.doc_lengths[i]
                    num = tf * (self.k1 + 1.0)
                    denom = tf + self.k1 * (1.0 - self.b + self.b * (doc_len / self.avg_doc_len))
                    scores[i] += idf * (num / denom)
        return scores


def _light_stem_token(token: str) -> str:
    """Riduce un token alla radice morfologica preservando almeno 3 caratteri."""
    for suffix in ("zioni", "zione", "menti", "mento", "ando", "endo", "ing", "ed", "es", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            return token[: -len(suffix)]
    return token


def _extract_significant_terms(text: str) -> set[str]:
    """Estrae token e stem significativi di lunghezza almeno pari a 3 caratteri."""
    raw_tokens = re.findall(r"\b\w{3,}\b", (text or "").lower())
    if not raw_tokens:
        return set()
    filtered = [t for t in raw_tokens if t not in _LEXICAL_STOPWORDS] or raw_tokens
    terms: set[str] = set()
    for tok in filtered:
        terms.add(tok)
        stemmed = _light_stem_token(tok)
        if len(stemmed) >= 3:
            terms.add(stemmed)
        if len(tok) >= 5:
            terms.add(tok[:5])
    return terms


def _has_significant_overlap(query: str, doc_text: str) -> bool:
    """Verifica la presenza di almeno un token o stem significativo condiviso."""
    q_terms = _extract_significant_terms(query)
    if q_terms:
        return bool(q_terms & _extract_significant_terms(doc_text))
    q_short = set(re.findall(r"\b\w{2,}\b", (query or "").lower()))
    if not q_short:
        return False
    d_short = set(re.findall(r"\b\w{2,}\b", (doc_text or "").lower()))
    return bool(q_short & d_short)


def _has_opposite_polarity(text_a: str, text_b: str) -> bool:
    """Rileva polarita opposta tra regole affermative e negazioni."""
    toks_a = set(re.findall(r"\b\w+\b", (text_a or "").lower()))
    toks_b = set(re.findall(r"\b\w+\b", (text_b or "").lower()))
    neg_a = bool(toks_a & _POLARITY_NEGATIVE_TOKENS)
    neg_b = bool(toks_b & _POLARITY_NEGATIVE_TOKENS)
    if neg_a != neg_b:
        return True
    aff_a = bool(toks_a & _POLARITY_AFFIRMATIVE_TOKENS) and not neg_a
    aff_b = bool(toks_b & _POLARITY_AFFIRMATIVE_TOKENS) and not neg_b
    return (aff_a and neg_b) or (aff_b and neg_a)


class DenseEmbedder:
    """Generatore deterministico di vettori densi con Signed Feature Hashing SHA-256."""

    @staticmethod
    def vector_from_text(text: str, dim: int = 64) -> List[float]:
        """Converte il testo in un vettore L2 su tutte le dimensioni indipendenti."""
        if dim <= 0:
            return []
        vec = [0.0] * dim
        tokens = re.findall(r"\b\w+\b", (text or "").lower())
        if not tokens:
            return vec
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx1 = int.from_bytes(digest[0:8], "big") % dim
            sign1 = 1.0 if (digest[8] & 0x01) else -1.0
            vec[idx1] += sign1
            idx2 = int.from_bytes(digest[9:17], "big") % dim
            sign2 = 1.0 if (digest[17] & 0x01) else -1.0
            vec[idx2] += sign2
            stem = _light_stem_token(token)
            stem_key = stem if len(stem) >= 3 else (token[:5] if len(token) >= 5 else "")
            if stem_key and stem_key != token:
                s_dig = hashlib.sha256(f"st:{stem_key}".encode("utf-8")).digest()
                s_idx = int.from_bytes(s_dig[0:8], "big") % dim
                s_sign = 1.0 if (s_dig[8] & 0x01) else -1.0
                vec[s_idx] += 0.5 * s_sign
        norm = math.sqrt(sum(x * x for x in vec))
        if norm == 0.0:
            fb_dig = hashlib.sha256(tokens[0].encode("utf-8")).digest()
            vec[int.from_bytes(fb_dig[0:8], "big") % dim] = 1.0
            return vec
        return [x / norm for x in vec]

    @staticmethod
    def cosine_similarity(v1: Sequence[float], v2: Sequence[float]) -> float:
        """Calcola la similarita del coseno tra due vettori numerici."""
        if not v1 or not v2 or len(v1) != len(v2):
            return 0.0
        dot = sum(a * b for a, b in zip(v1, v2))
        norm1 = math.sqrt(sum(a * a for a in v1))
        norm2 = math.sqrt(sum(b * b for b in v2))
        if norm1 == 0.0 or norm2 == 0.0:
            return 0.0
        return max(-1.0, min(1.0, dot / (norm1 * norm2)))


class HybridRRFSearchEngine:
    """Motore di ricerca ibrido con Reciprocal Rank Fusion."""

    def __init__(self, k_rrf: float = RRF_K_CONSTANT) -> None:
        self.k_rrf = k_rrf

    def search(
        self,
        query: str,
        episodes: Sequence[MemoryEpisode],
        top_k: int = 5,
        vector_weight: float = 0.5,
        bm25_weight: float = 0.5,
    ) -> List[Tuple[MemoryEpisode, float]]:
        """Combina il ranking BM25 e vettoriale tramite la formula RRF."""
        if not episodes or not query or not query.strip():
            return []
        corpus = [f"{e.title} {e.content} {' '.join(e.tags)}" for e in episodes]
        bm25_scores = PureBM25(corpus).score(query)
        query_vec = DenseEmbedder.vector_from_text(query)
        dense_scores: List[float] = []
        for idx, e in enumerate(episodes):
            if not _has_significant_overlap(query, corpus[idx]):
                bm25_scores[idx] = 0.0
                dense_scores.append(0.0)
                continue
            vec = e.vector or DenseEmbedder.vector_from_text(f"{e.title} {e.content}")
            dense_scores.append(max(0.0, DenseEmbedder.cosine_similarity(query_vec, vec)))
        bm25_ranked = sorted(range(len(episodes)), key=lambda i: bm25_scores[i], reverse=True)
        bm25_rank_map = {idx: rank + 1 for rank, idx in enumerate(bm25_ranked)}
        dense_ranked = sorted(range(len(episodes)), key=lambda i: dense_scores[i], reverse=True)
        dense_rank_map = {idx: rank + 1 for rank, idx in enumerate(dense_ranked)}
        rrf_scores: List[Tuple[MemoryEpisode, float]] = []
        for idx, ep in enumerate(episodes):
            if bm25_scores[idx] <= 0.0 and dense_scores[idx] <= 0.0:
                continue
            r_bm25, r_vec = bm25_rank_map[idx], dense_rank_map[idx]
            score_rrf = (bm25_weight / (self.k_rrf + r_bm25)) + (vector_weight / (self.k_rrf + r_vec))
            rrf_scores.append((ep, score_rrf))
        rrf_scores.sort(key=lambda item: item[1], reverse=True)
        return rrf_scores[:top_k]
