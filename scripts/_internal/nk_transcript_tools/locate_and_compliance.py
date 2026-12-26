# -*- coding: utf-8 -*-
# [ROLE]: Transcript discovery, JSONL record loader, event parser, and compliance analyzer.
"""Discovery, caricamento record, parser eventi e analisi compliance per nk_transcript_tools."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.nk_common.host_adapter import (
    HOST_TRANSCRIPT_FILENAME,
    HOST_TRANSCRIPT_FULL_FILENAME,
    resolve_host_brain_dir,
)
from _internal.nk_common.transcript_guards import is_subagent_transcript_head
from _internal.nk_transcript_tools.oracle_and_grounding import (
    INTENT_BRIEF_ID_RE,
    _pop_correlated_tool_call,
    classify_transcript_record,
    clean_tool_path,
    clean_tool_str,
    extract_tool_args,
    extract_tool_name,
    verify_ste100_compliance,
)

_DIRECT_TOOLS = (
    "run_command",
    "replace_file_content",
    "write_to_file",
    "write_file",
    "edit_file",
    "notebook_edit",
)
DIRECT_TOOLS = _DIRECT_TOOLS
_DELEGATION_TOOLS = ("invoke_subagent", "define_subagent", "send_message", "swarm", "post_message")
DELEGATION_TOOLS = _DELEGATION_TOOLS
_WRITE_BURST_TOOLS = ("write_file", "write_to_file", "edit_file")
WRITE_BURST_TOOLS = _WRITE_BURST_TOOLS
_READ_FILE_TOOLS = ("view_file", "read_file")
READ_FILE_TOOLS = _READ_FILE_TOOLS
_FILE_WRITE_TOOLS = (
    "write_to_file",
    "write_file",
    "replace_file_content",
    "edit_file",
    "notebook_edit",
)
_L0_VISIBLE_MARKERS = ("livello 0", "meta-prompt", "specchio concettuale", "requisiti tracciabili")
_SAFE_WRITE_MARKERS = (
    ".staging/",
    "/.staging/",
    "nk_genome/",
    "nk_tracking/",
    "scratch/",
    "appdata/local/temp",
    "/temp/",
    "brain/",
)
_READONLY_CMD_MARKERS = (
    "pytest",
    "rsi_convergence_engine.py",
    "ast_guard_validator.py",
    "nk_session_bootstrap.py",
    "dast_sandbox_runner.py",
    "compliance",
    "evidence",
    "oracle-lock verify",
    "oracle-lock",
    "--verify",
    "win32_2pc_engine.py",
)
_WRITE_CMD_RE = re.compile(
    r"(\bset-content\b|\bout-file\b|\badd-content\b|\bcopy-item\b|\bmove-item\b|\bnew-item\b|\bremove-item\b|--promote-staging|>>|(?<![-\w])>(?![>=]))",
    re.IGNORECASE,
)
_SCRIPT_RE = re.compile(r"([a-zA-Z0-9_]+\.py)\b")
_READ_FILE_OUTPUT_HEADER_RE = re.compile(
    r"(?:^|\n)(?:Showing lines \d+-\d+ of \d+\b|Partial read \(lines \d+-\d+ of \d+\)\.)"
)
_ONLINE_TARGET_RE = re.compile(r"(?:^|[\s\"'=/(])nk\s+proget/+online(?:$|[\s\"'/,;)\]])")
_LOCALE_TARGET_RE = re.compile(r"(?:^|[\s\"'=/(])nk\s+proget/+locale(?:/|$|[\s\"',;)\]])")
_ONLINE_FORCE_TOOLS = ("win32_2pc_engine", "external_project_scaffolder", "--scaffold-external")
_ONLINE_GIT_MUTATE_RE = re.compile(r"\bgit\s+(?:add|commit|push|reset|checkout|clean)\b")


@dataclass
class _ComplianceAcc:
    """Stato accumulato durante l'analisi compliance di un transcript."""

    max_streak: int = 0
    cur_streak: int = 0
    delegations: int = 0
    ext_writes: int = 0
    polling_list_calls: int = 0
    oversized_swarm_messages: int = 0
    silent_l0_ask_question_calls: int = 0
    visible_l0_ask_question_calls: int = 0
    blind_read_errors: int = 0
    write_burst_steps: int = 0
    turn_has_visible_l0: bool = False
    prev_was_poll: bool = False
    scripts_seen: List[str] = field(default_factory=list)
    intent_briefs_seen: List[str] = field(default_factory=list)
    last_model_text: str = ""


