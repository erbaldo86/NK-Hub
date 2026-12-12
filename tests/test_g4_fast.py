# -*- coding: utf-8 -*-
"""Suite Fast Grid-G4 consolidata (C-041..C-049, C-086, C-087) per AST Guard, DAST & Kernel Gate."""

from __future__ import annotations

import ast
import asyncio
import ctypes
import json
import os
import stat
import subprocess
import sys
import types
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

try:
    from conftest import WORKSPACE_ROOT, load_nk_script_module
except ImportError:
    from tests.conftest import WORKSPACE_ROOT, load_nk_script_module

import _internal.ast_guard_validator as agv_models  # noqa: E402
from _internal.ast_guard_validator import (  # noqa: E402
    cli_helpers as agv_cli,
    quality_diff_rules as qd_rules,
    sast_call_checks as sast_cc,
    sast_checker as sast_mod,
    sast_expr_eval as sast_eval,
    scope_checker as sc_chk,
    signature_collector as sig_col_mod,
    validator as agv_val,
)
import _internal.dast_sandbox_runner as dast_pkg  # noqa: E402
from _internal.dast_sandbox_runner import (  # noqa: E402
    e2e_and_audit as dast_ea,
    e2e_pytest_helpers as dast_ep,
    holdout_verify as dast_hv,
    sandbox_fs as dast_sfs,
    staging_overlay as dast_so,
    win32_job as dast_wj,
)

pytestmark = [pytest.mark.fast, pytest.mark.grid_g4]


def _eval_ast_expr(expr: str) -> ast.AST:
    return ast.parse(expr, mode="eval").body


def _scan_scope(code: str) -> str:
    chk = sc_chk.ScopeIntegrityChecker(global_names=set())
    chk.visit(ast.parse(code))
    return "\n".join(v.message for v in chk.violations)


def _scan_sast(code: str, target_file: str = "<target>") -> List[str]:
    chk = sast_mod.SASTConstructChecker(target_file=target_file)
    chk.visit(ast.parse(code))
    return [v.symbol_name or "" for v in chk.violations]


def _fake_toolhelp_k32(rows: List[Tuple[int, int]], closed: List[int]) -> Any:
    idx = [0]

    def _fill(pe_ptr: Any, row: Tuple[int, int]) -> int:
        pe_ref = ctypes.cast(pe_ptr, ctypes.POINTER(dast_pkg.PROCESSENTRY32)).contents
        pe_ref.th32ProcessID, pe_ref.th32ParentProcessID = row
        return 1

    def _first(_snap: Any, pe_ptr: Any) -> int:
        if not rows:
            return 0
        idx[0] = 1
        return _fill(pe_ptr, rows[0])

    def _next(_snap: Any, pe_ptr: Any) -> int:
        if idx[0] >= len(rows):
            return 0
        cur = rows[idx[0]]
        idx[0] += 1
        return _fill(pe_ptr, cur)

    return types.SimpleNamespace(
        CreateToolhelp32Snapshot=lambda *_a: 123,
        Process32First=_first,
        Process32Next=_next,
        CloseHandle=lambda h: closed.append(int(h.value or 0)) or 1,
    )


def _run_c041_signature_and_validator() -> Dict[str, Any]:
    pre_ok = "from typing import List, Optional\ndef api(x: Optional[List[int]], /, y: int = 1) -> str | None:\n    return None\n"
    post_ok = "from typing import Union\ndef api(x: list[int] | None, /, y: int = 1, *, z: bool = False) -> Union[str, None]:\n    return None\n"
    rep_ok = agv_val.ASTGuardValidator.validate_code_edit(pre_ok, post_ok)

    pre_bad = "class Base:\n    pass\nclass Svc(Base):\n    async def run(self, a: int, *args, **kw) -> int:\n        return a\n"
    post_bad = "class Svc:\n    def run(self, b: str) -> str:\n        return b\n"
    rep_bad = agv_val.ASTGuardValidator.validate_code_edit(pre_bad, post_bad)
    rep_del = agv_val.ASTGuardValidator.validate_code_edit("def gone() -> int:\n    return 1\n", "x = 1\n")
    rep_syn = agv_val.ASTGuardValidator.validate_code_edit("def f(): pass", "def f(:")

    norms = [
        agv_models._normalize_type_ast_node(_eval_ast_expr(s))
        for s in (
            "Optional[int]", "typing.Union[str, None]", "typing_extensions.List[builtins.str]",
            "None | str", "List[Tuple[int, str]]", "'Optional[bytes]'", "NoneType",
        )
    ]
    ann_norms = [
        agv_models._normalize_type_annotation(s)
        for s in ("Optional[int]", "list[int]", "mod.List", "typing.List", "   ", "int", None, "bad syntax(")
    ]
    sub_norm = agv_models._normalize_subscript_type_node(_eval_ast_expr("Optional[int]"))

    pre_impl = (
        "class Base: pass\nclass Sub(Base): pass\nclass Gone: pass\n"
        "def removed(): pass\n"
        "def sig(a: int, /, b: int = 1, *args, k: int, **kw) -> int:\n    return a\n"
        "def asyn(x): return x\n"
    )
    post_impl = (
        "class Base: pass\nclass Sub: pass\n"
        "def sig(a: str, b: float) -> str:\n    return str(a)\n"
        "async def asyn(x): return x\n"
    )
    c_pre, c_post = sig_col_mod.SignatureCollector(), sig_col_mod.SignatureCollector()
    c_pre.visit(ast.parse(pre_impl))
    c_post.visit(ast.parse(post_impl))
    impl_viols: List[Any] = []
    agv_val.verify_classes_impl(c_pre.class_bases, c_post.class_bases, set(), impl_viols)
    agv_val.verify_signatures_impl(c_pre.signatures, c_post.signatures, set(), impl_viols)

    pos_v: List[Any] = []
    agv_val._check_sig_pos_args(
        "f",
        agv_models.FunctionSignatureSnapshot(name="f", is_async=False, pos_args=["a", "b"], defaults_count=1),
        agv_models.FunctionSignatureSnapshot(name="f", is_async=False, pos_args=["a", "b", "c"], defaults_count=1),
        pos_v,
    )
    def_v: List[Any] = []
    agv_val._check_sig_pos_args(
        "g",
        agv_models.FunctionSignatureSnapshot(name="g", is_async=False, pos_args=["a", "b"], defaults_count=1),
        agv_models.FunctionSignatureSnapshot(name="g", is_async=False, pos_args=["a", "b"], defaults_count=0),
        def_v,
    )
    c_p_pre, c_p_post = sig_col_mod.SignatureCollector(), sig_col_mod.SignatureCollector()
    c_p_pre.visit(ast.parse("class Base: pass\nclass _Priv(Base): pass\nclass TestA(Base): pass\nclass Allow(Base): pass\n"))
    c_p_post.visit(ast.parse("class Base: pass\nclass _Priv: pass\nclass TestA: pass\nclass Allow: pass\n"))
    cls_skip_v: List[Any] = []
    agv_val.verify_classes_impl(c_p_pre.class_bases, c_p_post.class_bases, {"Allow"}, cls_skip_v, target_file="tests/test_a.py")

    agv_val._resolve_pre_exports(None, c_pre, "scripts/a.py")
    v_str = agv_val.ASTGuardValidator("a, b")
    v_none = agv_val.ASTGuardValidator(None)
    cat_v = agv_val.ASTGuardValidator.validate_pydantic_catalog_records(
        [{"violation_type": agv_models.ViolationType.SAST_VIOLATION, "message": "ok"}], agv_models.GuardViolation
    )
    sast_tree_ok = agv_val.ASTGuardValidator.check_sast_constructs("x = 1", tree=ast.parse("x = 1"))
    sast_syn_err = agv_val.ASTGuardValidator.check_sast_constructs("def bad(:", "a.py")
    rep_pre_syn = agv_val.ASTGuardValidator.validate_code_edit("def bad(:", "def ok(): pass")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(agv_val, "atomic_write_json", lambda *_a, **_k: (False, "fail"))
        try:
            agv_val._write_json_atomic(Path("out.json"), {"k": 1})
            write_err = ""
        except OSError as exc:
            write_err = str(exc)

    pub_flags = [
        agv_val._is_public_or_protected("pub", "pub"),
        agv_val._is_public_or_protected("_priv", "_priv"),
        agv_val._is_public_or_protected("__priv", "__priv"),
        agv_val._is_public_or_protected("__init__", "C.__init__"),
        agv_val._is_public_or_protected("_priv", "_handle_write_gate"),
        agv_val._is_public_or_protected("_handle_write_gate", "m._handle_write_gate"),
    ]
    return {
        "rep_ok": rep_ok.is_valid,
        "rep_bad": (rep_bad.is_valid, {v.violation_type.value for v in rep_bad.violations}),
        "rep_del": rep_del.violations[0].violation_type.value,
        "rep_syn": (rep_syn.is_valid, rep_syn.violations[0].violation_type.value),
        "norms": norms,
        "ann_norms": ann_norms,
        "sub_norm": sub_norm,
        "impl_vtypes": {v.violation_type.value for v in impl_viols},
        "pos_v": (len(pos_v), pos_v[0].violation_type == agv_models.ViolationType.SIGNATURE_MUTATION),
        "pub_flags": pub_flags,
        "anchor_ok": "_handle_write_gate" in agv_val.PROTECTED_SECURITY_ANCHORS,
        "counterpart_none": agv_val._resolve_production_counterpart(Path("scripts/x.py"), Path(".")) is None,
        "val_edges": (
            len(def_v), cls_skip_v == [], agv_val._compute_visited_set("<target>") == set(),
            v_str.allowed_mutations == {"a", "b"}, v_none.allowed_mutations == set(),
            cat_v["valid_records"] == 1, sast_tree_ok == [],
            sast_syn_err[0].violation_type == agv_models.ViolationType.SYNTAX_ERROR,
            rep_pre_syn.is_valid is False, "fail" in write_err,
        ),
    }


