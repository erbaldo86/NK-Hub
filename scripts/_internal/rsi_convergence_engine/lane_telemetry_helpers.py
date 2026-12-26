# -*- coding: utf-8 -*-
# [ROLE]: Staging lane resolution, telemetry mutex/chain, HMAC, and GT-14 bundle helpers.
"""Helper lane staging, bundle GT-14, HMAC report esterni e mutex catena telemetria RSI."""

from __future__ import annotations

from contextlib import contextmanager
import importlib.util
import inspect
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple, Union

from _internal.nk_common.command_ledger import verify_report_payload
from _internal.nk_common.io import is_lane_container_entry, is_reparse_entry
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_common.paths import (
    extract_lane_id_from_path,
    resolve_staging_dir,
    validate_lane_id,
)


def _resolve_explicit_audit_dir(
    root: Union[str, Path],
    norm_lane: Optional[str],
    staging_dir: Union[str, Path],
) -> Tuple[Path, Optional[str]]:
    raw_root, stg_p = Path(root), Path(staging_dir)
    raw_cand = stg_p if stg_p.is_absolute() else (raw_root / stg_p)
    if is_reparse_entry(raw_cand) or is_reparse_entry(raw_cand.parent):
        raise OSError(f"Reparse point vietato su staging_dir: {raw_cand}")
    root_res, stg_res = raw_root.resolve(), raw_cand.resolve()
    legacy_stg = (root_res / ".staging").resolve()
    if norm_lane is not None and stg_res == legacy_stg:
        return resolve_staging_dir(root, lane_id=norm_lane)
    if norm_lane is not None and (
        stg_res.is_relative_to(legacy_stg) or extract_lane_id_from_path(stg_res) is not None
    ):
        return resolve_staging_dir(root, lane_id=norm_lane, staging_dir=staging_dir)
    resolved, det_lane = resolve_staging_dir(root, staging_dir=staging_dir)
    return resolved, (norm_lane if norm_lane is not None else det_lane)


def resolve_audit_staging_dir(
    root: Union[str, Path],
    lane_id: Optional[str] = None,
    staging_dir: Optional[Union[str, Path]] = None,
) -> Tuple[Path, Optional[str]]:
    """Risolve (resolved_staging_dir, normalized_lane_id) evitando falsi conflitti
    su eval_stg_dir.
    """
    norm_lane = (
        validate_lane_id(lane_id) if (lane_id is not None and str(lane_id).strip()) else None
    )
    if staging_dir is None or not str(staging_dir).strip():
        return resolve_staging_dir(root, lane_id=norm_lane)
    return _resolve_explicit_audit_dir(root, norm_lane, staging_dir)


def _pick_gt14_temp_dir() -> Path:
    return Path(
        next(
            (v for k in ("TEMP", "TMP", "TMPDIR") if (v := os.environ.get(k))),
            tempfile.gettempdir(),
        )
    )


def resolve_gt14_bundle_path(root: Union[str, Path], lane_id: Optional[str] = None) -> Path:
    """Restituisce %TEMP%/nk_diagnostics/gt14_audit_bundle_<repo_hash12>[_<lane>].json."""
    tmp_base = _pick_gt14_temp_dir()
    h12 = repo_path_hash12(Path(root).resolve())
    suffix = (
        f"_{validate_lane_id(lane_id)}" if (lane_id is not None and str(lane_id).strip()) else ""
    )
    return tmp_base / "nk_diagnostics" / f"gt14_audit_bundle_{h12}{suffix}.json"


def _resolve_telemetry_mutex_root(target: Union[str, Path]) -> Path:
    p = Path(target).resolve()
    if p.name.endswith(".jsonl") or p.suffix == ".jsonl":
        return p.parent.parent if p.parent.name == "nk_tracking" else p.parent
    return p


@contextmanager
def telemetry_file_mutex(target: Union[str, Path], wait_ms: int = 5000) -> Iterator[None]:
    """Mutex cross-platform unificato FailClosedNamedMutex su Local\\NK_Telemetry_<repo_hash12>."""
    mutex_name = f"Local\\NK_Telemetry_{repo_path_hash12(_resolve_telemetry_mutex_root(target))}"
    with FailClosedNamedMutex(mutex_name, wait_ms=wait_ms):
        yield


