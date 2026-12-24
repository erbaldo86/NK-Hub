# [ROLE] Pure-stdlib AST code-shape policy loader, evaluator, monotonic ratchet, and CLI.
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

if __package__ in (None, ""):
    _sc = str(Path(__file__).resolve().parents[2])
    if _sc not in sys.path:
        sys.path.insert(0, _sc)

from _internal.nk_common.code_shape_metrics import (  # noqa: E402
    STAGING_PREFIX_RE,
    check_indent_golfing_shape,
    compute_bytes_per_loc,
    compute_cognitive_complexity,
    compute_cyclomatic_complexity,
    compute_max_nesting,
    compute_sloc_fmt,
    count_function_params,
    find_cross_package_private_access,
    inspect_module_hygiene,
    is_ast_declarative,
    is_test_path,
    make_violation,
    normalize_rel_path,
)

_D, _M, _L, _P = dict[str, Any], Mapping[str, Any], list[dict[str, Any]], str | Path
_POL_REL = Path("nk_genome/configs/code_shape_policy.json")
_SKIP_DIRS = {".git", ".staging", ".venv", "venv", "node_modules", "__pycache__"}
_SYM_VAL_RE = re.compile(r"\b(\d+)\s*>\s*\d+")
_DEF_RAW = (
    '{"s":{"line_length":100,"$Mcogc":15,"$Mcc_warn":10,"$Mcc_hard":15,"$Mnesting":4,'
    '"$Mparams_warn":6,"$Mparams_hard":8,"forbid_test_name_regex":"^test_(w|ws|round)\\\\d+",'
    '"bytes_per_loc_warn":85},"p":{"control-plane":{"$L":750,"$B":42000,"sloc_fmt_soft":450,'
    '"$A":true,"declarative_exemption":{$D,"$L":780,"$B":44000}},"app-repo":{"$A":false,'
    '"frontend_caps_source":"nk_project.json","roles":{"router":{"$L":450,"$B":28000},'
    '"service":{"$L":600,"$B":36000},"repo_domain":{"$L":600,"$B":44000},"declarative":'
    '{$D,"$L_soft":800,"$L":1000,"$B":44000},"test":{"$L_warn":400,"$L":600,"$B":44000}}}}}'
)


def _hy(raw: _M) -> _D:
    off = {"max_cogc", "max_cc_warn", "max_cc_hard"}
    return {
        k: (dict(v) if "value" in v else _hy(v))
        if isinstance(v, Mapping)
        else {"value": v, "provenance": "OFFICIAL" if k in off else "LOCAL"}
        for k, v in raw.items()
    }


_DEC = '"ast_verified":true,"suffix_only_forbidden":true,"max_cc":3,"zero_io":true'
_DJ = _DEF_RAW.replace("$D", _DEC).replace("$L", "max_formatted_lines").replace("$M", "max_")
_RAW = json.loads(_DJ.replace("$B", "max_file_bytes").replace("$A", "allow_if_false_mirrors"))
_DP = {k: _hy({**_RAW["s"], **v}) for k, v in _RAW["p"].items()}
DEFAULT_POLICY: _D = {"schema_version": "nk-code-shape-v3.1", "profiles": _DP}


def _cfg(cfg: _M, key: str, default: Any) -> Any:
    v = cfg.get(key, default)
    return v["value"] if isinstance(v, Mapping) and "value" in v else (default if v is None else v)


def _merge(a: _D, b: _M) -> _D:
    out = dict(a)
    for k, v in b.items():
        out[k] = _merge(out[k], v) if isinstance(v, Mapping) and isinstance(out.get(k), dict) else v
    return out


def _root_and_lane(p: _P) -> tuple[Path, Path | None]:
    c = Path(p).resolve()
    low = [x.lower() for x in c.parts]
    if ".staging" in low:
        i = low.index(".staging")
        h, t = (Path(*c.parts[:i]) if i else c.parent), c.parts[i + 1 :]
        ln = h / ".staging" / t[0] / t[1] if len(t) > 1 and t[0].lower() == "lanes" else None
        return h, ln
    return next((a.parent for a in (c, *c.parents) if a.name == "scripts"), c.parent), None


def _read_json(p: Path) -> _D | None:
    try:
        d = json.loads(p.read_text("utf-8-sig")) if p.is_file() else None
        return d if isinstance(d, dict) else None
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def load_code_shape_policy(policy_path: Any = None, workspace_root: Any = None) -> _D:
    rt, ln = (Path(workspace_root).resolve(), None) if workspace_root else _root_and_lane(__file__)
    auto = ([ln / _POL_REL] if ln else []) + [rt / ".staging" / _POL_REL, rt / _POL_REL]
    for p in [Path(policy_path)] if policy_path is not None else auto:
        if (d := _read_json(p)) is not None and isinstance(d.get("profiles"), dict):
            return _merge(json.loads(json.dumps(DEFAULT_POLICY)), d)
    return json.loads(json.dumps(DEFAULT_POLICY))