def _run_c041_collector_and_reexports(tmp_path: Path) -> Dict[str, Any]:
    src_r = (
        "type AliasX[T] = list[T]\n"
        "a, (b, *c) = 1, (2, 3)\nann: int = 1\n"
        "for k, [v, z] in []:\n    pass\n"
        "async for ak in []:\n    pass\n"
        "with ctx() as w:\n    pass\n"
        "async with acm() as aw:\n    pass\n"
        "try:\n    pass\nexcept Exception as ex:\n    pass\n"
        "async def af(x: int) -> None:\n    pass\n"
        "class Outer:\n    class Inner:\n        def m(self): pass\n"
        "class Box:\n    @property\n    def x(self): return 1\n"
        "    @x.getter\n    def x(self): return 1\n"
        "    @x.setter\n    def x(self, v): pass\n"
        "    @x.deleter\n    def x(self): pass\n"
    )
    col_r = sig_col_mod.SignatureCollector()
    col_r.skip_unparse = True  # type: ignore[attr-defined]
    col_r.visit(ast.parse(src_r))

    src_p = (
        "import os, sys as s\nfrom pathlib import Path as P\n"
        "def api(a: int, /, b: str = 'x', *args: float, c: bool = True, **kw: dict) -> list[int]:\n"
        "    def inner():\n        pass\n    return [a]\n"
    )
    col_p = sig_col_mod.SignatureCollector()
    col_p.visit(ast.parse(src_p))
    sig = col_p.signatures["api"]

    match_node = ast.parse("match v:\n    case [h, *_]:\n        pass\n    case (ma | mb) as mab:\n        pass\n").body[0]
    pat_set: set[str] = set()
    sig_col_mod.extract_pattern_bindings(match_node.cases[0].pattern, pat_set)
    mw_with = sig_col_mod._record_match_or_with_bindings(ast.parse("with ctx() as mw:\n    pass\n").body[0], set())
    mw_assign = sig_col_mod._record_match_or_with_bindings(ast.parse("x = 1\n").body[0], set())

    ann_only = ast.parse("x: int\n").body[0]
    s_t, s_f, s_v = set(), set(), set()
    sig_col_mod._record_stmt_binding(ann_only, s_t, check_ann_val=True)
    sig_col_mod._record_stmt_binding(ann_only, s_f, check_ann_val=False)
    sig_col_mod._record_stmt_binding(ast.parse("y: int = 1\n").body[0], s_v, check_ann_val=True)

    src_w, dst_w = sig_col_mod.SignatureCollector(), sig_col_mod.SignatureCollector()
    src_w.visit(ast.parse("class PubC:\n    def m(self): pass\nclass _PrivC:\n    def m(self): pass\ndef pub_f(): pass\ndef _priv_f(): pass\n"))
    sig_col_mod._merge_wildcard_symbols(src_w, dst_w)

    tc_src = (
        "from typing import TYPE_CHECKING\nimport typing\n"
        "if TYPE_CHECKING:\n    from skip_a import A\nelse:\n    from keep_b import B\n"
        "if typing.TYPE_CHECKING:\n    from skip_t import T\n"
        "if not TYPE_CHECKING:\n    from keep_c import C\n"
        "try:\n    from keep_d import D\nexcept ImportError:\n    from keep_e import E\nfinally:\n    from keep_f import F\n"
    )
    tc_mods = [n.module for n in agv_models._iter_top_level_import_from(ast.parse(tc_src))]
    tc_children = (
        len(agv_models._iter_compound_children(ast.parse("if TYPE_CHECKING:\n    import a\nelse:\n    import b\n").body[0])),
        len(agv_models._iter_compound_children(ast.parse("if not TYPE_CHECKING:\n    import c\n").body[0])),
    )

    ws = tmp_path / "hub"
    (ws / ".staging" / "lanes" / "l1" / "scripts" / "pkg").mkdir(parents=True)
    (ws / "scripts" / "pkg").mkdir(parents=True)
    (ws / "scripts" / "a.py").write_text(
        "class Base:\n    pass\nclass Child(Base):\n    def m(self) -> int:\n        return 1\ndef fn(x: int) -> int:\n    return x\n",
        encoding="utf-8",
    )
    b_py = ws / "scripts" / "b.py"
    b_src = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from missing import X\nfrom a import Child as AliasC, fn\nfrom a import *\n_LAZY_EXPORT_MAP = {'Lz': ('a', 'Child')}\n"
    b_py.write_text(b_src, encoding="utf-8")
    sig_re = sig_col_mod.SignatureCollector()
    roots_b, cur_b = agv_models._resolve_local_import_roots(str(b_py))
    sig_col_mod._resolve_local_import_exports(ast.parse(b_src), sig_re, roots_b, cur_b, False, {b_py.resolve()}, {})

    lane_f = ws / ".staging" / "lanes" / "l1" / "scripts" / "pkg" / "m.py"
    lane_f.write_text("x = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / "sub").mkdir(parents=True)
    (ws / "sub").mkdir(parents=True)
    stg_m = ws / ".staging" / "m.py"
    stg_lane_m = ws / ".staging" / "lanes" / "l1" / "m.py"
    stg_sub_x = ws / ".staging" / "sub" / "x.py"
    stg_m.write_text("x = 1\n", encoding="utf-8")
    stg_lane_m.write_text("x = 1\n", encoding="utf-8")
    stg_sub_x.write_text("x = 1\n", encoding="utf-8")
    lr_lane, _ = agv_models._resolve_local_import_roots(str(lane_f))
    pr_lane, _ = agv_models._resolve_prod_import_roots(str(lane_f))
    lr_stg, _ = agv_models._resolve_local_import_roots(str(stg_m))
    lr_stg_lane, _ = agv_models._resolve_local_import_roots(str(stg_lane_m))
    pr_stg_sub, cur_stg_sub = agv_models._resolve_prod_import_roots(str(stg_sub_x))
    ws_np = tmp_path / "hub_noprod"
    (ws_np / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    np_f = ws_np / ".staging" / "lanes" / "l1" / "scripts" / "m.py"
    np_f.write_text("x = 1\n", encoding="utf-8")
    lr_np, _ = agv_models._resolve_local_import_roots(str(np_f))
    pr_np, _ = agv_models._resolve_prod_import_roots(str(np_f))
    alt_stg_f = tmp_path / "alt" / ".staging" / "scripts" / "a.py"
    alt_stg_f.parent.mkdir(parents=True)
    alt_stg_f.write_text("x = 1\n", encoding="utf-8")
    cp_fallback = agv_val._resolve_production_counterpart(alt_stg_f, ws)
    ov_pr, ov_sr = agv_cli.resolve_overlay_roots(
        types.SimpleNamespace(stage_dir=None, lane_id=None),
        tmp_path / "no_stg_root",
        [("all", False), ("", False), (str(ws / "scripts" / "a.py"), False)],
    )
    col_cyc = sig_col_mod._collect_resolved_module(lane_f, [ws / "scripts"], False, {lane_f.resolve()}, {})

    class _PlainRec:
        def __init__(self, x: int) -> None:
            if x < 0:
                raise ValueError("neg")

    res_cat = sig_col_mod.validate_pydantic_catalog_records([{"x": 1}, {"x": -1}], _PlainRec)
    res_gv = sig_col_mod.validate_pydantic_catalog_records([{"violation_type": agv_models.ViolationType.SAST_VIOLATION, "message": "ok"}, {"bad": 1}], agv_models.GuardViolation)
    return {
        "globals_ok": {"AliasX", "a", "b", "c", "ann", "k", "v", "z", "ak", "w", "aw", "ex", "af"}.issubset(col_r.defined_globals),
        "sigs_ok": {"Box.x", "Box.x[getter]", "Box.x[setter]", "Box.x[deleter]", "Inner.m", "af"}.issubset(col_r.signatures.keys()),
        "inner_base": "Outer.Inner" in col_r.class_bases,
        "sig_detail": (sig.posonly_args, sig.kwonly_with_defaults, sig.vararg, sig.kwarg, "inner" in col_p.signatures, {"os", "s", "P"}.issubset(col_p.imported_names)),
        "pat_mw": (pat_set, mw_with, mw_assign, s_t, s_f, s_v),
        "wildcard": ("PubC" in dst_w.classes, "_PrivC" not in dst_w.classes, "pub_f" in dst_w.signatures, "_priv_f" not in dst_w.signatures),
        "tc": (tc_mods, tc_children),
        "reexport": ("AliasC" in sig_re.classes, "Lz" in sig_re.classes, "fn" in sig_re.signatures),
        "roots": (agv_models._resolve_local_import_roots("<string>"), agv_models._resolve_prod_import_roots("<target>"), len(lr_lane), pr_lane == [ws / "scripts"], col_cyc.signatures == {}),
        "anc_target": (agv_models._staging_hub_from_scripts_anc(ws / ".staging" / "lanes" / "l1" / "scripts") == ws, agv_models._staging_hub_from_scripts_anc(ws / "scripts") is None, agv_models._resolve_target_path("scripts/a.py").name),
        "cat": (res_cat["valid_records"], res_cat["invalid_records"], res_gv["valid_records"]),
        "stg_roots": (
            agv_models._staging_hub_from_scripts_anc(ws / ".staging" / "scripts") == ws,
            len(lr_stg) >= 1, len(lr_stg_lane) >= 1, pr_stg_sub == [ws / "scripts"], cur_stg_sub == (ws / "sub").resolve(),
            len(lr_np) == 1, pr_np == [], cp_fallback == (ws / "scripts" / "a.py").resolve(),
            ov_pr == ws.resolve() and ov_sr == (ws / ".staging").resolve(),
        ),
    }


def _run_c042_legb_matrix() -> Dict[str, Any]:
    valid_src = (
        "G = 10\ndef outer(flag: bool) -> int:\n"
        "    items = [last := i for i in range(3)]\n    acc = last + len(items)\n"
        "    if flag:\n        tmp = 1\n    else:\n        tmp = 2\n"
        "    def inner() -> int:\n        nonlocal acc\n        acc += tmp\n        return acc + G\n"
        "    del tmp\n    tmp = 5\n    return inner() + tmp\n"
    )
    src_m = (
        "def h(val: object, items: list, obj: object, arr: list, cm: object) -> object:\n"
        "    match val:\n        case [first, *rest]:\n            res = first + len(rest)\n"
        "        case {'k': mapped} if mapped:\n            res = mapped\n"
        "        case (a | b) as picked:\n            res = picked\n"
        "        case _:\n            res = 0\n"
        "    try:\n        item = items[0]\n    except LookupError as err:\n        item = err\n"
        "    else:\n        res = item\n    finally:\n        done = True\n"
        "    obj.val += 1\n    arr[0] = res\n    ann_only: UndefFwd\n"
        "    del obj.val, arr[0], (a, [b])\n"
        "    async for it in items:\n        pass\n    else:\n        pass\n"
        "    async with cm as handle:\n        return (it, handle, done)\n"
    )
    src_c = (
        "class Box:\n    fld = 1\n    def m(self) -> int:\n        return self.fld\n"
        "def outer():\n    x = 1\n    def inner():\n        return x\n"
        "    class Local:\n        y = 2\n        def f(self):\n            return self.y + x\n"
        "    return inner() + Local().f()\n"
    )
    src_edges = (
        "import os, pkg.mod as pm\n"
        "def nl_cls():\n    acc = 1\n    class C:\n        def m(self):\n            nonlocal acc\n            acc = 2\n    return acc\n"
        "def if_t(flag):\n    if flag:\n        x = 1\n    else:\n        return 2\n    return x\n"
        "def if_t2(flag):\n    if flag:\n        return 1\n    else:\n        x = 2\n    return x\n"
        "def f_wal_g():\n    global gw\n    _ = [gw := i for i in range(2)]\n    return gw\n"
        "def f_star(items):\n    a, (b, *c) = items\n    cb = lambda y, z=a, *, k=1: y + z + k\n    return (a, b, c, cb(1))\n"
        "async def af(x: int = 1) -> int:\n    return x\n"
        "_ = (os, pm)\n"
    )
    return {
        "valid": _scan_scope(valid_src),
        "match_ok": _scan_scope("from __future__ import annotations\n" + src_m),
        "pep695_ok": _scan_scope("type MyList[T] = list[T]\n"),
        "class_ok": _scan_scope(src_c),
        "edges_ok": _scan_scope(src_edges),
        "post_del": _scan_scope("def f():\n    x = 1\n    del x\n    return x\n"),
        "unbound_local": _scan_scope("def f():\n    y = val\n    val = 1\n    return y\n"),
        "aug_plain": _scan_scope("def f():\n    cnt += 1\n"),
        "aug_del": _scan_scope("def f():\n    x = 1\n    del x\n    x += 1\n"),
        "aug_after": _scan_scope("def f():\n    x += 1\n    x = 2\n"),
        "aug_attr": _scan_scope("def f():\n    undef.x += 1\n"),
        "missing": _scan_scope("def f():\n    return missing_sym\n"),
    }


def _run_c042_scope_helpers() -> Dict[str, Any]:
    dels, tgts, pats = set(), set(), set()
    sc_chk.extract_deleted_names(_eval_ast_expr("(x, [y])"), dels)
    sc_chk.extract_target_names(_eval_ast_expr("(a, *rest)"), tgts)
    match_ast = ast.parse("match v:\n    case Point(x=px, y=py) as p:\n        pass\n    case [h, *t]:\n        pass\n    case {'k': kv, **mrest}:\n        pass\n").body[0]
    for c in match_ast.cases:  # type: ignore[attr-defined]
        sc_chk.extract_pattern_bindings(c.pattern, pats)
    loc_src = (
        "global g1\nnonlocal n1\nimport pkg.sub as ps\nfrom mod import item\n"
        "with ctx() as w:\n    pass\nvals = [wal := i for i in range(2)]\n"
        "try:\n    pass\nexcept Exception as err:\n    pass\ndef nested():\n    hide = 1\n"
        "fn_l = lambda x: x\n"
    )
    loc, shared, globs, nonlocs = set(), set(), set(), set()
    sc_chk.collect_func_local_bindings(ast.parse(loc_src).body, loc, shared, globs, nonlocs)
    src_g = (
        "def f():\n"
        "    global g_imp, g_from, g_fn, g_for, g_with, g_exc, g_ann\n"
        "    import os.path as g_imp\n"
        "    from m import sym as g_from\n"
        "    def g_fn(): pass\n"
        "    for g_for in []: pass\n"
        "    with ctx() as g_with: pass\n"
        "    try: pass\n    except Exception as g_exc: pass\n"
        "    g_ann: int = 1\n"
        "    def nested():\n        global g_skip\n        g_skip = 1\n"
    )
    g_names = sig_col_mod.collect_module_global_bindings(ast.parse(src_g))

    sc = sc_chk.ScopeIntegrityChecker(set())
    sc.scope_global_decls[0].add("g")
    sc_chk.bind_name_with_shared_decls(sc, "g")
    g_not_local = "g" not in sc.scope_all_bindings[0]
    sc_chk.push_scope_frames(sc, set(), global_decls={"g"})
    sc_chk.bind_name_with_shared_decls(sc, "g")
    sc_chk.bind_name_with_shared_decls(sc, "loc")
    shared_state = ("g" in sc.scope_stack[0], "g" in sc.scope_all_bindings[0], "loc" in sc.scope_stack[0])

    sc_if = sc_chk.ScopeIntegrityChecker(set())
    sc_if.visit(ast.parse("def f(c):\n    if c:\n        x = 1\n        return\n    else:\n        y = 2\n    return x\n"))
    sc_empty = sc_chk.ScopeIntegrityChecker(set())
    sc_empty.scope_stack.clear()
    sc_chk.visit_if_with_branch_merge(sc_empty, ast.parse("if True:\n    pass\n").body[0])

    sc_ta = sc_chk.ScopeIntegrityChecker(set())
    sc_chk.visit_type_alias_impl(sc_ta, ast.parse("type Vec[T: int] = list[T]\n").body[0])
    sc_ta_str = sc_chk.ScopeIntegrityChecker(set())
    sc_chk.visit_type_alias_impl(sc_ta_str, types.SimpleNamespace(name="StrAlias", type_params=[types.SimpleNamespace(name="TP")], value=ast.parse("int", mode="eval").body))
    sc_ann = sc_chk.ScopeIntegrityChecker({"Known"})
    ann_fn = ast.parse("def h[T](a: Known, *args: Known, **kw: Known) -> T:\n    return a\n").body[0]
    sc_chk.visit_func_annotations_impl(sc_ann, ann_fn, {"T"})  # type: ignore[arg-type]

    term_yes = sc_chk.stmts_terminate([ast.parse("if c:\n    return 1\nelse:\n    raise ValueError()\n").body[0]])
    term_no = sc_chk.stmts_terminate([ast.parse("match x:\n    case 1:\n        return 1\n    case _:\n        pass\n").body[0]])
    term_try = (
        sc_chk.stmts_terminate(ast.parse("try:\n    return 1\nexcept Exception:\n    return 2\n").body),
        sc_chk.stmts_terminate(ast.parse("try:\n    x = 1\nfinally:\n    return 3\n").body),
        sc_chk.stmts_terminate(ast.parse("try:\n    a = 1\nexcept E:\n    return 1\n").body),
        sc_chk.stmts_terminate(ast.parse("try:\n    a = 1\nexcept E:\n    return 2\nelse:\n    return 3\n").body),
    )
    return {
        "targets": tgts,
        "deleted": dels,
        "pattern": pats,
        "locals": (loc, globs, nonlocs),
        "globals_ok": {"g_imp", "g_from", "g_fn", "g_for", "g_with", "g_exc", "g_ann"}.issubset(g_names),
        "shared": (g_not_local, shared_state),
        "if_merge": ([v.symbol_name for v in sc_if.violations], sc_empty.violations == []),
        "ta_viols": sc_ta.violations == [] and {"StrAlias", "TP"}.issubset(sc_ta_str.scope_stack[0]),
        "ann_viols": len(sc_ann.violations) == 0,
        "term": (term_yes, term_no, term_try),
    }


def _run_c043_calls_and_gaming() -> Dict[str, Any]:
    cases = (
        ("from os import system as sh\nsh('id')\n", "<target>", "os.system"),
        ("import importlib\nimportlib.import_module('so'[::-1])\n", "<target>", "importlib.import_module"),
        ("import importlib\nimportlib.import_module(name='os')\n", "<target>", "importlib.import_module"),
        ("from unittest.mock import MagicMock\n", "<target>", "MagicMock"),
        ("obj.MagicMock()\n", "<target>", "obj.MagicMock"),
        ("import subprocess\nsubprocess.run(['ok'], shell=True)\n", "<target>", "subprocess.run"),
        ("import subprocess\nsubprocess.getoutput('id')\n", "<target>", "subprocess.getoutput"),
        ("import subprocess\nsubprocess.run(['id'], **kw)\n", "<target>", "subprocess.run"),
        ("import subprocess\nsubprocess.Popen(['id'], -1, None, None, None, None, None, False, True)\n", "<target>", "subprocess.Popen"),
        ("import subprocess\nsubprocess.run(['../bad'])\n", "<target>", "subprocess.run"),
        ("import subprocess\nsubprocess.run(['$env:TEMP/x'])\n", "<target>", "subprocess.run"),
        ("import yaml\nyaml.unsafe_load('a: 1')\n", "<target>", "yaml.unsafe_load"),
        ("import yaml\nyaml.load('a: 1')\n", "<target>", "yaml.load"),
        ("open(*['../x'])\n", "<target>", "open"),
        ("import ctypes\ngetattr(ctypes, 'windll')\n", "<target>", "ctypes.windll"),
        ("obj.__getattribute__('__subclasses__')\n", "<target>", "__getattribute__"),
        ("globals().get('eval')\n", "<target>", "namespace.get"),
        ("globals().pop('x')\n", "<target>", "namespace.pop"),
        ("from pathlib import Path\nPath('/a/b').joinpath('..', 'c')\n", "<target>", "Path.joinpath"),
        ("import os\nos.path.join('%TEMP%', 'x')\n", "<target>", "os.path.join"),
        ("from functools import partial\npartial(func=exec)\n", "scripts/a.py", "functools.partial"),
        ("map(eval, items)\n", "scripts/a.py", "map"),
        ("from operator import attrgetter\nattrgetter('x', '__globals__')\n", "scripts/a.py", "operator.attrgetter"),
        ("from operator import methodcaller\nmethodcaller('system')\n", "scripts/a.py", "operator.methodcaller"),
        ("import pty\npty.spawn('/bin/sh')\n", "scripts/a.py", "pty.spawn"),
        ("import asyncio\nasyncio.create_subprocess_shell('id')\n", "scripts/a.py", "asyncio.create_subprocess_shell"),
        ("import pickle\npickle.loads(b'x')\n", "scripts/a.py", "pickle.loads"),
        ("import marshal\nmarshal.loads(b'x')\n", "scripts/a.py", "marshal.loads"),
        ("import os\nos.execl('/bin/sh', 'sh')\n", "scripts/a.py", "os.execl"),
        ("import sys\nsys.modules.get('pytest')\n", "scripts/a.py", "SAST-GAMING-D01"),
        ("import sys\nsys.modules.setdefault('pytest', None)\n", "scripts/a.py", "SAST-GAMING-D01"),
        ("import inspect\ngetattr(inspect, 'currentframe')()\n", "scripts/app.py", "SAST-GAMING-D02"),
        ("import inspect\ninspect.stack()\n", "scripts/a.py", "SAST-GAMING-D02"),
        ("async def _ensure_sandbox_benchmark_fixture():\n    pass\n", "scripts/a.py", "SAST-GAMING-D03"),
        ("import subprocess\nsubprocess.run(['ok'], shell=dyn)\n", "scripts/app.py", "subprocess.run"),
        ("__import__(name='subprocess')\n", "scripts/app.py", "__import__"),
        ("__import__('os'[::-1])\n", "scripts/app.py", "__import__"),
        ("import os\ngetattr(obj=os, name='system')\n", "scripts/app.py", "getattr"),
        ("import os\ngetattr(os, name='system')\n", "scripts/app.py", "getattr"),
        ("import sys\nsys.modules.get('os')\n", "scripts/a.py", "sys.modules.get"),
        ("import sys\nx = sys.modules['pytest']\n", "scripts/a.py", "SAST-GAMING-D01"),
        ("x = d['lave'[::-1]]\n", "scripts/a.py", "eval"),
        ("x = frame.f_back\n", "scripts/a.py", "SAST-GAMING-D02"),
        ("p = 'NK_External_Projects/foo'\n", "src_app/a.py", "SAST-GAMING-D03"),
        ("from ctypes import windll\n", "scripts/a.py", "ctypes.windll"),
    )
    hits_ok = all(exp in _scan_sast(code, target_file=tf) for code, tf, exp in cases)
    clean_cases = (
        ("import ctypes, subprocess\nctypes.WinDLL('kernel32', use_last_error=True)\nsubprocess.run(['ok'], shell=False)\n", "<target>"),
        ("import yaml\nyaml.load('a: 1', Loader=yaml.SafeLoader)\n", "<target>"),
        ("import subprocess\nsubprocess.Popen(['id'], -1, None, None, None, None, None, True)\n", "<target>"),
        ("import inspect\ninspect.stack()\n", "tests/test_a.py"),
        ("import subprocess\nsubprocess.run(['ok'], shell=effective_shell)\n", "scripts/platform_runner.py"),
        ("import importlib\nimportlib.import_module('json')\n__import__('json')\ngetattr(obj)\n", "scripts/a.py"),
        ("def f(eval):\n    return eval\n", "scripts/a.py"),
    )
    clean_ok = all(_scan_sast(code, target_file=tf) == [] for code, tf in clean_cases)
    chk = sast_mod.SASTConstructChecker(target_file="scripts/a.py")
    imp_call = _eval_ast_expr("importlib.import_module('so'[::-1])")
    imp_flag = sast_cc._check_import_mod_arg(chk, imp_call, imp_call.args[0])  # type: ignore[arg-type,attr-defined]
    imp_ok_call = _eval_ast_expr("importlib.import_module('json')")
    imp_ok_flag = sast_cc._check_import_mod_arg(chk, imp_ok_call, imp_ok_call.args[0])  # type: ignore[arg-type,attr-defined]
    banned_pair = (sast_cc._is_banned_indirect_callable("os.execl"), sast_cc._is_banned_indirect_callable("safe_fn"))
    standalone_pair = (sast_mod._is_standalone_dangerous_attr("os.execv"), sast_mod._is_standalone_dangerous_attr("os.path"))
    return {"hits_ok": hits_ok, "clean_ok": clean_ok, "imp_flag": imp_flag and not imp_ok_flag, "banned_pair": banned_pair, "standalone_pair": standalone_pair}


def _run_c043_expr_eval() -> Dict[str, Any]:
    chk = sast_mod.SASTConstructChecker(target_file="scripts/a.py")
    chk._const_str_vars = {"s": "ab"}
    chk._const_truthy_vars = {"t": True}
    chk._const_falsy_vars = {"f"}
    truthy_ok = all(
        sast_eval.is_truthy_constant_expr(chk, _eval_ast_expr(e)) is True
        for e in ("not []", "not (1 == 2)", "-1", "True or False", "1 if True else 0", "bool(1)", "t", "not {}", "[1]", "{1: 2}", "~0", "+1", "True and [1]")
    )
    falsy_ok = all(
        sast_eval.is_falsy_constant_expr(chk, _eval_ast_expr(e)) is True
        for e in ("f", "{}", "1 == 2", "not True", "False and True", "0 if True else 1", "bool(0)")
    )
    str_cases = [
        (sast_eval.eval_const_str_expr(chk, _eval_ast_expr(e)), exp)
        for e, exp in (
            ("'abcd'[1:4:2]", "bd"), ("'abc'[::0]", None), ("'-'.join(['a', 'b'])", "a-b"),
            ("''.join()", None), ("''.join(reversed([1]))", None), ("''.join(reversed('lave'))", "eval"),
            ("chr(0x110000)", None), ("chr('a')", None), ("f'{42:d}'", None), ("'a' + dyn", None),
        )
    ]
    op_edges = (
        sast_eval.eval_int_or_none(_eval_ast_expr("True")),
        sast_eval.eval_const_mult_str(chk, _eval_ast_expr("s + 'c'")),
        sast_eval.eval_const_mult_str(chk, _eval_ast_expr("'a' * dyn")),
        sast_eval._eval_const_unary(chk, _eval_ast_expr("-True")),
        sast_eval._eval_const_unary(chk, _eval_ast_expr("-dyn")),
        sast_eval._eval_const_unary(chk, _eval_ast_expr("~True")),
        sast_eval._eval_const_unary(chk, _eval_ast_expr("not 0")),
        sast_eval._eval_const_unary(chk, _eval_ast_expr("+5")),
        sast_eval._eval_const_unary(chk, _eval_ast_expr("~2")),
        sast_eval._eval_const_container(chk, _eval_ast_expr("{1, 2}")),
        sast_eval._eval_const_container(chk, _eval_ast_expr("(1, dyn)")),
        sast_eval._eval_const_container(chk, _eval_ast_expr("{[1]}")),
        sast_eval._eval_const_binop(chk, _eval_ast_expr("'a' + 'b'")),
        sast_eval._eval_const_binop(chk, _eval_ast_expr("5 - 2")),
        sast_eval._eval_const_binop(chk, _eval_ast_expr("4 / 2")),
        sast_eval._eval_const_operand(chk, _eval_ast_expr("s")),
        sast_eval._eval_const_operand(chk, _eval_ast_expr("t")),
        sast_eval._eval_const_operand(chk, _eval_ast_expr("f")),
        sast_eval._eval_const_operand(chk, _eval_ast_expr("unknown_v")),
        sast_eval._eval_const_operand(chk, _eval_ast_expr("[1, 2]")),
    )
    chk.visit(ast.parse("import sys\nobj.__dict__['safe_key']\n"))
    clean_dict = chk.violations == []
    chk.visit(ast.parse("builtins.__dict__['safe_key']\n"))
    bad_dict = len(chk.violations) == 1
    return {
        "int_mult": (
            sast_eval.eval_int_or_none(_eval_ast_expr("-3")),
            sast_eval.eval_const_mult_str(chk, _eval_ast_expr("s * 2")),
            sast_eval.eval_const_mult_str(chk, _eval_ast_expr("s * 5000")),
            [sast_eval.eval_const_mult_str(chk, _eval_ast_expr(e)) for e in ("'ab' * 1", "'ab' * 0", "'ab' * -1")],
        ),
        "collapse": (
            sast_eval.collapse_partial_str_chunks(chk, _eval_ast_expr('f"a{dyn1}" + f"{dyn2}b"')),
            sast_eval.collapse_partial_str_chunks(chk, _eval_ast_expr("(dyn + 'a') + ('b' + dyn2)")),
        ),
        "truthy_falsy": (truthy_ok, falsy_ok, [sast_eval._is_truthy_unary(chk, _eval_ast_expr(e)) for e in ("-x", "~-1", "not []")]),
        "cmp": (sast_eval.eval_const_compare(chk, _eval_ast_expr("1 < 2 >= 2")), sast_eval.eval_const_compare(chk, _eval_ast_expr("1 < 'a'"))),
        "str_cases_ok": all(got == exp for got, exp in str_cases),
        "op_edges": op_edges == ((False, None), None, None, (True, -1), (False, None), (False, None), (True, True), (True, 5), (True, -3), (True, {1, 2}), (False, None), (False, None), (True, "ab"), (True, 3), (False, None), (True, "ab"), (True, True), (True, False), (False, None), (True, [1, 2])),
        "trav_env": (
            sast_eval.has_traversal_in_node(chk, _eval_ast_expr('f"{dyn}/.."')),
            sast_eval.has_traversal_in_node(chk, _eval_ast_expr("dyn + '..\\\\x'")),
            sast_eval.has_traversal_in_node(chk, _eval_ast_expr("'safe'")),
            sast_eval.find_literal_env_token_in_node(chk, _eval_ast_expr('f"{dyn}/$env:TMP"')),
            sast_eval.find_literal_env_token_in_node(chk, _eval_ast_expr("dyn")),
        ),
        "ns_grant": (
            sast_eval.has_reverse_slice_expr(chk, _eval_ast_expr("x[::-1]")),
            sast_eval.has_reverse_slice_expr(chk, _eval_ast_expr("x[1:2]")),
            sast_mod.is_namespace_expr(chk, _eval_ast_expr("locals()")),
            sast_mod.is_namespace_expr(chk, _eval_ast_expr("getattr(obj)")),
            sast_mod._is_namespace_call(chk, _eval_ast_expr("sys.modules.get('os')")),
            sast_mod._is_namespace_call(chk, _eval_ast_expr("sys.modules.get('json')")),
            sast_mod.is_grant_or_snapshot_expr(chk, _eval_ast_expr("self.snapshot_list")),
            clean_dict,
            bad_dict,
            sast_eval.has_reverse_slice_expr(chk, _eval_ast_expr("reversed('ab')")),
            sast_mod.is_namespace_expr(chk, _eval_ast_expr("getattr(m, '__builtins__')")),
            sast_mod.is_namespace_expr(chk, _eval_ast_expr("d['__builtins__']")),
        ),
    }


def _run_c043_taint_sql() -> Dict[str, Any]:
    chk = sast_mod.SASTConstructChecker(target_file="src_app/db.py")
    sql_kinds = (
        sast_eval.detect_sql_injection_kind(chk, _eval_ast_expr('"SELECT * FROM u WHERE id=%s" % uid')),
        sast_eval.detect_sql_injection_kind(chk, _eval_ast_expr('"DELETE FROM u WHERE id={}".format(uid)')),
        sast_eval.detect_sql_injection_kind(chk, _eval_ast_expr('"UPDATE u SET x=" + uid')),
        sast_eval.detect_sql_injection_kind(chk, _eval_ast_expr('"SELECT " + "1"')),
    )
    scan_cases = (
        ("def q(cur, uid):\n    if True:\n        sql = f'SELECT * FROM t WHERE id={uid}'\n    sql2 = sql\n    cur.execute(sql2)\n", "src_app/q.py", "execute"),
        ("def q(cur, uid):\n    sql = 'SELECT * FROM u '\n    sql += uid\n    cur.execute(sql)\n", "<target>", "execute"),
        ("def f(cur, uid):\n    if (q := f'DELETE FROM t WHERE id={uid}'):\n        cur.execute(q)\n", "scripts/a.py", "execute"),
        ("def f():\n    x = 'exec'\n    del x\n    return eval\n", "scripts/a.py", "eval"),
    )
    scan_ok = all(exp in _scan_sast(code, target_file=tf) for code, tf, exp in scan_cases)
    clean_ok = (
        _scan_sast("def g(eval):\n    return eval('1')\n") == []
        and _scan_sast("class C:\n    sql = f'SELECT {uid}'\ncur.execute(sql)\n", target_file="scripts/a.py") == []
    )
    chk._symbol_aliases.update({"old_x": "os.system", "c1": "c2", "c2": "c1"})
    chk._const_falsy_vars.add("old_x")
    chk._tainted_sql_vars["old_x"] = "f-string"
    chk._scope_stack.append({"locals": {"old_x"}, "sql_taint": {"old_x"}})
    sast_eval.clear_bound_name_state(chk, "old_x")
    cleared = "old_x" not in chk._symbol_aliases and "old_x" not in chk._const_falsy_vars and "old_x" not in chk._tainted_sql_vars

    sast_eval.bind_value_to_name(chk, "tb", _eval_ast_expr("True"))
    sast_eval.bind_value_to_name(chk, "tb", _eval_ast_expr("False"))
    sast_eval.bind_value_to_name(chk, "al", _eval_ast_expr("(w := os.system)"))
    sast_eval.bind_assignment_target(chk, ast.parse("a, *b = 1").body[0].targets[0], _eval_ast_expr("'hello'"))  # type: ignore[attr-defined]
    sast_eval.bind_assignment_target(chk, _eval_ast_expr("(ba, bb)"), _eval_ast_expr("('ok', True)"))
    chk_sc = sast_mod.SASTConstructChecker()
    chk_sc._scope_stack = [{"locals": {"a"}, "sql_taint": {"a"}}]
    sc_taint = sast_eval.resolve_tainted_sql_name(chk_sc, "a")
    sast_eval.update_sql_taint_augassign(chk, "q", ast.Add(), _eval_ast_expr("'SELECT ' + u"))
    taint_before = str(sast_eval.resolve_tainted_sql_name(chk, "q"))
    sast_eval.update_sql_taint_for_name(chk, "q", _eval_ast_expr("'safe'"))
    taint_after = sast_eval.resolve_tainted_sql_name(chk, "q")
    sast_eval.update_sql_taint_augassign(chk, "q2", ast.Add(), _eval_ast_expr("'SELECT ' + u"))
    sast_eval.update_sql_taint_augassign(chk, "q2", ast.Mult(), _eval_ast_expr("2"))
    taint_mult_clear = sast_eval.resolve_tainted_sql_name(chk, "q2")
    ctx_tuple = (
        sast_eval.classify_target_context("", False)[0],
        sast_eval.classify_target_context("tests/conftest.py", False)[1],
        sast_eval.classify_target_context("scripts/ast_guard_validator.py", False)[2],
        sast_eval.classify_target_context("src_app/api.py", False)[3:],
        sast_eval.classify_target_context("scripts/src_app/x.py", False)[3],
        sast_eval._is_test_target_path("test_a.py", ["src", "test_a.py"], False),
        sast_eval._is_test_target_path("api.py", ["src", "api.py"], False),
        sast_eval.resolve_name_alias_with_shadow(chk, _eval_ast_expr("c1")),
        sast_eval.resolve_symbol_expr(chk, _eval_ast_expr("al")),
    )
    return {
        "sql_kinds": sql_kinds,
        "scan_ok": scan_ok and clean_ok,
        "cleared": cleared and chk._const_str_vars.get("ba") == "ok" and chk._const_truthy_vars.get("bb") is True,
        "taint": ("string concatenation" in taint_before, taint_after, taint_mult_clear, sc_taint),
        "ctx": ctx_tuple,
    }


def _complex_body(branches: int, depth: int) -> str:
    lines = ["def work(x: int) -> int:"]
    for idx in range(branches):
        lines.extend([f"    if x == {idx}:", f"        return {idx}"])
    cur = "    "
    for d in range(depth):
        lines.append(f"{cur}if x > {d}:")
        cur += "    "
    lines.append(f"{cur}return x")
    return "\n".join(lines) + "\n"


def _run_c044_quality_ratchet(tmp_path: Path) -> Dict[str, Any]:
    pre_ok = "def f(x: int) -> int:\n    return x\n"
    post_reg = (
        "def f(x: int) -> int:\n    if x == 1:\n        if x > 0:\n            return 1\n"
        "    if x == 2:\n        return 2\n    if x == 3:\n        return 3\n"
        "    try:\n        return x\n    except Exception:\n        pass\n"
    )
    reg_ids = [v.rule_id for v in agv_models.check_python_quality_diff(pre_ok, post_reg, "scripts/m.py")]
    lim_bad = _complex_body(10, 5) + "    try:\n        pass\n    except BaseException:\n        ...\n"
    bad_pairs = [(v.rule_id, v.severity) for v in agv_models.check_python_quality_diff("", lim_bad, "scripts/bad.py")]

    src_m = (
        "def fn(x: int, xs: list[int]) -> int:\n"
        "    y = 1 if x > 0 else 0\n    vals = [i for i in xs if i > 0 and i < 10]\n"
        "    while x > 0:\n        if x == 1:\n            pass\n        elif x == 2:\n            pass\n        else:\n            pass\n        x -= 1\n    else:\n        pass\n"
        "    try:\n        pass\n    except ValueError:\n        pass\n    else:\n        pass\n    finally:\n        pass\n"
        "    match y:\n        case _ if y > 0:\n            return 1\n        case z:\n            return z\n        case _:\n            return 0\n"
        "class Box:\n    @property\n    def v(self) -> int: return 1\n    @v.getter\n    def v(self) -> int: return 1\n"
        "    @v.setter\n    def v(self, val: int) -> None: pass\n    @v.deleter\n    def v(self) -> None: pass\n"
        "def dup(): return 1\ndef dup(): return 2\n"
    )
    metrics = agv_models.extract_function_metrics(ast.parse(src_m))
    fn_sil = ast.parse("def f():\n    try:\n        x = 1\n    except:\n        'doc'\n    try:\n        x = 2\n    except ValueError:\n        pass\n    try:\n        x = 3\n    except (ValueError, Exception):\n        ...\n").body[0]

    eval_ok = (
        qd_rules._eval_pure_const_node(_eval_ast_expr("5 // 2 == 2 and not False")) == (True, True)
        and qd_rules._eval_pure_const_node(_eval_ast_expr("1 // 0")) == (False, None)
        and qd_rules._eval_pure_const_node(_eval_ast_expr("7 % 3 == 1 or +1 == 1")) == (True, True)
        and qd_rules._eval_pure_const_node(_eval_ast_expr("'a' - 'b'")) == (False, None)
        and qd_rules._eval_pure_const_node(_eval_ast_expr("-True")) == (False, None)
        and qd_rules._eval_pure_const_node(_eval_ast_expr("-[1, 2][0]")) == (False, None)
        and qd_rules._eval_pure_const_node(_eval_ast_expr("(1, 2) == [1, 2]")) == (True, False)
        and qd_rules._eval_pure_const_node(_eval_ast_expr("'a' < 1")) == (False, None)
        and qd_rules._eval_pure_const_node(_eval_ast_expr("1 + x")) == (False, None)
        and qd_rules._eval_pure_const_node(_eval_ast_expr("x and True")) == (False, None)
        and qd_rules._eval_pure_const_node(_eval_ast_expr("(1, x)")) == (False, None)
        and qd_rules._eval_pure_const_node(_eval_ast_expr("not x")) == (False, None)
        and qd_rules._is_tautological_assert(ast.parse("assert x <= x").body[0]) is True
        and qd_rules._is_tautological_assert(ast.parse("assert a < b").body[0]) is False
        and qd_rules._is_tautological_assert(ast.parse("assert fn(1) == 2").body[0]) is False
        and qd_rules._is_test_verification_call(_eval_ast_expr("pytest.raises(ValueError)")) is True
        and qd_rules.find_test_assert_issues(ast.parse("def test_z():\n    def inner(): pass\n    x = 1\n").body[0], True)[0][0] == "QD-ZERO-ASSERT-TEST"  # type: ignore[arg-type]
        and qd_rules.find_test_assert_issues(ast.parse("def test_ok():\n    verify_ok()\n").body[0], True) == []  # type: ignore[arg-type]
    )

    stg = tmp_path / "stg_qd"
    (stg / "scripts" / "__pycache__").mkdir(parents=True)
    ok_py, bad_py, keep_f = stg / "scripts" / "a.py", stg / "rogue.txt", stg / ".gitkeep"
    sub_py = stg / "tests" / "unit" / "test_x.py"
    sub_py.parent.mkdir(parents=True)
    cache_py = stg / "scripts" / "__pycache__" / "c.py"
    outside = tmp_path / "outside.py"
    for p in (ok_py, sub_py, bad_py, keep_f, cache_py, outside):
        p.write_text("x = 1\n", encoding="utf-8")
    empty_allow = agv_models.check_allowed_files([ok_py], stg, []) == []
    creep = agv_models.check_allowed_files([ok_py, sub_py, keep_f, cache_py, bad_py, outside], stg, ["scripts/", "tests/**/test_?.py"])

    post_taut = "def test_x():\n    assert 1 == 2\n    assert True\n"
    taut_id = agv_models.check_python_quality_diff("def test_x():\n    assert 1 == 2\n", post_taut, "tests/test_sample.py")[0].rule_id
    post_grid = "def test_keep(x: int) -> None:\n    assert x == 1\ndef test_extra(x: int) -> None:\n" + ("    assert (x, x) == (1, 1)\n" * 8)
    grid_id = agv_models.check_python_quality_diff("def test_keep(x: int) -> None:\n    assert x == 1\n", post_grid, "tests/test_g4_fast.py")[0].rule_id
    grid_mod_nest = agv_models.check_python_quality_diff(
        "def test_k():\n    assert x == 1\n",
        "def test_k():\n    if a:\n        if b:\n            if c:\n                assert x == 1\n",
        "tests/test_g4_fast.py",
    )
    nongrid_ok = agv_models.check_python_quality_diff("def test_keep(x: int) -> None:\n    assert x == 1\n", post_grid, "tests/test_custom.py") == []
    hc_syn = qd_rules.find_host_coupling_violations("x = 1", "def bad(:", "scripts/a.py")
    hc_tok = "antigravity/brain"
    hc_diff = qd_rules.find_host_coupling_violations(
        f"p = '{hc_tok}/a'", f"p = '{hc_tok}/a'\nq = '{hc_tok}/b'", "scripts/a.py"
    )
    try:
        _ = qd_rules.NO_SUCH_QD_ATTR
        qd_attr_err = False
    except AttributeError:
        qd_attr_err = True
    return {
        "reg": (reg_ids, agv_models.compute_file_delta_cc(pre_ok, post_reg), agv_models.compute_file_delta_cc("def bad(:", "def ok(): pass")),
        "lim": (agv_models.check_python_quality_diff("", _complex_body(10, 4), "scripts/ok.py") == [], bad_pairs),
        "syn": (
            agv_models.check_python_quality_diff("def a(): pass", "def b(:", "scripts/s.py")[0].rule_id,
            agv_models.check_python_quality_diff("def a(:", "def b(): pass", "scripts/s.py")[0].rule_id,
        ),
        "metrics_ok": metrics["fn"]["cc"] >= 11 and {"Box.v", "Box.v[getter]", "Box.v[setter]", "Box.v[deleter]", "dup"}.issubset(metrics) and "dup@" in ",".join(metrics),
        "sil_cnt": len(agv_models.find_silent_except_handlers(fn_sil)),
        "eval_ok": eval_ok,
        "rules_misc": (
            agv_models._is_broad_exception_type(None),
            agv_models._is_broad_exception_type(ast.Name(id="ValueError")),
            agv_models._is_noop_body([]),
            agv_models._is_noop_body([ast.Return(value=None)]),
            agv_models._is_test_path("scripts/app.py"),
            agv_models._is_test_path("tests/helper.py"),
            agv_models._collect_new_silent_except_violations("fn", [10], [10], "a.py"),
            qd_rules._if_chain_max_depth(ast.parse("if a:\n    x = 1\nelif b:\n    if c:\n        y = 2\n").body[0], 0),
        ),
        "creep": [(v.rule_id, v.file_path) for v in creep],
        "tests_diff": (taut_id, grid_id, nongrid_ok, agv_models.QualityDiffReport(passed=True, files_checked=1).passed),
        "qd_extra": (
            empty_allow,
            len(grid_mod_nest) == 1 and grid_mod_nest[0].rule_id == "QD-TEST-NESTING",
            qd_rules.compute_max_nesting(ast.parse("def f():\n    def inner(): pass\n    with ctx():\n        pass\n").body[0]) == 1,
            hc_syn == [], len(hc_diff) == 1 and hc_diff[0].rule_id == "QD-HOST-COUPLING",
            callable(qd_rules.compute_cyclomatic_complexity) and qd_attr_err,
        ),
    }


def _run_c044_frontend_lexer() -> Dict[str, Any]:
    js = '/* multi\nline */\nconst s = "a\\"b";\nconst r = /abc\\/[0-9]+/gi;\nconst d = 10 / 2; // div\n'
    stripped = agv_cli._strip_comments_preserve_lines(js, is_css=False)
    js2 = 'const s = `a\\`b`;\nconst re = /[/]\\//i;\nconst unclosed = "abc;\n/* unclosed'
    cleaned2 = agv_cli._strip_comments_preserve_lines(js2, is_css=False)
    css_clean = agv_cli._strip_comments_preserve_lines("// not comment in css\n/* css comment\n*/\n.a { color: red; }", is_css=True)
    js_pre = "const legacy = x as any;\n"
    js_post = "const legacy = x as any;\nconst re = /a\\/b/g;\n// @ts-ignore\nconst bad = eval('1');\n"
    css_code = ":root { --ok: #fff; }\n.bad { background: url('javascript:alert(1)'); color: #abc; }\n"
    pre2 = "const a = eval('1');\nconst b = 1;\nconst c = eval('2');\n"
    v_rep = agv_cli.scan_frontend_code("const a = eval('1');\nconst b = eval('3');\n", "src/app.ts", pre_code=pre2)
    v_rep2 = agv_cli.scan_frontend_code("const a = eval('1');\nconst b = 2;\nconst c = eval('2');\n", "src/app.ts", pre_code=pre2)
    v_eq = agv_cli.scan_frontend_code("const a = eval('1'); eval('x');\nconst b = 1;\nconst c = eval('2');\n", "src/app.ts", pre_code=pre2)
    return {
        "stripped_ok": len(stripped.splitlines()) == len(js.splitlines()) and "multi" not in stripped and "/abc\\/[0-9]+/gi" in stripped and "div" not in stripped,
        "cleaned2_ok": "`a\\`b`" in cleaned2 and "/[/]\\//i" in cleaned2 and "// not comment in css" in css_clean and "css comment" not in css_clean,
        "tokens": (
            agv_cli._try_consume_regex_literal("/unclosed\n", 0),
            agv_cli._try_consume_regex_literal("/a\\\n/", 0),
            agv_cli._consume_quoted_span('"a\\"b//c"', 0, '"'),
            agv_cli._consume_block_comment("/* a\nb */x", 0),
            agv_cli._step_slash_token("a // b\nc", 2, False, True),
            agv_cli._step_slash_token("a // b", 2, False, True),
        ),
        "ignores": (agv_cli.scan_frontend_code("x = 1", "README.md"), agv_cli.scan_frontend_code("const a = 1;", "a.ts", pre_code="const a = 1;")),
        "ts_viols": [v.rule_id for v in agv_cli.scan_frontend_code(js_post, "src/app.tsx", pre_code=js_pre)],
        "css_viols": [v.rule_id for v in agv_cli.scan_frontend_code(css_code, "src/style.css")],
        "jsx_xss": len(agv_cli.scan_frontend_code("<div dangerouslySetInnerHTML={{__html: x}} />", "src/a.tsx")) >= 1,
        "diff_rep": (len(v_rep) == 1 and v_rep[0].rule_id == "FE-DYNAMIC-EXEC", v_rep2 == [], len(v_eq) == 1),
    }


def _run_c045_anti_megatest_and_fakes(tmp_path: Path) -> Dict[str, Any]:
    try:
        from fakes import sovereign_fakes as sf
    except ImportError:
        from tests.fakes import sovereign_fakes as sf

    ifs = "\n".join(f"    if x == {i}:\n        y += 1" for i in range(6))
    nest = "    if x:\n        if x > 1:\n            if x > 2:\n                y = 1\n"
    locs = "\n".join(f"    v{i} = {i}" for i in range(62))
    asserts_16 = "\n".join("    assert (a, b) == (1, 2)" for _ in range(8))
    helper_big = "def _assert_big(v):\n" + "\n".join(f"    a{i} = {i}" for i in range(82)) + "\n"
    fanout = "\n".join(f"    load_nk_script_module('m{i}')" for i in range(4))
    params = ", ".join(str(i) for i in range(9))
    bad_src = (
        f"{helper_big}"
        f"def test_rules(x, a, b):\n    y = 0\n{ifs}\n{nest}\n{locs}\n{asserts_16}\n"
        f"    _assert_big(x)\n{fanout}\n    pytest.skip('no')\n"
        f"@pytest.mark.parametrize('p', [{params}])\ndef test_p(p):\n    assert p >= 0\n"
    )
    viols = qd_rules.check_test_file_anti_megatest(ast.parse(bad_src), bad_src, "tests/test_g4_fast.py")
    ex_viols = qd_rules.check_test_file_anti_megatest(ast.parse(bad_src), bad_src, "tests/test_g4_fast.py", exemptions=("tests/test_g4_fast.py::test_rules", "tests/test_g4_fast.py::test_p"))
    bare_viols = qd_rules.check_test_file_anti_megatest(ast.parse(bad_src), bad_src, "tests/test_g4_fast.py", exemptions=("::test_rules", "::test_p"))
    cls_src = "class TestSample:\n    def test_big(self):\n" + ("        x = 1\n" * 62) + "        assert x == 1\n"
    cls_viols = qd_rules.check_test_file_anti_megatest(ast.parse(cls_src), cls_src, "tests/test_g4_fast.py")

    cycle_src = (
        "@pytest.fixture\ndef _fx():\n    from _internal.a.b import x\n    assert 1 == 1\n"
        "def __dunder__():\n    assert 1 == 1\n"
        "def _h1():\n    from _internal.p1 import x\n    from _internal.p2 import y\n    return _h2()\n"
        "def _h2():\n    import _internal.p3.m\n    from _internal.p4 import w\n    return _h1()\n"
        "def _db_leaf():\n    assert 1 == 1\n"
        "def _db1():\n    _db_leaf()\n"
        "def _db2():\n    _db_leaf()\n"
        "def _loc_h():\n" + "    x = 1\n" * 44 + "    assert x == 1\n"
        + "def _noas_h():\n" + "    x = 1\n" * 45
        + "@pytest.mark.fast\ndef test_t(_fx):\n    '''doc'''\n    # cmt\n    def _inner():\n        pass\n    with pytest.warns(UserWarning):\n        pass\n    with open('x') as f:\n        pass\n    ys = [i for i in range(2) if i > 0]\n    assert (1, 2, 3, 4, 5, 6, 7, 8, 9) == (1, 2, 3, 4, 5, 6, 7, 8, 9)\n    assert (a and b)\n    _h1()\n    _db1()\n    _db2()\n"
        + "def test_loc_b():\n" + "    y = 1\n" * 44 + "    _loc_h()\n"
        + "def test_noas_b():\n" + "    z = 1\n" * 44 + "    _noas_h()\n"
    )
    cyc_helpers = qd_rules._collect_local_helpers(ast.parse(cycle_src), cycle_src.splitlines())
    cyc_viols = qd_rules.check_test_file_anti_megatest(ast.parse(cycle_src), cycle_src, "tests/test_x_fast.py")
    cyc_pairs = {(v.symbol_name, v.rule_id) for v in cyc_viols}
    int_viols = qd_rules.check_test_file_anti_megatest(ast.parse(bad_src), bad_src, "tests/test_g4_integration.py")
    norm_ex = (
        qd_rules._normalize_exemption_target("repo/.staging/tests/test_x.py"),
        qd_rules._normalize_exemption_target("repo/tests/test_x.py"),
    )

    bad_mock_src = "def test_bad_mocks(monkeypatch):\n    a = Mock()\n    b = unittest.mock.MagicMock()\n    c = AsyncMock()\n    d = patch('x.y')\n    e = patch.object(a, 'm')\n    f = get_fn()()\n    assert (a, b, c, d, e, f) is not None\n"
    ok_mock_src = "@patch('x.y', autospec=True)\ndef test_ok_mocks(mock_y):\n    a = Mock(spec=dict)\n    b = MagicMock(spec_set=list)\n    c = AsyncMock(autospec=True)\n    d = patch.object(a, 'get', autospec=True)\n    assert (mock_y, a, b, c, d) is not None\n"
    mp_10 = "def test_mp_ok(monkeypatch):\n" + ("    monkeypatch.setattr(m, 'x', 1)\n" * 10) + "    assert m is not None\n"
    mp_11 = "def test_mp_bad(monkeypatch):\n" + ("    monkeypatch.setattr(m, 'x', 1)\n" * 11) + "    assert m is not None\n"

    metrics = sf.make_qbm_12_metrics(tests=120, comb=92.5, stmt=91.0, branch=82.0, failed=2, skipped=1, skills=7)
    runner_ok, runner_fail = sf.FakeQbmRunner(metrics), sf.FakeQbmRunner(fail_mode=True)
    got_ok = runner_ok(tmp_path, with_coverage=True, include_staging=True, lane_id="w4")
    got_fail = runner_fail(tmp_path)
    hub = sf.FakeWorkspaceBuilder.make_hub(tmp_path / "hub_ws")
    ext = sf.FakeWorkspaceBuilder.make_external_app(tmp_path, name="DemoApp", tsconfig={"compilerOptions": {"strict": True}})
    online = sf.FakeWorkspaceBuilder.make_online_ro(tmp_path, name="Rel2")
    return {
        "canon": (qd_rules.is_canonical_grid_test_path("tests/test_g4_fast.py"), qd_rules.is_canonical_grid_test_path("tests/test_misc.py"), qd_rules._is_test_exempt("NK_Hub/tests/test_g4_fast.py", "tests/test_g4_fast.py", "test_mix", ("no_colons", "other.py::test_mix", "test_g4_fast.py::test_mix"))),
        "all_rules": {"QD-TEST-CONTROL-CC", "QD-TEST-NESTING", "QD-TEST-EFF-LOC", "QD-TEST-ASSERT-BUDGET", "QD-TEST-HELPER-BUDGET", "QD-TEST-FANOUT-L1", "QD-TEST-PARAM-LIMIT", "QD-TEST-FORBIDDEN-CONSTRUCT"}.issubset({v.rule_id for v in viols}),
        "exempt": (ex_viols == [], len(bare_viols) > 0, any(v.rule_id == "QD-TEST-EFF-LOC" and "TestSample::test_big" in str(v.symbol_name) for v in cls_viols)),
        "bfs": ("_fx" not in cyc_helpers and "__dunder__" not in cyc_helpers, ("test_t", "QD-TEST-FANOUT-L1") in cyc_pairs, ("test_loc_b", "QD-TEST-HELPER-BUDGET") in cyc_pairs, ("test_noas_b", "QD-TEST-HELPER-BUDGET") not in cyc_pairs),
        "mocks": (
            [v.rule_id for v in qd_rules.check_test_file_anti_megatest(ast.parse(bad_mock_src), bad_mock_src, "tests/test_g4_fast.py")] == ["QD-TEST-MOCK-NO-SPEC"] * 5,
            qd_rules.check_test_file_anti_megatest(ast.parse(ok_mock_src), ok_mock_src, "tests/test_g4_fast.py") == [],
            qd_rules.check_test_file_anti_megatest(ast.parse(mp_10), mp_10, "tests/test_g4_fast.py") == [],
            [v.rule_id for v in qd_rules.check_test_file_anti_megatest(ast.parse(mp_11), mp_11, "tests/test_g4_fast.py")] == ["QD-TEST-MONKEYPATCH-CAP"],
            all(v.rule_id != "QD-TEST-FANOUT-L1" for v in int_viols),
            norm_ex == ("tests/test_x.py", "tests/test_x.py"),
        ),
        "fakes": (len(metrics), metrics["unit_tests_passed"], got_ok == metrics, got_fail["failed_tests"], runner_ok.calls[0]["lane_id"], (hub / "scripts" / "tensor_rsi.py").is_file(), (ext / "tsconfig.json").is_file(), (online / "src_app").is_dir()),
    }


def _run_c046_cli_and_max_loc(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    agv = load_nk_script_module("ast_guard_validator")
    allowed = ("scripts/foo.py", "./scripts/sub/bar.py", ".staging/scripts/a.py", ".staging/lanes/w2d_c/scripts/a.py")
    rejected = ("", "<target>", "<pre>", "tests/test_x.py", "scripts/tests/test_x.py", ".staging/lanes/w2d_c/tests/test_x.py", "src_app/main.py", "scripts/readme.md")
    code_600 = "\n".join(["x = 1"] * 600) + "\n"
    code_601 = "\n".join(["x = 1"] * 601) + "\n"
    loc_v = agv_models.check_script_max_loc(code_601, "scripts/bad.py")

    ws = tmp_path / "ws_cli"
    (ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging" / "scripts").mkdir(parents=True)
    (ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/old.py"]), encoding="utf-8")
    (ws / "scripts" / "keep.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "scripts" / "old.py").write_text("x = 1\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "new.py").write_text("x = 2\n", encoding="utf-8")
    (ws / ".staging" / "scripts" / "app.ts").write_text("const a = eval('1');\n", encoding="utf-8")
    py_f, tgts, pr_m, sr_m, dset, err = agv_cli.resolve_overlay_scan_files([("all", False)], types.SimpleNamespace(stage_dir=None, lane_id=None), ws)
    fe_f = agv_cli.collect_overlay_frontend_files(tgts, pr_m, sr_m, dset, [".ts"], ["node_modules"])
    fe_file_f = agv_cli.collect_overlay_frontend_files([ws / ".staging" / "scripts" / "app.ts", ws / "scripts" / "keep.py"], pr_m, sr_m, dset, [".ts"], ["node_modules"])
    fe_viols = agv_cli._scan_overlay_frontend([ws / ".staging"], (ws.resolve(), (ws / ".staging").resolve(), set()))

    comp = agv_cli.format_compact_violation("a.py", 1, "R1", "sym", "HIGH", "X" * 220)
    raw_a, excl_a = agv_cli.collect_cli_raw_targets_with_lane(types.SimpleNamespace(stage_dir="", lane_id=None, overlay_staging=False, target=str(tmp_path), target_path=["b.py"]), tmp_path, None)
    raw_b, excl_b = agv_cli.collect_cli_raw_targets_with_lane(types.SimpleNamespace(stage_dir=None, lane_id="l1", overlay_staging=True, target=None, target_path="single.py"), tmp_path, "l1")
    payload: Dict[str, Any] = {}
    agv_cli._append_quality_payload(payload, types.SimpleNamespace(quality_diff=True, allowed_files=""), 1, loc_v)
    agv_cli._run_quality_and_scope_checks(types.SimpleNamespace(quality_diff=True, allowed_files="", json=False), [(Path("tests/t.py"), "x=1\n", "def bad(:\n")], [tmp_path], tmp_path)
    txt_out = capsys.readouterr().out
    dedup_v = agv_cli._dedupe_quality_violations([loc_v[0], loc_v[0]])

    repo = tmp_path / "cli_repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "scripts" / "too_long.py").write_text(code_601, encoding="utf-8")
    (repo / "tests" / "test_long.py").write_text("\n".join(["def test_a(): pass"] * 610) + "\n", encoding="utf-8")
    rc_bad = agv.main(["--target", str(repo), "--json"])
    bad_json = json.loads(capsys.readouterr().out)
    (repo / "scripts" / "too_long.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "scripts" / "bad_enc.py").write_bytes(b"\x80\x81")
    rc_io = agv.main(["--target", str(repo), "--json"])
    io_json = json.loads(capsys.readouterr().out)
    (repo / "scripts" / "bad_enc.py").unlink()
    rc_ok = agv.main(["--target", str(repo), "--json"])
    ok_json = json.loads(capsys.readouterr().out)
    ws_rm = tmp_path / "ws_rm"
    (ws_rm / "NK_Hub" / "scripts").mkdir(parents=True)
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(ws_rm)
        rm_root_hub = agv._resolve_repo_map_root(".") == (ws_rm / "NK_Hub").resolve()
        mp.chdir(repo)
        rc_cwd_all = agv.main(["--target", "all", "--json"])
        capsys.readouterr()
    rc_bad_lane = agv.main(["--lane-id", "../bad", "--json"])
    capsys.readouterr()
    rm_tok = agv._resolve_repo_map_tokens(types.SimpleNamespace(max_tokens=None, repo_map=True), "auto", None)
    return {
        "paths_ok": all(agv_models.is_production_script_path(p) for p in allowed) and not any(agv_models.is_production_script_path(p) for p in rejected),
        "max_loc": (agv_models.check_script_max_loc(code_600, "scripts/ok.py") == [], loc_v[0].rule_id, loc_v[0].line_number, agv_models.check_script_max_loc(code_601, "tests/t.py") == []),
        "strips": (agv_models._strip_staging_prefix_parts([".staging"]), agv_models._strip_staging_prefix_parts([".staging", "lanes", "w2"]), agv_models._strip_staging_prefix_parts(["a", ".staging", "lanes", "l1", "scripts", "x.py"])),
        "overlay": (err is None, {p.name for p in py_f} == {"keep.py", "new.py"}, [p.name for p in fe_f] == ["app.ts"] and [p.name for p in fe_file_f] == ["app.ts"], len(fe_viols), fe_viols[0].rule_id, agv_cli.is_deleted_rel_path("scripts/old/sub.py", {"scripts/old"})),
        "helpers": (len(comp["msg"]), excl_a, ("b.py", False) in raw_a, excl_b, ("single.py", False) in raw_b, payload["quality_diff_violations"] if len(dedup_v) == 1 else -1, ":L1 [QD-SYNTAX-ERROR]" in txt_out),
        "cli": (rc_bad, bad_json["passed"], rc_io, io_json["violations"][0]["rule"], rc_ok, ok_json["passed"], agv._resolve_repo_map_root(str(repo)) == repo.resolve() and rm_root_hub and rc_cwd_all == 0 and rc_bad_lane == 2 and rm_tok == 1100),
    }


def _run_c047_sandbox_fs(tmp_path: Path) -> Dict[str, Any]:
    env = dast_sfs._build_sanitized_sandbox_env({"API_KEY": "sec", "NK_ALLOW_GOVERNANCE_OVERRIDE": "1", "SAFE_OPT": "ok"})
    bad_ids: List[str] = []
    for bid in ("../bad", "bad id", "x" * 81, 123):
        try:
            dast_sfs._validate_sandbox_id(bid)  # type: ignore[arg-type]
        except ValueError:
            bad_ids.append(str(bid))
    bad_paths: List[str] = []
    for bp in ("", "a\x00b", "C:rel", "//server/share/x", "a/../b"):
        try:
            dast_sfs._resolve_confined_sandbox_path(tmp_path, bp)
        except ValueError:
            bad_paths.append(bp)

    sb = dast_sfs.ShadowSandbox("sb_g4_fast_ok")
    sb_dir = sb.create()
    wrote_ok = sb.write_file("pkg/mod.py", "VAL = 1\n").is_file()
    esc_errs = 0
    for esc in ("../escape.txt", "C:\\escape.txt"):
        try:
            sb.write_file(esc, "x")
        except ValueError:
            esc_errs += 1
    ro_lock = sb_dir / "nk_tracking" / "oracle_lock.json"
    ro_eval = sb_dir / "tests" / "evals" / "g.json"
    ro_lock.parent.mkdir(parents=True)
    ro_eval.parent.mkdir(parents=True)
    ro_lock.write_text("{}", encoding="utf-8")
    ro_eval.write_text("{}", encoding="utf-8")
    os.chmod(ro_lock, stat.S_IREAD)
    os.chmod(ro_eval, stat.S_IREAD)
    stripped = dast_sfs._strip_builder_holdouts_from_sandbox(sb_dir)
    sb.cleanup()

    pkg = tmp_path / "pkg_src"
    (pkg / "ok_sub").mkdir(parents=True)
    (pkg / "rep_sub").mkdir()
    (pkg / "ok_sub" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (pkg / "rep_sub" / "b.py").write_text("B = 2\n", encoding="utf-8")
    sb_copy_dir = tmp_path / "sb_copy"
    sb_copy_dir.mkdir()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_sfs, "_is_reparse_entry", lambda p: p.name in ("rep_sub", "lnk", "sub"))
        copied = dast_sfs._copy_tree_to_sandbox(types.SimpleNamespace(sandbox_dir=sb_copy_dir), pkg, "pkg")  # type: ignore[arg-type]
        confine_errs = 0
        for fn, args in (
            (dast_sfs._assert_sandbox_dir_confined, (tmp_path, tmp_path)),
            (dast_sfs._assert_sandbox_dir_confined, (tmp_path / "base", tmp_path / "other")),
            (dast_sfs._assert_sandbox_dir_confined, (tmp_path, tmp_path / "sub")),
            (dast_sfs._assert_reparse_confined, (tmp_path / "sub" / "lnk", tmp_path.resolve(), "lnk")),
        ):
            try:
                fn(*args)
            except ValueError:
                confine_errs += 1
        mp.setenv("NK_E2E_INTERACTIVE_OPTIN", "1")
        ok_grant = {"valid": True, "allowed_tier": "TIER_ALL", "auto_granted": False, "conv_id": "cid_ok"}
        c6_cfg = dast_sfs.build_playwright_c6_launch_config(19100, conv_id="cid_ok", grant=ok_grant, port_lease_ok=True)
        c6_errs = 0
        for kw in (
            {"conv_id": "cid_ok", "grant": {**ok_grant, "valid": False}, "port_lease_ok": True},
            {"conv_id": "cid_ok", "grant": {**ok_grant, "allowed_tier": "TIER_B"}, "port_lease_ok": True},
            {"conv_id": "cid_ok", "grant": {**ok_grant, "auto_granted": True}, "port_lease_ok": True},
            {"conv_id": "cid_ok", "grant": {**ok_grant, "conv_id": "other"}, "port_lease_ok": True},
            {"conv_id": "cid_ok", "grant": ok_grant, "port_lease_ok": False},
            {"conv_id": "", "grant": ok_grant, "port_lease_ok": True},
        ):
            try:
                dast_sfs.build_playwright_c6_launch_config(19100, **kw)
            except PermissionError:
                c6_errs += 1

    cut = dast_sfs._truncate_utf8_bytes(("a" + "€" * 6).encode("utf-8"), 5)
    flat_ws = tmp_path / "flat_pkg"
    (flat_ws / "sub").mkdir(parents=True)
    (flat_ws / ".hidden").mkdir()
    (flat_ws / "tests").mkdir()
    flat_app = flat_ws / "app.py"
    flat_app.write_text("X = 1\n", encoding="utf-8")
    (flat_ws / "sib.py").write_text("S = 1\n", encoding="utf-8")
    (flat_ws / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (flat_ws / "sub" / "h.py").write_text("H = 2\n", encoding="utf-8")
    (flat_ws / ".hidden" / "x.py").write_text("Z = 3\n", encoding="utf-8")
    (flat_ws / "tests" / "t.py").write_text("T = 4\n", encoding="utf-8")
    many_ws = tmp_path / "many_pkg"
    many_ws.mkdir()
    many_app = many_ws / "app.py"
    many_app.write_text("X = 1\n", encoding="utf-8")
    for idx in range(51):
        (many_ws / f"s_{idx}.py").write_text("A = 1\n", encoding="utf-8")
    sb2 = dast_sfs.ShadowSandbox("sb_g4_flat_edge")
    sb2.create()
    rel_f1, _ = dast_sfs.copy_script_package_context(sb2, flat_app, overwrite=True)
    rel_f2, _ = dast_sfs.copy_script_package_context(sb2, flat_app, overwrite=False)
    copied_def = sb2.copy_file(flat_app)
    cyc_copy = dast_sfs._copy_tree_to_sandbox(sb2, tmp_path / "nk_sandbox_x", "dst")
    sb3 = dast_sfs.ShadowSandbox("sb_g4_many")
    sb3.create()
    dast_sfs.copy_script_package_context(sb3, many_app, overwrite=True)
    many_sib_exists = (sb3.sandbox_dir / "s_0.py").exists()
    sb3.cleanup()
    sb2.cleanup()

    routes: List[Any] = []
    ws_cbs: List[Any] = []
    fake_ctx = types.SimpleNamespace(
        route=lambda pat, fn: routes.append((pat, fn)),
        route_web_socket=lambda pat, fn: ws_cbs.append((pat, fn)),
    )
    dast_sfs.configure_playwright_c6_context(fake_ctx, 19100)
    http_seen: List[str] = []
    routes[0][1](types.SimpleNamespace(request=types.SimpleNamespace(url="http://127.0.0.1:19100/ok"), continue_=lambda: http_seen.append("ok"), abort=lambda r: http_seen.append(r)), )
    routes[0][1](types.SimpleNamespace(request=types.SimpleNamespace(url="https://evil.test/x"), continue_=lambda: http_seen.append("ok"), abort=lambda r: http_seen.append(r)), )
    ws_cbs[0][1](types.SimpleNamespace(url="ws://127.0.0.1:19100/ws"))
    ws_cbs[0][1](types.SimpleNamespace(url="ws://evil.test/ws"))
    return {
        "env": ("API_KEY" not in env, "NK_ALLOW_GOVERNANCE_OVERRIDE" not in env, env["SAFE_OPT"], env["PYTHONDONTWRITEBYTECODE"]),
        "ids_paths": (len(bad_ids), len(bad_paths), dast_sfs._validate_sandbox_id(None).startswith("nk_sandbox_")),
        "sb": (wrote_ok, esc_errs, "nk_tracking/oracle_lock.json" in stripped and "tests/evals" in stripped, not sb_dir.exists()),
        "tree": (copied, (sb_copy_dir / "pkg" / "ok_sub" / "a.py").is_file(), not (sb_copy_dir / "pkg" / "rep_sub").exists()),
        "cycle": (dast_sfs._is_sandbox_cycle_dir(Path("x/nk_sandbox_1")), dast_sfs._is_sandbox_cycle_dir(tmp_path / "sb_root", (tmp_path / "sb_root").resolve(), tmp_path.resolve())),
        "confine_utf8": (confine_errs, len(cut.encode("utf-8")) <= 5 and "\ufffd" not in cut, dast_sfs._truncate_utf8_bytes("ciao", 10)),
        "c6": (c6_cfg["service_workers"], c6_cfg["allowed_origin"], c6_errs),
        "flat_c6": (
            dast_sfs._truncate_utf8_bytes(b"abc", 0) == "",
            rel_f1 == "app.py" and rel_f2 == "app.py" and copied_def.name == "app.py",
            cyc_copy == 0 and not many_sib_exists,
            dast_sfs.is_loopback_pinned_url("http://[bad", 8000) is False,
            http_seen == ["ok", "blockedbyclient"],
        ),
    }


class _FakeJobProc:
    def __init__(self, killed: list[str], pid: int = 123, timeout: bool = False) -> None:
        self.pid, self.returncode, self._timeout, self._killed = pid, 0, timeout, killed

    def communicate(self, timeout: float = 0.0) -> tuple[str, str]:
        _ = timeout
        if self._timeout:
            raise subprocess.TimeoutExpired(["x"], 1.0)
        return "out", ""

    def kill(self) -> None:
        self._killed.append("kill")

    def wait(self, timeout: float = 0.0) -> int:
        _ = timeout
        return 0


def _run_c047_win32_job(tmp_path: Path) -> Dict[str, Any]:
    closed: List[int] = []
    k32_zero = types.SimpleNamespace(CreateToolhelp32Snapshot=lambda *_a: 0)
    k32_inv = types.SimpleNamespace(CreateToolhelp32Snapshot=lambda *_a: dast_pkg.INVALID_HANDLE_VALUE)
    k32_tree = _fake_toolhelp_k32([(999, 1), (30, 20), (20, 10)], closed)
    tree_pids = dast_wj._collect_descendant_pids(k32_tree, 10)

    ticks = iter([1.0, 1.0, 1.01, 1.01])
    sleeps: List[float] = []
    killed: List[int] = []
    k32_empty = _fake_toolhelp_k32([], [])
    fb_res = dast_wj._terminate_process_tree_fallback_impl(
        10,
        k32_empty,
        facade_attr_fn=lambda n, d=None: {
            "sys": types.SimpleNamespace(platform="win32"),
            "_kernel32": k32_empty,
            "os": types.SimpleNamespace(kill=lambda p, _s: killed.append(p)),
            "time": types.SimpleNamespace(perf_counter=lambda: next(ticks), sleep=sleeps.append),
        }.get(n, d),
    )

    seen_jobs: List[Tuple[int, int]] = []

    def _set_job(_h: Any, _c: Any, ptr: Any, _s: int) -> int:
        st = ctypes.cast(ptr, ctypes.POINTER(dast_wj.JOBOBJECT_EXTENDED_LIMIT_INFORMATION)).contents
        seen_jobs.append((int(st.BasicLimitInformation.LimitFlags), int(st.JobMemoryLimit)))
        return 1

    job_k32 = types.SimpleNamespace(SetInformationJobObject=_set_job, CloseHandle=lambda _h: 1)
    cfg0 = dast_wj._configure_kill_on_close_job(job_k32, 10, max_memory_bytes=0, max_active_processes=8)
    cfg1 = dast_wj._configure_kill_on_close_job(job_k32, 10, max_memory_bytes=4096)

    k32_fail = types.SimpleNamespace(
        SetInformationJobObject=lambda *_a: 0, CloseHandle=lambda h: closed.append(int(getattr(h, "value", h))),
        CreateJobObjectW=lambda *_a: 0, OpenProcess=lambda *_a: 0, AssignProcessToJobObject=lambda *_a: 0,
        CreateToolhelp32Snapshot=lambda *_a: 0, K32GetProcessMemoryInfo=lambda *_a: 0,
    )
    k32_ok = types.SimpleNamespace(
        CreateJobObjectW=lambda *_a: 77, SetInformationJobObject=lambda *_a: 1, OpenProcess=lambda *_a: 88,
        AssignProcessToJobObject=lambda *_a: 1, CreateToolhelp32Snapshot=lambda *_a: dast_pkg.INVALID_HANDLE_VALUE,
        CloseHandle=lambda h: closed.append(int(getattr(h, "value", h))) or 1,
    )
    rss_st = dast_pkg._RSSMonitorState()
    rss_st.last_scan_ts = 100.0
    rss_st.rss_cache[99] = 4096
    p_parent = types.SimpleNamespace(memory_info=lambda: types.SimpleNamespace(rss=1000), children=lambda recursive=True: [types.SimpleNamespace(memory_info=lambda: types.SimpleNamespace(rss=200))])

    k32_boom = types.SimpleNamespace(
        SetInformationJobObject=lambda *_a: (_ for _ in ()).throw(RuntimeError("sijo")),
        CloseHandle=lambda h: closed.append(int(getattr(h, "value", h))),
        CreateJobObjectW=lambda *_a: (_ for _ in ()).throw(RuntimeError("cjo")),
        OpenProcess=lambda *_a: (_ for _ in ()).throw(RuntimeError("op")),
        CreateToolhelp32Snapshot=lambda *_a: (_ for _ in ()).throw(RuntimeError("snap")),
    )
    cfg_boom = dast_wj._configure_kill_on_close_job(k32_boom, 18, max_memory_bytes=4096)
    res_cnts = iter([2, 1, dast_pkg.RESUME_THREAD_ERROR])
    t_idx = [0]

    def _t_first(_s: Any, te_ptr: Any) -> int:
        te_ref = ctypes.cast(te_ptr, ctypes.POINTER(dast_pkg.THREADENTRY32)).contents
        te_ref.th32OwnerProcessID, te_ref.th32ThreadID = 10, 501
        t_idx[0] = 1
        return 1

    def _t_next(_s: Any, te_ptr: Any) -> int:
        if t_idx[0] >= 2:
            return 0
        te_ref = ctypes.cast(te_ptr, ctypes.POINTER(dast_pkg.THREADENTRY32)).contents
        te_ref.th32OwnerProcessID, te_ref.th32ThreadID = 10, 502
        t_idx[0] = 2
        return 1

    k32_thr = types.SimpleNamespace(
        CreateToolhelp32Snapshot=lambda *_a: 44, Thread32First=_t_first, Thread32Next=_t_next,
        OpenThread=lambda *_a: 55, ResumeThread=lambda *_a: next(res_cnts, 1),
        CloseHandle=lambda h: closed.append(int(getattr(h, "value", h))) or 1,
    )
    k32_rss = types.SimpleNamespace(
        OpenProcess=lambda *_a: 66,
        K32GetProcessMemoryInfo=lambda *_a: (_ for _ in ()).throw(OSError("no k32")),
        CreateToolhelp32Snapshot=lambda *_a: dast_pkg.INVALID_HANDLE_VALUE,
        CloseHandle=lambda h: closed.append(int(getattr(h, "value", h))) or 1,
    )
    psapi_ok = types.SimpleNamespace(GetProcessMemoryInfo=lambda *_a: 1)
    psapi_err = types.SimpleNamespace(GetProcessMemoryInfo=lambda *_a: (_ for _ in ()).throw(OSError("no psapi")))

    allow_attach = [False]
    fake_sub = types.SimpleNamespace(PIPE=-1, DEVNULL=-3, TimeoutExpired=subprocess.TimeoutExpired, CompletedProcess=subprocess.CompletedProcess, Popen=lambda *_a, **_k: _FakeJobProc(killed, timeout=True), run=lambda *_a, **_k: (_ for _ in ()).throw(OSError("no")))
    cur_map: Dict[str, Any] = {"sys": types.SimpleNamespace(platform="linux"), "_kernel32": k32_fail}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_wj, "_facade_attr", lambda n, d=None: cur_map.get(n, d))
        mp.setattr(dast_wj.sys, "platform", "linux")
        lin_init = dast_wj._init_win32_handles()
        mp.undo()
        mp.setattr(dast_wj, "_facade_attr", lambda n, d=None: cur_map.get(n, d))
        lin_res = (lin_init, dast_wj._create_kill_on_close_job(), dast_wj._assign_pid_to_job(1, 1), dast_wj._resume_process_primary_thread(1), dast_wj._terminate_process_tree_fallback(1), dast_wj._get_process_memory_rss(1))
        cur_map = {"sys": types.SimpleNamespace(platform="win32"), "_kernel32": k32_ok, "_HAS_PSUTIL": True, "time": types.SimpleNamespace(perf_counter=lambda: 100.01, sleep=lambda _s: None)}
        win_ok = (dast_wj._create_kill_on_close_job(max_memory_bytes=4096), dast_wj._assign_pid_to_job(77, 10), dast_wj._get_process_memory_rss(99, p_parent, rss_state=rss_st))
        dast_wj._close_job_handle_safe(77)
        cur_map = {"sys": types.SimpleNamespace(platform="win32"), "_kernel32": k32_thr}
        thr_ok = dast_wj._resume_process_primary_thread(10)
        cur_map = {"sys": types.SimpleNamespace(platform="win32"), "_kernel32": k32_boom}
        boom_res = (dast_wj._create_kill_on_close_job(), dast_wj._assign_pid_to_job(1, 10), dast_wj._resume_process_primary_thread(10), dast_wj._assign_to_kill_on_close_job(10))
        cur_map = {"sys": types.SimpleNamespace(platform="win32"), "_kernel32": k32_fail, "_HAS_PSUTIL": False, "time": types.SimpleNamespace(perf_counter=lambda: 100.01), "subprocess": fake_sub, "_create_kill_on_close_job": lambda: 11, "_assign_pid_to_job": lambda *_a: allow_attach[0], "_resume_process_primary_thread": lambda *_a: True, "_close_job_handle_safe": lambda *_a: None, "_terminate_process_tree_fallback": lambda *_a: killed.append(999) or 0}
        fail_assign = dast_wj._assign_to_kill_on_close_job(10)
        fail_cjo_zero = (
            dast_wj._create_kill_on_close_job(),
            dast_wj._assign_pid_to_job(17, 10),
            dast_wj._resume_process_primary_thread(10),
            dast_wj._query_single_pid_rss(k32_fail, None, 10),
        )
        cur_map["_kernel32"] = types.SimpleNamespace(CloseHandle=lambda _h: (_ for _ in ()).throw(OSError("ch")))
        fail_ch = dast_wj._assign_to_kill_on_close_job(10)
        cur_map["_kernel32"] = k32_fail
        rss_cached = dast_wj._get_process_memory_rss(99, rss_state=rss_st)
        rss_miss = dast_wj._fetch_win32_rss_cached(10, k32_rss, psapi_ok, types.SimpleNamespace(perf_counter=lambda: 200.0), dast_pkg._RSSMonitorState())
        rss_err = dast_wj._query_single_pid_rss(k32_rss, psapi_err, 10)
        rss_exc = dast_wj._fetch_win32_rss_cached(10, k32_boom, None, types.SimpleNamespace(perf_counter=lambda: 200.0), dast_pkg._RSSMonitorState())
        try:
            dast_wj._spawn_job_isolated_proc(["py"], tmp_path, {}, [None], fake_sub, -3, lambda *_: True, lambda *_: True, lambda *_: None, 0, 0, require_job=True)
            req_err = ""
        except OSError as exc:
            req_err = str(exc)
        try:
            dast_wj._run_job_isolated_subprocess(["py"], tmp_path, {}, 1.0)
            attach_err = ""
        except OSError as exc:
            attach_err = str(exc)
        allow_attach[0] = True
        try:
            dast_wj._run_job_isolated_subprocess(["py"], tmp_path, {}, 1.0)
            to_err = ""
        except subprocess.TimeoutExpired:
            to_err = "TimeoutExpired"

    return {
        "pids": (dast_wj._collect_descendant_pids(k32_zero, 10), dast_wj._collect_descendant_pids(k32_inv, 10), tree_pids, 123 in closed),
        "fb": (fb_res, killed[:2], sleeps),
        "cfg": (cfg0, cfg1, bool(seen_jobs[0][0] & dast_wj.JOB_OBJECT_LIMIT_JOB_MEMORY), bool(seen_jobs[1][0] & dast_wj.JOB_OBJECT_LIMIT_JOB_MEMORY), dast_wj._configure_kill_on_close_job(k32_fail, 17)),
        "lin": lin_res,
        "win": (win_ok, 77 in closed, fail_assign, rss_cached, dast_wj._sum_psutil_rss(types.SimpleNamespace(memory_info=lambda: (_ for _ in ()).throw(OSError())))),
        "iso": ("AssignProcessToJobObject" in attach_err, to_err, 999 in killed, isinstance(dast_pkg.win32_detached_flags(), int)),
        "job_edges": (
            cfg_boom is False, thr_ok is True, boom_res == (None, False, False, None),
            fail_cjo_zero == (None, False, False, 0), fail_ch is None,
            rss_miss == 0 and rss_err == 0 and rss_exc == 0 and "fail-closed" in req_err,
        ),
    }


def _run_c047_staging_overlay(tmp_path: Path) -> Dict[str, Any]:
    root = tmp_path / "repo_ov"
    (root / "scripts").mkdir(parents=True)
    (root / "extra_dir").mkdir(parents=True)
    (root / "skip_dir").mkdir()
    (root / "nk_tracking" / "sub").mkdir(parents=True)
    (root / "data").mkdir()
    (root / "data" / "big.bin").write_bytes(b"0" * 50)
    (root / "extra_dir" / "x.txt").write_text("x", encoding="utf-8")
    (root / "keep.py").write_text("x = 1\n", encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (root / "secret.key").write_text("k", encoding="utf-8")
    (root / "scripts" / "old.py").write_text("1", encoding="utf-8")

    ign = dast_so._build_sandbox_ignore_fn(root, max_heavy_bytes=10)
    ign_hits = (
        ign(str(root / "nk_tracking"), ["sessions", "handoff", "ok.json"]),
        ign(str(root / "nk_tracking" / "sub"), ["sessions", "ok.json"]),
        ign(str(root / "data"), ["big.bin", "ok.py"]),
        ign(str(root / "scripts"), ["a.py", ".env", "k.pem", "x.key", "d.sqlite"]),
    )

    sb_dir = tmp_path / "sb_ov"
    sb_dir.mkdir()
    sb_ns = types.SimpleNamespace(sandbox_dir=sb_dir)
    dast_so._copy_allowed_root_files(root, root.resolve(), sb_ns, copied_dirs={"skip_dir"})  # type: ignore[arg-type]
    cow_files = ((sb_dir / "extra_dir" / "x.txt").is_file(), not (sb_dir / "skip_dir").exists(), (sb_dir / "keep.py").is_file(), (sb_dir / "pytest.ini").is_file(), not (sb_dir / "secret.key").exists())

    stg = root / ".staging"
    (stg / "data").mkdir(parents=True)
    (stg / "scripts" / "__pycache__").mkdir(parents=True)
    (stg / "data" / "small.txt").write_text("a" * 50, encoding="utf-8")
    (stg / "scripts" / "new.py").write_text("2", encoding="utf-8")
    (stg / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["scripts/old.py", "scripts/ghost.py"]}), encoding="utf-8")
    ov, deleted, _ = dast_so.prepare_staging_overlay(root, stg, sb_ns, "evaluator")  # type: ignore[arg-type]
    dir_ok = dast_so._dir_exceeds_bytes(root / "data", 1000) is False
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_so, "_iter_safe_walk_files", lambda _p: (_ for _ in ()).throw(OSError("walk err")))
        dir_err = dast_so._dir_exceeds_bytes(root / "data", 1000) is True

    ro_src, ro_dst = tmp_path / "ro_src.txt", tmp_path / "ro_dst.txt"
    ro_src.write_text("new", encoding="utf-8")
    ro_dst.write_text("old", encoding="utf-8")
    os.chmod(ro_dst, stat.S_IREAD)
    dast_so._copy_root_file_cow(ro_src, ro_dst)

    stg_dir_tb = tmp_path / "stg_tb"
    (stg_dir_tb / ".deleted_files.json").mkdir(parents=True)
    tb_empty = dast_so._apply_deleted_tombstones(stg_dir_tb, sb_ns, sb_dir.resolve())  # type: ignore[arg-type]

    base = (tmp_path / "rep_base").resolve()
    base.mkdir()
    walk_d = tmp_path / "walk_d"
    (walk_d / "rep_dir").mkdir(parents=True)
    (walk_d / "keep.txt").write_text("ok", encoding="utf-8")
    (walk_d / "rep_file.txt").write_text("skip", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_so, "_is_reparse_entry", lambda p: getattr(p, "name", "") in ("rep_file.txt", "rep_dir", "bad_stg") or not isinstance(p, Path))
        rep_flags = (
            dast_so._is_blocked_reparse(types.SimpleNamespace(is_symlink=lambda: True, resolve=lambda: base / "ok.py"), base),  # type: ignore[arg-type]
            dast_so._is_blocked_reparse(types.SimpleNamespace(is_symlink=lambda: True, resolve=lambda: tmp_path / "out.py"), base),  # type: ignore[arg-type]
            dast_so._is_blocked_reparse(types.SimpleNamespace(is_symlink=lambda: False, resolve=lambda: base / "ok.py"), base),  # type: ignore[arg-type]
        )
        walked = [p.name for p in dast_so._iter_safe_walk_files(walk_d)]
        try:
            dast_so.snapshot_overlay_staging_to_nvme(tmp_path / "bad_stg", "l1")
            snap_err = ""
        except ValueError as exc:
            snap_err = str(exc)

    env_d, cmd_l, cov_p = dast_ep.DASTSandboxRunner()._prepare_env_and_cmd(types.SimpleNamespace(sandbox_dir=Path.cwd()), [sys.executable, "-c", "pass"], None, lambda _d: None, lambda _e: {})
    return {
        "ign": ign_hits,
        "cow_files": cow_files,
        "overlay": ("data/small.txt" in ov, "scripts/new.py" in ov, deleted, not (sb_dir / "scripts" / "old.py").exists(), ro_dst.read_text(encoding="utf-8"), tb_empty, dir_ok and dir_err),
        "reparse": (rep_flags, walked, "Symlink o junction" in snap_err),
        "clamp_prof": (
            dast_so._clamp_port_bounds(19000, 18000), dast_so._clamp_port_bounds(0, 19000), dast_so._clamp_port_bounds(1, 18000),
            dast_ep._is_builder_profile(" builder "), dast_ep._is_builder_profile("evaluator"),
            isinstance(env_d, dict) and isinstance(cmd_l, list) and str(cov_p).endswith("_nk_coverage_out.json"),
        ),
    }


def _run_c047_fe_and_fuzzer(tmp_path: Path) -> Dict[str, Any]:
    blocked_cmds = (
        "npm install lodash", "npm i -D vitest", "npm uninstall foo", "npm update bar", "npm audit fix",
        "npm ci", "yarn", "yarn add react", "pnpm add tsx", "rm -rf node_modules", "bash -c 'rm -rf node_modules'",
        'cmd /c "npm ci"', 'powershell -Command "npm install x"', "pwsh -c 'pnpm install'",
        "node -e=\"require('fs').rmSync('node_modules')\"", "node --eval 'npm install x'",
        "node -p=\"require('fs').unlinkSync('node_modules/x')\"", "npx --call='npm install'",
        'npx --call="npm install"', "npx -c 'npm ci'", "corepack yarn add pkg", "npm exec -- rm -rf node_modules", "npm dedupe",
        ["/bin/sh", "-c", "rm -rf node_modules/x"],
    )
    blk_cnt = 0
    for cmd in blocked_cmds:
        try:
            dast_so.assert_no_node_modules_mutation_cmd(cmd)
        except ValueError:
            blk_cnt += 1
    allow_ok = all(dast_so.assert_no_node_modules_mutation_cmd(c) is None for c in ("npm test", "npm run lint", "npx vitest run", "node -v", ["npm", "run", "build"]))

    proj = tmp_path / "fe_app"
    (proj / "src").mkdir(parents=True)
    (proj / "e2e" / "sub").mkdir(parents=True)
    (proj / "node_modules" / "dep").mkdir(parents=True)
    (proj / ".staging" / "lanes" / "l1" / "src").mkdir(parents=True)
    (proj / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8")
    (proj / "src" / "main.ts").write_text("export const v = 1;\n", encoding="utf-8")
    (proj / "src" / "skip.pyc").write_bytes(b"pyc")
    (proj / "node_modules" / "dep" / "i.js").write_text("1", encoding="utf-8")
    info_empty = dast_so.detect_frontend_project(proj)
    eval_empty = dast_so.evaluate_frontend_test_suite(proj, {}, 5.0, lambda *_a, **_k: None)["exit_code"]
    (proj / "e2e" / "a.spec.ts").write_text("test", encoding="utf-8")
    (proj / "e2e" / "sub" / "b.spec.ts").write_text("test", encoding="utf-8")
    eval_mut = dast_so.evaluate_frontend_test_suite(proj, {}, 5.0, lambda *_a, **_k: None, cmd_override=["npm", "install"])["exit_code"]
    eval_ok = dast_so.evaluate_frontend_test_suite(proj, {}, 5.0, lambda *_a, **_k: subprocess.CompletedProcess(args=[], returncode=0, stdout="ok", stderr=""))["passed"]

    dst, nm_dst = tmp_path / "shadow_dst", tmp_path / "nm_dst"
    dast_so._copy_frontend_project_tree(tmp_path / "missing_src", dst)
    dast_so._copy_frontend_project_tree(proj, dst)
    dast_so._copy_node_modules_isolated(proj / "node_modules", nm_dst)
    (proj / ".staging" / "lanes" / "l1" / "src" / "new.ts").write_text("new", encoding="utf-8")
    (proj / ".staging" / "lanes" / "l1" / ".deleted_files.json").write_text(json.dumps(["src/main.ts"]), encoding="utf-8")
    dast_so._apply_fe_staging_overlay(dst, tmp_path / "absent_stg")
    dast_so._apply_fe_staging_overlay(dst, dast_so._resolve_fe_staging_dir(proj, "l1", False, None))
    fe_stg_variants = (
        dast_so._resolve_fe_staging_dir(proj, "fe_default", False, proj / ".staging") == (proj / ".staging").resolve(),
        dast_so._resolve_fe_staging_dir(proj, "fe_cli", False, None) is None,
        dast_so._resolve_fe_staging_dir(proj, "fe_default", True, None) == (proj / ".staging"),
    )
    bad_pkg = tmp_path / "bad_pkg"
    bad_pkg.mkdir()
    (bad_pkg / "package.json").write_text("{bad", encoding="utf-8")
    bad_pkg_fe = dast_so.detect_frontend_project(bad_pkg)["is_frontend"]
    try:
        dast_so.remove_junction_safely(dst)
        junc_err = ""
    except ValueError as exc:
        junc_err = str(exc)

    cov_f = tmp_path / "cov.json"
    cov_f.write_text("{bad", encoding="utf-8")
    bad_tr = dast_ep._parse_coverage_traces(cov_f)
    bad_tot = dast_ep._read_dast_cov_totals(cov_f)
    cov_f.write_text(json.dumps([{"file_name": "b.py", "line_number": 2, "execution_count": 1}, {"file_name": "a.py", "line_number": 1, "execution_count": 3}]), encoding="utf-8")
    tr, stmts = dast_ep._parse_coverage_traces(cov_f)
    cov_raw = tmp_path / "cov_raw.json"
    cov_raw.write_text(json.dumps({"totals": {"covered_lines": 9, "num_statements": 10, "covered_branches": 4, "num_branches": 5, "percent_covered": 86.666}}), encoding="utf-8")
    junit_p = tmp_path / "j_par.xml"
    junit_p.write_text('<testsuite tests="2" failures="0" errors="0" skipped="0"/>', encoding="utf-8")
    par_ok = dast_ep._build_parallel_pytest_metrics({"rc": 0, "log_text": "2 passed in 0.1s", "duration_s": 0.1, "workers_used": 2}, junit_p, cov_json_path=cov_raw)
    par_to = dast_ep._build_parallel_pytest_metrics({"rc": 1, "log_text": "", "timed_out": True, "duration_s": 1.0}, tmp_path / "bad_j.xml")
    par_empty = dast_ep._build_parallel_pytest_metrics({"rc": 5, "log_text": "no tests ran", "duration_s": 0.1}, tmp_path / "bad_j.xml")
    cnt_dict = dast_ep._extract_non_pass_counts({"skipped": 1, "xfailed": 1, "deselected": 1, "failed": 1, "errors": 0}, 0)

    sb = tmp_path / "sb_ep"
    (sb / "sub").mkdir(parents=True)
    sub_e = sb / "sub" / "e.py"
    sub_e.write_text("x = 1\n", encoding="utf-8")
    (sb / "x.py").write_text("x = 1\n", encoding="utf-8")
    (sb / "entry.py").write_text("y = 1\n", encoding="utf-8")
    (sb / "helper_e").write_text("z = 1\n", encoding="utf-8")
    ext_d = tmp_path / "ext"
    ext_d.mkdir()
    seen_args: List[str] = []
    dast_ep._resolve_traced_entry_arg(sb, str(sb), lambda d, r: seen_args.append(r) or (d / r))
    dast_ep._resolve_traced_entry_arg(sb, str(sub_e), lambda d, r: seen_args.append(r) or (d / r))
    env_t: Dict[str, str] = {}
    cmd_t = dast_ep.build_traced_command(sb, [sys.executable, "-u", "-B", "entry.py", "--arg"], "x.py", True, env_t, cov_f)
    cmd_variants = (
        Path(dast_ep.build_traced_command(sb, [sys.executable], "x.py", True, env_t, cov_f)[4]).name,
        "-m" in dast_ep.build_traced_command(sb, [sys.executable, "-m", "mod"], "x.py", True, env_t, cov_f),
        Path(dast_ep.build_traced_command(sb, [sys.executable, "x.py", "--a"], "x.py", True, env_t, cov_f)[4]).name,
        Path(dast_ep.build_traced_command(sb, [sys.executable, "helper_e", "--b"], "x.py", True, env_t, cov_f)[4]).name,
        Path(dast_ep.build_traced_command(sb, [sys.executable, "../esc", "--c"], "x.py", True, env_t, cov_f)[4]).name,
        Path(dast_ep.build_traced_command(sb, [sys.executable, "miss", "--d"], "x.py", True, env_t, cov_f)[4]).name,
        Path(dast_ep.build_traced_command(sb, ["sub.py", "--z"], "x.py", True, env_t, cov_f)[4]).name,
    )

    async def _run_async() -> Tuple[bool, bool, int, bool]:
        class _P:
            def __init__(self, pid: int = 555, fail_k: bool = False) -> None:
                self.pid, self.returncode, self._fk = pid, 0, fail_k

            def kill(self) -> None:
                if self._fk:
                    raise ProcessLookupError("gone")

            async def wait(self) -> int:
                return 0

        async def _mk(*_a: Any, **_k: Any) -> _P:
            return _P()

        fake_aio = types.SimpleNamespace(subprocess=types.SimpleNamespace(PIPE=-1), create_subprocess_exec=_mk)
        jref: List[Optional[int]] = [None]
        p_ok = await dast_ep._spawn_win32_job_proc(fake_aio, ["py"], tmp_path, {}, 0, -3, jref, lambda: 7, lambda *_: True, lambda *_: True)
        err_cnt = 0
        for c_fn, a_fn, r_fn in (
            (lambda: None, lambda *_: True, lambda *_: True),
            (lambda: 7, lambda *_: False, lambda *_: True),
            (lambda: 7, lambda *_: True, lambda *_: False),
        ):
            try:
                await dast_ep._spawn_win32_job_proc(fake_aio, ["py"], tmp_path, {}, 0, -3, jref, c_fn, a_fn, r_fn)
            except RuntimeError:
                err_cnt += 1
        k_fail = await dast_ep._kill_proc_async_safe(_P(fail_k=True))
        fb_calls: List[int] = []
        with pytest.MonkeyPatch.context() as mp:
            fake_sub = types.SimpleNamespace(DEVNULL=-3, run=lambda *_a, **_k: (_ for _ in ()).throw(OSError("no tk")))
            fmap = {"sys": types.SimpleNamespace(platform="win32"), "subprocess": fake_sub, "_HAS_PSUTIL": False, "_terminate_process_tree_fallback": lambda p: fb_calls.append(p) or 0}
            mp.setattr(dast_ep, "_facade_attr", lambda n, d=None: fmap.get(n, d))
            dast_ep.DASTSandboxRunner()._kill_process_tree(proc=_P(pid=77))
        bad_ps = types.SimpleNamespace(Process=lambda _p: (_ for _ in ()).throw(RuntimeError("no ps")))
        ps_none = dast_ep._resolve_psutil_proc(True, bad_ps, 10)
        return await dast_ep._kill_proc_async_safe(None), await dast_ep._kill_proc_async_safe(p_ok), p_ok.pid, (err_cnt == 3 and k_fail is False and fb_calls == [77] and ps_none is None)

    return {
        "cmd_guard": (blk_cnt == len(blocked_cmds), allow_ok, dast_so.run_fe_shadow_cli_command(tmp_path, "npm install", as_json=True)),
        "fe_proj": (info_empty["empty_e2e_dir"], dast_so.detect_frontend_project(proj)["e2e_test_files_count"], eval_empty, eval_mut, eval_ok),
        "fe_ov": ((dst / "src" / "new.ts").is_file(), not (dst / "src" / "main.ts").exists(), (nm_dst / "dep" / "i.js").is_file(), dast_so.remove_junction_safely(tmp_path / "missing_j"), "non reparse" in junc_err, fe_stg_variants == (True, True, True) and not bad_pkg_fe),
        "cov": (stmts, [t.statement_id for t in tr], dast_ep._read_dast_cov_totals(cov_raw), dast_ep._cov_pct_from_totals({}, "x", "n", "d"), bad_tr == ([], []) and bad_tot == {} and dast_ep._cov_pct_from_totals({"pct": 91.5}, "pct", "n", "d") == 91.5 and cnt_dict == (2, 1, 1) and par_ok["passed"] and not par_to["passed"] and par_empty["no_tests_collected"]),
        "traced": (seen_args[-1], str(ext_d) not in dast_ep._resolve_sandbox_pythonpath(sb, f"{sub_e.parent}{os.pathsep}{ext_d}", True), Path(cmd_t[4]).resolve() == (sb / "entry.py").resolve(), cmd_t[5:], ast.parse(dast_ep._generate_trace_harness_script()) is not None, dast_ep._resolve_sandbox_pythonpath(sb, "", False) == str(sb) and cmd_variants == ("x.py", True, "x.py", "helper_e", "x.py", "x.py", "sub.py")),
        "async_job": asyncio.run(_run_async()),
    }


def _run_c047_dast_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Dict[str, Any]:
    dsr = load_nk_script_module("dast_sandbox_runner")
    p_dir = dast_pkg.resolve_dast_report_path(explicit_output=tmp_path)
    p_lane = dast_pkg.resolve_dast_report_path(tmp_path, lane_id="l_g4", repo_root=tmp_path)
    ok_p = dast_pkg.write_atomic_dast_report({"ok": True}, tmp_path, explicit_output=tmp_path / "out.json")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_pkg, "atomic_write_json", lambda *_a, **_k: (False, "reparse blocked"))
        try:
            dast_pkg.write_atomic_dast_report({"ok": False}, tmp_path, explicit_output=tmp_path / "fail.json")
            write_err = ""
        except OSError as exc:
            write_err = str(exc)

    poc = [
        dast_pkg.classify_poc_outcome(0, "", "", False, False),
        dast_pkg.classify_poc_outcome(1, "", "", True, False),
        dast_pkg.classify_poc_outcome(1, "ImportError: missing", "", False, False),
        dast_pkg.classify_poc_outcome(1, "", "AssertionError: fail", False, False),
    ]
    ns_bad = types.SimpleNamespace(verify_holdout=True, overlay_staging=None, profile="builder", json=False)
    rc_ho_bad = dast_pkg._prepare_verify_holdout_args(ns_bad, sys)
    err_ho = capsys.readouterr().err
    ns_ok = types.SimpleNamespace(verify_holdout=True, overlay_staging=None, profile="evaluator", json=False)
    rc_ho_ok = dast_pkg._prepare_verify_holdout_args(ns_ok, sys)
    kw = dast_pkg._build_overlay_call_kwargs(types.SimpleNamespace(staging_dir=str(tmp_path), profile="evaluator", verify_holdout=True, lane_id="l1"), tmp_path, 30.0)

    dast_pkg._check_shell_wrapper(["-c", "echo"], "sh -c echo")
    wrap_errs = 0
    for argv, raw in ((["-c", "npm", "install"], "sh -c npm install"), (["-c", "rm", "node_modules"], "sh -c rm node_modules")):
        try:
            dast_pkg._check_shell_wrapper(argv, raw)
        except ValueError:
            wrap_errs += 1

    ws_cli = tmp_path / "ws_cli_sc"
    (ws_cli / "scripts").mkdir(parents=True)
    (ws_cli / ".staging").mkdir(parents=True)
    (ws_cli / "nk_tracking").mkdir(parents=True)
    (ws_cli / "tests" / "evals").mkdir(parents=True)
    prod_sc = ws_cli / "scripts" / "p_sc.py"
    prod_sc.write_text("print('hi')\n", encoding="utf-8")
    ho_sc = ws_cli / "tests" / "evals" / "h.py"
    ho_sc.write_text("print('ho')\n", encoding="utf-8")
    ext_sc = tmp_path / "p_sc.py"
    ext_sc.write_text("print('ext')\n", encoding="utf-8")
    with dast_sfs.ShadowSandbox("sb_g4_cli_sc") as sb:
        rel_p, _ = dast_pkg._mount_script_into_overlay(sb, prod_sc, ws_cli, ws_cli / ".staging", "evaluator", dast_sfs.copy_script_package_context, dast_pkg._BUILDER_STRIP_PATHS)
        sb.write_file("p_sc.py", "existing")
        rel_ext_dup, _ = dast_pkg._mount_script_into_overlay(sb, ext_sc, ws_cli, ws_cli / ".staging", "evaluator", dast_sfs.copy_script_package_context, dast_pkg._BUILDER_STRIP_PATHS)
        try:
            dast_pkg._mount_script_into_overlay(sb, ho_sc, ws_cli, ws_cli / ".staging", "builder", dast_sfs.copy_script_package_context, dast_pkg._BUILDER_STRIP_PATHS)
            ho_err = ""
        except ValueError as exc:
            ho_err = str(exc)
    ext_sc2 = tmp_path / "ext_unique.py"
    ext_sc2.write_text("print('u')\n", encoding="utf-8")
    with dast_sfs.ShadowSandbox("sb_g4_cli_ext") as sb2:
        rel_ext_u, _ = dast_pkg._mount_script_into_overlay(sb2, ext_sc2, ws_cli, ws_cli / ".staging", "evaluator", dast_sfs.copy_script_package_context, dast_pkg._BUILDER_STRIP_PATHS)
    pp_eval = dast_pkg._compose_sandbox_pythonpath(tmp_path, [str(tmp_path)], ext_sc, "evaluator", False)
    stg_dir_res = dast_pkg._resolve_script_staging_dir(None, types.SimpleNamespace(staging_dir=str(tmp_path)))

    class _StubRunner:
        def __init__(self, _cfg: Any) -> None:
            pass

        async def run_in_sandbox(self, sb: Any, _cmd: Any, **_k: Any) -> dast_pkg.SandboxTelemetryReport:
            return dast_pkg.SandboxTelemetryReport(
                sandbox_id=sb.sandbox_id, sandbox_dir=str(sb.sandbox_dir), command=["py"],
                exit_code=0, duration_sec=0.01, peak_memory_bytes=0, timed_out=False,
                memory_exceeded=False, stdout="ok", stderr="", success=True,
            )

    out_poc = tmp_path / "poc_out.json"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_so, "run_fe_shadow_cli_command", lambda *_a, **_k: 7)
        rc_fe = dast_pkg.main(["--fe-cmd", "vitest", "--overlay-staging", str(tmp_path)])
        mp.setattr(dast_ep, "DASTSandboxRunner", _StubRunner)
        rc_sc_ov = dast_pkg.main(["--script", str(prod_sc), "--overlay-staging", str(ws_cli), "--profile", "evaluator", "--output", str(out_poc)])
        rc_sc_noov = dast_pkg.main(["--script", str(ext_sc2), "--profile", "builder", "--json"])
        rc_sc_bad_ov = dast_pkg.main(["--script", str(prod_sc), "--overlay-staging", str(tmp_path / "no_ov"), "--json"])
    rc_sc = dast_pkg.main(["--script", str(tmp_path / "missing_poc.py")])
    rc_ov_missing = dast_pkg.main(["--overlay-staging", str(tmp_path / "absent_ws"), "--json"])
    rc_empty = dast_pkg.main([])
    rc_facade = dsr.main([])
    capsys.readouterr()
    parsed = dsr._build_cli_parser().parse_args([])
    return {
        "reports": (p_dir.name.startswith("dast_report_"), "l_g4" in p_lane.name, ok_p.is_file(), "reparse blocked" in write_err),
        "poc": poc,
        "holdout_args": (rc_ho_bad, "evaluator" in err_ho, rc_ho_ok is None and ns_ok.overlay_staging is not None, kw["verify_holdout"], kw["lane_id"]),
        "shell": (dast_pkg._split_shell_quote_aware('"a\\" b" c'), dast_pkg._split_shell_quote_aware("'x y' z"), dast_pkg._split_shell_quote_aware('"abc\\'), wrap_errs),
        "main": (rc_fe, rc_sc, rc_ov_missing, rc_empty, parsed.profile, parsed.timeout),
        "script_cli": (
            rel_p == "scripts/p_sc.py", rel_ext_dup.startswith("_nk_poc_"), rel_ext_u == "ext_unique.py",
            "holdout" in ho_err, str(ext_sc.parent) in pp_eval, stg_dir_res == tmp_path.resolve(),
            rc_sc_ov == 0 and out_poc.is_file(), rc_sc_noov == 0, rc_sc_bad_ov == 1, rc_facade == 0,
        ),
    }


def _run_c048_holdout_and_audit(tmp_path: Path) -> Dict[str, Any]:
    prod, sb = tmp_path / "prod_hv", tmp_path / "sb_hv"
    for base in (prod, sb):
        (base / "tests").mkdir(parents=True)
        (base / "scripts").mkdir(parents=True)
        (base / "nk_tracking").mkdir(parents=True)
    (sb / "tests" / "test_ok.py").write_text("assert 1 == 1\n", encoding="utf-8")
    (sb / "tests" / "test_mod.py").write_text("assert 2 == 2\n", encoding="utf-8")
    (prod / "scripts" / "extra.py").write_text("E = 1\n", encoding="utf-8")
    (sb / "scripts" / "extra.py").write_text("E = 1\n", encoding="utf-8")
    ok_sha = dast_hv.compute_lf_sha256(sb / "tests" / "test_ok.py")
    bad_prof = dast_hv.verify_sandbox_holdouts(prod, sb, "builder", [], [])
    extra_map = {"extra.py": dast_hv.compute_lf_sha256(prod / "scripts" / "extra.py")}
    extra_comb = dast_hv.compute_combined_sha256(extra_map)
    (prod / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"target": "scripts", "files": extra_map, "combined_sha256": extra_comb}), encoding="utf-8")
    (sb / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"target": "scripts", "files": extra_map, "combined_sha256": "0" * 64}), encoding="utf-8")
    pair_res = dast_hv._load_and_compare_lock_pair("governance_lock.json", prod / "nk_tracking" / "governance_lock.json", sb / "nk_tracking" / "governance_lock.json")
    (sb / "nk_tracking" / "governance_lock.json").write_text(json.dumps({"target": "scripts", "files": extra_map, "combined_sha256": extra_comb}), encoding="utf-8")
    single_res = dast_hv._verify_single_lock_manifest("governance_lock.json", prod, sb, set(), set(), is_mandatory=True)

    sb_ext = tmp_path / "ext_sb"
    (sb_ext / "src_app").mkdir(parents=True)
    hub = tmp_path / "hub_h"
    (hub / ".agents" / "skills").mkdir(parents=True)
    (hub / "nk_genome").mkdir()
    (hub / "scripts").mkdir()
    (hub / "scripts" / "tensor_rsi.py").write_text("", encoding="utf-8")
    oh = tmp_path / "oh_d"
    (oh / "nested").mkdir(parents=True)
    empty_oh = dast_hv._has_nonempty_holdout_dir(oh)
    (oh / "nested" / "h.json").write_text("{}", encoding="utf-8")

    sast_f = tmp_path / "ast_guard.json"
    sast_miss = dast_ea._try_reuse_signed_sast_report(sast_f, tmp_path, None, None)["passed"]
    sast_f.write_text("{corrupt", encoding="utf-8")
    sast_corrupt = dast_ea._try_reuse_signed_sast_report(sast_f, tmp_path, None, None)["passed"]
    sast_f.write_text(json.dumps({"passed": True, "files_scanned": 12, "total_violations": 0, "sast_critical": 0}), encoding="utf-8")
    verdict = [(True, "OK")]
    reparse = [False]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_ea, "verify_report_payload", lambda *_a, **_k: verdict[0])
        mp.setattr(dast_ea, "is_reparse_entry", lambda _p: reparse[0])
        sast_ok = dast_ea._try_reuse_signed_sast_report(sast_f, tmp_path, None, None)
        verdict[0] = (False, "BAD_HMAC")
        sast_bad = dast_ea._try_reuse_signed_sast_report(sast_f, tmp_path, None, None)["passed"]
        verdict[0] = (True, "OK")
        reparse[0] = True
        sast_rep = dast_ea._try_reuse_signed_sast_report(sast_f, tmp_path, None, None)["passed"]

    sb_pt, bt_dir = tmp_path / "sb_pt", tmp_path / "bt_pt"
    (sb_pt / "tests").mkdir(parents=True)
    bt_dir.mkdir()
    ticks = iter([10.0, 12.5, 1.0, 2.0, 3.0, 4.0])
    fake_sub = lambda *_a, **_kw: types.SimpleNamespace(returncode=0, stdout="2 passed, 1 deselected", stderr="")
    fake_sys = types.SimpleNamespace(executable=sys.executable)
    fake_time = types.SimpleNamespace(perf_counter=lambda: next(ticks))
    r_ok = dast_ea._exec_sandbox_pytest_inner(sb_pt, bt_dir, {}, 5.0, fake_sub, fake_sys, fake_time, None, norm_prof="builder", stripped_holdouts=["tests/evals"])
    r_ev = dast_ea._exec_sandbox_pytest_inner(sb_pt, bt_dir, {}, 5.0, fake_sub, fake_sys, fake_time, None, norm_prof="evaluator", stripped_holdouts=["tests/evals"])

    ho_p: Dict[str, Any] = {}
    dast_ea._attach_holdout_verdict(ho_p, {"passed": True}, True)
    ws_sh = tmp_path / "ws_shadow"
    (ws_sh / "scripts").mkdir(parents=True)
    (ws_sh / "tests").mkdir(parents=True)
    (ws_sh / ".staging").mkdir(parents=True)
    (ws_sh / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (ws_sh / "tests" / "test_a.py").write_text("def test_a(): assert True\n", encoding="utf-8")
    fake_sub_ev = lambda *_a, **_kw: types.SimpleNamespace(returncode=0, stdout="2 passed in 0.1s", stderr="")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_ea, "verify_sandbox_holdouts", lambda *_a, **_k: {"executed": True, "passed": True})
        sh_res = dast_ea._run_shadow_session_body(
            ws_sh, ws_sh / ".staging", "evaluator", None, True, False, True, 5.0,
            dast_sfs.ShadowSandbox, fake_sub_ev, lambda: {}, fake_sys, types.SimpleNamespace(perf_counter=lambda: 1.0),
        )

    suite_e = tmp_path / "empty_suite"
    suite_e.mkdir()
    suite_bad = tmp_path / "bad_suite"
    suite_bad.mkdir()
    (suite_bad / "b.json").write_text("{", encoding="utf-8")
    req_sb = tmp_path / "req_sb"
    (req_sb / "nk_tracking").mkdir(parents=True)
    req_miss = dast_hv._check_required_holdout_assets(req_sb)
    (req_sb / "nk_tracking" / "oracle_lock.json").write_text("{", encoding="utf-8")
    req_corrupt = dast_hv._check_required_holdout_assets(req_sb)
    p_oh2, s_oh2 = tmp_path / "p_oh2", tmp_path / "s_oh2"
    p_oh2.mkdir()
    s_oh2.mkdir()
    (p_oh2 / "miss.json").write_text("{}", encoding="utf-8")
    (s_oh2 / "extra.json").write_text("{}", encoding="utf-8")
    oh_pair_errs = dast_hv._collect_holdout_pair_errors(p_oh2, s_oh2, True)
    no_oh_dir = tmp_path / "no_oh_ws"
    (no_oh_dir / "nk_tracking").mkdir(parents=True)
    no_oh_errs = dast_hv._check_oracle_holdout_assets(no_oh_dir, no_oh_dir)

    bad_lk = tmp_path / "bad_lk.json"
    bad_lk.write_text("{", encoding="utf-8")
    nd_lk = tmp_path / "nd_lk.json"
    nd_lk.write_text(json.dumps({"files": []}), encoding="utf-8")
    (sb / "nk_tracking" / "oracle_lock.json").write_text(json.dumps({"target": "tests", "files": {"test_ok.py": ok_sha}}), encoding="utf-8")
    sb_lk_valid = dast_hv._verify_sandbox_lock_entries(sb, set(), set())
    sb_lk_miss = dast_hv._verify_sandbox_lock_entries(tmp_path / "no_sb", set(), set())
    (sb / "nk_tracking" / "oracle_lock.json").write_text("{", encoding="utf-8")
    sb_lk_bad = dast_hv._verify_sandbox_lock_entries(sb, set(), set())
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dast_hv, "is_reparse_entry", lambda p: Path(p).name in ("rep_lk.json", "rep_f.py", "oracle_lock.json"))
        rep_lk_p = tmp_path / "rep_lk.json"
        rep_pres = dast_hv._check_lock_pair_presence("rep_lk.json", rep_lk_p, rep_lk_p, True)
        rep_rd = dast_hv._read_lock_dict_safe(rep_lk_p, "x")
        rep_ex = dast_hv._verify_prod_extra_lock("x.json", rep_lk_p, prod, {}, Path("."))
        rep_sb_lk = dast_hv._verify_sandbox_lock_entries(sb, set(), set())
        rep_pe = dast_hv._check_prod_extra_entries("g.json", prod.resolve(), Path("."), {"rep_f.py": "a" * 64}, "a" * 64)
        (sb / "nk_tracking" / "rep_lk.json").write_text("{}", encoding="utf-8")
        (prod / "nk_tracking" / "rep_lk.json").write_text("{}", encoding="utf-8")
    (prod / "nk_tracking" / "empty_files.json").write_text(json.dumps({"files": {}, "combined_sha256": "a" * 64}), encoding="utf-8")
    (sb / "nk_tracking" / "empty_files.json").write_text(json.dumps({"files": {}, "combined_sha256": "a" * 64}), encoding="utf-8")
    (prod / "nk_tracking" / "bad_pair.json").write_text("{", encoding="utf-8")
    (sb / "nk_tracking" / "bad_pair.json").write_text("{", encoding="utf-8")
    emp_res = dast_hv._verify_single_lock_manifest("empty_files.json", prod, sb, set(), set())
    bad_pair_res = dast_hv._verify_single_lock_manifest("bad_pair.json", prod, sb, set(), set())
    miss_opt_res = dast_hv._verify_single_lock_manifest("opt_miss.json", prod, sb, set(), set())
    (prod / "nk_tracking" / "oracle_lock.json").write_text(json.dumps({"target": "tests", "files": {"x.py": "0" * 64}, "combined_sha256": "0" * 64}), encoding="utf-8")
    o_errs: List[str] = []
    prod_lk_fail = dast_hv._verify_prod_lock_integrity("oracle_lock.json", prod / "nk_tracking" / "oracle_lock.json", prod, {}, Path("tests"), o_errs)
    return {
        "hv_locks": (bad_prof["passed"], len(pair_res[1]), single_res[0], single_res[4], dast_hv._overlaid_lock_result("tests/x.py")[2], dast_hv._missing_both_locks_result("x.json", True)[4]),
        "hv_entries": (
            dast_hv._check_single_locked_entry(sb, sb.resolve(), "../../esc.py", ok_sha, set(), set())[2][0].startswith("escaped_lock_path"),
            dast_hv._check_single_locked_entry(sb, sb.resolve(), "test_ok.py", ok_sha, set(), {"tests/test_ok.py"})[2],
            dast_hv._check_single_locked_entry(sb, sb.resolve(), "test_miss.py", ok_sha, set(), set())[2],
            dast_hv._check_single_locked_entry(sb, sb.resolve(), "test_mod.py", "0" * 64, set(), set())[2],
        ),
        "hv_repos": (dast_hv._is_full_hub_repo(hub), dast_hv._is_external_app_repo(sb_ext), dast_hv._is_external_app_repo(sb_ext, hub), empty_oh, dast_hv._has_nonempty_holdout_dir(oh), dast_hv._is_protected_holdout_path("tests/evals/x.json", False)),
        "ea_sast": (sast_miss, sast_ok["reused_sast_report"], sast_ok["files_checked"], sast_bad, sast_rep),
        "ea_pt": (r_ok["passed"], r_ok["duration_s"], r_ev["passed"], dast_ep._build_sandbox_pytest_args("builder", ["tests/evals"]), dast_ep._build_pytest_metrics(0, "... [100%]\n", "", 0.1)["tests_passed"]),
        "ea_cmd": (".staging" not in dast_ea._resolve_prod_ast_guard_path(staging_dir=hub / ".staging").parts, bool(dast_ea._single_proc_cov_args(hub, tmp_path, {}, True, tmp_path / "c.json")[0])),
        "hv_ea_edges": (
            not sast_corrupt and ho_p.get("f_holdout") == 0 and sh_res[6]["passed"],
            len(dast_hv._validate_suite_dir(tmp_path / "no_suite", False)) == 1,
            len(dast_hv._validate_suite_dir(suite_e, False)) == 1 and len(dast_hv._validate_suite_dir(suite_bad, False)) == 1,
            len(req_miss) >= 2 and len(req_corrupt) >= 1 and len(oh_pair_errs) >= 2 and len(no_oh_errs) == 1,
            dast_hv._resolve_lock_rel_target("oracle_lock.json", None, prod, sb) == Path("tests"),
            dast_hv._resolve_lock_rel_target("g.json", f"/z/{prod.name}", prod, sb) == Path("."),
            dast_hv._missing_both_locks_result("x.json", False)[4] is True,
            "Reparse" in str(rep_pres[3][0]) and rep_rd[0] is None and "Reparse" in str(rep_ex) and "Reparse" in str(rep_pe),
            dast_hv._load_and_compare_lock_pair("b.json", bad_lk, bad_lk)[0] is None,
            dast_hv._load_and_compare_lock_pair("nd.json", nd_lk, bad_lk)[0] is None,
            dast_hv._load_and_compare_lock_pair("nd.json", prod / "nk_tracking" / "governance_lock.json", bad_lk)[0] is None,
            dast_hv._check_prod_extra_entries("g.json", prod.resolve(), Path("."), {"miss.py": "a" * 64}, "a" * 64) is not None,
            "gov" in str(dast_hv._format_prod_extra_err("gov.json", {"passed": False, "status": "oracle_lock err"})),
            sb_lk_valid[0] == 1 and sb_lk_miss == (0, [], [], []) and len(sb_lk_bad[3]) == 1 and "Reparse" in str(rep_sb_lk[3][0]),
            emp_res[4] is False and bad_pair_res[4] is False and miss_opt_res[4] is True and prod_lk_fail is False and len(o_errs) == 1,
        ),
    }


