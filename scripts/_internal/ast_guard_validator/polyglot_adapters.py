# [ROLE]: Non-mutating polyglot static adapters (ruff, mypy, tsc, eslint) and FE-MAX-LOC guard.
"""Adapter polyglot non-mutanti (ruff, mypy, tsc, eslint) e guardia FE-MAX-LOC."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.ast_guard_validator.appsec_engine import _resolve_python_tool_bin
from _internal.ast_guard_validator.quality_diff_rules import QualityDiffViolation
from _internal.nk_common.io import is_reparse_entry, read_json_safe
from _internal.nk_common.paths import strip_staging_rel_parts
from _internal.nk_common.project_layout import resolve_frontend_dir

_ADAPTER_SPECS: Dict[str, Tuple[str, ...]] = {
    "ruff": ("check", "--output-format=json"),
    "mypy": ("--no-error-summary", "."),
    "tsc": ("--noEmit",),
    "eslint": ("--format=json", "."),
}
_JS_TOOLS = frozenset(("tsc", "eslint"))
_PY_TOOLS = ("ruff", "mypy")
_SKIP_DIRS = frozenset(
    ("node_modules", ".next", "dist", "build", "__pycache__", ".git", ".venv", ".staging", ".wal")
)
_DEFAULT_FE_MAX_LOC = 600
_GLOB_TOKEN_RE = re.compile(r"\*\*/|\*\*|\*|\?")
_GLOB_TOKEN_MAP: Dict[str, str] = {
    "**/": "(?:.*/)?",
    "**": ".*",
    "*": "[^/]*",
    "?": "[^/]",
}


def _resolve_fe_dir_opt(project_dir: Path) -> Optional[Path]:
    proj = Path(project_dir)
    fe = resolve_frontend_dir(proj)
    return Path(fe) if fe is not None else None


def _resolve_js_bin_candidate(cand: Path, nm_res: Path) -> Optional[str]:
    """Valida un candidato in node_modules/.bin rifiutando reparse esterni a node_modules."""
    if not is_reparse_entry(cand):
        return str(cand) if cand.is_file() else None
    if not cand.is_symlink():
        return None
    try:
        resolved = cand.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return str(cand) if (resolved.is_file() and resolved.is_relative_to(nm_res)) else None


def _find_js_bin_in_dir(bdir: Path, names: Tuple[str, ...]) -> Optional[str]:
    """Cerca il primo binario valido in bdir/node_modules/.bin."""
    nm_dir = bdir / "node_modules"
    bin_dir = nm_dir / ".bin"
    if not bin_dir.is_dir() or is_reparse_entry(nm_dir) or is_reparse_entry(bin_dir):
        return None
    nm_res = nm_dir.resolve()
    for nm in names:
        if (found := _resolve_js_bin_candidate(bin_dir / nm, nm_res)) is not None:
            return found
    return None


def _resolve_js_adapter_binary(tool_name: str, proj: Path) -> Optional[str]:
    """Risolve un adapter JS/TS (tsc, eslint) in frontend_dir o project_dir."""
    fe_dir = _resolve_fe_dir_opt(proj)
    base_dirs = (fe_dir, proj) if (fe_dir is not None and fe_dir != proj) else (proj,)
    names = (f"{tool_name}.cmd", tool_name) if os.name == "nt" else (tool_name,)
    for bdir in base_dirs:
        if (found := _find_js_bin_in_dir(bdir, names)) is not None:
            return found
    return None


def resolve_adapter_binary(tool_name: str, project_dir: Path) -> Optional[str]:
    """Risolve il binario locale non-reparse o di sistema per tool_name."""
    if tool_name not in _ADAPTER_SPECS:
        raise ValueError(f"Adapter polyglot non supportato: {tool_name!r}")
    if tool_name in _JS_TOOLS:
        if (local_js := _resolve_js_adapter_binary(tool_name, Path(project_dir))) is not None:
            return local_js
    return _resolve_python_tool_bin(tool_name)


def _default_run_adapter(cmd: List[str], *, cwd: Path, timeout_sec: float) -> Any:
    return subprocess.run(
        cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout_sec, shell=False
    )


def run_polyglot_adapter(
    tool_name: str,
    project_dir: Path,
    *,
    run_sub_fn: Any = None,
    timeout_sec: float = 30.0,
) -> Dict[str, Any]:
    """Esegue un adapter statico con TOOL_MISSING (passed=None) onesto se il binario manca."""
    proj = Path(project_dir)
    binary = resolve_adapter_binary(tool_name, proj)
    if not binary and run_sub_fn is None:
        return {
            "status": "TOOL_MISSING",
            "passed": None,
            "executed": False,
            "tool": tool_name,
            "reason": "binary_missing",
        }
    cwd = (_resolve_fe_dir_opt(proj) or proj) if tool_name in _JS_TOOLS else proj
    cmd = [binary or tool_name, *_ADAPTER_SPECS[tool_name]]
    try:
        proc = (run_sub_fn or _default_run_adapter)(
            cmd, cwd=cwd, timeout_sec=max(1.0, float(timeout_sec))
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "UNVERIFIED",
            "passed": None,
            "executed": False,
            "tool": tool_name,
            "reason": type(exc).__name__,
        }
    rc = int(getattr(proc, "returncode", 1))
    return {
        "tool": tool_name,
        "executed": True,
        "status": "PASS" if rc == 0 else "FAIL",
        "passed": rc == 0,
        "exit_code": rc,
        "stdout": str(getattr(proc, "stdout", "") or "")[:1024],
    }


def _has_python_files(project_dir: Path) -> bool:
    if not project_dir.is_dir() or is_reparse_entry(project_dir):
        return False
    for walk_root, dirs, files in os.walk(project_dir, followlinks=False):
        wp = Path(walk_root)
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not is_reparse_entry(wp / d))
        if any(fn.endswith(".py") and not is_reparse_entry(wp / fn) for fn in files):
            return True
    return False


def _has_typescript_project(fe_dir: Path, project_dir: Path) -> bool:
    if (fe_dir / "tsconfig.json").is_file() or (project_dir / "tsconfig.json").is_file():
        return True
    for base in dict.fromkeys((fe_dir, project_dir)):
        if not base.is_dir() or is_reparse_entry(base):
            continue
        for walk_root, dirs, files in os.walk(base, followlinks=False):
            wp = Path(walk_root)
            dirs[:] = sorted(
                d for d in dirs if d not in _SKIP_DIRS and not is_reparse_entry(wp / d)
            )
            if any(
                fn.lower().endswith((".ts", ".tsx")) and not is_reparse_entry(wp / fn)
                for fn in files
            ):
                return True
    return False


def _build_polyglot_suite_result(
    tool_results: Dict[str, Dict[str, Any]],
    status: str,
    passed: Optional[bool],
    unverified: List[str],
    failed: List[str],
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "executed": any(bool(r.get("executed")) for r in tool_results.values()),
        "status": status,
        "passed": passed,
        "tools": tool_results,
        "unverified_tools": unverified,
        "failed_tools": failed,
    }
    if unverified and any(tool_results[t].get("status") == "TOOL_MISSING" for t in unverified):
        out["reason"] = "TOOL_MISSING"
    return out


def _select_default_polyglot_tools(proj: Path) -> List[str]:
    selected: List[str] = []
    if _has_python_files(proj):
        selected.extend(_PY_TOOLS)
    fe_dir = _resolve_fe_dir_opt(proj)
    if fe_dir is not None and (fe_dir / "package.json").is_file():
        if _has_typescript_project(fe_dir, proj):
            selected.append("tsc")
        selected.append("eslint")
    return selected


def run_polyglot_lint_suite(
    project_dir: Path,
    *,
    tools: Optional[Sequence[str]] = None,
    strict: bool = False,
    run_sub_fn: Any = None,
    timeout_sec: float = 30.0,
) -> Dict[str, Any]:
    """Esegue ruff/mypy/tsc/eslint sui linguaggi presenti con verdetto onesto a 3 stati."""
    proj = Path(project_dir)
    selected = list(tools) if tools is not None else _select_default_polyglot_tools(proj)
    if not selected:
        return {
            "executed": False,
            "status": "UNVERIFIED" if not strict else "FAIL",
            "passed": None if not strict else False,
            "reason": "no_applicable_languages",
            "tools": {},
            "unverified_tools": [],
        }
    tool_results = {
        t: run_polyglot_adapter(t, proj, run_sub_fn=run_sub_fn, timeout_sec=timeout_sec)
        for t in selected
    }
    unverified = [t for t, r in tool_results.items() if r.get("passed") is None]
    failed = [t for t, r in tool_results.items() if r.get("passed") is False]
    if failed:
        status, passed = "FAIL", False
    elif unverified:
        status, passed = ("FAIL", False) if strict else ("UNVERIFIED", None)
    else:
        status, passed = "PASS", True
    return _build_polyglot_suite_result(tool_results, status, passed, unverified, failed)


def _strip_posix_prefix(raw: str) -> str:
    clean = raw.strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.lstrip("/")


def _rel_posix_to_root(file_path: str, project_root: Path) -> str:
    try:
        res_p, res_r = Path(file_path).resolve(), project_root.resolve()
        return res_p.relative_to(res_r).as_posix() if res_p.is_relative_to(res_r) else ""
    except OSError:
        return ""


def _rel_candidate_to_root(raw_p: Path, project_root: Path) -> str:
    """Normalizza un path relativo confinandolo a project_root (supporta cwd in sottodirectory)."""
    try:
        res_root = project_root.resolve()
        cwd = Path.cwd().resolve()
        root_cand = (res_root / raw_p).resolve()
        if cwd.is_relative_to(res_root):
            cwd_cand = (cwd / raw_p).resolve()
            if cwd_cand.is_relative_to(res_root) and (cwd_cand.exists() or not root_cand.exists()):
                return cwd_cand.relative_to(res_root).as_posix()
        return (
            root_cand.relative_to(res_root).as_posix() if root_cand.is_relative_to(res_root) else ""
        )
    except OSError:
        return ""


def _find_nk_project_cfg(
    file_path: str, repo_root: Optional[Path] = None
) -> Tuple[Optional[Path], Optional[Dict[str, Any]]]:
    """Carica nk_project.json da repo_root o antenati di file_path rifiutando reparse/corrupt."""
    if repo_root is not None:
        root = Path(repo_root)
        cfg = read_json_safe(
            root / "nk_project.json", require_dict=True, reparse_check=is_reparse_entry
        )
        return (root, cfg) if cfg is not None else (None, None)
    raw = Path(file_path)
    try:
        anchor = (raw if raw.is_absolute() else (Path.cwd() / raw)).resolve()
    except OSError:
        return None, None
    for parent in (anchor.parent, *anchor.parent.parents):
        cfg_path = parent / "nk_project.json"
        if is_reparse_entry(cfg_path):
            return None, None
        if cfg_path.is_file():
            cfg = read_json_safe(cfg_path, require_dict=True, reparse_check=is_reparse_entry)
            return (parent, cfg) if cfg is not None else (None, None)
    return None, None


def _strip_fe_staging(item: str) -> str:
    parts = tuple(seg for seg in item.split("/") if seg)
    idx, rel_parts, _lane = strip_staging_rel_parts(parts)
    return "/".join(rel_parts) if idx >= 0 and rel_parts else ""


def _resolve_fe_base_path(raw_str: str, project_root: Optional[Path]) -> str:
    raw_p = Path(raw_str)
    if project_root is None:
        return "" if ".." in raw_p.parts else _strip_posix_prefix(raw_str)
    if raw_p.is_absolute() or bool(raw_p.anchor):
        return _strip_posix_prefix(_rel_posix_to_root(raw_str, project_root))
    return _strip_posix_prefix(_rel_candidate_to_root(raw_p, project_root))


def _fe_loc_candidates(file_path: str, project_root: Optional[Path]) -> List[str]:
    raw_str = str(file_path or "").strip()
    if not raw_str:
        return []
    base = _resolve_fe_base_path(raw_str, project_root)
    if not base or base == ".":
        return []
    stripped = _strip_fe_staging(base)
    return [base, stripped] if stripped and stripped != base else [base]


def _compile_fe_glob(pat: str) -> re.Pattern[str]:
    """Compila un glob POSIX segment-aware (**/*, *, ?) senza attraversare '/' su '*'."""
    norm = re.sub(r"(?:\*\*/)+", "**/", re.sub(r"\*{2,}", "**", pat))
    parts: List[str] = []
    pos = 0
    for match in _GLOB_TOKEN_RE.finditer(norm):
        if match.start() > pos:
            parts.append(re.escape(norm[pos : match.start()]))
        parts.append(_GLOB_TOKEN_MAP[match.group(0)])
        pos = match.end()
    if pos < len(norm):
        parts.append(re.escape(norm[pos:]))
    return re.compile("^" + "".join(parts) + "$")