class _Eval:
    def __init__(self, path: str, prof: str, pcfg: _M, role: Any) -> None:
        self.path, self.prof, self.pcfg, self.role = path, prof, pcfg, role
        self.is_t, self.viols, self.warns = is_test_path(path), [], []

    def add(self, dst: _L, rid: str, msg: str, ln: int = 1, sym: Any = None) -> None:
        dst.append(
            make_violation(rid, self.path, msg, ln, sym, "LOW" if dst is self.warns else "HIGH")
        )

    def lim(self, d: _M, dl: int, db: int) -> tuple[int, int]:
        return int(_cfg(d, "max_formatted_lines", dl)), int(_cfg(d, "max_file_bytes", db))

    def visit_fns(self, stmts: Sequence[ast.stmt], pfx: str, out: _L) -> None:
        for st in stmts:
            if isinstance(st, ast.ClassDef):
                self.visit_fns(st.body, f"{pfx}.{st.name}" if pfx else st.name, out)
            elif isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qn = f"{pfx}.{st.name}" if pfx else st.name
                r: _D = {"name": qn, "short_name": st.name, "lineno": int(st.lineno)}
                r["cogc"] = compute_cognitive_complexity(st)
                r["cc"] = compute_cyclomatic_complexity(st)
                r["nesting"], r["params"] = compute_max_nesting(st), count_function_params(st)
                out.append(r)
                self.visit_fns(st.body, qn, out)

    def app_role(self, is_d: bool) -> str:
        if self.role:
            return "service" if self.role == "declarative" and not is_d else str(self.role)
        if self.is_t or is_d:
            return "test" if self.is_t else "declarative"
        lo = self.path.lower()
        if any(k in lo for k in ("/router", "/routes", "/endpoints", "router.py", "routes.py")):
            return "router"
        return "repo_domain" if any(k in lo for k in ("/repo", "/domain", "/models")) else "service"

    def resolve_caps(self, is_d: bool) -> tuple[str, int, int, int | None]:
        if self.prof == "app-repo":
            eff, roles = self.app_role(is_d), self.pcfg.get("roles", {})
            rc = roles.get(eff, roles.get("service", {}))
            s = _cfg(rc, "max_formatted_lines_warn", _cfg(rc, "max_formatted_lines_soft", None))
            return eff, *self.lim(rc, 600, 36000), (int(s) if s is not None else None)
        if is_d:
            de = self.pcfg.get("declarative_exemption", {})
            return "declarative", *self.lim(de, 780, 44000), None
        return ("test" if self.is_t else "control-plane"), *self.lim(self.pcfg, 750, 42000), None

    def chk_fns(self, fns: Sequence[_M]) -> None:
        s = "cogc:max_cogc:15::0 cc:max_cc_hard:15:max_cc_warn:10 "
        s += "nesting:max_nesting:4::0 params:max_params_hard:8:max_params_warn:6"
        for fn in fns:
            nm, ln = str(fn["name"]), int(fn["lineno"])
            for k, hk, hd, wk, wd in (x.split(":") for x in s.split()):
                val, hc, uk = int(fn[k]), int(_cfg(self.pcfg, hk, int(hd))), k.upper()
                if val > hc:
                    self.add(self.viols, f"CS-MAX-{uk}", f"'{nm}' {k} {val} > {hc}.", ln, nm)
                elif wk and val > (wc := int(_cfg(self.pcfg, wk, int(wd)))):
                    self.add(self.warns, f"CS-{uk}-WARN", f"'{nm}' {k} {val} > {wc}.", ln, nm)

    def chk_sz(self, nl: int, nb: int, caps: tuple[Any, ...], fns: Sequence[_M]) -> None:
        er, ml, mb, sl = caps
        if nl > ml:
            self.add(self.viols, "CS-MAX-LINES", f"{nl} > {ml} ({er}).", ml + 1)
        elif sl is not None and nl > sl:
            self.add(self.warns, "CS-LINES-WARN", f"{nl} > {sl} ({er}).", sl + 1)
        if nb > mb:
            self.add(self.viols, "CS-MAX-BYTES", f"{nb} B > {mb} ({er}).")
        if not self.is_t or not (pat := str(_cfg(self.pcfg, "forbid_test_name_regex", ""))):
            return
        rx, st = re.compile(pat, re.IGNORECASE), Path(self.path).stem
        for sh, nm, ln in [(st, st, 1), *((f["short_name"], f["name"], f["lineno"]) for f in fns)]:
            if rx.search(str(sh)):
                self.add(self.viols, "CS-FORBID-TEST-NAME", f"Forbidden '{nm}'.", int(ln), nm)

    def chk_hyg(self, sloc: int, bpl: float, hyg: Mapping[str, bool]) -> None:
        if sloc > (soft := int(_cfg(self.pcfg, "sloc_fmt_soft", 450))):
            self.add(self.warns, "CS-SLOC-SOFT", f"SLOC {sloc} > {soft}.")
        bc = self.pcfg.get("bytes_per_loc_warn")
        ms = int(bc.get("min_sloc", 50)) if isinstance(bc, Mapping) else 50
        if sloc >= ms and bpl > (lim := float(_cfg(self.pcfg, "bytes_per_loc_warn", 85))):
            self.add(self.warns, "CS-BYTES-PER-LOC", f"{bpl} B/SLOC > {lim}.")
        if self.is_t:
            return
        for x in "role_header:ROLE-HEADER module_docstring:DOCSTRING dunder_all:DUNDER-ALL".split():
            ck, rid = x.split(":")
            hk = "has_docstring" if ck == "module_docstring" else f"has_{ck}"
            if _cfg(self.pcfg, f"require_{ck}", True) and not hyg[hk]:
                self.add(self.warns, f"CS-MISSING-{rid}", f"Missing {hk}.")

    def pack(self, role: str, is_d: bool, nums: tuple[Any, ...], fns: Sequence[_M], hyg: _M) -> _D:
        ks = ("cogc", "cc", "nesting", "params")
        mx = {f"max_{k}": max((int(f[k]) for f in fns), default=0) for k in ks}
        fl = [{k: f[k] for k in ("name", "lineno", *ks)} for f in fns]
        d: _D = {"file_path": self.path, "profile": self.prof, "role": role, "is_test": self.is_t}
        ns = dict(
            zip(("lines", "bytes", "sloc_fmt", "bytes_per_loc", "golfing_count"), nums, strict=True)
        )
        d.update({"is_declarative": is_d, **ns, "hygiene": dict(hyg), "functions": fl, **mx})
        return {**d, "violations": self.viols, "warnings": self.warns, "ok": not self.viols}

    def run(self, code: str, nb: int) -> _D:
        nl, p = len(code.splitlines()), self.pcfg
        try:
            tree = ast.parse(code, filename=self.path)
        except SyntaxError as exc:
            self.add(self.viols, "CS-SYNTAX-ERROR", f"Syntax: {exc.msg}", int(exc.lineno or 1))
            eh = dict.fromkeys(("has_role_header", "has_docstring", "has_dunder_all"), False)
            return self.pack("unknown", False, (nl, nb, 0, 0.0, 0), (), eh)
        r_d = p.get("roles", {}).get("declarative", {})
        dc = r_d if self.prof == "app-repo" else p.get("declarative_exemption", {})
        mc, zio = int(_cfg(dc, "max_cc", 3)), bool(_cfg(dc, "zero_io", True))
        is_d = is_ast_declarative(tree, max_cc=mc, zero_io=zio)
        caps, fns = self.resolve_caps(is_d), []
        self.visit_fns(getattr(tree, "body", ()), "", fns)
        self.chk_sz(nl, nb, caps, fns)
        self.chk_fns(fns)
        self.viols.extend(golf := check_indent_golfing_shape(code, self.path))
        af = bool(_cfg(p, "allow_if_false_mirrors", True))
        if not bool(_cfg(p, "cross_package_private_access", False)):
            self.viols.extend(
                find_cross_package_private_access(tree, self.path, allow_if_false_mirrors=af)
            )
        b = rb if isinstance(rb := p.get("bytes_per_loc_warn"), Mapping) else {}
        kw = {k: bool(b.get(k, True)) for k in ("exclude_role_header", "exclude_multiline_strings")}
        bpl, sloc = compute_bytes_per_loc(code, allow_if_false_mirrors=af, **kw)
        self.chk_hyg(sloc, bpl, hyg := inspect_module_hygiene(code, tree))
        return self.pack(caps[0], is_d, (nl, nb, sloc, bpl, len(golf)), fns, hyg)