def _get_runtime_temp_markers() -> Tuple[str, ...]:
    """Restituisce i prefissi delle directory temporanee risolti a runtime."""
    import tempfile

    markers: List[str] = []
    for raw_v in (
        os.environ.get("TEMP", "").strip(),
        os.environ.get("TMP", "").strip(),
        os.environ.get("NK_HOOKS_TEMP_DIR", "").strip(),
        tempfile.gettempdir(),
    ):
        if raw_v:
            norm_v = Path(raw_v).resolve().as_posix().lower().rstrip("/")
            if norm_v:
                markers.append(norm_v + "/")
    return tuple(dict.fromkeys(markers))


def _has_missing_path_error(rec_status: str, rec_txt: str) -> bool:
    """Rileva errori reali di file mancante."""
    if (rec_status or "").strip().upper() == "ERROR":
        return True
    if _READ_FILE_OUTPUT_HEADER_RE.search(rec_txt) or "File Path: `file:///" in rec_txt:
        return False
    low = (rec_txt or "").lower()
    return any(
        tok in low
        for tok in (
            "getfileattributesex",
            "cannot find the path specified",
            "filenotfounderror",
            "path does not exist",
            "no such file or directory",
            "file does not exist",
        )
    )


def _default_brain_dir() -> Path:
    return resolve_host_brain_dir()


def is_subagent_transcript_file(transcript_path: Path) -> bool:
    """Verifica se un file transcript.jsonl appartiene a un sub-agente."""
    return is_subagent_transcript_head(transcript_path)


def _scan_brain_entry_candidate(
    entry: os.DirEntry[str],
    dir_cutoff: float,
    now: float,
    max_age_seconds: Optional[float],
) -> Optional[Tuple[float, Path]]:
    """Valuta una directory brain per estrarre un eventuale transcript.jsonl valido."""
    if dir_cutoff > 0.0:
        try:
            dst = entry.stat(follow_symlinks=False)
            if max(getattr(dst, "st_ctime", 0.0), dst.st_mtime) < dir_cutoff:
                return None
        except OSError:
            pass
    cand_str = os.path.join(entry.path, ".system_generated", "logs", HOST_TRANSCRIPT_FILENAME)
    try:
        mtime = os.stat(cand_str).st_mtime
    except OSError:
        return None
    if max_age_seconds is not None and (now - mtime) > max_age_seconds:
        return None
    return (mtime, Path(cand_str))


