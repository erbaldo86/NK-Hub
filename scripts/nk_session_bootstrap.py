#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Fast-stat session bootstrap gate, WAL hygiene, handoff verify, and CLI facade.
"""
Session Bootstrap Gate Fast-Stat per NK Hub Generation 1.0.0-Generation.
Modulo: nk_session_bootstrap.py.
@domain_id: DOM-01
Implementa [RULE-00.4], [RULE-00.5], BOOT-01, mutex canonico 2PC, quarantena WAL,
--handoff-verify e --preflight.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def _build_bootstrap_parser() -> Any:
    """Costruisce il parser CLI per Bootstrap Gate Fast-Stat e --preflight."""
    import argparse

    parser = argparse.ArgumentParser(
        description="NK Hub Generation Fast-Stat Session Bootstrap Gate 1.0.0-Generation"
    )
    parser.add_argument(
        "--force-full",
        action="store_true",
        help="Ignora la cache Fast-Stat ed esegue la scansione completa",
    )
    parser.add_argument("--json", action="store_true", help="Stampa il risultato in formato JSON")
    parser.add_argument(
        "--conversation-id", type=str, default=None, help="ID della conversazione attiva"
    )
    parser.add_argument(
        "--transcript", type=str, default=None, help="Percorso esplicito del file transcript.jsonl"
    )
    parser.add_argument(
        "--prompt",
        type=str,
        default=None,
        help="Prompt utente esplicito per verifica single-pass onboarding (BOOT-01)",
    )
    parser.add_argument(
        "--hook", action="store_true", help="Esegue il bootstrap in modalita hook SessionStart"
    )
    parser.add_argument(
        "--project-root",
        type=str,
        default=None,
        help="Percorso radice del workspace o progetto da verificare",
    )
    parser.add_argument(
        "--handoff-verify",
        action="store_true",
        help="Verifica live integrita, staging e SHA-256 dell'handoff ricevuto",
    )
    parser.add_argument(
        "--handoff-file",
        type=str,
        default=None,
        help="Percorso opzionale del file handoff da verificare",
    )
    parser.add_argument(
        "--preflight",
        choices=("check", "conflicts", "waves", "gc-drain"),
        default=None,
        help="Esegue controllo preflight/conflicts/waves/gc-drain",
    )
    parser.add_argument(
        "--check-only", action="store_true", help="Verifica preflight in sola lettura"
    )
    parser.add_argument(
        "--root", type=str, default=None, help="Directory radice workspace per --preflight"
    )
    parser.add_argument(
        "--plans-json", type=str, default=None, help="Path o JSON inline per conflicts/waves"
    )
    parser.add_argument(
        "--max-age-hours",
        type=float,
        default=24.0,
        help="Eta massima artefatti in ore (--preflight gc-drain)",
    )
    parser.add_argument(
        "--gc-budget-sec",
        type=float,
        default=10.0,
        help="Budget temporale GC in secondi (--preflight gc-drain)",
    )
    parser.add_argument(
        "--gc-max-items",
        type=int,
        default=2048,
        help="Limite massimo elementi per categoria (--preflight gc-drain)",
    )
    parser.add_argument(
        "--probe-env", action="store_true", help="Esegue la sonda delle capacita ambiente Python/OS"
    )
    parser.add_argument(
        "--check-module",
        type=str,
        default=None,
        metavar="NAME",
        help="Verifica disponibilita singolo modulo (--probe-env)",
    )
    parser.add_argument(
        "--export",
        type=str,
        default=None,
        metavar="PATH",
        help="Esporta il report --probe-env in JSON",
    )
    parser.add_argument(
        "--strict", action="store_true", help="Restituisce codice 1 se status --probe-env != PASS"
    )
    parser.add_argument(
        "--scaffold-external",
        action="store_true",
        help="Crea/adegua un progetto esterno in isolamento",
    )
    parser.add_argument(
        "--name", type=str, default=None, help="Nome del progetto esterno (--scaffold-external)"
    )
    parser.add_argument(
        "--target",
        type=str,
        default=None,
        help="Percorso target esterno a NK-Hub (--scaffold-external)",
    )
    parser.add_argument(
        "--template",
        choices=("python", "node-ts", "fullstack"),
        default="python",
        help="Template progetto esterno (--scaffold-external)",
    )
    parser.add_argument(
        "--retrofit",
        action="store_true",
        help="Adegua progetto esistente senza sovrascrivere (--scaffold-external)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simula senza scrivere su disco (--scaffold-external)",
    )
    parser.add_argument(
        "--force", action="store_true", help="Forza sovrascrittura (--scaffold-external)"
    )
    parser.add_argument(
        "--with-idor-guard",
        action="store_true",
        help="Include guard e test IDOR opt-in (--scaffold-external)",
    )
    parser.add_argument(
        "--data-isolation",
        type=str,
        default=None,
        help="Profilo isolamento dati (--scaffold-external)",
    )
    parser.add_argument(
        "--ux-mode",
        choices=("vibe", "pro"),
        default=None,
        help="Profilo UX per nk_project.json (--scaffold-external)",
    )
    return parser


if __name__ == "__main__" and any(arg in ("-h", "--help") for arg in sys.argv[1:]):
    _build_bootstrap_parser().parse_args()
    raise SystemExit(0)

_SCRIPT_DIR = Path(__file__).resolve().parent
_PROD_SCRIPTS = (
    _SCRIPT_DIR.parent.parent / "scripts"
    if _SCRIPT_DIR.parent.name == ".staging"
    else (
        _SCRIPT_DIR.parent.parent.parent.parent / "scripts"
        if _SCRIPT_DIR.parent.parent.name == "lanes"
        and _SCRIPT_DIR.parent.parent.parent.name == ".staging"
        else _SCRIPT_DIR
    )
)
if str(_PROD_SCRIPTS) not in sys.path and _PROD_SCRIPTS.is_dir():
    sys.path.insert(0, str(_PROD_SCRIPTS))

from _boot import boot_facade  # noqa: E402

boot_facade(__file__, pkg="nk_session_bootstrap")

from _internal.nk_session_bootstrap.constants import (  # noqa: E402, F401
    BINARY_CHUNK_SIZE,
    FAST_CACHE_TTL_SECONDS,
    HUB_ROOT,
    MAX_EXACT_COUNT_BYTES,
    ONBOARDING_TRIGGERS,
    STATE_CACHE_TTL_SECONDS,
    SUPPORTED_MODEL_PROFILES,
    TAIL_READ_BYTES_LIMIT,
    TRANSCRIPT_MAX_AGE_SECONDS,
    _BOOTSTRAP_LOCK,
    _ERROR_ACCESS_DENIED,
    _INVALID_HANDLE_VALUE,
    _UNTRUSTED_COMPACTION_SOURCES,
    _UNTRUSTED_COMPACTION_TYPES,
    _WAIT_ABANDONED_0,
    _WAIT_OBJECT_0,
    _register_facade_module,
    reconfigure_streams,
)

_register_facade_module(sys.modules.get(__name__))

_B = "_internal.nk_session_bootstrap.bootstrap"
_HV = "_internal.nk_session_bootstrap.handoff_verify"
_C = "_internal.nk_session_bootstrap.constants"
_RT = "_internal.nk_session_bootstrap.resilience_tail"
_PF = "_internal.nk_session_bootstrap.preflight"
_PFS = "_internal.nk_session_bootstrap.preflight_ssot"

_LAZY_EXPORT_MAP: Dict[str, tuple[str, str]] = {
    "NKSessionBootstrap": (_B, "NKSessionBootstrap"),
    "PreflightHealthChecker": (_PF, "PreflightHealthChecker"),
    "probe_environment": (_PF, "probe_environment"),
    "check_module_availability": (_PFS, "check_module_availability"),
    "format_human_readable": (_PFS, "format_human_readable"),
    "safe_remove_dir": (_PF, "safe_remove_dir"),
    "safe_remove_file": (_PF, "safe_remove_file"),
    "_compute_fast_traffic_light": (_C, "_compute_fast_traffic_light"),
    "_is_compaction_record_dict": (_C, "_is_compaction_record_dict"),
    "NKContextSentry": (_C, "NKContextSentry"),
    "_get_win32_k32": (_C, "_get_win32_k32"),
    "_k32": (_C, "_k32"),
    "_k32_initialized": (_C, "_k32_initialized"),
    "_parse_iso_epoch": (_C, "_parse_iso_epoch"),
    "_scripts_dir": (_C, "_scripts_dir"),
    "_staging_scripts_dir": (_C, "_staging_scripts_dir"),
    "_valid_token_int": (_C, "_valid_token_int"),
    "_workspace_root": (_C, "_workspace_root"),
    "_analyze_step_record_resilience": (_RT, "_analyze_step_record_resilience"),
    "_build_context_warning": (_RT, "_build_context_warning"),
    "_extract_record_context_tokens": (_RT, "_extract_record_context_tokens"),
    "_inspect_tail_resilience_risks": (_RT, "_inspect_tail_resilience_risks"),
}


def run_bootstrap(
    workspace_root: Optional[Path] = None,
    transcript_path: Optional[Path] = None,
    conversation_id: Optional[str] = None,
    fast_stat: bool = True,
    prompt: Optional[str] = None,
    handoff_verify: bool = False,
    handoff_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """Delega pigramente l'esecuzione bootstrap Fast-Stat preservando il contratto facciata."""
    return importlib.import_module(_B).run_bootstrap(
        workspace_root=workspace_root,
        transcript_path=transcript_path,
        conversation_id=conversation_id,
        fast_stat=fast_stat,
        prompt=prompt,
        handoff_verify=handoff_verify,
        handoff_file=handoff_file,
    )


