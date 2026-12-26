# [ROLE]: AST symbol table, literal/dynamic resolution, masking, and open()/Path() checks.
"""Symbol table AST, risoluzione letterali/dinamica, mascheramento letterali, pipeline RO e verifica
open()/Path().
"""

from __future__ import annotations

import ast
import re
from typing import Dict, List, Optional, Tuple

from _internal.nk_hook_gate.constants import (
    _CHAINED_FILE_WRITE_RE,
    _CMD_C_WRAPPER_RE,
    _ENCODED_CMD_RE,
    _OPEN_TOKEN_RE,
    _PATH_CTOR_TOKEN_RE,
    _PATH_MUTATION_METHOD_RE,
    _PROMPT_FLAG_EQ_SCAN_RE,
    _PROMPT_SHELL_HAZARD_RE,
    _PS_COMMAND_WRAPPER_RE,
    _READONLY_OPEN_TAIL_RE,
    _SAFE_SI_CMD_START_RE,
    _SAFE_SI_FORBIDDEN_RE,
    _SAFE_SI_QUOTED_ARG_RE,
)
from _internal.nk_hook_gate.shell_parser import _extract_balanced_parens, _split_top_level_args

_DRIVE_ABS_RE = re.compile(r"^[a-zA-Z]:")
_PREV_DOT_IDENT_RE = re.compile(r"([a-zA-Z_][a-zA-Z0-9_]*)\s*\.$")
_MODE_KW_RE = re.compile(r"^mode\s*=", re.IGNORECASE)
_OS_WRITE_FLAGS = ("o_wronly", "o_creat", "o_rdwr", "o_trunc", "o_append")
_OS_RDONLY_ARGS = ("0", "os.o_rdonly", "o_rdonly")
_STD_OPEN_OWNERS = ("io", "_io", "builtins", "codecs")
_PROMPT_ESC_HAZARD_OPS = ("(", ")", ";", "|", "&", "<", ">", "`", "$", "{", "}")
_UNSAFE_DYN_AST_TYPES = (
    ast.Subscript,
    ast.IfExp,
    ast.Tuple,
    ast.List,
    ast.Dict,
    ast.Set,
    ast.Lambda,
    ast.ListComp,
    ast.DictComp,
    ast.SetComp,
    ast.GeneratorExp,
)
_SAFE_DYN_CALL_NAMES = frozenset(
    (
        "path",
        "posixpath",
        "windowspath",
        "purepath",
        "join",
        "joinpath",
        "resolve",
        "expanduser",
        "gettempdir",
        "mkdtemp",
        "str",
    )
)
_PATH_TRAVERSAL_ATTRS = frozenset(
    ("parent", "parents", "anchor", "root", "drive", "with_name", "with_stem", "with_suffix")
)
_OS_ENV_MODULES = frozenset(("os", "nt", "posix"))
_TEMP_ENV_KEYS = frozenset(("TEMP", "TMP"))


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
    """
    Registra i binding delle variabili di ciclo For/AsyncFor (inclusi iterabili tuple/list/set).
    """
    if not isinstance(sub, (ast.For, ast.AsyncFor)):
        return
    iter_node = sub.iter
    elts = (
        list(iter_node.elts[:8])
        if isinstance(iter_node, (ast.Tuple, ast.List, ast.Set))
        else [iter_node]
    )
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
    """True se r_val è un percorso radicato (/..., \\..., o X:...) che resetta Path join /
    os.path.join.
    """
    return r_val.startswith(("/", "\\")) or bool(_DRIVE_ABS_RE.match(r_val))


