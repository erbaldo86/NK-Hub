#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Win32 Two-Phase Commit transactional staging promotion and Commit Train CLI facade.
"""
Motore transazionale Win32 Two-Phase Commit per NK Hub Generation 1.0.0-Generation.
Garantisce mutua esclusione rientrante, integrita SHA-256, rollback pre-immagine e Commit Train.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _add_cli_governance_args(parser: Any) -> None:
    parser.add_argument(
        "--allow-governance-override",
        action="store_true",
        help="Consente la promozione esplicita di file protetti previa motivazione audit",
    )
    parser.add_argument(
        "--override-reason",
        type=str,
        default=None,
        help="Motivazione obbligatoria (>= 8 caratteri) per --allow-governance-override",
    )
    parser.add_argument(
        "--governance-token",
        type=str,
        default=None,
        help="Token HMAC governance per --allow-governance-override",
    )
    parser.add_argument(
        "--sandbox-report",
        type=str,
        default=None,
        help="Percorso al report DAST/Sandbox da validare prima del commit",
    )
    parser.add_argument(
        "--rollback-snapshot",
        type=str,
        default=None,
        help="Ripristina uno snapshot NVMe durevole per batch_id",
    )
    parser.add_argument(
        "--healing-snapshot",
        action="store_true",
        help="Gestisce snapshot binari di staging e rollback fast-healing",
    )
    parser.add_argument(
        "--create",
        nargs="+",
        default=None,
        help="Crea lo snapshot dei file specificati (--healing-snapshot)",
    )
    parser.add_argument(
        "--rollback",
        type=str,
        default=None,
        help="Ripristina lo snapshot con l'ID specificato (--healing-snapshot)",
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Rimuove gli snapshot della lane o snapshot_id (--healing-snapshot)",
    )
    parser.add_argument(
        "--snapshot-id",
        type=str,
        default=None,
        help="Singolo snapshot ID da rimuovere con --cleanup",
    )


def _build_cli_parser() -> Any:
    """Costruisce il parser CLI senza caricare i sottomoduli 2PC su --help."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Win32 Two-Phase Commit (2PC) & Staging Promotion Engine 1.0.0-Generation"
    )
    parser.add_argument(
        "--promote-staging",
        action="store_true",
        help="Promuove i file modificati da .staging alla produzione",
    )
    parser.add_argument(
        "--broker-promote-stdin",
        action="store_true",
        help="Promozione Tier B attestata leggendo token effimero v2-bound: da stdin",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Esegue tutte le validazioni pre-swap senza scrivere in produzione",
    )
    parser.add_argument(
        "--commit-train",
        action="store_true",
        help="Promuove una lane tramite Commit Train OCC, Re-Gate e CAS",
    )
    parser.add_argument(
        "--consolidate-sublanes",
        action="store_true",
        help="Fonde e promuove le sub-lane di parent-lane tramite 2PC",
    )
    parser.add_argument(
        "--merge-only",
        action="store_true",
        help="Fonde le sub-lane in parent-lane staging senza promuovere in produzione",
    )
    parser.add_argument(
        "--parent-lane", type=str, default=None, help="Nome lane padre per consolidamento sub-lanes"
    )
    parser.add_argument(
        "--quarantine-staging",
        action="store_true",
        help="Sposta il contenuto corrente di .staging in quarantena isolata",
    )
    parser.add_argument("--milestone", type=str, default=None, help="Milestone Anchor ID")
    parser.add_argument(
        "--repo-root", type=str, default=None, help="Percorso alla radice del repository"
    )
    parser.add_argument(
        "--staging-dir", type=str, default=".staging", help="Nome della cartella di staging"
    )
    parser.add_argument(
        "--lane-id", type=str, default=None, help="ID lane isolata in .staging/lanes/<id>/"
    )
    parser.add_argument(
        "--base-seq", type=int, default=None, help="Sequenza T0 del Commit Train per controllo OCC"
    )
    parser.add_argument(
        "--expected-head-seq",
        type=int,
        default=None,
        help="Sequenza Commit Train attesa per controllo CAS",
    )
    parser.add_argument(
        "--base-sigs", type=str, default=None, help="JSON firme T0 per Commit Train"
    )
    parser.add_argument("--git-sync", action="store_true", help="Esegue git add sui file promossi")
    parser.add_argument(
        "--verify-baseline",
        action="store_true",
        help="Verifica l'assenza di regressioni sul baseline prima del commit",
    )
    parser.add_argument(
        "--keep-staging", action="store_true", help="Mantiene i file in .staging dopo la promozione"
    )
    _add_cli_governance_args(parser)
    return parser


