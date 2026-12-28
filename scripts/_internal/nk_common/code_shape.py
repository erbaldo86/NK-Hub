# [ROLE]: Pure-stdlib AST code-shape policy loader, evaluator, monotonic ratchet, and CLI.
"""NK-CodeShape-v4.0 pure-stdlib AST engine (`-I -S` safe, zero third-party deps)."""
# fmt: off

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

JsonDict, JsonMap = dict[str, Any], Mapping[str, Any]
_V4, _POL = "nk-code-shape-v4.0", "nk_genome/configs/code_shape_policy.json"
_RM = dict(zip("CS-MAX-LINES CS-MAX-BYTES CS-MAX-COGC CS-MAX-CC CS-MAX-NESTING CS-MAX-PARAMS "
               "QD-INDENT-GOLFING".split(),
               "lines bytes cogc cc nesting params golfing_count".split(), strict=True))


def _cp(raw: Any) -> str | None:
    p = raw.strip().lower() if isinstance(raw, str) else ""
    m = "app-repo-fullstack" if p == "app-repo" else p
    return m if m in ("control-plane", "app-repo-fullstack", "generic") else None


def _build_default_policy() -> JsonDict:
    off = {"max_cogc", "max_cc_warn", "max_cc_hard"}
    tag = lambda r: {k: (dict(v) if "value" in v else tag(v)) if isinstance(v, Mapping) else
                     {"value": v, "provenance": "OFFICIAL" if k in off else "LOCAL"}
                     for k, v in r.items()}
    cap = lambda ln, mb, **kw: {"max_formatted_lines": ln, "max_file_bytes": mb, **kw}
    rx = r"^test_(w|ws|round)\d+"
    dc = {"ast_verified": True, "suffix_only_forbidden": True, "max_cc": 3, "zero_io": True}
    sh: JsonDict = {"line_length": 100, "max_cogc": 15, "max_cc_warn": 10, "max_cc_hard": 15,
                    "max_nesting": 4, "max_params_warn": 6, "max_params_hard": 8,
                    "bytes_per_loc_warn": 85, "forbid_test_name_regex": rx}
    cp = {**sh, **cap(750, 42000, sloc_fmt_soft=450, hard_file_cap_enforced=True,
                      allow_if_false_mirrors=True, declarative_exemption={**dc, **cap(780, 44000)})}
    sf = cap(800, 44000, max_formatted_lines_soft=800)
    rs = {**{k: dict(sf) for k in ("router", "service", "repo_domain")},
          "declarative": {**dc, **cap(1000, 44000, max_formatted_lines_soft=800)},
          "test": {**sf, "max_formatted_lines_warn": 400}}
    ap = {**sh, "hard_file_cap_enforced": False, "sloc_fmt_soft": 800, "roles": rs,
          "allow_if_false_mirrors": False, "frontend_caps_source": "nk_project.json"}
    gn = {"line_length": 100, "sloc_fmt_soft": 800, "hard_file_cap_enforced": False,
          "forbid_test_name_regex": rx, "require_role_header": False,
          "require_module_docstring": False, "require_dunder_all": False}
    ps = {"control-plane": tag(cp), "app-repo-fullstack": tag(ap), "generic": tag(gn)}
    return {"schema_version": _V4, "policy_fallback": True, "profiles": ps}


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
    hit = next((a.parent for a in (res, *res.parents) if a.name in ("scripts", "tools")), None)
    return (hit or res.parent), None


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
    def_bl = root / "nk_tracking/arch_baseline.json"
    if _IN_HUB:
        from _internal.nk_common import nk_project_contract as npc

        c = npc.load_project_contract(root, reparse_fn=_has_reparse)
        bp = npc.resolve_baseline_path(root, contract=c, reparse_fn=_has_reparse)
        fb = bp if bp and bp.is_file() else def_bl
        return npc.canonicalize_profile(cp) or c.profile, (Path(cb) if cb else fb)
    cfg = _read_json(root / "nk_project.json", root) or {}
    cs_cfg = raw if isinstance(raw := cfg.get("code_shape"), Mapping) else {}
    prof = _cp(cp or cfg.get("profile") or cs_cfg.get("profile")) or "control-plane"
    base = validate_safe_rel_path(root, cs_cfg.get("baseline"), _has_reparse)
    return prof, (Path(cb) if cb else (base or def_bl))


