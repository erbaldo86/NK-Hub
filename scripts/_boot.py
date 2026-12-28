#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib (-I -S) staging-overlay and facade bootstrap helper for NK Hub CLIs.
"""Bootstrap compatto pure-stdlib (-I -S) per le facciate CLI di NK Hub Generation."""

from __future__ import annotations

import os
import sys
from typing import Optional, Tuple


def resolve_prod_scripts_dir(facade_file: str) -> Tuple[str, str, bool]:
    """Restituisce (script_dir, prod_scripts_dir, is_staged) per prod, .staging/ o lane."""
    script_dir = os.path.dirname(os.path.realpath(facade_file))
    parent_dir = os.path.dirname(script_dir)
    grand_dir = os.path.dirname(parent_dir)
    great_dir = os.path.dirname(grand_dir)
    if os.path.basename(parent_dir) == ".staging":
        return script_dir, os.path.join(grand_dir, "scripts"), True
    if os.path.basename(grand_dir) == "lanes" and os.path.basename(great_dir) == ".staging":
        return script_dir, os.path.join(os.path.dirname(great_dir), "scripts"), True
    return script_dir, script_dir, False


def _prepend_pkg_path(pkg_obj: object, stg_dir: str) -> None:
    cur_p = list(getattr(pkg_obj, "__path__", ()))
    pkg_obj.__path__ = [stg_dir] + [
        p for p in cur_p if os.path.normcase(p) != os.path.normcase(stg_dir)
    ]


def _evict_prod_nkc(stg_nkc_dir: str) -> None:
    if not os.path.isfile(os.path.join(stg_nkc_dir, "__init__.py")):
        return
    cached = sys.modules.get("_internal.nk_common")
    c_file = (
        os.path.normcase(os.path.realpath(getattr(cached, "__file__", "") or ""))
        if cached is not None
        else ""
    )
    if cached is not None and not c_file.startswith(
        os.path.normcase(os.path.realpath(stg_nkc_dir)) + os.sep
    ):
        for mod_k in [
            k
            for k in list(sys.modules)
            if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")
        ]:
            sys.modules.pop(mod_k, None)


def boot_facade(facade_file: str, pkg: Optional[str] = None) -> str:
    """Configura sys.path, overlay _internal e init_nk_facade in modo unificato."""
    script_dir, prod_scripts_dir, _ = resolve_prod_scripts_dir(facade_file)
    cands = (
        (prod_scripts_dir,) if script_dir == prod_scripts_dir else (prod_scripts_dir, script_dir)
    )
    for cand_dir in cands:
        if (
            cand_dir
            and cand_dir not in sys.path
            and (os.path.isdir(cand_dir) or ".pyz" in cand_dir.lower())
        ):
            sys.path.insert(0, cand_dir)
    stg_int_dir = os.path.join(script_dir, "_internal")
    stg_nkc_dir = os.path.join(stg_int_dir, "nk_common")
    if script_dir != prod_scripts_dir and os.path.isdir(stg_nkc_dir):
        import _internal as _stg_int

        _prepend_pkg_path(_stg_int, stg_int_dir)
        _evict_prod_nkc(stg_nkc_dir)
        import _internal.nk_common as _stg_nkc

        _prepend_pkg_path(_stg_nkc, stg_nkc_dir)
    from _internal.nk_common import init_nk_facade

    return init_nk_facade(facade_file, pkg=pkg)


__all__ = [
    "boot_facade",
    "resolve_prod_scripts_dir",
]
