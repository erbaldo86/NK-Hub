# [ROLE]: M7 calibration metrics (Recall, Precision, F1, F2, FPR) and suite runner for NK-Verify.
"""Suite di calibrazione M7 (Recall, Precision, F1, F2, FPR) per NK-Verify / TAS v7."""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from urllib.parse import unquote
from _internal.nk_verify_engine import FPR_TARGET_MAX


def _passed_calib_gate(
    recall: float, precision: float, f2: float, fpr: float, res_rate: float
) -> bool:
    return bool(
        recall >= 0.80
        and precision >= 0.80
        and f2 >= 0.80
        and fpr < FPR_TARGET_MAX
        and res_rate >= 0.80
    )


def compute_calibration_metrics(cases_results: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Calcola tp, fp, tn, fn, recall, precision, f1, f2, fpr, resolution_rate e passed_gate."""
    tp = fp = tn = fn = resolved_hits = expected_pos = 0
    for item in cases_results:
        expected, detected = (
            bool(item.get("expected_bug", False)),
            bool(item.get("detected", False)),
        )
        if expected:
            expected_pos += 1
            if detected:
                tp += 1
                resolved_hits += 1 if bool(item.get("rule_matched", True)) else 0
            else:
                fn += 1
        elif detected:
            fp += 1
        else:
            tn += 1
    recall = (tp / (tp + fn)) if (tp + fn) > 0 else 0.0
    precision = (tp / (tp + fp)) if (tp + fp) > 0 else 0.0
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    f2_den = (4.0 * precision) + recall
    f2 = (5.0 * precision * recall / f2_den) if f2_den > 0 else 0.0
    has_negatives = (fp + tn) > 0
    fpr = (fp / (fp + tn)) if has_negatives else 0.0
    resolution_rate = (resolved_hits / expected_pos) if expected_pos > 0 else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "total_cases": len(cases_results),
        "has_negatives": has_negatives,
        "recall": round(recall, 4),
        "precision": round(precision, 4),
        "f1": round(f1, 4),
        "f2": round(f2, 4),
        "fpr": round(fpr, 4),
        "resolution_rate": round(resolution_rate, 4),
        "passed_gate": has_negatives
        and _passed_calib_gate(recall, precision, f2, fpr, resolution_rate),
    }


def _extract_runs_results(runs: List[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for run in runs:
        items = run.get("results") if isinstance(run, Mapping) else None
        if isinstance(items, list):
            out.extend(dict(r) for r in items if isinstance(r, Mapping))
    return out


def _extract_findings(raw_result: Any) -> List[Dict[str, Any]]:
    if isinstance(raw_result, list):
        return [dict(x) for x in raw_result if isinstance(x, Mapping)]
    if not isinstance(raw_result, Mapping):
        return []
    raw_sarif = raw_result.get("sarif")
    sarif_obj: Mapping[str, Any] = raw_sarif if isinstance(raw_sarif, Mapping) else raw_result
    runs = sarif_obj.get("runs")
    if isinstance(runs, list):
        return _extract_runs_results(runs)
    for key in ("findings", "results"):
        val = raw_result.get(key)
        if isinstance(val, list):
            return [dict(x) for x in val if isinstance(x, Mapping)]
    return []


def _finding_rule_and_text(finding: Mapping[str, Any]) -> Tuple[str, str]:
    rid = str(finding.get("ruleId") or finding.get("rule_id") or finding.get("id") or "")
    msg_obj = finding.get("message")
    msg_txt = msg_obj.get("text", "") if isinstance(msg_obj, Mapping) else str(msg_obj or "")
    extra = " ".join(str(finding.get(k, "")) for k in ("title", "evidence", "detail"))
    return rid, f"{rid} {msg_txt} {extra}".lower()


def _norm_rel_calib_path(filename: str) -> Path:
    norm = str(filename or "sample.py").replace("\\", "/")
    rel = Path(norm)
    if (
        not norm.strip()
        or "\x00" in norm
        or ":" in norm
        or norm.startswith("/")
        or rel.is_absolute()
        or ".." in rel.parts
    ):
        raise ValueError(f"filename non valido nel manifest di calibrazione: {filename!r}")
    return rel


def _safe_case_path(base_dir: Path, filename: str) -> Path:
    rel = _norm_rel_calib_path(filename)
    target = (base_dir / rel).resolve()
    target.relative_to(base_dir.resolve())
    return target


def _finding_file_norm(finding: Mapping[str, Any]) -> str:
    raw: Any = finding.get("file") or ""
    locs = finding.get("locations")
    if not raw and isinstance(locs, list) and locs and isinstance(locs[0], Mapping):
        phys = locs[0].get("physicalLocation")
        if isinstance(phys, Mapping):
            art = phys.get("artifactLocation")
            if isinstance(art, Mapping):
                raw = art.get("uri") or ""
    text = unquote(str(raw)).replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.lstrip("/").lower()


def _case_result_row(
    cid: str, case: Mapping[str, Any], findings: Sequence[Mapping[str, Any]]
) -> Dict[str, Any]:
    expected_bug = bool(case.get("expected_bug", False))
    rule_hint = str(case.get("expected_rule_hint") or "").strip()
    pairs = [_finding_rule_and_text(f) for f in findings]
    hint_low = rule_hint.lower()
    has_finding = bool(findings)
    rule_matched = any(hint_low in hay for _, hay in pairs) if hint_low else has_finding
    detected = (has_finding and rule_matched) if (expected_bug and hint_low) else has_finding
    cls = ("TP" if detected else "FN") if expected_bug else ("FP" if detected else "TN")
    return {
        "id": cid,
        "category": str(case.get("category") or "general"),
        "expected_bug": expected_bug,
        "detected": detected,
        "rule_matched": rule_matched,
        "expected_rule_hint": rule_hint,
        "findings_count": len(findings),
        "matched_rules": sorted({rid for rid, _ in pairs if rid}),
        "classification": cls,
    }


def _batch_rel_name(cid: str, filename: str) -> str:
    rel = _norm_rel_calib_path(filename)
    base_id = "".join(ch if (ch.isalnum() or ch in "_-") else "_" for ch in cid) or "case"
    cid_hash = hashlib.sha256(cid.encode("utf-8")).hexdigest()[:8]
    safe_id = f"{base_id}_{cid_hash}"
    return (
        (Path(rel.parts[0]) / safe_id / Path(*rel.parts[1:])).as_posix()
        if len(rel.parts) > 1
        else f"cases/{safe_id}/{rel.name}"
    )


def _run_batch_default(
    cases: Sequence[Tuple[str, Mapping[str, Any]]],
    active: Callable[..., Any],
    *,
    run_sub_fn: Any,
    which_fn: Any,
) -> List[Dict[str, Any]]:
    from _internal.nk_verify_engine.sarif_normalizer import is_info_noise_finding

    with tempfile.TemporaryDirectory(prefix="nk_calib_") as tmp:
        base = Path(tmp)
        entries: List[Tuple[str, Mapping[str, Any], str]] = []
        for cid, case in cases:
            rel = _batch_rel_name(cid, str(case.get("filename") or "sample.py"))
            fp = _safe_case_path(base, rel)
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(str(case.get("code") or ""), encoding="utf-8", newline="\n")
            entries.append((cid, case, rel))
        raw = active(
            base, files=[rel for _, _, rel in entries], run_sub_fn=run_sub_fn, which_fn=which_fn
        )
    findings = [f for f in _extract_findings(raw) if not is_info_noise_finding(f)]
    return [
        _case_result_row(
            cid,
            case,
            [
                f
                for f in findings
                if (ff := _finding_file_norm(f))
                and (ff == rel.lower() or ff.endswith("/" + rel.lower()))
            ],
        )
        for cid, case, rel in entries
    ]


def _eval_single_case(
    cid: str, case: Mapping[str, Any], detector_fn: Callable[..., Any]
) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="nk_calib_") as tmp:
        case_dir = Path(tmp)
        case_file = _safe_case_path(case_dir, str(case.get("filename") or "sample.py"))
        case_file.parent.mkdir(parents=True, exist_ok=True)
        case_file.write_text(str(case.get("code") or ""), encoding="utf-8", newline="\n")
        raw_out = detector_fn(case_dir, case_file)
    return _case_result_row(cid, case, _extract_findings(raw_out))


def run_calibration_suite(
    manifest_path: Path,
    *,
    project_root: Optional[Path] = None,
    detector_fn: Any = None,
    run_sub_fn: Any = None,
    which_fn: Any = None,
) -> Dict[str, Any]:
    """Esegue i casi di calibrazione (batch singolo su detector default) e calcola M7."""
    m_path = Path(manifest_path)
    manifest = json.loads(m_path.read_text(encoding="utf-8"))
    raw_cases = manifest.get("cases") if isinstance(manifest, Mapping) else None
    if not isinstance(raw_cases, list):
        raise ValueError("Il manifest di calibrazione deve contenere una lista 'cases'.")
    cases = [
        (str(c.get("id") or f"CASE-{i + 1:03d}"), c)
        for i, c in enumerate(raw_cases)
        if isinstance(c, Mapping)
    ]
    if detector_fn is not None:
        results = [_eval_single_case(cid, c, detector_fn) for cid, c in cases]
    else:
        from _internal.nk_verify_engine.sarif_normalizer import run_deterministic_sarif_audit

        results = _run_batch_default(
            cases, run_deterministic_sarif_audit, run_sub_fn=run_sub_fn, which_fn=which_fn
        )
    metrics = compute_calibration_metrics(results)
    return {
        "manifest_path": str(m_path),
        "project_root": str(project_root or ""),
        "calibration_f2_score": metrics["f2"],
        "metrics": metrics,
        "cases": results,
    }


__all__ = [
    "compute_calibration_metrics",
    "run_calibration_suite",
]
