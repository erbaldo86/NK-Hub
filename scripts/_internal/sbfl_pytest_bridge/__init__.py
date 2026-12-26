# -*- coding: utf-8 -*-
"""
Pacchetto interno SBFL Pytest Bridge: modelli spettro, metriche Ochiai/Tarantula/DStar, monitoring e
slice Hybrid-FL.
"""

from __future__ import annotations

import ast
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field


def _repoint_staging_pkg_modules(here: Path) -> None:
    """Aggiorna __path__ del package e invalida moduli fratelli caricati da un'altra root."""
    pkg = sys.modules.get("_internal.sbfl_pytest_bridge")
    if pkg is not None and hasattr(pkg, "__path__"):
        pkg.__path__ = [str(here), *[p for p in pkg.__path__ if p != str(here)]]
    for sib_path in here.glob("*.py"):
        full = f"_internal.sbfl_pytest_bridge.{sib_path.stem}"
        cur = sys.modules.get(full)
        cur_f = Path(getattr(cur, "__file__", "") or "").resolve() if cur else None
        if cur is not None and cur_f != sib_path.resolve():
            sys.modules.pop(full, None)


def _ensure_staging_pkg(pkg_dir: Optional[Path] = None) -> None:
    """
    Assicura che i sottomoduli fratelli siano caricati da .staging o .staging/lanes/<id> durante gli
    overlay.
    """
    from _internal.nk_common.paths import strip_staging_rel_parts

    here = Path(pkg_dir).resolve() if pkg_dir is not None else Path(__file__).resolve().parent
    idx_stg, rel_parts, _lane = strip_staging_rel_parts(here.parts)
    rel_low = tuple(p.lower() for p in rel_parts)
    if idx_stg >= 0 and (
        rel_low[:3] == ("scripts", "_internal", "sbfl_pytest_bridge")
        or rel_low[:2] == ("_internal", "sbfl_pytest_bridge")
    ):
        _repoint_staging_pkg_modules(here)


_ensure_staging_pkg(Path(__file__).resolve().parent)

from _internal.nk_common.transcript_guards import estimate_tokens  # noqa: E402

SBFL_MAX_TOKEN_BUDGET: int = 80


def compute_ochiai(n_ef: int, n_ep: int, total_failed: int, total_passed: int = 0) -> float:
    """Calcola il coefficiente Ochiai limitando n_ef a total_failed."""
    _ = total_passed
    if total_failed <= 0:
        return 0.0
    n_ef = min(max(0, n_ef), total_failed)
    n_ep = max(0, n_ep)
    denom = math.sqrt(total_failed * (n_ef + n_ep))
    return round(n_ef / denom, 6) if denom > 0.0 else 0.0


class SpectrumCounts(BaseModel):
    """Conteggi delle esecuzioni di test per una specifica istruzione di codice."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    n_ef: int = Field(ge=0, description="Test falliti che eseguono l'istruzione")
    n_ep: int = Field(ge=0, description="Test passati che eseguono l'istruzione")
    n_nf: int = Field(ge=0, description="Test falliti che non eseguono l'istruzione")
    n_np: int = Field(ge=0, description="Test passati che non eseguono l'istruzione")

    @property
    def total_failed(self) -> int:
        return self.n_ef + self.n_nf

    @property
    def total_passed(self) -> int:
        return self.n_ep + self.n_np

    @property
    def total_executed(self) -> int:
        return self.n_ef + self.n_ep

    @property
    def total_tests(self) -> int:
        return self.n_ef + self.n_ep + self.n_nf + self.n_np


class CoverageRecord(BaseModel):
    """Record di copertura per l'esecuzione di un singolo caso di test."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    test_id: str
    passed: bool
    executed_statements: List[str] = Field(default_factory=list)


