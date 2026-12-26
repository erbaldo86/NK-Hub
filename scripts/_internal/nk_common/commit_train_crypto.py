# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib Commit Train HMAC signing, record hashing, head builder, and outcome schema.
"""Primitive pure-stdlib crittografiche, builder head e contratto outcome per Commit Train."""

from __future__ import annotations

import hashlib
import hmac
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple, Union

from _internal.nk_common.io import canonical_json_bytes, is_valid_sha256_hex
from _internal.nk_common.nvme_storage_guards import repo_path_hash12

try:
    from pydantic import BaseModel, ConfigDict, Field
except ImportError:  # pragma: no cover - fallback solo in mode -I -S stdlib

    class BaseModel:  # type: ignore[no-redef]
        """Fallback minimale BaseModel solo per avvio -I -S stdlib."""

    def ConfigDict(**_kw: Any) -> Dict[str, Any]:  # type: ignore[no-redef]
        return {}

    def Field(*_args: Any, **kwargs: Any) -> Any:  # type: ignore[no-redef]
        return kwargs.get("default", None)


GENESIS_HASH: str = "0" * 64
COMMIT_TRAIN_DIR_REL: Tuple[str, str] = ("nk_tracking", "commit_train")


class CommitTrainOutcomeV1(BaseModel):
    """Esito finale dell'orchestrazione Commit Train 2PC per una lane."""

    model_config = ConfigDict(strict=True, extra="forbid")

    passed: bool
    status: str = Field(min_length=2)
    lane_id: str = Field(min_length=1, max_length=64)
    batch_id: str = ""
    committed_seq: int = Field(default=0, ge=0)
    rebase_attempts: int = Field(default=0, ge=0)
    priority_barrier_used: bool = False
    committed_files: List[str] = Field(default_factory=list)
    deleted_files: List[str] = Field(default_factory=list)
    message: str = ""


def _store_mutex_name(resolved_root: Path) -> str:
    return f"Local\\NK_CommitTrainStore_{repo_path_hash12(resolved_root)}"


def casefold_win32_rel(path_str: str) -> str:
    """Normalizza un percorso relativo in formato POSIX case-folded Win32."""
    raw = str(path_str or "").strip().replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    return raw.lstrip("/").lower()


def sign_commit_train_payload(payload: Dict[str, Any], key_bytes: bytes) -> str:
    """Calcola firma HMAC-SHA256 canonica escludendo il campo hmac_sha256."""
    return hmac.new(
        key_bytes,
        canonical_json_bytes({k: v for k, v in payload.items() if k != "hmac_sha256"}),
        hashlib.sha256,
    ).hexdigest()


def verify_commit_train_signature(payload: Dict[str, Any], key_bytes: bytes) -> bool:
    """Verifica firma HMAC-SHA256 in tempo costante."""
    sig = payload.get("hmac_sha256")
    return is_valid_sha256_hex(sig) and hmac.compare_digest(
        sign_commit_train_payload(payload, key_bytes), str(sig).lower()
    )


def compute_entry_record_hash(entry: Dict[str, Any]) -> str:
    """Calcola record_hash SHA-256 della entry escludendo record_hash e hmac_sha256."""
    return hashlib.sha256(
        canonical_json_bytes(
            {k: v for k, v in entry.items() if k not in ("record_hash", "hmac_sha256")}
        )
    ).hexdigest()


def _genesis_head_dict(root: Union[str, Path]) -> Dict[str, Any]:
    return {
        "schema_version": "CommitTrainHeadV1",
        "repo_hash12": repo_path_hash12(Path(root).resolve()),
        "seq": 0,
        "seqlock_seq": 0,
        "seqlock_writing": False,
        "last_batch_id": "",
        "last_lane_id": "",
        "last_record_hash": GENESIS_HASH,
        "updated_at": 0.0,
        "hmac_sha256": "",
    }


def _next_even_seqlock(prev_seq: Any, entry_seq: int) -> int:
    prev_i = (
        prev_seq
        if isinstance(prev_seq, int) and not isinstance(prev_seq, bool) and prev_seq >= 0
        else 0
    )
    return max(((prev_i // 2) * 2) + 2, int(entry_seq) * 2)


def _build_head_from_entry(
    h12: str, entry: Dict[str, Any], key_bytes: bytes, *, prev_seqlock_seq: Any = 0
) -> Dict[str, Any]:
    e_seq = int(entry["seq"])
    head: Dict[str, Any] = {
        "schema_version": "CommitTrainHeadV1",
        "repo_hash12": h12,
        "seq": e_seq,
        "seqlock_seq": _next_even_seqlock(prev_seqlock_seq, e_seq),
        "seqlock_writing": False,
        "last_batch_id": str(entry.get("batch_id") or ""),
        "last_lane_id": str(entry.get("lane_id") or ""),
        "last_record_hash": str(entry.get("record_hash") or ""),
        "updated_at": float(entry.get("timestamp_utc") or time.time()),
    }
    head["hmac_sha256"] = sign_commit_train_payload(head, key_bytes)
    return head


def _has_store_files(head_p: Path, hist_p: Path) -> bool:
    return head_p.is_file() or hist_p.is_file()


__all__ = [
    "COMMIT_TRAIN_DIR_REL",
    "CommitTrainOutcomeV1",
    "GENESIS_HASH",
    "casefold_win32_rel",
    "compute_entry_record_hash",
    "sign_commit_train_payload",
    "verify_commit_train_signature",
]