def _cfg_scan_dirs(root: Path, cfg: JsonMap) -> tuple[str, ...] | None:
    rd = (raw if isinstance(raw := cfg.get("code_shape"), Mapping) else {}).get("scan_dirs")
    ok = (v for x in rd if (v := _valid_rel_dir(root, x, True))) if isinstance(rd, list) else ()
    return tuple(dict.fromkeys(ok)) or None


def _cp_scan_dirs(root: Path, cfg: JsonMap) -> tuple[str, ...]:
    if ov := _cfg_scan_dirs(root, cfg):
        return ov
    found = [d for d in "scripts src mcp_app cabina_core tests".split() if _valid_rel_dir(root, d)]
    extra = ("cabina*.py", ".githooks/*.py", ".agents/workflows/*.py")
    pats = extra if "scripts" in found else ("build_*.py", *extra)
    rels = (x.relative_to(root).as_posix() for p in pats for x in sorted(root.glob(p)))
    found.extend(n for r in rels if (n := _valid_rel_dir(root, r, True)))
    return tuple(found) if found else ("scripts", "tests")


def _resolve_scan_dirs(root: Path, profile: str) -> tuple[str, ...]:
    prof, cfg = _cp(profile) or "control-plane", _read_json(root / "nk_project.json", root) or {}
    if prof == "generic":
        fd = [d for d in ("src", "cmd", "pkg", "internal", "tests") if _valid_rel_dir(root, d)]
        return _cfg_scan_dirs(root, cfg) or tuple(fd) or ("src", "tests")
    if prof != "app-repo-fullstack":
        return _cp_scan_dirs(root, cfg)
    fd = [be] if (be := _valid_rel_dir(root, cfg.get("backend_dir"))) else []
    cands = ("src_app", "src", "app", "backend", "backend/tests", "tests")
    fd.extend(x for x in cands if x not in fd and (root / x).is_dir())
    return tuple(fd) if fd else ("src_app", "src", "app", "backend", "tests")


def _pcfg_of(pol: JsonMap, prof: str) -> JsonMap:
    cn, rp = _cp(prof) or prof, pol.get("profiles")
    hit = rp.get(cn) or rp.get(prof) if isinstance(rp, Mapping) else None
    defs = DEFAULT_POLICY["profiles"]
    return hit if isinstance(hit, Mapping) else defs.get(cn, defs["control-plane"])


def load_code_shape_policy(policy_path: Any = None, workspace_root: Any = None) -> JsonDict:
    rel = Path(_POL)
    rt, ln = (Path(workspace_root).resolve(), None) if workspace_root else _root_and_lane(__file__)
    auto = ([ln / rel] if ln else []) + [rt / ".staging" / rel, rt / rel]
    for cand in [Path(policy_path)] if policy_path is not None else auto:
        if (doc := _read_json(cand, rt)) is not None and isinstance(doc.get("profiles"), dict):
            return {**merge_policy_dicts(json.loads(json.dumps(DEFAULT_POLICY)), doc),
                    "policy_fallback": False}
    return json.loads(json.dumps(DEFAULT_POLICY))