def _combine_ast_str_pairs(left: List[str], right: List[str], is_div: bool) -> List[str]:
    """
    Combina liste di prefissi/suffissi per concatenazione (+) o Path join (/) gestendo RHS radicato
    (EX-02).
    """
    sep = "/" if is_div else ""
    out: List[str] = []
    for l_val in left[:4]:
        for r_val in right[:4]:
            if is_div and _is_rooted_rhs_path(r_val):
                item = r_val
            elif is_div:
                l_clean = l_val.rstrip("/\\")
                r_clean = r_val.lstrip("/\\")
                item = f"{l_clean}{sep}{r_clean}"
            else:
                item = f"{l_val}{r_val}"
            if item not in out:
                out.append(item)
    return out


def _resolve_ast_call_literals(
    node: ast.Call, symtab: Dict[str, List[ast.AST]], depth: int
) -> List[str]:
    """Risolve chiamate Path(...), PurePath(...) o os.path.join(...) con argomenti locali."""
    fn_nm = (
        node.func.attr
        if isinstance(node.func, ast.Attribute)
        else (node.func.id if isinstance(node.func, ast.Name) else "")
    )
    if (
        fn_nm.lower() not in ("path", "posixpath", "windowspath", "purepath", "join")
        or not node.args
    ):
        return []
    acc = resolve_ast_literals(node.args[0], symtab, depth + 1)
    for arg in node.args[1:]:
        acc = _combine_ast_str_pairs(acc, resolve_ast_literals(arg, symtab, depth + 1), is_div=True)
    return acc


def _resolve_ast_joined_str(
    node: ast.JoinedStr, symtab: Dict[str, List[ast.AST]], depth: int
) -> List[str]:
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


def _resolve_ast_subscript(
    node: ast.Subscript, symtab: Dict[str, List[ast.AST]], depth: int
) -> List[str]:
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


def resolve_ast_literals(
    node: ast.AST, symtab: Dict[str, List[ast.AST]], depth: int = 0
) -> List[str]:
    """Risolve letterali stringa AST attraverso variabili, Path(), +, /, f-string e contenitori."""
    if depth >= 6:
        return []
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.Name):
        return _resolve_ast_name(node, symtab, depth)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
        return _combine_ast_str_pairs(
            resolve_ast_literals(node.left, symtab, depth + 1),
            resolve_ast_literals(node.right, symtab, depth + 1),
            isinstance(node.op, ast.Div),
        )
    return _resolve_ast_compound(node, symtab, depth)


def collect_resolved_ast_hints(
    node: ast.AST, symtab: Dict[str, List[ast.AST]], depth: int = 0
) -> List[str]:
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
    """
    Rileva costrutti AST dinamici, attributi traversal (.parent/.parents) o chiamate non consentite
    nel target.
    """
    if _is_safe_os_temp_subscript(sub) or (
        isinstance(sub, ast.Call) and _is_safe_os_temp_call(sub)
    ):
        return False
    if isinstance(sub, ast.Attribute) and sub.attr.lower() in _PATH_TRAVERSAL_ATTRS:
        return True
    if isinstance(sub, _UNSAFE_DYN_AST_TYPES):
        return True
    if not isinstance(sub, ast.Call):
        return False
    fn = sub.func
    fn_nm = (
        fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
    )
    return fn_nm.lower() not in _SAFE_DYN_CALL_NAMES


def has_unsafe_dynamic_ast(
    node: ast.AST, symtab: Optional[Dict[str, List[ast.AST]]] = None, depth: int = 0
) -> bool:
    """Verifica se target o variabili legate usano indicizzazioni, rami o chiamate dinamiche."""
    if depth >= 6:
        return False
    for sub in ast.walk(node):
        if _is_unsafe_ast_subnode(sub):
            return True
        if (
            symtab
            and isinstance(sub, ast.Name)
            and any(
                has_unsafe_dynamic_ast(b, symtab, depth + 1) for b in symtab.get(sub.id, [])[:4]
            )
        ):
            return True
    return False


