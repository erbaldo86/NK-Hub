#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: NK Janitor CLI facade for 3-stage hygiene (dry-run, quarantine, restore, purge).
"""
NK Janitor CLI: igiene ciclica 3-stadi (--dry-run, --quarantine, --restore, --purge),
chat LS e allowlist Cabina.
Modulo: scripts/nk_janitor.py.
@domain_id: DOM-05
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

__nk_domain__ = "DOM-05"

_SD = os.path.dirname(os.path.realpath(__file__))
_PD = os.path.dirname(_SD)
_GD = os.path.dirname(_PD)
_PROD_SD = (
    os.path.join(_GD, "scripts")
    if os.path.basename(_PD) == ".staging"
    else (
        os.path.join(os.path.dirname(_GD), "scripts") if os.path.basename(_GD) == "lanes" else _SD
    )
)
for _cand in (_PROD_SD, _SD):
    if _cand and _cand not in sys.path and os.path.isdir(_cand):
        sys.path.insert(0, _cand)

from _internal.nk_common import resolve_facade_workspace_root  # noqa: E402
from _internal.nk_janitor import (  # noqa: E402
    DEFAULT_QUARANTINE_ROOT,
    is_hygiene_due,
    purge_quarantine,
    restore_quarantine,
    run_janitor_cycle,
)


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="NK Janitor: igiene ciclica 3-stadi e archiviazione chat"
    )
    p.add_argument(
        "--root", type=str, default="", help="Repository root NK_Hub (default auto-resolved)"
    )
    p.add_argument("--dry-run", action="store_true", help="Analisi in sola lettura (default)")
    p.add_argument(
        "--quarantine",
        action="store_true",
        help="Sposta candidati in quarantena 14gg e archivia chat >15gg",
    )
    p.add_argument(
        "--restore", type=str, default="", help="Ripristina bit-a-bit un batch ID di quarantena"
    )
    p.add_argument(
        "--purge",
        action="store_true",
        help="Elimina batch quarantena >14gg (richiede --confirm, vietato in NIGHT_MODE)",
    )
    p.add_argument("--confirm", action="store_true", help="Conferma esplicita umana per --purge")
    p.add_argument(
        "--check-due",
        action="store_true",
        help="Verifica se nk_tracking/hygiene_stamp.json ha superato 72h",
    )
    p.add_argument(
        "--write-stamp", action="store_true", help="Aggiorna nk_tracking/hygiene_stamp.json"
    )
    p.add_argument(
        "--quarantine-root", type=str, default="", help="Directory radice quarantena override"
    )
    p.add_argument(
        "--antigravity-dir", type=str, default="", help="Directory .gemini/antigravity override"
    )
    p.add_argument("--cabina-json", type=str, default="", help="Percorso cabina.json override")
    p.add_argument(
        "--cabina-sweep-json",
        type=str,
        default="",
        help="Output JSON pre-calcolato di cabina_sweep.py",
    )
    p.add_argument("--chat-max-age-days", type=float, default=15.0)
    p.add_argument("--app-max-age-days", type=float, default=30.0)
    p.add_argument("--retention-days", type=float, default=14.0)
    p.add_argument(
        "--max-unlisted-probes",
        type=int,
        default=50,
        help="Limite probe GetConversation per chat unlisted",
    )
    p.add_argument(
        "--chat-budget-sec",
        type=float,
        default=20.0,
        help="Budget massimo (s) per scansione chat LS",
    )
    p.add_argument("--min-interval-hours", type=float, default=72.0)
    p.add_argument("--json", action="store_true", help="Output JSON compatto")
    return p


def _emit(payload: Dict[str, Any], as_json: bool) -> None:
    print(
        json.dumps(payload, ensure_ascii=True)
        if as_json
        else json.dumps(payload, indent=2, ensure_ascii=False)
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entrypoint CLI NK Janitor (DOM-05)."""
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    root = (
        Path(args.root).resolve()
        if str(args.root or "").strip()
        else Path(resolve_facade_workspace_root(__file__)).resolve()
    )
    q_root = (
        Path(args.quarantine_root)
        if args.quarantine_root
        else Path(os.environ.get("NK_QUARANTINE_ROOT", "") or DEFAULT_QUARANTINE_ROOT)
    )
    as_json = bool(args.json)

    if args.check_due:
        _emit(is_hygiene_due(root, min_interval_hours=args.min_interval_hours), as_json)
        return 0
    if args.restore:
        try:
            res = restore_quarantine(args.restore, quarantine_root=q_root)
        except ValueError as exc:
            _emit({"status": "ERROR", "passed": False, "error": str(exc)}, as_json)
            return 2
        _emit(res, as_json)
        return 0 if res.get("passed") else 1
    if args.purge:
        res, rc = purge_quarantine(
            q_root, confirm=bool(args.confirm), retention_days=args.retention_days
        )
        _emit(res, as_json)
        return rc

    mode = "quarantine" if args.quarantine else "dry_run"
    res = run_janitor_cycle(
        root,
        mode=mode,
        quarantine_root=q_root,
        antigravity_dir=Path(args.antigravity_dir) if args.antigravity_dir else None,
        cabina_json=Path(args.cabina_json) if args.cabina_json else None,
        cabina_sweep_json=Path(args.cabina_sweep_json) if args.cabina_sweep_json else None,
        chat_max_age_days=args.chat_max_age_days,
        app_max_age_days=args.app_max_age_days,
        retention_days=args.retention_days,
        max_unlisted_probes=args.max_unlisted_probes,
        chat_budget_sec=args.chat_budget_sec,
        write_stamp=bool(args.write_stamp),
    )
    _emit(res, as_json)
    return 0 if res.get("passed", True) else 1


__all__ = [
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
