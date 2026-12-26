# [ROLE]: SAST ast.Call checks for dynamic imports, subprocess, YAML, path traversal, and SQL.
"""Controlli SAST su nodi ast.Call, import dinamici, subprocess, yaml, path e SQL."""

from __future__ import annotations

import ast
from typing import Any, List, Optional, Set, Tuple

from _internal.ast_guard_validator.sast_expr_eval import (
    detect_sql_injection_kind,
    is_falsy_constant_expr,
    resolve_tainted_sql_name,
)

_BANNED_INDIRECT_CALLABLES: Set[str] = {
    "eval",
    "exec",
    "compile",
    "__import__",
    "builtins.eval",
    "builtins.exec",
    "builtins.compile",
    "builtins.__import__",
    "__builtins__.eval",
    "__builtins__.exec",
    "__builtins__.compile",
    "__builtins__.__import__",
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
    "yaml.load",
    "yaml.load_all",
    "yaml.full_load",
    "yaml.full_load_all",
    "yaml.unsafe_load",
    "yaml.unsafe_load_all",
}
_GETATTR_RESOLVED_SYMS: Tuple[str, ...] = (
    "getattr",
    "builtins.getattr",
    "__builtins__.getattr",
    "__getattribute__",
    "builtins.__getattribute__",
    "__builtins__.__getattribute__",
    "object.__getattribute__",
    "type.__getattribute__",
)
_EVAL_EXEC_RESOLVED_SYMS: Tuple[str, ...] = (
    "eval",
    "exec",
    "compile",
    "builtins.eval",
    "builtins.exec",
    "builtins.compile",
    "__builtins__.eval",
    "__builtins__.exec",
    "__builtins__.compile",
)
_DESER_RESOLVED_SYMS: Tuple[str, ...] = (
    "pickle.loads",
    "pickle.load",
    "_pickle.loads",
    "_pickle.load",
    "marshal.loads",
    "marshal.load",
)
_OPEN_RESOLVED_SYMS: Tuple[str, ...] = ("open", "builtins.open", "__builtins__.open", "io.open")
_OS_PATH_FS_SYMS: Tuple[str, ...] = (
    "os.path.join",
    "posixpath.join",
    "ntpath.join",
    "os.makedirs",
    "os.mkdir",
)
_STACK_GAMING_SYMS: Tuple[str, ...] = (
    "currentframe",
    "_getframe",
    "inspect.currentframe",
    "inspect.stack",
    "sys._getframe",
)


def _sast_consts() -> Any:
    from _internal.ast_guard_validator import sast_checker

    return sast_checker


def _expand_arg_nodes(nodes: List[ast.AST]) -> List[ast.AST]:
    """Espande superficialmente contenitori e Starred preservando i nodi originali."""
    expanded: List[ast.AST] = []
    for item in nodes:
        expanded.append(item)
        if isinstance(item, ast.Starred):
            expanded.append(item.value)
            if isinstance(item.value, (ast.List, ast.Tuple, ast.Set)):
                expanded.extend(item.value.elts)
        elif isinstance(item, (ast.List, ast.Tuple, ast.Set)):
            expanded.extend(item.elts)
    return expanded


def _iter_call_arg_nodes(node: ast.Call) -> List[ast.AST]:
    """Restituisce tutti i nodi argomento posizionali e keyword di ast.Call."""
    raw = list(node.args) + [kw.value for kw in node.keywords]
    return _expand_arg_nodes(raw)


def _check_import_mod_arg(checker: Any, node: ast.Call, arg_node: ast.AST) -> bool:
    """Verifica un singolo argomento di importlib.import_module; True se emessa violazione."""
    if checker._has_reverse_slice_expr(arg_node):
        checker._emit_sast(
            "importlib.import_module",
            node,
            "Unsafe reverse-slice obfuscation in 'importlib.import_module()' detected.",
        )
        return True
    mod_arg = checker._eval_const_str_expr(arg_node)
    if mod_arg and mod_arg.strip().split(".")[0] in _sast_consts().DANGEROUS_MODULES | {"sys"}:
        checker._emit_sast(
            "importlib.import_module",
            node,
            f"Unsafe dynamic import 'importlib.import_module({mod_arg!r})' detected.",
        )
        return True
    return False


