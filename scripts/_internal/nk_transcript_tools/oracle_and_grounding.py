# -*- coding: utf-8 -*-
"""Oracle lock, report-conflict, verify_report_grounding, STE100 e helper tool record per nk_transcript_tools."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common import HALLUCINATED_SCRIPT_DENYLIST, NK_LOCK_FILENAMES
from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.nvme_storage_guards import release_win32_mutex
from _internal.nk_common.oracle_lock import (
    acquire_lock_mutex_state, collect_extra_governance_tcb_hashes, compute_lf_sha256, has_oracle_sibling_scope,
    sha256_eol_matches,  # noqa: F401
    verify_oracle_lock_manifest, write_governance_lock_seal, write_oracle_lock_manifest,
)
from _internal.nk_common.paths import resolve_staging_dir, resolve_workspace_root, validate_lane_id

INTENT_BRIEF_ID_RE = re.compile(r"\bIB-\d{8}-[0-9A-Fa-f]{6,8}\b")
_GROUNDING_SCRIPT_PATH_RE = re.compile(r"scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?[a-zA-Z0-9_]+\.py)")
_GROUNDING_TABLE_SCRIPT_RE = re.compile(r"^\s*\|\s*(?:\d+\s*\|\s*)?`?(?:scripts[/\\]((?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?))?([a-zA-Z0-9_]+\.py)`?\s*\|")
_EXPLICIT_SCRIPT_NEGATION_RE = re.compile(r"\b(?:inesistent\w*|allucinat\w*|non\s+esist\w*|denylist\w*|vietat\w*|proibit\w*|non\s+usar\w*|mai\s+usar\w*)\b", re.IGNORECASE)
_PURE_TOOL_OUTPUT_HEADER_RE = re.compile(r"^\s*(?:Created At:\s+\d{4}-\d{2}-\d{2}T|(?:The\s+)?[Cc]ommand exited with code\s+-?\d+|Showing lines \d+-\d+ of \d+\b)")
_STE100_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_STE100_INLINE_SPAN_RE = re.compile(r"(`+)(?:(?!\1).)+?\1")
_STE100_EMPTY_BACKTICKS_RE = re.compile(r"`+")
_STE100_MD_LINK_URL_RE = re.compile(r"\[([^\]]+)\]\((?:[^()\s]|\([^()\s]*\))+\)")
_STE100_URL_RE = re.compile(r"(?:https?://|file:///|conversation://)\S+", re.IGNORECASE)
_STE100_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$|^\s*\|[\s:\-\|]+\|\s*$")
_STE100_HR_RE = re.compile(r"^\s*(?:-\s*-\s*-[-\s]*|\*\s*\*\s*\*[\*\s]*|_\s*_\s*_[_\s]*)$")
_STE100_LIST_PREFIX_RE = re.compile(r"^\s*(?:>+\s*)*(?:[-*+]\s+|\d+\.\s+|#{1,6}\s+)*")
_STE100_STRUCT_LINE_RE = re.compile(r"^\s*(?:[#>|]|[-*+]\s|\d+[.)]\s)")
_STE100_SPACED_DASH_ALL_RE = re.compile(r" [\u2014\u2013-] ")
_STE100_ABBREV_RE = re.compile(r"\b(es|fig|art|dott|prof|cap|sez|pag|ecc|vs|v|n|cfr)\.", re.IGNORECASE)
_STE100_IDENTIFIER_DOT_RE = re.compile(r"(?<=\w)\.(?=\w)")
_STE100_SENTENCE_SPLIT_RE = re.compile(r"[.!?]+")
_STE100_ALPHA_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]+")


def validate_intent_brief_id(text: str) -> Dict[str, Any]:
    """Valida ed estrae gli identificativi Intent Brief L0."""
    unique_ids = list(dict.fromkeys(INTENT_BRIEF_ID_RE.findall(text or "")))
    return {"valid": len(unique_ids) > 0, "count": len(unique_ids), "ids": unique_ids}


def clean_tool_path(val: Any) -> str:
    """Normalizza un argomento percorso o azione rimuovendo virgolette esterne."""
    if val is None:
        return ""
    s = str(val).strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            parsed = json.loads(s)
            if isinstance(parsed, str):
                s = parsed
        except (json.JSONDecodeError, TypeError, ValueError):
            s = s
    return s.strip().strip('"').strip("'").strip()


def clean_tool_str(val: Any) -> str:
    """Decodifica stringhe JSON doppiamente quotate preservando apici interni."""
    if val is None:
        return ""
    s = str(val).strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            parsed = json.loads(s)
            if isinstance(parsed, str):
                return parsed.strip()
        except (json.JSONDecodeError, TypeError, ValueError):
            return s[1:-1].strip()
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].strip()
    return s


def extract_tool_name(call: Dict[str, Any]) -> str:
    """Estrae il nome canonico del tool da un descrittore tool_call."""
    if not isinstance(call, dict):
        return ""
    return clean_tool_path(call.get("name") or call.get("toolName") or call.get("tool_name") or "")


def extract_tool_args(call: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae il dizionario degli argomenti da un descrittore tool_call."""
    if not isinstance(call, dict):
        return {}
    args = call.get("args")
    if args is None:
        args = call.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (json.JSONDecodeError, TypeError, ValueError):
            args = {}
    return args if isinstance(args, dict) else {}


