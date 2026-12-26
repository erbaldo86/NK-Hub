"""Submoduli interni, modelli Pydantic, cache atomica, snapshot markdown e query sottografo."""

from __future__ import annotations

import hashlib
import json
import os
import pkgutil
import tempfile
import time
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator

from _internal.nk_common.io import atomic_write_json, is_reparse_entry
from _internal.nk_common.paths import resolve_staging_dir
from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest
from _internal.nk_common.transcript_guards import estimate_tokens as _shared_estimate_tokens

__path__ = pkgutil.extend_path(__path__, __name__)

CACHE_SCHEMA_VERSION: str = "1.0.0-Generation"
DEFAULT_EXCLUDED_DIRS: Set[str] = {
    ".venv",
    ".git",
    "__pycache__",
    "node_modules",
    ".staging",
    ".pytest_cache",
    ".wal",
    ".next",
    "dist",
    "build",
    "coverage",
    "NK_External_Projects",
    "NK_Hub",
    "01_Agenti_Skill_e_Regole",
    "nk_docs_and_setup",
    "google-docs-mcp",
    "Output Business Keystone",
    "Antigravity model",
    "fonti",
    "scratch",
    "test_scratch",
    "System_Documentation",
}


class SymbolType(str, Enum):
    MODULE = "MODULE"
    CLASS = "CLASS"
    METHOD = "METHOD"
    FUNCTION = "FUNCTION"
    ASYNC_FUNCTION = "ASYNC_FUNCTION"
    CONSTANT = "CONSTANT"
    IMPORT = "IMPORT"
    TYPE_ALIAS = "TYPE_ALIAS"
    JS_COMPONENT = "JS_COMPONENT"
    CSS_RULE = "CSS_RULE"


class EdgeType(str, Enum):
    CALL = "CALL"
    INHERITANCE = "INHERITANCE"
    TYPE_REFERENCE = "TYPE_REFERENCE"
    IMPORT_USAGE = "IMPORT_USAGE"
    CONTAINMENT = "CONTAINMENT"


class SymbolNode(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)

    id: str = Field(description="Identificatore univoco qualificato del simbolo")
    name: str = Field(description="Nome breve del simbolo")
    symbol_type: SymbolType = Field(description="Categoria del simbolo di codice")
    module_path: str = Field(description="Percorso relativo del modulo o file")
    parent_id: Optional[str] = Field(default=None, description="ID del contenitore padre")
    line_start: int = Field(ge=1, description="Riga iniziale (1-indexed)")
    line_end: int = Field(ge=1, description="Riga finale (1-indexed)")
    signature: Optional[str] = Field(
        default=None, description="Rappresentazione completa della firma"
    )
    docstring: Optional[str] = Field(default=None, description="Docstring estratta")
    return_type: Optional[str] = Field(default=None, description="Annotazione del tipo di ritorno")
    is_async: bool = Field(default=False, description="Indica se la funzione risulta asincrona")
    raw_source: Optional[str] = Field(
        default=None, description="Frammento di codice sorgente originale"
    )

    @field_validator("symbol_type", mode="before")
    @classmethod
    def _coerce_symbol_type(cls, val: Any) -> Any:
        """Converte le chiavi o i valori str JSON in SymbolType preservando strict=True."""
        if isinstance(val, SymbolType):
            return val
        if isinstance(val, str):
            try:
                return SymbolType(val)
            except ValueError:
                if val in SymbolType.__members__:
                    return SymbolType[val]
        return val


class SymbolEdge(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)

    source_id: str = Field(description="ID del simbolo sorgente")
    target_id: str = Field(description="ID del simbolo destinazione")
    edge_type: EdgeType = Field(description="Categoria della relazione")
    weight: float = Field(default=1.0, ge=0.0, description="Peso dell'arco per PageRank")

    @field_validator("edge_type", mode="before")
    @classmethod
    def _coerce_edge_type(cls, val: Any) -> Any:
        """Converte le chiavi o i valori str JSON in EdgeType preservando strict=True."""
        if isinstance(val, EdgeType):
            return val
        if isinstance(val, str):
            try:
                return EdgeType(val)
            except ValueError:
                if val in EdgeType.__members__:
                    return EdgeType[val]
        return val


