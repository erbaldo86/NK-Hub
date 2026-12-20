"""Guardia cleanroom RO per NK-Verify / TAS v7 (pure stdlib -I -S, zero import interni)."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, FrozenSet, Optional, Sequence, Tuple, Union

_MAX_PROMPT_LEN = 2000
_ZERO_WIDTH_RE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_TRIGGER_RE = re.compile(
    r"(?:(?:^|\s)/(?:validate|audit|verify)(?=$|[\s.,!?:])"
    r"|(?<![a-z0-9_-])(?:"
    r"avvia\s+audit|avvia\s+validazione|valida\s+codice|controllo\s+finale|"
    r"audit\s+post-scrittura|verifica\s+codice|nk-verify|tas\s+v7"
    r")(?![a-z0-9_-]))",
    re.IGNORECASE,
)
_SHELL_META_TOKENS: Tuple[str, ...] = (";", "&&", "||", "|", "`", "$(", ">", "<", "&", "\n", "\r")
_DESTRUCTIVE_RE = re.compile(
    r"(?:[/\\]{2}[?.][/\\]|[/\\]\?\?[/\\]|[/\\](?:global\?\?|globalroot|device|dosdevices)[/\\]"
    r"|(?<![a-z0-9_.\-/\\])(?:rmdir|rd|erase|unlink|rm)(?:\.exe)?(?:\s+|/[a-z?]|[\"'\\])"
    r"|\bremove-item\b"
    r"|(?<![a-z0-9_.\-/\\])del(?:\.exe(?:\s+|/[a-z?]|[\"'\\])|/[a-z?]|[\"'\\])"
    r"|(?<![a-z0-9_.\-/\\])del\s+(?:[\"'][^\"'\r\n]+|--?[a-z]|[/\\][^\s\"']+|[a-z]:[/\\]|[^\s\"']*[*?][^\s\"']*|\.\.?(?:[/\\]|\s|$)|\.(?=[a-z0-9_-])[a-z0-9_.-]+|[a-z0-9_.-]+[/\\][^\s\"']+|[a-z0-9_.-]+\.[a-z0-9_]{1,10}\b)"
    r"|\b(?:chmod|truncate|icacls|takeown|curl|wget|iwr|irm|iex|invoke-expression|pwsh|powershell|bash|sh|cmd|python(?:\d?(?:\.\d+)?)?|node|perl|ruby|php)(?:\.exe)?\b"
    r"|\bdrop\s+(?:table|database)\b|\bdelete\s+from\b"
    r"|\bgit(?:\.exe)?\b(?=[^\r\n]*(?:(?<=\s)(?:-c(?:\b|[a-z])|--exec-path(?:\b|=))|\b(?:push|reset|checkout|clean|restore|rm|commit|rebase|merge|branch|stash|revert|cherry-pick|filter-branch|update-ref|config|mv|switch|pull|fetch|tag|apply|am|submodule|worktree|add|gc|prune|init|clone|reflog|replace|archive|bundle)\b))"
    r"|\bformat\s+|(?<![a-z0-9_-])--promote-staging\b)",
    re.IGNORECASE,
)
_WRITE_VERB_RE = re.compile(
    r"(?<![a-z0-9_-])(?:"
    r"modifica|modificare|scrivi|scrivere|riscrivi|riscrivere|crea|creare|"
    r"implementa|implementare|sviluppa|sviluppare|refactor|refactora|correggi|correggere|correggilo|"
    r"aggiorna|aggiornare|applica|applicare|inserisci|inserire|sostituisci|sostituire|"
    r"aggiungi|aggiungere|elimina|eliminare|cancella|cancellare|rimuovi|rimuovere|rimuovilo|"
    r"ripara|riparare|sistema|sistemare|rinomina|rinominare|sovrascrivi|sovrascrivere|"
    r"installa|installare|committa|committare|esegui|eseguire|deploy|deploya|deployare|"
    r"sposta|spostare|copia|copiare|formatta|formattare|resetta|resettare|pulisci|pulire|"
    r"lancia|lanciare|salva|salvare|genera|generare|costruisci|costruire|"
    r"powershell|pwsh|bash|sh|cmd|curl|wget|iwr|irm|iex|invoke-expression|icacls|takeown|"
    r"fixalo|patcha|write|edit|fix|patch|delete|create|update|remove|rmdir|rd|erase|unlink|rm|"
    r"apply|modify|replace|insert|append|rewrite|rename|add|overwrite|install|commit|copy|move|reset|clean|promote|chown|robocopy|xcopy|mklink|"
    r"push|mv|cp|touch|chmod|truncate|run|exec|execute|write_file|edit_file|write_to_file|"
    r"set-content|out-file|add-content|new-item|move-item|copy-item|clear-content"
    r")(?![a-z0-9_-])",
    re.IGNORECASE,
)
_NEGATION_PREFIX_RE = re.compile(r"\b(?:non|senza|vietato|mai|not|don't|do\s+not|without|never)\s+$", re.IGNORECASE)

_AUDIT_PREFIX: Tuple[str, ...] = ("nk_tracking", "reports_and_briefs", "audits")
_ALLOWED_EXTS: FrozenSet[str] = frozenset((".json", ".md", ".sarif"))
_EXEC_EXTS: Tuple[str, ...] = (
    ".py", ".ps1", ".bat", ".cmd", ".sh", ".exe", ".dll", ".vbs",
    ".js", ".ts", ".mjs", ".cjs", ".tsx", ".jsx", ".psm1", ".wsf",
)

_CLEANROOM_NUDGE = (
    "[NK-VERIFY-CLEANROOM] Modalita validazione RO attiva. "
    "Leggi nk_genome/validator/CHARTER.md e .agents/workflows/validate.md; "
    "usa scripts/nk_verify_engine.py. Scrittura sorgenti vietata; "
    "scrivi report solo in nk_tracking/reports_and_briefs/audits/<id>/."
)


def _normalize_prompt(raw_prompt: str) -> str:
    if not isinstance(raw_prompt, str):
        return ""
    return _ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", raw_prompt)).strip()


def _has_unnegated_write_verb(low: str) -> bool:
    for match in _WRITE_VERB_RE.finditer(low):
        if _NEGATION_PREFIX_RE.search(low[: match.start()]) is None:
            return True
    return False


def is_validator_cleanroom_prompt(raw_prompt: str) -> bool:
    """True solo per richieste esplicite di validazione RO prive di comandi o scritture."""
    clean = _normalize_prompt(raw_prompt)
    if not clean or len(clean) > _MAX_PROMPT_LEN:
        return False
    if any(tok in clean for tok in _SHELL_META_TOKENS):
        return False
    low = clean.lower()
    if not _TRIGGER_RE.search(low):
        return False
    if _DESTRUCTIVE_RE.search(low):
        return False
    return not _has_unnegated_write_verb(low)


def build_validator_cleanroom_nudge(
    eff_root: Union[str, Path, None],
    prompt: str,
    state: Dict[str, Any],
    epoch: int,
) -> Optional[str]:
    """Restituisce il nudge cleanroom 1-shot per epoch per prompt validatore validi."""
    del eff_root
    if not isinstance(state, dict) or not is_validator_cleanroom_prompt(prompt):
        return None
    ep_key = str(int(epoch))
    if state.get("validator_cleanroom_nudge_epoch") == ep_key:
        return None
    state["validator_cleanroom_nudge_epoch"] = ep_key
    return _CLEANROOM_NUDGE


_WIN_RESERVED = frozenset(("con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))))
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_UNSAFE_SEG_CHAR_RE = re.compile(r"[\x00-\x1f\x7f\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff*?<>|\"';&`$]")


def _is_safe_audit_segment(seg: str) -> bool:
    if not isinstance(seg, str) or not seg or seg in (".", ".."):
        return False
    if seg[-1] in (".", " ") or ":" in seg or "/" in seg or "\\" in seg or _UNSAFE_SEG_CHAR_RE.search(seg):
        return False
    low = seg.lower()
    if "lock" in low or "secret" in low or "holdout" in low or low.split(".", 1)[0] in _WIN_RESERVED:
        return False
    return not low.endswith(_EXEC_EXTS)


def is_valid_audit_artifact_path(rel_parts: Sequence[str]) -> bool:
    """Accetta solo nk_tracking/reports_and_briefs/audits/<run_id>/<file...> (.json/.md/.sarif)."""
    if isinstance(rel_parts, (str, bytes)) or not isinstance(rel_parts, Sequence):
        return False
    if len(rel_parts) < 5:
        return False
    if not all(_is_safe_audit_segment(p) for p in rel_parts):
        return False
    if tuple(p.lower() for p in rel_parts[:3]) != _AUDIT_PREFIX or not _RUN_ID_RE.fullmatch(rel_parts[3]):
        return False
    leaf_low = rel_parts[-1].lower()
    return any(leaf_low.endswith(ext) and len(leaf_low) > len(ext) for ext in _ALLOWED_EXTS)
