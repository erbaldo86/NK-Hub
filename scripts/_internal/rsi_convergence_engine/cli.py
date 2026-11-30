# -*- coding: utf-8 -*-
"""Parser CLI e dispatcher per RSIConvergenceEngine."""

from __future__ import annotations

import argparse
import inspect
import json
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from _internal.rsi_convergence_engine.benchmark_and_vibe import run_vibe_check_impl
from _internal.rsi_convergence_engine.canary_holdout import evaluate_canary_holdout
from _internal.rsi_convergence_engine.constants import VIBE_SCAN_SUFFIXES, _workspace_root
from _internal.rsi_convergence_engine.ecosystem_verify import verify_ecosystem_impl
from _internal.rsi_convergence_engine.gt14_probes import emit_gt14_bundle_impl

_CLI_BOOL_FLAGS: Tuple[Tuple[str, str], ...] = (
    ("--verify", "Verifica Guardia G6"), ("--strict-verify", "Pytest reale fail-closed"),
    ("--run-pytest", "Esegue suite pytest"), ("--ab-benchmark", "Legacy dismessa"),
    ("--verify-canary", "Canary Holdout read-only"), ("--emit-gt14-bundle", "Sonde GT-14 in-process"),
    ("--with-dast", "DAST overlay GT-14"), ("--scan-prod-frontend", "Audit frontend produzione"),
    ("--persist-telemetry", "Salva telemetria JSONL"), ("--strict-profile", "Rifiuta profili sconosciuti"),
    ("--diff-aware", "Attiva segnale diff Python solo su staging/allowed"), ("--json", "Output JSON"),
)
_CLI_STR_FLAGS: Tuple[Tuple[str, str], ...] = (
    ("--bundle-output", "Output JSON GT-14"), ("--sast-report", "Path report JSON SAST"),
    ("--mutation-report", "Path report JSON mutation"), ("--dast-report", "Path report JSON DAST"),
    ("--test-report", "Path report JSON test suite"), ("--coverage-report", "Path report JSON coverage"),
    ("--allowed-files", "CSV file consentiti in .staging/"), ("--profile", "Profilo Tensor-RSI (P1..P6)"),
    ("--lane-id", "ID lane di staging isolata"), ("--root", "Directory radice"),
)


def _resolve_vibe_target(root_path: Path, vibe_arg: str) -> str:
    if vibe_arg != ".":
        return vibe_arg
    stg_dir = root_path / ".staging"
    if stg_dir.exists() and any(p.is_file() and p.suffix.lower() in VIBE_SCAN_SUFFIXES for p in stg_dir.rglob("*")):
        return str(root_path)
    return str(root_path / ".agents") if (root_path / ".agents").exists() else str(root_path)


def _build_rsi_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Motore di Convergenza RSI NK Hub Generation")
    for flag, hlp in _CLI_BOOL_FLAGS:
        parser.add_argument(flag, action="store_true", help=hlp)
    for flag, hlp in _CLI_STR_FLAGS:
        parser.add_argument(flag, type=str, default=None, help=hlp)
    parser.add_argument("--vibe-check", nargs="?", const=".", type=str, default=None, help="Micro-loop Vibe Check")
    parser.add_argument("--benchmark-suite", "--suite", dest="benchmark_suite", type=str, default=None, help="Target suite pytest")
    return parser


def _print_vibe_result(vibe_res: Dict[str, Any], as_json: bool) -> int:
    if as_json:
        print(json.dumps(vibe_res, indent=2))
    else:
        sym = "🟢" if vibe_res["passed"] else "🔴"
        print(f"{sym} [RSI-VIBE-CHECK] Stato: {vibe_res['status']} | Delta: {vibe_res['delta_k']} | Q: {vibe_res['fitness_q']} ({vibe_res['elapsed_ms']} ms)")
        for v in vibe_res["violations"]:
            print(f"  - {v}")
    return 0 if vibe_res["passed"] else 1


def _print_verify_result(res: Dict[str, Any], root_path: Path, as_json: bool) -> int:
    if as_json:
        print(json.dumps(res, indent=2))
    else:
        sym = "🟢" if res["passed"] else "🔴"
        print(f"{sym} [RSI-VERIFY] Stato: {res['status']} | SCOPE: {root_path} | Profilo: {res['profile']} | Delta: {res['delta_k']} | Q: {res['fitness_q']}")
        for v in res["violations"]:
            print(f"  - {v}")
    return 2 if res["status"] == "UNMEASURED" else (0 if res["passed"] else 1)


def _dispatch_with_opt(fn: Callable[..., Dict[str, Any]], fallback_fn: Callable[..., Dict[str, Any]], base_kw: Dict[str, Any], opt_kw: Dict[str, Any]) -> Dict[str, Any]:
    if not opt_kw:
        return fn(**base_kw)
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()) or all(k in params for k in opt_kw):
        return fn(**base_kw, **opt_kw)
    return fallback_fn(**base_kw, **opt_kw)


def _collect_opt_kwargs(pairs: Tuple[Tuple[str, Any], ...]) -> Dict[str, Any]:
    return {k: v for k, v in pairs if v is not None}


