#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gate runtime leggero HookGateV2 per gli hook del ciclo di vita di NK Hub Generation 1.0.0-Generation.
Modulo: scripts/nk_hook_gate.py.
@domain_id: DOM-01
Usa solo la libreria standard Python con lazy loading per avvio veloce e zero crash cp1252.
"""

from __future__ import annotations

import os
import sys

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Optional, Sequence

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

_FACADE_INITIALIZED = False


def _ensure_facade_init() -> None:
    """Inizializza sys.path, overlay _internal e facade_boot solo quando necessario."""
    global _FACADE_INITIALIZED
    if _FACADE_INITIALIZED:
        return
    _stg_int_dir = os.path.join(_SCRIPT_DIR, "_internal")
    _stg_nkc_dir = os.path.join(_stg_int_dir, "nk_common")
    if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and os.path.isdir(_stg_nkc_dir):
        import _internal as _stg_int, _internal.nk_common as _stg_nkc

        for _pkg_obj, _stg_dir in ((_stg_int, _stg_int_dir), (_stg_nkc, _stg_nkc_dir)):
            _cur_p = list(getattr(_pkg_obj, "__path__", ()))
            _pkg_obj.__path__ = [_stg_dir] + [p for p in _cur_p if os.path.normcase(p) != os.path.normcase(_stg_dir)]
    from _internal.nk_common.facade_boot import init_nk_facade

    init_nk_facade(__file__, pkg="nk_hook_gate")
    _FACADE_INITIALIZED = True


if __name__ != "__main__":
    _ensure_facade_init()


if False:  # pragma: no cover: specchio statico export lazy per ast_guard_validator
    from _internal.nk_common.facade_boot import init_nk_facade
    from _internal.nk_hook_gate.ast_inline_guard import (
        extract_python_inline_c_payloads, inspect_python_source_mutations, inspect_script_file_ast,
    )
    from _internal.nk_hook_gate.ast_symtab import build_ast_symtab
    from _internal.nk_hook_gate.cli_dispatch import dispatch_hook_cli
    from _internal.nk_hook_gate.command_context import CommandContext, build_command_context
    from _internal.nk_hook_gate.constants import pre_command_gate
    from _internal.nk_hook_gate.pregate_json_cli import _HookCliArgs
    from _internal.nk_hook_gate.write_gate import _handle_write_gate, evaluate_pre_tool_use


def __dir__() -> list[str]:
    """Espone i simboli pubblici lazy della facciata HookGateV2."""
    _ensure_facade_init()
    from _internal.nk_hook_gate.facade_exports import get_lazy_export_map

    return sorted(set(globals()) | set(get_lazy_export_map()) | {"_LAZY_EXPORT_MAP"})


def __getattr__(name: str) -> Any:
    from _internal.nk_hook_gate.facade_exports import get_lazy_export_map, resolve_lazy_export

    if name == "_LAZY_EXPORT_MAP":
        val = get_lazy_export_map()
        globals()[name] = val
        return val
    mod_name = resolve_lazy_export(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    _ensure_facade_init()
    import importlib

    mod = importlib.import_module(mod_name)
    val = getattr(mod, name)
    if name != "_PREGATE_SENSITIVE":
        globals()[name] = val
    return val


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point CLI fast-path lazy senza argparse né pydantic."""
    from _internal.nk_hook_gate.pregate_fast import _try_pregate_ro_allow, _try_pregate_stop_fast
    from _internal.nk_hook_gate.pregate_json_cli import _parse_hook_cli_args

    args = _parse_hook_cli_args(argv)
    if (pre_rc := _try_pregate_ro_allow(args)) is not None:
        return pre_rc
    if (stop_rc := _try_pregate_stop_fast(args)) is not None:
        return stop_rc
    _ensure_facade_init()
    from _internal.nk_hook_gate.cli_dispatch import dispatch_hook_cli

    return dispatch_hook_cli(args)


if __name__ == "__main__":
    raise SystemExit(main())
