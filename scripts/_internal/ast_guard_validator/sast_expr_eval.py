"""Valutatori costanti pure-AST, contesto target, scope lessicale, folding stringhe e taint SQL 1-hop SAST."""

from __future__ import annotations

import ast, re
from typing import Any, List, Optional, Sequence, Set, Tuple

_MAX_STR_REPEAT: int = 4096
_TRUTHY_CAST_SYMS = ("bool", "int", "str", "builtins.bool", "builtins.int", "builtins.str")
SQL_INJ_KEYWORD_RE = re.compile(r"\b(?:SELECT|INSERT|UPDATE|DELETE|DROP|ALTER)\s", re.IGNORECASE)
ENV_VAR_NAMES_PATTERN: str = "(?:" + "|".join(("TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA")) + ")"
LITERAL_ENV_PATH_RE = re.compile(
    "(?:" + chr(37) + ENV_VAR_NAMES_PATTERN + chr(37) + r"|\$env:" + ENV_VAR_NAMES_PATTERN + r"\b|\$\{env:" + ENV_VAR_NAMES_PATTERN + r"\})", re.IGNORECASE,
)


def eval_int_or_none(node: Optional[ast.AST]) -> Tuple[bool, Optional[int]]:
    if node is None:
        return True, None
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return True, node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, int):
        return True, -node.operand.value
    return False, None


def eval_const_mult_str(checker: Any, node: ast.BinOp) -> Optional[str]:
    """Valuta espressioni stringa moltiplicate per intero costante (es. '.' * 2)."""
    if not isinstance(node.op, ast.Mult):
        return None
    for str_node, count_node in ((node.left, node.right), (node.right, node.left)):
        base_s = checker._eval_const_str_expr(str_node)
        ok_n, count_n = eval_int_or_none(count_node)
        if base_s is not None and ok_n and count_n is not None:
            if count_n <= 0:
                return ""
            return None if (count_n > _MAX_STR_REPEAT or len(base_s) * count_n > _MAX_STR_REPEAT) else (base_s * count_n)
    return None


def _eval_const_unary(checker: Any, node: ast.UnaryOp) -> Tuple[bool, Any]:
    ok, val = _eval_const_operand(checker, node.operand)
    if not ok:
        return False, None
    if isinstance(node.op, ast.Not):
        return True, not bool(val)
    if isinstance(node.op, (ast.USub, ast.UAdd)) and isinstance(val, (int, float)):
        return True, (-val if isinstance(node.op, ast.USub) else +val)
    return (True, ~val) if (isinstance(node.op, ast.Invert) and isinstance(val, int) and not isinstance(val, bool)) else (False, None)


def _eval_const_container(checker: Any, node: ast.AST) -> Tuple[bool, Any]:
    vals: List[Any] = []
    for elt in getattr(node, "elts", ()):
        ok, v = _eval_const_operand(checker, elt)
        if not ok:
            return False, None
        vals.append(v)
    if isinstance(node, (ast.Tuple, ast.List)):
        return True, (tuple(vals) if isinstance(node, ast.Tuple) else vals)
    try:
        return True, set(vals)
    except TypeError:
        return False, None


_NUM_BINOPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b}


def _eval_const_binop(checker: Any, node: ast.BinOp) -> Tuple[bool, Any]:
    if (const_s := checker._eval_const_str_expr(node)) is not None:
        return True, const_s
    ok_l, l_val = _eval_const_operand(checker, node.left)
    ok_r, r_val = _eval_const_operand(checker, node.right)
    fn = _NUM_BINOPS.get(type(node.op))
    if not (ok_l and ok_r and fn and isinstance(l_val, (int, float)) and isinstance(r_val, (int, float))):
        return False, None
    return True, fn(l_val, r_val)


def _eval_const_operand(checker: Any, node: ast.AST) -> Tuple[bool, Any]:
    if isinstance(node, ast.Constant):
        return True, node.value
    if isinstance(node, ast.Name):
        if node.id in getattr(checker, "_const_str_vars", {}):
            return True, checker._const_str_vars[node.id]
        if node.id in getattr(checker, "_const_truthy_vars", {}):
            return True, True
        return (True, False) if node.id in getattr(checker, "_const_falsy_vars", ()) else (False, None)
    if isinstance(node, ast.UnaryOp):
        return _eval_const_unary(checker, node)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return _eval_const_container(checker, node)
    return _eval_const_binop(checker, node) if isinstance(node, ast.BinOp) else (False, None)