def _load_cli_test_report(path_str: Optional[str]) -> Optional[Dict[str, Any]]:
    if not path_str:
        return None
    rep_p = Path(path_str)
    if not rep_p.is_file():
        raise ValueError(f"test_report non trovato: {rep_p}")
    try:
        payload = json.loads(rep_p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"test_report JSON invalido: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("test_report non valido: atteso dizionario JSON.")
    return payload


def _run_cli_bundle_cmd(engine: Any, root_path: Path, args: Any) -> int:
    b_base = {"workspace_root": root_path, "with_dast": bool(args.with_dast), "strict_verify": bool(args.strict_verify), "output_path": args.bundle_output}
    b_opt = _collect_opt_kwargs((
        ("mutation_report", args.mutation_report),
        ("dast_report", args.dast_report),
        ("allowed_files", args.allowed_files),
        ("scan_prod_frontend", True if args.scan_prod_frontend else None),
        ("diff_aware", True if args.diff_aware else None),
        ("profile", args.profile),
        ("lane_id", getattr(args, "lane_id", None)),
    ))
    bundle_res = _dispatch_with_opt(engine.emit_gt14_bundle, lambda **kw: emit_gt14_bundle_impl(engine, **kw), b_base, b_opt)
    if args.json:
        print(json.dumps(bundle_res, indent=2, ensure_ascii=False))
    else:
        sym = "🟢" if bundle_res["passed"] else "🔴"
        print(f"{sym} [GT14-BUNDLE] Stato: {bundle_res['status']} | Probes: {bundle_res['probes_executed']} | Bundle: {bundle_res['bundle_path']} ({bundle_res['elapsed_ms']} ms)")
    return 0 if bundle_res.get("passed") else 1


def _build_verify_opt_kwargs(args: Any) -> Dict[str, Any]:
    test_rep_dict = _load_cli_test_report(args.test_report)
    return _collect_opt_kwargs((
        ("test_report", test_rep_dict), ("dast_report", args.dast_report), ("mutation_report", args.mutation_report),
        ("coverage_report", args.coverage_report), ("allowed_files", args.allowed_files),
        ("scan_prod_frontend", True if args.scan_prod_frontend else None),
        ("strict_profile", True if args.strict_profile else None),
        ("diff_aware", True if args.diff_aware else None),
        ("allow_injected_test_report", False if args.strict_verify else None),
        ("lane_id", getattr(args, "lane_id", None)),
    ))


def _run_cli_verify_cmd(engine: Any, root_path: Path, args: Any) -> int:
    v_base = {"root_dir": root_path, "run_pytest": bool(args.run_pytest), "profile": args.profile or "code_rsi", "benchmark_suite": args.benchmark_suite, "sast_report": args.sast_report, "strict_verify": bool(args.strict_verify), "persist_telemetry": bool(args.persist_telemetry)}
    v_opt = _build_verify_opt_kwargs(args)
    res = _dispatch_with_opt(engine.verify_ecosystem, lambda **kw: verify_ecosystem_impl(engine, **kw), v_base, v_opt)
    return _print_verify_result(res, root_path, bool(args.json) or (not args.verify and not args.strict_verify))


def _handle_verify_canary_cli(args: Any, root_path: Path) -> Optional[int]:
    if not args.verify_canary:
        return None
    canary_res = evaluate_canary_holdout(holdout_path=root_path / "nk_tracking" / "canary_v1.json", require_sha256=True)
    if not args.emit_gt14_bundle or not canary_res.get("passed"):
        print(json.dumps(canary_res, indent=2, ensure_ascii=False))
        return 0 if canary_res.get("passed") else 1
    return None


def _dispatch_rsi_cli_action(args: Any, engine: Any, root_path: Path) -> int:
    try:
        if args.ab_benchmark:
            ab_res = engine.run_ab_benchmark(suite_path=Path(args.benchmark_suite) if args.benchmark_suite else None)
            print(json.dumps(ab_res, indent=2, ensure_ascii=False))
            return 0 if ab_res.get("passed") else 1
        if (canary_rc := _handle_verify_canary_cli(args, root_path)) is not None:
            return canary_rc
        if args.emit_gt14_bundle:
            return _run_cli_bundle_cmd(engine, root_path, args)
        if args.vibe_check:
            vibe_res = _dispatch_with_opt(engine.run_vibe_check, lambda **kw: run_vibe_check_impl(engine, **kw), {"target_path": _resolve_vibe_target(root_path, args.vibe_check), "profile": args.profile or "vibe_sprint_micro_rsi", "sast_report": args.sast_report, "strict_verify": bool(args.strict_verify)}, _collect_opt_kwargs((("strict_profile", True if args.strict_profile else None),)))
            return _print_vibe_result(vibe_res, bool(args.json))
        return _run_cli_verify_cmd(engine, root_path, args)
    except ValueError as exc:
        print(json.dumps({"status": "FAIL", "passed": False, "violations": [str(exc)]}, indent=2) if args.json else f"🔴 [RSI-CLI] {exc}")
        return 1


def run_rsi_cli_impl(
    engine_cls: Any,
    argv: Optional[Sequence[str]] = None,
    default_root: Optional[Path] = None,
    ensure_exports_fn: Optional[Callable[[], Any]] = None,
) -> int:
    """Esegue il parser CLI consolidato del motore di convergenza RSI."""
    args = _build_rsi_parser().parse_args(argv)
    if ensure_exports_fn is not None:
        ensure_exports_fn()
    root_path = Path(args.root).resolve() if args.root else (default_root or _workspace_root)
    return _dispatch_rsi_cli_action(args, engine_cls(workspace_root=root_path, root=root_path), root_path)
