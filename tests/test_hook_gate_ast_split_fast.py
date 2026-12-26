# [ROLE]: Zero-Mock branch tests for split nk_hook_gate AST guard and resolver modules.
"""Test Zero-Mock di ramo e regressione per i moduli AST splittati di nk_hook_gate."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

from _internal.nk_hook_gate import (
    ast_alias_guard,
    ast_env_secret_guard,
    ast_inline_call_targets,
    ast_inline_guard,
    ast_inline_tempfile,
    ast_mut_call_resolver,
)
from _internal.nk_hook_gate.shell_redaction import build_ast_symtab, resolve_ast_literals

_HUB_ROOT = Path(__file__).resolve().parents[1]


def _parse_first_call(code: str) -> ast.Call:
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Call):
            return node
    raise AssertionError(f"No ast.Call in {code!r}")


def _deny_for_target(tgt: ast.AST) -> dict[str, str] | None:
    if isinstance(tgt, ast.Constant) and isinstance(tgt.value, str):
        if tgt.value.startswith(".staging/"):
            return None
        return {"decision": "deny", "reason_code": "BLOCKED_TARGET", "target": tgt.value}
    return {"decision": "deny", "reason_code": "DYNAMIC_TARGET"}


@pytest.mark.parametrize(
    ("src", "expected"),
    [
        ("import os\nx = os.environ['ANTIGRAVITY_CSRF_TOKEN']", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nx = os.environ[b'ANTIGRAVITY_CSRF_TOKEN']", "CSRF_TOKEN_ACCESS_DENIED"),
        (
            "import os\nk = 'ANTIGRAVITY_' + 'CSRF_TOKEN'\nx = os.environ[k]",
            "CSRF_TOKEN_ACCESS_DENIED",
        ),
        ("import os\nx = os.environ[dyn_key]", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nx = 'ANTIGRAVITY_CSRF_TOKEN' in os.environ", "CSRF_TOKEN_ACCESS_DENIED"),
        (
            "from os import getenv as g\nx = g(key='ANTIGRAVITY_CSRF_TOKEN')",
            "CSRF_TOKEN_ACCESS_DENIED",
        ),
        ("import os\nx = os.getenv(**kw)", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nos.environ.update(**kw)", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nos.environ.update(ANTIGRAVITY_CSRF_TOKEN='1')", "CSRF_TOKEN_ACCESS_DENIED"),
        (
            "from os import putenv as pe\npe('ANTIGRAVITY_LS_ADDRESS', 'x')",
            "LS_ADDRESS_TAMPER_DENIED",
        ),
        ("import os\ndel os.environ['ANTIGRAVITY_LS_ADDRESS']", "LS_ADDRESS_TAMPER_DENIED"),
        (
            "import os\nos.environ['ANTIGRAVITY_LS_ADDRESS'] = 'http://x'",
            "LS_ADDRESS_TAMPER_DENIED",
        ),
        (
            "import os\nos.environ.update(ANTIGRAVITY_LS_ADDRESS='http://x')",
            "LS_ADDRESS_TAMPER_DENIED",
        ),
        ("import os\nd = os.environ.items\nd()", "ENV_DUMP_DENIED"),
        ("import os\nprint(vars(os.environ))", "ENV_DUMP_DENIED"),
        ("import os\nprint(dict(os.environ))", "ENV_DUMP_DENIED"),
        ("import os\nx = [*os.environ]", "ENV_DUMP_DENIED"),
        ("import os\nx = {**os.environ}", "ENV_DUMP_DENIED"),
        ("import os\nfor k in os.environ:\n    pass", "ENV_DUMP_DENIED"),
        ("from os import getenv as gg\nf = gg", "CSRF_TOKEN_ACCESS_DENIED"),
        ("import os\nf = os.environ.get", "CSRF_TOKEN_ACCESS_DENIED"),
    ],
)
def test_env_secret_guard_denies_csrf_ls_and_dumps(src: str, expected: str) -> None:
    tree = ast.parse(src)
    res = ast_env_secret_guard.check_csrf_env_read_or_dump(
        tree, symtab=build_ast_symtab(tree), resolve_lits_fn=resolve_ast_literals
    )
    assert res is not None
    assert res["reason_code"] == expected


def test_env_secret_guard_allows_benign_reads_and_key_helpers() -> None:
    ok_tree = ast.parse("import os\nprint(os.environ.get('PATH'))\nprint(os.environ['HOME'])")
    res = ast_env_secret_guard.check_csrf_env_read_or_dump(
        ok_tree, symtab=build_ast_symtab(ok_tree), resolve_lits_fn=resolve_ast_literals
    )
    assert res is None

    sym = build_ast_symtab(ast.parse("a = b'ANTIGRAVITY_CSRF_TOKEN'\nb = a\nc = 'SAFE'"))
    b_node = ast.parse("b", mode="eval").body
    c_node = ast.parse("c", mode="eval").body
    u_node = ast.parse("unknown_var", mode="eval").body
    assert ast_env_secret_guard._node_references_env_key(
        b_node, "antigravity_csrf_token", sym, None
    )
    assert not ast_env_secret_guard._node_references_env_key(
        c_node, "antigravity_csrf_token", sym, resolve_ast_literals
    )
    assert not ast_env_secret_guard._is_dynamic_or_csrf_key(ast.Constant(value="PATH"), sym, None)
    assert not ast_env_secret_guard._is_dynamic_or_csrf_key(c_node, sym, resolve_ast_literals)
    assert ast_env_secret_guard._is_dynamic_or_csrf_key(u_node, sym, resolve_ast_literals)


@pytest.mark.parametrize(
    "src",
    [
        "import os\nos.environ['NK_ALLOW_GOVERNANCE_OVERRIDE'] = '1'",
        "import os\nos.environ['NK_LANE_OWNER'] += 'x'",
        "import os\ndel os.environ['NK_TENSOR_MODE']",
        "import os\nos.environ.clear()",
        "import os\nos.putenv('NK_GOVERNANCE_TEST', '1')",
        "import os\nos.environ.update(NK_COMMIT_TRAIN_X='1')",
        "import os\nk = 'TEMP'\nos.environ.setdefault(k, 'x')",
    ],
)
def test_env_secret_guard_denies_gov_tamper(src: str) -> None:
    tree = ast.parse(src)
    res = ast_env_secret_guard.check_inline_env_tamper(
        tree, symtab=build_ast_symtab(tree), resolve_lits_fn=resolve_ast_literals
    )
    assert res is not None
    assert res["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"


def test_env_secret_guard_allows_model_profile_and_normal_key() -> None:
    tree = ast.parse("import os\nos.environ['NK_MODEL_PROFILE'] = 'fast'\nos.environ['FOO'] = '1'")
    assert ast_env_secret_guard.check_inline_env_tamper(tree) is None


def test_mut_call_resolver_extra_aliases_and_symtab_caps() -> None:
    src = (
        "import io as myio\n"
        "from codecs import open as copen\n"
        "from os import environ as env\n"
        "from io import FileIO as fio\n"
    )
    io_al, open_al, env_al = ast_mut_call_resolver.collect_ast_extra_aliases(ast.parse(src))
    assert {"myio"} <= io_al
    assert {"copen", "fio"} <= open_al
    assert "env" in env_al

    hops = ast_mut_call_resolver._MAX_SYMTAB_HOPS + 4
    chain_src = "\n".join(f"v{i} = v{i + 1}" for i in range(hops)) + f"\nv{hops} = safe_obj\n"
    chain_sym = build_ast_symtab(ast.parse(chain_src))
    v0 = ast.Name(id="v0", ctx=ast.Load())
    assert ast_mut_call_resolver._expr_references_alias(v0, chain_sym, {"os"}, set()) is True
    assert ast_mut_call_resolver._is_path_like_receiver(v0, chain_sym, {"path"}, set()) is True
    assert (
        ast_mut_call_resolver.symtab_binds_mut_fn(
            "v0", chain_sym, {"os"}, {"shutil"}, ("remove",), ("rmtree",), set()
        )
        is True
    )
    assert ast_mut_call_resolver.symtab_binds_open_fn(v0, chain_sym, ("io",), ("open",)) is True


def test_mut_call_resolver_cycles_and_benign_str_replace() -> None:
    cyc_src = "a = b\nb = a\nrm = os.remove\nrm2 = rm\nop = io.open\nop2 = op\n"
    cyc_sym = build_ast_symtab(ast.parse(cyc_src))
    assert not ast_mut_call_resolver._expr_references_alias(
        ast.Name(id="a", ctx=ast.Load()), cyc_sym, {"os"}, set()
    )
    assert ast_mut_call_resolver.symtab_binds_mut_fn(
        "rm2", cyc_sym, {"os"}, {"shutil"}, ("remove",), ("rmtree",), set()
    )
    assert not ast_mut_call_resolver.symtab_binds_mut_fn(
        "a", cyc_sym, {"os"}, {"shutil"}, ("remove",), ("rmtree",), set()
    )
    assert ast_mut_call_resolver.symtab_binds_open_fn(
        ast.Name(id="op2", ctx=ast.Load()), cyc_sym, ("io",), ("open",)
    )

    p_sym = build_ast_symtab(
        ast.parse("p = Path('a')\nnm = p.name\nq = p / 'b'\ns = p.read_text()")
    )
    cases = [
        ("nm.replace('a', 'b')", "nm", True),
        ("s.replace('a', 'b', 1)", "s", True),
        ("q.replace('a', 'b')", "q", False),
        ("p.with_name('x').replace('a', 'b')", "with_name", False),
        ("os.replace('a', 'b')", "os", False),
        ("nm.replace(*args)", "nm", False),
    ]
    for expr, base, expected in cases:
        got = ast_mut_call_resolver.is_benign_str_replace_call(
            _parse_first_call(expr), base, "replace", p_sym, {"os"}, {"shutil"}, {"path"}
        )
        assert got is expected, expr


def test_mut_call_resolver_v4_compat_and_shutil_dst_only() -> None:
    def _args_fn(n: ast.Call, lim: int, kws: tuple[str, ...]) -> list[ast.AST]:
        return list(n.args[:lim]) + [
            kw.value for kw in n.keywords if kw.arg is None or kw.arg in kws
        ]

    def _pm_fn(n: ast.Call, _fn: str) -> list[ast.AST]:
        return [n.func.value] if isinstance(n.func, ast.Attribute) else []

    sym = build_ast_symtab(ast.parse("import shutil as sh\ncp = sh.copy2\n"))
    cp_tgts = ast_alias_guard.resolve_call_mutation_targets_v4(
        _parse_first_call("cp('README.md', '.staging/out.md')"),
        "cp",
        "",
        sym,
        ("os",),
        ("shutil", "sh"),
        (),
        ("path",),
        ("unlink",),
        ("copy2", "unpack_archive"),
        _args_fn,
        _pm_fn,
    )
    assert cp_tgts is not None
    assert [t.value for t in cp_tgts if isinstance(t, ast.Constant)] == [".staging/out.md"]

    unp_tgts = ast_alias_guard.resolve_call_mutation_targets_v4(
        _parse_first_call("sh.unpack_archive('a.zip', extract_dir='scripts/x')"),
        "sh",
        "unpack_archive",
        sym,
        ("os",),
        ("shutil", "sh"),
        (),
        ("path",),
        ("unlink",),
        ("copy2", "unpack_archive"),
        _args_fn,
        _pm_fn,
    )
    assert unp_tgts is not None
    assert len(unp_tgts) == 2

    os_open_tgts = ast_alias_guard.resolve_call_mutation_targets_v4(
        _parse_first_call("os.open('scripts/x.py', 0)"),
        "os",
        "open",
        sym,
        ("os",),
        ("shutil",),
        (),
        ("path",),
        ("unlink",),
        (),
        _args_fn,
        _pm_fn,
    )
    assert os_open_tgts is not None


def test_mut_call_resolver_archive_sink_calls() -> None:
    arch_src = (
        "import zipfile as zf_mod, tarfile as tf_mod\n"
        "with zf_mod.ZipFile('scripts/a.zip', 'r') as zr:\n"
        "    zr.extractall('scripts/out')\n"
        "    zr.extract('m', path='scripts/out2')\n"
        "with zf_mod.ZipFile('scripts/b.zip', 'w') as zw:\n"
        "    zw.writestr('k', 'v')\n"
        "with tf_mod.open('scripts/c.tar.gz', 'r:gz') as tr:\n"
        "    tr.extract('m')\n"
        "with tf_mod.open('scripts/d.tar.gz', 'w:gz') as tw:\n"
        "    tw.add('x')\n"
        "zf_mod.ZipFile(mode='w')\n"
    )
    tree = ast.parse(arch_src)
    s_ctx = ast_alias_guard.collect_sink_aliases(tree)
    w_sym = ast_alias_guard.build_with_symtab(tree, build_ast_symtab(tree))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    ctor_hits = sum(ast_alias_guard.is_archive_ctor_call(c, w_sym, s_ctx) for c in calls)
    denials = [
        den
        for c in calls
        if (
            den := ast_mut_call_resolver._check_archive_sink_call(
                c,
                (
                    ast_mut_call_resolver._get_call_name(c)[1]
                    or ast_mut_call_resolver._get_call_name(c)[0]
                ).lower(),
                ast_mut_call_resolver._get_call_name(c)[1],
                w_sym,
                s_ctx,
                _deny_for_target,
            )
        )
        is not None
    ]
    assert ctor_hits == 5
    assert len(denials) == 8


def test_alias_guard_dangerous_sinks_dunders_and_imports() -> None:
    src = (
        "import subprocess as sp, importlib as imp, ctypes as ct, runpy as rp\n"
        "import linecache as lc, tokenize as tk, socket as sk, logging as lg\n"
        "from os import popen as op, startfile as sf\n"
        "eval('1')\nop('dir')\nsp.run(['echo'])\nimp.import_module('os')\n"
        "sf('calc.exe')\nct.CDLL('x')\nrp.run_path('x.py')\nlc.getline('a', 1)\n"
        "tk.open('a.py')\nsk.create_connection(('127.0.0.1', 80))\n"
        "lg.FileHandler('scripts/log.txt')\nlg.FileHandler()\n"
        "getattr(x, dyn_attr)\ngetattr(x, 'eval')\ngetattr(x, 'lower')\n"
        "obj.__subclasses__()\n"
    )
    tree = ast.parse(src)
    s_ctx = ast_alias_guard.collect_sink_aliases(tree)
    sym = build_ast_symtab(tree)
    dunders = [ast_alias_guard.check_dunder_escape_attr(n) for n in ast.walk(tree)]
    assert any(d is not None and d["reason_code"] == "DANGEROUS_PYTHON_SINK" for d in dunders)

    results = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            base, attr = ast_mut_call_resolver._get_call_name(node)
            results.append(
                ast_alias_guard.check_dangerous_sink_call(
                    node, base, attr, sym, ("os",), s_ctx, _deny_for_target
                )
            )
    assert sum(r is not None for r in results) == 14
    assert sum(r is None for r in results) == 2

    imp_src = (
        "import os as o, shutil as s\nfrom os import remove as rm\nfrom pathlib import Path as P"
    )
    os_al, sh_al, os_mut_al, path_al = ast_alias_guard.collect_ast_import_aliases(
        ast.parse(imp_src)
    )
    assert ("o" in os_al, "s" in sh_al, "rm" in os_mut_al, "p" in path_al) == (
        True,
        True,
        True,
        True,
    )
    sq_m, sq_c = ast_alias_guard.collect_sqlite_aliases(
        ast.parse("import sqlite3 as sq\nfrom sqlite3 import connect as sqc\n")
    )
    assert ("sq" in sq_m, "sqc" in sq_c) == (True, True)


def test_inline_tempfile_ctx_and_temp_expr_detection() -> None:
    src = (
        "import tempfile as tf\n"
        "from tempfile import gettempdir as gtd\n"
        "from math import sin as mkdtemp\n"
        "def shadowed_fn(): pass\n"
        "p = tf.gettempdir() + '/out.txt'\n"
        "q = os.environ['TEMP'] + '/a.txt'\n"
        "r = os.getenv('TMP') + '/b.txt'\n"
        "s = os.environ.get('TEMP') + '/c.txt'\n"
    )
    tree = ast.parse(src)
    sym = build_ast_symtab(tree)
    t_ctx = ast_inline_tempfile._collect_tempfile_ctx(tree, sym)
    t_mods, t_fns, shad = t_ctx
    assert ("tf" in t_mods, "gtd" in t_fns, "mkdtemp" in shad, "shadowed_fn" in shad) == (
        True,
        True,
        True,
        True,
    )
    hits = [
        ast_inline_tempfile._has_real_staging_or_tempfile_expr(
            ast.Name(id=v, ctx=ast.Load()), sym, t_ctx, set()
        )
        for v in ("p", "q", "r", "s")
    ]
    assert all(hits)
    assert ast_inline_tempfile._has_real_staging_or_tempfile_expr(
        ast.Constant(value=".staging/ok.txt"), sym, t_ctx, set()
    )
    assert not ast_inline_tempfile._has_real_staging_or_tempfile_expr(
        ast.parse("mkdtemp()", mode="eval").body, sym, t_ctx, set()
    )
    ok_dyn = ast_inline_tempfile._check_readonly_ast_target(
        ast.parse("tf.gettempdir() + '/ok.txt'", mode="eval").body, _HUB_ROOT, sym, temp_ctx=t_ctx
    )
    assert ok_dyn is None


@pytest.mark.parametrize(
    ("expr", "base", "attr", "expected_len"),
    [
        ("open('a.txt', 'r')", "open", "", 1),
        ("open('a.txt', 'w')", "open", "", 0),
        ("p.open('r')", "p", "open", 1),
        ("p.open('wb')", "p", "open", 0),
        ("Path.open('a.txt', 'r')", "Path", "open", 1),
        ("Path.open('a.txt', 'w')", "Path", "open", 0),
        ("p.read_text()", "p", "read_text", 1),
        ("Path.read_bytes('a.txt')", "Path", "read_bytes", 1),
        ("rt()", "rt", "", 1),
    ],
)
def test_inline_tempfile_extract_readonly_targets(
    expr: str, base: str, attr: str, expected_len: int
) -> None:
    ro_sym = build_ast_symtab(ast.parse("p = Path('a.txt')\nrt = p.read_text\n"))
    got = ast_inline_tempfile._extract_call_readonly_targets(
        _parse_first_call(expr),
        base,
        attr,
        ro_sym,
        ("os",),
        ("path",),
        ("io", "builtins"),
        ("open",),
    )
    assert len(got) == expected_len


def test_inline_tempfile_sensitive_readonly_denials() -> None:
    assert ast_inline_tempfile._joined_hints_sensitive([".gemini", "settings.json"], _HUB_ROOT)
    assert ast_inline_tempfile._joined_hints_sensitive(["oracle_holdout"], _HUB_ROOT)
    assert ast_inline_tempfile._joined_hints_sensitive(["localappdata", "nk_hub"], _HUB_ROOT)
    dyn_den = ast_inline_tempfile._check_readonly_ast_target(
        ast.Name(id="unknown", ctx=ast.Load()), _HUB_ROOT, {}
    )
    lit_den = ast_inline_tempfile._check_readonly_ast_target(
        ast.Constant(value="C:/Users/x/.gemini/settings.json"), _HUB_ROOT, {}
    )
    assert dyn_den is not None and dyn_den["reason_code"] == "EX06_READ_DENIED"
    assert lit_den is not None and lit_den["reason_code"] == "EX06_READ_DENIED"


def test_inline_tempfile_open_modes_and_unbound_path_helpers() -> None:
    assert ast_inline_tempfile._literal_str_from_node(_parse_first_call("Path('a.txt')")) == "a.txt"
    assert ast_inline_tempfile._resolve_ast_base_cand(_parse_first_call("Path('a.txt')"), None) == [
        "a.txt"
    ]
    modes = (
        ast_inline_tempfile._open_mode_from_call(_parse_first_call("open('a', **kw)")),
        ast_inline_tempfile._open_mode_from_call(_parse_first_call("open('a', dyn_m)")),
        ast_inline_tempfile._open_mode_from_call(_parse_first_call("open('a', mode='wb')")),
        ast_inline_tempfile._open_mode_from_call(_parse_first_call("open('a', mode=dyn_m)")),
    )
    assert modes == ("__dynamic__", "__dynamic__", "wb", "__dynamic__")
    fio_sym = build_ast_symtab(ast.parse("f = io.FileIO\np_cls = Path\n"))
    assert ast_inline_tempfile._is_strict_io_kind(ast.Name(id="f", ctx=ast.Load()), fio_sym, set())
    assert ast_inline_tempfile._is_unbound_path_call(
        _parse_first_call("p_cls.open('a', 'r')"), {"path"}, fio_sym
    )
    assert ast_inline_tempfile._path_open_targets(_parse_first_call("p.open('r')"), {"path"}) == []
    assert (
        len(ast_inline_tempfile._path_method_targets(_parse_first_call("p.rename('b')"), "rename"))
        == 2
    )
    assert (
        ast_inline_tempfile._resolve_open_io_targets(_parse_first_call("open('a', 'r')"), {}) == []
    )


@pytest.mark.parametrize(
    ("code", "base", "attr", "expected_len"),
    [
        ("w2('hi')", "w2", "", 1),
        ("po('w')", "po", "", 1),
        ("po('r')", "po", "", 0),
        ("unb('a', 'b')", "unb", "", 2),
        ("p.copy('.staging/b.txt')", "p", "copy", 2),
        ("d.copy()", "d", "copy", 0),
        ("sqlite3.connect('scripts/db.sqlite')", "sqlite3", "connect", 1),
        ("sqlite3.connect('')", "sqlite3", "connect", 1),
        ("sqlite3.connect()", "sqlite3", "connect", 1),
        ("shutil.unpack_archive('a.zip', 'scripts/out')", "shutil", "unpack_archive", 2),
    ],
)
def test_inline_call_targets_extract_mutations(
    code: str, base: str, attr: str, expected_len: int
) -> None:
    sym = build_ast_symtab(
        ast.parse(
            "from pathlib import Path\np = Path('.staging/a.txt')\n"
            "w = p.write_text\nw2 = w\npo = p.open\nunb = Path.rename\n"
        )
    )
    ctx = ast_inline_call_targets.CallMutationContext(
        _parse_first_call(code), base, attr, sym, ast_inline_call_targets.CallAliasBundle()
    )
    assert len(ast_inline_call_targets.extract_call_mutation_targets_ctx(ctx)) == expected_len


def test_inline_call_targets_2pc_write_allowed_and_dynamic_rules() -> None:
    for code, base, attr in (
        ("promote_staging_to_production()", "promote_staging_to_production", ""),
        ("eng.atomic_write('x')", "eng", "atomic_write"),
        ("engine_2pc.commit()", "engine_2pc", "commit"),
        ("getattr(m, 'win32_atomic_replace')", "getattr", ""),
    ):
        den = ast_inline_call_targets._check_inline_2pc_call(_parse_first_call(code), base, attr)
        assert den is not None and den["reason_code"] == "INLINE_2PC_FORBIDDEN"

    assert (
        ast_inline_call_targets._check_inline_2pc_call(
            _parse_first_call("print('ok')"), "print", ""
        )
        is None
    )
    allowed_flags = (
        ast_inline_call_targets._is_target_write_allowed(".staging/test_ok.txt", _HUB_ROOT),
        ast_inline_call_targets._is_target_write_allowed("scripts/pwn.py", _HUB_ROOT),
        ast_inline_call_targets._is_target_write_allowed(".staging/a.txt:ads", _HUB_ROOT),
        ast_inline_call_targets._is_target_write_allowed("NK Proget/Online/app.py", _HUB_ROOT),
    )
    assert allowed_flags == (True, False, False, False)

    lane_den = ast_inline_call_targets._deny_dynamic_hint_rule(
        [".staging/lanes/x", "dyn"], ".staging/lanes/x dyn"
    )
    leaf_den = ast_inline_call_targets._deny_dynamic_hint_rule(
        ["C:/Antigravity/NK_Cabina/state"], "c:/antigravity/nk_cabina/state", is_leaf=True
    )
    onl_den = ast_inline_call_targets._deny_dynamic_hint_rule(
        ["NK Proget/Online/a"], "nk proget/online/a"
    )
    assert lane_den is not None and lane_den["reason_code"] == "LANE_OWNERSHIP_DENIED"
    assert leaf_den is not None and leaf_den["reason_code"] == "LEAF_CABINA_WRITE_DENIED"
    assert onl_den is not None and onl_den["decision"] == "deny"


@pytest.mark.parametrize(
    ("src", "code"),
    [
        ("def broken(:", "PYTHON_AST_SYNTAX_ERROR"),
        ("import subprocess\nsubprocess.run(['echo'])", "INLINE_2PC_FORBIDDEN"),
        ("from . import local_mod", "INLINE_2PC_FORBIDDEN"),
        ("from os import promote_staging_to_production", "INLINE_2PC_FORBIDDEN"),
        ("class C:\n    import json\n", "INLINE_2PC_FORBIDDEN"),
        ("import os\nos.environ.clear()", "UNAUTHORIZED_GOVERNANCE_OVERRIDE"),
        ("import os\ne = os.environ\ne.popitem()", "UNAUTHORIZED_GOVERNANCE_OVERRIDE"),
        ("from pathlib import Path\nPath('scripts/pwn.py').write_text('x')", None),
        (
            "from pathlib import Path\nPath('.staging/lanes/other_lane/a.py').write_text('x')",
            "LANE_OWNERSHIP_DENIED",
        ),
        ("x = ().__class__.__bases__", "DANGEROUS_PYTHON_SINK"),
        ("import os\nos.chdir('..')", None),
    ],
)
def test_inline_guard_denies_escape_and_mutation_payloads(src: str, code: str | None) -> None:
    res = ast_inline_guard.inspect_python_source_mutations(
        src, _HUB_ROOT, conv_id="test_conv_no_lane"
    )
    assert res is not None
    assert res["decision"] == "deny"
    if code is not None:
        assert res.get("reason_code") == code


def test_inline_guard_cabina_and_write_allow_branches(tmp_path: Path) -> None:
    cab_root = tmp_path / "NK_Cabina"
    cab_root.mkdir()
    (cab_root / ".cabina_control_plane").write_text("1", encoding="utf-8")
    cab_git = ast_inline_guard.inspect_python_source_mutations(
        "import os\nos.environ['GIT_DIR'] = 'x'", cab_root
    )
    cab_mod = ast_inline_guard.inspect_python_source_mutations("import sqlite3", cab_root)
    cab_dyn = ast_inline_call_targets._classify_dynamic_ast_hints(
        ast.Name(id="dyn", ctx=ast.Load()), {}, project_root=cab_root
    )
    cab_lit = ast_inline_call_targets._deny_disallowed_ast_literal("cabina.py", cab_root)
    assert cab_git is not None and cab_git["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    assert cab_mod is not None and cab_mod["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert cab_dyn is not None and cab_dyn["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert cab_lit["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    flags = (
        ast_inline_call_targets._is_target_write_allowed("   ", _HUB_ROOT),
        ast_inline_call_targets._is_target_write_allowed("scratch/tmp_ok.txt", _HUB_ROOT),
        ast_inline_call_targets._is_target_write_allowed("cabina.py", cab_root),
    )
    assert flags == (True, True, False)


def test_inline_guard_benign_and_compat_wrappers() -> None:
    assert ast_inline_guard.inspect_python_source_mutations("   ", _HUB_ROOT) is None
    benign = (
        "import shutil\nshutil.copy('README.md', '.staging/copied_readme.md')\n"
        "x = 'abc'.replace('a', 'z')\n"
    )
    assert ast_inline_guard.inspect_python_source_mutations(benign, _HUB_ROOT) is None

    call = _parse_first_call("Path('scripts/a.py').write_text('x')")
    assert len(ast_inline_guard._extract_call_mutation_targets(call, "Path", "write_text")) == 1
    assert (
        len(
            ast_inline_guard._extract_fallback_mutation_targets(
                call, "path", "write_text", "write_text", None, ("os",), {"path"}
            )
        )
        == 1
    )
    aliases_t = (
        {"os"},
        {"shutil"},
        set(),
        {"path"},
        frozenset(("io",)),
        frozenset(("open",)),
        (frozenset(("sqlite3",)), frozenset()),
    )
    s_den = ast_inline_guard._inspect_single_call_node(
        call,
        _HUB_ROOT,
        "conv",
        {},
        {},
        aliases_t,
        ({"tempfile"}, {"gettempdir"}, set()),
        ast_alias_guard.collect_sink_aliases(ast.parse("")),
        _deny_for_target,
    )
    assert s_den is not None and s_den["decision"] == "deny"


def test_inline_guard_script_file_ast_branches(tmp_path: Path) -> None:
    assert ast_inline_guard.inspect_script_file_ast("", _HUB_ROOT) is None
    assert ast_inline_guard.inspect_script_file_ast(str(tmp_path / "missing.py"), _HUB_ROOT) is None

    ok_script = tmp_path / "ok_script.py"
    ok_script.write_text("x = 'hello'.replace('h', 'j')\n", encoding="utf-8")
    assert ast_inline_guard.inspect_python_script_file(str(ok_script), _HUB_ROOT) is None

    bad_script = tmp_path / "bad_script.py"
    bad_script.write_text(
        "from pathlib import Path\nPath('scripts/evil.py').write_text('1')\n", encoding="utf-8"
    )
    bad_res = ast_inline_guard.inspect_script_file_ast(str(bad_script), _HUB_ROOT)
    assert bad_res is not None and bad_res["decision"] == "deny"

    sub_dir = tmp_path / "dir_not_file"
    sub_dir.mkdir()
    dir_res = ast_inline_guard.inspect_script_file_ast(str(sub_dir), _HUB_ROOT)
    assert dir_res is not None and dir_res["reason_code"] == "SCRIPT_AST_UNREADABLE"

    big_script = tmp_path / "big_script.py"
    big_script.write_bytes(b"#" * (ast_inline_guard._MAX_SCRIPT_AST_BYTES + 16))
    big_res = ast_inline_guard.inspect_script_file_ast(str(big_script), _HUB_ROOT)
    assert big_res is not None and big_res["reason_code"] == "SCRIPT_AST_SIZE_LIMIT_EXCEEDED"

    bad_utf8 = tmp_path / "bad_utf8.py"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x00invalid")
    enc_res = ast_inline_guard.inspect_script_file_ast(str(bad_utf8), _HUB_ROOT)
    assert enc_res is not None and enc_res["reason_code"] == "SCRIPT_AST_UNREADABLE"


def test_r1_ast_starred_boolop_and_shutil_src_ex06_denials(tmp_path: Path) -> None:
    """Regression tests for R1-SEC-01..04 fail-closed AST write and EX-06 read guards."""
    ws = tmp_path / "hub_r1"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging").mkdir()
    # R1-SEC-01: shutil.copy(*p) must deny fail-closed
    c1 = "import shutil; p=('.staging/a.py', 'scri'+'pts/t.py'); shutil.copy(*p)"
    r1 = ast_inline_guard.inspect_python_source_mutations(c1, ws)
    assert r1 is not None and r1["decision"] == "deny"
    # R1-SEC-02: zipfile.ZipFile(*a) must treat mode as __dynamic__ and deny
    c2 = "import zipfile; a=('scri'+'pts/t.py', 'w'); zipfile.ZipFile(*a).close()"
    r2 = ast_inline_guard.inspect_python_source_mutations(c2, ws)
    assert r2 is not None and r2["decision"] == "deny"
    # R1-SEC-03: BoolOp / IfExp with '.staging/' decoy must not bypass dynamic guard
    c3 = "[open(x or '.staging/a', 'w').write('x') for x in ('scri'+'pts/t.py',)]"
    c3b = "[open(x if x else '.staging/a').read() for x in ('nk_tracking/oracle_holdout/x',)]"
    r3 = ast_inline_guard.inspect_python_source_mutations(c3, ws)
    r3b = ast_inline_guard.inspect_python_source_mutations(c3b, ws)
    assert r3 is not None and r3["decision"] == "deny"
    assert r3b is not None and r3b["decision"] == "deny"
    # R1-SEC-04: shutil.copy EX-06/holdout src into .staging must deny; benign copy allowed
    c4 = "import shutil; shutil.copy('nk_tracking/oracle_holdout/s.txt', '.staging/leak.txt')"
    r4 = ast_inline_guard.inspect_python_source_mutations(c4, ws)
    assert r4 is not None and r4["decision"] == "deny"
    c4_ok = "import shutil; shutil.copy('README.md', '.staging/readme.md')"
    assert ast_inline_guard.inspect_python_source_mutations(c4_ok, ws) is None
    c4_copy = "d = {'a': 1}; y = d.copy()"
    assert ast_inline_guard.inspect_python_source_mutations(c4_copy, ws) is None


def test_r2_ast_indirection_subscript_starred_path_and_open_star(tmp_path: Path) -> None:
    """Regression tests for R2 Slot #2: IfExp, Subscript, Starred Path, open(*)."""
    ws = tmp_path / "hub_r2"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging").mkdir()
    cases = (
        "[(p := (x if x else '.staging/a'), open(p, 'w').write('x')) "
        "for x in ('scri'+'pts/t.py',)]",
        "[(p := (x if x else '.staging/a'), open(p).read()) "
        "for x in ('nk_trac'+'king/oracle_hol'+'dout/x',)]",
        "[open((x, '.staging/a')[0], 'w').write('x') for x in ('scri'+'pts/t.py',)]",
        "import shutil; from pathlib import Path; "
        "shutil.copytree(*Path('.staging/scripts').parts, dirs_exist_ok=True)",
        "import zipfile; from pathlib import Path; "
        "zipfile.ZipFile(*Path('.staging/xw').name).close()",
        "from pathlib import Path; open(*Path('.staging/xw').name).write('x')",
    )
    for code in cases:
        res = ast_inline_guard.inspect_python_source_mutations(code, ws)
        assert res is not None and res["decision"] == "deny", f"Expected deny for: {code}"