_OPS_CMP = (
    (ast.Eq, lambda a, b: a == b), (ast.NotEq, lambda a, b: a != b), (ast.Lt, lambda a, b: a < b),
    (ast.LtE, lambda a, b: a <= b), (ast.Gt, lambda a, b: a > b), (ast.GtE, lambda a, b: a >= b),
    (ast.Is, lambda a, b: a is b), (ast.IsNot, lambda a, b: a is not b), (ast.In, lambda a, b: a in b), (ast.NotIn, lambda a, b: a not in b),
)


def _apply_cmp_op(op: ast.cmpop, left: Any, right: Any) -> Tuple[bool, bool]:
    fn = next((f for cls, f in _OPS_CMP if isinstance(op, cls)), None)
    if fn is None:
        return False, False
    try:
        return True, bool(fn(left, right))
    except TypeError:
        return False, False


def eval_const_compare(checker: Any, node: ast.Compare) -> Tuple[bool, bool]:
    """Valuta un nodo ast.Compare tra soli operandi costanti (es. 1 == 1)."""
    ok_l, cur_left = _eval_const_operand(checker, node.left)
    if not ok_l:
        return False, False
    for op, comp in zip(node.ops, node.comparators):
        ok_r, cur_right = _eval_const_operand(checker, comp)
        if not ok_r:
            return False, False
        ok_cmp, matched = _apply_cmp_op(op, cur_left, cur_right)
        if not ok_cmp:
            return False, False
        if not matched:
            return True, False
        cur_left = cur_right
    return True, True


def _is_truthy_not(checker: Any, operand: ast.AST) -> bool:
    if isinstance(operand, ast.Constant):
        return not bool(operand.value)
    if isinstance(operand, (ast.List, ast.Tuple, ast.Set)):
        return len(operand.elts) == 0
    if isinstance(operand, ast.Dict):
        return len(operand.keys) == 0
    if isinstance(operand, ast.Compare):
        ok_cmp, cmp_val = eval_const_compare(checker, operand)
        return bool(ok_cmp and not cmp_val)
    return False


def _is_truthy_unary(checker: Any, node: ast.UnaryOp) -> bool:
    if isinstance(node.op, ast.Not):
        return _is_truthy_not(checker, node.operand)
    if isinstance(node.op, (ast.USub, ast.UAdd)) and isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, (int, float)):
        return bool(-node.operand.value if isinstance(node.op, ast.USub) else +node.operand.value)
    if isinstance(node.op, ast.Invert) and isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, int):
        return bool(~node.operand.value)
    return False


def _is_truthy_boolop(checker: Any, node: ast.BoolOp) -> bool:
    agg = any if isinstance(node.op, ast.Or) else (all if isinstance(node.op, ast.And) else None)
    return agg(is_truthy_constant_expr(checker, v) for v in node.values) if agg else False


def _is_truthy_atom_or_call(checker: Any, node: ast.AST) -> Tuple[bool, bool]:
    if isinstance(node, ast.Constant):
        return True, bool(node.value)
    if isinstance(node, ast.Name):
        return True, bool(checker._const_truthy_vars.get(node.id, False))
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return True, len(node.elts) > 0
    if isinstance(node, ast.Dict):
        return True, len(node.keys) > 0
    if isinstance(node, ast.JoinedStr):
        s = checker._eval_const_str_expr(node)
        return True, (bool(s) if s is not None else len(node.values) > 0)
    return False, False


def is_truthy_constant_expr(checker: Any, node: ast.AST) -> bool:
    """Determina se un nodo AST e una costante truthy preservando i parametri dinamici."""
    handled, atom_val = _is_truthy_atom_or_call(checker, node)
    if handled:
        return atom_val
    if isinstance(node, ast.Compare):
        ok_cmp, cmp_val = eval_const_compare(checker, node)
        return bool(ok_cmp and cmp_val)
    if isinstance(node, ast.UnaryOp):
        return _is_truthy_unary(checker, node)
    if isinstance(node, ast.BoolOp):
        return _is_truthy_boolop(checker, node)
    if isinstance(node, ast.IfExp) and isinstance(node.test, ast.Constant):
        return is_truthy_constant_expr(checker, node.body if bool(node.test.value) else node.orelse)
    if isinstance(node, ast.Call) and checker._resolve_symbol_expr(node.func) in _TRUTHY_CAST_SYMS and len(node.args) == 1:
        return is_truthy_constant_expr(checker, node.args[0])
    return False