def discover_active_main_transcript(
    brain_dir: Optional[Path] = None, max_age_seconds: Optional[float] = None
) -> Optional[Path]:
    """Individua il transcript attivo dell'agente principale escludendo i sub-agenti."""
    base = Path(brain_dir).resolve() if brain_dir else _default_brain_dir()
    if not base.exists():
        return None
    now = time.time()
    try:
        entries = [e for e in os.scandir(base) if e.is_dir(follow_symlinks=False)]
    except OSError:
        return None
    dir_cutoff = (
        (now - max(float(max_age_seconds) * 48.0, 86400.0))
        if (max_age_seconds is not None and len(entries) > 25)
        else 0.0
    )
    candidates = [
        cand
        for entry in entries
        if (cand := _scan_brain_entry_candidate(entry, dir_cutoff, now, max_age_seconds))
        is not None
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    for _, cand in candidates:
        if not is_subagent_transcript_file(cand):
            return cand
    return candidates[0][1]


def count_transcript_steps(transcript_path: Path) -> Tuple[int, int, int]:
    """Conta (valid_json_steps, non_empty_lines, total_raw_chars)."""
    steps = non_empty = total_chars = 0
    if not transcript_path or not transcript_path.is_file():
        return 0, 0, 0
    with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            total_chars += len(raw_line)
            if not (stripped := raw_line.strip()):
                continue
            non_empty += 1
            try:
                if isinstance(json.loads(stripped), dict):
                    steps += 1
            except (ValueError, TypeError):
                continue
    return steps, non_empty, total_chars


def _read_indexed_transcript_records(transcript_path: Path) -> List[Tuple[int, Dict[str, Any]]]:
    """Legge le righe JSON dict valide con il relativo numero di riga originale."""
    indexed_records: List[Tuple[int, Dict[str, Any]]] = []
    with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
        for file_line_no, raw in enumerate(f):
            if not (stripped := raw.strip()):
                continue
            try:
                rec = json.loads(stripped)
            except (ValueError, TypeError):
                continue
            if isinstance(rec, dict):
                indexed_records.append((file_line_no, rec))
    return indexed_records


def _parse_json_dict_line(raw_line: str) -> Optional[Dict[str, Any]]:
    try:
        parsed = json.loads(raw_line)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _collect_truncation_targets(
    target_slice: List[Tuple[int, Dict[str, Any]]],
) -> Tuple[Dict[int, int], Dict[Any, int]]:
    needed_by_line, needed_by_step = {}, {}
    for slice_pos, (file_line_no, rec) in enumerate(target_slice):
        if isinstance(trunc := rec.get("truncated_fields"), list) and len(trunc) > 0:
            needed_by_line[file_line_no] = slice_pos
            if "step_index" in rec:
                needed_by_step[rec["step_index"]] = slice_pos
    return needed_by_line, needed_by_step


def _try_hydrate_full_line(
    full_line_no: int,
    full_raw: str,
    target_slice: List[Tuple[int, Dict[str, Any]]],
    needed_by_line: Dict[int, int],
    needed_by_step: Dict[Any, int],
    hydrated: Set[int],
) -> None:
    if full_line_no in needed_by_line:
        s_pos = needed_by_line[full_line_no]
        full_rec = _parse_json_dict_line(full_raw)
        orig_step = target_slice[s_pos][1].get("step_index")
        if full_rec is not None and (orig_step is None or full_rec.get("step_index") == orig_step):
            target_slice[s_pos] = (full_line_no, full_rec)
            hydrated.add(s_pos)
        return
    if not needed_by_step or '"step_index"' not in full_raw:
        return
    full_rec = _parse_json_dict_line(full_raw)
    st_idx = full_rec.get("step_index") if full_rec is not None else None
    if full_rec is not None and st_idx in needed_by_step and needed_by_step[st_idx] not in hydrated:
        pos_s = needed_by_step[st_idx]
        target_slice[pos_s] = (full_line_no, full_rec)
        hydrated.add(pos_s)


def _hydrate_slice_from_full_file(
    full_cand: Path, target_slice: List[Tuple[int, Dict[str, Any]]]
) -> None:
    """Idrata i record troncati usando transcript_full.jsonl per riga o step_index."""
    needed_by_line, needed_by_step = _collect_truncation_targets(target_slice)
    if not needed_by_line or not full_cand.is_file():
        return
    max_needed_line, hydrated = max(needed_by_line.keys()), set()
    try:
        with open(full_cand, "r", encoding="utf-8", errors="replace") as ff:
            for full_line_no, full_raw in enumerate(ff):
                if len(hydrated) >= len(needed_by_line) and full_line_no > max_needed_line:
                    break
                _try_hydrate_full_line(
                    full_line_no, full_raw, target_slice, needed_by_line, needed_by_step, hydrated
                )
    except OSError as exc:
        _ = exc


def load_transcript_records(
    transcript_path: Path,
    only_after_last_turn: bool = False,
    hydrate_truncated: bool = True,
) -> List[Dict[str, Any]]:
    """Carica transcript.jsonl idratando le righe con truncated_fields."""
    if not transcript_path or not transcript_path.is_file():
        return []
    indexed_records = _read_indexed_transcript_records(transcript_path)
    if not indexed_records:
        return []
    target_slice = indexed_records
    if only_after_last_turn:
        last_boundary = max(
            (
                idx
                for idx, (_, rec) in enumerate(indexed_records)
                if classify_transcript_record(rec) in ("USER", "SYSTEM")
            ),
            default=-1,
        )
        if last_boundary >= 0:
            target_slice = indexed_records[last_boundary + 1 :]
    if hydrate_truncated and transcript_path.name == HOST_TRANSCRIPT_FILENAME:
        _hydrate_slice_from_full_file(
            transcript_path.parent / HOST_TRANSCRIPT_FULL_FILENAME, target_slice
        )
    return [rec for _, rec in target_slice]


def _extract_inline_tool_identity(
    calls: List[Dict[str, Any]],
) -> Tuple[Dict[str, Any], str, Dict[str, Any], str]:
    """Estrae il primo tool con nome valido da una lista tool_calls inline."""
    for call_item in calls:
        if cand_name := extract_tool_name(call_item):
            cand_args = extract_tool_args(call_item)
            cand_cmd = clean_tool_str(
                cand_args.get("CommandLine") or cand_args.get("command") or ""
            )
            return call_item, cand_name, cand_args, cand_cmd
    return {}, "", {}, ""


def _first_nonempty_text(*candidates: Any) -> str:
    """Restituisce la prima rappresentazione stringa non vuota tra i candidati."""
    for item in candidates:
        if item:
            return str(item)
    return ""


def _correlate_record_call(
    cat: str,
    calls: List[Dict[str, Any]],
    has_inline: bool,
    pending_tool_calls: List[Dict[str, Any]],
    rec: Dict[str, Any],
) -> Tuple[Dict[str, Any], str, Dict[str, Any], str]:
    """Correla un record TOOL o inline alle chiamate pendenti senza sovrascriverle."""
    if cat == "TOOL" and not calls:
        corr_call = _pop_correlated_tool_call(pending_tool_calls, rec)
        corr_args = extract_tool_args(corr_call)
        corr_cmd = clean_tool_str(
            _first_nonempty_text(corr_args.get("CommandLine"), corr_args.get("command"))
        )
        return corr_call, extract_tool_name(corr_call), corr_args, corr_cmd
    return _extract_inline_tool_identity(calls) if (has_inline and calls) else ({}, "", {}, "")


def _build_parsed_event(
    step_num: int,
    rec: Dict[str, Any],
    cat: str,
    calls: List[Dict[str, Any]],
    has_inline: bool,
    corr_tuple: Tuple[Dict[str, Any], str, Dict[str, Any], str],
) -> Dict[str, Any]:
    """Costruisce il dizionario evento normalizzato per un singolo record transcript."""
    corr_call, corr_tool, corr_args, corr_cmd = corr_tuple
    content = _first_nonempty_text(rec.get("content"), rec.get("output"))
    output_text = _first_nonempty_text(
        rec.get("output"), rec.get("tool_output"), rec.get("content")
    ) or json.dumps(rec, ensure_ascii=False)
    return {
        "step_num": step_num,
        "record": rec,
        "category": cat,
        "is_turn_boundary": cat in ("USER", "SYSTEM"),
        "calls": calls,
        "has_inline_tool_out": has_inline,
        "corr_call": corr_call,
        "corr_tool": corr_tool,
        "corr_args": corr_args,
        "corr_cmd": corr_cmd,
        "content": content,
        "output_text": output_text,
        "status": str(rec.get("status") or "").upper(),
    }


def parse_transcript_events(
    transcript_path: Path,
    only_after_last_turn: bool = False,
    hydrate_truncated: bool = True,
) -> List[Dict[str, Any]]:
    """Helper unificato: normalizza i record transcript correlando pending_tool_calls senza
    sovrascritture.
    """
    records = load_transcript_records(
        transcript_path,
        only_after_last_turn=only_after_last_turn,
        hydrate_truncated=hydrate_truncated,
    )
    events, pending_tool_calls = [], []
    for step_num, rec in enumerate(records, start=1):
        cat = classify_transcript_record(rec)
        if cat in ("USER", "SYSTEM"):
            pending_tool_calls.clear()
        raw_calls = rec.get("tool_calls")
        calls = [c for c in raw_calls if isinstance(c, dict)] if isinstance(raw_calls, list) else []
        has_inline = bool(
            _first_nonempty_text(rec.get("output"), rec.get("tool_output"), rec.get("tool_results"))
        )
        corr_tuple = _correlate_record_call(cat, calls, has_inline, pending_tool_calls, rec)
        if calls and not has_inline and cat != "TOOL":
            pending_tool_calls.extend(calls)
        events.append(_build_parsed_event(step_num, rec, cat, calls, has_inline, corr_tuple))
    return events


def locate_transcript(
    transcript_arg: Optional[str] = None,
    conversation_id: Optional[str] = None,
    brain_dir: Optional[Path] = None,
) -> Tuple[Dict[str, Any], int]:
    """Risolve il percorso del transcript privilegiando transcript.jsonl."""
    if transcript_arg:
        p = Path(transcript_arg).resolve()
        return (
            ({"status": "LOCATED", "passed": True, "transcript_path": p.as_posix()}, 0)
            if p.is_file()
            else (
                {"status": "UNMEASURED", "passed": False, "error": f"Transcript not found: {p}"},
                2,
            )
        )
    if conversation_id:
        base = Path(brain_dir).resolve() if brain_dir else _default_brain_dir()
        for rel in (
            f"{conversation_id}/.system_generated/logs/{HOST_TRANSCRIPT_FILENAME}",
            f"{conversation_id}/.system_generated/logs/{HOST_TRANSCRIPT_FULL_FILENAME}",
            f"{conversation_id}/{HOST_TRANSCRIPT_FILENAME}",
            f"{conversation_id}/{HOST_TRANSCRIPT_FULL_FILENAME}",
        ):
            if (cand := base / rel).is_file():
                return {
                    "status": "LOCATED",
                    "passed": True,
                    "transcript_path": cand.resolve().as_posix(),
                }, 0
        return {
            "status": "UNMEASURED",
            "passed": False,
            "error": f"No transcript for conversation_id={conversation_id}",
        }, 2
    return {
        "status": "UNMEASURED",
        "passed": False,
        "error": "Explicit --transcript or --conversation-id required (no st_mtime fallback).",
    }, 2


def _is_unstage_file_write_target(tf: str, safe_write_markers: Sequence[str]) -> bool:
    """Verifica se un target file viola .staging/ o punta al mirror NK Proget/Online."""
    return (
        True
        if _ONLINE_TARGET_RE.search(tf)
        else (bool(tf) and not any(m in tf for m in safe_write_markers))
    )


def _is_unstage_external_cmd_write(cmd: str) -> bool:
    """Rileva comandi CLI mutanti verso NK Proget/Online, Locale o NK_External_Projects."""
    cmd_low = cmd.replace("\\", "/").lower()
    if _ONLINE_TARGET_RE.search(cmd_low):
        if any(tok in cmd_low for tok in _ONLINE_FORCE_TOOLS) or _ONLINE_GIT_MUTATE_RE.search(
            cmd_low
        ):
            return True
        return not any(ro in cmd_low for ro in _READONLY_CMD_MARKERS) and bool(
            _WRITE_CMD_RE.search(cmd)
        )
    if (
        not ("nk_external_projects/" in cmd_low or bool(_LOCALE_TARGET_RE.search(cmd_low)))
        or ".staging" in cmd_low
    ):
        return False
    return not any(ro in cmd_low for ro in _READONLY_CMD_MARKERS) and bool(
        _WRITE_CMD_RE.search(cmd)
    )


def _inspect_record_blind_reads_and_bursts(
    rec: Dict[str, Any], calls: Sequence[Dict[str, Any]]
) -> Tuple[int, int]:
    """Calcola errori di lettura alla cieca inline e burst di scrittura."""
    rec_status = str(rec.get("status") or "").upper()
    rec_txt = str(rec.get("content") or rec.get("output") or "")
    has_missing_err = bool(
        rec.get("output") or rec.get("tool_output") or rec_status == "ERROR"
    ) and _has_missing_path_error(rec_status, rec_txt)
    read_calls = sum(1 for c in calls if extract_tool_name(c) in _READ_FILE_TOOLS)
    write_calls = sum(1 for c in calls if extract_tool_name(c) in _WRITE_BURST_TOOLS)
    return (1 if (has_missing_err and read_calls > 0) else 0), (1 if write_calls >= 4 else 0)


def _update_planner_model_text(acc: _ComplianceAcc, content: str, content_stripped: str) -> None:
    """Aggiorna ultimo testo modello, Intent Brief visti e flag L0 visibile."""
    acc.last_model_text = content
    for ib_match in INTENT_BRIEF_ID_RE.findall(content_stripped):
        if ib_match not in acc.intent_briefs_seen:
            acc.intent_briefs_seen.append(ib_match)
    if INTENT_BRIEF_ID_RE.search(content_stripped) or any(
        marker in content_stripped.lower() for marker in _L0_VISIBLE_MARKERS
    ):
        acc.turn_has_visible_l0 = True


def _record_poll_call(acc: _ComplianceAcc, tname: str, args: Dict[str, Any]) -> None:
    """Traccia chiamate consecutive di polling su sub-agenti o task."""
    act_val = clean_tool_path(args.get("Action") or args.get("action") or "").lower()
    is_poll_call = (tname == "manage_subagents" and act_val == "list") or (
        tname == "manage_task" and act_val == "status"
    )
    if is_poll_call:
        acc.polling_list_calls += int(acc.prev_was_poll)
        acc.prev_was_poll = True
    elif tname:
        acc.prev_was_poll = False


def _record_l0_and_swarm_call(
    acc: _ComplianceAcc,
    tname: str,
    args: Dict[str, Any],
    is_planner_step: bool,
    content_stripped: str,
) -> None:
    """Traccia ask_question L0 silenziosi/visibili e messaggi swarm oversize."""
    if tname == "ask_question" and is_planner_step:
        if len(content_stripped) == 0 and not acc.turn_has_visible_l0:
            acc.silent_l0_ask_question_calls += 1
        else:
            acc.visible_l0_ask_question_calls += 1
            acc.turn_has_visible_l0 = True
    if tname == "send_message":
        msg = clean_tool_str(
            args.get("Message") or args.get("message") or args.get("content") or ""
        )
        if len(msg) > 1800:
            acc.oversized_swarm_messages += 1


def _record_write_or_cmd_call(
    acc: _ComplianceAcc, tname: str, args: Dict[str, Any], safe_write_markers: Sequence[str]
) -> None:
    """Traccia scritture fuori staging e script invocati tramite run_command."""
    if tname in _FILE_WRITE_TOOLS:
        raw_target = (
            args.get("TargetFile")
            or args.get("Path")
            or args.get("AbsolutePath")
            or args.get("NotebookPath")
            or args.get("file")
            or ""
        )
        tf = clean_tool_path(raw_target).replace("\\", "/").lower()
        acc.ext_writes += int(_is_unstage_file_write_target(tf, safe_write_markers))
    elif tname == "run_command":
        cmd = clean_tool_str(args.get("CommandLine") or args.get("command") or "")
        for sm in _SCRIPT_RE.findall(cmd):
            if sm not in acc.scripts_seen:
                acc.scripts_seen.append(sm)
        acc.ext_writes += int(_is_unstage_external_cmd_write(cmd))


def _process_compliance_call(
    acc: _ComplianceAcc,
    call: Dict[str, Any],
    is_planner_step: bool,
    content_stripped: str,
    safe_write_markers: Sequence[str],
) -> Tuple[bool, int]:
    """Processa una singola tool_call restituendo (step_delegated, direct_delta)."""
    tname, args = extract_tool_name(call), extract_tool_args(call)
    _record_poll_call(acc, tname, args)
    _record_l0_and_swarm_call(acc, tname, args, is_planner_step, content_stripped)
    _record_write_or_cmd_call(acc, tname, args, safe_write_markers)
    if tname in _DELEGATION_TOOLS:
        acc.delegations += int(tname == "invoke_subagent")
        return True, 0
    return False, (1 if tname in _DIRECT_TOOLS else 0)


def _process_compliance_event(
    acc: _ComplianceAcc, ev: Dict[str, Any], safe_write_markers: Sequence[str]
) -> None:
    """Elabora un evento normalizzato aggiornando tutti i contatori di compliance."""
    cat, is_turn_boundary, content = ev["category"], ev["is_turn_boundary"], ev["content"]
    is_planner_step, content_stripped = (cat == "MODEL"), content.strip()
    if is_planner_step and content_stripped:
        _update_planner_model_text(acc, content, content_stripped)
    if is_turn_boundary:
        acc.prev_was_poll = acc.turn_has_visible_l0 = False
    calls = ev["calls"]
    if cat == "TOOL" and not calls:
        if ev["corr_tool"] in _READ_FILE_TOOLS and _has_missing_path_error(ev["status"], content):
            acc.blind_read_errors += 1
        return
    b_err, w_burst = _inspect_record_blind_reads_and_bursts(ev["record"], calls)
    acc.blind_read_errors += b_err
    acc.write_burst_steps += w_burst
    step_delegated, step_direct = False, 0
    for call in calls:
        c_del, c_dir = _process_compliance_call(
            acc, call, is_planner_step, content_stripped, safe_write_markers
        )
        step_delegated = step_delegated or c_del
        step_direct += c_dir
    if step_delegated or is_turn_boundary:
        acc.cur_streak = 0
    elif step_direct > 0:
        acc.cur_streak += step_direct
        acc.max_streak = max(acc.max_streak, acc.cur_streak)


def analyze_compliance(transcript_path: Path) -> Dict[str, Any]:
    """Analizza un transcript calcolando streak, burst, blind-read e metriche."""
    if not transcript_path.is_file():
        return {"passed": False, "error": f"Missing transcript: {transcript_path}"}
    events = parse_transcript_events(
        transcript_path, only_after_last_turn=False, hydrate_truncated=True
    )
    safe_write_markers = (*_SAFE_WRITE_MARKERS, *_get_runtime_temp_markers())
    acc = _ComplianceAcc()
    for ev in events:
        _process_compliance_event(acc, ev, safe_write_markers)
    ste_final = verify_ste100_compliance(acc.last_model_text, max_sentence_words=25)
    return {
        "passed": (
            acc.max_streak <= 12
            and acc.ext_writes == 0
            and acc.oversized_swarm_messages == 0
            and acc.polling_list_calls == 0
        ),
        "max_consecutive_direct_tools": acc.max_streak,
        "subagent_delegations": acc.delegations,
        "external_writes_outside_staging": acc.ext_writes,
        "polling_list_calls": acc.polling_list_calls,
        "oversized_swarm_messages": acc.oversized_swarm_messages,
        "silent_l0_ask_question_calls": acc.silent_l0_ask_question_calls,
        "visible_l0_ask_question_calls": acc.visible_l0_ask_question_calls,
        "blind_read_errors": acc.blind_read_errors,
        "write_burst_steps": acc.write_burst_steps,
        "nk_scripts_invoked": acc.scripts_seen,
        "intent_brief_ids": acc.intent_briefs_seen,
        "unverified_final_sentences_over_32_words": sum(
            1 for v in ste_final["violations"] if "Frase troppo lunga" in v
        ),
    }


__all__ = [
    "DELEGATION_TOOLS",
    "DIRECT_TOOLS",
    "READ_FILE_TOOLS",
    "WRITE_BURST_TOOLS",
    "_DELEGATION_TOOLS",
    "_DIRECT_TOOLS",
    "_READ_FILE_TOOLS",
    "_WRITE_BURST_TOOLS",
    "_get_runtime_temp_markers",
    "_has_missing_path_error",
    "_inspect_record_blind_reads_and_bursts",
    "analyze_compliance",
    "count_transcript_steps",
    "discover_active_main_transcript",
    "is_subagent_transcript_file",
    "load_transcript_records",
    "locate_transcript",
    "parse_transcript_events",
]
