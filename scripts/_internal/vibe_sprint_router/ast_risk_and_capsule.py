"""Analisi profondita AST, diff LOC, linter prompt, capsula Tier-1 e risoluzione prompt/transcript CLI."""

from __future__ import annotations

import ast
import json
import logging
import os
import re
import stat
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common import resolve_facade_attr
from _internal.nk_common.io import LANE_CONTAINER_DIRNAME, is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.paths import strip_staging_rel_parts
from _internal.nk_common.host_adapter import (
    HOST_COMPACTION_PREFIXES,
    HOST_TRANSCRIPT_FILENAME,
    HOST_TRANSCRIPT_FULL_FILENAME,
    resolve_host_brain_dir,
)
from _internal.vibe_sprint_router.constants_core import _USER_TRANSCRIPT_ROLES

_SAFE_BRAIN_CID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX_CAPSULE_BYTES = 262_144
_LOG = logging.getLogger(__name__)


def _has_reparse_within(base: Path, target: Path) -> bool:
    if base.is_symlink() or is_reparse_entry(base):
        return True
    try:
        rel_parts = target.relative_to(base).parts
    except ValueError:
        return target.is_symlink() or is_reparse_entry(target)
    cur = base
    for part in rel_parts:
        cur = cur / part
        if cur.is_symlink() or is_reparse_entry(cur):
            return True
    return False


def strip_antigravity_envelope(text: str) -> str:
    """Delega lazy a nk_common.transcript_guards.strip_antigravity_envelope."""
    from _internal.nk_common.transcript_guards import strip_antigravity_envelope as _impl
    return _impl(text)


def lint_nk_prompt(prompt_text: str, mode: str = "auto") -> Dict[str, Any]:
    """Delega lazy a prompt_linter.lint_nk_prompt."""
    from _internal.vibe_sprint_router.prompt_linter import lint_nk_prompt as _impl
    return _impl(prompt_text, mode=mode)


class _ASTDepthVisitor(ast.NodeVisitor):
    """Calcola la profondita massima di annidamento del flusso di controllo AST."""

    _CONTROL_NODES = (
        ast.FunctionDef,
        ast.AsyncFunctionDef,
        ast.ClassDef,
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.Try,
        ast.With,
        ast.AsyncWith,
        ast.Match,
    )

    def __init__(self) -> None:
        self.current_depth: int = 0
        self.max_depth: int = 0

    def generic_visit(self, node: ast.AST) -> None:
        is_branch = isinstance(node, self._CONTROL_NODES)
        if is_branch:
            self.current_depth += 1
            if self.current_depth > self.max_depth:
                self.max_depth = self.current_depth
        super().generic_visit(node)
        if is_branch:
            self.current_depth -= 1


def diff_changed_lines_impl(prod_lines: List[str], staged_lines: List[str]) -> int:
    """Conta le righe effettivamente modificate/aggiunte/rimosse tramite SequenceMatcher."""
    import difflib

    matcher = difflib.SequenceMatcher(None, prod_lines, staged_lines)
    changed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            changed += max(i2 - i1, j2 - j1)
    return changed


def _resolve_staged_and_prod_pair(
    file_arg: str, ws_resolved: Path, stg_resolved: Path
) -> Tuple[Optional[Path], Optional[Path], Optional[int]]:
    """Risolve (staged_p, prod_p, direct_loc_if_external) gestendo .staging/lanes/<id>/."""
    p = Path(file_arg)
    if any(part.rstrip(". ") == ".." for part in p.parts):
        return None, None, 0
    if not p.is_absolute():
        idx, rel_parts, raw_lane = strip_staging_rel_parts(p.parts)
        rel_path = Path(*rel_parts) if rel_parts else p
        eff_stg = (ws_resolved / ".staging" / LANE_CONTAINER_DIRNAME / raw_lane) if raw_lane else stg_resolved
        stg_cand, prod_cand = eff_stg / rel_path, ws_resolved / rel_path
        if _has_reparse_within(ws_resolved, stg_cand) or _has_reparse_within(ws_resolved, prod_cand):
            return None, None, 0
        try:
            if not prod_cand.resolve().is_relative_to(ws_resolved):
                return None, None, 0
        except OSError:
            return None, None, 0
        return stg_cand, prod_cand, None
    if p.is_symlink() or is_reparse_entry(p):
        return None, None, 0
    p_res = p.resolve()
    idx, rel_parts, _raw_lane = strip_staging_rel_parts(p_res.parts)
    if idx >= 0:
        prod_p = Path(*p_res.parts[:idx]).joinpath(*rel_parts) if rel_parts else None
        return p_res, prod_p, None
    try:
        rel_to_ws = p_res.relative_to(ws_resolved)
        return stg_resolved / rel_to_ws, p_res, None
    except ValueError:
        if p_res.exists() and p_res.is_file() and not is_reparse_entry(p_res):
            return None, None, len(p_res.read_text(encoding="utf-8", errors="replace").splitlines())
        return None, None, 0


