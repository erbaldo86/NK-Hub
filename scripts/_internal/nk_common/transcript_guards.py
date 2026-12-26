# -*- coding: utf-8 -*-
# [ROLE]: Transcript TV-03/TV-08 guards, compaction/subagent probes, and GT-14 two-tier envelope.
"""Guardie TV-03/TV-08 transcript, utility I/O transcript e Two-Tier GT-14 Envelope."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Union

from _internal.nk_common.host_adapter import HOST_COMPACTION_PREFIXES
from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.nvme_storage_guards import repo_wal_bucket_hash

SPOOF_SOURCES: FrozenSet[str] = frozenset(
    ("USER", "USER_EXPLICIT", "MODEL", "ASSISTANT", "TOOL", "GENERIC")
)
SPOOF_TYPES: FrozenSet[str] = frozenset(
    ("USER_INPUT", "PLANNER_RESPONSE", "TOOL_RESULT", "TOOL_OUTPUT", "GENERIC")
)
SPOOF_ROLES: FrozenSet[str] = frozenset(("user", "model", "assistant", "tool"))

_UNTRUSTED_COMPACTION_SOURCES: FrozenSet[str] = SPOOF_SOURCES | frozenset(
    ("USER_INPUT", "TOOL_RESULT", "TOOL_OUTPUT", "SYSTEM_SDK", "PLANNER_RESPONSE")
)
_UNTRUSTED_COMPACTION_TYPES: FrozenSet[str] = SPOOF_TYPES | frozenset(
    ("MODEL_RESPONSE", "TOOL_RESPONSE", "USER_MESSAGE")
)
_COMPACTION_TYPES: FrozenSet[str] = frozenset(
    ("CHECKPOINT", "COMPACTION", "CONTEXT_COMPACTION", "CONTEXT_SUMMARY")
)
_COMPACTION_ALLOWED_TYPES: FrozenSet[str] = frozenset(
    ("", "SYSTEM_MESSAGE", "COMPACTION", "CHECKPOINT", "CONTEXT_COMPACTION", "CONTEXT_SUMMARY")
)
_NESTED_TOKEN_KEYS = (
    "usage",
    "token_usage",
    "usageMetadata",
    "usagemetadata",
    "usage_metadata",
    "message",
    "metadata",
    "context_window",
)
_FALLBACK_TOKEN_KEYS = ("actual_context_tokens", "context_tokens", "prompt_tokens", "total_tokens")
_SAFE_CID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SENDER_TOKEN_RE = re.compile(r"(?:^|[\s\]])sender=([^\s,;\]<>\"']+)")
_USER_REQUEST_RE = re.compile(
    r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL | re.IGNORECASE
)
_METADATA_BLOCKS_RE = re.compile(
    r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|EPHEMERAL_MESSAGE|SYSTEM_MESSAGE)\b[^>]*>.*?</\1>",
    re.DOTALL | re.IGNORECASE,
)
_COMPACTION_PREFIXES = HOST_COMPACTION_PREFIXES

DEFAULT_GT14_MAX_TOKENS: int = 300
DEFAULT_GT14_PACK_MAX_BYTES: int = 4096
_SNIPPET_CHAR_CAP: int = 256
_PASS_STATUSES = ("PASS", "CONVERGED_OPTIMAL", "CERTIFIED_PASS", "STATIC_PASS")


_NON_STEP_TYPES = frozenset(
    {
        "GENERIC",
        "SYSTEM_MESSAGE",
        "TOOL_CALL",
        "TOOL_RESULT",
        "TOOL_OUTPUT",
        "TOOL_RESPONSE",
        "THOUGHT",
        "PROGRESS",
        "HEARTBEAT",
        "METADATA",
        "CHECKPOINT",
        "COMPACTION",
        "CONTEXT_COMPACTION",
        "CONTEXT_SUMMARY",
    }
)
_NON_STEP_SOURCES = frozenset({"SYSTEM", "SYSTEM_SDK", "HOOK", "TOOL"})
_LOGICAL_STEP_TYPES = frozenset(
    {"PLANNER_RESPONSE", "USER_INPUT", "MODEL_RESPONSE", "USER_MESSAGE"}
)
_LOGICAL_STEP_ROLES = frozenset({"user", "assistant", "model"})
_LOGICAL_STEP_SOURCES = frozenset({"MODEL", "USER", "USER_EXPLICIT", "ASSISTANT"})
_FALLBACK_STEP_KEYS = (
    "input_tokens",
    "prompt_tokens",
    "promptTokenCount",
    "context_tokens",
    "actual_context_tokens",
    "usage",
    "token_usage",
    "usageMetadata",
    "usagemetadata",
    "usage_metadata",
    "content",
    "text",
    "tool_calls",
)


def is_logical_step_record(rec: Any) -> bool:
    """True solo per record di turno logico utente/modello escludendo GENERIC/SYSTEM/CHECKPOINT."""
    if not isinstance(rec, dict):
        return False
    typ = str(rec.get("type") or "").strip().upper()
    src = str(rec.get("source") or "").strip().upper()
    role = str(rec.get("role") or "").strip().lower()
    if typ in _NON_STEP_TYPES or (not typ and src in _NON_STEP_SOURCES):
        return False
    if typ in _LOGICAL_STEP_TYPES or role in _LOGICAL_STEP_ROLES:
        return True
    if not typ:
        return src in _LOGICAL_STEP_SOURCES or any(k in rec for k in _FALLBACK_STEP_KEYS)
    return False


def valid_token_int(val: Any) -> Optional[int]:
    """Convalida un conteggio token intero >= 0 rifiutando i booleani."""
    return val if (not isinstance(val, bool) and isinstance(val, int) and val >= 0) else None


def _first_valid_token(mapping: Dict[str, Any], keys: tuple[str, ...]) -> Optional[int]:
    for key in keys:
        if (val := valid_token_int(mapping.get(key))) is not None:
            return val
    return None


def _append_sub_usage(nested: Dict[str, Any], candidates: List[Dict[str, Any]]) -> None:
    for sub_key in ("usage", "token_usage", "usageMetadata", "usagemetadata", "usage_metadata"):
        if isinstance(sub_usage := nested.get(sub_key), dict):
            candidates.append(sub_usage)


def _collect_token_candidates(parsed: Dict[str, Any]) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = [parsed]
    for key in _NESTED_TOKEN_KEYS:
        if isinstance(nested := parsed.get(key), dict):
            candidates.append(nested)
            _append_sub_usage(nested, candidates)
    return candidates


def extract_actual_tokens_from_record(parsed: Dict[str, Any]) -> Optional[int]:
    """
    Estrae token prompt con max() su Gemini usageMetadata e somma su chiavi Anthropic/Antigravity.
    """
    if not isinstance(parsed, dict):
        return None
    candidates, saw_zero_pair = _collect_token_candidates(parsed), False
    for cand in candidates:
        gem_in = valid_token_int(cand.get("promptTokenCount"))
        gem_cache = valid_token_int(cand.get("cachedContentTokenCount"))
        if gem_in is not None or gem_cache is not None:
            if (gem_val := max(gem_in or 0, gem_cache or 0)) > 0:
                return gem_val
            saw_zero_pair = True
        in_tok = _first_valid_token(cand, ("input_tokens", "prompt_tokens"))
        cache_tok = _first_valid_token(cand, ("cache_read_tokens", "cache_read_input_tokens"))
        if in_tok is not None or cache_tok is not None:
            if (pair_sum := (in_tok or 0) + (cache_tok or 0)) > 0:
                return pair_sum
            saw_zero_pair = True
    for cand in candidates:
        for fb_key in _FALLBACK_TOKEN_KEYS:
            if (val := valid_token_int(cand.get(fb_key))) is not None and val > 0:
                return val
    return 0 if saw_zero_pair else None


def estimate_tokens(text: str) -> int:
    """Stima rapida dei token lessicali per una stringa di testo."""
    if not text:
        return 0
    words = re.findall(r"\w+|[^\w\s]", text, re.UNICODE)
    return max(1, math.ceil(len(words) * 1.15))


def _content_has_subagent_marker(content: str) -> bool:
    if "<subagent_reminder>" in content or "<swarm_worker>" in content:
        return True
    if "<SYSTEM_MESSAGE>" in content and ("sender=" in content or "[Message]" in content):
        return True
    return "[Message]" in content and "sender=" in content and "<env_capsule>" in content


def _record_has_subagent_markers(data: Dict[str, Any]) -> bool:
    """Verifica i marker TV-03 reali evitando falsi positivi sulla sola riga SYSTEM iniziale."""
    src, typ, role = (
        str(data.get("source") or "").strip().upper(),
        str(data.get("type") or "").strip().upper(),
        str(data.get("role") or "").strip().lower(),
    )
    if src in SPOOF_SOURCES or typ in SPOOF_TYPES or role in SPOOF_ROLES:
        return False
    raw_idx = data.get("step_index")
    step_idx = 1 if raw_idx is None else raw_idx
    if isinstance(step_idx, bool) or not isinstance(step_idx, int) or step_idx < 0:
        return False
    return _content_has_subagent_marker(str(data.get("content") or ""))


def _raw_head_has_subagent_markers(raw_text: str) -> bool:
    if '"source": "USER"' in raw_text or '"source":"USER"' in raw_text:
        return False
    return (
        ("<Agent System Instructions>" in raw_text and "<subagent_reminder>" in raw_text)
        or ("[Message]" in raw_text and "sender=" in raw_text and "<env_capsule>" in raw_text)
        or "<subagent_reminder>" in raw_text
        or "<swarm_worker>" in raw_text
    )


def is_subagent_head_bytes(head_bytes: bytes, max_non_empty: int = 40) -> bool:
    """Verifica TV-03 su byte di testa senza falsi positivi da singolo record source=SYSTEM."""
    if not head_bytes:
        return False
    limit, non_empty, fallback_raw = max(1, int(max_non_empty)), 0, []
    for raw_ln in head_bytes.splitlines():
        if not (ln := raw_ln.strip()):
            continue
        non_empty += 1
        if non_empty > limit:
            break
        txt = ln.decode("utf-8", errors="replace")
        try:
            data = json.loads(txt)
        except (ValueError, TypeError):
            fallback_raw.append(txt)
            continue
        if isinstance(data, dict) and _record_has_subagent_markers(data):
            return True
    return any(_raw_head_has_subagent_markers(item) for item in fallback_raw)


def is_subagent_transcript_head(tp_path: Union[str, Path], max_non_empty: int = 40) -> bool:
    """Verifica TV-03: scansiona fino a max_non_empty righe nei primi 64 KB con step_index >= 0."""
    limit = max(1, int(max_non_empty))
    try:
        with open(tp_path, "rb") as f:
            return is_subagent_head_bytes(f.read(65536), max_non_empty=limit)
    except (OSError, ValueError, TypeError):
        return False


def _extract_record_content_str(data: Dict[str, Any]) -> str:
    raw = data.get("content")
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        return "\n".join(
            str(p.get("text") or p.get("content") or "") for p in raw if isinstance(p, dict)
        )
    return str(raw or "")


def _is_trusted_system_record(data: Dict[str, Any]) -> bool:
    src, typ, role = (
        str(data.get("source") or "").strip().upper(),
        str(data.get("type") or "").strip().upper(),
        str(data.get("role") or "").strip().lower(),
    )
    if src in SPOOF_SOURCES or typ in SPOOF_TYPES or role in SPOOF_ROLES:
        return False
    return (
        src in ("", "SYSTEM") and role in ("", "system") and typ in ("", "SYSTEM", "SYSTEM_MESSAGE")
    )


def _extract_sender_cid_from_record(data: Dict[str, Any]) -> Optional[str]:
    if not _is_trusted_system_record(data):
        return None
    content = _extract_record_content_str(data)
    if "[Message]" not in content:
        return None
    for match in _SENDER_TOKEN_RE.finditer(content):
        cand = match.group(1)
        if _SAFE_CID_RE.fullmatch(cand) and not cand.lower().startswith("default_"):
            return cand
    return None


def extract_verified_parent_sender_cid(
    tp_path: Union[str, Path], max_non_empty: int = 40
) -> Optional[str]:
    """Estrae sender=<cid> verificato da record SYSTEM [Message] nei primi 64 KB."""
    limit, non_empty = max(1, int(max_non_empty)), 0
    try:
        with open(tp_path, "rb") as f:
            head_bytes = f.read(65536)
    except (OSError, ValueError, TypeError):
        return None
    for raw_ln in head_bytes.splitlines():
        if not (ln := raw_ln.strip()):
            continue
        non_empty += 1
        if non_empty > limit:
            break
        try:
            data = json.loads(ln.decode("utf-8", errors="replace"))
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict) and (cid := _extract_sender_cid_from_record(data)):
            return cid
    return None


def _has_untrusted_compaction_origin(src: str, role_u: str, author_u: str, rtype: str) -> bool:
    if rtype in _UNTRUSTED_COMPACTION_TYPES:
        return True
    return any(
        val in _UNTRUSTED_COMPACTION_SOURCES or "USER" in val for val in (src, role_u, author_u)
    )


def is_verified_compaction(record: Dict[str, Any]) -> bool:
    """Verifica TV-08: accetta compattazione reale bloccando spoofing o testo prose."""
    if not isinstance(record, dict):
        return False
    src, role_u = (
        str(record.get("source") or "").strip().upper(),
        str(record.get("role") or "").strip().upper(),
    )
    author_u, rtype = (
        str(record.get("author") or "").strip().upper(),
        str(record.get("type") or "").strip().upper(),
    )
    if _has_untrusted_compaction_origin(src, role_u, author_u, rtype):
        return False
    raw_c = record.get("content") or record.get("text") or ""
    if isinstance(raw_c, str) and "[Message]" in raw_c and "sender=" in raw_c:
        return False
    if (src and src not in ("SYSTEM",)) or rtype not in _COMPACTION_ALLOWED_TYPES:
        return False
    if record.get("compacted") is True or rtype in _COMPACTION_TYPES:
        return True
    return (
        isinstance(raw_c, str) and bool(raw_c) and raw_c.lstrip().startswith(_COMPACTION_PREFIXES)
    )


def has_compaction_candidate_bytes(raw_bytes: bytes) -> bool:
    """Pre-filtro binario rapido per individuare possibili record di compattazione."""
    if not raw_bytes:
        return False
    low = raw_bytes.lower()
    return (
        b"checkpoint" in low
        or b"compact" in low
        or b"context_summary" in low
        or b"resuming from a compaction" in low
    )


def strip_antigravity_envelope(text: str) -> str:
    """Estrae il testo reale utente rimuovendo i wrapper XML di sistema Antigravity."""
    if not text:
        return ""
    cleaned = _METADATA_BLOCKS_RE.sub("", str(text)).strip()
    low = cleaned.lower()
    if low.count("<user_request>") == 1 and low.count("</user_request>") == 1:
        if m_req := _USER_REQUEST_RE.fullmatch(cleaned):
            return m_req.group(1).strip()
    return cleaned


def normalize_prompt_for_hash(text: str) -> str:
    """Normalizza un prompt dopo stripping XML per calcolo hash deterministico."""
    return " ".join(strip_antigravity_envelope(text).split())


def read_transcript_tail_bytes(tp_path: Union[str, Path], max_bytes: int = 65536) -> bytes:
    """Legge gli ultimi max_bytes di un file transcript JSONL in modalita binaria."""
    path_obj = Path(tp_path)
    if not path_obj.is_file():
        return b""
    limit = max(1, int(max_bytes))
    try:
        with open(path_obj, "rb") as f:
            f.seek(0, os.SEEK_END)
            if (size := f.tell()) <= 0:
                return b""
            offset = max(0, size - limit)
            f.seek(offset, os.SEEK_SET)
            raw = f.read(limit)
            if offset > 0 and (nl_idx := raw.find(b"\n")) != -1:
                return raw[nl_idx + 1 :]
            return raw
    except OSError:
        return b""


def _extract_text_from_record_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            it if isinstance(it, str) else (it.get("text") or it.get("content"))
            for it in content
            if isinstance(it, (str, dict))
        ]
        return "\n".join(p for p in parts if isinstance(p, str) and p)
    if isinstance(content, dict):
        txt = content.get("text") or content.get("content")
        return txt if isinstance(txt, str) else ""
    return ""


def _extract_user_text_from_line(line: str) -> Optional[str]:
    try:
        rec = json.loads(line)
    except (ValueError, json.JSONDecodeError, TypeError):
        return None
    if not isinstance(rec, dict):
        return None
    is_user = (
        str(rec.get("type") or "").strip().upper() == "USER_INPUT"
        or str(rec.get("source") or "").strip().upper() in ("USER", "USER_EXPLICIT")
        or str(rec.get("role") or "").strip().lower() == "user"
    )
    if not is_user:
        return None
    raw_val = rec.get("content") if rec.get("content") is not None else rec.get("text")
    raw_text = _extract_text_from_record_content(raw_val)
    if not raw_text or raw_text.lstrip().startswith(_COMPACTION_PREFIXES):
        return None
    cleaned = strip_antigravity_envelope(raw_text)
    return cleaned if (cleaned and not cleaned.lstrip().startswith(_COMPACTION_PREFIXES)) else None


def extract_last_user_input(tp_path: Union[str, Path], max_bytes: int = 65536) -> Optional[str]:
    """Estrae l'ultimo prompt utente reale dalla coda binaria del transcript JSONL."""
    if not (tail := read_transcript_tail_bytes(tp_path, max_bytes=max_bytes)):
        return None
    for raw_line in reversed(tail.decode("utf-8", errors="replace").splitlines()):
        if (line := raw_line.strip()) and (
            cleaned := _extract_user_text_from_line(line)
        ) is not None:
            return cleaned
    return None


