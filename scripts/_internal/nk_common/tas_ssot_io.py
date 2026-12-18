# -*- coding: utf-8 -*-
"""Primitive stdlib SSOT per I/O deterministico TAS e Evidence Cache HMAC fail-closed."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_common import command_ledger as _rs
from _internal.nk_common.io import (
    atomic_write_json,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
    read_json_safe,
    unlink_with_retry,
    win_long_path,
)
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    repo_path_hash12,
    resolve_local_appdata_dir,
)
from _internal.nk_common.transcript_guards import (  # noqa: F401
    build_gt14_evidence_pack,
    build_gt14_exec_digest,
    default_gt14_diagnostics_dir,
    default_gt14_pointer_uri,
    estimate_compact_tokens,
    write_gt14_two_tier_envelope,
)

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_PYTEST_TOKEN_RE = re.compile(r"\b(\d+)\s+(passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b", re.IGNORECASE)
_PYTEST_DUR_RE = re.compile(r"\bin\s+(\d+(?:\.\d+)?)\s*s\b", re.IGNORECASE)
_PYTEST_NO_TESTS_RE = re.compile(r"^(?:=+\s*)?no\s+tests\s+ran(?:\s+in\s+(\d+(?:\.\d+)?)\s*s)?(?:\s*=+)?$", re.IGNORECASE)
_DOT_PROGRESS_RE = re.compile(r"^([.sxXFE]+)\s+\[\s*\d+%\]", re.MULTILINE)
_TOKEN_BUCKET: Dict[str, str] = {
    "passed": "passed", "xpassed": "passed", "failed": "failed",
    "error": "errors", "errors": "errors", "skipped": "skipped", "xfailed": "xfailed", "deselected": "deselected",
}

DEFAULT_CACHE_TTL_SEC: float = 300.0
MAX_CACHE_TTL_SEC: float = 300.0
MAX_CACHE_ENTRIES: int = 256
_CACHE_MUTEX_WAIT_MS: int = 3000
_RACY_MTIME_WINDOW_NS: int = 2_000_000_000
_PROD_FP_DIRS: Tuple[str, ...] = ("scripts", "tests", ".agents", "nk_genome", "src", "src_app", "app", "backend", "frontend")
_PROD_FP_ROOT_FILES: Tuple[str, ...] = ("pytest.ini", "pyproject.toml")
_PROD_FP_TRACKING_FILES: Tuple[str, ...] = ("oracle_lock.json", "governance_lock.json", "quality_baseline.json")
_PROD_FP_SKIP_DIRS: FrozenSet[str] = frozenset({"__pycache__", "node_modules", ".git"})
_PROD_FP_SKIP_SUFFIXES: FrozenSet[str] = frozenset({".pyc", ".pyo", ".tmp", ".bak"})


def reconfigure_stdio_utf8() -> None:
    """Forza UTF-8 sui flussi stdio su Win32 senza fallire su stream mockati o chiusi."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError, OSError):
                pass


def parse_deleted_files_manifest_bytes(
    raw_bytes: bytes, *, manifest_label: Union[str, Path] = ".deleted_files.json",
) -> List[str]:
    """Valida e parsa i byte di .deleted_files.json in modalita strict fail-closed senza ri-leggere disco."""
    try:
        raw = json.loads(bytes(raw_bytes).decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Errore parsing JSON .deleted_files.json ({manifest_label}): {exc}") from exc
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict) and isinstance(raw.get("deleted_files"), list):
        items = raw["deleted_files"]
    else:
        raise ValueError("Formato invalido per .deleted_files.json: attesa lista o chiave 'deleted_files'.")
    cleaned: List[str] = []
    for idx, item in enumerate(items):
        if not isinstance(item, str):
            raise ValueError(f"Elemento non stringa in .deleted_files.json all'indice {idx}: {type(item).__name__}")
        if norm_item := item.strip():
            cleaned.append(norm_item)
    return cleaned


