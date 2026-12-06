#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Control Plane co-esecutivo Tensor-RSI per NK Hub Generation 1.0.0-Generation.
Modulo: scripts/tensor_rsi.py.
@domain_id: DOM-01
Gestisce FSM T0..T7, State-Ticket HMAC trsi1., PolicyCell e Gate epsilon-Pareto.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

__nk_domain__: str = "DOM-01"
__nk_role__: str = "facade"
__nk_facade__: str = "tensor_rsi"

_STEP_CHOICES: Tuple[str, ...] = (
    "intake", "diagnose", "propose", "evaluate", "decide", "record", "status", "abort",
    "lane-register", "lane-claim", "lane-authorize-child", "lane-release", "lane-list",
)


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser CLI DOM-01 prima degli import pesanti."""
    parser = argparse.ArgumentParser(
        description="Tensor-RSI Co-Execution Control Plane (DOM-01)"
    )
    parser.add_argument(
        "--step",
        required=True,
        choices=_STEP_CHOICES,
        help="Fase FSM Tensor-RSI o operazione lane da eseguire",
    )
    parser.add_argument(
        "--ticket",
        type=str,
        default=None,
        help="State-Ticket firmato trsi1. restituito dal turno precedente",
    )
    parser.add_argument(
        "--input",
        type=str,
        default=None,
        help="Percorso JSON o oggetto inline di input per lo step corrente",
    )
    parser.add_argument(
        "--root",
        type=str,
        default=None,
        help="Percorso alla radice del repository NK_Hub",
    )
    parser.add_argument(
        "--lane-id",
        type=str,
        default=None,
        help="Lane di staging isolata (.staging/lanes/<id>)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Stampa l'output strutturato TensorRSIStepOutput in formato JSON",
    )
    return parser


if __name__ == "__main__" and (
    len(sys.argv) <= 1 or any(arg in ("-h", "--help") for arg in sys.argv[1:])
):
    _cli_parser = _build_cli_parser()
    _cli_parser.print_help() if len(sys.argv) <= 1 else _cli_parser.parse_args()
    raise SystemExit(0)

_SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
_PARENT_DIR = os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = os.path.dirname(_PARENT_DIR)
_GREAT_DIR = os.path.dirname(_GRAND_DIR)
if os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(_GRAND_DIR, "scripts")
elif os.path.basename(_GRAND_DIR) == "lanes" and os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
_PATH_CANDS = (_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)
for _cand_dir in _PATH_CANDS:
    if _cand_dir and _cand_dir not in sys.path and os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)
_STG_INT_DIR = os.path.join(_SCRIPT_DIR, "_internal")
_STG_NKC_DIR = os.path.join(_STG_INT_DIR, "nk_common")
if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and os.path.isdir(_STG_NKC_DIR):
    import _internal as _stg_int, _internal.nk_common as _stg_nkc

    for _pkg_obj, _stg_dir in ((_stg_int, _STG_INT_DIR), (_stg_nkc, _STG_NKC_DIR)):
        _cur_p = list(getattr(_pkg_obj, "__path__", ()))
        _pkg_obj.__path__ = [_stg_dir] + [p for p in _cur_p if os.path.normcase(p) != os.path.normcase(_stg_dir)]

from _internal.nk_common.facade_boot import init_nk_facade, make_lazy_getattr, resolve_facade_workspace_root  # noqa: E402

init_nk_facade(__file__, pkg="tensor_rsi")

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "TensorRSICoExecutor": ("_internal.tensor_rsi.co_executor", "TensorRSICoExecutor"),
}
__all__ = ["TensorRSICoExecutor", "main"]

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    """Risolve pigramente la classe pubblica TensorRSICoExecutor."""
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def _parse_lane_input_stdlib(raw_input: Optional[str]) -> Dict[str, Any]:
    from _internal.nk_common.staging_manifest import no_dup_pairs_hook

    if not raw_input:
        return {}
    s = str(raw_input).strip()
    raw_txt = s if s.startswith("{") else Path(s).read_text(encoding="utf-8-sig")
    parsed = json.loads(raw_txt, object_pairs_hook=lambda p: no_dup_pairs_hook(p, exc_cls=ValueError))
    if not isinstance(parsed, dict):
        raise ValueError("--input deve rappresentare un oggetto JSON.")
    return parsed


def _run_lane_cli_stdlib(args: argparse.Namespace) -> int:
    from _internal.nk_common.parallel_cli_ops import run_tensor_lane_step
    from _internal.nk_common.paths import reconfigure_streams

    reconfigure_streams()
    try:
        eff_root = Path(args.root).resolve() if args.root else Path(resolve_facade_workspace_root(__file__))
        inp = _parse_lane_input_stdlib(args.input)
        need_stdin = args.step == "lane-claim" and not bool(inp.get("refresh")) and not inp.get("claim_secret") and not inp.get("claim_token")
        raw_stdin = sys.stdin.read().strip() if (need_stdin and sys.stdin is not None and not sys.stdin.isatty()) else ""
        res = run_tensor_lane_step(args.step, eff_root, getattr(args, "lane_id", None), inp, stdin_secret=raw_stdin or None)
        print(json.dumps(res, indent=2, ensure_ascii=False) if args.json else f"[OK] step={args.step} lane_id={res.get('lane_id', res.get('count', '-'))}")
        return 0
    except (ValueError, PermissionError, TimeoutError, OSError) as exc:
        err_payload = {"status": "ERROR", "step": args.step, "error": str(exc)}
        print(json.dumps(err_payload, ensure_ascii=False) if args.json else f"[ERROR] {exc}", file=sys.stdout if args.json else sys.stderr)
        return 2


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Punto di ingresso CLI per il Control Plane Tensor-RSI."""
    parser = _build_cli_parser()
    args = parser.parse_args(argv)
    if args.step.startswith("lane-"):
        return _run_lane_cli_stdlib(args)
    return importlib.import_module("_internal.tensor_rsi.co_executor").run_tensor_cli(
        argv=argv,
        parser=parser,
    )


if __name__ == "__main__":
    sys.exit(main())
