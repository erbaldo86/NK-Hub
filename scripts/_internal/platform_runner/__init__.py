# -*- coding: utf-8 -*-
"""Pacchetto interno per platform_runner e helper pure-stdlib di comando, env, Grid TIA, CLI e cache HMAC."""

from __future__ import annotations

import argparse
import inspect
import os
import pkgutil
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common import resolve_facade_attr
from _internal.nk_common.io import compute_staging_manifest_sha256, is_reparse_entry
from _internal.nk_common.nvme_storage_guards import is_cloud_mount_path, is_temp_workspace, repo_path_hash12
from _internal.nk_common.paths import resolve_staging_dir
from _internal.nk_common.project_layout import resolve_project_layout
from _internal.nk_common.tas_ssot_io import (
    build_evidence_cache_key,
    compute_prod_tree_fingerprint,
    hash_sequence,
    read_cached_evidence,
    write_cached_evidence,
)

__path__ = pkgutil.extend_path(__path__, __name__)

__all__ = (
    "_BATCH_ARG_METACHARS",
    "_FACADE_MOD_NAMES",
    "_UNQUOTED_SHELL_METACHARS",
    "_advance_quoted_char",
    "_build_cli_parser",
    "_build_shell_command_target",
    "_build_subprocess_env",
    "_decode_stream_output",
    "_facade_attr",
    "_normalize_python_command",
    "_prepare_argv_no_shell",
    "_resolve_grid_isolated_targets",
    "_tokenize_command_no_shell",
    "_validate_argv_safety",
    "is_holdout_target",
    "run_cleanup_dev_servers_cli",
    "run_grid_selector_cli",
    "run_pytest_isolated_with_cache",
)

_FACADE_MOD_NAMES: Tuple[str, ...] = (
    "platform_runner",
    "scripts.platform_runner",
)

_UNQUOTED_SHELL_METACHARS = frozenset({"&", "|", ";", ">", "<", "`", "\n", "\r", "\x00"})
_BATCH_ARG_METACHARS = frozenset({"&", "|", ">", "<", "`", "\n", "\r", "\x00"})
_HOLDOUT_TOKENS: Tuple[str, ...] = (
    "holdout",
    "oracle_holdout",
    "evals",
    "benchmark_suite",
    "canary",
    "skill_golden_eval_set",
)
_PREVIEW_MIRROR_PREFIXES: Tuple[str, ...] = ("nk_ap_preview_", "nk_preview_", "ap_preview_")


def _temp_relative_parts(resolved: Path) -> Tuple[str, ...]:
    roots = [Path(tempfile.gettempdir()).resolve()] + [
        Path(v).resolve() for k in ("TEMP", "TMP", "TMPDIR") if (v := os.environ.get(k, "").strip())
    ]
    if la := os.environ.get("LOCALAPPDATA", "").strip():
        roots.append((Path(la) / "Temp").resolve())
    matched = [r for r in roots if resolved.is_relative_to(r)]
    if not matched:
        return ()
    deepest = max(matched, key=lambda r: len(r.parts))
    return resolved.relative_to(deepest).parts


def _is_preview_temp_mirror(ws_root: Path) -> bool:
    """True se ws_root e un preview mirror effimero in TEMP (MINOR-R3-02)."""
    resolved = Path(ws_root).resolve()
    if not is_temp_workspace(resolved) or is_cloud_mount_path(resolved):
        return False
    return any(
        (low := part.lower()).startswith(pfx) and len(low) > len(pfx)
        for part in _temp_relative_parts(resolved)
        for pfx in _PREVIEW_MIRROR_PREFIXES
    )


def _facade_attr(attr_name: str, default: Any) -> Any:
    """Delega la risoluzione degli attributi della facciata a facade_boot."""
    return resolve_facade_attr(_FACADE_MOD_NAMES, attr_name, default)