if __name__ == "__main__" and (
    len(sys.argv) <= 1 or any(arg in ("-h", "--help") for arg in sys.argv[1:])
):
    _cli_parser = _build_cli_parser()
    if len(sys.argv) <= 1:
        _cli_parser.print_help()
        raise SystemExit(0)
    _cli_parser.parse_args()
    raise SystemExit(0)

_SCRIPT_DIR = Path(__file__).resolve().parent
_PROD_SCRIPTS = (
    _SCRIPT_DIR.parents[3] / "scripts"
    if len(_SCRIPT_DIR.parents) >= 4
    and _SCRIPT_DIR.parents[1].name == "lanes"
    and _SCRIPT_DIR.parents[2].name == ".staging"
    else (
        _SCRIPT_DIR.parent.parent / "scripts"
        if _SCRIPT_DIR.parent.name == ".staging"
        else _SCRIPT_DIR
    )
)
if str(_PROD_SCRIPTS) not in sys.path and _PROD_SCRIPTS.is_dir():
    sys.path.insert(0, str(_PROD_SCRIPTS))

from _boot import boot_facade  # noqa: E402

boot_facade(__file__, pkg="win32_2pc_engine")
from _internal.nk_common.commit_train_store import has_commit_train_store  # noqa: E402
from _internal.nk_common.io import no_dup_pairs_hook  # noqa: E402
from _internal.nk_common.tas_ssot_io import reconfigure_stdio_utf8  # noqa: E402

from _internal.win32_2pc_engine import (  # noqa: E402, F401
    TwoPhaseCommitEngine,
    WriteAheadLogManager,
    win32_atomic_replace,
)
from _internal.win32_2pc_engine.canary_preswap import (  # noqa: E402, F401
    _cleanup_promoted_staging,
    _purge_production_bytecode,
    validate_staging_json_files,
)
from _internal.win32_2pc_engine.constants import (  # noqa: E402, F401
    ERROR_ACCESS_DENIED,
    ERROR_LOCK_VIOLATION,
    ERROR_SHARING_VIOLATION,
    FILE_ATTRIBUTE_REPARSE_POINT,
    IGNORED_STAGING_SUFFIXES,
    INFINITE,
    INVALID_FILE_ATTRIBUTES,
    INVALID_HANDLE_VALUE,
    MOVEFILE_COPY_ALLOWED,
    MOVEFILE_REPLACE_EXISTING,
    MOVEFILE_WRITE_THROUGH,
    PROTECTED_GOVERNANCE_DENYLIST,
    PROTECTED_GOVERNANCE_PREFIXES,
    RETRY_ATTEMPTS_IO,
    RETRY_DELAY_SEC_IO,
    WAIT_ABANDONED_0,
    WAIT_OBJECT_0,
    WAIT_TIMEOUT,
    _IPC_LOAD_LOCK,
    _PATCH_NOTES_HEADER_RE,
    _POSIX_HELD_LOCKS,
    _UNSET,
    IPCPointerReturn,
    TwoPhaseCommitError,
    TwoPhaseCommitPrepare,
    TwoPhaseCommitVerdict,
    Win32LockError,
    Win32LockTimeoutError,
    _assert_no_external_reparse,
    _atomic_write_bytes,
    _ensure_ipc_contracts_loaded,
    _extract_patch_notes_headers,
    _fcntl,
    _get_repo_hash16,
    _get_win32_last_error,
    _is_reparse_point,
    _kernel32,
    _register_facade_module,
    _replace_with_retry,
    _resolve_repo_root,
    _unlink_with_retry,
    _validate_win32_canonical_rel_path,
    _win_long_path,
    compute_crc32,
    compute_sha256,
    get_mutex_name_for_path,
    get_repo_batch_mutex_name,
    is_protected_governance_path,
)
from _internal.win32_2pc_engine.governance_auth import (  # noqa: E402, F401
    authorize_governance_override,
    ensure_governance_hmac_key,
    mint_governance_token,
    record_governance_override_audit,
    record_session_anchor_commit,
    resolve_governance_hmac_key_path,
    verify_governance_token,
)
from _internal.win32_2pc_engine.guards_ratchet import (  # noqa: E402, F401
    _extract_dual_schema_baseline,
    _scan_staging_canonical,
    _verify_quality_baseline_ratchet,
    validate_sandbox_report_not_dry_run,
)
from _internal.win32_2pc_engine.journal import BatchJournalV2  # noqa: E402, F401
from _internal.win32_2pc_engine.mutex import Win32NamedMutex  # noqa: E402, F401
from _internal.win32_2pc_engine.promoter import promote_staging_to_production, quarantine_staging  # noqa: E402, F401

