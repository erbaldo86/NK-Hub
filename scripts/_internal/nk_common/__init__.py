# -*- coding: utf-8 -*-
"""Pacchetto stdlib NK Hub: bootstrap facciate overlay, costanti e helper pure-stdlib."""

from __future__ import annotations

import ast
import copy
import importlib
import json
import math
import os
import pkgutil
import sys
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    FrozenSet,
    List,
    Mapping,
    Optional,
    Sequence,
    Set,
    Tuple,
    Union,
)

__path__ = pkgutil.extend_path(__path__, __name__)

VERSION: str = "1.0.0-Generation"
DEFAULT_MILESTONE_ID: str = "NK-HUB-1.0.0-UNIFIED-RELEASE"
PLACEHOLDER_MILESTONES: FrozenSet[str] = frozenset(
    (
        "Auto-Saved Milestone",
        "NK-ACS-AUTO",
        "2PC_PROMOTE",
        "NK-GEN-1.0.0",
        "NK-SUPER-PLAN-W0.1",
    )
)
CANONICAL_MODEL_PROFILES: Tuple[str, ...] = ("generation", "standard")
SUPPORTED_MODEL_PROFILES: Tuple[str, ...] = (
    "neon",
    "generation",
    "carbon",
    "carbon_gen",
    "pro",
    "flash",
    "argon",
    "standard",
)
HIGH_CAPACITY_PROFILES: Tuple[str, ...] = (
    "neon",
    "generation",
    "carbon",
    "carbon_gen",
    "pro",
    "argon",
)
NK_MANDATORY_HUB_LOCKS: Tuple[str, ...] = (
    "oracle_lock.json",
    "oracle_lock_holdout.json",
    "governance_lock.json",
)
NK_LOCK_FILENAMES: Tuple[str, ...] = NK_MANDATORY_HUB_LOCKS + (
    "tensor_rsi_lock.json",
    "tests_holdout_lock.json",
)
LEGACY_ONBOARDING_TRIGGERS: Tuple[str, ...] = (
    "avvia ambiente nk",
    "avvia nk hub",
    "avvia nk",
    "avvia hub",
    "start nk",
    "start hub",
    "attiva nk",
    "attiva ambiente nk",
)
GENERATION_ONBOARDING_TRIGGERS: Tuple[str, ...] = (
    "avvia generation",
    "avvia nk generation",
    "avvia nk hub generation",
    "avvia ambiente generation",
    "start generation",
    "start nk generation",
    "attiva generation",
    "attiva ambiente generation",
)
ONBOARDING_TRIGGERS: Tuple[str, ...] = LEGACY_ONBOARDING_TRIGGERS + GENERATION_ONBOARDING_TRIGGERS
ONBOARDING_ALIASES: Tuple[str, ...] = ("nk hub", "nk_hub", "nkab")
ALL_ONBOARDING_TRIGGERS: Tuple[str, ...] = ONBOARDING_TRIGGERS + ONBOARDING_ALIASES
HALLUCINATED_SCRIPT_DENYLIST: Tuple[str, ...] = (
    "atomic_2pc_commit.py",
    "nk_2pc_promoter.py",
    "nk_2pc_commit.py",
    "nk_ast_guard.py",
    "nk_ast_mapper.py",
    "nk_memory_engine.py",
    "nk_memory_compactor.py",
    "nk_oracle_lock.py",
    "nk_quality_ratchet.py",
    "nk_rsi_engine.py",
    "nk_sbfl_engine.py",
    "nk_sast_scanner.py",
    "nk_dast_runner.py",
    "nk_prompt_linter.py",
    "nk_ste100_validator.py",
    "nk_mutation_runner.py",
    "agent_Context_Rot_Sentinel.py",
    "bootstrap_nk_hub_scaffold.py",
    "context_pruner.py",
    "generate_golden_tests.py",
    "goal_checkpoint_engine.py",
    "knowledge_graph_engine.py",
    "micro_ui_hud_renderer.py",
    "nk_Dag_Orchestrator.py",
    "nk_genome_validator.py",
    "nk_git_Engine.py",
    "nk_ipc_pointer_engine.py",
    "nk_Mutation_Scorer.py",
    "nk_Prompt_Gate.py",
    "owasp_sast_scanner.py",
    "sbfl_ochiai_localizer.py",
    "telemetry_logger.py",
)