def _matches_fe_pattern(cands: Sequence[str], pat: str) -> bool:
    if "*" not in pat and "?" not in pat:
        suffix = f"/{pat}"
        return any(cand == pat or cand.endswith(suffix) for cand in cands)
    regex = _compile_fe_glob(pat)
    return any(regex.match(cand) is not None for cand in cands)


def _is_fe_loc_exempt(file_path: str, project_root: Optional[Path], cfg: Dict[str, Any]) -> bool:
    """True se file_path matcha una regola path/glob POSIX in fe_max_loc_exempt."""
    raw_exempt = cfg.get("fe_max_loc_exempt")
    if not isinstance(raw_exempt, list):
        return False
    cands = _fe_loc_candidates(file_path, project_root)
    if not cands:
        return False
    for item in raw_exempt:
        if not isinstance(item, str) or not (pat := _strip_posix_prefix(item)):
            continue
        if _matches_fe_pattern(cands, pat):
            return True
    return False


def _resolve_effective_fe_max_loc(
    file_path: str, max_loc: int, repo_root: Optional[Path]
) -> Optional[int]:
    project_root, cfg = _find_nk_project_cfg(file_path, repo_root)
    if cfg is None:
        return max_loc
    if _is_fe_loc_exempt(file_path, project_root, cfg):
        return None
    cfg_limit = cfg.get("fe_max_loc")
    if (
        max_loc == _DEFAULT_FE_MAX_LOC
        and isinstance(cfg_limit, int)
        and not isinstance(cfg_limit, bool)
        and cfg_limit > 0
    ):
        return cfg_limit
    return max_loc


def run_fe_max_loc_check(
    code: str,
    file_path: str,
    pre_code: Optional[str] = None,
    max_loc: int = 600,
    *,
    repo_root: Optional[Path] = None,
) -> Optional[QualityDiffViolation]:
    """Verifica il limite FE-MAX-LOC (con nk_project.json e ratchet non-crescente)."""
    eff_max = _resolve_effective_fe_max_loc(file_path, max_loc, repo_root)
    if eff_max is None:
        return None
    post_loc = len(code.splitlines())
    if post_loc <= eff_max:
        return None
    if pre_code is not None:
        pre_loc = len(pre_code.splitlines())
        if pre_loc > eff_max and post_loc <= pre_loc:
            return None
    return QualityDiffViolation(
        rule_id="FE-MAX-LOC",
        file_path=file_path,
        line_number=1,
        severity="HIGH",
        message=f"Frontend file exceeds FE-MAX-LOC={eff_max} ({post_loc} LOC).",
    )


__all__ = [
    "resolve_adapter_binary",
    "run_fe_max_loc_check",
    "run_polyglot_adapter",
    "run_polyglot_lint_suite",
]