def _step_in_quote(
    text: str, idx: int, n: int, in_q: str, allow_backslash_escape: bool
) -> Tuple[int, str]:
    """Avanza di un passo dentro una stringa quotata gestendo escape \\\" e PowerShell ''."""
    ch = text[idx]
    if (
        allow_backslash_escape
        and in_q == '"'
        and ch == "\\"
        and idx + 1 < n
        and text[idx + 1] in ('"', "\\")
    ):
        return idx + 2, in_q
    if in_q == "'" and ch == "'" and idx + 1 < n and text[idx + 1] == "'":
        return idx + 2, in_q
    return idx + 1, ("" if ch == in_q else in_q)


def _scan_quotes_clean(text: str, allow_backslash_escape: bool) -> bool:
    """Verifica bilanciamento quote e assenza di pipe/redirezioni/catene shell fuori dalle quote."""
    in_q, idx, n = "", 0, len(text)
    while idx < n:
        ch = text[idx]
        if in_q:
            idx, in_q = _step_in_quote(text, idx, n, in_q, allow_backslash_escape)
            continue
        if ch in ("'", '"'):
            in_q = ch
            idx += 1
            continue
        if ch in (";", "|", "&", "<", ">", "`", "\n", "\r", "(", ")", "{", "}"):
            return False
        if ch == "$" and idx + 1 < n and text[idx + 1] in ("(", "{"):
            return False
        idx += 1
    return in_q == ""


def _prev_dot_ident(prefix: str) -> Tuple[bool, str]:
    """Estrae (has_dot, prev_ident_low) dal prefisso che precede una chiamata open(...)."""
    has_dot = prefix.endswith(".")
    if not has_dot:
        return False, ""
    m_prev = _PREV_DOT_IDENT_RE.search(prefix)
    return True, (m_prev.group(1).lower() if m_prev else "")


def _is_os_open_non_readonly(inner: str, top_args: List[str]) -> bool:
    """True se os.open(...) usa flag di scrittura o un secondo argomento non O_RDONLY."""
    inner_low = inner.lower()
    if any(flag in inner_low for flag in _OS_WRITE_FLAGS):
        return True
    return len(top_args) >= 2 and top_args[1].strip().lower() not in _OS_RDONLY_ARGS


def _is_open_args_non_readonly(
    has_dot: bool, prev_ident: str, inner: str, top_args: List[str]
) -> bool:
    """Valuta gli argomenti top-level di open(...) rispetto al chiamante (os, Path, io/builtins)."""
    if has_dot and prev_ident == "os":
        return _is_os_open_non_readonly(inner, top_args)
    if has_dot and prev_ident not in _STD_OPEN_OWNERS:
        return bool(top_args) and not _READONLY_OPEN_TAIL_RE.match(", ".join(top_args))
    if len(top_args) >= 2:
        return not _READONLY_OPEN_TAIL_RE.match(", ".join(top_args[1:]))
    if len(top_args) == 1 and _MODE_KW_RE.match(top_args[0]):
        return not _READONLY_OPEN_TAIL_RE.match(top_args[0])
    return False


def _is_open_match_non_readonly(cmd_str: str, match: re.Match[str]) -> bool:
    """
    Verifica una singola occorrenza open(...) tramite parentesi bilanciate e coda di mutazione.
    """
    bal = _extract_balanced_parens(cmd_str, match.end() - 1)
    if bal is None:
        return True
    inner, after_idx = bal
    if _CHAINED_FILE_WRITE_RE.match(cmd_str[after_idx:]):
        return True
    has_dot, prev_ident = _prev_dot_ident(cmd_str[: match.start()].rstrip())
    top_args = _split_top_level_args(inner.strip()) if inner.strip() else []
    return _is_open_args_non_readonly(has_dot, prev_ident, inner, top_args)


def _has_non_readonly_open(cmd_str: str) -> bool:
    """
    Rileva chiamate open(...) con argomenti di scrittura o dinamici usando parentesi bilanciate.
    """
    if "open" not in cmd_str.lower():
        return False
    return any(
        _is_open_match_non_readonly(cmd_str, match) for match in _OPEN_TOKEN_RE.finditer(cmd_str)
    )