def parse_deleted_files_manifest(manifest_path: Union[str, Path]) -> List[str]:
    """Valida e carica .deleted_files.json in modalita strict fail-closed."""
    p = Path(manifest_path)
    if not p.exists():
        return []
    if not p.is_file():
        raise ValueError(f"Percorso manifest .deleted_files.json non valido: {p}")
    try:
        raw_bytes = p.read_bytes()
    except OSError as exc:
        raise ValueError(f"Errore lettura .deleted_files.json ({p}): {exc}") from exc
    return parse_deleted_files_manifest_bytes(raw_bytes, manifest_label=p)


def _safe_int_attr(elem: ET.Element, attr: str) -> int:
    raw = elem.attrib.get(attr, "0")
    try:
        return max(0, int(raw))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Attributo intero JUnit non valido ({attr}={raw!r})") from exc


def _safe_float_attr(elem: ET.Element, attr: str) -> float:
    raw = elem.attrib.get(attr, "0.0")
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Attributo float JUnit non valido ({attr}={raw!r})") from exc


def parse_junit_xml_summary(xml_path: Union[str, Path]) -> Dict[str, Any]:
    """Estrae metriche aggregate da un report JUnit XML di pytest in modalita sicura."""
    xp = Path(xml_path)
    if not xp.is_file():
        raise FileNotFoundError(f"Report JUnit XML assente: {xp}")
    xml_text = xp.read_text(encoding="utf-8-sig")
    if "<!ENTITY" in xml_text.upper():
        raise ValueError("Dichiarazione XML ENTITY non consentita nel report JUnit.")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"Report JUnit XML corrotto ({xp}): {exc}") from exc
    if root.tag == "testsuite":
        suites = [root]
    elif root.tag == "testsuites":
        suites = [child for child in root if child.tag == "testsuite"] or [root]
    else:
        raise ValueError(f"Tag radice JUnit non valido: {root.tag!r}")
    total = sum(_safe_int_attr(s, "tests") for s in suites)
    failed = sum(_safe_int_attr(s, "failures") for s in suites)
    errors = sum(_safe_int_attr(s, "errors") for s in suites)
    skipped = sum(_safe_int_attr(s, "skipped") for s in suites)
    duration_s = round(sum(_safe_float_attr(s, "time") for s in suites), 3)
    passed = max(0, total - failed - errors - skipped)
    executed = passed + failed + errors
    return {
        "source": "junit_xml", "total": total, "passed": passed, "failed": failed, "errors": errors,
        "skipped": skipped, "xfailed": 0, "tests_skipped": skipped, "deselected": 0,
        "duration_s": duration_s, "pass_rate_pct": round((passed / executed) * 100.0, 2) if executed > 0 else 0.0, "found": True,
    }


def _accumulate_pytest_tokens(tokens: List[Tuple[str, str]]) -> Dict[str, int]:
    """Somma i contatori dei token riepilogativi pytest tramite tabella uniforme."""
    counts: Dict[str, int] = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0, "deselected": 0}
    for num_s, kind in tokens:
        if bucket := _TOKEN_BUCKET.get(kind.lower()):
            counts[bucket] += int(num_s)
    return counts


def _match_pytest_summary_line(line: str) -> Optional[Dict[str, Any]]:
    clean = _ANSI_ESCAPE_RE.sub("", line).strip()
    if not clean:
        return None
    if (m_none := _PYTEST_NO_TESTS_RE.match(clean)):
        dur = round(float(m_none.group(1)), 3) if m_none.group(1) else 0.0
        return {"source": "stdout_tail", "total": 0, "passed": 0, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0, "tests_skipped": 0, "deselected": 0, "duration_s": dur, "pass_rate_pct": 0.0, "found": True}
    tokens = _PYTEST_TOKEN_RE.findall(clean)
    if not tokens:
        return None
    has_dur, has_banner = _PYTEST_DUR_RE.search(clean), (clean.startswith("=") and clean.endswith("="))
    if not has_dur and not has_banner:
        if re.sub(r"(?:\d+\s+(?:passed|failed|errors?|skipped|xfailed|xpassed|deselected)\s*,?\s*)+", "", clean, flags=re.IGNORECASE).strip():
            return None
    counts = _accumulate_pytest_tokens(tokens)
    total = counts["passed"] + counts["failed"] + counts["errors"] + counts["skipped"] + counts["xfailed"]
    executed = counts["passed"] + counts["failed"] + counts["errors"]
    return {
        "source": "stdout_tail", "total": total, "passed": counts["passed"], "failed": counts["failed"],
        "errors": counts["errors"], "skipped": counts["skipped"], "xfailed": counts["xfailed"],
        "tests_skipped": counts["skipped"] + counts["xfailed"], "deselected": counts["deselected"],
        "duration_s": round(float(has_dur.group(1)), 3) if has_dur else 0.0,
        "pass_rate_pct": round((counts["passed"] / executed) * 100.0, 2) if executed > 0 else 0.0, "found": True,
    }