def _run_c049_qbm_gate() -> Tuple[bool, bool, bool, bool]:
    from _internal.nk_hook_gate.shell_write_detector import _is_authorized_script_invocation
    from _internal.nk_hook_gate.write_gate import _seg_has_unauthorized_write

    ext_repo = r"G:\Il mio Drive\NK Proget\Locale\NK-Cloud-Platform"
    bl_file = ext_repo + r"\nk_tracking\quality_baseline.json"
    qbm = "scripts/quality_baseline_manager.py"
    ro_cmd = f'python -B -u {qbm} --check-only --file "{bl_file}" --json'
    mut_cmds = (
        f'python -B -u {qbm} --file "{bl_file}" --update',
        f'python -B -u {qbm} --check-only --update --file "{bl_file}"',
        f'python -B -u {qbm} --check-only --recalibrate --file "{bl_file}"',
        f'python -B -u {qbm} --check-only --allow-ratchet-down --file "{bl_file}"',
        f'python -B -u {qbm} update "{bl_file}" --check-only',
        f'python -B -u {qbm} recalibrate "{bl_file}" --check-only',
        f'python -B -u {qbm} upd "{bl_file}" --check-only',
        f'python -B -u {qbm} --check-only --live --file "{bl_file}" --out-report "%TEMP%\\out.json"',
        f'python -B -u {qbm} --check-only --live --file "{bl_file}" --out-r "%TEMP%\\out.json"',
        f'python -B -u {qbm} --check-only --live --out-report "{ext_repo}\\src_app\\pwn.json"',
        f'python -B -u {qbm} --check-only --up --file "{bl_file}"',
        f'python -B -u {qbm} --check-only --rec --file "{bl_file}"',
        f'python -B -u {qbm} --file "{bl_file}" --json',
    )
    return (
        _is_authorized_script_invocation(ro_cmd, WORKSPACE_ROOT),
        _seg_has_unauthorized_write(ro_cmd, WORKSPACE_ROOT),
        all(not _is_authorized_script_invocation(c, WORKSPACE_ROOT) for c in mut_cmds),
        all(_seg_has_unauthorized_write(c, WORKSPACE_ROOT) for c in mut_cmds),
    )


