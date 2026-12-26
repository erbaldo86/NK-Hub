# [ROLE]: Pure-stdlib CLI parser, outcome classifier, and script/overlay CLI helpers.
"""Parser CLI zero-pydantic, classificatore PoC e helper CLI per dast_sandbox_runner."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common.paths import resolve_staging_dir, strip_staging_rel_parts

from .win32_types import _HARNESS_ERR_RE


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser CLI senza importare pydantic su --help."""
    parser = argparse.ArgumentParser(description="NK Hub Generation DAST Shadow Sandbox Runner")
    for fl, kw in (
        ("--script", {"type": str, "help": "Percorso dello script Python da eseguire"}),
        (
            "--overlay-staging",
            {"type": str, "default": None, "help": "Root su cui eseguire la Shadow Run"},
        ),
        (
            "--staging-dir",
            {"type": str, "default": None, "help": "Percorso .staging/ per --overlay-staging"},
        ),
        (
            "--lane-id",
            {"type": str, "default": None, "help": "ID lane isolata in .staging/lanes/<id>/"},
        ),
        ("--fe-cmd", {"type": str, "default": None, "help": "Comando test FE shadow"}),
        (
            "--use-external-cache",
            {
                "dest": "use_external_cache",
                "action": "store_true",
                "default": True,
                "help": "Abilita nk_fe_cache esterna per --fe-cmd (default)",
            },
        ),
        (
            "--no-external-cache",
            {
                "dest": "use_external_cache",
                "action": "store_false",
                "help": "Disabilita nk_fe_cache esterna per --fe-cmd",
            },
        ),
        (
            "--profile",
            {
                "type": str,
                "choices": ("evaluator", "builder"),
                "default": "builder",
                "help": "Profilo sandbox",
            },
        ),
        (
            "--verify-holdout",
            {"action": "store_true", "help": "Verifica fail-closed holdout (richiede evaluator)"},
        ),
        (
            "--allow-governance-overlay",
            {
                "action": "store_true",
                "default": False,
                "help": "Consente overlay di governance/scripts in --verify-holdout",
            },
        ),
        (
            "--sast-report",
            {
                "type": str,
                "default": None,
                "help": "Report SAST firmato HMAC da riusare in single-pass",
            },
        ),
        (
            "--with-coverage",
            {
                "action": "store_true",
                "help": "Abilita misurazione coverage nello stesso pass pytest",
            },
        ),
        (
            "--cov-json",
            {"type": str, "default": None, "help": "Percorso output JSON pytest-cov combinato"},
        ),
        (
            "--browser-e2e",
            {"action": "store_true", "help": "Abilita probe Browser C6 Playwright headless"},
        ),
        (
            "--strict-ci",
            {
                "action": "store_true",
                "help": (
                    "Fail-closed se qualsiasi probe richiesto risulta UNVERIFIED o TOOL_MISSING"
                ),
            },
        ),
        (
            "--no-cache",
            {"action": "store_true", "help": "Disabilita lettura e scrittura evidence cache HMAC"},
        ),
        (
            "--output",
            {
                "type": str,
                "default": None,
                "help": "Percorso file JSON o dir nk_tracking per report",
            },
        ),
        (
            "--report-to-tracking",
            {"action": "store_true", "help": "Salva report automatico in nk_tracking/"},
        ),
        ("--timeout", {"type": float, "default": 10.0, "help": "Timeout in secondi"}),
        ("--json", {"action": "store_true", "help": "Stampa il report in JSON"}),
    ):
        parser.add_argument(fl, **kw)
    return parser


def _resolve_hub_repo_root() -> Path:
    scripts_dir = Path(__file__).resolve().parents[2]
    idx, _rel, _lane = strip_staging_rel_parts(scripts_dir.parts)
    return Path(*scripts_dir.parts[:idx]) if idx > 0 else scripts_dir.parent


def classify_poc_outcome(
    exit_code: int, stdout: str, stderr: str, timed_out: bool = False, memory_exceeded: bool = False
) -> str:
    """Classifica l'esito del Referee PoC: EXPLOIT_CONFIRMED, HARNESS_ERROR o REFUTED."""
    if exit_code == 0 and not timed_out and not memory_exceeded:
        return "REFUTED"
    primary_err = stderr if stderr.strip() else stdout
    return (
        "HARNESS_ERROR"
        if (not timed_out and not memory_exceeded and _HARNESS_ERR_RE.search(primary_err))
        else "EXPLOIT_CONFIRMED"
    )


