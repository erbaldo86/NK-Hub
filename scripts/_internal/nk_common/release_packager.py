# -*- coding: utf-8 -*-
"""Builder deterministico fail-closed di NK_Hub_OneClick_Package.zip privo di segreti EX-06."""

from __future__ import annotations

import hashlib
import os
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from _internal.nk_common.governance_seal import GOV_MANIFEST_SCHEMA_VERSION, has_forbidden_inline_hmac
from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.oracle_lock import verify_oracle_lock_manifest

_EXCLUDED_DIRS = frozenset({".git", ".staging", ".wal", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules"})
_EXCLUDED_SUFFIXES = frozenset({".pyc", ".pyo", ".tmp", ".bak", ".key", ".pem", ".env"})
_EXCLUDED_EXACT = frozenset({"nk_docs_and_setup/nk_hub_oneclick_package.zip"})
_EXCLUDED_TRACKING_PREFIXES = ("nk_tracking/sessions/", "nk_tracking/handoff/", "nk_tracking/epistemic_conflicts/")
_EXCLUDED_TRACKING_FILES = frozenset({"nk_tracking/anchor/session_anchor.jsonl"})
_INCLUDED_TRACKING_FILES = frozenset({"nk_tracking/handoff/handoff_capsule.json"})
_FIXED_ZIP_DT = (2026, 1, 1, 0, 0, 0)


def _assert_clean_packaging_preconditions(hub_root: Path) -> None:
    if is_reparse_entry(hub_root):
        raise ValueError(f"Reparse point vietato su hub_root: {hub_root}")
    for rel in ("nk_docs_and_setup/install.ps1", "nk_docs_and_setup/install.sh", "nk_docs_and_setup/root_bridge_AGENTS.md", "nk_tracking/governance_lock.json"):
        cand = hub_root / rel
        if is_reparse_entry(cand) or not cand.is_file():
            raise ValueError(f"Asset release obbligatorio assente o reparse: {rel}")
    import json

    lock_p = hub_root / "nk_tracking" / "governance_lock.json"
    data = json.loads(lock_p.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    if not isinstance(data, dict) or data.get("schema_version") != GOV_MANIFEST_SCHEMA_VERSION or has_forbidden_inline_hmac(data):
        raise ValueError(f"governance_lock.json deve usare schema {GOV_MANIFEST_SCHEMA_VERSION} senza HMAC inline.")
    ver = verify_oracle_lock_manifest(lock_p, hub_root / "scripts", require_hmac=False)
    if not ver.get("passed"):
        raise ValueError(f"governance_lock.json mismatch manifest-only prima del packaging: {ver.get('mismatches', ())[:5]}")


def _is_excluded_hub_rel(rel_posix: str) -> bool:
    low = rel_posix.lower()
    if low in _INCLUDED_TRACKING_FILES:
        return False
    parts = low.split("/")
    if any(p in _EXCLUDED_DIRS for p in parts):
        return True
    name = parts[-1]
    if low in _EXCLUDED_EXACT or low in _EXCLUDED_TRACKING_FILES or low.startswith(_EXCLUDED_TRACKING_PREFIXES):
        return True
    if name.endswith(".hmac.json") or Path(name).suffix.lower() in _EXCLUDED_SUFFIXES:
        return True
    return name.startswith(".env")


def _collect_hub_files(hub_root: Path) -> List[Tuple[str, Path]]:
    collected: List[Tuple[str, Path]] = []
    for root_s, dirnames, filenames in os.walk(hub_root, topdown=True, followlinks=False):
        cur = Path(root_s)
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in _EXCLUDED_DIRS and not is_reparse_entry(cur / d))
        for fname in sorted(filenames):
            fp = cur / fname
            if is_reparse_entry(fp):
                raise ValueError(f"Reparse point vietato durante packaging: {fp}")
            rel_posix = fp.relative_to(hub_root).as_posix()
            if not _is_excluded_hub_rel(rel_posix):
                collected.append((f"NK_Hub/{rel_posix}", fp))
    collected.sort(key=lambda item: item[0])
    return collected


def _write_zip_entry_bytes(zf: zipfile.ZipFile, arcname: str, payload: bytes) -> None:
    zi = zipfile.ZipInfo(filename=arcname, date_time=_FIXED_ZIP_DT)
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.create_system = 3
    zi.external_attr = (0o755 if arcname.endswith(".sh") else 0o644) << 16
    zf.writestr(zi, payload)


def _bridge_manifest_entries(hub_root: Path) -> List[Tuple[str, bytes]]:
    root_agents = (hub_root / "nk_docs_and_setup" / "root_bridge_AGENTS.md").read_bytes()
    skills_j = b'{\n  "entries": [\n    {\n      "path": "NK_Hub/.agents/skills"\n    }\n  ]\n}\n'
    plugins_j = b'{\n  "entries": [\n    {\n      "path": "NK_Hub/.agents/plugins"\n    }\n  ]\n}\n'
    return [
        (".agents/AGENTS.md", root_agents),
        (".agents/plugins.json", plugins_j),
        (".agents/skills.json", skills_j),
        ("NK Proget/Locale/.gitkeep", b""),
        ("NK Proget/Online/.gitkeep", b""),
    ]


def build_release_zip(hub_root: Path, output_zip: Path) -> Dict[str, Any]:
    """Genera in modo atomico e deterministico NK_Hub_OneClick_Package.zip senza segreti EX-06."""
    res_hub, out_p = Path(hub_root).resolve(), Path(output_zip).resolve()
    if is_reparse_entry(out_p) or is_reparse_entry(out_p.parent):
        raise ValueError(f"Reparse point vietato su output_zip: {out_p}")
    _assert_clean_packaging_preconditions(res_hub)
    bridge_entries = _bridge_manifest_entries(res_hub)
    hub_entries = _collect_hub_files(res_hub)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".nk_pkg_", suffix=".tmp", dir=str(out_p.parent))
    os.close(fd)
    tmp_p = Path(tmp_name)
    try:
        with zipfile.ZipFile(tmp_p, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arc, raw in bridge_entries:
                _write_zip_entry_bytes(zf, arc, raw)
            for arc, fp in hub_entries:
                _write_zip_entry_bytes(zf, arc, fp.read_bytes())
        os.replace(tmp_p, out_p)
    except Exception:
        tmp_p.unlink(missing_ok=True)
        raise
    zip_sha = hashlib.sha256(out_p.read_bytes()).hexdigest()
    return {
        "status": "PACKAGED", "passed": True, "zip_path": str(out_p),
        "files_count": len(bridge_entries) + len(hub_entries), "sha256": zip_sha,
        "governance_manifest_schema": GOV_MANIFEST_SCHEMA_VERSION,
    }