class TriPassFilterResult(BaseModel):
    """Risultato del filtro Tri-Pass Voting per l'eliminazione dei test flaky."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    retained_records: List[CoverageRecord]
    flaky_test_ids: List[str]
    total_analyzed: int
    deterministic_ratio: float = Field(ge=0.0, le=1.0)


def calculate_ochiai(spectrum: SpectrumCounts) -> float:
    """Calcola la metrica di sospettosita Ochiai: n_ef / sqrt(n_f * (n_ef + n_ep))."""
    n_ef = float(spectrum.n_ef)
    denominator = math.sqrt(float(spectrum.total_failed) * float(spectrum.total_executed))
    return min(1.0, max(0.0, n_ef / denominator)) if denominator != 0.0 else 0.0


def calculate_tarantula(spectrum: SpectrumCounts) -> float:
    """Calcola la metrica di sospettosita Tarantula."""
    n_f, n_p = float(spectrum.total_failed), float(spectrum.total_passed)
    if n_f == 0.0:
        return 0.0
    fail_ratio = float(spectrum.n_ef) / n_f
    if n_p == 0.0:
        return 1.0 if fail_ratio > 0.0 else 0.0
    denominator = fail_ratio + (float(spectrum.n_ep) / n_p)
    return min(1.0, max(0.0, fail_ratio / denominator)) if denominator != 0.0 else 0.0


def calculate_dstar(spectrum: SpectrumCounts, alpha: float = 2.0) -> float:
    """Calcola la metrica di sospettosita DStar (D*): (n_ef ^ alpha) / (n_ep + n_nf)."""
    n_ef = float(spectrum.n_ef)
    if n_ef == 0.0:
        return 0.0
    denominator = float(spectrum.n_ep + spectrum.n_nf)
    return float(1_000_000.0 * (n_ef**alpha)) if denominator == 0.0 else (n_ef**alpha) / denominator


def calibrate_coincidental_correctness(
    spectrum: SpectrumCounts,
    def_use_weight: float = 0.0,
    gamma: float = 0.5,
) -> float:
    """Calibra il punteggio Ochiai scontando n_ep tramite il fattore di propagazione Def-Use."""
    n_ef, n_f = float(spectrum.n_ef), float(spectrum.total_failed)
    weight, g = min(1.0, max(0.0, def_use_weight)), min(1.0, max(0.0, gamma))
    denominator = math.sqrt(n_f * (n_ef + float(spectrum.n_ep) * (1.0 - (g * weight))))
    return min(1.0, max(0.0, n_ef / denominator)) if denominator != 0.0 else 0.0


def _classify_tri_pass_item(
    t_id: str,
    pass_maps: Sequence[Dict[str, CoverageRecord]],
) -> Optional[CoverageRecord]:
    """Verifica unanimita 3/3 su un singolo test e restituisce il record unificato o None."""
    r1, r2, r3 = pass_maps[0].get(t_id), pass_maps[1].get(t_id), pass_maps[2].get(t_id)
    if r1 is None or r2 is None or r3 is None:
        return None
    if (r1.passed, r2.passed, r3.passed) in ((True, True, True), (False, False, False)):
        unified_stmts = sorted(
            set(r1.executed_statements) | set(r2.executed_statements) | set(r3.executed_statements)
        )
        return CoverageRecord(test_id=t_id, passed=r1.passed, executed_statements=unified_stmts)
    return None


def tri_pass_voting_filter(pass_runs: Sequence[Sequence[CoverageRecord]]) -> TriPassFilterResult:
    """Applica il filtro Tri-Pass mantenendo i test unanimi 3/3 e marcando flaky quelli mancanti."""
    if len(pass_runs) < 3:
        raise ValueError(f"Tri-Pass filter requires exactly 3 run passes, got {len(pass_runs)}")
    pass_maps: List[Dict[str, CoverageRecord]] = [
        {rec.test_id: rec for rec in run} for run in pass_runs[:3]
    ]
    all_test_ids = sorted(set(pass_maps[0]) | set(pass_maps[1]) | set(pass_maps[2]))
    retained_records, flaky_test_ids = [], []
    for t_id in all_test_ids:
        unified = _classify_tri_pass_item(t_id, pass_maps)
        (flaky_test_ids if unified is None else retained_records).append(
            t_id if unified is None else unified
        )  # type: ignore[arg-type]
    total = len(all_test_ids)
    det_ratio = float(len(retained_records)) / float(total) if total > 0 else 1.0
    return TriPassFilterResult(
        retained_records=retained_records,
        flaky_test_ids=flaky_test_ids,
        total_analyzed=total,
        deterministic_ratio=det_ratio,
    )


def normalize_rel_hint(hint: Optional[str]) -> Optional[str]:
    """Normalizza un percorso hint POSIX in minuscolo rimuovendo './' iniziale."""
    if not hint or not str(hint).strip():
        return None
    clean = str(hint).strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.strip("/").lower() or None


def matches_rel_hint(fpath: str, norm_hint: Optional[str]) -> bool:
    """Confronta fpath con norm_hint (relpath segment-aware se ha '/', basename altrimenti)."""
    hint_n = normalize_rel_hint(norm_hint)
    if not hint_n:
        return True
    norm_f = str(fpath or "").replace("\\", "/").strip().lower()
    while norm_f.startswith("./"):
        norm_f = norm_f[2:]
    if "/" in hint_n:
        return norm_f == hint_n or norm_f.endswith(f"/{hint_n}")
    return Path(norm_f).name == hint_n


def split_stmt(stmt: str) -> Tuple[str, int]:
    """Separa 'percorso:riga' in (percorso, numero_riga)."""
    if ":" not in stmt:
        return stmt, 1
    fpath, lno_str = stmt.rsplit(":", 1)
    try:
        return fpath, max(1, int(lno_str))
    except ValueError:
        return stmt, 1


def stmt_matches_hint(stmt: str, norm_hint: Optional[str]) -> bool:
    """Verifica se uno statement appartiene al file target o esclude file di test."""
    fpath, _ = split_stmt(stmt)
    if norm_hint:
        return matches_rel_hint(fpath, norm_hint)
    low = Path(fpath).name.lower()
    return low != "conftest.py" and not low.startswith("test_") and not low.endswith("_test.py")


def build_fallback_coverage_records(
    stmt: str,
    total_failed: int,
    n_ef: int,
    total_passed: int,
    n_ep: int,
) -> List[CoverageRecord]:
    """Costruisce CoverageRecord coerenti con lo spettro osservato per CoverageMatrix."""
    records: List[CoverageRecord] = []
    eff_total_failed = max(1, total_failed)
    eff_n_ef = min(max(1, n_ef), eff_total_failed)
    for idx in range(eff_total_failed):
        records.append(
            CoverageRecord(
                test_id=f"fail_{idx}",
                passed=False,
                executed_statements=[stmt] if idx < eff_n_ef else [],
            )
        )
    eff_n_ep = min(max(0, n_ep), max(0, total_passed))
    for idx in range(max(0, total_passed)):
        records.append(
            CoverageRecord(
                test_id=f"pass_{idx}",
                passed=True,
                executed_statements=[stmt] if idx < eff_n_ep else [],
            )
        )
    return records


def estimate_token_count(text: str) -> int:
    """Stima in modo deterministico il numero di token tramite nk_common."""
    return estimate_tokens(text)


class SBFLScore(BaseModel):
    """Metriche SBFL calcolate per una singola istruzione."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    statement: str
    ochiai: float = Field(ge=0.0, le=1.0)
    tarantula: float = Field(ge=0.0, le=1.0)
    dstar: float = Field(ge=0.0)
    calibrated_ochiai: float = Field(ge=0.0, le=1.0)
    spectrum: SpectrumCounts
    rank: int = Field(ge=1, default=1)