_THRESHOLDS_CANON_REL = Path("nk_genome/configs/saturation_thresholds.json")
_THRESHOLDS_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}


def _is_shadowed_mod(
    mod_k: str, mod_obj: Any, prefix: str, stg_dir: str, norm_stg_pref: str
) -> bool:
    if mod_k == __name__ or not mod_k.startswith(prefix):
        return False
    mod_file = getattr(mod_obj, "__file__", None)
    if not mod_file or os.path.normcase(os.path.realpath(mod_file)).startswith(norm_stg_pref):
        return False
    rel_parts = mod_k[len(prefix) :].split(".")
    return any(
        os.path.isfile(cand)
        for cand in (
            os.path.join(stg_dir, *rel_parts) + ".py",
            os.path.join(stg_dir, *rel_parts, "__init__.py"),
        )
    )


def _evict_shadowed_submodules(pkg_name: str, stg_dir: str) -> None:
    """Rimuove da sys.modules i sottomoduli prod oscurati da stg_dir prima del reload."""
    norm_stg_pref = os.path.normcase(os.path.realpath(stg_dir)) + os.sep
    prefix = f"{pkg_name}."
    for mod_k, mod_obj in list(sys.modules.items()):
        if _is_shadowed_mod(mod_k, mod_obj, prefix, stg_dir, norm_stg_pref):
            sys.modules.pop(mod_k, None)


def _prepend_pkg_overlay(pkg_name: str, stg_dir: str, prod_dir: Optional[str] = None) -> None:
    """Inserisce stg_dir in testa a __path__ ed assicura prod_dir come fallback."""
    if not os.path.isdir(stg_dir):
        return
    try:
        pkg_obj = importlib.import_module(pkg_name)
    except ImportError:
        return
    pkg_path = getattr(pkg_obj, "__path__", None)
    if not isinstance(pkg_path, list):
        return
    if stg_dir in pkg_path:
        if pkg_path[0] != stg_dir:
            pkg_path.remove(stg_dir)
            pkg_path.insert(0, stg_dir)
    else:
        pkg_path.insert(0, stg_dir)
    _evict_shadowed_submodules(pkg_name, stg_dir)
    if prod_dir and os.path.isdir(prod_dir):
        norm_prod = os.path.normcase(os.path.realpath(prod_dir))
        if not any(os.path.normcase(os.path.realpath(p)) == norm_prod for p in pkg_path if p):
            pkg_path.append(prod_dir)


def _resolve_facade_dirs(facade_file: str) -> tuple[str, str, bool]:
    script_dir = os.path.dirname(os.path.realpath(facade_file))
    parent_dir = os.path.dirname(script_dir)
    grand_dir = os.path.dirname(parent_dir)
    great_dir = os.path.dirname(grand_dir)
    if os.path.basename(parent_dir) == ".staging":
        return script_dir, os.path.join(grand_dir, "scripts"), True
    if os.path.basename(grand_dir) == "lanes" and os.path.basename(great_dir) == ".staging":
        return script_dir, os.path.join(os.path.dirname(great_dir), "scripts"), True
    return script_dir, script_dir, False


def resolve_facade_workspace_root(facade_file: Union[str, os.PathLike[str]]) -> str:
    """Risolve la root del workspace per facciate in prod, .staging/scripts/ o
    .staging/lanes/<id>/scripts/.
    """
    _, prod_scripts_dir, _ = _resolve_facade_dirs(os.fspath(facade_file))
    return os.path.dirname(prod_scripts_dir)