def estimate_changed_loc_impl(
    self,
    files: Optional[List[str]] = None,
    changed_lines: Optional[int] = None,
) -> int:
    """Stima le righe modificate dal parametro changed_lines o dal diff in staging/lane."""
    if changed_lines is not None:
        return max(0, int(changed_lines))
    if not files:
        return 0
    total_loc = 0
    ws_resolved = self.workspace_root.resolve()
    stg_resolved = self.staging_dir.resolve()
    for file_arg in files:
        staged_p, prod_p, direct_loc = _resolve_staged_and_prod_pair(
            file_arg, ws_resolved, stg_resolved
        )
        if direct_loc is not None:
            total_loc += direct_loc
            continue
        if staged_p is not None and staged_p.exists() and staged_p.is_file():
            s_lines = staged_p.read_text(encoding="utf-8", errors="replace").splitlines()
            if prod_p is not None and prod_p.exists() and prod_p.is_file():
                p_lines = prod_p.read_text(encoding="utf-8", errors="replace").splitlines()
                total_loc += self._diff_changed_lines(p_lines, s_lines)
            else:
                total_loc += len(s_lines)
    return total_loc


def validate_generated_prompt_impl(
    self, file_or_text: str, mode: str = "auto"
) -> Dict[str, Any]:
    """Valida un prompt generato (da file o testo) contro gli anti-pattern AP-1..AP-13."""
    from _internal.vibe_sprint_router.prompt_linter import lint_nk_prompt

    raw_arg = (file_or_text or "").strip()
    text = raw_arg
    if raw_arg and len(raw_arg) < 512 and "\n" not in raw_arg and "\x00" not in raw_arg:
        cand = Path(raw_arg)
        ws_res = self.workspace_root.resolve()
        if not cand.is_absolute():
            cand = self.workspace_root / raw_arg
        try:
            if not _has_reparse_within(self.workspace_root, cand) and not cand.is_symlink() and not is_reparse_entry(cand):
                cand_res = cand.resolve()
                if cand_res.is_relative_to(ws_res) and cand_res.is_file():
                    with cand_res.open("rb") as fh:
                        raw_bytes = fh.read(_MAX_CAPSULE_BYTES + 1)
                    if len(raw_bytes) <= _MAX_CAPSULE_BYTES:
                        text = raw_bytes.decode("utf-8", errors="replace")
        except OSError as exc:
            _LOG.warning("validate_generated_prompt read skipped for %s: %s", raw_arg, exc)
    return lint_nk_prompt(text, mode=mode)