_register_facade_module(sys.modules.get(__name__))


def _load_base_signatures_file(raw_path: Optional[str]) -> Optional[Dict[str, Any]]:
    if not raw_path or not str(raw_path).strip():
        return None
    sigs_p = Path(str(raw_path).strip()).expanduser()
    if _is_reparse_point(sigs_p) or not sigs_p.is_file():
        raise ValueError(f"File --base-sigs non valido o assente: {sigs_p}")
    data = json.loads(sigs_p.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("--base-sigs deve contenere un oggetto JSON dict.")
    return data


def _has_valid_broker_sandbox_report(sandbox_rep: Any) -> bool:
    if sandbox_rep is None:
        return False
    if isinstance(sandbox_rep, str):
        return bool(sandbox_rep.strip())
    if isinstance(sandbox_rep, dict):
        return bool(sandbox_rep)
    return isinstance(sandbox_rep, Path)


def _validate_broker_stdin_fields(
    tok: str, conv_id: Optional[str], sandbox_rep: Any, *, require_sandbox_report: bool = True
) -> Tuple[str, str]:
    if not tok.lower().startswith("v2-bound:"):
        raise TwoPhaseCommitError("Token letto da stdin deve iniziare con 'v2-bound:'.")
    if not conv_id:
        raise TwoPhaseCommitError("conv_id obbligatorio per --broker-promote-stdin.")
    if require_sandbox_report and not _has_valid_broker_sandbox_report(sandbox_rep):
        raise TwoPhaseCommitError("sandbox_report firmato obbligatorio per --broker-promote-stdin.")
    return tok, conv_id


def _validate_broker_expected_head_seq(raw_val: Any) -> Optional[int]:
    """Valida expected_head_seq opzionale dal payload stdin (intero non bool >= 0)."""
    if raw_val is None:
        return None
    if isinstance(raw_val, bool) or not isinstance(raw_val, int) or raw_val < 0:
        raise TwoPhaseCommitError(f"expected_head_seq non valido in payload stdin: {raw_val!r}")
    return int(raw_val)


def _resolve_broker_tier(parsed: Dict[str, Any]) -> str:
    broker_tier = str(parsed.get("tier") or "TIER_B").strip().upper()
    if broker_tier not in ("TIER_A", "TIER_B", "TIER_C"):
        raise TwoPhaseCommitError(f"tier broker non valido in payload stdin: {broker_tier!r}")
    return broker_tier


def _extract_broker_json_fields(
    raw_stdin: str, default_reason: str, default_sb_rep: Any
) -> Tuple[str, Optional[str], str, Any, bool, Optional[int], str]:
    parsed = json.loads(
        raw_stdin, object_pairs_hook=lambda p: no_dup_pairs_hook(p, exc_cls=TwoPhaseCommitError)
    )
    if not isinstance(parsed, dict):
        raise TwoPhaseCommitError(
            "Payload stdin --broker-promote-stdin deve essere JSON object o token."
        )
    tok = str(parsed.get("token") or parsed.get("governance_token") or "").strip()
    conv_id = str(parsed.get("conv_id") or "").strip() or None
    reason = str(parsed.get("reason") or default_reason).strip()
    sandbox_rep = (
        parsed["sandbox_report"] if parsed.get("sandbox_report") is not None else default_sb_rep
    )
    broker_tier = _resolve_broker_tier(parsed)
    return (
        tok,
        conv_id,
        reason,
        sandbox_rep,
        (broker_tier != "TIER_A"),
        _validate_broker_expected_head_seq(parsed.get("expected_head_seq")),
        broker_tier,
    )


def _parse_broker_stdin_payload(args: Any) -> Tuple[str, str, str, Any, Optional[int], str]:
    if getattr(args, "governance_token", None) is not None:
        raise TwoPhaseCommitError("--broker-promote-stdin vieta --governance-token su argv.")
    raw_stdin = sys.stdin.read().strip() if sys.stdin is not None else ""
    if not raw_stdin:
        raise TwoPhaseCommitError(
            "Token effimero v2-bound: mancante su stdin per --broker-promote-stdin."
        )
    reason = str(
        getattr(args, "override_reason", None) or "Sovereign Broker Tier B attested promotion"
    ).strip()
    sandbox_rep: Any = getattr(args, "sandbox_report", None)
    if raw_stdin.startswith("{"):
        tok, conv_id, reason, sandbox_rep, require_sb, exp_head_seq, broker_tier = (
            _extract_broker_json_fields(raw_stdin, reason, sandbox_rep)
        )
    else:
        tok, conv_id, require_sb, exp_head_seq, broker_tier = raw_stdin, None, True, None, "TIER_B"
    clean_tok, clean_cid = _validate_broker_stdin_fields(
        tok, conv_id, sandbox_rep, require_sandbox_report=require_sb
    )
    return clean_tok, clean_cid, reason, sandbox_rep, exp_head_seq, broker_tier


def _run_commit_train_cli(args: Any) -> int:
    try:
        from _internal.win32_2pc_engine.commit_train_orchestrator import run_commit_train_promote

        ct_res = run_commit_train_promote(
            repo_root=args.repo_root,
            lane_id=args.lane_id or "",
            base_seq=(-1 if args.base_seq is None else int(args.base_seq)),
            milestone=args.milestone,
            base_signatures=_load_base_signatures_file(getattr(args, "base_sigs", None)),
            git_sync=args.git_sync,
            verify_baseline=args.verify_baseline,
            cleanup_staging=not bool(args.keep_staging),
            allow_governance_override=bool(args.allow_governance_override),
            governance_override_reason=args.override_reason,
            sandbox_report=args.sandbox_report,
            governance_token=args.governance_token,
            barrier_wait_sec=30.0,
        )
        print(ct_res.model_dump_json(indent=2))
        return 0 if ct_res.passed else 1
    except Exception as exc:
        print(f"[!] Error during Commit Train promotion: {exc}", file=sys.stderr)
        return 1


def _run_consolidate_sublanes_cli(args: Any) -> int:
    try:
        from _internal.win32_2pc_engine.sublane_consolidator import consolidate_sublanes_and_promote

        res = consolidate_sublanes_and_promote(
            repo_root=args.repo_root,
            parent_lane=args.parent_lane or args.lane_id or "",
            base_seq=(-1 if args.base_seq is None else int(args.base_seq)),
            milestone=args.milestone,
            use_commit_train=True,
            allow_governance_override=bool(args.allow_governance_override),
            governance_override_reason=args.override_reason,
            governance_token=args.governance_token,
            sandbox_report=args.sandbox_report,
            git_sync=bool(args.git_sync),
            verify_baseline=bool(args.verify_baseline),
            merge_only=bool(getattr(args, "merge_only", False)),
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("passed") else 1
    except Exception as exc:
        print(f"[!] Error during sublane consolidation: {exc}", file=sys.stderr)
        return 1


def _resolve_promote_cli_auth_opts(
    args: Any,
) -> Tuple[bool, Optional[str], Optional[str], Any, bool, Optional[str], Optional[int], str]:
    if not getattr(args, "broker_promote_stdin", False):
        return (
            bool(args.allow_governance_override),
            args.override_reason,
            args.governance_token,
            args.sandbox_report,
            False,
            None,
            None,
            "TIER_B",
        )
    gov_tok, broker_cid, ovr_reason, sb_rep, exp_head_seq, broker_tier = (
        _parse_broker_stdin_payload(args)
    )
    return False, ovr_reason, gov_tok, sb_rep, True, broker_cid, exp_head_seq, broker_tier


def _run_rollback_snapshot_cli(args: Any) -> int:
    try:
        from _internal.win32_2pc_engine.lock_refreeze import restore_durable_rollback_snapshot

        eff_root = _resolve_repo_root(args.repo_root)
        with Win32NamedMutex(get_repo_batch_mutex_name(eff_root), timeout_ms=15000, is_path=False):
            res = restore_durable_rollback_snapshot(eff_root, args.rollback_snapshot)
        print(json.dumps(res, indent=2))
        return 0 if res.get("passed") is not False else 1
    except Exception as exc:
        print(f"[!] Error during rollback snapshot restore: {exc}", file=sys.stderr)
        return 1


def _run_promote_cli(args: Any) -> int:
    if args.commit_train:
        return _run_commit_train_cli(args)
    try:
        eff_root = _resolve_repo_root(args.repo_root)
        auto_consolidate = (
            bool(args.lane_id)
            or (eff_root / "nk_tracking" / "oracle_lock.json").is_file()
            or (eff_root / "nk_tracking" / "governance_lock.json").is_file()
            or has_commit_train_store(eff_root)
        )
        (
            allow_ovr,
            ovr_reason,
            gov_tok,
            sb_rep,
            attested_tb,
            broker_cid,
            broker_exp_seq,
            broker_tier,
        ) = _resolve_promote_cli_auth_opts(args)
        cli_exp_seq = getattr(args, "expected_head_seq", None)
        res = promote_staging_to_production(
            repo_root=args.repo_root,
            milestone=args.milestone,
            staging_dirname=args.staging_dir,
            git_sync=args.git_sync,
            verify_baseline=args.verify_baseline,
            cleanup_staging=not bool(args.keep_staging),
            allow_governance_override=allow_ovr,
            governance_override_reason=ovr_reason,
            sandbox_report=sb_rep,
            governance_token=gov_tok,
            enforce_nonce_replay=True,
            lane_id=args.lane_id,
            expected_head_seq=(cli_exp_seq if cli_exp_seq is not None else broker_exp_seq),
            use_multi_journal=True,
            post_commit_consolidate=auto_consolidate,
            dry_run=bool(getattr(args, "dry_run", False)),
            attested_tier_b=attested_tb,
            attested_tier_c=(broker_tier == "TIER_C"),
            broker_conv_id=broker_cid,
        )
        print(json.dumps(res, indent=2))
        return 0
    except Exception as exc:
        print(f"[!] Error during 2PC staging promotion: {exc}", file=sys.stderr)
        return 1


def _run_healing_snapshot_cli(args: Any, parser: Any) -> int:
    if not (args.create or args.rollback or args.cleanup):
        parser.print_help()
        return 0
    import importlib

    return int(importlib.import_module("_internal.healing_snapshot_rollback")._run_cli_args(args))


def main(argv: Optional[List[str]] = None) -> int:
    """Punto di ingresso CLI per il motore Win32 Two-Phase Commit 1.0.0-Generation."""
    reconfigure_stdio_utf8()
    parser = _build_cli_parser()
    args = parser.parse_args(argv)
    if getattr(args, "healing_snapshot", False):
        return _run_healing_snapshot_cli(args, parser)
    if args.quarantine_staging:
        try:
            print(
                json.dumps(
                    quarantine_staging(
                        repo_root=args.repo_root,
                        staging_dirname=args.staging_dir,
                        lane_id=args.lane_id,
                    ),
                    indent=2,
                )
            )
            return 0
        except Exception as exc:
            print(f"[!] Error during staging quarantine: {exc}", file=sys.stderr)
            return 1
    if getattr(args, "rollback_snapshot", None):
        return _run_rollback_snapshot_cli(args)
    if args.consolidate_sublanes:
        return _run_consolidate_sublanes_cli(args)
    if args.promote_staging or args.commit_train or getattr(args, "broker_promote_stdin", False):
        return _run_promote_cli(args)
    parser.print_help()
    return 0


__all__ = [
    "BatchJournalV2",
    "ERROR_ACCESS_DENIED",
    "ERROR_LOCK_VIOLATION",
    "ERROR_SHARING_VIOLATION",
    "FILE_ATTRIBUTE_REPARSE_POINT",
    "IGNORED_STAGING_SUFFIXES",
    "INFINITE",
    "INVALID_FILE_ATTRIBUTES",
    "INVALID_HANDLE_VALUE",
    "IPCPointerReturn",
    "MOVEFILE_COPY_ALLOWED",
    "MOVEFILE_REPLACE_EXISTING",
    "MOVEFILE_WRITE_THROUGH",
    "PROTECTED_GOVERNANCE_DENYLIST",
    "PROTECTED_GOVERNANCE_PREFIXES",
    "RETRY_ATTEMPTS_IO",
    "RETRY_DELAY_SEC_IO",
    "TwoPhaseCommitEngine",
    "TwoPhaseCommitError",
    "TwoPhaseCommitPrepare",
    "TwoPhaseCommitVerdict",
    "WAIT_ABANDONED_0",
    "WAIT_OBJECT_0",
    "WAIT_TIMEOUT",
    "Win32LockError",
    "Win32LockTimeoutError",
    "Win32NamedMutex",
    "WriteAheadLogManager",
    "authorize_governance_override",
    "compute_crc32",
    "compute_sha256",
    "ensure_governance_hmac_key",
    "get_mutex_name_for_path",
    "get_repo_batch_mutex_name",
    "is_protected_governance_path",
    "main",
    "mint_governance_token",
    "promote_staging_to_production",
    "quarantine_staging",
    "record_governance_override_audit",
    "record_session_anchor_commit",
    "resolve_governance_hmac_key_path",
    "validate_sandbox_report_not_dry_run",
    "validate_staging_json_files",
    "verify_governance_token",
    "win32_atomic_replace",
]


if __name__ == "__main__":
    sys.exit(main())