def _has_balanced_path_mutation(cmd_str: str) -> bool:
    """Rileva mutazioni su oggetti Path(...) con argomenti annidati tramite parentesi bilanciate."""
    if "path" not in cmd_str.lower():
        return False
    for match in _PATH_CTOR_TOKEN_RE.finditer(cmd_str):
        paren_idx = match.end() - 1
        bal = _extract_balanced_parens(cmd_str, paren_idx)
        if bal is None:
            return True
        _, after_idx = bal
        if _PATH_MUTATION_METHOD_RE.match(cmd_str[after_idx:]):
            return True
    return False


def _redact_safe_si_literals(raw_cmd: str, cand_s: str) -> str:
    """Esenta il solo 'si' quotato in --prompt/--text/--content/--message/--reason su scripts/ dopo
    fail-closed.
    """
    if not raw_cmd or not cand_s:
        return cand_s
    for text in (raw_cmd, cand_s):
        if _SAFE_SI_FORBIDDEN_RE.search(text):
            return cand_s
        if (
            _ENCODED_CMD_RE.search(text)
            or _CMD_C_WRAPPER_RE.search(text)
            or _PS_COMMAND_WRAPPER_RE.search(text)
        ):
            return cand_s
    m_raw = _SAFE_SI_CMD_START_RE.match(raw_cmd)
    m_cand = _SAFE_SI_CMD_START_RE.match(cand_s)
    if not m_raw or not m_cand:
        return cand_s
    if ".." in m_raw.group(0) or ".." in m_cand.group(0):
        return cand_s
    return _SAFE_SI_QUOTED_ARG_RE.sub(r'\1"__SAFE_SI__"', cand_s)


def _has_prompt_precheck_hazard(text: str) -> bool:
    """True se il comando contiene hazard shell o wrapper codificati/annidati."""
    return bool(
        _PROMPT_SHELL_HAZARD_RE.search(text)
        or _ENCODED_CMD_RE.search(text)
        or _CMD_C_WRAPPER_RE.search(text)
        or _PS_COMMAND_WRAPPER_RE.search(text)
    )


def _can_mask_prompt_payloads(raw_cmd: str, cand_s: str) -> bool:
    """Valida precondizioni di sicurezza prima del mascheramento di flag prompt su scripts/*.py."""
    if not raw_cmd or not cand_s:
        return False
    if _has_prompt_precheck_hazard(raw_cmd) or _has_prompt_precheck_hazard(cand_s):
        return False
    if not _scan_quotes_clean(cand_s, allow_backslash_escape=True):
        return False
    if not _scan_quotes_clean(cand_s, allow_backslash_escape=False):
        return False
    m_cand = _SAFE_SI_CMD_START_RE.match(cand_s)
    if not m_cand or ".." in m_cand.group(0):
        return False
    m_raw = _SAFE_SI_CMD_START_RE.match(raw_cmd)
    return not (m_raw and ".." in m_raw.group(0))


def _find_prompt_quote_end(text: str, q_start: int, q_char: str) -> int:
    """Trova l'indice subito dopo la chiusura della stringa quotata, oppure -1 se non chiusa."""
    idx, n = q_start + 1, len(text)
    while idx < n:
        ch = text[idx]
        if q_char == '"' and ch == "\\" and idx + 1 < n and text[idx + 1] in ('"', "\\"):
            idx += 2
            continue
        if ch == q_char:
            if q_char == "'" and idx + 1 < n and text[idx + 1] == "'":
                idx += 2
                continue
            return idx + 1
        idx += 1
    return -1


