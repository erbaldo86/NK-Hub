"""Symbol table AST e risoluzione letterali/dinamica pure-stdlib (-S) per HookGateV2."""

from __future__ import annotations

import ast
import re
from typing import Dict, List, Optional

_DRIVE_ABS_RE = re.compile(r"^[a-zA-Z]:")
_UNSAFE_DYN_AST_TYPES = (
    ast.Subscript, ast.IfExp, ast.Tuple, ast.List, ast.Dict, ast.Set,
    ast.Lambda, ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp,
)
_SAFE_DYN_CALL_NAMES = frozenset(
    ("path", "posixpath", "windowspath", "purepath", "join", "joinpath", "resolve", "expanduser", "gettempdir", "mkdtemp", "str")
)


def _bind_target_expr(target: ast.AST, value: ast.AST, symtab: Dict[str, List[ast.AST]]) -> None:
    """Registra assegnamenti Name o unpacking Tuple/List nel symtab locale."""
    if isinstance(target, ast.Name):
        symtab.setdefault(target.id, []).append(value)
        return
    if isinstance(target, (ast.Tuple, ast.List)):
        if isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(value.elts):
            for t_elt, v_elt in zip(target.elts, value.elts):
                _bind_target_expr(t_elt, v_elt, symtab)
            return
        for t_elt in target.elts:
            _bind_target_expr(t_elt, value, symtab)


def _bind_for_target(sub: ast.AST, symtab: Dict[str, List[ast.AST]]) -> None:
    """Registra i binding delle variabili di ciclo For/AsyncFor (inclusi iterabili tuple/list/set)."""
    if not isinstance(sub, (ast.For, ast.AsyncFor)):
        return
    iter_node = sub.iter
    elts = list(iter_node.elts[:8]) if isinstance(iter_node, (ast.Tuple, ast.List, ast.Set)) else [iter_node]
    for item_expr in elts:
        _bind_target_expr(sub.target, item_expr, symtab)


def build_ast_symtab(tree: ast.AST) -> Dict[str, List[ast.AST]]:
    """Indicizza assegnamenti, walrus (:=), unpacking e cicli For/AsyncFor nel symtab AST."""
    symtab: Dict[str, List[ast.AST]] = {}
    for sub in ast.walk(tree):
        if isinstance(sub, ast.Assign):
            for tgt in sub.targets:
                _bind_target_expr(tgt, sub.value, symtab)
        elif isinstance(sub, ast.AnnAssign) and sub.value is not None:
            _bind_target_expr(sub.target, sub.value, symtab)
        elif isinstance(sub, ast.NamedExpr):
            _bind_target_expr(sub.target, sub.value, symtab)
        elif isinstance(sub, (ast.For, ast.AsyncFor)):
            _bind_for_target(sub, symtab)
    return symtab


def _is_rooted_rhs_path(r_val: str) -> bool:
    """True se r_val è un percorso radicato (/..., \\..., o X:...) che resetta Path join / os.path.join."""
    return r_val.startswith(("/", "\\")) or bool(_DRIVE_ABS_RE.match(r_val))


def _combine_ast_str_pairs(left: List[str], right: List[str], is_div: bool) -> List[str]:
    """Combina liste di prefissi/suffissi per concatenazione (+) o Path join (/) gestendo RHS radicato (EX-02)."""
    sep = "/" if is_div else ""
    out: List[str] = []
    for l_val in left[:4]:
        for r_val in right[:4]:
            if is_div and _is_rooted_rhs_path(r_val):
                item = r_val
            elif is_div:
                item = f"{l_val.rstrip('/\\')}{sep}{r_val.lstrip('/\\')}"
            else:
                item = f"{l_val}{r_val}"
            if item not in out:
                out.append(item)
    return out