class _Eval:
    def __init__(self, path: str, prof: str, pcfg: JsonMap, role: Any) -> None:
        self.path, self.prof, self.pcfg, self.role = path, prof, pcfg, role
        self.is_t, self.viols, self.warns = is_test_path(path), [], []
        self.hard = bool(_cfg(pcfg, "hard_file_cap_enforced", True))

    def add(self, dst: list[JsonDict], rid: str, msg: str, ln: int = 1, sym: Any = None) -> None:
        sv = "LOW" if dst is self.warns else "HIGH"
        dst.append(make_violation(rid, self.path, msg, ln, sym, sv))
    def lim(self, d: JsonMap, dl: int, db: int) -> tuple[int, int]:
        return int(_cfg(d, "max_formatted_lines", dl)), int(_cfg(d, "max_file_bytes", db))
    def visit_fns(self, stmts: Sequence[ast.stmt], pfx: str, out: list[JsonDict]) -> None:
        for st in stmts:
            if isinstance(st, ast.ClassDef):
                self.visit_fns(st.body, f"{pfx}.{st.name}" if pfx else st.name, out)
            elif isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qn = f"{pfx}.{st.name}" if pfx else st.name
                cg, cc = compute_cognitive_complexity(st), compute_cyclomatic_complexity(st)
                nt, pm = compute_max_nesting(st), count_function_params(st)
                r = {"name": qn, "short_name": st.name, "lineno": int(st.lineno)}
                out.append({**r, "cogc": cg, "cc": cc, "nesting": nt, "params": pm})
                self.visit_fns(st.body, qn, out)
    def app_role(self, is_d: bool) -> str:
        if self.role:
            return "service" if self.role == "declarative" and not is_d else str(self.role)
        if self.is_t or is_d:
            return "test" if self.is_t else "declarative"
        low = self.path.lower()
        if any(k in low for k in ("/router", "/routes", "/endpoints", "router.py", "routes.py")):
            return "router"
        dom = ("/repo", "/domain", "/models")
        return "repo_domain" if any(t in low for t in dom) else "service"
    def resolve_caps(self, is_d: bool) -> tuple[str, int, int, int | None]:
        if self.prof == "generic":
            return "generic", 800, 44000, int(_cfg(self.pcfg, "sloc_fmt_soft", 800))
        if self.prof == "app-repo-fullstack":
            ef, rs = self.app_role(is_d), self.pcfg.get("roles", {})
            rc = rs.get(ef, rs.get("service", {}))
            sf = _cfg(rc, "max_formatted_lines_warn", _cfg(rc, "max_formatted_lines_soft", None))
            return ef, *self.lim(rc, 800, 44000), (int(sf) if sf is not None else None)
        dc = self.pcfg.get("declarative_exemption", {})
        return ("declarative", *self.lim(dc, 780, 44000), None) if is_d else (
            ("test" if self.is_t else "control-plane"), *self.lim(self.pcfg, 750, 42000), None)
    def chk_fns(self, fns: Sequence[JsonMap]) -> None:
        if self.prof == "generic":
            return
        sp = "cogc:max_cogc:15::0 cc:max_cc_hard:15:max_cc_warn:10"
        sp += " nesting:max_nesting:4::0 params:max_params_hard:8:max_params_warn:6"
        for fn in fns:
            nm, ln = str(fn["name"]), int(fn["lineno"])
            for k, hk, hd, wk, wd in (x.split(":") for x in sp.split()):
                v, hc, uk = int(fn[k]), int(_cfg(self.pcfg, hk, int(hd))), k.upper()
                if v > hc:
                    self.add(self.viols, f"CS-MAX-{uk}", f"'{nm}' {k} {v} > {hc}.", ln, nm)
                elif wk and v > (wc := int(_cfg(self.pcfg, wk, int(wd)))):
                    self.add(self.warns, f"CS-{uk}-WARN", f"'{nm}' {k} {v} > {wc}.", ln, nm)
    def chk_sz(self, nl: int, nb: int, caps: tuple[Any, ...], fns: Sequence[JsonMap]) -> None:
        role, ml, mb, sl = caps
        if self.hard and nl > ml:
            self.add(self.viols, "CS-MAX-LINES", f"{nl} > {ml} ({role}).", ml + 1)
        elif sl is not None and nl > sl:
            self.add(self.warns, "CS-LINES-WARN", f"{nl} > {sl} ({role}).", sl + 1)
        if nb > mb:
            d, r = (self.viols, "CS-MAX-BYTES") if self.hard else (self.warns, "CS-BYTES-WARN")
            self.add(d, r, f"{nb} B > {mb} ({role}).")
        if not self.is_t or not (pat := str(_cfg(self.pcfg, "forbid_test_name_regex", ""))):
            return
        rx, st = re.compile(pat, re.IGNORECASE), Path(self.path).stem
        for sh, nm, ln in [(st, st, 1), *((f["short_name"], f["name"], f["lineno"]) for f in fns)]:
            if rx.search(str(sh)):
                self.add(self.viols, "CS-FORBID-TEST-NAME", f"Forbidden '{nm}'.", int(ln), nm)
    def chk_hyg(self, sloc: int, bpl: float, hyg: Mapping[str, bool]) -> None:
        sd = 450 if self.prof == "control-plane" else 800
        if sloc > (soft := int(_cfg(self.pcfg, "sloc_fmt_soft", sd))):
            self.add(self.warns, "CS-SLOC-SOFT", f"SLOC {sloc} > {soft}.")
        if self.prof == "generic":
            return
        bc = self.pcfg.get("bytes_per_loc_warn")
        ms = int(bc.get("min_sloc", 50)) if isinstance(bc, Mapping) else 50
        if sloc >= ms and bpl > (lim := float(_cfg(self.pcfg, "bytes_per_loc_warn", 85))):
            self.add(self.warns, "CS-BYTES-PER-LOC", f"{bpl} B/SLOC > {lim}.")
        rq = "role_header:ROLE-HEADER module_docstring:DOCSTRING dunder_all:DUNDER-ALL"
        for ck, rid in (x.split(":") for x in (() if self.is_t else rq.split())):
            hk = "has_docstring" if ck == "module_docstring" else f"has_{ck}"
            if _cfg(self.pcfg, f"require_{ck}", True) and not hyg[hk]:
                self.add(self.warns, f"CS-MISSING-{rid}", f"Missing {hk}.")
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
        rd = cfg.get("roles", {}).get("declarative", {})
        dc = rd if self.prof == "app-repo-fullstack" else cfg.get("declarative_exemption", {})
        is_d = is_ast_declarative(tree, max_cc=int(_cfg(dc, "max_cc", 3)),
                                  zero_io=bool(_cfg(dc, "zero_io", True)))
        caps, fns = self.resolve_caps(is_d), []
        self.visit_fns(getattr(tree, "body", ()), "", fns)
        self.chk_sz(nl, nb, caps, fns)
        self.chk_fns(fns)
        golf = [] if self.prof == "generic" else check_indent_golfing_shape(code, self.path)
        self.viols.extend(golf)
        af = bool(_cfg(cfg, "allow_if_false_mirrors", True))
        if self.prof != "generic" and not bool(_cfg(cfg, "cross_package_private_access", False)):
            self.viols.extend(find_cross_package_private_access(
                tree, self.path, allow_if_false_mirrors=af))
        bm = rb if isinstance(rb := cfg.get("bytes_per_loc_warn"), Mapping) else {}
        kw = {"exclude_role_header": bool(bm.get("exclude_role_header", True)),
              "exclude_multiline_strings": bool(bm.get("exclude_multiline_strings", True))}
        bpl, sloc = compute_bytes_per_loc(code, allow_if_false_mirrors=af, **kw)
        self.chk_hyg(sloc, bpl, hyg := inspect_module_hygiene(code, tree))
        return self.pack(caps[0], is_d, (nl, nb, sloc, bpl, len(golf)), fns, hyg)


