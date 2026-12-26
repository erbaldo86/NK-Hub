#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Shared bootstrap constants, model profiles, O(1) semaphore, and transcript scanners.
"""Costanti condivise, profili, semaforo O(1), analisi binaria e prompt transcript."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..nk_common import (
    HIGH_CAPACITY_PROFILES,
    ONBOARDING_TRIGGERS,
    SUPPORTED_MODEL_PROFILES,  # noqa: F401
    _safe_pos_int,
    load_saturation_thresholds,
    register_facade_ref,
    resolve_facade_attr,  # noqa: F401
    resolve_registered_facade_attr,
)

try:
    from ..nk_common import ALL_ONBOARDING_TRIGGERS, ONBOARDING_ALIASES
except ImportError:
    ONBOARDING_ALIASES = ("nk hub", "nk_hub", "nkab")
    ALL_ONBOARDING_TRIGGERS = ONBOARDING_TRIGGERS + ONBOARDING_ALIASES

from ..nk_common import paths as _nk_paths
from ..nk_common import transcript_guards as _nk_guards
from ..nk_common.nvme_storage_guards import get_repo_batch_mutex_name
from ..nk_common.paths import get_hooks_temp_dir_common
from ..nk_common.host_adapter import (
    HOST_COMPACTION_PREFIXES,
    HOST_TRANSCRIPT_FILENAME,
    resolve_host_brain_dir,
)
from ..nk_common.transcript_guards import strip_antigravity_envelope, valid_token_int


def _resolve_scripts_dir() -> Path:
    """Risale gli antenati fino alla directory canonicale scripts."""
    return Path(_nk_paths.resolve_scripts_dir(__file__))


os.environ["PYTHONUTF8"] = "1"
os.environ["PYTHONIOENCODING"] = "utf-8"

_scripts_dir: Path = _resolve_scripts_dir()
_workspace_root: Path = Path(_nk_paths.resolve_workspace_root(__file__))
_staging_scripts_dir: Path = _workspace_root / ".staging" / "scripts"
for _p in (_workspace_root, _scripts_dir):
    if _p.exists() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def reconfigure_streams() -> None:
    """Riconfigura gli stream standard in UTF-8 senza importare moduli esterni su cold start."""
    _nk_paths.reconfigure_streams()


NKContextSentry: Any = None
FAST_CACHE_TTL_SECONDS: float = 900.0
STATE_CACHE_TTL_SECONDS: float = 900.0
TRANSCRIPT_MAX_AGE_SECONDS: float = 1800.0
TAIL_READ_BYTES_LIMIT: int = 32768
BINARY_CHUNK_SIZE: int = 65536
MAX_EXACT_COUNT_BYTES: int = 50 * 1024 * 1024
_BOOTSTRAP_LOCK = threading.Lock()
_WAIT_OBJECT_0 = 0x00000000
_WAIT_ABANDONED_0 = 0x00000080
_ERROR_ACCESS_DENIED = 5
_INVALID_HANDLE_VALUE: Any = -1
HUB_ROOT: Path = _workspace_root.resolve()
_k32: Any = None
_k32_initialized: bool = False

_UNTRUSTED_COMPACTION_SOURCES: tuple[str, ...] = (
    "USER",
    "USER_EXPLICIT",
    "USER_INPUT",
    "MODEL",
    "ASSISTANT",
    "TOOL",
    "TOOL_RESULT",
    "TOOL_OUTPUT",
    "SYSTEM_SDK",
)
_UNTRUSTED_COMPACTION_TYPES: tuple[str, ...] = (
    "PLANNER_RESPONSE",
    "MODEL_RESPONSE",
    "GENERIC",
    "TOOL_RESPONSE",
    "TOOL_RESULT",
    "USER_INPUT",
)
_EXACT_STT_NKAB_TRIGGERS: Tuple[str, ...] = ("nkab", "nk ab", "n k hub")
_ONBOARDING_META_BLOCKERS: Tuple[str, ...] = (";", "&&", "||", "`", "$(", "|", "/", "\\")
_FACADE_MODULES: List[Any] = []
_FACADE_MOD_NAMES: tuple[str, ...] = ("scripts.nk_session_bootstrap", "nk_session_bootstrap")


def _register_facade_module(mod: Any) -> None:
    """Registra dinamicamente il modulo facade delegando a facade_boot.register_facade_ref."""
    register_facade_ref(_FACADE_MODULES, mod)


def _get_facade_attr(name: str, default: Any = None) -> Any:
    """Risolve un attributo sul modulo facade registrato delegando a facade_boot."""
    mod_names = [
        getattr(mod, "__name__", "")
        for mod in reversed(_FACADE_MODULES)
        if getattr(mod, "__name__", "")
    ]
    for fallback in _FACADE_MOD_NAMES:
        if fallback not in mod_names:
            mod_names.append(fallback)
    return resolve_registered_facade_attr(
        mod_names, name, default, registry=tuple(reversed(_FACADE_MODULES))
    )


def _get_win32_k32() -> Any:
    """Inizializza in modo lazy kernel32.dll solo quando occorre acquisire il mutex 2PC."""
    global _k32, _k32_initialized, _INVALID_HANDLE_VALUE
    for mod in reversed(_FACADE_MODULES):
        fk = getattr(mod, "_k32", None)
        if fk is not None and fk is not _k32:
            return fk
    if _k32_initialized:
        return _k32
    _k32_initialized = True
    if sys.platform == "win32":
        import ctypes

        _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
        dll = ctypes.WinDLL("kernel32", use_last_error=True)
        dll.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        dll.CreateMutexW.restype = ctypes.c_void_p
        dll.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        dll.WaitForSingleObject.restype = ctypes.c_uint32
        dll.ReleaseMutex.argtypes = [ctypes.c_void_p]
        dll.ReleaseMutex.restype = ctypes.c_bool
        dll.CloseHandle.argtypes = [ctypes.c_void_p]
        dll.CloseHandle.restype = ctypes.c_bool
        _k32 = dll
    for mod in _FACADE_MODULES:
        if hasattr(mod, "_k32"):
            setattr(mod, "_k32", _k32)
        if hasattr(mod, "_k32_initialized"):
            setattr(mod, "_k32_initialized", True)
        if hasattr(mod, "_INVALID_HANDLE_VALUE"):
            setattr(mod, "_INVALID_HANDLE_VALUE", _INVALID_HANDLE_VALUE)
    return _k32


def get_canonical_repo_batch_mutex_name(root: Path) -> str:
    """
    Calcola il nome mutex canonico Global\\NK_RepoBatchLock_<sha256[:16]> delegando a win32_mutex.
    """
    return get_repo_batch_mutex_name(root)


def _parse_iso_epoch(ts_val: Any) -> float:
    """Converte un timestamp ISO-8601 o numerico in secondi epoch UTC."""
    if isinstance(ts_val, (int, float)) and not isinstance(ts_val, bool):
        return float(ts_val)
    if isinstance(ts_val, str) and ts_val.strip():
        try:
            from datetime import datetime

            return datetime.fromisoformat(ts_val.strip().replace("Z", "+00:00")).timestamp()
        except Exception:
            return 0.0
    return 0.0


def _valid_token_int(val: Any) -> Optional[int]:
    """Delega la convalida token interi non negativi a nk_common.transcript_guards."""
    return valid_token_int(val)


def _resolve_fast_profile_limits(active_prof: str) -> tuple[int, int, int, int, int, int, bool]:
    """Risolve le soglie dinamiche per profilo senza dipendenze Pydantic."""
    is_high_cap = active_prof in HIGH_CAPACITY_PROFILES
    if is_high_cap:
        defaults = (150, 250, 250_000, 500_000, 250_000, 480_000)
    elif active_prof == "flash":
        defaults = (90, 140, 100_000, 160_000, 120_000, 160_000)
    else:
        defaults = (70, 100, 80_000, 120_000, 80_000, 120_000)
    data = load_saturation_thresholds()
    profiles = data.get("profiles") if isinstance(data.get("profiles"), dict) else {}
    raw_prof = profiles.get(active_prof)
    if not isinstance(raw_prof, dict) and is_high_cap:
        raw_prof = profiles.get("generation") or profiles.get("carbon")
    prof_cs = (
        raw_prof.get("context_sentry")
        if isinstance(raw_prof, dict) and isinstance(raw_prof.get("context_sentry"), dict)
        else {}
    )
    return (
        _safe_pos_int(prof_cs.get("green_step_threshold"), defaults[0]),
        _safe_pos_int(prof_cs.get("red_step_threshold"), defaults[1]),
        _safe_pos_int(prof_cs.get("green_token_threshold"), defaults[2]),
        _safe_pos_int(prof_cs.get("red_token_threshold"), defaults[3]),
        _safe_pos_int(prof_cs.get("actual_warn_tokens"), defaults[4]),
        _safe_pos_int(prof_cs.get("actual_red_tokens"), defaults[5]),
        is_high_cap,
    )


def _coerce_safe_int(
    val: Any, *, nonneg: bool = False, default: Optional[int] = 0
) -> Optional[int]:
    """Normalizza un intero opzionale escludendo booleani e valori non validi."""
    if isinstance(val, bool) or not isinstance(val, int):
        return default
    if nonneg and val < 0:
        return default
    return val


def _resolve_traffic_status(
    safe_steps: int,
    safe_est: int,
    safe_actual: Optional[int],
    active_prof: str,
    limits: tuple[int, int, int, int, int, int, bool],
) -> str:
    """Determina GREEN, WARN o RED in base alle soglie profilo e ai token effettivi."""
    green_steps, red_steps, green_tokens, red_tokens, act_warn, act_red, is_high_cap = limits
    effective_tokens = safe_actual if (safe_actual is not None and safe_actual > 0) else safe_est
    if safe_steps < green_steps and effective_tokens < green_tokens:
        status = "GREEN"
    elif safe_steps < red_steps and effective_tokens < red_tokens:
        status = "WARN"
    else:
        status = "RED"
    if (is_high_cap or active_prof == "flash") and safe_actual is not None and safe_actual > 0:
        if safe_actual >= act_red:
            return "RED"
        if safe_actual >= act_warn and status != "RED":
            return "WARN"
    return status


def _compute_fast_traffic_light(
    step_count: int,
    estimated_tokens: int,
    profile: str = "generation",
    actual_context_tokens: Optional[int] = None,
) -> Dict[str, Any]:
    """Calcola lo stato semaforico in O(1) senza importare Pydantic su cold start."""
    active_prof = (profile or "generation").strip().lower()
    limits = _resolve_fast_profile_limits(active_prof)
    safe_steps = int(_coerce_safe_int(step_count, default=0) or 0)
    safe_est = int(_coerce_safe_int(estimated_tokens, default=0) or 0)
    safe_actual = _coerce_safe_int(actual_context_tokens, nonneg=True, default=None)
    status = _resolve_traffic_status(safe_steps, safe_est, safe_actual, active_prof, limits)
    return {
        "status": status,
        "step_count": safe_steps,
        "estimated_tokens": safe_est,
        "actual_context_tokens": safe_actual,
        "profile": active_prof,
    }


def _is_compaction_record_dict(rec: Dict[str, Any]) -> bool:
    """Rileva un vero checkpoint delegando alla guardia canonica TV-08 in nk_common."""
    return _nk_guards.is_verified_compaction(rec)


def is_subagent_transcript_head(head_bytes: bytes) -> bool:
    """Delega il rilevamento TV-03 su bytes a nk_common.transcript_guards.is_subagent_head_bytes."""
    return _nk_guards.is_subagent_head_bytes(head_bytes)


def count_lines_binary_64kb(transcript_file: Path, t_size: int) -> int:
    """Conta in modo esatto le righe con blocchi binari da 64 KB per file sotto 50 MB."""
    if t_size <= 0:
        return 0
    lines = 0
    with open(transcript_file, "rb") as bf:
        if t_size <= MAX_EXACT_COUNT_BYTES:
            while True:
                chunk = bf.read(BINARY_CHUNK_SIZE)
                if not chunk:
                    break
                lines += chunk.count(b"\n")
            return max(1, lines)
        read_len = min(t_size, BINARY_CHUNK_SIZE)
        bf.seek(t_size - read_len)
        tail_lines = max(1, bf.read(read_len).count(b"\n"))
        return int(round((t_size / float(read_len)) * tail_lines))


def has_compaction_candidate_bytes(buf: bytes) -> bool:
    """Esegue un pre-filtro binario rapido delegando a nk_common.transcript_guards."""
    return _nk_guards.has_compaction_candidate_bytes(buf)


def is_compaction_line_bytes(raw_ln: bytes) -> bool:
    """Verifica se una riga JSON binaria rappresenta un vero checkpoint di compattazione."""
    line_s = raw_ln.strip()
    if not line_s.startswith(b"{") or not has_compaction_candidate_bytes(line_s):
        return False
    try:
        rec = json.loads(line_s.decode("utf-8", errors="replace"))
    except Exception:
        return False
    return isinstance(rec, dict) and _is_compaction_record_dict(rec)


def count_post_compaction_binary(transcript_file: Path, t_size: int) -> tuple[int, int]:
    """Scansiona a ritroso da fine file in blocchi da 64 KB fermandosi all'ultimo checkpoint."""
    from . import resilience_tail as _rt

    res = _rt.scan_transcript_tail_unified(
        transcript_file, t_size=t_size, need_steps=True, need_risks=False, extract_prompt=False
    )
    return int(res["step_count"]), int(res["post_bytes"])


