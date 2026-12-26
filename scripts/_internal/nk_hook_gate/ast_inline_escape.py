# -*- coding: utf-8 -*-
# [ROLE]: AST anti-escape guards (chdir, reflection, indirect aliases) for inline Python.
"""
Costanti e guardie anti-escape AST (chdir, reflection, alias indiretti) per inline/Temp Python.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_hook_gate.ast_alias_guard import _lower_set
from _internal.nk_hook_gate.path_safety import _is_cabina_workspace_root

_OS_MUTATION_FUNCS = frozenset(
    (
        "remove",
        "unlink",
        "rmdir",
        "mkdir",
        "makedirs",
        "rename",
        "renames",
        "removedirs",
        "replace",
        "system",
        "popen",
        "chdir",
        "fchdir",
        "symlink",
        "link",
        "chmod",
        "chown",
        "lchown",
        "utime",
        "truncate",
        "ftruncate",
        "write",
        "pwrite",
        "writev",
        "dup2",
        "mknod",
        "mkfifo",
        "spawnl",
        "spawnle",
        "spawnlp",
        "spawnlpe",
        "spawnv",
        "spawnve",
        "spawnvp",
        "spawnvpe",
        "execl",
        "execle",
        "execlp",
        "execlpe",
        "execv",
        "execve",
        "execvp",
        "execvpe",
        "posix_spawn",
        "posix_spawnp",
        "fork",
        "forkpty",
        "startfile",
    )
)
_CHDIR_FUNCS = frozenset(
    (
        "chdir",
        "fchdir",
        "renames",
        "removedirs",
        "chown",
        "lchown",
        "utime",
        "ftruncate",
        "pwrite",
        "writev",
        "dup2",
        "mknod",
        "mkfifo",
        "make_archive",
        "putenv",
        "unsetenv",
        "_rmtree_unsafe",
        "_rmtree_safe_fd",
        "_copytree",
        "execl",
        "execle",
        "execlp",
        "execlpe",
        "execv",
        "execve",
        "execvp",
        "execvpe",
        "posix_spawn",
        "posix_spawnp",
        "fork",
        "forkpty",
        "startfile",
        "spawnl",
        "spawnle",
        "spawnlp",
        "spawnlpe",
        "spawnv",
        "spawnve",
        "spawnvp",
        "spawnvpe",
        "import_module",
    )
)
_SHUTIL_MUTATION_FUNCS = frozenset(
    (
        "copy",
        "copy2",
        "copyfile",
        "copyfileobj",
        "copytree",
        "move",
        "rmtree",
        "unpack_archive",
        "make_archive",
        "_rmtree_unsafe",
        "_rmtree_safe_fd",
        "_copytree",
    )
)
_PATH_MUTATION_METHODS = frozenset(
    (
        "write_text",
        "write_bytes",
        "replace",
        "rename",
        "unlink",
        "rmdir",
        "mkdir",
        "touch",
        "chmod",
        "lchmod",
        "symlink_to",
        "hardlink_to",
        "link_to",
        "copy_into",
        "move",
        "move_into",
    )
)
_BLOCKED_REFLECT_NAMES = frozenset(
    (
        "getattr",
        "getattr_static",
        "vars",
        "globals",
        "locals",
        "setattr",
        "delattr",
        "__getattribute__",
        "attrgetter",
        "methodcaller",
        "itemgetter",
        "getmembers",
        "getmembers_static",
        "get_objects",
        "get_referrers",
        "get_referents",
        "_getframe",
        "_getframemodulename",
        "currentframe",
        "getouterframes",
        "getinnerframes",
        "_current_frames",
        "_current_exceptions",
        "f_builtins",
        "f_globals",
        "f_locals",
        "f_back",
        "tb_frame",
        "gi_frame",
        "cr_frame",
        "ag_frame",
        "createprocess",
        "fork_exec",
        "_execute_child",
        "_winapi",
        "_posixsubprocess",
        "_handle",
        "startupinfo",
        "breakpoint",
        "__builtins__",
        "__import__",
        "__loader__",
        "__build_class__",
        "__call__",
        "__globals__",
        "__subclasses__",
        "__class__",
        "__bases__",
        "__mro__",
        "__reduce__",
        "__reduce_ex__",
        "eval",
        "exec",
        "compile",
    )
)
_BLOCKED_SHARED_ATTRS = frozenset(
    (
        "modules",
        "stack",
        "_getframe",
        "_getframemodulename",
        "currentframe",
        "_current_frames",
        "_current_exceptions",
        "f_builtins",
        "f_globals",
        "f_locals",
        "f_back",
        "tb_frame",
        "gi_frame",
        "cr_frame",
        "ag_frame",
        "createprocess",
        "fork_exec",
        "_execute_child",
        "_winapi",
        "_posixsubprocess",
        "_handle",
        "startupinfo",
        "__builtins__",
        "__import__",
        "__loader__",
        "__build_class__",
        "__call__",
        "__globals__",
        "__subclasses__",
        "__class__",
        "__bases__",
        "__mro__",
        "__reduce__",
        "__reduce_ex__",
        "_os",
        "_sys",
        "_shutil",
        "_subprocess",
        "_io",
        "io",
        "_nt",
        "_posix",
        "_builtins",
        "_ctypes",
        "_importlib",
        "_socket",
        "os",
        "sys",
        "shutil",
        "subprocess",
        "nt",
        "posix",
        "builtins",
        "ctypes",
        "importlib",
        "popen",
        "system",
        "settrace",
        "setprofile",
        "_bootstrap",
        "_bootstrap_external",
        "sourcefileloader",
        "builtinimporter",
        "load_module",
        "exec_module",
        "spec_from_file_location",
        "module_from_spec",
        "connection",
        "gzipfile",
        "bz2file",
        "lzmafile",
        "pyzipfile",
        "pythonapi",
        "libraryloader",
        "filehandler",
        "rotatingfilehandler",
        "timedrotatingfilehandler",
        "watchedfilehandler",
        "dbapi2",
        "etree",
        "namedtemporaryfile",
        "temporaryfile",
        "spooledtemporaryfile",
        "mkstemp",
        "mkdtemp",
        "mktemp",
        "temporarydirectory",
    )
)
_BLOCKED_REFLECT_ATTRS = _BLOCKED_SHARED_ATTRS | frozenset(
    (
        "__dict__",
        "__getattribute__",
        "__setattr__",
        "__code__",
        "__closure__",
        "__func__",
        "__self__",
        "__wrapped__",
        "__getattr__",
    )
)
_BLOCKED_IMPORT_NAMES = _BLOCKED_REFLECT_NAMES | _BLOCKED_SHARED_ATTRS
_SAFE_WILDCARD_MODULES = frozenset(
    (
        "math",
        "typing",
        "dataclasses",
        "enum",
        "collections",
        "itertools",
        "re",
        "json",
        "datetime",
        "decimal",
        "fractions",
        "statistics",
        "string",
    )
)
_SENSITIVE_CALLABLE_ATTRS = (
    _OS_MUTATION_FUNCS
    | _SHUTIL_MUTATION_FUNCS
    | _PATH_MUTATION_METHODS
    | frozenset(("open", "open_code", "fileio", "copy", "zipfile", "connect"))
)


def _iter_class_scope_nodes(tree: ast.AST) -> List[ast.AST]:
    nodes: List[ast.AST] = []
    for cls in ast.walk(tree):
        if not isinstance(cls, ast.ClassDef):
            continue
        stack = list(cls.body)
        while stack:
            cur = stack.pop()
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            nodes.append(cur)
            stack.extend(ast.iter_child_nodes(cur))
    return nodes


def _collect_class_scope_assign_vals(tree: ast.AST) -> Set[int]:
    return {id(cur.value) for cur in _iter_class_scope_nodes(tree) if isinstance(cur, ast.Assign)}


def _propagate_name_aliases(edges: Dict[str, List[str]], seeds: Set[str]) -> Set[str]:
    visited = set(seeds)
    stack = list(seeds)
    while stack:
        cur = stack.pop()
        for nxt in edges.get(cur, ()):
            if nxt not in visited:
                visited.add(nxt)
                stack.append(nxt)
    return visited


def _is_private_attr_or_import(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr.startswith("_")
    if isinstance(node, ast.ImportFrom):
        return any(a.name.startswith("_") for a in node.names)
    return False


def _node_violates_inline_escape(node: ast.AST, is_cabina: bool) -> bool:
    return _node_violates_chdir_or_reflect(node, is_cabina=is_cabina) or _is_private_attr_or_import(
        node
    )


def _node_violates_chdir_or_reflect(node: ast.AST, *, is_cabina: bool = False) -> bool:
    if isinstance(node, ast.Name):
        low = node.id.lower()
        return low in _CHDIR_FUNCS or low in _BLOCKED_REFLECT_NAMES
    if isinstance(node, ast.Attribute):
        low = node.attr.lower()
        return low in _CHDIR_FUNCS or low in _BLOCKED_REFLECT_ATTRS or low in _BLOCKED_REFLECT_NAMES
    if isinstance(node, ast.ImportFrom):
        mod_low = (node.module or "").lower()
        wild_bad = is_cabina or node.level > 0 or mod_low not in _SAFE_WILDCARD_MODULES
        return any(
            (a.name == "*" and wild_bad)
            or a.name.lower() in _CHDIR_FUNCS
            or a.name.lower() in _BLOCKED_IMPORT_NAMES
            for a in node.names
        )
    return False


def _check_inline_chdir_or_reflect_tree(
    tree: ast.AST, project_root: Path
) -> Optional[Dict[str, Any]]:
    is_cab = _is_cabina_workspace_root(project_root)
    if not any(_node_violates_inline_escape(n, is_cab) for n in ast.walk(tree)):
        return None
    if is_cab:
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": (
                "Python AST guard: os.chdir/fchdir or reflection escape is forbidden in Cabina "
                "Control Plane workspace."
            ),
        }
    return {
        "decision": "deny",
        "reason": (
            "Python AST guard: os.chdir/fchdir or reflection escape is forbidden in inline/"
            "Temp Python execution."
        ),
    }


def _direct_usage_node_ids(
    tree: ast.AST, cls_vals: Optional[Set[int]] = None
) -> Tuple[Set[int], Set[int], Set[int]]:
    cls_assign_vals = cls_vals if cls_vals is not None else _collect_class_scope_assign_vals(tree)
    call_ids, attr_val_ids, assign_ids = set(), set(), set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            call_ids.add(id(n.func))
        elif isinstance(n, ast.Attribute):
            attr_val_ids.add(id(n.value))
        elif (
            isinstance(n, ast.Assign)
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Name)
            and id(n.value) not in cls_assign_vals
        ):
            assign_ids.add(id(n.value))
    return call_ids, attr_val_ids, assign_ids


def _collect_sens_alias_names(tree: ast.AST, base_names: Set[str]) -> Set[str]:
    name_edges: Dict[str, List[str]] = {}
    seeds = set(base_names)
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            rhs, tgt = n.value, n.targets[0].id.lower()
            if isinstance(rhs, ast.Name):
                name_edges.setdefault(rhs.id.lower(), []).append(tgt)
            elif isinstance(rhs, ast.Attribute) and rhs.attr.lower() in _SENSITIVE_CALLABLE_ATTRS:
                seeds.add(tgt)
    return _propagate_name_aliases(name_edges, seeds)


def _node_is_indirect_callable_escape(
    n: ast.AST,
    sens_names: Set[str],
    call_ids: Set[int],
    attr_val_ids: Set[int],
    assign_ids: Set[int],
) -> bool:
    if isinstance(n, ast.Call) and not isinstance(n.func, (ast.Name, ast.Attribute)):
        return True
    if isinstance(n, ast.Attribute) and n.attr.lower() in _SENSITIVE_CALLABLE_ATTRS:
        return id(n) not in call_ids and id(n) not in assign_ids
    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id.lower() in sens_names:
        return id(n) not in call_ids and id(n) not in attr_val_ids and id(n) not in assign_ids
    return False


def _check_indirect_callable_escape(
    tree: ast.AST,
    aliases: Tuple[Set[str], Set[str], Set[str], Set[str], Any, Any, Any],
    project_root: Path,
) -> Optional[Dict[str, Any]]:
    os_al, sh_al, os_mut_al, path_al, io_al, open_al, _ = aliases
    base_sens = (
        _lower_set(os_al)
        | _lower_set(sh_al)
        | _lower_set(os_mut_al)
        | _lower_set(path_al)
        | _lower_set(io_al)
        | _lower_set(open_al)
        | {"open", "open_code", "fileio", "zipfile"}
    )
    sens_names = _collect_sens_alias_names(tree, base_sens)
    call_ids, attr_val_ids, assign_ids = _direct_usage_node_ids(tree)
    if not any(
        _node_is_indirect_callable_escape(n, sens_names, call_ids, attr_val_ids, assign_ids)
        for n in ast.walk(tree)
    ):
        return None
    if _is_cabina_workspace_root(project_root):
        return {
            "decision": "deny",
            "reason_code": "CABINA_CONTROL_PLANE_RO",
            "reason": (
                "Python AST guard: indirect callable dispatch or sensitive function aliasing "
                "is forbidden in Cabina Control Plane workspace."
            ),
        }
    return {
        "decision": "deny",
        "reason": (
            "Python AST guard: indirect callable dispatch or sensitive function aliasing is "
            "forbidden in inline/Temp Python execution."
        ),
    }


def _check_inline_post_ast(
    tree: ast.AST,
    aliases: Tuple[Set[str], Set[str], Set[str], Set[str], Any, Any, Any],
    project_root: Path,
) -> Optional[Dict[str, Any]]:
    return _check_inline_chdir_or_reflect_tree(
        tree, project_root
    ) or _check_indirect_callable_escape(tree, aliases, project_root)


__all__: list[str] = []