def _parse_dot_progress_fallback(stdout: str, stderr: str) -> Optional[Dict[str, Any]]:
    """Ricava il conteggio dai caratteri dot-progress solo se manca il riepilogo pytest."""
    chars = "".join(m.group(1) for m in _DOT_PROGRESS_RE.finditer(f"{stdout or ''}\n{stderr or ''}".replace("\r\n", "\n")))
    if not chars:
        return None
    passed, failed, errors = chars.count(".") + chars.count("X"), chars.count("F"), chars.count("E")
    skipped, xfailed = chars.count("s"), chars.count("x")
    total, executed = passed + failed + errors + skipped + xfailed, passed + failed + errors
    return {
        "source": "stdout_dots", "total": total, "passed": passed, "failed": failed, "errors": errors,
        "skipped": skipped, "xfailed": xfailed, "tests_skipped": skipped + xfailed, "deselected": 0,
        "duration_s": 0.0, "pass_rate_pct": round((passed / executed) * 100.0, 2) if executed > 0 else 0.0, "found": total > 0,
    }


def _try_parse_junit_xml(junit_xml_path: Optional[Union[str, Path]]) -> Optional[Dict[str, Any]]:
    if junit_xml_path is None:
        return None
    xp = Path(junit_xml_path)
    return parse_junit_xml_summary(xp) if xp.is_file() else None


def _scan_pytest_summary_lines(stdout: str, stderr: str) -> Optional[Dict[str, Any]]:
    for text in (stdout or "", stderr or ""):
        for raw_line in reversed(text.splitlines()):
            if (parsed := _match_pytest_summary_line(raw_line)) is not None:
                return parsed
    return None


def _sum_stdout_deselected_and_xfailed(stdout: str, stderr: str) -> Tuple[int, int]:
    deselected_sum = xfailed_sum = 0
    for text in (stdout or "", stderr or ""):
        for raw_line in text.splitlines():
            if (parsed := _match_pytest_summary_line(raw_line)) is not None:
                deselected_sum += int(parsed.get("deselected", 0))
                xfailed_sum += int(parsed.get("xfailed", 0))
    return deselected_sum, xfailed_sum


