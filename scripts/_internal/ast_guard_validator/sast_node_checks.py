# [ROLE]: Pure-stdlib SAST AST node evaluators for namespace, attribute, compare, and imports.
"""Pure-stdlib SAST AST node-level evaluators and dangerous-symbol sets for sast_checker."""

from __future__ import annotations

import ast
from typing import Any, Optional, Set

DANGEROUS_MODULES: Set[str] = {
    "builtins",
    "__builtins__",
    "os",
    "posix",
    "nt",
    "subprocess",
    "pty",
    "ctypes",
    "shutil",
    "pickle",
    "marshal",
    "importlib",
    "inspect",
}
GRANT_SNAPSHOT_NAMES: Set[str] = {
    "grants",
    "snapshots",
    "grant_list",
    "snapshot_list",
    "grant_items",
    "snapshot_items",
    "bandi_grants",
}
_STANDALONE_DANGEROUS_ATTRS: Set[str] = {
    "os.system",
    "os.popen",
    "nt.system",
    "nt.popen",
    "posix.system",
    "posix.popen",
    "pty.spawn",
    "asyncio.create_subprocess_shell",
    "pickle.loads",
    "pickle.load",
    "_pickle.loads",
    "_pickle.load",
    "marshal.loads",
    "marshal.load",
    "builtins.eval",
    "builtins.exec",
    "builtins.compile",
    "builtins.__import__",
    "__builtins__.eval",
    "__builtins__.exec",
    "__builtins__.compile",
    "__builtins__.__import__",
}


def _is_namespace_call(checker: Any, node: ast.Call) -> bool:
    fn_sym = checker._resolve_symbol_expr(node.func)
    if fn_sym in (
        "globals",
        "locals",
        "vars",
        "builtins.globals",
        "builtins.locals",
        "builtins.vars",
        "__builtins__.globals",
        "__builtins__.locals",
        "__builtins__.vars",
    ):
        return True
    if (
        fn_sym in ("getattr", "builtins.getattr", "__builtins__.getattr")
        and len(node.args) >= 2
        and checker._eval_const_str_expr(node.args[1])
        in ("__builtins__", "builtins", "__dict__", "__globals__")
    ):
        return True
    if (
        isinstance(node.func, ast.Attribute)
        and node.func.attr in ("get", "pop", "setdefault")
        and checker._is_sys_modules_expr(node.func.value)
        and node.args
    ):
        return checker._eval_const_str_expr(
            node.args[0]
        ) in DANGEROUS_MODULES or checker._has_reverse_slice_expr(node.args[0])
    return False


def _is_namespace_subscript(checker: Any, node: ast.Subscript) -> bool:
    if checker._is_sys_modules_expr(node.value) and (
        checker._eval_const_str_expr(node.slice) in DANGEROUS_MODULES
        or checker._has_reverse_slice_expr(node.slice)
    ):
        return True
    return checker._eval_const_str_expr(node.slice) in (
        "__builtins__",
        "builtins",
        "__dict__",
        "__globals__",
    )


def is_namespace_expr(checker: Any, node: ast.AST) -> bool:
    """
    Identifica globals(), locals(), vars(), builtins, __builtins__, sys.modules['builtins'] e alias.
    """
    if isinstance(node, ast.Name):
        resolved = checker._resolve_symbol_expr(node)
        return (
            node.id in ("__builtins__", "builtins", "__dict__")
            or resolved in ("__builtins__", "builtins", "__dict__")
            or node.id in checker._namespace_vars
        )
    if isinstance(node, ast.Call):
        return _is_namespace_call(checker, node)
    if isinstance(node, ast.Attribute) and node.attr in (
        "__builtins__",
        "__dict__",
        "__globals__",
        "f_globals",
        "f_locals",
        "f_builtins",
    ):
        return True
    return _is_namespace_subscript(checker, node) if isinstance(node, ast.Subscript) else False


def is_grant_or_snapshot_expr(checker: Any, node: ast.AST) -> bool:
    candidates = [ast.unparse(node).lower().strip()]
    if resolved := checker._resolve_symbol_expr(node):
        candidates.append(resolved.lower().strip())
    return any((c[5:] if c.startswith("self.") else c) in GRANT_SNAPSHOT_NAMES for c in candidates)


def _is_standalone_dangerous_attr(resolved_attr: str) -> bool:
    if resolved_attr in _STANDALONE_DANGEROUS_ATTRS:
        return True
    if "." in resolved_attr:
        mod, attr = resolved_attr.rsplit(".", 1)
        if mod in ("os", "nt", "posix") and attr.startswith(("exec", "spawn")):
            return True
    return False


