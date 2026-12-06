#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Diagnostica di manutenzione e auto-sanitizzazione per NK Hub Generation 1.0.0-Generation.
Modulo: preflight_health_check.py.
@domain_id: DOM-01
"""

from __future__ import annotations

import importlib
import os
import sys
from typing import Any, Dict, List, Optional

VERSION: str = "1.0.0-Generation"
DEFAULT_VERSION: str = VERSION

_SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
_PARENT_DIR = os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = os.path.dirname(_PARENT_DIR)
_GREAT_DIR = os.path.dirname(_GRAND_DIR)
if os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(_GRAND_DIR, "scripts")
elif os.path.basename(_GRAND_DIR) == "lanes" and os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
_PATH_CANDS = (_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)
for _cand_dir in _PATH_CANDS:
    if _cand_dir and _cand_dir not in sys.path and os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)
_STG_INT_DIR = os.path.join(_SCRIPT_DIR, "_internal")
_STG_NKC_DIR = os.path.join(_STG_INT_DIR, "nk_common")
if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and os.path.isdir(_STG_NKC_DIR):
    import _internal as _stg_int, _internal.nk_common as _stg_nkc

    for _pkg_obj, _stg_dir in ((_stg_int, _STG_INT_DIR), (_stg_nkc, _STG_NKC_DIR)):
        _cur_p = list(getattr(_pkg_obj, "__path__", ()))
        _pkg_obj.__path__ = [_stg_dir] + [p for p in _cur_p if os.path.normcase(p) != os.path.normcase(_stg_dir)]

from _internal.nk_common.facade_boot import init_nk_facade as _init_phc_facade, make_lazy_getattr  # noqa: E402

_init_phc_facade(__file__, pkg="preflight_health_check")

_LAZY_EXPORT_MAP: Dict[str, tuple[str, str]] = {
    "PreflightHealthChecker": ("_internal.preflight_health_check.checker", "PreflightHealthChecker"),
    "safe_remove_dir": ("_internal.preflight_health_check.cleanup_and_wal", "safe_remove_dir"),
    "safe_remove_file": ("_internal.preflight_health_check.cleanup_and_wal", "safe_remove_file"),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    """Risolve pigramente i simboli del pacchetto _internal/preflight_health_check."""
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def main(argv: Optional[List[str]] = None) -> int:
    """Punto di ingresso CLI delegato a _internal.preflight_health_check.cli."""
    return importlib.import_module("_internal.preflight_health_check.cli").main(argv)


if __name__ == "__main__":
    sys.exit(main())