class SymbolGraph(BaseModel):
    model_config = ConfigDict(strict=True)

    nodes: Dict[str, SymbolNode] = Field(default_factory=dict, description="Mappa dei nodi per ID")
    edges: List[SymbolEdge] = Field(default_factory=list, description="Archi diretti tra simboli")
    adjacency_out: Dict[str, List[Tuple[str, float]]] = Field(
        default_factory=dict, description="Lista di adiacenza in uscita"
    )
    adjacency_in: Dict[str, List[Tuple[str, float]]] = Field(
        default_factory=dict, description="Lista di adiacenza in ingresso"
    )

    def add_node(self, node: SymbolNode) -> None:
        self.nodes[node.id] = node
        self.adjacency_out.setdefault(node.id, [])
        self.adjacency_in.setdefault(node.id, [])

    def add_edge(self, edge: SymbolEdge) -> None:
        self.edges.append(edge)
        self.adjacency_out.setdefault(edge.source_id, []).append((edge.target_id, edge.weight))
        self.adjacency_in.setdefault(edge.target_id, []).append((edge.source_id, edge.weight))


class PageRankResult(BaseModel):
    model_config = ConfigDict(strict=True)

    scores: Dict[str, float] = Field(description="Mappa ID simbolo e punteggio PageRank")
    ranked_symbols: List[Tuple[str, float]] = Field(description="Lista ordinata decrescente")
    iterations: int = Field(description="Numero di iterazioni fino a convergenza")
    converged: bool = Field(description="Indica se la convergenza sotto epsilon risulta raggiunta")


class RepoMapConfig(BaseModel):
    model_config = ConfigDict(strict=True)

    max_tokens: int = Field(
        default=1024, ge=128, le=4096, description="Tetto massimo del budget token"
    )
    mode: str = Field(
        default="auto", description="Modalita esecuzione: auto, mode_c, mode_b, mode_a"
    )
    cache_enabled: bool = Field(default=True, description="Abilita la cache atomica su disco")
    cache_dir: Optional[str] = Field(
        default=None, description="Directory personalizzata per la cache"
    )
    polyglot: bool = Field(default=True, description="Include contratti frontend JS/TS/CSS/HTML")
    focal_files: List[str] = Field(
        default_factory=list, description="Percorsi dei file focali target"
    )
    focal_symbols: List[str] = Field(
        default_factory=list, description="Nomi dei simboli focali target"
    )
    lane_id: Optional[str] = Field(
        default=None, description="ID lane opzionale per overlay .staging/lanes/<lane_id>/"
    )


class RepoMapResult(BaseModel):
    model_config = ConfigDict(strict=True)

    content: str = Field(description="Contenuto Markdown della Repo-Map")
    token_count: int = Field(description="Conteggio stimato dei token <= max_tokens")
    files_scanned: int = Field(description="Totale dei file analizzati o letti da cache")
    cached_hits: int = Field(description="Conteggio dei file serviti dalla cache incrementale")
    elapsed_ms: float = Field(description="Tempo totale di generazione in millisecondi")
    focal_files: List[str] = Field(default_factory=list, description="File focali prioritizzati")


def estimate_tokens(text: str) -> int:
    """Stima il numero di token delegando allo standard condiviso nk_common."""
    return _shared_estimate_tokens(text)