def evaluate_file_shape(
    file_path: _P,
    source: Any = None,
    *,
    policy: Any = None,
    profile: str = "control-plane",
    role: Any = None,
) -> _D:
    pol = policy if policy is not None else load_code_shape_policy()
    pcfg = pol.get("profiles", {}).get(profile) or DEFAULT_POLICY["profiles"]["control-plane"]
    raw = str(source).encode("utf-8") if source is not None else Path(file_path).read_bytes()
    code = str(source) if source is not None else raw.decode("utf-8-sig")
    return _Eval(normalize_rel_path(file_path), profile, pcfg, role).run(code, len(raw))


def _iter_repo(root: Path, dirs: Sequence[str], pol: _M, prof: str) -> list[_D]:
    reps: list[_D] = []
    for d in dirs:
        for dp, dns, fns in os.walk(root / d) if (root / d).is_dir() else ():
            dns[:] = sorted(x for x in dns if x not in _SKIP_DIRS)
            for f in sorted(x for x in fns if x.endswith(".py")):
                p = Path(dp) / f
                rel, raw = p.resolve().relative_to(root).as_posix(), p.read_bytes()
                rep = evaluate_file_shape(rel, raw.decode("utf-8-sig"), policy=pol, profile=prof)
                reps.append({**rep, "bytes": len(raw)})
    return reps