def _extract_id_from_mapping(mapping: Dict[str, Any]) -> str:
    for key in ("tool_call_id", "call_id", "toolCallId", "id"):
        raw_val = mapping.get(key)
        if raw_val is not None and not isinstance(raw_val, bool):
            if cleaned := clean_tool_path(raw_val):
                return cleaned
    return ""


def _extract_call_id(item: Dict[str, Any]) -> str:
    """Estrae l'identificativo di correlazione da una tool_call o risultato."""
    if not isinstance(item, dict):
        return ""
    if top := _extract_id_from_mapping(item):
        return top
    for nested_key in ("tool_result", "result", "tool_response", "function_call"):
        if isinstance(nested := item.get(nested_key), dict) and (found := _extract_id_from_mapping(nested)):
            return found
    tr_list = item.get("tool_results")
    if isinstance(tr_list, list) and len(tr_list) == 1 and isinstance(tr_list[0], dict):
        return _extract_id_from_mapping(tr_list[0])
    return ""


def _pop_correlated_tool_call(pending_calls: List[Dict[str, Any]], tool_record: Dict[str, Any]) -> Dict[str, Any]:
    """Correla la chiamata tool tramite call_id con fallback FIFO sicuro."""
    if not pending_calls:
        return {}
    if rec_call_id := _extract_call_id(tool_record):
        for idx, cand in enumerate(pending_calls):
            if _extract_call_id(cand) == rec_call_id:
                return pending_calls.pop(idx)
    return pending_calls.pop(0)


def _classify_rec_type_or_src(rec_type: str, src: str) -> Optional[str]:
    if rec_type == "USER_INPUT" or "USER" in src or "USER" in rec_type:
        return "USER"
    if rec_type == "SYSTEM_MESSAGE" or src == "SYSTEM" or "SYSTEM_MESSAGE" in src:
        return "SYSTEM"
    if rec_type in ("GENERIC", "TOOL_RESULT", "TOOL_OUTPUT") or src in ("TOOL", "TOOL_RESULT", "TOOL_OUTPUT"):
        return "TOOL"
    return "MODEL" if rec_type == "PLANNER_RESPONSE" else None


def classify_transcript_record(rec: Dict[str, Any]) -> str:
    """Classifica un record transcript in USER, SYSTEM, MODEL o TOOL."""
    if not isinstance(rec, dict):
        return "OTHER"
    rec_type = str(rec.get("type") or "").strip().upper()
    src = str(rec.get("source") or rec.get("role") or "").strip().upper()
    if fixed := _classify_rec_type_or_src(rec_type, src):
        return fixed
    calls, content = rec.get("tool_calls"), str(rec.get("content") or "")
    if src in ("MODEL", "ASSISTANT"):
        return "TOOL" if (not calls and _PURE_TOOL_OUTPUT_HEADER_RE.search(content)) else "MODEL"
    return "TOOL" if (not calls and (rec.get("output") or rec.get("tool_output") or rec.get("tool_results"))) else "OTHER"


def is_user_turn_record(rec: Dict[str, Any]) -> bool:
    """Verifica se il record rappresenta un input esplicito dell'utente."""
    return classify_transcript_record(rec) == "USER"


