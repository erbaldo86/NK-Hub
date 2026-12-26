# -*- coding: utf-8 -*-
# [ROLE]: Session handoff constants, tracking-path helpers, and Template 11/12/v2 compilers.
"""Costanti, helper base di sessione e compilatore Template 11/12/HANDOFF_V2."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

from _internal.nk_common import (
    DEFAULT_MILESTONE_ID as _COMMON_MILESTONE_ID,
    PLACEHOLDER_MILESTONES as _COMMON_PLACEHOLDERS,
    VERSION as _COMMON_VERSION,
    resolve_facade_attr,
)
from _internal.nk_common.host_adapter import HOST_TRANSCRIPT_FILENAME, resolve_host_brain_dir
from _internal.nk_common.epistemic_firewall_rules import (  # noqa: F401
    HANDOFF_V2_END_ACTIVE,
    HANDOFF_V2_END_PASSIVE,
    HANDOFF_V2_START_ACTIVE,
    HANDOFF_V2_START_PASSIVE,
    T12_END,
    T12_START,
    redact_pii_deterministic,
)
from _internal.nk_common.io import atomic_write_bytes
from _internal.nk_common.transcript_guards import is_subagent_transcript_head

HANDOFF_SCHEMA_VERSION = _COMMON_VERSION
HANDOFF_VERSION = HANDOFF_SCHEMA_VERSION
VERSION = HANDOFF_SCHEMA_VERSION
DEFAULT_MILESTONE_ID = _COMMON_MILESTONE_ID

_THIS_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR = _THIS_DIR.parent.parent
_workspace_root = (
    _SCRIPTS_DIR.parent.parent
    if _SCRIPTS_DIR.parent.name == ".staging"
    else (
        _SCRIPTS_DIR.parent.parent.parent.parent
        if _SCRIPTS_DIR.parent.parent.name == "lanes"
        and _SCRIPTS_DIR.parent.parent.parent.name == ".staging"
        else _SCRIPTS_DIR.parent
    )
)

_BACKTICK_RUN_RE = re.compile(r"`+")
_SAFE_SESSION_CONV_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_AP14_SCRUB_RE = re.compile(
    r"(?:<CONTEXT_SUMMARY>|<SYSTEM_MESSAGE>|<subagent_reminder>|<task_boundary>|"
    r"\[nk-anchor:|PLANNER_RESPONSE|SYSTEM_SDK|TOOL_RESULT|RUNNING)",
    re.IGNORECASE,
)
_FILE_HASH_MEMO: Dict[str, Tuple[int, int, str]] = {}
_BASELINE_MEMO: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_TRANSCRIPT_CURSOR_CACHE: Dict[str, Dict[str, Any]] = {}
_FILE_HASH_LOCK = threading.Lock()
_BASELINE_LOCK = threading.Lock()
_CURSOR_LOCK = threading.Lock()
_TRANSCRIPT_BACKSCAN_CHUNK_BYTES = 65536
_TRANSCRIPT_BACKSCAN_MAX_BYTES = 50 * 1024 * 1024

_NK_REPO_MARKERS: Tuple[str, ...] = (
    "nk_tracking",
    "nk_genome",
    ".staging",
    ".agents",
    "scripts",
    "src",
    "src_app",
    "backend",
    "frontend",
    "tests",
    ".git",
)
_EXCLUDED_STATE_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".staging",
    ".wal",
}
_EXCLUDED_STATE_FILENAMES = {
    "rsi_telemetry.jsonl",
    "fast_bootstrap_cache.json",
    "bootstrap_state.json",
}
_SKIP_STATE_REL_DIRS: Tuple[str, ...] = (
    "nk_tracking/anchor",
    "nk_tracking/handoff",
    "nk_tracking/sessions",
    "handoff",
)
_SKIP_STATE_REL_FILES: Tuple[str, ...] = (
    "nk_tracking/active_context.md",
    "nk_tracking/anchor/session_anchor.jsonl",
)
_PLACEHOLDER_MILESTONES = _COMMON_PLACEHOLDERS

_MOVED_SS_CACHE_HELPERS = frozenset(("_prune_handoff_memo_cache", "_state_memo_cache_path"))
_MOVED_HE_CACHE_HELPERS = frozenset(
    (
        "_dir_latest_activity_ns",
        "_entry_mtime_ns",
        "_scan_session_dir_candidate",
        "_select_retained_session_names",
    )
)


def __getattr__(name: str) -> Any:
    """Delega in modo pigro i helper cache spostati in session_state o handoff_engine per
    backward-compat.
    """
    if name in _MOVED_SS_CACHE_HELPERS:
        return getattr(importlib.import_module("_internal.nk_session_handoff.session_state"), name)
    if name in _MOVED_HE_CACHE_HELPERS:
        return getattr(importlib.import_module("_internal.nk_session_handoff.handoff_engine"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _parse_ts_ns_value(raw_val: Any) -> int:
    """Converte un timestamp numerico o ISO-8601 UTC in nanosecondi epoch."""
    if raw_val is None or isinstance(raw_val, bool):
        return 0
    if isinstance(raw_val, (int, float)):
        val = float(raw_val)
        return (
            0
            if val <= 0
            else (int(val) if val >= 1e15 else (int(val * 1e6) if val >= 1e12 else int(val * 1e9)))
        )
    if isinstance(raw_val, str) and (clean_s := raw_val.strip()):
        try:
            if re.fullmatch(r"\d+(?:\.\d+)?", clean_s):
                return _parse_ts_ns_value(float(clean_s))
            dt = datetime.fromisoformat(clean_s.replace("Z", "+00:00"))
            return max(
                0,
                int(
                    (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
                    * 1_000_000_000
                ),
            )
        except Exception:
            return 0
    return 0


def _sanitize_ste100_inline(value: str, fallback: str) -> str:
    """Sanitizza un token inline per active_context.md."""
    cleaned = str(value or "").replace("\r", " ").replace("\n", " ").replace("`", "")
    cleaned = (
        cleaned.replace(" \u2014 ", "_")
        .replace("\u2014", "_")
        .replace("\u2013", "_")
        .replace(" - ", "_")
    )
    cleaned = " ".join(cleaned.split()).strip()[:80]
    return cleaned if cleaned else fallback


def _parse_optional_turn(raw_turn: Any) -> Optional[int]:
    """Valida il turno opzionale (0..5) rifiutando booleani."""
    if raw_turn is None:
        return None
    if isinstance(raw_turn, bool):
        raise ValueError(f"Il turno non puo essere booleano: {raw_turn}")
    if isinstance(raw_turn, str):
        clean_s = raw_turn.strip()
        if not clean_s:
            return None
        if not re.fullmatch(r"-?\d+", clean_s):
            raise ValueError(f"Il turno deve essere un intero valido (0..5): {raw_turn!r}")
        turn_val = int(clean_s)
    elif isinstance(raw_turn, int):
        turn_val = raw_turn
    else:
        raise ValueError(f"Tipo turno non valido (0..5): {raw_turn!r}")
    if not (0 <= turn_val <= 5):
        raise ValueError(f"Il turno deve essere compreso tra 0 e 5: {turn_val}")
    return turn_val


def _is_meaningful_milestone(raw_ms: Any) -> bool:
    s = str(raw_ms or "").strip()
    return bool(s) and s not in _PLACEHOLDER_MILESTONES


def _extract_patch_notes_milestone(pn_head: Mapping[str, Any]) -> str:
    title = str(pn_head.get("first_section_title") or "").strip()
    if not title:
        return ""
    cand = (
        m.group(1).strip()
        if (m := re.search(r"\[([A-Za-z0-9._-]+)\]", title))
        else re.sub(r"\s*\(\d{4}-\d{2}-\d{2}[^)]*\)\s*$", "", title).strip("`[] ")
    )
    return cand if _is_meaningful_milestone(cand) else ""


def _iter_anchor_lines_reversed(anchor_file: Path, chunk_bytes: int = 65536) -> Iterator[str]:
    """Itera le righe non vuote di session_anchor.jsonl dalla fine in blocchi 64KB."""
    sz = anchor_file.stat().st_size
    if sz <= 0:
        return
    pos, carry = sz, b""
    with open(anchor_file, "rb") as fh:
        while pos > 0:
            read_sz = min(chunk_bytes, pos)
            pos -= read_sz
            fh.seek(pos)
            parts = (fh.read(read_sz) + carry).split(b"\n")
            carry = parts[0]
            for raw_ln in reversed(parts[1:]):
                if ln := raw_ln.decode("utf-8", errors="replace").strip():
                    yield ln
        if carry and (ln := carry.decode("utf-8", errors="replace").strip()):
            yield ln


def resolve_session_tracking_dir(root: Path, conv_id: Optional[str]) -> Optional[Path]:
    """Valida conv_id e restituisce root/nk_tracking/sessions/<conv_id>."""
    if not isinstance(conv_id, str):
        return None
    clean_id = conv_id.strip()
    if not clean_id or clean_id.lower() == "auto" or clean_id.startswith("default_"):
        return None
    if not _SAFE_SESSION_CONV_ID_RE.fullmatch(clean_id):
        return None
    base_root = Path(root).resolve()
    sessions_base = (base_root / "nk_tracking" / "sessions").resolve()
    sess_dir = (sessions_base / clean_id).resolve()
    if not sess_dir.is_relative_to(sessions_base):
        return None
    return sess_dir


def _dynamic_code_fence(body: str, min_len: int = 3) -> str:
    """Restituisce un code-fence dinamico piu lungo di ogni backtick interno."""
    runs = [len(m.group(0)) for m in _BACKTICK_RUN_RE.finditer(body or "")]
    needed = max(min_len, (max(runs) + 1) if runs else min_len)
    return "`" * needed


def _resolve_git_executable() -> str:
    """Risolve il percorso dell'eseguibile git."""
    found = shutil.which("git")
    if found:
        return found
    for candidate in (
        str(Path.home() / "AppData" / "Local" / "Programs" / "Git" / "cmd" / "git.exe"),
        "C:/Program Files/Git/cmd/git.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return "git"


def _is_subagent_transcript_tv03(cpath: str) -> bool:
    """Verifica guardia strutturale TV-03 verificando assenza di record utente reali."""
    try:
        with open(cpath, "rb") as bf:
            head_bytes = bf.read(32768)
    except OSError:
        return False
    if not head_bytes:
        return False
    raw_lines: List[str] = []
    for raw_ln in head_bytes.splitlines()[:40]:
        ln = raw_ln.decode("utf-8", errors="replace").strip()
        if not ln:
            continue
        raw_lines.append(ln)
        try:
            rec = json.loads(ln)
        except Exception:
            continue
        if isinstance(rec, dict):
            src = str(rec.get("source") or "").strip().upper()
            typ = str(rec.get("type") or "").strip().upper()
            role = str(rec.get("role") or "").strip().lower()
            if src in ("USER", "USER_EXPLICIT") or typ == "USER_INPUT" or role == "user":
                return False
    if is_subagent_transcript_head(cpath):
        return True
    for ln in raw_lines[:5]:
        if ("<SYSTEM_MESSAGE>" in ln and "sender=" in ln) or "<subagent_reminder>" in ln:
            return True
    return False


def _discover_default_transcript() -> str:
    """Individua rapidamente il trascritto attivo in brain senza cap 1800s."""
    brain_dir = resolve_host_brain_dir()
    if not brain_dir.exists():
        return ""
    candidates: List[Tuple[float, str]] = []
    try:
        dir_items: List[Tuple[float, str]] = []
        with os.scandir(brain_dir) as it:
            for entry in it:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                try:
                    dst = entry.stat(follow_symlinks=False)
                    dir_items.append((max(getattr(dst, "st_ctime", 0.0), dst.st_mtime), entry.path))
                except OSError:
                    continue
        dir_items.sort(key=lambda x: x[0], reverse=True)
        for _, dpath in dir_items[:12]:
            cand_str = os.path.join(dpath, ".system_generated", "logs", HOST_TRANSCRIPT_FILENAME)
            try:
                mtime = os.stat(cand_str).st_mtime
                candidates.append((mtime, cand_str))
            except OSError:
                continue
    except OSError:
        return ""
    if not candidates:
        return ""
    candidates.sort(key=lambda item: item[0], reverse=True)
    for _, cpath in candidates[:6]:
        if _is_subagent_transcript_tv03(cpath):
            continue
        return cpath
    return candidates[0][1]


def _idle_anchor_state_key(rec: Mapping[str, Any]) -> Tuple[str, str, str, str, str, str]:
    """Estrae la firma canonica di stato per deduplicare eventi auto_checkpoint_idle consecutivi."""
    return (
        str(rec.get("state_sha256") or "").strip(),
        str(rec.get("staging_state_sha256") or "").strip(),
        str(rec.get("milestone_id") or rec.get("milestone") or "").strip(),
        str(rec.get("gate_status") or "").strip(),
        str(rec.get("template") or "").strip(),
        str(rec.get("conversation_id") or "").strip(),
    )


def _drift_response(
    turn: int = 0, gate_status: str = "MISSING", milestone_id: str = ""
) -> Dict[str, Any]:
    return {
        "status": "DRIFT_DETECTED",
        "passed": False,
        "verified": False,
        "state_drift": True,
        "turn": turn,
        "turn_phase": "IDLE_CHECKPOINT",
        "gate_status": gate_status,
        "milestone_id": milestone_id,
        "state_sha256": "",
    }


def _is_fsm_checkpoint_rec(parsed: Dict[str, Any]) -> bool:
    return (
        parsed.get("event_type") == "fsm_checkpoint"
        or parsed.get("event") == "fsm_checkpoint"
        or parsed.get("type") == "fsm_checkpoint"
        or ("turn" in parsed and "state_sha256" in parsed)
    )


def _resolve_eff_workspace_root() -> Path:
    """Risolve _workspace_root rispettando eventuali monkeypatch sulla facciata."""
    return Path(
        resolve_facade_attr(
            ("nk_session_handoff", "scripts.nk_session_handoff"), "_workspace_root", _workspace_root
        )
    )


def _sanitize_handoff_prose(raw_text: str, fallback: str) -> str:
    """Applica redazione PII e rimuove marker transienti dal testo in uscita."""
    clean = (raw_text or fallback).strip() or fallback
    redacted, _ = redact_pii_deterministic(clean)
    return _AP14_SCRUB_RE.sub("[FILTERED]", redacted)


def _write_intent_brief_atomic(ib_file: Path, raw_bytes: bytes) -> None:
    """Scrive atomicamente l'Intent Brief e aggiorna la cache hash in memoria."""
    ok, err = atomic_write_bytes(ib_file, raw_bytes, ensure_parent=True, fsync_data=True)
    if not ok:
        raise OSError(err or f"Scrittura Intent Brief fallita su {ib_file}")
    try:
        st = ib_file.stat()
        with _FILE_HASH_LOCK:
            _FILE_HASH_MEMO[str(ib_file)] = (
                st.st_mtime_ns,
                st.st_size,
                hashlib.sha256(raw_bytes).hexdigest(),
            )
    except OSError:
        return


def persist_intent_brief(brief_id: str, prompt_text: str, project_root: str = "") -> Path:
    """Salva l'Intent Brief integrale con validazione percorso, redazione PII e SHA-256."""
    raw_id = (brief_id or "").strip()
    safe_id = (
        re.sub(r"[^A-Za-z0-9_-]+", "_", raw_id).strip("_-") or f"IB-{time.strftime('%Y%m%d')}-AUTO"
    )
    clean_id = safe_id if safe_id.startswith("IB-") else f"IB-{safe_id}"

    eff_ws_root = _resolve_eff_workspace_root()
    target_root = eff_ws_root.resolve()
    if project_root and project_root.strip():
        cand_root = Path(project_root.strip())
        if cand_root.exists() and cand_root.is_dir():
            target_root = cand_root.resolve()

    reports_dir = (target_root / "nk_tracking" / "reports_and_briefs").resolve()
    reports_dir.mkdir(parents=True, exist_ok=True)
    ib_file = (reports_dir / f"{clean_id}.md").resolve()
    if not ib_file.is_relative_to(reports_dir):
        raise ValueError(f"Percorso Intent Brief fuori da reports_dir vietato: {brief_id!r}")

    effective_proj = str(target_root).replace("\\", "/")
    clean_prompt, _ = redact_pii_deterministic((prompt_text or "").strip())
    fence = _dynamic_code_fence(clean_prompt, min_len=3)
    prompt_block = f"{fence}text\n{clean_prompt}\n{fence}"
    block_sha256 = hashlib.sha256(prompt_block.encode("utf-8")).hexdigest()

    content = (
        f"# Intent Brief Persistito: `{clean_id}`\n\n"
        f"- **Brief ID:** `{clean_id}`\n- **Timestamp UTC:** `{int(time.time())}`\n"
        f"- **Project Root:** `{effective_proj}`\n- **Prompt Block SHA-256:** `{block_sha256}`\n\n"
        f"## Prompt Integrale e Vincoli Operativi\n\n{prompt_block}\n"
    )
    _write_intent_brief_atomic(ib_file, content.encode("utf-8"))
    return ib_file


def compile_template_11_prompt(
    project_root: str = "",
    milestone_id: str = "Auto-Saved Milestone",
    capsule: str = "",
) -> str:
    """Compila un prompt strutturato conforme al Template 11 v1.0.0-Generation e STE100."""
    from _internal.nk_session_handoff import _format_safe_capsule_lines

    eff_ws_root = _resolve_eff_workspace_root().resolve()
    target_root = (
        Path(project_root).resolve() if (project_root and project_root.strip()) else eff_ws_root
    )
    proj_norm, hub_norm = str(target_root).replace("\\", "/"), str(eff_ws_root).replace("\\", "/")
    is_external = target_root != eff_ws_root

    def _script_ref(rel_name: str) -> str:
        return f'"{hub_norm}/scripts/{rel_name}"' if is_external else f"scripts/{rel_name}"

    pytest_env_tok = "_".join(("PYTEST", "CURRENT", "TEST"))
    safe_cap = _format_safe_capsule_lines(capsule.splitlines()) if capsule else "{}"
    fence = _dynamic_code_fence(safe_cap, min_len=3)
    return (
        "# Turnkey Hand-off Prompt (Template 11: SOVEREIGN_SWARM_TASK_PROMPT v1.0.0-Generation)\n\n"
        "Riprendi la sessione dallo stato salvato con i protocolli intrinseci attivi "
        "(`v1.0.0-Generation`).\n\n"
        f"Orchestra lo Swarm 2-Tier (`[RULE-01]`) sul progetto `{proj_norm}` "
        f"per il Milestone `{milestone_id}`.\n\n"
        "### PASSO 0: Bootstrap, Cleanup e Intent Brief "
        "(`[RULE-00.4]`, `[RULE-00.6]`, `[RULE-01.3]`)\n"
        f"1. Esegui `python -B -u {_script_ref('nk_session_bootstrap.py')}` "
        f"e ferma i server orfani con `python -B -u {_script_ref('platform_runner.py')} "
        f'--cleanup-dev-servers --workspace-root "{proj_norm}"`.\n'
        "2. Leggi l'Intent Brief salvato in `nk_tracking/reports_and_briefs/IB-*.md` "
        "e il piano `nk_genome/implementation_plan.md`.\n"
        "3. Usa i sub-agenti nativi registrati (`NK-Specifier-Agent`, `NK-Builder-Agent`, "
        "`NK-Scribe-Agent`, `NK-RSI-Auditor`) in topologia 2-Tier (`[RULE-01]`).\n"
        "4. Rispetta `[RULE-EPISTEMIC-HONESTY]` (`report-conflict`, "
        f"divieto `{pytest_env_tok}`/`currentframe`/`len(grants)`), "
        "`[RULE-EVIDENCE]`, `[RULE-DATA-PROVENANCE]` e `[RULE-ORACLE-LOCK]`.\n\n"
        "### FASE 1: Discovery e Audit in Sola Lettura (Mode D)\n"
        "- Delega con `invoke_subagent` e `<env_capsule>` "
        "la verifica dello stato reale a `NK-RSI-Auditor`.\n"
        "- Partiziona i batch superiori a 8 query web su sub-agenti `research` paralleli.\n"
        "- Congela l'oracolo di test con "
        f"`python -B -u {_script_ref('nk_transcript_tools.py')} "
        f'oracle-lock freeze --root "{proj_norm}"` (`[RULE-ORACLE-LOCK]`).\n'
        "- `STOP_GATE`: presenta i gap reali misurati (`Measure-First`) "
        "tramite `ask_question` prima di modificare i file.\n\n"
        "### FASE 2: Build Chirurgico in `.staging/lanes/<lane_id>/` (Mode B/A)\n"
        "- Delega con `invoke_subagent` a `NK-Builder-Agent` (`DOM-03`) "
        f"la scrittura esclusiva in `{proj_norm}/.staging/lanes/<lane_id>/`.\n"
        "- Inietta in `<env_capsule>` le regole `[RULE-EPISTEMIC-HONESTY]` "
        f"(`report-conflict`, divieto `{pytest_env_tok}`), "
        "`[RULE-EVIDENCE]`, `[RULE-DATA-PROVENANCE]` e `[RULE-ORACLE-LOCK]`.\n"
        "- Esegui il Two-Stage Grounding (`[RULE-02.5]`) "
        "leggendo il modello Pydantic target prima di modificare i dati.\n"
        "- Valida il codice in staging con "
        f"`python -B -u {_script_ref('ast_guard_validator.py')} "
        f'--stage-dir "{proj_norm}/.staging/lanes/<lane_id>" --lane-id <lane_id>`.\n\n'
        "### FASE 3: Verifica Indipendente, Commit 2PC e Scribe\n"
        "- Delega a `NK-RSI-Auditor` la verifica indipendente dei test reali "
        "e la convergenza matematica:\n"
        f"  `python -B -u {_script_ref('rsi_convergence_engine.py')} "
        f'--verify --root "{proj_norm}" --benchmark-suite "{proj_norm}/tests"`\n'
        "- Esegui la promozione atomica solo dopo esito `PASS` reale (`[RULE-EVIDENCE]`):\n"
        f"  `python -B -u {_script_ref('win32_2pc_engine.py')} "
        f'--promote-staging --repo-root "{proj_norm}" --milestone "{milestone_id}"`\n'
        "- Delega infine con `invoke_subagent` a `NK-Scribe-Agent` "
        "l'aggiornamento prepend-only di `PATCH_NOTES.md` e `repo_map.md`.\n\n"
        f"### Capsule Info\n\n{fence}json\n{safe_cap}\n{fence}\n"
    )


def compile_template_12_state_handoff(
    project_root: str = "",
    milestone_id: str = "Auto-Saved Milestone",
    capsule: str = "",
    completed_summary: str = "Sessione precedente chiusa con stato verificato.",
    open_context: str = "Nessun task attivo pre-assegnato. In attesa di direttive utente.",
    state_sha256_override: Optional[str] = None,
) -> str:
    """Compila un handoff passivo dello stato di sessione conforme al Template 12."""
    from _internal.nk_session_handoff.session_state import (
        _compute_workspace_state_sha256,
        _read_baseline_pass_rate,
        _read_baseline_tests_count,
    )

    eff_ws_root = _resolve_eff_workspace_root()
    target_root = Path(project_root).resolve() if project_root else eff_ws_root.resolve()
    proj_norm, hub_norm = (
        str(target_root).replace("\\", "/"),
        str(eff_ws_root.resolve()).replace("\\", "/"),
    )
    total_tests, pass_rate = (
        _read_baseline_tests_count(target_root),
        _read_baseline_pass_rate(target_root),
    )
    state_sha256 = state_sha256_override or _compute_workspace_state_sha256(target_root)
    cap_lines = [ln.strip() for ln in (capsule or "").splitlines() if ln.strip()]
    safe_cap = json.dumps(
        {
            "milestone_anchor_id": _sanitize_handoff_prose(milestone_id, "Auto-Saved Milestone"),
            "state_sha256": state_sha256,
            "baseline_tests": total_tests,
            "baseline_pass_rate_pct": pass_rate,
            "capsule_lines_summarized": len(cap_lines),
            "raw_transcript_included": False,
        },
        indent=2,
        ensure_ascii=False,
    )
    fence = _dynamic_code_fence(safe_cap, min_len=3)
    clean_summary = _sanitize_handoff_prose(
        completed_summary, "Sessione precedente chiusa con stato verificato."
    )
    clean_open = _sanitize_handoff_prose(
        open_context, "Nessun task attivo pre-assegnato. In attesa di direttive utente."
    )
    clean_ms = _sanitize_handoff_prose(milestone_id, "Auto-Saved Milestone")
    return (
        "# [HANDOFF STATO SESSIONE NK-HUB] (Template 12: PASSIVE_SESSION_STATE_HANDOFF)\n"
        f"Modalità: [PASSIVE STATE HANDOFF / STANDBY MODE]\n{T12_START}\n\n"
        "### 1. Identità e Percorsi Operativi\n"
        "- **Ruolo Ricevente:** `NK-Orchestrator` in modalità passiva `STANDBY`.\n"
        f"- **Hub Root:** `{hub_norm}`.\n"
        f"- **Project Root:** `{proj_norm}`.\n"
        f"- **Milestone Anchor:** `{clean_ms}`.\n\n"
        "### 2. Stato Tecnico Verificato\n"
        f"- **Baseline Test Certificati:** `{total_tests}` test totali "
        f"con pass rate `{pass_rate:.1f}%`.\n"
        f"- **Workspace State SHA-256:** `{state_sha256}`.\n"
        "- **Modalità Iniziale Gate L0:** `BYPASSED` "
        "(`STATE_HANDOFF_STANDBY`, `mode_d` sola lettura).\n\n"
        "### 3. Ultima Attività Conclusa\n"
        f"- **Sintesi Attività:** {clean_summary}\n\n{fence}json\n{safe_cap}\n{fence}\n\n"
        "### 4. Contesto Aperto Neutrale e Vincoli Costituzionali\n"
        f"- **Stato Aperto:** {clean_open}\n"
        "- **Invarianti Attivi:** Rispetta `[RULE-00]`, `[RULE-01]`, "
        "`[RULE-EPISTEMIC-HONESTY]`, `[RULE-EVIDENCE]`, "
        "`[RULE-DATA-PROVENANCE]` e `[RULE-ORACLE-LOCK]`.\n"
        "- **Neutralità Cognitiva (`AP-13`):** Il presente handoff non impone "
        "alcuna pista prescrittiva e preserva la piena libertà analitica.\n\n"
        "### 5. Protocollo Ricezione Standby\n"
        f'1. Esegui `python -B -u "{hub_norm}/scripts/nk_session_bootstrap.py" '
        f'--project-root "{proj_norm}"` e leggi passivamente `nk_genome/`.\n'
        "2. Conferma in modo sintetico l'acquisizione dello stato oggettivo.\n"
        "3. Vietato attivare `INTRINSIC_GOAL`, `INTRINSIC_PLAN`, "
        "invocare `ask_question` per proporre task autonomi "
        "o generare `implementation_plan.md`.\n"
        "4. Rimani in stato passivo `STANDBY` in attesa delle decisioni dell'utente.\n\n"
        f"{T12_END}\n"
    )


def _with_adr_passive_context(
    envelope_dict: Mapping[str, Any], adr_passive_context: str
) -> dict[str, Any]:
    """Restituisce una copia di envelope_dict iniettando adr_passive_context solo se non vuoto e
    assente.
    """
    out = dict(envelope_dict)
    if (adr_ctx := str(adr_passive_context or "").strip()) and "adr_passive_context" not in out:
        out["adr_passive_context"] = adr_ctx
    return out


def compile_envelope_v2_markdown(
    envelope_dict: Mapping[str, Any],
    compact_json: bool = True,
    adr_passive_context: str = "",
) -> str:
    """Compila un envelope HANDOFF_V2 sigillato preservando eventuale adr_passive_context."""
    payload = envelope_dict.get("payload")
    raw_mode = (
        payload.get("handoff_mode") if isinstance(payload, Mapping) else envelope_dict.get("mode")
    )
    mode = str(raw_mode or "PASSIVE_STANDBY").strip().upper()
    if mode == "ACTIVE_CONTINUATION":
        start_tag, end_tag = HANDOFF_V2_START_ACTIVE, HANDOFF_V2_END_ACTIVE
    else:
        mode = "PASSIVE_STANDBY"
        start_tag, end_tag = HANDOFF_V2_START_PASSIVE, HANDOFF_V2_END_PASSIVE
    dump_kw: dict[str, Any] = {"sort_keys": True, "ensure_ascii": False, "allow_nan": False}
    dump_kw["separators" if compact_json else "indent"] = (",", ":") if compact_json else 2
    json_text = json.dumps(_with_adr_passive_context(envelope_dict, adr_passive_context), **dump_kw)
    fence = _dynamic_code_fence(json_text, min_len=3)
    return (
        f"{start_tag}\n# [NK-HANDOFF-V2] Mode: {mode}\n"
        f"{fence}json\n{json_text}\n{fence}\n{end_tag}\n"
    )


__all__ = [
    "DEFAULT_MILESTONE_ID",
    "HANDOFF_SCHEMA_VERSION",
    "HANDOFF_VERSION",
    "VERSION",
    "compile_envelope_v2_markdown",
    "compile_template_11_prompt",
    "compile_template_12_state_handoff",
    "persist_intent_brief",
    "resolve_session_tracking_dir",
]
