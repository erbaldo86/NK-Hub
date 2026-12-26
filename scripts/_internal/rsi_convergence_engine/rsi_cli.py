# [ROLE]: CLI parser and command dispatcher for the RSI Convergence Engine.
"""Consolidated CLI argument parser and command handlers for RSIConvergenceEngine."""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from _internal.rsi_convergence_engine import VIBE_SCAN_SUFFIXES, _workspace_root
from _internal.rsi_convergence_engine.canary_holdout import evaluate_canary_holdout
from _internal.rsi_convergence_engine.ecosystem_verify import verify_ecosystem_impl
from _internal.rsi_convergence_engine.gt14_probes import emit_gt14_bundle_impl
from _internal.rsi_convergence_engine.loop_and_cove import run_vibe_check_impl

_CLI_BOOL_FLAGS: Tuple[Tuple[str, str], ...] = (
    ("--verify", "Verifica Guardia G6"),
    ("--strict-verify", "Pytest reale fail-closed"),
    ("--run-pytest", "Esegue suite pytest"),
    ("--verify-canary", "Canary Holdout read-only"),
    ("--emit-gt14-bundle", "Sonde GT-14 in-process"),
    ("--with-dast", "DAST overlay GT-14"),
    ("--scan-prod-frontend", "Audit frontend produzione"),
    ("--persist-telemetry", "Salva telemetria JSONL"),
    ("--strict-profile", "Rifiuta profili sconosciuti"),
    ("--diff-aware", "Attiva segnale diff Python solo su staging/allowed"),
    ("--with-coverage", "Misura coverage branch in benchmark pytest NVMe"),
    ("--json", "Output JSON"),
    ("--sbfl", "Attiva bridge SBFL Ochiai/Tarantula/DStar"),
    ("--hybrid-fl", "Emette slice AST/sorgente compatte (--sbfl)"),
    ("--tri-pass", "Modalita tri-pass per SBFL bridge (--sbfl)"),
    ("--blind-panel-prepare", "Prepara prompt Clean-Room Blind Verifier Panel"),
    ("--auto-diff", "Genera snapshot diff automatico per Blind Panel"),
    ("--intake-trace", "Verifica tracciabilita requisiti intake e densita mock"),
)
_CLI_STR_FLAGS: Tuple[Tuple[str, str], ...] = (
    ("--bundle-output", "Output JSON GT-14"),
    ("--sast-report", "Path report JSON SAST"),
    ("--mutation-report", "Path report JSON mutation"),
    ("--dast-report", "Path report JSON DAST"),
    ("--test-report", "Path report JSON test suite"),
    ("--coverage-report", "Path report JSON coverage"),
    ("--allowed-files", "CSV file consentiti in .staging/"),
    ("--profile", "Profilo Tensor-RSI (P1..P6)"),
    ("--lane-id", "ID lane di staging isolata"),
    ("--root", "Directory radice"),
    ("--test-cmd", "Comando pytest per --sbfl"),
    ("--target-file", "File target da localizzare (--sbfl)"),
    ("--cwd", "Directory lavoro (--sbfl)"),
    ("--stage-dir", "Cartella staging (--sbfl)"),
    ("--records-file", "File JSON CoverageRecord (--sbfl)"),
    ("--diff-file", "Path diff file (--blind-panel-prepare)"),
    ("--git-base-ref", "Ref base git per diff snapshot"),
    ("--spec-summary", "Sintesi specifica (--blind-panel-prepare)"),
    ("--changed-files", "CSV file modificati (--blind-panel-prepare)"),
    ("--reviewers", "Numero revisori panel"),
    ("--min-quorum", "Quorum minimo Blind Verifier Panel"),
    ("--out-panel-report", "Path output report Blind Verifier Panel"),
    ("--blind-panel-report", "Path report JSON Blind Verifier Panel"),
    ("--intake-spec", "Path file intake_spec JSON/MD"),
)