def make_lazy_getattr(
    export_map: Mapping[str, Union[str, Tuple[str, str]]],
    mod_globals: Dict[str, Any],
    mod_name: str,
) -> Callable[[str], Any]:
    """Crea una funzione __getattr__ lazy per facciate supportando mapping str o (mod, attr)."""

    def _lazy_getattr(name: str) -> Any:
        target = export_map.get(name)
        if target is None:
            raise AttributeError(f"module {mod_name!r} has no attribute {name!r}")
        tgt_mod, tgt_attr = target if isinstance(target, tuple) else (target, name)
        val = getattr(importlib.import_module(tgt_mod), tgt_attr)
        mod_globals[name] = val
        return val

    return _lazy_getattr


def _configure_facade_sys_path(
    script_dir: str, prod_scripts_dir: str, stg_sibling_dir: str, is_staged: bool
) -> None:
    for cand_str in (script_dir, prod_scripts_dir):
        if os.path.exists(cand_str) and cand_str not in sys.path:
            sys.path.append(cand_str)
    if os.path.exists(prod_scripts_dir):
        if prod_scripts_dir in sys.path:
            sys.path.remove(prod_scripts_dir)
        insert_idx = 0
        norm_stg = os.path.normcase(os.path.realpath(stg_sibling_dir))
        for idx, entry in enumerate(sys.path):
            if entry and os.path.normcase(os.path.realpath(entry)) == norm_stg:
                insert_idx = idx + 1
                break
        sys.path.insert(insert_idx, prod_scripts_dir)
    if is_staged and os.path.exists(script_dir):
        if script_dir in sys.path:
            sys.path.remove(script_dir)
        sys.path.insert(0, script_dir)


def _evict_foreign_internal_cache(
    script_dir: str, prod_scripts_dir: str, stg_sibling_dir: str
) -> None:
    cached_internal = sys.modules.get("_internal")
    if cached_internal is None:
        return
    cached_file = getattr(cached_internal, "__file__", "") or ""
    if not cached_file:
        return
    cached_root_norm = os.path.normcase(
        os.path.dirname(os.path.dirname(os.path.realpath(cached_file)))
    )
    allowed_roots = {
        os.path.normcase(script_dir),
        os.path.normcase(prod_scripts_dir),
        os.path.normcase(os.path.realpath(stg_sibling_dir)),
    }
    if cached_root_norm not in allowed_roots:
        for mod_k in [
            k for k in list(sys.modules) if k == "_internal" or k.startswith("_internal.")
        ]:
            sys.modules.pop(mod_k, None)


def init_nk_facade(facade_file: str, pkg: Optional[str] = None) -> str:
    """Configura sys.path e l'overlay __path__ di _internal per la facciata CLI."""
    script_dir, prod_scripts_dir, is_staged = _resolve_facade_dirs(facade_file)
    stg_sibling_dir = os.path.join(os.path.dirname(prod_scripts_dir), ".staging", "scripts")
    _configure_facade_sys_path(script_dir, prod_scripts_dir, stg_sibling_dir, is_staged)
    _evict_foreign_internal_cache(script_dir, prod_scripts_dir, stg_sibling_dir)

    stg_internal_dir = os.path.join(script_dir, "_internal")
    prod_internal_dir = os.path.join(prod_scripts_dir, "_internal")
    if script_dir != prod_scripts_dir and os.path.isdir(stg_internal_dir):
        _prepend_pkg_overlay("_internal", stg_internal_dir, prod_internal_dir)
        _prepend_pkg_overlay(
            "_internal.nk_common",
            os.path.join(stg_internal_dir, "nk_common"),
            os.path.join(prod_internal_dir, "nk_common"),
        )
        if pkg:
            _prepend_pkg_overlay(
                f"_internal.{pkg}",
                os.path.join(stg_internal_dir, pkg),
                os.path.join(prod_internal_dir, pkg),
            )
    return prod_scripts_dir