def wal_bucket_hash(workspace_root: Union[str, Path]) -> str:
    """Calcola l'hash univoco a 12 caratteri del bucket WAL tramite repo_wal_bucket_hash."""
    return repo_wal_bucket_hash(workspace_root)


def estimate_compact_tokens(payload: Dict[str, Any]) -> int:
    """Stima in modo deterministico i token del JSON compatto (1 token ~ 3.2 byte)."""
    return math.ceil(len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False)) / 3.2)


def default_gt14_diagnostics_dir() -> Path:
    """Restituisce la directory canonica %TEMP%/nk_diagnostics per i pack GT-14."""
    return Path(tempfile.gettempdir()) / "nk_diagnostics"


def default_gt14_pointer_uri(
    filename: str = "gt14_evidence_pack.json", diag_dir: Optional[Union[str, Path]] = None
) -> str:
    """Genera un pointer_uri canonico dentro %TEMP%/nk_diagnostics."""
    base = (
        Path(diag_dir).resolve()
        if diag_dir is not None
        else default_gt14_diagnostics_dir().resolve()
    )
    safe_name = Path(str(filename or "gt14_evidence_pack.json")).name or "gt14_evidence_pack.json"
    return (base / safe_name).as_uri()


def _derive_certification_tier(
    norm_status: str, hard_gate: int, explicit_tier: Optional[str]
) -> str:
    if explicit_tier and str(explicit_tier).strip():
        return str(explicit_tier).strip().upper()
    if norm_status in ("CERTIFIED_PASS", "STATIC_PASS", "UNMEASURED"):
        return norm_status
    return (
        "CERTIFIED_PASS"
        if (norm_status in ("PASS", "CONVERGED_OPTIMAL") and int(hard_gate) == 1)
        else "FAIL"
    )