def _resolve_vibe_target(root_path: Path, vibe_arg: str) -> str:
    if vibe_arg != ".":
        return vibe_arg
    stg_dir = root_path / ".staging"
    if stg_dir.exists() and any(
        p.is_file() and p.suffix.lower() in VIBE_SCAN_SUFFIXES for p in stg_dir.rglob("*")
    ):
        return str(root_path)
    return str(root_path / ".agents") if (root_path / ".agents").exists() else str(root_path)


def _build_rsi_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Motore di Convergenza RSI NK Hub Generation")
    for flag, hlp in _CLI_BOOL_FLAGS:
        parser.add_argument(flag, action="store_true", help=hlp)
    for flag, hlp in _CLI_STR_FLAGS:
        parser.add_argument(flag, type=str, default=None, help=hlp)
    parser.add_argument(
        "--vibe-check", nargs="?", const=".", type=str, default=None, help="Micro-loop Vibe Check"
    )
    parser.add_argument(
        "--blind-panel-aggregate",
        nargs="?",
        const="__STDIN__",
        type=str,
        default=None,
        help="Aggrega e firma i verdetti Blind Verifier Panel",
    )
    parser.add_argument(
        "--benchmark-suite",
        "--suite",
        dest="benchmark_suite",
        type=str,
        default=None,
        help="Target suite pytest",
    )
    parser.add_argument(
        "--collect-pass-coverage",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Raccoglie copertura pass/fail (--sbfl)",
    )
    return parser


def _print_vibe_result(vibe_res: Dict[str, Any], as_json: bool) -> int:
    if as_json:
        print(json.dumps(vibe_res, indent=2))
    else:
        badge = "🟢" if vibe_res["passed"] else "🔴"
        print(
            f"{badge} [RSI-VIBE-CHECK] Stato: {vibe_res['status']} | "
            f"Delta: {vibe_res['delta_k']} | Q: {vibe_res['fitness_q']} "
            f"({vibe_res['elapsed_ms']} ms)"
        )
        for v in vibe_res["violations"]:
            print(f"  - {v}")
    return 0 if vibe_res["passed"] else 1


def _print_verify_result(res: Dict[str, Any], root_path: Path, as_json: bool) -> int:
    if as_json:
        print(json.dumps(res, indent=2))
    else:
        badge = "🟢" if res["passed"] else "🔴"
        print(
            f"{badge} [RSI-VERIFY] Stato: {res['status']} | SCOPE: {root_path} | "
            f"Profilo: {res['profile']} | Delta: {res['delta_k']} | Q: {res['fitness_q']}"
        )
        for v in res["violations"]:
            print(f"  - {v}")
    return 2 if res["status"] == "UNMEASURED" else (0 if res["passed"] else 1)


def _dispatch_with_opt(
    fn: Callable[..., Dict[str, Any]],
    fallback_fn: Callable[..., Dict[str, Any]],
    base_kw: Dict[str, Any],
    opt_kw: Dict[str, Any],
) -> Dict[str, Any]:
    if not opt_kw:
        return fn(**base_kw)
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    return (
        fn(**base_kw, **opt_kw)
        if (
            any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            or all(k in params for k in opt_kw)
        )
        else fallback_fn(**base_kw, **opt_kw)
    )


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
    b_base = {
        "workspace_root": root_path,
        "with_dast": bool(args.with_dast),
        "strict_verify": bool(args.strict_verify),
        "output_path": args.bundle_output,
    }
    b_opt = _collect_opt_kwargs(
        (
            ("mutation_report", args.mutation_report),
            ("dast_report", args.dast_report),
            ("allowed_files", args.allowed_files),
            ("scan_prod_frontend", True if args.scan_prod_frontend else None),
            ("diff_aware", True if args.diff_aware else None),
            ("profile", args.profile),
            ("lane_id", getattr(args, "lane_id", None)),
        )
    )
    bundle_res = _dispatch_with_opt(
        engine.emit_gt14_bundle, lambda **kw: emit_gt14_bundle_impl(engine, **kw), b_base, b_opt
    )
    if args.json:
        print(json.dumps(bundle_res, indent=2, ensure_ascii=False))
    else:
        badge = "🟢" if bundle_res["passed"] else "🔴"
        print(
            f"{badge} [GT14-BUNDLE] Stato: {bundle_res['status']} | "
            f"Probes: {bundle_res['probes_executed']} | Bundle: {bundle_res['bundle_path']} "
            f"({bundle_res['elapsed_ms']} ms)"
        )
    return 0 if bundle_res.get("passed") else 1