class PytestRunSummary(BaseModel):
    """Riepilogo strutturato di un'esecuzione pytest."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    total_tests: int = Field(ge=0)
    passed_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    error_count: int = Field(ge=0)
    skipped_count: int = Field(ge=0, default=0)
    xfailed_count: int = Field(ge=0, default=0)
    exit_code: int
    duration_sec: float = Field(ge=0.0)
    failed_test_names: List[str] = Field(default_factory=list)
    passed_test_names: List[str] = Field(default_factory=list)
    raw_stdout: str = ""
    raw_stderr: str = ""


def _trim_compact_payload_if_needed(payload: Dict[str, Any]) -> str:
    """Serializza e riduce il payload compatto sotto 80 token e 320 caratteri."""
    rendered = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    if estimate_token_count(rendered) > SBFL_MAX_TOKEN_BUDGET or len(rendered) >= 320:
        payload["ctx"] = str(payload.get("ctx", ""))[:15]
        payload["err"] = str(payload.get("err", ""))[:25]
        rendered = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    if estimate_token_count(rendered) > SBFL_MAX_TOKEN_BUDGET or len(rendered) >= 320:
        for opt_key in ("dst", "tar", "spec"):
            payload.pop(opt_key, None)
        rendered = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return rendered


def _build_compact_location_payload(loc: Any) -> Dict[str, Any]:
    """Costruisce il dizionario compatto condiviso sotto 80 token (< 320 caratteri)."""
    short_file = Path(loc.file_path).name if len(loc.file_path) > 30 else loc.file_path
    short_msg = (
        (loc.error_message[:40] + "...") if len(loc.error_message) > 40 else loc.error_message
    )
    return {
        "loc": f"{short_file}:{loc.line_number}",
        "err": f"{loc.error_type}: {short_msg}",
        "score": round(loc.suspiciousness, 3),
        "ctx": loc.failing_line_content.strip()[:35],
        "spec": [loc.n_ef, loc.n_ep, loc.n_nf, loc.n_np],
        "tar": round(loc.tarantula, 3),
        "dst": round(loc.dstar, 3),
    }


class OchiaiBridgeLocation(BaseModel):
    """Record unificato di localizzazione del guasto calcolato tramite SBFL."""

    model_config = ConfigDict(strict=True, extra="forbid")
    file_path: str = Field(description="Percorso del file in cui si trova il guasto")
    line_number: int = Field(ge=1, description="Numero di riga (1-indexed)")
    suspiciousness: float = Field(ge=0.0, le=1.0, description="Punteggio di sospettosita Ochiai")
    error_type: str = Field(description="Tipo di eccezione o fallimento")
    error_message: str = Field(description="Messaggio di errore sintetico")
    failing_line_content: str = Field(default="", description="Contenuto della riga fallita")
    total_failed_tests: int = Field(ge=0, default=1)
    n_ef: int = Field(ge=0, default=1)
    n_ep: int = Field(ge=0, default=0)
    n_nf: int = Field(ge=0, default=0)
    n_np: int = Field(ge=0, default=0)
    tarantula: float = Field(ge=0.0, le=1.0, default=0.0)
    dstar: float = Field(ge=0.0, default=0.0)

    def to_compact_payload(self) -> Dict[str, Any]:
        """Genera un dizionario compatto garantito sotto 80 token (< 320 caratteri)."""
        return _build_compact_location_payload(self)

    def render_payload_json(self) -> str:
        """Serializza il dizionario compatto sotto 80 token e 320 caratteri (GT-07)."""
        return _trim_compact_payload_if_needed(self.to_compact_payload())


def _resolve_slice_source_text(target_file: str, search_roots: Sequence[Optional[Path]]) -> str:
    """Legge il contenuto sorgente cercando nelle root valide fornite."""
    for base in (*search_roots, None):
        cand = (base / target_file) if base is not None else Path(target_file)
        try:
            if cand.is_file():
                return cand.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
    return ""


def _find_enclosing_ast_span(src_text: str, line_number: int, total_lines: int) -> Tuple[int, int]:
    """Individua l'intervallo righe del blocco funzione o classe che racchiude line_number."""
    lo, hi = max(1, line_number - 2), min(total_lines, line_number + 2)
    try:
        tree = ast.parse(src_text)
    except SyntaxError:
        return lo, hi
    best_span: Optional[Tuple[int, int]] = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            s_ln = int(getattr(node, "lineno", 0) or 0)
            e_ln = int(getattr(node, "end_lineno", s_ln) or s_ln)
            if s_ln <= line_number <= e_ln and (
                best_span is None or (e_ln - s_ln) < (best_span[1] - best_span[0])
            ):
                best_span = (s_ln, e_ln)
    if best_span is None:
        return lo, hi
    return max(best_span[0], line_number - 3), min(best_span[1], line_number + 2)


