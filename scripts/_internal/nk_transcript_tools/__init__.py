# -*- coding: utf-8 -*-
"""Pacchetto interno per gli strumenti transcript, FSM evidenze, CLI, AP/EARS e STE100 NK Hub
Generation.
"""

from __future__ import annotations

import argparse
import json
import os
import pkgutil
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

__path__ = pkgutil.extend_path(__path__, __name__)

from _internal.nk_common import HALLUCINATED_SCRIPT_DENYLIST  # noqa: F401
from _internal.nk_common.command_ledger import verify_report_payload  # noqa: F401
from _internal.nk_common.io import (
    is_reparse_entry,
    no_dup_pairs_hook,  # noqa: F401
)
from _internal.nk_common.paths import resolve_workspace_root
from _internal.nk_common.prompt_linter_core import evaluate_ap_rules
from _internal.nk_transcript_tools.evidence_fsm import (
    EXIT_CODE_RE,  # noqa: F401
    _build_evidence_summary,  # noqa: F401
    _classify_command_targets,  # noqa: F401
    _classify_mcp_targets,  # noqa: F401
    _collect_target_summary_flags,  # noqa: F401
    _eval_sovereign_tool_outcome,  # noqa: F401
    _evaluate_run_command_event,  # noqa: F401
    _evaluate_sovereign_mcp_event,  # noqa: F401
    _evaluate_tool_event,  # noqa: F401
    _extract_invoked_mcp_tool,  # noqa: F401
    _extract_mcp_receipt_json,  # noqa: F401
    _is_sovereign_mcp_event,  # noqa: F401
    _is_sovereign_receipt_valid,  # noqa: F401
    _mapping_has_unverified,  # noqa: F401
    _receipt_has_unverified,  # noqa: F401
    _record_target_outcome,  # noqa: F401
    _resolve_mcp_matched_targets,  # noqa: F401
    _resolve_run_command_flags,  # noqa: F401
    _strip_claim_code_spans,  # noqa: F401
    _unwrap_mcp_payload,  # noqa: F401
    check_evidence,
    extract_command_exit_code,  # noqa: F401
    is_read_file_output,  # noqa: F401
)
from _internal.nk_transcript_tools.locate_and_compliance import (  # noqa: F401
    DELEGATION_TOOLS,
    DIRECT_TOOLS,
    READ_FILE_TOOLS,
    WRITE_BURST_TOOLS,
    _DELEGATION_TOOLS,
    _DIRECT_TOOLS,
    _READ_FILE_TOOLS,
    _WRITE_BURST_TOOLS,
    _get_runtime_temp_markers,
    _has_missing_path_error,
    _inspect_record_blind_reads_and_bursts,
    analyze_compliance,
    locate_transcript,
    parse_transcript_events,
)
from _internal.nk_transcript_tools.oracle_and_grounding import (  # noqa: F401
    INTENT_BRIEF_ID_RE,
    _collect_grounding_valid_scripts,
    _extract_call_id,
    _hash_target_files,
    _is_explicitly_negated_script_mention,
    _pop_correlated_tool_call,
    _strip_ste100_html_comments,
    classify_transcript_record,
    clean_tool_path,
    clean_tool_str,
    extract_tool_args,
    extract_tool_name,
    handle_oracle_lock,
    handle_report_conflict,
    is_user_turn_record,
    sha256_eol_matches,
    validate_intent_brief_id,
    verify_report_grounding,
    verify_ste100_compliance,
)