def _is_reusable_sast_payload(data: Any) -> bool:
    """Verifica se un report SAST firmato e riusabile in DAST
    (PASS o UNVERIFIED non-polyglot-fail)."""
    if not isinstance(data, dict):
        return False
    tot_v = data.get("total_violations", 1)
    if isinstance(tot_v, bool) or not isinstance(tot_v, int) or tot_v != 0:
        return False
    if data.get("passed") is True:
        return True
    if data.get("passed") is None and str(data.get("status") or "").strip().upper() == "UNVERIFIED":
        poly = data.get("polyglot_lint")
        return poly is None or (isinstance(poly, dict) and poly.get("passed") is True)
    return False


def _prepare_verify_holdout_args(args: Any, sys_mod: Any) -> Optional[int]:
    if getattr(args, "verify_holdout", False):
        args.no_cache = True
    if not args.verify_holdout or args.overlay_staging:
        return None
    if (norm_profile := args.profile.strip().lower()) != "evaluator":
        fail_payload = {
            "status": "FAIL",
            "passed": False,
            "profile": norm_profile,
            "error": "--verify-holdout richiede --profile evaluator",
        }
        print(
            json.dumps(fail_payload, indent=2, ensure_ascii=False)
        ) if args.json else sys_mod.stderr.write(f"[FAIL] {fail_payload['error']}\n")
        return 1
    args.overlay_staging = str(_resolve_hub_repo_root())
    return None


def _attach_optional_overlay_args(call_kwargs: Dict[str, Any], args: Any) -> None:
    for attr_nm, kw_nm, conv in (
        ("lane_id", "lane_id", str),
        ("sast_report", "sast_report", Path),
        ("cov_json", "cov_json_out", Path),
    ):
        if raw_v := getattr(args, attr_nm, None):
            call_kwargs[kw_nm] = conv(raw_v)
    if getattr(args, "with_coverage", False):
        call_kwargs["with_coverage"] = True
    if getattr(args, "browser_e2e", False):
        call_kwargs["run_browser_e2e"] = True
    if getattr(args, "allow_governance_overlay", False):
        call_kwargs["allow_governance_overlay"] = True
    if getattr(args, "strict_ci", False):
        call_kwargs["strict_ci"] = True


def _build_overlay_call_kwargs(
    args: Any, overlay_root: Path, shadow_timeout: float
) -> Dict[str, Any]:
    call_kwargs: Dict[str, Any] = {
        "repo_root": overlay_root,
        "staging_dir": Path(args.staging_dir) if args.staging_dir else None,
        "timeout_sec": shadow_timeout,
        "profile": args.profile,
    }
    if args.verify_holdout:
        call_kwargs["verify_holdout"], call_kwargs["no_cache"] = True, True
    elif getattr(args, "no_cache", False):
        call_kwargs["no_cache"] = True
    _attach_optional_overlay_args(call_kwargs, args)
    return call_kwargs


def _maybe_save_overlay_tracking_report(
    args: Any, overlay_root: Path, res: Dict[str, Any], out_payload: Any, write_rep_fn: Any
) -> None:
    if args.output or args.report_to_tracking:
        saved_rep = write_rep_fn(
            res, overlay_root.resolve() / "nk_tracking", explicit_output=args.output
        )
        if isinstance(out_payload, dict) and not isinstance(res.get("report_signature"), dict):
            out_payload["tracking_report_file"] = str(saved_rep)


def _run_overlay_cli(args: Any, overlay_fn: Any, write_rep_fn: Any) -> int:
    overlay_root = Path(args.overlay_staging)
    res = overlay_fn(
        **_build_overlay_call_kwargs(args, overlay_root, max(float(args.timeout), 120.0))
    )
    out_payload = dict(res) if isinstance(res, dict) else res
    _maybe_save_overlay_tracking_report(args, overlay_root, res, out_payload, write_rep_fn)
    summary_line = (
        f"[DAST-OVERLAY-STAGING] Status: {res['status']}"
        f" | Overlay Files: {res.get('overlay_files_count', 0)}"
        f" | Cleaned: {res.get('sandbox_cleaned', False)}"
        f" ({res.get('duration_sec', 0.0)} s)"
    )
    print(json.dumps(out_payload, indent=2, ensure_ascii=False)) if args.json else print(
        summary_line
    )
    return 0 if res.get("passed") else 1