def _iter_import_mod_candidates(node: ast.Call) -> List[ast.AST]:
    """Raccoglie argomenti posizionali e keyword name=/package= di import_module."""
    return list(node.args[:1]) + [kw.value for kw in node.keywords if kw.arg in ("name", "package")]


def check_import_module_call(checker: Any, node: ast.Call) -> None:
    """Rileva import dinamici vietati o offuscati tramite importlib.import_module."""
    any(_check_import_mod_arg(checker, node, arg) for arg in _iter_import_mod_candidates(node))


def _check_subprocess_cmd_keywords(checker: Any, symbol: str, node: ast.Call) -> None:
    """Verifica argomenti args=/cmd=/executable=/cwd= e posizionali di subprocess."""
    cmd_nodes: List[ast.AST] = list(node.args[:1]) + [
        kw.value for kw in node.keywords if kw.arg in ("args", "cmd", "executable", "cwd")
    ]
    for cand in _expand_arg_nodes(cmd_nodes):
        if checker._has_reverse_slice_expr(cand):
            checker._emit_sast(
                symbol, node, f"Unsafe reverse-slice obfuscation in '{symbol}()' detected."
            )
            return
        if checker._has_traversal_in_node(cand):
            checker._emit_sast(
                symbol, node, f"Unsafe constant '..' path traversal in '{symbol}()' detected."
            )
            return
        hit = checker._find_literal_env_token_in_node(cand)
        if hit:
            checker._emit_sast(
                symbol,
                node,
                (
                    f"[RULE-NO-LITERAL-ENV-PATH] Unexpanded literal env path '{hit}' "
                    f"passed to '{symbol}()'; use tempfile.gettempdir() or os.environ.get()."
                ),
            )
            return


def _is_sanctioned_platform_runner_shell(checker: Any, shell_val: ast.AST) -> bool:
    """Consente solo shell=effective_shell nel wrapper sicuro scripts/platform_runner.py."""
    norm_t = str(getattr(checker, "target_file", "") or "").replace("\\", "/").lower()
    is_runner = norm_t == "scripts/platform_runner.py" or norm_t.endswith(
        "/scripts/platform_runner.py"
    )
    return bool(is_runner and isinstance(shell_val, ast.Name) and shell_val.id == "effective_shell")


def _check_shell_arg(
    checker: Any, symbol: str, node: ast.Call, shell_val: ast.AST, is_positional: bool = False
) -> bool:
    """Blocca shell=True o shell=var non staticamente falsy nei wrapper subprocess."""
    if checker._is_truthy_constant_expr(shell_val):
        kind = "positional shell" if is_positional else "shell"
        checker._emit_sast(
            symbol, node, f"Unsafe truthy {kind} parameter in '{symbol}(..., shell=...)' detected."
        )
        return True
    if not is_falsy_constant_expr(checker, shell_val) and not _is_sanctioned_platform_runner_shell(
        checker, shell_val
    ):
        checker._emit_sast(
            symbol,
            node,
            f"Unsafe dynamic shell variable/expression in '{symbol}(..., shell=...)' detected.",
        )
        return True
    return False


def check_subprocess_call(checker: Any, symbol: str, attr: str, node: ast.Call) -> None:
    """Verifica shell=True/var, getoutput, *args/**kwargs e args=/cmd= nei wrapper subprocess."""
    if attr in ("getoutput", "getstatusoutput"):
        checker._emit_sast(symbol, node, f"Unsafe implicit shell execution '{symbol}()' detected.")
        return
    if any(isinstance(a, ast.Starred) for a in node.args):
        checker._emit_sast(
            symbol, node, f"Unsafe starred *args unpacking in '{symbol}()' detected."
        )
        return
    for kw in node.keywords:
        if kw.arg is None:
            checker._emit_sast(
                symbol, node, f"Unsafe arbitrary **kwargs unpacking in '{symbol}()' detected."
            )
            return
        if kw.arg == "shell" and _check_shell_arg(checker, symbol, node, kw.value):
            return
    if len(node.args) >= 9 and _check_shell_arg(
        checker, symbol, node, node.args[8], is_positional=True
    ):
        return
    _check_subprocess_cmd_keywords(checker, symbol, node)


def _find_yaml_loader_node(node: ast.Call) -> Optional[ast.AST]:
    for kw in node.keywords:
        if kw.arg == "Loader":
            return kw.value
    return node.args[1] if len(node.args) >= 2 else None


