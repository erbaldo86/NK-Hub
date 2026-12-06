# -*- coding: utf-8 -*-
"""Pacchetto interno per il facade platform_runner e i relativi helper pure-stdlib."""

from __future__ import annotations

import pkgutil
from typing import Any, Tuple

from _internal.nk_common.facade_boot import resolve_facade_attr

__path__ = pkgutil.extend_path(__path__, __name__)

_FACADE_MOD_NAMES: Tuple[str, ...] = (
    "platform_runner",
    "scripts.platform_runner",
)


def _facade_attr(attr_name: str, default: Any) -> Any:
    """Delega la risoluzione degli attributi della facciata a facade_boot."""
    return resolve_facade_attr(_FACADE_MOD_NAMES, attr_name, default)
