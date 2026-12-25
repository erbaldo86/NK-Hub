# [ROLE]: Unconditional DECISIONS.md pre-swap gate and external TIER_C batch detector.
"""Gate Pre-Swap incondizionato per DECISIONS.md e detector batch TIER_C esterno (pure stdlib)."""

from __future__ import annotations

from pathlib import Path
import tempfile
from typing import Any, Dict, Optional, Sequence, Tuple

from _internal.adr_engine.chain_and_prompt import verify_append_only_transition
from _internal.adr_engine.invariants import evaluate_adr_invariants

from .constants import TwoPhaseCommitError, _is_reparse_point
from .tier_classifier import classify_repo_role, classify_staging_tier

_DECISIONS_REL_LOWER = "decisions.md"
_DECISIONS_CANON_NAME = "DECISIONS.md"


def _normalize_rel_posix(raw_path: Any) -> str:
    rel = str(raw_path or "").replace("\\", "/").strip()
    while rel.startswith("./"):
        rel = rel[2:]
    return rel.lstrip("/")


def _normalize_rel_lower(raw_path: Any) -> str:
    return _normalize_rel_posix(raw_path).lower()


def _decode_strict_utf8(raw_bytes: bytes, label: str) -> str:
    try:
        text = bytes(raw_bytes).decode("utf-8-sig")
    except (UnicodeDecodeError, TypeError, ValueError) as exc:
        raise TwoPhaseCommitError(f"ADR_PRESWAP_INVALID_UTF8: {label}: {exc}") from exc
    if "\ufffd" in text or "\x00" in text:
        raise TwoPhaseCommitError(
            f"ADR_PRESWAP_INVALID_UTF8: {label}: carattere U+FFFD o null-byte vietato."
        )
    return text


def _read_prod_decisions_strict(resolved_root: Path) -> str:
    prod_dec = resolved_root / _DECISIONS_CANON_NAME
    if _is_reparse_point(prod_dec):
        raise TwoPhaseCommitError(
            f"ADR_PRESWAP_REPARSE_BLOCKED: symlink o reparse point su {prod_dec}."
        )
    if not prod_dec.exists():
        return ""
    if not prod_dec.is_file():
        raise TwoPhaseCommitError(
            f"ADR_PRESWAP_PROD_READ_FAILED: {prod_dec} non e un file regolare."
        )
    try:
        return prod_dec.read_bytes().decode("utf-8-sig")
    except (UnicodeDecodeError, OSError) as exc:
        raise TwoPhaseCommitError(
            f"ADR_PRESWAP_PROD_READ_FAILED: lettura {prod_dec} fallita: {exc}"
        ) from exc


def _validate_stage_rel_posix(raw_rel: Any) -> str:
    raw_s = str(raw_rel or "").replace("\\", "/").strip()
    if not raw_s or raw_s.startswith("/") or "\x00" in raw_s or ":" in raw_s:
        raise TwoPhaseCommitError(f"ADR_PRESWAP_UNSAFE_PATH: {raw_rel!r}")
    rel_posix = raw_s
    while rel_posix.startswith("./"):
        rel_posix = rel_posix[2:]
    if not rel_posix or rel_posix.startswith("/"):
        raise TwoPhaseCommitError(f"ADR_PRESWAP_UNSAFE_PATH: {raw_rel!r}")
    return _DECISIONS_CANON_NAME if rel_posix.lower() == _DECISIONS_REL_LOWER else rel_posix


def _safe_stage_dest(tmp_root: Path, raw_rel: Any) -> Path:
    rel_path = Path(_validate_stage_rel_posix(raw_rel))
    if rel_path.is_absolute() or rel_path.drive or rel_path.root:
        raise TwoPhaseCommitError(f"ADR_PRESWAP_UNSAFE_PATH: {raw_rel!r}")
    if any(part in ("", ".", "..") for part in rel_path.parts):
        raise TwoPhaseCommitError(f"ADR_PRESWAP_UNSAFE_PATH: {raw_rel!r}")
    dest = (tmp_root / rel_path).resolve(strict=False)
    if tmp_root not in dest.parents:
        raise TwoPhaseCommitError(f"ADR_PRESWAP_PATH_ESCAPE: {raw_rel!r}")
    return dest