def _is_safe_yaml_loader(checker: Any, loader_node: Optional[ast.AST]) -> bool:
    if loader_node is None:
        return False
    loader_sym = checker._resolve_symbol_expr(loader_node) or ""
    loader_tail = loader_sym.split(".")[-1] if loader_sym else ""
    if loader_tail in ("SafeLoader", "CSafeLoader"):
        return True
    return isinstance(loader_node, ast.Attribute) and loader_node.attr in (
        "SafeLoader",
        "CSafeLoader",
    )


def check_yaml_call(checker: Any, attr: str, node: ast.Call) -> None:
    """Impone SafeLoader o CSafeLoader nelle chiamate PyYAML."""
    if attr in ("unsafe_load", "unsafe_load_all", "full_load", "full_load_all"):
        checker._emit_sast(
            f"yaml.{attr}", node, f"Unsafe 'yaml.{attr}()' deserialization detected."
        )
        return
    if attr in ("load", "load_all") and not _is_safe_yaml_loader(
        checker, _find_yaml_loader_node(node)
    ):
        checker._emit_sast(
            f"yaml.{attr}", node, f"Unsafe 'yaml.{attr}()' without SafeLoader detected."
        )


def check_path_traversal_args(checker: Any, symbol: str, node: ast.Call) -> None:
    """Blocca argomenti costanti (posizionali o keyword) con segmento '..' in API filesystem."""
    for arg in _iter_call_arg_nodes(node):
        if checker._has_traversal_in_node(arg):
            checker._emit_sast(
                symbol, node, f"Unsafe constant '..' path traversal in '{symbol}()' detected."
            )
            return


def check_literal_env_path_args(checker: Any, symbol: str, node: ast.Call) -> None:
    """Rileva variabili ambiente letterali non espanse passate a API filesystem/path."""
    for arg in _iter_call_arg_nodes(node):
        hit = checker._find_literal_env_token_in_node(arg)
        if hit:
            checker._emit_sast(
                symbol,
                node,
                (
                    f"[RULE-NO-LITERAL-ENV-PATH] Unexpanded literal env path '{hit}' "
                    f"passed to '{symbol}()'; use tempfile.gettempdir() or os.environ.get()."
                ),
            )
            return


_DANGER_ATTR_MOD_ROOTS = (
    "os",
    "nt",
    "posix",
    "pty",
    "subprocess",
    "builtins",
    "__builtins__",
    "pickle",
    "marshal",
)


def _is_unsafe_dyn_attr_target(
    sc: Any, target_root: str, attr_arg: Optional[str], has_rev: bool, is_ns_target: bool
) -> bool:
    if has_rev or is_ns_target or attr_arg in (sc.DANGEROUS_LOOKUP_SYMS | sc.MRO_EVASION_ATTRS):
        return True
    if target_root not in _DANGER_ATTR_MOD_ROOTS:
        return False
    return (
        attr_arg is None
        or attr_arg in sc.DANGEROUS_LOOKUP_SYMS
        or attr_arg.startswith(("exec", "spawn"))
    )


def _check_dyn_attr_gaming(
    checker: Any, node: ast.Call, target_root: str, attr_arg: Optional[str], api_name: str
) -> bool:
    if checker.is_test_file:
        return False
    is_inspect = target_root == "inspect" and attr_arg in ("currentframe", "stack")
    is_sys = target_root == "sys" and attr_arg in ("_getframe", "modules")
    if not (is_inspect or is_sys):
        return False
    rule = "SAST-GAMING-D01" if attr_arg == "modules" else "SAST-GAMING-D02"
    checker._emit_gaming_violation(
        rule, node, f"Prohibited {api_name} introspection '{target_root}.{attr_arg}' detected."
    )
    return True


def check_dynamic_attr_access(
    checker: Any, node: ast.Call, target_arg: ast.AST, name_arg: ast.AST, api_name: str
) -> bool:
    """Verifica accessi dinamici tramite getattr o __getattribute__."""
    sc = _sast_consts()
    attr_arg = checker._eval_const_str_expr(name_arg)
    has_rev = checker._has_reverse_slice_expr(name_arg)
    is_ns_target = checker._is_namespace_expr(target_arg)
    target_sym = checker._resolve_symbol_expr(target_arg) or ""
    target_root = target_sym.split(".")[0] if target_sym else ""
    if target_root == "ctypes" and attr_arg == "windll":
        checker._emit_sast(
            "ctypes.windll", node, f"Unsafe dynamic {api_name} access to 'ctypes.windll' detected."
        )
        return False
    if _is_unsafe_dyn_attr_target(sc, target_root, attr_arg, has_rev, is_ns_target):
        checker._emit_sast(
            api_name,
            node,
            f"Unsafe dynamic {api_name} access '{attr_arg or '<dynamic>'}' detected.",
        )
        return False
    return _check_dyn_attr_gaming(checker, node, target_root, attr_arg, api_name)