def _strip_ste100_html_comments(raw_line: str, in_html_comment: bool) -> Tuple[str, bool]:
    """Rimuove commenti HTML inline o multilinea tracciando lo stato del blocco."""
    work_line = raw_line
    if in_html_comment:
        if (end_idx := work_line.find("-->")) == -1:
            return "", True
        work_line, in_html_comment = work_line[end_idx + 3 :], False
    work_line = re.sub(r"<!--.*?-->", " ", work_line)
    if (start_comment := work_line.find("<!--")) != -1:
        return work_line[:start_comment], True
    return work_line, in_html_comment


def _check_ste100_segment(
    seg: str, line_idx: int, max_sentence_words: int, dash_violation_on_line: bool,
) -> Tuple[List[str], int, bool]:
    """Valida un segmento di riga Markdown rispetto a trattini spaziati e lunghezza frasi."""
    seg_violations, checked = [], 0
    seg_body = _STE100_LIST_PREFIX_RE.sub("", seg)
    if not dash_violation_on_line and _STE100_SPACED_DASH_ALL_RE.search(seg_body):
        seg_violations.append(f"Riga {line_idx}: Rilevato inciso con trattino spaziato vietato da [RULE-STE100].")
        dash_violation_on_line = True
    clean_seg = _STE100_IDENTIFIER_DOT_RE.sub("", _STE100_ABBREV_RE.sub(r"\1", seg_body))
    for raw_sent in _STE100_SENTENCE_SPLIT_RE.split(clean_seg):
        sent_norm = raw_sent.replace("\u2014", " ").replace("\u2013", " ").replace("/", " ").strip()
        words = _STE100_ALPHA_WORD_RE.findall(sent_norm) if sent_norm else []
        if not words:
            continue
        checked += 1
        if len(words) > max_sentence_words:
            seg_violations.append(f"Riga {line_idx}: Frase troppo lunga ({len(words)} parole > {max_sentence_words}).")
    return seg_violations, checked, dash_violation_on_line


def _is_ste100_skippable_line(stripped_work: str) -> bool:
    """Restituisce True per righe non prosastiche escluse dal controllo STE100."""
    return (
        not stripped_work
        or stripped_work.startswith(("http://", "https://", "file:///", "conversation://"))
        or bool(_STE100_HR_RE.match(stripped_work))
        or ("--" in stripped_work and bool(_STE100_TABLE_SEP_RE.match(stripped_work)))
    )


def _advance_ste100_block_state(
    raw_line: str, stripped: str, state: Tuple[bool, bool, bool, str, int],
) -> Tuple[bool, Tuple[bool, bool, bool, str, int]]:
    """Aggiorna lo stato di blocchi frontmatter, code fence e yaml_metadata_card."""
    seen_first, in_fm, in_card, fence_ch, fence_len = state
    if not seen_first:
        if not stripped:
            return True, state
        seen_first = True
        if stripped == "---":
            return True, (seen_first, True, in_card, fence_ch, fence_len)
    elif in_fm:
        return True, (seen_first, stripped not in ("---", "..."), in_card, fence_ch, fence_len)
    if fence_ch:
        if re.match(rf"^\s*({re.escape(fence_ch)}{{{fence_len},}})\s*$", raw_line):
            return True, (seen_first, in_fm, in_card, "", 0)
        return True, (seen_first, in_fm, in_card, fence_ch, fence_len)
    if m_open := _STE100_FENCE_OPEN_RE.match(raw_line):
        return True, (seen_first, in_fm, in_card, m_open.group(1)[0], len(m_open.group(1)))
    if in_card or "<yaml_metadata_card>" in stripped:
        return True, (seen_first, in_fm, "</yaml_metadata_card>" not in stripped, fence_ch, fence_len)
    return False, (seen_first, in_fm, in_card, fence_ch, fence_len)


def _mask_ste100_text(raw_text: str) -> str:
    no_bt = _STE100_EMPTY_BACKTICKS_RE.sub("", _STE100_INLINE_SPAN_RE.sub("CODETOKEN", raw_text))
    return _STE100_URL_RE.sub("URLTOKEN", _STE100_MD_LINK_URL_RE.sub(r"\1", no_bt))


def _flush_ste100_paragraph(
    para_lines: List[str], para_start_line: int, max_sentence_words: int, violations: List[str],
) -> int:
    if not para_lines:
        return 0
    masked = _mask_ste100_text(" ".join(para_lines))
    seg_v, seg_chk, _ = _check_ste100_segment(masked, para_start_line, max_sentence_words, False)
    violations.extend(seg_v)
    para_lines.clear()
    return seg_chk