def verify_fast_stat_invariant(
    workspace_root: Optional[Path] = None, conversation_id: Optional[str] = None
) -> Dict[str, Any]:
    """Delega pigramente la verifica dell'invariante Fast-Stat."""
    return importlib.import_module(_B).verify_fast_stat_invariant(
        workspace_root=workspace_root, conversation_id=conversation_id
    )


def verify_project_isolation(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Delega pigramente la verifica dell'isolamento della root."""
    return importlib.import_module(_B).verify_project_isolation(workspace_root=workspace_root)


def enforce_wal_hygiene(
    workspace_root: Optional[Path] = None, ttl_seconds: float = 60.0
) -> Dict[str, Any]:
    """Delega pigramente la bonifica dei file WAL scaduti."""
    return importlib.import_module(_B).enforce_wal_hygiene(
        workspace_root=workspace_root, ttl_seconds=ttl_seconds
    )


def verify_handoff_envelope_live(
    hub_root: Path,
    project_root: Path,
    prompt_text: Optional[str] = None,
    handoff_file: Optional[Path] = None,
    transcript_path: Optional[Path] = None,
    receiver_cid: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Delega pigramente verify_handoff_envelope_live evitando import di handoff_verify su Fast-Stat.
    """
    return importlib.import_module(_HV).verify_handoff_envelope_live(
        hub_root=hub_root,
        project_root=project_root,
        prompt_text=prompt_text,
        handoff_file=handoff_file,
        transcript_path=transcript_path,
        receiver_cid=receiver_cid,
    )


def get_canonical_repo_batch_mutex_name(root: Path) -> str:
    """Calcola il nome mutex canonico 2PC delegando al modulo leggero constants."""
    return importlib.import_module(_C).get_canonical_repo_batch_mutex_name(root)


def __getattr__(name: str) -> Any:
    """Risolve pigramente le costanti e gli helper diagnostici secondari."""
    spec = _LAZY_EXPORT_MAP.get(name)
    if spec is not None:
        val = getattr(importlib.import_module(spec[0]), spec[1])
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def _first_str_value(mapping: Dict[str, Any], keys: tuple[str, ...]) -> Optional[str]:
    """Restituisce la prima stringa non vuota associata alle chiavi fornite."""
    for key in keys:
        raw = mapping.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return None


def _read_hook_stdin_fields(
    conv_id: Optional[str], transcript_arg: Optional[str], prompt_arg: Optional[str]
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Estrae conversationId, transcriptPath e prompt dallo stdin hook JSON."""
    if sys.stdin.isatty():
        return conv_id, transcript_arg, prompt_arg
    try:
        raw_stdin = sys.stdin.read()
        hp = json.loads(raw_stdin) if raw_stdin.strip() else None
    except (OSError, ValueError):
        return conv_id, transcript_arg, prompt_arg
    if not isinstance(hp, dict):
        return conv_id, transcript_arg, prompt_arg
    conv_id = conv_id or _first_str_value(hp, ("conversationId", "conversation_id"))
    transcript_arg = transcript_arg or _first_str_value(hp, ("transcriptPath", "transcript_path"))
    if prompt_arg is None:
        prompt_arg = _first_str_value(
            hp, ("lastUserInput", "last_user_input", "prompt", "userPrompt", "user_prompt")
        )
    return conv_id, transcript_arg, prompt_arg


def _print_bootstrap_human_report(res: Dict[str, Any]) -> None:
    """Formatta su stdout il riepilogo leggibile dei controlli Bootstrap Fast-Stat."""
    status = res["status"]
    elapsed_ms = float(res.get("duration_ms", 0.0))
    checks = res.get("checks", {})
    iso_ok = checks.get("project_isolation", {}).get("passed", True)
    wal_ok = checks.get("wal_hygiene", {}).get("passed", True)
    ctx_st = str(checks.get("context_sentry", {}).get("status", "GREEN"))
    ob_label = (
        "BYPASSED"
        if res.get("onboarding_bypass") == "ONBOARDING_BYPASS_VERIFIED"
        else "GATE_ACTIVE"
    )
    root_st = "PASS" if iso_ok else "FAIL"
    wal_st = "PASS" if wal_ok else "FAIL"
    print(
        f"[BOOTSTRAP: {status} | {elapsed_ms:.2f}ms | Root: {root_st} | WAL: {wal_st} | "
        f"Context: {ctx_st} | ONBOARDING: {ob_label}]"
    )
    hv_chk = checks.get("handoff_verify")
    if isinstance(hv_chk, dict):
        hv_st = hv_chk.get("status", "UNKNOWN")
        hv_prov = hv_chk.get("provenance", "")
        hv_cache = hv_chk.get("cache_mode", "")
        print(f"[HANDOFF_VERIFY: {hv_st} | Provenance: {hv_prov} | Cache: {hv_cache}]")
    for check_name, check_data in checks.items():
        print(f"  - {check_name}: {check_data.get('details', check_data)}")
    if res.get("staging_dirty_warning"):
        print("  - staging_dirty_warning: True (.staging contains pending files)")
    for issue in res.get("issues", []):
        print(f"  [ALERT] {issue}")


def _maybe_run_probe_env(args: Any) -> Optional[int]:
    """Esegue --probe-env se richiesto, restituendo il codice di uscita."""
    if not (
        getattr(args, "probe_env", False)
        or getattr(args, "check_module", None)
        or getattr(args, "export", None)
    ):
        return None
    return int(
        importlib.import_module(_PF).run_probe_env_cli(
            check_module=args.check_module,
            export_path=args.export,
            as_json=bool(args.json),
            strict=bool(args.strict),
        )
    )


def _maybe_run_scaffold_external(args: Any, parser: Any) -> Optional[int]:
    """Delega --scaffold-external a _internal.external_project_scaffolder."""
    if not getattr(args, "scaffold_external", False):
        return None
    if not getattr(args, "name", None):
        parser.error("--name e' obbligatorio con --scaffold-external.")
    sub_argv: List[str] = ["--name", str(args.name)]
    if getattr(args, "target", None) is not None:
        sub_argv.extend(["--target", str(args.target)])
    if (template := getattr(args, "template", None)) is not None:
        sub_argv.extend(["--template", str(template)])
    if (data_iso := getattr(args, "data_isolation", None)) is not None:
        sub_argv.extend(["--data-isolation", str(data_iso)])
    if (ux_mode := getattr(args, "ux_mode", None)) is not None:
        sub_argv.extend(["--ux-mode", str(ux_mode)])
    for attr, flag in (
        ("retrofit", "--retrofit"),
        ("dry_run", "--dry-run"),
        ("force", "--force"),
        ("with_idor_guard", "--with-idor-guard"),
        ("json", "--json"),
    ):
        if getattr(args, attr, False):
            sub_argv.append(flag)
    return int(importlib.import_module("_internal.external_project_scaffolder").main(sub_argv))


def _maybe_run_preflight(args: Any) -> Optional[int]:
    """Esegue la modalita --preflight se richiesta, restituendo il codice di uscita."""
    if args.preflight is None:
        return None
    raw_root = args.root or args.project_root
    pf_root = Path(raw_root).resolve() if raw_root else None
    extra_kw: Dict[str, Any] = {}
    if args.preflight == "gc-drain":
        extra_kw = {
            "max_age_hours": float(getattr(args, "max_age_hours", 24.0)),
            "gc_budget_sec": float(getattr(args, "gc_budget_sec", 10.0)),
            "gc_max_items": int(getattr(args, "gc_max_items", 2048)),
        }
    rc, pf_res = importlib.import_module(_PF).run_preflight_cli(
        args.preflight,
        root=pf_root,
        check_only=bool(args.check_only),
        plans_json=args.plans_json,
        **extra_kw,
    )
    print(json.dumps(pf_res, indent=2))
    return rc


def _maybe_run_subcommands(args: Any, parser: Any) -> Optional[int]:
    for fn in (
        lambda: _maybe_run_probe_env(args),
        lambda: _maybe_run_scaffold_external(args, parser),
        lambda: _maybe_run_preflight(args),
    ):
        if (sub_rc := fn()) is not None:
            return sub_rc
    return None


def _emit_bootstrap_result(args: Any, res: Dict[str, Any]) -> int:
    if args.json or args.hook:
        print(json.dumps(res, indent=2))
    else:
        _print_bootstrap_human_report(res)
    return 0 if res["status"] == "PASS" else 1


def main(argv: Optional[List[str]] = None) -> int:
    """Punto di ingresso CLI per Bootstrap Gate Fast-Stat, --preflight, --probe-env e
    --scaffold-external.
    """
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    reconfigure_streams()
    parser = _build_bootstrap_parser()
    args = parser.parse_args(argv)
    if (sub_rc := _maybe_run_subcommands(args, parser)) is not None:
        return sub_rc
    conv_id, transcript_arg, prompt_arg = (
        _read_hook_stdin_fields(args.conversation_id, args.transcript, args.prompt)
        if args.hook
        else (args.conversation_id, args.transcript, args.prompt)
    )
    raw_ws = args.project_root or args.root
    ws_root = Path(raw_ws).resolve() if raw_ws else None
    tp_path = Path(transcript_arg).resolve() if transcript_arg else None
    hf_path = Path(args.handoff_file).resolve() if args.handoff_file else None
    bootstrap = importlib.import_module(_B).NKSessionBootstrap(
        workspace_root=ws_root,
        conversation_id=conv_id,
        transcript_path=tp_path,
        prompt=prompt_arg,
        hook_mode=bool(args.hook),
        handoff_verify=bool(args.handoff_verify),
        handoff_file=hf_path,
    )
    res = bootstrap.run_bootstrap(
        fast_stat=not args.force_full,
        prompt=prompt_arg,
        handoff_verify=bool(args.handoff_verify),
        handoff_file=hf_path,
    )
    return _emit_bootstrap_result(args, res)


__all__ = [
    "BINARY_CHUNK_SIZE",
    "FAST_CACHE_TTL_SECONDS",
    "HUB_ROOT",
    "MAX_EXACT_COUNT_BYTES",
    "NKContextSentry",
    "NKSessionBootstrap",
    "ONBOARDING_TRIGGERS",
    "PreflightHealthChecker",
    "STATE_CACHE_TTL_SECONDS",
    "SUPPORTED_MODEL_PROFILES",
    "TAIL_READ_BYTES_LIMIT",
    "TRANSCRIPT_MAX_AGE_SECONDS",
    "check_module_availability",
    "enforce_wal_hygiene",
    "format_human_readable",
    "get_canonical_repo_batch_mutex_name",
    "main",
    "probe_environment",
    "reconfigure_streams",
    "run_bootstrap",
    "safe_remove_dir",
    "safe_remove_file",
    "verify_fast_stat_invariant",
    "verify_handoff_envelope_live",
    "verify_project_isolation",
]


if __name__ == "__main__":
    sys.exit(main())