_EARS_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("EVENT_DRIVEN", re.compile(r"\bQUANDO\b.+\bIL\s+SISTEMA\s+DEVE\b", re.IGNORECASE)),
    (
        "UNWANTED_BEHAVIOR",
        re.compile(r"\bSE\b.+(?:\bALLORA\s+)?\bIL\s+SISTEMA\s+DEVE\b", re.IGNORECASE),
    ),
    ("STATE_DRIVEN", re.compile(r"\bMENTRE\b.+\bIL\s+SISTEMA\s+DEVE\b", re.IGNORECASE)),
    ("OPTIONAL_FEATURE", re.compile(r"\bDOVE\b.+\bIL\s+SISTEMA\s+DEVE\b", re.IGNORECASE)),
    ("UBIQUITOUS", re.compile(r"\bIL\s+SISTEMA\s+DEVE\b", re.IGNORECASE)),
)
_REQ_LINE_RE = re.compile(r"^(?:[-*+]\s+|\d+\.\s+)?(?:\*\*)?(R\d+)\b[:\s]*(.+)$")
_DEFAULT_LOCK_TARGETS = {
    "oracle_lock_holdout.json": ("nk_tracking", "oracle_holdout"),
    "governance_lock.json": ("scripts",),
}


def lint_prompt_text(prompt_text: str, mode: str = "auto") -> Tuple[Dict[str, Any], int]:
    """Verifica gli anti-pattern canonici AP-1..AP-13 e AP-2b."""
    res = evaluate_ap_rules(prompt_text, mode=mode)
    return res, (0 if res["passed"] else 1)


def _collect_ears_candidates(text: str) -> List[Tuple[str, str]]:
    """Estrae i candidati requisito numerati o per riga dal testo Markdown."""
    raw_lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    prose_lines = [ln for ln in raw_lines if not ln.startswith("#") and not ln.startswith("```")]
    candidates = [
        (m.group(1), m.group(2).strip()) for ln in prose_lines if (m := _REQ_LINE_RE.match(ln))
    ]
    return (
        candidates
        if candidates
        else [(f"L{idx}", ln) for idx, ln in enumerate(prose_lines, start=1)]
    )


def lint_ears_requirements(text: str) -> Dict[str, Any]:
    """Valida i requisiti in sintassi EARS italiana."""
    req_candidates, violations, valid_reqs, matched_patterns = (
        _collect_ears_candidates(text),
        [],
        [],
        [],
    )
    if not req_candidates:
        violations.append(
            {
                "id": "EARS-EMPTY",
                "requirement_id": "NONE",
                "message": "Nessun requisito trovato nel testo fornito.",
            }
        )
    else:
        for req_id, req_text in req_candidates:
            matched_type = next(
                (p_name for p_name, p_regex in _EARS_PATTERNS if p_regex.search(req_text)), ""
            )
            if matched_type:
                valid_reqs.append(
                    {"requirement_id": req_id, "pattern": matched_type, "text": req_text}
                )
                matched_patterns.append(matched_type)
            else:
                violations.append(
                    {
                        "id": "EARS-01",
                        "requirement_id": req_id,
                        "message": (
                            f"Requisito {req_id} non conforme ai pattern EARS italiani "
                            f"('IL SISTEMA DEVE'): {req_text}"
                        ),
                    }
                )
    passed = not violations and len(valid_reqs) > 0
    return {
        "status": "PASS" if passed else "ADVISORY",
        "passed": passed,
        "valid": passed,
        "total_requirements": len(req_candidates),
        "ears_compliant_count": len(valid_reqs),
        "valid_count": len(valid_reqs),
        "violations_count": len(violations),
        "violations": violations,
        "advisories": violations,
        "matched_patterns": matched_patterns,
        "requirements": valid_reqs,
    }


def _try_resolve_lock_rel(
    cand: Path, lock_dir: Optional[Path], has_explicit_root: bool, require_exists: bool
) -> Optional[Path]:
    if lock_dir is None or has_explicit_root:
        return None
    lock_cand = lock_dir / cand
    if not is_reparse_entry(lock_cand) and (
        lock_cand.exists() or (not require_exists and lock_cand.parent.exists())
    ):
        return lock_cand.resolve()
    return None