def _line_num_or_default(entry: str, default: int) -> int:
    head = entry.split(":", 1)[0].strip()
    return int(head) if head.isdigit() else default


def _pop_farthest_context_line(kept: List[str], fault_lno: Optional[int]) -> None:
    if fault_lno is None:
        kept.pop()
        return
    top_ln = _line_num_or_default(kept[0], fault_lno)
    bot_ln = _line_num_or_default(kept[-1], fault_lno)
    kept.pop(0 if abs(top_ln - fault_lno) > abs(bot_ln - fault_lno) else -1)


def _fit_slice_to_token_budget(
    loc_label: str,
    score: float,
    raw_lines: List[str],
    max_tokens: int,
    *,
    fault_lno: Optional[int] = None,
) -> Dict[str, Any]:
    """Compatta lo snippet preservando la riga fault_lno ed estimate_tokens <= max_tokens."""
    kept = list(raw_lines)
    snippet = "\n".join(kept).strip()
    item: Dict[str, Any] = {
        "loc": loc_label,
        "score": round(score, 4),
        "tokens": estimate_tokens(snippet),
        "slice": snippet,
    }
    while len(kept) > 1 and estimate_tokens(json.dumps(item, separators=(",", ":"))) > max_tokens:
        _pop_farthest_context_line(kept, fault_lno)
        snippet = "\n".join(kept).strip()
        item["slice"], item["tokens"] = snippet, estimate_tokens(snippet)
    while item["slice"] and (
        estimate_tokens(item["slice"]) > max_tokens
        or estimate_tokens(json.dumps(item, separators=(",", ":"))) > max_tokens
    ):
        item["slice"] = item["slice"][:-16].rstrip()
        item["tokens"] = estimate_tokens(item["slice"])
    return item


