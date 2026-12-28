#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib (-I -S -B -u) ecosystem ABI, pin, temp budget, and junction watchdog.
"""Watchdog deterministico dell'ecosistema pure-stdlib (-I -S -B -u).

Verifica esistenza entry di ECOSYSTEM_INDEX.json, parita cabina_abi_v1.json,
pin SHA-256 degli archivi .pyz, budget %TEMP% rispetto a gc_policy.json e
assenza di NTFS junction/reparse point (fail-closed su WinError 5).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

FILE_ATTRIBUTE_REPARSE_POINT: int = 0x400
DEFAULT_INDEX_DIR: Path = Path(r"C:\Antigravity\index")
DEFAULT_REPORT_NAME: str = "watchdog_last_report.json"
DEFAULT_TEMP_BUDGET_BYTES: int = 2 * 1024 * 1024 * 1024
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_WIN_ACCESS_DENIED = 5
_PROTECTED_PATH_TOKENS = ("nk proget/online", "nk proget\\online")


def _is_access_denied(exc: OSError) -> bool:
    return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) == _WIN_ACCESS_DENIED


def _is_protected_path(path: Path) -> bool:
    low = str(path).replace("/", "\\").lower()
    return any(tok.replace("/", "\\") in low for tok in _PROTECTED_PATH_TOKENS)


def _stat_reparse_flag(path: Path) -> Tuple[bool, Optional[str]]:
    """Restituisce (is_reparse, error_code) via os.lstat in modalita fail-closed."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        if _is_access_denied(exc):
            return True, f"access_denied_winerror5:{path}"
        return True, f"lstat_error:{path}:{type(exc).__name__}"
    attrs = int(getattr(st, "st_file_attributes", 0) or 0)
    is_rep = stat.S_ISLNK(st.st_mode) or (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0
    return is_rep, None


def _sha256_file(path: Path) -> Tuple[Optional[str], Optional[str]]:
    is_rep, rep_err = _stat_reparse_flag(path)
    if rep_err is not None or is_rep:
        return None, rep_err or f"reparse_point_refused:{path}"
    digest = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            while chunk := fh.read(65536):
                digest.update(chunk)
    except OSError as exc:
        tag = (
            "access_denied_winerror5"
            if _is_access_denied(exc)
            else f"read_error:{type(exc).__name__}"
        )
        return None, f"{tag}:{path}"
    return digest.hexdigest(), None


def _read_json_dict(path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not path.exists():
        return None, f"missing_file:{path}"
    is_rep, rep_err = _stat_reparse_flag(path)
    if rep_err is not None or is_rep:
        return None, rep_err or f"reparse_point_refused:{path}"
    try:
        parsed = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        tag = (
            "access_denied_winerror5"
            if _is_access_denied(exc)
            else f"read_error:{type(exc).__name__}"
        )
        return None, f"{tag}:{path}"
    except (UnicodeDecodeError, ValueError) as exc:
        return None, f"json_error:{path}:{exc}"
    if not isinstance(parsed, dict):
        return None, f"json_not_object:{path}"
    return parsed, None


def _extract_index_entries(index_doc: Mapping[str, Any]) -> List[Dict[str, Any]]:
    raw = index_doc.get("repos") or index_doc.get("projects") or index_doc.get("entries") or []
    if isinstance(raw, Mapping):
        out: List[Dict[str, Any]] = []
        for slug, item in raw.items():
            if isinstance(item, Mapping):
                entry = dict(item)
                entry.setdefault("id", str(slug))
                out.append(entry)
        return out
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def _check_index_entries(
    entries: Sequence[Mapping[str, Any]],
) -> Tuple[Dict[str, Any], List[Path], List[str]]:
    errors: List[str] = []
    valid_paths: List[Path] = []
    checked = 0
    for idx, ent in enumerate(entries, start=1):
        label = str(ent.get("id") or ent.get("name") or f"entry#{idx}")
        raw_path = str(ent.get("path") or ent.get("abs_path") or "").strip()
        if not raw_path:
            errors.append(f"entry_missing_path:{label}")
            continue
        checked += 1
        ep = Path(raw_path)
        if _is_protected_path(ep):
            continue
        if not ep.exists():
            errors.append(f"entry_path_missing:{label}:{ep}")
            continue
        is_rep, rep_err = _stat_reparse_flag(ep)
        if rep_err is not None or is_rep:
            errors.append(rep_err or f"entry_is_reparse_point:{label}:{ep}")
            continue
        valid_paths.append(ep)
    res = {
        "passed": len(errors) == 0,
        "checked": checked,
        "present": len(valid_paths),
        "errors": errors,
    }
    return res, valid_paths, errors


def _append_unique_path(paths: List[Path], seen: set[str], cand: Path) -> None:
    if _is_protected_path(cand):
        return
    key = os.path.normcase(str(cand))
    if key not in seen:
        seen.add(key)
        paths.append(cand)


def _discover_abi_paths(
    index_doc: Mapping[str, Any],
    entries: Sequence[Mapping[str, Any]],
    entry_paths: Sequence[Path],
) -> List[Path]:
    paths: List[Path] = []
    seen: set[str] = set()
    raw_abi = index_doc.get("abi_paths") or index_doc.get("abi_contracts") or []
    abi_items = raw_abi if isinstance(raw_abi, list) else []
    for item in abi_items:
        if isinstance(item, str) and item.strip():
            _append_unique_path(paths, seen, Path(item.strip()))
    for ent in entries:
        ent_abi = str(ent.get("abi_path") or "").strip()
        if ent_abi:
            _append_unique_path(paths, seen, Path(ent_abi))
    for ep in entry_paths:
        cand = ep / "contracts" / "cabina_abi_v1.json"
        if cand.exists():
            _append_unique_path(paths, seen, cand)
    return paths


def _check_abi_parity(
    index_doc: Mapping[str, Any],
    entries: Sequence[Mapping[str, Any]],
    entry_paths: Sequence[Path],
) -> Dict[str, Any]:
    abi_paths = _discover_abi_paths(index_doc, entries, entry_paths)
    if not abi_paths:
        return {"passed": True, "checked": 0, "digests": {}, "errors": []}
    digests: Dict[str, str] = {}
    errors: List[str] = []
    for ap in abi_paths:
        doc, doc_err = _read_json_dict(ap)
        if doc_err is not None or doc is None:
            errors.append(doc_err or f"abi_read_failed:{ap}")
            continue
        if doc.get("schema") != "cabina-abi-v1":
            errors.append(f"abi_invalid_schema:{ap}:{doc.get('schema')!r}")
            continue
        sha, sha_err = _sha256_file(ap)
        if sha_err is not None or sha is None:
            errors.append(sha_err or f"abi_hash_failed:{ap}")
            continue
        digests[str(ap)] = sha
    if len(set(digests.values())) > 1:
        errors.append(f"abi_parity_mismatch:{len(set(digests.values()))}_distinct_digests")
    return {
        "passed": len(errors) == 0,
        "checked": len(abi_paths),
        "digests": digests,
        "errors": errors,
    }


def _pins_from_mapping(raw_pins: Mapping[str, Any]) -> List[Tuple[str, str, str]]:
    out: List[Tuple[str, str, str]] = []
    for path_s, expected in raw_pins.items():
        if isinstance(expected, str):
            out.append((Path(str(path_s)).name, str(path_s), expected.strip().lower()))
        elif isinstance(expected, Mapping):
            p_val = str(expected.get("path") or path_s).strip()
            h_val = str(expected.get("sha256") or expected.get("expected_sha256") or "")
            out.append((str(path_s), p_val, h_val.strip().lower()))
    return out


def _pins_from_list(raw_pins: Sequence[Any]) -> List[Tuple[str, str, str]]:
    out: List[Tuple[str, str, str]] = []
    for idx, item in enumerate(raw_pins, start=1):
        if not isinstance(item, Mapping):
            continue
        lbl = str(item.get("name") or item.get("id") or f"pin#{idx}")
        p_val = str(item.get("path") or item.get("pyz_path") or "").strip()
        h_raw = item.get("sha256") or item.get("expected_sha256") or item.get("pyz_sha256") or ""
        out.append((lbl, p_val, str(h_raw).strip().lower()))
    return out


def _runtime_pyz_pins(index_doc: Mapping[str, Any]) -> List[Tuple[str, str, str]]:
    rt = index_doc.get("runtime")
    if not isinstance(rt, Mapping):
        return []
    rt_pyz = str(rt.get("nk_hook_gate_pyz") or "").strip()
    rt_sha = str(rt.get("nk_hook_gate_pyz_sha256") or "").strip().lower()
    return [("runtime.nk_hook_gate_pyz", rt_pyz, rt_sha)] if (rt_pyz or rt_sha) else []


def _collect_pyz_pins(
    index_doc: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]
) -> List[Tuple[str, str, str]]:
    raw_pins = index_doc.get("pyz_pins")
    if isinstance(raw_pins, Mapping):
        pins = _pins_from_mapping(raw_pins)
    elif isinstance(raw_pins, list):
        pins = _pins_from_list(raw_pins)
    else:
        pins = []
    pins.extend(_runtime_pyz_pins(index_doc))
    for idx, ent in enumerate(entries, start=1):
        pyz_p = str(ent.get("pyz_path") or "").strip()
        exp_h = str(ent.get("pyz_sha256") or ent.get("expected_pyz_sha256") or "").strip().lower()
        if pyz_p or exp_h:
            lbl = str(ent.get("id") or ent.get("name") or f"entry#{idx}")
            pins.append((lbl, pyz_p, exp_h))
    return pins


def _check_pyz_pins(
    index_doc: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]
) -> Dict[str, Any]:
    pins = _collect_pyz_pins(index_doc, entries)
    errors: List[str] = []
    verified = 0
    for lbl, raw_p, exp_sha in pins:
        if not raw_p:
            errors.append(f"pyz_pin_missing_path:{lbl}")
            continue
        if not _HEX64_RE.fullmatch(exp_sha):
            errors.append(f"pyz_pin_invalid_sha256:{lbl}")
            continue
        pp = Path(raw_p)
        if not pp.exists():
            errors.append(f"pyz_missing:{lbl}:{pp}")
            continue
        actual, sha_err = _sha256_file(pp)
        if sha_err is not None or actual is None:
            errors.append(sha_err or f"pyz_hash_failed:{lbl}")
            continue
        if actual != exp_sha:
            errors.append(f"pyz_sha256_mismatch:{lbl}")
            continue
        verified += 1
    return {
        "passed": len(errors) == 0,
        "checked": len(pins),
        "verified": verified,
        "errors": errors,
    }