def _is_falsy_composite_expr(checker: Any, node: ast.AST) -> bool:
    if isinstance(node, ast.BoolOp):
        agg = any if isinstance(node.op, ast.And) else (all if isinstance(node.op, ast.Or) else None)
        return agg(is_falsy_constant_expr(checker, v) for v in node.values) if agg else False
    if isinstance(node, ast.IfExp) and isinstance(node.test, ast.Constant):
        return is_falsy_constant_expr(checker, node.body if bool(node.test.value) else node.orelse)
    if isinstance(node, ast.Call) and checker._resolve_symbol_expr(node.func) in ("bool", "builtins.bool") and len(node.args) == 1:
        return is_falsy_constant_expr(checker, node.args[0])
    return False


def is_falsy_constant_expr(checker: Any, node: ast.AST) -> bool:
    """Restituisce True SOLO se il nodo AST e staticamente garantito falsy."""
    if isinstance(node, ast.Constant):
        return not bool(node.value)
    if isinstance(node, ast.Name):
        return node.id in getattr(checker, "_const_falsy_vars", ())
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return len(node.elts) == 0
    if isinstance(node, ast.Dict):
        return len(node.keys) == 0
    if isinstance(node, ast.Compare):
        ok_cmp, cmp_val = eval_const_compare(checker, node)
        return bool(ok_cmp and not cmp_val)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return is_truthy_constant_expr(checker, node.operand)
    return _is_falsy_composite_expr(checker, node)


def _is_test_target_path(basename: str, path_parts: List[str], explicit_flag: bool) -> bool:
    return explicit_flag or basename == "conftest.py" or "tests" in path_parts or basename.startswith("test_") or basename.endswith("_test.py")


def _is_self_validator_path(parent_parts: List[str], basename: str, has_app_parent: bool) -> bool:
    if has_app_parent:
        return False
    return (parent_parts[-1:] == ["scripts"] and basename == "ast_guard_validator.py") or (len(parent_parts) >= 3 and parent_parts[-3:] == ["scripts", "_internal", "ast_guard_validator"])


def _is_hub_scripts_path(parent_parts: List[str], app_segments: Set[str]) -> bool:
    scripts_idx = max((i for i, seg in enumerate(parent_parts) if seg == "scripts"), default=-1)
    if scripts_idx < 0:
        return False
    first_app_idx = min((i for i, seg in enumerate(parent_parts) if seg in app_segments), default=-1)
    return first_app_idx < 0 or scripts_idx < first_app_idx


def classify_target_context(target_file: str, is_test_file_flag: bool) -> Tuple[str, bool, bool, bool, bool]:
    """Classifica contesto test, self-validator, src_app e business app dal target."""
    norm_target = (str(target_file) if target_file is not None else "").strip().replace("\\", "/")
    path_parts = [p.lower() for p in norm_target.split("/") if p]
    basename, parent_parts = (path_parts[-1] if path_parts else ""), (path_parts[:-1] if len(path_parts) > 1 else [])
    is_test = _is_test_target_path(basename, path_parts, bool(is_test_file_flag))
    app_segments = {"src_app", "src", "app"}
    has_app_parent = any(seg in app_segments for seg in parent_parts)
    is_self_val = _is_self_validator_path(parent_parts, basename, has_app_parent)
    in_app = has_app_parent and norm_target not in ("", "<target>", "<unknown>", "<string>") and not _is_hub_scripts_path(parent_parts, app_segments) and not is_test and not is_self_val
    return norm_target or "<target>", is_test, is_self_val, in_app, (in_app and any(seg in ("src_app", "app") for seg in parent_parts))