def _run_c049_tier_classification(tmp_path: Path) -> Dict[str, Any]:
    from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

    ext_root = tmp_path / "NK Proget" / "Locale" / "Sample-App"
    (ext_root / "src_app").mkdir(parents=True)
    tier_a = ["src_app/main.py", "components/Nav.tsx", "lib/util.ts", "pages/index.tsx", "public/logo.svg", "static/app.css", "assets/hero.png", "docs/guide.md", "active.json", ".gitignore"]
    tier_c = ["deploy/docker-compose.yml", "scripts/check_parity.py", ".github/workflows/ci_pre_beta.yml", "Dockerfile", "requirements.txt", "pytest.ini", "package.json", "next.config.mjs"]
    tier_b = ["nk_tracking/quality_baseline.json", "tests/test_app.py"]
    res_a = classify_staging_tier(ext_root, tier_a)
    res_c = classify_staging_tier(ext_root, tier_c)
    res_b = classify_staging_tier(ext_root, tier_b)
    return {
        "a": (res_a["effective_tier"], sorted(res_a["tier_a_paths"]) == sorted(tier_a), res_a["tier_b_paths"], res_a["tier_c_paths"]),
        "c": (res_c["effective_tier"], sorted(res_c["tier_c_paths"]) == sorted(tier_c)),
        "b": (res_b["effective_tier"], sorted(res_b["tier_b_paths"]) == sorted(tier_b)),
    }