def _normalize_python_command(cmd: Union[str, Sequence[str]]) -> Union[str, List[str]]:
    """Aggiunge il flag -u alle invocazioni Python sia in formato lista sia stringa."""
    if isinstance(cmd, (list, tuple)):
        cmd_list = list(cmd)
        if len(cmd_list) > 0 and (Path(str(cmd_list[0])).stem.lower() in ("python", "python3", "py") or str(cmd_list[0]) == sys.executable):
            if "-u" not in cmd_list[1:3]:
                cmd_list.insert(1, "-u")
        elif len(cmd_list) > 0 and str(cmd_list[0]).lower() == "pytest":
            cmd_list = [sys.executable, "-u", "-m", "pytest"] + cmd_list[1:]
        return cmd_list
    if isinstance(cmd, str):
        clean = cmd.strip()
        if clean == "pytest" or clean.startswith("pytest "):
            return f'"{sys.executable}" -u -m pytest {clean[6:].strip()}'.strip()
        exe_escaped = re.escape(sys.executable)
        pattern = rf'^("{exe_escaped}"|{exe_escaped}|python3(?:\.exe)?|python(?:\.exe)?)\s+(?!-u\b)(.+)$'
        match = re.match(pattern, clean, flags=re.IGNORECASE)
        if match:
            return f"{match.group(1)} -u {match.group(2)}"
    return cmd


def _advance_quoted_char(
    cmd_str: str, i: int, n: int, quote_char: str, buf: List[str]
) -> Tuple[int, Optional[str]]:
    """Consuma un carattere in sezione quotata gestendo escape \" e chiusura quote."""
    ch = cmd_str[i]
    if ch == "\\" and quote_char == '"' and (i + 1) < n and cmd_str[i + 1] == '"':
        buf.append('"')
        return i + 2, quote_char
    if ch == quote_char:
        return i + 1, None
    buf.append(ch)
    return i + 1, quote_char


def _tokenize_command_no_shell(cmd_str: str) -> List[str]:
    """Suddivide una stringa comando senza shell preservando percorsi Windows, parentesi e .exe."""
    if "\x00" in cmd_str:
        raise ValueError("Null byte rilevato nel comando.")
    tokens: List[str] = []
    buf: List[str] = []
    quote_char: Optional[str] = None
    in_token, i, n = False, 0, len(cmd_str)
    while i < n:
        ch = cmd_str[i]
        if quote_char is not None:
            i, quote_char = _advance_quoted_char(cmd_str, i, n, quote_char, buf)
            continue
        if ch in ('"', "'"):
            quote_char, in_token, i = ch, True, i + 1
            continue
        if ch in _UNQUOTED_SHELL_METACHARS:
            raise ValueError(f"Metacarattere shell non quotato vietato ({ch!r}) con use_shell=False.")
        if ch == "$" and (i + 1) < n and cmd_str[i + 1] == "(":
            raise ValueError("Sostituzione comando '$()' vietata con use_shell=False.")
        if ch.isspace():
            if in_token:
                tokens.append("".join(buf))
                buf.clear()
                in_token = False
            i += 1
            continue
        in_token = True
        buf.append(ch)
        i += 1
    if quote_char is not None:
        raise ValueError("Virgolette non bilanciate nella stringa comando.")
    if in_token:
        tokens.append("".join(buf))
    return tokens


def _validate_argv_safety(argv: List[str]) -> None:
    """Valida assenza di null byte e metacaratteri batch negli argomenti."""
    for arg in argv[1:]:
        if "\x00" in arg:
            raise ValueError("Null byte vietato negli argomenti del comando.")
    if argv[0].lower().endswith((".bat", ".cmd")):
        for arg in argv[1:]:
            if any(mc in arg for mc in _BATCH_ARG_METACHARS):
                raise ValueError("Metacaratteri potenzialmente pericolosi rilevati negli argomenti per script .bat/.cmd.")


def _prepare_argv_no_shell(normalized_cmd: Union[str, Sequence[str]], run_env: Dict[str, str]) -> List[str]:
    """Valida e risolve l'eseguibile tramite shutil.which senza forzare shell=True su .bat/.cmd."""
    argv = _tokenize_command_no_shell(normalized_cmd) if isinstance(normalized_cmd, str) else [str(part) for part in normalized_cmd]
    if not argv or not argv[0].strip():
        raise ValueError("Comando vuoto non valido.")
    exe = argv[0]
    if any(c in exe for c in ("\x00", "\n", "\r")):
        raise ValueError("Caratteri di controllo vietati in cmd[0].")
    if not Path(exe).is_file():
        if resolved_exe := shutil.which(exe, path=run_env.get("PATH")):
            argv[0] = resolved_exe
    _validate_argv_safety(argv)
    return argv


def _decode_stream_output(raw: Union[str, bytes, None]) -> str:
    """Decodifica lo stream stdout/stderr in stringa UTF-8."""
    if isinstance(raw, str):
        return raw
    return raw.decode("utf-8", errors="replace") if raw else ""