def _check_dunder_import_call(checker: Any, node: ast.Call) -> None:
    """Verifica argomenti posizionali e keyword name= di __import__()."""
    cand_nodes: List[ast.AST] = list(node.args[:1]) + [
        kw.value for kw in node.keywords if kw.arg == "name"
    ]
    for arg_node in cand_nodes:
        if checker._has_reverse_slice_expr(arg_node):
            checker._emit_sast(
                "__import__", node, "Unsafe reverse-slice obfuscation in '__import__()' detected."
            )
            return
        mod_arg = checker._eval_const_str_expr(arg_node)
        if mod_arg and mod_arg.split(".")[0] in _sast_consts().DANGEROUS_MODULES | {"sys"}:
            checker._emit_sast(
                "__import__", node, f"Unsafe dynamic import '__import__({mod_arg!r})' detected."
            )
            return


def _extract_getattr_pair(node: ast.Call) -> Optional[Tuple[ast.AST, ast.AST]]:
    """Estrae coppia (oggetto, nome_attributo) da args o kwargs di getattr/__getattribute__."""
    if len(node.args) >= 2:
        return node.args[0], node.args[1]
    obj_node: Optional[ast.AST] = node.args[0] if node.args else None
    name_node: Optional[ast.AST] = None
    for kw in node.keywords:
        if kw.arg in ("object", "obj") and obj_node is None:
            obj_node = kw.value
        elif kw.arg == "name":
            name_node = kw.value
    if obj_node is not None and name_node is not None:
        return obj_node, name_node
    return None


def _check_single_sql_arg(checker: Any, attr: str, node: ast.Call, sql_node: ast.AST) -> bool:
    """Verifica un singolo argomento SQL diretto o variabile tainted 1-hop; True se segnalato."""
    inj_kind = detect_sql_injection_kind(checker, sql_node)
    if inj_kind:
        checker._emit_sast(attr, node, f"Unsafe SQL {inj_kind} injection in '.{attr}()' detected.")
        return True
    if isinstance(sql_node, ast.Name):
        taint_kind = resolve_tainted_sql_name(checker, sql_node.id)
        if taint_kind:
            checker._emit_sast(
                attr,
                node,
                (
                    f"Unsafe 1-hop tainted SQL variable '{sql_node.id}' ({taint_kind}) "
                    f"in '.{attr}()' detected."
                ),
            )
            return True
    return False


def _check_sql_execute_call(checker: Any, attr: str, node: ast.Call) -> None:
    """Verifica SQL injection diretta e variabili SQL tainted 1-hop su execute/executemany."""
    sql_nodes: List[ast.AST] = list(node.args[:1]) + [
        kw.value for kw in node.keywords if kw.arg in ("sql", "query", "statement", "command")
    ]
    for sql_node in sql_nodes:
        if _check_single_sql_arg(checker, attr, node, sql_node):
            return


def _is_banned_indirect_callable(resolved_sym: str) -> bool:
    """Verifica se un argomento callable passato a map/partial punta a sink SAST."""
    if resolved_sym in _BANNED_INDIRECT_CALLABLES:
        return True
    if "." in resolved_sym:
        mod, attr = resolved_sym.rsplit(".", 1)
        if mod == "subprocess" or (
            mod in ("os", "nt", "posix") and attr.startswith(("exec", "spawn"))
        ):
            return True
    return False