def _trim_metrics_to_budget(payload: Dict[str, Any], max_tokens: int) -> None:
    metrics = payload.get("metrics")
    if not isinstance(metrics, dict):
        return
    for k in list(metrics.keys()):
        if estimate_compact_tokens(payload) <= max_tokens:
            return
        val = metrics[k]
        if isinstance(val, str) and len(val) > 48:
            metrics[k] = val[:45] + "..."
        elif isinstance(val, (list, dict)):
            metrics.pop(k, None)
            payload["metrics_truncated"] = True
    for k in list(metrics.keys()):
        if estimate_compact_tokens(payload) <= max_tokens:
            return
        metrics.pop(k, None)
        payload["metrics_truncated"] = True


def build_gt14_exec_digest(
    status: str,
    hard_gate: int,
    metrics: Dict[str, Any],
    top_findings: Sequence[str],
    pointer_uri: str = "",
    max_tokens: int = DEFAULT_GT14_MAX_TOKENS,
    certification_tier: Optional[str] = None,
) -> Dict[str, Any]:
    """Costruisce il Tier A gt14_exec_digest garantito <= max_tokens con pointer_uri."""
    norm_status = str(status or "FAIL").strip().upper()
    eff_uri = str(pointer_uri or "").strip() or default_gt14_pointer_uri()
    clean_all = [str(item).strip() for item in top_findings if str(item).strip()]
    findings = [item[:120] for item in clean_all[:3]]
    payload: Dict[str, Any] = {
        "envelope_tier": "gt14_exec_digest",
        "status": norm_status,
        "passed": norm_status in _PASS_STATUSES,
        "hard_gate": int(hard_gate),
        "certification_tier": _derive_certification_tier(
            norm_status, int(hard_gate), certification_tier
        ),
        "metrics": dict(metrics or {}),
        "top_findings": findings,
        "pointer_uri": eff_uri,
    }
    if len(clean_all) > 3:
        payload["findings_truncated"] = len(clean_all) - 3
    if estimate_compact_tokens(payload) <= max_tokens:
        return payload
    payload["top_findings"] = [f[:70] for f in findings]
    while estimate_compact_tokens(payload) > max_tokens and payload["top_findings"]:
        payload["top_findings"].pop()
        payload["findings_truncated"] = max(0, len(clean_all) - len(payload["top_findings"]))
    if estimate_compact_tokens(payload) > max_tokens:
        _trim_metrics_to_budget(payload, max_tokens)
    return payload