def _match_prompt_flag_span(cand_s: str, idx: int) -> Tuple[str, int, int]:
    """
    Tenta il match di un flag prompt quotato a idx restituendo ('span'|'abort'|'none', start, end).
    """
    m_flag = _PROMPT_FLAG_EQ_SCAN_RE.match(cand_s, idx)
    if not m_flag:
        return "none", 0, 0
    q_start = idx + len(m_flag.group(1)) + len(m_flag.group(2))
    q_char = m_flag.group(3)
    end_idx = _find_prompt_quote_end(cand_s, q_start, q_char)
    if end_idx < 0 or (end_idx < len(cand_s) and not cand_s[end_idx].isspace()):
        return "none", 0, 0
    raw_span = cand_s[q_start:end_idx]
    if q_char == '"' and '\\"' in raw_span and any(op in raw_span for op in _PROMPT_ESC_HAZARD_OPS):
        return "abort", 0, 0
    return "span", q_start, end_idx


def _collect_prompt_mask_spans(cand_s: str) -> Optional[List[Tuple[int, int]]]:
    """Raccoglie gli span quotati dei flag prompt da mascherare; None in caso di hazard escapato."""
    spans: List[Tuple[int, int]] = []
    in_q, idx, n = "", 0, len(cand_s)
    while idx < n:
        ch = cand_s[idx]
        if in_q:
            idx, in_q = _step_in_quote(cand_s, idx, n, in_q, True)
            continue
        if ch == "-" and (idx == 0 or cand_s[idx - 1].isspace()):
            status, q_start, end_idx = _match_prompt_flag_span(cand_s, idx)
            if status == "abort":
                return None
            if status == "span":
                spans.append((q_start, end_idx))
                idx = end_idx
                continue
        if ch in ("'", '"'):
            in_q = ch
        idx += 1
    return spans


def _apply_prompt_mask_spans(cand_s: str, spans: List[Tuple[int, int]]) -> str:
    """Sostituisce gli span raccolti con il segnaposto '\"__SAFE_PROMPT__\"'."""
    out_parts: List[str] = []
    prev = 0
    for start_idx, end_idx in spans:
        out_parts.append(cand_s[prev:start_idx])
        out_parts.append('"__SAFE_PROMPT__"')
        prev = end_idx
    out_parts.append(cand_s[prev:])
    return "".join(out_parts)


def _mask_balanced_prompt_payloads(raw_cmd: str, cand_s: str) -> str:
    """Maschera payload testuali quotati e bilanciati di flag prompt su scripts/*.py prima dei
    word-check.
    """
    if not _can_mask_prompt_payloads(raw_cmd, cand_s):
        return cand_s
    spans = _collect_prompt_mask_spans(cand_s)
    if not spans:
        return cand_s
    return _apply_prompt_mask_spans(cand_s, spans)


def _append_opt(out: Optional[List[str]], val: str) -> None:
    if out is not None:
        out.append(val)


def _is_dq_unsafe_sub(text: str, idx: int, ch: str) -> bool:
    if idx + 1 >= len(text):
        return False
    nxt = text[idx + 1]
    return (ch == "$" and nxt in ("(", "{")) or (ch in ("<", ">") and nxt == "(")


def _step_sq_quote(text: str, idx: int, out: Optional[List[str]]) -> Tuple[int, str]:
    ch = text[idx]
    _append_opt(out, ch)
    if ch != "'":
        return idx + 1, "'"
    if idx + 1 < len(text) and text[idx + 1] == "'":
        _append_opt(out, "'")
        return idx + 2, "'"
    return idx + 1, ""


def _step_dq_quote(
    text: str, idx: int, allow_bt: bool, check_sub: bool, out: Optional[List[str]]
) -> Tuple[int, str, bool]:
    ch, n = text[idx], len(text)
    _append_opt(out, ch)
    if ch == "\\" and idx + 1 < n and text[idx + 1] in ('"', "\\"):
        _append_opt(out, text[idx + 1])
        return idx + 2, '"', True
    if ch == "`":
        if not allow_bt or (idx + 1 < n and text[idx + 1] in ("\n", "\r")):
            return idx, '"', False
        if idx + 1 < n:
            _append_opt(out, text[idx + 1])
            return idx + 2, '"', True
        return idx + 1, '"', True
    if check_sub and _is_dq_unsafe_sub(text, idx, ch):
        return idx, '"', False
    return idx + 1, ("" if ch == '"' else '"'), True