def verify_external_report_hmac(
    domain: str,
    payload: Dict[str, Any],
    repo_root: Optional[Union[str, Path]] = None,
    *,
    from_file: bool = False,
    require_hmac: bool = False,
    require_hmac_in_memory: bool = False,
) -> Optional[str]:
    """
    Verifica firma HMAC report_signing se presente o obbligatoria su file e opzionalmente in-memory.
    """
    if repo_root is None:
        return None
    if "report_signature" in payload:
        ok, reason = verify_report_payload(domain, payload, repo_root)
        return None if ok else f"{domain.upper()} report HMAC firma invalida: {reason}."
    if require_hmac and from_file:
        return f"{domain.upper()} report su file privo di firma HMAC obbligatoria."
    if require_hmac_in_memory and not from_file:
        return f"{domain.upper()} report in-memory privo di firma HMAC obbligatoria."
    return None


def read_telemetry_lines_locked(tel_file: Union[str, Path], root: Union[str, Path]) -> List[str]:
    """Legge rsi_telemetry.jsonl sotto FailClosedNamedMutex allineato al percorso file target."""
    _ = root
    target_path = Path(tel_file).resolve()
    with telemetry_file_mutex(target_path):
        return (
            target_path.read_text(encoding="utf-8-sig").splitlines() if target_path.exists() else []
        )


def verify_telemetry_chain_locked(
    tel_file: Union[str, Path],
    root: Union[str, Path],
    compute_hash_fn: Callable[[Dict[str, Any]], str],
) -> Tuple[bool, int, str]:
    """Verifica sotto mutex la catena SHA-256 di rsi_telemetry.jsonl."""
    target_path = Path(tel_file).resolve()
    if not target_path.exists():
        return True, 0, "Nessun file telemetrico presente."
    expected_prev, count = "0" * 64, 0
    try:
        for idx, line in enumerate(read_telemetry_lines_locked(target_path, root), start=1):
            clean = line.strip()
            if not clean:
                continue
            data = json.loads(clean)
            if data.get("prev_hash", "") != expected_prev:
                return (
                    False,
                    count,
                    f"Violazione catena alla riga {idx}: prev_hash non corrisponde.",
                )
            computed = compute_hash_fn(data)
            if data.get("record_hash", "") != computed:
                return False, count, f"Violazione integrita alla riga {idx}: record_hash alterato."
            expected_prev = computed
            count += 1
    except (OSError, json.JSONDecodeError, TypeError, KeyError, RuntimeError, TimeoutError) as exc:
        return False, count, f"Errore lettura catena telemetrica: {exc}"
    return True, count, f"Catena SHA-256 integra ({count} record verificati)."


def build_lane_optional_kwargs(
    target_callable: Any,
    base_kw: Dict[str, Any],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    stage_key: str = "staging_dir",
) -> Dict[str, Any]:
    """Aggiunge lane_id e staging_dir/stage_dir solo se accettati dal chiamante."""
    kw = dict(base_kw)
    if lane_id is None and staging_dir is None:
        return kw
    try:
        params = inspect.signature(target_callable).parameters
    except (TypeError, ValueError):
        return kw
    has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if lane_id is not None and (has_kw or "lane_id" in params):
        kw["lane_id"] = lane_id
    if staging_dir is not None and (has_kw or stage_key in params):
        kw[stage_key] = staging_dir
    return kw


