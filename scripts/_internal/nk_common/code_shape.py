# [ROLE]: Pure-stdlib AST code-shape policy loader, evaluator, monotonic ratchet, and CLI.
"""NK-CodeShape-v3.1 pure-stdlib AST engine (`-I -S` safe, zero third-party deps)."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence

_THIS_DIR = Path(__file__).resolve().parent
_IN_HUB = _THIS_DIR.name == "nk_common" and _THIS_DIR.parent.name == "_internal"
_PATHS = [str(_THIS_DIR.parents[1])] if _IN_HUB else [str(_THIS_DIR)]
if _IN_HUB and ".staging" in (low := [part.lower() for part in _THIS_DIR.parts]):
    _PATHS.append(str(Path(*_THIS_DIR.parts[: low.index(".staging")]) / "scripts"))
sys.path[:0] = [item for item in _PATHS if item not in sys.path]

if _IN_HUB:
    from _internal.nk_common.code_shape_metrics import find_cross_package_private_access
    from _internal.nk_common.code_shape_metrics import compute_cyclomatic_complexity, make_violation
    from _internal.nk_common.code_shape_metrics import compute_cognitive_complexity, is_test_path
    from _internal.nk_common.code_shape_metrics import check_indent_golfing_shape, compute_sloc_fmt
    from _internal.nk_common.code_shape_metrics import compute_bytes_per_loc, validate_safe_rel_path
    from _internal.nk_common.code_shape_metrics import count_function_params, inspect_module_hygiene
    from _internal.nk_common.code_shape_metrics import compute_max_nesting, is_ast_declarative
    from _internal.nk_common.code_shape_metrics import merge_policy_dicts, normalize_rel_path
    from _internal.nk_common.code_shape_metrics import STAGING_PREFIX_RE
else:
    from nk_code_shape_metrics import check_indent_golfing_shape, find_cross_package_private_access
    from nk_code_shape_metrics import compute_cognitive_complexity, compute_cyclomatic_complexity
    from nk_code_shape_metrics import inspect_module_hygiene, is_test_path, validate_safe_rel_path
    from nk_code_shape_metrics import compute_bytes_per_loc, count_function_params, make_violation
    from nk_code_shape_metrics import compute_max_nesting, is_ast_declarative, merge_policy_dicts
    from nk_code_shape_metrics import STAGING_PREFIX_RE, compute_sloc_fmt, normalize_rel_path


def _build_default_policy() -> JsonDict:
    def tag(r: JsonMap) -> JsonDict:
        off = {"max_cogc", "max_cc_warn", "max_cc_hard"}
        return {
            k: (dict(v) if "value" in v else tag(v))
            if isinstance(v, Mapping)
            else {"value": v, "provenance": "OFFICIAL" if k in off else "LOCAL"}
            for k, v in r.items()
        }

    cap = lambda ln, mb, **extra: {"max_formatted_lines": ln, "max_file_bytes": mb, **extra}
    sh: JsonDict = {"line_length": 100, "max_cogc": 15, "max_cc_warn": 10, "max_cc_hard": 15}
    sh.update(max_nesting=4, max_params_warn=6, max_params_hard=8, bytes_per_loc_warn=85)
    sh["forbid_test_name_regex"] = r"^test_(w|ws|round)\d+"
    decl = {"ast_verified": True, "suffix_only_forbidden": True, "max_cc": 3, "zero_io": True}
    cp = {**sh, **cap(750, 42000, sloc_fmt_soft=450, allow_if_false_mirrors=True)}
    cp["declarative_exemption"] = {**decl, **cap(780, 44000)}
    roles = {"router": cap(450, 28000), "service": cap(600, 36000), "repo_domain": cap(600, 44000)}
    roles["declarative"] = {**decl, **cap(1000, 44000, max_formatted_lines_soft=800)}
    roles["test"] = cap(600, 44000, max_formatted_lines_warn=400)
    app = {**sh, "allow_if_false_mirrors": False, "frontend_caps_source": "nk_project.json"}
    profs = {"control-plane": tag(cp), "app-repo": tag({**app, "roles": roles})}
    return {"schema_version": "nk-code-shape-v3.1", "profiles": profs}


JsonDict, JsonMap = dict[str, Any], Mapping[str, Any]
DEFAULT_POLICY: JsonDict = _build_default_policy()


def _cfg(cfg: JsonMap, k: str, d: Any) -> Any:
    r = cfg.get(k, d)
    return r["value"] if isinstance(r, Mapping) and "value" in r else (d if r is None else r)


def _root_and_lane(path: str | Path) -> tuple[Path, Path | None]:
    res = Path(path).resolve()
    low = [part.lower() for part in res.parts]
    if ".staging" in low:
        idx = low.index(".staging")
        hub, tail = (Path(*res.parts[:idx]) if idx else res.parent), res.parts[idx + 1 :]
        is_ln = len(tail) > 1 and tail[0].lower() == "lanes"
        return hub, (hub / ".staging" / tail[0] / tail[1] if is_ln else None)
    ancs = (res, *res.parents)
    return next((a.parent for a in ancs if a.name in ("scripts", "tools")), res.parent), None


def _is_reparse(path: Path) -> bool:
    try:
        return path.is_symlink() or bool(getattr(os.lstat(path), "st_file_attributes", 0) & 0x400)
    except (OSError, ValueError):
        return False


def _has_reparse(path: Path, stop: Path | None = None) -> bool:
    cur = Path(os.path.abspath(str(path)))
    if stop is None or (lim := Path(os.path.abspath(str(stop)))) not in cur.parents:
        return _is_reparse(cur) or _is_reparse(cur.parent)
    while cur != lim and not _is_reparse(cur):
        cur = cur.parent
    return _is_reparse(cur)


def _read_json(path: Path, root: Path | None = None) -> JsonDict | None:
    try:
        txt = path.read_text("utf-8-sig") if not _has_reparse(path, root) and path.is_file() else ""
        return d if txt and isinstance(d := json.loads(txt), dict) else None
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def _valid_rel_dir(root: Path, raw_dir: Any, allow_py: bool = False) -> str | None:
    clean = raw_dir.strip().replace("\\", "/") if isinstance(raw_dir, str) else ""
    is_py = allow_py and Path(clean).suffix == ".py"
    cand = validate_safe_rel_path(root, raw_dir, _has_reparse, want_dir=not is_py)
    return cand.relative_to(root).as_posix() if cand is not None else None


def _resolve_project_defaults(root: Path, cp: str | None, cb: str | None) -> tuple[str, Path]:
    cfg = _read_json(root / "nk_project.json", root) or {}
    cs_cfg = raw if isinstance(raw := cfg.get("code_shape"), Mapping) else {}
    raw_p = cs_cfg.get("profile")
    prof = cp or (raw_p if raw_p in ("control-plane", "app-repo") else "control-plane")
    if cb:
        return prof, Path(cb)
    base = validate_safe_rel_path(root, cs_cfg.get("baseline"), _has_reparse)
    return prof, base or (root / "nk_tracking/arch_baseline.json")


def _cp_scan_dirs(root: Path, cfg: JsonMap) -> tuple[str, ...]:
    cs = raw if isinstance(raw := cfg.get("code_shape"), Mapping) else {}
    if isinstance(rd := cs.get("scan_dirs"), list):
        if ov := dict.fromkeys(v for x in rd if (v := _valid_rel_dir(root, x, True))):
            return tuple(ov)
    found = [d for d in "scripts src mcp_app cabina_core tests".split() if _valid_rel_dir(root, d)]
    extra = ("cabina*.py", ".githooks/*.py", ".agents/workflows/*.py")
    pats = extra if "scripts" in found else ("build_*.py", *extra)
    rels = (x.relative_to(root).as_posix() for p in pats for x in sorted(root.glob(p)))
    found.extend(n for r in rels if (n := _valid_rel_dir(root, r, True)))
    return tuple(found) if found else ("scripts", "tests")


def _resolve_scan_dirs(root: Path, profile: str) -> tuple[str, ...]:
    cfg = _read_json(root / "nk_project.json", root) or {}
    if profile != "app-repo":
        return _cp_scan_dirs(root, cfg)
    found = [be] if (be := _valid_rel_dir(root, cfg.get("backend_dir"))) else []
    cands = ("src_app", "src", "app", "backend", "backend/tests", "tests")
    found.extend(item for item in cands if item not in found and (root / item).is_dir())
    return tuple(found) if found else ("src_app", "src", "app", "backend", "tests")


def load_code_shape_policy(policy_path: Any = None, workspace_root: Any = None) -> JsonDict:
    rel = Path("nk_genome/configs/code_shape_policy.json")
    rt, ln = (Path(workspace_root).resolve(), None) if workspace_root else _root_and_lane(__file__)
    auto = ([ln / rel] if ln else []) + [rt / ".staging" / rel, rt / rel]
    for cand in [Path(policy_path)] if policy_path is not None else auto:
        if (doc := _read_json(cand, rt)) is not None and isinstance(doc.get("profiles"), dict):
            return merge_policy_dicts(json.loads(json.dumps(DEFAULT_POLICY)), doc)
    return json.loads(json.dumps(DEFAULT_POLICY))


class _Eval:
    def __init__(self, path: str, prof: str, pcfg: JsonMap, role: Any) -> None:
        self.path, self.prof, self.pcfg, self.role = path, prof, pcfg, role
        self.is_t, self.viols, self.warns = is_test_path(path), [], []

    def add(self, dst: list[JsonDict], rid: str, msg: str, ln: int = 1, sym: Any = None) -> None:
        sev = "LOW" if dst is self.warns else "HIGH"
        dst.append(make_violation(rid, self.path, msg, ln, sym, sev))

    def lim(self, d: JsonMap, dl: int, db: int) -> tuple[int, int]:
        return int(_cfg(d, "max_formatted_lines", dl)), int(_cfg(d, "max_file_bytes", db))

    def visit_fns(self, stmts: Sequence[ast.stmt], pfx: str, out: list[JsonDict]) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.ClassDef):
                self.visit_fns(stmt.body, f"{pfx}.{stmt.name}" if pfx else stmt.name, out)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qn = f"{pfx}.{stmt.name}" if pfx else stmt.name
                cogc, cc = compute_cognitive_complexity(stmt), compute_cyclomatic_complexity(stmt)
                nest, params = compute_max_nesting(stmt), count_function_params(stmt)
                rec = {"name": qn, "short_name": stmt.name, "lineno": int(stmt.lineno)}
                out.append({**rec, "cogc": cogc, "cc": cc, "nesting": nest, "params": params})
                self.visit_fns(stmt.body, qn, out)

    def app_role(self, is_d: bool) -> str:
        if self.role:
            return "service" if self.role == "declarative" and not is_d else str(self.role)
        if self.is_t or is_d:
            return "test" if self.is_t else "declarative"
        low = self.path.lower()
        if any(k in low for k in ("/router", "/routes", "/endpoints", "router.py", "routes.py")):
            return "router"
        dom = ("/repo", "/domain", "/models")
        return "repo_domain" if any(tok in low for tok in dom) else "service"

    def resolve_caps(self, is_d: bool) -> tuple[str, int, int, int | None]:
        if self.prof == "app-repo":
            eff, roles = self.app_role(is_d), self.pcfg.get("roles", {})
            rc = roles.get(eff, roles.get("service", {}))
            sf = _cfg(rc, "max_formatted_lines_warn", _cfg(rc, "max_formatted_lines_soft", None))
            return eff, *self.lim(rc, 600, 36000), (int(sf) if sf is not None else None)
        if is_d:
            dcfg = self.pcfg.get("declarative_exemption", {})
            return "declarative", *self.lim(dcfg, 780, 44000), None
        return ("test" if self.is_t else "control-plane"), *self.lim(self.pcfg, 750, 42000), None

    def chk_fns(self, fns: Sequence[JsonMap]) -> None:
        s1 = "cogc:max_cogc:15::0 cc:max_cc_hard:15:max_cc_warn:10"
        s2 = "nesting:max_nesting:4::0 params:max_params_hard:8:max_params_warn:6"
        for fn in fns:
            nm, ln = str(fn["name"]), int(fn["lineno"])
            for key, hkey, hdef, wkey, wdef in (item.split(":") for item in f"{s1} {s2}".split()):
                val, hcap, ukey = int(fn[key]), int(_cfg(self.pcfg, hkey, int(hdef))), key.upper()
                if val > hcap:
                    self.add(self.viols, f"CS-MAX-{ukey}", f"'{nm}' {key} {val} > {hcap}.", ln, nm)
                elif wkey and val > (wcap := int(_cfg(self.pcfg, wkey, int(wdef)))):
                    self.add(self.warns, f"CS-{ukey}-WARN", f"'{nm}' {key} {val} > {wcap}.", ln, nm)

    def chk_sz(self, nl: int, nb: int, caps: tuple[Any, ...], fns: Sequence[JsonMap]) -> None:
        role, ml, mb, sl = caps
        if nl > ml:
            self.add(self.viols, "CS-MAX-LINES", f"{nl} > {ml} ({role}).", ml + 1)
        elif sl is not None and nl > sl:
            self.add(self.warns, "CS-LINES-WARN", f"{nl} > {sl} ({role}).", sl + 1)
        if nb > mb:
            self.add(self.viols, "CS-MAX-BYTES", f"{nb} B > {mb} ({role}).")
        if not self.is_t or not (pat := str(_cfg(self.pcfg, "forbid_test_name_regex", ""))):
            return
        rx, st = re.compile(pat, re.IGNORECASE), Path(self.path).stem
        for sh, nm, ln in [(st, st, 1), *((f["short_name"], f["name"], f["lineno"]) for f in fns)]:
            if rx.search(str(sh)):
                self.add(self.viols, "CS-FORBID-TEST-NAME", f"Forbidden '{nm}'.", int(ln), nm)

    def chk_hyg(self, sloc: int, bpl: float, hyg: Mapping[str, bool]) -> None:
        if sloc > (soft := int(_cfg(self.pcfg, "sloc_fmt_soft", 450))):
            self.add(self.warns, "CS-SLOC-SOFT", f"SLOC {sloc} > {soft}.")
        bcfg = self.pcfg.get("bytes_per_loc_warn")
        min_s = int(bcfg.get("min_sloc", 50)) if isinstance(bcfg, Mapping) else 50
        if sloc >= min_s and bpl > (lim := float(_cfg(self.pcfg, "bytes_per_loc_warn", 85))):
            self.add(self.warns, "CS-BYTES-PER-LOC", f"{bpl} B/SLOC > {lim}.")
        reqs = "role_header:ROLE-HEADER module_docstring:DOCSTRING dunder_all:DUNDER-ALL"
        for ckey, rid in (x.split(":") for x in (() if self.is_t else reqs.split())):
            hkey = "has_docstring" if ckey == "module_docstring" else f"has_{ckey}"
            if _cfg(self.pcfg, f"require_{ckey}", True) and not hyg[hkey]:
                self.add(self.warns, f"CS-MISSING-{rid}", f"Missing {hkey}.")

    def pack(self, role: str, is_d: bool, nums: Any, fns: Any, hyg: JsonMap) -> JsonDict:
        ks = ("cogc", "cc", "nesting", "params")
        mx = {f"max_{k}": max((int(fn[k]) for fn in fns), default=0) for k in ks}
        fl = [{k: fn[k] for k in ("name", "lineno", *ks)} for fn in fns]
        nks = "lines bytes sloc_fmt bytes_per_loc golfing_count".split()
        rep = dict(zip(nks, nums, strict=True), file_path=self.path, profile=self.prof, role=role)
        rep.update(is_test=self.is_t, is_declarative=is_d, hygiene=dict(hyg), functions=fl, **mx)
        return {**rep, "violations": self.viols, "warnings": self.warns, "ok": not self.viols}

    def run(self, code: str, nb: int) -> JsonDict:
        nl, cfg = len(code.splitlines()), self.pcfg
        try:
            tree = ast.parse(code, filename=self.path)
        except SyntaxError as exc:
            self.add(self.viols, "CS-SYNTAX-ERROR", f"Syntax: {exc.msg}", int(exc.lineno or 1))
            eh = dict.fromkeys(("has_role_header", "has_docstring", "has_dunder_all"), False)
            return self.pack("unknown", False, (nl, nb, 0, 0.0, 0), (), eh)
        r_d = cfg.get("roles", {}).get("declarative", {})
        dcfg = r_d if self.prof == "app-repo" else cfg.get("declarative_exemption", {})
        mc, zio = int(_cfg(dcfg, "max_cc", 3)), bool(_cfg(dcfg, "zero_io", True))
        is_d = is_ast_declarative(tree, max_cc=mc, zero_io=zio)
        caps, fns = self.resolve_caps(is_d), []
        self.visit_fns(getattr(tree, "body", ()), "", fns)
        self.chk_sz(nl, nb, caps, fns)
        self.chk_fns(fns)
        self.viols.extend(golf := check_indent_golfing_shape(code, self.path))
        af = bool(_cfg(cfg, "allow_if_false_mirrors", True))
        if not bool(_cfg(cfg, "cross_package_private_access", False)):
            scan_p = find_cross_package_private_access
            self.viols.extend(scan_p(tree, self.path, allow_if_false_mirrors=af))
        bm = rb if isinstance(rb := cfg.get("bytes_per_loc_warn"), Mapping) else {}
        ek = ("exclude_role_header", "exclude_multiline_strings")
        kw = {k: bool(bm.get(k, True)) for k in ek}
        bpl, sloc = compute_bytes_per_loc(code, allow_if_false_mirrors=af, **kw)
        self.chk_hyg(sloc, bpl, hyg := inspect_module_hygiene(code, tree))
        return self.pack(caps[0], is_d, (nl, nb, sloc, bpl, len(golf)), fns, hyg)


def evaluate_file_shape(
    file_path: str | Path,
    source: Any = None,
    *,
    policy: Any = None,
    profile: str = "control-plane",
    role: Any = None,
) -> JsonDict:
    pol = policy if policy is not None else load_code_shape_policy()
    pcfg = pol.get("profiles", {}).get(profile) or DEFAULT_POLICY["profiles"]["control-plane"]
    raw = str(source).encode("utf-8") if source is not None else Path(file_path).read_bytes()
    code = str(source) if source is not None else raw.decode("utf-8-sig")
    return _Eval(normalize_rel_path(file_path), profile, pcfg, role).run(code, len(raw))


def _walk_py(base: Path) -> list[Path]:
    skip = {".git", ".staging", ".venv", "venv", "node_modules", "__pycache__"}
    out: list[Path] = []
    for dp, dns, fns in os.walk(base):
        dns[:] = sorted(n for n in dns if n.lower() not in skip and not _is_reparse(Path(dp, n)))
        out.extend(Path(dp, fn) for fn in sorted(fns) if fn.endswith(".py"))
    return out


def _iter_repo(root: Path, dirs: Sequence[str], pol: JsonMap, prof: str) -> list[JsonDict]:
    res_root, cands, reps = root.resolve(), [], []
    for rel in dirs:
        try:
            ok = (base := root / rel).resolve().is_relative_to(res_root)
        except OSError:
            continue
        if not ok or _has_reparse(base, root):
            continue
        if base.is_file() and base.suffix == ".py":
            cands.append(base)
        elif base.is_dir():
            cands.extend(_walk_py(base))
    rps = (p.resolve() for p in cands if not _is_reparse(p))
    for rpath in dict.fromkeys(rp for rp in rps if rp.is_relative_to(res_root)):
        rel, raw = rpath.relative_to(res_root).as_posix(), rpath.read_bytes()
        rep = evaluate_file_shape(rel, raw.decode("utf-8-sig"), policy=pol, profile=prof)
        reps.append({**rep, "bytes": len(raw)})
    return reps


def generate_baseline(
    root_dir: str | Path,
    *,
    policy: Any = None,
    profile: str = "control-plane",
    scan_dirs: Sequence[str] = ("scripts", "tests"),
    include_all: bool = False,
) -> JsonDict:
    root = Path(root_dir).resolve()
    pol = policy if policy is not None else load_code_shape_policy(workspace_root=root)
    pcfg = pol.get("profiles", {}).get(profile) or DEFAULT_POLICY["profiles"]["control-plane"]
    ml = int(_cfg(pcfg, "max_formatted_lines", 750))
    ks = "lines bytes sloc_fmt max_cogc max_cc max_nesting max_params golfing_count".split()
    vk, fmap = ("rule_id", "symbol_name", "line_number", "message"), {}
    for rep in _iter_repo(root, scan_dirs, pol, profile):
        if include_all or rep["violations"] or int(rep["lines"]) > ml:
            vs = [{k: v.get(k) for k in vk} for v in rep.get("violations", ())]
            fmap[rep["file_path"]] = {**{k: int(rep[k]) for k in ks}, "violations": vs}
    sv = str(pol.get("schema_version", "nk-code-shape-v3.1"))
    return {"schema_version": sv, "profile": profile, "files": dict(sorted(fmap.items()))}


class _Ratchet:
    def _cl(self, x: Any) -> list[JsonDict]:
        return [dict(v) for v in x if isinstance(v, Mapping)] if isinstance(x, list) else []

    def _si(self, v: Any) -> int:
        return v if isinstance(v, int) and not isinstance(v, bool) else 0

    def reg(self, r: str, why: str, rid: str, msg: str, **kw: Any) -> JsonDict:
        return {"file_path": r, "reason": why, "rule_id": rid, "message": msg, **kw}

    def scores(self, viols: Sequence[JsonMap]) -> dict[tuple[str, str], int]:
        out: dict[tuple[str, str], int] = {}
        for item in viols:
            if (rid := str(item.get("rule_id") or "")) and (sym := item.get("symbol_name")):
                m = re.search(r"\b(\d+)\s*>\s*\d+", str(item.get("message") or ""))
                key = (rid, str(sym))
                out[key] = max(out.get(key, 0), int(m.group(1)) if m else 0)
        return out

    def syms(self, r: str, vs: Sequence[JsonMap], bvs: Sequence[JsonMap]) -> list[JsonDict]:
        bsym, out, rg = self.scores(bvs), [], self.reg
        for (rid, sym), cv in sorted(self.scores(vs).items()):
            if (rid, sym) not in bsym:
                msg = f"New {rid} on '{sym}'."
                out.append(rg(r, "new_symbol_violation", rid, msg, symbol_name=sym))
            elif cv > (bv := bsym[(rid, sym)]):
                kw = {"symbol_name": sym, "baseline": bv, "current": cv}
                out.append(rg(r, "symbol_metric_regression", rid, f"'{sym}' {bv}->{cv}.", **kw))
        return out

    def file(self, rep: JsonMap, base: Any) -> tuple[list[JsonDict], bool]:
        r, vs, rg = str(rep["file_path"]), self._cl(rep.get("violations")), self.reg
        if not vs:
            return [], False
        if not isinstance(base, Mapping):
            out = []
            for v in vs:
                kw = {"symbol_name": v.get("symbol_name"), "line_number": v.get("line_number")}
                out.append(rg(r, "new_file_violation", v["rule_id"], v["message"], **kw))
            return out, False
        bvs = self._cl(base.get("violations"))
        cc, bc = (Counter(str(v.get("rule_id") or "") for v in s) for s in (vs, bvs))
        p1 = "lines:CS-MAX-LINES bytes:CS-MAX-BYTES max_cogc:CS-MAX-COGC max_cc:CS-MAX-CC"
        p2 = "max_nesting:CS-MAX-NESTING max_params:CS-MAX-PARAMS golfing_count:QD-INDENT-GOLFING"
        rs: list[JsonDict] = []
        for m, rid in (i.split(":") for i in f"{p1} {p2}".split()):
            if cc.get(rid) and (cv := self._si(rep.get(m))) > (bv := self._si(base.get(m))):
                msg = f"{m} {bv}->{cv}."
                rs.append(rg(r, "metric_regression", rid, msg, metric=m, baseline=bv, current=cv))
        for rid, cn in sorted(cc.items()):
            if cn > (bn := bc.get(rid, 0)):
                msg = f"{rid} {bn}->{cn}."
                rs.append(rg(r, "violation_count_regression", rid, msg, baseline=bn, current=cn))
        rs.extend(self.syms(r, vs, bvs))
        return rs, not rs


def evaluate_baseline_ratchet(reports: Any, baseline: Any, *, policy: Any = None) -> JsonDict:
    reps = [reports] if isinstance(reports, Mapping) else list(reports)
    bf = baseline.get("files") if isinstance(baseline, Mapping) else None
    fold, strip, bmap = os.name == "nt", STAGING_PREFIX_RE.sub, {}
    for key, val in (bf if isinstance(bf, Mapping) else {}).items():
        bmap[(nk := strip("", normalize_rel_path(key))).lower() if fold else nk] = val
    regs, gf, ratchet = [], [], _Ratchet().file
    for rep in reps:
        rel = strip("", normalize_rel_path(str(rep["file_path"])))
        f_regs, is_gf = ratchet({**rep, "file_path": rel}, bmap.get(rel.lower() if fold else rel))
        regs.extend(f_regs)
        if is_gf:
            gf.append(rel)
    out: JsonDict = {"ok": not regs, "checked_files": len(reps), "regressions": regs}
    return {**out, "grandfathered_files": sorted(gf)}


def _emit(payload: JsonMap, out_path: str | None, show: bool, rc: int = 0) -> int:
    text = json.dumps(payload, indent=2) + "\n"
    if out_path:
        (target := Path(out_path)).parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    if show or not out_path:
        sys.stdout.write(text)
    return rc


def _run_single(args: argparse.Namespace, rt: Path, pol: JsonMap, prof: str) -> int:
    if not (t := Path(args.single_file)).is_file():
        return _emit({"ok": False, "error": f"File not found: {t}"}, args.output, True, 1)
    res = t.resolve()
    rel = res.relative_to(rt).as_posix() if res.is_relative_to(rt) else normalize_rel_path(t)
    raw = t.read_bytes()
    rep = evaluate_file_shape(rel, raw.decode("utf-8-sig"), policy=pol, profile=prof)
    rep["bytes"] = len(raw)
    if not args.baseline:
        return _emit(rep, args.output, True, int(not rep["ok"]))
    rat = evaluate_baseline_ratchet(rep, _read_json(Path(args.baseline), rt) or {}, policy=pol)
    return _emit(
        {"report": rep, "ratchet": rat, "ok": rat["ok"]}, args.output, True, int(not rat["ok"])
    )


def main(argv: Sequence[str] | None = None) -> int:
    cli = argparse.ArgumentParser(description="NK-CodeShape-v3.1 AST checker & ratchet CLI.")
    for opt in "--single-file --root --policy --baseline --output --profile".split():
        cli.add_argument(opt, type=str, default=None)
    for opt in "--check --generate-baseline --json".split():
        cli.add_argument(opt, action="store_true")
    args = cli.parse_args(argv)
    root = Path(args.root).resolve() if args.root else _root_and_lane(__file__)[0]
    pol = load_code_shape_policy(policy_path=args.policy, workspace_root=root)
    prof, base_path = _resolve_project_defaults(root, args.profile, args.baseline)
    if args.single_file:
        return _run_single(args, root, pol, prof)
    dirs = _resolve_scan_dirs(root, prof)
    if args.generate_baseline:
        pay = generate_baseline(root, policy=pol, profile=prof, scan_dirs=dirs)
        return _emit(pay, args.output, args.json)
    if args.check:
        reps = _iter_repo(root, dirs, pol, prof)
        rat = evaluate_baseline_ratchet(reps, _read_json(base_path, root) or {})
        return _emit(rat, args.output, True, int(not rat["ok"]))
    cli.print_help()
    return 2


__all__ = [
    "DEFAULT_POLICY",
    "check_indent_golfing_shape",
    "compute_bytes_per_loc",
    "compute_cognitive_complexity",
    "compute_cyclomatic_complexity",
    "compute_max_nesting",
    "compute_sloc_fmt",
    "count_function_params",
    "evaluate_baseline_ratchet",
    "evaluate_file_shape",
    "find_cross_package_private_access",
    "generate_baseline",
    "inspect_module_hygiene",
    "is_ast_declarative",
    "load_code_shape_policy",
    "main",
]

if __name__ == "__main__":
    raise SystemExit(main())