def _build_subprocess_env(env: Optional[Dict[str, str]], replace_env: bool) -> Dict[str, str]:
    """Costruisce l'ambiente del sottoprocesso preservando o sostituendo os.environ."""
    if replace_env and env is not None:
        run_env = dict(env)
    else:
        run_env = dict(os.environ)
        if env is not None:
            run_env.update(env)
    run_env["PYTHONIOENCODING"] = "utf-8"
    run_env["PYTHONUTF8"] = "1"
    run_env["PYTHONUNBUFFERED"] = "1"
    return run_env


def _build_shell_command_target(normalized_cmd: Union[str, Sequence[str]]) -> str:
    """Costruisce e valida la stringa comando per esecuzioni con use_shell=True."""
    if isinstance(normalized_cmd, str):
        raw_shell_str = normalized_cmd
    elif sys.platform == "win32":
        raw_shell_str = subprocess.list2cmdline([str(x) for x in normalized_cmd])
    else:
        raw_shell_str = shlex.join([str(x) for x in normalized_cmd])
    if any(c in raw_shell_str for c in ("\x00", "\n", "\r")):
        raise ValueError("Caratteri di controllo vietati in modalita shell.")
    return raw_shell_str


def _resolve_default_pytest_targets(
    raw_targets: Tuple[str, ...], ws_root: Path, *, staging_dir: Optional[Path] = None,
) -> Tuple[str, ...]:
    if raw_targets == ("tests",):
        if py_tests_dir := resolve_project_layout(ws_root, staging_dir=staging_dir).get("python_tests_dir"):
            return (py_tests_dir,)
    return raw_targets