def test_r3_dynamic_mode_ro_decoy_binding_and_anchor_stripping(tmp_path: Path) -> None:
    """Regression tests for R3: dynamic mode EX-06 RO, decoy bindings, Mult/Mod/f-spec."""
    ws = tmp_path / "hub_r3"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging").mkdir()
    assert ast_inline_tempfile._is_write_only_open_mode("__dynamic__") is False
    cases = (
        "open('scratch/.env', *('r',)).read()",
        "m='r'; open('scratch/oracle_lock_holdout.json', m).read()",
        "[(p := '.staging/a', p := x, open(p, 'w').write('x')) for x in ('scri'+'pts/t.py',)]",
        "[open(x + '.staging/a' * 0, 'w').write('x') for x in ('scri'+'pts/t.py',)]",
        "[open(f\"{x}{'.staging/a':.0s}\", 'w').write('x') for x in ('scri'+'pts/t.py',)]",
        "from pathlib import Path; "
        "[open(Path('.staging/a') / x, 'w').write('x') for x in ('C:/p/s.py',)]",
        "import os; [open(os.path.join('.staging/a', x), 'w').write('x') for x in ('../s.py',)]",
    )
    for code in cases:
        res = ast_inline_guard.inspect_python_source_mutations(code, ws)
        assert res is not None and res["decision"] == "deny", f"Expected deny for: {code}"


