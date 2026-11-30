# -*- coding: utf-8 -*-
"""Classe NKComplianceChecker e punto di ingresso CLI."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

from _internal.nk_compliance_checker.rules_evaluator import (
    evaluate_compliance_scores,
    extract_session_identifier,  # noqa: F401
    lookup_rsi_telemetry_score,
    read_jsonl_dicts_reversed,  # noqa: F401
    score_from_rsi_record,  # noqa: F401
    valid_numeric_score,  # noqa: F401
)
from _internal.nk_compliance_checker.transcript_scan import (
    CANONICAL_AP_TABLE,
    COMPLIANCE_CHECKER_VERSION,
    DDI_DIRECT_STREAK_LIMIT,
    _tt,
    _workspace_root,
    find_active_transcript,  # noqa: F401
    reconfigure_streams,
    scan_transcript_metrics,
)


def _resolve_transcript_by_cid(conversation_id: Optional[str]) -> Optional[Path]:
    """Risolve il transcript esclusivamente via conversation_id esplicito o env senza scan st_mtime."""
    cid = (conversation_id or os.environ.get("NK_CONVERSATION_ID", "")).strip()
    if not cid:
        return None
    mod = sys.modules.get("nk_compliance_checker") or sys.modules.get("scripts.nk_compliance_checker")
    loc_fn = getattr(mod, "locate_transcript", None) if mod is not None else None
    if not callable(loc_fn):
        loc_fn = _tt.locate_transcript
    loc_res, loc_code = loc_fn(None, cid)
    if loc_code == 0 and loc_res.get("transcript_path"):
        cand = Path(str(loc_res["transcript_path"]))
        if cand.is_file():
            return cand
    return None


class NKComplianceChecker:
    """Auditor forense di sessione Dual-Schema e calcolatore della scorecard."""

    VERSION: str = COMPLIANCE_CHECKER_VERSION
    DDI_DIRECT_STREAK_LIMIT: int = DDI_DIRECT_STREAK_LIMIT
    AP_CATALOG = CANONICAL_AP_TABLE

    def __init__(self, workspace_root: Optional[Path] = None):
        reconfigure_streams()
        self.workspace_root = (
            Path(workspace_root).resolve() if workspace_root else _workspace_root
        )

    def _lookup_rsi_telemetry_score(
        self, transcript_file: Optional[Path] = None
    ) -> Tuple[bool, int | float]:
        """Cerca il punteggio RSI valido per la sessione corrente."""
        return lookup_rsi_telemetry_score(self.workspace_root, transcript_file)

    def audit_transcript(
        self,
        transcript_path: Optional[Path] = None,
        *,
        conversation_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Scansiona transcript.jsonl richiedendo percorso o conversation_id espliciti."""
        if transcript_path is None:
            resolved_tp = _resolve_transcript_by_cid(conversation_id)
            if not resolved_tp:
                return {
                    "status": "ERROR",
                    "message": "Explicit --transcript or --conversation-id/NK_CONVERSATION_ID required (no brain/* st_mtime scan).",
                }
            transcript_file = resolved_tp
        else:
            transcript_file = Path(transcript_path).resolve()

        if not transcript_file.exists():
            return {
                "status": "ERROR",
                "message": f"Transcript file not found: {transcript_file}",
            }

        records, counters = scan_transcript_metrics(transcript_file)
        return evaluate_compliance_scores(self, transcript_file, records, counters)


def _resolve_cli_transcript_target(args: argparse.Namespace) -> Optional[Path]:
    if args.transcript:
        return Path(args.transcript)
    target = _resolve_transcript_by_cid(args.conversation_id)
    if target is None:
        err_msg = "Explicit --transcript or --conversation-id/NK_CONVERSATION_ID required."
        print(json.dumps({"status": "ERROR", "message": err_msg}, indent=2) if args.json else f"[NK-COMPLIANCE] Error: {err_msg}")
    return target


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Punto di ingresso CLI per il verificatore di conformita NK Hub Generation."""
    reconfigure_streams()
    parser = argparse.ArgumentParser(
        description="NK Hub Generation Hard Compliance Checker 1.0.0-Generation"
    )
    parser.add_argument("--transcript", type=str, default=None, help="Percorso esplicito di transcript.jsonl")
    parser.add_argument("--conversation-id", type=str, default=None, help="ID conversazione per localizzare il transcript")
    parser.add_argument("--min-score", type=int, default=80, help="Punteggio minimo richiesto per uscire con codice 0")
    parser.add_argument("--json", action="store_true", help="Stampa il risultato strutturato in formato JSON")

    args = parser.parse_args(argv)
    checker = NKComplianceChecker()
    transcript_target = _resolve_cli_transcript_target(args)
    if transcript_target is None:
        return 1

    res = checker.audit_transcript(transcript_target, conversation_id=args.conversation_id)

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        scores = res.get("scores", {})
        status_sym = "🟢" if res.get("status") == "PASS" else "🔴"
        print(f"{status_sym} [NK-COMPLIANCE] Status: {res.get('status')} | Composite: {scores.get('composite_score')}/100")
        print(f"  - Operational Score: {scores.get('operational_score')}/100")
        print(f"  - Procedural Score:  {scores.get('procedural_score')}/100")
        for adv in res.get("advisories", []):
            print(f"  [ADVISORY] {adv}")
        for penalty in res.get("penalties", []):
            print(f"  ⚠️ {penalty}")

    procedural = res.get("scores", {}).get("procedural_score", 0)
    composite = res.get("scores", {}).get("composite_score", 0)

    if composite < args.min_score or procedural < args.min_score or res.get("status") != "PASS":
        return 1
    return 0
