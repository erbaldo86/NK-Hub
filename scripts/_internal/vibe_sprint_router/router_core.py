"""Classe canonica VibeSprintRouter, wrapper pubblici, autotest e dispatcher CLI."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Tuple, Union

if TYPE_CHECKING:
    import argparse

from _internal.nk_common.paths import resolve_staging_dir
from _internal.vibe_sprint_router.constants_core import MODE_D_KEYWORDS, _DEFAULT_WORKSPACE_ROOT

_CLI_HANDLER_EXPORTS = (
    "_extract_user_text_from_record",
    "_facade_attr",
    "_read_latest_user_input_from_transcript",
    "_resolve_effective_cli_prompt",
)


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

    MODE_C_MAX_LOC: int = 150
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
    ) -> Dict[str, Any]:
        """Costruisce e valida il contratto MetaPromptGateContract di Livello 0 con IntentTrack."""
        res = _lazy_mod("envelope_builder").build_meta_prompt_envelope_impl(
            self, prompt, gate_enabled=gate_enabled, gate_mode=gate_mode, files=files, compact=compact,
            auto_bypass_readonly=auto_bypass_readonly, mode=mode, changed_lines=changed_lines, conversation_id=conversation_id,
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
) -> Dict[str, Any]:
    """Funzione helper di modulo per costruire il contratto MetaPromptGateContract."""
    return VibeSprintRouter(workspace_root=workspace_root).build_meta_prompt_envelope(
        prompt=prompt, gate_enabled=gate_enabled, gate_mode=gate_mode, files=files, compact=compact,
        auto_bypass_readonly=auto_bypass_readonly, mode=mode, changed_lines=changed_lines, conversation_id=conversation_id,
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


def diff_changed_lines_impl(prod_lines: List[str], staged_lines: List[str]) -> int:
    return _lazy_mod("ast_risk_and_capsule").diff_changed_lines_impl(prod_lines, staged_lines)

def estimate_changed_loc_impl(self: Any, files: Optional[List[str]] = None, changed_lines: Optional[int] = None) -> int:
    return _lazy_mod("ast_risk_and_capsule").estimate_changed_loc_impl(self, files=files, changed_lines=changed_lines)

def validate_generated_prompt_impl(self: Any, file_or_text: str, mode: str = "auto") -> Dict[str, Any]:
    return _lazy_mod("ast_risk_and_capsule").validate_generated_prompt_impl(self, file_or_text, mode=mode)

def compute_ast_risk_score_impl(self: Any, source_code: str, filename: str = "snippet.py") -> Dict[str, Any]:
    return _lazy_mod("ast_risk_and_capsule").compute_ast_risk_score_impl(self, source_code, filename=filename)

def generate_inline_micro_spec_impl(self: Any, target_file: str, change_intent: str, risk_info: Dict[str, Any]) -> str:
    return _lazy_mod("ast_risk_and_capsule").generate_inline_micro_spec_impl(self, target_file, change_intent, risk_info)

def load_prewarmed_capsule_impl(self: Any, compact: bool = False) -> Dict[str, Any]:
    return _lazy_mod("ast_risk_and_capsule").load_prewarmed_capsule_impl(self, compact=compact)

def format_compact_env_capsule_impl(self: Any) -> str:
    return _lazy_mod("ast_risk_and_capsule").format_compact_env_capsule_impl(self)

def generate_env_capsule_impl(self: Any) -> str:
    return _lazy_mod("ast_risk_and_capsule").generate_env_capsule_impl(self)

def load_registry_manifest_impl(self: Any) -> Dict[str, Any]:
    return _lazy_mod("stt_normalize").load_registry_manifest_impl(self)

def resolve_domain_from_manifest_impl(self: Any, prompt: str) -> Dict[str, Any]:
    return _lazy_mod("").resolve_domain_from_manifest_impl(self, prompt)

def evaluate_meta_prompt_gate_impl(self: Any, raw_prompt: str, **kwargs: Any) -> Dict[str, Any]:
    return _lazy_mod("envelope_builder").evaluate_meta_prompt_gate_impl(self, raw_prompt, **kwargs)

def build_meta_prompt_envelope_impl(
    self: Any, prompt: str, gate_enabled: bool = True, gate_mode: str = "CONFIRM",
    files: Optional[List[str]] = None, compact: bool = False, auto_bypass_readonly: bool = True,
    mode: Optional[str] = None, changed_lines: Optional[int] = None, conversation_id: Optional[str] = None,
) -> Dict[str, Any]:
    return _lazy_mod("envelope_builder").build_meta_prompt_envelope_impl(
        self, prompt, gate_enabled=gate_enabled, gate_mode=gate_mode, files=files, compact=compact,
        auto_bypass_readonly=auto_bypass_readonly, mode=mode, changed_lines=changed_lines, conversation_id=conversation_id,
    )

def classify_prompt_intent_impl(
    self: Any, prompt: str, files: Optional[List[str]] = None, changed_lines: Optional[int] = None, mode: Optional[str] = None,
) -> Dict[str, Any]:
    return _lazy_mod("intent_track_classifier").classify_prompt_intent_impl(
        self, prompt, files=files, changed_lines=changed_lines, mode=mode
    )

def is_passive_state_handoff_impl(self: Any, raw_prompt: str) -> bool:
    return _lazy_mod("stt_normalize").is_passive_state_handoff_impl(self, raw_prompt)

def resolve_intrinsic_vibe_protocols_impl(self: Any, prompt: str, recommended_mode: str = "mode_c") -> Dict[str, Any]:
    return _lazy_mod("stt_normalize").resolve_intrinsic_vibe_protocols_impl(self, prompt, recommended_mode=recommended_mode)

def normalize_voice_stt_input_impl(self: Any, raw_prompt: str) -> Dict[str, Any]:
    return _lazy_mod("stt_normalize").normalize_voice_stt_input_impl(self, raw_prompt)

def is_gate_exempt_impl(self: Any, raw_prompt: str) -> bool:
    return _lazy_mod("stt_normalize").is_gate_exempt_impl(self, raw_prompt)

def format_meta_prompt_markdown_impl(self: Any, envelope: Dict[str, Any]) -> str:
    return _lazy_mod("stt_normalize").format_meta_prompt_markdown_impl(self, envelope)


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

    cid = _resolve_cid(getattr(args, "conversation_id", None))
    if cid:
        return cid
    norm_ws = os.path.realpath(str(_DEFAULT_WORKSPACE_ROOT)).lower().encode("utf-8")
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
    if not isinstance(existing, dict) or existing.get("fsm_state") != "AWAIT_CONFIRM":
        return False
    return verify_l0_gate_hmac(existing, conv_id=conv_id, repo_root=ws_root)


def _write_l0_gate_record(effective_prompt: str, envelope: Dict[str, Any], args: Any) -> None:
    from _internal.nk_common.io import atomic_write_json
    from _internal.nk_common.paths import get_hooks_temp_dir_common
    from _internal.nk_common.transcript_guards import normalize_prompt_for_hash

    conv_id = _resolve_l0_conv_id(args)
    hooks_dir = get_hooks_temp_dir_common(create=True)
    gate_file = hooks_dir / f"l0_gate_{conv_id}.json"
    ws_root = getattr(args, "workspace_root", None) or getattr(args, "repo_root", None) or _DEFAULT_WORKSPACE_ROOT
    if _should_skip_bypass_overwrite(gate_file, envelope, conv_id=conv_id, ws_root=ws_root):
        return
    turn_sha = hashlib.sha256(normalize_prompt_for_hash(effective_prompt).encode("utf-8")).hexdigest()
    payload = {
        "turn_prompt_sha256": turn_sha, "brief_id": str(envelope.get("brief_id") or ""),
        "fsm_state": str(envelope.get("fsm_state") or ""), "bypassed": bool(envelope.get("bypassed", False)),
        "classified_track": str(envelope.get("classified_track") or ""),
        "rsi_profile": str(envelope.get("rsi_profile") or ""), "lane_id": getattr(args, "lane_id", None), "ts": time.time(),
    }
    atomic_write_json(gate_file, sign_l0_gate_payload(payload, repo_root=ws_root, conv_id=conv_id))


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


def _dispatch_l0_gate_cli(router: Any, args: Any, effective_prompt: str) -> int:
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
                info["reason"] = f"Escalated from Mode C to Mode B due to changed_lines={args.changed_lines} > 150"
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


def dispatch_router_cli(args: argparse.Namespace) -> int:
    """Esegue il comando CLI parsato da vibe_sprint_router.main."""
    from _internal.vibe_sprint_router.ast_risk_and_capsule import _facade_attr, _resolve_effective_cli_prompt

    if args.test:
        return _facade_attr("run_test", run_test)()
    router = _build_router_for_cli(args, _facade_attr)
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