def _run_c049_platform_runner(tmp_path: Path) -> Dict[str, Any]:
    from _internal.nk_common.isolated_test_runner import run_detached_pytest
    from _internal.platform_runner import run_pytest_isolated_with_cache
    from scripts import platform_runner as pr_mod

    captured: Dict[str, Any] = {}

    def _fake_runner(**kw: Any) -> Dict[str, Any]:
        captured.update(kw)
        return {"status": "PASS", "exit_code": 0, "success": True, "passed": 1, "failed": 0, "errors": 0, "skipped": 0, "deselected": 0, "duration_s": 0.1, "log_file": str(tmp_path / "run.log"), "tail": ""}

    ns_cov = types.SimpleNamespace(timeout=None, coverage=True, overlay_staging=False, lane_id=None, use_evidence_cache=False, no_cache=True, verify_holdout=False)
    run_pytest_isolated_with_cache(ns_cov, WORKSPACE_ROOT, ("tests/test_x.py",), ("-q",), _fake_runner)
    cov_pair = (captured["timeout_sec"], captured["coverage"])
    ns_nocov = types.SimpleNamespace(timeout=None, coverage=False, overlay_staging=False, lane_id=None, use_evidence_cache=False, no_cache=True, verify_holdout=False)
    run_pytest_isolated_with_cache(ns_nocov, WORKSPACE_ROOT, ("tests/test_x.py",), ("-q",), _fake_runner)
    nocov_pair = (captured["timeout_sec"], captured["coverage"])

    seen_args: Dict[str, Any] = {}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(pr_mod, "_run_pytest_isolated_cli", lambda a: (seen_args.update(vars(a)) or 0))
        rc = pr_mod.main(["--pytest-isolated", "--with-coverage"])
    return {"cov": cov_pair, "nocov": nocov_pair, "rc": rc, "seen_cov": seen_args.get("coverage"), "detached_ok": callable(run_detached_pytest)}