def test_r4_ast_unbound_method_resolve_and_5bind_truncation(tmp_path: Path) -> None:
    """Regression tests for R2-SEC-01..04, W4A-R2-P0-01, 5-tuple, and depth-6."""
    ws = tmp_path / "hub_r4"
    (ws / "scripts").mkdir(parents=True)
    (ws / ".staging").mkdir()
    cases = (
        "from pathlib import Path; p=Path('scri'+'pts/t.py').resolve(); "
        "open(Path('.staging/a')/p,'w').write('x')",
        "from pathlib import Path; open(Path('.staging/a')/str('C:/p/s.py'),'w').write('x')",
        "import tempfile; from pathlib import Path; "
        "(Path(tempfile.gettempdir())/('C:/p/'+'s.py')).write_text('x')",
        "import os; copy=os.remove; copy('scripts/t.py')",
        "from pathlib import Path; w=Path('.staging/a').write_text; "
        "w=Path('scripts/a.py').write_text; w('x')",
        "from pathlib import Path; r=Path('README.md').read_text; "
        "r=Path('nk_tracking/oracle_holdout/x').read_text; r()",
        "open(('.staging/a','.staging/b','.staging/c','.staging/d',"
        "'scri'+'pts/t.py')[4]+'','w').write('x')",
        "d='scri'+'pts/t.py'; c=d; b=c; a='.staging/a' if 0 else b; open(a,'w').write('x')",
    )
    for code in cases:
        res = ast_inline_guard.inspect_python_source_mutations(code, ws)
        assert res is not None and res["decision"] == "deny", f"Expected deny for: {code}"