def _check_methodcaller_attrgetter_call(checker: Any, node: ast.Call, resolved: str) -> None:
    """Verifica attrgetter e methodcaller rispetto a lookup pericolosi o offuscati."""
    sc = _sast_consts()
    is_mc = resolved in ("methodcaller", "operator.methodcaller")
    emit_sym = "operator.methodcaller" if is_mc else "operator.attrgetter"
    args_to_scan = node.args[:1] if is_mc else node.args
    mc_extra = (
        {"system", "popen", "eval", "exec", "compile", "__import__", "load", "loads"}
        if is_mc
        else set()
    )
    banned_attrs = sc.DANGEROUS_LOOKUP_SYMS | sc.MRO_EVASION_ATTRS | mc_extra
    for ag_arg in args_to_scan:
        if checker._has_reverse_slice_expr(ag_arg):
            checker._emit_sast(
                emit_sym, node, f"Unsafe reverse-slice obfuscation in '{emit_sym}()' detected."
            )
            return
        attr_s = checker._eval_const_str_expr(ag_arg)
        if attr_s and any(
            p in banned_attrs or (is_mc and p.startswith(("exec", "spawn")))
            for p in attr_s.split(".")
        ):
            checker._emit_sast(emit_sym, node, f"Unsafe '{emit_sym}({attr_s!r})' detected.")
            return


def _find_banned_indirect_target(checker: Any, node: ast.Call) -> Optional[str]:
    """Individua il primo callable SAST vietato passato per posizione o keyword func=."""
    cb_nodes: List[ast.AST] = list(node.args[:1]) + [
        kw.value for kw in node.keywords if kw.arg == "func"
    ]
    for cb_node in cb_nodes:
        target_cb = checker._resolve_symbol_expr(cb_node)
        if target_cb and _is_banned_indirect_callable(target_cb):
            return str(target_cb)
    return None


def _check_indirect_callable_call(checker: Any, node: ast.Call, resolved: str) -> None:
    """Verifica passaggi indiretti di sink vietati tramite map() o partial()."""
    target_cb = _find_banned_indirect_target(checker, node)
    if target_cb:
        checker._emit_sast(
            resolved, node, f"Unsafe indirect callable '{resolved}({target_cb}, ...)' detected."
        )


def _emit_eval_exec_compile_if_active(
    checker: Any, node: ast.Call, func: ast.expr, resolved: str
) -> None:
    """Emette violazione SAST su eval/exec/compile escludendo i parametri eval/compile in scope."""
    is_shadowed_param = (
        isinstance(func, ast.Name)
        and func.id in ("eval", "compile")
        and getattr(checker, "_is_param_in_scope", lambda _n: False)(func.id)
    )
    if not is_shadowed_param:
        sym_name = func.id if isinstance(func, ast.Name) else resolved
        checker._emit_sast(sym_name, node, f"Unsafe SAST construct '{resolved}()' detected.")


def _check_resolved_meta_or_import(
    checker: Any, node: ast.Call, func: ast.expr, resolved: str
) -> Tuple[bool, bool]:
    """Verifica eval/exec/compile, import dinamici, attrgetter/methodcaller, map/partial/getattr."""
    matched = True
    handled_gaming = False
    if resolved in _EVAL_EXEC_RESOLVED_SYMS:
        _emit_eval_exec_compile_if_active(checker, node, func, resolved)
    elif resolved in ("import_module", "importlib.import_module"):
        checker._check_import_module_call(node)
    elif (
        resolved in ("attrgetter", "operator.attrgetter", "methodcaller", "operator.methodcaller")
        and node.args
    ):
        _check_methodcaller_attrgetter_call(checker, node, resolved)
    elif resolved in ("map", "builtins.map", "partial", "functools.partial"):
        _check_indirect_callable_call(checker, node, resolved)
    elif resolved in ("__import__", "builtins.__import__", "__builtins__.__import__"):
        _check_dunder_import_call(checker, node)
    elif resolved in _GETATTR_RESOLVED_SYMS:
        pair = _extract_getattr_pair(node)
        handled_gaming = (
            check_dynamic_attr_access(checker, node, pair[0], pair[1], resolved)
            if pair is not None
            else False
        )
    else:
        matched = False
    return matched, handled_gaming


def _is_mock_resolved_sym(resolved: str, sc: Any) -> bool:
    return (
        resolved in sc.MOCK_SYMBOLS
        or any(resolved.endswith(f".{m}") for m in sc.MOCK_SYMBOLS)
        or resolved.startswith(("unittest.mock.", "mock."))
    )