def compute_ast_risk_score_impl(
    self,
    source_code: str,
    filename: str = "snippet.py",
) -> Dict[str, Any]:
    """Calcola il punteggio di rischio AST (0.0 .. 1.0) e la profondita max_depth."""
    if not filename.lower().endswith(".py"):
        lines = [line.strip() for line in source_code.splitlines() if line.strip()]
        loc = len(lines)
        risk = min(1.0, round(loc / 300.0, 2))
        eligible = risk <= 0.5 and loc <= self.MODE_C_MAX_LOC
        recommended_mode = "mode_c" if eligible else ("mode_b" if loc <= 300 else "mode_a")
        return {
            "risk_score": risk,
            "mode_eligible": eligible,
            "fast_bypass_eligible": eligible,
            "native_subagent": "NK-Builder-Agent",
            "recommended_mode": recommended_mode,
            "max_depth": 0,
            "reason": f"Non-Python asset ({loc} LOC). Mode C eligible: {eligible}",
            "loc": loc,
        }

    try:
        tree = ast.parse(source_code, filename=filename)
    except SyntaxError as exc:
        return {
            "risk_score": 1.0,
            "mode_eligible": False,
            "fast_bypass_eligible": False,
            "native_subagent": "NK-Builder-Agent",
            "recommended_mode": "mode_a",
            "max_depth": 0,
            "reason": f"SyntaxError in code: {exc}",
            "loc": len(source_code.splitlines()),
        }

    class_count = 0
    func_count = 0
    import_count = 0
    loc = len(source_code.splitlines())

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            class_count += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            func_count += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            import_count += 1

    depth_visitor = _ASTDepthVisitor()
    depth_visitor.visit(tree)
    max_depth = depth_visitor.max_depth

    depth_penalty = min(0.25, max(0, max_depth - 2) * 0.05)
    risk = (
        min(0.35, (loc / 250.0) * 0.35)
        + min(0.25, class_count * 0.12)
        + min(0.15, import_count * 0.04)
        + min(0.10, func_count * 0.02)
        + depth_penalty
    )
    risk = round(min(1.0, risk), 2)
    eligible = risk <= 0.5 and loc <= self.MODE_C_MAX_LOC and max_depth <= 6

    if eligible:
        recommended_mode = "mode_c"
    elif risk <= 0.75 and loc <= 350:
        recommended_mode = "mode_b"
    else:
        recommended_mode = "mode_a"

    return {
        "risk_score": risk,
        "mode_eligible": eligible,
        "fast_bypass_eligible": eligible,
        "native_subagent": "NK-Builder-Agent",
        "recommended_mode": recommended_mode,
        "loc": loc,
        "classes": class_count,
        "functions": func_count,
        "imports": import_count,
        "max_depth": max_depth,
        "reason": (
            "Safe for Mode C Vibe-Sprint"
            if eligible
            else "Exceeds Mode C risk threshold (requires Mode A/B)"
        ),
    }


def generate_inline_micro_spec_impl(
    self,
    target_file: str,
    change_intent: str,
    risk_info: Dict[str, Any],
) -> str:
    """Sintetizza una micro-specifica inline inferiore a 150 token."""
    capsule = self.load_prewarmed_capsule()
    capsule_summary = str(capsule.get("capsule_text", "")).strip()
    if not capsule_summary and isinstance(capsule.get("lessons"), list):
        capsule_summary = " | ".join(
            str(item.get("lesson", ""))
            for item in capsule["lessons"][:3]
            if isinstance(item, dict) and item.get("lesson")
        ).strip()
    spec = [
        f"[NK-VIBE-SPRINT-SPEC | Target: {target_file}]",
        f"Intent: {change_intent.strip()}",
        f"Risk Score: {risk_info.get('risk_score', 0.0)} | LOC: {risk_info.get('loc', 0)} | Max Depth: {risk_info.get('max_depth', 0)}",
        "Mode: Mode C (Fast Staging -> AST Guard -> Zero-Mock Verification -> 2PC Commit)",
        "Safety Invariant: Zero-Mock / Real fixture adherence.",
    ]
    if capsule_summary:
        spec.append(f"Tier-1 Capsule: {capsule_summary[:240]}")
    return "\n".join(spec)


def _compact_capsule_data(data: Dict[str, Any], compact: bool) -> Dict[str, Any]:
    if not (compact and isinstance(data.get("domains"), dict)):
        return data
    compacted = dict(data)
    compacted_domains: Dict[str, Any] = {}
    for dom_k, dom_v in data["domains"].items():
        if isinstance(dom_v, dict) and int(dom_v.get("total_tokens", 0)) > 0:
            compacted_domains[dom_k] = {k: v for k, v in dom_v.items() if k != "context"}
    compacted["domains"] = compacted_domains
    return compacted


