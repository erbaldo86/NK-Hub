# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib unified 6-floor project contract, profile, and governance-tier resolver.
"""Unified pure-stdlib resolver for ECOSYSTEM_INDEX.json, nk_project.json v1/v2, and tiers."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.paths import is_nk_proget_online_path

CONTRACT_SCHEMA_V2 = 2
CODESHAPE_SCHEMA_V4 = "nk-code-shape-v4.0"
CODESHAPE_SCHEMA_V31 = "nk-code-shape-v3.1"
SUPPORTED_CODESHAPE_SCHEMAS = frozenset({CODESHAPE_SCHEMA_V4, CODESHAPE_SCHEMA_V31})
VALID_PROFILES = frozenset({"control-plane", "app-repo-fullstack", "generic"})
PROFILE_ALIASES: Mapping[str, str] = {"app-repo": "app-repo-fullstack"}
VALID_GOVERNANCE_TIERS = frozenset({"hub-sovereign", "nk-platform", "nk-app", "external"})
DEFAULT_BASELINE_REL = "nk_tracking/arch_baseline.json"
POLICY_REL = "nk_genome/configs/code_shape_policy.json"
ECOSYSTEM_INDEX_REL = "index/ECOSYSTEM_INDEX.json"
LEGACY_V1_POLICY = "NK-DeepModule-v1"

_APP_MARKER_DIRS = ("src_app", "src", "app", "frontend", "backend", "packages", "apps")
_PY_APP_DIRS = ("src_app", "frontend", "backend")
_GENERIC_MARKERS = ("go.mod", "Cargo.toml", "pom.xml", "build.gradle", "CMakeLists.txt")
_DEFAULT_INDEX_PATH = Path(r"C:\Antigravity\index\ECOSYSTEM_INDEX.json")


@dataclass(frozen=True, slots=True)
class _EcosystemEntry:
    slug: str
    display_name: str
    legacy_dir_name: str
    abs_path: str
    floor: Optional[int]
    index_governance_tier: Optional[int]
    profile: Optional[str]
    governance_mode: Optional[str]
    read_only: bool


@dataclass(frozen=True, slots=True)
class ProjectContract:
    """Resolved project governance contract decoupling code-shape profile from tier."""

    repo_root: Path
    name: str
    schema_version: int
    profile: str
    governance_tier: str
    online_readonly: bool
    source: str
    codeshape_schema: Optional[str] = None
    baseline_rel: Optional[str] = None
    baseline_invalid: bool = False
    has_project_json: bool = False
    project_json_corrupt: bool = False
    backend_dir: Optional[str] = None
    frontend_dir: Optional[str] = None
    scan_dirs: tuple[str, ...] = ()
    raw_profile: Optional[str] = None
    floor: Optional[int] = None
    index_governance_tier: Optional[int] = None
    governance_mode: Optional[str] = None
    index_slug: Optional[str] = None

    @property
    def repo_role(self) -> str:
        """Legacy RepoRole mapping preserving ONLINE_READONLY > HUB_SOVEREIGN > EXTERNAL_APP."""
        if self.online_readonly:
            return "ONLINE_READONLY"
        if self.governance_tier in ("hub-sovereign", "nk-platform"):
            return "HUB_SOVEREIGN"
        return "EXTERNAL_APP"

    @property
    def is_codeshape_enforced_without_policy(self) -> bool:
        """True when nk_project.json declares a supported v3.1/v4.0 code_shape schema."""
        return self.codeshape_schema in SUPPORTED_CODESHAPE_SCHEMAS


def canonicalize_profile(raw: Any) -> Optional[str]:
    """Normalize profile names, mapping legacy 'app-repo' to 'app-repo-fullstack'."""
    if not isinstance(raw, str):
        return None
    norm = raw.strip().lower()
    mapped = PROFILE_ALIASES.get(norm, norm)
    return mapped if mapped in VALID_PROFILES else None


def normalize_safe_baseline_rel(raw: Any) -> Optional[str]:
    """Validate a safe relative baseline path (no traversal, drives, ADS, or trailing dots)."""
    if not isinstance(raw, str):
        return None
    clean = raw.strip().replace("\\", "/")
    if not clean or clean.startswith("/") or clean.endswith("/"):
        return None
    if ":" in clean or "\x00" in clean:
        return None
    parts = clean.split("/")
    if any(part in ("", ".", "..") or part.endswith((".", " ")) for part in parts):
        return None
    return "/".join(parts)


def is_legacy_v1_baseline(baseline: Mapping[str, Any]) -> bool:
    """True if baseline follows legacy NK-DeepModule-v1 without a v3.1/v4.0 schema_version."""
    sv = str(baseline.get("schema_version") or "")
    return str(baseline.get("policy") or "") == LEGACY_V1_POLICY and (
        sv not in SUPPORTED_CODESHAPE_SCHEMAS
    )


def _has_reparse_in_ancestors(rp: Path, reparse_fn: Callable[[Path], bool]) -> bool:
    cur = Path(os.path.abspath(str(rp)))
    while True:
        if reparse_fn(cur):
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def _has_reparse_in_chain(path: Path, root: Path, reparse_fn: Callable[[Path], bool]) -> bool:
    cur = Path(os.path.abspath(str(path)))
    stop = Path(os.path.abspath(str(root)))
    while cur != stop:
        if reparse_fn(cur):
            return True
        if cur.parent == cur:
            break
        cur = cur.parent
    return reparse_fn(stop)


def _has_consecutive_pair(parts_low: list[str], first: str, second: str) -> bool:
    return any(
        parts_low[i] == first and parts_low[i + 1] == second for i in range(len(parts_low) - 1)
    )


def _is_explicit_ext_root(rp: Path, real_rp: Path) -> bool:
    for cand in (rp, real_rp):
        pl = [p.lower() for p in cand.parts]
        if (
            "nk_external_projects" in pl
            or "nk progetti" in pl
            or _has_consecutive_pair(pl, "nk proget", "locale")
        ):
            return True
    return False


def _has_hub_markers(real_rp: Path, *, strict: bool = True) -> bool:
    has_skills = (real_rp / ".agents" / "skills").is_dir()
    if strict:
        return (
            (has_skills and (real_rp / "scripts" / "tensor_rsi.py").is_file())
            or (real_rp / "nk_tracking" / "oracle_holdout").is_dir()
            or (real_rp / "tests" / "evals").is_dir()
        )
    return has_skills and (real_rp / "scripts").is_dir() and (real_rp / "nk_genome").is_dir()


def _has_generic_markers(real_rp: Path) -> bool:
    if not any((real_rp / m).is_file() for m in _GENERIC_MARKERS):
        return False
    has_py = (real_rp / "pyproject.toml").is_file() or any(
        (real_rp / d).is_dir() for d in _PY_APP_DIRS
    )
    return not has_py and not (real_rp / "package.json").is_file()


def _resolve_default_hub_root() -> Path:
    this = Path(__file__).resolve()
    low = [part.lower() for part in this.parts]
    if ".staging" in low:
        idx = low.index(".staging")
        if idx > 0:
            return Path(*this.parts[:idx])
    return this.parents[3]


def _safe_str(val: Any) -> Optional[str]:
    return val.strip() if isinstance(val, str) and val.strip() else None


def _safe_int(val: Any) -> Optional[int]:
    return val if isinstance(val, int) and not isinstance(val, bool) else None


def _safe_scan_dirs(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    out: list[str] = []
    for item in raw:
        clean = normalize_safe_baseline_rel(item)
        if clean is not None and clean not in out:
            out.append(clean)
    return tuple(out)


def _index_candidates(hub_root: Optional[Path]) -> list[Path]:
    base = hub_root if hub_root is not None else _resolve_default_hub_root()
    cands: list[Path] = []
    if len(base.parents) > 1:
        cands.append(base.parents[1] / ECOSYSTEM_INDEX_REL)
    if base.parents:
        cands.append(base.parent / ECOSYSTEM_INDEX_REL)
    cands.append(_DEFAULT_INDEX_PATH)
    return cands


def _parse_ecosystem_entry(slug: str, raw: Mapping[str, Any]) -> _EcosystemEntry:
    return _EcosystemEntry(
        slug=slug,
        display_name=_safe_str(raw.get("display_name")) or slug,
        legacy_dir_name=_safe_str(raw.get("legacy_dir_name")) or slug,
        abs_path=_safe_str(raw.get("abs_path")) or "",
        floor=_safe_int(raw.get("floor")),
        index_governance_tier=_safe_int(raw.get("governance_tier")),
        profile=canonicalize_profile(raw.get("profile")),
        governance_mode=_safe_str(raw.get("governance_mode")),
        read_only=bool(raw.get("read_only") is True),
    )


def _load_ecosystem_entries(
    hub_root: Optional[Path], reparse_fn: Callable[[Path], bool]
) -> tuple[_EcosystemEntry, ...]:
    for cand in _index_candidates(hub_root):
        if _has_reparse_in_chain(cand, cand.parent, reparse_fn) or not cand.is_file():
            continue
        try:
            doc = json.loads(
                cand.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook
            )
        except (OSError, UnicodeDecodeError, ValueError, TypeError):
            continue
        raw_entries = doc.get("entries") if isinstance(doc, Mapping) else None
        if isinstance(raw_entries, Mapping):
            return tuple(
                _parse_ecosystem_entry(str(slug), val)
                for slug, val in raw_entries.items()
                if isinstance(val, Mapping)
            )
    return ()


def _entry_allowed_for_ext(ent: _EcosystemEntry, is_ext: bool) -> bool:
    return not (is_ext and _is_platform_entry(ent))


def _entry_path_matches(ent: _EcosystemEntry, norm_real: str) -> bool:
    if not ent.abs_path:
        return False
    try:
        ent_real = os.path.normcase(os.path.realpath(ent.abs_path))
    except OSError:
        ent_real = os.path.normcase(ent.abs_path)
    return ent_real == norm_real


def _match_ecosystem_entry(
    rp: Path,
    real_rp: Path,
    reparse_fn: Callable[[Path], bool],
    *,
    is_ext: bool,
    hub_root: Optional[Path] = None,
) -> Optional[_EcosystemEntry]:
    entries = _load_ecosystem_entries(hub_root, reparse_fn)
    norm_real = os.path.normcase(str(real_rp))
    for ent in entries:
        if _entry_allowed_for_ext(ent, is_ext) and _entry_path_matches(ent, norm_real):
            return ent
    cand_names = {real_rp.name.lower(), rp.name.lower()}
    for ent in entries:
        if not _entry_allowed_for_ext(ent, is_ext):
            continue
        names = {ent.slug.lower(), ent.display_name.lower(), ent.legacy_dir_name.lower()}
        if cand_names & names:
            return ent
    return None


def _policy_cp_examples(base: Path, reparse_fn: Callable[[Path], bool]) -> set[str]:
    pol_fp = base / POLICY_REL
    if _has_reparse_in_chain(pol_fp, base, reparse_fn) or not pol_fp.is_file():
        return set()
    try:
        doc = json.loads(pol_fp.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError, TypeError):
        return set()
    profiles = doc.get("profiles") if isinstance(doc, dict) else None
    cp = profiles.get("control-plane", {}) if isinstance(profiles, Mapping) else {}
    raw = cp.get("applies_to_examples") if isinstance(cp, Mapping) else None
    return (
        {str(item).strip().lower() for item in raw if str(item).strip()}
        if isinstance(raw, list)
        else set()
    )


def _load_cp_roster(hub_root: Optional[Path], reparse_fn: Callable[[Path], bool]) -> frozenset[str]:
    names: set[str] = set()
    for ent in _load_ecosystem_entries(hub_root, reparse_fn):
        if _is_platform_entry(ent):
            names.update({ent.slug.lower(), ent.display_name.lower(), ent.legacy_dir_name.lower()})
    base = hub_root if hub_root is not None else _resolve_default_hub_root()
    names.update(_policy_cp_examples(base, reparse_fn))
    return frozenset(names)


def _is_platform_entry(ent: Optional[_EcosystemEntry]) -> bool:
    return ent is not None and (ent.floor in (2, 3, 4) or ent.index_governance_tier == 1)


def _read_project_json(
    real_rp: Path, reparse_fn: Callable[[Path], bool]
) -> tuple[Optional[dict[str, Any]], bool, bool, bool]:
    cfg_fp = real_rp / "nk_project.json"
    if reparse_fn(cfg_fp):
        return None, True, True, True
    if not cfg_fp.is_file():
        return None, False, False, False
    try:
        parsed = json.loads(
            cfg_fp.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook
        )
    except (OSError, UnicodeDecodeError, ValueError):
        return None, True, True, False
    if not isinstance(parsed, dict):
        return None, True, True, False
    return parsed, True, False, False


def _infer_non_roster_profile(real_rp: Path, is_ext: bool) -> tuple[str, str, str]:
    if not is_ext and (
        _has_hub_markers(real_rp, strict=False)
        or (real_rp / ".cabina_control_plane").is_file()
        or ((real_rp / "scripts").is_dir() and (real_rp / "nk_genome").is_dir())
    ):
        return ("control-plane", "external", "marker:control-plane")
    if _has_generic_markers(real_rp):
        return ("generic", "external", "marker:generic")
    if is_ext:
        return ("app-repo-fullstack", "nk-app", "marker:external-app")
    if any((real_rp / d).is_dir() for d in _APP_MARKER_DIRS):
        return ("app-repo-fullstack", "external", "marker:app")
    return ("generic", "external", "fallback:default")


def _infer_marker_profile(
    rp: Path,
    real_rp: Path,
    reparse_fn: Callable[[Path], bool],
    idx_ent: Optional[_EcosystemEntry],
) -> tuple[str, str, str]:
    is_ext = _is_explicit_ext_root(rp, real_rp)
    if not is_ext and _has_hub_markers(real_rp, strict=True):
        return ("control-plane", "hub-sovereign", "marker:hub")
    if not is_ext and idx_ent is not None and _is_platform_entry(idx_ent):
        prof = idx_ent.profile or "control-plane"
        flr = idx_ent.floor
        src = f"ecosystem_index:floor-{flr}" if flr is not None else "ecosystem_index"
        return (prof, "nk-platform", src)
    if not is_ext and real_rp.name.lower() in _load_cp_roster(None, reparse_fn):
        return ("control-plane", "nk-platform", "marker:control-plane-roster")
    if idx_ent is not None and idx_ent.floor == 5:
        return (idx_ent.profile or "app-repo-fullstack", "nk-app", "ecosystem_index:floor-5")
    return _infer_non_roster_profile(real_rp, is_ext)


def _extract_raw_profile(data: Mapping[str, Any], schema_ver: int) -> Optional[str]:
    cs_cfg = data.get("code_shape") if isinstance(data.get("code_shape"), Mapping) else {}
    first = data.get("profile") if schema_ver == CONTRACT_SCHEMA_V2 else cs_cfg.get("profile")
    second = cs_cfg.get("profile") if schema_ver == CONTRACT_SCHEMA_V2 else data.get("profile")
    return _safe_str(first) or _safe_str(second)


def _derive_tier_from_json(
    data: Mapping[str, Any],
    profile: str,
    rp: Path,
    real_rp: Path,
    reparse_fn: Callable[[Path], bool],
    idx_ent: Optional[_EcosystemEntry],
) -> str:
    is_ext = _is_explicit_ext_root(rp, real_rp)
    if not is_ext and _has_hub_markers(real_rp, strict=True):
        return "hub-sovereign"
    in_roster = not is_ext and (
        _is_platform_entry(idx_ent) or real_rp.name.lower() in _load_cp_roster(None, reparse_fn)
    )
    raw_tier = _safe_str(data.get("governance_tier"))
    req_tier = raw_tier.lower() if raw_tier and raw_tier.lower() in VALID_GOVERNANCE_TIERS else None
    if req_tier in ("nk-app", "external"):
        return req_tier
    if in_roster:
        return "nk-platform"
    return "nk-app" if (is_ext or profile == "app-repo-fullstack") else "external"


def _parse_baseline_field(cs_cfg: Mapping[str, Any]) -> tuple[Optional[str], bool]:
    raw_bl = cs_cfg.get("baseline")
    if raw_bl is None or (isinstance(raw_bl, str) and not raw_bl.strip()):
        return None, False
    safe_bl = normalize_safe_baseline_rel(raw_bl)
    return safe_bl, safe_bl is None


def _infer_json_fallback_profile(
    real_rp: Path,
    reparse_fn: Callable[[Path], bool],
    idx_ent: Optional[_EcosystemEntry],
    *,
    is_ext: bool = False,
    raw_invalid: bool = False,
) -> str:
    if idx_ent is not None and idx_ent.profile is not None:
        return idx_ent.profile
    if not is_ext and real_rp.name.lower() in _load_cp_roster(None, reparse_fn):
        return "control-plane"
    if _has_generic_markers(real_rp):
        return "generic"
    if not is_ext and (real_rp / ".cabina_control_plane").is_file():
        return "control-plane"
    if any((real_rp / d).is_dir() for d in _APP_MARKER_DIRS):
        return "app-repo-fullstack"
    return "control-plane" if raw_invalid else "app-repo-fullstack"


def _resolve_json_profile_and_tier(
    rp: Path,
    real_rp: Path,
    data: Mapping[str, Any],
    reparse_fn: Callable[[Path], bool],
    idx_ent: Optional[_EcosystemEntry],
    sv: int,
) -> tuple[str, str, Optional[str]]:
    raw_prof = _extract_raw_profile(data, sv)
    canon = canonicalize_profile(raw_prof)
    is_ext = _is_explicit_ext_root(rp, real_rp)
    if not is_ext and _has_hub_markers(real_rp, strict=True):
        return "control-plane", "hub-sovereign", raw_prof
    if not is_ext and _has_hub_markers(real_rp, strict=False):
        profile = canon or "control-plane"
    else:
        cs_bad = "code_shape" in data and not isinstance(data.get("code_shape"), Mapping)
        bad_raw = raw_prof is not None or cs_bad
        profile = canon or _infer_json_fallback_profile(
            real_rp, reparse_fn, idx_ent, is_ext=is_ext, raw_invalid=bad_raw
        )
    tier = _derive_tier_from_json(data, profile, rp, real_rp, reparse_fn, idx_ent)
    return profile, tier, raw_prof


def _build_contract_from_json(
    rp: Path,
    real_rp: Path,
    data: Mapping[str, Any],
    reparse_fn: Callable[[Path], bool],
    idx_ent: Optional[_EcosystemEntry],
) -> ProjectContract:
    if isinstance(data.get("schema_version"), bool):
        return ProjectContract(
            repo_root=real_rp,
            name=_safe_str(data.get("name")) or real_rp.name,
            schema_version=0,
            profile="generic",
            governance_tier="external",
            online_readonly=False,
            source="nk_project.json:invalid-schema-version",
            has_project_json=True,
            project_json_corrupt=True,
            baseline_invalid=True,
        )
    sv = CONTRACT_SCHEMA_V2 if data.get("schema_version") == CONTRACT_SCHEMA_V2 else 1
    cs_cfg = data.get("code_shape") if isinstance(data.get("code_shape"), Mapping) else {}
    profile, tier, raw_prof = _resolve_json_profile_and_tier(
        rp, real_rp, data, reparse_fn, idx_ent, sv
    )
    bl_rel, bl_bad = _parse_baseline_field(cs_cfg)
    gov_mode = _safe_str(data.get("governance_mode")) or (
        idx_ent.governance_mode if idx_ent else None
    )
    return ProjectContract(
        repo_root=real_rp,
        name=_safe_str(data.get("name")) or real_rp.name,
        schema_version=sv,
        profile=profile,
        governance_tier=tier,
        online_readonly=False,
        source=f"nk_project.json:v{sv}",
        codeshape_schema=_safe_str(cs_cfg.get("schema_version")),
        baseline_rel=bl_rel,
        baseline_invalid=bl_bad,
        has_project_json=True,
        project_json_corrupt=False,
        backend_dir=_safe_str(data.get("backend_dir")),
        frontend_dir=_safe_str(data.get("frontend_dir")),
        scan_dirs=_safe_scan_dirs(cs_cfg.get("scan_dirs")),
        raw_profile=raw_prof,
        floor=idx_ent.floor if idx_ent else None,
        index_governance_tier=idx_ent.index_governance_tier if idx_ent else None,
        governance_mode=gov_mode,
        index_slug=idx_ent.slug if idx_ent else None,
    )


def _readonly_contract(
    real_rp: Path, source: str, *, corrupt: bool = False, idx_ent: Optional[_EcosystemEntry] = None
) -> ProjectContract:
    return ProjectContract(
        repo_root=real_rp,
        name=real_rp.name,
        schema_version=0,
        profile="generic",
        governance_tier="external",
        online_readonly=True,
        source=source,
        has_project_json=corrupt,
        project_json_corrupt=corrupt,
        baseline_invalid=corrupt,
        floor=idx_ent.floor if idx_ent else None,
        index_governance_tier=idx_ent.index_governance_tier if idx_ent else None,
        governance_mode=idx_ent.governance_mode if idx_ent else None,
        index_slug=idx_ent.slug if idx_ent else None,
    )


def load_project_contract(
    repo_root: Path | str,
    *,
    reparse_fn: Optional[Callable[[Path], bool]] = None,
    staged_project_data: Optional[Mapping[str, Any]] = None,
    check_root_ancestors: bool = True,
) -> ProjectContract:
    """Resolve ProjectContract: ONLINE_READONLY > nk_project.json > ECOSYSTEM_INDEX > markers."""
    check_rep = reparse_fn or is_reparse_entry
    rp = Path(repo_root)
    real_rp = Path(os.path.realpath(str(rp)))
    has_rep = _has_reparse_in_ancestors(rp, check_rep) if check_root_ancestors else check_rep(rp)
    if has_rep or is_nk_proget_online_path(rp) or is_nk_proget_online_path(real_rp):
        return _readonly_contract(real_rp, "online_readonly")
    is_ext = _is_explicit_ext_root(rp, real_rp)
    idx_ent = _match_ecosystem_entry(rp, real_rp, check_rep, is_ext=is_ext)
    if idx_ent is not None and idx_ent.read_only:
        ro_src = f"ecosystem_index:readonly:{idx_ent.slug}"
        return _readonly_contract(real_rp, ro_src, idx_ent=idx_ent)
    if staged_project_data is not None:
        return _build_contract_from_json(rp, real_rp, staged_project_data, check_rep, idx_ent)
    data, has_json, corrupt, is_reparse_cfg = _read_project_json(real_rp, check_rep)
    if is_reparse_cfg:
        return _readonly_contract(real_rp, "nk_project.json:reparse", corrupt=True, idx_ent=idx_ent)
    if data is not None:
        return _build_contract_from_json(rp, real_rp, data, check_rep, idx_ent)
    profile, tier, src = _infer_marker_profile(rp, real_rp, check_rep, idx_ent)
    return ProjectContract(
        repo_root=real_rp,
        name=real_rp.name,
        schema_version=0,
        profile=profile,
        governance_tier=tier,
        online_readonly=False,
        source=src,
        has_project_json=has_json,
        project_json_corrupt=corrupt,
        baseline_invalid=corrupt,
        floor=idx_ent.floor if idx_ent else None,
        index_governance_tier=idx_ent.index_governance_tier if idx_ent else None,
        governance_mode=idx_ent.governance_mode if idx_ent else None,
        index_slug=idx_ent.slug if idx_ent else None,
    )


def resolve_profile(
    repo_root: Path | str,
    *,
    reparse_fn: Optional[Callable[[Path], bool]] = None,
) -> str:
    """Return canonical profile: 'control-plane', 'app-repo-fullstack', or 'generic'."""
    return load_project_contract(repo_root, reparse_fn=reparse_fn).profile


def resolve_governance_tier(
    repo_root: Path | str,
    *,
    reparse_fn: Optional[Callable[[Path], bool]] = None,
) -> str:
    """Return governance tier: 'hub-sovereign', 'nk-platform', 'nk-app', or 'external'."""
    return load_project_contract(repo_root, reparse_fn=reparse_fn).governance_tier


def resolve_baseline_path(
    repo_root: Path | str,
    *,
    contract: Optional[ProjectContract] = None,
    reparse_fn: Optional[Callable[[Path], bool]] = None,
) -> Optional[Path]:
    """Resolve baseline file path under repo_root with fail-closed reparse/traversal guards."""
    check_rep = reparse_fn or is_reparse_entry
    eff = contract or load_project_contract(repo_root, reparse_fn=check_rep)
    if eff.online_readonly or eff.project_json_corrupt or eff.baseline_invalid:
        return None
    root = Path(repo_root)
    rel = eff.baseline_rel or DEFAULT_BASELINE_REL
    cand = root.joinpath(*rel.split("/"))
    try:
        if _has_reparse_in_chain(cand, root, check_rep):
            return None
        if not cand.resolve().is_relative_to(root.resolve()):
            return None
        if cand.exists() and not cand.is_file():
            return None
    except (OSError, ValueError):
        return None
    return cand


__all__ = [
    "CODESHAPE_SCHEMA_V31",
    "CODESHAPE_SCHEMA_V4",
    "CONTRACT_SCHEMA_V2",
    "DEFAULT_BASELINE_REL",
    "ECOSYSTEM_INDEX_REL",
    "LEGACY_V1_POLICY",
    "POLICY_REL",
    "PROFILE_ALIASES",
    "SUPPORTED_CODESHAPE_SCHEMAS",
    "VALID_GOVERNANCE_TIERS",
    "VALID_PROFILES",
    "ProjectContract",
    "canonicalize_profile",
    "is_legacy_v1_baseline",
    "load_project_contract",
    "normalize_safe_baseline_rel",
    "resolve_baseline_path",
    "resolve_governance_tier",
    "resolve_profile",
]