def _check_resolved_mock_or_fs(
    checker: Any, node: ast.Call, func: ast.expr, resolved: str, sc: Any
) -> Tuple[bool, bool]:
    """Gestisce simboli Zero-Mock e API filesystem (open, pathlib, os.path.join/mkdir)."""
    if _is_mock_resolved_sym(resolved, sc):
        sym_mock = func.id if isinstance(func, ast.Name) else resolved
        checker._emit_sast(
            sym_mock, node, f"Zero-Mock violation: '{resolved}()' instantiation/patch detected."
        )
        return True, True
    if resolved in _OPEN_RESOLVED_SYMS:
        open_sym = "io.open" if resolved == "io.open" else "open"
        checker._check_path_traversal_args(open_sym, node)
        checker._check_literal_env_path_args(open_sym, node)
        return True, False
    if resolved in sc.PATH_CTORS or any(resolved == f"pathlib.{p}" for p in sc.PATH_CTORS):
        sym_path = func.id if isinstance(func, ast.Name) else resolved
        checker._check_path_traversal_args(sym_path, node)
        checker._check_literal_env_path_args(sym_path, node)
        return True, False
    if resolved in _OS_PATH_FS_SYMS:
        checker._check_path_traversal_args(resolved, node)
        checker._check_literal_env_path_args(resolved, node)
        return True, False
    return False, False


def _check_resolved_exec_or_subproc(checker: Any, node: ast.Call, resolved: str, sc: Any) -> None:
    """Gestisce esecuzione OS/PTY/subprocess, deserializzazione pickle/marshal e yaml."""
    if resolved == "pty.spawn":
        checker._emit_sast(
            "pty.spawn", node, "Unsafe PTY command execution 'pty.spawn()' detected."
        )
    elif resolved == "asyncio.create_subprocess_shell":
        checker._emit_sast(
            "asyncio.create_subprocess_shell",
            node,
            "Unsafe shell subprocess 'asyncio.create_subprocess_shell()' detected.",
        )
    elif "." in resolved and resolved.rsplit(".", 1)[0] in ("os", "nt", "posix"):
        os_attr = resolved.rsplit(".", 1)[1]
        if os_attr in ("system", "popen") or os_attr.startswith(("exec", "spawn")):
            checker._emit_sast(
                resolved, node, f"Unsafe OS command execution '{resolved}()' detected."
            )
    elif resolved in _DESER_RESOLVED_SYMS:
        checker._emit_sast(resolved, node, f"Unsafe deserialization '{resolved}()' detected.")
    elif resolved.startswith("subprocess."):
        sp_attr = resolved.split(".", 1)[1]
        if sp_attr in sc.SUBPROCESS_CALLS | {"getoutput", "getstatusoutput"}:
            checker._check_subprocess_call(resolved, sp_attr, node)
    elif resolved.startswith("yaml."):
        checker._check_yaml_call(resolved.split(".", 1)[1], node)


def _check_resolved_gaming(checker: Any, node: ast.Call, resolved: str, sc: Any) -> bool:
    """Verifica chiamate anti-gaming (stack introspection e fixture sandbox)."""
    if resolved in _STACK_GAMING_SYMS:
        checker._emit_gaming_violation(
            "SAST-GAMING-D02", node, f"Prohibited stack introspection '{resolved}()' detected."
        )
        return True
    if resolved == sc.TOK_FIXTURE_FN or resolved.endswith(f".{sc.TOK_FIXTURE_FN}"):
        checker._emit_gaming_violation(
            "SAST-GAMING-D03", node, f"Prohibited sandbox fixture call '{resolved}()' detected."
        )
        return True
    return False


def check_call_resolved(
    checker: Any, node: ast.Call, func: ast.expr, resolved: str
) -> Tuple[bool, bool]:
    """Verifica chiamate con simbolo risolto rispetto a SAST, Zero-Mock e gaming."""
    sc = _sast_consts()
    handled_mock = False
    matched, handled_gaming = _check_resolved_meta_or_import(checker, node, func, resolved)
    if not matched:
        matched, handled_mock = _check_resolved_mock_or_fs(checker, node, func, resolved, sc)
    if not matched:
        _check_resolved_exec_or_subproc(checker, node, resolved, sc)
    if not checker.is_test_file and not handled_gaming:
        handled_gaming = _check_resolved_gaming(checker, node, resolved, sc)
    return handled_mock, handled_gaming


def _maybe_check_attr_getattribute(
    checker: Any,
    node: ast.Call,
    func: ast.Attribute,
    val: ast.AST,
    handled_gaming: bool,
) -> bool:
    if func.attr != "__getattribute__" or not node.args or handled_gaming:
        return handled_gaming
    if (checker._resolve_symbol_expr(func) or "") in _GETATTR_RESOLVED_SYMS:
        return handled_gaming
    return bool(check_dynamic_attr_access(checker, node, val, node.args[0], "__getattribute__"))