def _is_safe_unquoted_ro_ch(text: str, idx: int, ch: str, allow_pipe: bool) -> bool:
    if ch in (";", "&", "<", ">", "`", "(", ")", "{", "}"):
        return False
    if ch == "|" and (not allow_pipe or (idx + 1 < len(text) and text[idx + 1] == "|")):
        return False
    return not (ch == "$" and idx + 1 < len(text) and text[idx + 1] in ("(", "{"))


def _scan_safe_ro_meta(
    text: str, *, allow_pipe: bool = False, allow_quoted_backtick: bool = False
) -> bool:
    """
    Verifica quote bilanciate e assenza di meta-operatori/esecuzioni pericolose (consentendo pipe se
    richiesto).
    """
    in_q, idx, n = "", 0, len(text)
    while 0 <= idx < n:
        ch = text[idx]
        if ch in ("\n", "\r"):
            return False
        if in_q == "'":
            idx, in_q = _step_sq_quote(text, idx, None)
            continue
        if in_q == '"':
            idx, in_q, ok = _step_dq_quote(text, idx, allow_quoted_backtick, True, None)
            if not ok:
                return False
            continue
        if ch in ("'", '"'):
            in_q = ch
        elif not _is_safe_unquoted_ro_ch(text, idx, ch, allow_pipe):
            return False
        idx += 1
    return in_q == ""


def _is_pipe_forbidden_char(ch: str, in_q: str) -> bool:
    """
    True se il carattere interrompe la pipeline RO (newline ovunque, oppure ';'/'&' fuori quote).
    """
    if ch in ("\n", "\r"):
        return True
    return not in_q and ch in (";", "&")


def _step_pipe_quoted(cmd: str, idx: int, in_q: str, curr: List[str]) -> Tuple[int, str]:
    """
    Avanza di un passo dentro una stringa quotata durante lo split di pipeline; idx=-1 su errore.
    """
    if in_q == "'":
        return _step_sq_quote(cmd, idx, curr)
    nxt_idx, nxt_q, ok = _step_dq_quote(cmd, idx, True, False, curr)
    return (nxt_idx, nxt_q) if ok else (-1, '"')


def _flush_pipe_stage(cmd: str, idx: int, curr: List[str], stages: List[str]) -> bool:
    """Valida '|' singolo (non '||') e accoda lo stage corrente non vuoto in stages."""
    if idx + 1 < len(cmd) and cmd[idx + 1] == "|":
        return False
    seg = "".join(curr).strip()
    if not seg:
        return False
    stages.append(seg)
    curr.clear()
    return True


def _split_unquoted_single_pipes(cmd: str) -> Optional[List[str]]:
    """Divide una pipeline solo su '|' singolo non quotato; None se presenti '||', ';', '&&', '&' o
    newline.
    """
    stages: List[str] = []
    curr: List[str] = []
    in_q, idx, n = "", 0, len(cmd)
    while 0 <= idx < n:
        ch = cmd[idx]
        if _is_pipe_forbidden_char(ch, in_q):
            return None
        if in_q:
            idx, in_q = _step_pipe_quoted(cmd, idx, in_q, curr)
            continue
        if ch == "|":
            if not _flush_pipe_stage(cmd, idx, curr, stages):
                return None
            idx += 1
            continue
        if ch in ("'", '"'):
            in_q = ch
        curr.append(ch)
        idx += 1
    if in_q or not (tail := "".join(curr).strip()):
        return None
    stages.append(tail)
    return stages


__all__ = [
    "build_ast_symtab",
    "collect_resolved_ast_hints",
    "has_unsafe_dynamic_ast",
    "resolve_ast_literals",
]