def resolve_facade_attr(mod_names: Sequence[str], name: str, default: Any = None) -> Any:
    """Risolve un attributo da moduli facciata in sys.modules preservando monkeypatch."""
    for mod_name in mod_names:
        mod = sys.modules.get(mod_name)
        if mod is None:
            continue
        try:
            mod_items = vars(mod).copy().items()
        except TypeError:
            continue
        for key, val in mod_items:
            if key == name:
                return val
    return default


def register_facade_ref(registry: List[Any], module_obj: Any) -> None:
    """Registra un riferimento modulo facciata nella lista evitando duplicati per id."""
    if module_obj is None:
        return
    obj_id = id(module_obj)
    if not any(id(item) == obj_id for item in registry):
        registry.append(module_obj)


def iter_registered_facades(
    mod_names: Sequence[str], registry: Optional[Sequence[Any]] = None
) -> List[Any]:
    """Restituisce tutte le istanze uniche delle facciate attive da sys.modules e registry."""
    found: List[Any] = []
    seen_ids: set[int] = set()
    for mod_name in mod_names:
        mod = sys.modules.get(mod_name)
        if mod is not None and id(mod) not in seen_ids:
            seen_ids.add(id(mod))
            found.append(mod)
    if registry:
        for mod in registry:
            if mod is not None and id(mod) not in seen_ids:
                seen_ids.add(id(mod))
                found.append(mod)
    return found


def resolve_registered_facade_attr(
    mod_names: Sequence[str],
    name: str,
    default: Any = None,
    *,
    registry: Optional[Sequence[Any]] = None,
) -> Any:
    """Risolve un attributo dalle facciate attive in sys.modules e registry."""
    for mod in iter_registered_facades(mod_names, registry=registry):
        try:
            mod_items = vars(mod).copy().items()
        except TypeError:
            continue
        for key, val in mod_items:
            if key == name:
                return val
    return default


def sync_facade_attr(
    mod_names: Sequence[str],
    name: str,
    value: Any,
    *,
    registry: Optional[Sequence[Any]] = None,
) -> None:
    """Propaga il valore di un attributo verso tutte le istanze attive della facciata."""
    for mod in iter_registered_facades(mod_names, registry=registry):
        setattr(mod, name, value)


def parse_deleted_files_manifest(manifest_path: Union[str, Path]) -> List[str]:
    """Delega pigramente al parser SSOT senza importare tas_ssot_io all'avvio."""
    from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest as _impl

    return _impl(manifest_path)


def _safe_pos_int(val: Any, default: int) -> int:
    """Converte un valore in intero positivo usando il valore predefinito su errore."""
    if isinstance(val, bool):
        return default
    try:
        parsed = int(val)
        return parsed if parsed > 0 else default
    except (TypeError, ValueError):
        return default


def _apply_profile_aliases(profiles: Dict[str, Any], aliases: Any) -> None:
    if not isinstance(aliases, dict):
        return
    for alias_k, target_k in aliases.items():
        a_key, t_key = str(alias_k).strip().lower(), str(target_k).strip().lower()
        target_cfg = profiles.get(t_key) if a_key and t_key else None
        if isinstance(target_cfg, dict) and not isinstance(profiles.get(a_key), dict):
            profiles[a_key] = copy.deepcopy(target_cfg)