def wrap_resolve_candidate(
    resolve_fn: Callable[..., Path],
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> Callable[[Path, str], Path]:
    """Adatta engine._resolve_candidate a firma 2-argomenti preservando lane_id/staging_dir."""
    opt_kw = build_lane_optional_kwargs(resolve_fn, {}, lane_id=lane_id, staging_dir=staging_dir)
    return (lambda r, rel: resolve_fn(r, rel, **opt_kw)) if opt_kw else resolve_fn


def instantiate_with_lane(
    cls_obj: Any,
    root: Path,
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
    stage_key: str = "stage_dir",
) -> Any:
    """Istanzia una classe passando workspace_root e lane_id/stage_dir se supportati."""
    kw = build_lane_optional_kwargs(
        cls_obj,
        {"workspace_root": root},
        lane_id=lane_id,
        staging_dir=staging_dir,
        stage_key=stage_key,
    )
    return cls_obj(**kw)


def _lane_fallback_script_dirs(
    root: Path,
    scripts_dir: Path,
    workspace_root: Path,
    lane_id: Optional[str],
    staging_dir: Optional[Path],
) -> Tuple[Path, ...]:
    has_explicit = bool(
        (lane_id is not None and str(lane_id).strip())
        or (staging_dir is not None and str(staging_dir).strip())
    )
    if has_explicit:
        return (root / "scripts", scripts_dir, workspace_root / "scripts")
    return (
        root / ".staging" / "scripts",
        root / "scripts",
        scripts_dir,
        workspace_root / ".staging" / "scripts",
        workspace_root / "scripts",
    )


def collect_lane_script_dirs(
    root: Path,
    scripts_dir: Path,
    workspace_root: Path,
    *,
    lane_id: Optional[str] = None,
    staging_dir: Optional[Path] = None,
) -> List[Path]:
    """Costruisce la lista ordinata di directory scripts/ privilegiando lane/staging."""
    dirs: List[Path] = []
    if lane_id is not None or staging_dir is not None:
        stg_root, _ = resolve_audit_staging_dir(root, lane_id=lane_id, staging_dir=staging_dir)
        dirs.append(stg_root / "scripts")
    for cand in _lane_fallback_script_dirs(root, scripts_dir, workspace_root, lane_id, staging_dir):
        if cand not in dirs:
            dirs.append(cand)
    return dirs


def is_active_staged_py(py_file: Path, stg_dir: Path, excl_lanes: bool) -> bool:
    """True se py_file e un .py attivo non __pycache__ ne dentro lanes/ in legacy."""
    if not py_file.is_file() or "__pycache__" in py_file.parts:
        return False
    return not (excl_lanes and is_lane_container_entry(py_file.relative_to(stg_dir).parts))


def resolve_staging_with_excl(
    root: Union[str, Path], lane_id: Optional[str] = None
) -> Tuple[Path, Optional[str], bool]:
    """Risolve staging dir, norm_lane e flag esclusione .staging/lanes/ legacy."""
    stg_dir, norm_lane = resolve_audit_staging_dir(root, lane_id=lane_id)
    return stg_dir, norm_lane, bool(norm_lane is None and stg_dir.name == ".staging")


def _try_load_indexer_file(cand_path: Path) -> Optional[Any]:
    if not cand_path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_nk_registry_indexer_shared", str(cand_path))
    if not (spec and spec.loader):
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    cls = getattr(mod, "NKRegistryIndexer", None)
    return cls if (cls is not None and hasattr(cls, "verify_gt14_crit01_governance")) else None


def load_indexer_cls_from_dirs(dirs: List[Path]) -> Optional[Any]:
    """Carica NKRegistryIndexer dal primo nk_session_handoff.py (o legacy) valido in dirs."""
    for d in dirs:
        for fname in ("nk_session_handoff.py", "nk_registry_indexer.py"):
            if (cls := _try_load_indexer_file(d / fname)) is not None:
                return cls
    return None


def build_gt14_raw_bundle(
    root: Path,
    norm_lane: Optional[str],
    target_out: Path,
    elapsed_ms: float,
    probes: Dict[str, Any],
    dast_res: Dict[str, Any],
    with_dast: bool,
    strict_verify: bool,
) -> Dict[str, Any]:
    """Costruisce il dizionario raw del bundle GT-14."""
    keys = (
        "registry_verify",
        "preflight_check",
        "ast_guard",
        "rsi_verify",
        "quality_baseline",
        "dast_overlay",
    )
    all_passed = all(bool(probes[k].get("passed", False)) for k in keys)
    raw: Dict[str, Any] = {
        "passed": all_passed,
        "status": "PASS" if all_passed else "FAIL",
        "workspace_root": str(root),
        "with_dast": with_dast,
        "strict_verify": strict_verify,
        "probes_executed": 5 if dast_res.get("skipped") else 6,
        "bundle_path": str(target_out),
        "elapsed_ms": elapsed_ms,
        "probes": probes,
    }
    if norm_lane is not None:
        raw["lane_id"] = norm_lane
    return raw


__all__ = [
    "_lane_fallback_script_dirs",
    "_pick_gt14_temp_dir",
    "_resolve_explicit_audit_dir",
    "_resolve_telemetry_mutex_root",
    "_try_load_indexer_file",
    "build_gt14_raw_bundle",
    "build_lane_optional_kwargs",
    "collect_lane_script_dirs",
    "instantiate_with_lane",
    "is_active_staged_py",
    "load_indexer_cls_from_dirs",
    "read_telemetry_lines_locked",
    "resolve_audit_staging_dir",
    "resolve_gt14_bundle_path",
    "resolve_staging_with_excl",
    "telemetry_file_mutex",
    "verify_external_report_hmac",
    "verify_telemetry_chain_locked",
    "wrap_resolve_candidate",
]