def load_prewarmed_capsule_impl(self, compact: bool = False) -> Dict[str, Any]:
    """Carica handoff_capsule.json (prioritario) con fallback legacy a tier1_active_capsule.json."""
    candidates = (
        (self.staging_dir, self.staging_dir / "nk_tracking" / "handoff" / "handoff_capsule.json"),
        (self.workspace_root, self.workspace_root / "nk_tracking" / "handoff" / "handoff_capsule.json"),
        (self.staging_dir, self.staging_dir / "nk_tracking" / "memory" / "tier1_active_capsule.json"),
        (self.workspace_root, self.workspace_root / "nk_tracking" / "memory" / "tier1_active_capsule.json"),
        (self.staging_dir, self.staging_dir / "nk_tracking" / "memory_3tier" / "tier1_active_capsule.json"),
        (self.workspace_root, self.workspace_root / "nk_tracking" / "memory_3tier" / "tier1_active_capsule.json"),
    )
    for base, cand in candidates:
        try:
            if _has_reparse_within(base, cand) or not cand.is_file():
                continue
            with cand.open("rb") as fh:
                raw = fh.read(_MAX_CAPSULE_BYTES + 1)
            if len(raw) > _MAX_CAPSULE_BYTES:
                _LOG.warning("Capsule exceeded %d byte cap: %s", _MAX_CAPSULE_BYTES, cand)
                continue
            data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
            if isinstance(data, dict):
                return _compact_capsule_data(data, compact)
        except (OSError, UnicodeDecodeError, ValueError, TypeError) as exc:
            _LOG.warning("Failed loading capsule %s: %s", cand, exc)
    return {
        "status": "EMPTY",
        "capsule_text": "",
        "token_count": 0,
        "token_cap": 350,
        "entries": [],
    }


def format_compact_env_capsule_impl(self) -> str:
    """Formatta un blocco <env_capsule> deduplicato sotto i 280 token."""
    cap = self.load_prewarmed_capsule(compact=True)
    lessons = cap.get("lessons", [])
    lines = [
        "<env_capsule>",
        f"Working Directory: {self.workspace_root.as_posix()}",
        "ZERO_BLIND_VIEW_FILE: Usa read_file solo su path verificati in repo_map.md o structural_tree.md.",
        "MAX_WRITE_BATCH: Massimo 2 file lunghi o <= 3500 token di output per singolo step.",
    ]
    if isinstance(lessons, list):
        for item in lessons[:4]:
            if isinstance(item, dict) and item.get("lesson"):
                lines.append(f"- {str(item['lesson'])[:180]}")
    lines.append("</env_capsule>")
    return "\n".join(lines)


def generate_env_capsule_impl(self) -> str:
    """Alias pubblico per formattare il blocco <env_capsule> anti-stallo."""
    return self.format_compact_env_capsule()


def _facade_attr(name: str, default: Any) -> Any:
    """Risolve un attributo facciata delegando a nk_common."""
    return resolve_facade_attr(
        ("vibe_sprint_router", "scripts.vibe_sprint_router"), name, default
    )


def _clean_user_text_candidate(raw_str: str) -> Optional[str]:
    """Normalizza un candidato testuale di transcript scartando gli envelope di contesto."""
    from _internal.nk_common.transcript_guards import strip_antigravity_envelope

    cleaned = strip_antigravity_envelope(raw_str.strip())
    if not cleaned or cleaned.startswith(HOST_COMPACTION_PREFIXES):
        return None
    return cleaned


def _extract_text_from_list_val(val: List[Any]) -> Optional[str]:
    """Estrae e concatena i segmenti testuali da un valore content di tipo lista."""
    parts: List[str] = []
    for item in val:
        if isinstance(item, str) and item.strip():
            parts.append(item.strip())
        elif isinstance(item, dict):
            t_val = item.get("text") or item.get("content") or item.get("user_input")
            if isinstance(t_val, str) and t_val.strip():
                parts.append(t_val.strip())
    return _clean_user_text_candidate("\n".join(parts)) if parts else None


def _extract_user_text_from_record(rec: Dict[str, Any]) -> Optional[str]:
    """Estrae il testo utente da un record JSONL di transcript se appartiene a USER_INPUT."""
    role_candidates = (
        rec.get("type"), rec.get("event_type"), rec.get("source"), rec.get("role"), rec.get("kind"),
    )
    is_user_rec = ("user_input" in rec) or any(
        str(rc).strip().lower() in _USER_TRANSCRIPT_ROLES for rc in role_candidates if rc
    )
    if not is_user_rec:
        return None
    for key in ("user_input", "content", "prompt", "text", "message", "input"):
        val = rec.get(key)
        if isinstance(val, str) and val.strip():
            if cleaned := _clean_user_text_candidate(val):
                return cleaned
        elif isinstance(val, list):
            if joined := _extract_text_from_list_val(val):
                return joined
    return None