def get_hooks_temp_dir() -> Path:
    """Restituisce la directory temporanea degli hook runtime."""
    return get_hooks_temp_dir_common(create=False)


def _extract_cid_from_hook_name(fname: str) -> str:
    """Estrae il conversation_id dai nomi file probe, fastguard o integrity."""
    cid = ""
    if fname.startswith("probe_") and fname.endswith(".jsonl"):
        cid = fname[len("probe_") : -len(".jsonl")].strip()
    elif fname.startswith("fastguard_") and fname.endswith(".json"):
        cid = fname[len("fastguard_") : -len(".json")].strip()
    elif fname.endswith("_integrity.json"):
        cid = fname[: -len("_integrity.json")].strip()
    return "" if not cid or cid == "default" or cid.startswith("default_") else cid


def _iter_regular_hook_entries(hooks_dir: Path) -> List[os.DirEntry[str]]:
    """Elenca in sicurezza i file regolari dentro hooks_dir."""
    try:
        with os.scandir(hooks_dir) as it:
            return [e for e in it if e.is_file(follow_symlinks=False)]
    except OSError:
        return []


def _entry_active_cid(entry: os.DirEntry[str], now: float, max_age_seconds: float) -> str:
    """Restituisce il CID valido se il file hook e' entro max_age_seconds (ignora synth scaduti)."""
    if not (cid := _extract_cid_from_hook_name(entry.name)):
        return ""
    try:
        age = now - entry.stat().st_mtime
    except OSError:
        return ""
    return cid if age <= max_age_seconds else ""