def _check_ste100_struct_line(
    masked: str, is_table: bool, line_idx: int, max_sentence_words: int, violations: List[str],
) -> int:
    checked = 0
    dash_seen = False
    for seg in (masked.split("|") if is_table else [masked]):
        if not seg.strip():
            continue
        seg_v, seg_chk, dash_seen = _check_ste100_segment(seg, line_idx, max_sentence_words, dash_seen)
        violations.extend(seg_v)
        checked += seg_chk
    return checked


def _process_ste100_work_line(
    work_line: str,
    line_idx: int,
    max_sentence_words: int,
    para_lines: List[str],
    para_start_line: int,
    violations: List[str],
) -> Tuple[int, int]:
    stripped_work = work_line.strip()
    if _is_ste100_skippable_line(stripped_work):
        return _flush_ste100_paragraph(para_lines, para_start_line, max_sentence_words, violations), para_start_line
    masked = _mask_ste100_text(work_line)
    is_table = "|" in masked and (stripped_work.startswith("|") or stripped_work.endswith("|"))
    if is_table or _STE100_STRUCT_LINE_RE.match(stripped_work):
        checked = _flush_ste100_paragraph(para_lines, para_start_line, max_sentence_words, violations)
        checked += _check_ste100_struct_line(masked, is_table, line_idx, max_sentence_words, violations)
        return checked, para_start_line
    next_start = line_idx if not para_lines else para_start_line
    para_lines.append(stripped_work)
    return 0, next_start


def verify_ste100_compliance(text: str, max_sentence_words: int = 25) -> Dict[str, Any]:
    """Valida in modo Code-Safe la conformita ASD-STE100 su Markdown anche su paragrafi multi-riga."""
    violations: List[str] = []
    checked_sentences, in_html_comment, block_state = 0, False, (False, False, False, "", 0)
    para_lines: List[str] = []
    para_start_line = 0
    for line_idx, raw_line in enumerate((text or "").splitlines(), start=1):
        skip_line, block_state = _advance_ste100_block_state(raw_line, raw_line.strip(), block_state)
        if skip_line:
            checked_sentences += _flush_ste100_paragraph(para_lines, para_start_line, max_sentence_words, violations)
            continue
        work_line, in_html_comment = _strip_ste100_html_comments(raw_line, in_html_comment)
        delta_checked, para_start_line = _process_ste100_work_line(
            work_line, line_idx, max_sentence_words, para_lines, para_start_line, violations
        )
        checked_sentences += delta_checked
    checked_sentences += _flush_ste100_paragraph(para_lines, para_start_line, max_sentence_words, violations)
    return {"passed": not violations, "violations_count": len(violations), "violations": violations, "checked_sentences": checked_sentences}


def _expand_path_guard(raw_p: Path | str) -> Path:
    return Path(os.path.expandvars(str(raw_p)))


def _normalize_exclude_set(exclude_paths: Optional[Set[Path]]) -> Set[Path]:
    return {p.resolve() for p in exclude_paths} if exclude_paths else set()


def _is_ignored_oracle_file(file_p: Path, ignored_suffixes: Set[str], ignored_names: Set[str], exclude_set: Set[Path]) -> bool:
    if is_reparse_entry(file_p) or file_p.suffix.lower() in ignored_suffixes or file_p.name in ignored_names:
        return True
    return bool(exclude_set and file_p.resolve() in exclude_set)


def _collect_safe_dir_hashes(base_dir: Path, pattern: str, prefix: str, skip_fn: Any, files_map: Dict[str, str]) -> None:
    if not base_dir.is_dir() or is_reparse_entry(base_dir):
        return
    for entry_f in sorted(base_dir.rglob(pattern)):
        if not skip_fn(entry_f, base_dir):
            files_map[f"{prefix}{entry_f.relative_to(base_dir).as_posix()}"] = compute_lf_sha256(entry_f)


