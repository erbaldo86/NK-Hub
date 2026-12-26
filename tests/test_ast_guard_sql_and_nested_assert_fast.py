# -*- coding: utf-8 -*-
"""Zero-Mock positive & negative tests for static SQL safety and invoked nested test helpers."""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Any, List, Tuple

import pytest

HUB_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "scripts" / "_internal").is_dir()
)
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.ast_guard_validator.assert_tautology_rules import find_test_assert_issues
from _internal.ast_guard_validator.sast_checker import SASTConstructChecker

pytestmark = pytest.mark.fast


def _scan_sql_viols(src: str) -> List[Any]:
    checker = SASTConstructChecker(target_file="src_app/storage/repo.py", is_test_file=False)
    checker.visit(ast.parse(src))
    return [v for v in checker.violations if v.symbol_name in ("execute", "executemany")]


def _assert_issues(src: str) -> List[Tuple[str, int, str]]:
    mod = ast.parse(src)
    fn_node = mod.body[0]
    if not isinstance(fn_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        raise TypeError("Expected FunctionDef or AsyncFunctionDef at top level")
    return find_test_assert_issues(fn_node, True)


def test_sql_safe_const_column_fstrings_and_triggers() -> None:
    src = (
        "_COLS = 'id, tenant_id, status'\n"
        "_NEW_EXPR = \"new.a || ' ' || new.b\"\n"
        "_SELECT_SQL = f'SELECT {_COLS} FROM jobs WHERE id = ?'\n"
        "_INSERT_SQL = f'INSERT INTO jobs ({_COLS}) VALUES (?, ?, ?)'\n"
        "_TRG_SQL = (\n"
        "    'CREATE TRIGGER trg AFTER UPDATE ON jobs '\n"
        "    f'BEGIN INSERT INTO jobs_fts VALUES (new.id, {_NEW_EXPR}); END;'\n"
        ")\n"
        "def run_queries(conn, row, rows):\n"
        "    conn.execute(_SELECT_SQL, (row[0],))\n"
        "    conn.execute(_INSERT_SQL, row)\n"
        "    conn.execute(_TRG_SQL)\n"
        "    conn.execute(f'SELECT {_COLS} FROM jobs ORDER BY id ASC')\n"
        "    conn.executemany(f'INSERT OR IGNORE INTO jobs ({_COLS}) VALUES (?, ?, ?)', rows)\n"
    )
    assert _scan_sql_viols(src) == []


def test_sql_safe_ternary_const_branches_and_concat() -> None:
    src = (
        "def load_client(conn, cid, include_deleted, cols):\n"
        "    sql = 'SELECT 1 FROM clients WHERE id = ?' + (\n"
        "        '' if include_deleted else ' AND deleted_at IS NULL'\n"
        "    )\n"
        "    conn.execute(sql, (cid,))\n"
        "    rit = ', next_followup_at, pinned_note' if 'pinned_note' in cols else ''\n"
        "    mc = 'module_code' if 'module_code' in cols else \"'' AS module_code\"\n"
        "    exp = 'expires_at' if 'expires_at' in cols else 'NULL AS expires_at'\n"
        "    c_sql = f'SELECT id{rit} FROM clients WHERE id = ?' + (\n"
        "        '' if include_deleted else ' AND deleted_at IS NULL'\n"
        "    )\n"
        "    conn.execute(c_sql, (cid,))\n"
        "    conn.execute(f'SELECT tenant_id, {mc}, {exp} FROM entitlements')\n"
    )
    assert _scan_sql_viols(src) == []


def test_sql_safe_clause_lists_nested_joins_and_placeholders() -> None:
    src = (
        "_COLS = 'sent_id, subject'\n"
        "def query_all(conn, tid, emails, ids, count):\n"
        "    clauses = ['1=1']\n"
        "    if tid:\n"
        "        clauses.append('tenant_id = ?')\n"
        "    clauses.extend(['status = ?'])\n"
        "    clauses.insert(0, 'deleted_at IS NULL')\n"
        "    clauses += ['archived = 0']\n"
        "    where_sql = ' AND '.join(clauses)\n"
        "    conn.execute(f'SELECT COUNT(*) FROM sent WHERE {where_sql}', (tid,))\n"
        "    conn.execute(f'SELECT {_COLS} FROM sent WHERE {where_sql} LIMIT ?', (tid, 50))\n"
        "    match_parts = []\n"
        "    for _addr in sorted(emails):\n"
        "        match_parts.append('LOWER(rcpt) LIKE ?')\n"
        "    outer = [f\"({' OR '.join(match_parts)})\"]\n"
        "    if tid:\n"
        "        outer.append('tenant_id = ?')\n"
        "    sql = f\"SELECT {_COLS} FROM sent WHERE {' AND '.join(outer)} ORDER BY id DESC\"\n"
        "    conn.execute(sql, ())\n"
        "    ph1 = ','.join('?' for _ in ids)\n"
        "    ph2 = ','.join(['?'] * len(ids))\n"
        "    ph3 = ', '.join(['?' for _ in ids])\n"
        "    ph4 = ', '.join(('?',) * count)\n"
        "    ph5 = ' AND '.join(f'{col} = ?' for col in ('a', 'b'))\n"
        "    conn.execute(f'SELECT * FROM t WHERE id IN ({ph1})', ids)\n"
        "    conn.execute(f'DELETE FROM t WHERE id IN ({ph2})', ids)\n"
        "    conn.execute(f'SELECT * FROM t WHERE id IN ({ph3})', ids)\n"
        "    conn.execute(f'SELECT * FROM t WHERE id IN ({ph4})', ids)\n"
        "    conn.execute(f'SELECT * FROM t WHERE {ph5}', ids)\n"
    )
    assert _scan_sql_viols(src) == []


def test_sql_safe_const_tuple_loop_and_both_branch_assignments() -> None:
    src = (
        "_MIG_COLS = (\n"
        "    ('operative_address', \"TEXT NOT NULL DEFAULT ''\"),\n"
        "    ('deleted_at', 'TEXT DEFAULT NULL'),\n"
        ")\n"
        "def upgrade(conn, existing, flag):\n"
        "    for col_name, col_ddl in _MIG_COLS:\n"
        "        if col_name not in existing:\n"
        "            conn.execute(f'ALTER TABLE clients ADD COLUMN {col_name} {col_ddl};')\n"
        "    if flag:\n"
        "        clause = 'role = ?'\n"
        "    else:\n"
        "        clause = 'status = ?'\n"
        "    conn.execute(f'SELECT * FROM clients WHERE {clause}', ('x',))\n"
        "    sql = 'SELECT * FROM clients WHERE 1=1'\n"
        "    if flag:\n"
        "        sql += ' AND active = 1'\n"
        "    conn.execute(sql)\n"
        "    try:\n"
        "        safe_c = 'a = ?'\n"
        "    except ValueError:\n"
        "        safe_c = 'b = ?'\n"
        "    conn.execute(f'SELECT * FROM clients WHERE {safe_c}', ('x',))\n"
    )
    assert _scan_sql_viols(src) == []


def test_sql_injection_direct_params_format_mod_and_concat_still_blocked() -> None:
    assert (
        len(_scan_sql_viols("def f(c, u):\n    c.execute(f'SELECT * FROM t WHERE id={u}')\n")) == 1
    )
    assert len(_scan_sql_viols("def f(c, tbl):\n    c.execute(f'SELECT * FROM {tbl}')\n")) == 1
    assert len(_scan_sql_viols("def f(c, col):\n    c.execute(f'SELECT {col} FROM t')\n")) == 1
    assert (
        len(_scan_sql_viols("def f(c):\n    c.execute(f'SELECT * FROM t WHERE id={get()}')\n")) == 1
    )
    assert (
        len(_scan_sql_viols("def f(c, u):\n    c.execute('SELECT * FROM t WHERE id=%s' % u)\n"))
        == 1
    )
    assert (
        len(
            _scan_sql_viols(
                "def f(c, u):\n    c.execute('SELECT * FROM t WHERE id={}'.format(u))\n"
            )
        )
        == 1
    )
    assert (
        len(_scan_sql_viols("def f(c, u):\n    c.execute('SELECT * FROM t WHERE id=' + u)\n")) == 1
    )
    assert (
        len(_scan_sql_viols("COL = 'a'\ndef f(c, w):\n    c.execute(f'SELECT {COL:{w}} FROM t')\n"))
        == 1
    )


def test_sql_injection_mutated_clause_list_and_aliasing_blocked() -> None:
    s_append = (
        "def f(c, user):\n"
        "    clauses = ['1=1']\n"
        "    clauses.append(f\"col = '{user}'\")\n"
        "    c.execute(f\"SELECT * FROM t WHERE {' AND '.join(clauses)}\")\n"
    )
    s_extend = (
        "def f(c, user):\n"
        "    clauses = ['1=1']\n"
        "    clauses.extend([user])\n"
        "    c.execute(f\"SELECT * FROM t WHERE {' AND '.join(clauses)}\")\n"
    )
    s_insert = (
        "def f(c, user):\n"
        "    clauses = ['1=1']\n"
        "    clauses.insert(0, user)\n"
        "    c.execute(f\"SELECT * FROM t WHERE {' AND '.join(clauses)}\")\n"
    )
    s_iadd = (
        "def f(c, user):\n"
        "    clauses = ['1=1']\n"
        "    clauses += [user]\n"
        "    c.execute(f\"SELECT * FROM t WHERE {' AND '.join(clauses)}\")\n"
    )
    s_sub = (
        "def f(c, user):\n"
        "    clauses = ['1=1']\n"
        "    clauses[0] = user\n"
        "    c.execute(f\"SELECT * FROM t WHERE {' AND '.join(clauses)}\")\n"
    )
    s_alias = (
        "def f(c, user):\n"
        "    clauses = ['1=1']\n"
        "    alias = clauses\n"
        "    alias.append(user)\n"
        "    c.execute(f\"SELECT * FROM t WHERE {' AND '.join(clauses)}\")\n"
    )
    s_call_mut = (
        "def f(c, mutator):\n"
        "    clauses = ['1=1']\n"
        "    mutator(clauses)\n"
        "    c.execute(f\"SELECT * FROM t WHERE {' AND '.join(clauses)}\")\n"
    )
    assert len(_scan_sql_viols(s_append)) == 1
    assert len(_scan_sql_viols(s_extend)) == 1
    assert len(_scan_sql_viols(s_insert)) == 1
    assert len(_scan_sql_viols(s_iadd)) == 1
    assert len(_scan_sql_viols(s_sub)) == 1
    assert len(_scan_sql_viols(s_alias)) == 1
    assert len(_scan_sql_viols(s_call_mut)) == 1


def test_sql_injection_unsafe_ternary_placeholders_and_comprehensions_blocked() -> None:
    s_tern = (
        "def f(c, cond, user):\n"
        "    cl = 'a = ?' if cond else f\"b = '{user}'\"\n"
        "    c.execute(f'SELECT * FROM t WHERE {cl}')\n"
    )
    s_comp_shadow = (
        "col = 'safe'\n"
        "def f(c, user_cols):\n"
        "    ph = ', '.join(f'{col} = ?' for col in user_cols)\n"
        "    c.execute(f'SELECT * FROM t WHERE {ph}')\n"
    )
    s_dyn_sep = (
        "def f(c, sep, ids):\n"
        "    ph = sep.join('?' for _ in ids)\n"
        "    c.execute(f'SELECT * FROM t WHERE id IN ({ph})')\n"
    )
    s_bad_elt = (
        "def f(c, col, ids):\n"
        "    ph = ','.join([col] * len(ids))\n"
        "    c.execute(f'SELECT {ph} FROM t')\n"
    )
    s_bad_mult = (
        "def f(c, evil):\n"
        "    ph = ','.join(['?'] * evil())\n"
        "    c.execute(f'SELECT * FROM t WHERE id IN ({ph})')\n"
    )
    assert len(_scan_sql_viols(s_tern)) == 1
    assert len(_scan_sql_viols(s_comp_shadow)) == 1
    assert len(_scan_sql_viols(s_dyn_sep)) == 1
    assert len(_scan_sql_viols(s_bad_elt)) == 1
    assert len(_scan_sql_viols(s_bad_mult)) == 1


def test_sql_injection_flow_branch_loop_with_and_augassign_blocked() -> None:
    s_if_else = (
        "def f(c, cond, user):\n"
        "    if cond:\n"
        "        cl = f\"b = '{user}'\"\n"
        "    else:\n"
        "        cl = 'a = ?'\n"
        "    c.execute(f'SELECT * FROM t WHERE {cl}')\n"
    )
    s_if_param = (
        "def f(c, cond, user):\n"
        "    if cond:\n"
        "        user = 'a = ?'\n"
        "    c.execute(f'SELECT * FROM t WHERE {user}')\n"
    )
    s_loop_backedge = (
        "def f(c, users):\n"
        "    q = 'a = ?'\n"
        "    for u in users:\n"
        "        c.execute(f'SELECT * FROM t WHERE {q}')\n"
        "        q = u\n"
    )
    s_loop_dyn = (
        "col = 'safe'\n"
        "def f(c, dyn_cols):\n"
        "    for col in dyn_cols:\n"
        "        c.execute(f'SELECT {col} FROM t')\n"
    )
    s_with_shadow = (
        "col = 'safe'\n"
        "def f(c, ctx):\n"
        "    with ctx() as col:\n"
        "        c.execute(f'SELECT {col} FROM t')\n"
    )
    s_multi_aug = (
        "def f(c, flag, user):\n"
        "    sql = 'SELECT * FROM t WHERE 1=1'\n"
        "    if flag:\n"
        "        sql += ' AND active = 1'\n"
        "    sql += f\" AND name = '{user}'\"\n"
        "    c.execute(sql)\n"
    )
    s_except_shadow = (
        "col = 'safe'\n"
        "def f(c, op):\n"
        "    try:\n"
        "        op()\n"
        "    except Exception as col:\n"
        "        c.execute(f'SELECT {col} FROM t')\n"
    )
    assert len(_scan_sql_viols(s_if_else)) == 1
    assert len(_scan_sql_viols(s_if_param)) == 1
    assert len(_scan_sql_viols(s_loop_backedge)) == 1
    assert len(_scan_sql_viols(s_loop_dyn)) == 1
    assert len(_scan_sql_viols(s_with_shadow)) == 1
    assert len(_scan_sql_viols(s_multi_aug)) == 1
    assert len(_scan_sql_viols(s_except_shadow)) == 1


def test_nested_helper_invoked_async_and_sync_pass_zero_assert() -> None:
    s_asyncio = (
        "def test_asyncio_run(guard):\n"
        "    async def _scenario():\n"
        "        assert guard.active is True\n"
        "    asyncio.run(_scenario())\n"
    )
    s_with_run = (
        "def test_nested_in_with(ctx):\n"
        "    with ctx() as smtp:\n"
        "        async def _run():\n"
        "            assert len(smtp.messages) == 1\n"
        "        asyncio.run(_run())\n"
    )
    s_anyio = (
        "def test_anyio_run(svc):\n"
        "    async def _run():\n"
        "        assert svc.ok == 1\n"
        "    anyio.run(_run)\n"
    )
    s_loop = (
        "def test_loop_complete(loop, svc):\n"
        "    async def _scenario():\n"
        "        with pytest.raises(ValueError):\n"
        "            await svc.fail()\n"
        "    loop.run_until_complete(_scenario())\n"
    )
    s_sync = "def test_direct_sync(x):\n    def _check():\n        assert x > 0\n    _check()\n"
    s_coro_var = (
        "def test_coro_var(x):\n"
        "    async def _scenario():\n"
        "        assert x == 42\n"
        "    coro = _scenario()\n"
        "    asyncio.run(coro)\n"
    )
    s_chained = (
        "def test_chained_async(x):\n"
        "    async def _outer():\n"
        "        async def _inner():\n"
        "            assert x == 7\n"
        "        await _inner()\n"
        "    asyncio.run(_outer())\n"
    )
    assert _assert_issues(s_asyncio) == []
    assert _assert_issues(s_with_run) == []
    assert _assert_issues(s_anyio) == []
    assert _assert_issues(s_loop) == []
    assert _assert_issues(s_sync) == []
    assert _assert_issues(s_coro_var) == []
    assert _assert_issues(s_chained) == []


def test_nested_helper_uncalled_unawaited_and_redefined_trigger_zero_assert() -> None:
    s_dead_sync = (
        "def test_dead_sync(x):\n    def _unused():\n        assert x == 1\n    val = x + 1\n"
    )
    s_dead_async = (
        "def test_dead_async(x):\n    async def _unused():\n        assert x == 1\n    pass\n"
    )
    s_unawaited = (
        "def test_unawaited_async(x):\n    async def _fake():\n        assert x == 1\n    _fake()\n"
    )
    s_ref_only = (
        "def test_referenced_only(x):\n"
        "    def _helper():\n"
        "        assert x == 1\n"
        "    _ = _helper\n"
        "    print(_helper)\n"
    )
    assert [r for r, _, _ in _assert_issues(s_dead_sync)] == ["QD-ZERO-ASSERT-TEST"]
    assert [r for r, _, _ in _assert_issues(s_dead_async)] == ["QD-ZERO-ASSERT-TEST"]
    assert [r for r, _, _ in _assert_issues(s_unawaited)] == ["QD-ZERO-ASSERT-TEST"]
    assert [r for r, _, _ in _assert_issues(s_ref_only)] == ["QD-ZERO-ASSERT-TEST"]


def test_nested_helper_redef_recursion_and_shadowing_trigger_zero_assert() -> None:
    s_redef_empty = (
        "def test_redef_empty(x):\n"
        "    def _h():\n"
        "        assert x == 1\n"
        "    def _h():\n"
        "        pass\n"
        "    _h()\n"
    )
    s_mutual_rec = (
        "def test_mutual_empty():\n"
        "    def _a():\n"
        "        _b()\n"
        "    def _b():\n"
        "        _a()\n"
        "    _a()\n"
    )
    s_shadowed = (
        "def test_shadowed_empty(x):\n"
        "    def _h():\n"
        "        assert x == 1\n"
        "    def _outer():\n"
        "        def _h():\n"
        "            pass\n"
        "        _h()\n"
        "    _outer()\n"
    )
    assert [r for r, _, _ in _assert_issues(s_redef_empty)] == ["QD-ZERO-ASSERT-TEST"]
    assert [r for r, _, _ in _assert_issues(s_mutual_rec)] == ["QD-ZERO-ASSERT-TEST"]
    assert [r for r, _, _ in _assert_issues(s_shadowed)] == ["QD-ZERO-ASSERT-TEST"]


def test_sql_flow_while_try_else_finally_and_container_edge_branches() -> None:
    s_safe_extras = (
        "_TUP = ('a = ?', 'b = ?')\n"
        "_TUP_ALIAS = _TUP\n"
        "_ROWS = (('c1', 'TEXT'), ('c2', 'INT'))\n"
        "_ROWS_ALIAS = _ROWS\n"
        "def ok_flow(conn, cond, n):\n"
        "    base = ['1=1']\n"
        "    combined = [*base, *_TUP_ALIAS]\n"
        "    where = ' AND '.join(sorted(combined + ['c = ?']))\n"
        "    conn.execute(f'SELECT * FROM t WHERE {where}')\n"
        "    for col, typ in _ROWS_ALIAS:\n"
        "        conn.execute(f'ALTER TABLE t ADD COLUMN {col} {typ}')\n"
        "    ph = ','.join(['?'] * (n + 1))\n"
        "    conn.execute(f'SELECT * FROM t WHERE id IN ({ph})')\n"
        "    local_rows = [('x', 'TEXT')]\n"
        "    local_rows.reverse()\n"
        "    for lc, lt in local_rows:\n"
        "        conn.execute(f'ALTER TABLE t ADD COLUMN {lc} {lt}')\n"
        "    try:\n"
        "        clause = 'a = ?'\n"
        "    except ValueError:\n"
        "        clause = 'b = ?'\n"
        "    else:\n"
        "        clause = 'c = ?'\n"
        "    finally:\n"
        "        final_c = 'd = ?'\n"
        "    conn.execute(f'SELECT * FROM t WHERE {clause} AND {final_c}')\n"
        "    q = 'a = ?'\n"
        "    while cond:\n"
        "        conn.execute(f'SELECT * FROM t WHERE {q}')\n"
    )
    s_while_backedge = (
        "def bad_while(conn, cond, user):\n"
        "    q = 'a = ?'\n"
        "    while cond:\n"
        "        conn.execute(f'SELECT * FROM t WHERE {q}')\n"
        "        q = user\n"
    )
    s_row_list_mut = (
        "def bad_row_list(conn, dyn):\n"
        "    rows = [('c1', 'TEXT')]\n"
        "    rows.append((dyn, 'TEXT'))\n"
        "    for col, typ in rows:\n"
        "        conn.execute(f'ALTER TABLE t ADD COLUMN {col} {typ}')\n"
    )
    s_trio_and_wait = (
        "def test_trio_wait(x):\n"
        "    async def _run():\n"
        "        async def _w():\n"
        "            assert x == 1\n"
        "        await asyncio.wait([_w()])\n"
        "    trio.run(_run)\n"
    )
    assert _scan_sql_viols(s_safe_extras) == []
    assert len(_scan_sql_viols(s_while_backedge)) == 1
    assert len(_scan_sql_viols(s_row_list_mut)) == 1
    assert _assert_issues(s_trio_and_wait) == []


def test_nested_helper_invoked_tautological_assert_detected() -> None:
    s_taut_async = (
        "def test_taut_async():\n"
        "    async def _run():\n"
        "        assert True\n"
        "    asyncio.run(_run())\n"
    )
    s_taut_sync = (
        "def test_taut_sync():\n    def _check():\n        assert 1 + 1 == 2\n    _check()\n"
    )
    s_taut_task = (
        "def test_taut_task(x):\n"
        "    async def _scenario():\n"
        "        async def _worker():\n"
        "            assert x == x\n"
        "        t = asyncio.create_task(_worker())\n"
        "        await t\n"
        "    asyncio.run(_scenario())\n"
    )
    i_async = _assert_issues(s_taut_async)
    i_sync = _assert_issues(s_taut_sync)
    i_task = _assert_issues(s_taut_task)
    assert [(r, ln) for r, ln, _ in i_async] == [("QD-TAUTOLOGICAL-ASSERT", 3)]
    assert [(r, ln) for r, ln, _ in i_sync] == [("QD-TAUTOLOGICAL-ASSERT", 3)]
    assert [(r, ln) for r, ln, _ in i_task] == [("QD-TAUTOLOGICAL-ASSERT", 4)]