class AtomicCacheManager:
    """Gestisce lettura e scrittura atomica della cache in %TEMP%\\nk_diagnostics\\."""

    @classmethod
    def get_default_cache_path(
        cls,
        root_dir: Optional[Path | str] = None,
        *,
        lane_id: Optional[str] = None,
        polyglot: bool = True,
    ) -> Path:
        cache_dir = Path(tempfile.gettempdir()) / "nk_diagnostics"
        cache_dir.mkdir(parents=True, exist_ok=True)
        target_root = root_dir if root_dir is not None else Path.cwd()
        repo_hash = hashlib.sha256(
            os.path.realpath(str(target_root)).lower().encode("utf-8")
        ).hexdigest()[:12]
        clean_lane = str(lane_id).strip().lower() if lane_id else ""
        lane_suf = (
            f"_{hashlib.sha256(clean_lane.encode('utf-8')).hexdigest()[:8]}" if clean_lane else ""
        )
        poly_suf = "" if polyglot else "_py"
        return cache_dir / f"repo_map_cache_{repo_hash}{lane_suf}{poly_suf}.json"

    @classmethod
    def save_atomic(cls, payload: Dict[str, Any], cache_path: Path, max_retries: int = 8) -> bool:
        try:
            delays = [0.01 * (i + 1) for i in range(max(1, int(max_retries)))]
            ok, _ = atomic_write_json(
                cache_path,
                payload,
                indent=None,
                ensure_ascii=False,
                ensure_parent=True,
                delays=delays,
            )
            return ok
        except (OSError, ValueError, TypeError):
            return False

    @classmethod
    def load_safe(cls, cache_path: Path, max_retries: int = 5) -> Optional[Dict[str, Any]]:
        if not cache_path.exists():
            return None
        for attempt in range(max_retries):
            try:
                with open(cache_path, "r", encoding="utf-8-sig") as f:
                    return json.load(f)
            except (PermissionError, json.JSONDecodeError):
                time.sleep(0.01 * (2**attempt))
            except OSError:
                return None
        return None


class GraduatedSkillAdapter:
    """Fornisce la graduazione del budget token in base alla modalita e alla skill."""

    BLACKLIST = {"NK-Scribe-Memory", "NK-Agent-Instruction-Forge"}

    @classmethod
    def get_token_budget(cls, skill_name: str, speed_mode: str = "auto") -> int:
        if skill_name in cls.BLACKLIST:
            return 0
        mode = speed_mode.lower()
        if any(p in mode for p in ("generation_mode_c", "carbon_mode_c", "argon_mode_c")):
            return 512
        if any(p in mode for p in ("generation_mode_b", "carbon_mode_b", "argon_mode_b")):
            return 1500
        if any(p in mode for p in ("generation_mode_a", "carbon_mode_a", "argon_mode_a")):
            return 4000
        if "mode_c" in mode or "vibe" in mode:
            return 256
        if "mode_b" in mode or "fast" in mode:
            return 512
        return 1024


def export_markdown_snapshot(
    root_dir: Path, output_path: Path, max_tokens: int = 1100
) -> RepoMapResult:
    """Genera e scrive atomicamente lo snapshot canonico repo_map.md."""
    from _internal.ast_repo_mapper.generator import RepoMapGenerator
    from _internal.nk_common.io import atomic_write_text

    res = RepoMapGenerator.generate(
        root_dir=root_dir, config=RepoMapConfig(max_tokens=max_tokens, polyglot=True)
    )
    ok, err = atomic_write_text(output_path, res.content, encoding="utf-8", fsync_data=False)
    if not ok:
        raise OSError(err or f"Scrittura atomica snapshot repo_map fallita: {output_path}")
    return res


def _apply_deleted_tombstones_map(staging_root: Path, file_map: Dict[str, Path]) -> None:
    del_manifest = staging_root / ".deleted_files.json"
    if not (del_manifest.is_file() and not is_reparse_entry(del_manifest)):
        return
    try:
        for rel_del in parse_deleted_files_manifest(del_manifest):
            file_map.pop(str(rel_del).replace("\\", "/").lstrip("/"), None)
    except ValueError:
        return


def _collect_staging_subgraph_files(
    staging_root: Path,
    staging_excluded: Set[str],
    subgraph_exts: Set[str],
    file_map: Dict[str, Path],
    *,
    is_lane_dir: bool = False,
) -> None:
    """Raccoglie i file sorgente da .staging/ (o lane) applicando tombstones .deleted_files.json."""
    if not (staging_root.exists() and staging_root.is_dir()) or is_reparse_entry(staging_root):
        return
    for dirpath, dirnames, filenames in os.walk(staging_root, topdown=True, followlinks=False):
        dpath = Path(dirpath)
        is_staging_top = (not is_lane_dir) and dpath == staging_root
        dirnames[:] = [
            d
            for d in dirnames
            if d not in staging_excluded
            and not (is_staging_top and d == "lanes")
            and not is_reparse_entry(dpath / d)
        ]
        for fname in filenames:
            p = dpath / fname
            if p.suffix.lower() not in subgraph_exts or is_reparse_entry(p):
                continue
            try:
                rel_parts = p.relative_to(staging_root).parts
            except ValueError:
                rel_parts = p.parts
            if any(part in staging_excluded for part in rel_parts) or (
                not is_lane_dir and rel_parts and rel_parts[0] == "lanes"
            ):
                continue
            file_map[str(p.relative_to(staging_root)).replace("\\", "/")] = p
    _apply_deleted_tombstones_map(staging_root, file_map)