def _resolve_temp_budget_bytes(gc_policy: Mapping[str, Any]) -> Tuple[int, Optional[str]]:
    for key in ("max_temp_bytes", "temp_budget_bytes", "budget_bytes"):
        if key in gc_policy:
            val = gc_policy[key]
            if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                return val, None
            return DEFAULT_TEMP_BUDGET_BYTES, f"invalid_gc_policy_{key}:{val!r}"
    for key in ("max_temp_mb", "temp_budget_mb", "budget_mb"):
        if key in gc_policy:
            val = gc_policy[key]
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                return int(float(val) * 1024 * 1024), None
            return DEFAULT_TEMP_BUDGET_BYTES, f"invalid_gc_policy_{key}:{val!r}"
    return DEFAULT_TEMP_BUDGET_BYTES, None


def _process_temp_entry(entry: os.DirEntry[str], stack: List[Path], errors: List[str]) -> int:
    ep = Path(entry.path)
    is_rep, rep_err = _stat_reparse_flag(ep)
    if rep_err is not None:
        if "access_denied_winerror5" in rep_err:
            errors.append(rep_err)
        return 0
    if is_rep:
        return 0
    try:
        if entry.is_dir(follow_symlinks=False):
            stack.append(ep)
            return 0
        if entry.is_file(follow_symlinks=False):
            return entry.stat(follow_symlinks=False).st_size
    except OSError as exc:
        if _is_access_denied(exc):
            errors.append(f"access_denied_winerror5:{ep}")
    return 0


