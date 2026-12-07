# -*- coding: utf-8 -*-
"""Bootstrap unificato delle facciate CLI con supporto overlay .staging/[lanes/<id>/] e produzione."""

from __future__ import annotations

import importlib
import os
import sys
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union


def _is_shadowed_mod(
    mod_k: str, mod_obj: Any, prefix: str, stg_dir: str, norm_stg_pref: str
) -> bool:
    if mod_k == __name__ or not mod_k.startswith(prefix):
        return False
    mod_file = getattr(mod_obj, "__file__", None)
    if not mod_file or os.path.normcase(os.path.realpath(mod_file)).startswith(norm_stg_pref):
        return False
    rel_parts = mod_k[len(prefix):].split(".")
    return any(
        os.path.isfile(cand)
        for cand in (os.path.join(stg_dir, *rel_parts) + ".py", os.path.join(stg_dir, *rel_parts, "__init__.py"))
    )


def _evict_shadowed_submodules(pkg_name: str, stg_dir: str) -> None:
    """Rimuove da sys.modules i sottomoduli prod oscurati da stg_dir prima del reload."""
    norm_stg_pref = os.path.normcase(os.path.realpath(stg_dir)) + os.sep
    prefix = f"{pkg_name}."
    for mod_k, mod_obj in list(sys.modules.items()):
        if _is_shadowed_mod(mod_k, mod_obj, prefix, stg_dir, norm_stg_pref):
            sys.modules.pop(mod_k, None)


def _prepend_pkg_overlay(
    pkg_name: str, stg_dir: str, prod_dir: Optional[str] = None
) -> None:
    """Inserisce stg_dir in testa a __path__ ed assicura prod_dir come fallback."""
    if not os.path.isdir(stg_dir):
        return
    try:
        pkg_obj = importlib.import_module(pkg_name)
    except ImportError:
        return
    pkg_path = getattr(pkg_obj, "__path__", None)
    if isinstance(pkg_path, list):
        if stg_dir in pkg_path:
            if pkg_path[0] != stg_dir:
                pkg_path.remove(stg_dir)
                pkg_path.insert(0, stg_dir)
        else:
            pkg_path.insert(0, stg_dir)
        _evict_shadowed_submodules(pkg_name, stg_dir)
        if prod_dir and os.path.isdir(prod_dir):
            norm_prod = os.path.normcase(os.path.realpath(prod_dir))
            has_prod = any(
                os.path.normcase(os.path.realpath(p)) == norm_prod
                for p in pkg_path
                if p
            )
            if not has_prod:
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
    """Risolve la root del workspace per facciate in prod, .staging/scripts/ o .staging/lanes/<id>/scripts/."""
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


def init_nk_facade(facade_file: str, pkg: Optional[str] = None) -> str:
    """Configura sys.path e l'overlay __path__ di _internal per la facciata CLI."""
    script_dir, prod_scripts_dir, is_staged = _resolve_facade_dirs(facade_file)
    stg_sibling_dir = os.path.join(
        os.path.dirname(prod_scripts_dir), ".staging", "scripts"
    )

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

    cached_internal = sys.modules.get("_internal")
    if cached_internal is not None:
        cached_file = getattr(cached_internal, "__file__", "") or ""
        if cached_file:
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
                    k
                    for k in list(sys.modules)
                    if k == "_internal" or k.startswith("_internal.")
                ]:
                    sys.modules.pop(mod_k, None)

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


def resolve_facade_attr(
    mod_names: Sequence[str], name: str, default: Any = None
) -> Any:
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
    if any(id(item) == obj_id for item in registry):
        return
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