def _resolve_explicit_root_rel(root_dir: Path, cand: Path) -> Path:
    target_res = (root_dir / cand).resolve()
    if is_reparse_entry(target_res):
        raise ValueError(f"Refusing symlink/reparse path: {target_res}")
    return target_res


def _resolve_cli_path(
    raw_val: str,
    root_dir: Path,
    require_exists: bool,
    has_explicit_root: bool,
    lock_dir: Optional[Path] = None,
) -> Path:
    cand = Path(os.path.expandvars(raw_val))
    if is_reparse_entry(cand):
        raise ValueError(f"Refusing symlink/reparse CLI path: {cand}")
    if cand.is_absolute():
        return cand.resolve()
    if (
        lock_res := _try_resolve_lock_rel(cand, lock_dir, has_explicit_root, require_exists)
    ) is not None:
        return lock_res
    if has_explicit_root:
        return _resolve_explicit_root_rel(root_dir, cand)
    if cand.exists() or (not require_exists and cand.parent.exists()):
        return cand.resolve()
    return (root_dir / cand).resolve()


def _extract_raw_lock_target(lock_p: Path) -> Optional[str]:
    try:
        saved = json.loads(lock_p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    raw_t = saved.get("target") if isinstance(saved, dict) else None
    return raw_t.strip() if isinstance(raw_t, str) and raw_t.strip() else None


def _read_saved_lock_target(lock_p: Path, default_root: Path) -> Optional[Path]:
    if (
        not lock_p.is_file()
        or is_reparse_entry(lock_p)
        or (raw_t := _extract_raw_lock_target(lock_p)) is None
    ):
        return None
    raw_cand = Path(os.path.expandvars(raw_t))
    eff_cand = raw_cand if raw_cand.is_absolute() else (lock_p.parent / raw_cand)
    if is_reparse_entry(eff_cand):
        return None
    cand = eff_cand.resolve()
    return (
        cand if ((cand == default_root or default_root in cand.parents) and cand.exists()) else None
    )


def _infer_default_lock_target(act: str, lock_p: Path, default_root: Path) -> Path:
    if (
        act in ("verify", "seal-local")
        and (saved_t := _read_saved_lock_target(lock_p, default_root)) is not None
    ):
        return saved_t
    if (sub_parts := _DEFAULT_LOCK_TARGETS.get(lock_p.name.lower())) is not None and (
        cand := default_root.joinpath(*sub_parts).resolve()
    ).exists():
        return cand
    return (default_root / "tests").resolve()


def _resolve_oracle_lock_args(args: argparse.Namespace) -> Tuple[str, Path, Path]:
    act, has_root = (
        (args.action if args.action in ("create", "freeze", "verify", "seal-local") else "verify"),
        bool(args.root),
    )
    default_root = (
        Path(os.path.expandvars(args.root)).resolve()
        if has_root
        else Path(resolve_workspace_root(__file__)).resolve()
    )
    def_lock = "governance_lock.json" if act == "seal-local" else "oracle_lock.json"
    lock_p = (
        _resolve_cli_path(args.lock_file, default_root, False, has_root)
        if args.lock_file
        else (default_root / "nk_tracking" / def_lock).resolve()
    )
    target_p = (
        _resolve_cli_path(args.target, default_root, True, has_root, lock_dir=lock_p.parent)
        if args.target
        else _infer_default_lock_target(act, lock_p, default_root)
    )
    return act, target_p, lock_p


def _resolve_transcript_arg_path(
    args: argparse.Namespace, brain_p: Optional[Path], *, allow_missing_with_message: bool
) -> Tuple[Optional[str], Optional[Tuple[Dict[str, Any], int]]]:
    if args.transcript or not args.conversation_id:
        return args.transcript, None
    loc_res, loc_code = locate_transcript(None, args.conversation_id, brain_p)
    if loc_code != 0 and not (allow_missing_with_message and args.message):
        return None, (loc_res, loc_code)
    return (str(loc_res.get("transcript_path", "")) if loc_code == 0 else None), None


def _run_transcript_subcommand(args: argparse.Namespace) -> Tuple[Dict[str, Any], int]:
    brain_p = Path(args.brain_dir) if args.brain_dir else None
    if args.subcommand == "locate":
        return locate_transcript(args.transcript, args.conversation_id, brain_p)
    if args.subcommand == "compliance":
        tr_path_str, err_out = _resolve_transcript_arg_path(
            args, brain_p, allow_missing_with_message=False
        )
        if err_out is not None:
            return err_out
        res = analyze_compliance(Path(tr_path_str or ""))
        return res, (0 if res.get("passed") else 1)
    tr_path_str, err_out = _resolve_transcript_arg_path(
        args, brain_p, allow_missing_with_message=True
    )
    if err_out is not None:
        return err_out
    return check_evidence(Path(tr_path_str) if tr_path_str else None, args.message)


def _read_cli_text_arg(args: argparse.Namespace) -> str:
    return (
        args.text
        if args.text
        else (Path(args.file).read_text(encoding="utf-8", errors="replace") if args.file else "")
    )


def _run_tools_subcommand(args: argparse.Namespace) -> Tuple[Dict[str, Any], int]:
    if args.subcommand == "oracle-lock":
        act, target_p, lock_p = _resolve_oracle_lock_args(args)
        return handle_oracle_lock(act, target_p, lock_p, manifest_only=bool(args.manifest_only))
    if args.subcommand == "report-conflict":
        return handle_report_conflict(
            root=Path(args.root) if args.root else None,
            test_a=args.test_a,
            test_b=args.test_b,
            reason=args.reason,
            output=Path(args.output) if args.output else None,
            lane_id=args.lane_id,
        )
    if args.subcommand == "lint-ears":
        return lint_ears_requirements(_read_cli_text_arg(args)), 0
    if args.subcommand == "verify-grounding":
        res = verify_report_grounding(
            Path(args.report or args.file or args.target or args.action),
            manifest_path=Path(args.manifest) if args.manifest else None,
            lane_id=args.lane_id,
        )
        return res, int(res.get("exit_code", 0))
    if args.subcommand == "lint-ste100":
        res = verify_ste100_compliance(_read_cli_text_arg(args), max_sentence_words=args.max_words)
        advisory = not args.strict
        return {**res, "advisory": advisory}, (0 if (advisory or res.get("passed")) else 1)
    return lint_prompt_text(_read_cli_text_arg(args), mode=args.mode)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Punto di ingresso CLI per gli strumenti transcript, STE100 e prompt linter."""
    parser = argparse.ArgumentParser(
        description="NK Hub Generation 1.0.0-Generation Transcript & Prompt Tools"
    )
    parser.add_argument(
        "subcommand",
        choices=(
            "locate",
            "compliance",
            "evidence",
            "oracle-lock",
            "lint-prompt",
            "report-conflict",
            "lint-ears",
            "verify-grounding",
            "lint-ste100",
        ),
    )
    parser.add_argument("action", nargs="?", default="")
    for opt in (
        "--transcript",
        "--conversation-id",
        "--brain-dir",
        "--lane-id",
        "--file",
        "--text",
    ):
        parser.add_argument(opt, type=str, default=None)
    for opt in (
        "--message",
        "--root",
        "--target",
        "--lock-file",
        "--test-a",
        "--test-b",
        "--reason",
        "--report",
        "--manifest",
        "--output",
    ):
        parser.add_argument(opt, type=str, default="")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--max-words", type=int, default=20)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--manifest-only", action="store_true")
    parser.add_argument(
        "--mode", type=str, choices=("auto", "task", "state-handoff"), default="auto"
    )
    args = parser.parse_args(argv)
    res, code = (
        _run_transcript_subcommand(args)
        if args.subcommand in ("locate", "compliance", "evidence")
        else _run_tools_subcommand(args)
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return code