def _alias_generation_profile(data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Espande profile_aliases verso i 2 profili canonici (generation/standard) preservando simmetria.
    """
    out = copy.deepcopy(data)
    profiles = out.get("profiles")
    if not isinstance(profiles, dict):
        return out
    _apply_profile_aliases(profiles, out.get("profile_aliases"))
    carb, gen = profiles.get("carbon"), profiles.get("generation")
    if isinstance(carb, dict) and not isinstance(gen, dict):
        profiles["generation"] = copy.deepcopy(carb)
    elif isinstance(gen, dict) and not isinstance(carb, dict):
        profiles["carbon"] = copy.deepcopy(gen)
    return out


def load_saturation_thresholds(
    thresholds_path: Optional[Path] = None,
    workspace_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Carica saturation_thresholds.json in sola stdlib dal percorso canonico."""
    from _internal.nk_common.paths import resolve_workspace_root

    base_root = (
        Path(workspace_root).resolve()
        if workspace_root is not None
        else Path(resolve_workspace_root(__file__)).resolve()
    )
    candidates = (
        (Path(thresholds_path),)
        if thresholds_path is not None
        else (
            base_root / ".staging" / _THRESHOLDS_CANON_REL,
            base_root / _THRESHOLDS_CANON_REL,
        )
    )
    for cand in candidates:
        try:
            if not cand.is_file():
                continue
            st = cand.stat()
            ckey = str(cand)
            cached = _THRESHOLDS_CACHE.get(ckey)
            if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                return copy.deepcopy(cached[2])
            data = json.loads(cand.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                normalized = _alias_generation_profile(data)
                _THRESHOLDS_CACHE[ckey] = (st.st_mtime_ns, st.st_size, normalized)
                return copy.deepcopy(normalized)
        except (OSError, UnicodeDecodeError, ValueError):
            continue
    return {}


def load_deleted_files(
    workspace_root: Optional[Union[str, Path]] = None,
    deleted_manifest: Optional[Union[str, Path]] = None,
) -> Set[str]:
    """Carica in modo fail-safe .deleted_files.json delegando al parser SSOT."""
    from _internal.nk_common.paths import normalize_rel_path, resolve_workspace_root
    from _internal.nk_common.tas_ssot_io import parse_deleted_files_manifest as _parse_del

    if deleted_manifest is not None:
        manifest_path = Path(deleted_manifest)
    else:
        base_root = (
            Path(workspace_root).resolve()
            if workspace_root is not None
            else Path(resolve_workspace_root(__file__)).resolve()
        )
        manifest_path = base_root / ".staging" / ".deleted_files.json"
    try:
        items = _parse_del(manifest_path)
    except (OSError, ValueError):
        return set()
    return {norm for raw in items if (norm := normalize_rel_path(raw))}


def unpack_shard_intent_table(raw_intent_tbl: Any) -> Dict[str, Any]:
    """Espande il formato raggruppato _routes mantenendo eventuali voci dirette."""
    unpacked: Dict[str, Any] = {}
    if not isinstance(raw_intent_tbl, dict):
        return unpacked
    routes_grp = raw_intent_tbl.get("_routes")
    if isinstance(routes_grp, list):
        for item in routes_grp:
            if isinstance(item, list) and len(item) >= 3 and isinstance(item[2], list):
                for kw in item[2]:
                    unpacked[str(kw)] = [str(item[0]), str(item[1])]
    for kw, entry in raw_intent_tbl.items():
        if kw != "_routes":
            unpacked[kw] = entry
    return unpacked


def classify_decorator_role(stmt: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Estrae il ruolo accessor (@property, setter, deleter, getter) dai decoratori."""
    for dec in stmt.decorator_list:
        if isinstance(dec, ast.Name) and dec.id == "property":
            return "property"
        if isinstance(dec, ast.Attribute) and dec.attr in ("setter", "deleter", "getter"):
            return dec.attr
    return ""


def is_valid_finite_score(val: Any) -> Optional[float]:
    """Convalida un valore numerico finito escludendo i booleani."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    num = float(val)
    return num if math.isfinite(num) else None


def _step_double_q(
    cmd_str: str, idx: int, n: int, curr: List[str], ps_backtick: bool
) -> Tuple[int, bool]:
    ch = cmd_str[idx]
    curr.append(ch)
    if ch == "\\" and idx + 1 < n and cmd_str[idx + 1] in ('"', "\\"):
        curr.append(cmd_str[idx + 1])
        return idx + 2, True
    if ps_backtick and ch == "`" and idx + 1 < n:
        curr.append(cmd_str[idx + 1])
        return idx + 2, True
    return idx + 1, (ch != '"')


def _step_single_q_raw(cmd_str: str, idx: int, n: int) -> Tuple[int, bool]:
    if cmd_str[idx] == "'":
        if idx + 1 < n and cmd_str[idx + 1] == "'":
            return idx + 2, True
        return idx + 1, False
    return idx + 1, True


def _flush_seg(curr: List[str], segments: List[str]) -> List[str]:
    if seg := "".join(curr).strip():
        segments.append(seg)
    return []


def _consume_separator(
    cmd_str: str,
    idx: int,
    n: int,
    curr: List[str],
    segments: List[str],
    split_single_ampersand: bool,
) -> Optional[Tuple[int, List[str]]]:
    ch = cmd_str[idx]
    if ch in (";", "\n", "\r", "|"):
        step = 2 if (ch == "|" and idx + 1 < n and cmd_str[idx + 1] == "|") else 1
        return idx + step, _flush_seg(curr, segments)
    if ch == "&" and idx + 1 < n and cmd_str[idx + 1] == "&":
        return idx + 2, _flush_seg(curr, segments)
    if split_single_ampersand and ch == "&" and (idx == 0 or cmd_str[idx - 1] not in (">", "<")):
        return idx + 1, (_flush_seg(curr, segments) or ["&"])
    return None


def split_shell_segments(
    cmd_str: str,
    *,
    here_string_consumer: Optional[Callable[[str, int, int], Optional[int]]] = None,
    split_single_ampersand: bool = False,
    ps_backtick_in_double: bool = False,
) -> List[str]:
    """Divide il comando su separatori shell non quotati (; | || && newline e opzionale &)."""
    if not cmd_str:
        return []
    segments: List[str] = []
    curr: List[str] = []
    in_single, in_double, idx, n = False, False, 0, len(cmd_str)
    while idx < n:
        ch = cmd_str[idx]
        if in_single:
            nxt, in_single = _step_single_q_raw(cmd_str, idx, n)
            curr.append(cmd_str[idx:nxt])
            idx = nxt
            continue
        if in_double:
            idx, in_double = _step_double_q(cmd_str, idx, n, curr, ps_backtick_in_double)
            continue
        if (
            here_string_consumer is not None
            and (hs_end := here_string_consumer(cmd_str, idx, n)) is not None
        ):
            curr.append(cmd_str[idx:hs_end])
            idx = hs_end
            continue
        if ch in ("'", '"'):
            in_single, in_double = (ch == "'"), (ch == '"')
            curr.append(ch)
            idx += 1
            continue
        if (
            sep_res := _consume_separator(cmd_str, idx, n, curr, segments, split_single_ampersand)
        ) is not None:
            idx, curr = sep_res
            continue
        curr.append(ch)
        idx += 1
    _flush_seg(curr, segments)
    return segments


__all__ = [
    "ALL_ONBOARDING_TRIGGERS",
    "CANONICAL_MODEL_PROFILES",
    "DEFAULT_MILESTONE_ID",
    "GENERATION_ONBOARDING_TRIGGERS",
    "HALLUCINATED_SCRIPT_DENYLIST",
    "HIGH_CAPACITY_PROFILES",
    "LEGACY_ONBOARDING_TRIGGERS",
    "NK_LOCK_FILENAMES",
    "NK_MANDATORY_HUB_LOCKS",
    "ONBOARDING_ALIASES",
    "ONBOARDING_TRIGGERS",
    "PLACEHOLDER_MILESTONES",
    "SUPPORTED_MODEL_PROFILES",
    "VERSION",
    "classify_decorator_role",
    "init_nk_facade",
    "is_valid_finite_score",
    "iter_registered_facades",
    "load_deleted_files",
    "load_saturation_thresholds",
    "make_lazy_getattr",
    "parse_deleted_files_manifest",
    "register_facade_ref",
    "resolve_facade_attr",
    "resolve_facade_workspace_root",
    "resolve_registered_facade_attr",
    "split_shell_segments",
    "sync_facade_attr",
    "unpack_shard_intent_table",
]