def extract_static_sql_fragments(node: ast.AST, checker: Any = None) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and checker is not None:
        return str(getattr(checker, "_const_str_vars", {}).get(node.id, ""))
    if isinstance(node, ast.JoinedStr):
        return "".join(extract_static_sql_fragments(p, checker) for p in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return extract_static_sql_fragments(node.left, checker) + extract_static_sql_fragments(node.right)
    return ""

def detect_sql_injection_kind(checker: Any, sql_node: ast.AST) -> Optional[str]:
    """Identifica vettori SQL injection (f-string, %, .format(), +) su query SQL."""
    while isinstance(sql_node, ast.NamedExpr):
        sql_node = sql_node.value
    raw_sql, kind = "", ""
    if isinstance(sql_node, ast.JoinedStr) and any(isinstance(p, ast.FormattedValue) for p in sql_node.values):
        raw_sql, kind = extract_static_sql_fragments(sql_node, checker), "f-string"
    elif isinstance(sql_node, ast.BinOp) and isinstance(sql_node.op, ast.Mod):
        raw_sql, kind = extract_static_sql_fragments(sql_node.left, checker), "%-formatting"
    elif isinstance(sql_node, ast.Call) and isinstance(sql_node.func, ast.Attribute) and sql_node.func.attr == "format":
        raw_sql, kind = extract_static_sql_fragments(sql_node.func.value, checker), ".format()"
    elif isinstance(sql_node, ast.BinOp) and isinstance(sql_node.op, ast.Add) and checker._eval_const_str_expr(sql_node) is None:
        raw_sql, kind = extract_static_sql_fragments(sql_node, checker), "string concatenation"
    return kind if (kind and SQL_INJ_KEYWORD_RE.search(raw_sql)) else None

def resolve_tainted_sql_name(checker: Any, name: str) -> Optional[str]:
    if name in (taint_map := getattr(checker, "_tainted_sql_vars", {})):
        return str(taint_map[name])
    for frame in reversed(getattr(checker, "_scope_stack", ())):
        if name in frame.get("sql_taint", ()):
            return "tainted variable"
        if name in frame.get("locals", ()):
            return None
    return None

def update_sql_taint_for_name(checker: Any, name: str, value_node: ast.AST) -> None:
    if not hasattr(checker, "_tainted_sql_vars"):
        return
    if scope_stack := getattr(checker, "_scope_stack", None):
        scope_stack[-1]["locals"].add(name)
    taint_kind = detect_sql_injection_kind(checker, value_node)
    if taint_kind is None and isinstance(value_node, ast.Name):
        taint_kind = resolve_tainted_sql_name(checker, value_node.id)
    if taint_kind:
        checker._tainted_sql_vars[name] = taint_kind
    else:
        checker._tainted_sql_vars.pop(name, None)
    if scope_stack:
        (scope_stack[-1]["sql_taint"].add if taint_kind else scope_stack[-1]["sql_taint"].discard)(name)

def resolve_name_alias_with_shadow(checker: Any, node: ast.Name) -> Optional[str]:
    if node.id in ("eval", "compile") and is_param_shadowed(checker, node.id):
        return None
    cur, seen = node.id, set()
    for _ in range(8):
        if cur in seen:
            break
        seen.add(cur)
        nxt = checker._symbol_aliases.get(cur) or checker._imported_aliases.get(cur)
        if not nxt or nxt == cur:
            break
        cur = nxt
    return cur


def update_sql_taint_augassign(checker: Any, name: str, op: ast.operator, value_node: ast.AST) -> None:
    scope_stack = getattr(checker, "_scope_stack", None)
    if isinstance(op, ast.Add):
        if resolve_tainted_sql_name(checker, name):
            return
        if taint_kind := detect_sql_injection_kind(checker, ast.BinOp(left=ast.Name(id=name, ctx=ast.Load()), op=ast.Add(), right=value_node)):
            checker._tainted_sql_vars[name] = taint_kind
            if scope_stack:
                scope_stack[-1]["sql_taint"].add(name)
            return
    checker._tainted_sql_vars.pop(name, None)
    if scope_stack:
        scope_stack[-1]["sql_taint"].discard(name)


def collect_param_names(args: ast.arguments) -> Set[str]:
    extras = [a for a in (args.vararg, args.kwarg) if a is not None]
    return {a.arg for a in (*getattr(args, "posonlyargs", ()), *args.args, *args.kwonlyargs, *extras)}


def is_param_shadowed(checker: Any, name: str) -> bool:
    for frame in reversed(getattr(checker, "_scope_stack", ())):
        if name in frame.get("params", ()):
            return True
        if name in frame.get("locals", ()):
            return False
    return False


def visit_function_header(checker: Any, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
    exprs = [*node.decorator_list, *getattr(node, "type_params", ()), *node.args.defaults, *getattr(node.args, "kw_defaults", ())]
    exprs.extend(a.annotation for a in (*getattr(node.args, "posonlyargs", ()), *node.args.args, *node.args.kwonlyargs, node.args.vararg, node.args.kwarg) if a is not None)
    exprs.append(node.returns)
    for expr in exprs:
        if expr is not None:
            checker.visit(expr)


def visit_with_lexical_scope(checker: Any, params: Set[str], body: Sequence[ast.stmt] | ast.AST) -> None:
    has_falsy_attr = hasattr(checker, "_const_falsy_vars")
    snap = (dict(checker._imported_aliases), dict(checker._symbol_aliases), dict(checker._const_str_vars), dict(checker._const_truthy_vars), set(getattr(checker, "_const_falsy_vars", ())), set(checker._namespace_vars), dict(checker._tainted_sql_vars))
    checker._scope_stack.append({"params": set(params), "locals": set(params), "sql_taint": set()})
    for pname in params:
        checker._clear_bound_name_state(pname)
    try:
        if isinstance(body, ast.AST):
            checker.visit(body)
        else:
            for stmt in body:
                checker.visit(stmt)
    finally:
        checker._scope_stack.pop()
        (checker._imported_aliases, checker._symbol_aliases, checker._const_str_vars, checker._const_truthy_vars, falsy_snap, checker._namespace_vars, checker._tainted_sql_vars) = snap
        if has_falsy_attr:
            checker._const_falsy_vars = falsy_snap


def _collapse_joined_str_chunks(checker: Any, node: ast.JoinedStr) -> List[str]:
    chunks, acc = [], []
    for part in node.values:
        part_s = checker._eval_const_str_expr(part.value if isinstance(part, ast.FormattedValue) else part)
        if part_s is not None:
            acc.append(part_s)
        else:
            if acc:
                chunks.append("".join(acc)); acc.clear()
            chunks.append("")
    if acc:
        chunks.append("".join(acc))
    return chunks


def _merge_binop_chunks(left_c: List[str], right_c: List[str]) -> List[str]:
    if left_c and right_c and left_c[-1] and right_c[0]:
        return left_c[:-1] + [left_c[-1] + right_c[0]] + right_c[1:]
    return [c for c in (*left_c, *right_c) if c]

def _collapse_partial_str_chunks_impl(checker: Any, node: ast.AST) -> List[str]:
    if (full_s := checker._eval_const_str_expr(node)) is not None:
        return [full_s]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _merge_binop_chunks(_collapse_partial_str_chunks_impl(checker, node.left), _collapse_partial_str_chunks_impl(checker, node.right))
    return _collapse_joined_str_chunks(checker, node) if isinstance(node, ast.JoinedStr) else [""]

def collapse_partial_str_chunks(checker: Any, node: ast.AST) -> List[str]:
    """Raccoglie chunk stringa contigui valutando sotto-espressioni costanti (+, *, f-string)."""
    return _collapse_partial_str_chunks_impl(checker, node)

def _has_partial_binop_traversal(checker: Any, node: ast.BinOp) -> bool:
    return any("../" in c or "..\\" in c or c.endswith(("/..", "\\..")) or (c.strip() == ".." and isinstance(node.op, ast.Mult)) for c in collapse_partial_str_chunks(checker, node))

def _has_joined_str_traversal(checker: Any, node: ast.JoinedStr) -> bool:
    pieces = [(p.value if isinstance(p, ast.Constant) and isinstance(p.value, str) else (checker._eval_const_str_expr(p.value) or "" if isinstance(p, ast.FormattedValue) else "")) for p in node.values]
    raw_parts = "".join(pieces)
    return "../" in raw_parts or "..\\" in raw_parts or raw_parts.strip() == ".." or raw_parts.endswith(("/..", "\\.."))

def _has_traversal_in_node_impl(checker: Any, node: ast.AST) -> bool:
    if (full_s := checker._eval_const_str_expr(node)) is not None and ".." in [seg for seg in re.split(r"[\\/]+", full_s.strip()) if seg]:
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mult)):
        return _has_partial_binop_traversal(checker, node)
    return _has_joined_str_traversal(checker, node) if isinstance(node, ast.JoinedStr) else False