def test_c041_signature_preservation_and_validator() -> None:
    """[C-041] Verifica conservazione firme C1..C6, normalizzazioni PEP695/Union e anchor protetti."""
    res = _run_c041_signature_and_validator()
    assert res["rep_ok"] is True
    assert res["rep_bad"] == (False, {"SIGNATURE_MUTATION", "TYPE_MISMATCH", "UNAUTHORIZED_DELETION"})
    assert res["rep_del"] == "UNAUTHORIZED_DELETION"
    assert res["rep_syn"] == (False, "SYNTAX_ERROR")
    assert res["norms"] == ["int | None", "str | None", "list[str]", "str | None", "list[tuple[int, str]]", "bytes | None", "None"]
    assert res["ann_norms"] == ["int | None", "list[int]", "mod.List", "list", "", "int", None, "bad syntax("]
    assert res["sub_norm"] == "int | None"
    assert {"UNAUTHORIZED_DELETION", "SIGNATURE_MUTATION", "TYPE_MISMATCH"}.issubset(res["impl_vtypes"])
    assert res["pos_v"] == (1, True)
    assert res["pub_flags"] == [True, False, False, True, True, True]
    assert (res["anchor_ok"], res["counterpart_none"]) == (True, True)
    assert res["val_edges"] == (1, True, True, True, True, True, True, True, True, True)