def parse_pytest_summary(stdout: str, stderr: str = "", junit_xml_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Estrae il riepilogo pytest da JUnit XML fondendo deselected/xfailed reali da stdout/stderr."""
    if (xml_parsed := _try_parse_junit_xml(junit_xml_path)) is not None:
        desel_cnt, xf_cnt = _sum_stdout_deselected_and_xfailed(stdout, stderr)
        xml_parsed["deselected"] = max(int(xml_parsed.get("deselected", 0)), desel_cnt)
        xml_parsed["xfailed"] = max(int(xml_parsed.get("xfailed", 0)), xf_cnt)
        xml_parsed["tests_skipped"] = max(int(xml_parsed.get("tests_skipped", 0)), int(xml_parsed.get("skipped", 0)) + xml_parsed["xfailed"])
        return xml_parsed
    if (line_parsed := _scan_pytest_summary_lines(stdout, stderr)) is not None:
        return line_parsed
    if (dot_parsed := _parse_dot_progress_fallback(stdout, stderr)) is not None:
        return dot_parsed
    return {"source": "stdout_tail", "total": 0, "passed": 0, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0, "tests_skipped": 0, "deselected": 0, "duration_s": 0.0, "pass_rate_pct": 0.0, "found": False}


def _decode_jsonl_dict(raw_line: str) -> Dict[str, Any]:
    parsed = json.loads(raw_line)
    if not isinstance(parsed, dict):
        raise ValueError("Ultima riga JSONL non rappresenta un oggetto JSON.")
    return parsed


def _read_tail_last_line(p: Path, step: int, limit: int) -> Optional[str]:
    if (pos := p.stat().st_size) <= 0:
        return None
    buf, read_total = b"", 0
    with open(p, "rb") as fh:
        while pos > 0 and read_total < limit:
            to_read = min(step, pos)
            pos -= to_read
            fh.seek(pos, os.SEEK_SET)
            buf = fh.read(to_read) + buf
            read_total += to_read
            stripped = buf.rstrip(b" \t\r\n")
            if stripped and (nl_idx := stripped.rfind(b"\n")) != -1:
                return stripped[nl_idx + 1 :].decode("utf-8-sig")
    return None


def read_last_jsonl_entry(jsonl_path: Union[str, Path], chunk_size: int = 8192, max_tail_bytes: int = 262144) -> Optional[Dict[str, Any]]:
    """Legge in O(1) da EOF l'ultima riga JSON non vuota di un file JSONL."""
    p = Path(jsonl_path)
    if not p.is_file():
        return None
    if (tail_line := _read_tail_last_line(p, max(256, int(chunk_size)), max(256, int(max_tail_bytes)))) is not None:
        return _decode_jsonl_dict(tail_line)
    for candidate in reversed(p.read_bytes().decode("utf-8-sig").splitlines()):
        if s := candidate.strip():
            return _decode_jsonl_dict(s)
    return None


def extract_pytest_metrics_from_dict(py_res: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae i contatori reali top-level (con fallback metrics) inclusi xfailed e deselected."""
    src = py_res.get("metrics") if isinstance(py_res.get("metrics"), dict) else py_res
    passed, skipped = int(src.get("passed", 0) or 0), int(src.get("skipped", 0) or 0)
    failed = int(src.get("failed", 0) or 0) + int(src.get("errors", 0) or 0)
    cov = py_res.get("coverage") if isinstance(py_res.get("coverage"), dict) else src.get("coverage")
    return {
        "passed": passed, "failed": failed, "skipped": skipped,
        "xfailed": int(src.get("xfailed", 0) or 0), "deselected": int(src.get("deselected", 0) or 0),
        "total": passed + failed + skipped,
        "duration_s": float(src.get("duration_s", py_res.get("duration_s", 0.0)) or 0.0),
        "coverage": cov if isinstance(cov, dict) else None,
    }


def hash_sequence(items: Sequence[str]) -> str:
    """Restituisce SHA-256 canonico di una sequenza ordinata di token testuali."""
    return hashlib.sha256(canonical_json_bytes([str(x) for x in items])).hexdigest()


def _walk_fp_subdir(sub_dir: Path, files: list[Path]) -> None:
    if not sub_dir.is_dir() or is_reparse_entry(sub_dir):
        return
    for cur_dir, dirs, fnames in os.walk(sub_dir, followlinks=False):
        cur_p = Path(cur_dir)
        dirs[:] = [d for d in sorted(dirs) if d not in _PROD_FP_SKIP_DIRS and not is_reparse_entry(cur_p / d)]
        for fname in sorted(fnames):
            cand = cur_p / fname
            if cand.suffix.lower() not in _PROD_FP_SKIP_SUFFIXES and not is_reparse_entry(cand) and cand.is_file():
                files.append(cand)


def _iter_prod_fp_files(root: Path) -> Sequence[Path]:
    files: list[Path] = []
    for sub in _PROD_FP_DIRS:
        _walk_fp_subdir(root / sub, files)
    for fname in _PROD_FP_ROOT_FILES:
        rf = root / fname
        if not is_reparse_entry(rf) and rf.is_file():
            files.append(rf)
    tracking_dir = root / "nk_tracking"
    if tracking_dir.is_dir() and not is_reparse_entry(tracking_dir):
        for tname in _PROD_FP_TRACKING_FILES:
            tf = tracking_dir / tname
            if not is_reparse_entry(tf) and tf.is_file():
                files.append(tf)
    return files


def _stat_prod_fp_record(root: Path, cand: Path, now_ns: int) -> list[Any]:
    rel = cand.relative_to(root).as_posix()
    try:
        cand_lp = win_long_path(cand)
        st = cand_lp.stat()
        size_b, mtime_ns = int(st.st_size), int(st.st_mtime_ns)
        if abs(now_ns - mtime_ns) < _RACY_MTIME_WINDOW_NS:
            return [rel, size_b, mtime_ns, hashlib.sha256(cand_lp.read_bytes()).hexdigest()]
        return [rel, size_b, mtime_ns]
    except OSError:
        return [rel, -1, -1]


def compute_prod_tree_fingerprint(repo_root: Union[str, Path]) -> str:
    """Calcola il fingerprint deterministico (path, size, mtime_ns, fallback SHA-256 racy-mtime) della produzione."""
    root = Path(repo_root).resolve()
    now_ns = time.time_ns()
    records = [_stat_prod_fp_record(root, cand, now_ns) for cand in _iter_prod_fp_files(root)]
    records.sort(key=lambda item: item[0])
    return hashlib.sha256(canonical_json_bytes(records)).hexdigest()


def build_evidence_cache_key(
    repo_hash12: str, lane_id: Optional[str], staging_manifest_sha256: str, command_kind: str,
    targets_hash: str, args_hash: str, python_version: Optional[str] = None, profile: str = "", prod_tree_fingerprint: str = "",
) -> str:
    """Costruisce la chiave deterministica SHA-256 a 9 componenti per evidence cache."""
    py_ver = python_version or f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    components = {
        "repo_hash12": str(repo_hash12 or "").strip().lower(), "lane_id": str(lane_id or "").strip().lower(),
        "staging_manifest_sha256": str(staging_manifest_sha256 or "").strip().lower(),
        "command_kind": str(command_kind or "").strip(), "targets_hash": str(targets_hash or "").strip().lower(),
        "args_hash": str(args_hash or "").strip().lower(), "python_version": str(py_ver).strip(),
        "profile": str(profile or "").strip().lower(), "prod_tree_fingerprint": str(prod_tree_fingerprint or "").strip().lower(),
    }
    return hashlib.sha256(canonical_json_bytes(components)).hexdigest()


def resolve_evidence_cache_dir(repo_root: Union[str, Path]) -> Tuple[Path, str]:
    """Risolve la directory cache su NVMe locale verificando i reparse point."""
    repo_h12 = repo_path_hash12(Path(repo_root).resolve())
    env_dir = os.environ.get("NK_EVIDENCE_CACHE_DIR", "").strip()
    base = Path(env_dir).expanduser() if env_dir else (resolve_local_appdata_dir() / "nk_hub" / "evidence_cache")
    if is_reparse_entry(base.parent) or is_reparse_entry(base):
        raise OSError(f"Reparse point vietato su directory evidence cache: {base}")
    repo_dir = base.resolve() / repo_h12
    if is_reparse_entry(repo_dir):
        raise OSError(f"Reparse point vietato su directory repo evidence cache: {repo_dir}")
    return repo_dir, repo_h12


def _normalize_ttl_sec(ttl_sec: float) -> float:
    if isinstance(ttl_sec, bool) or not math.isfinite(float(ttl_sec)) or float(ttl_sec) <= 0.0:
        return 0.0
    return min(MAX_CACHE_TTL_SEC, float(ttl_sec))


def _sign_cache_envelope(envelope: Dict[str, Any], repo_root: Path, clean_stg: str) -> Dict[str, Any]:
    if "cache" in getattr(_rs, "REPORT_SIGNING_DOMAINS", ()):
        return _rs.sign_report_payload("cache", envelope, repo_root, clean_stg)
    eff_issued, repo_h12 = time.time(), repo_path_hash12(repo_root.resolve())
    key_bytes = _rs._read_report_key_bytes(_rs.ensure_report_signing_hmac_key(repo_root=repo_root))
    sig_hex = hmac.new(key_bytes, _rs._build_domain_message("cache", envelope, repo_h12, clean_stg, eff_issued), hashlib.sha256).hexdigest()
    return {**envelope, "report_signature": {"version": "v1", "domain": "cache", "repo_hash12": repo_h12, "staging_manifest_sha256": clean_stg, "issued_at": eff_issued, "hmac_sha256": sig_hex}}


def _verify_cache_envelope(entry: Mapping[str, Any], repo_root: Path, clean_stg: str, eff_ttl: float) -> Tuple[bool, str]:
    exp_stg = clean_stg if clean_stg else None
    if "cache" in getattr(_rs, "REPORT_SIGNING_DOMAINS", ()):
        return _rs.verify_report_payload("cache", entry, repo_root, expected_staging_manifest_sha256=exp_stg, max_age_sec=eff_ttl)
    sig_meta = entry.get("report_signature")
    if not isinstance(sig_meta, dict):
        return False, "missing_report_signature"
    exp_h12 = repo_path_hash12(repo_root.resolve())
    sig_stg, bind_err = _rs._verify_report_binding(sig_meta, "cache", exp_h12, exp_stg)
    if bind_err is not None:
        return False, bind_err
    issued_val, fresh_err = _rs._verify_report_freshness(sig_meta, eff_ttl, None)
    if fresh_err is not None:
        return False, fresh_err
    if not is_valid_sha256_hex(sig_hex := sig_meta.get("hmac_sha256")):
        return False, "invalid_hmac_format"
    try:
        key_bytes = _rs._read_report_key_bytes(_rs.resolve_report_signing_hmac_key_path(repo_root=repo_root))
        expected_msg = _rs._build_domain_message("cache", entry, exp_h12, sig_stg, issued_val)
    except (OSError, ValueError):
        return False, "missing_hmac_key"
    return (True, "ok") if hmac.compare_digest(hmac.new(key_bytes, expected_msg, hashlib.sha256).hexdigest(), str(sig_hex).lower()) else (False, "hmac_mismatch")


def _is_entry_expired_subsec(entry: Mapping[str, Any], eff_ttl: float) -> bool:
    sig_meta = entry.get("report_signature")
    issued = sig_meta.get("issued_at") if isinstance(sig_meta, dict) else None
    if isinstance(issued, bool) or not isinstance(issued, (int, float)) or not math.isfinite(float(issued)):
        return True
    return (time.time() - float(issued)) > eff_ttl


def _evict_lru_entries(repo_dir: Path, max_keep: int) -> None:
    if not repo_dir.is_dir():
        return
    entries: list[Tuple[int, Path]] = []
    for cand in repo_dir.glob("*.json"):
        if is_reparse_entry(cand):
            unlink_with_retry(cand)
            continue
        try:
            entries.append((int(win_long_path(cand).stat().st_mtime_ns), cand))
        except OSError:
            unlink_with_retry(cand)
    if len(entries) <= max_keep:
        return
    entries.sort(key=lambda item: item[0])
    for _, old_path in entries[: len(entries) - max_keep]:
        unlink_with_retry(old_path)


def _read_cache_json_strict(entry_path: Path) -> Optional[Dict[str, Any]]:
    if is_reparse_entry(entry_path.parent) or is_reparse_entry(entry_path) or not entry_path.is_file():
        return None
    try:
        raw = json.loads(win_long_path(entry_path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _matches_cache_identity(
    entry: Dict[str, Any], cache_key: str, command_kind: str, clean_stg: str, root: Path, repo_hash12: str, lane_id: Optional[str],
) -> bool:
    exp_h12, exp_lane = repo_hash12.strip().lower() or repo_path_hash12(root), str(lane_id or "").strip().lower()
    return (
        entry.get("cache_key") == cache_key and entry.get("command_kind") == command_kind
        and str(entry.get("repo_hash12") or "").strip().lower() == exp_h12
        and str(entry.get("lane_id") or "").strip().lower() == exp_lane
        and str(entry.get("staging_manifest_sha256") or "").lower() == clean_stg
    )


def _validate_cache_entry(
    entry: Any, cache_key: str, command_kind: str, clean_stg: str, root: Path, eff_ttl: float, *, repo_hash12: str = "", lane_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    if not isinstance(entry, dict) or not _matches_cache_identity(entry, cache_key, command_kind, clean_stg, root, repo_hash12, lane_id):
        return None
    ok, _reason = _verify_cache_envelope(entry, root, clean_stg, eff_ttl)
    if not ok or _is_entry_expired_subsec(entry, eff_ttl):
        return None
    payload = entry.get("payload")
    return dict(payload) if isinstance(payload, dict) else None


def read_cached_evidence(
    repo_root: Union[str, Path], cache_key: str, *, command_kind: str, staging_manifest_sha256: str = "",
    lane_id: Optional[str] = None, ttl_sec: float = DEFAULT_CACHE_TTL_SEC, verify_holdout: bool = False, no_cache: bool = False,
) -> Optional[Dict[str, Any]]:
    """Legge e verifica fail-closed una entry cache firmata 'cache'; su holdout/no_cache ritorna None."""
    if verify_holdout or no_cache or not is_valid_sha256_hex(cache_key) or (eff_ttl := _normalize_ttl_sec(ttl_sec)) <= 0.0:
        return None
    clean_stg, root = str(staging_manifest_sha256 or "").strip().lower(), Path(repo_root).resolve()
    try:
        repo_dir, repo_h12 = resolve_evidence_cache_dir(root)
    except OSError:
        return None
    entry_path = repo_dir / f"{cache_key}.json"
    with FailClosedNamedMutex(f"Local\\NK_EvidenceCache_{repo_h12}", wait_ms=_CACHE_MUTEX_WAIT_MS):
        if is_reparse_entry(repo_dir) or is_reparse_entry(entry_path) or not entry_path.is_file():
            return None
        payload = _validate_cache_entry(_read_cache_json_strict(entry_path), cache_key, command_kind, clean_stg, root, eff_ttl, repo_hash12=repo_h12, lane_id=lane_id)
        if payload is None:
            unlink_with_retry(entry_path)
            return None
        try:
            os.utime(win_long_path(entry_path), None)
        except OSError:
            pass
        return payload


def _is_write_cache_disabled(cache_key: str, payload: Any, verify_holdout: bool, no_cache: bool, max_entries: int) -> bool:
    if verify_holdout or no_cache or not is_valid_sha256_hex(cache_key) or not isinstance(payload, Mapping):
        return True
    return isinstance(max_entries, bool) or int(max_entries) <= 0


def _write_cache_entry_locked(
    repo_dir: Path, entry_path: Path, envelope: Dict[str, Any], root: Path, clean_stg: str, max_entries: int,
) -> bool:
    if is_reparse_entry(repo_dir) or is_reparse_entry(entry_path):
        return False
    win_long_path(repo_dir).mkdir(parents=True, exist_ok=True)
    if not entry_path.exists():
        _evict_lru_entries(repo_dir, max(0, min(MAX_CACHE_ENTRIES, int(max_entries)) - 1))
    ok, _err = atomic_write_json(entry_path, _sign_cache_envelope(envelope, root, clean_stg), indent=2, ensure_ascii=False, reparse_check=is_reparse_entry)
    return ok


def write_cached_evidence(
    repo_root: Union[str, Path], cache_key: str, payload: Mapping[str, Any], *, command_kind: str,
    staging_manifest_sha256: str = "", lane_id: Optional[str] = None, verify_holdout: bool = False,
    no_cache: bool = False, max_entries: int = MAX_CACHE_ENTRIES,
) -> bool:
    """Scrive atomicamente sotto Named Mutex una entry firmata 'cache'; rifiuta sempre holdout/no_cache."""
    if _is_write_cache_disabled(cache_key, payload, verify_holdout, no_cache, max_entries):
        return False
    clean_stg, root = str(staging_manifest_sha256 or "").strip().lower(), Path(repo_root).resolve()
    try:
        repo_dir, repo_h12 = resolve_evidence_cache_dir(root)
    except OSError:
        return False
    envelope: Dict[str, Any] = {
        "cache_key": cache_key, "command_kind": str(command_kind or "").strip(), "repo_hash12": repo_h12,
        "lane_id": str(lane_id or "").strip().lower(), "staging_manifest_sha256": clean_stg, "payload": dict(payload),
    }
    with FailClosedNamedMutex(f"Local\\NK_EvidenceCache_{repo_h12}", wait_ms=_CACHE_MUTEX_WAIT_MS):
        return _write_cache_entry_locked(repo_dir, repo_dir / f"{cache_key}.json", envelope, root, clean_stg, max_entries)