def _valid_env_cid(env_key: str) -> str:
    """Restituisce il CID dalla variabile ambiente indicata se valorizzato e non sentinel."""
    env_cid = os.environ.get(env_key, "").strip()
    return (
        env_cid if (env_cid and env_cid != "default" and not env_cid.startswith("default_")) else ""
    )


def infer_active_conversation_id(cls: Any, max_age_seconds: float = 60.0) -> str:
    """Deduce il CID da NK_CONVERSATION_ID, file hook attivi (fail-closed >=2) o
    ANTIGRAVITY_CONVERSATION_ID.
    """
    if nk_cid := _valid_env_cid("NK_CONVERSATION_ID"):
        return nk_cid
    hooks_dir = cls._get_hooks_temp_dir()
    entries = _iter_regular_hook_entries(hooks_dir) if hooks_dir.exists() else []
    if not entries:
        return _valid_env_cid("ANTIGRAVITY_CONVERSATION_ID")
    now = time.time()
    active_cids: set[str] = set()
    for entry in entries:
        if cid := _entry_active_cid(entry, now, max_age_seconds):
            active_cids.add(cid)
            if len(active_cids) >= 2:
                return ""
    return next(iter(active_cids)) if len(active_cids) == 1 else ""


def _brain_dir() -> Path:
    """Restituisce la directory brain dell'utente corrente."""
    return resolve_host_brain_dir()