def _scan_single_temp_dir(
    cur: Path, stack: List[Path], errors: List[str], remaining: int
) -> Tuple[int, int]:
    subtotal = 0
    seen = 0
    try:
        with os.scandir(cur) as it:
            for entry in it:
                if seen >= remaining:
                    break
                seen += 1
                subtotal += _process_temp_entry(entry, stack, errors)
    except OSError as exc:
        if _is_access_denied(exc):
            errors.append(f"access_denied_winerror5:{cur}")
    return subtotal, seen


def _measure_dir_bytes(target_dir: Path, *, max_entries: int = 20_000) -> Tuple[int, List[str]]:
    if not target_dir.exists():
        return 0, [f"temp_dir_missing:{target_dir}"]
    total = 0
    errors: List[str] = []
    seen_entries = 0
    stack: List[Path] = [target_dir]
    while stack and seen_entries < max_entries:
        subtotal, seen = _scan_single_temp_dir(
            stack.pop(), stack, errors, max_entries - seen_entries
        )
        total += subtotal
        seen_entries += seen
    return total, errors


def _check_temp_budget(
    gc_policy: Mapping[str, Any], *, temp_dir: Optional[Path] = None
) -> Dict[str, Any]:
    budget_bytes, pol_err = _resolve_temp_budget_bytes(gc_policy)
    eff_temp = temp_dir if temp_dir is not None else Path(tempfile.gettempdir())
    measured_bytes, scan_errs = _measure_dir_bytes(eff_temp)
    errors: List[str] = []
    if pol_err is not None:
        errors.append(pol_err)
    errors.extend(scan_errs)
    if measured_bytes > budget_bytes:
        errors.append(f"temp_budget_exceeded:{measured_bytes}>{budget_bytes}")
    return {
        "passed": len(errors) == 0,
        "temp_dir": str(eff_temp),
        "measured_bytes": measured_bytes,
        "budget_bytes": budget_bytes,
        "errors": errors,
    }