def generate_baseline(
    root_dir: _P,
    *,
    policy: Any = None,
    profile: str = "control-plane",
    scan_dirs: Sequence[str] = ("scripts", "tests"),
    include_all: bool = False,
) -> _D:
    root = Path(root_dir).resolve()
    pol = policy if policy is not None else load_code_shape_policy(workspace_root=root)
    pcfg = pol.get("profiles", {}).get(profile) or DEFAULT_POLICY["profiles"]["control-plane"]
    ml = int(_cfg(pcfg, "max_formatted_lines", 750))
    ks = "lines bytes sloc_fmt max_cogc max_cc max_nesting max_params golfing_count".split()
    vk, fmap = ("rule_id", "symbol_name", "line_number", "message"), {}
    for rep in _iter_repo(root, scan_dirs, pol, profile):
        if include_all or rep["violations"] or int(rep["lines"]) > ml:
            vs = [{k: v.get(k) for k in vk} for v in rep.get("violations", ())]
            fmap[str(rep["file_path"])] = {**{k: int(rep[k]) for k in ks}, "violations": vs}
    sv = str(pol.get("schema_version", "nk-code-shape-v3.1"))
    return {"schema_version": sv, "profile": profile, "files": dict(sorted(fmap.items()))}


def _reg(rel: str, reason: str, rid: str, msg: str, **kw: Any) -> _D:
    return {"file_path": rel, "reason": reason, "rule_id": rid, "message": msg, **kw}


def _safe_int(val: Any) -> int:
    return val if isinstance(val, int) and not isinstance(val, bool) else 0


def _clean_viols(raw: Any) -> _L:
    return [dict(v) for v in raw if isinstance(v, Mapping)] if isinstance(raw, list) else []


def _sym_scores(viols: Sequence[_M]) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for v in viols:
        if not isinstance(v, Mapping):
            continue
        if (rid := str(v.get("rule_id") or "")) and (sym := v.get("symbol_name")):
            m = _SYM_VAL_RE.search(str(v.get("message") or ""))
            k = (rid, str(sym))
            out[k] = max(out.get(k, 0), int(m.group(1)) if m else 0)
    return out


def _ratchet_syms(rel: str, viols: Sequence[_M], base_viols: Sequence[_M]) -> _L:
    bsym, out = _sym_scores(base_viols), []
    for (rid, sym), cv in sorted(_sym_scores(viols).items()):
        if (rid, sym) not in bsym:
            out.append(
                _reg(rel, "new_symbol_violation", rid, f"New {rid} on '{sym}'.", symbol_name=sym)
            )
        elif cv > (bv := bsym[(rid, sym)]):
            out.append(
                _reg(
                    rel,
                    "symbol_metric_regression",
                    rid,
                    f"'{sym}' {bv}->{cv}.",
                    symbol_name=sym,
                    baseline=bv,
                    current=cv,
                )
            )
    return out


