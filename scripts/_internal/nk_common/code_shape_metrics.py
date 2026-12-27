# [ROLE] Pure-stdlib AST complexity, SLOC, declarative, golfing, and hygiene metrics.
"""Leaf AST metric calculators for NK-CodeShape-v3.1 (`-I -S` safe, zero third-party deps)."""

from __future__ import annotations

import ast
import io
import re
import tokenize as tk
from pathlib import Path
from typing import Any, Mapping, Sequence

_D, _L, _P = dict[str, Any], list[dict[str, Any]], str | Path
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_CC_B = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith)
_CC_ALL = (*_CC_B, ast.IfExp, ast.Assert)
_X_ST = tuple(t for n in ("TryStar", "match_case") if (t := getattr(ast, n, None)))
_SUITE_T = (*_CC_B, ast.Try, *_SCOPES, *_X_ST)
_TRIVIA = {tk.COMMENT, tk.NL, tk.NEWLINE, tk.INDENT, tk.DEDENT, tk.ENCODING, tk.ENDMARKER}
_ROLE_RE = re.compile(r"^#\s*\[ROLE\]:?\s+\S")
STAGING_PREFIX_RE = re.compile(r"^(?:.*/)?\.staging/(?:lanes/[^/]+/)?", re.IGNORECASE)
_IO_S = (
    "subprocess socket http urllib requests httpx aiohttp shutil sqlite3 psycopg psycopg2 pymongo "
    "redis smtplib ftplib paramiko tempfile webbrowser multiprocessing ctypes importlib|open print "
    "input exec eval compile __import__|open read_text write_text read_bytes write_bytes unlink "
    "rmdir mkdir makedirs popen system check_output check_call urlopen connect sendall recv "
    "execute executemany commit touch chmod chown rename replace iterdir glob rglob stat lstat "
    "symlink_to hardlink_to import_module|os subprocess shutil requests httpx urllib socket "
    "sqlite3 io sys importlib ctypes|run Popen call remove rename replace listdir scandir walk "
    "stat get post put delete patch request system popen unlink mkdir makedirs rmdir import_module"
)
_IO_M, _IO_B, _IO_A, _IO_R, _IO_RM = (set(x.split()) for x in _IO_S.split("|"))
_IO_FN = _IO_B | _IO_A | _IO_RM


def normalize_rel_path(p: _P) -> str:
    return re.sub(r"^(?:\./)+", "", str(p or "").strip().replace("\\", "/"))