def _scan_dir_children_junctions(root: Path, errors: List[str]) -> int:
    checked = 0
    try:
        with os.scandir(root) as it:
            for entry in it:
                ep = Path(entry.path)
                if _is_protected_path(ep):
                    continue
                checked += 1
                c_rep, c_err = _stat_reparse_flag(ep)
                if c_err is not None or c_rep:
                    errors.append(c_err or f"junction_or_reparse_detected:{ep}")
    except OSError as exc:
        tag = (
            "access_denied_winerror5"
            if _is_access_denied(exc)
            else f"scan_error:{type(exc).__name__}"
        )
        errors.append(f"{tag}:{root}")
    return checked


def _check_zero_junctions(scan_roots: Sequence[Path]) -> Dict[str, Any]:
    errors: List[str] = []
    checked = 0
    seen: set[str] = set()
    for root in scan_roots:
        if _is_protected_path(root):
            continue
        key = os.path.normcase(str(root))
        if key in seen:
            continue
        seen.add(key)
        checked += 1
        if not root.exists():
            continue
        is_rep, rep_err = _stat_reparse_flag(root)
        if rep_err is not None or is_rep:
            errors.append(rep_err or f"junction_or_reparse_detected:{root}")
            continue
        if root.is_dir():
            checked += _scan_dir_children_junctions(root, errors)
    return {"passed": len(errors) == 0, "checked": checked, "errors": errors}


