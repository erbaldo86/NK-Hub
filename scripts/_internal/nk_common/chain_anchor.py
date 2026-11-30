# -*- coding: utf-8 -*-
"""Calcolo condiviso di chain_anchor_sha256 con lettura chunked tail (>4KB) per multi-lane e HookGate."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Dict, Tuple

from _internal.nk_common.io import win_long_path


def sha256_lf_file(fp: Path) -> str:
    """Calcola SHA-256 normalizzando CRLF in LF."""
    return hashlib.sha256(fp.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def hash_tree_manifest(base_dir: Path, root: Path, suffixes: Tuple[str, ...]) -> str:
    """Calcola SHA-256 deterministico della mappa path->sha256 LF dei file sotto base_dir."""
    entries: Dict[str, str] = {}
    if base_dir.is_dir():
        for fp in sorted(base_dir.rglob("*")):
            if fp.is_file() and fp.suffix.lower() in suffixes and "__pycache__" not in fp.parts and ".pytest_cache" not in fp.parts:
                entries[fp.relative_to(root).as_posix()] = sha256_lf_file(fp)
    return hashlib.sha256(json.dumps(entries, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()


def read_last_nonempty_line(fp: Path, chunk_size: int = 4096) -> str:
    """Legge da EOF l'ultima riga non vuota a chunk (>4KB safe)."""
    if not fp.is_file():
        return ""
    try:
        with open(win_long_path(fp), "rb") as tf:
            tf.seek(0, os.SEEK_END)
            pos = tf.tell()
            if pos <= 0:
                return ""
            tail = b""
            while pos > 0:
                read_sz = min(chunk_size, pos)
                pos -= read_sz
                tf.seek(pos, os.SEEK_SET)
                tail = tf.read(read_sz) + tail
                stripped = tail.rstrip(b"\r\n \t")
                if not stripped:
                    tail = b""
                    continue
                nl_idx = stripped.rfind(b"\n")
                if nl_idx >= 0:
                    return stripped[nl_idx + 1 :].decode("utf-8", errors="replace").strip()
            stripped = tail.rstrip(b"\r\n \t")
            return stripped.decode("utf-8", errors="replace").strip() if stripped else ""
    except OSError:
        return ""


def compute_live_chain_anchor_parts(root: Path) -> Tuple[Path, str, str, str, str, str]:
    """Calcola (oracle_lock_file, oracle_sha, tests_sha, scripts_sha, agents_sha, chain_anchor)."""
    res_root = Path(root).resolve()
    oracle_p = res_root / "nk_tracking" / "oracle_lock.json"
    if not oracle_p.is_file() and (res_root / "oracle_lock.json").is_file():
        oracle_p = res_root / "oracle_lock.json"
    oracle_sha = sha256_lf_file(oracle_p) if oracle_p.is_file() else hashlib.sha256(b"").hexdigest()
    tests_sha = hash_tree_manifest(res_root / "tests", res_root, (".py", ".json"))
    scripts_sha = hash_tree_manifest(res_root / "scripts", res_root, (".py",))
    agents_sha = hash_tree_manifest(res_root / ".agents", res_root, (".py", ".md", ".json"))
    last_tel = read_last_nonempty_line(res_root / "nk_tracking" / "rsi_telemetry.jsonl")
    chain_anchor = hashlib.sha256(f"{oracle_sha}|{tests_sha}|{scripts_sha}|{agents_sha}|{last_tel}".encode("utf-8")).hexdigest()
    return oracle_p, oracle_sha, tests_sha, scripts_sha, agents_sha, chain_anchor


def compute_live_chain_anchor_sha256(root: Path) -> str:
    """Calcola chain_anchor_sha256 condiviso tra nk_hook_gate e win32_2pc_engine."""
    return compute_live_chain_anchor_parts(root)[-1]