def evaluate_file_shape(
    fp: str | Path, src: Any = None, *, policy: Any = None, profile: str = "control-plane",
    role: Any = None,
) -> JsonDict:
    cn = _cp(profile) or "control-plane"
    raw = str(src).encode("utf-8") if src is not None else Path(fp).read_bytes()
    code = str(src) if src is not None else raw.decode("utf-8-sig")
    pcfg = _pcfg_of(policy if policy is not None else load_code_shape_policy(), profile)
    return _Eval(normalize_rel_path(fp), cn, pcfg, role).run(code, len(raw))


def _walk_py(base: Path) -> list[Path]:
    skip, out = {".git", ".staging", ".venv", "venv", "node_modules", "__pycache__"}, []
    for dp, dns, fns in os.walk(base):
        dns[:] = sorted(n for n in dns if n.lower() not in skip and not _is_reparse(Path(dp, n)))
        out.extend(Path(dp, fn) for fn in sorted(fns) if fn.endswith(".py"))
    return out


def _iter_repo(root: Path, dirs: Sequence[str], pol: JsonMap, prof: str) -> list[JsonDict]:
    rr, cands = root.resolve(), []
    for rel in dirs:
        try:
            ok = (b := root / rel).resolve().is_relative_to(rr)
        except OSError:
            continue
        if ok and not _has_reparse(b, root):
            cands.extend([b] if b.is_file() and b.suffix == ".py" else (_walk_py(b)
                         if b.is_dir() else []))
    rps = dict.fromkeys(r for p in cands if not _is_reparse(p)
                        and (r := p.resolve()).is_relative_to(rr))
    return [{**evaluate_file_shape(rp.relative_to(rr).as_posix(),
                                   (raw := rp.read_bytes()).decode("utf-8-sig"),
                                   policy=pol, profile=prof), "bytes": len(raw)} for rp in rps]


