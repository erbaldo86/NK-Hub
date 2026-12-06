"""Parsing transcript, autotest e dispatcher CLI di vibe_sprint_router."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Union

if TYPE_CHECKING:
    import argparse

from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.paths import get_hooks_temp_dir_common
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.transcript_io import normalize_prompt_for_hash
from _internal.vibe_sprint_router.constants_core import _DEFAULT_WORKSPACE_ROOT, _normalize_explicit_mode
from _internal.vibe_sprint_router.envelope_renderers import _resolve_cid
from _internal.vibe_sprint_router.router_core import VibeSprintRouter


def sign_l0_gate_payload(
    record: Mapping[str, Any],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    conv_id: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Delega pigramente a nk_common.autonomous_queue.sign_l0_gate_payload."""
    from _internal.nk_common.autonomous_queue import sign_l0_gate_payload as _impl

    return _impl(record, repo_root=repo_root, conv_id=conv_id, key_path=key_path)

_CLI_HANDLER_EXPORTS = (
    "_extract_user_text_from_record",
    "_facade_attr",
    "_read_latest_user_input_from_transcript",
    "_resolve_effective_cli_prompt",
)


def __getattr__(name: str) -> Any:
    if name in _CLI_HANDLER_EXPORTS:
        from _internal.vibe_sprint_router import cli_handlers

        return getattr(cli_handlers, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def run_test() -> int:
    """Esegue l'autotest rapido del router Mode C, Mode D e Meta-Prompt Gate."""
    router = VibeSprintRouter()
    code_sample = '''
def calculate_vat(amount: float, rate: float = 0.22) -> float:
    """Calcola l'IVA per una transazione."""
    if amount < 0:
        raise ValueError("Amount cannot be negative")
    return round(amount * rate, 2)
'''
    res = router.compute_ast_risk_score(code_sample, "tax_calculator.py")
    if res["mode_eligible"] is not True:
        raise AssertionError(f"Expected mode_eligible is True, got {res['mode_eligible']!r}")
    if res["max_depth"] < 2:
        raise AssertionError(f"Expected max_depth >= 2, got {res['max_depth']!r}")
    spec = router.generate_inline_micro_spec("src_app/utils/tax.py", "Add VAT calculation", res)
    if "NK-VIBE-SPRINT-SPEC" not in spec:
        raise AssertionError("Missing NK-VIBE-SPRINT-SPEC in micro_spec")
    disc = router.classify_prompt_intent("Esegui audit e benchmark copertura bandi")
    if disc["recommended_mode"] != "mode_d":
        raise AssertionError(f"Expected mode_d, got {disc['recommended_mode']!r}")
    if "domain_id" not in disc:
        raise AssertionError("Missing domain_id in classification result")
    audit_tas = router.classify_prompt_intent("Analizza refactoring recente, individua incongruenze ed esegui controllo TAS")
    if audit_tas["domain_id"] != "DOM-04":
        raise AssertionError(f"Expected DOM-04, got {audit_tas['domain_id']!r}")
    if audit_tas["primary_agent"] != "NK-Security-Auditor":
        raise AssertionError(f"Expected NK-Security-Auditor, got {audit_tas['primary_agent']!r}")
    env = router.build_meta_prompt_envelope("Analizza primaLa struttura e l'implementazione attuale")
    if env["fsm_state"] != "BYPASSED" or env["gate_mode"] != "SINGLE_GATE_MODE_D" or env["bypass_reason"] != "READONLY_MODE_D_BYPASS":
        raise AssertionError(f"Unexpected BYPASSED envelope: {env!r}")
    env_forced = router.build_meta_prompt_envelope("Analizza primaLa struttura e l'implementazione attuale", auto_bypass_readonly=False)
    if env_forced["fsm_state"] != "AWAIT_CONFIRM":
        raise AssertionError(f"Expected AWAIT_CONFIRM, got {env_forced['fsm_state']!r}")
    if len(env["intent_hash_sha256"]) != 64 or "INTRINSIC_BOOST" not in env["intrinsic_protocols"]:
        raise AssertionError("Missing intent_hash_sha256 or INTRINSIC_BOOST")
    print(f"VibeSprintRouter test PASS: Risk {res['risk_score']} | Depth {res['max_depth']}")
    return 0


def _resolve_l0_conv_id(args: Any) -> str:
    """Risolve e sanifica il CID L0 gate tramite _resolve_cid con fallback deterministico workspace (mai ppid)."""
    cid = _resolve_cid(getattr(args, "conversation_id", None))
    if cid:
        return cid
    norm_ws = os.path.realpath(str(_DEFAULT_WORKSPACE_ROOT)).lower().encode("utf-8")
    return f"default_{hashlib.sha256(norm_ws).hexdigest()[:10]}"


def _should_skip_bypass_overwrite(
    gate_file: Path,
    envelope: Dict[str, Any],
    *,
    conv_id: str = "",
    ws_root: Optional[Union[str, Path]] = None,
) -> bool:
    """Preserva AWAIT_CONFIRM esistente verificato HMAC quando arriva un READONLY_MODE_D_BYPASS."""
    if envelope.get("fsm_state") != "BYPASSED" or envelope.get("bypass_reason") != "READONLY_MODE_D_BYPASS":
        return False
    if is_reparse_entry(gate_file) or not gate_file.is_file():
        return False
    try:
        existing = json.loads(gate_file.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(existing, dict) or existing.get("fsm_state") != "AWAIT_CONFIRM":
        return False
    from _internal.nk_common.autonomous_queue import verify_l0_gate_hmac

    return verify_l0_gate_hmac(existing, conv_id=conv_id, repo_root=ws_root)


def _write_l0_gate_record(effective_prompt: str, envelope: Dict[str, Any], args: Any) -> None:
    from _internal.nk_common.autonomous_queue import sign_l0_gate_payload

    conv_id = _resolve_l0_conv_id(args)
    hooks_dir = get_hooks_temp_dir_common(create=True)
    gate_file = hooks_dir / f"l0_gate_{conv_id}.json"
    ws_root = getattr(args, "workspace_root", None) or getattr(args, "repo_root", None) or _DEFAULT_WORKSPACE_ROOT
    if _should_skip_bypass_overwrite(gate_file, envelope, conv_id=conv_id, ws_root=ws_root):
        return
    norm_p = normalize_prompt_for_hash(effective_prompt)
    turn_sha = hashlib.sha256(norm_p.encode("utf-8")).hexdigest()
    payload = {
        "turn_prompt_sha256": turn_sha, "brief_id": str(envelope.get("brief_id") or ""),
        "fsm_state": str(envelope.get("fsm_state") or ""), "bypassed": bool(envelope.get("bypassed", False)),
        "classified_track": str(envelope.get("classified_track") or ""),
        "rsi_profile": str(envelope.get("rsi_profile") or ""), "lane_id": getattr(args, "lane_id", None),
        "ts": time.time(),
    }
    signed = sign_l0_gate_payload(payload, repo_root=ws_root, conv_id=conv_id)
    atomic_write_json(gate_file, signed)


def _persist_l0_gate_state(effective_prompt: str, envelope: Dict[str, Any], args: Any) -> None:
    """Salva atomicamente lo stato L0 gate firmato HMAC in l0_gate_<cid>.json."""
    try:
        _write_l0_gate_record(effective_prompt, envelope, args)
    except (OSError, ValueError, RuntimeError, TypeError) as exc:
        sys.stderr.write(f"[L0-PERSIST-WARN] {exc}\n")


def _build_router_for_cli(args: Any, facade_attr_fn: Any) -> Any:
    router_cls = facade_attr_fn("VibeSprintRouter", VibeSprintRouter)
    lane_id = getattr(args, "lane_id", None)
    return router_cls(lane_id=lane_id) if lane_id else router_cls()


def dispatch_router_cli(args: argparse.Namespace) -> int:
    """Esegue il comando CLI parsato da vibe_sprint_router.main."""
    from _internal.vibe_sprint_router.cli_handlers import _facade_attr, _resolve_effective_cli_prompt

    if args.test:
        return _facade_attr("run_test", run_test)()

    router = _build_router_for_cli(args, _facade_attr)
    try:
        effective_prompt = _facade_attr("_resolve_effective_cli_prompt", _resolve_effective_cli_prompt)(args, workspace_root=router.workspace_root)
    except FileNotFoundError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if args.validate_generated_prompt is not None:
        target_lint_input = effective_prompt if args.validate_generated_prompt == "__USE_PROMPT__" else args.validate_generated_prompt
        lint_res = router.validate_generated_prompt(target_lint_input, mode=args.mode or "auto")
        if args.json:
            print(json.dumps(lint_res, indent=2, ensure_ascii=False))
        else:
            status_str = "PASS" if lint_res["valid"] else "FAIL"
            print(f"[NK-PROMPT-LINTER] Status: {status_str} | Violations: {lint_res['violation_count']}")
            for v in lint_res["violations"]:
                print(f"  - [{v['id']}] ({v['severity']}): {v['msg']}")
        return 0 if lint_res["valid"] else 1

    if args.meta_prompt_gate or args.no_gate:
        envelope = router.build_meta_prompt_envelope(
            effective_prompt, gate_enabled=not args.no_gate, gate_mode="OFF" if args.no_gate else "CONFIRM",
            files=args.files, compact=bool(args.compact), auto_bypass_readonly=not bool(args.force_gate),
            mode=args.mode, changed_lines=args.changed_lines, conversation_id=getattr(args, "conversation_id", None),
        )
        if args.meta_prompt_gate:
            _persist_l0_gate_state(effective_prompt, envelope, args)
        if args.json:
            print(json.dumps(envelope, indent=2 if not args.compact else None, ensure_ascii=False))
        elif args.compact:
            print(f"[L0-COMPACT] {envelope['brief_id']} | {envelope['fsm_state']} | {envelope['recommended_mode']} | {envelope['primary_agent']}")
        else:
            protos = ",".join(envelope.get("intrinsic_protocols", []))
            print(f"[META-PROMPT-GATE] Brief: {envelope['brief_id']} | State: {envelope['fsm_state']} | Mode: {envelope['recommended_mode']} | Protocols: {protos} | Scope: {envelope.get('bypass_scope', 'NONE')} | Agent: {envelope['primary_agent']} | SHA256: {envelope['intent_hash_sha256'][:12]}\n\n{envelope['rendered_markdown']}")
        return 0

    if args.files:
        explicit_cli_mode = _normalize_explicit_mode(args.mode)
        results: List[Dict[str, Any]] = []
        for file_arg in args.files:
            p = Path(file_arg) if Path(file_arg).is_absolute() else (router.workspace_root / file_arg).resolve()
            info = router.compute_ast_risk_score(p.read_text(encoding="utf-8", errors="replace") if (p.exists() and p.is_file()) else "", p.name)
            if args.changed_lines is not None:
                info["changed_lines"] = max(0, int(args.changed_lines))
                if args.changed_lines > router.MODE_C_MAX_LOC and info["recommended_mode"] == "mode_c":
                    info["recommended_mode"], info["mode_eligible"], info["fast_bypass_eligible"] = "mode_b", False, False
                    info["reason"] = f"Escalated from Mode C to Mode B due to changed_lines={args.changed_lines} > 150"
            if explicit_cli_mode is not None:
                info["recommended_mode"] = explicit_cli_mode
                info["mode_eligible"] = explicit_cli_mode == "mode_c"
                info["fast_bypass_eligible"] = bool(info["fast_bypass_eligible"] and explicit_cli_mode == "mode_c")
            info["file"], info["micro_spec"] = str(file_arg), router.generate_inline_micro_spec(str(file_arg), effective_prompt, info)
            results.append(info)
        payload: Dict[str, Any] = {"files": results}
        if args.capsule:
            payload["tier1_capsule"] = router.load_prewarmed_capsule(compact=bool(args.compact))
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            for item in results:
                print(item["micro_spec"])
        return 0

    intent = router.classify_prompt_intent(effective_prompt, files=args.files, changed_lines=args.changed_lines, mode=args.mode)
    prompt_explicit = args.classify_prompt is not None or args.discovery_check or args.changed_lines is not None or args.mode is not None or args.prompt_file is not None or args.stdin or effective_prompt != "Vibe Sprint Change"
    if prompt_explicit or intent["is_discovery"]:
        if args.capsule:
            intent["tier1_capsule"] = router.load_prewarmed_capsule(compact=bool(args.compact))
        print(json.dumps(intent, indent=2, ensure_ascii=False) if args.json else f"[{intent['mode_label']}] | Mode: {intent['recommended_mode']} | Agent: {intent['primary_agent']} | Subagent: {intent['native_subagent']} | Domain: {intent['domain_id']}")
        return 0

    if args.capsule:
        print(json.dumps(router.load_prewarmed_capsule(compact=bool(args.compact)), indent=2, ensure_ascii=False))
        return 0

    print("VibeSprintRouter CLI ready. Use --test to validate.")
    return 0