def _atomic_write_json(target: Path, payload: Mapping[str, Any]) -> None:
    if target.exists():
        is_rep, rep_err = _stat_reparse_flag(target)
        if rep_err is not None or is_rep:
            raise ValueError(rep_err or f"reparse_point_refused:{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    tmp_path: Optional[Path] = None
    try:
        fd, tmp_str = tempfile.mkstemp(prefix=".watchdog_", suffix=".tmp", dir=str(target.parent))
        tmp_path = Path(tmp_str)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _unavailable_check(reason: str) -> Dict[str, Any]:
    return {"passed": False, "checked": 0, "errors": [reason]}


def _evaluate_index_checks(
    index_doc: Optional[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any], List[Path], List[str]]:
    if index_doc is None:
        return (
            _unavailable_check("index_unavailable"),
            _unavailable_check("index_unavailable"),
            _unavailable_check("index_unavailable"),
            [],
            [],
        )
    entries = _extract_index_entries(index_doc)
    entries_res, entry_paths, entry_errs = _check_index_entries(entries)
    abi_res = _check_abi_parity(index_doc, entries, entry_paths)
    pyz_res = _check_pyz_pins(index_doc, entries)
    extra_roots = index_doc.get("junction_scan_roots")
    extra_paths = (
        [Path(str(r).strip()) for r in extra_roots if str(r).strip()]
        if isinstance(extra_roots, list)
        else []
    )
    return entries_res, abi_res, pyz_res, [*entry_paths, *extra_paths], entry_errs


def run_watchdog(
    index_dir: Path = DEFAULT_INDEX_DIR,
    *,
    report_path: Optional[Path] = None,
    dry_run: bool = False,
    temp_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Esegue tutti i controlli dell'ecosystem watchdog e scrive opzionalmente il report."""
    idx_dir = Path(index_dir)
    index_doc, idx_err = _read_json_dict(idx_dir / "ECOSYSTEM_INDEX.json")
    gc_doc, gc_err = _read_json_dict(idx_dir / "gc_policy.json")
    entries_res, abi_res, pyz_res, scan_paths, entry_errs = _evaluate_index_checks(index_doc)
    temp_res = (
        _check_temp_budget(gc_doc, temp_dir=temp_dir)
        if gc_doc is not None
        else {"passed": False, "measured_bytes": 0, "budget_bytes": 0, "errors": ["gc_unavailable"]}
    )
    junc_res = _check_zero_junctions([idx_dir, *scan_paths])
    errors = [e for e in (idx_err, gc_err) if e is not None] + entry_errs
    for sub in (abi_res, pyz_res, temp_res, junc_res):
        errors.extend(sub.get("errors", []))
    passed = (
        idx_err is None
        and gc_err is None
        and all(c["passed"] for c in (entries_res, abi_res, pyz_res, temp_res, junc_res))
    )
    eff_report = report_path if report_path is not None else (idx_dir / DEFAULT_REPORT_NAME)
    report: Dict[str, Any] = {
        "schema_version": "nk-ecosystem-watchdog-v1",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "index_dir": str(idx_dir),
        "report_path": str(eff_report),
        "dry_run": bool(dry_run),
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "checks": {
            "index_entries": entries_res,
            "abi_parity": abi_res,
            "pyz_pins": pyz_res,
            "temp_budget": temp_res,
            "zero_junctions": junc_res,
        },
        "errors": errors,
        "written": False,
    }
    if not dry_run:
        _atomic_write_json(eff_report, report)
        report["written"] = True
    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NK Ecosystem Watchdog (pure-stdlib)")
    parser.add_argument("--index-dir", default=str(DEFAULT_INDEX_DIR))
    parser.add_argument("--report", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entrypoint CLI pure-stdlib per NK Ecosystem Watchdog."""
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    idx_dir = Path(str(args.index_dir))
    rep_path = Path(str(args.report)) if args.report else None
    try:
        report = run_watchdog(idx_dir, report_path=rep_path, dry_run=bool(args.dry_run))
    except (OSError, ValueError) as exc:
        err_rep = {"passed": False, "status": "FAIL", "errors": [str(exc)]}
        print(json.dumps(err_rep, indent=(2 if args.json else None), ensure_ascii=False))
        return 2
    print(json.dumps(report, indent=(2 if args.json else None), ensure_ascii=False))
    return 0 if report["passed"] else 2


__all__ = [
    "DEFAULT_INDEX_DIR",
    "DEFAULT_REPORT_NAME",
    "DEFAULT_TEMP_BUDGET_BYTES",
    "FILE_ATTRIBUTE_REPARSE_POINT",
    "main",
    "run_watchdog",
]


if __name__ == "__main__":
    raise SystemExit(main())