def _is_subgraph_cache_hit(c_entry: Any, file_path: Path) -> bool:
    """Verifica la validita della cache AST inclusi SHA-256, finestra racy-mtime e internal_deps."""
    from _internal.ast_repo_mapper.generator import internal_deps_still_valid, is_file_stamp_valid

    return bool(
        isinstance(c_entry, dict)
        and c_entry.get("abs_path") == str(file_path)
        and "nodes" in c_entry
        and "edges" in c_entry
        and "scope_calls" in c_entry
        and is_file_stamp_valid(
            file_path,
            c_entry.get("mtime_ns"),
            c_entry.get("size"),
            c_entry.get("sha256"),
            cached_at_ns=c_entry.get("cached_at_ns"),
        )
        and internal_deps_still_valid(c_entry)
    )


def _collect_subgraph_file_map(
    root_dir: Path,
    excluded_dirs: Set[str],
    subgraph_exts: Set[str],
    *,
    lane_id: Optional[str] = None,
) -> Dict[str, Path]:
    """Raccoglie tutti i file sorgente candidati da produzione e overlay .staging/[lanes/<id>/]."""
    file_map: Dict[str, Path] = {}
    for dirpath, dirnames, filenames in os.walk(root_dir, topdown=True, followlinks=False):
        dpath = Path(dirpath)
        dirnames[:] = [
            d for d in dirnames if d not in excluded_dirs and not is_reparse_entry(dpath / d)
        ]
        for fname in filenames:
            p = dpath / fname
            if p.suffix.lower() not in subgraph_exts or is_reparse_entry(p):
                continue
            try:
                rel_parts = p.relative_to(root_dir).parts
            except ValueError:
                rel_parts = p.parts
            if not any(part in excluded_dirs for part in rel_parts):
                file_map[str(p.relative_to(root_dir)).replace("\\", "/")] = p
    staging_root, norm_lane = resolve_staging_dir(root_dir, lane_id=lane_id)
    _collect_staging_subgraph_files(
        staging_root,
        excluded_dirs - {".staging"},
        subgraph_exts,
        file_map,
        is_lane_dir=(norm_lane is not None),
    )
    return file_map


def _load_cached_subgraph_entry(
    c_entry: Dict[str, Any],
    master_graph: Any,
    node_by_id: Dict[str, Any],
    scope_calls: Dict[str, Set[str]],
) -> None:
    """Idrata nodi, archi e scope_calls da un record cache validato."""
    for nd in c_entry.get("nodes", []):
        try:
            node = SymbolNode.model_validate(nd)
            master_graph.add_node(node)
            node_by_id[node.id] = node
        except (ValueError, TypeError):
            continue
    for ed in c_entry.get("edges", []):
        try:
            master_graph.add_edge(SymbolEdge.model_validate(ed))
        except (ValueError, TypeError):
            continue
    for sc_id, sc_list in c_entry.get("scope_calls", {}).items():
        scope_calls[sc_id] = set(sc_list)