def has_traversal_in_node(checker: Any, node: ast.AST) -> bool:
    """Verifica se un argomento stringa costante o parziale (+, *, f-string) contiene '..'."""
    return _has_traversal_in_node_impl(checker, node)

def _find_env_in_joined_str(node: ast.JoinedStr) -> Optional[str]:
    for part in node.values:
        if isinstance(part, ast.Constant) and isinstance(part.value, str) and (m := LITERAL_ENV_PATH_RE.search(part.value)):
            return m.group(0)
    return None

def _find_literal_env_token_impl(checker: Any, node: ast.AST) -> Optional[str]:
    if (full_s := checker._eval_const_str_expr(node)) is not None:
        return m.group(0) if (m := LITERAL_ENV_PATH_RE.search(full_s)) else None
    return _find_env_in_joined_str(node) if isinstance(node, ast.JoinedStr) else None

def find_literal_env_token_in_node(checker: Any, node: ast.AST) -> Optional[str]:
    """Individua token env letterali non espansi in costanti o f-string."""
    return _find_literal_env_token_impl(checker, node)


def resolve_symbol_expr(checker: Any, node: ast.AST) -> Optional[str]:
    """Risolve ricorsivamente alias di importazione e assegnazioni dirette semplici."""
    if isinstance(node, ast.NamedExpr):
        return resolve_symbol_expr(checker, node.value)
    if isinstance(node, ast.Name):
        return resolve_name_alias_with_shadow(checker, node)
    if isinstance(node, ast.Attribute):
        return f"{base}.{node.attr}" if (base := resolve_symbol_expr(checker, node.value)) else None
    return None