def build_hybrid_fl_slices(
    candidates: Sequence[Tuple[str, int, float]],
    search_roots: Sequence[Optional[Path]],
    *,
    max_blocks: int = 3,
    max_tokens: int = 80,
) -> List[Dict[str, Any]]:
    """Costruisce fino a 3 slice AST/sorgente compatte (<= 80 token/slice) per --hybrid-fl."""
    slices: List[Dict[str, Any]] = []
    seen_locs: Set[Tuple[str, int]] = set()
    for target_file, raw_lno, score in candidates:
        if len(slices) >= max(1, min(max_blocks, 3)):
            break
        lno = max(1, int(raw_lno))
        key = (target_file, lno)
        if key in seen_locs:
            continue
        seen_locs.add(key)
        src_text = _resolve_slice_source_text(target_file, search_roots)
        if src_text:
            all_lines = src_text.splitlines()
            start_ln, end_ln = _find_enclosing_ast_span(src_text, lno, len(all_lines))
            raw_slice = [
                f"{ln}: {all_lines[ln - 1].rstrip()}"
                for ln in range(start_ln, min(end_ln, len(all_lines)) + 1)
            ]
        else:
            raw_slice = [f"{target_file}:{lno}"]
        loc_label = f"{Path(target_file).name if len(target_file) > 36 else target_file}:{lno}"
        slices.append(
            _fit_slice_to_token_budget(
                loc_label, float(score), raw_slice, min(max_tokens, 80), fault_lno=lno
            )
        )
    return slices


_SUMMARY_LINE_RE = re.compile(
    r"^\s*=*\s*(?:\d+\s+(?:passed|failed|errors?|skipped|xfailed|xpassed|warnings?|deselected)\b(?:\s*,\s*|\s+(?:in\s+[\d.]+s\b[^=]*)?|=*\s*$))+"
)


def _path_suffix_matches(norm_a: str, norm_b: str) -> bool:
    """Confronta due percorsi POSIX normalizzati per uguaglianza o suffisso segment-aware."""
    a_clean, b_clean = norm_a.lstrip("./"), norm_b.lstrip("./")
    return a_clean == b_clean or a_clean.endswith(f"/{b_clean}") or b_clean.endswith(f"/{a_clean}")


def _find_last_summary_line(stdout: str) -> str:
    for ln in reversed(stdout.splitlines()):
        if _SUMMARY_LINE_RE.match(ln):
            return ln
    return ""


def _extract_summary_count(stdout: str, keyword_pat: str) -> int:
    summary_ln = _find_last_summary_line(stdout)
    m = re.search(rf"\b(\d+)\s+{keyword_pat}\b", summary_ln) if summary_ln else None
    return int(m.group(1)) if m else 0