def test_c041_signature_collector_and_reexports(tmp_path: Path) -> None:
    """[C-041] Verifica SignatureCollector, TYPE_CHECKING guards, catena re-export e catalogo Pydantic."""
    res = _run_c041_collector_and_reexports(tmp_path)
    assert (res["globals_ok"], res["sigs_ok"], res["inner_base"]) == (True, True, True)
    assert res["sig_detail"] == (["a"], ["c"], "args", "kw", False, True)
    assert res["pat_mw"] == ({"h"}, True, False, set(), {"x"}, {"y"})
    assert res["wildcard"] == (True, True, True, True)
    assert res["tc"] == (["typing", "keep_b", "keep_c", "keep_d", "keep_e", "keep_f"], (1, 1))
    assert res["reexport"] == (True, True, True)
    assert res["roots"] == (([], None), ([], None), 2, True, True)
    assert res["anc_target"] == (True, True, "a.py")
    assert res["cat"] == (1, 1, 1)
    assert res["stg_roots"] == (True, True, True, True, True, True, True, True, True)


def test_c042_legb_scope_walrus_and_unbound() -> None:
    """[C-042] Verifica integrita scope LEGB, walrus comprehension, match/try/class e post-del unbound."""
    res = _run_c042_legb_matrix()
    assert (res["valid"], res["match_ok"], res["pep695_ok"], res["class_ok"]) == ("", "", "", "")
    assert res["edges_ok"] == ""
    assert "after 'del x'" in res["post_del"]
    assert "UnboundLocalError" in res["unbound_local"]
    assert "augmented assignment" in res["aug_plain"]
    assert "augmented assignment" in res["aug_del"]
    assert "augmented assignment" in res["aug_after"]
    assert "Undefined name 'undef'" in res["aug_attr"]
    assert "missing_sym" in res["missing"]