def _build_verify_opt_kwargs(args: Any) -> Dict[str, Any]:
    return _collect_opt_kwargs(
        (
            ("test_report", _load_cli_test_report(args.test_report)),
            ("dast_report", args.dast_report),
            ("mutation_report", args.mutation_report),
            ("coverage_report", args.coverage_report),
            ("allowed_files", args.allowed_files),
            ("scan_prod_frontend", True if args.scan_prod_frontend else None),
            ("strict_profile", True if args.strict_profile else None),
            ("diff_aware", True if args.diff_aware else None),
            ("with_coverage", True if args.with_coverage else None),
            ("allow_injected_test_report", False if args.strict_verify else None),
            ("lane_id", getattr(args, "lane_id", None)),
            ("blind_panel_report", getattr(args, "blind_panel_report", None)),
            ("intake_trace", True if getattr(args, "intake_trace", False) else None),
            ("intake_spec", getattr(args, "intake_spec", None)),
        )
    )


def _run_cli_verify_cmd(engine: Any, root_path: Path, args: Any) -> int:
    v_base = {
        "root_dir": root_path,
        "run_pytest": bool(args.run_pytest),
        "profile": args.profile or "code_rsi",
        "benchmark_suite": args.benchmark_suite,
        "sast_report": args.sast_report,
        "strict_verify": bool(args.strict_verify),
        "persist_telemetry": bool(args.persist_telemetry),
    }
    res = _dispatch_with_opt(
        engine.verify_ecosystem,
        lambda **kw: verify_ecosystem_impl(engine, **kw),
        v_base,
        _build_verify_opt_kwargs(args),
    )
    return _print_verify_result(
        res, root_path, bool(args.json) or (not args.verify and not args.strict_verify)
    )


def _handle_verify_canary_cli(args: Any, root_path: Path) -> Optional[int]:
    if not args.verify_canary:
        return None
    in_repo = root_path / "nk_tracking" / "canary_v1.json"
    canary_res = evaluate_canary_holdout(
        holdout_path=(in_repo if in_repo.is_file() else None), require_sha256=True
    )
    if not args.emit_gt14_bundle or not canary_res.get("passed"):
        print(json.dumps(canary_res, indent=2, ensure_ascii=False))
        return 0 if canary_res.get("passed") else 1
    return None