def _resolve_grid_isolated_targets(
    args: object, ws_root: Path, extra_args: Tuple[str, ...]
) -> Tuple[Tuple[str, ...], Optional[dict]]:
    """Risolve i target tramite Grid TIA se --grid-tier o --full-grid sono attivi."""
    if getattr(args, "external_app", False):
        raw_targets = tuple(getattr(args, "targets", None) or ("tests",))
        stg_dir = _resolve_safe_stg_dir(ws_root, getattr(args, "lane_id", None)) if (getattr(args, "overlay_staging", False) or getattr(args, "lane_id", None)) else None
        return _resolve_default_pytest_targets(raw_targets, ws_root, staging_dir=stg_dir), None
    full_grid = bool(getattr(args, "full_grid", False))
    grid_tier = getattr(args, "grid_tier", None) or ("T3" if full_grid else None)
    if not grid_tier:
        raw_targets = tuple(getattr(args, "targets", None) or ("tests",))
        stg_dir = _resolve_safe_stg_dir(ws_root, getattr(args, "lane_id", None)) if (getattr(args, "overlay_staging", False) or getattr(args, "lane_id", None)) else None
        return _resolve_default_pytest_targets(raw_targets, ws_root, staging_dir=stg_dir), None
    if any(a == "-k" or a.startswith("-k") or a == "--deselect" or a.startswith("--deselect=") for a in extra_args):
        raise ValueError("Parametri -k/--deselect vietati con --grid-tier / --full-grid (deselection=0 obbligatorio).")
    manifest_path = ws_root / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json"
    if not manifest_path.is_file():
        changed = [str(c).replace("\\", "/") for c in (getattr(args, "changed", None) or ()) if c]
        picked: List[str] = []
        if (ws_root / "tests" / "test_g0_p0_fast.py").is_file():
            picked.append("tests/test_g0_p0_fast.py")
        for c in changed:
            if c.startswith("tests/") and c.endswith(".py") and (ws_root / c).is_file() and c not in picked:
                picked.append(c)
        if not picked or grid_tier == "T3":
            picked = ["tests"]
        return tuple(picked), {"tier": grid_tier, "mode": "leancore_fallback", "target_test_files": picked, "changed": changed}
    from _internal.nk_common.grid_tia import select_grid_targets
    plan = select_grid_targets(
        ws_root, list(getattr(args, "changed", None) or ()),
        tier=grid_tier, lane_id=getattr(args, "lane_id", None), include_stress=(grid_tier == "T3" and full_grid),
    )
    return plan.target_test_files, plan.model_dump()


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser argparse per la CLI di platform_runner."""
    parser = argparse.ArgumentParser(description="NK Hub Generation Universal Platform Runner 1.0.0-Generation")
    parser.add_argument("--cmd", type=str, required=False, default=None, help="Comando da eseguire in ambiente UTF-8 unbuffered")
    parser.add_argument("--cwd", type=str, default=None, help="Cartella di lavoro opzionale")
    parser.add_argument("--timeout", type=float, default=None, help="Timeout di esecuzione in secondi")
    parser.add_argument("--no-capture", action="store_true", help="Disabilita la cattura di stdout e stderr")
    parser.add_argument("--pytest-isolated", action="store_true", help="Esegue pytest in mirror NVMe detached su TEMP")
    parser.add_argument("--targets", nargs="+", default=["tests"], help="Percorsi target pytest da eseguire in isolamento")
    parser.add_argument("--grid-tier", choices=("T1", "T2", "T3"), default=None, help="Selezione selettiva Grid TIA T1/T2/T3")
    parser.add_argument("--changed", nargs="*", default=None, help="Percorsi modificati per calcolo Grid TIA")
    parser.add_argument("--full-grid", action="store_true", help="Forza esecuzione di tutte le 7 griglie + stress T3")
    parser.add_argument("--workspace-root", type=str, default=None, help="Radice del workspace da replicare su NVMe")
    parser.add_argument("--coverage", "--with-coverage", dest="coverage", action="store_true", help="Abilita la raccolta coverage con pytest-cov")
    parser.add_argument("--cov-json-out", type=str, default=None, help="Esporta atomicamente cov.json via os.replace")
    parser.add_argument("--skip-mirror", action="store_true", help="Salta copia mirror per workspace gia in TEMP")
    parser.add_argument("--overlay-staging", action="store_true", help="Sovrappone .staging/ su produzione nel mirror")
    parser.add_argument("--lane-id", type=str, default=None, help="Lane di staging isolata in .staging/lanes/<id>/")
    parser.add_argument("--pytest-args", type=str, default=None, help="Argomenti extra passati a pytest")
    parser.add_argument("--use-evidence-cache", action="store_true", help="Abilita evidence cache HMAC per --pytest-isolated")
    parser.add_argument("--no-cache", action="store_true", help="Disabilita lettura e scrittura evidence cache")
    parser.add_argument("--verify-holdout", action="store_true", help="Verifica holdout disabilitando read/write evidence cache")
    parser.add_argument("--json", action="store_true", help="Stampa il risultato isolato in formato JSON")
    parser.add_argument("--cleanup-dev-servers", action="store_true", help="Bonifica server di sviluppo workspace e gestisce lease")
    parser.add_argument("--lease-op", choices=("register", "release", "list"), default=None, help="Operazione lease runtime (--cleanup-dev-servers)")
    parser.add_argument("--pid", type=int, default=None, help="PID processo target per --lease-op register")
    parser.add_argument("--strict-scope", action="store_true", help="Limita bonifica al solo workspace-root (--cleanup-dev-servers)")
    parser.add_argument("--ports", type=str, default=None, help="Porte CSV da bonificare (--cleanup-dev-servers)")
    parser.add_argument("--dry-run", action="store_true", help="Elenca PID senza terminarli (--cleanup-dev-servers)")
    parser.add_argument("--grid-select", action="store_true", help="Seleziona target Grid TIA T1/T2/T3")
    parser.add_argument("--check-grid-caps", "--check-caps", dest="check_grid_caps", action="store_true", help="Verifica cap <= 150/griglia, P0 <= 30 e contratti")
    parser.add_argument("--from-staging", action="store_true", help="Rileva file modificati in .staging/[lanes/<id>/] per --grid-select")
    parser.add_argument("--tier", choices=("T1", "T2", "T3"), default="T1", help="Livello esecuzione T1/T2/T3 (--grid-select)")
    parser.add_argument("--include-stress", action="store_true", help="Include test L3 tests/stress/ su T3 (--grid-select)")
    parser.add_argument("--external-app", action="store_true", help="Modalita app esterna (NK Proget/Locale/*): salta contratti/cap Hub")
    return parser


def run_cleanup_dev_servers_cli(args: Any) -> int:
    """Delega --cleanup-dev-servers / --lease-op a _internal.safe_cleanup_dev_servers."""
    import importlib

    sub_argv: List[str] = []
    for attr, flag in (("workspace_root", "--workspace-root"), ("lane_id", "--lane-id"), ("lease_op", "--lease-op"), ("pid", "--pid"), ("ports", "--ports")):
        if (val := getattr(args, attr, None)) is not None:
            sub_argv.extend([flag, str(val)])
    for attr, flag in (("strict_scope", "--strict-scope"), ("dry_run", "--dry-run"), ("json", "--json")):
        if getattr(args, attr, False):
            sub_argv.append(flag)
    return int(importlib.import_module("_internal.safe_cleanup_dev_servers").main(sub_argv))


def _collect_staged_changed_grid(ws_root: Path, lane_id: Optional[str]) -> List[str]:
    from _internal.nk_common.paths import validate_lane_id

    clean_lane = validate_lane_id(lane_id) if (lane_id is not None and str(lane_id).strip()) else None
    stg_dir, _ = resolve_staging_dir(ws_root, lane_id=clean_lane)
    if not stg_dir.is_dir():
        return []
    excl_lanes = clean_lane is None and stg_dir.name == ".staging"
    out: List[str] = []
    for p in sorted(stg_dir.rglob("*")):
        if not p.is_file() or p.name in (".gitkeep", ".deleted_files.json") or "__pycache__" in p.parts:
            continue
        rel = p.relative_to(stg_dir).as_posix()
        if not (excl_lanes and rel.startswith("lanes/")):
            out.append(rel)
    return out


def run_grid_selector_cli(args: Any, default_ws_root: Path) -> int:
    """Esegue --grid-select e --check-grid-caps / --check-caps tramite grid_tia."""
    import json
    from _internal.nk_common.grid_tia import audit_grid_caps, select_grid_targets

    ws_arg = getattr(args, "workspace_root", None)
    ws_root = Path(ws_arg).resolve() if ws_arg else Path(default_ws_root).resolve()
    lane_id = getattr(args, "lane_id", None)
    as_json = bool(getattr(args, "json", False))
    if getattr(args, "external_app", False):
        layout = resolve_project_layout(ws_root)
        tests_dir = str(layout.get("python_tests_dir") or "tests")
        out = {"passed": True, "external_app": True, "workspace_root": str(ws_root), "project_type": layout.get("project_type", "external"), "target_test_files": [tests_dir] if (ws_root / tests_dir).exists() else []}
        print(json.dumps(out, indent=2) if as_json else f"[EXTERNAL-APP] root={ws_root} tests={out['target_test_files']}")
        return 0
    if getattr(args, "check_grid_caps", False):
        rep = audit_grid_caps(ws_root, lane_id=lane_id)
        print(rep.model_dump_json(indent=2) if as_json else f"[GRID-CAPS] passed={rep.passed} total={rep.total_tests} p0={rep.p0_count} contracts={rep.contracts_covered}/{rep.contracts_total}")
        return 0 if rep.passed else 1
    changed = list(getattr(args, "changed", None) or ())
    if getattr(args, "from_staging", False):
        changed.extend(_collect_staged_changed_grid(ws_root, lane_id))
    plan = select_grid_targets(ws_root, changed, tier=getattr(args, "tier", "T1") or "T1", lane_id=lane_id, include_stress=bool(getattr(args, "include_stress", False)))
    print(plan.model_dump_json(indent=2) if as_json else f"[GRID-TIA] tier={plan.tier} mode={plan.mode} grids={list(plan.impacted_grids)} files={len(plan.target_test_files)}")
    return 0


def _has_holdout_token(norm_path: str) -> bool:
    return any(tok in norm_path for tok in _HOLDOUT_TOKENS)


def _tree_has_holdout_path(base_root: Path, cand: Path) -> bool:
    if is_reparse_entry(cand):
        return False
    if cand.is_file():
        return _has_holdout_token(cand.relative_to(base_root).as_posix().lower())
    if not cand.is_dir():
        return False
    for cur_dir, dirs, files in os.walk(cand, followlinks=False):
        cur_p = Path(cur_dir)
        dirs[:] = [d for d in dirs if d != "__pycache__" and not is_reparse_entry(cur_p / d)]
        for name in files:
            if not name.endswith(".py"):
                continue
            item_p = cur_p / name
            if not is_reparse_entry(item_p) and _has_holdout_token(item_p.relative_to(base_root).as_posix().lower()):
                return True
    return False


def _resolve_safe_stg_dir(ws_root: Path, lane_id: Optional[str]) -> Optional[Path]:
    try:
        stg_dir, _ = resolve_staging_dir(ws_root, lane_id=lane_id)
        return stg_dir
    except (OSError, ValueError):
        return None


def _target_matches_holdout_on_disk(raw_t: str, roots: Tuple[Path, ...]) -> bool:
    clean_t = str(raw_t or "").split("::", 1)[0].strip()
    if not clean_t:
        return False
    for base in roots:
        cand = (base / clean_t).resolve()
        if (cand == base or cand.is_relative_to(base)) and _tree_has_holdout_path(base, cand):
            return True
    return False


def _any_expanded_target_holdout(targets: Sequence[str], ws_root: Path, lane_id: Optional[str]) -> bool:
    root_res = Path(ws_root).resolve()
    stg_dir = _resolve_safe_stg_dir(root_res, lane_id)
    roots: Tuple[Path, ...] = (root_res, stg_dir) if stg_dir is not None else (root_res,)
    return any(_target_matches_holdout_on_disk(raw_t, roots) for raw_t in targets)


def is_holdout_target(
    targets: Sequence[str],
    extra_args: Sequence[str] = (),
    *,
    ws_root: Optional[Path] = None,
    lane_id: Optional[str] = None,
) -> bool:
    """True se almeno un target (o path espanso su disco) o argomento richiama holdout/evals."""
    for item in (*targets, *extra_args):
        if _has_holdout_token(str(item or "").replace("\\", "/").lower()):
            return True
    return ws_root is not None and _any_expanded_target_holdout(targets, ws_root, lane_id)


def _compute_runner_staging_sha(
    ws_root: Path, apply_overlay: bool, lane_id: Optional[str]
) -> Tuple[str, bool]:
    _ = apply_overlay
    try:
        stg_dir, norm_lane = resolve_staging_dir(ws_root, lane_id=lane_id)
        excl = norm_lane is None and stg_dir.name == ".staging"
        sha = compute_staging_manifest_sha256(stg_dir, exclude_lanes=excl) if stg_dir.exists() else ""
        return sha, True
    except (OSError, ValueError):
        return "", False


def _build_runner_cache_key(
    ws_root: Path,
    targets_tup: Tuple[str, ...],
    extra_args: Tuple[str, ...],
    coverage: bool,
    apply_overlay: bool,
    lane_id: Optional[str],
    stg_sha: str,
) -> str:
    args_tokens = [
        *extra_args,
        f"cov={bool(coverage)}",
        f"overlay={bool(apply_overlay)}",
        f"addopts={os.environ.get('PYTEST_ADDOPTS', '')}",
        f"workers={os.environ.get('NK_PYTEST_WORKERS', '')}",
        f"model_profile={os.environ.get('NK_MODEL_PROFILE', '')}",
    ]
    return build_evidence_cache_key(
        repo_hash12=repo_path_hash12(ws_root),
        lane_id=lane_id,
        staging_manifest_sha256=stg_sha,
        command_kind="pytest_isolated",
        targets_hash=hash_sequence(targets_tup),
        args_hash=hash_sequence(args_tokens),
        profile="pytest",
        prod_tree_fingerprint=compute_prod_tree_fingerprint(ws_root),
    )


def _resolve_runner_cache_ctx(
    args: object,
    ws_root: Path,
    targets_tup: Tuple[str, ...],
    extra_args: Tuple[str, ...],
    coverage: bool,
    apply_overlay: bool,
    lane_id: Optional[str],
) -> Tuple[bool, bool, str, str]:
    use_cache = bool(getattr(args, "use_evidence_cache", False))
    holdout_blocked = bool(getattr(args, "verify_holdout", False)) or is_holdout_target(
        targets_tup, extra_args, ws_root=ws_root, lane_id=lane_id
    )
    no_cache = bool(getattr(args, "no_cache", False)) or holdout_blocked or not use_cache
    if no_cache:
        return True, holdout_blocked, "", ""
    stg_sha, hash_ok = _compute_runner_staging_sha(ws_root, apply_overlay, lane_id)
    if not hash_ok:
        return True, holdout_blocked, "", ""
    cache_key = _build_runner_cache_key(ws_root, targets_tup, extra_args, coverage, apply_overlay, lane_id, stg_sha)
    return False, holdout_blocked, stg_sha, cache_key


def _invoke_detached_pytest(
    run_fn: Callable[..., Dict[str, Any]],
    base_kw: Dict[str, Any],
    *,
    cov_json_out: Optional[Path],
    skip_mirror: bool,
) -> Dict[str, Any]:
    """Inoltra cov_json_out e skip_mirror solo se accettati da run_fn (retrocompatibilita stub)."""
    eff_kw = dict(base_kw)
    try:
        params = inspect.signature(run_fn).parameters
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        params, has_varkw = {}, False
    if cov_json_out is not None and (has_varkw or "cov_json_out" in params):
        eff_kw["cov_json_out"] = cov_json_out
    if skip_mirror and (has_varkw or "skip_mirror" in params):
        eff_kw["skip_mirror"] = True
    return run_fn(**eff_kw)


def _resolve_preview_and_cov_opts(
    args: object, ws_root: Path, apply_overlay: bool, lane_id: Optional[str],
) -> Tuple[Optional[Path], bool, bool]:
    raw_cov_out = getattr(args, "cov_json_out", None)
    cov_json_out = Path(raw_cov_out) if raw_cov_out else None
    is_temp_preview = _is_preview_temp_mirror(ws_root) and not apply_overlay and not lane_id
    eff_skip_mirror = bool(getattr(args, "skip_mirror", False)) or is_temp_preview
    force_no_cache = eff_skip_mirror or (cov_json_out is not None)
    return cov_json_out, eff_skip_mirror, force_no_cache


def _maybe_add_backend_pythonpath(ws_root: Path, eff_targets: Tuple[str, ...], extra_args: Tuple[str, ...]) -> Tuple[str, ...]:
    if (ws_root / "backend").is_dir() and any(str(t).startswith("backend") for t in eff_targets) and not any("pythonpath" in str(a) for a in extra_args):
        return (*extra_args, "-o", "pythonpath=backend")
    return extra_args


def run_pytest_isolated_with_cache(
    args: object,
    ws_root: Path,
    targets_tup: Tuple[str, ...],
    extra_args: Tuple[str, ...],
    run_fn: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    """Esegue run_detached_pytest usando evidence cache HMAC solo se opt-in, no holdout e exit_code==0."""
    timeout_val = getattr(args, "timeout", None)
    coverage = bool(getattr(args, "coverage", False))
    eff_timeout = float(timeout_val) if timeout_val is not None else (300.0 if coverage else 180.0)
    apply_overlay = bool(getattr(args, "overlay_staging", False))
    lane_id = getattr(args, "lane_id", None)
    cov_json_out, eff_skip_mirror, force_no_cache = _resolve_preview_and_cov_opts(args, ws_root, apply_overlay, lane_id)
    stg_dir = _resolve_safe_stg_dir(ws_root, lane_id) if (apply_overlay or lane_id) else None
    eff_targets = _resolve_default_pytest_targets(tuple(targets_tup), ws_root, staging_dir=stg_dir)
    eff_extra = _maybe_add_backend_pythonpath(ws_root, eff_targets, extra_args)
    no_cache, holdout_blocked, stg_sha, cache_key = _resolve_runner_cache_ctx(
        args, ws_root, eff_targets, eff_extra, coverage, apply_overlay, lane_id
    )
    no_cache = no_cache or force_no_cache
    if not no_cache:
        cached = read_cached_evidence(
            ws_root, cache_key, command_kind="pytest_isolated",
            staging_manifest_sha256=stg_sha, lane_id=lane_id, verify_holdout=holdout_blocked, no_cache=no_cache,
        )
        if isinstance(cached, dict) and int(cached.get("exit_code", 1)) == 0 and bool(cached.get("success", False)):
            out = dict(cached)
            out["cache_hit"] = True
            return out

    res = _invoke_detached_pytest(
        run_fn,
        {
            "workspace_root": ws_root, "targets": eff_targets, "extra_args": eff_extra,
            "timeout_sec": eff_timeout, "coverage": coverage, "apply_overlay": apply_overlay, "lane_id": lane_id,
        },
        cov_json_out=cov_json_out,
        skip_mirror=eff_skip_mirror,
    )
    if not no_cache and int(res.get("exit_code", 1)) == 0 and bool(res.get("success", False)):
        write_cached_evidence(
            ws_root, cache_key, res, command_kind="pytest_isolated",
            staging_manifest_sha256=stg_sha, lane_id=lane_id, verify_holdout=holdout_blocked, no_cache=no_cache,
        )
    return res