def resolve_bound_transcript_path(self_obj: Any) -> Optional[Path]:
    """Risolve il percorso del transcript vincolato senza scansioni brain/* per st_mtime."""
    tp = self_obj.transcript_path or self_obj.explicit_transcript_path
    if tp is not None:
        return tp if tp.is_file() else None
    cid = str(getattr(self_obj, "conversation_id", "") or "").strip()
    if cid and not cid.startswith("default_"):
        cand_tp = _brain_dir() / cid / ".system_generated" / "logs" / HOST_TRANSCRIPT_FILENAME
        return cand_tp if cand_tp.is_file() else None
    return None


def _flatten_user_content(raw_val: Any) -> str:
    """Converte content/text utente da stringa o lista di parti in testo pulito."""
    if not isinstance(raw_val, list):
        return str(raw_val or "").strip()
    parts: List[str] = []
    for item in raw_val:
        if isinstance(item, str) and item.strip():
            parts.append(item.strip())
        elif isinstance(item, dict):
            txt = item.get("text") or item.get("content")
            if isinstance(txt, str) and txt.strip():
                parts.append(txt.strip())
    return "\n".join(parts).strip()


def _is_real_user_rec(rec: Dict[str, Any]) -> bool:
    """Verifica se un record JSONL rappresenta un messaggio utente reale."""
    rtype = str(rec.get("type") or "").upper()
    if rtype == "USER_INPUT":
        return True
    if rtype != "":
        return False
    src = str(rec.get("source") or "").upper()
    role = str(rec.get("role") or "").upper()
    return "USER" in src or "USER" in role