def clear_bound_name_state(checker: Any, name: str) -> None:
    for m in (checker._symbol_aliases, checker._imported_aliases, checker._const_str_vars, checker._const_truthy_vars):
        m.pop(name, None)
    checker._namespace_vars.discard(name)
    if hasattr(checker, "_const_falsy_vars"):
        checker._const_falsy_vars.discard(name)
    if hasattr(checker, "_tainted_sql_vars"):
        checker._tainted_sql_vars.pop(name, None)
    if getattr(checker, "_scope_stack", None):
        checker._scope_stack[-1]["sql_taint"].discard(name)


def _bind_truthiness_state(checker: Any, name: str, value_node: ast.AST) -> None:
    is_truthy_c, is_falsy_c = checker._is_truthy_constant_expr(value_node), is_falsy_constant_expr(checker, value_node)
    falsy_set = getattr(checker, "_const_falsy_vars", None)
    if is_truthy_c:
        checker._const_truthy_vars[name] = True
    else:
        checker._const_truthy_vars.pop(name, None)
    if falsy_set is not None:
        (falsy_set.add if (not is_truthy_c and is_falsy_c) else falsy_set.discard)(name)


def bind_value_to_name(checker: Any, name: str, value_node: ast.AST) -> None:
    """Associa alias, costanti stringa/bool, namespace e taint SQL 1-hop al nome."""
    sym, const_s, is_ns = checker._resolve_symbol_expr(value_node), checker._eval_const_str_expr(value_node), checker._is_namespace_expr(value_node)
    if sym and sym != name:
        checker._symbol_aliases[name] = sym
        checker._imported_aliases.pop(name, None)
    elif sym is None:
        checker._symbol_aliases.pop(name, None)
        checker._imported_aliases.pop(name, None)
    if const_s is not None:
        checker._const_str_vars[name] = const_s
    else:
        checker._const_str_vars.pop(name, None)
    checker._namespace_vars.add(name) if is_ns else checker._namespace_vars.discard(name)
    _bind_truthiness_state(checker, name, value_node)
    update_sql_taint_for_name(checker, name, value_node)


