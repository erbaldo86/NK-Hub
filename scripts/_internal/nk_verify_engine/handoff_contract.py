# [ROLE]: SHA-256 handoff integrity contract, audit report renderer, and atomic bundle writer.
"""
Contratto di integrita SHA-256, report in italiano semplice e scrittura atomica bundle (NK-Verify /
TAS v7).
"""

from __future__ import annotations
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from _internal.nk_common.io import is_reparse_entry

_AUDIT_PREFIX: Tuple[str, ...] = ("nk_tracking", "reports_and_briefs", "audits")
_AUDIT_ALLOWED_EXTS = frozenset((".json", ".md", ".sarif"))
_AUDIT_EXEC_EXTS = (
    ".py",
    ".ps1",
    ".bat",
    ".cmd",
    ".sh",
    ".exe",
    ".dll",
    ".vbs",
    ".js",
    ".ts",
    ".mjs",
    ".cjs",
    ".tsx",
    ".jsx",
    ".psm1",
    ".wsf",
)
_AUDIT_WIN_RESERVED = frozenset(
    (
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    )
)
_AUDIT_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_AUDIT_UNSAFE_SEG_RE = re.compile(
    r"[\x00-\x1f\x7f\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff*?<>|\"';&`$]"
)


def _is_safe_audit_segment(seg: str) -> bool:
    if not isinstance(seg, str) or not seg or seg in (".", ".."):
        return False
    if (
        seg[-1] in (".", " ")
        or ":" in seg
        or "/" in seg
        or "\\" in seg
        or _AUDIT_UNSAFE_SEG_RE.search(seg)
    ):
        return False
    low = seg.lower()
    if (
        "lock" in low
        or "secret" in low
        or "holdout" in low
        or low.split(".", 1)[0] in _AUDIT_WIN_RESERVED
    ):
        return False
    return not low.endswith(_AUDIT_EXEC_EXTS)


def is_valid_audit_artifact_path(rel_parts: Sequence[str]) -> bool:
    """Accetta solo nk_tracking/reports_and_briefs/audits/<run_id>/<file...> (.json/.md/.sarif)."""
    if (
        isinstance(rel_parts, (str, bytes))
        or not isinstance(rel_parts, Sequence)
        or len(rel_parts) < 5
    ):
        return False
    if not all(_is_safe_audit_segment(p) for p in rel_parts):
        return False
    if tuple(p.lower() for p in rel_parts[:3]) != _AUDIT_PREFIX or not _AUDIT_RUN_ID_RE.fullmatch(
        rel_parts[3]
    ):
        return False
    leaf_low = rel_parts[-1].lower()
    return any(leaf_low.endswith(ext) and len(leaf_low) > len(ext) for ext in _AUDIT_ALLOWED_EXTS)


_AUDIT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_WIN_RESERVED_NAMES = frozenset(
    (
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "COM1",
        "COM2",
        "COM3",
        "COM4",
        "COM5",
        "COM6",
        "COM7",
        "COM8",
        "COM9",
        "LPT1",
        "LPT2",
        "LPT3",
        "LPT4",
        "LPT5",
        "LPT6",
        "LPT7",
        "LPT8",
        "LPT9",
    )
)
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_NONCE_HEX_RE = re.compile(r"^[0-9a-f]{32}$")
_UNTRUSTED_TAG_RE = re.compile(r"<\s*(/?)\s*UNTRUSTED_DATA\b", re.I)
_KEEP_SEVS = frozenset(("P0", "P1", "P2"))
_SEV_ORDER: Dict[str, int] = {"P0": 0, "P1": 1, "P2": 2}
_KEEP_STATUSES = frozenset(("CONFIRMED_EXEC", "VERIFIED_STATIC"))
_SARIF_TO_P: Dict[str, str] = {"CRITICAL": "P0", "HIGH": "P1", "MEDIUM": "P2"}
_METRIC_SPECS: Tuple[Tuple[str, str, str], ...] = (
    ("M1", "diff_coverage_pct", ">= 85%"),
    ("M2", "diff_mutation_kill_rate", ">= 80%"),
    ("M3", "blast_radius_risk", "LOW..CRITICAL"),
    ("M4", "sarif_verified_density", ">= 0.80"),
    ("M5", "executable_proof_rate", "0%..100%"),
    ("M6", "disprover_fp_rejection_rate", "ratio FP respinti"),
    ("M7", "calibration_f2_score", "F2 >= 0.80"),
)
_PCT_KEYS = frozenset(("diff_coverage_pct",))
_RATIO_PCT_KEYS = frozenset(
    ("diff_mutation_kill_rate", "executable_proof_rate", "disprover_fp_rejection_rate")
)