def _parse_subgraph_file(
    file_path: Path,
    rel_str: str,
    content: str,
    root_dir: Path,
    master_graph: Any,
    node_by_id: Dict[str, Any],
    scope_calls: Dict[str, Set[str]],
    *,
    lane_id: Optional[str] = None,
) -> Tuple[List[Any], List[Any], Dict[str, Set[str]], List[List[Any]]]:
    """Estrae simboli Python o Polyglot da un file e li registra nel grafo."""
    from _internal.ast_repo_mapper.generator import extract_python_module_symbols
    from _internal.ast_repo_mapper.symbol_extractor import PolyglotExtractor

    if file_path.suffix.lower() == ".py":
        file_nodes, file_edges, raw_scope_calls, internal_deps = extract_python_module_symbols(
            file_path=file_path,
            rel_str=rel_str,
            content=content,
            root_dir=root_dir,
            lane_id=lane_id,
        )
    else:
        file_nodes = PolyglotExtractor.extract_symbols(rel_str, content)
        file_edges, raw_scope_calls = PolyglotExtractor.extract_call_edges(
            rel_str, content, file_nodes
        )
        internal_deps = []
    for node in file_nodes:
        master_graph.add_node(node)
        node_by_id[node.id] = node
    for sc_id, called_names in raw_scope_calls.items():
        scope_calls[sc_id] = set(called_names)
    for edge in file_edges:
        master_graph.add_edge(edge)
    return file_nodes, file_edges, raw_scope_calls, internal_deps


def _build_subgraph_from_files(
    file_map: Dict[str, Path],
    root_dir: Path,
    master_graph: Any,
    node_by_id: Dict[str, Any],
    scope_calls: Dict[str, Set[str]],
    *,
    lane_id: Optional[str] = None,
) -> None:
    """Popola il grafo simbolico usando cache incrementale atomica e parsing on-demand."""
    from _internal.ast_repo_mapper.generator import read_and_stamp_file

    cache_path = AtomicCacheManager.get_default_cache_path(root_dir, lane_id=lane_id)
    cached_payload = AtomicCacheManager.load_safe(cache_path)
    cached_files: Dict[str, Any] = (
        dict((cached_payload or {}).get("files", {}))
        if (cached_payload or {}).get("version") == CACHE_SCHEMA_VERSION
        else {}
    )
    cache_dirty = False
    for rel_str, file_path in sorted(file_map.items()):
        c_entry = cached_files.get(rel_str)
        if _is_subgraph_cache_hit(c_entry, file_path):
            _load_cached_subgraph_entry(c_entry, master_graph, node_by_id, scope_calls)
            continue
        try:
            content, (mtime_ns, size, sha256) = read_and_stamp_file(file_path)
        except OSError:
            continue
        file_nodes, file_edges, raw_sc, internal_deps = _parse_subgraph_file(
            file_path,
            rel_str,
            content,
            root_dir,
            master_graph,
            node_by_id,
            scope_calls,
            lane_id=lane_id,
        )
        cached_files[rel_str] = {
            "abs_path": str(file_path),
            "mtime_ns": mtime_ns,
            "size": size,
            "sha256": sha256,
            "cached_at_ns": time.time_ns(),
            "internal_deps": internal_deps,
            "nodes": [n.model_dump() for n in file_nodes],
            "edges": [e.model_dump() for e in file_edges],
            "scope_calls": {k: sorted(v) for k, v in raw_sc.items()},
        }
        cache_dirty = True
    if cache_dirty:
        AtomicCacheManager.save_atomic(
            {"version": CACHE_SCHEMA_VERSION, "files": cached_files}, cache_path
        )


def _find_matched_subgraph_nodes(master_graph: Any, target_sym: str) -> List[Any]:
    """Individua tutti i nodi definizione corrispondenti a target_sym escludendo gli IMPORT."""
    return [
        node
        for node in master_graph.nodes.values()
        if node.symbol_type != SymbolType.IMPORT
        and (
            node.name == target_sym
            or node.id == target_sym
            or node.id.endswith(f":{target_sym}")
            or node.id.endswith(f".{target_sym}")
        )
    ]


