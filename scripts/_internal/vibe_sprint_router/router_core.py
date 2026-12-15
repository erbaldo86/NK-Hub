"""Classe canonica VibeSprintRouter, wrapper pubblici, autotest e dispatcher CLI."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, Union

if TYPE_CHECKING:
    import argparse

from _internal.nk_common.paths import resolve_staging_dir
from _internal.vibe_sprint_router.constants_core import MODE_D_KEYWORDS, _DEFAULT_WORKSPACE_ROOT

_CLI_HANDLER_EXPORTS = ("_extract_user_text_from_record", "_facade_attr", "_read_latest_user_input_from_transcript", "_resolve_effective_cli_prompt")


def _lazy_mod(submod: str) -> Any:
    return importlib.import_module("_internal.vibe_sprint_router" if not submod else f"_internal.vibe_sprint_router.{submod}")


def __getattr__(name: str) -> Any:
    if name in _CLI_HANDLER_EXPORTS:
        return getattr(_lazy_mod("ast_risk_and_capsule"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _facade_workspace_root() -> Path:
    for mod_name in ("vibe_sprint_router", "scripts.vibe_sprint_router"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, "_DEFAULT_WORKSPACE_ROOT"):
            val = getattr(mod, "_DEFAULT_WORKSPACE_ROOT")
            if isinstance(val, Path):
                return val
    return _DEFAULT_WORKSPACE_ROOT


def _resolve_fallback_track(res: Dict[str, Any], prompt: str) -> str:
    itc = _lazy_mod("intent_track_classifier")
    if res.get("recommended_mode") == "mode_d" and res.get("bypassed"):
        return "CONTROL"
    return itc.classify_intent_track(prompt)


def _attach_intent_track_metadata(res: Dict[str, Any], prompt: str) -> Dict[str, Any]:
    if not res.get("classified_track"):
        res["classified_track"] = _resolve_fallback_track(res, prompt)
    track = res["classified_track"]
    if not res.get("intent_track"):
        res["intent_track"] = track
    if not res.get("rsi_profile"):
        res["rsi_profile"] = _lazy_mod("intent_track_classifier").resolve_intent_track_profile(track)
    return res


class VibeSprintRouter:
    """Valuta il rischio strutturale AST e seleziona la modalita operativa (Mode A, B, C o D)."""

    MODE_C_MAX_LOC: int = 250
    MODE_C_MAX_PROMPT_CHARS: int = 400
    DISCOVERY_KEYWORDS: Tuple[str, ...] = MODE_D_KEYWORDS

    def __init__(self, workspace_root: Optional[Path] = None, lane_id: Optional[str] = None) -> None:
        self.workspace_root = _facade_workspace_root() if workspace_root is None else Path(workspace_root).resolve()
        self.staging_dir, self.lane_id = resolve_staging_dir(self.workspace_root, lane_id=lane_id)

    def _load_registry_manifest(self) -> Dict[str, Any]:
        """Carica nk_registry_manifest.json da staging o root con cache statica O(1)."""
        return _lazy_mod("stt_normalize").load_registry_manifest_impl(self)

    def is_passive_state_handoff(self, raw_prompt: str) -> bool:
        """Verifica se il prompt e un handoff di stato passivo o standby autenticato."""
        return _lazy_mod("stt_normalize").is_passive_state_handoff_impl(self, raw_prompt)

    def resolve_intrinsic_vibe_protocols(self, prompt: str, recommended_mode: str = "mode_c") -> Dict[str, Any]:
        """Rileva trigger semantici naturali e restituisce i protocolli intrinseci equivalenti (/goal, /boost, /plan)."""
        return _lazy_mod("stt_normalize").resolve_intrinsic_vibe_protocols_impl(self, prompt, recommended_mode=recommended_mode)

    def normalize_voice_stt_input(self, raw_prompt: str) -> Dict[str, Any]:
        """Normalizza prompt grezzi da dettatura vocale (STT), rimuovendo auto-correzioni e refusi tecnici."""
        return _lazy_mod("stt_normalize").normalize_voice_stt_input_impl(self, raw_prompt)

    def is_gate_exempt(self, raw_prompt: str) -> bool:
        """Verifica esenzioni deterministiche anti-loop per il Meta-Prompt Gate di Livello 0."""
        return _lazy_mod("stt_normalize").is_gate_exempt_impl(self, raw_prompt)

    def evaluate_meta_prompt_gate(self, raw_prompt: str, **kwargs: Any) -> Dict[str, Any]:
        """Valuta il Gate L0 sul prompt fornito delegando a build_meta_prompt_envelope."""
        return _lazy_mod("envelope_builder").evaluate_meta_prompt_gate_impl(self, raw_prompt, **kwargs)

    def build_meta_prompt_envelope(
        self, prompt: str, gate_enabled: bool = True, gate_mode: str = "CONFIRM",
        files: Optional[List[str]] = None, compact: bool = False, auto_bypass_readonly: bool = True,
        mode: Optional[str] = None, changed_lines: Optional[int] = None, conversation_id: Optional[str] = None,
        ux_mode: Optional[str] = None, intake_answers: Optional[Dict[str, Any]] = None, refine_round: int = 0,
    ) -> Dict[str, Any]:
        """Costruisce e valida il contratto MetaPromptGateContract di Livello 0 con IntentTrack."""
        res = _lazy_mod("envelope_builder").build_meta_prompt_envelope_impl(
            self, prompt, gate_enabled=gate_enabled, gate_mode=gate_mode, files=files, compact=compact,
            auto_bypass_readonly=auto_bypass_readonly, mode=mode, changed_lines=changed_lines,
            conversation_id=conversation_id, ux_mode=ux_mode, intake_answers=intake_answers, refine_round=refine_round,
        )
        return _attach_intent_track_metadata(res, prompt)

    def format_meta_prompt_markdown(self, envelope: Dict[str, Any]) -> str:
        """Formatta il blocco Markdown visibile di Livello 0 per il campo content prima di ask_question."""
        return _lazy_mod("stt_normalize").format_meta_prompt_markdown_impl(self, envelope)

    def resolve_domain_from_manifest(self, prompt: str) -> Dict[str, Any]:
        """Risolve il dominio, l'agente e il sub-agente dal manifesto in O(1) con regole granulari."""
        return _lazy_mod("").resolve_domain_from_manifest_impl(self, prompt)

    @staticmethod
    def _diff_changed_lines(prod_lines: List[str], staged_lines: List[str]) -> int:
        """Conta le righe realmente inserite/sostituite rispetto al file in produzione."""
        return _lazy_mod("ast_risk_and_capsule").diff_changed_lines_impl(prod_lines, staged_lines)

    def _estimate_changed_loc(self, files: Optional[List[str]] = None, changed_lines: Optional[int] = None) -> Optional[int]:
        """Stima il delta LOC effettivo per file staged rispetto alla produzione."""
        if changed_lines is not None:
            return max(0, int(changed_lines))
        if not files:
            return 0
        return _lazy_mod("ast_risk_and_capsule").estimate_changed_loc_impl(self, files=files, changed_lines=changed_lines)

    def classify_prompt_intent(
        self, prompt: str, files: Optional[List[str]] = None, changed_lines: Optional[int] = None, mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Classifica il prompt per decidere Mode D, selezione nodi dashboard o routing Mode A/B/C."""
        return _lazy_mod("intent_track_classifier").classify_prompt_intent_impl(self, prompt, files=files, changed_lines=changed_lines, mode=mode)

    def validate_generated_prompt(self, file_or_text: str, mode: str = "auto") -> Dict[str, Any]:
        """Valida un prompt generato (file o testo inline) contro gli anti-pattern AP-1..AP-13."""
        return _lazy_mod("ast_risk_and_capsule").validate_generated_prompt_impl(self, file_or_text, mode=mode)

    def compute_ast_risk_score(self, source_code: str, filename: str = "") -> Dict[str, Any]:
        """Analizza il codice Python via AST e determina l'idoneita Mode C."""
        return _lazy_mod("ast_risk_and_capsule").compute_ast_risk_score_impl(self, source_code, filename=filename)

    def generate_inline_micro_spec(self, target_file: str, change_intent: str, risk_info: Dict[str, Any]) -> str:
        """Genera una Micro-Spec inline a zero burocrazia per Mode C."""
        return _lazy_mod("ast_risk_and_capsule").generate_inline_micro_spec_impl(self, target_file, change_intent, risk_info)

    def load_prewarmed_capsule(self, compact: bool = False) -> Dict[str, Any]:
        """Carica la capsula di memoria Tier-1 pre-riscaldata."""
        return _lazy_mod("ast_risk_and_capsule").load_prewarmed_capsule_impl(self, compact=compact)

    def format_compact_env_capsule(self) -> str:
        """Restituisce il blocco <env_capsule> compatto da includere negli handoff."""
        return _lazy_mod("ast_risk_and_capsule").format_compact_env_capsule_impl(self)

    def generate_env_capsule(self) -> str:
        """Alias pubblico per formattare il blocco <env_capsule> anti-stallo."""
        return _lazy_mod("ast_risk_and_capsule").generate_env_capsule_impl(self)


def resolve_domain_from_manifest(prompt: str, workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Funzione helper di modulo per risolvere il dominio O(1) dal manifesto SSOT."""
    return VibeSprintRouter(workspace_root=workspace_root).resolve_domain_from_manifest(prompt=prompt)


def resolve_intrinsic_vibe_protocols(prompt: str, recommended_mode: str = "mode_c", workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Funzione helper di modulo per risolvere i protocolli intrinseci /goal, /boost e /plan."""
    return VibeSprintRouter(workspace_root=workspace_root).resolve_intrinsic_vibe_protocols(prompt=prompt, recommended_mode=recommended_mode)


def classify_prompt_intent(
    prompt: str, files: Optional[List[str]] = None, workspace_root: Optional[Path] = None,
    changed_lines: Optional[int] = None, mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Funzione helper di modulo per classificare l'intento del prompt (Mode D vs A/B/C)."""
    return VibeSprintRouter(workspace_root=workspace_root).classify_prompt_intent(prompt=prompt, files=files, changed_lines=changed_lines, mode=mode)


def normalize_voice_stt_input(raw_prompt: str, workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Funzione helper di modulo per normalizzare l'input vocale STT."""
    return VibeSprintRouter(workspace_root=workspace_root).normalize_voice_stt_input(raw_prompt=raw_prompt)


def is_gate_exempt(raw_prompt: str, workspace_root: Optional[Path] = None) -> bool:
    """Funzione helper di modulo per verificare le esenzioni anti-loop."""
    return VibeSprintRouter(workspace_root=workspace_root).is_gate_exempt(raw_prompt=raw_prompt)


def build_meta_prompt_envelope(
    prompt: str, gate_enabled: bool = True, gate_mode: str = "CONFIRM", files: Optional[List[str]] = None,
    workspace_root: Optional[Path] = None, compact: bool = False, auto_bypass_readonly: bool = True,
    mode: Optional[str] = None, changed_lines: Optional[int] = None, conversation_id: Optional[str] = None,
    ux_mode: Optional[str] = None, intake_answers: Optional[Dict[str, Any]] = None, refine_round: int = 0,
) -> Dict[str, Any]:
    """Funzione helper di modulo per costruire il contratto MetaPromptGateContract."""
    return VibeSprintRouter(workspace_root=workspace_root).build_meta_prompt_envelope(
        prompt=prompt, gate_enabled=gate_enabled, gate_mode=gate_mode, files=files, compact=compact,
        auto_bypass_readonly=auto_bypass_readonly, mode=mode, changed_lines=changed_lines,
        conversation_id=conversation_id, ux_mode=ux_mode, intake_answers=intake_answers, refine_round=refine_round,
    )


def evaluate_meta_prompt_gate(raw_prompt: str, workspace_root: Optional[Path] = None, **kwargs: Any) -> Dict[str, Any]:
    """Funzione helper di modulo per valutare il Gate L0 tramite build_meta_prompt_envelope."""
    return VibeSprintRouter(workspace_root=workspace_root).build_meta_prompt_envelope(prompt=raw_prompt, **kwargs)


def format_meta_prompt_markdown(envelope: Dict[str, Any], workspace_root: Optional[Path] = None) -> str:
    """Funzione helper di modulo per formattare il blocco Markdown visibile di Livello 0."""
    return VibeSprintRouter(workspace_root=workspace_root).format_meta_prompt_markdown(envelope=envelope)


def validate_generated_prompt(file_or_text: str, workspace_root: Optional[Path] = None, mode: str = "auto") -> Dict[str, Any]:
    """Funzione helper di modulo per validare un prompt contro gli anti-pattern AP-1..AP-13."""
    return VibeSprintRouter(workspace_root=workspace_root).validate_generated_prompt(file_or_text=file_or_text, mode=mode)


def load_prewarmed_capsule(workspace_root: Optional[Path] = None, compact: bool = False) -> Dict[str, Any]:
    """Funzione helper di modulo per caricare la capsula Tier-1 pre-riscaldata."""
    return VibeSprintRouter(workspace_root=workspace_root).load_prewarmed_capsule(compact=compact)


def format_compact_env_capsule(workspace_root: Optional[Path] = None) -> str:
    """Funzione helper di modulo per formattare <env_capsule> deduplicato."""
    return VibeSprintRouter(workspace_root=workspace_root).format_compact_env_capsule()


def generate_env_capsule(workspace_root: Optional[Path] = None) -> str:
    """Alias di modulo per generare il blocco <env_capsule> anti-stallo."""
    return format_compact_env_capsule(workspace_root=workspace_root)


def sign_l0_gate_payload(
    record: Mapping[str, Any], *, repo_root: Optional[Union[str, Path]] = None,
    conv_id: Optional[str] = None, key_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Delega pigramente a nk_common.session_grant_store.sign_l0_gate_payload."""
    from _internal.nk_common.session_grant_store import sign_l0_gate_payload as _impl

    return _impl(record, repo_root=repo_root, conv_id=conv_id, key_path=key_path)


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
    if res["mode_eligible"] is not True or res["max_depth"] < 2:
        raise AssertionError(f"Unexpected AST risk result: {res!r}")
    spec = router.generate_inline_micro_spec("src_app/utils/tax.py", "Add VAT calculation", res)
    if "NK-VIBE-SPRINT-SPEC" not in spec:
        raise AssertionError("Missing NK-VIBE-SPRINT-SPEC in micro_spec")
    disc = router.classify_prompt_intent("Esegui audit e benchmark copertura bandi")
    if disc["recommended_mode"] != "mode_d" or "domain_id" not in disc:
        raise AssertionError(f"Unexpected Mode D classification: {disc!r}")
    audit_tas = router.classify_prompt_intent("Analizza refactoring recente, individua incongruenze ed esegui controllo TAS")
    if audit_tas["domain_id"] != "DOM-04" or audit_tas["primary_agent"] != "NK-Security-Auditor":
        raise AssertionError(f"Unexpected TAS audit classification: {audit_tas!r}")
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
    from _internal.vibe_sprint_router.envelope_builder import _resolve_cid

    if cid := _resolve_cid(getattr(args, "conversation_id", None)):
        return cid
    eff_ws = getattr(args, "workspace_root", None) or getattr(args, "repo_root", None) or _DEFAULT_WORKSPACE_ROOT
    norm_ws = os.path.realpath(str(eff_ws)).lower().encode("utf-8")
    return f"default_{hashlib.sha256(norm_ws).hexdigest()[:10]}"


def _should_skip_bypass_overwrite(
    gate_file: Path, envelope: Dict[str, Any], *, conv_id: str = "", ws_root: Optional[Union[str, Path]] = None,
) -> bool:
    """Preserva AWAIT_CONFIRM esistente verificato HMAC quando arriva un READONLY_MODE_D_BYPASS."""
    from _internal.nk_common.io import is_reparse_entry
    from _internal.nk_common.session_grant_store import verify_l0_gate_hmac

    if envelope.get("fsm_state") != "BYPASSED" or envelope.get("bypass_reason") != "READONLY_MODE_D_BYPASS":
        return False
    if is_reparse_entry(gate_file) or not gate_file.is_file():
        return False
    try:
        existing = json.loads(gate_file.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(existing, dict) or existing.get("fsm_state") not in {"AWAIT_CONFIRM", "REFINE"}:
        return False
    return verify_l0_gate_hmac(existing, conv_id=conv_id, repo_root=ws_root)


def _set_nonempty_str(payload: Dict[str, Any], key: str, raw_v: Any) -> None:
    if s_val := str(raw_v or "").strip():
        payload[key] = s_val


def _attach_intake_l0_fields(
    payload: Dict[str, Any], envelope: Dict[str, Any], origin_sha: Optional[str], refine_round: Optional[int],
    *, intake_sealed: bool = False,
) -> None:
    _set_nonempty_str(payload, "origin_prompt_sha256", origin_sha)
    _set_nonempty_str(payload, "mission_kind", envelope.get("mission_kind"))
    _set_nonempty_str(payload, "ux_mode", envelope.get("ux_mode"))
    if intake_sealed:
        payload["intake_sealed"] = True
    eff_round = refine_round if refine_round is not None else (1 if envelope.get("fsm_state") == "REFINE" else None)
    if eff_round is not None:
        payload["refine_round"] = int(eff_round)


def _maybe_seal_compiled_intake(envelope: Dict[str, Any], hooks_dir: Path, ws_root: Any, conv_id: str, prompt_text: str = "") -> bool:
    intake_obj = envelope.get("intake")
    if not isinstance(intake_obj, dict) or intake_obj.get("status") != "READY":
        return False
    from _internal.vibe_sprint_router.intake_compiler import compile_and_seal_intake_for_l0

    res = compile_and_seal_intake_for_l0(
        Path(ws_root), conv_id, str(envelope.get("brief_id") or "IB-DEFAULT"), intake_obj,
        hooks_dir=hooks_dir, adr_mode=str(envelope.get("adr_mode") or "ADR_NONE"), prompt_text=prompt_text,
    )
    if isinstance(res, dict) and res.get("status") == "ADR_AMENDMENT_REQUIRED":
        raise ValueError("adr_amendment_required_refine_a")
    return isinstance(res, dict) and bool(res.get("seal_path"))


def _build_l0_gate_payload(turn_sha: str, envelope: Dict[str, Any], args: Any) -> Dict[str, Any]:
    return {
        "turn_prompt_sha256": turn_sha, "brief_id": str(envelope.get("brief_id") or ""), "fsm_state": str(envelope.get("fsm_state") or ""),
        "bypassed": bool(envelope.get("bypassed", False)), "gate_mode": str(envelope.get("gate_mode") or ""), "ttl_seconds": int(envelope.get("ttl_seconds") or 1800),
        "classified_track": str(envelope.get("classified_track") or ""), "rsi_profile": str(envelope.get("rsi_profile") or ""), "lane_id": getattr(args, "lane_id", None),
        "execution_lane": str(envelope.get("execution_lane") or ""), "adr_mode": str(envelope.get("adr_mode") or ""), "effective_tier": str(envelope.get("effective_tier") or ""), "ts": time.time(),
    }


def _write_l0_gate_record(
    effective_prompt: str, envelope: Dict[str, Any], args: Any,
    *, origin_prompt_sha256: Optional[str] = None, refine_round: Optional[int] = None,
) -> None:
    from _internal.nk_common.io import atomic_write_json
    from _internal.nk_common.paths import get_hooks_temp_dir_common
    from _internal.nk_common.transcript_guards import normalize_prompt_for_hash

    conv_id = _resolve_l0_conv_id(args)
    hooks_dir = get_hooks_temp_dir_common(create=True)
    gate_file = hooks_dir / f"l0_gate_{conv_id}.json"
    ws_root = getattr(args, "workspace_root", None) or getattr(args, "repo_root", None) or _DEFAULT_WORKSPACE_ROOT
    if _should_skip_bypass_overwrite(gate_file, envelope, conv_id=conv_id, ws_root=ws_root):
        return
    sealed = _maybe_seal_compiled_intake(envelope, hooks_dir, ws_root, conv_id, prompt_text=effective_prompt)
    turn_sha = hashlib.sha256(normalize_prompt_for_hash(effective_prompt).encode("utf-8")).hexdigest()
    payload = _build_l0_gate_payload(turn_sha, envelope, args)
    _attach_intake_l0_fields(payload, envelope, origin_prompt_sha256, refine_round, intake_sealed=sealed)
    atomic_write_json(gate_file, sign_l0_gate_payload(payload, repo_root=ws_root, conv_id=conv_id))


def _re_raise_if_amendment_or_warn(exc: ValueError) -> bool:
    if "adr_amendment_required" in str(exc).lower():
        raise exc
    sys.stderr.write(f"[L0-PERSIST-WARN] {exc}\n")
    return False


def _persist_l0_gate_state(
    effective_prompt: str, envelope: Dict[str, Any], args: Any,
    *, origin_prompt_sha256: Optional[str] = None, refine_round: Optional[int] = None,
) -> bool:
    """Salva atomicamente lo stato L0 gate firmato HMAC in l0_gate_<cid>.json."""
    try:
        _write_l0_gate_record(effective_prompt, envelope, args, origin_prompt_sha256=origin_prompt_sha256, refine_round=refine_round)
        return True
    except ValueError as exc:
        return _re_raise_if_amendment_or_warn(exc)
    except (OSError, RuntimeError, TypeError) as exc:
        sys.stderr.write(f"[L0-PERSIST-WARN] {exc}\n")
        return False


def _cli_router_kwargs(args: Any) -> Dict[str, Any]:
    ws_arg = getattr(args, "workspace_root", None) or getattr(args, "repo_root", None)
    return {k: v for k, v in (("workspace_root", Path(ws_arg).resolve() if ws_arg else None), ("lane_id", getattr(args, "lane_id", None))) if v is not None}


def _build_router_for_cli(args: Any, facade_attr_fn: Any) -> Any:
    return facade_attr_fn("VibeSprintRouter", VibeSprintRouter)(**_cli_router_kwargs(args))


def _dispatch_lint_cli(router: Any, args: Any, effective_prompt: str) -> int:
    target_lint_input = effective_prompt if args.validate_generated_prompt == "__USE_PROMPT__" else args.validate_generated_prompt
    lint_res = router.validate_generated_prompt(target_lint_input, mode=args.mode or "auto")
    if args.json:
        print(json.dumps(lint_res, indent=2, ensure_ascii=False))
    else:
        print(f"[NK-PROMPT-LINTER] Status: {'PASS' if lint_res['valid'] else 'FAIL'} | Violations: {lint_res['violation_count']}")
        for v in lint_res["violations"]:
            print(f"  - [{v['id']}] ({v['severity']}): {v['msg']}")
    return 0 if lint_res["valid"] else 1


def _resolve_dual_hash_turn2(
    router: Any, args: Any, effective_prompt: str,
) -> Tuple[str, Optional[str], Optional[Dict[str, Any]], Optional[int]]:
    raw_b64 = getattr(args, "intake_answers_b64", None)
    if not raw_b64:
        return effective_prompt, None, None, None
    from _internal.nk_common.paths import get_hooks_temp_dir_common
    from _internal.nk_common.transcript_guards import normalize_prompt_for_hash
    from _internal.vibe_sprint_router.mission_intake import decode_intake_answers_b64, verify_prev_refine_l0_gate

    origin_prompt = str(getattr(args, "origin_prompt", None) or "").strip()
    if not origin_prompt:
        raise ValueError("origin_prompt_required_for_intake_answers")
    answers = decode_intake_answers_b64(str(raw_b64))
    conv_id = _resolve_l0_conv_id(args)
    ws_r = getattr(args, "workspace_root", None) or getattr(args, "repo_root", None) or getattr(router, "workspace_root", None) or _DEFAULT_WORKSPACE_ROOT
    gate_file = get_hooks_temp_dir_common(create=False) / f"l0_gate_{conv_id}.json"
    prev_l0 = verify_prev_refine_l0_gate(gate_file, origin_prompt, conv_id=conv_id, ws_root=ws_r)
    origin_sha = hashlib.sha256(normalize_prompt_for_hash(origin_prompt).encode("utf-8")).hexdigest()
    return origin_prompt, origin_sha, answers, int(prev_l0.get("refine_round") or 1) + 1


def _resolve_dual_hash_turn2_or_err(
    router: Any, args: Any, effective_prompt: str,
) -> Optional[Tuple[str, Optional[str], Optional[Dict[str, Any]], Optional[int]]]:
    try:
        return _resolve_dual_hash_turn2(router, args, effective_prompt)
    except (OSError, ValueError, TypeError) as exc:
        use_json = getattr(args, "json", False)
        print(json.dumps({"passed": False, "error": str(exc)}, ensure_ascii=False) if use_json else f"[L0-INTAKE-ERROR] {exc}", file=sys.stdout if use_json else sys.stderr)
        return None


def _persist_l0_for_cli_or_err(effective_prompt: str, envelope: Dict[str, Any], args: Any, origin_sha: Optional[str], ref_round: Optional[int]) -> bool:
    if not args.meta_prompt_gate:
        return True
    try:
        _persist_l0_gate_state(effective_prompt, envelope, args, origin_prompt_sha256=origin_sha, refine_round=ref_round)
        return True
    except ValueError as exc:
        use_json, err_msg = getattr(args, "json", False), str(exc)
        fail_obj = {"passed": False, "status": "ADR_AMENDMENT_REQUIRED", "refine_action": "REFINE-A", "error": err_msg}
        print(json.dumps(fail_obj, ensure_ascii=False) if use_json else f"[L0-ADR-AMENDMENT-REQUIRED] {err_msg}", file=sys.stdout if use_json else sys.stderr)
        return False


def _dispatch_l0_gate_cli(router: Any, args: Any, effective_prompt: str) -> int:
    resolved = _resolve_dual_hash_turn2_or_err(router, args, effective_prompt)
    if resolved is None:
        return 1
    env_prompt, origin_sha, intake_ans, ref_round = resolved
    envelope = router.build_meta_prompt_envelope(
        env_prompt, gate_enabled=not args.no_gate, gate_mode="OFF" if args.no_gate else "CONFIRM",
        files=args.files, compact=bool(args.compact), auto_bypass_readonly=not bool(args.force_gate),
        mode=args.mode, changed_lines=args.changed_lines, conversation_id=getattr(args, "conversation_id", None),
        ux_mode=getattr(args, "ux_mode", None), intake_answers=intake_ans, refine_round=(ref_round or 0),
    )
    if not _persist_l0_for_cli_or_err(effective_prompt, envelope, args, origin_sha, ref_round):
        return 1
    if args.json:
        print(json.dumps(envelope, indent=2 if not args.compact else None, ensure_ascii=False))
    elif args.compact:
        print(f"[L0-COMPACT] {envelope['brief_id']} | {envelope['fsm_state']} | {envelope['recommended_mode']} | {envelope['primary_agent']}")
    else:
        protos = ",".join(envelope.get("intrinsic_protocols", []))
        print(f"[META-PROMPT-GATE] Brief: {envelope['brief_id']} | State: {envelope['fsm_state']} | Mode: {envelope['recommended_mode']} | Protocols: {protos} | Scope: {envelope.get('bypass_scope', 'NONE')} | Agent: {envelope['primary_agent']} | SHA256: {envelope['intent_hash_sha256'][:12]}\n\n{envelope['rendered_markdown']}")
    return 0


def _dispatch_files_cli(router: Any, args: Any, effective_prompt: str) -> int:
    from _internal.vibe_sprint_router.constants_core import _normalize_explicit_mode

    explicit_cli_mode = _normalize_explicit_mode(args.mode)
    results: List[Dict[str, Any]] = []
    for file_arg in args.files:
        p = Path(file_arg) if Path(file_arg).is_absolute() else (router.workspace_root / file_arg).resolve()
        info = router.compute_ast_risk_score(p.read_text(encoding="utf-8", errors="replace") if (p.exists() and p.is_file()) else "", p.name)
        if args.changed_lines is not None:
            info["changed_lines"] = max(0, int(args.changed_lines))
            if args.changed_lines > router.MODE_C_MAX_LOC and info["recommended_mode"] == "mode_c":
                info["recommended_mode"], info["mode_eligible"], info["fast_bypass_eligible"] = "mode_b", False, False
                info["reason"] = f"Escalated from Mode C to Mode B due to changed_lines={args.changed_lines} > {router.MODE_C_MAX_LOC}"
        if explicit_cli_mode is not None:
            info["recommended_mode"], info["mode_eligible"] = explicit_cli_mode, explicit_cli_mode == "mode_c"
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


def _dispatch_default_intent_cli(router: Any, args: Any, effective_prompt: str) -> int:
    intent = router.classify_prompt_intent(effective_prompt, files=args.files, changed_lines=args.changed_lines, mode=args.mode)
    prompt_explicit = any((args.classify_prompt is not None, args.discovery_check, args.changed_lines is not None, args.mode is not None, args.prompt_file is not None, args.stdin, effective_prompt != "Vibe Sprint Change"))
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


def dispatch_router_cli(args: argparse.Namespace) -> int:
    """Esegue il comando CLI parsato da vibe_sprint_router.main."""
    from _internal.vibe_sprint_router.ast_risk_and_capsule import _facade_attr, _resolve_effective_cli_prompt

    if args.test:
        return _facade_attr("run_test", run_test)()
    router = _build_router_for_cli(args, _facade_attr)
    if getattr(args, "human_status", False):
        from _internal.vibe_sprint_router.mission_intake import dispatch_human_status_cli

        return dispatch_human_status_cli(router, args)
    try:
        effective_prompt = _facade_attr("_resolve_effective_cli_prompt", _resolve_effective_cli_prompt)(args, workspace_root=router.workspace_root)
    except FileNotFoundError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    if args.validate_generated_prompt is not None:
        return _dispatch_lint_cli(router, args, effective_prompt)
    if args.meta_prompt_gate or args.no_gate:
        return _dispatch_l0_gate_cli(router, args, effective_prompt)
    if args.files:
        return _dispatch_files_cli(router, args, effective_prompt)
    return _dispatch_default_intent_cli(router, args, effective_prompt)
