# [ROLE]: Profile-aware NK-CodeShape-v4.0 LOC policy and baseline ratchet adapter.
"""Adattatore foglia profile-aware per limiti LOC delegato a nk_project_contract."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Sequence

from _internal.nk_common.io import LANE_CONTAINER_DIRNAME, is_reparse_entry, read_json_safe
from _internal.nk_common.nk_project_contract import (
    DEFAULT_BASELINE_REL,
    POLICY_REL,
    canonicalize_profile,
    load_project_contract,
)

_POLICY_REL = POLICY_REL
_BASELINE_REL = DEFAULT_BASELINE_REL
_PROJECT_REL, _APP_DIRS = "nk_project.json", ("src_app", "src", "app", "backend")
_ANCHOR_DIRS = frozenset({"scripts", "tests", *_APP_DIRS})
_ROUTER_TOKS = ("/router", "/routes", "/endpoints", "router.py", "routes.py")
_REPO_TOKS = ("/repo", "/domain", "/models")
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


def _bool_cfg(raw: Any, default: bool = True) -> bool:
    val = raw.get("value", default) if isinstance(raw, dict) else raw
    return default if val is None else bool(val)


def _parse_decl_cfg(prof: Any, key: str = "declarative_exemption") -> DeclCfg | None:
    decl = _dict_get(prof, key)
    if not isinstance(decl, dict) or (dmax := _pos_int(decl.get("max_formatted_lines"))) is None:
        return None
    return (dmax, _pos_int(decl.get("max_cc")) or 3, _bool_cfg(decl.get("zero_io"), True))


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


def _load_baseline_doc(roots: Sequence[Path]) -> dict[str, Any] | None:
    proj_root = next((r for r in roots if (r / _PROJECT_REL).is_file()), roots[0])
    contract = load_project_contract(proj_root, reparse_fn=is_reparse_entry)
    if contract.online_readonly or contract.project_json_corrupt or contract.baseline_invalid:
        return None
    rel = contract.baseline_rel or DEFAULT_BASELINE_REL
    for root in roots:
        bp = root.joinpath(*rel.split("/"))
        if is_reparse_entry(root) or is_reparse_entry(bp) or not bp.is_file():
            continue
        return read_json_safe(bp, require_dict=True, reparse_check=is_reparse_entry)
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


def _pick_profile_node(pol: Any, profile: str) -> Any:
    canon = canonicalize_profile(profile) or profile
    profs = _dict_get(pol, "profiles")
    if not isinstance(profs, dict):
        return None
    return profs.get(canon) if canon in profs else profs.get(profile)


def _app_limits(rel_key: str, pol: Any, is_test: bool) -> tuple[int | None, DeclCfg | None]:
    pnode = _pick_profile_node(pol, "app-repo-fullstack")
    if not _bool_cfg(_dict_get(pnode, "hard_file_cap_enforced"), False):
        return None, None
    roles, mfl = _dict_get(pnode, "roles"), "max_formatted_lines"
    if not isinstance(roles, dict):
        return None, None
    if is_test:
        return _pos_int(_dict_get(roles, "test", mfl)), None
    chk = "/" + rel_key.lstrip("/").lower()
    role = "router" if any(t in chk for t in _ROUTER_TOKS) else "service"
    if role == "service" and any(t in chk for t in _REPO_TOKS):
        role = "repo_domain"
    rmax = _pos_int(_dict_get(roles, role, mfl)) or _pos_int(_dict_get(roles, "service", mfl))
    return rmax, _parse_decl_cfg(roles, "declarative")


def _uses_cp_profile(kind: str, has_pol: bool, contract: Any) -> bool:
    if not contract.has_project_json:
        return kind == "script" or (kind == "test" and has_pol)
    return contract.profile == "control-plane" and contract.source != "fallback:default"


def _skip_for_contract(contract: Any, local_pol: Any) -> bool:
    if contract.online_readonly:
        return True
    return contract.profile == "generic" and not (
        local_pol is not None and contract.source == "fallback:default"
    )


def load_shape_limits(target_file: str, repo_root: Path | None = None) -> ShapeLimits:
    """Risolve (policy_max_loc, baseline_lines, declarative_cfg) tramite nk_project_contract."""
    kind, rel_key = classify_loc_target(target_file, repo_root)
    if kind is None:
        return None, 0, None
    roots = _shape_roots(target_file, repo_root)
    has_pol = _has_reg_file(roots, _POLICY_REL)
    local_pol = _load_json(roots, _POLICY_REL)
    blines = _load_baseline_lines(roots, target_file, rel_key)
    proj_root = next((r for r in roots if (r / _PROJECT_REL).is_file()), roots[0])
    contract = load_project_contract(proj_root, reparse_fn=is_reparse_entry)
    if _skip_for_contract(contract, local_pol):
        return None, blines, None
    if kind == "test" and not has_pol and not contract.has_project_json:
        return None, blines, None
    if _uses_cp_profile(kind, has_pol, contract):
        prof = _pick_profile_node(local_pol, "control-plane")
        decl = _parse_decl_cfg(prof) if kind == "script" else None
        return _pos_int(_dict_get(prof, "max_formatted_lines")), blines, decl
    sdir = Path(__file__).resolve().parents[2]
    hub = _staging_parent(sdir) or sdir.parent
    eff = local_pol if has_pol else _load_json((hub,), _POLICY_REL)
    app_max, decl = _app_limits(rel_key, eff, kind == "test")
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
