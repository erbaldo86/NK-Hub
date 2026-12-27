# [ROLE]: Profile-aware NK-CodeShape-v3.1 LOC policy and baseline ratchet adapter.
"""Adattatore foglia profile-aware per limiti LOC (scripts, app-repo e tests) con ratchet."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Sequence

from _internal.nk_common.io import LANE_CONTAINER_DIRNAME, is_reparse_entry, read_json_safe

_POLICY_REL = "nk_genome/configs/code_shape_policy.json"
_BASELINE_REL = "nk_tracking/arch_baseline.json"
_PROJECT_REL, _APP_DIRS = "nk_project.json", ("src_app", "src", "app", "backend")
_ANCHOR_DIRS = frozenset({"scripts", "tests", *_APP_DIRS})
_ROUTER_TOKS = ("/router", "/routes", "/endpoints", "router.py", "routes.py")
_REPO_TOKS = ("/repo", "/domain", "/models")
_APP_DEFAULTS = {"router": 450, "service": 600, "repo_domain": 600, "test": 600}
_LANES = LANE_CONTAINER_DIRNAME
DeclCfg = tuple[int, int, bool]
ShapeLimits = tuple[int | None, int, DeclCfg | None]


def _norm_low_parts(raw_path: str) -> list[str]:
    low = [seg.lower() for seg in raw_path.replace("\\", "/").split("/") if seg and seg != "."]
    if ".staging" not in low:
        return low
    tail = low[low.index(".staging") + 1 :]
    return tail[2:] if len(tail) >= 2 and tail[0] == "lanes" else tail


def _has_repo_marker(anc: Path) -> bool:
    checks = (
        (anc / _PROJECT_REL, Path.is_file),
        (anc / "nk_genome", Path.is_dir),
        (anc / ".git", Path.exists),
    )
    return any(not is_reparse_entry(cand) and pred(cand) for cand, pred in checks)


def _relativize_target(target_file: str, repo_root: Path | None = None) -> list[str]:
    norm = str(target_file or "").strip()
    if not norm or (norm[0] == "<" and norm[-1] == ">"):
        return []
    raw = Path(norm)
    if not raw.is_absolute() and not raw.anchor:
        return _norm_low_parts(norm)
    res = _resolve_path(norm)
    if repo_root is not None:
        root_res = _resolve_path(str(repo_root))
        anchored = res.relative_to(root_res).as_posix() if res.is_relative_to(root_res) else norm
        return _norm_low_parts(anchored)
    for anc in (res.parent, *res.parent.parents):
        if _has_repo_marker(anc):
            return _norm_low_parts(res.relative_to(anc).as_posix())
    return _norm_low_parts(norm)


def classify_loc_target(target_file: str, repo_root: Path | None = None) -> tuple[str | None, str]:
    """Classifica un path Python in ('script'|'app'|'test', rel_key) oppure (None, '')."""
    low = _relativize_target(target_file, repo_root)
    if not low or not low[-1].endswith(".py"):
        return None, ""
    if "scripts" in low:
        idx = len(low) - 1 - low[::-1].index("scripts")
        if low[idx + 1 :] and "tests" not in low[idx + 1 :]:
            return "script", "/".join(low[idx:])
    if "tests" in low and (idx := len(low) - 1 - low[::-1].index("tests")) < len(low) - 1:
        return "test", "/".join(low[idx:])
    app = next(("/".join(low[i:]) for i, seg in enumerate(low[:-1]) if seg in _APP_DIRS), None)
    return ("app", app) if app else (None, "")


def _dict_get(obj: Any, *keys: str) -> Any:
    for key in keys:
        obj = obj.get(key) if isinstance(obj, dict) else None
    return obj


def _has_reg_file(roots: Sequence[Path], rel: str) -> bool:
    return any(not is_reparse_entry(root / rel) and (root / rel).is_file() for root in roots)


def _load_json(roots: Sequence[Path], rel: str) -> dict[str, Any] | None:
    for root in roots:
        cand = root / rel
        if is_reparse_entry(cand) or cand.is_file():
            return read_json_safe(cand, require_dict=True, reparse_check=is_reparse_entry)
    return None


def _resolve_path(target_file: str) -> Path:
    base = Path(target_file)
    base = base if base.is_absolute() else (Path.cwd() / base)
    try:
        return base.resolve()
    except OSError:
        return base


def _staging_parent(anc: Path) -> Path | None:
    if anc.parent.name == ".staging":
        return anc.parent.parent
    mid = anc.parent.parent
    return mid.parent.parent if mid.name == _LANES and mid.parent.name == ".staging" else None


def _shape_roots(target_file: str, repo_root: Path | None = None) -> list[Path]:
    if repo_root is not None:
        return [Path(repo_root)]
    res, is_abs, roots = _resolve_path(target_file), Path(target_file).is_absolute(), []
    for anc in (res.parent, *res.parent.parents):
        name = anc.name.lower()
        if name == "scripts":
            base = anc if (is_abs or anc.is_dir()) else Path(__file__).resolve().parents[2]
            return [cand for cand in (base.parent, _staging_parent(base)) if cand]
        if name in _ANCHOR_DIRS:
            roots.extend(c for c in (anc.parent, _staging_parent(anc)) if c and c not in roots)
            if anc.parent.name.lower() not in _ANCHOR_DIRS:
                return roots
    return roots or [Path.cwd()]


def _pos_int(raw: Any) -> int | None:
    val = raw.get("value") if isinstance(raw, dict) else raw
    return val if isinstance(val, int) and not isinstance(val, bool) and val > 0 else None


def _parse_decl_cfg(prof: Any, key: str = "declarative_exemption") -> DeclCfg | None:
    decl = _dict_get(prof, key)
    if not isinstance(decl, dict) or (dmax := _pos_int(decl.get("max_formatted_lines"))) is None:
        return None
    zio = decl.get("zero_io", True)
    flag = bool(zio.get("value", True) if isinstance(zio, dict) else zio)
    return (dmax, _pos_int(decl.get("max_cc")) or 3, flag)


def _add_key(keys: list[str], raw_key: str) -> None:
    if raw_key and raw_key not in keys:
        keys.append(raw_key)


def _baseline_keys(roots: Sequence[Path], target_file: str, rel_key: str) -> list[str]:
    keys: list[str] = []
    raw = Path(target_file)
    res_list = [_resolve_path(target_file)]
    if not raw.is_absolute() and not raw.anchor:
        res_list.extend(_resolve_path(str(root / raw)) for root in roots)
    for root in roots:
        root_res = _resolve_path(str(root))
        for res in res_list:
            if res.is_relative_to(root_res):
                _add_key(keys, "/".join(_norm_low_parts(res.relative_to(root_res).as_posix())))
    _add_key(keys, "/".join(_norm_low_parts(target_file)))
    _add_key(keys, rel_key)
    return keys


def _parse_safe_rel_parts(raw_rel: Any) -> list[str]:
    if not isinstance(raw_rel, str):
        return []
    clean = raw_rel.strip().replace("\\", "/")
    parts = list(filter(None, clean.split("/")))
    if not parts or clean[0] == "/" or clean[-1] == "/":
        return []
    if set(":\x00").intersection(clean) or {".", ".."}.intersection(parts):
        return []
    return parts


def _safe_rel_baseline_file(root: Path, raw_rel: Any) -> Path | None:
    if not (parts := _parse_safe_rel_parts(raw_rel)) or is_reparse_entry(root):
        return None
    cur = root
    for part in parts:
        cur = cur / part
        if is_reparse_entry(cur):
            return None
    try:
        if not cur.is_file():
            return None
        return cur if cur.resolve().is_relative_to(root.resolve()) else None
    except OSError:
        return None


def _load_baseline_doc(roots: Sequence[Path]) -> dict[str, Any] | None:
    raw_base = _dict_get(_load_json(roots, _PROJECT_REL), "code_shape", "baseline")
    for rel in (raw_base, _BASELINE_REL):
        if rel is None:
            continue
        for root in roots:
            if (cand := _safe_rel_baseline_file(root, rel)) is not None:
                return read_json_safe(cand, require_dict=True, reparse_check=is_reparse_entry)
    return None


def _load_baseline_lines(roots: Sequence[Path], target_file: str, rel_key: str) -> int:
    fmap = _dict_get(_load_baseline_doc(roots), "files")
    if not isinstance(fmap, dict):
        return 0
    low_map = {str(k).replace("\\", "/").lstrip("./").lower(): v for k, v in fmap.items()}
    for key in _baseline_keys(roots, target_file, rel_key):
        if isinstance(ent := low_map.get(key), dict):
            return _pos_int(ent.get("lines")) or _pos_int(ent.get("loc")) or 0
    return 0


def _app_limits(rel_key: str, pol: Any, has_loc: bool, is_test: bool) -> tuple[int, DeclCfg | None]:
    roles, mfl = _dict_get(pol, "profiles", "app-repo", "roles"), "max_formatted_lines"
    if is_test:
        return _pos_int(_dict_get(roles, "test", mfl)) or 600, None
    chk = "/" + rel_key.lstrip("/").lower()
    role = "router" if any(t in chk for t in _ROUTER_TOKS) else "service"
    if role == "service" and any(t in chk for t in _REPO_TOKS):
        role = "repo_domain"
    if not isinstance(roles, dict):
        return (600, None) if has_loc else (_APP_DEFAULTS[role], (1000, 3, True))
    rmax = _pos_int(_dict_get(roles, role, mfl)) or _pos_int(_dict_get(roles, "service", mfl))
    return rmax or 600, _parse_decl_cfg(roles, "declarative")


def load_shape_limits(target_file: str, repo_root: Path | None = None) -> ShapeLimits:
    """Risolve (policy_max_loc, baseline_lines, declarative_cfg) profile-aware."""
    kind, rel_key = classify_loc_target(target_file, repo_root)
    if kind is None:
        return None, 0, None
    roots = _shape_roots(target_file, repo_root)
    has_pol, has_prj = _has_reg_file(roots, _POLICY_REL), _has_reg_file(roots, _PROJECT_REL)
    local_pol = _load_json(roots, _POLICY_REL)
    blines = _load_baseline_lines(roots, target_file, rel_key)
    if kind == "test" and not has_pol and not has_prj:
        return None, blines, None
    if kind == "script" or (kind == "test" and not has_prj):
        prof = _dict_get(local_pol, "profiles", "control-plane")
        decl = _parse_decl_cfg(prof) if kind == "script" else None
        return _pos_int(_dict_get(prof, "max_formatted_lines")), blines, decl
    sdir = Path(__file__).resolve().parents[2]
    hub = _staging_parent(sdir) or sdir.parent
    eff = local_pol if has_pol else _load_json((hub,), _POLICY_REL)
    app_max, decl = _app_limits(rel_key, eff, has_pol, kind == "test")
    return app_max, blines, decl


def maybe_decl_limit(code: str, loc: int, lim: int, pmax: int | None, decl: DeclCfg | None) -> int:
    """Eleva il limite al tetto dichiarativo solo se verificato via AST."""
    if pmax is None or loc <= lim or decl is None or decl[0] <= lim:
        return lim
    try:
        from _internal.nk_common.code_shape import is_ast_declarative

        ok = is_ast_declarative(ast.parse(code), max_cc=decl[1], zero_io=decl[2])
        return decl[0] if ok else lim
    except (ImportError, SyntaxError):
        return lim


_load_shape_limits, _maybe_decl_limit = load_shape_limits, maybe_decl_limit
__all__ = ["classify_loc_target", "load_shape_limits", "maybe_decl_limit"]