def _mount_script_into_overlay(
    sb: Any,
    src_script: Path,
    overlay_root: Path,
    stg_dir: Path,
    norm_prof: str,
    copy_pkg_fn: Any,
    strip_paths: Sequence[str],
) -> Tuple[str, List[str]]:
    for base_dir, check_strip in ((stg_dir, False), (overlay_root, True)):
        if base_dir.exists() and src_script.is_relative_to(base_dir):
            rel = src_script.relative_to(base_dir)
            rel_posix = rel.as_posix()
            if (
                check_strip
                and norm_prof == "builder"
                and any(rel_posix == p or rel_posix.startswith(f"{p}/") for p in strip_paths)
            ):
                raise ValueError(f"Script holdout vietato in profilo builder: {rel_posix}")
            if not (sb.sandbox_dir / rel).is_file():
                sb.copy_file(src_script, rel_posix)
            return rel_posix, [str(sb.sandbox_dir), str((sb.sandbox_dir / rel).parent)]
    target_rel = src_script.name
    if (sb.sandbox_dir / target_rel).exists():
        target_rel = f"_nk_poc_{uuid.uuid4().hex[:8]}.py"
    sb.copy_file(src_script, target_rel)
    return target_rel, [str(sb.sandbox_dir)]


def _compose_sandbox_pythonpath(
    sb_dir: Path, py_roots: Sequence[str], src_script: Path, norm_prof: str, has_overlay: bool
) -> str:
    ordered: List[str] = [str(sb_dir)] + [
        str(c)
        for n in ("scripts", "src", "src_app", "app", "backend")
        if (c := sb_dir / n).is_dir()
    ]
    for r in py_roots:
        if r not in ordered:
            ordered.append(r)
    if norm_prof != "builder" and not has_overlay:
        for fallback in (str(src_script.parent), str(src_script.parent.parent)):
            if fallback not in ordered:
                ordered.append(fallback)
    return os.pathsep.join(ordered)


def _save_compact_poc_report(
    report: Any,
    outcome: str,
    src_script: Path,
    target_rel: str,
    overlay_root: Optional[Path],
    overlay_files_count: int,
    norm_prof: str,
    write_rep_fn: Any,
) -> Path:
    diag_dir = Path(tempfile.gettempdir()) / "nk_diagnostics"
    poc_path = diag_dir / f"dast_poc_{uuid.uuid4().hex[:8]}.json"
    compact_payload: Dict[str, Any] = {
        "sandbox_id": report.sandbox_id,
        "script": str(src_script),
        "target_rel": target_rel,
        "overlay_root": str(overlay_root) if overlay_root is not None else None,
        "profile": norm_prof,
        "outcome": outcome,
        "exit_code": report.exit_code,
        "success": report.success,
        "timed_out": report.timed_out,
        "memory_exceeded": report.memory_exceeded,
        "duration_sec": report.duration_sec,
        "peak_memory_bytes": report.peak_memory_bytes,
        "overlay_files_count": overlay_files_count,
        "stdout": report.stdout,
        "stderr": report.stderr,
    }
    return write_rep_fn(compact_payload, diag_dir, explicit_output=poc_path)


def _resolve_script_staging_dir(overlay_root: Optional[Path], args: Any) -> Optional[Path]:
    if overlay_root is not None:
        return resolve_staging_dir(
            overlay_root, lane_id=getattr(args, "lane_id", None), staging_dir=args.staging_dir
        )[0]
    return Path(args.staging_dir).resolve() if args.staging_dir else None


__all__ = [
    "_attach_optional_overlay_args",
    "_build_cli_parser",
    "_build_overlay_call_kwargs",
    "_compose_sandbox_pythonpath",
    "_is_reusable_sast_payload",
    "_maybe_save_overlay_tracking_report",
    "_mount_script_into_overlay",
    "_prepare_verify_holdout_args",
    "_resolve_hub_repo_root",
    "_resolve_script_staging_dir",
    "_run_overlay_cli",
    "_save_compact_poc_report",
    "classify_poc_outcome",
]