def _compact_sbfl_window(win: Any, char_cap: int) -> Dict[str, Any]:
    if not isinstance(win, dict):
        return {"snippet": str(win)[:char_cap]}
    out: Dict[str, Any] = {
        k: win[k] for k in ("file", "line", "symbol", "score", "suspiciousness") if k in win
    }
    raw_code = win.get("snippet", win.get("code", ""))
    if raw_code is not None and str(raw_code):
        out["snippet"] = str(raw_code)[:char_cap]
    return out


def _compact_taint_item(item: Any, char_cap: int = 200) -> Any:
    if isinstance(item, dict):
        return {
            str(k): (v[:char_cap] if isinstance(v, str) else v) for k, v in list(item.items())[:8]
        }
    return str(item)[:char_cap]


def _pack_utf8_len(pack: Dict[str, Any]) -> int:
    return len(json.dumps(pack, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def _shrink_gt14_evidence_pack(pack: Dict[str, Any], max_bytes: int) -> None:
    pack["truncated"] = True
    pack.pop("extra_evidence", None)
    for win in pack["sbfl_windows"]:
        if isinstance(win, dict) and isinstance(win.get("snippet"), str):
            win["snippet"] = win["snippet"][:120]
    while _pack_utf8_len(pack) > max_bytes and pack["sast_taint_diff"]:
        pack["sast_taint_diff"].pop()
    while _pack_utf8_len(pack) > max_bytes and pack["sbfl_windows"]:
        pack["sbfl_windows"].pop()
    if (
        _pack_utf8_len(pack) > max_bytes
        and isinstance(lock := pack.get("oracle_lock_state", {}), dict)
        and isinstance(lock.get("mismatches"), list)
    ):
        lock["mismatches"] = lock["mismatches"][:5]


def build_gt14_evidence_pack(
    sbfl_windows: Sequence[Any] = (),
    sast_taint_diff: Sequence[Any] = (),
    oracle_lock_state: Optional[Dict[str, Any]] = None,
    extra_evidence: Optional[Dict[str, Any]] = None,
    max_bytes: int = DEFAULT_GT14_PACK_MAX_BYTES,
) -> Dict[str, Any]:
    """Costruisce il Tier B gt14_evidence_pack.json garantito <= 4 KB (4096 byte)."""
    pack: Dict[str, Any] = {
        "envelope_tier": "gt14_evidence_pack",
        "sbfl_windows": [
            _compact_sbfl_window(w, _SNIPPET_CHAR_CAP) for w in list(sbfl_windows)[:3]
        ],
        "sast_taint_diff": [_compact_taint_item(it) for it in list(sast_taint_diff)[:10]],
        "oracle_lock_state": dict(oracle_lock_state or {}),
    }
    if extra_evidence:
        pack["extra_evidence"] = dict(extra_evidence)
    if _pack_utf8_len(pack) > max_bytes:
        _shrink_gt14_evidence_pack(pack, max_bytes)
    return pack


def write_gt14_two_tier_envelope(
    status: str,
    hard_gate: int,
    metrics: Dict[str, Any],
    top_findings: Sequence[str],
    *,
    sbfl_windows: Sequence[Any] = (),
    sast_taint_diff: Sequence[Any] = (),
    oracle_lock_state: Optional[Dict[str, Any]] = None,
    extra_evidence: Optional[Dict[str, Any]] = None,
    diag_dir: Optional[Union[str, Path]] = None,
    run_id: str = "",
    certification_tier: Optional[str] = None,
    max_digest_tokens: int = DEFAULT_GT14_MAX_TOKENS,
    max_pack_bytes: int = DEFAULT_GT14_PACK_MAX_BYTES,
) -> Dict[str, Any]:
    """Scrive atomicamente Tier B e Tier A in %TEMP%/nk_diagnostics e restituisce l'envelope."""
    out_dir = (
        Path(diag_dir).resolve()
        if diag_dir is not None
        else default_gt14_diagnostics_dir().resolve()
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    clean_id = "".join(ch for ch in str(run_id or "") if ch.isalnum() or ch in ("_", "-"))[:24]
    prefix = f"gt14_{clean_id}_" if clean_id else "gt14_"
    pack_path, digest_path = (
        out_dir / f"{prefix}evidence_pack.json",
        out_dir / f"{prefix}exec_digest.json",
    )
    pack = build_gt14_evidence_pack(
        sbfl_windows=sbfl_windows,
        sast_taint_diff=sast_taint_diff,
        oracle_lock_state=oracle_lock_state,
        extra_evidence=extra_evidence,
        max_bytes=max_pack_bytes,
    )
    ok_pack, err_pack = atomic_write_json(
        pack_path, pack, indent=None, separators=(",", ":"), ensure_ascii=False
    )
    if not ok_pack:
        raise OSError(err_pack or f"Impossibile scrivere {pack_path}")
    pointer_uri = pack_path.as_uri()
    digest = build_gt14_exec_digest(
        status=status,
        hard_gate=hard_gate,
        metrics=metrics,
        top_findings=top_findings,
        pointer_uri=pointer_uri,
        max_tokens=max_digest_tokens,
        certification_tier=certification_tier,
    )
    ok_dig, err_dig = atomic_write_json(
        digest_path, digest, indent=None, separators=(",", ":"), ensure_ascii=False
    )
    if not ok_dig:
        raise OSError(err_dig or f"Impossibile scrivere {digest_path}")
    return {
        "gt14_exec_digest": digest,
        "gt14_evidence_pack": pack,
        "pointer_uri": pointer_uri,
        "evidence_pack_path": str(pack_path),
        "exec_digest_path": str(digest_path),
        "evidence_pack_bytes": _pack_utf8_len(pack),
    }


__all__ = [
    "DEFAULT_GT14_MAX_TOKENS",
    "DEFAULT_GT14_PACK_MAX_BYTES",
    "SPOOF_ROLES",
    "SPOOF_SOURCES",
    "SPOOF_TYPES",
    "build_gt14_evidence_pack",
    "build_gt14_exec_digest",
    "default_gt14_diagnostics_dir",
    "default_gt14_pointer_uri",
    "estimate_compact_tokens",
    "estimate_tokens",
    "extract_actual_tokens_from_record",
    "extract_last_user_input",
    "extract_verified_parent_sender_cid",
    "has_compaction_candidate_bytes",
    "is_logical_step_record",
    "is_subagent_head_bytes",
    "is_subagent_transcript_head",
    "is_verified_compaction",
    "normalize_prompt_for_hash",
    "read_transcript_tail_bytes",
    "strip_antigravity_envelope",
    "valid_token_int",
    "wal_bucket_hash",
    "write_gt14_two_tier_envelope",
]