def _resolve_ast_call_literals(node: ast.Call, symtab: Dict[str, List[ast.AST]], depth: int) -> List[str]:
    """Risolve chiamate Path(...), PurePath(...) o os.path.join(...) con argomenti locali."""
    fn_nm = node.func.attr if isinstance(node.func, ast.Attribute) else (node.func.id if isinstance(node.func, ast.Name) else "")
    if fn_nm.lower() not in ("path", "posixpath", "windowspath", "purepath", "join") or not node.args:
        return []
    acc = resolve_ast_literals(node.args[0], symtab, depth + 1)
    for arg in node.args[1:]:
        acc = _combine_ast_str_pairs(acc, resolve_ast_literals(arg, symtab, depth + 1), is_div=True)
    return acc


def _resolve_ast_joined_str(node: ast.JoinedStr, symtab: Dict[str, List[ast.AST]], depth: int) -> List[str]:
    """Risolve i segmenti di una f-string AST utilizzando il symtab locale."""
    parts: List[str] = [""]
    for v in node.values:
        if isinstance(v, ast.Constant) and isinstance(v.value, str):
            sub = [v.value]
        elif isinstance(v, ast.FormattedValue):
            sub = resolve_ast_literals(v.value, symtab, depth + 1)
        else:
            sub = []
        if not sub:
            return []
        parts = _combine_ast_str_pairs(parts, sub, False)
    return parts


def _resolve_ast_name(node: ast.Name, symtab: Dict[str, List[ast.AST]], depth: int) -> List[str]:
    """Risolve i valori stringa associati a un identificatore nel symtab locale."""
    vals: List[str] = []
    for expr in symtab.get(node.id, [])[:4]:
        for item in resolve_ast_literals(expr, symtab, depth + 1):
            if item not in vals:
                vals.append(item)
    return vals


def _resolve_ast_ifexp(node: ast.IfExp, symtab: Dict[str, List[ast.AST]], depth: int) -> List[str]:
    """Raccoglie tutti i letterali dei rami if-else per controllo fail-closed."""
    vals = list(resolve_ast_literals(node.body, symtab, depth + 1))
    for item in resolve_ast_literals(node.orelse, symtab, depth + 1):
        if item not in vals:
            vals.append(item)
    return vals


def _resolve_ast_subscript(node: ast.Subscript, symtab: Dict[str, List[ast.AST]], depth: int) -> List[str]:
    """Raccoglie i letterali da tuple/liste indicizzate per impedire bypass per indice."""
    container = node.value
    if isinstance(container, ast.Name) and symtab.get(container.id):
        container = symtab[container.id][0]
    if not isinstance(container, (ast.Tuple, ast.List)):
        return []
    vals: List[str] = []
    for elt in container.elts[:8]:
        for item in resolve_ast_literals(elt, symtab, depth + 1):
            if item not in vals:
                vals.append(item)
    return vals


def _resolve_ast_compound(node: ast.AST, symtab: Dict[str, List[ast.AST]], depth: int) -> List[str]:
    """Delega la risoluzione dei nodi AST composti JoinedStr, IfExp, Subscript e Call."""
    if isinstance(node, ast.JoinedStr):
        return _resolve_ast_joined_str(node, symtab, depth)
    if isinstance(node, ast.IfExp):
        return _resolve_ast_ifexp(node, symtab, depth)
    if isinstance(node, ast.Subscript):
        return _resolve_ast_subscript(node, symtab, depth)
    return _resolve_ast_call_literals(node, symtab, depth) if isinstance(node, ast.Call) else []


def resolve_ast_literals(node: ast.AST, symtab: Dict[str, List[ast.AST]], depth: int = 0) -> List[str]:
    """Risolve letterali stringa AST attraverso variabili, Path(), +, /, f-string e contenitori."""
    if depth >= 6:
        return []
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.Name):
        return _resolve_ast_name(node, symtab, depth)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
        return _combine_ast_str_pairs(resolve_ast_literals(node.left, symtab, depth + 1), resolve_ast_literals(node.right, symtab, depth + 1), isinstance(node.op, ast.Div))
    return _resolve_ast_compound(node, symtab, depth)


