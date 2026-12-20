"""Nudge passivo 1-shot/epoch L0 per NK_Cabina con guardia reparse e cache O(1) (pure stdlib -I -S)."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from _internal.nk_common.io import is_reparse_entry, is_reparse_stat, win_long_path

_CABINA_MARKER, _CABINA_CFG = ".cabina_control_plane", "cabina.json"
_MAX_BYTES, _MAX_CACHE_ENTRIES = 65536, 64
_CACHE: Dict[str, Tuple[int, int, Optional[Dict[str, Any]]]] = {}
_NUDGE_TEXT = (
    "[CABINA-L0] Rispondi a 2 Bande (Banda 1 Lossless + Banda 2 Plain-IT <=25w; "
    "!pro/!raw solo da utente). Niente formule _CERT_RE (badge verifica, esiti numerici test, pronto deploy)."
)

def _abs_path(path: Union[str, Path]) -> Path:
    return Path(os.path.abspath(str(path)))

def _has_reparse_chain(path: Path) -> bool:
    abs_p = _abs_path(path)
    return any(is_reparse_entry(anc) for anc in (abs_p, *abs_p.parents))

def _lstat_regular(path: Path) -> Optional[os.stat_result]:
    try:
        st = os.lstat(win_long_path(path))
    except OSError:
        return None
    if is_reparse_stat(st) or not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_BYTES:
        return None
    return st

def _read_bounded_bytes(abs_p: Path) -> Optional[bytes]:
    with open(win_long_path(abs_p), "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            return None
        raw = fh.read(_MAX_BYTES + 1)
    return None if len(raw) > _MAX_BYTES else raw

def _parse_json_dict(path: Path) -> Optional[Dict[str, Any]]:
    abs_p = _abs_path(path)
    if _has_reparse_chain(abs_p):
        return None
    try:
        raw = _read_bounded_bytes(abs_p)
        parsed = json.loads(raw.decode("utf-8-sig")) if raw is not None else None
    except (OSError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None

def _read_json_cached(path: Path) -> Optional[Dict[str, Any]]:
    abs_p = _abs_path(path)
    key = os.path.normcase(str(abs_p))
    if _has_reparse_chain(abs_p):
        _CACHE.pop(key, None)
        return None
    st = _lstat_regular(abs_p)
    if st is None:
        _CACHE.pop(key, None)
        return None
    cached = _CACHE.get(key)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    doc = _parse_json_dict(abs_p)
    if len(_CACHE) >= _MAX_CACHE_ENTRIES:
        _CACHE.clear()
    _CACHE[key] = (st.st_mtime_ns, st.st_size, doc)
    return doc

def is_cabina_root(root: Union[str, Path, None]) -> bool:
    """True se root contiene .cabina_control_plane regolare senza reparse nella catena assoluta."""
    if not root:
        return False
    marker = _abs_path(Path(root) / _CABINA_MARKER)
    return not _has_reparse_chain(marker) and _lstat_regular(marker) is not None

def _is_l0_enabled(root_p: Path) -> bool:
    cfg_p = _abs_path(root_p / _CABINA_CFG)
    if _has_reparse_chain(cfg_p):
        return False
    if not cfg_p.exists():
        return True
    cfg = _read_json_cached(cfg_p)
    if cfg is None:
        return False
    l0_blk = cfg.get("l0")
    if not isinstance(l0_blk, dict) or "enabled" not in l0_blk:
        return True
    return l0_blk.get("enabled") is True

def _marker_allows_nudge(root_p: Path) -> bool:
    doc = _read_json_cached(root_p / _CABINA_MARKER)
    return bool(doc and doc.get("l0_nudge") is True)

def _nudge_eligible_root(eff_root: Union[str, Path], prompt: str) -> Optional[Path]:
    if not prompt or not is_cabina_root(eff_root):
        return None
    root_p = _abs_path(eff_root)
    return root_p if (_marker_allows_nudge(root_p) and _is_l0_enabled(root_p)) else None

def build_cabina_l0_nudge(
    eff_root: Union[str, Path], prompt: str, state: Dict[str, Any], epoch: int,
) -> Optional[str]:
    """Restituisce il nudge passivo 1-shot/epoch solo se .cabina_control_plane attiva l0_nudge=true."""
    if _nudge_eligible_root(eff_root, prompt) is None:
        return None
    ep_key = str(int(epoch))
    if state.get("cabina_l0_nudge_epoch") == ep_key:
        return None
    state["cabina_l0_nudge_epoch"] = ep_key
    return _NUDGE_TEXT
