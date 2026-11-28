"""Sottomoduli e registro facciata pure-stdlib per dast_sandbox_runner 1.0.0-Generation."""

from __future__ import annotations

import pkgutil
import sys
from typing import Any, List

from _internal.nk_common.facade_boot import register_facade_ref, resolve_registered_facade_attr

__path__ = pkgutil.extend_path(__path__, __name__)

_FACADE_MOD_NAMES: List[str] = ["dast_sandbox_runner", "scripts.dast_sandbox_runner"]
_FACADE_REFS: List[Any] = []


def register_facade_module(mod_name: str) -> None:
    """Registra il nome modulo e il riferimento facciata delegando a facade_boot."""
    if mod_name and mod_name not in _FACADE_MOD_NAMES:
        _FACADE_MOD_NAMES.insert(0, mod_name)
    if mod_name:
        register_facade_ref(_FACADE_REFS, sys.modules.get(mod_name))


def _facade_attr(name: str, default: Any) -> Any:
    """Delega la risoluzione facciata a nk_common.facade_boot.resolve_registered_facade_attr."""
    return resolve_registered_facade_attr(
        _FACADE_MOD_NAMES, name, default, registry=_FACADE_REFS
    )