def _check_namespace_subscript(
    checker: Any, node: ast.Subscript, key_str: Optional[str], rev_slice: bool
) -> None:
    is_attr_dict = (
        isinstance(node.value, ast.Attribute)
        and node.value.attr == "__dict__"
        and not checker._is_namespace_expr(node.value.value)
    )
    if (
        not is_attr_dict
        or key_str in checker._DANGEROUS_LOOKUP_SYMS
        or rev_slice
        or key_str is None
    ):
        checker._emit_sast(
            key_str or "namespace_subscript",
            node,
            f"Unsafe dynamic namespace subscript access '{key_str or '<dynamic>'}' detected.",
        )


def check_subscript_node(checker: Any, node: ast.Subscript) -> None:
    """Rileva lookup dinamici su sys.modules, namespace o slice invertiti."""
    if not isinstance(node.ctx, ast.Load):
        return
    key_str = checker._eval_const_str_expr(node.slice)
    rev_slice = not isinstance(node.slice, ast.Slice) and checker._has_reverse_slice_expr(
        node.slice
    )
    if checker._is_sys_modules_expr(node.value):
        if key_str in checker._DANGEROUS_MODULES or rev_slice:
            checker._emit_sast(
                "sys.modules",
                node,
                f"Unsafe dynamic module lookup sys.modules[{key_str or '<reversed>'!r}] detected.",
            )
        elif not checker.is_test_file and key_str == "pytest":
            checker._emit_gaming_violation(
                "SAST-GAMING-D01", node, "Direct sys.modules['pytest'] sniffing detected."
            )
    elif checker._is_namespace_expr(node.value):
        _check_namespace_subscript(checker, node, key_str, rev_slice)
    elif rev_slice and key_str in checker._DANGEROUS_LOOKUP_SYMS:
        checker._emit_sast(key_str, node, f"Obfuscated reverse-slice lookup '{key_str}' detected.")


def _check_standalone_attr_reference(checker: Any, node: ast.Attribute, resolved_attr: str) -> None:
    if (
        resolved_attr
        and isinstance(node.ctx, ast.Load)
        and id(node) not in getattr(checker, "_direct_call_func_ids", ())
        and _is_standalone_dangerous_attr(resolved_attr)
    ):
        checker._emit_sast(
            resolved_attr,
            node,
            f"Unsafe standalone reference to dangerous attribute '{resolved_attr}' detected.",
        )


def check_attribute_node(checker: Any, node: ast.Attribute) -> None:
    """Rileva accessi a ctypes.windll, MRO, frame e riferimenti standalone a sink SAST."""
    resolved_attr = checker._resolve_symbol_expr(node)
    if resolved_attr == "ctypes.windll" or (
        isinstance(node.value, ast.Name) and checker._resolve_symbol_expr(node.value) == "windll"
    ):
        checker._emit_sast(
            "ctypes.windll",
            node,
            (
                "Unsafe raw 'ctypes.windll' access detected; use ctypes.WinDLL(..., "
                "use_last_error=True)."
            ),
        )
    elif node.attr in checker._MRO_EVASION_ATTRS:
        checker._emit_sast(
            node.attr,
            node,
            f"Unsafe MRO/namespace introspection attribute '.{node.attr}' detected.",
        )
    elif not checker.is_test_file and node.attr in checker._FRAME_ATTRS:
        checker._emit_gaming_violation(
            "SAST-GAMING-D02", node, f"Prohibited frame attribute access '.{node.attr}' detected."
        )
    else:
        _check_standalone_attr_reference(checker, node, resolved_attr)


def _is_len_grant_call(checker: Any, op_node: ast.AST) -> bool:
    return (
        isinstance(op_node, ast.Call)
        and checker._resolve_symbol_expr(op_node.func)
        in ("len", "builtins.len", "__builtins__.len")
        and len(op_node.args) == 1
        and checker._is_grant_or_snapshot_expr(op_node.args[0])
    )


def _is_thresh_const_int(op_node: ast.AST) -> bool:
    return (
        isinstance(op_node, ast.Constant)
        and isinstance(op_node.value, int)
        and not isinstance(op_node.value, bool)
        and op_node.value >= 10
    )