def merge_policy_dicts(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = dict(base)
    for key, val in override.items():
        nested = isinstance(val, Mapping) and isinstance(out.get(key), dict)
        out[key] = merge_policy_dicts(out[key], val) if nested else val
    return out


def validate_safe_rel_path(
    root: Path, raw: Any, has_reparse_fn: Any, *, want_dir: bool = False
) -> Path | None:
    clean = raw.strip().replace("\\", "/") if isinstance(raw, str) else ""
    parts = list(filter(None, clean.split("/")))
    bad = not parts or clean[0] == "/" or (not want_dir and clean[-1] == "/")
    if bad or set(":\x00").intersection(clean) or {".", ".."}.intersection(parts):
        return None
    cand = root.joinpath(*parts)
    try:
        hit = not has_reparse_fn(cand, root) and (cand.is_dir() if want_dir else cand.is_file())
        return cand if hit and cand.resolve().is_relative_to(root.resolve()) else None
    except OSError:
        return None


def is_test_path(p: str) -> bool:
    fn = ps[-1] if (ps := [x.lower() for x in normalize_rel_path(p).split("/") if x]) else ""
    return "tests" in ps or fn.startswith("test_") or fn.endswith("_test.py")


def make_violation(
    rid: str, p: str, msg: str, ln: Any = None, sym: Any = None, sev: str = "MEDIUM"
) -> _D:
    d: _D = {"rule_id": rid, "file_path": p, "symbol_name": sym, "line_number": ln}
    return {**d, "severity": sev, "message": msg}


class _Flow:
    def __init__(self, fn: str = "") -> None:
        self.fn = fn

    def blk(self, ss: Sequence[ast.stmt], n: int) -> int:
        return sum(self.stmt(s, n) for s in ss)

    def ifs(self, st: ast.If) -> list[tuple[ast.expr | None, Sequence[ast.stmt]]]:
        out: list[tuple[ast.expr | None, Sequence[ast.stmt]]] = [(st.test, st.body)]
        while st.orelse and len(st.orelse) == 1 and isinstance(st.orelse[0], ast.If):
            st = st.orelse[0]
            out.append((st.test, st.body))
        return [*out, (None, st.orelse)] if st.orelse else out

    def bops(self, e: ast.AST, ops: list[type], lfs: list[ast.AST]) -> None:
        if not isinstance(e, ast.BoolOp):
            lfs.append(e)
            return
        for i, v in enumerate(e.values):
            if i:
                ops.append(type(e.op))
            self.bops(v, ops, lfs)

    def expr(self, nd: ast.AST, n: int) -> int:
        if isinstance(nd, ast.BoolOp):
            ops, lfs = [], []
            self.bops(nd, ops, lfs)
            sw = sum(i == 0 or op is not ops[i - 1] for i, op in enumerate(ops))
            return sw + sum(self.expr(lf, n) for lf in lfs)
        if isinstance(nd, ast.IfExp):
            bc = self.expr(nd.body, n + 1) + self.expr(nd.orelse, n + 1)
            return 1 + n + self.expr(nd.test, n) + bc
        if isinstance(nd, ast.Lambda):
            return self.expr(nd.body, n + 1)
        rec = 0
        if isinstance(nd, ast.Call) and self.fn:
            f, ow = nd.func, getattr(getattr(nd.func, "value", None), "id", "")
            is_m = getattr(f, "attr", "") == self.fn and ow in ("self", "cls")
            rec = int(getattr(f, "id", "") == self.fn or is_m)
        return rec + sum(self.expr(c, n) for c in ast.iter_child_nodes(nd))

    def if_st(self, st: ast.If, n: int) -> int:
        tot = 0
        for i, (t, b) in enumerate(self.ifs(st)):
            tot += (0 if i else n) + 1 + (self.expr(t, n) if t else 0) + self.blk(b, n + 1)
        return tot

    def tm(self, st: ast.AST, n: int) -> int:
        g = getattr
        if type(st).__name__ == "Match":
            sc = 1 + n + self.expr(g(st, "subject"), n)
            for c in g(st, "cases", ()):
                gd = g(c, "guard", None)
                sc += (self.expr(gd, n + 1) if gd else 0) + self.blk(c.body, n + 1)
            return sc
        hs = sum(1 + n + self.blk(h.body, n + 1) for h in g(st, "handlers", ()))
        oe, fb = g(st, "orelse", ()), g(st, "finalbody", ())
        el = (1 + self.blk(oe, n + 1)) if oe else 0
        return self.blk(g(st, "body", ()), n) + hs + el + self.blk(fb, n)

    def stmt(self, st: ast.stmt, n: int) -> int:
        sn, res = type(st).__name__, 0
        if isinstance(st, ast.If):
            res = self.if_st(st, n)
        elif isinstance(st, (ast.For, ast.AsyncFor, ast.While)):
            hdr = st.test if isinstance(st, ast.While) else st.iter
            el = (1 + self.blk(st.orelse, n + 1)) if st.orelse else 0
            res = 1 + n + self.expr(hdr, n) + self.blk(st.body, n + 1) + el
        elif sn in ("Try", "TryStar", "Match"):
            res = self.tm(st, n)
        elif isinstance(st, (ast.With, ast.AsyncWith)):
            res = sum(self.expr(it.context_expr, n) for it in st.items) + self.blk(st.body, n)
        elif isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
            res = _Flow(st.name).blk(st.body, n + 1)
        elif not isinstance(st, ast.ClassDef):
            res = sum(self.expr(c, n) for c in ast.iter_child_nodes(st))
        return res

    def tm_subs(self, st: ast.stmt, sn: str) -> list[Sequence[ast.stmt]]:
        g = getattr
        if sn == "Match":
            return [c.body for c in g(st, "cases", ())]
        hs = [h.body for h in g(st, "handlers", ())]
        return [g(st, "body", ()), *hs, g(st, "orelse", ()), g(st, "finalbody", ())]

    def nest(self, stmts: Sequence[ast.stmt], d: int) -> int:
        best, g = d, getattr
        for st in stmts:
            if isinstance(st, _SCOPES):
                continue
            if isinstance(st, ast.If):
                best = max(best, d + 1, *(self.nest(b, d + 1) for _, b in self.ifs(st)))
            elif isinstance(st, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)):
                best = max(
                    best, d + 1, self.nest(st.body, d + 1), self.nest(g(st, "orelse", ()), d + 1)
                )
            elif (sn := type(st).__name__) in ("Try", "TryStar", "Match"):
                best = max(best, d + 1, *(self.nest(b, d + 1) for b in self.tm_subs(st, sn) if b))
        return best


