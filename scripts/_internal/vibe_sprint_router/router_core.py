"""Classe canonica VibeSprintRouter e wrapper pubblici di modulo."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.lane_paths import resolve_staging_dir
from _internal.vibe_sprint_router.constants_core import MODE_D_KEYWORDS, _DEFAULT_WORKSPACE_ROOT


def _lazy_mod(submod: str) -> Any:
    return importlib.import_module(f"_internal.vibe_sprint_router.{submod}")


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
        return _lazy_mod("domain_matcher").load_registry_manifest_impl(self)

    def is_passive_state_handoff(self, raw_prompt: str) -> bool:
        """Verifica se il prompt e un handoff di stato passivo o standby autenticato."""
        return _lazy_mod("stt_normalize").is_passive_state_handoff_impl(self, raw_prompt)

    def resolve_intrinsic_vibe_protocols(
        self, prompt: str, recommended_mode: str = "mode_c"
    ) -> Dict[str, Any]:
        """Rileva trigger semantici naturali e restituisce i protocolli intrinseci equivalenti (/goal, /boost, /plan)."""
        return _lazy_mod("stt_normalize").resolve_intrinsic_vibe_protocols_impl(
            self, prompt, recommended_mode=recommended_mode
        )

    def normalize_voice_stt_input(self, raw_prompt: str) -> Dict[str, Any]:
        """Normalizza prompt grezzi da dettatura vocale (STT), rimuovendo auto-correzioni e refusi tecnici."""
        return _lazy_mod("stt_normalize").normalize_voice_stt_input_impl(self, raw_prompt)

    def is_gate_exempt(self, raw_prompt: str) -> bool:
        """Verifica esenzioni deterministiche anti-loop per il Meta-Prompt Gate di Livello 0."""
        return _lazy_mod("stt_normalize").is_gate_exempt_impl(self, raw_prompt)

    def evaluate_meta_prompt_gate(self, raw_prompt: str, **kwargs: Any) -> Dict[str, Any]:
        """Valuta il Gate L0 sul prompt fornito delegando a build_meta_prompt_envelope."""
        return _lazy_mod("envelope_builder").evaluate_meta_prompt_gate_impl(
            self, raw_prompt, **kwargs
        )

    def build_meta_prompt_envelope(
        self,
        prompt: str,
        gate_enabled: bool = True,
        gate_mode: str = "CONFIRM",
        files: Optional[List[str]] = None,
        compact: bool = False,
        auto_bypass_readonly: bool = True,
        mode: Optional[str] = None,
        changed_lines: Optional[int] = None,
        conversation_id: Optional[str] = None,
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
        return _lazy_mod("domain_matcher").resolve_domain_from_manifest_impl(self, prompt)

    @staticmethod
    def _diff_changed_lines(prod_lines: List[str], staged_lines: List[str]) -> int:
        """Conta le righe realmente inserite/sostituite rispetto al file in produzione."""
        return _lazy_mod("ast_risk_and_capsule").diff_changed_lines_impl(prod_lines, staged_lines)

    def _estimate_changed_loc(
        self, files: Optional[List[str]] = None, changed_lines: Optional[int] = None
    ) -> Optional[int]:
        """Stima il delta LOC effettivo per file staged rispetto alla produzione."""
        if changed_lines is not None:
            return max(0, int(changed_lines))
        if not files:
            return 0
        return _lazy_mod("ast_risk_and_capsule").estimate_changed_loc_impl(
            self, files=files, changed_lines=changed_lines
        )

    def classify_prompt_intent(
        self,
        prompt: str,
        files: Optional[List[str]] = None,
        changed_lines: Optional[int] = None,
        mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Classifica il prompt per decidere Mode D, selezione nodi dashboard o routing Mode A/B/C."""
        return _lazy_mod("intent_classifier").classify_prompt_intent_impl(
            self, prompt, files=files, changed_lines=changed_lines, mode=mode
        )

    def validate_generated_prompt(self, file_or_text: str, mode: str = "auto") -> Dict[str, Any]:
        """Valida un prompt generato (file o testo inline) contro gli anti-pattern AP-1..AP-13."""
        return _lazy_mod("ast_risk_and_capsule").validate_generated_prompt_impl(
            self, file_or_text, mode=mode
        )

    def compute_ast_risk_score(self, source_code: str, filename: str = "") -> Dict[str, Any]:
        """Analizza il codice Python via AST e determina l'idoneita Mode C."""
        return _lazy_mod("ast_risk_and_capsule").compute_ast_risk_score_impl(
            self, source_code, filename=filename
        )

    def generate_inline_micro_spec(
        self, target_file: str, change_intent: str, risk_info: Dict[str, Any]
    ) -> str:
        """Genera una Micro-Spec inline a zero burocrazia per Mode C."""
        return _lazy_mod("ast_risk_and_capsule").generate_inline_micro_spec_impl(
            self, target_file, change_intent, risk_info
        )

    def load_prewarmed_capsule(self, compact: bool = False) -> Dict[str, Any]:
        """Carica la capsula di memoria Tier-1 pre-riscaldata."""
        return _lazy_mod("ast_risk_and_capsule").load_prewarmed_capsule_impl(
            self, compact=compact
        )

    def format_compact_env_capsule(self) -> str:
        """Restituisce il blocco <env_capsule> compatto da includere negli handoff."""
        return _lazy_mod("ast_risk_and_capsule").format_compact_env_capsule_impl(self)

    def generate_env_capsule(self) -> str:
        """Alias pubblico per formattare il blocco <env_capsule> anti-stallo."""
        return _lazy_mod("ast_risk_and_capsule").generate_env_capsule_impl(self)