def _collect_env_transcript_candidates() -> List[Path]:
    """Raccoglie eventuali path transcript espliciti dalle variabili ambiente."""
    cands: List[Path] = []
    for env_k in ("NK_TRANSCRIPT_PATH", "ANTIGRAVITY_TRANSCRIPT_PATH"):
        if env_v := os.environ.get(env_k, "").strip():
            ep = Path(env_v)
            if not ep.is_symlink() and not is_reparse_entry(ep):
                cands.append(ep)
    return cands


def _prefer_full_transcript(logs_dir: Path) -> Path:
    """Seleziona transcript_full.jsonl se file regolare non reparse, altrimenti transcript.jsonl."""
    full_tp = logs_dir / HOST_TRANSCRIPT_FULL_FILENAME
    try:
        st = os.lstat(full_tp)
        if not (getattr(st, "st_file_attributes", 0) & 0x400) and stat.S_ISREG(st.st_mode):
            return full_tp
    except OSError:
        pass
    return logs_dir / HOST_TRANSCRIPT_FILENAME


def _explicit_brain_tp_candidates(brain_dir: Path, explicit_cid: str) -> List[Path]:
    return [_prefer_full_transcript(brain_dir / explicit_cid / ".system_generated" / "logs")] if _SAFE_BRAIN_CID_RE.fullmatch(explicit_cid) else []


def _collect_brain_transcript_candidates(
    brain_dir: Path, conversation_id: Optional[str]
) -> List[Path]:
    """Risolve il transcript da CID esplicito o fails-closed su ambiguita multi-chat (BS-08)."""
    if not brain_dir.is_dir() or brain_dir.is_symlink() or is_reparse_entry(brain_dir):
        return []
    explicit_cid = (
        (conversation_id or "").strip()
        or os.environ.get("NK_CONVERSATION_ID", "").strip()
        or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    )
    if explicit_cid:
        return _explicit_brain_tp_candidates(brain_dir, explicit_cid)
    now_ts = time.time()
    recent_logs: List[Tuple[float, Path]] = []
    try:
        for conv_dir in brain_dir.iterdir():
            if not conv_dir.is_dir() or conv_dir.is_symlink() or is_reparse_entry(conv_dir):
                continue
            tp = _prefer_full_transcript(conv_dir / ".system_generated" / "logs")
            if not tp.is_symlink() and not is_reparse_entry(tp) and tp.is_file() and (now_ts - (st_mtime := tp.stat().st_mtime)) <= 1800.0:
                recent_logs.append((st_mtime, tp))
    except OSError:
        return []
    if not recent_logs:
        return []
    recent_logs.sort(key=lambda item: item[0], reverse=True)
    if len(recent_logs) >= 2 and (recent_logs[0][0] - recent_logs[1][0]) < 15.0:
        return []
    return [recent_logs[0][1]]


def _scan_tail_chunk_for_user(tail_bytes: bytes) -> Optional[str]:
    for raw_line in reversed(tail_bytes.decode("utf-8", errors="replace").splitlines()):
        line_s = raw_line.strip()
        if not line_s or not line_s.startswith("{"):
            continue
        try:
            rec = json.loads(line_s)
        except ValueError:
            continue
        if isinstance(rec, dict) and (extracted := _extract_user_text_from_record(rec)):
            return extracted
    return None


def _read_tail_window_user(fh: Any, fsize: int, tail_sz: int) -> Optional[str]:
    start = max(0, fsize - tail_sz)
    fh.seek(start)
    tail_bytes = fh.read(fsize - start)
    if start > 0:
        nl = tail_bytes.find(b"\n")
        tail_bytes = tail_bytes[nl + 1 :] if nl != -1 else b""
    return _scan_tail_chunk_for_user(tail_bytes)


def _scan_tail_windows_fh(fh: Any, fsize: int) -> Optional[str]:
    for tail_sz in (131072, 524288, 2097152):
        if found := _read_tail_window_user(fh, fsize, tail_sz):
            return found
        if fsize <= tail_sz:
            break
    return None


