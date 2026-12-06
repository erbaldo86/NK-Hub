#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Scaffolder deterministico per progetti esterni di NK Hub Generation 1.0.0-Generation.
Modulo: scripts/external_project_scaffolder.py.
@domain_id: DOM-02
Impedisce la creazione di progetti dentro NK-Hub ([RULE-PROJECT-ISOLATION]) e crea la Pentad Sovrana 4+1 in nk_genome/.
"""

from __future__ import annotations

import importlib
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

__nk_domain__: str = "DOM-02"
__nk_role__: str = "facade"
__nk_facade__: str = "external_project_scaffolder"

_CLI_FLAGS: Tuple[str, ...] = (
    "--dry-run",
    "--force",
    "--json",
    "--name",
    "--retrofit",
    "--target",
)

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

from _internal.nk_common.facade_boot import init_nk_facade, make_lazy_getattr  # noqa: E402

init_nk_facade(__file__, pkg="external_project_scaffolder")

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "SCAFFOLDER_VERSION": ("_internal.external_project_scaffolder.templates", "SCAFFOLDER_VERSION"),
    "_scripts_dir": ("_internal.external_project_scaffolder.templates", "_scripts_dir"),
    "_workspace_root": ("_internal.external_project_scaffolder.templates", "_workspace_root"),
    "_is_symlink_or_reparse": ("_internal.external_project_scaffolder.templates", "_is_symlink_or_reparse"),
    "ExternalProjectScaffolder": ("_internal.external_project_scaffolder.scaffolder_cli", "ExternalProjectScaffolder"),
    "_build_cli_parser": ("_internal.external_project_scaffolder.scaffolder_cli", "_build_cli_parser"),
    "reconfigure_streams": ("_internal.nk_common.paths", "reconfigure_streams"),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    """Risolve pigramente i simboli esportati da _internal.external_project_scaffolder."""
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    """Elenca i simboli pubblici ed esportati pigramente dalla facciata."""
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Punto di ingresso CLI per lo scaffolder dei progetti esterni."""
    init_nk_facade(__file__, pkg="external_project_scaffolder")
    return importlib.import_module(
        "_internal.external_project_scaffolder.scaffolder_cli"
    ).main(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