def compute_cognitive_complexity(fn_node: ast.AST) -> int:
    return _Flow(getattr(fn_node, "name", "")).blk(getattr(fn_node, "body", ()), 0)


def compute_cyclomatic_complexity(fn_node: ast.AST) -> int:
    cc, st, g = 1, list(getattr(fn_node, "body", ())), getattr
    while st:
        if isinstance(nd := st.pop(), _SCOPES):
            continue
        p = g(nd, "pattern", None)
        wild = g(nd, "guard", None) is None and type(p).__name__ == "MatchAs"
        wild = wild and g(p, "pattern", None) is None and g(p, "name", None) is None
        if isinstance(nd, _CC_ALL) or (type(nd).__name__ == "match_case" and not wild):
            cc += 1
        elif isinstance(nd, ast.BoolOp):
            cc += max(0, len(nd.values) - 1)
        elif isinstance(nd, ast.comprehension):
            cc += 1 + len(nd.ifs)
        st.extend(ast.iter_child_nodes(nd))
    return cc


def compute_max_nesting(fn_node: ast.AST) -> int:
    return _Flow().nest(getattr(fn_node, "body", ()), 0)


def count_function_params(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    a = fn_node.args
    pos = [*a.posonlyargs, *a.args]
    n = len(pos) - int(bool(pos) and pos[0].arg in ("self", "cls"))
    return n + len(a.kwonlyargs) + int(a.vararg is not None) + int(a.kwarg is not None)


def _is_guard(nd: ast.AST, allow_f: bool) -> bool:
    t = nd.test if isinstance(nd, ast.If) else None
    is_f = allow_f and isinstance(t, ast.Constant) and t.value is False
    return getattr(t, "id", getattr(t, "attr", "")) == "TYPE_CHECKING" or is_f


def _active_nodes(tree: ast.AST, allow_f: bool) -> list[ast.AST]:
    act, stack = [], list(getattr(tree, "body", ()))
    while stack:
        if _is_guard(nd := stack.pop(), allow_f):
            stack.extend(getattr(nd, "orelse", ()))
            continue
        act.append(nd)
        stack.extend(ast.iter_child_nodes(nd))
    return act


def _tok_lines(source: str, excl_ml: bool) -> tuple[set[int], set[int]]:
    code_l, ml_l = set(), set()
    try:
        for tok in tk.generate_tokens(io.StringIO(source).readline):
            if tok.type == tk.STRING and excl_ml and tok.start[0] != tok.end[0]:
                ml_l.update(range(tok.start[0], tok.end[0] + 1))
            elif tok.type not in _TRIVIA:
                code_l.update(range(tok.start[0], tok.end[0] + 1))
    except (tk.TokenError, IndentationError):
        ls = source.splitlines()
        code_l = {i for i, s in enumerate(ls, 1) if s.strip() and not s.lstrip().startswith("#")}
    return code_l, ml_l


def compute_sloc_fmt(source: str, *, allow_if_false_mirrors: bool = True) -> int:
    if not source.strip():
        return 0
    excl: set[int] = set()
    try:
        for nd in ast.walk(ast.parse(source)):
            b = getattr(nd, "body", ())
            if isinstance(nd, (ast.Module, *_SCOPES)) and b and isinstance(b[0], ast.Expr):
                if isinstance(getattr(b[0].value, "value", None), str):
                    excl.update(range(b[0].lineno, (b[0].end_lineno or b[0].lineno) + 1))
            elif isinstance(nd, ast.If) and b and _is_guard(nd, allow_if_false_mirrors):
                excl.update(range(nd.lineno, (b[-1].end_lineno or b[-1].lineno) + 1))
    except SyntaxError:
        pass
    return len(_tok_lines(source, False)[0] - excl)


def compute_bytes_per_loc(
    source: str,
    *,
    exclude_role_header: bool = True,
    exclude_multiline_strings: bool = True,
    allow_if_false_mirrors: bool = True,
) -> tuple[float, int]:
    if not (sloc := compute_sloc_fmt(source, allow_if_false_mirrors=allow_if_false_mirrors)):
        return 0.0, 0
    ls, (code_l, skip) = source.splitlines(), _tok_lines(source, exclude_multiline_strings)
    if exclude_role_header:
        skip.update(i for i, s in enumerate(ls[:3], 1) if _ROLE_RE.match(s.strip()))
    e = [ln for ln in code_l - skip if 1 <= ln <= len(ls)]
    return (round(sum(len(ls[i - 1].encode()) for i in e) / len(e), 2) if e else 0.0), sloc


def _imp_io(nd: ast.Import, mod_al: set[str]) -> bool:
    for a in nd.names:
        if (top := a.name.split(".", 1)[0]) in _IO_M:
            return True
        if top in _IO_R:
            mod_al.add(a.asname or top)
    return False


def _from_io(nd: ast.ImportFrom, fn_al: set[str]) -> bool:
    if not nd.module or (top := nd.module.split(".", 1)[0]) not in (_IO_M | _IO_R):
        return False
    if top in _IO_M or any(a.name == "*" or a.name in _IO_FN for a in nd.names):
        return True
    fn_al.update(a.asname or a.name for a in nd.names)
    return False


def _collect_io_aliases(nodes: Sequence[ast.AST]) -> tuple[set[str], set[str], bool]:
    mod_al, fn_al = set(_IO_R), set(_IO_B)
    for nd in nodes:
        if isinstance(nd, ast.Import) and _imp_io(nd, mod_al):
            return mod_al, fn_al, True
        if isinstance(nd, ast.ImportFrom) and _from_io(nd, fn_al):
            return mod_al, fn_al, True
    return mod_al, fn_al, False


def _is_io_call(nd: ast.AST, mod_al: set[str], fn_al: set[str]) -> bool:
    fn = nd.func if isinstance(nd, ast.Call) else None
    if isinstance(fn, ast.Name):
        return fn.id in fn_al
    return isinstance(fn, ast.Attribute) and (
        fn.attr in _IO_A or (getattr(fn.value, "id", "") in mod_al and fn.attr in _IO_RM)
    )


def _has_non_fn_loop(tree: ast.AST) -> bool:
    st = list(getattr(tree, "body", ()))
    while st:
        if isinstance(nd := st.pop(), (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(nd, (ast.For, ast.AsyncFor, ast.While)):
            return True
        st.extend(ast.iter_child_nodes(nd))
    return False


def is_ast_declarative(tree: ast.AST, *, max_cc: int = 3, zero_io: bool = True) -> bool:
    if _has_non_fn_loop(tree) or compute_cyclomatic_complexity(tree) > max_cc:
        return False
    fns = (n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
    if any(compute_cyclomatic_complexity(fn) > max_cc for fn in fns):
        return False
    if not zero_io:
        return True
    act = _active_nodes(tree, False)
    mod_al, fn_al, bad_imp = _collect_io_aliases(act)
    return not bad_imp and not any(_is_io_call(n, mod_al, fn_al) for n in act)


class _Golf:
    def __init__(self, target: str) -> None:
        self.tgt, self.seen, self.out = target, set(), []

    def add(self, ln: int, tag: str, msg: str) -> None:
        if (ln, tag) not in self.seen:
            self.seen.add((ln, tag))
            self.out.append(make_violation("QD-INDENT-GOLFING", self.tgt, msg, ln))

    def scan_toks(self, toks: Sequence[Any]) -> None:
        stop = (tk.NEWLINE, tk.NL, tk.ENDMARKER)
        for i, tok in enumerate(toks):
            ln = tok.start[0]
            if tok.type == tk.INDENT:
                if "\t" in tok.string:
                    self.add(ln, "tab", "Tab indentation is forbidden.")
                if (w := len(tok.string.replace("\t", "    "))) % 4:
                    self.add(ln, "indent", f"Non-PEP8 indent ({w} spaces).")
            elif tok.type == tk.OP and tok.string == ";":
                rest = (t for t in toks[i + 1 :] if t.start[0] == ln and t.type not in stop)
                if any(t.type not in _TRIVIA for t in rest):
                    self.add(ln, "semi", "Multiple statements packed with ';'.")

    def scan_alt(self, nd: ast.AST, ls: Sequence[str]) -> None:
        for attr, kw in (("orelse", "else:"), ("finalbody", "finally:")):
            sub = getattr(nd, attr, None)
            if not isinstance(sub, list) or not sub:
                continue
            is_el = attr == "orelse" and isinstance(nd, ast.If) and len(sub) == 1
            if is_el and isinstance(sub[0], ast.If):
                continue
            sln = int(getattr(sub[0], "lineno", 0) or 0)
            if 1 <= sln <= len(ls) and ls[sln - 1].lstrip().startswith(kw):
                self.add(sln, "suite", f"Single-line '{kw}' suite.")

    def run(self, code: str) -> _L:
        try:
            self.scan_toks(list(tk.generate_tokens(io.StringIO(code).readline)))
            tree = ast.parse(code, filename=self.tgt)
        except (tk.TokenError, IndentationError, SyntaxError) as exc:
            if isinstance(exc, (tk.TokenError, IndentationError)):
                self.add(int(getattr(exc, "lineno", 1) or 1), "tok", f"Token/indent error: {exc}")
            return self.out
        ls = code.splitlines()
        for nd in ast.walk(tree):
            if isinstance(nd, _SUITE_T) and isinstance(b := getattr(nd, "body", None), list) and b:
                ln = int(
                    getattr(nd, "lineno", 0)
                    or getattr(getattr(nd, "pattern", None), "lineno", 0)
                    or 0
                )
                if ln and getattr(b[0], "lineno", 0) == ln:
                    self.add(ln, "suite", f"Single-line {type(nd).__name__}.")
            self.scan_alt(nd, ls)
        return self.out


def check_indent_golfing_shape(code: str, target_file: str = "<target>") -> _L:
    return _Golf(target_file).run(code)


def inspect_module_hygiene(source: str, tree: ast.AST) -> dict[str, bool]:
    role = any(_ROLE_RE.match(ln.strip()) for ln in source.splitlines()[:3])
    doc = bool((ast.get_docstring(tree) or "").strip())
    has_all = any(
        (isinstance(s, ast.Assign) and any(getattr(t, "id", "") == "__all__" for t in s.targets))
        or (isinstance(s, ast.AnnAssign) and getattr(s.target, "id", "") == "__all__")
        for s in getattr(tree, "body", ())
    )
    return {"has_role_header": role, "has_docstring": doc, "has_dunder_all": has_all}


class _Priv:
    def __init__(self, path: str, allow_f: bool) -> None:
        self.path, self.allow_f = path, allow_f
        self.cur = "" if is_test_path(path) else self.logical_pkg(path)

    def logical_pkg(self, path: str) -> str:
        ps = [
            p
            for p in STAGING_PREFIX_RE.sub("", normalize_rel_path(path)).split("/")
            if p and p != "."
        ]
        low = [p.lower() for p in ps]
        if "scripts" in low:
            aft = ps[len(low) - low[::-1].index("scripts") :]
            if len(aft) > 1 and aft[0] == "_internal":
                return f"_internal.{aft[1]}"
            if len(aft) == 1 and aft[0].endswith(".py"):
                return f"_internal.{Path(aft[0]).stem}"
            return aft[0] if aft else ""
        st = int(bool(ps) and low[0] == "src")
        return ps[st] if len(ps) - st >= 2 else ""

    def pkg_of(self, mod: str) -> str:
        s = [p for p in mod.split(".") if p]
        return f"_internal.{s[1]}" if len(s) > 1 and s[0] == "_internal" else (s[0] if s else "")

    def is_priv(self, nm: str) -> bool:
        return bool(nm) and nm[0] == "_" and nm != "_" and not (nm[:2] == "__" == nm[-2:])

    def imp(self, nd: ast.Import, foreign: dict[str, str]) -> None:
        for a in nd.names:
            if (t := self.pkg_of(a.name)) and t != self.cur:
                foreign[a.asname or a.name.split(".", 1)[0]] = t

    def frm(self, nd: ast.ImportFrom, out: _L) -> None:
        if nd.level or not nd.module or not (t := self.pkg_of(nd.module)) or t == self.cur:
            return
        for a in nd.names:
            if self.is_priv(a.name):
                msg = f"Cross-pkg '{nd.module}.{a.name}'."
                out.append(
                    make_violation(
                        "CS-CROSS-PKG-PRIVATE", self.path, msg, nd.lineno, a.name, "HIGH"
                    )
                )

    def scan(self, tree: ast.AST) -> _L:
        if not self.cur:
            return []
        act, foreign, viols = _active_nodes(tree, self.allow_f), {}, []
        for nd in act:
            if isinstance(nd, ast.Import):
                self.imp(nd, foreign)
            elif isinstance(nd, ast.ImportFrom):
                self.frm(nd, viols)
        for nd in act:
            ow = getattr(nd.value, "id", "") if isinstance(nd, ast.Attribute) else ""
            if ow in foreign and self.is_priv(nd.attr):
                msg = f"Cross-pkg attr '{ow}.{nd.attr}' ({foreign[ow]})."
                viols.append(
                    make_violation(
                        "CS-CROSS-PKG-PRIVATE", self.path, msg, nd.lineno, nd.attr, "HIGH"
                    )
                )
        return viols


def find_cross_package_private_access(
    tree: ast.AST, file_path: str, *, allow_if_false_mirrors: bool = True
) -> _L:
    return _Priv(file_path, allow_if_false_mirrors).scan(tree)


__all__ = [
    "STAGING_PREFIX_RE",
    "check_indent_golfing_shape",
    "compute_bytes_per_loc",
    "compute_cognitive_complexity",
    "compute_cyclomatic_complexity",
    "compute_max_nesting",
    "compute_sloc_fmt",
    "count_function_params",
    "find_cross_package_private_access",
    "inspect_module_hygiene",
    "is_ast_declarative",
    "is_test_path",
    "make_violation",
    "merge_policy_dicts",
    "normalize_rel_path",
    "validate_safe_rel_path",
]