def _ratchet_file(rep: _M, base: Any) -> tuple[_L, bool]:
    rel, viols = str(rep["file_path"]), _clean_viols(rep.get("violations"))
    if not viols:
        return [], False
    if not isinstance(base, Mapping):
        return [_reg(rel, "new_file_violation", v["rule_id"], v["message"]) for v in viols], False
    regs, b_viols = [], _clean_viols(base.get("violations"))
    cc = Counter(str(v.get("rule_id") or "") for v in viols)
    bc = Counter(str(v.get("rule_id") or "") for v in b_viols)
    ps = (
        "lines:CS-MAX-LINES bytes:CS-MAX-BYTES max_cogc:CS-MAX-COGC max_cc:CS-MAX-CC "
        "max_nesting:CS-MAX-NESTING max_params:CS-MAX-PARAMS golfing_count:QD-INDENT-GOLFING"
    )
    for m, rid in (p.split(":") for p in ps.split()):
        if cc.get(rid, 0) > 0 and (cv := _safe_int(rep.get(m, 0))) > (
            bv := _safe_int(base.get(m, 0))
        ):
            regs.append(
                _reg(
                    rel,
                    "metric_regression",
                    rid,
                    f"{m} {bv}->{cv}.",
                    metric=m,
                    baseline=bv,
                    current=cv,
                )
            )
    for rid, cn in sorted(cc.items()):
        if cn > (bn := bc.get(rid, 0)):
            regs.append(
                _reg(
                    rel,
                    "violation_count_regression",
                    rid,
                    f"{rid} {bn}->{cn}.",
                    baseline=bn,
                    current=cn,
                )
            )
    regs.extend(_ratchet_syms(rel, viols, b_viols))
    return regs, not regs


def evaluate_baseline_ratchet(reports: Any, baseline: Any, *, policy: Any = None) -> _D:
    reps = [reports] if isinstance(reports, Mapping) else list(reports)
    raw_bf = baseline.get("files") if isinstance(baseline, Mapping) else None
    bf = raw_bf if isinstance(raw_bf, Mapping) else {}
    fold = os.name == "nt"
    bmap = {
        STAGING_PREFIX_RE.sub("", normalize_rel_path(k)).lower()
        if fold
        else STAGING_PREFIX_RE.sub("", normalize_rel_path(k)): v
        for k, v in bf.items()
    }
    regs, gf = [], []
    for rep in reps:
        rel = STAGING_PREFIX_RE.sub("", normalize_rel_path(str(rep["file_path"])))
        f_regs, is_gf = _ratchet_file(
            {**rep, "file_path": rel}, bmap.get(rel.lower() if fold else rel)
        )
        regs.extend(f_regs)
        if is_gf:
            gf.append(rel)
    out: _D = {"ok": not regs, "checked_files": len(reps), "regressions": regs}
    return {**out, "grandfathered_files": sorted(gf)}


def _emit(payload: _M, out_path: str | None, show: bool, rc: int = 0) -> int:
    text = json.dumps(payload, indent=2) + "\n"
    if out_path:
        (p := Path(out_path)).parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")
    if show or not out_path:
        sys.stdout.write(text)
    return rc


def _run_single(a: argparse.Namespace, root: Path, pol: _M) -> int:
    t = Path(a.single_file)
    if not t.is_file():
        return _emit({"ok": False, "error": f"File not found: {t}"}, a.output, True, 1)
    rp = t.resolve()
    rel = rp.relative_to(root).as_posix() if rp.is_relative_to(root) else normalize_rel_path(t)
    raw = t.read_bytes()
    rep = evaluate_file_shape(rel, raw.decode("utf-8-sig"), policy=pol, profile=a.profile)
    rep["bytes"] = len(raw)
    if not a.baseline:
        return _emit(rep, a.output, True, int(not rep["ok"]))
    rat = evaluate_baseline_ratchet(rep, _read_json(Path(a.baseline)) or {}, policy=pol)
    out: _D = {"report": rep, "ratchet": rat, "ok": rat["ok"]}
    return _emit(out, a.output, True, int(not out["ok"]))


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="NK-CodeShape-v3.1 AST checker & ratchet CLI.")
    for f in "--single-file --root --policy --baseline --output --profile".split():
        ap.add_argument(f, type=str, default="control-plane" if f == "--profile" else None)
    for f in "--check --generate-baseline --json".split():
        ap.add_argument(f, action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve() if a.root else _root_and_lane(__file__)[0]
    pol = load_code_shape_policy(policy_path=a.policy, workspace_root=root)
    if a.generate_baseline:
        return _emit(generate_baseline(root, policy=pol, profile=a.profile), a.output, a.json)
    if a.single_file:
        return _run_single(a, root, pol)
    if a.check:
        bp = Path(a.baseline) if a.baseline else (root / "nk_tracking/arch_baseline.json")
        reps = _iter_repo(root, ("scripts", "tests"), pol, a.profile)
        rat = evaluate_baseline_ratchet(reps, _read_json(bp) or {}, policy=pol)
        return _emit(rat, a.output, True, int(not rat["ok"]))
    ap.print_help()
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
