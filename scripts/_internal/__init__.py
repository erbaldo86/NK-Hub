# -*- coding: utf-8 -*-
"""Pacchetto interno dei sottomoduli estratti per NK Hub Generation 1.0.0-Generation."""

from __future__ import annotations

import os
import sys


def _extend_pkg_path(pkg_path: list[str], pkg_name: str) -> list[str]:
    """Estende __path__ usando os.path e sys.path senza importare pkgutil."""
    rel = os.path.join(*pkg_name.split("."))
    out = list(pkg_path)
    for entry in sys.path:
        if isinstance(entry, str) and os.path.isdir(entry):
            cand = os.path.join(entry, rel)
            if os.path.isdir(cand) and cand not in out:
                out.append(cand)
    return out


if (_ext := _extend_pkg_path(list(__path__), __name__)) is not None:
    __path__ = _ext
