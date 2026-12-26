# -*- coding: utf-8 -*-
"""Pacchetto interno dei sottomoduli estratti per NK Hub Generation 1.0.0-Generation."""

from __future__ import annotations

import os
import sys


def _extend_pkg_path(pkg_path: list[str], pkg_name: str) -> list[str]:
    """Estende __path__ dando priorita all'ordine sys.path (overlay .staging prima di prod)."""
    rel = os.path.join(*pkg_name.split("."))
    out: list[str] = []
    seen: set[str] = set()
    for entry in sys.path:
        if isinstance(entry, str) and entry and os.path.isdir(entry):
            cand = os.path.join(entry, rel)
            key = os.path.normcase(os.path.realpath(cand))
            if os.path.isdir(cand) and key not in seen:
                seen.add(key)
                out.append(cand)
    for orig in pkg_path:
        key = os.path.normcase(os.path.realpath(orig))
        if key not in seen:
            seen.add(key)
            out.append(orig)
    return out


if (_ext := _extend_pkg_path(list(__path__), __name__)) is not None:
    __path__ = _ext