def _hash_target_files(target: Path, exclude_paths: Optional[Set[Path]] = None) -> Dict[str, str]:
    raw_target = _expand_path_guard(target)
    if is_reparse_entry(raw_target):
        return {}
    resolved = raw_target.resolve()
    if resolved.is_file():
        return {resolved.name: compute_lf_sha256(resolved)}
    ignored_parts = {"__pycache__", ".pytest_cache", ".git", ".staging", ".wal"}
    ignored_suffixes = {".zip", ".tmp", ".bak"}
    ignored_names = {*NK_LOCK_FILENAMES, ".bootstrap_fast_cache.json", ".fast_stat_cache.json", ".session_state.json", "session_anchor.jsonl"}
    exclude_set = _normalize_exclude_set(exclude_paths)

    def _skip_entry(file_p: Path, base_p: Path) -> bool:
        if not file_p.is_file() or _is_ignored_oracle_file(file_p, ignored_suffixes, ignored_names, exclude_set) or any(pt in ignored_parts for pt in file_p.parts):
            return True
        try:
            rel_parts = file_p.relative_to(base_p).parts
        except ValueError:
            return True
        return bool((resolved / "NK_Hub").is_dir() and rel_parts and rel_parts[0] == ".agents")

    files_map: Dict[str, str] = {}
    if resolved.is_dir():
        _collect_safe_dir_hashes(resolved, "*", "", _skip_entry, files_map)
        if resolved.name == "scripts" and has_oracle_sibling_scope(resolved.parent):
            files_map.update(collect_extra_governance_tcb_hashes(resolved.parent))
    return files_map


def _run_seal_local_gov_lock(resolved_target: Path, lock_file: Path, current_map: Dict[str, str]) -> Tuple[Dict[str, Any], int]:
    if lock_file.name.lower() != "governance_lock.json":
        return {"status": "ERROR", "passed": False, "error": "seal-local richiede governance_lock.json"}, 1
    ver = verify_oracle_lock_manifest(lock_file, resolved_target, current_map=current_map, require_hmac=False)
    if not ver.get("passed"):
        return {**ver, "hmac_status": "FAILED", "seal_verified": False}, 1
    repo_root = lock_file.resolve().parent.parent if lock_file.parent.name == "nk_tracking" else resolved_target.parent
    seal_res = write_governance_lock_seal(repo_root, lock_file)
    if not seal_res.get("passed"):
        return {**seal_res, "hmac_status": "FAILED", "seal_verified": False}, 1
    return {**seal_res, "hmac_status": "VERIFIED", "seal_verified": True}, 0


def _run_oracle_lock_unlocked(action: str, target: Path, resolved_target: Path, lock_file: Path, *, manifest_only: bool = False) -> Tuple[Dict[str, Any], int]:
    current_map = _hash_target_files(resolved_target, exclude_paths={lock_file.resolve()})
    if not current_map:
        return {"status": "ERROR", "passed": False, "error": f"Empty or missing target: {target}"}, 1
    if action == "seal-local":
        return _run_seal_local_gov_lock(resolved_target, lock_file, current_map)
    if action in ("create", "freeze"):
        sign_gov = (lock_file.name.lower() == "governance_lock.json") and not manifest_only
        res = write_oracle_lock_manifest(lock_file, resolved_target, current_map, sign_hmac=sign_gov)
        return res, (0 if res.get("passed") else 1)
    req_hmac: Optional[bool] = False if manifest_only else (True if lock_file.name.lower() == "governance_lock.json" else None)
    res = verify_oracle_lock_manifest(lock_file, resolved_target, current_map=current_map, require_hmac=req_hmac)
    return res, (0 if res.get("passed") else 1)


def handle_oracle_lock(action: str, target: Path, lock_file: Path, *, manifest_only: bool = False) -> Tuple[Dict[str, Any], int]:
    """Esegue freeze/create/verify/seal-local di oracle/governance_lock verificando reparse e mutex."""
    raw_target, raw_lock = _expand_path_guard(target), _expand_path_guard(lock_file)
    if is_reparse_entry(raw_target) or is_reparse_entry(raw_lock):
        return {"status": "ERROR", "passed": False, "error": "Refusing symlink/reparse oracle lock path."}, 1
    resolved_target, resolved_lock = raw_target.resolve(), raw_lock.resolve()
    mutex_handle, acquired, lock_err = acquire_lock_mutex_state(resolved_target)
    if not acquired:
        return {"status": "ERROR", "passed": False, "error": f"mutex_acquire_failed:{lock_err or 'timeout'}"}, 1
    try:
        return _run_oracle_lock_unlocked(action, target, resolved_target, resolved_lock, manifest_only=manifest_only)
    finally:
        release_win32_mutex(mutex_handle)