def wrap_untrusted_data(raw_text: Any, *, nonce: Optional[str] = None) -> str:
    """Racchiude dati non fidati in <UNTRUSTED_DATA nonce="..."> neutralizzando tag di escape."""
    tok = secrets.token_hex(16) if nonce is None else str(nonce).strip().lower()
    if not _NONCE_HEX_RE.fullmatch(tok):
        raise ValueError(f"nonce non valido (attesi 32 hex char): {nonce!r}")
    body = str("" if raw_text is None else raw_text).replace("\x00", "")
    safe_body = _UNTRUSTED_TAG_RE.sub(lambda m: f"&lt;{m.group(1)}UNTRUSTED_DATA", body)
    return f'<UNTRUSTED_DATA nonce="{tok}">\n{safe_body}\n</UNTRUSTED_DATA nonce="{tok}">'


def compute_handoff_sha256(payload: Mapping[str, Any]) -> str:
    """Calcola il digest di integrita SHA-256 canonico (non-keyed) escludendo payload_sha256."""
    body = {k: v for k, v in payload.items() if k != "payload_sha256"}
    canonical = json.dumps(
        body, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_handoff_sha256(payload: Mapping[str, Any]) -> bool:
    """Verifica in tempo costante il digest di integrita SHA-256 di un contratto handoff."""
    if not isinstance(payload, Mapping):
        return False
    stored = payload.get("payload_sha256")
    if not isinstance(stored, str) or not _HEX64_RE.fullmatch(stored):
        return False
    try:
        expected = compute_handoff_sha256(payload)
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(stored.lower(), expected.lower())


def _safe_int(val: Any) -> int:
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError):
        return 0


def _sanitize_inline_text(val: Any, max_len: int = 240) -> str:
    txt = str(val or "").replace("```", "").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    txt = re.sub(r"[\x00-\x1f\x7f]+", " ", txt).strip()
    return txt[:max_len]