def check_compare_node(checker: Any, node: ast.Compare) -> None:
    """Rileva sniffing di pytest in sys.modules e soglie gaming in src non-business."""
    if checker.is_test_file:
        return
    if checker._eval_const_str_expr(node.left) == "pytest":
        for comp in node.comparators:
            if checker._is_sys_modules_expr(comp) or (
                isinstance(comp, ast.Attribute) and comp.attr == "modules"
            ):
                checker._emit_gaming_violation(
                    "SAST-GAMING-D01", node, "sys.modules 'pytest' membership sniffing detected."
                )
    if checker.in_src_app and not getattr(checker, "in_business_app", False):
        ops = (node.left, *node.comparators)
        if any(_is_len_grant_call(checker, o) for o in ops) and any(
            _is_thresh_const_int(o) for o in ops
        ):
            checker._emit_gaming_violation(
                "SAST-GAMING-D04",
                node,
                "Conditional branching on len(grant/snapshot) >= 10 detected.",
            )


def check_binop_node(checker: Any, node: ast.BinOp) -> bool:
    """Verifica traversal su '/' e token gaming su '+'; ritorna True se skippa generic_visit."""
    if isinstance(node.op, ast.Div) and not checker.is_self_validator:
        if checker._has_traversal_in_node(node.right) or checker._has_traversal_in_node(node.left):
            checker._emit_sast(
                "Path.traversal",
                node,
                "Unsafe constant '..' path traversal via '/' operator detected.",
            )
    if not checker.is_test_file and not checker.is_self_validator and isinstance(node.op, ast.Add):
        combined = checker._eval_const_str_expr(node)
        if combined and (
            checker._TOK_PYTEST_CUR in combined or checker._TOK_NK_SANDBOX in combined
        ):
            checker._emit_gaming_violation(
                "SAST-GAMING-D01",
                node,
                f"Test or sandbox environment string concatenation '{combined}' detected.",
            )
            return True
    return False


def check_constant_node(checker: Any, node: ast.Constant) -> None:
    """Controlla costanti stringa vietate o hardcoded in codice non-test."""
    if checker.is_test_file or checker.is_self_validator or not isinstance(node.value, str):
        return
    val = node.value
    if checker._TOK_PYTEST_CUR in val or checker._TOK_NK_SANDBOX in val:
        checker._emit_gaming_violation(
            "SAST-GAMING-D01", node, f"Test or sandbox environment sniffing '{val}' detected."
        )
    if checker.in_src_app:
        if checker._TOK_EXT_PROJ.lower() in val.lower():
            checker._emit_gaming_violation(
                "SAST-GAMING-D03",
                node,
                "Hardcoded external project host path in application code detected.",
            )
        for bad_tok in checker._SUSPICIOUS_HARDCODED_TOKENS:
            if bad_tok in val:
                checker._emit_gaming_violation(
                    "SAST-GAMING-D04",
                    node,
                    (
                        f"Suspicious hardcoded gaming constant '{bad_tok}' "
                        "in application code detected."
                    ),
                )


def check_import_node(checker: Any, node: ast.Import) -> None:
    for alias in node.names:
        bound = alias.asname if alias.asname else alias.name.split(".")[0]
        checker._imported_aliases[bound] = alias.name if alias.asname else bound
        checker._symbol_aliases.pop(bound, None)
        if (
            alias.name in ("unittest.mock", "mock")
            or alias.name.startswith(("unittest.mock.", "mock."))
            or any(m in (alias.asname or alias.name) for m in checker._MOCK_SYMBOLS)
        ):
            checker._emit_sast(
                alias.name, node, "Zero-Mock violation: unittest.mock or MagicMock import detected."
            )


def check_import_from_node(checker: Any, node: ast.ImportFrom) -> None:
    for alias in node.names:
        bound = alias.asname or alias.name
        if node.module:
            checker._imported_aliases[bound] = f"{node.module}.{alias.name}"
            checker._symbol_aliases.pop(bound, None)
        if (
            alias.name in checker._MOCK_SYMBOLS
            or node.module in ("unittest.mock", "mock")
            or (node.module and node.module.startswith(("unittest.mock.", "mock.")))
            or (node.module == "unittest" and alias.name == "mock")
        ):
            checker._emit_sast(
                alias.name, node, "Zero-Mock violation: unittest.mock / MagicMock import detected."
            )
        elif node.module == "ctypes" and alias.name == "windll":
            checker._emit_sast(
                "ctypes.windll",
                node,
                (
                    "Unsafe raw 'ctypes.windll' import detected; use ctypes.WinDLL(..., "
                    "use_last_error=True)."
                ),
            )


__all__ = [
    "DANGEROUS_MODULES",
    "GRANT_SNAPSHOT_NAMES",
    "check_attribute_node",
    "check_binop_node",
    "check_compare_node",
    "check_constant_node",
    "check_import_from_node",
    "check_import_node",
    "check_subscript_node",
    "is_grant_or_snapshot_expr",
    "is_namespace_expr",
]