def _resolve_conflict_output_path(base_root: Path, output: Optional[Path], lane_id: Optional[str]) -> Tuple[Path, Optional[str]]:
    norm_lane = validate_lane_id(lane_id) if (lane_id is not None and str(lane_id).strip()) else None
    if output:
        return Path(output).resolve(), norm_lane
    if norm_lane is not None:
        return base_root / "nk_tracking" / "epistemic_conflicts" / f"lane_{norm_lane}.json", norm_lane
    return base_root / "nk_tracking" / "epistemic_conflict_report.json", None


def handle_report_conflict(
    root: Optional[Path] = None, test_a: str = "", test_b: str = "",
    reason: str = "", output: Optional[Path] = None, *, lane_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], int]:
    """Genera report HALT_EPISTEMIC_CONFLICT isolato per lane o percorso legacy."""
    base_root = Path(root).resolve() if root else Path(".").resolve()
    out_path, norm_lane = _resolve_conflict_output_path(base_root, output, lane_id)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload: Dict[str, Any] = {
        "status": "HALT_EPISTEMIC_CONFLICT", "passed": True, "test_a": test_a, "test_b": test_b,
        "reason": reason or "Epistemic conflict detected between locked oracle tests or requirements.",
        "report_path": out_path.as_posix(),
    }
    if norm_lane is not None:
        payload["lane_id"] = norm_lane
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload, 0


def _is_explicitly_negated_script_mention(line: str, match_start: int, match_end: int, script_name: str) -> bool:
    prefix_window = line[max(0, match_start - 55) : match_start]
    if re.search(r"\b(?:python3?|py|esegui\w*|lancia\w*|invoca\w*|chiama\w*)\s+[`\"']?(?:scripts[/\\](?:(?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?)?)?$", prefix_window, re.IGNORECASE):
        return False
    if _EXPLICIT_SCRIPT_NEGATION_RE.search(line[max(0, match_start - 60) : min(len(line), match_end + 60)]):
        return True
    esc_name = re.escape(script_name)
    targeted_status_re = re.compile(
        rf"(?:(?:script|modulo|file)\s+(?:rimoss\w*|bloccat\w*)[^.;,\n]{{0,25}}{esc_name})"
        rf"|(?:(?:rimoss\w*|bloccat\w*)\s+[`\"']?(?:scripts[/\\](?:(?:_internal[/\\](?:[a-zA-Z0-9_]+[/\\])*|schemas[/\\])?)?)?{esc_name})"
        rf"|(?:{esc_name}[`\"']?\s*(?:\([^)]*(?:rimoss|bloccat|inesistent|allucinat|denylist)[^)]*\)|(?:\s+e\s+|\s+è\s+|\s+stato\s+)(?:rimoss|bloccat)))",
        re.IGNORECASE,
    )
    return bool(targeted_status_re.search(line))


def _resolve_grounding_paths(root_dir: Path, mpath: Path, lane_id: Optional[str] = None) -> Tuple[List[Path], List[Path]]:
    """Restituisce (index_candidates, script_dirs) rispettando l'eventuale --lane-id."""
    stg_dir, norm_lane = resolve_staging_dir(root_dir, lane_id=lane_id) if (lane_id is not None and str(lane_id).strip()) else ((root_dir / ".staging").resolve(), None)
    index_candidates = [stg_dir / "nk_tracking" / "internal_integrity_index.json", root_dir / "nk_tracking" / "internal_integrity_index.json"]
    if mpath.parent.name == "nk_genome":
        index_candidates.append(mpath.parent.parent / "nk_tracking" / "internal_integrity_index.json")
    script_dirs = [root_dir / "scripts", stg_dir / "scripts"] if norm_lane is not None else [root_dir / "scripts", root_dir / ".staging" / "scripts"]
    return index_candidates, script_dirs


def _register_grounding_script_key(
    raw_key: str, valid_basenames: Set[str], valid_rel_paths: Set[str]
) -> None:
    norm_k = re.sub(r"^(?:\./)+", "", str(raw_key).strip().replace("\\", "/")).lstrip("/")
    if not norm_k.endswith(".py"):
        return
    valid_basenames.add(Path(norm_k).name)
    if norm_k.startswith("scripts/"):
        valid_rel_paths.add(norm_k)
    elif norm_k.startswith(("_internal/", "schemas/")) or "/" not in norm_k:
        valid_rel_paths.add(f"scripts/{norm_k}")