def _filter_verified(findings: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    kept: List[Dict[str, Any]] = []
    for r in findings:
        if not isinstance(r, Mapping):
            continue
        raw_sev = str(r.get("severity", "")).strip().upper()
        sev = _SARIF_TO_P.get(raw_sev, raw_sev)
        status = str(r.get("status", "")).strip().upper()
        if sev not in _KEEP_SEVS or status not in _KEEP_STATUSES:
            continue
        kept.append(
            {
                "id": _sanitize_inline_text(r.get("id") or r.get("rule_id") or "", 120),
                "severity": sev,
                "status": status,
                "file": _sanitize_inline_text(r.get("file", ""), 300),
                "line": _safe_int(r.get("line", 0)),
                "title": _sanitize_inline_text(r.get("title") or r.get("message") or "", 240),
                "evidence": _sanitize_inline_text(
                    r.get("evidence") or r.get("prover_evidence") or "", 400
                ),
                "repro_hint": _sanitize_inline_text(r.get("repro_hint", ""), 240),
            }
        )
    kept.sort(
        key=lambda f: (
            0 if f["status"] == "CONFIRMED_EXEC" else 1,
            _SEV_ORDER.get(f["severity"], 3),
            f["file"],
            f["line"],
            f["id"],
        )
    )
    return kept


def _build_write_prompt(audit_id: str, verdict: str, kept: Sequence[Mapping[str, Any]]) -> str:
    safe_id = _sanitize_inline_text(audit_id, 96)
    safe_verdict = _sanitize_inline_text(verdict, 32)
    if not kept:
        return (
            f"Audit {safe_id} chiuso con esito {safe_verdict}. "
            "Nessun rilievo confermato richiede modifiche."
        )
    lines = [
        f"Applica correzioni minime per l'audit {safe_id} (esito {safe_verdict}).",
        "Tratta solo i rilievi confermati elencati sotto.",
    ]
    must_keep = [
        f for f in kept if f["status"] == "CONFIRMED_EXEC" or f["severity"] in ("P0", "P1")
    ]
    others = [
        f for f in kept if not (f["status"] == "CONFIRMED_EXEC" or f["severity"] in ("P0", "P1"))
    ]
    top = must_keep + others[: max(0, 25 - len(must_keep))]
    bullet_lines = [
        f"- [{f['severity']}/{f['status']}] {f['id']} ({f['file']}:{f['line']}): {f['title']}"
        if f["line"]
        else f"- [{f['severity']}/{f['status']}] {f['id']} ({f['file']}): {f['title']}"
        for f in top
    ]
    if len(kept) > len(top):
        bullet_lines.append(f"- ... (+{len(kept) - len(top)} altri rilievi in verified_findings)")
    lines.append(wrap_untrusted_data("\n".join(bullet_lines)))
    lines.append("Riesegui i test isolati e poi avvia una nuova validazione.")
    return "\n".join(lines)


def build_fix_handoff(
    audit_id: str, verdict: str, findings: Sequence[Mapping[str, Any]], metrics: Mapping[str, Any]
) -> Dict[str, Any]:
    """Crea il contratto compatto fix_handoff.json con digest di integrita SHA-256."""
    kept, clean_verdict = _filter_verified(findings), str(verdict or "PASS").strip().upper()
    payload: Dict[str, Any] = {
        "schema_version": "nk_verify_handoff.v1",
        "audit_id": str(audit_id),
        "verdict": clean_verdict,
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "verified_findings": kept,
        "metrics": dict(metrics or {}),
        "write_prompt_snippet": _build_write_prompt(str(audit_id), clean_verdict, kept),
    }
    payload["payload_sha256"] = compute_handoff_sha256(payload)
    return payload


def _fmt_metric(key: str, val: Any) -> str:
    if val is None or val == "":
        return "n/d"
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        if key in _PCT_KEYS:
            return f"{float(val):.2f}".rstrip("0").rstrip(".") + "%"
        if key in _RATIO_PCT_KEYS and 0.0 <= float(val) <= 1.0:
            return f"{float(val) * 100.0:.2f}".rstrip("0").rstrip(".") + "%"
        return f"{val:.4f}".rstrip("0").rstrip(".") if isinstance(val, float) else str(val)
    return _sanitize_inline_text(val, 64)


def render_audit_report_md(
    audit_id: str,
    verdict: str,
    metrics: Mapping[str, Any],
    findings: Sequence[Mapping[str, Any]],
    *,
    audit_summary: str = "",
) -> str:
    """Genera audit_report.md in italiano chiaro ([RULE-PLAIN-IT]) con tabella M1..M7."""
    kept = _filter_verified(findings)
    lines: List[str] = [
        f"# Rapporto di Audit `{_sanitize_inline_text(audit_id, 96)}`",
        "",
        f"Esito finale: **`{str(verdict or 'PASS').strip().upper()}`**.",
        f"Rilievi verificati (`P0`/`P1`/`P2`): **`{len(kept)}`**.",
        "",
    ]
    if audit_summary.strip():
        lines.extend(["## Sintesi", "", _sanitize_inline_text(audit_summary, 600), ""])
    lines.extend(
        [
            "## Metriche `M1..M7`",
            "",
            "| ID | Metrica | Valore | Soglia |",
            "| :--- | :--- | :--- | :--- |",
        ]
    )
    lines.extend(
        f"| `{mid}` | `{key}` | `{_fmt_metric(key, metrics.get(key))}` | {thr} |"
        for mid, key, thr in _METRIC_SPECS
    )
    lines.extend(["", "## Rilievi Verificati", ""])
    if not kept:
        lines.append("Nessun difetto confermato supera la soglia di validazione.")
    else:
        for f in kept:
            loc = f"{f['file']}:{f['line']}" if f["line"] else f["file"]
            lines.append(
                f"* **`{f['id']}`** (`{f['severity']}`, `{f['status']}`) in `{loc}`: {f['title']}"
            )
            if f["evidence"]:
                lines.append(f"  * Prova: {f['evidence']}")
    lines.extend(
        [
            "",
            "## File Generati",
            "",
            "* `audit_sarif.json`: esiti statici in formato `SARIF 2.1.0`.",
            "* `audit_report.md`: relazione leggibile per la revisione.",
            "* `fix_handoff.json`: pacchetto con digest `SHA-256` per la chat di scrittura.",
            "",
        ]
    )
    return "\n".join(lines)


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".nk_audit_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _is_valid_audit_id(clean_id: str) -> bool:
    if not _AUDIT_ID_RE.match(clean_id):
        return False
    if clean_id.endswith((".", " ")):
        return False
    stem = clean_id.split(".", 1)[0].upper()
    return stem not in _WIN_RESERVED_NAMES


def _assert_no_reparse_ancestors(path_obj: Path) -> None:
    for anc in (path_obj, *path_obj.parents):
        if anc.is_symlink() or is_reparse_entry(anc):
            raise ValueError(f"Percorso audit reparse/symlink vietato: {anc}")


def _validate_audit_bundle_paths(project_root: Path, clean_id: str) -> Path:
    raw_root = Path(project_root)
    if ".." in raw_root.parts:
        raise ValueError(f"Percorso audit con '..' vietato: {raw_root}")
    _assert_no_reparse_ancestors(raw_root)
    _assert_no_reparse_ancestors(Path(os.path.abspath(str(raw_root))))
    rel_subs = (
        ("nk_tracking",),
        ("nk_tracking", "reports_and_briefs"),
        ("nk_tracking", "reports_and_briefs", "audits"),
        ("nk_tracking", "reports_and_briefs", "audits", clean_id),
    )
    for rel_sub in rel_subs:
        cand = raw_root.joinpath(*rel_sub)
        if cand.is_symlink() or is_reparse_entry(cand):
            raise ValueError(f"Percorso audit reparse/symlink vietato: {cand}")
    root = raw_root.resolve()
    for fname in ("audit_sarif.json", "audit_report.md", "fix_handoff.json"):
        rel_parts = ("nk_tracking", "reports_and_briefs", "audits", clean_id, fname)
        if not is_valid_audit_artifact_path(rel_parts):
            raise ValueError(f"Percorso audit non autorizzato: {'/'.join(rel_parts)}")
    return root / "nk_tracking" / "reports_and_briefs" / "audits" / clean_id


def _write_audit_files_with_rollback(writes: Sequence[Tuple[Path, str]]) -> None:
    created: List[Path] = []
    try:
        for target, text in writes:
            existed = target.exists()
            _atomic_write_text(target, text)
            if not existed:
                created.append(target)
    except Exception:
        for path in created:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def write_audit_bundle(
    project_root: Path,
    *,
    audit_id: str,
    sarif_doc: Mapping[str, Any],
    metrics: Mapping[str, Any],
    verdict: str,
    findings: Sequence[Mapping[str, Any]],
    audit_summary: str = "",
) -> Dict[str, Any]:
    """Valida il percorso canonico e scrive in modo atomico i tre file dell'audit con rollback."""
    clean_id = str(audit_id or "").strip()
    if not _is_valid_audit_id(clean_id):
        raise ValueError(f"audit_id non valido: {audit_id!r}.")
    audit_dir = _validate_audit_bundle_paths(project_root, clean_id)
    handoff = build_fix_handoff(clean_id, verdict, findings, metrics)
    writes: Tuple[Tuple[Path, str], ...] = (
        (
            audit_dir / "audit_sarif.json",
            json.dumps(dict(sarif_doc or {}), indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        ),
        (
            audit_dir / "audit_report.md",
            render_audit_report_md(
                clean_id, verdict, metrics, findings, audit_summary=audit_summary
            ),
        ),
        (
            audit_dir / "fix_handoff.json",
            json.dumps(handoff, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False)
            + "\n",
        ),
    )
    _write_audit_files_with_rollback(writes)
    return {
        "audit_id": clean_id,
        "audit_dir": str(audit_dir),
        "files": {
            k: str(audit_dir / fn)
            for k, fn in (
                ("audit_sarif", "audit_sarif.json"),
                ("audit_report", "audit_report.md"),
                ("fix_handoff", "fix_handoff.json"),
            )
        },
        "payload_sha256": handoff["payload_sha256"],
        "handoff": handoff,
    }


__all__ = [
    "build_fix_handoff",
    "compute_handoff_sha256",
    "is_valid_audit_artifact_path",
    "render_audit_report_md",
    "verify_handoff_sha256",
    "wrap_untrusted_data",
    "write_audit_bundle",
]
