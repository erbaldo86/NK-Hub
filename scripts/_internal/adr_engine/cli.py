# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib Dual-Track ADR Engine CLI with MADR-Lite entry validation.
"""CLI Dual-Track ADR Engine pure-stdlib (-I -S) con validazione MADR-Lite."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.adr_engine.chain_and_prompt import (
    _adr_numeric_id,
    _is_reparse_or_link,
    _parse_supersedes,
    _read_effective_decisions,
    _safe_rel_posix,
    adr_epoch8,
    build_adr_entry_markdown,
    sanitize_adr_for_prompt,
    verify_decisions_chain,
)
from _internal.adr_engine.invariants import evaluate_adr_invariants

_LANE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MADR_OPTIONS_RE = re.compile(r"\b(?:opzion[ei]|options?)\b", re.IGNORECASE)
_MADR_CONSEQ_RE = re.compile(r"\b(?:conseguenz[ae]|consequences?)\b", re.IGNORECASE)
_MADR_REVISIT_RE = re.compile(r"revisit[- ]if\s*:", re.IGNORECASE)


def _validate_madr_lite_decision(text: str) -> Optional[str]:
    clean = (text or "").strip()
    words = clean.split()
    if len(words) > 250:
        return f"Voce MADR-Lite troppo lunga ({len(words)} > 250 parole)."
    if (
        not _MADR_OPTIONS_RE.search(clean)
        or not _MADR_CONSEQ_RE.search(clean)
        or not _MADR_REVISIT_RE.search(clean)
    ):
        return "Voce MADR-Lite incompleta: richieste >=2 Opzioni, Conseguenze e Revisit-If."
    return None


def _parse_cli_invariants(raw_invs: Sequence[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for raw in raw_invs:
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError("--invariant deve essere un oggetto JSON.")
        out.append(obj)
    return out


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="NK Hub Dual-Track ADR Engine CLI")
    for flg in (
        "--verify",
        "--check-invariants",
        "--epoch",
        "--sanitize",
        "--append",
        "--json",
        "--madr-lite",
        "--strict-invariants",
        "--allow-empty-invariants",
    ):
        p.add_argument(flg, action="store_true")
    for flg, kw in (
        ("--root", {"default": None}),
        ("--lane-id", {"default": None}),
        ("--id", {"dest": "adr_id", "default": None}),
        ("--title", {"default": ""}),
        ("--status", {"default": "ACCEPTED"}),
        ("--decision", {"default": ""}),
        ("--supersedes", {"default": ""}),
        ("--invariant", {"action": "append", "default": []}),
    ):
        p.add_argument(flg, **kw)
    return p


def _handle_append_cli(args: argparse.Namespace, dec_text: str) -> Tuple[Dict[str, Any], int]:
    invs = _parse_cli_invariants(args.invariant)
    chain = verify_decisions_chain(dec_text)
    target_id = args.adr_id or f"ADR-{chain['count'] + 1:04d}"
    next_num = _adr_numeric_id(target_id)
    status_up = str(args.status or "ACCEPTED").strip().upper()
    strict_new = (next_num > 40 or getattr(args, "strict_invariants", False)) and not getattr(
        args, "allow_empty_invariants", False
    )
    if strict_new and status_up == "ACCEPTED" and not invs:
        return {
            "passed": False,
            "error": (
                "ADR ACCEPTED richiede almeno un invariante AST; usa nk_genome/PATCH_NOTES.md "
                "per log CI."
            ),
        }, 2
    dec_body = args.decision or "Accepted."
    if (getattr(args, "madr_lite", False) or (next_num > 40 and status_up == "ACCEPTED")) and (
        madr_err := _validate_madr_lite_decision(dec_body)
    ):
        return {"passed": False, "error": madr_err}, 2
    sec, sha = build_adr_entry_markdown(
        dec_text,
        title=args.title or "Decision",
        decision=dec_body,
        status=args.status,
        supersedes=_parse_supersedes(args.supersedes),
        invariants=invs,
        adr_id=args.adr_id,
    )
    return {"passed": True, "event_sha256": sha, "markdown": sec}, 0


def _resolve_default_root(raw_root: Optional[str]) -> Path:
    if raw_root is not None and str(raw_root).strip():
        return Path(str(raw_root).strip()).resolve()
    here = Path(__file__).resolve()
    for anc in here.parents:
        if anc.name == ".staging":
            return anc.parent
        if anc.name == "scripts" and anc.parent.name != ".staging":
            if anc.parent.parent.name == "lanes" and anc.parent.parent.parent.name == ".staging":
                return anc.parent.parent.parent.parent
            return anc.parent
    return here.parents[3] if len(here.parents) > 3 else here.parent


def _decisions_deleted_in_overlay(overlay_ctx: Any) -> bool:
    if not overlay_ctx or len(overlay_ctx) < 3:
        return False
    return any(
        str(x).replace("\\", "/").lstrip("./").lower() == "decisions.md" for x in overlay_ctx[2]
    )


def _dispatch_cli(
    args: argparse.Namespace, root: Path, overlay_ctx: Any
) -> Tuple[Dict[str, Any], int]:
    dec_text, _ = _read_effective_decisions(root, overlay_ctx=overlay_ctx)
    if args.epoch:
        res_ep = adr_epoch8(root, decisions_text=dec_text or "")
        return {"passed": True, "epoch8": res_ep, "has_decisions": dec_text is not None}, 0
    if args.sanitize:
        return {"passed": True, "sanitized": sanitize_adr_for_prompt(dec_text or "")}, 0
    if args.append:
        return _handle_append_cli(args, dec_text or "")
    if dec_text is None or _decisions_deleted_in_overlay(overlay_ctx):
        return {
            "passed": False,
            "chain_valid": False,
            "count": 0,
            "epoch8": "",
            "errors": ["DECISIONS.md mancante o marcato eliminato."],
            "violations": [],
        }, 2
    chain = verify_decisions_chain(dec_text)
    if chain["count"] == 0:
        errs = list(chain["errors"]) or ["DECISIONS.md vuoto (nessun ADR nella catena)."]
        return {
            "passed": False,
            "chain_valid": False,
            "count": 0,
            "epoch8": chain["epoch8"],
            "errors": errs,
            "violations": [],
        }, 2
    req_after = 0 if getattr(args, "strict_invariants", False) else 40
    viols = (
        evaluate_adr_invariants(
            root, overlay_ctx=overlay_ctx, require_invariants_after_id=req_after
        )
        if args.check_invariants
        else []
    )
    passed = bool(chain["valid"]) and (len(viols) == 0)
    return {
        "passed": passed,
        "chain_valid": chain["valid"],
        "count": chain["count"],
        "epoch8": chain["epoch8"],
        "errors": chain["errors"],
        "violations": viols,
    }, (0 if passed else 2)


def _validate_adr_lane_id(raw_lane: str) -> str:
    clean = str(raw_lane or "").strip()
    if (
        not clean
        or ".." in clean
        or "/" in clean
        or "\\" in clean
        or ":" in clean
        or not _LANE_ID_RE.fullmatch(clean)
    ):
        raise ValueError(f"lane_id non valido: {raw_lane!r}")
    return clean


def _load_lane_deleted(lane_dir: Path) -> Tuple[str, ...]:
    tomb = lane_dir / ".deleted_files.json"
    if not tomb.exists():
        return ()
    if _is_reparse_or_link(tomb) or not tomb.is_file():
        raise ValueError(f"Manifest .deleted_files.json non valido: {tomb}")
    raw = json.loads(tomb.read_text(encoding="utf-8-sig"))
    items = (
        raw
        if isinstance(raw, list)
        else (
            raw.get("deleted_files")
            if isinstance(raw, dict) and isinstance(raw.get("deleted_files"), list)
            else None
        )
    )
    if items is None or not all(isinstance(x, str) for x in items):
        raise ValueError("Formato .deleted_files.json non valido")
    return tuple(n for x in items if (n := _safe_rel_posix(x)))


def _run_cli_main(args: Any) -> Tuple[Dict[str, Any], int]:
    """Valida root/lane_id ed esegue il dispatch CLI ADR catturando errori di I/O o schema."""
    root = _resolve_default_root(args.root)
    if not root.exists() or not root.is_dir():
        return {"passed": False, "error": f"root_not_directory: {root}"}, 2
    try:
        overlay_ctx = None
        if args.lane_id is not None:
            lane_dir = root / ".staging" / "lanes" / _validate_adr_lane_id(args.lane_id)
            overlay_ctx = (root, lane_dir, _load_lane_deleted(lane_dir))
        return _dispatch_cli(args, root, overlay_ctx)
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        return {"passed": False, "error": str(exc)}, 2


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entrypoint CLI pure-stdlib per Dual-Track ADR Engine."""
    args = _build_parser().parse_args(argv)
    payload, rc = _run_cli_main(args)
    print(json.dumps(payload, indent=(2 if args.json else None), ensure_ascii=False))
    return rc


__all__ = [
    "main",
]