def _register_grounding_manifest(
    mpath: Path, valid_basenames: Set[str], valid_rel_paths: Set[str]
) -> None:
    if not mpath.is_file():
        return
    try:
        data = json.loads(mpath.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(data, dict):
        return
    scripts_idx = data.get("scripts_index")
    if not isinstance(scripts_idx, dict):
        return
    for key in scripts_idx.keys():
        _register_grounding_script_key(key, valid_basenames, valid_rel_paths)


def _register_grounding_index_section(
    sect: Any, valid_basenames: Set[str], valid_rel_paths: Set[str]
) -> None:
    if isinstance(sect, dict):
        for key in sect.keys():
            _register_grounding_script_key(key, valid_basenames, valid_rel_paths)
    elif isinstance(sect, list):
        for item in sect:
            if isinstance(item, str):
                _register_grounding_script_key(item, valid_basenames, valid_rel_paths)


def _register_grounding_index_file(
    idx_path: Path, valid_basenames: Set[str], valid_rel_paths: Set[str]
) -> None:
    if not idx_path.is_file():
        return
    try:
        idata = json.loads(idx_path.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(idata, dict):
        return
    for sect_k in ("files", "scripts_index", "internal_index", "modules"):
        _register_grounding_index_section(idata.get(sect_k), valid_basenames, valid_rel_paths)
    for key in idata.keys():
        _register_grounding_script_key(key, valid_basenames, valid_rel_paths)


def _register_grounding_script_dir(
    sdir: Path, valid_basenames: Set[str], valid_rel_paths: Set[str]
) -> None:
    if not sdir.is_dir():
        return
    for p in sdir.rglob("*.py"):
        if "__pycache__" not in p.parts:
            valid_basenames.add(p.name)
            valid_rel_paths.add(f"scripts/{p.relative_to(sdir).as_posix()}")


def _collect_grounding_valid_scripts(root_dir: Path, mpath: Path, lane_id: Optional[str] = None) -> Tuple[Set[str], Set[str]]:
    valid_basenames: Set[str] = set()
    valid_rel_paths: Set[str] = set()
    _register_grounding_manifest(mpath, valid_basenames, valid_rel_paths)
    index_candidates, script_dirs = _resolve_grounding_paths(root_dir, mpath, lane_id=lane_id)
    for idx_path in index_candidates:
        _register_grounding_index_file(idx_path, valid_basenames, valid_rel_paths)
    for sdir in script_dirs:
        _register_grounding_script_dir(sdir, valid_basenames, valid_rel_paths)
    return valid_basenames, valid_rel_paths


def _resolve_grounding_root_and_manifest(base_root: Path, manifest_path: Optional[Path], lane_id: Optional[str]) -> Tuple[Path, Path]:
    if manifest_path:
        mpath = Path(manifest_path).resolve()
        return (mpath.parent.parent if mpath.parent.name == "nk_genome" else base_root), mpath
    if lane_id is not None and str(lane_id).strip():
        stg_dir, _ = resolve_staging_dir(base_root, lane_id=lane_id)
        lane_man = stg_dir / "nk_genome" / "nk_registry_manifest.json"
        return base_root, (lane_man if lane_man.is_file() else (base_root / "nk_genome" / "nk_registry_manifest.json"))
    return base_root, base_root / "nk_genome" / "nk_registry_manifest.json"


def _add_unique_ref(referenced: List[Tuple[str, bool]], seen_refs: set[Tuple[str, bool]], ref_key: Tuple[str, bool]) -> None:
    if ref_key not in seen_refs:
        seen_refs.add(ref_key)
        referenced.append(ref_key)


def _collect_grounding_path_refs(
    line: str, valid_rel_paths: set[str], denylist_set: set[str],
    referenced: List[Tuple[str, bool]], seen_refs: set[Tuple[str, bool]],
) -> None:
    for m in _GROUNDING_SCRIPT_PATH_RE.finditer(line):
        rel_part = m.group(1).replace("\\", "/")
        sc_name, has_subdir = Path(rel_part).name, "/" in rel_part
        is_miss = sc_name.lower() in denylist_set or f"scripts/{rel_part}" not in valid_rel_paths
        if not (is_miss and _is_explicitly_negated_script_mention(line, m.start(), m.end(), sc_name)):
            _add_unique_ref(referenced, seen_refs, (f"scripts/{rel_part}" if has_subdir else sc_name, has_subdir))


def _collect_grounding_table_refs(
    line: str, valid_basenames: set[str], valid_rel_paths: set[str], denylist_set: set[str],
    referenced: List[Tuple[str, bool]], seen_refs: set[Tuple[str, bool]],
) -> None:
    for m in _GROUNDING_TABLE_SCRIPT_RE.finditer(line):
        sub_prefix, sc_name, has_sp = (m.group(1) or "").replace("\\", "/"), m.group(2), m.group(1) is not None
        if has_sp:
            is_miss = sc_name.lower() in denylist_set or f"scripts/{sub_prefix}{sc_name}" not in valid_rel_paths
        else:
            is_miss = sc_name.lower() in denylist_set or sc_name not in valid_basenames
        if not (is_miss and _is_explicitly_negated_script_mention(line, m.start(), m.end(), sc_name)):
            label = f"scripts/{sub_prefix}{sc_name}" if (has_sp and sub_prefix) else sc_name
            _add_unique_ref(referenced, seen_refs, (label, has_sp))


def _collect_grounding_denylist_refs(
    line: str, referenced: List[Tuple[str, bool]], seen_refs: set[Tuple[str, bool]],
) -> None:
    for h_sc in HALLUCINATED_SCRIPT_DENYLIST:
        for m_h in re.finditer(rf"\b{re.escape(h_sc)}\b", line, re.IGNORECASE):
            if not _is_explicitly_negated_script_mention(line, m_h.start(), m_h.end(), h_sc):
                _add_unique_ref(referenced, seen_refs, (h_sc, False))


def _collect_grounding_refs_from_line(
    line: str, valid_basenames: set[str], valid_rel_paths: set[str], denylist_set: set[str],
    referenced: List[Tuple[str, bool]], seen_refs: set[Tuple[str, bool]],
) -> None:
    _collect_grounding_path_refs(line, valid_rel_paths, denylist_set, referenced, seen_refs)
    _collect_grounding_table_refs(line, valid_basenames, valid_rel_paths, denylist_set, referenced, seen_refs)
    _collect_grounding_denylist_refs(line, referenced, seen_refs)


def _classify_grounding_refs(
    referenced: List[Tuple[str, bool]],
    valid_basenames: Set[str],
    valid_rel_paths: Set[str],
    denylist_set: Set[str],
) -> Tuple[List[str], List[str]]:
    verified: List[str] = []
    hallucinated: List[str] = []
    for ref_label, check_rel in sorted(referenced, key=lambda item: item[0]):
        if Path(ref_label).name.lower() in denylist_set:
            hallucinated.append(ref_label)
            continue
        if check_rel:
            norm_rel = ref_label if ref_label.startswith("scripts/") else f"scripts/{ref_label}"
            is_valid = norm_rel in valid_rel_paths
        else:
            is_valid = ref_label in valid_basenames
        (verified if is_valid else hallucinated).append(ref_label)
    return verified, hallucinated


def verify_report_grounding(
    report_path: Path, manifest_path: Optional[Path] = None, *, lane_id: Optional[str] = None,
) -> Dict[str, Any]:
    rpath = Path(report_path).resolve()
    if not rpath.is_file():
        return {"passed": False, "status": "MISSING_REPORT", "report": str(rpath), "verified_scripts": [], "hallucinated_scripts": [], "intent_brief_ids": [], "exit_code": 1}
    root_dir, mpath = _resolve_grounding_root_and_manifest(Path(resolve_workspace_root(__file__)).resolve(), manifest_path, lane_id)
    valid_basenames, valid_rel_paths = _collect_grounding_valid_scripts(root_dir, mpath, lane_id=lane_id)
    denylist_set = {s.lower() for s in HALLUCINATED_SCRIPT_DENYLIST}
    content = rpath.read_text(encoding="utf-8", errors="replace")
    ib_info, referenced, seen_refs = validate_intent_brief_id(content), [], set()
    for line in content.splitlines():
        _collect_grounding_refs_from_line(line, valid_basenames, valid_rel_paths, denylist_set, referenced, seen_refs)
    verified, hallucinated = _classify_grounding_refs(referenced, valid_basenames, valid_rel_paths, denylist_set)
    passed = len(hallucinated) == 0
    return {"passed": passed, "status": "GROUNDED" if passed else "HALLUCINATED_SCRIPTS_DETECTED", "report": str(rpath), "verified_scripts": verified, "hallucinated_scripts": hallucinated, "intent_brief_ids": ib_info["ids"], "exit_code": 0 if passed else 1}