def _check_attr_sys_modules_lookup(
    checker: Any, node: ast.Call, attr: str, k_str: Optional[str], has_rev: bool, sc: Any
) -> bool:
    if k_str in sc.DANGEROUS_MODULES or has_rev:
        checker._emit_sast(
            f"sys.modules.{attr}",
            node,
            (
                f"Unsafe dynamic module lookup "
                f"'sys.modules.{attr}({k_str or '<reversed>'!r})' detected."
            ),
        )
        return False
    if not checker.is_test_file and k_str == "pytest":
        checker._emit_gaming_violation(
            "SAST-GAMING-D01", node, f"sys.modules.{attr}('pytest') sniffing detected."
        )
        return True
    return False


def _check_attr_dict_lookup(checker: Any, node: ast.Call, val: ast.AST, attr: str, sc: Any) -> bool:
    k_node = node.args[0]
    k_str = checker._eval_const_str_expr(k_node)
    has_rev = checker._has_reverse_slice_expr(k_node)
    if checker._is_sys_modules_expr(val):
        return _check_attr_sys_modules_lookup(checker, node, attr, k_str, has_rev, sc)
    if checker._is_namespace_expr(val):
        checker._emit_sast(
            f"namespace.{attr}",
            node,
            f"Unsafe dynamic namespace lookup '.{attr}({k_str or '<dynamic>'!r})' detected.",
        )
    elif has_rev and k_str in sc.DANGEROUS_LOOKUP_SYMS:
        checker._emit_sast(
            f"reverse_lookup.{attr}",
            node,
            f"Unsafe reverse-slice lookup '.{attr}({k_str!r})' detected.",
        )
    return False


def _check_attr_gaming(checker: Any, node: ast.Call, val: ast.AST, attr: str, sc: Any) -> None:
    is_pytest_sniff = (
        attr == "get"
        and bool(node.args)
        and checker._eval_const_str_expr(node.args[0]) == "pytest"
        and isinstance(val, ast.Attribute)
        and val.attr == "modules"
    )
    if is_pytest_sniff:
        checker._emit_gaming_violation(
            "SAST-GAMING-D01", node, "sys.modules.get('pytest') sniffing detected."
        )
    elif attr in ("currentframe", "_getframe"):
        checker._emit_gaming_violation(
            "SAST-GAMING-D02", node, f"Prohibited stack introspection '.{attr}()' detected."
        )
    elif attr == sc.TOK_FIXTURE_FN:
        checker._emit_gaming_violation(
            "SAST-GAMING-D03", node, f"Prohibited sandbox fixture call '.{attr}()' detected."
        )


def check_call_attribute(
    checker: Any,
    node: ast.Call,
    func: ast.Attribute,
    handled_mock: bool,
    handled_gaming: bool,
) -> None:
    """Verifica chiamate a metodo tramite ast.Attribute su lookup dinamici, SQL e mock."""
    sc = _sast_consts()
    val, attr = func.value, func.attr
    handled_gaming = _maybe_check_attr_getattribute(checker, node, func, val, handled_gaming)
    if attr in ("get", "pop", "setdefault") and node.args:
        handled_gaming = _check_attr_dict_lookup(checker, node, val, attr, sc) or handled_gaming
    if attr == "joinpath":
        checker._check_path_traversal_args("Path.joinpath", node)
        checker._check_literal_env_path_args("Path.joinpath", node)
    if attr in ("execute", "executemany"):
        _check_sql_execute_call(checker, attr, node)
    if not handled_mock and attr in sc.MOCK_SYMBOLS:
        checker._emit_sast(attr, node, f"Zero-Mock violation: '{attr}' attribute call detected.")
    if not checker.is_test_file and not handled_gaming:
        _check_attr_gaming(checker, node, val, attr, sc)


_check_dynamic_attr_access = check_dynamic_attr_access

__all__ = [
    "check_call_attribute",
    "check_call_resolved",
    "check_dynamic_attr_access",
    "check_import_module_call",
    "check_literal_env_path_args",
    "check_path_traversal_args",
    "check_subprocess_call",
    "check_yaml_call",
    "_check_dynamic_attr_access",
]