def _materialize_stage_overlay(tmp_stage_dir: Path, to_promote: Sequence[Tuple[Any, ...]]) -> None:
    tmp_root = tmp_stage_dir.resolve()
    for entry in to_promote:
        dest = _safe_stage_dest(tmp_root, entry[1])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(bytes(entry[3]))


def _format_adr_violations(viols: Sequence[Dict[str, Any]]) -> str:
    items = [
        f"{item.get('rule_id', 'ADR')}:{item.get('file_path', '?')}:{item.get('message', '')}"
        for item in viols[:5]
    ]
    extra = len(viols) - len(items)
    suffix = f" (+{extra} more)" if extra > 0 else ""
    return "; ".join(items) + suffix


def _locate_decisions_mutation(
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]],
) -> Tuple[Optional[Tuple[Any, ...]], bool]:
    staged_dec = next(
        (entry for entry in to_promote if _normalize_rel_lower(entry[1]) == _DECISIONS_REL_LOWER),
        None,
    )
    dec_deleted = any(
        _normalize_rel_lower(entry[0]) == _DECISIONS_REL_LOWER for entry in validated_deletions
    )
    return staged_dec, dec_deleted


def run_decisions_preswap_gate(
    root: Path,
    to_promote: Sequence[Tuple[Any, ...]],
    validated_deletions: Sequence[Tuple[Any, ...]] = (),
) -> None:
    """Valida incondizionatamente DECISIONS.md (UTF-8, append-only, chain, invarianti) pre-swap."""
    staged_dec, dec_deleted = _locate_decisions_mutation(to_promote, validated_deletions)
    if dec_deleted:
        raise TwoPhaseCommitError("ADR_PRESWAP_DELETE_BLOCKED: eliminazione DECISIONS.md vietata.")
    if staged_dec is None:
        return
    staged_text = _decode_strict_utf8(staged_dec[3], _DECISIONS_CANON_NAME)
    if not staged_text.strip():
        raise TwoPhaseCommitError(
            "ADR_PRESWAP_CHAIN_INVALID: DECISIONS.md vuoto (nessun ADR nella catena)."
        )
    resolved_root = Path(root).resolve()
    prod_text = _read_prod_decisions_strict(resolved_root)
    trans = verify_append_only_transition(prod_text, staged_text)
    if not trans.get("valid") or not trans.get("append_only"):
        raise TwoPhaseCommitError(f"ADR_PRESWAP_CHAIN_INVALID: {trans.get('errors')}")
    deleted_rels = [_normalize_rel_posix(entry[0]) for entry in validated_deletions]
    with tempfile.TemporaryDirectory(prefix="nk_adr_preswap_") as tmp_dir:
        tmp_stage_dir = Path(tmp_dir).resolve()
        _materialize_stage_overlay(tmp_stage_dir, to_promote)
        viols = evaluate_adr_invariants(
            resolved_root,
            overlay_ctx=(resolved_root, tmp_stage_dir, deleted_rels),
        )
    if viols:
        raise TwoPhaseCommitError(f"ADR_PRESWAP_INVARIANTS_FAILED: {_format_adr_violations(viols)}")


def is_external_tier_c_batch(
    root: Path,
    batch_targets: Sequence[Tuple[str, Path]],
    *,
    staging_dir: Optional[Path] = None,
    classify_fn: Any = None,
) -> bool:
    """True se il batch tocca percorsi TIER_C su un repository classificato EXTERNAL_APP."""
    if not batch_targets:
        return False
    resolved_root = Path(root).resolve()
    if classify_repo_role(resolved_root) != "EXTERNAL_APP":
        return False
    classifier = classify_fn or classify_staging_tier
    tier_res = classifier(
        resolved_root,
        [str(rel_path) for rel_path, _ in batch_targets],
        staging_dir=staging_dir,
    )
    return bool(tier_res.get("effective_tier") == "TIER_C" or tier_res.get("tier_c_paths"))


__all__ = ["is_external_tier_c_batch", "run_decisions_preswap_gate"]