def _handle_blind_panel_cli(args: Any, root_path: Path) -> Optional[int]:
    from _internal.rsi_convergence_engine.blind_verifier_panel import (
        run_blind_panel_aggregate_cli,
        run_blind_panel_prepare_cli,
    )

    if getattr(args, "blind_panel_prepare", False):
        res = run_blind_panel_prepare_cli(
            diff_file=getattr(args, "diff_file", None),
            spec_summary=getattr(args, "spec_summary", None) or "",
            changed_files=getattr(args, "changed_files", None) or "",
            reviewers=int(getattr(args, "reviewers", None) or 2),
            min_quorum=int(getattr(args, "min_quorum", None) or 2),
            workspace_root=root_path,
            lane_id=getattr(args, "lane_id", None),
            intake_spec=getattr(args, "intake_spec", None),
            auto_diff=bool(getattr(args, "auto_diff", False)),
            git_base_ref=getattr(args, "git_base_ref", None),
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if (agg_src := getattr(args, "blind_panel_aggregate", None)) is not None:
        raw_in = sys.stdin.read() if agg_src == "__STDIN__" else agg_src
        res = run_blind_panel_aggregate_cli(
            raw_in,
            min_quorum=int(getattr(args, "min_quorum", None) or 2),
            out_report=getattr(args, "out_panel_report", None),
            workspace_root=root_path,
            lane_id=getattr(args, "lane_id", None),
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("passed") else 1
    return None


def _is_blind_panel_cli_cmd(args: Any) -> bool:
    return bool(
        getattr(args, "blind_panel_prepare", False)
        or getattr(args, "blind_panel_aggregate", None) is not None
    )


def _dispatch_rsi_cli_action(args: Any, engine: Any, root_path: Path) -> int:
    try:
        if _is_blind_panel_cli_cmd(args):
            return _handle_blind_panel_cli(args, root_path)  # type: ignore[return-value]
        if (canary_rc := _handle_verify_canary_cli(args, root_path)) is not None:
            return canary_rc
        if args.emit_gt14_bundle:
            return _run_cli_bundle_cmd(engine, root_path, args)
        if args.vibe_check:
            vibe_res = _dispatch_with_opt(
                engine.run_vibe_check,
                lambda **kw: run_vibe_check_impl(engine, **kw),
                {
                    "target_path": _resolve_vibe_target(root_path, args.vibe_check),
                    "profile": args.profile or "vibe_sprint_micro_rsi",
                    "sast_report": args.sast_report,
                    "strict_verify": bool(args.strict_verify),
                },
                _collect_opt_kwargs((("strict_profile", True if args.strict_profile else None),)),
            )
            return _print_vibe_result(vibe_res, bool(args.json))
        return _run_cli_verify_cmd(engine, root_path, args)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(
            json.dumps({"status": "FAIL", "passed": False, "violations": [str(exc)]}, indent=2)
            if args.json
            else f"🔴 [RSI-CLI] {exc}"
        )
        return 1


def _run_sbfl_cli(args: Any) -> int:
    sub_argv: List[str] = []
    for attr, flag in (
        ("test_cmd", "--test-cmd"),
        ("target_file", "--target-file"),
        ("cwd", "--cwd"),
        ("stage_dir", "--stage-dir"),
        ("lane_id", "--lane-id"),
        ("records_file", "--records-file"),
    ):
        if (val := getattr(args, attr, None)) is not None:
            sub_argv.extend([flag, str(val)])
    if getattr(args, "collect_pass_coverage", True) is False:
        sub_argv.append("--no-collect-pass-coverage")
    for attr, flag in (
        ("hybrid_fl", "--hybrid-fl"),
        ("tri_pass", "--tri-pass"),
        ("json", "--json"),
    ):
        if getattr(args, attr, False):
            sub_argv.append(flag)
    return int(importlib.import_module("_internal.sbfl_pytest_bridge.bridge_core").main(sub_argv))


def run_rsi_cli_impl(
    engine_cls: Any,
    argv: Optional[Sequence[str]] = None,
    default_root: Optional[Path] = None,
    ensure_exports_fn: Optional[Callable[[], Any]] = None,
) -> int:
    """Esegue il parser CLI consolidato del motore di convergenza RSI."""
    args = _build_rsi_parser().parse_args(argv)
    if getattr(args, "sbfl", False):
        return _run_sbfl_cli(args)
    if ensure_exports_fn is not None:
        ensure_exports_fn()
    root_path = Path(args.root).resolve() if args.root else (default_root or _workspace_root)
    return _dispatch_rsi_cli_action(
        args, engine_cls(workspace_root=root_path, root=root_path), root_path
    )


__all__ = [
    "_CLI_BOOL_FLAGS",
    "_CLI_STR_FLAGS",
    "_build_rsi_parser",
    "_build_verify_opt_kwargs",
    "_collect_opt_kwargs",
    "_dispatch_rsi_cli_action",
    "_dispatch_with_opt",
    "_handle_blind_panel_cli",
    "_handle_verify_canary_cli",
    "_is_blind_panel_cli_cmd",
    "_load_cli_test_report",
    "_print_verify_result",
    "_print_vibe_result",
    "_resolve_vibe_target",
    "_run_cli_bundle_cmd",
    "_run_cli_verify_cmd",
    "_run_sbfl_cli",
    "run_rsi_cli_impl",
]
