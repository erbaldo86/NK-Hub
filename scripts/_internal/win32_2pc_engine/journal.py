#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: HMAC-SHA256 3-state transactional pre-image journals (BatchJournalV2 & V3).
"""Journal transazionali pre-immagine BatchJournalV2 e MultiBatchJournalV3 a 3 stati HMAC-SHA256."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

from _internal.nk_common.commit_train_store import read_commit_train_head, set_commit_train_seqlock
from _internal.nk_common.governance_seal import resolve_temp_only_env_override
from _internal.nk_common.io import canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex
from _internal.nk_common.nvme_base_cache import safe_rmtree
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, resolve_local_appdata_dir
from _internal.nk_common.paths import extract_lane_id_from_path

from . import constants as _consts
from .constants import (
    TwoPhaseCommitError,
    _atomic_write_bytes,
    _get_repo_hash16,
    _replace_with_retry,
    _unlink_with_retry,
    _win_long_path,
    compute_crc32,
    compute_sha256,
)
from .lock_refreeze import (  # noqa: F401
    _resolve_repo_snapshot_root,
    list_rollback_snapshots,
    restore_durable_rollback_snapshot,
    save_durable_rollback_snapshot,
)
from .mutex import Win32NamedMutex

JOURNAL_STATES: Tuple[str, str, str] = ("PREPARED", "COMMITTED_FS", "FINALIZED")
_VALID_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    "PREPARED": ("COMMITTED_FS", "FINALIZED"),
    "COMMITTED_FS": ("FINALIZED",),
    "FINALIZED": (),
}
_HMAC_KEY_MUTEX_NAME = "Local\\NK_JournalV3HmacKey"


def resolve_journal_hmac_key_path() -> Path:
    """Risolve il percorso della chiave HMAC esterna del JournalV3 fuori dal repo."""
    env_p = resolve_temp_only_env_override("NK_JOURNAL_V3_HMAC_KEY_PATH")
    cand = (
        env_p
        if env_p is not None
        else (resolve_local_appdata_dir() / "nk_hub" / "journal_v3_hmac.key")
    )
    if cand.is_symlink() or is_reparse_entry(cand) or is_reparse_entry(cand.parent):
        raise TwoPhaseCommitError(f"Reparse point vietato su chiave HMAC JournalV3: {cand}")
    return cand.resolve()


def _read_journal_hmac_key_bytes(resolved: Path) -> bytes:
    if resolved.is_symlink() or is_reparse_entry(resolved) or not resolved.is_file():
        raise TwoPhaseCommitError(f"Chiave HMAC JournalV3 assente o non valida: {resolved}")
    raw = resolved.read_bytes().strip()
    if not raw:
        raise TwoPhaseCommitError(f"Chiave HMAC JournalV3 vuota: {resolved}")
    return raw


def _ensure_and_read_journal_hmac_key() -> bytes:
    resolved = resolve_journal_hmac_key_path()
    with FailClosedNamedMutex(_HMAC_KEY_MUTEX_NAME, wait_ms=5000):
        if resolved.exists():
            return _read_journal_hmac_key_bytes(resolved)
        _win_long_path(resolved.parent).mkdir(parents=True, exist_ok=True)
        if is_reparse_entry(resolved.parent) or is_reparse_entry(resolved):
            raise TwoPhaseCommitError(
                f"Reparse point vietato su directory chiave JournalV3: {resolved.parent}"
            )
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
        try:
            fd = os.open(str(_win_long_path(resolved)), flags, 0o600)
        except FileExistsError:
            return _read_journal_hmac_key_bytes(resolved)
        try:
            payload = secrets.token_hex(32).encode("ascii")
            view, written = memoryview(payload), 0
            while written < len(view):
                if (n_w := os.write(fd, view[written:])) <= 0:
                    raise OSError("Short write su chiave HMAC JournalV3")
                written += n_w
            os.fsync(fd)
        finally:
            os.close(fd)
        return payload


def _sign_manifest(manifest: Dict[str, Any]) -> Dict[str, Any]:
    key_bytes = _ensure_and_read_journal_hmac_key()
    unsigned = {k: v for k, v in manifest.items() if k not in ("hmac_sha256", "snapshot_hmac")}
    manifest["hmac_sha256"] = hmac.new(
        key_bytes, canonical_json_bytes(unsigned, exc_cls=TwoPhaseCommitError), hashlib.sha256
    ).hexdigest()
    return manifest


def _verify_manifest_hmac(manifest: Dict[str, Any]) -> None:
    sig = manifest.get("hmac_sha256")
    if not is_valid_sha256_hex(sig):
        raise TwoPhaseCommitError("HMAC MultiBatchJournalV3 mancante o non valido.")
    key_bytes = _read_journal_hmac_key_bytes(resolve_journal_hmac_key_path())
    expected = hmac.new(
        key_bytes,
        canonical_json_bytes(
            {k: v for k, v in manifest.items() if k not in ("hmac_sha256", "snapshot_hmac")},
            exc_cls=TwoPhaseCommitError,
        ),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, str(sig).lower()):
        raise TwoPhaseCommitError("HMAC MultiBatchJournalV3 mancante o non valido.")


class BatchJournalV2:
    """Journal transazionale pre-immagine su disco per il ripristino atomico batch post-crash."""

    @staticmethod
    def get_journal_root(root: Union[str, Path]) -> Path:
        """Restituisce %TEMP%\\nk_2pc_journal_<repo_hash16> per il repository target."""
        return Path(tempfile.gettempdir()) / f"nk_2pc_journal_{_get_repo_hash16(root)}"

    @classmethod
    def _write_json_fsync(cls, target_json: Path, payload: Dict[str, Any]) -> None:
        _win_long_path(target_json.parent).mkdir(parents=True, exist_ok=True)
        tmp_json = (
            target_json.parent / f".{target_json.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
        )
        raw = json.dumps(payload, indent=2).encode("utf-8")
        try:
            with open(_win_long_path(tmp_json), "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            _replace_with_retry(tmp_json, target_json)
        finally:
            if _win_long_path(tmp_json).exists():
                try:
                    _win_long_path(tmp_json).unlink(missing_ok=True)
                except OSError:
                    pass

    @staticmethod
    def collect_preimage_entries(
        targets: List[Tuple[str, Path]], preimages_dir: Path
    ) -> List[Dict[str, Any]]:
        """Raccoglie le pre-immagini binarie con fsync e restituisce le entry del manifest."""
        seen_real: Set[str] = set()
        entries: List[Dict[str, Any]] = []
        for idx, (rel_str, target_path) in enumerate(targets):
            norm_t = os.path.realpath(str(target_path)).lower().replace("/", "\\")
            if norm_t in seen_real:
                continue
            seen_real.add(norm_t)
            target_lp = _win_long_path(target_path)
            if target_lp.exists() and target_lp.is_file():
                pre_bytes = target_lp.read_bytes()
                pre_sha, pre_crc = compute_sha256(pre_bytes), compute_crc32(pre_bytes)
                pre_name = f"{idx:04d}_{pre_sha[:12]}.bin"
                pre_file = preimages_dir / pre_name
                with open(_win_long_path(pre_file), "wb") as pf:
                    pf.write(pre_bytes)
                    pf.flush()
                    os.fsync(pf.fileno())
                entries.append(
                    {
                        "index": idx,
                        "relative_path": rel_str,
                        "target_path": str(target_path),
                        "existed_before": True,
                        "preimage_rel": f"preimages/{pre_name}",
                        "preimage_file": str(pre_file),
                        "preimage_sha256": pre_sha,
                        "preimage_crc32": pre_crc,
                    }
                )
            else:
                entries.append(
                    {
                        "index": idx,
                        "relative_path": rel_str,
                        "target_path": str(target_path),
                        "existed_before": False,
                        "preimage_rel": None,
                        "preimage_file": None,
                        "preimage_sha256": None,
                        "preimage_crc32": None,
                    }
                )
        return entries

    @classmethod
    def begin_batch(cls, root: Path, targets: List[Tuple[str, Path]]) -> Tuple[str, Path, Path]:
        """Salva copie binarie pre-immagine con fsync e pubblica active_batch.json."""
        journal_root = cls.get_journal_root(root)
        batch_id = f"batch_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
        batch_dir = journal_root / batch_id
        preimages_dir = batch_dir / "preimages"
        _win_long_path(preimages_dir).mkdir(parents=True, exist_ok=True)
        manifest: Dict[str, Any] = {
            "schema_version": "BatchJournalV2",
            "batch_id": batch_id,
            "repo_root": str(root),
            "repo_hash16": _get_repo_hash16(root),
            "batch_dir": str(batch_dir),
            "pid": os.getpid(),
            "timestamp_utc": time.time(),
            "state": "ACTIVE",
            "entries": cls.collect_preimage_entries(targets, preimages_dir),
        }
        cls._write_json_fsync(batch_dir / "active_batch.json", manifest)
        cls._write_json_fsync(journal_root / "active_batch.json", manifest)
        return batch_id, journal_root, batch_dir

    @staticmethod
    def _cleanup_entry_temp_files(target_path: Path) -> None:
        parent_lp = _win_long_path(target_path.parent)
        if not (parent_lp.exists() and parent_lp.is_dir()):
            return
        for pattern in (
            f".staging_{target_path.name}.*.tmp",
            f".shadow_{target_path.name}_*.tmp",
            f".old_{target_path.name}_*.tmp",
        ):
            for leftover in list(parent_lp.glob(pattern)):
                try:
                    _unlink_with_retry(leftover)
                except OSError:
                    pass

    @staticmethod
    def _resolve_verified_preimage(
        entry: Dict[str, Any], eff_batch_dir: Optional[Path], target_path: Path
    ) -> Tuple[bytes, Optional[str]]:
        pre_candidates: List[Path] = (
            [Path(entry["preimage_file"])] if entry.get("preimage_file") else []
        ) + (
            [eff_batch_dir / str(entry["preimage_rel"])]
            if (eff_batch_dir is not None and entry.get("preimage_rel"))
            else []
        )
        pre_src = next((c for c in pre_candidates if _win_long_path(c).exists()), None)
        if pre_src is None:
            raise TwoPhaseCommitError(
                f"Pre-immagine journal mancante durante il rollback di {target_path}"
            )
        pre_bytes, exp_sha = _win_long_path(pre_src).read_bytes(), entry.get("preimage_sha256")
        if exp_sha and compute_sha256(pre_bytes) != exp_sha:
            raise TwoPhaseCommitError(
                f"Corruzione SHA-256 nella pre-immagine journal di {target_path}"
            )
        return pre_bytes, exp_sha

    @staticmethod
    def _target_matches_preimage(target_path: Path, exp_sha: Optional[str]) -> bool:
        target_lp = _win_long_path(target_path)
        if not (exp_sha and target_lp.exists() and target_lp.is_file()):
            return False
        try:
            return compute_sha256(target_lp.read_bytes()) == exp_sha
        except OSError:
            return False

    @classmethod
    def _rollback_single_entry(cls, entry: Dict[str, Any], eff_batch_dir: Optional[Path]) -> str:
        target_path = Path(entry["target_path"])
        with Win32NamedMutex(target_path, timeout_ms=5000):
            cls._cleanup_entry_temp_files(target_path)
            if not entry.get("existed_before"):
                _unlink_with_retry(target_path)
                return str(target_path)
            pre_bytes, exp_sha = cls._resolve_verified_preimage(entry, eff_batch_dir, target_path)
            if not cls._target_matches_preimage(target_path, exp_sha):
                _atomic_write_bytes(target_path, pre_bytes)
            return str(target_path)

    @classmethod
    def rollback_from_manifest(
        cls, manifest: Dict[str, Any], batch_dir_fallback: Optional[Path] = None
    ) -> List[str]:
        """Ripristina le pre-immagini binarie continuando sugli altri file in caso di errori I/O."""
        restored, errors = [], []
        raw_batch_dir, entries = manifest.get("batch_dir"), manifest.get("entries", [])
        eff_batch_dir = Path(raw_batch_dir) if raw_batch_dir else batch_dir_fallback
        if not isinstance(entries, list):
            return restored
        for entry in reversed(entries):
            if not isinstance(entry, dict) or not entry.get("target_path"):
                continue
            try:
                restored.append(cls._rollback_single_entry(entry, eff_batch_dir))
            except Exception as exc:
                errors.append(f"{entry['target_path']}: {exc}")
        if errors:
            raise TwoPhaseCommitError(
                f"Rollback batch incompleto ({len(errors)} errori): {'; '.join(errors[:5])}"
            )
        return restored

    @classmethod
    def cleanup_journal(cls, journal_root: Path, batch_dir: Optional[Path] = None) -> None:
        """Pulisce active_batch.json, la cartella batch_id e la root journal se vuota."""
        try:
            _unlink_with_retry(journal_root / "active_batch.json")
        except OSError:
            pass
        if batch_dir is not None:
            try:
                _unlink_with_retry(batch_dir / "active_batch.json")
            except OSError:
                pass
            for attempt in range(_consts.RETRY_ATTEMPTS_IO):
                if not _win_long_path(batch_dir).exists():
                    break
                shutil.rmtree(_win_long_path(batch_dir), ignore_errors=True)
                if _win_long_path(batch_dir).exists() and attempt + 1 < _consts.RETRY_ATTEMPTS_IO:
                    time.sleep(_consts.RETRY_DELAY_SEC_IO)
        try:
            j_lp = _win_long_path(journal_root)
            if j_lp.exists() and j_lp.is_dir() and not any(j_lp.iterdir()):
                j_lp.rmdir()
        except OSError:
            pass

    @staticmethod
    def _prune_orphan_v2_batch_dirs(j_lp: Path, active_manifest_file: Path) -> None:
        if _win_long_path(active_manifest_file).exists() or not j_lp.exists():
            return
        for child in list(j_lp.iterdir()):
            if (
                child.is_dir()
                and child.name != "active_batches"
                and not _win_long_path(child / "active_batch.json").exists()
            ):
                shutil.rmtree(child, ignore_errors=True)
        try:
            if j_lp.exists() and not any(j_lp.iterdir()):
                j_lp.rmdir()
        except OSError:
            pass

    @classmethod
    def _recover_active_v2_manifest(
        cls,
        journal_root: Path,
        active_manifest_file: Path,
        recovered: List[Dict[str, Any]],
        rolled_back_norms: Set[str],
    ) -> bool:
        try:
            manifest = json.loads(
                _win_long_path(active_manifest_file).read_text(encoding="utf-8-sig")
            )
            batch_id = str(manifest.get("batch_id", "unknown_batch"))
            b_dir = (
                Path(manifest["batch_dir"])
                if manifest.get("batch_dir")
                else (journal_root / batch_id)
            )
            for entry in manifest.get("entries", []):
                if isinstance(entry, dict) and entry.get("target_path"):
                    rolled_back_norms.add(
                        os.path.realpath(str(entry["target_path"])).lower().replace("/", "\\")
                    )
            restored = cls.rollback_from_manifest(manifest, b_dir)
            cls.cleanup_journal(journal_root, b_dir)
            recovered.append(
                {
                    "wal_file": str(active_manifest_file),
                    "tx_id": batch_id,
                    "state": "BATCH_ACTIVE",
                    "action": "ROLLED_BACK_BATCH",
                    "restored_count": len(restored),
                }
            )
            return True
        except Exception as exc:
            recovered.append(
                {"wal_file": str(active_manifest_file), "error": str(exc), "action": "ERROR"}
            )
            return False

    @classmethod
    def recover_crashed_batches(cls, root: Path) -> Tuple[List[Dict[str, Any]], Set[str]]:
        """Ripristina eventuali batch interrotti (es. os._exit(9)) e pulisce la cartella journal."""
        journal_root = cls.get_journal_root(root)
        recovered, rolled_back_norms, j_lp = [], set(), _win_long_path(journal_root)
        if not j_lp.exists() or not j_lp.is_dir():
            return recovered, rolled_back_norms
        active_manifest_file, rollback_clean = journal_root / "active_batch.json", True
        if _win_long_path(active_manifest_file).exists():
            rollback_clean = cls._recover_active_v2_manifest(
                journal_root, active_manifest_file, recovered, rolled_back_norms
            )
        if rollback_clean:
            cls._prune_orphan_v2_batch_dirs(j_lp, active_manifest_file)
        return recovered, rolled_back_norms


class MultiBatchJournalV3:
    """Journal transazionale isolato per batch_id in active_batches/<batch_id>.json."""

    @staticmethod
    def get_active_batches_dir(root: Path) -> Path:
        """Restituisce %TEMP%\\nk_2pc_journal_<repo16>\\active_batches."""
        return BatchJournalV2.get_journal_root(root) / "active_batches"

    @classmethod
    def begin_batch(
        cls,
        root: Path,
        targets: List[Tuple[str, Path]],
        *,
        lane_id: Optional[str] = None,
        milestone: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, Path, Path]:
        """Salva pre-immagini binarie con fsync e crea active_batches/<batch_id>.json HMAC."""
        active_dir, batch_id = (
            cls.get_active_batches_dir(root),
            f"batch_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}",
        )
        batch_dir = active_dir / batch_id
        preimages_dir = batch_dir / "preimages"
        _win_long_path(preimages_dir).mkdir(parents=True, exist_ok=True)
        eff_lane = lane_id if lane_id is not None else extract_lane_id_from_path(root / ".staging")
        manifest: Dict[str, Any] = {
            "schema_version": "MultiBatchJournalV3",
            "batch_id": batch_id,
            "repo_root": str(Path(root).resolve()),
            "repo_hash16": _get_repo_hash16(root),
            "lane_id": eff_lane or "legacy",
            "milestone": str(milestone or ""),
            "batch_dir": str(batch_dir),
            "pid": os.getpid(),
            "timestamp_utc": time.time(),
            "state": "PREPARED",
            "metadata": dict(metadata or {}),
            "entries": BatchJournalV2.collect_preimage_entries(targets, preimages_dir),
        }
        _sign_manifest(manifest)
        journal_file = active_dir / f"{batch_id}.json"
        BatchJournalV2._write_json_fsync(journal_file, manifest)
        return batch_id, journal_file, batch_dir

    @classmethod
    def transition_state(
        cls, journal_file: Path, new_state: str, *, extra: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Verifica HMAC, valida la transizione e firma il manifest aggiornato."""
        if is_reparse_entry(journal_file):
            raise TwoPhaseCommitError(f"Reparse point vietato su journal {journal_file}")
        manifest = json.loads(_win_long_path(journal_file).read_text(encoding="utf-8-sig"))
        _verify_manifest_hmac(manifest)
        cur_state = str(manifest.get("state") or "")
        if new_state not in _VALID_TRANSITIONS.get(cur_state, ()):
            raise TwoPhaseCommitError(
                f"Transizione MultiBatchJournalV3 non valida: {cur_state!r} -> {new_state!r}"
            )
        manifest["state"], manifest["updated_utc"] = new_state, time.time()
        if extra:
            manifest.setdefault("metadata", {}).update(extra)
        _sign_manifest(manifest)
        BatchJournalV2._write_json_fsync(journal_file, manifest)
        return manifest

    @staticmethod
    def _resolve_confined_batch_dir(active_dir: Path, manifest: Dict[str, Any], bid: str) -> Path:
        base_res = active_dir.resolve()
        cand = Path(str(manifest["batch_dir"])) if manifest.get("batch_dir") else (base_res / bid)
        if is_reparse_entry(cand):
            raise TwoPhaseCommitError(f"Reparse point vietato su batch_dir nel journal: {cand}")
        cand_res = cand.resolve()
        try:
            cand_res.relative_to(base_res)
        except ValueError as exc:
            raise TwoPhaseCommitError(f"batch_dir fuori da active_batches: {cand}") from exc
        if cand_res == base_res:
            raise TwoPhaseCommitError(f"batch_dir non puo coincidere con active_batches: {cand}")
        return cand_res

    @classmethod
    def cleanup_batch(cls, journal_file: Path, batch_dir: Optional[Path] = None) -> None:
        """Elimina journal_file e, solo se rimosso, elimina preimages batch_dir con retry Win32."""
        try:
            _unlink_with_retry(journal_file)
        except OSError:
            pass
        if batch_dir is not None and not _win_long_path(journal_file).exists():
            if is_reparse_entry(batch_dir):
                raise TwoPhaseCommitError(f"Reparse point vietato su batch_dir {batch_dir}")
            for attempt in range(_consts.RETRY_ATTEMPTS_IO):
                if not _win_long_path(batch_dir).exists():
                    break
                safe_rmtree(_win_long_path(batch_dir))
                if _win_long_path(batch_dir).exists() and attempt + 1 < _consts.RETRY_ATTEMPTS_IO:
                    time.sleep(_consts.RETRY_DELAY_SEC_IO)
        active_dir = journal_file.parent
        try:
            if active_dir.is_dir() and not any(active_dir.iterdir()):
                active_dir.rmdir()
            journal_root = active_dir.parent
            if (
                journal_root.name.startswith("nk_2pc_journal_")
                and journal_root.is_dir()
                and not any(journal_root.iterdir())
            ):
                journal_root.rmdir()
        except OSError:
            pass

    @classmethod
    def _process_single_journal(
        cls,
        jf: Path,
        active_dir: Path,
        *,
        roll_forward_cb: Optional[Callable[[Dict[str, Any]], None]],
        prepared_only: bool,
        rolled_back_norms_out: Optional[Set[str]],
    ) -> Optional[Dict[str, Any]]:
        manifest = json.loads(_win_long_path(jf).read_text(encoding="utf-8-sig"))
        bid, st = str(manifest.get("batch_id") or jf.stem), str(manifest.get("state") or "PREPARED")
        if st not in JOURNAL_STATES:
            return {"batch_id": bid, "state": st, "action": "UNKNOWN_STATE_ERROR"}
        _verify_manifest_hmac(manifest)
        b_dir = cls._resolve_confined_batch_dir(active_dir, manifest, bid)
        if prepared_only and st != "PREPARED":
            return None
        if st == "PREPARED":
            restored = BatchJournalV2.rollback_from_manifest(manifest, b_dir)
            if rolled_back_norms_out is not None:
                rolled_back_norms_out.update(
                    str(Path(os.path.realpath(p))).lower().replace("/", "\\") for p in restored
                )
            cls.cleanup_batch(jf, b_dir)
            return {
                "batch_id": bid,
                "state": st,
                "action": "ROLLED_BACK_PREPARED",
                "restored_count": len(restored),
            }
        if st == "COMMITTED_FS":
            if roll_forward_cb is not None:
                roll_forward_cb(manifest)
            cls.transition_state(jf, "FINALIZED")
            cls.cleanup_batch(jf, b_dir)
            return {"batch_id": bid, "state": "FINALIZED", "action": "ROLLED_FORWARD_COMMITTED_FS"}
        cls.cleanup_batch(jf, b_dir)
        return {"batch_id": bid, "state": st, "action": "CLEANED_FINALIZED"}

    @classmethod
    def recover_all_batches(
        cls,
        root: Path,
        *,
        roll_forward_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
        prepared_only: bool = False,
        rolled_back_norms_out: Optional[Set[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Recupera batch interrotti verificando HMAC e reparse in fail-closed."""
        active_dir = cls.get_active_batches_dir(root)
        if is_reparse_entry(active_dir):
            return [
                {
                    "journal_file": str(active_dir),
                    "action": "ERROR",
                    "error": f"Reparse point vietato su active_batches: {active_dir}",
                }
            ]
        if not active_dir.is_dir():
            return []
        outcomes: List[Dict[str, Any]] = []
        for jf in sorted(active_dir.glob("*.json")):
            if is_reparse_entry(jf):
                outcomes.append(
                    {
                        "journal_file": str(jf),
                        "action": "ERROR",
                        "error": f"Reparse point vietato su journal: {jf}",
                    }
                )
                continue
            try:
                if (
                    res := cls._process_single_journal(
                        jf,
                        active_dir,
                        roll_forward_cb=roll_forward_cb,
                        prepared_only=prepared_only,
                        rolled_back_norms_out=rolled_back_norms_out,
                    )
                ) is not None:
                    outcomes.append(res)
            except Exception as exc:
                outcomes.append({"journal_file": str(jf), "action": "ERROR", "error": str(exc)})
        return outcomes


def _begin_promote_journal(
    root: Path,
    batch_targets: List[Tuple[str, Path]],
    *,
    use_multi: bool,
    norm_lane: Optional[str],
    milestone: str,
) -> Tuple[str, Optional[Path], Optional[Path], Optional[Path], Optional[Dict[str, Any]]]:
    if not batch_targets:
        return "", None, None, None, None
    if use_multi:
        bid, jf, bd = MultiBatchJournalV3.begin_batch(
            root, batch_targets, lane_id=norm_lane, milestone=milestone
        )
        return bid, jf, None, bd, json.loads(_win_long_path(jf).read_text(encoding="utf-8-sig"))
    bid, jr, bd = BatchJournalV2.begin_batch(root, batch_targets)
    return (
        bid,
        None,
        jr,
        bd,
        json.loads(_win_long_path(jr / "active_batch.json").read_text(encoding="utf-8-sig")),
    )


def _recover_multi_batches_fail_closed(root: Path, ct_key: Optional[Union[str, Path]]) -> Set[str]:
    from .tensor_session_guard import _roll_forward_committed_batch

    v3_norms: Set[str] = set()
    outcomes = MultiBatchJournalV3.recover_all_batches(
        root,
        roll_forward_cb=lambda m: _roll_forward_committed_batch(m, root, ct_key),
        rolled_back_norms_out=v3_norms,
    )
    failed = [o for o in outcomes if o.get("action") in ("ERROR", "UNKNOWN_STATE_ERROR")]
    if failed:
        raise TwoPhaseCommitError(
            f"Recovery MultiBatchJournalV3 fallito (fail-closed): {failed[:3]}"
        )
    return v3_norms


def _mark_batch_committed_fs(
    eff_multi: bool,
    jf: Optional[Path],
    *,
    post_consolidate: bool,
    committed: List[Dict[str, Any]],
    deleted: List[str],
    stg_sha: str,
    pre_lock_valid: bool,
    has_valid_gov_token: bool,
    attested_tier_b: bool,
    bl_upd: Optional[Dict[str, Any]],
    exp_bl_sha: Optional[str],
    cleanup_staging: bool,
    staging_dir: Path,
    staging_files: List[Path],
    co_swapped_locks: Sequence[str] = (),
    attested_tier_c: bool = False,
) -> None:
    if eff_multi and jf is not None:
        MultiBatchJournalV3.transition_state(
            jf,
            "COMMITTED_FS",
            extra={
                "post_consolidate": bool(post_consolidate),
                "committed_files": [c["relative_path"] for c in committed],
                "deleted_files": deleted,
                "staging_manifest_sha256": stg_sha,
                "pre_lock_valid": bool(pre_lock_valid),
                "has_valid_gov_token": bool(has_valid_gov_token),
                "attested_tier_b": bool(attested_tier_b),
                "attested_tier_c": bool(attested_tier_c),
                "baseline_metrics_update": bl_upd,
                "expected_baseline_sha256": exp_bl_sha,
                "cleanup_staging": bool(cleanup_staging),
                "staging_dir": str(staging_dir),
                "staging_files_rel": [p.relative_to(staging_dir).as_posix() for p in staging_files],
                "co_swapped_locks": [str(lk) for lk in co_swapped_locks if str(lk)],
            },
        )


def _close_promote_journal(
    *, use_multi: bool, jf: Optional[Path], jr: Optional[Path], bd: Optional[Path]
) -> None:
    if use_multi and jf is not None:
        MultiBatchJournalV3.transition_state(jf, "FINALIZED")
        MultiBatchJournalV3.cleanup_batch(jf, bd)
    elif jr is not None:
        BatchJournalV2.cleanup_journal(jr, bd)


def _clear_orphaned_seqlock(root: Path, key_path: Optional[Union[str, Path]]) -> None:
    head = read_commit_train_head(root, verify_hmac=False, key_path=key_path)
    sl_seq = head.get("seqlock_seq")
    if bool(head.get("seqlock_writing")) or (
        isinstance(sl_seq, int) and not isinstance(sl_seq, bool) and sl_seq % 2 == 1
    ):
        set_commit_train_seqlock(root, writing=False, key_path=key_path)


__all__ = [
    "BatchJournalV2",
    "JOURNAL_STATES",
    "MultiBatchJournalV3",
    "list_rollback_snapshots",
    "resolve_journal_hmac_key_path",
    "restore_durable_rollback_snapshot",
    "save_durable_rollback_snapshot",
]