def _read_tail_user_input(tp: Path) -> Optional[str]:
    """Estrae l'ultimo USER_INPUT dalla coda di un file transcript.jsonl."""
    try:
        if tp.is_symlink() or is_reparse_entry(tp) or not tp.exists() or not tp.is_file() or (fsize := tp.stat().st_size) <= 0:
            return None
        with tp.open("rb") as fh:
            return _scan_tail_windows_fh(fh, fsize)
    except OSError:
        return None


def _read_latest_user_input_from_transcript(
    transcript_arg: Optional[str] = None,
    conversation_id: Optional[str] = None,
) -> Optional[str]:
    """Legge l'ultimo USER_INPUT dal transcript isolato per conversazione (BS-08)."""
    brain_dir = resolve_host_brain_dir()
    if transcript_arg:
        tp_arg = Path(transcript_arg)
        cand_paths = [] if (tp_arg.is_symlink() or is_reparse_entry(tp_arg)) else [tp_arg]
    elif (conversation_id or "").strip():
        cand_paths = _collect_brain_transcript_candidates(brain_dir, conversation_id)
    else:
        cand_paths = _collect_env_transcript_candidates()
        cand_paths.extend(_collect_brain_transcript_candidates(brain_dir, None))
    for tp in cand_paths:
        if extracted := _read_tail_user_input(tp):
            return extracted
    return None


def _invoke_transcript_reader(reader_fn: Any, args: Any) -> Optional[str]:
    """Invoca il lettore transcript passando conversation_id solo se supportato."""
    import inspect

    tp_arg = getattr(args, "transcript", None)
    cid_arg = getattr(args, "conversation_id", None)
    try:
        params = inspect.signature(reader_fn).parameters
        has_cid = "conversation_id" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        has_cid = False
    return reader_fn(tp_arg, conversation_id=cid_arg) if has_cid else reader_fn(tp_arg)


def _read_cli_prompt_file(prompt_file_arg: str, workspace_root: Optional[Path]) -> str:
    """Legge il file prompt CLI risolvendo percorsi relativi rispetto a workspace_root."""
    pf = Path(prompt_file_arg)
    if not pf.is_absolute() and not pf.exists() and workspace_root is not None:
        cand_ws = workspace_root / pf
        if cand_ws.exists():
            pf = cand_ws
    if pf.is_symlink() or is_reparse_entry(pf) or not pf.exists() or not pf.is_file():
        raise FileNotFoundError(f"Prompt file non trovato: {prompt_file_arg}")
    return pf.read_text(encoding="utf-8", errors="replace")


def _resolve_transcript_cli_prompt(args: Any) -> Optional[str]:
    """Risolve il prompt dal transcript attivo se richiesto dai flag CLI."""
    needs_tp = (
        getattr(args, "meta_prompt_gate", False)
        or getattr(args, "no_gate", False)
        or getattr(args, "transcript", None) is not None
    )
    if not needs_tp:
        return None
    reader_fn = _facade_attr("_read_latest_user_input_from_transcript", _read_latest_user_input_from_transcript)
    return _invoke_transcript_reader(reader_fn, args)


def _resolve_effective_cli_prompt(
    args: Any, workspace_root: Optional[Path] = None
) -> str:
    """Risolve il prompt CLI effettivo da file, stdin, argomenti o transcript attivo."""
    if prompt_file_arg := getattr(args, "prompt_file", None):
        return _read_cli_prompt_file(prompt_file_arg, workspace_root)
    if getattr(args, "stdin", False):
        return sys.stdin.read()
    classify_arg = getattr(args, "classify_prompt", None)
    if classify_arg is not None and classify_arg != "__USE_PROMPT__" and args.prompt == "Vibe Sprint Change":
        return str(classify_arg)
    if args.prompt == "Vibe Sprint Change":
        pos_tokens = getattr(args, "positional_prompt", None) or []
        if joined := " ".join(str(t) for t in pos_tokens if str(t).strip()).strip():
            return joined
        if from_transcript := _resolve_transcript_cli_prompt(args):
            return from_transcript
    return str(args.prompt)