def generate_baseline(
    root_dir: str | Path, *, policy: Any = None, profile: str = "control-plane",
    scan_dirs: Sequence[str] = ("scripts", "tests"), include_all: bool = False,
) -> JsonDict:
    root = Path(root_dir).resolve()
    pol = policy if policy is not None else load_code_shape_policy(workspace_root=root)
    cn = _cp(profile) or "control-plane"
    ml = int(_cfg(_pcfg_of(pol, profile), "max_formatted_lines", 750))
    ks = "lines bytes sloc_fmt max_cogc max_cc max_nesting max_params golfing_count".split()
    vk = ("rule_id", "symbol_name", "line_number", "message")
    fmap = {r["file_path"]: {**{k: int(r[k]) for k in ks},
                             "violations": [{k: v.get(k) for k in vk} for v in r["violations"]]}
            for r in _iter_repo(root, scan_dirs, pol, cn)
            if include_all or r["violations"] or int(r["lines"]) > ml}
    return {"schema_version": str(pol.get("schema_version", _V4)), "profile": cn,
            "files": dict(sorted(fmap.items()))}


def _pmv(msg: str) -> int:
    return int(m.group(1)) if (m := re.search(r"\b(\d+)\s*(?:B\s*)?>\s*\d+", msg)) else 0


class _Ratchet:
    def _cl(self, x: Any) -> list[JsonDict]:
        return [dict(v) for v in x if isinstance(v, Mapping)] if isinstance(x, list) else []
    def _si(self, v: Any) -> int:
        return v if isinstance(v, int) and not isinstance(v, bool) else 0
    def reg(self, r: str, why: str, rid: str, msg: str, **kw: Any) -> JsonDict:
        bv, cv = self._si(kw.get("baseline")), self._si(kw.get("current"))
        m, sym = kw.pop("metric", _RM.get(rid, "violation")), kw.pop("symbol_name", None)
        meta = {"metric": m, "symbol_name": sym, "baseline": bv, "current": cv, "delta": cv - bv}
        return {"file_path": r, "reason": why, "rule_id": rid, "message": msg, **meta, **kw}
    def scores(self, viols: Sequence[JsonMap]) -> dict[tuple[str, str], int]:
        out: dict[tuple[str, str], int] = {}
        for it in viols:
            if (rid := str(it.get("rule_id") or "")) and (sym := it.get("symbol_name")):
                k = (rid, str(sym))
                out[k] = max(out.get(k, 0), _pmv(str(it.get("message") or "")))
        return out
    def syms(self, r: str, vs: Sequence[JsonMap], bvs: Sequence[JsonMap]) -> list[JsonDict]:
        bs, out, rg = self.scores(bvs), [], self.reg
        for (rid, sym), cv in sorted(self.scores(vs).items()):
            if (rid, sym) not in bs:
                kw = {"symbol_name": sym, "baseline": 0, "current": cv or 1}
                out.append(rg(r, "new_symbol_violation", rid, f"New {rid} on '{sym}'.", **kw))
            elif cv > (bv := bs[(rid, sym)]):
                kw = {"symbol_name": sym, "baseline": bv, "current": cv}
                out.append(rg(r, "symbol_metric_regression", rid, f"'{sym}' {bv}->{cv}.", **kw))
        return out
    def file(self, rep: JsonMap, base: Any) -> tuple[list[JsonDict], bool]:
        r, vs, rg = str(rep["file_path"]), self._cl(rep.get("violations")), self.reg
        if not vs:
            return [], False
        if not isinstance(base, Mapping):
            nf = "new_file_violation"
            return [rg(r, nf, v["rule_id"], v["message"], symbol_name=v.get("symbol_name"),
                       line_number=v.get("line_number"), baseline=0,
                       current=_pmv(str(v.get("message") or "")) or 1) for v in vs], False
        bvs = self._cl(base.get("violations"))
        cc, bc = (Counter(str(v.get("rule_id") or "") for v in s) for s in (vs, bvs))
        rs = [rg(r, "metric_regression", rid, f"{m} {bv}->{cv}.",
                 metric=m, baseline=bv, current=cv) for rid, m in _RM.items()
              if cc.get(rid) and (cv := self._si(rep.get(m))) > (bv := self._si(base.get(m)))]
        rs.extend(rg(r, "violation_count_regression", rid, f"{rid} {bn}->{cn}.",
                     metric="violation_count", baseline=bn, current=cn)
                  for rid, cn in sorted(cc.items()) if cn > (bn := bc.get(rid, 0)))
        sr = self.syms(r, vs, bvs)
        return [*rs, *sr], not (rs or sr)