def test_c042_scope_helpers_and_branch_merge() -> None:
    """[C-042] Verifica helper scope_checker, branch merge if/else, global/nonlocal e stmts_terminate."""
    res = _run_c042_scope_helpers()
    assert res["targets"] == {"a", "rest"}
    assert res["deleted"] == {"x", "y"}
    assert {"px", "py", "p", "h", "t", "kv", "mrest"}.issubset(res["pattern"])
    assert {"g1", "n1", "ps", "item", "w", "wal", "err", "nested"}.issubset(res["locals"][0]) and "hide" not in res["locals"][0] and res["locals"][1:] == ({"g1"}, {"n1"})
    assert res["globals_ok"] is True
    assert res["shared"] == (True, (True, True, False))
    assert res["if_merge"] == (["x"], True)
    assert (res["ta_viols"], res["ann_viols"], res["term"]) == (True, True, (True, False, (True, True, False, True)))


def test_c043_sast_evasion_calls_and_gaming() -> None:
    """[C-043] Verifica matrice evasione SAST, chiamate indirette, traversal, yaml, mock e SAST-GAMING."""
    res = _run_c043_calls_and_gaming()
    assert res["hits_ok"] is True
    assert res["clean_ok"] is True
    assert res["imp_flag"] is True
    assert res["banned_pair"] == (True, False)
    assert res["standalone_pair"] == (True, False)


def test_c043_sast_expr_eval_const_and_ops() -> None:
    """[C-043] Verifica folding costante, slice, truthy/falsy, traversal/env e namespace in sast_expr_eval."""
    res = _run_c043_expr_eval()
    assert res["int_mult"] == ((True, -3), "abab", None, ["ab", "", ""])
    assert res["collapse"] == (["a", "b"], ["ab"])
    assert res["truthy_falsy"] == (True, True, [False, False, True])
    assert res["cmp"] == ((True, True), (False, False))
    assert res["str_cases_ok"] is True
    assert res["op_edges"] is True
    assert res["trav_env"] == (True, True, False, "$env:TMP", None)
    assert res["ns_grant"] == (True, False, True, False, True, False, True, True, True, True, True, True)


def test_c043_sast_taint_sql_and_scope() -> None:
    """[C-043] Verifica taint SQL 1-hop/augassign/walrus, alias cycle, shadow eval e target context."""
    res = _run_c043_taint_sql()
    assert res["sql_kinds"] == ("%-formatting", ".format()", "string concatenation", None)
    assert res["scan_ok"] is True
    assert res["cleared"] is True
    assert res["taint"] == (True, None, None, "tainted variable")
    assert res["ctx"] == ("<target>", True, True, (True, True), False, True, False, "c1", "os.system")


def test_c044_quality_diff_ratchet_and_rules(tmp_path: Path) -> None:
    """[C-044] Verifica ratchet CC/nesting/silent-except, pure const eval, allowed-files e Grid-7 rules."""
    res = _run_c044_quality_ratchet(tmp_path)
    assert res["reg"] == (["QD-CC-REGRESSION", "QD-NESTING-REGRESSION", "QD-SILENT-EXCEPT"], 5, 0)
    assert res["lim"] == (True, [("QD-CC-LIMIT", "MEDIUM"), ("QD-NESTING-LIMIT", "MEDIUM"), ("QD-SILENT-EXCEPT", "HIGH")])
    assert res["syn"] == ("QD-SYNTAX-ERROR", "QD-SYNTAX-ERROR")
    assert (res["metrics_ok"], res["sil_cnt"], res["eval_ok"]) == (True, 2, True)
    assert res["rules_misc"] == (True, False, True, False, False, True, [], 2)
    assert res["creep"][0] == ("QD-SCOPE-CREEP", "rogue.txt") and res["creep"][1][0] == "QD-SCOPE-CREEP"
    assert res["tests_diff"] == ("QD-TAUTOLOGICAL-ASSERT", "QD-TEST-ASSERT-BUDGET", True, True)
    assert res["qd_extra"] == (True, True, True, True, True, True)


def test_c044_frontend_static_checker_lexer() -> None:
    """[C-044] Verifica lexer JS/TS/CSS (regex, template literal, commenti) e scan_frontend_code."""
    res = _run_c044_frontend_lexer()
    assert (res["stripped_ok"], res["cleaned2_ok"], res["jsx_xss"]) == (True, True, True)
    assert res["tokens"] == (None, None, ('"a\\"b//c"', 9), ("\n", 9), ("", 6, True), ("", 6, True))
    assert res["ignores"] == ([], [])
    assert res["ts_viols"] == ["FE-TS-BYPASS", "FE-DYNAMIC-EXEC"]
    assert res["css_viols"] == ["FE-CSS-UNSAFE-URL", "FE-INLINE-HEX"]
    assert res["diff_rep"] == (True, True, True)


def test_c045_anti_megatest_rules_and_fakes(tmp_path: Path) -> None:
    """[C-045][C-086] Verifica regole Anti-Megatest, BFS transitiva, spec mock cap e sovereign_fakes."""
    res = _run_c045_anti_megatest_and_fakes(tmp_path)
    assert res["canon"] == (True, False, True)
    assert res["all_rules"] is True
    assert res["exempt"] == (True, True, True)
    assert res["bfs"] == (True, True, True, True)
    assert res["mocks"] == (True, True, True, True, True, True)
    assert res["fakes"] == (12, 117, True, 1, "w4", True, True, True)


def test_c046_ast_guard_cli_and_max_loc(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-046][C-086] Verifica QD-INTERNAL-MAX-LOC, overlay CLI helpers, payload JSON e ast_guard.main."""
    res = _run_c046_cli_and_max_loc(tmp_path, capsys)
    assert res["paths_ok"] is True
    assert res["max_loc"] == (True, "QD-INTERNAL-MAX-LOC", 601, True)
    assert res["strips"] == ([], [], ["scripts", "x.py"])
    assert res["overlay"] == (True, True, True, 1, "FE-DYNAMIC-EXEC", True)
    assert res["helpers"] == (180, True, True, False, True, 1, True)
    assert res["cli"] == (1, False, 1, "IO_ERROR", 0, True, True)


def test_c047_sandbox_fs_confinement_and_triple_lock(tmp_path: Path) -> None:
    """[C-047] Verifica ShadowSandbox, confinamento, strip RO holdouts, cycle guard e triple-lock C6."""
    res = _run_c047_sandbox_fs(tmp_path)
    assert res["env"] == (True, True, "ok", "1")
    assert res["ids_paths"] == (4, 5, True)
    assert res["sb"] == (True, 2, True, True)
    assert res["tree"] == (1, True, True)
    assert res["cycle"] == (True, True)
    assert res["confine_utf8"] == (4, True, "ciao")
    assert res["c6"] == ("block", "http://127.0.0.1:19100", 6)
    assert res["flat_c6"] == (True, True, True, True, True)


def test_c047_win32_job_isolation_and_rss(tmp_path: Path) -> None:
    """[C-047] Verifica Toolhelp32 snapshot, Win32 JobObject limits, RSS cache e process tree fallback."""
    res = _run_c047_win32_job(tmp_path)
    assert res["pids"] == ({10}, {10}, {10, 20, 30}, True)
    assert res["fb"] == (2, [10, 10], [0.025])
    assert res["cfg"] == (True, True, False, True, False)
    assert res["lin"] == ((None, None), None, False, False, 0, 0)
    assert res["win"] == ((77, True, 1200), True, None, 4096, None)
    assert res["iso"] == (True, "TimeoutExpired", True, True)
    assert res["job_edges"] == (True, True, True, True, True, True)


def test_c047_staging_overlay_and_cow_guards(tmp_path: Path) -> None:
    """[C-047][C-086][C-087] Verifica ignore heavy/secrets, copy root COW, tombstones, reparse walk e port clamp."""
    res = _run_c047_staging_overlay(tmp_path)
    assert res["ign"] == ({"sessions", "handoff"}, {"sessions"}, {"big.bin"}, {".env", "k.pem", "x.key", "d.sqlite"})
    assert res["cow_files"] == (True, True, True, True, True)
    assert res["overlay"] == (True, True, ["scripts/old.py"], True, "new", [], True)
    assert res["reparse"] == ((False, True, True), ["keep.txt"], True)
    assert res["clamp_prof"] == ((18000, 28999), (18000, 28999), (1, 18000), True, False, True)


def test_c047_fe_shadow_and_fuzzer_helpers(tmp_path: Path) -> None:
    """[C-047][C-086][C-087] Verifica fe_cmd_guard, frontend project copy/overlay, coverage traces e traced_command."""
    res = _run_c047_fe_and_fuzzer(tmp_path)
    assert res["cmd_guard"] == (True, True, 2)
    assert res["fe_proj"] == (True, 2, 5, 2, True)
    assert res["fe_ov"] == (True, True, True, True, True, True)
    assert res["cov"] == (["a.py:1", "b.py:2"], ["a.py:1", "b.py:2"], {"statement_coverage_pct": 90.0, "true_branch_coverage_pct": 80.0, "combined_coverage_pct": 86.67}, 0.0, True)
    assert res["traced"] == ("sub/e.py", True, True, ["--arg"], True, True)
    assert res["async_job"] == (False, True, 555, True)


def test_c047_dast_cli_helpers_and_main_dispatch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[C-047] Verifica report path, atomic write fail-closed, PoC outcome, shell split e CLI main()."""
    res = _run_c047_dast_cli(tmp_path, capsys)
    assert res["reports"] == (True, True, True, True)
    assert res["poc"] == ["REFUTED", "EXPLOIT_CONFIRMED", "HARNESS_ERROR", "EXPLOIT_CONFIRMED"]
    assert res["holdout_args"] == (1, True, True, True, "l1")
    assert res["shell"] == (['a\\" b', "c"], ["x y", "z"], ["abc\\"], 2)
    assert res["main"] == (7, 1, 1, 0, "builder", 10.0)
    assert res["script_cli"] == (True, True, True, True, True, True, True, True, True, True)


def test_c048_holdout_verify_and_e2e_audit(tmp_path: Path) -> None:
    """[C-048][C-047] Verifica holdout_verify lock/tamper, SAST HMAC reuse e _exec_sandbox_pytest_inner."""
    res = _run_c048_holdout_and_audit(tmp_path)
    assert res["hv_locks"] == (False, 1, 1, True, ["overlaid_locked_holdout:tests/x.py"], False)
    assert res["hv_entries"] == (True, ["deleted_locked:tests/test_ok.py"], ["missing_locked:tests/test_miss.py"], ["modified_locked:tests/test_mod.py"])
    assert res["hv_repos"] == (True, True, False, False, True, True)
    assert res["ea_sast"] == (False, True, 12, False, False)
    assert res["ea_pt"] == (True, 2.5, False, ("-q", "--tb=short", "--import-mode=importlib", "-k", "not test_skill_evals_golden_set"), 3)
    assert res["ea_cmd"] == (True, True)
    assert res["hv_ea_edges"] == (True, True, True, True, True, True, True, True, True, True, True, True, True, True, True)


def test_c049_qbm_check_only_gate_and_mutating_denial() -> None:
    """[C-049] Consente quality_baseline_manager.py --check-only su repo esterno e nega mutazioni."""
    ro_auth, ro_unauth, mut_denied, mut_unauth = _run_c049_qbm_gate()
    assert ro_auth is True
    assert ro_unauth is False
    assert mut_denied is True
    assert mut_unauth is True


def test_c049_external_app_tier_classification(tmp_path: Path) -> None:
    """[C-049][S-ADR-04] Classifica TIER_A app, TIER_C infra/config e TIER_B baseline/tests su repo esterno."""
    res = _run_c049_tier_classification(tmp_path)
    assert res["a"] == ("TIER_A", True, [], [])
    assert res["c"] == ("TIER_C", True)
    assert res["b"] == ("TIER_B", True)


def test_c049_platform_runner_coverage_and_timeout_alias(tmp_path: Path) -> None:
    """[C-049] Verifica alias CLI --with-coverage -> coverage=True e timeout default 300.0s vs 180.0s."""
    res = _run_c049_platform_runner(tmp_path)
    assert res["cov"] == (300.0, True)
    assert res["nocov"] == (180.0, False)
    assert res["rc"] == 0
    assert res["seen_cov"] is True
    assert res["detached_ok"] is True
