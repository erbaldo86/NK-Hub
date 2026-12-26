# [ROLE]: Leaf CLI payload, SARIF reuse, coverage filter, and parser helpers for nk_verify_engine.
"""Cohesive pure/IO leaf helpers extracted from scripts/nk_verify_engine.py."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_SARIF_SEV_TO_P: Dict[str, str] = {"CRITICAL": "P0", "HIGH": "P1", "MEDIUM": "P2", "LOW": "P3"}
_SARIF_LVL_TO_SEV: Dict[str, str] = {
    "error": "HIGH",
    "warning": "MEDIUM",
    "note": "LOW",
    "none": "LOW",
}
_NON_APP_DIRS = frozenset(("tests", ".staging", ".venv", "venv", "__pycache__"))
_DET_ORIGIN = "deterministic_sarif"


def _is_app_py_rel(rel: str) -> bool:
    low = rel.replace("\\", "/").lower()
    parts = [p for p in low.split("/") if p]
    name = parts[-1] if parts else ""
    return low.endswith(".py") and not (
        any(p in _NON_APP_DIRS for p in parts[:-1])
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
    )


def _compact_sarif_summary(sarif_res: Dict[str, Any]) -> Dict[str, Any]:
    keys = (
        "tool_statuses",
        "executed_tools",
        "unverified_tools",
        "sarif_verified_density",
        "deterministic_score_10",
        "critical_count",
        "high_count",
        "medium_count",
        "low_count",
    )
    return {
        **{
            k: sarif_res.get(k, {} if k == "tool_statuses" else ([] if k.endswith("_tools") else 0))
            for k in keys
        },
        "truncated": bool(sarif_res.get("truncated", False)),
        "top_findings": list((sarif_res.get("findings") or [])[:20]),
    }


def _emit(payload: Any, args: argparse.Namespace, filename: str) -> None:
    if isinstance(payload, dict) and "sarif" in payload and "findings" in payload:
        payload = {k: v for k, v in payload.items() if k != "sarif"}
    if args.out_dir:
        out_path = Path(args.out_dir) / filename
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        if isinstance(payload, dict):
            print(
                json.dumps(
                    {
                        "status": payload.get("status") or payload.get("verdict") or "OK",
                        "out_file": str(out_path),
                        "findings_count": payload.get(
                            "findings_count", len(payload.get("findings") or [])
                        ),
                    },
                    ensure_ascii=False,
                )
            )
            return
    print(json.dumps(payload, indent=2 if args.json else None, ensure_ascii=False))


def _to_prover_map(prover_raw: Any) -> Dict[str, Any]:
    items = (
        prover_raw["results"]
        if isinstance(prover_raw, dict) and "results" in prover_raw
        else prover_raw
    )
    if isinstance(items, list):
        return {
            str(k): it
            for it in items
            if isinstance(it, dict) and (k := it.get("id") or it.get("finding_id"))
        }
    return items if isinstance(items, dict) else {}


def _has_blocking_verdict_severity(sevs: Sequence[str], sarif_res: Dict[str, Any]) -> bool:
    if any(s in ("CRITICAL", "HIGH", "P0", "P1") for s in sevs):
        return True
    crit = int(sarif_res.get("critical_count", 0) or 0)
    high = int(sarif_res.get("high_count", 0) or 0)
    return crit > 0 or high > 0


def _is_sarif_unverified_result(sarif_res: Dict[str, Any]) -> bool:
    if bool(sarif_res.get("truncated")):
        return True
    if not sarif_res:
        return False
    density = float(sarif_res.get("sarif_verified_density", 0.0) or 0.0)
    return not sarif_res.get("executed_tools") or density < 0.80


def _resolve_final_verdict(combined: Sequence[Any], sarif_res: Dict[str, Any]) -> str:
    sevs = [str(f.get("severity", "")).upper() for f in combined if isinstance(f, dict)]
    if _has_blocking_verdict_severity(sevs, sarif_res):
        return "FAIL"
    if _is_sarif_unverified_result(sarif_res):
        return "UNVERIFIED"
    if any(s in ("MEDIUM", "P2") for s in sevs):
        return "PASS_WITH_WARNINGS"
    return "PASS"


def _sarif_to_candidates(raw_findings: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for f in raw_findings:
        if not isinstance(f, dict):
            continue
        raw_sev = str(f.get("severity", "MEDIUM")).upper()
        rid = str(f.get("rule_id") or "")
        fl, ln = str(f.get("file") or ""), f.get("line")
        cid = str(f.get("id") or (f"{rid}@{fl}:{ln}" if (rid and fl) else rid))
        out.append(
            {
                **f,
                "id": cid,
                "severity": _SARIF_SEV_TO_P.get(raw_sev, raw_sev),
                "title": str(f.get("title") or f.get("message") or ""),
                "confidence": f.get("confidence", 100),
                "origin": _DET_ORIGIN,
            }
        )
    return out


def _extract_sarif_loc(res: Dict[str, Any]) -> Tuple[str, int]:
    locs = res.get("locations") if isinstance(res.get("locations"), list) else []
    phys = (locs[0].get("physicalLocation") or {}) if (locs and isinstance(locs[0], dict)) else {}
    return str((phys.get("artifactLocation") or {}).get("uri") or ""), int(
        (phys.get("region") or {}).get("startLine") or 0
    )


def _sarif_res_to_finding(res: Dict[str, Any]) -> Dict[str, Any]:
    props = res.get("properties") if isinstance(res.get("properties"), dict) else {}
    uri, ln = _extract_sarif_loc(res)
    sev = str(
        props.get("nkSeverity")
        or _SARIF_LVL_TO_SEV.get(str(res.get("level") or "").lower(), "MEDIUM")
    ).upper()
    return {
        "tool": str(props.get("sourceTool") or "reused_sarif"),
        "rule_id": str(res.get("ruleId") or "SARIF"),
        "file": uri,
        "line": ln,
        "severity": sev,
        "message": str((res.get("message") or {}).get("text") or ""),
        "origin": _DET_ORIGIN,
    }


def _clean_tool_list(val: Any) -> List[str]:
    return (
        [t.strip() for t in val if isinstance(t, str) and t.strip()]
        if isinstance(val, list)
        else []
    )


def _safe_density(raw_d: Any, exec_t: Sequence[str], unv_t: Sequence[str]) -> float:
    denom = len(exec_t) + len(unv_t)
    if not exec_t:
        return 0.0
    if (
        not unv_t
        and isinstance(raw_d, (int, float))
        and not isinstance(raw_d, bool)
        and math.isfinite(float(raw_d))
        and 0.0 <= float(raw_d) <= 1.0
    ):
        return float(raw_d)
    return round(len(exec_t) / denom, 4) if denom > 0 else 0.0


def _reconcile_tool_lists(
    exec_t: Sequence[str], unv_t: Sequence[str], tool_statuses: Any
) -> Tuple[List[str], List[str], bool]:
    ts = (
        {str(k).strip(): str(v).strip().upper() for k, v in tool_statuses.items() if str(k).strip()}
        if isinstance(tool_statuses, dict)
        else {}
    )
    if not ts:
        return sorted(set(exec_t)), sorted(set(unv_t)), False
    merged_unv = sorted(
        set(unv_t) | {k for k, v in ts.items() if v not in ("PASS", "FAIL", "SKIPPED")}
    )
    return (
        sorted({k for k, v in ts.items() if v in ("PASS", "FAIL")} - set(merged_unv)),
        merged_unv,
        True,
    )


def _collect_sarif_run_findings(runs: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for run in runs:
        for res in run.get("results") or ():
            if isinstance(res, dict):
                findings.append(_sarif_res_to_finding(res))
    return findings


def _extract_sarif_tool_statuses(props: Dict[str, Any]) -> Dict[str, str]:
    raw_st = props.get("tool_statuses")
    if not isinstance(raw_st, dict):
        return {}
    return {str(k): str(v) for k, v in raw_st.items()}


def _sarif_doc_to_audit(doc: Dict[str, Any]) -> Dict[str, Any]:
    runs = [r for r in (doc.get("runs") or ()) if isinstance(r, dict)]
    if not runs:
        return {
            "executed_tools": [],
            "tool_statuses": {},
            "unverified_tools": [],
            "sarif_verified_density": 0.0,
            "truncated": False,
            "findings": [],
        }
    findings = _collect_sarif_run_findings(runs)
    raw_props = runs[0].get("properties")
    props = raw_props if isinstance(raw_props, dict) else {}
    st_map = _extract_sarif_tool_statuses(props)
    has_et = isinstance(props.get("executed_tools"), list)
    base_et = _clean_tool_list(props["executed_tools"]) if has_et else []
    exec_t, unv_t, had_ts = _reconcile_tool_lists(
        base_et, _clean_tool_list(props.get("unverified_tools")), st_map
    )
    raw_d = None if (had_ts or not has_et) else props.get("sarif_verified_density")
    return {
        "executed_tools": exec_t,
        "tool_statuses": st_map,
        "unverified_tools": unv_t,
        "sarif_verified_density": _safe_density(raw_d, exec_t, unv_t),
        "truncated": bool(props.get("truncated", False)),
        "findings": findings,
    }


def _stamp_det_origin(audit: Dict[str, Any]) -> Dict[str, Any]:
    raw_f = audit.get("findings") if isinstance(audit.get("findings"), list) else []
    exec_t, unv_t, had_ts = _reconcile_tool_lists(
        _clean_tool_list(audit.get("executed_tools")),
        _clean_tool_list(audit.get("unverified_tools")),
        audit.get("tool_statuses"),
    )
    out = {
        **audit,
        "findings": [{**f, "origin": _DET_ORIGIN} for f in raw_f if isinstance(f, dict)],
    }
    if exec_t or unv_t or "sarif_verified_density" in audit or had_ts:
        out["sarif_verified_density"] = _safe_density(
            None if had_ts else audit.get("sarif_verified_density"), exec_t, unv_t
        )
        if "executed_tools" in audit or had_ts:
            out["executed_tools"] = exec_t
        if "unverified_tools" in audit or had_ts:
            out["unverified_tools"] = unv_t
    return out


def _parse_reused_payload(path: Path) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    if not isinstance(data, dict):
        raise ValueError(f"reuse-deterministic JSON non valido: {path}")
    if isinstance(data.get("sarif_audit"), dict):
        out = _stamp_det_origin(data["sarif_audit"])
        if isinstance(data.get("dynamic_probes"), dict):
            out["dynamic_probes"] = dict(data["dynamic_probes"])
        return out
    if isinstance(data.get("runs"), list):
        return _sarif_doc_to_audit(data)
    if isinstance(data.get("findings"), list):
        return _stamp_det_origin(data)
    raise ValueError(f"reuse-deterministic schema non riconosciuto: {path}")


def _is_safe_reused_file(path: Path, is_reparse_fn: Callable[[Path], bool]) -> bool:
    return path.is_file() and not any(is_reparse_fn(a) for a in (path, *path.parents))


def _load_reused_deterministic(
    raw_arg: Optional[str], root: Path, audit_root: Path, args: argparse.Namespace
) -> Optional[Dict[str, Any]]:
    _ = root
    if raw_arg is None:
        return None
    from _internal.nk_common.io import is_reparse_entry

    if raw_arg == "__AUTO__":
        aid = str(args.audit_id or "nk_verify_audit")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", aid) or ".." in aid:
            raise ValueError(f"audit_id non valido: {aid!r}")
        cands = [Path(args.out_dir) / "deterministic.json"] if args.out_dir else []
        cands.append(
            audit_root / "nk_tracking" / "reports_and_briefs" / "audits" / aid / "audit_sarif.json"
        )
        hit = next((p for p in cands if _is_safe_reused_file(p, is_reparse_entry)), None)
        return _parse_reused_payload(hit) if hit is not None else None
    rp = Path(raw_arg)
    if not _is_safe_reused_file(rp, is_reparse_entry):
        raise ValueError(f"reuse-deterministic file assente o reparse: {rp}")
    return _parse_reused_payload(rp)


def _resolve_finalize_sarif(
    root: Path,
    audit_root: Path,
    files: Sequence[str],
    args: argparse.Namespace,
    kw: Dict[str, Any],
    audit_fn: Any,
) -> Dict[str, Any]:
    reused = _load_reused_deterministic(
        getattr(args, "reuse_deterministic", None), root, audit_root, args
    )
    if reused is not None:
        return reused
    scope = files if (args.files is not None or args.base_ref) else None
    return audit_fn(root, files=scope, **kw)


def _build_verify_parser(supported_profiles: Sequence[str]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NK-Verify / TAS v7 deterministic engine (DOM-04)")
    mode = parser.add_mutually_exclusive_group()
    for flag in (
        "--doctor",
        "--prepare-capsule",
        "--run-deterministic",
        "--prepare-lenses",
        "--prepare-disprover",
        "--run-prover",
        "--finalize",
        "--calibrate",
    ):
        mode.add_argument(flag, action="store_true")
    parser.add_argument("--profile", choices=supported_profiles, default="standard")
    for name in (
        "--root",
        "--audit-root",
        "--diff-file",
        "--base-ref",
        "--requirements",
        "--candidates-file",
        "--verdicts-file",
        "--repro-file",
        "--manifest",
        "--audit-id",
        "--out-dir",
        "--coverage-file",
    ):
        parser.add_argument(name, default="." if name == "--root" else None)
    parser.add_argument("--reuse-deterministic", nargs="?", const="__AUTO__", default=None)
    parser.add_argument("--files", nargs="*", default=None)
    parser.add_argument("--test-targets", nargs="*", default=None)
    for flag in ("--with-mutation", "--with-pbt", "--json"):
        parser.add_argument(flag, action="store_true")
    return parser


def _deterministic_audit_failed(sarif: Any) -> bool:
    if not isinstance(sarif, dict):
        return False
    if int(sarif.get("critical_count", 0) or 0) > 0 or int(sarif.get("high_count", 0) or 0) > 0:
        return True
    if bool(sarif.get("truncated")) or sarif.get("scope_coverage") == "UNVERIFIED":
        return True
    return bool(sarif) and not sarif.get("executed_tools")


def _exit_code_for_mode(attr: str, payload: Any) -> int:
    if not isinstance(payload, dict):
        return 0
    if attr == "finalize":
        handoff = payload.get("handoff")
        verdict = str(handoff.get("verdict", "")).upper() if isinstance(handoff, dict) else ""
        return 1 if verdict in ("FAIL", "UNVERIFIED") else 0
    if attr == "run_deterministic":
        return 1 if _deterministic_audit_failed(payload.get("sarif_audit")) else 0
    if attr == "calibrate":
        metrics = payload.get("metrics")
        passed_gate = isinstance(metrics, dict) and bool(metrics.get("passed_gate", False))
        return 0 if passed_gate else 1
    return 0


__all__ = [
    "_DET_ORIGIN",
    "_NON_APP_DIRS",
    "_SARIF_LVL_TO_SEV",
    "_SARIF_SEV_TO_P",
    "_build_verify_parser",
    "_clean_tool_list",
    "_compact_sarif_summary",
    "_emit",
    "_exit_code_for_mode",
    "_extract_sarif_loc",
    "_is_app_py_rel",
    "_is_safe_reused_file",
    "_load_reused_deterministic",
    "_parse_reused_payload",
    "_reconcile_tool_lists",
    "_resolve_final_verdict",
    "_resolve_finalize_sarif",
    "_safe_density",
    "_sarif_doc_to_audit",
    "_sarif_res_to_finding",
    "_sarif_to_candidates",
    "_stamp_det_origin",
    "_to_prover_map",
]