def evaluate_baseline_ratchet(reports: Any, baseline: Any, *, policy: Any = None) -> JsonDict:
    reps = [reports] if isinstance(reports, Mapping) else list(reports)
    bf = baseline.get("files") if isinstance(baseline, Mapping) else None
    fold, strip, bmap = os.name == "nt", STAGING_PREFIX_RE.sub, {}
    for key, val in (bf if isinstance(bf, Mapping) else {}).items():
        bmap[(nk := strip("", normalize_rel_path(key))).lower() if fold else nk] = val
    regs, gf, ratchet = [], [], _Ratchet().file
    for rep in reps:
        rel = strip("", normalize_rel_path(str(rep["file_path"])))
        fr, is_gf = ratchet({**rep, "file_path": rel}, bmap.get(rel.lower() if fold else rel))
        regs.extend(fr)
        gf.extend([rel] if is_gf else [])
    return {"ok": not regs, "checked_files": len(reps), "regressions": regs,
            "grandfathered_files": sorted(gf)}


def _emit(pay: JsonMap, out: str | None, show: bool, rc: int = 0) -> int:
    txt = json.dumps(pay, indent=2) + "\n"
    if out:
        (tgt := Path(out)).parent.mkdir(parents=True, exist_ok=True)
        tgt.write_text(txt, encoding="utf-8", newline="\n")
    sys.stdout.write(txt if (show or not out) else "")
    return rc


def _run_single(args: argparse.Namespace, rt: Path, pol: JsonMap, prof: str) -> int:
    if not (t := Path(args.single_file)).is_file():
        return _emit({"ok": False, "error": f"File not found: {t}"}, args.output, True, 1)
    res, raw = t.resolve(), t.read_bytes()
    rel = res.relative_to(rt).as_posix() if res.is_relative_to(rt) else normalize_rel_path(t)
    rep = {**evaluate_file_shape(rel, raw.decode("utf-8-sig"), policy=pol, profile=prof),
           "bytes": len(raw)}
    if not args.baseline:
        return _emit(rep, args.output, True, int(not rep["ok"]))
    rat = evaluate_baseline_ratchet(rep, _read_json(Path(args.baseline), rt) or {}, policy=pol)
    return _emit({"report": rep, "ratchet": rat, "ok": rat["ok"]}, args.output, True,
                 int(not rat["ok"]))


def main(argv: Sequence[str] | None = None) -> int:
    cli = argparse.ArgumentParser(description="NK-CodeShape-v4.0 AST checker & ratchet CLI.")
    for opt in "--single-file --root --policy --baseline --output --profile".split():
        cli.add_argument(opt, type=str, default=None)
    for opt in "--check --generate-baseline --json".split():
        cli.add_argument(opt, action="store_true")
    a = cli.parse_args(argv)
    rt = Path(a.root).resolve() if a.root else _root_and_lane(__file__)[0]
    pol = load_code_shape_policy(policy_path=a.policy, workspace_root=rt)
    prof, bp = _resolve_project_defaults(rt, a.profile, a.baseline)
    if a.single_file:
        return _run_single(a, rt, pol, prof)
    dirs = _resolve_scan_dirs(rt, prof)
    if a.generate_baseline:
        pay = generate_baseline(rt, policy=pol, profile=prof, scan_dirs=dirs)
        return _emit(pay, a.output, a.json)
    if a.check:
        rat = evaluate_baseline_ratchet(_iter_repo(rt, dirs, pol, prof), _read_json(bp, rt) or {})
        return _emit(rat, a.output, True, int(not rat["ok"]))
    cli.print_help()
    return 2


__all__ = [
    "DEFAULT_POLICY", "check_indent_golfing_shape", "compute_bytes_per_loc",
    "compute_cognitive_complexity", "compute_cyclomatic_complexity", "compute_max_nesting",
    "compute_sloc_fmt", "count_function_params", "evaluate_baseline_ratchet",
    "evaluate_file_shape", "find_cross_package_private_access", "generate_baseline",
    "inspect_module_hygiene", "is_ast_declarative", "load_code_shape_policy", "main",
]

if __name__ == "__main__":
    raise SystemExit(main())
# fmt: on
