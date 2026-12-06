"""Submoduli interni per scripts/nk_hook_gate.py (1.0.0-Generation)."""

from __future__ import annotations

import os
import sys


def _extend_subpkg_path(pkg_path: list[str], pkg_name: str) -> list[str]:
    """Estende __path__ del sottopacchetto usando os.path e sys.path senza pkgutil."""
    rel = os.path.join(*pkg_name.split("."))
    out = list(pkg_path)
    for entry in sys.path:
        if isinstance(entry, str) and os.path.isdir(entry):
            cand = os.path.join(entry, rel)
            if os.path.isdir(cand) and cand not in out:
                out.append(cand)
    return out


__path__ = _extend_subpkg_path(__path__, __name__)