def extract_user_prompt_from_rec(rec: Dict[str, Any]) -> Optional[str]:
    """Estrae il contenuto utente reale da un dizionario JSONL rimuovendo wrapper Antigravity."""
    if not isinstance(rec, dict) or not _is_real_user_rec(rec):
        return None
    raw_val = rec.get("content") if rec.get("content") is not None else rec.get("text")
    if not (raw_content := _flatten_user_content(raw_val)):
        return None
    cleaned = strip_antigravity_envelope(raw_content).strip()
    if not cleaned or cleaned.lstrip().startswith(HOST_COMPACTION_PREFIXES):
        return None
    return cleaned


def extract_user_prompt_from_line(line_bytes: bytes) -> Optional[str]:
    """Estrae il contenuto utente reale rimuovendo eventuali wrapper XML Antigravity."""
    if not (line_s := line_bytes.strip()).startswith(b"{"):
        return None
    try:
        rec = json.loads(line_s.decode("utf-8", errors="replace"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
        return None
    return extract_user_prompt_from_rec(rec)


def _get_cached_user_prompt(
    cached: Optional[Dict[str, Any]], tp: Path, t_mtime: float, t_size: int
) -> Tuple[bool, Optional[str]]:
    """Verifica cache prompt valida su path, mtime e size restituendo (hit, prompt)."""
    if (
        cached is not None
        and cached.get("last_transcript_path") == str(tp)
        and float(cached.get("transcript_mtime", -1.0)) == t_mtime
        and int(cached.get("transcript_size", -1)) == t_size
        and "cached_latest_user_prompt" in cached
    ):
        cp = cached.get("cached_latest_user_prompt")
        return True, (str(cp) if isinstance(cp, str) else None)
    return False, None


def _scan_open_transcript_tail(
    self_obj: Any, bf: Any, t_size: int, chunk_size: int
) -> Optional[str]:
    """Scansiona a ritroso il file binario aperto fino al primo USER_INPUT valido."""
    offset, carry = t_size, b""
    while offset > 0:
        read_len = min(chunk_size, offset)
        offset -= read_len
        bf.seek(offset)
        lines = (bf.read(read_len) + carry).splitlines()
        carry, scan_lines = (lines[0], lines[1:]) if (offset > 0 and lines) else (b"", lines)
        for raw_ln in reversed(scan_lines):
            if (found := self_obj._extract_user_prompt_from_line(raw_ln)) is not None:
                return found
    return self_obj._extract_user_prompt_from_line(carry) if carry else None


def detect_latest_user_prompt(
    self_obj: Any, cached: Optional[Dict[str, Any]] = None
) -> Optional[str]:
    """Estrae il prompt esplicito o l'ultimo USER_INPUT verificando prima stat e cache (BOOT-01)."""
    if self_obj.explicit_prompt is not None:
        stripped = strip_antigravity_envelope(str(self_obj.explicit_prompt)).strip()
        self_obj._last_detected_user_prompt = stripped or None
        return self_obj._last_detected_user_prompt
    if (tp := self_obj._resolve_bound_transcript_path()) is None:
        self_obj._last_detected_user_prompt = None
        return None
    try:
        t_stat = tp.stat()
        t_mtime, t_size = t_stat.st_mtime, t_stat.st_size
    except OSError:
        self_obj._last_detected_user_prompt = None
        return None
    if getattr(self_obj, "_prompt_scanned_tp", None) == (str(tp), t_mtime, t_size):
        return self_obj._last_detected_user_prompt
    hit, cached_val = _get_cached_user_prompt(cached, tp, t_mtime, t_size)
    if hit:
        self_obj._last_detected_user_prompt = cached_val
        return cached_val
    if t_size <= 0:
        self_obj._last_detected_user_prompt = None
        return None
    chunk_size = int(_get_facade_attr("BINARY_CHUNK_SIZE", BINARY_CHUNK_SIZE))
    try:
        with open(tp, "rb") as bf:
            found = _scan_open_transcript_tail(self_obj, bf, t_size, chunk_size)
    except (OSError, ValueError):
        found = None
    self_obj._last_detected_user_prompt = found
    return found


def _is_verified_onboarding_prompt(user_prompt: str, triggers: Any) -> bool:
    """Verifica trigger onboarding esatti (ALL_ONBOARDING_TRIGGERS + STT nkab esatto), mai
    sottostringhe.
    """
    if not user_prompt or any(tok in user_prompt for tok in _ONBOARDING_META_BLOCKERS):
        return False
    norm_p = " ".join(re.sub(r"[^\w\s]|_", " ", user_prompt.lower().strip()).split())
    if not norm_p:
        return False
    allowed = set(triggers) | set(ALL_ONBOARDING_TRIGGERS) | set(_EXACT_STT_NKAB_TRIGGERS)
    return norm_p in allowed


def resolve_onboarding_and_gate_mode(
    self_obj: Any, cached: Optional[Dict[str, Any]] = None
) -> tuple[str, str]:
    """Emette ONBOARDING_BYPASS_VERIFIED solo su vero trigger utente verificato (BOOT-01)."""
    if self_obj._resolved_gate_tuple is not None:
        return self_obj._resolved_gate_tuple
    default_mode = os.environ.get("NK_META_PROMPT_GATE_MODE", "CONFIRM").strip().upper()
    if default_mode not in ("CONFIRM", "ECHO", "OFF"):
        default_mode = "CONFIRM"
    triggers = _get_facade_attr("ONBOARDING_TRIGGERS", ONBOARDING_TRIGGERS)
    user_prompt = self_obj._detect_latest_user_prompt(cached=cached)
    if user_prompt is not None and _is_verified_onboarding_prompt(user_prompt, triggers):
        res = ("ONBOARDING_BYPASS_VERIFIED", "BYPASSED")
        self_obj._resolved_gate_tuple = res
        return res
    res = ("NONE", default_mode)
    self_obj._resolved_gate_tuple = res
    return res


def verify_meta_prompt_gate_state(
    self_obj: Any, cached: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Verifica lo stato del cancello universale Meta-Prompt sincronizzato con l'onboarding."""
    _ob_status, mode = self_obj._resolve_onboarding_and_gate_mode(cached=cached)
    enabled = mode not in ("OFF", "BYPASSED")
    return {
        "passed": True,
        "enabled": enabled,
        "mode": mode,
        "details": f"Universal Meta-Prompt Gate active ({mode}).",
    }


__all__ = [
    "ALL_ONBOARDING_TRIGGERS",
    "BINARY_CHUNK_SIZE",
    "FAST_CACHE_TTL_SECONDS",
    "HUB_ROOT",
    "MAX_EXACT_COUNT_BYTES",
    "NKContextSentry",
    "ONBOARDING_ALIASES",
    "ONBOARDING_TRIGGERS",
    "STATE_CACHE_TTL_SECONDS",
    "SUPPORTED_MODEL_PROFILES",
    "TAIL_READ_BYTES_LIMIT",
    "TRANSCRIPT_MAX_AGE_SECONDS",
    "count_lines_binary_64kb",
    "count_post_compaction_binary",
    "detect_latest_user_prompt",
    "extract_user_prompt_from_line",
    "extract_user_prompt_from_rec",
    "get_canonical_repo_batch_mutex_name",
    "get_hooks_temp_dir",
    "has_compaction_candidate_bytes",
    "infer_active_conversation_id",
    "is_compaction_line_bytes",
    "is_subagent_transcript_head",
    "reconfigure_streams",
    "resolve_bound_transcript_path",
    "resolve_facade_attr",
    "resolve_onboarding_and_gate_mode",
    "verify_meta_prompt_gate_state",
]