def collect_resolved_ast_hints(node: ast.AST, symtab: Dict[str, List[ast.AST]], depth: int = 0) -> List[str]:
    """Raccoglie hint testuali dal sottoalbero AST espandendo i riferimenti locali in symtab."""
    if depth >= 6:
        return []
    hints: List[str] = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            hints.append(sub.value)
        elif isinstance(sub, ast.Name):
            hints.append(sub.id)
            for bound in symtab.get(sub.id, [])[:4]:
                hints.extend(collect_resolved_ast_hints(bound, symtab, depth + 1))
        elif isinstance(sub, ast.Attribute):
            hints.append(sub.attr)
    return hints


_OS_ENV_MODULES = frozenset(("os", "nt", "posix"))
_TEMP_ENV_KEYS = frozenset(("TEMP", "TMP"))


def _is_os_environ_attr(node: ast.AST) -> bool:
    """Verifica se un nodo AST rappresenta os.environ, nt.environ o posix.environ."""
    if not isinstance(node, ast.Attribute) or node.attr.lower() != "environ":
        return False
    return isinstance(node.value, ast.Name) and node.value.id.lower() in _OS_ENV_MODULES


def _is_safe_os_temp_subscript(sub: ast.AST) -> bool:
    """Consente os|nt|posix.environ['TEMP'|'TMP'] come base TEMP sicura."""
    if not isinstance(sub, ast.Subscript) or not isinstance(sub.slice, ast.Constant):
        return False
    key = sub.slice.value
    return isinstance(key, str) and key.upper() in _TEMP_ENV_KEYS and _is_os_environ_attr(sub.value)


def _is_safe_os_temp_arg0(sub: ast.Call) -> bool:
    """Verifica un solo argomento letterale 'TEMP' o 'TMP' senza keyword."""
    if len(sub.args) != 1 or sub.keywords or not isinstance(sub.args[0], ast.Constant):
        return False
    arg0 = sub.args[0].value
    return isinstance(arg0, str) and arg0.upper() in _TEMP_ENV_KEYS


def _is_safe_os_temp_call(sub: ast.Call) -> bool:
    """Consente os|nt|posix.getenv e environ.get su chiave 'TEMP' o 'TMP'."""
    if not _is_safe_os_temp_arg0(sub) or not isinstance(sub.func, ast.Attribute):
        return False
    fn = sub.func
    attr_low = fn.attr.lower()
    if attr_low == "getenv" and isinstance(fn.value, ast.Name):
        return fn.value.id.lower() in _OS_ENV_MODULES
    return attr_low == "get" and _is_os_environ_attr(fn.value)


def _is_unsafe_ast_subnode(sub: ast.AST) -> bool:
    """Rileva costrutti AST dinamici o chiamate non consentite nel target."""
    if _is_safe_os_temp_subscript(sub) or (isinstance(sub, ast.Call) and _is_safe_os_temp_call(sub)):
        return False
    if isinstance(sub, _UNSAFE_DYN_AST_TYPES):
        return True
    if not isinstance(sub, ast.Call):
        return False
    fn = sub.func
    fn_nm = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
    return fn_nm.lower() not in _SAFE_DYN_CALL_NAMES


def has_unsafe_dynamic_ast(node: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]] = None, depth: int = 0) -> bool:
    """Verifica se target o variabili legate usano indicizzazioni, rami o chiamate dinamiche."""
    if depth >= 6:
        return False
    for sub in ast.walk(node):
        if _is_unsafe_ast_subnode(sub):
            return True
        if symtab and isinstance(sub, ast.Name) and any(
            has_unsafe_dynamic_ast(b, symtab, depth + 1) for b in symtab.get(sub.id, [])[:4]
        ):
            return True
    return False