def _collect_subgraph_relations(
    master_graph: Any,
    node_by_id: Dict[str, Any],
    scope_calls: Dict[str, Set[str]],
    matched_ids: Set[str],
    matched_names: Set[str],
) -> Tuple[Set[str], Set[str]]:
    """Calcola gli insiemi caller_ids e callee_names dagli archi CALL e scope_calls."""
    caller_ids: Set[str] = set()
    callee_names: Set[str] = set()
    for edge in master_graph.edges:
        if edge.edge_type != EdgeType.CALL:
            continue
        if edge.target_id in matched_ids:
            caller_ids.add(edge.source_id)
        if edge.source_id in matched_ids:
            tgt_n = node_by_id.get(edge.target_id)
            callee_names.add(tgt_n.name if tgt_n else edge.target_id)
    for scope_id, called_set in scope_calls.items():
        if scope_id in matched_ids:
            callee_names.update(called_set)
        elif called_set & matched_names:
            caller_ids.add(scope_id)
    return caller_ids, callee_names


def _format_subgraph_callers_and_callees(
    master_graph: Any,
    node_by_id: Dict[str, Any],
    caller_ids: Set[str],
    callee_names: Set[str],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Formatta le liste ordinate di callers e callees del sottografo AST."""
    callers_list: List[Dict[str, Any]] = []
    for cid in sorted(caller_ids):
        cn = node_by_id.get(cid)
        callers_list.append(
            {
                "id": cn.id,
                "name": cn.name,
                "module_path": cn.module_path,
                "line_start": cn.line_start,
            }
            if cn
            else {"id": cid, "name": cid.split(":")[-1]}
        )
    callees_list: List[Dict[str, Any]] = []
    for cname in sorted(callee_names):
        cdefs = [
            n
            for n in master_graph.nodes.values()
            if n.name == cname and n.symbol_type != SymbolType.IMPORT
        ]
        if cdefs:
            callees_list.extend(
                {
                    "id": cd.id,
                    "name": cd.name,
                    "module_path": cd.module_path,
                    "line_start": cd.line_start,
                }
                for cd in cdefs
            )
        else:
            callees_list.append({"id": cname, "name": cname})
    return callers_list, callees_list


def query_symbol_subgraph(
    symbol_name: str,
    root: Optional[Path] = None,
    root_dir: Optional[Path] = None,
    lane_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Estrae definizioni, chiamanti (callers) e chiamati (callees) per un simbolo senza modificare
    repo_map.md.
    """
    from _internal.ast_repo_mapper.generator import RepoMapGenerator

    effective_root = root_dir if root_dir is not None else root
    root_path = (
        Path(effective_root).resolve() if effective_root is not None else Path(".").resolve()
    )
    target_sym = str(symbol_name or "").strip()
    if not target_sym:
        return {"symbol": "", "found": False, "definitions": [], "callers": [], "callees": []}
    file_map = _collect_subgraph_file_map(
        root_path,
        RepoMapGenerator.EXCLUDED_DIRS,
        {".py", ".js", ".ts", ".jsx", ".tsx", ".sql", ".prisma"},
        lane_id=lane_id,
    )
    master_graph = SymbolGraph()
    scope_calls: Dict[str, Set[str]] = {}
    node_by_id: Dict[str, Any] = {}
    _build_subgraph_from_files(
        file_map, root_path, master_graph, node_by_id, scope_calls, lane_id=lane_id
    )
    RepoMapGenerator._link_cross_module_edges(master_graph)
    RepoMapGenerator._link_cross_file_calls(master_graph, scope_calls)
    matched_nodes = _find_matched_subgraph_nodes(master_graph, target_sym)
    definitions: List[Dict[str, Any]] = [
        {
            "id": n.id,
            "name": n.name,
            "symbol_type": n.symbol_type.value
            if hasattr(n.symbol_type, "value")
            else str(n.symbol_type),
            "module_path": n.module_path,
            "line_start": n.line_start,
            "line_end": n.line_end,
            "signature": n.signature or n.name,
        }
        for n in matched_nodes
    ]
    caller_ids, callee_names = _collect_subgraph_relations(
        master_graph,
        node_by_id,
        scope_calls,
        {n.id for n in matched_nodes},
        {n.name for n in matched_nodes} | {target_sym},
    )
    callers_list, callees_list = _format_subgraph_callers_and_callees(
        master_graph, node_by_id, caller_ids, callee_names
    )
    return {
        "symbol": target_sym,
        "found": len(definitions) > 0,
        "definitions": definitions,
        "callers": callers_list,
        "callees": callees_list,
    }