def bind_assignment_target(checker: Any, target: ast.AST, value_node: ast.AST) -> None:
    """Propaga il binding SAST su target semplici o tuple/liste scompattate."""
    if isinstance(target, ast.Name):
        bind_value_to_name(checker, target.id, value_node)
    elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(value_node, (ast.Tuple, ast.List)) and len(target.elts) == len(value_node.elts):
        for t_elt, v_elt in zip(target.elts, value_node.elts):
            bind_assignment_target(checker, t_elt, v_elt)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for sub in ast.walk(target):
            if isinstance(sub, ast.Name):
                clear_bound_name_state(checker, sub.id)


def has_reverse_slice_expr(checker: Any, node: ast.AST) -> bool:
    """Rileva qualsiasi espressione con slice invertito [::-1] usata per offuscare simboli."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Subscript) and isinstance(sub.slice, ast.Slice):
            st = sub.slice.step
            if (isinstance(st, ast.UnaryOp) and isinstance(st.op, ast.USub) and isinstance(st.operand, ast.Constant) and st.operand.value == 1) or (isinstance(st, ast.Constant) and st.value == -1):
                return True
        if isinstance(sub, ast.Call) and checker._resolve_symbol_expr(sub.func) in ("reversed", "builtins.reversed"):
            return True
    return False


def _eval_const_slice_str(checker: Any, node: ast.Subscript) -> Optional[str]:
    if not isinstance(node.slice, ast.Slice) or (base_s := eval_const_str_expr(checker, node.value)) is None:
        return None
    (ok_l, low), (ok_u, up), (ok_s, st) = eval_int_or_none(node.slice.lower), eval_int_or_none(node.slice.upper), eval_int_or_none(node.slice.step)
    if not (ok_l and ok_u and ok_s):
        return None
    try:
        return base_s[slice(low, up, st)]
    except Exception:
        return None

def _eval_const_join_call(checker: Any, node: ast.Call) -> Optional[str]:
    if not (isinstance(node.func, ast.Attribute) and node.func.attr == "join" and len(node.args) == 1) or (sep_s := eval_const_str_expr(checker, node.func.value)) is None:
        return None
    arg0 = node.args[0]
    if isinstance(arg0, (ast.List, ast.Tuple, ast.Set)):
        items = [eval_const_str_expr(checker, elt) for elt in arg0.elts]
        return sep_s.join(x for x in items if x is not None) if all(x is not None for x in items) else None
    if isinstance(arg0, ast.Call) and checker._resolve_symbol_expr(arg0.func) in ("reversed", "builtins.reversed") and len(arg0.args) == 1:
        if (rev_s := eval_const_str_expr(checker, arg0.args[0])) is not None:
            return sep_s.join(reversed(rev_s))
    return None

def _eval_const_call_str(checker: Any, node: ast.Call) -> Optional[str]:
    if (joined := _eval_const_join_call(checker, node)) is not None:
        return joined
    if checker._resolve_symbol_expr(node.func) in ("chr", "builtins.chr") and len(node.args) == 1:
        if isinstance(arg0 := node.args[0], ast.Constant) and isinstance(arg0.value, int):
            try:
                return chr(arg0.value)
            except Exception:
                return None
    return None

def _eval_const_binop_str(checker: Any, node: ast.BinOp) -> Optional[str]:
    if isinstance(node.op, ast.Add):
        left_s, right_s = eval_const_str_expr(checker, node.left), eval_const_str_expr(checker, node.right)
        return (left_s + right_s) if (left_s is not None and right_s is not None) else None
    return eval_const_mult_str(checker, node) if isinstance(node.op, ast.Mult) else None

def _eval_const_joined_str(checker: Any, node: ast.JoinedStr) -> Optional[str]:
    parts = [eval_const_str_expr(checker, p.value if isinstance(p, ast.FormattedValue) else p) for p in node.values]
    return "".join(p for p in parts if p is not None) if all(p is not None for p in parts) else None

def eval_const_str_expr(checker: Any, node: ast.AST) -> Optional[str]:
    """Esegue folding statico di stringhe da costanti, +, *, slice, join, chr e f-string."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return checker._const_str_vars.get(node.id)
    if isinstance(node, ast.BinOp):
        return _eval_const_binop_str(checker, node)
    if isinstance(node, ast.Subscript):
        return _eval_const_slice_str(checker, node)
    if isinstance(node, ast.JoinedStr):
        return _eval_const_joined_str(checker, node)
    return _eval_const_call_str(checker, node) if isinstance(node, ast.Call) else None