def resolve_domain_from_manifest(prompt: str, workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Funzione helper di modulo per risolvere il dominio O(1) dal manifesto SSOT."""
    return VibeSprintRouter(workspace_root=workspace_root).resolve_domain_from_manifest(prompt=prompt)


def resolve_intrinsic_vibe_protocols(
    prompt: str, recommended_mode: str = "mode_c", workspace_root: Optional[Path] = None
) -> Dict[str, Any]:
    """Funzione helper di modulo per risolvere i protocolli intrinseci /goal, /boost e /plan."""
    return VibeSprintRouter(workspace_root=workspace_root).resolve_intrinsic_vibe_protocols(
        prompt=prompt, recommended_mode=recommended_mode
    )


def classify_prompt_intent(
    prompt: str, files: Optional[List[str]] = None, workspace_root: Optional[Path] = None,
    changed_lines: Optional[int] = None, mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Funzione helper di modulo per classificare l'intento del prompt (Mode D vs A/B/C)."""
    return VibeSprintRouter(workspace_root=workspace_root).classify_prompt_intent(
        prompt=prompt, files=files, changed_lines=changed_lines, mode=mode
    )


def normalize_voice_stt_input(raw_prompt: str, workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Funzione helper di modulo per normalizzare l'input vocale STT."""
    return VibeSprintRouter(workspace_root=workspace_root).normalize_voice_stt_input(raw_prompt=raw_prompt)


def is_gate_exempt(raw_prompt: str, workspace_root: Optional[Path] = None) -> bool:
    """Funzione helper di modulo per verificare le esenzioni anti-loop."""
    return VibeSprintRouter(workspace_root=workspace_root).is_gate_exempt(raw_prompt=raw_prompt)


def build_meta_prompt_envelope(
    prompt: str,
    gate_enabled: bool = True,
    gate_mode: str = "CONFIRM",
    files: Optional[List[str]] = None,
    workspace_root: Optional[Path] = None,
    compact: bool = False,
    auto_bypass_readonly: bool = True,
    mode: Optional[str] = None,
    changed_lines: Optional[int] = None,
    conversation_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Funzione helper di modulo per costruire il contratto MetaPromptGateContract."""
    return VibeSprintRouter(workspace_root=workspace_root).build_meta_prompt_envelope(
        prompt=prompt, gate_enabled=gate_enabled, gate_mode=gate_mode, files=files, compact=compact,
        auto_bypass_readonly=auto_bypass_readonly, mode=mode, changed_lines=changed_lines, conversation_id=conversation_id,
    )


def evaluate_meta_prompt_gate(
    raw_prompt: str, workspace_root: Optional[Path] = None, **kwargs: Any
) -> Dict[str, Any]:
    """Funzione helper di modulo per valutare il Gate L0 tramite build_meta_prompt_envelope."""
    return VibeSprintRouter(workspace_root=workspace_root).build_meta_prompt_envelope(
        prompt=raw_prompt, **kwargs
    )


def format_meta_prompt_markdown(
    envelope: Dict[str, Any], workspace_root: Optional[Path] = None
) -> str:
    """Funzione helper di modulo per formattare il blocco Markdown visibile di Livello 0."""
    return VibeSprintRouter(workspace_root=workspace_root).format_meta_prompt_markdown(envelope=envelope)


def validate_generated_prompt(
    file_or_text: str, workspace_root: Optional[Path] = None, mode: str = "auto"
) -> Dict[str, Any]:
    """Funzione helper di modulo per validare un prompt contro gli anti-pattern AP-1..AP-13."""
    return VibeSprintRouter(workspace_root=workspace_root).validate_generated_prompt(
        file_or_text=file_or_text, mode=mode
    )


def load_prewarmed_capsule(
    workspace_root: Optional[Path] = None, compact: bool = False
) -> Dict[str, Any]:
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

def estimate_changed_loc_impl(self, files: Optional[List[str]] = None, changed_lines: Optional[int] = None) -> int:
    return _lazy_mod("ast_risk_and_capsule").estimate_changed_loc_impl(self, files=files, changed_lines=changed_lines)

def validate_generated_prompt_impl(self, file_or_text: str, mode: str = "auto") -> Dict[str, Any]:
    return _lazy_mod("ast_risk_and_capsule").validate_generated_prompt_impl(self, file_or_text, mode=mode)

def compute_ast_risk_score_impl(self, source_code: str, filename: str = "snippet.py") -> Dict[str, Any]:
    return _lazy_mod("ast_risk_and_capsule").compute_ast_risk_score_impl(self, source_code, filename=filename)

def generate_inline_micro_spec_impl(self, target_file: str, change_intent: str, risk_info: Dict[str, Any]) -> str:
    return _lazy_mod("ast_risk_and_capsule").generate_inline_micro_spec_impl(self, target_file, change_intent, risk_info)

def load_prewarmed_capsule_impl(self, compact: bool = False) -> Dict[str, Any]:
    return _lazy_mod("ast_risk_and_capsule").load_prewarmed_capsule_impl(self, compact=compact)

def format_compact_env_capsule_impl(self) -> str:
    return _lazy_mod("ast_risk_and_capsule").format_compact_env_capsule_impl(self)

def generate_env_capsule_impl(self) -> str:
    return _lazy_mod("ast_risk_and_capsule").generate_env_capsule_impl(self)

def load_registry_manifest_impl(self) -> Dict[str, Any]:
    return _lazy_mod("domain_matcher").load_registry_manifest_impl(self)

def resolve_domain_from_manifest_impl(self, prompt: str) -> Dict[str, Any]:
    return _lazy_mod("domain_matcher").resolve_domain_from_manifest_impl(self, prompt)

def evaluate_meta_prompt_gate_impl(self, raw_prompt: str, **kwargs: Any) -> Dict[str, Any]:
    return _lazy_mod("envelope_builder").evaluate_meta_prompt_gate_impl(self, raw_prompt, **kwargs)

def build_meta_prompt_envelope_impl(
    self, prompt: str, gate_enabled: bool = True, gate_mode: str = "CONFIRM",
    files: Optional[List[str]] = None, compact: bool = False, auto_bypass_readonly: bool = True,
    mode: Optional[str] = None, changed_lines: Optional[int] = None, conversation_id: Optional[str] = None,
) -> Dict[str, Any]:
    return _lazy_mod("envelope_builder").build_meta_prompt_envelope_impl(
        self, prompt, gate_enabled=gate_enabled, gate_mode=gate_mode, files=files, compact=compact,
        auto_bypass_readonly=auto_bypass_readonly, mode=mode, changed_lines=changed_lines, conversation_id=conversation_id,
    )

def classify_prompt_intent_impl(
    self, prompt: str, files: Optional[List[str]] = None, changed_lines: Optional[int] = None, mode: Optional[str] = None,
) -> Dict[str, Any]:
    return _lazy_mod("intent_classifier").classify_prompt_intent_impl(self, prompt, files=files, changed_lines=changed_lines, mode=mode)

def is_passive_state_handoff_impl(self, raw_prompt: str) -> bool:
    return _lazy_mod("stt_normalize").is_passive_state_handoff_impl(self, raw_prompt)

def resolve_intrinsic_vibe_protocols_impl(self, prompt: str, recommended_mode: str = "mode_c") -> Dict[str, Any]:
    return _lazy_mod("stt_normalize").resolve_intrinsic_vibe_protocols_impl(self, prompt, recommended_mode=recommended_mode)

def normalize_voice_stt_input_impl(self, raw_prompt: str) -> Dict[str, Any]:
    return _lazy_mod("stt_normalize").normalize_voice_stt_input_impl(self, raw_prompt)

def is_gate_exempt_impl(self, raw_prompt: str) -> bool:
    return _lazy_mod("stt_normalize").is_gate_exempt_impl(self, raw_prompt)

def format_meta_prompt_markdown_impl(self, envelope: Dict[str, Any]) -> str:
    return _lazy_mod("stt_normalize").format_meta_prompt_markdown_impl(self, envelope)
